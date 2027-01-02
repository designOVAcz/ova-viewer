"""Compact inline colour picker.

A small window that drops under the colour button instead of the platform
colour dialog: a saturation/value square, a hue strip, a live preview with a
hex field, and the colours already snapped from images. Everything updates as
you drag, so picking a colour is one gesture rather than a modal round trip.

It opens as a transient picker that closes when you click elsewhere. Pin it
(📌), or drag it by its header, and it stays open on the canvas as a floating
panel — useful when you are switching colours constantly while painting.

Signals:
    color_picked(QColor)   — emitted continuously while dragging
    pinned_changed(bool)   — pin toggled
    closed()               — picker hidden
"""

from PySide6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout,
                               QLabel, QLineEdit, QSizePolicy, QToolButton)
from PySide6.QtGui import QColor, QPainter, QImage, QPen, QLinearGradient, QPainterPath, QFont
from PySide6.QtCore import Qt, Signal, QRect, QRectF, QPoint, QPointF, QEvent, QSettings, QTimer

from random_image_viewer.drawing import okhsl
from random_image_viewer import look


_HUE0 = 0.6        # the hue (OKLab, 0..1) at the field's left edge: cyan-blue,
                   # so violet, red, yellow, green follow across it


def _rgb_image(rgb):
    """(h, w, 3) sRGB 0..1 -> a QImage (copied, owns its pixels)."""
    import numpy as np
    a = np.ascontiguousarray((np.clip(rgb, 0, 1) * 255 + 0.5).astype(np.uint8))
    h, w = a.shape[:2]
    return QImage(a.data, w, h, w * 3, QImage.Format_RGB888).copy()


def _rounded(rect, radius):
    path = QPainterPath()
    path.addRoundedRect(QRectF(rect), radius, radius)
    return path


