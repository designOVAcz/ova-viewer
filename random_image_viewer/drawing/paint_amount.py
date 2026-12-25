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


class Amount:
    """The passes of one stroke (see the module's text). *size*: the brush's
    width in picture px."""

    def __init__(self, size):
        self.size = max(1.0, float(size))
        self.cell = self.size / CELLS
        self.count = None           # passes, (h, w) float32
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
        count[oy:oy + h, ox:ox + w] = self.count
        last[oy:oy + h, ox:ox + w] = self.last
        self.count, self.last, self.x0, self.y0 = count, last, nx0, ny0
        return True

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
        self.done = n

    def field(self, lifted=True, heap=HEAP, start=0.0):
        """(8-bit (h, w) array: 0 = once .. 255 = TOP times; the picture px of
        its top-left corner x, y; picture px a cell; the most it holds, in
        passes) - or None: the brush passed nowhere twice and left no heap.
        *heap*: the heap where it lifted, in passes' worth of paint (the
        brush's Heap); *start*: one where it set down (a knife's)."""
        if self.count is None or cv2 is None:
            return None
        c = self.count
        again = c.max() > 1.0
        heaps = [(self.end, heap)] if (lifted and self.end is not None and heap > 0) else []
        if self.first is not None and start > 0:
            heaps.append((self.first, start))
        if not again and not heaps:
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
        if top <= 1.01:
            return None
        u8 = np.clip(np.rint((c - 1.0) * (255.0 / (TOP - 1.0))), 0, 255).astype(np.uint8)
        m = MARGIN - 1
        u8[:m, :] = 0
        u8[-m:, :] = 0
        u8[:, :m] = 0
        u8[:, -m:] = 0
        return u8, self.x0 * self.cell, self.y0 * self.cell, self.cell, min(top, TOP)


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
