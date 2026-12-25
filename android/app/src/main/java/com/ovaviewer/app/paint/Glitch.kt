package com.ovaviewer.app.paint

import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.sign
import kotlin.math.sin
import kotlin.random.Random

/*
 * 🌫 Noise and ⚡ Distort: brushes that work on what shows under them (the picture and the
 * paint up to this layer, as Smudge reads it) - the desktop's NoiseStroke / DistortStroke.
 * Where the brush goes, the layer gets that view noised or displaced, laid over its own paint
 * as strongly as the brush reached there. The strongest dab counts (going over a place again
 * does not pile it up), and the pattern is fixed per stroke, laid in picture pixels.
 */

/** Scratch arrays shared by the strokes (one stroke at a time): no 16 MB per stroke. */
private object GlitchScratch {
    var mask = FloatArray(0); private set
    var orig = IntArray(0); private set
    var res = IntArray(0); private set      // each reached pixel's result, worked out once
    fun ensure(n: Int) {
        if (mask.size < n) { mask = FloatArray(n); orig = IntArray(n); res = IntArray(n) }
    }
}

/** splitmix64, as the desktop's distort._rand: a random 0..1 per id, the same each time. */
internal class PixelHash(seed: Int) {
    private val seedMix = (seed.toLong() * 7919L) and 0xFFFFFFFFFFFFL

    fun rand(id: Long, salt: Int): Double {
        var x = (id + BIAS) * M1 + ((seedMix + salt * 104729L) and 0xFFFFFFFFFFFFL)
        x = x xor (x ushr 30); x *= M2
        x = x xor (x ushr 27); x *= M3
        x = x xor (x ushr 31)
        return (x ushr 11).toDouble() * (1.0 / (1L shl 53).toDouble())
    }

    /** -1..1, kept away from 0 (a move of next to nothing is no glitch). */
    fun signed(id: Long, salt: Int): Double {
        val r = rand(id, salt) * 2.0 - 1.0
        return sign(r) * (0.25 + 0.75 * kotlin.math.abs(r))
    }

    private companion object {
        const val BIAS = 1L shl 24
        const val M1 = -0x61c8864680b583ebL     // 0x9E3779B97F4A7C15
        const val M2 = -0x40a7b892e31b1a47L     // 0xBF58476D1CE4E5B9
        const val M3 = -0x6b2fb644ecceee15L     // 0x94D049BB133111EB
    }
}

/**
 * The shared part: a soft-rimmed round tip walked along the stroke, a mask of the strongest
 * reach per pixel, and each newly reached pixel set to [result] (the view there, worked on)
 * over the layer's own paint as it was before the stroke.
 */
