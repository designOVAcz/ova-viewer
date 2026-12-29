package com.ovaviewer.app.paint

import android.content.ContentValues
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.net.Uri
import android.provider.MediaStore
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/** One paint layer over the picture: a transparent bitmap the size of the working picture. */
class PaintLayer(name: String, val bitmap: Bitmap) {
    var name by mutableStateOf(name)
    var visible by mutableStateOf(true)
    /** 🔒 Locked (as the desktop's layer lock): nothing is painted, erased, cleared or moved on it. Kept in a project. */
    var locked by mutableStateOf(false)
    var opacity by mutableFloatStateOf(1f)
    /** How the layer mixes with what is under it (the desktop's layer blend modes). */
    var blend by mutableStateOf(PaintBlend.NORMAL)
    val image: ImageBitmap = bitmap.asImageBitmap()

    /** ⛰ Impasto: the paint lit like relief (see Impasto) - its depth (0..2) and the rest (0..1), as ImpastoLook. */
    var impasto by mutableStateOf(false)
    var impastoDepth by mutableFloatStateOf(ImpastoLook.LOW_RELIEF.depth)
    var impastoGloss by mutableFloatStateOf(ImpastoLook.LOW_RELIEF.gloss)
    var impastoGrooves by mutableFloatStateOf(ImpastoLook.LOW_RELIEF.grooves)
    /** 🧵 the canvas's threads standing in thin paint's relief */
    var impastoCanvas by mutableFloatStateOf(ImpastoLook.LOW_RELIEF.canvas)
    /** 🧵 how much of the canvas's weave thick paint hides */
    var impastoCover by mutableFloatStateOf(ImpastoLook.LOW_RELIEF.cover)
    /** the shadow thick paint casts, away from the light */
    var impastoShadow by mutableFloatStateOf(ImpastoLook.LOW_RELIEF.shadow)
    /** wet paint: its fine relief run together */
    var impastoWet by mutableFloatStateOf(ImpastoLook.LOW_RELIEF.wet)
    fun look() = ImpastoLook(impastoDepth, impastoGrooves, impastoGloss, impastoCanvas, impastoCover, impastoShadow, impastoWet)
    /** The sliders set to [l]. */
    fun setLook(l: ImpastoLook) {
        impastoDepth = l.depth; impastoGrooves = l.grooves; impastoGloss = l.gloss; impastoCanvas = l.canvas
        impastoCover = l.cover; impastoShadow = l.shadow; impastoWet = l.wet
    }
    /** ⛰ How thick the paint stands (see ThickMap) - null: as its coverage alone says. */
    @Volatile var thick: ThickMap? = null
    /** ... the piece of it the stroke just laid changed, as it was (the open undo step takes it). */
    internal var thickUndo: ThickPatch? = null
    /** The paint's thickness changed inside this box (its pixels did not): lit again there. */
    internal fun relit(x0: Int, y0: Int, x1: Int, y1: Int) {
        if (x0 < lx0) lx0 = x0; if (y0 < ly0) ly0 = y0; if (x1 > lx1) lx1 = x1; if (y1 > ly1) ly1 = y1
    }
    /** Bumped when this layer's pixels change (the lit image is then out of date). */
    var rev = 0
    /** The lit image, and the revision / settings it was made for. */
    var litImage by mutableStateOf<ImageBitmap?>(null)
    var litKey by mutableLongStateOf(-1L)      // (state: the canvas redraws when a relight lands)
    /** The paint and its lighting as last lit (the next relight redoes only what changed). */
    var litSrc: IntArray? = null
    var litPx: IntArray? = null
    var litSettings = -1
    /** ⛰ The lit paint lives in a layer of its own: its tiles go to the card piecewise (LayerTiles). */
    var litLayer: PaintLayer? = null
    /** The next relight does the whole layer (first time; a change no stroke made - LayerTiles saw it). */
    @Volatile var litWhole = true
    /** Where strokes changed the pixels since the last relight: it reads and lights only that. */
    internal var lx0 = Int.MAX_VALUE; internal var ly0 = Int.MAX_VALUE; internal var lx1 = -1; internal var ly1 = -1
    /** A lit layer: the tooth is in it already (LayerTiles lays none again). */
    var noTooth = false
    // (🧵 the canvas's tooth goes into the lighting too: a new canvas, lit again)
    fun impastoKey(): Long = rev.toLong() * 10000 + (look().key().toLong() and 0xFFFFFFL shl 14) +
        (RealPaint.canvasGen.toLong() shl 40)

