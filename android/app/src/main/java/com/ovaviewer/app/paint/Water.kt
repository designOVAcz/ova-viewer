package com.ovaviewer.app.paint

import kotlin.math.floor
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sqrt

/** A big watercolour brush works its wash out pixel by pixel, as before (the debug build's benchmark compares the two). */
@Volatile internal var coarseOff = false
/** (benchmark) ns in: the dabs, the cells, the blur, the pixels; pixels laid; flushes */
internal val waterNs = LongArray(6)

/** Scratch for one watercolour stroke at a time (the wash's area and pigment, the paint before). */
private object WaterScratch {
    var shape = FloatArray(0); private set
    var load = FloatArray(0); private set
    var orig = IntArray(0); private set
    var had = BooleanArray(0); private set
    fun ensure(n: Int) {
        if (shape.size < n) { shape = FloatArray(n); load = FloatArray(n); orig = IntArray(n); had = BooleanArray(n) }
    }
    /** By cells (a big brush): the pigment each cell was last laid with. */
    var laid = FloatArray(0); private set
    fun cells(n: Int) { if (laid.size < n) laid = FloatArray(n) }
    // a compose's box: its wet area, blur, paper and blooms (grown as needed, kept)
    var wa = FloatArray(0); private set
    var blur = FloatArray(0); private set
    var tmp = FloatArray(0); private set
    var paper = FloatArray(0); private set
    var bloom = FloatArray(0); private set
    var out = IntArray(0); private set
    fun box(n: Int) {
        if (wa.size < n) {
            wa = FloatArray(n); blur = FloatArray(n); tmp = FloatArray(n)
            paper = FloatArray(n); bloom = FloatArray(n); out = IntArray(n)
        }
    }
}

/**
 * 💧 The watercolour paper's tooth, 0..1: two value noises (its grain and a finer one), worked
 * out once as a 512 px tile that repeats (seamlessly: the noises' lattices wrap at the tile) -
 * it was two noise calls a pixel at every lay. Kept for the last paper scale.
 */
internal object PaperTile {
    const val SHIFT = 9
    const val SIZE = 1 shl SHIFT
    const val MASK = SIZE - 1
    private var key = Float.NaN
    private var tile = FloatArray(0)

    fun of(scale: Float): FloatArray {
        if (scale == key) return tile
        // lattices that fit the tile a whole number of times (the scale off by a few % at most)
        val p1 = max(1, (SIZE / scale).roundToInt()); val p2 = max(1, (SIZE / (scale * 0.45f)).roundToInt())
        val c1 = SIZE.toFloat() / p1; val c2 = SIZE.toFloat() / p2
        tile = FloatArray(SIZE * SIZE) { i ->
            val x = i and MASK; val y = i shr SHIFT
            0.6f * wrapNoise(x / c1, y / c1, 11, p1) + 0.4f * wrapNoise(x / c2, y / c2, 23, p2)
        }
        key = scale
        return tile
    }

    /** Value noise whose lattice repeats every [p] cells. */
    private fun wrapNoise(x: Float, y: Float, seed: Int, p: Int): Float {
        val xi = floor(x).toInt(); val yi = floor(y).toInt()
        val fx = x - xi; val fy = y - yi
        val ux = fx * fx * (3f - 2f * fx); val uy = fy * fy * (3f - 2f * fy)
        fun h(a: Int, b: Int): Float {
            var n = a.mod(p) * 374761393 + b.mod(p) * 668265263 + seed * 1274126177
            n = (n xor (n ushr 13)) * 1274126177
            return ((n xor (n ushr 16)) and 0xFFFFFF) / 16777215f
        }
        val a = h(xi, yi); val b = h(xi + 1, yi); val c = h(xi, yi + 1); val d = h(xi + 1, yi + 1)
        return a + (b - a) * ux + (c - a) * uy + (a - b - c + d) * ux * uy
    }
}

/**
 * 💧 Watercolour (the desktop's WaterStroke, ported): a wash, not dabs that pile up.
 *
 * The dabs keep the wet area (the strongest reach: a soft disc, full to 55 % of the radius - or
 * a library tip's shape, ShapeTip) and the pigment in it. Each move, the touched piece is laid
 * again from the layer as it was:
 *  - the edge: the wet area cut at a wandering line (Bleed: an organic outline), soft by Wet;
 *  - dry brush: where the wash thins out on a dry brush, the paper's tooth breaks it;
 *  - wet edges: pigment pooled at the rim (the area minus its blur), the middle paler (Edges);
 *  - granulation: pigment settled in the paper's valleys (Granulate, Paper: its scale);
 *  - a glaze (Beer-Lambert): the colour as a filter, paler where thin, deeper where it pooled -
 *    over the paint under it, yellow over blue goes green, white on white shows nothing.
 * The paper is the same under every stroke (laid in picture pixels), the bleed differs.
 *
 * [buffered]: laid into a blend mode's own buffer (BlendStroke), not a layer of the picture -
 * the glaze over white then (as the desktop's), the mode mixes it with what is under. (It used
 * to read the picture through DragTiles there too, whose scratch BlendStroke's own tiles share:
 * the two overwrote each other and the wash came out wrong or not at all.)
 *
 * Speed (a phone): the light per channel at each pigment density, sRGB <-> linear and the paper's
 * and blooms' noise are looked up or worked out once per pixel per lay - they were several pow()
 * and four noise() calls a pixel, at every move, over the whole box.
 */
