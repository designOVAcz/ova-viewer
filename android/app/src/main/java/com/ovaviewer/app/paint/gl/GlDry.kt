package com.ovaviewer.app.paint.gl

import android.graphics.Rect
import android.opengl.GLES20
import android.opengl.GLES30
import com.ovaviewer.app.paint.CardDry
import com.ovaviewer.app.paint.PaintLayer
import kotlin.math.max
import kotlin.math.min

/**
 * ✏ ✎ ✒ Charcoal, Pencil and Ink on the graphics card - the desktop's gpu_charcoal.py:
 *
 *  - `cov` (half floats): the dabs under GL_MAX - R how far the stick reached (its shape, the
 *    edge feathered and torn by the paper), G how hard it was pressed there, B how far inside
 *    the nearest dab (ink's crisp edge), A the dab's opacity;
 *  - the mark, worked out from those over the box a touch event's dabs covered and laid over
 *    the layer's paint as it was: charcoal a pressure threshold against the paper's height
 *    (light: only the peaks; harder: deeper), crumbled to dust; the pencil a tone deepening
 *    with the pressure, the paper's tooth under it; ink an opaque line pooled at its dried
 *    rim, its edge crept into the fibres, a dry pen skipping the valleys.
 *
 * The paper is fixed to the picture (paint/GrainTile): every stroke catches on the same peaks.
 */
