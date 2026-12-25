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
import com.ovaviewer.app.paint.PaintBlend
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.gl.GlCanvas
import com.ovaviewer.app.paint.startStroke
import org.json.JSONObject
import kotlin.math.abs

/**
 * 🎮 The GPU canvas's second stone: the painting **shown** by the card (GlCanvas, what the
 * paint screen puts under its Compose canvas) against the same drawn by the platform - the
 * layers put together (PaintDoc.readComposite) and drawn into the view's rectangle with a
 * Canvas. On a surface of the screen's kind (an ImageReader's: the frame the screen would
 * get, taken as a bitmap): fitted, after a stroke more (only its box is sent up), with a layer
 * hidden, and zoomed in past the surface's edges. They must agree to a few levels inside the
 * picture, and nothing may be drawn outside it. And what a frame takes.
 *
 * Run: OvaTestRunner (-e check glscreen).
 */
class GlScreenCheck(@Suppress("unused") private val inst: Instrumentation) {
    private val w = 2048
    private val h = 1365
    private val sw = 1080
    private val sh = 2000

    private fun paint(doc: PaintDoc, colour: Int, y: Float, size: Float, tip: BrushTip = BrushTip.ROUND) {
        val layer = doc.activeLayer!!
        doc.snapshot(layer)
        val st = startStroke(doc, layer, BrushSettings(tip = tip, size = size, opacity = 0.85f), colour, 0.1f * w, y, 0.8f, unit = 1f, timeMs = 0)
        for (k in 1..60) { st.at(k * 5L, 1f); st.moveTo((0.1f + 0.8f * k / 60f) * w, y + 120f * kotlin.math.sin(k * 0.1f), 0.8f); st.flush() }
        st.end(); doc.touched()
    }

    private fun frame(reader: ImageReader): Bitmap {
        GLES20.glFinish()
        for (i in 0 until 50) {
            val image = reader.acquireLatestImage()
            if (image != null) {
                val hb = image.hardwareBuffer
                val hard = Bitmap.wrapHardwareBuffer(hb!!, null)!!
                val soft = hard.copy(Bitmap.Config.ARGB_8888, false)
                hb.close(); image.close()
                return soft
            }
            Thread.sleep(10)
        }
        throw IllegalStateException("no frame came out of the surface")
    }

    private fun frame2(gl: GlCanvas, doc: PaintDoc, r: RectF, reader: ImageReader): Bitmap {
        check(gl.render(doc, r.left, r.top, r.right, r.bottom, false, true)) { "render failed: ${gl.failed}" }
        return frame(reader)
    }

    private fun compare(doc: PaintDoc, shown: Bitmap, rect: RectF, flatIs: Bitmap? = null): JSONObject {
        val flat = flatIs ?: Bitmap.createBitmap(doc.readComposite(0, 0, w, h, doc.layers.lastIndex), w, h, Bitmap.Config.ARGB_8888)
        val ref = Bitmap.createBitmap(sw, sh, Bitmap.Config.ARGB_8888)
        Canvas(ref).drawBitmap(flat, null, rect, Paint(Paint.FILTER_BITMAP_FLAG))
        val a = IntArray(sw * sh); val b = IntArray(sw * sh)
        shown.getPixels(a, 0, sw, 0, 0, sw, sh); ref.getPixels(b, 0, sw, 0, 0, sw, sh)
        flat.recycle(); ref.recycle()
        var sum = 0L; var n = 0; var worst = 0; var over = 0; var outside = 0
        for (y in 0 until sh) for (x in 0 until sw) {
            val i = y * sw + x
            val inside = x >= rect.left + 2 && x < rect.right - 2 && y >= rect.top + 2 && y < rect.bottom - 2
            val out = x < rect.left - 2 || x >= rect.right + 2 || y < rect.top - 2 || y >= rect.bottom + 2
            if (out) { if ((a[i] ushr 24) != 0) outside++ }
            if (!inside) continue
            var d = 0
            for (s in intArrayOf(0, 8, 16)) d = maxOf(d, abs(((a[i] shr s) and 255) - ((b[i] shr s) and 255)))
            sum += d; n++; if (d > worst) worst = d; if (d > 24) over++
        }
        return JSONObject().put("pixels", n).put("mean", if (n > 0) (sum * 100 / n) / 100.0 else -1.0).put("worst", worst)
            .put("over 24 levels (%)", if (n > 0) (over * 10000L / n) / 100.0 else -1.0).put("drawn outside the picture", outside)
    }

