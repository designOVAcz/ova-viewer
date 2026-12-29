package com.ovaviewer.app.paint

import android.graphics.Bitmap
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sqrt

/**
 * ⛰ How an impasto layer is lit (its sliders): [depth] 0..2, the rest 0..1. As the desktop's
 * impasto settings (drawing/impasto.py DEFAULTS), in its units divided by 100.
 */
class ImpastoLook(
    val depth: Float, val grooves: Float, val gloss: Float,
    val canvas: Float, val cover: Float, val shadow: Float, val wet: Float,
) {
    /** One number for all of it (what the light was made for). */
    fun key(): Int {
        var k = 0
        for (v in floatArrayOf(depth / 2f, grooves, gloss, canvas, cover, shadow, wet)) k = k * 31 + (v.coerceIn(0f, 1f) * 199).toInt()
        return k
    }

    companion object {
        /** Heavy, glossy oil (the desktop's "Thick oil" look, impasto.THICK_OIL). */
        val THICK_OIL = ImpastoLook(1.2f, 0.75f, 0.6f, 0.5f, 0.9f, 0.6f, 0f)
        /** The quiet look a layer starts with. */
        val LOW_RELIEF = ImpastoLook(0.5f, 0.6f, 0.25f, 0.5f, 0.85f, 0.35f, 0f)
    }
}

/**
 * ⛰ Impasto: a layer's paint with body, lit like relief - the desktop's drawing/impasto.py and
 * GpuView's impasto shader, on the phone's paint (which keeps no thickness map: the paint's
 * coverage stands for its thickness - opaque paint is thick, a glaze thin).
 *
 * The relief is a paste, not the paint speck by speck (lit one by one, the specks of a dry
 * stroke or a sparse tip were grit and foil): the coverage run together over several px (the
 * body), the brush's marks in that shallower, single specks a trace; a raised rim along a
 * stroke's edge; low ridges where the colour changes over a few px (strokes over strokes -
 * never pixel to pixel: with Colour jitter every speck would be a ridge); the canvas's threads
 * standing in thin paint. Lit from the top left, 40° up:
 *  - a flank turned to the light a little lighter, one turned away clearly darker; hollows
 *    darker; the shadow thick paint casts away from the light (Shadow);
 *  - thin paint a film (little relief of its own), no slope a cliff;
 *  - the shine (Gloss) off the paint's own forms only - crests and rims of thick paint;
 *  - 🧵 Cover: thick paint hides the canvas's weave (laid over the whole picture after the
 *    layers, RealPaint.drawCanvas): the paint is given back what the weave takes out of it.
 *
 * [GlLight] is the same on the graphics card, kernel for kernel (the checks compare them). Here
 * on the CPU: the fallback, and the file saved. Only the part of the layer with paint, and
 * only the [region] that changed, is done.
 */
object Impasto {
    /** How far the lighting of a pixel reads round it (blurs 12 + 12, the 3 × 3, slopes, shadow) - with room. */
    const val HALO = 48
    /** How far a changed pixel changes the lighting round it (a region relit is grown by this). */
    const val REACH = 28

    // the blurs: triangles (a box run twice), half-widths in px
    const val MID = 6
    const val BODY = 12
    const val LUM_MID = 4
    /** The shadow's steps towards the light (diagonal, px). */
    val SHADOW_STEPS = intArrayOf(2, 4, 7, 11)

    const val EDGES = 0.75f         // the raised rim along a stroke's edge
    const val WEAVE = 0.5f          // the threads' height at Canvas 100 %
    const val SHADOW = 0.55f        // a full shadow's darkness at Shadow 100 %
    const val MELT = 0.9f           // how much of the fine relief Wet 100 % takes
    // from the top left, 40° up (as the desktop's LIGHT_UP)
    const val LX = -0.5416752f
    const val LY = -0.5416752f
    const val LZ = 0.6427876f

    fun bump(depth: Float) = 5f * depth / 8f       // (Sobel's weights sum to 8)
    fun reach(depth: Float) = 20f * depth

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

    private fun smooth(e0: Float, e1: Float, x: Float): Float {
        val t = ((x - e0) / (e1 - e0)).coerceIn(0f, 1f)
        return t * t * (3f - 2f * t)
    }

