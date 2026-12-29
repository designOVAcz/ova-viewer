"""🧵 Canvas weave: the surface a painting lies on, from real canvas.

Photographed (photo-scanned) fabrics, not drawn ones: a procedural weave of
even threads read as a grid of boxes - a cheap imitation. The textures come
from ambientCG (CC0, public domain - see canvas_textures/README.txt), each
made into two seamless greyscale maps:

  * relief - how much lighter or darker the canvas is at each spot: the
             photo's own shading blended with its normal map lit from the
             top left (as ⛰ impasto is lit), the soft unevenness taken out
             (high-pass), so it tiles without blotches;
  * height - its displacement map, high-passed the same way: where the
             threads stand up, for the tooth (thin paint on the tops).

The relief is laid over the view as white / black with alpha (light and
shade) - so it shows through all of the paint, as the texture of a real
canvas does in a photo of a painting. Thread size follows the sheet: a set
number of threads across its long side, so it is the same canvas at any
zoom. For the screen a copy is picked at about the size it shows (mip
levels, OpenCV's area resampling): zoomed out it does not shimmer, and it
fades out where the threads get finer than ~1.2 device px.

Your own canvas: any photo or scan of one (kind 'file:<path>'), made into
the same maps from its brightness.
"""

import math
import os
from collections import OrderedDict

import numpy as np
from PySide6.QtGui import QImage

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'canvas_textures')

# kind: (threads across the sheet's long side, threads in one texture tile, name, asset)
KINDS = {
    'linen': (600, 500, "Fine linen", 'linen'),
    'raw_linen': (320, 220, "Raw linen", 'raw_linen'),
    'canvas': (360, 340, "Cotton canvas", 'canvas'),
    'rough': (220, 200, "Rough canvas", 'rough'),
    # 📄 papers (made, not photographed - paper tooth is random grain, which shaped periodic
    # noise gives truly; see scratchpad make_papers.py / README.txt): the watercolour papers'
    # three surfaces and a mould-made sheet
    'hot_pressed': (1000, 500, "Hot pressed paper", 'hot_pressed'),
    'cold_pressed': (900, 450, "Cold pressed paper", 'cold_pressed'),
    'rough_paper': (900, 225, "Rough paper", 'rough_paper'),
    'handmade': (900, 450, "Handmade paper", 'handmade'),
}
ORDER = ('linen', 'raw_linen', 'canvas', 'rough', 'hot_pressed', 'cold_pressed', 'rough_paper', 'handmade')
ALIASES = {'jute': 'rough'}             # (a setting kept from the drawn weave)
STRENGTHS = ((30, "Subtle"), (55, "Medium"), (85, "Strong"))
FILE = 'file:'                          # kind of your own texture: 'file:' + its path
FILE_TILE = 3000.0                      # your own texture: its pixels as on a sheet this long
FADE = (1.2, 2.2)                       # device px a thread: gone below the first, fully shown from the second
MIN_TILE = 64                           # px: the smallest copy made
RELIEF_GAIN = 1.0                       # relief (0..1 off its middle) x strength -> alpha (1.25: twice the drawn weave's contrast at Medium)

_maps = {}                              # kind -> (relief uint8, height uint8) at full size
_tiles = OrderedDict()                  # (kind, size, strength) -> QImage
_heights = OrderedDict()                # (kind, size) -> uint8
_shaped = OrderedDict()                 # (kind, SURFACE) -> (relief, height) at full size

# The surface, soft .. rough (0..100; 50: the canvas as it was scanned). One canvas kind is
# one weave; how worn smooth or how harsh it is, is this. It shapes the two maps themselves,
# once for a setting (kept) - so the view, the tooth, the bleed and thick paint all follow,
# and nothing is worked out per frame or per stroke:
#   soft  - the threads rounded off (blurred by up to half a thread), the gaps shallower:
#           thin paint lies more evenly, the weave shows fainter;
#   rough - the tops sharpened and made fewer, the gaps wider and deeper, more light and
#           shade: a dry brush skips, a glaze breaks up, the canvas shows hard.
SURFACE = 50


