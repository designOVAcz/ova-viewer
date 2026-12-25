package com.ovaviewer.app.paint

import android.graphics.Bitmap
import android.graphics.BitmapShader
import android.graphics.Canvas
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.Path
import android.graphics.PorterDuff
import android.graphics.PorterDuffXfermode
import android.graphics.Shader
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlin.random.Random

/**
 * 🔪 The palette knife (the desktop's Knife mode): a blade dragged flat, kept across the way it
 * moves - a band of paint as wide as the brush size, with sharp sides:
 *
 *  - paint pushed out to both sides and piled there: ridges along the edges, the middle
 *    scraped a little thinner, with faint streaks (on a 🧵 canvas its threads show through the
 *    middle, the edges stay full; ⛰ impasto lights the ridges);
 *  - its colour marbled - lighter and darker streaks along the stroke, paint not quite mixed;
 *  - the ends torn where the knife set down and lifted, not cut straight;
 *  - 🎨 paint load thins it along the way (down to a scrape).
 *
 * Each move fills the band between where the blade was and where it is now with the blade's
 * profile (a strip across it). The band goes into a buffer of its own by *replacing* - pieces
 * that meet do not build up a seam - and the buffer is laid over the layer's pixels as they
 * were before the stroke (as BlendStroke keeps them).
 */
