package com.ovaviewer.app.paint

import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.pow
import kotlin.math.sqrt

/**
 * Pigment mixing: colours mixed like paint, not like light - the desktop's drawing/pigment.py.
 *
 * Mixing light (a plain average of RGB) turns blue and yellow grey; paint turns them green,
 * because each pigment takes light away. As spectral.js does it (Kubelka-Munk): a colour
 * becomes a reflectance curve over 400-700 nm (built from white, cyan, magenta, yellow, red,
 * green and blue curves), the curves mix by their absorption / scattering (K/S), and the
 * result goes back to RGB. What the curves cannot express goes along as a residual, so a
 * colour mixed with itself - or at 0 % and 100 % - comes back exactly. Dark colours are very
 * strong in K/S terms (a touch of black blackens everything), so each side's share is
 * weighted by its lightness (square root), as paint roughly behaves.
 *
 * Speed (a phone, per pixel): the paint model is worked out for the two colours rounded to
 * 5 bits a channel (their K/S curves cached, 32768 of them), and only how paint differs from
 * light there is added to the exact colours' light mix - smooth, so nothing bands, and exact
 * at the ends. Colours nearly alike mix like light (there the two agree).
 */
object Pigment {
    private const val BANDS = 10
    private const val FLOOR = 0.02f
    private const val SAME = 12          // summed |RGB| difference below which light mixing is used

    private val lam = FloatArray(BANDS) { 400f + 300f * it / (BANDS - 1) }
    private fun up(c: Float, w: Float, l: Float) = 1f / (1f + exp(-(l - c) / w))
    private fun down(c: Float, w: Float, l: Float) = 1f - up(c, w, l)
    private fun peak(c: Float, w: Float, l: Float) = exp(-0.5f * ((l - c) / w).let { it * it })

    // reflectance of the primaries: white cyan magenta yellow red green blue
    internal val prim: Array<FloatArray> = Array(7) { k ->
        FloatArray(BANDS) { i ->
            val l = lam[i]
            when (k) {
                0 -> 1f
                1 -> down(575f, 16f, l)
                2 -> down(495f, 16f, l) + up(590f, 14f, l)
                3 -> up(495f, 14f, l)
                4 -> up(595f, 14f, l)
                5 -> up(480f, 15f, l) * down(585f, 15f, l)
                else -> down(505f, 18f, l)
            }.coerceIn(FLOOR, 1f)
        }
    }

    // reflectance -> linear RGB: three broad sensitivities, flat white -> 1, 1, 1
    internal val sense: Array<FloatArray> = run {
        val s = arrayOf(
            FloatArray(BANDS) { peak(605f, 35f, lam[it]) },
            FloatArray(BANDS) { peak(540f, 30f, lam[it]) },
            FloatArray(BANDS) { peak(455f, 25f, lam[it]) },
        )
        for (row in s) { val t = row.sum(); for (i in row.indices) row[i] /= t }
        s
    }

    private val toLinear = FloatArray(256) { v ->
        val c = v / 255f
        if (c <= 0.04045f) c / 12.92f else ((c + 0.055f) / 1.055f).pow(2.4f)
    }
    private val toSrgb = IntArray(4096) { q ->
        val c = q / 4095f
        ((if (c <= 0.0031308f) c * 12.92f else 1.055f * c.pow(1f / 2.4f) - 0.055f) * 255f + 0.5f).toInt().coerceIn(0, 255)
    }

    // per 5-bit colour: K/S (BANDS), residual (3), strength (1); made as needed
    private const val STRIDE = BANDS + 4
    private val latent = FloatArray(32768 * STRIDE)
    private val made = BooleanArray(32768)

    private fun latentOf(key: Int): Int {
        val o = key * STRIDE
        if (made[key]) return o
        val r8 = ((key shr 10) and 31) * 255 / 31
        val g8 = ((key shr 5) and 31) * 255 / 31
        val b8 = (key and 31) * 255 / 31
        val lr = toLinear[r8]; val lg = toLinear[g8]; val lb = toLinear[b8]
        val w = minOf(lr, lg, lb)
        val r = lr - w; val g = lg - w; val b = lb - w
        val c = minOf(g, b); val m = minOf(r, b); val y = minOf(r, g)
        val wts = floatArrayOf(w, c, m, y, r - m - y, g - c - y, b - c - m)
        var sr = 0f; var sg = 0f; var sb = 0f
        for (i in 0 until BANDS) {
            var refl = 0f
            for (k in 0 until 7) refl += wts[k].coerceAtLeast(0f) * prim[k][i]
            refl = refl.coerceIn(FLOOR * 0.5f, 1f)
            latent[o + i] = (1f - refl) * (1f - refl) / (2f * refl)
            sr += refl * sense[0][i]; sg += refl * sense[1][i]; sb += refl * sense[2][i]
        }
        latent[o + BANDS] = lr - sr
        latent[o + BANDS + 1] = lg - sg
        latent[o + BANDS + 2] = lb - sb
        latent[o + BANDS + 3] = sqrt((0.2126f * lr + 0.7152f * lg + 0.0722f * lb).coerceAtLeast(0.002f))
        made[key] = true
        return o
    }

