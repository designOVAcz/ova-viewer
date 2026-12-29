package com.ovaviewer.app.paint.gl

import android.graphics.Bitmap
import android.graphics.Rect
import android.opengl.GLES20
import android.opengl.GLES30
import android.opengl.GLUtils
import com.ovaviewer.app.paint.Backdrop
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.PaintLayer
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * 🎮 The painting put together on the graphics card: the picture (or what stands behind the
 * paint when it is hidden), then every shown layer at its opacity in its blend mode - what
 * PaintDoc.flatten and the screen's Compose canvas do with bitmaps, as one shader pass a
 * layer over textures. The first stone of the GPU canvas: the layers live here as textures
 * (sent up from their bitmaps where those changed - [upload]), and brushes laid on the card
 * will paint straight into them.
 *
 * Everything is premultiplied and row 0 is the picture's top, in textures and framebuffers
 * alike (nothing is flipped anywhere: a bitmap sent up, a pass drawn, pixels read back).
 * Use on the GlEnv's thread, with it current.
 */
class GlCompositor(val width: Int, val height: Int) {
    private class Tex(val id: Int) {
        var gen = -1
        var fbo = 0             // to draw a stroke into it (made when one first is)
        var ahead = false       // a stroke is on it that the bitmap does not have yet
        var aheadGen = 0        // ... the bitmap's generation when that stroke began
        // ⛰ impasto lit on the card (GlLight): the lit paint, what it was lit for, what changed since
        var lit = 0
        var litFbo = 0
        var litKey = -1L
        var litAll = true
        var litBox: Rect? = null
        // ⛰ how thick the paint stands (the layer's ThickMap as a texture of one byte a pixel)
        var thick = 0
        var thickOf: com.ovaviewer.app.paint.ThickMap? = null
        fun touched(box: Rect?) {
            if (box == null) { litAll = true; return }
            val b = litBox
            if (b == null) litBox = Rect(box) else b.union(box)
        }
    }

    private val layerTex = HashMap<PaintLayer, Tex>()
    private var sourceTex: Tex? = null
    private val accum = IntArray(2)
    private val accumFbo = IntArray(2)
    private val blend: Int
    private val fill: Int
    private val quad: Int

