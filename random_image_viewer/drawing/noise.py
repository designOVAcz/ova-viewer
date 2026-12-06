"""🌫 Noise: grain laid over pixels - the brush's Noise mode (NoiseStroke in
brushes.py, lines and shapes too) and the 🎞 Noise effect share it.

The noise is a seamless square tile (blurred in the frequency domain, so it
wraps without a seam), laid repeatedly from where the area being noised
sits in the whole: a piece of the view noised alone (the live stroke, the
effects on a changed piece) gets the very grain the whole would - no seams,
no grain swimming while it is drawn.

Kinds:
  'film'   film grain - strongest in the midtones, fading in deep shadows and
           highlights, as a photograph's grain does,
  'even'   the same everywhere (Gaussian),
  'specks' salt and pepper: scattered light and dark specks (dust, grit) -
           Amount is how many,
  'clouds' soft mottling from big to small (several octaves): a painterly,
           uneven surface rather than grain.
Size: the grain, in pixels of what is noised. Colour: 0 grey (light only)
to 100 every channel its own (coloured, like a digital camera's).
"""

import math

import numpy as np

KINDS = ('film', 'even', 'specks', 'clouds')

# How far Amount 100 % moves a value (0..1), about: one spread of the noise
_STRENGTH = {'film': 0.26, 'even': 0.2, 'clouds': 0.14}

_tiles = {}         # (kind, size, colour, seed) -> (n, n, 1 or 3) float32
_TILES_KEPT = 8
# film grain: how much of it each value carries - most in the midtones
_FILM_WEIGHT = (0.2 + 3.2 * (np.arange(256) / 255.0) * (1.0 - np.arange(256) / 255.0)).astype(np.float32)


