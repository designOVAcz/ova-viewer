package com.ovaviewer.app.ui

import com.ovaviewer.app.paint.PaintTool
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.material3.FilterChip
import androidx.compose.material.icons.filled.Straighten
import androidx.compose.material.icons.filled.FormatColorFill
import androidx.compose.material.icons.filled.Brush
import androidx.compose.material.icons.filled.Gesture
import androidx.compose.material.icons.filled.OpenWith
import androidx.compose.material.icons.filled.RadioButtonUnchecked
import androidx.compose.material.icons.filled.CropSquare
import androidx.compose.material.icons.filled.ShowChart
import androidx.compose.ui.layout.ContentScale
import androidx.compose.material.icons.filled.CreateNewFolder
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Add
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.Image
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Colorize
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.FilterQuality
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.ovaviewer.app.paint.BrushMode
import com.ovaviewer.app.paint.BrushSettings
import com.ovaviewer.app.paint.BrushTip
import com.ovaviewer.app.paint.PaintBlend
import com.ovaviewer.app.paint.TipLibrary
import com.ovaviewer.app.paint.shapeTipOn
import com.ovaviewer.app.paint.takesShapeTip
import kotlin.math.roundToInt
import kotlin.math.sqrt

// The desktop's knob colours (widgets/scrub_knob.py)
private val FACE = Color(74, 77, 81)
private val FACE_HOT = Color(92, 96, 101)
private val RIM = Color(255, 255, 255, 40)
private val TITLE = Color(185, 190, 195)
private val VALUE = Color(240, 242, 244)
private val ARROW = Color(200, 204, 208)

/**
 * A round knob (the desktop's ScrubKnob, HeavyPaint's way): drag sideways (or up / down) to
 * scrub its value; the ‹ › either side step it. [onScrub] gets the drag in dp, so the same
 * finger travel does the same on any screen.
 */
@Composable
fun ScrubKnob(
    title: String,
    value: String,
    onScrub: (Float) -> Unit,
    @Suppress("UNUSED_PARAMETER") onStep: (Int) -> Unit = {},
    onActive: (Boolean) -> Unit = {},
    diameter: Dp = 40.dp,
    onTap: (() -> Unit)? = null,
    onHold: (() -> Unit)? = null,
    face: @Composable (() -> Unit)? = null,
) {
    val hold by rememberUpdatedState(onHold)
    var dragging by remember { mutableStateOf(false) }
    val scrub by rememberUpdatedState(onScrub)
    val active by rememberUpdatedState(onActive)
    val tap by rememberUpdatedState(onTap)
    val density = LocalDensity.current.density
    // (the ‹ › arrows each side are gone: drag, tap and hold do it, and the room went to a sixth knob)
    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(horizontal = 3.dp)) {
        Box(
            Modifier
                .size(diameter)
                .clip(CircleShape)
                .background(if (dragging) FACE_HOT else FACE)
                .border(1.dp, RIM, CircleShape)
                .pointerInput(Unit) {
                    awaitEachGesture {
                        val d = awaitFirstDown()
                        var last = d.position
                        var travel = 0f
                        d.consume()
                        dragging = true
                        active(true)
                        var held = false
                        while (true) {
                            // held still a moment: show all the options (no scrubbing)
                            val e = if (!held && hold != null && travel / density < 6f) {
                                val waited = android.os.SystemClock.uptimeMillis() - d.uptimeMillis
                                withTimeoutOrNull(maxOf(1L, 420L - waited)) { awaitPointerEvent() }
                            } else awaitPointerEvent()
                            if (e == null) { held = true; hold?.invoke(); continue }
                            if (!held) e.changes.forEach {
                                if (it.pressed) {
                                    val delta = it.position - last
                                    last = it.position
                                    travel += delta.getDistance()
                                    // right or up: more
                                    scrub((delta.x - delta.y) / density)
                                }
                            }
                            e.changes.forEach { it.consume() }
                            if (e.changes.none { it.pressed }) break
                        }
                        dragging = false
                        active(false)
                        // hardly moved: a tap
                        if (!held && travel / density < 6f) tap?.invoke()
                    }
                },
            contentAlignment = Alignment.Center,
        ) {
            if (face != null) face()
            else Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Text(title, fontSize = 7.sp, lineHeight = 8.sp, color = TITLE, maxLines = 1)
                Text(value, fontSize = if (value.length > 4) 9.sp else 12.sp, lineHeight = 13.sp, fontWeight = FontWeight.SemiBold, color = VALUE, maxLines = 1)
            }
        }
    }
}

