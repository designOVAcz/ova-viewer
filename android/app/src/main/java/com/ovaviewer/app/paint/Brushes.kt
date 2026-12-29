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

enum class BrushTip(val label: String) {
    BRISTLES("Bristles"), ROUND("Round"), TEXTURE("Texture"), SPRAY("Spray"), WATER("Watercolor"),
    // ✏ ✎ ✒ the dry media (see Dry.kt): laid on the graphics card
    CHARCOAL("Charcoal"), PENCIL("Pencil"), INK("Ink"),
    /** 🛢 Oil paint (the desktop's ':oil'): the hair brush tuned - many soft hairs packed close, a flat brush, wet into wet. */
    OIL("Oil paint"),
    /** 🟧 A flat brush (the desktop's ':flat'): square-ended, crisp-sided, opaque - the hairs in a rectangle. */
    FLAT("Flat brush");

    val dry: Boolean get() = this == CHARCOAL || this == PENCIL || this == INK
    /** Laid by the hair brush's engine (BristleStroke): the Hair brush and Oil. */
    val bristles: Boolean get() = this == BRISTLES || this == OIL || this == FLAT
}
enum class BrushMode(val label: String) {
    PAINT("Paint"), KNIFE("Knife"), SMUDGE("Smudge"), BLEND("Blend"), SMEAR("Smear"), PUSH("Push"), ERASE("Erase"),
    NOISE("Noise"), DISTORT("Distort"), SHARPEN("Sharpen"), FAN("Fan"),
    /** Water alone: the paint it passes is wet again and bleeds (see WaterBrush). */
    WATER("Water");

    /** Moves the paint already there (no colour of its own). */
    val movesPaint get() = this == SMUDGE || this == BLEND || this == SMEAR || this == PUSH || this == WATER || worksPixels

    /** 🌫 / ⚡ Works on the pixels under it (what shows, picture and paint), its Strength as "Amount". */
    val worksPixels get() = this == NOISE || this == DISTORT || this == SHARPEN
}

/** 🌫 Noise brush: which grain (the desktop's noise.py kinds). */
enum class NoiseKind(val label: String) { FILM("Film"), EVEN("Even"), SPECKS("Specks") }

/** ⚡ Distort brush: how the pixels are displaced (the desktop's distort.py KINDS). */
enum class DistortKind(val label: String) {
    SLICES("Slices"), BLOCKS("Blocks"), STRETCH("Stretch"), MIXED("Mixed"), PARTICLES("Particles")
}

/** 🔍 Sharpen brush (the desktop's gpu_fx _SHARPEN kinds): unsharp mask, soft edges snapped crisp, local contrast. */
enum class SharpenKind(val label: String) { SHARPEN("Unsharp"), CRISP("Crisp edges"), CLARITY("Clarity") }

/** 🪭 Fan brush: what is laid between where the stroke started and the finger. */
enum class FanKind(val label: String) { RAYS("Rays"), SPECKS("Specks"), ARCS("Arcs"), SWEEP("Sweep") }

/** How a painted stroke mixes with what is under it (the desktop's layers.BLEND_MODES). */
enum class PaintBlend(val label: String, val short: String) {
    NORMAL("Normal", "Norm"), MULTIPLY("Multiply", "Mult"), SCREEN("Screen", "Scrn"), OVERLAY("Overlay", "Ovly"),
    SOFT_LIGHT("Soft light", "Soft"), HARD_LIGHT("Hard light", "Hard"), DARKEN("Darken", "Dark"), LIGHTEN("Lighten", "Light"),
    DODGE("Dodge", "Dodge"), BURN("Burn", "Burn"), DIFFERENCE("Difference", "Diff");

    /** The desktop's name for it (layers.BLEND_MODES): a layer's blend in an .ova project. */
    val desktop: String get() = when (this) {
        SOFT_LIGHT -> "Soft Light"; HARD_LIGHT -> "Hard Light"; DODGE -> "Color Dodge"; BURN -> "Color Burn"
        else -> label
    }

    /** As Android draws it (a layer over what is under it, on screen and when saved). */
    val platform: android.graphics.BlendMode get() = when (this) {
        NORMAL -> android.graphics.BlendMode.SRC_OVER
        MULTIPLY -> android.graphics.BlendMode.MULTIPLY
        SCREEN -> android.graphics.BlendMode.SCREEN
        OVERLAY -> android.graphics.BlendMode.OVERLAY
        SOFT_LIGHT -> android.graphics.BlendMode.SOFT_LIGHT
        HARD_LIGHT -> android.graphics.BlendMode.HARD_LIGHT
        DARKEN -> android.graphics.BlendMode.DARKEN
        LIGHTEN -> android.graphics.BlendMode.LIGHTEN
        DODGE -> android.graphics.BlendMode.COLOR_DODGE
        BURN -> android.graphics.BlendMode.COLOR_BURN
        DIFFERENCE -> android.graphics.BlendMode.DIFFERENCE
    }

    /** ... and as Compose draws it (the painting on screen). */
    val compose: androidx.compose.ui.graphics.BlendMode get() = when (this) {
        NORMAL -> androidx.compose.ui.graphics.BlendMode.SrcOver
        MULTIPLY -> androidx.compose.ui.graphics.BlendMode.Multiply
        SCREEN -> androidx.compose.ui.graphics.BlendMode.Screen
        OVERLAY -> androidx.compose.ui.graphics.BlendMode.Overlay
        SOFT_LIGHT -> androidx.compose.ui.graphics.BlendMode.Softlight
        HARD_LIGHT -> androidx.compose.ui.graphics.BlendMode.Hardlight
        DARKEN -> androidx.compose.ui.graphics.BlendMode.Darken
        LIGHTEN -> androidx.compose.ui.graphics.BlendMode.Lighten
        DODGE -> androidx.compose.ui.graphics.BlendMode.ColorDodge
        BURN -> androidx.compose.ui.graphics.BlendMode.ColorBurn
        DIFFERENCE -> androidx.compose.ui.graphics.BlendMode.Difference
    }

    companion object {
        /** From the desktop's name (an older or unknown one: Normal). */
        fun ofDesktop(name: String?): PaintBlend = entries.firstOrNull { it.desktop.equals(name, true) } ?: NORMAL
    }
}

