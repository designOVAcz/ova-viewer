"""Passes: the picture read one way at a time (its values, its big colour
shapes, how far things are ...), each made into a picture that goes onto a
layer of its own - a study aid beside the reference, as the edges are.

Every function here takes the picture as an RGB uint8 array (h, w, 3) and
gives an RGBA uint8 array (h, w, 4), opaque. They are made once, when asked
for; nothing here runs while painting.

Depth is the one pass that is not arithmetic on the colours: it comes from
a small neural network (Depth Anything V2 Small, Apache-2.0) run by OpenCV.
Its file (99 MB) is not shipped with the app: it is fetched once, after the
user agrees, into the user's data folder (see model_path, Fetch).
"""
import hashlib
import os
import threading
import urllib.request

import numpy as np

# (key, name in the menu, what it is for). None: a divider.
PASSES = (
    ('edges', "Edges", "Only the lines, on transparency"),
    None,
    ('values', "Values", "The picture in greys: how light or dark each part is"),
    ('values2', "Light and shadow (2 values)", "The two big shapes: what is lit, what is not"),
    ('values3', "3 values", "Light, middle and dark as flat shapes"),
    ('values5', "5 values", "Five flat greys"),
    None,
    ('blocks', "Colour blocks", "The picture in a few flat colours: its big shapes"),
    ('saturation', "Saturation", "White where the colour is strong, black where it is grey"),
    ('temperature', "Warm and cool", "Orange where the colour is warm, blue where it is cool"),
    None,
    ('depth', "Depth", "White is near, black is far (needs the depth model, fetched once)"),
    ('planes', "Depth planes (3)", "Foreground, middle and background as three flat greys"),
    ('normals', "Normals", "Which way each surface faces, as a normal map"),
)
NAMES = {p[0]: p[1] for p in PASSES if p}
NEEDS_DEPTH = {'depth', 'planes', 'normals'}

MODEL_URL = ("https://huggingface.co/onnx-community/depth-anything-v2-small/"
             "resolve/main/onnx/model.onnx")
MODEL_FILE = "depth_anything_v2_small.onnx"
MODEL_BYTES = 99060839
MODEL_SHA256 = "afb6a5c28f3b6bf1618c6e43f02073ef9dfdc70e937502d51603e57b0a1df10c"
DEPTH_SIDE = 770            # the long side the network sees (a multiple of 14 is taken)


# ── arithmetic passes ────────────────────────────────────────────

def _opaque(rgb):
    h, w = rgb.shape[:2]
    out = np.empty((h, w, 4), np.uint8)
    out[..., :3] = rgb
    out[..., 3] = 255
    return out


def _grey(g):
    return _opaque(np.repeat(g[..., None], 3, axis=2))


def _soft(img, part=400.0):
    """*img* blurred just enough to lose the detail and keep the shapes."""
    import cv2
    sigma = max(1.0, max(img.shape[:2]) / part)
    return cv2.GaussianBlur(img, (0, 0), sigma)


def _centres(samples, k):
    """k-means over *samples* (n, d) float32: the k centres."""
    import cv2
    if len(samples) > 20000:
        step = len(samples) // 20000
        samples = samples[::step]
    k = min(k, len(samples))
    cv2.setRNGSeed(7)                   # the same picture gives the same pass
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.2)
    _, _, centres = cv2.kmeans(np.ascontiguousarray(samples, np.float32), k, None, crit, 3,
                               cv2.KMEANS_PP_CENTERS)
    return centres


def _steps(g, k):
    """The greys *g* (h, w) uint8 gathered into k flat values: each the
    average of the greys it stands for."""
    centres = np.sort(_centres(g.reshape(-1, 1).astype(np.float32), k).ravel())
    edges = (centres[1:] + centres[:-1]) / 2.0
    lut = np.clip(np.rint(centres[np.digitize(np.arange(256), edges)]), 0, 255).astype(np.uint8)
    return lut[g]


def values(rgb, k=0):
    import cv2
    g = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    if k:
        g = _steps(_soft(g), k)
    return _grey(g)


def blocks(rgb, k=8):
    import cv2
    lab = cv2.cvtColor(_soft(rgb, 500.0), cv2.COLOR_RGB2LAB)
    h, w = lab.shape[:2]
    centres = _centres(lab.reshape(-1, 3).astype(np.float32), k)
    flat = cv2.cvtColor(np.clip(np.rint(centres), 0, 255).astype(np.uint8)[None], cv2.COLOR_LAB2RGB)[0]
    out = np.empty((h, w, 3), np.uint8)
    rows = max(1, 2_000_000 // max(1, w))           # a slab at a time: little memory
    for y in range(0, h, rows):
        part = lab[y:y + rows].astype(np.float32)
        # nearest centre: |x - c|^2 = |x|^2 - 2 x.c + |c|^2, and |x|^2 is the same for all
        d = part.reshape(-1, 3) @ (-2.0 * centres.T) + (centres ** 2).sum(axis=1)
        out[y:y + rows] = flat[d.argmin(axis=1)].reshape(part.shape)
    return _opaque(out)


def saturation(rgb):
    import cv2
    return _grey(cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)[..., 1])


def temperature(rgb):
    """Warm against cool: orange towards red-yellow, blue towards cyan-blue,
    stronger with the colour's strength, mid grey where there is none."""
    import cv2
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    a, b = lab[..., 1] - 128.0, lab[..., 2] - 128.0
    t = np.clip((0.45 * a + b) / 60.0, -1.0, 1.0)[..., None]     # +1 warm .. -1 cool
    grey = np.float32((128, 128, 128))
    warm, cool = np.float32((255, 140, 30)), np.float32((40, 120, 255))
    out = grey + np.maximum(t, 0) * (warm - grey) + np.maximum(-t, 0) * (cool - grey)
    return _opaque(np.clip(np.rint(out), 0, 255).astype(np.uint8))


