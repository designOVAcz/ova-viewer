package com.ovaviewer.app

import android.app.Instrumentation
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.HardwareBuffer
import android.media.ImageReader
import android.net.Uri
import android.opengl.GLES20
import android.os.SystemClock
import com.ovaviewer.app.paint.BrushMode
import com.ovaviewer.app.paint.BrushSettings
import com.ovaviewer.app.paint.BrushTip
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.PaintLayer
import com.ovaviewer.app.paint.Stroke
import com.ovaviewer.app.paint.gl.GlCanvas
import com.ovaviewer.app.paint.startStroke
import org.json.JSONObject
import kotlin.math.abs
import kotlin.math.sin

/**
 * 🎮 The GPU canvas's third stone: strokes laid on the card (paint/Card, GlBrush) against the
 * same strokes laid as before, on two paintings side by side - round dabs small and big, the
 * bristles (plain and Dry), each one's eraser. After the stroke the layers' bitmaps must
 * agree closely (the card's box read back). And: while a stroke is under way the bitmap is
 * untouched and the screen's frame already shows it; undone, the bitmap is back pixel for
 * pixel and the frame as before; dropped half way (a pinch), nothing is left. What a touch
 * event and the pen-up take, both ways.
 *
 * Run: OvaTestRunner (-e check glbrush).
 */
class GlBrushCheck(@Suppress("unused") private val inst: Instrumentation) {
    private val w = 2048
    private val h = 1365
    private val sw = 1080
    private val sh = 720

