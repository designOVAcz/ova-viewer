package com.ovaviewer.app.paint

import android.content.Context
import android.content.SharedPreferences
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.BitmapShader
import android.graphics.Canvas
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Shader
import android.os.SystemClock
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlin.math.floor
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * 🧴 Real paint, as the desktop's (main_window "Real paint", drawing/weave.py):
 *
 *  - 💧 drying: paint stays wet for a while - Smudge, Mix and wet hairs move only wet paint;
 *    🌬 dries it all at once; 👁 shows what is still wet (see [WetClock]);
 *  - 🎨 paint load: the brush is dipped at each touch and runs out of paint along the stroke
 *    (see [Reservoir]);
 *  - 🧵 the canvas: a photo-scanned fabric (ambientCG, CC0 - assets/canvas_textures) over the
 *    painting as light and shade, and its tooth: thin paint catches only on the threads.
 *
 * The settings live here (state, so the screen redraws) and are kept between runs.
 */
object RealPaint {
    // -- settings
    var dryS by mutableIntStateOf(0)
        private set
    var load by mutableIntStateOf(0)
        private set
    var weave by mutableStateOf("")
        private set
    var strength by mutableIntStateOf(55)
        private set
    var tooth by mutableStateOf(true)
    /** 🎨 The canvas sheet's colour: the grey a sketch, Studio's canvas and the swatches start on. */
    var canvasColour by mutableIntStateOf(DEFAULT_CANVAS)
        private set
    var wetView by mutableStateOf(false)
        private set
    /** 🧵 How big the canvas's threads are, % of the kind's own (25..400). */
    var scale by mutableIntStateOf(100)
        private set
    /** 💦 Water on the canvas: all paint wet, and painting strokes bleed into it (Water: how far). */
    var wetCanvas by mutableStateOf(false)
        private set
    var water by mutableIntStateOf(50)
        private set
    /** 🎮 The painting shown from the graphics card (paint/gl/GlCanvas) where it can be. */
    var gpuCanvas by mutableStateOf(true)
        private set
    fun changeGpuCanvas(on: Boolean) { gpuCanvas = on; prefs?.edit()?.putBoolean("gpuCanvas", on)?.apply() }
    /** 🧵 The tooth for the card's compositor: the canvas's heights (1024 x 1024, 0..255), or null with no tooth. */
    fun toothHeights(): IntArray? = if (toothOn) height(weave) else null
    /** ... one tile of them in picture px on a [docW] x [docH] painting, and how strongly (applyTooth's g). */
    fun toothSide(docW: Int, docH: Int): Float = tilePx(weave, max(docW, docH))
    val toothGain: Float get() = strength / 100f * 1.65f
    /** A canvas set for a check (the debug build): in memory only, nothing kept. */
    internal fun setCanvasForBench(context: Context, k: String, toothOn: Boolean, str: Int) {
        if (assets == null) assets = context.applicationContext.assets
        weave = k; tooth = toothOn; strength = str; canvasGen++
    }
    /** 🎮 ... and the brushes that can lay their strokes there (paint/Card). */
    var gpuBrushes by mutableStateOf(true)
        private set
    fun changeGpuBrushes(on: Boolean) { gpuBrushes = on; prefs?.edit()?.putBoolean("gpuBrushes", on)?.apply() }
    /** Bumped when the canvas, its strength or the tooth change: the layers are shown again. */
    var canvasGen by mutableIntStateOf(0)
        private set

    val DRY = listOf(0 to "Off", 20 to "20 s", 60 to "1 min", 180 to "3 min", 600 to "10 min")
    val LOAD = listOf(0 to "Endless", 60 to "Lots", 24 to "Some", 8 to "Little")

    /** A canvas: threads across the sheet's long side, threads in one texture tile, its name. */
    class Kind(val key: String, val across: Int, val perTile: Int, val label: String)
    /** A light blue-grey (#96A0AF), as the desktop's: dark and light strokes both read against it. */
    const val DEFAULT_CANVAS = 0xFF96A0AF.toInt()
    val KINDS = listOf(
        Kind("linen", 600, 500, "Linen"), Kind("raw_linen", 320, 220, "Raw linen"),
        Kind("canvas", 360, 340, "Canvas"), Kind("rough", 220, 200, "Rough"),
        // 📄 papers (made, not photographed - the desktop's make_papers.py; the same files)
        Kind("hot_pressed", 1000, 500, "Hot pressed"), Kind("cold_pressed", 900, 450, "Cold pressed"),
        Kind("rough_paper", 900, 225, "Rough paper"), Kind("handmade", 900, 450, "Handmade"),
    )

    private var prefs: SharedPreferences? = null
    private var assets: android.content.res.AssetManager? = null

    fun init(context: Context) {
        if (prefs != null) return
        assets = context.applicationContext.assets
        val p = context.getSharedPreferences("ova_real_paint", Context.MODE_PRIVATE)
        prefs = p
        dryS = p.getInt("dry", 0); load = p.getInt("load", 0)
        weave = p.getString("weave", "")?.takeIf { k -> KINDS.any { it.key == k } } ?: ""
        strength = p.getInt("strength", 55); tooth = p.getBoolean("tooth", true)
        canvasColour = p.getInt("canvasColour", DEFAULT_CANVAS)
        scale = p.getInt("scale", 100); wetCanvas = p.getBoolean("wetCanvas", false); water = p.getInt("water", 50)
        gpuCanvas = p.getBoolean("gpuCanvas", true); gpuBrushes = p.getBoolean("gpuBrushes", true)
    }

