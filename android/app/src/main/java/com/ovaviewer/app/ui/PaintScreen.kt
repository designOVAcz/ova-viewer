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
private class PaintView {
    var zoom by mutableFloatStateOf(1f)
    var panX by mutableFloatStateOf(0f)
    var panY by mutableFloatStateOf(0f)
    var boxW by mutableFloatStateOf(0f)
    var boxH by mutableFloatStateOf(0f)
    /** Room taken at the bottom (an open panel): the picture fits, and sits, above it. */
    var bottomInset by mutableFloatStateOf(0f)
    /** Room taken on the right (an open panel in landscape): the picture fits to its left. */
    var rightInset by mutableFloatStateOf(0f)

    private val availH get() = (boxH - bottomInset).coerceAtLeast(1f)
    private val availW get() = (boxW - rightInset).coerceAtLeast(1f)

    // ◧ Studio: the canvas and the picture make one sheet - side by side on a wide screen
    // (landscape), one above the other on a tall one (portrait); the canvas first, as on the
    // desktop. Zoom and move take the sheet as one.
    /** Studio's halves one above the other (the screen is taller than wide). */
    fun stacked() = boxH > boxW
    private fun gap(doc: PaintDoc) = kotlin.math.max(8f, kotlin.math.max(doc.width, doc.height) * 0.025f)
    /** Studio with its picture shown (hidden, the study alone fills the screen). */
    var refShown by mutableStateOf(true)
    private fun twoUp(doc: PaintDoc) = doc.isStudio && refShown
    private fun sheetW(doc: PaintDoc) = if (twoUp(doc) && !stacked()) doc.width * 2 + gap(doc) else doc.width.toFloat()
    private fun sheetH(doc: PaintDoc) = if (twoUp(doc) && stacked()) doc.height * 2 + gap(doc) else doc.height.toFloat()
    // Studio fits its sheet between the bars (both halves in sight); painting a picture
    // alone keeps the whole screen, bars over it, as before
    var padTop by mutableFloatStateOf(0f)
    var padBottom by mutableFloatStateOf(0f)
    var padLeft by mutableFloatStateOf(0f)
    private fun pt(doc: PaintDoc) = if (twoUp(doc)) padTop else 0f
    private fun pb(doc: PaintDoc) = if (twoUp(doc) && bottomInset == 0f) padBottom else 0f
    private fun pl(doc: PaintDoc) = if (twoUp(doc)) padLeft else 0f
    private fun aW(doc: PaintDoc) = (availW - pl(doc)).coerceAtLeast(1f)
    private fun aH(doc: PaintDoc) = (availH - pt(doc) - pb(doc)).coerceAtLeast(1f)
    private fun fit(doc: PaintDoc) = if (boxW <= 0f) 1f else min(aW(doc) / sheetW(doc), aH(doc) / sheetH(doc))

    /** The whole sheet on screen (the canvas alone, outside Studio). */
    fun sheetRect(doc: PaintDoc): Rect {
        val cw = sheetW(doc) * fit(doc) * zoom
        val ch = sheetH(doc) * fit(doc) * zoom
        val left = pl(doc) + (aW(doc) - cw) / 2 + panX
        val top = pt(doc) + (aH(doc) - ch) / 2 + panY
        return Rect(left, top, left + cw, top + ch)
    }

    /** The canvas (the picture being painted) on screen. */
    fun rect(doc: PaintDoc): Rect {
        val s = sheetRect(doc)
        val k = s.width / sheetW(doc)
        return Rect(s.left, s.top, s.left + doc.width * k, s.top + doc.height * k)
    }

    /** ◧ Studio: the picture beside the canvas, on screen (null outside Studio). */
    fun refRect(doc: PaintDoc): Rect? {
        if (!twoUp(doc)) return null
        val s = sheetRect(doc)
        val k = s.width / sheetW(doc)
        val w = doc.width * k; val h = doc.height * k
        return if (stacked()) Rect(s.left, s.bottom - h, s.left + w, s.bottom)
        else Rect(s.right - w, s.top, s.right, s.top + h)
    }

    /** Screen pixels per picture pixel. */
    fun scale(doc: PaintDoc) = rect(doc).width / doc.width

    /** A screen point in picture pixels. */
    fun toDoc(doc: PaintDoc, p: Offset): Offset {
        val r = rect(doc)
        return Offset((p.x - r.left) / r.width * doc.width, (p.y - r.top) / r.height * doc.height)
    }

    /** ◧ Studio: a screen point on the picture's half, in picture pixels (as on the canvas). */
    fun refToDoc(doc: PaintDoc, p: Offset): Offset {
        val r = refRect(doc) ?: return toDoc(doc, p)
        return Offset((p.x - r.left) / r.width * doc.width, (p.y - r.top) / r.height * doc.height)
    }

    /** Two-finger pinch and move: the picture point under the fingers stays under them. */
    fun transform(doc: PaintDoc, centroid: Offset, zoomChange: Float, pan: Offset) {
        if (centroid == Offset.Unspecified) return
        val r = sheetRect(doc)
        val fx = (centroid.x - r.left) / r.width
        val fy = (centroid.y - r.top) / r.height
        zoom = (zoom * zoomChange).coerceIn(0.5f, 24f)
        val cw = sheetW(doc) * fit(doc) * zoom
        val ch = sheetH(doc) * fit(doc) * zoom
        val left = centroid.x + pan.x - fx * cw
        val top = centroid.y + pan.y - fy * ch
        panX = left - pl(doc) - (aW(doc) - cw) / 2
        panY = top - pt(doc) - (aH(doc) - ch) / 2
    }

    fun reset() { zoom = 1f; panX = 0f; panY = 0f }
}

/** (REAL: 🧴 Real paint; MIX: its 🎨 mixing palette) */
private enum class PaintPanel { BRUSH, LAYERS, GUIDES, EFFECTS, REAL, MIX }

private fun pressureOf(c: PointerInputChange): Float =
    if (c.type == PointerType.Stylus || c.type == PointerType.Eraser) c.pressure.coerceIn(0.05f, 1f) else 0.9f

private const val HOLD_TO_PICK_MS = 450L

