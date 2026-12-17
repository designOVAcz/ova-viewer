package com.ovaviewer.app

import android.app.Instrumentation
import android.graphics.Bitmap
import android.net.Uri
import android.os.SystemClock
import com.ovaviewer.app.paint.BrushMode
import com.ovaviewer.app.paint.BrushSettings
import com.ovaviewer.app.paint.BrushTip
import com.ovaviewer.app.paint.PaintBlend
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.startStroke
import org.json.JSONObject
import java.io.File
import kotlin.math.sin

/**
 * What each brush costs on this phone as it is now (laid by the CPU): a stroke of 80 touch
 * events - three points and a flush each, as the screen feeds them - on a 2048 x 1365 layer
 * with paint already on it; per event the median and the worst 5 % (ms), at 60 and at 200 px,
 * and with an impasto layer for the plain bristles. A frame at 60 Hz is 16.7 ms, at 120 Hz 8.3:
 * what stays well under that needs no graphics card (GlPathBench: showing a stroke laid there
 * costs 4-7 ms an event by itself); what does not is where it would pay.
 *
 * Run: OvaTestRunner (-e check brushcost). The numbers: the report, files/bench_brushcost.json.
 */
class BrushCostBench(private val inst: Instrumentation) {
    private val w = 2048
    private val h = 1365

    private fun brushes(size: Float): List<Pair<String, BrushSettings>> = listOf(
        "round" to BrushSettings(tip = BrushTip.ROUND, size = size),
        "bristles" to BrushSettings(tip = BrushTip.BRISTLES, size = size),
        "bristles, wet" to BrushSettings(tip = BrushTip.BRISTLES, size = size, wet = 0.6f),
        "spray" to BrushSettings(tip = BrushTip.SPRAY, size = size),
        "watercolor" to BrushSettings(tip = BrushTip.WATER, size = size),
        "round, Multiply" to BrushSettings(tip = BrushTip.ROUND, size = size, blend = PaintBlend.MULTIPLY),
        "erase" to BrushSettings(tip = BrushTip.ROUND, size = size, mode = BrushMode.ERASE),
        "knife" to BrushSettings(size = size, mode = BrushMode.KNIFE),
        "smudge" to BrushSettings(tip = BrushTip.ROUND, size = size, mode = BrushMode.SMUDGE),
        "blend" to BrushSettings(tip = BrushTip.ROUND, size = size, mode = BrushMode.BLEND),
        "blend, bristles" to BrushSettings(tip = BrushTip.BRISTLES, size = size, mode = BrushMode.BLEND),
        "smear" to BrushSettings(size = size, mode = BrushMode.SMEAR),
        "push" to BrushSettings(size = size, mode = BrushMode.PUSH),
        "noise" to BrushSettings(tip = BrushTip.ROUND, size = size, mode = BrushMode.NOISE),
        "distort" to BrushSettings(tip = BrushTip.ROUND, size = size, mode = BrushMode.DISTORT),
        "fan" to BrushSettings(size = size, mode = BrushMode.FAN),
    )

    private fun stroke(doc: PaintDoc, s: BrushSettings, y: Float, timed: Boolean, press: Float = -1f): JSONObject? {
        val layer = doc.activeLayer!!
        doc.snapshot(layer)
        var t = SystemClock.uptimeMillis()
        val x0 = 0.12f * w; val x1 = 0.88f * w
        val events = 80
        val us = LongArray(events)
        val t0 = SystemClock.elapsedRealtimeNanos()
        val st = startStroke(doc, layer, s, 0xFFE0C040.toInt(), x0, y, 0.7f, unit = 1f, timeMs = t)
        val down = (SystemClock.elapsedRealtimeNanos() - t0) / 1000
        for (e in 0 until events) {
            val a = SystemClock.elapsedRealtimeNanos()
            for (k in 1..3) {
                val u = (e * 3 + k) / (events * 3f)
                t += 3
                st.at(t, 1f)
                st.moveTo(x0 + (x1 - x0) * u, y + 90f * sin(u * 7f), if (press >= 0f) press else 0.5f + 0.5f * u)
            }
            st.flush()
            us[e] = (SystemClock.elapsedRealtimeNanos() - a) / 1000
        }
        val b = SystemClock.elapsedRealtimeNanos()
        st.end()
        doc.touched()
        val up = (SystemClock.elapsedRealtimeNanos() - b) / 1000
        doc.undo()
        if (!timed) return null
        val sorted = us.sorted()
        return JSONObject().put("event", sorted[events / 2] / 10 / 100.0).put("worst 5 %", sorted[(events * 0.95).toInt()] / 10 / 100.0)
            .put("down", down / 10 / 100.0).put("up", up / 10 / 100.0)
    }

