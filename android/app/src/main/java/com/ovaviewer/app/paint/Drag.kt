package com.ovaviewer.app.paint

import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.floor
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.roundToInt

// Smear and Push: the desktop's DragStroke and PushStroke (drawing/brushes.py), on the CPU.
// Both read the picture with the layers up to the active one (as Smudge does) and write the
// moved paint into the active layer, where the brush went.
//
// Speed (a phone): nothing is read for the whole picture at the start of a stroke - the
// picture is read in 64 px tiles as the brush first comes near them (DragTiles), into arrays
// kept from stroke to stroke (DragScratch), so a stroke starts at once and costs what it
// touches. (Reading and compositing all of a 2048 px picture, and making four 3-million-pixel
// arrays, at every stroke made both slow on the A57.)

private fun r8(c: Int) = (c shr 16) and 255
private fun g8(c: Int) = (c shr 8) and 255
private fun b8(c: Int) = c and 255
private fun rgb(r: Float, g: Float, b: Float) = (0xFF shl 24) or
    (r.roundToInt().coerceIn(0, 255) shl 16) or (g.roundToInt().coerceIn(0, 255) shl 8) or b.roundToInt().coerceIn(0, 255)

/** Whole-picture arrays, kept from stroke to stroke (made again only for another size). */
private object DragScratch {
    private var size = 0
    var work = IntArray(0); private set     // the picture as seen (composite up to the layer)
    var own = IntArray(0); private set      // the layer's own pixels, as the stroke leaves them
    var dispX = FloatArray(0); private set  // Push: how far the paint at each pixel has come
    var dispY = FloatArray(0); private set
    private var dispSize = 0

    fun ints(n: Int) {
        if (size != n) { work = IntArray(n); own = IntArray(n); size = n }
    }
    fun floats(n: Int) {
        if (dispSize != n) { dispX = FloatArray(n); dispY = FloatArray(n); dispSize = n }
    }
}

/**
 * The picture read tile by tile, as the brush first comes near: [work] (what the brush sees),
 * [own] (the layer's pixels) and, for Push, the displacement field zeroed.
 */
internal class DragTiles(private val doc: PaintDoc, private val layer: PaintLayer, disp: Boolean) {
    val w = doc.width
    val h = doc.height
    private val tw = (w + T - 1) / T
    private val th = (h + T - 1) / T
    private val loaded = BooleanArray(tw * th)
    val work: IntArray
    val own: IntArray
    val dispX: FloatArray
    val dispY: FloatArray
    private val withDisp = disp

    init {
        DragScratch.ints(w * h)
        work = DragScratch.work; own = DragScratch.own
        if (disp) DragScratch.floats(w * h)
        dispX = if (disp) DragScratch.dispX else FloatArray(0)
        dispY = if (disp) DragScratch.dispY else FloatArray(0)
    }

    /** Every tile over [x0..x1] × [y0..y1] (picture px, clipped) read in. */
    fun ensure(x0: Int, y0: Int, x1: Int, y1: Int) {
        val a = (max(0, x0) / T); val b = (min(w - 1, x1) / T)
        val c = (max(0, y0) / T); val d = (min(h - 1, y1) / T)
        // tiles side by side in a row read as one piece (a brush coming to new ground asks
        // for a whole block of them: one composite a run, not one a 64 px tile)
        for (ty in c..d) {
            var tx = a
            while (tx <= b) {
                if (loaded[ty * tw + tx]) { tx++; continue }
                var end = tx
                while (end + 1 <= b && !loaded[ty * tw + end + 1]) end++
                load(tx, ty, end - tx + 1)
                tx = end + 1
            }
        }
    }

    /** The tile under one pixel read in (for samples that wander, as Push's). */
    fun ensurePx(x: Int, y: Int) {
        val t = (y / T) * tw + (x / T)
        if (!loaded[t]) load(x / T, y / T)
    }

