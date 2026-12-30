"""Floating palette window for the Color Snap (💉) tool.

A small frameless, draggable always-on-top window that displays swatches
of colors picked or auto-extracted via the eyedropper. Persistent: only
the ✕ close button hides it (tool toggles do not affect visibility).

Swatches are grouped into rows. Each ✨ auto-extract creates a new row;
💉 clicks append to the most-recent row.

Above them, ◐ Values: a value scale (black to white, 2-10 steps) to pick
greys from for value studies - built in, never removed with the colours.

The wheel button in the title row offers the colour harmonies of the brush
colour (its opposite, a triad ... - widgets/harmony_popup.py); the one chosen
is told (harmony_chosen) and becomes a row.

Signals:
    swatch_clicked(str)  — left-click on a swatch (hex color)
    swatch_removed(str)  — right-click on a swatch (hex color)
    closed()             — user clicked the ✕ close button
    values_changed(int)  — the value scale's number of steps
    harmony_chosen(str, list)  — a harmony picked from the wheel button: its name, its colours
    dragging()           — moved by hand (each step of the drag)
    drag_finished()      — dropped after a drag (it may dock: see the main window)
"""

from PySide6.QtWidgets import (QWidget, QHBoxLayout, QVBoxLayout, QGridLayout, QLabel,
                                QToolButton, QSizePolicy, QSizeGrip, QSpinBox)
from PySide6.QtCore import QPoint, QTimer, Qt, Signal
from random_image_viewer.widgets.title_drag import on_title_row
from random_image_viewer import look


class _GroupSwatch(QToolButton):
    """A numbered group swatch that also tells a double-click (🍭 a rule's
    colour picked by hand)."""
    double_clicked = Signal()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.double_clicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


def value_scale(steps):
    """*steps* greys from black (value 1) to white, evenly spaced in
    perceived lightness (CIE L*, as a Munsell-style value scale) - even
    steps of RGB bunch up in the darks. [(hex, L*)]"""
    steps = max(2, min(10, int(steps)))
    out = []
    for i in range(steps):
        lightness = 100.0 * i / (steps - 1)
        # L* -> relative luminance Y -> sRGB
        if lightness > 8.0:
            y = ((lightness + 16.0) / 116.0) ** 3
        else:
            y = lightness / 903.3
        c = 12.92 * y if y <= 0.0031308 else 1.055 * y ** (1 / 2.4) - 0.055
        v = max(0, min(255, round(c * 255)))
        out.append((f"#{v:02x}{v:02x}{v:02x}", lightness))
    return out


