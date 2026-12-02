package com.ovaviewer.app.ui

import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.Color
import kotlin.math.atan
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.min
import kotlin.math.sin
import kotlin.math.sqrt
import kotlin.math.tan

/**
 * Composition grids: a port of the desktop's drawing/comp_grids.py.
 *
 * Every grid is worked out for the rectangle it is laid on (its own aspect), as polylines
 * in a w × h box at the origin. A one-point "line" is an eye, drawn as a dot.
 * orient: the grids that are not symmetric turn by mirroring - bit 1 left-right, bit 2 top-bottom.
 */
private typealias P = Offset
private typealias Line = List<P>

class GridDef(
    val key: String,
    val label: String,
    val orientations: Int,
    val color: Color,
    val make: (Float, Float) -> List<Line>,
)

object CompGrids {
    private val PHI = ((1 + sqrt(5.0)) / 2).toFloat()
    private val INV = 1f / PHI

    private fun pt(x: Float, y: Float) = Offset(x, y)
    private fun seg(a: P, b: P): Line = listOf(a, b)

    private fun rayToEdge(p: P, d: P, w: Float, h: Float): P {
        val ts = ArrayList<Float>()
        if (d.x > 1e-9f) ts += (w - p.x) / d.x else if (d.x < -1e-9f) ts += -p.x / d.x
        if (d.y > 1e-9f) ts += (h - p.y) / d.y else if (d.y < -1e-9f) ts += -p.y / d.y
        val t = ts.filter { it > 1e-6f }.minOrNull() ?: 0f
        return pt(p.x + d.x * t, p.y + d.y * t)
    }

    private fun foot(p: P, a: P, b: P): P {
        val dx = b.x - a.x
        val dy = b.y - a.y
        val t = ((p.x - a.x) * dx + (p.y - a.y) * dy) / (dx * dx + dy * dy)
        return pt(a.x + dx * t, a.y + dy * t)
    }

    private fun crossing(a: P, b: P, c: P, d: P): P? {
        val den = (a.x - b.x) * (c.y - d.y) - (a.y - b.y) * (c.x - d.x)
        if (kotlin.math.abs(den) < 1e-9f) return null
        val t = ((a.x - c.x) * (c.y - d.y) - (a.y - c.y) * (c.x - d.x)) / den
        return pt(a.x + t * (b.x - a.x), a.y + t * (b.y - a.y))
    }

    // -- the grids --------------------------------------------------------------

    private fun thirds(w: Float, h: Float) =
        listOf(1, 2).map { seg(pt(w * it / 3, 0f), pt(w * it / 3, h)) } +
            listOf(1, 2).map { seg(pt(0f, h * it / 3), pt(w, h * it / 3)) }

    private fun quarters(w: Float, h: Float) =
        listOf(1, 2, 3).map { seg(pt(w * it / 4, 0f), pt(w * it / 4, h)) } +
            listOf(1, 2, 3).map { seg(pt(0f, h * it / 4), pt(w, h * it / 4)) }

    private fun golden(w: Float, h: Float) =
        listOf(w * (1 - INV), w * INV).map { seg(pt(it, 0f), pt(it, h)) } +
            listOf(h * (1 - INV), h * INV).map { seg(pt(0f, it), pt(w, it)) }

    private fun centre(w: Float, h: Float) = listOf(
        seg(pt(w / 2, 0f), pt(w / 2, h)), seg(pt(0f, h / 2), pt(w, h / 2)),
        seg(pt(0f, 0f), pt(w, h)), seg(pt(w, 0f), pt(0f, h)),
    )

