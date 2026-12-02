package com.ovaviewer.app.paint

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.PorterDuff
import android.graphics.PorterDuffColorFilter
import android.graphics.PorterDuffXfermode
import android.graphics.RadialGradient
import android.graphics.RectF
import android.graphics.Shader
import kotlin.math.PI
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlin.math.sqrt
import kotlin.random.Random

enum class BrushTip(val label: String) { BRISTLES("Bristles"), ROUND("Round"), TEXTURE("Texture"), SPRAY("Spray") }
enum class BrushMode(val label: String) {
    PAINT("Paint"), SMUDGE("Smudge"), BLEND("Blend"), SMEAR("Smear"), PUSH("Push"), ERASE("Erase");

    /** Moves the paint already there (no colour of its own). */
    val movesPaint get() = this == SMUDGE || this == BLEND || this == SMEAR || this == PUSH
}

/** How a painted stroke mixes with what is under it (the desktop's layers.BLEND_MODES). */
enum class PaintBlend(val label: String, val short: String) {
    NORMAL("Normal", "Norm"), MULTIPLY("Multiply", "Mult"), SCREEN("Screen", "Scrn"), OVERLAY("Overlay", "Ovly"),
    SOFT_LIGHT("Soft light", "Soft"), HARD_LIGHT("Hard light", "Hard"), DARKEN("Darken", "Dark"), LIGHTEN("Lighten", "Light"),
    DODGE("Dodge", "Dodge"), BURN("Burn", "Burn"), DIFFERENCE("Difference", "Diff"),
}

data class BrushSettings(
    val tip: BrushTip = BrushTip.BRISTLES,
    val mode: BrushMode = BrushMode.PAINT,
    val size: Float = 60f,        // diameter, in picture pixels
    val opacity: Float = 0.9f,
    val hairs: Int = 48,          // bristles: how many
    val hairWidth: Float = 0.02f, // bristles: each hair's thickness, share of the size
    val wet: Float = 0f,          // bristles: how much paint the hairs pick up from the canvas
    val strength: Float = 0.7f,   // smudge / blend: how strongly it moves or mixes the paint
    val blend: PaintBlend = PaintBlend.NORMAL,
    val texture: String? = null,  // texture tip: the PNG in the library (TipLibrary)
    val hueJitter: Float = 0f,    // colour jitter, 0..1 (as the desktop's %, in OKLCH - see ColourJitter)
    val satJitter: Float = 0f,
    val valJitter: Float = 0f,
    val jitterEach: JitterEach = JitterEach.STROKE,
    val sizeJitter: Float = 0f,   // round / texture / spray: dabs up to this share smaller
    val scatter: Float = 0f,      // ... dabs thrown off the stroke, up to this share of the size
    val sprayDensity: Int = 150,  // spray: specks per dab (at size 60; more for a bigger cloud)
    val spraySpeck: Float = 2.5f, // spray: a speck's size, picture px
    val spraySpread: Int = 1,     // spray: the cloud is the size times this (1..60, as the desktop's) - fills big areas
    val smearDrag: Float = 0.5f,  // smear: how far a grabbed load lasts and the colour is dragged
    val smearGrab: Float = 0.7f,  // smear: how firmly hairs grab paint that stands out
    val smearEdge: Float = 0.25f, // smear: how much it must stand out to be grabbed
    val ice: Float = 0.4f,        // push: neighbouring pixels lag unevenly (cracks like ice)
    val pigment: Boolean = true,  // smudge / mix: colours mix like paint (blue + yellow = green), not like light
    val smoothing: Float = 0f,    // 0..1: the finger's line steadied (1€ filter, as the desktop's Smoothing)
    val firmness: Int = 0,        // -50..50: the pressure curve (a stylus): below 0 soft, above 0 it takes a firmer press
    val spacing: Float = 0.12f,   // texture / round / spray: the gap between stamps, a share of their size
)

/** How far the brush reaches (picture px): its size, or for the Spray its cloud (size times Spread). */
fun BrushSettings.reach(): Float = if (tip == BrushTip.SPRAY) size * spraySpread.coerceIn(1, SPRAY_SPREAD_MAX) else size

const val SPRAY_SPREAD_MAX = 60

/** One stroke from finger down to up, on the active layer, in picture pixels. */
interface Stroke {
    fun moveTo(x: Float, y: Float, pressure: Float)
    fun end() {}
}

fun startStroke(doc: PaintDoc, layer: PaintLayer, s: BrushSettings, colour: Int, x: Float, y: Float, pressure: Float): Stroke {
    // the stroke laid on [target]: the layer itself, or (blended) a buffer composited onto it
    // the colours the stroke picks from (the colour, jittered - see JitterPalette)
    val pal = JitterPalette(colour, s)
    fun paintOn(target: PaintLayer): Stroke {
        val erase = s.mode == BrushMode.ERASE
        val tip = if (s.tip == BrushTip.TEXTURE) s.texture?.let { TipLibrary.load(java.io.File(it)) } else null
        return when {
            s.tip == BrushTip.BRISTLES -> BristleStroke(doc, target, s, pal, erase)
            s.tip == BrushTip.SPRAY -> SprayStroke(doc, target, s, pal, erase)
            tip != null -> TextureStroke(doc, target, s, pal, erase, tip)
            else -> RoundStroke(doc, target, s, pal, erase)
        }
    }
    val stroke: Stroke = when {
        s.mode == BrushMode.SMUDGE -> SmudgeStroke(doc, layer, s, blend = false)
        s.mode == BrushMode.BLEND -> SmudgeStroke(doc, layer, s, blend = true)
        s.mode == BrushMode.SMEAR -> SmearStroke(doc, layer, s)
        s.mode == BrushMode.PUSH -> PushStroke(doc, layer, s)
        s.mode == BrushMode.PAINT && s.blend != PaintBlend.NORMAL -> BlendStroke(doc, layer, s, ::paintOn)
        else -> paintOn(layer)
    }
    // Smoothing and Firmness, as the desktop's: the points and the pressure on their way in
    val steadied: Stroke = if (s.smoothing > 0f || s.firmness != 0) Steadied(stroke, s) else stroke
    steadied.moveTo(x, y, pressure)
    return steadied
}

