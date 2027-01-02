"""⛰ How much paint a brush stroke left where: for an impasto layer's relief.

A stroke's thickness was its coverage times one number - going back and
forth over the same place without lifting the pen left it no thicker, and
the paint ended as flat as it began. Real paint builds up where the brush
passes again, and a loaded brush leaves a heap where it lifts off.

Amount keeps, over a coarse grid of the picture (CELLS to a brush width),
how many times the brush has passed each place in this stroke: a place under
the brush counts once for as long as the brush stays over it, and once more
each time the brush comes back after having gone on at least GAP brush
widths. Added to as the stamps come (a few small array steps a pen event),
so the relief can grow under the brush while it is drawn.

field() gives it for the graphics card (and the CPU's fallback): an 8-bit
picture, 0 = once .. 255 = TOP times, smoothed, with the heap at the lift.
A place passed c times stands 1 - (1 - t) ** c high, t the stroke's own
thickness - a second coat over the first, never past solid.

Only geometry from the stamps: nothing here touches the paint's pixels.
"""

import math

import numpy as np

try:
    import cv2
except Exception:           # pragma: no cover
    cv2 = None

CELLS = 6               # grid cells to a brush width
GAP = 1.2               # brush widths the brush must have gone on before a place counts again
TOP = 4.0               # passes the field holds at most
HEAP = 0.7              # passes' worth of paint heaped where the brush lifted
HEAP_REACH = 0.32       # ... how far round that place, brush widths
MARGIN = 3              # cells kept empty round the stroke (the texture's edge reads "once")
MAX_SIDE = 1024         # cells: past it the stroke is too long for its grid - no build-up from there on

# Furrows: the hairs comb grooves along the stroke. The field also keeps, per
# cell, how far across the brush the place lay when the brush last passed it
# (in brush widths, signed: lines of the same value run along the stroke), and
# the thickness is cut by a few waves of that. Each stroke has its own hairs
# (hairs(): where each wave's ridges lie and how strong it is, drawn from the
# place the stroke began) - with one fixed set every stroke of every tip had
# the same two or three hills across it, and a painting read as one stamp
# repeated. A wave finer than a few of the map's texels fades out (a small
# brush, a far zoom: it would only shimmer).
ACROSS_SPAN = 1.5       # the field's 8 bits hold -0.75 .. 0.75 brush widths
BASE = 0.5              # brush widths back the way the brush goes is measured over (a hand's
                        # small turns from one step to the next made the furrows wave)
FURROW_FREQS = (2.3, 4.1, 6.7, 9.7)          # waves a brush width
FURROW_SHARES = (0.30, 0.30, 0.24, 0.16)    # ... each one's share of the depth, before a stroke's own
FURROW_SPREAD = 0.75                        # how far a stroke's shares stray from those (a log-normal's sigma)
HAIRS = ((1.3, 4.0, 0.7, 2.6), FURROW_SHARES)   # a stroke with none of its own: (phases, shares)


def hairs(x, y, size):
    """The hairs of the stroke that began at *x*, *y* with a brush *size* wide:
    (the four waves' phases, their shares - which sum to 1). The same for the
    same stroke, drawn or laid again from memory."""
    import random
    import zlib
    seed = zlib.crc32(("%.2f,%.2f,%.2f" % (float(x), float(y), float(size))).encode('ascii'))
    rng = random.Random(seed)
    phases = tuple(rng.uniform(0.0, 2.0 * math.pi) for _ in FURROW_FREQS)
    shares = [s * math.exp(rng.gauss(0.0, FURROW_SPREAD)) for s in FURROW_SHARES]
    total = sum(shares)
    return phases, tuple(s / total for s in shares)


FURROW_GLSL = """
        // paint_amount.furrow: 0 (a ridge) .. 1 (the bottom of a groove); v: brush
        // widths across the stroke, w: the brush's width in this map's texels
        uniform vec4 combPh;            // this stroke's hairs (paint_amount.hairs): the waves' phases
        uniform vec4 combSh;            // ... and their shares
        float furrow(float v, float w) {
            float f = 0.0;
""" + "".join(
    "            f += combSh[%d] * (0.5 + 0.5 * smoothstep(3.0, 6.0, w / %.1f) * sin(%.5f * v + combPh[%d]));\n"
    % (i, waves, 2.0 * math.pi * waves, i) for i, waves in enumerate(FURROW_FREQS)) + """            return f;
        }
"""


