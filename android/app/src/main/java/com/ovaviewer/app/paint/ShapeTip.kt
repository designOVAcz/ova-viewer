package com.ovaviewer.app.paint

import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin

/**
 * A library tip (TipTexture) as an effect brush's footprint - 💧 Watercolor, 👆 Smudge, 🌊 Smear,
 * 🧊 Push, 🌫 Noise, ⚡ Distort - instead of their round one (BrushSettings.shaped). Its alpha,
 * [diameter] wide (and its aspect tall), turned with the way the stroke goes, as the Texture
 * brush lays it: the tip's width along the stroke. Each tool keeps its own maths; only where
 * and how strongly it reaches comes from here.
 */
internal class ShapeTip(tip: TipTexture, diameter: Float) {
    private val bw: Int
    private val bh: Int
    private val alpha: FloatArray
    /** The tip's own picture at the size used (its alpha is the shape): for the card (gl/...). */
    val bitmap: android.graphics.Bitmap
    /** The tip's size in picture px at full pressure. */
    val w = max(1f, diameter)
    val h = max(1f, diameter * tip.aspect)
    /** How far from its middle it can reach (half its diagonal), picture px. */
    val reach = 0.5f * hypot(w, h)

    init {
        val b = tip.level(max(w, h))
        bitmap = b
        bw = b.width; bh = b.height
        val px = IntArray(bw * bh)
        b.getPixels(px, 0, bw, 0, 0, bw, bh)
        alpha = FloatArray(bw * bh) { (px[it] ushr 24) / 255f }
    }

    /**
     * Its alpha (0..1) at ([dx], [dy]) from its middle (picture px), turned by ([c], [s]) - the
     * heading's cos and sin - and [scale]d (pressure). Bilinear.
     */
    fun at(dx: Float, dy: Float, c: Float, s: Float, scale: Float = 1f): Float {
        val u = (dx * c + dy * s) / (w * scale) + 0.5f
        val v = (-dx * s + dy * c) / (h * scale) + 0.5f
        if (u <= 0f || v <= 0f || u >= 1f || v >= 1f) return 0f
        val x = u * bw - 0.5f; val y = v * bh - 0.5f
        val ix = x.toInt().coerceIn(0, bw - 1); val iy = y.toInt().coerceIn(0, bh - 1)
        val jx = min(bw - 1, ix + 1); val jy = min(bh - 1, iy + 1)
        val fx = (x - ix).coerceIn(0f, 1f); val fy = (y - iy).coerceIn(0f, 1f)
        val a = alpha[iy * bw + ix]; val b = alpha[iy * bw + jx]
        val cc = alpha[jy * bw + ix]; val d = alpha[jy * bw + jx]
        val top = a + (b - a) * fx; val bot = cc + (d - cc) * fx
        return top + (bot - top) * fy
    }

    /**
     * 🌊 Smear's hairs: the tip's density across it, [n] hairs from one side to the other (the
     * share of its length the tip covers there), its densest 1.
     */
    fun across(n: Int): FloatArray {
        val out = FloatArray(n)
        for (i in 0 until n) {
            val y = (((i + 0.5f) / n) * bh).toInt().coerceIn(0, bh - 1)
            var sum = 0f
            for (x in 0 until bw) sum += alpha[y * bw + x]
            out[i] = sum / bw
        }
        val top = out.maxOrNull() ?: 0f
        if (top > 0f) for (i in 0 until n) out[i] /= top
        return out
    }

    companion object {
        /** The settings' shape tip, [diameter] wide - or null: the tool's own round tip. */
        fun of(s: BrushSettings, diameter: Float = s.size): ShapeTip? {
            if (!s.shapeTipOn) return null
            val path = s.texture ?: return null
            val tip = TipLibrary.load(java.io.File(path)) ?: return null
            return ShapeTip(tip, diameter)
        }
    }
}

/** Steps a turned tip's mask is made again at (Smudge, Push): 32 a full turn, ~11°. */
internal const val TURNS = 32

/** Which way the stroke goes (smoothed, a finger has no tilt): its cos and sin, to turn a tip by. */
internal class Heading {
    var c = 1f; private set
    var s = 0f; private set
    private var dx = 1f; private var dy = 0f
    private var lastX = Float.NaN; private var lastY = 0f

    fun update(x: Float, y: Float) {
        if (!lastX.isNaN()) {
            val step = hypot(x - lastX, y - lastY)
            if (step > 0f) {
                dx += ((x - lastX) / step - dx) * 0.3f
                dy += ((y - lastY) / step - dy) * 0.3f
                val l = hypot(dx, dy)
                if (l > 1e-4f) { c = dx / l; s = dy / l }
            }
        }
        lastX = x; lastY = y
    }

    /** The heading as an angle (radians) in [buckets] steps - to rebuild a turned mask only when it moves on. */
    fun bucket(buckets: Int): Int {
        val a = atan2(s, c)
        return ((a / (2 * Math.PI) * buckets).let { kotlin.math.round(it) }.toInt()).mod(buckets)
    }

    fun angleOf(bucket: Int, buckets: Int): Pair<Float, Float> {
        val a = bucket * 2.0 * Math.PI / buckets
        return cos(a).toFloat() to sin(a).toFloat()
    }
}