data class BrushSettings(
    val tip: BrushTip = BrushTip.BRISTLES,
    val mode: BrushMode = BrushMode.PAINT,
    val size: Float = 60f,        // diameter, in picture pixels
    val opacity: Float = 0.9f,
    val hairs: Int = 48,          // bristles: how many
    val hairWidth: Float = 0.02f, // bristles: each hair's thickness, share of the size
    val wet: Float = 0f,          // bristles: how much paint the hairs pick up from the canvas
    val dry: Float = 0f,          // bristles: a dry brush - hairs apart, bare streaks the way it goes (the desktop's Oil Dry)
    // 🛢 Oil (the desktop's oil_wet, oil_streaks, oil_flat - its defaults): wet into wet,
    // the hairs a touch uneven (streaks in the paint), 0 a round brush .. 1 a flat one
    val oilWet: Float = 0.35f,
    val oilStreaks: Float = 0.35f,
    val oilFlat: Float = 0.7f,
    // 🟧 Flat brush (the desktop's flat_width, flat_streaks, flat_dry, flat_wet - its defaults)
    val flatWidth: Float = 0.25f,  // the bundle's thickness, a share of its width
    val flatStreaks: Float = 0.2f,
    val flatDry: Float = 0.15f,
    val flatWet: Float = 0.1f,
    // ⛰ Move: on an impasto layer how much of the paint it passes a Paint stroke pushes along
    // (the desktop's 'move', its default) - shaped by the brush's own swatch (see Plougher)
    val move: Float = 0.5f,
    // ⛰ Thick paint (the desktop's 'body', 'heap', 'comb' - its defaults; see ThickStroke):
    val body: Float = 1f,         // how thick the brush lays its paint, 0..3
    val heap: Float = 1f,         // the paint heaped where it lifts off, 0..3
    val comb: Float = 0.4f,       // Furrows: the grooves its hairs comb along the stroke, 0..1
    // ✍ the pen's "full pressure at" (the desktop's pen_pressure_top): the pressure that counts
    // as a full press - a hand that never presses past 0.6 gets the brush's whole size at 0.6
    val penTop: Float = 1f,
    val strength: Float = 0.7f,   // smudge / blend: how strongly it moves or mixes the paint
    val blend: PaintBlend = PaintBlend.NORMAL,
    val texture: String? = null,  // texture tip: the PNG in the library (TipLibrary)
    // 💧👆🌊🧊🌫⚡ the effect brushes (Watercolor, Smudge, Smear, Push, Noise, Distort) shaped by
    // the library tip [texture] instead of their round one (see ShapeTip)
    val shaped: Boolean = false,
    val hueJitter: Float = 0f,    // colour jitter, 0..1 (as the desktop's %, in OKLCH - see ColourJitter)
    val satJitter: Float = 0f,
    val valJitter: Float = 0f,
    val jitterEach: JitterEach = JitterEach.PARTICLE,     // (the user's choice of default: every speck its own colour)
    val sizeJitter: Float = 0f,   // round / texture / spray: dabs up to this share smaller
    val scatter: Float = 0f,      // ... dabs thrown off the stroke, up to this share of the size
    val angleJitter: Float = 0f,  // texture: each stamp turned at random up to this many degrees either way
    val sprayDensity: Int = 150,  // spray: specks per dab (at size 60; more for a bigger cloud)
    val spraySpeck: Float = 2.5f, // spray: a speck's size, picture px
    val spraySpread: Int = 1,     // spray: the cloud is the size times this (1..60, as the desktop's) - fills big areas
    val smearDrag: Float = 0.5f,  // smear: how far a grabbed load lasts and the colour is dragged
    val smearGrab: Float = 0.7f,  // smear: how firmly hairs grab paint that stands out
    val smearEdge: Float = 0.25f, // smear: how much it must stand out to be grabbed
    val ice: Float = 0.4f,        // push: neighbouring pixels lag unevenly (cracks like ice)
    val pigment: Boolean = true,  // smudge / mix: colours mix like paint (blue + yellow = green), not like light
    val smoothing: Float = 0.25f,    // 0..1: the finger's line steadied (1€ filter, as the desktop's Smoothing)
    val firmness: Int = 0,        // -50..50: the pressure curve (a stylus): below 0 soft, above 0 it takes a firmer press
    val spacing: Float = 0.12f,   // texture / round / spray: the gap between stamps, a share of their size
    // 🌫 Noise (Strength = Amount)
    val noiseKind: NoiseKind = NoiseKind.FILM,
    val noiseSize: Int = 1,        // the grain, picture px
    val noiseColour: Float = 0f,   // 0 grey .. 1 every channel its own
    // ⚡ Distort (Strength = Amount)
    val distortKind: DistortKind = DistortKind.SLICES,
    val distortMore: Set<DistortKind> = emptySet(),     // ... more kinds laid together with it (Particles and Stretch ...)
    val distortSize: Int = 14,     // bands / blocks, picture px (particles: a seventh of it)
    val distortShift: Int = 40,    // how far at most they move, picture px
    val distortSplit: Int = 0,     // red and blue pulled apart, picture px
    // 🔍 Sharpen (Strength = Amount)
    val sharpenKind: SharpenKind = SharpenKind.SHARPEN,
    val sharpenRadius: Int = 3,    // how wide an edge it works on, picture px (Clarity: six times this)
    val sharpenThreshold: Int = 8, // lightness steps (of 255) smaller than this left alone (grain, canvas)
    // 🪭 Fan
    val fanKind: FanKind = FanKind.RAYS,
    val fanHairs: Int = 40,        // arcs: hairs; specks: specks a step
    val fanWidth: Float = 0.08f,   // a hair's thickness, share of the size
    val fanInner: Float = 0f,      // where the hairs start, share of the way out (a hole)
    val fanVary: Float = 0.3f,     // each hair's colour strays from the brush's
    // 💧 Watercolor (the desktop's defaults)
    val waterWet: Float = 0.55f,   // wet: soft, blooming edge; dry: crisp, broken by the paper
    val waterEdge: Float = 0.6f,   // pigment pooled at the rim
    val waterGrain: Float = 0.45f, // pigment settled in the paper's tooth
    val waterBleed: Float = 0.4f,  // the edge wanders
    val waterPaper: Float = 0.4f,  // the paper's tooth: fine .. rough
    val waterBody: Float = 0.35f,  // the pigment also covers (gouache); 0: a pure glaze, white lays nothing
    // ✏ Charcoal, ✎ Pencil, ✒ Ink (the desktop's defaults)
    val charcoalGrain: Float = 0.6f,   // how much of the paper's grain shows through
    val charcoalStick: Float = 0.3f,   // 0 the stick's point .. 1 its side dragged flat
    val charcoalDust: Float = 0.65f,   // crumbled to powder: fine specks, a haze in the valleys
    val charcoalPaper: Float = 0.45f,  // the paper's tooth, fine .. coarse
    val pencilHard: Float = 0.4f,      // the lead: 0 soft and dark (8B) .. 1 hard and pale (4H)
    val pencilGrain: Float = 0.45f,
    val pencilTilt: Float = 0f,        // 0 the point .. 1 the lead's side laid flat
    val inkBleed: Float = 0.2f,        // the edge creeps into the paper's fibres
    val inkRim: Float = 0.3f,          // pooled where it dried at the edge
    val inkDry: Float = 0f,            // a light touch skips the paper's valleys
)

/** How far the brush reaches (picture px): its size, or for the Spray its cloud (size times Spread). */
fun BrushSettings.reach(): Float = when {
    tip == BrushTip.SPRAY -> size * spraySpread.coerceIn(1, SPRAY_SPREAD_MAX)
    // a shape tip turned: as far as its diagonal (a long tip reaches past its width)
    shapeTipOn -> size * hypot(1f, texture?.let { TipLibrary.load(java.io.File(it))?.aspect } ?: 1f)
    else -> size
}

/** The effect brushes that can take a library tip as their shape (see ShapeTip). */
val BrushSettings.takesShapeTip: Boolean get() =
    tip == BrushTip.WATER || mode == BrushMode.SMUDGE || mode == BrushMode.SMEAR || mode == BrushMode.PUSH ||
        mode == BrushMode.NOISE || mode == BrushMode.DISTORT || mode == BrushMode.SHARPEN || (mode == BrushMode.BLEND && !tip.bristles)
// (🌀 Mix in a tip's shape: the soft Mix, colours mixed like paint pixel by pixel. The bristle
// mix has its hairs for its shape.)

/** ... and one is chosen. */
val BrushSettings.shapeTipOn: Boolean get() = shaped && texture != null && takesShapeTip

const val SPRAY_SPREAD_MAX = 60

/** One stroke from finger down to up, on the active layer, in picture pixels. */
/** The wet bristles read the whole area under the brush, as they did (the debug build's check compares the two). */
@Volatile internal var bristlesReadArea = false

interface Stroke {
    fun moveTo(x: Float, y: Float, pressure: Float)
    /**
     * The moves so far shown (once a batch of touch points - a frame - not at each): the
     * strokes that lay a whole piece again at a time (💧 Watercolor, a blend mode's mix) do it
     * here. A touch event comes as several small moves (the steadying's curve pieces); laid
     * again at each, Watercolor took ~50 ms an event on a phone.
     */
    fun flush() {}
    fun end() {}
    /** The next point's touch time (ms) and picture px per screen px - for the steadying. */
    fun at(ms: Long, unit: Float) {}
}

/** 🎮 Whether a stroke on [layer] can be laid on the card: an impasto layer only where the card lights it too. */
internal fun cardFor(doc: PaintDoc, layer: PaintLayer): Boolean = !layer.impasto || doc.card?.lights(doc) == true

