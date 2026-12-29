package com.ovaviewer.app.paint

import kotlin.math.ceil
import kotlin.math.min

/**
 * ✍ What the stylus has pressed so far in this run of the app (the desktop's PenMeter, the
 * part of it "Fit pressure to my hand" needs): the pen's own pressure at every point, counted
 * in a hundred steps. A hand that never presses past 0.6 never gets the brush's full size -
 * [fit] says where "full pressure at" should stand for it.
 */
object PenSeen {
    private val bins = IntArray(101)
    private var total = 0

    @Synchronized fun note(pressure: Float) {
        bins[(pressure.coerceIn(0f, 1f) * 100f + 0.5f).toInt()]++
        total++
    }

    /** The pressure 98 of 100 points stay below (0: too few points yet to say). */
    @Synchronized fun hardPress(): Float {
        if (total < MIN_POINTS) return 0f
        var left = total * 0.02f
        for (i in 100 downTo 0) {
            left -= bins[i]
            if (left <= 0f) return i / 100f
        }
        return 0f
    }

    /** "Full pressure at" for this hand: a little above its hard press, to the next 5 % (1 when not known). */
    fun fit(): Float {
        val hard = hardPress()
        if (hard <= 0f) return 1f
        return min(1f, ceil((hard + 0.02f) * 20f) / 20f).coerceAtLeast(0.3f)
    }

    @Synchronized fun clear() { bins.fill(0); total = 0 }

    private const val MIN_POINTS = 200
}
