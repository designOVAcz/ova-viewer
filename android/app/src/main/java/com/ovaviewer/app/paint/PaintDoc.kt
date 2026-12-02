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
    val image: ImageBitmap = bitmap.asImageBitmap()

    /** ⛰ Impasto: the paint lit like relief (see Impasto), with its depth and gloss (0..1). */
    var impasto by mutableStateOf(false)
    var impastoDepth by mutableFloatStateOf(0.5f)
    var impastoGloss by mutableFloatStateOf(0.25f)
    /** Bumped when this layer's pixels change (the lit image is then out of date). */
    var rev = 0
    /** The lit image, and the revision / settings it was made for. */
    var litImage by mutableStateOf<ImageBitmap?>(null)
    var litKey = -1L
    fun impastoKey(): Long = rev.toLong() * 10000 + (impastoDepth * 99).toInt() * 100 + (impastoGloss * 99).toInt()

    /** What to draw: the lit image when impasto is on and it is up to date, else the paint as it is. */
    val shown: ImageBitmap get() = litImage?.takeIf { impasto && litKey == impastoKey() } ?: image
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

    /** ◧ Studio: a blank canvas with the picture beside it. */
    val isStudio: Boolean get() = reference != null
    val layers = mutableStateListOf<PaintLayer>()
    var active by mutableIntStateOf(0)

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

    fun removeLayer(index: Int) {
        val l = layers.getOrNull(index) ?: return
        undoStack.removeAll { it is UndoStep.Pixels && it.layer === l }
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
        while (undoStack.size > 15) (undoStack.removeFirst() as? UndoStep.Pixels)?.saved?.recycle()
        canUndo = true
    }

    fun undo() {
        when (val step = undoStack.removeLastOrNull() ?: return) {
            is UndoStep.Pixels -> {
                step.layer.rev++
                step.layer.bitmap.eraseColor(0)
                Canvas(step.layer.bitmap).drawBitmap(step.saved, 0f, 0f, null)
                step.saved.recycle()
            }
            UndoStep.Guide -> guideMarks.removeLastOrNull()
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
                val r = (((s shr 16) and 255) * a + ((d shr 16) and 255) * ia) / 255
                val g = (((s shr 8) and 255) * a + ((d shr 8) and 255) * ia) / 255
                val b = ((s and 255) * a + (d and 255) * ia) / 255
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
            if (l.impasto) {
                // ⛰ saved as seen: the paint lit like relief
                val lit = Impasto.lit(l)
                c.drawBitmap(lit, 0f, 0f, p)
                lit.recycle()
            } else c.drawBitmap(l.bitmap, 0f, 0f, p)
        }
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