internal abstract class MaskedPixelStroke(
    protected val doc: PaintDoc, layer: PaintLayer, protected val s: BrushSettings,
) : Stroke {
    protected val tiles = DragTiles(doc, layer, disp = false)
    protected val W = tiles.w
    protected val H = tiles.h
    protected val work = tiles.work         // the view under the brush (never changed here)
    private val own = tiles.own             // the layer's paint
    private val dirty = Dirty(doc, layer, tiles)
    // a library tip as its shape (ShapeTip), turned with the stroke - else the soft round one
    private val shapeTip = ShapeTip.of(s)
    private val heading = Heading()
    private val r = (shapeTip?.reach ?: (s.size * 0.5f)).roundToInt().coerceIn(1, 700)
    private val spacer = Spacer { max(1f, r * 0.25f) }
    private val mask: FloatArray
    private val orig: IntArray
    private val res: IntArray
    private var bx0 = Int.MAX_VALUE; private var by0 = Int.MAX_VALUE
    private var bx1 = -1; private var by1 = -1
    protected val seed = Random.nextInt(1 shl 30)
    protected val amount = s.strength.coerceIn(0f, 1f)
    private var segX = Float.NaN; private var segY = 0f

    init {
        GlitchScratch.ensure(W * H)
        mask = GlitchScratch.mask
        orig = GlitchScratch.orig
        res = GlitchScratch.res
    }

    // 🎮 on the card (gl/GlPixels) with the round brush: asked for at the first move (Distort knows
    // its way by then). A library tip as the shape: as before.
    private val cardLayer = layer
    private var card: CardPixels? = null
    private var cardAsked = false
    /** What the card needs to do this brush's work: kind (0 noise, 1 distort), its whole numbers, its others - or null. */
    protected open fun cardSpec(): Triple<Int, IntArray, FloatArray>? = null
    override fun flush() { card?.flush() }

    /** How far past the brush [result] reads (Distort: what moves in from outside it). */
    protected open val reach: Int = 2

    /** The worked-on view at (x, y), opaque ARGB. */
    protected abstract fun result(x: Int, y: Int): Int

    override fun moveTo(x: Float, y: Float, pressure: Float) {
        if (!cardAsked) {
            cardAsked = true
            if (cardFor(doc, cardLayer)) cardSpec()?.let {
                card = doc.card?.pixels(doc, cardLayer, it.first, it.second, it.third, shapeTip?.bitmap, shapeTip?.w ?: 0f, shapeTip?.h ?: 0f)
            }
        }
        card?.let { c ->
            spacer.walk(x, y) { cx, cy -> heading.update(cx, cy); c.dab(cx, cy, r.toFloat(), pressure.coerceIn(0.3f, 1f), heading.c, heading.s) }
            doc.touched()
            return
        }
        val fx = if (segX.isNaN()) x else segX; val fy = if (segX.isNaN()) y else segY
        val m = r + reach + 2f
        tiles.ensure((min(fx, x) - m).toInt(), (min(fy, y) - m).toInt(), (max(fx, x) + m).toInt(), (max(fy, y) + m).toInt())
        segX = x; segY = y
        spacer.walk(x, y) { cx, cy -> heading.update(cx, cy); dab(cx, cy, pressure) }
        dirty.flush()
    }

    private fun dab(cx: Float, cy: Float, pressure: Float) {
        val x0 = max(0, (cx - r).toInt()); val y0 = max(0, (cy - r).toInt())
        val x1 = min(W - 1, (cx + r).toInt() + 1); val y1 = min(H - 1, (cy + r).toInt() + 1)
        if (x1 < x0 || y1 < y0) return
        val k = pressure.coerceIn(0.3f, 1f)
        val rr = r.toFloat() * r
        val inv = 1f / r
        val tip = shapeTip
        val hc = heading.c; val hs = heading.s
        for (y in y0..y1) {
            val row = y * W
            val dy = y + 0.5f - cy
            val dy2 = dy * dy
            if (dy2 >= rr) continue
            for (x in x0..x1) {
                val dx = x + 0.5f - cx
                val d2 = dx * dx + dy2
                if (d2 >= rr) continue                      // (outside: no square root)
                val idx = row + x
                val was = mask[idx]
                if (was >= k) continue                      // (already as strong as this brush gets)
                // solid middle, a soft rim (the last quarter of the radius)
                val cov = if (tip != null) tip.at(dx, dy, hc, hs) * k
                    else ((1f - kotlin.math.sqrt(d2) * inv) * 4f).coerceAtMost(1f) * k
                if (cov <= was + 0.004f) continue
                if (was == 0f) {
                    orig[idx] = own[idx]
                    res[idx] = result(x, y)                 // once a pixel: the brush passes it again and again
                }
                mask[idx] = cov
                own[idx] = over(res[idx], cov, orig[idx])
                dirty.add(x, y)
            }
        }
        if (x0 < bx0) bx0 = x0; if (y0 < by0) by0 = y0
        if (x1 > bx1) bx1 = x1; if (y1 > by1) by1 = y1
    }

    /** Opaque [top] at coverage [a] over (straight-alpha ARGB) [under]. */
    private fun over(top: Int, a: Float, under: Int): Int {
        if (a >= 1f) return top or (0xFF shl 24)
        val ua8 = (under ushr 24) and 255
        if (ua8 == 0) return (top and 0xFFFFFF) or (((a * 255f + 0.5f).toInt()) shl 24)   // (on bare layer)
        val ua = ua8 / 255f
        val oa = a + ua * (1f - a)
        if (oa <= 0f) return 0
        fun ch(sh: Int): Int {
            val t = (top shr sh) and 255; val u = (under shr sh) and 255
            return ((t * a + u * ua * (1f - a)) / oa).roundToInt().coerceIn(0, 255)
        }
        return ((oa * 255f).roundToInt().coerceIn(0, 255) shl 24) or (ch(16) shl 16) or (ch(8) shl 8) or ch(0)
    }

    override fun end() {
        card?.let { it.end(); return }
        dirty.flush()
        // the mask cleared where this stroke went (the scratch is shared with the next)
        if (bx1 >= bx0) for (y in by0..by1) java.util.Arrays.fill(mask, y * W + bx0, y * W + bx1 + 1, 0f)
    }

    /** The view at (x, y), clamped to the picture, its tile read in first. */
    protected fun viewAt(x: Int, y: Int): Int {
        val cx = x.coerceIn(0, W - 1); val cy = y.coerceIn(0, H - 1)
        tiles.ensurePx(cx, cy)
        return work[cy * W + cx]
    }
}

