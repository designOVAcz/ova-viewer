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
    private class Tex(val id: Int) { var gen = -1 }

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

    /** A layer gone (deleted, merged away): its texture freed. */
    fun forget(layer: PaintLayer) {
        layerTex.remove(layer)?.let { GLES20.glDeleteTextures(1, intArrayOf(it.id), 0) }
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
     */
    fun compose(doc: PaintDoc, layers: List<PaintLayer> = doc.layers): Int {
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
            val tex = upload(l)
            bind(0, accum[at], blend, "dst")
            bind(1, tex, blend, "src")
            GLES20.glUniform1f(GLES20.glGetUniformLocation(blend, "opacity"), l.opacity.coerceIn(0f, 1f))
            GLES20.glUniform1i(GLES20.glGetUniformLocation(blend, "mode"), l.blend.ordinal)
            pass(blend, 1 - at)
            at = 1 - at
        }
        GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
        result = at
        return accum[at]
    }

    private var result = 0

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
        GLES20.glDeleteFramebuffers(2, accumFbo, 0)
        for (t in layerTex.values) GLES20.glDeleteTextures(1, intArrayOf(t.id), 0)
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
    vec4 s = texture(src, uv) * opacity;
    if (mode == 0) { o = s + d * (1.0 - s.a); return; }
    vec3 sc = s.a > 0.0 ? s.rgb / s.a : vec3(0.0);
    vec3 dc = d.a > 0.0 ? d.rgb / d.a : vec3(0.0);
    vec3 b = vec3(one(dc.r, sc.r), one(dc.g, sc.g), one(dc.b, sc.b));
    o = vec4((1.0 - s.a) * d.rgb + (1.0 - d.a) * s.rgb + s.a * d.a * b, s.a + d.a - s.a * d.a);
}
"""
    }
}