class _HueLightField(QWidget):
    """Every hue across, lightness down (white top, black bottom), at one
    saturation (_SatBar) - in OKLab (drawing/okhsl.py), so a row is one
    lightness to the eye and every colour shown can be painted."""

    changed = Signal(float, float)   # hue, lightness - both 0..1

    SCALE = 2           # worked out at half size, scaled up smooth (it is soft anyway)
    _cmax = {}          # (w, h) -> the most chroma per cell (the costly part, kept)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(204, 172)
        self.setCursor(Qt.CrossCursor)
        self._hue, self._sat, self._light = 0.08, 0.6, 0.6
        self._colour = QColor(Qt.white)
        self._cache = None
        self._cache_sat = None

    def set_state(self, hue, sat, light, colour):
        if self._cache_sat is None or abs(sat - self._cache_sat) > 1e-4:
            self._cache = None
        self._hue, self._sat, self._light = hue, sat, light
        self._colour = QColor(colour)
        self.update()

    def _grid(self):
        import numpy as np
        w, h = max(2, self.width() // self.SCALE), max(2, self.height() // self.SCALE)
        hue = ((_HUE0 + np.arange(w) / (w - 1)) % 1.0)[None, :]
        light = (1.0 - np.arange(h) / (h - 1))[:, None]
        key = (w, h)
        if key not in self._cmax:
            self._cmax[key] = okhsl.max_chroma(np.broadcast_to(light, (h, w)),
                                               np.broadcast_to(hue * 2 * np.pi, (h, w)))
        return hue, light, self._cmax[key]

    def _render(self):
        hue, light, cmax = self._grid()
        small = _rgb_image(okhsl.to_rgb(hue, self._sat, light, cmax))
        self._cache = small.scaled(self.width(), self.height(), Qt.IgnoreAspectRatio,
                                   Qt.SmoothTransformation)
        self._cache_sat = self._sat

    def _xy(self):
        x = ((self._hue - _HUE0) % 1.0) * (self.width() - 1)
        y = (1.0 - self._light) * (self.height() - 1)
        return QPointF(x, y)

    def paintEvent(self, event):
        if self._cache is None:
            self._render()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setClipPath(_rounded(self.rect(), 6))
        p.drawImage(0, 0, self._cache)
        p.setClipping(False)
        # the colour in a ring, where it is
        at = self._xy()
        p.setBrush(self._colour)
        p.setPen(QPen(QColor(0, 0, 0, 120), 3.5))
        p.drawEllipse(at, 10, 10)
        p.setPen(QPen(QColor(235, 235, 235), 2))
        p.drawEllipse(at, 10, 10)
        p.end()

    def _pick(self, pos):
        x = min(max(pos.x(), 0.0), self.width() - 1.0)
        y = min(max(pos.y(), 0.0), self.height() - 1.0)
        self._hue = (_HUE0 + x / max(1, self.width() - 1)) % 1.0
        self._light = 1.0 - y / max(1, self.height() - 1)
        self.update()
        self.changed.emit(self._hue, self._light)

    def mousePressEvent(self, event):
        self._pick(event.position())

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self._pick(event.position())


class _StepGrid(QWidget):
    """▦ The colour in steps: a 9 × 9 grid of swatches round it - the hue
    turning across (cooler left, warmer right), lighter up, darker down - at
    its saturation, in OKLab (as the field: a row is one lightness to the
    eye). Click a swatch: it is the colour, and the grid moves to stand
    round it, so you walk to the next shade or the neighbouring hue a step
    at a time. Beside it a hue strip (jump to another hue) and the step size
    1-9 (how far apart the swatches are; the wheel over the grid too).

    ◐ (grey): the swatches as their values only."""

    picked = Signal(float, float)       # hue, lightness: a swatch chosen (also while dragged over)
    hue_changed = Signal(float)         # the hue strip
    step_changed = Signal(int)          # 1..9

    N = 9
    CELL = 17
    STRIP_X, STRIP_W = 159, 13
    NUM_X = 177

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(204, self.N * self.CELL)
        self.setCursor(Qt.PointingHandCursor)
        self._hue, self._sat, self._light = 0.08, 0.6, 0.6
        self._step = 3
        self._grey = False
        self._held = None           # (hue, light) the grid stands round while a drag is on
        self._at = None             # the swatch under the drag (col, row)
        self._rgb = None            # the swatches' colours, worked out for the state shown

    # -- state -----------------------------------------------------------

    def set_state(self, hue, sat, light):
        self._hue, self._sat, self._light = hue, sat, light
        if self._held is None:
            self._rgb = None
        self.update()

    def set_step(self, step):
        self._step = max(1, min(9, int(step)))
        self._rgb = None
        self.update()

    def step(self):
        return self._step

    def set_grey(self, on):
        self._grey = bool(on)
        self._rgb = None
        self.update()

    def _steps(self):
        """(hue step in turns, lightness step) for the step size: 1 a few
        degrees and a hair of value apart, 9 the whole wheel across."""
        k = self._step
        return 5.0 * k / 360.0, 0.02 + 0.02 * k

    _LO, _HI = 0.02, 0.985      # the darkest / lightest a row goes

    def _rows(self):
        """(lightness step, the colour's row): the rows slide so that none
        runs past white or black - near either end the colour's frame moves
        off the middle instead of the top rows all coming out white. Big
        steps that cannot fit at all are squeezed to fit."""
        _dh, dl = self._steps()
        light0 = self._held[1] if self._held is not None else self._light
        n = self.N
        dl = min(dl, (self._HI - self._LO) / (n - 1))
        row = n // 2
        while row > 0 and light0 + row * dl > self._HI + 1e-6:
            row -= 1
        while row < n - 1 and light0 - (n - 1 - row) * dl < self._LO - 1e-6:
            row += 1
        return dl, row

    def _cell_hl(self, col, row):
        """The hue and lightness of the swatch at *col*, *row*."""
        hue0, light0 = self._held if self._held is not None else (self._hue, self._light)
        dh, _dl = self._steps()
        dl, mid = self._rows()
        c = self.N // 2
        # (OKLab's hue runs red, yellow, green, cyan, blue: backwards across,
        # so warmer is to the right - from a green, yellow right, cyan left)
        hue = (hue0 - (col - c) * dh) % 1.0
        light = min(self._HI, max(self._LO, light0 + (mid - row) * dl))
        return hue, light

    def _colours(self):
        if self._rgb is None:
            import numpy as np
            cols, rows = np.meshgrid(np.arange(self.N), np.arange(self.N))
            hl = [self._cell_hl(c, r) for r, c in zip(rows.ravel(), cols.ravel())]
            hue = np.array([h for h, _ in hl]).reshape(self.N, self.N)
            light = np.array([l for _, l in hl]).reshape(self.N, self.N)
            rgb = okhsl.to_rgb(hue, 0.0 if self._grey else self._sat, light)
            self._rgb = np.clip(rgb, 0.0, 1.0)
        return self._rgb

    # -- drawing ---------------------------------------------------------

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        n, cell = self.N, self.CELL
        side = n * cell
        rgb = self._colours()
        p.save()
        p.setClipPath(_rounded(QRect(0, 0, side, side), 5))
        # (no smoothing, each a pixel over its neighbours: at 150 % a cell
        # edge falls mid-pixel and showed as a pale seam)
        p.setRenderHint(QPainter.Antialiasing, False)
        for r in range(n):
            for c in range(n):
                p.fillRect(QRectF(c * cell, r * cell, cell + 1, cell + 1),
                           QColor.fromRgbF(*[float(v) for v in rgb[r, c]]))
        p.restore()
        # the colour itself, and the swatch under a drag
        mid = (n // 2, self._rows()[1])
        frames = [mid]
        if self._at is not None and self._at != mid:
            frames.append(self._at)
        for i, (c, r) in enumerate(frames):
            box = QRectF(c * cell + 1.5, r * cell + 1.5, cell - 3, cell - 3)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(0, 0, 0, 200), 2.5))
            p.drawRect(box)
            p.setPen(QPen(QColor(240, 240, 240) if i == 0 else QColor(look.highlight()), 1))
            p.drawRect(box)
        # the hue strip, the hue marked
        strip = QRectF(self.STRIP_X, 0, self.STRIP_W, side)
        grad = QLinearGradient(0, 0, 0, side)
        import numpy as np
        hues = (_HUE0 + np.linspace(0.0, 1.0, 25)) % 1.0
        cols = np.clip(okhsl.to_rgb(hues, np.full(25, 0.9), np.full(25, 0.72)), 0, 1)
        for t, c in zip(np.linspace(0.0, 1.0, 25), cols):
            grad.setColorAt(float(t), QColor.fromRgbF(*[float(v) for v in c]))
        p.fillPath(_rounded(strip, 4), grad)
        hue = self._held[0] if self._held is not None else self._hue
        y = ((hue - _HUE0) % 1.0) * (side - 1)
        p.setPen(QPen(QColor(0, 0, 0, 170), 3))
        p.drawLine(QPointF(self.STRIP_X - 1, y), QPointF(self.STRIP_X + self.STRIP_W + 1, y))
        p.setPen(QPen(QColor(245, 245, 245), 1.2))
        p.drawLine(QPointF(self.STRIP_X - 1, y), QPointF(self.STRIP_X + self.STRIP_W + 1, y))
        # the step sizes
        font = QFont(self.font())
        font.setBold(True)
        font.setPointSizeF(9.5)
        p.setFont(font)
        for k in range(1, 10):
            box = QRectF(self.NUM_X, (k - 1) * cell, self.width() - self.NUM_X, cell)
            if k == self._step:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor('#5a7be0'))
                p.drawRoundedRect(box.adjusted(1, 0.5, -1, -0.5), 3, 3)
                p.setPen(QColor(255, 255, 255))
            else:
                p.setPen(QColor('#9aa0a6'))
            p.drawText(box, Qt.AlignCenter, str(k))
        p.end()

    # -- input -----------------------------------------------------------

    def _cell_at(self, pos):
        side = self.N * self.CELL
        x = min(max(pos.x(), 0.0), side - 1.0)
        y = min(max(pos.y(), 0.0), side - 1.0)
        return int(x // self.CELL), int(y // self.CELL)

    def _part(self, pos):
        if pos.x() < self.N * self.CELL + 2:
            return 'grid'
        if pos.x() < self.NUM_X - 1:
            return 'strip'
        return 'steps'

    def _strip_hue(self, pos):
        side = self.N * self.CELL
        y = min(max(pos.y(), 0.0), side - 1.0)
        return (_HUE0 + y / max(1, side - 1)) % 1.0

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        pos = event.position()
        self._part_held = part = self._part(pos)
        if part == 'grid':
            # the grid stays put while the press lasts; it moves to stand
            # round the colour when let go
            self._held = (self._hue, self._light)
            self._drag_to(pos)
        elif part == 'strip':
            self.hue_changed.emit(self._strip_hue(pos))
        else:
            k = int(pos.y() // self.CELL) + 1
            if 1 <= k <= 9 and k != self._step:
                self.set_step(k)
                self.step_changed.emit(k)

    def _drag_to(self, pos):
        at = self._cell_at(pos)
        if at != self._at:
            self._at = at
            self.update()
            self.picked.emit(*self._cell_hl(*at))

    def mouseMoveEvent(self, event):
        if not event.buttons() & Qt.LeftButton:
            return
        part = getattr(self, '_part_held', None)
        if part == 'grid' and self._held is not None:
            self._drag_to(event.position())
        elif part == 'strip':
            self.hue_changed.emit(self._strip_hue(event.position()))

    def mouseReleaseEvent(self, event):
        self._part_held = None
        if self._held is not None:
            self._held, self._at = None, None
            self._rgb = None            # round the colour picked now
            self.update()

    def wheelEvent(self, event):
        # the wheel: the step size (up: bigger steps)
        dy = event.angleDelta().y()
        if dy:
            k = max(1, min(9, self._step + (1 if dy > 0 else -1)))
            if k != self._step:
                self.set_step(k)
                self.step_changed.emit(k)
        event.accept()


class _SatBar(QWidget):
    """Saturation, under the field: from the grey of the colour's lightness
    to the most intense the screen holds at its hue and lightness."""

    changed = Signal(float)          # saturation 0..1

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(204, 22)
        self.setCursor(Qt.CrossCursor)
        self._hue, self._sat, self._light = 0.08, 0.6, 0.6

    def set_state(self, hue, sat, light):
        self._hue, self._sat, self._light = hue, sat, light
        self.update()

    def paintEvent(self, event):
        import numpy as np
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        s = np.linspace(0.0, 1.0, 17)
        rgb = okhsl.to_rgb(np.full(17, self._hue), s, np.full(17, self._light))
        grad = QLinearGradient(0, 0, self.width(), 0)
        for t, c in zip(s, rgb):
            grad.setColorAt(float(t), QColor.fromRgbF(*[float(v) for v in np.clip(c, 0, 1)]))
        p.fillPath(_rounded(self.rect(), 5), grad)
        # the handle: a slim upright pill
        x = 4 + self._sat * (self.width() - 9)
        pill = QRectF(x - 3.5, 2, 7, self.height() - 4)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(0, 0, 0, 140), 3))
        p.drawRoundedRect(pill, 3.5, 3.5)
        p.setPen(QPen(QColor(235, 235, 235), 1.6))
        p.drawRoundedRect(pill, 3.5, 3.5)
        p.end()

    def _pick(self, pos):
        s = (min(max(pos.x(), 4.0), self.width() - 5.0) - 4.0) / max(1, self.width() - 9)
        self._sat = s
        self.update()
        self.changed.emit(s)

    def mousePressEvent(self, event):
        self._pick(event.position())

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self._pick(event.position())


