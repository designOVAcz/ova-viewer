package com.ovaviewer.app.paint

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import kotlin.math.ceil
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * ⛰ The brush pushes the impasto paint it passes (Move) - the desktop's push: what stands under
 * the brush is scraped off and laid just past the brush's own edges, ahead and at the sides,
 * shaped by its swatch (its hairs that touch, its tip), not a circle. The card does the work
 * (gl/GlPlough); this turns the brush's stamps into its steps: evenly spaced (a quarter of the
 * brush's half width), each taking Move's share of what stands above the level over a half
 * width of travel, the brush catching and letting go as it goes (as main_window._plough_advance).
 */
internal class Plougher(private val card: CardSink, private val move: Float) {
    private var atX = Float.NaN
    private var atY = 0f
    private var went = 0f

    /**
     * The brush now at ([x], [y]): its swatch [mask] spans [lx] px along ([angle], radians) and
     * [ly] across, centred there; [rad] half its width across the way it goes.
     */
    // the next step's length, a share of the even one: steps all alike left what they did not
    // quite take up as a row of rings along the stroke (the user found them artificial)
    private var next = 1f
    private var seed = 0x9E3779B9.toInt()
    private fun rand(): Float {
        seed = seed xor (seed shl 13); seed = seed xor (seed ushr 17); seed = seed xor (seed shl 5)
        return (seed ushr 8) / 16777216f
    }

    fun at(x: Float, y: Float, angle: Float, lx: Float, ly: Float, mask: Bitmap, rad: Float) {
        if (move <= 0f || lx <= 0.5f || ly <= 0.5f) return
        if (atX.isNaN()) { atX = x; atY = y; next = 0.5f + rand(); return }
        val d = hypot(x - atX, y - atY)
        val r = max(1f, rad)
        val step = max(1.5f, r / 4f)
        if (d < step * next) return
        val mx = (x - atX) / d; val my = (y - atY) / d
        val ca = cos(angle); val sa = sin(angle)
        val reach = 0.5f * hypot(lx, ly)
        var gone = 0f
        while (d - gone >= step * next) {
            val len = step * next
            gone += len
            next = 0.5f + rand()
            // (Move: the share of what stands above the level gone over a half width of travel)
            val each = 1f - (1f - move.coerceIn(0f, 1f)).toDouble().pow((len / r).toDouble()).toFloat()
            val t = gone / d
            val cx = atX + (x - atX) * t; val cy = atY + (y - atY) * t
            went += len
            val u = went / r
            val catch = 0.55f + 0.45f * sin(2.1f * u + 1.3f * sin(0.77f * u + 0.4f)).let { it * it } +
                0.25f * sin(5.3f * u).let { it * it }
            // picture px -> the mask's uv: x along (ca, sa) over lx, y across (-sa, ca) over ly
            val fu = floatArrayOf(ca / lx, sa / lx, 0.5f - (ca * cx + sa * cy) / lx)
            val fv = floatArrayOf(-sa / ly, ca / ly, 0.5f - (-sa * cx + ca * cy) / ly)
            card.plough(cx, cy, mx, my, fu, fv, mask, r, reach, LEVEL, min(1f, each * catch))
        }
        // (from the last step on: what is left of the way counts towards the next)
        atX += (x - atX) * (gone / d); atY += (y - atY) * (gone / d)
    }