@OptIn(ExperimentalLayoutApi::class, ExperimentalComposeUiApi::class)
@Composable
fun PaintScreen(vm: ViewerViewModel, onBack: () -> Unit) {
    BackHandler(onBack = onBack)
    val doc = vm.paintDoc
    if (doc == null) {
        LaunchedEffect(Unit) { onBack() }
        return
    }
    val view = remember(doc) { PaintView() }
    var panel by remember { mutableStateOf<PaintPanel?>(null) }
    // panels popped out as floating windows (several at once, the picture whole)
    val floating = remember { mutableStateListOf<PaintPanel>() }
    // 🔪 the knife lays thick paint: its layer lit as impasto (once, for a flat layer), so the
    // ridges along its edges stand up - as the desktop's _knife_impasto
    LaunchedEffect(vm.brush.mode, doc.active) {
        if (vm.brush.mode == com.ovaviewer.app.paint.BrushMode.KNIFE) doc.activeLayer?.let { l ->
            if (!l.impasto) {
                l.impasto = true; l.impastoDepth = 0.85f; l.impastoGloss = 0.35f
                doc.touched()
                vm.message = "🔪 ⛰ Palette knife: impasto on for this layer, so the paint stands up (Layers to change)"
            }
        }
    }
    // 👁 the wet paint's sheen fades as it dries: drawn again every second while shown
    var wetTick by remember { androidx.compose.runtime.mutableIntStateOf(0) }
    LaunchedEffect(RealPaint.wetView, RealPaint.dryS) {
        while (RealPaint.wetView && RealPaint.dryS > 0) { kotlinx.coroutines.delay(1000); wetTick++ }
    }
    val edgeScope = androidx.compose.runtime.rememberCoroutineScope()
    fun open(p: PaintPanel) { if (p !in floating) panel = p }
    var colourOpen by remember { mutableStateOf(false) }
    // 🎨 the colour box picking for the canvas sheet (Real → Colour): the brush colour is kept
    // meanwhile, the box shows and sets the canvas's, and the brush colour comes back when it closes
    var canvasPick by remember { mutableStateOf<Int?>(null) }
    var canvasPickReopen by remember { mutableStateOf(false) }     // (the Real panel gave way: back after)
    LaunchedEffect(vm.brushColour, colourOpen) {
        val kept = canvasPick ?: return@LaunchedEffect
        if (colourOpen) RealPaint.changeCanvasColour(vm.brushColour, doc)
        else {
            vm.setColour(kept); canvasPick = null
            if (canvasPickReopen) { canvasPickReopen = false; open(PaintPanel.REAL) }
        }
    }
    var tipsOpen by remember { mutableStateOf(false) }
    var toolsOpen by remember { mutableStateOf(false) }
    var knobOptions by remember { mutableStateOf<KnobOptions?>(null) }
    // a line / shape being drawn (picture pixels); laid when the finger lifts
    var draft by remember { mutableStateOf<ShapeDraft?>(null) }
    var picking by remember { mutableStateOf(false) }      // the Pick button: on until tapped again, every touch takes a colour
    // (a brush or tool chosen: painting again, Pick off)
    LaunchedEffect(vm.brush.mode, vm.brush.tip, vm.paintTool) { picking = false }
    var cursor by remember { mutableStateOf<Offset?>(null) }
    var loupe by remember { mutableStateOf<Pair<Offset, Int>?>(null) }   // press-and-hold eyedropper
    // the colour just picked: a square with its code where it was picked, for a moment
    var settingsOpen by remember { mutableStateOf(false) }
    var pickedSwatch by remember { mutableStateOf<Pair<Offset, Int>?>(null) }
    LaunchedEffect(pickedSwatch) { if (pickedSwatch != null) { kotlinx.coroutines.delay(1800); pickedSwatch = null } }
    var sizePreview by remember { mutableStateOf(false) }
    val config = LocalConfiguration.current
    val landscape = config.orientation == Configuration.ORIENTATION_LANDSCAPE
    val density = LocalDensity.current.density
    // an open panel takes the bottom (portrait) or the right side (landscape)
    view.bottomInset = if (panel != null && !landscape) config.screenHeightDp * 0.42f * density else 0f
    view.rightInset = if (panel != null && landscape) config.screenWidthDp * PANEL_SIDE_SHARE * density else 0f
    // Studio: the room the bars take (top bar; paint bar and buttons below, or the rail on the left)
    view.refShown = vm.studioRefShown
    view.padTop = (if (landscape) 56f else 96f) * density
    view.padBottom = (if (landscape) 96f else 176f) * density
    view.padLeft = (if (landscape) 88f else 0f) * density

    val brushNow by rememberUpdatedState(vm.brush)
    val colourNow by rememberUpdatedState(vm.brushColour)
    val pickingNow by rememberUpdatedState(picking)
    val colourOpenNow by rememberUpdatedState(colourOpen || tipsOpen || toolsOpen || knobOptions != null)
    val toolNow by rememberUpdatedState(vm.paintTool)
    val snapNow by rememberUpdatedState(vm.shapeSnap)
    val guideNow by rememberUpdatedState(vm.shapeGuide)
    // 💧 Pick with the effects showing: the colour as it shows on the screen (the effects, the
    // groups, the rules... on the picture or the canvas, whichever half they go over), read
    // back from this window (PixelCopy: the app's own window, nothing else on the screen)
    val fxShowNow by rememberUpdatedState(!vm.effects.off && (vm.effects.active || (vm.lut != null && vm.effects.lutStrength > 0f)))
    val hostView = androidx.compose.ui.platform.LocalView.current
    var boxInWindow by remember { mutableStateOf(Offset.Zero) }
    /** The colour shown at [p] (the box's px) to [done] - [plain] (the picture's own) when no effects show or it can't be read. */
    fun shownAt(p: Offset, plain: Int, done: (Int) -> Unit) {
        val window = generateSequence(hostView.context) { (it as? android.content.ContextWrapper)?.baseContext }
            .filterIsInstance<android.app.Activity>().firstOrNull()?.window
        if (!fxShowNow || window == null) { done(plain); return }
        val x = (boxInWindow.x + p.x).toInt().coerceIn(0, maxOf(0, hostView.rootView.width - 1))
        val y = (boxInWindow.y + p.y).toInt().coerceIn(0, maxOf(0, hostView.rootView.height - 1))
        val one = android.graphics.Bitmap.createBitmap(1, 1, android.graphics.Bitmap.Config.ARGB_8888)
        try {
            android.view.PixelCopy.request(window, android.graphics.Rect(x, y, x + 1, y + 1), one, { r ->
                done(if (r == android.view.PixelCopy.SUCCESS) one.getPixel(0, 0) else plain)
            }, android.os.Handler(android.os.Looper.getMainLooper()))
        } catch (t: Throwable) { done(plain) }
    }
    /** The loupe at [p]: the picture's colour at once, the shown one a frame later. */
    fun loupeAt(p: Offset, plain: Int) {
        loupe = p to plain
        shownAt(p, plain) { c -> if (loupe?.first == p) loupe = p to c }
    }
    /** Take the colour at [p] (as shown) as the brush colour. */
    fun pickAt(p: Offset, plain: Int) = shownAt(p, plain) { c -> vm.pickColour(c); pickedSwatch = p to c }

    // ⛰ Impasto layers lit again a moment after their paint or settings change (off the main
    // thread; the paint shows flat while it is being laid)
    LaunchedEffect(doc) {
        snapshotFlow {
            doc.version.toLong() * 31 + doc.layers.sumOf { if (it.impasto) it.impastoKey() + 7 else 0L }
        }.conflate().collect {
            // (throttled, not restarted: along a stroke the relief follows every ~120 ms over
            // the new piece alone - restarted at each change it waited for the pen to stop,
            // then lit the whole stroke's box at once: ~100 ms, a visible delay)
            for (l in doc.layers.toList()) {
                if (!l.impasto || l.litKey == l.impastoKey()) continue
                val key = l.impastoKey()
                val w = l.bitmap.width; val h = l.bitmap.height
                val depth = l.impastoDepth; val gloss = l.impastoGloss
                // (🧵 a new canvas: all of it lit again, with its tooth)
                val settings = (depth * 99).toInt() * 100 + (gloss * 99).toInt() + RealPaint.canvasGen * 10000
                // Only what the strokes since the last lighting changed is read and lit again
                // (their box, grown by the lighting's reach) - the whole layer the first time,
                // when depth / gloss / the canvas change, or after a change no stroke made
                // (undo, merge: LayerTiles saw it, litWhole). Reading, diffing and relighting
                // the whole layer, and a new full-size bitmap for the card, took ~150 ms a stroke
                // on 2048 x 1536 - the lit paint now lives in a layer of its own, written and
                // sent to the card in tiles like the paint itself.
                val whole = l.litSrc == null || l.litPx == null || l.litSrc!!.size != w * h || l.litSettings != settings || l.litWhole
                val tx0 = l.lx0; val ty0 = l.ly0; val tx1 = l.lx1; val ty1 = l.ly1       // (taken; cleared when this lands)
                val bx0: Int; val by0: Int; val bx1: Int; val by1: Int
                if (whole) { bx0 = 0; by0 = 0; bx1 = w - 1; by1 = h - 1 }
                else {
                    bx0 = maxOf(0, tx0 - Impasto.REACH); by0 = maxOf(0, ty0 - Impasto.REACH)
                    bx1 = minOf(w - 1, tx1 + Impasto.REACH); by1 = minOf(h - 1, ty1 + Impasto.REACH)
                }
                if (bx1 < bx0 || by1 < by0) { if (l.impastoKey() == key) l.litKey = key; continue }
                val bw = bx1 - bx0 + 1; val bh = by1 - by0 + 1
                val lit = ImpastoWork.mutex.withLock {
                    withContext(Dispatchers.Default) {
                        var prev = l.litSrc; var out = l.litPx
                        if (whole) {
                            prev = IntArray(w * h).also { l.bitmap.getPixels(it, 0, w, 0, 0, w, h) }
                            RealPaint.applyTooth(prev, w, h, 0, 0, w, h)       // 🧵 thin paint off the gaps
                            out = IntArray(w * h)
                            Impasto.light(prev, w, h, depth, gloss, out)
                        } else {
                            val piece = IntArray(bw * bh).also { l.bitmap.getPixels(it, 0, bw, bx0, by0, bw, bh) }
                            RealPaint.applyTooth(piece, bw, bh, bx0, by0, w, h)
                            for (j in 0 until bh) System.arraycopy(piece, j * bw, prev!!, (by0 + j) * w + bx0, bw)
                            Impasto.light(prev!!, w, h, depth, gloss, out!!, intArrayOf(bx0, by0, bx1, by1))
                        }
                        l.litSrc = prev; l.litPx = out; l.litSettings = settings
                        out!!
                    }
                }
                // into the lit layer's bitmap (here, on the main thread: the canvas draws it), where it changed
                val ll: com.ovaviewer.app.paint.PaintLayer = l.litLayer
                    ?: com.ovaviewer.app.paint.PaintLayer("lit", Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)).also {
                    it.noTooth = true; l.litLayer = it
                }
                ll.bitmap.setPixels(lit, by0 * w + bx0, w, bx0, by0, bw, bh)
                if (whole) ll.damageFull = true else ll.damage(bx0, by0, bx0 + bw, by0 + bh)
                ll.knownGen = ll.bitmap.generationId
                l.litImage = ll.image
                if (l.lx0 == tx0 && l.ly0 == ty0 && l.lx1 == tx1 && l.ly1 == ty1) {
                    l.lx0 = Int.MAX_VALUE; l.ly0 = Int.MAX_VALUE; l.lx1 = -1; l.ly1 = -1
                }
                l.litWhole = false
                if (l.impastoKey() == key) l.litKey = key
            }
            delay(120)
        }
    }

    val rules = rememberRules(doc.reference ?: doc.source, vm.effects)
    // Colour groups take their palette from the picture being painted (as the steps before them leave it)
    val palette = rememberPalette(doc.reference ?: doc.source, vm.effects, vm.lut, rules)

    Box(
        Modifier
            .fillMaxSize()
            .background(Color(0xFF1B1B1B))
            .onSizeChanged { view.boxW = it.width.toFloat(); view.boxH = it.height.toFloat() }
            .onGloballyPositioned { boxInWindow = it.positionInWindow() }
    ) {
        // ◧ Studio: the picture beside the canvas on a layer of its own, so the effects can go
        // over the canvas alone, the picture alone or both (Effects → Studio)
        // (◧✨← Canvas instead only while effects show: off - e.g. after 📸 burning them into a
        // layer - the study is no study but the picture itself on the canvas; the canvas then)
        val effectsShow = !vm.effects.off && (vm.effects.active || (vm.lut != null && vm.effects.lutStrength > 0f))
        val target = if (!doc.isStudio) StudioFx.BOTH
            else if (vm.effects.studioTarget == StudioFx.INSTEAD && !effectsShow) StudioFx.BOTH
            else vm.effects.studioTarget
        if (doc.isStudio) {
            Canvas(
                Modifier
                    .fillMaxSize()
                    .then(if (target == StudioFx.BOTH || target == StudioFx.PICTURE)
                        Modifier.mediaEffects(vm.effects, vm.lut, if (vm.effects.groups) palette else null, rules)
                    else Modifier)
            ) {
                val r = view.rect(doc)
                val q = if (r.width / doc.width > 2f) FilterQuality.None else FilterQuality.Low
                view.refRect(doc)?.let { rr ->
                    doc.referenceImage?.let { img ->
                        drawImage(
                            img, dstOffset = IntOffset(rr.left.roundToInt(), rr.top.roundToInt()),
                            dstSize = IntSize(rr.width.roundToInt().coerceAtLeast(1), rr.height.roundToInt().coerceAtLeast(1)),
                            filterQuality = q,
                        )
                    }
                }
            }
        }
        // ◧✨← Canvas instead: the picture through the effects, on the canvas half, under the paint
        if (doc.isStudio && target == StudioFx.INSTEAD) {
            Canvas(
                Modifier
                    .fillMaxSize()
                    .mediaEffects(vm.effects, vm.lut, if (vm.effects.groups) palette else null, rules)
            ) {
                val r = view.rect(doc)
                val q = if (r.width / doc.width > 2f) FilterQuality.None else FilterQuality.Low
                doc.referenceImage?.let { img ->
                    drawImage(
                        img, dstOffset = IntOffset(r.left.roundToInt(), r.top.roundToInt()),
                        dstSize = IntSize(r.width.roundToInt().coerceAtLeast(1), r.height.roundToInt().coerceAtLeast(1)),
                        filterQuality = q,
                    )
                }
            }
        }
        // The picture and its layers (with the view effects), and the painting gestures:
        // one finger paints; two fingers zoom and move (a quick two-finger tap undoes);
        // press and hold picks a colour.
        Canvas(
            Modifier
                .fillMaxSize()
                .then(if (target == StudioFx.BOTH || target == StudioFx.CANVAS)
                    Modifier.mediaEffects(vm.effects, vm.lut, if (vm.effects.groups) palette else null, rules)
                else Modifier)
                .pointerInput(doc) {
                    awaitEachGesture {
                        val down = awaitFirstDown(requireUnconsumed = false)
                        if (colourOpenNow) {
                            // a touch on the picture closes the colour / texture box (and paints nothing)
                            colourOpen = false
                            tipsOpen = false
                            toolsOpen = false
                            knobOptions = null
                            down.consume()
                            do {
                                val e = awaitPointerEvent()
                                e.changes.forEach { it.consume() }
                            } while (e.changes.any { it.pressed })
                            return@awaitEachGesture
                        }
                        fun sample(p: Offset): Int {
                            // Studio: on the picture's half, the picture's colour
                            val rr = view.refRect(doc)
                            val ref = doc.reference
                            if (rr != null && ref != null && rr.contains(p)) {
                                val x = ((p.x - rr.left) / rr.width * ref.width).toInt().coerceIn(0, ref.width - 1)
                                val y = ((p.y - rr.top) / rr.height * ref.height).toInt().coerceIn(0, ref.height - 1)
                                return ref.getPixel(x, y)
                            }
                            val q = view.toDoc(doc, p)
                            return doc.colourAt(q.x.toInt(), q.y.toInt())
                        }
                        if (pickingNow) {
                            // Pick stays on (tap Pick again to paint): every touch takes a colour -
                            // shown live under the finger as it slides, taken where it lifts
                            var at = down.position
                            var got = sample(at)
                            loupeAt(at, got)
                            down.consume()
                            do {
                                val e = awaitPointerEvent()
                                e.changes.firstOrNull { it.pressed }?.let { c ->
                                    at = c.position
                                    got = sample(at)
                                    loupeAt(at, got)
                                }
                                e.changes.forEach { it.consume() }
                            } while (e.changes.any { it.pressed })
                            loupe = null
                            pickAt(at, got)
                            if (!vm.pickStays) picking = false      // one colour, then painting again
                            return@awaitEachGesture
                        }
                        val layer = doc.activeLayer
                        if (toolNow == PaintTool.TRANSFORM) {
                            // ⬚ Transform: one finger moves the layer, two scale and turn it (round
                            // where the fingers are) - the view stays put
                            if (layer == null || !layer.visible) {
                                vm.message = "The layer is hidden: show it to move it"
                                return@awaitEachGesture
                            }
                            down.consume()
                            while (true) {
                                val ev = awaitPointerEvent()
                                val pressed = ev.changes.filter { it.pressed }
                                if (pressed.isEmpty()) break
                                val k = view.rect(doc).width / doc.width       // screen px per picture px
                                if (pressed.size >= 2) {
                                    val c = view.toDoc(doc, ev.calculateCentroid(useCurrent = true))
                                    val pan = ev.calculatePan()
                                    doc.transformLayer(layer, pan.x / k, pan.y / k, ev.calculateZoom(), ev.calculateRotation(), c.x, c.y)
                                } else {
                                    val ch = pressed[0]
                                    val d = ch.position - ch.previousPosition
                                    if (d.x != 0f || d.y != 0f) doc.transformLayer(layer, d.x / k, d.y / k)
                                }
                                ev.changes.forEach { it.consume() }
                            }
                            return@awaitEachGesture
                        }
                        var mode = 0           // 0 not sure yet, 1 painting, 2 zoom / move, 3 picking a colour
                        var stroke: PaintStroke? = null
                        val p0 = down.position
                        var twoFingerStart = 0L
                        var twoFingerMoved = 0f
                        cursor = p0
                        var onRef = false      // Studio: a guide line drawn on the picture's half
                        fun docAt(p: Offset) = if (onRef) view.refToDoc(doc, p) else view.toDoc(doc, p)
                        fun begin(pos: Offset, pressure: Float) {
                            mode = 1
                            // A guide line (as the desktop's Studio): a line or shape drawn on the
                            // picture's half always is one (the picture is not painted on) - and
                            // on the canvas too with "Lines are guides" on. On no layer.
                            val onPicture = doc.isStudio && view.refRect(doc)?.contains(pos) == true
                            if (toolNow != PaintTool.FREEHAND && (guideNow || onPicture)) {
                                onRef = onPicture
                                val q = docAt(pos)
                                draft = ShapeDraft(toolNow, q, q, listOf(q), guide = true)
                                return
                            }
                            if (layer == null || !layer.visible) {
                                vm.message = "The layer is hidden: show it to paint on it"
                                return
                            }
                            // Studio: a touch on the picture's half paints nothing (the canvas is beside it)
                            if (doc.isStudio && view.refRect(doc)?.contains(pos) == true) return
                            val q = view.toDoc(doc, pos)
                            if (toolNow != PaintTool.FREEHAND) {
                                // a line / shape: drawn as a preview, laid on lift
                                draft = ShapeDraft(toolNow, q, q, listOf(q))
                                return
                            }
                            doc.snapshot(layer)
                            stroke = startStroke(doc, layer, brushNow, colourNow, q.x, q.y, pressure,
                                unit = doc.width / view.rect(doc).width.coerceAtLeast(1f), timeMs = down.uptimeMillis)
                        }
                        while (true) {
                            val ev = if (mode == 0) {
                                // Still and undecided: after a moment the touch becomes the eyedropper.
                                val waited = SystemClock.uptimeMillis() - down.uptimeMillis
                                withTimeoutOrNull(maxOf(1L, HOLD_TO_PICK_MS - waited)) { awaitPointerEvent() }
                            } else awaitPointerEvent()
                            if (ev == null) {
                                mode = 3
                                cursor = null
                                loupeAt(p0, sample(p0))
                                continue
                            }
                            val pressed = ev.changes.filter { it.pressed }
                            if (pressed.isEmpty()) break
                            if (mode == 3) {
                                val p = pressed[0].position
                                loupeAt(p, sample(p))
                                ev.changes.forEach { it.consume() }
                                continue
                            }
                            if (pressed.size >= 2) {
                                if (mode == 1 && stroke != null) { stroke = null; doc.undo() } // it was a pinch
                                draft = null
                                if (mode != 2) { twoFingerStart = pressed[0].uptimeMillis; twoFingerMoved = 0f }
                                mode = 2
                                cursor = null
                                val pan = ev.calculatePan()
                                val zoom = ev.calculateZoom()
                                twoFingerMoved += pan.getDistance() + abs(zoom - 1f) * 400f
                                view.transform(doc, ev.calculateCentroid(useCurrent = true), zoom, pan)
                                ev.changes.forEach { it.consume() }
                                continue
                            }
                            if (mode == 2) { ev.changes.forEach { it.consume() }; continue }
                            val ch = pressed[0]
                            cursor = ch.position
                            if (mode == 0) {
                                // wait for a real move: a second finger may follow (a pinch), or a hold (pick)
                                if ((ch.position - p0).getDistance() < 8f) continue
                                begin(p0, pressureOf(down))
                            }
                            draft?.let { d ->
                                val q = docAt(ch.position)
                                val end = if (snapNow) Shapes.snap(d.tool, d.a.toPointF(), q.toPointF()).toOffset() else q
                                draft = d.copy(b = end, lasso = if (d.tool == PaintTool.LASSO) d.lasso + q else d.lasso)
                            }
                            stroke?.let { s ->
                                // each point with its own touch time (they come several a frame)
                                val unit = doc.width / view.rect(doc).width.coerceAtLeast(1f)
                                for (h in ch.historical) {
                                    val q = view.toDoc(doc, h.position)
                                    s.at(h.uptimeMillis, unit)
                                    s.moveTo(q.x, q.y, pressureOf(ch))
                                }
                                val q = view.toDoc(doc, ch.position)
                                s.at(ch.uptimeMillis, unit)
                                s.moveTo(q.x, q.y, pressureOf(ch))
                                s.flush()       // shown once for the event's points (see Stroke.flush)
                            }
                            ch.consume()
                        }
                        when (mode) {
                            0 -> begin(p0, pressureOf(down))          // a tap: one dab
                            // a two-finger *tap* undoes: quick (under 0.35 s) and still. A slow,
                            // small pinch was taken for one - and took away the line just drawn
                            2 -> if (twoFingerStart > 0L && twoFingerMoved < 30f &&
                                SystemClock.uptimeMillis() - twoFingerStart < 350L) doc.undo()
                            3 -> loupe?.let { (p, c) -> pickAt(p, c) }
                        }
                        stroke?.end()
                        draft?.let { d ->
                            if (d.guide) {
                                val long = if (d.tool == PaintTool.LASSO) d.lasso.size >= 3 else (d.b - d.a).getDistance() >= 1f
                                if (long) doc.addGuide(
                                    GuideMark(d.tool, d.a.toPointF(), d.b.toPointF(), d.lasso.map { it.toPointF() }, colourNow),
                                )
                                return@let
                            }
                            layer?.let { l ->
                                Shapes.apply(
                                    doc, l, brushNow, colourNow, d.tool, vm.shapeFill,
                                    d.a.toPointF(), d.b.toPointF(), d.lasso.map { it.toPointF() },
                                )
                            }
                        }
                        draft = null
                        cursor = null
                        loupe = null
                    }
                }
        ) {
            doc.version   // redraw whenever the paint changes
            val r = view.rect(doc)
            val off = IntOffset(r.left.roundToInt(), r.top.roundToInt())
            val size = IntSize(r.width.roundToInt().coerceAtLeast(1), r.height.roundToInt().coerceAtLeast(1))
            // close up, show the picture's pixels as they are
            val q = if (r.width / doc.width > 2f) FilterQuality.None else FilterQuality.Low
            // (◧ the picture beside it is drawn under this, on its own layer - see above;
            // ◧✨← Canvas instead: the study under the paint takes the canvas's place)
            if (doc.isStudio && target == StudioFx.INSTEAD) Unit
            else if (doc.backgroundVisible) drawImage(doc.sourceImage, dstOffset = off, dstSize = size, filterQuality = q)
            else when (doc.backdrop) {
                // the picture hidden: the paint on black / white, or alone (over a checkerboard)
                Backdrop.BLACK -> drawRect(Color.Black, r.topLeft, r.size)
                Backdrop.WHITE -> drawRect(Color.White, r.topLeft, r.size)
                Backdrop.TRANSPARENT -> drawChecker(r)
            }
            if (!vm.paintHidden) {
                for (l in doc.layers) {
                    if (!l.visible || l.opacity <= 0f) continue
                    // in tiles: after a stroke only the tiles it touched go to the graphics card
                    // again, not the whole layer (that was every frame of every brush move).
                    // (⛰ lit: the lit layer's tiles; the paint's own are kept up to date too -
                    // they tell a change no stroke made, and show the moment impasto goes off)
                    l.tiles.sync()
                    val t = if (l.litShown) l.litLayer!!.tiles.also { it.sync() } else l.tiles
                    val kx = r.width / t.width; val ky = r.height / t.height
                    t.forEach { img, ox, oy, tw, th, cx, cy ->
                        val x0 = (r.left + cx * kx).roundToInt(); val y0 = (r.top + cy * ky).roundToInt()
                        val x1 = (r.left + (cx + tw) * kx).roundToInt(); val y1 = (r.top + (cy + th) * ky).roundToInt()
                        // (off screen: not drawn)
                        if (x1 <= 0 || y1 <= 0 || x0 >= this.size.width || y0 >= this.size.height || x1 <= x0 || y1 <= y0) return@forEach
                        drawImage(
                            img, srcOffset = IntOffset(ox, oy), srcSize = IntSize(tw, th),
                            dstOffset = IntOffset(x0, y0), dstSize = IntSize(x1 - x0, y1 - y0),
                            alpha = l.opacity, filterQuality = q, blendMode = l.blend.compose,
                        )
                    }
                }
            }
            // 🧵 the canvas's light and shade over the painting; 👁 the wet paint's sheen
            if (RealPaint.weave.isNotEmpty()) drawIntoCanvas {
                RealPaint.strength; RealPaint.canvasGen
                RealPaint.drawCanvas(it.nativeCanvas, android.graphics.RectF(r.left, r.top, r.right, r.bottom), doc.width, doc.height)
            }
            if (RealPaint.wetView && RealPaint.dryS > 0) {
                wetTick
                doc.wet.sheen()?.let { b ->
                    drawImage(b.asImageBitmap(), srcOffset = IntOffset.Zero, srcSize = IntSize(b.width, b.height),
                        dstOffset = off, dstSize = size, filterQuality = FilterQuality.Low)
                }
            }
        }

        if (vm.guidesOn) {
            GuidesOverlay(vm.guides, vm.guideOpacity, vm.guidesThick) { view.rect(doc) }
            // Studio: the same guides on the picture, to measure the copy against its model
            if (doc.isStudio) GuidesOverlay(vm.guides, vm.guideOpacity, vm.guidesThick) { view.refRect(doc) ?: Rect.Zero }
        }

        // The brush outline under the finger; the size preview in the middle; the eyedropper loupe
        Canvas(Modifier.fillMaxSize()) {
            val rad = (vm.brush.reach() / 2f * view.scale(doc)).coerceAtLeast(2f)
            // guide lines: 1 px on screen at any zoom, on both halves in Studio
            doc.version
            if (doc.guideMarksVisible && doc.guideMarks.isNotEmpty()) {
                val halves = listOfNotNull(view.rect(doc), view.refRect(doc))
                for (g in doc.guideMarks) for (r in halves) drawGuideMark(g, r, view.scale(doc))
            }
            draft?.let { d ->
                val fill = vm.shapeFill && !vm.shapeGuide
                // a guide shows on both halves as it is drawn (and stays there); paint only on the canvas
                if (d.guide) {
                    drawDraft(d, view.rect(doc), view.scale(doc), false, Color(vm.brushColour))
                    view.refRect(doc)?.let { rr -> drawDraft(d, rr, view.scale(doc), false, Color(vm.brushColour)) }
                } else drawDraft(d, view.rect(doc), view.scale(doc), fill, Color(vm.brushColour))
            }
            if (draft == null) cursor?.let { c ->
                drawCircle(Color.Black.copy(alpha = 0.6f), rad + 1f, c, style = Stroke(1f))
                drawCircle(Color.White.copy(alpha = 0.9f), rad, c, style = Stroke(1f))
            }
            if (sizePreview) {
                val c = Offset(size.width / 2f, size.height / 2f)
                drawCircle(Color(vm.brushColour).copy(alpha = vm.brush.opacity * 0.6f), rad, c)
                drawCircle(Color.White, rad, c, style = Stroke(1.5f))
                drawCircle(Color.Black, rad + 1.5f, c, style = Stroke(1f))
            }
            loupe?.let { (p, argb) ->
                val c = Offset(p.x, p.y - 140f)
                drawCircle(Color(vm.brushColour), 60f, c)       // the colour now (ring)
                drawCircle(Color(argb), 46f, c)                 // the colour under the finger
                drawCircle(Color.White, 60f, c, style = Stroke(3f))
                drawCircle(Color.Black, 62f, c, style = Stroke(1f))
            }
        }

        // The colour under the finger while picking, then the colour picked: a square and its code
        (loupe ?: pickedSwatch)?.let { (p, argb) ->
            val density = androidx.compose.ui.platform.LocalDensity.current
            val sq = with(density) { 64.dp.toPx() }
            val screenW = with(density) { LocalConfiguration.current.screenWidthDp.dp.toPx() }
            Column(
                Modifier.offset {
                    // above the finger (clear of the loupe), kept on the screen
                    val x = (p.x - sq / 2f).coerceIn(8f, screenW - sq - 8f)
                    val y = (p.y - sq * 3.4f).let { if (it < 40f) p.y + sq * 1.2f else it }
                    IntOffset(x.roundToInt(), y.roundToInt())
                },
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Box(
                    Modifier
                        .size(64.dp)
                        .border(2.dp, Color.White, RoundedCornerShape(8.dp))
                        .padding(2.dp)
                        .clip(RoundedCornerShape(6.dp))
                        .background(Color(argb or (0xFF shl 24)))
                )
                Text(
                    "#%06X".format(argb and 0xFFFFFF),
                    color = Color.White, fontSize = 11.sp,
                    modifier = Modifier.padding(top = 2.dp).background(Color(0x99000000), RoundedCornerShape(4.dp))
                        .padding(horizontal = 4.dp),
                )
            }
        }

        // Top bar: done, layer, hide paint, save - in landscape it ends where a docked panel
        // begins (its icons ran under the panel's header)
        Row(
            Modifier
                .align(Alignment.TopStart)
                .fillMaxWidth()
                .padding(end = if (landscape && panel != null) (config.screenWidthDp * PANEL_SIDE_SHARE).dp else 0.dp)
                // (the info hidden: a lighter shade, just enough for the buttons)
                .background(Brush.verticalGradient(listOf(Color(if (vm.showInfo) 0xC0000000 else 0x50000000), Color.Transparent)))
                .windowInsetsPadding(WindowInsets.systemBars.only(WindowInsetsSides.Top + WindowInsetsSides.Horizontal))
                .padding(4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Done") }
            // the name and what is being painted with - a tap hides them (Brush panel: back)
            if (!vm.showInfo) Spacer(Modifier.weight(1f))
            else Column(Modifier.weight(1f).clickable { vm.toggleInfo(false) }) {
                Text(doc.name, style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(
                    (if (doc.isStudio) "Studio" else "Painting") + " · ${doc.activeLayer?.name ?: ""} · ${vm.brush.tip.label} ${vm.brush.mode.label}",
                    style = MaterialTheme.typography.labelSmall, color = Color.LightGray,
                )
            }
            // the layer being painted on - plain text by the icons; a tap opens Layers
            doc.activeLayer?.let { l ->
                Text(
                    l.name,
                    color = if (l.visible) Color.White else Color(0x80FFFFFF),
                    fontSize = 13.sp, maxLines = 1,
                    textDecoration = if (l.visible) null else androidx.compose.ui.text.style.TextDecoration.LineThrough,
                    modifier = Modifier.clickable { open(PaintPanel.LAYERS) }.padding(horizontal = 6.dp, vertical = 8.dp),
                )
            }
            if (doc.isStudio) {
                // Studio: hide the picture to go on with the study alone (same canvas, layers, undo)
                IconButton(onClick = { vm.studioRefShown = !vm.studioRefShown }) {
                    if (vm.studioRefShown) Icon(Icons.Filled.Image, "Hide the picture: the study alone")
                    else Icon(Icons.Filled.HideImage, "Show the picture beside the study", tint = Color(0xFF6FB8FF))
                }
            }
            if (!doc.isSketch) {
                IconButton(onClick = { vm.toggleStudio() }) {
                    if (doc.isStudio) Icon(Icons.Filled.VerticalSplit, "Studio off", tint = Color(0xFF6FB8FF))
                    else Icon(Icons.Filled.VerticalSplit, "Studio: a canvas beside the picture")
                }
            }
            // the two used most, at hand (Save and the rest: ⚙ Settings in the bottom bar)
            IconButton(onClick = { picking = !picking }) {
                Icon(Icons.Filled.Colorize, "Pick", tint = if (picking) Color(0xFF6FB8FF) else Color.White)
            }
            IconButton(onClick = { doc.undo() }) { Icon(Icons.AutoMirrored.Filled.Undo, "Undo") }
        }

        val paintButtons: @Composable () -> Unit = {
            BarButton(Icons.Filled.Brush, "Brush") { open(PaintPanel.BRUSH) }
            // (says Guide when the line / shape tools lay guide lines)
            BarButton(
                toolIcon(vm.paintTool),
                if (vm.shapeGuide && vm.paintTool != PaintTool.FREEHAND) "Guide" else "Tool",
                active = vm.paintTool != PaintTool.FREEHAND,
            ) {
                toolsOpen = !toolsOpen; colourOpen = false; tipsOpen = false; knobOptions = null
            }
            BarButton(Icons.Filled.Layers, "Layers", active = doc.layers.size > 1) { open(PaintPanel.LAYERS) }
            BarButton(Icons.Filled.Tune, "Effects", active = !vm.effects.off && (vm.effects.active || vm.lut != null)) { open(PaintPanel.EFFECTS) }
            // 🧴 Real paint: drying, paint load, the knife, mixing, the canvas
            BarButton(
                Icons.Filled.FormatPaint, "Real",
                active = RealPaint.dryS > 0 || RealPaint.load > 0 || RealPaint.weave.isNotEmpty() ||
                    vm.brush.mode == com.ovaviewer.app.paint.BrushMode.KNIFE,
            ) { open(PaintPanel.REAL) }
            // on / off switch, as in the viewer (and the desktop's ▦)
            BarButton(Icons.Filled.GridOn, "Guides", active = vm.guidesOn) {
                vm.toggleGuidesOn()
                if (vm.guidesOn) open(PaintPanel.GUIDES) else { if (panel == PaintPanel.GUIDES) panel = null; floating.remove(PaintPanel.GUIDES) }
            }
            // ⚙ Settings: save as PNG, save the project, hide the paint
            Box {
                BarButton(Icons.Filled.Settings, "Settings", active = vm.paintHidden) { settingsOpen = true }
                androidx.compose.material3.DropdownMenu(expanded = settingsOpen, onDismissRequest = { settingsOpen = false }) {
                    androidx.compose.material3.DropdownMenuItem(
                        text = { Text("Save as PNG") },
                        leadingIcon = { Icon(Icons.Filled.Save, null) },
                        onClick = { settingsOpen = false; vm.savePainting() },
                    )
                    if (com.ovaviewer.app.BuildConfig.DEBUG) {
                        // ⭐ the free app's limits, to try them in any build (see Tier)
                        androidx.compose.material3.DropdownMenuItem(
                            text = { Text(if (com.ovaviewer.app.Tier.simulateFree) "⭐ Free version limits: on (debug)" else "⭐ Try the free version's limits (debug)") },
                            onClick = { com.ovaviewer.app.Tier.simulateFree = !com.ovaviewer.app.Tier.simulateFree; settingsOpen = false },
                        )
                    }
                    // 💼 the painting with its layers, as the desktop's project (.ova)
                    androidx.compose.material3.DropdownMenuItem(
                        text = { Text("Save project (.ova)") },
                        leadingIcon = { Icon(Icons.Filled.BusinessCenter, null) },
                        onClick = { settingsOpen = false; vm.saveProject() },
                    )
                    // the picture alone, without the painting (to compare)
                    androidx.compose.material3.DropdownMenuItem(
                        text = { Text(if (vm.paintHidden) "Show paint" else "Hide paint") },
                        leadingIcon = { Icon(if (vm.paintHidden) Icons.Filled.VisibilityOff else Icons.Filled.Visibility, null) },
                        onClick = { settingsOpen = false; vm.paintHidden = !vm.paintHidden },
                    )
                }
            }
        }

        // Bottom: the colour box (when open), the paint bar's three knobs, then the bar
        // (all give way to an open panel)
        // the knobs' and buttons' boxes: colour, tips, tools, Type / Blend / Jitter
        val subBoxes: @Composable () -> Unit = {
            if (colourOpen) {
                ColourBox(vm, onPickFromPicture = { picking = true; colourOpen = false })
                Spacer(Modifier.height(8.dp))
            }
            if (tipsOpen) {
                TipBox(vm)
                Spacer(Modifier.height(8.dp))
            }
            if (toolsOpen) {
                ToolBox(vm, onDone = { toolsOpen = false })
                Spacer(Modifier.height(8.dp))
            }
            knobOptions?.let { k ->
                KnobOptionsBox(vm, k, onDone = { knobOptions = null }, onSettings = { knobOptions = null; open(PaintPanel.BRUSH) })
                Spacer(Modifier.height(8.dp))
            }
        }
        if (panel == null) Column(
            Modifier
                .align(Alignment.BottomCenter)
                .fillMaxWidth()
                .windowInsetsPadding(WindowInsets.systemBars.only(WindowInsetsSides.Bottom + WindowInsetsSides.Horizontal)),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            if (!landscape) subBoxes()
            // the last five colours, small (75 % of an icon), at the right: a tap paints with it
            // (not moved to the front - the boxes stay put under the finger); the one in use ringed
            if (vm.recentColours.isNotEmpty()) Row(
                Modifier.align(Alignment.End).padding(end = 14.dp, bottom = 6.dp),
                horizontalArrangement = Arrangement.spacedBy(5.dp),
            ) {
                for (c in vm.recentColours.take(5)) {
                    val on = (c or (0xFF shl 24)) == (vm.brushColour or (0xFF shl 24))
                    Box(
                        Modifier
                            .size(18.dp)
                            .clip(RoundedCornerShape(3.dp))
                            .background(Color(c or (0xFF shl 24)))
                            .border(if (on) 2.dp else 1.dp, if (on) Color.White else Color(0x66FFFFFF), RoundedCornerShape(3.dp))
                            .clickable { vm.setColour(c) }
                    )
                }
            }
            PaintBar(
                vm, colourOpen,
                onColour = { colourOpen = !colourOpen; tipsOpen = false },
                onSizePreview = { sizePreview = it },
                onTips = { tipsOpen = !tipsOpen; colourOpen = false; toolsOpen = false; knobOptions = null },
                // (the same knob again closes its box)
                onOptions = { k -> knobOptions = if (knobOptions == k) null else k; colourOpen = false; tipsOpen = false; toolsOpen = false },
            )
            if (!landscape) {
                Row(
                    Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 6.dp, vertical = 6.dp),
                    horizontalArrangement = Arrangement.SpaceEvenly,
                    verticalAlignment = Alignment.Top,
                ) { paintButtons() }
            } else Spacer(Modifier.height(8.dp))
        }
        // landscape: the buttons as a rail on the left, the screen's width left to the picture
        if (panel == null && landscape) Column(
            Modifier
                .align(Alignment.CenterStart)
                .fillMaxHeight()
                .background(Brush.horizontalGradient(listOf(Color(0xC0000000), Color.Transparent)))
                .windowInsetsPadding(WindowInsets.systemBars.only(WindowInsetsSides.Start + WindowInsetsSides.Bottom))
                .padding(start = 6.dp, end = 6.dp, top = 76.dp, bottom = 6.dp)
                // more buttons than the height holds (a phone on its side): the rail scrolls
                .verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(2.dp, Alignment.CenterVertically),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) { paintButtons() }
        // landscape: the boxes on the left, beside the rail, the screen's height (over the canvas,
        // scrolling) - above the paint bar there was no room for them (the user)
        if (panel == null && landscape && (colourOpen || tipsOpen || toolsOpen || knobOptions != null)) Column(
            Modifier
                .align(Alignment.TopStart)
                .fillMaxHeight()
                .windowInsetsPadding(WindowInsets.systemBars.only(WindowInsetsSides.Start + WindowInsetsSides.Vertical))
                .padding(start = 84.dp, top = 8.dp, bottom = 8.dp)
                .verticalScroll(rememberScrollState()),
        ) { subBoxes() }

        // ⬚ Transform: nudge, apply, cancel - over the top of the picture
        LaunchedEffect(vm.paintTool) { if (vm.paintTool != PaintTool.TRANSFORM) doc.applyTransform() }
        DisposableEffect(doc) { onDispose { doc.applyTransform() } }
        if (vm.paintTool == PaintTool.TRANSFORM) {
            val step = 3f / (view.rect(doc).width / doc.width).coerceAtLeast(0.01f)     // 3 screen px
            Row(
                Modifier
                    .align(Alignment.TopCenter)
                    .padding(top = 64.dp)
                    .clip(RoundedCornerShape(20.dp))
                    .background(Color(0xCC232527))
                    .padding(horizontal = 6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text("Transform", color = Color.LightGray, style = MaterialTheme.typography.labelMedium,
                    modifier = Modifier.padding(horizontal = 6.dp))
                fun nudge(dx: Float, dy: Float) { doc.activeLayer?.takeIf { it.visible }?.let { doc.transformLayer(it, dx, dy) } }
                IconButton(onClick = { nudge(-step, 0f) }) { Icon(Icons.AutoMirrored.Filled.KeyboardArrowLeft, "Left") }
                IconButton(onClick = { nudge(step, 0f) }) { Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, "Right") }
                IconButton(onClick = { nudge(0f, -step) }) { Icon(Icons.Filled.KeyboardArrowUp, "Up") }
                IconButton(onClick = { nudge(0f, step) }) { Icon(Icons.Filled.KeyboardArrowDown, "Down") }
                IconButton(onClick = { doc.cancelTransform(); vm.paintTool = PaintTool.FREEHAND }) {
                    Icon(Icons.Filled.Close, "Cancel transform")
                }
                IconButton(onClick = { doc.applyTransform(); vm.paintTool = PaintTool.FREEHAND }) {
                    Icon(Icons.Filled.Check, "Apply transform", tint = Color(0xFF6FB8FF))
                }
            }
        }

        @Composable
        fun panelBody(p: PaintPanel, close: () -> Unit) {
            when (p) {
                PaintPanel.BRUSH -> BrushPanel(vm, onReset = view::reset)
                PaintPanel.LAYERS -> LayersPanel(doc, allow = vm::allow, onEdges = {
                    // ⌇ the edges of the picture (Studio: its reference) onto a new layer
                    val src = if (doc.isStudio) doc.reference ?: doc.source else doc.source
                    edgeScope.launch {
                        vm.message = "⌇ Finding the edges..."
                        // (in the brush colour: as the desktop's edge colour, picked before)
                        val lines = com.ovaviewer.app.data.Edges.lines(src, vm.effects.edgeSensitivity, vm.brushColour or (0xFF shl 24))
                        val n = doc.layers.count { it.name.startsWith("Edges") } + 1
                        doc.addLayerFrom(lines, "Edges $n")
                        vm.message = "⌇ Edges on a new layer" + (if (doc.isStudio) " over the canvas" else "") +
                            " - its opacity checks the painting against them (sensitivity: Effects → Edges)"
                    }
                }, onBake = {
                    // 📸 what the effects go over on the canvas, through them, as a layer (the user:
                    // "effect to new layer: always whatever is applied on the canvas") - the
                    // canvas and its visible paint; ◧ Studio with the effects on the canvas only /
                    // both: the same (it took the reference); ◧✨← Canvas instead: the reference
                    // (what the canvas shows under the paint); picture only: the reference
                    val fromReference = doc.isStudio && vm.effects.studioTarget.let { it == StudioFx.INSTEAD || it == StudioFx.PICTURE }
                    val src = if (fromReference) doc.reference ?: doc.source else doc.flatten()
                    val baked = bakeEffects(src, vm.effects, vm.lut, if (vm.effects.groups) palette else null, rules)
                    if (baked == null) vm.message = if (!effectsSupported) "Effects need Android 13 or newer"
                        else "Turn an effect on first (values, colour groups, LUT ...)"
                    else {
                        doc.addLayerFrom(baked, "📸 Effects")
                        // (the effects off now, kept: on again they would go over the burnt-in ones too)
                        vm.changeEffects(vm.effects.copy(off = true))
                        vm.message = "Effects burnt into a new layer - and switched off (on again in Effects)"
                    }
                })
                PaintPanel.GUIDES -> GuidesPanel(vm, onOff = close)
                PaintPanel.EFFECTS -> EffectsPanel(vm) { }
                PaintPanel.REAL -> RealPaintPanel(vm, doc, mixingOpen = PaintPanel.MIX in floating || panel == PaintPanel.MIX,
                    onCanvasColour = {
                        // the colour box picks for the canvas; the panel gives way to it (the
                        // boxes hide under an open panel) and comes back when the box closes
                        canvasPick = vm.brushColour; vm.setColour(RealPaint.canvasColour)
                        if (panel == PaintPanel.REAL) { panel = null; canvasPickReopen = true }
                        colourOpen = true; tipsOpen = false; toolsOpen = false; knobOptions = null
                        vm.message = "\uD83C\uDFA8 Pick the canvas colour - tap the canvas when done"
                    }) { on ->
                    // the mixing palette floats beside the panel, to mix while it is open
                    if (on) { if (PaintPanel.MIX !in floating) floating.add(PaintPanel.MIX) }
                    else { floating.remove(PaintPanel.MIX); if (panel == PaintPanel.MIX) panel = null }
                }
                PaintPanel.MIX -> MixingPalette(vm)
            }
        }
        fun titleOf(p: PaintPanel) = when (p) {
            PaintPanel.BRUSH -> "Brush"; PaintPanel.LAYERS -> "Layers"; PaintPanel.GUIDES -> "Guides"; PaintPanel.EFFECTS -> "Effects"
            PaintPanel.REAL -> "🧴 Real paint"; PaintPanel.MIX -> "🎨 Mixing palette"
        }
        for (p in floating.toList()) key(p) {
            FloatingPanel(onDismiss = { floating.remove(p) }, title = titleOf(p), floating = true,
                onFloat = { out -> if (!out) { floating.remove(p); panel = p } }) { panelBody(p) { floating.remove(p) } }
        }
        panel?.let { p ->
            FloatingPanel(onDismiss = { panel = null }, title = titleOf(p),
                onFloat = { out -> if (out) { panel = null; if (p !in floating) floating.add(p) } }) { panelBody(p) { panel = null } }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun BrushPanel(vm: ViewerViewModel, onReset: () -> Unit) {
    val b = vm.brush
    Section("Brush")
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        BrushTip.entries.forEach { t ->
            FilterChip(selected = b.tip == t, onClick = { vm.brush = b.copy(tip = t); vm.paintTool = PaintTool.FREEHAND }, label = { Text(t.label) })
        }
    }
    Section("Mode")
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        BrushMode.entries.forEach { m ->
            FilterChip(selected = b.mode == m, onClick = { vm.brush = b.copy(mode = m); vm.paintTool = PaintTool.FREEHAND }, label = { Text(m.label) })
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
    val dabs = b.tip != BrushTip.BRISTLES && (b.mode == BrushMode.PAINT || b.mode == BrushMode.ERASE)
    // the stroke itself, as the desktop's: Smoothing, Firmness, Spacing
    Section("Stroke")
    SliderRow("Smoothing", "${(b.smoothing * 100).roundToInt()} %", b.smoothing, 0f..1f) { vm.brush = b.copy(smoothing = it) }
    SliderRow("Firmness (stylus pressure)", "${b.firmness}", b.firmness.toFloat(), -50f..50f) { vm.brush = b.copy(firmness = it.roundToInt()) }
    if (dabs) {
        SliderRow("Spacing", "${(b.spacing * 100).roundToInt()} %", b.spacing, 0.01f..2f) { vm.brush = b.copy(spacing = it) }
    }
    if (dabs) {
        Section("Dabs")
        SliderRow("Size jitter", "${(b.sizeJitter * 100).roundToInt()} %", b.sizeJitter, 0f..1f) { vm.brush = b.copy(sizeJitter = it) }
        SliderRow("Scatter", "${(b.scatter * 100).roundToInt()} %", b.scatter, 0f..2f) { vm.brush = b.copy(scatter = it) }
    }
    if (b.mode == BrushMode.PAINT || b.mode == BrushMode.FAN) {
        Section("Colour jitter")
        SliderRow("Hue ±", "${(b.hueJitter * 100).roundToInt()} %", b.hueJitter, 0f..1f) { vm.brush = b.copy(hueJitter = it) }
        SliderRow("Saturation ±", "${(b.satJitter * 100).roundToInt()} %", b.satJitter, 0f..1f) { vm.brush = b.copy(satJitter = it) }
        SliderRow("Value ±", "${(b.valJitter * 100).roundToInt()} %", b.valJitter, 0f..1f) { vm.brush = b.copy(valJitter = it) }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            JitterEach.entries.forEach { e ->
                val label = if (e == JitterEach.DAB) when (b.tip) {
                    BrushTip.BRISTLES -> "Each hair"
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
    val dabs = b.tip != BrushTip.BRISTLES && (b.mode == BrushMode.PAINT || b.mode == BrushMode.ERASE)
    Spacer(Modifier.height(8.dp))
    if (b.mode.movesPaint) {
        SliderRow(if (b.mode.worksPixels) "Amount" else "Strength", "${(b.strength * 100).roundToInt()} %", b.strength, 0.05f..1f) {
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
                DistortKind.entries.forEach { k ->
                    FilterChip(selected = b.distortKind == k, onClick = { vm.brush = b.copy(distortKind = k) }, label = { Text(k.label) })
                }
            }
            SliderRow("Bands", "${b.distortSize} px", b.distortSize.toFloat(), 1f..200f) { vm.brush = b.copy(distortSize = it.roundToInt()) }
            SliderRow("Shift", "${b.distortShift} px", b.distortShift.toFloat(), 0f..400f) { vm.brush = b.copy(distortShift = it.roundToInt()) }
            SliderRow("Split (red / blue apart)", "${b.distortSplit} px", b.distortSplit.toFloat(), 0f..40f) {
                vm.brush = b.copy(distortSplit = it.roundToInt())
            }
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
        if (b.mode == BrushMode.PAINT) {
            SliderRow("Wet (picks up paint)", "${(b.wet * 100).roundToInt()} %", b.wet, 0f..1f) { vm.brush = b.copy(wet = it) }
        }
    }
    if (b.tip == BrushTip.TEXTURE && b.mode == BrushMode.BLEND) {
        // 🌀 Texture mix: how fast the stamps take up the colours they pass (low: a long drag)
        SliderRow("Pick-up (takes up what it passes)", "${(b.wet * 100).roundToInt()} %", b.wet, 0f..1f) { vm.brush = b.copy(wet = it) }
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
private fun LayersPanel(doc: PaintDoc, onBake: () -> Unit = {}, onEdges: () -> Unit = {},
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
            Row(verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = { l.visible = !l.visible; doc.touched() }) {
                    if (l.visible) Icon(Icons.Filled.Visibility, "Hide layer")
                    else Icon(Icons.Filled.VisibilityOff, "Show layer", tint = Color.Gray)
                }
                Text(l.name, Modifier.weight(1f), color = if (selected) Color.White else Color.LightGray)
                IconButton(onClick = { doc.moveLayer(i, up = true) }, enabled = i < doc.layers.lastIndex) {
                    Icon(Icons.Filled.KeyboardArrowUp, "Move up")
                }
                IconButton(onClick = { doc.moveLayer(i, up = false) }, enabled = i > 0) {
                    Icon(Icons.Filled.KeyboardArrowDown, "Move down")
                }
                IconButton(onClick = { doc.removeLayer(i) }) { Icon(Icons.Filled.Delete, "Delete layer") }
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
                    SliderRow("Depth", "${(l.impastoDepth * 100).roundToInt()} %", l.impastoDepth, 0.05f..1f) { l.impastoDepth = it }
                    SliderRow("Gloss", "${(l.impastoGloss * 100).roundToInt()} %", l.impastoGloss, 0f..1f) { l.impastoGloss = it }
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
            doc.activeLayer?.let { doc.snapshot(it); it.bitmap.eraseColor(0); doc.touched() }
        }) { Text("Clear layer") }
    }
    Text(
        "Save (top right) writes the picture with the visible layers to Pictures/Ova Viewer.",
        color = Color.Gray, style = MaterialTheme.typography.bodySmall,
    )
}

/** A light grey checkerboard in [r]: where nothing is painted. */
private fun DrawScope.drawChecker(r: Rect) = clipRect(r.left, r.top, r.right, r.bottom) {
    drawRect(Color(0xFFBDBDBD), r.topLeft, r.size)
    val cell = 16f
    val x0 = maxOf(r.left, 0f); val y0 = maxOf(r.top, 0f)
    val x1 = minOf(r.right, size.width); val y1 = minOf(r.bottom, size.height)
    var y = r.top + kotlin.math.floor((y0 - r.top) / cell) * cell
    while (y < y1) {
        var x = r.left + kotlin.math.floor((x0 - r.left) / cell) * cell
        while (x < x1) {
            val odd = (((x - r.left) / cell).toInt() + ((y - r.top) / cell).toInt()) % 2 == 1
            if (odd) drawRect(Color(0xFFE6E6E6), Offset(x, y), androidx.compose.ui.geometry.Size(cell, cell))
            x += cell
        }
        y += cell
    }
}

/** Draws [doc]'s visible layers into [r] (used by the viewer over the picture). */
fun DrawScope.drawPaintLayers(doc: PaintDoc, r: Rect) {
    if (r.isEmpty) return
    val off = IntOffset(r.left.roundToInt(), r.top.roundToInt())
    val size = IntSize(r.width.roundToInt().coerceAtLeast(1), r.height.roundToInt().coerceAtLeast(1))
    for (l in doc.layers) {
        if (l.visible && l.opacity > 0f) drawImage(l.shown, dstOffset = off, dstSize = size, alpha = l.opacity, blendMode = l.blend.compose)
    }
}

/** A line or shape being drawn, in picture pixels. */
data class ShapeDraft(val tool: PaintTool, val a: Offset, val b: Offset, val lasso: List<Offset>, val guide: Boolean = false)

private fun Offset.toPointF() = PointF(x, y)
private fun PointF.toOffset() = Offset(x, y)

/** The draft's preview on screen: a thin light line with a dark edge; a fill shown faintly. */
private fun DrawScope.drawDraft(d: ShapeDraft, r: Rect, scale: Float, fill: Boolean, colour: Color) {
    fun sc(p: Offset) = Offset(r.left + p.x * scale, r.top + p.y * scale)
    val a = sc(d.a); val b = sc(d.b)
    val path = Path().apply {
        when (d.tool) {
            PaintTool.LINE -> { moveTo(a.x, a.y); lineTo(b.x, b.y) }
            PaintTool.RECT -> addRect(Rect(minOf(a.x, b.x), minOf(a.y, b.y), maxOf(a.x, b.x), maxOf(a.y, b.y)))
            PaintTool.ELLIPSE -> addOval(Rect(minOf(a.x, b.x), minOf(a.y, b.y), maxOf(a.x, b.x), maxOf(a.y, b.y)))
            PaintTool.LASSO -> if (d.lasso.isNotEmpty()) {
                val f = sc(d.lasso[0]); moveTo(f.x, f.y)
                for (p in d.lasso.drop(1)) { val q = sc(p); lineTo(q.x, q.y) }
                close()
            }
            PaintTool.FREEHAND, PaintTool.TRANSFORM -> Unit
        }
    }
    if (fill && d.tool.takesFill) drawPath(path, colour.copy(alpha = 0.35f))
    drawPath(path, Color.Black.copy(alpha = 0.6f), style = Stroke(3f))
    drawPath(path, Color.White, style = Stroke(1.5f))
}

/** A guide line: the shape in its colour, 1 px on screen, with a faint dark edge to read on light paint. */
private fun DrawScope.drawGuideMark(g: GuideMark, r: Rect, scale: Float) {
    fun sc(x: Float, y: Float) = Offset(r.left + x * scale, r.top + y * scale)
    val a = sc(g.a.x, g.a.y); val b = sc(g.b.x, g.b.y)
    val path = Path().apply {
        when (g.tool) {
            PaintTool.LINE -> { moveTo(a.x, a.y); lineTo(b.x, b.y) }
            PaintTool.RECT -> addRect(Rect(minOf(a.x, b.x), minOf(a.y, b.y), maxOf(a.x, b.x), maxOf(a.y, b.y)))
            PaintTool.ELLIPSE -> addOval(Rect(minOf(a.x, b.x), minOf(a.y, b.y), maxOf(a.x, b.x), maxOf(a.y, b.y)))
            PaintTool.LASSO -> if (g.lasso.isNotEmpty()) {
                val f = sc(g.lasso[0].x, g.lasso[0].y); moveTo(f.x, f.y)
                for (p in g.lasso.drop(1)) { val q = sc(p.x, p.y); lineTo(q.x, q.y) }
                close()
            }
            PaintTool.FREEHAND, PaintTool.TRANSFORM -> Unit
        }
    }
    clipRect(r.left, r.top, r.right, r.bottom) {
        drawPath(path, Color(g.colour or (0xFF shl 24)), style = Stroke(1f))
    }
}

/** One impasto lighting at a time (it keeps scratch arrays). */
private object ImpastoWork { val mutex = kotlinx.coroutines.sync.Mutex() }

/** The backdrop button's face: a black or white disc, or a checkered one for transparent. */
@Composable
private fun BackdropDot(b: Backdrop) {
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
