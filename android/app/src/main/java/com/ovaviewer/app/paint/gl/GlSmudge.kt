package com.ovaviewer.app.paint.gl

import android.graphics.Rect
import android.opengl.GLES20
import android.opengl.GLES30
import com.ovaviewer.app.paint.CardSmudge
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.PaintLayer
import com.ovaviewer.app.paint.Pigment
import com.ovaviewer.app.paint.RealPaint
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.max
import kotlin.math.min

/**
 * 👆🌀 Smudge and the round Mix on the graphics card - Brushes.SmudgeStroke's dab as shader
 * passes. Both work on the picture as seen (the layers up to this one put together, plain:
 * no tooth, no relief's light) and write what they make of it into the layer, opaque:
 *
 *  - the view: a texture of its own, put together once when the stroke begins and kept up to
 *    date as the dabs change it;
 *  - Smudge carries a patch of paint the brush's size (a texture, brush-local): each dab lays
 *    the patch into the view by the brush's soft mask and the patch takes up what it passes;
 *  - Mix carries one colour (a 1 x 1 texture): what is under the dab, averaged, mixed in a
 *    quarter at a time - and works it into the view under it;
 *  - like paint (Pigment: blue into yellow gives greens) or like light, as the brush is set;
 *    only wet paint moves (the drying clock, sent up as a small texture).
 *
 * A dab is three or four small passes, drawn at once; the layer's bitmap gets the stroke's box
 * when it ends (GlCompositor.strokeEnd), as any stroke on the card.
 */
