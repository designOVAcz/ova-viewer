"""⛰ Impasto: paint with body, lit like relief (as Rebelle's bristle impasto).

A layer's paint is turned into a height map and lit from one side, so its
strokes stand up from the canvas: ridges and grooves along the bristles, a
raised rim where the paint was pushed to a stroke's edge. The height comes
from the paint itself - no second drawing of every mark:

  * body    - where there is paint (its coverage);
  * grooves - the fine streaks in the paint (bristle gaps, the colour each
              bristle carried): the paint's brightness minus a blur of it;
  * edges   - a rim just inside each stroke's outline (Rebelle's "Edges"):
              coverage its own wider blur has not caught up with.

Lighting: a normal from the height's slopes (Sobel), diffuse light from
*light* degrees and 45° up, and a Blinn-Phong highlight for gloss. Flat
paint keeps its colour exactly; only slopes darken or catch the light.

Speed: OpenCV does the two blurs (8-bit, fast); everything else is one
fused pass per pixel - an OpenCL kernel on the app's GPU (see use_gpu), or
numpy on the CPU - and only over the part of the layer that has paint.
Callers cache the result: it is redone only when the layer's paint, the
settings or the zoom change. (Every step as its own OpenCV call, even on
the GPU, took ~300 ms for a full-screen layer: memory, not arithmetic.)
"""

import math

import numpy as np
from PySide6.QtGui import QImage

try:
    import cv2
except Exception:           # pragma: no cover
    cv2 = None

# (what a layer gets when Impasto is ticked - the user's own choice, 2026-12-16: a
# low relief with a clear rim, lit from below, matt. Before: 50 / 60 / 35 / 6 / 225 / 25.
# A layer keeps the settings it was given: these are only where it starts.)
DEFAULTS = {
    'depth': 35,        # % how high the paint stands
    'grooves': 0,       # % bristle grooves / streak relief
    'edges': 62,        # % raised rim along stroke edges
    'edge_width': 6,    # picture px: how wide that rim is
    'light': 91,        # degrees the light comes from (0 right, 90 below, 225 top left)
    'gloss': 0,         # % wet highlight
    # (2026-12-19, after Kala Paint's impasto: paint that lies in the canvas, casts a shadow)
    'canvas': 50,       # % the canvas's threads standing in thin paint's relief
    'shadow': 35,       # % the shadow thick paint casts, away from the light
    'wet': 0,           # % the fine relief run together, as in wet paint
    'cover': 85,        # % how much of the canvas's weave thick paint hides
    # (2026-12-20) thin paint is not opaque: a scumble, a dry brush's trail, a
    # stroke's thin end let what is under them show; thick paint covers
    'show': 0,          # % show-through of thin paint (0: all paint as opaque as laid)
}

WEAVE = 0.5             # thickness the threads stand at Canvas 100 %
SHADOW = 0.55           # how dark a full shadow is at Shadow 100 %
REACH = 16.0            # a shadow's length, in px of the thickness map, per unit of thickness at Depth 100 %
MELT = 0.9              # how much of the fine relief Wet 100 % takes
STREAK = 0.0            # the slope a streak of colour gives per unit of lightness, Grooves and Depth 100 %

# Heavy oil, with the brush's Body up. (2027-01-01: quieter than it was - the first one, after
# Kala Paint's impasto video, stood too high and glinted on every ridge: embossed foil.)
THICK_OIL = {'depth': 85, 'grooves': 50, 'edges': 30, 'edge_width': 5, 'light': 225, 'gloss': 40,
             'canvas': 50, 'cover': 90, 'shadow': 40, 'wet': 15, 'show': 50}
# ... as it was until then: a layer still set exactly so gets the look above (current_look)
_THICK_OIL_OLD = {'depth': 120, 'grooves': 75, 'edges': 60, 'edge_width': 5, 'light': 225, 'gloss': 60,
                  'canvas': 50, 'cover': 90, 'shadow': 60, 'wet': 0, 'show': 50}

VARY = 1.0              # how uneven the grain, the rims and the gloss are over the picture (0: the same everywhere)
TINT = 1.0              # how much the relief changes the paint's colour: crests richer, furrows deeper (0: not)
SHEEN = 0.55            # gloss: the broad soft sheen over the paint's forms (as GpuView._IMPASTO_FRAG's)
GLINT = 0.45            # ... and the sparkle on the crests that stand out


def current_look(settings):
    """*settings* (a layer's impasto, or None) - where they are a look's old
    values untouched, that look as it is now; else the same."""
    if not isinstance(settings, dict):
        return settings
    full = dict(DEFAULTS, **settings)
    if all(full.get(k) == v for k, v in dict(DEFAULTS, **_THICK_OIL_OLD).items()):
        return dict(full, **THICK_OIL)
    return settings