@Composable
private fun Arrow(text: String, height: Dp, onClick: () -> Unit) {
    Box(
        Modifier
            .size(width = 14.dp, height = height)
            .clip(RoundedCornerShape(6.dp))
            .clickable(onClick = onClick),
        contentAlignment = Alignment.Center,
    ) {
        Text(text, fontSize = 15.sp, color = ARROW)
    }
}

/** The brush types the Type knob steps through. */
private data class BrushType(val label: String, val tip: BrushTip, val mode: BrushMode)

private val TYPES = listOf(
    BrushType("Bristle", BrushTip.BRISTLES, BrushMode.PAINT),
    BrushType("Oil", BrushTip.OIL, BrushMode.PAINT),          // 🛢 the desktop's Oil paint
    BrushType("Flat", BrushTip.FLAT, BrushMode.PAINT),        // 🟧 the desktop's Flat brush
    BrushType("Round", BrushTip.ROUND, BrushMode.PAINT),
    BrushType("Texture", BrushTip.TEXTURE, BrushMode.PAINT),
    BrushType("Spray", BrushTip.SPRAY, BrushMode.PAINT),
    BrushType("Watercolor", BrushTip.WATER, BrushMode.PAINT),
    BrushType("Charcoal", BrushTip.CHARCOAL, BrushMode.PAINT),
    BrushType("Pencil", BrushTip.PENCIL, BrushMode.PAINT),
    BrushType("Ink", BrushTip.INK, BrushMode.PAINT),
    BrushType("Knife", BrushTip.ROUND, BrushMode.KNIFE),     // 🔪 the palette knife
    BrushType("Smudge", BrushTip.ROUND, BrushMode.SMUDGE),
    BrushType("Mix", BrushTip.ROUND, BrushMode.BLEND),
    // 🌀 Mix by the tip: hairs streak the colours into each other; a texture stamps its shape
    BrushType("Bristle mix", BrushTip.BRISTLES, BrushMode.BLEND),
    BrushType("Texture mix", BrushTip.TEXTURE, BrushMode.BLEND),
    BrushType("Smear", BrushTip.ROUND, BrushMode.SMEAR),
    BrushType("Push", BrushTip.ROUND, BrushMode.PUSH),
    BrushType("Erase", BrushTip.ROUND, BrushMode.ERASE),
    BrushType("Noise", BrushTip.ROUND, BrushMode.NOISE),
    BrushType("Distort", BrushTip.ROUND, BrushMode.DISTORT),
    BrushType("Sharpen", BrushTip.ROUND, BrushMode.SHARPEN),
    BrushType("Fan", BrushTip.ROUND, BrushMode.FAN),
    BrushType("Water", BrushTip.ROUND, BrushMode.WATER),      // water alone: re-wets and bleeds
)

private fun typeIndex(b: BrushSettings): Int =
    // the type of this mode and tip, else of the mode (smudge with a bristle tip: Smudge)
    TYPES.indexOfFirst { it.mode == b.mode && it.tip == b.tip }.takeIf { it >= 0 }
        ?: TYPES.indexOfFirst { it.mode == b.mode }.coerceAtLeast(0)

/** ⭐ The type's feature when it is one the free app may not have (see Tier). */
private fun BrushType.feature(): com.ovaviewer.app.Feature? = when {
    tip == BrushTip.WATER -> com.ovaviewer.app.Feature.WATERCOLOR
    tip == BrushTip.TEXTURE -> com.ovaviewer.app.Feature.TEXTURE_TIPS
    mode == BrushMode.KNIFE -> com.ovaviewer.app.Feature.KNIFE
    mode == BrushMode.SMEAR -> com.ovaviewer.app.Feature.SMEAR
    mode == BrushMode.PUSH -> com.ovaviewer.app.Feature.PUSH
    mode == BrushMode.NOISE -> com.ovaviewer.app.Feature.NOISE
    mode == BrushMode.DISTORT -> com.ovaviewer.app.Feature.DISTORT
    mode == BrushMode.SHARPEN -> com.ovaviewer.app.Feature.SHARPEN
    mode == BrushMode.FAN -> com.ovaviewer.app.Feature.FAN
    else -> null
}

/** A type chosen; Texture takes the first tip in the library if none is chosen yet. */
private fun withType(vm: ViewerViewModel, t: BrushType): BrushSettings {
    t.feature()?.let { if (!vm.allow(it)) return vm.brush }
    val tex = if (t.tip == BrushTip.TEXTURE) vm.brush.texture ?: vm.tipFiles.firstOrNull()?.path else vm.brush.texture
    // a brush chosen: painting with it, freehand (a line / shape tool left on kept drawing lines)
    vm.paintTool = PaintTool.FREEHAND
    return vm.brushSwitched(vm.brush.copy(tip = t.tip, mode = t.mode, texture = tex))
}

