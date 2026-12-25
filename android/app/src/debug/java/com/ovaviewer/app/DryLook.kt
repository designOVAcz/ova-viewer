package com.ovaviewer.app

import android.app.Instrumentation
import android.graphics.Bitmap
import android.net.Uri
import android.os.SystemClock
import com.ovaviewer.app.paint.BrushMode
import com.ovaviewer.app.paint.BrushSettings
import com.ovaviewer.app.paint.BrushTip
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.PaintLayer
import com.ovaviewer.app.paint.RealPaint
import com.ovaviewer.app.paint.startStroke
import org.json.JSONObject
import java.io.File
import kotlin.math.sin

/**
 * The dry brush and Water looked at: bristle strokes at Dry 0 / 40 / 70 / 100 % (and with
 * the paint running out), dry strokes across them, then Water over a part - saved as
 * files/dry/dry.png (adb pull). Told: how much of each stroke's box is bare, that no two dry
 * strokes of the same settings are alike, and that Water changed pixels only near its way.
 * Run: OvaTestRunner (-e check dry).
 */
class DryLook(private val inst: Instrumentation) {
    private val w = 1600
    private val h = 1000

    private fun stroke(doc: PaintDoc, layer: PaintLayer, s: BrushSettings, colour: Int,
                       x0: Float, y0: Float, x1: Float, y1: Float) {
        doc.snapshot(layer)
        var t = SystemClock.uptimeMillis()
        val st = startStroke(doc, layer, s, colour, x0, y0, 0.8f, unit = 1f, timeMs = t)
        val n = 60
        for (i in 1..n) {
            val u = i / n.toFloat()
            t += 6
            st.at(t, 1f)
            st.moveTo(x0 + (x1 - x0) * u + 12f * sin(u * 7f), y0 + (y1 - y0) * u, 0.8f)
            if (i % 3 == 0) st.flush()
        }
        st.end()
        doc.touched()
    }

    private fun painted(b: Bitmap, x0: Int, x1: Int): Int {
        val px = IntArray((x1 - x0) * h)
        b.getPixels(px, 0, x1 - x0, x0, 0, x1 - x0, h)
        return px.count { (it ushr 24) > 40 }
    }

    fun run(): JSONObject {
        val source = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888).apply { eraseColor(0xFF96A0AF.toInt()) }
        val doc = PaintDoc(Uri.parse("ova-sketch://dry-look"), "dry look", source)
        val layer = doc.activeLayer!!
        val out = JSONObject()
        val cases = listOf(0f to 0, 0.4f to 0, 0.7f to 0, 1f to 0, 0.7f to 0, 0.7f to 24, 1f to 8)
        val col = w / cases.size
        val counts = ArrayList<Int>()
        for ((i, c) in cases.withIndex()) {
            RealPaint.setForBench(0, c.second)
            val s = BrushSettings(tip = BrushTip.BRISTLES, size = 150f, dry = c.first, opacity = 1f)
            val x = col * (i + 0.5f)
            stroke(doc, layer, s, 0xFFD02020.toInt(), x, 0.08f * h, x, 0.92f * h)
            val n = painted(layer.bitmap, col * i, col * (i + 1))
            counts += n
            out.put("dry ${(c.first * 100).toInt()} load ${c.second}", n)
        }
        RealPaint.setForBench(0, 0)
        // the more Dry, the less paint; two strokes of the same Dry not the same
        // (each stroke has its own share of bare places: 70 % and 100 % may come out alike)
        if (!(counts[0] > counts[1] && counts[1] > counts[2] && counts[1] > counts[3]))
            throw AssertionError("Dry does not thin the stroke: $counts")
        if (counts[2] == counts[4]) throw AssertionError("two dry strokes alike: ${counts[2]}")
        val dryS = BrushSettings(tip = BrushTip.BRISTLES, size = 150f, dry = 0.7f, opacity = 1f)
        stroke(doc, layer, dryS, 0xFFF0E8D0.toInt(), 0.05f * w, 0.25f * h, 0.95f * w, 0.25f * h)
        stroke(doc, layer, dryS, 0xFFF0E8D0.toInt(), 0.05f * w, 0.27f * h, 0.95f * w, 0.27f * h)
        // Water across the lower part: only near its way
        val before = layer.bitmap.copy(Bitmap.Config.ARGB_8888, false)
        val water = BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.WATER, size = 140f, strength = 0.8f)
        stroke(doc, layer, water, 0, 0.05f * w, 0.7f * h, 0.95f * w, 0.7f * h)
        val pa = IntArray(w * h); val pb = IntArray(w * h)
        before.getPixels(pa, 0, w, 0, 0, w, h); layer.bitmap.getPixels(pb, 0, w, 0, 0, w, h)
        var changed = 0; var far = 0
        for (i in pa.indices) if (pa[i] != pb[i]) {
            changed++
            if (kotlin.math.abs(i / w - 0.7f * h) > 0.35f * h) far++
        }
        out.put("water changed px", changed).put("water changed far away", far)
        if (changed == 0) throw AssertionError("Water changed nothing")
        if (far > 0) throw AssertionError("Water changed $far px far from its way")
        val dir = File(inst.targetContext.getExternalFilesDir(null), "dry").apply { mkdirs() }
        File(dir, "dry.png").outputStream().use { doc.flatten().compress(Bitmap.CompressFormat.PNG, 100, it) }
        doc.undo()
        if (!layer.bitmap.sameAs(before)) throw AssertionError("Water not undone pixel for pixel")
        return out
    }
}