fun startStroke(
    doc: PaintDoc, layer: PaintLayer, s: BrushSettings, colour: Int, x: Float, y: Float, pressure: Float,
    // the finger's: picture px per screen px and the touch time (ms); null: an exact path (a
    // shape's outline - its corners where they are, as the desktop's)
    unit: Float? = null, timeMs: Long = -1,
): Stroke {
    // the stroke laid on [target]: the layer itself, or (blended) a buffer composited onto it
    // the colours the stroke picks from (the colour, jittered - see JitterPalette)
    val pal = JitterPalette(colour, s)
    // 🎨 paint load: this stroke's brush, dipped once (null: it never runs out)
    val res = Reservoir.of(s)
    fun paintOn(target: PaintLayer, sink: CardSink? = null): Stroke {
        val erase = s.mode == BrushMode.ERASE
        val tip = if (s.tip == BrushTip.TEXTURE) s.texture?.let { TipLibrary.load(java.io.File(it)) } else null
        // 🎮 on the card (see Card): the layer itself, plain paint (the relief's light and a
        // blend mode's mix read the bitmap as the stroke goes), one colour a dab
        // (*sink*: a blend mode's stroke on the card - its buffer there, see BlendStroke)
        fun card(): CardSink? =
            sink ?: if (target === layer && cardFor(doc, layer)) {
                // ⛰ on an impasto layer a Paint stroke pushes the paint it passes (Move): see GlPlough
                (if (layer.impasto && s.move > 0f && s.mode == BrushMode.PAINT && !erase) doc.card?.plough(doc, layer) else null)
                    ?: doc.card?.sink(doc, layer, erase)
            } else null
        return when {
            // (wet hairs read what is under them from the bitmap - which has the paint as it
            // was when the stroke began, not the stroke's own: as the desktop's wet hairs do)
            s.tip.bristles -> BristleStroke(doc, target, s, pal, erase, res = res, card = card())
            s.tip == BrushTip.SPRAY -> SprayStroke(doc, target, s, pal, erase, card())
            // (in a blend mode: into BlendStroke's buffer, not a layer of the picture)
            s.tip == BrushTip.WATER && !erase -> WaterStroke(doc, target, s, pal.next(), buffered = sink != null || target !== layer, blendSink = sink)
            // ✏ ✎ ✒ the dry media: on the card alone (as the desktop's) - where it does not show the
            // painting, in a blend mode's buffer, or erasing: the round brush
            s.tip.dry && !erase && sink == null && target === layer && cardFor(doc, layer) &&
                doc.card != null -> DryStroke.kindOf(s.tip).let { kind ->
                    doc.card?.dry(doc, layer, kind, pal.stroke, DryStroke.params(s, kind))?.let { DryStroke(doc, s, kind, res, it) }
                        ?: RoundStroke(doc, target, s, pal, erase, res, card())
                }
            tip != null -> TextureStroke(doc, target, s, pal, erase, tip, res = res, card = card())
            else -> RoundStroke(doc, target, s, pal, erase, res, card())
        }
    }
    fun mixCard(): CardSink? = if (cardFor(doc, layer)) doc.card?.sink(doc, layer, false) else null
    val made: Stroke = when {
        s.mode == BrushMode.NOISE -> NoiseStroke(doc, layer, s)
        s.mode == BrushMode.DISTORT -> DistortStroke(doc, layer, s)
        s.mode == BrushMode.SHARPEN -> SharpenStroke(doc, layer, s)
        s.mode == BrushMode.FAN -> FanStroke(doc, layer, s, pal)
        s.mode == BrushMode.WATER -> WaterBrush(doc, s)
        s.mode == BrushMode.SMUDGE -> SmudgeStroke(doc, layer, s, blend = false)
        // Mix by its tip: bristles drag the colours they pass hair by hair; a texture stamps
        // its shape in the colour mixed from under it; round (and the rest): the soft blender
        // (🎮 both on the card: what they pick up is read from the bitmap - the paint as it was
        // when the stroke began)
        s.mode == BrushMode.BLEND && s.tip.bristles ->
            BristleStroke(doc, layer, s, pal, erase = false, blender = true, card = mixCard())
        // (a texture tip - Texture mix, or a tip chosen as Mix's shape: the soft Mix in its shape,
        // which mixes like paint pixel by pixel. Its stamps laid in one colour mixed from a
        // wide average, over what was there, mixed like light: blue and yellow came out grey,
        // washed towards the canvas)
        s.mode == BrushMode.BLEND -> SmudgeStroke(doc, layer, s, blend = true)
        s.mode == BrushMode.SMEAR -> SmearStroke(doc, layer, s)
        s.mode == BrushMode.PUSH -> PushStroke(doc, layer, s)
        // 🔪 the palette knife: a blade swept flat (see KnifeStroke)
        s.mode == BrushMode.KNIFE -> KnifeStroke(doc, layer, s, colour, res)
        s.mode == BrushMode.PAINT && s.blend != PaintBlend.NORMAL -> BlendStroke(doc, layer, s, ::paintOn)
        else -> paintOn(layer)
    }
    // 💧 where paint goes down is wet from now (drying on): painting brushes and the knife
    // ⛰ ... and on an impasto layer it has thickness: Body, the build-up, Furrows, Heap
    val thick: Stroke = if (ThickStroke.wanted(layer, s)) ThickStroke(made, doc, layer, s, s.mode == BrushMode.KNIFE) else made
    val stroke: Stroke = if (s.mode == BrushMode.PAINT || s.mode == BrushMode.KNIFE || s.mode == BrushMode.FAN)
        WetRecord(thick, doc, s) else thick
    // Smoothing and Firmness, as the desktop's: the points and the pressure on their way in
    // (always: the curve through the touch points is laid even with Smoothing 0)
    if (unit == null) { stroke.moveTo(x, y, pressure); stroke.flush(); return stroke }
    // (where it paints told to the layer's screen tiles; Fan sweeps round its pivot: all of it)
    val steadied: Stroke = Steadied(if (s.mode == BrushMode.FAN) stroke else Damaging(stroke, layer, s), s)
    steadied.at(timeMs, unit)       // (before the first point: its filter state in screen px too)
    steadied.moveTo(x, y, pressure)
    steadied.flush()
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
    // the event's own time (ms; -1: none given) and picture px per screen px, from [at]
    private var timeMs = -1L
    private var unit = 1f
    // the last four steadied points (x, y, pressure) and how many came: the curve runs through them
    private val pts = ArrayList<FloatArray>(4)
    private var n = 0

    override fun at(ms: Long, unit: Float) { timeMs = ms; this.unit = if (unit > 0f) unit else 1f }

    override fun flush() = inner.flush()

    private fun curve(p: Float): Float {
        // (✍ the pen's own top first: what the hand's hardest press is counts as 1)
        val c = (p / s.penTop.coerceIn(0.2f, 1f)).coerceIn(0f, 1f)
        return if (s.firmness == 0) c else c.toDouble().pow(2.0.pow(s.firmness / 50.0)).toFloat()
    }

    override fun moveTo(x: Float, y: Float, pressure: Float) {
        val p = curve(pressure)
        lastX = x; lastY = y; lastP = p
        val (sx, sy) = smoothed(x, y)
        pts.add(floatArrayOf(sx, sy, p)); while (pts.size > 4) pts.removeAt(0)
        n++
        when {
            n == 1 -> inner.moveTo(sx, sy, p)
            n == 2 -> {}                    // (the curve to it needs the point after)
            else -> spline(if (pts.size >= 4) pts[pts.size - 4] else pts[pts.size - 3], pts[pts.size - 3], pts[pts.size - 2], pts[pts.size - 1])
        }
    }

    /** (x, y) through the 1€ filter, in screen px and the events' own seconds (the desktop's _smoothed). */
    private fun smoothed(x: Float, y: Float): Pair<Float, Float> {
        val sm = s.smoothing.coerceIn(0f, 1f)
        if (sm <= 0f) return x to y
        // touch points come in bursts (several a frame): timed by when they were made, not
        // when they are handled - handled-now gave the last of each burst a 4x step, a bump
        val now = if (timeMs >= 0) timeMs * 1_000_000L else System.nanoTime()
        val px = x / unit; val py = y / unit
        if (!started) {
            started = true
            fx = px; fy = py; t = now
            return x to y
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
        dx += ((px - fx) / dt - dx) * aD
        dy += ((py - fy) / dt - dy) * aD
        val a = alpha(minCutoff + beta * hypot(dx, dy))
        fx += (px - fx) * a
        fy += (py - fy) * a
        return fx * unit to fy * unit
    }

    /**
     * The centripetal Catmull-Rom curve from [b] to [c] ([a], [d] its neighbours) handed on in
     * pieces of ~3 screen px - the desktop's _spline: round where the finger went, not a chain
     * of straight bits with a corner at every touch point.
     */
    private fun spline(a: FloatArray, b: FloatArray, c: FloatArray, d: FloatArray) {
        val length = hypot(c[0] - b[0], c[1] - b[1]) / unit
        val k = kotlin.math.ceil(length / 3f).toInt().coerceIn(1, 32)
        if (k > 1) {
            fun knot(t: Float, p: FloatArray, q: FloatArray) = t + kotlin.math.sqrt(max(hypot(q[0] - p[0], q[1] - p[1]), 1e-4f))
            val t0 = 0f; val t1 = knot(t0, a, b); val t2 = knot(t1, b, c); val t3 = knot(t2, c, d)
            fun lerp(p0: Float, q0: Float, ta: Float, tb: Float, tt: Float) = p0 + (q0 - p0) * (tt - ta) / (tb - ta)
            for (i in 1 until k) {
                val tt = t1 + (t2 - t1) * i / k
                val o = FloatArray(2)
                for (ax in 0..1) {
                    val a1 = lerp(a[ax], b[ax], t0, t1, tt); val a2 = lerp(b[ax], c[ax], t1, t2, tt); val a3 = lerp(c[ax], d[ax], t2, t3, tt)
                    val b1 = lerp(a1, a2, t0, t2, tt); val b2 = lerp(a2, a3, t1, t3, tt)
                    o[ax] = lerp(b1, b2, t1, t2, tt)
                }
                inner.moveTo(o[0], o[1], b[2] + (c[2] - b[2]) * i / k)
            }
        }
        inner.moveTo(c[0], c[1], c[2])
    }

    override fun end() {
        if (n >= 2) {
            // the curve's last piece, then on to where the finger lifted (smoothing lags)
            val l = pts[pts.size - 1]
            spline(if (pts.size >= 3) pts[pts.size - 3] else pts[pts.size - 2], pts[pts.size - 2], l, l)
            if (hypot(lastX - l[0], lastY - l[1]) > 0.5f * unit) inner.moveTo(lastX, lastY, lastP)
        }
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
    // 🌀 Mix: no paint of its own - each stamp in the colour picked up from under the brush,
    // mixed into what it carries (as the round Mix), in the texture's shape
    private val blender: Boolean = false,
    private val res: Reservoir? = null,
    private val card: CardSink? = null,
) : Stroke {
    private val canvas = Canvas(layer.bitmap)
    private var cardColour = pal.stroke
    private var specked = false
    override fun flush() { card?.flush() }
    override fun end() { card?.end() }
    private var carried = 0
    private var loaded = false

    /** The colour under (cx, cy) - a 5 × 5 grid over the middle of the stamp, averaged. */
    private fun under(cx: Float, cy: Float, w: Float): Int {
        var r = 0; var g = 0; var b = 0; var n = 0
        val step = w * 0.15f
        for (j in -2..2) for (i in -2..2) {
            val x = (cx + i * step).roundToInt(); val y = (cy + j * step).roundToInt()
            if (x < 0 || y < 0 || x >= doc.width || y >= doc.height) continue
            val c = doc.readComposite(x, y, 1, 1)[0]
            r += (c shr 16) and 255; g += (c shr 8) and 255; b += c and 255; n++
        }
        if (n == 0) return carried
        return (0xFF shl 24) or ((r / n) shl 16) or ((g / n) shl 8) or (b / n)
    }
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
    private val plougher = if (blender) null else card?.takeIf { it.ploughs }?.let { Plougher(it, s.move) }   // ⛰

    override fun moveTo(x: Float, y: Float, pressure: Float) {
        val w = s.size * (0.5f + 0.5f * pressure)
        val h = w * tip.aspect
        val bmp = tip.level(max(w, h))
        // a flow that builds up to the opacity where the stamps overlap (about 1 / spacing deep);
        // spaced apart, each stamp has the opacity itself
        val flowExp = s.spacing.coerceIn(0.01f, 1f).toDouble()
        val strengthNow = if (blender) s.strength * pressure.coerceIn(0.3f, 1f)
            else s.opacity * (res?.factor(x, y, w, s.opacity) ?: 1f)
        paint.alpha = (255 * (1f - Math.pow((1f - strengthNow).toDouble(), flowExp).toFloat())).roundToInt().coerceIn(1, 255)
        spacer.walk(x, y) { dx, dy ->
            var moved = 0f
            if (!atX.isNaN()) {
                val step = hypot(dx - atX, dy - atY)
                moved = step
                if (step > 0f) {
                    dirX += ((dx - atX) / step - dirX) * 0.3f
                    dirY += ((dy - atY) / step - dirY) * 0.3f
                }
            }
            atX = dx; atY = dy
            // (Angle ±: each stamp turned off the way at random - the same picture laid at the
            // same turn stamp after stamp read as a repeating pattern)
            val deg = Math.toDegrees(atan2(dirY, dirX).toDouble()).toFloat() + jit.angle()
            // ⛰ the paint under it pushed by the tip's own shape, turned as it is laid
            plougher?.at(dx, dy, atan2(dirY, dirX), w, h, Plougher.tipSwatch(bmp), 0.5f * h)
            val k = jit.size()
            val cx = dx + jit.offX(w); val cy = dy + jit.offY
            if (blender) {
                val u = under(cx, cy, w * k)
                // takes up what it passes by the way gone (Pick-up, as the bristle mix: low - a long drag)
                // (💧 only wet paint is taken up)
                val take = (1f - exp(-(0.15f + 0.85f * s.wet) * moved / (0.5f * max(1f, s.size)))) *
                    doc.wet.wet(cx.roundToInt(), cy.roundToInt())
                carried = if (!loaded) u else if (s.pigment) Pigment.mix(carried, u, take) else lerpRgb(carried, u, take)
                loaded = true
                paint.colorFilter = PorterDuffColorFilter(carried, PorterDuff.Mode.SRC_IN)
            } else if (pal.particles && card != null) {
                // 🎮 every speck its own colour, on the card: the speckle read by the picture's pixel
                if (!specked) { card.speckle(pal.speckTile()); specked = true }
                card.dab(bmp, cx, cy, w * k, h * k, deg, 0xFFFFFF, paint.alpha / 255f)
                return@walk
            } else if (pal.particles) {
                // every speck of the tip its own colour, fixed to the picture
                paint.colorFilter = null
                drawSpeckled(canvas, bmp, cx, cy, w * k, h * k, deg, paint, speck ?: pal.speckShader(1f).also { speck = it })
                return@walk
            }
            if (card != null) {
                if (blender) cardColour = carried else if (pal.perDab) cardColour = pal.next()
                card.dab(bmp, cx, cy, w * k, h * k, deg, cardColour, paint.alpha / 255f)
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
    makeEngine: (PaintLayer, CardSink?) -> Stroke,
) : Stroke {
    // 🎮 on the card (gl/GlBlend): the buffer, what is under it and the mixing are textures there;
    // the brush's engine lays into the buffer through the sink (Watercolor: its wash, GlWash)
    private val card: CardSink? =
        if (cardFor(doc, layer)) doc.card?.blend(doc, layer, s.blend.ordinal) else null
    private val tiles by lazy { DragTiles(doc, layer, disp = false) }
    private val backdrop by lazy { tiles.work }        // under the stroke: the layers below, the layer's paint over them
    private val original by lazy { tiles.own }         // the layer's pixels before the stroke
    private val W = doc.width
    private val buffer by lazy { StrokeBuffer.get(doc.width, doc.height) }
    private val engine = if (card != null) makeEngine(layer, card) else makeEngine(PaintLayer("stroke", buffer), null)
    private var lastX = Float.NaN
    private var lastY = 0f
    private var px = IntArray(0)
    private var out = IntArray(0)
    // what the moves since the last flush reached (mixed in at the flush, once)
    private var px0 = Int.MAX_VALUE; private var py0 = Int.MAX_VALUE; private var px1 = -1; private var py1 = -1

    override fun moveTo(x: Float, y: Float, pressure: Float) {
        engine.moveTo(x, y, pressure)
        if (card != null) return
        val m = s.reach() * 1.3f + 4f
        val x0 = ((if (lastX.isNaN()) x else min(x, lastX)) - m).toInt().coerceIn(0, doc.width - 1)
        val y0 = ((if (lastX.isNaN()) y else min(y, lastY)) - m).toInt().coerceIn(0, doc.height - 1)
        val x1 = ((if (lastX.isNaN()) x else max(x, lastX)) + m).toInt().coerceIn(0, doc.width - 1)
        val y1 = ((if (lastX.isNaN()) y else max(y, lastY)) + m).toInt().coerceIn(0, doc.height - 1)
        lastX = x; lastY = y
        px0 = min(px0, x0); py0 = min(py0, y0); px1 = max(px1, x1); py1 = max(py1, y1)
    }

    override fun flush() {
        engine.flush()
        if (card != null) { card.flush(); doc.touched(); return }
        if (px1 < px0) return
        tiles.ensure(px0, py0, px1, py1)
        composite(px0, py0, px1 - px0 + 1, py1 - py0 + 1)
        px0 = Int.MAX_VALUE; py0 = Int.MAX_VALUE; px1 = -1; py1 = -1
        doc.touched()
    }

    override fun end() {
        if (card != null) { engine.end(); card.end(); doc.touched(); return }
        flush()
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
internal object StrokeBuffer {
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

/** The channel function of [mode] (0..1 in, 0..1 out). (Picked once for a box it was slower
 *  in the release build than [blendChannel]'s `when` - a lambda call per channel; kept for callers that want one.) */
internal fun blendFn(mode: PaintBlend): (Float, Float) -> Float = when (mode) {
    PaintBlend.NORMAL -> { _, s -> s }
    PaintBlend.MULTIPLY -> { b, s -> b * s }
    PaintBlend.SCREEN -> { b, s -> 1f - (1f - b) * (1f - s) }
    PaintBlend.OVERLAY -> { b, s -> if (b < 0.5f) 2f * b * s else 1f - 2f * (1f - b) * (1f - s) }
    PaintBlend.HARD_LIGHT -> { b, s -> if (s < 0.5f) 2f * b * s else 1f - 2f * (1f - b) * (1f - s) }
    PaintBlend.SOFT_LIGHT -> { b, s -> if (s <= 0.5f) b - (1f - 2f * s) * b * (1f - b)
        else b + (2f * s - 1f) * ((if (b <= 0.25f) ((16f * b - 12f) * b + 4f) * b else sqrt(b)) - b) }
    PaintBlend.DARKEN -> { b, s -> min(b, s) }
    PaintBlend.LIGHTEN -> { b, s -> max(b, s) }
    PaintBlend.DODGE -> { b, s -> if (s >= 1f) 1f else min(1f, b / (1f - s)) }
    PaintBlend.BURN -> { b, s -> if (s <= 0f) 0f else 1f - min(1f, (1f - b) / s) }
    PaintBlend.DIFFERENCE -> { b, s -> kotlin.math.abs(b - s) }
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
    private val res: Reservoir? = null,
    private val card: CardSink? = null,
) : Stroke {
    private val canvas = Canvas(layer.bitmap)
    private val paint = Paint(Paint.FILTER_BITMAP_FLAG or Paint.ANTI_ALIAS_FLAG).apply {
        colorFilter = pal.nextFilter()
        if (erase) xfermode = PorterDuffXfermode(PorterDuff.Mode.DST_OUT)
    }
    private var cardColour = pal.stroke
    private var specked = false
    override fun flush() { card?.flush() }
    override fun end() { card?.end() }
    private val jit = DabJitter(s)
    private var speck: android.graphics.BitmapShader? = null
    private val spacer = Spacer { max(0.5f, s.size * s.spacing * 0.85f) }
    private val rect = RectF()
    private val plougher = card?.takeIf { it.ploughs }?.let { Plougher(it, s.move) }     // ⛰ (see Plougher)

    override fun moveTo(x: Float, y: Float, pressure: Float) {
        val r = s.size * 0.5f * (0.5f + 0.5f * pressure)
        // Dabs overlap ~10 deep: a flow that builds up to the chosen opacity.
        // dabs overlap ~1 / spacing deep: a flow that builds up to the chosen opacity
        val flowExp = (s.spacing * 0.85f).coerceIn(0.01f, 1f).toDouble()
        val op = s.opacity * (res?.factor(x, y, 2 * r, s.opacity) ?: 1f)       // 🎨 paint load
        paint.alpha = (255 * (1f - Math.pow((1f - op).toDouble(), flowExp).toFloat())).roundToInt().coerceIn(1, 255)
        spacer.walk(x, y) { dx, dy ->
            plougher?.at(dx, dy, 0f, 2 * r, 2 * r, Plougher.disc, r)
            val rr = r * jit.size()
            val cx = dx + jit.offX(2 * r); val cy = dy + jit.offY
            if (pal.particles && card != null) {
                if (!specked) { card.speckle(pal.speckTile()); specked = true }
                card.dab(SoftDab.bitmap, cx, cy, 2 * rr, 2 * rr, 0f, 0xFFFFFF, paint.alpha / 255f)
                return@walk
            }
            if (pal.particles) {
                paint.colorFilter = null
                drawSpeckled(canvas, SoftDab.bitmap, cx, cy, 2 * rr, 2 * rr, 0f, paint, speck ?: pal.speckShader(1f).also { speck = it })
                return@walk
            }
            if (card != null) {
                if (pal.perDab) cardColour = pal.next()
                card.dab(SoftDab.bitmap, cx, cy, 2 * rr, 2 * rr, 0f, cardColour, paint.alpha / 255f)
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
    /** The next dab's turn off the stroke's way, degrees (the desktop's Angle ±). */
    fun angle(): Float = if (s.angleJitter <= 0f) 0f else (rng.nextFloat() * 2f - 1f) * s.angleJitter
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
    private val card: CardSink? = null,
) : Stroke {
    override fun flush() { card?.flush() }
    override fun end() { card?.end() }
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
            val sx = cx + ux * big; val sy = cy + uy * big
            // (🎮 a speck: a hair of no length - its round ends alone)
            if (card != null) card.line(sx, sy, sx, sy, 2f * rad, paint.color) else canvas.drawCircle(sx, sy, rad, paint)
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
    // 🌀 Mix: no paint of its own - each hair starts with the colour under it and drags what it
    // passes on (Wet: how fast it takes up new colour), so the colours streak into each other
    // hair by hair as a dry blender brush does, not blurred
    private val blender: Boolean = false,
    private val res: Reservoir? = null,
    private val card: CardSink? = null,
) : Stroke {
    override fun flush() { card?.flush() }
    override fun end() { release(); card?.end() }
    // 🛢 Oil: the hair brush with oil's hairs (brushes._oil_tip: 120, soft, 40 ‰, uneven by Streaks, Flat)
    private val oil = s.tip == BrushTip.OIL && !blender
    // 🟧 Flat brush (brushes._flat_tip): 160 fat hairs side by side in a rectangle, hardly ragged, hard-edged
    private val flatTip = s.tip == BrushTip.FLAT && !blender
    private val n = (if (flatTip) 160 else if (oil) 120 else s.hairs).coerceIn(4, 200)
    private val wetNow = if (flatTip) s.flatWet else if (oil) s.oilWet else s.wet
    private val dryAmt = if (flatTip) s.flatDry else s.dry
    private val u = FloatArray(n); private val v = FloatArray(n)
    private val thick = FloatArray(n); private val strength = FloatArray(n)
    private val contact = FloatArray(n); private val start = FloatArray(n)
    private val dry = FloatArray(n); private val lag = FloatArray(n)
    private val wet = FloatArray(n)
    private val dryFloor: Float
    // Dry (the desktop's Oil Dry, brushes.BristleStroke "starve"): the gaps are the brush's own.
    // Hairs thinner and uneven (clumps among single ones), starved in cells much longer than
    // wide - across the brush, along the stroke -, each hair skipping in short dashes of its
    // own, and every stroke reading the noise from its own place: no two alike, and a second
    // pass fills in. A brush run out of paint (Paint load) is drier still.
    private val dryOn = dryAmt > 0f && !blender
    private val bareTable = if (dryOn) FloatArray(64 * 64) else FloatArray(0)
    private val bareOwn = FloatArray(if (dryOn) n else 0)
    private var bareA = 0f; private var bareB = 0f
    private var bareK1 = 1f; private var bareK2 = 1f; private var bareK3 = 0.5f
    private var stampNo = 0

    // ⛰ the push (an impasto layer, Move, on the card): the hairs' swatch at each pressure step
    private val plougher = card?.takeIf { it.ploughs }?.let { Plougher(it, s.move) }
    private val feet: Array<Bitmap> by lazy {
        Plougher.bristles(u, v, contact, 0.5f * (thick.maxOrNull() ?: 0.02f) * 1.4f)
    }
    /** How far across the hairs that touch at each pressure step reach, a share of the spread. */
    private val halfAcross: FloatArray by lazy {
        FloatArray(9) { b ->
            val p = b / 8f
            var m = 0f
            for (i in 0 until n) if (contact[i] - 0.035f <= p) m = max(m, kotlin.math.abs(u[i]))
            (if (m > 0f) m else 0.15f) + 0.5f * (thick.maxOrNull() ?: 0.02f)
        }
    }

    private val posX = FloatArray(n); private val posY = FloatArray(n)
    private var placed = false
    private var travel = 0f
    private var atX = 0f; private var atY = 0f
    private var dirX = 1f; private var dirY = 0f

    // each hair's own colour (jittered per hair, or the stroke's colour for all)
    private val hairColour = IntArray(n) { pal.next() }
    // 🖌 Colour jitter "every speck": fine streaks inside every hair too, a pixel each (on the
    // card - as the desktop's; the CPU's hairs keep one colour a hair). Not for the blender (Mix:
    // no paint of its own) or an eraser.
    private val fineStreaks = card != null && pal.particles && !blender && !erase
    init { if (fineStreaks) card!!.streaks(pal.speckTile(), pal.mean) }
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
        val vary = if (flatTip) 0.04f + 0.6f * s.flatStreaks else if (oil) 0.10f + 0.5f * s.oilStreaks else 0.5f
        val ragged = if (flatTip) 0.05f else if (oil) 0.15f else 0.4f
        val flat = if (flatTip) 0.97f else if (oil) s.oilFlat.coerceIn(0f, 0.97f) else 0.35f
        val hairW = if (oil || flatTip) 0.04f else s.hairWidth
        val rng = Random(7919 + 17)
        val golden = (PI * (3.0 - sqrt(5.0))).toFloat()
        for (i in 0 until n) {
            val f = (i + 0.5f) / n
            val rad = sqrt(f) * (1f + vary * 0.25f * (rng.nextFloat() - 0.5f))
            val turn = (i + 0.5f) * golden + vary * 0.6f * (rng.nextFloat() - 0.5f)
            u[i] = 0.5f * rad * cos(turn)
            v[i] = 0.5f * rad * sin(turn) * (1f - flat)
            if (flatTip) {
                // the hairs in a rectangle: evenly across the whole width, as thick as Thickness along it
                u[i] = f - 0.5f + (rng.nextFloat() - 0.5f) * vary / n
                v[i] = (rng.nextFloat() - 0.5f) * s.flatWidth.coerceIn(0.05f, 1f)
            }
            val reach = if (flatTip) min(1f, kotlin.math.abs(u[i]) * 2f) else min(1f, hypot(u[i], v[i] / max(1e-3f, 1f - flat)) * 2f)
            thick[i] = hairW * (1f + vary * 0.9f * (rng.nextFloat() - 0.5f))
            strength[i] = 1f - vary * 0.5f * rng.nextFloat()
            // (🟧 a flat brush: its whole width down at a moderate press)
            contact[i] = ((0.03f + 0.72f * Math.pow(reach.toDouble(), 1.4).toFloat()) * (if (flatTip) 0.45f else 1f) +
                ragged * 0.25f * (rng.nextFloat() - 0.4f)).coerceIn(0f, 0.95f)
            start[i] = ragged * 0.6f * rng.nextFloat()
            dry[i] = (10f + 45f * rng.nextFloat()) * (1.7f - ragged)
            lag[i] = 0.35f + 0.45f * rng.nextFloat()
            wet[i] = (if (blender) 0.15f + 0.85f * s.wet else wetNow) * (0.45f + 0.55f * rng.nextFloat())
        }
        dryFloor = 1f - 0.85f * ragged
        if (dryOn) {
            // (after the hairs: the same brush as without Dry, only starved)
            for (i in bareTable.indices) bareTable[i] = rng.nextFloat()
            for (i in 0 until n) {
                bareOwn[i] = rng.nextFloat() * 64f
                val r = rng.nextFloat()
                // (uneven only: the phone's hairs are thin lines already - thinned as the
                // desktop's packed ones are, nothing was left of the stroke)
                thick[i] *= (1f - 0.3f * dryAmt) * (1f + dryAmt * (1.4f * r * r * r - 0.2f))
            }
        }
    }

    /** The starve noise at ([x], [y]) cells: 0..1, smooth, wrapping. */
    private fun bare(x: Float, y: Float): Float {
        val x0 = kotlin.math.floor(x); val y0 = kotlin.math.floor(y)
        var fx = x - x0; var fy = y - y0
        fx = fx * fx * (3f - 2f * fx); fy = fy * fy * (3f - 2f * fy)
        val xi = x0.toInt() and 63; val yi = y0.toInt() and 63
        val xj = (xi + 1) and 63; val yj = (yi + 1) and 63
        val t = bareTable
        return (t[yi * 64 + xi] * (1f - fx) + t[yi * 64 + xj] * fx) * (1f - fy) +
            (t[yj * 64 + xi] * (1f - fx) + t[yj * 64 + xj] * fx) * fy
    }

    private fun frac(v: Float): Float { val a = kotlin.math.abs(v); return a - kotlin.math.floor(a) }

    private fun smooth(e0: Float, e1: Float, x: Float): Float {
        val t = ((x - e0) / (e1 - e0)).coerceIn(0f, 1f)
        return t * t * (3f - 2f * t)
    }

    // The stroke's ends (the desktop's StampTrail._turn_to / _held and the bundle's splay):
    // the first stamp is held until the pen has really gone somewhere, so the hairs are set
    // down facing the way the stroke goes (they were set down facing right, then swung);
    // the way it goes is the sum of the steps gone lately, so a pen settling or lifting - a
    // px or two this way and that - does not spin the brush; and the bundle opens and closes
    // along the way gone, not on the spot (pressure changing while the pen hardly moves ran
    // every hair sideways: a lattice at both ends).
    private var held: FloatArray? = null
    private var accX = 0f; private var accY = 0f
    private var spreadNow = -1f
    private val turnLen = max(s.size / 12f, 3f)

    override fun moveTo(x: Float, y: Float, pressure: Float) {
        spacer.walk(x, y) { sx, sy -> feed(sx, sy, pressure) }
        doc.touched()
    }

    private fun feed(x: Float, y: Float, pressure: Float) {
        if (!placed) {
            val h = held
            if (h == null) { held = floatArrayOf(x, y, pressure); return }
            val dx = x - h[0]; val dy = y - h[1]
            val d = hypot(dx, dy)
            if (d < turnLen) return             // (not gone anywhere yet: still held)
            dirX = dx / d; dirY = dy / d
            held = null
            stamp(h[0], h[1], h[2])
        }
        stamp(x, y, pressure)
    }

    /** The first stamp still held (a tap, a stroke of a px or two): laid as far as it got. */
    private fun release() {
        val h = held ?: return
        held = null
        stamp(h[0], h[1], h[2])
    }

    private fun stamp(x: Float, y: Float, pressure: Float) {
        val size = s.size
        val step = if (placed) hypot(x - atX, y - atY) else 0f
        if (placed && step > 0f) {
            // the brush turns with the way it moves (a finger has no tilt), smoothed - as an
            // axis, not a heading: going back the way it came the bundle is dragged the other
            // way, it does not turn round. (It started facing right, so a stroke from right to
            // left - and every reversal - swung all the hairs through half a turn: a round
            // loop of paint where the stroke began.)
            val fade = kotlin.math.exp(-step / turnLen)
            accX = accX * fade + (x - atX); accY = accY * fade + (y - atY)
            val al = hypot(accX, accY)
            if (al > 0.6f * turnLen) {
                val k = 0.25f
                var mx = accX / al; var my = accY / al
                if (mx * dirX + my * dirY < 0f) { mx = -mx; my = -my }
                dirX += (mx - dirX) * k
                dirY += (my - dirY) * k
                val l = hypot(dirX, dirY).coerceAtLeast(1e-4f)
                dirX /= l; dirY /= l
            }
        }
        travel += step
        atX = x; atY = y
        val ang = atan2(dirY, dirX)
        val ax = -sin(ang); val ay = cos(ang)      // across the brush
        val fx = ay; val fy = -ax                  // along it
        val spreadTo = size * (0.42f + 0.58f * pressure.coerceIn(0f, 1f))
        // (opens 3 px a px gone, closes 0.6 - as the desktop's)
        spreadNow = when {
            spreadNow < 0f -> spreadTo
            spreadTo > spreadNow -> min(spreadTo, spreadNow + 3f * step)
            else -> max(spreadTo, spreadNow - 0.6f * step)
        }
        val spread = spreadNow
        val loaded = if (blender) 1f else res?.factor(x, y, size, s.opacity) ?: 1f      // 🎨 paint load
        plougher?.let { pl ->
            // ⛰ the paint under it pushed by its hairs that touch now (their swatch, see Plougher)
            val b = (pressure.coerceIn(0f, 1f) * 8f).roundToInt()
            val span = Plougher.SPAN * spread
            pl.at(x, y, ang, span, span, feet[b], spread * halfAcross[b])
        }

        stampNo++
        if (!placed && dryOn) {
            // every stroke its own places, and its own kind: how broad and long the bare
            // streaks are and how much of the brush is bare
            bareA = frac(sin(x * 12.9898f + y * 78.233f) * 43758.547f) * 64f
            bareB = frac(sin(x * 39.3468f + y * 11.135f) * 24634.635f) * 64f
            bareK1 = 0.6f + 0.9f * bareA / 64f; bareK2 = 0.5f + 1.1f * bareB / 64f
            bareK3 = ((bareA * 7f + bareB * 3f) % 64f) / 64f
        }
        if (!placed) {
            for (i in 0 until n) {
                posX[i] = x + (ax * u[i] + fx * v[i]) * spread
                posY[i] = y + (ay * u[i] + fy * v[i]) * spread
            }
            placed = true
            if (blender) {
                // loaded with what is under each hair
                val at = sampleUnder()
                for (i in 0 until n) {
                    val c = at(posX[i], posY[i])
                    carryR[i] = ((c shr 16) and 255).toFloat(); carryG[i] = ((c shr 8) and 255).toFloat(); carryB[i] = (c and 255).toFloat()
                }
            }
            return
        }
        // Wet: what is under each hair where it comes to - all of them read before any is
        // drawn (a hair does not pick up what its neighbour laid in this same step)
        val under: IntArray? = if (wetNow > 0f || blender) {
            val at = sampleUnder()
            IntArray(n) { i ->
                val tx = x + (ax * u[i] + fx * v[i]) * spread
                val ty = y + (ay * u[i] + fy * v[i]) * spread
                at(posX[i] + (tx - posX[i]) * lag[i], posY[i] + (ty - posY[i]) * lag[i])
            }
        } else null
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
            var alpha = ((if (blender) s.strength else s.opacity) * strength[i] * touch * started * ink * loaded).coerceIn(0f, 1f)
            if (dryOn && alpha > 0f) {
                val way = travel / size + bareB
                val across = u[i] + 0.5f
                var b = 0.34f * bare(across * 9f * bareK1 + bareA, way * 0.8f * bareK2) +
                    0.30f * bare(across * 31f * bareK2 + bareA, way * 2.6f * bareK1) +
                    0.36f * bare(kotlin.math.floor(bareOwn[i] * 7f), way * 5f + bareOwn[i]) + 0.16f * (bareK3 - 0.5f)
                b = smooth(0.40f, 0.62f, b)
                alpha *= 1f - 0.95f * min(1f, 1.5f * dryAmt) * b
                // ... and broken finely: the less paint a hair still has here (against the
                // stroke's own strength), the more of its steps skip - specks, not a tint
                val rel = (alpha / max(0.02f, s.opacity)).coerceIn(0f, 1f)
                // (half as often as the desktop's specks: a step here is a dash 6 % of the brush long)
                val need = 0.5f * (dryAmt * (0.95f - 0.80f * rel) - 0.05f)
                if (need > 0f && frac(sin(i * 12.9898f + stampNo * 78.233f + bareA) * 43758.547f) < need) continue
                alpha = (s.opacity * Math.pow(rel.toDouble(), 1.0 - 0.85 * dryAmt).toFloat()).coerceIn(0f, 1f)
            }
            var width = thick[i] * size
            if (width < 0.8f) { alpha *= width / 0.8f; width = 0.8f }   // thinner than a pixel: fainter
            if (alpha <= 0.004f) continue

            if (under != null) {
                // Wet: the hair takes up what it passes, and is topped up with the brush colour
                val c = under[i]
                // (💧 only wet paint is taken up)
                val kk = (1f - exp(-wet[i] * step / (0.5f * size))) * doc.wet.wet(nx.roundToInt(), ny.roundToInt())
                if (blender && s.pigment) {
                    // 🌀 like paint: a hair with blue on it taking up yellow goes green, not grey
                    val m = Pigment.mix(carried(i), c, kk)
                    carryR[i] = ((m shr 16) and 255).toFloat(); carryG[i] = ((m shr 8) and 255).toFloat(); carryB[i] = (m and 255).toFloat()
                } else {
                    carryR[i] += (((c shr 16) and 255) - carryR[i]) * kk
                    carryG[i] += (((c shr 8) and 255) - carryG[i]) * kk
                    carryB[i] += ((c and 255) - carryB[i]) * kk
                }
                val reload = if (blender) 0f else (1f - wet[i]) * (1f - exp(-step / (0.8f * size)))
                carryR[i] += (baseR[i] - carryR[i]) * reload
                carryG[i] += (baseG[i] - carryG[i]) * reload
                carryB[i] += (baseB[i] - carryB[i]) * reload
            }
            paint.strokeWidth = width
            paint.color = ((alpha * 255).roundToInt() shl 24) or
                (carryR[i].roundToInt().coerceIn(0, 255) shl 16) or
                (carryG[i].roundToInt().coerceIn(0, 255) shl 8) or
                carryB[i].roundToInt().coerceIn(0, 255)
            if (blender && s.pigment && under != null) {
                // 🌀 ... and worked into the paint under it like paint: the hair is laid over it at
                // its alpha (mixing like light), so its colour is the one that, laid so, gives the
                // paint mix of the two. (Laid as it carried it, blue over yellow read grey.)
                val cu = under[i]
                val p = Pigment.mix(cu, carried(i), alpha)
                fun ch(sh: Int): Int {
                    val u = (cu shr sh) and 255
                    return (u + (((p shr sh) and 255) - u) / alpha).roundToInt().coerceIn(0, 255)
                }
                paint.color = ((alpha * 255).roundToInt() shl 24) or (ch(16) shl 16) or (ch(8) shl 8) or ch(0)
            }
            if (card != null) {
                if (fineStreaks) card.lineFine(px, py, nx, ny, width, paint.color, i)
                else card.line(px, py, nx, ny, width, paint.color)
            } else canvas.drawLine(px, py, nx, ny, paint)
        }
    }

    /** Hair [i]'s carried colour (opaque ARGB). */
    private fun carried(i: Int): Int = (0xFF shl 24) or (carryR[i].roundToInt().coerceIn(0, 255) shl 16) or
        (carryG[i].roundToInt().coerceIn(0, 255) shl 8) or carryB[i].roundToInt().coerceIn(0, 255)

    /** What is under the brush now (the picture and the layers), for the wet hairs. */
    private fun sampleUnder(): (Float, Float) -> Int {
        val r = (s.size * 0.7f).roundToInt() + 2
        val x0 = (atX.roundToInt() - r).coerceIn(0, doc.width - 1)
        val y0 = (atY.roundToInt() - r).coerceIn(0, doc.height - 1)
        val x1 = (atX.roundToInt() + r).coerceIn(0, doc.width - 1)
        val y1 = (atY.roundToInt() + r).coerceIn(0, doc.height - 1)
        val w = x1 - x0 + 1; val h = y1 - y0 + 1
        if (bristlesReadArea) {
            val px = doc.readComposite(x0, y0, w, h)
            return { x, y ->
                val ix = (x.roundToInt() - x0).coerceIn(0, w - 1)
                val iy = (y.roundToInt() - y0).coerceIn(0, h - 1)
                px[iy * w + ix]
            }
        }
        // Only the points asked about (one a hair), each put together on its own. The whole
        // square round the brush was read and put together - every layer, every pixel, 80 000
        // of them at 200 px - at every step, for 48 points: 23 ms a touch event at 60 px on a
        // phone, 73 ms at 200.
        return { x, y ->
            doc.compositeAt((x.roundToInt() - x0).coerceIn(0, w - 1) + x0, (y.roundToInt() - y0).coerceIn(0, h - 1) + y0)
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
    // a library tip as its shape (ShapeTip), turned with the stroke - else its own soft round one
    // (🌀 Texture mix: its texture tip)
    private val shapeTip = ShapeTip.of(s) ?: if (blend && s.tip == BrushTip.TEXTURE)
        s.texture?.let { TipLibrary.load(java.io.File(it)) }?.let { ShapeTip(it, s.size) } else null
    private val heading = Heading()
    private var maskTurn = -1
    // (the patch arrays grow with r²: ~14 MB at 300)
    private val r = (shapeTip?.reach ?: (s.size * 0.5f)).roundToInt().coerceIn(2, 300)
    private val d = 2 * r + 1
    private val carR = FloatArray(d * d); private val carG = FloatArray(d * d); private val carB = FloatArray(d * d)
    private var loaded = false
    private val mask = FloatArray(d * d).also { m ->
        if (shapeTip == null) for (j in 0 until d) for (i in 0 until d) {
            val dist = hypot((i - r).toFloat(), (j - r).toFloat()) / r
            m[j * d + i] = if (dist >= 1f) 0f else (1f - dist * dist).let { it * it }
        }
    }

    /** The shape tip's mask turned to the heading (made again only when it turns a step on). */
    private fun turnMask() {
        val tip = shapeTip ?: return
        val b = heading.bucket(TURNS)
        if (b == maskTurn) return
        maskTurn = b
        val (c, sn) = heading.angleOf(b, TURNS)
        for (j in 0 until d) for (i in 0 until d) mask[j * d + i] = tip.at((i - r).toFloat(), (j - r).toFloat(), c, sn)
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

    // 🎮 on the card (gl/GlSmudge): its own round brush, or a library tip as its shape
    private val card: CardSmudge? =
        if (cardFor(doc, layer)) doc.card?.smudge(doc, layer, r, blend, s.pigment, s.strength,
            shapeTip?.bitmap, shapeTip?.w ?: 0f, shapeTip?.h ?: 0f) else null
    override fun flush() { card?.flush() }
    override fun end() { card?.end() }

    override fun moveTo(x: Float, y: Float, pressure: Float) {
        if (card != null) {
            spacer.walk(x, y) { cx, cy ->
                heading.update(cx, cy)
                // (a shape tip turns in the steps the CPU's mask is made again at)
                val (hc, hs) = if (shapeTip != null) heading.angleOf(heading.bucket(TURNS), TURNS) else (1f to 0f)
                card.dab(cx.roundToInt(), cy.roundToInt(), s.strength * pressure.coerceIn(0.3f, 1f), hc, hs)
            }
            doc.touched()
            return
        }
        val fx = if (segX.isNaN()) x else segX; val fy = if (segX.isNaN()) y else segY
        val m = r + 3f
        tiles.ensure((min(fx, x) - m).toInt(), (min(fy, y) - m).toInt(), (max(fx, x) + m).toInt(), (max(fy, y) + m).toInt())
        segX = x; segY = y
        spacer.walk(x, y) { cx, cy ->
            heading.update(cx, cy); turnMask()
            dab(cx.roundToInt(), cy.roundToInt(), pressure)
        }
        dirty.flush()
    }

    private fun dab(cx: Int, cy: Int, pressure: Float) {
        val x0 = max(0, cx - r); val y0 = max(0, cy - r)
        val x1 = min(W - 1, cx + r); val y1 = min(H - 1, cy + r)
        if (x1 < x0 || y1 < y0) return
        val w = x1 - x0 + 1; val h = y1 - y0 + 1
        val k0 = s.strength * pressure.coerceIn(0.3f, 1f)
        // 💧 drying: dry paint is neither moved nor taken up (null: all of it wet)
        val wetMap = if (RealPaint.dryS > 0) doc.wet else null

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
                    val m = mask[mrow + i] * kk * (wetMap?.wet(x0 + i, y0 + j) ?: 1f)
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
                    val m = mask[mi] * (wetMap?.wet(x0 + i, y0 + j) ?: 1f)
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

/** [a] towards [b] by [t], channel by channel (opaque). */
private fun lerpRgb(a: Int, b: Int, t: Float): Int {
    fun ch(sh: Int): Int { val x = (a shr sh) and 255; val y = (b shr sh) and 255; return (x + (y - x) * t + 0.5f).toInt().coerceIn(0, 255) }
    return (0xFF shl 24) or (ch(16) shl 16) or (ch(8) shl 8) or ch(0)
}

/**
 * 💧 Where a painting stroke goes, wet from now (drying on): its way, the brush's reach round
 * it. 💦 On a wet canvas the stroke then bleeds into it when the finger lifts (see Bleed).
 */
/**
 * Water alone (the desktop's Water mode, here by the phone's means): it lays no paint. Where it
 * passes the paint is wet again (the drying clock: Smudge, Mix and wet hairs move it once more)
 * and, when the finger lifts, runs: its edges soften and its colours flow into each other
 * (Bleed.soften) - how much by its Wetness (the Strength knob). Only under the water; the
 * active layer's. (The wet canvas's halo, lifted to carry a thin stroke's colour out, flooded
 * everything between the strokes when laid over paint that is already there.)
 */
private class WaterBrush(private val doc: PaintDoc, private val s: BrushSettings) : Stroke {
    private val r = s.reach() * 0.5f
    private var x0 = Float.MAX_VALUE; private var y0 = Float.MAX_VALUE
    private var x1 = -Float.MAX_VALUE; private var y1 = -Float.MAX_VALUE
    private var path = FloatArray(256)
    private var pathN = 0
    override fun moveTo(x: Float, y: Float, pressure: Float) {
        doc.wet.record(x, y, r)
        x0 = min(x0, x - r); y0 = min(y0, y - r); x1 = max(x1, x + r); y1 = max(y1, y + r)
        if (2 * pathN + 2 > path.size) path = path.copyOf(path.size * 2)
        path[2 * pathN] = x; path[2 * pathN + 1] = y; pathN++
    }
    override fun end() {
        if (x1 < x0) return
        doc.activeLayer?.let { l ->
            // (🎮 on the card where it shows the painting - gl/GlWater -, else here)
            val onCard = cardFor(doc, l) && doc.card?.soften(doc, l, path, pathN, r, s.size, s.strength) == true
            if (!onCard) Bleed.soften(l, x0, y0, x1, y1, s.size, path, pathN, r, s.strength)
            doc.touched()
        }
    }
}

private class WetRecord(private val inner: Stroke, private val doc: PaintDoc, private val s: BrushSettings) : Stroke {
    private val r = s.reach() * 0.55f
    private var x0 = Float.MAX_VALUE; private var y0 = Float.MAX_VALUE
    private var x1 = -Float.MAX_VALUE; private var y1 = -Float.MAX_VALUE
    // its way (picture px), for 💦 the bleed: only this stroke's paint spreads
    private var path = FloatArray(256)
    private var pathN = 0
    override fun moveTo(x: Float, y: Float, pressure: Float) {
        inner.moveTo(x, y, pressure)
        if (RealPaint.dryS > 0) doc.wet.record(x, y, r)
        x0 = min(x0, x - r); y0 = min(y0, y - r); x1 = max(x1, x + r); y1 = max(y1, y + r)
        if (RealPaint.wetCanvas) {
            if (2 * pathN + 2 > path.size) path = path.copyOf(path.size * 2)
            path[2 * pathN] = x; path[2 * pathN + 1] = y; pathN++
        }
    }
    override fun end() {
        inner.end()
        if (RealPaint.wetCanvas && s.mode != BrushMode.FAN && x1 >= x0) doc.activeLayer?.let { l ->
            Bleed.apply(l, x0, y0, x1, y1, s.size, path, pathN, r * 1.15f)
            doc.touched()
        }
    }
    override fun at(ms: Long, unit: Float) = inner.at(ms, unit)
    override fun flush() = inner.flush()
}
