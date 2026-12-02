package com.ovaviewer.app.data

import android.content.Context
import android.graphics.Bitmap
import coil3.imageLoader
import coil3.request.ImageRequest
import coil3.request.SuccessResult
import coil3.request.allowHardware
import coil3.toBitmap
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlin.random.Random

/**
 * The colour-groups palette: k colours that stand for the picture, by k-means (k-means++
 * seeding, a few Lloyd steps) on a small copy of it - as the desktop's _kmeans_palette.
 * Returned as k × (r, g, b) floats 0..1, sorted dark to light.
 */
object PaletteMaker {
    suspend fun fromModel(context: Context, model: Any, k: Int): FloatArray? {
        val request = ImageRequest.Builder(context).data(model).size(96, 96).allowHardware(false).build()
        val result = context.imageLoader.execute(request) as? SuccessResult ?: return null
        return fromBitmap(result.image.toBitmap(), k)
    }

    suspend fun fromBitmap(bitmap: Bitmap, k: Int): FloatArray = withContext(Dispatchers.Default) {
        val small = if (bitmap.width * bitmap.height > 128 * 128) {
            val s = 128f / maxOf(bitmap.width, bitmap.height)
            Bitmap.createScaledBitmap(bitmap, maxOf(1, (bitmap.width * s).toInt()), maxOf(1, (bitmap.height * s).toInt()), true)
        } else bitmap
        val px = IntArray(small.width * small.height)
        small.getPixels(px, 0, small.width, 0, 0, small.width, small.height)
        val samples = px.filter { (it ushr 24) > 127 }
        val n = samples.size
        if (n == 0) return@withContext FloatArray(3)
        val r = FloatArray(n) { ((samples[it] shr 16) and 255) / 255f }
        val g = FloatArray(n) { ((samples[it] shr 8) and 255) / 255f }
        val b = FloatArray(n) { (samples[it] and 255) / 255f }
        val kk = k.coerceIn(2, 24).coerceAtMost(n)
        val rnd = Random(7)

        // k-means++ seeding
        val cr = FloatArray(kk); val cg = FloatArray(kk); val cb = FloatArray(kk)
        var first = rnd.nextInt(n)
        cr[0] = r[first]; cg[0] = g[first]; cb[0] = b[first]
        val d2 = FloatArray(n) { Float.MAX_VALUE }
        for (c in 1 until kk) {
            var total = 0.0
            for (i in 0 until n) {
                val dr = r[i] - cr[c - 1]; val dg = g[i] - cg[c - 1]; val db = b[i] - cb[c - 1]
                val d = dr * dr + dg * dg + db * db
                if (d < d2[i]) d2[i] = d
                total += d2[i]
            }
            var pick = rnd.nextDouble() * total
            first = n - 1
            for (i in 0 until n) { pick -= d2[i]; if (pick <= 0) { first = i; break } }
            cr[c] = r[first]; cg[c] = g[first]; cb[c] = b[first]
        }

        // Lloyd steps
        val label = IntArray(n)
        repeat(10) {
            for (i in 0 until n) {
                var best = Float.MAX_VALUE; var bi = 0
                for (c in 0 until kk) {
                    val dr = r[i] - cr[c]; val dg = g[i] - cg[c]; val db = b[i] - cb[c]
                    val d = dr * dr + dg * dg + db * db
                    if (d < best) { best = d; bi = c }
                }
                label[i] = bi
            }
            val sr = FloatArray(kk); val sg = FloatArray(kk); val sb = FloatArray(kk); val cnt = IntArray(kk)
            for (i in 0 until n) { val c = label[i]; sr[c] += r[i]; sg[c] += g[i]; sb[c] += b[i]; cnt[c]++ }
            for (c in 0 until kk) if (cnt[c] > 0) { cr[c] = sr[c] / cnt[c]; cg[c] = sg[c] / cnt[c]; cb[c] = sb[c] / cnt[c] }
        }

        val order = (0 until kk).sortedBy { 0.2126f * cr[it] + 0.7152f * cg[it] + 0.0722f * cb[it] }
        FloatArray(kk * 3).also { out ->
            order.forEachIndexed { j, c -> out[j * 3] = cr[c]; out[j * 3 + 1] = cg[c]; out[j * 3 + 2] = cb[c] }
        }
    }
}
