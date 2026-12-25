package com.ovaviewer.app.paint.gl

import android.graphics.Bitmap
import android.graphics.Rect
import android.opengl.GLES20
import android.opengl.GLES30
import com.ovaviewer.app.paint.CardSink
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.PaintLayer

/**
 * A stroke in a brush blend mode (Multiply, Screen ...) on the graphics card - Brushes.BlendStroke:
 * the brush's own engine lays its stroke into a buffer of its own (a texture; the same dabs and
 * hairs as any stroke on the card, see GlBrush), and the layer is what is under the stroke (the
 * view up to this layer, plain) mixed with the buffer by the mode, through the stroke's
 * coverage, written opaque - or its own paint as it was where the stroke is not. Mixed in
 * again for the box a touch event's worth covered.
 */
internal class GlBlend(
    private val canvas: GlCanvas, private val comp: GlCompositor, doc: PaintDoc, private val layer: PaintLayer,
    private val mode: Int,
) : CardSink {
    private val W = comp.width
    private val H = comp.height
    private val layerFbo: Int
    private val view: Int
    private val orig: Int
    private val buffer: Int
    private val bufferFbo: Int
    private var done = false
    private var pending: Rect? = null
    private var all: Rect? = null
    private val brush: GlBrush
    private val prog = canvas.blendProgram()

    init {
        val upTo = doc.layers.indexOf(layer).let { if (it < 0) doc.layers.toList() else doc.layers.subList(0, it + 1).toList() }
        comp.compose(doc, upTo, sync = true, plain = true)
        view = GlEnv.texture(W, H, linear = false)
        val vf = GlEnv.framebuffer(view)
        blit(comp.resultFramebuffer, vf)
        layerFbo = comp.strokeBegin(layer)
        orig = GlEnv.texture(W, H, linear = false)
        val of = GlEnv.framebuffer(orig)
        blit(layerFbo, of)
        GLES20.glDeleteFramebuffers(2, intArrayOf(vf, of), 0)
        buffer = GlEnv.texture(W, H, linear = false)
        bufferFbo = GlEnv.framebuffer(buffer)
        GLES20.glViewport(0, 0, W, H)
        GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
        GLES20.glClearColor(0f, 0f, 0f, 0f)
        GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)
        brush = GlBrush(canvas, comp, layer, false, into = bufferFbo) { box ->
            val p = pending
            if (p == null) pending = Rect(box) else p.union(box)
        }
    }

    private fun blit(from: Int, to: Int) {
        GLES30.glBindFramebuffer(GLES30.GL_READ_FRAMEBUFFER, from)
        GLES30.glBindFramebuffer(GLES30.GL_DRAW_FRAMEBUFFER, to)
        GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
        GLES30.glBlitFramebuffer(0, 0, W, H, 0, 0, W, H, GLES20.GL_COLOR_BUFFER_BIT, GLES20.GL_NEAREST)
    }

    override fun dab(mask: Bitmap, cx: Float, cy: Float, w: Float, h: Float, deg: Float, rgb: Int, alpha: Float) =
        brush.dab(mask, cx, cy, w, h, deg, rgb, alpha)
    override fun speckle(tile: Bitmap) = brush.speckle(tile)
    override fun line(x0: Float, y0: Float, x1: Float, y1: Float, width: Float, argb: Int) = brush.line(x0, y0, x1, y1, width, argb)
    override fun streaks(tile: Bitmap, mean: Int) = brush.streaks(tile, mean)
    override fun lineFine(x0: Float, y0: Float, x1: Float, y1: Float, width: Float, argb: Int, hair: Int) =
        brush.lineFine(x0, y0, x1, y1, width, argb, hair)

    /** Watercolour as this stroke's engine: its wash laid into the buffer (see GlWash). */
    fun wash(p: FloatArray, seed: Int, paper: FloatArray, tip: Bitmap?, tipW: Float, tipH: Float): GlWash =
        GlWash(canvas, comp, null, layer, p, seed, paper, tip, tipW, tipH, into = bufferFbo) { box ->
            val q = pending
            if (q == null) pending = Rect(box) else q.union(box)
        }

    override fun flush() {
        if (done) return
        brush.flush()
        val box = pending ?: return
        pending = null
        try {
            canvas.makeCurrent()
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, layerFbo)
            GLES20.glViewport(0, 0, W, H)
            GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
            GLES20.glDisable(GLES20.GL_BLEND)
            GLES20.glUseProgram(prog)
            for ((unit, pair) in listOf("view" to view, "orig" to orig, "stroke" to buffer).withIndex()) {
                GLES20.glActiveTexture(GLES20.GL_TEXTURE0 + unit)
                GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, pair.second)
                GLES20.glUniform1i(GLES20.glGetUniformLocation(prog, pair.first), unit)
            }
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
            GLES20.glUniform1i(GLES20.glGetUniformLocation(prog, "mode"), mode)
            GLES20.glUniform4f(GLES20.glGetUniformLocation(prog, "rect"), box.left.toFloat(), box.top.toFloat(), box.right.toFloat(), box.bottom.toFloat())
            GLES20.glUniform2f(GLES20.glGetUniformLocation(prog, "size"), W.toFloat(), H.toFloat())
            GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, canvas.quadBuffer())
            val pos = GLES20.glGetAttribLocation(prog, "pos")
            GLES20.glEnableVertexAttribArray(pos)
            GLES20.glVertexAttribPointer(pos, 2, GLES20.GL_FLOAT, false, 8, 0)
            GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)
            comp.strokeDrew(layer, box)
            val a = all
            if (a == null) all = Rect(box) else a.union(box)
            val err = GLES20.glGetError()
            if (err != GLES20.GL_NO_ERROR) throw IllegalStateException("GL error 0x" + Integer.toHexString(err) + " mixing a stroke in")
        } catch (t: Throwable) {
            canvas.fail(t); abort()
        }
    }

    private fun free() {
        GLES20.glDeleteFramebuffers(1, intArrayOf(bufferFbo), 0)
        GLES20.glDeleteTextures(3, intArrayOf(view, orig, buffer), 0)
    }

    override fun end() {
        if (done) return
        brush.end()
        flush()
        if (done) return
        done = true
        canvas.blendOver(this)
        try {
            canvas.makeCurrent()
            comp.strokeEnd(layer, all)
            free()
        } catch (t: Throwable) {
            canvas.fail(t); comp.strokeAbort(layer)
        }
    }

    fun abort() {
        if (done) return
        done = true
        runCatching { comp.strokeAbort(layer); free() }
    }

    companion object {
        // PaintBlend's modes by their order, as GlCompositor's (Brushes.blendChannel)
        const val FRAG = """#version 300 es
precision highp float;
uniform sampler2D view;
uniform sampler2D orig;
uniform sampler2D stroke;
uniform int mode;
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
    ivec2 p = ivec2(gl_FragCoord.xy);
    vec4 st = texelFetch(stroke, p, 0);
    if (st.a < 0.002) { o = texelFetch(orig, p, 0); return; }
    vec3 s = st.rgb / st.a;
    vec3 b = texelFetch(view, p, 0).rgb;
    o = vec4(b + (vec3(one(b.r, s.r), one(b.g, s.g), one(b.b, s.b)) - b) * st.a, 1.0);
}
"""
    }
}