    init {
        for (i in 0..1) { accum[i] = GlEnv.texture(width, height); accumFbo[i] = GlEnv.framebuffer(accum[i]) }
        blend = GlEnv.program(VERT, BLEND)
        fill = GlEnv.program(VERT, FILL)
        val ids = IntArray(1)
        GLES20.glGenBuffers(1, ids, 0); quad = ids[0]
        GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, quad)
        val v = ByteBuffer.allocateDirect(8 * 4).order(ByteOrder.nativeOrder()).asFloatBuffer()
        v.put(floatArrayOf(0f, 0f, 1f, 0f, 0f, 1f, 1f, 1f)).flip()
        GLES20.glBufferData(GLES20.GL_ARRAY_BUFFER, 32, v, GLES20.GL_STATIC_DRAW)
    }

    /**
     * [bitmap] (ARGB_8888, the painting's size) into the texture of [layer] - all of it, or
     * only [dirty] (where a brush changed it). Nothing is sent when the bitmap is as it was.
     */
    fun upload(layer: PaintLayer, bitmap: Bitmap = layer.bitmap, dirty: Rect? = null): Int {
        val t = layerTex.getOrPut(layer) { Tex(GlEnv.texture(width, height)) }
        put(t, bitmap, dirty)
        return t.id
    }

    private fun put(t: Tex, bitmap: Bitmap, dirty: Rect?) {
        val gen = bitmap.generationId
        if (t.gen == gen) return
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, t.id)
        val whole = t.gen == -1 || dirty == null
        if (whole) {
            GLUtils.texSubImage2D(GLES20.GL_TEXTURE_2D, 0, 0, 0, bitmap)
        } else {
            val r = Rect(dirty!!)
            if (r.intersect(0, 0, width, height)) {
                val piece = Bitmap.createBitmap(bitmap, r.left, r.top, r.width(), r.height())
                GLUtils.texSubImage2D(GLES20.GL_TEXTURE_2D, 0, r.left, r.top, piece)
                if (piece !== bitmap) piece.recycle()
            }
        }
        t.gen = gen
    }

    /**
     * [layer]'s texture brought up to date as LayerTiles does its tiles: the box its strokes
     * told ([PaintLayer.damage]), or all of it when the pixels changed some other way (undo,
     * merge, transform - the bitmap's generation is not the one last known). The damage is
     * taken: the screen draws either from here or from the tiles, not both.
     */
    private fun syncOne(l: PaintLayer): Int {
        val t = layerTex.getOrPut(l) { Tex(GlEnv.texture(width, height)) }
        val bmp = l.bitmap
        val g = bmp.generationId
        if (t.ahead) {
            // a stroke is being laid on the card: the texture is ahead of the bitmap, nothing
            // is sent up over it. (The bitmap changed all the same - an undo, a merge - :
            // the card's stroke is gone with it, the layer sent up again whole.)
            if (g == t.aheadGen) return t.id
            t.ahead = false; t.gen = -1
        }
        if (g != t.gen || l.damageFull) {
            val full = t.gen == -1 || l.damageFull || g != l.knownGen || l.dx1 < l.dx0
            if (full && t.gen != -1) l.litWhole = true      // (a change no stroke made: lit again whole)
            if (full) t.gen = -1
            val box = if (full) null else Rect(maxOf(0, l.dx0 - 1), maxOf(0, l.dy0 - 1),
                                               minOf(width, l.dx1 + 2), minOf(height, l.dy1 + 2))
            put(t, bmp, box)
            t.touched(box)
            l.knownGen = g
        }
        l.clearDamage()
        return t.id
    }

    // -- 🎮 strokes laid on the card (GlBrush) ------------------------------------------

    /** A stroke begins on [l]: its texture up to date, and from now ahead of its bitmap. The framebuffer to draw into. */
    fun strokeBegin(l: PaintLayer): Int {
        val t = layerTex.getOrPut(l) { Tex(GlEnv.texture(width, height)) }
        if (t.ahead) { t.ahead = false; t.gen = -1 }       // (one never ended: dropped)
        syncOne(l)
        if (t.fbo == 0) t.fbo = GlEnv.framebuffer(t.id)
        t.ahead = true
        t.aheadGen = l.bitmap.generationId
        return t.fbo
    }

    /**
     * The stroke on [l] is done: [box] of its texture read back into its bitmap (the one
     * read back of the stroke), and the layer told where it changed (undo's patch, the
     * relief's light). The texture and the bitmap are the same again.
     */
    fun strokeEnd(l: PaintLayer, box: Rect?) {
        val t = layerTex[l] ?: return
        if (!t.ahead) return
        t.ahead = false
        if (l.bitmap.generationId != t.aheadGen) { t.gen = -1; return }     // (the bitmap changed under it: see syncOne)
        if (box != null && box.intersect(0, 0, width, height) && !box.isEmpty) {
            val bw = box.width(); val bh = box.height()
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, t.fbo)
            val bytes = ByteBuffer.allocateDirect(bw * bh * 4).order(ByteOrder.nativeOrder())
            GLES20.glPixelStorei(GLES20.GL_PACK_ALIGNMENT, 4)
            GLES20.glReadPixels(box.left, box.top, bw, bh, GLES20.GL_RGBA, GLES20.GL_UNSIGNED_BYTE, bytes)
            val piece = Bitmap.createBitmap(bw, bh, Bitmap.Config.ARGB_8888)
            piece.copyPixelsFromBuffer(bytes)       // (premultiplied, as the bitmap keeps them: byte for byte)
            android.graphics.Canvas(l.bitmap).drawBitmap(piece, box.left.toFloat(), box.top.toFloat(), copyPaint)
            piece.recycle()
            l.damage(box.left, box.top, box.right, box.bottom)
        }
        t.gen = l.bitmap.generationId
        l.knownGen = t.gen          // (the texture has it: the next stroke's box alone goes up, not the layer)
    }

    private val copyPaint = android.graphics.Paint().apply {
        xfermode = android.graphics.PorterDuffXfermode(android.graphics.PorterDuff.Mode.SRC)
    }

    /** The stroke on [l] dropped: its texture is sent up again from its bitmap. */
    fun strokeAbort(l: PaintLayer) {
        layerTex[l]?.let { it.ahead = false; it.gen = -1 }
    }

    /** A stroke on the card drew into [l]'s texture inside [box] (the relief's light follows it). */
    fun strokeDrew(l: PaintLayer, box: Rect) { layerTex[l]?.touched(box) }

    // -- ⛰ impasto lit on the card ------------------------------------------------------

    private var light: GlLight? = null
    /** Whether the card lights impasto (half-float framebuffers); made on first asking. */
    fun lights(): Boolean = (light ?: GlLight(width, height, quad).also { light = it }).ok

    /** [l]'s lit paint (see GlLight), brought up to date where the layer changed. */
    private fun litTexture(l: PaintLayer, own: Int): Int {
        val t = layerTex[l]!!
        val g = light!!
        val rp = com.ovaviewer.app.paint.RealPaint
        val heights = rp.toothHeights()
        val toothTex = if (heights != null) toothTexture(heights) else 0
        val look = l.look()
        // 🧵 the weave laid over the painting (Cover gives back what it takes), as the screen shows it now
        val gain = com.ovaviewer.app.paint.Impasto.coverGain(rp.shownAmount)
        val reliefPx = if (look.cover > 0f && gain > 0f) rp.reliefPx() else null
        val reliefTex = if (reliefPx != null) reliefTexture(reliefPx) else 0
        val key = look.key().toLong() + (rp.canvasGen.toLong() shl 32) + (if (toothTex != 0) 1L shl 60 else 0L) +
            ((if (reliefTex != 0) (gain * 100).toLong() + 1 else 0L) shl 40) +
            ((if (reliefTex != 0) rp.shownLevel.toLong() else 0L) shl 56)
        if (t.lit == 0) {
            t.lit = GlEnv.texture(width, height)
            t.litFbo = GlEnv.framebuffer(t.lit)
            t.litAll = true
        }
        if (key != t.litKey) { t.litAll = true; t.litKey = key }
        val thickTex = thickTexture(l, t)
        val box = t.litBox
        if (!t.litAll && box == null) return t.lit
        val region = if (t.litAll) null else Rect(box!!.left - GlLight.REACH, box.top - GlLight.REACH,
                                                   box.right + GlLight.REACH, box.bottom + GlLight.REACH)
        g.light(own, t.litFbo, region, look, toothTex, rp.toothGain, rp.toothSide(width, height),
                reliefTex, rp.RELIEF_SIZE, rp.tilePx(rp.weave, maxOf(width, height)), gain, thickTex, rp.shownLevel)
        t.litAll = false; t.litBox = null
        return t.lit
    }

    /** ⛰ [l]'s thickness map on the card, brought up to date where strokes wrote it (0: it has none). */
    private fun thickTexture(l: PaintLayer, t: Tex): Int {
        val map = l.thick?.takeIf { it.w == width && it.h == height } ?: return 0
        val fresh = t.thick == 0 || t.thickOf !== map
        if (t.thick == 0) {
            val ids = IntArray(1)
            GLES20.glGenTextures(1, ids, 0)
            t.thick = ids[0]
            GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, t.thick)
            GLES30.glTexStorage2D(GLES20.GL_TEXTURE_2D, 1, GLES30.GL_R8, width, height)
            GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_NEAREST)
            GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MAG_FILTER, GLES20.GL_NEAREST)
            GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_S, GLES20.GL_CLAMP_TO_EDGE)
            GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_T, GLES20.GL_CLAMP_TO_EDGE)
        }
        t.thickOf = map
        val box = map.takeChanged(fresh) ?: return t.thick
        val bw = box.width(); val bh = box.height()
        val bytes = ByteBuffer.allocateDirect(bw * bh)
        for (j in 0 until bh) bytes.put(map.v, (box.top + j) * width + box.left, bw)
        bytes.flip()
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, t.thick)
        GLES20.glPixelStorei(GLES20.GL_UNPACK_ALIGNMENT, 1)
        GLES20.glTexSubImage2D(GLES20.GL_TEXTURE_2D, 0, box.left, box.top, bw, bh, GLES30.GL_RED, GLES20.GL_UNSIGNED_BYTE, bytes)
        GLES20.glPixelStorei(GLES20.GL_UNPACK_ALIGNMENT, 4)
        if (fresh) t.litAll = true else t.touched(box)
        return t.thick
    }

    /** ... and what shows for it: its lit paint when impasto is on and up to date. */
    fun synced(l: PaintLayer): Int {
        val own = syncOne(l)
        return if (l.litShown) syncOne(l.litLayer!!) else own
    }

    /** A layer gone (deleted, merged away): its texture freed. */
    fun forget(layer: PaintLayer) {
        layerTex.remove(layer)?.let {
            if (it.fbo != 0) GLES20.glDeleteFramebuffers(1, intArrayOf(it.fbo), 0)
            if (it.litFbo != 0) GLES20.glDeleteFramebuffers(1, intArrayOf(it.litFbo), 0)
            if (it.lit != 0) GLES20.glDeleteTextures(1, intArrayOf(it.lit), 0)
            if (it.thick != 0) GLES20.glDeleteTextures(1, intArrayOf(it.thick), 0)
            GLES20.glDeleteTextures(1, intArrayOf(it.id), 0)
        }
    }

    /** The texture [layer] lives in on the card (made, empty, when it has none yet). */
    fun textureOf(layer: PaintLayer): Int = layerTex.getOrPut(layer) { Tex(GlEnv.texture(width, height)) }.id

    private fun pass(program: Int, target: Int) {
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, accumFbo[target])
        GLES20.glViewport(0, 0, width, height)
        GLES20.glDisable(GLES20.GL_BLEND)
        GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
        GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, quad)
        val pos = GLES20.glGetAttribLocation(program, "pos")
        GLES20.glEnableVertexAttribArray(pos)
        GLES20.glVertexAttribPointer(pos, 2, GLES20.GL_FLOAT, false, 8, 0)
        GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)
    }

    private fun bind(unit: Int, texture: Int, program: Int, name: String) {
        GLES20.glActiveTexture(GLES20.GL_TEXTURE0 + unit)
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, texture)
        GLES20.glUniform1i(GLES20.glGetUniformLocation(program, name), unit)
    }

    /**
     * [doc] put together (its layers' bitmaps sent up first where they changed): the texture
     * holding the result, the painting's size. [layers]: which of them (all, by default).
     * [sync]: as the screen shows them - only what the strokes told changed is sent up, the
     * lit paint for an impasto layer (see [synced]).
     */
    fun compose(doc: PaintDoc, layers: List<PaintLayer> = doc.layers, sync: Boolean = false, plain: Boolean = false): Int {
        var at = 0
        // what the paint lies on
        GLES20.glUseProgram(fill)
        if (doc.backgroundVisible) {
            val s = sourceTex ?: Tex(GlEnv.texture(width, height)).also { sourceTex = it }
            put(s, doc.source, null)
            bind(0, s.id, fill, "src")
            GLES20.glUniform4f(GLES20.glGetUniformLocation(fill, "colour"), 0f, 0f, 0f, -1f)
        } else {
            val c = when (doc.backdrop) { Backdrop.BLACK -> 0f; Backdrop.WHITE -> 1f; Backdrop.TRANSPARENT -> 0f }
            val a = if (doc.backdrop == Backdrop.TRANSPARENT) 0f else 1f
            GLES20.glUniform4f(GLES20.glGetUniformLocation(fill, "colour"), c, c, c, a)
        }
        pass(fill, at)
        GLES20.glUseProgram(blend)
        for (l in layers) {
            if (!l.visible || l.opacity <= 0f) continue
            // ⛰ an impasto layer: its paint lit by the card (the light follows a stroke laid there
            // as it goes) - or, where the card cannot, the CPU's lit layer as before
            // (*plain*: the paint itself - no light, no tooth: what a brush that works on the view reads)
            val cardLit = sync && !plain && l.impasto && lights()
            val tex = if (cardLit) litTexture(l, syncOne(l)) else if (sync && plain) syncOne(l) else if (sync) synced(l) else upload(l)
            if (cardLit) GLES20.glUseProgram(blend)
            // (made before the layer's own textures are bound: making it binds it)
            val heights = if (sync && !plain && !cardLit && !(l.litShown) && !l.noTooth) com.ovaviewer.app.paint.RealPaint.toothHeights() else null
            val toothTex = if (heights != null) toothTexture(heights) else 0
            bind(0, accum[at], blend, "dst")
            bind(1, tex, blend, "src")
            GLES20.glUniform1f(GLES20.glGetUniformLocation(blend, "opacity"), l.opacity.coerceIn(0f, 1f))
            // 🧵 the canvas's tooth: thin paint off the gaps between the threads, as the screen's
            // tiles have it (RealPaint.applyTooth) - here as the layer is put on, nothing kept.
            // (A lit layer has it in its light already.)
            if (heights != null) {
                bind(2, toothTex, blend, "heights")
                GLES20.glUniform1f(GLES20.glGetUniformLocation(blend, "tooth"), com.ovaviewer.app.paint.RealPaint.toothGain)
                GLES20.glUniform1f(GLES20.glGetUniformLocation(blend, "toothSide"),
                    com.ovaviewer.app.paint.RealPaint.toothSide(width, height))
                GLES20.glUniform2f(GLES20.glGetUniformLocation(blend, "size"), width.toFloat(), height.toFloat())
            } else GLES20.glUniform1f(GLES20.glGetUniformLocation(blend, "tooth"), 0f)
            GLES20.glUniform1i(GLES20.glGetUniformLocation(blend, "mode"), l.blend.ordinal)
            pass(blend, 1 - at)
            at = 1 - at
        }
        GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
        result = at
        return accum[at]
    }

    private var result = 0

    private var toothId = 0
    private var toothOf: IntArray? = null
    private fun toothTexture(heights: IntArray): Int {
        if (toothId != 0 && toothOf === heights) return toothId
        if (toothId == 0) { val ids = IntArray(1); GLES20.glGenTextures(1, ids, 0); toothId = ids[0] }
        val n = com.ovaviewer.app.paint.RealPaint.HEIGHT_SIZE
        val b = Bitmap.createBitmap(IntArray(n * n) { val v = heights[it] and 255; (0xFF shl 24) or (v shl 16) or (v shl 8) or v },
            n, n, Bitmap.Config.ARGB_8888)
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, toothId)
        GLUtils.texImage2D(GLES20.GL_TEXTURE_2D, 0, b, 0)
        b.recycle()
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_LINEAR)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MAG_FILTER, GLES20.GL_LINEAR)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_S, GLES20.GL_REPEAT)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_T, GLES20.GL_REPEAT)
        toothOf = heights
        return toothId
    }

    private var reliefId = 0
    private var reliefOf: IntArray? = null
    /** 🧵 The weave's relief (RealPaint.reliefPx) as a texture with its halved copies, read between its px (GlLight's Cover). */
    private fun reliefTexture(relief: IntArray): Int {
        if (reliefId != 0 && reliefOf === relief) return reliefId
        if (reliefId == 0) { val ids = IntArray(1); GLES20.glGenTextures(1, ids, 0); reliefId = ids[0] }
        val n = com.ovaviewer.app.paint.RealPaint.RELIEF_SIZE
        val b = Bitmap.createBitmap(IntArray(n * n) { val v = relief[it] and 255; (0xFF shl 24) or (v shl 16) or (v shl 8) or v },
            n, n, Bitmap.Config.ARGB_8888)
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, reliefId)
        GLUtils.texImage2D(GLES20.GL_TEXTURE_2D, 0, b, 0)
        b.recycle()
        GLES20.glGenerateMipmap(GLES20.GL_TEXTURE_2D)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_LINEAR_MIPMAP_NEAREST)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MAG_FILTER, GLES20.GL_LINEAR)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_S, GLES20.GL_REPEAT)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_T, GLES20.GL_REPEAT)
        reliefOf = relief
        return reliefId
    }

    /** The last [compose]'s result read back (ARGB_8888, premultiplied): for saving and the checks. */
    fun read(): Bitmap {
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, accumFbo[result])
        val bytes = ByteBuffer.allocateDirect(width * height * 4).order(ByteOrder.nativeOrder())
        GLES20.glReadPixels(0, 0, width, height, GLES20.GL_RGBA, GLES20.GL_UNSIGNED_BYTE, bytes)
        return Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888).also { it.copyPixelsFromBuffer(bytes) }
    }

    /** The framebuffer holding the last [compose]'s result (to blit to a window). */
    val resultFramebuffer: Int get() = accumFbo[result]

    fun release() {
        GLES20.glDeleteTextures(2, accum, 0)
        if (toothId != 0) { GLES20.glDeleteTextures(1, intArrayOf(toothId), 0); toothId = 0; toothOf = null }
        if (reliefId != 0) { GLES20.glDeleteTextures(1, intArrayOf(reliefId), 0); reliefId = 0; reliefOf = null }
        GLES20.glDeleteFramebuffers(2, accumFbo, 0)
        light?.release(); light = null
        for (t in layerTex.values) {
            if (t.fbo != 0) GLES20.glDeleteFramebuffers(1, intArrayOf(t.fbo), 0)
            if (t.litFbo != 0) GLES20.glDeleteFramebuffers(1, intArrayOf(t.litFbo), 0)
            if (t.lit != 0) GLES20.glDeleteTextures(1, intArrayOf(t.lit), 0)
            GLES20.glDeleteTextures(1, intArrayOf(t.id), 0)
        }
        sourceTex?.let { GLES20.glDeleteTextures(1, intArrayOf(it.id), 0) }
        layerTex.clear(); sourceTex = null
    }

    private companion object {
        const val VERT = """#version 300 es
in vec2 pos;
out vec2 uv;
void main() { uv = pos; gl_Position = vec4(pos * 2.0 - 1.0, 0.0, 1.0); }
"""
        // the picture (colour.a < 0), or a plain colour
        const val FILL = """#version 300 es
precision highp float;
uniform sampler2D src;
uniform vec4 colour;
in vec2 uv;
out vec4 o;
void main() { o = colour.a < 0.0 ? texture(src, uv) : colour; }
"""
        // a layer over what is under it: PaintBlend's modes by their order (Brushes.blendChannel),
        // as the W3C's separable blend modes with alpha - what Android's BlendMode does
        const val BLEND = """#version 300 es
precision highp float;
uniform sampler2D dst;
uniform sampler2D src;
uniform float opacity;
uniform int mode;
uniform sampler2D heights;
uniform float tooth;
uniform float toothSide;
uniform vec2 size;
in vec2 uv;
out vec4 o;
float one(float b, float s) {
    if (mode == 1) return b * s;
    if (mode == 2) return 1.0 - (1.0 - b) * (1.0 - s);
    if (mode == 3) return b < 0.5 ? 2.0 * b * s : 1.0 - 2.0 * (1.0 - b) * (1.0 - s);
    if (mode == 4) {
        if (s <= 0.5) return b - (1.0 - 2.0 * s) * b * (1.0 - b);
        float e = b <= 0.25 ? ((16.0 * b - 12.0) * b + 4.0) * b : sqrt(b);
        return b + (2.0 * s - 1.0) * (e - b);
    }
    if (mode == 5) return s < 0.5 ? 2.0 * b * s : 1.0 - 2.0 * (1.0 - b) * (1.0 - s);
    if (mode == 6) return min(b, s);
    if (mode == 7) return max(b, s);
    if (mode == 8) return s >= 1.0 ? 1.0 : min(1.0, b / (1.0 - s));
    if (mode == 9) return s <= 0.0 ? 0.0 : 1.0 - min(1.0, (1.0 - b) / s);
    if (mode == 10) return abs(b - s);
    return s;
}
void main() {
    vec4 d = texture(dst, uv);
    vec4 s = texture(src, uv);
    if (tooth > 0.0 && s.a > 0.0 && s.a < 1.0) {
        // alpha' = clip((1 + g) alpha - g (1 - h)), h the canvas's height at this pixel
        float hh = texture(heights, ((uv * size - 0.5) / toothSide * 1024.0 + 0.5) / 1024.0).r;
        s *= clamp((1.0 + tooth) * s.a - tooth * (1.0 - hh), 0.0, 1.0) / s.a;
    }
    s *= opacity;
    if (mode == 0) { o = s + d * (1.0 - s.a); return; }
    vec3 sc = s.a > 0.0 ? s.rgb / s.a : vec3(0.0);
    vec3 dc = d.a > 0.0 ? d.rgb / d.a : vec3(0.0);
    vec3 b = vec3(one(dc.r, sc.r), one(dc.g, sc.g), one(dc.b, sc.b));
    o = vec4((1.0 - s.a) * d.rgb + (1.0 - d.a) * s.rgb + s.a * d.a * b, s.a + d.a - s.a * d.a);
}
"""
    }
}
