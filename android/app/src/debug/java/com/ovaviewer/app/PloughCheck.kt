package com.ovaviewer.app

import android.app.Instrumentation
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.graphics.RectF
import android.hardware.HardwareBuffer
import android.media.ImageReader
import android.net.Uri
import android.opengl.GLES20
import com.ovaviewer.app.paint.BrushSettings
import com.ovaviewer.app.paint.BrushTip
import com.ovaviewer.app.paint.gl.GlPlough
import com.ovaviewer.app.paint.ImpastoLook
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.RealPaint
import com.ovaviewer.app.paint.gl.GlCanvas
import com.ovaviewer.app.paint.startStroke
import org.json.JSONObject
import kotlin.math.abs

/**
 * ⛰ The push on the phone (gl/GlPlough): an impasto layer, a thick pink stroke, then a blue
 * Oil stroke and a bristle stroke pushed up through it with Move - and the same with Move 0.
 * The paint pushed must land outside the blue strokes (past their fronts and sides), not be
 * lost or made; the pictures (files/plough_*.png) to look at. Nothing tapped, nothing taken
 * from the screen.
 *
 * Run: OvaTestRunner (-e check plough).
 */
class PloughCheck(private val inst: Instrumentation) {
    private val w = 1200
    private val h = 1400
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

    private fun save(b: Bitmap, name: String): String {
        val f = java.io.File(inst.targetContext.filesDir, "plough_$name.png")
        f.outputStream().use { b.compress(Bitmap.CompressFormat.PNG, 100, it) }
        return f.path
    }

