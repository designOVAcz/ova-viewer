"""✒ The pen report: what the pen sent and how fast the app answered (services/pen_meter)."""
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget


class PenReportWindow(QWidget):
    save_requested = Signal()
    clear_requested = Signal()
    fit_requested = Signal()        # this hand's hard press made the full one
    whole_requested = Signal()      # ... the tablet's whole range again

    def __init__(self, text_of, parent=None):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle("Ova Viewer – Pen report")
        self.resize(760, 520)
        self._text_of = text_of
        box = QVBoxLayout(self)
        hint = QLabel("Draw a dozen strokes with the pen as you usually do - slow and fast, light and hard - "
                      "then look here. The numbers are of the last strokes drawn.")
        hint.setWordWrap(True)
        box.addWidget(hint)
        self._view = QPlainTextEdit()
        self._view.setReadOnly(True)
        box.addWidget(self._view, 1)
        row = QHBoxLayout()
        for label, tip, slot in (
                ("Fit pressure to my hand", "Your hard press (as drawn so far) becomes the full one: the brush reaches "
                                            "its full size and strength without pressing harder than you do",
                 lambda: (self.fit_requested.emit(), self.refresh())),
                ("Whole range", "The tablet's whole pressure range again", lambda: (self.whole_requested.emit(), self.refresh())),
                ("Copy", "The report as text, to paste somewhere", self._copy),
                ("Save the strokes…", "The strokes themselves as a file: they can be drawn again by "
                                      "tests/check_pen_replay.py - a check with a real hand in it", self.save_requested.emit),
                ("Start again", "Forget the strokes so far", self._clear)):
            b = QPushButton(label)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        box.addLayout(row)
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self.refresh)

    def refresh(self):
        text = self._text_of()
        if text != self._view.toPlainText():
            self._view.setPlainText(text)

    def _copy(self):
        QApplication.clipboard().setText(self._view.toPlainText())

    def _clear(self):
        self.clear_requested.emit()
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self._timer.start()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)