    private fun diagonals45(w: Float, h: Float): List<Line> {
        val out = ArrayList<Line>()
        for ((c, d) in listOf(pt(0f, 0f) to pt(1f, 1f), pt(0f, h) to pt(1f, -1f), pt(w, 0f) to pt(-1f, 1f), pt(w, h) to pt(-1f, -1f)))
            out += seg(c, rayToEdge(c, d, w, h))
        if (w >= h) {
            out += seg(pt(h, 0f), pt(h, h)); out += seg(pt(w - h, 0f), pt(w - h, h))
        } else {
            out += seg(pt(0f, w), pt(w, w)); out += seg(pt(0f, h - w), pt(w, h - w))
        }
        return out
    }

    private fun rabatment(w: Float, h: Float): List<Line> = if (w >= h) {
        val s = h
        listOf(
            seg(pt(s, 0f), pt(s, h)), seg(pt(w - s, 0f), pt(w - s, h)),
            seg(pt(0f, 0f), pt(s, h)), seg(pt(0f, h), pt(s, 0f)),
            seg(pt(w - s, 0f), pt(w, h)), seg(pt(w - s, h), pt(w, 0f)),
        )
    } else {
        val s = w
        listOf(
            seg(pt(0f, s), pt(w, s)), seg(pt(0f, h - s), pt(w, h - s)),
            seg(pt(0f, 0f), pt(w, s)), seg(pt(w, 0f), pt(0f, s)),
            seg(pt(0f, h - s), pt(w, h)), seg(pt(w, h - s), pt(0f, h)),
        )
    }

    private fun armature(w: Float, h: Float): List<Line> {
        val top = pt(w / 2, 0f); val right = pt(w, h / 2); val bottom = pt(w / 2, h); val left = pt(0f, h / 2)
        val o = pt(0f, 0f); val tr = pt(w, 0f); val bl = pt(0f, h); val br = pt(w, h)
        return listOf(
            seg(o, br), seg(tr, bl),
            seg(o, right), seg(o, bottom), seg(tr, left), seg(tr, bottom),
            seg(bl, right), seg(bl, top), seg(br, left), seg(br, top),
            listOf(top, right, bottom, left, top),
        )
    }

    private fun dynamic(w: Float, h: Float): List<Line> {
        val d1 = pt(0f, 0f) to pt(w, h)
        val d2 = pt(w, 0f) to pt(0f, h)
        val out = mutableListOf(seg(d1.first, d1.second), seg(d2.first, d2.second))
        val xs = sortedSetOf<Float>(); val ys = sortedSetOf<Float>()
        for ((corner, d) in listOf(pt(w, 0f) to d1, pt(0f, h) to d1, pt(0f, 0f) to d2, pt(w, h) to d2)) {
            val eye = foot(corner, d.first, d.second)
            out += seg(corner, rayToEdge(corner, eye - corner, w, h))
            xs += eye.x; ys += eye.y
        }
        xs.forEach { out += seg(pt(it, 0f), pt(it, h)) }
        ys.forEach { out += seg(pt(0f, it), pt(w, it)) }
        return out
    }

    private fun triangles(w: Float, h: Float): List<Line> {
        val a = pt(0f, 0f); val b = pt(w, h)
        return listOf(seg(a, b), seg(pt(w, 0f), foot(pt(w, 0f), a, b)), seg(pt(0f, h), foot(pt(0f, h), a, b)))
    }

    private fun arc(c: P, p0: P, p1: P, n: Int = 24): List<P> {
        val r = hypot(p0.x - c.x, p0.y - c.y)
        val a0 = atan2(p0.y - c.y, p0.x - c.x)
        val a1 = atan2(p1.y - c.y, p1.x - c.x)
        val pi = Math.PI.toFloat()
        var da = (a1 - a0 + pi) % (2 * pi)
        if (da < 0) da += 2 * pi
        da -= pi
        return (0..n).map { i -> pt(c.x + r * cos(a0 + da * i / n), c.y + r * sin(a0 + da * i / n)) }
    }

