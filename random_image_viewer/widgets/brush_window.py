"""Floating Brush panel.

The brush tips (Round, then the imported PNG textures) as a grid of swatches,
with how the textured tip is laid down below: spacing, rotation, pressure and
colour jitter. Same frameless, draggable palette as the Layers panel.

A pure view: the settings live in the main window, which fills this widget
through ``set_textures`` / ``set_settings`` and listens to its signals.
"""

from PySide6.QtWidgets import (QWidget, QHBoxLayout, QVBoxLayout, QLabel, QToolButton,
                               QListWidget, QListWidgetItem, QComboBox, QCheckBox,
                               QAbstractItemView, QListView, QScrollArea, QFrame, QSizePolicy,
                               QApplication, QSlider, QPushButton)
from PySide6.QtCore import Qt, Signal, QSize, QEvent, QTimer, QSettings
from PySide6.QtGui import QIcon, QPixmap, QPainter, QColor

from random_image_viewer.widgets.clickable_slider import ClickableSlider
from random_image_viewer.widgets.title_drag import on_title_row
from random_image_viewer.widgets.fold_section import Section

SWATCH = 40
SHAPE_SWATCH = 58       # a brush's shape (the tip it is shaped by): big enough to read,
                        # and three of them across the panel (at 64 only two fitted)

# The panel's folding sections: key, title, open at first. What is used all
# the time (mode, size, opacity, the mode's own sliders) stays above them.
SECTIONS = (('presets', "Presets", True), ('tip', "Tip", True), ('thick', "Thick paint (impasto)", False),
            ('stamps', "Stamps", False), ('stroke', "Stroke", True),
            ('multi', "Colours on the brush", False), ('jitter', "Colour jitter", False), ('dirty', "Dirty brush", False), ('marks', "Lines && shapes", False))
# ... and where each slider row goes (the mode's own: above them, None)
_SLIDER_SECTION = {'smoothing': 'stroke', 'pressure_curve': 'stroke',
                   'spacing': 'stamps', 'angle': 'stamps', 'angle_jitter': 'stamps',
                   'scatter': 'stamps', 'size_jitter': 'stamps',
                   'body': 'thick', 'move': 'thick', 'heap': 'thick', 'comb': 'thick',
                   'hue_jitter': 'jitter', 'sat_jitter': 'jitter', 'val_jitter': 'jitter',
                   'jitter_settle': 'jitter', 'dirty': 'dirty', 'dirty_length': 'dirty',
                   'multi_share': 'multi', 'multi_soft': 'multi', 'multi_vary': 'multi'}
_TIP_PREFIXES = ('water_', 'soft_', 'spray_', 'hair_', 'rake_', 'charcoal_', 'oil_', 'pencil_', 'ink_', 'flat_')
_MODE_PREFIXES = ('smear_', 'push_', 'noise_', 'distort_', 'fan_', 'sharpen_')


