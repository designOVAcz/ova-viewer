package com.ovaviewer.app

import android.app.Instrumentation
import android.graphics.Bitmap
import com.ovaviewer.app.data.PaletteMaker
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import kotlin.math.abs

/**
 * The five colours taken from a picture for the paint screen's boxes (ViewerViewModel.samplePalette):
 * a picture of five plain bars must give back those five, dark to light.
 * Run: OvaTestRunner (-e check palette).
 */
class PaletteCheck(@Suppress("unused") private val inst: Instrumentation) {
    fun run(): JSONObject {
        val bars = intArrayOf(0xFF202830.toInt(), 0xFF8A3020.toInt(), 0xFF3070B0.toInt(), 0xFFD0A040.toInt(), 0xFFF0EAD8.toInt())
        val w = 500; val h = 300
        val bmp = Bitmap.createBitmap(IntArray(w * h) { bars[(it % w) / 100] }, w, h, Bitmap.Config.ARGB_8888)
        val p = runBlocking { PaletteMaker.fromBitmap(bmp, 5) }
        check(p.size == 15) { "not five colours: ${p.size / 3}" }
        val got = IntArray(5) { i -> (0xFF shl 24) or ((p[i * 3] * 255f + 0.5f).toInt() shl 16) or ((p[i * 3 + 1] * 255f + 0.5f).toInt() shl 8) or (p[i * 3 + 2] * 255f + 0.5f).toInt() }
        val out = JSONObject().put("colours", got.joinToString(" ") { "#%06X".format(it and 0xFFFFFF) })
        for (b in bars) {
            val near = got.minOf { g -> maxOf(abs(((g shr 16) and 255) - ((b shr 16) and 255)), abs(((g shr 8) and 255) - ((b shr 8) and 255)), abs((g and 255) - (b and 255))) }
            check(near <= 10) { "a bar's colour #%06X is not among them: ${out}".format(b and 0xFFFFFF) }
        }
        fun luma(c: Int) = 0.299 * ((c shr 16) and 255) + 0.587 * ((c shr 8) and 255) + 0.114 * (c and 255)
        check(luma(got[0]) < luma(got[4])) { "not dark to light: $out" }
        return out
    }
}
