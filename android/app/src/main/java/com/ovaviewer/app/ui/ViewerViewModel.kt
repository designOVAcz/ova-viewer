package com.ovaviewer.app.ui

import kotlinx.coroutines.withContext
import android.app.Application
import android.graphics.Bitmap
import coil3.imageLoader
import coil3.request.ImageRequest
import coil3.request.SuccessResult
import coil3.request.allowHardware
import coil3.toBitmap
import com.ovaviewer.app.paint.BrushMode
import com.ovaviewer.app.paint.BrushSettings
import com.ovaviewer.app.paint.BrushTip
import com.ovaviewer.app.paint.TipLibrary
import com.ovaviewer.app.paint.takesShapeTip
import com.ovaviewer.app.paint.PaintDoc
import android.content.Intent
import android.net.Uri
import android.provider.OpenableColumns
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.ovaviewer.app.data.CubeLoader
import com.ovaviewer.app.data.CubeLut
import com.ovaviewer.app.data.FoundFile
import com.ovaviewer.app.data.GuideSel
import com.ovaviewer.app.data.Kind
import com.ovaviewer.app.data.MediaItem
import com.ovaviewer.app.data.MediaScanner
import com.ovaviewer.app.data.NaturalOrder
import com.ovaviewer.app.data.Order
import com.ovaviewer.app.data.Prefs
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch

enum class Screen { START, VIEWER, GRID, PDF, PAINT, CROP }

/** The desktop's edge-detection looks. */
enum class EdgeMode(val label: String) { WHITE_ON_BLACK("White on black"), BLACK_ON_WHITE("Black on white"), OVERLAY("Over picture") }

/** ◧ Studio: where the effects go. */
enum class StudioFx(val label: String) {
    BOTH("Both"), CANVAS("Canvas only"), PICTURE("Picture only"),
    /** the desktop's ◧✨←: the picture through the effects laid on the canvas half - a study to
     *  paint over - and the picture beside it clean; the paint itself untouched by them */
    INSTEAD("Canvas instead"),
}

/** 🎞 Grain kinds, as the desktop's noise.py: film (strongest in the midtones), even, specks. */
enum class GrainKind(val label: String) { FILM("Film"), EVEN("Even"), SPECKS("Specks") }

/** Non-destructive view effects, matching the desktop's. */
data class Effects(
    val grayscale: Boolean = false,
    val contrast: Float = 1f,
    val brightness: Float = 0f,   // -1..1, a gamma curve
    val valueLevels: Int = 0,     // < 2 = off, otherwise number of grey tones (2..10)
    // ◑ true values (the desktop's default): bands of even CIE L*, shown as the palette's value
    // greys; off: the old luma bands (Rec. 709 on the stored RGB, even greys)
    val trueValues: Boolean = true,
    val lutStrength: Float = 1f,  // how much of the loaded LUT is mixed in
    // 🎞 Grain (the desktop's Noise effect), last of all
    val grain: Float = 0f,        // amount 0..1 (0 = off)
    val grainSize: Int = 1,       // screen px
    val grainColour: Float = 0f,  // 0 grey .. 1 every channel its own
    val grainKind: GrainKind = GrainKind.FILM,
    val grainSeed: Int = 0,       // 🎲 a new grain
    // 🦚 Iridescence (the desktop's): the hue turned by Shift, by tone (Tones) and by the form's
    // facing (Form); Vivid adds colour, greys shimmer too; the values stay
    val iris: Boolean = false,
    val irisShift: Float = 60f,   // degrees
    val irisTones: Float = 0.35f,
    val irisForm: Float = 0.25f,
    val irisVivid: Float = 0.15f,
    val irisOpacity: Float = 1f,
    // 🍭 Color rules (the desktop's): each colour family to its own replacement, values kept
    val rules: Boolean = false,
    val rulesFamilies: Int = 6,
    val rulesHarmony: com.ovaviewer.app.data.Harmony = com.ovaviewer.app.data.Harmony.FREE,
    val rulesVariant: Int = 0,     // 0 = the rules as they are; 1..99 another palette (🎲)
    val rulesTurn: Float = 0f,     // degrees
    val rulesContrast: Float = 0.5f,
    val rulesChroma: Float = 0.55f,
    val rulesKeep: Float = 0.25f,
    val rulesBands: Int = 0,       // L* in this many cels (0 = kept)
    val rulesLines: Boolean = false,
    val rulesOpacity: Float = 1f,
    // numbers on the areas (◑ values / colour groups / 🍭 families), as the desktop's Numbers
    val numbers: Boolean = false,
    // the whole stack off for a moment, every setting kept (the panel's "Effects on" switch)
    val off: Boolean = false,
    // ◧ Studio: what the effects go over - the canvas and the picture, the canvas alone (the
    // reference stays clean), or the picture alone (the canvas as painted)
    val studioTarget: StudioFx = StudioFx.BOTH,
    // Edge detection (plane changes)
    val edges: Boolean = false,
    val edgeSensitivity: Int = 50,
    val edgeMode: EdgeMode = EdgeMode.WHITE_ON_BLACK,
    val edgeOpacity: Float = 1f,
    // Colour groups: the picture reduced to its own N colours
    val groups: Boolean = false,
    val groupCount: Int = 8,
    val groupField: Int = 0,      // pre-smoothing, merges small regions into fields
    val groupOpacity: Float = 1f,
) {
    /** Any effect besides the LUT. */
    val active: Boolean get() = grayscale || contrast != 1f || brightness != 0f || valueLevels >= 2 || edges || groups ||
        grain > 0f || iris || rules
}

