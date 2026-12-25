package com.ovaviewer.app

import android.app.Instrumentation
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.graphics.RectF
import android.hardware.HardwareBuffer
import android.media.ImageReader
import android.net.Uri
import android.opengl.GLES20
import com.ovaviewer.app.paint.BrushMode
import com.ovaviewer.app.paint.BrushSettings
import com.ovaviewer.app.paint.BrushTip
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.SharpenKind
import com.ovaviewer.app.paint.gl.GlCanvas
import com.ovaviewer.app.paint.startStroke
import org.json.JSONObject
import kotlin.math.abs
import kotlin.math.max

/**
 * 🔍 Sharpen on the phone: a picture of a soft, blurred edge (dark brown into yellow, the ramp
 * ~90 px wide, with a fine grain over it), and a Sharpen stroke of each kind run down across the
 * edge - on the GPU canvas and off it (the CPU's stand-in). Each must leave the edge steeper:
 * the steepest step along the middle row, where the stroke covers, against the picture's own.
 * Undo must give the layer back as it was. Pictures: files/sharpen_<kind>_<card|cpu>.png.
 *
 * Run: OvaTestRunner (-e check sharpen).
 */
class SharpenCheck(private val inst: Instrumentation) {
    private val w = 900
    private val h = 600
    private val sw = 1080
    private val sh = 1600

    private fun frame(reader: ImageReader): Bitmap {
        GLES20.glFinish()
        for (i in 0 until 50) {
            val image = reader.acquireLatestImage()
            if (image != null) {
                val hb = image.hardwareBuffer
                val hard = Bitmap.wrapHardwareBuffer(hb!!, null)!!
                val soft = hard.copy(Bitmap.Config.ARGB_8888, true)
                hb.close(); image.close()
                return soft
            }
            Thread.sleep(10)
        }
        throw IllegalStateException("no frame came out of the surface")
    }

    private fun picture(): Bitmap {
        val px = IntArray(w * h)
        val rnd = java.util.Random(3)
        val dark = intArrayOf(60, 40, 30); val light = intArrayOf(230, 200, 90)
        for (y in 0 until h) for (x in 0 until w) {
            val t = ((x - 405f) / 90f).coerceIn(0f, 1f).let { it * it * (3f - 2f * it) }
            val g = (rnd.nextFloat() - 0.5f) * 6f
            fun ch(i: Int) = (dark[i] + (light[i] - dark[i]) * t + g).toInt().coerceIn(0, 255)
            px[y * w + x] = (0xFF shl 24) or (ch(0) shl 16) or (ch(1) shl 8) or ch(2)
        }
        return Bitmap.createBitmap(px, w, h, Bitmap.Config.ARGB_8888)
    }

    /** The steepest step of green along row [y] over [x0]..[x1] of [px] (opaque there). */
    private fun steepest(px: IntArray, y: Int, x0: Int, x1: Int): Int {
        var best = 0
        for (x in x0 until x1) {
            val a = px[y * w + x]; val b = px[y * w + x + 1]
            if ((a ushr 24) < 250 || (b ushr 24) < 250) continue
            best = max(best, abs(((a shr 8) and 255) - ((b shr 8) and 255)))
        }
        return best
    }

    private fun scene(kind: SharpenKind, radius: Int, onCard: Boolean, out: JSONObject): Boolean {
        val source = picture()
        val doc = PaintDoc(Uri.parse("ova-sketch://sharpen-$kind-$onCard"), "sharpen", source)
        val reader = ImageReader.newInstance(sw, sh, PixelFormat.RGBA_8888, 3,
            HardwareBuffer.USAGE_GPU_SAMPLED_IMAGE or HardwareBuffer.USAGE_GPU_COLOR_OUTPUT)
        val gl = GlCanvas()
        val tag = kind.name.lowercase() + "_" + (if (onCard) "card" else "cpu")
        val r = JSONObject()
        var ok = false
        try {
            gl.attach(reader.surface, sw, sh)
            check(gl.ready) { "the GPU canvas did not start: ${gl.failed}" }
            val k = sw.toFloat() / w
            val fit = RectF(0f, 0f, sw.toFloat(), h * k)
            val l = doc.activeLayer!!
            check(gl.render(doc, fit.left, fit.top, fit.right, fit.bottom, false, true)) { "render failed: ${gl.failed}" }
            frame(reader).recycle()
            doc.card = if (onCard) gl else null
            val before = IntArray(w * h).also { l.bitmap.getPixels(it, 0, w, 0, 0, w, h) }
            doc.snapshot(l)
            val s = BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.SHARPEN, size = 260f, strength = 0.8f,
                sharpenKind = kind, sharpenRadius = radius, sharpenThreshold = 8)
            val n0 = gl.strokes
            val t0 = System.nanoTime()
            val st = startStroke(doc, l, s, 0xFFFFFFFF.toInt(), 450f, 60f, 1f, unit = 1f, timeMs = 0)
            var t = 0L
            for (j in 1..60) {
                t += 5; st.at(t, 1f); st.moveTo(450f + 20f * kotlin.math.sin(j * 0.5f), 60f + j * 8f, 1f)
                if (j % 4 == 0) st.flush()
            }
            st.end(); doc.touched()
            if (onCard) GLES20.glFinish()
            r.put("ms", (System.nanoTime() - t0) / 1_000_000)
            r.put("strokes on the card", gl.strokes - n0)
            val after = IntArray(w * h).also { l.bitmap.getPixels(it, 0, w, 0, 0, w, h) }
            val src = IntArray(w * h).also { source.getPixels(it, 0, w, 0, 0, w, h) }
            val y = h / 2
            val was = steepest(src, y, 380, 520)
            val now = steepest(after, y, 380, 520)
            r.put("steepest step before", was).put("after", now)
            var covered = 0
            for (x in 380 until 520) if ((after[y * w + x] ushr 24) >= 250) covered++
            r.put("px covered on the row", covered)
            check(gl.render(doc, fit.left, fit.top, fit.right, fit.bottom, false, true)) { "render failed: ${gl.failed}" }
            val shown = frame(reader)
            java.io.File(inst.targetContext.filesDir, "sharpen_$tag.png").outputStream().use { shown.compress(Bitmap.CompressFormat.PNG, 100, it) }
            shown.recycle()
            doc.snapshot(l)         // closes the step (as UndoCheck)
            doc.undo(); doc.undo()
            val back = IntArray(w * h).also { l.bitmap.getPixels(it, 0, w, 0, 0, w, h) }
            val undone = back.contentEquals(before)
            r.put("undo gives it back", undone)
            r.put("failed", gl.failed ?: "")
            ok = covered > 40 && now > was * 1.3 && undone && (!onCard || gl.strokes - n0 == 1) && gl.failed == null
            r.put("ok", ok)
        } catch (t: Throwable) {
            r.put("error", t.toString())
        } finally {
            gl.release()
            reader.close()
        }
        out.put(tag, r)
        return ok
    }

    fun run(): JSONObject {
        val out = JSONObject()
        var bad = ""
        for ((kind, radius) in listOf(SharpenKind.SHARPEN to 30, SharpenKind.CRISP to 25, SharpenKind.CLARITY to 8))
            for (card in listOf(true, false))
                if (!scene(kind, radius, card, out)) bad += "[${kind.name.lowercase()} ${if (card) "card" else "cpu"}] "
        return out.put("check", if (bad.isEmpty()) "PASS" else "FAIL: $bad")
    }
}