    fun run(): JSONObject {
        val source = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888).apply { eraseColor(0xFFC8C0B0.toInt()) }
        val doc = PaintDoc(Uri.parse("ova-sketch://brush-cost"), "brush cost", source)
        val base = BrushSettings(tip = BrushTip.ROUND, size = 260f)
        for ((i, c) in listOf(0xFFD03020.toInt(), 0xFF2060C0.toInt(), 0xFF30A050.toInt()).withIndex()) {
            val layer = doc.activeLayer!!
            doc.snapshot(layer)
            val st = startStroke(doc, layer, base, c, 0.1f * w, (0.35f + 0.15f * i) * h, 0.8f, unit = 1f, timeMs = 0)
            for (k in 1..60) { st.at(k * 5L, 1f); st.moveTo((0.1f + 0.8f * k / 60f) * w, (0.35f + 0.15f * i) * h, 0.8f); st.flush() }
            st.end(); doc.touched()
        }
        val out = JSONObject()
        for (size in listOf(60f, 200f)) {
            val one = JSONObject()
            for ((name, s) in brushes(size)) {
                stroke(doc, s, 0.5f * h, timed = false)            // warm (tips, tables)
                one.put(name, stroke(doc, s, 0.5f * h, timed = true))
            }
            out.put("${size.toInt()} px (ms an event)", one)
        }
        // big bristles, as they are used on the phone (525 px and up): what the hairs' number and width cost
        run {
            val big = JSONObject()
            for ((name, s) in listOf(
                "48 hairs, 2 %" to BrushSettings(tip = BrushTip.BRISTLES, size = 525f),
                "120 hairs, 2 %" to BrushSettings(tip = BrushTip.BRISTLES, size = 525f, hairs = 120),
                "200 hairs, 2 %" to BrushSettings(tip = BrushTip.BRISTLES, size = 525f, hairs = 200),
                "48 hairs, 6 %" to BrushSettings(tip = BrushTip.BRISTLES, size = 525f, hairWidth = 0.06f),
                "200 hairs, 6 %" to BrushSettings(tip = BrushTip.BRISTLES, size = 525f, hairs = 200, hairWidth = 0.06f),
                "200 hairs, 10 %" to BrushSettings(tip = BrushTip.BRISTLES, size = 525f, hairs = 200, hairWidth = 0.1f),
            )) {
                stroke(doc, s, 0.5f * h, timed = false)
                big.put(name, stroke(doc, s, 0.5f * h, timed = true))
            }
            out.put("bristles at 525 px (ms an event)", big)
            // ... and with the real-paint settings as they are on the phone: drying 60 s, paint load 60
            val real = JSONObject()
            val dry0 = com.ovaviewer.app.paint.RealPaint.dryS; val load0 = com.ovaviewer.app.paint.RealPaint.load
            for ((name, dry, load) in listOf(Triple("drying off, load off", 0, 0), Triple("drying 60 s", 60, 0),
                                             Triple("paint load 60", 0, 60), Triple("drying 60 s + load 60", 60, 60))) {
                com.ovaviewer.app.paint.RealPaint.setForBench(dry, load)
                val s = BrushSettings(tip = BrushTip.BRISTLES, size = 525f)
                stroke(doc, s, 0.5f * h, timed = false)
                real.put(name, stroke(doc, s, 0.5f * h, timed = true))
            }
            com.ovaviewer.app.paint.RealPaint.setForBench(dry0, load0)
            out.put("bristles at 525 px, 48 hairs, with the real-paint settings (ms an event)", real)
        }
        // Distort goes the way the stroke goes: over a chequered layer, a stroke across, one down, one aslant
        run {
            val dir = File(inst.targetContext.getExternalFilesDir(null), "distort").apply { mkdirs() }
            val layer = doc.addLayer()
            val c = android.graphics.Canvas(layer.bitmap)
            val p = android.graphics.Paint()
            for (j in 0 until h / 80 + 1) for (i in 0 until w / 80 + 1) {
                p.color = if ((i + j) % 2 == 0) 0xFFE8E0D0.toInt() else if (i % 3 == 0) 0xFFC04030.toInt() else 0xFF305090.toInt()
                c.drawRect(i * 80f, j * 80f, i * 80f + 80f, j * 80f + 80f, p)
            }
            doc.touched()
            val ways = JSONObject()
            for (kind in listOf(com.ovaviewer.app.paint.DistortKind.SLICES, com.ovaviewer.app.paint.DistortKind.STRETCH)) {
                doc.snapshot(layer)
                val before = IntArray(w * h).also { layer.bitmap.getPixels(it, 0, w, 0, 0, w, h) }
                val s = BrushSettings(tip = BrushTip.ROUND, size = 220f, mode = BrushMode.DISTORT, distortKind = kind, strength = 1f)
                val lines = listOf(Triple("across", floatArrayOf(0.08f, 0.2f), floatArrayOf(0.45f, 0.2f)),
                                   Triple("down", floatArrayOf(0.6f, 0.08f), floatArrayOf(0.6f, 0.9f)),
                                   Triple("aslant", floatArrayOf(0.08f, 0.45f), floatArrayOf(0.45f, 0.9f)))
                for ((_, from, to) in lines) {
                    val st = startStroke(doc, layer, s, 0, from[0] * w, from[1] * h, 0.9f, unit = 1f, timeMs = 0)
                    for (k in 1..50) { st.at(k * 5L, 1f); st.moveTo((from[0] + (to[0] - from[0]) * k / 50f) * w, (from[1] + (to[1] - from[1]) * k / 50f) * h, 0.9f); st.flush() }
                    st.end(); doc.touched()
                }
                val after = IntArray(w * h).also { layer.bitmap.getPixels(it, 0, w, 0, 0, w, h) }
                ways.put(kind.label, JSONObject().put("pixels changed", after.indices.count { after[it] != before[it] }))
                val small = Bitmap.createScaledBitmap(layer.bitmap, w / 2, h / 2, true)
                File(dir, "distort_${kind.label}.png").outputStream().use { small.compress(Bitmap.CompressFormat.PNG, 100, it) }
                small.recycle()
                doc.snapshot(layer); doc.undo(); doc.undo()
            }
            out.put("distort along the stroke", ways)
            doc.removeLayer(doc.layers.lastIndex)
        }
        // a big watercolour wash: worked out by cells against pixel by pixel
        run {
            val water = JSONObject()
            val dir = File(inst.targetContext.getExternalFilesDir(null), "water").apply { mkdirs() }
            for (size in listOf(300f, 641f)) for (cells in listOf(false, true)) {
                com.ovaviewer.app.paint.coarseOff = !cells
                val s = BrushSettings(tip = BrushTip.WATER, size = size)
                if (cells) stroke(doc, s, 0.5f * h, timed = false)
                java.util.Arrays.fill(com.ovaviewer.app.paint.waterNs, 0L)
                // (a finger: one pressure all along)
                val r = stroke(doc, s, 0.5f * h, timed = true, press = 0.7f)!!
                val ns = com.ovaviewer.app.paint.waterNs
                if (cells && ns[5] > 0) r.put("of it, ms a flush: dabs / cells / blur / pixels", "${ns[0] / ns[5] / 10000 / 100.0} / ${ns[1] / ns[5] / 10000 / 100.0} / ${ns[2] / ns[5] / 10000 / 100.0} / ${ns[3] / ns[5] / 10000 / 100.0}")
                    .put("pixels laid a flush", ns[4] / ns[5]).put("flushes", ns[5])
                // ... and what it looks like: on a layer of its own, kept as a picture
                val layer = doc.addLayer()
                val st = startStroke(doc, layer, s, 0xFF2050B0.toInt(), 0.15f * w, 0.5f * h, 0.7f, unit = 1f, timeMs = 0)
                for (k in 1..40) { st.at(k * 6L, 1f); st.moveTo((0.15f + 0.7f * k / 40f) * w, 0.5f * h + 100f * sin(k * 0.2f), 0.5f + 0.5f * k / 40f); if (k % 2 == 0) st.flush() }
                st.end(); doc.touched()
                val px = IntArray(w * h); layer.bitmap.getPixels(px, 0, w, 0, 0, w, h)
                var n = 0; var sum = 0L
                for (v in px) { val al = v ushr 24; if (al > 8) n++; sum += al }
                r.put("painted px", n).put("mean alpha", (sum * 100 / px.size) / 100.0)
                val small = Bitmap.createScaledBitmap(layer.bitmap, w / 2, h / 2, true)
                File(dir, "water_${size.toInt()}_${if (cells) "cells" else "pixels"}.png").outputStream().use { small.compress(Bitmap.CompressFormat.PNG, 100, it) }
                small.recycle()
                doc.removeLayer(doc.layers.lastIndex)
                water.put("${size.toInt()} px, ${if (cells) "by cells" else "pixel by pixel"}", r)
            }
            com.ovaviewer.app.paint.coarseOff = false
            out.put("watercolor, a big wash (ms an event)", water)
        }
        // a bristle stroke from right to left is the one from left to right: no loop where it starts
        run {
            val dirs = JSONObject()
            val boxes = ArrayList<IntArray>()
            for ((name, from, to) in listOf(Triple("left to right", 0.3f, 0.7f), Triple("right to left", 0.7f, 0.3f))) {
                val layer = doc.addLayer()
                val st = startStroke(doc, layer, BrushSettings(tip = BrushTip.BRISTLES, size = 160f), 0xFF202020.toInt(), from * w, 0.5f * h, 0.8f, unit = 1f, timeMs = 0)
                for (k in 1..60) { st.at(k * 5L, 1f); st.moveTo((from + (to - from) * k / 60f) * w, 0.5f * h, 0.8f); if (k % 3 == 0) st.flush() }
                st.end(); doc.touched()
                val px = IntArray(w * h); layer.bitmap.getPixels(px, 0, w, 0, 0, w, h)
                var x0 = w; var y0 = h; var x1 = -1; var y1 = -1; var n = 0
                for (i in px.indices) if (px[i] ushr 24 > 8) { n++; val x = i % w; val y = i / w; if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y }
                boxes.add(intArrayOf(x1 - x0, y1 - y0, n))
                dirs.put(name, JSONObject().put("painted box", "${x1 - x0} x ${y1 - y0}").put("painted px", n))
                doc.removeLayer(doc.layers.lastIndex)
            }
            out.put("bristles 160 px, a straight stroke each way", dirs)
            val (a, b) = boxes
            check(kotlin.math.abs(a[1] - b[1]) <= 0.12f * a[1] && kotlin.math.abs(a[2] - b[2]) <= 0.12f * a[2]) {
                "a bristle stroke from right to left is not the one from left to right: $dirs"
            }
        }
        // the wet bristles read a point a hair now, not the whole area: the very same stroke?
        val same = JSONObject()
        for ((name, s) in listOf("bristles, wet" to BrushSettings(tip = BrushTip.BRISTLES, size = 120f, wet = 0.6f),
                                 "blend, bristles" to BrushSettings(tip = BrushTip.BRISTLES, size = 120f, mode = BrushMode.BLEND))) {
            val shots = ArrayList<IntArray>()
            for (area in listOf(true, false)) {
                com.ovaviewer.app.paint.bristlesReadArea = area
                com.ovaviewer.app.paint.compositeByHand = area      // (like with like: the area by hand, as it was)
                val layer = doc.activeLayer!!
                doc.snapshot(layer)
                val st = startStroke(doc, layer, s, 0xFFE0C040.toInt(), 0.2f * w, 0.5f * h, 0.7f, unit = 1f, timeMs = 0)
                for (k in 1..90) { st.at(k * 4L, 1f); st.moveTo((0.2f + 0.6f * k / 90f) * w, 0.5f * h + 80f * sin(k * 0.12f), 0.7f); if (k % 3 == 0) st.flush() }
                st.end(); doc.touched()
                shots.add(IntArray(w * h).also { layer.bitmap.getPixels(it, 0, w, 0, 0, w, h) })
                doc.snapshot(layer); doc.undo(); doc.undo()
            }
            com.ovaviewer.app.paint.bristlesReadArea = false
            com.ovaviewer.app.paint.compositeByHand = false
            var differ = 0; var worst = 0
            for (i in shots[0].indices) {
                val p = shots[0][i]; val q = shots[1][i]
                if (p != q) {
                    differ++
                    for (sh in intArrayOf(0, 8, 16, 24)) worst = maxOf(worst, kotlin.math.abs(((p shr sh) and 255) - ((q shr sh) and 255)))
                }
            }
            same.put(name, JSONObject().put("pixels differing", differ).put("worst difference (levels)", worst))
            check(worst <= 2) { "$name: read by points is not the stroke read by area ($differ pixels, up to $worst levels)" }
        }
        out.put("wet bristles: by points against by area", same)
        // what is under a brush, put together by the platform's drawing against by hand
        run {
            val names = listOf(PaintBlend.MULTIPLY to 0.7f, PaintBlend.SCREEN to 0.55f, PaintBlend.OVERLAY to 1f, PaintBlend.NORMAL to 0.4f)
            val cmp = JSONObject()
            for ((mode, op) in names) {
                val l = doc.addLayer()
                l.blend = mode; l.opacity = op
                val st = startStroke(doc, l, BrushSettings(tip = BrushTip.ROUND, size = 300f, opacity = 0.8f), 0xFF40B0E0.toInt(), 0.15f * w, 0.5f * h, 0.8f, unit = 1f, timeMs = 0)
                for (k in 1..60) { st.at(k * 5L, 1f); st.moveTo((0.15f + 0.7f * k / 60f) * w, (0.3f + 0.4f * k / 60f) * h, 0.8f); st.flush() }
                st.end(); doc.touched()
                val t0 = SystemClock.elapsedRealtimeNanos()
                val byHand = doc.readCompositeByHand(200, 250, 1400, 900, doc.layers.lastIndex)
                val t1 = SystemClock.elapsedRealtimeNanos()
                val drawn = doc.readComposite(200, 250, 1400, 900, doc.layers.lastIndex)
                val t2 = SystemClock.elapsedRealtimeNanos()
                var worst = 0; var over2 = 0
                for (i in byHand.indices) {
                    var dmax = 0
                    for (sh in intArrayOf(0, 8, 16)) dmax = maxOf(dmax, kotlin.math.abs(((byHand[i] shr sh) and 255) - ((drawn[i] shr sh) and 255)))
                    if (dmax > worst) worst = dmax
                    if (dmax > 2) over2++
                }
                cmp.put("${mode.label} ${(op * 100).toInt()} %", JSONObject().put("worst difference (levels)", worst)
                    .put("pixels over 2 (%)", (over2 * 10000L / byHand.size) / 100.0)
                    .put("by hand ms", (t1 - t0) / 100000 / 10.0).put("drawn ms", (t2 - t1) / 100000 / 10.0))
                check(worst <= 6) { "${mode.label}: drawn is not what by hand gives ($over2 pixels over 2 levels, worst $worst)" }
                doc.removeLayer(doc.layers.lastIndex)
            }
            out.put("under the brush: drawn against by hand (1400 x 900)", cmp)
        }
        out.put("layer", "${w}x${h}")
        File(inst.targetContext.getExternalFilesDir(null), "bench_brushcost.json").writeText(out.toString(1))
        return out
    }
}
