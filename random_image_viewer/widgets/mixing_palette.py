"""🎨 Mixing palette: a small slab to mix paint on before painting with it.

Drag with the mouse or pen: the brush colour goes down as a soft dab and,
dragged through paint already there, mixes with it like paint (Kubelka-Munk,
see pigment.py - blue and yellow make green). Shift-drag mixes only what is
there, as with a palette knife, adding no new colour. Right-click (or
Ctrl-click) takes the colour under the pointer as the brush colour.

The paint is kept between sessions (a PNG in the app's data folder). A
floating tool window: it hides with the main window like the other panels.

Signals: colour_picked(QColor) when a colour is taken off it; shown_changed(bool).
"""

import os

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QSizePolicy, QSlider, QToolButton,
                               QVBoxLayout, QWidget)

from random_image_viewer.drawing import pigment

SLAB = QColor(128, 128, 128)        # the palette itself: a neutral mid grey (values judged true on it)
SURFACE = (480, 300)                # paint px of the slab
PICKUP = 0.45                       # share of the colour under a dab the moving brush takes on per dab
OVER_WET = 0.6                      # over paint already there a dab lays only this much less: they blend
DAB_OPACITY = 0.85


def _store_path():
    base = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "OvaViewer")
    return os.path.join(base, "mixing_palette.png")