class SnappedPaletteWindow(QWidget):
    swatch_clicked = Signal(str)
    swatch_removed = Signal(str)
    group_swatch_double_clicked = Signal(str, int, str)    # (row title, number 1.., hex)
    closed = Signal()
    values_changed = Signal(int)
    harmony_chosen = Signal(str, list)
    dragging = Signal()
    drag_finished = Signal()

    SWATCH_W = 18      # minimum width for a swatch
    SWATCH_H = 24      # minimum height for a swatch
    PER_LINE = 8       # swatches side by side at most, every row (values, groups too); more wrap to a new line
    DEFAULT_W = 260    # initial panel width
    DEFAULT_H = 140    # initial panel height
    MIN_W = 160
    MIN_H = 80
    GAP = 3            # between swatches, every row alike (so they stand in columns)
    SIDE_MIN = 14      # the squares: never smaller ...
    SIDE_MAX = 72      # ... nor bigger than this (px)

    def __init__(self, parent=None):
        super().__init__(
            parent,
            Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint,
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle("Color Palette")

        self._drag_offset = None
        self._rows = []  # list[list[str]]
        self.base_colour = None     # () -> the colour the harmonies are made of (the app: the brush's)
        self._harmony_popup = None

        # Root container
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        # (the panel's size is ours to keep - see _fit_squares: held to its
        # layout's minimum, the squares set by the width could never shrink)
        outer.setSizeConstraint(QVBoxLayout.SetNoConstraint)
        self._value_swatches, self._group_swatches, self._picked_swatches = [], [], []

        self._bg = QWidget(self)
        self._bg.setObjectName("snapPaletteBg")
        self._bg.setStyleSheet(
            "#snapPaletteBg {"
            " background-color: #2b2d30;"
            " border: 1px solid #4a4d50;"
            " border-radius: 8px;"
            "}"
        )
        outer.addWidget(self._bg)

        inner = QVBoxLayout(self._bg)
        inner.setContentsMargins(8, 4, 6, 8)
        inner.setSpacing(4)

        # ── Header: drag label (stretch) + ✕ close button ──
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(4)

        self._header = QLabel("💉 Palette")
        self._header.setStyleSheet(
            "QLabel { color: #c8c8c8; font-size: 10pt; font-weight: bold;"
            " padding: 2px 4px; background: transparent; }"
        )
        self._header.setCursor(Qt.SizeAllCursor)
        self._header.setToolTip("Drag to move • swatches: left-click use, right-click remove")
        header.addWidget(self._header, 1)

        from random_image_viewer.widgets.harmony_popup import wheel_icon
        self._harmony_btn = QToolButton()
        self._harmony_btn.setIcon(wheel_icon(16))
        self._harmony_btn.setFixedSize(20, 20)
        self._harmony_btn.setFocusPolicy(Qt.NoFocus)
        self._harmony_btn.setCursor(Qt.PointingHandCursor)
        self._harmony_btn.setToolTip("Colour harmonies of the brush colour: its opposite, split opposite, "
                                     "neighbours, triad, tetrad, square, tints & shades, tones. "
                                     "Choose one: its colours go into the palette as a row")
        self._harmony_btn.setStyleSheet(
            "QToolButton { background: transparent; border: 1px solid transparent; border-radius: 3px;"
            " padding: 0px; }"
            "QToolButton:hover { background: #3a3d41; border: 1px solid #5a5d61; }")
        self._harmony_btn.clicked.connect(self.show_harmonies)
        header.addWidget(self._harmony_btn, 0)

        self._close_btn = QToolButton()
        self._close_btn.setText("✕")
        self._close_btn.setFixedSize(18, 18)
        self._close_btn.setToolTip("Close palette panel")
        self._close_btn.setCursor(Qt.PointingHandCursor)
        self._close_btn.setStyleSheet(
            "QToolButton { color: #c8c8c8; background: transparent;"
            " border: none; font-weight: bold; font-size: 10pt; padding: 0px; }"
            "QToolButton:hover { color: #fff; background: #c54040;"
            " border-radius: 3px; }"
        )
        self._close_btn.clicked.connect(self._on_close_clicked)
        header.addWidget(self._close_btn, 0)

        inner.addLayout(header)

        # ── ◐ Values: the value scale, always there ──
        self._value_steps = 10
        values_head = QHBoxLayout()
        values_head.setContentsMargins(2, 0, 0, 0)
        values_head.setSpacing(4)
        values_label = QLabel("◐ Values")
        values_label.setStyleSheet("QLabel { color: #a8a8a8; font-size: 8pt; background: transparent; }")
        values_label.setToolTip("A value scale for studies: black (1) to white, in steps of equal "
                                "perceived lightness. Click one to paint with it")
        values_head.addWidget(values_label, 1)
        self._value_spin = QSpinBox()
        self._value_spin.setRange(2, 10)
        self._value_spin.setValue(self._value_steps)
        self._value_spin.setFixedWidth(44)
        self._value_spin.setToolTip("How many values from black to white (2-10)")
        self._value_spin.setStyleSheet("QSpinBox { color: #c8c8c8; background: #1e1f22; border: 1px solid #444;"
                                       " border-radius: 3px; font-size: 8pt; }")
        self._value_spin.valueChanged.connect(self._on_value_steps)
        values_head.addWidget(self._value_spin, 0)
        inner.addLayout(values_head)
        self._values_row = QWidget()
        self._values_row.setStyleSheet("background: transparent;")
        # (a grid: at most PER_LINE side by side, 9 and 10 on a second line)
        self._values_layout = QGridLayout(self._values_row)
        self._values_layout.setContentsMargins(0, 0, 0, 0)
        self._values_layout.setSpacing(self.GAP)
        self._values_layout.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        inner.addWidget(self._values_row, 0)
        self._build_values()

        # ── 🎨 / 🧩 the numbered colours of Color groups / Object groups
        # (while those effects are on) - the numbers written on the picture ──
        self._groups_box = QWidget()
        self._groups_box.setStyleSheet("background: transparent;")
        self._groups_layout = QVBoxLayout(self._groups_box)
        self._groups_layout.setContentsMargins(0, 0, 0, 0)
        self._groups_layout.setSpacing(self.GAP)
        inner.addWidget(self._groups_box, 0)
        self._group_rows = []
        self._groups_box.setVisible(False)

        # ── Rows container ──
        self._rows_container = QWidget()
        self._rows_container.setStyleSheet("background: transparent;")
        self._rows_container.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self._rows_layout = QVBoxLayout(self._rows_container)
        self._rows_layout.setContentsMargins(0, 0, 0, 0)
        self._rows_layout.setSpacing(self.GAP)
        inner.addWidget(self._rows_container, 0)

        # Empty-state placeholder
        self._empty_label = QLabel("(no colors yet — click on the image, ✨ extract, or the wheel above for harmonies)")
        self._empty_label.setStyleSheet(
            "QLabel { color: #888; font-size: 8pt; padding: 2px 4px;"
            " background: transparent; font-style: italic; }"
        )
        self._empty_label.setWordWrap(True)     # (one line, it held the panel wide - a narrow one cut it off)
        inner.addWidget(self._empty_label)
        inner.addStretch(1)         # (height past the squares: empty, under them)

        # ── Bottom: resize grip on the right ──
        bottom = QHBoxLayout()
        bottom.setContentsMargins(0, 0, 0, 0)
        bottom.setSpacing(0)
        bottom.addStretch(1)
        self._size_grip = QSizeGrip(self._bg)
        self._size_grip.setFixedSize(14, 14)
        bottom.addWidget(self._size_grip, 0, Qt.AlignRight | Qt.AlignBottom)
        inner.addLayout(bottom)

        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(self.MIN_W, self.MIN_H)
        self.resize(self.DEFAULT_W, self.DEFAULT_H)
        self.set_rows([])

    # ───────────── public API ─────────────
    def set_rows(self, rows):
        """Rebuild the panel from a list of rows (each row is list[hex_str])."""
        self._rows = [list(r) for r in (rows or [])]
        # Clear existing row widgets
        while self._rows_layout.count():
            it = self._rows_layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        # At most PER_LINE swatches side by side; a longer row wraps on.
        lines = []
        for row_colors in self._rows:
            for i in range(0, len(row_colors), self.PER_LINE):
                lines.append(row_colors[i:i + self.PER_LINE])
        self._picked_swatches = []
        for row_colors in lines:
            row_widget = QWidget(self._rows_container)
            row_widget.setStyleSheet("background: transparent;")
            row_layout = QHBoxLayout(row_widget)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(self.GAP)
            for hex_color in row_colors:
                sw = QToolButton(row_widget)
                self._picked_swatches.append(sw)
                sw.setToolTip(
                    f"{hex_color.upper()}  —  left-click: use as line color, right-click: remove"
                )
                sw.setStyleSheet(
                    f"QToolButton {{ background-color: {hex_color};"
                    f" border: 1px solid #444; margin: 0px; border-radius: 3px; }}"
                    f"QToolButton:hover {{ border: 1px solid {look.highlight()}; }}"
                )
                sw.clicked.connect(lambda checked=False, c=hex_color: self.swatch_clicked.emit(c))
                sw.setContextMenuPolicy(Qt.CustomContextMenu)
                sw.customContextMenuRequested.connect(
                    lambda _pos, c=hex_color: self.swatch_removed.emit(c)
                )
                row_layout.addWidget(sw, 0)
            row_layout.addStretch(1)        # (left-aligned: a short line keeps the columns)
            self._rows_layout.addWidget(row_widget, 0)
        # Empty state visibility
        non_empty = any(r for r in self._rows)
        self._empty_label.setVisible(not non_empty)
        self._rows_container.setVisible(non_empty)
        # NOTE: do not call adjustSize() — preserve the user's resized window
        self._fit_min_width()
        # ... and once more when the new rows have been laid: asked now, they are not
        # counted yet, and the panel stayed a row short (the last row cut off)
        QTimer.singleShot(0, self._fit_squares)

    def _fit_min_width(self):
        """The swatches as squares for the panel's width (see _fit_squares)."""
        self._fit_squares()

    def _side(self):
        """The squares' side for the panel's width: PER_LINE of them across."""
        room = self.width() - 16 - 2            # (the frame's margins and border)
        side = (room - self.GAP * (self.PER_LINE - 1)) // self.PER_LINE
        return max(self.SIDE_MIN, min(self.SIDE_MAX, side))

    def _fit_squares(self):
        """Every swatch a square, as big as the panel's width allows (8 a
        line, all rows in the same columns) - stretched, they were bars.
        The width sets them; the panel is at least as tall as they need,
        and height past that stays empty under them."""
        if getattr(self, '_fitting', False):
            return
        self._fitting = True
        try:
            side = self._side()
            for sw in self._value_swatches + self._group_swatches + self._picked_swatches:
                if sw.width() != side or sw.height() != side or sw.minimumWidth() != side:
                    sw.setFixedSize(side, side)
            need_w = max(self.MIN_W, 18 + self.PER_LINE * self.SIDE_MIN + self.GAP * (self.PER_LINE - 1))
            if self.minimumWidth() != need_w:
                self.setMinimumWidth(need_w)
            self._fit_height()
        finally:
            self._fitting = False

    def _fit_height(self):
        """At least as tall as the squares need (it grows; no minimum height:
        one left from bigger squares held the panel tall once narrower)."""
        lay = self.layout()
        if lay is None:
            return
        # The nested rows' layouts brought up to date, deepest first: left to
        # the event loop, each level passed its new size up one pass later,
        # and the height asked for was a step behind (too tall after the
        # squares shrank, too short after they grew)
        def depth(widget):
            n = 0
            while widget is not None and widget is not self:
                widget, n = widget.parentWidget(), n + 1
            return n
        nested = [wd for wd in self.findChildren(QWidget) if wd.layout() is not None]
        for wd in sorted(nested, key=depth, reverse=True):
            wd.layout().invalidate()
            wd.layout().activate()
        lay.invalidate()
        lay.activate()
        need = max(self.MIN_H, lay.minimumSize().height())
        if self.minimumHeight() != self.MIN_H:
            self.setMinimumHeight(self.MIN_H)
        if self.height() < need:
            self.resize(self.width(), need)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_squares()     # (a width: other squares; any size: tall enough for them)

    def set_value_steps(self, steps):
        """The value scale's number of steps (2-10), without a signal."""
        steps = max(2, min(10, int(steps)))
        if steps != self._value_steps:
            self._value_steps = steps
            self._value_spin.blockSignals(True)
            self._value_spin.setValue(steps)
            self._value_spin.blockSignals(False)
            self._build_values()

    def _on_value_steps(self, steps):
        self._value_steps = int(steps)
        self._build_values()
        self._fit_min_width()
        self.values_changed.emit(self._value_steps)

    def _build_values(self):
        while self._values_layout.count():
            item = self._values_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        scale = value_scale(self._value_steps)
        self._value_swatches = []
        for i, (hex_color, lightness) in enumerate(scale, 1):
            sw = QToolButton(self._values_row)
            self._value_swatches.append(sw)
            sw.setText(str(i))
            ink = "#000" if lightness > 55 else "#ddd"
            sw.setToolTip(f"Value {i} of {self._value_steps}  ·  L* {lightness:.0f}  ·  {hex_color.upper()}"
                          "  —  click: paint with it")
            sw.setStyleSheet(
                f"QToolButton {{ background-color: {hex_color}; color: {ink}; font-size: 7pt;"
                f" border: 1px solid #444; margin: 0px; padding: 0px; border-radius: 3px; }}"
                f"QToolButton:hover {{ border: 1px solid {look.highlight()}; }}")
            sw.clicked.connect(lambda checked=False, c=hex_color: self.swatch_clicked.emit(c))
            self._values_layout.addWidget(sw, (i - 1) // self.PER_LINE, (i - 1) % self.PER_LINE)
        self._fit_squares()

    GROUP_PER_LINE = PER_LINE   # numbered group swatches side by side at most (12 squeezed)

    def set_group_rows(self, rows):
        """[(title, [hex, ...])]: the numbered colours of the group effects,
        1 = the first (darkest). [] hides them."""
        rows = [(str(t), list(c)) for t, c in (rows or []) if c]
        if rows == self._group_rows:
            return
        self._group_rows = rows
        while self._groups_layout.count():
            item = self._groups_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._group_swatches = []
        for title, colors in rows:
            label = QLabel(title)
            label.setStyleSheet("QLabel { color: #a8a8a8; font-size: 8pt; background: transparent; }")
            label.setToolTip("The colours of this effect, numbered as on the picture (1 = darkest). "
                             "Click one to paint with it")
            self._groups_layout.addWidget(label)
            for at in range(0, len(colors), self.GROUP_PER_LINE):
                line = QWidget(self._groups_box)
                line.setStyleSheet("background: transparent;")
                lay = QHBoxLayout(line)
                lay.setContentsMargins(0, 0, 0, 0)
                lay.setSpacing(self.GAP)
                chunk = colors[at:at + self.GROUP_PER_LINE]
                for i, hex_color in enumerate(chunk, at + 1):
                    sw = _GroupSwatch(line)
                    sw.double_clicked.connect(
                        lambda t=title, n=i, c=hex_color: self.group_swatch_double_clicked.emit(t, n, c))
                    self._group_swatches.append(sw)
                    sw.setText(str(i))
                    r, g, b = (int(hex_color[k:k + 2], 16) for k in (1, 3, 5))
                    ink = "#000" if (0.2126 * r + 0.7152 * g + 0.0722 * b) > 140 else "#ddd"
                    tip = f"{title}  ·  {i}  ·  {hex_color.upper()}  —  click: paint with it"
                    if title.startswith("🍭 Rules: to"):
                        tip += "  ·  double-click: pick this family's colour yourself"
                    sw.setToolTip(tip)
                    sw.setStyleSheet(
                        f"QToolButton {{ background-color: {hex_color}; color: {ink}; font-size: 7pt;"
                        f" border: 1px solid #444; margin: 0px; padding: 0px; border-radius: 3px; }}"
                        f"QToolButton:hover {{ border: 1px solid {look.highlight()}; }}")
                    sw.clicked.connect(lambda checked=False, c=hex_color: self.swatch_clicked.emit(c))
                    lay.addWidget(sw, 0)
                lay.addStretch(1)               # (left-aligned: columns stay put)
                self._groups_layout.addWidget(line)
        self._groups_box.setVisible(bool(rows))
        self._fit_min_width()
        if rows:
            # (room for the rows: the panel grows if it was smaller)
            need = self.sizeHint().height()
            if self.height() < need:
                self.resize(self.width(), need)

    def set_colors(self, colors):
        """Backward-compatible wrapper: treat the flat list as a single row."""
        self.set_rows([list(colors or [])])

    # ───────────── harmonies ─────────────
    def show_harmonies(self):
        """The wheel button: the harmonies of base_colour() in a popup under it.
        Pressed again: the popup put away. The popup (for a check to click in)."""
        from PySide6.QtGui import QColor
        if self._harmony_popup is not None:
            self._harmony_popup.close()
            self._harmony_popup = None
            return None
        from random_image_viewer.widgets.harmony_popup import HarmonyPopup
        colour = None
        if callable(self.base_colour):
            try:
                colour = self.base_colour()
            except Exception:
                colour = None
        popup = HarmonyPopup(QColor(colour) if colour is not None else QColor('#c8503c'), self,
                             anchor=self._harmony_btn)
        popup.chosen.connect(self.harmony_chosen.emit)
        self._harmony_popup = popup
        popup.gone.connect(lambda: self._harmony_gone(popup))
        btn = self._harmony_btn
        popup.show_at(btn.mapToGlobal(btn.rect().bottomLeft()) + QPoint(0, 3))
        return popup

    def _harmony_gone(self, popup):
        if self._harmony_popup is popup:
            self._harmony_popup = None

    # ───────────── close button ─────────────
    def _on_close_clicked(self):
        self.closed.emit()
        self.hide()

    # ───────────── dragging ─────────────
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            # by the title row alone: a slider just missed moved the whole panel
            self._drag_offset = (event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                                 if on_title_row(self, self._header, event) else None)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and (event.buttons() & Qt.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            self._dragged = True
            self.dragging.emit()
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_offset = None
            if getattr(self, '_dragged', False):
                self._dragged = False
                self.drag_finished.emit()
            event.accept()
        else:
            super().mouseReleaseEvent(event)
