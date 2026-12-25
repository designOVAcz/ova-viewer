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
import com.ovaviewer.app.paint.ImpastoLook
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.RealPaint
import com.ovaviewer.app.paint.gl.GlCanvas
import com.ovaviewer.app.paint.startStroke
import org.json.JSONObject
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

/**
 * 🌀 What Mix does on the phone: a blue band beside a yellow one (Paint, Round), then each
 * mixing tool worked back and forth across where they meet - on a plain layer and on an
 * impasto one, on the GPU canvas. Mixed like paint, blue and yellow make green; like light,
 * grey. Counted: the pixels the tool changed, how many of those are green, how many grey.
 * Pictures: files/mix_<tool>_<layer>.png. Nothing tapped, nothing taken from the screen.
 *
 * Run: OvaTestRunner (-e check mix).
 */
class MixCheck(private val inst: Instrumentation) {
    private val w = 900
    private val h = 600
    private val sw = 1080
    private val sh = 1600
    private val blue = 0xFF2040E0.toInt()
    private val yellow = 0xFFF0D020.toInt()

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

    private fun tipFile(): String {
        // a texture tip of its own: blotches (as a library tip would be)
        val f = java.io.File(inst.targetContext.cacheDir, "mixcheck_tip.png")
        val n = 128
        val b = Bitmap.createBitmap(n, n, Bitmap.Config.ARGB_8888)
        val rnd = java.util.Random(7)
        val px = IntArray(n * n)
        for (y in 0 until n) for (x in 0 until n) {
            val dx = (x - n / 2f) / (n / 2f); val dy = (y - n / 2f) / (n / 2f)
            val r = dx * dx + dy * dy
            val a = if (r > 1f) 0 else (255 * (1f - r) * (0.55f + 0.45f * rnd.nextFloat())).toInt()
            px[y * n + x] = (a shl 24) or 0xFFFFFF
        }
        b.setPixels(px, 0, n, 0, 0, n, n)
        f.outputStream().use { b.compress(Bitmap.CompressFormat.PNG, 100, it) }
        return f.path
    }

