package com.ovaviewer.app.paint

import android.graphics.Rect
import kotlin.math.PI
import kotlin.math.ceil
import kotlin.math.exp
import kotlin.math.floor
import kotlin.math.hypot
import kotlin.math.ln
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.sin

/**
 * ⛰ How thick an impasto layer's paint stands, a byte a pixel beside the layer's own pixels:
 * [ONE] (128) = as thick as the paint's coverage alone says (what the phone had before there
 * was a map), 0 = no body at all, 255 = twice that. The light (Impasto.light, gl/GlLight) takes
 * the coverage times this for the paint's height.
 *
 * The desktop keeps its thickness from the layer's marks (drawing/paint_amount.py and the
 * card's height map); the phone keeps pixels, not marks - so it keeps this map, written by
 * [ThickStroke] as a stroke is laid, put back by undo, saved in a project.
 */
class ThickMap(val w: Int, val h: Int) {
    val v = ByteArray(w * h).also { it.fill(ONE.toByte()) }

    // where it changed since the card last took it (GlCompositor.litTexture)
    private var x0 = Int.MAX_VALUE; private var y0 = Int.MAX_VALUE; private var x1 = -1; private var y1 = -1
    private var all = true

    @Synchronized fun changed(box: Rect?) {
        if (box == null) { all = true; return }
        if (box.left < x0) x0 = box.left; if (box.top < y0) y0 = box.top
        if (box.right > x1) x1 = box.right; if (box.bottom > y1) y1 = box.bottom
    }

    /** The box changed since the last call (the whole map: [whole], or when it is not known), or null. Taken. */
    @Synchronized fun takeChanged(whole: Boolean): Rect? {
        val r = when {
            whole || all -> Rect(0, 0, w, h)
            x1 > x0 && y1 > y0 -> Rect(max(0, x0), max(0, y0), min(w, x1), min(h, y1))
            else -> null
        }
        all = false; x0 = Int.MAX_VALUE; y0 = Int.MAX_VALUE; x1 = -1; y1 = -1
        return r
    }

    /** [box] of the map as it is now (for undo). */
    fun cut(box: Rect): ThickPatch {
        val bw = box.width(); val bh = box.height()
        val out = ByteArray(bw * bh)
        for (j in 0 until bh) System.arraycopy(v, (box.top + j) * w + box.left, out, j * bw, bw)
        return ThickPatch(Rect(box), out)
    }

    fun put(p: ThickPatch) {
        val bw = p.box.width()
        for (j in 0 until p.box.height()) System.arraycopy(p.bytes, j * bw, v, (p.box.top + j) * w + p.box.left, bw)
        changed(p.box)
    }

    companion object {
        const val ONE = 128
    }
}

/** A piece of a [ThickMap] as it was. */
class ThickPatch(val box: Rect, val bytes: ByteArray)

/**
 * The passes of one stroke over a coarse grid ([CELLS] to a brush width) - the desktop's
 * paint_amount.Amount: a place under the brush counts once for as long as the brush stays
 * over it, and once more each time the brush comes back after having gone on [GAP] brush
 * widths. Each cell also keeps how far across the stroke it lay when the brush last passed,
 * and which way "across" was there: the furrows the hairs comb run along lines of that.
 */
internal class Amount(size: Float) {
    val size = max(1f, size)
    // (a cell at least 2 px: a hairline's grid would be the picture's own)
    val cell = max(this.size / CELLS, 2f)
    var gw = 0; var gh = 0; var gx0 = 0; var gy0 = 0
    var count = FloatArray(0)
    var last = FloatArray(0)
    var across = FloatArray(0)
    var leanC = FloatArray(0)       // which way "across" is: its cosine and sine
    var leanS = FloatArray(0)
    private var goX = 0f; private var goY = 0f; private var going = false
    private var axX = 0f; private var axY = 0f; private var axis = false
    private val trail = ArrayList<FloatArray>()     // (x, y, way)
    private var waiting: FloatArray? = null
    private var way = 0f
    private var atX = Float.NaN; private var atY = 0f
    var endX = Float.NaN; var endY = 0f; var endSize = 0f
    var full = false

