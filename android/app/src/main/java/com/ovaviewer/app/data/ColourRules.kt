package com.ovaviewer.app.data

import android.content.Context
import android.graphics.Bitmap
import coil3.imageLoader
import coil3.request.ImageRequest
import coil3.request.SuccessResult
import coil3.request.allowHardware
import coil3.toBitmap
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
import kotlin.math.PI
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.sin
import kotlin.random.Random

/** 🍭 How the families' new hues are laid out (the desktop's _TOON_HARMONIES, plus Free). */
enum class Harmony(val label: String, val anchors: FloatArray?) {
    FREE("Free", null),
    COMPL("Opposite", floatArrayOf(0f, 180f)),
    TRIAD("Triad", floatArrayOf(0f, 120f, 240f)),
    ANALOG("Near", floatArrayOf(-30f, 0f, 30f)),
    SPLIT("Split", floatArrayOf(0f, 150f, 210f)),
    TETRAD("Quad", floatArrayOf(0f, 90f, 180f, 270f)),
}

/**
 * 🍭 Color rules (the desktop's apply_toon_colors): the picture's colour families - k-means on
 * (a*·trust, b*·trust, 0.35·L*), trust weak near black and white where the hue is noise - and
 * each family's replacement hue. The pixels are recoloured in the effects shader: nearest family,
 * that family's hue at the chosen chroma, less towards black / white, L* kept.
 */