    /** The scene with [move]: the layer's pixels after, what the card shows, and how many strokes went on the card. */
    private fun scene(move: Float, out: JSONObject, tag: String): Bitmap {
        val source = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888).also { it.eraseColor(0xFF464C5C.toInt()) }
        val doc = PaintDoc(Uri.parse("ova-sketch://plough-$tag"), "plough", source)
        val reader = ImageReader.newInstance(sw, sh, PixelFormat.RGBA_8888, 3,
            HardwareBuffer.USAGE_GPU_SAMPLED_IMAGE or HardwareBuffer.USAGE_GPU_COLOR_OUTPUT)
        val gl = GlCanvas()
        try {
            gl.attach(reader.surface, sw, sh)
            check(gl.ready) { "the GPU canvas did not start: ${gl.failed}" }
            val k = sw.toFloat() / w
            val fit = RectF(0f, 0f, sw.toFloat(), h * k)
            val l = doc.activeLayer!!
            l.impasto = true
            l.setLook(ImpastoLook.THICK_OIL)
            check(gl.render(doc, fit.left, fit.top, fit.right, fit.bottom, false, true)) { "render failed: ${gl.failed}" }
            frame(reader).recycle()
            check(gl.lights(doc)) { "the card does not light impasto here" }
            if (tag == "move90") {
                val ext = GLES20.glGetString(GLES20.GL_EXTENSIONS) ?: ""
                out.put("gl version", GLES20.glGetString(GLES20.GL_VERSION))
                out.put("gl renderer", GLES20.glGetString(GLES20.GL_RENDERER))
                out.put("half float buffers", ext.contains("color_buffer_half_float") || ext.contains("color_buffer_float"))
                out.put("float blend ext", ext.contains("float_blend"))
                out.put("half float blend adds up", com.ovaviewer.app.paint.gl.GlPlough.blendTest())
            }
            doc.card = gl

            fun lay(s: BrushSettings, colour: Int, pts: List<Pair<Float, Float>>, pressure: Float = 0.85f) {
                doc.snapshot(l)
                val (x0, y0) = pts[0]
                val st = startStroke(doc, l, s, colour, x0 * w, y0 * h, pressure, unit = 1f, timeMs = 0)
                var t = 0L
                for (i in 1 until pts.size) {
                    val (ax, ay) = pts[i - 1]; val (bx, by) = pts[i]
                    for (j in 1..40) {
                        val u = j / 40f
                        t += 5; st.at(t, 1f); st.moveTo((ax + (bx - ax) * u) * w, (ay + (by - ay) * u) * h, pressure)
                        if (j % 4 == 0) st.flush()
                    }
                }
                st.end(); doc.touched()
            }
            // a thick pink band (no push), then blue strokes up through it
            lay(BrushSettings(tip = BrushTip.ROUND, size = 260f, opacity = 1f, move = 0f), 0xFFE07888.toInt(),
                listOf(0.30f to 0.05f, 0.30f to 0.95f))
            lay(BrushSettings(tip = BrushTip.ROUND, size = 260f, opacity = 1f, move = 0f), 0xFFE07888.toInt(),
                listOf(0.72f to 0.05f, 0.72f to 0.95f))
            val n0 = gl.strokes
            lay(BrushSettings(tip = BrushTip.OIL, size = 170f, opacity = 1f, move = move), 0xFF3848B0.toInt(),
                listOf(0.30f to 0.80f, 0.30f to 0.30f))
            lay(BrushSettings(tip = BrushTip.BRISTLES, size = 170f, opacity = 1f, move = move), 0xFF3848B0.toInt(),
                listOf(0.72f to 0.80f, 0.72f to 0.30f))
            // ... and across the bands, out over the bare canvas: the pink carried off them
            lay(BrushSettings(tip = BrushTip.OIL, size = 130f, opacity = 1f, move = move), 0xFF2E8A5A.toInt(),
                listOf(0.12f to 0.14f, 0.52f to 0.14f))
            lay(BrushSettings(tip = BrushTip.ROUND, size = 110f, opacity = 1f, move = move), 0xFFE8C040.toInt(),
                listOf(0.95f to 0.92f, 0.50f to 0.92f))
            out.put("$tag: strokes on the card", gl.strokes - n0)
            check(gl.render(doc, fit.left, fit.top, fit.right, fit.bottom, false, true)) { "render failed: ${gl.failed}" }
            val shown = frame(reader)
            out.put("$tag: picture", save(shown, tag))
            shown.recycle()
            out.put("$tag: failed", gl.failed ?: "")
            return l.bitmap.copy(Bitmap.Config.ARGB_8888, false)
        } finally {
            gl.release()
            reader.close()
        }
    }

    fun run(): JSONObject {
        val out = JSONObject()
        RealPaint.setCanvasForBench(inst.targetContext, "canvas", true, 55)
        val pushed = scene(0.9f, out, "move90")
        // the same push by the brush's swatch alone (as it was): to compare, its picture and numbers
        val swatch = try { GlPlough.SWATCH_ONLY = true; scene(0.9f, out, "swatch90") } finally { GlPlough.SWATCH_ONLY = false }
        val still = scene(0f, out, "move0")
        val pb = IntArray(w * h)
        still.getPixels(pb, 0, w, 0, 0, w, h)
        // where the blue strokes are not (outside their columns, ahead of their ends): the pink moved there
        fun count(b: Bitmap): IntArray {
            val pa = IntArray(w * h)
            b.getPixels(pa, 0, w, 0, 0, w, h)
            var ahead = 0; var sides = 0; var changed = 0
            for (y in 0 until h) for (x in 0 until w) {
                val i = y * w + x
                var d = 0
                for (s in intArrayOf(0, 8, 16, 24)) d = maxOf(d, abs(((pa[i] shr s) and 255) - ((pb[i] shr s) and 255)))
                if (d <= 12) continue
                changed++
                val fy = y.toFloat() / h
                if (fy < 0.30f - 0.02f) ahead++
                val col = minOf(abs(x - 0.30f * w), abs(x - 0.72f * w))
                if (col > 0.5f * 170f && fy in 0.3f..0.8f) sides++
            }
            return intArrayOf(changed, ahead, sides)
        }
        val (changed, ahead, sides) = count(pushed)
        val sw = count(swatch)
        out.put("px changed by the push", changed).put("... ahead of the strokes", ahead).put("... beside them", sides)
        out.put("swatch alone: px changed", sw[0]).put("... ahead", sw[1]).put("... beside", sw[2])
        val good = changed > 2000 && ahead > 200
        return out.put("check", if (good) "PASS" else "FAIL: the push moved too little (see the numbers)")
    }
}