# ── depth ────────────────────────────────────────────────────────

def models_dir():
    over = os.environ.get('OVA_MODELS_DIR')
    if over:
        return over
    from PySide6.QtCore import QStandardPaths
    base = QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation) \
        or os.path.join(os.path.expanduser('~'), '.ova_viewer')
    return os.path.join(base, 'models')


def model_path():
    return os.path.join(models_dir(), MODEL_FILE)


def depth_ready():
    try:
        return os.path.getsize(model_path()) == MODEL_BYTES
    except OSError:
        return False


_NET = None
_NET_LOCK = threading.Lock()
_LAST = [None, None]            # (key, depth) of the last picture: three passes share it


def depth_map(rgb, key=None):
    """How near each pixel is, float32 (h, w) in 0..1 (1 nearest), the size
    of *rgb*. *key* names the picture, so the next depth pass of the same
    one does not run the network again."""
    import cv2
    global _NET
    if key is not None and _LAST[0] == key and _LAST[1].shape == rgb.shape[:2]:
        return _LAST[1]
    h, w = rgb.shape[:2]
    k = DEPTH_SIDE / max(w, h)
    tw, th = max(14, round(w * k / 14) * 14), max(14, round(h * k / 14) * 14)
    x = cv2.resize(rgb, (tw, th), interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC)
    x = (x.astype(np.float32) / 255.0 - np.float32((0.485, 0.456, 0.406))) \
        / np.float32((0.229, 0.224, 0.225))
    x = np.ascontiguousarray(x.transpose(2, 0, 1)[None], np.float32)
    with _NET_LOCK:
        if _NET is None:
            _NET = cv2.dnn.readNet(model_path())
        _NET.setInput(x)
        d = np.squeeze(_NET.forward()).astype(np.float32)
    lo, hi = float(d.min()), float(d.max())
    d = (d - lo) / max(1e-6, hi - lo)
    d = np.clip(cv2.resize(d, (w, h), interpolation=cv2.INTER_CUBIC), 0.0, 1.0)
    _LAST[0], _LAST[1] = key, d
    return d


def depth(rgb, key=None):
    return _grey(np.rint(depth_map(rgb, key) * 255).astype(np.uint8))


def planes(rgb, key=None, k=3):
    g = np.rint(depth_map(rgb, key) * 255).astype(np.uint8)
    centres = np.sort(_centres(g.reshape(-1, 1).astype(np.float32), k).ravel())
    edges = (centres[1:] + centres[:-1]) / 2.0
    shade = np.rint(np.linspace(40, 230, len(centres))).astype(np.uint8)     # far dark, near light
    return _grey(shade[np.digitize(np.arange(256), edges)][g])


def normals(rgb, key=None):
    import cv2
    d = depth_map(rgb, key)
    side = max(d.shape)
    d = cv2.GaussianBlur(d, (0, 0), max(1.0, side / 700.0))
    s = side / 2.5                                  # the same slope at any picture size
    dx = cv2.Sobel(d, cv2.CV_32F, 1, 0, ksize=3) / 8.0 * s
    dy = cv2.Sobel(d, cv2.CV_32F, 0, 1, ksize=3) / 8.0 * s
    n = np.dstack((-dx, dy, np.ones_like(d)))       # x to the right, y up, z to the eye
    n /= np.linalg.norm(n, axis=2, keepdims=True)
    return _opaque(np.clip(np.rint((n * 0.5 + 0.5) * 255), 0, 255).astype(np.uint8))


def make(kind, rgb, key=None):
    """The pass *kind* of the picture *rgb*, as RGBA."""
    if kind == 'values':
        return values(rgb)
    if kind in ('values2', 'values3', 'values5'):
        return values(rgb, int(kind[-1]))
    if kind == 'blocks':
        return blocks(rgb)
    if kind == 'saturation':
        return saturation(rgb)
    if kind == 'temperature':
        return temperature(rgb)
    if kind == 'depth':
        return depth(rgb, key)
    if kind == 'planes':
        return planes(rgb, key)
    if kind == 'normals':
        return normals(rgb, key)
    raise ValueError(kind)


# ── fetching the depth model ─────────────────────────────────────

def fetch_model(progress=None, cancelled=None, url=MODEL_URL):
    """Download the depth model into model_path(). Checked by its SHA-256
    before it takes its place, so a broken or swapped file never does.
    *progress(done, total)* is called as it comes; *cancelled()* true stops.
    Raises OSError / ValueError with a readable message on failure."""
    path = model_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    part = path + '.part'
    digest = hashlib.sha256()
    done = 0
    request = urllib.request.Request(url, headers={'User-Agent': 'ova-viewer'})
    try:
        with urllib.request.urlopen(request, timeout=30) as src, open(part, 'wb') as out:
            while True:
                if cancelled is not None and cancelled():
                    raise OSError("stopped")
                chunk = src.read(1 << 18)
                if not chunk:
                    break
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if progress is not None:
                    progress(done, MODEL_BYTES)
        if done != MODEL_BYTES or digest.hexdigest() != MODEL_SHA256:
            raise ValueError("the downloaded file is not the expected model")
        os.replace(part, path)
    finally:
        if os.path.exists(part):
            try:
                os.remove(part)
            except OSError:
                pass
    return path