    private fun spiral(w: Float, h: Float): List<Line> {
        val portrait = h > w
        val gw = PHI; val gh = 1f
        var x = 0f; var y = 0f; var rw = gw; var rh = gh
        val lines = ArrayList<Line>()
        val sp = ArrayList<P>()
        for (i in 0 until 10) {
            when (i % 4) {
                0 -> { val s = rh; lines += seg(pt(x + s, y), pt(x + s, y + rh)); sp += arc(pt(x + s, y + s), pt(x, y + s), pt(x + s, y)); x += s; rw -= s }
                1 -> { val s = rw; lines += seg(pt(x, y + s), pt(x + rw, y + s)); sp += arc(pt(x, y + s), pt(x, y), pt(x + s, y + s)); y += s; rh -= s }
                2 -> { val s = rh; lines += seg(pt(x + rw - s, y), pt(x + rw - s, y + rh)); sp += arc(pt(x + rw - s, y), pt(x + rw, y), pt(x + rw - s, y + s)); rw -= s }
                else -> { val s = rw; lines += seg(pt(x, y + rh - s), pt(x + rw, y + rh - s)); sp += arc(pt(x + rw, y + rh - s), pt(x + rw, y + rh), pt(x, y + rh - s)); rh -= s }
            }
        }
        val all = lines + listOf(sp)
        return if (portrait) all.map { l -> l.map { pt(it.y * w / gh, it.x * h / gw) } }
        else all.map { l -> l.map { pt(it.x * w / gw, it.y * h / gh) } }
    }

    /** Worked out with the long side across, turned for a standing picture. */
    private fun landscape(make: (Float, Float) -> List<Line>): (Float, Float) -> List<Line> = { w, h ->
        if (w >= h) make(w, h) else make(h, w).map { l -> l.map { pt(it.y, it.x) } }
    }

    private fun stAndrew(w: Float, h: Float): List<Line> {
        val s = min(h, w)
        val d1 = pt(0f, 0f) to pt(w, h); val d2 = pt(w, 0f) to pt(0f, h)
        val out = mutableListOf(
            seg(d1.first, d1.second), seg(d2.first, d2.second),
            seg(pt(w / 2, 0f), pt(w / 2, h)), seg(pt(0f, h / 2), pt(w, h / 2)),
            seg(pt(s, 0f), pt(s, h)), seg(pt(w - s, 0f), pt(w - s, h)),
        )
        val squares = listOf(pt(0f, 0f) to pt(s, h), pt(0f, h) to pt(s, 0f), pt(w - s, 0f) to pt(w, h), pt(w - s, h) to pt(w, 0f))
        squares.forEach { out += seg(it.first, it.second) }
        val xs = sortedSetOf<Float>()
        for (q in squares) for (d in listOf(d1, d2)) {
            val c = crossing(q.first, q.second, d.first, d.second) ?: continue
            if (c.x > 1e-3f && c.x < w - 1e-3f && kotlin.math.abs(c.y - h / 2) > 1e-3f) xs += c.x
        }
        xs.filter { kotlin.math.abs(it - w / 2) > 1e-3f }.forEach { out += seg(pt(it, 0f), pt(it, h)) }
        return out
    }

    private fun rootN(n: Int) = landscape { w, h ->
        val out = mutableListOf(seg(pt(0f, 0f), pt(w, h)), seg(pt(w, 0f), pt(0f, h)), seg(pt(0f, h / 2), pt(w, h / 2)))
        val step = w / n
        for (k in 0 until n) {
            val x0 = k * step; val x1 = (k + 1) * step
            if (k > 0) out += seg(pt(x0, 0f), pt(x0, h))
            out += seg(pt(x0, 0f), pt(x1, h)); out += seg(pt(x0, h), pt(x1, 0f))
        }
        out
    }

