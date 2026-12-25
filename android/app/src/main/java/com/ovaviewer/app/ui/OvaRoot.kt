package com.ovaviewer.app.ui

import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Brush
import androidx.compose.material.icons.filled.BusinessCenter
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.CreateNewFolder
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.Folder
import androidx.compose.material.icons.filled.FolderOpen
import androidx.compose.material.icons.filled.GridView
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.ovaviewer.app.data.MediaScanner

private val OvaColors = darkColorScheme(
    primary = Color(0xFFB8C4D6),
    onPrimary = Color(0xFF14181E),
    secondaryContainer = Color(0xFF2A2F36),
    onSecondaryContainer = Color(0xFFE2E6EC),
    background = Color.Black,
    surface = Color(0xFF121212),
    surfaceContainerLow = Color(0xFF181818),
)

@Composable
fun OvaTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = OvaColors) {
        // Sets the light text and icon colour for everything on the black background.
        Surface(color = Color.Black, contentColor = Color(0xFFE6E6E6), content = content)
    }
}

@Composable
fun OvaRoot(vm: ViewerViewModel, onExit: () -> Unit) {
    // Short notes (saved, couldn't open...) as a toast, once.
    val context = LocalContext.current
    LaunchedEffect(vm.message) {
        vm.message?.let {
            Toast.makeText(context, it, Toast.LENGTH_LONG).show()
            vm.message = null
        }
    }
    when (vm.screen) {
        Screen.START -> StartScreen(vm)
        Screen.VIEWER -> ViewerScreen(
            vm,
            onBack = { if (vm.singleMode) onExit() else vm.screen = Screen.START },
            onGrid = { vm.screen = Screen.GRID },
        )
        Screen.GRID -> GridScreen(
            vm,
            onBack = { vm.screen = Screen.START },
            onOpen = { i -> vm.index = i; vm.screen = Screen.VIEWER },
        )
        Screen.PAINT -> PaintScreen(vm, onBack = vm::leavePaint)
        Screen.CROP -> CropScreen(vm, onBack = { vm.screen = Screen.VIEWER })
        Screen.PDF -> PdfScreen(
            vm,
            onBack = { if (vm.singleMode) onExit() else vm.screen = Screen.VIEWER },
        )
    }
}

/**
 * The start: your folders, and Open / Add folder - nothing else. Tapping a folder (or picking
 * one) opens the pictures; picture or grid is switched there, top right. The brush at the top
 * starts a sketch.
 */
@Composable
private fun StartScreen(vm: ViewerViewModel) {
    // Open = this folder only; Add = combine with the ones already listed (desktop "Add mode").
    var replace by remember { mutableStateOf(true) }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        if (uri != null) vm.addFolder(uri, replace)
    }
    val config = LocalConfiguration.current
    val density = LocalDensity.current.density

    Column(
        Modifier
            .fillMaxSize()
            .background(Color.Black)
            .windowInsetsPadding(WindowInsets.safeDrawing)
            .padding(20.dp)
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("Ova Viewer", Modifier.weight(1f), style = MaterialTheme.typography.headlineMedium)
            // ✎ back to the painting left last - a sketch, a picture's, a project's - as it was left
            if (vm.lastPainted != null || vm.lastSketch != null || vm.rescuedAt > 0L) {
                IconButton(onClick = { vm.continuePainting() }) { Icon(Icons.Filled.Edit, "Continue painting", tint = Color.Gray) }
            }
            IconButton(onClick = { vm.newSketch((config.screenWidthDp * density).toInt(), (config.screenHeightDp * density).toInt()) }) {
                Icon(Icons.Filled.Brush, "New sketch", tint = Color.Gray)
            }
        }
        Row(verticalAlignment = Alignment.CenterVertically) {
            if (vm.loading) {
                CircularProgressIndicator(Modifier.size(14.dp), strokeWidth = 2.dp)
                Spacer(Modifier.width(8.dp))
            }
            val status = when {
                vm.folders.isEmpty() -> "Pick a folder of pictures to start."
                vm.loading -> "Scanning…"
                else -> "${vm.items.size} files in ${vm.folders.size} folder" +
                    (if (vm.folders.size == 1) "" else "s")
            }
            Text(status, style = MaterialTheme.typography.bodyMedium, color = Color.Gray)
        }
        vm.error?.let {
            Spacer(Modifier.height(4.dp))
            Text(it, style = MaterialTheme.typography.bodySmall, color = Color(0xFFE57373))
        }

        Spacer(Modifier.height(16.dp))
        LazyColumn(Modifier.weight(1f).fillMaxWidth()) {
            items(vm.folders, key = { it.toString() }) { folder ->
                Row(
                    Modifier
                        .fillMaxWidth()
                        .clickable(enabled = vm.items.isNotEmpty() && !vm.loading) { vm.screen = Screen.VIEWER },
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Icon(Icons.Filled.Folder, null, tint = Color.Gray)
                    Spacer(Modifier.width(12.dp))
                    Text(
                        MediaScanner.folderLabel(folder),
                        Modifier.weight(1f),
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                    IconButton(onClick = { vm.removeFolder(folder) }) {
                        Icon(Icons.Filled.Close, "Remove folder", tint = Color.Gray)
                    }
                }
            }
            // Recent, as the desktop's list: projects opened or saved lately, then folders (those not open now)
            val recentFolders = vm.recentFolders.filter { it !in vm.folders }
            if (vm.recentProjects.isNotEmpty() || recentFolders.isNotEmpty()) {
                item(key = "recent-head") {
                    Text("Recent", Modifier.padding(top = 18.dp, bottom = 4.dp), color = Color.Gray, style = MaterialTheme.typography.labelLarge)
                }
                items(vm.recentProjects, key = { "p" + it.first }) { (uri, name) ->
                    Row(Modifier.fillMaxWidth().clickable(enabled = !vm.paintLoading) { vm.openRecentProject(uri, name) },
                        verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Filled.BusinessCenter, null, tint = Color(0xFFFFE08A))
                        Spacer(Modifier.width(12.dp))
                        Text(name, Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                        IconButton(onClick = { vm.forgetRecentProject(uri) }) { Icon(Icons.Filled.Close, "Take off the list", tint = Color.DarkGray) }
                    }
                }
                items(recentFolders, key = { "f" + it }) { folder ->
                    Row(Modifier.fillMaxWidth().clickable(enabled = !vm.loading) { vm.addFolder(folder, true) },
                        verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Filled.FolderOpen, null, tint = Color.DarkGray)
                        Spacer(Modifier.width(12.dp))
                        Text(MediaScanner.folderLabel(folder), Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis, color = Color.LightGray)
                        IconButton(onClick = { vm.forgetRecentFolder(folder) }) { Icon(Icons.Filled.Close, "Take off the list", tint = Color.DarkGray) }
                    }
                }
            }
        }

        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = { replace = true; picker.launch(null) }, Modifier.weight(1f)) {
                Icon(Icons.Filled.FolderOpen, null)
                Spacer(Modifier.width(6.dp))
                Text("Open folder")
            }
            if (vm.folders.isNotEmpty()) {
                OutlinedButton(onClick = { replace = false; picker.launch(null) }, Modifier.weight(1f)) {
                    Icon(Icons.Filled.CreateNewFolder, null)
                    Spacer(Modifier.width(6.dp))
                    Text("Add folder")
                }
            }
        }
    }
}
