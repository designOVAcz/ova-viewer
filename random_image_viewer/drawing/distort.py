"""⚡ Distort: pixels displaced in hard steps - a glitch, not a liquify.

Where the brush (or a shape) goes, the picture under it is shown moved:
whole bands slid sideways, blocks knocked out of place, rows stretched into
streaks, the colour channels split apart. Every move is a whole number of
pixels and has a hard edge - nothing is blurred or bent (that is 🧊 Push).

The pattern is fixed per stroke (*seed*) and laid in the view's own pixel
coordinates, so any piece of it, worked out on its own, matches the whole:
the brush can go over a place again without the pattern changing.

  KINDS
    slices  - horizontal bands of a few sizes, each slid sideways or not
    blocks  - a staggered grid of blocks, each knocked sideways / up / down
    stretch - rows smeared from a point on into a streak (pixel stretch)
    mixed   - slices and blocks together, a few rows stretched
    particles - small specks of pixels (Bands / 7 px, 1 px at Bands 1-7)
              each jumped a short way in any direction: a fine disturbance,
              most moves small, a few as far as Shift

  amount  0..1  how much of it is displaced (bands, blocks, rows)
  size    px    the bands' / blocks' size
  shift   px    how far at most they move
  split   px    red and blue pulled apart sideways (0: none)
"""

import numpy as np

KINDS = ('slices', 'blocks', 'stretch', 'mixed', 'particles')

_M1 = np.uint64(0x9E3779B97F4A7C15)
_M2 = np.uint64(0xBF58476D1CE4E5B9)
_M3 = np.uint64(0x94D049BB133111EB)
_BIAS = 1 << 24         # (ids may be a little below 0: kept positive)


def _rand(ids, seed, salt):
    """A random number 0..1 per id (int array), the same each time."""
    x = (np.asarray(ids, np.int64) + _BIAS).astype(np.uint64)
    x = x * _M1 + np.uint64((int(seed) * 7919 + int(salt) * 104729) & 0xFFFFFFFFFFFF)
    x ^= x >> np.uint64(30)
    x *= _M2
    x ^= x >> np.uint64(27)
    x *= _M3
    x ^= x >> np.uint64(31)
    return (x >> np.uint64(11)).astype(np.float64) * (1.0 / float(1 << 53))


def _signed(ids, seed, salt):
    """-1..1, kept away from 0 (a move of next to nothing is no glitch)."""
    r = _rand(ids, seed, salt) * 2.0 - 1.0
    return np.sign(r) * (0.25 + 0.75 * np.abs(r))


def _slices(ys, w, amount, size, shift, seed):
    """Per row: how far it slides sideways."""
    dx = np.zeros(ys.shape, np.float64)
    # three sizes of band: the middle one most, a few big, a few thin
    for level, (k, share, reach) in enumerate(((1.0, 1.0, 1.0), (3.3, 0.55, 0.7), (0.3, 0.45, 0.4))):
        band_h = max(1, int(round(size * k)))
        offset = int(_rand(np.array([level]), seed, 90)[0] * band_h)
        band = (ys + offset) // band_h
        on = _rand(band, seed, 10 + level) < amount * share
        dx += np.where(on, _signed(band, seed, 20 + level) * shift * reach, 0.0)
    return dx


def _blocks(xs, ys, amount, size, shift, seed):
    """Per pixel: how far its block moves (dx, dy)."""
    bh = max(1, int(round(size)))
    bw = max(1, int(round(size * 2.2)))
    row = ys[:, None] // bh
    stagger = (_rand(row, seed, 30) * bw).astype(np.int64)      # rows' blocks not in line
    col = (xs[None, :] + stagger) // bw
    cell = row * 1000003 + col
    on = _rand(cell, seed, 31) < amount * 0.7
    dx = np.where(on, _signed(cell, seed, 32) * shift, 0.0)
    dy = np.where(on & (_rand(cell, seed, 33) < 0.35), _signed(cell, seed, 34) * shift * 0.35, 0.0)
    return dx, dy


