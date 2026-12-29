"""The Reference panel: a picture to paint from, in a floating window of its own.

Beside the canvas, over it, on another screen - wherever it is put; the canvas
keeps the whole window (a sketch, or what was a Studio canvas). It only shows:

- the wheel zooms about the pointer, a drag moves the picture, a double-click
  fits it again;
- a right click (or Alt + click) takes the colour under the pointer for the brush;
- Flip mirrors it, Grey shows its values;
- Open... / a file dropped on it shows another picture; the last ones are kept
  in the button's menu;
- the two arrows (and a mouse's back / forward buttons) go to the picture before /
  after it in its folder.

It never takes the keyboard from the painting (shown without activating).
"""
import os

from PySide6.QtCore import Qt, Signal, QPointF, QRectF, QSize, QPoint
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter, QPixmap, QCursor
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QToolButton, QSizeGrip,
                               QMenu)

MAX_SIDE = 4096             # px: a reference is held no bigger than this
ZOOM_STEP = 1.2
ZOOM_MIN, ZOOM_MAX = 0.05, 32.0
RECENT = 8


def load_picture(path):
    """*path* as a QImage in sRGB, upright, at most MAX_SIDE a side; a null image when it cannot."""
    try:
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        size = reader.size()
        if size.isValid() and max(size.width(), size.height()) > MAX_SIDE:
            k = MAX_SIDE / float(max(size.width(), size.height()))
            reader.setScaledSize(QSize(max(1, round(size.width() * k)), max(1, round(size.height() * k))))
        image = reader.read()
        if image.isNull():
            return QImage()
        try:
            from random_image_viewer import colour_profile
            image = colour_profile.to_srgb(image)
        except Exception:
            pass
        return image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    except Exception as e:
        print(f"Reference: {path!r} not read ({e!r})")
        return QImage()


