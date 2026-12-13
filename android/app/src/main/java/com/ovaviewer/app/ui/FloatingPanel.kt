package com.ovaviewer.app.ui

import android.content.res.Configuration
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.systemBars
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.unit.dp
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.layout.offset
import androidx.compose.material.icons.filled.ExpandLess
import androidx.compose.material.icons.filled.ExpandMore
import androidx.compose.material.icons.filled.OpenInNew
import androidx.compose.material.icons.filled.VerticalAlignBottom
import androidx.compose.material.icons.filled.SwapHoriz
import androidx.compose.material3.Text
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.sp
import kotlin.math.roundToInt

/** How much of the width a panel takes in landscape (it sits on the right). */
const val PANEL_SIDE_SHARE = 0.42f

/**
 * A see-through panel with no dimming: over the bottom of the screen in portrait (no higher than
 * ~40 % of it), on the right side in landscape. The picture beside it stays visible and live
 * (zoom, pan, paint), so a change made in the panel shows as it is made. Its content scrolls;
 * ✕ or Back closes it.
 */
@Composable
fun FloatingPanel(
    onDismiss: () -> Unit,
    /** a name for it: where it floats is remembered by this (one place per panel) */
    title: String = "",
    /** floating: a small window anywhere on the screen, dragged by its title row */
    floating: Boolean = false,
    /** pop it out (true) or dock it again (false); null: it can't float */
    onFloat: ((Boolean) -> Unit)? = null,
    content: @Composable ColumnScope.() -> Unit,
) {
    if (floating) {
        FloatingWindow(title, onDismiss, onDock = { onFloat?.invoke(false) }, content)
        return
    }
    BackHandler(onBack = onDismiss)
    val config = LocalConfiguration.current
    val landscape = config.orientation == Configuration.ORIENTATION_LANDSCAPE
    val maxHeight = (config.screenHeightDp * 0.42f).dp
    Box(Modifier.fillMaxSize()) {
        Column(
            if (landscape) {
                // landscape: a full-height panel on the right, the picture to its left
                Modifier
                    .align(Alignment.CenterEnd)
                    .fillMaxHeight()
                    .width((config.screenWidthDp * PANEL_SIDE_SHARE).dp)
                    .clip(RoundedCornerShape(topStart = 20.dp, bottomStart = 20.dp))
                    .background(Color(0xC8121212))
                    .pointerInput(Unit) { detectTapGestures { } }
                    .windowInsetsPadding(WindowInsets.systemBars.only(WindowInsetsSides.Vertical + WindowInsetsSides.End))
            } else {
                Modifier
                    .align(Alignment.BottomCenter)
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp))
                    .background(Color(0xC8121212))
                    // taps on the panel's empty parts stay in the panel (not on the picture below)
                    .pointerInput(Unit) { detectTapGestures { } }
                    .navigationBarsPadding()
                    .heightIn(max = maxHeight)
            }
        ) {
            Row(Modifier.fillMaxWidth().height(34.dp), verticalAlignment = Alignment.CenterVertically) {
                // ⧉ pop out: the panel as a small floating window, the picture whole again
                if (onFloat != null) {
                    IconButton(onClick = { onFloat(true) }, modifier = Modifier.padding(start = 4.dp).size(36.dp)) {
                        Icon(Icons.Filled.OpenInNew, "Float this panel", tint = Color(0xCCFFFFFF), modifier = Modifier.size(20.dp))
                    }
                } else Spacer(Modifier.width(40.dp))
                Spacer(Modifier.weight(1f))
                Box(Modifier.width(36.dp).height(4.dp).clip(RoundedCornerShape(2.dp)).background(Color(0x66FFFFFF)))
                Spacer(Modifier.weight(1f))
                Spacer(Modifier.width(40.dp))
            }
            Box {
                Column(
                    Modifier
                        .fillMaxWidth()
                        .verticalScroll(rememberScrollState())
                        .padding(start = 20.dp, end = 20.dp, bottom = 14.dp),
                    content = content,
                )
                IconButton(onClick = onDismiss, modifier = Modifier.align(Alignment.TopEnd).padding(end = 4.dp).size(40.dp)) {
                    Icon(Icons.Filled.Close, "Close", tint = Color(0xCCFFFFFF))
                }
            }
        }
    }
}

/** Where each floating panel was left (top-left, px), and whether it is folded - for the session. */
private val floatPlaces = mutableStateMapOf<String, Offset>()
private val floatFolded = mutableStateMapOf<String, Boolean>()
private val floatWidth = mutableStateMapOf<String, Int>()
private val STAGGER = listOf("Effects", "Guides", "View", "More", "Brush", "Layers")