    /** What to draw: the lit image when impasto is on and it is up to date, else the paint as it is. */
    val shown: ImageBitmap get() = litImage?.takeIf { impasto && litKey == impastoKey() } ?: image

    /** The paint as drawn on screen, in tiles: only those a stroke touched go to the graphics card again. */
    val tiles by lazy { LayerTiles(this) }
    /** The lit image shows (impasto), not the tiles. */
    val litShown: Boolean get() = impasto && litImage != null && litKey == impastoKey()

    // where strokes changed the pixels since the tiles were last brought up to date (see LayerTiles)
    internal var knownGen = -1
    internal var damageFull = true
    internal var dx0 = Int.MAX_VALUE; internal var dy0 = Int.MAX_VALUE
    internal var dx1 = -1; internal var dy1 = -1
    internal fun damage(x0: Int, y0: Int, x1: Int, y1: Int) {
        if (x0 < dx0) dx0 = x0; if (y0 < dy0) dy0 = y0; if (x1 > dx1) dx1 = x1; if (y1 > dy1) dy1 = y1
        if (x0 < lx0) lx0 = x0; if (y0 < ly0) ly0 = y0; if (x1 > lx1) lx1 = x1; if (y1 > ly1) ly1 = y1
        if (x0 < ux0) ux0 = x0; if (y0 < uy0) uy0 = y0; if (x1 > ux1) ux1 = x1; if (y1 > uy1) uy1 = y1
        undoGen = bitmap.generationId      // (told: the pixels are as they are now inside what was told)
    }

    // -- undo: the layer as it was when the step under way began (see PaintDoc.snapshot) --------
    /** The layer's pixels as of the last undo step: what a step's patch is cut from. */
    internal var shadow: Bitmap? = null
    /** The bitmap's generation the shadow holds (another: the shadow is stale, copied again). */
    internal var shadowGen = -1
    /** The bitmap's generation after the last change told through [damage] in this step. */
    internal var undoGen = -1
    /** A change in this step nobody told the place of: the step keeps the whole layer. */
    internal var undoWhole = false
    /** Where this step's changes are, as told. */
    internal var ux0 = Int.MAX_VALUE; internal var uy0 = Int.MAX_VALUE; internal var ux1 = -1; internal var uy1 = -1
    internal fun undoBegin() {
        undoGen = bitmap.generationId; undoWhole = false
        ux0 = Int.MAX_VALUE; uy0 = Int.MAX_VALUE; ux1 = -1; uy1 = -1
    }
    internal fun clearDamage() { damageFull = false; dx0 = Int.MAX_VALUE; dy0 = Int.MAX_VALUE; dx1 = -1; dy1 = -1 }
}

/**
 * A painting over one picture: the picture (a working copy, at most ~2048 px) and its layers,
 * bottom to top. Each stroke snapshots its layer first, for undo.
 */
/**
 * ... [reference]: ◧ Studio - the picture to paint from, shown beside this blank canvas (not
 * painted on); [base] the painting over that picture, to go back to when Studio is turned off.
 */
