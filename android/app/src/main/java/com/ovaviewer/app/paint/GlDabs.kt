package com.ovaviewer.app.paint

import android.graphics.Bitmap
import android.opengl.EGL14
import android.opengl.EGLConfig
import android.opengl.EGLContext
import android.opengl.EGLDisplay
import android.opengl.EGLSurface
import android.opengl.GLES20
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer

/**
 * 🎮 A prototype of brush dabs laid on the graphics card: an offscreen GL ES 2 context of its
 * own (EGL pbuffer, no view), a layer-sized RGBA texture as the target, and soft round dabs
 * drawn as quads with a radial falloff in the fragment shader - premultiplied, SourceOver,
 * as the CPU's RoundStroke lays its SoftDab. [readInto] brings the pixels back into a Bitmap.
 *
 * What it is for: measuring (androidTest/GlDabsBench) whether strokes on the card are worth
 * building on this phone - the per-dab cost, and the cost of the readback the CPU layers
 * would need at every pen-up - before any brush is moved over. Not used by the app yet.
 */
class GlDabs(val width: Int, val height: Int) {
    private var display: EGLDisplay = EGL14.EGL_NO_DISPLAY
    private var context: EGLContext = EGL14.EGL_NO_CONTEXT
    private var surface: EGLSurface = EGL14.EGL_NO_SURFACE
    private var program = 0
    private var fbo = 0
    private var texture = 0
    private var vbo = 0
    private var aPos = 0; private var aUv = 0; private var aAlpha = 0
    private var uSize = 0; private var uColour = 0
    private val floatsPerVertex = 5
    private var buffer: FloatBuffer = ByteBuffer.allocateDirect(4 * floatsPerVertex * 6 * 256)
        .order(ByteOrder.nativeOrder()).asFloatBuffer()

    val renderer: String

