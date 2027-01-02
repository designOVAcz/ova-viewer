"""▣ Frame tool's panel: the frame's size, the width of its line, how the
line is laid (a plain line, or the brush run along it), and the gap used
when the sheet is filled with frames - for thumbnails to paint into.

A pure view: the main window keeps the settings (see viewer/frame_tool).

Signals:
    changed(dict)       {'w', 'h', 'line', 'style', 'gap'} - any of them changed
    fill_sheet()        ⊞ the sheet filled with frames of this size
    closed()            ✕
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QToolButton,
                               QSpinBox)

from random_image_viewer.widgets.clickable_slider import ClickableSlider
from random_image_viewer.widgets.title_drag import on_title_row

_TEXT = "QLabel { color: #b7bcc1; font-size: 9pt; background: transparent; }"
_HINT = "QLabel { color: #8d9298; font-size: 8pt; background: transparent; }"
_BUTTON = ("QToolButton { color: #d0d0d0; font-size: 9pt; padding: 3px 8px; border: 1px solid #4a4d50;"
           " border-radius: 4px; background: #232528; min-height: 0; }"
           "QToolButton:hover { border-color: #7aa2ff; }"
           "QToolButton:checked { color: #fff; background: #2f3a48; border-color: #7aa2ff; }")
_SPIN = ("QSpinBox { color: #e0e0e0; background: #232528; border: 1px solid #4a4d50;"
         " border-radius: 4px; padding: 0px 2px; font-size: 9pt; }")

# width : height
ASPECTS = (("1:1", 1, 1), ("4:3", 4, 3), ("3:4", 3, 4), ("3:2", 3, 2), ("16:9", 16, 9), ("9:16", 9, 16))


class FrameWindow(QWidget):
    changed = Signal(dict)
    fill_sheet = Signal()
    closed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle("Frame")
        self._drag_offset = None
        self._quiet = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        bg = QWidget(self)
        bg.setObjectName("frameBg")
        bg.setStyleSheet("#frameBg { background-color: #2b2d30; border: 1px solid #4a4d50;"
                         " border-radius: 8px; }")
        outer.addWidget(bg)
        inner = QVBoxLayout(bg)
        inner.setContentsMargins(10, 6, 10, 10)
        inner.setSpacing(6)

        header = QHBoxLayout()
        self._header = QLabel("▣ Frame")
        self._header.setStyleSheet("QLabel { color: #c8c8c8; font-size: 10pt; font-weight: bold;"
                                   " padding: 2px 4px; background: transparent; }")
        self._header.setCursor(Qt.SizeAllCursor)
        self._header.setToolTip("Drag to move")
        header.addWidget(self._header, 1)
        close = QToolButton()
        close.setText("✕")
        close.setFixedSize(18, 18)
        close.setToolTip("Close - the frame tool goes")
        close.setStyleSheet(
            "QToolButton { color: #c8c8c8; background: transparent; border: none;"
            " font-weight: bold; font-size: 10pt; padding: 0px; }"
            "QToolButton:hover { color: #fff; background: #c54040; border-radius: 3px; }")
        close.clicked.connect(self._close)
        from random_image_viewer.widgets.fold_section import info_dot
        header.addWidget(info_dot("Click: a frame this size, its top-left corner there\n"
                                  "Drag: any size (Shift: this shape)"))
        header.addWidget(close)
        inner.addLayout(header)

        # Size: width × height, picture px
        row = QHBoxLayout()
        row.setSpacing(4)
        label = QLabel("Size")
        label.setStyleSheet(_TEXT)
        label.setFixedWidth(40)
        row.addWidget(label)
        self._w = self._spin(1, 20000, "Width of the frame, picture px (outside edge to outside edge)")
        self._h = self._spin(1, 20000, "Height of the frame, picture px")
        row.addWidget(self._w)
        times = QLabel("×")
        times.setStyleSheet(_TEXT)
        row.addWidget(times)
        row.addWidget(self._h)
        px = QLabel("px")
        px.setStyleSheet(_TEXT)
        row.addWidget(px)
        row.addStretch(1)
        inner.addLayout(row)

        row = QHBoxLayout()
        row.setSpacing(3)
        for text, aw, ah in ASPECTS:
            b = QToolButton()
            b.setText(text)
            b.setStyleSheet(_BUTTON)
            b.setToolTip(f"Height from the width: {text}")
            b.clicked.connect(lambda _c=False, a=aw, h=ah: self._aspect(a, h))
            row.addWidget(b)
        row.addStretch(1)
        inner.addLayout(row)

        self._line, self._line_value = self._slider(
            inner, "Line", 1, 200, "How wide the frame's line is, picture px (1 px the thinnest)", " px")
        self._gap, self._gap_value = self._slider(
            inner, "Gap", 0, 400, "Space between frames when ⊞ fills the sheet, picture px", " px")

        row = QHBoxLayout()
        row.setSpacing(4)
        label = QLabel("Look")
        label.setStyleSheet(_TEXT)
        label.setFixedWidth(40)
        row.addWidget(label)
        self._style = {}
        for key, text, tip in (
                ('line', "▭ Line", "A clean line in the current colour (the Brush panel's "
                                    "'Shapes fill with texture / gradient' apply to it too)"),
                ('brush', "🖌 Brush", "The brush - its tip, texture, real paint - run along the frame, "
                                     "kept to the frame's edges")):
            b = QToolButton()
            b.setText(text)
            b.setCheckable(True)
            b.setToolTip(tip)
            b.setStyleSheet(_BUTTON)
            b.clicked.connect(lambda _c=False, k=key: self._pick_style(k))
            row.addWidget(b)
            self._style[key] = b
        row.addStretch(1)
        inner.addLayout(row)

        fill = QToolButton()
        fill.setText("⊞ Fill the sheet")
        fill.setToolTip("As many frames of this size as fit on the sheet, the Gap apart, centred "
                        "- one Ctrl+Z takes them all (with the plain line)")
        fill.setStyleSheet(_BUTTON)
        fill.clicked.connect(self.fill_sheet.emit)
        inner.addWidget(fill)

        for spin in (self._w, self._h):
            spin.valueChanged.connect(self._emit)

    def _spin(self, lo, hi, tip):
        spin = QSpinBox()
        spin.setRange(lo, hi)
        spin.setToolTip(tip)
        spin.setStyleSheet(_SPIN)
        spin.setFixedSize(76, 24)
        spin.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        return spin

    def _slider(self, layout, name, lo, hi, tip, unit):
        row = QHBoxLayout()
        label = QLabel(name)
        label.setStyleSheet(_TEXT)
        label.setFixedWidth(40)
        row.addWidget(label)
        slider = ClickableSlider(Qt.Horizontal)
        slider.setRange(lo, hi)
        slider.setToolTip(tip)
        value = QLabel("")
        value.setFixedWidth(46)
        value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        value.setStyleSheet(_TEXT)

        def changed(v):
            value.setText(f"{v}{unit}")
            self._emit()
        slider.valueChanged.connect(changed)
        row.addWidget(slider, 1)
        row.addWidget(value)
        layout.addLayout(row)
        slider._unit = unit
        return slider, value

    # -- to / from the main window ---------------------------------------------

    def state(self):
        style = next((k for k, b in self._style.items() if b.isChecked()), 'line')
        return {'w': self._w.value(), 'h': self._h.value(), 'line': self._line.value(),
                'style': style, 'gap': self._gap.value()}

    def set_state(self, state):
        self._quiet = True
        try:
            self._w.setValue(int(state['w']))
            self._h.setValue(int(state['h']))
            for slider, label, v in ((self._line, self._line_value, state['line']),
                                     (self._gap, self._gap_value, state['gap'])):
                slider.setValue(int(v))
                label.setText(f"{int(v)}{slider._unit}")
            for k, b in self._style.items():
                b.setChecked(k == state['style'])
        finally:
            self._quiet = False

    def _emit(self, *_):
        if not self._quiet:
            self.changed.emit(self.state())

    def _aspect(self, aw, ah):
        self._h.setValue(max(1, round(self._w.value() * ah / aw)))

    def _pick_style(self, key):
        for k, b in self._style.items():
            b.setChecked(k == key)
        self._emit()

    def _close(self):
        self.hide()
        self.closed.emit()

    # -- moved by the title row --------------------------------------------------

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_offset = (event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                                 if on_title_row(self, self._header, event) else None)
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
