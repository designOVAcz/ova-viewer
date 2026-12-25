package com.ovaviewer.app.paint.gl

import android.opengl.EGL14
import android.opengl.EGLSurface
import android.opengl.GLES20
import android.graphics.Bitmap
import android.opengl.GLUtils
import com.ovaviewer.app.paint.Card
import com.ovaviewer.app.paint.CardSink
import com.ovaviewer.app.paint.CardSmudge
import com.ovaviewer.app.paint.CardPixels
import com.ovaviewer.app.paint.CardPush
import com.ovaviewer.app.paint.CardKnife
import com.ovaviewer.app.paint.CardSmear
import com.ovaviewer.app.paint.CardWash
import com.ovaviewer.app.paint.CardDry
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.PaintLayer
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * 🎮 The painting on screen from the graphics card (the GPU canvas's second stone): the
 * picture and its layers put together by [GlCompositor] - the layers as textures, only the box
 * a stroke changed sent up - and shown through the view's pan and zoom on a window's surface
 * (a TextureView under the paint screen's Compose canvas, which keeps the gestures, the canvas's
 * weave, the wet sheen, guides and cursors).
 *
 * All on the thread that calls it (the main thread: the layers' bitmaps are written there, so
 * what is sent up is never half a stroke). Any failure turns it off ([failed]) and the screen
 * draws as before.
 */
class GlCanvas : Card {
    private var env: GlEnv? = null
    private var comp: GlCompositor? = null
    private var surface: EGLSurface = EGL14.EGL_NO_SURFACE
    private var sw = 0
    private var sh = 0
    private var present = 0
    private var quad = 0

    /** Why it is off (an error's text), or null. */
    var failed: String? = null
        private set
    /** The card's name (the first frame on), for the message. */
    val renderer: String get() = env?.renderer ?: "?"
    val ready: Boolean get() = surface != EGL14.EGL_NO_SURFACE && failed == null
    /** Frames shown since it was attached (the checks; the screen's message). */
    var frames = 0
        private set

    /** Show on [native] (a SurfaceTexture / Surface), [w] x [h] px. */
    fun attach(native: Any, w: Int, h: Int) {
        try {
            val e = env ?: GlEnv().also { env = it }
            drop(e)
            surface = e.window(native)
            sw = w; sh = h
            e.current(surface)
            EGL14.eglSwapInterval(e.display, 0)     // (never waits for the screen: the main thread draws)
            if (present == 0) {
                present = GlEnv.program(VERT, FRAG)
                val ids = IntArray(1)
                GLES20.glGenBuffers(1, ids, 0); quad = ids[0]
                GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, quad)
                val v = ByteBuffer.allocateDirect(8 * 4).order(ByteOrder.nativeOrder()).asFloatBuffer()
                v.put(floatArrayOf(0f, 0f, 1f, 0f, 0f, 1f, 1f, 1f)).flip()
                GLES20.glBufferData(GLES20.GL_ARRAY_BUFFER, 32, v, GLES20.GL_STATIC_DRAW)
            }
            frames = 0
        } catch (t: Throwable) {
            failed = t.toString()
        }
    }

    fun resize(w: Int, h: Int) { sw = w; sh = h }

    // -- 🎮 strokes laid on the card (Card: the brushes ask for a sink, see GlBrush) ---------

    private var brushProg = 0
    private var brushBuf = 0
    private var blank = 0
    private val masks = LinkedHashMap<Bitmap, Int>()
    private var live: GlBrush? = null
    /** Strokes laid on the card since it was attached (the checks). */
    var strokes = 0
        private set

    internal fun makeCurrent() { env!!.current(surface) }
    internal fun fail(t: Throwable) { if (failed == null) failed = t.toString() }
    internal fun strokeOver(b: GlBrush) { if (live === b) live = null }

    internal fun brushProgram(): Int {
        if (brushProg == 0) brushProg = GlEnv.program(GlBrush.VERT, GlBrush.FRAG)
        return brushProg
    }

    internal fun brushBuffer(): Int {
        if (brushBuf == 0) { val ids = IntArray(1); GLES20.glGenBuffers(1, ids, 0); brushBuf = ids[0] }
        return brushBuf
    }

    internal fun blankTexture(): Int {
        if (blank == 0) blank = GlEnv.texture(1, 1)
        return blank
    }

    /** A tip's mask as a texture (kept: a tip's few sizes, the round dab). */
    internal fun maskTexture(b: Bitmap): Int {
        masks[b]?.let { return it }
        val ids = IntArray(1)
        GLES20.glGenTextures(1, ids, 0)
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, ids[0])
        GLES20.glPixelStorei(GLES20.GL_UNPACK_ALIGNMENT, 1)
        GLUtils.texImage2D(GLES20.GL_TEXTURE_2D, 0, b, 0)
        GLES20.glPixelStorei(GLES20.GL_UNPACK_ALIGNMENT, 4)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_LINEAR)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MAG_FILTER, GLES20.GL_LINEAR)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_S, GLES20.GL_CLAMP_TO_EDGE)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_T, GLES20.GL_CLAMP_TO_EDGE)
        masks[b] = ids[0]
        while (masks.size > 48) {
            val old = masks.keys.first()
            GLES20.glDeleteTextures(1, intArrayOf(masks.remove(old)!!), 0)
        }
        return ids[0]
    }

    private fun compositor(doc: PaintDoc): GlCompositor {
        var c = comp
        if (c == null || c.width != doc.width || c.height != doc.height) {
            live = null
            c?.release()
            c = GlCompositor(doc.width, doc.height)
            comp = c
        }
        return c
    }

    override fun sink(doc: PaintDoc, layer: PaintLayer, erase: Boolean): CardSink? {
        if (!ready) return null
        return try {
            makeCurrent()
            abort()
            GlBrush(this, compositor(doc), layer, erase).also { live = it; strokes++ }
        } catch (t: Throwable) {
            fail(t); null
        }
    }

    override fun abort() {
        live?.abort()
        live = null
        liveSmudge?.abort()
        liveSmudge = null
        livePixels?.abort()
        livePixels = null
        livePush?.abort()
        livePush = null
        liveBlend?.abort()
        liveBlend = null
        livePlough?.abort()
        livePlough = null
        liveKnife?.abort()
        liveKnife = null
        liveSmear?.abort()
        liveSmear = null
        liveWash?.abort()
        liveWash = null
        liveDry?.abort()
        liveDry = null
    }

    private val dryProgs = IntArray(2)
    private var grainTex = 0
    private var liveDry: GlDry? = null
    /** The dry media's programs: 0 the dab, 1 the mark. */
    internal fun dryProgram(i: Int): Int {
        if (dryProgs[i] == 0) dryProgs[i] = GlEnv.program(GlPixels.VERT, if (i == 0) GlDry.DAB else GlDry.MARK)
        return dryProgs[i]
    }
    /** The paper's grain (paint/GrainTile) as a repeating texture. */
    internal fun grainTexture(): Int {
        if (grainTex != 0) return grainTex
        val n = com.ovaviewer.app.paint.GrainTile.SIZE
        val tile = com.ovaviewer.app.paint.GrainTile.tile
        val bytes = java.nio.ByteBuffer.allocateDirect(n * n).order(java.nio.ByteOrder.nativeOrder())
        for (i in 0 until n * n) bytes.put((tile[i] * 255f + 0.5f).toInt().toByte())
        bytes.flip()
        val ids = IntArray(1)
        GLES20.glGenTextures(1, ids, 0)
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, ids[0])
        GLES20.glPixelStorei(GLES20.GL_UNPACK_ALIGNMENT, 1)
        GLES20.glTexImage2D(GLES20.GL_TEXTURE_2D, 0, android.opengl.GLES30.GL_R8, n, n, 0, android.opengl.GLES30.GL_RED, GLES20.GL_UNSIGNED_BYTE, bytes)
        GLES20.glPixelStorei(GLES20.GL_UNPACK_ALIGNMENT, 4)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_LINEAR)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MAG_FILTER, GLES20.GL_LINEAR)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_S, GLES20.GL_REPEAT)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_T, GLES20.GL_REPEAT)
        grainTex = ids[0]
        return grainTex
    }
    internal fun dryOver(d: GlDry) { if (liveDry === d) liveDry = null }

    override fun dry(doc: PaintDoc, layer: PaintLayer, kind: Int, rgb: Int, p: FloatArray): CardDry? {
        if (!ready) return null
        return try {
            makeCurrent()
            abort()
            GlDry(this, compositor(doc), layer, kind, rgb, p).also { liveDry = it; strokes++ }
        } catch (t: Throwable) {
            android.util.Log.w("OvaGl", "a dry stroke on the card: $t")
            while (GLES20.glGetError() != GLES20.GL_NO_ERROR) { /* cleared */ }
            runCatching { compositor(doc).strokeAbort(layer) }
            null
        }
    }

    private val washProgs = IntArray(4)
    private var liveWash: GlWash? = null
    /** Watercolour's programs: 0 the dab, 1 the wet area, 2 its blur, 3 the lay. */
    internal fun washProgram(i: Int): Int {
        if (washProgs[i] == 0) washProgs[i] = GlEnv.program(GlPixels.VERT,
            when (i) { 0 -> GlWash.DAB; 1 -> GlWash.AREA; 2 -> GlWash.BLUR; else -> GlWash.LAY })
        return washProgs[i]
    }
    internal fun washOver(w: GlWash) { if (liveWash === w) liveWash = null }

    override fun washInto(blend: CardSink, p: FloatArray, seed: Int, paper: FloatArray, tip: Bitmap?, tipW: Float, tipH: Float): CardWash? {
        val b = blend as? GlBlend ?: return null
        if (!ready) return null
        return try {
            makeCurrent()
            b.wash(p, seed, paper, tip, tipW, tipH)
        } catch (t: Throwable) {
            android.util.Log.w("OvaGl", "a wash in a blend mode on the card: $t")
            while (GLES20.glGetError() != GLES20.GL_NO_ERROR) { /* cleared */ }
            null
        }
    }

    override fun wash(doc: PaintDoc, layer: PaintLayer, p: FloatArray, seed: Int, paper: FloatArray,
                      tip: Bitmap?, tipW: Float, tipH: Float): CardWash? {
        if (!ready) return null
        return try {
            makeCurrent()
            abort()
            GlWash(this, compositor(doc), doc, layer, p, seed, paper, tip, tipW, tipH).also { liveWash = it; strokes++ }
        } catch (t: Throwable) {
            android.util.Log.w("OvaGl", "a wash on the card: $t")
            while (GLES20.glGetError() != GLES20.GL_NO_ERROR) { /* cleared */ }
            runCatching { compositor(doc).strokeAbort(layer) }
            null
        }
    }

    private var smearProg = 0
    private var smearPointsProg = 0
    private var waterBlurProg = 0
    private var waterMixProg = 0
    private var liveSmear: GlSmear? = null
    internal fun smearProgram(): Int { if (smearProg == 0) smearProg = GlEnv.program(GlSmear.VERT, GlSmear.HAIRS); return smearProg }
    internal fun smearPointsProgram(): Int { if (smearPointsProg == 0) smearPointsProg = GlEnv.program(GlSmear.POINT_VERT, GlSmear.POINT_FRAG); return smearPointsProg }
    internal fun waterBlurProgram(): Int { if (waterBlurProg == 0) waterBlurProg = GlEnv.program(GlPixels.VERT, GlWater.BLUR); return waterBlurProg }
    internal fun waterMixProgram(): Int { if (waterMixProg == 0) waterMixProg = GlEnv.program(GlPixels.VERT, GlWater.MIX); return waterMixProg }
    internal fun smearOver(s: GlSmear) { if (liveSmear === s) liveSmear = null }

    override fun smear(doc: PaintDoc, layer: PaintLayer, n: Int, rim: FloatArray, edge: Float, grab: Float): CardSmear? {
        if (!ready) return null
        return try {
            makeCurrent()
            abort()
            GlSmear(this, compositor(doc), doc, layer, n, rim, edge, grab).also { liveSmear = it; strokes++ }
        } catch (t: Throwable) {
            android.util.Log.w("OvaGl", "smear on the card: $t")
            while (GLES20.glGetError() != GLES20.GL_NO_ERROR) { /* cleared */ }
            runCatching { compositor(doc).strokeAbort(layer) }
            null
        }
    }

    override fun soften(doc: PaintDoc, layer: PaintLayer, path: FloatArray, pathN: Int, reach: Float, size: Float, water: Float): Boolean {
        if (!ready) return false
        return try {
            makeCurrent()
            abort()
            GlWater.soften(this, compositor(doc), layer, path, pathN, reach, size, water)
            strokes++
            true
        } catch (t: Throwable) {
            android.util.Log.w("OvaGl", "water on the card: $t")
            while (GLES20.glGetError() != GLES20.GL_NO_ERROR) { /* cleared */ }
            false
        }
    }

    private var knifeProg = 0
    private var knifeLayProg = 0
    private var liveKnife: GlKnife? = null
    internal fun knifeProgram(): Int { if (knifeProg == 0) knifeProg = GlEnv.program(GlKnife.VERT, GlKnife.FRAG); return knifeProg }
    internal fun knifeLayProgram(): Int { if (knifeLayProg == 0) knifeLayProg = GlEnv.program(GlPixels.VERT, GlKnife.LAY); return knifeLayProg }
    internal fun knifeOver(k: GlKnife) { if (liveKnife === k) liveKnife = null }

    override fun knife(doc: PaintDoc, layer: PaintLayer, strip: Bitmap): CardKnife? {
        if (!ready) return null
        return try {
            makeCurrent()
            abort()
            GlKnife(this, compositor(doc), layer, strip).also { liveKnife = it; strokes++ }
        } catch (t: Throwable) {
            android.util.Log.w("OvaGl", "the knife on the card: $t")
            while (GLES20.glGetError() != GLES20.GL_NO_ERROR) { /* cleared */ }
            runCatching { compositor(doc).strokeAbort(layer) }
            null
        }
    }

    private var blendProg = 0
    private var liveBlend: GlBlend? = null
    internal fun blendProgram(): Int { if (blendProg == 0) blendProg = GlEnv.program(GlPixels.VERT, GlBlend.FRAG); return blendProg }
    internal fun blendOver(b: GlBlend) { if (liveBlend === b) liveBlend = null }

    override fun blend(doc: PaintDoc, layer: PaintLayer, mode: Int): CardSink? {
        if (!ready) return null
        return try {
            makeCurrent()
            abort()
            GlBlend(this, compositor(doc), doc, layer, mode).also { liveBlend = it; strokes++ }
        } catch (t: Throwable) {
            android.util.Log.w("OvaGl", "a blend mode's stroke on the card: $t")
            while (GLES20.glGetError() != GLES20.GL_NO_ERROR) { /* cleared */ }
            runCatching { compositor(doc).strokeAbort(layer) }
            null
        }
    }

    private val ploughProgs = IntArray(4)
    private var livePlough: GlPlough? = null
    private var ploughCan: Boolean? = null
    /** ⛰ The push's programs: 0 scrape and scatter (points), 1 compose, 2 copy, 3 lay the stroke over. */
    internal fun ploughProgram(i: Int): Int {
        if (ploughProgs[i] == 0) ploughProgs[i] = when (i) {
            0 -> GlEnv.program(GlPlough.SCATTER_V, GlPlough.SCATTER_F)
            1 -> GlEnv.program(GlPixels.VERT, GlPlough.COMPOSE)
            2 -> GlEnv.program(GlPixels.VERT, GlPlough.COPY)
            else -> GlEnv.program(GlPixels.VERT, GlPlough.LAY)
        }
        // (the points read no attributes: none left on from another pass)
        if (i == 0) for (a in 0 until 4) GLES20.glDisableVertexAttribArray(a)
        return ploughProgs[i]
    }
    internal fun ploughOver(p: GlPlough) { if (livePlough === p) livePlough = null }
    private var ploughIdx = 0
    private var ploughIdxN = 0
    /** A buffer of the numbers 0 .. at least [n] - 1 (floats): the push's points, one a pixel. */
    internal fun ploughIndices(n: Int): Int {
        if (ploughIdx == 0) { val ids = IntArray(1); GLES20.glGenBuffers(1, ids, 0); ploughIdx = ids[0] }
        if (n > ploughIdxN) {
            val m = maxOf(n, ploughIdxN * 2, 65536)
            val fb = java.nio.ByteBuffer.allocateDirect(m * 4).order(java.nio.ByteOrder.nativeOrder()).asFloatBuffer()
            for (i in 0 until m) fb.put(i.toFloat())
            fb.flip()
            GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, ploughIdx)
            GLES20.glBufferData(GLES20.GL_ARRAY_BUFFER, m * 4, fb, GLES20.GL_STATIC_DRAW)
            ploughIdxN = m
        }
        return ploughIdx
    }

    override fun plough(doc: PaintDoc, layer: PaintLayer): CardSink? {
        if (!ready) return null
        return try {
            makeCurrent()
            // (half floats it can draw into and add up: the impasto light's, and blending them)
            val can = ploughCan ?: run {
                val ext = GLES20.glGetString(GLES20.GL_EXTENSIONS) ?: ""
                val version = GLES20.glGetString(GLES20.GL_VERSION) ?: ""
                (ext.contains("GL_EXT_color_buffer_half_float") || ext.contains("GL_EXT_color_buffer_float") ||
                    version.contains("OpenGL ES 3.2")) && compositor(doc).lights()
            }.also { ploughCan = it }
            if (!can) return null
            abort()
            GlPlough(this, compositor(doc), layer).also { livePlough = it; strokes++ }
        } catch (t: Throwable) {
            android.util.Log.w("OvaGl", "an impasto stroke's push on the card: $t")
            while (GLES20.glGetError() != GLES20.GL_NO_ERROR) { /* cleared */ }
            runCatching { compositor(doc).strokeAbort(layer) }
            null
        }
    }

    private var pushProg = 0
    private var livePush: GlPush? = null
    internal fun pushProgram(): Int { if (pushProg == 0) pushProg = GlEnv.program(GlPush.VERT, GlPush.FRAG); return pushProg }
    internal fun pushOver(p: GlPush) { if (livePush === p) livePush = null }

    override fun push(doc: PaintDoc, layer: PaintLayer, r: Int, ice: Float, tip: Bitmap?, tipW: Float, tipH: Float): CardPush? {
        if (!ready) return null
        return try {
            makeCurrent()
            abort()
            GlPush(this, compositor(doc), doc, layer, r, ice, tip, tipW, tipH).also { livePush = it; strokes++ }
        } catch (t: Throwable) {
            android.util.Log.w("OvaGl", "push on the card: $t")
            while (GLES20.glGetError() != GLES20.GL_NO_ERROR) { /* cleared */ }
            runCatching { compositor(doc).strokeAbort(layer) }
            null
        }
    }

    private var pixProg = 0
    private var pixDabProg = 0
    private var livePixels: GlPixels? = null
    internal fun pixelsProgram(): Int { if (pixProg == 0) pixProg = GlEnv.program(GlPixels.VERT, GlPixels.FRAG); return pixProg }
    internal fun pixelsDabProgram(): Int { if (pixDabProg == 0) pixDabProg = GlEnv.program(GlPixels.VERT, GlPixels.DAB); return pixDabProg }
    internal fun pixelsOver(p: GlPixels) { if (livePixels === p) livePixels = null }
    private var sharpPassProg = 0
    private var sharpComboProg = 0
    internal fun sharpPassProgram(): Int { if (sharpPassProg == 0) sharpPassProg = GlEnv.program(GlPixels.VERT, GlPixels.SHARP_PASS); return sharpPassProg }
    internal fun sharpComboProgram(): Int { if (sharpComboProg == 0) sharpComboProg = GlEnv.program(GlPixels.VERT, GlPixels.SHARP_COMBINE); return sharpComboProg }

    override fun pixels(doc: PaintDoc, layer: PaintLayer, kind: Int, ints: IntArray, floats: FloatArray,
                        tip: Bitmap?, tipW: Float, tipH: Float): CardPixels? {
        if (!ready) return null
        return try {
            makeCurrent()
            abort()
            GlPixels(this, compositor(doc), doc, layer, kind, ints, floats, tip, tipW, tipH).also { livePixels = it; strokes++ }
        } catch (t: Throwable) {
            android.util.Log.w("OvaGl", "an effect brush on the card: $t")
            while (GLES20.glGetError() != GLES20.GL_NO_ERROR) { /* cleared */ }
            runCatching { compositor(doc).strokeAbort(layer) }
            null
        }
    }

    private var smudgeProg = 0
    private var liveSmudge: GlSmudge? = null
    internal fun smudgeProgram(): Int {
        if (smudgeProg == 0) smudgeProg = GlEnv.program(GlSmudge.VERT, GlSmudge.frag())
        return smudgeProg
    }
    internal fun quadBuffer(): Int = quad
    internal fun smudgeOver(s: GlSmudge) { if (liveSmudge === s) liveSmudge = null }

    override fun smudge(doc: PaintDoc, layer: PaintLayer, r: Int, blend: Boolean, pigment: Boolean, strength: Float,
                        tip: Bitmap?, tipW: Float, tipH: Float): CardSmudge? {
        if (!ready) return null
        return try {
            makeCurrent()
            abort()
            GlSmudge(this, compositor(doc), doc, layer, r, blend, pigment, strength, tip, tipW, tipH).also { liveSmudge = it; strokes++ }
        } catch (t: Throwable) {
            // (a brush the card could not start is laid as before: the canvas itself goes on)
            android.util.Log.w("OvaGl", "smudge on the card: $t")
            while (GLES20.glGetError() != GLES20.GL_NO_ERROR) { /* cleared */ }
            runCatching { compositor(doc).strokeAbort(layer) }
            null
        }
    }

    override fun lights(doc: PaintDoc): Boolean {
        if (!ready) return false
        return try { makeCurrent(); compositor(doc).lights() } catch (t: Throwable) { false }
    }

    private fun drop(e: GlEnv) {
        if (surface != EGL14.EGL_NO_SURFACE) {
            runCatching { e.current(); e.destroy(surface) }
            surface = EGL14.EGL_NO_SURFACE
        }
    }

    /** The window's surface is going. */
    fun detach() { env?.let { drop(it) } }

    /**
     * [doc] shown with its picture's corners at ([left], [top]) - ([right], [bottom]) of the
     * surface, px. [paint]: with its layers (false: the picture alone). [nearest]: close up,
     * the pixels as they are. False when it could not (then [failed] says why).
     */
    fun render(doc: PaintDoc, left: Float, top: Float, right: Float, bottom: Float,
               nearest: Boolean, paint: Boolean): Boolean {
        val e = env ?: return false
        if (!ready || sw <= 0 || sh <= 0) return false
        try {
            e.current(surface)
            val c = compositor(doc)
            val tex = c.compose(doc, if (paint) doc.layers else emptyList(), sync = true)
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, 0)
            GLES20.glViewport(0, 0, sw, sh)
            GLES20.glDisable(GLES20.GL_BLEND)
            GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
            GLES20.glClearColor(0f, 0f, 0f, 0f)
            GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)
            GLES20.glUseProgram(present)
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
            GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, tex)
            val f = if (nearest) GLES20.GL_NEAREST else GLES20.GL_LINEAR
            GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MIN_FILTER, f)
            GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MAG_FILTER, f)
            GLES20.glUniform1i(GLES20.glGetUniformLocation(present, "src"), 0)
            // (the surface's row 0 is its bottom; the painting's textures have the top in row 0)
            GLES20.glUniform4f(GLES20.glGetUniformLocation(present, "rect"),
                left / sw * 2f - 1f, 1f - top / sh * 2f, right / sw * 2f - 1f, 1f - bottom / sh * 2f)
            GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, quad)
            val pos = GLES20.glGetAttribLocation(present, "pos")
            GLES20.glEnableVertexAttribArray(pos)
            GLES20.glVertexAttribPointer(pos, 2, GLES20.GL_FLOAT, false, 8, 0)
            GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)
            // (the compositor's own passes sample it bilinear)
            GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_LINEAR)
            GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MAG_FILTER, GLES20.GL_LINEAR)
            val err = GLES20.glGetError()
            if (err != GLES20.GL_NO_ERROR) throw IllegalStateException("GL error 0x" + Integer.toHexString(err))
            e.swap(surface)
            frames++
            return true
        } catch (t: Throwable) {
            failed = t.toString()
            return false
        }
    }

    fun release() {
        val e = env ?: return
        runCatching {
            e.current()
            comp?.release()
            if (present != 0) GLES20.glDeleteProgram(present)
            if (brushProg != 0) GLES20.glDeleteProgram(brushProg)
            if (smudgeProg != 0) GLES20.glDeleteProgram(smudgeProg)
            if (pixProg != 0) GLES20.glDeleteProgram(pixProg)
            if (pushProg != 0) GLES20.glDeleteProgram(pushProg)
            if (blendProg != 0) GLES20.glDeleteProgram(blendProg)
            if (knifeProg != 0) GLES20.glDeleteProgram(knifeProg)
            for (p in intArrayOf(smearProg, smearPointsProg, waterBlurProg, waterMixProg)) if (p != 0) GLES20.glDeleteProgram(p)
            for (p in washProgs) if (p != 0) GLES20.glDeleteProgram(p)
            for (p in dryProgs) if (p != 0) GLES20.glDeleteProgram(p)
            if (grainTex != 0) GLES20.glDeleteTextures(1, intArrayOf(grainTex), 0)
            if (knifeLayProg != 0) GLES20.glDeleteProgram(knifeLayProg)
            if (pixDabProg != 0) GLES20.glDeleteProgram(pixDabProg)
            if (brushBuf != 0) GLES20.glDeleteBuffers(1, intArrayOf(brushBuf), 0)
            if (blank != 0) GLES20.glDeleteTextures(1, intArrayOf(blank), 0)
            for (id in masks.values) GLES20.glDeleteTextures(1, intArrayOf(id), 0)
            if (quad != 0) GLES20.glDeleteBuffers(1, intArrayOf(quad), 0)
        }
        comp = null; present = 0; quad = 0; brushProg = 0; brushBuf = 0; blank = 0; masks.clear(); live = null; smudgeProg = 0; liveSmudge = null; pixProg = 0; pixDabProg = 0; livePixels = null; pushProg = 0; livePush = null; blendProg = 0; liveBlend = null; knifeProg = 0; knifeLayProg = 0; liveKnife = null; smearProg = 0; smearPointsProg = 0; waterBlurProg = 0; waterMixProg = 0; liveSmear = null; washProgs.fill(0); liveWash = null; dryProgs.fill(0); grainTex = 0; liveDry = null
        drop(e)
        runCatching { e.release() }
        env = null
    }

    private companion object {
        const val VERT = """#version 300 es
in vec2 pos;
uniform vec4 rect;      // left, top, right, bottom in clip space
out vec2 uv;
void main() { uv = pos; gl_Position = vec4(mix(rect.x, rect.z, pos.x), mix(rect.y, rect.w, pos.y), 0.0, 1.0); }
"""
        const val FRAG = """#version 300 es
precision highp float;
uniform sampler2D src;
in vec2 uv;
out vec4 o;
void main() { o = texture(src, uv); }
"""
    }
}