class ViewerViewModel(app: Application) : AndroidViewModel(app) {
    private val prefs = Prefs(app)
    private val resolver = app.contentResolver

    var screen by mutableStateOf(Screen.START)
    var folders by mutableStateOf<List<Uri>>(emptyList())
        private set
    var items by mutableStateOf<List<MediaItem>>(emptyList())
        private set
    var index by mutableIntStateOf(0)
    var loading by mutableStateOf(false)
        private set
    var error by mutableStateOf<String?>(null)
        private set

    /** Opened from another app with one file ("Open with"): Back leaves the app. */
    var singleMode by mutableStateOf(false)
        private set

    var order by mutableStateOf(prefs.order)
        private set
    var recursive by mutableStateOf(prefs.recursive)
        private set
    var kinds by mutableStateOf(prefs.kinds)
        private set
    var intervalSec by mutableFloatStateOf(prefs.intervalSec)
        private set
    var gridColumns by mutableIntStateOf(prefs.gridColumns)
        private set

    var slideshow by mutableStateOf(false)
    var effects by mutableStateOf(Effects(lutStrength = prefs.lutStrength))
        private set
    var quarterTurns by mutableIntStateOf(0)
    var flipped by mutableStateOf(false)

    // Guides (composition grids)
    var guidesOn by mutableStateOf(false)
    var guides by mutableStateOf(prefs.guides)
        private set
    var guideOpacity by mutableFloatStateOf(prefs.guideOpacity)
        private set
    /** ▦ The guide lines' thickness (device px) and one colour for all (0: each its own). Kept. */
    var guideWidth by mutableFloatStateOf(prefs.guideWidth)
        private set
    var guideColour by mutableStateOf(prefs.guideColour)
        private set
    val guideStyle: GuideStyle get() = GuideStyle(guideWidth, guideColour)

    /** The picture's name and the info under it at the top (off: only the buttons). Kept. */
    var showInfo by mutableStateOf(prefs.showInfo)
        private set

    fun toggleInfo(on: Boolean) { showInfo = on; prefs.showInfo = on }

    /** Pick: on until tapped again (true), or one colour then painting again - kept. */
    var pickStays by mutableStateOf(prefs.pickStays)
        private set
    fun changePickStays(on: Boolean) { pickStays = on; prefs.pickStays = on }

    /** ▦ The colour box's grid of steps (the desktop's), its step and ◐ grey view - kept. */
    var pickerGrid by mutableStateOf(prefs.pickerGrid)
        private set
    var pickerStep by mutableIntStateOf(prefs.pickerStep)
        private set
    var pickerGrey by mutableStateOf(prefs.pickerGrey)
        private set
    fun changePickerGrid(on: Boolean) { pickerGrid = on; prefs.pickerGrid = on }
    fun changePickerStep(k: Int) { pickerStep = k; prefs.pickerStep = k }
    fun changePickerGrey(on: Boolean) { pickerGrey = on; prefs.pickerGrey = on }

    /** ♪ Where each song was left (ms), to go on from there - for this session, as the desktop's list. */
    val songPos = HashMap<Uri, Long>()

    /** ⏳ The slideshow's time line and readout (the desktop's ⏳), kept for next time. */
    var timeLine by mutableStateOf(prefs.slideshowTimeLine)
        private set

    fun toggleTimeLine(on: Boolean) { timeLine = on; prefs.slideshowTimeLine = on }

    // LUTs
    var lutFolder by mutableStateOf<Uri?>(null)
        private set
    var lutFiles by mutableStateOf<List<FoundFile>>(emptyList())
        private set
    var lut by mutableStateOf<CubeLut?>(null)
        private set
    var lutLoading by mutableStateOf(false)
        private set

    /** The PDF open in the reader. */
    var pdfItem by mutableStateOf<MediaItem?>(null)
        private set

    // -- Painting
    /** Paintings made this session, by picture (the last few kept in memory). */
    var paintDocs by mutableStateOf<Map<Uri, PaintDoc>>(emptyMap())
        private set
    var paintDoc by mutableStateOf<PaintDoc?>(null)
        private set
    var paintLoading by mutableStateOf(false)
        private set
    // the defaults the desktop has (assets/brushes.json, see BrushDefs); the phone's own where it draws differently
    var brush by mutableStateOf(com.ovaviewer.app.paint.BrushDefs.defaultBrush(getApplication()).copy(penTop = prefs.penTop.coerceIn(0.3f, 1f)))
    /** ✍ The pen's "full pressure at": the brush in hand takes it, and it is kept for the next start. */
    fun setPenTop(top: Float) {
        val t = top.coerceIn(0.3f, 1f)
        prefs.penTop = t
        brush = brush.copy(penTop = t)
    }
    var brushColour by mutableIntStateOf(0xFF2E2A27.toInt())
        private set
    // each kind of brush (mode and tip) keeps its own size, opacity and strength (as the desktop's tips)
    private val brushKept = HashMap<String, FloatArray>()
    /** [to] is about to replace [brush]: when it is another kind, with what that kind had last. */
    fun brushSwitched(to: com.ovaviewer.app.paint.BrushSettings): com.ovaviewer.app.paint.BrushSettings {
        val from = brush
        val a = "${from.mode}|${from.tip}"; val b = "${to.mode}|${to.tip}"
        if (a == b) return to
        brushKept[a] = floatArrayOf(from.size, from.opacity, from.strength)
        val k = brushKept[b] ?: return to
        return to.copy(size = k[0], opacity = k[1], strength = k[2])
    }
    var recentColours by mutableStateOf(listOf<Int>())
        private set
    /** The painting open is a sketch (its own canvas, not over a picture): Back goes to the start. */
    var sketchOpen by mutableStateOf(false)
        private set
    /** The last sketch, to carry on with. */
    var lastSketch by mutableStateOf<PaintDoc?>(null)
        private set
    /** Brush (freehand), line or a shape; with fill (shapes) and 15° / square snapping. */
    var paintTool by mutableStateOf(com.ovaviewer.app.paint.PaintTool.FREEHAND)
    var shapeFill by mutableStateOf(false)
    var shapeSnap by mutableStateOf(false)
    /** Lines and shapes are guides (1 px, over the paint, not saved) instead of paint. */
    var shapeGuide by mutableStateOf(false)
    /** The texture tips in the library (files/brushes), in natural order. */
    var tipFiles by mutableStateOf<List<java.io.File>>(emptyList())
        private set
    /** Hides every paint layer (the picture alone), in the viewer and while painting. */
    var paintHidden by mutableStateOf(false)
    /** A short note for the user (saved, couldn't open…), shown once. */
    var message by mutableStateOf<String?>(null)

