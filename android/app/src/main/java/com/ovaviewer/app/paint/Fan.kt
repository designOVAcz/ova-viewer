package com.ovaviewer.app.paint

import android.graphics.Canvas
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Shader
import kotlin.math.abs
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.random.Random

/**
 * 🪭 Fan (the desktop's FanStroke): the stroke pivots on where it started - paint laid between
 * that point and the finger, as a fan brush swept round its handle.
 *
 *  Rays    a hair from the pivot to the finger at each step: a ribbed fan
 *  Specks  specks scattered along those hairs, most near the pivot, thinning out to the finger
 *  Arcs    Hairs hairs at their own distances from the pivot, each tracing the finger's way
 *          scaled down - rings of parallel arcs (they paint only as the finger sweeps round:
 *          a move straight out would draw them all over each other in one streak)
 *  Sweep   the area swept, solid, fading in from the pivot
 *
 * Hair width: a share of the size (pressure thins it too); Hole: where the hairs start, a share
 * of the way out; Colour vary: each hair's own colour around the brush colour (the colour
 * jitter's colour for this step - per stroke, per dab, particles - as the desktop's).
 */
internal class FanStroke(
    private val doc: PaintDoc, layer: PaintLayer, private val s: BrushSettings, private val pal: JitterPalette,
) : Stroke {
    private val canvas = Canvas(layer.bitmap)
    // 🎮 on the card: rays, specks and arcs are lines and dots, the sweep's faded sliver two triangles
    private val card: CardSink? =
        if (cardFor(doc, layer)) doc.card?.sink(doc, layer, false) else null
    override fun flush() { card?.flush() }
    private val rng = Random(Random.nextInt())
    private val inner = s.fanInner.coerceIn(0f, 0.95f)
    private val hairs = s.fanHairs.coerceIn(2, 400)
    private val vary = s.fanVary.coerceIn(0f, 1f)
    private val spacer = Spacer { max(1.5f, s.size * 0.12f) }
    // Colour vary: one set of offsets for the stroke (a hair keeps its place in the spread)
    private val offsets = Array(SHADES) { floatArrayOf(u(), u(), u()) }
    private val palettes = HashMap<Int, IntArray>()
    private var ox = Float.NaN; private var oy = 0f       // the pivot
    private var lx = 0f; private var ly = 0f              // the finger's last place
    // Arcs: each hair's distance out (0..1) and shade, and strength
    private val radii = FloatArray(hairs) { k ->
        val t = ((k + 0.5f) / hairs + (rng.nextFloat() - 0.5f) * 0.7f / hairs).coerceIn(0f, 1f)
        inner + (1f - inner) * t
    }
    private val hairShade = IntArray(hairs) { rng.nextInt(SHADES) }
    private val hairAlpha = FloatArray(hairs) { 1f - 0.45f * rng.nextFloat().pow(2) }
    private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeCap = Paint.Cap.ROUND }
    private val fill = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
    private val path = Path()

    private fun u() = Random.nextFloat() * 2f - 1f

    private fun paletteFor(rgb: Int): IntArray = palettes.getOrPut(rgb) {
        IntArray(SHADES) { i ->
            if (vary <= 0f) rgb
            else ColourJitter.jitter(rgb, 0.35f * vary, 0.5f * vary, 0.3f * vary, offsets[i][0], offsets[i][1], offsets[i][2])
        }
    }

    private fun colour(p: IntArray, shade: Int, alpha: Float): Int =
        (p[shade] and 0xFFFFFF) or ((alpha.coerceIn(0f, 1f) * 255f).roundToInt() shl 24)

    override fun moveTo(x: Float, y: Float, pressure: Float) {
        if (ox.isNaN()) { ox = x; oy = y; lx = x; ly = y; spacer.walk(x, y) { _, _ -> }; return }
        spacer.walk(x, y) { px, py -> step(px, py, pressure) }
        doc.touched()
    }

    private fun step(px: Float, py: Float, pressure: Float) {
        val hair = max(0.6f, s.size * s.fanWidth * (0.5f + 0.5f * pressure))
        val alpha = s.opacity
        val p = paletteFor(pal.next())
        val dx = px - ox; val dy = py - oy
        when (s.fanKind) {
            FanKind.RAYS -> {
                line.strokeWidth = hair
                line.color = colour(p, rng.nextInt(SHADES), alpha)
                if (card != null) card.line(ox + dx * inner, oy + dy * inner, px, py, hair, line.color)
                else canvas.drawLine(ox + dx * inner, oy + dy * inner, px, py, line)
            }
            FanKind.SPECKS -> {
                val len = hypot(dx, dy)
                val n = max(1, (hairs * (0.3f + len / 60f)).toInt())
                // in batches of a few colours and strengths: one drawPoints each
                val groups = HashMap<Int, FloatArray>()
                val counts = HashMap<Int, Int>()
                for (i in 0 until n) {
                    val t = inner + (1f - inner) * rng.nextFloat().pow(1.6f)
                    val shade = rng.nextInt(SPECK_SHADES) * (SHADES / SPECK_SHADES)
                    val level = min(LEVELS - 1, ((t - inner) / max(1e-6f, 1f - inner) * LEVELS).toInt())
                    val key = shade * LEVELS + level
                    val arr = groups.getOrPut(key) { FloatArray(n * 2) }
                    val c = counts[key] ?: 0
                    arr[c * 2] = ox + dx * t + gauss() * hair * 0.6f
                    arr[c * 2 + 1] = oy + dy * t + gauss() * hair * 0.6f
                    counts[key] = c + 1
                }
                line.strokeWidth = hair
                for ((key, arr) in groups) {
                    val shade = key / LEVELS; val level = key % LEVELS
                    line.color = colour(p, shade, alpha * (1f - 0.75f * (level + 0.5f) / LEVELS))
                    if (card != null) {
                        for (q in 0 until (counts[key] ?: 0)) card.line(arr[q * 2], arr[q * 2 + 1], arr[q * 2], arr[q * 2 + 1], hair, line.color)
                    } else canvas.drawPoints(arr, 0, (counts[key] ?: 0) * 2, line)
                }
            }
            FanKind.ARCS -> {
                val ldx = lx - ox; val ldy = ly - oy
                val mx = dx - ldx; val my = dy - ldy
                val move = hypot(mx, my); val reach = hypot(dx, dy)
                if (move > 1e-4f && reach > 1e-4f) {
                    val sideways = abs(mx * dy - my * dx) / (move * reach)    // |sin| of the move to the radius
                    val a = alpha * min(1f, sideways * 1.6f)
                    if (a > 0.01f) for (k in 0 until hairs) {
                        val rk = radii[k]
                        line.strokeWidth = hair * (0.6f + 0.4f * rk)
                        line.color = colour(p, hairShade[k], a * hairAlpha[k])
                        if (card != null) card.line(ox + ldx * rk, oy + ldy * rk, ox + dx * rk, oy + dy * rk, line.strokeWidth, line.color)
                        else canvas.drawLine(ox + ldx * rk, oy + ldy * rk, ox + dx * rk, oy + dy * rk, line)
                    }
                }
            }
            FanKind.SWEEP -> {
                val c = colour(p, rng.nextInt(SHADES), alpha)
                if (card != null) {
                    // the sliver between the last place and this, fading from the pivot (15 %) out to the finger
                    val l2 = (dx * dx + dy * dy).coerceAtLeast(1e-6f)
                    fun t(x: Float, y: Float) = ((x - ox) * dx + (y - oy) * dy) / l2
                    val ax = ox + (lx - ox) * inner; val ay = oy + (ly - oy) * inner
                    val bx = ox + dx * inner; val by = oy + dy * inner
                    card.tri(ax, ay, t(ax, ay), lx, ly, t(lx, ly), px, py, 1f, c, 0.15f)
                    card.tri(ax, ay, t(ax, ay), px, py, 1f, bx, by, t(bx, by), c, 0.15f)
                    lx = px; ly = py
                    return
                }
                val clear = (c and 0xFFFFFF) or ((alpha * 0.15f * 255f).roundToInt() shl 24)
                fill.shader = LinearGradient(ox, oy, px, py, clear, c, Shader.TileMode.CLAMP)
                path.reset()
                path.moveTo(ox + (lx - ox) * inner, oy + (ly - oy) * inner)
                path.lineTo(lx, ly)
                path.lineTo(px, py)
                path.lineTo(ox + dx * inner, oy + dy * inner)
                path.close()
                canvas.drawPath(path, fill)
                // outlined a little in the same fade: neighbouring slivers meet without seams
                line.shader = fill.shader
                line.strokeWidth = max(1f, hair * 0.25f)
                canvas.drawPath(path, line)
                line.shader = null
            }
        }
        lx = px; ly = py
    }

    private fun gauss(): Float {
        // (Box-Muller, enough for scattering specks)
        val u1 = max(1e-6f, rng.nextFloat()); val u2 = rng.nextFloat()
        return (kotlin.math.sqrt(-2f * kotlin.math.ln(u1)) * kotlin.math.cos(2f * Math.PI.toFloat() * u2))
    }

    override fun end() { card?.end(); doc.touched() }

    private companion object {
        const val SHADES = 64       // near colours the hairs pick from
        const val SPECK_SHADES = 16 // ... of which specks use these (one batch each)
        const val LEVELS = 4        // ... at this many strengths (fading out from the pivot)
    }
}
