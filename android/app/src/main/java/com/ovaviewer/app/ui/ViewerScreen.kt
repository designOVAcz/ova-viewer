package com.ovaviewer.app.ui

import androidx.compose.material.icons.filled.Crop
import android.app.Activity
import android.content.res.Configuration
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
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
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBarsIgnoringVisibility
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.filled.MoreHoriz
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.MenuBook
import androidx.compose.material.icons.filled.Brush
import androidx.compose.material.icons.filled.Casino
import androidx.compose.material.icons.filled.Flip
import androidx.compose.material.icons.filled.FolderOpen
import androidx.compose.material.icons.filled.GridOff
import androidx.compose.material.icons.filled.GridOn
import androidx.compose.material.icons.filled.GridView
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Rotate90DegreesCw
import androidx.compose.material.icons.filled.ScreenRotation
import androidx.compose.material.icons.filled.Tune
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Slider
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.layout
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.dp
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.media3.common.Player
import androidx.media3.exoplayer.ExoPlayer
import com.ovaviewer.app.data.CubeLut
import com.ovaviewer.app.data.GuideSel
import com.ovaviewer.app.data.Kind
import com.ovaviewer.app.data.MediaItem
import com.ovaviewer.app.data.Order
import com.ovaviewer.app.data.PdfPage
import com.ovaviewer.app.paint.PaintDoc
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import me.saket.telephoto.zoomable.ZoomSpec
import me.saket.telephoto.zoomable.coil3.ZoomableAsyncImage
import me.saket.telephoto.zoomable.rememberZoomableImageState
import me.saket.telephoto.zoomable.rememberZoomableState
import kotlin.random.Random
import androidx.media3.common.MediaItem as PlayerItem