SHINE = 40.0            # highlight tightness
SHOW_THIN = 0.02        # Show-through: paint this thin (its thickness) shows what is under it most ...
SHOW_FULL = 0.30        # ... and from this thick on covers (a Body 100 stroke stands ~0.5)
SHOW_MOST = 0.85        # ... at 100 %: the thinnest paint this transparent (a glaze still tints)

_KERNEL = r"""
inline float height_at(__global const uchar4 *src, __global const uchar *ab,
                       __global const uchar *gb, int i, float kg, float ke)
{
    uchar4 p = src[i];
    float a = p.w * (1.0f / 255.0f);
    float g = (0.114f * p.x + 0.587f * p.y + 0.299f * p.z) * (1.0f / 255.0f);
    float rim = fmax(a - ab[i] * (1.0f / 255.0f), 0.0f) * a;
    return a + kg * (g - gb[i] * (1.0f / 255.0f)) + ke * rim;
}

__kernel void impasto(__global const uchar4 *src, __global const uchar *ab,
                      __global const uchar *gb, __global uchar4 *dst,
                      const int w, const int h, const float kg, const float ke,
                      const float bump, const float lx, const float ly, const float lz,
                      const float hx, const float hy, const float hz,
                      const float gloss, const float flat_spec)
{
    int x = get_global_id(0), y = get_global_id(1);
    if (x >= w || y >= h) return;
    int i = y * w + x;
    uchar4 p = src[i];
    if (p.w == 0) { dst[i] = p; return; }
    int xm = max(x - 1, 0), xp = min(x + 1, w - 1);
    int ym = max(y - 1, 0), yp = min(y + 1, h - 1);
    float h00 = height_at(src, ab, gb, ym * w + xm, kg, ke);
    float h10 = height_at(src, ab, gb, ym * w + x,  kg, ke);
    float h20 = height_at(src, ab, gb, ym * w + xp, kg, ke);
    float h01 = height_at(src, ab, gb, y  * w + xm, kg, ke);
    float h21 = height_at(src, ab, gb, y  * w + xp, kg, ke);
    float h02 = height_at(src, ab, gb, yp * w + xm, kg, ke);
    float h12 = height_at(src, ab, gb, yp * w + x,  kg, ke);
    float h22 = height_at(src, ab, gb, yp * w + xp, kg, ke);
    float gx = ((h20 + 2.0f * h21 + h22) - (h00 + 2.0f * h01 + h02)) * bump;
    float gy = ((h02 + 2.0f * h12 + h22) - (h00 + 2.0f * h10 + h20)) * bump;
    float inv = rsqrt(gx * gx + gy * gy + 1.0f);
    float nx = -gx * inv, ny = -gy * inv, nz = inv;
    float diffuse = nx * lx + ny * ly + nz * lz;
    float shade = fmax(1.0f + (diffuse - lz) / lz, 0.25f);
    float sp = fmax(nx * hx + ny * hy + nz * hz, 0.0f);
    sp = fmax(pow(sp, 40.0f) - flat_spec, 0.0f) * gloss * p.w;
    float a = (float)p.w;
    float b = fmin(p.x * shade + sp, a);
    float g = fmin(p.y * shade + sp, a);
    float r = fmin(p.z * shade + sp, a);
    dst[i] = (uchar4)((uchar)(b + 0.5f), (uchar)(g + 0.5f), (uchar)(r + 0.5f), p.w);
}
"""

_gpu = None             # the app's GPU processor (see use_gpu)
_program = None         # the kernel, built on it once
_gpu_failed = False


def use_gpu(processor):
    """Light on *processor* (GPULutProcessor - its OpenCL context and
    queue) when it is up; None for the CPU."""
    global _gpu
    _gpu = processor


def settings_key(settings):
    s = dict(DEFAULTS, **(settings or {}))
    return tuple(int(s[k]) for k in sorted(DEFAULTS))


def _array(image, write=False):
    w, h, line = image.width(), image.height(), image.bytesPerLine()
    bits = image.bits() if write else image.constBits()
    data = np.frombuffer(bits, np.uint8, count=line * h).reshape(h, line)
    return data[:, :w * 4].reshape(h, w, 4)


