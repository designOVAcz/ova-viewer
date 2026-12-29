"""🎨 Real paint: everything that makes the digital paint behave like real
paint, in one floating panel of big buttons - instead of a right-click
submenu, where nobody found it.

  Brush   🔪 Palette knife (a brush mode), 🧊 the knife pushing paint, 🎨 the
          mixing palette
  Paint   💧 drying time, 🌬 dry all now, 👁 show what is wet, 🎨 paint load
  Canvas  🧵 the weave (tiles drawn from the real weave), its strength, and
          thin paint catching on the threads (tooth)

✨ "Make it real" turns it all on at once with good settings; "All off"
puts it back to plain digital paint. A pure view: the main window keeps
the state and calls set_state() whenever it changes (from here, the old
menu, a key ...).

Signals:
    changed(str, object)   a setting picked: 'dry', 'load', 'weave',
                           'strength', 'tooth', 'wet_view', 'knife' (bool)
    action(str)            'dry_all', 'push_knife', 'mixing', 'real', 'plain'
    closed()               ✕
"""

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QPainter, QPixmap, QTransform
from PySide6.QtWidgets import (QButtonGroup, QGridLayout, QHBoxLayout, QLabel, QToolButton,
                               QVBoxLayout, QWidget)

from random_image_viewer.widgets.title_drag import on_title_row

_TILE_CSS = (
    "QToolButton { color: #d6d8db; background: #232528; border: 1px solid #3c3f43;"
    " border-radius: 6px; padding: 2px; min-height: 0; font-size: 9pt; }"
    "QToolButton:hover { border-color: #6b7078; background: #2a2d31; }"
    "QToolButton:checked { color: #fff; background: #2f3a48; border: 1px solid #7aa2ff; }"
    "QToolButton:disabled { color: #6a6d70; }")
_CHIP_CSS = (
    "QToolButton { color: #c8cacd; background: #232528; border: 1px solid #3c3f43;"
    " border-radius: 4px; padding: 1px 6px; min-height: 0; font-size: 9pt; }"
    "QToolButton:hover { border-color: #6b7078; }"
    "QToolButton:checked { color: #fff; background: #2f3a48; border-color: #7aa2ff; }"
    "QToolButton:disabled { color: #5d6063; }")


def _emoji_icon(text, size=30):
    """An emoji as an icon, big (a QToolButton's text would be the font's size)."""
    pix = QPixmap(size * 2, size * 2)
    pix.setDevicePixelRatio(2.0)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    f = QFont("Segoe UI Emoji")
    f.setPixelSize(int(size * 0.78))
    p.setFont(f)
    p.drawText(QRectF(0, 0, size, size), Qt.AlignCenter, text)
    p.end()
    return QIcon(pix)


def _weave_icon(kind, size=QSize(46, 30)):
    """🧵 a swatch of the canvas texture itself on the grey canvas (2x, sharp), plain for Off."""
    from random_image_viewer.drawing import weave
    if kind:
        pix = QPixmap.fromImage(weave.swatch(kind, size.width() * 2, size.height() * 2))
    else:
        pix = QPixmap(size.width() * 2, size.height() * 2)
        pix.fill(QColor(150, 160, 175))
    pix.setDevicePixelRatio(2.0)
    return QIcon(pix)