private val INTERVALS = listOf(0.5f, 1f, 2f, 3f, 5f, 10f, 30f, 60f)

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ViewerScreen(vm: ViewerViewModel, onBack: () -> Unit, onGrid: () -> Unit) {
    BackHandler(onBack = onBack)
    val items = vm.items
    if (items.isEmpty()) {
        Box(Modifier.fillMaxSize().background(Color.Black), contentAlignment = Alignment.Center) {
            Text("Nothing to show", color = Color.Gray)
        }
        return
    }

    var showUi by remember { mutableStateOf(true) }
    var panel by remember { mutableStateOf<Panel?>(null) }
    val config = LocalConfiguration.current
    val landscape = config.orientation == Configuration.ORIENTATION_LANDSCAPE
    // an open panel takes the bottom (portrait) or the right side (landscape): the picture fits beside it
    val panelInset by animateDpAsState(
        when {
            panel == null -> 0.dp
            landscape -> (config.screenWidthDp * PANEL_SIDE_SHARE).dp
            else -> (config.screenHeightDp * 0.42f).dp
        },
        label = "panelInset",
    )
    val scope = rememberCoroutineScope()
    val context = LocalContext.current

    // A new pager whenever the list is reordered, starting at the remembered position.
    val pagerState = key(items) {
        rememberPagerState(initialPage = vm.index.coerceIn(0, items.lastIndex)) { items.size }
    }
    LaunchedEffect(pagerState) {
        snapshotFlow { pagerState.currentPage }.collect { vm.index = it }
    }
    val current: MediaItem? = items.getOrNull(pagerState.settledPage)

    // One player for the whole viewer: it plays whichever video page has settled on screen.
    val player = remember { ExoPlayer.Builder(context).build() }
    DisposableEffect(Unit) { onDispose { player.release() } }
    LaunchedEffect(current?.uri) {
        if (current?.kind == Kind.VIDEO) {
            player.setMediaItem(PlayerItem.fromUri(current.uri))
            player.prepare()
            player.playWhenReady = true
        } else {
            player.stop()
            player.clearMediaItems()
        }
    }
    // In a slideshow a video plays to its end, then the show moves on; otherwise it loops.
    LaunchedEffect(vm.slideshow) {
        player.repeatMode = if (vm.slideshow) Player.REPEAT_MODE_OFF else Player.REPEAT_MODE_ONE
    }
    LifecycleEventEffect(Lifecycle.Event.ON_PAUSE) { player.pause() }

    // Slideshow: wait (or let the video finish), then move on; wraps to the start.
    LaunchedEffect(vm.slideshow, pagerState, pagerState.settledPage, vm.intervalSec) {
        if (!vm.slideshow || items.size < 2) return@LaunchedEffect
        if (items.getOrNull(pagerState.settledPage)?.kind == Kind.VIDEO) awaitVideoEnd(player)
        else delay((vm.intervalSec * 1000).toLong())
        val next = pagerState.settledPage + 1
        if (next < items.size) pagerState.animateScrollToPage(next) else pagerState.scrollToPage(0)
    }

    ImmersiveMode(hideBars = !showUi, keepScreenOn = vm.slideshow || current?.kind == Kind.VIDEO)

    val guides = if (vm.guidesOn) vm.guides else null

    Box(Modifier.fillMaxSize().background(Color.Black)) {
        HorizontalPager(
            state = pagerState,
            // an open panel: the picture fits above it, aligned to the top, all of it in view
            modifier = Modifier.fillMaxSize().padding(
                end = if (landscape) panelInset else 0.dp,
                bottom = if (landscape) 0.dp else panelInset,
            ),
            beyondViewportPageCount = 1,
            key = { items[it].uri.toString() },
        ) { page ->
            val item = items[page]
            Box(Modifier.fillMaxSize()) {
            Box(
                Modifier
                    .fillMaxSize()
                    .quarterTurns(vm.quarterTurns)
                    .graphicsLayer { scaleX = if (vm.flipped) -1f else 1f }
            ) {
                when (item.kind) {
                    Kind.IMAGE -> ZoomPage(
                        item.uri, item.name, vm.effects, vm.lut, guides, vm.guideOpacity, vm.guidesThick,
                        paint = vm.paintDocs[item.uri]?.takeIf { !vm.paintHidden },
                    ) { showUi = !showUi }
                    Kind.VIDEO -> VideoPage(
                        item, player, isCurrent = page == pagerState.settledPage,
                        effects = vm.effects, lut = vm.lut,
                        guides = guides, guideOpacity = vm.guideOpacity, guidesThick = vm.guidesThick,
                        onTap = { showUi = !showUi },
                    )
                    Kind.PDF -> ZoomPage(PdfPage(item.uri, 0), item.name, vm.effects, vm.lut, guides, vm.guideOpacity, vm.guidesThick) { showUi = !showUi }
                }
            }
            if (item.kind == Kind.PDF) {
                FilledTonalButton(
                    onClick = { vm.openPdf(item) },
                    modifier = Modifier.align(Alignment.Center),
                ) {
                    Icon(Icons.AutoMirrored.Filled.MenuBook, null)
                    Spacer(Modifier.size(8.dp))
                    Text("Read PDF")
                }
            }
            }
        }

        // Top bar: back, name and position, grid
        AnimatedVisibility(
            showUi, enter = fadeIn(), exit = fadeOut(),
            modifier = Modifier.align(Alignment.TopCenter),
        ) {
            Row(
                Modifier
                    .fillMaxWidth()
                    .background(Brush.verticalGradient(listOf(Color(if (vm.showInfo) 0xB0000000 else 0x50000000), Color.Transparent)))
                    .windowInsetsPadding(
                        WindowInsets.systemBarsIgnoringVisibility.only(WindowInsetsSides.Top + WindowInsetsSides.Horizontal)
                    )
                    .padding(4.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") }
                // the name and the place in the folder - a tap hides them (View panel: back)
                if (!vm.showInfo) Spacer(Modifier.weight(1f))
                else Column(Modifier.weight(1f).clickable { vm.toggleInfo(false) }) {
                    Text(
                        items.getOrNull(pagerState.currentPage)?.name ?: "",
                        style = MaterialTheme.typography.titleSmall,
                        maxLines = 1, overflow = TextOverflow.Ellipsis,
                    )
                    Text(
                        "${pagerState.currentPage + 1} / ${items.size}",
                        style = MaterialTheme.typography.labelSmall, color = Color.LightGray,
                    )
                }
                if (!vm.singleMode) {
                    IconButton(onClick = onGrid) { Icon(Icons.Filled.GridView, "Grid") }
                }
            }
        }

        // The launchers: each opens its own panel (hidden while a panel is open: it takes their place)
        // (the order the user asked for: Effects, Guides, Paint, Slideshow, View, More)
        val launchers: @Composable () -> Unit = {
            BarButton(Icons.Filled.Tune, "Effects", active = vm.effects.active || vm.lut != null) { panel = Panel.EFFECTS }
            BarButton(Icons.Filled.GridOn, "Guides", active = vm.guidesOn) { panel = Panel.GUIDES }
            if (current?.kind == Kind.IMAGE) {
                BarButton(Icons.Filled.Brush, "Paint", active = vm.paintDocs.containsKey(current.uri)) { vm.startPaint(current) }
            }
            if (!vm.singleMode) {
                BarButton(
                    if (vm.slideshow) Icons.Filled.Pause else Icons.Filled.PlayArrow,
                    if (vm.slideshow) "Stop" else "Slideshow",
                    active = vm.slideshow,
                ) { vm.slideshow = !vm.slideshow }
            }
            BarButton(
                Icons.Filled.Rotate90DegreesCw, "View",
                active = vm.quarterTurns != 0 || vm.flipped,
            ) { panel = Panel.VIEW }
            if (!vm.singleMode) {
                BarButton(Icons.Filled.MoreHoriz, "More") { panel = Panel.MORE }
            }
        }

        if (landscape) {
            // Landscape: the launchers as a rail on the left (the width goes to the picture)
            AnimatedVisibility(
                showUi && panel == null, enter = fadeIn(), exit = fadeOut(),
                modifier = Modifier.align(Alignment.CenterStart),
            ) {
                Column(
                    Modifier
                        .fillMaxHeight()
                        .background(Brush.horizontalGradient(listOf(Color(0xB0000000), Color.Transparent)))
                        .windowInsetsPadding(
                            WindowInsets.systemBarsIgnoringVisibility.only(WindowInsetsSides.Start + WindowInsetsSides.Bottom)
                        )
                        .padding(start = 6.dp, end = 10.dp, top = 76.dp, bottom = 6.dp)
                        .verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(2.dp, Alignment.CenterVertically),
                    horizontalAlignment = Alignment.CenterHorizontally,
                ) { launchers() }
            }
            // a video's controls along the bottom, past the rail
            if (current?.kind == Kind.VIDEO) {
                AnimatedVisibility(
                    showUi && panel == null, enter = fadeIn(), exit = fadeOut(),
                    modifier = Modifier.align(Alignment.BottomCenter),
                ) {
                    Box(
                        Modifier
                            .fillMaxWidth()
                            .background(Brush.verticalGradient(listOf(Color.Transparent, Color(0xB0000000))))
                            .windowInsetsPadding(
                                WindowInsets.systemBarsIgnoringVisibility.only(WindowInsetsSides.Bottom + WindowInsetsSides.Horizontal)
                            )
                            .padding(start = 76.dp, end = 12.dp, bottom = 4.dp)
                    ) { VideoControls(player) }
                }
            }
        } else {
            // Portrait: video controls on a video, then the launchers along the bottom
            AnimatedVisibility(
                showUi && panel == null, enter = fadeIn(), exit = fadeOut(),
                modifier = Modifier.align(Alignment.BottomCenter),
            ) {
                Column(
                    Modifier
                        .fillMaxWidth()
                        .background(Brush.verticalGradient(listOf(Color.Transparent, Color(0xB0000000))))
                        .windowInsetsPadding(
                            WindowInsets.systemBarsIgnoringVisibility.only(WindowInsetsSides.Bottom + WindowInsetsSides.Horizontal)
                        )
                        .padding(horizontal = 8.dp, vertical = 6.dp),
                ) {
                    if (current?.kind == Kind.VIDEO) VideoControls(player)
                    Row(
                        Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceEvenly,
                        verticalAlignment = Alignment.Top,
                    ) { launchers() }
                }
            }
        }
    }


    if (vm.paintLoading) {
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
    }

    panel?.let { p ->
        PanelSheet(vm, p, current, onDismiss = { panel = null }, onRandom = {
            scope.launch { pagerState.scrollToPage(Random.nextInt(items.size)) }
        })
    }
}

/** A picture (or a PDF's first page) with pinch / double-tap zoom, effects and guides. */
@Composable
private fun ZoomPage(
    model: Any,
    name: String,
    effects: Effects,
    lut: CubeLut?,
    guides: List<GuideSel>?,
    guideOpacity: Float,
    guidesThick: Boolean,
    paint: PaintDoc? = null,
    onTap: () -> Unit,
) {
    val zoomableState = rememberZoomableState(zoomSpec = ZoomSpec(maxZoomFactor = 12f))
    val imageState = rememberZoomableImageState(zoomableState)
    val palette = rememberPalette(model, effects)
    Box(Modifier.fillMaxSize()) {
        // The effects on the picture and its paint together, as the desktop shows them.
        Box(Modifier.fillMaxSize().mediaEffects(effects, lut, palette)) {
            ZoomableAsyncImage(
                model = model,
                contentDescription = name,
                state = imageState,
                modifier = Modifier.fillMaxSize(),
                onClick = { onTap() },
            )
            if (paint != null) {
                Canvas(Modifier.fillMaxSize()) {
                    paint.version   // redraw when the paint changes
                    drawPaintLayers(paint, zoomableState.transformedContentBounds)
                }
            }
        }
        if (guides != null) {
            GuidesOverlay(guides, guideOpacity, guidesThick) { zoomableState.transformedContentBounds }
        }
    }
}

/**
 * Rotates the content by 90° steps. For a quarter or three-quarter turn the content is laid
 * out in the swapped size first, so a rotated picture still fits the screen.
 */
private fun Modifier.quarterTurns(turns: Int): Modifier =
    if (turns % 4 == 0) this else this.layout { measurable, constraints ->
        val w = constraints.maxWidth
        val h = constraints.maxHeight
        val swap = turns % 2 != 0
        val placeable = measurable.measure(if (swap) Constraints.fixed(h, w) else Constraints.fixed(w, h))
        layout(w, h) {
            placeable.placeWithLayer((w - placeable.width) / 2, (h - placeable.height) / 2) {
                rotationZ = turns * 90f
            }
        }
    }

/** Hides the status and navigation bars while the controls are hidden. */
@Composable
private fun ImmersiveMode(hideBars: Boolean, keepScreenOn: Boolean) {
    val view = LocalView.current
    val window = (LocalContext.current as? Activity)?.window ?: return
    LaunchedEffect(hideBars) {
        val c = WindowCompat.getInsetsController(window, view)
        c.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        if (hideBars) c.hide(WindowInsetsCompat.Type.systemBars()) else c.show(WindowInsetsCompat.Type.systemBars())
    }
    DisposableEffect(keepScreenOn) {
        view.keepScreenOn = keepScreenOn
        onDispose { view.keepScreenOn = false }
    }
    DisposableEffect(Unit) {
        onDispose { WindowCompat.getInsetsController(window, view).show(WindowInsetsCompat.Type.systemBars()) }
    }
}

/** The panels the bottom bar opens. */
enum class Panel { VIEW, GUIDES, EFFECTS, MORE }

private val ACTIVE = Color(0xFF6FB8FF)

/** A launcher in the bottom bar: icon with its name below, lit when its feature is on. */
@Composable
internal fun BarButton(icon: ImageVector, label: String, active: Boolean = false, onClick: () -> Unit) {
    // A clear accent (not the pale theme colour) plus a dot, so "on" reads at a glance.
    val tint = if (active) ACTIVE else Color.White
    Column(
        Modifier
            .clip(RoundedCornerShape(12.dp))
            .clickable(onClick = onClick)
            .padding(horizontal = 4.dp, vertical = 4.dp)
            .widthIn(min = 46.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Icon(icon, label, tint = tint, modifier = Modifier.size(24.dp))
        Spacer(Modifier.height(2.dp))
        Text(label, style = MaterialTheme.typography.labelSmall, color = tint, maxLines = 1)
        Spacer(Modifier.height(2.dp))
        Box(Modifier.size(4.dp).clip(RoundedCornerShape(2.dp)).background(if (active) ACTIVE else Color.Transparent))
    }
}

@Composable
private fun PanelSheet(vm: ViewerViewModel, panel: Panel, current: MediaItem?, onDismiss: () -> Unit, onRandom: () -> Unit) {
    val lutFolderPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        if (uri != null) vm.chooseLutFolder(uri)
    }
    // The picture stays visible and live above the panel: changes show as they are made.
    FloatingPanel(onDismiss) {
        when (panel) {
            Panel.VIEW -> ViewPanel(vm, onCrop = current?.takeIf { it.kind == Kind.IMAGE }?.let { c -> { onDismiss(); vm.startCrop(c) } })
            Panel.GUIDES -> GuidesPanel(vm)
            Panel.EFFECTS -> EffectsPanel(vm) { lutFolderPicker.launch(vm.lutFolder) }
            Panel.MORE -> MorePanel(vm, onRandom)
        }
    }
}

@Composable
private fun ViewPanel(vm: ViewerViewModel, onCrop: (() -> Unit)? = null) {
    Section("View")
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        FilterChip(
            selected = vm.quarterTurns != 0,
            onClick = vm::rotate,
            label = { Text(if (vm.quarterTurns == 0) "Rotate 90°" else "Rotated ${vm.quarterTurns * 90}°") },
            leadingIcon = { Icon(Icons.Filled.Rotate90DegreesCw, null, Modifier.size(18.dp)) },
        )
        FilterChip(
            selected = vm.flipped,
            onClick = { vm.flipped = !vm.flipped },
            label = { Text("Flip") },
            leadingIcon = { Icon(Icons.Filled.Flip, null, Modifier.size(18.dp)) },
        )
    }
    TextButton(
        onClick = { vm.quarterTurns = 0; vm.flipped = false },
        enabled = vm.quarterTurns != 0 || vm.flipped,
    ) { Text("Reset view") }
    LabeledRow("Show name and info at the top") {
        Switch(checked = vm.showInfo, onCheckedChange = { vm.toggleInfo(it) })
    }
    // ✂ Crop: a frame over the picture; what is inside is saved as a new picture
    if (onCrop != null) {
        Section("Crop")
        FilterChip(
            selected = false,
            onClick = onCrop,
            label = { Text("Crop…") },
            leadingIcon = { Icon(Icons.Filled.Crop, null, Modifier.size(18.dp)) },
        )
        Text(
            "Drag a frame over the picture; what is inside is saved as a new picture in Pictures/Ova Viewer (the original is kept).",
            color = Color.Gray, style = MaterialTheme.typography.bodySmall,
        )
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun GuidesPanel(vm: ViewerViewModel) {
    Section("Guides")
    LabeledRow("Show guides") {
        Switch(checked = vm.guidesOn, onCheckedChange = { vm.toggleGuidesOn() })
    }
    Text(
        "Tap a grid to lay it on (several at once). The turn icon on a chosen grid turns it.",
        color = Color.Gray, style = MaterialTheme.typography.bodySmall,
    )
    Spacer(Modifier.height(6.dp))
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        CompGrids.all.forEach { def ->
            val sel = vm.guides.firstOrNull { it.key == def.key }
            FilterChip(
                selected = sel != null && vm.guidesOn,
                onClick = { vm.toggleGuide(def.key) },
                label = { Text(def.label) },
                leadingIcon = { Box(Modifier.size(10.dp).background(def.color)) },
                trailingIcon = if (sel != null && def.orientations > 1) {
                    {
                        Icon(
                            Icons.Filled.ScreenRotation, "Turn",
                            Modifier.size(18.dp).clickable { vm.turnGuide(def.key) },
                        )
                    }
                } else null,
            )
        }
    }
    SliderRow("Opacity", "${(vm.guideOpacity * 100).toInt()} %", vm.guideOpacity, 0.2f..1f) {
        vm.changeGuideOpacity(it)
    }
    LabeledRow("Thicker lines (2 px)") {
        Switch(checked = vm.guidesThick, onCheckedChange = { vm.guidesThick = it })
    }
    // painting: guide lines drawn with the line / shape tools
    val doc = vm.paintDoc
    if (vm.screen == Screen.PAINT && doc != null) {
        Section("Guide lines")
        Text(
            if (doc.isStudio) "Line, Rectangle, Ellipse, Lasso (Tool) on the picture draw 1 px guide lines; they show on the canvas too, at the same place."
            else "With the line and shape tools (Tool): 1 px lines over the paint, to measure against - not saved in the picture.",
            color = Color.Gray, style = MaterialTheme.typography.bodySmall,
        )
        Text(if (doc.isStudio) "Lines on the canvas:" else "Lines and shapes:", style = MaterialTheme.typography.bodyMedium)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            FilterChip(selected = !vm.shapeGuide, onClick = { vm.shapeGuide = false }, label = { Text("Paint lines") })
            FilterChip(selected = vm.shapeGuide, onClick = { vm.shapeGuide = true }, label = { Text("Guide lines (1 px)") })
        }
        LabeledRow("Show guide lines (${doc.guideMarks.size})") {
            Switch(checked = doc.guideMarksVisible, onCheckedChange = { doc.guideMarksVisible = it })
        }
        if (doc.guideMarks.isNotEmpty()) TextButton(onClick = { doc.clearGuides() }) { Text("Clear guide lines") }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun EffectsPanel(vm: ViewerViewModel, onPickLutFolder: () -> Unit) {
    val e = vm.effects
    // at the top, in place of a title: undo every effect at once (and the LUT)
    Spacer(Modifier.height(4.dp))
    OutlinedButton(onClick = vm::resetEffects, enabled = e.active || vm.lut != null) {
        Icon(Icons.Filled.Refresh, null, Modifier.size(18.dp))
        Spacer(Modifier.size(6.dp))
        Text("Reset effects")
    }
    Spacer(Modifier.height(6.dp))
    if (!effectsSupported) {
        Text("Effects need Android 13 or newer.", color = Color.Gray, style = MaterialTheme.typography.bodySmall)
    }
    LabeledRow("Grayscale") {
        Switch(checked = e.grayscale, onCheckedChange = { vm.changeEffects(e.copy(grayscale = it)) })
    }
    SliderRow("Contrast", "%.2f".format(e.contrast), e.contrast, 0.5f..2.5f) {
        vm.changeEffects(e.copy(contrast = (it * 20).toInt() / 20f))
    }
    SliderRow("Brightness", if (e.brightness == 0f) "0" else "%+.2f".format(e.brightness), e.brightness, -1f..1f) {
        vm.changeEffects(e.copy(brightness = (it * 20).toInt() / 20f))
    }
    SliderRow(
        "Value filter", if (e.valueLevels >= 2) "${e.valueLevels} tones" else "off",
        e.valueLevels.coerceAtLeast(1).toFloat(), 1f..10f, steps = 8,
    ) { vm.changeEffects(e.copy(valueLevels = it.toInt())) }

    Section("Edges")
    LabeledRow("Edge detection") {
        Switch(checked = e.edges, onCheckedChange = { vm.changeEffects(e.copy(edges = it)) })
    }
    if (e.edges) {
        SliderRow("Sensitivity", "${e.edgeSensitivity}", e.edgeSensitivity.toFloat(), 0f..100f) {
            vm.changeEffects(e.copy(edgeSensitivity = it.toInt()))
        }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            EdgeMode.entries.forEach { m ->
                FilterChip(selected = e.edgeMode == m, onClick = { vm.changeEffects(e.copy(edgeMode = m)) }, label = { Text(m.label) })
            }
        }
        SliderRow("Opacity", "${(e.edgeOpacity * 100).toInt()} %", e.edgeOpacity, 0f..1f) {
            vm.changeEffects(e.copy(edgeOpacity = (it * 20).toInt() / 20f))
        }
    }

    Section("Colour groups")
    LabeledRow("Colour groups") {
        Switch(checked = e.groups, onCheckedChange = { vm.changeEffects(e.copy(groups = it)) })
    }
    if (e.groups) {
        SliderRow("Colours", "${e.groupCount}", e.groupCount.toFloat(), 2f..MAX_GROUPS.toFloat()) {
            vm.changeEffects(e.copy(groupCount = it.toInt()))
        }
        SliderRow("Field size", if (e.groupField == 0) "off" else "${e.groupField}", e.groupField.toFloat(), 0f..12f) {
            vm.changeEffects(e.copy(groupField = it.toInt()))
        }
        SliderRow("Opacity", "${(e.groupOpacity * 100).toInt()} %", e.groupOpacity, 0f..1f) {
            vm.changeEffects(e.copy(groupOpacity = (it * 20).toInt() / 20f))
        }
    }

    Section("LUT")
    Row(verticalAlignment = Alignment.CenterVertically) {
        OutlinedButton(onClick = onPickLutFolder) {
            Icon(Icons.Filled.FolderOpen, null)
            Spacer(Modifier.size(6.dp))
            Text(if (vm.lutFolder == null) "Choose LUT folder" else "LUT folder")
        }
        Spacer(Modifier.size(12.dp))
        if (vm.lutLoading) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
        else if (vm.lutFolder != null) Text("${vm.lutFiles.size} .cube", color = Color.Gray, style = MaterialTheme.typography.bodySmall)
    }
    if (vm.lutFiles.isNotEmpty()) {
        Spacer(Modifier.height(6.dp))
        // a select box that opens a small browser: subfolders, files, search
        LutBrowser(vm.lutFiles, selected = vm.lut?.uri, selectedName = vm.lut?.name, onSelect = vm::selectLut)
    }
    if (vm.lut != null) {
        SliderRow("Strength", "${(e.lutStrength * 100).toInt()} %", e.lutStrength, 0f..1f) {
            vm.changeEffects(e.copy(lutStrength = (it * 20).toInt() / 20f))
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun MorePanel(vm: ViewerViewModel, onRandom: () -> Unit) {
    Section("Jump")
    OutlinedButton(onClick = onRandom) {
        Icon(Icons.Filled.Casino, null)
        Spacer(Modifier.size(6.dp))
        Text("Random picture")
    }

    Section("Show")
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        listOf(Kind.IMAGE to "Pictures", Kind.VIDEO to "Videos", Kind.PDF to "PDFs").forEach { (k, label) ->
            FilterChip(
                selected = k in vm.kinds,
                onClick = { vm.toggleKind(k) },
                label = { Text("$label  ${vm.countOf(k)}") },
            )
        }
    }

    Section("Slideshow")
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        INTERVALS.forEach { s ->
            FilterChip(
                selected = vm.intervalSec == s,
                onClick = { vm.changeInterval(s) },
                label = { Text(if (s < 1f) "${s}s" else "${s.toInt()}s") },
            )
        }
    }
    Text("Videos play to their end before the show moves on.", color = Color.Gray, style = MaterialTheme.typography.bodySmall)

    Section("Order")
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        listOf(Order.RANDOM to "Random", Order.NAME to "Name", Order.NEWEST to "Newest").forEach { (o, label) ->
            FilterChip(selected = vm.order == o, onClick = { vm.changeOrder(o) }, label = { Text(label) })
        }
    }
    LabeledRow("Include subfolders") {
        Switch(checked = vm.recursive, onCheckedChange = vm::changeRecursive)
    }
}

@Composable
internal fun Section(title: String) {
    Spacer(Modifier.height(14.dp))
    Text(title, style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.primary)
    Spacer(Modifier.height(6.dp))
}

@Composable
internal fun LabeledRow(label: String, trailing: @Composable () -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
        trailing()
    }
}

@Composable
internal fun SliderRow(
    label: String,
    value: String,
    current: Float,
    range: ClosedFloatingPointRange<Float>,
    steps: Int = 0,
    onChange: (Float) -> Unit,
) {
    Text("$label  $value", style = MaterialTheme.typography.bodyMedium)
    Slider(value = current, onValueChange = onChange, valueRange = range, steps = steps)
}