    private fun load(tx: Int, ty: Int, count: Int = 1) {
        for (i in 0 until count) loaded[ty * tw + tx + i] = true
        val x = tx * T; val y = ty * T
        val cw = min(T * count, w - x); val ch = min(T, h - y)
        val comp = doc.readComposite(x, y, cw, ch)
        for (j in 0 until ch) System.arraycopy(comp, j * cw, work, (y + j) * w + x, cw)
        layer.bitmap.getPixels(own, y * w + x, w, x, y, cw, ch)
        if (withDisp) for (j in 0 until ch) {
            val o = (y + j) * w + x
            java.util.Arrays.fill(dispX, o, o + cw, 0f)
            java.util.Arrays.fill(dispY, o, o + cw, 0f)
        }
    }

    companion object { const val T = 64 }
}

/** The area touched since the last flush, written into the layer from [own] at once. */
internal class Dirty(private val doc: PaintDoc, private val layer: PaintLayer, private val tiles: DragTiles) {
    private var x0 = Int.MAX_VALUE; private var y0 = Int.MAX_VALUE
    private var x1 = -1; private var y1 = -1
    fun add(x: Int, y: Int) { if (x < x0) x0 = x; if (y < y0) y0 = y; if (x > x1) x1 = x; if (y > y1) y1 = y }
    fun addBox(ax: Int, ay: Int, bx: Int, by: Int) { add(ax, ay); add(bx, by) }
    fun flush() {
        if (x1 < x0) return
        tiles.ensure(x0, y0, x1, y1)     // (all of the box is the layer's, not left over from before)
        val w = doc.width
        layer.bitmap.setPixels(tiles.own, y0 * w + x0, w, x0, y0, x1 - x0 + 1, y1 - y0 + 1)
        x0 = Int.MAX_VALUE; y0 = Int.MAX_VALUE; x1 = -1; y1 = -1
        doc.touched()
    }
}

/**
 * 🌊 Smear: a wet-paint drag, as in HeavyPaint. The tip is a row of hairs across the stroke,
 * half a pixel apart, touching the canvas along a thin line. Each hair grabs paint that stands
 * out from what it has been passing (a line, a speck, an edge) and carries it on whole, laying
 * it as it goes until the load runs out - so lines and specks are pulled into thin sharp
 * streaks instead of being averaged away - and drags the colour it passes along as a mass.
 *
 * Drag: how far a load lasts and the colour is pulled. Grab: how firmly a hair takes up what
 * stands out. Edge: how much it must stand out. Strength: how much of the smear shows.
 */
internal class SmearStroke(private val doc: PaintDoc, layer: PaintLayer, private val s: BrushSettings) : Stroke {
    // (the CPU's own arrays: made only when the card does not do it)
    private val tiles by lazy { DragTiles(doc, layer, disp = false) }
    private val w = doc.width
    private val h = doc.height
    private val work by lazy { tiles.work }                                // what the hairs see (smeared as they go)
    private val own by lazy { tiles.own }
    private val dirty by lazy { Dirty(doc, layer, tiles) }
    private val cardLayer = layer

    private val carry = 4f + 400f * s.smearDrag * s.smearDrag              // how far a grabbed load lasts
    private val pull = max(1f, 120f * s.smearDrag.pow(1.5f))               // how far the passed colour is dragged
    // what a hair "has been passing": a slow average, so a thin line or a speck stands out
    // from it - and the background after it does not (else the hair dropped the line for it)
    private val aroundLen = max(8f, s.size * 0.3f)
    private val edge = (0.02f + 0.45f * s.smearEdge) * 255f
    private val grab = s.smearGrab
    // a library tip (ShapeTip): its height across the stroke, its density there each hair's weight
    private val shapeTip = ShapeTip.of(s)
    private val radius = max(1f, shapeTip?.let { it.h * 0.5f } ?: (s.size * 0.5f))

    // hairs: about 2 per pixel across the tip (4 per radius px made no visible difference
    // over 2 and cost twice the time)
    private val n = (radius * 2.2f).roundToInt().coerceIn(3, 700)
    private val hr = FloatArray(n); private val hg = FloatArray(n); private val hb = FloatArray(n)   // dragged colour
    private val ar = FloatArray(n); private val ag = FloatArray(n); private val ab = FloatArray(n)   // lately passed
    private val lr = FloatArray(n); private val lg = FloatArray(n); private val lb = FloatArray(n)   // the load ...
    private val amount = FloatArray(n)                                                              // ... and how much is left
    private val started = BooleanArray(n)
    private val across = FloatArray(n) { (it + 0.5f) / n * 2f - 1f }                               // -1..1 across the tip
    private val rim = shapeTip?.across(n)                                                           // the tip's own density ...
        ?: FloatArray(n) { across[it].let { t -> (1f - t * t).let { v -> v * v } } }                // ... or: the rim touches less

