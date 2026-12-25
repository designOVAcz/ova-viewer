package com.ovaviewer.app.paint.gl

import android.graphics.Rect
import android.opengl.GLES20
import android.opengl.GLES30
import com.ovaviewer.app.paint.PaintLayer
import kotlin.math.ceil
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min

/**
 * Water alone on the graphics card - RealPaint.Bleed.soften: under the water's way the paint
 * runs, each pixel taken towards the paint spread round it (premultiplied: colour and coverage
 * flow together), more with more water, fading out at the water's edge.
 *
 * The spread on a small copy, as the CPU's: the layer copied with its mipmaps (a cell of the
 * small copy an area's average), blurred across then down there; the water's way as discs into
 * a small mask, blurred too; one pass over the stroke's box mixes them in.
 */
internal object GlWater {
    fun soften(canvas: GlCanvas, comp: GlCompositor, layer: PaintLayer, path: FloatArray, pathN: Int,
               reach: Float, size: Float, water: Float) {
        if (water <= 0f || pathN <= 0) return
        val W = comp.width; val H = comp.height
        val sigma = max(1.5f, size * (0.05f + 0.22f * water))
        val s = max(1, (sigma / 3f).toInt())
        val lw = (W + s - 1) / s; val lh = (H + s - 1) / s
        if (lw < 2 || lh < 2) return
        val layerFbo = comp.strokeBegin(layer)
        val made = ArrayList<Int>(); val fbos = ArrayList<Int>()
        try {
            // the layer as it was (the last pass reads it while it writes the layer)
            val copy = GlEnv.texture(W, H, linear = true); made += copy
            val cf = GlEnv.framebuffer(copy); fbos += cf
            GLES30.glBindFramebuffer(GLES30.GL_READ_FRAMEBUFFER, layerFbo)
            GLES30.glBindFramebuffer(GLES30.GL_DRAW_FRAMEBUFFER, cf)
            GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
            GLES30.glBlitFramebuffer(0, 0, W, H, 0, 0, W, H, GLES20.GL_COLOR_BUFFER_BIT, GLES20.GL_NEAREST)
            // the small copies: the paint (two, for the blur's two ways) and the water's mask (two)
            val small = IntArray(4) { GlEnv.texture(lw, lh, linear = true).also { t -> made += t } }
            val smallFbo = IntArray(4) { GlEnv.framebuffer(small[it]).also { f -> fbos += f } }
            GLES20.glViewport(0, 0, lw, lh)
            GLES20.glClearColor(0f, 0f, 0f, 0f)
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, smallFbo[2]); GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)