class RulesModel(
    val k: Int,
    /** per family: the k-means centre in feature space (a·trust, b·trust, 0.35·L) */
    val centres: FloatArray,
    /** per family: mean L*, a*, b* */
    val famL: FloatArray, val famA: FloatArray, val famB: FloatArray,
    /** per family: the new hue (radians) and the turn from the old one (radians) */
    val hueTo: FloatArray, val turnBy: FloatArray,
    /** the families numbered dark to light: rank[i] = number - 1 */
    val rank: IntArray,
) {
    /** The rules as the palette's rows, dark to light: (from, to) ARGB colours. */
    fun rows(chroma: Float): Pair<IntArray, IntArray> {
        val order = (0 until k).sortedBy { famL[it] }
        val from = IntArray(k) { j -> val i = order[j]; ColourLab.toArgb(famL[i], famA[i], famB[i]) }
        val to = IntArray(k) { j ->
            val i = order[j]
            val c = chroma * middle(famL[i])
            ColourLab.toArgb(famL[i], c * cos(hueTo[i]), c * sin(hueTo[i]))
        }
        return from to to
    }

    companion object {
        fun middle(l: Float) = (min(l, 100f - l) / 30f).coerceIn(0.3f, 1f)

        suspend fun fromModel(context: Context, model: Any, families: Int, spread: Float, turn: Float,
                              harmony: Harmony, variant: Int): RulesModel? {
            val request = ImageRequest.Builder(context).data(model).size(192, 192).allowHardware(false).build()
            val result = context.imageLoader.execute(request) as? SuccessResult ?: return null
            return build(result.image.toBitmap(), families, spread, turn, harmony, variant)
        }

        suspend fun build(bitmap: Bitmap, families: Int, spread: Float, turn: Float,
                          harmony: Harmony, variant: Int): RulesModel = withContext(Dispatchers.Default) {
            // the families from a small copy (as fromModel's 192 px): the painting screen hands
            // in its full-size picture - 12 MP was ~0.5 GB of arrays and boxed samples per build,
            // and a dragged Variant slider ran a few at once: out of memory, the app closed
            val edge = 192f / max(bitmap.width, bitmap.height)
            val small = if (edge >= 1f) bitmap else Bitmap.createScaledBitmap(
                bitmap, max(1, (bitmap.width * edge).toInt()), max(1, (bitmap.height * edge).toInt()), true)
            val px = IntArray(small.width * small.height)
            small.getPixels(px, 0, small.width, 0, 0, small.width, small.height)
            if (small !== bitmap) small.recycle()
            var n = 0
            for (c in px) if ((c ushr 24) > 127) px[n++] = c
            val samples = if (n > 0) px else intArrayOf(0xFF808080.toInt()).also { n = 1 }
            val L = FloatArray(n); val A = FloatArray(n); val B = FloatArray(n)
            val f = FloatArray(3)
            for (i in 0 until n) { ColourLab.fromArgb(samples[i], f); L[i] = f[0]; A[i] = f[1]; B[i] = f[2] }
            val fa = FloatArray(n); val fb = FloatArray(n); val fl = FloatArray(n)
            for (i in 0 until n) {
                val trust = (min(L[i], 100f - L[i]) / 22f).coerceIn(0.12f, 1f)
                fa[i] = A[i] * trust; fb[i] = B[i] * trust; fl[i] = L[i] * LW
            }
            val kk = families.coerceIn(2, 12).coerceAtMost(n)
            // k-means++ (seeded: the same families every time) and Lloyd steps
            val rnd = Random(12345)
            val ca = FloatArray(kk); val cb = FloatArray(kk); val cl = FloatArray(kk)
            var pick0 = rnd.nextInt(n)
            ca[0] = fa[pick0]; cb[0] = fb[pick0]; cl[0] = fl[pick0]
            val d2 = FloatArray(n) { Float.MAX_VALUE }
            for (c in 1 until kk) {
                var total = 0.0
                for (i in 0 until n) {
                    val d = sq(fa[i] - ca[c - 1]) + sq(fb[i] - cb[c - 1]) + sq(fl[i] - cl[c - 1])
                    if (d < d2[i]) d2[i] = d
                    total += d2[i]
                }
                var pick = rnd.nextDouble() * total
                pick0 = n - 1
                for (i in 0 until n) { pick -= d2[i]; if (pick <= 0) { pick0 = i; break } }
                ca[c] = fa[pick0]; cb[c] = fb[pick0]; cl[c] = fl[pick0]
            }
            val label = IntArray(n)
            repeat(20) {
                ensureActive()       // (a newer setting replaced this build: stop)
                for (i in 0 until n) {
                    var best = Float.MAX_VALUE; var bi = 0
                    for (c in 0 until kk) {
                        val d = sq(fa[i] - ca[c]) + sq(fb[i] - cb[c]) + sq(fl[i] - cl[c])
                        if (d < best) { best = d; bi = c }
                    }
                    label[i] = bi
                }
                val sa = FloatArray(kk); val sb = FloatArray(kk); val sl = FloatArray(kk); val cnt = IntArray(kk)
                for (i in 0 until n) { val c = label[i]; sa[c] += fa[i]; sb[c] += fb[i]; sl[c] += fl[i]; cnt[c]++ }
                for (c in 0 until kk) if (cnt[c] > 0) { ca[c] = sa[c] / cnt[c]; cb[c] = sb[c] / cnt[c]; cl[c] = sl[c] / cnt[c] }
            }
            val famL = FloatArray(kk); val famA = FloatArray(kk); val famB = FloatArray(kk); val counts = FloatArray(kk)
            for (i in 0 until n) { val c = label[i]; famL[c] += L[i]; famA[c] += A[i]; famB[c] += B[i]; counts[c]++ }
            for (c in 0 until kk) { val s = max(1f, counts[c]); famL[c] /= s; famA[c] /= s; famB[c] /= s }
            val hueToDeg = targets(famA, famB, counts, spread, turn, harmony, variant)
            val hueTo = FloatArray(kk) { Math.toRadians(hueToDeg[it].toDouble()).toFloat() }
            val turnBy = FloatArray(kk) { hueTo[it] - atan2(famB[it], famA[it]) }
            val order = (0 until kk).sortedBy { famL[it] }
            val rank = IntArray(kk).also { r -> order.forEachIndexed { j, i -> r[i] = j } }
            val centres = FloatArray(kk * 3).also { c -> for (i in 0 until kk) { c[i * 3] = ca[i]; c[i * 3 + 1] = cb[i]; c[i * 3 + 2] = cl[i] } }
            RulesModel(kk, centres, famL, famA, famB, hueTo, turnBy, rank)
        }

        private fun sq(v: Float) = v * v
        private const val LW = 0.35f

        /** The desktop's _toon_targets: each family's replacement hue, degrees. */
        fun targets(famA: FloatArray, famB: FloatArray, counts: FloatArray, spread: Float, turn: Float,
                    harmony: Harmony, variant: Int): FloatArray {
            val k = famA.size
            var hue = FloatArray(k) { ((Math.toDegrees(atan2(famB[it], famA[it]).toDouble()) + 360.0) % 360.0).toFloat() }
            val chroma = FloatArray(k) { hypot(famA[it], famB[it]) }
            val colourful = (0 until k).filter { chroma[it] >= 6f }
            val complement = if (colourful.isNotEmpty()) {
                val main = colourful.maxBy { counts[it] * chroma[it] }
                (hue[main] + 180f) % 360f
            } else 330f
            for (i in 0 until k) if (chroma[i] < 1.5f) hue[i] = complement
            val mainHue = (complement + 180f) % 360f
            val rng = if (variant > 0) Random(variant * 7919 + k) else null
            val anchors = harmony.anchors
            if (anchors != null) {
                val base = rng?.nextFloat()?.times(360f) ?: mainHue
                val order = (0 until k).sortedBy { ((hue[it] - mainHue) % 360f + 360f) % 360f }.toMutableList()
                if (rng != null) order.shuffle(rng)
                val target = FloatArray(k)
                val fan = 30f * spread
                // np.array_split: the first (k % m) groups one larger
                val m = anchors.size
                var at = 0
                for (g in 0 until m) {
                    val size = k / m + if (g < k % m) 1 else 0
                    for (j in 0 until size) {
                        val i = order[at + j]
                        val off = if (size < 2) 0f else fan * (2f * j / (size - 1) - 1f)
                        target[i] = anchors[g] + base + off
                    }
                    at += size
                }
                return FloatArray(k) { ((target[it] + turn) % 360f + 360f) % 360f }
            }
            if (rng != null) {
                val perm = (0 until k).toMutableList().also { it.shuffle(rng) }
                val throwBy = rng.nextFloat() * 360f
                hue = FloatArray(k) { (hue[perm[it]] + throwBy) % 360f }
            }
            if (k > 1 && spread > 0f) {
                val order = (0 until k).sortedBy { hue[it] }
                val step = 360f / k
                var sx = 0.0; var sy = 0.0
                order.forEachIndexed { j, i ->
                    val d = Math.toRadians((hue[i] - j * step).toDouble()); sx += cos(d); sy += sin(d)
                }
                val offset = Math.toDegrees(atan2(sy / k, sx / k)).toFloat()
                val moved = hue.copyOf()
                order.forEachIndexed { j, i ->
                    val target = ((j * step + offset) % 360f + 360f) % 360f
                    val move = ((target - hue[i] + 180f) % 360f + 360f) % 360f - 180f
                    moved[i] = hue[i] + spread * move
                }
                hue = moved
            }
            return FloatArray(k) { ((hue[it] + turn) % 360f + 360f) % 360f }
        }
    }
}