    /** Drying and paint load set for a measurement (the debug build's benchmarks): in memory only, nothing kept. */
    internal fun setForBench(dry: Int, loaded: Int) { dryS = dry; load = loaded }
    fun changeDry(s: Int) { dryS = s; prefs?.edit()?.putInt("dry", s)?.apply(); if (s == 0) wetView = false }
    fun changeLoad(v: Int) { load = v; prefs?.edit()?.putInt("load", v)?.apply() }
    fun changeWeave(k: String) { weave = k; prefs?.edit()?.putString("weave", k)?.apply(); canvasGen++ }
    fun changeStrength(v: Int) { strength = v.coerceIn(5, 100); prefs?.edit()?.putInt("strength", strength)?.apply(); canvasGen++ }
    fun changeTooth(on: Boolean) { tooth = on; prefs?.edit()?.putBoolean("tooth", on)?.apply(); canvasGen++ }
    fun changeWetView(on: Boolean) { wetView = on }
    fun changeScale(v: Int) { scale = v.coerceIn(25, 400); prefs?.edit()?.putInt("scale", scale)?.apply(); canvasGen++ }
    fun changeWetCanvas(on: Boolean) { wetCanvas = on; prefs?.edit()?.putBoolean("wetCanvas", on)?.apply() }
    fun changeWater(v: Int) { water = v.coerceIn(0, 100); prefs?.edit()?.putInt("water", water)?.apply() }

    /**
     * 🎨 The canvas sheet's colour: kept for every sketch and Studio canvas from now, and [doc]'s
     * own canvas (a sketch, a Studio study: the picture under the paint is the sheet) repainted
     * in it at once. A picture is not a sheet: only the setting changes then.
     */
    fun changeCanvasColour(argb: Int, doc: PaintDoc?): Boolean {
        canvasColour = argb or (0xFF shl 24)
        prefs?.edit()?.putInt("canvasColour", canvasColour)?.apply()
        if (doc == null || !(doc.isSketch || doc.isStudio)) return false
        doc.source.eraseColor(canvasColour)
        doc.touched()
        return true
    }

    /** ✨ Everything on at once (as the desktop's "Make it real"). */
    fun makeReal() {
        changeDry(60); changeLoad(24)
        if (weave.isEmpty()) changeWeave("canvas")
        changeTooth(true)
    }

    /** Back to plain digital paint. */
    fun allOff() { wetView = false; changeDry(0); changeLoad(0); changeWeave(""); changeWetCanvas(false) }

    val toothOn: Boolean get() = weave.isNotEmpty() && tooth

    // -- 🧵 the canvas textures
    private fun kind(k: String) = KINDS.firstOrNull { it.key == k }

    /** One texture tile's side, picture px, on a sheet [longSide] px long. */
    fun tilePx(k: String, longSide: Int): Float =
        kind(k)?.let { longSide.toFloat() * it.perTile / it.across * scale / 100f } ?: 1f
    /** A thread's width, picture px. */
    fun threadPx(k: String, longSide: Int): Float = kind(k)?.let { longSide.toFloat() / it.across * scale / 100f } ?: 1f

    private val reliefs = HashMap<String, IntArray>()      // 1024², grey 0..255
    private val heights = HashMap<String, IntArray>()      // 1024², 0..255 (as the desktop's: at 512 a tile's 340 threads had 1.5 px
                                                           // each, and thin paint came off in coarse blocks, not along the threads)
    private const val RELIEF = 1024
    private const val HEIGHT = 1024
    const val HEIGHT_SIZE = HEIGHT

    private fun grey(name: String, n: Int): IntArray? = runCatching {
        assets?.open("canvas_textures/$name.jpg")?.use { BitmapFactory.decodeStream(it) }?.let { b ->
            val s = if (b.width == n && b.height == n) b else Bitmap.createScaledBitmap(b, n, n, true)
            val px = IntArray(n * n); s.getPixels(px, 0, n, 0, 0, n, n)
            for (i in px.indices) px[i] = (px[i] shr 8) and 255
            px
        }
    }.getOrNull()

    private fun relief(k: String) = reliefs[k] ?: grey("${k}_relief", RELIEF)?.also { reliefs[k] = it }
    private fun height(k: String) = heights[k] ?: grey("${k}_height", HEIGHT)?.also { heights[k] = it }

    private val overlays = LinkedHashMap<String, Bitmap>()

    /** Which halved copy of the relief is laid over a tile shown [devicePx] px (0: the whole one, 1: half ...). */
    fun reliefLevel(devicePx: Float): Int {
        var size = RELIEF; var level = 0
        while (size / 2 >= max(64f, devicePx)) { size /= 2; level++ }
        return level
    }

    private val halved = HashMap<String, IntArray>()

