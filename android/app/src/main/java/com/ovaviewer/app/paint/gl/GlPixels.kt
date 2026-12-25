package com.ovaviewer.app.paint.gl

import android.graphics.Rect
import android.opengl.GLES20
import android.opengl.GLES30
import com.ovaviewer.app.paint.CardPixels
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.PaintLayer
import kotlin.math.ceil
import kotlin.math.max
import kotlin.math.min

/**
 * 🌫⚡ Noise and Distort on the graphics card - Glitch.MaskedPixelStroke as shader passes:
 *
 *  - the view under the brush (the layers up to this one, plain), put together once when the
 *    stroke begins and never changed by it, and the layer's own paint as it was;
 *  - a mask of the strongest reach a pixel (the brush's soft-rimmed round dabs, the maximum);
 *  - the layer = the worked-on view (noise added; or taken from where the glitch moved it
 *    from) over its own paint as it was, by the mask - worked out again for the box a touch
 *    event's dabs covered (a pixel's result is the same every time: it depends on the view
 *    and the pixel's place alone).
 *
 * 🔍 Sharpen (kind 2) needs what is round a pixel (a blur; for Crisp edges the darkest and
 * lightest near it): the sharpened view is made into [fx] a 256 px tile at a time, as the brush
 * first reaches it - each tile from scratch textures its size plus the reach all round (separable
 * passes across, then down) - and the effect pass takes it from there.
 *
 * Noise is the CPU's hash and bell to the bit; Distort's pattern is laid out along the stroke
 * as the CPU's, with a 32-bit hash for its 64-bit one (the same kinds of bands and blocks,
 * other dice).
 */
