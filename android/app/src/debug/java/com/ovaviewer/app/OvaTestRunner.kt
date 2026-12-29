package com.ovaviewer.app

import android.app.Activity
import android.app.Instrumentation
import android.os.Bundle
import android.util.Log
import org.json.JSONObject
import java.io.File

/**
 * The checks of the debug build (src/debug: this file, its checks, its assets), run by
 * Android's own Instrumentation - no test library, no second APK:
 *
 *     gradlew :app:installProDebug --offline
 *     adb shell am instrument -w [-e check parity|bench|undo|glpath|brushcost|glcanvas] com.ovaviewer.app/com.ovaviewer.app.OvaTestRunner
 *
 * Each check returns a JSON report; all of them are printed in the instrumentation result
 * and written to the app's files/checks.json (adb pull /sdcard/Android/data/com.ovaviewer.app/files/).
 * A check that throws is a failure (its message in the report); the run's status code is
 * -1 (Activity.RESULT_CANCELED) when any failed, else RESULT_OK.
 */
class OvaTestRunner : Instrumentation() {
    private var args: Bundle = Bundle()

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        args = arguments ?: Bundle()
        start()
    }

    override fun onStart() {
        val wanted = args.getString("check")
        val checks = linkedMapOf<String, () -> JSONObject>(
            "parity" to { OvaParityCheck(this).run() },
            "bench" to { GlDabsBench(this).run() },
            "undo" to { UndoCheck(this).run() },
            "glpath" to { GlPathBench(this).run() },
            "brushcost" to { BrushCostBench(this).run() },
            "glcanvas" to { GlCanvasCheck(this).run() },
            "dry" to { DryLook(this).run() },
            "glscreen" to { GlScreenCheck(this).run() },
            "glbrush" to { GlBrushCheck(this).run() },
            "drymedia" to { DryMediaLook(this).run() },
            "recent" to { RecentCheck(this).run() },
            "palette" to { PaletteCheck(this).run() },
            "impastolook" to { ImpastoLookCheck(this).run() },
            "plough" to { PloughCheck(this).run() },
            "thick" to { ThickCheck(this).run() },
            "mix" to { MixCheck(this).run() },
            "sharpen" to { SharpenCheck(this).run() },
            "jitter" to { JitterCheck(this).run() },
            "anglejitter" to { AngleJitterCheck(this).run() },
            "back" to { BackCheck(this).run() },
            "art" to { ArtCheck(this).run() },
            "artrecent" to { ArtCheck(this).recent() },
        )
        val report = JSONObject()
        var failed = 0
        for ((name, check) in checks) {
            if (wanted != null && wanted != name) continue
            val t0 = System.currentTimeMillis()
            val out = try {
                check().put("ok", true)
            } catch (e: Throwable) {
                failed++
                Log.e("OvaCheck", "$name failed", e)
                JSONObject().put("ok", false).put("error", e.toString())
                    .put("where", e.stackTrace.take(4).joinToString(" < "))
            }
            out.put("ms", System.currentTimeMillis() - t0)
            report.put(name, out)
        }
        Log.i("OvaCheck", report.toString())
        runCatching { File(targetContext.getExternalFilesDir(null), "checks.json").writeText(report.toString(1)) }
        val results = Bundle()
        results.putString("report", report.toString())
        results.putInt("failed", failed)
        finish(if (failed == 0) Activity.RESULT_OK else Activity.RESULT_CANCELED, results)
    }
}