class _Swatches(QWidget):
    """Clickable grid of previously used / snapped colours."""

    picked = Signal(QColor)

    CELL = 16
    GAP = 3

    def __init__(self, parent=None):
        super().__init__(parent)
        self._colors = []
        self._columns = 10
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def set_colors(self, colors):
        self._colors = [QColor(c) for c in colors][:30]
        rows = max(1, (len(self._colors) + self._columns - 1) // self._columns)
        self.setFixedSize(self._columns * (self.CELL + self.GAP),
                          rows * (self.CELL + self.GAP))
        self.update()

    def _rect_for(self, i):
        col = i % self._columns
        row = i // self._columns
        return QRect(col * (self.CELL + self.GAP), row * (self.CELL + self.GAP),
                     self.CELL, self.CELL)

    def paintEvent(self, event):
        p = QPainter(self)
        for i, c in enumerate(self._colors):
            r = self._rect_for(i)
            p.fillRect(r, c)
            p.setPen(QPen(QColor("#55595e"), 1))
            p.drawRect(r.adjusted(0, 0, -1, -1))
        p.end()

    def mousePressEvent(self, event):
        pos = event.position().toPoint()
        for i in range(len(self._colors)):
            if self._rect_for(i).contains(pos):
                self.picked.emit(self._colors[i])
                return


class _Header(QLabel):
    """Title strip that drags the picker; dragging it pins the picker."""

    dragged = Signal()

    def __init__(self, text, window, parent=None):
        super().__init__(text, parent)
        self._window = window
        self._offset = None
        self._moved = False
        self.setCursor(Qt.SizeAllCursor)
        self.setToolTip("Click: fold the panel to this row, and open it again. "
                        "Drag: move it — dragging pins it open")
        self._press = None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._offset = (event.globalPosition().toPoint()
                            - self._window.frameGeometry().topLeft())
            self._press = event.globalPosition().toPoint()
            self._moved = False
            event.accept()

    def mouseMoveEvent(self, event):
        if self._offset is not None and (event.buttons() & Qt.LeftButton):
            # (a few px of a shaky click is still a click: it folds the panel)
            if (not self._moved and self._press is not None
                    and (event.globalPosition().toPoint() - self._press).manhattanLength() < 5):
                event.accept()
                return
            pos = event.globalPosition().toPoint() - self._offset
            # 🧲 the app may pull it onto a panel (snap_hook(pos) -> pos;
            # Shift: no snapping)
            hook = getattr(self._window, 'snap_hook', None)
            if hook is not None and not (event.modifiers() & Qt.ShiftModifier):
                pos = hook(pos)
            elif hook is not None:
                hook(None)          # (not snapped)
            self._window.move(pos)
            if not self._moved:
                self._moved = True
                self.dragged.emit()
            event.accept()

    def mouseReleaseEvent(self, event):
        pressed, self._offset = self._offset is not None, None
        if self._moved:
            self._moved = False
            done = getattr(self._window, 'drag_finished', None)
            if done is not None:
                done.emit()
        elif pressed and event.button() == Qt.LeftButton:
            fold = getattr(self._window, 'set_folded', None)
            if fold is not None:
                fold(not self._window.folded())
        event.accept()


class ColorPickerPopup(QWidget):
    color_picked = Signal(QColor)
    pinned_changed = Signal(bool)
    closed = Signal()
    drag_finished = Signal()        # moved by hand (it leaves / rejoins the dock)
    # the second colour (the gradient's other end), when shown - see enable_second
    second_requested = Signal()     # its swatch clicked: pick it
    swap_requested = Signal()       # ⇄
    second_picked = Signal(QColor)  # Alt+click on a palette swatch
    eyedropper_requested = Signal(bool)     # 💉 pressed (on) / pressed again (off)
    harmony_chosen = Signal(str, list)      # a harmony of the colour picked from the wheel button
    folded_changed = Signal(bool)           # folded to its title row / opened again

    def __init__(self, parent=None):
        # A frameless tool window rather than Qt.Popup: a popup is closed by Qt
        # on any outside click, which makes pinning impossible. Click-away
        # dismissal is done here instead, and only while unpinned.
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._color = QColor("#ffffff")
        self._updating = False
        self._pinned = False
        self._anchor = None          # widget whose clicks must not dismiss us
        self._filtering = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        bg = QWidget(self)
        bg.setObjectName("pickerBg")
        bg.setStyleSheet(
            "#pickerBg { background-color: #2b2d30; border: 1px solid #4a4d50;"
            " border-radius: 8px; }"
            "QLabel { color: #c8c8c8; font-size: 9pt; }"
            "QLineEdit { background: #34363a; color: #e0e0e0; border: 1px solid #4a4d50;"
            " border-radius: 3px; padding: 1px 4px; font-size: 9pt; }"
        )
        outer.addWidget(bg)

        inner = QVBoxLayout(bg)
        inner.setContentsMargins(10, 6, 10, 10)
        inner.setSpacing(8)

        # ── header: drag handle, pin, close ──
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(2)
        self._header = header
        self._title_text = "Color"
        self._title = _Header("\U0001f3a8 Color", self)
        self._title.setStyleSheet(
            "QLabel { color: #c8c8c8; font-size: 10pt; font-weight: bold;"
            " padding: 2px 2px; background: transparent; }")
        self._title.dragged.connect(lambda: self.set_pinned(True))
        header.addWidget(self._title, 0)
        # the colour itself, beside the title while the panel is folded to this row
        self._fold_chip = QLabel()
        self._fold_chip.setFixedSize(30, 14)
        self._fold_chip.setToolTip("The colour now (the panel is folded: click its title to open it)")
        self._fold_chip.hide()
        header.addWidget(self._fold_chip, 0)
        header.addStretch(1)
        self._folded = False
        self.fold_key = None        # a settings key: folded is kept under it for the next start

        # ▦ the field or the grid of steps; ◐ the grid in values only
        tool_style = ("QToolButton { background: transparent; border: none; font-size: 10pt;"
                      " padding: 0px; color: #aab; }"
                      "QToolButton:hover { background: #3c3f44; border-radius: 3px; }"
                      "QToolButton:checked { background: #4a5a7a; border-radius: 3px; color: #fff; }")
        self._grey_btn = QToolButton()
        self._grey_btn.setText("\u25d0")
        self._grey_btn.setCheckable(True)
        self._grey_btn.setFixedSize(20, 18)
        self._grey_btn.setCursor(Qt.PointingHandCursor)
        self._grey_btn.setToolTip("Values only: the grid's swatches in grey, to judge how light "
                                  "each step is (the colour picked is still the colour)")
        self._grey_btn.setStyleSheet(tool_style)
        header.addWidget(self._grey_btn, 0)
        self._grid_btn = QToolButton()
        self._grid_btn.setText("\u25a6")
        self._grid_btn.setCheckable(True)
        self._grid_btn.setFixedSize(20, 18)
        self._grid_btn.setCursor(Qt.PointingHandCursor)
        self._grid_btn.setToolTip("Grid of steps: the colour with its neighbours round it - hue "
                                  "across, lighter / darker down - click one to step there. "
                                  "Off: the smooth field")
        self._grid_btn.setStyleSheet(tool_style)
        header.addWidget(self._grid_btn, 0)
        # the colour wheel: the harmonies of the colour (its opposite, a triad ...) to
        # choose from - shown where the picker is the brush's (enable_harmonies)
        from random_image_viewer.widgets.harmony_popup import wheel_icon
        self._harmony_popup = None
        self._harmony_btn = QToolButton()
        self._harmony_btn.setIcon(wheel_icon(14))
        self._harmony_btn.setFixedSize(20, 18)
        self._harmony_btn.setFocusPolicy(Qt.NoFocus)
        self._harmony_btn.setCursor(Qt.PointingHandCursor)
        self._harmony_btn.setToolTip("Colour harmonies of this colour: its opposite, split opposite, neighbours, "
                                     "triad, tetrad, square, tints & shades, tones. Choose one: its colours go "
                                     "into the palette as a row")
        self._harmony_btn.setStyleSheet(tool_style)
        self._harmony_btn.clicked.connect(lambda: self.show_harmonies())
        self._harmony_btn.hide()
        header.addWidget(self._harmony_btn, 0)
        # 💉 the eyedropper (I): pick a colour off the canvas - shown where
        # the picker is the brush's (enable_eyedropper)
        self._drop_btn = QToolButton()
        self._drop_btn.setText("\U0001f489")
        self._drop_btn.setCheckable(True)
        self._drop_btn.setFixedSize(20, 18)
        self._drop_btn.setCursor(Qt.PointingHandCursor)
        self._drop_btn.setToolTip("Eyedropper (I): click on the canvas or the Reference panel to take its colour")
        self._drop_btn.setStyleSheet(tool_style)
        self._drop_btn.clicked.connect(lambda on: self.eyedropper_requested.emit(bool(on)))
        self._drop_btn.hide()
        header.addWidget(self._drop_btn, 0)

        self._pin_btn = QToolButton()
        self._pin_btn.setText("\U0001f4cc")
        self._pin_btn.setCheckable(True)
        self._pin_btn.setFixedSize(20, 18)
        self._pin_btn.setCursor(Qt.PointingHandCursor)
        self._pin_btn.setToolTip("Pin: keep the picker open on the canvas")
        self._pin_btn.setStyleSheet(
            "QToolButton { background: transparent; border: none; font-size: 10pt;"
            " padding: 0px; color: #888; }"
            "QToolButton:hover { background: #3c3f44; border-radius: 3px; }"
            "QToolButton:checked { background: #4a5a7a; border-radius: 3px; }")
        self._pin_btn.toggled.connect(self.set_pinned)
        header.addWidget(self._pin_btn, 0)

        self._close_btn = QToolButton()
        self._close_btn.setText("✕")
        self._close_btn.setFixedSize(18, 18)
        self._close_btn.setCursor(Qt.PointingHandCursor)
        self._close_btn.setToolTip("Close")
        self._close_btn.setStyleSheet(
            "QToolButton { color: #c8c8c8; background: transparent; border: none;"
            " font-weight: bold; font-size: 10pt; padding: 0px; }"
            "QToolButton:hover { color: #fff; background: #c54040; border-radius: 3px; }")
        self._close_btn.clicked.connect(self.hide)
        header.addWidget(self._close_btn, 0)
        inner.addLayout(header)
        # everything under the title: put away when the panel is folded to its title row
        # (a click on the title, as 📚 Layers and 🖌 Brush fold)
        self._body = QWidget()
        self._body.setStyleSheet("background: transparent;")
        outer_inner, inner = inner, QVBoxLayout(self._body)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(8)
        outer_inner.addWidget(self._body)

        # hue across, lightness down, saturation on the bar below (OKLab)
        self._hsl = (0.08, 0.5, 0.6)
        self._field = _HueLightField()
        self._field.setToolTip("Hue across, light to dark down - every colour at the same "
                               "lightness looks equally light")
        self._bar = _SatBar()
        self._bar.setToolTip("Saturation: from grey to the most intense colour the screen shows")
        inner.addWidget(self._field)
        self._grid = _StepGrid()
        self._grid.setToolTip("Click a swatch: that colour, and the grid steps round it. Hue strip: "
                              "jump to a hue. 1-9 (or the wheel here): how far apart the steps are")
        inner.addWidget(self._grid)
        inner.addSpacing(-2)
        inner.addWidget(self._bar)

        row = QHBoxLayout()
        row.setSpacing(6)
        self._preview = QLabel()
        self._preview.setFixedSize(34, 22)
        row.addWidget(self._preview)
        self._hex = QLineEdit()
        self._hex.setFixedWidth(80)
        self._hex.setToolTip("Hex value — type one and press Enter")
        self._hex.returnPressed.connect(self._on_hex_entered)
        row.addWidget(self._hex)
        row.addStretch(1)
        # The second colour - as a paint program's background colour: the
        # \U0001F308 gradient's other end. ⇄ (X) swaps the two.
        self._swap_btn = QToolButton()
        self._swap_btn.setText("\u21c4")
        self._swap_btn.setFixedSize(20, 22)
        self._swap_btn.setCursor(Qt.PointingHandCursor)
        self._swap_btn.setToolTip("Swap the pen colour and the second colour (X)")
        self._swap_btn.setStyleSheet(
            "QToolButton { color: #c8c8c8; background: transparent; border: none; font-size: 11pt; }"
            "QToolButton:hover { background: #3c3f44; border-radius: 3px; }")
        self._swap_btn.clicked.connect(self.swap_requested)
        row.addWidget(self._swap_btn)
        self._second_btn = QToolButton()
        self._second_btn.setFixedSize(26, 22)
        self._second_btn.setCursor(Qt.PointingHandCursor)
        self._second_btn.setToolTip("The second colour - the \U0001F308 gradient's other end. Click to "
                                    "pick it; Alt+click a palette swatch or the eyedropper sets it too")
        self._second_btn.clicked.connect(self.second_requested)
        row.addWidget(self._second_btn)
        self._second_on = False
        self._swap_btn.hide()
        self._second_btn.hide()
        inner.addLayout(row)

        self._swatch_label = QLabel("Picked from images")
        inner.addWidget(self._swatch_label)
        self._swatches = _Swatches()
        self._swatches.picked.connect(self._on_swatch)
        inner.addWidget(self._swatches)

        self._field.changed.connect(self._on_field)
        self._bar.changed.connect(self._on_bar)
        self._grid.picked.connect(self._on_field)          # (hue, lightness, as the field)
        self._grid.hue_changed.connect(lambda h: self._set_hsl(h, self._hsl[1], self._hsl[2]))
        self._grid.step_changed.connect(lambda k: self._store('picker_step', int(k)))
        # (shared by every picker: the last view chosen, the step, grey)
        self._grid.set_step(self._stored('picker_step', 3, int))
        self._grid.set_grey(self._stored('picker_grey', False, bool))
        self._grey_btn.setChecked(self._grid._grey)
        self._show_grid(self._stored('picker_grid', False, bool))
        self._grid_btn.toggled.connect(self._on_grid_toggled)
        self._grey_btn.toggled.connect(self._on_grey_toggled)

    # ▦ the grid of steps
    @staticmethod
    def _stored(key, default, kind):
        try:
            value = QSettings("OvaViewer", "RandomImageViewer").value(key, default)
            if kind is bool:
                return value in (True, 'true', '1', 1)
            return kind(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _store(key, value):
        QSettings("OvaViewer", "RandomImageViewer").setValue(key, value)

    def _show_grid(self, on):
        on = bool(on)
        self._grid_btn.blockSignals(True)
        self._grid_btn.setChecked(on)
        self._grid_btn.blockSignals(False)
        self._grid.setVisible(on)
        self._field.setVisible(not on)
        self._grey_btn.setVisible(on)
        self.adjustSize()

    def _on_grid_toggled(self, on):
        self._show_grid(on)
        self._store('picker_grid', bool(on))

    def _on_grey_toggled(self, on):
        self._grid.set_grey(on)
        self._store('picker_grey', bool(on))

    # ── public API ──
    def enable_second(self, on=True):
        """Show the second colour (and ⇄) beside the current one."""
        self._second_on = bool(on)
        self._swap_btn.setVisible(self._second_on)
        self._second_btn.setVisible(self._second_on)

    # ── folded to its title row ──
    def folded(self):
        return bool(self._folded)

    def set_folded(self, on, keep=True):
        """The panel as its title row alone (the title, the colour, its buttons) or
        whole again. Folding pins it: folded, it is meant to stay. *keep*: stored
        under fold_key for the next start."""
        on = bool(on)
        if on == self._folded:
            return
        self._folded = on
        self._body.setVisible(not on)
        self._fold_chip.setVisible(on)
        self._fit_header()
        if on:
            self.set_pinned(True)
        if keep and self.fold_key:
            self._store(self.fold_key, on)
        lay = self.layout()
        if lay is not None:
            lay.activate()
        self.adjustSize()
        self.folded_changed.emit(on)

    def _fold_as_kept(self):
        """Shown: a pinned panel folded as it was left; one opened for a pick (not
        pinned: it goes at the next click away) is whole."""
        if not self.isVisible():
            return
        if not self._pinned:
            self.set_folded(False, keep=False)
        elif self.fold_key and self._stored(self.fold_key, False, bool):
            self.set_folded(True, keep=False)

    def enable_harmonies(self, on=True):
        """Show the colour wheel button (a harmony chosen is told: harmony_chosen)."""
        self._harmony_btn.setVisible(bool(on))
        self._fit_header()

    def _fit_header(self):
        """The title row no wider than the field under it: the panel is as wide as
        its widest row, so a title row that outgrew the field (one more button, a
        wider font) left an empty column beside the field. The name is the first to
        go - its \U0001f3a8 stays, to drag and to fold by."""
        icon = "\U0001f3a8"
        full = f"{icon} {self._title_text}"
        if self._folded:
            self._title.setText(full)
            return
        self._title.setText(full)
        self._header.invalidate()
        if self._header.minimumSize().width() > self._field.width():
            self._title.setText(icon)
            self._title.setToolTip(self._title_text)
            self._header.invalidate()

    def show_harmonies(self):
        """The wheel button: the harmonies of the colour now, in a popup under it.
        Pressed again: the popup put away. The popup (for a check to click in)."""
        from random_image_viewer.widgets.harmony_popup import HarmonyPopup
        if self._harmony_popup is not None:
            self._harmony_popup.close()
            self._harmony_popup = None
            return None
        popup = HarmonyPopup(QColor(self._color), self, anchor=self._harmony_btn)
        popup.chosen.connect(self.harmony_chosen.emit)
        self._harmony_popup = popup
        popup.gone.connect(lambda: self._harmony_gone(popup))
        btn = self._harmony_btn
        popup.show_at(btn.mapToGlobal(btn.rect().bottomLeft()) + QPoint(0, 3))
        return popup

    def _harmony_gone(self, popup):
        if self._harmony_popup is popup:
            self._harmony_popup = None

    def enable_eyedropper(self, on=True):
        """Show the 💉 eyedropper button (it emits eyedropper_requested)."""
        self._drop_btn.setVisible(bool(on))
        self._fit_header()

    def set_eyedropper_on(self, on):
        """The 💉 button's state, kept in step with the tool (no signal)."""
        self._drop_btn.blockSignals(True)
        self._drop_btn.setChecked(bool(on))
        self._drop_btn.blockSignals(False)

    def set_second_color(self, color):
        c = QColor(color)
        self._second_btn.setStyleSheet(
            f"QToolButton {{ background: {c.name()}; border: 1px solid #6a6d70; border-radius: 3px; }}"
            "QToolButton:hover { border: 1px solid " + look.highlight() + "; }")

    def set_title(self, text):
        self._title_text = str(text)
        self._fit_header()

    def set_color(self, color):
        """Show *color* without emitting (used when opening / syncing)."""
        self._updating = True
        new = QColor(color)
        if new.name() != self._color.name() or not getattr(self, '_shown_once', False):
            # (our own colour coming back - the app echoes what we sent - is
            # left where it is: rounding to 8 bits would nudge the ring)
            self._shown_once = True
            h, s, l = okhsl.from_rgb(new.redF(), new.greenF(), new.blueF())
            if h is None:
                h = self._hsl[0]        # a grey: keep the hue it had
            if l >= 0.995 or l <= 0.005:
                # white / black: any saturation gives the same colour, so the
                # bar keeps its place (the middle at first), not grey at left
                s = self._hsl[1] if self._hsl[1] > 0.05 else 0.5
            self._show_hsl(h, s, l, new)
        self._color = new
        self._sync_readout()
        self._updating = False

    def set_palette_colors(self, colors):
        """Offer previously snapped colours as one-click swatches."""
        self._swatches.set_colors(colors)
        has = bool(colors)
        self._swatches.setVisible(has)
        self._swatch_label.setVisible(has)
        self.adjustSize()

    def set_anchor(self, widget):
        """Clicks on *widget* (the button that opens us) never dismiss us."""
        self._anchor = widget

    def current_color(self):
        return QColor(self._color)

    def is_pinned(self):
        return self._pinned

    def set_pinned(self, pinned):
        pinned = bool(pinned)
        if pinned == self._pinned:
            return
        self._pinned = pinned
        self._pin_btn.blockSignals(True)
        self._pin_btn.setChecked(pinned)
        self._pin_btn.blockSignals(False)
        self._pin_btn.setToolTip(
            "Pinned: stays open — click to let it close on click-away" if pinned
            else "Pin: keep the picker open on the canvas")
        self._update_click_away()
        self.pinned_changed.emit(pinned)

    # ── click-away dismissal (unpinned only) ──
    def _update_click_away(self):
        want = self.isVisible() and not self._pinned
        app = QApplication.instance()
        if app is None or want == self._filtering:
            return
        if want:
            app.installEventFilter(self)
        else:
            app.removeEventFilter(self)
        self._filtering = want

    def eventFilter(self, obj, event):
        if (event.type() == QEvent.MouseButtonPress and self.isVisible()
                and not self._pinned):
            gp = event.globalPosition().toPoint()
            harmonies = self._harmony_popup
            if harmonies is not None and harmonies.frameGeometry().contains(gp):
                return False        # (a press in its own harmonies popup is not a click away)
            if not self.frameGeometry().contains(gp):
                anchor = self._anchor
                on_anchor = False
                if anchor is not None and anchor.isVisible():
                    top_left = anchor.mapToGlobal(QPoint(0, 0))
                    on_anchor = QRect(top_left, anchor.size()).contains(gp)
                if not on_anchor:
                    self.hide()
        return False

    def showEvent(self, event):
        super().showEvent(event)
        self._update_click_away()
        self._fit_header()                          # (the font is the screen's by now)
        QTimer.singleShot(0, self._fold_as_kept)   # (after whoever shows it has pinned it or not)

    def hideEvent(self, event):
        super().hideEvent(event)
        self._update_click_away()
        self.closed.emit()

    # ── internals ──
    def _sync_readout(self):
        self._preview.setStyleSheet(
            f"background: {self._color.name()}; border: 1px solid #55595e;")
        self._fold_chip.setStyleSheet(
            f"background: {self._color.name()}; border: 1px solid #55595e; border-radius: 2px;")
        if self._hex.text().lower() != self._color.name().lower():
            self._hex.setText(self._color.name())

    def _emit(self):
        self._sync_readout()
        if not self._updating:
            self.color_picked.emit(QColor(self._color))

    def _show_hsl(self, h, s, l, colour):
        self._hsl = (h, s, l)
        self._field.set_state(h, s, l, colour)
        self._grid.set_state(h, s, l)
        self._bar.set_state(h, s, l)

    def _set_hsl(self, h, s, l):
        r, g, b = (float(v) for v in okhsl.to_rgb(h, s, l))
        colour = QColor.fromRgbF(r, g, b)
        self._color = colour
        self._show_hsl(h, s, l, colour)
        self._emit()

    def _on_field(self, hue, light):
        self._set_hsl(hue, self._hsl[1], light)

    def _on_bar(self, sat):
        self._set_hsl(self._hsl[0], sat, self._hsl[2])

    def _on_swatch(self, color):
        if self._second_on and QApplication.keyboardModifiers() & Qt.AltModifier:
            self.second_picked.emit(QColor(color))      # Alt: the second colour
            return
        self.set_color(color)
        self.color_picked.emit(QColor(color))

    def _on_hex_entered(self):
        text = self._hex.text().strip()
        if not text.startswith("#"):
            text = "#" + text
        color = QColor(text)
        if color.isValid():
            self.set_color(color)
            self.color_picked.emit(QColor(color))