    /** How thick paint of coverage [a] counts: 0 a thin coat (in the weave) .. 1 it fills the weave. */
    fun thick(a: Float) = smooth(0.3f, 0.85f, a)

    /**
     * [px] (the layer's straight ARGB pixels, w × h, with the canvas's tooth) lit as impasto into
     * [out] (same size). [region] (x0, y0, x1, y1): only that part of [out] is made again (the
     * rest kept). [amount]: how much of the canvas's weave is shown over the painting (it fades
     * when the threads get finer than ~1.2 screen px - RealPaint.drawCanvas): what Cover gives back.
     */
    fun light(px: IntArray, w: Int, h: Int, look: ImpastoLook, out: IntArray, region: IntArray? = null,
              amount: Float = RealPaint.shownAmount, thick: ByteArray? = null,
              level: Int = RealPaint.shownLevel) {
        val rx0 = region?.get(0) ?: 0; val ry0 = region?.get(1) ?: 0
        val rx1 = region?.get(2) ?: (w - 1); val ry1 = region?.get(3) ?: (h - 1)
        for (y in ry0..ry1) System.arraycopy(px, y * w + rx0, out, y * w + rx0, rx1 - rx0 + 1)
        // what the lighting there reads: the region and a margin round it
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
        val pad = BODY * 2 + 6
        x0 = max(wx0, x0 - pad); y0 = max(wy0, y0 - pad); x1 = min(wx1, x1 + pad); y1 = min(wy1, y1 + pad)
        val cw = x1 - x0 + 1; val ch = y1 - y0 + 1
        val n = cw * ch
        val a = Scratch.f(0, n); val lp = Scratch.f(1, n)
        for (y in 0 until ch) for (x in 0 until cw) {
            val c = px[(y0 + y) * w + x0 + x]
            // ⛰ the paint's height: its coverage times how thick it stands there (ThickMap; none: as the coverage says)
            val tk = if (thick != null) (thick[(y0 + y) * w + x0 + x].toInt() and 255) / 128f else 1f
            val al = (c ushr 24) / 255f * tk
            a[y * cw + x] = al
            // the paint's brightness as laid (premultiplied)
            lp[y * cw + x] = (0.299f * ((c shr 16) and 255) + 0.587f * ((c shr 8) and 255) + 0.114f * (c and 255)) / 255f * al
        }
        val aMid = Scratch.f(2, n); val aBody = Scratch.f(3, n); val lMid = Scratch.f(4, n); val lBody = Scratch.f(5, n)
        tri(a, aMid, cw, ch, MID); tri(a, aBody, cw, ch, BODY)
        tri(lp, lMid, cw, ch, LUM_MID); tri(lp, lBody, cw, ch, BODY)
        // 🧵 the canvas's threads under each pixel (for Canvas), the weave laid over the painting (for Cover)
        val threads: IntArray? = if (look.canvas > 0f && RealPaint.toothOn)
            IntArray(n).also { RealPaint.heightsInto(it, cw, ch, x0, y0, w, h) } else null
        val gain = coverGain(amount)
        val weave: IntArray? = if (look.cover > 0f && gain > 0f) IntArray(n).also { RealPaint.reliefInto(it, cw, ch, x0, y0, w, h, level) } else null

        // the relief, and the paint's own forms (the middle blur) and body - as GlLight's HEIGHT
        val rel = Scratch.f(6, n)
        val melt = MELT * look.wet
        val detail = 0.25f + 0.9f * look.grooves
        for (y in 0 until ch) {
            val ym = max(y - 1, 0) * cw; val yy = y * cw; val yp = min(y + 1, ch - 1) * cw
            for (x in 0 until cw) {
                val xm = max(x - 1, 0); val xp = min(x + 1, cw - 1)
                var fine = (a[ym + xm] + a[ym + x] + a[ym + xp] + a[yy + xm] + a[yy + x] + a[yy + xp] +
                    a[yp + xm] + a[yp + x] + a[yp + xp]) / 9f
                val i = yy + x
                val body = aBody[i]
                var mid = aMid[i]
                fine += (body - fine) * melt; mid += (body - mid) * melt
                var r = body + 0.75f * (mid - body) + 0.35f * detail * (fine - mid)
                r += EDGES * max(mid - body, 0f) * min(mid * 3f, 1f)
                val lm = lMid[i] / max(aMid[i], 0.05f); val lb = lBody[i] / max(aBody[i], 0.05f)
                r += 0.5f * look.grooves * (1f - melt) * (lm - lb).coerceIn(-0.08f, 0.08f) * mid
                if (threads != null) r += WEAVE * look.canvas * ((threads[i] and 255) / 255f - 0.5f) * (1f - thick(body))
                rel[i] = r
                aMid[i] = mid           // (melted: the forms the shine and the shadow read)
            }
        }

        val bump = bump(look.depth)
        val reach = reach(look.depth)
        val occl = 3f * look.depth + 0.5f
        var hx = LX; var hy = LY; var hz = LZ + 1f
        val hn = sqrt(hx * hx + hy * hy + hz * hz); hx /= hn; hy /= hn; hz /= hn
        val flat28 = hz.pow(28f); val flat90 = hz.pow(90f)
        val level = (LZ + 0.45f) / 1.45f
        val gloss = 1.6f * look.gloss
        for (y in max(0, ry0 - y0)..min(ch - 1, ry1 - y0)) {
            val ym = max(y - 1, 0) * cw; val yy = y * cw; val yp = min(y + 1, ch - 1) * cw
            for (x in max(0, rx0 - x0)..min(cw - 1, rx1 - x0)) {
                val idx = (y0 + y) * w + x0 + x
                val c = px[idx]
                val al8 = c ushr 24
                if (al8 == 0) continue
                val i = yy + x
                val xm = max(x - 1, 0); val xp = min(x + 1, cw - 1)
                var gx = ((rel[ym + xp] + 2f * rel[yy + xp] + rel[yp + xp]) - (rel[ym + xm] + 2f * rel[yy + xm] + rel[yp + xm])) * bump
                var gy = ((rel[yp + xm] + 2f * rel[yp + x] + rel[yp + xp]) - (rel[ym + xm] + 2f * rel[ym + x] + rel[ym + xp])) * bump
                val mid = aMid[i]; val body = aBody[i]
                // thin paint is a film; no slope is a cliff
                val film = 0.3f + 0.7f * thick(mid)
                gx *= film; gy *= film
                val ease = 1f / sqrt(1f + (gx * gx + gy * gy) / 2.25f)
                gx *= ease; gy *= ease
                val inv = 1f / sqrt(gx * gx + gy * gy + 1f)
                val ndl = (-gx * LX - gy * LY + LZ) * inv
                val now = max((ndl + 0.45f) / 1.45f, 0f)
                val turn = (now - level) / level
                var shade = 1f + (if (turn > 0f) 0.45f else 0.9f) * turn
                shade *= 1f - 0.38f * ((body - rel[i]) * occl).coerceIn(0f, 1f)
                shade = shade.coerceIn(0.5f, 1.2f)
                if (look.shadow > 0f) {
                    var sh = 0f
                    for (k in SHADOW_STEPS) {
                        val up = aMid[max(y - k, 0) * cw + max(x - k, 0)]
                        val d = k * 1.4142135f
                        sh = max(sh, (((up - mid) * reach - d) / (0.6f * d + 2f)).coerceIn(0f, 1f))
                    }
                    shade *= 1f - SHADOW * look.shadow * sh
                }
                var sp = 0f
                if (gloss > 0f) {
                    // the shine off the paint's forms (the middle blur), on crests and rims of thick paint
                    val sx = ((aMid[ym + xp] + 2f * aMid[yy + xp] + aMid[yp + xp]) - (aMid[ym + xm] + 2f * aMid[yy + xm] + aMid[yp + xm])) * bump
                    val sy = ((aMid[yp + xm] + 2f * aMid[yp + x] + aMid[yp + xp]) - (aMid[ym + xm] + 2f * aMid[ym + x] + aMid[ym + xp])) * bump
                    val crest = smooth(0.35f, 0.75f, ((mid - body) * 6f + 0.5f).coerceIn(0f, 1f)) * (0.15f + 0.85f * thick(mid))
                    if (crest > 0f) {
                        val ndh = max((-sx * hx - sy * hy + hz) / sqrt(sx * sx + sy * sy + 1f), 0f)
                        val ndh2 = max((-1.8f * sx * hx - 1.8f * sy * hy + hz) / sqrt(3.24f * (sx * sx + sy * sy) + 1f), 0f)
                        sp = (0.12f * max(ndh.pow(28f) - flat28, 0f) + 1.1f * max(ndh2.pow(90f) - flat90, 0f)) * gloss * crest
                    }
                }
                val al = al8 / 255f
                var r = min(((c shr 16) and 255) / 255f * shade + sp, 1f) * al
                var g = min(((c shr 8) and 255) / 255f * shade + sp, 1f) * al
                var b = min((c and 255) / 255f * shade + sp, 1f) * al
                if (weave != null) {
                    // 🧵 Cover: what the weave laid over the painting takes out, given back
                    // as far as the paint is thick
                    val s = (weave[i] / 16f - 128f) / 128f       // (in 1/16 of a grey level: reliefInto)
                    val wa = abs(s) * gain
                    val wc = if (s > 0f) wa else 0f
                    val cov = look.cover * thick(body)
                    val back = 1f / max(1f - wa, 0.2f)
                    val keep = (1f - wa * (1f - cov)) * back
                    val take = wc * cov * al * back
                    r = (r * keep - take).coerceIn(0f, al); g = (g * keep - take).coerceIn(0f, al); b = (b * keep - take).coerceIn(0f, al)
                }
                // (straight again, as the layer's pixels are)
                val k = if (al > 0f) 255f / al else 0f
                out[idx] = (al8 shl 24) or (min(255f, r * k + 0.5f).toInt() shl 16) or
                    (min(255f, g * k + 0.5f).toInt() shl 8) or min(255f, b * k + 0.5f).toInt()
            }
        }
    }

