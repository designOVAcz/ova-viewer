package com.ovaviewer.app.paint.gl

import android.graphics.Bitmap
import android.graphics.Rect
import android.opengl.GLES20
import android.opengl.GLES30
import com.ovaviewer.app.paint.CardKnife
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.PaintLayer
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.max
import kotlin.math.min

/**
 * 🔪 The palette knife on the graphics card - Knife.KnifeStroke's drawing: the band between
 * where the blade was and where it is (and the torn lips where it set down and lifted) as
 * triangles filled with the blade's strip (its marbled colour and thickness across), laid into
 * a buffer of its own by *replacing* - pieces that meet build up no seam - and the buffer laid
 * over the layer's paint as it was before the stroke.
 */
internal class GlKnife(
    private val canvas: GlCanvas, private val comp: GlCompositor, private val layer: PaintLayer, private val strip: Bitmap,
) : CardKnife {
    private val W = comp.width
    private val H = comp.height
    private val layerFbo: Int = comp.strokeBegin(layer)
    private val orig: Int
    private val buffer: Int
    private val bufferFbo: Int
    private var done = false
    private var pending: Rect? = null
    private var all: Rect? = null
    private val poly = canvas.knifeProgram()
    private val over = canvas.knifeLayProgram()

    init {
        orig = GlEnv.texture(W, H, linear = false)
        val of = GlEnv.framebuffer(orig)
        GLES30.glBindFramebuffer(GLES30.GL_READ_FRAMEBUFFER, layerFbo)
        GLES30.glBindFramebuffer(GLES30.GL_DRAW_FRAMEBUFFER, of)
        GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
        GLES30.glBlitFramebuffer(0, 0, W, H, 0, 0, W, H, GLES20.GL_COLOR_BUFFER_BIT, GLES20.GL_NEAREST)
        GLES20.glDeleteFramebuffers(1, intArrayOf(of), 0)
        buffer = GlEnv.texture(W, H, linear = false)
        bufferFbo = GlEnv.framebuffer(buffer)
        GLES20.glViewport(0, 0, W, H)
        GLES20.glClearColor(0f, 0f, 0f, 0f)
        GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)
    }

    override fun tris(v: FloatArray, vertices: Int, alpha: Float) {
        if (done || vertices < 3) return
        try {
            canvas.makeCurrent()
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, bufferFbo)
            GLES20.glViewport(0, 0, W, H)
            GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
            GLES20.glDisable(GLES20.GL_BLEND)          // (replacing: no seam where pieces meet)
            GLES20.glUseProgram(poly)
            GLES20.glUniform2f(GLES20.glGetUniformLocation(poly, "size"), W.toFloat(), H.toFloat())
            GLES20.glUniform1f(GLES20.glGetUniformLocation(poly, "alpha"), alpha.coerceIn(0f, 1f))
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
            GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, canvas.maskTexture(strip))
            GLES20.glUniform1i(GLES20.glGetUniformLocation(poly, "strip"), 0)
            GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, canvas.brushBuffer())
            val buf = ByteBuffer.allocateDirect(vertices * 12).order(ByteOrder.nativeOrder()).asFloatBuffer()
            buf.put(v, 0, vertices * 3).flip()
            GLES20.glBufferData(GLES20.GL_ARRAY_BUFFER, vertices * 12, buf, GLES20.GL_STREAM_DRAW)
            val a = GLES20.glGetAttribLocation(poly, "a")
            GLES20.glEnableVertexAttribArray(a)
            GLES20.glVertexAttribPointer(a, 3, GLES20.GL_FLOAT, false, 12, 0)
            GLES20.glDrawArrays(GLES20.GL_TRIANGLES, 0, vertices)
            var x0 = Float.MAX_VALUE; var y0 = Float.MAX_VALUE; var x1 = -Float.MAX_VALUE; var y1 = -Float.MAX_VALUE
            for (i in 0 until vertices) {
                val x = v[i * 3]; val y = v[i * 3 + 1]
                if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y
            }
            val box = Rect(max(0, x0.toInt() - 2), max(0, y0.toInt() - 2), min(W, x1.toInt() + 3), min(H, y1.toInt() + 3))
            if (!box.isEmpty) { val p = pending; if (p == null) pending = box else p.union(box) }
        } catch (t: Throwable) {
            canvas.fail(t); abort()
        }
    }

    /** What the blade laid since last time, over the layer's paint as it was. */
    override fun lay() {
        if (done) return
        val box = pending ?: return
        pending = null
        try {
            canvas.makeCurrent()
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, layerFbo)
            GLES20.glViewport(0, 0, W, H)
            GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
            GLES20.glDisable(GLES20.GL_BLEND)
            GLES20.glUseProgram(over)
            for ((unit, pair) in listOf("orig" to orig, "stroke" to buffer).withIndex()) {
                GLES20.glActiveTexture(GLES20.GL_TEXTURE0 + unit)
                GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, pair.second)
                GLES20.glUniform1i(GLES20.glGetUniformLocation(over, pair.first), unit)
            }
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
            GLES20.glUniform4f(GLES20.glGetUniformLocation(over, "rect"), box.left.toFloat(), box.top.toFloat(), box.right.toFloat(), box.bottom.toFloat())
            GLES20.glUniform2f(GLES20.glGetUniformLocation(over, "size"), W.toFloat(), H.toFloat())
            GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, canvas.quadBuffer())
            val pos = GLES20.glGetAttribLocation(over, "pos")
            GLES20.glEnableVertexAttribArray(pos)
            GLES20.glVertexAttribPointer(pos, 2, GLES20.GL_FLOAT, false, 8, 0)
            GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)
            comp.strokeDrew(layer, box)
            val a = all
            if (a == null) all = Rect(box) else a.union(box)
            val err = GLES20.glGetError()
            if (err != GLES20.GL_NO_ERROR) throw IllegalStateException("GL error 0x" + Integer.toHexString(err) + " under the knife")
        } catch (t: Throwable) {
            canvas.fail(t); abort()
        }
    }

    private fun free() {
        GLES20.glDeleteFramebuffers(1, intArrayOf(bufferFbo), 0)
        GLES20.glDeleteTextures(2, intArrayOf(orig, buffer), 0)
    }

    override fun end() {
        if (done) return
        lay()
        if (done) return
        done = true
        canvas.knifeOver(this)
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
        const val VERT = """#version 300 es
in vec3 a;          // x, y (picture px); how far along the blade, 0 .. 1
uniform vec2 size;
out float u;
void main() { u = a.z; gl_Position = vec4(a.xy / size * 2.0 - 1.0, 0.0, 1.0); }
"""
        const val FRAG = """#version 300 es
precision highp float;
uniform sampler2D strip;
uniform float alpha;
in float u;
out vec4 o;
void main() { o = texture(strip, vec2(clamp(u, 0.0, 1.0), 0.5)) * alpha; }
"""
        const val LAY = """#version 300 es
precision highp float;
uniform sampler2D orig;
uniform sampler2D stroke;
out vec4 o;
void main() {
    ivec2 p = ivec2(gl_FragCoord.xy);
    vec4 s = texelFetch(stroke, p, 0);
    o = s + texelFetch(orig, p, 0) * (1.0 - s.a);
}
"""
    }
}