/**
 * The finger's way steadied and its pressure curved before the brush gets them - the desktop's
 * StampTrail._smoothed (the 1€ filter, Casiez et al. 2012: its cutoff rises with the speed, so
 * slow shaky lines come out smooth and quick strokes hardly lag) and _pressure_curve (Firmness:
 * pressure^(2^(firmness / 50))). At the end the brush is taken on to where the finger lifted.
 */
private class Steadied(private val inner: Stroke, private val s: BrushSettings) : Stroke {
    private var fx = 0f; private var fy = 0f; private var dx = 0f; private var dy = 0f
    private var t = 0L
    private var started = false
    private var lastX = 0f; private var lastY = 0f; private var lastP = 1f

    private fun curve(p: Float): Float {
        val c = p.coerceIn(0f, 1f)
        return if (s.firmness == 0) c else c.toDouble().pow(2.0.pow(s.firmness / 50.0)).toFloat()
    }

    override fun moveTo(x: Float, y: Float, pressure: Float) {
        val p = curve(pressure)
        lastX = x; lastY = y; lastP = p
        val sm = s.smoothing.coerceIn(0f, 1f)
        if (sm <= 0f) { inner.moveTo(x, y, p); return }
        val now = System.nanoTime()
        if (!started) {
            started = true
            fx = x; fy = y; t = now
            inner.moveTo(x, y, p)
            return
        }
        val dt = max(1f / 240f, (now - t) / 1e9f)
        t = now
        val minCutoff = 10.0.pow(1.0 - 2.0 * sm).toFloat()     // Hz: ~10 (light) .. 0.1 (heavy)
        val beta = 0.04f * (1f - sm) * (1f - sm) + 0.0015f
        fun alpha(cutoff: Float): Float {
            val tau = 1f / (2f * PI.toFloat() * cutoff)
            return 1f / (1f + tau / dt)
        }
        val aD = alpha(15f)
        dx += ((x - fx) / dt - dx) * aD
        dy += ((y - fy) / dt - dy) * aD
        // (speed in picture px: about the desktop's screen px at the usual fit)
        val a = alpha(minCutoff + beta * hypot(dx, dy))
        fx += (x - fx) * a
        fy += (y - fy) * a
        inner.moveTo(fx, fy, p)
    }

    override fun end() {
        // the smoothed line catches up with where the finger lifted
        if (started && s.smoothing > 0f) inner.moveTo(lastX, lastY, lastP)
        inner.end()
    }
}

// -- Texture: a PNG tip stamped along the stroke --------------------------------------

/**
 * The PNG tip stamped along the way, turned with the direction it moves (a finger has no tilt),
 * tinted with the colour, its flow building up to the chosen opacity.
 */
private class TextureStroke(
    private val doc: PaintDoc, layer: PaintLayer, private val s: BrushSettings, private val pal: JitterPalette, erase: Boolean,
    private val tip: TipTexture,
) : Stroke {
    private val canvas = Canvas(layer.bitmap)
    private val paint = Paint(Paint.FILTER_BITMAP_FLAG or Paint.ANTI_ALIAS_FLAG).apply {
        colorFilter = pal.nextFilter()
        if (erase) xfermode = PorterDuffXfermode(PorterDuff.Mode.DST_OUT)
    }
    private val jit = DabJitter(s)
    private var speck: android.graphics.BitmapShader? = null
    private val spacer = Spacer { max(1f, s.size * s.spacing) }
    private val rect = RectF()
    private var atX = Float.NaN
    private var atY = 0f
    private var dirX = 1f
    private var dirY = 0f

    override fun moveTo(x: Float, y: Float, pressure: Float) {
        val w = s.size * (0.5f + 0.5f * pressure)
        val h = w * tip.aspect
        val bmp = tip.level(max(w, h))
        // a flow that builds up to the opacity where the stamps overlap (about 1 / spacing deep);
        // spaced apart, each stamp has the opacity itself
        val flowExp = s.spacing.coerceIn(0.01f, 1f).toDouble()
        paint.alpha = (255 * (1f - Math.pow((1f - s.opacity).toDouble(), flowExp).toFloat())).roundToInt().coerceIn(1, 255)
        spacer.walk(x, y) { dx, dy ->
            if (!atX.isNaN()) {
                val step = hypot(dx - atX, dy - atY)
                if (step > 0f) {
                    dirX += ((dx - atX) / step - dirX) * 0.3f
                    dirY += ((dy - atY) / step - dirY) * 0.3f
                }
            }
            atX = dx; atY = dy
            val deg = Math.toDegrees(atan2(dirY, dirX).toDouble()).toFloat()
            val k = jit.size()
            val cx = dx + jit.offX(w); val cy = dy + jit.offY
            if (pal.particles) {
                // every speck of the tip its own colour, fixed to the picture
                paint.colorFilter = null
                drawSpeckled(canvas, bmp, cx, cy, w * k, h * k, deg, paint, speck ?: pal.speckShader(1f).also { speck = it })
                return@walk
            }
            if (pal.perDab) paint.colorFilter = pal.nextFilter()
            canvas.save()
            canvas.rotate(deg, cx, cy)
            rect.set(cx - w * k / 2, cy - h * k / 2, cx + w * k / 2, cy + h * k / 2)
            canvas.drawBitmap(bmp, null, rect, paint)
            canvas.restore()
        }
        doc.touched()
    }
}