    private fun fit(ix0: Int, iy0: Int, ix1: Int, iy1: Int): Boolean {
        val a0 = ix0 - MARGIN; val b0 = iy0 - MARGIN; val a1 = ix1 + MARGIN; val b1 = iy1 + MARGIN
        if (gw == 0) {
            gx0 = a0 - 8; gy0 = b0 - 8
            gw = a1 - a0 + 1 + 16; gh = b1 - b0 + 1 + 16
            if (gw > MAX_SIDE || gh > MAX_SIDE) { gw = 0; gh = 0; full = true; return false }
            count = FloatArray(gw * gh); last = FloatArray(gw * gh).also { it.fill(NEVER) }
            across = FloatArray(gw * gh); leanC = FloatArray(gw * gh).also { it.fill(1f) }; leanS = FloatArray(gw * gh)
            return true
        }
        if (a0 >= gx0 && b0 >= gy0 && a1 < gx0 + gw && b1 < gy0 + gh) return true
        val nx0 = min(gx0, a0 - 16); val ny0 = min(gy0, b0 - 16)
        val nx1 = max(gx0 + gw - 1, a1 + 16); val ny1 = max(gy0 + gh - 1, b1 + 16)
        val nw = nx1 - nx0 + 1; val nh = ny1 - ny0 + 1
        if (nw > MAX_SIDE || nh > MAX_SIDE) { full = true; return false }
        fun grown(src: FloatArray, fill: Float): FloatArray {
            val out = FloatArray(nw * nh)
            if (fill != 0f) out.fill(fill)
            val ox = gx0 - nx0; val oy = gy0 - ny0
            for (j in 0 until gh) System.arraycopy(src, j * gw, out, (oy + j) * nw + ox, gw)
            return out
        }
        count = grown(count, 0f); last = grown(last, NEVER); across = grown(across, 0f)
        leanC = grown(leanC, 1f); leanS = grown(leanS, 0f)
        gx0 = nx0; gy0 = ny0; gw = nw; gh = nh
        return true
    }

    /** The cells under (and just round) the brush at x, y: how far across the stroke each lies. */
    private fun comb(x: Float, y: Float, r: Float, back: Float) {
        val reach = r + 1.6f * cell
        val ix0 = max(floor((x - reach) / cell).toInt(), gx0); val ix1 = min(floor((x + reach) / cell).toInt(), gx0 + gw - 1)
        val iy0 = max(floor((y - reach) / cell).toInt(), gy0); val iy1 = min(floor((y + reach) / cell).toInt(), gy0 + gh - 1)
        val nx = -axY; val ny = axX
        val half = 0.5f * ACROSS_SPAN
        for (iy in iy0..iy1) {
            val dy = (iy + 0.5f) * cell - y
            val row = (iy - gy0) * gw - gx0
            for (ix in ix0..ix1) {
                val dx = (ix + 0.5f) * cell - x
                if (dx * dx + dy * dy > reach * reach) continue
                // (only those the brush's middle has come abreast of: round a bend the furrows came out kinked)
                if (back >= 0f && dx * goX + dy * goY < -back) continue
                val i = row + ix
                across[i] = ((dx * nx + dy * ny) / size).coerceIn(-half, half)
                leanC[i] = nx; leanS[i] = ny
            }
        }
    }