/**
 * 🌫 Noise (the desktop's noise.py, per pixel): Film - grain strongest in the midtones, Even -
 * the same everywhere, Specks - scattered light and dark specks (Amount: how many). Grain size
 * in picture px; Colour 0 grey, up to every channel its own.
 */
internal class NoiseStroke(doc: PaintDoc, layer: PaintLayer, s: BrushSettings) : MaskedPixelStroke(doc, layer, s) {
    private val cell = s.noiseSize.coerceIn(1, 40)
    private val colour = s.noiseColour.coerceIn(0f, 1f)
    override fun cardSpec() = Triple(0, intArrayOf(seed, cell, s.noiseKind.ordinal, 0),
        FloatArray(12).also { it[0] = amount; it[1] = colour })

    /** A fast 32-bit hash (lowbias32) of grain cell [id] and [salt], this stroke's own. */
    private fun h32(id: Int, salt: Int): Int {
        var x = id * -0x61c88647 + seed + salt * 0x27d4eb2d
        x = x xor (x ushr 16); x *= 0x7feb352d
        x = x xor (x ushr 15); x *= -0x7b935975
        return x xor (x ushr 16)
    }

    /** A bell-shaped -1..1: three random bytes of one hash summed. */
    private fun bell(id: Int, salt: Int): Float {
        val h = h32(id, salt)
        return ((h and 255) + ((h ushr 8) and 255) + ((h ushr 16) and 255)) * (1f / 382.5f) - 1f
    }

    private fun cl(v: Float): Int { val i = (v + 0.5f).toInt(); return if (i < 0) 0 else if (i > 255) 255 else i }

    private fun rand01(id: Int, salt: Int): Float = (h32(id, salt) ushr 8) / 16777216f

    /** Channel [ch]'s own noise, [colour] of the way from the grey. */
    private fun tint(grey: Float, id: Int, ch: Int) = grey + (bell(id, 20 + ch) - grey) * colour

    override fun result(x: Int, y: Int): Int {
        val c = work[y * W + x]
        val r = (c shr 16) and 255; val g = (c shr 8) and 255; val b = c and 255
        val id = (y / cell) * 1000003 + (x / cell)
        val grey = bell(id, 0)
        val nr: Float; val ng: Float; val nb: Float
        when (s.noiseKind) {
            NoiseKind.SPECKS -> {
                // only the tails: a speck here or not, light or dark
                if (rand01(id, 40) > amount * 0.25f) return c or (0xFF shl 24)
                if (colour <= 0f) { val v = sign(grey) * 150f; nr = v; ng = v; nb = v }
                else { nr = sign(tint(grey, id, 0)) * 150f; ng = sign(tint(grey, id, 1)) * 150f; nb = sign(tint(grey, id, 2)) * 150f }
            }
            else -> {
                val w = if (s.noiseKind == NoiseKind.FILM) {
                    val l = (0.2126f * r + 0.7152f * g + 0.0722f * b) / 255f
                    0.25f + 3f * l * (1f - l)       // most in the midtones
                } else 1f
                val k = amount * 0.35f * 255f * w
                if (colour <= 0f) { val v = grey * k; nr = v; ng = v; nb = v }
                else { nr = tint(grey, id, 0) * k; ng = tint(grey, id, 1) * k; nb = tint(grey, id, 2) * k }
            }
        }
        return (0xFF shl 24) or (cl(r + nr) shl 16) or (cl(g + ng) shl 8) or cl(b + nb)
    }
}