// -- Blend modes: the stroke mixed with everything under it ----------------------------

/**
 * Paint in a blend mode, as the desktop's brush blend: the stroke is laid in a buffer of its
 * own (by the brush's usual engine), and the layer shows the picture-and-layers under it
 * blended with that buffer by the mode, through the stroke's coverage. Pixels outside the
 * stroke keep what the layer had.
 *
 * Speed (a phone): what is under the stroke does not change while it is laid, so it is read
 * once, tile by tile as the brush comes near (DragTiles: the composite up to this layer - the
 * layers below with the layer's own paint over them - and the layer's pixels as they were);
 * each move then only blends its box. It used to composite every layer under the box again at
 * every move, and to make two whole-picture bitmaps (the buffer, a copy of the layer) at every
 * stroke; the buffer is now kept and cleared.
 */
private class BlendStroke(
    private val doc: PaintDoc,
    private val layer: PaintLayer,
    private val s: BrushSettings,
    makeEngine: (PaintLayer) -> Stroke,
) : Stroke {
    private val tiles = DragTiles(doc, layer, disp = false)
    private val backdrop = tiles.work        // under the stroke: the layers below, the layer's paint over them
    private val original = tiles.own         // the layer's pixels before the stroke
    private val W = doc.width
    private val buffer = StrokeBuffer.get(doc.width, doc.height)
    private val engine = makeEngine(PaintLayer("stroke", buffer))
    private var lastX = Float.NaN
    private var lastY = 0f
    private var px = IntArray(0)
    private var out = IntArray(0)

    override fun moveTo(x: Float, y: Float, pressure: Float) {
        engine.moveTo(x, y, pressure)
        val m = s.reach() * 1.3f + 4f
        val x0 = ((if (lastX.isNaN()) x else min(x, lastX)) - m).toInt().coerceIn(0, doc.width - 1)
        val y0 = ((if (lastX.isNaN()) y else min(y, lastY)) - m).toInt().coerceIn(0, doc.height - 1)
        val x1 = ((if (lastX.isNaN()) x else max(x, lastX)) + m).toInt().coerceIn(0, doc.width - 1)
        val y1 = ((if (lastX.isNaN()) y else max(y, lastY)) + m).toInt().coerceIn(0, doc.height - 1)
        lastX = x; lastY = y
        tiles.ensure(x0, y0, x1, y1)
        composite(x0, y0, x1 - x0 + 1, y1 - y0 + 1)
        doc.touched()
    }

    override fun end() {
        engine.end()
    }

    private fun composite(x0: Int, y0: Int, w: Int, h: Int) {
        val n = w * h
        if (px.size < n) { px = IntArray(n); out = IntArray(n) }
        buffer.getPixels(px, 0, w, x0, y0, w, h)
        val mode = s.blend
        for (j in 0 until h) {
            val row = (y0 + j) * W + x0
            val k0 = j * w
            for (i in 0 until w) {
                val k = k0 + i
                val st = px[k]
                val sa = st ushr 24
                if (sa == 0) { out[k] = original[row + i]; continue }
                val a = sa / 255f
                val b = backdrop[row + i]
                val br = ((b shr 16) and 255) / 255f
                val bg = ((b shr 8) and 255) / 255f
                val bb = (b and 255) / 255f
                val r = br + (blendChannel(mode, br, ((st shr 16) and 255) / 255f) - br) * a
                val g = bg + (blendChannel(mode, bg, ((st shr 8) and 255) / 255f) - bg) * a
                val bl = bb + (blendChannel(mode, bb, (st and 255) / 255f) - bb) * a
                out[k] = (0xFF shl 24) or ((r * 255f + 0.5f).toInt().coerceIn(0, 255) shl 16) or
                    ((g * 255f + 0.5f).toInt().coerceIn(0, 255) shl 8) or (bl * 255f + 0.5f).toInt().coerceIn(0, 255)
            }
        }
        layer.bitmap.setPixels(out, 0, w, x0, y0, w, h)
    }
}

/** The blended stroke's buffer: one whole-picture bitmap kept from stroke to stroke, cleared for each. */
private object StrokeBuffer {
    private var bmp: Bitmap? = null
    fun get(w: Int, h: Int): Bitmap {
        val b = bmp
        if (b != null && !b.isRecycled && b.width == w && b.height == h) { b.eraseColor(0); return b }
        b?.recycle()
        return Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888).also { bmp = it }
    }
}

/**
 * Lays [buffer] (paint, laid normally) onto [layer] in blend mode [mode], over [x0, y0, w, h]:
 * the backdrop is the picture and the layers below [layerIndex], with the layer's [original]
 * paint over them; the result goes in through the buffer's alpha, written opaque. Pixels the
 * buffer doesn't cover keep [original]. (Shared by blended strokes and shape fills.)
 */
