package com.ovaviewer.app.paint

import android.graphics.PorterDuff
import android.graphics.PorterDuffColorFilter
import kotlin.math.PI
import kotlin.math.atan2
import kotlin.math.cbrt
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlin.random.Random

/** How often the jittered colour changes: once per stroke, or for every dab / hair / speck. */
enum class JitterEach(val label: String) { STROKE("Each stroke"), DAB("Each dab"), PARTICLE("Each speck (particles)") }

/**
 * Colour jitter as the desktop's (brushes.jitter_rgb), in OKLCH, so equal steps look equal:
 * Value ± lighter / darker at the same intensity and hue; Sat ± more intense or greyer at the
 * same value; Hue ± round the wheel, value and intensity kept. A colour pushed past what the
 * screen shows loses intensity, not value.
 */
object ColourJitter {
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

    /**
     * [rgb] (0xRRGGBB) jittered by Hue / Sat / Value ± ([hj], [sj], [vj]: 0..1) with random
     * numbers [uh], [us], [uv] in -1..1. Returns 0xRRGGBB.
     */
    fun jitter(rgb: Int, hj: Float, sj: Float, vj: Float, uh: Float, us: Float, uv: Float): Int {
        val r = toLinear(((rgb shr 16) and 255) / 255f)
        val g = toLinear(((rgb shr 8) and 255) / 255f)
        val b = toLinear((rgb and 255) / 255f)
        val l = cbrt(0.4122214708f * r + 0.5363325363f * g + 0.0514459929f * b)
        val m = cbrt(0.2119034982f * r + 0.6806995451f * g + 0.1073969566f * b)
        val s = cbrt(0.0883024619f * r + 0.2817188376f * g + 0.6299787005f * b)
        var L = 0.2104542553f * l + 0.7936177850f * m - 0.0040720468f * s
        val A = 1.9779984951f * l - 2.4285922050f * m + 0.4505937099f * s
        val B = 0.0259040371f * l + 0.7827717662f * m - 0.8086757660f * s
        var c = hypot(A, B)
        var h = atan2(B, A)
        h += uh * hj * PI.toFloat()                         // 100 %: anywhere on the wheel
        c *= (1f + us * sj).coerceAtLeast(0f)               // 100 %: grey .. twice as intense
        L = (L + uv * vj).coerceIn(0f, 1f)                  // 100 %: anywhere black .. white
        val ca = cos(h); val sa = sin(h)
        val out = FloatArray(3)
        fun fits(k: Float): Boolean {
            labToLinear(L, c * k * ca, c * k * sa, out)
            val t = 1e-4f
            return out.all { it >= -t && it <= 1 + t }
        }
        var k = 1f
        if (!fits(1f)) {
            // the most intensity that fits, value and hue kept
            var lo = 0f; var hi = 1f
            repeat(12) { val mid = (lo + hi) / 2; if (fits(mid)) lo = mid else hi = mid }
            k = lo
        }
        labToLinear(L, c * k * ca, c * k * sa, out)
        fun ch(v: Float) = (toSrgb(v.coerceIn(0f, 1f)) * 255f).roundToInt().coerceIn(0, 255)
        return (ch(out[0]) shl 16) or (ch(out[1]) shl 8) or ch(out[2])
    }
}

/**
 * The colours one stroke picks from: the brush colour jittered (24 of them, as the desktop's
 * palette), or the colour alone with no jitter. [stroke] is this stroke's own; [next] a fresh
 * one for every dab / hair / speck when the jitter is per dab, else the stroke's.
 */
class JitterPalette(colour: Int, s: BrushSettings, private val rng: Random = Random.Default) {
    private val base = colour and 0xFFFFFF
    private val colours: IntArray =
        if (s.hueJitter <= 0f && s.satJitter <= 0f && s.valJitter <= 0f) intArrayOf(base)
        else IntArray(SIZE) {
            ColourJitter.jitter(base, s.hueJitter, s.satJitter, s.valJitter, u(), u(), u())
        }
    private val strokeIndex = rng.nextInt(colours.size)
    // (particles: Bristles and Spray take a colour per hair / speck as with Each dab; Round,
    // Texture and shape fills are speckled - see speckShader)
    val perDab = (s.jitterEach == JitterEach.DAB || s.jitterEach == JitterEach.PARTICLE) && colours.size > 1
    val particles = s.jitterEach == JitterEach.PARTICLE && colours.size > 1
    val stroke: Int get() = colours[strokeIndex]
    /** The palette's mean colour (0xRRGGBB): fine streaks are each colour's difference from it. */
    val mean: Int = run {
        var r = 0; var g = 0; var b = 0
        for (c in colours) { r += (c shr 16) and 255; g += (c shr 8) and 255; b += c and 255 }
        val n = colours.size
        ((r + n / 2) / n shl 16) or ((g + n / 2) / n shl 8) or ((b + n / 2) / n)
    }
    private val filters = arrayOfNulls<PorterDuffColorFilter>(colours.size)

    private fun u() = rng.nextFloat() * 2f - 1f

    private fun pickIndex() = if (perDab) rng.nextInt(colours.size) else strokeIndex

    /** 0xRRGGBB for the next dab (or the stroke's colour). */
    fun next(): Int = colours[pickIndex()]

    /** A tint for the next dab (cached: one per colour). */
    fun nextFilter(): PorterDuffColorFilter {
        val i = pickIndex()
        return filters[i] ?: PorterDuffColorFilter(colours[i] or (0xFF shl 24), PorterDuff.Mode.SRC_IN).also { filters[i] = it }
    }

    private var speckTile: android.graphics.Bitmap? = null

    /** The speckle itself: 256 x 256 of the palette's colours, repeated over the picture (the card reads it too). */
    fun speckTile(): android.graphics.Bitmap = speckTile ?: android.graphics.Bitmap.createBitmap(
        IntArray(TILE * TILE) { colours[rng.nextInt(colours.size)] or (0xFF shl 24) }, TILE, TILE,
        android.graphics.Bitmap.Config.ARGB_8888,
    ).also { speckTile = it }

    /**
     * The desktop's particles: a speckle of the palette's colours, one per [cell] px (1: every
     * pixel its own colour; bigger: blocks, for a shape's Each dab), repeated over the picture -
     * drawn through a tip's alpha (an ALPHA_8 bitmap takes the shader's colours) or a shape.
     */
    fun speckShader(cell: Float): android.graphics.BitmapShader {
        val tile = speckTile()
        return android.graphics.BitmapShader(tile, android.graphics.Shader.TileMode.REPEAT, android.graphics.Shader.TileMode.REPEAT).apply {
            if (cell != 1f) setLocalMatrix(android.graphics.Matrix().apply { setScale(cell, cell) })
        }
    }

    companion object { const val SIZE = 24; private const val TILE = 256 }
}
