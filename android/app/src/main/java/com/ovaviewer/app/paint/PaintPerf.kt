package com.ovaviewer.app.paint

import android.content.Context
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.view.FrameMetrics
import android.view.Window
import com.ovaviewer.app.BuildConfig
import org.json.JSONObject
import java.io.File

/**
 * ⏱ What painting costs on this device while it is really done - the debug build only. For
 * every stroke one line in files/paint_perf.jsonl (adb pull, or the report below):
 *
 *  - **work**: what the brush took for each touch event (its points laid and flushed), ms;
 *  - **frame**: the frames drawn while the stroke was down, from the window's own
 *    FrameMetrics - the whole frame, and its parts: input (the touch handled: the brush's
 *    work is in here), draw (Compose recording what to draw), sync (the changed bitmaps - the
 *    layer's tiles - sent to the graphics card), issue + swap (the card told to draw, the
 *    frame handed over), gpu (the card's own time, Android 12+);
 *  - **latency**: from a touch point's own time (the touch screen's clock) to the end of the
 *    frame that first shows it. About one more screen refresh passes before it is on the glass.
 *  - missed: frames that took longer than one refresh.
 *
 * Nothing here draws or changes the painting; a release build has none of it (PaintPerf.on).
 * Read it:  adb shell cat /sdcard/Android/data/com.ovaviewer.app/files/paint_perf.jsonl
 */
object PaintPerf {
    val on: Boolean = BuildConfig.DEBUG

    private class Rec(val what: String) {
        val eventTime = ArrayList<Long>()      // ns: the newest touch point's own time
        val handled = ArrayList<Long>()        // ns: when the brush had laid it
        val work = ArrayList<Long>()           // ns
        var points = 0
        var down = 0L
        var up = 0L
        val frames = ArrayList<LongArray>()    // vsync, total, input, draw, sync, issue, swap, gpu
        var dropped = 0
        var ended = 0L
    }

    private var thread: HandlerThread? = null
    private var handler: Handler? = null
    private var attached: Window? = null
    @Volatile private var rec: Rec? = null
    private var refresh = 60f
    private var file: File? = null

    fun attach(window: Window, context: Context) {
        if (!on || attached === window) return
        val t = thread ?: HandlerThread("paint-perf").also { it.start(); thread = it }
        val h = handler ?: Handler(t.looper).also { handler = it }
        attached = window
        file = File(context.getExternalFilesDir(null), "paint_perf.jsonl")
        refresh = runCatching { window.decorView.display?.refreshRate ?: 60f }.getOrDefault(60f)
        window.addOnFrameMetricsAvailableListener({ _, m, drops ->
            val r = rec ?: return@addOnFrameMetricsAvailableListener
            if (m.getMetric(FrameMetrics.FIRST_DRAW_FRAME) == 1L) return@addOnFrameMetricsAvailableListener
            val gpu = if (Build.VERSION.SDK_INT >= 31) m.getMetric(FrameMetrics.GPU_DURATION) else -1L
            synchronized(r) {
                r.frames.add(longArrayOf(
                    m.getMetric(FrameMetrics.INTENDED_VSYNC_TIMESTAMP), m.getMetric(FrameMetrics.TOTAL_DURATION),
                    m.getMetric(FrameMetrics.INPUT_HANDLING_DURATION), m.getMetric(FrameMetrics.DRAW_DURATION),
                    m.getMetric(FrameMetrics.SYNC_DURATION), m.getMetric(FrameMetrics.COMMAND_ISSUE_DURATION),
                    m.getMetric(FrameMetrics.SWAP_BUFFERS_DURATION), gpu))
                r.dropped += drops
            }
        }, h)
    }

    fun begin(s: BrushSettings, impasto: Boolean, layers: Int, width: Int, height: Int, downNs: Long) {
        if (!on) return
        val what = "${s.mode.label} / ${s.tip.label}, ${s.size.toInt()} px" + (if (s.wet > 0f) ", wet" else "") +
            (if (s.blend != PaintBlend.NORMAL) ", ${s.blend.label}" else "") + (if (impasto) ", impasto layer" else "") +
            " - $layers layer(s), ${width}x$height"
        rec = Rec(what).also { it.down = downNs }
    }

    /** A touch event's points laid: [eventMs] the newest point's own time (uptime), [workNs] what it took. */
    fun event(eventMs: Long, workNs: Long, points: Int) {
        val r = rec ?: return
        synchronized(r) {
            r.eventTime.add(eventMs * 1_000_000L); r.handled.add(System.nanoTime()); r.work.add(workNs); r.points += points
        }
    }

    /** The stroke was no stroke (a pinch): nothing kept. */
    fun cancel() { rec = null }

    fun end(upNs: Long) {
        val r = rec ?: return
        r.up = upNs
        r.ended = System.nanoTime()
        // (the last frames' numbers come a moment after they were drawn)
        handler?.postDelayed({ if (rec === r) rec = null; write(r) }, 250)
    }

    private fun pct(v: List<Long>, p: Double): Double =
        if (v.isEmpty()) 0.0 else v.sorted()[((v.size - 1) * p).toInt()] / 10_000 / 100.0

    private fun write(r: Rec) {
        val out = JSONObject()
        synchronized(r) {
            val frames = r.frames.filter { it[0] <= r.ended }
            out.put("stroke", r.what)
            out.put("screen Hz", refresh.toInt())
            out.put("touch events", r.work.size).put("points", r.points).put("frames", frames.size)
            out.put("pen-down ms", r.down / 10_000 / 100.0).put("pen-up ms", r.up / 10_000 / 100.0)
            out.put("work ms an event: median / 95 %", "${pct(r.work, 0.5)} / ${pct(r.work, 0.95)}")
            fun col(i: Int) = frames.map { it[i] }
            val names = listOf("frame" to 1, "input" to 2, "draw" to 3, "sync" to 4, "issue" to 5, "swap" to 6, "gpu" to 7)
            for ((n, i) in names) {
                if (i == 7 && frames.none { it[7] >= 0 }) continue
                out.put("$n ms: median / 95 %", "${pct(col(i), 0.5)} / ${pct(col(i), 0.95)}")
            }
            val budget = (1e9 / refresh).toLong()
            out.put("frames over one refresh (%)", if (frames.isEmpty()) 0 else frames.count { it[1] > budget } * 100 / frames.size)
            out.put("frames the system dropped", r.dropped)
            // each frame: the newest touch point laid before the frame's end
            val lat = ArrayList<Long>()
            var e = 0
            for (f in frames.sortedBy { it[0] }) {
                val end = f[0] + f[1]
                var newest = -1
                while (e < r.handled.size && r.handled[e] <= end) { newest = e; e++ }
                if (newest >= 0) lat.add(end - r.eventTime[newest])
            }
            out.put("latency ms, touch -> frame done: median / 95 %", "${pct(lat, 0.5)} / ${pct(lat, 0.95)}")
        }
        runCatching { file?.appendText(out.toString() + "\n") }
        android.util.Log.i("OvaPerf", out.toString())
    }
}
