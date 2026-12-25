package com.ovaviewer.app

import android.app.Instrumentation
import android.graphics.Bitmap
import android.net.Uri
import com.ovaviewer.app.data.OvaProject
import com.ovaviewer.app.data.Prefs
import com.ovaviewer.app.paint.BrushSettings
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.paint.startStroke
import kotlinx.coroutines.runBlocking
import org.json.JSONObject

/**
 * The Recent list's parts (the start screen's recent folders and projects): the lists kept in
 * the settings and read back as they were (names with odd characters too); a project saved
 * tells where it was written, and that place opens again as a project - what a tap on a recent
 * project does. The settings are put back as they were and the project saved for it deleted.
 * Run: OvaTestRunner (-e check recent).
 */
class RecentCheck(private val inst: Instrumentation) {
    fun run(): JSONObject {
        val out = JSONObject()
        val ctx = inst.targetContext
        val prefs = Prefs(ctx)
        val keptFolders = prefs.recentFolders
        val keptProjects = prefs.recentProjects
        var saved: Uri? = null
        try {
            val folders = listOf(Uri.parse("content://com.android.externalstorage.documents/tree/primary%3APictures"),
                Uri.parse("content://com.android.externalstorage.documents/tree/primary%3ADocuments%2FOva%20Viewer"))
            prefs.recentFolders = folders
            check(prefs.recentFolders == folders) { "recent folders not read back as kept: ${prefs.recentFolders}" }
            val projects = listOf(Uri.parse("content://media/external/file/123") to "study of a\tface_2026.ova",
                Uri.parse("content://x/y%20z") to "plain.ova")
            prefs.recentProjects = projects
            val back = prefs.recentProjects
            check(back.size == 2 && back[0].first == projects[0].first && back[1] == projects[1]) { "recent projects not read back: $back" }
            check(back[0].second == "study of a face_2026.ova") { "a name's tab not taken out: ${back[0].second}" }
            out.put("the lists kept and read back", true)

            // a project saved: where it went opens again
            val source = Bitmap.createBitmap(640, 480, Bitmap.Config.ARGB_8888).apply { eraseColor(0xFFB0A898.toInt()) }
            val doc = PaintDoc(Uri.parse("ova-sketch://recent-check"), "recent check.png", source)
            val layer = doc.activeLayer!!
            val st = startStroke(doc, layer, BrushSettings(size = 40f), 0xFFC03020.toInt(), 100f, 200f, 0.8f)
            for (i in 1..20) st.moveTo(100f + i * 20f, 200f + i * 3f, 0.8f)
            st.flush(); st.end(); doc.touched()
            // a locked layer, guide lines and the grids' settings go into the project and come back
            layer.locked = true
            doc.addGuide(com.ovaviewer.app.paint.GuideMark(com.ovaviewer.app.paint.PaintTool.LINE,
                android.graphics.PointF(40f, 60f), android.graphics.PointF(600f, 420f), emptyList(), 0xFF40C0FF.toInt()))
            doc.addGuide(com.ovaviewer.app.paint.GuideMark(com.ovaviewer.app.paint.PaintTool.LASSO,
                android.graphics.PointF(0f, 0f), android.graphics.PointF(0f, 0f),
                listOf(android.graphics.PointF(100f, 100f), android.graphics.PointF(300f, 120f), android.graphics.PointF(200f, 300f)), 0xFFFF8040.toInt()))
            doc.guideMarksVisible = false
            val gridsSet = org.json.JSONObject().put("on", true).put("opacity", 0.5).put("thick", true)
                .put("list", org.json.JSONArray().put("thirds:0").put("golden:3"))
            val path = runBlocking { OvaProject.save(ctx, doc, gridsSet) }
            saved = OvaProject.lastSaved
            check(saved != null) { "the save did not tell where it wrote" }
            val opened = runBlocking { OvaProject.open(ctx, saved!!) }
            out.put("saved to", path).put("opened again: layers", opened.layers.size)
                .put("its picture", "${opened.picture.width} x ${opened.picture.height}")
            check(opened.layers.isNotEmpty()) { "the saved project opened without its layer" }
            out.put("the layer's lock", opened.layers[0].locked).put("guides", opened.guides.size)
                .put("guides shown", opened.guidesVisible).put("grids", opened.grids?.toString() ?: "none")
            check(opened.layers[0].locked) { "the layer's lock was not kept" }
            check(opened.guides.size == 2) { "the guide lines were not kept: ${opened.guides.size}" }
            val g0 = opened.guides[0]; val g1 = opened.guides[1]
            check(kotlin.math.abs(g0.a.x - 40f) < 1f && kotlin.math.abs(g0.b.y - 420f) < 1f && g0.colour == 0xFF40C0FF.toInt()) { "the guide line came back elsewhere: $g0" }
            check(g1.lasso.size == 3 && kotlin.math.abs(g1.lasso[2].y - 300f) < 1f) { "the guide shape came back wrong: $g1" }
            check(!opened.guidesVisible) { "that the guides were hidden was not kept" }
            check(opened.grids?.optJSONArray("list")?.length() == 2 && opened.grids?.optBoolean("thick") == true) { "the grids were not kept: ${opened.grids}" }
            check(opened.picture.width == 640 && opened.picture.height == 480) { "the saved project's picture is another size" }
        } finally {
            prefs.recentFolders = keptFolders
            prefs.recentProjects = keptProjects
            saved?.let { runCatching { ctx.contentResolver.delete(it, null, null) } }
        }
        return out
    }
}
