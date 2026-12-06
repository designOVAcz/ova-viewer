"""Floating Brush panel.

The brush tips (Round, then the imported PNG textures) as a grid of swatches,
with how the textured tip is laid down below: spacing, rotation, pressure and
colour jitter. Same frameless, draggable palette as the Layers panel.

A pure view: the settings live in the main window, which fills this widget
through ``set_textures`` / ``set_settings`` and listens to its signals.
"""

from PySide6.QtWidgets import (QWidget, QHBoxLayout, QVBoxLayout, QLabel, QToolButton,
                               QListWidget, QListWidgetItem, QComboBox, QCheckBox,
                               QAbstractItemView, QListView)
from PySide6.QtCore import Qt, Signal, QSize
from PySide6.QtGui import QIcon, QPixmap, QPainter, QColor

from random_image_viewer.widgets.clickable_slider import ClickableSlider
from random_image_viewer.widgets.title_drag import on_title_row

SWATCH = 40


class BrushWindow(QWidget):
    texture_chosen = Signal(str)            # '' = the round brush
    setting_changed = Signal(str, object)
    size_changed = Signal(int, bool)        # slider position, and whether the drag is over
    opacity_changed = Signal(int)           # opacity of the next marks, 0-100 %
    folder_requested = Signal()
    files_requested = Signal()
    remove_requested = Signal(str)
    reset_requested = Signal()
    closed = Signal()
    drag_finished = Signal()                # moved by hand (it leaves / rejoins the dock)
    gradient_colour_requested = Signal()    # 🌈 the swatch clicked: the app's colour picker for it

    WIDTH = 250

    # key, label, range, unit, tooltip
    _SLIDERS = (
        ('smear_grab', 'Grab', (0, 100), '%',
         "Smear: how firmly each hair grabs paint that stands out from what is around it "
         "(a line, a speck, an edge) and carries it along whole - Drag sets how far. "
         "0 %: it only blends what it passes"),
        ('smear_edge', 'Edge', (0, 100), '%',
         "Smear: how much a colour must stand out to be grabbed. Low: faint detail and "
         "soft edges are carried too. High: only strong lines and specks"),
        ('smear_blur', 'Blur', (0, 100), '%',
         "Smear: how much the hairs also mix what they pass into a soft smudge. "
         "0 %: no blur - only what is grabbed moves"),
        ('push_ice', 'Ice', (0, 100), '%',
         "Push: how unevenly the pixels move - 0 % a clean liquify push (the paint bends "
         "and is shoved along whole), higher cracks it into icy fragments (HeavyPaint's "
         "Blur Ice). A textured tip breaks it up more"),
        ('water_wet', 'Wet', (0, 100), '%',
         "Watercolor: how wet - wet feathers the edge out and the wash dries a little "
         "blotchy; dry gives a crisp edge that breaks on the paper's tooth (dry brush)"),
        ('water_edge', 'Edges', (0, 100), '%',
         "Watercolor: pigment pooled at the rim as it dries - a dark edge, the middle "
         "paler (wet edges). 0 %: an even wash"),
        ('water_grain', 'Granulate', (0, 100), '%',
         "Watercolor: pigment settled into the paper's valleys - a speckled, grainy wash"),
        ('water_bleed', 'Bleed', (0, 100), '%',
         "Watercolor: how much the edge wanders - an organic, bleeding outline instead "
         "of a clean round brush"),
        ('water_paper', 'Paper', (0, 100), '%',
         "Watercolor: the paper's tooth, from fine (hot press) to coarse (rough). The "
         "paper is the same under every stroke, fixed to the picture"),
        ('soft_softness', 'Softness', (0, 100), '%',
         "Soft tip: how much of its radius fades out - 0 % a hard disc, 100 % all feather "
         "(an airbrush)"),
        ('spray_spread', 'Spread', (1, 60), '×',
         "Spray: the cloud is the brush size times this - up to 20x (400 px -> 8000 px)"),
        ('spray_density', 'Specks', (1, 20000), '', "Spray: specks per stamp - few for a sparse dusting, "
         "thousands with a big Spread to cover large areas"),
        ('spray_speck', 'Speck', (1, 60), 'px', "Spray: speck size as drawn (screen px); they vary down to about half"),
        ('hair_count', 'Hairs', (4, 200), '', "Hair brush: how many hairs across the tip - few for "
                                               "coarse streaks, many for a fine, dense brush"),
        ('hair_vary', 'Vary', (0, 100), '%', "Hair brush: how much the hairs differ in thickness and "
                                             "strength - the gaps and faint hairs run along the stroke as streaks"),
        ('hair_ragged', 'Ragged', (0, 100), '%', "Hair brush: how much the hairs differ in length - a "
                                                 "frayed start and end of each stroke"),
        ('hair_soft', 'Hair edge', (0, 100), '%', "Hair brush: hard (0) to soft hair edges"),
        ('hair_width', 'Hair width', (1, 60), '‰', "Hair brush: each hair's thickness, in ‰ of the "
                                                   "brush size (8 ‰ of 108 px: under a pixel - "
                                                   "fine hairs). Thinner than a pixel, a hair shows fainter"),
        ('hair_flat', 'Flatness', (0, 100), '%', "Hair brush: 0 a round bundle (the same width whichever "
                                                 "way it turns), 100 a flat row of hairs (a thin line "
                                                 "when dragged edgeways, like a flat brush)"),
        ('hair_shape', 'Bristle', (0, 100), '%', "Hair brush: each hair's tip - 0 round, up to a long flat "
                                                 "dab turned at random: a wide ribbon where it drags "
                                                 "broadside, a thin line edgeways (HeavyPaint's bristles)"),
        ('hair_wet', 'Wet', (0, 100), '%', "Hair brush: how much each hair picks up the paint under it and "
                                           "smears it on - wet into wet. 0: clean paint. The colours it "
                                           "picked up stay with the stroke (undo, projects, export)"),
        ('hair_seed', 'Brush #', (0, 99), '', "Hair brush: another number, another brush - the same "
                                              "settings with other hairs"),
        ('rake_tines', 'Tines', (2, 40), '', "Rake: how many tines in the row (the row is the brush size wide)"),
        ('rake_tine', 'Tine', (5, 100), '%', "Rake: each tine's thickness, as a share of the gap between "
                                             "them - 100 % and they touch"),
        ('rake_wobble', 'Wobble', (0, 100), '%', "Rake: how much the tines differ in size, place and "
                                                 "strength, like a worn rake - 0 % lays ruled lines"),
        ('smoothing', 'Smoothing', (0, 100), '%',
         "Steadies the pen's line: shaky slow lines come out smooth, quick strokes "
         "hardly lag. 0 %: the pen's points exactly as they come"),
        ('pressure_curve', 'Firmness', (-50, 50), '',
         "Pen pressure curve: below 0 a light touch already gives a lot (soft pen), "
         "above 0 it takes a firmer press. 0: as the pen reports it"),
        ('spacing', 'Spacing', (1, 200), '%', "Gap between stamps, as a share of their size"),
        ('angle', 'Angle', (0, 359), '°', "Turns every stamp by this much"),
        ('angle_jitter', 'Angle ±', (0, 180), '°', "Random turn per stamp, either way"),
        ('scatter', 'Scatter', (0, 300), '%',
         "Throws each stamp off the stroke at random, up to this share of its size (airbrush, dust)"),
        ('size_jitter', 'Size ±', (0, 100), '%', "Each stamp up to this much smaller, at random"),
        ('hue_jitter', 'Hue ±', (0, 100), '%',
         "Colour jitter: hue - round the colour wheel, value and intensity kept "
         "(100 % = anywhere on the wheel)"),
        ('sat_jitter', 'Sat ±', (0, 100), '%',
         "Colour jitter: saturation (chroma) - more intense, or greyer towards the grey of "
         "the same value; never lighter or darker (100 % = grey .. twice as intense)"),
        ('val_jitter', 'Value ±', (0, 100), '%',
         "Colour jitter: value - lighter or darker, its place on a grey scale, at the same "
         "intensity; the same step looks the same on every hue (100 % = black .. white)"),
    )

    def __init__(self, parent=None):
        super().__init__(
            parent,
            Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint,
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle("Brush")
        self.setFixedWidth(self.WIDTH)

        self._drag_offset = None
        self._quiet = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        bg = QWidget(self)
        bg.setObjectName("brushBg")
        bg.setStyleSheet(
            "#brushBg {"
            " background-color: #2b2d30;"
            " border: 1px solid #4a4d50;"
            " border-radius: 8px;"
            "}"
            "QLabel, QCheckBox { color: #b7bcc1; }"
        )
        outer.addWidget(bg)
        inner = QVBoxLayout(bg)
        inner.setContentsMargins(10, 6, 10, 10)
        inner.setSpacing(5)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        title = self._title_label = QLabel("\U0001F58C Brush")
        title.setCursor(Qt.SizeAllCursor)
        title.setToolTip("Drag here to move the panel")
        header.addWidget(title, 1)
        reset_btn = QToolButton()
        reset_btn.setText("↺")
        reset_btn.setFixedSize(20, 20)
        reset_btn.setToolTip("Reset the brush settings to the defaults "
                             "(keeps the tip, mode, size and colour)")
        reset_btn.clicked.connect(self.reset_requested)
        header.addWidget(reset_btn)
        close_btn = QToolButton()
        close_btn.setText("✕")
        close_btn.setFixedSize(20, 20)
        close_btn.setToolTip("Close")
        close_btn.clicked.connect(self.closed)
        header.addWidget(close_btn)
        inner.addLayout(header)

        mode_row = QHBoxLayout()
        mode_row.setContentsMargins(0, 0, 0, 0)
        self._mode = QComboBox()
        self._mode.addItem("🖍 Paint", 'paint')
        self._mode.addItem("💧 Blend", 'blend')
        self._mode.addItem("👆 Smudge", 'smudge')
        self._mode.addItem("🕘 History", 'history')
        self._mode.addItem("🎯 Pick blend", 'pick')
        self._mode.addItem("🧽 Erase", 'erase')
        self._mode.addItem("🌊 Smear", 'smear')
        self._mode.addItem("🧊 Push (liquify)", 'push')
        self._mode.setToolTip("Paint: the brush colour. Blend: mixed with what is under it. "
                              "Smudge: drags the colours under the pen along. Pick blend: Blend "
                              "with the colour under the pen where the stroke starts. Erase: the "
                              "brush rubs out what is drawn on this layer. Smear: drags the paint "
                              "under it into sharp streaks. Push: liquify - moves the paint "
                              "under it along as a mass, Ice cracks it (keys 1-8).\n"
                              "Lines and shapes take the mode too: a line runs the brush along it, "
                              "a shape is worked over inside its outline. For colour, gradient or "
                              "star lines and shapes: Paint")
        self._mode.currentIndexChanged.connect(self._on_mode)
        mode_row.addWidget(self._mode, 1)
        inner.addLayout(mode_row)

        # Brush size, the toolbar slider's twin (same curved track: the main
        # window turns positions into px and keeps the two in step).
        size_row = QHBoxLayout()
        size_row.setContentsMargins(0, 0, 0, 0)
        size_name = QLabel("Size")
        size_name.setFixedWidth(52)
        size_row.addWidget(size_name)
        self._size = ClickableSlider(Qt.Horizontal)
        self._size.setRange(0, 1000)
        self._size.setToolTip("Brush size (1-400 px), the same as the toolbar's")
        self._size_value = QLabel("")
        self._size_value.setFixedWidth(36)
        self._size_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._size.valueChanged.connect(
            lambda pos: self._quiet or self.size_changed.emit(pos, not self._size.isSliderDown()))
        self._size.sliderReleased.connect(lambda: self.size_changed.emit(self._size.value(), True))
        size_row.addWidget(self._size, 1)
        size_row.addWidget(self._size_value)
        inner.addLayout(size_row)

        # Opacity of the next marks, the DRAW panel's slider's twin.
        opacity_row = QHBoxLayout()
        opacity_row.setContentsMargins(0, 0, 0, 0)
        opacity_name = QLabel("Opacity")
        opacity_name.setFixedWidth(52)
        opacity_row.addWidget(opacity_name)
        self._opacity = ClickableSlider(Qt.Horizontal)
        self._opacity.setRange(0, 100)
        self._opacity.setToolTip("Opacity of the next marks (0-100 %), the same as the DRAW panel's")
        self._opacity_value = QLabel("")
        self._opacity_value.setFixedWidth(36)
        self._opacity_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._opacity.valueChanged.connect(
            lambda pct: self._quiet or self.opacity_changed.emit(pct))
        opacity_row.addWidget(self._opacity, 1)
        opacity_row.addWidget(self._opacity_value)
        inner.addLayout(opacity_row)

        mix_row = QHBoxLayout()
        mix_row.setContentsMargins(0, 0, 0, 0)
        self._mix_name = QLabel("Mix")
        self._mix_name.setFixedWidth(52)
        mix_row.addWidget(self._mix_name)
        self._mix = ClickableSlider(Qt.Horizontal)
        self._mix.setRange(0, 100)
        self._mix_value = QLabel("")
        self._mix_value.setFixedWidth(36)
        self._mix_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._mix.valueChanged.connect(
            lambda v: self._on_slider('mix', v, '%', self._mix_value))
        mix_row.addWidget(self._mix, 1)
        mix_row.addWidget(self._mix_value)
        inner.addLayout(mix_row)
        self._mode_value = 'paint'

        self._list = QListWidget()
        self._list.setViewMode(QListView.IconMode)
        self._list.setIconSize(QSize(SWATCH, SWATCH))
        self._list.setGridSize(QSize(SWATCH + 6, SWATCH + 6))
        self._list.setResizeMode(QListView.Adjust)
        self._list.setMovement(QListView.Static)
        self._list.setSelectionMode(QAbstractItemView.SingleSelection)
        self._list.setStyleSheet("QListWidget { background: #1f2123; border: 1px solid #3a3d40; }")
        self._list.setFixedHeight((SWATCH + 6) * 3 + 6)
        self._list.setToolTip("Brush tip: Round, or a PNG texture")
        self._list.currentItemChanged.connect(self._on_item)
        inner.addWidget(self._list)

        files = QHBoxLayout()
        files.setContentsMargins(0, 0, 0, 0)
        files.setSpacing(4)
        files.addWidget(self._tool_button("📁", "Use every PNG in a folder", self.folder_requested.emit))
        files.addWidget(self._tool_button("+", "Add PNG textures", self.files_requested.emit))
        self._remove_btn = self._tool_button(
            "−", "Take this texture off the list (the file stays)", self._on_remove)
        files.addWidget(self._remove_btn)
        self._name = QLabel("")
        self._name.setStyleSheet("color: #8a8f95; font-size: 10px;")
        files.addWidget(self._name, 1)
        inner.addLayout(files)

        from random_image_viewer.drawing.layers import BLEND_MODES
        self._brush_blend = QComboBox()
        for name in BLEND_MODES:
            self._brush_blend.addItem(f"Brush blend: {name}", name)
        self._brush_blend.setToolTip(
            "🖍 Paint / 🕘 History: how the stroke mixes with everything under it (the picture "
            "and the layers up to this one) - Multiply darkens, Screen lightens, Overlay / Soft "
            "Light add contrast, Difference inverts... History in a blend mode mixes the "
            "original picture back into the painting. Kept as the pixels it made, like a "
            "Blend stroke. Normal: an ordinary stroke")
        self._brush_blend.currentIndexChanged.connect(
            lambda i: self._emit('brush_blend', self._brush_blend.itemData(i)))
        inner.addWidget(self._brush_blend)

        self._sample = QComboBox()
        self._sample.addItem("Sample: this layer and below", 'below')
        self._sample.addItem("Sample: this layer only", 'layer')
        self._sample.addItem("Sample: everything on screen", 'all')
        self._sample.setToolTip(
            "What Blend and Smudge pick their colour up from. This layer and below: the "
            "picture (with its effects) and the layers up to this one - never the ones above. "
            "This layer only: just its own paint; where it is empty a smudge lays nothing. "
            "Everything on screen: all layers, above included")
        self._sample.currentIndexChanged.connect(
            lambda i: self._emit('sample', self._sample.itemData(i)))
        inner.addWidget(self._sample)

        self._pigment = QComboBox()
        self._pigment.addItem("Mix: like paint (pigment)", True)
        self._pigment.addItem("Mix: like light", False)
        self._pigment.setToolTip(
            "How Blend and Smudge mix colours. Like paint: blue and yellow make green, "
            "red and blue a purple, white lightens without washing out. Like light: "
            "a plain average - blue and yellow make grey")
        self._pigment.currentIndexChanged.connect(
            lambda i: self._emit('pigment', self._pigment.itemData(i)))
        inner.addWidget(self._pigment)

        self._paint_mode = QComboBox()
        self._paint_mode.addItem("Paint: flat strokes (no build-up)", True)
        self._paint_mode.addItem("Paint: stamps build up", False)
        self._paint_mode.setToolTip(
            "Flat: a stroke is as strong as its strongest stamp, so the tip's gaps run "
            "along it as streaks (HeavyPaint). Build up: every stamp adds ink")
        self._paint_mode.currentIndexChanged.connect(
            lambda i: self._emit('flat', self._paint_mode.itemData(i)))
        inner.addWidget(self._paint_mode)

        self._angle_mode = QComboBox()
        self._angle_mode.addItem("Rotate: pen tilt, else stroke direction", 'auto')
        self._angle_mode.addItem("Rotate: stroke direction (ignore tilt)", 'direction')
        self._angle_mode.addItem("Rotate: fixed angle", 'fixed')
        self._angle_mode.setToolTip(
            "What turns each stamp. Pen tilt: the tip keeps the pen's lean whichever way you "
            "draw, so a flat tip drawn along its long side leaves a thin line, as a real one "
            "would. Stroke direction: it turns with the stroke and always lies across it")
        self._angle_mode.currentIndexChanged.connect(
            lambda i: self._emit('angle_mode', self._angle_mode.itemData(i)))
        inner.addWidget(self._angle_mode)

        self._sliders = {}
        self._slider_rows = {}
        for key, label, (lo, hi), unit, tip in self._SLIDERS:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            name = QLabel(label)
            name.setFixedWidth(52)
            row.addWidget(name)
            slider = ClickableSlider(Qt.Horizontal)
            slider.setRange(lo, hi)
            slider.setToolTip(tip)
            value = QLabel("")
            value.setFixedWidth(36)
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            slider.valueChanged.connect(
                lambda v, k=key, u=unit, lab=value: self._on_slider(k, v, u, lab))
            row.addWidget(slider, 1)
            row.addWidget(value)
            inner.addLayout(row)
            self._sliders[key] = (slider, value, unit)
            self._slider_rows[key] = (name, slider, value)

        self._jitter_mode = QComboBox()
        self._jitter_mode.addItem("Colour jitter: once per stroke", False)
        self._jitter_mode.addItem("Colour jitter: every stamp", True)
        self._jitter_mode.addItem("Colour jitter: across the tip (streaks)", 'streaks')
        self._jitter_mode.addItem("Colour jitter: every speck (particles)", 'particles')
        self._jitter_mode.setToolTip(
            "One shifted colour per stroke, a new one every stamp, or streaks: every bristle "
            "across the tip its own colour, running on along the stroke. With streaks, Blend and "
            "Smudge mix and drag the colours under each streak on their own. Particles: every "
            "speck of the tip its own colour (the Dust tip, a grainy texture)")
        self._jitter_mode.currentIndexChanged.connect(
            lambda i: self._emit('jitter_per_stamp', self._jitter_mode.itemData(i)))
        inner.addWidget(self._jitter_mode)

        self._jitter_marks = QCheckBox("Jitter lines && shapes too")
        self._jitter_marks.setToolTip(
            "Straight lines, polylines and filled shapes get colours jittered by Hue / Sat / "
            "Value ± as well, following the Colour jitter above: one per line or shape, a block "
            "per line-width (every stamp), bands along it (streaks) or every pixel (particles). "
            "Ruler lines get one colour each")
        self._jitter_marks.toggled.connect(lambda on: self._emit('jitter_marks', on))
        inner.addWidget(self._jitter_marks)

        self._lines_paint = QCheckBox("Lines are paint (else guides)")
        self._lines_paint.setToolTip(
            "On: new straight lines and polylines are part of the painting - the brushes "
            "smudge, blend, smear and cover them.\nOff: they are guides, drawn over the paint, "
            "hidden with \U0001F441 and copied across in ◧ Studio for measuring.\n"
            "Lines already drawn keep what they are; ruler lines are always guides")
        self._lines_paint.toggled.connect(lambda on: self._emit('lines_paint', on))
        inner.addWidget(self._lines_paint)

        # 🌈 the gradient tool (and shapes filled with a gradient)
        grad_row = QHBoxLayout()
        grad_row.setContentsMargins(0, 0, 0, 0)
        self._gradient_kind = QComboBox()
        self._gradient_kind.addItem("\U0001F308 Linear", 'linear')
        self._gradient_kind.addItem("\U0001F308 Radial", 'radial')
        self._gradient_kind.setToolTip("The \U0001F308 gradient tool: straight across (linear), "
                                       "or out from where the drag starts (radial)")
        self._gradient_kind.currentIndexChanged.connect(
            lambda i: self._emit('gradient', self._gradient_kind.itemData(i)))
        grad_row.addWidget(self._gradient_kind, 1)
        self._gradient_to = QComboBox()
        self._gradient_to.addItem("to transparent", False)
        self._gradient_to.addItem("to colour →", True)
        self._gradient_to.setToolTip("From the pen colour fading out, or into the second colour "
                                     "(the swatch beside: click to pick it)")
        self._gradient_to.currentIndexChanged.connect(lambda _i: self._emit_gradient_to())
        grad_row.addWidget(self._gradient_to, 1)
        self._gradient_swatch = QToolButton()
        self._gradient_swatch.setFixedSize(22, 22)
        self._gradient_swatch.setToolTip("The gradient's second colour - click to pick it")
        self._gradient_colour = QColor('#f0a030')
        self._paint_gradient_swatch()
        self._gradient_swatch.clicked.connect(self._pick_gradient_colour)
        grad_row.addWidget(self._gradient_swatch)
        inner.addLayout(grad_row)
        mid_row = QHBoxLayout()
        mid_row.setContentsMargins(0, 0, 0, 0)
        mid_name = QLabel("Middle")
        mid_name.setFixedWidth(52)
        mid_row.addWidget(mid_name)
        self._gradient_mid = ClickableSlider(Qt.Horizontal)
        self._gradient_mid.setRange(5, 95)
        self._gradient_mid.setToolTip(
            "\U0001F308 Where along the gradient its two colours are half mixed (the diamond on "
            "its guide line). 50 %: in the middle; lower: the second colour takes over sooner, "
            "higher: the first colour reaches further. Moving it also re-lays the gradient you "
            "just made, until you draw something else")
        self._gradient_mid_value = QLabel("")
        self._gradient_mid_value.setFixedWidth(36)
        self._gradient_mid_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._gradient_mid.valueChanged.connect(
            lambda v: self._on_slider('gradient_mid', v, '%', self._gradient_mid_value))
        mid_row.addWidget(self._gradient_mid, 1)
        mid_row.addWidget(self._gradient_mid_value)
        inner.addLayout(mid_row)
        self._shape_gradient = QCheckBox("Shapes fill with the gradient")
        self._shape_gradient.setToolTip(
            "Lasso, polygon, rectangle, ellipse and triangle fill with the gradient above "
            "instead of one colour: linear along the way you drag them (or their longer way), "
            "radial from their middle out")
        self._shape_gradient.toggled.connect(lambda on: self._emit('shape_gradient', on))
        inner.addWidget(self._shape_gradient)
        # 🖌 shapes fill through the brush's tip
        self._shape_texture = QCheckBox("🖌 Shapes fill with the brush texture")
        self._shape_texture.setToolTip(
            "Lasso, polygon, rectangle, ellipse and triangle fill through the tip of the brush in "
            "use: the tip stretched to cover the shape, the colour - or the gradient, with the box "
            "above - only where the tip is, cut to the shape. Each shape keeps the tip it was "
            "made with. Not with stars")
        self._shape_texture.toggled.connect(lambda on: self._emit('shape_texture', on))
        inner.addWidget(self._shape_texture)
        self._line_gradient = QCheckBox("Lines use the gradient")
        self._line_gradient.setToolTip(
            "Straight lines and polylines take the gradient above: linear runs along the line, "
            "round its bends (a closed one there and back, no seam), radial from its middle out. "
            "The nodes stay to drag, or click one and pick its colour. Ctrl+click on a node "
            "starts the next line there instead. Not the ruler lines")
        self._line_gradient.toggled.connect(lambda on: self._emit('line_gradient', on))
        inner.addWidget(self._line_gradient)

        # ✨ starfield fills: shapes fill with tiny random specks
        self._shape_stars = QCheckBox("✨ Shapes fill with stars")
        self._shape_stars.setToolTip(
            "Lasso, polygon, rectangle, ellipse and triangle fill with a starfield: tiny random "
            "specks of the pen colour with depth - most the smallest, far and faint, some near "
            "and bright, a few medium, big ones rare. Hue / Sat / Value ± above vary their colours. Drag a rectangle over "
            "the whole canvas to fill it in one go")
        self._shape_stars.toggled.connect(lambda on: self._emit('shape_stars', on))
        inner.addWidget(self._shape_stars)
        self._line_stars = QCheckBox("✨ Lines paint stars")
        self._line_stars.setToolTip(
            "Straight lines and polylines lay a band of stars along their way, densest and "
            "brightest in the middle (a Milky Way). Size is how wide the band is, kept apart "
            "from the lines' own size. Stars, Star size and Hue / Sat / Value ± work as for "
            "shapes. It wins over 'Lines use the gradient'")
        self._line_stars.toggled.connect(lambda on: self._emit('line_stars', on))
        inner.addWidget(self._line_stars)
        self._star_sliders = {}
        for key, label, (lo, hi), unit, tip in (
                ('stars_amount', 'Stars', (1, 100), '',
                 "How many stars: a few (1) to a dense dust (100)"),
                ('stars_size', 'Star size', (1, 8), 'px',
                 "The smallest star, in real screen pixels as drawn (1 = a single pixel); "
                 "a few grow up to 5x")):
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            name = QLabel(label)
            name.setFixedWidth(52)
            row.addWidget(name)
            slider = ClickableSlider(Qt.Horizontal)
            slider.setRange(lo, hi)
            slider.setToolTip(tip)
            value = QLabel("")
            value.setFixedWidth(36)
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            slider.valueChanged.connect(lambda v, k=key, u=unit, lab=value: self._on_slider(k, v, u, lab))
            row.addWidget(slider, 1)
            row.addWidget(value)
            inner.addLayout(row)
            self._star_sliders[key] = (slider, value, unit)

        checks = QHBoxLayout()
        checks.setContentsMargins(0, 0, 0, 0)
        checks.addWidget(QLabel("Pressure:"))
        self._size_pressure = QCheckBox("size")
        self._size_pressure.setToolTip("Lighter pressure, smaller stamps (needs 🎨 pen pressure on)")
        self._size_pressure.toggled.connect(lambda on: self._emit('size_pressure', on))
        checks.addWidget(self._size_pressure)
        self._opacity_pressure = QCheckBox("opacity")
        self._opacity_pressure.setToolTip("Lighter pressure, fainter stamps (needs 🎨 pen pressure on)")
        self._opacity_pressure.toggled.connect(lambda on: self._emit('opacity_pressure', on))
        checks.addWidget(self._opacity_pressure)
        checks.addStretch(1)
        inner.addLayout(checks)

        self._texture_widgets = [self._paint_mode, self._angle_mode, self._jitter_mode,
                                 self._size_pressure, self._opacity_pressure]

    @staticmethod
    def _tool_button(text, tip, slot):
        btn = QToolButton()
        btn.setText(text)
        btn.setToolTip(tip)
        btn.setFixedSize(24, 24)
        btn.clicked.connect(lambda: slot())
        return btn

    @staticmethod
    def _round_icon():
        pix = QPixmap(SWATCH, SWATCH)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(230, 230, 230))
        p.drawEllipse(8, 8, SWATCH - 16, SWATCH - 16)
        p.end()
        return QIcon(pix)

    def show_size(self, position, px):
        """Put the size slider at *position*, reading *px* - without echoing
        it back as a change."""
        quiet, self._quiet = self._quiet, True
        if not self._size.isSliderDown():
            self._size.setValue(int(position))
        self._size_value.setText(f"{int(px)}px")
        self._quiet = quiet

    def show_opacity(self, pct):
        """Put the opacity slider at *pct* % - without echoing it back."""
        quiet, self._quiet = self._quiet, True
        if not self._opacity.isSliderDown():
            self._opacity.setValue(int(pct))
        self._opacity_value.setText(f"{int(pct)}%")
        self._quiet = quiet

    def set_textures(self, textures, current):
        """*textures*: [(path, name, QImage thumbnail)]; *current*: the path in
        use, '' for Round."""
        self._quiet = True
        self._list.clear()
        item = QListWidgetItem(self._round_icon(), "")
        item.setData(Qt.UserRole, '')
        item.setToolTip("Round (the plain brush)")
        self._list.addItem(item)
        chosen = item
        for path, name, thumb in textures:
            item = QListWidgetItem(QIcon(QPixmap.fromImage(thumb)), "")
            item.setData(Qt.UserRole, path)
            item.setToolTip(f"{name}\n{path}")
            self._list.addItem(item)
            if path == current:
                chosen = item
        self._list.setCurrentItem(chosen)
        self._quiet = False
        self._show_current(chosen)

    def _on_mode(self, index):
        self._mode_value = self._mode.itemData(index)
        self._show_mix()
        self._show_current(self._list.currentItem())
        self._emit('mode', self._mode_value)

    def _show_mix(self):
        mode = self._mode_value
        self._mix.setEnabled(mode not in ('paint', 'erase'))
        if hasattr(self, '_sample'):
            self._sample.setEnabled(mode in ('blend', 'smudge', 'pick', 'smear', 'push'))
            self._pigment.setEnabled(mode in ('blend', 'smudge', 'pick'))
            self._brush_blend.setEnabled(mode in ('paint', 'history'))
        self._mix_name.setText({'smudge': "Carry", 'history': "Tint", 'smear': "Drag",
                                'push': "Strength"}.get(mode, "Mix"))
        self._mix.setToolTip({
            'push': "How far the paint follows the brush: 100 % the tip's middle carries it "
                    "all the way, less lets it slip and stretch",
            'smear': "How far grabbed paint is carried before it runs out (a few px at 0 %, "
                     "about 400 px at 100 %). Grab, Edge and Blur below shape the rest",
            'smudge': "How far the picked-up colour is dragged",
            'blend': "Blender brush: it drags the pixels under it along and mixes them. "
                     "Low: more of the brush colour goes in and it drags less far. "
                     "100 %: only moves what is there, the furthest",
            'pick': "Blend with the colour picked under the pen at the first touch. "
                    "Low: more of that colour goes in and it drags less far. "
                    "100 %: only moves what is there, the furthest",
            'history': "How much of the brush colour goes into the picture painted back "
                       "(0 %: the picture itself)",
        }.get(mode, "Blend / Smudge / History only"))

    def set_settings(self, settings):
        self._quiet = True
        self._mode_value = settings['mode']
        self._mode.setCurrentIndex(self._mode.findData(settings['mode']))
        self._mix.setValue(int(settings['mix']))
        self._mix_value.setText(f"{int(settings['mix'])}%")
        self._show_mix()
        for key, (slider, value, unit) in self._sliders.items():
            slider.setValue(int(settings[key]))
            value.setText(f"{int(settings[key])}{unit}")
        self._paint_mode.setCurrentIndex(self._paint_mode.findData(settings['flat']))
        self._sample.setCurrentIndex(max(0, self._sample.findData(settings.get('sample', 'below'))))
        self._brush_blend.setCurrentIndex(
            max(0, self._brush_blend.findData(settings.get('brush_blend', 'Normal'))))
        self._pigment.setCurrentIndex(max(0, self._pigment.findData(bool(settings.get('pigment', True)))))
        self._angle_mode.setCurrentIndex(self._angle_mode.findData(settings['angle_mode']))
        self._jitter_mode.setCurrentIndex(self._jitter_mode.findData(settings['jitter_per_stamp']))
        self._jitter_marks.setChecked(bool(settings.get('jitter_marks', False)))
        self._lines_paint.setChecked(bool(settings.get('lines_paint', True)))
        self._gradient_kind.setCurrentIndex(max(0, self._gradient_kind.findData(settings.get('gradient', 'linear'))))
        to = settings.get('gradient_to') or ''
        if to:
            self._gradient_colour = QColor(to)
            self._paint_gradient_swatch()
        self._gradient_to.setCurrentIndex(1 if to else 0)
        self._gradient_swatch.setEnabled(bool(to))
        self._shape_gradient.setChecked(bool(settings.get('shape_gradient', False)))
        self._shape_texture.setChecked(bool(settings.get('shape_texture', False)))
        self._line_gradient.setChecked(bool(settings.get('line_gradient', False)))
        self._shape_stars.setChecked(bool(settings.get('shape_stars', False)))
        self._line_stars.setChecked(bool(settings.get('line_stars', False)))
        for key, (slider, value, unit) in self._star_sliders.items():
            v = int(settings.get(key, {'stars_amount': 40, 'stars_size': 1}[key]))
            slider.setValue(v)
            value.setText(f"{v}{unit}")
        mid = int(settings.get('gradient_mid', 50))
        self._gradient_mid.setValue(mid)
        self._gradient_mid_value.setText(f"{mid}%")
        self._size_pressure.setChecked(settings['size_pressure'])
        self._opacity_pressure.setChecked(settings['opacity_pressure'])
        self._quiet = False
        self._show_current(self._list.currentItem())

    def _no_key_toggles(self):
        """The tick boxes never take the keys: after a click on one, Space
        flipped it again, unseen."""
        for box in self.findChildren(QCheckBox):
            box.setFocusPolicy(Qt.NoFocus)

    def _show_current(self, item):
        path = item.data(Qt.UserRole) if item is not None else ''
        self._remove_btn.setEnabled(bool(path) and not path.startswith(':'))   # built-ins stay
        self._name.setText(item.toolTip().split('\n')[0] if item is not None else "")
        # The settings below shape stamps: a texture, or Round when it blends
        # or smudges (painting Round is the plain pen).
        stamped = bool(path) or self._mode_value != 'paint'
        for widget in self._texture_widgets:
            # (the jitter mode also serves lines and shapes, as its sliders)
            widget.setEnabled(stamped or widget is self._jitter_mode)
        for key, (slider, _value, _unit) in self._sliders.items():
            # The colour jitter also serves lines and shapes (Jitter lines &
            # shapes too), so it stays usable with the plain round pen.
            slider.setEnabled(stamped or key in ('hue_jitter', 'sat_jitter', 'val_jitter'))
        # The Spray tip's own sliders show only with it.
        spray = bool(path) and path.startswith(':spray')
        rake = bool(path) and path.startswith(':rake')       # ... and the Rake's with it
        changed = False
        for key, widgets in self._slider_rows.items():
            for prefix, shown in (('spray_', spray), ('rake_', rake),
                                  ('hair_', bool(path) and path.startswith(':hairs')),
                                  ('soft_', bool(path) and path.startswith(':soft')),
                                  ('water_', bool(path) and path.startswith(':water')),
                                  ('smear_', self._mode_value == 'smear'),
                                  ('push_', self._mode_value == 'push')):
                if key.startswith(prefix) and widgets[0].isVisibleTo(self) != shown:
                    for widget in widgets:
                        widget.setVisible(shown)
                    changed = True
        if changed:
            self.adjustSize()

    def _on_item(self, item, _previous):
        if item is None:
            return
        self._show_current(item)
        if not self._quiet:
            self.texture_chosen.emit(item.data(Qt.UserRole))

    def _on_remove(self):
        item = self._list.currentItem()
        if item is not None and item.data(Qt.UserRole):
            self.remove_requested.emit(item.data(Qt.UserRole))

    def _on_slider(self, key, value, unit, label):
        label.setText(f"{value}{unit}")
        self._emit(key, value)

    def _emit(self, key, value):
        if not self._quiet:
            self.setting_changed.emit(key, value)

    # 🌈 the gradient's second colour
    def _paint_gradient_swatch(self):
        pix = QPixmap(16, 16)
        pix.fill(self._gradient_colour)
        self._gradient_swatch.setIcon(QIcon(pix))

    def _emit_gradient_to(self):
        on = bool(self._gradient_to.currentData())
        self._gradient_swatch.setEnabled(on)
        self._emit('gradient_to', self._gradient_colour.name() if on else '')

    def _pick_gradient_colour(self):
        # Ova's own picker (with the palette), opened by the app at the swatch
        self.gradient_colour_requested.emit()

    def gradient_colour(self):
        return QColor(self._gradient_colour)

    def gradient_swatch(self):
        return self._gradient_swatch

    def show_second_colour(self, colour):
        """The app's second colour changed (picked anywhere): the swatch,
        and - when the gradient goes to a colour - it goes to this one."""
        if not colour.isValid():
            return
        self._gradient_colour = QColor(colour)
        self._paint_gradient_swatch()
        if self._gradient_to.currentIndex() == 1:
            self._emit_gradient_to()

    def set_gradient_colour(self, colour):
        """The second colour picked (live, as the picker moves): the swatch,
        and the gradient goes to it."""
        if not colour.isValid():
            return
        self._gradient_colour = QColor(colour)
        self._paint_gradient_swatch()
        if self._gradient_to.currentIndex() != 1:
            self._gradient_to.setCurrentIndex(1)     # (emits)
        else:
            self._emit_gradient_to()

    def showEvent(self, event):
        self._no_key_toggles()
        super().showEvent(event)

    # ── drag by the header ────────────────────────────────────────

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            # by the title row alone: a slider just missed moved the whole panel
            self._drag_offset = (event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                                 if on_title_row(self, self._title_label, event) else None)
            self._dragged = False
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            self._dragged = True
            event.accept()

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        if getattr(self, '_dragged', False):
            self._dragged = False
            self.drag_finished.emit()
