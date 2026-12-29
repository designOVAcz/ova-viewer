"""A card in the middle of the window, the rest shaded: the welcome card and the study
session's two cards are made of it.

Esc or a click beside the card puts it away. A card is a child of the window (never a
dialog of its own), so it follows the window and nothing waits on it.
"""
from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QFrame, QSizePolicy, QVBoxLayout, QWidget

from random_image_viewer import look

LIGHT = '#E3E5EA'


def line_icon(path, px, colour=LIGHT, width=1.4):
    """A line drawing (an SVG path on a 24 x 24 grid, as widgets/line_icons.py) as an icon."""
    from PySide6.QtSvg import QSvgRenderer
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
           f'<path d="{path}" fill="none" stroke="{colour}" stroke-width="{width}" '
           f'stroke-linecap="round" stroke-linejoin="round"/></svg>')
    pix = QPixmap(QSize(px * 2, px * 2))            # (twice the size: sharp on a scaled screen)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    QSvgRenderer(QByteArray(svg.encode('ascii'))).render(painter, QRectF(0, 0, px * 2, px * 2))
    painter.end()
    pix.setDevicePixelRatio(2.0)
    return QIcon(pix)


class OverlayCard(QWidget):
    STYLE = (
        "#cardShade { background: rgba(0, 0, 0, 120); }"
        "#card { background: #25272b; border: 1px solid #44474c; border-radius: 14px; }"
        "#card QLabel { color: #c9cdd2; }"
        "#cardTitle { font-size: 22px; font-weight: 600; color: #f0f2f4; }"
        "#cardLine { font-size: 13px; color: #9aa0a6; }"
        "#card QCheckBox { color: #8a9096; font-size: 12px; }"
        "QToolButton#tile { border: 1px solid #44474c; border-radius: 12px; background: #2d3034;"
        " color: #e8ebee; font-size: 15px; font-weight: 600; padding: 10px 4px 8px 4px; }"
        "QToolButton#tile:hover { border: 1px solid %(accent)s; background: #34373c; }"
        "QPushButton#pick { border: 1px solid #44474c; border-radius: 9px; background: #2d3034;"
        " color: #d5d9dd; font-size: 13px; padding: 7px 12px; }"
        "QPushButton#pick:hover { border: 1px solid %(accent)s; }"
        "QPushButton#pick:checked { background: %(accent)s; color: #101114; border: 1px solid %(accent)s; }"
        "QPushButton#go { border: none; border-radius: 10px; background: %(accent)s; color: #101114;"
        " font-size: 15px; font-weight: 600; padding: 10px 22px; }"
        "QPushButton#go:hover { background: #ffffff; }"
        "QToolButton#cardClose { border: none; color: #8a9096; font-size: 14px; }"
        "QToolButton#cardClose:hover { color: #ffffff; }")

    def __init__(self, parent=None, width=620):
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setObjectName("cardShade")
        self.setStyleSheet(self.STYLE % {'accent': look.active()})
        outer = QVBoxLayout(self)
        self.card = QFrame()
        self.card.setObjectName("card")
        self.card.setFixedWidth(width)
        self.card.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Maximum)     # (as tall as what is in it)
        outer.addStretch(1)
        outer.addWidget(self.card, 0, Qt.AlignHCenter)
        outer.addStretch(1)
        self.box = QVBoxLayout(self.card)
        self.box.setContentsMargins(26, 20, 26, 18)
        self.box.setSpacing(14)
        self.hide()

    def show_over(self):
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.rect())
        self.show()
        self.raise_()
        self.setFocus()

    def fit(self):
        """The window changed size: the shade still covers it."""
        parent = self.parentWidget()
        if parent is not None and self.isVisible():
            self.setGeometry(parent.rect())

    def put_away(self):
        self.hide()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.put_away()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        # (a click beside the card puts it away; the card's own clicks never get here)
        self.put_away()
