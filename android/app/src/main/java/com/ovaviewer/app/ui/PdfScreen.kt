package com.ovaviewer.app.ui

import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.systemBarsIgnoringVisibility
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Slider
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.ovaviewer.app.data.PdfDocs
import com.ovaviewer.app.data.PdfPage
import kotlinx.coroutines.launch
import me.saket.telephoto.zoomable.ZoomSpec
import me.saket.telephoto.zoomable.coil3.ZoomableAsyncImage
import me.saket.telephoto.zoomable.rememberZoomableImageState
import me.saket.telephoto.zoomable.rememberZoomableState

/** A PDF, page by page: swipe to turn, pinch / double-tap to zoom, the slider to jump. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun PdfScreen(vm: ViewerViewModel, onBack: () -> Unit) {
    BackHandler(onBack = onBack)
    val item = vm.pdfItem ?: return
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var pages by remember(item.uri) { mutableIntStateOf(-1) }
    var error by remember(item.uri) { mutableStateOf<String?>(null) }
    var showUi by remember { mutableStateOf(true) }

    LaunchedEffect(item.uri) {
        runCatching { PdfDocs.pageCount(context, item.uri) }
            .onSuccess { pages = it }
            .onFailure { error = it.message ?: "Can't open this PDF"; pages = 0 }
    }

    Box(Modifier.fillMaxSize().background(Color(0xFF202020))) {
        when {
            pages < 0 -> CircularProgressIndicator(Modifier.align(Alignment.Center))
            pages == 0 -> Text(error ?: "Empty PDF", Modifier.align(Alignment.Center).padding(24.dp), color = Color.LightGray)
            else -> {
                val pager = rememberPagerState { pages }
                HorizontalPager(state = pager, modifier = Modifier.fillMaxSize(), beyondViewportPageCount = 1) { i ->
                    val zoom = rememberZoomableState(zoomSpec = ZoomSpec(maxZoomFactor = 6f))
                    ZoomableAsyncImage(
                        model = PdfPage(item.uri, i),
                        contentDescription = "Page ${i + 1}",
                        state = rememberZoomableImageState(zoom),
                        modifier = Modifier.fillMaxSize(),
                        onClick = { showUi = !showUi },
                    )
                }

                AnimatedVisibility(showUi, enter = fadeIn(), exit = fadeOut(), modifier = Modifier.align(Alignment.TopCenter)) {
                    Row(
                        Modifier
                            .fillMaxWidth()
                            .background(Brush.verticalGradient(listOf(Color(0xB0000000), Color.Transparent)))
                            .windowInsetsPadding(WindowInsets.systemBarsIgnoringVisibility.only(WindowInsetsSides.Top + WindowInsetsSides.Horizontal))
                            .padding(4.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") }
                        Column(Modifier.weight(1f)) {
                            Text(item.name, style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            Text("Page ${pager.currentPage + 1} / $pages", style = MaterialTheme.typography.labelSmall, color = Color.LightGray)
                        }
                    }
                }

                if (pages > 1) {
                    AnimatedVisibility(showUi, enter = fadeIn(), exit = fadeOut(), modifier = Modifier.align(Alignment.BottomCenter)) {
                        Slider(
                            value = pager.currentPage.toFloat(),
                            onValueChange = { v -> scope.launch { pager.scrollToPage(v.toInt()) } },
                            valueRange = 0f..(pages - 1).toFloat(),
                            modifier = Modifier
                                .fillMaxWidth()
                                .background(Brush.verticalGradient(listOf(Color.Transparent, Color(0xB0000000))))
                                .windowInsetsPadding(WindowInsets.systemBarsIgnoringVisibility.only(WindowInsetsSides.Bottom + WindowInsetsSides.Horizontal))
                                .padding(horizontal = 20.dp, vertical = 8.dp),
                        )
                    }
                }
            }
        }
    }
}
