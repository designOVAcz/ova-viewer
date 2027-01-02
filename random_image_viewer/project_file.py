"""💼 Ova projects (.ova): a painting saved to carry on with later.

An .ova file is a ZIP container (as Krita's .kra and OpenRaster are):

    manifest.json   what it is: the mode (◧ Studio, a sketch, a canvas under
                    the picture), the view (zoom, pan, turn, flips), every
                    layer with its settings and every mark on it, in the
                    order they were made, the 💉 palette
    picture/<name>  the picture (or the sketch's canvas) itself, as it was
                    on disk - marks sit in its pixels, so it must load just
                    the same; the project needs nothing outside it
    images/<n>.png  the pixels of image marks (📸 snapshots, Blend / Smear /
                    Push strokes, imported pictures)
    tips/<n>.png    the brush tips the strokes were made with (a tip file
                    moved or gone, the strokes still come out the same)
    thumbnail.png   the view, small - for a glance at the file
    layers/<n>.png  each layer's image as it was (its premultiplied pixels
                    exactly, as a 4-channel PNG) and the patches undo puts back - opened, the
                    layer is that image at once, not laid again stroke by
                    stroke (150 textured strokes: 17 s); undo is as quick as
                    before saving. Used only when it still matches the marks.

Marks are kept as the data they are (a stroke's stamps, a fill's outline),
not as pixels: opened again, they are laid exactly as before, at any zoom,
and undo walks back through them as it did.
"""

import hashlib
import io
import json
import os
import threading
import time
import zipfile

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QImage

FORMAT = "ova-project"
VERSION = 2         # 2: stamps as rows, layer images kept (1 still opens)
SUFFIX = ".ova"

_LAYER_FIELDS = ('name', 'visible', 'opacity', 'blend', 'effects', 'impasto', 'palette')


def is_project(path):
    return bool(path) and str(path).lower().endswith(SUFFIX)


