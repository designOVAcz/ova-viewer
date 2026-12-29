@file:OptIn(ExperimentalLayoutApi::class, ExperimentalComposeUiApi::class)

package com.ovaviewer.app.ui

import androidx.compose.ui.graphics.drawscope.clipPath
import com.ovaviewer.app.paint.Backdrop
import androidx.compose.material3.Switch
import androidx.compose.ui.graphics.asImageBitmap
import android.graphics.Bitmap
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.conflate
import androidx.compose.runtime.snapshotFlow
import com.ovaviewer.app.paint.Impasto
import androidx.compose.material.icons.filled.HideImage
import androidx.compose.material.icons.filled.Image
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.filled.GridOn
import androidx.compose.material.icons.filled.FormatPaint
import androidx.compose.ui.graphics.drawscope.drawIntoCanvas
import androidx.compose.ui.graphics.nativeCanvas
import com.ovaviewer.app.paint.RealPaint
import com.ovaviewer.app.paint.GuideMark
import androidx.compose.material.icons.filled.VerticalSplit
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Path
import android.graphics.PointF
import com.ovaviewer.app.paint.Shapes
import com.ovaviewer.app.paint.PaintTool
import android.content.res.Configuration
import android.os.SystemClock
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculateCentroid
import androidx.compose.foundation.gestures.calculatePan
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.gestures.calculateRotation
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.systemBars
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.Undo
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.BusinessCenter
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowLeft
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.runtime.DisposableEffect
import kotlinx.coroutines.launch
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.key
import androidx.compose.material.icons.filled.Brush
import androidx.compose.material.icons.filled.Colorize
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.KeyboardArrowUp
import androidx.compose.material.icons.filled.Layers
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.LockOpen
import androidx.compose.material.icons.filled.Save
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.Tune
import androidx.compose.material.icons.filled.Visibility
import androidx.compose.material.icons.filled.VisibilityOff
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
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
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.FilterQuality
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.clipRect
import androidx.compose.ui.input.pointer.PointerInputChange
import androidx.compose.ui.input.pointer.PointerType
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.layout.positionInWindow
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.ovaviewer.app.data.PaletteMaker
import com.ovaviewer.app.paint.BrushMode
import com.ovaviewer.app.paint.BrushTip
import com.ovaviewer.app.paint.DistortKind
import com.ovaviewer.app.paint.FanKind
import com.ovaviewer.app.paint.NoiseKind
import com.ovaviewer.app.paint.JitterEach
import com.ovaviewer.app.paint.SPRAY_SPREAD_MAX
import com.ovaviewer.app.paint.reach
import com.ovaviewer.app.paint.PaintBlend
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.Stroke as PaintStroke
import com.ovaviewer.app.paint.startStroke
import kotlin.math.abs
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.sqrt
import android.graphics.Color as AColor

/** Where the picture sits on screen while painting: fitted, then zoomed and moved by two fingers. */

