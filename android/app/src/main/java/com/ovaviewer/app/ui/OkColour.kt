package com.ovaviewer.app.ui

import android.graphics.Bitmap
import kotlin.math.PI
import kotlin.math.atan2
import kotlin.math.cbrt
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sin

/**
 * The desktop's painter's colour model (drawing/okhsl.py) on OKLab: hue 0..1 round the wheel,
 * lightness = OKLab L (equal steps look equal, every hue at one lightness looks as light),
 * saturation relative to the most intense colour sRGB can show at that hue and lightness - so
 * the whole range is always usable and nothing falls outside the screen.
 */
object OkColour {
    /** The hue at the colour field's left edge: cyan-blue, so violet, red, yellow, green follow. */
    const val HUE0 = 0.6f
    private const val C_TOP = 0.37f

    private fun toLinear(c: Float): Float = if (c <= 0.04045f) c / 12.92f else ((c + 0.055f) / 1.055f).pow(2.4f)
    private fun toSrgb(c: Float): Float = if (c <= 0.0031308f) 12.92f * c else 1.055f * c.pow(1f / 2.4f) - 0.055f

    private fun labToLinear(L: Float, a: Float, b: Float, out: FloatArray) {
        val l_ = L + 0.3963377774f * a + 0.2158037573f * b
        val m_ = L - 0.1055613458f * a - 0.0638541728f * b
        val s_ = L - 0.0894841775f * a - 1.2914855480f * b
        val l = l_ * l_ * l_; val m = m_ * m_ * m_; val s = s_ * s_ * s_
        out[0] = 4.0767416621f * l - 3.3077115913f * m + 0.2309699292f * s
        out[1] = -1.2684380046f * l + 2.6097574011f * m - 0.3413193965f * s
        out[2] = -0.0041960863f * l - 0.7034186147f * m + 1.7076147010f * s
    }

    private val tmp = FloatArray(3)

    private fun fits(L: Float, c: Float, ca: Float, sa: Float): Boolean {
        labToLinear(L, c * ca, c * sa, tmp)
        val t = 1.5e-3f
        return tmp[0] >= -t && tmp[0] <= 1 + t && tmp[1] >= -t && tmp[1] <= 1 + t && tmp[2] >= -t && tmp[2] <= 1 + t
    }

    /** The most OKLab chroma that fits sRGB at lightness [L] and hue [h] (0..1). */
    fun maxChroma(L: Float, h: Float): Float {
        val ang = h * 2f * PI.toFloat()
        val ca = cos(ang); val sa = sin(ang)
        // Steps down from the top find the outermost colour that fits (the sRGB slice is not
        // convex round blue), then halvings pin it down.
        val steps = 40
        var lo = 0f
        for (i in steps downTo 1) {
            val c = C_TOP * i / steps
            if (fits(L, c, ca, sa)) { lo = c; break }
        }
        var hi = minOf(lo + C_TOP / steps, C_TOP)
        repeat(14) {
            val mid = (lo + hi) / 2
            if (fits(L, mid, ca, sa)) lo = mid else hi = mid
        }
        return lo
    }

    private fun argbFromLinear(lin: FloatArray): Int {
        fun ch(v: Float) = (toSrgb(v.coerceIn(0f, 1f)) * 255f).roundToInt().coerceIn(0, 255)
        return (0xFF shl 24) or (ch(lin[0]) shl 16) or (ch(lin[1]) shl 8) or ch(lin[2])
    }

    /** ARGB from hue, saturation, lightness (all 0..1). [cmax]: maxChroma when already known. */
    fun toArgb(h: Float, s: Float, l: Float, cmax: Float = maxChroma(l.coerceIn(0f, 1f), h)): Int {
        val L = l.coerceIn(0f, 1f)
        val ang = h * 2f * PI.toFloat()
        val c = s.coerceIn(0f, 1f) * cmax
        val out = FloatArray(3)
        labToLinear(L, c * cos(ang), c * sin(ang), out)
        return argbFromLinear(out)
    }

    /** (hue, saturation, lightness) of a colour; a grey's hue is null (keep the one you had). */
    fun fromArgb(argb: Int): Triple<Float?, Float, Float> {
        val r = toLinear(((argb shr 16) and 255) / 255f)
        val g = toLinear(((argb shr 8) and 255) / 255f)
        val b = toLinear((argb and 255) / 255f)
        val l = cbrt(0.4122214708f * r + 0.5363325363f * g + 0.0514459929f * b)
        val m = cbrt(0.2119034982f * r + 0.6806995451f * g + 0.1073969566f * b)
        val s = cbrt(0.0883024619f * r + 0.2817188376f * g + 0.6299787005f * b)
        val L = 0.2104542553f * l + 0.7936177850f * m - 0.0040720468f * s
        val A = 1.9779984951f * l - 2.4285922050f * m + 0.4505937099f * s
        val B = 0.0259040371f * l + 0.7827717662f * m - 0.8086757660f * s
        val C = hypot(A, B)
        val light = L.coerceIn(0f, 1f)
        if (C < 1e-4f) return Triple(null, 0f, light)
        var h = atan2(B, A) / (2f * PI.toFloat())
        if (h < 0) h += 1f
        val cmax = maxChroma(light, h)
        return Triple(h, if (cmax <= 1e-6f) 1f else (C / cmax).coerceAtMost(1f), light)
    }

    // -- the picker's field: every hue across (from HUE0), lightness down, at one saturation --

    private var gridW = 0
    private var gridH = 0
    private var cmaxGrid = FloatArray(0)

    private fun ensureGrid(w: Int, h: Int) {
        if (w == gridW && h == gridH) return
        cmaxGrid = FloatArray(w * h)
        for (y in 0 until h) {
            val light = 1f - y.toFloat() / (h - 1)
            for (x in 0 until w) {
                val hue = (HUE0 + x.toFloat() / (w - 1)) % 1f
                cmaxGrid[y * w + x] = maxChroma(light, hue)
            }
        }
        gridW = w; gridH = h
    }

    /** The field at saturation [s], [w] × [h] (small: it is drawn scaled up, smooth). */
    fun field(s: Float, w: Int = 96, h: Int = 72): Bitmap {
        ensureGrid(w, h)
        val px = IntArray(w * h)
        for (y in 0 until h) {
            val light = 1f - y.toFloat() / (h - 1)
            for (x in 0 until w) {
                val hue = (HUE0 + x.toFloat() / (w - 1)) % 1f
                px[y * w + x] = toArgb(hue, s, light, cmaxGrid[y * w + x])
            }
        }
        return Bitmap.createBitmap(px, w, h, Bitmap.Config.ARGB_8888)
    }
}
