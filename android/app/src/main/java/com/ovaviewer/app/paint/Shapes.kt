package com.ovaviewer.app.paint

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.graphics.PointF
import android.graphics.PorterDuff
import android.graphics.PorterDuffXfermode
import android.graphics.RectF
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.ceil
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlin.math.sqrt

/** What a finger does in paint mode: paint freehand, or draw a line / shape. */
enum class PaintTool(val label: String) {
    FREEHAND("Brush"), LINE("Line"), RECT("Rectangle"), ELLIPSE("Ellipse"), LASSO("Lasso"),
    /** move, scale and turn the active layer (one finger moves, two scale and turn) */
    TRANSFORM("Transform");

    val takesFill: Boolean get() = this == RECT || this == ELLIPSE || this == LASSO
}

/**
 * Lines and shapes, as on the desktop: a line or a shape's outline is painted with the brush
 * as it is set (bristles, texture, smudge, blend mode…) run along it; a filled shape is laid in
 * the colour at the brush's opacity and blend mode (Erase cuts it out).
 */
object Shapes {
    private val STEP = (15.0 * PI / 180.0).toFloat()

    /**
     * Snapped end point: a line in 15° steps; a rectangle a square, an ellipse a circle
     * (the larger side).
     */
    fun snap(tool: PaintTool, a: PointF, b: PointF): PointF = when (tool) {
        PaintTool.LINE -> {
            val len = hypot(b.x - a.x, b.y - a.y)
            val ang = (atan2(b.y - a.y, b.x - a.x) / STEP).roundToInt() * STEP
            PointF(a.x + len * cos(ang), a.y + len * sin(ang))
        }
        PaintTool.RECT, PaintTool.ELLIPSE -> {
            val d = max(abs(b.x - a.x), abs(b.y - a.y))
            PointF(a.x + d * (if (b.x >= a.x) 1f else -1f), a.y + d * (if (b.y >= a.y) 1f else -1f))
        }
        else -> b
    }

    /** The shape as a path (picture pixels). */
    fun path(tool: PaintTool, a: PointF, b: PointF, lasso: List<PointF>): Path = Path().apply {
        when (tool) {
            PaintTool.LINE -> { moveTo(a.x, a.y); lineTo(b.x, b.y) }
            PaintTool.RECT -> addRect(min(a.x, b.x), min(a.y, b.y), max(a.x, b.x), max(a.y, b.y), Path.Direction.CW)
            PaintTool.ELLIPSE -> addOval(RectF(min(a.x, b.x), min(a.y, b.y), max(a.x, b.x), max(a.y, b.y)), Path.Direction.CW)
            PaintTool.LASSO -> if (lasso.isNotEmpty()) {
                moveTo(lasso[0].x, lasso[0].y)
                for (p in lasso.drop(1)) lineTo(p.x, p.y)
                close()
            }
            PaintTool.FREEHAND, PaintTool.TRANSFORM -> Unit
        }
    }

    /** Points along the line / outline, about [step] apart (the brush fills in between). */
    fun outline(tool: PaintTool, a: PointF, b: PointF, lasso: List<PointF>, step: Float): List<PointF> {
        fun along(p: PointF, q: PointF, out: MutableList<PointF>) {
            val n = max(1, ceil(hypot(q.x - p.x, q.y - p.y) / step).toInt())
            for (i in 1..n) out += PointF(p.x + (q.x - p.x) * i / n, p.y + (q.y - p.y) * i / n)
        }
        val out = ArrayList<PointF>()
        when (tool) {
            PaintTool.LINE -> { out += a; along(a, b, out) }
            PaintTool.RECT -> {
                val c = listOf(PointF(a.x, a.y), PointF(b.x, a.y), PointF(b.x, b.y), PointF(a.x, b.y), PointF(a.x, a.y))
                out += c[0]; for (i in 0 until 4) along(c[i], c[i + 1], out)
            }
            PaintTool.ELLIPSE -> {
                val cx = (a.x + b.x) / 2; val cy = (a.y + b.y) / 2
                val rx = abs(b.x - a.x) / 2; val ry = abs(b.y - a.y) / 2
                // Ramanujan's perimeter, for the number of points
                val per = (PI * (3 * (rx + ry) - sqrt(((3 * rx + ry) * (rx + 3 * ry)).toDouble()))).toFloat()
                val n = max(12, ceil(per / step).toInt())
                for (i in 0..n) {
                    val t = (2 * PI * i / n).toFloat()
                    out += PointF(cx + rx * cos(t), cy + ry * sin(t))
                }
            }
            PaintTool.LASSO -> if (lasso.size > 1) {
                out += lasso[0]
                for (i in 1 until lasso.size) along(lasso[i - 1], lasso[i], out)
                along(lasso.last(), lasso[0], out)
            }
            PaintTool.FREEHAND, PaintTool.TRANSFORM -> Unit
        }
        return out
    }