def set_surface(value):
    global SURFACE
    SURFACE = max(0, min(100, int(value)))


def cache_key(kind):
    """*kind* as a key for what is made from its maps (they change with the surface)."""
    return kind if SURFACE == 50 else f"{kind}~{SURFACE}"


def _surfaced(kind):
    """(relief, height) of *kind* at full size, shaped for SURFACE. Kept."""
    kind = canon(kind)
    relief, height = _load(kind)
    if SURFACE == 50:
        return relief, height
    key = (kind, SURFACE)
    got = _shaped.get(key)
    if got is not None:
        _shaped.move_to_end(key)
        return got
    t = (SURFACE - 50) / 50.0
    n = height.shape[0]
    thread = n / float(KINDS[kind][1] if kind in KINDS else 150)        # map px a thread
    h = height.astype(np.float32) / 255.0
    r = (relief.astype(np.float32) - 128.0) / 128.0
    if t < 0:
        s = -t
        sigma = max(0.4, thread * 0.5 * s)
        h, r = _blur_wrap(h, sigma), _blur_wrap(r, sigma)
        h = 1.0 - (1.0 - h) * (1.0 - 0.6 * s)
        r = r * (1.0 - 0.5 * s)
    else:
        sigma = max(1.0, thread * 0.5)
        h = np.clip(h + 1.2 * t * (h - _blur_wrap(h, sigma)), 0.0, 1.0) ** (1.0 + 0.6 * t)
        r = (r + 0.5 * t * (r - _blur_wrap(r, sigma))) * (1.0 + 0.15 * t)
        r = r - (float(r.mean()) - float(relief.mean() - 128.0) / 128.0)       # (no darker, no lighter overall)
    got = (np.clip(128.0 + r * 128.0, 0, 255).astype(np.uint8),
           np.clip(h * 255.0 + 0.5, 0, 255).astype(np.uint8))
    _shaped[key] = got
    while len(_shaped) > 3:
        _shaped.popitem(last=False)
    return got


def canon(kind):
    """The kind as kept: an old name brought to its new one, '' for none."""
    if not kind:
        return ''
    kind = ALIASES.get(kind, kind)
    if kind in KINDS or (kind.startswith(FILE) and os.path.isfile(kind[len(FILE):])):
        return kind
    return ''


def name(kind):
    kind = canon(kind)
    if kind.startswith(FILE):
        return os.path.splitext(os.path.basename(kind[len(FILE):]))[0]
    return KINDS[kind][2] if kind in KINDS else "Off"


def _blur_wrap(a, sigma):
    import cv2
    pad = int(sigma * 3) + 1
    p = np.pad(a, pad, mode='wrap')
    return cv2.GaussianBlur(p, (0, 0), sigma)[pad:-pad, pad:-pad]