def _words(image, write=False):
    """A 16-bit-a-channel QImage's pixels as (h, w, 4) uint16: R G B A."""
    w, h, line = image.width(), image.height(), image.bytesPerLine()
    bits = image.bits() if write else image.constBits()
    data = np.frombuffer(bits, np.uint16, count=line * h // 2).reshape(h, line // 2)
    return data[:, :w * 4].reshape(h, w, 4)


def _params(s, scale):
    depth = s['depth'] / 100.0
    kg = 2.2 * s['grooves'] / 100.0
    ke = 2.5 * s['edges'] / 100.0
    # Slopes per picture px: the relief is laid out in picture px (the
    # blurs go with *scale*), so its slopes on the device are times *scale*
    # - a zoom in does not flatten it; zoomed out, grooves fade under a pixel.
    bump = 6.0 * depth * scale / 8.0            # / 8: Sobel's 3x3 weights
    az, el = math.radians(s['light']), math.radians(45.0)
    lx, ly, lz = math.cos(az) * math.cos(el), math.sin(az) * math.cos(el), math.sin(el)
    hx, hy, hz = lx, ly, lz + 1.0
    hn = math.sqrt(hx * hx + hy * hy + hz * hz)
    hx, hy, hz = hx / hn, hy / hn, hz / hn
    gloss = 1.6 * s['gloss'] / 100.0
    return kg, ke, bump, (lx, ly, lz), (hx, hy, hz), gloss, hz ** SHINE


def light(image, settings=None, scale=1.0, use_gpu=True):
    """*image* (premultiplied ARGB32) lit as impasto: a new QImage, same
    size and alpha. *scale*: device px per picture px, so the relief keeps
    its size and slope at any zoom."""
    if cv2 is None or image.isNull():
        return image
    s = dict(DEFAULTS, **(settings or {}))
    src = image if image.format() == QImage.Format_ARGB32_Premultiplied else \
        image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    pixels = _array(src)
    alpha8 = np.ascontiguousarray(pixels[:, :, 3])
    x, y, w, h = cv2.boundingRect(alpha8)
    out = src.copy()
    if w == 0 or h == 0:
        return out
    scale = max(0.05, float(scale))
    edge_sigma = max(0.6, s['edge_width'] * scale)
    fine_sigma = max(0.6, 2.5 * scale)
    pad = int(math.ceil(max(edge_sigma, fine_sigma) * 3)) + 2
    H, W = alpha8.shape
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1, y1 = min(W, x + w + pad), min(H, y + h + pad)
    part = np.ascontiguousarray(pixels[y0:y1, x0:x1])
    # The two blurs (8-bit: fast) ...
    a8 = np.ascontiguousarray(part[:, :, 3])
    g8 = cv2.cvtColor(part, cv2.COLOR_BGRA2GRAY)
    ab = cv2.GaussianBlur(a8, (0, 0), edge_sigma) if s['edges'] else a8
    gb = cv2.GaussianBlur(g8, (0, 0), fine_sigma) if s['grooves'] else g8
    # ... and the rest in one pass.
    lit = None
    if use_gpu:
        lit = _light_gpu(part, ab, gb, s, scale)
    if lit is None:
        lit = _light_cpu(part, ab, gb, s, scale)
    _array(out, write=True)[y0:y1, x0:x1] = lit
    return out


# -- ⛰ lit from the paint's real thickness ----------------------------------
#
# The main window lays a thickness map beside each impasto layer's colour
# (RandomImageViewer._update_height): every stroke laid again with its own
# tip, white, its opacity the paint's thickness - thick where the stroke
# starts, thinning as the brush runs dry, the hairs' gaps as real grooves,
# coats building up over each other. Lit from that, nothing comes from the
# colours (the "emboss" look: every colour edge a ridge) and strokes keep the
# shape of the brush that laid them:
#
#   * relief   - the thickness, its fine detail (hairs) by Grooves;
#   * ridges   - paint pushed up along a stroke's edges (Edges, Edge width);
#   * light    - soft (wrapped), from Light at 40° up: flat paint keeps its
#                colour exactly, slopes turn to or away from the light;
#   * hollows  - shadowed (ambient occlusion: lower than what is round them);
#   * gloss    - a wet highlight on the ridges, broken up by the relief, not
#                a plastic sheen over everything.

LIGHT_UP = math.radians(40.0)


def _height_array(height):
    """The thickness map (RGBA64 premultiplied QImage) as float32 0..1 (its alpha)."""
    w, h, line = height.width(), height.height(), height.bytesPerLine()
    data = np.frombuffer(height.constBits(), np.uint16, count=line // 2 * h).reshape(h, line // 2)
    return data[:, :w * 4].reshape(h, w, 4)[:, :, 3].astype(np.float32) * np.float32(1.0 / 65535.0)


def _waves(px, py, size, phx, phy):
    """Slow, uneven waves over the picture, 0..1 - GpuView._IMPASTO_FRAG's
    waves(). *px*, *py*: picture px (arrays)."""
    f32 = np.float32
    qx, qy = px / f32(size) + f32(phx), py / f32(size) + f32(phy)
    a = np.sin(qx + 1.7 * np.sin(qy * 0.73 + 0.5)) * np.sin(qy * 1.13 + 1.3 * np.sin(qx * 0.61 + 2.1))
    b = np.sin(qx * 2.3 + qy * 1.1 + 3.0 * a)
    return (0.5 + 0.5 * (0.6 * a + 0.4 * b)).astype(f32)


def light_height(image, height, settings=None, scale=1.0, boxes=None, into=None, threads=None, over=None,
                 origin=(0.0, 0.0)):
    """*image* (premultiplied ARGB32, a layer's colour) lit from *height*
    (its thickness map, same size). *scale*: image px per picture px.
    *boxes*: only these QRects (what changed) - the rest of *into* (the
    last lit image) kept; None: all of it. *threads*: the canvas's thread
    heights under each pixel (uint8, the image's size) - they stand in thin
    paint's relief. *over*: the weave as it is laid over the result
    afterwards (premultiplied ARGB32 QImage, the image's size) - thick paint
    is given what that takes back out. *origin*: where the image's corner is
    in the picture (picture px) - the unevenness (VARY) lies in the picture.
    Returns the lit QImage."""
    if cv2 is None or image.isNull() or height is None or height.isNull():
        return light(image, settings, scale)
    s = dict(DEFAULTS, **(settings or {}))
    # 16 bits a channel (a layer's image with "deep_layers" on): lit as deep. The
    # light itself is worked out in float; only what goes in and comes out differs -
    # its words (R G B A, 0..65535) as B G R A in the 8-bit scale, unrounded.
    deep = image.format() == QImage.Format_RGBA64_Premultiplied
    src = image if (deep or image.format() == QImage.Format_ARGB32_Premultiplied) else \
        image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    same = into is not None and boxes is not None and into.size() == src.size() and into.format() == src.format()
    out = into.copy() if same else src.copy()
    if not same:
        boxes = None
    pixels = _words(src) if deep else _array(src)
    if threads is not None and threads.shape != pixels.shape[:2]:
        threads = None
    over_px = None
    if over is not None and not over.isNull() and over.size() == src.size():
        over_px = _array(over if over.format() == QImage.Format_ARGB32_Premultiplied
                         else over.convertToFormat(QImage.Format_ARGB32_Premultiplied))
    H_all = _height_array(height)
    if H_all.shape != pixels.shape[:2]:
        # (the map is kept smaller than the colour: brought up to its size)
        H_all = cv2.resize(H_all, (pixels.shape[1], pixels.shape[0]), interpolation=cv2.INTER_LINEAR)
    Hh, Ww = H_all.shape
    scale = max(0.05, float(scale))
    fine = max(0.6, 1.6 * scale)                     # what counts as fine detail (hairs)
    edge_sigma = max(0.8, s['edge_width'] * scale)
    ao_sigma = max(1.5, 7.0 * scale)
    pad = int(math.ceil(max(edge_sigma, ao_sigma, fine) * 3)) + 3
    if boxes is None:
        a8 = ((pixels[:, :, 3] > 0).astype(np.uint8) * 255 if deep
              else np.ascontiguousarray(pixels[:, :, 3]))
        x, y, w, h = cv2.boundingRect(np.maximum(a8, (H_all > 0.002).astype(np.uint8) * 255))
        if w == 0 or h == 0:
            return out
        regions = [(x, y, w, h)]
    else:
        regions = [(b.x(), b.y(), b.width(), b.height()) for b in boxes if not b.isEmpty()]
    dst = _words(out, write=True) if deep else _array(out, write=True)
    for (x, y, w, h) in regions:
        x0, y0 = max(0, x - pad), max(0, y - pad)
        x1, y1 = min(Ww, x + w + pad), min(Hh, y + h + pad)
        if x1 <= x0 or y1 <= y0:
            continue
        if deep:
            part = pixels[y0:y1, x0:x1][..., [2, 1, 0, 3]].astype(np.float32) * np.float32(1.0 / 257.0)
        else:
            part = np.ascontiguousarray(pixels[y0:y1, x0:x1])
        lit = _light_height_part(part, H_all[y0:y1, x0:x1], s, scale, fine, edge_sigma, ao_sigma,
                                 None if threads is None else threads[y0:y1, x0:x1],
                                 None if over_px is None else over_px[y0:y1, x0:x1],
                                 at=(origin[0] + x0 / scale, origin[1] + y0 / scale))
        # only the box itself goes back (the margin was context for the blurs)
        bx0, by0 = max(0, x) - x0, max(0, y) - y0
        bx1, by1 = min(Ww, x + w) - x0, min(Hh, y + h) - y0
        if deep:
            back = np.clip(lit[by0:by1, bx0:bx1][..., [2, 1, 0, 3]] * np.float32(257.0) + 0.5, 0, 65535)
            dst[y0 + by0:y0 + by1, x0 + bx0:x0 + bx1] = back.astype(np.uint16)
        else:
            dst[y0 + by0:y0 + by1, x0 + bx0:x0 + bx1] = lit[by0:by1, bx0:bx1]
    return out


def _shifted(a, dx, dy):
    """*a* as seen (dx, dy) px away: out[p] = a[p + (dx, dy)]."""
    M = np.float64([[1.0, 0.0, dx], [0.0, 1.0, dy]])
    return cv2.warpAffine(a, M, (a.shape[1], a.shape[0]), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                          borderMode=cv2.BORDER_REPLICATE)


def _light_height_part(part, H, s, scale, fine, edge_sigma, ao_sigma, threads=None, over=None, at=(0.0, 0.0)):
    f32 = np.float32
    a = part[:, :, 3].astype(f32) * f32(1 / 255.0)
    # nothing in real paint is the same everywhere (see GpuView._IMPASTO_FRAG)
    v_weave = v_detail = v_rim = v_gloss = f32(1.0)
    if VARY > 0:
        hh, ww = part.shape[:2]
        px = (f32(at[0]) + (np.arange(ww, dtype=f32) + f32(0.5)) / f32(scale))[None, :]
        py = (f32(at[1]) + (np.arange(hh, dtype=f32) + f32(0.5)) / f32(scale))[:, None]
        px, py = np.broadcast_to(px, (hh, ww)), np.broadcast_to(py, (hh, ww))
        k = f32(VARY)
        v_weave = np.maximum(1.0 + k * (_waves(px, py, 30.0, 0.0, 0.0) * 2.0 - 1.0), 0.0)
        v_detail = np.maximum(1.0 + k * (_waves(px, py, 20.0, 5.3, 1.9) * 1.6 - 0.8), 0.0)
        v_rim = np.maximum(1.0 + k * (_waves(px, py, 6.0, 2.7, 8.1) * 2.6 - 1.3), 0.0)
        v_gloss = np.maximum(1.0 + k * (_waves(px, py, 55.0, 9.4, 4.2) * 1.4 - 0.7), 0.0)
    # relief: the broad body of the paint, its fine detail (hairs) by Grooves
    # Paint is a paste, it runs together (see GpuView._IMPASTO_FRAG): its body
    # over several px, the brush's marks in it shallower, single specks a trace
    H_raw = H
    base = cv2.GaussianBlur(H, (0, 0), max(1.2, 5.0 * scale))
    mid = cv2.GaussianBlur(H, (0, 0), max(0.8, 2.6 * scale))
    H = cv2.GaussianBlur(H, (0, 0), max(0.6, 1.3 * scale))
    melt = f32(MELT * s['wet'] / 100.0)
    if melt > 0:
        # wet: the fine relief run together
        run = cv2.GaussianBlur(H_raw, (0, 0), max(1.5, 7.5 * scale))
        H = H + melt * (run - H)
        mid = mid + melt * (run - mid)
        base = base + melt * (run - base)
    detail = f32(0.25 + 0.9 * s['grooves'] / 100.0)
    rel = base + f32(0.75) * (mid - base) + f32(0.35) * detail * v_detail * (H - mid)
    H = mid                         # (the ridges along a stroke's edges: from the marks, not the specks)
    # ridges: paint pushed up just inside a stroke's edge
    if s['edges']:
        soft = cv2.GaussianBlur(H_raw, (0, 0), edge_sigma)
        rel += f32(1.2 * s['edges'] / 100.0) * v_rim * np.maximum(H - soft, 0) * np.minimum(H * 3.0, 1.0)
    # how thick the paint is: 0 a thin coat, lying in the weave .. 1 it fills the weave
    t = np.clip((cv2.GaussianBlur(H_raw, (0, 0), fine) - f32(0.12)) / f32(0.38), 0.0, 1.0)
    thick = t * t * (3.0 - 2.0 * t)
    if threads is not None and s['canvas']:
        # the canvas's threads stand in thin paint's relief; thick paint fills them
        rel += (f32(WEAVE * s['canvas'] / 100.0) * v_weave
                * (threads.astype(f32) * f32(1 / 255.0) - f32(0.5)) * (1.0 - thick))
    bump = f32(8.4 * s['depth'] / 100.0 * scale / 8.0)     # (as the GPU's: 4.2·depth·k per 2 px)
    gx = cv2.Sobel(rel, cv2.CV_32F, 1, 0, ksize=3, scale=float(bump), borderType=cv2.BORDER_REPLICATE)
    gy = cv2.Sobel(rel, cv2.CV_32F, 0, 1, ksize=3, scale=float(bump), borderType=cv2.BORDER_REPLICATE)
    if s['grooves'] and STREAK > 0:
        # the bristles' streaks of colour as ridges (see GpuView._IMPASTO_FRAG)
        per = max(0.3, 0.5 * scale)
        d = 0.5 * scale / per                       # half a px of the screen's thickness map, in image px
        lum = (part[:, :, 0].astype(f32) * f32(0.114) + part[:, :, 1].astype(f32) * f32(0.587)
               + part[:, :, 2].astype(f32) * f32(0.299)) / np.maximum(part[:, :, 3].astype(f32), f32(12.75))
        k = f32(STREAK * s['grooves'] / 100.0 * s['depth'] / 100.0 * per) * (0.25 + 0.75 * thick)
        for axis, (ux, uy) in enumerate(((1.0, 0.0), (0.0, 1.0))):
            fine = _shifted(lum, ux * d, uy * d) - _shifted(lum, -ux * d, -uy * d)
            wide = _shifted(lum, 3 * ux * d, 3 * uy * d) - _shifted(lum, -3 * ux * d, -3 * uy * d)
            g = np.clip(fine - wide / 3.0, -0.06, 0.06) * k
            if axis == 0:
                gx = gx + g
            else:
                gy = gy + g
    # thin paint is a film with little relief of its own, and no slope is a cliff
    # (see GpuView._IMPASTO_FRAG)
    film = 0.3 + 0.7 * thick
    gx, gy = gx * film, gy * film
    ease = 1.0 / np.sqrt(1.0 + (gx * gx + gy * gy) / f32(1.5 * 1.5))
    gx, gy = gx * ease, gy * ease
    inv = 1.0 / np.sqrt(gx * gx + gy * gy + 1.0)
    nx, ny, nz = -gx * inv, -gy * inv, inv
    az = math.radians(s['light'])
    lx, ly, lz = math.cos(az) * math.cos(LIGHT_UP), math.sin(az) * math.cos(LIGHT_UP), math.sin(LIGHT_UP)
    ndl = nx * f32(lx) + ny * f32(ly) + nz * f32(lz)
    # soft light: wrapped, so a slope away from it darkens gently, never to black
    wrap = f32(0.45)
    lit_now = np.maximum((ndl + wrap) / (1.0 + wrap), 0.0)
    lit_flat = f32((lz + 0.45) / 1.45)
    # (lit a little lighter, shaded clearly darker: see GpuView._IMPASTO_FRAG)
    turn = (lit_now - lit_flat) / lit_flat
    shade = 1.0 + np.where(turn > 0, f32(0.45), f32(0.9)) * turn
    # hollows: lower than their surroundings - grooves, gaps, valleys
    around = cv2.GaussianBlur(rel, (0, 0), ao_sigma)
    occ = np.clip((around - rel) * f32(3.0 * s['depth'] / 100.0 + 0.5), 0.0, 1.0)
    shade *= 1.0 - f32(0.38) * occ
    shade = np.clip(shade, 0.5, 1.2)
    # the relief changes the paint's own colour: what stands above its surroundings
    # richer, a furrow deeper and darker in its own colour (see GpuView._IMPASTO_FRAG)
    rgb = [part[:, :, c].astype(f32) for c in range(3)]
    tint = f32(TINT * min(1.0, s['depth'] / 60.0))
    if tint > 0:
        a255 = np.maximum(part[:, :, 3].astype(f32), f32(0.0255))
        d = (np.clip((cv2.GaussianBlur(H_raw, (0, 0), max(0.8, 1.6 * scale)) - around) * 6.0, -1.0, 1.0)
             * (0.15 + 0.85 * thick))
        pc = [np.clip(v / a255, 0.0, 1.0) for v in rgb]
        l0 = pc[0] * f32(0.114) + pc[1] * f32(0.587) + pc[2] * f32(0.299)      # (B G R)
        sat = 1.0 + f32(0.45) * tint * np.maximum(d, 0.0)
        gam = 1.0 + f32(0.7) * tint * np.maximum(-d, 0.0)
        rgb = [np.power(np.clip(l0 + (v - l0) * sat, 0.0, 1.0), gam) * part[:, :, 3].astype(f32) for v in pc]
    if s['shadow']:
        # the shadow thick paint casts: a point towards the light, standing higher
        # (the screen's shader: its thickness map is at half the picture's size)
        per = max(0.3, 0.5 * scale)                 # the map's px per picture px, as on screen
        step = scale / per                          # image px per px of that map
        reach = f32(REACH * s['depth'] / 100.0 * per)
        here = cv2.GaussianBlur(H_raw, (0, 0), max(0.6, 0.6 * step))
        flat = math.hypot(lx, ly) or 1.0
        sh = np.zeros_like(here)
        for d in (1.5, 3.0, 5.0, 8.0):
            wide = cv2.GaussianBlur(H_raw, (0, 0), max(0.6, (0.6 + 0.1 * d) * step))
            up = _shifted(wide, lx / flat * d * step, ly / flat * d * step)
            sh = np.maximum(sh, np.clip(((up - here) * reach - f32(d)) / f32(0.6 * d + 1.0), 0.0, 1.0))
        shade = shade * (1.0 - f32(SHADOW * s['shadow'] / 100.0) * sh)
    # gloss: a highlight where a ridge faces the light (half vector), its
    # strength broken up by the relief - wet paint, not a plastic sheen
    sp = None
    if s['gloss']:
        hx, hy, hz = lx, ly, lz + 1.0
        hn = math.sqrt(hx * hx + hy * hy + hz * hz)
        # The shine off the paint's own forms only, not off every thread, hair gap
        # and streak (see GpuView._IMPASTO_FRAG): the thickness a little smoothed,
        # the upper part of what stands above its surroundings, little on thin paint
        hs = cv2.GaussianBlur(H_raw, (0, 0), max(0.8, 1.6 * scale))
        sx = cv2.Sobel(hs, cv2.CV_32F, 1, 0, ksize=3, scale=float(bump), borderType=cv2.BORDER_REPLICATE)
        sy = cv2.Sobel(hs, cv2.CV_32F, 0, 1, ksize=3, scale=float(bump), borderType=cv2.BORDER_REPLICATE)
        up = np.clip((np.clip((hs - around) * 6.0 + 0.5, 0.0, 1.0) - f32(0.35)) / f32(0.40), 0.0, 1.0)
        crest = up * up * (3.0 - 2.0 * up) * (0.15 + 0.85 * thick)
        # Two things (see GpuView._IMPASTO_FRAG): a broad soft sheen over the paint's
        # forms, mostly in the paint's own colour - and a small sparkle, whiter, on
        # the crests that stand out. Neither on a glaze (see-through paint is matt).
        hb = cv2.GaussianBlur(H_raw, (0, 0), max(1.2, 4.2 * scale))
        bx = cv2.Sobel(hb, cv2.CV_32F, 1, 0, ksize=3, scale=float(bump) * 1.6, borderType=cv2.BORDER_REPLICATE)
        by = cv2.Sobel(hb, cv2.CV_32F, 0, 1, ksize=3, scale=float(bump) * 1.6, borderType=cv2.BORDER_REPLICATE)
        ndb = np.maximum((-bx * f32(hx / hn) - by * f32(hy / hn) + f32(hz / hn))
                         / np.sqrt(bx * bx + by * by + 1.0), 0.0)
        sheen = np.maximum(ndb ** f32(12) - f32((hz / hn) ** 12), 0.0) * (0.15 + 0.85 * thick)
        # the sparkle: a thin bright line where a crest's flank turns to the light
        inv2 = 1.0 / np.sqrt((sx * sx + sy * sy) * f32(1.8 * 1.8) + 1.0)
        ndh2 = np.maximum((-sx * f32(1.8 * hx / hn) - sy * f32(1.8 * hy / hn) + f32(hz / hn)) * inv2, 0.0)
        glint = np.maximum(ndh2 ** f32(90) - f32((hz / hn) ** 90), 0.0) * crest
        g = np.clip((a - f32(0.3)) / f32(0.6), 0.0, 1.0)
        k = g * g * (3.0 - 2.0 * g) * f32(1.6 * s['gloss'] / 100.0) * a * v_gloss
        sp = []
        for c in range(3):
            # (the paint's own colour, 0..1: premultiplied / alpha)
            pc = np.clip(part[:, :, c].astype(f32) / np.maximum(part[:, :, 3].astype(f32), f32(0.05 * 255.0)), 0.0, 1.0)
            sp.append((f32(SHEEN) * sheen * (1.0 - 0.65 * (1.0 - pc))
                       + f32(GLINT) * glint * (1.0 - 0.3 * (1.0 - pc))) * k * f32(255.0))
    out = part.copy()
    alpha = part[:, :, 3].astype(f32)
    keep = None
    if s.get('show'):
        # thin paint lets what is under it show (see GpuView._IMPASTO_FRAG)
        t2 = np.clip((cv2.GaussianBlur(H_raw, (0, 0), fine) - f32(SHOW_THIN)) / f32(SHOW_FULL - SHOW_THIN), 0.0, 1.0)
        keep = 1.0 - f32(SHOW_MOST * s['show'] / 100.0) * (1.0 - t2 * t2 * (3.0 - 2.0 * t2))
    cover = None
    if over is not None and s['cover']:
        # thick paint covers the canvas: what the weave laid over it afterwards
        # takes back out (see GpuView._IMPASTO_FRAG) - never past the paint's own
        # alpha here: Qt lays premultiplied images over without clamping
        wa = over[:, :, 3].astype(f32) * f32(1 / 255.0)
        cov = f32(s['cover'] / 100.0) * thick
        back = 1.0 / np.maximum(1.0 - wa, 0.2)
        cover = ((1.0 - wa * (1.0 - cov)) * back, cov * a * back)
    for c in range(3):
        v = np.minimum(rgb[c] * shade + (sp[c] if sp is not None else 0.0), alpha)
        if cover is not None:
            v = np.minimum(np.maximum(v * cover[0] - over[:, :, c].astype(f32) * cover[1], 0.0), alpha)
        if keep is not None:
            v = v * keep
        # (*part* in float - a 16-bit image's, see light_height: left unrounded)
        out[:, :, c] = np.clip(v, 0, 255) if part.dtype != np.uint8 else (np.clip(v, 0, 255) + 0.5).astype(np.uint8)
    if keep is not None:
        out[:, :, 3] = (np.clip(alpha * keep, 0, 255) if part.dtype != np.uint8
                        else (np.clip(alpha * keep, 0, 255) + 0.5).astype(np.uint8))
    return out


def _light_gpu(part, ab, gb, s, scale):
    global _program, _gpu_failed
    gpu = _gpu
    if gpu is None or _gpu_failed or not getattr(gpu, 'gpu_enabled', False):
        return None
    try:
        import random_image_viewer.constants as constants
        cl = constants.cl
        if _program is None:
            _program = cl.Kernel(cl.Program(gpu.context, _KERNEL).build(), 'impasto')
        h, w = part.shape[:2]
        mf = cl.mem_flags
        src = cl.Buffer(gpu.context, mf.READ_ONLY | mf.COPY_HOST_PTR, hostbuf=part)
        abuf = cl.Buffer(gpu.context, mf.READ_ONLY | mf.COPY_HOST_PTR, hostbuf=np.ascontiguousarray(ab))
        gbuf = cl.Buffer(gpu.context, mf.READ_ONLY | mf.COPY_HOST_PTR, hostbuf=np.ascontiguousarray(gb))
        out = np.empty_like(part)
        dst = cl.Buffer(gpu.context, mf.WRITE_ONLY, out.nbytes)
        kg, ke, bump, (lx, ly, lz), (hx, hy, hz), gloss, flat = _params(s, scale)
        f = np.float32
        _program(gpu.queue, (w, h), None, src, abuf, gbuf, dst, np.int32(w), np.int32(h),
                 f(kg), f(ke), f(bump), f(lx), f(ly), f(lz), f(hx), f(hy), f(hz),
                 f(gloss), f(flat))
        cl.enqueue_copy(gpu.queue, out, dst)
        gpu.queue.finish()
        return out
    except Exception as e:      # a driver that will not: the CPU from now on
        print(f"⛰ Impasto on the GPU failed, using the CPU: {e}")
        _gpu_failed = True
        return None


def _light_cpu(part, ab, gb, s, scale):
    kg, ke, bump, (lx, ly, lz), (hx, hy, hz), gloss, flat = _params(s, scale)
    f32 = np.float32
    a = part[:, :, 3].astype(f32) * f32(1 / 255.0)
    g = cv2.cvtColor(part, cv2.COLOR_BGRA2GRAY).astype(f32) * f32(1 / 255.0)
    height = a.copy()
    if kg:
        height += f32(kg) * (g - gb.astype(f32) * f32(1 / 255.0))
    if ke:
        height += f32(ke) * np.maximum(a - ab.astype(f32) * f32(1 / 255.0), 0) * a
    gx = cv2.Sobel(height, cv2.CV_32F, 1, 0, ksize=3, scale=bump, borderType=cv2.BORDER_REPLICATE)
    gy = cv2.Sobel(height, cv2.CV_32F, 0, 1, ksize=3, scale=bump, borderType=cv2.BORDER_REPLICATE)
    inv = 1.0 / np.sqrt(gx * gx + gy * gy + 1.0)
    nz = inv
    nx = -gx * inv
    ny = -gy * inv
    shade = np.maximum(1.0 + (nx * f32(lx) + ny * f32(ly) + nz * f32(lz) - f32(lz)) / f32(lz), 0.25)
    out = part.copy()
    alpha = part[:, :, 3].astype(f32)
    if gloss:
        sp = np.maximum(nx * f32(hx) + ny * f32(hy) + nz * f32(hz), 0)
        sp = np.maximum(sp ** f32(SHINE) - f32(flat), 0) * f32(gloss) * alpha
    else:
        sp = 0.0
    for c in range(3):
        lit = np.minimum(part[:, :, c].astype(f32) * shade + sp, alpha)
        out[:, :, c] = (lit + 0.5).astype(np.uint8)
    return out
