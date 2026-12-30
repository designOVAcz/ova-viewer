"""Colour harmonies of one colour, offered from the palette panel's wheel button.

harmonies(colour): the colour-theory sets round a colour - its opposite, a triad,
its neighbours ... - worked out on the painter's wheel the picker uses (OKHSL:
drawing/okhsl.py), so the colours of a set keep the base's lightness and its share
of the saturation the screen can show there, and only the hue turns.

HarmonyPopup: those sets as rows of swatches; a click on a row tells it (chosen)
and the palette takes its colours as a row of their own.
"""
from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QConicalGradient, QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from random_image_viewer import look

# (name, what it is, the hues round the wheel from the base's, in degrees)
TURNS = [
    ("Opposite", "Complementary: the colour across the wheel - the strongest contrast", (0, 180)),
    ("Split opposite", "Split complementary: the two beside the opposite - contrast, less harsh", (0, 150, 210)),
    ("Neighbours", "Analogous: the colours next to it on the wheel - calm, of one mood", (-30, 0, 30)),
    ("Triad", "Three colours a third of the wheel apart - lively, balanced", (0, 120, 240)),
    ("Tetrad", "Two opposite pairs (a rectangle on the wheel) - rich; let one lead", (0, 60, 180, 240)),
    ("Square", "Four colours a quarter of the wheel apart", (0, 90, 180, 270)),
]
TINTS = ("Tints & shades", "Monochrome: the same colour lighter and darker")
TONES = ("Tones", "The same colour towards grey: less and less saturated")


def _hex(rgb):
    r, g, b = (max(0, min(255, int(round(float(v) * 255)))) for v in rgb)
    return f"#{r:02x}{g:02x}{b:02x}"


def harmonies(colour):
    """[(name, what it is, [hex, ...])] for *colour* (a QColor or a hex): the base
    is in every set as it is. A grey has no hue: only its tints and shades."""
    from random_image_viewer.drawing import okhsl
    base = QColor(colour)
    base_hex = QColor(base.red(), base.green(), base.blue()).name().lower()
    h, s, l = okhsl.from_rgb(base.redF(), base.greenF(), base.blueF())

    def made(hue, sat, light):
        return _hex(okhsl.to_rgb(hue, sat, light))

    def unique(colours):
        out = []
        for c in colours:
            if c not in out:
                out.append(c)
        return out
    out = []
    if h is not None and s >= 0.03:
        for name, what, turns in TURNS:
            out.append((name, what, unique(
                [base_hex if t == 0 else made((h + t / 360.0) % 1.0, s, l) for t in turns])))
    hue = h if h is not None else 0.0
    lights = [max(0.10, min(0.96, l + d)) for d in (-0.30, -0.15, 0.0, 0.15, 0.30)]
    out.append(TINTS + (unique([base_hex if abs(v - l) < 1e-6 else made(hue, s, v) for v in lights]),))
    if h is not None and s >= 0.03:
        out.append(TONES + (unique([base_hex, made(h, s * 0.6, l), made(h, s * 0.3, l), made(h, 0.0, l)]),))
    return out


def wheel_icon(size=16):
    """A small colour wheel: the button's icon."""
    k = 4                               # (drawn big, scaled down: a smooth ring)
    pix = QPixmap(size * k, size * k)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)
    grad = QConicalGradient(QPointF(size * k / 2.0, size * k / 2.0), 90)
    for i in range(13):
        grad.setColorAt(i / 12.0, QColor.fromHsvF((1.0 - i / 12.0) % 1.0, 0.85, 0.95))
    p.setPen(Qt.NoPen)
    p.setBrush(grad)
    p.drawEllipse(QRectF(k, k, (size - 2) * k, (size - 2) * k))
    p.setCompositionMode(QPainter.CompositionMode_Clear)
    hole = size * k * 0.19
    p.drawEllipse(QPointF(size * k / 2.0, size * k / 2.0), hole, hole)
    p.end()
    return QIcon(pix.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation))


