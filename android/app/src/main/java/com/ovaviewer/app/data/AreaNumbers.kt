package com.ovaviewer.app.data

import android.graphics.Bitmap
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow

/** A number written on an area: where (0..1 of the picture), which, and dark or light ink. */
data class AreaNumber(val x: Float, val y: Float, val number: Int, val darkInk: Boolean)

/**
 * Numbers on the areas (the desktop's _draw_value_numbers / _draw_area_numbers): the picture,
 * at most [EDGE] px, labelled per pixel (a value band, a colour group, a rule family), cleaned of
 * specks; each of the biggest areas gets its number at its most inward point (a distance
 * transform), where there is room for it.
 */
object AreaNumbers {
    private const val EDGE = 360
    private const val MAX_AREAS = 60

    /** Labels 0..n-1 per pixel of [small] by [labelOf]; [light] tells dark from light ink. */
    suspend fun place(small: Bitmap, labelOf: (Int) -> Int, light: (Int) -> Boolean): List<AreaNumber> =
        withContext(Dispatchers.Default) {
            val w = small.width; val h = small.height
            val px = IntArray(w * h)
            small.getPixels(px, 0, w, 0, 0, w, h)
            var lab = IntArray(w * h) { labelOf(px[it]) }
            // specks out: a 3×3 majority, twice (the desktop's median of 5)
            repeat(2) { lab = majority(lab, w, h) }
            val seen = BooleanArray(w * h)
            val areas = ArrayList<IntArray>()
            val queue = IntArray(w * h)
            for (start in 0 until w * h) {
                if (seen[start]) continue
                val l = lab[start]
                var head = 0; var tail = 0
                queue[tail++] = start; seen[start] = true
                while (head < tail) {
                    val i = queue[head++]
                    val x = i % w; val y = i / w
                    if (x > 0) { val j = i - 1; if (!seen[j] && lab[j] == l) { seen[j] = true; queue[tail++] = j } }
                    if (x < w - 1) { val j = i + 1; if (!seen[j] && lab[j] == l) { seen[j] = true; queue[tail++] = j } }
                    if (y > 0) { val j = i - w; if (!seen[j] && lab[j] == l) { seen[j] = true; queue[tail++] = j } }
                    if (y < h - 1) { val j = i + w; if (!seen[j] && lab[j] == l) { seen[j] = true; queue[tail++] = j } }
                }
                if (tail >= 12) areas.add(queue.copyOf(tail))
            }
            areas.sortByDescending { it.size }
            val font = max(3f, max(w, h) / 100f * 1.6f)       // the room a number needs, px of the copy
            val out = ArrayList<AreaNumber>()
            val dist = FloatArray(w * h)
            for (area in areas.take(MAX_AREAS)) {
                // distance to the area's edge (or the picture's): two chamfer passes over its box
                var x0 = w; var y0 = h; var x1 = 0; var y1 = 0
                for (i in area) { val x = i % w; val y = i / w; x0 = min(x0, x); y0 = min(y0, y); x1 = max(x1, x); y1 = max(y1, y) }
                val l = lab[area[0]]
                for (y in y0..y1) for (x in x0..x1) dist[y * w + x] = if (lab[y * w + x] == l) 1e6f else 0f
                fun d(x: Int, y: Int) = if (x < 0 || y < 0 || x >= w || y >= h) 0f else dist[y * w + x]
                for (y in y0..y1) for (x in x0..x1) {
                    val i = y * w + x
                    if (dist[i] == 0f) continue
                    dist[i] = min(dist[i], min(d(x - 1, y) + 1f, d(x, y - 1) + 1f))
                    dist[i] = min(dist[i], min(d(x - 1, y - 1), d(x + 1, y - 1)) + 1.414f)
                }
                for (y in y1 downTo y0) for (x in x1 downTo x0) {
                    val i = y * w + x
                    if (dist[i] == 0f) continue
                    dist[i] = min(dist[i], min(d(x + 1, y) + 1f, d(x, y + 1) + 1f))
                    dist[i] = min(dist[i], min(d(x + 1, y + 1), d(x - 1, y + 1)) + 1.414f)
                }
                var best = -1f; var bi = area[0]
                for (i in area) if (dist[i] > best) { best = dist[i]; bi = i }
                if (best < font) continue           // no room for a number in it
                out.add(AreaNumber((bi % w + 0.5f) / w, (bi / w + 0.5f) / h, l + 1, light(l)))
            }
            out
        }

