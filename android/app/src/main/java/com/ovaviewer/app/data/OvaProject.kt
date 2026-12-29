package com.ovaviewer.app.data

import android.content.ContentValues
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.RectF
import android.net.Uri
import android.provider.MediaStore
import com.ovaviewer.app.paint.PaintDoc
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.util.zip.ZipEntry
import java.util.zip.ZipInputStream
import java.util.zip.ZipOutputStream
import kotlin.math.max
import kotlin.math.roundToInt

/**
 * 💼 Ova projects (.ova), the desktop's format (project_file.py): a ZIP with manifest.json, the
 * picture itself (picture/<name>), image marks (images/<n>.png), the layers' own images
 * (layers/<n>.png, premultiplied pixels stored as they are) and a thumbnail.
 *
 * Saved from the phone: each layer is one image mark over the whole picture (as the desktop's
 * merged layers are), in the picture's own pixels - the desktop opens it with its layers.
 * Opened on the phone: each layer from its saved image (or its image marks). The desktop's brush
 * strokes are data (stamps, tips) the phone can't lay again: a layer with strokes and no saved
 * image keeps only its images - counted in [Opened.skipped].
 */
object OvaProject {
    private const val FORMAT = "ova-project"
    private const val VERSION = 2
    private val MARK_FIELDS = listOf(
        "drawn_lines", "drawn_horizontal_lines", "drawn_free_lines", "drawn_free_strokes", "drawn_fills", "drawn_images",
        "erase_strokes", "_undo_stack",
    )

    /** A project read for painting: the picture (≤ 2048 px), its layers at that size, the mode. */
    class Opened(
        val picture: Bitmap, val pictureName: String, val pictureBytes: ByteArray, val studio: Boolean,
        val layers: List<Layer>, val active: Int, val skipped: Int,
        // the phone's own (the manifest's "android" - the desktop passes it by): the guide lines drawn on the
        // painting (working px), whether they show, and the composition grids as they were set
        val guides: List<com.ovaviewer.app.paint.GuideMark> = emptyList(), val guidesVisible: Boolean = true,
        val grids: JSONObject? = null,
    )

    class Layer(val name: String, val visible: Boolean, val opacity: Float, val bitmap: Bitmap,
                val blend: com.ovaviewer.app.paint.PaintBlend = com.ovaviewer.app.paint.PaintBlend.NORMAL,
                val locked: Boolean = false,
                /** ⛰ impasto on, as this - or null (flat paint) */
                val impasto: com.ovaviewer.app.paint.ImpastoLook? = null,
                /** ⛰ how thick its paint stands (ThickMap's bytes, the bitmap's size) - or null */
                val thick: ByteArray? = null)

    /** ⛰ A layer's impasto as the desktop keeps it (drawing/impasto.py DEFAULTS, in %): it opens there lit too. */
    private fun impastoJson(l: com.ovaviewer.app.paint.PaintLayer): Any {
        if (!l.impasto) return JSONObject.NULL
        fun pc(v: Float) = (v * 100).roundToInt()
        // (edges, their width and the light are fixed on the phone: as the desktop's Thick oil)
        return JSONObject().put("depth", pc(l.impastoDepth)).put("grooves", pc(l.impastoGrooves))
            .put("edges", 60).put("edge_width", 5).put("light", 225).put("gloss", pc(l.impastoGloss))
            .put("canvas", pc(l.impastoCanvas)).put("cover", pc(l.impastoCover))
            .put("shadow", pc(l.impastoShadow)).put("wet", pc(l.impastoWet))
    }

    /** ... and read back (a desktop's too: what it does not say, the phone's own start). */
    private fun impastoOf(o: JSONObject?): com.ovaviewer.app.paint.ImpastoLook? {
        o ?: return null
        val d = com.ovaviewer.app.paint.ImpastoLook.LOW_RELIEF
        fun f(k: String, def: Float, hi: Float = 1f) = (o.optDouble(k, (def * 100).toDouble()) / 100.0).toFloat().coerceIn(0f, hi)
        return com.ovaviewer.app.paint.ImpastoLook(f("depth", d.depth, 2f).coerceAtLeast(0.05f), f("grooves", d.grooves),
            f("gloss", d.gloss), f("canvas", d.canvas), f("cover", d.cover), f("shadow", d.shadow), f("wet", d.wet))
    }

