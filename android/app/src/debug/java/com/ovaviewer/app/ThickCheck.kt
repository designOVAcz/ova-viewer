package com.ovaviewer.app

import android.app.Instrumentation
import android.graphics.Bitmap
import android.net.Uri
import com.ovaviewer.app.paint.BrushSettings
import com.ovaviewer.app.paint.BrushTip
import com.ovaviewer.app.paint.Impasto
import com.ovaviewer.app.paint.ImpastoLook
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.PenSeen
import com.ovaviewer.app.paint.ThickMap
import com.ovaviewer.app.paint.startStroke
import org.json.JSONObject
import kotlin.math.abs

/**
 * ⛰ Thick paint on the phone (the desktop's Body, Heap, Furrows and the build-up within a
 * stroke): strokes on an impasto layer, laid by the CPU's brushes, and what they leave in the
 * layer's thickness map - Body 100 % as the paint was before there was a map, 300 % thicker,
 * 0 none; back and forth over a place thicker than one pass; a heap where the brush lifts;
 * furrows across the stroke and not along it; undo puts the map back; the light shows it.
 * Also the pen's "full pressure at" and that a tap with the hair brush still leaves paint
 * (its first stamp is held until the stroke has a direction).
 *
 * Run: OvaTestRunner (-e check thick). Pictures: files/thick_*.png.
 */
class ThickCheck(private val inst: Instrumentation) {
    private val w = 900
    private val h = 700

    fun run(): JSONObject {
        val out = JSONObject()
        var bad = ""
        val source = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888).also { it.eraseColor(0xFF8A7A5C.toInt()) }
        val doc = PaintDoc(Uri.parse("ova-sketch://thick-check"), "thick check", source)
        val l = doc.activeLayer!!
        l.impasto = true
        l.setLook(ImpastoLook.THICK_OIL)

        fun lay(s: BrushSettings, pts: List<Pair<Float, Float>>, pressure: Float = 1f, colour: Int = 0xFFB04A28.toInt()) {
            doc.snapshot(l)
            val (x0, y0) = pts[0]
            val st = startStroke(doc, l, s, colour, x0, y0, pressure, unit = 1f, timeMs = 0)
            var t = 0L
            for (i in 1 until pts.size) {
                val (ax, ay) = pts[i - 1]; val (bx, by) = pts[i]
                for (j in 1..30) {
                    val u = j / 30f
                    t += 5; st.at(t, 1f); st.moveTo(ax + (bx - ax) * u, ay + (by - ay) * u, pressure)
                    if (j % 4 == 0) st.flush()
                }
            }
            st.end(); doc.touched()
        }
        fun at(x: Int, y: Int) = l.thick?.let { it.v[y * w + x].toInt() and 255 } ?: -1
        fun clear() {
            doc.snapshot(l); l.bitmap.eraseColor(0)
            l.thick?.let { it.v.fill(ThickMap.ONE.toByte()); it.changed(null) }
            doc.touched()
        }
        fun paintedPx(): Int {
            val px = IntArray(w * h); l.bitmap.getPixels(px, 0, w, 0, 0, w, h)
            return px.count { it ushr 24 > 40 }
        }
        val round = BrushSettings(tip = BrushTip.ROUND, size = 80f, opacity = 1f, smoothing = 0f, heap = 0f, comb = 0f)
        val line = listOf(100f to 200f, 800f to 200f)

        // Body: 100 % is the paint as it was, 300 % thicker, 0 none
        lay(round.copy(body = 1f), line)
        val b100 = at(450, 200)
        clear(); lay(round.copy(body = 3f), line)
        val b300 = at(450, 200)
        val litThick = Impasto.lit(l)
        clear(); lay(round.copy(body = 0f), line)
        val b0 = at(450, 200)
        out.put("Body 100 / 300 / 0 % in the map", "$b100 / $b300 / $b0")
        if (abs(b100 - ThickMap.ONE) > 2) bad += "[Body 100 % is not the paint as it was: $b100] "
        if (b300 < 195) bad += "[Body 300 % is not thicker: $b300] "
        if (b0 > 2) bad += "[Body 0 leaves thickness: $b0] "
        val outside = at(450, 500)
        if (outside != ThickMap.ONE) bad += "[the map changed away from the stroke: $outside] "

        // the light shows it: the same paint lit at Body 300 against Body 100
        clear(); lay(round.copy(body = 1f), line)
        val litPlain = Impasto.lit(l)
        var sum = 0L; var n = 0
        val pa = IntArray(w * 120); val pb = IntArray(w * 120)
        litThick.getPixels(pa, 0, w, 0, 140, w, 120); litPlain.getPixels(pb, 0, w, 0, 140, w, 120)
        for (i in pa.indices) if (pa[i] ushr 24 > 0) { sum += abs(((pa[i] shr 8) and 255) - ((pb[i] shr 8) and 255)); n++ }
        val lightDiff = if (n > 0) sum * 100 / n / 100.0 else 0.0
        out.put("the light, Body 300 against 100 (levels, mean)", lightDiff)
        if (lightDiff < 0.5) bad += "[the light does not show the thickness] "
        runCatching {
            java.io.File(inst.targetContext.filesDir, "thick_body300.png").outputStream().use { litThick.compress(Bitmap.CompressFormat.PNG, 100, it) }
            java.io.File(inst.targetContext.filesDir, "thick_body100.png").outputStream().use { litPlain.compress(Bitmap.CompressFormat.PNG, 100, it) }
        }