    private fun majority(lab: IntArray, w: Int, h: Int): IntArray {
        val out = lab.copyOf()
        val counts = HashMap<Int, Int>(9)
        for (y in 1 until h - 1) for (x in 1 until w - 1) {
            counts.clear()
            for (j in -1..1) for (i in -1..1) { val v = lab[(y + j) * w + x + i]; counts[v] = (counts[v] ?: 0) + 1 }
            var bv = lab[y * w + x]; var bc = 0
            for ((v, c) in counts) if (c > bc) { bc = c; bv = v }
            out[y * w + x] = bv
        }
        return out
    }

    /** [bitmap] at most [EDGE] px. */
    fun small(bitmap: Bitmap): Bitmap {
        val s = EDGE.toFloat() / max(bitmap.width, bitmap.height)
        return if (s >= 1f) bitmap
        else Bitmap.createScaledBitmap(bitmap, max(1, (bitmap.width * s).toInt()), max(1, (bitmap.height * s).toInt()), true)
    }

    // -- the labels, as the shader draws the areas -------------------------------------------

    private fun lin(c: Float) = if (c <= 0.04045f) c / 12.92f else ((c + 0.055f) / 1.055f).pow(2.4f)

    /** The shader's steps before the value filter: grayscale, contrast, brightness (gamma). */
    fun shown(argb: Int, gray: Boolean, contrast: Float, gammaExp: Float, out: FloatArray) {
        var r = ((argb shr 16) and 255) / 255f; var g = ((argb shr 8) and 255) / 255f; var b = (argb and 255) / 255f
        if (gray) { val y = 0.2126f * r + 0.7152f * g + 0.0722f * b; r = y; g = y; b = y }
        fun c(v: Float) = ((v - 0.5f) * contrast + 0.5f).coerceIn(0f, 1f).pow(gammaExp)
        out[0] = c(r); out[1] = c(g); out[2] = c(b)
    }

    /** ◑ The value band (0 = black) of a shown colour: true values (L*) or luma, as the shader. */
    fun valueBand(rgb: FloatArray, n: Int, trueValues: Boolean): Int {
        return if (trueValues) {
            val y = 0.2126f * lin(rgb[0]) + 0.7152f * lin(rgb[1]) + 0.0722f * lin(rgb[2])
            val l = if (y > 216f / 24389f) 116f * Math.cbrt(y.toDouble()).toFloat() - 16f else y * 24389f / 27f
            (l * (n - 1) / 100f + 0.5f).toInt().coerceIn(0, n - 1)
        } else {
            min(((0.2126f * rgb[0] + 0.7152f * rgb[1] + 0.0722f * rgb[2]) * n).toInt(), n - 1)
        }
    }

    /** The nearest colour group (the palette sorted dark to light, so index = number - 1). */
    fun groupOf(argb: Int, palette: FloatArray): Int {
        val r = ((argb shr 16) and 255) / 255f; val g = ((argb shr 8) and 255) / 255f; val b = (argb and 255) / 255f
        var best = Float.MAX_VALUE; var bi = 0
        for (i in 0 until palette.size / 3) {
            val dr = r - palette[i * 3]; val dg = g - palette[i * 3 + 1]; val db = b - palette[i * 3 + 2]
            val d = dr * dr + dg * dg + db * db
            if (d < best) { best = d; bi = i }
        }
        return bi
    }

    /** 🍭 The rule family's number - 1 (dark to light), as the shader's famIndex. */
    fun familyOf(argb: Int, rules: RulesModel, tmp: FloatArray): Int {
        ColourLab.fromArgb(argb, tmp)
        val trust = (min(tmp[0], 100f - tmp[0]) / 22f).coerceIn(0.12f, 1f)
        val fa = tmp[1] * trust; val fb = tmp[2] * trust; val fl = tmp[0] * 0.35f
        var best = Float.MAX_VALUE; var bi = 0
        for (i in 0 until rules.k) {
            val d = (fa - rules.centres[i * 3]).let { it * it } + (fb - rules.centres[i * 3 + 1]).let { it * it } +
                (fl - rules.centres[i * 3 + 2]).let { it * it }
            if (d < best) { best = d; bi = i }
        }
        return rules.rank[bi]
    }
}