@Composable
internal fun BrushPanel(vm: ViewerViewModel, onReset: () -> Unit) {
    val b = vm.brush
    Section("Brush")
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        BrushTip.entries.forEach { t ->
            FilterChip(selected = b.tip == t, onClick = { vm.brush = vm.brushSwitched(b.copy(tip = t)); vm.paintTool = PaintTool.FREEHAND }, label = { Text(t.label) })
        }
    }
    Section("Mode")
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        BrushMode.entries.forEach { m ->
            FilterChip(selected = b.mode == m, onClick = { vm.brush = vm.brushSwitched(b.copy(mode = m)); vm.paintTool = PaintTool.FREEHAND }, label = { Text(m.label) })
        }
    }
    if (b.mode == BrushMode.PAINT) {
        Section("Blend")
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            PaintBlend.entries.forEach { m ->
                FilterChip(selected = b.blend == m, onClick = { vm.brush = b.copy(blend = m) }, label = { Text(m.label) })
            }
        }
    }
    TypeSettings(vm)
    val dabs = !b.tip.bristles && (b.mode == BrushMode.PAINT || b.mode == BrushMode.ERASE)
    // the stroke itself, as the desktop's: Smoothing, Firmness, Spacing
    Section("Stroke")
    SliderRow("Smoothing", "${(b.smoothing * 100).roundToInt()} %", b.smoothing, 0f..1f) { vm.brush = b.copy(smoothing = it) }
    SliderRow("Firmness (stylus pressure)", "${b.firmness}", b.firmness.toFloat(), -50f..50f) { vm.brush = b.copy(firmness = it.roundToInt()) }
    // ✍ the pen's own top (the desktop's "full pressure at"): kept for every brush
    SliderRow("Full pressure at (stylus)", "${(b.penTop * 100).roundToInt()} %", b.penTop, 0.3f..1f) { vm.setPenTop(it) }
    val seen = com.ovaviewer.app.paint.PenSeen.hardPress()
    Row(verticalAlignment = Alignment.CenterVertically) {
        TextButton(onClick = { vm.setPenTop(com.ovaviewer.app.paint.PenSeen.fit()) }, enabled = seen > 0f) { Text("Fit to my hand") }
        Text(
            if (seen > 0f) "Your hardest presses so far: ${(seen * 100).roundToInt()} %" else "Draw a few strokes with the stylus first",
            color = Color.Gray, style = MaterialTheme.typography.bodySmall,
        )
    }
    if (dabs) {
        SliderRow("Spacing", "${(b.spacing * 100).roundToInt()} %", b.spacing, 0.01f..2f) { vm.brush = b.copy(spacing = it) }
    }
    if (dabs) {
        Section("Dabs")
        SliderRow("Size jitter", "${(b.sizeJitter * 100).roundToInt()} %", b.sizeJitter, 0f..1f) { vm.brush = b.copy(sizeJitter = it) }
        SliderRow("Scatter", "${(b.scatter * 100).roundToInt()} %", b.scatter, 0f..2f) { vm.brush = b.copy(scatter = it) }
        if (b.tip == BrushTip.TEXTURE) {
            // each stamp turned at random: no repeating pattern of the same picture
            SliderRow("Angle jitter (±)", "${b.angleJitter.roundToInt()}°", b.angleJitter, 0f..180f) { vm.brush = b.copy(angleJitter = it) }
        }
    }
    if (b.mode == BrushMode.PAINT || b.mode == BrushMode.FAN) {
        Section("Colour jitter")
        SliderRow("Hue ±", "${(b.hueJitter * 100).roundToInt()} %", b.hueJitter, 0f..1f) { vm.brush = b.copy(hueJitter = it) }
        SliderRow("Saturation ±", "${(b.satJitter * 100).roundToInt()} %", b.satJitter, 0f..1f) { vm.brush = b.copy(satJitter = it) }
        SliderRow("Value ±", "${(b.valJitter * 100).roundToInt()} %", b.valJitter, 0f..1f) { vm.brush = b.copy(valJitter = it) }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            JitterEach.entries.forEach { e ->
                val label = if (e == JitterEach.DAB) when (b.tip) {
                    BrushTip.BRISTLES, BrushTip.OIL, BrushTip.FLAT -> "Each hair"
                    BrushTip.SPRAY -> "Each speck"
                    else -> "Each dab"
                } else e.label
                FilterChip(selected = b.jitterEach == e, onClick = { vm.brush = b.copy(jitterEach = e) }, label = { Text(label) })
            }
            TextButton(onClick = { vm.brush = b.copy(hueJitter = 0f, satJitter = 0f, valJitter = 0f) }) { Text("No jitter") }
        }
    }
    // Pick: on until tapped again, every touch a colour - or one colour and back to painting
    LabeledRow(if (vm.pickStays) "Pick stays on (tap Pick to stop)" else "Pick: one colour, then paint") {
        Switch(checked = vm.pickStays, onCheckedChange = vm::changePickStays)
    }
    LabeledRow("Show name and info at the top") {
        Switch(checked = vm.showInfo, onCheckedChange = { vm.toggleInfo(it) })
    }
    Text(
        "The knobs: drag to change; tap Type, Blend or Jitter for all their options (Type: ⚙ for its settings). One finger paints, two fingers zoom and move, " +
            "a two-finger tap undoes, press and hold picks a colour.",
        color = Color.Gray, style = MaterialTheme.typography.bodySmall,
    )
    TextButton(onClick = onReset) { Text("Fit picture to screen") }
}

