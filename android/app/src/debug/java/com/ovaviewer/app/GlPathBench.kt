package com.ovaviewer.app

import android.app.Instrumentation
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.PixelFormat
import android.graphics.PorterDuff
import android.graphics.PorterDuffColorFilter
import android.graphics.PorterDuffXfermode
import android.graphics.RadialGradient
import android.graphics.Rect
import android.graphics.RectF
import android.graphics.Shader
import android.hardware.HardwareBuffer
import android.media.ImageReader
import android.opengl.EGL14
import android.opengl.EGLConfig
import android.opengl.EGLContext
import android.opengl.EGLDisplay
import android.opengl.EGLSurface
import android.opengl.GLES20
import android.opengl.GLES30
import android.os.SystemClock
import org.json.JSONObject
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.sin

/**
 * 🎮 Before any brush moves to the graphics card: how does a stroke laid there get onto the
 * screen, and what does each way cost on this phone? A stroke as it comes - 150 pen events of
 * 12 soft dabs each on a 2048 x 1365 layer - three ways, per pen event (median and the worst
 * 5 %), for brushes of 30, 60, 200 and 500 px:
 *
 *  - **cpu**: as RoundStroke lays them now (Canvas.drawBitmap into the layer's bitmap).
 *  - **read**: dabs on the card, then the event's own box read back (glReadPixels) and laid
 *    into the layer's bitmap - the screen, undo, impasto and the canvas's tooth stay as they are.
 *  - **show**: dabs on the card, then the stroke's layer handed over as a hardware bitmap
 *    (an ImageReader's buffer: blit, swap, acquire, Bitmap.wrapHardwareBuffer) - nothing read
 *    back while the pen is down; the stroke's box read back once when it lifts.
 *
 * The numbers go to the report and files/bench_glpath.json. Run: OvaTestRunner (-e check glpath).
 */
class GlPathBench(private val inst: Instrumentation) {
    private val w = 2048
    private val h = 1365
    private val events = 150
    private val perEvent = 12

    private var display: EGLDisplay = EGL14.EGL_NO_DISPLAY
    private var context: EGLContext = EGL14.EGL_NO_CONTEXT
    private var pbuffer: EGLSurface = EGL14.EGL_NO_SURFACE
    private var window: EGLSurface = EGL14.EGL_NO_SURFACE
    private var config: EGLConfig? = null
    private var fbo = 0
    private var program = 0
    private var vbo = 0
    private var reader: ImageReader? = null