    private var lastX = Float.NaN; private var lastY = 0f
    private var segX = Float.NaN; private var segY = 0f
    private var dirX = 0f; private var dirY = 0f
    private val spacer = Spacer { 0.8f }
    // 🎮 On the card (gl/GlSmear) it is the same smear - and slower: the hairs go on under a pixel
    // at a time, each step reading what the one before laid, so a touch event is ~140 small draws.
    // On the phone (SM-A576B, 200 px): 12.8 ms an event handing them over and ~4.7 ms of the card's
    // own time, against 8 ms here; the pen-up 141 ms against under one. So it stays here.
    private val card: CardSmear? =
        if (SMEAR_ON_CARD && cardFor(doc, cardLayer)) doc.card?.smear(doc, cardLayer, n, rim, edge, grab) else null
    override fun flush() { card?.flush() }
    override fun end() { card?.end() }

    override fun moveTo(x: Float, y: Float, pressure: Float) {
        if (card != null) {
            spacer.walk(x, y) { px, py -> step(px, py, pressure) }
            doc.touched()
            return
        }
        // the tiles this stretch reaches, read in once
        val fx = if (segX.isNaN()) x else segX; val fy = if (segX.isNaN()) y else segY
        val m = radius + 3f
        tiles.ensure((min(fx, x) - m).toInt(), (min(fy, y) - m).toInt(), (max(fx, x) + m).toInt(), (max(fy, y) + m).toInt())
        segX = x; segY = y
        spacer.walk(x, y) { px, py -> step(px, py, pressure) }
        dirty.flush()
    }

    private fun step(x: Float, y: Float, pressure: Float) {
        if (lastX.isNaN()) { lastX = x; lastY = y; return }
        val dx = x - lastX; val dy = y - lastY
        val d = hypot(dx, dy)
        if (d <= 0f) return
        lastX = x; lastY = y
        // the way, smoothed (a finger has no tilt)
        if (dirX == 0f && dirY == 0f) { dirX = dx / d; dirY = dy / d }
        else {
            dirX += (dx / d - dirX) * 0.25f; dirY += (dy / d - dirY) * 0.25f
            val l = hypot(dirX, dirY).coerceAtLeast(1e-4f); dirX /= l; dirY /= l
        }
        val nx = -dirY * radius; val ny = dirX * radius
        val kA = 1f - exp(-d / aroundLen)
        val kPull = 1f - exp(-d / pull)
        val decay = exp(-d / carry)
        val str = s.strength * pressure.coerceIn(0.4f, 1f)
        if (card != null) { card.step(x, y, nx, ny, kA, kPull, decay, str); return }
        var bx0 = Int.MAX_VALUE; var by0 = Int.MAX_VALUE; var bx1 = -1; var by1 = -1
        for (i in 0 until n) {
            if (rim[i] <= 0.004f) continue      // (a gap in a shape tip: that hair does not touch)
            val t = across[i]
            val ix = (x + nx * t + 0.5f).toInt()
            val iy = (y + ny * t + 0.5f).toInt()
            if (ix < 0 || iy < 0 || ix >= w || iy >= h) continue
            val idx = iy * w + ix
            val c = work[idx]
            val ur = r8(c).toFloat(); val ug = g8(c).toFloat(); val ub = b8(c).toFloat()
            if (!started[i]) {
                started[i] = true
                hr[i] = ur; hg[i] = ug; hb[i] = ub; ar[i] = ur; ag[i] = ug; ab[i] = ub; lr[i] = ur; lg[i] = ug; lb[i] = ub
                continue
            }
            // stands out from what the hair has been passing: grabbed, carried on whole
            // (unless what it already carries stands out more)
            val stand = max(abs(ur - ar[i]), max(abs(ug - ag[i]), abs(ub - ab[i])))
            if (stand > edge && grab > 0f) {
                val carried = max(abs(lr[i] - ar[i]), max(abs(lg[i] - ag[i]), abs(lb[i] - ab[i]))) * amount[i]
                if (stand * grab >= carried) {
                    lr[i] += (ur - lr[i]) * grab; lg[i] += (ug - lg[i]) * grab; lb[i] += (ub - lb[i]) * grab
                    amount[i] = 1f
                }
            }
            ar[i] += (ur - ar[i]) * kA; ag[i] += (ug - ag[i]) * kA; ab[i] += (ub - ab[i]) * kA
            val wgt = rim[i] * str
            // the colour dragged along as a mass ...
            val wm = wgt * 0.85f
            var r = ur + (hr[i] - ur) * wm
            var g = ug + (hg[i] - ug) * wm
            var b = ub + (hb[i] - ub) * wm
            // ... and what was grabbed, laid on whole until the load runs out
            val k = amount[i] * min(1f, wgt * 1.4f)
            if (k > 0.002f) { r += (lr[i] - r) * k; g += (lg[i] - g) * k; b += (lb[i] - b) * k }
            // (the hair takes up the paint under it - taking up what it had just laid itself,
            // it hardly picked up anything and wiped the paint away instead of dragging it)
            hr[i] += (ur - hr[i]) * kPull; hg[i] += (ug - hg[i]) * kPull; hb[i] += (ub - hb[i]) * kPull
            amount[i] *= decay
            val out = rgb(r, g, b)
            work[idx] = out
            own[idx] = out
            if (ix < bx0) bx0 = ix; if (ix > bx1) bx1 = ix; if (iy < by0) by0 = iy; if (iy > by1) by1 = iy
        }
        if (bx1 >= 0) dirty.addBox(bx0, by0, bx1, by1)
    }
}