def _particles(xs, ys, amount, size, shift, seed):
    """Per pixel: how far its speck jumps (dx, dy) - specks of Bands / 7
    px, most jumps short (the square of a random share of Shift)."""
    c = max(1, int(round(size / 7.0)))
    cell = (ys[:, None] // c) * 1000003 + xs[None, :] // c
    on = _rand(cell, seed, 50) < amount
    reach = np.where(on, shift * _rand(cell, seed, 51) ** 2 + 1.0, 0.0)
    angle = _rand(cell, seed, 52) * (2.0 * np.pi)
    return np.cos(angle) * reach, np.sin(angle) * reach


def _stretch(xs, ys, amount, size, seed, width):
    """Per pixel: the column it takes its colour from - in a stretched band,
    from its cut on every pixel is the cut's (a streak); None where none."""
    band_h = max(1, int(round(size * 0.6)))
    band = ys // band_h
    on = _rand(band, seed, 40) < amount * 0.5
    cut = (_rand(band, seed, 41) * width).astype(np.int64)
    rightward = _rand(band, seed, 42) < 0.5
    sx = np.broadcast_to(xs[None, :], (ys.size, xs.size)).copy()
    c = cut[:, None]
    past = np.where(rightward[:, None], xs[None, :] > c, xs[None, :] < c)
    hit = on[:, None] & past
    sx[hit] = np.broadcast_to(c, sx.shape)[hit]
    return sx


def apply_premultiplied(src, region, amount, kind='slices', size=12, shift=40, split=0, seed=0):
    """The distorted pixels of *region* (x, y, w, h, in *src*'s pixels) of
    *src* (the whole view, (H, W, 4) BGRA premultiplied uint8): an (h, w, 4)
    array. Displaced pixels come from anywhere in *src*."""
    x, y, w, h = region
    H, W = src.shape[:2]
    amount = max(0.0, min(1.0, float(amount)))
    size = max(1.0, float(size))
    shift = max(0.0, float(shift))
    xs = np.arange(x, x + w, dtype=np.int64)
    ys = np.arange(y, y + h, dtype=np.int64)
    dx = np.zeros((h, w), np.float64)
    dy = np.zeros((h, w), np.float64)
    sx = None
    if kind in ('slices', 'mixed'):
        dx += _slices(ys, W, amount * (0.75 if kind == 'mixed' else 1.0), size, shift, seed)[:, None]
    if kind in ('blocks', 'mixed'):
        bx, by = _blocks(xs, ys, amount * (0.6 if kind == 'mixed' else 1.0), size, shift, seed)
        dx += bx
        dy += by
    if kind == 'particles':
        px, py = _particles(xs, ys, amount, size, shift, seed)
        dx += px
        dy += py
    if kind in ('stretch', 'mixed'):
        sx = _stretch(xs, ys, amount * (0.4 if kind == 'mixed' else 1.0), size, seed, W)
    base_x = sx if sx is not None else np.broadcast_to(xs[None, :], (h, w))
    src_x = base_x - np.rint(dx).astype(np.int64)
    src_y = ys[:, None] - np.rint(dy).astype(np.int64)
    np.clip(src_x, 0, W - 1, out=src_x)
    src_y = np.clip(np.broadcast_to(src_y, (h, w)), 0, H - 1)
    out = src[src_y, src_x]
    split = int(round(split))
    if split:
        # red one way, blue the other (BGRA: 2 red, 0 blue); kept inside alpha
        red = src[src_y, np.clip(src_x - split, 0, W - 1)]
        blue = src[src_y, np.clip(src_x + split, 0, W - 1)]
        out = out.copy()
        out[..., 2] = np.minimum(red[..., 2], out[..., 3])
        out[..., 0] = np.minimum(blue[..., 0], out[..., 3])
    return out