class _Slab(QWidget):
    """The surface: paint (straight colour and alpha, its own pixels) drawn over the slab."""

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        w, h = SURFACE
        self.paint = np.zeros((h, w, 4), np.float32)        # straight RGB 0..1 and alpha
        self.setMinimumSize(240, 150)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setCursor(Qt.CrossCursor)
        self.setMouseTracking(False)
        self._carried = None        # 0xRRGGBB on the brush while dragging, or None (Shift: nothing yet)
        self._last = None           # last dab, paint px
        self._dragging = False
        self._image = None

    # -- geometry: the paint is stretched over the widget
    def _to_paint(self, pos):
        w, h = SURFACE
        return (pos.x() * w / max(1, self.width()), pos.y() * h / max(1, self.height()))

    def radius(self):
        return float(self.owner.size_slider.value())

    # -- painting
    def _under(self, x, y, r):
        """(0xRRGGBB, alpha 0..1) of the paint under a disc, or (None, 0)."""
        h, w = self.paint.shape[:2]
        x0, x1 = max(0, int(x - r)), min(w, int(x + r) + 1)
        y0, y1 = max(0, int(y - r)), min(h, int(y + r) + 1)
        if x1 <= x0 or y1 <= y0:
            return None, 0.0
        part = self.paint[y0:y1, x0:x1]
        a = part[..., 3]
        total = float(a.sum())
        if total <= 1e-4:
            return None, 0.0
        # (a small area: the slab's colours are already mixed like paint
        # there - averaged over a wide one, blue and yellow side by side
        # came out grey, as light mixes)
        rgb = (part[..., :3] * a[..., None]).sum(axis=(0, 1)) / total
        r_, g_, b_ = (np.clip(rgb, 0, 1) * 255 + 0.5).astype(int)
        return (int(r_) << 16) | (int(g_) << 8) | int(b_), total / a.size

    def _dab(self, x, y):
        r = self.radius()
        under, cover = self._under(x, y, max(1.5, r * 0.3))
        if self._carried is None:
            if under is None:
                return              # Shift: nothing picked up yet, nothing to lay
            self._carried = under
        elif under is not None:
            self._carried = pigment.mix(self._carried, under, PICKUP * cover)
        h, w = self.paint.shape[:2]
        x0, x1 = max(0, int(x - r - 1)), min(w, int(x + r) + 2)
        y0, y1 = max(0, int(y - r - 1)), min(h, int(y + r) + 2)
        if x1 <= x0 or y1 <= y0:
            return
        yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
        d = np.sqrt((xx - x) ** 2 + (yy - y) ** 2) / max(1.0, r)
        a = np.clip((1.0 - d) * 3.0, 0.0, 1.0) * DAB_OPACITY      # a soft-edged dab
        c = self._carried
        part = self.paint[y0:y1, x0:x1]         # straight RGB 0..1, alpha
        old_a = part[..., 3].copy()
        new_a = a + old_a * (1.0 - a)
        # the dab's colour over what is there, mixed like paint (its share:
        # what it brings of the paint that ends up there)
        # - over wet paint a dab blends in rather than covering it, so
        # dragging yellow into blue turns it green instead of painting over it)
        laid = a * (1.0 - OVER_WET * old_a)
        share = np.where(new_a > 0, laid / np.maximum(new_a, 1e-6), 1.0).ravel()
        todo = (a.ravel() > 0.0)
        if todo.any():
            old = np.clip(part[..., :3].reshape(-1, 3)[todo] * 255.0 + 0.5, 0, 255).astype(np.uint8)
            mine = np.broadcast_to(np.array([(c >> 16) & 255, (c >> 8) & 255, c & 255], np.uint8),
                                   old.shape)
            mixed = pigment.mix_arrays(old, np.ascontiguousarray(mine), share[todo])
            flat = part[..., :3].reshape(-1, 3)
            flat[todo] = mixed.astype(np.float32) / 255.0
            part[..., :3] = flat.reshape(part.shape[0], part.shape[1], 3)
        part[..., 3] = new_a
        self._image = None
        self.update()

    def _walk(self, pos):
        x, y = self._to_paint(pos)
        if self._last is None:
            self._dab(x, y)
        else:
            lx, ly = self._last
            dist = float(np.hypot(x - lx, y - ly))
            step = max(1.0, self.radius() * 0.25)
            n = int(dist // step)
            for i in range(1, n + 1):
                t = i * step / dist
                self._dab(lx + (x - lx) * t, ly + (y - ly) * t)
            if n == 0:
                return
            x, y = lx + (x - lx) * n * step / dist, ly + (y - ly) * n * step / dist
        self._last = (x, y)

    def pick(self, pos):
        x, y = self._to_paint(pos)
        colour, cover = self._under(x, y, 3)
        if colour is None or cover < 0.05:
            return None
        return QColor((colour >> 16) & 255, (colour >> 8) & 255, colour & 255)

    def mousePressEvent(self, event):
        pos = event.position()
        if event.button() == Qt.RightButton or (event.button() == Qt.LeftButton
                                                and event.modifiers() & Qt.ControlModifier):
            colour = self.pick(pos)
            if colour is not None:
                self.owner.colour_picked.emit(colour)
            return
        if event.button() != Qt.LeftButton:
            return
        if event.modifiers() & Qt.ShiftModifier:
            self._carried = None            # mix only what is there
        else:
            brush = QColor(self.owner.brush_colour())
            self._carried = brush.rgb() & 0xFFFFFF
        self._last = None
        self._dragging = True
        self._walk(pos)

    def mouseMoveEvent(self, event):
        if self._dragging and event.buttons() & Qt.LeftButton:
            self._walk(event.position())

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            self._last = None
            self._carried = None
            self.owner.changed()

    # -- showing
    def qimage(self):
        if self._image is None:
            h, w = self.paint.shape[:2]
            pre = self.paint.copy()
            pre[..., :3] *= pre[..., 3:4]          # premultiplied for the image
            p = np.clip(pre * 255.0 + 0.5, 0, 255).astype(np.uint8)
            bgra = np.empty((h, w, 4), np.uint8)
            bgra[..., 0], bgra[..., 1], bgra[..., 2], bgra[..., 3] = p[..., 2], p[..., 1], p[..., 0], p[..., 3]
            self._image = QImage(bgra.data, w, h, w * 4, QImage.Format_ARGB32_Premultiplied).copy()
        return self._image

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), SLAB)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.drawImage(QRectF(self.rect()), self.qimage())
        p.setPen(QPen(QColor(0, 0, 0, 60), 1))
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        p.end()


