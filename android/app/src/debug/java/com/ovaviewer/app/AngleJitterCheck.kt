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
import com.ovaviewer.app.paint.gl.GlCanvas
import com.ovaviewer.app.paint.startStroke
import org.json.JSONObject

/**
 * 🔄 Texture tip, Angle jitter: a lopsided tip (a comma: a blob with a tail) stamped along a
 * stroke with Spacing 120 % (each stamp on its own), at Angle ± 0 and 90, on the GPU canvas
 * and off it. At 0 every stamp is the same picture at the same turn; with the jitter the stamps
 * must differ from each other. Measured: how many stamps (of 8 in the middle) differ from the
 * first one by more than a few % of their pixels. Pictures: files/anglejitter_<deg>_<card|cpu>.png.
 *
 * Run: OvaTestRunner (-e check anglejitter).
 */
class AngleJitterCheck(private val inst: Instrumentation) {
    private val w = 1200
    private val h = 400
    private val sw = 1080
    private val sh = 1600
    private val size = 90f
    private val gap = 1.2f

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
        val f = java.io.File(inst.targetContext.cacheDir, "anglejitter_tip.png")
        val n = 128
        val px = IntArray(n * n)
        for (y in 0 until n) for (x in 0 until n) {
            // a blob on the left, a tail thinning to the right and down: no symmetry
            val bx = (x - 40f) / 30f; val by = (y - 50f) / 30f
            val blob = bx * bx + by * by < 1f
            val t = (x - 40f) / 80f
            val tail = t in 0f..1f && kotlin.math.abs(y - (50f + 50f * t * t)) < 14f * (1f - t)
            px[y * n + x] = if (blob || tail) 0xFFFFFFFF.toInt() else 0x00FFFFFF
        }
        Bitmap.createBitmap(px, n, n, Bitmap.Config.ARGB_8888).let { b ->
            f.outputStream().use { b.compress(Bitmap.CompressFormat.PNG, 100, it) }
        }
        return f.path
    }

    private fun scene(deg: Float, onCard: Boolean, tip: String, out: JSONObject): Int {
        val doc = PaintDoc(Uri.parse("ova-sketch://anglejitter-$deg-$onCard"), "angle",
            Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888).also { it.eraseColor(0xFFF4F4F4.toInt()) })
        val reader = ImageReader.newInstance(sw, sh, PixelFormat.RGBA_8888, 3,
            HardwareBuffer.USAGE_GPU_SAMPLED_IMAGE or HardwareBuffer.USAGE_GPU_COLOR_OUTPUT)
        val gl = GlCanvas()
        val tag = "${deg.toInt()}_${if (onCard) "card" else "cpu"}"
        val r = JSONObject()
        var differ = -1
        try {
            gl.attach(reader.surface, sw, sh)
            check(gl.ready) { "the GPU canvas did not start: ${gl.failed}" }
            val k = sw.toFloat() / w
            val fit = RectF(0f, 0f, sw.toFloat(), h * k)
            check(gl.render(doc, fit.left, fit.top, fit.right, fit.bottom, false, true)) { "render failed: ${gl.failed}" }
            frame(reader).recycle()
            doc.card = if (onCard) gl else null
            val l = doc.activeLayer!!
            val s = BrushSettings(tip = BrushTip.TEXTURE, texture = tip, mode = BrushMode.PAINT, size = size,
                opacity = 1f, spacing = gap, angleJitter = deg)
            doc.snapshot(l)
            val y = h / 2f
            val st = startStroke(doc, l, s, 0xFF203060.toInt(), 60f, y, 1f, unit = 1f, timeMs = 0)
            var t = 0L
            for (j in 1..200) { t += 5; st.at(t, 1f); st.moveTo(60f + (w - 120f) * j / 200f, y, 1f); if (j % 4 == 0) st.flush() }
            st.end(); doc.touched()
            val px = IntArray(w * h).also { l.bitmap.getPixels(it, 0, w, 0, 0, w, h) }
            // each stamp's turn: the direction from its middle to its farthest covered pixel (the
            // comma's tail tip) - found in its own cell, so a stamp a few px off its cell does not count
            val cell = (size * gap).toInt()
            fun turn(c: Int): Double? {
                val x0 = 60 + c * cell - cell / 2; val y0 = (y - cell / 2).toInt()
                var sx = 0.0; var sy = 0.0; var n = 0
                for (j in 0 until cell) for (i in 0 until cell) {
                    val x = x0 + i; val yy = y0 + j
                    if (x in 0 until w && yy in 0 until h && (px[yy * w + x] ushr 24) > 128) { sx += x; sy += yy; n++ }
                }
                if (n < 20) return null
                val mx = sx / n; val my = sy / n
                var best = -1.0; var ang = 0.0
                for (j in 0 until cell) for (i in 0 until cell) {
                    val x = x0 + i; val yy = y0 + j
                    if (x in 0 until w && yy in 0 until h && (px[yy * w + x] ushr 24) > 128) {
                        val dd = (x - mx) * (x - mx) + (yy - my) * (yy - my)
                        if (dd > best) { best = dd; ang = Math.toDegrees(kotlin.math.atan2(yy - my, x - mx)) }
                    }
                }
                return ang
            }
            val first = turn(2)
            differ = 0
            for (c in 3..10) {
                val a = turn(c) ?: continue
                if (first == null) continue
                var dA = kotlin.math.abs(a - first) % 360.0; if (dA > 180) dA = 360 - dA
                if (dA > 12) differ++
            }
            r.put("stamps differing from the first (of 8)", differ).put("strokes on the card", gl.strokes)
            check(gl.render(doc, fit.left, fit.top, fit.right, fit.bottom, false, true)) { "render failed: ${gl.failed}" }
            val shown = frame(reader)
            java.io.File(inst.targetContext.filesDir, "anglejitter_$tag.png").outputStream().use { shown.compress(Bitmap.CompressFormat.PNG, 100, it) }
            shown.recycle()
            r.put("failed", gl.failed ?: "")
        } catch (e: Throwable) {
            r.put("error", e.toString())
        } finally {
            gl.release()
            reader.close()
        }
        out.put(tag, r)
        return differ
    }

    fun run(): JSONObject {
        val out = JSONObject()
        val tip = tipFile()
        var bad = ""
        for (card in listOf(true, false)) {
            val none = scene(0f, card, tip, out)
            val some = scene(90f, card, tip, out)
            val where = if (card) "card" else "cpu"
            if (none != 0) bad += "[$where: at 0 the stamps differ ($none)] "
            if (some < 5) bad += "[$where: at 90 only $some of 8 stamps differ] "
        }
        return out.put("check", if (bad.isEmpty()) "PASS" else "FAIL: $bad")
    }
}