def read_thumbnail(path, edge=None):
    """💼 The project's picture for a list / grid: its saved thumbnail.png
    (the view as it was saved), else the picture it was painted on, scaled
    so its long side is at most *edge*. A null QImage when neither reads."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize
    from PySide6.QtGui import QImageReader
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            entry = "thumbnail.png" if "thumbnail.png" in names else None
            if entry is None:
                try:
                    entry = json.loads(zf.read("manifest.json"))['picture']['entry']
                except Exception:
                    entry = None
            if entry is None or entry not in names:
                return QImage()
            data = zf.read(entry)
    except Exception:
        return QImage()
    buf = QBuffer()
    buf.setData(QByteArray(data))
    buf.open(QIODevice.ReadOnly)
    reader = QImageReader(buf)
    reader.setAutoTransform(True)
    size = reader.size()
    if edge and size.isValid() and max(size.width(), size.height()) > edge:
        k = edge / max(size.width(), size.height())
        reader.setScaledSize(QSize(max(1, round(size.width() * k)), max(1, round(size.height() * k))))
    image = reader.read()
    if image.isNull():
        return QImage()
    if entry == "thumbnail.png":
        image = _trim_margin(image)     # (the saved view: the window round the painting)
    return image


def _trim_margin(image, tolerance=10):
    """*image* without the even margin round it (the window's background
    beside the picture, the colour of its corners) - the painting alone."""
    import numpy as np
    img = image.convertToFormat(QImage.Format_RGB32)
    w, h = img.width(), img.height()
    if w < 8 or h < 8:
        return image
    a = np.frombuffer(img.constBits(), np.uint8, count=img.bytesPerLine() * h)
    a = a.reshape(h, img.bytesPerLine())[:, :w * 4].reshape(h, w, 4)[:, :, :3].astype(np.int16)
    corners = np.array([a[0, 0], a[0, -1], a[-1, 0], a[-1, -1]])
    if np.abs(corners - corners[0]).max() > tolerance:
        return image                    # no even margin: the view filled the window
    differs = np.abs(a - corners[0]).max(axis=2) > tolerance
    rows, cols = np.flatnonzero(differs.any(axis=1)), np.flatnonzero(differs.any(axis=0))
    if not len(rows) or not len(cols):
        return image
    box = QRect(int(cols[0]), int(rows[0]), int(cols[-1] - cols[0] + 1), int(rows[-1] - rows[0] + 1))
    if box.width() < w * 0.05 or box.height() < h * 0.05:
        return image                    # (a speck: keep the whole view)
    return image.copy(box)


# -- marks to JSON and back ---------------------------------------------------

_PLAIN = (int, float, str, bool)
_PATCHES_SAVED = 30     # undo patches kept in the file per layer


def _plain(x):
    """A value a row can hold: a plain one, or a tuple of plain ones."""
    if x is None or type(x) in _PLAIN:
        return True
    return type(x) is tuple and all(y is None or type(y) in _PLAIN for y in x)


def _rows(o, strict=False):
    """*o* is rows of plain values (tuples of numbers, maybe a tuple in
    them). Every row a tuple; the values of a few rows looked at - the rows
    of one list are made by the same code. *strict*: every value (a save
    tried again after json met something else)."""
    if not all(type(t) is tuple for t in o):
        return False
    n = len(o)
    look = o if strict else [o[i] for i in sorted({0, n // 4, n // 2, 3 * n // 4, n - 1})]
    return all(_plain(x) for t in look for x in t)


def _raw_image(zf, name, image):
    """*image* (premultiplied ARGB) stored exactly: its very bytes as a
    4-channel PNG (OpenCV, in C++) - PNG's row filters pack paint far
    better than deflate alone, and nothing is converted (a premultiplied
    image through an ordinary PNG loses the faint edges of soft strokes)."""
    import cv2
    import numpy as np
    if image.format() == QImage.Format_RGBA64_Premultiplied:
        # 16 bits a channel: its very words, as a 16-bit 4-channel PNG (R G B A as they lie)
        w, h = image.width(), image.height()
        arr = np.frombuffer(image.constBits(), np.uint16, count=image.bytesPerLine() * h // 2).reshape(
            h, image.bytesPerLine() // 2)[:, :w * 4].reshape(h, w, 4)
        ok, data = cv2.imencode('.png', np.ascontiguousarray(arr), [cv2.IMWRITE_PNG_COMPRESSION, 2])
        if not ok:
            raise ValueError("layer image not encoded")
        zf.writestr(name, data.tobytes(), compress_type=zipfile.ZIP_STORED)
        return {'entry': name, 'w': w, 'h': h, 'png': True, 'deep': True}
    image = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    w, h = image.width(), image.height()
    arr = np.frombuffer(image.constBits(), np.uint8).reshape(h, image.bytesPerLine())[:, :w * 4]
    ok, data = cv2.imencode('.png', np.ascontiguousarray(arr.reshape(h, w, 4)),
                            [cv2.IMWRITE_PNG_COMPRESSION, 2])
    if not ok:
        raise ValueError("layer image not encoded")
    zf.writestr(name, data.tobytes(), compress_type=zipfile.ZIP_STORED)
    return {'entry': name, 'w': w, 'h': h, 'png': True}


def _raw_height(zf, name, image):
    """⛰ An impasto layer's thickness map (16-bit premultiplied white: its
    alpha in all four) stored exactly, as a 16-bit grey PNG (all four when
    they ever differ)."""
    import cv2
    import numpy as np
    image = image.convertToFormat(QImage.Format_RGBA64_Premultiplied)
    w, h = image.width(), image.height()
    arr = np.frombuffer(image.constBits(), np.uint16, count=image.bytesPerLine() * h // 2).reshape(
        h, image.bytesPerLine() // 2)[:, :w * 4].reshape(h, w, 4)
    grey = bool((arr[..., 3] == arr[..., 0]).all() and (arr[..., 3] == arr[..., 1]).all()
                and (arr[..., 3] == arr[..., 2]).all())
    out = np.ascontiguousarray(arr[..., 3] if grey else arr)
    ok, data = cv2.imencode('.png', out, [cv2.IMWRITE_PNG_COMPRESSION, 2])
    if not ok:
        raise ValueError("thickness map not encoded")
    zf.writestr(name, data.tobytes(), compress_type=zipfile.ZIP_STORED)
    return {'entry': name, 'w': w, 'h': h, 'grey': grey}


def _read_raw_height(zf, info):
    import cv2
    import numpy as np
    arr = cv2.imdecode(np.frombuffer(zf.read(info['entry']), np.uint8), cv2.IMREAD_UNCHANGED)
    if arr is None or arr.dtype != np.uint16:
        raise ValueError("thickness map unreadable")
    if info.get('grey'):
        arr = np.repeat(arr[:, :, None], 4, axis=2)
    arr = np.ascontiguousarray(arr)
    h, w = arr.shape[:2]
    return QImage(arr.data, w, h, w * 8, QImage.Format_RGBA64_Premultiplied).copy()


def _read_raw_image(zf, info):
    import cv2
    import numpy as np
    data = zf.read(info['entry'])
    if info.get('deep'):
        arr = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
        if arr is None or arr.dtype != np.uint16 or arr.ndim != 3 or arr.shape[2] != 4:
            raise ValueError("16-bit layer image unreadable")
        arr = np.ascontiguousarray(arr)
        h, w = arr.shape[:2]
        return QImage(arr.data, w, h, w * 8, QImage.Format_RGBA64_Premultiplied).copy()
    if info.get('png'):
        arr = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
        arr = np.ascontiguousarray(arr)
        h, w = arr.shape[:2]
        return QImage(arr.data, w, h, w * 4, QImage.Format_ARGB32_Premultiplied).copy()
    image = QImage(data, info['w'], info['h'], info['bpl'], QImage.Format_ARGB32_Premultiplied)
    return image.copy()         # (its own pixels: *data* goes)


class _Writer:
    """Turns marks into JSON-able data; images and tips go into the archive."""

    def __init__(self, zf, strict=False):
        self.zf = zf
        self.images = 0
        self.tips = {}      # tip path -> entry name
        self.strict = strict    # every value of every row checked (see _rows)

    def png(self, image):
        self.images += 1
        name = f"images/{self.images:05d}.png"
        self.zf.writestr(name, _png_kept(image))
        return name

    def tip(self, path):
        """The brush tip file stored once in the archive; None for the
        built-in tips (':soft' ...) and for files no longer there."""
        if not path or path.startswith(':'):
            return None
        if path in self.tips:
            return self.tips[path]
        entry = None
        if os.path.isfile(path):
            with open(path, 'rb') as f:
                data = f.read()
            entry = "tips/" + hashlib.sha1(data).hexdigest()[:16] + os.path.splitext(path)[1].lower()
            if entry not in self.zf.namelist():
                self.zf.writestr(entry, data)
        self.tips[path] = entry
        return entry

    @staticmethod
    def _water_running():
        """A stroke of clean water saved while its paint still runs (an autosave): it has no
        paint of its own to lay as drawn - kept as a stroke that did nothing."""
        blank = QImage(1, 1, QImage.Format_ARGB32_Premultiplied)
        blank.fill(0)
        return {'image': blank, 'corners': [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0)]}

    def enc(self, o):
        from random_image_viewer.viewer.main_window import Stroke, RulerLine
        if isinstance(o, Stroke):
            return {'$': 'stroke', 'points': self.enc(list(o)), 'thickness': o.thickness,
                    'color': self.enc(o.color), 'texture': o.texture, 'tip': self.tip(o.texture),
                    'stamps': self.enc(o.stamps), 'flat': bool(getattr(o, 'flat', False)),
                    'history': getattr(o, 'history', None), 'erase': bool(getattr(o, 'erase', False)),
                    'pic_width': getattr(o, 'pic_width', None),
                    'body': float(getattr(o, 'body', 1.0) or 0.0),
                    'plough': self.enc(getattr(o, 'plough', None)),
                    'heap': float(getattr(o, 'heap', 1.0) or 0.0),
                    'comb': float(getattr(o, 'comb', 0.0) or 0.0),
                    'clip': self.enc(getattr(o, 'clip', None)),
                    # 🌊 its paint as it flowed and dried (still flowing: saved as drawn)
                    'flow': (self.enc(o.flow) if (getattr(o, 'flow', None) or {}).get('image') is not None
                             else self.enc(self._water_running()) if (getattr(o, 'flow', None) or {}).get('lift') is not None
                             else None)}
        if isinstance(o, RulerLine):
            return {'$': 'ruler', 'v': float(o), 'thickness': o.thickness, 'color': self.enc(o.color)}
        if isinstance(o, QColor):
            return {'$': 'color', 'v': o.name(QColor.HexArgb)}
        if isinstance(o, QImage):
            return {'$': 'image', 'entry': self.png(o)}
        if isinstance(o, QPointF):
            return {'$': 'point', 'v': [o.x(), o.y()]}
        if isinstance(o, tuple):
            return {'$': 'tuple', 'v': [self.enc(x) for x in o]}
        if isinstance(o, list):
            if o and _rows(o, self.strict):
                # a stroke's points / stamps: rows of plain numbers (a stamp's
                # speck colours a tuple in it) - kept as rows: one tagged
                # object each read back ~1 M of them, seconds. Handed to
                # json as they are (it writes a tuple as an array: the same
                # text as lists) - made into lists one by one, and every
                # value checked, it was 5 of an autosave's 8 s.
                return {'$': 'rows', 'v': o}
            return [self.enc(x) for x in o]
        if isinstance(o, dict):
            out = {}
            for k, v in o.items():
                if k in ('render', 'card_fields', 'card_colour'):
                    continue        # a cache of how it last looked: made again (a push not read back: left out)
                out[str(k)] = self.enc(v)
                if k == 'fill_tip' and isinstance(v, str):
                    # 🖌 a shape filled through a brush tip: the tip file kept too
                    out['fill_tip_entry'] = self.tip(v)
            return out
        if o is None or isinstance(o, (bool, int, float, str)):
            return o
        raise TypeError(f"cannot save a {type(o).__name__} in a project")


class _Reader:
    def __init__(self, zf, tip_dir):
        self.zf = zf
        self.tip_dir = tip_dir
        self.tip_paths = {}

    def tip(self, path, entry):
        """The tip as saved: its own file when it is still there and the
        same, else the copy from the archive."""
        if not entry:
            return path
        if entry in self.tip_paths:
            return self.tip_paths[entry]
        data = self.zf.read(entry)
        use = path
        if not (path and os.path.isfile(path) and _same_file(path, data)):
            os.makedirs(self.tip_dir, exist_ok=True)
            use = os.path.join(self.tip_dir, os.path.basename(entry))
            if not os.path.isfile(use):
                with open(use, 'wb') as f:
                    f.write(data)
        self.tip_paths[entry] = use
        return use

    def dec(self, o):
        from random_image_viewer.viewer.main_window import Stroke, RulerLine
        if isinstance(o, list):
            return [self.dec(x) for x in o]
        if isinstance(o, dict):
            kind = o.get('$')
            if kind is None:
                out = {k: self.dec(v) for k, v in o.items() if k != 'fill_tip_entry'}
                if 'fill_tip' in out:
                    # 🖌 its tip: the file as saved, or the copy in the project
                    out['fill_tip'] = self.tip(out['fill_tip'], o.get('fill_tip_entry'))
                return out
            if kind == 'rows':
                # (a list inside a row was a tuple: rows hold no lists)
                return [tuple(tuple(x) if type(x) is list else x for x in r) for r in o['v']]
            if kind == 'tuple':
                return tuple(self.dec(x) for x in o['v'])
            if kind == 'color':
                return QColor(o['v'])
            if kind == 'point':
                return QPointF(*o['v'])
            if kind == 'image':
                image = QImage()
                image.loadFromData(self.zf.read(o['entry']), 'PNG')
                if image.depth() == 64:
                    # (16 bits a channel: a stroke kept as pixels with the layers that deep)
                    return image.convertToFormat(QImage.Format_RGBA64_Premultiplied)
                return image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
            if kind == 'ruler':
                return RulerLine(o['v'], thickness=o.get('thickness'), color=self.dec(o.get('color')))
            if kind == 'stroke':
                stroke = Stroke(self.dec(o['points']), thickness=o.get('thickness'),
                                color=self.dec(o.get('color')),
                                texture=self.tip(o.get('texture'), o.get('tip')),
                                stamps=self.dec(o.get('stamps')), flat=bool(o.get('flat')))
                stroke.history = o.get('history')
                stroke.erase = bool(o.get('erase'))
                stroke.pic_width = o.get('pic_width')
                stroke.body = float(o.get('body', 1.0))      # (older projects: 100 %)
                plough = self.dec(o.get('plough'))
                if isinstance(plough, dict) and plough.get('scrape') is not None and plough.get('corners'):
                    plough['corners'] = [tuple(c) for c in plough['corners']]
                    stroke.plough = plough                  # ⛰ the paint it pushed
                stroke.heap = float(o.get('heap', 1.0))
                stroke.comb = float(o.get('comb', 0.0) or 0.0)      # (a stroke from before Furrows: none)
                stroke.clip = self.dec(o.get('clip'))
                flow = self.dec(o.get('flow'))
                if isinstance(flow, dict) and flow.get('image') is not None and flow.get('corners'):
                    flow['corners'] = [tuple(c) for c in flow['corners']]
                    stroke.flow = flow
                return stroke
            raise ValueError(f"unknown mark data: {kind}")
        return o


_PNG_KEPT = {}              # a mark's picture (its cacheKey) -> its PNG, as last written
_PNG_KEPT_BYTES = 192 << 20     # ... up to this much of them
_png_lock = threading.Lock()


def _png_kept(image):
    """_png_bytes(image), kept for the next save: a mark's picture (a Blend stroke, a
    snapshot) does not change once made, yet every save and every autosave encoded each of
    them again - 183 of them in one painting, 2.4 s of every autosave, the pen waiting on
    Python's lock meanwhile."""
    key = image.cacheKey()
    with _png_lock:
        got = _PNG_KEPT.get(key)
        if got is not None:
            _PNG_KEPT[key] = _PNG_KEPT.pop(key)     # (the newest last)
            return got
    data = _png_bytes(image)
    with _png_lock:
        _PNG_KEPT[key] = data
        total = sum(len(d) for d in _PNG_KEPT.values())
        while total > _PNG_KEPT_BYTES and len(_PNG_KEPT) > 1:
            total -= len(_PNG_KEPT.pop(next(iter(_PNG_KEPT))))
    return data