/**
 * ⚡ Distort (a port of the desktop's distort.py): the view under the brush displaced in hard,
 * whole-pixel steps - Slices: bands slid sideways; Blocks: a staggered grid knocked aside;
 * Stretch: rows smeared from a cut on; Mixed: all three; Particles: small specks (Bands / 7)
 * each jumped a short way. Split pulls red and blue apart. Pixels move in from anywhere.
 */
internal class DistortStroke(doc: PaintDoc, layer: PaintLayer, s: BrushSettings) : MaskedPixelStroke(doc, layer, s) {
    private val hash = PixelHash(seed)
    private val size = s.distortSize.coerceIn(1, 400).toDouble()
    private val shift = s.distortShift.coerceIn(0, 800).toDouble()
    private val split = s.distortSplit.coerceIn(0, 80)
    // the kinds laid together (the one chosen and any more with it); Mixed is slices, blocks
    // and stretch at a share each
    private val kinds = s.distortMore + s.distortKind
    private val mixed = DistortKind.MIXED in kinds
    private val slicesK = if (DistortKind.SLICES in kinds) 1.0 else if (mixed) 0.75 else 0.0
    private val blocksK = if (DistortKind.BLOCKS in kinds) 1.0 else if (mixed) 0.6 else 0.0
    private val stretchK = if (DistortKind.STRETCH in kinds) 1.0 else if (mixed) 0.4 else 0.0
    private val particlesOn = DistortKind.PARTICLES in kinds
    override val reach: Int = 0     // (sources outside the brush are read in one by one: viewAt)

    // -- the way the stroke goes is the way it distorts -----------------------------------
    //
    // Bands slide, blocks are knocked and rows smear ALONG the stroke (and the bands lie
    // across it) - not always sideways across the picture, whichever way the brush was
    // drawn. The way is the stroke's first movement: its first points are held until the
    // finger has gone a little way, then laid; from there on it is this stroke's own (a
    // pixel is worked out once, so it cannot turn with the stroke later). A tap: sideways,
    // as it was. u runs along the stroke, v across it.
    private var dirC = 1.0; private var dirS = 0.0
    private var dirSet = false
    private val held = ArrayList<FloatArray>()
    private val turnAfter = max(8f, s.size * 0.08f)
    private var uLow = 0.0; private var uSpan = W.toDouble()

    private fun setWay(dx: Float, dy: Float) {
        val l = hypot(dx, dy)
        if (l > 1e-3f) { dirC = (dx / l).toDouble(); dirS = (dy / l).toDouble() }
        // how far the picture reaches along the stroke's way (where a stretch may be cut)
        val us = doubleArrayOf(0.0, W * dirC, H * dirS, W * dirC + H * dirS)
        uLow = us.min(); uSpan = us.max() - uLow
        dirSet = true
    }

    override fun moveTo(x: Float, y: Float, pressure: Float) {
        if (dirSet) { super.moveTo(x, y, pressure); return }
        held.add(floatArrayOf(x, y, pressure))
        val first = held[0]
        if (hypot(x - first[0], y - first[1]) < turnAfter) return
        setWay(x - first[0], y - first[1])
        for (h in held) super.moveTo(h[0], h[1], h[2])
        held.clear()
    }

    override fun end() {
        if (!dirSet) {              // (a tap, or the finger hardly moved)
            setWay(1f, 0f)
            for (h in held) super.moveTo(h[0], h[1], h[2])
            held.clear()
        }
        super.end()
    }

    // slices: the three band sizes and their offsets (as _slices)
    private val levels = arrayOf(doubleArrayOf(1.0, 1.0, 1.0), doubleArrayOf(3.3, 0.55, 0.7), doubleArrayOf(0.3, 0.45, 0.4))
    private val bandH = IntArray(3) { max(1, (size * levels[it][0]).roundToInt()) }
    private val bandOff = IntArray(3) { (hash.rand(it.toLong(), 90) * bandH[it]).toInt() }

    private fun slices(y: Int, amt: Double): Double {
        var dx = 0.0
        for (l in 0 until 3) {
            val band = Math.floorDiv(y + bandOff[l], bandH[l]).toLong()
            if (hash.rand(band, 10 + l) < amt * levels[l][1]) dx += hash.signed(band, 20 + l) * shift * levels[l][2]
        }
        return dx
    }