class _View(QWidget):
    """The picture itself: zoomed, moved, flipped, greyed; colours picked from it."""

    picked = Signal(QColor)
    dropped = Signal(str)
    stepped = Signal(int)           # a mouse's back (-1) / forward (+1) button

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(120, 90)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setCursor(Qt.OpenHandCursor)
        self._image = QImage()
        self._shown = QPixmap()         # the image as shown (flipped / grey)
        self.zoom = 1.0                 # 1: fitted
        self.centre = QPointF(0.5, 0.5)     # the picture point (0..1) at the view's middle
        self.flipped = False
        self.grey = False
        self._drag = None

    # -- the picture
    def set_image(self, image):
        self._image = image
        self.zoom, self.centre = 1.0, QPointF(0.5, 0.5)
        self._remake()

    def has_image(self):
        return not self._image.isNull()

    def _remake(self):
        if self._image.isNull():
            self._shown = QPixmap()
        else:
            image = self._image
            if self.grey:
                image = image.convertToFormat(QImage.Format_Grayscale8)
            if self.flipped:
                image = image.mirrored(True, False)
            self._shown = QPixmap.fromImage(image)
        self.update()

    def set_flipped(self, on):
        if bool(on) != self.flipped:
            self.flipped = bool(on)
            self.centre = QPointF(1.0 - self.centre.x(), self.centre.y())
            self._remake()

    def set_grey(self, on):
        if bool(on) != self.grey:
            self.grey = bool(on)
            self._remake()

    def fit(self):
        self.zoom, self.centre = 1.0, QPointF(0.5, 0.5)
        self.update()

    # -- where it lies
    def _fit_scale(self):
        if self._shown.isNull():
            return 1.0
        return min(self.width() / float(self._shown.width()), self.height() / float(self._shown.height()))

    def target(self):
        """The rectangle of the view the whole picture is drawn into."""
        if self._shown.isNull():
            return QRectF()
        s = self._fit_scale() * self.zoom
        w, h = self._shown.width() * s, self._shown.height() * s
        return QRectF(self.width() / 2.0 - self.centre.x() * w, self.height() / 2.0 - self.centre.y() * h, w, h)

    def _clamp(self):
        self.centre = QPointF(max(0.0, min(1.0, self.centre.x())), max(0.0, min(1.0, self.centre.y())))

    def zoom_at(self, factor, at):
        """Zoom by *factor*, the picture point under view point *at* staying there."""
        if self._shown.isNull():
            return
        before = self.target()
        if before.width() <= 0 or before.height() <= 0:
            return
        u = ((at.x() - before.x()) / before.width(), (at.y() - before.y()) / before.height())
        self.zoom = max(ZOOM_MIN, min(ZOOM_MAX, self.zoom * factor))
        s = self._fit_scale() * self.zoom
        w, h = self._shown.width() * s, self._shown.height() * s
        self.centre = QPointF(u[0] + (self.width() / 2.0 - at.x()) / w, u[1] + (self.height() / 2.0 - at.y()) / h)
        self._clamp()
        self.update()

    def colour_at(self, pos):
        """The colour of the picture as shown under view point *pos*, or None off it."""
        t = self.target()
        if self._shown.isNull() or not t.contains(QPointF(pos)):
            return None
        x = int((pos.x() - t.x()) / t.width() * self._shown.width())
        y = int((pos.y() - t.y()) / t.height() * self._shown.height())
        image = self._shown.toImage() if (self.grey or self.flipped) else self._image
        x, y = max(0, min(image.width() - 1, x)), max(0, min(image.height() - 1, y))
        c = image.pixelColor(x, y)
        return QColor(c.red(), c.green(), c.blue())

    # -- events
    def paintEvent(self, _event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(24, 25, 27))
        if self._shown.isNull():
            p.setPen(QColor(150, 150, 150))
            p.drawText(self.rect(), Qt.AlignCenter, "Open a picture, or drop one here")
            return
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.drawPixmap(self.target(), self._shown, QRectF(self._shown.rect()))

    def wheelEvent(self, event):
        dy = event.angleDelta().y()
        if dy:
            self.zoom_at(ZOOM_STEP if dy > 0 else 1.0 / ZOOM_STEP, event.position())
        event.accept()

    def _picks(self, event):
        return event.button() == Qt.RightButton or (event.button() == Qt.LeftButton
                                                    and event.modifiers() & Qt.AltModifier)

    def mousePressEvent(self, event):
        if event.button() in (Qt.BackButton, Qt.ForwardButton):
            self.stepped.emit(-1 if event.button() == Qt.BackButton else 1)
            event.accept()
            return
        if self._picks(event):
            c = self.colour_at(event.position())
            if c is not None:
                self.picked.emit(c)
            event.accept()
            return
        if event.button() in (Qt.LeftButton, Qt.MiddleButton):
            self._drag = (event.position(), QPointF(self.centre))
            self.setCursor(Qt.ClosedHandCursor)
        event.accept()

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            t = self.target()
            if t.width() > 0 and t.height() > 0:
                d = event.position() - self._drag[0]
                self.centre = QPointF(self._drag[1].x() - d.x() / t.width(), self._drag[1].y() - d.y() / t.height())
                self._clamp()
                self.update()
        elif event.buttons() & Qt.RightButton:
            c = self.colour_at(event.position())    # (dragged with the right button: the colour follows)
            if c is not None:
                self.picked.emit(c)
        event.accept()

    def mouseReleaseEvent(self, event):
        self._drag = None
        self.setCursor(Qt.OpenHandCursor)
        event.accept()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.fit()
        event.accept()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if path and os.path.isfile(path):
                self.dropped.emit(path)
                event.acceptProposedAction()
                return