class RealPaintWindow(QWidget):
    changed = Signal(str, object)
    action = Signal(str)
    closed = Signal()

    DRY = ((0, "Off"), (20, "20s"), (60, "1m"), (180, "3m"), (600, "10m"))
    LOAD = ((0, "∞"), (60, "Lots"), (24, "Some"), (8, "Little"))
    WEAVES = (('', "Off"), ('linen', "Linen"), ('raw_linen', "Raw linen"), ('canvas', "Canvas"),
              ('rough', "Rough"), ('hot_pressed', "Hot pressed"), ('cold_pressed', "Cold pressed"),
              ('rough_paper', "Rough paper"), ('handmade', "Handmade"))
    STRENGTHS = ((30, "Subtle"), (55, "Medium"), (85, "Strong"))

    WIDTH = 250             # as the 🖌 Brush panel

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle("Real paint")
        self.setFixedWidth(self.WIDTH)
        self._drag_offset = None
        self._quiet = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        bg = QWidget(self)
        bg.setObjectName("realBg")
        bg.setStyleSheet("#realBg { background-color: #2b2d30; border: 1px solid #4a4d50;"
                         " border-radius: 8px; }")
        outer.addWidget(bg)
        inner = QVBoxLayout(bg)
        inner.setContentsMargins(8, 6, 8, 8)
        inner.setSpacing(4)

        # -- title: drag it; ✨ all on, all off, ✕
        header = QHBoxLayout()
        header.setSpacing(3)
        self._header = QLabel("🧴 Real paint")
        self._header.setStyleSheet("QLabel { color: #c8c8c8; font-size: 10pt; font-weight: bold;"
                                   " padding: 2px 2px; background: transparent; }")
        self._header.setCursor(Qt.SizeAllCursor)
        self._header.setToolTip("Drag to move")
        header.addWidget(self._header, 1)
        real = self._chip("✨ Real", "Make it real - everything on at once: paint dries in a minute, the "
                          "brush runs out (Some), a cotton canvas whose threads catch thin paint")
        real.setCheckable(False)
        real.setStyleSheet(_CHIP_CSS + "QToolButton { color: #ffe08a; border-color: #8a7432; }")
        real.clicked.connect(lambda: self.action.emit('real'))
        header.addWidget(real)
        plain = self._chip("Off", "All off - back to plain digital paint: no drying, endless paint, "
                           "no weave")
        plain.setCheckable(False)
        plain.clicked.connect(lambda: self.action.emit('plain'))
        header.addWidget(plain)
        close = QToolButton()
        close.setText("✕")
        close.setFixedSize(18, 18)
        close.setToolTip("Put the panel away (the settings stay)")
        close.setStyleSheet(
            "QToolButton { color: #c8c8c8; background: transparent; border: none;"
            " font-weight: bold; font-size: 10pt; padding: 0px; }"
            "QToolButton:hover { color: #fff; background: #c54040; border-radius: 3px; }")
        close.clicked.connect(self._close)
        header.addWidget(close)
        inner.addLayout(header)

        # -- Brush: three across
        inner.addWidget(self._section("Brush"))
        row = QHBoxLayout()
        row.setSpacing(3)
        self._knife = self._tile("🔪", "Knife", "Palette knife: a brush mode - flat paint with sharp "
                                 "edges, the blade across the stroke. Click again: back to Paint")
        self._knife.toggled.connect(lambda on: self._emit('knife', on))
        row.addWidget(self._knife)
        self._push = self._tile("🧊", "Push", "Push knife: the knife pushing the paint that is there "
                                "along with it (Push mode, the blade's tip)")
        self._push.toggled.connect(self._on_push)
        row.addWidget(self._push)
        self._mixing = self._tile("🎨", "Mix", "Mixing palette: mix colours like paint on a slab, "
                                  "right-click a mix to paint with it")
        self._mixing.toggled.connect(self._on_mixing)
        row.addWidget(self._mixing)
        inner.addLayout(row)

        # -- Paint
        inner.addWidget(self._section("Paint"))
        self._dry = self._chips(inner, "💧 Dries", self.DRY, 'dry',
                                "How long paint stays wet: wet paint mixes and smears under "
                                "Blend, Smudge and wet hairs; dry paint stays put and new paint "
                                "lies over it")
        self._load = self._chips(inner, "🖌 Paint", self.LOAD, 'load',
                                 "How much paint the brush holds: it starts full at each stroke and "
                                 "runs dry as it goes - thinner, down to a dry scrape")
        row = QHBoxLayout()
        row.setSpacing(3)
        self._wet = self._tile("👁", "Wet", "Show the paint that is still wet: a blue sheen, "
                               "fading as it dries")
        self._wet.toggled.connect(lambda on: self._emit('wet_view', on))
        row.addWidget(self._wet)
        self._dry_all = self._tile("🌬", "Dry all", "Dry all the paint now - then glaze over it "
                                   "without stirring it up")
        self._dry_all.setCheckable(False)
        self._dry_all.clicked.connect(lambda: self.action.emit('dry_all'))
        row.addWidget(self._dry_all)
        inner.addLayout(row)
        # 💦 Wet canvas: water on it - paint stays wet and bleeds in; the
        # slider beside it: how much water (how far a stroke bleeds)
        self._wet_canvas = self._tile("💦", "Wet canvas", "Water on the canvas: all paint stays "
                                      "wet, and every painting stroke bleeds into the wet canvas as "
                                      "you lift the pen - soft, blooming, further into the canvas's gaps")
        from PySide6.QtWidgets import QSizePolicy
        self._wet_canvas.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._wet_canvas.setFixedWidth(104)
        self._wet_canvas.toggled.connect(lambda on: self._emit('wet_canvas', on))
        self._water, self._water_value = self._slider(inner, None, 5, 100, 'water',
                                                      "How much water: how far a stroke bleeds",
                                                      lead=self._wet_canvas)
        # 🌊 Flow: the wet paint goes on moving after the pen lifts - down the
        # Tilt (the slider beside it: how steep), the way the arrows say
        self._flow = self._tile("🌊", "Flow", "Wet paint goes on moving after you lift the pen: it "
                                "runs down the tilt, spreads wet into wet and stops where it dries. "
                                "Needs the wet canvas and a GPU brush on a Normal layer; the next "
                                "stroke, an undo or a zoom fixes it where it is")
        self._flow.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._flow.setFixedWidth(104)
        self._flow.toggled.connect(lambda on: self._emit('flow', on))
        self._tilt, self._tilt_value = self._slider(inner, None, 0, 100, 'tilt',
                                                    "Tilt: how steep the sheet stands - how fast the wet "
                                                    "paint runs. 0: flat, it only spreads",
                                                    lead=self._flow)
        self._flow_dirs = self._chips(inner, "Runs", ((90, "↓"), (135, "↙"), (180, "←"), (225, "↖"),
                                                      (270, "↑"), (315, "↗"), (0, "→"), (45, "↘"),
                                                      (-1, "✳")),
                                      'flow_angle', "Which way the sheet is tilted: where the wet paint runs. "
                                      "✳: out from the middle of the picture, every way")

        # -- Canvas: the textures in two rows of five, their names in the tips
        self._canvas_title = self._section("Canvas")
        inner.addWidget(self._canvas_title)
        grid = QGridLayout()
        grid.setSpacing(3)
        self._weave = QButtonGroup(self)
        self._weave.setExclusive(True)
        self._weave_btns = {}
        self._weave_names = dict(self.WEAVES)
        tips = {'': "No canvas texture: a smooth surface",
                'linen': "Fine linen - a close, even weave (photo-scanned)",
                'raw_linen': "Raw linen - uneven, slubby threads (photo-scanned)",
                'canvas': "Cotton canvas - the classic painting canvas (photo-scanned)",
                'rough': "Rough canvas - coarse, open threads (photo-scanned)",
                'hot_pressed': "Hot pressed paper - nearly smooth, a very fine grain (pen, fine detail)",
                'cold_pressed': "Cold pressed paper - the classic watercolour paper, a medium tooth",
                'rough_paper': "Rough paper - a coarse, open surface with deep hollows (dry brush, "
                               "granulation)",
                'handmade': "Handmade paper - fibres lying every way, an uneven mould-made sheet"}
        cell = QSize(42, 30)
        for i, (kind, name) in enumerate(self.WEAVES):
            b = QToolButton()
            b.setCheckable(True)
            b.setIcon(_weave_icon(kind, QSize(36, 22)))
            b.setIconSize(QSize(36, 22))
            b.setFixedSize(cell)
            b.setStyleSheet(_TILE_CSS)
            b.setToolTip(f"{name}: {tips[kind]}")
            b.toggled.connect(lambda on, k=kind: on and (self._show_weave(k), self._emit('weave', k)))
            self._weave.addButton(b)
            self._weave_btns[kind] = b
            grid.addWidget(b, i // 5, i % 5)
        own = QToolButton()
        own.setCheckable(True)
        own.setIcon(_emoji_icon("📁", 22))
        own.setIconSize(QSize(22, 22))
        own.setFixedSize(cell)
        own.setStyleSheet(_TILE_CSS)
        own.setToolTip("Your own canvas: a photo or scan of one, tiled over the sheet")
        own.clicked.connect(lambda: self.action.emit('own_canvas'))
        self._weave.addButton(own)
        self._own = own
        n = len(self.WEAVES)
        grid.addWidget(own, n // 5, n % 5)
        inner.addLayout(grid)
        # 🎨 the canvas's colour under the weave: the picker (with the Ova
        # palette in it), or the brush's colour straight
        crow = QHBoxLayout()
        crow.setSpacing(4)
        crow.addWidget(self._label("Colour"))
        self.colour_button = QToolButton()
        self.colour_button.setFixedSize(40, 22)
        self.colour_button.setToolTip("The canvas sheet's colour - the grey under the texture in Studio, "
                                      "on a sketch and on a Canvas layer: click to pick one (the Ova palette "
                                      "and the picture's colours are in the picker)")
        self.colour_button.clicked.connect(lambda: self.action.emit('canvas_colour'))
        crow.addWidget(self.colour_button)
        from_brush = self._chip("🖌 Brush colour", "The canvas sheet takes the brush's colour "
                                "(pick it from the palette first)")
        from_brush.setCheckable(False)
        from_brush.clicked.connect(lambda: self.action.emit('canvas_colour_brush'))
        crow.addWidget(from_brush)
        crow.addStretch(1)
        inner.addLayout(crow)
        # Strength: any amount; applied as it is let go - each change lights
        # the canvas and its tooth again
        self._strength, self._strength_value = self._slider(
            inner, "Strength", 5, 100, 'strength',
            "How strongly the canvas shows - and how much thin paint skips over its threads")
        # 🧵 Scale: the threads bigger or finer than the canvas kind's own
        self._scale, self._scale_value = self._slider(inner, "Scale", 25, 400, 'scale',
                                                      "How big the canvas's threads are (100 %: as the "
                                                      "canvas kind is woven)")
        # Surface: the same weave worn soft or left rough (weave.SURFACE)
        self._rough, self._rough_value = self._slider(
            inner, "Surface", 0, 100, 'rough',
            "Soft to rough. 50 %: the canvas as it is. Lower: the threads rounded off - thin paint "
            "lies evenly, the weave shows fainter. Higher: sharper tops and deeper gaps - a dry "
            "brush skips, a glaze breaks up")
        self._tooth = self._chip("🧵 Thin paint catches on threads",
                                 "Tooth: thin paint - a glaze, a soft edge, a brush running dry - "
                                 "lies only on the raised threads, as on a real canvas")
        self._tooth.toggled.connect(lambda on: self._emit('tooth', on))
        inner.addWidget(self._tooth)

    # -- pieces
    @staticmethod
    def _section(text):
        label = QLabel(text.upper())
        label.setStyleSheet("QLabel { color: #8d9298; font-size: 8pt; font-weight: bold;"
                            " letter-spacing: 1px; padding-top: 3px; background: transparent; }")
        return label

    @staticmethod
    def _label(text, tip=None):
        label = QLabel(text)
        label.setFixedWidth(52)
        if tip:
            label.setToolTip(tip)
        label.setStyleSheet("QLabel { color: #b7bcc1; font-size: 9pt; background: transparent; }")
        return label

    def _show_weave(self, kind):
        """The canvas section's title names the texture picked (the swatches
        have no text of their own)."""
        name = self._weave_names.get(kind)
        if kind and kind.startswith('file:'):
            name = "your own"
        self._canvas_title.setText("CANVAS" + (f"  ·  {name}" if kind else "  ·  off"))

    @staticmethod
    def _tile(emoji, name, tip):
        """A toggle: the emoji beside its name, as wide as its share of the row."""
        from PySide6.QtWidgets import QSizePolicy
        b = QToolButton()
        b.setCheckable(True)
        b.setIcon(_emoji_icon(emoji, 18))
        b.setIconSize(QSize(18, 18))
        b.setText(name)
        b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        b.setFixedHeight(28)
        b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        b.setToolTip(tip)
        b.setStyleSheet(_TILE_CSS)
        return b

    @staticmethod
    def _chip(text, tip):
        b = QToolButton()
        b.setCheckable(True)
        b.setText(text)
        b.setToolTip(tip)
        b.setStyleSheet(_CHIP_CSS)
        return b

    def _chips(self, layout, title, choices, key, tip):
        from PySide6.QtWidgets import QSizePolicy
        row = QHBoxLayout()
        row.setSpacing(2)
        row.addWidget(self._label(title, tip))
        group = QButtonGroup(self)
        group.setExclusive(True)
        buttons = {}
        for value, name in choices:
            b = self._chip(name, tip)
            b.setStyleSheet(_CHIP_CSS + "QToolButton { padding: 1px 2px; }")
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            b.toggled.connect(lambda on, v=value: on and self._emit(key, v))
            group.addButton(b)
            buttons[value] = b
            row.addWidget(b)
        layout.addLayout(row)
        return buttons

    # -- out
    def _emit(self, key, value):
        if not self._quiet:
            self.changed.emit(key, value)

    def _slider(self, layout, title, lo, hi, key, tip, lead=None):
        """A labelled slider row in *layout* emitting changed(*key*, value): a
        click or the wheel at once, a drag when let go. (slider, value label)."""
        from random_image_viewer.widgets.clickable_slider import ClickableSlider
        row = QHBoxLayout()
        row.setSpacing(4)
        row.addWidget(lead if lead is not None else self._label(title, tip))
        slider = ClickableSlider(Qt.Horizontal)
        slider.setRange(lo, hi)
        slider.setToolTip(tip)
        value = QLabel("")
        value.setFixedWidth(36)
        value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        value.setStyleSheet("QLabel { color: #b7bcc1; font-size: 9pt; background: transparent; }")

        def moved(v):
            value.setText(f"{v}%")
            if not slider.isSliderDown():
                self._emit(key, v)
        slider.valueChanged.connect(moved)
        slider.sliderReleased.connect(lambda: self._emit(key, slider.value()))
        row.addWidget(slider, 1)
        row.addWidget(value)
        layout.addLayout(row)
        return slider, value

    def _set_slider(self, slider, label, v):
        if v is not None and not slider.isSliderDown():
            slider.setValue(int(v))
            label.setText(f"{int(v)}%")

    def _on_push(self, on):
        if self._quiet:
            return
        if on:
            self.action.emit('push_knife')
        else:
            self.changed.emit('knife', False)       # back to Paint

    def _on_mixing(self, on):
        if not self._quiet:
            self.action.emit('mixing' if on else 'mixing_off')

    # -- in
    def set_state(self, state):
        """Show *state*: {'dry', 'load', 'weave', 'strength', 'tooth',
        'wet_view', 'mode', 'push_knife', 'mixing'}."""
        self._quiet = True
        try:
            if (state.get('weave') or '').startswith('file:'):
                self._own.setChecked(True)
            for buttons, key in ((self._dry, 'dry'), (self._load, 'load'), (self._weave_btns, 'weave')):
                b = buttons.get(state.get(key))
                if b is not None and not b.isChecked():
                    b.setChecked(True)
            self._set_slider(self._strength, self._strength_value, state.get('strength'))
            self._show_weave(state.get('weave') or '')
            self._tooth.setChecked(bool(state.get('tooth')))
            self._wet.setChecked(bool(state.get('wet_view')))
            self._knife.setChecked(state.get('mode') == 'knife')
            self._push.setChecked(bool(state.get('push_knife')))
            self._mixing.setChecked(bool(state.get('mixing')))
            drying = bool(state.get('dry'))
            self._wet.setEnabled(drying or bool(state.get('wet_view')))
            self._dry_all.setEnabled(drying)
            weave = bool(state.get('weave'))
            self._strength.setEnabled(weave)
            self._tooth.setEnabled(weave)
            self._set_slider(self._scale, self._scale_value, state.get('scale'))
            self._scale.setEnabled(weave)
            self._set_slider(self._rough, self._rough_value, state.get('rough'))
            self._rough.setEnabled(weave)
            self._wet_canvas.setChecked(bool(state.get('wet_canvas')))
            self._water.setEnabled(bool(state.get('wet_canvas')))
            self._set_slider(self._water, self._water_value, state.get('water'))
            flow = bool(state.get('flow'))
            self._flow.setChecked(flow)
            self._tilt.setEnabled(flow)
            self._set_slider(self._tilt, self._tilt_value, state.get('tilt'))
            angle = state.get('flow_angle')
            if angle is not None and angle < 0:
                near = -1
            else:
                angle = 90 if angle is None else angle
                near = min((a for a in self._flow_dirs if a >= 0),
                           key=lambda a: min(abs(a - angle), 360 - abs(a - angle)))
            for a, b in self._flow_dirs.items():
                b.setEnabled(flow)
                if a == near and not b.isChecked():
                    b.setChecked(True)
            colour = state.get('canvas_color')
            if colour:
                self.colour_button.setStyleSheet(
                    f"QToolButton {{ background: {colour}; border: 1px solid #8a9096; border-radius: 5px; }}"
                    "QToolButton:hover { border: 1px solid #d0d4d8; }")
        finally:
            self._quiet = False

    def _close(self):
        self.hide()
        self.closed.emit()

    # -- moved by the title row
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