def _png_bytes(image):
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.WriteOnly)
    image.save(buf, 'PNG')
    buf.close()
    return bytes(data)


def _same_file(path, data):
    try:
        if os.path.getsize(path) != len(data):
            return False
        with open(path, 'rb') as f:
            return f.read() == data
    except OSError:
        return False


# -- the viewer's state ---------------------------------------------------------

def _no_progress(_fraction, _what=None):
    pass


def save_project(viewer, path, progress=None, thumbnail=True):
    """Write *viewer*'s painting to *path* (.ova). Written to a temporary
    file first and swapped in, so a failed save never spoils the last one.
    *progress*(fraction, step): told how far it got. *thumbnail* False:
    none (an autosave - on the GPU canvas it lays the whole view again)."""
    write_snapshot(snapshot(viewer, thumbnail), path, progress)


def snapshot(viewer, thumbnail=True, patches=True):
    """What a save writes, taken on the main thread in a moment: the lists
    of marks (the marks themselves do not change once made), the layer
    images copied (they are painted into), the settings. write_snapshot
    can then run in a thread of its own - an autosave of a big painting
    held the app 3-9 s, every minute or two. *patches* False: without the
    undo pieces (an autosave: less to copy and write; undo after opening
    it lays the layer again)."""
    picture = viewer.current_image
    if not picture or not os.path.isfile(picture):
        raise ValueError("no picture open to save a project of")
    label = viewer.image_label
    # (strokes laid on the graphics card ahead of the layers' images in memory:
    # the images brought up to them first - what is saved is what memory holds)
    catch_up = getattr(viewer, '_card_flush', None)
    if catch_up is not None:
        try:
            catch_up()
        except Exception as e:
            print(f"\U0001F4BC layer images not caught up before saving: {e!r}")
    layers = []
    for n, layer in enumerate(viewer.layers):
        entry = {k: getattr(layer, k, None) for k in _LAYER_FIELDS}
        if isinstance(entry.get('impasto'), dict):
            entry['impasto'] = dict(entry['impasto'])
        entry['palette'] = [[str(t), [str(c) for c in cols]] for t, cols in (entry.get('palette') or [])]
        entry['tag'] = layer.tag.name() if getattr(layer, 'tag', None) is not None else None
        entry['fill'] = layer.fill.name(QColor.HexArgb) if layer.fill is not None else None
        marks = {field: list(items) for field, items in layer.marks.items()}
        try:
            raster = _raster_snapshot(viewer, layer, patches)
        except Exception as e:
            print(f"\U0001F4BC Layer image not kept (laid again on opening): {e}")
            raster = None
        layers.append((entry, marks, raster))
    under = viewer.under_canvas
    head = {
        'format': FORMAT, 'version': VERSION,
        'saved': time.strftime("%Y-%m-%dT%H:%M:%S"),
        'app': _app_version(),
        'picture': {'entry': "picture/" + os.path.basename(picture), 'name': os.path.basename(picture),
                    'original_path': picture, 'sketch': os.path.basename(picture).startswith("sketch_")},
        'mode': {'studio': bool(viewer.studio_mode), 'image_visible': bool(viewer.image_visible),
                 'under_canvas': under.name(QColor.HexArgb) if under is not None else None,
                 'under_canvas_visible': bool(getattr(viewer, 'under_canvas_visible', True)),
                 'lines_visible': bool(getattr(viewer, 'lines_visible', True)),
                 'guides_visible': bool(getattr(viewer, 'guides_visible', True)),
                 'guides_opacity': float(getattr(viewer, 'guides_opacity', 1.0))},
        # 🧴 the real paint canvas the painting was made on (older projects: none - the app's own stays)
        'real_paint': {'weave': getattr(viewer, 'canvas_weave_set', '') or '',     # (in Look too)
                       'strength': int(getattr(viewer, 'canvas_weave_strength', 55)),
                       'scale': int(getattr(viewer, 'canvas_weave_scale', 100)),
                       'rough': int(getattr(viewer, 'canvas_roughness', 50)),
                       'tooth': bool(getattr(viewer, 'canvas_tooth', True)),
                       'sheet_color': viewer.sheet_color().name() if hasattr(viewer, 'sheet_color') else None,
                       'wet_canvas': bool(getattr(viewer, 'wet_canvas', False)),
                       'water': int(getattr(viewer, 'wet_water', 50)),
                       'dry': int(getattr(viewer, 'paint_dry_s', 0)),
                       'load': int(getattr(viewer, 'paint_load', 0))},
        'view': {'zoom': float(label.zoom_factor), 'pan': [float(label.pan_offset_x), float(label.pan_offset_y)],
                 'rotation': int(viewer.rotation_angle), 'flip_h': bool(viewer.flipped_h),
                 'flip_v': bool(viewer.flipped_v)},
        'active_layer': viewer.layers.index(viewer.active_layer),
        'layer_count': int(getattr(viewer, '_layer_count', len(layers))),
        'palette': [list(row) for row in getattr(viewer, 'snapped_rows', [])],
    }
    if hasattr(viewer, '_toon_state'):
        # 🍭 the color rules: on / off, settings, colours picked by hand
        head['color_rules'] = viewer._toon_state()
    thumb = None
    if thumbnail:
        try:
            # (the GPU canvas showing: its own frame, read back - the plain frame
            # made for a thumbnail lit a thick painting on the CPU, seconds)
            grab = getattr(viewer, '_gpu_thumb', None)
            shown = grab() if grab is not None else None
            if shown is None:
                pm = viewer._view_pixmap() if hasattr(viewer, '_view_pixmap') else label.pixmap()
                shown = pm.toImage() if pm is not None and not pm.isNull() else None
            if shown is not None and not shown.isNull():
                thumb = shown.scaled(512, 512, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        except Exception:
            thumb = None
    return {'picture': picture, 'head': head, 'layers': layers, 'thumb': thumb}


def write_snapshot(snap, path, progress=None, pause=None):
    """*snap* (see snapshot) into *path*. No viewer, no GUI: safe in a
    thread. Its slow parts let the main thread run between them: PNG
    encoding and zip compression in C without Python's lock, the marks
    turned into JSON a mark at a time (one json.dumps of all of them is one
    long call the main thread waits through). *pause*: a callable - while
    it says True (the pen at work), the writing waits between its pieces."""
    progress = progress or _no_progress
    try:
        _write_snapshot(snap, path, progress, strict=False, pause=pause)
    except TypeError:
        # (a row with something else in it, past what _rows looked at:
        # once more, every value looked at)
        _write_snapshot(snap, path, progress, strict=True, pause=pause)


def _wait_while(pause):
    """The background save giving way: painting comes first."""
    if pause is None:
        return
    while pause():
        time.sleep(0.05)


def _write_snapshot(snap, path, progress, strict, pause=None):
    import re
    picture = snap['picture']
    tmp = path + ".saving"
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        w = _Writer(zf, strict=strict)
        progress(0.02, "the picture")
        zf.write(picture, snap['head']['picture']['entry'], compress_type=zipfile.ZIP_STORED)
        raw = []            # pieces of JSON made one by one, put in at the end

        def piece(text):
            raw.append(text)
            return f"\x00RAW{len(raw) - 1}\x00"

        dumps = _dumps_in_pieces
        layers = []
        total = max(1, sum(len(items) for _e, marks, _r in snap['layers'] for items in marks.values()))
        done = 0
        count = len(snap['layers'])
        for n, (entry, marks, raster) in enumerate(snap['layers']):
            entry = dict(entry)
            entry['marks'] = {}
            for field, items in marks.items():
                if isinstance(items, list) and items and not _rows(items, strict):
                    parts = []
                    for item in items:          # a mark at a time, giving way to the pen
                        _wait_while(pause)
                        parts.append(dumps(w.enc(item)))
                    entry['marks'][field] = piece("[" + ",".join(parts) + "]")
                else:
                    _wait_while(pause)
                    coded = w.enc(items)
                    if isinstance(coded, list):
                        entry['marks'][field] = piece("[" + ",".join(dumps(x) for x in coded) + "]")
                    else:
                        entry['marks'][field] = piece(dumps(coded))
                done += len(items)
                progress(0.15 + 0.6 * done / total, f"layer {n + 1} of {count} - {entry.get('name')}")
            try:
                _wait_while(pause)
                entry['raster'] = _write_raster(zf, raster, n) if raster is not None else None
            except Exception as e:
                print(f"\U0001F4BC Layer image not kept (laid again on opening): {e}")
                entry['raster'] = None
            layers.append(entry)
        manifest = dict(snap['head'])
        manifest['layers'] = layers
        # (the same order of keys as ever: layers before active_layer)
        order = ['format', 'version', 'saved', 'app', 'picture', 'mode', 'real_paint', 'view', 'layers',
                 'active_layer', 'layer_count', 'palette', 'color_rules']
        manifest = {k: manifest[k] for k in order if k in manifest}
        progress(0.78, "packing the marks")
        text = re.sub(r'"\\u0000RAW(\d+)\\u0000"', lambda m: raw[int(m.group(1))], dumps(manifest))
        zf.writestr("manifest.json", text)
        progress(0.92, "the thumbnail")
        if snap.get('thumb') is not None:
            try:
                zf.writestr("thumbnail.png", _png_bytes(snap['thumb']))
            except Exception:
                pass
    os.replace(tmp, path)
    progress(1.0, "saved")


_PIECE_ROWS = 200       # a list longer than this goes to json in pieces of it (a hair
                        # stroke's stamp row holds every hair's colour: kB each)


def _dumps_in_pieces(o):
    """json.dumps(o, separators=(',', ':')) - the very same text - made in
    short calls. One call over a big stroke's stamps (one was 5 MB of JSON)
    holds Python's lock all through it: the app's main thread, drawing a
    frame, waited 1.8 s for an autosave in the background."""
    if isinstance(o, dict):
        return "{" + ",".join(json.dumps(str(k)) + ":" + _dumps_in_pieces(v) for k, v in o.items()) + "}"
    if isinstance(o, (list, tuple)) and len(o) > _PIECE_ROWS:
        return "[" + ",".join(json.dumps(o[i:i + _PIECE_ROWS], separators=(',', ':'))[1:-1]
                              for i in range(0, len(o), _PIECE_ROWS)) + "]"
    if isinstance(o, list) and any(isinstance(x, (dict, list)) for x in o[:1]):
        return "[" + ",".join(_dumps_in_pieces(x) for x in o) + "]"
    return json.dumps(o, separators=(',', ':'))


def _raster_snapshot(viewer, layer, with_patches=True):
    """*layer*'s image and its undo patches, copied, when the image holds
    exactly its marks now; else None (laid again on opening)."""
    raster = getattr(layer, 'raster', None) or {}
    if not raster.get('canvas') or raster.get('image') is None:
        return None
    paint = viewer._layer_paint_marks(layer)
    if raster.get('count') != len(paint) or (paint and raster.get('last') is not paint[-1][1]):
        return None
    patches = []
    # the last few undos quick after opening (each is a piece of the image)
    kept = (getattr(layer, 'canvas_patches', None) or [])[-_PATCHES_SAVED:] if with_patches else []
    for i, p in enumerate(kept):
        if p.get('key') != raster.get('key'):
            continue
        patches.append((i, p['image'].copy(), QRect(p['box']), p['count']))
    return {'image': raster['image'].copy(), 'rect': QRectF(raster['rect']), 'k': float(raster['k']),
            'count': len(paint), 'patches': patches,
            'height': _height_snapshot(layer, raster, paint, with_patches)}


def _height_snapshot(layer, raster, paint, with_patches):
    """⛰ An impasto layer's thickness map and its undo pieces, copied, when
    it holds just the marks the image does - opened, it is not laid again
    stroke by stroke (a thousand bristle strokes: 13 s), and undo after
    opening puts pieces back. None otherwise."""
    hm = getattr(layer, 'height_map', None)
    if (not getattr(layer, 'impasto', None) or not hm or hm.get('key') != raster.get('key')
            or hm.get('canvas') != (raster['image'].cacheKey() >> 32) or hm.get('count') != len(paint)
            or (paint and hm.get('last') is not paint[-1][1])):
        return None
    kept = (hm.get('patches') or [])[-_PATCHES_SAVED:] if with_patches else []
    return {'image': hm['image'].copy(), 'k': float(hm['k']),
            'patches': [(i, p['image'].copy(), QRect(p['box']), p['count']) for i, p in enumerate(kept)]}


def _write_raster(zf, snap, n):
    rect = snap['rect']
    out = _raw_image(zf, f"layers/{n:03d}.png", snap['image'])
    out.update({'rect': [float(rect.x()), float(rect.y()), float(rect.width()), float(rect.height())],
                'k': snap['k'], 'cut_exact': True, 'count': snap['count'], 'patches': []})
    for i, image, box, count in snap['patches']:
        info = _raw_image(zf, f"layers/{n:03d}_undo{i:03d}.png", image)
        info.update({'box': [box.x(), box.y(), box.width(), box.height()], 'count': count})
        out['patches'].append(info)
    height = snap.get('height')
    if height is not None:
        try:
            info = _raw_height(zf, f"layers/{n:03d}_height.png", height['image'])
            info.update({'k': height['k'], 'patches': []})
            for i, image, box, count in height['patches']:
                p = _raw_height(zf, f"layers/{n:03d}_height_undo{i:03d}.png", image)
                p.update({'box': [box.x(), box.y(), box.width(), box.height()], 'count': count})
                info['patches'].append(p)
            out['height'] = info
        except Exception as e:
            print(f"⛰ Thickness map not kept (laid again on opening): {e}")
    return out


def _load_raster(zf, entry):
    """The saved layer image (see _save_raster) read back, or None."""
    from PySide6.QtCore import QRect, QRectF
    info = entry.get('raster')
    if not info:
        return None
    try:
        out = {'image': _read_raw_image(zf, info), 'rect': QRectF(*info['rect']), 'k': info['k'],
               'count': info['count'],
               'patches': [{'image': _read_raw_image(zf, p), 'box': QRect(*p['box']), 'count': p['count']}
                           for p in info.get('patches', [])]}
    except Exception as e:
        print(f"\U0001F4BC Saved layer image unreadable (laid again): {e}")
        return None
    height = info.get('height')
    if height:
        try:
            out['height'] = {'image': _read_raw_height(zf, height), 'k': height['k'],
                             'patches': [{'image': _read_raw_height(zf, p), 'box': QRect(*p['box']),
                                          'count': p['count']} for p in height.get('patches', [])]}
        except Exception as e:
            print(f"⛰ Saved thickness map unreadable (laid again): {e}")
    return out


def load_project(viewer, path, progress=None):
    """Open the .ova at *path* in *viewer*: the picture, the mode, the layers
    and every mark, the view. Returns the picture path it opened.
    *progress*(fraction, step): told how far it got (reading is the first
    third; the layers painted again from their marks, the rest)."""
    from random_image_viewer.drawing.layers import Layer, MARK_FIELDS
    progress = progress or _no_progress
    with zipfile.ZipFile(path) as zf:
        progress(0.02, "reading the project")
        manifest = json.loads(zf.read("manifest.json"))
        if manifest.get('format') != FORMAT:
            raise ValueError("not an Ova project")
        if int(manifest.get('version', 0)) > VERSION:
            raise ValueError("made by a newer Ova Viewer - update it to open this project")
        progress(0.06, "the picture")
        data = zf.read(manifest['picture']['entry'])
        # The picture: its own file when it is still there and unchanged, else
        # the copy from the project (in the app's data folder, kept by hash).
        picture = manifest['picture'].get('original_path')
        if not (picture and os.path.isfile(picture) and _same_file(picture, data)):
            folder = os.path.join(_projects_dir(), hashlib.sha1(data).hexdigest()[:16])
            os.makedirs(folder, exist_ok=True)
            picture = os.path.join(folder, manifest['picture']['name'])
            if not (os.path.isfile(picture) and _same_file(picture, data)):
                with open(picture, 'wb') as f:
                    f.write(data)
        reader = _Reader(zf, os.path.join(_projects_dir(), "tips"))
        layers = []
        count = len(manifest['layers'])
        for n, entry in enumerate(manifest['layers']):
            progress(0.12 + 0.2 * n / max(1, count), f"reading layer {n + 1} of {count}")
            layer = Layer(entry.get('name') or "Layer")
            for k in ('visible', 'opacity', 'blend', 'effects', 'impasto'):
                if k in entry:
                    setattr(layer, k, entry[k])
            if layer.impasto:
                # (a layer still set to a look's old values gets that look as it is now)
                from random_image_viewer.drawing import impasto as _impasto
                layer.impasto = _impasto.current_look(layer.impasto)
            layer.palette = [(str(t), [str(c) for c in cols]) for t, cols in (entry.get('palette') or [])
                             if isinstance(cols, list)]     # 📸 kept numbered colours (older files: none)
            if entry.get('tag'):
                layer.tag = QColor(entry['tag'])
            layer.fill = QColor(entry['fill']) if entry.get('fill') else None
            for field in MARK_FIELDS:
                layer.marks[field] = reader.dec(entry.get('marks', {}).get(field, []))
            # A layer image saved before pushes were composed exactly has
            # their outlines baked in: such a layer is laid again instead.
            stale = (not (entry.get('raster') or {}).get('cut_exact')
                     and any(isinstance(m, dict) and m.get('cut') is not None
                             for m in layer.marks['drawn_images']))
            layer.saved_raster = None if stale else _load_raster(zf, entry)      # taken by apply_project
            layers.append(layer)
    progress(0.33, "painting the layers")
    if hasattr(viewer, '_toon_restore'):
        viewer._toon_restore(manifest.get('color_rules'))     # (older projects: none - left as is)
    viewer.apply_project(picture, manifest, layers, progress=progress)
    progress(1.0, "opened")
    return picture


def _projects_dir():
    base = os.environ.get('LOCALAPPDATA') or os.path.expanduser("~")
    return os.path.join(base, "OvaViewer", "projects")


def _app_version():
    try:
        from random_image_viewer.version import get_version
        return get_version()
    except Exception:
        return None
