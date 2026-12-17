package com.ovaviewer.app.paint

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.PorterDuff
import android.graphics.PorterDuffXfermode
import android.graphics.Rect
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import kotlin.math.max
import kotlin.math.min

/**
 * A layer as it is drawn on screen: in tiles of [T] px, each its own bitmap.
 *
 * Why (the user: "a brush of 440 is extremely slow on the A57"): a bitmap drawn on screen goes
 * to the graphics card whole whenever any of its pixels changed - the whole layer (a 2048 px
 * picture: 12 MB) after every brush move, every frame. The brush itself took ~0.2 ms a move;
 * the frames took 29 ms (emulator) and far more on the phone. Now only the tiles the brush
 * touched are copied over (and so sent again): a few small ones instead of the whole layer.
 *
 * What changed comes from the strokes ([PaintLayer.damage]); anything else that changed the
 * layer's pixels (undo, merge, transform, clear, open...) is seen by the bitmap's generation id
 * not being the one last known, and the whole layer is copied, as before.
 *
 * Each tile keeps a 1 px apron of its neighbours, so smooth (bilinear) scaling has the right
 * pixels on its edges - no seams between the tiles.
 */
class LayerTiles(private val layer: PaintLayer) {
    private val w = layer.bitmap.width
    private val h = layer.bitmap.height
    private val cols = (w + T - 1) / T
    private val rows = (h + T - 1) / T
    private val bmps = arrayOfNulls<Bitmap>(cols * rows)
    private val imgs = arrayOfNulls<ImageBitmap>(cols * rows)
    private val copy = Paint().apply { xfermode = PorterDuffXfermode(PorterDuff.Mode.SRC) }
    private var gen = -1
    private var canvasGen = -1      // 🧵 the canvas the tiles were made with (its tooth)
    private var px = IntArray(0)
    private val src = Rect()
    private val dst = Rect()

    /** Brings the tiles up to date with the layer (only what changed). */
    fun sync() {
        val bmp = layer.bitmap
        val g = bmp.generationId
        val cg = RealPaint.canvasGen
        if (g == gen && !layer.damageFull && cg == canvasGen) { layer.clearDamage(); return }
        val full = gen == -1 || layer.damageFull || g != layer.knownGen || layer.dx1 < layer.dx0 || cg != canvasGen
        if (full && gen != -1) layer.litWhole = true     // (⛰ a change no stroke made: the whole layer lit again)
        val x0 = if (full) 0 else max(0, layer.dx0 - 1)
        val y0 = if (full) 0 else max(0, layer.dy0 - 1)
        val x1 = if (full) w else min(w, layer.dx1 + 2)
        val y1 = if (full) h else min(h, layer.dy1 + 2)
        for (ty in 0 until rows) for (tx in 0 until cols) {
            // the tile's pixels, with its apron
            val sx0 = max(0, tx * T - 1); val sy0 = max(0, ty * T - 1)
            val sx1 = min(w, (tx + 1) * T + 1); val sy1 = min(h, (ty + 1) * T + 1)
            val ix0 = max(x0, sx0); val iy0 = max(y0, sy0); val ix1 = min(x1, sx1); val iy1 = min(y1, sy1)
            if (ix1 <= ix0 || iy1 <= iy0) continue
            val i = ty * cols + tx
            val t = bmps[i] ?: Bitmap.createBitmap(sx1 - sx0, sy1 - sy0, Bitmap.Config.ARGB_8888).also {
                bmps[i] = it; imgs[i] = it.asImageBitmap()
            }
            src.set(ix0, iy0, ix1, iy1)
            dst.set(ix0 - sx0, iy0 - sy0, ix1 - sx0, iy1 - sy0)
            Canvas(t).drawBitmap(bmp, src, dst, copy)
            if (RealPaint.toothOn && !layer.noTooth) {
                // 🧵 thin paint off the canvas's gaps - only what changed, live as it is painted
                val dw = ix1 - ix0; val dh = iy1 - iy0
                if (px.size < dw * dh) px = IntArray(dw * dh)
                t.getPixels(px, 0, dw, ix0 - sx0, iy0 - sy0, dw, dh)
                RealPaint.applyTooth(px, dw, dh, ix0, iy0, w, h)
                t.setPixels(px, 0, dw, ix0 - sx0, iy0 - sy0, dw, dh)
            }
        }
        gen = g
        canvasGen = cg
        layer.knownGen = g
        layer.clearDamage()
    }