internal class GlDry(
    private val canvas: GlCanvas, private val comp: GlCompositor, private val layer: PaintLayer,
    private val kind: Int, rgb: Int, private val p: FloatArray,
) : CardDry {
    private val W = comp.width
    private val H = comp.height
    private val layerFbo: Int = comp.strokeBegin(layer)
    private val orig: Int
    private val cov: Int
    private val covFbo: Int
    private val grain = canvas.grainTexture()
    private val r = ((rgb shr 16) and 255) / 255f
    private val g = ((rgb shr 8) and 255) / 255f
    private val b = (rgb and 255) / 255f
    private var done = false
    private var bx0 = Int.MAX_VALUE; private var by0 = Int.MAX_VALUE; private var bx1 = -1; private var by1 = -1
    private var x0 = Int.MAX_VALUE; private var y0 = Int.MAX_VALUE; private var x1 = -1; private var y1 = -1
    private val dabProg = canvas.dryProgram(0)
    private val markProg = canvas.dryProgram(1)

    init {
        orig = GlEnv.texture(W, H, linear = false)
        val of = GlEnv.framebuffer(orig)
        GLES30.glBindFramebuffer(GLES30.GL_READ_FRAMEBUFFER, layerFbo)
        GLES30.glBindFramebuffer(GLES30.GL_DRAW_FRAMEBUFFER, of)
        GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
        GLES30.glBlitFramebuffer(0, 0, W, H, 0, 0, W, H, GLES20.GL_COLOR_BUFFER_BIT, GLES20.GL_NEAREST)
        GLES20.glDeleteFramebuffers(1, intArrayOf(of), 0)
        val ids = IntArray(1)
        GLES20.glGenTextures(1, ids, 0); cov = ids[0]
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, cov)
        GLES30.glTexStorage2D(GLES20.GL_TEXTURE_2D, 1, GLES30.GL_RGBA16F, W, H)
        for (q in intArrayOf(GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_TEXTURE_MAG_FILTER)) GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, q, GLES20.GL_NEAREST)
        covFbo = GlEnv.framebuffer(cov)
        GLES20.glViewport(0, 0, W, H)
        GLES20.glClearColor(0f, 0f, 0f, 0f)
        GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)
        check(GLES20.glGetError() == GLES20.GL_NO_ERROR) { "GL error making the dry stroke" }
    }

    private fun quad(prog: Int, rx0: Float, ry0: Float, rx1: Float, ry1: Float) {
        GLES20.glUniform4f(GLES20.glGetUniformLocation(prog, "rect"), rx0, ry0, rx1, ry1)
        GLES20.glUniform2f(GLES20.glGetUniformLocation(prog, "size"), W.toFloat(), H.toFloat())
        GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, canvas.quadBuffer())
        val pos = GLES20.glGetAttribLocation(prog, "pos")
        GLES20.glEnableVertexAttribArray(pos)
        GLES20.glVertexAttribPointer(pos, 2, GLES20.GL_FLOAT, false, 8, 0)
        GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)
    }

    override fun dab(cx: Float, cy: Float, radius: Float, ax: Float, ay: Float, press: Float, opacity: Float, ragged: Float, wander: Float) {
        if (done) return
        try {
            canvas.makeCurrent()
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, covFbo)
            GLES20.glViewport(0, 0, W, H)
            GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
            GLES20.glEnable(GLES20.GL_BLEND)
            GLES20.glBlendEquation(GLES30.GL_MAX)
            GLES20.glBlendFunc(GLES20.GL_ONE, GLES20.GL_ONE)
            val d = dabProg
            GLES20.glUseProgram(d)
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0); GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, grain)
            GLES20.glUniform1i(GLES20.glGetUniformLocation(d, "grainTile"), 0)
            GLES20.glUniform1f(GLES20.glGetUniformLocation(d, "tooth"), p[6])
            GLES20.glUniform4f(GLES20.glGetUniformLocation(d, "dab"), cx, cy, radius, p[7])                 // centre, R, thin
            GLES20.glUniform4f(GLES20.glGetUniformLocation(d, "axis"), ax, ay, press, opacity)
            GLES20.glUniform4f(GLES20.glGetUniformLocation(d, "edge"), if (ragged >= 0f) ragged else p[8], p[9], p[10], wander)   // ragged, tornAt, ramp, wander
            val reach = radius * 1.4f + 2f
            quad(d, cx - reach, cy - reach, cx + reach + 1f, cy + reach + 1f)
            GLES20.glBlendEquation(GLES20.GL_FUNC_ADD)
            GLES20.glDisable(GLES20.GL_BLEND)
            val ax0 = max(0, (cx - reach).toInt()); val ay0 = max(0, (cy - reach).toInt())
            val ax1 = min(W, (cx + reach).toInt() + 2); val ay1 = min(H, (cy + reach).toInt() + 2)
            if (ax1 > ax0 && ay1 > ay0) {
                if (ax0 < bx0) bx0 = ax0; if (ay0 < by0) by0 = ay0; if (ax1 > bx1) bx1 = ax1; if (ay1 > by1) by1 = ay1
            }
        } catch (t: Throwable) {
            canvas.fail(t); abort()
        }
    }

    override fun flush() {
        if (done || bx1 < 0) return
        try {
            canvas.makeCurrent()
            val m = markProg
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, layerFbo)
            GLES20.glViewport(0, 0, W, H)
            GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
            GLES20.glDisable(GLES20.GL_BLEND)
            GLES20.glUseProgram(m)
            for ((unit, pair) in listOf("cov" to cov, "grainTile" to grain, "orig" to orig).withIndex()) {
                GLES20.glActiveTexture(GLES20.GL_TEXTURE0 + unit)
                GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, pair.second)
                GLES20.glUniform1i(GLES20.glGetUniformLocation(m, pair.first), unit)
            }
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
            GLES20.glUniform1f(GLES20.glGetUniformLocation(m, "tooth"), p[6])
            GLES20.glUniform1i(GLES20.glGetUniformLocation(m, "kind"), kind)
            GLES20.glUniform3f(GLES20.glGetUniformLocation(m, "rgb"), r, g, b)
            GLES20.glUniform4f(GLES20.glGetUniformLocation(m, "sets"), p[0], p[1], p[2], p[3])      // grain, hard, rim, dry
            GLES20.glUniform2f(GLES20.glGetUniformLocation(m, "more"), p[4], p[5])                 // bleed, dust
            quad(m, bx0.toFloat(), by0.toFloat(), bx1.toFloat(), by1.toFloat())
            comp.strokeDrew(layer, Rect(bx0, by0, bx1, by1))
            if (bx0 < x0) x0 = bx0; if (by0 < y0) y0 = by0; if (bx1 > x1) x1 = bx1; if (by1 > y1) y1 = by1
            bx0 = Int.MAX_VALUE; by0 = Int.MAX_VALUE; bx1 = -1; by1 = -1
            val err = GLES20.glGetError()
            if (err != GLES20.GL_NO_ERROR) throw IllegalStateException("GL error 0x" + Integer.toHexString(err) + " in a dry stroke")
        } catch (t: Throwable) {
            canvas.fail(t); abort()
        }
    }

    private fun free() {
        GLES20.glDeleteFramebuffers(1, intArrayOf(covFbo), 0)
        GLES20.glDeleteTextures(2, intArrayOf(orig, cov), 0)
    }

    override fun end() {
        if (done) return
        flush()
        if (done) return
        done = true
        canvas.dryOver(this)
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
        private const val PAPER = """
uniform sampler2D grainTile;
uniform float tooth;        // picture px a grain tile px
float paper(vec2 p, float px, vec2 shift) { return texture(grainTile, (p / px + shift + 0.5) / 256.0).r; }
float smooth_(float e0, float e1, float x) {
    float t = clamp((x - e0) / max(e1 - e0, 1e-6), 0.0, 1.0);
    return t * t * (3.0 - 2.0 * t);
}
"""
        // a dab: the stick's footprint (R) and how hard it pressed (G), under GL_MAX
        const val DAB = """#version 300 es
precision highp float;
uniform vec4 dab;       // centre x, y; the stick's half length px; its half width as a share of that (1: round)
uniform vec4 axis;      // along the stick (unit) x, y; opacity x pressure; opacity
uniform vec4 edge;      // how torn its edge is; at what paper scale (x tooth); its feathered edge (a share of R); ink: how far the outline strays
out vec4 o;
""" + PAPER + """
void main() {
    vec2 p = gl_FragCoord.xy;
    vec2 d = p - dab.xy;
    float R = dab.z; float thin = dab.w;
    float u = dot(d, axis.xy) / R;
    float v = dot(d, vec2(-axis.y, axis.x)) / (R * thin);
    float r = length(vec2(u, v));
    // the edge torn by the paper (coarse) - a stick crumbles, it is no disc
    r += edge.x * (paper(p, tooth * edge.y, vec2(31.0, 17.0)) - 0.5);
    float shape = clamp((1.0 - r) / edge.z, 0.0, 1.0);
    // ink: the outline wanders a little with the sheet (slow), never a clean compass line
    float rInk = r + edge.w * (paper(p, tooth * 7.0, vec2(71.0, 5.0)) - 0.5);
    float inside = max(0.0, (1.0 - rInk) * R * thin + 1.0);   // px inside the edge, +1 (B)
    o = vec4(shape, axis.z * shape, inside, r < 1.0 + 0.5 / max(R * thin, 1.0) ? axis.w : 0.0);
}
"""
        const val MARK = """#version 300 es
precision highp float;
uniform sampler2D cov;
uniform sampler2D orig;
uniform vec3 rgb;
uniform int kind;           // 0 charcoal, 1 pencil, 2 ink
uniform vec4 sets;          // grain; the pencil's lead 0 soft .. 1 hard; ink's rim; ink's dry pen
uniform vec2 more;          // ink's bleed; charcoal's dust
out vec4 o;
""" + PAPER + """
float speck(vec2 c) { return fract(sin(dot(c, vec2(127.1, 311.7))) * 43758.5453); }
void main() {
    ivec2 px = ivec2(gl_FragCoord.xy);
    vec4 was = texelFetch(orig, px, 0);
    vec4 c4 = texelFetch(cov, px, 0);
    vec2 c = c4.rg;
    if (c.r <= 0.0 && c4.b <= 0.0) { o = was; return; }
    float grain = sets.x; float hard = sets.y; float rim = sets.z; float dry = sets.w;
    float bleed = more.x; float dust = more.y;
    vec2 p = vec2(px);
    float h = 0.72 * paper(p, tooth, vec2(0.0)) + 0.28 * paper(p, tooth * 0.37, vec2(113.0, 59.0));
    float s = c.g;
    float a;
    if (kind == 2) {
        // ink: a crisp edge (B: px inside, +1), as strong as the dab's opacity
        float d = c4.b - 1.0;
        a = smooth_(0.0, 1.0, d / (1.0 + 1.6 * bleed) + 0.5) * c4.a;
        // dried: pooled at the rim, the middle paler
        a *= mix(1.0, 1.0 - 0.22 * rim, smooth_(1.0, 2.5 + 7.0 * rim, d));
        // the sheet drinks unevenly: slow, faint clouds in the ink
        float cloud = paper(p, tooth * 9.0, vec2(151.0, 37.0)) - 0.5;
        a *= 1.0 - (0.05 + 0.10 * rim) * clamp(0.5 - 2.2 * cloud, 0.0, 1.0);
        a *= 0.90 + 0.10 * clamp(s * 1.4, 0.0, 1.0);
        // a dry pen: a light touch only on the peaks
        float gap = dry * (1.2 - 1.1 * clamp(s, 0.0, 1.0)) - 0.12;
        if (gap > 0.0) a *= smooth_(gap - 0.06, gap + 0.06, h);
    } else if (kind == 1) {
        // pencil: graphite is a tone - a grey that deepens with the pressure, as dark as its lead goes
        float sp = clamp(s, 0.0, 1.0);
        float lead = 1.0 - hard;
        float tone = pow(sp, 1.25 + 0.6 * hard) * (0.30 + 0.62 * lead);
        // the paper's tooth under it: the peaks take the lead first, the valleys fill as it is pressed
        float hp = 0.65 * paper(p, tooth * 1.7, vec2(0.0)) + 0.35 * paper(p, tooth * 0.8, vec2(113.0, 59.0));
        float thr = mix(0.66, 0.24, sp * (0.55 + 0.45 * lead));
        float w = mix(0.24, 0.09, grain);
        float cv = smooth_(thr - w, thr + w, hp);
        float mean = clamp(0.5 - 1.7 * (thr - 0.5), 0.3, 1.0);
        a = tone * mix(1.0, min(cv / mean, 1.5), grain);
        a *= smooth_(0.0, 0.5, c.r);                        // the lead's rounded edge
        a *= 0.97 + 0.06 * paper(p, tooth * 0.5, vec2(7.0, 211.0));
        a *= 0.94 + 0.12 * paper(p, tooth * 11.0, vec2(201.0, 77.0));
    } else {
        // charcoal - light: only the peaks take it; pressed: down into the valleys
        float reach = s * (1.05 - 0.4 * grain);
        float soft = 0.05 + 0.22 * (1.0 - grain);
        // powder (Dust): the tooth read finer, every picture px a speck with its own luck
        float n1 = speck(floor(p)), n2 = speck(floor(p * 0.5) + 37.0);
        float fine = 0.5 * paper(p, tooth * 0.17, vec2(41.0, 93.0)) + 0.5 * paper(p, tooth * 0.07, vec2(7.0, 151.0));
        float hd = mix(h, 0.40 * h + 0.60 * fine, dust) + dust * (0.42 * (n1 - 0.5) + 0.22 * (n2 - 0.5));
        a = smooth_(1.0 - reach - soft, 1.0 - reach + soft, hd);
        // ... and the finest of it stays where the stick passed: a haze down in the valleys
        float haze = dust * clamp(s * 1.25, 0.0, 1.0) * (0.10 + 0.30 * n1 * (0.5 + n2));
        a += (1.0 - a) * haze;
        // the stick's feathered edge - with dust, a few specks strayed past it
        a *= smooth_(0.0, 0.45, c.r + dust * 0.30 * (n1 - 0.5) * smooth_(0.0, 0.2, c.r));
        a *= 0.55 + 0.45 * clamp(s * 1.3, 0.0, 1.0);        // a light touch is grey, not black
        a *= 0.82 + 0.36 * paper(p, tooth * 0.21, vec2(7.0, 211.0));
    }
    a = clamp(a, 0.0, 1.0);
    o = vec4(rgb * a, a) + was * (1.0 - a);
}
"""
    }
}
