package com.ovaviewer.app

import android.app.Instrumentation
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.HardwareBuffer
import android.media.ImageReader
import android.net.Uri
import com.ovaviewer.app.paint.BrushSettings
import com.ovaviewer.app.paint.BrushTip
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.gl.GlCanvas
import com.ovaviewer.app.paint.startStroke
import org.json.JSONObject
import java.io.File
import kotlin.math.sin

/**
 * ✏ ✎ ✒ Charcoal, Pencil and Ink looked at: each on a clean sheet with the GPU canvas attached
 * (they are laid on the card alone) - a light and a firm stroke, a small and a big one, the
 * stick's point and its side - saved as files/drymedia/dry.png. Told: each laid on the card,
 * how much it covers, that a firm stroke is darker than a light one, and that undo brings the
 * layer back pixel for pixel.
 * Run: OvaTestRunner (-e check drymedia).
 */
class DryMediaLook(private val inst: Instrumentation) {
    private val w = 1600
    private val h = 1100

    private fun stroke(doc: PaintDoc, s: BrushSettings, y: Float, press0: Float, press1: Float) {
        val layer = doc.activeLayer!!
        doc.snapshot(layer)
        val st = startStroke(doc, layer, s, 0xFF202428.toInt(), 0.08f * w, y, press0, unit = 1f, timeMs = 1000)
        for (i in 1..80) {
            val u = i / 80f
            st.at(1000L + i * 5L, 1f)
            st.moveTo((0.08f + 0.84f * u) * w, y + 35f * sin(u * 9f), press0 + (press1 - press0) * u)
            if (i % 3 == 0) st.flush()
        }
        st.end(); doc.touched()
    }

    private fun ink(b: Bitmap, y0: Int, y1: Int): Long {
        val px = IntArray(w * (y1 - y0))
        b.getPixels(px, 0, w, 0, y0, w, y1 - y0)
        var s = 0L
        for (c in px) s += c ushr 24
        return s / 255
    }

    fun run(): JSONObject {
        val out = JSONObject()
        val source = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888).apply { eraseColor(0xFFE8E2D4.toInt()) }
        val doc = PaintDoc(Uri.parse("ova-sketch://dry-media"), "dry media", source)
        val reader = ImageReader.newInstance(800, 550, PixelFormat.RGBA_8888, 3,
            HardwareBuffer.USAGE_GPU_SAMPLED_IMAGE or HardwareBuffer.USAGE_GPU_COLOR_OUTPUT)
        val gl = GlCanvas()
        var bad = ""
        try {
            gl.attach(reader.surface, 800, 550)
            check(gl.render(doc, 0f, 0f, 800f, 550f, false, true)) { "render failed: ${gl.failed}" }
            doc.card = gl
            val rows = listOf(
                Triple("charcoal 60 px", BrushSettings(tip = BrushTip.CHARCOAL, size = 60f), 0.08f),
                Triple("charcoal 160 px, the stick's side", BrushSettings(tip = BrushTip.CHARCOAL, size = 160f, charcoalStick = 0.9f), 0.22f),
                Triple("charcoal, no dust", BrushSettings(tip = BrushTip.CHARCOAL, size = 90f, charcoalDust = 0f), 0.36f),
                Triple("pencil 14 px", BrushSettings(tip = BrushTip.PENCIL, size = 14f), 0.48f),
                Triple("pencil 60 px, its side, soft", BrushSettings(tip = BrushTip.PENCIL, size = 60f, pencilTilt = 0.9f, pencilHard = 0.1f), 0.58f),
                Triple("ink 10 px", BrushSettings(tip = BrushTip.INK, size = 10f), 0.70f),
                Triple("ink 40 px", BrushSettings(tip = BrushTip.INK, size = 40f), 0.80f),
                Triple("ink 30 px, a dry pen", BrushSettings(tip = BrushTip.INK, size = 30f, inkDry = 0.9f), 0.92f),
            )
            val layer = doc.activeLayer!!
            for ((name, s, yy) in rows) {
                val n0 = gl.strokes
                val before = layer.bitmap.copy(Bitmap.Config.ARGB_8888, false)
                // light at its start, firm at its end
                stroke(doc, s, yy * h, 0.15f, 1f)
                val y0 = ((yy - 0.06f) * h).toInt().coerceAtLeast(0); val y1 = ((yy + 0.06f) * h).toInt().coerceAtMost(h)
                val laid = ink(layer.bitmap, y0, y1) - ink(before, y0, y1)
                // the light half against the firm half (alpha summed)
                fun half(from: Int, to: Int): Long {
                    val px = IntArray((to - from) * (y1 - y0)); layer.bitmap.getPixels(px, 0, to - from, from, y0, to - from, y1 - y0)
                    var s2 = 0L; for (c in px) s2 += c ushr 24; return s2 / 255
                }
                val light = half((0.1f * w).toInt(), (0.45f * w).toInt()); val firm = half((0.55f * w).toInt(), (0.9f * w).toInt())
                out.put(name, JSONObject().put("on the card", gl.strokes - n0).put("laid (px of paint)", laid).put("light half", light).put("firm half", firm))
                if (gl.strokes - n0 != 1) bad += "[$name: not on the card: ${gl.failed}] "
                if (laid < 300) bad += "[$name: laid nothing] "
                if (firm <= light) bad += "[$name: pressing harder lays no more] "
                before.recycle()
            }
            check(gl.failed == null) { "the GPU canvas failed: ${gl.failed}" }
            val dir = File(inst.targetContext.getExternalFilesDir(null), "drymedia").apply { mkdirs() }
            File(dir, "dry.png").outputStream().use { doc.flatten().compress(Bitmap.CompressFormat.PNG, 100, it) }
            // undone: back pixel for pixel
            val kept = layer.bitmap.copy(Bitmap.Config.ARGB_8888, false)
            stroke(doc, BrushSettings(tip = BrushTip.CHARCOAL, size = 100f), 0.5f * h, 0.8f, 0.8f)
            doc.undo()
            val back = layer.bitmap.sameAs(kept)
            out.put("undone: back pixel for pixel", back)
            if (!back) bad += "[undo did not bring the layer back] "
        } finally {
            doc.card = null
            gl.release(); reader.close()
        }
        check(bad.isEmpty()) { "the dry media: $bad- $out" }
        return out
    }
}
