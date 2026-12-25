package com.ovaviewer.app.ui

import android.graphics.Bitmap
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Slider
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.positionChange
import androidx.compose.ui.input.pointer.positionChangeIgnoreConsumed
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.ovaviewer.app.paint.BrushMode
import com.ovaviewer.app.paint.BrushTip
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.Pigment
import com.ovaviewer.app.paint.RealPaint
import java.io.File
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.sqrt

private val ACCENT = Color(0xFF7AA2FF)

/**
 * 🧴 Real paint: the desktop's panel - drying, paint load, the knife, the mixing palette and
 * the canvas - as big switches, in one place (see paint/RealPaint).
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun RealPaintPanel(vm: ViewerViewModel, doc: PaintDoc, mixingOpen: Boolean,
                            onCanvasColour: () -> Unit = {}, onMixing: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedButton(onClick = {
            if (!vm.allow(com.ovaviewer.app.Feature.REAL_PAINT)) return@OutlinedButton
            RealPaint.makeReal()
            vm.message = "✨ Real paint: paint dries in a minute, the brush runs out, a cotton canvas " +
                "that catches thin paint - try 🔪 the knife and 🎨 the mixing palette too"
        }) { Text("✨ Make it real", color = Color(0xFFFFE08A)) }
        OutlinedButton(onClick = { RealPaint.allOff(); vm.message = "Plain digital paint" }) { Text("All off") }
    }

    Section("Brush")
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        val knife = vm.brush.mode == BrushMode.KNIFE
        Tile("🔪", "Knife", knife) {
            vm.brush = vm.brush.copy(mode = if (knife) BrushMode.PAINT else BrushMode.KNIFE)
            vm.paintTool = com.ovaviewer.app.paint.PaintTool.FREEHAND
        }
        val push = vm.brush.mode == BrushMode.PUSH
        Tile("🧊", "Push", push) {
            vm.brush = vm.brush.copy(mode = if (push) BrushMode.PAINT else BrushMode.PUSH, tip = BrushTip.ROUND)
            vm.paintTool = com.ovaviewer.app.paint.PaintTool.FREEHAND
        }
        Tile("🎨", "Mix", mixingOpen) { onMixing(!mixingOpen) }
        // 🎮 the painting shown from the graphics card (off: drawn as before)
        Tile("🎮", "GPU canvas", RealPaint.gpuCanvas) {
            RealPaint.changeGpuCanvas(!RealPaint.gpuCanvas)
            vm.message = if (RealPaint.gpuCanvas)
                "🎮 GPU canvas on (not with effects over the canvas: then as before)"
            else "GPU canvas off"
        }
        // 🎮 ... and the strokes laid there (Bristles, Round, Texture, their Erase)
        Tile("🖌", "GPU brush", RealPaint.gpuBrushes && RealPaint.gpuCanvas, enabled = RealPaint.gpuCanvas) {
            RealPaint.changeGpuBrushes(!RealPaint.gpuBrushes)
            vm.message = if (RealPaint.gpuBrushes) "🖌 Bristles, Round and Texture are laid by the graphics card"
                else "Brushes laid as before"
        }
    }

    Section("Paint")
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        val drying = RealPaint.dryS > 0
        Tile("👁", "Wet", RealPaint.wetView, enabled = drying) { RealPaint.changeWetView(!RealPaint.wetView) }
        Tile("🌬", "Dry all", false, enabled = drying) {
            doc.wet.dryAll(); vm.message = "🌬 All paint is dry: the next strokes lie over it"
        }
        // 💦 water on the canvas: all paint wet, strokes bleed into it as the finger lifts
        Tile("💦", "Wet canvas", RealPaint.wetCanvas) {
            RealPaint.changeWetCanvas(!RealPaint.wetCanvas)
            if (RealPaint.wetCanvas) vm.message = "💦 Wet canvas: paint stays wet and bleeds into the canvas (Water: how far)"
        }
    }
    if (RealPaint.wetCanvas) ReleaseSlider("Water", RealPaint.water, 5..100) { RealPaint.changeWater(it) }
    Text("💧 Dries", style = MaterialTheme.typography.bodyMedium, modifier = Modifier.padding(top = 6.dp))
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        RealPaint.DRY.forEach { (v, label) ->
            FilterChip(selected = RealPaint.dryS == v, onClick = { RealPaint.changeDry(v) }, label = { Text(label) })
        }
    }
    Text("🖌 Paint (the brush runs out)", style = MaterialTheme.typography.bodyMedium)
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        RealPaint.LOAD.forEach { (v, label) ->
            FilterChip(selected = RealPaint.load == v, onClick = { RealPaint.changeLoad(v) }, label = { Text(label) })
        }
    }

    Section("Canvas")
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        CanvasTile("", "Off", vm)
        RealPaint.KINDS.forEach { CanvasTile(it.key, it.label, vm) }
    }
    // 🎨 the sheet's colour: the grey under the texture - a sketch's or Studio's canvas takes
    // the brush colour at once (pick it from the colour box first); every new one starts on it
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp),
        modifier = Modifier.padding(top = 6.dp)) {
        Text("Colour", style = MaterialTheme.typography.bodyMedium)
        // (a tap: the colour box, picking for the canvas - see PaintScreen's canvasPick)
        Box(
            Modifier.size(width = 46.dp, height = 26.dp).clip(RoundedCornerShape(6.dp))
                .background(Color(RealPaint.canvasColour))
                .border(1.dp, Color(0xFF8A9096), RoundedCornerShape(6.dp))
                .clickable(onClick = onCanvasColour),
        )
        OutlinedButton(onClick = {
            val own = RealPaint.changeCanvasColour(vm.brushColour, doc)
            vm.message = if (own) "🎨 The canvas sheet takes the brush colour"
                else "🎨 Canvas colour kept for sketches and Studio (this is a picture, not a sheet)"
        }) { Text("🖌 Brush colour") }
    }
    val weave = RealPaint.weave.isNotEmpty()
    // Strength: a slider, any amount; applied as it is let go (each change shows the layers again)
    var drag by remember { mutableFloatStateOf(-1f) }
    val shown = if (drag >= 0f) drag else RealPaint.strength.toFloat()
    Text("Strength  ${shown.roundToInt()}%", style = MaterialTheme.typography.bodyMedium,
        color = if (weave) Color.Unspecified else Color.Gray)
    Slider(
        value = shown, onValueChange = { drag = it }, valueRange = 5f..100f, enabled = weave,
        onValueChangeFinished = { if (drag >= 0f) RealPaint.changeStrength(drag.roundToInt()); drag = -1f },
    )
    // 🧵 Scale: the threads bigger or finer than the canvas kind's own
    ReleaseSlider("Scale", RealPaint.scale, 25..400, enabled = weave) { RealPaint.changeScale(it) }
    FilterChip(
        selected = RealPaint.tooth, enabled = weave, onClick = { RealPaint.changeTooth(!RealPaint.tooth) },
        label = { Text("🧵 Thin paint catches on the threads") },
    )
    Spacer(Modifier.size(8.dp))
}

/** A slider whose value is applied when it is let go (each change shows the layers again). */
@Composable
private fun ReleaseSlider(label: String, value: Int, range: IntRange, enabled: Boolean = true, onSet: (Int) -> Unit) {
    var drag by remember { mutableFloatStateOf(-1f) }
    val shown = if (drag >= 0f) drag else value.toFloat()
    Text("$label  ${shown.roundToInt()}%", style = MaterialTheme.typography.bodyMedium,
        color = if (enabled) Color.Unspecified else Color.Gray)
    Slider(
        value = shown, onValueChange = { drag = it }, enabled = enabled,
        valueRange = range.first.toFloat()..range.last.toFloat(),
        onValueChangeFinished = { if (drag >= 0f) onSet(drag.roundToInt()); drag = -1f },
    )
}