    /** Lays the shape on [layer] (with an undo step). */
    fun apply(
        doc: PaintDoc, layer: PaintLayer, s: BrushSettings, colour: Int,
        tool: PaintTool, fill: Boolean, a: PointF, b: PointF, lasso: List<PointF>,
    ) {
        if (tool == PaintTool.LASSO && lasso.size < 3) return
        if (tool != PaintTool.LASSO && hypot(b.x - a.x, b.y - a.y) < 1f) return
        doc.snapshot(layer)
        val canFill = fill && tool.takesFill && (s.mode == BrushMode.PAINT || s.mode == BrushMode.ERASE)
        if (canFill) {
            fillShape(doc, layer, s, JitterPalette(colour, s), path(tool, a, b, lasso))
        } else {
            // the brush, run along the line / outline
            val pts = outline(tool, a, b, lasso, max(2f, s.size * 0.25f))
            if (pts.isEmpty()) return
            val stroke = startStroke(doc, layer, s, colour, pts[0].x, pts[0].y, 0.9f)
            for (i in 1 until pts.size) stroke.moveTo(pts[i].x, pts[i].y, 0.9f)
            stroke.end()
        }
        doc.touched()
    }

    private fun fillShape(doc: PaintDoc, layer: PaintLayer, s: BrushSettings, pal: JitterPalette, path: Path) {
        val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.FILL
            color = pal.stroke or (0xFF shl 24)
            // the colour jitter, as the desktop's for shapes: one colour (each stroke), blocks
            // about half the brush size (each dab), or every pixel its own (particles)
            if (pal.particles) shader = pal.speckShader(1f)
            else if (pal.perDab) shader = pal.speckShader(maxOf(2f, s.size * 0.5f))
            alpha = (s.opacity * 255).roundToInt().coerceIn(1, 255)
            if (s.mode == BrushMode.ERASE) xfermode = PorterDuffXfermode(PorterDuff.Mode.DST_OUT)
        }
        if (s.mode == BrushMode.ERASE || s.blend == PaintBlend.NORMAL) {
            Canvas(layer.bitmap).drawPath(path, paint)
            return
        }
        // a blend mode: the fill laid in a buffer, then blended with what is under it
        val bounds = RectF().also { path.computeBounds(it, true) }
        val x0 = bounds.left.toInt().coerceIn(0, doc.width - 1)
        val y0 = bounds.top.toInt().coerceIn(0, doc.height - 1)
        val x1 = ceil(bounds.right).toInt().coerceIn(0, doc.width - 1)
        val y1 = ceil(bounds.bottom).toInt().coerceIn(0, doc.height - 1)
        val buffer = Bitmap.createBitmap(doc.width, doc.height, Bitmap.Config.ARGB_8888)
        Canvas(buffer).drawPath(path, paint)
        val original = layer.bitmap.copy(Bitmap.Config.ARGB_8888, false)
        blendBufferOnto(doc, layer, doc.layers.indexOf(layer), original, buffer, x0, y0, x1 - x0 + 1, y1 - y0 + 1, s.blend)
        buffer.recycle(); original.recycle()
    }
}