    /** After this scan, go straight to the pictures (app start with folders, a folder picked). */
    private var openWhenScanned = true

    /** Where the paint bar was dragged to (kept while the app runs). */
    var paintBarOffset by mutableStateOf(androidx.compose.ui.geometry.Offset.Zero)

    var recentFolders by mutableStateOf<List<Uri>>(emptyList())
        private set
    var recentProjects by mutableStateOf<List<Pair<Uri, String>>>(emptyList())
        private set
    private var scanned: List<MediaItem> = emptyList()
    private val RECENT_FOLDERS = 8
    private val RECENT_PROJECTS = 10
    private var scanJob: Job? = null

    init {
        com.ovaviewer.app.paint.RealPaint.init(app)      // 🧴 drying, paint load, the canvas (kept between runs)
        // Keep only folders whose access the system still grants.
        val granted = resolver.persistedUriPermissions.filter { it.isReadPermission }.map { it.uri }.toSet()
        folders = prefs.folders.filter { it in granted }
        recentFolders = prefs.recentFolders.filter { it in granted }
        recentProjects = prefs.recentProjects
        if (folders.isNotEmpty()) rescan()
        refreshTips()
        prefs.lutFolder?.takeIf { it in granted }?.let { folder ->
            lutFolder = folder
            viewModelScope.launch {
                lutFiles = runCatching { MediaScanner.scanFiles(getApplication(), folder, ".cube") }.getOrDefault(emptyList())
                prefs.lutUri?.let { saved -> lutFiles.firstOrNull { it.uri == saved }?.let { selectLut(it) } }
            }
        }
    }

    // -- folders ------------------------------------------------------------------

