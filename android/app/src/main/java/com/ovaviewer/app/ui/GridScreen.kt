package com.ovaviewer.app.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.filled.MusicNote
import androidx.compose.material.icons.filled.BusinessCenter
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.sp
import androidx.compose.material.icons.filled.PictureAsPdf
import androidx.compose.material.icons.filled.PlayCircle
import com.ovaviewer.app.data.Kind
import com.ovaviewer.app.data.PdfPage
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.asPaddingValues
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.systemBars
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.itemsIndexed
import androidx.compose.foundation.lazy.grid.rememberLazyGridState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Image
import androidx.compose.material.icons.filled.Shuffle
import androidx.compose.material.icons.filled.ZoomIn
import androidx.compose.material.icons.filled.ZoomOut
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.unit.dp
import coil3.compose.AsyncImage

@Composable
fun GridScreen(vm: ViewerViewModel, onBack: () -> Unit, onOpen: (Int) -> Unit) {
    BackHandler(onBack = onBack)
    val gridState = rememberLazyGridState(initialFirstVisibleItemIndex = vm.index.coerceAtLeast(0))

    Column(Modifier.fillMaxSize().background(Color.Black)) {
        Row(
            Modifier
                .fillMaxWidth()
                .windowInsetsPadding(WindowInsets.systemBars.only(WindowInsetsSides.Top + WindowInsetsSides.Horizontal))
                .padding(4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") }
            Text("${vm.items.size} files", Modifier.weight(1f), style = MaterialTheme.typography.titleMedium)
            IconButton(onClick = vm::reshuffle) { Icon(Icons.Filled.Shuffle, "Shuffle") }
            IconButton(onClick = { onOpen(vm.index.coerceIn(0, (vm.items.size - 1).coerceAtLeast(0))) }) {
                Icon(Icons.Filled.Image, "Picture view")
            }
            IconButton(onClick = { vm.changeColumns(+1) }) { Icon(Icons.Filled.ZoomOut, "Smaller thumbnails") }
            IconButton(onClick = { vm.changeColumns(-1) }) { Icon(Icons.Filled.ZoomIn, "Bigger thumbnails") }
        }

        LazyVerticalGrid(
            columns = GridCells.Fixed(vm.gridColumns),
            state = gridState,
            modifier = Modifier.fillMaxSize().pinchToChangeColumns(vm::changeColumns),
            contentPadding = WindowInsets.navigationBars.asPaddingValues(),
            horizontalArrangement = Arrangement.spacedBy(2.dp),
            verticalArrangement = Arrangement.spacedBy(2.dp),
        ) {
            itemsIndexed(vm.items, key = { _, item -> item.uri.toString() }) { i, item ->
                Box(
                    Modifier
                        .aspectRatio(1f)
                        .background(Color(0xFF1A1A1A))
                        .clickable { onOpen(i) },
                ) {
                    if (item.kind == Kind.PROJECT) {
                        ProjectThumb(item, Modifier.fillMaxSize())
                    } else if (item.kind == Kind.AUDIO) {
                        // ♪ a song: its note and name (no picture to show)
                        Column(Modifier.fillMaxSize().padding(6.dp), horizontalAlignment = Alignment.CenterHorizontally,
                            verticalArrangement = Arrangement.Center) {
                            Icon(Icons.Filled.MusicNote, null, tint = Color(0xFF6FB8FF), modifier = Modifier.size(36.dp))
                            Text(item.name.substringBeforeLast('.'), color = Color.LightGray, fontSize = 11.sp,
                                maxLines = 2, overflow = TextOverflow.Ellipsis, textAlign = TextAlign.Center)
                        }
                    } else AsyncImage(
                        model = if (item.kind == Kind.PDF) PdfPage(item.uri, 0) else item.uri,
                        contentDescription = item.name,
                        contentScale = ContentScale.Crop,
                        modifier = Modifier.fillMaxSize(),
                    )
                    // Videos and PDFs get a small badge in the corner.
                    val badge = when (item.kind) {
                        Kind.VIDEO -> Icons.Filled.PlayCircle
                        Kind.PDF -> Icons.Filled.PictureAsPdf
                        Kind.AUDIO -> null
                        Kind.PROJECT -> Icons.Filled.BusinessCenter
                        Kind.IMAGE -> null
                    }
                    if (badge != null) {
                        Icon(
                            badge, null,
                            tint = Color.White,
                            modifier = Modifier
                                .align(Alignment.BottomStart)
                                .padding(4.dp)
                                .size(20.dp)
                                .background(Color(0x80000000), CircleShape),
                        )
                    }
                }
            }
        }
    }
}

/**
 * Two-finger pinch steps the column count (spread = bigger thumbnails), like zooming the
 * desktop grid. One finger still scrolls: only two-finger events are taken from the grid.
 */
private fun Modifier.pinchToChangeColumns(onStep: (Int) -> Unit): Modifier = this.then(
    Modifier.pointerInput(Unit) {
        awaitEachGesture {
            awaitFirstDown(requireUnconsumed = false, pass = PointerEventPass.Initial)
            var scale = 1f
            do {
                val event = awaitPointerEvent(PointerEventPass.Initial)
                if (event.changes.count { it.pressed } >= 2) {
                    scale *= event.calculateZoom()
                    when {
                        scale > 1.3f -> { onStep(-1); scale = 1f }
                        scale < 0.77f -> { onStep(+1); scale = 1f }
                    }
                    event.changes.forEach { it.consume() }
                }
            } while (event.changes.any { it.pressed })
        }
    }
)