_Section = Section      # (the folding part: shared with 📚 Layers)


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
    preset_chosen = Signal(object)          # a preset (drawing/brush_presets) clicked: that brush in hand
    preset_save_requested = Signal()        # the brush in hand kept as a preset
    preset_import_requested = Signal()      # .ovabrush files brought in
    preset_export_requested = Signal(object)    # the chosen preset written out as a file to pass on
    preset_delete_requested = Signal(object)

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
        ('noise_size', 'Grain', (1, 40), 'px',
         "Noise: the grain's size, in screen pixels as drawn - 1 a fine film grain, "
         "bigger a coarse, blotchy one (with Clouds: how big its smallest mottles are)"),
        ('noise_color', 'Colour', (0, 100), '%',
         "Noise: 0 % grey grain (only lighter and darker), 100 % every colour channel its "
         "own (coloured grain, as a digital camera's in the dark)"),
        ('distort_size', 'Bands', (1, 200), 'px',
         "Distort: how big the bands and blocks are, in screen pixels as drawn - small "
         "for a fine, jittery glitch, big for chunky slabs. Particles: specks a seventh "
         "of this (1 px up to 7)"),
        ('distort_shift', 'Shift', (0, 400), 'px',
         "Distort: how far at most a band or block is moved (screen px). 0: nothing moves "
         "(only Split, if any)"),
        ('distort_split', 'Split', (0, 40), 'px',
         "Distort: red and blue pulled apart sideways - the colour fringes of a broken "
         "signal. 0: none"),
        ('sharpen_radius', 'Radius', (1, 100), 'px',
         "Sharpen: how wide an edge it works on, in screen pixels as drawn - 1-3 for "
         "fine detail, more for broad soft edges. Crisp edges: how far it reaches for the "
         "darkest and lightest colour. Clarity works over six times this"),
        ('sharpen_threshold', 'Threshold', (0, 50), '',
         "Sharpen: differences in lightness smaller than this (of 255) are left alone - "
         "raise it so canvas grain and noise are not sharpened too, only real edges"),
        ('fan_hairs', 'Hairs', (2, 200), '',
         "Fan: Arcs - how many hairs, each drawing its own arc; Specks - how many specks "
         "each step scatters (more the farther the pen is from the pivot)"),
        ('fan_width', 'Hair width', (1, 100), '%',
         "Fan: a hair's (or speck's) thickness, % of the brush size - pen pressure "
         "thins it too, as the size"),
        ('fan_inner', 'Hole', (0, 95), '%',
         "Fan: how far out from the pivot the hairs start - 0 % they meet in a point, "
         "higher leaves the middle empty: a ring, a rainbow"),
        ('fan_vary', 'Colour vary', (0, 100), '%',
         "Fan: how far each hair's colour strays from the brush colour - 0 % all one "
         "colour, higher a fan of near colours, 100 % a rainbow"),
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
        ('water_dry', 'Dry', (0, 100), '%',
         "Watercolor: dry brush - little paint on the brush, so it skips the paper's "
         "ridges and leaves white specks all through the mark, more where you press "
         "lightly. Best on coarse Paper with Wet low. 0 %: a whole wash"),
        ('water_body', 'Body', (0, 100), '%',
         "Watercolor: how much the pigment covers as well as glazes - 0 % a pure "
         "transparent glaze (white and pale colours lay almost nothing, as in real "
         "watercolour), higher the paint has body like gouache and white covers"),
        ('charcoal_grain', 'Grain', (0, 100), '%',
         "Charcoal: how much of the paper shows through - high, it catches only on the "
         "paper's peaks (press harder to fill the valleys); low, a solid, smoother black"),
        ('charcoal_stick', 'Stick', (0, 100), '%',
         "Charcoal: 0 the point of the stick (a line), 100 its side dragged flat - a wide, "
         "thin bar turned by the Angle (follow the stroke: across it)"),
        ('charcoal_dust', 'Dust', (0, 100), '%',
         "Charcoal: how far the stick crumbles to powder - high, fine specks the size of a "
         "pixel and a soft haze of dust left in the paper's valleys; 0, only the paper's own grain"),
        ('charcoal_paper', 'Paper', (0, 100), '%',
         "Charcoal: the paper's tooth, fine to coarse. The paper is fixed to the picture, the "
         "same sheet as Watercolor's - every stroke catches on the same peaks"),
        ('pencil_hard', 'Hard', (0, 100), '%',
         "Pencil: the lead - 0 a soft, dark one (8B) that fills the paper when pressed, "
         "100 a hard, pale one (4H) that stays grey and grainy"),
        ('pencil_grain', 'Grain', (0, 100), '%',
         "Pencil: how much of the paper's grain shows through the graphite"),
        ('pencil_tilt', 'Tilt', (0, 100), '%',
         "Pencil: 0 the point (a line), 100 the lead's side laid flat - a broad band "
         "for shading, turned by the Angle"),
        ('ink_bleed', 'Bleed', (0, 100), '%',
         "Ink: how far the edge creeps into the paper's fibres - 0 a clean, crisp edge"),
        ('ink_rim', 'Rim', (0, 100), '%',
         "Ink: ink pooled at the edge where it dried, the middle a little paler"),
        ('ink_dry', 'Dry', (0, 100), '%',
         "Ink: a light touch skips the paper's valleys - a dry pen or brush. "
         "Press harder for a solid line"),
        ('body', 'Body', (0, 300), '%',
         "\u26F0 Impasto: how thick this brush lays its paint on a layer with Impasto on - "
         "100 % as before, higher a heavy load that stands up, covers the canvas and casts "
         "a shadow (the layer's Depth and Shadow light it), low a thin coat lying in the weave"),
        ('move', 'Move', (0, 100), '%',
         "\u26F0 Impasto: how much of the paint it goes through the brush pushes along - "
         "what stands above the level it rides at is scraped up and carried in front of it, "
         "left as ridges at its sides and a heap where it lifts. 0 %: it only lays its own paint "
         "(a palette knife pushes at least 90 %)"),
        ('heap', 'Heap', (0, 300), '%',
         "\u26F0 Impasto: the paint heaped where the brush lifts off - what it still carried, "
         "left there (a palette knife: its lips where it set down and lifted). 0 %: none. "
         "Going back over a place without lifting builds the paint up as well"),
        ('comb', 'Furrows', (0, 100), '%',
         "\u26F0 Impasto: the grooves the hairs comb along the stroke into its paint - what makes "
         "thick paint read as thick (more with Body up; the layer's Depth and Gloss light them). "
         "0 %: a smooth coat. A palette knife leaves none"),
        ('oil_wet', 'Wet', (0, 100), '%',
         "Oil: how much the brush picks up the wet paint it crosses and carries it on - "
         "wet into wet, colours mixing on the canvas. 0: clean paint each stroke"),
        ('oil_streaks', 'Streaks', (0, 100), '%',
         "Oil: how uneven the hairs are - bristle streaks combed into the paint"),
        ('oil_dry', 'Dry', (0, 100), '%',
         "Oil: a dry brush - the paint catches on the canvas's peaks and skips its valleys, "
         "pigment missing in patches (dry oil, dry acrylic, scumbling). More where the brush "
         "has less paint: a light touch, the stroke's edge, a brush run out (Load). 0: off"),
        ('oil_load', 'Load', (0, 100), '%',
         "Oil: how much paint is on the brush - under 100 % the hairs run out along the "
         "stroke, each at its own length (streaks thinning to nothing); lift the pen to "
         "load it again. 100 %: it never runs out"),
        ('oil_flat', 'Flat', (0, 100), '%',
         "Oil: 0 a round brush, 100 a flat one - a broad stroke, a thin line when dragged "
         "edgeways"),
        ('flat_width', 'Thickness', (5, 100), '%',
         "Flat brush: how thick the bundle of hairs is, % of its width - low a thin, "
         "sharp-edged flat (a broad band, a thin line edgeways), high nearly square"),
        ('flat_streaks', 'Streaks', (0, 100), '%',
         "Flat brush: how uneven the hairs are - 0 an even, solid band of colour, higher "
         "streaks combed into it along the stroke"),
        ('flat_dry', 'Dry', (0, 100), '%',
         "Flat brush: a dry brush - the paint breaks on the canvas's tooth, more at a light "
         "touch and the stroke's edges (scumbled, as the Fauves dragged colour). 0: solid"),
        ('flat_wet', 'Wet', (0, 100), '%',
         "Flat brush: how much it picks up the wet paint it crosses and carries it on. "
         "Low keeps colours clean and separate (flat planes side by side)"),
        ('soft_softness', 'Softness', (0, 100), '%',
         "Soft tip: how far it fades - 0 % a hard disc, 65 % the whole radius fading, "
         "100 % a small core with a long faint skirt (an airbrush)"),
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
        ('jitter_settle', 'Settle', (0, 100), '%',
         "Colour jitter fades as you paint, like colours mixing on the brush: strong in the "
         "first strokes of a colour, then less - down to about a third of it, never to none. "
         "A new colour or brush brings it back. Higher: it fades sooner. 0 % (as it comes): "
         "it never fades"),
        ('multi_share', 'Share', (5, 95), '%',
         "Colours on the brush: how much of the brush's width is your own colour - the others "
         "share the rest"),
        ('multi_soft', 'Soften', (0, 100), '%',
         "Colours on the brush: how far the colours have run into each other where they meet "
         "on the hairs (mixed like paint). 0 %: side by side with a hard border"),
        ('multi_vary', 'Vary', (0, 100), '%',
         "Colours on the brush: every stroke is dipped a little differently - the colours' "
         "shares shift, and (side by side) the brush is sometimes turned over. 0 %: every "
         "stroke loaded the same"),
        ('dirty', 'Dirty', (0, 100), '%',
         "Dirty brush: the brush is not washed between colours. A stroke starts with this much "
         "of what was on the brush before mixed into your colour, and comes clean as it paints. "
         "Not random like the jitter: the same colours give the same stroke. 0 %: a clean brush"),
        ('dirty_length', 'Lasts', (1, 100), 'x',
         "Dirty brush: how long the old paint lasts, in brush widths of painting - after this "
         "many, about a third of it is left. What one stroke leaves, the next starts with"),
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
        frame = QVBoxLayout(bg)
        frame.setContentsMargins(10, 6, 10, 10)
        frame.setSpacing(5)
        inner = frame

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        title = self._title_label = QLabel("\U0001F58C Brush")
        title.setCursor(Qt.SizeAllCursor)
        title.setToolTip("Click to fold the panel to this row / open it again · drag to move it")
        header.addWidget(title, 1)
        reset_btn = QToolButton()
        reset_btn.setText("↺")
        reset_btn.setFixedSize(20, 20)
        reset_btn.setToolTip("Reset the brush settings to the defaults "
                             "(keeps the tip, mode, size and colour)")
        reset_btn.clicked.connect(self.reset_requested)
        pin_btn = QToolButton()
        pin_btn.setText("\U0001F4CC")
        pin_btn.setFixedSize(20, 20)
        pin_btn.setToolTip("Keep sliders at the top: the few you use stay in sight while their parts "
                           "stay folded (also: right-click a slider's name)")
        pin_btn.clicked.connect(lambda: self._pin_menu(pin_btn.mapToGlobal(pin_btn.rect().bottomLeft())))
        header.addWidget(pin_btn)
        header.addWidget(reset_btn)
        close_btn = QToolButton()
        close_btn.setText("✕")
        close_btn.setFixedSize(20, 20)
        close_btn.setToolTip("Close")
        close_btn.clicked.connect(self.closed)
        header.addWidget(close_btn)
        inner.addLayout(header)

        # Below the header the rest scrolls - only when the screen is too
        # short for it (see _fit); the sections fold away what is not in use.
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet("QScrollArea, #brushBody { background: transparent; }")
        body = QWidget()
        body.setObjectName("brushBody")
        self._body = body
        inner = QVBoxLayout(body)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(5)
        self._scroll.setWidget(body)
        frame.addWidget(self._scroll)
        top = inner
        self._sections = {}
        for key, title, open_ in SECTIONS:
            section = _Section(key, title)
            section.set_open(open_)
            section.toggled.connect(self._on_section)
            self._sections[key] = section
        self._row_shown = {}

        # 📌 the sliders kept at the top (see _pin): a copy of each, moving its own in its part
        self._pin_box = QWidget()
        self._pin_rows = QVBoxLayout(self._pin_box)
        self._pin_rows.setContentsMargins(0, 0, 0, 2)
        self._pin_rows.setSpacing(5)
        self._pin_box.hide()
        self._pins = {}             # key -> (row widget, slider, value label)
        top.addWidget(self._pin_box)
        # 🖌 Presets: a brush by its name. (2027-01-02, the user: under the mode, size, opacity
        # and blend rows, before Tip - those four are the ones in hand all the time. It is
        # added with the other parts below, first of them.)
        rows = self._sections['presets'].rows
        self._presets = QListWidget()
        self._presets.setViewMode(QListView.ListMode)
        self._presets.setMovement(QListView.Static)
        self._presets.setIconSize(QSize(20, 20))
        self._presets.setUniformItemSizes(True)     # (one below the other: the names in full)
        self._presets.setTextElideMode(Qt.ElideRight)
        self._presets.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._presets.setSelectionMode(QAbstractItemView.SingleSelection)
        self._presets.setStyleSheet("QListWidget { background: #1f2123; border: 1px solid #3a3d40; }")
        self._presets.setFixedHeight(26 * 6 + 6)
        self._presets.setToolTip("A brush with everything set: click one to paint with it")
        self._presets.itemClicked.connect(self._on_preset)
        rows.addWidget(self._presets)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self._tool_button("＋", "Keep the brush in hand - tip, mode, size, opacity and every "
                                             "setting - as a preset of your own", self.preset_save_requested.emit))
        row.addWidget(self._tool_button("⤓", "Bring in presets: .ovabrush files (someone else's, or your own "
                                             "from another computer)", self.preset_import_requested.emit))
        self._preset_export = self._tool_button(
            "⤒", "Write the chosen preset out as a .ovabrush file to pass on - a picture tip goes inside it",
            lambda: self._preset_do(self.preset_export_requested))
        row.addWidget(self._preset_export)
        self._preset_delete = self._tool_button("✕", "Remove the chosen preset (your own ones; the app's stay)",
                                                lambda: self._preset_do(self.preset_delete_requested))
        row.addWidget(self._preset_delete)
        row.addStretch(1)
        rows.addLayout(row)

        # ⛰ Thick paint: what its four sliders are, in sight
        # (2027-01-02: under the pointer, on the part's header - as lines of text it took room)
        self._sections['thick'].set_help("On a layer with Impasto on (Layers: Thick oil).\n"
                                         "Body: how thick the paint is laid.\n"
                                         "Move: how much paint the brush pushes along.\n"
                                         "Heap: the blob left where it lifts.\n"
                                         "Furrows: the grooves its hairs comb.")

        mode_row = QHBoxLayout()
        mode_row.setContentsMargins(0, 0, 0, 0)
        self._mode = QComboBox()
        self._mode.addItem("🖍 Paint", 'paint')
        self._mode.addItem("🔪 Palette knife", 'knife')
        self._mode.addItem("💧 Blend", 'blend')
        self._mode.addItem("👆 Smudge", 'smudge')
        self._mode.addItem("🕘 History", 'history')
        self._mode.addItem("🎯 Pick blend", 'pick')
        self._mode.addItem("🧽 Erase", 'erase')
        self._mode.addItem("🌊 Smear", 'smear')
        self._mode.addItem("🧊 Push (liquify)", 'push')
        self._mode.addItem("🌫 Noise", 'noise')
        self._mode.addItem("⚡ Distort (glitch)", 'distort')
        self._mode.addItem("🔍 Sharpen", 'sharpen')
        self._mode.addItem("🪭 Fan", 'fan')
        self._mode.addItem("💦 Water (re-wet)", 'water')
        self._mode.setToolTip("Paint: the brush colour. Blend: mixed with what is under it. "
                              "Smudge: drags the colours under the pen along. Pick blend: Blend "
                              "with the colour under the pen where the stroke starts. Erase: the "
                              "brush rubs out what is drawn on this layer. Smear: drags the paint "
                              "under it into sharp streaks. Push: liquify - moves the paint "
                              "under it along as a mass, Ice cracks it. Noise: grain over the paint "
                              "under it. Distort: the pixels under it displaced in hard steps, a glitch "
                              "(keys 1-9, 0). Fan: the stroke pivots on where it started - rays, "
                              "specks, arcs or a sweep in the brush colour.\n"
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
        self._mix_row = (self._mix_name, self._mix, self._mix_value)
        inner.addLayout(mix_row)
        self._mode_value = 'paint'

        # 🌫 Noise: which noise (its Grain and Colour sliders come below)
        self._noise_kind = QComboBox()
        self._noise_kind.addItem("Noise: film grain", 'film')
        self._noise_kind.addItem("Noise: even (Gaussian)", 'even')
        self._noise_kind.addItem("Noise: specks (salt & pepper)", 'specks')
        self._noise_kind.addItem("Noise: clouds (soft mottling)", 'clouds')
        self._noise_kind.setToolTip(
            "Film grain: strongest in the midtones, fading in deep shadows and highlights, "
            "like a photograph's. Even: the same everywhere. Specks: scattered light and dark "
            "specks - Amount is how many. Clouds: soft mottling from big to small, an uneven, "
            "painterly surface.\nA line runs the noise along it; a shape gets it evenly all over "
            "its inside. Each stroke its own grain; going over a place again does not pile it up")
        self._noise_kind.currentIndexChanged.connect(
            lambda i: self._emit('noise_kind', self._noise_kind.itemData(i)))
        inner.addWidget(self._noise_kind)
        self._distort_kind = QComboBox()
        self._distort_kind.addItem("Distort: slices", 'slices')
        self._distort_kind.addItem("Distort: blocks", 'blocks')
        self._distort_kind.addItem("Distort: stretch", 'stretch')
        self._distort_kind.addItem("Distort: mixed", 'mixed')
        self._distort_kind.addItem("Distort: particles", 'particles')
        self._distort_kind.setToolTip(
            "Distort: how the pixels are displaced - Slices: whole bands slid sideways. "
            "Blocks: a grid of blocks knocked aside. Stretch: rows smeared from a point on "
            "into streaks. Mixed: all of them. Particles: small specks (Bands / 7 px) "
            "each jumped a short way, a fine pixel disturbance. Every move is whole pixels with a hard edge: "
            "a glitch, not a smooth warp")
        self._distort_kind.currentIndexChanged.connect(
            lambda i: self._emit('distort_kind', self._distort_kind.itemData(i)))
        inner.addWidget(self._distort_kind)
        # 🔍 Sharpen: which sharpening (its Radius and Threshold sliders come below)
        self._sharpen_kind = QComboBox()
        self._sharpen_kind.addItem("Sharpen: unsharp mask", 'sharpen')
        self._sharpen_kind.addItem("Sharpen: crisp edges", 'crisp')
        self._sharpen_kind.addItem("Sharpen: clarity (local contrast)", 'clarity')
        self._sharpen_kind.setToolTip(
            "Unsharp mask: the classic sharpening - each edge's light side made lighter and "
            "its dark side darker, Radius px wide. Crisp edges: a soft, blurred edge snapped "
            "into a hard one - each pixel on the ramp takes the darkest or lightest colour "
            "within Radius, so a smudged contour becomes a clean step (no halo). Clarity: "
            "local contrast over a wide area, colours kept - muddy, flat passages get "
            "form again.\nA line runs it along; a shape sharpens all of its inside. "
            "Going over a place again sharpens it more")
        self._sharpen_kind.currentIndexChanged.connect(
            lambda i: self._emit('sharpen_kind', self._sharpen_kind.itemData(i)))
        inner.addWidget(self._sharpen_kind)
        # 🪭 Fan: which fan (its Hairs, Hair width, Hole, Colour vary sliders come below)
        self._fan_kind = QComboBox()
        self._fan_kind.addItem("Fan: rays", 'rays')
        self._fan_kind.addItem("Fan: specks (fading)", 'specks')
        self._fan_kind.addItem("Fan: arcs", 'arcs')
        self._fan_kind.addItem("Fan: sweep (solid)", 'sweep')
        self._fan_kind.setToolTip(
            "Fan: the stroke pivots on where it started - press, then sweep the pen round.\n"
            "Rays: a hair from the pivot to the pen at each step, a ribbed fan (Spacing sets "
            "how close). Specks: specks scattered along them, many near the pivot, thinning "
            "out to the pen. Arcs: Hairs hairs at their own distances, each tracing the pen's "
            "way scaled down - rings of parallel arcs. Sweep: the whole area swept, solid, "
            "fading in from the pivot.\nHole leaves the middle empty; Colour vary gives each "
            "hair its own colour")
        self._fan_kind.currentIndexChanged.connect(
            lambda i: self._emit('fan_kind', self._fan_kind.itemData(i)))
        inner.addWidget(self._fan_kind)
        # (the mixing choices: shown only in the modes they serve - see _show_mix)
        self._mixing_at = inner.count()
        self._mode_slider_at = self._mixing_at

        inner = self._sections['tip'].rows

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
        tip_section = inner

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
        top.insertWidget(self._mixing_at, self._brush_blend)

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
        top.insertWidget(self._mixing_at + 1, self._sample)

        self._pigment = QComboBox()
        self._pigment.addItem("Mix: like paint (pigment)", True)
        self._pigment.addItem("Mix: like light", False)
        self._pigment.setToolTip(
            "How Blend and Smudge mix colours. Like paint: blue and yellow make green, "
            "red and blue a purple, white lightens without washing out. Like light: "
            "a plain average - blue and yellow make grey")
        self._pigment.currentIndexChanged.connect(
            lambda i: self._emit('pigment', self._pigment.itemData(i)))
        top.insertWidget(self._mixing_at + 2, self._pigment)
        inner = self._sections['stamps'].rows

        self._paint_mode = QComboBox()
        self._paint_mode.addItem("Paint: flat strokes (no build-up)", True)
        self._paint_mode.addItem("Paint: stamps build up", False)
        self._paint_mode.setToolTip(
            "Flat: a stroke is as strong as its strongest stamp, so the tip's gaps run "
            "along it as streaks (HeavyPaint). Build up: every stamp adds ink")
        self._paint_mode.currentIndexChanged.connect(
            lambda i: self._emit('flat', self._paint_mode.itemData(i)))
        inner.addWidget(self._paint_mode)       # (Stamps)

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
            if key.startswith(_MODE_PREFIXES):
                # the mode's own: always in sight, under its Mix (over the mixing choices)
                top.insertLayout(self._mode_slider_at, row)
                self._mode_slider_at += 1
            elif key.startswith(_TIP_PREFIXES):
                tip_section.addLayout(row)
            else:
                self._sections[_SLIDER_SECTION.get(key, 'stamps')].rows.addLayout(row)
            self._sliders[key] = (slider, value, unit)
            self._slider_rows[key] = (name, slider, value)
            name.setContextMenuPolicy(Qt.CustomContextMenu)
            name.customContextMenuRequested.connect(
                lambda at, k=key, lab=name: self._pin_one_menu(k, lab.mapToGlobal(at)))
        self._slider_names = {key: label for key, label, _r, _u, _t in self._SLIDERS}
        # a shut part is still set: a drag sideways along its header moves its main slider
        for part, key, what in (('stamps', 'spacing', "the spacing"), ('stroke', 'smoothing', "the smoothing"),
                                ('thick', 'body', "the paint's body")):
            if key in self._sliders:
                self._sections[part].set_scrub(self._sliders[key][0], what)
        for key in self._pinned_keys():
            self._pin(key, True, keep=False)

        # 💧 the wash's shape: round, or one of the tips
        self._water_shape = QComboBox()
        self._water_shape.setIconSize(QSize(18, 18))
        self._water_shape.setToolTip(
            "The tip this brush takes its shape from - its own, or any tip in the list (a PNG, "
            "Bristles, Dust...).\n"
            "Watercolor: the wash's shape - wet edges, granulation, bleed and the glaze follow it: "
            "a bristle tip leaves a streaky wash, a chalk one a broken, dry one.\n"
            "Oil, Hair brush: where the hairs stand - a fan, a filbert, a worn or split brush, "
            "each with its own feel (Flat / Flatness then has no say).\n"
            "Charcoal, Pencil, Ink: the shape of the stick, the lead, the nib")
        self._shape_key = 'water_tip'
        self._water_shape.currentIndexChanged.connect(self._on_shape)
        # Shown as a grid of big swatches, like the tips above - not as the drop-down
        # it was (an 18 px icon beside a name: too small to tell a fan from a filbert,
        # and the shape is most of how an oil or watercolour brush feels). The
        # drop-down stays, unseen, as what holds the shapes and the one chosen: the
        # grid follows it and sets it (_shape_rebuild, _shape_select, _on_shape_row).
        self._water_shape.setParent(self)
        self._water_shape.hide()
        self._shape_name = QLabel("Shape: its own")
        self._shape_name.setToolTip(self._water_shape.toolTip())
        self._shape_list = QListWidget()
        self._shape_list.setViewMode(QListView.IconMode)
        self._shape_list.setIconSize(QSize(SHAPE_SWATCH, SHAPE_SWATCH))
        self._shape_list.setGridSize(QSize(SHAPE_SWATCH + 6, SHAPE_SWATCH + 6))
        self._shape_list.setResizeMode(QListView.Adjust)
        self._shape_list.setMovement(QListView.Static)
        self._shape_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self._shape_list.setStyleSheet("QListWidget { background: #1f2123; border: 1px solid #3a3d40; }")
        self._shape_list.setFixedHeight((SHAPE_SWATCH + 6) * 2 + 6)
        self._shape_list.setToolTip(self._water_shape.toolTip())
        self._shape_list.currentRowChanged.connect(self._on_shape_row)
        self._water_shape.currentIndexChanged.connect(self._shape_select)
        tip_section.addWidget(self._shape_name)
        tip_section.addWidget(self._shape_list)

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
        inner = self._sections['jitter'].rows
        self._jitter_on = QCheckBox("Colour jitter on")
        self._jitter_on.setToolTip(
            "Switches the colour jitter off and on again without touching its sliders: Hue / Sat "
            "/ Value ± are kept as set. The same as a click on the 🎲 knob")
        self._jitter_on.toggled.connect(lambda on: self._emit('jitter_on', on))
        inner.addWidget(self._jitter_on)
        inner.addWidget(self._jitter_mode)

        # 🎨 colours on the brush: on / off, the colours as chips, how they lie
        multi = self._sections['multi'].rows
        self._multi_on = QCheckBox("Several colours on the brush")
        self._multi_on.setToolTip(
            "The brush carries more than one colour, side by side across its hairs, and lays "
            "them as streaks along the stroke - a yellow stroke with green edges, in one go. "
            "Your colour and the ones added below; none added: a deeper and a lighter "
            "neighbour of your colour. Painting brushes with hairs or a tip (not the plain pen). "
            "With Wet hairs the colours also take up the paint they cross")
        self._multi_on.toggled.connect(lambda on: self._emit('multi_on', on))
        multi.insertWidget(0, self._multi_on)
        chips = QHBoxLayout()
        chips.setContentsMargins(0, 0, 0, 0)
        chips.setSpacing(4)
        self._multi_chips = []
        for i in range(4):
            chip = QToolButton()
            chip.setFixedSize(26, 22)
            chip.setCursor(Qt.PointingHandCursor)
            chip.clicked.connect(lambda _=False, n=i: self._multi_remove(n))
            chips.addWidget(chip)
            self._multi_chips.append(chip)
        self._multi_add = QPushButton("+ Add")
        self._multi_add.setToolTip(
            "Puts the colour you paint with now onto the brush, to stay there. Then pick another "
            "colour to paint with: the stroke carries both (up to four beside your own)")
        self._multi_add.clicked.connect(lambda: self._emit('multi_add', True))
        chips.addWidget(self._multi_add, 1)
        multi.insertLayout(1, chips)
        self._multi_colors = []
        self._multi_layout = QComboBox()
        self._multi_layout.addItem("Yours in the middle", 'core')
        self._multi_layout.addItem("Side by side", 'side')
        self._multi_layout.addItem("Mixed among the hairs", 'mixed')
        self._multi_layout.setToolTip(
            "How the colours lie across the brush. In the middle: a core of your colour, edged "
            "by the others. Side by side: one half one colour, the next the other, in the order "
            "added. Mixed: dealt among the hairs in small runs - fine streaks of all of them")
        self._multi_layout.currentIndexChanged.connect(
            lambda i: self._emit('multi_layout', self._multi_layout.itemData(i)))
        multi.insertWidget(2, self._multi_layout)

        self._dirty_from = QComboBox()
        self._dirty_from.addItem("Dirty with: the colour before", 'colour')
        self._dirty_from.addItem("Dirty with: the paint it touches", 'canvas')
        self._dirty_from.setToolTip(
            "Where the dirt comes from. The colour before: pick a new colour and the one you "
            "painted with stays on the brush - blue after yellow starts green. The paint it "
            "touches: every stroke starts with the colour that is on the canvas where the "
            "brush comes down")
        self._dirty_from.currentIndexChanged.connect(
            lambda i: self._emit('dirty_from', self._dirty_from.itemData(i)))
        self._dirty_wash = QPushButton("Wash the brush")
        self._dirty_wash.setToolTip("Cleans the brush now: the next stroke is your colour alone")
        self._dirty_wash.clicked.connect(lambda: self._emit('dirty_wash', True))
        self._sections['dirty'].rows.addWidget(self._dirty_from)
        self._sections['dirty'].rows.addWidget(self._dirty_wash)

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
        inner = self._sections['marks'].rows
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
        inner = self._sections['stroke'].rows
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

        for key, _title, _open in SECTIONS:
            top.addWidget(self._sections[key])
        top.addStretch(1)
        for slider in body.findChildren(QSlider):
            slider.installEventFilter(self)     # (the wheel scrolls the panel when it scrolls)
        for combo in body.findChildren(QComboBox):
            combo.installEventFilter(self)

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
        side = SHAPE_SWATCH
        pix = QPixmap(side, side)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(230, 230, 230))
        p.drawEllipse(side // 5, side // 5, side - 2 * (side // 5), side - 2 * (side // 5))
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
        # 💧 the wash's shapes: the picture tips (not the procedural brushes)
        from random_image_viewer.drawing import brushes
        keep = self._water_shape.currentData() or ''
        self._water_shape.clear()
        self._water_shape.addItem(self._round_icon(), "Shape: its own", '')
        for path, name, thumb in textures:
            if brushes.water_shape_ok(path):
                self._water_shape.addItem(QIcon(QPixmap.fromImage(thumb)), f"Shape: {name}", path)
        self._water_shape.setCurrentIndex(max(0, self._water_shape.findData(keep)))
        self._shape_rebuild()
        self._quiet = False
        self._show_current(chosen)

    def set_presets(self, presets, current=None):
        """*presets*: [(preset dict, QImage of its tip or None)] - the app's first, then the
        user's own; *current*: the name of the one in hand, if it is one."""
        self._presets.clear()
        for preset, thumb in presets:
            icon = QIcon(QPixmap.fromImage(thumb)) if thumb is not None else self._round_icon()
            item = QListWidgetItem(icon, preset['name'])
            item.setData(Qt.UserRole, preset)
            own = "" if preset.get('built_in') else "\n(your own)"
            item.setToolTip(preset['name'] + ("\n" + preset['note'] if preset.get('note') else "") + own)
            self._presets.addItem(item)
            if current is not None and preset['name'] == current:
                self._presets.setCurrentItem(item)

    def _on_preset(self, item):
        if item is not None and not self._quiet:
            # (a moment later: taking it in hand fills this list again, and that
            # must not happen inside the list's own click)
            preset = item.data(Qt.UserRole)
            QTimer.singleShot(0, lambda: self.preset_chosen.emit(preset))

    def _preset_do(self, signal):
        item = self._presets.currentItem()
        if item is not None:
            signal.emit(item.data(Qt.UserRole))

    def _on_mode(self, index):
        self._mode_value = self._mode.itemData(index)
        self._show_mix()
        self._show_current(self._list.currentItem())
        self._emit('mode', self._mode_value)

    def _show_mix(self):
        mode = self._mode_value
        # What a mode does not use is not shown (it was greyed out, a row each)
        self._set_shown('mix', self._mix_row, mode not in ('paint', 'knife', 'erase', 'fan'))
        self._set_shown('noise_kind', (self._noise_kind,), mode == 'noise')
        self._set_shown('distort_kind', (self._distort_kind,), mode == 'distort')
        self._set_shown('sharpen_kind', (self._sharpen_kind,), mode == 'sharpen')
        self._set_shown('fan_kind', (self._fan_kind,), mode == 'fan')
        if hasattr(self, '_sample'):
            self._set_shown('sample', (self._sample,),
                            mode in ('blend', 'smudge', 'pick', 'smear', 'push', 'noise', 'distort',
                                     'sharpen'))
            self._set_shown('pigment', (self._pigment,), mode in ('blend', 'smudge', 'pick'))
            self._set_shown('brush_blend', (self._brush_blend,), mode in ('paint', 'knife', 'history'))
        self._mix_name.setText({'smudge': "Carry", 'history': "Tint", 'smear': "Drag", 'water': "Wetness",
                                'push': "Strength", 'noise': "Amount",
                                'distort': "Amount", 'sharpen': "Amount"}.get(mode, "Mix"))
        self._mix.setToolTip({
            'sharpen': "How strongly it sharpens: a touch at a few %, hard at 100 % "
                       "(Crisp edges: 100 % snaps a soft edge fully into a step)",
            'distort': "How much is displaced: a few bands or blocks here and there at a "
                       "few %, nearly everything under the brush at 100 %",
            'noise': "How strong the noise is: a faint grain at a few %, a heavy, gritty one "
                     "at 100 % (Specks: how many)",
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
        self._dirty_from.setCurrentIndex(max(0, self._dirty_from.findData(settings.get('dirty_from', 'colour'))))
        self._jitter_on.setChecked(bool(settings.get('jitter_on', True)))
        self._multi_on.setChecked(bool(settings.get('multi_on', False)))
        self._multi_layout.setCurrentIndex(max(0, self._multi_layout.findData(settings.get('multi_layout', 'core'))))
        self._show_multi_chips(settings.get('multi_colors') or [])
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
        self._noise_kind.setCurrentIndex(max(0, self._noise_kind.findData(settings.get('noise_kind', 'film'))))
        self._distort_kind.setCurrentIndex(
            max(0, self._distort_kind.findData(settings.get('distort_kind', 'slices'))))
        self._fan_kind.setCurrentIndex(max(0, self._fan_kind.findData(settings.get('fan_kind', 'rays'))))
        self._sharpen_kind.setCurrentIndex(
            max(0, self._sharpen_kind.findData(settings.get('sharpen_kind', 'sharpen'))))
        self._settings_seen = dict(settings)
        self._water_shape.setCurrentIndex(max(0, self._water_shape.findData(settings.get(self._shape_key) or '')))
        opened = settings.get('panel_open')
        if isinstance(opened, str):
            opened = set(filter(None, opened.split(',')))
            if 'v2' not in opened:
                opened.add('presets')       # (kept before there were presets: they start open)
            for key, section in self._sections.items():
                section.set_open(key in opened)
        self._settings = dict(settings)
        self._quiet = False
        self._show_current(self._list.currentItem())
        self._show_notes()

    def _no_key_toggles(self):
        """The tick boxes never take the keys: after a click on one, Space
        flipped it again, unseen."""
        for box in self.findChildren(QCheckBox):
            box.setFocusPolicy(Qt.NoFocus)

    def _show_current(self, item):
        path = item.data(Qt.UserRole) if item is not None else ''
        self._remove_btn.setEnabled(bool(path) and not path.startswith(':'))   # built-ins stay
        self._name.setText(item.toolTip().split('\n')[0] if item is not None else "")
        # ... and large in the panel's title: which brush is in hand, read at a glance
        # (plain text, styled by the label: as rich text the label took the mouse press
        # for itself, and the panel could no longer be dragged by its title)
        name = self._name.text().replace(" (the plain brush)", "") or "Brush"
        self._title_label.setTextFormat(Qt.PlainText)
        self._title_label.setStyleSheet("font-size: 14px; font-weight: 600; color: #e8ebee;")
        self._title_label.setText("\U0001F58C  " + name)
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
        for key, widgets in self._slider_rows.items():
            for prefix, shown in (('spray_', spray), ('rake_', rake),
                                  ('hair_', bool(path) and path.startswith(':hairs')),
                                  ('soft_', bool(path) and path.startswith(':soft')),
                                  ('water_', bool(path) and path.startswith(':water')),
                                  ('charcoal_', bool(path) and path.startswith(':charcoal')),
                                  ('oil_', bool(path) and path.startswith(':oil')),
                                  ('pencil_', bool(path) and path.startswith(':pencil')),
                                  ('ink_', bool(path) and path.startswith(':ink')),
                                  ('flat_', bool(path) and path.startswith(':flat')),
                                  ('smear_', self._mode_value == 'smear'),
                                  ('push_', self._mode_value == 'push'),
                                  ('noise_', self._mode_value == 'noise'),
                                  ('distort_', self._mode_value == 'distort'),
                                  ('fan_', self._mode_value == 'fan'),
                                  ('sharpen_', self._mode_value == 'sharpen')):
                if key.startswith(prefix):
                    self._set_shown(key, widgets, shown)
        # the Shape choice: each procedural brush its own (water_tip, oil_tip ...)
        key = next((k for prefix, k in ((':water', 'water_tip'), (':oil', 'oil_tip'), (':hairs', 'hair_tip'),
                                        (':charcoal', 'charcoal_tip'), (':pencil', 'pencil_tip'),
                                        (':ink', 'ink_tip')) if path and path.startswith(prefix)), None)
        if key is not None and key != self._shape_key:
            self._shape_key = key
            quiet, self._quiet = self._quiet, True
            self._water_shape.setCurrentIndex(max(0, self._water_shape.findData(
                (getattr(self, '_settings_seen', None) or {}).get(key) or '')))
            self._quiet = quiet
        self._set_shown('water_shape', (self._shape_name, self._shape_list), key is not None)
        self._show_notes()
        self._fit_soon()

    def _set_shown(self, key, widgets, shown):
        """Show / hide a row - by our own record of it: asked of the widget,
        a row in a folded section always read as hidden."""
        if self._row_shown.get(key) != shown:
            self._row_shown[key] = shown
            for widget in widgets:
                widget.setVisible(shown)
            self._fit_soon()

    # ── 📌 the few sliders in use, kept at the top ───────────────────
    #
    # A pinned slider is a second one at the top of the panel that moves the real one in
    # its part (and follows it), so the part can stay folded. Which ones: kept in the
    # settings ("brush_pinned"), for every brush alike. One that the brush in hand does
    # not have (a tip's own, another mode's) is not shown until it does.

    @staticmethod
    def _pinned_keys():
        try:
            kept = QSettings("OvaViewer", "RandomImageViewer").value("brush_pinned", "")
        except Exception:
            kept = ""
        return [k for k in str(kept or "").split(',') if k]

    def pinned(self):
        return list(self._pins)

    def _pin(self, key, on, keep=True):
        if key not in self._sliders:
            return
        if on and key not in self._pins:
            real, _value, unit = self._sliders[key]
            row = QWidget()
            lay = QHBoxLayout(row)
            lay.setContentsMargins(0, 0, 0, 0)
            name = QLabel(self._slider_names.get(key, key))
            name.setFixedWidth(52)
            name.setToolTip("Kept at the top. Right-click: take it off")
            name.setContextMenuPolicy(Qt.CustomContextMenu)
            name.customContextMenuRequested.connect(
                lambda at, k=key, lab=name: self._pin_one_menu(k, lab.mapToGlobal(at)))
            lay.addWidget(name)
            slider = ClickableSlider(Qt.Horizontal)
            slider.setRange(real.minimum(), real.maximum())
            slider.setValue(real.value())
            slider.setToolTip(real.toolTip())
            slider.valueChanged.connect(real.setValue)      # -> _on_slider, as its own
            lay.addWidget(slider, 1)
            value = QLabel(f"{real.value()}{unit}")
            value.setFixedWidth(36)
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            lay.addWidget(value)
            self._pin_rows.addWidget(row)
            self._pins[key] = (row, slider, value)
        elif not on and key in self._pins:
            row, _slider, _value = self._pins.pop(key)
            self._pin_rows.removeWidget(row)
            row.deleteLater()
        if keep:
            try:
                QSettings("OvaViewer", "RandomImageViewer").setValue("brush_pinned", ','.join(self._pins))
            except Exception:
                pass
        self._sync_pins()
        self._fit_soon()

    def _sync_pins(self):
        """Each pinned slider as its real one stands: value, whether it can be moved, and
        in sight only while the brush in hand has it."""
        any_shown = False
        for key, (row, slider, value) in getattr(self, '_pins', {}).items():
            real, _label, unit = self._sliders[key]
            if slider.value() != real.value():
                slider.blockSignals(True)
                slider.setValue(real.value())
                slider.blockSignals(False)
            value.setText(f"{real.value()}{unit}")
            slider.setEnabled(real.isEnabled())
            shown = not real.isHidden()
            if row.isHidden() == shown:
                row.setVisible(shown)
                self._fit_soon()
            any_shown = any_shown or shown
        box = getattr(self, '_pin_box', None)
        if box is not None and box.isHidden() == any_shown:
            box.setVisible(any_shown)
            self._fit_soon()

    def _pin_one_menu(self, key, at):
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        on = key in self._pins
        menu.addAction("Take it off the top" if on else "\U0001F4CC Keep at the top of the panel",
                       lambda: self._pin(key, not on))
        menu.exec(at)

    def _pin_menu(self, at):
        """📌 in the title row: every slider the brush in hand has, part by part, to tick."""
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        head = menu.addAction("Keep at the top")
        head.setEnabled(False)
        titles = {k: t.replace('&&', '&') for k, t, _o in SECTIONS}
        last = None
        for key, label, _r, _u, _t in self._SLIDERS:
            real = self._sliders.get(key, (None,))[0]
            if real is None or (real.isHidden() and key not in self._pins):
                continue            # (not this brush's)
            if key.startswith(_MODE_PREFIXES):
                part = "This mode"
            elif key.startswith(_TIP_PREFIXES):
                part = "This tip"
            else:
                part = titles.get(_SLIDER_SECTION.get(key, 'stamps'), "")
            if part != last:
                menu.addSeparator()
                last = part
            act = menu.addAction(f"{label}   ({part})")
            act.setCheckable(True)
            act.setChecked(key in self._pins)
            act.toggled.connect(lambda on, k=key: self._pin(k, on))
        if self._pins:
            menu.addSeparator()
            menu.addAction("Take all off", lambda: [self._pin(k, False) for k in list(self._pins)])
        menu.exec(at)

    # ── folding sections, and the panel's height ─────────────────────

    def _on_section(self, _key, _on):
        self._fit_soon()
        self._emit('panel_open', ','.join(['v2'] + [k for k, sec in self._sections.items() if sec.is_open()]))

    def _show_notes(self):
        """What is set inside each section, on its header while it is folded."""
        s = getattr(self, '_settings', None)
        if not s:
            return
        item = self._list.currentItem()
        self._sections['tip'].set_note(item.toolTip().split('\n')[0] if item is not None else "")
        stamps = [f"spacing {int(s.get('spacing', 20))}%"]
        if int(s.get('scatter', 0)) or int(s.get('size_jitter', 0)) or int(s.get('angle_jitter', 0)):
            stamps.append("jitter")
        self._sections['stamps'].set_note(" · ".join(stamps))
        self._sections['stroke'].set_note(f"smooth {int(s.get('smoothing', 25))}%")
        self._sections['thick'].set_note(f"body {int(s.get('body', 100))}% · furrows {int(s.get('comb', 40))}%")
        hsv = [(n, int(s.get(k, 0))) for n, k in (('H', 'hue_jitter'), ('S', 'sat_jitter'),
                                                  ('V', 'val_jitter'))]
        amounts = " ".join(f"{n}{v}" for n, v in hsv if v)
        if amounts and not s.get('jitter_on', True):
            amounts = f"off ({amounts} kept)"
        self._sections['jitter'].set_note(amounts or "off")
        loaded = len(s.get('multi_colors') or [])
        self._sections['multi'].set_note(
            (f"{loaded + 1} colours" if loaded else "its neighbours") if s.get('multi_on') else "off")
        dirty = int(s.get('dirty', 0) or 0)
        self._sections['dirty'].set_note(
            f"{dirty}% · {'canvas' if s.get('dirty_from') == 'canvas' else 'colour before'}" if dirty else "off")
        marks = [name for name, key in (("gradient", 'shape_gradient'), ("texture", 'shape_texture'),
                                        ("line gradient", 'line_gradient'), ("stars", 'shape_stars'),
                                        ("line stars", 'line_stars')) if s.get(key)]
        if not s.get('lines_paint', True):
            marks.insert(0, "guides")
        self._sections['marks'].set_note(", ".join(marks) or "plain")
        self._sync_pins()

    def _fit_soon(self):
        if not getattr(self, '_fit_pending', False):
            self._fit_pending = True
            QTimer.singleShot(0, self._fit)

    # ── folded to its title row (a click on it, as the tool panels fold) ──

    def folded(self):
        return bool(getattr(self, '_folded', False))

    def set_folded(self, on, keep=True):
        on = bool(on)
        self._folded = on
        self._scroll.setVisible(not on)
        if keep:
            try:
                QSettings("OvaViewer", "RandomImageViewer").setValue("brush_window_folded", on)
            except Exception:
                pass
        # (once the layouts have taken the change in: straight away the window
        # still asked for the height it had)
        QTimer.singleShot(0, self._refold)

    def _refold(self):
        for holder in (self._scroll.parentWidget(), self):
            layout = holder.layout() if holder is not None else None
            if layout is not None:
                layout.invalidate()
                layout.activate()
        if self.folded():
            self.resize(self.width(), self.sizeHint().height())
        else:
            self._fit()

    def _fit(self):
        """As tall as what is in it - but never past the screen: then the
        part under the header scrolls."""
        self._fit_pending = False
        if self.folded():
            return
        self._body.adjustSize()
        want = self._body.sizeHint().height()
        screen = self.screen() or QApplication.primaryScreen()
        room = (screen.availableGeometry().height() - 70) if screen is not None else want
        self._scroll.setFixedHeight(max(120, min(want, room)))
        # The window follows once the layout has taken that in (adjustSize
        # only ever grew it, and straight away the layout still held it at
        # the old height: folded, the spare height stayed round the header)
        self.adjustSize()
        self._body_to_view()
        QTimer.singleShot(0, self._fit_window)

    def _body_to_view(self):
        """The panel's content as wide as the panel shows, no wider. _fit's
        adjustSize() gives the content the width it would like (256 px with
        the long rows of a brush's own settings) in a view 230 wide - and the
        scroll area only sets it right again when its own size changes, which
        here it often does not: the right 26 px stayed cut off, with every
        slider's value and, at 100 %, the Opacity slider's handle (nothing to
        grab until a click on the track moved it into sight)."""
        view = self._scroll.viewport().width()
        if view > 0 and self._body.width() != max(view, self._body.minimumSizeHint().width()):
            self._body.resize(max(view, self._body.minimumSizeHint().width()), self._body.height())

    def _fit_window(self):
        layout = self.layout()
        if layout is not None:
            layout.activate()
        self.resize(self.width(), self.sizeHint().height())
        self._body_to_view()

    def eventFilter(self, watched, event):
        # Over a slider or a list in a panel that scrolls, the wheel scrolls
        # the panel: rolling down it, the slider under the pointer moved.
        if event.type() == QEvent.Wheel:
            bar = self._scroll.verticalScrollBar()
            if bar.isVisible() and not getattr(watched, 'isSliderDown', lambda: False)():
                QApplication.sendEvent(bar, event)
                return True
        return super().eventFilter(watched, event)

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
        if getattr(self, '_settings', None) is not None:
            self._settings[key] = value
            if not self._quiet:
                self._show_notes()      # (its part's header says the value: read while it is scrubbed)
        self._emit(key, value)

    def _shape_rebuild(self):
        """The grid of shapes made again from the (unseen) drop-down's items."""
        grid, combo = self._shape_list, self._water_shape
        grid.blockSignals(True)
        grid.clear()
        for i in range(combo.count()):
            name = combo.itemText(i)
            item = QListWidgetItem(combo.itemIcon(i), "")
            item.setToolTip(name[7:] if name.startswith("Shape: ") else name)
            grid.addItem(item)
        grid.blockSignals(False)
        self._shape_select(combo.currentIndex())

    def _shape_select(self, index):
        """The drop-down's choice shown in the grid, and by name over it."""
        grid = getattr(self, '_shape_list', None)
        if grid is None or index < 0:
            return
        self._shape_name.setText(self._water_shape.itemText(index) or "Shape: its own")
        if index < grid.count() and grid.currentRow() != index:
            grid.blockSignals(True)
            grid.setCurrentRow(index)
            grid.scrollToItem(grid.item(index))
            grid.blockSignals(False)

    def _on_shape_row(self, row):
        if row >= 0 and row < self._water_shape.count() and row != self._water_shape.currentIndex():
            self._water_shape.setCurrentIndex(row)       # (-> _on_shape, as picking it in the drop-down did)

    def _on_shape(self, index):
        value = self._water_shape.itemData(index) or ''
        if not self._quiet:
            seen = self.__dict__.setdefault('_settings_seen', {})
            seen[self._shape_key] = value
        self._emit(self._shape_key, value)

    def _emit(self, key, value):
        if not self._quiet:
            self.setting_changed.emit(key, value)

    # 🎨 colours on the brush: the chips
    def _show_multi_chips(self, colours):
        self._multi_colors = [str(c) for c in colours][:len(self._multi_chips)]
        for i, chip in enumerate(self._multi_chips):
            if i < len(self._multi_colors):
                chip.setStyleSheet(f"QToolButton {{ background: {self._multi_colors[i]}; border: 1px solid #6a6d70;"
                                   " border-radius: 3px; } QToolButton:hover { border: 2px solid #e06060; }")
                chip.setToolTip(f"On the brush: {self._multi_colors[i]}. Click to take it off")
                chip.setEnabled(True)
            else:
                chip.setStyleSheet("QToolButton { background: transparent; border: 1px dashed #55585c;"
                                   " border-radius: 3px; }")
                chip.setToolTip("Empty: + adds the colour in hand")
                chip.setEnabled(False)
        self._multi_add.setEnabled(len(self._multi_colors) < len(self._multi_chips))

    def _multi_remove(self, index):
        if index < len(self._multi_colors):
            left = self._multi_colors[:index] + self._multi_colors[index + 1:]
            self._show_multi_chips(left)
            if getattr(self, '_settings', None) is not None:
                self._settings['multi_colors'] = list(left)
            self._show_notes()
            self._emit('multi_colors', list(left))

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
        if not hasattr(self, '_folded'):
            try:
                was = QSettings("OvaViewer", "RandomImageViewer").value("brush_window_folded", False)
            except Exception:
                was = False
            if str(was).lower() in ('true', '1'):
                self.set_folded(True, keep=False)
        self._fit_soon()

    # ── drag by the header ────────────────────────────────────────

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            # by the title row alone: a slider just missed moved the whole panel
            self._drag_offset = (event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                                 if on_title_row(self, self._title_label, event) else None)
            self._dragged = False
            self._press_at = event.globalPosition().toPoint()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            # (a few px of a shaky click is still a click: it folds the panel)
            if not self._dragged and (event.globalPosition().toPoint() - self._press_at).manhattanLength() < 5:
                return
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            self._dragged = True
            event.accept()

    def mouseReleaseEvent(self, event):
        on_title = self._drag_offset is not None
        self._drag_offset = None
        if getattr(self, '_dragged', False):
            self._dragged = False
            self.drag_finished.emit()
        elif on_title and event.button() == Qt.LeftButton:
            self.set_folded(not self.folded())