FURROW_AT_GLSL = """
        uniform vec2 amtCells;          // the amount's picture, in cells
        // The furrows at *uv* of that picture (AMT looks it up; w as furrow's).
        // Each of the four cells round the place says where its own pass's
        // furrows run there (green: how far across that pass the cell's middle
        // lay; blue: which way "across" is), and their HEIGHTS are blended.
        // Blending how far across instead ran through every value between two
        // passes' - and drew every furrow between: rings where the brush came back.
        float furrowAt(vec2 uv, vec2 cells, float w) {
            vec2 p = uv * cells - 0.5;
            vec2 i = floor(p);
            vec2 f = p - i;
            float sum = 0.0;
            for (int k = 0; k < 4; k++) {
                vec2 o = vec2(mod(float(k), 2.0), floor(float(k) / 2.0));
                vec4 a = AMT((i + o + 0.5) / cells);
                float ang = a.b * (255.0 / 256.0) * 6.2831853;
                float v = (a.g - 0.5) * %.3f + dot(f - o, vec2(cos(ang), sin(ang))) / %.1f;
                vec2 wt = mix(1.0 - f, f, o);
                sum += wt.x * wt.y * furrow(v, w);
            }
            return sum;
        }
""" % (ACROSS_SPAN, float(CELLS))


def furrow_at(a8, n8, cx, cy, w, own=None):
    """FURROW_AT_GLSL's, for arrays: *a8*, *n8* a field's across and lean,
    *cx*, *cy* places in its cells (a cell's middle at .5), *w* as furrow's,
    *own* the stroke's hairs (a field's last)."""
    h, wd = a8.shape
    px, py = cx - 0.5, cy - 0.5
    i0, j0 = np.floor(px), np.floor(py)
    fx, fy = (px - i0).astype(np.float32), (py - j0).astype(np.float32)
    i0, j0 = i0.astype(np.int32), j0.astype(np.int32)
    out = np.zeros(px.shape, np.float32)
    for dj in (0, 1):
        for di in (0, 1):
            ii, jj = np.clip(i0 + di, 0, wd - 1), np.clip(j0 + dj, 0, h - 1)
            a = (a8[jj, ii].astype(np.float32) * (1.0 / 255.0) - 0.5) * ACROSS_SPAN
            ang = n8[jj, ii].astype(np.float32) * (2.0 * math.pi / 256.0)
            v = a + ((fx - di) * np.cos(ang) + (fy - dj) * np.sin(ang)) / CELLS
            out += (fx if di else 1.0 - fx) * (fy if dj else 1.0 - fy) * furrow(v, w, own)
    return out


def furrow(v, w, own=None):
    """FURROW_GLSL's, for arrays: *v* brush widths across the stroke, *w* the
    brush's width in the map's px, *own* the stroke's hairs (None: HAIRS)."""
    f = np.zeros_like(v, dtype=np.float32)
    phases, shares = own or HAIRS
    for waves, phase, share in zip(FURROW_FREQS, phases, shares):
        fade = min(1.0, max(0.0, (w / waves - 3.0) / 3.0))
        fade = fade * fade * (3.0 - 2.0 * fade)
        # (a wave too fine to show still takes its share of the paint: its middle)
        f += 0.5 * share
        if fade > 0.0:
            f += (0.5 * share * fade) * np.sin((2.0 * math.pi * waves) * v + phase)
    return f