    /** The relief of [k] halved [level] times, by averaging 2 × 2 (an area average, as the desktop's INTER_AREA). */
    private fun reliefAt(k: String, level: Int): IntArray? {
        if (level <= 0) return relief(k)
        halved["$k/$level"]?.let { return it }
        val src = reliefAt(k, level - 1) ?: return null
        val n = RELIEF shr (level - 1); val m = n / 2
        val dst = IntArray(m * m)
        for (y in 0 until m) for (x in 0 until m) {
            val i = 2 * y * n + 2 * x
            dst[y * m + x] = (src[i] + src[i + 1] + src[i + n] + src[i + n + 1]) shr 2
        }
        if (halved.size > 12) halved.clear()
        halved["$k/$level"] = dst
        return dst
    }

    /** The relief as white / black with alpha for a tile shown [devicePx] px, at [str] (0..100):
     *  a copy about that size (halved down from 1024 - no shimmer zoomed out). Kept (a few). */
    fun overlay(k: String, devicePx: Float, str: Int): Bitmap? {
        val level = reliefLevel(devicePx)
        val size = RELIEF shr level
        val key = "$k/$size/$str"
        overlays[key]?.let { return it }
        val src = reliefAt(k, level) ?: return null
        val n = size
        val px = IntArray(n * n)
        val gain = str / 100f * 1.0f
        for (i in px.indices) {
            val s = (src[i] - 128) / 128f
            val a = (kotlin.math.abs(s) * gain * 255f).roundToInt().coerceIn(0, 255)
            px[i] = (a shl 24) or (if (s > 0) 0xFFFFFF else 0)
        }
        val bmp = Bitmap.createBitmap(px, n, n, Bitmap.Config.ARGB_8888)
        overlays[key] = bmp
        while (overlays.size > 6) overlays.remove(overlays.keys.first())
        return bmp
    }

    private val canvasPaint = Paint(Paint.FILTER_BITMAP_FLAG)

    /**
     * 🧵 The canvas over [rect] (where the painting is, in [canvas]'s px), a painting of
     * [docW] × [docH] picture px. Fades out where the threads get finer than ~1.2 px.
     */
    fun drawCanvas(canvas: Canvas, rect: RectF, docW: Int, docH: Int, shown: Boolean = false) {
        val k = weave
        if (k.isEmpty() || rect.width() <= 0f) return
        val long = max(docW, docH)
        val scale = rect.width() / docW
        val amount = amountAt(docW, docH, scale)
        // (⛰ the screen's: what an impasto layer's Cover gives back - see Impasto.light)
        if (shown) shownAmount = (amount * 16f).roundToInt() / 16f
        val tile = tilePx(k, long) * scale
        if (shown) shownLevel = reliefLevel(tile)
        if (amount <= 0f) return
        val bmp = overlay(k, tile, (strength * amount).roundToInt()) ?: return
        val shader = BitmapShader(bmp, Shader.TileMode.REPEAT, Shader.TileMode.REPEAT)
        val m = Matrix()
        m.setScale(tile / bmp.width, tile / bmp.width)
        m.postTranslate(rect.left, rect.top)
        shader.setLocalMatrix(m)
        canvasPaint.shader = shader
        canvas.drawRect(rect, canvasPaint)
        canvasPaint.shader = null
    }

    /**
     * 🧵 Tooth: thin paint off the gaps between the threads - [px] (non-premultiplied ARGB, as
     * getPixels gives it), [w] × [h], its first pixel at ([ox], [oy]) of a [docW] × [docH]
     * painting, changed in place. As the desktop's weave.apply_tooth:
     * alpha' = clip((1 + g) alpha - g (1 - h)), h the canvas's height there, g by Strength.
     */
    fun applyTooth(px: IntArray, w: Int, h: Int, ox: Int, oy: Int, docW: Int, docH: Int) {
        if (!toothOn) return
        val hm = height(weave) ?: return
        val side = tilePx(weave, max(docW, docH))
        val f = HEIGHT / side
        val g = strength / 100f * 1.65f
        for (j in 0 until h) {
            val v = (oy + j) * f
            val v0f = floor(v); val fy = v - v0f
            val v0 = Math.floorMod(v0f.toInt(), HEIGHT); val v1 = (v0 + 1) % HEIGHT
            val row = j * w
            for (i in 0 until w) {
                val c = px[row + i]
                val a = c ushr 24
                if (a == 0 || a == 255) continue
                val u = (ox + i) * f
                val u0f = floor(u); val fx = u - u0f
                val u0 = Math.floorMod(u0f.toInt(), HEIGHT); val u1 = (u0 + 1) % HEIGHT
                val top = hm[v0 * HEIGHT + u0] + (hm[v0 * HEIGHT + u1] - hm[v0 * HEIGHT + u0]) * fx
                val bot = hm[v1 * HEIGHT + u0] + (hm[v1 * HEIGHT + u1] - hm[v1 * HEIGHT + u0]) * fx
                val hh = (top + (bot - top) * fy) / 255f
                val a2 = ((1f + g) * a / 255f - g * (1f - hh)).coerceIn(0f, 1f)
                px[row + i] = ((a2 * 255f + 0.5f).toInt() shl 24) or (c and 0xFFFFFF)
            }
        }
    }

