package com.ovaviewer.app.paint

import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * ✏ ✎ ✒ Charcoal, Pencil and Ink - the desktop's dry media (drawing/gpu_charcoal.py), laid only
 * on the graphics card as there (gl/GlDry): dabs that keep how far the stick reached and how
 * hard it was pressed, and the mark worked out from those against the paper's grain - charcoal
 * catching on the peaks and crumbling to dust, the pencil a grey that deepens with the
 * pressure, ink a crisp line pooled at its dried rim.
 *
 * The stick lies across the way the stroke goes (a finger has no tilt): its side dragged
 * broadside with Stick / Tilt up. Where the card does not show the painting these tips are
 * laid as the round brush.
 */
internal class DryStroke(
    private val doc: PaintDoc, private val s: BrushSettings, private val kind: Int,
    private val res: Reservoir?, private val card: CardDry,
) : Stroke {
    private val heading = Heading()
    private val spacer = Spacer { max(0.7f, s.size * 0.08f) }

    override fun moveTo(x: Float, y: Float, pressure: Float) {
        spacer.walk(x, y) { cx, cy ->
            heading.update(cx, cy)
            val r = s.size / 2f
            if (r < 0.3f) return@walk
            val op = (s.opacity * (res?.factor(cx, cy, s.size, s.opacity) ?: 1f)).coerceIn(0f, 1f)
            if (op <= 0f) return@walk
            val press = op * (0.3f + 0.7f * pressure.coerceIn(0f, 1f))
            // ink: its edge crept into the fibres a px or two, its outline a third of a px off true - whatever the size
            val ragged = if (kind == INK) s.inkBleed * min(0.6f, 5f / r) else -1f
            val wander = if (kind == INK) min(0.22f, 0.7f / r) else 0f
            card.dab(cx, cy, r, -heading.s, heading.c, press, op, ragged, wander)
        }
        doc.touched()
    }

    override fun flush() { card.flush() }
    override fun end() { card.end() }

    companion object {
        const val CHARCOAL = 0
        const val PENCIL = 1
        const val INK = 2

        fun kindOf(tip: BrushTip): Int = when (tip) { BrushTip.PENCIL -> PENCIL; BrushTip.INK -> INK; else -> CHARCOAL }

        /**
         * What the card needs of the settings (see GlDry): grain, hard, rim, dry, bleed, dust, the paper's tooth
         * (picture px a grain-tile px), then the dab's: how thin the stick, how torn its edge and at what paper
         * scale, its feathered edge.
         */
        fun params(s: BrushSettings, kind: Int): FloatArray {
            val grain = if (kind == PENCIL) s.pencilGrain else s.charcoalGrain
            val paper = when (kind) { PENCIL -> 0.3f; INK -> 0.4f; else -> s.charcoalPaper }
            val thin: Float; val ragged: Float; val torn: Float; val ramp: Float
            when (kind) {
                INK -> { thin = 1f; ragged = 0f; torn = 2.6f; ramp = 0.28f }
                PENCIL -> { thin = max(0.2f, 1f - 0.8f * s.pencilTilt); ragged = 0.02f + 0.08f * grain; torn = 1.3f; ramp = 0.5f + 0.1f * s.pencilTilt }
                else -> { thin = max(0.12f, 1f - 0.85f * s.charcoalStick); ragged = 0.18f + 0.25f * grain; torn = 3.1f; ramp = 0.28f }
            }
            return floatArrayOf(grain, s.pencilHard, s.inkRim, s.inkDry, s.inkBleed, if (kind == CHARCOAL) s.charcoalDust else 0f,
                (0.5f + 2.2f * paper) / 2f, thin, ragged, torn, ramp)
        }
    }
}

/**
 * The paper's grain for the dry media: a seamless 256 px tile, 0..1 (1 a ridge) - white noise
 * shaped in the frequency domain to cells of a few pixels with a touch of coarser lumps under
 * them, as the desktop's brushes._paper_tile('grain'). Made once.
 */
internal object GrainTile {
    const val SIZE = 256
    val tile: FloatArray by lazy { make() }

    private fun make(): FloatArray {
        val n = SIZE
        val rng = java.util.Random(1729)
        val re = FloatArray(n * n) { rng.nextGaussian().toFloat() }
        val im = FloatArray(n * n)
        fft2(re, im, n, false)
        for (y in 0 until n) for (x in 0 until n) {
            val fx = if (x < n / 2) x else x - n
            val fy = if (y < n / 2) y else y - n
            val f = sqrt((fx * fx + fy * fy).toFloat())
            val a = (f - 48f) / 26f; val b = (f - 14f) / 8f
            val shape = exp(-a * a) + 0.35f * exp(-b * b)
            re[y * n + x] *= shape; im[y * n + x] *= shape
        }
        fft2(re, im, n, true)
        var mean = 0.0
        for (v in re) mean += v
        mean /= re.size
        var sd = 0.0
        for (v in re) sd += (v - mean) * (v - mean)
        sd = sqrt(sd / re.size) + 1e-9
        return FloatArray(n * n) { (0.5f + 0.22f * ((re[it] - mean) / sd).toFloat()).coerceIn(0f, 1f) }
    }

    private fun fft2(re: FloatArray, im: FloatArray, n: Int, inverse: Boolean) {
        val r = FloatArray(n); val i = FloatArray(n)
        for (y in 0 until n) {
            System.arraycopy(re, y * n, r, 0, n); System.arraycopy(im, y * n, i, 0, n)
            fft(r, i, n, inverse)
            System.arraycopy(r, 0, re, y * n, n); System.arraycopy(i, 0, im, y * n, n)
        }
        for (x in 0 until n) {
            for (y in 0 until n) { r[y] = re[y * n + x]; i[y] = im[y * n + x] }
            fft(r, i, n, inverse)
            for (y in 0 until n) { re[y * n + x] = r[y]; im[y * n + x] = i[y] }
        }
    }

    /** In place, radix 2 ([n] a power of two); the inverse divided by n. */
    private fun fft(re: FloatArray, im: FloatArray, n: Int, inverse: Boolean) {
        var j = 0
        for (i in 1 until n) {
            var bit = n shr 1
            while (j and bit != 0) { j = j xor bit; bit = bit shr 1 }
            j = j xor bit
            if (i < j) { val tr = re[i]; re[i] = re[j]; re[j] = tr; val ti = im[i]; im[i] = im[j]; im[j] = ti }
        }
        var len = 2
        while (len <= n) {
            val ang = 2.0 * PI / len * (if (inverse) 1 else -1)
            val wr = cos(ang).toFloat(); val wi = sin(ang).toFloat()
            var s = 0
            while (s < n) {
                var cr = 1f; var ci = 0f
                for (k in 0 until len / 2) {
                    val a = s + k; val b = a + len / 2
                    val xr = re[b] * cr - im[b] * ci; val xi = re[b] * ci + im[b] * cr
                    re[b] = re[a] - xr; im[b] = im[a] - xi
                    re[a] += xr; im[a] += xi
                    val nr = cr * wr - ci * wi; ci = cr * wi + ci * wr; cr = nr
                }
                s += len
            }
            len = len shl 1
        }
        if (inverse) for (k in 0 until n) { re[k] /= n; im[k] /= n }
    }
}
