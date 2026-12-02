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
import androidx.compose.runtime.snapshotFlow
import com.ovaviewer.app.paint.Impasto
import androidx.compose.material.icons.filled.HideImage
import androidx.compose.material.icons.filled.Image
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.filled.GridOn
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
import androidx.compose.foundation.layout.systemBars
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.Undo
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Brush
import androidx.compose.material.icons.filled.Colorize
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.KeyboardArrowUp
import androidx.compose.material.icons.filled.Layers
import androidx.compose.material.icons.filled.Save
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
import androidx.compose.ui.layout.onSizeChanged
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

private enum class PaintPanel { BRUSH, LAYERS, GUIDES, EFFECTS }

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
    var colourOpen by remember { mutableStateOf(false) }
    var tipsOpen by remember { mutableStateOf(false) }
    var toolsOpen by remember { mutableStateOf(false) }
    var knobOptions by remember { mutableStateOf<KnobOptions?>(null) }
    // a line / shape being drawn (picture pixels); laid when the finger lifts
    var draft by remember { mutableStateOf<ShapeDraft?>(null) }
    var picking by remember { mutableStateOf(false) }      // the Pick button: next touch takes a colour
    var cursor by remember { mutableStateOf<Offset?>(null) }
    var loupe by remember { mutableStateOf<Pair<Offset, Int>?>(null) }   // press-and-hold eyedropper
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

    // ⛰ Impasto layers lit again a moment after their paint or settings change (off the main
    // thread; the paint shows flat while it is being laid)
    LaunchedEffect(doc) {
        snapshotFlow {
            doc.version.toLong() * 31 + doc.layers.sumOf { if (it.impasto) it.impastoKey() + 7 else 0L }
        }.collectLatest {
            delay(150)
            for (l in doc.layers.toList()) {
                if (!l.impasto || l.litKey == l.impastoKey()) continue
                val key = l.impastoKey()
                val w = l.bitmap.width; val h = l.bitmap.height
                val px = IntArray(w * h).also { l.bitmap.getPixels(it, 0, w, 0, 0, w, h) }
                val lit = ImpastoWork.mutex.withLock {
                    withContext(Dispatchers.Default) {
                        val out = IntArray(w * h)
                        Impasto.light(px, w, h, l.impastoDepth, l.impastoGloss, out)
                        Bitmap.createBitmap(out, w, h, Bitmap.Config.ARGB_8888).asImageBitmap()
                    }
                }
                if (l.impastoKey() == key) { l.litKey = key; l.litImage = lit }
            }
        }
    }

    // Colour groups take their palette from the picture being painted.
    var palette by remember(doc, vm.effects.groupCount) { mutableStateOf<FloatArray?>(null) }
    if (vm.effects.groups) {
        LaunchedEffect(doc, vm.effects.groupCount) { palette = PaletteMaker.fromBitmap(doc.reference ?: doc.source, vm.effects.groupCount) }
    }

    Box(
        Modifier
            .fillMaxSize()
            .background(Color(0xFF1B1B1B))
            .onSizeChanged { view.boxW = it.width.toFloat(); view.boxH = it.height.toFloat() }
    ) {
        // The picture and its layers (with the view effects), and the painting gestures:
        // one finger paints; two fingers zoom and move (a quick two-finger tap undoes);
        // press and hold picks a colour.
        Canvas(
            Modifier
                .fillMaxSize()
                .mediaEffects(vm.effects, vm.lut, if (vm.effects.groups) palette else null)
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
                            vm.pickColour(sample(down.position))
                            picking = false
                            down.consume()
                            do {
                                val e = awaitPointerEvent()
                                e.changes.forEach { it.consume() }
                            } while (e.changes.any { it.pressed })
                            return@awaitEachGesture
                        }
                        val layer = doc.activeLayer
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
                            stroke = startStroke(doc, layer, brushNow, colourNow, q.x, q.y, pressure)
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
                                loupe = p0 to sample(p0)
                                continue
                            }
                            val pressed = ev.changes.filter { it.pressed }
                            if (pressed.isEmpty()) break
                            if (mode == 3) {
                                val p = pressed[0].position
                                loupe = p to sample(p)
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
                                for (h in ch.historical) {
                                    val q = view.toDoc(doc, h.position)
                                    s.moveTo(q.x, q.y, pressureOf(ch))
                                }
                                val q = view.toDoc(doc, ch.position)
                                s.moveTo(q.x, q.y, pressureOf(ch))
                            }
                            ch.consume()
                        }
                        when (mode) {
                            0 -> begin(p0, pressureOf(down))          // a tap: one dab
                            2 -> if (twoFingerStart > 0L && twoFingerMoved < 30f) doc.undo()   // two-finger tap
                            3 -> loupe?.let { vm.pickColour(it.second) }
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
            view.refRect(doc)?.let { rr ->
                doc.referenceImage?.let { img ->
                    drawImage(
                        img, dstOffset = IntOffset(rr.left.roundToInt(), rr.top.roundToInt()),
                        dstSize = IntSize(rr.width.roundToInt().coerceAtLeast(1), rr.height.roundToInt().coerceAtLeast(1)),
                        filterQuality = q,
                    )
                }
            }
            if (doc.backgroundVisible) drawImage(doc.sourceImage, dstOffset = off, dstSize = size, filterQuality = q)
            else when (doc.backdrop) {
                // the picture hidden: the paint on black / white, or alone (over a checkerboard)
                Backdrop.BLACK -> drawRect(Color.Black, r.topLeft, r.size)
                Backdrop.WHITE -> drawRect(Color.White, r.topLeft, r.size)
                Backdrop.TRANSPARENT -> drawChecker(r)
            }
            if (!vm.paintHidden) {
                for (l in doc.layers) {
                    if (l.visible && l.opacity > 0f) drawImage(l.shown, dstOffset = off, dstSize = size, alpha = l.opacity, filterQuality = q)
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

        // Top bar: done, layer, hide paint, save
        Row(
            Modifier
                .align(Alignment.TopCenter)
                .fillMaxWidth()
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
            IconButton(onClick = { vm.paintHidden = !vm.paintHidden }) {
                if (vm.paintHidden) Icon(Icons.Filled.VisibilityOff, "Show paint", tint = Color(0xFF6FB8FF))
                else Icon(Icons.Filled.Visibility, "Hide paint")
            }
            IconButton(onClick = vm::savePainting) { Icon(Icons.Filled.Save, "Save as PNG") }
        }

        val paintButtons: @Composable () -> Unit = {
            BarButton(Icons.Filled.Brush, "Brush") { panel = PaintPanel.BRUSH }
            // (says Guide when the line / shape tools lay guide lines)
            BarButton(
                toolIcon(vm.paintTool),
                if (vm.shapeGuide && vm.paintTool != PaintTool.FREEHAND) "Guide" else "Tool",
                active = vm.paintTool != PaintTool.FREEHAND,
            ) {
                toolsOpen = !toolsOpen; colourOpen = false; tipsOpen = false; knobOptions = null
            }
            BarButton(Icons.Filled.Colorize, "Pick", active = picking) { picking = !picking }
            BarButton(Icons.Filled.Layers, "Layers", active = doc.layers.size > 1) { panel = PaintPanel.LAYERS }
            BarButton(Icons.Filled.GridOn, "Guides", active = vm.guidesOn) { panel = PaintPanel.GUIDES }
            BarButton(Icons.AutoMirrored.Filled.Undo, "Undo") { doc.undo() }
            BarButton(Icons.Filled.Tune, "Effects", active = vm.effects.active || vm.lut != null) { panel = PaintPanel.EFFECTS }
        }

        // Bottom: the colour box (when open), the paint bar's three knobs, then the bar
        // (all give way to an open panel)
        if (panel == null) Column(
            Modifier
                .align(Alignment.BottomCenter)
                .fillMaxWidth()
                .windowInsetsPadding(WindowInsets.systemBars.only(WindowInsetsSides.Bottom + WindowInsetsSides.Horizontal)),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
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
                KnobOptionsBox(vm, k, onDone = { knobOptions = null })
                Spacer(Modifier.height(8.dp))
            }
            PaintBar(
                vm, colourOpen,
                onColour = { colourOpen = !colourOpen; tipsOpen = false },
                onSizePreview = { sizePreview = it },
                onTips = { tipsOpen = !tipsOpen; colourOpen = false; toolsOpen = false; knobOptions = null },
                onOptions = { k -> knobOptions = k; colourOpen = false; tipsOpen = false; toolsOpen = false },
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

        panel?.let { p ->
            FloatingPanel(onDismiss = { panel = null }) {
                when (p) {
                    PaintPanel.BRUSH -> BrushPanel(vm, onReset = view::reset)
                    PaintPanel.LAYERS -> LayersPanel(doc)
                    PaintPanel.GUIDES -> GuidesPanel(vm)
                    PaintPanel.EFFECTS -> EffectsPanel(vm) { }
                }
            }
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
    Spacer(Modifier.height(8.dp))
    if (b.mode.movesPaint) {
        SliderRow("Strength", "${(b.strength * 100).roundToInt()} %", b.strength, 0.05f..1f) { vm.brush = b.copy(strength = it) }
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
    if (b.tip == BrushTip.BRISTLES && (b.mode == BrushMode.PAINT || b.mode == BrushMode.ERASE)) {
        SliderRow("Hairs", "${b.hairs}", b.hairs.toFloat(), 8f..160f) { vm.brush = b.copy(hairs = it.roundToInt()) }
        SliderRow("Hair width", "${(b.hairWidth * 1000).roundToInt()} ‰", b.hairWidth, 0.005f..0.08f) { vm.brush = b.copy(hairWidth = it) }
        if (b.mode == BrushMode.PAINT) {
            SliderRow("Wet (picks up paint)", "${(b.wet * 100).roundToInt()} %", b.wet, 0f..1f) { vm.brush = b.copy(wet = it) }
        }
    }
    val dabs = b.tip != BrushTip.BRISTLES && (b.mode == BrushMode.PAINT || b.mode == BrushMode.ERASE)
    // the stroke itself, as the desktop's: Smoothing, Firmness, Spacing
    Section("Stroke")
    SliderRow("Smoothing", "${(b.smoothing * 100).roundToInt()} %", b.smoothing, 0f..1f) { vm.brush = b.copy(smoothing = it) }
    SliderRow("Firmness (stylus pressure)", "${b.firmness}", b.firmness.toFloat(), -50f..50f) { vm.brush = b.copy(firmness = it.roundToInt()) }
    if (dabs) {
        SliderRow("Spacing", "${(b.spacing * 100).roundToInt()} %", b.spacing, 0.01f..2f) { vm.brush = b.copy(spacing = it) }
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
    if (dabs) {
        Section("Dabs")
        SliderRow("Size jitter", "${(b.sizeJitter * 100).roundToInt()} %", b.sizeJitter, 0f..1f) { vm.brush = b.copy(sizeJitter = it) }
        SliderRow("Scatter", "${(b.scatter * 100).roundToInt()} %", b.scatter, 0f..2f) { vm.brush = b.copy(scatter = it) }
    }
    if (b.mode == BrushMode.PAINT) {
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
    LabeledRow("Show name and info at the top") {
        Switch(checked = vm.showInfo, onCheckedChange = { vm.toggleInfo(it) })
    }
    Text(
        "The knobs: drag to change, tap for the next, hold for all the options. One finger paints, two fingers zoom and move, " +
            "a two-finger tap undoes, press and hold picks a colour.",
        color = Color.Gray, style = MaterialTheme.typography.bodySmall,
    )
    TextButton(onClick = onReset) { Text("Fit picture to screen") }
}

@Composable
private fun LayersPanel(doc: PaintDoc) {
    Section("Layers")
    Text("Tap a layer to paint on it. The eye shows or hides it.", color = Color.Gray, style = MaterialTheme.typography.bodySmall)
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
                // ⛰ the paint with body, lit like relief
                LabeledRow("Impasto (paint with body)") {
                    Switch(checked = l.impasto, onCheckedChange = { l.impasto = it; doc.touched() })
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
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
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
        if (l.visible && l.opacity > 0f) drawImage(l.shown, dstOffset = off, dstSize = size, alpha = l.opacity)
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
            PaintTool.FREEHAND -> Unit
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
            PaintTool.FREEHAND -> Unit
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
