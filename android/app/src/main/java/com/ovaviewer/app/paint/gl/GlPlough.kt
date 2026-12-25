package com.ovaviewer.app.paint.gl

import android.graphics.Bitmap
import android.graphics.Rect
import android.opengl.GLES20
import android.opengl.GLES30
import com.ovaviewer.app.paint.CardSink
import com.ovaviewer.app.paint.PaintLayer
import kotlin.math.max
import kotlin.math.min

/**
 * ⛰ A Paint stroke on an impasto layer that pushes the paint it passes (Move) - the desktop's
 * push (GpuView's plough), on the phone's paint. The phone keeps no thickness map: a layer's
 * coverage stands for its thickness (see Impasto), so what is pushed is the paint itself.
 *
 * The brush's own engine lays its stroke into a buffer of its own (GlBrush, as a blend mode's
 * stroke). The paint that was on the layer ([u]: at the start a copy of it) is worked at each
 * step of the brush ([step]): under the brush's own swatch - its hairs that touch at that
 * pressure, its tip's shape (a mask in the stamp's frame, see Plougher) - the paint standing
 * above the brush's level is scraped off, each lane of hairs its own share, and laid just
 * past the swatch's own edge in that lane: most of it ahead (a ragged front the brush keeps
 * pushing), the rest at the nearer side (ridges along the stroke), with its colour. Laid as
 * points into a half-float buffer ([dep]), then over what was left. The layer is the stroke
 * over that, made again for the boxes that changed (a touch event's worth: [flush]); the
 * light follows (strokeDrew), and the pen-up reads the box back as every stroke's.
 *
 * Needs half-float buffers the card can draw into and blend (as the impasto light's); where
 * it cannot, the stroke is laid without the push (see GlCanvas.plough).
 */