internal class GlSmudge(
    private val canvas: GlCanvas, private val comp: GlCompositor, doc: PaintDoc, private val layer: PaintLayer,
    private val r: Int, private val blend: Boolean, private val pigment: Boolean, private val strength: Float,
    // a library tip as the brush's shape (its alpha, [tipW] x [tipH] px, turned with the stroke) - null: the round one
    private val tip: android.graphics.Bitmap? = null, private val tipW: Float = 0f, private val tipH: Float = 0f,
) : CardSmudge {
    private val d = 2 * r + 1
    private val W = comp.width
    private val H = comp.height
    private val layerFbo: Int
    private val view: Int
    private val viewFbo: Int
    private val patch = IntArray(2)
    private val patchFbo = IntArray(2)
    private val out: Int
    private val outFbo: Int
    private val wet: Int
    private var at = 0              // which of the two patches (Smudge) / carried colours (Mix) is the current one
    private var loaded = false
    private var done = false
    private var x0 = Int.MAX_VALUE; private var y0 = Int.MAX_VALUE; private var x1 = -1; private var y1 = -1
    private val prog = canvas.smudgeProgram()

    init {
        // the picture as seen, up to this layer - before the layer's texture is the stroke's
        val upTo = doc.layers.indexOf(layer).let { if (it < 0) doc.layers.toList() else doc.layers.subList(0, it + 1).toList() }
        comp.compose(doc, upTo, sync = true, plain = true)
        view = GlEnv.texture(W, H, linear = false)
        viewFbo = GlEnv.framebuffer(view)
        GLES30.glBindFramebuffer(GLES30.GL_READ_FRAMEBUFFER, comp.resultFramebuffer)
        GLES30.glBindFramebuffer(GLES30.GL_DRAW_FRAMEBUFFER, viewFbo)
        GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
        GLES30.glBlitFramebuffer(0, 0, W, H, 0, 0, W, H, GLES20.GL_COLOR_BUFFER_BIT, GLES20.GL_NEAREST)
        layerFbo = comp.strokeBegin(layer)
        // Smudge: two patches the brush's size; Mix: two carried colours (1 x 1)
        val side = if (blend) 1 else d
        for (i in 0..1) { patch[i] = half(side, side); patchFbo[i] = GlEnv.framebuffer(patch[i]) }
        out = GlEnv.texture(d, d, linear = false)
        outFbo = GlEnv.framebuffer(out)
        wet = wetTexture(doc)
    }

    /** A texture of half floats where the card draws into those (the patch takes up paint in small steps), else bytes. */
    private fun half(w: Int, h: Int): Int {
        if (!comp.lights()) return GlEnv.texture(w, h, linear = false)
        val ids = IntArray(1)
        GLES20.glGenTextures(1, ids, 0)
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, ids[0])
        GLES30.glTexStorage2D(GLES20.GL_TEXTURE_2D, 1, GLES30.GL_RGBA16F, w, h)
        for (p in intArrayOf(GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_TEXTURE_MAG_FILTER))
            GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, p, GLES20.GL_NEAREST)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_S, GLES20.GL_CLAMP_TO_EDGE)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_T, GLES20.GL_CLAMP_TO_EDGE)
        return ids[0]
    }

    /** How wet the paint is, a cell of the drying clock a texel (1 x 1 white: drying off - all of it moves). */
    private fun wetTexture(doc: PaintDoc): Int {
        val ids = IntArray(1)
        GLES20.glGenTextures(1, ids, 0)
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, ids[0])
        val on = RealPaint.dryS > 0
        val gw = if (on) doc.wet.gw else 1
        val gh = if (on) doc.wet.gh else 1
        val bytes = ByteBuffer.allocateDirect(gw * gh).order(ByteOrder.nativeOrder())
        if (on) {
            val cell = max(1, (W + gw - 1) / gw)
            for (cy in 0 until gh) for (cx in 0 until gw) bytes.put((doc.wet.wet(cx * cell, cy * cell) * 255f + 0.5f).toInt().toByte())
        } else bytes.put(255.toByte())
        bytes.flip()
        GLES20.glPixelStorei(GLES20.GL_UNPACK_ALIGNMENT, 1)
        GLES20.glTexImage2D(GLES20.GL_TEXTURE_2D, 0, GLES30.GL_R8, gw, gh, 0, GLES30.GL_RED, GLES20.GL_UNSIGNED_BYTE, bytes)
        GLES20.glPixelStorei(GLES20.GL_UNPACK_ALIGNMENT, 4)
        for (p in intArrayOf(GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_TEXTURE_MAG_FILTER))
            GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, p, GLES20.GL_LINEAR)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_S, GLES20.GL_CLAMP_TO_EDGE)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_T, GLES20.GL_CLAMP_TO_EDGE)
        return ids[0]
    }

    private fun tex(unit: Int, id: Int, name: String) {
        GLES20.glActiveTexture(GLES20.GL_TEXTURE0 + unit)
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, id)
        GLES20.glUniform1i(GLES20.glGetUniformLocation(prog, name), unit)
    }

    /** One pass: [what] drawn into [fbo] ([tw] x [th]) over the rectangle [rx], [ry] .. + [rw], [rh] of it. */
    private fun pass(what: Int, fbo: Int, tw: Int, th: Int, rx: Float, ry: Float, rw: Float, rh: Float) {
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, fbo)
        GLES20.glViewport(0, 0, tw, th)
        GLES20.glUniform1i(GLES20.glGetUniformLocation(prog, "what"), what)
        GLES20.glUniform4f(GLES20.glGetUniformLocation(prog, "rect"), rx, ry, rx + rw, ry + rh)
        GLES20.glUniform2f(GLES20.glGetUniformLocation(prog, "target"), tw.toFloat(), th.toFloat())
        GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)
    }

    override fun dab(cx: Int, cy: Int, k0: Float, c: Float, s: Float) {
        if (done) return
        try {
            canvas.makeCurrent()
            GLES20.glUseProgram(prog)
            GLES20.glDisable(GLES20.GL_BLEND)
            GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
            GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, canvas.quadBuffer())
            val pos = GLES20.glGetAttribLocation(prog, "pos")
            GLES20.glEnableVertexAttribArray(pos)
            GLES20.glVertexAttribPointer(pos, 2, GLES20.GL_FLOAT, false, 8, 0)
            val ox = (cx - r).toFloat(); val oy = (cy - r).toFloat()
            GLES20.glUniform2f(GLES20.glGetUniformLocation(prog, "origin"), ox, oy)
            GLES20.glUniform1f(GLES20.glGetUniformLocation(prog, "d"), d.toFloat())
            GLES20.glUniform1f(GLES20.glGetUniformLocation(prog, "radius"), r.toFloat())
            GLES20.glUniform2f(GLES20.glGetUniformLocation(prog, "size"), W.toFloat(), H.toFloat())
            GLES20.glUniform1i(GLES20.glGetUniformLocation(prog, "pigment"), if (pigment) 1 else 0)
            GLES20.glUniform1i(GLES20.glGetUniformLocation(prog, "mixing"), if (blend) 1 else 0)
            GLES20.glUniform1i(GLES20.glGetUniformLocation(prog, "loaded"), if (loaded) 1 else 0)
            GLES20.glUniform1f(GLES20.glGetUniformLocation(prog, "k0"), if (blend) k0 * 0.8f else k0)
            GLES20.glUniform1f(GLES20.glGetUniformLocation(prog, "pick"), 1f - strength * 0.85f)
            tex(0, view, "view"); tex(2, out, "laid"); tex(3, wet, "wet")
            tex(4, if (tip != null) canvas.maskTexture(tip) else canvas.blankTexture(), "tipTex")
            GLES20.glUniform4f(GLES20.glGetUniformLocation(prog, "shape"), if (tip != null) tipW else 0f, tipH, c, s)
            val df = d.toFloat()
            if (blend) {
                // the colour it carries: what is under the dab, mixed in a quarter at a time
                tex(1, patch[at], "carry")
                pass(4, patchFbo[1 - at], 1, 1, 0f, 0f, 1f, 1f)
                at = 1 - at
                loaded = true
            } else if (!loaded) {
                // the first dab loads the patch with what is under it, and lays nothing
                tex(1, patch[at], "carry")
                pass(0, patchFbo[at], d, d, 0f, 0f, df, df)
                loaded = true
                GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
                return
            }
            // what the dab makes of the view under it ...
            tex(1, patch[at], "carry")
            pass(1, outFbo, d, d, 0f, 0f, df, df)
            if (!blend) {
                // ... the patch takes up what it passed ...
                pass(2, patchFbo[1 - at], d, d, 0f, 0f, df, df)
                at = 1 - at
            }
            // ... laid into the view and into the layer, where the brush reaches
            // (the view is drawn into here: it must not be bound to a sampler of the program meanwhile,
            // read or not - a card may refuse the draw)
            tex(0, out, "view")
            pass(3, viewFbo, W, H, ox, oy, df, df)
            pass(3, layerFbo, W, H, ox, oy, df, df)
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
            val bx0 = max(0, cx - r); val by0 = max(0, cy - r); val bx1 = min(W, cx + r + 1); val by1 = min(H, cy + r + 1)
            if (bx1 > bx0 && by1 > by0) {
                if (bx0 < x0) x0 = bx0; if (by0 < y0) y0 = by0; if (bx1 > x1) x1 = bx1; if (by1 > y1) y1 = by1
                comp.strokeDrew(layer, Rect(bx0, by0, bx1, by1))
            }
            val err = GLES20.glGetError()
            if (err != GLES20.GL_NO_ERROR) throw IllegalStateException("GL error 0x" + Integer.toHexString(err) + " in a smudge")
        } catch (t: Throwable) {
            canvas.fail(t)
            abort()
        }
    }

    override fun flush() = Unit

    private fun free() {
        GLES20.glDeleteFramebuffers(2, patchFbo, 0)
        GLES20.glDeleteFramebuffers(2, intArrayOf(viewFbo, outFbo), 0)
        GLES20.glDeleteTextures(2, patch, 0)
        GLES20.glDeleteTextures(3, intArrayOf(view, out, wet), 0)
    }

    override fun end() {
        if (done) return
        done = true
        canvas.smudgeOver(this)
        try {
            canvas.makeCurrent()
            comp.strokeEnd(layer, if (x1 < 0) null else Rect(x0, y0, x1, y1))
            free()
        } catch (t: Throwable) {
            canvas.fail(t)
            comp.strokeAbort(layer)
        }
    }

    fun abort() {
        if (done) return
        done = true
        runCatching { comp.strokeAbort(layer); free() }
    }

    companion object {
        const val VERT = """#version 300 es
in vec2 pos;
uniform vec4 rect;      // where in the target, px
uniform vec2 target;
uniform vec2 origin;    // the dab's top-left in the picture
uniform float d;
out vec2 loc;           // the dab's own px, 0 .. d
out vec2 pic;           // the picture's px
void main() {
    loc = pos * d;
    pic = origin + pos * d;
    gl_Position = vec4(mix(rect.xy, rect.zw, pos) / target * 2.0 - 1.0, 0.0, 1.0);
}
"""

        /** The fragment shader, with Pigment's tables written in (see Pigment: the paint model itself, exact colours). */
        fun frag(): String {
            fun arr(rows: Array<FloatArray>) = rows.joinToString(", ") { row -> row.joinToString(", ") { "%.6f".format(java.util.Locale.US, it) } }
            return """#version 300 es
precision highp float;
uniform sampler2D view;     // the picture as seen
uniform sampler2D carry;    // Smudge: the patch (the dab's px); Mix: the colour carried (1 x 1)
uniform sampler2D laid;     // what the dab made (the dab's px)
uniform sampler2D wet;
uniform int what;
uniform int pigment;
uniform int mixing;
uniform int loaded;
uniform float k0;
uniform float pick;
uniform float d;
uniform float radius;
uniform vec2 size;
uniform vec2 origin;
in vec2 loc;
in vec2 pic;
out vec4 o;
const float PRIM[70] = float[70](${arr(Pigment.prim)});
const float SENSE[30] = float[30](${arr(Pigment.sense)});
vec3 toLin(vec3 c) { return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(0.04045, c)); }
vec3 toSrgb(vec3 c) { c = clamp(c, 0.0, 1.0); return mix(c * 12.92, 1.055 * pow(c, vec3(1.0 / 2.4)) - 0.055, step(0.0031308, c)); }
void latent(vec3 srgb, out float ks[10], out vec3 resid, out float strong) {
    vec3 l = toLin(srgb);
    float w = min(l.r, min(l.g, l.b));
    vec3 q = l - w;
    float c = min(q.g, q.b); float m = min(q.r, q.b); float y = min(q.r, q.g);
    float wts[7] = float[7](w, c, m, y, max(q.r - m - y, 0.0), max(q.g - c - y, 0.0), max(q.b - c - m, 0.0));
    vec3 s = vec3(0.0);
    for (int i = 0; i < 10; i++) {
        float refl = 0.0;
        for (int k = 0; k < 7; k++) refl += wts[k] * PRIM[k * 10 + i];
        refl = clamp(refl, 0.01, 1.0);
        ks[i] = (1.0 - refl) * (1.0 - refl) / (2.0 * refl);
        s += refl * vec3(SENSE[i], SENSE[10 + i], SENSE[20 + i]);
    }
    resid = l - s;
    strong = sqrt(max(dot(l, vec3(0.2126, 0.7152, 0.0722)), 0.002));
}
// a towards b by t: like paint (blue into yellow: greens), or like light
vec3 mixc(vec3 a, vec3 b, float t) {
    if (t <= 0.0) return a;
    if (t >= 1.0) return b;
    vec3 light = mix(a, b, t);
    vec3 df = abs(a - b);
    if (pigment == 0 || (df.r + df.g + df.b) * 255.0 <= 12.0) return light;
    float ka[10]; float kb[10]; vec3 ra; vec3 rb; float sa; float sb;
    latent(a, ka, ra, sa); latent(b, kb, rb, sb);
    float wa = (1.0 - t) * sa; float wb = t * sb;
    float share = wb / max(wa + wb, 1e-12);
    vec3 l = vec3(0.0);
    for (int i = 0; i < 10; i++) {
        float ks = mix(ka[i], kb[i], share);
        float refl = 1.0 + ks - sqrt(ks * ks + 2.0 * ks);
        l += refl * vec3(SENSE[i], SENSE[10 + i], SENSE[20 + i]);
    }
    return toSrgb(l + mix(ra, rb, share));
}
uniform sampler2D tipTex;   // a library tip as the brush's shape (its alpha)
uniform vec4 shape;         // its width, height (px), the heading's cos, sin - width 0: the round brush
float tipAt(vec2 dd) {
    vec2 q = vec2((dd.x * shape.z + dd.y * shape.w) / shape.x + 0.5, (-dd.x * shape.w + dd.y * shape.z) / shape.y + 0.5);
    if (q.x <= 0.0 || q.y <= 0.0 || q.x >= 1.0 || q.y >= 1.0) return 0.0;
    return texture(tipTex, q).a;
}
// the brush at dd px from its middle: solid middle, soft out to its rim - or the library tip
float maskAt(vec2 dd) {
    if (shape.x > 0.0) return tipAt(dd);
    float dist = length(dd) / radius;
    if (dist >= 1.0) return 0.0;
    float m = 1.0 - dist * dist;
    return m * m;
}
float tip() { return maskAt(floor(loc) - radius); }
bool inside() { return pic.x >= 0.0 && pic.y >= 0.0 && pic.x < size.x && pic.y < size.y; }
void main() {
    vec2 vuv = pic / size;
    vec2 luv = loc / d;
    if (what == 0) { o = vec4(texture(view, vuv).rgb, 1.0); return; }          // the patch loaded
    if (what == 4) {
        // Mix: what is under the dab (its mask's average over a grid), into the colour carried
        vec3 s = vec3(0.0); float w = 0.0;
        for (int j = 0; j < 12; j++) for (int i = 0; i < 12; i++) {
            vec2 q = (vec2(float(i), float(j)) + 0.5) / 12.0 * d;
            float m = maskAt(q - 0.5 - radius);
            if (m <= 0.0) continue;
            vec2 p = origin + q;
            if (p.x < 0.0 || p.y < 0.0 || p.x >= size.x || p.y >= size.y) continue;
            s += texture(view, p / size).rgb * m; w += m;
        }
        vec3 was = texture(carry, vec2(0.5)).rgb;
        if (w <= 0.0) { o = vec4(was, 1.0); return; }
        vec3 under = s / w;
        o = vec4(loaded == 1 ? mixc(was, under, 0.25) : under, 1.0);
        return;
    }
    float m = tip() * (inside() ? texture(wet, vuv).r : 0.0);
    if (what == 1) {
        // what the dab makes of the view: the carried paint laid in by the mask
        vec3 v = texture(view, vuv).rgb;
        vec3 c = mixing == 1 ? texture(carry, vec2(0.5)).rgb : texture(carry, luv).rgb;
        float k = m * k0;
        o = vec4(k <= 0.003 * (mixing == 1 ? 1.0 : k0) ? v : mixc(v, c, k), 1.0);
        return;
    }
    if (what == 2) {
        // Smudge: the patch takes up what it passed
        vec3 p = texture(carry, luv).rgb;
        o = vec4(m <= 0.003 ? p : mix(p, texture(laid, luv).rgb, pick * m), 1.0);
        return;
    }
    // what == 3: laid into the view / the layer, where the brush reaches
    if ((mixing == 1 ? m * k0 : m) <= 0.003) discard;
    o = vec4(texture(laid, luv).rgb, 1.0);
}
"""
        }
    }
}