internal class GlPixels(
    private val canvas: GlCanvas, private val comp: GlCompositor, doc: PaintDoc, private val layer: PaintLayer,
    private val kind: Int, private val ints: IntArray, private val floats: FloatArray,
    private val tip: android.graphics.Bitmap? = null, private val tipW: Float = 0f, private val tipH: Float = 0f,
) : CardPixels {
    private val W = comp.width
    private val H = comp.height
    private val layerFbo: Int
    private val view: Int
    private val orig: Int
    private val mask: Int
    private val maskFbo: Int
    private var done = false
    private var x0 = Int.MAX_VALUE; private var y0 = Int.MAX_VALUE; private var x1 = -1; private var y1 = -1      // the stroke
    private var bx0 = Int.MAX_VALUE; private var by0 = Int.MAX_VALUE; private var bx1 = -1; private var by1 = -1  // since the last flush
    private val dabProg = canvas.pixelsDabProgram()
    // 🔍 Sharpen: the sharpened view (made by tiles), the tiles done, the scratch for one tile
    private val sharp = kind == 2
    private var fx = 0
    private var fxFbo = 0
    private val tilesX = (W + TILE - 1) / TILE
    private val tilesY = (H + TILE - 1) / TILE
    private val tileDone = if (sharp) BooleanArray(tilesX * tilesY) else BooleanArray(0)
    private var margin = 0
    private var dim = 0
    private val scratch = IntArray(5)       // across, soft, calm, dark, light
    private val scratchFbo = IntArray(5)
    private val prog = canvas.pixelsProgram()

    init {
        val upTo = doc.layers.indexOf(layer).let { if (it < 0) doc.layers.toList() else doc.layers.subList(0, it + 1).toList() }
        comp.compose(doc, upTo, sync = true, plain = true)
        view = GlEnv.texture(W, H, linear = false)
        val viewFbo = GlEnv.framebuffer(view)
        blit(comp.resultFramebuffer, viewFbo)
        layerFbo = comp.strokeBegin(layer)
        orig = GlEnv.texture(W, H, linear = false)
        val origFbo = GlEnv.framebuffer(orig)
        blit(layerFbo, origFbo)
        GLES20.glDeleteFramebuffers(2, intArrayOf(viewFbo, origFbo), 0)
        mask = GlEnv.texture(W, H, linear = false)
        maskFbo = GlEnv.framebuffer(mask)
        if (sharp) {
            fx = GlEnv.texture(W, H, linear = false)
            fxFbo = GlEnv.framebuffer(fx)
            val r = floats[1].coerceIn(1f, 60f)
            margin = when (ints[1]) {
                1 -> ceil(max(2.5f * r, 2.5f * max(0.8f, 0.35f * r) + r)).toInt()
                2 -> ceil(2.5f * min(6f * r, 200f)).toInt()
                else -> ceil(2.5f * r).toInt()
            } + 2
            dim = TILE + 2 * margin
            val n = if (ints[1] == 1) 5 else 2
            for (i in 0 until n) { scratch[i] = GlEnv.texture(dim, dim, linear = false); scratchFbo[i] = GlEnv.framebuffer(scratch[i]) }
        }
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, maskFbo)
        GLES20.glViewport(0, 0, W, H)
        GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
        GLES20.glClearColor(0f, 0f, 0f, 0f)
        GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)
    }

    private fun blit(from: Int, to: Int) {
        GLES30.glBindFramebuffer(GLES30.GL_READ_FRAMEBUFFER, from)
        GLES30.glBindFramebuffer(GLES30.GL_DRAW_FRAMEBUFFER, to)
        GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
        GLES30.glBlitFramebuffer(0, 0, W, H, 0, 0, W, H, GLES20.GL_COLOR_BUFFER_BIT, GLES20.GL_NEAREST)
    }

    private fun quad(p: Int, rx0: Float, ry0: Float, rx1: Float, ry1: Float, sw: Int = W, sh: Int = H) {
        GLES20.glUniform4f(GLES20.glGetUniformLocation(p, "rect"), rx0, ry0, rx1, ry1)
        GLES20.glUniform2f(GLES20.glGetUniformLocation(p, "size"), sw.toFloat(), sh.toFloat())
        GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, canvas.quadBuffer())
        val pos = GLES20.glGetAttribLocation(p, "pos")
        GLES20.glEnableVertexAttribArray(pos)
        GLES20.glVertexAttribPointer(pos, 2, GLES20.GL_FLOAT, false, 8, 0)
        GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)
    }

    override fun dab(cx: Float, cy: Float, r: Float, k: Float, c: Float, s: Float) {
        if (done) return
        try {
            canvas.makeCurrent()
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, maskFbo)
            GLES20.glViewport(0, 0, W, H)
            GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
            GLES20.glEnable(GLES20.GL_BLEND)
            GLES20.glBlendEquation(GLES30.GL_MAX)
            GLES20.glBlendFunc(GLES20.GL_ONE, GLES20.GL_ONE)
            GLES20.glUseProgram(dabProg)
            GLES20.glUniform4f(GLES20.glGetUniformLocation(dabProg, "dab"), cx, cy, r, k)
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
            GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, if (tip != null) canvas.maskTexture(tip) else canvas.blankTexture())
            GLES20.glUniform1i(GLES20.glGetUniformLocation(dabProg, "tipTex"), 0)
            GLES20.glUniform4f(GLES20.glGetUniformLocation(dabProg, "shape"), if (tip != null) tipW else 0f, tipH, c, s)
            quad(dabProg, cx - r - 1f, cy - r - 1f, cx + r + 1f, cy + r + 1f)
            GLES20.glBlendEquation(GLES20.GL_FUNC_ADD)
            GLES20.glDisable(GLES20.GL_BLEND)
            val ax0 = max(0, (cx - r).toInt() - 1); val ay0 = max(0, (cy - r).toInt() - 1)
            val ax1 = min(W, (cx + r).toInt() + 2); val ay1 = min(H, (cy + r).toInt() + 2)
            if (ax1 > ax0 && ay1 > ay0) {
                if (ax0 < bx0) bx0 = ax0; if (ay0 < by0) by0 = ay0; if (ax1 > bx1) bx1 = ax1; if (ay1 > by1) by1 = ay1
            }
        } catch (t: Throwable) {
            canvas.fail(t); abort()
        }
    }

    /** The layer worked out again over what the dabs since the last flush covered. */
    override fun flush() {
        if (done || bx1 < 0) return
        try {
            canvas.makeCurrent()
            if (sharp) sharpenTiles(bx0, by0, bx1, by1)
            val p = prog
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, layerFbo)
            GLES20.glViewport(0, 0, W, H)
            GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
            GLES20.glDisable(GLES20.GL_BLEND)
            GLES20.glUseProgram(p)
            for ((unit, pair) in listOf("view" to view, "orig" to orig, "mask" to mask).withIndex()) {
                GLES20.glActiveTexture(GLES20.GL_TEXTURE0 + unit)
                GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, pair.second)
                GLES20.glUniform1i(GLES20.glGetUniformLocation(p, pair.first), unit)
            }
            GLES20.glActiveTexture(GLES20.GL_TEXTURE3)
            GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, if (sharp) fx else view)
            GLES20.glUniform1i(GLES20.glGetUniformLocation(p, "fx"), 3)
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
            GLES20.glUniform1i(GLES20.glGetUniformLocation(p, "kind"), kind)
            GLES20.glUniform1iv(GLES20.glGetUniformLocation(p, "iv"), ints.size, ints, 0)
            GLES20.glUniform1fv(GLES20.glGetUniformLocation(p, "fv"), floats.size, floats, 0)
            quad(p, bx0.toFloat(), by0.toFloat(), bx1.toFloat(), by1.toFloat())
            if (bx0 < x0) x0 = bx0; if (by0 < y0) y0 = by0; if (bx1 > x1) x1 = bx1; if (by1 > y1) y1 = by1
            comp.strokeDrew(layer, Rect(bx0, by0, bx1, by1))
            bx0 = Int.MAX_VALUE; by0 = Int.MAX_VALUE; bx1 = -1; by1 = -1
            val err = GLES20.glGetError()
            if (err != GLES20.GL_NO_ERROR) throw IllegalStateException("GL error 0x" + Integer.toHexString(err) + " in an effect brush")
        } catch (t: Throwable) {
            canvas.fail(t); abort()
        }
    }

    /** 🔍 The tiles [x0]..[x1], [y0]..[y1] (picture px) touches, sharpened into [fx] if not yet. */
    private fun sharpenTiles(x0: Int, y0: Int, x1: Int, y1: Int) {
        GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
        GLES20.glDisable(GLES20.GL_BLEND)
        for (ty in max(0, y0 / TILE)..min(tilesY - 1, (y1 - 1) / TILE)) for (tx in max(0, x0 / TILE)..min(tilesX - 1, (x1 - 1) / TILE)) {
            val i = ty * tilesX + tx
            if (tileDone[i]) continue
            tileDone[i] = true
            sharpenTile(tx * TILE, ty * TILE, min(W, (tx + 1) * TILE), min(H, (ty + 1) * TILE))
        }
    }

    /**
     * One tile: every scratch pass over the whole scratch (the tile and [margin] round it - more
     * than any pass reaches, so the tile's own pixels are right), then the tile put together into [fx].
     */
    private fun sharpenTile(tx0: Int, ty0: Int, tx1: Int, ty1: Int) {
        val ox = tx0 - margin; val oy = ty0 - margin
        val r = floats[1].coerceIn(1f, 60f)
        val k = ints[1]
        val pass = canvas.sharpPassProgram()
        // op 0 Gaussian, 1 darkest, 2 lightest; from the view (src -1) or a scratch texture
        fun run(src: Int, out: Int, dirX: Int, op: Int, reach: Float, sigma: Float) {
            val step = max(1, ceil(reach / 40f).toInt())
            val n = max(1, ceil(reach / step).toInt())
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, scratchFbo[out])
            GLES20.glViewport(0, 0, dim, dim)
            GLES20.glUseProgram(pass)
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
            GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, if (src < 0) view else scratch[src])
            GLES20.glUniform1i(GLES20.glGetUniformLocation(pass, "src"), 0)
            GLES20.glUniform1i(GLES20.glGetUniformLocation(pass, "fromView"), if (src < 0) 1 else 0)
            GLES20.glUniform2i(GLES20.glGetUniformLocation(pass, "origin"), ox, oy)
            GLES20.glUniform2i(GLES20.glGetUniformLocation(pass, "pic"), W, H)
            GLES20.glUniform1i(GLES20.glGetUniformLocation(pass, "dim"), dim)
            GLES20.glUniform2i(GLES20.glGetUniformLocation(pass, "dir"), dirX, 1 - dirX)
            GLES20.glUniform1i(GLES20.glGetUniformLocation(pass, "op"), op)
            GLES20.glUniform1i(GLES20.glGetUniformLocation(pass, "n"), n)
            GLES20.glUniform1i(GLES20.glGetUniformLocation(pass, "stepPx"), step)
            GLES20.glUniform1f(GLES20.glGetUniformLocation(pass, "sigma"), sigma)
            quad(pass, 0f, 0f, dim.toFloat(), dim.toFloat(), dim, dim)
        }
        // both ways: across into [ACROSS], then down into [out]
        fun twoWays(src: Int, out: Int, op: Int, reach: Float, sigma: Float = 1f) {
            run(src, ACROSS, 1, op, reach, sigma); run(ACROSS, out, 0, op, reach, sigma)
        }
        val sigma = if (k == 2) min(6f * r, 200f) else r
        twoWays(-1, SOFT, 0, 2.5f * sigma, sigma)
        if (k == 1) {
            // the darkest / lightest from a lightly smoothed copy (from the view itself a grainy
            // stroke's single specks were the extremes: the edge broke up into a mosaic of them)
            val sc = max(0.8f, 0.35f * r)
            twoWays(-1, CALM, 0, 2.5f * sc, sc)
            twoWays(CALM, DARK, 1, r); twoWays(CALM, LIGHT, 2, r)
        }
        val p = canvas.sharpComboProgram()
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, fxFbo)
        GLES20.glViewport(0, 0, W, H)
        GLES20.glUseProgram(p)
        val tex = intArrayOf(view, scratch[SOFT], if (k == 1) scratch[DARK] else scratch[SOFT], if (k == 1) scratch[LIGHT] else scratch[SOFT])
        for ((unit, name) in listOf("view", "soft", "dark", "light").withIndex()) {
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0 + unit)
            GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, tex[unit])
            GLES20.glUniform1i(GLES20.glGetUniformLocation(p, name), unit)
        }
        GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
        GLES20.glUniform2i(GLES20.glGetUniformLocation(p, "origin"), ox, oy)
        GLES20.glUniform1i(GLES20.glGetUniformLocation(p, "kind"), k)
        GLES20.glUniform1f(GLES20.glGetUniformLocation(p, "strength"), floats[0] * (if (k == 0) 3f else if (k == 2) 2f else 1f))
        GLES20.glUniform1f(GLES20.glGetUniformLocation(p, "thresh"), floats[2])
        quad(p, tx0.toFloat(), ty0.toFloat(), tx1.toFloat(), ty1.toFloat())
    }

    private fun free() {
        GLES20.glDeleteFramebuffers(1, intArrayOf(maskFbo), 0)
        GLES20.glDeleteTextures(3, intArrayOf(view, orig, mask), 0)
        if (sharp) {
            GLES20.glDeleteFramebuffers(1, intArrayOf(fxFbo), 0)
            GLES20.glDeleteTextures(1, intArrayOf(fx), 0)
            for (i in scratch.indices) if (scratch[i] != 0) {
                GLES20.glDeleteFramebuffers(1, intArrayOf(scratchFbo[i]), 0)
                GLES20.glDeleteTextures(1, intArrayOf(scratch[i]), 0)
                scratch[i] = 0
            }
        }
    }

    override fun end() {
        if (done) return
        flush()
        if (done) return
        done = true
        canvas.pixelsOver(this)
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
        runCatching { comp.strokeAbort(layer); free() }
    }

    companion object {
        private const val TILE = 256
        private const val ACROSS = 0
        private const val SOFT = 1
        private const val CALM = 2
        private const val DARK = 3
        private const val LIGHT = 4

        // 🔍 one way across a tile's scratch (dir (1, 0) or (0, 1)): a Gaussian (op 0), or the
        // darkest (1) / lightest (2) pixel within reach, taken whole. Scratch px = picture px - origin.
        const val SHARP_PASS = """#version 300 es
precision highp float;
precision highp int;
uniform sampler2D src;
uniform int fromView;
uniform ivec2 origin;
uniform ivec2 pic;
uniform int dim;
uniform ivec2 dir;
uniform int op;
uniform int n;
uniform int stepPx;
uniform float sigma;
out vec4 o;
vec4 at(ivec2 q) {
    if (fromView == 1) return vec4(texelFetch(src, clamp(q + origin, ivec2(0), pic - 1), 0).rgb, 1.0);
    return texelFetch(src, clamp(q, ivec2(0), ivec2(dim - 1)), 0);
}
float lum(vec4 c) { return dot(c.rgb, vec3(0.299, 0.587, 0.114)); }
void main() {
    ivec2 p = ivec2(gl_FragCoord.xy);
    if (op == 0) {
        vec4 s = vec4(0.0);
        float ws = 0.0;
        for (int i = -n; i <= n; i++) {
            float d = float(i * stepPx);
            float w = exp(-0.5 * d * d / (sigma * sigma));
            s += w * at(p + dir * (i * stepPx));
            ws += w;
        }
        o = s / ws;
        return;
    }
    vec4 best = at(p);
    float bl = lum(best);
    for (int i = -n; i <= n; i++) {
        vec4 q = at(p + dir * (i * stepPx));
        float l = lum(q);
        if (op == 1 ? l < bl : l > bl) { best = q; bl = l; }
    }
    o = best;
}
"""
        // 🔍 a tile put together (the desktop's gpu_fx._SHARPEN): 0 unsharp, 1 crisp edges, 2 clarity
        const val SHARP_COMBINE = """#version 300 es
precision highp float;
precision highp int;
uniform sampler2D view;
uniform sampler2D soft;
uniform sampler2D dark;
uniform sampler2D light;
uniform ivec2 origin;
uniform int kind;
uniform float strength;
uniform float thresh;
out vec4 o;
void main() {
    ivec2 p = ivec2(gl_FragCoord.xy);
    ivec2 q = p - origin;
    const vec3 W = vec3(0.299, 0.587, 0.114);
    vec3 cs = texelFetch(view, p, 0).rgb;
    vec3 bs = texelFetch(soft, q, 0).rgb;
    float lc = dot(cs, W);
    float d = lc - dot(bs, W);
    float gate = thresh > 0.0 ? smoothstep(thresh, thresh * 2.0, abs(d)) : 1.0;
    vec3 r;
    if (kind == 0) {
        r = cs + strength * gate * (cs - bs);
    } else if (kind == 2) {
        r = cs + strength * gate * d * (0.3 + 2.8 * lc * (1.0 - lc));
    } else {
        vec3 ds = texelFetch(dark, q, 0).rgb;
        vec3 ls = texelFetch(light, q, 0).rgb;
        float span = dot(ls - ds, W);
        float lo = max(thresh, 0.02);
        float edge = smoothstep(lo, lo + 0.08, span);
        float side = smoothstep(0.0, 0.12 * span + 1e-4, abs(d));
        r = mix(cs, d < 0.0 ? ds : ls, clamp(strength, 0.0, 1.0) * edge * side);
    }
    o = vec4(clamp(r, 0.0, 1.0), 1.0);
}
"""
        const val VERT = """#version 300 es
in vec2 pos;
uniform vec4 rect;      // picture px
uniform vec2 size;
void main() { gl_Position = vec4(mix(rect.xy, rect.zw, pos) / size * 2.0 - 1.0, 0.0, 1.0); }
"""
        // a dab: solid middle, the last quarter of the radius a soft rim, at the pressure's strength
        const val DAB = """#version 300 es
precision highp float;
uniform vec4 dab;       // centre x, y, radius, strength
uniform sampler2D tipTex;   // a library tip as the brush's shape (its alpha)
uniform vec4 shape;         // its width, height (px), the heading's cos, sin - width 0: the round brush
float tipAt(vec2 dd) {
    vec2 q = vec2((dd.x * shape.z + dd.y * shape.w) / shape.x + 0.5, (-dd.x * shape.w + dd.y * shape.z) / shape.y + 0.5);
    if (q.x <= 0.0 || q.y <= 0.0 || q.x >= 1.0 || q.y >= 1.0) return 0.0;
    return texture(tipTex, q).a;
}
out vec4 o;
void main() {
    float dist = length(gl_FragCoord.xy - dab.xy);
    if (dist >= dab.z) discard;
    float cov = shape.x > 0.0 ? tipAt(gl_FragCoord.xy - dab.xy) : min((1.0 - dist / dab.z) * 4.0, 1.0);
    o = vec4(cov * dab.w, 0.0, 0.0, 1.0);
}
"""
        // iv[0] the stroke's seed. Noise: iv[1] grain px, iv[2] kind (0 film, 1 even, 2 specks);
        // fv[0] amount, fv[1] colour. Distort: iv[1] split; fv[0] amount, [1] size, [2] shift,
        // [3] [4] the stroke's way (cos, sin), [5] [6] the picture's reach along it (low, span),
        // [7] slices, [8] blocks, [9] stretch (their shares), [10] particles (0 / 1)
        const val FRAG = """#version 300 es
precision highp float;
precision highp int;
uniform sampler2D view;
uniform sampler2D orig;
uniform sampler2D mask;
uniform sampler2D fx;     // 🔍 Sharpen: the sharpened view (kind 2)
uniform int kind;
uniform int iv[4];
uniform float fv[12];
uniform vec2 size;
out vec4 o;

uint h32(int id, int salt) {
    uint x = uint(id) * 0x9E3779B9u + uint(iv[0]) + uint(salt) * 0x27d4eb2du;
    x ^= x >> 16; x *= 0x7feb352du;
    x ^= x >> 15; x *= 0x846ca68bu;
    return x ^ (x >> 16);
}
float bell(int id, int salt) {
    uint h = h32(id, salt);
    return float((h & 255u) + ((h >> 8) & 255u) + ((h >> 16) & 255u)) * (1.0 / 382.5) - 1.0;
}
float rnd(int id, int salt) { return float(h32(id, salt) >> 8) / 16777216.0; }
float sgn(int id, int salt) { float r = rnd(id, salt) * 2.0 - 1.0; return (r < 0.0 ? -1.0 : 1.0) * (0.25 + 0.75 * abs(r)); }
int fdiv(int a, int b) { int q = a / b; return (a % b != 0 && a < 0) ? q - 1 : q; }
vec3 viewAt(ivec2 p) { return texelFetch(view, clamp(p, ivec2(0), ivec2(size) - 1), 0).rgb; }
float sign1(float v) { return v > 0.0 ? 1.0 : (v < 0.0 ? -1.0 : 0.0); }

vec3 noise(ivec2 p) {
    vec3 c = floor(viewAt(p) * 255.0 + 0.5);
    int cell = max(iv[1], 1);
    int id = (p.y / cell) * 1000003 + (p.x / cell);
    float amount = fv[0]; float colour = fv[1];
    float grey = bell(id, 0);
    vec3 t = colour <= 0.0 ? vec3(grey)
        : vec3(grey + (bell(id, 20) - grey) * colour, grey + (bell(id, 21) - grey) * colour, grey + (bell(id, 22) - grey) * colour);
    vec3 n;
    if (iv[2] == 2) {
        if (rnd(id, 40) > amount * 0.25) return c / 255.0;
        n = vec3(sign1(t.r), sign1(t.g), sign1(t.b)) * 150.0;
    } else {
        float w = 1.0;
        if (iv[2] == 0) { float l = dot(c, vec3(0.2126, 0.7152, 0.0722)) / 255.0; w = 0.25 + 3.0 * l * (1.0 - l); }
        n = t * (amount * 0.35 * 255.0 * w);
    }
    return clamp(floor(c + n + 0.5), 0.0, 255.0) / 255.0;
}

vec3 distort(ivec2 p) {
    float a = fv[0]; float sz = fv[1]; float shift = fv[2];
    float dc = fv[3]; float ds = fv[4];
    int u = int(floor(float(p.x) * dc + float(p.y) * ds));
    int v = int(floor(-float(p.x) * ds + float(p.y) * dc));
    vec2 d = vec2(0.0);
    if (fv[7] > 0.0) {
        // bands slid along the stroke: three sizes of them
        float amt = a * fv[7];
        const vec3 L0 = vec3(1.0, 1.0, 1.0); const vec3 L1 = vec3(3.3, 0.55, 0.7); const vec3 L2 = vec3(0.3, 0.45, 0.4);
        for (int l = 0; l < 3; l++) {
            vec3 lv = l == 0 ? L0 : (l == 1 ? L1 : L2);
            int bh = max(1, int(floor(sz * lv.x + 0.5)));
            int off = int(rnd(l, 90) * float(bh));
            int band = fdiv(v + off, bh);
            if (rnd(band, 10 + l) < amt * lv.y) d.x += sgn(band, 20 + l) * shift * lv.z;
        }
    }
    if (fv[8] > 0.0) {
        // a staggered grid of blocks knocked aside
        int bh = max(1, int(floor(sz + 0.5))); int bw = max(1, int(floor(sz * 2.2 + 0.5)));
        int row = fdiv(v, bh);
        int col = fdiv(u + int(rnd(row, 30) * float(bw)), bw);
        int cell = row * 1000003 + col;
        if (rnd(cell, 31) < a * fv[8] * 0.7) {
            d.x += sgn(cell, 32) * shift;
            if (rnd(cell, 33) < 0.35) d.y += sgn(cell, 34) * shift * 0.35;
        }
    }
    if (fv[10] > 0.0) {
        // small specks, each jumped a short way
        int c = max(1, int(floor(sz / 7.0 + 0.5)));
        int cell = fdiv(v, c) * 1000003 + fdiv(u, c);
        if (rnd(cell, 50) < a) {
            float r = rnd(cell, 51);
            float reach = shift * r * r + 1.0;
            float ang = rnd(cell, 52) * 6.2831853;
            d += vec2(cos(ang), sin(ang)) * reach;
        }
    }
    if (fv[9] > 0.0) {
        // rows smeared from a cut on
        int bh = max(1, int(floor(sz * 0.6 + 0.5)));
        int band = fdiv(v, bh);
        if (rnd(band, 40) < a * fv[9] * 0.5) {
            int cut = int(fv[5] + rnd(band, 41) * fv[6]);
            bool right = rnd(band, 42) < 0.5;
            if ((right && u > cut) || (!right && u < cut)) d.x += float(u - cut);
        }
    }
    ivec2 s = p - ivec2(int(floor(d.x * dc - d.y * ds + 0.5)), int(floor(d.x * ds + d.y * dc + 0.5)));
    vec3 c = viewAt(s);
    if (iv[1] > 0) {
        // red one way along the stroke, blue the other
        ivec2 off = ivec2(int(floor(float(iv[1]) * dc + 0.5)), int(floor(float(iv[1]) * ds + 0.5)));
        c.r = viewAt(s - off).r;
        c.b = viewAt(s + off).b;
    }
    return c;
}

void main() {
    ivec2 p = ivec2(gl_FragCoord.xy);
    vec4 was = texelFetch(orig, p, 0);
    float cov = texelFetch(mask, p, 0).r;
    if (cov <= 0.004) { o = was; return; }
    vec3 res = kind == 0 ? noise(p) : (kind == 1 ? distort(p) : texelFetch(fx, p, 0).rgb);
    // the worked-on view, opaque, at the mask's coverage over the layer's own paint as it was
    o = vec4(res * cov, cov) + was * (1.0 - cov);
}
"""
    }
}