internal fun blendBufferOnto(
    doc: PaintDoc, layer: PaintLayer, layerIndex: Int, original: Bitmap, buffer: Bitmap,
    x0: Int, y0: Int, w: Int, h: Int, mode: PaintBlend,
) {
    if (w <= 0 || h <= 0) return
    val base = doc.readComposite(x0, y0, w, h, upTo = layerIndex - 1)
    val orig = IntArray(w * h).also { original.getPixels(it, 0, w, x0, y0, w, h) }
    val stroke = IntArray(w * h).also { buffer.getPixels(it, 0, w, x0, y0, w, h) }
    val out = IntArray(w * h)
    fun lerp(a: Int, b: Int, t: Float) = (a + (b - a) * t) / 255f
    fun ch(v: Float) = (v * 255f).roundToInt().coerceIn(0, 255)
    for (i in out.indices) {
        val st = stroke[i]
        val sa = (st ushr 24) / 255f
        if (sa <= 0f) { out[i] = orig[i]; continue }
        val o = orig[i]
        val oa = (o ushr 24) / 255f * layer.opacity
        val b = base[i]
        // the backdrop: the layers below with this layer's old paint over them
        val br = lerp((b shr 16) and 255, (o shr 16) and 255, oa)
        val bg = lerp((b shr 8) and 255, (o shr 8) and 255, oa)
        val bb = lerp(b and 255, o and 255, oa)
        val r = br + (blendChannel(mode, br, ((st shr 16) and 255) / 255f) - br) * sa
        val g = bg + (blendChannel(mode, bg, ((st shr 8) and 255) / 255f) - bg) * sa
        val bl = bb + (blendChannel(mode, bb, (st and 255) / 255f) - bb) * sa
        out[i] = (0xFF shl 24) or (ch(r) shl 16) or (ch(g) shl 8) or ch(bl)
    }
    layer.bitmap.setPixels(out, 0, w, x0, y0, w, h)
}

/** One channel (0..1): backdrop [b] with the paint [s] by [mode]. */
internal fun blendChannel(mode: PaintBlend, b: Float, s: Float): Float = when (mode) {
    PaintBlend.NORMAL -> s
    PaintBlend.MULTIPLY -> b * s
    PaintBlend.SCREEN -> 1f - (1f - b) * (1f - s)
    PaintBlend.OVERLAY -> if (b < 0.5f) 2f * b * s else 1f - 2f * (1f - b) * (1f - s)
    PaintBlend.HARD_LIGHT -> if (s < 0.5f) 2f * b * s else 1f - 2f * (1f - b) * (1f - s)
    PaintBlend.SOFT_LIGHT -> if (s <= 0.5f) b - (1f - 2f * s) * b * (1f - b)
        else b + (2f * s - 1f) * ((if (b <= 0.25f) ((16f * b - 12f) * b + 4f) * b else sqrt(b)) - b)
    PaintBlend.DARKEN -> min(b, s)
    PaintBlend.LIGHTEN -> max(b, s)
    PaintBlend.DODGE -> if (s >= 1f) 1f else min(1f, b / (1f - s))
    PaintBlend.BURN -> if (s <= 0f) 0f else 1f - min(1f, (1f - b) / s)
    PaintBlend.DIFFERENCE -> kotlin.math.abs(b - s)
}

/** Calls [dab] at even steps along the way from the last point to (x, y). */
internal class Spacer(private val spacing: () -> Float) {
    private var lastX = Float.NaN
    private var lastY = 0f
    private var carry = 0f

    fun walk(x: Float, y: Float, dab: (Float, Float) -> Unit) {
        if (lastX.isNaN()) { lastX = x; lastY = y; dab(x, y); return }
        val dx = x - lastX; val dy = y - lastY
        val d = hypot(dx, dy)
        if (d <= 0f) return
        val step = max(0.5f, spacing())
        var t = step - carry
        while (t <= d) {
            dab(lastX + dx * t / d, lastY + dy * t / d)
            t += step
        }
        carry = d - (t - step)
        lastX = x; lastY = y
    }
}

// -- Round: soft dabs -----------------------------------------------------------

private object SoftDab {
    /** The dab's alpha alone (ALPHA_8), to colour through a shader (particles). */
    val alpha: Bitmap by lazy { bitmap.extractAlpha() }

    val bitmap: Bitmap by lazy {
        val n = 128
        val b = Bitmap.createBitmap(n, n, Bitmap.Config.ARGB_8888)
        val p = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = RadialGradient(
                n / 2f, n / 2f, n / 2f,
                intArrayOf(0xFFFFFFFF.toInt(), 0xFFFFFFFF.toInt(), 0x00FFFFFF),
                floatArrayOf(0f, 0.55f, 1f), Shader.TileMode.CLAMP,
            )
        }
        Canvas(b).drawCircle(n / 2f, n / 2f, n / 2f, p)
        b
    }
}

private class RoundStroke(
    private val doc: PaintDoc, layer: PaintLayer, private val s: BrushSettings, private val pal: JitterPalette, erase: Boolean,
) : Stroke {
    private val canvas = Canvas(layer.bitmap)
    private val paint = Paint(Paint.FILTER_BITMAP_FLAG or Paint.ANTI_ALIAS_FLAG).apply {
        colorFilter = pal.nextFilter()
        if (erase) xfermode = PorterDuffXfermode(PorterDuff.Mode.DST_OUT)
    }
    private val jit = DabJitter(s)
    private var speck: android.graphics.BitmapShader? = null
    private val spacer = Spacer { max(0.5f, s.size * s.spacing * 0.85f) }
    private val rect = RectF()

    override fun moveTo(x: Float, y: Float, pressure: Float) {
        val r = s.size * 0.5f * (0.5f + 0.5f * pressure)
        // Dabs overlap ~10 deep: a flow that builds up to the chosen opacity.
        // dabs overlap ~1 / spacing deep: a flow that builds up to the chosen opacity
        val flowExp = (s.spacing * 0.85f).coerceIn(0.01f, 1f).toDouble()
        paint.alpha = (255 * (1f - Math.pow((1f - s.opacity).toDouble(), flowExp).toFloat())).roundToInt().coerceIn(1, 255)
        spacer.walk(x, y) { dx, dy ->
            val rr = r * jit.size()
            val cx = dx + jit.offX(2 * r); val cy = dy + jit.offY
            if (pal.particles) {
                paint.colorFilter = null
                drawSpeckled(canvas, SoftDab.bitmap, cx, cy, 2 * rr, 2 * rr, 0f, paint, speck ?: pal.speckShader(1f).also { speck = it })
                return@walk
            }
            if (pal.perDab) paint.colorFilter = pal.nextFilter()
            rect.set(cx - rr, cy - rr, cx + rr, cy + rr)
            canvas.drawBitmap(SoftDab.bitmap, null, rect, paint)
        }
        doc.touched()
    }

    private fun Float.pow10(): Float = Math.pow(this.toDouble(), 0.1).toFloat()
}