    private fun key(c: Int) = ((((c shr 16) and 255) * 31 + 127) / 255 shl 10) or
        ((((c shr 8) and 255) * 31 + 127) / 255 shl 5) or (((c and 255) * 31 + 127) / 255)

    private fun keyRgb(k: Int): Int = (((k shr 10) and 31) * 255 / 31 shl 16) or (((k shr 5) and 31) * 255 / 31 shl 8) or ((k and 31) * 255 / 31)

    /** The paint model's mix of two 5-bit colours (keys), t of the way to [kb]: 0xRRGGBB. */
    private fun paintMix(ka: Int, kb: Int, t: Float, out: FloatArray) {
        val oa = latentOf(ka); val ob = latentOf(kb)
        val wa = (1f - t) * latent[oa + BANDS + 3]
        val wb = t * latent[ob + BANDS + 3]
        val share = wb / (wa + wb).coerceAtLeast(1e-12f)
        var lr = 0f; var lg = 0f; var lb = 0f
        for (i in 0 until BANDS) {
            val ks = latent[oa + i] + (latent[ob + i] - latent[oa + i]) * share
            val refl = 1f + ks - sqrt(ks * ks + 2f * ks)
            lr += refl * sense[0][i]; lg += refl * sense[1][i]; lb += refl * sense[2][i]
        }
        lr += latent[oa + BANDS] + (latent[ob + BANDS] - latent[oa + BANDS]) * share
        lg += latent[oa + BANDS + 1] + (latent[ob + BANDS + 1] - latent[oa + BANDS + 1]) * share
        lb += latent[oa + BANDS + 2] + (latent[ob + BANDS + 2] - latent[oa + BANDS + 2]) * share
        out[0] = toSrgb[(lr * 4095f + 0.5f).toInt().coerceIn(0, 4095)].toFloat()
        out[1] = toSrgb[(lg * 4095f + 0.5f).toInt().coerceIn(0, 4095)].toFloat()
        out[2] = toSrgb[(lb * 4095f + 0.5f).toInt().coerceIn(0, 4095)].toFloat()
    }

    private val tmp = FloatArray(3)

    /**
     * [a] and [b] (ARGB / 0xRRGGBB, alpha ignored) mixed like paint, [t] of the way to [b].
     * Returns an opaque ARGB colour. (Main thread: one scratch array.)
     */
    fun mix(a: Int, b: Int, t: Float): Int {
        if (t <= 0f || (a and 0xFFFFFF) == (b and 0xFFFFFF)) return a or (0xFF shl 24)
        if (t >= 1f) return b or (0xFF shl 24)
        val ar = (a shr 16) and 255; val ag = (a shr 8) and 255; val ab = a and 255
        val br = (b shr 16) and 255; val bg = (b shr 8) and 255; val bb = b and 255
        // light's mix of the exact colours ...
        var r = ar + (br - ar) * t
        var g = ag + (bg - ag) * t
        var bl = ab + (bb - ab) * t
        if (abs(ar - br) + abs(ag - bg) + abs(ab - bb) > SAME) {
            // ... plus how paint differs from light, for the colours rounded to 5 bits
            val ka = key(a); val kb = key(b)
            if (ka != kb) {
                paintMix(ka, kb, t, tmp)
                val qa = keyRgb(ka); val qb = keyRgb(kb)
                r += tmp[0] - (((qa shr 16) and 255) + ((((qb shr 16) and 255) - ((qa shr 16) and 255)) * t))
                g += tmp[1] - (((qa shr 8) and 255) + ((((qb shr 8) and 255) - ((qa shr 8) and 255)) * t))
                bl += tmp[2] - ((qa and 255) + (((qb and 255) - (qa and 255)) * t))
            }
        }
        return (0xFF shl 24) or ((r + 0.5f).toInt().coerceIn(0, 255) shl 16) or
            ((g + 0.5f).toInt().coerceIn(0, 255) shl 8) or (bl + 0.5f).toInt().coerceIn(0, 255)
    }
}