class Amount:
    """The passes of one stroke (see the module's text). *size*: the brush's
    width in picture px."""

    def __init__(self, size):
        self.size = max(1.0, float(size))
        self.cell = self.size / CELLS
        self.count = None           # passes, (h, w) float32
        self.across = None          # brush widths across the stroke each cell lay at its last pass
        self.lean = None            # ... and which way "across" was there (the angle of that direction)
        self.going = None           # the way the brush is going (a unit vector)
        self.axis = None            # ... the same, never turned round: going back over its own
                                    # stroke the brush is the same brush - its hairs comb the same furrows
        self.trail = []             # the last places sampled (x, y, way): the way it goes, over BASE
        self.waiting = None         # the first place: combed once the way is known
        self.last = None            # the way gone when each cell was last under the brush
        self.x0 = self.y0 = 0       # the grid's first cell
        self.way = 0.0              # picture px gone so far
        self.at = None              # the last place sampled
        self.end = None             # the last stamp's place and size
        self.first = None           # the first stamp's
        self.done = 0               # stamps taken so far
        self.full = False

    def _fit(self, ix0, iy0, ix1, iy1):
        """The grid grown to hold cells ix0..ix1, iy0..iy1 (and a margin)."""
        ix0, iy0, ix1, iy1 = ix0 - MARGIN, iy0 - MARGIN, ix1 + MARGIN, iy1 + MARGIN
        if self.count is None:
            w, h = ix1 - ix0 + 1 + 16, iy1 - iy0 + 1 + 16
            self.x0, self.y0 = ix0 - 8, iy0 - 8
            self.count = np.zeros((h, w), np.float32)
            self.last = np.full((h, w), -1e30, np.float32)
            self.across = np.zeros((h, w), np.float32)
            self.lean = np.zeros((h, w), np.float32)
            return True
        h, w = self.count.shape
        if ix0 >= self.x0 and iy0 >= self.y0 and ix1 < self.x0 + w and iy1 < self.y0 + h:
            return True
        nx0, ny0 = min(self.x0, ix0 - 16), min(self.y0, iy0 - 16)
        nx1, ny1 = max(self.x0 + w - 1, ix1 + 16), max(self.y0 + h - 1, iy1 + 16)
        nw, nh = nx1 - nx0 + 1, ny1 - ny0 + 1
        if nw > MAX_SIDE or nh > MAX_SIDE:
            self.full = True
            return False
        count = np.zeros((nh, nw), np.float32)
        last = np.full((nh, nw), -1e30, np.float32)
        oy, ox = self.y0 - ny0, self.x0 - nx0
        across = np.zeros((nh, nw), np.float32)
        lean = np.zeros((nh, nw), np.float32)
        count[oy:oy + h, ox:ox + w] = self.count
        last[oy:oy + h, ox:ox + w] = self.last
        across[oy:oy + h, ox:ox + w] = self.across
        lean[oy:oy + h, ox:ox + w] = self.lean
        self.count, self.last, self.across, self.lean = count, last, across, lean
        self.x0, self.y0 = nx0, ny0
        return True

    def _comb(self, x, y, r, back=None):
        """The cells under (and just round) the brush at x, y: how far across
        the stroke each lies, by the way the brush is going. *back*: only
        those no further behind the brush's middle than this (px) - a place
        takes its value as the middle of the brush comes abreast of it, where
        the way the brush goes is the stroke's way there (from further on,
        round a bend, the furrows came out kinked)."""
        cell = self.cell
        reach = r + 1.6 * cell          # (a little past the edge: the field is read between cells)
        ix0, ix1 = int(math.floor((x - reach) / cell)), int(math.floor((x + reach) / cell))
        iy0, iy1 = int(math.floor((y - reach) / cell)), int(math.floor((y + reach) / cell))
        h, w = self.across.shape
        ix0, iy0 = max(ix0, self.x0), max(iy0, self.y0)
        ix1, iy1 = min(ix1, self.x0 + w - 1), min(iy1, self.y0 + h - 1)
        if ix1 < ix0 or iy1 < iy0:
            return
        ys = (np.arange(iy0, iy1 + 1, dtype=np.float32) + 0.5) * cell - y
        xs = (np.arange(ix0, ix1 + 1, dtype=np.float32) + 0.5) * cell - x
        near = (ys[:, None] ** 2 + xs[None, :] ** 2) <= reach * reach
        gx, gy = self.going
        if back is not None:
            near &= (xs[None, :] * gx + ys[:, None] * gy) >= -back
        nx, ny = -self.axis[1], self.axis[0]
        off = (xs[None, :] * nx + ys[:, None] * ny) / self.size
        sl = (slice(iy0 - self.y0, iy1 + 1 - self.y0), slice(ix0 - self.x0, ix1 + 1 - self.x0))
        self.across[sl][near] = np.clip(off, -0.5 * ACROSS_SPAN, 0.5 * ACROSS_SPAN)[near]
        self.lean[sl][near] = math.atan2(ny, nx)

    def add(self, stamps):
        """*stamps* (the whole list so far: x, y, size ... in picture px) -
        those not taken yet."""
        n = len(stamps)
        if n <= self.done:
            return
        cell = self.cell
        for i in range(self.done, n):
            s = stamps[i]
            x, y, size = float(s[0]), float(s[1]), float(s[2])
            self.end = (x, y, size)
            if self.first is None:
                self.first = (x, y, size)
            if self.at is not None:
                step = math.hypot(x - self.at[0], y - self.at[1])
                if step < cell:
                    continue            # (not a cell further: the place is the same)
                self.way += step
                gx, gy = (x - self.at[0]) / step, (y - self.at[1]) / step
                if self.going is not None and gx * self.going[0] + gy * self.going[1] < -0.2:
                    # (a turn back starts afresh)
                    self.trail = [(self.at[0], self.at[1], self.way - step)]
                self.trail.append((x, y, self.way))
                while len(self.trail) > 2 and self.way - self.trail[1][2] >= BASE * self.size:
                    del self.trail[0]
                # the way it goes, over the last BASE brush widths: the hand's small
                # turns from one step to the next eased - the furrows run in curves
                long = math.hypot(x - self.trail[0][0], y - self.trail[0][1])
                if long > 0.5 * step:
                    gx, gy = (x - self.trail[0][0]) / long, (y - self.trail[0][1]) / long
                self.going = (gx, gy)
                if self.axis is not None and gx * self.axis[0] + gy * self.axis[1] < 0.0:
                    self.axis = (-gx, -gy)
                else:
                    self.axis = (gx, gy)
            else:
                self.trail = [(x, y, 0.0)]
            self.at = (x, y)
            if self.full:
                continue
            r = max(0.5 * size, 0.75 * cell)
            ix0, ix1 = int(math.floor((x - r) / cell)), int(math.floor((x + r) / cell))
            iy0, iy1 = int(math.floor((y - r) / cell)), int(math.floor((y + r) / cell))
            if not self._fit(ix0, iy0, ix1, iy1):
                continue
            ys = (np.arange(iy0, iy1 + 1, dtype=np.float32) + 0.5) * cell - y
            xs = (np.arange(ix0, ix1 + 1, dtype=np.float32) + 0.5) * cell - x
            under = (ys[:, None] ** 2 + xs[None, :] ** 2) <= r * r
            sl = (slice(iy0 - self.y0, iy1 + 1 - self.y0), slice(ix0 - self.x0, ix1 + 1 - self.x0))
            last = self.last[sl]
            again = under & ((self.way - last) > GAP * self.size)
            self.count[sl] += again
            last[under] = self.way
            if self.going is None:
                self.waiting = (x, y, r)
            else:
                if self.waiting is not None:
                    self._comb(*self.waiting)
                    self.waiting = None
                self._comb(x, y, r, back=step + cell)
        self.done = n

    def field(self, lifted=True, heap=HEAP, start=0.0, comb=0.0):
        """(8-bit (h, w) array: 0 = once .. 255 = TOP times; the picture px of
        its top-left corner x, y; picture px a cell; the most it holds, in
        passes) - or None: the brush passed nowhere twice and left no heap.
        *heap*: the heap where it lifted, in passes' worth of paint (the
        brush's Heap); *start*: one where it set down (a knife's).
        *comb* (the brush's Furrows, 0..1) > 0: four more - the same grid as
        8 bits of how far across the stroke each cell lies (128 = its middle,
        ACROSS_SPAN brush widths over the 8 bits), the brush's width in
        picture px, *comb*, and the grid as 8 bits of which way "across" is
        in each cell (a whole turn over the 256; see furrow_at), and the
        stroke's own hairs (hairs()) - and then never None for a stroke with
        cells."""
        if self.count is None or cv2 is None:
            return None
        comb = max(0.0, min(1.0, float(comb)))
        c = self.count
        again = c.max() > 1.0
        heaps = [(self.end, heap)] if (lifted and self.end is not None and heap > 0) else []
        if self.first is not None and start > 0:
            heaps.append((self.first, start))
        if not again and not heaps and comb <= 0.0:
            return None
        c = cv2.GaussianBlur(c, (0, 0), 1.0) if again else c.copy()
        c = np.maximum(c, 1.0)
        for (x, y, size), much in heaps:
            # the heap where the brush lifted off: what it still carried, left there
            h, w = c.shape
            ys = (np.arange(h, dtype=np.float32) + self.y0 + 0.5) * self.cell - y
            xs = (np.arange(w, dtype=np.float32) + self.x0 + 0.5) * self.cell - x
            reach = max(HEAP_REACH * max(size, 0.5 * self.size), 1.2 * self.cell)
            c = c + float(much) * np.exp(-(ys[:, None] ** 2 + xs[None, :] ** 2) / (reach * reach))
        top = float(c.max())
        if top <= 1.01 and comb <= 0.0:
            return None
        u8 = np.clip(np.rint((c - 1.0) * (255.0 / (TOP - 1.0))), 0, 255).astype(np.uint8)
        m = MARGIN - 1
        u8[:m, :] = 0
        u8[-m:, :] = 0
        u8[:, :m] = 0
        u8[:, -m:] = 0
        out = (u8, self.x0 * self.cell, self.y0 * self.cell, self.cell, max(1.0, min(top, TOP)))
        if comb > 0.0:
            a8 = np.clip(np.rint((0.5 + self.across / ACROSS_SPAN) * 255.0), 0, 255).astype(np.uint8)
            n8 = (np.rint(self.lean * (256.0 / (2.0 * math.pi))).astype(np.int32) % 256).astype(np.uint8)
            own = hairs(*self.first) if self.first is not None else HAIRS
            out += (a8, self.size, comb, n8, own)
        return out


def of_stamps(stamps, size=None):
    """The Amount of a whole stroke laid before (*stamps*), lifted."""
    if not stamps:
        return None
    if size is None:
        size = max(float(s[2]) for s in stamps)
    a = Amount(size)
    a.add(stamps)
    return a


def thickness(t, passes):
    """How high paint *t* thick stands where the brush passed *passes* times."""
    t = max(0.0, min(1.0, float(t)))
    return 1.0 - (1.0 - t) ** float(passes)