/** Smear laid on the graphics card (see SmearStroke.card: measured slower there - off). */
internal const val SMEAR_ON_CARD = false

/**
 * 🧊 Push: liquify, as a forward-warp tool does it. The paint under the tip goes along with
 * it - the middle as far as the brush moves (times Strength), the rim less - so it bends,
 * shears and is shoved along as a mass.
 *
 * How: a displacement field (how far the paint now at each pixel has come in all). Each step
 * carries the field along under the tip and adds the move; the pixels are then taken once
 * from the paint as it was before the stroke, where the field says (bilinear) - so a long push
 * never blurs, and moving back undoes it as paint would.
 *
 * Ice: neighbouring pixels lag by their own (clumped) share, so the paint cracks into icy
 * fragments as it is pushed (HeavyPaint's Blur Ice); 0 is a clean liquify.
 *
 * Speed: the tip's weights are worked out once per stroke (a mask round a whole pixel - the
 * tip centred to the nearest pixel, as the desktop does), the lag is a 64 px tile looked up,
 * and steps are a few pixels apart (the field carries the moves between them on).
 */
internal class PushStroke(private val doc: PaintDoc, layer: PaintLayer, private val s: BrushSettings) : Stroke {
    private val tiles = DragTiles(doc, layer, disp = true)
    private val w = tiles.w
    private val h = tiles.h
    private val source = tiles.work          // the paint as it was (never changed by Push)
    private val own = tiles.own
    private val dispX = tiles.dispX
    private val dispY = tiles.dispY
    private val dirty = Dirty(doc, layer, tiles)
    private var lastX = Float.NaN; private var lastY = 0f

    // a library tip as its shape (ShapeTip), turned with the stroke - else the round one
    private val shapeTip = ShapeTip.of(s)
    private val heading = Heading()
    private var maskTurn = -1
    private val r = max(2, (shapeTip?.reach ?: (s.size * 0.5f)).roundToInt())
    private val side = 2 * r + 1
    // the tip's weight at each pixel of its square: the round tip's grey (full to 55 %, then
    // falling to the rim) given a body (1 - (1 - grey)^3), times (1 - Ice × lag) later
    private val mask = FloatArray(side * side).also { m ->
        if (shapeTip == null) for (j in 0 until side) for (i in 0 until side) {
            val dist = hypot((i - r).toFloat(), (j - r).toFloat()) / r
            if (dist >= 1f) continue
            val grey = if (dist < 0.55f) 1f else 1f - (dist - 0.55f) / 0.45f
            m[j * side + i] = 1f - (1f - grey).let { it * it * it }
        }
    }
    private val tmpX = FloatArray(side * side)
    private val tmpY = FloatArray(side * side)