            fun quad(p: Int, x0: Float, y0: Float, x1: Float, y1: Float, tw: Int, th: Int) {
                GLES20.glUniform4f(GLES20.glGetUniformLocation(p, "rect"), x0, y0, x1, y1)
                GLES20.glUniform2f(GLES20.glGetUniformLocation(p, "size"), tw.toFloat(), th.toFloat())
                GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, canvas.quadBuffer())
                val pos = GLES20.glGetAttribLocation(p, "pos")
                GLES20.glEnableVertexAttribArray(pos)
                GLES20.glVertexAttribPointer(pos, 2, GLES20.GL_FLOAT, false, 8, 0)
                GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)
            }
            // the water's way: discs, the strongest (points far closer than the reach mark nothing new)
            val dab = canvas.pixelsDabProgram()
            GLES20.glUseProgram(dab)
            GLES20.glEnable(GLES20.GL_BLEND); GLES20.glBlendEquation(GLES30.GL_MAX); GLES20.glBlendFunc(GLES20.GL_ONE, GLES20.GL_ONE)
            GLES20.glUniform4f(GLES20.glGetUniformLocation(dab, "shape"), 0f, 0f, 1f, 0f)
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0); GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, canvas.blankTexture())
            GLES20.glUniform1i(GLES20.glGetUniformLocation(dab, "tipTex"), 0)
            val rr = max(1f, reach / s)
            var lx = Float.NaN; var ly = 0f
            var x0 = Float.MAX_VALUE; var y0 = Float.MAX_VALUE; var x1 = -Float.MAX_VALUE; var y1 = -Float.MAX_VALUE
            for (q in 0 until pathN) {
                val px = path[2 * q]; val py = path[2 * q + 1]
                x0 = min(x0, px); y0 = min(y0, py); x1 = max(x1, px); y1 = max(y1, py)
                val qx = px / s; val qy = py / s
                if (!lx.isNaN() && hypot(qx - lx, qy - ly) < rr * 0.2f && q != pathN - 1) continue
                lx = qx; ly = qy
                // (a quarter wider than the reach: the dab's rim is soft over its last quarter)
                GLES20.glUniform4f(GLES20.glGetUniformLocation(dab, "dab"), qx, qy, rr * 1.12f, 1f)
                quad(dab, qx - rr * 1.12f - 1f, qy - rr * 1.12f - 1f, qx + rr * 1.12f + 1f, qy + rr * 1.12f + 1f, lw, lh)
            }
            GLES20.glBlendEquation(GLES20.GL_FUNC_ADD); GLES20.glDisable(GLES20.GL_BLEND)
            // blurred: the paint from the mipmapped copy, across then down; the mask likewise
            val blur = canvas.waterBlurProgram()
            GLES20.glUseProgram(blur)
            fun pass(src: Int, dst: Int, dx: Float, dy: Float, l: Float, taps: Float) {
                GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, smallFbo[dst])
                GLES20.glActiveTexture(GLES20.GL_TEXTURE0); GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, src)
                GLES20.glUniform1i(GLES20.glGetUniformLocation(blur, "src"), 0)
                GLES20.glUniform4f(GLES20.glGetUniformLocation(blur, "dir"), dx, dy, l, taps)
                quad(blur, 0f, 0f, lw.toFloat(), lh.toFloat(), lw, lh)
            }
            val cells = max(1f, sigma * 1.1f / s)        // the spread, in cells (three box runs of ~sigma / s)
            // (a cell: its s x s texels of the layer averaged - then blurred across, and down)
            pass(copy, 3, 0f, 0f, s.toFloat(), 0f)
            pass(small[3], 0, 1f / lw, 0f, 0f, cells)
            pass(small[0], 1, 0f, 1f / lh, 0f, cells)
            pass(small[2], 3, 1f / lw, 0f, 0f, max(1f, cells * 0.5f))
            pass(small[3], 2, 0f, 1f / lh, 0f, max(1f, cells * 0.5f))
            // mixed in over the stroke's box
            val pad = (sigma * 3f).toInt() + 2 + reach.toInt()
            val box = Rect(max(0, x0.toInt() - pad), max(0, y0.toInt() - pad), min(W, x1.toInt() + pad + 1), min(H, y1.toInt() + pad + 1))
            if (!box.isEmpty) {
                val mix = canvas.waterMixProgram()
                GLES20.glUseProgram(mix)
                GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, layerFbo)
                GLES20.glViewport(0, 0, W, H)
                for ((unit, pair) in listOf("paint" to copy, "spread" to small[1], "mask" to small[2]).withIndex()) {
                    GLES20.glActiveTexture(GLES20.GL_TEXTURE0 + unit)
                    GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, pair.second)
                    GLES20.glUniform1i(GLES20.glGetUniformLocation(mix, pair.first), unit)
                }
                GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
                GLES20.glUniform1f(GLES20.glGetUniformLocation(mix, "amount"), 0.3f + 0.65f * water.coerceIn(0f, 1f))
                quad(mix, box.left.toFloat(), box.top.toFloat(), box.right.toFloat(), box.bottom.toFloat(), W, H)
                comp.strokeDrew(layer, box)
            }
            val err = GLES20.glGetError()
            if (err != GLES20.GL_NO_ERROR) throw IllegalStateException("GL error 0x" + Integer.toHexString(err) + " in the water")
            comp.strokeEnd(layer, if (box.isEmpty) null else box)
        } catch (t: Throwable) {
            comp.strokeAbort(layer)
            throw t
        } finally {
            if (fbos.isNotEmpty()) GLES20.glDeleteFramebuffers(fbos.size, fbos.toIntArray(), 0)
            if (made.isNotEmpty()) GLES20.glDeleteTextures(made.size, made.toIntArray(), 0)
        }
    }

    // a Gaussian of dir.w cells along dir.xy (a texel's step) - or, dir.w 0: each cell the average of its dir.z x dir.z texels of src
    const val BLUR = """#version 300 es
precision highp float;
uniform sampler2D src;
uniform vec4 dir;
uniform vec2 size;
out vec4 o;
void main() {
    vec2 uv = gl_FragCoord.xy / size;
    if (dir.w <= 0.0) {
        // (pairs of texels read between them: a quarter of the fetches)
        int s = int(dir.z);
        ivec2 full = textureSize(src, 0);
        vec2 base = floor(gl_FragCoord.xy) * float(s);
        vec4 sum = vec4(0.0); float n = 0.0;
        for (int j = 0; j < s; j += 2) for (int i = 0; i < s; i += 2) {
            vec2 q = base + vec2(float(i), float(j)) + (s == 1 ? 0.5 : 1.0);
            sum += texture(src, q / vec2(full)); n += 1.0;
        }
        o = sum / n;
        return;
    }
    float sg = max(dir.w, 0.5);
    int n = int(ceil(sg * 2.5));
    vec4 s = vec4(0.0); float w = 0.0;
    for (int k = -n; k <= n; k++) {
        float g = exp(-0.5 * float(k * k) / (sg * sg));
        s += texture(src, uv + dir.xy * float(k)) * g; w += g;
    }
    o = s / w;
}
"""
    const val MIX = """#version 300 es
precision highp float;
uniform sampler2D paint;    // the layer as it was
uniform sampler2D spread;   // ... spread (small)
uniform sampler2D mask;     // where the water went (small, soft)
uniform float amount;
uniform vec2 size;
out vec4 o;
void main() {
    vec2 uv = gl_FragCoord.xy / size;
    vec4 own = texelFetch(paint, ivec2(gl_FragCoord.xy), 0);
    float m = texture(mask, uv).r;
    if (m <= 0.03) { o = own; return; }
    float t = amount * smoothstep(0.05, 0.6, m);
    o = mix(own, texture(spread, uv), t);
    if (o.a <= 0.002) o = vec4(0.0);
}
"""
}