internal class KnifeStroke(
    private val doc: PaintDoc, private val layer: PaintLayer, private val s: BrushSettings, colour: Int,
    private val res: Reservoir?,
) : Stroke {
    // (the CPU's own arrays and buffer: made only when the card does not lay it)
    private val tiles by lazy { DragTiles(doc, layer, disp = false) }
    private val original by lazy { tiles.own }
    private val W = doc.width
    private val buffer by lazy { StrokeBuffer.get(doc.width, doc.height) }
    private val bc by lazy { Canvas(buffer) }
    private val half = s.size / 2f
    private val rng = Random(colour xor (System.nanoTime().toInt()))
    private val strip: Bitmap = blade(colour)
    private val stripShader = BitmapShader(strip, Shader.TileMode.CLAMP, Shader.TileMode.REPEAT)
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG).apply {
        xfermode = PorterDuffXfermode(PorterDuff.Mode.SRC)
        shader = stripShader
    }
    // 🎮 on the card (gl/GlKnife): the same pieces as triangles of the blade's strip
    private val card: CardKnife? = if (cardFor(doc, layer)) doc.card?.knife(doc, layer, strip) else null
    private val cv = FloatArray(3 * 6 * 20)
    private var cn = 0
    /** A corner for the card: its place and how far along the blade [x0, y0] - [x1, y1] it lies. */
    private fun corner(x: Float, y: Float, x0: Float, y0: Float, x1: Float, y1: Float) {
        val l2 = ((x1 - x0) * (x1 - x0) + (y1 - y0) * (y1 - y0)).coerceAtLeast(1e-6f)
        cv[cn * 3] = x; cv[cn * 3 + 1] = y; cv[cn * 3 + 2] = ((x - x0) * (x1 - x0) + (y - y0) * (y1 - y0)) / l2
        cn++
    }
    override fun flush() { card?.lay() }
    private val m = Matrix()
    private val path = Path()
    private val spacer = Spacer { max(1f, s.size * 0.06f) }
    private var placed = false
    private var px = 0f; private var py = 0f        // the blade's middle, last
    private var ax = 0f; private var ay = 0f        // its two ends, last
    private var bx = 0f; private var by = 0f
    private var dirX = 1f; private var dirY = 0f
    private var travel = 0f
    private var lastAlpha = 1f
    private var box = IntArray(4) { -1 }
    private var outPx = IntArray(0)
    private var bufPx = IntArray(0)

    /** The blade across: [STRIP] px, its paint's colour (marbled) and thickness (ridges at the ends). */
    private fun blade(colour: Int): Bitmap {
        val n = STRIP
        val hsv = FloatArray(3).also { android.graphics.Color.colorToHSV(colour, it) }
        // marbling (unless the brush has a jitter of its own): slow waves of lighter and darker
        val own = s.hueJitter > 0f || s.satJitter > 0f || s.valJitter > 0f
        val vj = if (own) s.valJitter else 0.10f
        val sj = if (own) s.satJitter else 0.07f
        val ph = FloatArray(5) { rng.nextFloat() * 2f * PI.toFloat() }
        val ks = intArrayOf(3, 7, 13, 29, 61)
        val amps = floatArrayOf(0.35f, 0.3f, 0.2f, 0.1f, 0.05f)
        val out = IntArray(n)
        for (i in 0 until n) {
            val t = (i + 0.5f) / n
            val d = min(t, 1f - t)                                   // 0 edge .. 0.5 middle
            // the piles at the sides, the middle scraped thinner and faintly streaked
            val pile = (exp(-((d - 0.035f) / 0.05f).let { it * it }) + 0.55f * exp(-((d - 0.09f) / 0.07f).let { it * it })).coerceIn(0f, 1f)
            var wave = 0f
            for (k in ks.indices) wave += amps[k] * sin(2f * PI.toFloat() * ks[k] * t + ph[k])
            var a = 0.94f + (1f - 0.94f) * pile - 0.05f * (1f - pile) * (0.5f + 0.5f * kotlin.math.tanh(wave))
            a *= kotlin.math.sqrt((d / 0.04f).coerceIn(0f, 1f))          // the blade's corners worn round
            val c = floatArrayOf(hsv[0], (hsv[1] * (1f + sj * wave)).coerceIn(0f, 1f), (hsv[2] * (1f + vj * wave)).coerceIn(0f, 1f))
            out[i] = (((a.coerceIn(0f, 1f)) * 255f).roundToInt() shl 24) or (android.graphics.Color.HSVToColor(c) and 0xFFFFFF)
        }
        return Bitmap.createBitmap(out, n, 1, Bitmap.Config.ARGB_8888)
    }

    override fun moveTo(x: Float, y: Float, pressure: Float) {
        spacer.walk(x, y) { sx, sy -> step(sx, sy) }
        doc.touched()
    }

    private fun step(x: Float, y: Float) {
        if (!placed) {
            placed = true; px = x; py = y
            return
        }
        val d = hypot(x - px, y - py)
        if (d <= 0f) return
        dirX += ((x - px) / d - dirX) * 0.35f; dirY += ((y - py) / d - dirY) * 0.35f
        val l = hypot(dirX, dirY).coerceAtLeast(1e-4f); dirX /= l; dirY /= l
        val nx = -dirY * half; val ny = dirX * half           // across the blade
        val a2x = x + nx; val a2y = y + ny; val b2x = x - nx; val b2y = y - ny
        val alpha = s.opacity * (res?.factor(x, y, s.size, s.opacity) ?: 1f)
        lastAlpha = alpha
        if (travel == 0f) {
            // where it set down: the blade's first place, its back edge torn
            ax = px + nx; ay = py + ny; bx = px - nx; by = py - ny
            tear(ax, ay, bx, by, -dirX, -dirY, alpha)
        }
        travel += d
        if (card != null) {
            cn = 0
            corner(ax, ay, a2x, a2y, b2x, b2y); corner(a2x, a2y, a2x, a2y, b2x, b2y); corner(b2x, b2y, a2x, a2y, b2x, b2y)
            corner(ax, ay, a2x, a2y, b2x, b2y); corner(b2x, b2y, a2x, a2y, b2x, b2y); corner(bx, by, a2x, a2y, b2x, b2y)
            card.tris(cv, cn, alpha)
            ax = a2x; ay = a2y; bx = b2x; by = b2y; px = x; py = y
            return
        }
        path.reset()
        path.moveTo(ax, ay); path.lineTo(a2x, a2y); path.lineTo(b2x, b2y); path.lineTo(bx, by); path.close()
        fill(a2x, a2y, b2x, b2y, alpha)
        grow(min(min(ax, a2x), min(bx, b2x)), min(min(ay, a2y), min(by, b2y)), max(max(ax, a2x), max(bx, b2x)), max(max(ay, a2y), max(by, b2y)))
        ax = a2x; ay = a2y; bx = b2x; by = b2y; px = x; py = y
        lay()
    }

    /** The path filled with the blade's strip laid from end [x0, y0] to end [x1, y1]. */
    private fun fill(x0: Float, y0: Float, x1: Float, y1: Float, alpha: Float) {
        // the strip's x (0..STRIP) runs from one end of the blade to the other
        val len = hypot(x1 - x0, y1 - y0).coerceAtLeast(1e-3f)
        m.reset()
        m.setScale(len / STRIP, 1f)
        m.postRotate(Math.toDegrees(kotlin.math.atan2((y1 - y0).toDouble(), (x1 - x0).toDouble())).toFloat())
        m.postTranslate(x0, y0)
        stripShader.setLocalMatrix(m)
        paint.alpha = (alpha * 255f).roundToInt().coerceIn(0, 255)
        bc.drawPath(path, paint)
    }

    /** A ragged lip off the blade's edge [a]–[b], out along ([ux], [uy]): paint torn where it set down or lifted. */
    private fun tear(ax: Float, ay: Float, bx: Float, by: Float, ux: Float, uy: Float, alpha: Float) {
        val n = 18
        path.reset()
        path.moveTo(ax, ay)
        var wob = 0f
        var lastEx = ax; var lastEy = ay; var lastT = 0f
        cn = 0
        for (i in 0..n) {
            val t = i / n.toFloat()
            // (calmer than at first: spikes read as a saw, not paint torn off)
            wob = wob * 0.75f + (rng.nextFloat() - 0.35f) * 0.25f
            val reach = (abs(wob) * 0.16f + (if (rng.nextFloat() < 0.06f) 0.07f * rng.nextFloat() else 0f)) * s.size
            val ex = ax + (bx - ax) * t + ux * reach; val ey = ay + (by - ay) * t + uy * reach
            if (card != null) {
                // (the lip between the blade's edge and its torn line, piece by piece)
                if (i > 0) {
                    val qx = ax + (bx - ax) * lastT; val qy = ay + (by - ay) * lastT
                    val rx = ax + (bx - ax) * t; val ry = ay + (by - ay) * t
                    corner(qx, qy, ax, ay, bx, by); corner(lastEx, lastEy, ax, ay, bx, by); corner(ex, ey, ax, ay, bx, by)
                    corner(qx, qy, ax, ay, bx, by); corner(ex, ey, ax, ay, bx, by); corner(rx, ry, ax, ay, bx, by)
                }
                lastEx = ex; lastEy = ey; lastT = t
                continue
            }
            path.lineTo(ex, ey)
            grow(ex, ey, ex, ey)
        }
        if (card != null) { card.tris(cv, cn, alpha); return }
        path.lineTo(bx, by); path.close()
        fill(ax, ay, bx, by, alpha)
        grow(min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))
    }

    override fun end() {
        if (placed && travel > 0f) {
            // where it lifted: the front edge torn too
            tear(ax, ay, bx, by, dirX, dirY, lastAlpha)
            if (card == null) lay()
        }
        card?.end()
        doc.touched()
    }

    private fun grow(x0: Float, y0: Float, x1: Float, y1: Float) {
        val a = (x0 - 2).toInt().coerceIn(0, doc.width - 1); val b = (y0 - 2).toInt().coerceIn(0, doc.height - 1)
        val c = (x1 + 2).toInt().coerceIn(0, doc.width - 1); val d = (y1 + 2).toInt().coerceIn(0, doc.height - 1)
        if (box[0] < 0) { box[0] = a; box[1] = b; box[2] = c; box[3] = d; return }
        box[0] = min(box[0], a); box[1] = min(box[1], b); box[2] = max(box[2], c); box[3] = max(box[3], d)
    }

    /** What the blade laid since last time, over the layer's pixels as they were before the stroke. */
    private fun lay() {
        if (box[0] < 0) return
        val x0 = box[0]; val y0 = box[1]; val w = box[2] - x0 + 1; val h = box[3] - y0 + 1
        box[0] = -1
        tiles.ensure(x0, y0, x0 + w - 1, y0 + h - 1)
        val n = w * h
        if (bufPx.size < n) { bufPx = IntArray(n); outPx = IntArray(n) }
        buffer.getPixels(bufPx, 0, w, x0, y0, w, h)
        for (j in 0 until h) {
            val row = (y0 + j) * W + x0
            for (i in 0 until w) {
                val k = j * w + i
                val st = bufPx[k]
                val sa = st ushr 24
                val o = original[row + i]
                if (sa == 0) { outPx[k] = o; continue }
                outPx[k] = over(st, sa, o)
            }
        }
        layer.bitmap.setPixels(outPx, 0, w, x0, y0, w, h)
        layer.damage(x0, y0, x0 + w, y0 + h)
    }

    /** [s] (alpha [sa]) over [d], both non-premultiplied ARGB. */
    private fun over(s: Int, sa: Int, d: Int): Int {
        val da = d ushr 24
        val a = sa + da * (255 - sa) / 255
        if (a <= 0) return 0
        fun ch(sh: Int): Int {
            val sc = (s shr sh) and 255; val dc = (d shr sh) and 255
            return ((sc * sa + dc * da * (255 - sa) / 255) / a).coerceIn(0, 255)
        }
        return (a shl 24) or (ch(16) shl 16) or (ch(8) shl 8) or ch(0)
    }

    companion object { const val STRIP = 128 }
}
