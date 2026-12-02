package com.ovaviewer.app.data

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.pdf.PdfRenderer
import android.net.Uri
import android.os.ParcelFileDescriptor
import coil3.ImageLoader
import coil3.asImage
import coil3.decode.DataSource
import coil3.fetch.FetchResult
import coil3.fetch.Fetcher
import coil3.fetch.ImageFetchResult
import coil3.key.Keyer
import coil3.request.Options
import coil3.size.pxOrElse
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlin.math.roundToInt

/** One page of a PDF, as an image model Coil can load (so zoom, caching and thumbnails just work). */
data class PdfPage(val uri: Uri, val index: Int)

/**
 * Keeps one PDF open at a time; PdfRenderer allows one page open at a time and is not
 * thread-safe, so every call goes through one lock.
 */
object PdfDocs {
    private val lock = Mutex()
    private var openUri: Uri? = null
    private var fd: ParcelFileDescriptor? = null
    private var renderer: PdfRenderer? = null

    private fun ensure(context: Context, uri: Uri): PdfRenderer {
        if (uri != openUri || renderer == null) {
            close()
            val f = context.contentResolver.openFileDescriptor(uri, "r") ?: error("can't open PDF")
            fd = f
            renderer = PdfRenderer(f)
            openUri = uri
        }
        return renderer!!
    }

    private fun close() {
        runCatching { renderer?.close() }
        runCatching { fd?.close() }
        renderer = null; fd = null; openUri = null
    }

    suspend fun pageCount(context: Context, uri: Uri): Int = withContext(Dispatchers.IO) {
        lock.withLock { ensure(context, uri).pageCount }
    }

    /** Renders page [index] [width] px wide on white paper. */
    suspend fun render(context: Context, uri: Uri, index: Int, width: Int): Bitmap = withContext(Dispatchers.IO) {
        lock.withLock {
            val r = ensure(context, uri)
            r.openPage(index.coerceIn(0, r.pageCount - 1)).use { page ->
                val w = width.coerceIn(64, 4096)
                val h = (page.height * (w.toFloat() / page.width)).roundToInt().coerceIn(1, 8192)
                val bmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
                bmp.eraseColor(Color.WHITE)
                page.render(bmp, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
                bmp
            }
        }
    }
}

class PdfPageFetcher(private val data: PdfPage, private val options: Options) : Fetcher {
    override suspend fun fetch(): FetchResult {
        // Thumbnails ask for their cell size; the reader asks for the original size (undefined),
        // which renders sharp enough to zoom into.
        val width = options.size.width.pxOrElse { 2400 }
        val bmp = PdfDocs.render(options.context, data.uri, data.index, width)
        return ImageFetchResult(image = bmp.asImage(), isSampled = true, dataSource = DataSource.DISK)
    }

    class Factory : Fetcher.Factory<PdfPage> {
        override fun create(data: PdfPage, options: Options, imageLoader: ImageLoader): Fetcher =
            PdfPageFetcher(data, options)
    }
}

class PdfPageKeyer : Keyer<PdfPage> {
    override fun key(data: PdfPage, options: Options): String = "pdf:${data.uri}#${data.index}"
}