class ReferenceWindow(QWidget):
    """The floating panel round _View: its bar (moved by it), its buttons, a grip to size it."""

    picked = Signal(QColor)             # a colour taken from the picture
    open_requested = Signal()           # Open...: the app's file dialog
    path_requested = Signal(str)        # a file dropped, or one of the last ones chosen
    closed = Signal()
    moved = Signal()                    # moved or sized by hand (the app keeps where)
    step_requested = Signal(int)        # the picture before (-1) / after (+1) it in its folder

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setObjectName("referencePanel")
        self.setWindowTitle("Reference")
        self.setStyleSheet(
            "#referencePanel { background: #26292c; border: 1px solid #3a3d40; }"
            "QLabel { color: #d8d8d8; font-size: 9pt; }"
            "QToolButton { color: #d0d0d0; background: #34363a; border: 1px solid #4a4d50;"
            " border-radius: 3px; padding: 2px 7px; font-size: 9pt; }"
            "QToolButton:hover { background: #4a4d50; }"
            "QToolButton:checked { background: #5a5d61; color: #fff; }")
        self.path = None
        self.recent = []
        self._drag = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 3, 4, 4)
        outer.setSpacing(3)
        bar = QHBoxLayout()
        bar.setSpacing(4)
        self._title = QLabel("Reference")
        self._title.setToolTip("Drag here to move the panel")
        bar.addWidget(self._title, 1)

        def button(text, tip, checkable=False):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.setCheckable(checkable)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
            bar.addWidget(b, 0)
            return b
        self._prev = button("\u25c0", "The picture before this one in its folder")
        self._next = button("\u25b6", "The next picture in its folder")
        self._prev.clicked.connect(lambda: self.step_requested.emit(-1))
        self._next.clicked.connect(lambda: self.step_requested.emit(1))
        self._open = button("Open\u2026", "Another picture as the reference. Right-click: the last ones")
        self._open.clicked.connect(self.open_requested.emit)
        self._open.setContextMenuPolicy(Qt.CustomContextMenu)
        self._open.customContextMenuRequested.connect(lambda _p: self._recent_menu())
        self._fit = button("Fit", "The whole picture in the panel (or double-click it)")
        self._flip = button("Flip", "Mirrored left to right: a fresh look at the shapes", True)
        self._grey = button("Grey", "Its values only, without the colour", True)
        close = button("\u2715", "Close the panel (the picture is kept for next time)")
        close.clicked.connect(self.close)
        outer.addLayout(bar)
        self.view = _View(self)
        outer.addWidget(self.view, 1)
        self._fit.clicked.connect(self.view.fit)
        self._flip.toggled.connect(self.view.set_flipped)
        self._grey.toggled.connect(self.view.set_grey)
        self.view.picked.connect(self.picked.emit)
        self.view.dropped.connect(self.path_requested.emit)
        self.view.stepped.connect(self.step_requested.emit)
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 0, 0, 0)
        self._hint = QLabel("Wheel zooms \u00b7 drag moves \u00b7 right-click takes the colour")
        self._hint.setStyleSheet("color: #8a8d90; font-size: 8pt;")
        foot.addWidget(self._hint, 1)
        foot.addWidget(QSizeGrip(self), 0, Qt.AlignBottom | Qt.AlignRight)
        outer.addLayout(foot)
        self.resize(420, 360)

    # -- the picture
    def show_picture(self, path, place=None):
        """*path* shown. False when it could not be read (the one before stays).
        *place*: (its number, how many) among its folder's pictures, for the title."""
        image = load_picture(path)
        if image.isNull():
            return False
        self.path = path
        self.view.set_image(image)
        count = f"  ({place[0]} / {place[1]})" if place else ""
        self._title.setText("Reference \u2014 " + os.path.basename(path) + count)
        self._title.setToolTip(path + "\nDrag here to move the panel")
        self.recent = ([path] + [p for p in self.recent if p != path])[:RECENT]
        return True

    def _recent_menu(self):
        menu = QMenu(self)
        there = [p for p in self.recent if os.path.isfile(p)]
        if not there:
            none = menu.addAction("No pictures yet")
            none.setEnabled(False)
        for p in there:
            menu.addAction(os.path.basename(p), lambda p=p: self.path_requested.emit(p)).setToolTip(p)
        menu.setToolTipsVisible(True)
        menu.exec(QCursor.pos())

    # -- moved by its bar
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and event.position().y() <= self.view.y():
            self._drag = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        event.accept()

    def mouseMoveEvent(self, event):
        if self._drag is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag)
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._drag is not None:
            self._drag = None
            self.moved.emit()
        event.accept()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.moved.emit()

    def closeEvent(self, event):
        super().closeEvent(event)
        self.closed.emit()

    def place(self, pos, size):
        """Put where it was (*pos* QPoint or None, *size* QSize or None)."""
        if size is not None and size.width() >= 160 and size.height() >= 140:
            self.resize(size)
        if pos is not None:
            self.move(QPoint(pos))
