package com.ovaviewer.app.paint.gl

import android.graphics.Rect
import android.opengl.GLES20
import android.opengl.GLES30
import com.ovaviewer.app.paint.CardWash
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.PaintLayer
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.ceil
import kotlin.math.max
import kotlin.math.min

/**
 * 💧 Watercolour on the graphics card - Water.WaterStroke's wash as shader passes:
 *
 *  - the dabs keep the wet area (the strongest reach) and the pigment in it: a float texture,
 *    drawn into under GL_MAX;
 *  - a touch event's worth: over the box that changed, on a small copy (one cell for a few
 *    pixels, as the CPU's big brushes), the wet area cut at its wandering line, and that
 *    blurred (a box run twice = a triangle) for the wet edges' rim;
 *  - then pixel by pixel: the dry brush broken by the paper's tooth, pigment pooled at the
 *    rim, settled in the paper's valleys, blooming - and the glaze (Beer-Lambert: the colour
 *    as a filter over what shows under it, with the pigment's body), laid over the layer's own
 *    paint as it was.
 *
 * The paper is the CPU's tile (the same under every stroke); the wandering edge's and the
 * blooms' noise the CPU's hash, a stroke its own seed.
 */
internal class GlWash(
    private val canvas: GlCanvas, private val comp: GlCompositor, doc: PaintDoc?, private val layer: PaintLayer,
    private val p: FloatArray, private val seed: Int, paper: FloatArray,
    private val tip: android.graphics.Bitmap?, private val tipW: Float, private val tipH: Float,
    // (a blend mode's stroke: the wash laid into that stroke's buffer - the glaze over white, nothing under it -,
    // its keeper told each box laid: GlBlend)
    private val into: Int = 0, private val drew: ((Rect) -> Unit)? = null,
) : CardWash {
    private val W = comp.width
    private val H = comp.height
    private val layerFbo: Int
    private val view: Int
    private val orig: Int
    private val state: Int
    private val stateFbo: Int
    private val rimBlur = max(1, p[6].toInt())
    // the small copy: a cell for f x f pixels, so the rim's blur there is a few cells
    private val f = max(1, ceil(rimBlur / 6f).toInt())
    private val rb = max(1, Math.round(rimBlur.toFloat() / f))
    private val cw = (W + f - 1) / f
    private val ch = (H + f - 1) / f
    private val small = IntArray(3)
    private val smallFbo = IntArray(3)
    private val paperTex: Int
    private var done = false
    private var bx0 = Int.MAX_VALUE; private var by0 = Int.MAX_VALUE; private var bx1 = -1; private var by1 = -1
    private var x0 = Int.MAX_VALUE; private var y0 = Int.MAX_VALUE; private var x1 = -1; private var y1 = -1
    private val dabProg = canvas.washProgram(0)
    private val areaProg = canvas.washProgram(1)
    private val blurProg = canvas.washProgram(2)
    private val layProg = canvas.washProgram(3)

    init {
        if (into != 0 || doc == null) {
            view = 0; orig = 0; layerFbo = into
        } else {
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
        }
        state = floats(W, H)
        stateFbo = GlEnv.framebuffer(state)
        clear(W, H)
        for (i in 0..2) { small[i] = floats(cw, ch); smallFbo[i] = GlEnv.framebuffer(small[i]); clear(cw, ch) }
        // the paper's tooth: the CPU's 512 px tile
        val ids = IntArray(1)
        GLES20.glGenTextures(1, ids, 0); paperTex = ids[0]
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, paperTex)
        val bytes = ByteBuffer.allocateDirect(512 * 512).order(ByteOrder.nativeOrder())
        for (i in 0 until 512 * 512) bytes.put((paper[i].coerceIn(0f, 1f) * 255f + 0.5f).toInt().toByte())
        bytes.flip()
        GLES20.glPixelStorei(GLES20.GL_UNPACK_ALIGNMENT, 1)
        GLES20.glTexImage2D(GLES20.GL_TEXTURE_2D, 0, GLES30.GL_R8, 512, 512, 0, GLES30.GL_RED, GLES20.GL_UNSIGNED_BYTE, bytes)
        GLES20.glPixelStorei(GLES20.GL_UNPACK_ALIGNMENT, 4)
        for (q in intArrayOf(GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_TEXTURE_MAG_FILTER)) GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, q, GLES20.GL_NEAREST)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_S, GLES20.GL_REPEAT)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_T, GLES20.GL_REPEAT)
        check(GLES20.glGetError() == GLES20.GL_NO_ERROR) { "GL error making the wash" }
    }

    private fun blit(from: Int, to: Int) {
        GLES30.glBindFramebuffer(GLES30.GL_READ_FRAMEBUFFER, from)
        GLES30.glBindFramebuffer(GLES30.GL_DRAW_FRAMEBUFFER, to)
        GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
        GLES30.glBlitFramebuffer(0, 0, W, H, 0, 0, W, H, GLES20.GL_COLOR_BUFFER_BIT, GLES20.GL_NEAREST)
    }

    private fun clear(w: Int, h: Int) {
        GLES20.glViewport(0, 0, w, h)
        GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
        GLES20.glClearColor(0f, 0f, 0f, 0f)
        GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)
    }

    /** Half floats, two channels, read between texels (the wet area and pigment; the small copies). */
    private fun floats(w: Int, h: Int): Int {
        val ids = IntArray(1)
        GLES20.glGenTextures(1, ids, 0)
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, ids[0])
        GLES30.glTexStorage2D(GLES20.GL_TEXTURE_2D, 1, GLES30.GL_RG16F, w, h)
        for (q in intArrayOf(GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_TEXTURE_MAG_FILTER)) GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, q, GLES20.GL_LINEAR)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_S, GLES20.GL_CLAMP_TO_EDGE)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_T, GLES20.GL_CLAMP_TO_EDGE)
        return ids[0]
    }

    private fun quad(prog: Int, rx0: Float, ry0: Float, rx1: Float, ry1: Float, tw: Int, th: Int) {
        GLES20.glUniform4f(GLES20.glGetUniformLocation(prog, "rect"), rx0, ry0, rx1, ry1)
        GLES20.glUniform2f(GLES20.glGetUniformLocation(prog, "size"), tw.toFloat(), th.toFloat())
        GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, canvas.quadBuffer())
        val pos = GLES20.glGetAttribLocation(prog, "pos")
        GLES20.glEnableVertexAttribArray(pos)
        GLES20.glVertexAttribPointer(pos, 2, GLES20.GL_FLOAT, false, 8, 0)
        GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)
    }

    private fun tex(prog: Int, unit: Int, id: Int, name: String) {
        GLES20.glActiveTexture(GLES20.GL_TEXTURE0 + unit)
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, id)
        GLES20.glUniform1i(GLES20.glGetUniformLocation(prog, name), unit)
    }

    override fun dab(cx: Float, cy: Float, rr: Float, pig: Float, c: Float, s: Float, scale: Float) {
        if (done) return
        try {
            canvas.makeCurrent()
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, stateFbo)
            GLES20.glViewport(0, 0, W, H)
            GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
            GLES20.glEnable(GLES20.GL_BLEND)
            GLES20.glBlendEquation(GLES30.GL_MAX)
            GLES20.glBlendFunc(GLES20.GL_ONE, GLES20.GL_ONE)
            GLES20.glUseProgram(dabProg)
            GLES20.glUniform4f(GLES20.glGetUniformLocation(dabProg, "dab"), cx, cy, rr, pig)
            tex(dabProg, 0, if (tip != null) canvas.maskTexture(tip) else canvas.blankTexture(), "tipTex")
            GLES20.glUniform4f(GLES20.glGetUniformLocation(dabProg, "shape"), if (tip != null) tipW * scale else 0f, tipH * scale, c, s)
            quad(dabProg, cx - rr - 1f, cy - rr - 1f, cx + rr + 1f, cy + rr + 1f, W, H)
            GLES20.glBlendEquation(GLES20.GL_FUNC_ADD)
            GLES20.glDisable(GLES20.GL_BLEND)
            val ax0 = max(0, (cx - rr).toInt() - 1); val ay0 = max(0, (cy - rr).toInt() - 1)
            val ax1 = min(W, (cx + rr).toInt() + 2); val ay1 = min(H, (cy + rr).toInt() + 2)
            if (ax1 > ax0 && ay1 > ay0) {
                if (ax0 < bx0) bx0 = ax0; if (ay0 < by0) by0 = ay0; if (ax1 > bx1) bx1 = ax1; if (ay1 > by1) by1 = ay1
            }
        } catch (t: Throwable) {
            canvas.fail(t); abort()
        }
    }

    /** The wash worked out and laid again where the dabs since the last flush changed it (and as far round as its rim's blur reaches). */
    override fun flush() {
        if (done || bx1 < 0) return
        try {
            canvas.makeCurrent()
            GLES20.glDisable(GLES20.GL_BLEND)
            GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
            val reach = (2 * rb + 1) * f
            // (worked out twice as far as laid: the blur at the laid box's edge sees the wash beyond)
            val ox0 = max(0, bx0 - 2 * reach) / f; val oy0 = max(0, by0 - 2 * reach) / f
            val ox1 = min(cw, (min(W, bx1 + 2 * reach) + f - 1) / f); val oy1 = min(ch, (min(H, by1 + 2 * reach) + f - 1) / f)
            val wet = p[0]
            // 1. the wet area, cut at its wandering line
            GLES20.glUseProgram(areaProg)
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, smallFbo[0]); GLES20.glViewport(0, 0, cw, ch)
            tex(areaProg, 0, state, "state")
            GLES20.glUniform2f(GLES20.glGetUniformLocation(areaProg, "full"), W.toFloat(), H.toFloat())
            GLES20.glUniform4f(GLES20.glGetUniformLocation(areaProg, "edge"), 0.04f + 0.24f * wet, p[3], p[5] * 0.9f + 4f, f.toFloat())
            GLES20.glUniform1i(GLES20.glGetUniformLocation(areaProg, "seed"), seed)
            quad(areaProg, ox0.toFloat(), oy0.toFloat(), ox1.toFloat(), oy1.toFloat(), cw, ch)
            // 2. blurred, across then down
            GLES20.glUseProgram(blurProg)
            GLES20.glUniform1i(GLES20.glGetUniformLocation(blurProg, "radius"), 2 * rb)
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, smallFbo[1])
            tex(blurProg, 0, small[0], "src")
            GLES20.glUniform2f(GLES20.glGetUniformLocation(blurProg, "dir"), 1f / cw, 0f)
            quad(blurProg, ox0.toFloat(), oy0.toFloat(), ox1.toFloat(), oy1.toFloat(), cw, ch)
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, smallFbo[2])
            tex(blurProg, 0, small[1], "src")
            GLES20.glUniform2f(GLES20.glGetUniformLocation(blurProg, "dir"), 0f, 1f / ch)
            quad(blurProg, ox0.toFloat(), oy0.toFloat(), ox1.toFloat(), oy1.toFloat(), cw, ch)
            // 3. laid, pixel by pixel
            val lx0 = max(0, bx0 - reach); val ly0 = max(0, by0 - reach); val lx1 = min(W, bx1 + reach); val ly1 = min(H, by1 + reach)
            GLES20.glUseProgram(layProg)
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, layerFbo); GLES20.glViewport(0, 0, W, H)
            tex(layProg, 0, state, "state"); tex(layProg, 1, small[0], "area"); tex(layProg, 2, small[2], "blurred")
            tex(layProg, 3, if (into != 0) canvas.blankTexture() else view, "view")
            tex(layProg, 4, if (into != 0) canvas.blankTexture() else orig, "orig"); tex(layProg, 5, paperTex, "paper")
            GLES20.glUniform1i(GLES20.glGetUniformLocation(layProg, "buffered"), if (into != 0) 1 else 0)
            GLES20.glUniform2f(GLES20.glGetUniformLocation(layProg, "cells"), cw.toFloat(), ch.toFloat())
            GLES20.glUniform1f(GLES20.glGetUniformLocation(layProg, "f"), f.toFloat())
            GLES20.glUniform4f(GLES20.glGetUniformLocation(layProg, "sets"), wet, p[1], p[2], p[4])     // wet, edges, grain, body
            GLES20.glUniform3f(GLES20.glGetUniformLocation(layProg, "lin"), p[7], p[8], p[9])
            GLES20.glUniform3f(GLES20.glGetUniformLocation(layProg, "pigment"), p[10], p[11], p[12])
            GLES20.glUniform1i(GLES20.glGetUniformLocation(layProg, "seed"), seed)
            quad(layProg, lx0.toFloat(), ly0.toFloat(), lx1.toFloat(), ly1.toFloat(), W, H)
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
            if (lx1 > lx0 && ly1 > ly0) {
                if (lx0 < x0) x0 = lx0; if (ly0 < y0) y0 = ly0; if (lx1 > x1) x1 = lx1; if (ly1 > y1) y1 = ly1
                if (drew != null) drew.invoke(Rect(lx0, ly0, lx1, ly1)) else comp.strokeDrew(layer, Rect(lx0, ly0, lx1, ly1))
            }
            bx0 = Int.MAX_VALUE; by0 = Int.MAX_VALUE; bx1 = -1; by1 = -1
            val err = GLES20.glGetError()
            if (err != GLES20.GL_NO_ERROR) throw IllegalStateException("GL error 0x" + Integer.toHexString(err) + " in a wash")
        } catch (t: Throwable) {
            canvas.fail(t); abort()
        }
    }

    private fun free() {
        GLES20.glDeleteFramebuffers(1, intArrayOf(stateFbo), 0)
        GLES20.glDeleteFramebuffers(3, smallFbo, 0)
        GLES20.glDeleteTextures(3, small, 0)
        GLES20.glDeleteTextures(2, intArrayOf(state, paperTex), 0)
        if (view != 0) GLES20.glDeleteTextures(2, intArrayOf(view, orig), 0)
    }

    override fun end() {
        if (done) return
        flush()
        if (done) return
        done = true
        if (into != 0) { runCatching { canvas.makeCurrent(); free() }; return }      // (its buffer's keeper ends the stroke)
        canvas.washOver(this)
        try {
            canvas.makeCurrent()
            comp.strokeEnd(layer, if (x1 < 0) null else Rect(x0, y0, x1, y1))
            free()
        } catch (t: Throwable) {
            canvas.fail(t); comp.strokeAbort(layer)
        }
    }

    fun abort() {
        if (done) return
        done = true
        runCatching { if (into == 0) comp.strokeAbort(layer); free() }
    }

    companion object {
        private const val NOISE = """
float hsh(int x, int y, int s) {
    uint n = uint(x) * 374761393u + uint(y) * 668265263u + uint(s) * 1274126177u;
    n = (n ^ (n >> 13)) * 1274126177u;
    return float((n ^ (n >> 16)) & 0xFFFFFFu) / 16777215.0;
}
// value noise 0..1, smooth, the same at the same place (Water.noise)
float noise(vec2 q, int s) {
    vec2 i = floor(q); vec2 fr = q - i;
    vec2 u = fr * fr * (3.0 - 2.0 * fr);
    int xi = int(i.x); int yi = int(i.y);
    float a = hsh(xi, yi, s); float b = hsh(xi + 1, yi, s); float c = hsh(xi, yi + 1, s); float d = hsh(xi + 1, yi + 1, s);
    return a + (b - a) * u.x + (c - a) * u.y + (a - b - c + d) * u.x * u.y;
}
"""
        // a dab: the wet area (full to 55 % of the radius, then a soft fall - or a library tip) and the pigment in it
        const val DAB = """#version 300 es
precision highp float;
uniform vec4 dab;       // centre x, y, radius, pigment
uniform sampler2D tipTex;
uniform vec4 shape;     // a tip's width, height (px, at this pressure), the heading's cos, sin - width 0: the round one
out vec4 o;
void main() {
    vec2 dd = gl_FragCoord.xy - dab.xy;
    float disc;
    if (shape.x > 0.0) {
        vec2 q = vec2((dd.x * shape.z + dd.y * shape.w) / shape.x + 0.5, (-dd.x * shape.w + dd.y * shape.z) / shape.y + 0.5);
        disc = (q.x <= 0.0 || q.y <= 0.0 || q.x >= 1.0 || q.y >= 1.0) ? 0.0 : texture(tipTex, q).a;
    } else {
        float d = length(dd) / dab.z;
        if (d >= 1.0) discard;
        float t = (1.0 - d) / 0.45;
        disc = d <= 0.55 ? 1.0 : t * t * (3.0 - 2.0 * t);
    }
    if (disc <= 0.0) discard;
    o = vec4(disc, dab.w * min(1.0, 3.0 * disc), 0.0, 1.0);
}
"""
        const val AREA = """#version 300 es
precision highp float;
precision highp int;
uniform sampler2D state;
uniform vec2 full;      // the painting's size
uniform vec4 edge;      // half the edge's softness; Bleed; the wandering's cell px; px a cell of this small copy
uniform int seed;
out vec4 o;
""" + NOISE + """
void main() {
    vec2 pp = gl_FragCoord.xy * edge.w;         // the cell's middle, picture px
    float sh = texture(state, pp / full).r;
    if (sh <= 0.0) { o = vec4(0.0); return; }
    float t = 0.5 + 0.36 * edge.y * (noise(pp / edge.z, seed) - 0.5) * 2.0;
    o = vec4(smoothstep(t - edge.x, t + edge.x, sh), 0.0, 0.0, 1.0);
}
"""
        // a box of `radius / 2` run twice: a triangle
        const val BLUR = """#version 300 es
precision highp float;
uniform sampler2D src;
uniform vec2 dir;
uniform int radius;
uniform vec2 size;
out vec4 o;
void main() {
    vec2 uv = gl_FragCoord.xy / size;
    float s = 0.0; float w = 0.0;
    for (int k = -radius; k <= radius; k++) {
        float g = float(radius + 1 - (k < 0 ? -k : k));
        s += texture(src, uv + dir * float(k)).r * g; w += g;
    }
    o = vec4(s / w, 0.0, 0.0, 1.0);
}
"""
        const val LAY = """#version 300 es
precision highp float;
precision highp int;
uniform sampler2D state;    // r the wet area's reach, g the pigment
uniform sampler2D area;     // the wet area cut at its edge (small)
uniform sampler2D blurred;  // ... blurred (small)
uniform sampler2D view;     // what shows under the brush as the stroke began
uniform sampler2D orig;     // the layer's own paint as it was
uniform sampler2D paper;
uniform vec2 cells;
uniform float f;
uniform vec4 sets;          // wet, edges, granulate, body
uniform vec3 lin;           // the colour, linear light
uniform vec3 pigment;       // the colour itself
uniform int seed;
uniform int buffered;       // 1: into a blend mode's buffer - over white, nothing under it
out vec4 o;
""" + NOISE + """
vec3 toLin(vec3 c) { return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(0.04045, c)); }
vec3 toSrgb(vec3 c) { c = clamp(c, 0.0, 1.0); return mix(c * 12.92, 1.055 * pow(c, vec3(1.0 / 2.4)) - 0.055, step(0.0031308, c)); }
void main() {
    ivec2 p = ivec2(gl_FragCoord.xy);
    vec4 under = buffered == 1 ? vec4(0.0) : texelFetch(orig, p, 0);
    vec2 st = texelFetch(state, p, 0).rg;
    vec2 cuv = gl_FragCoord.xy / f / cells;
    float a = texture(area, cuv).r;
    float g = texelFetch(paper, p & 511, 0).r;
    float dry = 1.0 - sets.x;
    if (a > 0.0 && a < 0.98 && dry > 0.0) {
        // dry brush: where the wash thins out the paper's tooth breaks it
        float thin = 1.0 - st.r;
        if (thin > 0.0 && 1.0 - g < dry * 0.9 * thin * sqrt(thin) - 0.08) a = 0.0;
    }
    if (a <= 0.003) { o = under; return; }
    // pigment pooled at the rim, blooming, settled in the paper's valleys
    float rim = max(0.0, (a - texture(blurred, cuv).r) * 2.0);
    float bloom = noise(gl_FragCoord.xy / 23.0, seed + 7);
    float d = st.g * ((1.0 - 0.38 * sets.y) + 2.4 * sets.y * rim) * (1.0 + 0.22 * sets.x * (bloom - 0.5) * 2.0) * a
        * (1.0 + 1.5 * sets.z * (0.5 - g));
    d = clamp(d, 0.0, 4.0);
    // the glaze: the colour as a filter over what shows there, with the pigment's body under it
    vec3 T = pow(max(lin, vec3(1e-6)), vec3(d));
    float ga = 1.0 - min(T.r, min(T.g, T.b));
    float bd = sets.w * min(1.0, d) * (1.0 - ga);
    float ta = ga + bd;
    if (ta <= 0.002) { o = under; return; }
    vec3 seen = buffered == 1 ? vec3(1.0) : toLin(texelFetch(view, p, 0).rgb);
    vec3 top = ga > 0.0 ? toSrgb(seen * (T - (1.0 - ga)) / ga) : vec3(0.0);
    o = vec4(top * ga + pigment * bd + under.rgb * (1.0 - ta), ta + under.a * (1.0 - ta));
}
"""
    }
}