    private fun scene(name: String, tool: BrushSettings, impasto: Boolean, out: JSONObject) {
        val source = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888).also { it.eraseColor(0xFFE8E4DC.toInt()) }
        val doc = PaintDoc(Uri.parse("ova-sketch://mix-$name"), "mix", source)
        val reader = ImageReader.newInstance(sw, sh, PixelFormat.RGBA_8888, 3,
            HardwareBuffer.USAGE_GPU_SAMPLED_IMAGE or HardwareBuffer.USAGE_GPU_COLOR_OUTPUT)
        val gl = GlCanvas()
        val tag = name + "_" + (if (impasto) "impasto" else "plain")
        val r = JSONObject()
        try {
            gl.attach(reader.surface, sw, sh)
            check(gl.ready) { "the GPU canvas did not start: ${gl.failed}" }
            val k = sw.toFloat() / w
            val fit = RectF(0f, 0f, sw.toFloat(), h * k)
            val l = doc.activeLayer!!
            if (impasto) { l.impasto = true; l.setLook(ImpastoLook.THICK_OIL) }
            check(gl.render(doc, fit.left, fit.top, fit.right, fit.bottom, false, true)) { "render failed: ${gl.failed}" }
            frame(reader).recycle()
            doc.card = gl

            fun lay(s: BrushSettings, colour: Int, pts: List<Pair<Float, Float>>, steps: Int = 40) {
                doc.snapshot(l)
                val (x0, y0) = pts[0]
                val st = startStroke(doc, l, s, colour, x0 * w, y0 * h, 0.85f, unit = 1f, timeMs = 0)
                var t = 0L
                for (i in 1 until pts.size) {
                    val (ax, ay) = pts[i - 1]; val (bx, by) = pts[i]
                    for (j in 1..steps) {
                        val u = j / steps.toFloat()
                        t += 5; st.at(t, 1f); st.moveTo((ax + (bx - ax) * u) * w, (ay + (by - ay) * u) * h, 0.85f)
                        if (j % 4 == 0) st.flush()
                    }
                }
                st.end(); doc.touched()
            }
            val band = BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.PAINT, size = 300f, opacity = 1f, move = 0f)
            lay(band, blue, listOf(0.33f to 0.1f, 0.33f to 0.9f))
            lay(band, yellow, listOf(0.67f to 0.1f, 0.67f to 0.9f))
            val before = l.bitmap.copy(Bitmap.Config.ARGB_8888, false)
            // back and forth across where they meet, down the bands
            val zig = (0..8).map { i -> (if (i % 2 == 0) 0.30f else 0.70f) to (0.25f + 0.5f * i / 8f) }
            val n0 = gl.strokes
            lay(tool, 0xFFFFFFFF.toInt(), zig, steps = 24)
            r.put("strokes on the card", gl.strokes - n0)
            val after = l.bitmap.copy(Bitmap.Config.ARGB_8888, false)
            val pa = IntArray(w * h); val pb = IntArray(w * h)
            after.getPixels(pa, 0, w, 0, 0, w, h); before.getPixels(pb, 0, w, 0, 0, w, h)
            var changed = 0; var green = 0; var grey = 0; var sr = 0L; var sg = 0L; var sb = 0L
            for (i in pa.indices) {
                val a = pa[i]; val b = pb[i]
                var d = 0
                for (s in intArrayOf(0, 8, 16)) d = max(d, abs(((a shr s) and 255) - ((b shr s) and 255)))
                if (d <= 16) continue
                changed++
                val rr = (a shr 16) and 255; val gg = (a shr 8) and 255; val bb = a and 255
                // only what is a mix of the two (not the bare canvas pulled in, not either band as it was)
                if (gg > rr + 15 && gg > bb + 15) green++
                else if (max(rr, max(gg, bb)) - min(rr, min(gg, bb)) < 40) grey++
                sr += rr; sg += gg; sb += bb
            }
            r.put("px changed", changed).put("... green", green).put("... grey", grey)
            if (changed > 0) r.put("mean changed colour", String.format("#%02X%02X%02X", sr / changed, sg / changed, sb / changed))
            check(gl.render(doc, fit.left, fit.top, fit.right, fit.bottom, false, true)) { "render failed: ${gl.failed}" }
            val shown = frame(reader)
            val f = java.io.File(inst.targetContext.filesDir, "mix_$tag.png")
            f.outputStream().use { shown.compress(Bitmap.CompressFormat.PNG, 100, it) }
            shown.recycle()
            r.put("failed", gl.failed ?: "")
        } catch (t: Throwable) {
            r.put("error", t.toString())
        } finally {
            gl.release()
            reader.close()
        }
        out.put(tag, r)
    }

    fun run(): JSONObject {
        val out = JSONObject()
        RealPaint.setCanvasForBench(inst.targetContext, "canvas", true, 55)
        val tip = tipFile()
        val tools = listOf(
            "mix" to BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.BLEND, size = 120f, strength = 0.8f),
            "bristlemix" to BrushSettings(tip = BrushTip.BRISTLES, mode = BrushMode.BLEND, size = 120f, strength = 0.8f, wet = 0.5f),
            "texturemix" to BrushSettings(tip = BrushTip.TEXTURE, mode = BrushMode.BLEND, size = 120f, strength = 0.8f, texture = tip, wet = 0.5f),
            "oilmix" to BrushSettings(tip = BrushTip.OIL, mode = BrushMode.BLEND, size = 120f, strength = 0.8f),
            "smudge" to BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.SMUDGE, size = 120f, strength = 0.8f),
            "oilwet" to BrushSettings(tip = BrushTip.OIL, mode = BrushMode.PAINT, size = 120f, opacity = 0.0f, oilWet = 1f),
        )
        for ((name, s) in tools) for (imp in listOf(false, true)) scene(name, s, imp, out)
        return out.put("check", "INFO")
    }
}