def _own_maps(path):
    """Your own canvas photo as (relief, height): its brightness, high-passed."""
    import cv2
    data = np.fromfile(path, np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise ValueError(f"not a picture: {path}")
    side = min(img.shape[:2])
    img = img[:side, :side]                     # square (a tile)
    if side > 2048:
        img = cv2.resize(img, (2048, 2048), interpolation=cv2.INTER_AREA)
    L = img.astype(np.float32) / 255.0
    hp = L - _blur_wrap(L, max(4.0, L.shape[0] / 100.0))
    hp /= hp.std() + 1e-6
    relief = np.clip(128.0 + np.clip(hp, -3, 3) * 40.0, 0, 255).astype(np.uint8)
    lo, hi = np.percentile(hp, 1), np.percentile(hp, 99)
    height = np.clip((hp - lo) / max(1e-6, hi - lo) * 255.0, 0, 255).astype(np.uint8)
    return relief, height


def _load(kind):
    kind = canon(kind)
    got = _maps.get(kind)
    if got is None:
        import cv2
        if kind.startswith(FILE):
            got = _own_maps(kind[len(FILE):])
        else:
            asset = KINDS[kind][3]
            relief = cv2.imdecode(np.fromfile(os.path.join(HERE, f'{asset}_relief.jpg'), np.uint8),
                                  cv2.IMREAD_GRAYSCALE)
            height = cv2.imdecode(np.fromfile(os.path.join(HERE, f'{asset}_height.jpg'), np.uint8),
                                  cv2.IMREAD_GRAYSCALE)
            if relief is None or height is None:
                raise FileNotFoundError(f"canvas texture missing: {asset}")
            got = (relief, height)
        _maps[kind] = got
    return got


def tile_px(kind, long_side):
    """One texture tile's side in picture px, on a sheet *long_side* px long."""
    kind = canon(kind)
    if kind.startswith(FILE):
        return float(_load(kind)[0].shape[0]) * float(long_side) / FILE_TILE
    across, per_tile = KINDS.get(kind, KINDS['canvas'])[:2]
    return float(long_side) * per_tile / across


def thread_px(kind, long_side):
    """A thread's width in picture px (what the fading goes by)."""
    kind = canon(kind)
    if kind.startswith(FILE):
        return tile_px(kind, long_side) / 150.0
    return float(long_side) / KINDS.get(kind, KINDS['canvas'])[0]


def fade(thread_device):
    """0..1: how much of the weave shows, its threads *thread_device* device px wide."""
    lo, hi = FADE
    return max(0.0, min(1.0, (thread_device - lo) / (hi - lo)))


def _level(full, wanted):
    """The copy's side for a tile shown *wanted* device px: the full map, or
    halved down to the first not smaller than it (never under MIN_TILE)."""
    size = full
    while size // 2 >= max(MIN_TILE, wanted):
        size //= 2
    return size


def tile(kind, device_px, strength):
    """The weave as light and shade to lay over the canvas for one tile shown
    *device_px* device px: a premultiplied ARGB32 QImage (a copy about that
    size, see _level); *strength* 0..100. Kept."""
    import cv2
    kind = canon(kind)
    relief = _surfaced(kind)[0]
    size = _level(relief.shape[0], device_px)
    key = (kind, size, int(strength), SURFACE)
    image = _tiles.get(key)
    if image is not None:
        _tiles.move_to_end(key)
        return image
    r = relief if size == relief.shape[0] else cv2.resize(relief, (size, size), interpolation=cv2.INTER_AREA)
    s = (r.astype(np.float32) - 128.0) / 128.0
    a = np.clip(np.abs(s) * (strength / 100.0) * RELIEF_GAIN, 0.0, 1.0)
    a8 = (a * 255.0 + 0.5).astype(np.uint8)
    light = np.where(s > 0, a8, 0).astype(np.uint8)         # white, premultiplied: its alpha
    out = np.empty((size, size, 4), np.uint8)
    out[..., 0] = out[..., 1] = out[..., 2] = light
    out[..., 3] = a8
    image = QImage(out.data, size, size, size * 4, QImage.Format_ARGB32_Premultiplied).copy()
    _tiles[key] = image
    while len(_tiles) > 8:
        _tiles.popitem(last=False)
    return image


def swatch(kind, w, h, base=(150, 160, 175), strength=85):
    """A little picture of the canvas (*w* x *h*, ~2.5 px a thread) for a button."""
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QBrush, QColor, QPainter, QTransform
    img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
    img.fill(QColor(*base))
    kind = canon(kind)
    if kind:
        threads = KINDS[kind][1] if kind in KINDS else 150
        side = threads * 2.5                    # device px a tile
        t = tile(kind, side, strength)
        brush = QBrush(t)
        brush.setTransform(QTransform.fromScale(side / t.width(), side / t.width()))
        p = QPainter(img)
        p.fillRect(QRectF(0, 0, w, h), brush)
        p.end()
    return img


# -- the canvas's tooth: thin paint breaks up on the threads ----------------
#
# A real canvas has tooth: thin paint (a glaze, a brush running dry, a soft
# edge) catches only on the raised threads and leaves the gaps between them
# bare; thick paint fills them. Per pixel of a layer's paint, with h the
# canvas's height there (0 gap .. 1 top of a thread) and g the strength:
#
#     alpha' = clip((1 + g) * alpha - g * (1 - h))
#
# Solid paint (alpha 1) stays solid everywhere; alpha 0.5 at g 0.9 lies from
# ~0.05 in the gaps to ~0.95 on the threads; a faint scrape only on the tops.
# The colour (premultiplied) goes with the alpha. One OpenCV pass each.

def height_tile(kind, n):
    """(n, n) uint8: the canvas's height, 0..255, one texture tile. Kept."""
    import cv2
    kind = canon(kind)
    full = _surfaced(kind)[1]
    n = max(MIN_TILE, min(full.shape[0], int(n)))
    key = (kind, n, SURFACE)
    got = _heights.get(key)
    if got is None:
        got = full if n == full.shape[0] else cv2.resize(full, (n, n), interpolation=cv2.INTER_AREA)
        _heights[key] = got
        while len(_heights) > 6:
            _heights.popitem(last=False)
    else:
        _heights.move_to_end(key)
    return got


def tooth_gain(strength):
    """g for the weave's Strength (0..100): Subtle ~0.5, Medium ~0.9, Strong ~1.4."""
    return max(0.0, float(strength)) / 100.0 * 1.65


def heights_for(kind, tile_side, origin, to_device, box):
    """The canvas's height (uint8) under each device pixel of *box* (x, y, w,
    h): a texture tile *tile_side* picture px a side, starting at *origin*
    (picture px, the region's corner), *to_device* a QTransform picture ->
    device. Through any turn or scale (the tile wraps round)."""
    import cv2
    from PySide6.QtGui import QTransform
    x, y, w, h = box
    dev = tile_side * math.sqrt(abs(to_device.determinant()))
    tile_ = height_tile(kind, _level(_load(kind)[1].shape[0], dev))
    n = tile_.shape[0]
    f = tile_side / n                       # picture px per tile px
    tile_to_device = QTransform(f, 0, 0, f, origin[0], origin[1]) * to_device \
        * QTransform.fromTranslate(-x, -y)
    back, ok = tile_to_device.inverted()
    if not ok:
        return None
    M = np.float64([[back.m11(), back.m21(), back.dx()],
                    [back.m12(), back.m22(), back.dy()]])
    return cv2.warpAffine(tile_, M, (int(w), int(h)), flags=cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_WRAP)


def apply_tooth_deep(px, h8, gain):
    """apply_tooth for 16 bits a channel: *px* (h, w, 4) uint16, premultiplied
    R G B A, changed in place - the same sum, unrounded until the end."""
    f32 = np.float32
    a = px[..., 3].astype(f32) * f32(1.0 / 65535.0)
    h = h8.astype(f32) * f32(1.0 / 255.0)
    a2 = np.clip((1.0 + gain) * a - gain * (1.0 - h), 0.0, 1.0)
    ratio = np.where(a > 0, a2 / np.maximum(a, f32(1e-6)), 0.0)
    top = a2 * f32(65535.0)
    for c in range(3):
        px[..., c] = np.minimum(px[..., c].astype(f32) * ratio, top) + 0.5      # (never past the alpha)
    px[..., 3] = top + 0.5


def apply_tooth(px, h8, gain):
    """Thin paint off the gaps: *px* (h, w, 4) uint8 premultiplied BGRA,
    changed in place; *h8* the heights under it (see heights_for)."""
    import cv2
    a = np.ascontiguousarray(px[..., 3])
    a2 = cv2.addWeighted(a, 1.0 + gain, h8, gain, -255.0 * gain)     # (saturates to 0..255)
    ratio = cv2.divide(a2, a, scale=100.0)          # a2 / a, in hundredths (<= 100 (1 + g))
    rgb = np.ascontiguousarray(px[..., :3])
    rgb = cv2.multiply(rgb, cv2.merge([ratio, ratio, ratio]), scale=0.01)
    rgb = cv2.min(rgb, cv2.merge([a2, a2, a2]))     # premultiplied: never past the alpha
    px[..., :3] = rgb
    px[..., 3] = a2
