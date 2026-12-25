package com.ovaviewer.app.paint.gl

import android.graphics.Rect
import android.opengl.GLES20
import android.opengl.GLES30
import com.ovaviewer.app.paint.CardPush
import com.ovaviewer.app.paint.LagTile
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.PaintLayer
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * 🧊 Push on the graphics card - Drag.PushStroke's step as three small passes:
 *
 *  - the paint as it was (the view, plain) and a field of how far the paint at each pixel
 *    has come (a float texture, zero at the start);
 *  - a step: under the brush the field is carried along with the push (read a little way
 *    back, the move added by the brush's weight - less where Ice lags), into a brush-sized
 *    texture; that is written into the field; and the layer there becomes the paint from
 *    where the field says it came.
 */
internal class GlPush(
    private val canvas: GlCanvas, private val comp: GlCompositor, doc: PaintDoc, private val layer: PaintLayer,
    private val r: Int, private val ice: Float,
    private val tip: android.graphics.Bitmap? = null, private val tipW: Float = 0f, private val tipH: Float = 0f,
) : CardPush {
    private val side = 2 * r + 1
    private val W = comp.width
    private val H = comp.height
    private val layerFbo: Int
    private val source: Int
    private val field: Int
    private val fieldFbo: Int
    private val step: Int
    private val stepFbo: Int
    private val lag: Int
    private var done = false
    private var x0 = Int.MAX_VALUE; private var y0 = Int.MAX_VALUE; private var x1 = -1; private var y1 = -1
    private val prog = canvas.pushProgram()

    init {
        val upTo = doc.layers.indexOf(layer).let { if (it < 0) doc.layers.toList() else doc.layers.subList(0, it + 1).toList() }
        comp.compose(doc, upTo, sync = true, plain = true)
        source = GlEnv.texture(W, H, linear = true)
        val sFbo = GlEnv.framebuffer(source)
        GLES30.glBindFramebuffer(GLES30.GL_READ_FRAMEBUFFER, comp.resultFramebuffer)
        GLES30.glBindFramebuffer(GLES30.GL_DRAW_FRAMEBUFFER, sFbo)
        GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
        GLES30.glBlitFramebuffer(0, 0, W, H, 0, 0, W, H, GLES20.GL_COLOR_BUFFER_BIT, GLES20.GL_NEAREST)
        GLES20.glDeleteFramebuffers(1, intArrayOf(sFbo), 0)
        layerFbo = comp.strokeBegin(layer)
        // the field: whole floats where the card draws into those (a long push is hundreds of px, to a fraction), else halves
        var f = floats(W, H, GLES30.GL_RG32F)
        var ff = fbo(f)
        if (ff == 0) { GLES20.glDeleteTextures(1, intArrayOf(f), 0); f = floats(W, H, GLES30.GL_RG16F); ff = fbo(f) }
        check(ff != 0) { "no float framebuffer for the push" }
        field = f; fieldFbo = ff
        GLES20.glViewport(0, 0, W, H)
        GLES20.glClearColor(0f, 0f, 0f, 0f)
        GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)
        val st = floats(side, side, GLES30.GL_RG32F)
        val sf = fbo(st)
        if (sf != 0) { step = st; stepFbo = sf } else {
            GLES20.glDeleteTextures(1, intArrayOf(st), 0)
            step = floats(side, side, GLES30.GL_RG16F); stepFbo = fbo(step)
            check(stepFbo != 0) { "no float framebuffer for the push's step" }
        }
        // Ice: each pixel's own lag, a 64 px tile
        val ids = IntArray(1)
        GLES20.glGenTextures(1, ids, 0); lag = ids[0]
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, lag)
        val bytes = ByteBuffer.allocateDirect(64 * 64).order(ByteOrder.nativeOrder())
        for (v in LagTile.values) bytes.put((v.coerceIn(0f, 1f) * 255f + 0.5f).toInt().toByte())
        bytes.flip()
        GLES20.glPixelStorei(GLES20.GL_UNPACK_ALIGNMENT, 1)
        GLES20.glTexImage2D(GLES20.GL_TEXTURE_2D, 0, GLES30.GL_R8, 64, 64, 0, GLES30.GL_RED, GLES20.GL_UNSIGNED_BYTE, bytes)
        GLES20.glPixelStorei(GLES20.GL_UNPACK_ALIGNMENT, 4)
        for (p in intArrayOf(GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_TEXTURE_MAG_FILTER)) GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, p, GLES20.GL_NEAREST)
        while (GLES20.glGetError() != GLES20.GL_NO_ERROR) { /* (a format tried and not had) */ }
    }

    private fun floats(w: Int, h: Int, format: Int): Int {
        val ids = IntArray(1)
        GLES20.glGenTextures(1, ids, 0)
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, ids[0])
        GLES30.glTexStorage2D(GLES20.GL_TEXTURE_2D, 1, format, w, h)
        for (p in intArrayOf(GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_TEXTURE_MAG_FILTER)) GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, p, GLES20.GL_NEAREST)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_S, GLES20.GL_CLAMP_TO_EDGE)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_T, GLES20.GL_CLAMP_TO_EDGE)
        return ids[0]
    }

    /** A framebuffer on [texture], or 0 when the card cannot draw into its format. */
    private fun fbo(texture: Int): Int {
        val ids = IntArray(1)
        GLES20.glGenFramebuffers(1, ids, 0)
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, ids[0])
        GLES20.glFramebufferTexture2D(GLES20.GL_FRAMEBUFFER, GLES20.GL_COLOR_ATTACHMENT0, GLES20.GL_TEXTURE_2D, texture, 0)
        if (GLES20.glCheckFramebufferStatus(GLES20.GL_FRAMEBUFFER) == GLES20.GL_FRAMEBUFFER_COMPLETE) return ids[0]
        GLES20.glDeleteFramebuffers(1, ids, 0)
        return 0
    }

    private fun pass(what: Int, target: Int, tw: Int, th: Int, rx: Float, ry: Float) {
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, target)
        GLES20.glViewport(0, 0, tw, th)
        GLES20.glUniform1i(GLES20.glGetUniformLocation(prog, "what"), what)
        GLES20.glUniform4f(GLES20.glGetUniformLocation(prog, "rect"), rx, ry, rx + side, ry + side)
        GLES20.glUniform2f(GLES20.glGetUniformLocation(prog, "target"), tw.toFloat(), th.toFloat())
        GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)
    }

    override fun step(cx: Float, cy: Float, mx: Float, my: Float, str: Float, c: Float, s: Float) {
        if (done) return
        try {
            canvas.makeCurrent()
            val icx = cx.roundToInt(); val icy = cy.roundToInt()
            GLES20.glUseProgram(prog)
            GLES20.glDisable(GLES20.GL_BLEND)
            GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
            GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, canvas.quadBuffer())
            val pos = GLES20.glGetAttribLocation(prog, "pos")
            GLES20.glEnableVertexAttribArray(pos)
            GLES20.glVertexAttribPointer(pos, 2, GLES20.GL_FLOAT, false, 8, 0)
            for ((unit, pair) in listOf("source" to source, "field" to field, "stepped" to step, "lag" to lag).withIndex()) {
                GLES20.glActiveTexture(GLES20.GL_TEXTURE0 + unit)
                GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, pair.second)
                GLES20.glUniform1i(GLES20.glGetUniformLocation(prog, pair.first), unit)
            }
            GLES20.glActiveTexture(GLES20.GL_TEXTURE4)
            GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, if (tip != null) canvas.maskTexture(tip) else canvas.blankTexture())
            GLES20.glUniform1i(GLES20.glGetUniformLocation(prog, "tipTex"), 4)
            GLES20.glUniform4f(GLES20.glGetUniformLocation(prog, "shape"), if (tip != null) tipW else 0f, tipH, c, s)
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
            GLES20.glUniform2i(GLES20.glGetUniformLocation(prog, "origin"), icx - r, icy - r)
            GLES20.glUniform1f(GLES20.glGetUniformLocation(prog, "radius"), r.toFloat())
            GLES20.glUniform2f(GLES20.glGetUniformLocation(prog, "size"), W.toFloat(), H.toFloat())
            GLES20.glUniform4f(GLES20.glGetUniformLocation(prog, "move"), mx, my, str, ice)
            val ox = (icx - r).toFloat(); val oy = (icy - r).toFloat()
            pass(0, stepFbo, side, side, 0f, 0f)        // the field carried along, the move added
            // (the field is drawn into: not bound to the program's sampler meanwhile)
            GLES20.glActiveTexture(GLES20.GL_TEXTURE1); GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, step); GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
            pass(1, fieldFbo, W, H, ox, oy)             // ... written into the field
            pass(2, layerFbo, W, H, ox, oy)             // ... and the paint from where it came
            val bx0 = max(0, icx - r); val by0 = max(0, icy - r); val bx1 = min(W, icx + r + 1); val by1 = min(H, icy + r + 1)
            if (bx1 > bx0 && by1 > by0) {
                if (bx0 < x0) x0 = bx0; if (by0 < y0) y0 = by0; if (bx1 > x1) x1 = bx1; if (by1 > y1) y1 = by1
                comp.strokeDrew(layer, Rect(bx0, by0, bx1, by1))
            }
            val err = GLES20.glGetError()
            if (err != GLES20.GL_NO_ERROR) throw IllegalStateException("GL error 0x" + Integer.toHexString(err) + " in a push")
        } catch (t: Throwable) {
            canvas.fail(t); abort()
        }
    }

    override fun flush() = Unit

    private fun free() {
        GLES20.glDeleteFramebuffers(2, intArrayOf(fieldFbo, stepFbo), 0)
        GLES20.glDeleteTextures(4, intArrayOf(source, field, step, lag), 0)
    }

    override fun end() {
        if (done) return
        done = true
        canvas.pushOver(this)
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
        const val VERT = """#version 300 es
in vec2 pos;
uniform vec4 rect;
uniform vec2 target;
void main() { gl_Position = vec4(mix(rect.xy, rect.zw, pos) / target * 2.0 - 1.0, 0.0, 1.0); }
"""
        const val FRAG = """#version 300 es
precision highp float;
precision highp int;
uniform sampler2D source;   // the paint as it was
uniform sampler2D field;    // how far the paint at each pixel has come (x, y)
uniform sampler2D stepped;  // this step's field under the brush (the brush's own px)
uniform sampler2D lag;
uniform int what;
uniform ivec2 origin;       // the brush's square's top-left pixel
uniform float radius;
uniform vec2 size;
uniform vec4 move;          // the step's move x, y; the strength; Ice
out vec4 o;
uniform sampler2D tipTex;   // a library tip as the brush's shape (its alpha)
uniform vec4 shape;         // its width, height (px), the heading's cos, sin - width 0: the round brush
float tipAt(vec2 dd) {
    vec2 q = vec2((dd.x * shape.z + dd.y * shape.w) / shape.x + 0.5, (-dd.x * shape.w + dd.y * shape.z) / shape.y + 0.5);
    if (q.x <= 0.0 || q.y <= 0.0 || q.x >= 1.0 || q.y >= 1.0) return 0.0;
    return texture(tipTex, q).a;
}
// the brush's weight at its own pixel q: full to 55 % of the way out, then falling - given a body
float weight(ivec2 q) {
    if (shape.x > 0.0) { float g = tipAt(vec2(q) - radius); if (g <= 0.0) return 0.0; float kk = 1.0 - g; return 1.0 - kk * kk * kk; }
    float dist = length(vec2(q) - radius) / radius;
    if (dist >= 1.0) return 0.0;
    float grey = dist < 0.55 ? 1.0 : 1.0 - (dist - 0.55) / 0.45;
    float k = 1.0 - grey;
    return 1.0 - k * k * k;
}
vec2 fieldAt(vec2 s) {
    s = clamp(s, vec2(0.0), size - 1.0);
    ivec2 i = ivec2(min(s, size - 2.0));
    i = max(i, ivec2(0));
    vec2 f = s - vec2(i);
    vec2 a = texelFetch(field, i, 0).rg; vec2 b = texelFetch(field, i + ivec2(1, 0), 0).rg;
    vec2 c = texelFetch(field, i + ivec2(0, 1), 0).rg; vec2 d = texelFetch(field, i + ivec2(1, 1), 0).rg;
    return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}
void main() {
    ivec2 f = ivec2(gl_FragCoord.xy);
    if (what == 0) {
        // (drawn into the brush's own square)
        ivec2 p = origin + f;
        float g = weight(f);
        if (g <= 0.0 || p.x < 0 || p.y < 0 || p.x >= int(size.x) || p.y >= int(size.y)) { o = vec4(0.0); return; }
        g *= move.z;
        if (move.w > 0.0) g *= 1.0 - move.w * texelFetch(lag, p & 63, 0).r;
        vec2 gm = g * move.xy;
        o = vec4(fieldAt(vec2(p) - gm) + gm, 0.0, 1.0);
        return;
    }
    ivec2 q = f - origin;
    if (weight(q) <= 0.0) discard;
    vec2 dd = texelFetch(stepped, q, 0).rg;
    if (what == 1) { o = vec4(dd, 0.0, 1.0); return; }
    vec2 s = clamp(vec2(f) - dd, vec2(0.0), size - 1.0);
    o = vec4(texture(source, (s + 0.5) / size).rgb, 1.0);
}
"""
    }
}