class _Row(QFrame):
    """One harmony: its name and its colours; a click takes it."""
    clicked = Signal()

    def __init__(self, name, what, colours, parent=None):
        super().__init__(parent)
        self.name, self.colours = name, list(colours)
        self.setObjectName("harmonyRow")
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(what + "\nClick: these colours into the palette, as a row of their own")
        self.setStyleSheet(
            "#harmonyRow { background: transparent; border: 1px solid transparent; border-radius: 4px; }"
            f"#harmonyRow:hover {{ background: #3a3d41; border: 1px solid {look.highlight()}; }}")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 3, 6, 3)
        lay.setSpacing(3)
        label = QLabel(name)
        label.setFixedWidth(96)
        label.setStyleSheet("QLabel { color: #d0d0d0; font-size: 9pt; background: transparent; border: none; }")
        lay.addWidget(label, 0)
        for c in self.colours:
            sw = QLabel()
            sw.setFixedSize(20, 20)
            sw.setStyleSheet(f"QLabel {{ background: {c}; border: 1px solid #1c1d1f; border-radius: 3px; }}")
            lay.addWidget(sw, 0)
        lay.addStretch(1)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        event.accept()


class HarmonyPopup(QFrame):
    """The harmonies of *colour* to choose from; gone after a choice or a click elsewhere.

    A tool window that closes itself (a press anywhere else in the app, its panel
    hidden), not a Qt popup: one of those takes the keyboard from the painting, and
    is closed at once when the app is not the one in front."""

    chosen = Signal(str, list)          # (its name, its colours as hex)
    gone = Signal()                     # closed, whichever way

    def __init__(self, colour, parent=None, anchor=None):
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self._anchor = anchor           # (the button that shows it: a press there is its own to answer)
        QApplication.instance().installEventFilter(self)
        self.setObjectName("harmonyPopup")
        self.setStyleSheet("#harmonyPopup { background: #2b2d30; border: 1px solid #55585c; border-radius: 6px; }")
        base = QColor(colour)
        base = QColor(base.red(), base.green(), base.blue())
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(1)
        head = QWidget()
        head.setStyleSheet("background: transparent;")
        hl = QHBoxLayout(head)
        hl.setContentsMargins(6, 0, 6, 4)
        hl.setSpacing(6)
        dot = QLabel()
        dot.setFixedSize(14, 14)
        dot.setStyleSheet(f"QLabel {{ background: {base.name()}; border: 1px solid #1c1d1f; border-radius: 7px; }}")
        hl.addWidget(dot, 0)
        title = QLabel(f"Harmonies of the brush colour  {base.name().upper()}")
        title.setStyleSheet("QLabel { color: #a8a8a8; font-size: 8pt; background: transparent; }")
        hl.addWidget(title, 1)
        lay.addWidget(head)
        self.rows = []
        sets = harmonies(base)
        for name, what, colours in sets:
            row = _Row(name, what, colours, self)
            row.clicked.connect(lambda r=row: self._take(r))
            lay.addWidget(row)
            self.rows.append(row)
        if len(sets) == 1:
            note = QLabel("A grey has no hue to turn: pick a colour first for the others")
            note.setWordWrap(True)
            note.setStyleSheet("QLabel { color: #8a8d90; font-size: 8pt; font-style: italic;"
                               " background: transparent; padding: 2px 6px; }")
            lay.addWidget(note)

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.MouseButtonPress and isinstance(obj, QWidget):
            inside = obj is self or self.isAncestorOf(obj)
            on_anchor = self._anchor is not None and (obj is self._anchor or self._anchor.isAncestorOf(obj))
            if not inside and not on_anchor and self.isVisible():
                self.close()
        elif kind == QEvent.Hide and obj is self.parentWidget():
            self.close()
        return False

    def closeEvent(self, event):
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        super().closeEvent(event)
        self.gone.emit()

    def _take(self, row):
        self.chosen.emit(row.name, list(row.colours))
        self.close()

    def show_at(self, at):
        """Shown with its top left at screen point *at*, kept on that screen."""
        self.adjustSize()
        screen = QGuiApplication.screenAt(at) or QGuiApplication.primaryScreen()
        g = screen.availableGeometry()
        x = max(g.left(), min(at.x(), g.right() - self.width()))
        y = at.y() if at.y() + self.height() <= g.bottom() else max(g.top(), at.y() - self.height() - 26)
        self.move(QPoint(x, y))
        self.show()
