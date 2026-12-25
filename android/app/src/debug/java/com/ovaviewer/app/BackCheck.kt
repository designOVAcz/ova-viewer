package com.ovaviewer.app

import android.app.Application
import android.app.Instrumentation
import android.graphics.Bitmap
import android.net.Uri
import com.ovaviewer.app.data.Kind
import com.ovaviewer.app.data.MediaItem
import com.ovaviewer.app.data.OvaProject
import com.ovaviewer.app.data.Prefs
import com.ovaviewer.app.paint.PaintDoc
import com.ovaviewer.app.ui.Screen
import com.ovaviewer.app.ui.ViewerViewModel
import kotlinx.coroutines.runBlocking
import org.json.JSONObject

/**
 * 💼 Left with Back and opened again (the user: "when I accidentally leave the project via the
 * back button I am not able to get back to the working project"): a project opened from the
 * start screen's Recent list, painted on (not saved), left with Back - Back goes to the start
 * screen, the project opened again (Recent, or the viewer's Open project) is the painting as it
 * was left, not the file read again; ✎ on the start screen brings it back too. As the buttons
 * do it, through the view model. The project saved for it is deleted, the settings put back.
 *
 * Run: OvaTestRunner (-e check back).
 */
class BackCheck(private val inst: Instrumentation) {
    private fun waitFor(what: String, ok: () -> Boolean) {
        for (i in 0 until 400) {
            var done = false
            inst.runOnMainSync { done = ok() }
            if (done) return
            Thread.sleep(25)
        }
        throw IllegalStateException("waited in vain: $what")
    }

    fun run(): JSONObject {
        val out = JSONObject()
        val ctx = inst.targetContext
        val prefs = Prefs(ctx)
        val keptProjects = prefs.recentProjects
        var saved: Uri? = null
        val rescue = java.io.File(ctx.filesDir, "rescue/work.ova")
        val keptRescue = if (rescue.exists()) rescue.readBytes() else null
        try {
            // a project on disk: one layer, a grey pixel at (10, 10)
            val source = Bitmap.createBitmap(320, 240, Bitmap.Config.ARGB_8888).apply { eraseColor(0xFFB0A898.toInt()) }
            val doc = PaintDoc(Uri.parse("ova-sketch://back-check"), "back check.png", source)
            doc.activeLayer!!.bitmap.setPixel(10, 10, 0xFF808080.toInt())
            runBlocking { OvaProject.save(ctx, doc, JSONObject()) }
            saved = OvaProject.lastSaved
            check(saved != null) { "the save did not tell where it wrote" }
            val item = MediaItem(saved!!, "back check.ova", 0L, Kind.PROJECT)

            lateinit var vm: ViewerViewModel
            inst.runOnMainSync { vm = ViewerViewModel(ctx.applicationContext as Application) }
            // opened from the start screen's Recent list
            inst.runOnMainSync { vm.screen = Screen.START; vm.openRecentProject(item.uri, item.name) }
            waitFor("the project to open") { vm.screen == Screen.PAINT && vm.paintDoc != null }
            lateinit var working: PaintDoc
            inst.runOnMainSync {
                working = vm.paintDoc!!
                // painted on, not saved
                working.activeLayer!!.bitmap.setPixel(10, 10, 0xFF2040E0.toInt())
                working.touched()
            }
            // Back
            inst.runOnMainSync { vm.leavePaint() }
            var where = Screen.PAINT
            inst.runOnMainSync { where = vm.screen }
            out.put("Back went to", where.name)
            check(where == Screen.START) { "Back from a project opened from the start screen went to $where" }
            // opened again from Recent: the painting as it was left
            inst.runOnMainSync { vm.openRecentProject(item.uri, item.name) }
            waitFor("the project to open again") { vm.screen == Screen.PAINT && vm.paintDoc != null }
            var same = false; var pixel = 0
            inst.runOnMainSync { same = vm.paintDoc === working; pixel = vm.paintDoc!!.activeLayer!!.bitmap.getPixel(10, 10) }
            out.put("opened again: the same painting", same).put("its painted pixel kept", pixel == 0xFF2040E0.toInt())
            check(same && pixel == 0xFF2040E0.toInt()) { "opened again it was the file read again (the work since the save lost)" }
            // Back again, then ✎ on the start screen
            inst.runOnMainSync { vm.leavePaint() }
            inst.runOnMainSync { vm.continuePainting() }
            inst.runOnMainSync { same = vm.screen == Screen.PAINT && vm.paintDoc === working }
            out.put("✎ brings it back", same)
            check(same) { "✎ did not bring the painting back" }
            // ... and from the viewer: Back goes to the viewer, Open project there brings it back too
            inst.runOnMainSync { vm.leavePaint(); vm.screen = Screen.VIEWER; vm.openProject(item) }
            waitFor("the project from the viewer") { vm.screen == Screen.PAINT }
            inst.runOnMainSync { vm.leavePaint(); where = vm.screen; same = true }
            out.put("Back from a project opened in the viewer went to", where.name)
            check(where == Screen.VIEWER) { "Back from the viewer's project went to $where" }
            inst.runOnMainSync { vm.openProject(item) }
            waitFor("the project from the viewer again") { vm.screen == Screen.PAINT }
            inst.runOnMainSync { same = vm.paintDoc === working }
            out.put("the viewer's Open project brings it back", same)
            check(same) { "the viewer's Open project read the file again" }

            // the safety copy: made, and after the app is ended (a new view model, nothing in
            // memory) the start screen's continue opens it - the unsaved pixel there
            // (a new one: one kept from before - another painting - read as done at once)
            var before = 0L
            inst.runOnMainSync { before = vm.rescuedAt; vm.rescue() }
            waitFor("the safety copy") { vm.rescuedAt > before && rescue.exists() }
            lateinit var fresh: ViewerViewModel
            inst.runOnMainSync { fresh = ViewerViewModel(ctx.applicationContext as Application); fresh.screen = Screen.START }
            var shown = false
            inst.runOnMainSync { shown = fresh.rescuedAt > 0L }
            out.put("after a restart: continue offered", shown)
            check(shown) { "after a restart the start screen offers nothing to continue" }
            inst.runOnMainSync { fresh.continuePainting() }
            waitFor("the safety copy to open") { fresh.screen == Screen.PAINT && fresh.paintDoc != null }
            inst.runOnMainSync { pixel = fresh.paintDoc!!.activeLayer!!.bitmap.getPixel(10, 10) }
            out.put("after a restart: the unsaved work back", pixel == 0xFF2040E0.toInt())
            check(pixel == 0xFF2040E0.toInt()) { "after a restart the work since the save was lost (0x" + Integer.toHexString(pixel) + ")" }
            var recent = false
            inst.runOnMainSync { recent = fresh.recentProjects.any { it.first.path == rescue.path } }
            check(!recent) { "the safety copy went onto the Recent list" }
            return out.put("check", "PASS")
        } finally {
            // (the phone's own safety copy as it was)
            runCatching {
                rescue.delete()
                if (keptRescue != null) { rescue.parentFile?.mkdirs(); rescue.writeBytes(keptRescue) }
            }
            prefs.recentProjects = keptProjects
            // (written now: apply() writes later, and the test's process ended first - every run
            // left a "back check.ova" on the start screen's Recent list)
            ctx.getSharedPreferences("ova", android.content.Context.MODE_PRIVATE).edit().commit()
            saved?.let { runCatching { ctx.contentResolver.delete(it, null, null) } }
        }
    }
}