    private val bh = max(1, size.roundToInt())
    private val bw = max(1, (size * 2.2).roundToInt())

    private fun blocks(x: Int, y: Int, amt: Double, out: DoubleArray) {
        val row = Math.floorDiv(y, bh).toLong()
        val stagger = (hash.rand(row, 30) * bw).toLong()
        val col = Math.floorDiv(x + stagger, bw.toLong())
        val cell = row * 1000003L + col
        if (hash.rand(cell, 31) >= amt * 0.7) return
        out[0] += hash.signed(cell, 32) * shift
        if (hash.rand(cell, 33) < 0.35) out[1] += hash.signed(cell, 34) * shift * 0.35
    }

    private fun particles(x: Int, y: Int, amt: Double, out: DoubleArray) {
        val c = max(1, (size / 7.0).roundToInt())
        val cell = Math.floorDiv(y, c).toLong() * 1000003L + Math.floorDiv(x, c)
        if (hash.rand(cell, 50) >= amt) return
        val reach = shift * hash.rand(cell, 51).let { it * it } + 1.0
        val angle = hash.rand(cell, 52) * 2.0 * PI
        out[0] += cos(angle) * reach
        out[1] += sin(angle) * reach
    }

    /** Stretch: the place (x along the way) takes its colour from - the cut, past it in a stretched band. */
    private fun stretch(x: Int, y: Int, amt: Double): Int {
        val bandH = max(1, (size * 0.6).roundToInt())
        val band = Math.floorDiv(y, bandH).toLong()
        if (hash.rand(band, 40) >= amt * 0.5) return x
        val cut = (uLow + hash.rand(band, 41) * uSpan).toInt()
        val rightward = hash.rand(band, 42) < 0.5
        return if ((rightward && x > cut) || (!rightward && x < cut)) cut else x
    }

    override fun cardSpec() = Triple(1, intArrayOf(seed, split, 0, 0), floatArrayOf(
        amount, size.toFloat(), shift.toFloat(), dirC.toFloat(), dirS.toFloat(), uLow.toFloat(), uSpan.toFloat(),
        slicesK.toFloat(), blocksK.toFloat(), stretchK.toFloat(), if (particlesOn) 1f else 0f, 0f))

    private val d = DoubleArray(2)

    override fun result(x: Int, y: Int): Int {
        val a = amount.toDouble()
        // the pixel's place along (u) and across (v) the stroke's way: the pattern is laid
        // out in those; what it moves by is turned back into the picture's x and y - so a
        // pixel nothing moves stays exactly itself
        val u = Math.floor(x * dirC + y * dirS).toInt()
        val v = Math.floor(-x * dirS + y * dirC).toInt()
        d[0] = 0.0; d[1] = 0.0
        if (slicesK > 0.0) d[0] += slices(v, a * slicesK)
        if (blocksK > 0.0) blocks(u, v, a * blocksK, d)
        if (particlesOn) particles(u, v, a, d)
        if (stretchK > 0.0) {
            // (smeared from the cut on: it takes the colour that far back along the way)
            d[0] += u - stretch(u, v, a * stretchK)
        }
        val sx = x - Math.rint(d[0] * dirC - d[1] * dirS).toInt()
        val sy = y - Math.rint(d[0] * dirS + d[1] * dirC).toInt()
        val c = viewAt(sx, sy)
        if (split == 0) return c or (0xFF shl 24)
        // red one way along the stroke, blue the other
        val ox = Math.rint(split * dirC).toInt(); val oy = Math.rint(split * dirS).toInt()
        val red = (viewAt(sx - ox, sy - oy) shr 16) and 255
        val blue = viewAt(sx + ox, sy + oy) and 255
        return (0xFF shl 24) or (red shl 16) or (c and 0xFF00) or blue
    }
}

/**
 * 🔍 Sharpen (the desktop's Sharpen mode, gpu_fx._SHARPEN): the view under the brush made sharper.
 * Unsharp - the difference from a blur Radius px wide added again; Crisp edges - a shock filter: a
 * pixel on a soft edge's dark side takes the darkest colour within Radius, on the light side the
 * lightest, so a smudged contour becomes a clean step; Clarity - unsharp on the lightness alone over
 * six times Radius (local contrast, colours kept). Threshold: smaller lightness steps left alone.
 *
 * On the card (gl/GlPixels kind 2) it is the desktop's to the formula: separable Gaussian and
 * darkest / lightest passes, made tile by tile where the brush reaches. Off the card, a cheap
 * stand-in: the blur and the extremes from two rings of taps.
 */
