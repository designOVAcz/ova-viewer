package com.ovaviewer.app

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.PorterDuff
import android.graphics.PorterDuffColorFilter
import android.graphics.RadialGradient
import android.graphics.RectF
import android.graphics.Shader
import android.os.SystemClock
import android.app.Instrumentation
import com.ovaviewer.app.paint.GlDabs
import org.json.JSONObject
import java.io.File
import kotlin.math.sin

/**
 * 🎮 Dabs on the card against the CPU's: 2000 soft dabs of 200 px (then 60 px) on a
 * 2048 x 1365 layer - the CPU as RoundStroke lays them (a 128 px radial bitmap drawn
 * scaled) and GlDabs (quads through a shader), plus the readback a CPU layer needs at
 * pen-up. The numbers go to logcat (tag OvaBench) and to files/bench_dabs.json.
 *
 * Run: OvaTestRunner (-e check bench).
 */
class GlDabsBench(private val inst: Instrumentation) {
    private val w = 2048
    private val h = 1365

    private fun positions(n: Int, size: Float): Triple<FloatArray, FloatArray, FloatArray> {
        val xs = FloatArray(n); val ys = FloatArray(n); val al = FloatArray(n)
        for (i in 0 until n) {
            val t = i / n.toFloat()
            xs[i] = 200f + t * (w - 400f)
            ys[i] = h / 2f + 200f * sin(t * 12f)
            al[i] = 0.6f + 0.4f * sin(t * 40f)
        }
        return Triple(xs, ys, al)
    }

    private fun cpu(n: Int, size: Float): Long {
        val layer = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        val dab = Bitmap.createBitmap(128, 128, Bitmap.Config.ARGB_8888).also { b ->
            val p = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                shader = RadialGradient(64f, 64f, 64f, intArrayOf(-1, -1, 0x00FFFFFF), floatArrayOf(0f, 0.55f, 1f),
                    Shader.TileMode.CLAMP)
            }
            Canvas(b).drawCircle(64f, 64f, 64f, p)
        }
        val canvas = Canvas(layer)
        val paint = Paint(Paint.FILTER_BITMAP_FLAG or Paint.ANTI_ALIAS_FLAG).apply {
            colorFilter = PorterDuffColorFilter(0xFFD03020.toInt(), PorterDuff.Mode.SRC_IN)
        }
        val (xs, ys, al) = positions(n, size)
        val dst = RectF()
        val t0 = SystemClock.elapsedRealtimeNanos()
        for (i in 0 until n) {
            paint.alpha = (al[i] * 255).toInt()
            dst.set(xs[i] - size / 2, ys[i] - size / 2, xs[i] + size / 2, ys[i] + size / 2)
            canvas.drawBitmap(dab, null, dst, paint)
        }
        return (SystemClock.elapsedRealtimeNanos() - t0) / 1000
    }

    private fun gl(n: Int, size: Float, out: JSONObject, tag: String): GlDabs {
        val g = GlDabs(w, h)
        val (xs, ys, al) = positions(n, size)
        val sizes = FloatArray(n) { size }
        // warm: the first draw compiles / allocates
        g.dabs(xs.copyOf(8), ys.copyOf(8), sizes.copyOf(8), al.copyOf(8), 0xFFD03020.toInt()); g.finish(); g.clear()
        val t0 = SystemClock.elapsedRealtimeNanos()
        var i = 0
        while (i < n) {        // as a stroke comes: a batch of dabs per pen event
            val c = minOf(24, n - i)
            g.dabs(xs.copyOfRange(i, i + c), ys.copyOfRange(i, i + c), sizes.copyOfRange(i, i + c),
                al.copyOfRange(i, i + c), 0xFFD03020.toInt())
            i += c
        }
        val t1 = SystemClock.elapsedRealtimeNanos()
        g.finish()
        val t2 = SystemClock.elapsedRealtimeNanos()
        val bmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        g.readInto(bmp)
        val t3 = SystemClock.elapsedRealtimeNanos()
        out.put("${tag}_gl_submit_us", (t1 - t0) / 1000)
        out.put("${tag}_gl_finish_us", (t2 - t1) / 1000)
        out.put("${tag}_gl_readback_us", (t3 - t2) / 1000)
        // the pixels are there: a dab's centre is the colour, far away nothing
        val cx = xs[n / 2].toInt(); val cy = ys[n / 2].toInt()
        out.put("${tag}_gl_centre_px", Integer.toHexString(bmp.getPixel(cx, cy)))
        out.put("${tag}_gl_corner_px", Integer.toHexString(bmp.getPixel(2, 2)))
        return g
    }

    fun run(): JSONObject {
        val ctx = inst.targetContext
        val out = JSONObject()
        for ((tag, size) in listOf("big" to 200f, "small" to 60f)) {
            val n = 2000
            cpu(200, size)                       // warm
            out.put("${tag}_cpu_us", cpu(n, size))
            val g = gl(n, size, out, tag)
            out.put("renderer", g.renderer)
            g.release()
        }
        out.put("layer", "${w}x${h}"); out.put("dabs", 2000)
        File(ctx.getExternalFilesDir(null), "bench_dabs.json").writeText(out.toString(1))
        check(out.getString("big_gl_centre_px") != "0") { "the GL dabs laid nothing" }
        return out
    }
}