@Composable
private fun Tile(emoji: String, label: String, on: Boolean, enabled: Boolean = true, onClick: () -> Unit) {
    Column(
        Modifier
            .size(width = 68.dp, height = 62.dp)
            .clip(RoundedCornerShape(8.dp))
            .border(1.dp, if (on) ACCENT else Color(0xFF3C3F43), RoundedCornerShape(8.dp))
            .clickable(enabled = enabled, onClick = onClick)
            .padding(4.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center,
    ) {
        val a = if (enabled) 1f else 0.35f
        Text(emoji, fontSize = 24.sp, color = Color.White.copy(alpha = a))
        Text(label, fontSize = 11.sp, color = (if (on) Color.White else Color(0xFFD6D8DB)).copy(alpha = a))
    }
}

/** A canvas as a little picture of itself (Off: the plain grey). */
@Composable
private fun CanvasTile(key: String, label: String, vm: ViewerViewModel) {
    val on = RealPaint.weave == key
    val img = remember(key, RealPaint.canvasColour) { RealPaint.swatch(key, 92, 60).asImageBitmap() }
    Column(
        Modifier
            .width(72.dp)
            .clip(RoundedCornerShape(8.dp))
            .border(1.dp, if (on) ACCENT else Color(0xFF3C3F43), RoundedCornerShape(8.dp))
            .clickable { if (key.isEmpty() || vm.allow(com.ovaviewer.app.Feature.REAL_PAINT)) RealPaint.changeWeave(key) }
            .padding(4.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Image(img, label, Modifier.fillMaxWidth().aspectRatio(92f / 60f).clip(RoundedCornerShape(4.dp)))
        Text(label, fontSize = 11.sp, color = if (on) Color.White else Color(0xFFD6D8DB))
    }
}

// -- 🎨 the mixing palette ----------------------------------------------------------------

/**
 * A slab to mix paint on (the desktop's mixing palette): drag to lay the brush colour - dragged
 * into paint already there it mixes like paint (Pigment: blue into yellow gives green). "Mix
 * only" mixes what is there without new colour, as a knife on the palette; a long press takes
 * the colour under the finger as the brush colour. The slab is a neutral mid grey (values read
 * true on it) and is kept between runs.
 */
internal object MixSlab {
    const val W = 360
    const val H = 228
    val bmp: Bitmap by lazy { Bitmap.createBitmap(W, H, Bitmap.Config.ARGB_8888) }
    private var file: File? = null
    private var loaded = false

    fun load(dir: File) {
        if (loaded) return
        loaded = true
        file = File(dir, "mixing_palette.png")
        file?.takeIf { it.exists() }?.let { f ->
            android.graphics.BitmapFactory.decodeFile(f.path)?.let { b ->
                if (b.width == W && b.height == H) android.graphics.Canvas(bmp).drawBitmap(b, 0f, 0f, null)
            }
        }
    }

    fun save() = runCatching { file?.outputStream()?.use { bmp.compress(Bitmap.CompressFormat.PNG, 100, it) } }

    fun clear() { bmp.eraseColor(0); save() }

    private val px = IntArray(W * H)

    /** What is under a disc (straight colour, alpha-weighted), and how covered it is. */
    fun under(x: Float, y: Float, r: Float): Pair<Int, Float>? {
        val x0 = (x - r).toInt().coerceIn(0, W - 1); val x1 = (x + r).toInt().coerceIn(0, W - 1)
        val y0 = (y - r).toInt().coerceIn(0, H - 1); val y1 = (y + r).toInt().coerceIn(0, H - 1)
        val w = x1 - x0 + 1; val h = y1 - y0 + 1
        bmp.getPixels(px, 0, w, x0, y0, w, h)
        var sr = 0f; var sg = 0f; var sb = 0f; var sa = 0f
        for (i in 0 until w * h) {
            val c = px[i]; val a = (c ushr 24) / 255f
            if (a <= 0f) continue
            sr += ((c shr 16) and 255) * a; sg += ((c shr 8) and 255) * a; sb += (c and 255) * a; sa += a
        }
        if (sa <= 1e-3f) return null
        val c = (0xFF shl 24) or ((sr / sa).roundToInt() shl 16) or ((sg / sa).roundToInt() shl 8) or (sb / sa).roundToInt()
        return c to sa / (w * h)
    }

    /** A soft dab of [colour] at ([x], [y]), mixed like paint into what is there. */
    fun dab(x: Float, y: Float, r: Float, colour: Int) {
        val x0 = (x - r - 1).toInt().coerceIn(0, W - 1); val x1 = (x + r + 1).toInt().coerceIn(0, W - 1)
        val y0 = (y - r - 1).toInt().coerceIn(0, H - 1); val y1 = (y + r + 1).toInt().coerceIn(0, H - 1)
        val w = x1 - x0 + 1; val h = y1 - y0 + 1
        bmp.getPixels(px, 0, w, x0, y0, w, h)
        for (j in 0 until h) for (i in 0 until w) {
            val d = hypot(x0 + i - x, y0 + j - y) / max(1f, r)
            val a = ((1f - d) * 3f).coerceIn(0f, 1f) * 0.85f
            if (a <= 0f) continue
            val k = j * w + i
            val old = px[k]; val oa = (old ushr 24) / 255f
            val na = a + oa * (1f - a)
            // over wet paint a dab blends in rather than covering it (OVER_WET, as the desktop's)
            val laid = a * (1f - 0.6f * oa)
            val share = if (na > 0f) laid / na else 1f
            val mixed = if (oa <= 0f) colour else Pigment.mix(old or (0xFF shl 24), colour, share)
            px[k] = ((na * 255f).roundToInt().coerceIn(0, 255) shl 24) or (mixed and 0xFFFFFF)
        }
        bmp.setPixels(px, 0, w, x0, y0, w, h)
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun MixingPalette(vm: ViewerViewModel) {
    val context = androidx.compose.ui.platform.LocalContext.current
    remember { MixSlab.load(context.filesDir); 0 }
    var rev by remember { mutableIntStateOf(0) }
    var dab by remember { mutableFloatStateOf(14f) }
    var mixOnly by remember { mutableIntStateOf(0) }
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        FilterChip(selected = mixOnly == 1, onClick = { mixOnly = 1 - mixOnly }, label = { Text("Mix only") })
        OutlinedButton(onClick = { MixSlab.clear(); rev++ }) { Text("🧽 Clean") }
    }
    Text("Dab  ${dab.roundToInt()}", style = MaterialTheme.typography.bodyMedium)
    Slider(value = dab, onValueChange = { dab = it }, valueRange = 4f..40f)
    Canvas(
        Modifier
            .fillMaxWidth()
            .aspectRatio(MixSlab.W.toFloat() / MixSlab.H)
            .clip(RoundedCornerShape(6.dp))
            .pointerInput(Unit) {
                // The slab sits in a panel that scrolls: taken in the Main pass, a drag was the
                // panel's (its scroll consumed the moves - positionChange() came back zero, so
                // nothing was laid, only a tap's dab). Taken in the Initial pass and consumed
                // here, the moves are the slab's; the panel keeps still under the finger.
                awaitEachGesture {
                    val down = awaitFirstDown(pass = androidx.compose.ui.input.pointer.PointerEventPass.Initial)
                    down.consume()
                    val kx = MixSlab.W / size.width.toFloat(); val ky = MixSlab.H / size.height.toFloat()
                    fun slab(o: Offset) = Offset(o.x * kx, o.y * ky)
                    val start = slab(down.position)
                    val t0 = down.uptimeMillis
                    var moved = 0f
                    var carried: Int? = if (mixOnly == 1) null else vm.brushColour
                    var last = start
                    var picked = false
                    fun lay(p: Offset) {
                        val got = MixSlab.under(p.x, p.y, max(1.5f, dab * 0.3f))
                        val c = carried
                        if (c == null) { if (got == null) return; carried = got.first }
                        else if (got != null) carried = Pigment.mix(c, got.first, 0.45f * got.second)
                        MixSlab.dab(p.x, p.y, dab, carried!!)
                        rev++
                    }
                    while (true) {
                        val ch = awaitPointerEvent(androidx.compose.ui.input.pointer.PointerEventPass.Initial).changes.firstOrNull() ?: break
                        val p = slab(ch.position)
                        if (!ch.pressed) break
                        moved += ch.positionChangeIgnoreConsumed().getDistance()
                        if (!picked && moved < 6f && ch.uptimeMillis - t0 > 450) {
                            // a long press: the colour there becomes the brush colour
                            MixSlab.under(p.x, p.y, 2f)?.takeIf { it.second > 0.05f }?.let {
                                vm.pickColour(it.first); vm.message = "🎨 Brush colour from the mixing palette"
                            }
                            picked = true
                        }
                        if (picked) { ch.consume(); continue }
                        if (moved >= 6f) {
                            val d = hypot(p.x - last.x, p.y - last.y)
                            val step = max(1f, dab * 0.25f)
                            var tt = step
                            while (tt <= d) { lay(Offset(last.x + (p.x - last.x) * tt / d, last.y + (p.y - last.y) * tt / d)); tt += step }
                            if (d >= step) last = p
                        }
                        ch.consume()
                    }
                    if (!picked && moved < 6f) lay(start)        // a tap: one dab
                    MixSlab.save()
                }
            }
    ) {
        rev
        drawRect(Color(0xFF808080))
        drawImage(
            MixSlab.bmp.asImageBitmap(), srcOffset = IntOffset.Zero, srcSize = IntSize(MixSlab.W, MixSlab.H),
            dstOffset = IntOffset.Zero, dstSize = IntSize(size.width.roundToInt(), size.height.roundToInt()),
        )
    }
    Text("Drag: lay the brush colour and mix · Mix only: mix what is there · Long press: take the colour",
        fontSize = 11.sp, color = Color(0xFF8D9298), modifier = Modifier.padding(top = 4.dp))
}
