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

internal fun DrawScope.drawChecker(r: Rect) = clipRect(r.left, r.top, r.right, r.bottom) {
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

internal fun Offset.toPointF() = PointF(x, y)
internal fun PointF.toOffset() = Offset(x, y)

/** The draft's preview on screen: a thin light line with a dark edge; a fill shown faintly. */
internal fun DrawScope.drawDraft(d: ShapeDraft, r: Rect, scale: Float, fill: Boolean, colour: Color) {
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
internal fun DrawScope.drawGuideMark(g: GuideMark, r: Rect, scale: Float) {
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
internal object ImpastoWork { val mutex = kotlinx.coroutines.sync.Mutex() }

/** The backdrop button's face: a black or white disc, or a checkered one for transparent. */