    fun addFolder(uri: Uri, replace: Boolean) {
        openWhenScanned = true
        runCatching { resolver.takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION) }
        val gone = if (replace) folders.filter { it != uri } else emptyList()
        folders = if (replace) listOf(uri) else (folders + uri).distinct()
        prefs.folders = folders
        rememberFolder(uri)
        gone.forEach(::releaseFolder)
        rescan()
    }

    fun removeFolder(uri: Uri) {
        folders = folders - uri
        prefs.folders = folders
        releaseFolder(uri)
        rescan()
    }

    /** Access to [uri] given back - unless it is still open, the LUT folder, or among the recent ones (opened again with a tap). */
    private fun releaseFolder(uri: Uri) {
        if (uri in folders || uri == lutFolder || uri in recentFolders) return
        runCatching { resolver.releasePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION) }
    }

    // -- recent folders and projects (the start screen's list, as the desktop's) --------------

    private fun rememberFolder(uri: Uri) {
        val all = listOf(uri) + recentFolders.filter { it != uri }
        recentFolders = all.take(RECENT_FOLDERS)
        prefs.recentFolders = recentFolders
        all.drop(RECENT_FOLDERS).forEach(::releaseFolder)
    }

    private fun rememberProject(uri: Uri, name: String) {
        recentProjects = (listOf(uri to name) + recentProjects.filter { it.first != uri }).take(RECENT_PROJECTS)
        prefs.recentProjects = recentProjects
    }

    /** 💼 A project from the Recent list opened (one no longer there: said so, and off the list). */
    fun openRecentProject(uri: Uri, name: String) = openProject(MediaItem(uri, name, 0L, Kind.PROJECT))

    fun forgetRecentProject(uri: Uri) {
        recentProjects = recentProjects.filter { it.first != uri }
        prefs.recentProjects = recentProjects
    }

    fun forgetRecentFolder(uri: Uri) {
        recentFolders = recentFolders - uri
        prefs.recentFolders = recentFolders
        releaseFolder(uri)
    }

    fun rescan() {
        scanJob?.cancel()
        singleMode = false
        if (folders.isEmpty()) {
            scanned = emptyList(); items = emptyList(); index = 0; loading = false
            return
        }
        loading = true
        error = null
        scanJob = viewModelScope.launch {
            val found = ArrayList<MediaItem>()
            for (folder in folders) {
                try {
                    found += MediaScanner.scan(getApplication(), folder, recursive)
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    error = "Can't read ${MediaScanner.folderLabel(folder)}: ${e.message}"
                }
            }
            scanned = found.distinctBy { it.uri }
            applyOrder()
            loading = false
            if (openWhenScanned && items.isNotEmpty() && screen == Screen.START) screen = Screen.VIEWER
            openWhenScanned = false
        }
    }

    private fun applyOrder() {
        val current = items.getOrNull(index)?.uri
        val shown = scanned.filter { it.kind in kinds }
        items = when (order) {
            Order.RANDOM -> shown.shuffled()
            // human order, by the path in the folder: chapter 2 before 10, page 1, 2, 3 … 10, 11
            Order.NAME -> shown.sortedWith(compareBy(NaturalOrder) { NaturalOrder.keyOf(it) })
            Order.NEWEST -> shown.sortedByDescending { it.modified }
        }
        index = if (order == Order.RANDOM) 0 else items.indexOfFirst { it.uri == current }.coerceAtLeast(0)
    }

    fun changeOrder(o: Order) {
        order = o
        prefs.order = o
        applyOrder()
    }

    /** New random order (switches to random if it wasn't). */
    fun reshuffle() {
        if (order != Order.RANDOM) {
            order = Order.RANDOM
            prefs.order = Order.RANDOM
        }
        applyOrder()
    }

    fun changeRecursive(on: Boolean) {
        recursive = on
        prefs.recursive = on
        rescan()
    }

    /** Shows or hides a kind of file; at least one kind stays on. */
    fun toggleKind(k: Kind) {
        val next = if (k in kinds) kinds - k else kinds + k
        if (next.isEmpty()) return
        kinds = next
        prefs.kinds = next
        applyOrder()
    }

    fun countOf(k: Kind): Int = scanned.count { it.kind == k }

    fun changeInterval(sec: Float) {
        intervalSec = sec
        prefs.intervalSec = sec
    }

    fun changeColumns(delta: Int) {
        gridColumns = (gridColumns + delta).coerceIn(1, 10)
        prefs.gridColumns = gridColumns
    }

    fun openSingle(uri: Uri) {
        scanJob?.cancel()
        loading = false
        val mime = runCatching { resolver.getType(uri) }.getOrNull() ?: ""
        val name = runCatching {
            resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
                if (c.moveToFirst()) c.getString(0) else null
            }
        }.getOrNull() ?: uri.lastPathSegment ?: "File"
        val item = MediaItem(uri, name, 0L, MediaScanner.kindOf(name, mime) ?: Kind.IMAGE)
        scanned = listOf(item)
        items = scanned
        index = 0
        singleMode = true
        if (item.kind == Kind.PDF) openPdf(item) else screen = Screen.VIEWER
    }

    fun openPdf(item: MediaItem) {
        pdfItem = item
        slideshow = false
        screen = Screen.PDF
    }

    fun rotate() {
        quarterTurns = (quarterTurns + 1) % 4
    }

    // -- effects --------------------------------------------------------------------

    fun changeEffects(e: Effects) {
        if (e.lutStrength != effects.lutStrength) prefs.lutStrength = e.lutStrength
        effects = e
    }

    fun resetEffects() {
        effects = Effects(lutStrength = effects.lutStrength)
        selectLut(null)
    }

    fun chooseLutFolder(uri: Uri) {
        runCatching { resolver.takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION) }
        lutFolder?.takeIf { it != uri && it !in folders }?.let(::releaseFolder)
        lutFolder = uri
        prefs.lutFolder = uri
        viewModelScope.launch {
            lutLoading = true
            lutFiles = runCatching { MediaScanner.scanFiles(getApplication(), uri, ".cube") }
                .onFailure { error = "Can't read the LUT folder: ${it.message}" }
                .getOrDefault(emptyList())
            lutLoading = false
        }
    }

    fun selectLut(file: FoundFile?) {
        if (file == null) {
            lut = null
            prefs.lutUri = null
            return
        }
        viewModelScope.launch {
            lutLoading = true
            try {
                lut = CubeLoader.load(getApplication(), file.uri, file.name)
                prefs.lutUri = file.uri
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                error = "LUT ${file.name}: ${e.message}"
            } finally {
                lutLoading = false
            }
        }
    }

    // -- guides ---------------------------------------------------------------------

    fun toggleGuidesOn() {
        if (!guidesOn && guides.isEmpty()) storeGuides(listOf(GuideSel("thirds")))
        guidesOn = !guidesOn
    }

    /** Adds or removes a grid; several can be laid on at once. */
    fun toggleGuide(key: String) {
        val next = if (guides.any { it.key == key }) guides.filter { it.key != key } else guides + GuideSel(key)
        storeGuides(next)
        guidesOn = next.isNotEmpty()
    }

    /** Turns an asymmetric grid (spiral, triangles…) to its next orientation. */
    fun turnGuide(key: String) {
        val n = CompGrids.byKey[key]?.orientations ?: 1
        if (n < 2) return
        // 4 orientations: every combination of the two mirrors. 2: mirror left-right, except
        // 3-point perspective, which flips top-bottom (looking down -> looking up).
        fun next(o: Int) = when {
            key == "persp3" -> if (o == 0) 2 else 0
            n == 2 -> (o + 1) % 2
            else -> (o + 1) % 4
        }
        storeGuides(guides.map { if (it.key == key) it.copy(orient = next(it.orient)) else it })
    }

    fun changeGuideOpacity(v: Float) {
        guideOpacity = v
        prefs.guideOpacity = v
    }

    fun changeGuideWidth(v: Float) {
        guideWidth = v
        prefs.guideWidth = v
    }

    /** One colour (ARGB) for all the guide lines; 0: each grid its own. */
    fun changeGuideColour(argb: Int) {
        guideColour = argb
        prefs.guideColour = argb
    }

    private fun storeGuides(g: List<GuideSel>) {
        guides = g
        prefs.guides = g
    }

    // -- painting -------------------------------------------------------------------

    /** Opens the painting over [item] (a new one with one empty layer, or the one made before). */
    fun startPaint(item: MediaItem) {
        if (item.kind != Kind.IMAGE || paintLoading) return
        slideshow = false
        sketchOpen = false
        cameFrom()
        paintDocs[item.uri]?.let { paintDoc = if (studio) studioFor(it) else it; screen = Screen.PAINT; return }
        viewModelScope.launch {
            paintLoading = true
            try {
                val app = getApplication<Application>()
                // A working copy of at most ~2048 px: sharp on the phone, light on memory.
                val request = ImageRequest.Builder(app).data(item.uri).size(2048, 2048).allowHardware(false).build()
                val result = app.imageLoader.execute(request) as? SuccessResult ?: error("can't open the picture")
                val src = result.image.toBitmap().let {
                    if (it.config == Bitmap.Config.ARGB_8888 && it.isMutable) it else it.copy(Bitmap.Config.ARGB_8888, true)
                }
                val doc = PaintDoc(item.uri, item.name, src)
                keepDoc(doc)
                paintDoc = if (studio) studioFor(doc) else doc
                screen = Screen.PAINT
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                message = "Can't paint on this picture: " + e.message
            } finally {
                paintLoading = false
            }
        }
    }

    /**
     * 💼 Opens the Ova project [item] for painting: its picture and layers (the desktop's or one
     * saved here), in ◧ Studio when it was made there.
     */
    fun openProject(item: MediaItem) {
        if (item.kind != Kind.PROJECT || paintLoading) return
        slideshow = false
        sketchOpen = false
        cameFrom()
        // 💼 left with Back (or the app's back arrow) and opened again: the painting as it was
        // left, not the file read again - that threw away everything since the last save, and
        // there was no way back to it
        projectsOpen[item.uri]?.takeIf { it in paintDocs.values }?.let { doc ->
            studio = doc.isStudio
            paintDoc = doc
            screen = Screen.PAINT
            message = "💼 ${item.name}: back as you left it"
            return
        }
        viewModelScope.launch {
            paintLoading = true
            try {
                val opened = com.ovaviewer.app.data.OvaProject.open(getApplication(), item.uri)
                val pictureDoc = PaintDoc(item.uri, opened.pictureName, opened.picture)
                pictureDoc.pictureBytes = opened.pictureBytes
                val target = if (opened.studio) {
                    val canvas = Bitmap.createBitmap(pictureDoc.width, pictureDoc.height, Bitmap.Config.ARGB_8888)
                    canvas.eraseColor(com.ovaviewer.app.paint.RealPaint.canvasColour)
                    PaintDoc(Uri.parse("ova-studio://study?of=" + Uri.encode(item.uri.toString())),
                        "Study of " + opened.pictureName.substringBeforeLast('.') + ".png", canvas,
                        reference = pictureDoc.source, base = pictureDoc)
                } else pictureDoc
                // its layers in place of the empty one a painting starts with
                opened.layers.forEach { l ->
                    val layer = target.addLayerFrom(l.bitmap, l.name)
                    layer.visible = l.visible
                    layer.opacity = l.opacity
                    layer.blend = l.blend
                    layer.locked = l.locked
                    l.impasto?.let { layer.setLook(it); layer.impasto = true }      // ⛰
                    l.thick?.takeIf { it.size == layer.bitmap.width * layer.bitmap.height }?.let { bytes ->
                        layer.thick = com.ovaviewer.app.paint.ThickMap(layer.bitmap.width, layer.bitmap.height)
                            .also { System.arraycopy(bytes, 0, it.v, 0, bytes.size) }
                    }
                }
                // its guide lines, and the composition grids as they were when it was saved
                target.guideMarks.addAll(opened.guides)
                target.guideMarksVisible = opened.guidesVisible
                opened.grids?.let { g ->
                    val list = g.optJSONArray("list")
                    if (list != null) {
                        guides = List(list.length()) { i ->
                            val t = list.optString(i)
                            com.ovaviewer.app.data.GuideSel(t.substringBefore(':'), t.substringAfter(':', "0").toIntOrNull() ?: 0)
                        }
                        prefs.guides = guides
                    }
                    guideOpacity = g.optDouble("opacity", guideOpacity.toDouble()).toFloat().coerceIn(0f, 1f)
                    prefs.guideOpacity = guideOpacity
                    // (the lines' thickness and colour; an older project's "thick" was 2 px)
                    changeGuideWidth(g.optDouble("width", if (g.optBoolean("thick", false)) 2.0 else guideWidth.toDouble())
                        .toFloat().coerceIn(1f, 10f))
                    if (g.has("colour")) changeGuideColour(g.optInt("colour", 0))
                    guidesOn = g.optBoolean("on", guidesOn)
                }
                if (opened.layers.isNotEmpty()) target.removeLayer(0)
                target.active = opened.active.coerceIn(0, target.layers.lastIndex)
                keepDoc(pictureDoc)
                if (opened.studio) { keepDoc(target); studio = true }
                projectsOpen[item.uri] = target
                paintDoc = target
                screen = Screen.PAINT
                if (!isRescue(item.uri)) rememberProject(item.uri, item.name)
                message = "💼 ${item.name}: ${opened.layers.size} layer(s)" +
                    if (opened.skipped > 0) " - ${opened.skipped} desktop brush mark(s) without a saved layer image left out" else ""
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                message = "Can't open the project: " + e.message
                // (a recent one that is gone, or whose folder's access was given back: off the list)
                if (recentProjects.any { it.first == item.uri } && scanned.none { it.uri == item.uri }) forgetRecentProject(item.uri)
            } finally {
                paintLoading = false
            }
        }
    }

    /** 💼 The painting on screen saved as an Ova project (opens on the desktop with its layers). */
    fun saveProject() {
        val doc = paintDoc ?: return
        doc.applyTransform()
        viewModelScope.launch {
            message = runCatching {
                // (with the composition grids as set now: which, how strong, on or off)
                val path = com.ovaviewer.app.data.OvaProject.save(getApplication(), doc, gridsJson())
                com.ovaviewer.app.data.OvaProject.lastSaved?.let {
                    rememberProject(it, path.substringAfterLast('/'))
                    projectsOpen[it] = doc
                }
                "💼 Saved: $path"
            }.getOrElse { "Can't save the project: " + it.message }
        }
    }

    /** The composition grids as set now (which, how strong, on or off), kept with a project. */
    private fun gridsJson(): org.json.JSONObject =
        org.json.JSONObject().put("on", guidesOn).put("opacity", guideOpacity.toDouble()).put("thick", guideWidth >= 2f)
            .put("width", guideWidth.toDouble()).put("colour", guideColour)
            .put("list", org.json.JSONArray().also { a -> guides.forEach { a.put("${it.key}:${it.orient}") } })

    // -- 🛟 the safety copy of the work in hand ------------------------------------------
    //
    // The painting being worked on lives in memory; Android ends an app in the background when
    // it likes (another app opened, memory short), and everything since the last Save was gone.
    // So it is also kept as a project in the app's own storage - one, always the latest work: when
    // the paint screen is left, when the app goes to the background, and every minute while
    // painting (only when something changed). The start screen's ✎ opens it again when the
    // painting is no longer in memory.

    private val rescueFile = java.io.File(app.filesDir, "rescue/work.ova")
    private val rescueInfo = java.io.File(app.filesDir, "rescue/work.json")

    /** When the safety copy was made (ms), 0: there is none. */
    var rescuedAt by mutableStateOf(if (rescueFile.exists()) rescueFile.lastModified() else 0L)
        private set
    private var rescuedDoc: PaintDoc? = null
    private var rescuedVersion = -1
    private var rescuing = false

    private fun isRescue(uri: Uri) = uri.scheme == "file" && uri.path == rescueFile.path

    /** The painting in hand (or the one just left) kept as the safety copy, if it changed since. */
    fun rescue() {
        val doc = paintDoc ?: lastPainted ?: return
        if (rescuing || (doc === rescuedDoc && doc.version == rescuedVersion)) return
        rescuing = true
        val version = doc.version
        val grids = gridsJson()
        viewModelScope.launch {
            try {
                com.ovaviewer.app.data.OvaProject.saveRescue(getApplication(), doc, grids, rescueFile)
                withContext(kotlinx.coroutines.Dispatchers.IO) {
                    rescueInfo.writeText(org.json.JSONObject().put("name", (doc.base ?: doc).name.substringBeforeLast('.') + ".ova")
                        .put("time", System.currentTimeMillis()).toString())
                }
                rescuedDoc = doc
                rescuedVersion = version
                rescuedAt = System.currentTimeMillis()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                android.util.Log.w("Ova", "the safety copy was not made: $e")
            } finally {
                rescuing = false
            }
        }
    }

    private fun keepDoc(doc: PaintDoc) {
        val kept = LinkedHashMap(paintDocs)
        while (kept.size >= 6) kept.remove(kept.keys.first())
        kept[doc.uri] = doc
        paintDocs = kept
    }

    /**
     * ◧ Studio, as the desktop's: a blank canvas in the canvas blue-grey, the picture's size,
     * beside the picture - paint what you see. Stays on from picture to picture.
     */
    var studio by mutableStateOf(false)
        private set

    /** Studio: the picture shown beside the study; off gives the study the whole screen. */
    var studioRefShown by mutableStateOf(true)

    fun toggleStudio() {
        val d = paintDoc ?: return
        if (d.isStudio) {
            studio = false
            d.base?.let { paintDoc = it }
            return
        }
        if (d.isSketch) { message = "Studio paints from a picture: open one and Paint"; return }
        studio = true
        paintDoc = studioFor(d)
    }

    /** The Studio canvas for the painting [d] (made once, kept like the paintings). */
    private fun studioFor(d: PaintDoc): PaintDoc {
        val key = Uri.parse("ova-studio://study?of=" + Uri.encode(d.uri.toString()))
        paintDocs[key]?.let { return it }
        val canvas = Bitmap.createBitmap(d.width, d.height, Bitmap.Config.ARGB_8888)
        canvas.eraseColor(com.ovaviewer.app.paint.RealPaint.canvasColour)
        val doc = PaintDoc(key, "Study of " + d.name.substringBeforeLast('.') + ".png", canvas, reference = d.source, base = d)
        keepDoc(doc)
        return doc
    }

    // -- ✂ crop ----------------------------------------------------------------------

    /** The picture being cropped (the crop screen). */
    var cropItem by mutableStateOf<MediaItem?>(null)
        private set

    fun startCrop(item: MediaItem) {
        if (item.kind != Kind.IMAGE) return
        slideshow = false
        cropItem = item
        screen = Screen.CROP
    }

    /**
     * What is inside [frame] (fractions of the picture as shown, turned as its EXIF says) saved
     * at full size as a new picture in Pictures/Ova Viewer: PNG stays PNG, the rest JPEG 95.
     */
    fun saveCrop(item: MediaItem, frame: androidx.compose.ui.geometry.Rect) {
        val app = getApplication<Application>()
        viewModelScope.launch {
            message = runCatching {
                withContext(kotlinx.coroutines.Dispatchers.IO) {
                    val png = item.name.endsWith(".png", true) || item.name.endsWith(".webp", true)
                    val src = android.graphics.ImageDecoder.createSource(app.contentResolver, item.uri)
                    val bmp = android.graphics.ImageDecoder.decodeBitmap(src) { dec, info, _ ->
                        val w = info.size.width; val h = info.size.height
                        dec.allocator = android.graphics.ImageDecoder.ALLOCATOR_SOFTWARE
                        // a very big picture: at most ~64 Mpx decoded, the crop taken from that
                        val scale = kotlin.math.min(1.0, kotlin.math.sqrt(64e6 / (w.toDouble() * h)))
                        val tw = (w * scale).toInt().coerceAtLeast(1); val th = (h * scale).toInt().coerceAtLeast(1)
                        if (scale < 1.0) dec.setTargetSize(tw, th)
                        dec.crop = android.graphics.Rect(
                            (frame.left * tw).toInt().coerceIn(0, tw - 1), (frame.top * th).toInt().coerceIn(0, th - 1),
                            (frame.right * tw).toInt().coerceIn(1, tw), (frame.bottom * th).toInt().coerceIn(1, th),
                        )
                    }
                    val base = item.name.substringBeforeLast('.')
                    val fileName = "${base}_crop_${System.currentTimeMillis() / 1000}." + if (png) "png" else "jpg"
                    val resolver = app.contentResolver
                    val values = android.content.ContentValues().apply {
                        put(android.provider.MediaStore.Images.Media.DISPLAY_NAME, fileName)
                        put(android.provider.MediaStore.Images.Media.MIME_TYPE, if (png) "image/png" else "image/jpeg")
                        put(android.provider.MediaStore.Images.Media.RELATIVE_PATH, "Pictures/Ova Viewer")
                        put(android.provider.MediaStore.Images.Media.IS_PENDING, 1)
                    }
                    val uri = resolver.insert(android.provider.MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values)
                        ?: error("can't create the file")
                    resolver.openOutputStream(uri)?.use {
                        bmp.compress(if (png) Bitmap.CompressFormat.PNG else Bitmap.CompressFormat.JPEG, if (png) 100 else 95, it)
                    } ?: error("can't write the file")
                    values.clear()
                    values.put(android.provider.MediaStore.Images.Media.IS_PENDING, 0)
                    resolver.update(uri, values, null, null)
                    val size = "${bmp.width} × ${bmp.height}"
                    bmp.recycle()
                    "Cropped ($size): Pictures/Ova Viewer/$fileName"
                }
            }.getOrElse { "Can't crop: " + it.message }
        }
    }

    /** Sets the brush colour while it is being adjusted (not yet a recent colour). */
    fun setColour(argb: Int) {
        brushColour = argb or (0xFF shl 24)
    }

    /**
     * A new sketch: a blank canvas in the desktop's blue-grey (#96A0AF, _CANVAS_FILL - lighter
     * than mid grey and cool, so warm and neutral greys stand apart from it), shaped like the
     * screen, 2048 px on its long side.
     */
    fun newSketch(screenW: Int, screenH: Int) {
        val long = 2048
        val (w, h) = if (screenH >= screenW) (long * screenW / screenH.coerceAtLeast(1)) to long
        else long to (long * screenH / screenW.coerceAtLeast(1))
        val canvas = Bitmap.createBitmap(w.coerceAtLeast(256), h.coerceAtLeast(256), Bitmap.Config.ARGB_8888)
        canvas.eraseColor(com.ovaviewer.app.paint.RealPaint.canvasColour)
        val stamp = java.text.SimpleDateFormat("yyyyMMdd_HHmm", java.util.Locale.US).format(java.util.Date())
        val doc = PaintDoc(Uri.parse("ova-sketch://$stamp"), "Sketch_$stamp.png", canvas)
        lastSketch = doc
        openSketch(doc)
    }

    fun openSketch(doc: PaintDoc) {
        slideshow = false
        cameFrom()
        sketchOpen = true
        paintDoc = doc
        screen = Screen.PAINT
    }

    fun leavePaint() {
        // (kept: the start screen's ✎ and opening it again bring it back as it is)
        lastPainted = paintDoc
        rescue()            // 🛟 (and on disk, should the app be ended in the background)
        screen = if (sketchOpen) Screen.START else paintFrom
        if (screen == Screen.START && !sketchOpen) message = "Your painting is kept: ✎ at the top brings it back"
        sketchOpen = false
    }

    /** ✎ Back to the painting left last (a sketch, a picture's, a project's), as it was left. */
    fun continuePainting() {
        val doc = lastPainted ?: lastSketch ?: run {
            // 🛟 not in memory any more (the app was ended): the safety copy
            if (rescuedAt <= 0L || !rescueFile.exists()) return
            val name = runCatching { org.json.JSONObject(rescueInfo.readText()).optString("name") }.getOrNull()
                ?.takeIf { it.isNotBlank() } ?: "last painting.ova"
            openProject(MediaItem(Uri.fromFile(rescueFile), name, 0L, Kind.PROJECT))
            message = "🛟 $name: your last work, as kept " +
                java.text.SimpleDateFormat("d MMM HH:mm", java.util.Locale.getDefault()).format(java.util.Date(rescuedAt))
            return
        }
        if (doc.isSketch) { openSketch(doc); return }
        slideshow = false
        cameFrom()
        sketchOpen = false
        studio = doc.isStudio
        paintDoc = doc
        screen = Screen.PAINT
    }

    /** The painting left last with Back (or the back arrow): the start screen's ✎ opens it again. */
    var lastPainted by mutableStateOf<PaintDoc?>(null)
        private set

    /** Where the painting was opened from (the viewer, or the start screen's Recent list): Back goes there. */
    private var paintFrom = Screen.VIEWER

    private fun cameFrom() {
        if (screen != Screen.PAINT) paintFrom = if (screen == Screen.START) Screen.START else Screen.VIEWER
    }

    /** 💼 The painting each project file was opened as (or saved from) this session: opened again, that. */
    private val projectsOpen = HashMap<Uri, PaintDoc>()

    // -- the texture library -----------------------------------------------------------

    fun refreshTips() {
        tipFiles = TipLibrary.list(getApplication())
    }

    /** Paints with [file]'s texture (erasing stays erasing). */
    /** ⭐ The feature may be used; else the user is told it is in the paid app (see Tier). */
    fun allow(f: com.ovaviewer.app.Feature): Boolean {
        if (com.ovaviewer.app.Tier.has(f)) return true
        message = com.ovaviewer.app.Tier.locked(f)
        return false
    }

    fun selectTip(file: java.io.File) {
        if (!allow(com.ovaviewer.app.Feature.TEXTURE_TIPS)) return
        val b = brush
        brush = when {
            // 💧👆🌊🧊🌫⚡ an effect brush keeps what it does, shaped by the tip (see ShapeTip)
            b.takesShapeTip -> b.copy(texture = file.path, shaped = true)
            // 🌀 Mix: Texture mix (the tip stamped in the colour mixed from under it)
            b.mode == BrushMode.BLEND -> b.copy(tip = BrushTip.TEXTURE, texture = file.path)
            else -> b.copy(tip = BrushTip.TEXTURE, mode = if (b.mode == BrushMode.ERASE) BrushMode.ERASE else BrushMode.PAINT,
                           texture = file.path)
        }
        paintTool = com.ovaviewer.app.paint.PaintTool.FREEHAND   // a brush chosen: freehand again
    }

    /** The next / previous texture in the library. */
    fun stepTip(delta: Int) {
        val all = tipFiles
        if (all.isEmpty()) return
        val i = all.indexOfFirst { it.path == brush.texture }
        selectTip(all[if (i < 0) 0 else (i + delta).mod(all.size)])
    }

    fun addTips(uris: List<Uri>) {
        if (uris.isEmpty()) return
        viewModelScope.launch {
            val n = TipLibrary.import(getApplication(), uris)
            refreshTips()
            message = "Added $n texture" + (if (n == 1) "" else "s")
        }
    }

    fun addTipFolder(tree: Uri) {
        viewModelScope.launch {
            val n = TipLibrary.importFolder(getApplication(), tree)
            refreshTips()
            message = "Added $n texture" + (if (n == 1) "" else "s")
        }
    }

    fun removeTip(file: java.io.File) {
        TipLibrary.remove(file)
        if (brush.texture == file.path) brush = brush.copy(texture = null, tip = BrushTip.ROUND)
        refreshTips()
    }


    /**
     * 🎨 Five colours that stand for the picture (k-means, as the colour groups' palette), dark to light,
     * put at the front of the last colours - the five boxes at the bottom right. Of the picture being painted
     * (◧ Studio: the picture beside the canvas); a sketch has none: of the painting itself. The brush's
     * colour stays.
     */
    fun samplePalette() {
        val doc = paintDoc ?: return
        viewModelScope.launch {
            val from = doc.reference ?: if (doc.isSketch) doc.flatten() else doc.source
            val p = runCatching { com.ovaviewer.app.data.PaletteMaker.fromBitmap(from, 5) }.getOrNull()
            if (p == null || p.size < 15) { message = "No colours to take from this picture"; return@launch }
            val five = List(5) { i ->
                (0xFF shl 24) or ((p[i * 3] * 255f + 0.5f).toInt().coerceIn(0, 255) shl 16) or
                    ((p[i * 3 + 1] * 255f + 0.5f).toInt().coerceIn(0, 255) shl 8) or (p[i * 3 + 2] * 255f + 0.5f).toInt().coerceIn(0, 255)
            }
            recentColours = (five + recentColours).distinct().take(12)
            message = "🎨 Five colours from the " + (if (doc.reference == null && doc.isSketch) "painting" else "picture")
        }
    }

    fun pickColour(argb: Int) {
        val c = argb or (0xFF shl 24)
        brushColour = c
        recentColours = (listOf(c) + recentColours).distinct().take(12)
    }

    fun savePainting() {
        val doc = paintDoc ?: return
        viewModelScope.launch {
            message = runCatching { doc.saveFlattened(getApplication()) }
                .fold({ "Saved to $it" }, { "Couldn't save: " + it.message })
        }
    }

    fun dropPainting(uri: Uri) {
        paintDocs = paintDocs - uri
        if (paintDoc?.uri == uri) paintDoc = null
    }
}
