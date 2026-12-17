package com.ovaviewer.app

import android.app.Instrumentation
import android.graphics.Bitmap
import android.net.Uri
import android.opengl.GLES20
import android.os.SystemClock
import com.ovaviewer.app.paint.BrushSettings
import com.ovaviewer.app.paint.BrushTip
import com.ovaviewer.app.paint.PaintBlend
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.gl.GlCompositor
import com.ovaviewer.app.paint.gl.GlEnv
import com.ovaviewer.app.paint.startStroke
import org.json.JSONObject
import kotlin.math.abs

/**
 * 🎮 The GPU canvas, stone by stone - each checked against what the app does now.
 *
 * 1. **The painting put together on the card** (GlCompositor) against the same put together
 *    by the platform's drawing (PaintDoc.readComposite): a picture and three layers of paint,
 *    the middle one through every blend mode at 70 %, the top one at 55 %; then with a layer
 *    hidden. They must agree to a few levels. And what it takes: the layers sent up, a
 *    composite with nothing changed, a composite after a brush changed a box of one layer.
 *
 * Run: OvaTestRunner (-e check glcanvas).
 */
class GlCanvasCheck(@Suppress("unused") private val inst: Instrumentation) {
    private val w = 2048
    private val h = 1365

    private fun paint(doc: PaintDoc, colour: Int, y: Float, size: Float, tip: BrushTip = BrushTip.ROUND) {
        val layer = doc.activeLayer!!
        val st = startStroke(doc, layer, BrushSettings(tip = tip, size = size, opacity = 0.85f), colour, 0.1f * w, y, 0.8f, unit = 1f, timeMs = 0)
        for (k in 1..60) { st.at(k * 5L, 1f); st.moveTo((0.1f + 0.8f * k / 60f) * w, y + 120f * kotlin.math.sin(k * 0.1f), 0.8f); st.flush() }
        st.end(); doc.touched()
    }

    private fun compare(gl: Bitmap, ref: IntArray): JSONObject {
        val px = IntArray(w * h)
        gl.getPixels(px, 0, w, 0, 0, w, h)
        var sum = 0L; var worst = 0; var over4 = 0
        for (i in px.indices) {
            var d = 0
            for (sh in intArrayOf(0, 8, 16)) d = maxOf(d, abs(((px[i] shr sh) and 255) - ((ref[i] shr sh) and 255)))
            sum += d; if (d > worst) worst = d; if (d > 4) over4++
        }
        return JSONObject().put("mean", (sum * 100 / px.size) / 100.0).put("worst", worst).put("over 4 levels (%)", (over4 * 10000L / px.size) / 100.0)
    }

    fun run(): JSONObject {
        val out = JSONObject()
        // a picture with something in it, and three layers of paint
        val source = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        IntArray(w * h) { i -> val x = i % w; val y = i / w; (0xFF shl 24) or ((x * 255 / w) shl 16) or ((y * 255 / h) shl 8) or (128 + 100 * ((x / 128 + y / 128) % 2) / 1) }
            .also { source.setPixels(it, 0, w, 0, 0, w, h) }
        val doc = PaintDoc(Uri.parse("ova-sketch://gl-canvas"), "gl canvas", source)
        paint(doc, 0xFFD03020.toInt(), 0.3f * h, 260f)
        val mid = doc.addLayer()
        paint(doc, 0xFF2060C0.toInt(), 0.45f * h, 300f, BrushTip.BRISTLES)
        val top = doc.addLayer()
        paint(doc, 0xFFE0C040.toInt(), 0.6f * h, 240f)
        mid.opacity = 0.7f; top.opacity = 0.55f; top.blend = PaintBlend.SCREEN

        val env = GlEnv()
        out.put("renderer", env.renderer)
        try {
            val comp = GlCompositor(w, h)
            val t0 = SystemClock.elapsedRealtimeNanos()
            comp.compose(doc); GLES20.glFinish()
            out.put("first composite, the picture and three layers sent up: ms", (SystemClock.elapsedRealtimeNanos() - t0) / 100_000 / 10.0)
            val modes = JSONObject()
            var bad = ""
            for (mode in PaintBlend.values()) {
                mid.blend = mode
                comp.compose(doc)
                val gl = comp.read()
                val r = compare(gl, doc.readComposite(0, 0, w, h, doc.layers.lastIndex))
                gl.recycle()
                modes.put(mode.label, r)
                if (r.getDouble("mean") > 1.0 || r.getDouble("over 4 levels (%)") > 1.0) bad += "${mode.label} "
            }
            out.put("each blend mode, the card against the platform", modes)
            mid.blend = PaintBlend.MULTIPLY
            top.visible = false
            comp.compose(doc)
            comp.read().let { g -> out.put("a layer hidden", compare(g, doc.readComposite(0, 0, w, h, doc.layers.lastIndex))); g.recycle() }
            top.visible = true
            // what it takes
            var t = SystemClock.elapsedRealtimeNanos()
            for (i in 0 until 20) comp.compose(doc)
            GLES20.glFinish()
            out.put("composite, nothing changed: ms", (SystemClock.elapsedRealtimeNanos() - t) / 20 / 10_000 / 100.0)
            // a brush changed a box of one layer: that box sent up, the painting put together again
            val box = android.graphics.Rect(600, 400, 1000, 700)
            val canvas = android.graphics.Canvas(mid.bitmap)
            val p = android.graphics.Paint().apply { color = 0x8040C080.toInt() }
            t = SystemClock.elapsedRealtimeNanos()
            for (i in 0 until 20) {
                canvas.drawCircle(800f, 550f, 100f + i, p)
                comp.upload(mid, dirty = box)
                comp.compose(doc)
            }
            GLES20.glFinish()
            out.put("a 400 x 300 box of a layer changed, sent up, put together: ms", (SystemClock.elapsedRealtimeNanos() - t) / 20 / 10_000 / 100.0)
            comp.read().let { g -> out.put("after the box changed", compare(g, doc.readComposite(0, 0, w, h, doc.layers.lastIndex))); g.recycle() }
            comp.release()
            check(bad.isEmpty()) { "the card puts these blend modes together differently: $bad- $modes" }
        } finally {
            env.release()
        }
        return out
    }
}