    private fun themeTwo(w: Float, h: Float): List<Line> {
        val top = pt(w / 2, 0f); val bottom = pt(w / 2, h)
        val out = mutableListOf(
            seg(pt(0f, 0f), pt(w, h)), seg(pt(w, 0f), pt(0f, h)), seg(top, bottom),
            seg(pt(0f, 0f), bottom), seg(pt(w, 0f), bottom), seg(pt(0f, h), top), seg(pt(w, h), top),
        )
        listOf(pt(w / 3, h / 3), pt(2 * w / 3, h / 3), pt(w / 3, 2 * h / 3), pt(2 * w / 3, 2 * h / 3), pt(w / 2, h / 2))
            .forEach { out += listOf(it) }
        return out
    }

    private fun rebated(w: Float, h: Float): List<Line> {
        val x = w - h
        val out = mutableListOf(
            seg(pt(0f, 0f), pt(w, h)), seg(pt(w, 0f), pt(0f, h)), seg(pt(x, 0f), pt(x, h)),
            seg(pt(x, 0f), pt(w, h)), seg(pt(x, h), pt(w, 0f)),
        )
        sortedSetOf(h * x / w, h - h * x / w).forEach { y -> out += seg(pt(0f, y), pt(w, y)); out += listOf(pt(x, y)) }
        return out
    }

    // -- perspective (default points; the desktop lets you drag them) -----------

    private fun towards(vp: P, targets: List<P>) = targets.map { seg(vp, it) }

    private fun onePoint(w: Float, h: Float): List<Line> {
        val rays = 9
        val vp = pt(0.5f * w, 0.5f * h)
        val edge = (0 until rays).map { pt(w * it / (rays - 1), 0f) } + (0 until rays).map { pt(w * it / (rays - 1), h) } +
            (1 until rays - 1).map { pt(0f, h * it / (rays - 1)) } + (1 until rays - 1).map { pt(w, h * it / (rays - 1)) }
        val out = (towards(vp, edge) + listOf(seg(pt(0f, vp.y), pt(w, vp.y)))).toMutableList()
        var s = 1f
        repeat(7) {
            s *= 0.66f
            val c = listOf(pt(0f, 0f), pt(w, 0f), pt(w, h), pt(0f, h)).map { q -> pt(q.x + (vp.x - q.x) * (1 - s), q.y + (vp.y - q.y) * (1 - s)) }
            out += c + c[0]
        }
        return out
    }

    private fun fan(vp: P, w: Float, h: Float, rays: Int, otherSide: Boolean): List<Line> {
        val x = if (otherSide) 0f else w
        val lo = min(vp.y, 0f) - 0.6f * h
        val hi = maxOf(vp.y, h) + 0.6f * h
        return towards(vp, (0 until rays).map { pt(x, lo + (hi - lo) * it / (rays - 1)) })
    }

    private fun twoPoint(w: Float, h: Float): List<Line> {
        val left = pt(-0.6f * w, 0.5f * h); val right = pt(1.6f * w, 0.5f * h)
        val out = (fan(left, w, h, 13, left.x > w / 2) + fan(right, w, h, 13, right.x > w / 2)).toMutableList()
        for (k in 1 until 8) out += seg(pt(w * k / 8, 0f), pt(w * k / 8, h))
        out += seg(pt(0f, 0.5f * h), pt(w, 0.5f * h))
        return out
    }

    private fun threePoint(w: Float, h: Float): List<Line> {
        val left = pt(-0.6f * w, 0.3f * h); val right = pt(1.6f * w, 0.3f * h); val down = pt(0.5f * w, 2.6f * h)
        val out = (fan(left, w, h, 13, left.x > w / 2) + fan(right, w, h, 13, right.x > w / 2)).toMutableList()
        val ty = if (down.y > h / 2) -0.2f * h else 1.2f * h
        val lo = min(down.x, 0f) - 0.6f * w
        val hi = maxOf(down.x, w) + 0.6f * w
        out += towards(down, (0 until 13).map { pt(lo + (hi - lo) * it / 12, ty) })
        out += seg(pt(0f, 0.3f * h), pt(w, 0.3f * h))
        return out
    }