/**
 * The chosen type's own settings - Amount / Strength / Opacity, then Noise's grain, Distort's
 * bands, Smear's drag, Push's ice, Fan's kinds, the hairs, Pick-up, the wash, the spray: in the
 * Brush panel, and right under the type list in the Type knob's box (the user: "where is the
 * submenu to configure the type?").
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun TypeSettings(vm: ViewerViewModel) {
    val b = vm.brush
    val dabs = !b.tip.bristles && (b.mode == BrushMode.PAINT || b.mode == BrushMode.ERASE)
    Spacer(Modifier.height(8.dp))
    if (b.mode.movesPaint) {
        SliderRow(if (b.mode.worksPixels) "Amount" else if (b.mode == BrushMode.WATER) "Wetness" else "Strength", "${(b.strength * 100).roundToInt()} %", b.strength, 0.05f..1f) {
            vm.brush = b.copy(strength = it)
        }
        if (b.mode == BrushMode.NOISE) {
            // 🌫 as the desktop's: film grain, even, specks; Grain size; Colour
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                NoiseKind.entries.forEach { k ->
                    FilterChip(selected = b.noiseKind == k, onClick = { vm.brush = b.copy(noiseKind = k) }, label = { Text(k.label) })
                }
            }
            SliderRow("Grain", "${b.noiseSize} px", b.noiseSize.toFloat(), 1f..20f) { vm.brush = b.copy(noiseSize = it.roundToInt()) }
            SliderRow("Colour", "${(b.noiseColour * 100).roundToInt()} %", b.noiseColour, 0f..1f) { vm.brush = b.copy(noiseColour = it) }
        }
        if (b.mode == BrushMode.DISTORT) {
            // ⚡ as the desktop's: whole-pixel, hard-edged moves - a glitch, not a liquify
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                // several at once (Particles and Stretch ...): a tap adds a kind or takes it out again; one stays
                DistortKind.entries.forEach { k ->
                    val on = b.distortKind == k || k in b.distortMore
                    FilterChip(selected = on, onClick = {
                        vm.brush = when {
                            !on -> b.copy(distortMore = b.distortMore + k)
                            k in b.distortMore -> b.copy(distortMore = b.distortMore - k)
                            b.distortMore.isNotEmpty() -> b.distortMore.first().let { n -> b.copy(distortKind = n, distortMore = b.distortMore - n) }
                            else -> b
                        }
                    }, label = { Text(k.label) })
                }
            }
            SliderRow("Bands", "${b.distortSize} px", b.distortSize.toFloat(), 1f..200f) { vm.brush = b.copy(distortSize = it.roundToInt()) }
            SliderRow("Shift", "${b.distortShift} px", b.distortShift.toFloat(), 0f..400f) { vm.brush = b.copy(distortShift = it.roundToInt()) }
            SliderRow("Split (red / blue apart)", "${b.distortSplit} px", b.distortSplit.toFloat(), 0f..40f) {
                vm.brush = b.copy(distortSplit = it.roundToInt())
            }
        }
        if (b.mode == BrushMode.SHARPEN) {
            // 🔍 as the desktop's: Unsharp, Crisp edges (a soft edge snapped into a step), Clarity
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                com.ovaviewer.app.paint.SharpenKind.entries.forEach { k ->
                    FilterChip(selected = b.sharpenKind == k, onClick = { vm.brush = b.copy(sharpenKind = k) }, label = { Text(k.label) })
                }
            }
            SliderRow("Radius", "${b.sharpenRadius} px", b.sharpenRadius.toFloat(), 1f..60f) { vm.brush = b.copy(sharpenRadius = it.roundToInt()) }
            SliderRow("Threshold (leave grain alone)", "${b.sharpenThreshold}", b.sharpenThreshold.toFloat(), 0f..50f) {
                vm.brush = b.copy(sharpenThreshold = it.roundToInt())
            }
            Text(
                when (b.sharpenKind) {
                    com.ovaviewer.app.paint.SharpenKind.CRISP -> "Soft, smudged edges snapped into clean, hard ones: each pixel on the edge takes the darkest or lightest colour within Radius."
                    com.ovaviewer.app.paint.SharpenKind.CLARITY -> "Local contrast over a wide area (six times Radius), colours kept: flat, muddy passages get form again."
                    else -> "Classic sharpening: each edge's light side lighter and its dark side darker, Radius px wide."
                },
                color = Color.Gray, style = MaterialTheme.typography.bodySmall,
            )
        }
        if (b.mode == BrushMode.SMUDGE || b.mode == BrushMode.BLEND) {
            LabeledRow("Mix like paint (blue + yellow = green)") {
                Switch(checked = b.pigment, onCheckedChange = { vm.brush = b.copy(pigment = it) })
            }
        }
        if (b.mode == BrushMode.SMEAR) {
            SliderRow("Drag (how far it carries)", "${(b.smearDrag * 100).roundToInt()} %", b.smearDrag, 0f..1f) { vm.brush = b.copy(smearDrag = it) }
            SliderRow("Grab (what stands out)", "${(b.smearGrab * 100).roundToInt()} %", b.smearGrab, 0f..1f) { vm.brush = b.copy(smearGrab = it) }
            SliderRow("Edge (how much it must)", "${(b.smearEdge * 100).roundToInt()} %", b.smearEdge, 0f..1f) { vm.brush = b.copy(smearEdge = it) }
        }
        if (b.mode == BrushMode.PUSH) {
            SliderRow("Ice (cracks as it pushes)", "${(b.ice * 100).roundToInt()} %", b.ice, 0f..1f) { vm.brush = b.copy(ice = it) }
        }
    } else {
        SliderRow("Opacity", "${(b.opacity * 100).roundToInt()} %", b.opacity, 0.05f..1f) { vm.brush = b.copy(opacity = it) }
    }
    if (b.mode == BrushMode.FAN) {
        // 🪭 press, then sweep round: the stroke pivots on where it started
        Section("Fan")
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            FanKind.entries.forEach { k ->
                FilterChip(selected = b.fanKind == k, onClick = { vm.brush = b.copy(fanKind = k) }, label = { Text(k.label) })
            }
        }
        Text(
            "Press, then sweep round: rays, specks, arcs or a solid sweep between where you started and your finger.",
            color = Color.Gray, style = MaterialTheme.typography.bodySmall,
        )
        if (b.fanKind == FanKind.ARCS || b.fanKind == FanKind.SPECKS) {
            SliderRow("Hairs", "${b.fanHairs}", b.fanHairs.toFloat(), 2f..200f) { vm.brush = b.copy(fanHairs = it.roundToInt()) }
        }
        SliderRow("Hair width", "${(b.fanWidth * 100).roundToInt()} %", b.fanWidth, 0.01f..1f) { vm.brush = b.copy(fanWidth = it) }
        SliderRow("Hole", "${(b.fanInner * 100).roundToInt()} %", b.fanInner, 0f..0.95f) { vm.brush = b.copy(fanInner = it) }
        SliderRow("Colour vary", "${(b.fanVary * 100).roundToInt()} %", b.fanVary, 0f..1f) { vm.brush = b.copy(fanVary = it) }
    }
    if (b.tip == BrushTip.BRISTLES && (b.mode == BrushMode.PAINT || b.mode == BrushMode.ERASE || b.mode == BrushMode.BLEND)) {
        SliderRow("Hairs", "${b.hairs}", b.hairs.toFloat(), 8f..160f) { vm.brush = b.copy(hairs = it.roundToInt()) }
        SliderRow("Hair width", "${(b.hairWidth * 1000).roundToInt()} ‰", b.hairWidth, 0.005f..0.08f) { vm.brush = b.copy(hairWidth = it) }
        if (b.mode == BrushMode.BLEND) {
            // 🌀 Bristle mix: how fast each hair takes up the colours it passes (low: long streaks)
            SliderRow("Pick-up (takes up what it passes)", "${(b.wet * 100).roundToInt()} %", b.wet, 0f..1f) { vm.brush = b.copy(wet = it) }
        }
        if (b.mode != BrushMode.BLEND) {
            // a dry brush: hairs apart, bare streaks the way it goes (more as the paint runs out)
            SliderRow("Dry (bare streaks)", "${(b.dry * 100).roundToInt()} %", b.dry, 0f..1f) { vm.brush = b.copy(dry = it) }
        }
        if (b.mode == BrushMode.PAINT) {
            SliderRow("Wet (picks up paint)", "${(b.wet * 100).roundToInt()} %", b.wet, 0f..1f) { vm.brush = b.copy(wet = it) }
        }
    }
    if (b.tip == BrushTip.OIL && (b.mode == BrushMode.PAINT || b.mode == BrushMode.ERASE)) {
        // 🛢 Oil paint, as the desktop's: wet into wet, streaks, a flat or round brush
        Section("Oil paint")
        SliderRow("Wet (into the wet paint)", "${(b.oilWet * 100).roundToInt()} %", b.oilWet, 0f..1f) { vm.brush = b.copy(oilWet = it) }
        SliderRow("Streaks (hairs uneven)", "${(b.oilStreaks * 100).roundToInt()} %", b.oilStreaks, 0f..1f) { vm.brush = b.copy(oilStreaks = it) }
        SliderRow("Flat (round .. flat brush)", "${(b.oilFlat * 100).roundToInt()} %", b.oilFlat, 0f..1f) { vm.brush = b.copy(oilFlat = it) }
        if (b.mode == BrushMode.PAINT) {
            SliderRow("Dry (bare streaks)", "${(b.dry * 100).roundToInt()} %", b.dry, 0f..1f) { vm.brush = b.copy(dry = it) }
        }
    }
    if (b.tip == BrushTip.FLAT && (b.mode == BrushMode.PAINT || b.mode == BrushMode.ERASE)) {
        // 🟧 the Flat brush, as the desktop's: a square-ended band of opaque colour
        Section("Flat brush")
        SliderRow("Thickness (of its width)", "${(b.flatWidth * 100).roundToInt()} %", b.flatWidth, 0.05f..1f) { vm.brush = b.copy(flatWidth = it) }
        SliderRow("Streaks (hairs uneven)", "${(b.flatStreaks * 100).roundToInt()} %", b.flatStreaks, 0f..1f) { vm.brush = b.copy(flatStreaks = it) }
        if (b.mode == BrushMode.PAINT) {
            SliderRow("Dry (breaks on the canvas)", "${(b.flatDry * 100).roundToInt()} %", b.flatDry, 0f..1f) { vm.brush = b.copy(flatDry = it) }
            SliderRow("Wet (picks up paint)", "${(b.flatWet * 100).roundToInt()} %", b.flatWet, 0f..1f) { vm.brush = b.copy(flatWet = it) }
        }
    }
    if ((b.mode == BrushMode.PAINT || b.mode == BrushMode.KNIFE) && vm.paintDoc?.activeLayer?.impasto == true) {
        // ⛰ on an impasto layer the paint has thickness (the desktop's "Thick paint")
        Section("Thick paint (impasto)")
        SliderRow("Body (how thick it lays)", "${(b.body * 100).roundToInt()} %", b.body, 0f..3f) { vm.brush = b.copy(body = it) }
        SliderRow("Heap (left where it lifts)", "${(b.heap * 100).roundToInt()} %", b.heap, 0f..3f) { vm.brush = b.copy(heap = it) }
        if (b.mode == BrushMode.PAINT) {
            SliderRow("Furrows (the hairs' grooves)", "${(b.comb * 100).roundToInt()} %", b.comb, 0f..1f) { vm.brush = b.copy(comb = it) }
        }
        if (b.mode == BrushMode.PAINT && (b.tip.bristles || b.tip == BrushTip.ROUND || b.tip == BrushTip.TEXTURE)) {
            // ... and the brush pushes the paint it passes - by its own swatch
            SliderRow("Move (pushes the paint)", "${(b.move * 100).roundToInt()} %", b.move, 0f..1f) { vm.brush = b.copy(move = it) }
        }
        Text(
            "Paint builds up where the brush passes again in one stroke. Move pushes the paint under the brush to its own front and sides.",
            color = Color.Gray, style = MaterialTheme.typography.bodySmall,
        )
    }
    // (🌀 Texture mix is the soft Mix in the tip's shape: Strength is how much it mixes)
    if (b.tip.dry && b.mode == BrushMode.PAINT) {
        // ✏ ✎ ✒ the dry media, as the desktop's tips (laid by the graphics card: with the GPU canvas showing)
        Section(b.tip.label)
        when (b.tip) {
            BrushTip.CHARCOAL -> {
                SliderRow("Grain (paper shows through)", "${(b.charcoalGrain * 100).roundToInt()} %", b.charcoalGrain, 0f..1f) { vm.brush = b.copy(charcoalGrain = it) }
                SliderRow("Stick (point .. its side)", "${(b.charcoalStick * 100).roundToInt()} %", b.charcoalStick, 0f..1f) { vm.brush = b.copy(charcoalStick = it) }
                SliderRow("Dust", "${(b.charcoalDust * 100).roundToInt()} %", b.charcoalDust, 0f..1f) { vm.brush = b.copy(charcoalDust = it) }
                SliderRow("Paper (fine .. coarse)", "${(b.charcoalPaper * 100).roundToInt()} %", b.charcoalPaper, 0f..1f) { vm.brush = b.copy(charcoalPaper = it) }
            }
            BrushTip.PENCIL -> {
                SliderRow("Hard (8B .. 4H)", "${(b.pencilHard * 100).roundToInt()} %", b.pencilHard, 0f..1f) { vm.brush = b.copy(pencilHard = it) }
                SliderRow("Grain", "${(b.pencilGrain * 100).roundToInt()} %", b.pencilGrain, 0f..1f) { vm.brush = b.copy(pencilGrain = it) }
                SliderRow("Tilt (point .. its side)", "${(b.pencilTilt * 100).roundToInt()} %", b.pencilTilt, 0f..1f) { vm.brush = b.copy(pencilTilt = it) }
            }
            else -> {
                SliderRow("Bleed (into the fibres)", "${(b.inkBleed * 100).roundToInt()} %", b.inkBleed, 0f..1f) { vm.brush = b.copy(inkBleed = it) }
                SliderRow("Rim (pooled edge)", "${(b.inkRim * 100).roundToInt()} %", b.inkRim, 0f..1f) { vm.brush = b.copy(inkRim = it) }
                SliderRow("Dry (skips the valleys)", "${(b.inkDry * 100).roundToInt()} %", b.inkDry, 0f..1f) { vm.brush = b.copy(inkDry = it) }
            }
        }
    }
    if (b.tip == BrushTip.WATER && b.mode == BrushMode.PAINT) {
        // 💧 the wash, as the desktop's Watercolor tip
        Section("Watercolor")
        SliderRow("Wet", "${(b.waterWet * 100).roundToInt()} %", b.waterWet, 0f..1f) { vm.brush = b.copy(waterWet = it) }
        SliderRow("Edges (pooled rim)", "${(b.waterEdge * 100).roundToInt()} %", b.waterEdge, 0f..1f) { vm.brush = b.copy(waterEdge = it) }
        SliderRow("Granulate", "${(b.waterGrain * 100).roundToInt()} %", b.waterGrain, 0f..1f) { vm.brush = b.copy(waterGrain = it) }
        SliderRow("Bleed", "${(b.waterBleed * 100).roundToInt()} %", b.waterBleed, 0f..1f) { vm.brush = b.copy(waterBleed = it) }
        SliderRow("Paper (fine .. rough)", "${(b.waterPaper * 100).roundToInt()} %", b.waterPaper, 0f..1f) { vm.brush = b.copy(waterPaper = it) }
        // body: the pigment covers as well as glazes - 0 a pure glaze (white lays nothing), 100 gouache
        SliderRow("Body (covers, white paints)", "${(b.waterBody * 100).roundToInt()} %", b.waterBody, 0f..1f) { vm.brush = b.copy(waterBody = it) }
    }
    if (b.tip == BrushTip.SPRAY && dabs) {
        Section("Spray")
        SliderRow("Density", "${b.sprayDensity}", b.sprayDensity.toFloat(), 10f..800f) {
            vm.brush = b.copy(sprayDensity = it.roundToInt())
        }
        SliderRow("Spread (cloud = size ×)", "× ${b.spraySpread}", b.spraySpread.toFloat(), 1f..SPRAY_SPREAD_MAX.toFloat()) {
            vm.brush = b.copy(spraySpread = it.roundToInt())
        }
        SliderRow("Speck size", "${"%.1f".format(b.spraySpeck)} px", b.spraySpeck, 0.5f..10f) { vm.brush = b.copy(spraySpeck = it) }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun LayersPanel(doc: PaintDoc, onBake: () -> Unit = {}, onEdges: () -> Unit = {},
                        allow: (com.ovaviewer.app.Feature) -> Boolean = { true }) {
    Section("Layers")
    Text("Tap a layer to paint on it. The eye shows or hides it.", color = Color.Gray, style = MaterialTheme.typography.bodySmall)
    Spacer(Modifier.height(4.dp))
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {   // (wraps on a narrow panel / big font)
        // 👁 all at once: the picture (and the effects on it) without the paint, then the same back
        OutlinedButton(onClick = { doc.toggleAllLayers() }) {
            if (doc.allLayersHidden) Icon(Icons.Filled.Visibility, null) else Icon(Icons.Filled.VisibilityOff, null)
            Spacer(Modifier.width(6.dp))
            Text(if (doc.allLayersHidden) "Show layers" else "Hide all", maxLines = 1, softWrap = false)
        }
        // ⤓ the selected layer into the one below (Undo splits them)
        OutlinedButton(onClick = { doc.mergeDown() }, enabled = doc.active > 0) {
            Icon(Icons.Filled.KeyboardArrowDown, null)
            Spacer(Modifier.width(6.dp))
            Text("Merge down", maxLines = 1, softWrap = false)
        }
    }
    // 📸 the effects burnt in: the picture as it looks through them, a layer of its own
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {   // (wraps on a narrow panel / big font)
        OutlinedButton(onClick = onBake) {
            Text("📸  Effects → new layer", maxLines = 1, softWrap = false)
        }
        // ⌇ the picture's edges alone on a layer of their own (in Studio: over the canvas,
        // where the picture's are) - set its opacity to check the painting against them
        OutlinedButton(onClick = onEdges) {
            Text("⌇  Edges", maxLines = 1, softWrap = false)
        }
    }
    Spacer(Modifier.height(8.dp))
    // top layer first, as in a paint program
    for (i in doc.layers.indices.reversed()) {
        val l = doc.layers[i]
        val selected = i == doc.active
        Column(
            Modifier
                .fillMaxWidth()
                .padding(vertical = 3.dp)
                .clip(RoundedCornerShape(10.dp))
                .background(if (selected) Color(0x336FB8FF) else Color(0x14FFFFFF))
                .clickable { doc.active = i }
                .padding(horizontal = 8.dp, vertical = 4.dp)
        ) {
            // (five buttons at the usual 48 dp beside the name left it a sliver: it broke a
            // letter a line, down the panel. Compact buttons; and where the panel is narrow (a
            // big display size or font, the side panel) they go on a line under the name)
            androidx.compose.foundation.layout.BoxWithConstraints(Modifier.fillMaxWidth()) {
                val small = Modifier.size(36.dp)
                val twoLines = maxWidth < 300.dp
                val eye = @Composable {
                    IconButton(onClick = { l.visible = !l.visible; doc.touched() }, small) {
                        if (l.visible) Icon(Icons.Filled.Visibility, "Hide layer")
                        else Icon(Icons.Filled.VisibilityOff, "Show layer", tint = Color.Gray)
                    }
                }
                val buttons = @Composable {
                    // 🔒 locked: nothing is painted, erased, cleared or moved on it
                    IconButton(onClick = { l.locked = !l.locked }, small) {
                        if (l.locked) Icon(Icons.Filled.Lock, "Unlock layer", tint = Color(0xFFFFE08A))
                        else Icon(Icons.Filled.LockOpen, "Lock layer", tint = Color.Gray)
                    }
                    IconButton(onClick = { doc.moveLayer(i, up = true) }, small, enabled = i < doc.layers.lastIndex) {
                        Icon(Icons.Filled.KeyboardArrowUp, "Move up")
                    }
                    IconButton(onClick = { doc.moveLayer(i, up = false) }, small, enabled = i > 0) {
                        Icon(Icons.Filled.KeyboardArrowDown, "Move down")
                    }
                    IconButton(onClick = { doc.removeLayer(i) }, small) { Icon(Icons.Filled.Delete, "Delete layer") }
                }
                Column {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        eye()
                        Text(l.name, Modifier.weight(1f).padding(horizontal = 4.dp), color = if (selected) Color.White else Color.LightGray,
                            maxLines = if (twoLines) 2 else 1, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
                        if (!twoLines) buttons()
                    }
                    if (twoLines) Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) { buttons() }
                }
            }
            if (selected) {
                SliderRow("Opacity", "${(l.opacity * 100).roundToInt()} %", l.opacity, 0f..1f) { l.opacity = it; doc.touched() }
                // how the layer mixes with what is under it (the desktop's layer blend modes)
                Text("Blend: ${l.blend.label}", style = MaterialTheme.typography.bodyMedium)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    PaintBlend.entries.forEach { m ->
                        FilterChip(selected = l.blend == m, onClick = { l.blend = m; doc.touched() }, label = { Text(m.short) })
                    }
                }
                // ⛰ the paint with body, lit like relief
                LabeledRow("Impasto (paint with body)") {
                    Switch(checked = l.impasto, onCheckedChange = {
                        if (!it || allow(com.ovaviewer.app.Feature.IMPASTO)) { l.impasto = it; doc.touched() }
                    })
                }
                if (l.impasto) {
                    // looks to start from (the desktop's Layers panel has the same two)
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        androidx.compose.material3.OutlinedButton(onClick = { l.setLook(com.ovaviewer.app.paint.ImpastoLook.THICK_OIL) }) {
                            Text("Thick oil")
                        }
                        androidx.compose.material3.OutlinedButton(onClick = { l.setLook(com.ovaviewer.app.paint.ImpastoLook.LOW_RELIEF) }) {
                            Text("Low relief")
                        }
                    }
                    fun pc(v: Float) = "${(v * 100).roundToInt()} %"
                    SliderRow("Depth", pc(l.impastoDepth), l.impastoDepth, 0.05f..2f) { l.impastoDepth = it }
                    SliderRow("Grooves", pc(l.impastoGrooves), l.impastoGrooves, 0f..1f) { l.impastoGrooves = it }
                    SliderRow("Gloss", pc(l.impastoGloss), l.impastoGloss, 0f..1f) { l.impastoGloss = it }
                    SliderRow("Shadow", pc(l.impastoShadow), l.impastoShadow, 0f..1f) { l.impastoShadow = it }
                    // 🧵 (with a canvas on: Real paint)
                    SliderRow("Canvas", pc(l.impastoCanvas), l.impastoCanvas, 0f..1f) { l.impastoCanvas = it }
                    SliderRow("Cover", pc(l.impastoCover), l.impastoCover, 0f..1f) { l.impastoCover = it }
                    SliderRow("Wet", pc(l.impastoWet), l.impastoWet, 0f..1f) { l.impastoWet = it }
                }
            }
        }
    }
    // the picture (or the sketch's canvas) at the bottom, with its own eye
    Row(
        Modifier
            .fillMaxWidth()
            .padding(vertical = 3.dp)
            .clip(RoundedCornerShape(10.dp))
            .background(Color(0x0AFFFFFF))
            .padding(horizontal = 8.dp, vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        IconButton(onClick = { doc.backgroundVisible = !doc.backgroundVisible; doc.touched() }) {
            if (doc.backgroundVisible) Icon(Icons.Filled.Visibility, "Hide the picture")
            else Icon(Icons.Filled.VisibilityOff, "Show the picture", tint = Color.Gray)
        }
        // the name, and under it (hidden) what the paint is shown and saved on - on its own
        // line, so a long one never squeezes the name
        Column(Modifier.weight(1f)) {
            Text(
                if (doc.isSketch || doc.isStudio) "Canvas" else "Picture",
                color = Color.Gray,
                style = MaterialTheme.typography.bodyMedium,
                maxLines = 1,
            )
            if (!doc.backgroundVisible) Text(
                "hidden · on ${doc.backdrop.label.lowercase()}",
                color = Color.Gray, style = MaterialTheme.typography.labelSmall, maxLines = 1,
            )
        }
        // behind the paint with the picture hidden (also in the saved file): black, white or
        // transparent - a tap takes the next
        IconButton(onClick = {
            doc.backdrop = Backdrop.entries[(doc.backdrop.ordinal + 1) % Backdrop.entries.size]
            doc.touched()
        }) { BackdropDot(doc.backdrop) }
    }
    Spacer(Modifier.height(6.dp))
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {   // (wraps on a narrow panel / big font)
        OutlinedButton(onClick = { doc.addLayer() }) {
            Icon(Icons.Filled.Add, null)
            Spacer(Modifier.width(6.dp))
            Text("New layer")
        }
        TextButton(onClick = {
            doc.activeLayer?.let {
                if (it.locked) return@let       // (🔒 locked: not cleared)
                doc.snapshot(it); it.bitmap.eraseColor(0)
                // ⛰ its thickness cleared with it (undo brings it back)
                it.thick?.let { m ->
                    it.thickUndo = m.cut(android.graphics.Rect(0, 0, m.w, m.h))
                    m.v.fill(com.ovaviewer.app.paint.ThickMap.ONE.toByte()); m.changed(null)
                }
                doc.touched()
            }
        }) { Text("Clear layer") }
    }
    Text(
        "Save (top right) writes the picture with the visible layers to Pictures/Ova Viewer.",
        color = Color.Gray, style = MaterialTheme.typography.bodySmall,
    )
}

/** A light grey checkerboard in [r]: where nothing is painted. */
@Composable
internal fun BackdropDot(b: Backdrop) {
    Canvas(Modifier.size(22.dp)) {
        val r = size.minDimension / 2
        val c = Offset(size.width / 2, size.height / 2)
        when (b) {
            Backdrop.BLACK -> drawCircle(Color.Black, r, c)
            Backdrop.WHITE -> drawCircle(Color.White, r, c)
            Backdrop.TRANSPARENT -> {
                val clip = Path().apply { addOval(Rect(c, r)) }
                clipPath(clip) {
                    val n = 4; val cell = size.width / n
                    for (y in 0 until n) for (x in 0 until n) {
                        drawRect(if ((x + y) % 2 == 0) Color(0xFFBBBBBB) else Color(0xFF666666), Offset(x * cell, y * cell), Size(cell, cell))
                    }
                }
            }
        }
        drawCircle(Color(0xAAFFFFFF), r, c, style = Stroke(1.5f))
    }
}
