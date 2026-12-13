package com.ovaviewer.app.data

import android.content.Context
import android.net.Uri
import android.provider.DocumentsContract
import android.provider.DocumentsContract.Document
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext

enum class Kind { IMAGE, VIDEO, PDF, AUDIO, PROJECT;
    /** Played by the player (a video, or a song). */
    val plays: Boolean get() = this == VIDEO || this == AUDIO
}

data class MediaItem(
    val uri: Uri,
    val name: String,
    val modified: Long,
    val kind: Kind = Kind.IMAGE,
    /** 💬 A video's subtitles beside it (.srt / .vtt), see [MediaScanner.pairSubtitles]. */
    val subtitle: Subtitle? = null,
)

/** A subtitle file: where it is and whether it is WebVTT (else SubRip). */
data class Subtitle(val uri: Uri, val name: String) {
    val isVtt: Boolean get() = name.endsWith(".vtt", ignoreCase = true)
}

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
    // (as the desktop's, with the web's JPEG names - .jfif, .jpe, .pjpeg, .pjp - and APNG / AVIF
    // sequences; Android decodes them all, TIFF it can't)
    private val IMAGE_EXT = setOf(
        "jpg", "jpeg", "jfif", "jpe", "pjpeg", "pjp", "png", "apng", "bmp", "gif", "webp",
        "heic", "heif", "avif", "avifs",
    )
    private val SUBTITLE_EXT = listOf("srt", "vtt")
    // what may follow the video's name in its subtitle's: a language or a note ("clip.en.vtt",
    // "clip English.vtt", "clip [English SDH].srt") - a separator, then a letter: "Part 1" never
    // takes "Part 11 English.vtt" (the desktop's _SUB_SUFFIX_RE)
    private val SUB_SUFFIX = Regex("""^[\s._\-\[(]+[a-z][a-z\s._\-()\[\]]{0,30}$""")
    private val SUB_ENGLISH = Regex("""(^|[^a-z])(en|eng|english)([^a-z]|$)""")
    private val VIDEO_EXT = setOf("mp4", "m4v", "mkv", "mov", "webm", "3gp", "avi")
    // songs (the desktop's AUDIO_EXTENSIONS)
    private val AUDIO_EXT = setOf("mp3", "m4a", "aac", "wav", "flac", "ogg", "opus", "oga")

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
            mime.startsWith("audio/") || ext in AUDIO_EXT -> Kind.AUDIO
            ext == "ova" -> Kind.PROJECT      // 💼 an Ova project (the desktop's, or saved here)
            else -> null
        }
    }

    /** Pictures, videos and PDFs under [treeUri] (and its subfolders when [recursive]). */
    suspend fun scan(context: Context, treeUri: Uri, recursive: Boolean): List<MediaItem> {
        val out = ArrayList<MediaItem>()
        val parents = HashMap<Uri, String>()
        val subs = HashMap<String, MutableList<Subtitle>>()     // folder id -> its subtitle files
        walk(context, treeUri, recursive) { uri, name, mime, modified, parent ->
            val kind = kindOf(name, mime)
            if (kind != null) {
                out.add(MediaItem(uri, name, modified, kind))
                if (kind == Kind.VIDEO || kind == Kind.AUDIO) parents[uri] = parent
            } else if (name.substringAfterLast('.', "").lowercase() in SUBTITLE_EXT) {
                subs.getOrPut(parent) { ArrayList() }.add(Subtitle(uri, name))
            }
        }
        // a song with a video of the same name beside it is that video's dub track, not a song
        // of its own (the desktop leaves those out of the list too)
        val videoStems = out.filter { it.kind == Kind.VIDEO }
            .map { (parents[it.uri] ?: "") + "/" + it.name.substringBeforeLast('.').lowercase() }.toHashSet()
        if (videoStems.isNotEmpty()) {
            out.removeAll { it.kind == Kind.AUDIO &&
                ((parents[it.uri] ?: "") + "/" + it.name.substringBeforeLast('.').lowercase()) in videoStems }
        }
        if (subs.isEmpty()) return out
        return out.map { item ->
            val here = parents[item.uri]?.let(subs::get) ?: return@map item
            pairSubtitles(item.name, here)?.let { item.copy(subtitle = it) } ?: item
        }
    }

    /**
     * 💬 The subtitle for video [videoName] among [subs] (its folder's), as the desktop's
     * find_subtitle_file: the same name exactly (.srt before .vtt), then the name and a language
     * - English first - then any other language. Null when none fits.
     */
    fun pairSubtitles(videoName: String, subs: List<Subtitle>): Subtitle? {
        val stem = videoName.substringBeforeLast('.').lowercase()
        var best: Subtitle? = null
        var bestKey = Int.MAX_VALUE
        for (sub in subs.sortedBy { it.name }) {
            val lower = sub.name.lowercase()
            val ext = lower.substringAfterLast('.')
            val root = lower.substringBeforeLast('.')
            if (ext !in SUBTITLE_EXT || !root.startsWith(stem)) continue
            val rest = root.substring(stem.length)
            val rank = when {
                rest.isEmpty() -> 0
                SUB_SUFFIX.matches(rest) -> if (SUB_ENGLISH.containsMatchIn(rest)) 1 else 2
                else -> continue
            }
            val key = rank * 10 + SUBTITLE_EXT.indexOf(ext)
            if (key < bestKey) { bestKey = key; best = sub }
        }
        return best
    }

    /** Files under [treeUri] whose name ends with [extension] (e.g. ".cube"), sorted by name. */
    suspend fun scanFiles(context: Context, treeUri: Uri, extension: String): List<FoundFile> {
        val out = ArrayList<FoundFile>()
        walk(context, treeUri, recursive = true) { uri, name, _, _, _ ->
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
        onFile: (uri: Uri, name: String, mime: String, modified: Long, parentId: String) -> Unit,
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
                        onFile(DocumentsContract.buildDocumentUriUsingTree(treeUri, id), name, mime, c.getLong(3), parentId)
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
