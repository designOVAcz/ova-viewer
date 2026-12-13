package com.ovaviewer.app.data

import android.graphics.Bitmap
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlin.math.abs

/**
 * ⌇ The picture's edges as lines on transparency (the desktop's edges_to_layer: OpenCV's Canny
 * after a 3×3 Gaussian, thresholds from the Edges sensitivity: low = 10 + (100 − s)·1.4,
 * high = 2·low, L1 gradient). Canny here: Sobel, thinning across the edge, then the strong
 * edges grown along the weak ones that touch them (hysteresis).
 */
object Edges {
    suspend fun lines(src: Bitmap, sensitivity: Int, colour: Int = 0xFFFFFFFF.toInt()): Bitmap = withContext(Dispatchers.Default) {
        val w = src.width; val h = src.height
        val px = IntArray(w * h)
        src.getPixels(px, 0, w, 0, 0, w, h)
        // grey (OpenCV's RGB2GRAY weights) and a 3×3 Gaussian (1 2 1)
        val g0 = FloatArray(w * h) { val c = px[it]; 0.299f * ((c shr 16) and 255) + 0.587f * ((c shr 8) and 255) + 0.114f * (c and 255) }
        val tmp = FloatArray(w * h)
        val g = FloatArray(w * h)
        for (y in 0 until h) for (x in 0 until w) {
            val l = g0[y * w + maxOf(0, x - 1)]; val r = g0[y * w + minOf(w - 1, x + 1)]
            tmp[y * w + x] = (l + 2f * g0[y * w + x] + r) / 4f
        }
        for (y in 0 until h) for (x in 0 until w) {
            val u = tmp[maxOf(0, y - 1) * w + x]; val d = tmp[minOf(h - 1, y + 1) * w + x]
            g[y * w + x] = (u + 2f * tmp[y * w + x] + d) / 4f
        }
        // Sobel, L1 magnitude, and the direction in four bins
        val mag = FloatArray(w * h)
        val dir = ByteArray(w * h)
        for (y in 1 until h - 1) for (x in 1 until w - 1) {
            val i = y * w + x
            val gx = (g[i - w + 1] + 2 * g[i + 1] + g[i + w + 1]) - (g[i - w - 1] + 2 * g[i - 1] + g[i + w - 1])
            val gy = (g[i + w - 1] + 2 * g[i + w] + g[i + w + 1]) - (g[i - w - 1] + 2 * g[i - w] + g[i - w + 1])
            mag[i] = abs(gx) + abs(gy)
            val ax = abs(gx); val ay = abs(gy)
            dir[i] = when {
                ay <= ax * 0.4142f -> 0                         // horizontal gradient: compare left / right
                ay >= ax * 2.4142f -> 2                         // vertical: up / down
                (gx > 0) == (gy > 0) -> 1                       // one diagonal
                else -> 3                                       // the other
            }
        }
        val s = sensitivity.coerceIn(0, 100)
        val low = 10f + (100 - s) * 1.4f
        val high = minOf(255f, low * 2f)
        // thinning: only the ridge across the edge stays
        val keep = ByteArray(w * h)          // 0 none, 1 weak, 2 strong
        for (y in 1 until h - 1) for (x in 1 until w - 1) {
            val i = y * w + x
            val m = mag[i]
            if (m < low) continue
            val (a, b) = when (dir[i].toInt()) {
                0 -> mag[i - 1] to mag[i + 1]
                2 -> mag[i - w] to mag[i + w]
                1 -> mag[i - w - 1] to mag[i + w + 1]
                else -> mag[i - w + 1] to mag[i + w - 1]
            }
            if (m < a || m <= b) continue
            keep[i] = if (m >= high) 2 else 1
        }
        // hysteresis: weak pixels joined to strong ones (8-neighbours) become edges
        val out = IntArray(w * h)
        val stack = IntArray(w * h)
        var top = 0
        for (i in 0 until w * h) if (keep[i].toInt() == 2) { out[i] = colour; stack[top++] = i }
        while (top > 0) {
            val i = stack[--top]
            val x = i % w; val y = i / w
            for (dy in -1..1) for (dx in -1..1) {
                val nx = x + dx; val ny = y + dy
                if (nx < 0 || ny < 0 || nx >= w || ny >= h) continue
                val j = ny * w + nx
                if (keep[j].toInt() == 1 && out[j] == 0) { out[j] = colour; stack[top++] = j }
            }
        }
        Bitmap.createBitmap(out, w, h, Bitmap.Config.ARGB_8888).copy(Bitmap.Config.ARGB_8888, true)
    }
}
