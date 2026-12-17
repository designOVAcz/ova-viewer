package com.ovaviewer.app

import android.app.Instrumentation
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import com.ovaviewer.app.data.OvaProject
import com.ovaviewer.app.paint.PaintDoc
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import kotlin.math.abs

/**
 * 💼 Cross-platform parity: the desktop saved androidTest/assets/parity.ova (four layers:
 * Normal 100 %, Multiply 70 %, Screen 55 %, one hidden) and its own composite of it,
 * parity_expected.png (tests/make_parity_project.py). The phone opens the project as the
 * app does, flattens it, and the two are compared at one size: a blend mode or opacity read
 * differently shows as a difference of tens of levels; resampling alone stays under a few.
 * Both images and the numbers go to files/parity/ (adb pull) to look at. Run: OvaTestRunner.
 */
class OvaParityCheck(private val inst: Instrumentation) {
    fun run(): JSONObject {
        val ctx = inst.targetContext
        val assets = ctx.assets                     // (src/debug/assets)
        val dir = File(ctx.getExternalFilesDir(null), "parity").apply { mkdirs() }
        val ova = File(dir, "parity.ova")
        assets.open("parity.ova").use { i -> FileOutputStream(ova).use { o -> i.copyTo(o) } }
        val expected = assets.open("parity_expected.png").use { BitmapFactory.decodeStream(it) }

        val opened = runBlocking { OvaProject.open(ctx, Uri.fromFile(ova)) }
        check(opened.layers.size == 4) { "four layers expected, got ${opened.layers.size}" }
        check(opened.skipped == 0) { "${opened.skipped} marks skipped" }
        val doc = PaintDoc(Uri.fromFile(ova), opened.pictureName, opened.picture)
        opened.layers.forEach { l ->
            val layer = doc.addLayerFrom(l.bitmap, l.name)
            layer.visible = l.visible; layer.opacity = l.opacity; layer.blend = l.blend
        }
        doc.removeLayer(0)
        val flat = doc.flatten()

        // one size for both (the desktop's is the view at its screen scale)
        val cw = 720; val ch = 480
        val a = Bitmap.createScaledBitmap(flat, cw, ch, true)
        val b = Bitmap.createScaledBitmap(expected, cw, ch, true)
        val pa = IntArray(cw * ch); val pb = IntArray(cw * ch)
        a.getPixels(pa, 0, cw, 0, 0, cw, ch); b.getPixels(pb, 0, cw, 0, 0, cw, ch)
        var sum = 0L; var over8 = 0; var max = 0
        val rows = IntArray(4)         // the difference per band of rows: which layer is off
        for (i in pa.indices) {
            val x = pa[i]; val y = pb[i]
            val d = maxOf(abs(((x shr 16) and 255) - ((y shr 16) and 255)),
                          abs(((x shr 8) and 255) - ((y shr 8) and 255)), abs((x and 255) - (y and 255)))
            sum += d; if (d > 8) over8++; if (d > max) max = d
            rows[(i / cw) * 4 / ch] += d
        }
        val mean = sum.toDouble() / pa.size
        val share = over8.toDouble() / pa.size
        val report = JSONObject()
            .put("mean", mean).put("max", max).put("share_over_8", share)
            .put("row_band_means", rows.map { it.toDouble() / (pa.size / 4) })
            .put("flat_size", "${flat.width}x${flat.height}").put("expected_size", "${expected.width}x${expected.height}")
            .put("layers", opened.layers.map { "${it.name}:${it.blend}:${it.opacity}:${it.visible}" })
        File(dir, "report.json").writeText(report.toString(1))
        FileOutputStream(File(dir, "phone_flat.png")).use { flat.compress(Bitmap.CompressFormat.PNG, 100, it) }
        FileOutputStream(File(dir, "desktop_expected.png")).use { expected.compress(Bitmap.CompressFormat.PNG, 100, it) }
        check(mean < 6.0) { "mean difference $mean (limit 6)" }
        check(share < 0.05) { "share over 8 levels $share (limit 0.05)" }
        return report
    }
}