    /** The canvas's height (0..255) for each pixel of [out] ([w] × [h] at ([ox], [oy])), written into it. */
    /** How much of the weave shows over a painting of [docW] × [docH] at [scale] screen px a picture px. */
    fun amountAt(docW: Int, docH: Int, scale: Float): Float {
        val k = weave
        if (k.isEmpty()) return 0f
        return ((threadPx(k, max(docW, docH)) * scale - 1.2f) / 1.0f).coerceIn(0f, 1f)
    }

    /** ⛰ How much of the weave the screen shows now (in 1/16): what Cover gives back on screen. */
    @Volatile var shownAmount = 1f
    /** ... and which halved copy of it ([reliefLevel]): Cover gives back that one, read as the screen reads it. */
    @Volatile var shownLevel = 0

    /** The weave's relief (grey 0..255, 128 flat), [RELIEF_SIZE]² - the picture drawCanvas lays over the painting. */
    fun reliefPx(): IntArray? = if (weave.isEmpty()) null else relief(weave)
    const val RELIEF_SIZE = RELIEF

    /** The weave's relief under each pixel of [w] × [h] at ([ox], [oy]) of a [docW] × [docH] painting (as [heightsInto]). */
    fun reliefInto(out: IntArray, w: Int, h: Int, ox: Int, oy: Int, docW: Int, docH: Int, level: Int = shownLevel) {
        // As the screen lays it (drawCanvas): the copy halved [level] times, between its px
        // (bilinear, a px's middle at its middle), in 1/16 of a grey level. Whole px of the
        // 1024 px one - as it was - did not cancel what the screen laid: a grid on thick paint.
        val r = reliefAt(weave, level) ?: return
        val n = RELIEF shr level
        val side = tilePx(weave, max(docW, docH))
        val f = n / side
        for (j in 0 until h) {
            val v = (oy + j + 0.5f) * f - 0.5f
            val v0f = floor(v); val fy = v - v0f
            val v0 = Math.floorMod(v0f.toInt(), n); val v1 = (v0 + 1) % n
            for (i in 0 until w) {
                val u = (ox + i + 0.5f) * f - 0.5f
                val u0f = floor(u); val fx = u - u0f
                val u0 = Math.floorMod(u0f.toInt(), n); val u1 = (u0 + 1) % n
                val top = r[v0 * n + u0] + (r[v0 * n + u1] - r[v0 * n + u0]) * fx
                val bot = r[v1 * n + u0] + (r[v1 * n + u1] - r[v1 * n + u0]) * fx
                out[j * w + i] = ((top + (bot - top) * fy) * 16f + 0.5f).toInt()
            }
        }
    }

    fun heightsInto(out: IntArray, w: Int, h: Int, ox: Int, oy: Int, docW: Int, docH: Int) {
        val hm = height(weave) ?: return
        val side = tilePx(weave, max(docW, docH))
        val f = HEIGHT / side
        for (j in 0 until h) {
            val v = Math.floorMod(((oy + j) * f).toInt(), HEIGHT)
            for (i in 0 until w) out[j * w + i] = hm[v * HEIGHT + Math.floorMod(((ox + i) * f).toInt(), HEIGHT)]
        }
    }

    /** [b] with the tooth, a new bitmap (saving) - or [b] itself with none. */
    fun toothed(b: Bitmap): Bitmap {
        if (!toothOn) return b
        val w = b.width; val h = b.height
        val px = IntArray(w * h).also { b.getPixels(it, 0, w, 0, 0, w, h) }
        applyTooth(px, w, h, 0, 0, w, h)
        return Bitmap.createBitmap(px, w, h, Bitmap.Config.ARGB_8888)
    }

    /** A little picture of a canvas (for its button): ~2.5 px a thread on the grey canvas. */
    fun swatch(k: String, w: Int, h: Int): Bitmap {
        val out = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        out.eraseColor(canvasColour)
        val kk = kind(k) ?: return out
        val tile = kk.perTile * 2.5f
        val bmp = overlay(k, tile, 85) ?: return out
        val shader = BitmapShader(bmp, Shader.TileMode.REPEAT, Shader.TileMode.REPEAT)
        shader.setLocalMatrix(Matrix().apply { setScale(tile / bmp.width, tile / bmp.width) })
        Canvas(out).drawRect(0f, 0f, w.toFloat(), h.toFloat(), Paint(Paint.FILTER_BITMAP_FLAG).apply { this.shader = shader })
        return out
    }
}

/**
 * 💧 When the paint went down where (a coarse grid, 4 picture px a cell), for drying: a cell
 * laid within the drying time is wet - fully for its first half, drying to nothing by its end.
 * Cells with no paint laid since drying was on (the picture, older paint) count as wet until
 * 🌬 Dry all. As the desktop's _wet_record / _wet_weights.
 */
class WetClock(private val w: Int, private val h: Int) {
    private val cell = 4
    val gw = (w + cell - 1) / cell
    val gh = (h + cell - 1) / cell
    private val clock = FloatArray(gw * gh)
    private val t0 = SystemClock.elapsedRealtime()
    private var floor = -1f
    var any = false
        private set

    private fun now() = (SystemClock.elapsedRealtime() - t0) / 1000f + 1f

