package com.ovaviewer.app.paint

import android.graphics.Bitmap
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * ⛰ Impasto: a layer's paint with body, lit like relief - the desktop's drawing/impasto.py.
 *
 * The paint becomes a height map lit from one side, so its strokes stand up from the canvas:
 *  - body: where there is paint (its coverage);
 *  - grooves: the fine streaks in the paint (bristle gaps, the colour each hair carried) - the
 *    paint's brightness less a blur of it;
 *  - edges: a rim just inside each stroke's outline - coverage its own wider blur has not
 *    caught up with.
 * A normal from the height's slopes (Sobel), light from the top left 45° up, and a highlight
 * for gloss. Flat paint keeps its colour exactly; only slopes darken or catch the light.
 *
 * On the CPU over the part of the layer that has paint; the caller keeps the result and does
 * it again only when the paint or the settings change (after a stroke, off the main thread).
 * The blurs are box blurs run twice (close to the desktop's Gaussians).
 */
object Impasto {
    private const val GROOVES = 0.6f
    private const val EDGES = 0.35f
    private const val EDGE_WIDTH = 6f       // picture px
    private const val LIGHT_DEG = 225f      // from the top left
    private const val SHINE = 40f
    /** How far the lighting of a pixel reads round it (blurs 2 × 7 + 2 × 3, smoothing, slope) - with room. */
    private const val HALO = 40
    /** How far a changed pixel changes the lighting round it (a region relit is grown by this). */
    const val REACH = 24

    /** The box (x0, y0, x1, y1) where [a] and [b] differ, grown by [REACH], or null if they don't. */
    fun changed(a: IntArray, b: IntArray, w: Int, h: Int): IntArray? {
        var x0 = w; var y0 = h; var x1 = -1; var y1 = -1
        for (y in 0 until h) {
            val row = y * w
            var first = -1; var last = -1
            for (x in 0 until w) if (a[row + x] != b[row + x]) { if (first < 0) first = x; last = x }
            if (first >= 0) {
                if (first < x0) x0 = first; if (last > x1) x1 = last
                if (y < y0) y0 = y; y1 = y
            }
        }
        if (x1 < 0) return null
        return intArrayOf(max(0, x0 - REACH), max(0, y0 - REACH), min(w - 1, x1 + REACH), min(h - 1, y1 + REACH))
    }

    /**
     * [px] (the layer's straight ARGB pixels, w × h) lit as impasto into [out] (same size).
     * [depth], [gloss]: 0..1.
     */
    fun light(px: IntArray, w: Int, h: Int, depth: Float, gloss: Float, out: IntArray, region: IntArray? = null) {
        // [region] (x0, y0, x1, y1): only that part of [out] is made again (the rest kept) - a
        // stroke relights its own neighbourhood, not the whole layer (0.5 s on 2048 × 1536)
        val rx0 = region?.get(0) ?: 0; val ry0 = region?.get(1) ?: 0
        val rx1 = region?.get(2) ?: (w - 1); val ry1 = region?.get(3) ?: (h - 1)
        for (y in ry0..ry1) System.arraycopy(px, y * w + rx0, out, y * w + rx0, rx1 - rx0 + 1)
        // what the lighting there reads: the region and a margin round it (the blurs' reach)
        val wx0 = max(0, rx0 - HALO); val wy0 = max(0, ry0 - HALO)
        val wx1 = min(w - 1, rx1 + HALO); val wy1 = min(h - 1, ry1 + HALO)
        // the part with paint, and a margin for the blurs
        var x0 = w; var y0 = h; var x1 = -1; var y1 = -1
        for (y in wy0..wy1) {
            val row = y * w
            for (x in wx0..wx1) if (px[row + x] ushr 24 != 0) {
                if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y
            }
        }
        if (x1 < 0) return
        val pad = (EDGE_WIDTH * 3).toInt() + 2
        x0 = max(wx0, x0 - pad); y0 = max(wy0, y0 - pad); x1 = min(wx1, x1 + pad); y1 = min(wy1, y1 + pad)
        val cw = x1 - x0 + 1; val ch = y1 - y0 + 1
        val n = cw * ch
        val a = Scratch.f(0, n); val g = Scratch.f(1, n); val ab = Scratch.f(2, n); val gb = Scratch.f(3, n)
        for (y in 0 until ch) for (x in 0 until cw) {
            val c = px[(y0 + y) * w + x0 + x]
            val al = (c ushr 24) / 255f
            a[y * cw + x] = al
            // the brightness of the paint as laid (premultiplied, as the desktop reads it)
            g[y * cw + x] = (0.299f * ((c shr 16) and 255) + 0.587f * ((c shr 8) and 255) + 0.114f * (c and 255)) / 255f * al
        }
        blur(a, ab, cw, ch, EDGE_WIDTH)
        blur(g, gb, cw, ch, 2.5f)
        // height, in place of g
        for (i in 0 until n) {
            val al = a[i]
            g[i] = al + 2.2f * GROOVES * (g[i] - gb[i]) + 2.5f * EDGES * max(al - ab[i], 0f) * al
        }
        // smoothed a pixel: the thin hairs of a bristle stroke are short overlapping pieces, and
        // their overlaps lit as tiny bumps (a dotted look); the desktop lights a separate
        // thickness map instead
        box(g, ab, cw, ch, 1)
        val hgt = ab
        val bump = 6f * depth / 8f
        val az = Math.toRadians(LIGHT_DEG.toDouble()).toFloat(); val el = Math.toRadians(45.0).toFloat()
        val lx = cos(az) * cos(el); val ly = sin(az) * cos(el); val lz = sin(el)
        var hx = lx; var hy = ly; var hz = lz + 1f
        val hn = sqrt(hx * hx + hy * hy + hz * hz); hx /= hn; hy /= hn; hz /= hn
        val gl = 1.6f * gloss
        val flat = hz.pow(SHINE)
        for (y in max(0, ry0 - y0)..min(ch - 1, ry1 - y0)) {
            val ym = max(y - 1, 0) * cw; val yy = y * cw; val yp = min(y + 1, ch - 1) * cw
            for (x in max(0, rx0 - x0)..min(cw - 1, rx1 - x0)) {
                val idx = (y0 + y) * w + x0 + x
                val c = px[idx]
                val al8 = c ushr 24
                if (al8 == 0) continue
                val xm = max(x - 1, 0); val xp = min(x + 1, cw - 1)
                val gx = ((hgt[ym + xp] + 2f * hgt[yy + xp] + hgt[yp + xp]) - (hgt[ym + xm] + 2f * hgt[yy + xm] + hgt[yp + xm])) * bump
                val gy = ((hgt[yp + xm] + 2f * hgt[yp + x] + hgt[yp + xp]) - (hgt[ym + xm] + 2f * hgt[ym + x] + hgt[ym + xp])) * bump
                val inv = 1f / sqrt(gx * gx + gy * gy + 1f)
                val nx = -gx * inv; val ny = -gy * inv; val nz = inv
                val shade = max(1f + (nx * lx + ny * ly + nz * lz - lz) / lz, 0.25f)
                var sp = 0f
                if (gl > 0f) {
                    val s = max(nx * hx + ny * hy + nz * hz, 0f)
                    sp = max(s.pow(SHINE) - flat, 0f) * gl * 255f
                }
                val r = min(((c shr 16) and 255) * shade + sp, 255f)
                val gg = min(((c shr 8) and 255) * shade + sp, 255f)
                val b = min((c and 255) * shade + sp, 255f)
                out[idx] = (al8 shl 24) or ((r + 0.5f).toInt() shl 16) or ((gg + 0.5f).toInt() shl 8) or (b + 0.5f).toInt()
            }
        }
    }

    /** [layer] lit as impasto, a new bitmap (for saving). */
    fun lit(layer: PaintLayer): Bitmap {
        val b = layer.bitmap
        val w = b.width; val h = b.height
        val px = IntArray(w * h).also { b.getPixels(it, 0, w, 0, 0, w, h) }
        RealPaint.applyTooth(px, w, h, 0, 0, w, h)        // 🧵 (as on screen)
        val out = IntArray(w * h)
        light(px, w, h, layer.impastoDepth, layer.impastoGloss, out)
        return Bitmap.createBitmap(out, w, h, Bitmap.Config.ARGB_8888)
    }

    /** A blur close to a Gaussian of [sigma]: a box blur, twice, across then down (running sums). */
    private fun blur(src: FloatArray, dst: FloatArray, w: Int, h: Int, sigma: Float) {
        val r = max(1, (sigma * 1.2f).toInt())
        val t = Scratch.f(4, w * h)
        box(src, t, w, h, r); box(t, dst, w, h, r)
    }

    private fun box(src: FloatArray, dst: FloatArray, w: Int, h: Int, r: Int) {
        val t = Scratch.f(5, w * h)
        val n = 2 * r + 1
        for (y in 0 until h) {
            val row = y * w
            var s = 0f
            for (k in -r..r) s += src[row + k.coerceIn(0, w - 1)]
            for (x in 0 until w) {
                t[row + x] = s / n
                s += src[row + (x + r + 1).coerceIn(0, w - 1)] - src[row + (x - r).coerceIn(0, w - 1)]
            }
        }
        for (x in 0 until w) {
            var s = 0f
            for (k in -r..r) s += t[k.coerceIn(0, h - 1) * w + x]
            for (y in 0 until h) {
                dst[y * w + x] = s / n
                s += t[(y + r + 1).coerceIn(0, h - 1) * w + x] - t[(y - r).coerceIn(0, h - 1) * w + x]
            }
        }
    }

    /** Float arrays kept from one lighting to the next (one worker at a time). */
    private object Scratch {
        private val arrays = arrayOfNulls<FloatArray>(6)
        fun f(i: Int, n: Int): FloatArray {
            val a = arrays[i]
            if (a != null && a.size >= n) return a
            return FloatArray(n).also { arrays[i] = it }
        }
    }
}
