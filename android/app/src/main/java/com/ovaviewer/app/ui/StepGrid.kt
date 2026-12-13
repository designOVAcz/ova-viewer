package com.ovaviewer.app.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

private const val N = 9
private const val HI = 0.985f       // the lightest row may go (white)
private const val LO = 0.02f        // ... the darkest (black)

/**
 * ▦ The colour in steps (the desktop's _StepGrid): a 9 × 9 grid of swatches round the colour -
 * the hue turning across (cooler left, warmer right), lighter up, darker down - at its
 * saturation, in OKLab (a row is one lightness to the eye). Touch a swatch: it is the colour,
 * live while the finger moves; on lifting, the grid moves to stand round it - so you walk to the
 * next shade or the neighbouring hue a step at a time. Beside it a hue strip and the step size
 * 1-9 (how far apart the swatches are). [grey] (◐): the swatches as their values only - the pick
 * is still the real colour.
 */
@Composable
fun StepGrid(
    hue: Float, sat: Float, light: Float, step: Int, grey: Boolean,
    onPick: (hue: Float, light: Float) -> Unit,
    onDone: () -> Unit,
    onHue: (Float) -> Unit,
    onStep: (Int) -> Unit,
    modifier: Modifier = Modifier,
) {
    // the grid holds still while the finger is down (so it doesn't run away from it)
    var held by remember { mutableStateOf<Pair<Float, Float>?>(null) }
    var picked by remember { mutableStateOf<Pair<Int, Int>?>(null) }
    val k = step.coerceIn(1, 9)
    val dh = 5f * k / 360f
    val dlWanted = 0.02f + 0.02f * k

    fun rows(light0: Float): Pair<Float, Int> {
        // the rows slide so none runs past white or black; steps too big to fit are squeezed
        val dl = minOf(dlWanted, (HI - LO) / (N - 1))
        var row = N / 2
        while (row > 0 && light0 + row * dl > HI + 1e-6f) row--
        while (row < N - 1 && light0 - (N - 1 - row) * dl < LO - 1e-6f) row++
        return dl to row
    }

    fun cell(col: Int, row: Int): Pair<Float, Float> {
        val (h0, l0) = held ?: (hue to light)
        val (dl, mid) = rows(l0)
        val h = ((h0 - (col - N / 2) * dh) % 1f + 1f) % 1f
        val l = (l0 + (mid - row) * dl).coerceIn(LO, HI)
        return h to l
    }

    BoxWithConstraints(modifier.fillMaxWidth()) {
    val side = maxWidth - 52.dp
    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        Canvas(
            Modifier
                .size(side)
                .clip(RoundedCornerShape(6.dp))
                .pointerInput(step) {
                    awaitEachGesture {
                        val d = awaitFirstDown()
                        held = hue to light
                        fun at(p: Offset) {
                            val col = (p.x / size.width * N).toInt().coerceIn(0, N - 1)
                            val row = (p.y / size.height * N).toInt().coerceIn(0, N - 1)
                            picked = col to row
                            val (h, l) = cell(col, row)
                            onPick(h, l)
                        }
                        at(d.position); d.consume()
                        do {
                            val e = awaitPointerEvent()
                            e.changes.forEach { if (it.pressed) { at(it.position); it.consume() } }
                        } while (e.changes.any { it.pressed })
                        // lifted: the grid stands round the new colour
                        held = null
                        picked = null
                        onDone()
                    }
                }
        ) {
            val cw = size.width / N; val ch = size.height / N
            val (_, l0) = held ?: (hue to light)
            val (_, mid) = rows(l0)
            for (r in 0 until N) for (c in 0 until N) {
                val (h, l) = cell(c, r)
                val argb = OkColour.toArgb(h, if (grey) 0f else sat, l)
                // (1 px wider each: no pale seams where a cell edge falls mid-pixel)
                drawRect(Color(argb), Offset(c * cw, r * ch), Size(cw + 1f, ch + 1f))
            }
            // the colour's own cell framed (white, dark rim); the touched one in yellow
            val frame = { c: Int, r: Int, col: Color ->
                drawRect(Color(0x99000000), Offset(c * cw, r * ch), Size(cw, ch), style = Stroke(5f))
                drawRect(col, Offset(c * cw + 1.5f, r * ch + 1.5f), Size(cw - 3f, ch - 3f), style = Stroke(3f))
            }
            if (held == null) frame(N / 2, mid, Color.White)
            picked?.let { (c, r) -> frame(c, r, Color(0xFFFFD600)) }
        }
        // the hue strip: every hue down (from the field's left edge), touch / drag to jump
        Canvas(
            Modifier
                .width(16.dp)
                .height(side)
                .clip(RoundedCornerShape(4.dp))
                .pointerInput(Unit) {
                    awaitEachGesture {
                        val d = awaitFirstDown()
                        fun at(p: Offset) = onHue((OkColour.HUE0 + (p.y / size.height).coerceIn(0f, 0.999f)) % 1f)
                        at(d.position); d.consume()
                        do {
                            val e = awaitPointerEvent()
                            e.changes.forEach { if (it.pressed) { at(it.position); it.consume() } }
                        } while (e.changes.any { it.pressed })
                        onDone()
                    }
                }
        ) {
            val steps = 48
            val sh = size.height / steps
            for (i in 0 until steps) {
                val h = (OkColour.HUE0 + i / steps.toFloat()) % 1f
                drawRect(Color(OkColour.toArgb(h, 0.85f, 0.72f)), Offset(0f, i * sh), Size(size.width, sh + 1f))
            }
            val y = (((hue - OkColour.HUE0) % 1f + 1f) % 1f) * size.height
            drawRect(Color.White, Offset(0f, y - 2f), Size(size.width, 4f))
        }
        // the step size, 1-9
        Column(Modifier.width(24.dp).height(side), verticalArrangement = Arrangement.spacedBy(1.dp)) {
            for (i in 1..9) {
                Box(
                    Modifier
                        .fillMaxWidth()
                        .weight(1f)
                        .clip(RoundedCornerShape(4.dp))
                        .background(if (i == k) Color(0xFF3A5A80) else Color.Transparent)
                        .clickable { onStep(i) },
                    contentAlignment = Alignment.Center,
                ) {
                    Text("$i", fontSize = 11.sp, color = if (i == k) Color.White else Color(0xFFAAAAAA))
                }
            }
        }
    }
    }
}