    /** The brush at (x, y), [d] px across there. */
    private fun sample(x: Float, y: Float, d: Float) {
        endX = x; endY = y; endSize = d
        var step = 0f
        if (!atX.isNaN()) {
            step = hypot(x - atX, y - atY)
            if (step < cell * 0.999f) return
            way += step
            var gx = (x - atX) / step; var gy = (y - atY) / step
            if (going && gx * goX + gy * goY < -0.2f) {
                // (a turn back starts afresh)
                trail.clear(); trail.add(floatArrayOf(atX, atY, way - step))
            }
            trail.add(floatArrayOf(x, y, way))
            while (trail.size > 2 && way - trail[1][2] >= BASE * size) trail.removeAt(0)
            // the way it goes, over the last BASE brush widths: the hand's small turns eased
            val long = hypot(x - trail[0][0], y - trail[0][1])
            if (long > 0.5f * step) { gx = (x - trail[0][0]) / long; gy = (y - trail[0][1]) / long }
            goX = gx; goY = gy; going = true
            // (never turned round: going back over its own stroke the brush combs the same furrows)
            if (axis && gx * axX + gy * axY < 0f) { axX = -gx; axY = -gy } else { axX = gx; axY = gy }
            axis = true
        } else {
            trail.clear(); trail.add(floatArrayOf(x, y, 0f))
        }
        atX = x; atY = y
        if (full) return
        val r = max(0.5f * d, 0.75f * cell)
        val ix0 = floor((x - r) / cell).toInt(); val ix1 = floor((x + r) / cell).toInt()
        val iy0 = floor((y - r) / cell).toInt(); val iy1 = floor((y + r) / cell).toInt()
        if (!fit(ix0, iy0, ix1, iy1)) return
        val gap = GAP * size
        for (iy in iy0..iy1) {
            val dy = (iy + 0.5f) * cell - y
            val row = (iy - gy0) * gw - gx0
            for (ix in ix0..ix1) {
                val dx = (ix + 0.5f) * cell - x
                if (dx * dx + dy * dy > r * r) continue
                val i = row + ix
                if (way - last[i] > gap) count[i] += 1f
                last[i] = way
            }
        }
        if (!going) waiting = floatArrayOf(x, y, r)
        else {
            waiting?.let { comb(it[0], it[1], it[2], -1f) }
            waiting = null
            comb(x, y, r, step + cell)
        }
    }

    /** The brush went on to (x, y), [d] px across there: sampled a cell at a time on the way. */
    fun moveTo(x: Float, y: Float, d: Float) {
        if (atX.isNaN()) { sample(x, y, d); return }
        var guard = 0
        while (guard++ < 4096) {
            val dist = hypot(x - atX, y - atY)
            if (dist < cell) break
            val k = cell / dist
            sample(atX + (x - atX) * k, atY + (y - atY) * k, d)
        }
        endX = x; endY = y; endSize = d
    }

    companion object {
        const val CELLS = 6
        const val GAP = 1.2f
        const val TOP = 4f
        const val HEAP = 0.7f
        const val HEAP_REACH = 0.32f
        const val MARGIN = 3
        const val MAX_SIDE = 1024
        const val ACROSS_SPAN = 1.5f
        const val BASE = 0.5f
        const val NEVER = -1e30f
        /** The furrows' waves: (waves a brush width, phase, share) - the same hairs in every stroke. */
        val WAVES = arrayOf(floatArrayOf(3.1f, 1.3f, 0.44f), floatArrayOf(5.3f, 4.0f, 0.34f), floatArrayOf(8.3f, 0.7f, 0.22f))

        /** 0 (a ridge) .. 1 (the bottom of a groove) at [v] brush widths across a stroke [w] px wide. */
        fun furrow(v: Float, w: Float): Float {
            var f = 0f
            for (wave in WAVES) {
                var fade = ((w / wave[0] - 3f) / 3f).coerceIn(0f, 1f)
                fade = fade * fade * (3f - 2f * fade)
                // (a wave too fine to show still takes its share of the paint: its middle)
                f += 0.5f * wave[2]
                if (fade > 0f) f += 0.5f * wave[2] * fade * sin(2f * PI.toFloat() * wave[0] * v + wave[1])
            }
            return f
        }
    }
}

/**
 * ⛰ A Paint (or knife) stroke on an impasto layer, with the thickness it leaves written into
 * the layer's [ThickMap] as it goes - the brush's Body (how thick it lays its paint), the
 * build-up where it passes again, Furrows (the grooves its hairs comb) and, when it lifts,
 * Heap (what it still carried, left there). As the desktop's: a place passed c times stands
 * 1 - (1 - t)^c high, t = 0.62 × Body; the furrows cut that by Furrows × their wave.
 *
 * The map is written once a frame (flush) from the map as it was when the stroke began - the
 * same place worked out again as the brush comes back, never added to itself.
 */