    init {
        display = EGL14.eglGetDisplay(EGL14.EGL_DEFAULT_DISPLAY)
        check(display != EGL14.EGL_NO_DISPLAY) { "no EGL display" }
        val version = IntArray(2)
        check(EGL14.eglInitialize(display, version, 0, version, 1)) { "EGL init failed" }
        val attribs = intArrayOf(
            EGL14.EGL_RED_SIZE, 8, EGL14.EGL_GREEN_SIZE, 8, EGL14.EGL_BLUE_SIZE, 8, EGL14.EGL_ALPHA_SIZE, 8,
            EGL14.EGL_RENDERABLE_TYPE, EGL14.EGL_OPENGL_ES2_BIT, EGL14.EGL_SURFACE_TYPE, EGL14.EGL_PBUFFER_BIT,
            EGL14.EGL_NONE)
        val configs = arrayOfNulls<EGLConfig>(1)
        val n = IntArray(1)
        check(EGL14.eglChooseConfig(display, attribs, 0, configs, 0, 1, n, 0) && n[0] > 0) { "no EGL config" }
        val config = configs[0]!!
        context = EGL14.eglCreateContext(display, config, EGL14.EGL_NO_CONTEXT,
            intArrayOf(EGL14.EGL_CONTEXT_CLIENT_VERSION, 2, EGL14.EGL_NONE), 0)
        check(context != EGL14.EGL_NO_CONTEXT) { "no EGL context" }
        surface = EGL14.eglCreatePbufferSurface(display, config,
            intArrayOf(EGL14.EGL_WIDTH, 1, EGL14.EGL_HEIGHT, 1, EGL14.EGL_NONE), 0)
        check(surface != EGL14.EGL_NO_SURFACE) { "no EGL surface" }
        current()
        renderer = (GLES20.glGetString(GLES20.GL_RENDERER) ?: "?") + " / " + (GLES20.glGetString(GLES20.GL_VERSION) ?: "?")
        // the layer: an RGBA8 texture in a framebuffer
        val ids = IntArray(1)
        GLES20.glGenTextures(1, ids, 0); texture = ids[0]
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, texture)
        GLES20.glTexImage2D(GLES20.GL_TEXTURE_2D, 0, GLES20.GL_RGBA, width, height, 0, GLES20.GL_RGBA,
            GLES20.GL_UNSIGNED_BYTE, null)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_LINEAR)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MAG_FILTER, GLES20.GL_LINEAR)
        GLES20.glGenFramebuffers(1, ids, 0); fbo = ids[0]
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, fbo)
        GLES20.glFramebufferTexture2D(GLES20.GL_FRAMEBUFFER, GLES20.GL_COLOR_ATTACHMENT0, GLES20.GL_TEXTURE_2D, texture, 0)
        check(GLES20.glCheckFramebufferStatus(GLES20.GL_FRAMEBUFFER) == GLES20.GL_FRAMEBUFFER_COMPLETE) { "framebuffer incomplete" }
        GLES20.glGenBuffers(1, ids, 0); vbo = ids[0]
        program = link(VERT, FRAG)
        aPos = GLES20.glGetAttribLocation(program, "pos")
        aUv = GLES20.glGetAttribLocation(program, "uv")
        aAlpha = GLES20.glGetAttribLocation(program, "alpha")
        uSize = GLES20.glGetUniformLocation(program, "size")
        uColour = GLES20.glGetUniformLocation(program, "colour")
        clear()
    }

    fun current() {
        check(EGL14.eglMakeCurrent(display, surface, surface, context)) { "eglMakeCurrent failed" }
    }

    fun clear() {
        current()
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, fbo)
        GLES20.glViewport(0, 0, width, height)
        GLES20.glClearColor(0f, 0f, 0f, 0f)
        GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)
    }

    /**
     * Soft round dabs: centres [xs], [ys] (layer px, y down), diameters [sizes], opacities
     * [alphas], one [colour] (0xAARRGGBB; its alpha is the brush opacity). Premultiplied
     * SourceOver onto the layer, one draw call per 256 dabs.
     */
    fun dabs(xs: FloatArray, ys: FloatArray, sizes: FloatArray, alphas: FloatArray, colour: Int) {
        current()
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, fbo)
        GLES20.glViewport(0, 0, width, height)
        GLES20.glUseProgram(program)
        GLES20.glUniform2f(uSize, width.toFloat(), height.toFloat())
        val a = ((colour ushr 24) and 255) / 255f
        GLES20.glUniform4f(uColour, ((colour shr 16) and 255) / 255f * a, ((colour shr 8) and 255) / 255f * a,
            (colour and 255) / 255f * a, a)
        GLES20.glEnable(GLES20.GL_BLEND)
        GLES20.glBlendFunc(GLES20.GL_ONE, GLES20.GL_ONE_MINUS_SRC_ALPHA)
        GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, vbo)
        val stride = floatsPerVertex * 4
        GLES20.glEnableVertexAttribArray(aPos)
        GLES20.glEnableVertexAttribArray(aUv)
        GLES20.glEnableVertexAttribArray(aAlpha)
        var i = 0
        while (i < xs.size) {
            val count = minOf(256, xs.size - i)
            buffer.clear()
            for (k in i until i + count) {
                val r = sizes[k] / 2f
                val x0 = xs[k] - r; val x1 = xs[k] + r; val y0 = ys[k] - r; val y1 = ys[k] + r
                val al = alphas[k]
                // two triangles, uv -1..1 over the dab
                buffer.put(x0).put(y0).put(-1f).put(-1f).put(al)
                buffer.put(x1).put(y0).put(1f).put(-1f).put(al)
                buffer.put(x0).put(y1).put(-1f).put(1f).put(al)
                buffer.put(x1).put(y0).put(1f).put(-1f).put(al)
                buffer.put(x1).put(y1).put(1f).put(1f).put(al)
                buffer.put(x0).put(y1).put(-1f).put(1f).put(al)
            }
            buffer.flip()
            GLES20.glBufferData(GLES20.GL_ARRAY_BUFFER, buffer.limit() * 4, buffer, GLES20.GL_STREAM_DRAW)
            GLES20.glVertexAttribPointer(aPos, 2, GLES20.GL_FLOAT, false, stride, 0)
            GLES20.glVertexAttribPointer(aUv, 2, GLES20.GL_FLOAT, false, stride, 8)
            GLES20.glVertexAttribPointer(aAlpha, 1, GLES20.GL_FLOAT, false, stride, 16)
            GLES20.glDrawArrays(GLES20.GL_TRIANGLES, 0, count * 6)
            i += count
        }
        GLES20.glDisableVertexAttribArray(aPos)
        GLES20.glDisableVertexAttribArray(aUv)
        GLES20.glDisableVertexAttribArray(aAlpha)
    }

    /** Waits for the card to finish what was drawn so far. */
    fun finish() { current(); GLES20.glFinish() }

    /** The layer's pixels into [bitmap] (ARGB_8888, premultiplied, the layer's size), rows top-down. */
    fun readInto(bitmap: Bitmap) {
        require(bitmap.width == width && bitmap.height == height)
        current()
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, fbo)
        val bytes = ByteBuffer.allocateDirect(width * height * 4).order(ByteOrder.nativeOrder())
        GLES20.glReadPixels(0, 0, width, height, GLES20.GL_RGBA, GLES20.GL_UNSIGNED_BYTE, bytes)
        bytes.rewind()
        bitmap.copyPixelsFromBuffer(bytes)      // (y was flipped in the shader: rows come top-down)
    }

    fun release() {
        if (display != EGL14.EGL_NO_DISPLAY) {
            EGL14.eglMakeCurrent(display, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_CONTEXT)
            if (surface != EGL14.EGL_NO_SURFACE) EGL14.eglDestroySurface(display, surface)
            if (context != EGL14.EGL_NO_CONTEXT) EGL14.eglDestroyContext(display, context)
            EGL14.eglTerminate(display)
        }
        display = EGL14.EGL_NO_DISPLAY; context = EGL14.EGL_NO_CONTEXT; surface = EGL14.EGL_NO_SURFACE
    }

    private fun link(vert: String, frag: String): Int {
        fun compile(type: Int, src: String): Int {
            val s = GLES20.glCreateShader(type)
            GLES20.glShaderSource(s, src)
            GLES20.glCompileShader(s)
            val ok = IntArray(1)
            GLES20.glGetShaderiv(s, GLES20.GL_COMPILE_STATUS, ok, 0)
            check(ok[0] != 0) { "shader: " + GLES20.glGetShaderInfoLog(s) }
            return s
        }
        val p = GLES20.glCreateProgram()
        GLES20.glAttachShader(p, compile(GLES20.GL_VERTEX_SHADER, vert))
        GLES20.glAttachShader(p, compile(GLES20.GL_FRAGMENT_SHADER, frag))
        GLES20.glLinkProgram(p)
        val ok = IntArray(1)
        GLES20.glGetProgramiv(p, GLES20.GL_LINK_STATUS, ok, 0)
        check(ok[0] != 0) { "program: " + GLES20.glGetProgramInfoLog(p) }
        return p
    }

    companion object {
        // layer px (y down) -> clip space, y flipped so glReadPixels' rows come out top-down
        private const val VERT = """
attribute vec2 pos;
attribute vec2 uv;
attribute float alpha;
uniform vec2 size;
varying vec2 vUv;
varying float vAlpha;
void main() {
    vUv = uv; vAlpha = alpha;
    vec2 clip = pos / size * 2.0 - 1.0;
    gl_Position = vec4(clip.x, clip.y, 0.0, 1.0);
}
"""
        // the CPU's SoftDab: solid to 55 % of the radius, fading to the edge (premultiplied out)
        private const val FRAG = """
precision mediump float;
uniform vec4 colour;
varying vec2 vUv;
varying float vAlpha;
void main() {
    float d = length(vUv);
    float a = (1.0 - smoothstep(0.55, 1.0, d)) * vAlpha;
    gl_FragColor = colour * a;
}
"""
    }
}
