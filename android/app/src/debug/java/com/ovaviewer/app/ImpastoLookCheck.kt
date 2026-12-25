package com.ovaviewer.app

import android.app.Instrumentation
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.PixelFormat
import android.graphics.RectF
import android.hardware.HardwareBuffer
import android.media.ImageReader
import android.net.Uri
import android.opengl.GLES20
import android.os.SystemClock
import com.ovaviewer.app.paint.BrushSettings
import com.ovaviewer.app.paint.BrushTip
import com.ovaviewer.app.paint.Impasto
import com.ovaviewer.app.paint.ImpastoLook
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.RealPaint
import com.ovaviewer.app.paint.gl.GlCanvas
import com.ovaviewer.app.paint.startStroke
import org.json.JSONObject
import kotlin.math.abs

/**
 * ⛰ The desktop's impasto look on the phone: an impasto layer on a canvas (weave and tooth on),
 * Thick oil, strokes laid on the card - bristles with Colour jitter every speck (their fine
 * streaks), a loaded round brush, a thin glaze. Shown by the card (GlLight) and, the canvas's
 * weave laid over it as the screen lays it, written out as pictures to look at
 * (files/impasto_look_*.png); the card's light against the CPU's (Impasto.lit) as glscreen
 * compares them. Nothing is tapped, nothing taken from the screen.
 *
 * Run: OvaTestRunner (-e check impastolook).
 */
class ImpastoLookCheck(private val inst: Instrumentation) {
    private val w = 1600
    private val h = 1100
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

    private fun mean(a: Bitmap, b: Bitmap, rect: RectF): JSONObject {
        val pa = IntArray(sw * sh); val pb = IntArray(sw * sh)
        a.getPixels(pa, 0, sw, 0, 0, sw, sh); b.getPixels(pb, 0, sw, 0, 0, sw, sh)
        var sum = 0L; var n = 0; var over = 0
        for (y in rect.top.toInt() + 2 until rect.bottom.toInt() - 2) for (x in rect.left.toInt() + 2 until rect.right.toInt() - 2) {
            if (x < 0 || y < 0 || x >= sw || y >= sh) continue
            val i = y * sw + x
            var d = 0
            for (s in intArrayOf(0, 8, 16)) d = maxOf(d, abs(((pa[i] shr s) and 255) - ((pb[i] shr s) and 255)))
            sum += d; n++; if (d > 24) over++
        }
        return JSONObject().put("mean", if (n > 0) (sum * 100 / n) / 100.0 else -1.0)
            .put("over 24 levels (%)", if (n > 0) (over * 10000L / n) / 100.0 else -1.0)
    }

    private fun save(b: Bitmap, name: String): String {
        val f = java.io.File(inst.targetContext.filesDir, "impasto_look_$name.png")
        f.outputStream().use { b.compress(Bitmap.CompressFormat.PNG, 100, it) }
        return f.path
    }