    fun run(): JSONObject {
        val out = JSONObject()
        val source = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        IntArray(w * h) { i -> val x = i % w; val y = i / w; (0xFF shl 24) or ((x * 255 / w) shl 16) or ((y * 255 / h) shl 8) or (128 + 100 * ((x / 128 + y / 128) % 2)) }
            .also { source.setPixels(it, 0, w, 0, 0, w, h) }
        val doc = PaintDoc(Uri.parse("ova-sketch://gl-screen"), "gl screen", source)
        paint(doc, 0xFFD03020.toInt(), 0.3f * h, 260f)
        val mid = doc.addLayer()
        paint(doc, 0xFF2060C0.toInt(), 0.45f * h, 300f, BrushTip.BRISTLES)
        val top = doc.addLayer()
        paint(doc, 0xFFE0C040.toInt(), 0.6f * h, 240f)
        mid.opacity = 0.7f; mid.blend = PaintBlend.MULTIPLY; top.opacity = 0.55f; top.blend = PaintBlend.SCREEN

        val reader = ImageReader.newInstance(sw, sh, PixelFormat.RGBA_8888, 3,
            HardwareBuffer.USAGE_GPU_SAMPLED_IMAGE or HardwareBuffer.USAGE_GPU_COLOR_OUTPUT)
        val gl = GlCanvas()
        var bad = ""
        try {
            gl.attach(reader.surface, sw, sh)
            check(gl.ready) { "the GPU canvas did not start: ${gl.failed}" }
            out.put("renderer", gl.renderer)
            // fitted to the surface's width, as the paint screen fits it
            val k = sw.toFloat() / w
            val fit = RectF(0f, 300f, sw.toFloat(), 300f + h * k)

            fun shown(name: String, rect: RectF, nearest: Boolean = false, limit: Double = 3.0) {
                check(gl.render(doc, rect.left, rect.top, rect.right, rect.bottom, nearest, true)) { "render failed: ${gl.failed}" }
                val f = frame(reader)
                val r = compare(doc, f, rect)
                f.recycle()
                out.put(name, r)
                if (r.getDouble("mean") > limit || r.getDouble("over 24 levels (%)") > 3.0 || r.getInt("drawn outside the picture") > 0) bad += "[$name] "
            }
            shown("fitted", fit)
            // a stroke more: only its box goes up
            doc.active = doc.layers.indexOf(mid)
            paint(doc, 0xFF30A050.toInt(), 0.75f * h, 200f)
            shown("after a stroke more", fit)
            top.visible = false
            shown("a layer hidden", fit)
            top.visible = true
            doc.undo()
            shown("the stroke undone", fit)
            // zoomed in three times, the picture's middle on the surface (its edges far outside)
            val z = 3f
            val zoom = RectF(sw / 2f - w * z / 2f, sh / 2f - h * z / 2f, sw / 2f + w * z / 2f, sh / 2f + h * z / 2f)
            shown("zoomed in 3x", zoom, nearest = false, limit = 3.0)
            // what a frame takes: a box of a layer changed, sent up, put together, shown
            val canvas = Canvas(mid.bitmap)
            val p = Paint().apply { color = 0x8040C080.toInt() }
            val us = LongArray(30)
            for (i in us.indices) {
                canvas.drawCircle(800f, 550f, 100f + i, p)
                mid.damage(600, 350, 1000, 750)
                val t = SystemClock.elapsedRealtimeNanos()
                gl.render(doc, fit.left, fit.top, fit.right, fit.bottom, false, true)
                us[i] = (SystemClock.elapsedRealtimeNanos() - t) / 1000
                reader.acquireLatestImage()?.close()
            }
            us.sort()
            out.put("a frame after a 400 x 400 box changed: ms (median)", us[us.size / 2] / 10 / 100.0)
            out.put("... worst of 30", us.last() / 10 / 100.0)
            shown("after those frames", fit)
            // 🧵 the canvas's tooth, put on by the card as the layers are put together: against the
            // layer's paint with the tooth worked into its pixels (RealPaint.toothed) over the picture
            com.ovaviewer.app.paint.RealPaint.setCanvasForBench(inst.targetContext, "linen", true, 80)
            try {
                val src2 = source.copy(Bitmap.Config.ARGB_8888, true)
                val one = PaintDoc(Uri.parse("ova-sketch://gl-tooth"), "gl tooth", src2)
                for (i in 0..3) {
                    val l = one.activeLayer!!
                    val st = startStroke(one, l, BrushSettings(tip = BrushTip.ROUND, size = 320f, opacity = 0.45f), 0xFF203040.toInt(), 0.1f * w, (0.2f + 0.2f * i) * h, 0.8f, unit = 1f, timeMs = 0)
                    for (k in 1..40) { st.at(k * 5L, 1f); st.moveTo((0.1f + 0.8f * k / 40f) * w, (0.2f + 0.2f * i) * h, 0.8f); st.flush() }
                    st.end(); one.touched()
                }
                val flat = one.source.copy(Bitmap.Config.ARGB_8888, true)
                val toothed = com.ovaviewer.app.paint.RealPaint.toothed(one.activeLayer!!.bitmap)
                Canvas(flat).drawBitmap(toothed, 0f, 0f, null)
                val plain = one.source.copy(Bitmap.Config.ARGB_8888, true)
                Canvas(plain).drawBitmap(one.activeLayer!!.bitmap, 0f, 0f, null)
                check(gl.render(one, fit.left, fit.top, fit.right, fit.bottom, false, true)) { "render failed: ${gl.failed}" }
                val f = frame(reader)
                val withTooth = compare(one, f, fit, flat)
                val f2 = frame2(gl, one, fit, reader)
                val againstPlain = compare(one, f2, fit, plain)
                f.recycle(); f2.recycle()
                out.put("the canvas's tooth, card against the platform", withTooth)
                out.put("... and what the tooth changes (against the paint without it): mean", againstPlain.getDouble("mean"))
                if (withTooth.getDouble("mean") > 3.0 || withTooth.getDouble("over 24 levels (%)") > 3.0) bad += "[the tooth] "
                if (againstPlain.getDouble("mean") < withTooth.getDouble("mean") * 2) bad += "[the tooth changes nothing] "
            } finally {
                com.ovaviewer.app.paint.RealPaint.setCanvasForBench(inst.targetContext, "", true, 55)
            }
            // ⛰ impasto lit by the card (GlLight) against the CPU's light (Impasto.lit) over the picture
            run {
                val three = PaintDoc(Uri.parse("ova-sketch://gl-light"), "gl light", source.copy(Bitmap.Config.ARGB_8888, true))
                val l = three.activeLayer!!
                fun lay(tip: BrushTip, size: Float, colour: Int, y: Float, op: Float) {
                    val st = startStroke(three, l, BrushSettings(tip = tip, size = size, opacity = op), colour, 0.1f * w, y, 0.8f, unit = 1f, timeMs = 0)
                    for (k in 1..50) { st.at(k * 5L, 1f); st.moveTo((0.1f + 0.8f * k / 50f) * w, y + 90f * kotlin.math.sin(k * 0.15f), 0.8f); st.flush() }
                    st.end(); three.touched()
                }
                lay(BrushTip.BRISTLES, 260f, 0xFFC03828.toInt(), 0.3f * h, 0.9f)
                lay(BrushTip.ROUND, 240f, 0xFF2858B0.toInt(), 0.55f * h, 0.8f)
                lay(BrushTip.BRISTLES, 200f, 0xFFE0C040.toInt(), 0.75f * h, 0.9f)
                l.impasto = true; l.impastoDepth = 0.6f; l.impastoGloss = 0.4f
                val lights = gl.lights(three)
                out.put("the card lights impasto", lights)
                if (lights) {
                    gl.render(three, fit.left, fit.top, fit.right, fit.bottom, false, true); GLES20.glFinish()     // (the shaders made)
                    l.impastoDepth = 0.61f
                    val t0 = SystemClock.elapsedRealtimeNanos()
                    gl.render(three, fit.left, fit.top, fit.right, fit.bottom, false, true); GLES20.glFinish()
                    out.put("impasto, the whole layer lit again (a setting changed) and shown: ms", (SystemClock.elapsedRealtimeNanos() - t0) / 100_000 / 10.0)
                    l.impastoDepth = 0.6f
                    val f = frame2(gl, three, fit, reader)
                    val flat = three.source.copy(Bitmap.Config.ARGB_8888, true)
                    val cpu = com.ovaviewer.app.paint.Impasto.lit(l)
                    Canvas(flat).drawBitmap(cpu, 0f, 0f, null)
                    val plain = three.source.copy(Bitmap.Config.ARGB_8888, true)
                    Canvas(plain).drawBitmap(l.bitmap, 0f, 0f, null)
                    val lit = compare(three, f, fit, flat)
                    val f2 = frame2(gl, three, fit, reader)
                    val unlit = compare(three, f2, fit, plain)
                    f.recycle(); f2.recycle()
                    out.put("impasto, card against the CPU's light", lit)
                    out.put("... and what the light changes (against the paint unlit): mean", unlit.getDouble("mean"))
                    if (lit.getDouble("mean") > 3.0 || lit.getDouble("over 24 levels (%)") > 4.0) bad += "[impasto's light] "
                    if (unlit.getDouble("mean") < lit.getDouble("mean") * 1.5) bad += "[the light changes nothing] "
                    // a stroke more: its box alone lit again
                    lay(BrushTip.BRISTLES, 180f, 0xFF30A050.toInt(), 0.42f * h, 0.9f)
                    // (as a touch event leaves it: a brush-sized box changed)
                    l.damage(700, 500, 960, 760)
                    android.graphics.Canvas(l.bitmap).drawCircle(830f, 630f, 100f, android.graphics.Paint().apply { color = 0xFF30A050.toInt() })
                    l.damage(700, 500, 960, 760)
                    val t1 = SystemClock.elapsedRealtimeNanos()
                    gl.render(three, fit.left, fit.top, fit.right, fit.bottom, false, true); GLES20.glFinish()
                    out.put("impasto, a 260 px box changed, lit again and shown: ms", (SystemClock.elapsedRealtimeNanos() - t1) / 100_000 / 10.0)
                    val f3 = frame2(gl, three, fit, reader)
                    val flat3 = three.source.copy(Bitmap.Config.ARGB_8888, true)
                    Canvas(flat3).drawBitmap(com.ovaviewer.app.paint.Impasto.lit(l), 0f, 0f, null)
                    val after = compare(three, f3, fit, flat3)
                    f3.recycle()
                    out.put("impasto after a stroke more, card against the CPU's light", after)
                    if (after.getDouble("mean") > 3.0 || after.getDouble("over 24 levels (%)") > 4.0) bad += "[impasto's light after a stroke] "
                }
            }
        } finally {
            gl.release()
            reader.close()
        }
        check(bad.isEmpty()) { "the card shows these differently: $bad- $out" }
        return out
    }
}