internal class WaterStroke(
    private val doc: PaintDoc, private val layer: PaintLayer, private val s: BrushSettings, colour: Int,
    private val buffered: Boolean = false,
    // (a blend mode's stroke on the card: its buffer's sink - the wash is laid there, see card)
    private val blendSink: CardSink? = null,
) : Stroke {
    private val tiles = if (buffered) null else DragTiles(doc, layer, disp = false)
    private val W = doc.width
    private val H = doc.height
    private val own = tiles?.own
    private val view = tiles?.work      // what shows under the brush as the stroke began (never changed here)
    private val dirty = tiles?.let { Dirty(doc, layer, it) }
    private val r = (s.size * 0.5f).coerceIn(1f, 500f)
    private val shapeTip = ShapeTip.of(s)
    private val heading = Heading()
    // how far a dab reaches: the round one's radius, a tip's half diagonal
    private val reachR = shapeTip?.reach ?: r
    private val spacer = Spacer { max(1f, r * 0.12f) }
    private val shape: FloatArray
    private val load: FloatArray
    private val orig: IntArray
    private val had: BooleanArray
    private var bx0 = Int.MAX_VALUE; private var by0 = Int.MAX_VALUE; private var bx1 = -1; private var by1 = -1
    // 💦 on a wet canvas the wash itself runs: wetter, its edge wandering and pooling more
    private val onWet = if (RealPaint.wetCanvas) RealPaint.water / 100f else -1f
    private val wet = (if (onWet >= 0f) max(s.waterWet, 0.5f + 0.5f * onWet) else s.waterWet).coerceIn(0f, 1f)
    private val edgeAmt = (if (onWet >= 0f) max(s.waterEdge, 0.6f + 0.35f * onWet) else s.waterEdge).coerceIn(0f, 1f)
    private val grain = s.waterGrain.coerceIn(0f, 1f)
    private val bleed = (if (onWet >= 0f) s.waterBleed + 0.45f * onWet else s.waterBleed).coerceIn(0f, 1f)
    private val paperScale = 3f + 14f * s.waterPaper.coerceIn(0f, 1f)      // px: fine (hot press) .. rough
    private val bleedSeed = kotlin.random.Random.nextInt(1 shl 20)
    private val margin = (r * (0.05f + 0.10f * wet) * 3f).roundToInt() + 2
    private val rimBlur = max(1, (r * (0.05f + 0.10f * wet)).roundToInt())      // the wet edges' box blur radius
    private val paperTile = PaperTile.of(paperScale)
    private val opacity = s.opacity.coerceIn(0f, 1f)
    private var segX = Float.NaN; private var segY = 0f

    // the colour as light through it at each density d (0..D_MAX): colour^d per channel (linear)
    private val lin = floatArrayOf(LIN8[(colour shr 16) and 255], LIN8[(colour shr 8) and 255], LIN8[colour and 255])
    private val tr = FloatArray(STEPS) { lin[0].pow(it * D_MAX / (STEPS - 1)) }
    private val tg = FloatArray(STEPS) { lin[1].pow(it * D_MAX / (STEPS - 1)) }
    private val tb = FloatArray(STEPS) { lin[2].pow(it * D_MAX / (STEPS - 1)) }
    // buffered: the glaze over white at each density, straight ARGB (the desktop's _glaze)
    // Body: the pigment also covers, under the glaze - an opaque share rising with the density
    // (full from d = 1). A pure glaze lets all of a white or pale pigment's light through, so
    // white laid nothing; with body it lays as gouache does.
    private val body = s.waterBody.coerceIn(0f, 1f)
    private val pr = ((colour shr 16) and 255) / 255f
    private val pg = ((colour shr 8) and 255) / 255f
    private val pb = (colour and 255) / 255f
    private fun bodyAt(k: Int, glazeA: Float) = body * min(1f, k * D_MAX / (STEPS - 1)) * (1f - glazeA)
    private val white: IntArray? = if (!buffered) null else IntArray(STEPS) { k ->
        val sr = srgb(tr[k]); val sg = srgb(tg[k]); val sb = srgb(tb[k])
        val a = (1f - min(sr, min(sg, sb))).coerceIn(0f, 1f)
        val bd = bodyAt(k, a)
        val ta = a + bd
        if (ta <= 0.002f) 0 else {
            // premultiplied: the glaze's C·a = a - (1 - t), the body's P·bd; straight again over ta
            fun ch(t: Float, p: Float) = ((((a - (1f - t)).coerceIn(0f, 1f) + p * bd) / ta).coerceIn(0f, 1f) * 255f + 0.5f).toInt()
            ((ta * 255f + 0.5f).toInt().coerceIn(0, 255) shl 24) or (ch(sr, pr) shl 16) or (ch(sg, pg) shl 8) or ch(sb, pb)
        }
    }

    // 🎮 on the card (gl/GlWash): a layer's own wash, or a blend mode's (into that stroke's buffer there)
    private val cardP = floatArrayOf(wet, edgeAmt, grain, bleed, body, r, rimBlur.toFloat(), lin[0], lin[1], lin[2], pr, pg, pb)
    private val card: CardWash? = when {
        blendSink != null -> doc.card?.washInto(blendSink, cardP, bleedSeed, paperTile, shapeTip?.bitmap, shapeTip?.w ?: 0f, shapeTip?.h ?: 0f)
        !buffered && cardFor(doc, layer) -> doc.card?.wash(doc, layer, cardP, bleedSeed, paperTile, shapeTip?.bitmap, shapeTip?.w ?: 0f, shapeTip?.h ?: 0f)
        else -> null
    }

    init {
        WaterScratch.ensure(W * H)
        shape = WaterScratch.shape; load = WaterScratch.load; orig = WaterScratch.orig; had = WaterScratch.had
    }

    // -- a big brush: the wash worked out on a coarser grid ----------------------------------
    //
    // The wash's area, its wandering edge, the rim's blur and the pigment are soft things: for
    // a brush of 100 px and up they are worked out one cell for every f x f pixels (f = 2..6
    // with the size) and taken between the cells when the paint is laid - which stays pixel by
    // pixel: the glaze over what is under it, the paper's grain, the dry brush's broken edge.
    // At every pixel it was the whole of a 641 px brush's box (700 000 px: noise, two blurs,
    // the glaze) at every touch event: 0.3-1.4 s each on a phone. Under 96 px: as it was (f = 1).
    private val f = if (r < 48f || coarseOff) 1 else (r / 48f).roundToInt().coerceIn(2, 6)
    private val Wc = (W + f - 1) / f
    private val Hc = (H + f - 1) / f
    private val rimBlurC = max(1, (rimBlur.toFloat() / f).roundToInt())
    private val laidAt: FloatArray = if (f > 1) { WaterScratch.cells(Wc * Hc); WaterScratch.laid } else FloatArray(0)
    // since the last flush, row by row of cells: from where to where the wash changed (a dab
    // moved on changes a crescent - its box is half the dab: laid by the box, a 641 px brush
    // glazed 370 000 pixels a touch event for a 40 px step)
    private val rowMin = IntArray(if (f > 1) Hc else 0) { Int.MAX_VALUE }
    private val rowMax = IntArray(if (f > 1) Hc else 0) { -1 }
    private var cb0 = Int.MAX_VALUE; private var cb1 = Int.MAX_VALUE; private var cb2 = -1; private var cb3 = -1   // the stroke, cells
    private var cp0 = Int.MAX_VALUE; private var cp1 = Int.MAX_VALUE; private var cp2 = -1; private var cp3 = -1   // since the last flush
    private var hx0 = Int.MAX_VALUE; private var hy0 = Int.MAX_VALUE; private var hx1 = -1; private var hy1 = -1   // written, px

    private fun moveCoarse(x: Float, y: Float, pressure: Float) {
        val t0 = System.nanoTime()
        try { moveCoarse0(x, y, pressure) } finally { waterNs[0] += System.nanoTime() - t0 }
    }

    private fun moveCoarse0(x: Float, y: Float, pressure: Float) {
        var d0 = Int.MAX_VALUE; var d1 = Int.MAX_VALUE; var d2 = -1; var d3 = -1
        spacer.walk(x, y) { cx, cy ->
            heading.update(cx, cy)
            val scale = 0.6f + 0.4f * pressure
            val rr = reachR * scale
            val a0 = max(0, ((cx - rr) / f).toInt()); val b0 = max(0, ((cy - rr) / f).toInt())
            val a1 = min(Wc - 1, ((cx + rr) / f).toInt() + 1); val b1 = min(Hc - 1, ((cy + rr) / f).toInt() + 1)
            if (a0 > a1 || b0 > b1) return@walk
            val pig = opacity * (0.5f + 0.5f * pressure)
            val tip = shapeTip
            val hc = heading.c; val hs = heading.s
            for (py in b0..b1) for (px in a0..a1) {
                val ox = (px + 0.5f) * f - cx; val oy = (py + 0.5f) * f - cy
                val disc = if (tip != null) tip.at(ox, oy, hc, hs, scale) else {
                    val d = hypot(ox, oy) / rr
                    if (d >= 1f) 0f else if (d <= 0.55f) 1f else ((1f - d) / 0.45f).let { it * it * (3f - 2f * it) }
                }
                if (disc <= 0f) continue
                val i = py * Wc + px
                val p = pig * min(1f, 3f * disc)
                // laid again where the wash grows, or its pigment by more than a fiftieth since it
                // was last laid there. (The pressure creeps up from dab to dab: every dab then
                // "changed" its whole disc by a hair, and the whole disc was laid again at every
                // touch event - 600 000 pixels of glaze for a crescent of new wash.)
                val grows = disc > shape[i]
                if (grows) shape[i] = disc
                if (p > load[i]) load[i] = p
                if (grows || load[i] > laidAt[i] + 0.02f) {
                    if (px < d0) d0 = px; if (px > d2) d2 = px
                    if (py < d1) d1 = py; if (py > d3) d3 = py
                    if (px < rowMin[py]) rowMin[py] = px
                    if (px > rowMax[py]) rowMax[py] = px
                }
            }
        }
        if (d2 < d0 || d3 < d1) return
        cb0 = min(cb0, d0); cb1 = min(cb1, d1); cb2 = max(cb2, d2); cb3 = max(cb3, d3)
        cp0 = min(cp0, d0); cp1 = min(cp1, d1); cp2 = max(cp2, d2); cp3 = max(cp3, d3)
    }

    private fun flushCoarse() {
        if (cp2 < cp0 || cp3 < cp1) return
        val reach = 2 * rimBlurC + 1
        composeCoarse(max(0, cp0 - 2 * reach), max(0, cp1 - 2 * reach), min(Wc - 1, cp2 + 2 * reach), min(Hc - 1, cp3 + 2 * reach),
                      max(0, cp0 - reach), max(0, cp1 - reach), min(Wc - 1, cp2 + reach), min(Hc - 1, cp3 + reach))
        for (y in max(0, cp1)..min(Hc - 1, cp3)) { rowMin[y] = Int.MAX_VALUE; rowMax[y] = -1 }
        cp0 = Int.MAX_VALUE; cp1 = Int.MAX_VALUE; cp2 = -1; cp3 = -1
        dirty?.flush()
    }

    /** As [compose], the wash in cells [x0..x1] x [y0..y1], laid over the pixels of cells [wx0..wx1] x [wy0..wy1]. */
    private fun composeCoarse(x0: Int, y0: Int, x1: Int, y1: Int, wx0: Int, wy0: Int, wx1: Int, wy1: Int) {
        val w = x1 - x0 + 1; val h = y1 - y0 + 1
        if (w < 2 || h < 2) return
        val fx0 = wx0 * f; val fy0 = wy0 * f
        val fx1 = min(W - 1, (wx1 + 1) * f - 1); val fy1 = min(H - 1, (wy1 + 1) * f - 1)
        val ww = fx1 - fx0 + 1; val wh = fy1 - fy0 + 1
        if (ww <= 0 || wh <= 0) return
        tiles?.ensure(fx0, fy0, fx1, fy1)
        WaterScratch.box(max(w * h, ww * wh))
        val wa = WaterScratch.wa; val dens = WaterScratch.paper; val bloomA = WaterScratch.bloom
        val hw = 0.04f + 0.24f * wet
        val dry = 1f - wet
        val bleedCell = r * 0.9f + 4f
        val t0 = System.nanoTime()
        for (j in 0 until h) {
            val by = (y0 + j + 0.5f) * f
            val row = (y0 + j) * Wc + x0
            for (i in 0 until w) {
                val k = j * w + i
                val sh = shape[row + i]
                if (sh <= 0f) { wa[k] = 0f; bloomA[k] = 0.5f; continue }
                val bx = (x0 + i + 0.5f) * f
                val b = noise(bx / bleedCell, by / bleedCell, bleedSeed)
                bloomA[k] = noise(bx / 23f, by / 23f, bleedSeed + 7)
                val t = 0.5f + 0.36f * bleed * (b - 0.5f) * 2f
                wa[k] = smooth(t - hw, t + hw, sh)
            }
        }
        val blur = WaterScratch.blur
        val t1 = System.nanoTime()
        boxBlur(wa, WaterScratch.tmp, w, h, rimBlurC); boxBlur(WaterScratch.tmp, blur, w, h, rimBlurC)
        val t2 = System.nanoTime()
        // the pigment's density in each cell (the paper's grain comes in pixel by pixel, below)
        for (j in 0 until h) {
            val row = (y0 + j) * Wc + x0
            for (i in 0 until w) {
                val k = j * w + i
                val a = wa[k]
                if (i + x0 in wx0..wx1 && j + y0 in wy0..wy1) laidAt[row + i] = load[row + i]
                dens[k] = if (a <= 0f) 0f else {
                    val rim = max(0f, (a - blur[k]) * 2f)
                    load[row + i] * ((1f - 0.38f * edgeAmt) + 2.4f * edgeAmt * rim) * (1f + 0.22f * wet * (bloomA[k] - 0.5f) * 2f) * a
                }
            }
        }
        val out = WaterScratch.out
        val toD = (STEPS - 1) / D_MAX
        val inv = 1f / f
        val reach = 2 * rimBlurC + 1
        for (j in 0 until wh) {
            val py = fy0 + j
            val v = ((py + 0.5f) * inv - 0.5f - y0).coerceIn(0f, h - 1.001f)
            val j0 = v.toInt(); val ty = v - j0
            // this row's pixels to lay: the changed cells' span in the rows as far as the rim's
            // blur reaches, and that far to both sides (the rest of the box: as it is)
            var s0 = Int.MAX_VALUE; var s1 = -1
            if (own != null) {
                val cy = py / f
                for (yy in max(0, cy - reach)..min(Hc - 1, cy + reach)) {
                    if (rowMin[yy] < s0) s0 = rowMin[yy]
                    if (rowMax[yy] > s1) s1 = rowMax[yy]
                }
                if (s1 >= s0) { s0 = (s0 - reach) * f; s1 = (s1 + reach + 1) * f - 1 }
            } else { s0 = 0; s1 = W }
            for (i in 0 until ww) {
                val px = fx0 + i
                if (px < s0 || px > s1) { out[j * ww + i] = own!![py * W + px]; continue }
                val u = ((px + 0.5f) * inv - 0.5f - x0).coerceIn(0f, w - 1.001f)
                val i0 = u.toInt(); val tx = u - i0
                val g0 = j0 * w + i0
                val idx = py * W + px
                val o = j * ww + i
                var a = lerp2(wa, g0, w, tx, ty)
                val g = paper(px, py)
                if (a > 0f && a < 0.98f && dry > 0f) {
                    // dry brush: where the wash thins out the paper's tooth breaks it - pixel by pixel
                    // (only in the wash's fading edge, as pixel by pixel it only ever can: between
                    // cells the shape reads a little low just inside the outline, and single
                    // pixels of bare paper stood in the dark rim)
                    val thin = 1f - lerp2(shape, (y0 + j0) * Wc + x0 + i0, Wc, tx, ty)
                    if (thin > 0f && 1f - g < dry * 0.9f * thin * sqrt(thin) - 0.08f) a = 0f
                }
                if (a <= 0.003f) { out[o] = if (had[idx]) orig[idx] else (own?.get(idx) ?: 0); continue }
                if (!had[idx]) { had[idx] = true; orig[idx] = own?.get(idx) ?: 0 }
                val d = lerp2(dens, g0, w, tx, ty) * (1f + 1.5f * grain * (0.5f - g))
                val step = (d.coerceIn(0f, D_MAX) * toD + 0.5f).toInt()
                out[o] = if (white != null) white[step] else glaze(orig[idx], view!![idx], step)
            }
        }
        val t3 = System.nanoTime()
        waterNs[1] += t1 - t0; waterNs[2] += t2 - t1; waterNs[3] += t3 - t2; waterNs[4] += ww.toLong() * wh; waterNs[5]++
        if (fx0 < hx0) hx0 = fx0; if (fy0 < hy0) hy0 = fy0; if (fx1 > hx1) hx1 = fx1; if (fy1 > hy1) hy1 = fy1
        if (own != null) {
            for (j in 0 until wh) System.arraycopy(out, j * ww, own, (fy0 + j) * W + fx0, ww)
            dirty?.addBox(fx0, fy0, fx1, fy1)
        } else {
            layer.bitmap.setPixels(out, 0, ww, fx0, fy0, ww, wh)
            doc.touched()
        }
    }

    override fun moveTo(x: Float, y: Float, pressure: Float) {
        card?.let { c ->
            spacer.walk(x, y) { cx, cy ->
                heading.update(cx, cy)
                val scale = 0.6f + 0.4f * pressure
                c.dab(cx, cy, reachR * scale, opacity * (0.5f + 0.5f * pressure), heading.c, heading.s, scale)
            }
            return
        }
        if (f > 1) {
            val m = reachR + margin + 3f
            val fx = if (segX.isNaN()) x else segX; val fy = if (segX.isNaN()) y else segY
            tiles?.ensure((min(fx, x) - m).toInt(), (min(fy, y) - m).toInt(), (max(fx, x) + m).toInt(), (max(fy, y) + m).toInt())
            segX = x; segY = y
            moveCoarse(x, y, pressure)
            return
        }
        val fx = if (segX.isNaN()) x else segX; val fy = if (segX.isNaN()) y else segY
        val m = reachR + margin + 3f
        tiles?.ensure((min(fx, x) - m).toInt(), (min(fy, y) - m).toInt(), (max(fx, x) + m).toInt(), (max(fy, y) + m).toInt())
        segX = x; segY = y
        var dx0 = Int.MAX_VALUE; var dy0 = Int.MAX_VALUE; var dx1 = -1; var dy1 = -1
        spacer.walk(x, y) { cx, cy ->
            heading.update(cx, cy)
            val scale = 0.6f + 0.4f * pressure
            val rr = reachR * scale
            val a0 = max(0, (cx - rr).toInt()); val b0 = max(0, (cy - rr).toInt())
            val a1 = min(W - 1, (cx + rr).toInt() + 1); val b1 = min(H - 1, (cy + rr).toInt() + 1)
            // (off the picture: nothing - a dab beside or below it made an empty box, laid as a
            // negative size, and the app closed)
            if (a0 > a1 || b0 > b1) return@walk
            val pig = opacity * (0.5f + 0.5f * pressure)
            val tip = shapeTip
            val hc = heading.c; val hs = heading.s
            for (py in b0..b1) for (px in a0..a1) {
                val ox = px + 0.5f - cx; val oy = py + 0.5f - cy
                val disc = if (tip != null) tip.at(ox, oy, hc, hs, scale) else {
                    val d = hypot(ox, oy) / rr
                    if (d >= 1f) 0f else if (d <= 0.55f) 1f else ((1f - d) / 0.45f).let { it * it * (3f - 2f * it) }
                }
                if (disc <= 0f) continue
                val i = py * W + px
                if (!had[i]) { had[i] = true; orig[i] = own?.get(i) ?: 0 }
                val p = pig * min(1f, 3f * disc)
                // only where the wash changes is it laid again (a dab mostly covers the last
                // one's: its leading edge is what is new - a big brush laid its whole box)
                if (disc > shape[i] || p > load[i]) {
                    if (disc > shape[i]) shape[i] = disc
                    if (p > load[i]) load[i] = p
                    if (px < dx0) dx0 = px; if (px > dx1) dx1 = px
                    if (py < dy0) dy0 = py; if (py > dy1) dy1 = py
                }
            }
        }
        if (dx1 < dx0 || dy1 < dy0) return
        bx0 = min(bx0, dx0); by0 = min(by0, dy0); bx1 = max(bx1, dx1); by1 = max(by1, dy1)
        // laid at the flush, once for all the moves since (see Stroke.flush)
        px0 = min(px0, dx0); py0 = min(py0, dy0); px1 = max(px1, dx1); py1 = max(py1, dy1)
    }

    // what the dabs since the last flush reached
    private var px0 = Int.MAX_VALUE; private var py0 = Int.MAX_VALUE; private var px1 = -1; private var py1 = -1

    override fun flush() {
        card?.let { it.flush(); doc.touched(); return }
        if (f > 1) { flushCoarse(); return }
        if (px1 < px0 || py1 < py0) return
        // laid where it changed and as far round as its rim's blur reaches (two box passes of
        // rb); worked out that far again, so the blur there sees the wash beyond (no seams)
        val reach = 2 * rimBlur + 1
        compose(max(0, px0 - 2 * reach), max(0, py0 - 2 * reach), min(W - 1, px1 + 2 * reach), min(H - 1, py1 + 2 * reach),
                max(0, px0 - reach), max(0, py0 - reach), min(W - 1, px1 + reach), min(H - 1, py1 + reach))
        px0 = Int.MAX_VALUE; py0 = Int.MAX_VALUE; px1 = -1; py1 = -1
        dirty?.flush()
    }

    /**
     * The wash worked out over [x0..x1] × [y0..y1] and laid again, from the paint as it was,
     * over [wx0..wx1] × [wy0..wy1] (inside it: the rest only feeds the rim's blur).
     */
    private fun compose(x0: Int, y0: Int, x1: Int, y1: Int, wx0: Int, wy0: Int, wx1: Int, wy1: Int) {
        val w = x1 - x0 + 1; val h = y1 - y0 + 1
        WaterScratch.box(w * h)
        val wa = WaterScratch.wa; val paperA = WaterScratch.paper; val bloomA = WaterScratch.bloom
        // the wet area with its wandering edge (and dry-brush holes); the paper and the blooms
        // there, once a pixel
        val hw = 0.04f + 0.24f * wet
        val dry = 1f - wet
        val bleedCell = r * 0.9f + 4f
        // the wandering edge's and the blooms' noises are slow (cells of 16 px and more): worked
        // out every 4 px and taken between (the same to the eye, a quarter of the noise calls)
        val coarse = bleedCell >= 16f
        val gw = w / 4 + 2; val gh = h / 4 + 2
        val gB = if (coarse) FloatArray(gw * gh) { noise((x0 + (it % gw) * 4) / bleedCell, (y0 + (it / gw) * 4) / bleedCell, bleedSeed) } else null
        val gL = if (coarse) FloatArray(gw * gh) { noise((x0 + (it % gw) * 4) / 23f, (y0 + (it / gw) * 4) / 23f, bleedSeed + 7) } else null
        for (j in 0 until h) {
            val by = y0 + j
            val row = by * W + x0
            val gj = j shr 2; val ty = (j and 3) * 0.25f
            for (i in 0 until w) {
                val k = j * w + i
                val sh = shape[row + i]
                if (sh <= 0f) { wa[k] = 0f; continue }
                val bx = x0 + i
                val b: Float; val bl: Float
                if (gB != null && gL != null) {
                    val g0 = gj * gw + (i shr 2); val tx = (i and 3) * 0.25f
                    b = lerp2(gB, g0, gw, tx, ty); bl = lerp2(gL, g0, gw, tx, ty)
                } else {
                    b = noise(bx / bleedCell, by / bleedCell, bleedSeed); bl = noise(bx / 23f, by / 23f, bleedSeed + 7)
                }
                val t = 0.5f + 0.36f * bleed * (b - 0.5f) * 2f
                var a = smooth(t - hw, t + hw, sh)
                val g = paper(bx, by)
                paperA[k] = g
                bloomA[k] = bl
                if (dry > 0f) {
                    val thin = 1f - sh
                    if (1f - g < dry * 0.9f * thin * sqrt(thin) - 0.08f) a = 0f
                }
                wa[k] = a
            }
        }
        // wet edges: the area minus its blur (two box passes)
        val rb = rimBlur
        val blur = WaterScratch.blur
        boxBlur(wa, WaterScratch.tmp, w, h, rb); boxBlur(WaterScratch.tmp, blur, w, h, rb)
        val out = WaterScratch.out
        val toD = (STEPS - 1) / D_MAX
        val ww = wx1 - wx0 + 1; val wh = wy1 - wy0 + 1
        for (j in 0 until wh) {
            val row = (wy0 + j) * W + wx0
            val krow = (wy0 - y0 + j) * w + (wx0 - x0)
            for (i in 0 until ww) {
                val k = krow + i
                val idx = row + i
                val o = j * ww + i
                if (!had[idx]) { out[o] = own?.get(idx) ?: 0; continue }
                val a = wa[k]
                if (a <= 0f) { out[o] = orig[idx]; continue }
                val rim = max(0f, (a - blur[k]) * 2f)
                val d = load[idx] * ((1f - 0.38f * edgeAmt) + 2.4f * edgeAmt * rim) *
                    (1f + 1.5f * grain * (0.5f - paperA[k])) * (1f + 0.22f * wet * (bloomA[k] - 0.5f) * 2f) * a
                val step = (d.coerceIn(0f, D_MAX) * toD + 0.5f).toInt()
                out[o] = if (white != null) white[step] else glaze(orig[idx], view!![idx], step)
            }
        }
        if (own != null) {
            for (j in 0 until wh) System.arraycopy(out, j * ww, own, (wy0 + j) * W + wx0, ww)
            dirty?.addBox(wx0, wy0, wx1, wy1)
        } else {
            layer.bitmap.setPixels(out, 0, ww, wx0, wy0, ww, wh)
            doc.touched()
        }
    }

    /** [g] (a grid [gw] wide) between its points at [g0] and the next across / down, by ([tx], [ty]). */
    private fun lerp2(g: FloatArray, g0: Int, gw: Int, tx: Float, ty: Float): Float {
        val a = g[g0]; val b = g[g0 + 1]; val c = g[g0 + gw]; val d = g[g0 + gw + 1]
        val top = a + (b - a) * tx; val bot = c + (d - c) * tx
        return top + (bot - top) * ty
    }

    // per density step: the glaze's alpha and body, and - made when a step is first met - what
    // each of a channel's 256 values of the view becomes under it (the three channels in a row).
    // Worked out at every pixel it was three look-ups to linear light, three square roots back
    // and the divisions: most of the 140 ns a pixel a big wash cost on a phone.
    private val glazeA = FloatArray(STEPS) { 1f - min(tr[it], min(tg[it], tb[it])) }
    private val glazeBody = FloatArray(STEPS) { bodyAt(it, glazeA[it]) }
    private val glazeTop = arrayOfNulls<FloatArray>(STEPS)

    private fun topOf(step: Int): FloatArray {
        // (a table for every fourth step: a wash's soft edge meets nearly all 1024 densities in
        // its first dab - a table each was 25 ms before the first paint showed; a 256th of the
        // range apart the colour under the glaze is the same to the eye)
        val k = step and 3.inv()
        glazeTop[k]?.let { return it }
        val a = glazeA[k]
        // over a view V the layer must add C at alpha a with a C + (1 - a) V = V T, so
        // C = V (T - (1 - a)) / a per channel (light, linear) - in 0..1 as a >= 1 - T
        val ia = if (a > 0f) 1f / a else 0f; val na = 1f - a
        val t = FloatArray(768)
        for (v in 0..255) {
            t[v] = srgb((LIN8[v] * (tr[k] - na) * ia).coerceIn(0f, 1f))
            t[256 + v] = srgb((LIN8[v] * (tg[k] - na) * ia).coerceIn(0f, 1f))
            t[512 + v] = srgb((LIN8[v] * (tb[k] - na) * ia).coerceIn(0f, 1f))
        }
        glazeTop[k] = t
        return t
    }

    /**
     * The glaze at density step [k] (transmittance colour^d, Beer-Lambert) over [view] - what
     * shows there now, picture and paint - as the colour and alpha that, laid over the layer's
     * paint [under], give view × transmittance: a true glaze over anything (yellow over blue goes
     * green). (The desktop's glaze is exact only over white: a = 1 - min T, C·a = a - (1 - T).)
     */
    private fun glaze(under: Int, view: Int, k: Int): Int {
        val a = glazeA[k]
        val bd = glazeBody[k]                   // the body: the pigment itself, under the glaze
        val ta = a + bd
        if (ta <= 0.002f) return under
        val top = topOf(k)
        val ua = (under ushr 24) * (1f / 255f)
        val nt = 1f - ta
        val oa = ta + ua * nt
        val io = 255f / oa
        val un = ua * nt * (1f / 255f)
        var cr = ((top[(view shr 16) and 255] * a + pr * bd + ((under shr 16) and 255) * un) * io + 0.5f).toInt()
        var cg = ((top[256 + ((view shr 8) and 255)] * a + pg * bd + ((under shr 8) and 255) * un) * io + 0.5f).toInt()
        var cb = ((top[512 + (view and 255)] * a + pb * bd + (under and 255) * un) * io + 0.5f).toInt()
        if (cr > 255) cr = 255; if (cg > 255) cg = 255; if (cb > 255) cb = 255
        var ca = (oa * 255f + 0.5f).toInt(); if (ca > 255) ca = 255
        return (ca shl 24) or (cr shl 16) or (cg shl 8) or cb
    }

    private fun paper(x: Int, y: Int): Float = paperTile[((y and PaperTile.MASK) shl PaperTile.SHIFT) or (x and PaperTile.MASK)]

    override fun end() {
        card?.let { it.end(); doc.touched(); return }
        flush()
        if (f > 1) {
            if (cb2 >= cb0) for (y in cb1..cb3) {
                java.util.Arrays.fill(shape, y * Wc + cb0, y * Wc + cb2 + 1, 0f)
                java.util.Arrays.fill(load, y * Wc + cb0, y * Wc + cb2 + 1, 0f)
                java.util.Arrays.fill(laidAt, y * Wc + cb0, y * Wc + cb2 + 1, 0f)
            }
            if (hx1 >= hx0) for (y in hy0..hy1) java.util.Arrays.fill(had, y * W + hx0, y * W + hx1 + 1, false)
            return
        }
        if (bx1 >= bx0) {
            // (the margin too: compose wrote there from what `had` says)
            for (y in by0..by1) {
                val o = y * W
                java.util.Arrays.fill(shape, o + bx0, o + bx1 + 1, 0f)
                java.util.Arrays.fill(load, o + bx0, o + bx1 + 1, 0f)
                java.util.Arrays.fill(had, o + bx0, o + bx1 + 1, false)
            }
        }
    }

    private companion object {
        const val STEPS = 1024          // pigment densities looked up
        const val D_MAX = 4f            // ... up to this much (pooled rim, granulated, pressed)

        fun toLin(c: Float) = if (c <= 0.04045f) c / 12.92f else ((c + 0.055f) / 1.055f).pow(2.4f)
        val LIN8 = FloatArray(256) { toLin(it / 255f) }
        // linear light -> sRGB 0..1, looked up (4096 steps; finer near black, where it is steep)
        val SRGB = FloatArray(4097) { i ->
            val c = (i / 4096f).let { it * it }
            if (c <= 0.0031308f) 12.92f * c else 1.055f * c.pow(1f / 2.4f) - 0.055f
        }
        fun srgb(c: Float): Float = SRGB[(sqrt(c.coerceIn(0f, 1f)) * 4096f + 0.5f).toInt()]

        fun smooth(e0: Float, e1: Float, v: Float): Float {
            val t = ((v - e0) / (e1 - e0)).coerceIn(0f, 1f)
            return t * t * (3f - 2f * t)
        }

        /** Value noise 0..1, smooth, the same at the same place (seeded). */
        fun noise(x: Float, y: Float, seed: Int): Float {
            val xi = floor(x).toInt(); val yi = floor(y).toInt()
            val fx = x - xi; val fy = y - yi
            val ux = fx * fx * (3f - 2f * fx); val uy = fy * fy * (3f - 2f * fy)
            val a = h(xi, yi, seed); val b = h(xi + 1, yi, seed); val c = h(xi, yi + 1, seed); val d = h(xi + 1, yi + 1, seed)
            return a + (b - a) * ux + (c - a) * uy + (a - b - c + d) * ux * uy
        }

        fun h(x: Int, y: Int, seed: Int): Float {
            var n = x * 374761393 + y * 668265263 + seed * 1274126177
            n = (n xor (n ushr 13)) * 1274126177
            return ((n xor (n ushr 16)) and 0xFFFFFF) / 16777215f
        }

        /** A box blur of [src] into [out] (w × h, radius r, edges repeated): running sums. */
        fun boxBlur(src: FloatArray, out: FloatArray, w: Int, h: Int, r: Int) {
            val n = 2 * r + 1
            val row = FloatArray(max(w, h))
            for (j in 0 until h) {
                val o = j * w
                var acc = 0f
                for (i in -r..r) acc += src[o + i.coerceIn(0, w - 1)]
                for (i in 0 until w) {
                    row[i] = acc / n
                    acc += src[o + (i + r + 1).coerceAtMost(w - 1)] - src[o + (i - r).coerceAtLeast(0)]
                }
                System.arraycopy(row, 0, out, o, w)
            }
            for (i in 0 until w) {
                var acc = 0f
                for (j in -r..r) acc += out[j.coerceIn(0, h - 1) * w + i]
                for (j in 0 until h) {
                    row[j] = acc / n
                    acc += out[(j + r + 1).coerceAtMost(h - 1) * w + i] - out[(j - r).coerceAtLeast(0) * w + i]
                }
                for (j in 0 until h) out[j * w + i] = row[j]
            }
        }
    }
}