    /** Paint laid round ([x], [y]), [r] picture px. */
    fun record(x: Float, y: Float, r: Float) {
        if (RealPaint.dryS <= 0) return
        val t = now()
        val cx0 = ((x - r) / cell).toInt().coerceIn(0, gw - 1); val cx1 = ((x + r) / cell).toInt().coerceIn(0, gw - 1)
        val cy0 = ((y - r) / cell).toInt().coerceIn(0, gh - 1); val cy1 = ((y + r) / cell).toInt().coerceIn(0, gh - 1)
        // the disc row by row: each row's span worked out once and filled. (Every cell asked
        // on its own - its distance, a square root - was 21 000 of them for a 525 px brush, at
        // every point of the finger's way: 13.5 ms of each touch event on a phone, the whole
        // of what a big bristle stroke cost. The same cells.)
        val reach = r / cell + 0.5f
        val xc = x / cell; val yc = y / cell
        for (cy in cy0..cy1) {
            val dy = cy + 0.5f - yc
            val d2 = reach * reach - dy * dy
            if (d2 < 0f) continue
            val half = kotlin.math.sqrt(d2)
            val a = kotlin.math.ceil(xc - half - 0.5f).toInt().coerceAtLeast(cx0)
            val b = kotlin.math.floor(xc + half - 0.5f).toInt().coerceAtMost(cx1)
            if (b >= a) java.util.Arrays.fill(clock, cy * gw + a, cy * gw + b + 1, t)
        }
        any = true
    }

    fun dryAll() { floor = now() }

    /** How wet the paint at picture px ([x], [y]) is, 0..1 (1: drying off, or 💦 a wet canvas). */
    fun wet(x: Int, y: Int): Float {
        val T = RealPaint.dryS
        if (T <= 0 || RealPaint.wetCanvas) return 1f
        val t = clock[(y / cell).coerceIn(0, gh - 1) * gw + (x / cell).coerceIn(0, gw - 1)]
        if (t <= 0f) return if (floor > 0f) 0f else 1f
        if (floor > 0f && t <= floor) return 0f
        val age = now() - t
        return ((T - age) / (0.5f * T)).coerceIn(0f, 1f)
    }

    /** 👁 The wet paint as a blue sheen (gw × gh, scaled up when drawn); null: nothing wet. */
    fun sheen(): Bitmap? {
        if (RealPaint.dryS <= 0) return null
        val px = IntArray(gw * gh)
        var shown = false
        for (cy in 0 until gh) for (cx in 0 until gw) {
            val i = cy * gw + cx
            val old = clock[i] <= 0f
            val wt = wet(cx * cell, cy * cell)
            if (wt <= 0f) continue
            // fresh paint a clear sheen; older paint (no clock) that counts as wet only faintly
            val a = (wt * (if (old) 0.10f else 0.38f) * 255f).roundToInt()
            if (a > 0) { px[i] = (a shl 24) or 0x46AAFF; shown = true }
        }
        return if (shown) Bitmap.createBitmap(px, gw, gh, Bitmap.Config.ARGB_8888) else null
    }
}

/**
 * 💦 A wet canvas: paint bleeds into it. Over [x0, y0, x1, y1] of [layer] (where a stroke just
 * went, picture px) the paint spreads out as a soft halo of its own colour - further where the
 * 🧵 canvas is low (its gaps), unevenly (blooms) - by how much [RealPaint.water]; [size]: the
 * brush's. As the desktop's _wet_halo: the spread coverage lifted (a thin stroke's blur is
 * faint, the water carries its colour out all the same), laid only outside the paint.
 */