    /** The shape tip's weights turned to the heading (made again only when it turns a step on). */
    private fun turnMask() {
        val tip = shapeTip ?: return
        val b = heading.bucket(TURNS)
        if (b == maskTurn) return
        maskTurn = b
        val (c, sn) = heading.angleOf(b, TURNS)
        for (j in 0 until side) for (i in 0 until side) {
            val grey = tip.at((i - r).toFloat(), (j - r).toFloat(), c, sn)
            mask[j * side + i] = if (grey <= 0f) 0f else 1f - (1f - grey).let { it * it * it }
        }
    }

    // 🎮 on the card (gl/GlPush) with the round brush - a library tip as its shape: as before
    private val card: CardPush? =
        if (cardFor(doc, layer)) doc.card?.push(doc, layer, r, s.ice, shapeTip?.bitmap, shapeTip?.w ?: 0f, shapeTip?.h ?: 0f) else null
    override fun flush() { card?.flush() }
    override fun end() { card?.end() }

    override fun moveTo(x: Float, y: Float, pressure: Float) {
        if (lastX.isNaN()) { lastX = x; lastY = y; return }
        val stepLen = max(2f, s.size * 0.06f)
        val dx = x - lastX; val dy = y - lastY
        val d = hypot(dx, dy)
        if (d < stepLen) return
        val steps = (d / stepLen).toInt().coerceAtLeast(1)
        if (card != null) {
            val str = s.strength * pressure.coerceIn(0.4f, 1f)
            for (k in 1..steps) {
                val px = lastX + dx * k / steps; val py = lastY + dy * k / steps
                heading.update(px, py)
                val (hc, hs) = if (shapeTip != null) heading.angleOf(heading.bucket(TURNS), TURNS) else (1f to 0f)
                card.step(px, py, dx / steps, dy / steps, str, hc, hs)
            }
            lastX = x; lastY = y
            doc.touched()
            return
        }
        val m = r + stepLen + 3f
        tiles.ensure((min(lastX, x) - m).toInt(), (min(lastY, y) - m).toInt(), (max(lastX, x) + m).toInt(), (max(lastY, y) + m).toInt())
        for (k in 1..steps) {
            val px = lastX + dx * k / steps; val py = lastY + dy * k / steps
            heading.update(px, py); turnMask()
            push(px, py, dx / steps, dy / steps, pressure)
        }
        lastX = x; lastY = y
        dirty.flush()
    }

