"""◧⏱ The study session's two cards: how long and how many before it starts, and the
sheet of the studies when it ends (viewer/study.py runs the session)."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QPushButton, QToolButton

from random_image_viewer.widgets.overlay_card import OverlayCard

TIMES = ((30, "30 s"), (60, "1 min"), (120, "2 min"), (300, "5 min"), (600, "10 min"), (0, "No clock"))
COUNTS = ((5, "5"), (10, "10"), (20, "20"), (0, "No end"))


def _head(card, text):
    head = QHBoxLayout()
    title = QLabel(text)
    title.setObjectName("cardTitle")
    head.addWidget(title, 1)
    close = QToolButton()
    close.setObjectName("cardClose")
    close.setText("✕")
    close.setToolTip("Close (Esc)")
    close.clicked.connect(card.put_away)
    head.addWidget(close)
    card.box.addLayout(head)


class StudySetupCard(OverlayCard):
    start = Signal(int, int, bool)      # seconds a picture (0: no clock), pictures (0: no end), another folder

    def __init__(self, parent=None):
        super().__init__(parent, width=560)
        _head(self, "Study session")
        self._time = self._row("Time for a picture", TIMES)
        self._count = self._row("Pictures", COUNTS)
        foot = QHBoxLayout()
        self.folder = QLabel()
        self.folder.setObjectName("cardLine")
        foot.addWidget(self.folder, 1)
        self.other = QPushButton("Other folder…")
        self.other.setObjectName("pick")
        self.other.setCursor(Qt.PointingHandCursor)
        self.other.clicked.connect(lambda: self._go(True))
        foot.addWidget(self.other)
        self.go = QPushButton("Start")
        self.go.setObjectName("go")
        self.go.setCursor(Qt.PointingHandCursor)
        self.go.clicked.connect(lambda: self._go(False))
        foot.addWidget(self.go)
        self.box.addLayout(foot)

    def _row(self, name, choices):
        label = QLabel(name)
        label.setObjectName("cardLine")
        self.box.addWidget(label)
        row = QHBoxLayout()
        row.setSpacing(8)
        group = QButtonGroup(self)
        group.setExclusive(True)
        for value, text in choices:
            b = QPushButton(text)
            b.setObjectName("pick")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setProperty('value', value)
            group.addButton(b)
            row.addWidget(b)
        row.addStretch(1)
        self.box.addLayout(row)
        return group

    @staticmethod
    def _set(group, value):
        buttons = group.buttons()
        for b in buttons:
            if b.property('value') == value:
                b.setChecked(True)
                return
        buttons[0].setChecked(True)

    def show_for(self, folder, seconds, count):
        """*folder*: the open one's name ('' with none: Start asks for one)."""
        self._set(self._time, seconds)
        self._set(self._count, count)
        self.folder.setText(folder or "")
        self.other.setVisible(bool(folder))
        self.go.setText("Start" if folder else "Choose a folder…")
        self._has_folder = bool(folder)
        self.show_over()

    def _go(self, other):
        self.put_away()
        self.start.emit(int(self._time.checkedButton().property('value')),
                        int(self._count.checkedButton().property('value')),
                        bool(other or not self._has_folder))


class StudySheetCard(OverlayCard):
    """The session is over: its sheet, how many studies, where they are."""
    open_folder = Signal()
    again = Signal()

    def __init__(self, parent=None):
        super().__init__(parent, width=820)
        _head(self, "Your studies")
        self.picture = QLabel()
        self.picture.setAlignment(Qt.AlignCenter)
        self.box.addWidget(self.picture)
        foot = QHBoxLayout()
        self.note = QLabel()
        self.note.setObjectName("cardLine")
        foot.addWidget(self.note, 1)
        for text, signal, name in (("Open the folder", self.open_folder, "pick"), ("Again", self.again, "go")):
            b = QPushButton(text)
            b.setObjectName(name)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(self.put_away)
            b.clicked.connect(signal)
            foot.addWidget(b)
        self.box.addLayout(foot)

    def show_sheet(self, image, note):
        pix = QPixmap.fromImage(image)
        self.picture.setPixmap(pix.scaled(768, 480, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.note.setText(note)
        self.show_over()
