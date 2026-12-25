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
import com.ovaviewer.app.paint.JitterEach
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.gl.GlCanvas
import com.ovaviewer.app.paint.startStroke
import org.json.JSONObject
import kotlin.math.abs

/**
 * 🎲 Colour jitter reaches the paint, tip by tip: a stroke of each tip with Hue ± and Value ±
 * jitter, Each stroke / Each dab / Each speck, on the GPU canvas and off it. Counted: the
 * colours the stroke came out in (quantised; 1 % of its pixels at least). Each dab and Each
 * speck must give several; Each stroke one (the stroke's own). Pictures: files/jitter_<tip>.png.
 *
 * Run: OvaTestRunner (-e check jitter).
 */
class JitterCheck(private val inst: Instrumentation) {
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

    private fun colours(px: IntArray, y0: Int, y1: Int): Int {
        val seen = HashMap<Int, Int>()
        var n = 0
        for (y in y0 until y1) for (x in 60 until w - 60) {
            val c = px[y * w + x]
            if ((c ushr 24) < 200) continue
            n++
            val q = (((c shr 16) and 255) / 24) * 10000 + (((c shr 8) and 255) / 24) * 100 + (c and 255) / 24
            seen[q] = (seen[q] ?: 0) + 1
        }
        return seen.values.count { it > n / 100 }
    }

    private fun tip(name: String, tip: BrushTip, onCard: Boolean, out: JSONObject, impasto: Boolean = false): String {
        val doc = PaintDoc(Uri.parse("ova-sketch://jitter-$name-$onCard"), "jitter",
            Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888).also { it.eraseColor(0xFFF4F4F4.toInt()) })
        val reader = ImageReader.newInstance(sw, sh, PixelFormat.RGBA_8888, 3,
            HardwareBuffer.USAGE_GPU_SAMPLED_IMAGE or HardwareBuffer.USAGE_GPU_COLOR_OUTPUT)
        val gl = GlCanvas()
        val r = JSONObject()
        var bad = ""
        try {
            gl.attach(reader.surface, sw, sh)
            check(gl.ready) { "the GPU canvas did not start: ${gl.failed}" }
            val k = sw.toFloat() / w
            val fit = RectF(0f, 0f, sw.toFloat(), h * k)
            check(gl.render(doc, fit.left, fit.top, fit.right, fit.bottom, false, true)) { "render failed: ${gl.failed}" }
            frame(reader).recycle()
            doc.card = if (onCard) gl else null
            val l = doc.activeLayer!!
            if (impasto) { l.impasto = true; l.setLook(com.ovaviewer.app.paint.ImpastoLook.THICK_OIL) }
            JitterEach.entries.forEachIndexed { i, each ->
                val s = BrushSettings(tip = tip, mode = BrushMode.PAINT, size = 70f, opacity = 1f,
                    hueJitter = 0.6f, valJitter = 0.3f, jitterEach = each)
                val y = 90f + i * 170f
                doc.snapshot(l)
                val st = startStroke(doc, l, s, 0xFFC03030.toInt(), 60f, y, 0.9f, unit = 1f, timeMs = 0)
                var t = 0L
                for (j in 1..60) { t += 5; st.at(t, 1f); st.moveTo(60f + (w - 120f) * j / 60f, y, 0.9f); if (j % 4 == 0) st.flush() }
                st.end(); doc.touched()
            }
            val px = IntArray(w * h).also { l.bitmap.getPixels(it, 0, w, 0, 0, w, h) }
            JitterEach.entries.forEachIndexed { i, each ->
                val y = 90 + i * 170
                val n = colours(px, y - 20, y + 20)
                r.put(each.name.lowercase(), n)
                if (each != JitterEach.STROKE && n < 4) bad += "[$name ${if (onCard) "card" else "cpu"} ${each.name.lowercase()}: $n colour(s)] "
            }
            check(gl.render(doc, fit.left, fit.top, fit.right, fit.bottom, false, true)) { "render failed: ${gl.failed}" }
            val shown = frame(reader)
            java.io.File(inst.targetContext.filesDir, "jitter_${name}_${if (onCard) "card" else "cpu"}.png").outputStream().use {
                shown.compress(Bitmap.CompressFormat.PNG, 100, it)
            }
            shown.recycle()
            r.put("failed", gl.failed ?: "")
        } catch (t: Throwable) {
            r.put("error", t.toString()); bad += "[$name: ${t.message}] "
        } finally {
            gl.release()
            reader.close()
        }
        out.put(name + "_" + (if (onCard) "card" else "cpu") + (if (impasto) "_impasto" else ""), r)
        return bad
    }

    fun run(): JSONObject {
        val out = JSONObject()
        var bad = ""
        for ((name, t) in listOf("round" to BrushTip.ROUND, "bristles" to BrushTip.BRISTLES, "oil" to BrushTip.OIL, "flat" to BrushTip.FLAT))
            for (card in listOf(true, false)) bad += tip(name, t, card, out)
        for ((name, t) in listOf("round" to BrushTip.ROUND, "bristles" to BrushTip.BRISTLES, "oil" to BrushTip.OIL, "flat" to BrushTip.FLAT))
            bad += tip(name, t, true, out, impasto = true)
        // Real paint on (paint load, drying, canvas texture: the phone's usual)
        com.ovaviewer.app.paint.RealPaint.setCanvasForBench(inst.targetContext, "canvas", true, 55)
        bad += tip("round_real", BrushTip.ROUND, true, out)
        bad += tip("round_real", BrushTip.ROUND, true, out, impasto = true)
        return out.put("check", if (bad.isEmpty()) "PASS" else "FAIL: $bad")
    }
}
