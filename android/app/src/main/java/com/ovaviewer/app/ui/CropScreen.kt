package com.ovaviewer.app.ui

import android.graphics.Bitmap
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.systemBars
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import coil3.imageLoader
import coil3.request.ImageRequest
import coil3.request.SuccessResult
import coil3.request.allowHardware
import coil3.toBitmap
import kotlin.math.abs
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * ✂ Crop, as the desktop's: a frame over the picture - drag a corner or an edge to size it,
 * the inside to move it - and ✓ keeps what is inside, saved as a new picture (full size) in
 * Pictures/Ova Viewer. The original is kept.
 */
@Composable
fun CropScreen(vm: ViewerViewModel, onBack: () -> Unit) {
    BackHandler(onBack = onBack)
    val item = vm.cropItem
    if (item == null) { LaunchedEffect(Unit) { onBack() }; return }
    val context = LocalContext.current
    var bmp by remember(item.uri) { mutableStateOf<Bitmap?>(null) }
    LaunchedEffect(item.uri) {
        val req = ImageRequest.Builder(context).data(item.uri).size(2048, 2048).allowHardware(false).build()
        bmp = (context.imageLoader.execute(req) as? SuccessResult)?.image?.toBitmap()
    }
    // the frame, as fractions of the picture (0..1)
    var frame by remember(item.uri) { mutableStateOf(Rect(0.1f, 0.1f, 0.9f, 0.9f)) }
    var box by remember { mutableStateOf(IntSize.Zero) }
    val grab = with(LocalDensity.current) { 28.dp.toPx() }

    Box(
        Modifier
            .fillMaxSize()
            .background(Color.Black)
            .onSizeChanged { box = it },
    ) {
        val b = bmp
        if (b == null) {
            CircularProgressIndicator(Modifier.align(Alignment.Center))
        } else {
            val image = remember(b) { b.asImageBitmap() }
            // the picture fitted, with room for the bars
            val padTop = with(LocalDensity.current) { 96.dp.toPx() }
            val padBottom = with(LocalDensity.current) { 72.dp.toPx() }
            val availW = box.width.toFloat() - 2 * grab
            val availH = box.height - padTop - padBottom
            val k = if (box.width > 0) min(availW / b.width, availH / b.height) else 1f
            val pic = Rect(
                Offset((box.width - b.width * k) / 2, padTop + (availH - b.height * k) / 2),
                Size(b.width * k, b.height * k),
            )
            fun onScreen(f: Rect) = Rect(pic.left + f.left * pic.width, pic.top + f.top * pic.height,
                pic.left + f.right * pic.width, pic.top + f.bottom * pic.height)
            Canvas(
                Modifier
                    .fillMaxSize()
                    .pointerInput(pic) {
                        // which part was taken: corners / edges size it, the inside moves it
                        var part = 0
                        detectDragGestures(
                            onDragStart = { p ->
                                val s = onScreen(frame)
                                val nearL = abs(p.x - s.left) < grab; val nearR = abs(p.x - s.right) < grab
                                val nearT = abs(p.y - s.top) < grab; val nearB = abs(p.y - s.bottom) < grab
                                val inX = p.x > s.left - grab && p.x < s.right + grab
                                val inY = p.y > s.top - grab && p.y < s.bottom + grab
                                part = 0
                                if (inX && inY) {
                                    if (nearL) part = part or 1
                                    if (nearR) part = part or 2
                                    if (nearT) part = part or 4
                                    if (nearB) part = part or 8
                                    if (part == 0 && s.contains(p)) part = 16
                                }
                            },
                        ) { ch, d ->
                            ch.consume()
                            val dx = d.x / pic.width; val dy = d.y / pic.height
                            val f = frame
                            val minF = 0.03f
                            frame = if (part == 16) {
                                val mx = dx.coerceIn(-f.left, 1f - f.right); val my = dy.coerceIn(-f.top, 1f - f.bottom)
                                Rect(f.left + mx, f.top + my, f.right + mx, f.bottom + my)
                            } else Rect(
                                if (part and 1 != 0) (f.left + dx).coerceIn(0f, f.right - minF) else f.left,
                                if (part and 4 != 0) (f.top + dy).coerceIn(0f, f.bottom - minF) else f.top,
                                if (part and 2 != 0) (f.right + dx).coerceIn(f.left + minF, 1f) else f.right,
                                if (part and 8 != 0) (f.bottom + dy).coerceIn(f.top + minF, 1f) else f.bottom,
                            )
                        }
                    },
            ) {
                drawImage(
                    image,
                    dstOffset = IntOffset(pic.left.roundToInt(), pic.top.roundToInt()),
                    dstSize = IntSize(pic.width.roundToInt(), pic.height.roundToInt()),
                )
                val s = onScreen(frame)
                // outside the frame darkened
                val shade = Color(0xA0000000)
                drawRect(shade, Offset(pic.left, pic.top), Size(pic.width, s.top - pic.top))
                drawRect(shade, Offset(pic.left, s.bottom), Size(pic.width, pic.bottom - s.bottom))
                drawRect(shade, Offset(pic.left, s.top), Size(s.left - pic.left, s.height))
                drawRect(shade, Offset(s.right, s.top), Size(pic.right - s.right, s.height))
                // the frame: thirds, the edge, the corners
                for (i in 1..2) {
                    val x = s.left + s.width * i / 3; val y = s.top + s.height * i / 3
                    drawLine(Color(0x66FFFFFF), Offset(x, s.top), Offset(x, s.bottom), 1f)
                    drawLine(Color(0x66FFFFFF), Offset(s.left, y), Offset(s.right, y), 1f)
                }
                drawRect(Color.White, s.topLeft, s.size, style = Stroke(2f))
                val c = 18.dp.toPx(); val t = 4.dp.toPx()
                for ((x, y, sx, sy) in listOf(
                    listOf(s.left, s.top, 1f, 1f), listOf(s.right, s.top, -1f, 1f),
                    listOf(s.left, s.bottom, 1f, -1f), listOf(s.right, s.bottom, -1f, -1f),
                )) {
                    drawLine(Color.White, Offset(x, y), Offset(x + sx * c, y), t)
                    drawLine(Color.White, Offset(x, y), Offset(x, y + sy * c), t)
                }
            }
        }

        // top: cancel, the size it will be, keep
        Row(
            Modifier
                .align(Alignment.TopCenter)
                .fillMaxWidth()
                .background(Brush.verticalGradient(listOf(Color(0xC0000000), Color.Transparent)))
                .windowInsetsPadding(WindowInsets.systemBars.only(WindowInsetsSides.Top + WindowInsetsSides.Horizontal))
                .padding(4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            IconButton(onClick = onBack) { Icon(Icons.Filled.Close, "Cancel") }
            Column(Modifier.weight(1f)) {
                Text("Crop", style = MaterialTheme.typography.titleSmall)
                Text(
                    "Drag a corner or an edge; the inside moves it. Saved as a new picture",
                    style = MaterialTheme.typography.labelSmall, color = Color.LightGray, maxLines = 1,
                )
            }
            IconButton(onClick = { vm.saveCrop(item, frame); onBack() }, enabled = bmp != null) {
                Icon(Icons.Filled.Check, "Crop and save", tint = Color(0xFF6FB8FF))
            }
        }
        Row(
            Modifier
                .align(Alignment.BottomCenter)
                .windowInsetsPadding(WindowInsets.systemBars.only(WindowInsetsSides.Bottom))
                .padding(8.dp),
        ) {
            TextButton(onClick = { frame = Rect(0f, 0f, 1f, 1f) }) { Text("Whole picture") }
            TextButton(onClick = {
                // a square, as big as fits, in the middle of the frame
                val b = bmp ?: return@TextButton
                val f = frame
                val side = min(f.width * b.width, f.height * b.height)
                val w = side / b.width; val h = side / b.height
                val cx = (f.left + f.right) / 2; val cy = (f.top + f.bottom) / 2
                frame = Rect((cx - w / 2).coerceIn(0f, 1f - w), (cy - h / 2).coerceIn(0f, 1f - h), 0f, 0f).let {
                    Rect(it.left, it.top, it.left + w, it.top + h)
                }
            }) { Text("Square") }
        }
    }
}