class PaintDoc(
    val uri: Uri, val name: String, val source: Bitmap,
    val reference: Bitmap? = null, val base: PaintDoc? = null,
) {
    val width = source.width
    val height = source.height
    val sourceImage: ImageBitmap = source.asImageBitmap()
    val referenceImage: ImageBitmap? = reference?.asImageBitmap()

    /** 💼 Opened from a project: the picture's own file as it was in it (saved back as it is). */
    var pictureBytes: ByteArray? = null

    /** ◧ Studio: a blank canvas with the picture beside it. */
    val isStudio: Boolean get() = reference != null
    val layers = mutableStateListOf<PaintLayer>()
    var active by mutableIntStateOf(0)

    /** 🎮 Where strokes can be laid on the graphics card (the paint screen's GPU canvas while it shows), or null. */
    @Volatile var card: Card? = null

    /** 💧 When the paint went down where, for drying (see RealPaint). */
    val wet: WetClock by lazy { WetClock(width, height) }

    /** The picture (or a sketch's canvas) under the layers; off shows the paint alone. */
    var backgroundVisible by mutableStateOf(true)

    /** With the picture hidden: what is behind the paint, on screen and in the saved file. */
    var backdrop by mutableStateOf(Backdrop.BLACK)

    /** A sketch: its own blue-grey canvas, not a picture. */
    val isSketch: Boolean get() = uri.scheme == "ova-sketch"

    /** Bumped on every change to the pixels, so whatever draws the layers redraws. */
    var version by mutableIntStateOf(0)
        private set

    /**
     * Guide lines: lines and shapes drawn with the line / shape tools as guides - thin lines
     * over the paint to measure against, never part of the picture (not saved, not smudged).
     * In ◧ Studio each shows on both halves, at the same place.
     */
    val guideMarks = mutableStateListOf<GuideMark>()
    var guideMarksVisible by mutableStateOf(true)

    private val undoStack = ArrayDeque<UndoStep>()
    var canUndo by mutableStateOf(false)
        private set

    private var layerNo = 0

    init { addLayer() }

    val activeLayer: PaintLayer? get() = layers.getOrNull(active)
    val hasPaint: Boolean get() = layers.isNotEmpty()

    fun touched() { activeLayer?.let { it.rev++ }; version++ }

    fun addLayer(): PaintLayer {
        layerNo++
        val l = PaintLayer("Layer $layerNo", Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888))
        layers.add(l)
        active = layers.lastIndex
        version++
        return l
    }

    /** A new layer on top holding [image] (fitted to the painting), e.g. 📸 the effects burnt in. */
    fun addLayerFrom(image: Bitmap, name: String): PaintLayer {
        applyTransform()
        val l = addLayer()
        l.name = name
        Canvas(l.bitmap).drawBitmap(
            image, null, android.graphics.Rect(0, 0, width, height),
            android.graphics.Paint(android.graphics.Paint.FILTER_BITMAP_FLAG),
        )
        l.rev++
        version++
        return l
    }

    fun removeLayer(index: Int) {
        applyTransform()
        val l = layers.getOrNull(index) ?: return
        closeStep()
        l.shadow?.recycle(); l.shadow = null; l.shadowGen = -1
        undoStack.removeAll { it is UndoStep.Pixels && it.layer === l }
        undoStack.removeAll { it is UndoStep.Merge && it.lower === l }
        canUndo = undoStack.isNotEmpty()
        layers.removeAt(index)
        if (layers.isEmpty()) addLayer()
        active = active.coerceIn(0, layers.lastIndex)
        version++
    }

    fun moveLayer(index: Int, up: Boolean) {
        val to = if (up) index + 1 else index - 1
        if (index !in layers.indices || to !in layers.indices) return
        val l = layers.removeAt(index)
        layers.add(to, l)
        if (active == index) active = to else if (active == to) active = index
        version++
    }

    /*
     * Undo keeps the patch a step changed, not the layer. Each layer painted on has a shadow:
     * its pixels as of the last step. A step is opened here, before the change, and holds
     * nothing; it is closed when the next thing happens to the undo stack (the next stroke's
     * snapshot, an undo, a merge ...): the patch is then cut from the shadow where the change
     * was told (PaintLayer.damage - the same boxes the screen's tiles go by, a margin round
     * them) and the shadow brought up to the layer there. A change nobody told the place of
     * (the bitmap's generation moved on unseen: a shape, a clear, a transform, Fan) keeps the
     * whole layer, as every step did before.
     * (A copy of the whole layer at every pen-down was 16 MB at 2048 px - copied before the
     * first dab, fifteen of them kept: 240 MB.)
     */
    private var open: PaintLayer? = null

    /** Keeps the layer as it is now, so the next change can be undone. */
    fun snapshot(layer: PaintLayer) {
        closeStep()
        val gen = layer.bitmap.generationId
        val sh = layer.shadow?.takeIf { !it.isRecycled }
        if (sh == null) {
            layer.shadow = layer.bitmap.copy(Bitmap.Config.ARGB_8888, true)
        } else if (layer.shadowGen != gen) {
            // (changed since by something that was no step: an undo, a merge, drying)
            Canvas(sh).drawBitmap(layer.bitmap, 0f, 0f, SRC)
        }
        layer.shadowGen = gen
        layer.undoBegin()
        open = layer
        canUndo = true
    }

    /** The last kept step's size in bytes (the debug build's undo check reports it). */
    internal fun lastUndoBytes(): Long = when (val s = undoStack.lastOrNull()) {
        is UndoStep.Pixels -> s.saved.byteCount.toLong(); is UndoStep.Merge -> s.saved.byteCount.toLong(); else -> 0L
    }

    /** Where the open step changed [l], or null: nothing; the whole layer when it is not known. */
    private fun changedRect(l: PaintLayer): android.graphics.Rect? {
        val gen = l.bitmap.generationId
        if (gen == l.shadowGen) return null
        val whole = l.undoWhole || gen != l.undoGen || l.ux1 <= l.ux0 || l.uy1 <= l.uy0
        val r = if (whole) android.graphics.Rect(0, 0, width, height)
        else android.graphics.Rect(l.ux0 - UNDO_PAD, l.uy0 - UNDO_PAD, l.ux1 + UNDO_PAD, l.uy1 + UNDO_PAD)
        return if (r.intersect(0, 0, width, height)) r else null
    }

    /** The step under way becomes a patch on the stack (see [snapshot]). */
    private fun closeStep() {
        val l = open ?: return
        open = null
        val sh = l.shadow?.takeIf { !it.isRecycled } ?: return
        val r = changedRect(l)
        val thick = l.thickUndo
        l.thickUndo = null
        if (r == null) {
            // (nothing was changed: no step - and no thickness without paint)
            if (thick != null) l.thick?.put(thick)
            canUndo = undoStack.isNotEmpty(); return
        }
        val saved = Bitmap.createBitmap(sh, r.left, r.top, r.width(), r.height())
            .let { if (it === sh) sh.copy(Bitmap.Config.ARGB_8888, false) else it }
        Canvas(sh).apply { clipRect(r); drawBitmap(l.bitmap, 0f, 0f, SRC) }
        l.shadowGen = l.bitmap.generationId
        push(UndoStep.Pixels(l, saved, r.left, r.top, thick))
    }

    /** [patch] put back at ([x], [y]) of [l] - and of its shadow, which is the layer again then. */
    private fun putBack(l: PaintLayer, patch: Bitmap, x: Int, y: Int, src: android.graphics.Rect? = null) {
        val dst = android.graphics.Rect(x, y, x + (src?.width() ?: patch.width), y + (src?.height() ?: patch.height))
        Canvas(l.bitmap).drawBitmap(patch, src, dst, SRC)
        l.rev++
        l.damageFull = true         // (the screen's tiles: all of it again)
        l.litWhole = true
        val sh = l.shadow?.takeIf { !it.isRecycled && it !== patch }
        if (sh != null) Canvas(sh).drawBitmap(patch, src, dst, SRC)
        l.shadowGen = if (sh != null || l.shadow === patch) l.bitmap.generationId else -1
    }

    /** A guide line added (undone like a stroke). */
    fun addGuide(g: GuideMark) {
        guideMarks.add(g)
        guideMarksVisible = true
        push(UndoStep.Guide)
        version++
    }

    fun clearGuides() {
        closeStep()
        guideMarks.clear()
        undoStack.removeAll { it is UndoStep.Guide }
        canUndo = undoStack.isNotEmpty()
        version++
    }

    private fun push(step: UndoStep) {
        closeStep()
        undoStack.addLast(step)
        // (patches are small: more steps than the fifteen whole layers were, within the same memory at most)
        fun bytes() = undoStack.sumOf { when (it) { is UndoStep.Pixels -> it.saved.byteCount.toLong(); is UndoStep.Merge -> it.saved.byteCount.toLong(); else -> 0L } }
        while (undoStack.size > UNDO_STEPS || (undoStack.size > 3 && bytes() > UNDO_BYTES)) {
            when (val old = undoStack.removeFirst()) {
                is UndoStep.Pixels -> old.saved.recycle()
                is UndoStep.Merge -> old.saved.recycle()
                UndoStep.Guide -> {}
            }
        }
        canUndo = true
    }

    /**
     * ⤓ Merge down (the desktop's Ctrl+E): the layer at [index] painted into the one below, at
     * its opacity, as seen - the result keeps the lower one's name and opacity. Undo splits them.
     * A hidden upper layer is merged as it would show (its paint is not lost).
     */
    fun mergeDown(index: Int = active) {
        if (index !in 1..layers.lastIndex) return
        applyTransform()
        val upper = layers[index]
        val lower = layers[index - 1]
        closeStep()
        val saved = lower.bitmap.copy(Bitmap.Config.ARGB_8888, false)
        undoStack.removeAll { it is UndoStep.Pixels && it.layer === upper }
        val paint = android.graphics.Paint(android.graphics.Paint.FILTER_BITMAP_FLAG).apply {
            alpha = (upper.opacity.coerceIn(0f, 1f) * 255).toInt()
            blendMode = upper.blend.platform
        }
        // ⛰ the thickness goes down with the paint: the upper layer's where its paint covers
        val thickWas = lower.thick?.v?.copyOf()
        mergeThick(lower, upper)
        Canvas(lower.bitmap).drawBitmap(upper.bitmap, 0f, 0f, paint)
        lower.rev++
        layers.removeAt(index)
        push(UndoStep.Merge(lower, saved, upper, index, thickWas))
        active = index - 1
        version++
    }

    /** ⛰ [upper]'s thickness into [lower]'s, as far as [upper]'s paint covers (before its pixels are merged). */
    private fun mergeThick(lower: PaintLayer, upper: PaintLayer) {
        val up = upper.thick
        val low = lower.thick
        if (up == null && low == null) return
        val w = width; val h = height
        val map = low ?: ThickMap(w, h).also { lower.thick = it }
        if (map.w != w || map.h != h || (up != null && (up.w != w || up.h != h))) return
        val k = upper.opacity.coerceIn(0f, 1f) / 255f
        val row = IntArray(w)
        for (y in 0 until h) {
            upper.bitmap.getPixels(row, 0, w, 0, y, w, 1)
            val at = y * w
            for (x in 0 until w) {
                val a = (row[x] ushr 24) * k
                if (a <= 0f) continue
                val was = map.v[at + x].toInt() and 255
                val now = if (up != null) up.v[at + x].toInt() and 255 else ThickMap.ONE
                map.v[at + x] = (was + (now - was) * a + 0.5f).toInt().toByte()
            }
        }
        map.changed(null)
    }

    /** ⛰ [layer]'s thickness moved with its paint ([m]: from [was], the map before the transform). */
    private fun transformThick(layer: PaintLayer, was: ByteArray, m: android.graphics.Matrix) {
        val map = layer.thick ?: return
        if (was.size != map.v.size) return
        val inv = android.graphics.Matrix()
        if (!m.invert(inv)) return
        val w = map.w; val h = map.h
        val f = FloatArray(9).also { inv.getValues(it) }
        for (y in 0 until h) for (x in 0 until w) {
            // (the nearest pixel of the map as it was: thickness has no fine detail to lose)
            val sx = (f[0] * (x + 0.5f) + f[1] * (y + 0.5f) + f[2]).toInt()
            val sy = (f[3] * (x + 0.5f) + f[4] * (y + 0.5f) + f[5]).toInt()
            map.v[y * w + x] = if (sx in 0 until w && sy in 0 until h) was[sy * w + sx] else ThickMap.ONE.toByte()
        }
        map.changed(null)
    }

    // -- ⬚ Transform: the active layer moved, scaled, turned --------------------------------

    /** The layer being transformed: its pixels as they were, and where they are put now. */
    private class Xf(val layer: PaintLayer, val src: Bitmap, val m: android.graphics.Matrix, val thick: ByteArray?)
    private var xf: Xf? = null
    var transforming by mutableStateOf(false)
        private set

    private fun xfFor(layer: PaintLayer): Xf {
        xf?.takeIf { it.layer === layer }?.let { return it }
        applyTransform()
        snapshot(layer)             // (undo: the layer as it was before the transform)
        val thick = layer.thick?.v?.copyOf()
        // (undo: the whole map as it was, with the step the transform opened)
        layer.thick?.let { layer.thickUndo = it.cut(android.graphics.Rect(0, 0, it.w, it.h)) }
        return Xf(layer, layer.bitmap.copy(Bitmap.Config.ARGB_8888, false), android.graphics.Matrix(), thick).also {
            xf = it; transforming = true
        }
    }

    /**
     * Moves the layer by ([dx], [dy]) picture px, then scales it by [scale] and turns it by
     * [degrees] round ([px], [py]). Always laid from the pixels as they were before the transform
     * (one resampling, however many moves), as the desktop's ⬚ does.
     */
    fun transformLayer(layer: PaintLayer, dx: Float, dy: Float, scale: Float = 1f, degrees: Float = 0f,
                       px: Float = 0f, py: Float = 0f) {
        val t = xfFor(layer)
        t.m.postTranslate(dx, dy)
        if (scale != 1f) t.m.postScale(scale, scale, px, py)
        if (degrees != 0f) t.m.postRotate(degrees, px, py)
        layer.bitmap.eraseColor(0)
        Canvas(layer.bitmap).drawBitmap(t.src, t.m, android.graphics.Paint(android.graphics.Paint.FILTER_BITMAP_FLAG))
        layer.rev++
        version++
    }

    /** The transform kept as it is (the next stroke paints on the moved layer). */
    fun applyTransform() {
        // ⛰ the thickness follows the paint, once, where it came to rest
        xf?.let { t -> t.thick?.let { transformThick(t.layer, it, t.m); t.layer.rev++; version++ } }
        xf?.src?.recycle()
        xf = null
        transforming = false
    }

    /** The transform undone: the layer as it was before it. */
    fun cancelTransform() {
        if (xf != null) undo()
    }

    /** 👁 Layers hidden all at once (see [toggleAllLayers]): the ones to show again. */
    private var allHidden: List<PaintLayer> = emptyList()

    /**
     * 👁 Every shown layer hidden at once - to see the picture, and the effects on it, without
     * the paint - and then the same ones shown again (the desktop's Shift+H); layers hidden
     * before stay hidden. With nothing remembered and all hidden: all shown.
     */
    fun toggleAllLayers() {
        val shown = layers.filter { it.visible }
        if (shown.isNotEmpty()) {
            allHidden = shown
            shown.forEach { it.visible = false }
        } else {
            val back = allHidden.filter { l -> layers.any { it === l } }.ifEmpty { layers.toList() }
            allHidden = emptyList()
            back.forEach { it.visible = true }
        }
        version++
    }

    val allLayersHidden: Boolean get() = layers.none { it.visible }

    fun undo() {
        // (a transform under way ends: undo puts the layer back as it was before it)
        xf?.src?.recycle(); xf = null; transforming = false
        open?.let { l ->
            // the step still under way (a stroke just drawn): the layer back from its shadow
            open = null
            val sh = l.shadow?.takeIf { !it.isRecycled }
            val r = if (sh != null) changedRect(l) else null
            if (sh != null && r != null) putBack(l, sh, r.left, r.top, r)
            l.thickUndo?.let { l.thick?.put(it); l.rev++ }       // ⛰ (its thickness as it was, too)
            l.thickUndo = null
            canUndo = undoStack.isNotEmpty()
            version++
            return
        }
        when (val step = undoStack.removeLastOrNull() ?: return) {
            is UndoStep.Pixels -> {
                putBack(step.layer, step.saved, step.x, step.y)
                step.saved.recycle()
                step.thick?.let { step.layer.thick?.put(it) }    // ⛰
            }
            UndoStep.Guide -> guideMarks.removeLastOrNull()
            is UndoStep.Merge -> {
                // ⤓ split again: the lower layer as it was, the upper back in its place
                step.lower.rev++
                step.lower.bitmap.eraseColor(0)
                Canvas(step.lower.bitmap).drawBitmap(step.saved, 0f, 0f, null)
                step.saved.recycle()
                // ⛰ the lower layer's thickness as it was (none before: back to plain)
                step.lower.thick?.let { m ->
                    val was = step.thick
                    if (was != null && was.size == m.v.size) System.arraycopy(was, 0, m.v, 0, was.size)
                    else m.v.fill(ThickMap.ONE.toByte())
                    m.changed(null)
                }
                val at = step.index.coerceIn(0, layers.size)
                layers.add(at, step.upper)
                active = at
            }
        }
        canUndo = undoStack.isNotEmpty()
        version++
    }

    /**
     * The picture as it looks under and including [upTo] (the active layer by default):
     * ARGB pixels of [x, y, w, h], opaque.
     */
    fun readComposite(x: Int, y: Int, w: Int, h: Int, upTo: Int = active): IntArray {
        if (!compositeByHand && w * h >= 64) return readCompositeDrawn(x, y, w, h, upTo)
        return readCompositeByHand(x, y, w, h, upTo)
    }

    private var scratch: Bitmap? = null
    private val scratchPaint = Paint()
    private val scratchSrc = android.graphics.Rect()
    private val scratchDst = android.graphics.Rect()

    /**
     * [readComposite] put together by the platform's own drawing (Skia, native) into a small
     * scratch bitmap - the picture, then each layer at its opacity in its blend mode, as
     * [flatten] saves them - and read out once. By hand (below) it was a Kotlin loop over
     * every pixel of every layer: the brushes that work on what is under them (Smudge, Mix,
     * Smear, Push, Noise, Distort, a blend mode, Watercolor) read tile after tile so before
     * their first dab showed - 30-130 ms at a pen-down with a 200 px brush on a phone.
     * The two agree to a level or two (rounding).
     */
    @Synchronized
    private fun readCompositeDrawn(x: Int, y: Int, w: Int, h: Int, upTo: Int): IntArray {
        var s = scratch
        if (s == null || s.isRecycled || s.width < w || s.height < h) {
            s?.recycle()
            s = Bitmap.createBitmap(maxOf(w, s?.width ?: 0, 256), maxOf(h, s?.height ?: 0, 256), Bitmap.Config.ARGB_8888)
            scratch = s
        }
        val c = Canvas(s!!)
        scratchSrc.set(x, y, x + w, y + h)
        scratchDst.set(0, 0, w, h)
        val p = scratchPaint
        p.alpha = 255
        p.blendMode = android.graphics.BlendMode.SRC
        c.drawBitmap(source, scratchSrc, scratchDst, p)
        for (li in 0..upTo.coerceAtMost(layers.lastIndex)) {
            val l = layers[li]
            if (!l.visible || l.opacity <= 0f) continue
            p.alpha = (l.opacity.coerceIn(0f, 1f) * 255).toInt()
            p.blendMode = l.blend.platform
            c.drawBitmap(l.bitmap, scratchSrc, scratchDst, p)
        }
        val out = IntArray(w * h)
        s.getPixels(out, 0, w, 0, 0, w, h)
        return out
    }

    /** [readComposite] worked out pixel by pixel here (one pixel, and what the checks compare with). */
    internal fun readCompositeByHand(x: Int, y: Int, w: Int, h: Int, upTo: Int = active): IntArray {
        val out = IntArray(w * h)
        source.getPixels(out, 0, w, x, y, w, h)
        val tmp = IntArray(w * h)
        for (li in 0..upTo.coerceAtMost(layers.lastIndex)) {
            val l = layers[li]
            if (!l.visible || l.opacity <= 0f) continue
            l.bitmap.getPixels(tmp, 0, w, x, y, w, h)
            for (i in out.indices) {
                val s = tmp[i]
                val a = ((s ushr 24) * l.opacity).toInt()
                if (a == 0) continue
                val d = out[i]
                val ia = 255 - a
                var sr = (s shr 16) and 255; var sg = (s shr 8) and 255; var sb = s and 255
                if (l.blend != PaintBlend.NORMAL) {
                    // the layer's colour mixed with what is under it, as its blend mode does
                    fun mix(bc: Int, sc: Int) = (blendChannel(l.blend, bc / 255f, sc / 255f) * 255f + 0.5f).toInt().coerceIn(0, 255)
                    sr = mix((d shr 16) and 255, sr); sg = mix((d shr 8) and 255, sg); sb = mix(d and 255, sb)
                }
                val r = (sr * a + ((d shr 16) and 255) * ia) / 255
                val g = (sg * a + ((d shr 8) and 255) * ia) / 255
                val b = (sb * a + (d and 255) * ia) / 255
                out[i] = (0xFF shl 24) or (r shl 16) or (g shl 8) or b
            }
        }
        return out
    }

    /**
     * One pixel of [readComposite] - the same arithmetic - with nothing allocated: for a brush
     * that asks about a few points (the wet bristles: one a hair), not an area.
     */
    fun compositeAt(x: Int, y: Int, upTo: Int = active): Int {
        var d = source.getPixel(x, y)
        for (li in 0..upTo.coerceAtMost(layers.lastIndex)) {
            val l = layers[li]
            if (!l.visible || l.opacity <= 0f) continue
            val s = l.bitmap.getPixel(x, y)
            val a = ((s ushr 24) * l.opacity).toInt()
            if (a == 0) continue
            val ia = 255 - a
            var sr = (s shr 16) and 255; var sg = (s shr 8) and 255; var sb = s and 255
            if (l.blend != PaintBlend.NORMAL) {
                sr = (blendChannel(l.blend, ((d shr 16) and 255) / 255f, sr / 255f) * 255f + 0.5f).toInt().coerceIn(0, 255)
                sg = (blendChannel(l.blend, ((d shr 8) and 255) / 255f, sg / 255f) * 255f + 0.5f).toInt().coerceIn(0, 255)
                sb = (blendChannel(l.blend, (d and 255) / 255f, sb / 255f) * 255f + 0.5f).toInt().coerceIn(0, 255)
            }
            val r = (sr * a + ((d shr 16) and 255) * ia) / 255
            val g = (sg * a + ((d shr 8) and 255) * ia) / 255
            val b = (sb * a + (d and 255) * ia) / 255
            d = (0xFF shl 24) or (r shl 16) or (g shl 8) or b
        }
        return d
    }

    fun colourAt(x: Int, y: Int): Int =
        readComposite(x.coerceIn(0, width - 1), y.coerceIn(0, height - 1), 1, 1, layers.lastIndex)[0]

    /** The picture with every visible layer, as one bitmap (the paint alone, transparent, when the picture is hidden). */
    fun flatten(): Bitmap {
        val out = if (backgroundVisible) source.copy(Bitmap.Config.ARGB_8888, true)
        else Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888).also { b ->
            // the picture hidden: the paint on black or white, or alone (transparent)
            when (backdrop) {
                Backdrop.BLACK -> b.eraseColor(0xFF000000.toInt())
                Backdrop.WHITE -> b.eraseColor(0xFFFFFFFF.toInt())
                Backdrop.TRANSPARENT -> Unit
            }
        }
        val c = Canvas(out)
        val p = Paint(Paint.FILTER_BITMAP_FLAG)
        for (l in layers) {
            if (!l.visible || l.opacity <= 0f) continue
            p.alpha = (l.opacity * 255).toInt()
            p.blendMode = l.blend.platform
            if (l.impasto) {
                // ⛰ saved as seen: the paint lit like relief
                val lit = Impasto.lit(l)
                c.drawBitmap(lit, 0f, 0f, p)
                lit.recycle()
            } else {
                // 🧵 thin paint off the canvas's gaps, as on screen
                val t = RealPaint.toothed(l.bitmap)
                c.drawBitmap(t, 0f, 0f, p)
                if (t !== l.bitmap) t.recycle()
            }
        }
        // 🧵 the canvas's light and shade over it all, as on screen
        RealPaint.drawCanvas(c, android.graphics.RectF(0f, 0f, width.toFloat(), height.toFloat()), width, height)
        return out
    }

    /** Saves the picture with its paint as a PNG in Pictures/Ova Viewer; returns its name. */
    suspend fun saveFlattened(context: Context): String = withContext(Dispatchers.IO) {
        val bmp = flatten()
        val base = name.substringBeforeLast('.')
        val kind = if (backgroundVisible) "painted" else when (backdrop) {
            Backdrop.BLACK -> "paint_on_black"; Backdrop.WHITE -> "paint_on_white"; Backdrop.TRANSPARENT -> "paint"
        }
        val fileName = "${base}_${kind}_${System.currentTimeMillis() / 1000}.png"
        val resolver = context.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.Images.Media.DISPLAY_NAME, fileName)
            put(MediaStore.Images.Media.MIME_TYPE, "image/png")
            put(MediaStore.Images.Media.RELATIVE_PATH, "Pictures/Ova Viewer")
            put(MediaStore.Images.Media.IS_PENDING, 1)
        }
        val uri = resolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values) ?: error("can't create the file")
        resolver.openOutputStream(uri)?.use { bmp.compress(Bitmap.CompressFormat.PNG, 100, it) } ?: error("can't write the file")
        values.clear()
        values.put(MediaStore.Images.Media.IS_PENDING, 0)
        resolver.update(uri, values, null, null)
        bmp.recycle()
        "Pictures/Ova Viewer/$fileName"
    }
}