internal class ThickStroke(
    private val inner: Stroke, private val doc: PaintDoc, private val layer: PaintLayer,
    private val s: BrushSettings, knife: Boolean,
) : Stroke {
    private val map = layer.thick ?: ThickMap(layer.bitmap.width, layer.bitmap.height).also { layer.thick = it }
    private val base = map.v.copyOf()
    private val amount = Amount(s.reach())
    private val t = min(1f, STROKE * max(0f, s.body) * (if (knife) KNIFE else 1f))
    private val comb = if (knife) 0f else s.comb.coerceIn(0f, 1f)
    private val heap = Amount.HEAP * max(0f, s.heap) * (if (knife) 1.6f else 1f)
    // what a place passed c times stands, as the map's byte: c from 1 to PASSES in steps
    private val height = IntArray(STEPS + 1) { i ->
        val c = 1f + (PASSES - 1f) * i / STEPS
        val hgt = if (t >= 1f) 1f else 1f - exp(c * ln(1f - t))
        (hgt / STROKE * ThickMap.ONE)
            .roundToInt().coerceIn(0, 255)
    }
    private val waves = FloatArray(WAVE_N + 1) { i -> Amount.furrow(-WAVE_SPAN + 2f * WAVE_SPAN * i / WAVE_N, amount.size) }
    // what the moves since the last flush touched, and all the stroke did (picture px)
    private var dx0 = Float.MAX_VALUE; private var dy0 = Float.MAX_VALUE; private var dx1 = -Float.MAX_VALUE; private var dy1 = -Float.MAX_VALUE
    private val done = Rect()
    private var lastX = Float.NaN; private var lastY = 0f

    override fun at(ms: Long, unit: Float) = inner.at(ms, unit)

    override fun moveTo(x: Float, y: Float, pressure: Float) {
        inner.moveTo(x, y, pressure)
        val d = amount.size * (0.45f + 0.55f * pressure.coerceIn(0f, 1f))
        amount.moveTo(x, y, d)
        val m = 0.5f * amount.size + 3f * amount.cell
        val ax = if (lastX.isNaN()) x else lastX; val ay = if (lastX.isNaN()) y else lastY
        dx0 = min(dx0, min(ax, x) - m); dy0 = min(dy0, min(ay, y) - m)
        dx1 = max(dx1, max(ax, x) + m); dy1 = max(dy1, max(ay, y) + m)
        lastX = x; lastY = y
    }

    override fun flush() {
        inner.flush()
        write(false)
    }

    override fun end() {
        inner.end()
        if (!amount.endX.isNaN() && heap > 0f) {
            val m = 3f * heapReach() + 2f * amount.cell
            dx0 = min(dx0, amount.endX - m); dy0 = min(dy0, amount.endY - m)
            dx1 = max(dx1, amount.endX + m); dy1 = max(dy1, amount.endY + m)
        }
        write(true)
        if (!done.isEmpty) {
            // undo: this piece of the map as it was (PaintDoc keeps it with the stroke's step)
            val bw = done.width()
            val was = ByteArray(bw * done.height())
            for (j in 0 until done.height()) System.arraycopy(base, (done.top + j) * map.w + done.left, was, j * bw, bw)
            layer.thickUndo = ThickPatch(Rect(done), was)
        }
        doc.touched()
    }

    private fun heapReach() = max(Amount.HEAP_REACH * max(amount.endSize, 0.5f * amount.size), 1.2f * amount.cell)

    /** The map inside what the moves since the last write touched, from [base] and the passes so far. */
    private fun write(lifted: Boolean) {
        if (dx1 < dx0 || amount.gw == 0) return
        val x0 = max(0, floor(dx0).toInt()); val y0 = max(0, floor(dy0).toInt())
        val x1 = min(map.w, ceil(dx1).toInt() + 1); val y1 = min(map.h, ceil(dy1).toInt() + 1)
        dx0 = Float.MAX_VALUE; dy0 = Float.MAX_VALUE; dx1 = -Float.MAX_VALUE; dy1 = -Float.MAX_VALUE
        if (x1 <= x0 || y1 <= y0) return
        val a = amount
        val gw = a.gw; val gh = a.gh
        val inv = 1f / a.cell
        val count = a.count; val last = a.last; val across = a.across; val lc = a.leanC; val ls = a.leanS
        val heapOn = lifted && heap > 0f
        val hr = heapReach(); val hr2 = 1f / (hr * hr)
        val v = map.v; val w = map.w
        val kStep = STEPS / (PASSES - 1f)
        val kWave = WAVE_N / (2f * WAVE_SPAN)
        for (y in y0 until y1) {
            val py = (y + 0.5f) * inv - a.gy0 - 0.5f
            val j0 = floor(py).toInt(); val fy = py - j0
            if (j0 < 0 || j0 + 1 >= gh) continue
            for (x in x0 until x1) {
                val px = (x + 0.5f) * inv - a.gx0 - 0.5f
                val i0 = floor(px).toInt(); val fx = px - i0
                if (i0 < 0 || i0 + 1 >= gw) continue
                val i00 = j0 * gw + i0; val i10 = i00 + 1; val i01 = i00 + gw; val i11 = i01 + 1
                val w00 = (1f - fx) * (1f - fy); val w10 = fx * (1f - fy); val w01 = (1f - fx) * fy; val w11 = fx * fy
                // how much of this pixel the brush passed over (soft over a cell at its edge)
                var m = 0f
                if (last[i00] > Amount.NEVER) m += w00
                if (last[i10] > Amount.NEVER) m += w10
                if (last[i01] > Amount.NEVER) m += w01
                if (last[i11] > Amount.NEVER) m += w11
                val idx = y * w + x
                if (m <= 0f) continue
                var c = max(1f, w00 * count[i00] + w10 * count[i10] + w01 * count[i01] + w11 * count[i11])
                if (heapOn) {
                    val ex = x + 0.5f - a.endX; val ey = y + 0.5f - a.endY
                    val q = (ex * ex + ey * ey) * hr2
                    if (q < 12f) c += heap * exp(-q)
                }
                var tk = height[min(STEPS, ((c - 1f) * kStep + 0.5f).toInt())].toFloat()
                if (comb > 0f) {
                    // the furrows: each of the four cells round the place says where its own
                    // pass's furrows run here, and their HEIGHTS are blended (blending how far
                    // across drew every furrow between two passes': rings where the brush came back)
                    fun wave(i: Int, ox: Float, oy: Float): Float {
                        val vv = across[i] + ((fx - ox) * lc[i] + (fy - oy) * ls[i]) / Amount.CELLS
                        return waves[((vv + WAVE_SPAN) * kWave + 0.5f).toInt().coerceIn(0, WAVE_N)]
                    }
                    val f = w00 * wave(i00, 0f, 0f) + w10 * wave(i10, 1f, 0f) + w01 * wave(i01, 0f, 1f) + w11 * wave(i11, 1f, 1f)
                    tk *= 1f - comb * f
                }
                val was = base[idx].toInt() and 255
                v[idx] = (was + (tk - was) * min(1f, m) + 0.5f).toInt().coerceIn(0, 255).toByte()
            }
        }
        val box = Rect(x0, y0, x1, y1)
        done.union(box)
        map.changed(box)
        layer.relit(x0, y0, x1, y1)
    }

    companion object {
        /** A stroke's thickness at Body 100 % (the desktop's _HEIGHT_STROKE): [ThickMap.ONE] in the map. */
        const val STROKE = 0.62f
        /** 🔪 a knife lays its paint thicker than a brush (the desktop's _KNIFE_THICK). */
        const val KNIFE = 1.6f
        private const val PASSES = 9f           // the most a place counts: TOP passes and the heaps
        private const val STEPS = 512
        private const val WAVE_SPAN = 1.2f      // brush widths across, either way, the wave's table holds
        private const val WAVE_N = 4096

        /** Whether a stroke of [s] on [layer] leaves thickness: paint laid on an impasto layer. */
        fun wanted(layer: PaintLayer, s: BrushSettings): Boolean =
            layer.impasto && (s.mode == BrushMode.PAINT || s.mode == BrushMode.KNIFE)
    }
}