/**
 * A dab whose every speck is its own colour (particles), as the desktop's: the tip [mask]
 * (w × h round (cx, cy), turned [deg]) gives the coverage, the [speck]le the colours - both as
 * shaders in picture space, so a pixel keeps its colour however many dabs pass over it (drawn
 * as a bitmap with a shader, Android placed the speckle by the bitmap: every dab differed and
 * the colours averaged out to one).
 */
private fun drawSpeckled(
    canvas: Canvas, mask: Bitmap, cx: Float, cy: Float, w: Float, h: Float, deg: Float,
    paint: Paint, speck: android.graphics.BitmapShader,
) {
    if (w <= 0f || h <= 0f) return
    val m = android.graphics.Matrix().apply {
        setScale(w / mask.width, h / mask.height)
        postTranslate(cx - w / 2, cy - h / 2)
        if (deg != 0f) postRotate(deg, cx, cy)
    }
    val tip = android.graphics.BitmapShader(mask, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP).apply { setLocalMatrix(m) }
    paint.shader = android.graphics.ComposeShader(tip, speck, PorterDuff.Mode.SRC_IN)
    // only the tip's own rectangle (the mask's edge pixels would run on, clamped)
    val quad = android.graphics.Path().apply {
        addRect(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2, android.graphics.Path.Direction.CW)
        if (deg != 0f) transform(android.graphics.Matrix().apply { setRotate(deg, cx, cy) })
    }
    canvas.drawPath(quad, paint)
    paint.shader = null
}

/** Size jitter and scatter for one dab (round, texture, spray). */
private class DabJitter(private val s: BrushSettings) {
    private val rng = Random(System.nanoTime())
    /** The next dab's size, a share of the full size. */
    fun size(): Float = if (s.sizeJitter <= 0f) 1f else 1f - s.sizeJitter * rng.nextFloat()
    /** The dab thrown off the stroke, up to Scatter of [size]: offX, then offY (same throw). */
    fun offX(size: Float): Float {
        if (s.scatter <= 0f) { offY = 0f; return 0f }
        val a = rng.nextFloat() * 2f * PI.toFloat()
        val r = sqrt(rng.nextFloat()) * s.scatter * size
        offY = sin(a) * r
        return cos(a) * r
    }
    var offY = 0f
        private set
}

// -- Spray: specks drawn as dots, sharp at any size -----------------------------------

/**
 * The desktop's procedural Spray: every dab a cloud of hard round specks over the brush size,
 * thick in the middle and thinning out to the rim (a bell curve, cut at the edge), smaller
 * towards the rim, each its own strength - laid on top of each other, they pile up like
 * spray paint. With per-dab colour jitter every speck takes its own colour.
 */
private class SprayStroke(
    private val doc: PaintDoc, layer: PaintLayer, private val s: BrushSettings, private val pal: JitterPalette, erase: Boolean,
) : Stroke {
    private val canvas = Canvas(layer.bitmap)
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
        if (erase) xfermode = PorterDuffXfermode(PorterDuff.Mode.DST_OUT)
    }
    private val rng = java.util.Random(System.nanoTime())
    private val jit = DabJitter(s)
    private val cloud = s.reach()       // size times Spread
    // dabs close together (each with fewer specks): an even spray, not a row of beads
    private val spacer = Spacer { max(1f, cloud * SPACING * (s.spacing / 0.12f)) }

    override fun moveTo(x: Float, y: Float, pressure: Float) {
        spacer.walk(x, y) { dx, dy -> dab(dx, dy, pressure) }
        doc.touched()
    }

    private fun dab(x: Float, y: Float, pressure: Float) {
        val big = cloud * 0.5f * jit.size()
        val cx = x + jit.offX(cloud); val cy = y + jit.offY
        // Density is specks per dab for a 60 px cloud: a bigger cloud gets more (Spread fills big areas)
        val n = (s.sprayDensity * (cloud / 60f).coerceAtLeast(0.2f) * (SPACING / 0.2f) *
            (0.4f + 0.6f * pressure.coerceIn(0f, 1f))).roundToInt().coerceIn(1, 30000)
        val speck = s.spraySpeck * 0.5f
        var rgb = pal.next()
        for (i in 0 until n) {
            // a round 2-D bell (thick in the middle, thinning to the rim, cut there) - a
            // radius drawn from a bell piled the specks up in a dark spot in the middle
            val ux = rng.nextGaussian().toFloat() * 0.42f
            val uy = rng.nextGaussian().toFloat() * 0.42f
            val rr = hypot(ux, uy)
            if (rr > 0.97f) continue
            val rad = max(0.3f, speck * (0.6f + 0.8f * rng.nextFloat()) * (1f - 0.35f * rr))
            val alpha = (s.opacity * (150 + rng.nextInt(106))).roundToInt().coerceIn(1, 255)
            if (pal.perDab) rgb = pal.next()
            paint.color = (alpha shl 24) or rgb
            canvas.drawCircle(cx + ux * big, cy + uy * big, rad, paint)
        }
    }
}

private const val SPACING = 0.07f      // spray: dabs this share of the cloud apart

// -- Bristles: a port of the desktop's BristleStroke ------------------------------

/**
 * Each hair its own thin line: the hairs spread over an ellipse (Vogel's sunflower spiral),
 * each following the brush with its own lag (a turn sweeps them round in curves), with
 * frayed starts and hairs running dry at different lengths, uneven thickness and strength.
 * Wet: each hair picks up the paint it passes and lays it on.
 */