private val SRC = Paint().apply { xfermode = android.graphics.PorterDuffXfermode(android.graphics.PorterDuff.Mode.SRC) }
/** Round what a step was told it changed: kept and put back that much wider (the tips' soft rims). */
private const val UNDO_PAD = 24
private const val UNDO_STEPS = 40
private const val UNDO_BYTES = 96L * 1024 * 1024

/** [PaintDoc.readComposite] by the Kotlin loop, as it was (the debug build's benchmark compares the two). */
@Volatile internal var compositeByHand = false

/** One step back: a layer's pixels as they were, or the last guide line. */
private sealed interface UndoStep {
    /** [saved]: the layer's pixels as they were, of the piece at ([x], [y]) the step changed. */
    /** ([thick]: ⛰ the piece of the layer's thickness the step changed, as it was) */
    class Pixels(val layer: PaintLayer, val saved: Bitmap, val x: Int = 0, val y: Int = 0, val thick: ThickPatch? = null) : UndoStep
    data object Guide : UndoStep
    /** ⤓ A merge down: the lower layer's pixels before it, and the upper layer taken in (at [index]). */
    class Merge(val lower: PaintLayer, val saved: Bitmap, val upper: PaintLayer, val index: Int, val thick: ByteArray? = null) : UndoStep
}

/** A guide line or shape (picture px), in its colour; see PaintDoc.guideMarks. */
data class GuideMark(
    val tool: PaintTool,
    val a: android.graphics.PointF,
    val b: android.graphics.PointF,
    val lasso: List<android.graphics.PointF>,
    val colour: Int,
)

/** What shows behind the paint with the picture hidden (and is saved so). */
enum class Backdrop(val label: String) { BLACK("Black"), WHITE("White"), TRANSPARENT("Transparent") }