def _fields(rng, n, channels, sigmas, weights):
    """*channels* seamless (n, n) noise fields of unit spread: white noise
    through the sum of Gaussian blurs *sigmas* (each its own unit spread,
    then weighted by *weights*) - one inverse FFT per field."""
    white = rng.standard_normal((channels, n, n)).astype(np.float32)
    if all(s <= 0.3 for s in sigmas):
        return white
    fy = np.fft.fftfreq(n).astype(np.float32)[:, None]
    fx = np.fft.rfftfreq(n).astype(np.float32)[None, :]
    f2 = fy * fy + fx * fx
    gain = np.zeros(f2.shape, np.float32)
    # (rfft's half plane: the columns past the first and the Nyquist count twice)
    twice = np.ones(f2.shape[1], np.float32)
    twice[1:(n + 1) // 2] = 2.0
    for sigma, weight in zip(sigmas, weights):
        g = (np.ones_like(f2) if sigma <= 0.3
             else np.exp(-2.0 * (math.pi ** 2) * (sigma ** 2) * f2).astype(np.float32))
        spread = math.sqrt(float((g * g * twice).sum()) / (n * n))   # its blur's spread on white noise
        gain += (weight / max(spread, 1e-6)) * g
    out = np.fft.irfft2(np.fft.rfft2(white) * gain, s=(n, n)).astype(np.float32)
    out /= np.maximum(out.std(axis=(1, 2), keepdims=True), 1e-6)
    return out


def tile(kind, size, colour, seed):
    """The noise tile: (n, n, 1) grey or (n, n, 3) coloured, float32, about
    unit spread, seamless."""
    kind = kind if kind in KINDS else 'film'
    size = max(1, min(64, int(size)))
    colour = max(0, min(100, int(colour)))
    key = (kind, size, colour, int(seed))
    kept = _tiles.get(key)
    if kept is not None:
        return kept
    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
    if kind == 'clouds':
        n = 1024 if size >= 4 else 512
        sigmas = [min(n / 6.0, 1.5 * size * 2 ** k) for k in range(5)]
        weights = [0.72 ** (4 - k) for k in range(5)]       # the big shapes lead, a little
    else:
        n = 1024 if size > 24 else 512
        sigmas, weights = [0.5 * (size - 1)], [1.0]
    fields = _fields(rng, n, 4 if colour else 1, sigmas, weights)
    if colour:
        k = colour / 100.0
        # (two unrelated fields mixed keep a unit spread)
        mix = ((1.0 - k) * fields[:1] + k * fields[1:]) / math.hypot(1.0 - k, k)
    else:
        mix = fields
    out = np.ascontiguousarray(np.moveaxis(mix, 0, -1))
    if len(_tiles) >= _TILES_KEPT:
        _tiles.pop(next(iter(_tiles)))
    _tiles[key] = out
    return out


def _laid(t, h, w, x0, y0):
    """The tile *t* repeated over an (h, w) area whose top-left sits at
    (x0, y0) in the whole: (h, w, channels) float32."""
    n = t.shape[0]
    t = np.roll(t, (-(int(y0) % n), -(int(x0) % n)), axis=(0, 1))
    return np.tile(t, (-(-h // n), -(-w // n), 1))[:h, :w]


def apply(rgb, amount, kind='film', size=1, colour=0, seed=0, origin=(0, 0)):
    """*rgb* (h, w, 3) uint8 (any channel order) with the noise laid over:
    a new uint8 array. *amount* 0..1. *origin*: where *rgb*'s top-left sits
    in the whole being noised (so a piece gets the whole's grain)."""
    amount = max(0.0, min(1.0, float(amount)))
    h, w = rgb.shape[:2]
    if amount <= 0.0 or h == 0 or w == 0:
        return rgb.copy()
    kind = kind if kind in KINDS else 'film'
    t = tile(kind, size, colour, seed)
    if kind == 'specks':
        n = _laid(t, h, w, origin[0], origin[1])
        # the field's far tails become specks: Amount is how many (to ~15 %)
        share = 0.002 + 0.15 * amount ** 1.6
        cut = math.sqrt(2.0) * _erfinv(1.0 - share)
        f = n[..., 0]                   # where: one field (grey, or partly coloured)
        out = rgb.copy()
        k = colour / 100.0
        for where, base, shift in ((f > cut, 255.0, 0.35), (f < -cut, 0.0, -0.35)):
            if not where.any():
                continue
            if k > 0:
                tint = np.clip(0.5 + 0.3 * n[where] + shift, 0.0, 1.0) * 255.0
                out[where] = np.clip((1.0 - k) * base + k * tint + 0.5, 0, 255).astype(np.uint8)
            else:
                out[where] = int(base)
        return out
    # (scaled while a tile: a quarter of a megapixel, not the whole area)
    n = _laid(t * np.float32(_STRENGTH[kind] * amount * 255.0), h, w, origin[0], origin[1])
    rgb = np.ascontiguousarray(rgb)
    try:
        import cv2
    except ImportError:
        cv2 = None
    if cv2 is not None:
        # (OpenCV: a third of numpy's time - ~35 ms a screenful, not ~100)
        if kind == 'film':
            # its weight by the value (the green channel stands for it)
            weight = cv2.LUT(np.ascontiguousarray(rgb[..., 1]), _FILM_WEIGHT.reshape(1, 256))
            n = (cv2.multiply(np.ascontiguousarray(n[..., 0]), weight)[..., None]
                 if n.shape[2] == 1 else n * weight[..., None])
        n = np.ascontiguousarray(n)
        if n.shape[2] == 1:
            n = cv2.merge([n[..., 0]] * 3)
        return cv2.add(rgb, n, dtype=cv2.CV_8U)
    if kind == 'film':
        n = n * _FILM_WEIGHT[rgb[..., 1]][..., None]
    out = rgb.astype(np.float32)
    out += n
    out += 0.5
    np.clip(out, 0.0, 255.0, out=out)
    return out.astype(np.uint8)


def apply_premultiplied(bgra, amount, kind='film', size=1, colour=0, seed=0, origin=(0, 0)):
    """apply() for premultiplied (h, w, 4) BGRA uint8: the colours
    unpremultiplied, noised, premultiplied back; alpha kept."""
    a = bgra[..., 3:4]
    if a.min() == 255:                  # (the usual: an opaque view - nothing to undo)
        out = bgra.copy()
        out[..., :3] = apply(bgra[..., :3], amount, kind, size, colour, seed, origin)
        return out
    af = a.astype(np.float32)
    straight = np.clip(bgra[..., :3].astype(np.float32) * 255.0 / np.maximum(af, 1.0) + 0.5,
                       0, 255).astype(np.uint8)
    noised = apply(straight, amount, kind, size, colour, seed, origin).astype(np.float32)
    out = np.empty_like(bgra)
    out[..., :3] = np.clip(noised * af / 255.0 + 0.5, 0, 255).astype(np.uint8)
    out[..., 3] = bgra[..., 3]
    return out


def _erfinv(y):
    """The inverse error function (Winitzki's approximation, then two Newton
    steps) - no scipy in the build."""
    y = max(-0.999999, min(0.999999, float(y)))
    a = 0.147
    ln = math.log(1.0 - y * y)
    first = 2.0 / (math.pi * a) + ln / 2.0
    x = math.copysign(math.sqrt(math.sqrt(first * first - ln / a) - first), y)
    for _ in range(2):
        err = math.erf(x) - y
        x -= err / (2.0 / math.sqrt(math.pi) * math.exp(-x * x))
    return x