        // the build-up: back and forth three times, without lifting
        clear(); lay(round.copy(body = 1f), listOf(100f to 200f, 800f to 200f, 100f to 200f, 800f to 200f))
        val three = at(450, 200)
        out.put("passed three times", three)
        if (three < 180) bad += "[no build-up where the brush passes again: $three] "

        // the heap where it lifts
        clear(); lay(round.copy(body = 1f, heap = 3f), line)
        val heaped = at(795, 200); val along = at(450, 200)
        out.put("Heap 300 %: at the lift / along the stroke", "$heaped / $along")
        if (heaped < along + 30) bad += "[no heap where the brush lifted: $heaped against $along] "

        // furrows: grooves across the stroke, the same all the way along it
        clear(); lay(round.copy(body = 1f, comb = 1f), line)
        var lo = 255; var hi = 0
        for (y in 175..225) { val v = at(450, y); if (v < lo) lo = v; if (v > hi) hi = v }
        var alongLo = 255; var alongHi = 0
        for (x in 300..600) { val v = at(x, 200); if (v < alongLo) alongLo = v; if (v > alongHi) alongHi = v }
        out.put("Furrows 100 %: across the stroke", "$lo..$hi").put("... along it", "$alongLo..$alongHi")
        if (hi - lo < 25) bad += "[no furrows across the stroke: $lo..$hi] "
        if (alongHi - alongLo > 6) bad += "[the furrows do not run along the stroke: $alongLo..$alongHi] "
        runCatching {
            val lit = Impasto.lit(l)
            java.io.File(inst.targetContext.filesDir, "thick_furrows.png").outputStream().use { lit.compress(Bitmap.CompressFormat.PNG, 100, it) }
        }

        // undo puts the map back
        val before = l.thick!!.v.copyOf()
        lay(round.copy(body = 3f, heap = 3f, comb = 1f), listOf(200f to 400f, 700f to 600f))
        val changed = !before.contentEquals(l.thick!!.v)
        doc.undo()
        val back = before.contentEquals(l.thick!!.v)
        out.put("a stroke changes the map", changed).put("undo puts it back", back)
        if (!changed) bad += "[a stroke did not change the map] "
        if (!back) bad += "[undo did not put the map back] "
        // ... also when the next stroke has closed the step
        lay(round.copy(body = 3f), listOf(200f to 400f, 700f to 600f))
        val mid = l.thick!!.v.copyOf()
        lay(round.copy(body = 0.5f), listOf(200f to 600f, 700f to 400f))
        doc.undo()
        val back1 = mid.contentEquals(l.thick!!.v)
        doc.undo()
        val back2 = before.contentEquals(l.thick!!.v)
        out.put("two strokes undone one by one", back1 && back2)
        if (!(back1 && back2)) bad += "[two strokes undone: the map is not as it was ($back1, $back2)] "

        // ✍ full pressure at: 0.6 of the pen with its top at 0.6 paints as a full press
        clear(); lay(round.copy(body = 1f), line, pressure = 1f)
        val full = paintedPx()
        clear(); lay(round.copy(body = 1f), line, pressure = 0.6f)
        val soft = paintedPx()
        clear(); lay(round.copy(body = 1f, penTop = 0.6f), line, pressure = 0.6f)
        val fitted = paintedPx()
        out.put("px painted: full press / 0.6 / 0.6 with the top at 0.6", "$full / $soft / $fitted")
        if (soft >= full * 0.95) bad += "[pressure does not change the stroke] "
        if (abs(fitted - full) > full * 0.02) bad += "[the pen's top at 0.6 does not make 0.6 a full press] "
        PenSeen.clear()
        for (i in 0 until 400) PenSeen.note(0.2f + 0.4f * (i % 100) / 100f)
        out.put("fit for a hand pressing 0.2..0.6", PenSeen.fit().toDouble())
        if (abs(PenSeen.fit() - 0.65f) > 0.051f) bad += "[the fit for 0.6 is ${PenSeen.fit()}] "
        PenSeen.clear()

        // the hair brush: a tap still leaves paint; a stroke from right to left is laid whole
        clear()
        val hairs = BrushSettings(tip = BrushTip.BRISTLES, size = 90f, smoothing = 0f)
        doc.snapshot(l)
        startStroke(doc, l, hairs, 0xFF204080.toInt(), 450f, 350f, 1f, unit = 1f, timeMs = 0).end()
        doc.touched()
        val tap = paintedPx()
        clear(); lay(hairs, listOf(800f to 350f, 100f to 350f))
        val leftward = paintedPx()
        out.put("hair brush px: a tap / a stroke leftward", "$tap / $leftward")
        if (leftward < 20000) bad += "[the hair brush's stroke is not laid: $leftward px] "
        runCatching {
            val lit = Impasto.lit(l)
            java.io.File(inst.targetContext.filesDir, "thick_hairs.png").outputStream().use { lit.compress(Bitmap.CompressFormat.PNG, 100, it) }
        }
        return out.put("check", if (bad.isEmpty()) "PASS" else "FAIL: $bad")
    }
}
