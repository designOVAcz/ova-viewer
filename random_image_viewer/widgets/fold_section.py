"""A folding part of a tool window (🖌 Brush, 📚 Layers): a header line over its rows.

▾ open / ▸ shut; shut, the header says in a few words what is set inside, so a part can
stay shut and still be read - and, with set_scrub(), still be set: a drag sideways along
the shut header moves the part's main slider (Shift: finer), the header showing the value
as it goes; a plain click still opens it. Its colour is the look's (the icons' light grey in Graphite,
the blue in Glass and in the old look).
"""
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QPushButton, QSizePolicy, QVBoxLayout, QWidget

from random_image_viewer import look


def title_colours():
    """(a header's colour, the same under the pointer)."""
    if look.current() == look.GRAPHITE:
        return look.ACTIVE, '#ffffff'
    if look.is_glass():
        return look.GLASS_ACTIVE, '#c4e2fb'
    return '#8fb0d0', '#c4dcf2'


class Section(QWidget):
    toggled = Signal(str, bool)

    def __init__(self, key, title, parent=None):
        super().__init__(parent)
        self.key, self.title, self._note = key, title, ""
        self._scrub = None          # (slider, what it is called, when it may be moved)
        self._scrub_from = None     # the press: (x on screen, the slider's value)
        self._scrubbing = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.head = QPushButton()
        self.head.setCheckable(True)
        self.head.setChecked(True)
        self.head.setFlat(True)
        self.head.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.head.setFocusPolicy(Qt.NoFocus)
        self.head.setCursor(Qt.PointingHandCursor)
        colour, hover = title_colours()
        self.head.setStyleSheet(
            "QPushButton, QPushButton:checked, QPushButton:pressed { text-align: left;"
            " background: transparent; border: none; border-top: 1px solid #3a3d40;"
            f" color: {colour}; padding: 5px 0 3px 0; font-weight: 600; }}"
            f"QPushButton:hover {{ color: {hover}; }}")
        self.head.toggled.connect(self._on_head)
        outer.addWidget(self.head)
        self.body = QWidget()
        self.rows = QVBoxLayout(self.body)
        self.rows.setContentsMargins(0, 2, 0, 3)
        self.rows.setSpacing(5)
        outer.addWidget(self.body)
        self._show_title()

    def is_open(self):
        return self.head.isChecked()

    def set_open(self, on):
        self.head.blockSignals(True)
        self.head.setChecked(bool(on))
        self.head.blockSignals(False)
        self.body.setVisible(bool(on))
        self._show_title()

    def set_note(self, note):
        if note != self._note:
            self._note = note
            self._show_title()

    def set_scrub(self, slider, what, when=None):
        """A drag sideways along the shut header moves *slider* (*what*: its name for the
        tooltip; *when*(): False while it must not be moved)."""
        self._scrub = (slider, what, when)
        self.head.installEventFilter(self)
        self._show_title()

    def _scrub_ready(self):
        if self._scrub is None or self.is_open():
            return None
        slider, _what, when = self._scrub
        if not slider.isEnabled() or (when is not None and not when()):
            return None
        return slider

    def eventFilter(self, obj, event):
        if obj is not self.head:
            return False
        kind = event.type()
        if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            slider = self._scrub_ready()
            self._scrub_from = (event.globalPosition().x(), slider.value()) if slider is not None else None
            self._scrubbing = False
        elif kind == QEvent.MouseMove and self._scrub_from is not None:
            slider = self._scrub_ready()
            if slider is None:
                return False
            dx = event.globalPosition().x() - self._scrub_from[0]
            if not self._scrubbing and abs(dx) < 5:
                return False            # (a shaky click is still a click)
            self._scrubbing = True
            # the header's width is the slider's whole way; Shift: a quarter of that
            per_px = (slider.maximum() - slider.minimum()) / 160.0
            if event.modifiers() & Qt.ShiftModifier:
                per_px /= 4.0
            slider.setValue(int(round(self._scrub_from[1] + dx * per_px)))
            return True
        elif kind == QEvent.MouseButtonRelease and self._scrub_from is not None:
            was, self._scrub_from, self._scrubbing = self._scrubbing, None, False
            if was:
                self.head.setDown(False)    # (no click: the part stays shut)
                return True
        return False

    def _on_head(self, on):
        self.body.setVisible(on)
        self._show_title()
        self.toggled.emit(self.key, on)

    def _show_title(self):
        open_ = self.head.isChecked()
        text = f"{'▾' if open_ else '▸'}  {self.title}"
        if self._note and not open_:
            text += f"   · {self._note}"
        self.head.setText(text)
        tip = ("Click to fold " if open_ else "Click to open ") + self.title.replace("&&", "&")
        if self._scrub is not None and not open_:
            tip += f" · drag sideways to change {self._scrub[1]} (Shift: finer)"
        self.head.setToolTip(tip)
