package com.ovaviewer.app

import android.app.Instrumentation
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.graphics.RectF
import android.hardware.HardwareBuffer
import android.media.ImageReader
import android.net.Uri
import android.opengl.GLES20
import com.ovaviewer.app.data.OvaProject
import com.ovaviewer.app.data.Prefs
import com.ovaviewer.app.paint.BrushMode
import com.ovaviewer.app.paint.BrushSettings
import com.ovaviewer.app.paint.BrushTip
import com.ovaviewer.app.paint.ImpastoLook
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.RealPaint
import com.ovaviewer.app.paint.gl.GlCanvas
import com.ovaviewer.app.paint.startStroke
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import kotlin.math.cos
import kotlin.math.sin
import kotlin.random.Random

/**
 * 🎨 "Reclining, blue hour": an abstract nude in impasto, painted by the app's own brushes (the
 * card's engine, as a finger's strokes are laid) - Oil pushing the wet paint (Move), the hair
 * brush, the palette knife, Mix. Saved as an Ova project in Documents/Ova Viewer and put on the
 * start screen's Recent list; what the card shows written to files/art_reclining.png.
 *
 * Run: OvaTestRunner (-e check art).
 */
class ArtCheck(private val inst: Instrumentation) {
    private val w = 1600
    private val h = 1100

    private fun frame(reader: ImageReader): Bitmap {
        GLES20.glFinish()
        for (i in 0 until 50) {
            val image = reader.acquireLatestImage()
            if (image != null) {
                val hb = image.hardwareBuffer
                val soft = Bitmap.wrapHardwareBuffer(hb!!, null)!!.copy(Bitmap.Config.ARGB_8888, true)
                hb.close(); image.close()
                return soft
            }
            Thread.sleep(10)
        }
        throw IllegalStateException("no frame came out of the surface")
    }

    /** A smooth way through [pts] (Catmull-Rom), [per] points a piece. */
    private fun curve(pts: List<Pair<Float, Float>>, per: Int = 24): List<Pair<Float, Float>> {
        if (pts.size < 3) return pts
        val out = ArrayList<Pair<Float, Float>>()
        for (i in 0 until pts.size - 1) {
            val p0 = pts[maxOf(0, i - 1)]; val p1 = pts[i]; val p2 = pts[i + 1]; val p3 = pts[minOf(pts.size - 1, i + 2)]
            for (j in 0 until per) {
                val t = j / per.toFloat(); val t2 = t * t; val t3 = t2 * t
                fun c(a: Float, b: Float, cc: Float, d: Float) =
                    0.5f * (2 * b + (-a + cc) * t + (2 * a - 5 * b + 4 * cc - d) * t2 + (-a + 3 * b - 3 * cc + d) * t3)
                out += c(p0.first, p1.first, p2.first, p3.first) to c(p0.second, p1.second, p2.second, p3.second)
            }
        }
        out += pts.last()
        return out
    }

    /** The point at [t] (0..1) along the polyline [pts]. */
    private fun along(pts: List<Pair<Float, Float>>, t: Float): Pair<Float, Float> {
        val x = (t.coerceIn(0f, 1f) * (pts.size - 1))
        val i = x.toInt().coerceAtMost(pts.size - 2); val f = x - i
        return (pts[i].first + (pts[i + 1].first - pts[i].first) * f) to (pts[i].second + (pts[i + 1].second - pts[i].second) * f)
    }

    /** [uri] first on the start screen's Recent list (the settings written before the process ends). */
    private fun onRecent(uri: Uri, name: String) {
        val prefs = Prefs(inst.targetContext)
        prefs.recentProjects = listOf(uri to name) + prefs.recentProjects.filter { it.first != uri }
        Thread.sleep(1500)      // (apply() writes later: the test's process may be ended before)
    }

    /** The newest painting this made, put on Recent (without painting it again). */
    fun recent(): JSONObject {
        val ctx = inst.targetContext
        val files = android.provider.MediaStore.Files.getContentUri("external")
        ctx.contentResolver.query(files, arrayOf(android.provider.MediaStore.MediaColumns._ID, android.provider.MediaStore.MediaColumns.DISPLAY_NAME),
            android.provider.MediaStore.MediaColumns.DISPLAY_NAME + " LIKE ?", arrayOf("Reclining, blue hour_%"),
            android.provider.MediaStore.MediaColumns.DATE_ADDED + " DESC")?.use { c ->
            if (!c.moveToFirst()) return JSONObject().put("check", "FAIL: no painting found")
            val uri = android.content.ContentUris.withAppendedId(files, c.getLong(0))
            onRecent(uri, c.getString(1))
            return JSONObject().put("on Recent", c.getString(1)).put("check", "PASS")
        }
        return JSONObject().put("check", "FAIL: no query")
    }