    private fun push(cx: Float, cy: Float, mx: Float, my: Float, pressure: Float) {
        val icx = cx.roundToInt(); val icy = cy.roundToInt()
        val x0 = max(0, icx - r); val x1 = min(w - 1, icx + r)
        val y0 = max(0, icy - r); val y1 = min(h - 1, icy + r)
        if (x1 < x0 || y1 < y0) return
        val str = s.strength * pressure.coerceIn(0.4f, 1f)
        val ice = s.ice
        val lag = LagTile.values
        // the field carried along with the push, then the move added
        for (y in y0..y1) {
            val mj = (y - icy + r) * side
            val lj = (y and 63) shl 6
            for (x in x0..x1) {
                val mi = mj + (x - icx + r)
                var g = mask[mi]
                if (g <= 0f) continue
                g *= str
                if (ice > 0f) g *= 1f - ice * lag[lj or (x and 63)]
                val gx = g * mx; val gy = g * my
                // bilinear sample of the field at (x - gx, y - gy)
                val sx = (x - gx).coerceIn(0f, (w - 1).toFloat()); val sy = (y - gy).coerceIn(0f, (h - 1).toFloat())
                val ix = min(w - 2, sx.toInt()).coerceAtLeast(0); val iy = min(h - 2, sy.toInt()).coerceAtLeast(0)
                val fx = sx - ix; val fy = sy - iy
                val i = iy * w + ix
                val ax = dispX[i] + (dispX[i + 1] - dispX[i]) * fx
                val bx = dispX[i + w] + (dispX[i + w + 1] - dispX[i + w]) * fx
                val ay = dispY[i] + (dispY[i + 1] - dispY[i]) * fx
                val by = dispY[i + w] + (dispY[i + w + 1] - dispY[i + w]) * fx
                tmpX[mi] = ax + (bx - ax) * fy + gx
                tmpY[mi] = ay + (by - ay) * fy + gy
            }
        }
        // every pixel there: the paint from where the field says it came
        for (y in y0..y1) {
            val mj = (y - icy + r) * side
            for (x in x0..x1) {
                val mi = mj + (x - icx + r)
                if (mask[mi] <= 0f) continue
                val idx = y * w + x
                val ddx = tmpX[mi]; val ddy = tmpY[mi]
                dispX[idx] = ddx; dispY[idx] = ddy
                own[idx] = sampleC(x - ddx, y - ddy)
            }
        }
        dirty.addBox(x0, y0, x1, y1)
    }

    /** Bilinear sample of the paint as it was (edges repeated), opaque. */
    private fun sampleC(x: Float, y: Float): Int {
        val xc = x.coerceIn(0f, (w - 1).toFloat()); val yc = y.coerceIn(0f, (h - 1).toFloat())
        val ix = min(w - 2, xc.toInt()).coerceAtLeast(0); val iy = min(h - 2, yc.toInt()).coerceAtLeast(0)
        // the paint may come from far off (a long push): its tiles read in if not yet
        tiles.ensurePx(ix, iy); tiles.ensurePx(ix + 1, iy + 1)
        if ((ix + 1) / DragTiles.T != ix / DragTiles.T) tiles.ensurePx(ix + 1, iy)
        if ((iy + 1) / DragTiles.T != iy / DragTiles.T) tiles.ensurePx(ix, iy + 1)
        val fx = xc - ix; val fy = yc - iy
        val i = iy * w + ix
        val a = source[i]; val b = source[i + 1]; val c = source[i + w]; val d = source[i + w + 1]
        if (a == b && a == c && a == d) return a or (0xFF shl 24)
        val w00 = (1 - fx) * (1 - fy); val w10 = fx * (1 - fy); val w01 = (1 - fx) * fy; val w11 = fx * fy
        val rr = r8(a) * w00 + r8(b) * w10 + r8(c) * w01 + r8(d) * w11
        val gg = g8(a) * w00 + g8(b) * w10 + g8(c) * w01 + g8(d) * w11
        val bb = b8(a) * w00 + b8(b) * w10 + b8(c) * w01 + b8(d) * w11
        return rgb(rr, gg, bb)
    }
}

/** Push's Ice: each pixel's own lag, 0..1, in small clumps (value noise on 2 px cells), as a 64 px tile. */
internal object LagTile {
    val values: FloatArray by lazy {
        val out = FloatArray(64 * 64)
        fun hash(x: Int, y: Int): Float {
            var n = (x and 31) * 374761393 + (y and 31) * 668265263 + 20261112
            n = (n xor (n ushr 13)) * 1274126177
            n = n xor (n ushr 16)
            return (n and 0xFFFFFF) / 16777215f
        }
        for (y in 0 until 64) for (x in 0 until 64) {
            val gx = x * 0.5f; val gy = y * 0.5f
            val ix = floor(gx).toInt(); val iy = floor(gy).toInt()
            val fx = gx - ix; val fy = gy - iy
            val sx = fx * fx * (3 - 2 * fx); val sy = fy * fy * (3 - 2 * fy)
            val a = hash(ix, iy); val b = hash(ix + 1, iy); val c = hash(ix, iy + 1); val d = hash(ix + 1, iy + 1)
            val top = a + (b - a) * sx; val bot = c + (d - c) * sx
            out[y * 64 + x] = top + (bot - top) * sy
        }
        out
    }
}
