package com.ovaviewer.app.ui

import android.view.LayoutInflater
import androidx.annotation.OptIn
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.PlayCircle
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Slider
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.media3.common.Player
import androidx.media3.common.VideoSize
import androidx.media3.common.util.UnstableApi
import androidx.media3.ui.PlayerView
import coil3.compose.AsyncImage
import com.ovaviewer.app.R
import com.ovaviewer.app.data.CubeLut
import com.ovaviewer.app.data.GuideSel
import com.ovaviewer.app.data.MediaItem
import kotlinx.coroutines.delay
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlin.coroutines.resume

/**
 * A video in the pager. Only the page on screen holds the (shared) player; the others show
 * a still frame. Taps toggle the bars; swipes still go to the pager (the player view below
 * takes no touches).
 */
@OptIn(UnstableApi::class)
@Composable
fun VideoPage(
    item: MediaItem,
    player: Player,
    isCurrent: Boolean,
    effects: Effects,
    lut: CubeLut?,
    guides: List<GuideSel>?,
    guideOpacity: Float,
    guidesThick: Boolean,
    onTap: () -> Unit,
) {
    val palette = rememberPalette(item.uri, effects)
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val boxW = constraints.maxWidth.toFloat()
        val boxH = constraints.maxHeight.toFloat()
        if (isCurrent) {
            AndroidView(
                factory = { ctx ->
                    (LayoutInflater.from(ctx).inflate(R.layout.player_view, null) as PlayerView).apply {
                        this.player = player
                        isClickable = false
                        isFocusable = false
                    }
                },
                update = { it.player = player },
                onRelease = { it.player = null },
                modifier = Modifier.fillMaxSize().mediaEffects(effects, lut, palette),
            )
        } else {
            AsyncImage(
                model = item.uri,
                contentDescription = item.name,
                contentScale = ContentScale.Fit,
                modifier = Modifier.fillMaxSize().mediaEffects(effects, lut, palette),
            )
            Icon(
                Icons.Filled.PlayCircle, null,
                tint = Color.White.copy(alpha = 0.8f),
                modifier = Modifier.align(Alignment.Center).size(72.dp),
            )
        }

        if (guides != null && isCurrent) {
            var videoSize by remember { mutableStateOf(player.videoSize) }
            DisposableEffect(player) {
                val l = object : Player.Listener {
                    override fun onVideoSizeChanged(size: VideoSize) { videoSize = size }
                }
                player.addListener(l)
                onDispose { player.removeListener(l) }
            }
            GuidesOverlay(guides, guideOpacity, guidesThick) { fitRect(videoSize, boxW, boxH) }
        }

        // On top: catches taps for the bars, lets drags through to the pager.
        Box(Modifier.fillMaxSize().pointerInput(Unit) { detectTapGestures(onTap = { onTap() }) })
    }
}

/** Where a video of [size] sits when fitted into a w × h box. */
private fun fitRect(size: VideoSize, w: Float, h: Float): Rect {
    if (size.width <= 0 || size.height <= 0) return Rect.Zero
    val ar = size.width * size.pixelWidthHeightRatio / size.height
    val (vw, vh) = if (w / h > ar) h * ar to h else w to w / ar
    return Rect((w - vw) / 2, (h - vh) / 2, (w + vw) / 2, (h + vh) / 2)
}

/** Play / pause, the time and a seek bar, shown above the bottom bar on a video. */
@Composable
fun VideoControls(player: Player, modifier: Modifier = Modifier) {
    var position by remember { mutableLongStateOf(0L) }
    var duration by remember { mutableLongStateOf(0L) }
    var playing by remember { mutableStateOf(player.isPlaying) }
    var dragging by remember { mutableStateOf(false) }
    var dragValue by remember { mutableFloatStateOf(0f) }

    LaunchedEffect(player) {
        while (true) {
            position = player.currentPosition
            duration = player.duration.coerceAtLeast(0L)
            playing = player.isPlaying
            delay(200)
        }
    }

    Row(modifier.fillMaxWidth().padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = { if (player.isPlaying) player.pause() else player.play() }) {
            if (playing) Icon(Icons.Filled.Pause, "Pause") else Icon(Icons.Filled.PlayArrow, "Play")
        }
        Text(formatTime(if (dragging) (dragValue * duration).toLong() else position), style = MaterialTheme.typography.labelMedium)
        Slider(
            value = if (dragging) dragValue else if (duration > 0) position.toFloat() / duration else 0f,
            onValueChange = { dragging = true; dragValue = it },
            onValueChangeFinished = {
                player.seekTo((dragValue * duration).toLong())
                dragging = false
            },
            modifier = Modifier.weight(1f).padding(horizontal = 8.dp),
        )
        Text(formatTime(duration), style = MaterialTheme.typography.labelMedium)
    }
}

private fun formatTime(ms: Long): String {
    val s = ms / 1000
    return if (s >= 3600) "%d:%02d:%02d".format(s / 3600, s / 60 % 60, s % 60) else "%d:%02d".format(s / 60, s % 60)
}

/** Suspends until the player reaches the end of the current video. */
suspend fun awaitVideoEnd(player: Player) {
    if (player.playbackState == Player.STATE_ENDED) return
    suspendCancellableCoroutine { cont ->
        val l = object : Player.Listener {
            override fun onPlaybackStateChanged(state: Int) {
                if (state == Player.STATE_ENDED) {
                    player.removeListener(this)
                    if (cont.isActive) cont.resume(Unit)
                }
            }
        }
        player.addListener(l)
        cont.invokeOnCancellation { player.removeListener(l) }
    }
}