object Bleed {
    fun apply(layer: PaintLayer, x0: Float, y0: Float, x1: Float, y1: Float, size: Float,
              path: FloatArray, pathN: Int, reach: Float, water: Float = RealPaint.water / 100f) {
        if (water <= 0f) return
        val bmp = layer.bitmap
        val W = bmp.width; val H = bmp.height
        // how far it runs: a brush width and a half at full water (0.6 of it was "weak, not
        // like more water"); the blur is on a scaled-down copy, so a wide one costs the same
        val sigma = max(2f, size * (0.35f + 1.1f * water))
        val pad = (sigma * 3f).toInt() + 2
        val bx0 = (x0 - pad).toInt().coerceIn(0, W - 1); val by0 = (y0 - pad).toInt().coerceIn(0, H - 1)
        val bx1 = (x1 + pad).toInt().coerceIn(0, W - 1); val by1 = (y1 + pad).toInt().coerceIn(0, H - 1)
        val w = bx1 - bx0 + 1; val h = by1 - by0 + 1
        if (w < 2 || h < 2 || w.toLong() * h > 6_000_000L) return
        val px = IntArray(w * h); bmp.getPixels(px, 0, w, bx0, by0, w, h)
        val n = w * h
        // The blur on a smaller copy, [s] px a cell (an area average), as the desktop's GPU bleed
        // does: a soft halo needs no more - at full size, four channels three passes each over
        // the stroke's box and its pad were ~0.3-0.6 s at every pen-up on a phone.
        val s = max(1, (sigma / 3f).toInt())
        val cw = (w + s - 1) / s; val chh = (h + s - 1) / s
        val cn = cw * chh
        // only this stroke's paint bleeds: what lies within its reach of its way (paint already
        // round it, outside, was spread by the box and cut off square at its edge) - per cell
        val mine = BooleanArray(cn)
        val rr = reach / s
        val rri = kotlin.math.ceil(rr).toInt()
        var lastQx = Float.NaN; var lastQy = 0f
        for (q in 0 until pathN) {
            val qx = (path[2 * q] - bx0) / s; val qy = (path[2 * q + 1] - by0) / s
            // (points far closer than the reach mark nothing new)
            if (!lastQx.isNaN() && hypot(qx - lastQx, qy - lastQy) < rr * 0.2f && q != pathN - 1) continue
            lastQx = qx; lastQy = qy
            val cx = qx.toInt(); val cy = qy.toInt()
            for (dy in -rri..rri) {
                val yy = cy + dy
                if (yy < 0 || yy >= chh) continue
                val span = kotlin.math.sqrt(max(0f, rr * rr - dy * dy.toFloat())).toInt()
                val xa = max(0, cx - span); val xb = min(cw - 1, cx + span)
                for (xx in xa..xb) mine[yy * cw + xx] = true
            }
        }
        // premultiplied channels of this stroke's paint, averaged into the cells
        val a = FloatArray(cn); val r = FloatArray(cn); val g = FloatArray(cn); val b = FloatArray(cn)
        val inv = 1f / (s * s)
        for (j in 0 until h) {
            val crow = (j / s) * cw
            for (i in 0 until w) {
                val cell = crow + i / s
                if (!mine[cell]) continue
                val c = px[j * w + i]
                val al = (c ushr 24) / 255f
                if (al <= 0f) continue
                val k = al * inv
                a[cell] += k; r[cell] += ((c shr 16) and 255) * k; g[cell] += ((c shr 8) and 255) * k; b[cell] += (c and 255) * k
            }
        }
        val rad = max(1, (sigma * 0.95f / s).roundToInt())
        val tmp = FloatArray(cn)
        for (ch in arrayOf(a, r, g, b)) repeat(3) { boxBlur(ch, tmp, cw, chh, rad) }
        // blooms: a slow noise over the box
        val rng = kotlin.random.Random(System.nanoTime())
        val nw = max(2, w / 24 + 2); val nh = max(2, h / 24 + 2)
        val cells = FloatArray(nw * nh) { rng.nextFloat() }
        val hm = if (RealPaint.weave.isNotEmpty()) IntArray(n).also { RealPaint.heightsInto(it, w, h, bx0, by0, W, H) } else null
        val k0 = 0.45f + 0.75f * water
        val rimK = 0.25f + 0.5f * water          // 💦 the pigment pooled where the water stopped
        var touched = false
        val invS = 1f / s
        for (j in 0 until h) {
            // the cells' blur at this row, bilinear between cell centres
            val gy = ((j + 0.5f) * invS - 0.5f).coerceIn(0f, (chh - 1).toFloat())
            val y0c = min(chh - 2, gy.toInt()).coerceAtLeast(0); val y1c = min(chh - 1, y0c + 1)
            val ty = (gy - y0c).coerceIn(0f, 1f)
            for (i in 0 until w) {
                val idx = j * w + i
                val c = px[idx]
                val oa = (c ushr 24) / 255f
                if (oa >= 0.995f) continue
                val gx = ((i + 0.5f) * invS - 0.5f).coerceIn(0f, (cw - 1).toFloat())
                val x0c = min(cw - 2, gx.toInt()).coerceAtLeast(0); val x1c = min(cw - 1, x0c + 1)
                val tx = (gx - x0c).coerceIn(0f, 1f)
                val i00 = y0c * cw + x0c; val i10 = y0c * cw + x1c; val i01 = y1c * cw + x0c; val i11 = y1c * cw + x1c
                val w00 = (1 - tx) * (1 - ty); val w10 = tx * (1 - ty); val w01 = (1 - tx) * ty; val w11 = tx * ty
                val sa = a[i00] * w00 + a[i10] * w10 + a[i01] * w01 + a[i11] * w11
                if (sa <= 0.002f) continue
                // bloom: the noise, bilinear
                val fx = i / 24f; val fy = j / 24f
                val cx = fx.toInt().coerceAtMost(nw - 2); val cy = fy.toInt().coerceAtMost(nh - 2)
                val bx = fx - cx; val by = fy - cy
                val nz = cells[cy * nw + cx] * (1 - bx) * (1 - by) + cells[cy * nw + cx + 1] * bx * (1 - by) +
                    cells[(cy + 1) * nw + cx] * (1 - bx) * by + cells[(cy + 1) * nw + cx + 1] * bx * by
                // (faded out where the spread runs thin: no faint edge round the halo, as the desktop's)
                val fade = ((sa - 0.002f) / 0.038f).coerceIn(0f, 1f).let { it * it * (3f - 2f * it) }
                var k = LIFT[(sa.coerceIn(0f, 1f) * 1023f + 0.5f).toInt()] * fade * k0 * (1f - oa) * (0.4f + 1.2f * nz)
                // a darker, denser rim along the halo's outer edge (the "cauliflower" of a
                // wet-into-wet wash), where the spread thins out
                val rim = smooth(0.012f, 0.06f, sa) * (1f - smooth(0.06f, 0.18f, sa))
                k += rim * rimK * (1f - oa) * (0.6f + 0.8f * nz)
                if (hm != null) k *= 0.45f + 1.1f * (1f - hm[idx] / 255f)
                val ha = k.coerceIn(0f, 1f)
                if (ha <= 0.004f) continue
                // the halo's colour (straight), under the paint that is there
                val hr = (r[i00] * w00 + r[i10] * w10 + r[i01] * w01 + r[i11] * w11) / sa
                val hg = (g[i00] * w00 + g[i10] * w10 + g[i01] * w01 + g[i11] * w11) / sa
                val hb = (b[i00] * w00 + b[i10] * w10 + b[i01] * w01 + b[i11] * w11) / sa
                val outA = oa + ha * (1f - oa)
                fun ch(sh: Int, hc: Float): Int {
                    val pc = ((c shr sh) and 255).toFloat()
                    return ((pc * oa + hc * ha * (1f - oa)) / max(outA, 1e-4f)).roundToInt().coerceIn(0, 255)
                }
                px[idx] = ((outA * 255f).roundToInt().coerceIn(0, 255) shl 24) or (ch(16, hr) shl 16) or (ch(8, hg) shl 8) or ch(0, hb)
                touched = true
            }
        }
        if (!touched) return
        bmp.setPixels(px, 0, w, bx0, by0, w, h)
        layer.damage(bx0, by0, bx1 + 1, by1 + 1)
    }