    fun run(): JSONObject {
        val out = JSONObject()
        RealPaint.setCanvasForBench(inst.targetContext, "canvas", true, 55)
        val source = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888).also { it.eraseColor(0xFF8A7A5C.toInt()) }
        val doc = PaintDoc(Uri.parse("ova-sketch://impasto-look"), "impasto look", source)
        val reader = ImageReader.newInstance(sw, sh, PixelFormat.RGBA_8888, 3,
            HardwareBuffer.USAGE_GPU_SAMPLED_IMAGE or HardwareBuffer.USAGE_GPU_COLOR_OUTPUT)
        val gl = GlCanvas()
        var bad = ""
        try {
            gl.attach(reader.surface, sw, sh)
            check(gl.ready) { "the GPU canvas did not start: ${gl.failed}" }
            out.put("renderer", gl.renderer)
            val k = sw.toFloat() / w
            val fit = RectF(0f, 200f, sw.toFloat(), 200f + h * k)
            // (Cover gives back what the weave takes as the screen shows it: here as a file has it, 1:1)
            RealPaint.shownAmount = RealPaint.amountAt(w, h, 1f)
            val l = doc.activeLayer!!
            l.impasto = true
            l.setLook(ImpastoLook.THICK_OIL)
            check(gl.render(doc, fit.left, fit.top, fit.right, fit.bottom, false, true)) { "render failed: ${gl.failed}" }
            frame(reader).recycle()
            val lights = gl.lights(doc)
            out.put("the card lights impasto", lights)
            if (!lights) return out.put("check", "FAIL: the card does not light impasto here")
            doc.card = gl

            fun lay(s: BrushSettings, colour: Int, pts: List<Pair<Float, Float>>, pressure: Float = 0.9f) {
                doc.snapshot(l)
                val (x0, y0) = pts[0]
                val st = startStroke(doc, l, s, colour, x0 * w, y0 * h, pressure, unit = 1f, timeMs = 0)
                var t = 0L
                for (i in 1 until pts.size) {
                    val (ax, ay) = pts[i - 1]; val (bx, by) = pts[i]
                    for (j in 1..24) {
                        val u = j / 24f
                        t += 5; st.at(t, 1f); st.moveTo((ax + (bx - ax) * u) * w, (ay + (by - ay) * u) * h, pressure)
                        if (j % 4 == 0) st.flush()
                    }
                }
                st.end(); doc.touched()
            }
            val jitter = BrushSettings(tip = BrushTip.BRISTLES, size = 150f, wet = 0.6f, hueJitter = 0.0f, satJitter = 0.14f, valJitter = 0.19f)
            val n0 = gl.strokes
            lay(jitter, 0xFFD99999.toInt(), listOf(0.10f to 0.20f, 0.12f to 0.80f))
            lay(jitter, 0xFFD99999.toInt(), listOf(0.18f to 0.18f, 0.21f to 0.82f))
            lay(jitter, 0xFFD99999.toInt(), listOf(0.05f to 0.50f, 0.32f to 0.46f))
            lay(BrushSettings(tip = BrushTip.BRISTLES, size = 170f), 0xFF7F8494.toInt(), listOf(0.40f to 0.25f, 0.60f to 0.30f, 0.42f to 0.38f, 0.62f to 0.45f))
            lay(BrushSettings(tip = BrushTip.ROUND, size = 120f, opacity = 1f), 0xFFB04A28.toInt(), listOf(0.70f to 0.20f, 0.90f to 0.40f, 0.72f to 0.60f))
            lay(BrushSettings(tip = BrushTip.ROUND, size = 110f, opacity = 0.3f), 0xFFE8E0E4.toInt(), listOf(0.40f to 0.75f, 0.90f to 0.80f))
            out.put("strokes laid on the card", gl.strokes - n0)
            if (gl.strokes - n0 != 6) bad += "[not all on the card] "

            fun shown(rect: RectF, name: String): Bitmap {
                val t0 = SystemClock.elapsedRealtimeNanos()
                check(gl.render(doc, rect.left, rect.top, rect.right, rect.bottom, false, true)) { "render failed: ${gl.failed}" }
                val f = frame(reader)
                out.put("$name: render ms", (SystemClock.elapsedRealtimeNanos() - t0) / 100_000 / 10.0)
                return f
            }
            // the whole layer lit again (a setting changed): what a slider costs
            l.impastoShadow = 0.61f
            val fitted = shown(fit, "fitted, all lit again")
            // as the screen shows it: the canvas's weave laid over (Compose does that over the card)
            val seen = fitted.copy(Bitmap.Config.ARGB_8888, true)
            RealPaint.drawCanvas(Canvas(seen), fit, w, h)
            out.put("fitted", save(seen, "fitted"))
            // zoomed in 3x on the jittered bristles and the round stroke's edge
            val z = RectF(-0.05f * w * 3f * k, -0.10f * h * 3f * k + 200f, -0.05f * w * 3f * k + w * 3f * k, -0.10f * h * 3f * k + 200f + h * 3f * k)
            val zf = shown(z, "zoomed")
            val zs = zf.copy(Bitmap.Config.ARGB_8888, true)
            RealPaint.drawCanvas(Canvas(zs), z, w, h)
            out.put("zoomed", save(zs, "zoomed"))
            zf.recycle(); zs.recycle()

            // the card's light against the CPU's (as glscreen): the CPU lit layer over the picture, fitted
            val flat = source.copy(Bitmap.Config.ARGB_8888, true)
            Canvas(flat).drawBitmap(Impasto.lit(l), 0f, 0f, null)
            val ref = Bitmap.createBitmap(sw, sh, Bitmap.Config.ARGB_8888)
            Canvas(ref).drawBitmap(flat, null, fit, Paint(Paint.FILTER_BITMAP_FLAG))
            val vs = mean(fitted, ref, fit)
            out.put("card against the CPU's light", vs)
            out.put("cpu", save(ref, "cpu"))
            if (vs.getDouble("mean") > 3.0 || vs.getDouble("over 24 levels (%)") > 4.0) bad += "[card and CPU differ] "
            // the paint unlit, for comparison
            val plain = source.copy(Bitmap.Config.ARGB_8888, true)
            Canvas(plain).drawBitmap(RealPaint.toothed(l.bitmap), 0f, 0f, null)
            val pref = Bitmap.createBitmap(sw, sh, Bitmap.Config.ARGB_8888)
            Canvas(pref).drawBitmap(plain, null, fit, Paint(Paint.FILTER_BITMAP_FLAG))
            RealPaint.drawCanvas(Canvas(pref), fit, w, h)
            out.put("unlit", save(pref, "unlit"))
            fitted.recycle(); seen.recycle(); flat.recycle(); ref.recycle(); plain.recycle(); pref.recycle()

            // 🖌 Colour jitter every speck on bristles: fine streaks inside each hair. Wide hairs on a
            // plain layer, the same stroke with Each dab (one colour a hair): the colour should change
            // across a hair far more often with fine streaks
            fun across(each: com.ovaviewer.app.paint.JitterEach): Double {
                val d2 = PaintDoc(Uri.parse("ova-sketch://streaks"), "streaks", Bitmap.createBitmap(800, 600, Bitmap.Config.ARGB_8888))
                d2.card = gl
                val l2 = d2.activeLayer!!
                val s = BrushSettings(tip = BrushTip.BRISTLES, size = 400f, hairs = 24, hairWidth = 0.06f,
                    satJitter = 0.3f, valJitter = 0.3f, jitterEach = each)
                d2.snapshot(l2)
                val st = startStroke(d2, l2, s, 0xFFB06070.toInt(), 400f, 40f, 1f, unit = 1f, timeMs = 0)
                for (j in 1..40) { st.at(j * 5L, 1f); st.moveTo(400f, 40f + j * 13f, 1f); if (j % 4 == 0) st.flush() }
                st.end()
                d2.card = null
                // along a row across the stroke: how often the colour jumps between neighbours where both have paint
                val row = IntArray(800); l2.bitmap.getPixels(row, 0, 800, 0, 300, 800, 1)
                var jumps = 0; var pairs = 0
                for (x in 1 until 800) {
                    val a = row[x - 1]; val b = row[x]
                    if ((a ushr 24) < 250 || (b ushr 24) < 250) continue
                    pairs++
                    var d = 0
                    for (sh in intArrayOf(0, 8, 16)) d = maxOf(d, abs(((a shr sh) and 255) - ((b shr sh) and 255)))
                    if (d > 12) jumps++
                }
                if (each == com.ovaviewer.app.paint.JitterEach.PARTICLE) save(l2.bitmap, "streaks")
                return if (pairs > 0) (jumps * 1000L / pairs) / 10.0 else -1.0
            }
            val fine = across(com.ovaviewer.app.paint.JitterEach.PARTICLE)
            val coarse = across(com.ovaviewer.app.paint.JitterEach.DAB)
            out.put("bristles, colour changes across the hairs (% of neighbours): every speck", fine).put("... each dab", coarse)
            if (fine < coarse * 2) bad += "[no fine streaks in the hairs] "
        } finally {
            doc.card = null
            gl.release()
            reader.close()
            RealPaint.setCanvasForBench(inst.targetContext, "", true, 55)
            RealPaint.shownAmount = 1f
        }
        return out.put("check", if (bad.isEmpty()) "PASS" else "FAIL: $bad")
    }
}