    private fun fisheye(w: Float, h: Float): List<Line> {
        val perSide = 5; val corner = 4f; val steps = 72
        val cx = 0.5f * w; val cy = 0.5f * h
        val k = atan(corner) / sqrt(2f)
        val sx = (w / 2) / k; val sy = (h / 2) / k
        fun lens(u: Float, v: Float): P {
            val r = hypot(u, v)
            val f = if (r > 1e-6f) atan(r) / r else 1f
            return pt(cx + u * f * sx, cy + v * f * sy)
        }
        val step = tan(k) / perSide
        val far = corner * 1.6f
        val count = (far / step).toInt() + 1
        val out = ArrayList<Line>()
        for (i in -count..count) {
            val c = step * i
            out += (0..steps).map { j -> lens(c, -far + 2 * far * j / steps) }
            out += (0..steps).map { j -> lens(-far + 2 * far * j / steps, c) }
        }
        return out
    }

    private fun rgb(r: Int, g: Int, b: Int) = Color(r, g, b)

    /** Same order, names and colours as the desktop's GRIDS. */
    val all: List<GridDef> = listOf(
        GridDef("thirds", "Thirds", 1, rgb(120, 200, 255), ::thirds),
        GridDef("golden", "Golden section", 1, rgb(255, 196, 90), ::golden),
        GridDef("spiral", "Golden spiral", 4, rgb(255, 150, 90), ::spiral),
        GridDef("triangles", "Golden triangles", 2, rgb(240, 120, 200), ::triangles),
        GridDef("armature", "Armature", 1, rgb(140, 220, 120), ::armature),
        GridDef("dynamic", "Dynamic symmetry", 1, rgb(110, 230, 210), ::dynamic),
        GridDef("diagonal", "Diagonal 45°", 1, rgb(255, 110, 110), ::diagonals45),
        GridDef("rabatment", "Rabatment", 1, rgb(200, 170, 255), ::rabatment),
        GridDef("centre", "Centre", 1, rgb(230, 230, 230), ::centre),
        GridDef("quarters", "Quarters", 1, rgb(170, 190, 210), ::quarters),
        GridDef("st_andrew", "St Andrew's", 1, rgb(255, 140, 150), landscape(::stAndrew)),
        GridDef("theme2", "Theme of two", 1, rgb(180, 225, 120), landscape(::themeTwo)),
        GridDef("rebated", "Rebated square", 2, rgb(150, 215, 140), landscape(::rebated)),
        GridDef("root2", "Root 2", 1, rgb(255, 170, 120), rootN(2)),
        GridDef("root3", "Root 3", 1, rgb(240, 200, 110), rootN(3)),
        GridDef("root4", "Root 4", 1, rgb(200, 210, 110), rootN(4)),
        GridDef("root5", "Root 5", 1, rgb(150, 200, 230), rootN(5)),
        GridDef("persp1", "1-point", 1, rgb(120, 210, 255), ::onePoint),
        GridDef("persp2", "2-point", 1, rgb(255, 170, 90), ::twoPoint),
        GridDef("persp3", "3-point", 2, rgb(230, 120, 255), ::threePoint),
        GridDef("fisheye", "Fisheye", 1, rgb(120, 240, 170), ::fisheye),
    )
    val byKey: Map<String, GridDef> = all.associateBy { it.key }

    /** [key] laid on [rect], mirrored as [orient] says. */
    fun lines(key: String, rect: Rect, orient: Int): List<Line> {
        val def = byKey[key] ?: return emptyList()
        val w = rect.width; val h = rect.height
        if (w <= 0f || h <= 0f) return emptyList()
        val fx = orient and 1 != 0
        val fy = orient and 2 != 0
        return def.make(w, h).map { l ->
            l.map { q -> pt(rect.left + (if (fx) w - q.x else q.x), rect.top + (if (fy) h - q.y else q.y)) }
        }
    }
}