    /**
     * Water laid over paint that is there (BrushMode.WATER): under the water's way ([path],
     * [reach] px round it) the paint runs - each pixel taken towards the paint spread round
     * it (premultiplied, so colour and coverage flow together and none is made), more with
     * [water] 0..1 and fading out at the water's edge. The spread on a smaller copy, as apply's.
     */
    fun soften(layer: PaintLayer, x0: Float, y0: Float, x1: Float, y1: Float, size: Float,
               path: FloatArray, pathN: Int, reach: Float, water: Float) {
        if (water <= 0f) return
        val bmp = layer.bitmap
        val W = bmp.width; val H = bmp.height
        val sigma = max(1.5f, size * (0.05f + 0.22f * water))
        val pad = (sigma * 3f).toInt() + 2
        val bx0 = (x0 - pad).toInt().coerceIn(0, W - 1); val by0 = (y0 - pad).toInt().coerceIn(0, H - 1)
        val bx1 = (x1 + pad).toInt().coerceIn(0, W - 1); val by1 = (y1 + pad).toInt().coerceIn(0, H - 1)
        val w = bx1 - bx0 + 1; val h = by1 - by0 + 1
        if (w < 2 || h < 2 || w.toLong() * h > 6_000_000L) return
        val px = IntArray(w * h); bmp.getPixels(px, 0, w, bx0, by0, w, h)
        val s = max(1, (sigma / 3f).toInt())
        val cw = (w + s - 1) / s; val chh = (h + s - 1) / s
        val cn = cw * chh
        if (cw < 2 || chh < 2) return
        // where the water went, per cell
        val m = FloatArray(cn)
        val rr = reach / s
        val rri = kotlin.math.ceil(rr).toInt()
        var lastQx = Float.NaN; var lastQy = 0f
        for (q in 0 until pathN) {
            val qx = (path[2 * q] - bx0) / s; val qy = (path[2 * q + 1] - by0) / s
            if (!lastQx.isNaN() && hypot(qx - lastQx, qy - lastQy) < rr * 0.2f && q != pathN - 1) continue
            lastQx = qx; lastQy = qy
            val cx = qx.toInt(); val cy = qy.toInt()
            for (dy in -rri..rri) {
                val yy = cy + dy
                if (yy < 0 || yy >= chh) continue
                val span = kotlin.math.sqrt(max(0f, rr * rr - dy * dy.toFloat())).toInt()
                val xa = max(0, cx - span); val xb = min(cw - 1, cx + span)
                for (xx in xa..xb) m[yy * cw + xx] = 1f
            }
        }
        // the paint, premultiplied, averaged into the cells and spread
        val a = FloatArray(cn); val r = FloatArray(cn); val g = FloatArray(cn); val b = FloatArray(cn)
        val inv = 1f / (s * s)
        for (j in 0 until h) {
            val crow = (j / s) * cw
            for (i in 0 until w) {
                val c = px[j * w + i]
                val al = (c ushr 24) / 255f
                if (al <= 0f) continue
                val cell = crow + i / s
                val k = al * inv
                a[cell] += k; r[cell] += ((c shr 16) and 255) * k; g[cell] += ((c shr 8) and 255) * k; b[cell] += (c and 255) * k
            }
        }
        val rad = max(1, (sigma * 0.95f / s).roundToInt())
        val tmp = FloatArray(cn)
        for (ch in arrayOf(a, r, g, b)) repeat(3) { boxBlur(ch, tmp, cw, chh, rad) }
        boxBlur(m, tmp, cw, chh, max(1, rad / 2))        // (the water's edge: soft)
        val amount = 0.3f + 0.65f * water.coerceIn(0f, 1f)
        var touched = false
        val invS = 1f / s
        for (j in 0 until h) {
            val gy = ((j + 0.5f) * invS - 0.5f).coerceIn(0f, (chh - 1).toFloat())
            val y0c = min(chh - 2, gy.toInt()).coerceAtLeast(0); val y1c = y0c + 1
            val ty = (gy - y0c).coerceIn(0f, 1f)
            for (i in 0 until w) {
                val gx = ((i + 0.5f) * invS - 0.5f).coerceIn(0f, (cw - 1).toFloat())
                val x0c = min(cw - 2, gx.toInt()).coerceAtLeast(0); val x1c = x0c + 1
                val tx = (gx - x0c).coerceIn(0f, 1f)
                val i00 = y0c * cw + x0c; val i10 = y0c * cw + x1c; val i01 = y1c * cw + x0c; val i11 = y1c * cw + x1c
                val w00 = (1 - tx) * (1 - ty); val w10 = tx * (1 - ty); val w01 = (1 - tx) * ty; val w11 = tx * ty
                val mm = m[i00] * w00 + m[i10] * w10 + m[i01] * w01 + m[i11] * w11
                if (mm <= 0.03f) continue
                val t = amount * smooth(0.05f, 0.6f, mm)
                val idx = j * w + i
                val c = px[idx]
                val oa = (c ushr 24) / 255f
                val sa = a[i00] * w00 + a[i10] * w10 + a[i01] * w01 + a[i11] * w11
                if (oa <= 0f && sa <= 0.002f) continue
                val na = oa + (sa - oa) * t
                fun ch(sh: Int, v: FloatArray): Int {
                    val own = ((c shr sh) and 255) * oa
                    val sv = v[i00] * w00 + v[i10] * w10 + v[i01] * w01 + v[i11] * w11
                    return ((own + (sv - own) * t) / max(na, 1e-4f)).roundToInt().coerceIn(0, 255)
                }
                val out = if (na <= 0.002f) 0 else
                    ((na * 255f).roundToInt().coerceIn(0, 255) shl 24) or (ch(16, r) shl 16) or (ch(8, g) shl 8) or ch(0, b)
                if (out != c) { px[idx] = out; touched = true }
            }
        }
        if (!touched) return
        bmp.setPixels(px, 0, w, bx0, by0, w, h)
        layer.damage(bx0, by0, bx1 + 1, by1 + 1)
    }