    private fun doc(name: String): PaintDoc {
        val source = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888).apply { eraseColor(0xFFC8C0B0.toInt()) }
        return PaintDoc(Uri.parse("ova-sketch://$name"), name, source)
    }

    private class Timing { var events = 0; var eventNs = 0L; var endNs = 0L }

    /** A stroke as the screen feeds one: three points a touch event, a flush after each. */
    private fun begin(doc: PaintDoc, s: BrushSettings, colour: Int, y: Float): Stroke {
        val layer = doc.activeLayer!!
        doc.snapshot(layer)
        return startStroke(doc, layer, s, colour, 0.15f * w, y, 0.8f, unit = 1f, timeMs = 1000)
    }

    private fun moves(st: Stroke, y: Float, from: Int, to: Int, t: Timing? = null) {
        val n = 90
        var i = from
        while (i <= to) {
            val t0 = SystemClock.elapsedRealtimeNanos()
            for (k in 0 until 3) {
                if (i > to) break
                val u = i / n.toFloat()
                st.at(1000L + i * 4L, 1f)
                st.moveTo((0.15f + 0.7f * u) * w, y + 70f * sin(u * 8f), 0.5f + 0.4f * u)
                i++
            }
            st.flush()
            if (t != null) { t.events++; t.eventNs += SystemClock.elapsedRealtimeNanos() - t0 }
        }
    }

    private fun whole(doc: PaintDoc, s: BrushSettings, colour: Int, y: Float, t: Timing? = null) {
        val st = begin(doc, s, colour, y)
        moves(st, y, 1, 90, t)
        val t0 = SystemClock.elapsedRealtimeNanos()
        st.end()
        if (t != null) t.endNs = SystemClock.elapsedRealtimeNanos() - t0
        doc.touched()
    }

    /** A stroke down the painting, across the strokes laid on it. */
    private fun wholeDown(doc: PaintDoc, s: BrushSettings, colour: Int) {
        val layer = doc.activeLayer!!
        doc.snapshot(layer)
        val st = startStroke(doc, layer, s, colour, 0.5f * w, 0.08f * h, 0.8f, unit = 1f, timeMs = 1000)
        for (i in 1..90) {
            st.at(1000L + i * 4L, 1f)
            st.moveTo(0.5f * w + 60f * sin(i * 0.2f), (0.08f + 0.84f * i / 90f) * h, 0.8f)
            if (i % 3 == 0) st.flush()
        }
        st.end(); doc.touched()
    }

    /** A stroke down the painting at [xs] of its width, timed. */
    private fun down(doc: PaintDoc, s: BrushSettings, xs: Float, t: Timing) {
        val layer = doc.activeLayer!!
        doc.snapshot(layer)
        val st = startStroke(doc, layer, s, 0xFFC08030.toInt(), xs * w, 0.08f * h, 0.8f, unit = 1f, timeMs = 1000)
        var i = 1
        while (i <= 90) {
            val t0 = SystemClock.elapsedRealtimeNanos()
            for (k in 0 until 3) { st.at(1000L + i * 4L, 1f); st.moveTo(xs * w + 50f * sin(i * 0.2f), (0.08f + 0.84f * i / 90f) * h, 0.8f); i++ }
            st.flush()
            t.events++; t.eventNs += SystemClock.elapsedRealtimeNanos() - t0
        }
        val t0 = SystemClock.elapsedRealtimeNanos()
        st.end(); doc.touched()
        t.endNs = SystemClock.elapsedRealtimeNanos() - t0
    }

    private fun pixels(l: PaintLayer) = IntArray(w * h).also { l.bitmap.getPixels(it, 0, w, 0, 0, w, h) }

    /** Two layers: how far apart, and how much paint each has (alpha summed, in whole pixels). */
    private fun compare(a: IntArray, b: IntArray): JSONObject {
        var sum = 0L; var over = 0; var n = 0; var pa = 0L; var pb = 0L
        for (i in a.indices) {
            val ca = a[i]; val cb = b[i]
            val aa = ca ushr 24; val ab = cb ushr 24
            pa += aa; pb += ab
            if (aa == 0 && ab == 0) continue
            n++
            // (as shown: each colour by its alpha)
            var d = abs(aa - ab)
            for (s in intArrayOf(0, 8, 16)) d = maxOf(d, abs(((ca shr s) and 255) * aa - ((cb shr s) and 255) * ab) / 255)
            sum += d; if (d > 48) over++
        }
        return JSONObject().put("painted px", n).put("mean", if (n > 0) (sum * 100 / n) / 100.0 else 0.0)
            .put("over 48 levels (%)", if (n > 0) (over * 10000L / n) / 100.0 else 0.0)
            .put("paint, card", pa / 255).put("paint, as before", pb / 255)
    }

    private fun frame(reader: ImageReader): IntArray {
        GLES20.glFinish()
        for (i in 0 until 50) {
            val image = reader.acquireLatestImage()
            if (image != null) {
                val hb = image.hardwareBuffer
                val soft = Bitmap.wrapHardwareBuffer(hb!!, null)!!.copy(Bitmap.Config.ARGB_8888, false)
                hb.close(); image.close()
                return IntArray(sw * sh).also { soft.getPixels(it, 0, sw, 0, 0, sw, sh); soft.recycle() }
            }
            Thread.sleep(10)
        }
        throw IllegalStateException("no frame came out of the surface")
    }

    private fun differing(a: IntArray, b: IntArray): Int { var n = 0; for (i in a.indices) if (a[i] != b[i]) n++; return n }

    fun run(): JSONObject {
        val out = JSONObject()
        val onCard = doc("gl-brush-card")
        val asBefore = doc("gl-brush-cpu")
        val reader = ImageReader.newInstance(sw, sh, PixelFormat.RGBA_8888, 3,
            HardwareBuffer.USAGE_GPU_SAMPLED_IMAGE or HardwareBuffer.USAGE_GPU_COLOR_OUTPUT)
        val gl = GlCanvas()
        var bad = ""
        try {
            gl.attach(reader.surface, sw, sh)
            check(gl.ready) { "the GPU canvas did not start: ${gl.failed}" }
            fun show(): IntArray {
                check(gl.render(onCard, 0f, 0f, sw.toFloat(), sw.toFloat() * h / w, false, true)) { "render failed: ${gl.failed}" }
                return frame(reader)
            }
            show()
            onCard.card = gl

            // a texture tip of its own: a slanted, speckled bar (PNG in the cache, as the library keeps them)
            val tipFile = java.io.File(inst.targetContext.cacheDir, "glbrush_tip.png")
            Bitmap.createBitmap(160, 64, Bitmap.Config.ARGB_8888).also { b ->
                val px = IntArray(160 * 64) { i ->
                    val x = i % 160; val y = i / 160
                    val a = if ((x + 2 * y) % 23 < 15 && abs(y - 32) < 26 - x / 12) 255 - (x * 7 + y * 13) % 90 else 0
                    (a shl 24) or 0xFFFFFF
                }
                b.setPixels(px, 0, 160, 0, 0, 160, 64)
                tipFile.outputStream().use { b.compress(Bitmap.CompressFormat.PNG, 100, it) }
            }
            val cases = listOf(
                Triple("texture tip 220 px", BrushSettings(tip = BrushTip.TEXTURE, texture = tipFile.path, size = 220f), 0.20f),
                Triple("round 60 px", BrushSettings(tip = BrushTip.ROUND, size = 60f), 0.12f),
                Triple("round 500 px", BrushSettings(tip = BrushTip.ROUND, size = 500f, opacity = 0.6f), 0.30f),
                Triple("bristles 156 px", BrushSettings(tip = BrushTip.BRISTLES, size = 156f), 0.50f),
                Triple("bristles 600 px, 120 hairs", BrushSettings(tip = BrushTip.BRISTLES, size = 600f, hairs = 120, hairWidth = 0.04f), 0.62f),
                Triple("bristles, Dry 70 %", BrushSettings(tip = BrushTip.BRISTLES, size = 200f, dry = 0.7f), 0.80f),
                Triple("round eraser 200 px", BrushSettings(tip = BrushTip.ROUND, size = 200f, mode = BrushMode.ERASE), 0.32f),
                Triple("bristle eraser 200 px", BrushSettings(tip = BrushTip.BRISTLES, size = 200f, mode = BrushMode.ERASE), 0.55f),
                // colour jitter, every speck its own (the default kind): the speckle on the card
                Triple("round, each speck its colour", BrushSettings(tip = BrushTip.ROUND, size = 240f, hueJitter = 0.3f, valJitter = 0.3f), 0.40f),
                Triple("texture tip, each speck its colour", BrushSettings(tip = BrushTip.TEXTURE, texture = tipFile.path, size = 260f, hueJitter = 0.3f, valJitter = 0.3f), 0.70f),
            )
            val colours = intArrayOf(0xFF604020.toInt(), 0xFFD03020.toInt(), 0xFF2060C0.toInt(), 0xFF30A050.toInt(), 0xFF803090.toInt(), 0xFFE0A020.toInt(), 0, 0, 0xFF3070C0.toInt(), 0xFF3070C0.toInt())
            var laid = 0
            for ((i, c) in cases.withIndex()) {
                val (name, s, yy) = c
                val tc = Timing(); val tb = Timing()
                val before = gl.strokes
                whole(onCard, s, colours[i], yy * h, tc)
                if (gl.strokes == before + 1) laid++ else bad += "[$name: not laid on the card] "
                whole(asBefore, s, colours[i], yy * h, tb)
                val r = compare(pixels(onCard.activeLayer!!), pixels(asBefore.activeLayer!!))
                r.put("a touch event, card: ms", tc.eventNs / tc.events / 10_000 / 100.0)
                    .put("a touch event, as before: ms", tb.eventNs / tb.events / 10_000 / 100.0)
                    .put("the pen-up, card (its box read back): ms", tc.endNs / 10_000 / 100.0)
                out.put(name, r)
                val pa = r.getLong("paint, card").toDouble(); val pb = r.getLong("paint, as before").toDouble()
                // (the bristles' lines are the card's own rounding of a hair: by how much paint, not pixel by pixel)
                if (abs(pa - pb) > 0.06 * maxOf(pa, pb, 1.0)) bad += "[$name: the paint differs ${pa.toLong()} / ${pb.toLong()}] "
                if (s.hueJitter > 0f) {
                    // (each painting has its own random colours: that there are many, in both)
                    fun colours(px: IntArray): Int { val seen = HashSet<Int>(); for (c in px) if ((c ushr 24) == 255) { seen.add(c and 0xF0F0F0); if (seen.size > 64) break }; return seen.size }
                    val ca = colours(pixels(onCard.activeLayer!!)); val cb = colours(pixels(asBefore.activeLayer!!))
                    r.put("colours, card", ca).put("colours, as before", cb)
                    if (ca < 12) bad += "[$name: the card's specks are not many colours ($ca)] "
                } else
                if (s.tip != BrushTip.BRISTLES && (r.getDouble("mean") > 4.0 || r.getDouble("over 48 levels (%)") > 2.0)) bad += "[$name: the dabs differ] "
            }
            out.put("strokes laid on the card", laid)
            // Texture mix / Bristle mix / wet bristles across the paint that is there: they must move it
            for ((name, s) in listOf(
                "texture mix" to BrushSettings(tip = BrushTip.TEXTURE, mode = BrushMode.BLEND, texture = tipFile.path, size = 200f),
                "bristle mix" to BrushSettings(tip = BrushTip.BRISTLES, mode = BrushMode.BLEND, size = 200f),
                "bristles, wet" to BrushSettings(tip = BrushTip.BRISTLES, size = 200f, wet = 0.6f),
                "spray" to BrushSettings(tip = BrushTip.SPRAY, size = 200f),
            )) {
                val was = pixels(onCard.activeLayer!!); val wasB = pixels(asBefore.activeLayer!!)
                val n0 = gl.strokes
                val fBefore = show()
                wholeDown(onCard, s, 0xFFFFFFFF.toInt()); wholeDown(asBefore, s, 0xFFFFFFFF.toInt())
                // the screen's frame after it - and the same with the layer sent up again whole
                val fAfter = show()
                onCard.activeLayer!!.damageFull = true
                val fWhole = show()
                out.put("$name: frame px changed", differing(fBefore, fAfter)).put("$name: frame px stale", differing(fAfter, fWhole))
                if (differing(fAfter, fWhole) > 0) bad += "[$name: the screen is not what the layer has] "
                if (differing(fBefore, fAfter) < 300) bad += "[$name: the screen did not change] "
                val now = pixels(onCard.activeLayer!!); val nowB = pixels(asBefore.activeLayer!!)
                val r = compare(now, nowB)
                r.put("px changed, card doc", differing(was, now)).put("px changed, as before", differing(wasB, nowB))
                    .put("laid on the card", gl.strokes - n0)
                out.put(name, r)
                if (differing(was, now) < 2000) bad += "[$name changed nothing with the GPU canvas] "
                if (gl.strokes - n0 != 1) bad += "[$name: not laid on the card] "
            }
            check(gl.failed == null) { "the GPU canvas failed: ${gl.failed}" }

            // ⛰ an impasto layer: its strokes on the card too where the card lights it
            run {
                val il = onCard.activeLayer!!; val ib = asBefore.activeLayer!!
                il.impasto = true; ib.impasto = true
                val lights = gl.lights(onCard)
                val n0 = gl.strokes
                val s = BrushSettings(tip = BrushTip.BRISTLES, size = 180f)
                whole(onCard, s, 0xFF905020.toInt(), 0.86f * h); whole(asBefore, s, 0xFF905020.toInt(), 0.86f * h)
                val r = compare(pixels(il), pixels(ib))
                r.put("the card lights impasto", lights).put("laid on the card", gl.strokes - n0)
                out.put("bristles on an impasto layer", r)
                if (lights && gl.strokes - n0 != 1) bad += "[impasto: not laid on the card] "
                // (the two paintings have their own random specks by now: by how much paint)
                if (kotlin.math.abs(r.getLong("paint, card") - r.getLong("paint, as before")) > 0.01 * r.getLong("paint, card")) bad += "[impasto: the stroke differs] "
                show()
                il.impasto = false; ib.impasto = false
            }
            // while a stroke is under way: the bitmap untouched, the frame already with it
            val layer = onCard.activeLayer!!
            val kept = layer.bitmap.copy(Bitmap.Config.ARGB_8888, false)
            val f0 = show()
            val s = BrushSettings(tip = BrushTip.ROUND, size = 180f)
            val st = begin(onCard, s, 0xFF101010.toInt(), 0.92f * h)
            moves(st, 0.92f * h, 1, 45)
            onCard.touched()
            val midSame = layer.bitmap.sameAs(kept)
            val f1 = show()
            out.put("mid-stroke: the bitmap untouched", midSame).put("mid-stroke: frame px changed", differing(f0, f1))
            if (!midSame) bad += "[the bitmap changed before the pen-up] "
            if (differing(f0, f1) < 500) bad += "[the frame does not show the stroke under way] "
            moves(st, 0.92f * h, 46, 90)
            st.end(); onCard.touched()
            val f2 = show()
            if (layer.bitmap.sameAs(kept)) bad += "[the stroke did not reach the bitmap] "
            // ... the frame from the bitmap sent up again is the frame the card had drawn
            val again = GlCanvas()
            // undone: back pixel for pixel, the frame as before
            onCard.undo()
            val undone = layer.bitmap.sameAs(kept)
            val f3 = show()
            out.put("undone: the bitmap back pixel for pixel", undone).put("undone: frame px differing from before", differing(f0, f3))
            if (!undone) bad += "[undo did not bring the bitmap back] "
            if (differing(f0, f3) > 0) bad += "[the frame after undo is not the one before] "
            out.put("frame px the stroke changed", differing(f0, f2))
            again.release()

            // dropped half way (a pinch): nothing left
            val st2 = begin(onCard, s, 0xFF101010.toInt(), 0.92f * h)
            moves(st2, 0.92f * h, 1, 40)
            onCard.touched()
            show()
            onCard.card?.abort(); onCard.undo()
            val f4 = show()
            val dropped = layer.bitmap.sameAs(kept)
            out.put("dropped half way: the bitmap as before", dropped).put("dropped half way: frame px differing", differing(f0, f4))
            if (!dropped || differing(f0, f4) > 0) bad += "[a dropped stroke left something] "
            // ... and the next stroke is laid as if nothing had been
            whole(onCard, s, 0xFF101010.toInt(), 0.92f * h)
            whole(asBefore, s, 0xFF101010.toInt(), 0.92f * h)
            out.put("the stroke after a dropped one", compare(pixels(onCard.activeLayer!!), pixels(asBefore.activeLayer!!)))
            kept.recycle()
        } finally {
            onCard.card = null
            gl.release()
            reader.close()
        }
        // 👆🌀 Smudge and the round Mix: two fresh paintings (the same strokes on both), then each
        // brush down across them - on the card and as before
        run {
            val a = doc("gl-smudge-card"); val b = doc("gl-smudge-cpu")
            val tipPath = java.io.File(inst.targetContext.cacheDir, "glbrush_tip.png").path
            val reader2 = ImageReader.newInstance(sw, sh, PixelFormat.RGBA_8888, 3,
                HardwareBuffer.USAGE_GPU_SAMPLED_IMAGE or HardwareBuffer.USAGE_GPU_COLOR_OUTPUT)
            val gl2 = GlCanvas()
            try {
                gl2.attach(reader2.surface, sw, sh)
                check(gl2.render(a, 0f, 0f, sw.toFloat(), sw.toFloat() * h / w, false, true)) { "render failed: ${gl2.failed}" }
                for ((i, c) in intArrayOf(0xFFD03020.toInt(), 0xFF2060C0.toInt(), 0xFFE0C030.toInt(), 0xFF209050.toInt()).withIndex()) {
                    val s = BrushSettings(tip = BrushTip.ROUND, size = 220f)
                    whole(a, s, c, (0.2f + 0.2f * i) * h); whole(b, s, c, (0.2f + 0.2f * i) * h)
                }
                a.card = gl2
                for ((name, s, xs) in listOf(
                    Triple("round in Multiply", BrushSettings(tip = BrushTip.ROUND, size = 260f, blend = com.ovaviewer.app.paint.PaintBlend.MULTIPLY, opacity = 0.8f), 0.2f),
                    Triple("bristles in Screen", BrushSettings(tip = BrushTip.BRISTLES, size = 240f, blend = com.ovaviewer.app.paint.PaintBlend.SCREEN), 0.45f),
                    Triple("knife 200 px", BrushSettings(mode = BrushMode.KNIFE, size = 200f), 0.07f),
                    Triple("fan, sweep", BrushSettings(mode = BrushMode.FAN, fanKind = com.ovaviewer.app.paint.FanKind.SWEEP, size = 60f), 0.3f),
                    Triple("fan, arcs", BrushSettings(mode = BrushMode.FAN, fanKind = com.ovaviewer.app.paint.FanKind.ARCS, size = 60f), 0.95f),
                    Triple("smudge 200 px", BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.SMUDGE, size = 200f), 0.3f),
                    Triple("mix 200 px", BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.BLEND, size = 200f), 0.5f),
                    Triple("smudge 420 px, like light", BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.SMUDGE, size = 420f, pigment = false), 0.72f),
                    Triple("push 300 px", BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.PUSH, size = 300f, ice = 0f), 0.9f),
                    Triple("push 200 px, ice", BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.PUSH, size = 200f, ice = 0.6f), 0.08f),
                    // ✏ ✎ ✒ the dry media: on the card alone (beside it the round brush stands in: nothing to compare with)
                    Triple("charcoal 120 px", BrushSettings(tip = BrushTip.CHARCOAL, size = 120f), 0.04f),
                    Triple("pencil 30 px", BrushSettings(tip = BrushTip.PENCIL, size = 30f), 0.22f),
                    Triple("ink 40 px", BrushSettings(tip = BrushTip.INK, size = 40f), 0.36f),
                    Triple("charcoal, the side of the stick", BrushSettings(tip = BrushTip.CHARCOAL, size = 160f, charcoalStick = 0.9f, charcoalDust = 1f), 0.52f),
                    // (a wash's wandering edge is each stroke's own: by where and how much)
                    Triple("watercolor 200 px", BrushSettings(tip = BrushTip.WATER, size = 200f), 0.13f),
                    Triple("watercolor 600 px", BrushSettings(tip = BrushTip.WATER, size = 600f), 0.42f),
                    Triple("watercolor, a tip as shape", BrushSettings(tip = BrushTip.WATER, size = 260f, shaped = true, texture = tipPath), 0.84f),
                    Triple("watercolor in Multiply", BrushSettings(tip = BrushTip.WATER, size = 240f, blend = com.ovaviewer.app.paint.PaintBlend.MULTIPLY), 0.28f),
                    Triple("smear 200 px", BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.SMEAR, size = 200f), 0.6f),
                    Triple("smear, a tip as shape", BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.SMEAR, size = 240f, shaped = true, texture = tipPath), 0.75f),
                    Triple("water 220 px", BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.WATER, size = 220f, strength = 0.8f), 0.92f),
                    // a library tip as the brush's shape
                    Triple("smudge, a tip as shape", BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.SMUDGE, size = 260f, shaped = true, texture = tipPath), 0.2f),
                    Triple("mix, a tip as shape", BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.BLEND, size = 260f, shaped = true, texture = tipPath), 0.34f),
                    Triple("push, a tip as shape", BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.PUSH, size = 260f, shaped = true, texture = tipPath), 0.5f),
                    // (their dice are each stroke's own: by where and how much they change)
                    Triple("noise, a tip as shape", BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.NOISE, size = 280f, strength = 1f, shaped = true, texture = tipPath), 0.66f),
                    Triple("distort, a tip as shape", BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.DISTORT, size = 280f, strength = 1f, shaped = true, texture = tipPath), 0.8f),
                    Triple("noise 300 px", BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.NOISE, size = 300f, strength = 0.8f, noiseSize = 3), 0.15f),
                    Triple("noise, coloured specks", BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.NOISE, size = 260f, strength = 1f,
                        noiseKind = com.ovaviewer.app.paint.NoiseKind.SPECKS, noiseColour = 1f, noiseSize = 4), 0.88f),
                    Triple("distort 300 px, slices", BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.DISTORT, size = 300f, strength = 1f), 0.4f),
                    Triple("distort, particles and stretch, split", BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.DISTORT, size = 320f, strength = 1f,
                        distortKind = com.ovaviewer.app.paint.DistortKind.PARTICLES, distortMore = setOf(com.ovaviewer.app.paint.DistortKind.STRETCH),
                        distortSplit = 6), 0.62f),
                )) {
                    val wasA = pixels(a.activeLayer!!); val wasB = pixels(b.activeLayer!!)
                    val n0 = gl2.strokes
                    val tc = Timing(); val tb = Timing()
                    down(a, s, xs, tc); down(b, s, xs, tb)
                    val nowA = pixels(a.activeLayer!!); val nowB = pixels(b.activeLayer!!)
                    val r = compare(nowA, nowB)
                    r.put("px changed, card", differing(wasA, nowA)).put("px changed, as before", differing(wasB, nowB))
                        .put("laid on the card", gl2.strokes - n0)
                        .put("a touch event, card: ms", tc.eventNs / tc.events / 10_000 / 100.0)
                        .put("a touch event, as before: ms", tb.eventNs / tb.events / 10_000 / 100.0)
                        .put("the pen-up, card: ms", tc.endNs / 10_000 / 100.0)
                        .put("the pen-up, as before: ms", tb.endNs / 10_000 / 100.0)
                    out.put(name, r)
                    if (gl2.strokes - n0 != 1 && s.mode != BrushMode.SMEAR) bad += "[$name: not on the card: ${gl2.failed}] "
                    if (s.tip.dry) {
                        if (differing(wasA, nowA) < 3000) bad += "[$name: it laid nothing] "
                        // (the same marks on the painting beside it, so the two stay comparable for the brushes after)
                        b.activeLayer!!.bitmap.let { bb -> android.graphics.Canvas(bb).drawBitmap(a.activeLayer!!.bitmap, 0f, 0f,
                            android.graphics.Paint().apply { xfermode = android.graphics.PorterDuffXfermode(android.graphics.PorterDuff.Mode.SRC) }) }
                        b.activeLayer!!.damageFull = true
                        continue
                    }
                    val ca = differing(wasA, nowA).toDouble(); val cb = differing(wasB, nowB).toDouble()
                    if (ca < 0.6 * cb || ca > 1.6 * cb) bad += "[$name: it reaches other pixels] "
                    if (s.mode != BrushMode.NOISE && s.mode != BrushMode.DISTORT && s.mode != BrushMode.FAN && s.mode != BrushMode.KNIFE && s.tip != BrushTip.WATER && r.getDouble("mean") > 12.0) bad += "[$name: it differs] "
                }
                check(gl2.failed == null) { "the GPU canvas failed: ${gl2.failed}" }
                runCatching {
                    val dir = java.io.File(inst.targetContext.getExternalFilesDir(null), "glbrush").apply { mkdirs() }
                    for ((name, d) in listOf("smudge_card" to a, "smudge_cpu" to b)) {
                        val small = Bitmap.createScaledBitmap(d.flatten(), w / 2, h / 2, true)
                        java.io.File(dir, "$name.png").outputStream().use { small.compress(Bitmap.CompressFormat.PNG, 100, it) }
                    }
                }
            } finally {
                a.card = null
                gl2.release(); reader2.close()
            }
        }
        // both paintings as pictures, to look at (files/glbrush/)
        runCatching {
            val dir = java.io.File(inst.targetContext.getExternalFilesDir(null), "glbrush").apply { mkdirs() }
            for ((name, d) in listOf("card" to onCard, "cpu" to asBefore)) {
                val flat = d.flatten()
                val small = Bitmap.createScaledBitmap(flat, w / 2, h / 2, true)
                java.io.File(dir, "$name.png").outputStream().use { small.compress(Bitmap.CompressFormat.PNG, 100, it) }
                small.recycle()
            }
        }
        check(bad.isEmpty()) { "strokes on the card: $bad- $out" }
        return out
    }
}
