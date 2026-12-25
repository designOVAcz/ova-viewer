package com.ovaviewer.app

import android.app.Instrumentation
import android.graphics.Bitmap
import android.net.Uri
import android.os.SystemClock
import com.ovaviewer.app.paint.BrushMode
import com.ovaviewer.app.paint.BrushSettings
import com.ovaviewer.app.paint.BrushTip
import com.ovaviewer.app.paint.FanKind
import com.ovaviewer.app.paint.PaintBlend
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.PaintLayer
import com.ovaviewer.app.paint.startStroke
import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.sin

/**
 * ↶ Undo keeps the patch a stroke changed, not the whole layer (PaintDoc.snapshot): the patch
 * is cut where the stroke said it painted. This check paints a stroke with every kind of
 * brush, undoes it, and wants the layer back **pixel for pixel** - a brush laying paint
 * outside what it tells would leave a rim behind for good. Then several strokes in a row
 * undone one by one, each state compared with the one kept before it; a stroke undone the
 * moment it is drawn (a pinch); and a clear and a merge among them.
 *
 * Also told: how big the kept patches were (the whole layer is width x height x 4 bytes).
 * Run: OvaTestRunner (-e check undo).
 */
class UndoCheck(@Suppress("unused") private val inst: Instrumentation) {
    private val w = 1600
    private val h = 1200

