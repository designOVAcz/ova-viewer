package com.ovaviewer.app.ui

import android.net.Uri
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.ArrowDropDown
import androidx.compose.material.icons.filled.ArrowDropUp
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Folder
import androidx.compose.material.icons.filled.Search
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.ovaviewer.app.data.FoundFile
import com.ovaviewer.app.data.NaturalOrder

private val ACCENT = Color(0xFF6FB8FF)

private fun lutLabel(name: String) = name.removeSuffix(".cube").removeSuffix(".CUBE")

/**
 * The LUT select box: shows the LUT in use; tapped, it opens a small browser of the LUT folder -
 * subfolders (with how many LUTs each holds) and files, ‹ back up, and a search across all of
 * them. It stays open while LUTs are tried (the picture above shows each), the one in use ticked.
 */
@Composable
fun LutBrowser(
    files: List<FoundFile>,
    selected: Uri?,
    selectedName: String?,
    onSelect: (FoundFile?) -> Unit,
) {
    var open by remember { mutableStateOf(false) }
    var dir by remember { mutableStateOf("") }          // the folder shown, "" = the LUT folder itself
    var query by remember { mutableStateOf("") }
    val searchFocus = remember { FocusRequester() }
    val shape = RoundedCornerShape(10.dp)

    // The select box
    Row(
        Modifier
            .fillMaxWidth()
            .clip(shape)
            .background(Color(0x1FFFFFFF))
            .border(1.dp, if (open) ACCENT else Color(0x33FFFFFF), shape)
            .clickable { open = !open }
            .padding(horizontal = 12.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f)) {
            Text(
                selectedName?.let(::lutLabel) ?: "No LUT",
                style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
            val where = files.firstOrNull { it.uri == selected }?.path?.substringBeforeLast('/', "")
            if (!where.isNullOrEmpty()) {
                Text(where, style = MaterialTheme.typography.labelSmall, color = Color.Gray, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
        }
        Icon(if (open) Icons.Filled.ArrowDropUp else Icons.Filled.ArrowDropDown, if (open) "Close" else "Choose a LUT")
    }
    if (!open) return

    Spacer(Modifier.size(6.dp))
    Column(
        Modifier
            .fillMaxWidth()
            .clip(shape)
            .background(Color(0x14FFFFFF))
            .border(1.dp, Color(0x26FFFFFF), shape)
            .padding(6.dp)
    ) {
        // search
        Row(
            Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(8.dp))
                .background(Color(0x1FFFFFFF))
                .clickable { searchFocus.requestFocus() }      // anywhere on the row starts typing
                .padding(horizontal = 8.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(Icons.Filled.Search, null, Modifier.size(18.dp), tint = Color.Gray)
            Spacer(Modifier.width(6.dp))
            Box(Modifier.weight(1f)) {
                if (query.isEmpty()) Text("Search LUTs", color = Color.Gray, fontSize = 14.sp)
                BasicTextField(
                    value = query,
                    onValueChange = { query = it },
                    singleLine = true,
                    textStyle = TextStyle(color = Color.White, fontSize = 14.sp),
                    cursorBrush = SolidColor(ACCENT),
                    modifier = Modifier.fillMaxWidth().focusRequester(searchFocus),
                )
            }
            if (query.isNotEmpty()) {
                Icon(Icons.Filled.Close, "Clear", Modifier.size(18.dp).clickable { query = "" }, tint = Color.Gray)
            }
        }
        Spacer(Modifier.size(4.dp))

        if (query.isNotBlank()) {
            // search: every LUT whose name or folder matches, wherever it is
            val found = files.filter { it.path.contains(query.trim(), ignoreCase = true) }
            Text("${found.size} found", style = MaterialTheme.typography.labelSmall, color = Color.Gray, modifier = Modifier.padding(4.dp))
            LazyColumn(Modifier.heightIn(max = 260.dp)) {
                items(found.take(300), key = { it.uri.toString() }) { f ->
                    FileRow(f, f.uri == selected, showFolder = true) { onSelect(f) }
                }
            }
        } else {
            val prefix = if (dir.isEmpty()) "" else "$dir/"
            val inside = files.filter { it.path.startsWith(prefix) }
            val subfolders = inside
                .mapNotNull { it.path.removePrefix(prefix).let { rest -> if ('/' in rest) rest.substringBefore('/') else null } }
                .groupingBy { it }.eachCount()
                .toList().sortedWith(compareBy(NaturalOrder) { it.first })
            val here = inside.filter { '/' !in it.path.removePrefix(prefix) }

            // where we are, and back up
            Row(Modifier.fillMaxWidth().padding(vertical = 2.dp), verticalAlignment = Alignment.CenterVertically) {
                if (dir.isNotEmpty()) {
                    Icon(
                        Icons.AutoMirrored.Filled.ArrowBack, "Up",
                        Modifier.clip(RoundedCornerShape(6.dp)).clickable { dir = dir.substringBeforeLast('/', "") }.padding(6.dp).size(20.dp),
                    )
                }
                Text(
                    if (dir.isEmpty()) "LUT folder" else dir,
                    style = MaterialTheme.typography.labelMedium, color = Color.LightGray,
                    maxLines = 1, overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.padding(horizontal = 6.dp),
                )
            }
            LazyColumn(Modifier.heightIn(max = 260.dp)) {
                if (dir.isEmpty()) {
                    item(key = "none") {
                        Row(
                            Modifier.fillMaxWidth().clip(RoundedCornerShape(6.dp)).clickable { onSelect(null) }.padding(horizontal = 8.dp, vertical = 10.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text("No LUT", Modifier.weight(1f), color = if (selected == null) ACCENT else Color.White)
                            if (selected == null) Icon(Icons.Filled.Check, null, Modifier.size(18.dp), tint = ACCENT)
                        }
                    }
                }
                items(subfolders, key = { "dir:" + it.first }) { (name, count) ->
                    Row(
                        Modifier.fillMaxWidth().clip(RoundedCornerShape(6.dp)).clickable { dir = prefix + name }.padding(horizontal = 8.dp, vertical = 10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Icon(Icons.Filled.Folder, null, Modifier.size(18.dp), tint = Color(0xFFB8C4D6))
                        Spacer(Modifier.width(8.dp))
                        Text(name, Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text("$count", style = MaterialTheme.typography.labelSmall, color = Color.Gray)
                    }
                }
                items(here, key = { it.uri.toString() }) { f ->
                    FileRow(f, f.uri == selected, showFolder = false) { onSelect(f) }
                }
            }
        }
    }
}

@Composable
private fun FileRow(f: FoundFile, selected: Boolean, showFolder: Boolean, onClick: () -> Unit) {
    Row(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(6.dp))
            .background(if (selected) Color(0x336FB8FF) else Color.Transparent)
            .clickable(onClick = onClick)
            .padding(horizontal = 8.dp, vertical = 9.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f)) {
            Text(lutLabel(f.name), maxLines = 1, overflow = TextOverflow.Ellipsis, color = if (selected) ACCENT else Color.White)
            if (showFolder) {
                val folder = f.path.substringBeforeLast('/', "")
                if (folder.isNotEmpty()) Text(folder, style = MaterialTheme.typography.labelSmall, color = Color.Gray, maxLines = 1)
            }
        }
        if (selected) Icon(Icons.Filled.Check, null, Modifier.size(18.dp), tint = ACCENT)
    }
}