class MixingPaletteWindow(QWidget):
    """A floating panel like the others (grids, real paint): frameless and
    dark, moved by its title row, resized from the lower right corner, \u2715
    puts it away."""
    colour_picked = Signal(QColor)
    shown_changed = Signal(bool)

    def __init__(self, parent=None, brush_colour=None):
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle("Mixing palette")
        self._brush_colour = brush_colour or (lambda: QColor(255, 255, 255))
        self._drag_offset = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        bg = QWidget(self)
        bg.setObjectName("mixBg")
        bg.setStyleSheet("#mixBg { background-color: #2b2d30; border: 1px solid #4a4d50;"
                         " border-radius: 8px; }")
        outer.addWidget(bg)
        inner = QVBoxLayout(bg)
        inner.setContentsMargins(10, 6, 10, 8)
        inner.setSpacing(6)

        header = QHBoxLayout()
        header.setSpacing(6)
        self._header = QLabel("\U0001f3a8 Mixing palette")
        self._header.setStyleSheet("QLabel { color: #c8c8c8; font-size: 10pt; font-weight: bold;"
                                   " padding: 2px 4px; background: transparent; }")
        self._header.setCursor(Qt.SizeAllCursor)
        self._header.setToolTip("Drag to move")
        header.addWidget(self._header)
        dab = QLabel("Dab")
        dab.setStyleSheet("QLabel { color: #b7bcc1; font-size: 9pt; background: transparent; }")
        header.addWidget(dab)
        from random_image_viewer.widgets.clickable_slider import ClickableSlider
        self.size_slider = ClickableSlider(Qt.Horizontal)
        self.size_slider.setRange(4, 60)
        self.size_slider.setValue(18)
        self.size_slider.setToolTip("The dab's size on the palette")
        header.addWidget(self.size_slider, 1)
        clear = QToolButton()
        clear.setText("\U0001f9fd Clean")
        clear.setToolTip("Wipe the palette clean")
        clear.setStyleSheet(
            "QToolButton { color: #c8cacd; background: #232528; border: 1px solid #3c3f43;"
            " border-radius: 4px; padding: 1px 6px; min-height: 0; font-size: 9pt; }"
            "QToolButton:hover { border-color: #6b7078; }")
        clear.clicked.connect(self.clear)
        header.addWidget(clear)
        close = QToolButton()
        close.setText("\u2715")
        close.setFixedSize(18, 18)
        close.setToolTip("Put the mixing palette away (your mixes are kept)")
        close.setStyleSheet(
            "QToolButton { color: #c8c8c8; background: transparent; border: none;"
            " font-weight: bold; font-size: 10pt; padding: 0px; }"
            "QToolButton:hover { color: #fff; background: #c54040; border-radius: 3px; }")
        close.clicked.connect(self.close)
        header.addWidget(close)
        inner.addLayout(header)

        self.slab = _Slab(self)
        inner.addWidget(self.slab, 1)
        foot = QHBoxLayout()
        hint = QLabel("Drag: lay the brush colour and mix \u00b7 Shift-drag: mix only what is there "
                      "\u00b7 Right-click: take the colour")
        hint.setWordWrap(True)
        hint.setStyleSheet("QLabel { color: #8d9298; font-size: 8pt; background: transparent; }")
        foot.addWidget(hint, 1)
        from PySide6.QtWidgets import QSizeGrip
        grip = QSizeGrip(bg)
        grip.setFixedSize(14, 14)
        grip.setToolTip("Drag to resize")
        grip.setStyleSheet("QSizeGrip { background: transparent; }")   # (drew a dark square)
        foot.addWidget(grip, 0, Qt.AlignBottom | Qt.AlignRight)
        inner.addLayout(foot)
        self.resize(480, 360)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(1500)
        self._save_timer.timeout.connect(self.save)
        self.load()

    # -- moved by the title row
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            from random_image_viewer.widgets.title_drag import on_title_row
            self._drag_offset = (event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                                 if on_title_row(self, self._header, event) else None)
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event):
        self._drag_offset = None

    def brush_colour(self):
        return self._brush_colour()

    def changed(self):
        self._save_timer.start()

    def clear(self):
        self.slab.paint[:] = 0.0
        self.slab._image = None
        self.slab.update()
        self.changed()

    def save(self):
        try:
            path = _store_path()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            self.slab.qimage().save(path)
        except Exception as e:
            print(f"🎨 mixing palette not saved: {e}")

    def load(self):
        path = _store_path()
        if not os.path.isfile(path):
            return
        img = QImage(path)
        w, h = SURFACE
        if img.isNull() or img.width() != w or img.height() != h:
            return
        img = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        line = img.bytesPerLine()
        a = np.frombuffer(img.constBits(), np.uint8, count=line * h).reshape(h, line)[:, :w * 4]
        a = a.reshape(h, w, 4).astype(np.float32) / 255.0
        alpha = np.maximum(a[..., 3], 1e-6)
        self.slab.paint[..., 0] = np.clip(a[..., 2] / alpha, 0, 1)      # back to straight colour
        self.slab.paint[..., 1] = np.clip(a[..., 1] / alpha, 0, 1)
        self.slab.paint[..., 2] = np.clip(a[..., 0] / alpha, 0, 1)
        self.slab.paint[..., 3] = a[..., 3]
        self.slab._image = None

    def closeEvent(self, event):
        self.save()
        super().closeEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self.shown_changed.emit(True)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.shown_changed.emit(False)