    /**
     * Each tile to [draw]: its image, where its own pixels are in it (x, y, w, h - the apron
     * left out) and where they are in the layer (x, y).
     */
    inline fun forEach(draw: (ImageBitmap, Int, Int, Int, Int, Int, Int) -> Unit) {
        for (ty in 0 until rowsCount) for (tx in 0 until colsCount) {
            val img = image(ty * colsCount + tx) ?: continue
            val cx0 = tx * T; val cy0 = ty * T
            val cx1 = min(width, cx0 + T); val cy1 = min(height, cy0 + T)
            draw(img, if (tx == 0) 0 else 1, if (ty == 0) 0 else 1, cx1 - cx0, cy1 - cy0, cx0, cy0)
        }
    }

    val colsCount get() = cols
    val rowsCount get() = rows
    val width get() = w
    val height get() = h
    fun image(i: Int): ImageBitmap? = imgs[i]

    companion object { const val T = 512 }
}

/**
 * Tells the layer where a stroke changed it (see [LayerTiles]): each move's way, grown by how
 * far the brush lays paint round it. A change it didn't make itself (between its moves) shows
 * as an unknown generation id: then the whole layer.
 */
internal class Damaging(private val inner: Stroke, private val layer: PaintLayer, s: BrushSettings) : Stroke {
    // half the brush across (Spray: its cloud) and a little more - bristle hairs spread and lag,
    // dabs scatter by Scatter × size: what a move can change round its way. (Twice the reach
    // on every side made a big brush's every move the whole layer again.)
    // (💧 Watercolor: its wash lays a rim's blur past the dabs too)
    private val m = max(s.reach() * 0.6f + s.size * s.scatter + 12f, if (s.tip == BrushTip.WATER) s.reach() * 0.75f + 6f else 0f)
    private var lx = Float.NaN
    private var ly = 0f
    // the moves since the last flush (a stroke that lays its paint at the flush: see Stroke.flush)
    private var fx0 = Float.MAX_VALUE; private var fy0 = Float.MAX_VALUE; private var fx1 = -Float.MAX_VALUE; private var fy1 = -Float.MAX_VALUE

    private fun around(x: Float, y: Float, work: () -> Unit) {
        val bmp = layer.bitmap
        if (bmp.generationId != layer.knownGen) layer.damageFull = true
        if (bmp.generationId != layer.undoGen) layer.undoWhole = true      // (changed unseen: undo keeps it all)
        work()
        val ax = if (lx.isNaN()) x else lx; val ay = if (lx.isNaN()) y else ly
        layer.damage((min(ax, x) - m).toInt(), (min(ay, y) - m).toInt(), (max(ax, x) + m).toInt(), (max(ay, y) + m).toInt())
        layer.knownGen = bmp.generationId
        val px = if (lx.isNaN()) x else lx; val py = if (lx.isNaN()) y else ly
        fx0 = min(fx0, min(px, x)); fy0 = min(fy0, min(py, y)); fx1 = max(fx1, max(px, x)); fy1 = max(fy1, max(py, y))
        lx = x; ly = y
    }

    override fun moveTo(x: Float, y: Float, pressure: Float) = around(x, y) { inner.moveTo(x, y, pressure) }

    override fun flush() {
        val bmp = layer.bitmap
        if (bmp.generationId != layer.knownGen) layer.damageFull = true
        if (bmp.generationId != layer.undoGen) layer.undoWhole = true
        inner.flush()
        if (fx1 >= fx0) layer.damage((fx0 - m).toInt(), (fy0 - m).toInt(), (fx1 + m).toInt(), (fy1 + m).toInt())
        layer.knownGen = bmp.generationId
        fx0 = Float.MAX_VALUE; fy0 = Float.MAX_VALUE; fx1 = -Float.MAX_VALUE; fy1 = -Float.MAX_VALUE
    }

    override fun end() {
        flush()
        if (lx.isNaN()) { inner.end(); return }
        around(lx, ly) { inner.end() }
    }

    override fun at(ms: Long, unit: Float) = inner.at(ms, unit)
}
