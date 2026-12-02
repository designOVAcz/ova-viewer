package com.ovaviewer.app.data

import android.content.Context
import android.net.Uri
import android.provider.DocumentsContract
import android.provider.DocumentsContract.Document
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext

enum class Kind { IMAGE, VIDEO, PDF }

data class MediaItem(
    val uri: Uri,
    val name: String,
    val modified: Long,
    val kind: Kind = Kind.IMAGE,
)

/** A file found by [MediaScanner.scanFiles]: e.g. a .cube LUT. */
data class FoundFile(
    val uri: Uri,
    val name: String,
    /** Where it is inside the picked folder, e.g. "Film/Kodak/Portra 400.cube" (just the name at the top). */
    val path: String = name,
)

/** Lists media under a folder the user picked with the system folder picker. */
object MediaScanner {
    // The desktop's IMAGE_EXTENSIONS / VIDEO_EXTENSIONS, plus the phone camera formats.
    private val IMAGE_EXT = setOf("jpg", "jpeg", "png", "bmp", "gif", "webp", "heic", "heif", "avif")
    private val VIDEO_EXT = setOf("mp4", "m4v", "mkv", "mov", "webm", "3gp", "avi")

    private val PROJECTION = arrayOf(
        Document.COLUMN_DOCUMENT_ID,
        Document.COLUMN_DISPLAY_NAME,
        Document.COLUMN_MIME_TYPE,
        Document.COLUMN_LAST_MODIFIED,
    )

    fun kindOf(name: String, mime: String): Kind? {
        val ext = name.substringAfterLast('.', "").lowercase()
        return when {
            mime.startsWith("image/") || ext in IMAGE_EXT -> Kind.IMAGE
            mime.startsWith("video/") || ext in VIDEO_EXT -> Kind.VIDEO
            mime == "application/pdf" || ext == "pdf" -> Kind.PDF
            else -> null
        }
    }

    /** Pictures, videos and PDFs under [treeUri] (and its subfolders when [recursive]). */
    suspend fun scan(context: Context, treeUri: Uri, recursive: Boolean): List<MediaItem> {
        val out = ArrayList<MediaItem>()
        walk(context, treeUri, recursive) { uri, name, mime, modified ->
            kindOf(name, mime)?.let { out.add(MediaItem(uri, name, modified, it)) }
        }
        return out
    }

    /** Files under [treeUri] whose name ends with [extension] (e.g. ".cube"), sorted by name. */
    suspend fun scanFiles(context: Context, treeUri: Uri, extension: String): List<FoundFile> {
        val out = ArrayList<FoundFile>()
        walk(context, treeUri, recursive = true) { uri, name, _, _ ->
            if (name.endsWith(extension, ignoreCase = true)) out.add(FoundFile(uri, name, relativePath(treeUri, uri, name)))
        }
        return out.sortedWith(compareBy(NaturalOrder) { it.path })
    }

    /**
     * [uri]'s path inside the picked folder [treeUri], from the document ids (on phone storage they
     * are paths: "primary:Download/luts" and "primary:Download/luts/Film/x.cube"). Providers whose
     * ids are not paths give just the name.
     */
    private fun relativePath(treeUri: Uri, uri: Uri, name: String): String = runCatching {
        val root = DocumentsContract.getTreeDocumentId(treeUri)
        val id = DocumentsContract.getDocumentId(uri)
        if (id.startsWith("$root/")) id.removePrefix("$root/") else name
    }.getOrDefault(name)

    /** Walks the tree; hidden folders are skipped. */
    private suspend fun walk(
        context: Context,
        treeUri: Uri,
        recursive: Boolean,
        onFile: (uri: Uri, name: String, mime: String, modified: Long) -> Unit,
    ) = withContext(Dispatchers.IO) {
        val resolver = context.contentResolver
        val pending = ArrayDeque<String>()
        pending.add(DocumentsContract.getTreeDocumentId(treeUri))
        while (pending.isNotEmpty()) {
            ensureActive()
            val parentId = pending.removeLast()
            val children = DocumentsContract.buildChildDocumentsUriUsingTree(treeUri, parentId)
            resolver.query(children, PROJECTION, null, null, null)?.use { c ->
                while (c.moveToNext()) {
                    val id = c.getString(0) ?: continue
                    val name = c.getString(1) ?: continue
                    val mime = c.getString(2) ?: ""
                    if (mime == Document.MIME_TYPE_DIR) {
                        if (recursive && !name.startsWith(".")) pending.add(id)
                    } else {
                        onFile(DocumentsContract.buildDocumentUriUsingTree(treeUri, id), name, mime, c.getLong(3))
                    }
                }
            }
        }
    }

    /** "primary:Pictures/Refs" -> "Pictures/Refs", for showing the folder list. */
    fun folderLabel(treeUri: Uri): String = runCatching {
        val id = DocumentsContract.getTreeDocumentId(treeUri)
        val path = id.substringAfter(':')
        val volume = id.substringBefore(':')
        when {
            path.isNotEmpty() -> path
            volume == "primary" -> "Internal storage"
            else -> volume
        }
    }.getOrDefault(treeUri.toString())
}