    companion object {
        /** The level the brush rides at (coverage): thinner paint is not pushed. */
        const val LEVEL = 0.03f
        const val N = 64

        /** A round brush's swatch. */
        val disc: Bitmap by lazy {
            val b = Bitmap.createBitmap(N, N, Bitmap.Config.ARGB_8888)
            Canvas(b).drawCircle(N / 2f, N / 2f, N / 2f - 1f, Paint(Paint.ANTI_ALIAS_FLAG).apply { color = -1 })
            b
        }

        private val tips = HashMap<Bitmap, Bitmap>()

        /** A tip's swatch: its mask at [N] px, softened (a grainy tip pushes as the shape its grains make). */
        fun tipSwatch(tip: Bitmap): Bitmap = synchronized(tips) {
            tips[tip]?.let { return it }
            val small = Bitmap.createScaledBitmap(tip, N, N, true)
            val a = FloatArray(N * N)
            val px = IntArray(N * N)
            small.getPixels(px, 0, N, 0, 0, N, N)
            for (i in px.indices) a[i] = (px[i] ushr 24) / 255f
            val out = blur(a, 2)
            for (i in out.indices) out[i] = min(1f, out[i] * 1.6f)
            if (tips.size > 16) tips.clear()
            image(out).also { tips[tip] = it }
        }

        /**
         * Bristles' swatches: for each pressure 0, 1/8 .. 1, the hairs that touch then ([u] across,
         * [v] along, shares of the brush's spread; [contact] the pressure each needs; [edge] a
         * hair's half thickness with its softness, a share too), drawn as discs and closed by about
         * their spacing - one bundle, each lane of hairs keeping its own front. The mask spans
         * [SPAN] spreads, x along, y across.
         */
        fun bristles(u: FloatArray, v: FloatArray, contact: FloatArray, edge: Float): Array<Bitmap> = Array(9) { b ->
            val p = b / 8f
            var on = BooleanArray(u.size) { contact[it] - 0.035f <= p }
            if (on.none { it }) { val least = contact.min(); on = BooleanArray(u.size) { contact[it] <= least + 1e-6f } }
            val S = 4 * N
            val toPx = S / SPAN
            val big = Bitmap.createBitmap(S, S, Bitmap.Config.ARGB_8888)
            val c = Canvas(big)
            val count = on.count { it }
            // the bundle's spread over the hairs on: their hull's area roughly, by their bounds
            var x0 = Float.MAX_VALUE; var x1 = -Float.MAX_VALUE; var y0 = Float.MAX_VALUE; var y1 = -Float.MAX_VALUE
            for (i in u.indices) if (on[i]) {
                x0 = min(x0, v[i]); x1 = max(x1, v[i]); y0 = min(y0, u[i]); y1 = max(y1, u[i])
            }
            val area = max(1e-4f, (x1 - x0) * (y1 - y0) * 0.785f) * toPx * toPx
            val gap = (1.0f * sqrt(area / max(1, count))).roundToInt()
            val r = max(2f, edge * toPx)
            val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = -1 }
            // closed: grown by the gap, then shrunk by it again (below, at N px)
            for (i in u.indices) if (on[i]) {
                c.drawCircle((v[i] + 0.5f * SPAN) * toPx, (u[i] + 0.5f * SPAN) * toPx, r + gap, paint)
            }
            val small = Bitmap.createScaledBitmap(big, N, N, true)
            big.recycle()
            val px = IntArray(N * N)
            small.getPixels(px, 0, N, 0, 0, N, N)
            var a = FloatArray(N * N) { (px[it] ushr 24) / 255f }
            a = erode(a, (gap / 4f).roundToInt())
            image(blur(a, 1))
        }

        const val SPAN = 1.2f

        private fun image(a: FloatArray): Bitmap {
            val px = IntArray(N * N) { val k = (a[it].coerceIn(0f, 1f) * 255f).roundToInt(); (k shl 24) or (k shl 16) or (k shl 8) or k }
            return Bitmap.createBitmap(px, N, N, Bitmap.Config.ARGB_8888)
        }

        private fun blur(a: FloatArray, r: Int): FloatArray {
            if (r <= 0) return a
            val t = FloatArray(a.size); val o = FloatArray(a.size)
            for (y in 0 until N) for (x in 0 until N) {
                var s = 0f; var k = 0
                for (d in -r..r) { val xx = x + d; if (xx in 0 until N) { s += a[y * N + xx]; k++ } }
                t[y * N + x] = s / k
            }
            for (y in 0 until N) for (x in 0 until N) {
                var s = 0f; var k = 0
                for (d in -r..r) { val yy = y + d; if (yy in 0 until N) { s += t[yy * N + x]; k++ } }
                o[y * N + x] = s / k
            }
            return o
        }

        private fun erode(a: FloatArray, r: Int): FloatArray {
            if (r <= 0) return a
            val o = FloatArray(a.size)
            for (y in 0 until N) for (x in 0 until N) {
                var m = 1f
                for (dy in -r..r) for (dx in -r..r) {
                    if (dx * dx + dy * dy > r * r) continue
                    val xx = x + dx; val yy = y + dy
                    val v = if (xx in 0 until N && yy in 0 until N) a[yy * N + xx] else 0f
                    if (v < m) m = v
                }
                o[y * N + x] = m
            }
            return o
        }
    }
}