    private fun brushes(): List<Pair<String, BrushSettings>> = listOf(
        "bristles" to BrushSettings(tip = BrushTip.BRISTLES),
        "bristles, big" to BrushSettings(tip = BrushTip.BRISTLES, size = 260f),
        "bristles, wet" to BrushSettings(tip = BrushTip.BRISTLES, wet = 0.6f),
        "bristles, dry" to BrushSettings(tip = BrushTip.BRISTLES, dry = 0.7f),
        "round" to BrushSettings(tip = BrushTip.ROUND),
        "round, scattered" to BrushSettings(tip = BrushTip.ROUND, scatter = 1.5f, sizeJitter = 0.5f),
        "round, Multiply" to BrushSettings(tip = BrushTip.ROUND, blend = PaintBlend.MULTIPLY),
        "spray" to BrushSettings(tip = BrushTip.SPRAY),
        "spray, wide" to BrushSettings(tip = BrushTip.SPRAY, spraySpread = 4),
        "watercolor" to BrushSettings(tip = BrushTip.WATER),
        "watercolor, big" to BrushSettings(tip = BrushTip.WATER, size = 200f),
        "erase" to BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.ERASE),
        "erase, bristles" to BrushSettings(tip = BrushTip.BRISTLES, mode = BrushMode.ERASE),
        "knife" to BrushSettings(mode = BrushMode.KNIFE),
        "smudge" to BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.SMUDGE),
        "blend" to BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.BLEND),
        "blend, bristles" to BrushSettings(tip = BrushTip.BRISTLES, mode = BrushMode.BLEND),
        "smear" to BrushSettings(mode = BrushMode.SMEAR),
        "push" to BrushSettings(mode = BrushMode.PUSH),
        "noise" to BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.NOISE),
        "distort" to BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.DISTORT),
        "sharpen" to BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.SHARPEN, strength = 1f, sharpenKind = com.ovaviewer.app.paint.SharpenKind.CRISP, sharpenRadius = 12),
        "fan" to BrushSettings(mode = BrushMode.FAN, fanKind = FanKind.RAYS),
        "water" to BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.WATER, size = 120f),
    )

    /** A stroke as the screen feeds one: a snapshot, the points several an event, a flush each event. */
    private fun stroke(doc: PaintDoc, layer: PaintLayer, s: BrushSettings, colour: Int, y: Float, end: Boolean = true) {
        doc.snapshot(layer)
        var t = SystemClock.uptimeMillis()
        val x0 = 0.22f * w; val x1 = 0.78f * w
        val st = startStroke(doc, layer, s, colour, x0, y, 0.7f, unit = 1f, timeMs = t)
        val n = 60
        for (i in 1..n) {
            val u = i / n.toFloat()
            t += 6
            st.at(t, 1f)
            st.moveTo(x0 + (x1 - x0) * u, y + 60f * sin(u * 9f), 0.4f + 0.6f * u)
            if (i % 3 == 0) st.flush()
        }
        if (end) st.end()
        doc.touched()
    }

    private fun differing(a: Bitmap, b: Bitmap): JSONObject? {
        if (a.sameAs(b)) return null
        val pa = IntArray(w * h); val pb = IntArray(w * h)
        a.getPixels(pa, 0, w, 0, 0, w, h); b.getPixels(pb, 0, w, 0, 0, w, h)
        var n = 0; var x0 = w; var y0 = h; var x1 = -1; var y1 = -1
        for (i in pa.indices) if (pa[i] != pb[i]) {
            n++
            val x = i % w; val y = i / w
            if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y
        }
        return JSONObject().put("pixels", n).put("box", "$x0,$y0 - $x1,$y1")
    }

    private fun copy(l: PaintLayer) = l.bitmap.copy(Bitmap.Config.ARGB_8888, false)

    fun run(): JSONObject {
        val source = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888).apply { eraseColor(0xFFC8C0B0.toInt()) }
        val doc = PaintDoc(Uri.parse("ova-sketch://undo-check"), "undo check", source)
        val layer = doc.activeLayer!!
        // something to smudge, push and erase: paint already there
        val base = BrushSettings(tip = BrushTip.ROUND, size = 180f)
        stroke(doc, layer, base, 0xFFD03020.toInt(), 0.35f * h)
        stroke(doc, layer, base, 0xFF2060C0.toInt(), 0.50f * h)
        stroke(doc, layer, base, 0xFF30A050.toInt(), 0.65f * h)

        val report = JSONObject()
        val failed = JSONArray()
        val one = JSONObject()
        val whole = w.toLong() * h * 4
        var copyMs = 0L; var strokes = 0
        for ((name, s) in brushes()) {
            val before = copy(layer)
            val t0 = SystemClock.elapsedRealtimeNanos()
            doc.snapshot(layer)                    // (what a pen-down costs now)
            copyMs += SystemClock.elapsedRealtimeNanos() - t0
            strokes++
            doc.undo()                              // (nothing changed: nothing to undo - and nothing lost)
            stroke(doc, layer, s, 0xFFE0C040.toInt(), 0.5f * h)
            val changed = !layer.bitmap.sameAs(before)
            doc.snapshot(layer)                     // closes the step: its patch is on the stack now
            val kept = doc.lastUndoBytes()
            doc.undo()                              // (the empty step just opened)
            doc.undo()                              // the stroke
            val left = differing(layer.bitmap, before)
            val r = JSONObject().put("painted", changed).put("kept % of the layer", (kept * 1000 / whole) / 10.0)
            if (left != null) { r.put("LEFT BEHIND", left); failed.put(name) }
            if (!changed) { r.put("NOTE", "the stroke changed nothing") }
            one.put(name, r)
            before.recycle()
        }
        report.put("each brush: stroke, undo", one)
        report.put("pen-down snapshot, mean ms", (copyMs / 1e6 / strokes * 100).toLong() / 100.0)

        // undone the moment it is drawn (a pinch: no end(), no step closed)
        run {
            val before = copy(layer)
            stroke(doc, layer, BrushSettings(tip = BrushTip.BRISTLES, size = 120f), 0xFF101010.toInt(), 0.4f * h, end = false)
            doc.undo()
            differing(layer.bitmap, before)?.let { report.put("a stroke undone at once: LEFT BEHIND", it); failed.put("undone at once") }
            before.recycle()
        }

        // several in a row, a clear and a second layer merged down among them; undone one by one
        run {
            val states = ArrayList<Bitmap>()
            val steps = listOf("bristles", "watercolor", "smudge", "spray", "knife", "erase", "noise", "push")
            val byName = brushes().toMap()
            for ((i, name) in steps.withIndex()) {
                states.add(copy(layer))
                stroke(doc, layer, byName.getValue(name), 0xFF8030A0.toInt(), (0.3f + 0.05f * i) * h)
            }
            states.add(copy(layer))
            doc.snapshot(layer); layer.bitmap.eraseColor(0); doc.touched()      // 🗑 the layer cleared
            doc.undo()
            differing(layer.bitmap, states.last())?.let { report.put("clear, undo: LEFT BEHIND", it); failed.put("clear") }
            val bad = JSONArray()
            for (i in steps.indices.reversed()) {
                doc.undo()
                differing(layer.bitmap, states[i])?.let { bad.put(JSONObject().put("back to before", steps[i]).put("left", it)) }
            }
            if (bad.length() > 0) { report.put("in a row: LEFT BEHIND", bad); failed.put("in a row") }
            report.put("in a row: strokes undone", steps.size)
            states.forEach { it.recycle() }
        }

        // a layer merged down, undone: both as they were
        run {
            val lowerBefore = copy(layer)
            val upper = doc.addLayer()
            stroke(doc, upper, BrushSettings(tip = BrushTip.ROUND, size = 140f), 0xFF00C0C0.toInt(), 0.45f * h)
            val upperBefore = copy(upper)
            doc.mergeDown()
            doc.undo()
            differing(layer.bitmap, lowerBefore)?.let { report.put("merge, undo (lower): LEFT BEHIND", it); failed.put("merge lower") }
            differing(upper.bitmap, upperBefore)?.let { report.put("merge, undo (upper): LEFT BEHIND", it); failed.put("merge upper") }
            // (the strokes on the merged layer are not steps any more: a merge drops them, as before)
            lowerBefore.recycle(); upperBefore.recycle()
        }

        report.put("whole layer, MB", (whole / 104857.6).toLong() / 10.0)
        report.put("failed", failed)
        check(failed.length() == 0) { "undo left pixels behind: $failed - $report" }
        return report
    }
}