private class BristleStroke(
    private val doc: PaintDoc, layer: PaintLayer, private val s: BrushSettings, pal: JitterPalette, erase: Boolean,
) : Stroke {
    private val n = s.hairs.coerceIn(4, 200)
    private val u = FloatArray(n); private val v = FloatArray(n)
    private val thick = FloatArray(n); private val strength = FloatArray(n)
    private val contact = FloatArray(n); private val start = FloatArray(n)
    private val dry = FloatArray(n); private val lag = FloatArray(n)
    private val wet = FloatArray(n)
    private val dryFloor: Float

    private val posX = FloatArray(n); private val posY = FloatArray(n)
    private var placed = false
    private var travel = 0f
    private var atX = 0f; private var atY = 0f
    private var dirX = 1f; private var dirY = 0f

    // each hair's own colour (jittered per hair, or the stroke's colour for all)
    private val hairColour = IntArray(n) { pal.next() }
    private val baseR = IntArray(n) { (hairColour[it] shr 16) and 255 }
    private val baseG = IntArray(n) { (hairColour[it] shr 8) and 255 }
    private val baseB = IntArray(n) { hairColour[it] and 255 }
    private val carryR = FloatArray(n) { baseR[it].toFloat() }
    private val carryG = FloatArray(n) { baseG[it].toFloat() }
    private val carryB = FloatArray(n) { baseB[it].toFloat() }

    private val canvas = Canvas(layer.bitmap)
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        if (erase) xfermode = PorterDuffXfermode(PorterDuff.Mode.DST_OUT)
    }
    private val spacer = Spacer { max(1f, s.size * 0.06f) }

    init {
        val vary = 0.5f; val ragged = 0.4f; val flat = 0.35f
        val rng = Random(7919 + 17)
        val golden = (PI * (3.0 - sqrt(5.0))).toFloat()
        for (i in 0 until n) {
            val f = (i + 0.5f) / n
            val rad = sqrt(f) * (1f + vary * 0.25f * (rng.nextFloat() - 0.5f))
            val turn = (i + 0.5f) * golden + vary * 0.6f * (rng.nextFloat() - 0.5f)
            u[i] = 0.5f * rad * cos(turn)
            v[i] = 0.5f * rad * sin(turn) * (1f - flat)
            val reach = min(1f, hypot(u[i], v[i] / max(1e-3f, 1f - flat)) * 2f)
            thick[i] = s.hairWidth * (1f + vary * 0.9f * (rng.nextFloat() - 0.5f))
            strength[i] = 1f - vary * 0.5f * rng.nextFloat()
            contact[i] = (0.03f + 0.72f * Math.pow(reach.toDouble(), 1.4).toFloat() + ragged * 0.25f * (rng.nextFloat() - 0.4f)).coerceIn(0f, 0.95f)
            start[i] = ragged * 0.6f * rng.nextFloat()
            dry[i] = (10f + 45f * rng.nextFloat()) * (1.7f - ragged)
            lag[i] = 0.35f + 0.45f * rng.nextFloat()
            wet[i] = s.wet * (0.45f + 0.55f * rng.nextFloat())
        }
        dryFloor = 1f - 0.85f * ragged
    }

    private fun smooth(e0: Float, e1: Float, x: Float): Float {
        val t = ((x - e0) / (e1 - e0)).coerceIn(0f, 1f)
        return t * t * (3f - 2f * t)
    }

    override fun moveTo(x: Float, y: Float, pressure: Float) {
        spacer.walk(x, y) { sx, sy -> stamp(sx, sy, pressure) }
        doc.touched()
    }

    private fun stamp(x: Float, y: Float, pressure: Float) {
        val size = s.size
        val step = if (placed) hypot(x - atX, y - atY) else 0f
        if (placed && step > 0f) {
            // the brush turns with the way it moves (a finger has no tilt), smoothed
            val k = 0.25f
            dirX += ((x - atX) / step - dirX) * k
            dirY += ((y - atY) / step - dirY) * k
            val l = hypot(dirX, dirY).coerceAtLeast(1e-4f)
            dirX /= l; dirY /= l
        }
        travel += step
        atX = x; atY = y
        val ang = atan2(dirY, dirX)
        val ax = -sin(ang); val ay = cos(ang)      // across the brush
        val fx = ay; val fy = -ax                  // along it
        val spread = size * (0.42f + 0.58f * pressure.coerceIn(0f, 1f))

        if (!placed) {
            for (i in 0 until n) {
                posX[i] = x + (ax * u[i] + fx * v[i]) * spread
                posY[i] = y + (ay * u[i] + fy * v[i]) * spread
            }
            placed = true
            return
        }
        val under = if (s.wet > 0f) sampleUnder() else null
        for (i in 0 until n) {
            val tx = x + (ax * u[i] + fx * v[i]) * spread
            val ty = y + (ay * u[i] + fy * v[i]) * spread
            val px = posX[i]; val py = posY[i]
            val nx = px + (tx - px) * lag[i]
            val ny = py + (ty - py) * lag[i]
            posX[i] = nx; posY[i] = ny

            val touch = smooth(contact[i] - 0.12f, contact[i] + 0.05f, pressure)
            val st = start[i] * size
            val started = smooth(st, st + 0.15f * size, travel)
            val ink = max(dryFloor, 1f - ((travel - dry[i] * size) / (3f * size)).coerceIn(0f, 1f))
            var alpha = (s.opacity * strength[i] * touch * started * ink).coerceIn(0f, 1f)
            var width = thick[i] * size
            if (width < 0.8f) { alpha *= width / 0.8f; width = 0.8f }   // thinner than a pixel: fainter
            if (alpha <= 0.004f) continue

            if (under != null) {
                // Wet: the hair takes up what it passes, and is topped up with the brush colour
                val c = under(nx, ny)
                val kk = 1f - exp(-wet[i] * step / (0.5f * size))
                carryR[i] += (((c shr 16) and 255) - carryR[i]) * kk
                carryG[i] += (((c shr 8) and 255) - carryG[i]) * kk
                carryB[i] += ((c and 255) - carryB[i]) * kk
                val reload = (1f - wet[i]) * (1f - exp(-step / (0.8f * size)))
                carryR[i] += (baseR[i] - carryR[i]) * reload
                carryG[i] += (baseG[i] - carryG[i]) * reload
                carryB[i] += (baseB[i] - carryB[i]) * reload
            }
            paint.strokeWidth = width
            paint.color = ((alpha * 255).roundToInt() shl 24) or
                (carryR[i].roundToInt().coerceIn(0, 255) shl 16) or
                (carryG[i].roundToInt().coerceIn(0, 255) shl 8) or
                carryB[i].roundToInt().coerceIn(0, 255)
            canvas.drawLine(px, py, nx, ny, paint)
        }
    }

    /** What is under the brush now (the picture and the layers), for the wet hairs. */
    private fun sampleUnder(): (Float, Float) -> Int {
        val r = (s.size * 0.7f).roundToInt() + 2
        val x0 = (atX.roundToInt() - r).coerceIn(0, doc.width - 1)
        val y0 = (atY.roundToInt() - r).coerceIn(0, doc.height - 1)
        val x1 = (atX.roundToInt() + r).coerceIn(0, doc.width - 1)
        val y1 = (atY.roundToInt() + r).coerceIn(0, doc.height - 1)
        val w = x1 - x0 + 1; val h = y1 - y0 + 1
        val px = doc.readComposite(x0, y0, w, h)
        return { x, y ->
            val ix = (x.roundToInt() - x0).coerceIn(0, w - 1)
            val iy = (y.roundToInt() - y0).coerceIn(0, h - 1)
            px[iy * w + ix]
        }
    }
}

