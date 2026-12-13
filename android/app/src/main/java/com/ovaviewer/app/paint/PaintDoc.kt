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
    var opacity by mutableFloatStateOf(1f)
    /** How the layer mixes with what is under it (the desktop's layer blend modes). */
    var blend by mutableStateOf(PaintBlend.NORMAL)
    val image: ImageBitmap = bitmap.asImageBitmap()

    /** ⛰ Impasto: the paint lit like relief (see Impasto), with its depth and gloss (0..1). */
    var impasto by mutableStateOf(false)
    var impastoDepth by mutableFloatStateOf(0.5f)
    var impastoGloss by mutableFloatStateOf(0.25f)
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
    fun impastoKey(): Long = rev.toLong() * 10000 + (impastoDepth * 99).toInt() * 100 + (impastoGloss * 99).toInt() +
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

    /** Keeps the layer as it is now, so the next change can be undone. */
    fun snapshot(layer: PaintLayer) {
        push(UndoStep.Pixels(layer, layer.bitmap.copy(Bitmap.Config.ARGB_8888, false)))
    }

    /** A guide line added (undone like a stroke). */
    fun addGuide(g: GuideMark) {
        guideMarks.add(g)
        guideMarksVisible = true
        push(UndoStep.Guide)
        version++
    }

    fun clearGuides() {
        guideMarks.clear()
        undoStack.removeAll { it is UndoStep.Guide }
        canUndo = undoStack.isNotEmpty()
        version++
    }

    private fun push(step: UndoStep) {
        undoStack.addLast(step)
        while (undoStack.size > 15) {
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
        val saved = lower.bitmap.copy(Bitmap.Config.ARGB_8888, false)
        undoStack.removeAll { it is UndoStep.Pixels && it.layer === upper }
        val paint = android.graphics.Paint(android.graphics.Paint.FILTER_BITMAP_FLAG).apply {
            alpha = (upper.opacity.coerceIn(0f, 1f) * 255).toInt()
            blendMode = upper.blend.platform
        }
        Canvas(lower.bitmap).drawBitmap(upper.bitmap, 0f, 0f, paint)
        lower.rev++
        layers.removeAt(index)
        push(UndoStep.Merge(lower, saved, upper, index))
        active = index - 1
        version++
    }

    // -- ⬚ Transform: the active layer moved, scaled, turned --------------------------------

    /** The layer being transformed: its pixels as they were, and where they are put now. */
    private class Xf(val layer: PaintLayer, val src: Bitmap, val m: android.graphics.Matrix)
    private var xf: Xf? = null
    var transforming by mutableStateOf(false)
        private set

    private fun xfFor(layer: PaintLayer): Xf {
        xf?.takeIf { it.layer === layer }?.let { return it }
        applyTransform()
        snapshot(layer)             // (undo: the layer as it was before the transform)
        return Xf(layer, layer.bitmap.copy(Bitmap.Config.ARGB_8888, false), android.graphics.Matrix()).also {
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
        when (val step = undoStack.removeLastOrNull() ?: return) {
            is UndoStep.Pixels -> {
                step.layer.rev++
                step.layer.bitmap.eraseColor(0)
                Canvas(step.layer.bitmap).drawBitmap(step.saved, 0f, 0f, null)
                step.saved.recycle()
            }
            UndoStep.Guide -> guideMarks.removeLastOrNull()
            is UndoStep.Merge -> {
                // ⤓ split again: the lower layer as it was, the upper back in its place
                step.lower.rev++
                step.lower.bitmap.eraseColor(0)
                Canvas(step.lower.bitmap).drawBitmap(step.saved, 0f, 0f, null)
                step.saved.recycle()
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

/** One step back: a layer's pixels as they were, or the last guide line. */
private sealed interface UndoStep {
    class Pixels(val layer: PaintLayer, val saved: Bitmap) : UndoStep
    data object Guide : UndoStep
    /** ⤓ A merge down: the lower layer's pixels before it, and the upper layer taken in (at [index]). */
    class Merge(val lower: PaintLayer, val saved: Bitmap, val upper: PaintLayer, val index: Int) : UndoStep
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
