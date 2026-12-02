package com.ovaviewer.app.paint

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.provider.DocumentsContract
import com.ovaviewer.app.data.NaturalOrder
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import kotlin.math.max

/**
 * A brush tip from a PNG, made the desktop's way (brushes.BrushTexture._to_mask): white, with
 * alpha = the PNG's alpha × its brightness; tip packs of dark paint on transparent keep their
 * alpha alone. Smaller copies (halving) so a big tip drawn small doesn't sparkle.
 */
class TipTexture(val file: File, mask: Bitmap) {
    val name: String = file.nameWithoutExtension
    private val levels: List<Bitmap> = buildList {
        add(mask)
        var m = mask
        while (max(m.width, m.height) > 24) {
            m = Bitmap.createScaledBitmap(m, max(1, m.width / 2), max(1, m.height / 2), true)
            add(m)
        }
    }
    val aspect: Float = mask.height.toFloat() / mask.width

    /** The smallest copy still at least [longest] px on its long side. */
    fun level(longest: Float): Bitmap = levels[levelIndex(longest)]

    private fun levelIndex(longest: Float): Int {
        var i = 0
        while (i + 1 < levels.size && max(levels[i + 1].width, levels[i + 1].height) >= longest) i++
        return i
    }

    private val alphas = arrayOfNulls<Bitmap>(levels.size)

    /** That copy as its alpha alone (ALPHA_8), to colour through a shader (particles). */
    fun alphaLevel(longest: Float): Bitmap {
        val i = levelIndex(longest)
        return alphas[i] ?: levels[i].extractAlpha().also { alphas[i] = it }
    }
}

/** The texture library: PNG tips kept in the app's own storage (files/brushes). */
object TipLibrary {
    private const val TEXTURE_MAX = 512
    private val cache = LinkedHashMap<String, TipTexture>()
    private val thumbs = HashMap<String, Bitmap>()

    fun dir(context: Context): File = File(context.filesDir, "brushes").apply { mkdirs() }

    fun list(context: Context): List<File> =
        dir(context).listFiles { f -> f.isFile && f.name.endsWith(".png", ignoreCase = true) }
            ?.sortedWith(compareBy(NaturalOrder) { it.name }) ?: emptyList()

    /** The tip for [file] (loaded once; the last few kept). */
    fun load(file: File): TipTexture? {
        cache[file.path]?.let { return it }
        val mask = decodeMask(file, TEXTURE_MAX) ?: return null
        val tip = TipTexture(file, mask)
        cache[file.path] = tip
        while (cache.size > 4) cache.remove(cache.keys.first())
        return tip
    }

    /** A small picture of the tip (its mask, white), for the library grid. */
    fun thumb(file: File): Bitmap? = thumbs[file.path] ?: decodeMask(file, 96)?.also { thumbs[file.path] = it }

    fun forget(file: File) {
        cache.remove(file.path); thumbs.remove(file.path)
    }

    private fun decodeMask(file: File, maxSide: Int): Bitmap? {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(file.path, bounds)
        if (bounds.outWidth <= 0) return null
        var sample = 1
        while (max(bounds.outWidth, bounds.outHeight) / (sample * 2) >= maxSide) sample *= 2
        // (premultiplied, as Android draws and scales; getPixels gives plain colours anyway)
        val opts = BitmapFactory.Options().apply {
            inSampleSize = sample
            inPreferredConfig = Bitmap.Config.ARGB_8888
        }
        var src = BitmapFactory.decodeFile(file.path, opts) ?: return null
        if (max(src.width, src.height) > maxSide) {
            val s = maxSide.toFloat() / max(src.width, src.height)
            src = Bitmap.createScaledBitmap(src, max(1, (src.width * s).toInt()), max(1, (src.height * s).toInt()), true)
        }
        val w = src.width; val h = src.height
        val px = IntArray(w * h)
        src.getPixels(px, 0, w, 0, 0, w, h)
        // dark paint on transparent: the shape is in the alpha alone
        var shown = 0; var maxLum = 0f; var allOpaque = true
        for (c in px) {
            val a = c ushr 24
            if (a < 251) allOpaque = false
            if (a > 8) {
                shown++
                val lum = 0.299f * ((c shr 16) and 255) + 0.587f * ((c shr 8) and 255) + 0.114f * (c and 255)
                if (lum > maxLum) maxLum = lum
            }
        }
        val alphaOnly = shown > 0 && !allOpaque && maxLum < 24f
        for (i in px.indices) {
            val c = px[i]
            val a = c ushr 24
            val lum = if (alphaOnly) 255f else 0.299f * ((c shr 16) and 255) + 0.587f * ((c shr 8) and 255) + 0.114f * (c and 255)
            val alpha = (a * lum / 255f).toInt().coerceIn(0, 255)
            px[i] = (alpha shl 24) or 0xFFFFFF
        }
        return Bitmap.createBitmap(px, w, h, Bitmap.Config.ARGB_8888)
    }

    /** Copies picked PNG files into the library; returns how many. */
    suspend fun import(context: Context, uris: List<Uri>): Int = withContext(Dispatchers.IO) {
        var n = 0
        for (uri in uris) {
            val name = runCatching {
                context.contentResolver.query(uri, arrayOf(android.provider.OpenableColumns.DISPLAY_NAME), null, null, null)
                    ?.use { c -> if (c.moveToFirst()) c.getString(0) else null }
            }.getOrNull() ?: "tip_${System.currentTimeMillis()}.png"
            if (copy(context, uri, name)) n++
        }
        n
    }

    /** Copies every PNG in a picked folder (and its subfolders) into the library. */
    suspend fun importFolder(context: Context, tree: Uri): Int = withContext(Dispatchers.IO) {
        var n = 0
        val resolver = context.contentResolver
        val pending = ArrayDeque<String>().apply { add(DocumentsContract.getTreeDocumentId(tree)) }
        val cols = arrayOf(DocumentsContract.Document.COLUMN_DOCUMENT_ID, DocumentsContract.Document.COLUMN_DISPLAY_NAME, DocumentsContract.Document.COLUMN_MIME_TYPE)
        while (pending.isNotEmpty()) {
            val parent = pending.removeLast()
            resolver.query(DocumentsContract.buildChildDocumentsUriUsingTree(tree, parent), cols, null, null, null)?.use { c ->
                while (c.moveToNext()) {
                    val id = c.getString(0) ?: continue
                    val name = c.getString(1) ?: continue
                    if (c.getString(2) == DocumentsContract.Document.MIME_TYPE_DIR) pending.add(id)
                    else if (name.endsWith(".png", ignoreCase = true) &&
                        copy(context, DocumentsContract.buildDocumentUriUsingTree(tree, id), name)) n++
                }
            }
        }
        n
    }

    private fun copy(context: Context, uri: Uri, name: String): Boolean = runCatching {
        val safe = name.replace(Regex("[\\\\/:*?\"<>|]"), "_").let { if (it.endsWith(".png", true)) it else "$it.png" }
        val target = File(dir(context), safe)
        context.contentResolver.openInputStream(uri)?.use { input -> target.outputStream().use { input.copyTo(it) } } != null
    }.getOrDefault(false)

    fun remove(file: File) {
        forget(file)
        file.delete()
    }
}
