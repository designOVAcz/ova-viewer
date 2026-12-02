package com.ovaviewer.app.data

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Color
import android.net.Uri
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlin.math.roundToInt

/**
 * A 3D colour LUT from a .cube file, unrolled into a 2D strip for the GPU:
 * [size] blue slices side by side, each [size] × [size] (red across, green down).
 * So the strip is size² wide and size tall; pixel (b·size + r, g) holds the entry.
 */
class CubeLut(val uri: Uri, val name: String, val size: Int, val strip: Bitmap)

object CubeLoader {
    private val WS = Regex("\\s+")

    suspend fun load(context: Context, uri: Uri, name: String): CubeLut = withContext(Dispatchers.IO) {
        var size = 0
        var pixels: IntArray? = null
        var count = 0
        val lo = floatArrayOf(0f, 0f, 0f)
        val hi = floatArrayOf(1f, 1f, 1f)

        val stream = context.contentResolver.openInputStream(uri) ?: error("can't open $name")
        stream.bufferedReader().useLines { lines ->
            for (raw in lines) {
                val line = raw.trim()
                if (line.isEmpty() || line[0] == '#') continue
                val c = line[0]
                when {
                    line.startsWith("LUT_3D_SIZE") -> {
                        size = line.split(WS).last().toInt()
                        require(size in 2..128) { "LUT size $size not supported" }
                        pixels = IntArray(size * size * size)
                    }
                    line.startsWith("LUT_1D_SIZE") -> error("1D LUTs are not supported")
                    line.startsWith("DOMAIN_MIN") -> line.split(WS).drop(1).take(3).forEachIndexed { i, v -> lo[i] = v.toFloat() }
                    line.startsWith("DOMAIN_MAX") -> line.split(WS).drop(1).take(3).forEachIndexed { i, v -> hi[i] = v.toFloat() }
                    c.isDigit() || c == '-' || c == '.' -> {
                        val px = pixels ?: continue
                        if (count >= px.size) continue
                        val parts = line.split(WS)
                        if (parts.size < 3) continue
                        fun ch(i: Int): Int {
                            val v = (parts[i].toFloat() - lo[i]) / (hi[i] - lo[i])
                            return (v.coerceIn(0f, 1f) * 255f).roundToInt()
                        }
                        // .cube order: red changes fastest, then green, then blue.
                        val r = count % size
                        val g = (count / size) % size
                        val b = count / (size * size)
                        px[g * size * size + b * size + r] = Color.argb(255, ch(0), ch(1), ch(2))
                        count++
                    }
                    else -> Unit // TITLE and other keywords
                }
            }
        }
        val px = pixels ?: error("no LUT_3D_SIZE in $name")
        require(count == px.size) { "$name: expected ${px.size} entries, found $count" }
        CubeLut(uri, name.removeSuffix(".cube").removeSuffix(".CUBE"), size,
            Bitmap.createBitmap(px, size * size, size, Bitmap.Config.ARGB_8888))
    }
}