// -- Smudge and Blend: pixel work on the active layer -----------------------------------

/**
 * Smudge drags the colour under the brush along (it carries a patch of paint, laid down
 * and refilled as it goes). Blend (Mix) mixes the colours under the brush into each other.
 * Both read the picture with the layers up to the active one and write the result there.
 *
 * Speed (a phone): the picture is read in tiles as the brush comes near (DragTiles, as Smear
 * and Push) and kept up to date as the brush writes - each dab used to read and composite
 * every layer under it again; Mix's blur is a running sum (a box blur at any radius costs the
 * same), not a sum over the whole window at every pixel.
 */
private class SmudgeStroke(
    private val doc: PaintDoc, layer: PaintLayer, private val s: BrushSettings, private val blend: Boolean,
) : Stroke {
    private val r = (s.size * 0.5f).roundToInt().coerceIn(2, 150)
    private val d = 2 * r + 1
    private val carR = FloatArray(d * d); private val carG = FloatArray(d * d); private val carB = FloatArray(d * d)
    private var loaded = false
    private val mask = FloatArray(d * d).also { m ->
        for (j in 0 until d) for (i in 0 until d) {
            val dist = hypot((i - r).toFloat(), (j - r).toFloat()) / r
            m[j * d + i] = if (dist >= 1f) 0f else (1f - dist * dist).let { it * it }
        }
    }
    private val tiles = DragTiles(doc, layer, disp = false)
    private val W = tiles.w
    private val H = tiles.h
    private val work = tiles.work
    private val own = tiles.own
    private val dirty = Dirty(doc, layer, tiles)
    private val spacer = Spacer { max(1f, r * 0.25f) }
    private var segX = Float.NaN; private var segY = 0f
    // Mix: the blurred patch and the running sums, kept from dab to dab
    private val blurR = IntArray(d * d); private val blurG = IntArray(d * d); private val blurB = IntArray(d * d)
    private val rowR = IntArray(d * d); private val rowG = IntArray(d * d); private val rowB = IntArray(d * d)

    override fun moveTo(x: Float, y: Float, pressure: Float) {
        val fx = if (segX.isNaN()) x else segX; val fy = if (segX.isNaN()) y else segY
        val m = r + 3f
        tiles.ensure((min(fx, x) - m).toInt(), (min(fy, y) - m).toInt(), (max(fx, x) + m).toInt(), (max(fy, y) + m).toInt())
        segX = x; segY = y
        spacer.walk(x, y) { cx, cy -> dab(cx.roundToInt(), cy.roundToInt(), pressure) }
        dirty.flush()
    }

    private fun dab(cx: Int, cy: Int, pressure: Float) {
        val x0 = max(0, cx - r); val y0 = max(0, cy - r)
        val x1 = min(W - 1, cx + r); val y1 = min(H - 1, cy + r)
        if (x1 < x0 || y1 < y0) return
        val w = x1 - x0 + 1; val h = y1 - y0 + 1
        val k0 = s.strength * pressure.coerceIn(0.3f, 1f)

        if (blend) {
            // Mix, as a blender brush: it carries a colour - what it passes, mixed in a little
            // at a time - and works it into the paint under it (like paint with Pigment: a blue
            // dragged into yellow gives greens). (A blur of what is under the brush, before,
            // only softened it in place.)
            var sr = 0f; var sg = 0f; var sb = 0f; var sw = 0f
            for (j in 0 until h) {
                val mrow = (y0 + j - (cy - r)) * d + (x0 - (cx - r))
                val prow = (y0 + j) * W + x0
                for (i in 0 until w) {
                    val m = mask[mrow + i]
                    if (m <= 0.003f) continue
                    val c = work[prow + i]
                    sr += ((c shr 16) and 255) * m; sg += ((c shr 8) and 255) * m; sb += (c and 255) * m; sw += m
                }
            }
            if (sw <= 0f) return
            val under = (0xFF shl 24) or ((sr / sw).roundToInt() shl 16) or ((sg / sw).roundToInt() shl 8) or (sb / sw).roundToInt()
            carried = if (!loaded) under else mixColour(carried, under, 0.25f)
            loaded = true
            val kk = k0 * 0.8f
            for (j in 0 until h) {
                val mrow = (y0 + j - (cy - r)) * d + (x0 - (cx - r))
                val prow = (y0 + j) * W + x0
                for (i in 0 until w) {
                    val m = mask[mrow + i] * kk
                    if (m <= 0.003f) continue
                    val idx = prow + i
                    val out = mixColour(work[idx], carried, m)
                    work[idx] = out; own[idx] = out
                }
            }
        } else {
            if (!loaded) {
                for (j in 0 until h) for (i in 0 until w) {
                    val mi = (y0 + j - (cy - r)) * d + (x0 + i - (cx - r))
                    val c = work[(y0 + j) * W + x0 + i]
                    carR[mi] = ((c shr 16) and 255).toFloat(); carG[mi] = ((c shr 8) and 255).toFloat(); carB[mi] = (c and 255).toFloat()
                }
                loaded = true
                return
            }
            val pick = 1f - s.strength * 0.85f      // how fast the carried paint takes up what it passes
            for (j in 0 until h) {
                val mrow = (y0 + j - (cy - r)) * d + (x0 - (cx - r))
                val prow = (y0 + j) * W + x0
                for (i in 0 until w) {
                    val mi = mrow + i
                    val m = mask[mi]
                    if (m <= 0.003f) continue
                    val idx = prow + i
                    val c = work[idx]
                    val cr = ((c shr 16) and 255).toFloat(); val cg = ((c shr 8) and 255).toFloat(); val cb = (c and 255).toFloat()
                    val k = m * k0
                    val out = if (s.pigment) {
                        // the carried paint laid like paint (blue over yellow: greens)
                        val car = (carR[mi].roundToInt().coerceIn(0, 255) shl 16) or
                            (carG[mi].roundToInt().coerceIn(0, 255) shl 8) or carB[mi].roundToInt().coerceIn(0, 255)
                        Pigment.mix(c, car, k)
                    } else {
                        (0xFF shl 24) or ((cr + (carR[mi] - cr) * k).roundToInt().coerceIn(0, 255) shl 16) or
                            ((cg + (carG[mi] - cg) * k).roundToInt().coerceIn(0, 255) shl 8) or (cb + (carB[mi] - cb) * k).roundToInt().coerceIn(0, 255)
                    }
                    val nr = ((out shr 16) and 255).toFloat(); val ng = ((out shr 8) and 255).toFloat(); val nb = (out and 255).toFloat()
                    work[idx] = out; own[idx] = out
                    val pk = pick * m
                    carR[mi] += (nr - carR[mi]) * pk
                    carG[mi] += (ng - carG[mi]) * pk
                    carB[mi] += (nb - carB[mi]) * pk
                }
            }
        }
        dirty.addBox(x0, y0, x1, y1)
    }

    private var carried = 0

    /** [a] towards [b] by [t]: like paint (Pigment) or like light. */
    private fun mixColour(a: Int, b: Int, t: Float): Int {
        if (s.pigment) return Pigment.mix(a, b, t)
        val r = ((a shr 16) and 255) + ((((b shr 16) and 255) - ((a shr 16) and 255)) * t)
        val g = ((a shr 8) and 255) + ((((b shr 8) and 255) - ((a shr 8) and 255)) * t)
        val bl = (a and 255) + (((b and 255) - (a and 255)) * t)
        return (0xFF shl 24) or (r.roundToInt() shl 16) or (g.roundToInt() shl 8) or bl.roundToInt()
    }

    /** A box blur of [work] over [x0, y0, w, h] (radius [rr], edges repeated) into blurR/G/B: running sums. */
    private fun boxBlur(x0: Int, y0: Int, w: Int, h: Int, rr: Int) {
        val n = 2 * rr + 1
        // across: each row
        for (j in 0 until h) {
            val row = (y0 + j) * W + x0
            var sr = 0; var sg = 0; var sb = 0
            for (k in -rr..rr) {
                val c = work[row + k.coerceIn(0, w - 1)]
                sr += (c shr 16) and 255; sg += (c shr 8) and 255; sb += c and 255
            }
            for (i in 0 until w) {
                rowR[j * w + i] = sr; rowG[j * w + i] = sg; rowB[j * w + i] = sb
                val out = work[row + (i - rr).coerceIn(0, w - 1)]
                val inn = work[row + (i + rr + 1).coerceIn(0, w - 1)]
                sr += ((inn shr 16) and 255) - ((out shr 16) and 255)
                sg += ((inn shr 8) and 255) - ((out shr 8) and 255)
                sb += (inn and 255) - (out and 255)
            }
        }
        // down: each column of the row sums
        val nn = n * n
        for (i in 0 until w) {
            var sr = 0; var sg = 0; var sb = 0
            for (k in -rr..rr) {
                val t = k.coerceIn(0, h - 1) * w + i
                sr += rowR[t]; sg += rowG[t]; sb += rowB[t]
            }
            for (j in 0 until h) {
                blurR[j * w + i] = sr / nn; blurG[j * w + i] = sg / nn; blurB[j * w + i] = sb / nn
                val o = (j - rr).coerceIn(0, h - 1) * w + i
                val q = (j + rr + 1).coerceIn(0, h - 1) * w + i
                sr += rowR[q] - rowR[o]; sg += rowG[q] - rowG[o]; sb += rowB[q] - rowB[o]
            }
        }
    }
}