    /** The spread coverage lifted (^0.45: a thin stroke's faint blur still carries colour out), looked up. */
    private val LIFT = FloatArray(1024) { Math.pow(it / 1023.0, 0.45).toFloat() }

    private fun smooth(e0: Float, e1: Float, x: Float): Float {
        val t = ((x - e0) / (e1 - e0)).coerceIn(0f, 1f)
        return t * t * (3f - 2f * t)
    }

    /** A box blur of [v] (radius [r]) in place, rows then columns (running sums). */
    private fun boxBlur(v: FloatArray, t: FloatArray, w: Int, h: Int, r: Int) {
        val nrm = 1f / (2 * r + 1)
        for (y in 0 until h) {
            val row = y * w
            var s = 0f
            for (k in -r..r) s += v[row + k.coerceIn(0, w - 1)]
            for (x in 0 until w) {
                t[row + x] = s * nrm
                s += v[row + (x + r + 1).coerceIn(0, w - 1)] - v[row + (x - r).coerceIn(0, w - 1)]
            }
        }
        for (x in 0 until w) {
            var s = 0f
            for (k in -r..r) s += t[k.coerceIn(0, h - 1) * w + x]
            for (y in 0 until h) {
                v[y * w + x] = s * nrm
                s += t[(y + r + 1).coerceIn(0, h - 1) * w + x] - t[(y - r).coerceIn(0, h - 1) * w + x]
            }
        }
    }
}

/**
 * 🎨 Paint load: the brush dipped at each touch and running out along the stroke (the
 * desktop's StampTrail._loaded): the way gone, in brush widths, uses paint up - more for an
 * opaque touch; full while half is left, then thinner down to a dry scrape.
 */
class Reservoir(private val widths: Float) {
    private var left = 1f
    private var lx = Float.NaN
    private var ly = 0f

    /** The share of paint the brush still lays at ([x], [y]), [size] px across, at [opacity]. */
    fun factor(x: Float, y: Float, size: Float, opacity: Float): Float {
        if (widths <= 0f) return 1f
        if (!lx.isNaN() && size > 0f) {
            val way = hypot(x - lx, y - ly) / size
            left = max(0f, left - way * (0.35f + 0.65f * opacity.coerceIn(0f, 1f)) / widths)
        }
        lx = x; ly = y
        val t = min(1f, left / 0.5f)
        return DRY_SCRAPE + (1f - DRY_SCRAPE) * t * t * (3f - 2f * t)
    }

    companion object {
        const val DRY_SCRAPE = 0.05f
        /** For a stroke of [s]: painting brushes only (not Spray, Erase, the pixel tools). */
        fun of(s: BrushSettings): Reservoir? =
            if (RealPaint.load > 0 && (s.mode == BrushMode.PAINT || s.mode == BrushMode.KNIFE) && s.tip != BrushTip.SPRAY)
                Reservoir(RealPaint.load.toFloat()) else null
    }
}