/** sRGB <-> CIE Lab (D65), as the shader's. */
object ColourLab {
    private fun toLinear(c: Float) = if (c <= 0.04045f) c / 12.92f else ((c + 0.055f) / 1.055f).pow(2.4f)
    private fun toSrgb(c: Float) = if (c <= 0.0031308f) 12.92f * c else 1.055f * c.pow(1f / 2.4f) - 0.055f
    private fun fwd(t: Float) = if (t > 0.008856f) t.pow(1f / 3f) else 7.787f * t + 16f / 116f
    private fun inv(t: Float) = if (t > 0.206893f) t * t * t else (t - 16f / 116f) / 7.787f

    fun fromArgb(c: Int, out: FloatArray) {
        val r = toLinear(((c shr 16) and 255) / 255f); val g = toLinear(((c shr 8) and 255) / 255f); val b = toLinear((c and 255) / 255f)
        val x = (0.4124f * r + 0.3576f * g + 0.1805f * b) / 0.95047f
        val y = 0.2126f * r + 0.7152f * g + 0.0722f * b
        val z = (0.0193f * r + 0.1192f * g + 0.9505f * b) / 1.08883f
        val fx = fwd(x); val fy = fwd(y); val fz = fwd(z)
        out[0] = 116f * fy - 16f; out[1] = 500f * (fx - fy); out[2] = 200f * (fy - fz)
    }

    fun toArgb(l: Float, a: Float, b: Float): Int {
        val fy = (l + 16f) / 116f
        val x = inv(fy + a / 500f) * 0.95047f; val y = inv(fy); val z = inv(fy - b / 200f) * 1.08883f
        val r = 3.2406f * x - 1.5372f * y - 0.4986f * z
        val g = -0.9689f * x + 1.8758f * y + 0.0415f * z
        val bb = 0.0557f * x - 0.2040f * y + 1.0570f * z
        fun ch(v: Float) = (toSrgb(v.coerceIn(0f, 1f)) * 255f + 0.5f).toInt().coerceIn(0, 255)
        return (0xFF shl 24) or (ch(r) shl 16) or (ch(g) shl 8) or ch(bb)
    }
}