    fun run(): JSONObject {
        val out = JSONObject()
        val ctx = inst.targetContext
        RealPaint.setCanvasForBench(ctx, "canvas", true, 55)
        val source = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888).also { it.eraseColor(0xFF3A3F4A.toInt()) }
        val doc = PaintDoc(Uri.parse("ova-sketch://reclining-blue-hour"), "Reclining, blue hour.png", source)
        val reader = ImageReader.newInstance(w, h, PixelFormat.RGBA_8888, 3,
            HardwareBuffer.USAGE_GPU_SAMPLED_IMAGE or HardwareBuffer.USAGE_GPU_COLOR_OUTPUT)
        val gl = GlCanvas()
        val rnd = Random(1907)
        try {
            gl.attach(reader.surface, w, h)
            check(gl.ready) { "the GPU canvas did not start: ${gl.failed}" }
            val l = doc.activeLayer!!
            l.impasto = true
            l.setLook(ImpastoLook.THICK_OIL)
            RealPaint.shownAmount = RealPaint.amountAt(w, h, 1f)
            check(gl.render(doc, 0f, 0f, w.toFloat(), h.toFloat(), false, true)) { "render failed: ${gl.failed}" }
            frame(reader).recycle()
            doc.card = gl
            var strokes = 0

            fun lay(s: BrushSettings, colour: Int, pts: List<Pair<Float, Float>>, pressure: Float = 0.85f, steps: Int = 3) {
                val path = curve(pts)
                doc.snapshot(l)
                val (x0, y0) = path[0]
                val st = startStroke(doc, l, s, colour, x0 * w, y0 * h, pressure, unit = 1f, timeMs = 0)
                var t = 0L; var k = 0
                for (i in 1 until path.size) {
                    val (ax, ay) = path[i - 1]; val (bx, by) = path[i]
                    for (j in 1..steps) {
                        val u = j / steps.toFloat()
                        // the hand eases off towards the end of a stroke
                        val p = pressure * (1f - 0.35f * maxOf(0f, (i.toFloat() / path.size) - 0.7f) / 0.3f)
                        t += 6; st.at(t, 1f); st.moveTo((ax + (bx - ax) * u) * w, (ay + (by - ay) * u) * h, p)
                        if (++k % 6 == 0) st.flush()
                    }
                }
                st.end(); doc.touched(); strokes++
            }
            fun jit(c: Int, amt: Int): Int {
                fun ch(v: Int) = (v + rnd.nextInt(-amt, amt + 1)).coerceIn(0, 255)
                return (0xFF shl 24) or (ch((c shr 16) and 255) shl 16) or (ch((c shr 8) and 255) shl 8) or ch(c and 255)
            }

            val hair = BrushSettings(tip = BrushTip.BRISTLES, size = 230f, opacity = 1f, hairs = 90, hairWidth = 0.03f, move = 0.4f,
                valJitter = 0.08f, satJitter = 0.06f)
            val oil = BrushSettings(tip = BrushTip.OIL, size = 120f, opacity = 1f, oilWet = 0.45f, oilStreaks = 0.5f, oilFlat = 0.75f,
                move = 0.65f, valJitter = 0.05f)
            val knife = BrushSettings(tip = BrushTip.ROUND, mode = BrushMode.KNIFE, size = 90f, opacity = 1f, move = 0.8f)
            val mix = BrushSettings(tip = BrushTip.BRISTLES, mode = BrushMode.BLEND, size = 110f, strength = 0.45f, hairs = 70, wet = 0.5f)

            // -- an underpainting first: the whole ground covered, dark (no bare canvas left between the strokes)
            for (i in 0 until 12) {
                val y = 0.0f + i * 0.09f
                lay(hair.copy(size = 260f, move = 0f), jit(if (y < 0.3f) 0xFF1B2450.toInt() else if (y < 0.6f) 0xFF1F4A52.toInt() else 0xFF4A1420.toInt(), 8),
                    listOf(-0.08f to y, 0.5f to y + 0.01f, 1.08f to y))
            }
            // -- the blue hour behind: ultramarine high, teal low, swept across
            for (i in 0 until 16) {
                val y = 0.02f + rnd.nextFloat() * 0.6f
                val x0 = -0.05f + rnd.nextFloat() * 0.5f
                val len = 0.35f + rnd.nextFloat() * 0.6f
                val tilt = (rnd.nextFloat() - 0.5f) * 0.12f
                val blue = y < 0.28f + (rnd.nextFloat() - 0.5f) * 0.15f
                val c = jit(if (blue) (if (rnd.nextBoolean()) 0xFF1F3560.toInt() else 0xFF2A2F6E.toInt())
                            else (if (rnd.nextBoolean()) 0xFF2B6670.toInt() else 0xFF3B7F78.toInt()), 16)
                lay(hair.copy(size = 160f + rnd.nextFloat() * 120f), c,
                    listOf(x0 to y, x0 + len * 0.5f to y + tilt * 0.5f + (rnd.nextFloat() - 0.5f) * 0.05f, x0 + len to y + tilt))
            }
            // the blue and the teal worked into each other here and there
            for (i in 0 until 4) {
                val x = 0.1f + rnd.nextFloat() * 0.8f
                lay(mix.copy(size = 160f), 0xFFFFFFFF.toInt(), listOf(x to 0.05f, x + 0.06f to 0.25f, x + 0.02f to 0.45f))
            }
            // ... a crimson field below, the bed's warmth - and nothing of the bare canvas between
            for (i in 0 until 10) {
                val y = 0.58f + rnd.nextFloat() * 0.42f
                val x0 = -0.05f + rnd.nextFloat() * 0.45f
                lay(hair.copy(size = 170f + rnd.nextFloat() * 110f), jit(if (rnd.nextBoolean()) 0xFF6E1B2A.toInt() else 0xFF8F2C26.toInt(), 14),
                    listOf(x0 to y, x0 + 0.35f to y + (rnd.nextFloat() - 0.5f) * 0.06f, x0 + 0.75f to y + (rnd.nextFloat() - 0.5f) * 0.06f))
            }
            lay(hair.copy(size = 120f), 0xFF5E1A2A.toInt(), listOf(-0.05f to 0.59f, 0.3f to 0.60f, 0.6f to 0.59f))

            // -- the figure: her back's line and her underside, head at the left, reclining
            val top = curve(listOf(0.24f to 0.44f, 0.30f to 0.40f, 0.38f to 0.38f, 0.47f to 0.44f, 0.54f to 0.46f,
                0.62f to 0.37f, 0.71f to 0.35f, 0.80f to 0.43f, 0.89f to 0.51f, 0.96f to 0.57f), 10)
            val under = curve(listOf(0.23f to 0.53f, 0.31f to 0.60f, 0.40f to 0.61f, 0.49f to 0.59f, 0.57f to 0.58f,
                0.66f to 0.58f, 0.75f to 0.59f, 0.84f to 0.61f, 0.93f to 0.64f, 0.98f to 0.65f), 10)
            // the drapery under her first: cream, laid with the knife
            for (i in 0 until 6) {
                val y = 0.60f + i * 0.025f
                lay(knife.copy(size = 110f - i * 8f), jit(if (i % 3 == 2) 0xFFCFC6B8.toInt() else 0xFFEDE4D3.toInt(), 8),
                    listOf(0.20f + i * 0.02f to y + 0.02f, 0.50f to y + 0.05f, 0.80f to y + 0.02f, 0.99f to y + 0.05f), pressure = 0.9f, steps = 2)
            }
            // her body: strokes along it, light from the upper left - warm and light along the back,
            // deeper towards the underside, a cool violet in the turn of the form
            val bands = listOf(0.12f to 0xFFF2D3B8.toInt(), 0.28f to 0xFFE9B998.toInt(), 0.44f to 0xFFDDA080.toInt(),
                0.60f to 0xFFC98466.toInt(), 0.76f to 0xFFA8664F.toInt(), 0.90f to 0xFF8A7FA0.toInt())
            for ((f, c) in bands) {
                for (pass in 0 until 2) {
                    val pts = (0..12).map { i ->
                        val t = i / 12f
                        val a = along(top, t); val b = along(under, t)
                        val ff = f + (rnd.nextFloat() - 0.5f) * 0.06f
                        (a.first + (b.first - a.first) * ff) to (a.second + (b.second - a.second) * ff)
                    }
                    lay(oil.copy(size = 95f + rnd.nextFloat() * 35f), jit(c, 10), if (pass == 0) pts else pts.reversed())
                }
            }
            // the head, a few turns of the brush; the hair falling dark
            val hx = 0.185f; val hy = 0.445f
            for (i in 0 until 4) {
                val r = 0.032f - i * 0.008f
                lay(oil.copy(size = 60f), jit(if (i < 2) 0xFFD9A07E.toInt() else 0xFFEDC3A2.toInt(), 8),
                    (0..9).map { k -> val a = i * 0.9f + k * 0.7f; hx + r * cos(a) to hy + 1.25f * r * sin(a) })
            }
            lay(oil.copy(size = 80f, oilStreaks = 0.8f), 0xFF3A2418.toInt(),
                listOf(hx + 0.01f to hy - 0.05f, hx - 0.03f to hy - 0.01f, hx - 0.04f to hy + 0.06f, hx - 0.02f to hy + 0.12f))
            // the arm along her side, the breast only a turn of the form
            lay(oil.copy(size = 70f), 0xFFE8B898.toInt(), listOf(0.24f to 0.50f, 0.33f to 0.53f, 0.42f to 0.535f, 0.50f to 0.55f))
            lay(oil.copy(size = 60f), 0xFFC58A6C.toInt(), listOf(0.30f to 0.50f, 0.33f to 0.56f, 0.37f to 0.57f))

            // -- softened where the form turns: Mix along the body
            lay(mix, 0xFFFFFFFF.toInt(), (0..8).map { i -> along(top, i / 8f).let { (x, y) -> x to y + 0.05f } })
            lay(mix, 0xFFFFFFFF.toInt(), (0..8).map { i -> along(under, i / 8f).let { (x, y) -> x to y - 0.04f } })

            // -- lost and found edges: burnt sienna along the back, in pieces
            val sienna = BrushSettings(tip = BrushTip.BRISTLES, size = 22f, opacity = 0.9f, hairs = 20, hairWidth = 0.08f, move = 0.3f)
            for ((a, b) in listOf(0.02f to 0.22f, 0.30f to 0.48f, 0.55f to 0.70f, 0.78f to 0.95f)) {
                lay(sienna, 0xFF6B3420.toInt(), (0..8).map { i -> along(top, a + (b - a) * i / 8f) }, pressure = 0.7f)
            }
            for ((a, b) in listOf(0.10f to 0.35f, 0.62f to 0.85f)) {
                lay(sienna, 0xFF4A2A30.toInt(), (0..8).map { i -> along(under, a + (b - a) * i / 8f) }, pressure = 0.6f)
            }

            // -- the light caught: knife on the shoulder, the hip, the thigh
            val light = BrushSettings(tip = BrushTip.ROUND, size = 26f, opacity = 0.85f, spacing = 0.08f, move = 0.5f)
            for ((t, len) in listOf(0.06f to 0.14f, 0.40f to 0.10f, 0.58f to 0.16f, 0.80f to 0.08f)) {
                for (k in 0 until 3) {
                    val dy = 0.015f + k * 0.012f
                    lay(light.copy(size = 26f - k * 6f), jit(0xFFFAEBDC.toInt(), 6),
                        (0..8).map { i -> along(top, t + k * 0.01f + len * (1f - k * 0.2f) * i / 8f).let { (x, y) -> x to y + dy } }, pressure = 0.7f)
                }
            }
            // -- and one gesture against the blue: cadmium, top right
            lay(oil.copy(size = 110f, move = 0.8f), 0xFFE0782A.toInt(), listOf(0.84f to 0.08f, 0.88f to 0.16f, 0.86f to 0.26f, 0.90f to 0.33f))
            lay(oil.copy(size = 60f), 0xFFF2B33D.toInt(), listOf(0.87f to 0.12f, 0.89f to 0.20f))

            out.put("strokes", strokes)
            check(gl.render(doc, 0f, 0f, w.toFloat(), h.toFloat(), false, true)) { "render failed: ${gl.failed}" }
            val shown = frame(reader)
            val f = java.io.File(ctx.filesDir, "art_reclining.png")
            f.outputStream().use { shown.compress(Bitmap.CompressFormat.PNG, 100, it) }
            out.put("picture", f.path).put("gl failed", gl.failed ?: "")
            // kept as a project, on the Recent list
            val path = runBlocking { OvaProject.save(ctx, doc, JSONObject()) }
            OvaProject.lastSaved?.let { uri -> onRecent(uri, path.substringAfterLast('/')) }
            out.put("project", path)
            return out.put("check", "PASS")
        } finally {
            gl.release()
            reader.close()
        }
    }
}