    /** How strongly the weave laid over the painting shows, as RealPaint.overlay has it, at [amount]. */
    fun coverGain(amount: Float): Float =
        if (RealPaint.weave.isEmpty()) 0f else (RealPaint.strength * amount).roundToInt() / 100f

    /** [layer] lit as impasto, a new bitmap (for saving: the weave laid over it as at full size). */
    fun lit(layer: PaintLayer): Bitmap {
        val b = layer.bitmap
        val w = b.width; val h = b.height
        val px = IntArray(w * h).also { b.getPixels(it, 0, w, 0, 0, w, h) }
        RealPaint.applyTooth(px, w, h, 0, 0, w, h)        // 🧵 (as on screen)
        val out = IntArray(w * h)
        light(px, w, h, layer.look(), out, amount = RealPaint.amountAt(w, h, 1f),
              thick = layer.thick?.v?.takeIf { it.size == w * h },
              level = RealPaint.reliefLevel(RealPaint.tilePx(RealPaint.weave, maxOf(w, h))))
        return Bitmap.createBitmap(out, w, h, Bitmap.Config.ARGB_8888)
    }

    /**
     * [src] blurred by a triangle of half-width [r] (weights r + 1 - |k|), across then down - the
     * edges held (GlLight's BLUR, tap for tap).
     */
    private fun tri(src: FloatArray, dst: FloatArray, w: Int, h: Int, r: Int) {
        val t = Scratch.f(7, w * h)
        val norm = 1f / ((r + 1) * (r + 1))
        for (y in 0 until h) {
            val row = y * w
            for (x in 0 until w) {
                var s = 0f
                for (k in -r..r) s += (r + 1 - abs(k)) * src[row + (x + k).coerceIn(0, w - 1)]
                t[row + x] = s * norm
            }
        }
        for (y in 0 until h) for (x in 0 until w) {
            var s = 0f
            for (k in -r..r) s += (r + 1 - abs(k)) * t[(y + k).coerceIn(0, h - 1) * w + x]
            dst[y * w + x] = s * norm
        }
    }

    /** Float arrays kept from one lighting to the next (one worker at a time). */
    private object Scratch {
        private val arrays = arrayOfNulls<FloatArray>(8)
        fun f(i: Int, n: Int): FloatArray {
            val a = arrays[i]
            if (a != null && a.size >= n) return a
            return FloatArray(n).also { arrays[i] = it }
        }
    }
}