internal class SharpenStroke(doc: PaintDoc, layer: PaintLayer, s: BrushSettings) : MaskedPixelStroke(doc, layer, s) {
    private val kind = s.sharpenKind
    private val radius = s.sharpenRadius.coerceIn(1, 60)
    private val thresh = s.sharpenThreshold.coerceIn(0, 50) / 255f
    private val ring = if (kind == SharpenKind.CLARITY) radius * 6 else radius
    override val reach: Int = ring * 2
    override fun cardSpec() = Triple(2, intArrayOf(seed, kind.ordinal, 0, 0),
        FloatArray(12).also { it[0] = amount; it[1] = radius.toFloat(); it[2] = thresh })

    private fun lum(c: Int) = (0.299f * ((c shr 16) and 255) + 0.587f * ((c shr 8) and 255) + 0.114f * (c and 255)) / 255f

    override fun result(x: Int, y: Int): Int {
        val c = viewAt(x, y)
        val cr = ((c shr 16) and 255) / 255f; val cg = ((c shr 8) and 255) / 255f; val cb = (c and 255) / 255f
        // the blur: the middle and two rings of 8 (at the reach and twice it), Gaussian-ish weights
        var sr = cr * 4f; var sg = cg * 4f; var sb = cb * 4f; var ws = 4f
        var dk = c; var lt = c; var dl = lum(c); var ll = dl
        for (ringK in 1..2) {
            val d = ring * ringK.toFloat()
            val w = if (ringK == 1) 2f else 1f
            for (i in 0 until 8) {
                val a = i * (PI / 4.0)
                val q = viewAt(x + (cos(a) * d).roundToInt(), y + (sin(a) * d).roundToInt())
                sr += w * ((q shr 16) and 255) / 255f; sg += w * ((q shr 8) and 255) / 255f; sb += w * (q and 255) / 255f; ws += w
                val l = lum(q)
                if (l < dl) { dl = l; dk = q }
                if (l > ll) { ll = l; lt = q }
            }
        }
        val br = sr / ws; val bg = sg / ws; val bb = sb / ws
        val lc = 0.299f * cr + 0.587f * cg + 0.114f * cb
        val d = lc - (0.299f * br + 0.587f * bg + 0.114f * bb)
        val gate = if (thresh > 0f) smooth(thresh, thresh * 2f, kotlin.math.abs(d)) else 1f
        val o = FloatArray(3)
        when (kind) {
            SharpenKind.SHARPEN -> {
                val k = 3f * amount * gate
                o[0] = cr + k * (cr - br); o[1] = cg + k * (cg - bg); o[2] = cb + k * (cb - bb)
            }
            SharpenKind.CLARITY -> {
                val v = 2f * amount * gate * d * (0.3f + 2.8f * lc * (1f - lc))
                o[0] = cr + v; o[1] = cg + v; o[2] = cb + v
            }
            SharpenKind.CRISP -> {
                val span = ll - dl
                val lo = max(thresh, 0.02f)
                val t = amount * smooth(lo, lo + 0.08f, span) * smooth(0f, 0.12f * span + 1e-4f, kotlin.math.abs(d))
                val to = if (d < 0f) dk else lt
                o[0] = cr + (((to shr 16) and 255) / 255f - cr) * t
                o[1] = cg + (((to shr 8) and 255) / 255f - cg) * t
                o[2] = cb + ((to and 255) / 255f - cb) * t
            }
        }
        fun ch(v: Float) = (v.coerceIn(0f, 1f) * 255f + 0.5f).toInt()
        return (0xFF shl 24) or (ch(o[0]) shl 16) or (ch(o[1]) shl 8) or ch(o[2])
    }

    private fun smooth(e0: Float, e1: Float, x: Float): Float {
        val t = ((x - e0) / (e1 - e0)).coerceIn(0f, 1f)
        return t * t * (3f - 2f * t)
    }
}