// Size: 2..1000 px on a cubed curve (as fine as the old 300 px squared one at the small end;
// 300 px at two thirds of the way)
const val SIZE_MAX = 1000f
private fun sizeOf(v: Float) = 2f + (SIZE_MAX - 2f) * v * v * v
private fun sliderOf(size: Float) = Math.cbrt((((size - 2f) / (SIZE_MAX - 2f)).coerceIn(0f, 1f)).toDouble()).toFloat()

/**
 * The paint bar: a small floating strip with three knobs - Size, Type (bristle, round,
 * smudge, blend, erase) and Colour (opens the colour box). Drag it anywhere by its grip (or
 * any part between the knobs); it stays where it is put.
 */
@Composable
fun PaintBar(
    vm: ViewerViewModel,
    colourOpen: Boolean,
    onColour: () -> Unit,
    onSizePreview: (Boolean) -> Unit,
    onTips: () -> Unit,
    onOptions: (KnobOptions) -> Unit = {},
    modifier: Modifier = Modifier,
) {
    val b = vm.brush
    var typeTravel by remember { mutableFloatStateOf(0f) }
    var blendTravel by remember { mutableFloatStateOf(0f) }
    var tipTravel by remember { mutableFloatStateOf(0f) }
    Row(
        modifier
            .offset { IntOffset(vm.paintBarOffset.x.roundToInt(), vm.paintBarOffset.y.roundToInt()) }
            .clip(RoundedCornerShape(26.dp))
            .background(Color(0xCC232527))
            .border(1.dp, Color(0x33FFFFFF), RoundedCornerShape(26.dp))
            .pointerInput(Unit) {
                detectDragGestures { change, drag ->
                    change.consume()
                    vm.paintBarOffset += drag
                }
            }
            .padding(start = 4.dp, end = 4.dp, top = 4.dp, bottom = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        // grip: two columns of dots
        Canvas(Modifier.size(width = 10.dp, height = 22.dp)) {
            for (i in 0 until 3) for (j in 0 until 2) {
                drawCircle(Color(0x88FFFFFF), 2.2f, Offset(size.width * (0.3f + 0.4f * j), size.height * (0.2f + 0.3f * i)))
            }
        }
        ScrubKnob(
            "Size", "${b.size.roundToInt()}",
            onScrub = { dp ->
                val v = (sliderOf(vm.brush.size) + dp / 260f).coerceIn(0f, 1f)
                vm.brush = vm.brush.copy(size = sizeOf(v))
            },
            onStep = { s ->
                val now = vm.brush.size
                val step = maxOf(1f, now * 0.1f)
                vm.brush = vm.brush.copy(size = (now + s * step).coerceIn(2f, SIZE_MAX))
            },
            onActive = onSizePreview,
        )
        ScrubKnob(
            "Type", TYPES[typeIndex(b)].label,
            onScrub = { dp ->
                // one type per 40 dp of travel
                typeTravel += dp
                val steps = (typeTravel / 40f).toInt()
                if (steps != 0) {
                    typeTravel -= steps * 40f
                    vm.brush = withType(vm, TYPES[(typeIndex(vm.brush) + steps).mod(TYPES.size)])
                }
            },
            onStep = { s ->
                vm.brush = withType(vm, TYPES[(typeIndex(vm.brush) + s).mod(TYPES.size)])
            },
            // a tap: all of them to choose from (the user: stepping on a tap and holding for
            // the list was the wrong way round for something changed often); a drag still steps
            onTap = { onOptions(KnobOptions.TYPE) },
            onHold = { onOptions(KnobOptions.TYPE) },
        )
        // Blend: how the paint mixes with what is under it
        ScrubKnob(
            "Blend", b.blend.short,
            onScrub = { dp ->
                blendTravel += dp
                val steps = (blendTravel / 40f).toInt()
                if (steps != 0) {
                    blendTravel -= steps * 40f
                    vm.brush = vm.brush.copy(blend = PaintBlend.entries[(vm.brush.blend.ordinal + steps).mod(PaintBlend.entries.size)])
                }
            },
            onStep = { s ->
                vm.brush = vm.brush.copy(blend = PaintBlend.entries[(vm.brush.blend.ordinal + s).mod(PaintBlend.entries.size)])
            },
            // a tap: all the blend modes to choose from (a drag still steps through them)
            onTap = { onOptions(KnobOptions.BLEND) },
            onHold = { onOptions(KnobOptions.BLEND) },
        )
        // Tip: the texture (its picture on the knob); tap for the library
        val tipFile = b.texture?.let { java.io.File(it) }
        ScrubKnob(
            "Tip", if (vm.tipFiles.isEmpty()) "+" else "—",
            onScrub = { dp ->
                tipTravel += dp
                val steps = (tipTravel / 40f).toInt()
                if (steps != 0) { tipTravel -= steps * 40f; vm.stepTip(steps) }
            },
            onStep = { s -> vm.stepTip(s) },
            onTap = onTips,
            onHold = onTips,
            face = if (tipFile != null && (b.tip == BrushTip.TEXTURE || b.shapeTipOn)) {
                {
                    val thumb = remember(tipFile.path) { TipLibrary.thumb(tipFile)?.asImageBitmap() }
                    if (thumb != null) {
                        Image(thumb, tipFile.nameWithoutExtension, Modifier.size(30.dp), contentScale = ContentScale.Fit)
                    } else Text("Tip", fontSize = 9.sp, color = TITLE)
                }
            } else null,
        )
        // Jitter: the colour jitter's amount (Hue / Sat / Value ± together); tap - each stroke or
        // each dab; hold - the three on their own
        val jit = maxOf(b.hueJitter, b.satJitter, b.valJitter)
        ScrubKnob(
            when (b.jitterEach) {
                com.ovaviewer.app.paint.JitterEach.STROKE -> "Jitter"
                com.ovaviewer.app.paint.JitterEach.DAB -> "Jit · dab"
                com.ovaviewer.app.paint.JitterEach.PARTICLE -> "Jit · part"
            },
            if (jit <= 0f) "off" else "${(jit * 100).roundToInt()}",
            onScrub = { dp ->
                val now = vm.brush
                val a = maxOf(now.hueJitter, now.satJitter, now.valJitter)
                val to = (a + dp / 260f).coerceIn(0f, 1f)
                // the three keep their mix; from none, value most, then saturation, a little hue
                val (rh, rs, rv) = if (a > 0f) Triple(now.hueJitter / a, now.satJitter / a, now.valJitter / a)
                else Triple(0.25f, 0.5f, 1f)
                vm.brush = now.copy(hueJitter = rh * to, satJitter = rs * to, valJitter = rv * to)
            },
            // a tap: Hue / Saturation / Value and each stroke / dab / speck (a drag: the amount)
            onTap = { onOptions(KnobOptions.JITTER) },
            onHold = { onOptions(KnobOptions.JITTER) },
        )
        ColourKnob(vm.brushColour, colourOpen, onColour)
        // Opacity (Strength for the brushes that move paint): drag - up / right more; a tap
        // steps 100 -> 75 -> 50 -> 25 %
        val moves = b.mode.movesPaint
        val amount = if (moves) b.strength else b.opacity
        ScrubKnob(
            if (b.mode.worksPixels) "Amount" else if (b.mode == BrushMode.WATER) "Wetness" else if (moves) "Strength" else "Opacity",
            "${(amount * 100).roundToInt()}",
            onScrub = { dp ->
                val now = vm.brush
                if (now.mode.movesPaint) vm.brush = now.copy(strength = (now.strength + dp / 260f).coerceIn(0.05f, 1f))
                else vm.brush = now.copy(opacity = (now.opacity + dp / 260f).coerceIn(0.05f, 1f))
            },
            onTap = {
                val now = vm.brush
                val cur = if (now.mode.movesPaint) now.strength else now.opacity
                // the next step down (from 100: 75), round to 100 again
                val next = listOf(1f, 0.75f, 0.5f, 0.25f).firstOrNull { it < cur - 0.01f } ?: 1f
                vm.brush = if (now.mode.movesPaint) now.copy(strength = next) else now.copy(opacity = next)
            },
        )
    }
}


/** The colour knob: a hue ring round the colour now; tap opens the colour box. */
@Composable
private fun ColourKnob(argb: Int, open: Boolean, onClick: () -> Unit) {
    Column(horizontalAlignment = Alignment.CenterHorizontally) {
        Canvas(
            Modifier
                .padding(horizontal = 10.dp)
                .size(36.dp)
                .clip(CircleShape)
                .clickable(onClick = onClick)
        ) {
            val r = size.minDimension / 2
            drawCircle(Brush.sweepGradient((0..6).map { Color.hsv(it * 60f % 360f, 0.75f, 1f) }), r)
            drawCircle(Color(0xFF232527), r * 0.66f)
            drawCircle(Color(argb), r * 0.58f)
            if (open) drawCircle(Color.White, r - 1.5f, style = Stroke(3f))
        }
    }
}

private val QUICK = listOf(0xFF000000, 0xFF2E2A27, 0xFF8C8680, 0xFFFFFFFF, 0xFFC0392B, 0xFFF1C40F, 0xFF27AE60, 0xFF2980B9)
    .map { it.toInt() }

/**
 * The colour box, as the desktop's: every hue across, lightness down (white top, black
 * bottom) at one saturation; the saturation bar under it changes the whole field. OKLab, so a
 * row is one lightness to the eye and every colour shown can be painted. Recent colours, the
 * hex code and Pick below.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ColourBox(vm: ViewerViewModel, onPickFromPicture: () -> Unit, modifier: Modifier = Modifier) {
    val start = remember { OkColour.fromArgb(vm.brushColour) }
    var hue by remember { mutableFloatStateOf(start.first ?: 0.08f) }
    var sat by remember { mutableFloatStateOf(start.second) }
    var light by remember { mutableFloatStateOf(start.third) }
    // a colour set elsewhere (a swatch, the eyedropper) moves the controls too
    LaunchedEffect(vm.brushColour) {
        if (OkColour.toArgb(hue, sat, light) != vm.brushColour) {
            val (h, s, l) = OkColour.fromArgb(vm.brushColour)
            if (h != null) hue = h
            sat = s; light = l
        }
    }
    fun apply() = vm.setColour(OkColour.toArgb(hue, sat, light))
    // the field is redrawn only when the saturation changes (small, drawn scaled up smooth)
    val field = remember((sat * 50).roundToInt()) { OkColour.field(sat).asImageBitmap() }

    Column(
        modifier
            .width(256.dp)
            .clip(RoundedCornerShape(16.dp))
            .background(Color(0xF0232527))
            .border(1.dp, Color(0x40FFFFFF), RoundedCornerShape(16.dp))
            .padding(10.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        // ▦ grid of steps or the field; ◐ the grid's swatches as values (the desktop's header)
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(if (vm.pickerGrid) "Steps" else "Colour", fontSize = 12.sp, color = Color.LightGray,
                modifier = Modifier.weight(1f))
            if (vm.pickerGrid) {
                Box(
                    Modifier.size(30.dp).clip(RoundedCornerShape(6.dp))
                        .background(if (vm.pickerGrey) Color(0xFF3A5A80) else Color(0x22FFFFFF))
                        .clickable { vm.changePickerGrey(!vm.pickerGrey) },
                    contentAlignment = Alignment.Center,
                ) { Text("◐", fontSize = 15.sp, color = Color.White) }
            }
            Box(
                Modifier.size(30.dp).clip(RoundedCornerShape(6.dp))
                    .background(if (vm.pickerGrid) Color(0xFF3A5A80) else Color(0x22FFFFFF))
                    .clickable { vm.changePickerGrid(!vm.pickerGrid) },
                contentAlignment = Alignment.Center,
            ) { Text("▦", fontSize = 15.sp, color = Color.White) }
        }
        if (vm.pickerGrid) StepGrid(
            hue, sat, light, vm.pickerStep, vm.pickerGrey,
            onPick = { h, l -> hue = h; light = l; apply() },
            onDone = { vm.pickColour(vm.brushColour) },
            onHue = { h -> hue = h; apply() },
            onStep = vm::changePickerStep,
        ) else Canvas(
            Modifier
                .fillMaxWidth()
                .height(176.dp)
                .clip(RoundedCornerShape(8.dp))
                .pointerInput(Unit) {
                    awaitEachGesture {
                        val d = awaitFirstDown()
                        fun set(p: Offset) {
                            hue = (OkColour.HUE0 + (p.x / size.width).coerceIn(0f, 1f)) % 1f
                            light = (1f - p.y / size.height).coerceIn(0f, 1f)
                            apply()
                        }
                        set(d.position); d.consume()
                        do {
                            val e = awaitPointerEvent()
                            e.changes.forEach { if (it.pressed) { set(it.position); it.consume() } }
                        } while (e.changes.any { it.pressed })
                        vm.pickColour(vm.brushColour)
                    }
                }
        ) {
            drawImage(
                field, dstOffset = IntOffset.Zero,
                dstSize = IntSize(size.width.roundToInt(), size.height.roundToInt()),
                filterQuality = FilterQuality.High,
            )
            // the colour in a ring, where it is
            val x = ((hue - OkColour.HUE0 + 1f) % 1f) * size.width
            val y = (1f - light) * size.height
            val at = Offset(x, y)
            drawCircle(Color(vm.brushColour), 26f, at)
            drawCircle(Color(0x78000000), 26f, at, style = Stroke(9f))
            drawCircle(Color(0xFFEBEBEB), 26f, at, style = Stroke(5f))
        }
        // saturation: from the grey of this lightness to the most intense this hue holds there
        Canvas(
            Modifier
                .fillMaxWidth()
                .height(28.dp)
                .pointerInput(Unit) {
                    awaitEachGesture {
                        val d = awaitFirstDown()
                        fun set(p: Offset) { sat = (p.x / size.width).coerceIn(0f, 1f); apply() }
                        set(d.position); d.consume()
                        do {
                            val e = awaitPointerEvent()
                            e.changes.forEach { if (it.pressed) { set(it.position); it.consume() } }
                        } while (e.changes.any { it.pressed })
                        vm.pickColour(vm.brushColour)
                    }
                }
        ) {
            val cmax = OkColour.maxChroma(light, hue)
            val stops = (0..16).map { Color(OkColour.toArgb(hue, it / 16f, light, cmax)) }
            drawRoundRect(Brush.horizontalGradient(stops), cornerRadius = CornerRadius(14f, 14f))
            val x = 8f + sat * (size.width - 16f)
            val pill = Size(16f, size.height - 8f)
            val tl = Offset(x - 8f, 4f)
            drawRoundRect(Color(0x8C000000), tl, pill, CornerRadius(8f, 8f), style = Stroke(7f))
            drawRoundRect(Color(0xFFEBEBEB), tl, pill, CornerRadius(8f, 8f), style = Stroke(4f))
        }
        val swatches = (vm.recentColours + QUICK).distinct().take(16)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(5.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
            swatches.forEach { c ->
                Box(
                    Modifier
                        .size(25.dp)
                        .clip(RoundedCornerShape(5.dp))
                        .background(Color(c))
                        .border(if (c == vm.brushColour) 2.dp else 1.dp, if (c == vm.brushColour) Color.White else Color(0xFF55595E), RoundedCornerShape(5.dp))
                        .clickable { vm.pickColour(c) }
                )
            }
        }
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.size(22.dp).clip(RoundedCornerShape(5.dp)).background(Color(vm.brushColour)))
            Spacer(Modifier.width(8.dp))
            Text("#%06X".format(vm.brushColour and 0xFFFFFF), style = MaterialTheme.typography.labelMedium, color = Color.LightGray)
            Spacer(Modifier.weight(1f))
            TextButton(onClick = onPickFromPicture) {
                Icon(Icons.Filled.Colorize, null, Modifier.size(18.dp))
                Spacer(Modifier.width(4.dp))
                Text("Pick")
            }
        }
    }
}

/**
 * The texture library (the desktop's brush tips): every PNG tip as a small picture; tap one to
 * paint with it. Add PNGs or a whole folder (copied into the app); remove the one chosen.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun TipBox(vm: ViewerViewModel, modifier: Modifier = Modifier) {
    val pickFiles = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        vm.addTips(uris)
    }
    val pickFolder = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        if (uri != null) vm.addTipFolder(uri)
    }
    val chosen = vm.brush.texture
    Column(
        modifier
            .width(320.dp)
            .clip(RoundedCornerShape(16.dp))
            .background(Color(0xF0232527))
            .border(1.dp, Color(0x40FFFFFF), RoundedCornerShape(16.dp))
            .padding(10.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        // 💧👆🌊🧊🌫⚡ an effect brush: the tip is its shape (Round: its own), the tool stays
        val shaping = vm.brush.takesShapeTip
        Text(
            when {
                vm.tipFiles.isEmpty() -> "No textures yet: add PNG brush tips"
                shaping -> "${vm.brush.mode.label.takeIf { vm.brush.tip != BrushTip.WATER } ?: "Watercolor"}: its shape - round or a tip"
                else -> "${vm.tipFiles.size} textures"
            },
            style = MaterialTheme.typography.labelMedium, color = Color.LightGray,
        )
        if (vm.tipFiles.isNotEmpty() || shaping) {
            FlowRow(
                Modifier.heightIn(max = 230.dp).verticalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                if (shaping) {
                    val round = !vm.brush.shapeTipOn
                    Box(
                        Modifier
                            .size(46.dp)
                            .clip(RoundedCornerShape(8.dp))
                            .background(Color(0xFF3A3D41))
                            .border(if (round) 2.dp else 1.dp, if (round) Color(0xFF6FB8FF) else Color(0x33FFFFFF), RoundedCornerShape(8.dp))
                            .clickable { vm.brush = vm.brush.copy(shaped = false) }
                            .padding(4.dp),
                        contentAlignment = Alignment.Center,
                    ) {
                        Box(Modifier.size(26.dp).clip(androidx.compose.foundation.shape.CircleShape).background(Color(0xFFDDDDDD)))
                    }
                }
                vm.tipFiles.forEach { f ->
                    val selected = f.path == chosen && (if (shaping) vm.brush.shapeTipOn else vm.brush.tip == BrushTip.TEXTURE)
                    val thumb = remember(f.path) { TipLibrary.thumb(f)?.asImageBitmap() }
                    Box(
                        Modifier
                            .size(46.dp)
                            .clip(RoundedCornerShape(8.dp))
                            .background(Color(0xFF3A3D41))
                            .border(if (selected) 2.dp else 1.dp, if (selected) Color(0xFF6FB8FF) else Color(0x33FFFFFF), RoundedCornerShape(8.dp))
                            .clickable { vm.selectTip(f) }
                            .padding(4.dp),
                        contentAlignment = Alignment.Center,
                    ) {
                        if (thumb != null) Image(thumb, f.nameWithoutExtension, contentScale = ContentScale.Fit)
                    }
                }
            }
        }
        Row(verticalAlignment = Alignment.CenterVertically) {
            TextButton(onClick = { pickFiles.launch(arrayOf("image/png")) }) {
                Icon(Icons.Filled.Add, null, Modifier.size(18.dp)); Spacer(Modifier.width(4.dp)); Text("PNGs")
            }
            TextButton(onClick = { pickFolder.launch(null) }) {
                Icon(Icons.Filled.CreateNewFolder, null, Modifier.size(18.dp)); Spacer(Modifier.width(4.dp)); Text("Folder")
            }
            Spacer(Modifier.weight(1f))
            val current = vm.tipFiles.firstOrNull { it.path == chosen }
            TextButton(onClick = { current?.let(vm::removeTip) }, enabled = current != null) {
                Icon(Icons.Filled.Delete, null, Modifier.size(18.dp)); Spacer(Modifier.width(4.dp)); Text("Remove")
            }
        }
    }
}

/** Which knob's options are shown (press and hold the knob). */
enum class KnobOptions { TYPE, BLEND, JITTER }

/**
 * Every option of a knob at once (it was held): one tap picks it - two touches at most,
 * instead of stepping through them.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun KnobOptionsBox(vm: ViewerViewModel, kind: KnobOptions, onDone: () -> Unit, modifier: Modifier = Modifier,
                   onSettings: (() -> Unit)? = null) {
    Column(
        modifier
            .width(320.dp)
            .clip(RoundedCornerShape(16.dp))
            .background(Color(0xF0232527))
            .border(1.dp, Color(0x40FFFFFF), RoundedCornerShape(16.dp))
            .padding(10.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Text(
            when (kind) { KnobOptions.TYPE -> "Type"; KnobOptions.BLEND -> "Blend"; KnobOptions.JITTER -> "Colour jitter" },
            style = MaterialTheme.typography.labelMedium, color = Color.LightGray,
        )
        if (kind == KnobOptions.JITTER) {
            val b = vm.brush
            SliderRow("Hue ±", "${(b.hueJitter * 100).roundToInt()} %", b.hueJitter, 0f..1f) { vm.brush = vm.brush.copy(hueJitter = it) }
            SliderRow("Saturation ±", "${(b.satJitter * 100).roundToInt()} %", b.satJitter, 0f..1f) { vm.brush = vm.brush.copy(satJitter = it) }
            SliderRow("Value ±", "${(b.valJitter * 100).roundToInt()} %", b.valJitter, 0f..1f) { vm.brush = vm.brush.copy(valJitter = it) }
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                com.ovaviewer.app.paint.JitterEach.entries.forEach { e ->
                    val label = if (e == com.ovaviewer.app.paint.JitterEach.DAB) when (b.tip) {
                        BrushTip.BRISTLES, BrushTip.OIL, BrushTip.FLAT -> "Each hair"
                        BrushTip.SPRAY -> "Each speck"
                        else -> "Each dab"
                    } else e.label
                    FilterChip(selected = b.jitterEach == e, onClick = { vm.brush = vm.brush.copy(jitterEach = e) }, label = { Text(label) })
                }
                androidx.compose.material3.TextButton(onClick = {
                    vm.brush = vm.brush.copy(hueJitter = 0f, satJitter = 0f, valJitter = 0f)
                }) { Text("No jitter") }
            }
            return@Column
        }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            when (kind) {
                KnobOptions.TYPE -> TYPES.forEachIndexed { i, t ->
                    FilterChip(
                        selected = typeIndex(vm.brush) == i,
                        // (the box stays: the type's settings are under the list)
                        onClick = { vm.brush = withType(vm, t) },
                        label = { Text(com.ovaviewer.app.Tier.mark(t.label, t.feature())) },
                    )
                }
                KnobOptions.BLEND -> PaintBlend.entries.forEach { m ->
                    FilterChip(
                        selected = vm.brush.blend == m,
                        onClick = { vm.brush = vm.brush.copy(blend = m); onDone() },
                        label = { Text(m.label) },
                    )
                }
                KnobOptions.JITTER -> Unit
            }
        }
        // ⚙ the chosen type's own settings (Distort's bands, Noise's grain, Smear's drag, the
        // hairs, the spray...): the Brush panel, where they are - one tap from here
        if (kind == KnobOptions.TYPE) {
            Column(
                Modifier.heightIn(max = 300.dp).verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(2.dp),
            ) {
                Text("${TYPES[typeIndex(vm.brush)].label} settings", style = MaterialTheme.typography.labelMedium, color = Color.LightGray)
                TypeSettings(vm)
            }
            if (onSettings != null) {
                // the rest: stroke smoothing, spacing, dabs, colour jitter
                androidx.compose.material3.TextButton(onClick = onSettings) { Text("⚙ All brush settings") }
            }
        }
    }
}

fun toolIcon(t: PaintTool): ImageVector = when (t) {
    PaintTool.FREEHAND -> Icons.Filled.Brush
    PaintTool.LINE -> Icons.Filled.ShowChart
    PaintTool.RECT -> Icons.Filled.CropSquare
    PaintTool.ELLIPSE -> Icons.Filled.RadioButtonUnchecked
    PaintTool.LASSO -> Icons.Filled.Gesture
    PaintTool.TRANSFORM -> Icons.Filled.OpenWith
}

/** Brush, line or a shape, and how shapes are laid: filled or outlined, snapped or free. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ToolBox(vm: ViewerViewModel, onDone: () -> Unit, modifier: Modifier = Modifier) {
    Column(
        modifier
            .width(320.dp)
            .clip(RoundedCornerShape(16.dp))
            .background(Color(0xF0232527))
            .border(1.dp, Color(0x40FFFFFF), RoundedCornerShape(16.dp))
            .padding(10.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            PaintTool.entries.forEach { t ->
                FilterChip(
                    selected = vm.paintTool == t,
                    onClick = { vm.paintTool = t; onDone() },
                    label = { Text(t.label) },
                    leadingIcon = { Icon(toolIcon(t), null, Modifier.size(18.dp)) },
                )
            }
        }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            FilterChip(
                selected = vm.shapeFill,
                onClick = { vm.shapeFill = !vm.shapeFill },
                label = { Text("Fill shapes") },
                leadingIcon = { Icon(Icons.Filled.FormatColorFill, null, Modifier.size(18.dp)) },
            )
            FilterChip(
                selected = vm.shapeSnap,
                onClick = { vm.shapeSnap = !vm.shapeSnap },
                label = { Text("Snap 15° / square") },
                leadingIcon = { Icon(Icons.Filled.Straighten, null, Modifier.size(18.dp)) },
            )
        }
        // what a line or shape becomes: paint, or a 1 px guide line (over the paint, not saved)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            FilterChip(selected = !vm.shapeGuide, onClick = { vm.shapeGuide = false }, label = { Text("Paint lines") })
            FilterChip(selected = vm.shapeGuide, onClick = { vm.shapeGuide = true }, label = { Text("Guide lines (1 px)") })
        }
        vm.paintDoc?.let { d ->
            if (d.guideMarks.isNotEmpty()) FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                FilterChip(
                    selected = d.guideMarksVisible,
                    onClick = { d.guideMarksVisible = !d.guideMarksVisible },
                    label = { Text("Show guide lines (${d.guideMarks.size})") },
                )
                androidx.compose.material3.TextButton(onClick = { d.clearGuides() }) { Text("Clear guide lines") }
            }
        }
        Text(
            (if (vm.paintDoc?.isStudio == true) "Studio: on the picture, lines and shapes are always guides, shown on the canvas too; on the canvas as chosen here. " else "") +
                if (vm.shapeGuide) "Guide lines: thin lines in the colour, over the paint - to measure against, not saved."
                else "On the canvas: painted with the brush as set; fills in the colour, opacity and blend.",
            style = MaterialTheme.typography.bodySmall, color = Color.Gray,
        )
    }
}
