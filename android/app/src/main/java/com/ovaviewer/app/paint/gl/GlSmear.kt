package com.ovaviewer.app.paint.gl

import android.graphics.Rect
import android.opengl.GLES20
import android.opengl.GLES30
import com.ovaviewer.app.paint.CardSmear
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.PaintLayer
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.max
import kotlin.math.min

/**
 * 🌊 Smear on the graphics card - Drag.SmearStroke's hairs, each a texel of small textures:
 * the colour a hair drags, what it has lately passed, the load it grabbed and how much of it
 * is left. A step of the brush (under a pixel on) is two passes: every hair reads the view
 * under it and works out its new state and the colour it lays (four targets at once); then the
 * hairs' pixels are written into the view and the layer as points.
 *
 * (All hairs of a step read the view as the step found it; on the CPU a hair saw what its
 * neighbours of the same step had just laid where two share a pixel.)
 */
internal class GlSmear(
    private val canvas: GlCanvas, private val comp: GlCompositor, doc: PaintDoc, private val layer: PaintLayer,
    private val n: Int, rim: FloatArray, private val edge: Float, private val grab: Float,
) : CardSmear {
    private val W = comp.width
    private val H = comp.height
    private val layerFbo: Int
    private val view: Int
    private val viewFbo: Int
    private val state = Array(2) { IntArray(3) }
    private val laid: Int
    private val fbo = IntArray(2)
    private val rimTex: Int
    private var at = 0
    private var done = false
    private var x0 = Int.MAX_VALUE; private var y0 = Int.MAX_VALUE; private var x1 = -1; private var y1 = -1
    private val hairs = canvas.smearProgram()
    private val points = canvas.smearPointsProgram()

    init {
        val upTo = doc.layers.indexOf(layer).let { if (it < 0) doc.layers.toList() else doc.layers.subList(0, it + 1).toList() }
        comp.compose(doc, upTo, sync = true, plain = true)
        view = GlEnv.texture(W, H, linear = false)
        viewFbo = GlEnv.framebuffer(view)
        GLES30.glBindFramebuffer(GLES30.GL_READ_FRAMEBUFFER, comp.resultFramebuffer)
        GLES30.glBindFramebuffer(GLES30.GL_DRAW_FRAMEBUFFER, viewFbo)
        GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
        GLES30.glBlitFramebuffer(0, 0, W, H, 0, 0, W, H, GLES20.GL_COLOR_BUFFER_BIT, GLES20.GL_NEAREST)
        layerFbo = comp.strokeBegin(layer)
        laid = GlEnv.texture(n, 1, linear = false)
        for (k in 0..1) {
            for (i in 0..2) state[k][i] = floats()
            val ids = IntArray(1)
            GLES20.glGenFramebuffers(1, ids, 0)
            fbo[k] = ids[0]
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, fbo[k])
            for (i in 0..2) GLES20.glFramebufferTexture2D(GLES20.GL_FRAMEBUFFER, GLES20.GL_COLOR_ATTACHMENT0 + i, GLES20.GL_TEXTURE_2D, state[k][i], 0)
            GLES20.glFramebufferTexture2D(GLES20.GL_FRAMEBUFFER, GLES20.GL_COLOR_ATTACHMENT0 + 3, GLES20.GL_TEXTURE_2D, laid, 0)
            GLES30.glDrawBuffers(4, intArrayOf(GLES20.GL_COLOR_ATTACHMENT0, GLES20.GL_COLOR_ATTACHMENT0 + 1,
                GLES20.GL_COLOR_ATTACHMENT0 + 2, GLES20.GL_COLOR_ATTACHMENT0 + 3), 0)
            check(GLES20.glCheckFramebufferStatus(GLES20.GL_FRAMEBUFFER) == GLES20.GL_FRAMEBUFFER_COMPLETE) { "no framebuffer for the smear's hairs" }
            GLES20.glViewport(0, 0, n, 1)
            GLES20.glClearColor(0f, 0f, 0f, 0f)
            GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)
        }
        // each hair's weight (the rim touches less; a library tip's own density)
        val ids = IntArray(1)
        GLES20.glGenTextures(1, ids, 0); rimTex = ids[0]
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, rimTex)
        val bytes = ByteBuffer.allocateDirect(n * 4).order(ByteOrder.nativeOrder()).asFloatBuffer()
        bytes.put(rim, 0, n).flip()
        GLES20.glTexImage2D(GLES20.GL_TEXTURE_2D, 0, GLES30.GL_R32F, n, 1, 0, GLES30.GL_RED, GLES20.GL_FLOAT, bytes)
        for (p in intArrayOf(GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_TEXTURE_MAG_FILTER)) GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, p, GLES20.GL_NEAREST)
        check(GLES20.glGetError() == GLES20.GL_NO_ERROR) { "GL error making the smear" }
    }

    private fun floats(): Int {
        val ids = IntArray(1)
        GLES20.glGenTextures(1, ids, 0)
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, ids[0])
        GLES30.glTexStorage2D(GLES20.GL_TEXTURE_2D, 1, GLES30.GL_RGBA16F, n, 1)
        for (p in intArrayOf(GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_TEXTURE_MAG_FILTER)) GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, p, GLES20.GL_NEAREST)
        return ids[0]
    }

    private fun tex(p: Int, unit: Int, id: Int, name: String) {
        GLES20.glActiveTexture(GLES20.GL_TEXTURE0 + unit)
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, id)
        GLES20.glUniform1i(GLES20.glGetUniformLocation(p, name), unit)
    }

    override fun step(x: Float, y: Float, nx: Float, ny: Float, kA: Float, kPull: Float, decay: Float, str: Float) {
        if (done) return
        try {
            canvas.makeCurrent()
            GLES20.glDisable(GLES20.GL_BLEND)
            GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
            // 1. every hair: its new state and what it lays
            var p = hairs
            GLES20.glUseProgram(p)
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, fbo[1 - at])
            GLES20.glViewport(0, 0, n, 1)
            tex(p, 0, view, "view"); tex(p, 1, state[at][0], "drag"); tex(p, 2, state[at][1], "around")
            tex(p, 3, state[at][2], "load"); tex(p, 4, rimTex, "rim")
            GLES20.glUniform4f(GLES20.glGetUniformLocation(p, "place"), x, y, nx, ny)
            GLES20.glUniform4f(GLES20.glGetUniformLocation(p, "rates"), kA, kPull, decay, str)
            GLES20.glUniform4f(GLES20.glGetUniformLocation(p, "sets"), edge, grab, n.toFloat(), 0f)
            GLES20.glUniform2f(GLES20.glGetUniformLocation(p, "size"), W.toFloat(), H.toFloat())
            GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, canvas.quadBuffer())
            val pos = GLES20.glGetAttribLocation(p, "pos")
            GLES20.glEnableVertexAttribArray(pos)
            GLES20.glVertexAttribPointer(pos, 2, GLES20.GL_FLOAT, false, 8, 0)
            GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)
            at = 1 - at
            // 2. the hairs' pixels into the view and the layer (a point a hair, placed by its number)
            p = points
            GLES20.glUseProgram(p)
            for (i in 0..3) GLES20.glDisableVertexAttribArray(i)
            tex(p, 0, laid, "laid")
            GLES20.glUniform4f(GLES20.glGetUniformLocation(p, "place"), x, y, nx, ny)
            GLES20.glUniform2f(GLES20.glGetUniformLocation(p, "size"), W.toFloat(), H.toFloat())
            GLES20.glUniform1f(GLES20.glGetUniformLocation(p, "count"), n.toFloat())
            GLES20.glViewport(0, 0, W, H)
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, viewFbo)
            GLES20.glDrawArrays(GLES20.GL_POINTS, 0, n)
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, layerFbo)
            GLES20.glDrawArrays(GLES20.GL_POINTS, 0, n)
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
            val rx = kotlin.math.abs(nx) + 2f; val ry = kotlin.math.abs(ny) + 2f
            val bx0 = max(0, (x - rx).toInt()); val by0 = max(0, (y - ry).toInt())
            val bx1 = min(W, (x + rx).toInt() + 1); val by1 = min(H, (y + ry).toInt() + 1)
            if (bx1 > bx0 && by1 > by0) {
                if (bx0 < x0) x0 = bx0; if (by0 < y0) y0 = by0; if (bx1 > x1) x1 = bx1; if (by1 > y1) y1 = by1
                comp.strokeDrew(layer, Rect(bx0, by0, bx1, by1))
            }
        } catch (t: Throwable) {
            canvas.fail(t); abort()
        }
    }

    override fun flush() {
        if (done) return
        val err = GLES20.glGetError()
        if (err != GLES20.GL_NO_ERROR) { canvas.fail(IllegalStateException("GL error 0x" + Integer.toHexString(err) + " in a smear")); abort() }
    }

    private fun free() {
        GLES20.glDeleteFramebuffers(2, fbo, 0)
        GLES20.glDeleteFramebuffers(1, intArrayOf(viewFbo), 0)
        for (k in 0..1) GLES20.glDeleteTextures(3, state[k], 0)
        GLES20.glDeleteTextures(3, intArrayOf(view, laid, rimTex), 0)
    }

    override fun end() {
        if (done) return
        flush()
        if (done) return
        done = true
        canvas.smearOver(this)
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
void main() { gl_Position = vec4(pos * 2.0 - 1.0, 0.0, 1.0); }
"""
        // (colours in 0..255, as the CPU's hairs keep them)
        const val HAIRS = """#version 300 es
precision highp float;
precision highp int;
uniform sampler2D view;
uniform sampler2D drag;     // rgb: the colour dragged; a: how much of the load is left
uniform sampler2D around;   // rgb: lately passed; a: the hair has started
uniform sampler2D load;     // rgb: the load grabbed
uniform sampler2D rim;
uniform vec4 place;         // the brush's middle x, y; half the brush across the way, x, y
uniform vec4 rates;         // kA, kPull, decay, strength
uniform vec4 sets;          // edge, grab, hairs
uniform vec2 size;
layout(location = 0) out vec4 oDrag;
layout(location = 1) out vec4 oAround;
layout(location = 2) out vec4 oLoad;
layout(location = 3) out vec4 oLaid;
void main() {
    int i = int(gl_FragCoord.x);
    vec4 dg = texelFetch(drag, ivec2(i, 0), 0);
    vec4 ar = texelFetch(around, ivec2(i, 0), 0);
    vec4 ld = texelFetch(load, ivec2(i, 0), 0);
    oDrag = dg; oAround = ar; oLoad = ld; oLaid = vec4(0.0);
    float w = texelFetch(rim, ivec2(i, 0), 0).r;
    if (w <= 0.004) return;
    float t = (float(i) + 0.5) / sets.z * 2.0 - 1.0;
    ivec2 p = ivec2(int(place.x + place.z * t + 0.5), int(place.y + place.w * t + 0.5));
    if (p.x < 0 || p.y < 0 || p.x >= int(size.x) || p.y >= int(size.y)) return;
    vec3 u = floor(texelFetch(view, p, 0).rgb * 255.0 + 0.5);
    if (ar.a < 0.5) {
        oDrag = vec4(u, 0.0); oAround = vec4(u, 1.0); oLoad = vec4(u, 0.0);
        return;
    }
    vec3 h = dg.rgb; float amount = dg.a; vec3 a = ar.rgb; vec3 l = ld.rgb;
    // stands out from what the hair has been passing: grabbed, carried on whole
    vec3 sd = abs(u - a);
    float stand = max(sd.r, max(sd.g, sd.b));
    if (stand > sets.x && sets.y > 0.0) {
        vec3 cd = abs(l - a);
        float carried = max(cd.r, max(cd.g, cd.b)) * amount;
        if (stand * sets.y >= carried) { l += (u - l) * sets.y; amount = 1.0; }
    }
    a += (u - a) * rates.x;
    float wgt = w * rates.w;
    // the colour dragged along as a mass, and what was grabbed, laid on whole until the load runs out
    vec3 c = u + (h - u) * (wgt * 0.85);
    float k = amount * min(1.0, wgt * 1.4);
    if (k > 0.002) c += (l - c) * k;
    h += (u - h) * rates.y;
    amount *= rates.z;
    oDrag = vec4(h, amount); oAround = vec4(a, 1.0); oLoad = vec4(l, 0.0);
    oLaid = vec4(clamp(floor(c + 0.5), 0.0, 255.0) / 255.0, 1.0);
}
"""
        const val POINT_VERT = """#version 300 es
precision highp float;
precision highp int;
uniform sampler2D laid;
uniform vec4 place;
uniform vec2 size;
uniform float count;
out vec4 colour;
void main() {
    int i = gl_VertexID;
    colour = texelFetch(laid, ivec2(i, 0), 0);
    float t = (float(i) + 0.5) / count * 2.0 - 1.0;
    vec2 p = vec2(float(int(place.x + place.z * t + 0.5)), float(int(place.y + place.w * t + 0.5))) + 0.5;
    gl_PointSize = 1.0;
    // (a hair that lays nothing: off the target)
    gl_Position = colour.a < 0.5 ? vec4(-2.0, -2.0, 0.0, 1.0) : vec4(p / size * 2.0 - 1.0, 0.0, 1.0);
}
"""
        const val POINT_FRAG = """#version 300 es
precision highp float;
in vec4 colour;
out vec4 o;
void main() { o = vec4(colour.rgb, 1.0); }
"""
    }
}