    private fun egl() {
        display = EGL14.eglGetDisplay(EGL14.EGL_DEFAULT_DISPLAY)
        val v = IntArray(2)
        check(EGL14.eglInitialize(display, v, 0, v, 1)) { "EGL init" }
        val attribs = intArrayOf(
            EGL14.EGL_RED_SIZE, 8, EGL14.EGL_GREEN_SIZE, 8, EGL14.EGL_BLUE_SIZE, 8, EGL14.EGL_ALPHA_SIZE, 8,
            EGL14.EGL_RENDERABLE_TYPE, 0x40 /* EGL_OPENGL_ES3_BIT */,
            EGL14.EGL_SURFACE_TYPE, EGL14.EGL_PBUFFER_BIT or EGL14.EGL_WINDOW_BIT, EGL14.EGL_NONE)
        val configs = arrayOfNulls<EGLConfig>(1)
        val n = IntArray(1)
        check(EGL14.eglChooseConfig(display, attribs, 0, configs, 0, 1, n, 0) && n[0] > 0) { "no EGL config" }
        config = configs[0]
        context = EGL14.eglCreateContext(display, config, EGL14.EGL_NO_CONTEXT,
            intArrayOf(EGL14.EGL_CONTEXT_CLIENT_VERSION, 3, EGL14.EGL_NONE), 0)
        check(context != EGL14.EGL_NO_CONTEXT) { "no ES 3 context" }
        pbuffer = EGL14.eglCreatePbufferSurface(display, config, intArrayOf(EGL14.EGL_WIDTH, 1, EGL14.EGL_HEIGHT, 1, EGL14.EGL_NONE), 0)
        check(EGL14.eglMakeCurrent(display, pbuffer, pbuffer, context)) { "make current" }
        val ids = IntArray(1)
        GLES20.glGenTextures(1, ids, 0)
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, ids[0])
        GLES20.glTexImage2D(GLES20.GL_TEXTURE_2D, 0, GLES20.GL_RGBA, w, h, 0, GLES20.GL_RGBA, GLES20.GL_UNSIGNED_BYTE, null)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_NEAREST)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MAG_FILTER, GLES20.GL_NEAREST)
        GLES20.glGenFramebuffers(1, ids, 0); fbo = ids[0]
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, fbo)
        val tex = IntArray(1); GLES20.glGetIntegerv(GLES20.GL_TEXTURE_BINDING_2D, tex, 0)
        GLES20.glFramebufferTexture2D(GLES20.GL_FRAMEBUFFER, GLES20.GL_COLOR_ATTACHMENT0, GLES20.GL_TEXTURE_2D, tex[0], 0)
        check(GLES20.glCheckFramebufferStatus(GLES20.GL_FRAMEBUFFER) == GLES20.GL_FRAMEBUFFER_COMPLETE) { "framebuffer" }
        GLES20.glGenBuffers(1, ids, 0); vbo = ids[0]
        program = link()
    }

    private fun link(): Int {
        fun sh(type: Int, src: String): Int {
            val s = GLES20.glCreateShader(type); GLES20.glShaderSource(s, src); GLES20.glCompileShader(s)
            val ok = IntArray(1); GLES20.glGetShaderiv(s, GLES20.GL_COMPILE_STATUS, ok, 0)
            check(ok[0] != 0) { GLES20.glGetShaderInfoLog(s) }
            return s
        }
        val p = GLES20.glCreateProgram()
        GLES20.glAttachShader(p, sh(GLES20.GL_VERTEX_SHADER, """
attribute vec2 pos; attribute vec2 uv; attribute float alpha; uniform vec2 size;
varying vec2 vUv; varying float vAlpha;
void main() { vUv = uv; vAlpha = alpha; gl_Position = vec4(pos / size * 2.0 - 1.0, 0.0, 1.0); }"""))
        GLES20.glAttachShader(p, sh(GLES20.GL_FRAGMENT_SHADER, """
precision mediump float; uniform vec4 colour; varying vec2 vUv; varying float vAlpha;
void main() { float a = (1.0 - smoothstep(0.55, 1.0, length(vUv))) * vAlpha; gl_FragColor = colour * a; }"""))
        GLES20.glLinkProgram(p)
        return p
    }

    private val verts = ByteBuffer.allocateDirect(4 * 5 * 6 * 64).order(ByteOrder.nativeOrder()).asFloatBuffer()

    private fun clear() {
        EGL14.eglMakeCurrent(display, pbuffer, pbuffer, context)
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, fbo)
        GLES20.glViewport(0, 0, w, h)
        GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
        GLES20.glClearColor(0f, 0f, 0f, 0f); GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)
    }

    private fun dabs(xs: FloatArray, ys: FloatArray, from: Int, count: Int, size: Float) {
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, fbo)
        GLES20.glViewport(0, 0, w, h)
        GLES20.glUseProgram(program)
        GLES20.glUniform2f(GLES20.glGetUniformLocation(program, "size"), w.toFloat(), h.toFloat())
        GLES20.glUniform4f(GLES20.glGetUniformLocation(program, "colour"), 0.8f, 0.2f, 0.12f, 1f)
        GLES20.glEnable(GLES20.GL_BLEND); GLES20.glBlendFunc(GLES20.GL_ONE, GLES20.GL_ONE_MINUS_SRC_ALPHA)
        verts.clear()
        val r = size / 2f
        for (k in from until from + count) {
            val x0 = xs[k] - r; val x1 = xs[k] + r; val y0 = ys[k] - r; val y1 = ys[k] + r
            verts.put(x0).put(y0).put(-1f).put(-1f).put(0.3f); verts.put(x1).put(y0).put(1f).put(-1f).put(0.3f)
            verts.put(x0).put(y1).put(-1f).put(1f).put(0.3f); verts.put(x1).put(y0).put(1f).put(-1f).put(0.3f)
            verts.put(x1).put(y1).put(1f).put(1f).put(0.3f); verts.put(x0).put(y1).put(-1f).put(1f).put(0.3f)
        }
        verts.flip()
        GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, vbo)
        GLES20.glBufferData(GLES20.GL_ARRAY_BUFFER, verts.limit() * 4, verts, GLES20.GL_STREAM_DRAW)
        val aPos = GLES20.glGetAttribLocation(program, "pos"); val aUv = GLES20.glGetAttribLocation(program, "uv")
        val aAl = GLES20.glGetAttribLocation(program, "alpha")
        GLES20.glEnableVertexAttribArray(aPos); GLES20.glEnableVertexAttribArray(aUv); GLES20.glEnableVertexAttribArray(aAl)
        GLES20.glVertexAttribPointer(aPos, 2, GLES20.GL_FLOAT, false, 20, 0)
        GLES20.glVertexAttribPointer(aUv, 2, GLES20.GL_FLOAT, false, 20, 8)
        GLES20.glVertexAttribPointer(aAl, 1, GLES20.GL_FLOAT, false, 20, 16)
        GLES20.glDrawArrays(GLES20.GL_TRIANGLES, 0, count * 6)
    }

    /** The stroke's way: a wave across the layer; an event's dabs lie a quarter of the brush apart. */
    private fun way(size: Float): Pair<FloatArray, FloatArray> {
        val n = events * perEvent
        val xs = FloatArray(n); val ys = FloatArray(n)
        val step = size * 0.25f
        var x = 150f
        var dir = 1f
        for (i in 0 until n) {
            x += step * dir
            if (x > w - 150f || x < 150f) dir = -dir
            xs[i] = x; ys[i] = h / 2f + 250f * sin(i * 0.013f) + (i / 400) * 30f
        }
        return xs to ys
    }

    private fun box(xs: FloatArray, ys: FloatArray, from: Int, size: Float): Rect {
        var x0 = Float.MAX_VALUE; var y0 = Float.MAX_VALUE; var x1 = -Float.MAX_VALUE; var y1 = -Float.MAX_VALUE
        for (k in from until from + perEvent) {
            if (xs[k] < x0) x0 = xs[k]; if (xs[k] > x1) x1 = xs[k]; if (ys[k] < y0) y0 = ys[k]; if (ys[k] > y1) y1 = ys[k]
        }
        val r = size / 2f + 2f
        return Rect((x0 - r).toInt().coerceAtLeast(0), (y0 - r).toInt().coerceAtLeast(0),
            (x1 + r).toInt().coerceAtMost(w), (y1 + r).toInt().coerceAtMost(h))
    }

    private fun stats(us: LongArray): JSONObject {
        val s = us.sorted()
        return JSONObject().put("median ms", s[s.size / 2] / 10 / 100.0).put("worst 5 % ms", s[(s.size * 0.95).toInt()] / 10 / 100.0)
            .put("stroke ms", s.sum() / 1000)
    }

    private fun cpu(size: Float): JSONObject {
        val layer = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        val dab = Bitmap.createBitmap(128, 128, Bitmap.Config.ARGB_8888).also { b ->
            val p = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                shader = RadialGradient(64f, 64f, 64f, intArrayOf(-1, -1, 0x00FFFFFF), floatArrayOf(0f, 0.55f, 1f), Shader.TileMode.CLAMP)
            }
            Canvas(b).drawCircle(64f, 64f, 64f, p)
        }
        val canvas = Canvas(layer)
        val paint = Paint(Paint.FILTER_BITMAP_FLAG or Paint.ANTI_ALIAS_FLAG).apply {
            colorFilter = PorterDuffColorFilter(0xFFD03020.toInt(), PorterDuff.Mode.SRC_IN); alpha = 77
        }
        val (xs, ys) = way(size)
        val dst = RectF()
        val us = LongArray(events)
        for (e in 0 until events) {
            val t = SystemClock.elapsedRealtimeNanos()
            for (k in e * perEvent until (e + 1) * perEvent) {
                dst.set(xs[k] - size / 2, ys[k] - size / 2, xs[k] + size / 2, ys[k] + size / 2)
                canvas.drawBitmap(dab, null, dst, paint)
            }
            us[e] = (SystemClock.elapsedRealtimeNanos() - t) / 1000
        }
        layer.recycle()
        return stats(us)
    }

    /** Dabs on the card, the event's box read back and laid into the layer's bitmap. */
    private fun read(size: Float): JSONObject {
        clear()
        val layer = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(layer)
        val src = Paint().apply { xfermode = PorterDuffXfermode(PorterDuff.Mode.SRC) }
        val (xs, ys) = way(size)
        val us = LongArray(events)
        val bytes = ByteBuffer.allocateDirect(w * h * 4).order(ByteOrder.nativeOrder())
        var px = 0L
        for (e in 0 until events) {
            val t = SystemClock.elapsedRealtimeNanos()
            dabs(xs, ys, e * perEvent, perEvent, size)
            val b = box(xs, ys, e * perEvent, size)
            if (!b.isEmpty) {
                bytes.clear()
                GLES20.glReadPixels(b.left, b.top, b.width(), b.height(), GLES20.GL_RGBA, GLES20.GL_UNSIGNED_BYTE, bytes)
                bytes.limit(b.width() * b.height() * 4)
                val piece = Bitmap.createBitmap(b.width(), b.height(), Bitmap.Config.ARGB_8888)
                piece.copyPixelsFromBuffer(bytes)
                canvas.drawBitmap(piece, b.left.toFloat(), b.top.toFloat(), src)
                piece.recycle()
                px += b.width().toLong() * b.height()
            }
            us[e] = (SystemClock.elapsedRealtimeNanos() - t) / 1000
        }
        val (cx, cy) = xs[events * perEvent / 2].toInt() to ys[events * perEvent / 2].toInt()
        val out = stats(us).put("box read, mean px", px / events).put("centre px", Integer.toHexString(layer.getPixel(cx, cy)))
        check(layer.getPixel(cx, cy) ushr 24 > 40) { "read: nothing arrived in the layer at the stroke's middle" }
        layer.recycle()
        return out
    }

    /** Dabs on the card, the stroke's layer shown as a hardware bitmap; one read back at the end. */
    private fun show(size: Float): JSONObject {
        clear()
        val r = reader ?: ImageReader.newInstance(w, h, PixelFormat.RGBA_8888, 3,
            HardwareBuffer.USAGE_GPU_SAMPLED_IMAGE or HardwareBuffer.USAGE_GPU_COLOR_OUTPUT).also { reader = it }
        if (window == EGL14.EGL_NO_SURFACE) {
            window = EGL14.eglCreateWindowSurface(display, config, r.surface, intArrayOf(EGL14.EGL_NONE), 0)
            check(window != EGL14.EGL_NO_SURFACE) { "no window surface on the ImageReader: 0x" + Integer.toHexString(EGL14.eglGetError()) }
        }
        check(EGL14.eglMakeCurrent(display, window, window, context)) { "make current (window)" }
        EGL14.eglSwapInterval(display, 0)
        val (xs, ys) = way(size)
        val us = LongArray(events)
        var held: android.media.Image? = null
        var shown: Bitmap? = null
        var missed = 0
        var sample = 0
        for (e in 0 until events) {
            val t = SystemClock.elapsedRealtimeNanos()
            dabs(xs, ys, e * perEvent, perEvent, size)
            // the stroke's layer to the buffer the screen will draw (rows top-down there)
            GLES30.glBindFramebuffer(GLES30.GL_READ_FRAMEBUFFER, fbo)
            GLES30.glBindFramebuffer(GLES30.GL_DRAW_FRAMEBUFFER, 0)
            GLES20.glDisable(GLES20.GL_BLEND)
            GLES30.glBlitFramebuffer(0, 0, w, h, 0, h, w, 0, GLES20.GL_COLOR_BUFFER_BIT, GLES20.GL_NEAREST)
            EGL14.eglSwapBuffers(display, window)
            val image = r.acquireLatestImage()
            if (image != null) {
                val hb = image.hardwareBuffer
                val bmp = if (hb != null) Bitmap.wrapHardwareBuffer(hb, null) else null
                hb?.close()
                held?.close()
                held = image; shown = bmp
            } else missed++
            us[e] = (SystemClock.elapsedRealtimeNanos() - t) / 1000
            if (e == events / 2 && shown != null) {
                // (what the screen would draw: read here, outside the timing, to see it is the stroke)
                val soft = shown!!.copy(Bitmap.Config.ARGB_8888, false)
                val k = (e + 1) * perEvent - 1
                sample = soft.getPixel(xs[k].toInt(), ys[k].toInt())
                soft.recycle()
            }
        }
        // pen-up: the stroke's whole box, once
        val t = SystemClock.elapsedRealtimeNanos()
        var x0 = w; var y0 = h; var x1 = 0; var y1 = 0
        for (e in 0 until events) {
            val b = box(xs, ys, e * perEvent, size)
            if (b.left < x0) x0 = b.left; if (b.top < y0) y0 = b.top; if (b.right > x1) x1 = b.right; if (b.bottom > y1) y1 = b.bottom
        }
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, fbo)
        val bytes = ByteBuffer.allocateDirect((x1 - x0) * (y1 - y0) * 4).order(ByteOrder.nativeOrder())
        GLES20.glReadPixels(x0, y0, x1 - x0, y1 - y0, GLES20.GL_RGBA, GLES20.GL_UNSIGNED_BYTE, bytes)
        val piece = Bitmap.createBitmap(x1 - x0, y1 - y0, Bitmap.Config.ARGB_8888)
        piece.copyPixelsFromBuffer(bytes)
        val up = (SystemClock.elapsedRealtimeNanos() - t) / 1000
        piece.recycle()
        held?.close()
        EGL14.eglMakeCurrent(display, pbuffer, pbuffer, context)
        val out = stats(us).put("pen-up read back ms", up / 10 / 100.0).put("frames without a buffer", missed)
            .put("shown px at the pen", Integer.toHexString(sample))
        check(sample ushr 24 > 40) { "show: the hardware bitmap did not hold the stroke where the pen was (0x${Integer.toHexString(sample)})" }
        return out
    }

    fun run(): JSONObject {
        val out = JSONObject()
        egl()
        out.put("renderer", (GLES20.glGetString(GLES20.GL_RENDERER) ?: "?") + " / " + (GLES20.glGetString(GLES20.GL_VERSION) ?: "?"))
        // warm: shaders, buffers
        clear(); way(60f).let { (xs, ys) -> dabs(xs, ys, 0, perEvent, 60f) }; GLES20.glFinish()
        for (size in listOf(30f, 60f, 200f, 500f)) {
            val one = JSONObject()
            cpu(size)
            one.put("cpu", cpu(size))
            read(size)
            one.put("read", read(size))
            show(size)
            one.put("show", show(size))
            out.put("${size.toInt()} px", one)
        }
        out.put("layer", "${w}x${h}"); out.put("events", events); out.put("dabs an event", perEvent)
        reader?.close()
        EGL14.eglMakeCurrent(display, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_CONTEXT)
        if (window != EGL14.EGL_NO_SURFACE) EGL14.eglDestroySurface(display, window)
        EGL14.eglDestroySurface(display, pbuffer); EGL14.eglDestroyContext(display, context)
        File(inst.targetContext.getExternalFilesDir(null), "bench_glpath.json").writeText(out.toString(1))
        return out
    }
}
