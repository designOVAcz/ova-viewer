package com.ovaviewer.app.paint.gl

import android.graphics.Bitmap
import android.graphics.Rect
import android.opengl.GLES20
import com.ovaviewer.app.paint.CardSink
import com.ovaviewer.app.paint.PaintLayer
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin

/**
 * 🎮 One stroke drawn into a layer's texture (see CardSink): dabs as quads of the tip's mask,
 * hairs as quads with round ends worked out in the shader - premultiplied, laid over (or, an
 * eraser, taken out) in the order handed in, a touch event's worth in one draw.
 */
internal class GlBrush(
    private val canvas: GlCanvas, private val comp: GlCompositor, private val layer: PaintLayer, private val erase: Boolean,
    // (a blend mode's stroke: laid into a buffer of its own, not the layer - GlBlend, told each box drawn)
    private val into: Int = 0, private val drew: ((Rect) -> Unit)? = null,
) : CardSink {
    private var data = FloatArray(6 * STRIDE * 256)
    private var n = 0                   // floats waiting
    private var mask: Bitmap? = null    // the waiting dabs' tip
    private var speck: Bitmap? = null   // colour jitter, every speck its own: the dabs' colours by the picture's pixel
    private var streak: Bitmap? = null  // ... and the hairs' fine streaks (see CardSink.streaks)
    private var streakMean = 0
    private var x0 = Float.MAX_VALUE; private var y0 = Float.MAX_VALUE
    private var x1 = -Float.MAX_VALUE; private var y1 = -Float.MAX_VALUE
    private var done = false
    // (what the waiting quads cover: told to the compositor when they are drawn - the relief's light)
    private var qx0 = Float.MAX_VALUE; private var qy0 = Float.MAX_VALUE
    private var qx1 = -Float.MAX_VALUE; private var qy1 = -Float.MAX_VALUE
    private val fbo = if (into != 0) into else comp.strokeBegin(layer)

    private fun room(quads: Int) {
        val need = n + quads * 6 * STRIDE
        if (need > data.size) data = data.copyOf(max(need, data.size * 2))
    }

    private fun vertex(x: Float, y: Float, a0: Float, a1: Float, a2: Float, a3: Float, r: Float, g: Float, b: Float, a: Float,
                       fine: Float = 0f) {
        val d = data; var i = n
        d[i++] = x; d[i++] = y; d[i++] = a0; d[i++] = a1; d[i++] = a2; d[i++] = a3
        d[i++] = r; d[i++] = g; d[i++] = b; d[i++] = a; d[i++] = fine
        n = i
        if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y
        if (x < qx0) qx0 = x; if (x > qx1) qx1 = x; if (y < qy0) qy0 = y; if (y > qy1) qy1 = y
    }

    override fun dab(mask: Bitmap, cx: Float, cy: Float, w: Float, h: Float, deg: Float, rgb: Int, alpha: Float) {
        if (done || w <= 0f || h <= 0f || alpha <= 0f) return
        if (this.mask !== mask) { draw(); this.mask = mask }
        room(1)
        val a = alpha.coerceIn(0f, 1f)
        val r = ((rgb shr 16) and 255) / 255f * a; val g = ((rgb shr 8) and 255) / 255f * a; val b = (rgb and 255) / 255f * a
        val rad = Math.toRadians(deg.toDouble())
        val ux = cos(rad).toFloat() * w / 2f; val uy = sin(rad).toFloat() * w / 2f      // half its width, turned
        val vx = -sin(rad).toFloat() * h / 2f; val vy = cos(rad).toFloat() * h / 2f     // half its height
        // corners: (-1,-1) (1,-1) (-1,1) (1,1) of the tip
        fun at(sx: Float, sy: Float) = vertex(cx + ux * sx + vx * sy, cy + uy * sx + vy * sy,
            (sx + 1f) / 2f, (sy + 1f) / 2f, 0f, -1f, r, g, b, a)
        at(-1f, -1f); at(1f, -1f); at(-1f, 1f)
        at(1f, -1f); at(1f, 1f); at(-1f, 1f)
    }

    override fun tri(x0: Float, y0: Float, t0: Float, x1: Float, y1: Float, t1: Float, x2: Float, y2: Float, t2: Float, argb: Int, low: Float) {
        if (done) return
        val a = (argb ushr 24) / 255f
        if (a <= 0f) return
        // (three corners and three more of no size: the buffer is in quads of six)
        room(1)
        val r = ((argb shr 16) and 255) / 255f * a; val g = ((argb shr 8) and 255) / 255f * a; val b = (argb and 255) / 255f * a
        vertex(x0, y0, t0, low, 0f, -2f, r, g, b, a); vertex(x1, y1, t1, low, 0f, -2f, r, g, b, a); vertex(x2, y2, t2, low, 0f, -2f, r, g, b, a)
        vertex(x2, y2, t2, low, 0f, -2f, r, g, b, a); vertex(x2, y2, t2, low, 0f, -2f, r, g, b, a); vertex(x2, y2, t2, low, 0f, -2f, r, g, b, a)
    }

    override fun speckle(tile: Bitmap) {
        if (speck === tile) return
        draw()
        speck = tile
    }

    override fun streaks(tile: Bitmap, mean: Int) {
        if (streak === tile && streakMean == mean) return
        draw()
        streak = tile; streakMean = mean
    }

    override fun lineFine(x0: Float, y0: Float, x1: Float, y1: Float, width: Float, argb: Int, hair: Int) =
        line(x0, y0, x1, y1, width, argb, if (streak != null) (hair % FINE_VARIANTS) + 1f else 0f)

    override fun line(x0: Float, y0: Float, x1: Float, y1: Float, width: Float, argb: Int) = line(x0, y0, x1, y1, width, argb, 0f)

    private fun line(x0: Float, y0: Float, x1: Float, y1: Float, width: Float, argb: Int, fine: Float) {
        if (done) return
        val a = (argb ushr 24) / 255f
        if (a <= 0f || width <= 0f) return
        room(1)
        val r = ((argb shr 16) and 255) / 255f * a; val g = ((argb shr 8) and 255) / 255f * a; val b = (argb and 255) / 255f * a
        val len = hypot(x1 - x0, y1 - y0)
        val dx = if (len > 1e-5f) (x1 - x0) / len else 1f
        val dy = if (len > 1e-5f) (y1 - y0) / len else 0f
        val half = len / 2f
        val rad = width / 2f
        val cx = (x0 + x1) / 2f; val cy = (y0 + y1) / 2f
        val ex = half + rad + 1f       // along, with the round end and a px for its soft edge
        val ey = rad + 1f              // across
        fun at(sx: Float, sy: Float) = vertex(cx + dx * ex * sx - dy * ey * sy, cy + dy * ex * sx + dx * ey * sy,
            ex * sx, ey * sy, half, rad, r, g, b, a, fine)
        at(-1f, -1f); at(1f, -1f); at(-1f, 1f)
        at(1f, -1f); at(1f, 1f); at(-1f, 1f)
    }

    /** The waiting quads drawn into the layer's texture. */
    private fun draw() {
        if (n == 0 || done) { n = 0; return }
        try {
            canvas.makeCurrent()
            val p = canvas.brushProgram()
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, fbo)
            GLES20.glViewport(0, 0, comp.width, comp.height)
            GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
            GLES20.glEnable(GLES20.GL_BLEND)
            GLES20.glBlendEquation(GLES20.GL_FUNC_ADD)
            if (erase) GLES20.glBlendFunc(GLES20.GL_ZERO, GLES20.GL_ONE_MINUS_SRC_ALPHA)
            else GLES20.glBlendFunc(GLES20.GL_ONE, GLES20.GL_ONE_MINUS_SRC_ALPHA)
            GLES20.glUseProgram(p)
            GLES20.glUniform2f(GLES20.glGetUniformLocation(p, "size"), comp.width.toFloat(), comp.height.toFloat())
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
            GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, mask?.let { canvas.maskTexture(it) } ?: canvas.blankTexture())
            GLES20.glUniform1i(GLES20.glGetUniformLocation(p, "mask"), 0)
            GLES20.glActiveTexture(GLES20.GL_TEXTURE1)
            GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, speck?.let { canvas.maskTexture(it) } ?: canvas.blankTexture())
            GLES20.glUniform1i(GLES20.glGetUniformLocation(p, "speck"), 1)
            GLES20.glUniform1i(GLES20.glGetUniformLocation(p, "useSpeck"), if (speck != null) 1 else 0)
            GLES20.glActiveTexture(GLES20.GL_TEXTURE2)
            GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, streak?.let { canvas.maskTexture(it) } ?: canvas.blankTexture())
            GLES20.glUniform1i(GLES20.glGetUniformLocation(p, "streak"), 2)
            GLES20.glUniform3f(GLES20.glGetUniformLocation(p, "streakMean"), ((streakMean shr 16) and 255) / 255f,
                ((streakMean shr 8) and 255) / 255f, (streakMean and 255) / 255f)
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
            GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, canvas.brushBuffer())
            val buf: FloatBuffer = ByteBuffer.allocateDirect(n * 4).order(ByteOrder.nativeOrder()).asFloatBuffer()
            buf.put(data, 0, n).flip()
            GLES20.glBufferData(GLES20.GL_ARRAY_BUFFER, n * 4, buf, GLES20.GL_STREAM_DRAW)
            val pos = GLES20.glGetAttribLocation(p, "pos")
            val arg = GLES20.glGetAttribLocation(p, "arg")
            val col = GLES20.glGetAttribLocation(p, "col")
            val fin = GLES20.glGetAttribLocation(p, "fine")
            GLES20.glEnableVertexAttribArray(pos); GLES20.glVertexAttribPointer(pos, 2, GLES20.GL_FLOAT, false, STRIDE * 4, 0)
            GLES20.glEnableVertexAttribArray(arg); GLES20.glVertexAttribPointer(arg, 4, GLES20.GL_FLOAT, false, STRIDE * 4, 8)
            GLES20.glEnableVertexAttribArray(col); GLES20.glVertexAttribPointer(col, 4, GLES20.GL_FLOAT, false, STRIDE * 4, 24)
            if (fin >= 0) { GLES20.glEnableVertexAttribArray(fin); GLES20.glVertexAttribPointer(fin, 1, GLES20.GL_FLOAT, false, STRIDE * 4, 40) }
            GLES20.glDrawArrays(GLES20.GL_TRIANGLES, 0, n / STRIDE)
            if (qx1 >= qx0) Rect(max(0, qx0.toInt() - 1), max(0, qy0.toInt() - 1),
                min(comp.width, qx1.toInt() + 2), min(comp.height, qy1.toInt() + 2)).let { box ->
                if (drew != null) drew.invoke(box) else comp.strokeDrew(layer, box)
            }
            qx0 = Float.MAX_VALUE; qy0 = Float.MAX_VALUE; qx1 = -Float.MAX_VALUE; qy1 = -Float.MAX_VALUE
            GLES20.glDisableVertexAttribArray(arg); GLES20.glDisableVertexAttribArray(col)
            if (fin >= 0) GLES20.glDisableVertexAttribArray(fin)
            GLES20.glDisable(GLES20.GL_BLEND)
            val err = GLES20.glGetError()
            if (err != GLES20.GL_NO_ERROR) throw IllegalStateException("GL error 0x" + Integer.toHexString(err) + " laying a stroke")
        } catch (t: Throwable) {
            canvas.fail(t)
            abort()
        }
        n = 0
    }

    override fun flush() = draw()

    override fun end() {
        if (done) return
        draw()
        if (done) return
        done = true
        if (into != 0) return           // (its buffer's keeper ends the stroke)
        canvas.strokeOver(this)
        val box = if (x1 < x0) null else Rect(
            max(0, x0.toInt() - 1), max(0, y0.toInt() - 1), min(comp.width, x1.toInt() + 2), min(comp.height, y1.toInt() + 2))
        try {
            canvas.makeCurrent()
            comp.strokeEnd(layer, box)
        } catch (t: Throwable) {
            canvas.fail(t)
            comp.strokeAbort(layer)
        }
    }

    /** Dropped: the layer is as its bitmap has it (sent up again whole). */
    fun abort() {
        if (done) return
        done = true
        n = 0
        if (into == 0) runCatching { comp.strokeAbort(layer) }
    }

    companion object {
        const val STRIDE = 11
        /** 🖌 Fine streaks: how many different runs of them the hairs share. */
        const val FINE_VARIANTS = 16
        const val VERT = """#version 300 es
in vec2 pos;
in vec4 arg;
in vec4 col;
in float fine;
uniform vec2 size;
out vec4 vArg;
out vec4 vCol;
flat out float vFine;
void main() { vArg = arg; vCol = col; vFine = fine; gl_Position = vec4(pos / size * 2.0 - 1.0, 0.0, 1.0); }
"""
        // arg.w < 0: a dab - the tip's mask at arg.xy. Else a hair: arg.xy its own px (along,
        // across) from its middle, arg.z half its length, arg.w half its width - round ends,
        // the edge a pixel soft
        const val FRAG = """#version 300 es
precision highp float;
uniform sampler2D mask;
uniform sampler2D speck;
uniform int useSpeck;
uniform sampler2D streak;
uniform vec3 streakMean;
in vec4 vArg;
in vec4 vCol;
flat in float vFine;
out vec4 o;
void main() {
    float cov;
    // arg.w = -2: a plain triangle fading along arg.x (0: arg.y of its strength .. 1: all of it)
    if (vArg.w < -1.5) { o = vCol * mix(vArg.y, 1.0, clamp(vArg.x, 0.0, 1.0)); return; }
    if (vArg.w < 0.0) cov = texture(mask, vArg.xy).a;
    else cov = clamp(vArg.w + 0.5 - length(vec2(max(abs(vArg.x) - vArg.z, 0.0), vArg.y)), 0.0, 1.0);
    if (useSpeck == 1 && vArg.w < 0.0) {
        // every speck its own colour, fixed to the picture (the tile repeats every 256 px)
        ivec2 q = ivec2(gl_FragCoord.xy) & 255;
        o = vec4(texelFetch(speck, q, 0).rgb, 1.0) * vCol.a * cov;
    } else if (vFine > 0.5 && vArg.w >= 0.0 && vCol.a > 0.0) {
        // 🖌 a hair with fine streaks: across it, a pixel each, the jitter's colours (picked
        // from the speckle by the hair's own number and the streak's place across it) as their
        // difference from their mean, added to the hair's own colour
        int v = int(vFine + 0.5);
        int k = int(floor(vArg.y + vArg.w + 0.5));
        ivec2 q = ivec2((v * 37 + k * 11) & 255, (v * 53 + k * 7) & 255);
        vec3 c = clamp(vCol.rgb / vCol.a + texelFetch(streak, q, 0).rgb - streakMean, 0.0, 1.0);
        o = vec4(c, 1.0) * vCol.a * cov;
    } else o = vCol * cov;
}
"""
    }
}