    // -- saving ---------------------------------------------------------------------------

    /** [doc] saved as Documents/Ova Viewer/<name>.ova; the path shown to the user. */
    /** Where the last [save] wrote its file (for the Recent list). */
    @Volatile var lastSaved: Uri? = null
        private set

    /** [grids]: the composition grids as set now (which, their opacity ...), kept with the project. */
    suspend fun save(context: Context, doc: PaintDoc, grids: JSONObject? = null): String = withContext(Dispatchers.IO) {
        val resolver = context.contentResolver
        val (fileName, bytes) = pack(context, doc, grids)
        val values = ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME, fileName)
            put(MediaStore.MediaColumns.MIME_TYPE, "application/octet-stream")
            put(MediaStore.MediaColumns.RELATIVE_PATH, "Documents/Ova Viewer")
            put(MediaStore.MediaColumns.IS_PENDING, 1)
        }
        val uri = resolver.insert(MediaStore.Files.getContentUri("external"), values) ?: error("can't create the file")
        resolver.openOutputStream(uri)?.use { it.write(bytes) } ?: error("can't write the file")
        values.clear()
        values.put(MediaStore.MediaColumns.IS_PENDING, 0)
        resolver.update(uri, values, null, null)
        lastSaved = uri
        "Documents/Ova Viewer/$fileName"
    }

    /**
     * 🛟 [doc] kept as a project in the app's own storage, [file] (written beside, then put in
     * place: a copy half written never replaces a good one) - the safety copy of the work in hand
     * (ViewerViewModel.rescue). Not in Documents, not on the Recent list.
     */
    suspend fun saveRescue(context: Context, doc: PaintDoc, grids: JSONObject?, file: java.io.File) = withContext(Dispatchers.IO) {
        val (_, bytes) = pack(context, doc, grids)
        file.parentFile?.mkdirs()
        val part = java.io.File(file.path + ".part")
        part.writeBytes(bytes)
        if (!part.renameTo(file)) { file.delete(); check(part.renameTo(file)) { "can't keep the safety copy" } }
    }

    /** [doc] as an .ova: its file name and bytes. */
    private fun pack(context: Context, doc: PaintDoc, grids: JSONObject?): Pair<String, ByteArray> {
        val resolver = context.contentResolver
        val studio = doc.isStudio
        val base = if (studio) doc.base else null
        // the picture as it is on disk (a sketch: its canvas, the size it is painted at)
        val pictureName: String
        val pictureBytes: ByteArray
        if (doc.isSketch) {
            pictureName = doc.name.substringBeforeLast('.') + ".png"
            pictureBytes = ByteArrayOutputStream().also { doc.source.compress(Bitmap.CompressFormat.PNG, 100, it) }.toByteArray()
        } else {
            val from = base ?: doc
            pictureName = from.name
            // (a painting opened from a project: its picture as it was in it - its uri is the .ova)
            pictureBytes = from.pictureBytes
                ?: resolver.openInputStream(from.uri)?.use { it.readBytes() } ?: error("can't read the picture")
        }
        // the picture's own size (the marks are in its pixels); the phone paints on a copy
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(pictureBytes, 0, pictureBytes.size, bounds)
        var ow = if (bounds.outWidth > 0) bounds.outWidth else doc.width
        var oh = if (bounds.outHeight > 0) bounds.outHeight else doc.height
        // (turned by its EXIF on the phone: the sides the other way)
        if ((ow > oh) != (doc.width > doc.height) && ow != oh) { val t = ow; ow = oh; oh = t }
        val stamp = System.currentTimeMillis() / 1000
        val fileName = "${(base ?: doc).name.substringBeforeLast('.')}_$stamp.ova"
        val bytes = ByteArrayOutputStream()
        ZipOutputStream(bytes).use { zip ->
            fun put(name: String, data: ByteArray) { zip.putNextEntry(ZipEntry(name)); zip.write(data); zip.closeEntry() }
            put("picture/$pictureName", pictureBytes)
            val layers = JSONArray()
            doc.layers.forEachIndexed { n, l ->
                val png = ByteArrayOutputStream().also { l.bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }.toByteArray()
                val entry = "images/%05d.png".format(n + 1)
                put(entry, png)
                val marks = JSONObject()
                for (f in MARK_FIELDS) marks.put(f, JSONArray())
                // one image mark over the whole picture (its canvas half in Studio): corners
                // top-left, top-right, bottom-left, in the picture's own pixels
                marks.put("drawn_images", JSONArray().put(JSONObject()
                    .put("image", JSONObject().put("$", "image").put("entry", entry))
                    .put("corners", JSONObject().put("$", "rows").put("v", JSONArray()
                        .put(JSONArray().put(0.0).put(0.0))
                        .put(JSONArray().put(ow.toDouble()).put(0.0))
                        .put(JSONArray().put(0.0).put(oh.toDouble()))))))
                marks.put("_undo_stack", JSONArray().put("image"))
                // ⛰ the paint's thickness (the phone's own: the desktop works its out from marks)
                val thick = l.thick?.takeIf { l.impasto }
                val thickEntry = "android/thick_%05d.bin".format(n + 1)
                if (thick != null) put(thickEntry, thick.v)
                layers.put(JSONObject()
                    .put("android_thick", if (thick != null) JSONObject().put("entry", thickEntry).put("w", thick.w).put("h", thick.h) else JSONObject.NULL)
                    .put("name", l.name).put("visible", l.visible).put("locked", l.locked).put("opacity", (l.opacity * 100).roundToInt())
                    .put("blend", l.blend.desktop).put("effects", true).put("impasto", impastoJson(l))
                    .put("palette", JSONArray()).put("tag", JSONObject.NULL).put("fill", JSONObject.NULL)
                    .put("marks", marks).put("raster", JSONObject.NULL))
            }
            val manifest = JSONObject()
                .put("format", FORMAT).put("version", VERSION)
                .put("saved", java.text.SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss", java.util.Locale.US).format(java.util.Date()))
                .put("app", "android")
                .put("picture", JSONObject().put("entry", "picture/$pictureName").put("name", pictureName)
                    .put("original_path", JSONObject.NULL).put("sketch", doc.isSketch))
                .put("mode", JSONObject().put("studio", studio).put("image_visible", doc.backgroundVisible)
                    .put("under_canvas", JSONObject.NULL).put("under_canvas_visible", true)
                    .put("lines_visible", true).put("guides_visible", doc.guideMarksVisible).put("guides_opacity", 1.0))
                // the guide lines and shapes drawn on the painting (on no layer), in the picture's own px
                .put("android", JSONObject().put("guides_visible", doc.guideMarksVisible).put("grids", grids ?: JSONObject.NULL)
                    .put("guides", JSONArray().also { arr ->
                        val k = ow.toDouble() / doc.width
                        fun pt(p: android.graphics.PointF) = JSONArray().put(p.x * k).put(p.y * k)
                        for (g in doc.guideMarks) arr.put(JSONObject().put("tool", g.tool.name).put("a", pt(g.a)).put("b", pt(g.b))
                            .put("lasso", JSONArray().also { l -> g.lasso.forEach { l.put(pt(it)) } }).put("colour", g.colour))
                    }))
                .put("view", JSONObject().put("zoom", 1.0).put("pan", JSONArray().put(0.0).put(0.0))
                    .put("rotation", 0).put("flip_h", false).put("flip_v", false))
                .put("layers", layers)
                .put("active_layer", doc.active.coerceIn(0, max(0, doc.layers.size - 1)))
                .put("layer_count", doc.layers.size)
                .put("palette", JSONArray())
            put("manifest.json", manifest.toString().toByteArray())
            val flat = doc.flatten()
            val s = 512f / max(flat.width, flat.height)
            val thumb = Bitmap.createScaledBitmap(flat, max(1, (flat.width * s).toInt()), max(1, (flat.height * s).toInt()), true)
            put("thumbnail.png", ByteArrayOutputStream().also { thumb.compress(Bitmap.CompressFormat.PNG, 100, it) }.toByteArray())
        }
        return fileName to bytes.toByteArray()
    }

    // -- opening ----------------------------------------------------------------------------

    private fun entries(context: Context, uri: Uri, want: (String) -> Boolean): Map<String, ByteArray> {
        val out = HashMap<String, ByteArray>()
        context.contentResolver.openInputStream(uri)?.use { raw ->
            ZipInputStream(raw.buffered()).use { zip ->
                while (true) {
                    val e = zip.nextEntry ?: break
                    if (!e.isDirectory && want(e.name)) out[e.name] = zip.readBytes()
                }
            }
        }
        return out
    }

    /** The project's thumbnail (the view as saved), or null. */
    suspend fun thumbnail(context: Context, uri: Uri): Bitmap? = withContext(Dispatchers.IO) {
        runCatching {
            entries(context, uri) { it == "thumbnail.png" }["thumbnail.png"]?.let { BitmapFactory.decodeByteArray(it, 0, it.size) }
        }.getOrNull()
    }

    suspend fun open(context: Context, uri: Uri): Opened = withContext(Dispatchers.IO) {
        val all = entries(context, uri) { true }
        val manifest = JSONObject(String(all["manifest.json"] ?: error("not an Ova project"), Charsets.UTF_8))
        if (manifest.optString("format") != FORMAT) error("not an Ova project")
        if (manifest.optInt("version", 0) > VERSION) error("made by a newer Ova Viewer")
        val pic = manifest.getJSONObject("picture")
        val pictureName = pic.optString("name", "picture.png")
        val pictureBytes = all[pic.getString("entry")] ?: error("the picture is missing")
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(pictureBytes, 0, pictureBytes.size, bounds)
        val ow = max(1, bounds.outWidth); val oh = max(1, bounds.outHeight)
        // a working copy of at most ~2048 px, as a picture opened for painting
        val sample = generateSequence(1) { it * 2 }.first { max(ow, oh) / it <= 4096 }
        val decoded = BitmapFactory.decodeByteArray(pictureBytes, 0, pictureBytes.size,
            BitmapFactory.Options().apply { inSampleSize = sample }) ?: error("the picture can't be read")
        val scale = minOf(1f, 2048f / max(decoded.width, decoded.height))
        val picture = Bitmap.createScaledBitmap(decoded, max(1, (decoded.width * scale).roundToInt()),
            max(1, (decoded.height * scale).roundToInt()), true).copy(Bitmap.Config.ARGB_8888, true)
        val s = picture.width.toFloat() / ow            // working px per picture px
        val studio = manifest.optJSONObject("mode")?.optBoolean("studio") == true
        val layers = ArrayList<Layer>()
        var skipped = 0
        val paint = Paint(Paint.FILTER_BITMAP_FLAG)
        val list = manifest.optJSONArray("layers") ?: JSONArray()
        for (n in 0 until list.length()) {
            val e = list.getJSONObject(n)
            val bmp = Bitmap.createBitmap(picture.width, picture.height, Bitmap.Config.ARGB_8888)
            val canvas = Canvas(bmp)
            val marks = e.optJSONObject("marks") ?: JSONObject()
            val raster = e.optJSONObject("raster")
            var laid = false
            if (raster != null && raster.optBoolean("png")) {
                // the layer's own image: premultiplied pixels kept as they are (straightened here),
                // over rect (picture px) at k image px per picture px
                all[raster.optString("entry")]?.let { data ->
                    val img = BitmapFactory.decodeByteArray(data, 0, data.size,
                        BitmapFactory.Options().apply { inPremultiplied = false })
                    if (img != null) {
                        val straight = unpremultiplied(img)
                        val r = raster.getJSONArray("rect")
                        val dst = RectF((r.getDouble(0) * s).toFloat(), (r.getDouble(1) * s).toFloat(),
                            ((r.getDouble(0) + r.getDouble(2)) * s).toFloat(), ((r.getDouble(1) + r.getDouble(3)) * s).toFloat())
                        canvas.drawBitmap(straight, null, dst, paint)
                        laid = true
                    }
                }
            }
            if (!laid) {
                val images = marks.optJSONArray("drawn_images") ?: JSONArray()
                for (i in 0 until images.length()) {
                    val m = images.optJSONObject(i) ?: continue
                    val entry = m.optJSONObject("image")?.optString("entry") ?: continue
                    val data = all[entry] ?: continue
                    val img = BitmapFactory.decodeByteArray(data, 0, data.size) ?: continue
                    val c = corners(m.opt("corners")) ?: continue
                    val mx = Matrix()
                    mx.setPolyToPoly(
                        floatArrayOf(0f, 0f, img.width.toFloat(), 0f, 0f, img.height.toFloat()), 0,
                        floatArrayOf(c[0] * s, c[1] * s, c[2] * s, c[3] * s, c[4] * s, c[5] * s), 0, 3,
                    )
                    canvas.drawBitmap(img, mx, paint)
                }
                for (f in listOf("drawn_free_strokes", "drawn_fills", "drawn_free_lines", "drawn_lines", "drawn_horizontal_lines")) {
                    skipped += marks.optJSONArray(f)?.length() ?: 0
                }
            }
            layers.add(Layer(
                e.optString("name", "Layer ${n + 1}"), e.optBoolean("visible", true),
                (e.optDouble("opacity", 100.0) / 100.0).toFloat().coerceIn(0f, 1f), bmp,
                com.ovaviewer.app.paint.PaintBlend.ofDesktop(e.optString("blend", "Normal")),
                e.optBoolean("locked", false),
                impastoOf(e.optJSONObject("impasto")),
                e.optJSONObject("android_thick")?.let { t ->
                    all[t.optString("entry")]?.takeIf {
                        t.optInt("w") == picture.width && t.optInt("h") == picture.height && it.size == picture.width * picture.height
                    }
                },
            ))
        }
        val own = manifest.optJSONObject("android")
        val guides = ArrayList<com.ovaviewer.app.paint.GuideMark>()
        own?.optJSONArray("guides")?.let { arr ->
            fun pt(a: JSONArray?) = android.graphics.PointF(((a?.optDouble(0) ?: 0.0) * s).toFloat(), ((a?.optDouble(1) ?: 0.0) * s).toFloat())
            for (i in 0 until arr.length()) {
                val g = arr.optJSONObject(i) ?: continue
                val tool = runCatching { com.ovaviewer.app.paint.PaintTool.valueOf(g.optString("tool")) }.getOrNull() ?: continue
                val lasso = g.optJSONArray("lasso")
                guides.add(com.ovaviewer.app.paint.GuideMark(tool, pt(g.optJSONArray("a")), pt(g.optJSONArray("b")),
                    List(lasso?.length() ?: 0) { pt(lasso!!.optJSONArray(it)) }, g.optInt("colour", -1)))
            }
        }
        Opened(picture, pictureName, pictureBytes, studio, layers, manifest.optInt("active_layer", 0), skipped,
            guides, own?.optBoolean("guides_visible", true) ?: true, own?.optJSONObject("grids"))
    }

    /** tl, tr, bl corners (x, y each) from a mark's 'corners' (rows or a plain list). */
    private fun corners(o: Any?): FloatArray? {
        val rows = when (o) {
            is JSONObject -> o.optJSONArray("v")
            is JSONArray -> o
            else -> null
        } ?: return null
        if (rows.length() < 3) return null
        val out = FloatArray(6)
        for (i in 0 until 3) {
            val p = rows.get(i)
            val arr = when (p) {
                is JSONArray -> p
                is JSONObject -> p.optJSONArray("v")
                else -> null
            } ?: return null
            out[i * 2] = arr.getDouble(0).toFloat(); out[i * 2 + 1] = arr.getDouble(1).toFloat()
        }
        return out
    }

    /** A bitmap whose stored colours are premultiplied, read as straight: made straight again. */
    private fun unpremultiplied(img: Bitmap): Bitmap {
        val w = img.width; val h = img.height
        val px = IntArray(w * h)
        img.getPixels(px, 0, w, 0, 0, w, h)
        for (i in px.indices) {
            val c = px[i]
            val a = (c ushr 24) and 255
            if (a == 0) { px[i] = 0; continue }
            if (a == 255) continue
            fun ch(v: Int) = (v * 255 / a).coerceAtMost(255)
            px[i] = (a shl 24) or (ch((c shr 16) and 255) shl 16) or (ch((c shr 8) and 255) shl 8) or ch(c and 255)
        }
        return Bitmap.createBitmap(px, w, h, Bitmap.Config.ARGB_8888)
    }
}