internal class GlPlough(
    private val canvas: GlCanvas, private val comp: GlCompositor, private val layer: PaintLayer,
) : CardSink {
    private val W = comp.width
    private val H = comp.height
    private val layerFbo: Int
    private val u: Int; private val uFbo: Int
    private val prev: Int; private val prevFbo: Int
    private val dep: Int; private val depFbo: Int
    private val buffer: Int; private val bufferFbo: Int
    private var done = false
    private var pending: Rect? = null       // what changed since the last flush (stroke and push)
    private var all: Rect? = null           // ... over the whole stroke (read back at the pen-up)
    private val brush: GlBrush

    init {
        layerFbo = comp.strokeBegin(layer)
        val layerTex = comp.textureOf(layer)
        u = half(); uFbo = GlEnv.framebuffer(u)
        prev = half(); prevFbo = GlEnv.framebuffer(prev)
        dep = half(); depFbo = GlEnv.framebuffer(dep)
        check(GLES20.glCheckFramebufferStatus(GLES20.GL_FRAMEBUFFER) == GLES20.GL_FRAMEBUFFER_COMPLETE) { "no half-float framebuffer" }
        // the layer's paint as it is, into the work buffer
        val copy = canvas.ploughProgram(2)
        GLES20.glUseProgram(copy)
        bind(copy, 0, layerTex, "src")
        quad(copy, uFbo, Rect(0, 0, W, H))
        buffer = GlEnv.texture(W, H, linear = false)
        bufferFbo = GlEnv.framebuffer(buffer)
        GLES20.glViewport(0, 0, W, H)
        GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
        GLES20.glClearColor(0f, 0f, 0f, 0f)
        GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)
        brush = GlBrush(canvas, comp, layer, false, into = bufferFbo) { box -> grow(box) }
        val err = GLES20.glGetError()
        check(err == GLES20.GL_NO_ERROR) { "GL error 0x" + Integer.toHexString(err) + " starting the push" }
    }

    private fun half(): Int {
        val ids = IntArray(1)
        GLES20.glGenTextures(1, ids, 0)
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, ids[0])
        GLES30.glTexStorage2D(GLES20.GL_TEXTURE_2D, 1, GLES30.GL_RGBA16F, W, H)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_NEAREST)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MAG_FILTER, GLES20.GL_NEAREST)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_S, GLES20.GL_CLAMP_TO_EDGE)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_T, GLES20.GL_CLAMP_TO_EDGE)
        return ids[0]
    }

    private fun grow(box: Rect) {
        // (inside the canvas only: a stroke begun past its edge gave a box with no width - a
        // negative one into glScissor, GL_INVALID_VALUE, and the stroke was dropped)
        val b = Rect(box)
        if (!b.intersect(0, 0, W, H) || b.isEmpty) return
        val p = pending
        if (p == null) pending = b else p.union(b)
    }

    private fun bind(p: Int, unit: Int, tex: Int, name: String) {
        GLES20.glActiveTexture(GLES20.GL_TEXTURE0 + unit)
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, tex)
        GLES20.glUniform1i(GLES20.glGetUniformLocation(p, name), unit)
    }

    /** The bound program over [box] of [fbo] (picture px): GlPixels.VERT's quad laid on it. */
    private fun quad(p: Int, fbo: Int, box: Rect) {
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, fbo)
        GLES20.glViewport(0, 0, W, H)
        GLES20.glDisable(GLES20.GL_BLEND)
        GLES20.glUniform4f(GLES20.glGetUniformLocation(p, "rect"), box.left.toFloat(), box.top.toFloat(),
            box.right.toFloat(), box.bottom.toFloat())
        GLES20.glUniform2f(GLES20.glGetUniformLocation(p, "size"), W.toFloat(), H.toFloat())
        GLES20.glEnable(GLES20.GL_SCISSOR_TEST)
        GLES20.glScissor(box.left, box.top, box.width(), box.height())
        GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, canvas.quadBuffer())
        val pos = GLES20.glGetAttribLocation(p, "pos")
        GLES20.glEnableVertexAttribArray(pos)
        GLES20.glVertexAttribPointer(pos, 2, GLES20.GL_FLOAT, false, 8, 0)
        GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)
        GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
    }

    private fun footUniforms(p: Int, s: Step) {
        bind(p, 3, canvas.maskTexture(s.mask), "footTex")
        // the stroke as really laid so far (flushed just before): the push's footprint is cut to it
        bind(p, 4, buffer, "coverTex")
        GLES20.glUniform1i(GLES20.glGetUniformLocation(p, "hasCover"), if (SWATCH_ONLY) 0 else 1)
        GLES20.glUniform3f(GLES20.glGetUniformLocation(p, "fu"), s.fu[0], s.fu[1], s.fu[2])
        GLES20.glUniform3f(GLES20.glGetUniformLocation(p, "fv"), s.fv[0], s.fv[1], s.fv[2])
        GLES20.glUniform1f(GLES20.glGetUniformLocation(p, "footSpan"), 2f * s.reach)
        GLES20.glUniform2f(GLES20.glGetUniformLocation(p, "centre"), s.x, s.y)
        GLES20.glUniform1f(GLES20.glGetUniformLocation(p, "radius"), s.rad)
        GLES20.glUniform1f(GLES20.glGetUniformLocation(p, "level"), s.level)
        GLES20.glUniform1f(GLES20.glGetUniformLocation(p, "strength"), s.strength)
        GLES20.glUniform2f(GLES20.glGetUniformLocation(p, "ahead"), s.mx, s.my)
    }

    /** One step of the brush's push (see CardSink.plough). */
    private class Step(val x: Float, val y: Float, val mx: Float, val my: Float, val fu: FloatArray, val fv: FloatArray,
                       val mask: Bitmap, val rad: Float, val reach: Float, val level: Float, val strength: Float)

    override fun plough(x: Float, y: Float, mx: Float, my: Float, fu: FloatArray, fv: FloatArray, mask: Bitmap,
                        rad: Float, reach: Float, level: Float, strength: Float) {
        if (done || strength <= 0f) return
        // (the stroke laid so far first: the push works on what was there before it)
        brush.flush()
        val s = Step(x, y, mx, my, fu, fv, mask, max(1.5f, rad), max(1.5f, reach), level, min(1f, strength))
        try {
            canvas.makeCurrent()
            step(s)
        } catch (t: Throwable) {
            canvas.fail(t); abort()
        }
    }

    private fun step(s: Step) {
        val r = s.reach
        val box = Rect((s.x - r).toInt() - 1, (s.y - r).toInt() - 1, (s.x + r).toInt() + 2, (s.y + r).toInt() + 2)
        if (!box.intersect(0, 0, W, H)) return
        val g = (0.45f * r).toInt() + 3
        val reach = Rect(box.left - g, box.top - g, box.right + g, box.bottom + g)
        reach.intersect(0, 0, W, H)
        // what the paint is under the brush, to read while it is written
        GLES30.glBindFramebuffer(GLES30.GL_READ_FRAMEBUFFER, uFbo)
        GLES30.glBindFramebuffer(GLES30.GL_DRAW_FRAMEBUFFER, prevFbo)
        GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
        GLES30.glBlitFramebuffer(reach.left, reach.top, reach.right, reach.bottom, reach.left, reach.top, reach.right, reach.bottom,
            GLES20.GL_COLOR_BUFFER_BIT, GLES20.GL_NEAREST)
        // where it lands, cleared
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, depFbo)
        GLES20.glViewport(0, 0, W, H)
        GLES20.glEnable(GLES20.GL_SCISSOR_TEST)
        GLES20.glScissor(reach.left, reach.top, reach.width(), reach.height())
        GLES20.glClearColor(0f, 0f, 0f, 0f)
        GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)
        GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
        // scraped and laid at the swatch's own edges, with its colour: a point a pixel, added up
        val sc = canvas.ploughProgram(0)
        GLES20.glUseProgram(sc)
        bind(sc, 0, prev, "prevTex")
        footUniforms(sc, s)
        GLES30.glUniform4i(GLES20.glGetUniformLocation(sc, "box"), box.left, box.top, box.width(), box.height())
        GLES20.glUniform2f(GLES20.glGetUniformLocation(sc, "size"), W.toFloat(), H.toFloat())
        GLES20.glUniform1f(GLES20.glGetUniformLocation(sc, "spill"), SPILL)
        GLES20.glEnable(GLES20.GL_BLEND)
        GLES20.glBlendFunc(GLES20.GL_ONE, GLES20.GL_ONE)
        val count = box.width() * box.height()
        GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, canvas.ploughIndices(count))
        val idx = GLES20.glGetAttribLocation(sc, "idx")
        GLES20.glEnableVertexAttribArray(idx)
        GLES20.glVertexAttribPointer(idx, 1, GLES20.GL_FLOAT, false, 4, 0)
        for (part in 0..1) {
            GLES20.glUniform1i(GLES20.glGetUniformLocation(sc, "part"), part)
            GLES20.glDrawArrays(GLES20.GL_POINTS, 0, count)
        }
        GLES20.glDisableVertexAttribArray(idx)
        GLES20.glDisable(GLES20.GL_BLEND)
        // ... over what was left where it was scraped
        val co = canvas.ploughProgram(1)
        GLES20.glUseProgram(co)
        bind(co, 0, prev, "prevTex")
        bind(co, 1, dep, "depTex")
        footUniforms(co, s)
        GLES30.glUniform4i(GLES20.glGetUniformLocation(co, "box"), box.left, box.top, box.width(), box.height())
        quad(co, uFbo, reach)
        // (the stroke's buffer let go: the brush draws into it next)
        GLES20.glActiveTexture(GLES20.GL_TEXTURE4)
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, 0)
        GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
        grow(reach)
        val err = GLES20.glGetError()
        check(err == GLES20.GL_NO_ERROR) { "GL error 0x" + Integer.toHexString(err) + " pushing the paint" }
    }

    override fun dab(mask: Bitmap, cx: Float, cy: Float, w: Float, h: Float, deg: Float, rgb: Int, alpha: Float) =
        brush.dab(mask, cx, cy, w, h, deg, rgb, alpha)
    override fun speckle(tile: Bitmap) = brush.speckle(tile)
    override fun tri(x0: Float, y0: Float, t0: Float, x1: Float, y1: Float, t1: Float, x2: Float, y2: Float, t2: Float, argb: Int, low: Float) =
        brush.tri(x0, y0, t0, x1, y1, t1, x2, y2, t2, argb, low)
    override fun line(x0: Float, y0: Float, x1: Float, y1: Float, width: Float, argb: Int) = brush.line(x0, y0, x1, y1, width, argb)
    override fun streaks(tile: Bitmap, mean: Int) = brush.streaks(tile, mean)
    override fun lineFine(x0: Float, y0: Float, x1: Float, y1: Float, width: Float, argb: Int, hair: Int) =
        brush.lineFine(x0, y0, x1, y1, width, argb, hair)

    override val ploughs: Boolean get() = !done

    /** The layer made again where anything changed: the stroke over the paint as pushed. */
    override fun flush() {
        if (done) return
        brush.flush()
        val box = pending ?: return
        pending = null
        try {
            canvas.makeCurrent()
            val p = canvas.ploughProgram(3)
            GLES20.glUseProgram(p)
            bind(p, 0, u, "paint")
            bind(p, 1, buffer, "stroke")
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
            quad(p, layerFbo, box)
            comp.strokeDrew(layer, box)
            val a = all
            if (a == null) all = Rect(box) else a.union(box)
            val err = GLES20.glGetError()
            check(err == GLES20.GL_NO_ERROR) { "GL error 0x" + Integer.toHexString(err) + " laying a pushed stroke" }
        } catch (t: Throwable) {
            canvas.fail(t); abort()
        }
    }

    private fun free() {
        GLES20.glDeleteFramebuffers(4, intArrayOf(uFbo, prevFbo, depFbo, bufferFbo), 0)
        GLES20.glDeleteTextures(4, intArrayOf(u, prev, dep, buffer), 0)
    }

    override fun end() {
        if (done) return
        brush.end()
        flush()
        if (done) return
        done = true
        canvas.ploughOver(this)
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
        /** The share of what the brush scrapes that goes out to its sides (the rest ahead) - less than the desktop's 0.4: a bow re-scraped at every step lost 0.4 of it to the sides each time and was gone before the brush lifted */
        const val SPILL = 0.15f

        /** The push by the brush's swatch alone, not cut to the paint its stroke really laid (to compare) */
        @JvmField var SWATCH_ONLY = false

        /**
         * Whether this card adds up points drawn into a half-float buffer (the push lays the
         * paint it scrapes so): two points of 0.25 on one pixel must read 0.5 (0..255: ~128).
         * The value read, or -1 when it could not tell. The context must be current.
         */
        fun blendTest(): Int {
            val ids = IntArray(1)
            GLES20.glGenTextures(1, ids, 0)
            val half = ids[0]
            GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, half)
            GLES30.glTexStorage2D(GLES20.GL_TEXTURE_2D, 1, GLES30.GL_RGBA16F, 1, 1)
            val hf = GlEnv.framebuffer(half)
            if (GLES20.glCheckFramebufferStatus(GLES20.GL_FRAMEBUFFER) != GLES20.GL_FRAMEBUFFER_COMPLETE) return -1
            val byte = GlEnv.texture(1, 1, linear = false)
            val bf = GlEnv.framebuffer(byte)
            val pts = GlEnv.program("""#version 300 es
in float idx;
void main() { gl_Position = vec4(0.0, 0.0, 0.0, 1.0); gl_PointSize = 1.0; }
""", """#version 300 es
precision highp float;
uniform sampler2D src;
uniform int copy;
out vec4 o;
void main() { o = copy == 1 ? texelFetch(src, ivec2(0), 0) : vec4(0.25); }
""")
            GLES20.glGenBuffers(1, ids, 0)
            val vbo = ids[0]
            val fb = java.nio.ByteBuffer.allocateDirect(8).order(java.nio.ByteOrder.nativeOrder()).asFloatBuffer()
            fb.put(0f).put(1f).flip()
            GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, vbo)
            GLES20.glBufferData(GLES20.GL_ARRAY_BUFFER, 8, fb, GLES20.GL_STATIC_DRAW)
            GLES20.glUseProgram(pts)
            val a = GLES20.glGetAttribLocation(pts, "idx")
            GLES20.glEnableVertexAttribArray(a)
            GLES20.glVertexAttribPointer(a, 1, GLES20.GL_FLOAT, false, 4, 0)
            GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, hf)
            GLES20.glViewport(0, 0, 1, 1)
            GLES20.glClearColor(0f, 0f, 0f, 0f)
            GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)
            GLES20.glEnable(GLES20.GL_BLEND)
            GLES20.glBlendFunc(GLES20.GL_ONE, GLES20.GL_ONE)
            GLES20.glUniform1i(GLES20.glGetUniformLocation(pts, "copy"), 0)
            GLES20.glDrawArrays(GLES20.GL_POINTS, 0, 2)
            GLES20.glDisable(GLES20.GL_BLEND)
            GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, bf)
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
            GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, half)
            GLES20.glUniform1i(GLES20.glGetUniformLocation(pts, "src"), 0)
            GLES20.glUniform1i(GLES20.glGetUniformLocation(pts, "copy"), 1)
            GLES20.glDrawArrays(GLES20.GL_POINTS, 0, 1)
            val px = java.nio.ByteBuffer.allocateDirect(4).order(java.nio.ByteOrder.nativeOrder())
            GLES20.glReadPixels(0, 0, 1, 1, GLES20.GL_RGBA, GLES20.GL_UNSIGNED_BYTE, px)
            GLES20.glDisableVertexAttribArray(a)
            GLES20.glDeleteBuffers(1, intArrayOf(vbo), 0)
            GLES20.glDeleteFramebuffers(2, intArrayOf(hf, bf), 0)
            GLES20.glDeleteTextures(2, intArrayOf(half, byte), 0)
            GLES20.glDeleteProgram(pts)
            while (GLES20.glGetError() != GLES20.GL_NO_ERROR) { /* (cleared) */ }
            return px.get(0).toInt() and 255
        }

        // what every push pass shares: the swatch, the lanes, how much is scraped (the desktop's _PLOUGH_NOISE)
        private const val COMMON = """
uniform sampler2D prevTex;
uniform sampler2D footTex;      // the brush's swatch (alpha), its frame: fu, fv picture px -> its uv
uniform vec3 fu;
uniform vec3 fv;
uniform float footSpan;
uniform vec2 centre;
uniform float radius;
uniform float level;
uniform float strength;
uniform vec2 ahead;
uniform ivec4 box;
float hash1(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
float lanes(float t) { float i = floor(t); float u = t - i; u = u * u * (3.0 - 2.0 * u);
                       return mix(hash1(vec2(i, 7.13)), hash1(vec2(i + 1.0, 7.13)), u); }
// some lanes of hairs take more than others
float takes(vec2 y) {
    float across = dot(y - centre, vec2(-ahead.y, ahead.x));
    float l = 0.6 * lanes(across / max(1.5, radius * 0.07)) + 0.4 * lanes(across / max(3.0, radius * 0.23) + 31.0);
    return 0.5 + 0.5 * l;
}
// the stroke laid so far (the brush's own buffer, picture px): where its paint really lies.
// The swatch alone is where the hairs would touch at this pressure - wider than they really
// paint (they lag, run dry, skip): a band of scraped paint, then a ridge, beside the stroke
uniform sampler2D coverTex;
uniform int hasCover;
float coverAt(vec2 y) {
    ivec2 q = ivec2(floor(y));
    ivec2 hi = textureSize(coverTex, 0) - 1;
    // (a px of slack each way: the gaps between hairs are the stroke too)
    float a = texelFetch(coverTex, clamp(q, ivec2(0), hi), 0).a;
    a = max(a, max(texelFetch(coverTex, clamp(q + ivec2(1, 0), ivec2(0), hi), 0).a,
                   texelFetch(coverTex, clamp(q - ivec2(1, 0), ivec2(0), hi), 0).a));
    a = max(a, max(texelFetch(coverTex, clamp(q + ivec2(0, 1), ivec2(0), hi), 0).a,
                   texelFetch(coverTex, clamp(q - ivec2(0, 1), ivec2(0), hi), 0).a));
    return smoothstep(0.02, 0.25, a);
}
float swatchAt(vec2 y) {
    vec3 q = vec3(y, 1.0);
    vec2 uv = vec2(dot(fu, q), dot(fv, q));
    if (uv.x < 0.0 || uv.y < 0.0 || uv.x > 1.0 || uv.y > 1.0) return 0.0;
    return texture(footTex, uv).a;
}
// where the brush is now (its swatch) AND its paint really lies (the coverage): the coverage
// alone reached along the whole stroke (rings at its edge)
float footAt(vec2 y) {
    float sw = swatchAt(y);
    return hasCover == 1 ? min(sw, coverAt(y)) : sw;
}
// the share of the paint at px *q* the brush scrapes off (0 outside its box)
float scrapedShare(ivec2 q, vec4 c) {
    if (q.x < box.x || q.y < box.y || q.x >= box.x + box.z || q.y >= box.y + box.w || c.a <= 0.002) return 0.0;
    vec2 y = vec2(q) + 0.5;
    float r = max(c.a - level, 0.0) * smoothstep(0.12, 0.55, footAt(y)) * takes(y) * strength;
    return min(r / c.a, 1.0);
}
// the last place still under the brush from *y* on, the way *dir* goes: its edge in that lane
// (*front*: the brush's own front, by its swatch - the stroke laid so far is a step behind the
// brush, and taken from it the front was the last step's: a ridge left inside the stroke. The
// sides by the paint really laid.)
vec2 edgeFrom(vec2 y, vec2 dir, bool front) {
    float stepL = max(0.5, footSpan / 40.0);
    vec2 p = y;
    for (int i = 0; i < 40; i++) {
        vec2 q = p + dir * stepL;
        if ((front ? swatchAt(q) : footAt(q)) < (front ? 0.3 : 0.45)) break;     // (the sides at half in: the paint's own edge)
        p = q;
    }
    return p;
}
"""

        const val SCATTER_V = """#version 300 es
precision highp float;
precision highp int;
uniform vec2 size;
uniform float spill;
uniform int part;               // 0: what goes ahead; 1: what spills to the nearer side
in float idx;                   // the point's number (a buffer of them: gl_VertexID alone drew nothing on some cards)
out vec4 carried;
""" + COMMON + """
void main() {
    int id = int(idx + 0.5);
    ivec2 q = box.xy + ivec2(id % box.z, id / box.z);
    vec4 c = texelFetch(prevTex, q, 0);
    float k = scrapedShare(q, c);
    vec2 y = vec2(q) + 0.5;
    vec2 side = vec2(-ahead.y, ahead.x);
    // where each bit lands is loose: a band past the edge, not a line
    float h = hash1(y + centre * 0.37);
    // (wider than the desktop's 0.07 + 0.26 h^2: here what lands is the paint itself, and bands that
    // narrow, laid step after step, read as rings along the stroke)
    float far = 0.05 + 0.5 * h * h;
    float drift = (hash1(y.yx + centre.yx * 0.61 + 3.7) - 0.5) * 0.18;
    vec2 dest;
    float share;
    if (part == 0) {
        dest = edgeFrom(y, ahead, true) + radius * (ahead * far + side * drift);
        share = 1.0 - spill;
    } else {
        float s = dot(y - centre, side) < 0.0 ? -1.0 : 1.0;
        dest = edgeFrom(y, side * s, false) + radius * (side * s * far + ahead * drift);
        share = spill;
    }
    carried = c * k * share;        // (premultiplied: its colour times the amount moved)
    gl_Position = k > 0.0 ? vec4(dest / size * 2.0 - 1.0, 0.0, 1.0) : vec4(4.0, 4.0, 0.0, 1.0);
    gl_PointSize = 5.0;
}
"""
        const val SCATTER_F = """#version 300 es
precision highp float;
in vec4 carried;
out vec4 o;
void main() {
    // laid soft over 5 x 5 px (a tent, 1 2 3 2 1 each way: sums to the amount)
    vec2 k = 3.0 - abs(floor(gl_PointCoord * 5.0) - 2.0);
    o = carried * (k.x * k.y / 81.0);
}
"""
        // what was left where it was scraped, the paint laid there over it
        const val COMPOSE = """#version 300 es
precision highp float;
precision highp int;
uniform sampler2D depTex;
out vec4 o;
""" + COMMON + """
void main() {
    ivec2 q = ivec2(gl_FragCoord.xy);
    vec4 c = texelFetch(prevTex, q, 0);
    vec4 left = c * (1.0 - scrapedShare(q, c));
    vec4 d = texelFetch(depTex, q, 0);
    // stacked, not laid over: the paint's alpha here is its amount (it may pile past 1 while the
    // stroke goes on - clipped to 1 it was lost, the bow ahead of the brush never got anywhere),
    // its colour the top paint's where that covers
    float a = d.a + left.a;
    if (a <= 1e-5) { o = vec4(0.0); return; }
    vec3 ls = left.a > 1e-5 ? left.rgb / left.a : vec3(0.0);
    vec3 ds = d.a > 1e-5 ? d.rgb / d.a : ls;
    vec3 straight = left.a > 1e-5 ? mix(ls, ds, min(d.a, 1.0)) : ds;
    o = vec4(straight * a, a);
}
"""
        const val COPY = """#version 300 es
precision highp float;
uniform sampler2D src;
out vec4 o;
void main() { o = texelFetch(src, ivec2(gl_FragCoord.xy), 0); }
"""
        // the layer: the stroke laid over the paint as pushed (premultiplied, 8 bits)
        const val LAY = """#version 300 es
precision highp float;
uniform sampler2D paint;
uniform sampler2D stroke;
out vec4 o;
void main() {
    ivec2 q = ivec2(gl_FragCoord.xy);
    vec4 u = texelFetch(paint, q, 0);
    // (the paint's amount may stand past 1 while it is pushed: a layer holds coverage, up to 1)
    float a = clamp(u.a, 0.0, 1.0);
    vec3 straight = u.a > 1e-5 ? clamp(u.rgb / u.a, 0.0, 1.0) : vec3(0.0);
    vec4 p = vec4(straight * a, a);
    vec4 s = texelFetch(stroke, q, 0);
    o = s + p * (1.0 - s.a);
}
"""
    }
}
