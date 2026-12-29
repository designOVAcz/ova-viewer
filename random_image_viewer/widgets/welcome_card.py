"""👋 The first thing a new user sees: four big pictures to click, one for each way in.

The app is a viewer, a timed slideshow for drawing practice, a paint program and a place
to paint from a reference; someone new could not tell where to begin. Few words on the
card itself: a word under each picture, the rest in its tooltip. It comes up on its own
once (viewer/welcome.py), and from the status bar's menu whenever asked for.
"""
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QToolButton

from random_image_viewer import about
from random_image_viewer.widgets.overlay_card import OverlayCard, line_icon

EYE = "M2 12c3-5 7-7 10-7s7 2 10 7c-3 5-7 7-10 7s-7-2-10-7zM12 9a3 3 0 1 1 0 6 3 3 0 0 1 0-6z"
CLOCK = "M12 7a7 7 0 1 0 0 14a7 7 0 1 0 0-14zM12 10v4l2.5 2M10 3h4M12 3v4"
BRUSH = "M18.5 3.5a2.1 2.1 0 0 1 3 3L11 17l-4 1 1-4zM7 18c-1 2.5-3 3-4 3 .5-1 1-2 1-3.5"
STUDY = "M3 5h18v14H3zM12 5v14M14.5 15l2-3 1.5 2 1-1.5M5.5 14c1-3 2-5 4-5"

# key, the word under the picture, the picture, the tooltip
WAYS = (
    ('view', "Look", EYE, "Open a folder: pictures, videos, GIFs, PDFs and comics"),
    ('practice', "Practice", CLOCK, "Timed drawing practice: the pictures of a folder change by the clock"),
    ('paint', "Paint", BRUSH, "A blank canvas, the brushes and their presets"),
    ('study', "Study", STUDY, "A study session: a canvas beside each picture, a time for each; every "
                              "study is kept, and at the end all of them on one sheet"),
)


class WelcomeCard(OverlayCard):
    chosen = Signal(str)            # one of WAYS' keys
    closed = Signal(bool)           # put away; whether to come up again at the next start

    def __init__(self, parent=None):
        super().__init__(parent, width=680)
        head = QHBoxLayout()
        title = QLabel(about.NAME)
        title.setObjectName("cardTitle")
        head.addWidget(title, 1)
        close = QToolButton()
        close.setObjectName("cardClose")
        close.setText("✕")
        close.setToolTip("Close (Esc)")
        close.clicked.connect(self.put_away)
        head.addWidget(close)
        self.box.addLayout(head)
        line = QLabel(about.TAGLINE)
        line.setObjectName("cardLine")
        self.box.addWidget(line)
        row = QHBoxLayout()
        row.setSpacing(12)
        self.buttons = {}
        for key, word, icon, tip in WAYS:
            b = QToolButton()
            b.setObjectName("tile")
            b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            b.setIcon(line_icon(icon, 72))
            b.setIconSize(QSize(72, 72))
            b.setText(word)
            b.setToolTip(tip)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedSize(146, 132)
            b.clicked.connect(lambda _=False, k=key: self._choose(k))
            row.addWidget(b)
            self.buttons[key] = b
        self.box.addLayout(row)
        self.again = QCheckBox("Show at start")
        self.box.addWidget(self.again)

    def show_over(self, again=False):
        self.again.setChecked(bool(again))
        super().show_over()

    def _choose(self, key):
        self.put_away()
        self.chosen.emit(key)

    def put_away(self):
        self.hide()
        self.closed.emit(self.again.isChecked())