/**
 * A panel as a small floating window (the desktop's panels): dragged anywhere by its title row,
 * folded to that row (▾ / ▸), docked back (⤓) or closed (✕). Several can be open at once; the
 * picture under them stays whole and live, and touches outside them go to it.
 */
@Composable
private fun FloatingWindow(title: String, onDismiss: () -> Unit, onDock: () -> Unit, content: @Composable ColumnScope.() -> Unit) {
    val config = LocalConfiguration.current
    val density = LocalDensity.current
    // ↔ narrow / wide / wider (remembered per panel): a wide Layers panel over the reference
    val widths = listOf(330, 440, 560)
    val wide = floatWidth[title] ?: 0
    val widthDp = minOf(widths[wide.coerceIn(0, widths.lastIndex)], config.screenWidthDp - 24)
    val screenW = with(density) { config.screenWidthDp.dp.toPx() }
    val screenH = with(density) { config.screenHeightDp.dp.toPx() }
    val winW = with(density) { widthDp.dp.toPx() }
    // each panel first opens at a place of its own (staggered), so several don't sit on top of
    // each other; after a drag, where it was left
    val start = remember(title) {
        val slot = STAGGER.indexOf(title).coerceAtLeast(0)
        floatPlaces[title] ?: Offset(
            ((screenW - winW) / 2f + (slot % 2 * 2 - 1) * with(density) { 14.dp.toPx() }).coerceAtLeast(0f),
            screenH * 0.08f + slot * with(density) { 52.dp.toPx() },
        )
    }
    var at by remember(title) { mutableStateOf(start) }
    val folded = floatFolded[title] == true
    Box(Modifier.fillMaxSize()) {
        Column(
            Modifier
                .offset { IntOffset(at.x.roundToInt(), at.y.roundToInt()) }
                .width(widthDp.dp)
                .shadow(10.dp, RoundedCornerShape(14.dp))
                .clip(RoundedCornerShape(14.dp))
                .background(Color(0xF5161718))
                .border(1.dp, Color(0x33FFFFFF), RoundedCornerShape(14.dp))
                .pointerInput(Unit) { detectTapGestures { } },
        ) {
            // the title row: drag it to move the window
            Row(
                Modifier
                    .fillMaxWidth()
                    .height(38.dp)
                    .background(Color(0x22FFFFFF))
                    .pointerInput(title) {
                        detectDragGestures(onDragEnd = { floatPlaces[title] = at }) { change, drag ->
                            change.consume()
                            at = Offset(
                                (at.x + drag.x).coerceIn(-winW * 0.7f, screenW - winW * 0.3f),
                                (at.y + drag.y).coerceIn(0f, screenH - 120f),
                            )
                        }
                    },
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(onClick = { floatFolded[title] = !folded }, modifier = Modifier.size(36.dp)) {
                    Icon(if (folded) Icons.Filled.ExpandMore else Icons.Filled.ExpandLess, if (folded) "Unfold" else "Fold",
                        tint = Color(0xCCFFFFFF), modifier = Modifier.size(20.dp))
                }
                Text(title, Modifier.weight(1f), color = Color(0xFFDDDDDD), fontSize = 13.sp, maxLines = 1)
                IconButton(onClick = { floatWidth[title] = (wide + 1) % widths.size }, modifier = Modifier.size(36.dp)) {
                    Icon(Icons.Filled.SwapHoriz, "Wider / narrower", tint = Color(0xCCFFFFFF), modifier = Modifier.size(20.dp))
                }
                IconButton(onClick = onDock, modifier = Modifier.size(36.dp)) {
                    Icon(Icons.Filled.VerticalAlignBottom, "Dock this panel", tint = Color(0xCCFFFFFF), modifier = Modifier.size(20.dp))
                }
                IconButton(onClick = onDismiss, modifier = Modifier.size(36.dp)) {
                    Icon(Icons.Filled.Close, "Close", tint = Color(0xCCFFFFFF), modifier = Modifier.size(20.dp))
                }
            }
            if (!folded) {
                Column(
                    Modifier
                        .fillMaxWidth()
                        .heightIn(max = (config.screenHeightDp * 0.5f).dp)
                        .verticalScroll(rememberScrollState())
                        .padding(start = 14.dp, end = 14.dp, bottom = 12.dp),
                    content = content,
                )
            }
        }
    }
}
