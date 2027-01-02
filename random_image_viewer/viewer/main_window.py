import sys
import os
import json
import math
import random
import time
import subprocess
import gc
import struct
import contextlib

try:
    import ctypes
    import ctypes.wintypes
except ImportError:
    ctypes = None

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QLabel, QFileDialog, QVBoxLayout, QWidget,
    QListWidget, QListWidgetItem, QSplitter, QSpinBox, QCheckBox,
    QStatusBar, QToolBar, QToolButton, QSizePolicy, QSlider, QHBoxLayout,
    QStyle, QStyleOptionSlider, QGridLayout, QMenu, QComboBox,
    QGraphicsOpacityEffect, QFrame, QProgressBar
)
from PySide6.QtGui import (
    QPixmap, QPainter, QColor, QPen, QFont, QIcon, QColorTransform,
    QMouseEvent, QImageReader, QTransform, QAction, QShortcut, QImage, QTabletEvent, QCursor,
    QPolygonF, QFontMetrics, QBrush, QRadialGradient
)
from PySide6.QtCore import Qt, QTimer, QSize, QElapsedTimer, QRect, QRectF, QPointF, QEvent, QPropertyAnimation, QEasingCurve, QThread, QPoint, Signal, QObject
from PySide6.QtWidgets import QLayout, QWidgetAction

from random_image_viewer.constants import (IMAGE_EXTENSIONS, MEDIA_EXTENSIONS, DOCUMENT_EXTENSIONS,
                                           PLAYLIST_EXTENSIONS, JPEG_EXTENSIONS)
from random_image_viewer.version import get_version, get_build_time, short_version
from random_image_viewer.platform_utils import (  # noqa: F401
    process_uptime_seconds,
    is_windows_dark_mode, enable_windows_dark_title_bar, setup_image_allocation_limit,
    pick_folders,
)
from random_image_viewer.styles import get_adaptive_stylesheet
from random_image_viewer.image_utils import (
    get_image_file_size, smart_load_pixmap, safe_load_pixmap, read_image_region, read_qimage,
    natural_sort_key, get_images_in_folder, get_playlist_items_in_folder,
    emoji_icon, is_animated_image, is_video_file, is_audio_file, PlaylistScanner,
    find_subtitle_file, find_dub_audio_file, parse_srt, load_thumbnail_pixmap
)
from random_image_viewer.pdf_utils import is_pdf_file, PdfDocument
from random_image_viewer.epub_utils import is_epub_file, EpubDocument
from random_image_viewer.cbr_utils import is_cbr_file, CbrDocument
from random_image_viewer.widgets.clickable_slider import ClickableSlider
from random_image_viewer.widgets.circular_countdown import CircularCountdown
from random_image_viewer.widgets.fps_spin_box import FpsSpinBox
from random_image_viewer.widgets.layer_window import LayerWindow
from random_image_viewer.drawing.layers import Layer, BLEND_MODES, MARK_FIELDS
from random_image_viewer.drawing import brushes
from random_image_viewer.drawing import transform as mark_transform
from random_image_viewer.viewer.mask_tool import MaskToolMixin
from random_image_viewer.viewer.frame_tool import FrameToolMixin
from random_image_viewer.widgets.brush_window import BrushWindow
from random_image_viewer.services.frame_cache import FrameCache
from random_image_viewer.widgets.image_label import ImageLabel
from random_image_viewer.widgets.enhancement_widget import ResponsiveEnhancementWidget
from random_image_viewer.widgets.color_snap_preview import ColorSnapPreview
from random_image_viewer.widgets.snapped_palette_window import SnappedPaletteWindow
from random_image_viewer.widgets.curves_window import CurvesWindow
from random_image_viewer.widgets.color_picker_popup import ColorPickerPopup
from random_image_viewer.widgets.effect_window import EffectWindow
from random_image_viewer.widgets.type_filter_window import TypeFilterWindow
from random_image_viewer.widgets.floating_panel import FloatingPanel, ModePill
from random_image_viewer import look
from random_image_viewer.widgets.log_window import LogBridge, LogWindow
from random_image_viewer import log_capture
from random_image_viewer.widgets.video_timeline import (SeekSlider, ThumbnailPopup,
                                                        ThumbnailWorker)
from random_image_viewer.processing.gpu_processor import GPULutProcessor
from random_image_viewer.viewer.window_parts import (  # noqa: F401 (also for those who import them from here)
    Stroke, _shift_between, _same_transform, _ResizeHook, _BusyLine, _SlideshowLine, _still_answering, _ProgressCard, _PenProximityWatch, _StrokeEndWatch, RulerLine, PdfHiresWorker, PdfLoadingOverlay, VideoControlsOverlay,
)
from random_image_viewer.viewer.overlays import OverlaysMixin
from random_image_viewer.viewer.marks_paint import MarksPaintMixin
from random_image_viewer.viewer.canvas_raster import CanvasRasterMixin
from random_image_viewer.viewer.impasto_height import ImpastoHeightMixin
from random_image_viewer.viewer.panels import PanelsMixin
from random_image_viewer.viewer.media import MediaMixin
from random_image_viewer.viewer.fx_view import FxViewMixin
from random_image_viewer.viewer.luts import LutMixin
from random_image_viewer.viewer.effects import EffectsMixin
from random_image_viewer.viewer.slideshow import SlideshowMixin
from random_image_viewer.viewer.layers_ui import LayersMixin
from random_image_viewer.viewer.brush_ui import BrushMixin
from random_image_viewer.viewer.wet_paint import WetPaintMixin
from random_image_viewer.viewer.stroke_live import StrokeMixin
from random_image_viewer.viewer.selection_crop import SelectionCropMixin
from random_image_viewer.viewer.fills import FillsMixin
from random_image_viewer.viewer.cursors import CursorsMixin
from random_image_viewer.viewer.colour import ColourMixin
from random_image_viewer.viewer.docking import DockMixin
from random_image_viewer.viewer.undo import UndoMixin
from random_image_viewer.viewer.grids import GridsMixin
from random_image_viewer.viewer.canvas_surface import CanvasSurfaceMixin
from random_image_viewer.viewer.project_io import ProjectMixin
from random_image_viewer.viewer.effects_ui import EffectsUiMixin
from random_image_viewer.viewer.documents import DocumentsMixin
from random_image_viewer.viewer.gpu_display import GpuDisplayMixin
from random_image_viewer.viewer.plough import PloughMixin
from random_image_viewer.viewer.window_state import WindowStateMixin
from random_image_viewer.viewer.playlist import PlaylistMixin
from random_image_viewer.viewer.pen_check import PenCheckMixin
from random_image_viewer.viewer.brush_presets_ui import BrushPresetsMixin
from random_image_viewer.viewer.welcome import WelcomeMixin
from random_image_viewer.viewer.study import StudyMixin
from random_image_viewer.viewer.work_mode import WorkModeMixin
from random_image_viewer.viewer.effect_library import EffectLibraryMixin
from random_image_viewer.viewer.reference import ReferenceMixin
from random_image_viewer import about


class RandomImageViewer(
        OverlaysMixin,
        MarksPaintMixin,
        CanvasRasterMixin,
        ImpastoHeightMixin,
        PanelsMixin,
        MediaMixin,
        FxViewMixin,
        LutMixin,
        EffectsMixin,
        SlideshowMixin,
        LayersMixin,
        BrushMixin,
        WetPaintMixin,
        StrokeMixin,
        SelectionCropMixin,
        FillsMixin,
        CursorsMixin,
        ColourMixin,
        DockMixin,
        UndoMixin,
        GridsMixin,
        CanvasSurfaceMixin,
        ProjectMixin,
        EffectsUiMixin,
        DocumentsMixin,
        GpuDisplayMixin,
        PloughMixin,
        WindowStateMixin,
        PlaylistMixin,
        PenCheckMixin,
        BrushPresetsMixin,
        WelcomeMixin,
        StudyMixin,
        WorkModeMixin,
        EffectLibraryMixin,
        ReferenceMixin,
        MaskToolMixin, FrameToolMixin, QMainWindow):
    # Small toolbar spin boxes: hide the arrow buttons so the number shows.
    _SPIN_NO_ARROWS = "QSpinBox::up-button, QSpinBox::down-button { width: 0px; border: none; }"

    # -- ▦ moving a perspective grid's vanishing points ---------------------
    #
    # While the ▦ grids palette is open, each perspective grid shows its
    # points (vanishing points, the fisheye's centre) as handles to drag -
    # pen or mouse; right-click one: back where it was. A point off the
    # view sits at its edge, a short line pointing to where it really is,
    # and is dragged from there. Closed palette: no handles, nothing in the
    # way of painting. Kept per grid as fractions of the picture (see
    # comp_grids.POINTS), saved with the settings.

    _GRID_HANDLE_R = 7          # px: the handle's radius ...
    _GRID_HANDLE_GRAB = 13      # ... and how near grabs it

    _prelit = None          # cacheKeys of images already lit (moved lit images, see _layer_image)

    _EXPORT_HEIGHT_FULL = 24_000_000    # px: a file's thickness map at its full size up to this, half past it

    _SETTLE_SLICE_S = 0.025     # work per turn of the event loop while settling
    _BUSY_AFTER_S = 0.15        # settling longer than this shows the busy line

    # -- 🖼 each layer as one image at the picture's resolution -------------
    #
    # As in a paint program (HeavyPaint ...): a layer's paint is kept as one
    # image in picture coordinates, a little finer than the picture, and every
    # mark goes into it once, when it is made. A zoom, pan, turn or flip only
    # draws that image differently - instant, whole, nothing to wait for. (Laid
    # again for every view instead, a few hundred strokes took a second or more
    # after each zoom, the edges came in late and painting had to wait.)
    # Guides - ruler lines, free lines, polylines - stay lines on the screen,
    # drawn over it as they always were, so they keep their width at any zoom.

    _CANVAS_MAX_SCALE = 1.25            # layer pixels per picture pixel, at most ...
    _CANVAS_MAX_SIDE = 6144             # ... and its longest side ...
    _CANVAS_MAX_PIXELS = 30_000_000     # ... and its size
    _canvas_k = None                    # laying into a layer image: its pixels per picture pixel
    _canvas_fit = 1.0                   # ... and the fitted view's scale (old pen widths)

    _CANVAS_REACH = 0.25        # a spray cloud grows a layer image this share of the sheet past each edge

    _CANVAS_TOP_SCALE = 4.0     # layer pixels per picture pixel, never more

    # -- 🎮 the card ahead of memory ---------------------------------------------
    #
    # A stroke just drawn is laid into its layer's texture on the graphics card
    # at the pen-up (_card_lay -> GpuView.lay_on_card), its relief into the
    # thickness map's texture: the screen has it at once, and nothing is read
    # back, burnt in, packed or sent up while the pen waits. The layer's image
    # in memory - still what undo, redo, saving, sampling and every other reader
    # work on - catches up a moment later (_card_tick) or the moment anything
    # asks for it: _layer_canvas is where every reader comes through, and only
    # the GPU canvas's own scene asks with ahead_ok. Catching up is the old
    # pen-up, unchanged (the stroke read back, _burn_render, the relief): the
    # card's copy is told it has that paint already (_canvas_note skip).
    # layer.card_ahead: the strokes on the card and not in memory yet, in order.

    _CARD_AHEAD_MAX = 6                 # strokes a layer may be ahead by ...
    _CARD_AHEAD_BYTES = 256 << 20       # ... and what they may hold on the card
    _CARD_CATCH_UP_MS = 300             # memory catches up this long after the last pen-up

    # -- 🔥 a stroke burnt in as drawn ------------------------------------
    #
    # A stroke just drawn is on screen already, every stamp laid. When the
    # pen lifts that picture goes into the layer's image (one drawImage) -
    # laying its stamps again there took seconds after a long scribble
    # (~8000 stamps: 3.4 s), every time. Where the screen was coarser than
    # the layer's image (zoomed out, turned), the stroke is laid again
    # exactly in the background, a few ms at a time while nothing else
    # happens, and put in place of the burnt one - unless something was
    # painted after it meanwhile (then the burnt one stays).

    _REFINE_SLICE_S = 0.008     # background work per turn of the event loop
    _REFINE_CHUNK = 12          # stamps per step

    _PATCHES_KEPT = 80                  # undo patches per layer ...
    _PATCHES_BYTES = 400 << 20          # ... and at most this much memory for all layers

    # -- ↷ redo: the pixels undo took, kept - put back, not laid again --------
    #
    # Undo puts back the patch a mark covered; what it takes away (the mark's
    # own pixels there) is kept beside it, so redo lays them back with one
    # copy. Laid again from its stamps instead, a redo was the whole stroke
    # worked out on the CPU and drawn once more: 55-170 ms, with its relief.

    _REDO_KEPT = 16

    _UNDO_NEAR = 12     # undo: at most this many marks laid again past the nearest piece kept

    # -- ⛰ impasto: the paint's real thickness ----------------------------
    #
    # Beside an impasto layer's colour image, a thickness map of the same
    # size (16-bit, its alpha the thickness), laid from the same marks: a
    # textured stroke again with its own tip, white, each stamp's opacity
    # the paint's thickness there - thick where the stroke starts, thinning
    # as the brush runs dry - so the hairs' gaps are real grooves; other
    # marks (shapes, lines, the round pen, baked strokes) a thin coat of
    # their coverage; erasing takes thickness away. Coats build up (over).
    # Laid on as the colour is (new marks only); anything else - undo, a
    # change of the image - lays it all again. impasto.light_height lights
    # it, only where it changed.

    _HEIGHT_STROKE = 0.62       # a textured stroke's thickness where it starts
    _HEIGHT_DRY = 0.45          # ... this much thinner where it ends (the brush running dry)
    _HEIGHT_COAT = 0.30         # shapes, lines, the round pen: a thin coat
    _HEIGHT_LEVEL = 0.65        # a stroke wipes this much of the relief under it first

    _HEIGHT_PRESS = 0.55        # ⛰ a light touch lays this much thinner than a firm one

    _KNIFE_THICK = 1.6          # 🔪 a knife lays its paint thicker than a brush
    _KNIFE_LIP = 0.55           # 🔪 the paint heaped where the knife lifted: this much higher
    _KNIFE_LIP_SHARE = 0.05     # ... over the last this share of the stroke (its start: half)

    _BUSY_AFTER = 0.25          # s: work longer than this shows its progress
    _BUSY_EVERY = 0.05          # s: the bar drawn at most this often

    _HEIGHT_SCALE = 0.5     # the thickness map at this share of the colour's resolution

    _RASTER_STEPS = 12                  # images kept per layer for undo ...
    _RASTER_STEPS_BYTES = 200 << 20     # ... and at most this much memory for all of them
    _STEPS_NEAR_END = 4                 # a whole-drawing lay keeps the images before its last few marks
    _STEPS_EVERY = 8                    # ... and one every this many marks further back

    _BUSY_SYNC_S = 0.3      # work that keeps the app busy longer than this shows the busy line

    _pen_eraser_end = False     # the pen's eraser end is the one in use
    _pen_mode_back = None       # ... and the mode its tip was in

    _clip_busy = set()          # strokes being painted inside their clip (see _paint_layer_marks)

    _SHAPE_ROWS = 24        # a shape is run in at most this many rows (see _brush_over_shape)
            # DO NOT call display_image here as it can cause infinite loops with rotation + LUT
            # Instead, just skip the line overlay and let the current image display without lines
    # ...existing code...
    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.StrongFocus)
        self.setWindowTitle(about.title())
        self.setGeometry(100, 100, 1200, 760)
        # Accept touch events at the top-level window so Qt does not discard
        # them before they reach the ImageLabel child widget.
        self.setAttribute(Qt.WA_AcceptTouchEvents, True)
        
        # Set window icon
        self.set_window_icon()
        
        # Enable drag and drop for folders
        self.setAcceptDrops(True)
        
        self.folder = None
        self.images = []            # Browsing list AFTER the file-type filter
        self._all_items = []        # Every scanned item, before filtering
        self._hidden_types = set()  # Extensions hidden via the File Types panel
        # Add mode (➕): opening / dropping adds to the list instead of replacing it
        self.add_to_playlist_mode = False
        self._scan_append = False
        self._type_filter_window = None
        self._type_filter_window_pos = None  # session-only memory of last drag pos
        self.history = []
        self.current_image = None
        self.current_index = -1
        self.history_index = -1  # NEW: For navigation

        # PDF on-demand state
        self._pdf_doc = None   # PdfDocument instance when viewing a PDF
        self._pdf_page = 0     # current 0-based page number
        self._pdf_name = ""

        # PDF high-resolution zoom state: when the user zooms into a PDF page we
        # re-render just that page (or the current 2/3-page spread) at a higher
        # resolution (on a background thread) so small text stays sharp instead
        # of upscaling a blurry raster. Images are untouched.
        self._pdf_hires_page = -1      # anchor page currently loaded at hi-res (-1 = none)
        self._pdf_hires_count = 1      # spread page-count of the current hi-res render
        self._pdf_hires_target = 0     # target size (long edge / composite height) px
        self._pdf_hires_thread = None  # active PdfHiresWorker, if any
        self._pdf_hires_timer = QTimer(self)
        self._pdf_hires_timer.setSingleShot(True)
        self._pdf_hires_timer.setInterval(180)
        self._pdf_hires_timer.timeout.connect(self._start_pdf_hires_render)

        # PDF spread (book) view: "single" | "2page" | "3page". Persisted via
        # QSettings so the user's preferred reading layout survives restarts.
        from PySide6.QtCore import QSettings
        self._settings = QSettings("OvaViewer", "RandomImageViewer")
        mode = self._settings.value("pdf_spread_mode", "single")
        if mode not in ("single", "2page", "3page"):
            mode = "single"
        self._pdf_spread_mode = mode

        # EPUB on-demand state
        self._epub_doc = None  # EpubDocument instance when viewing an EPUB
        self._epub_page = 0    # current 0-based page number
        self._epub_name = ""

        # CBR/CBZ on-demand state (comic-book archives)
        self._cbr_doc = None   # CbrDocument instance when viewing a comic archive
        self._cbr_page = 0     # current 0-based page number
        self._cbr_name = ""
        
        # Performance optimization: Cache management for large collections
        self.pixmap_cache = {}  # Cache for loaded pixmaps
        self.max_cache_size = 20  # Increased cache size for better performance with large collections
        self.scaled_cache = {}  # Cache for scaled versions
        self.last_size = None  # Track resize events
        self.resize_timer = QTimer()
        self.resize_timer.setSingleShot(True)
        self.resize_timer.timeout.connect(self._delayed_resize)
        self.resize_timer.setInterval(50)  # 50ms delay for resize debouncing
        
        # Line drawing functionality
        self.line_drawing_mode = False
        self.horizontal_line_drawing_mode = False
        self.free_line_drawing_mode = False  # New: Free line drawing mode
        self.free_draw_mode = False  # NEW: Free draw mode (continuous drawing)
        self.is_drawing_free_stroke = False  # Track if currently drawing a free stroke
        # 💉 Color Snap (eyedropper) tool state
        self.color_snap_mode = False
        self._color_snap_preview = None  # Lazy-created ColorSnapPreview widget
        self._color_snap_last_label_pos = None  # Sampled point in label coords (for overlay connector)
        self._color_snap_last_color = None  # Last sampled QColor (for overlay connector)
        # Snap palette: persisted swatches of colors picked via 💉 or ✨ auto-extract.
        # Stored as ROWS — each ✨ extract creates a new row; 💉 clicks append to
        # the most-recent row. Global dedup across all rows.
        self.snapped_rows = []  # list[list[str]]
        self.snapped_rows_max = 10  # FIFO cap on number of rows
        # Floating palette window (lazy-created), persistent until user hits ✕.
        self._snap_palette_window = None
        self._snap_palette_window_pos = None  # session-only memory of last drag pos
        # Floating Curves (RGB levels) window (lazy-created).
        self._curves_window = None
        self._curves_window_pos = None  # session-only memory of last drag pos
        # Cached source QImage for fast sampling (rebuilt on current_image change)
        self._color_snap_src_image = None
        self._color_snap_src_key = None
        # Debounce: only sample hover after cursor has been still for HOVER_MS
        self._color_snap_hover_ms = 350
        self._color_snap_hover_timer = QTimer(self)
        self._color_snap_hover_timer.setSingleShot(True)
        self._color_snap_hover_timer.timeout.connect(self._on_color_snap_hover_timeout)
        self._color_snap_pending_label_pos = None
        self._color_snap_pending_global_pos = None
        
        # ⚡ PERFORMANCE: Real-time drawing optimization
        self.drawing_cache = None  # Cache converted coordinates and display data
        self.temp_stroke_overlay = None  # Temporary overlay for real-time drawing
        self.last_draw_point = None  # Track last painted point for incremental drawing
        
        # ⚡ ULTRA-FAST: Timer-based updates for true real-time performance.
        # Free-draw paints onto a cached overlay (cheap, no per-event image reload),
        # so it can refresh almost immediately for low-latency pen feedback. The
        # eraser freeze was a separate issue (fixed via its own coord cache), so a
        # fast interval here is safe.
        self.stroke_update_timer = QTimer(self)
        self.stroke_update_timer.setSingleShot(True)
        self.stroke_update_timer.timeout.connect(self._update_display_with_overlay)
        self.stroke_update_timer.setInterval(8)  # ~120 FPS steady refresh during strokes; low latency, input-flood-safe
        self.drawn_lines = []  # List of x positions for vertical lines
        self.drawn_horizontal_lines = []  # List of y positions for horizontal lines
        self.drawn_free_lines = []  # List of free lines, each with start and end points
        self.drawn_free_strokes = []  # NEW: List of free draw strokes (continuous paths)
        # Filled shapes (lasso / rectangle / ellipse), each an outline in image
        # coordinates. Painted by _paint_marks in creation order like any mark.
        self.drawn_fills = []
        self.fill_mode = None          # None | 'lasso' | 'polygon' | 'polyline' | 'rect' | 'ellipse' | 'triangle'
        self.current_fill = None       # shape being dragged out / polygon being placed
        self._polygon_hover_pos = None # last pointer position while placing a polygon
        self._fill_to_screen = None     # image -> widget mapping, fixed for one drag
        self._fill_input_cache = None   # widget -> image geometry for the drag
        self._fill_input_sig = None     # (image, view) that geometry was built for
        self._fill_view_sig = None      # the view state that mapping was built for
        self._fill_screen_pts = []      # outline in widget coords, built incrementally
        # 🧽 Eraser tool: partial pixel-erase of the drawing/line layer (never the image).
        # Each stroke is a list of (x, y, radius) points in ORIGINAL image coords;
        # radius is stored in original-image px so erased holes stay anchored under zoom.
        self.eraser_mode = False
        self.eraser_size = 20  # Eraser diameter in screen px (range 1-30)
        self.erase_strokes = []  # List[List[(x, y, radius)]]
        # For each committed erase stroke, snapshot how many free strokes/lines existed
        # at that moment. Drawings added AFTER the most recent erase are kept visible
        # inside erase holes, so you can draw again over an erased area.
        self._undo_stack = []  # Chronological record: 'line'|'hline'|'free_line'|'free_stroke'|'erase'

        # Marks live in layers, bottom to top. The lists above are always the
        # active layer's own lists (see _bind_layer).
        self.layers = [Layer("Layer 1")]
        self._layer_count = 1               # for naming new layers
        self._bind_layer(self.layers[0])
        self._layer_window = None
        self._layer_window_pos = None
        self.canvas_color = QColor(self._settings.value("canvas_color", "#000000"))
        if not self.canvas_color.isValid():
            self.canvas_color = QColor(Qt.black)
        # 🎨 the canvas sheet's colour (the grey under the 🧵 weave: Studio, a sketch, a
        # Canvas layer) - see set_sheet_color; the class's _CANVAS_FILL is the default
        sheet = QColor(self._settings.value("sheet_color", "") or "")
        if sheet.isValid():
            self._CANVAS_FILL = (sheet.red(), sheet.green(), sheet.blue())
        # ▦ the background see-through: a checkerboard on screen, nothing in a file
        self.canvas_clear = self._settings.value("canvas_clear", False, type=bool)
        self._canvas_popup = None
        self._canvas_popup_pos = None
        self._layer_redraw_timer = QTimer(self)
        self._layer_redraw_timer.setSingleShot(True)
        self._layer_redraw_timer.setInterval(30)
        self._layer_redraw_timer.timeout.connect(self._redraw_layers)
        self.current_erase_stroke = None  # Stroke being drawn
        self.is_erasing = False  # Track if currently erasing
        self.eraser_cache = None  # Precomputed coord-mapping geometry during a stroke
        # ⚡ Coalesce high-frequency tablet/mouse erase points into ~60 FPS redraws
        # so a fast drag doesn't fire a full display_image per event and freeze.
        self.erase_update_timer = QTimer(self)
        self.erase_update_timer.setSingleShot(True)
        self.erase_update_timer.setInterval(16)
        self.erase_update_timer.timeout.connect(self._flush_erase_update)
        self.current_line_start = None  # Store first click point for free line
        self._line_preview_base = None  # Snapshot pixmap for free-line rubber-band preview
        self._line_preview_geom = None  # Geometry cache for the preview
        self._line_preview_pending_pos = None  # Latest pen pos awaiting render
        # ⚡ Throttle the free-line preview to ~60 FPS (tablet-event-rate safe)
        self.line_preview_timer = QTimer(self)
        self.line_preview_timer.setSingleShot(True)
        self.line_preview_timer.setInterval(16)
        self.line_preview_timer.timeout.connect(self._flush_line_preview)
        self.current_stroke = None  # NEW: Current stroke being drawn
        self._stroke_base = None    # the view under the stroke being drawn
        self._fx_live = None        # (under, over) for a stroke drawn under the effects
        self._view_in_motion = False    # zoom / pan under way: marks follow cheaply
        self._touch_pan = None          # Wacom two-finger pan, see _start_touch_pan
        QTimer.singleShot(0, self._start_touch_pan)
        # a stroke left open by a release the canvas never got (see _StrokeEndWatch)
        self._stroke_end_watch = _StrokeEndWatch(self)
        QApplication.instance().installEventFilter(self._stroke_end_watch)
        # 🖊 the pen's side button opens right-click menus (✛ cross grid's ...)
        from random_image_viewer.widgets.pen_menu import PenContextMenu
        self._pen_context_menu = PenContextMenu(self)
        QApplication.instance().installEventFilter(self._pen_context_menu)
        self._settle_wanted = {}        # layer id -> (w, h, view) to lay once it rests
        self._settle_job = None
        self._blend_under = None    # Blend: what is under the stroke, as Sample reads it
        self.is_drawing = False  # NEW: Track if currently drawing a stroke
        self.lines_visible = True  # New: Toggle line visibility
        self.image_visible = True  # New: Toggle image visibility
        # The canvas under the picture (a QColor, or None): the sheet that
        # shows where the picture is while the picture is hidden - the
        # stack is Background, Canvas, Picture, then the layers. Goes with
        # the drawing (see clear_lines).
        self.under_canvas = None
        self.under_canvas_visible = True    # its tick in 📚 (it is there once made)
        # ◧ Studio: a blank canvas the picture's size beside it, on the left,
        # to paint a copy of what is on the right (see _studio_sheet). It
        # stays on from picture to picture until switched off.
        self.studio_mode = False
        self._studio_kept = None    # (picture's cacheKey, sheet, picture's x on it)
        # The picture layer's own look (🖼 Picture in 📚): mixed into the
        # canvas under it, or the background, like any layer into its below.
        self.picture_opacity = 100
        self.picture_blend = 'Normal'
        self._under_sheet = Layer("Canvas")
        self._sketch_hid_picture = False    # new sketch hid it: shown again with the drawing gone
        self.line_thickness = 5  # Default line thickness (increased for better pen pressure visibility)
        self.line_color = QColor("#FFFFFF")  # Default white color
        self.line_transparency = 255  # Line transparency (0=fully transparent, 255=fully opaque)
        self.line_color.setAlpha(self.line_transparency)  # Set initial transparency
        self.line_antialiasing = True  # Enable antialiasing for smoother lines
        self.performance_mode = True  # NEW: Performance mode toggle (True = fast, False = quality)
        self.pen_pressure_enabled = True  # 🎨 NEW: Pen pressure sensitivity toggle
        self._current_pressure = 1.0  # 🎨 NEW: Current pressure value for real-time painting
        self._tablet_pressure = 1.0  # 🎨 NEW: Stored tablet pressure for mouse event compatibility
        self._last_pressure = 1.0  # 🎨 NEW: Last pressure for smoothing interpolation
        self._tablet_tilt = None    # (xTilt, yTilt) of the last tablet event ...
        self._tablet_tilt_time = 0.0   # ... and when, so a mouse later doesn't inherit it
        # 🖌 Brush tip: Round, or a PNG texture with its settings (remembered)
        self.brush_settings = dict(brushes.DEFAULT_SETTINGS)
        try:
            self.brush_settings.update(json.loads(self._settings.value("brush_settings", "{}")))
        except (TypeError, ValueError):
            pass
        if not self._settings.value("jitter_settle_v2", False, type=bool):
            # 🎲 Settle came on at 50 % and faded the jitter to nothing: a brush with
            # jitter on soon painted one colour. Off now as it comes - the old default
            # set back to it once (a value of the user's own is kept)
            if int(self.brush_settings.get('jitter_settle', 0) or 0) == 50:
                self.brush_settings['jitter_settle'] = 0
            self._settings.setValue("jitter_settle_v2", True)
        # Each line tool and the brush keep their own size (see _recall_tool_size).
        try:
            self._tool_sizes = {k: int(v) for k, v in
                                json.loads(self._settings.value("tool_sizes", "{}")).items()}
        except (TypeError, ValueError, AttributeError):
            self._tool_sizes = {}
        try:
            self.brush_textures = [p for p in json.loads(self._settings.value("brush_textures", "[]"))
                                   if os.path.isfile(p)]
        except (TypeError, ValueError):
            self.brush_textures = []
        if (self.brush_settings['texture'] and self.brush_settings['texture'] not in (brushes.BRISTLES, brushes.DUST, brushes.SPRAY, brushes.RAKE, brushes.SOFT, brushes.HAIRS, brushes.WATER,
                                                                                   brushes.KNIFE, brushes.CHARCOAL, brushes.OIL, brushes.FLAT,
                                                                                   brushes.PENCIL, brushes.INK)
                and not os.path.isfile(self.brush_settings['texture'])):
            self.brush_settings['texture'] = ''
        self._brush_window = None
        self._brush_window_pos = None
        # Floating panels hide while another program is in front (see _on_app_state).
        self._panels_hidden_for_away = []
        QApplication.instance().applicationStateChanged.connect(self._on_app_state)
        # 🟥 The colour swatch comes back if it was open when the app closed.
        QTimer.singleShot(1600, lambda: self.toggle_colour_swatch(True)
                          if str(self._settings.value("colour_swatch_open", "false")).lower()
                          in ("true", "1") else None)
        self._stamp_trail = None    # the textured stroke being drawn
        self._flat_live = None      # its buffers, when it does not build up
        # Fixed overlay tools (non-interactive, passive overlays over the image)
        self.crosshair_overlay = False  # Draw cross lines at image center
        # ▦ composition grids (drawing/comp_grids): {key: orient} of the ones on,
        # any number at once; remembered. grid_overlay: any of them on.
        self._comp_grids = self._load_comp_grids()
        self._grid_points = self._load_grid_points()     # ▦ moved vanishing points
        self._comp_grid_opacity = self._settings_int("comp_grid_opacity", 80, 10, 100)
        # ... how thick their lines are (screen px), and one colour for all (None: each its own)
        self._comp_grid_width = self._settings_int("comp_grid_width", 1, 1, 8)
        _gc = QColor(str(self._settings.value("comp_grid_colour", "") or ""))
        self._comp_grid_colour = _gc if _gc.isValid() else None
        # ▦ On / Off for all the chosen grids (they stay chosen while off)
        self._comp_grids_shown = str(self._settings.value("comp_grids_shown", "true")).lower() != "false"
        self.grid_overlay = bool(self._comp_grids) and self._comp_grids_shown
        self._grids_window = None
        # Pen each guide was switched on with (see _guide_pen); None = off
        self._crosshair_pen = None
        self._grid_pen = None
        # Always on top functionality
        self.always_on_top = False

        # Fullscreen functionality
        self.is_fullscreen = False
        self.normal_geometry = None  # Store window geometry before fullscreen

        # Image enhancement parameters
        self.grayscale_value = 0  # 0 = color, 100 = full grayscale
        self.contrast_value = 50  # 50 = normal, -130 to 200 range
        self.gamma_value = 0     # 0 = normal, -200 to +500 range
        self.value_filter_enabled = False  # Posterize to N grayscale tones (value study)
        self.value_levels = 4              # Number of value levels when posterize is enabled (2-10)
        self.value_filter_opacity = 100    # Blend over the original (0-100, 100=full effect)
        # ◑ 'true': perceived lightness (CIE L*), the palette's ◐ Values greys
        # exactly; 'luma': the quick bands of the stored RGB (as it always was)
        self.value_filter_mode = 'true'
        self.value_numbers = False         # each value area labelled with its number (1 = black)
        self.value_link_palette = True     # Levels = the palette's ◐ Values count
        try:
            mode = str(self._settings.value("value_filter_mode", 'true'))
            self.value_filter_mode = mode if mode in ('true', 'luma') else 'true'
            self.value_numbers = str(self._settings.value("value_numbers", False)).lower() in ("true", "1")
            self.value_link_palette = str(self._settings.value("value_link_palette", True)).lower() in ("true", "1")
            if self.value_link_palette:
                self.value_levels = max(2, min(10, int(self._settings.value("palette_value_steps", 10))))
        except Exception:
            pass
        # 🎨 / 🧩 numbers on the colour fields / objects (their colours are
        # in the palette panel, numbered alike)
        try:
            self.color_numbers = str(self._settings.value("color_numbers", False)).lower() in ("true", "1")
            self.object_numbers = str(self._settings.value("object_numbers", False)).lower() in ("true", "1")
        except Exception:
            self.color_numbers = self.object_numbers = False
        # Color Groups (palette quantization) - flat color fields from the image's own colors
        self.color_groups_enabled = False  # Reduce image to N dominant colors (color map)
        self.color_groups_count = 8        # Number of palette colors (2-32)
        self.color_groups_field = 0        # Field-size pre-smoothing to merge regions (0=off, 0-20)
        self.color_groups_opacity = 100    # Blend over the original (0-100, 100=full effect)
        self._color_palette_cache = {}     # Cache computed palettes keyed by image+params
        # Object Groups (cryptomatte-style) - segment into regions, flatten each
        # to its own local colour (spatial separation, unlike Color Groups)
        self.object_groups_enabled = False   # Toggle the per-object flattening
        self.object_groups_detail = 45       # Region granularity (0-100, higher=more objects)
        self.object_groups_min_size = 12     # Minimum region size (0-100, higher=fewer specks)
        self.object_groups_mode = "local"    # local | id | local_edges
        self.object_groups_opacity = 100     # Blend over the original (0-100, 100=full effect)
        self.object_groups_colors = 0        # 🎨 limit the objects to this many colours (0 = each its own)

        # Floating per-effect settings panels (created lazily, like Curves)
        self._effect_windows = {}
        self._effect_window_pos = {}
        # Edge detection (Canny "plane change" filter)
        self.edge_detection_enabled = False  # Toggle Canny edge detection
        self.edge_mode = "white_on_black"    # white_on_black | black_on_white | overlay
        self.edge_sensitivity = 50           # 0-100, drives Canny thresholds
        self.edge_opacity = 100              # Blend over the original (0-100, 100=full effect)
        # Form Lines - cross-contour line work inferred from shading
        self.form_lines_enabled = False       # Toggle the form-line render
        self.form_lines_mode = "contour"      # contour | hatch | wrap
        self.form_lines_density = 50          # 0-100: line count / stroke density
        self.form_lines_smooth = 45           # 0-100: surface texture ignored before reading form
        self.form_lines_opacity = 100         # Blend over the original (0-100, 100=full effect)
        self.form_lines_over_image = False    # Draw on the photo instead of on white paper
        # 🦚 Iridescence - the colours turn round the hue wheel (values kept),
        # by tone and by the form's turn, like oil on water / a beetle's shell
        self.iris_enabled = False
        self.iris_shift = 60          # 0-360°: every colour turns this far
        self.iris_spread = 35         # 0-100: the hue cycles through the tones (0-3 rounds dark→light)
        self.iris_flow = 25           # 0-100: the hue changes as the surface turns
        self.iris_vivid = 15          # 0-100: greys and dull colours take on colour too
        self.iris_opacity = 100       # Blend over the original (0-100)
        # 🎞 Noise: grain over the whole view (drawing/noise.py; the brush's
        # 🌫 Noise mode lays the same over chosen areas)
        self.grain_enabled = False
        self._reset_grain()
        # 🍭 Color Rules - each colour family gets one replacement colour,
        # consistent in every value (dull → saturated, greys → hues, families
        # pushed apart for contrast), values kept; optional toon flattening
        self.toon_enabled = False
        self._reset_toon()
        # Edge line color override. None = each mode's default (white on dark,
        # black on light, line color over image). Set by the line-color tools.
        self.edge_color = None
        # Curves (classical RGB levels) - per-channel black/white/midtone tone curve
        self.curves_enabled = False          # Toggle the curves effect
        self.curves_channel = "master"       # Active channel being edited (master/r/g/b)
        self.curves_black = {"master": 0, "r": 0, "g": 0, "b": 0}     # Black point (0-254)
        self.curves_white = {"master": 255, "r": 255, "g": 255, "b": 255}  # White point (1-255)
        self.curves_gamma = {"master": 0, "r": 0, "g": 0, "b": 0}     # Midtone slider (-100..100, 0=neutral)
        self.curves_opacity = 100            # Effect opacity/strength (0-100, 100=full)
        self.rotation_angle = 0   # Rotation angle in degrees
        self.flipped_h = False    # Horizontal flip state
        self.flipped_v = False    # Vertical flip state
        self.original_pixmap = None  # Cache original image for fast processing
        self.enhancement_cache = {}  # Cache enhanced versions
        
        # LUT (Look-Up Table) support
        self.current_lut = None   # Currently loaded LUT data
        self.current_lut_name = "None"  # Name of current LUT
        self.lut_folder = None    # Folder containing CUBE LUT files
        self.lut_files = []       # List of available LUT files
        self.lut_strength = 100   # LUT application strength (0-100%)
        self.lut_cache = {}       # Cache for loaded LUTs to avoid reloading
        # Separate enable flag so a selected LUT can be temporarily disabled without clearing selection
        self.lut_enabled = False
        # Track whether cached last processed image contained LUT so we don't reuse it when disabled
        self._last_processed_has_lut = False
        
        # GPU acceleration - initialized lazily on first use to avoid 30s startup delay
        self.gpu_processor = GPULutProcessor()

        # Autoplay-on-end: advance to the next item when a video or animated
        # GIF finishes, so clips play back to back. Off by default.
        self.autoplay_next_enabled = False
        self.loop_media_enabled = False   # repeat the clip instead of ending it
        self._autoplay_advancing = False   # re-entrancy guard while switching
        self._gif_prev_frame = -1          # last GIF frame seen (loop detection)
        self._gif_started_at = 0.0         # monotonic time the GIF pass began

        # Dub audio: play a sibling audio file (clip.mp4 -> clip.mp3) instead
        # of the video's own track. Off by default — it costs a sibling-file
        # lookup per video and a second media player while one is playing.
        self.dub_audio_enabled = False

        # Playback is suspended while the window sits minimised in the taskbar
        # and picked up again on restore (see changeEvent).
        self._was_minimized = False
        self._paused_by_minimize = False

        # Video playback state
        self._video_playing = False
        self._video_muted = True   # Videos start silent; unmuting sticks for the session
        self._video_volume = 50  # 0-100

        # Subtitle (.srt / .vtt) state for video playback
        self._subtitles_enabled = True       # show subtitles when available
        self._subtitle_cues = []             # list of (start_ms, end_ms, text)
        self._subtitle_starts = []           # cached start times for bisect lookup
        self._subtitle_path = None           # loaded .srt / .vtt path (or None)
        self._current_subtitle_text = ""     # cue text at the current position
        self._sidecar_subs = None            # (cues, starts, path) of the .srt / .vtt beside it
        self._embedded_subs = []             # names of the video's own subtitle tracks (an mkv's)
        self._embedded_sub = -1              # the one showing, -1 none
        self._video_last_scaled = None       # last scaled frame (pre-subtitle) for redraw

        self.timer_interval = 5  # seconds
        self.timer_remaining = 0
        self._auto_advance_active = False
        self._timer_paused = False  # NEW: Timer pause state

        self.timer = QTimer(self)
        self.timer.setInterval(1000)

        # ✂ Crop: the frame is kept as 0..1 fractions of the picture as shown,
        # so it follows zoom, pan and window resizes untouched.
        self.crop_mode = False
        self._crop_sel = None               # QRectF, or None with no frame yet
        self._crop_path = None              # the picture the frame was drawn on
        self._crop_drag = None              # (grabbed part, frame at press, press pos)

        # Frame playback: ⚡ in fps units plays the folder's pictures, in
        # alphabetical order, as a film (see _start_frame_playback).
        self._fps_mode = False
        self._frame_cache = None            # FrameCache, made on first use
        self._frame_paths = []              # the pictures being played, in order
        self._frame_index = -1              # index into _frame_paths on screen
        self._frame_count = 0               # frames advanced since play started (never wraps)
        self._frame_anchor = (0.0, 0)       # (clock time, _frame_count) the film is timed from
        self._frame_box = QSize()           # size frames are decoded at
        self._frame_shown_path = None
        self._frame_last_pixmap = None      # last frame after effects, before fitting
        self._frame_status_time = 0.0
        self._frame_timer = QTimer(self)
        self._frame_timer.setTimerType(Qt.PreciseTimer)
        self._frame_timer.timeout.connect(self._on_frame_tick)

        # Sorting mode for navigation
        self.random_mode = False  # Default to alphabetical order
        
        # Store original window flags for UI toggle
        self.original_window_flags = None
        
        # Window dragging and resizing for frameless mode
        self.dragging = False
        self.drag_start_position = None
        self.resizing = False
        self.resize_edge = None
        self.resize_margin = 10  # Pixel margin for resize detection
        self.timer.timeout.connect(self._on_timer_tick)

        self.init_ui()
        # Initial window: big enough that the Brush panel and the Layers
        # panel under it fit down the left side of the canvas - within the
        # screen, centred on it.
        try:
            w, h = 1450, 1060
            screen = QApplication.primaryScreen()
            if screen is not None:
                avail = screen.availableGeometry()
                w = min(w, avail.width() - 40)
                h = min(h, avail.height() - 72)     # room for the title bar
                self.resize(w, h)
                self.move(avail.x() + max(0, (avail.width() - w) // 2),
                          avail.y() + max(0, (avail.height() - h - 32) // 2))
            else:
                self.resize(w, h)
        except Exception as _e:
            pass
        
        # Store original window flags for UI toggle functionality
        self.original_window_flags = self.windowFlags()
        
        # Force layout evaluation after initial resize
        QTimer.singleShot(0, self._delayed_resize)
        # Auto-set default LUT folder if present
        # NOTE: trailing backslash in a raw string would escape the quote -> syntax error
        self.default_lut_path = r"V:\LUTS"
        if os.path.isdir(self.default_lut_path):
            self.lut_folder = self.default_lut_path
            try:
                self.lut_files = self.scan_lut_folder(self.default_lut_path)
                if hasattr(self, 'lut_combo') and self.lut_files:
                    # Populate using the same display-name format as
                    # update_lut_combo (forward slashes, no .cube extension) so
                    # the combo text matches what apply_selected_lut expects.
                    self.update_lut_combo()
                    self.current_lut_name = "None"
                print(f"Default LUT folder loaded: {self.default_lut_path} ({len(self.lut_files)} files)")
            except Exception as e:
                print(f"Failed loading default LUT folder {self.default_lut_path}: {e}")

    def tabletEvent(self, event):
        """Forward tablet events to the ImageLabel for proper pressure handling"""
        if hasattr(self, 'image_label') and self.image_label:
            # One the canvas let pass comes up here: it saw it already - its
            # second round (the lean, the hover, the cursor all again) made
            # every pen move cost twice.
            if self.image_label.tablet_event_seen(event):
                event.ignore()
                return
            # Forward the tablet event to the ImageLabel
            self.image_label.tabletEvent(event)

    def set_window_icon(self):
        """Set the window icon from available icon files"""
        try:
            import os
            import sys
            
            # Determine the correct path for icon files
            if getattr(sys, 'frozen', False):
                # Running as PyInstaller executable
                base_path = sys._MEIPASS  # PyInstaller's temporary folder
                print(f"Running as executable, looking for icons in: {base_path}")
            else:
                # Running as Python script - icons are in project root
                base_path = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
                print(f"Running as script, looking for icons in: {base_path}")
            
            icon_loaded = False
            
            # Try different icon formats in order of preference
            icon_files = [
                ("icon.svg", "SVG"),
                ("icon.png", "PNG"), 
                ("icon.ico", "ICO")
            ]
            
            for filename, format_name in icon_files:
                icon_path = os.path.join(base_path, filename)
                print(f"Trying icon path: {icon_path}")
                if os.path.exists(icon_path):
                    icon = QIcon(icon_path)
                    if not icon.isNull():
                        self.setWindowIcon(icon)
                        print(f"✅ Window icon loaded from {format_name}: {filename}")
                        icon_loaded = True
                        break
                else:
                    print(f"❌ Icon not found: {icon_path}")
            
            if not icon_loaded:
                print("ℹ️ No icon file found (tried: icon.svg, icon.png, icon.ico)")
                
        except Exception as e:
            print(f"⚠️ Failed to load window icon: {e}")
            import traceback
            traceback.print_exc()

    def init_ui(self):
        # 🎨 Enable tablet tracking on main window for proper pressure support
        self.setTabletTracking(True)
        self.setAttribute(Qt.WA_TabletTracking, True)

        # Create main toolbar — Qt's native overflow ('»') button appears
        # automatically when items don't fit at the current window width,
        # giving access to clipped icons via a popup.
        self.main_toolbar = QToolBar("Main Toolbar")
        self.main_toolbar.setIconSize(QSize(20, 20))
        self.addToolBar(Qt.TopToolBarArea, self.main_toolbar)
        self.main_toolbar.setMovable(False)
        # Right padding keeps the last icon clear of the native overflow
        # ('»') button when the bar is narrow.
        self.main_toolbar.setStyleSheet("QToolBar { spacing: 4px; padding-right: 24px; }")

        # Force a toolbar break to ensure next toolbar goes on new line
        self.addToolBarBreak(Qt.TopToolBarArea)

        # Create secondary toolbar for sliders (initially hidden) - this will be BELOW main toolbar
        self.slider_toolbar = QToolBar("Slider Toolbar")
        self.slider_toolbar.setIconSize(QSize(20, 20))
        self.addToolBar(Qt.TopToolBarArea, self.slider_toolbar)
        self.slider_toolbar.setMovable(False)
        self.slider_toolbar.setStyleSheet("QToolBar { spacing: 4px; padding-right: 24px; background: #2a2d30; border-top: 1px solid #35383b; }")
        self.slider_toolbar.setMinimumHeight(32)
        self.slider_toolbar.setMaximumHeight(40)
        self.slider_toolbar.hide()

        # Track which mode we're in. Lowered threshold (was 1500) so the
        # second row appears earlier and fewer icons get hidden behind the
        # native '»' overflow popup at common window widths.
        # Track which mode we're in. Threshold raised (was 1100) so the
        # second row appears before any icon would overflow into the
        # native '»' popup, which is hard to keep open on hover-out.
        self.two_row_mode = False
        self.width_threshold = 1600

        # Setup main toolbar with all controls
        self._setup_main_toolbar()
        
        # Setup enhancement controls on BOTH toolbars permanently
        self._setup_enhancement_controls()

        # Keep the toolbar overflow ('»') popup open for 2 seconds after
        # the cursor leaves it, so the user has time to come back.
        self._install_popup_persistence()

        # Central widget and layout setup
        central_splitter = QSplitter(Qt.Horizontal)
        self.setCentralWidget(central_splitter)

        image_widget = QWidget()
        image_widget.setTabletTracking(True)
        image_widget.setAttribute(Qt.WA_TabletTracking, True)
        image_layout = QVBoxLayout(image_widget)
        image_layout.setContentsMargins(6, 6, 6, 6)

        self.image_label = ImageLabel("Open a folder to start\n(double-click here, or drop a folder)")
        self.image_label.parent_viewer = self
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.setScaledContents(False)
        self.image_label.setMinimumSize(400, 400)
        self.image_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.image_label.setToolTip("")
        # 🎮 Zoom / pan drawn on the graphics card, in a window of its own laid
        # over the canvas (see GpuView, _gpu_frame) - made on the first zoom.
        self._gpu_view = None
        self._gpu_view_tried = False

        image_layout.addWidget(self.image_label)
        image_widget.setLayout(image_layout)
        central_splitter.addWidget(image_widget)

        # Semi-transparent overlay shown while a PDF is being rendered
        self._pdf_overlay = PdfLoadingOverlay(self.image_label)

        # Floating video controls overlay (appears on hover)
        self._video_overlay = VideoControlsOverlay(self.image_label)
        self._video_overlay.set_viewer(self)

        self.history_list = QListWidget()
        self.history_list.setMaximumWidth(180)
        self.history_list.itemClicked.connect(self.on_history_clicked)
        self.history_list.hide()
        central_splitter.addWidget(self.history_list)
        central_splitter.setSizes([900, 100])

        self.status = QStatusBar()
        self.setStatusBar(self.status)
        # Right-click the status bar: every panel and window, to open or put away
        self.status.setContextMenuPolicy(Qt.CustomContextMenu)
        self.status.customContextMenuRequested.connect(
            lambda pos: self.show_panels_menu(self.status.mapToGlobal(pos)))
        # The size grip reserves a bottom-right corner that nudges permanent
        # widgets upward; disabling it lets them sit vertically centered.
        self.status.setSizeGripEnabled(False)

        # Left end: ⟲ (fit the picture to the window) and the zoom in % of
        # the picture's real size. Then the messages - in a label of their
        # own: a status bar hides whatever sits on its left while it shows a
        # message, and the app shows one at nearly every step.
        zoom_box = QWidget()
        zoom_row = QHBoxLayout(zoom_box)
        zoom_row.setContentsMargins(4, 0, 6, 0)
        zoom_row.setSpacing(2)
        self.zoom_reset_btn = QToolButton()
        self.zoom_reset_btn.setText("⟲")
        self.zoom_reset_btn.setAutoRaise(True)
        self.zoom_reset_btn.setToolTip("Real size: 100 %, one picture pixel per screen pixel. "
                                       "Click again to fit the window (Ctrl+0 fits too)")
        self.zoom_reset_btn.setCursor(Qt.PointingHandCursor)
        self.zoom_reset_btn.clicked.connect(lambda: self.zoom_actual_size())
        zoom_row.addWidget(self.zoom_reset_btn)
        self.zoom_label = QLabel("")
        self.zoom_label.setToolTip("Zoom: the picture shown at this % of its real size")
        self.zoom_label.setStyleSheet("QLabel { color: #b8bcc0; font-size: 10px; min-width: 38px; }")
        zoom_row.addWidget(self.zoom_label)
        self.status.addWidget(zoom_box)
        # ⏳ the slideshow's time, as small as the zoom readout and right after
        # it: elapsed / interval (kept in step by the time line, see _SlideshowLine)
        self.slideshow_time_label = QLabel()
        self.slideshow_time_label.setStyleSheet(
            "QLabel { color: #c9b45a; font-size: 10px; padding: 0 6px 0 2px; }")
        self.slideshow_time_label.setToolTip("⏳ Slideshow: time on this picture / the interval")
        self.slideshow_time_label.hide()
        self.status.addWidget(self.slideshow_time_label)
        self._status_text = QLabel("")
        self._status_text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.status.addWidget(self._status_text, 1)
        self._busy_line = _BusyLine(self.status)
        self._slideshow_line = _SlideshowLine(self, self.status, self._slideshow_progress)
        self._slideshow_line.set_enabled(self._settings.value("slideshow_line", True, type=bool))
        self._slideshow_line.set_label(self.slideshow_time_label, self._slideshow_total)
        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.timeout.connect(self._status_text.clear)

        def show_message(text, timeout=0):
            self._status_text.setText(text)
            if timeout:
                self._status_timer.start(int(timeout))
            else:
                self._status_timer.stop()

        def clear_message():
            self._status_timer.stop()
            self._status_text.clear()
        self.status.showMessage = show_message
        self.status.clearMessage = clear_message
        self.status.currentMessage = lambda: self._status_text.text()

        # Build/startup readout for developers: deliberately small and dim so
        # it reads as instrumentation rather than UI. Filled in by
        # report_startup_ready() once the window is interactive (the version
        # comes from git, which is too slow to ask during startup).
        self.startup_label = QLabel()
        self.startup_label.setStyleSheet(
            "QLabel { color: #5f6368; font-size: 10px; padding-right: 8px; }")
        self.statusBar().addPermanentWidget(self.startup_label)

        # Which layer the brush is on: a small chip in the middle of the
        # status bar (click: 📚), shown once there is more than one layer to
        # mix up. Not in the bar's layout (that only packs left or right):
        # laid over it, centred, and centred again as the bar resizes.
        self.layer_chip = QToolButton(self.statusBar())
        self.layer_chip.setAutoRaise(True)
        self.layer_chip.setCursor(Qt.PointingHandCursor)
        self.layer_chip.clicked.connect(
            lambda: self.layers_btn.click() if hasattr(self, 'layers_btn') else None)
        self.layer_chip.hide()
        self._chip_hook = _ResizeHook(self._place_layer_chip, self.statusBar())
        self.statusBar().installEventFilter(self._chip_hook)

        # 💼 the project file being worked on, with its folder (click: the folder
        # opens) - to find it again after a save; hidden while there is no project
        self.project_label = QLabel()
        self.project_label.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.project_label.setOpenExternalLinks(False)
        self.project_label.linkActivated.connect(self.open_in_explorer)
        self.project_label.hide()
        self.statusBar().addPermanentWidget(self.project_label)

        self.path_label = QLabel()

        self.statusBar().addPermanentWidget(self.path_label)
        self.path_label.linkActivated.connect(self.open_in_explorer)

        # Small reset-panels button pinned to the right corner of the status
        # bar. Snaps the floating tool panels back to their default right-side
        # vertical stack (see _reset_panel_layout). Kept compact so it does not
        # increase the status bar height.
        self.panel_reset_btn = QToolButton()
        self.panel_reset_btn.setText("⟲")
        self.panel_reset_btn.setToolTip(
            "Reset tool panels to default layout (Ctrl+Shift+R)")
        self.panel_reset_btn.setFixedSize(16, 16)
        self.panel_reset_btn.setCursor(Qt.PointingHandCursor)
        self.panel_reset_btn.setStyleSheet(
            "QToolButton { border: none; padding: 0px; margin: 0px;"
            " color: #888; font-size: 12px; }"
            "QToolButton:hover { color: #fff; }"
        )
        self.panel_reset_btn.clicked.connect(self._reset_panel_layout)

        # Panels button: hide / show every tool panel at once (on by default).
        # Unlike minimal mode it leaves the frame and status bar alone, so this
        # button is always there to bring them back.
        self.panels_btn = QToolButton()
        self.panels_btn.setText("▣")
        self.panels_btn.setFont(QFont("Segoe UI Symbol", 9))   # Segoe UI has no ▣
        self.panels_btn.setCheckable(True)
        self.panels_btn.setChecked(True)
        self.panels_btn.setFixedSize(16, 16)
        self.panels_btn.setCursor(Qt.PointingHandCursor)
        self.panels_btn.setToolTip("Hide / show the tool panels")
        self.panels_btn.setStyleSheet(
            "QToolButton { border: none; padding: 0px; margin: 0px;"
            " color: #888; background: transparent; }"
            "QToolButton:checked { color: #c7ccd1; background: transparent; }"
            "QToolButton:hover { color: #fff; }")
        self.panels_btn.toggled.connect(self.set_panels_visible)

        # Log: a live view of everything the app prints, plus Qt and FFmpeg
        # warnings (the exe has no console). Opened from the right-click menu,
        # which also says when a warning / error has not been looked at yet.
        self._log_window = None
        self._log_unseen_level = log_capture.LEVEL_INFO
        self._log_bridge = LogBridge(self)
        self._log_bridge.lineAdded.connect(self._on_log_line)

        # Wrap in a container that vertically centers the button so its glyph
        # lines up with the status-bar text instead of hugging the top edge.
        _reset_wrap = QWidget()
        _reset_wrap_layout = QHBoxLayout(_reset_wrap)
        _reset_wrap_layout.setContentsMargins(0, 0, 6, 0)
        _reset_wrap_layout.setSpacing(4)
        # Look | Paint: the window as a viewer, or as a paint program (viewer/work_mode.py);
        # neither on, every tool shows
        for _name, _text, _which, _tip in (
                ('look_mode_btn', "Look", 'look', "Look: only the tools for looking at pictures - the paint "
                                                 "tools are put away. Click again for everything"),
                ('paint_mode_btn', "Paint", 'paint', "Paint: only the tools for painting - the folder and "
                                                    "slideshow tools are put away. Click again for everything")):
            _b = QToolButton()
            _b.setText(_text)
            _b.setCheckable(True)
            _b.setFixedHeight(16)
            _b.setCursor(Qt.PointingHandCursor)
            _b.setToolTip(_tip)
            _b.setStyleSheet(
                "QToolButton { border: none; padding: 0px 5px; margin: 0px; color: #888;"
                " background: transparent; font-size: 11px; }"
                "QToolButton:checked { color: #101114; background: %s; border-radius: 7px; }"
                "QToolButton:hover:!checked { color: #fff; }" % look.active())
            _b.toggled.connect(lambda on, w=_which: self._work_mode_clicked(w, on))
            setattr(self, _name, _b)
            _reset_wrap_layout.addWidget(_b, 0, Qt.AlignVCenter)
        _reset_wrap_layout.addWidget(self.panels_btn, 0, Qt.AlignVCenter)
        _reset_wrap_layout.addWidget(self.panel_reset_btn, 0, Qt.AlignVCenter)
        # ☰ The canvas's right-click menu from a button: zoomed in (and in
        # ◧ Studio at any zoom) the right button pans, so the menu was hard
        # to get at.
        self.menu_btn = QToolButton()
        self.menu_btn.setText("☰")
        self.menu_btn.setToolTip("Menu - the same as right-clicking the picture (open, save, project, "
                                 "fullscreen, log, settings ...)")
        self.menu_btn.setFixedSize(16, 16)
        self.menu_btn.setCursor(Qt.PointingHandCursor)
        self.menu_btn.setStyleSheet(
            "QToolButton { border: none; padding: 0px; margin: 0px;"
            " color: #888; font-size: 12px; }"
            "QToolButton:hover { color: #fff; }"
        )
        self.menu_btn.clicked.connect(self._open_canvas_menu)
        _reset_wrap_layout.addWidget(self.menu_btn, 0, Qt.AlignVCenter)
        self.statusBar().addPermanentWidget(_reset_wrap)

        # Background folder-scan state (see _begin_scan / _on_scan_finished).
        # Drops/opens are routed through a QThread worker so the GUI stays
        # responsive while walking huge folder trees.
        self._scan_thread = None
        self._scan_worker = None
        self._scan_in_progress = False
        self._scan_source = ""
        self._scan_wait_cursor_active = False

        self.update_image_info()
        self._update_title()
        
        # Add global shortcuts that bypass normal event handling
        self.setup_global_shortcuts()
        
        # Initialize toggle button states
        self._update_enhancement_menu_states()
        if hasattr(self, 'grayscale_toggle_btn'):
            self.grayscale_toggle_btn.setChecked(self.grayscale_value > 0)
        if hasattr(self, 'contrast_toggle_btn'):
            self.contrast_toggle_btn.setChecked(self.contrast_value != 50)
        if hasattr(self, 'gamma_toggle_btn'):
            self.gamma_toggle_btn.setChecked(self.gamma_value != 0)

        # Replace the classic top toolbars with HeavyPaint-style floating panels
        self._build_floating_panels()

    def setup_global_shortcuts(self):
        """Setup global shortcuts that work even when focus is elsewhere"""
        print("Setting up global shortcuts...")
        
        # Emergency exit fullscreen shortcuts
        self.escape_shortcut = QShortcut("Esc", self)
        self.escape_shortcut.activated.connect(self.emergency_exit_fullscreen)
        
        self.f11_shortcut = QShortcut("F11", self)
        self.f11_shortcut.activated.connect(self.emergency_toggle_fullscreen)
        
        self.ctrl_esc_shortcut = QShortcut("Ctrl+Esc", self)
        self.ctrl_esc_shortcut.activated.connect(self.force_exit_fullscreen)
        
        # Alt+F4 as ultimate emergency exit
        self.alt_f4_shortcut = QShortcut("Alt+F4", self)
        self.alt_f4_shortcut.activated.connect(self.emergency_close)
        
        # Essential application shortcuts
        self.ctrl_o_shortcut = QShortcut("Ctrl+O", self)
        self.ctrl_o_shortcut.activated.connect(self.choose_folder)
        self.recent_shortcut = QShortcut("Ctrl+Shift+O", self)
        self.recent_shortcut.activated.connect(self.show_recent_folders)
        
        # 💼 Ova projects: the painting saved to carry on with later
        self.ctrl_s_shortcut = QShortcut("Ctrl+S", self)
        self.ctrl_s_shortcut.activated.connect(self.save_project)
        self.ctrl_shift_s_shortcut = QShortcut("Ctrl+Shift+S", self)
        self.ctrl_shift_s_shortcut.activated.connect(lambda: self.save_project(ask=True))

        self.ctrl_r_shortcut = QShortcut("Ctrl+R", self)
        self.ctrl_r_shortcut.activated.connect(self.reset_enhancements)
        
        # Undo line shortcut
        # ⤓ Ctrl+E merges the selected layer down (as in paint programs)
        self.merge_down_shortcut = QShortcut("Ctrl+E", self)
        self.merge_down_shortcut.setContext(Qt.ApplicationShortcut)
        self.merge_down_shortcut.activated.connect(self.merge_layer_down)
        self.ctrl_z_shortcut = QShortcut("Ctrl+Z", self)
        self.ctrl_z_shortcut.activated.connect(self.undo_last_line)
        self.ctrl_y_shortcut = QShortcut("Ctrl+Y", self)
        self.ctrl_y_shortcut.activated.connect(self.redo_last_line)
        self.ctrl_shift_z_shortcut = QShortcut("Ctrl+Shift+Z", self)
        self.ctrl_shift_z_shortcut.activated.connect(self.redo_last_line)
        # ... wherever the keyboard is in the app: as window shortcuts they
        # fired only while the main window was the active one - after a touch
        # on a floating panel (🖌 Brush, 📚 Layers, the 🎨 picker, an effect's
        # panel) Ctrl+Z did nothing until ↶ was clicked. A text field keeps its
        # own Ctrl+Z while typing in it; a modal dialog still shuts them out.
        for sc in (self.ctrl_z_shortcut, self.ctrl_y_shortcut, self.ctrl_shift_z_shortcut):
            sc.setContext(Qt.ApplicationShortcut)
        
        # Toggle antialiasing shortcut
        self.ctrl_shift_a_shortcut = QShortcut("Ctrl+Shift+A", self)
        self.ctrl_shift_a_shortcut.activated.connect(lambda: self.toggle_line_antialiasing(not self.line_antialiasing))
        
        # Reset tool panels to the default right-side layout (works in fullscreen)
        self.ctrl_shift_r_shortcut = QShortcut("Ctrl+Shift+R", self)
        self.ctrl_shift_r_shortcut.activated.connect(self._reset_panel_layout)
        
        # 🎨 PEN PRESSURE: Test shortcut
        self.ctrl_shift_p_shortcut = QShortcut("Ctrl+Shift+P", self)
        self.ctrl_shift_p_shortcut.activated.connect(self.test_pen_pressure)
        
        # Zoom shortcuts
        self.ctrl_plus_shortcut = QShortcut("Ctrl++", self)
        self.ctrl_plus_shortcut.activated.connect(self.zoom_in)
        
        self.ctrl_minus_shortcut = QShortcut("Ctrl+-", self)
        self.ctrl_minus_shortcut.activated.connect(self.zoom_out)
        
        self.ctrl_0_shortcut = QShortcut("Ctrl+0", self)
        self.ctrl_0_shortcut.activated.connect(self.reset_zoom)

        self.ctrl_g_shortcut = QShortcut("Ctrl+G", self)
        self.ctrl_g_shortcut.activated.connect(self._go_to_image_or_page)

        # Paste image / file path from clipboard
        self.ctrl_v_shortcut = QShortcut("Ctrl+V", self)
        self.ctrl_v_shortcut.activated.connect(self.paste_from_clipboard)

        # Video playback shortcuts
        self.space_shortcut = QShortcut("Space", self)
        self.space_shortcut.activated.connect(self._video_shortcut_play_pause)

        self.m_shortcut = QShortcut("M", self)
        self.m_shortcut.activated.connect(self._video_shortcut_mute)

        self.left_shortcut = QShortcut("Left", self)
        self.left_shortcut.activated.connect(lambda: self._video_shortcut_seek(-5000))

        self.right_shortcut = QShortcut("Right", self)
        self.right_shortcut.activated.connect(lambda: self._video_shortcut_seek(5000))

        # ↑ / ↓ with a video or song open: the previous / next clip (← / →
        # seek within it then). Pictures: unused, as before.
        self.up_shortcut = QShortcut("Up", self)
        self.up_shortcut.activated.connect(lambda: self._clip_step(-1))
        self.down_shortcut = QShortcut("Down", self)
        self.down_shortcut.activated.connect(lambda: self._clip_step(1))

        # Delete current file (move to Recycle Bin)
        self.delete_shortcut = QShortcut("Delete", self)
        self.delete_shortcut.activated.connect(self.delete_current_file)

        # F8: the colour under the mouse, anywhere on screen (other programs
        # too), becomes the brush colour.
        self.screen_pick_shortcut = QShortcut("F8", self)
        self.screen_pick_shortcut.setContext(Qt.ApplicationShortcut)
        self.screen_pick_shortcut.activated.connect(self.pick_colour_under_mouse)

        # Colour snap eyedropper on / off - the same as clicking 💉
        self.i_shortcut = QShortcut("I", self)
        self.i_shortcut.activated.connect(self._shortcut_color_snap)
        # X: the pen colour and the second colour (the gradient's other end) swap
        self.x_shortcut = QShortcut("X", self)
        self.x_shortcut.activated.connect(self.swap_colors)

        # Brush size: [ smaller, ] bigger (held down it keeps going)
        self._size_shortcuts = []
        for key, sign in (("[", -1), ("]", 1)):
            sc = QShortcut(key, self)
            sc.activated.connect(lambda s=sign: self.step_brush_size(s))
            self._size_shortcuts.append(sc)

        # Brush mode: 1 Paint, 2 Blend, 3 Smudge, 4 History, 5 Pick blend, 6 Erase, 7 Smear, 8 Push,
        # 9 Noise, 0 Distort (🪭 Fan, the 11th, has no key: 1 is Paint's)
        self._mode_shortcuts = []
        # (🔪 Knife, second in the list, has no number: the keys stay as they were)
        for i, mode in enumerate([m for m in brushes.MODES if m != 'knife'][:10], 1):
            sc = QShortcut(str(i % 10), self)
            sc.activated.connect(lambda m=mode: self.set_brush_mode(m))
            self._mode_shortcuts.append(sc)

        # Slideshow on / off: the grid's ▶ in the grid, ⚡ auto-advance otherwise
        self.tab_shortcut = QShortcut("Tab", self)
        self.tab_shortcut.activated.connect(self.toggle_slideshow)

        # Thumbnail grid on / off - the same as clicking ▦
        self.g_shortcut = QShortcut("G", self)
        self.g_shortcut.activated.connect(lambda: self.grid_view_btn.toggle())

        # Finishing / trimming a polygon fill. Only enabled while one is being
        # placed, so Enter and Backspace keep their usual meaning otherwise.
        self._polygon_shortcuts = []
        for key, slot in (("Return", self.finish_polygon), ("Enter", self.finish_polygon),
                          ("Backspace", self.undo_polygon_corner)):
            sc = QShortcut(key, self)
            sc.activated.connect(slot)
            sc.setEnabled(False)
            self._polygon_shortcuts.append(sc)

        self.l_shortcut = QShortcut("L", self)
        self.l_shortcut.activated.connect(lambda: self.layers_btn.toggle())
        # 👁 H: the selected layer hidden / shown, as its eye in 📚 Layers
        self.h_shortcut = QShortcut("H", self)
        self.h_shortcut.activated.connect(self.toggle_active_layer_visible)
        # 👁 Shift+H: all layers hidden / the same ones shown again
        self.all_layers_shortcut = QShortcut("Shift+H", self)
        self.all_layers_shortcut.activated.connect(self.toggle_all_layers_visible)

        self.c_shortcut = QShortcut("C", self)
        self.c_shortcut.activated.connect(lambda: self.crop_btn.toggle())

        # ⬚ Select + transform on / off; Ctrl+A takes every mark on the layer
        self.v_shortcut = QShortcut("V", self)
        self.v_shortcut.activated.connect(lambda: self.select_tool_btn.toggle())
        # 🎭 Colour mask on / off
        self.w_shortcut = QShortcut("W", self)
        self.w_shortcut.activated.connect(lambda: self.mask_tool_btn.toggle())
        # the paint past the canvas's edges hidden / shown (see paint_canvas_mask)
        self.canvas_mask_shortcut = QShortcut("Ctrl+Shift+M", self)
        self.canvas_mask_shortcut.activated.connect(self.toggle_canvas_mask)
        self.ctrl_a_shortcut = QShortcut("Ctrl+A", self)
        self.ctrl_a_shortcut.activated.connect(self.select_all_marks)
        # 🖌 B picks up the brush, as a click on it does - the Brush panel with
        # it (pressed again while painting, nothing changes: no panel flashing)
        self.b_shortcut = QShortcut("B", self)
        self.b_shortcut.activated.connect(
            lambda: self.free_draw_tool_btn.isChecked() or self.free_draw_tool_btn.click())

        # Enter applies a crop; only enabled while a frame is on the picture.
        self._crop_shortcuts = []
        for key in ("Return", "Enter"):
            sc = QShortcut(key, self)
            sc.activated.connect(self.apply_crop)
            sc.setEnabled(False)
            self._crop_shortcuts.append(sc)
        # ... and a transform, while one is under way (never both at once:
        # the crop tool and ⬚ exclude each other).
        self._sel_shortcuts = []
        for key in ("Return", "Enter"):
            sc = QShortcut(key, self)
            sc.activated.connect(self.commit_selection)
            sc.setEnabled(False)
            self._sel_shortcuts.append(sc)

        print("Global shortcuts set up successfully")

    def emergency_exit_fullscreen(self):
        """Emergency exit from fullscreen or minimal mode"""
        fx_grid = self.__dict__.get('_fx_library')
        if fx_grid is not None and fx_grid.isVisible():      # the effect library: back to the picture
            fx_grid.escape()        # out of a framed look first, then out of the grid
            return
        print("EMERGENCY: Escape shortcut activated")
        if self._sel is not None or self._sel_lasso is not None:
            self._sel_lasso = None
            self.cancel_selection()
            self.image_label.update()
            self.status.showMessage("Transform cancelled")
            return
        if self.crop_mode:
            self.crop_btn.setChecked(False)
            self.status.showMessage("Crop cancelled")
            return
        if self._placing_polygon():
            label = "Polyline" if self.current_fill.get('shape') == 'polyline' else "Polygon"
            self.cancel_fill()
            self.status.showMessage(f"{label} cancelled")
            return
        if self._grid_visible():
            self.grid_view_btn.setChecked(False)
            return
        if self.is_fullscreen:
            self.force_exit_fullscreen()
        elif not self._ui_chrome_visible():
            print("EMERGENCY: Restoring UI from minimal mode")
            self.toggle_toolbar_visibility(True)  # Show UI
        elif (getattr(self, 'free_draw_mode', False)
                and not getattr(self, 'is_drawing_free_stroke', False)):
            # 🖌 Esc puts the brush down (a click on 🖌 shows / hides its panel now)
            self.free_draw_tool_btn.setChecked(False)
            self.status.showMessage("🖌 Brush put down — B or a click on 🖌 picks it up", 2500)

    def emergency_toggle_fullscreen(self):
        """Emergency toggle fullscreen"""
        print("EMERGENCY: F11 shortcut activated")
        if self.is_fullscreen:
            self.force_exit_fullscreen()
        else:
            self.toggle_fullscreen(True)

    def emergency_close(self):
        """Emergency close application"""
        print("EMERGENCY: Alt+F4 activated - closing application")
        self.close()

    def _setup_main_toolbar(self):
        toolbar = self.main_toolbar

        def add_spacer(width, tb=None):
            tb = tb or toolbar
            s = QWidget(); s.setFixedWidth(width); tb.addWidget(s)

        def add_section_divider(tb=None):
            """Visual group separator: small left pad + 1px vertical line + right pad."""
            tb = tb or toolbar
            add_spacer(6, tb)
            line = QFrame(); line.setFrameShape(QFrame.VLine); line.setFrameShadow(QFrame.Plain)
            line.setStyleSheet("color: #4a4d50; background-color: #4a4d50;")
            line.setFixedHeight(20); line.setFixedWidth(1)
            tb.addWidget(line)
            add_spacer(6, tb)

        # Expose for use by other helpers (slider toolbar, etc.)
        self._add_section_divider = add_section_divider

        # ── SECTION: File ──
        self.open_btn = open_btn = QToolButton(); open_btn.setText("📁"); open_btn.setToolTip("Open Folder"); open_btn.setFixedSize(24,24); open_btn.clicked.connect(self.choose_folder); open_btn.setContextMenuPolicy(Qt.CustomContextMenu); open_btn.customContextMenuRequested.connect(lambda _pos: self.show_recent_folders()); toolbar.addWidget(open_btn)
        self.recent_btn = recent_btn = QToolButton(); recent_btn.setText("📂"); recent_btn.setToolTip("Recent: the Ova projects saved or opened lately, then the folders opened lately, newest first - click one to open it again (Ctrl+Shift+O; also a right-click on 📁)"); recent_btn.setFixedSize(24,24); recent_btn.clicked.connect(self.show_recent_folders); toolbar.addWidget(recent_btn)
        add_spacer(2)
        self.add_mode_btn = QToolButton(); self.add_mode_btn.setText("➕"); self.add_mode_btn.setToolTip("Add mode: opening or dropping a folder or files adds them to the current list instead of replacing it\n(hold Ctrl while dropping or clicking 📁 to add just once)"); self.add_mode_btn.setCheckable(True); self.add_mode_btn.setFixedSize(24,24); self.add_mode_btn.toggled.connect(self.toggle_add_mode); toolbar.addWidget(self.add_mode_btn)
        add_spacer(2)
        self.delete_file_btn = QToolButton(); self.delete_file_btn.setText("🗑"); self.delete_file_btn.setToolTip("Move current file to Recycle Bin (Delete)"); self.delete_file_btn.setFixedSize(24,24); self.delete_file_btn.clicked.connect(self.delete_current_file); toolbar.addWidget(self.delete_file_btn)
        add_spacer(2)
        self.new_canvas_btn = QToolButton(); self.new_canvas_btn.setText("📝"); self.new_canvas_btn.setToolTip("New sketch: blank mid-grey canvas with the free-draw tool ready \u2014 save it with 💾. Right-click: its size (4K, A4, 8K, your own ...)"); self.new_canvas_btn.setFixedSize(24,24); self.new_canvas_btn.clicked.connect(self.new_draw_canvas); self.new_canvas_btn.setContextMenuPolicy(Qt.CustomContextMenu); self.new_canvas_btn.customContextMenuRequested.connect(lambda _p: self.show_canvas_size_menu()); toolbar.addWidget(self.new_canvas_btn)
        add_spacer(2)
        self.studio_btn = QToolButton(); self.studio_btn.setText("◧"); self.studio_btn.setToolTip("Studio: a blank grey canvas the size of the picture beside it, on the left, with the brush ready — paint what you see on the right. Stays on from picture to picture; 💾 saves both side by side"); self.studio_btn.setCheckable(True); self.studio_btn.setFixedSize(24,24); self.studio_btn.toggled.connect(self.toggle_studio_mode); toolbar.addWidget(self.studio_btn)
        # (right-click: going on with the canvas alone - viewer/reference.py)
        self.studio_btn.setContextMenuPolicy(Qt.CustomContextMenu)
        self.studio_btn.customContextMenuRequested.connect(lambda _p: self.studio_menu())
        add_spacer(2)
        self.reference_btn = QToolButton(); self.reference_btn.setText("Ref"); self.reference_btn.setToolTip("Reference panel: a picture to paint from in a floating window of its own, beside or over the canvas (a sketch keeps the whole window). Wheel zooms, drag moves, right-click or the eyedropper (I) takes a colour for the brush. Right-click here: another picture"); self.reference_btn.setCheckable(True); self.reference_btn.setFixedSize(24,24); self.reference_btn.toggled.connect(self.toggle_reference_panel); toolbar.addWidget(self.reference_btn)
        self.reference_btn.setContextMenuPolicy(Qt.CustomContextMenu)
        self.reference_btn.customContextMenuRequested.connect(lambda _p: self.open_reference_file())
        add_spacer(2)
        self.save_btn = save_btn = QToolButton(); save_btn.setText("💾"); save_btn.setToolTip("Save to Downloads: the view as shown (effects included), the picture / sketch with its painting or the painting alone at 1× / 2× / 4×, or 📚 each layer as its own PNG. In ◧ Studio also the painting, the picture or both side by side"); save_btn.setFixedSize(24,24); save_btn.clicked.connect(self._save_clicked); save_btn.setContextMenuPolicy(Qt.CustomContextMenu); save_btn.customContextMenuRequested.connect(lambda pos: self.show_save_menu(self.save_btn.mapToGlobal(pos))); toolbar.addWidget(save_btn)
        self.crop_btn = QToolButton(); self.crop_btn.setText("✂"); self.crop_btn.setFont(QFont("Segoe UI Symbol", 11)); self.crop_btn.setToolTip("Crop (C): drag a frame, then Enter or double-click — what is inside stays. Saved as a new picture in Downloads, the original is kept"); self.crop_btn.setCheckable(True); self.crop_btn.setFixedSize(24,24); self.crop_btn.toggled.connect(self.toggle_crop_tool); toolbar.addWidget(self.crop_btn)
        add_section_divider()

        # ── SECTION: Draw Tools ──
        self.line_tool_btn = QToolButton(); self.line_tool_btn.setText("📏"); self.line_tool_btn.setToolTip("Draw Vertical Lines"); self.line_tool_btn.setCheckable(True); self.line_tool_btn.setFixedSize(24,24); self.line_tool_btn.toggled.connect(self.toggle_line_drawing); toolbar.addWidget(self.line_tool_btn)
        add_spacer(2)
        self.hline_tool_btn = QToolButton(); self.hline_tool_btn.setText("━"); self.hline_tool_btn.setToolTip("Draw Horizontal Lines"); self.hline_tool_btn.setCheckable(True); self.hline_tool_btn.setFixedSize(24,24); self.hline_tool_btn.toggled.connect(self.toggle_hline_drawing); toolbar.addWidget(self.hline_tool_btn)
        add_spacer(2)
        self.free_line_tool_btn = QToolButton(); self.free_line_tool_btn.setText("╱"); self.free_line_tool_btn.setToolTip("Draw Free Lines (2 clicks per line)"); self.free_line_tool_btn.setCheckable(True); self.free_line_tool_btn.setFixedSize(24,24); self.free_line_tool_btn.toggled.connect(self.toggle_free_line_drawing); toolbar.addWidget(self.free_line_tool_btn)
        add_spacer(2)
        self.polyline_btn = QToolButton(); self.polyline_btn.setText("〽"); self.polyline_btn.setToolTip("Polyline: click to place corners joined by straight lines (like Polygon Fill, without the fill) — double-click or Enter to finish, click the first corner to close it; Backspace removes the last corner, Esc cancels"); self.polyline_btn.setCheckable(True); self.polyline_btn.setFixedSize(24,24); self.polyline_btn.toggled.connect(lambda c: self.toggle_fill_tool('polyline', c)); toolbar.addWidget(self.polyline_btn)
        add_spacer(2)
        self.lasso_fill_btn = QToolButton(); self.lasso_fill_btn.setText("⬟"); self.lasso_fill_btn.setToolTip("Lasso Fill: drag an outline, it fills with the current color on release"); self.lasso_fill_btn.setCheckable(True); self.lasso_fill_btn.setFixedSize(24,24); self.lasso_fill_btn.toggled.connect(lambda c: self.toggle_fill_tool('lasso', c)); toolbar.addWidget(self.lasso_fill_btn)
        add_spacer(2)
        self.polygon_fill_btn = QToolButton(); self.polygon_fill_btn.setText("\u2b21"); self.polygon_fill_btn.setToolTip("Polygon Fill: click to place corners joined by straight edges \u2014 double-click, Enter or click the first corner to fill; Backspace removes the last corner, Esc cancels"); self.polygon_fill_btn.setCheckable(True); self.polygon_fill_btn.setFixedSize(24,24); self.polygon_fill_btn.toggled.connect(lambda c: self.toggle_fill_tool('polygon', c)); toolbar.addWidget(self.polygon_fill_btn)
        add_spacer(2)
        self.rect_fill_btn = QToolButton(); self.rect_fill_btn.setText("■"); self.rect_fill_btn.setToolTip("Rectangle Fill: drag out a filled rectangle — hold Shift for a square"); self.rect_fill_btn.setCheckable(True); self.rect_fill_btn.setFixedSize(24,24); self.rect_fill_btn.toggled.connect(lambda c: self.toggle_fill_tool('rect', c)); toolbar.addWidget(self.rect_fill_btn)
        self.frame_fill_btn = QToolButton(); self.frame_fill_btn.setText("▣")
        self.frame_fill_btn.setToolTip("Frame: click for a frame of the set size, drag for any size - its size, line width (1 px up) and look (line / brush) in its panel; ⊞ fills the sheet with frames for thumbnails")
        self.frame_fill_btn.setCheckable(True); self.frame_fill_btn.setFixedSize(24, 24)
        self.frame_fill_btn.toggled.connect(lambda c: self.toggle_fill_tool('frame', c)); toolbar.addWidget(self.frame_fill_btn)
        add_spacer(2)
        self.ellipse_fill_btn = QToolButton(); self.ellipse_fill_btn.setText("●"); self.ellipse_fill_btn.setToolTip("Ellipse Fill: drag out a filled ellipse — hold Shift for a circle"); self.ellipse_fill_btn.setCheckable(True); self.ellipse_fill_btn.setFixedSize(24,24); self.ellipse_fill_btn.toggled.connect(lambda c: self.toggle_fill_tool('ellipse', c)); toolbar.addWidget(self.ellipse_fill_btn)
        add_spacer(2)
        self.gradient_fill_btn = QToolButton(); self.gradient_fill_btn.setText("🌈"); self.gradient_fill_btn.setToolTip("Gradient (🌈): drag from where it starts to where it ends - the pen colour fading out, or into a second colour (🖌 Brush panel: linear / radial, the second colour, and shapes filled with it). A mark like a shape: undo, move, sharp at any zoom; on a Multiply / Overlay layer it shades or lights what is under it"); self.gradient_fill_btn.setCheckable(True); self.gradient_fill_btn.setFixedSize(24,24); self.gradient_fill_btn.toggled.connect(lambda c: self.toggle_fill_tool('gradient', c)); toolbar.addWidget(self.gradient_fill_btn)
        add_spacer(2)
        self.triangle_fill_btn = QToolButton(); self.triangle_fill_btn.setText("\u25b2"); self.triangle_fill_btn.setToolTip("Triangle Fill: drag out a filled triangle \u2014 drag down for one pointing up, drag up for one pointing down; hold Shift for an equilateral one"); self.triangle_fill_btn.setCheckable(True); self.triangle_fill_btn.setFixedSize(24,24); self.triangle_fill_btn.toggled.connect(lambda c: self.toggle_fill_tool('triangle', c)); toolbar.addWidget(self.triangle_fill_btn)
        add_spacer(2)
        self.layers_btn = QToolButton(); self.layers_btn.setText("📚"); self.layers_btn.setToolTip("Layers (L): opacity and blend mode for what you have already drawn"); self.layers_btn.setCheckable(True); self.layers_btn.setFixedSize(24,24); self.layers_btn.toggled.connect(self.toggle_layer_window); toolbar.addWidget(self.layers_btn)
        self.snapshot_layer_btn = QToolButton(); self.snapshot_layer_btn.setText("📸"); self.snapshot_layer_btn.setToolTip("Snapshot to layer: what is on screen now (effects and marks too) onto a new layer, like 💾 saves it.\nOver a video / GIF: 🎞 the frame as a picture to paint on (paused, full size, opened after the video).\nRight-click: ⌇ only the picture's edges, on transparency (in ◧ Studio over the canvas)"); self.snapshot_layer_btn.setFixedSize(24,24); self.snapshot_layer_btn.clicked.connect(self._on_snapshot_clicked); toolbar.addWidget(self.snapshot_layer_btn)
        self.snapshot_layer_btn.setContextMenuPolicy(Qt.CustomContextMenu)
        self.snapshot_layer_btn.customContextMenuRequested.connect(self._snapshot_menu)
        # 🖌 The main brush (B): round, the knobs' size, showing the tip in
        # use. A click picks the brush up and opens the 🖌 Brush panel; a
        # click while it is in hand shows / hides the panel (it stays the
        # tool - another tool, Esc ... puts it down). See _main_brush_clicked.
        from random_image_viewer.widgets.scrub_knob import RoundToolButton
        self.free_draw_tool_btn = RoundToolButton("🖌", sticky=True)
        self.free_draw_tool_btn.setToolTip(
            "🖌 Brush (B): paint with the tip shown - click to pick it up and open the Brush panel "
            "(tip, mode, hairs ...); click again to show / hide the panel")
        self.free_draw_tool_btn.toggled.connect(self.toggle_free_draw)
        self.free_draw_tool_btn.clicked.connect(self._main_brush_clicked)
        toolbar.addWidget(self.free_draw_tool_btn)
        add_spacer(2)
        self.eraser_tool_btn = QToolButton(); self.eraser_tool_btn.setText("⌫"); self.eraser_tool_btn.setToolTip("Erase with the brush (6): the brush rubs out what is drawn on the selected layer - with its tip, size, pressure and opacity, never the picture. Click again for the mode it was in"); self.eraser_tool_btn.setCheckable(True); self.eraser_tool_btn.setFixedSize(24,24); self.eraser_tool_btn.toggled.connect(self.toggle_brush_erase); toolbar.addWidget(self.eraser_tool_btn)
        self.select_tool_btn = QToolButton(); self.select_tool_btn.setText("⬚"); self.select_tool_btn.setToolTip("Select + transform (V): draw a lasso round marks on the selected layer (or click one, Ctrl+A for all), then drag inside to move, a corner to scale, outside to turn (Shift: 15° steps). Enter or double-click applies, Esc cancels, Ctrl+Z undoes. Strokes stay sharp at any size"); self.select_tool_btn.setCheckable(True); self.select_tool_btn.setFixedSize(24,24); self.select_tool_btn.toggled.connect(self.toggle_select_tool); toolbar.addWidget(self.select_tool_btn)
        self.mask_tool_btn = QToolButton(); self.mask_tool_btn.setText("🎭")
        self.mask_tool_btn.setToolTip("Colour mask (W): click colours on the picture or a layer - with a threshold, "
                                      "grow / shrink and feather - then ⌫ Remove them, ✂ Cut or ⧉ Copy them to a "
                                      "layer of their own. For taking a background away")
        self.mask_tool_btn.setCheckable(True); self.mask_tool_btn.setFixedSize(24, 24)
        self.mask_tool_btn.toggled.connect(self.toggle_mask_tool); toolbar.addWidget(self.mask_tool_btn)
        # 🧴 Real paint: drying, paint load, the knife, mixing, the canvas - a panel
        # (a tube of paint: 🎨 was taken twice in DRAW already, the palette buttons)
        self.real_paint_btn = QToolButton(); self.real_paint_btn.setText("🧴")
        self.real_paint_btn.setToolTip("🧴 Real paint: paint that dries, a brush that runs out, "
                                       "🔪 the palette knife, a mixing palette and a real canvas "
                                       "under it all - a panel of switches to play with")
        self.real_paint_btn.setCheckable(True); self.real_paint_btn.setFixedSize(24, 24)
        self.real_paint_btn.toggled.connect(lambda on: self.toggle_real_paint_panel(on))
        toolbar.addWidget(self.real_paint_btn)
        add_spacer(2)
        # Matches the brush range: erasing a 400px stroke with a 30px eraser is hopeless.
        self.eraser_size_spin = QSpinBox(); self.eraser_size_spin.setRange(1,1000); self.eraser_size_spin.setValue(self.eraser_size); self.eraser_size_spin.setSuffix("px"); self.eraser_size_spin.setStyleSheet(self._SPIN_NO_ARROWS); self.eraser_size_spin.setAlignment(Qt.AlignCenter); self.eraser_size_spin.setFixedHeight(24); self.eraser_size_spin.setFixedWidth(58); self.eraser_size_spin.setToolTip("Eraser size (1-1000px)"); self.eraser_size_spin.valueChanged.connect(self.update_eraser_size); toolbar.addWidget(self.eraser_size_spin)
        add_spacer(2)
        self.undo_line_btn = QToolButton(); self.undo_line_btn.setText("↶"); self.undo_line_btn.setToolTip("Undo Last Line"); self.undo_line_btn.setFixedSize(24,24); self.undo_line_btn.clicked.connect(self.undo_last_line); toolbar.addWidget(self.undo_line_btn)
        self.redo_line_btn = QToolButton(); self.redo_line_btn.setText("↷"); self.redo_line_btn.setToolTip("Redo: put back what Undo took (Ctrl+Y / Ctrl+Shift+Z)"); self.redo_line_btn.setFixedSize(24,24); self.redo_line_btn.clicked.connect(self.redo_last_line); toolbar.addWidget(self.redo_line_btn)
        add_section_divider()

        # ── SECTION: Fixed Overlays ──
        self.crosshair_tool_btn = QToolButton()
        self.crosshair_tool_btn.setIcon(self._create_overlay_icon('crosshair'))
        self.crosshair_tool_btn.setToolTip("Crosshair: draw cross lines at image center")
        self.crosshair_tool_btn.setCheckable(True)
        self.crosshair_tool_btn.setFixedSize(24, 24)
        self.crosshair_tool_btn.toggled.connect(self.toggle_crosshair_overlay)
        toolbar.addWidget(self.crosshair_tool_btn)
        add_spacer(2)
        self.grid_tool_btn = QToolButton()
        self.grid_tool_btn.setIcon(self._create_overlay_icon('grid'))
        self.grid_tool_btn.setToolTip("▦ Grids on / off: on shows the grids and opens the palette to pick "
                                      "them (thirds, golden section and spiral, armature, dynamic symmetry "
                                      "... any number at once); off hides them and the palette - your "
                                      "picks are kept for next time.\n"
                                      "Right-click: grids off, ∴ dot grid and its spacing")
        self.grid_tool_btn.setCheckable(True)
        self.grid_tool_btn.setFixedSize(24, 24)
        self.grid_tool_btn.clicked.connect(self.toggle_grid_overlay)
        self.grid_tool_btn.setContextMenuPolicy(Qt.CustomContextMenu)
        self.grid_tool_btn.customContextMenuRequested.connect(
            lambda pos: self.show_grid_menu(self.grid_tool_btn.mapToGlobal(pos)))
        toolbar.addWidget(self.grid_tool_btn)
        self._sync_grid_button()        # lit: grids left on last time
        add_spacer(2)
        # ✛ the cross grid: small crosses over the sheet (see _paint_point_grid)
        self.cross_grid_btn = QToolButton()
        self.cross_grid_btn.setIcon(self._create_overlay_icon('crossgrid'))
        self.cross_grid_btn.setToolTip("✛ Cross grid: small thin crosses all over the canvas, a guide "
                                       "(not painted; saved and copied pictures have it while it shows).\n"
                                       "Right-click: density, cross size, colour")
        self.cross_grid_btn.setCheckable(True)
        self.cross_grid_btn.setFixedSize(24, 24)
        self.cross_grid_btn.setChecked(self.cross_grid)
        self.cross_grid_btn.toggled.connect(lambda on: self.set_cross_grid(on=on))
        self.cross_grid_btn.setContextMenuPolicy(Qt.CustomContextMenu)
        self.cross_grid_btn.customContextMenuRequested.connect(
            lambda pos: self.show_cross_grid_menu(self.cross_grid_btn.mapToGlobal(pos)))
        toolbar.addWidget(self.cross_grid_btn)
        add_section_divider()

        # ── SECTION: Line Style ──
        # Range goes well past line work: at 10px this was a pencil, and there
        # was no way to cover canvas with it. Pen pressure scales from the base
        # thickness (20-150%), so a big brush stays pressure-sensitive.
        # Brush size: a slider reads faster than a spinbox while painting, with
        # the exact value alongside it. The track is curved (see
        # _brush_slider_to_size) so the small line-work sizes are not squeezed
        # into the first few pixels of a 1-400 range.
        self.brush_size_widget = QWidget()
        _bs = QHBoxLayout(self.brush_size_widget)
        _bs.setContentsMargins(0, 0, 0, 0); _bs.setSpacing(4)
        self.line_thickness_slider = ClickableSlider(Qt.Horizontal)
        self.line_thickness_slider.setRange(0, 1000)  # fine steps: see _brush_slider_to_size
        self.line_thickness_slider.setValue(self._brush_size_to_slider(self.line_thickness))
        self.line_thickness_slider.setFixedWidth(84)
        self.line_thickness_slider.setFixedHeight(20)
        self.line_thickness_slider.setToolTip("Brush size (1-400px) — small for line work, large to block in areas")
        self.line_thickness_slider.valueChanged.connect(self._on_brush_slider_changed)
        self.line_thickness_slider.sliderReleased.connect(self._on_brush_slider_released)
        # (the slider is kept - the size's position on the curve, read and set
        # everywhere - but not shown: the ⟷ knob scrubs it, see _on_size_knob)
        self.line_thickness_slider.setParent(self.brush_size_widget)
        self.line_thickness_slider.hide()
        # ⟷ Scrub knobs, as HeavyPaint's: drag sideways on them. Size shows
        # the brush's outline at its real size under the panel meanwhile,
        # Jitter a sample stroke with that much colour jitter.
        from random_image_viewer.widgets.scrub_knob import ScrubKnob, JitterKnob, OpacityKnob, ScrubPreview
        self._size_knob = ScrubKnob("Size", 0, self._BRUSH_STEPS, rate=3.0, step=25)
        self._size_knob.value_source = lambda: self.line_thickness_slider.value()
        self._size_knob.setToolTip(
            "⟷ Brush size: drag sideways (Shift: finer), or the wheel - the brush's outline shows "
            "at its real size under the panel while you drag. [ and ] step it too")
        self._size_knob.scrubbed.connect(self._on_size_knob)
        _bs.addWidget(self._size_knob)
        # ◑ opacity of the next marks: the DRAW panel's slider's twin
        self._opacity_knob = OpacityKnob()
        self._opacity_knob.value_source = lambda: self.line_transparency * 100.0 / 255.0
        self._opacity_knob.colour_source = lambda: self.line_color
        self._opacity_knob.scrubbed.connect(self._on_opacity_knob)
        _bs.addWidget(self._opacity_knob)
        # every place that showed the size in the old label sets the knob's face
        self.line_thickness_label = self._size_knob
        self._size_knob.setText(f"{self.line_thickness}px")
        self._jitter_knob = JitterKnob()
        self._jitter_knob.value_source = self._jitter_amount
        self._jitter_knob.colour_source = lambda: self.line_color
        self._jitter_knob.on_source = lambda: self.brush_settings.get('jitter_on', True)
        self._jitter_knob.clicked.connect(self.toggle_colour_jitter)
        self._jitter_knob.started.connect(self._on_jitter_knob_start)
        self._jitter_knob.scrubbed.connect(self._on_jitter_knob)
        _bs.addWidget(self._jitter_knob)
        self._scrub_preview = ScrubPreview()
        toolbar.addWidget(self.brush_size_widget)
        self.brush_texture_btn = QToolButton(); self.brush_texture_btn.setText("🖌"); self.brush_texture_btn.setCheckable(True); self.brush_texture_btn.setFixedSize(24,24); self.brush_texture_btn.toggled.connect(self.toggle_brush_window); toolbar.addWidget(self.brush_texture_btn)
        # 🖍 the brush mode (Paint, Blend, Smudge ...): round, in PAINT by the brush
        self.brush_mode_btn = RoundToolButton("", checkable=False); self.brush_mode_btn.clicked.connect(self.cycle_brush_mode); toolbar.addWidget(self.brush_mode_btn)
        # held down (pen or mouse) or right-clicked: all the modes to pick from
        self.brush_mode_btn.hold_enabled = True
        self.brush_mode_btn.long_pressed.connect(self._show_mode_menu)
        # ◐ the brush blend (Normal, Multiply, Screen ...): round, by the mode -
        # click (or hold / right-click) for the list, the wheel steps through
        self.brush_blend_btn = RoundToolButton("", checkable=False)
        self.brush_blend_btn.clicked.connect(self._show_blend_menu)
        self.brush_blend_btn.hold_enabled = True
        self.brush_blend_btn.long_pressed.connect(self._show_blend_menu)
        self.brush_blend_btn.wheelEvent = self._blend_wheel
        toolbar.addWidget(self.brush_blend_btn)
        # 🎨 the brush colour, last in PAINT: a disc of it - click: the colour
        # picker under it (again: away)
        self.paint_color_btn = RoundToolButton("", checkable=False)
        self.paint_color_btn.colour_source = lambda: self.line_color
        self.paint_color_btn.setToolTip("Brush colour: click for the colour picker under it "
                                        "(again: put it away)")
        self.paint_color_btn.clicked.connect(
            lambda: self.choose_line_color(anchor=self.paint_color_btn))
        toolbar.addWidget(self.paint_color_btn)
        self._update_brush_button()
        self._update_brush_mode_button()
        add_spacer(4)
        trans_label = QLabel("T:")
        trans_label.setFixedWidth(12)
        trans_label.setStyleSheet("font-size: 9px; margin-right: 2px;")
        trans_label.setToolTip("Line Transparency")
        toolbar.addWidget(trans_label)
        # Opacity: jumps to where you click (a plain QSlider only paged
        # towards it, so 5 % or 95 % took a long drag on a 60 px track), with
        # the value shown alongside; wheel / arrow keys step by 5 %.
        self.line_opacity_widget = QWidget()
        _op = QHBoxLayout(self.line_opacity_widget)
        _op.setContentsMargins(0, 0, 0, 0); _op.setSpacing(4)
        self.line_transparency_slider = ClickableSlider(Qt.Horizontal)
        self.line_transparency_slider.setRange(0, 255)
        self.line_transparency_slider.setSingleStep(13)
        self.line_transparency_slider.setPageStep(26)
        self.line_transparency_slider.setValue(self.line_transparency)
        self.line_transparency_slider.setFixedWidth(84)
        self.line_transparency_slider.setFixedHeight(20)
        self.line_transparency_slider.setToolTip("Opacity of the next marks: click anywhere on the track to jump there")
        self.line_transparency_slider.valueChanged.connect(self.update_line_transparency)
        _op.addWidget(self.line_transparency_slider)
        self.line_opacity_label = QLabel(f"{round(self.line_transparency * 100 / 255)}%")
        self.line_opacity_label.setFixedWidth(38)
        self.line_opacity_label.setStyleSheet("font-size: 10px; color: #b8bcc0;")
        self.line_opacity_label.setToolTip("Opacity of the next marks")
        _op.addWidget(self.line_opacity_label)
        self.line_opacity_widget.setFixedHeight(24)
        toolbar.addWidget(self.line_opacity_widget)
        add_spacer(4)
        self.antialiasing_btn = QToolButton(); self.antialiasing_btn.setText("✨"); self.antialiasing_btn.setToolTip("Toggle Line Antialiasing (Smoother Lines)"); self.antialiasing_btn.setCheckable(True); self.antialiasing_btn.setChecked(self.line_antialiasing); self.antialiasing_btn.setFixedSize(24,24); self.antialiasing_btn.toggled.connect(self.toggle_line_antialiasing); toolbar.addWidget(self.antialiasing_btn)
        add_spacer(2)
        self.pen_pressure_btn = QToolButton(); self.pen_pressure_btn.setText("🎨"); self.pen_pressure_btn.setToolTip("Toggle Pen Pressure Sensitivity (varies line thickness)"); self.pen_pressure_btn.setCheckable(True); self.pen_pressure_btn.setChecked(True); self.pen_pressure_btn.setFixedSize(24,24); self.pen_pressure_btn.toggled.connect(self.toggle_pen_pressure); toolbar.addWidget(self.pen_pressure_btn)
        add_section_divider()

        # ── SECTION: Color ──
        self.line_color_btn = QToolButton(); self.line_color_btn.setText("🎨"); self.line_color_btn.setToolTip("Choose Line Color"); self.line_color_btn.setFixedSize(24,24); self.line_color_btn.clicked.connect(lambda: self.choose_line_color());  # (not connected straight: clicked's checked=False came in as anchor, and DRAW's 🎨 took PAINT's path - closing the box, or opening nothing) self.line_color_btn.setStyleSheet(f"QToolButton {{ background-color: {self.line_color.name()}; border:1px solid #666; }}"); toolbar.addWidget(self.line_color_btn)
        self.quick_color_btns = []
        for color_hex, color_name, emoji in [("#ffffff","White","⚪"),("#000000","Black","⚫"),("#808080","Grey","⚪")]:
            btn=QToolButton(); btn.setText(emoji); btn.setToolTip(f"Set Line Color to {color_name}"); btn.setFixedSize(18,24); btn.clicked.connect(lambda checked, c=color_hex: self.set_line_color(c)); btn.setStyleSheet("QToolButton { border:1px solid #444; margin:1px; }"); toolbar.addWidget(btn); self.quick_color_btns.append(btn)
        add_spacer(2)
        # 💉 Color Snap (eyedropper) — sample a color from the image as line color
        # 💉 Colour snap: a main tool too - round, the knobs' size, by the brush
        self.color_snap_btn = RoundToolButton("💉"); self.color_snap_btn.setToolTip("Color Snap (I): hover to preview (after ~350ms), click to pick (saves to palette →)"); self.color_snap_btn.toggled.connect(self.toggle_color_snap); toolbar.addWidget(self.color_snap_btn)
        # ✨ Auto-extract palette from current image
        self.palette_extract_btn = QToolButton(); self.palette_extract_btn.setText("✨"); self.palette_extract_btn.setToolTip("Auto-extract dominant colors from current image into palette"); self.palette_extract_btn.setFixedSize(24,24); self.palette_extract_btn.clicked.connect(self.extract_palette_from_image); toolbar.addWidget(self.palette_extract_btn)
        # 🧽 Clear palette
        self.palette_clear_btn = QToolButton(); self.palette_clear_btn.setText("🧽"); self.palette_clear_btn.setToolTip("Clear saved color palette"); self.palette_clear_btn.setFixedSize(24,24); self.palette_clear_btn.clicked.connect(self.clear_snapped_palette); toolbar.addWidget(self.palette_clear_btn)
        add_section_divider()

        # ── SECTION: Visibility ──
        self.clear_lines_btn = clear_lines_btn = QToolButton(); clear_lines_btn.setText("🗑"); clear_lines_btn.setToolTip("Clear All Lines"); clear_lines_btn.setFixedSize(24,24); clear_lines_btn.clicked.connect(lambda: self.clear_lines(keep=False)); toolbar.addWidget(clear_lines_btn)
        add_spacer(2)
        self.toggle_lines_btn = QToolButton(); self.toggle_lines_btn.setText("👁"); self.toggle_lines_btn.setToolTip("Hide guides (ruler lines, free lines, polylines) - what is painted stays"); self.toggle_lines_btn.setCheckable(True); self.toggle_lines_btn.setChecked(True); self.toggle_lines_btn.setFixedSize(24,24); self.toggle_lines_btn.toggled.connect(self.toggle_line_visibility); toolbar.addWidget(self.toggle_lines_btn)
        self.toggle_lines_btn.setToolTip(self._guides_tip())
        self.toggle_lines_btn.setContextMenuPolicy(Qt.CustomContextMenu)
        self.toggle_lines_btn.customContextMenuRequested.connect(self._guides_opacity_menu)
        add_spacer(2)
        self.toggle_image_btn = QToolButton(); self.toggle_image_btn.setText("🖼"); self.toggle_image_btn.setToolTip("Toggle Image Visibility (keep lines visible)"); self.toggle_image_btn.setCheckable(True); self.toggle_image_btn.setChecked(True); self.toggle_image_btn.setFixedSize(24,24); self.toggle_image_btn.toggled.connect(self.toggle_image_visibility); toolbar.addWidget(self.toggle_image_btn)
        add_section_divider()

        # ── SECTION: Effect Toggles ──
        try:
            import os as _os
            forced = _os.environ.get('OVA_DEEP')
            self.deep_layers = (forced == '1' if forced in ('0', '1') else
                                str(self._settings.value("deep_layers", False)).lower() in ("true", "1"))
        except Exception:
            self.deep_layers = False
        self._deep_to_card()
        try:
            self.studio_fx_canvas = str(self._settings.value("studio_fx_canvas", False)).lower() in ("true", "1")
        except Exception:
            self.studio_fx_canvas = False
        try:
            self.studio_fx_left = (str(self._settings.value("studio_fx_left", False)).lower() in ("true", "1")
                                   and not self.studio_fx_canvas)
        except Exception:
            self.studio_fx_left = False
        self.studio_fx_left_btn = QToolButton(); self.studio_fx_left_btn.setIcon(self._studio_fx_icon('left')); self.studio_fx_left_btn.setIconSize(QSize(20, 20))
        self.studio_fx_left_btn.setToolTip("◧ Studio: effects on the canvas INSTEAD - the picture through the effects (edges, values, colour groups ...) "
                                           "shown on the grey canvas as a study to start painting from; the picture on the right stays clean. "
                                           "📸✨ next to it makes the study a layer")
        self.studio_fx_left_btn.setCheckable(True); self.studio_fx_left_btn.setChecked(self.studio_fx_left); self.studio_fx_left_btn.setFixedSize(24,24)
        self.studio_fx_left_btn.toggled.connect(self.toggle_studio_fx_left); toolbar.addWidget(self.studio_fx_left_btn)
        self.studio_fx_bake_btn = QToolButton(); self.studio_fx_bake_btn.setIcon(self._studio_fx_icon('bake')); self.studio_fx_bake_btn.setIconSize(QSize(20, 20))
        self.studio_fx_bake_btn.setToolTip("📸✨ ◧ Studio: the picture through the effects now, full size, onto a new layer over the grey canvas - "
                                           "a reference to paint from (opacity, blend, hide in 📚; erase; Ctrl+Z)")
        self.studio_fx_bake_btn.setFixedSize(24,24); self.studio_fx_bake_btn.clicked.connect(self.bake_fx_to_canvas); toolbar.addWidget(self.studio_fx_bake_btn)
        self.studio_ref_clean = (str(self._settings.value("studio_ref_clean", False)).lower() in ("true", "1")
                                 and not self.studio_fx_canvas and not self.studio_fx_left)
        self.studio_ref_clean_btn = QToolButton(); self.studio_ref_clean_btn.setText("◧🔒")
        self.studio_ref_clean_btn.setToolTip(
            "◧🔒 Studio: keep the reference clean - the effects (values, edges, colour groups, LUT ...) and every "
            "layer's blend work on your canvas and painting only; the picture on the right is always shown as it is. "
            "For checking your painting against the model")
        self.studio_ref_clean_btn.setCheckable(True); self.studio_ref_clean_btn.setChecked(self.studio_ref_clean)
        self.studio_ref_clean_btn.setFixedSize(32, 24)
        self.studio_ref_clean_btn.toggled.connect(self.toggle_studio_ref_clean); toolbar.addWidget(self.studio_ref_clean_btn)
        self.studio_fx_btn = QToolButton(); self.studio_fx_btn.setIcon(self._studio_fx_icon()); self.studio_fx_btn.setIconSize(QSize(20, 20)); self.studio_fx_btn.setToolTip("◧ Studio: effects on the grey canvas too. Off (default): the effects change only the picture on the right; the canvas and what you paint on it stay as they are"); self.studio_fx_btn.setCheckable(True); self.studio_fx_btn.setChecked(self.studio_fx_canvas); self.studio_fx_btn.setFixedSize(24,24); self.studio_fx_btn.toggled.connect(self.toggle_studio_fx_canvas); toolbar.addWidget(self.studio_fx_btn)
        self.grayscale_toggle_btn = QToolButton(); self.grayscale_toggle_btn.setText("🌑"); self.grayscale_toggle_btn.setToolTip("Toggle Grayscale On/Off"); self.grayscale_toggle_btn.setCheckable(True); self.grayscale_toggle_btn.setFixedSize(24,24); self.grayscale_toggle_btn.toggled.connect(self.toggle_grayscale); toolbar.addWidget(self.grayscale_toggle_btn)
        add_spacer(2)
        self.contrast_toggle_btn = QToolButton(); self.contrast_toggle_btn.setText("🔆"); self.contrast_toggle_btn.setToolTip("Toggle Enhanced Contrast On/Off"); self.contrast_toggle_btn.setCheckable(True); self.contrast_toggle_btn.setFixedSize(24,24); self.contrast_toggle_btn.toggled.connect(self.toggle_contrast); toolbar.addWidget(self.contrast_toggle_btn)
        add_spacer(2)
        self.gamma_toggle_btn = QToolButton(); self.gamma_toggle_btn.setText("💡"); self.gamma_toggle_btn.setToolTip("Toggle Enhanced Brightness On/Off"); self.gamma_toggle_btn.setCheckable(True); self.gamma_toggle_btn.setFixedSize(24,24); self.gamma_toggle_btn.toggled.connect(self.toggle_gamma); toolbar.addWidget(self.gamma_toggle_btn)
        add_spacer(2)
        self.lut_toggle_btn = QToolButton(); self.lut_toggle_btn.setText("🎞"); self.lut_toggle_btn.setToolTip("Toggle LUT On/Off (preserves selection)"); self.lut_toggle_btn.setCheckable(True); self.lut_toggle_btn.setFixedSize(24,24); self.lut_toggle_btn.toggled.connect(self.toggle_lut_enabled); self.lut_toggle_btn.setChecked(False); toolbar.addWidget(self.lut_toggle_btn)
        add_spacer(2)
        # Each effect keeps a single icon here and hosts its settings (including
        # an Opacity slider) in its own floating panel, like Curves 📈.
        self.value_filter_btn = QToolButton(); self.value_filter_btn.setText("\u25d1"); self.value_filter_btn.setToolTip("Values: the picture in N grey values (true values to match the palette's \u25d0 Values, or quick luma bands), numbers optional \u2014 click to turn it on and open its settings panel"); self.value_filter_btn.setCheckable(True); self.value_filter_btn.setFixedSize(24,24); self.value_filter_btn.toggled.connect(lambda c: self._toggle_effect_window('value_filter', c)); toolbar.addWidget(self.value_filter_btn)
        add_spacer(2)
        self.color_groups_btn = QToolButton(); self.color_groups_btn.setText("\U0001f3a8"); self.color_groups_btn.setToolTip("Color Groups: reduce the image to N flat colors \u2014 click to turn it on and open its settings panel"); self.color_groups_btn.setCheckable(True); self.color_groups_btn.setFixedSize(24,24); self.color_groups_btn.toggled.connect(lambda c: self._toggle_effect_window('color_groups', c)); toolbar.addWidget(self.color_groups_btn)
        add_spacer(2)
        self.object_groups_btn = QToolButton(); self.object_groups_btn.setText("\U0001f9e9"); self.object_groups_btn.setToolTip("Object Groups: cryptomatte-style per-object flattening \u2014 click to turn it on and open its settings panel"); self.object_groups_btn.setCheckable(True); self.object_groups_btn.setFixedSize(24,24); self.object_groups_btn.toggled.connect(lambda c: self._toggle_effect_window('object_groups', c)); toolbar.addWidget(self.object_groups_btn)
        add_spacer(2)
        self.edge_detection_btn = QToolButton(); self.edge_detection_btn.setText("\U0001f4d0"); self.edge_detection_btn.setToolTip("Edge Detection: reveal plane changes \u2014 click to turn it on and open its settings panel"); self.edge_detection_btn.setCheckable(True); self.edge_detection_btn.setFixedSize(24,24); self.edge_detection_btn.toggled.connect(lambda c: self._toggle_effect_window('edge_detection', c)); toolbar.addWidget(self.edge_detection_btn)
        add_spacer(2)
        self.form_lines_btn = QToolButton(); self.form_lines_btn.setText("\u3030\ufe0f"); self.form_lines_btn.setToolTip("Form Lines: cross-contour lines that follow the form \u2014 click to turn it on and open its settings panel"); self.form_lines_btn.setCheckable(True); self.form_lines_btn.setFixedSize(24,24); self.form_lines_btn.toggled.connect(lambda c: self._toggle_effect_window('form_lines', c)); toolbar.addWidget(self.form_lines_btn)
        add_spacer(2)
        self.iris_btn = QToolButton(); self.iris_btn.setText("\U0001f99a"); self.iris_btn.setToolTip("Iridescence: the colours shift round the hue wheel - by tone and by the form's turn, like oil on water - values kept — click to turn it on and open its settings panel"); self.iris_btn.setCheckable(True); self.iris_btn.setFixedSize(24,24); self.iris_btn.toggled.connect(lambda c: self._toggle_effect_window('iris', c)); toolbar.addWidget(self.iris_btn)
        add_spacer(2)
        self.toon_btn = QToolButton(); self.toon_btn.setText("\U0001f36d"); self.toon_btn.setToolTip("Color Rules: every colour family gets its own replacement colour, the same in every value - dull to saturated, greys to hues, families pushed apart for contrast - values kept, optional toon look — click to turn it on and open its settings panel"); self.toon_btn.setCheckable(True); self.toon_btn.setFixedSize(24,24); self.toon_btn.toggled.connect(lambda c: self._toggle_effect_window('toon', c)); toolbar.addWidget(self.toon_btn)
        self.grain_btn = QToolButton(); self.grain_btn.setText("\U0001f39e"); self.grain_btn.setToolTip("Noise: grain over the whole picture - film grain, even noise, specks or soft clouds, grey or coloured (moving on videos and GIFs). For noise in chosen areas only: the brush's \U0001f32b Noise mode, with a shape tool or the brush — click to turn it on and open its settings panel"); self.grain_btn.setCheckable(True); self.grain_btn.setFixedSize(24,24); self.grain_btn.toggled.connect(lambda c: self._toggle_effect_window('grain', c)); toolbar.addWidget(self.grain_btn)
        add_spacer(2)
        # Curves (classical RGB levels): opens a dedicated floating panel
        self.curves_btn = QToolButton(); self.curves_btn.setText("📈"); self.curves_btn.setToolTip("Curves (RGB levels): open panel with Black/White/Midtone per channel"); self.curves_btn.setCheckable(True); self.curves_btn.setFixedSize(24,24); self.curves_btn.toggled.connect(self._toggle_curves_window); toolbar.addWidget(self.curves_btn)
        # The effect library: the picture through every look, to pick one by eye
        self.fx_library_btn = QToolButton(); self.fx_library_btn.setText("\u25a6"); self.fx_library_btn.setToolTip("Effect library: the picture through ready-made looks (tone, value and colour studies, lines, stylised) and your own, as small previews - click one to use it, save the effects you have set as a look of your own"); self.fx_library_btn.setCheckable(True); self.fx_library_btn.setFixedSize(24,24); self.fx_library_btn.toggled.connect(self.toggle_effect_library); toolbar.addWidget(self.fx_library_btn)
        add_section_divider()

        # ── SECTION: Navigation & Timer ──
        self.prev_btn = prev_btn = QToolButton(); prev_btn.setText("⬅"); prev_btn.setToolTip("Previous Image (Go Back in History)"); prev_btn.setFixedSize(24,24); prev_btn.clicked.connect(self.show_previous_image); toolbar.addWidget(prev_btn)
        add_spacer(2)
        self.next_btn = next_btn = QToolButton(); next_btn.setText("🎲"); next_btn.setToolTip("Show Next Image"); next_btn.setFixedSize(24,24); next_btn.clicked.connect(self._manual_next_image); toolbar.addWidget(next_btn)
        add_spacer(2)
        self.sort_order_button = QToolButton(); self.sort_order_button.setCheckable(True); self.sort_order_button.setChecked(False); self.sort_order_button.setText("🔀"); self.sort_order_button.setToolTip("Toggle Random/Alphabetical Order"); self.sort_order_button.setFixedSize(24,24); self.sort_order_button.toggled.connect(self.toggle_sort_order); toolbar.addWidget(self.sort_order_button)
        add_spacer(2)
        # File Types palette: per-extension checkboxes that filter what you browse
        self.type_filter_btn = QToolButton(); self.type_filter_btn.setText("🗂"); self.type_filter_btn.setToolTip("File Types: show only the file types you check (e.g. only MP4 or GIF)"); self.type_filter_btn.setCheckable(True); self.type_filter_btn.setFixedSize(24,24); self.type_filter_btn.toggled.connect(self._toggle_type_filter_window); toolbar.addWidget(self.type_filter_btn)
        add_spacer(2)
        # Named symbol font: Segoe UI has no ▦ and a fallback scan is slow.
        self.grid_view_btn = QToolButton(); self.grid_view_btn.setText("▦"); self.grid_view_btn.setFont(QFont("Segoe UI Symbol", 11)); self.grid_view_btn.setToolTip("Thumbnail grid of the whole folder (G)"); self.grid_view_btn.setCheckable(True); self.grid_view_btn.setFixedSize(24,24); self.grid_view_btn.toggled.connect(self.toggle_grid_view); toolbar.addWidget(self.grid_view_btn)
        add_spacer(2)
        self.timer_button = QToolButton(); self.timer_button.setCheckable(True); self.timer_button.setText("⚡"); self.timer_button.setToolTip("Toggle Auto Advance"); self.timer_button.setFixedSize(24,24); self.timer_button.toggled.connect(self.toggle_timer); toolbar.addWidget(self.timer_button)
        add_spacer(2)
        # Arrows hidden by stylesheet: Qt's Windows 11 style draws them side by
        # side and they ate the whole box (NoButtons blanks the text instead).
        # Wheel, Up/Down keys and typing still work.
        self.timer_spin = QSpinBox(); self.timer_spin.setRange(1,3600); self.timer_spin.setValue(self.timer_interval); self.timer_spin.setSuffix(" s"); self.timer_spin.setStyleSheet(self._SPIN_NO_ARROWS); self.timer_spin.setAlignment(Qt.AlignCenter); self.timer_spin.setFixedHeight(24); self.timer_spin.setFixedWidth(52); self.timer_spin.setToolTip("Slideshow interval (1-3600 s) — type, scroll or use ↑/↓"); self.timer_spin.valueChanged.connect(self.update_timer_interval)
        # The fps box takes the seconds box's place while the unit is fps.
        self.fps_spin = FpsSpinBox(); self.fps_spin.setValue(24); self.fps_spin.setStyleSheet(self._SPIN_NO_ARROWS); self.fps_spin.setAlignment(Qt.AlignCenter); self.fps_spin.setFixedHeight(24); self.fps_spin.setFixedWidth(60); self.fps_spin.setToolTip("Film playback speed (1-60 fps) — scroll or ↑/↓ for 12, 15, 24, 25, 30 …, or type any value"); self.fps_spin.valueChanged.connect(self._on_fps_changed); self.fps_spin.hide()
        self.timer_spin_box = QWidget(); _spin_row = QHBoxLayout(self.timer_spin_box); _spin_row.setContentsMargins(0, 0, 0, 0); _spin_row.setSpacing(0); _spin_row.addWidget(self.timer_spin); _spin_row.addWidget(self.fps_spin); toolbar.addWidget(self.timer_spin_box)
        add_spacer(2)
        self.timer_unit_btn = QToolButton(); self.timer_unit_btn.setCheckable(True); self.timer_unit_btn.setText("s"); self.timer_unit_btn.setToolTip("Slideshow unit: seconds per picture. Click for fps — plays the folder's pictures in alphabetical order as a film"); self.timer_unit_btn.setFixedSize(28,24); self.timer_unit_btn.toggled.connect(self.toggle_fps_mode); toolbar.addWidget(self.timer_unit_btn)
        add_spacer(2)
        self.circle_timer = CircularCountdown(self.timer_spin.value()); self.circle_timer.set_parent_viewer(self); toolbar.addWidget(self.circle_timer)
        # ⏳ the slideshow's time as a 1 px yellow line along the status bar
        self.slideshow_line_btn = QToolButton(); self.slideshow_line_btn.setText("⏳"); self.slideshow_line_btn.setCheckable(True); self.slideshow_line_btn.setChecked(self._settings.value("slideshow_line", True, type=bool)); self.slideshow_line_btn.setFixedSize(24,24)
        self.slideshow_line_btn.setToolTip("Time line: while the slideshow runs, a 1 px line along the status bar fills up "
                                           "over each interval - time a gesture drawing by it with every panel closed")
        self.slideshow_line_btn.toggled.connect(self.toggle_slideshow_line); toolbar.addWidget(self.slideshow_line_btn)
        add_spacer(2)
        # Autoplay next: when a video / animated GIF ends, move to the next item
        self.autoplay_next_btn = QToolButton(); self.autoplay_next_btn.setText("⏭"); self.autoplay_next_btn.setToolTip("Autoplay next: when a video or animated GIF finishes, advance to the next item"); self.autoplay_next_btn.setCheckable(True); self.autoplay_next_btn.setChecked(self.autoplay_next_enabled); self.autoplay_next_btn.setFixedSize(24,24); self.autoplay_next_btn.toggled.connect(self.toggle_autoplay_next); toolbar.addWidget(self.autoplay_next_btn)
        add_spacer(2)
        self.loop_btn = QToolButton(); self.loop_btn.setText("\U0001f501"); self.loop_btn.setToolTip("Loop: when this video or animated GIF ends, play it again from the start"); self.loop_btn.setCheckable(True); self.loop_btn.setChecked(self.loop_media_enabled); self.loop_btn.setFixedSize(24,24); self.loop_btn.toggled.connect(self.toggle_loop_media); toolbar.addWidget(self.loop_btn)
        add_section_divider()

        # ── PDF page navigation (hidden until a PDF is loaded) ──
        self._pdf_nav_widget = QWidget()
        pdf_nav_layout = QHBoxLayout(self._pdf_nav_widget)
        pdf_nav_layout.setContentsMargins(0, 0, 0, 0)
        pdf_nav_layout.setSpacing(4)

        pdf_label = QLabel("Page")
        pdf_label.setFixedHeight(24)
        pdf_label.setStyleSheet("font-size: 11px;")
        pdf_nav_layout.addWidget(pdf_label)

        self._pdf_page_spin = QSpinBox()
        self._pdf_page_spin.setRange(1, 1)
        self._pdf_page_spin.setFixedHeight(24)
        self._pdf_page_spin.setFixedWidth(70)
        self._pdf_page_spin.setToolTip("Jump to PDF page")
        self._pdf_page_spin.setKeyboardTracking(False)  # only fire on Enter / arrows
        self._pdf_page_spin.valueChanged.connect(self._on_pdf_page_spin_changed)
        pdf_nav_layout.addWidget(self._pdf_page_spin)

        self._pdf_total_label = QLabel("/ ?")
        self._pdf_total_label.setFixedHeight(24)
        self._pdf_total_label.setStyleSheet("font-size: 11px;")
        pdf_nav_layout.addWidget(self._pdf_total_label)

        # Range label, e.g. "  [4-5]" — visible only in 2/3-page spread mode
        self._pdf_range_label = QLabel("")
        self._pdf_range_label.setFixedHeight(24)
        self._pdf_range_label.setStyleSheet(
            "font-size: 11px; color: #aaaaaa;")
        self._pdf_range_label.hide()
        pdf_nav_layout.addWidget(self._pdf_range_label)

        # 📖 Spread mode dropdown: Single / 2-Page / 3-Page
        from PySide6.QtWidgets import QMenu
        from PySide6.QtGui import QAction
        self._pdf_spread_btn = QToolButton()
        self._pdf_spread_btn.setText("📖")
        self._pdf_spread_btn.setToolTip(
            "View: single page, 2-page or 3-page book spread")
        self._pdf_spread_btn.setFixedSize(24, 24)
        self._pdf_spread_btn.setPopupMode(QToolButton.InstantPopup)
        spread_menu = QMenu(self._pdf_spread_btn)
        self._pdf_spread_actions = {}
        for mode_key, label in (("single", "\U0001F4C4  Single Page"),
                                ("2page", "\U0001F4D6  2-Page Spread"),
                                ("3page", "\U0001F4DA  3-Page Spread")):
            act = QAction(label, self)
            act.setCheckable(True)
            act.setChecked(self._pdf_spread_mode == mode_key)
            act.triggered.connect(
                lambda _checked=False, m=mode_key: self.set_pdf_spread_mode(m))
            spread_menu.addAction(act)
            self._pdf_spread_actions[mode_key] = act
        self._pdf_spread_btn.setMenu(spread_menu)
        pdf_nav_layout.addWidget(self._pdf_spread_btn)

        self._pdf_nav_widget.hide()
        toolbar.addWidget(self._pdf_nav_widget)

        # ── Video playback controls (hidden until a video is loaded) ──
        self._video_controls_widget = QWidget()
        vc_layout = QHBoxLayout(self._video_controls_widget)
        vc_layout.setContentsMargins(0, 0, 0, 0)
        vc_layout.setSpacing(4)

        self._video_play_btn = QToolButton()
        self._video_play_btn.setText("▶")
        self._video_play_btn.setToolTip("Play / Pause")
        self._video_play_btn.setFixedSize(24, 24)
        self._video_play_btn.clicked.connect(lambda: self.image_label.video_toggle_play_pause())
        vc_layout.addWidget(self._video_play_btn)

        self._video_time_label = QLabel("0:00")
        self._video_time_label.setFixedHeight(24)
        self._video_time_label.setStyleSheet("font-size: 11px; min-width: 36px;")
        vc_layout.addWidget(self._video_time_label)

        self._video_seek_slider = SeekSlider(Qt.Horizontal)
        self._video_seek_slider.setRange(0, 0)
        self._video_seek_slider.setFixedHeight(20)
        self._video_seek_slider.setMinimumWidth(100)
        self._video_seek_slider.sliderMoved.connect(self._on_video_seek_slider_moved)
        vc_layout.addWidget(self._video_seek_slider)

        self._video_total_label = QLabel("0:00")
        self._video_total_label.setFixedHeight(24)
        self._video_total_label.setStyleSheet("font-size: 11px; min-width: 36px;")
        vc_layout.addWidget(self._video_total_label)

        self._video_mute_btn = QToolButton()
        self._video_mute_btn.setText("🔇" if self._video_muted else "🔊")
        self._video_mute_btn.setToolTip("Unmute" if self._video_muted else "Mute")
        self._video_mute_btn.setFixedSize(24, 24)
        self._video_mute_btn.clicked.connect(self._toggle_video_mute)
        vc_layout.addWidget(self._video_mute_btn)

        self._video_volume_slider = QSlider(Qt.Horizontal)
        self._video_volume_slider.setRange(0, 100)
        self._video_volume_slider.setValue(self._video_volume)
        self._video_volume_slider.setFixedHeight(20)
        self._video_volume_slider.setFixedWidth(60)
        self._video_volume_slider.setToolTip("Volume")
        self._video_volume_slider.valueChanged.connect(self._on_video_volume_changed)
        vc_layout.addWidget(self._video_volume_slider)

        # Dub audio toggle: use a sibling audio file as the soundtrack
        self._dub_audio_btn = QToolButton()
        self._dub_audio_btn.setText("\U0001f3b5")
        self._dub_audio_btn.setToolTip(
            "Dub audio: play a sibling audio file with the same name "
            "(clip.mp4 \u2192 clip.mp3) instead of the video's own track")
        self._dub_audio_btn.setCheckable(True)
        self._dub_audio_btn.setChecked(self.dub_audio_enabled)
        self._dub_audio_btn.setFixedSize(24, 24)
        self._dub_audio_btn.toggled.connect(self.toggle_dub_audio)
        vc_layout.addWidget(self._dub_audio_btn)

        self._video_controls_widget.hide()
        toolbar.addWidget(self._video_controls_widget)

    def _setup_enhancement_controls(self):
        """Setup the enhancement controls - put them on main toolbar initially"""
        # Add a separator before enhancement controls for easy identification
        self.enhancement_separator = self.main_toolbar.addSeparator()
        
        # Create enhancement controls on the main toolbar initially
        self._create_enhancement_widgets_on_toolbar(self.main_toolbar)

        # Divider between enhancements/LUT and transform/view actions
        self._add_section_divider_to(self.main_toolbar)

        # Add action buttons to the main toolbar initially
        self._add_action_buttons_to_toolbar(self.main_toolbar)

        # Divider before History checkbox
        self._add_section_divider_to(self.main_toolbar)

        # History checkbox on main toolbar
        self.show_history_checkbox = QCheckBox("History")
        self.show_history_checkbox.setChecked(False)
        self.show_history_checkbox.setFixedHeight(24)
        self.show_history_checkbox.stateChanged.connect(self.toggle_history_panel)
        self.main_toolbar.addWidget(self.show_history_checkbox)

        # Add stretch to push everything to the left
        spacer_stretch = QWidget()
        spacer_stretch.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.main_toolbar.addWidget(spacer_stretch)

    # -- the new look's pill: File / Paint / Draw / Effects / View -----------

    _mode_pill = None
    _pill_hidden = frozenset()      # keys of the panels put away from the pill

    def _update_toolbar_layout(self, width):
        """Move sliders between main toolbar and second row based on window width"""
        # Floating-panel UI replaces the two-row responsive toolbar entirely.
        if getattr(self, '_using_floating_panels', False):
            return
        should_use_two_rows = width < self.width_threshold
        
        # Only switch if the mode actually needs to change
        if should_use_two_rows == self.two_row_mode:
            return
        
        if should_use_two_rows and not self.two_row_mode:
            print(f"Switching to two-row mode at width {width}")
            
            # Store current slider values and history checkbox state
            gray_val = getattr(self, 'grayscale_slider', None)
            gray_val = gray_val.value() if gray_val else self.grayscale_value
            contrast_val = getattr(self, 'contrast_slider', None)
            contrast_val = contrast_val.value() if contrast_val else self.contrast_value
            gamma_val = getattr(self, 'gamma_slider', None)
            gamma_val = gamma_val.value() if gamma_val else self.gamma_value
            history_checked = getattr(self, 'show_history_checkbox', None)
            history_checked = history_checked.isChecked() if history_checked else False
            
            # Store LUT settings before recreating controls
            lut_strength_val = getattr(self, 'lut_strength_slider', None)
            lut_strength_val = lut_strength_val.value() if lut_strength_val else self.lut_strength
            current_lut_selection = getattr(self, 'lut_combo', None)
            current_lut_selection = current_lut_selection.currentText() if current_lut_selection else "None"
            
            # Find and remove enhancement widgets AND action buttons from main toolbar
            actions_to_remove = []
            found_separator = False
            
            for action in self.main_toolbar.actions():
                if hasattr(self, 'enhancement_separator') and action == self.enhancement_separator:
                    found_separator = True
                    actions_to_remove.append(action)
                elif found_separator:
                    actions_to_remove.append(action)
            
            # Remove the actions
            for action in actions_to_remove:
                self.main_toolbar.removeAction(action)
            
            # Clear and setup slider toolbar with both sliders and action buttons
            self.slider_toolbar.clear()
            self._create_enhancement_widgets_on_toolbar(self.slider_toolbar)
            
            # Section divider between LUT/reset and transform/view groups
            self._add_section_divider_to(self.slider_toolbar)
            
            # Add action buttons to second toolbar
            self._add_action_buttons_to_toolbar(self.slider_toolbar)
            
            # Restore slider values
            if hasattr(self, 'grayscale_slider'):
                self.grayscale_slider.setValue(gray_val)
                self.contrast_slider.setValue(contrast_val)
                self.gamma_slider.setValue(gamma_val)
            if hasattr(self, 'lut_strength_slider'):
                self.lut_strength_slider.setValue(lut_strength_val)
            
            # Restore LUT selection after recreating combo box
            if hasattr(self, 'lut_combo'):
                # Always populate the combo box if we have a folder selected
                if self.lut_folder and self.lut_files:
                    self.update_lut_combo()
                    # Then restore the selection if there was one
                    if current_lut_selection != "None":
                        index = self.lut_combo.findText(current_lut_selection)
                        if index >= 0:
                            self.lut_combo.setCurrentIndex(index)
            
            # Add History checkbox to slider toolbar
            self._add_section_divider_to(self.slider_toolbar)
            
            self.show_history_checkbox = QCheckBox("History")
            self.show_history_checkbox.setChecked(history_checked)
            self.show_history_checkbox.setFixedHeight(24)
            self.show_history_checkbox.stateChanged.connect(self.toggle_history_panel)
            self.slider_toolbar.addWidget(self.show_history_checkbox)
            
            # Show second toolbar and update mode
            self.slider_toolbar.show()
            self.two_row_mode = True
            print("DEBUG: Second toolbar should now be visible")
            print(f"DEBUG: Slider toolbar visible: {self.slider_toolbar.isVisible()}")
            print(f"DEBUG: Slider toolbar widget count: {len([self.slider_toolbar.widgetForAction(a) for a in self.slider_toolbar.actions() if self.slider_toolbar.widgetForAction(a)])}")
            
            # Force update the UI
            self.slider_toolbar.update()
            self.repaint()
            
        elif not should_use_two_rows and self.two_row_mode:
            print(f"Switching to single-row mode at width {width}")
            
            # Store current values
            gray_val = getattr(self, 'grayscale_slider', None)
            gray_val = gray_val.value() if gray_val else self.grayscale_value
            contrast_val = getattr(self, 'contrast_slider', None)
            contrast_val = contrast_val.value() if contrast_val else self.contrast_value
            gamma_val = getattr(self, 'gamma_slider', None)
            gamma_val = gamma_val.value() if gamma_val else self.gamma_value
            history_checked = getattr(self, 'show_history_checkbox', None)
            history_checked = history_checked.isChecked() if history_checked else False
            
            # Store LUT settings before recreating controls
            lut_strength_val = getattr(self, 'lut_strength_slider', None)
            lut_strength_val = lut_strength_val.value() if lut_strength_val else self.lut_strength
            current_lut_selection = getattr(self, 'lut_combo', None)
            current_lut_selection = current_lut_selection.currentText() if current_lut_selection else "None"
            
            # Clear and hide slider toolbar
            self.slider_toolbar.clear()
            self.slider_toolbar.hide()
            
            # Re-add enhancement separator to main toolbar
            self.enhancement_separator = self.main_toolbar.addSeparator()
            
            # Add enhancement controls back to main toolbar
            self._create_enhancement_widgets_on_toolbar(self.main_toolbar)
            
            # Divider between enhancements/LUT and transform/view actions
            self._add_section_divider_to(self.main_toolbar)
            
            # Add action buttons back to main toolbar
            self._add_action_buttons_to_toolbar(self.main_toolbar)
            
            # Restore values
            if hasattr(self, 'grayscale_slider'):
                self.grayscale_slider.setValue(gray_val)
                self.contrast_slider.setValue(contrast_val)
                self.gamma_slider.setValue(gamma_val)
            
            # Restore LUT settings
            if hasattr(self, 'lut_strength_slider'):
                self.lut_strength_slider.setValue(lut_strength_val)
            
            # Restore LUT folder and selection
            if hasattr(self, 'lut_combo') and self.lut_folder:
                self.update_lut_combo()  # Repopulate combo box with current folder
                # Find and restore the previous selection
                combo_index = self.lut_combo.findText(current_lut_selection)
                if combo_index >= 0:
                    self.lut_combo.setCurrentIndex(combo_index)
                    # Ensure LUT is applied if one was selected
                    if current_lut_selection != "None":
                        self.apply_selected_lut(current_lut_selection)
            
            # Add History checkbox back to main toolbar
            self._add_section_divider_to(self.main_toolbar)
            self.show_history_checkbox = QCheckBox("History")
            self.show_history_checkbox.setChecked(history_checked)
            self.show_history_checkbox.setFixedHeight(24)
            self.show_history_checkbox.stateChanged.connect(self.toggle_history_panel)
            self.main_toolbar.addWidget(self.show_history_checkbox)
            
            # Add stretch to main toolbar
            spacer_stretch = QWidget()
            spacer_stretch.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            self.main_toolbar.addWidget(spacer_stretch)
            
            self.two_row_mode = False
            print("DEBUG: Returned to single-row mode")

    def _add_section_divider_to(self, toolbar):
        """Add a section-divider QFrame to an arbitrary toolbar (used by second row)."""
        s1 = QWidget(); s1.setFixedWidth(6); toolbar.addWidget(s1)
        line = QFrame(); line.setFrameShape(QFrame.VLine); line.setFrameShadow(QFrame.Plain)
        line.setStyleSheet("color: #4a4d50; background-color: #4a4d50;")
        line.setFixedHeight(20); line.setFixedWidth(1)
        toolbar.addWidget(line)
        s2 = QWidget(); s2.setFixedWidth(6); toolbar.addWidget(s2)

    def _add_action_buttons_to_toolbar(self, toolbar):
        """Add action buttons (transforms, view, etc.) to the specified toolbar.

        Grouped (left → right):
          Transforms  ‖  View (zoom/copy/fullscreen/pin)
        """
        # ── SECTION: Transforms ──
        self.rotate_btn = QToolButton()
        self.rotate_btn.setText("↻")
        self.rotate_btn.setToolTip("Rotate Image 90° CW")
        self.rotate_btn.setFixedSize(24, 24)
        self.rotate_btn.clicked.connect(self.rotate_image_90)
        toolbar.addWidget(self.rotate_btn)

        spacer = QWidget(); spacer.setFixedWidth(2); toolbar.addWidget(spacer)

        self.flip_h_btn = QToolButton()
        self.flip_h_btn.setText("⟷")
        self.flip_h_btn.setToolTip("Flip Image Horizontally")
        self.flip_h_btn.setCheckable(True)
        self.flip_h_btn.setFixedSize(24, 24)
        self.flip_h_btn.clicked.connect(self.flip_horizontal)
        toolbar.addWidget(self.flip_h_btn)

        spacer = QWidget(); spacer.setFixedWidth(2); toolbar.addWidget(spacer)

        self.flip_v_btn = QToolButton()
        self.flip_v_btn.setText("↕")
        self.flip_v_btn.setToolTip("Flip Image Vertically")
        self.flip_v_btn.setCheckable(True)
        self.flip_v_btn.setFixedSize(24, 24)
        self.flip_v_btn.clicked.connect(self.flip_vertical)
        toolbar.addWidget(self.flip_v_btn)

        self._add_section_divider_to(toolbar)

        # ── SECTION: View ──
        # Reset Zoom — distinct text label ("1:1") so it can't be confused with rotate ↻
        self.reset_zoom_btn = QToolButton()
        self.reset_zoom_btn.setText("1:1")
        self.reset_zoom_btn.setToolTip("Reset Zoom to 100%")
        self.reset_zoom_btn.setFixedSize(32, 24)
        self.reset_zoom_btn.setStyleSheet("QToolButton { font-size: 10px; font-weight: bold; }")
        self.reset_zoom_btn.clicked.connect(self.reset_zoom)
        toolbar.addWidget(self.reset_zoom_btn)

        spacer = QWidget(); spacer.setFixedWidth(2); toolbar.addWidget(spacer)

        self.copy_btn = QToolButton()
        self.copy_btn.setText("📋")
        self.copy_btn.setToolTip("Copy Current Image to Clipboard (with lines and enhancements)")
        self.copy_btn.setFixedSize(24, 24)
        self.copy_btn.clicked.connect(self.copy_to_clipboard)
        toolbar.addWidget(self.copy_btn)

        spacer = QWidget(); spacer.setFixedWidth(2); toolbar.addWidget(spacer)

        self.fullscreen_btn = QToolButton()
        self.fullscreen_btn.setText("⛶")
        self.fullscreen_btn.setToolTip("Toggle Fullscreen (F11)")
        self.fullscreen_btn.setCheckable(True)
        self.fullscreen_btn.setFixedSize(24, 24)
        self.fullscreen_btn.toggled.connect(self.toggle_fullscreen)
        toolbar.addWidget(self.fullscreen_btn)

        spacer = QWidget(); spacer.setFixedWidth(2); toolbar.addWidget(spacer)

        self.always_on_top_btn = QToolButton()
        self.always_on_top_btn.setText("📌")
        self.always_on_top_btn.setToolTip("Always on Top")
        self.always_on_top_btn.setCheckable(True)
        self.always_on_top_btn.setFixedSize(24, 24)
        self.always_on_top_btn.toggled.connect(self.toggle_always_on_top)
        toolbar.addWidget(self.always_on_top_btn)

    def _create_enhancement_widgets_on_toolbar(self, toolbar):
        """Create enhancement widgets on the specified toolbar"""
        # Add some spacing before the enhancement controls
        spacer_start = QWidget()
        spacer_start.setFixedWidth(8)
        toolbar.addWidget(spacer_start)
        
        # Grayscale slider
        gray_label = QLabel("Gray:")
        gray_label.setFixedWidth(30)
        gray_label.setStyleSheet("font-size: 9px; margin-right: 2px;")
        toolbar.addWidget(gray_label)
        
        self.grayscale_slider = ClickableSlider(Qt.Horizontal)
        self.grayscale_slider.setRange(0, 100)
        self.grayscale_slider.setValue(self.grayscale_value)
        self.grayscale_slider.setFixedWidth(70)  # Increased width for easier clicking
        self.grayscale_slider.setFixedHeight(24)  # Increased height for easier clicking
        self.grayscale_slider.setStyleSheet("QSlider { margin: 2px 4px; }")  # Add margins around slider
        self.grayscale_slider.setToolTip("Grayscale: 0=Color, 100=B&W")
        self.grayscale_slider.valueChanged.connect(self.update_grayscale)
        toolbar.addWidget(self.grayscale_slider)

        # Small spacer between sliders
        spacer1 = QWidget()
        spacer1.setFixedWidth(4)
        toolbar.addWidget(spacer1)

        # Contrast slider
        contrast_label = QLabel("Con:")
        contrast_label.setFixedWidth(25)
        contrast_label.setStyleSheet("font-size: 9px; margin-right: 2px;")
        toolbar.addWidget(contrast_label)
        
        self.contrast_slider = ClickableSlider(Qt.Horizontal)
        self.contrast_slider.setRange(-130, 200)
        self.contrast_slider.setValue(self.contrast_value)
        self.contrast_slider.setFixedWidth(70)  # Increased width for easier clicking
        self.contrast_slider.setFixedHeight(24)  # Increased height for easier clicking
        self.contrast_slider.setStyleSheet("QSlider { margin: 2px 4px; }")  # Add margins around slider
        self.contrast_slider.setToolTip("Contrast: 50=Normal, -130=Grey, 200=Extreme")
        self.contrast_slider.valueChanged.connect(self.update_contrast)
        toolbar.addWidget(self.contrast_slider)

        # Small spacer between sliders
        spacer2 = QWidget()
        spacer2.setFixedWidth(4)
        toolbar.addWidget(spacer2)

        # Gamma slider
        gamma_label = QLabel("Gam:")
        gamma_label.setFixedWidth(25)
        gamma_label.setStyleSheet("font-size: 9px; margin-right: 2px;")
        toolbar.addWidget(gamma_label)
        
        self.gamma_slider = ClickableSlider(Qt.Horizontal)
        self.gamma_slider.setRange(-200, 500)  # New range: -200=very dark, 0=normal, 500=very bright
        self.gamma_slider.setValue(self.gamma_value)
        self.gamma_slider.setFixedWidth(70)  # Increased width for easier clicking
        self.gamma_slider.setFixedHeight(24)  # Increased height for easier clicking
        self.gamma_slider.setStyleSheet("QSlider { margin: 2px 4px; }")  # Add margins around slider
        self.gamma_slider.setToolTip("Gamma: -200=Very Dark, 0=Normal, 500=Very Bright")
        self.gamma_slider.valueChanged.connect(self.update_gamma)
        toolbar.addWidget(self.gamma_slider)

        # Small spacer between sliders
        spacer3 = QWidget()
        spacer3.setFixedWidth(4)
        toolbar.addWidget(spacer3)

        # ── SECTION DIVIDER: enhancement sliders | LUT ──
        self._add_section_divider_to(toolbar)

        # LUT controls
        lut_label = QLabel("LUT:")
        lut_label.setFixedWidth(25)
        lut_label.setStyleSheet("font-size: 9px; margin-right: 2px;")
        toolbar.addWidget(lut_label)
        
        # LUT selection button
        self.lut_btn = QToolButton()
        self.lut_btn.setText("📁")
        self.lut_btn.setToolTip("Select LUT Folder")
        self.lut_btn.setFixedSize(20, 24)
        self.lut_btn.clicked.connect(self.choose_lut_folder)
        toolbar.addWidget(self.lut_btn)
        
        # LUT dropdown (combo box)
        self.lut_combo = QComboBox()
        self.lut_combo.addItem("None")
        self.lut_combo.setFixedWidth(80)
        self.lut_combo.setFixedHeight(24)
        self.lut_combo.setToolTip("Select LUT")
        # Style the dropdown to be much wider when opened
        self.lut_combo.setStyleSheet("""
            QComboBox {
                min-width: 80px;
            }
            QComboBox QAbstractItemView {
                min-width: 400px;
                max-width: 400px;
            }
        """)
        self.lut_combo.currentTextChanged.connect(self.apply_selected_lut)
        toolbar.addWidget(self.lut_combo)
        
        # LUT strength slider
        self.lut_strength_slider = ClickableSlider(Qt.Horizontal)
        self.lut_strength_slider.setRange(0, 100)
        self.lut_strength_slider.setValue(self.lut_strength)
        self.lut_strength_slider.setFixedWidth(50)
        self.lut_strength_slider.setFixedHeight(24)
        self.lut_strength_slider.setStyleSheet("QSlider { margin: 2px 4px; }")
        self.lut_strength_slider.setToolTip("LUT Strength: 0=Off, 100=Full")
        self.lut_strength_slider.valueChanged.connect(self.update_lut_strength)
        toolbar.addWidget(self.lut_strength_slider)

        # Small spacer before reset button
        spacer4 = QWidget()
        toolbar.addWidget(spacer4)

        # Reset Enhancements button — 🧹 (broom) distinguishes it from rotate ↻ / reset-zoom
        self.enh_reset_btn = reset_btn = QToolButton()
        reset_btn.setText("\U0001F9F9")  # 🧹
        reset_btn.setToolTip("Reset All Enhancements (grayscale / contrast / gamma / LUT strength)")
        reset_btn.setFixedSize(24, 24)
        reset_btn.setStyleSheet("QToolButton { margin: 2px; }")
        reset_btn.clicked.connect(self.reset_enhancements)
        toolbar.addWidget(reset_btn)

    def _update_title(self):
        count = len(self.images)
        total = len(self._all_items)
        folder_name = os.path.basename(self.folder) if self.folder else ""
        project = getattr(self, '_project_path', None)
        self._show_project_path(
            project if project and self.current_image == getattr(self, '_project_picture', None) else None)
        if project and self.current_image == getattr(self, '_project_picture', None):
            dirty = " •" if self.project_unsaved() else ""
            self.setWindowTitle(f"Ova Viewer - 💼 {os.path.basename(project)}{dirty}")
        elif not total and not self.folder:
            self.setWindowTitle(about.title())      # nothing open: what the app is for
        elif total and count != total:
            self.setWindowTitle(
                f"Ova Viewer - {folder_name} ({count} of {total} files shown)")
        else:
            self.setWindowTitle(f"Ova Viewer - {folder_name} ({count} images found)")

    def _show_project_path(self, path):
        """💼 The status bar's project chip: the file's whole path (a long one
        cut in the middle; all of it in the tooltip), a link that opens its folder."""
        label = self.__dict__.get('project_label')
        if label is None:
            return
        if not path:
            if not label.isHidden():
                label.hide()
            return
        full = os.path.abspath(path)
        if full == label.property('shown_path') and not label.isHidden():
            return
        shown = full if len(full) <= 70 else full[:30] + "…" + full[-38:]
        url = ('file:///' + full.replace("\\", "/")) if os.name == "nt" else 'file://' + full
        import html
        label.setText(f'<a href="{html.escape(url)}" style="color: #8fb7e0; text-decoration: none;">'
                      f'💼 {html.escape(shown)}</a>')
        label.setToolTip(f"{full}\nClick: open its folder")
        label.setProperty('shown_path', full)
        label.show()

    def update_image_info(self, img_path=None):
        if img_path is None or not os.path.exists(img_path):
            self.status.showMessage("")
            return
        base = os.path.basename(img_path)
        
        # Use safe loading for image info
        pixmap, error = safe_load_pixmap(img_path)
        if error:
            info = f"{base} - {error}"
        elif not pixmap.isNull():
            file_size_mb = get_image_file_size(img_path)
            if file_size_mb > 10:  # Show file size for large files
                info = f"{base} – {pixmap.width()}x{pixmap.height()} ({file_size_mb:.1f} MB)"
            else:
                info = f"{base} – {pixmap.width()}x{pixmap.height()}"
        else:
            info = base
        self.status.showMessage(info)

    def show_random_image(self):
        try:
            if not self.images:
                return
            # Clear lines when showing a new random image
            self.drawn_lines.clear()
            self.drawn_horizontal_lines.clear()
            self.drawn_free_lines.clear()
            self.drawn_free_strokes.clear()  # Clear free draw strokes
            self.current_line_start = None
            self._clear_line_preview()
            # Reset rotation angle and flips for new image
            self.rotation_angle = 0
            self.flipped_h = False
            self.flipped_v = False
            # Reset button states safely
            if hasattr(self, 'flip_h_btn') and self.flip_h_btn is not None:
                self.flip_h_btn.setChecked(False)
            if hasattr(self, 'flip_v_btn') and self.flip_v_btn is not None:
                self.flip_v_btn.setChecked(False)
            available = [img for img in self.images if img not in self.history]
            if not available:
                self.history.clear()
                self.history_list.clear()
                available = self.images[:]
            img_path = random.choice(available)
            # Route through the playlist dispatcher so docs (PDF/EPUB/CBR)
            # are opened in their viewer instead of failing as images.
            self._load_playlist_item(img_path)
        except Exception as e:
            print(f"Error in show_random_image: {e}")
            # Don't let the error crash the app, just log it
            import traceback
            traceback.print_exc()

    def _manual_next_image(self):
        # PDF/EPUB/CBR mode delegates to show_next_image
        if (getattr(self, '_pdf_doc', None)
                or getattr(self, '_epub_doc', None)
                or getattr(self, '_cbr_doc', None)):
            self.show_next_image()
            return

        if not self.images:
            return

        if self.random_mode:
            self.show_random_image()
        else:
            # Sequential mode
            if self.current_image and self.current_image in self.images:
                try:
                    current_list_index = self.images.index(self.current_image)
                    next_index = (current_list_index + 1) % len(self.images)
                except ValueError:
                    next_index = 0
            else:
                next_index = 0
            
            img_path = self.images[next_index]
            self._display_image_with_lut_preview(img_path)
            self.add_to_history(img_path)
            self.current_image = img_path
            self.update_image_info(img_path)
            self.set_status_path(img_path)
            if self._auto_advance_active:
                self.timer_remaining = self.timer_spin.value()
                self._update_ring()

    # -- ⏯ resume: each video / song goes on where it was left ---------------
    #
    # Its position kept per file (as it plays, every few seconds, and when it
    # is left): opened again - moved past it by accident, or another day - it
    # goes on from there. Not near its start (nothing to go back to) and not
    # near its end (heard to the end: from the top next time). The last
    # _RESUME_KEEP files, in the settings.

    _RESUME_KEEP = 400
    _RESUME_MIN_MS = 10_000         # less than this in: from the start
    _RESUME_END_MS = 10_000         # less than this to go: done - from the start

    # ── Autoplay next (advance when a video / GIF ends) ────────────────

    # A very short looping GIF would otherwise flash past; keep it on screen at
    # least this long before its completed loop counts as "ended".
    _GIF_MIN_DWELL_S = 1.5

    _audio_muted = False    # music starts with sound (videos start silent)

    _BUSY_DISPLAY_S = 0.25      # a redraw slower than this last time shows the busy line

    def display_image(self, img_path):
        """Show *img_path* with the effects and marks (see _display_image_now).

        When the last redraw was slow (heavy effects over painted layers, a
        huge picture) the busy line at the bottom of the status bar is drawn
        first - the app does not answer until it is done, so it is drawn
        right away, not left to the event loop."""
        label = getattr(self, 'image_label', None)
        if (label is not None and img_path != getattr(self, '_pan_shown_path', None)
                and label.zoom_factor <= 1.0 and not self.studio_mode):
            # Two fingers pan the fitted picture too; the next one comes
            # centred again (◧ Studio keeps its pan, the sheet stays).
            label.pan_offset_x = label.pan_offset_y = 0
        self._pan_shown_path = img_path
        if (img_path in self.__dict__.get('_kept_paintings', {})
                and not any(layer.has_content() for layer in self.layers)):
            self._give_back_painting(img_path)      # its painting, kept when it was left
        busy = getattr(self, '_busy_line', None)
        shown = False
        # What this redraw costs depends on which effects are on: keep a
        # cost for each mix, and a heavy effect never timed yet counts as slow
        # (the first object groups / form lines took ~0.7 s with no sign).
        heavy = self._display_cost_key()
        costs = getattr(self, '_display_costs', None)
        if costs is None or len(costs) > 512:       # a long slideshow: start over
            costs = self._display_costs = {}
        expected = costs.get(heavy, 1.0 if any(heavy[1:]) else getattr(self, '_display_cost', 0.0))
        if busy is not None and not busy.isVisible() and expected > self._BUSY_DISPLAY_S:
            busy.show_progress(1.0)
            busy.repaint()
            shown = True
        t0 = time.perf_counter()
        try:
            # (◧ Studio's picture in the floating panel: the view on the canvas, the panel
            # given the picture - viewer/reference.py)
            try:
                self._studio_float_before(img_path)
            except Exception as e:
                print(f"Studio's picture in the panel (before the draw): {e!r}")
            out = self._display_image_now(img_path)
            try:
                if self._studio_float_after(img_path):
                    out = self._display_image_now(img_path)
            except Exception as e:
                print(f"Studio's picture in the panel (after the draw): {e!r}")
            return out
        finally:
            self._display_cost = costs[heavy] = time.perf_counter() - t0
            if shown and getattr(self, '_settle_job', None) is None:
                busy.hide()

    def _display_cost_key(self):
        """Which slow effects are on (with the picture): what a redraw's cost
        depends on most."""
        return (self.current_image,
                bool(getattr(self, 'object_groups_enabled', False)),
                bool(getattr(self, 'form_lines_enabled', False)),
                bool(getattr(self, 'color_groups_enabled', False)),
                bool(getattr(self, 'edge_detection_enabled', False)),
                bool(getattr(self, 'iris_enabled', False)),
                bool(getattr(self, 'toon_enabled', False)),
                bool(getattr(self, 'grain_enabled', False)))

    def _gpu_make_way(self):
        """🎮 A video / GIF is to play on the plain canvas: the GPU canvas (up
        since a 📝 sketch put the brush in hand) goes. Left over it, it showed
        its last picture - playback "stuck", browsing seemingly dead. Called
        where they start (_display_video, _display_animated_gif): every way
        in reaches those."""
        self._gpu_leave_display()
        gpu = self.__dict__.get('_gpu_view')
        if gpu is not None and gpu.isVisible():
            gpu.put_away()

    def _panels_for_media(self, video):
        """🎬 A video or ♪ song opened: the palettes out of the way (▣ off),
        as if you had hidden them - back when a picture is shown again. Shown again by
        hand during the video (▣), they stay; already hidden, nothing to do."""
        if video:
            if not getattr(self, '_panels_hidden', False) and not self.__dict__.get('_panels_off_for_video'):
                self.set_panels_visible(False)
                self._panels_off_for_video = True       # (after: set_panels_visible clears it)
        elif self.__dict__.get('_panels_off_for_video'):
            self._panels_off_for_video = False
            if getattr(self, '_panels_hidden', False):
                self.set_panels_visible(True)

    def _display_image_now(self, img_path):
        # (videos and ♪ songs alike: is_video_file counts music too - nothing
        # to pick colours from or paint on in a song, so its palettes go too)
        self._panels_for_media(bool(img_path) and is_video_file(img_path))
        # Video files: redirect to video display with full enhancement support
        if is_video_file(img_path):
            if self._video_playing and self.current_image == img_path:
                self._redraw_paused_video_frame()
                return
            self._display_video(img_path)
            return

        # Animated GIFs: redirect to animated display with full enhancement support
        if is_animated_image(img_path) and not getattr(self, '_gif_static_fallback', False):
            # Already displaying this GIF (playing or paused) — don't restart it,
            # which would silently un-pause it.
            if self.image_label.is_animation_active() and self.current_image == img_path:
                # If playing, the next frame callback picks up enhancement/zoom
                # changes live. If paused, there is no next frame, so redraw the
                # frozen frame now so those changes still take effect.
                if self.image_label.is_animation_paused():
                    self._redraw_paused_gif_frame()
                return
            self._display_animated_gif(img_path)
            return

        # Stop any running animation/video before displaying a static image
        self._stop_current_animation()
        self._stop_current_video()

        # Clear LUT processing cache when changing images to prevent memory buildup
        if hasattr(self, 'current_image') and self.current_image != img_path:
            self.clear_lut_cache()
        
        # Cache key: enhancement settings, rotation and flips. This cache holds the
        # picture before marks go on, so a new mark leaves it good.
        cache_key = f"{img_path}_{self.grayscale_value}_{self.contrast_value}_{self.gamma_value}_{self.rotation_angle}_{self.flipped_h}_{self.flipped_v}_{self.current_lut_name}_{self.lut_strength}_v{int(self.value_filter_enabled)}-{self.value_levels}-{self.value_filter_opacity}{self._value_filter_sig()}{self._numbers_sig()}_c{int(self.color_groups_enabled)}-{self.color_groups_count}-{self.color_groups_field}-{self.color_groups_opacity}_o{int(self.object_groups_enabled)}-{self.object_groups_mode}-{self.object_groups_detail}-{self.object_groups_min_size}-{self.object_groups_opacity}-k{self.object_groups_colors}_e{int(self.edge_detection_enabled)}-{self.edge_mode}-{self.edge_sensitivity}-{self.edge_opacity}-{self.edge_color.name() if self.edge_color else 'def'}_f{int(self.form_lines_enabled)}-{self.form_lines_mode}-{self.form_lines_density}-{self.form_lines_smooth}-{self.form_lines_opacity}-{int(self.form_lines_over_image)}{self._iris_sig()}{self._toon_sig()}{self._grain_sig()}_cv{self._curves_signature()}-{self.line_color.name()}_s{int(self.studio_mode)}{int(self.studio_fx_canvas)}{int(self.studio_fx_left)}"

        # ✨ The GPU canvas runs the effects itself: the picture goes up plain
        # (see _gpu_fx_spec), cached as such.
        gpu_fx = bool(not self._force_cpu_frame and self._gpu_fx_ok() and self._gpu_display_ok())
        if gpu_fx:
            cache_key += "_gpufx"
        # Check enhanced cache first
        if cache_key in self.enhancement_cache:
            pixmap = self.enhancement_cache[cache_key]
        else:
            # Check base pixmap cache
            if img_path in self.pixmap_cache:
                base_pixmap = self.pixmap_cache[img_path]
            else:
                base_pixmap, error = safe_load_pixmap(img_path)
                if error:
                    self.image_label.setText(error)
                    self.status.showMessage(os.path.basename(img_path))
                    return
                
                # Cache the base pixmap
                self._manage_cache(self.pixmap_cache, img_path, base_pixmap)
            
            if gpu_fx:
                pixmap = self._studio_sheet(base_pixmap)
            elif self._studio_fx_picture_only():
                # ◧ The effects on the picture alone (their palettes and edges
                # read only it), the canvas put beside it as it is.
                pixmap = self._studio_sheet(self._effect_chain(base_pixmap))
            else:
                pixmap = self._effect_chain(self._studio_sheet(base_pixmap))

            # Apply rotation and flips if needed
            if self.rotation_angle != 0 or self.flipped_h or self.flipped_v:
                image = pixmap.toImage()
                
                # Apply flips first
                if self.flipped_h:
                    transform_h = QTransform().scale(-1, 1)
                    image = image.transformed(transform_h)
                if self.flipped_v:
                    transform_v = QTransform().scale(1, -1)
                    image = image.transformed(transform_v)
                
                # Apply rotation
                if self.rotation_angle != 0:
                    transform_rot = QTransform()
                    transform_rot.rotate(self.rotation_angle)
                    image = image.transformed(transform_rot)
                
                pixmap = QPixmap.fromImage(image)
            
            # Cache the enhanced and rotated version
            self._manage_cache(self.enhancement_cache, cache_key, pixmap)
        
        # Kept for line drawing reference - shared with the cache, not
        # copied (nothing paints into it; a copy every redraw cost ms).
        self.original_pixmap = pixmap
        self._pic_nofx = gpu_fx         # ✨ (the effects are the GPU canvas's pass: see _gpu_scene)
        self._update_layer_chip()       # ✨ there follows the effects being on
        self._update_zoom_readout()
        if not self._force_cpu_frame and self._gpu_display_ok() and self._gpu_display_frame(img_path):
            return          # 🎮 drawn on the graphics card (see _gpu_display_frame)
        if gpu_fx:
            # ✨ the GPU canvas did not take this view: the plain way, effects and all
            self._gpu_fx_blocked = True
            try:
                return self._display_image_now(img_path)
            finally:
                self._gpu_fx_blocked = False
        
        # Scale FIRST, then draw lines on the scaled version
        scaled_pixmap = self._scale_pixmap(pixmap, img_path)
        # Layers with effects on go under them: picture + their paint, then
        # the effects; the other layers are painted on top below.
        fx_on = self._fx_layers_on()
        if fx_on:
            composite = self._fx_composite(img_path)
            if composite is not None:
                scaled_pixmap = composite
            else:
                fx_on = False
        
        # Draw lines on the scaled pixmap if any exist AND lines are visible
        if self.lines_visible and (self.has_marks()):
            final_pixmap = QPixmap(scaled_pixmap)     # copied by the painter (shared until then)
            painter = QPainter(final_pixmap)
            painter.setRenderHint(QPainter.Antialiasing, False)
            
            # Use user-selected color and thickness
            pen_color = self.line_color
            pen_thickness = self.line_thickness
            painter.setPen(QPen(pen_color, pen_thickness, Qt.SolidLine))
            
            # Get the transformation parameters for line drawing
            original_size = self.original_pixmap.size()
            label_size = self.image_label.size()
            zoom_factor = self.image_label.zoom_factor
            
            # UNIFIED coordinate calculation - use the same logic for ALL zoom levels
            # Calculate the base scaled size that would be used at 100% zoom
            # (its size only - scaling the whole picture to read it cost ms)
            base_scaled = pixmap.size().scaled(label_size, Qt.KeepAspectRatio)
            
            # Apply zoom factor to get the actual displayed size
            zoomed_width = int(base_scaled.width() * zoom_factor)
            zoomed_height = int(base_scaled.height() * zoom_factor)
            
            # Calculate position within the final pixmap (including pan offset)
            draw_x = (label_size.width() - zoomed_width) // 2 + int(self.image_label.pan_offset_x)
            draw_y = (label_size.height() - zoomed_height) // 2 + int(self.image_label.pan_offset_y)
            
            # Scale factors from original to zoomed display (works for all zoom levels)
            scale_x = zoomed_width / original_size.width()
            scale_y = zoomed_height / original_size.height()
            
            # Handle transformations for line drawing (flips and rotation)
            # All mark types, in the order they were drawn, with rotation,
            # flips, scale and letterbox offset applied. See _paint_marks().
            self._paint_marks(painter, final_pixmap.width(), final_pixmap.height(),
                              original_size, scale_x, scale_y, draw_x, draw_y,
                              which=(lambda layer: not layer.effects) if fx_on else None)
            painter.end()
            self._last_display_scale_x = scale_x
            scaled_pixmap = final_pixmap
        
        # Handle image visibility toggle
        if not self.image_visible:
            # Create a blank pixmap with the same size but keep lines visible
            blank_pixmap = QPixmap(scaled_pixmap.size())
            self._fill_canvas(blank_pixmap)  # The background layer
            
            # If there are lines, draw them on the blank pixmap
            if self.lines_visible and (self.has_marks()):
                painter = QPainter(blank_pixmap)
                painter.setRenderHint(QPainter.Antialiasing, False)
                # Apply zoom scaling to line thickness for consistent visual appearance
                zoom_scaled_thickness = max(1, self.line_thickness)
                painter.setPen(QPen(self.line_color, zoom_scaled_thickness, Qt.SolidLine))
                
                # Use the same coordinate transformations as above
                original_size = self.original_pixmap.size()
                label_size = self.image_label.size()
                zoom_factor = self.image_label.zoom_factor
                
                base_scaled = self.original_pixmap.size().scaled(label_size, Qt.KeepAspectRatio)
                zoomed_width = int(base_scaled.width() * zoom_factor)
                zoomed_height = int(base_scaled.height() * zoom_factor)
                
                draw_x = (label_size.width() - zoomed_width) // 2 + int(self.image_label.pan_offset_x)
                draw_y = (label_size.height() - zoomed_height) // 2 + int(self.image_label.pan_offset_y)
                
                scale_x = zoomed_width / original_size.width()
                scale_y = zoomed_height / original_size.height()
                
                # Every mark type, in creation order - fills included - with each
                # stroke's own size and colour, rotation and flips applied
                # (see _paint_marks).
                self._paint_marks(painter, blank_pixmap.width(), blank_pixmap.height(),
                                  original_size, scale_x, scale_y, draw_x, draw_y)
                painter.end()
            scaled_pixmap = blank_pixmap
        
        # Display the final scaled pixmap
        scaled_pixmap = self._apply_fixed_overlays_to_pixmap(scaled_pixmap)
        self.image_label.setPixmap(scaled_pixmap)
        self.image_label.setToolTip("")
        self.current_image = img_path
        if not self._force_cpu_frame:
            if self._gpu_display_ok():
                # First frame of a view the GPU can take (the label now has
                # its size): on there from now on.
                if self._gpu_display_frame(img_path):
                    self._cpu_frame_stale = False
                else:
                    # It could not take this view after all (_gpu_scene: a
                    # blend layer over a hidden picture, the picture's own
                    # opacity ...): the frame just made is the display - the
                    # GPU canvas left up showed its last picture over it.
                    self._gpu_leave_display()
            else:
                self._gpu_leave_display()
        # Kept with its view: while the view moves, frames are this one moved
        # (see _motion_frame) instead of the effects run again each time.
        try:
            size = scaled_pixmap.size()
            self._shown_frame = (img_path, scaled_pixmap, self._layer_view_transform(
                (size.width(), size.height(), *self._fx_view_params())))
        except Exception:
            self._shown_frame = None

    _FX_PATCH_MAX_SIDE = 4096   # px: the patch below, at most this long

    _GPU_LUT_MAX = 65           # a cube up to this many steps an axis goes to the card (65^3 x 16 B = 4 MB)

    _FX_SETTING_PREFIXES = ('grayscale_', 'contrast_', 'gamma_', 'lut_', 'current_lut',
                            'curves_', 'value_', 'color_groups_', 'object_groups_',
                            'form_lines_', 'edge_', 'studio_', 'iris_', 'toon_', 'grain_')

    # ◧ Studio: the view's effects are for looking at the picture, so by
    # default they leave the grey canvas (and what is painted on it) alone;
    # ✨◧ in the Effects panel puts them over the canvas too.
    studio_fx_canvas = False
    # ◧✨← the other way round: the effects shown on the canvas only - the
    # picture run through them and laid on the grey canvas as a study to
    # start from, the picture on the right left clean (see _studio_sheet).
    studio_fx_left = False

    # ◧🔒 the reference kept clean: the effects and every layer's blend work
    # on the canvas (and the painting), the picture shown as it is over its
    # half - checking a painting with a value filter, a blend of the edges
    # or a 📸 layer without the model changing under it.
    studio_ref_clean = False

    def _scale_pixmap(self, pixmap, img_path):
        """Scale pixmap for display with zoom and pan support"""
        size = self.image_label.size()
        zoom_factor = self.image_label.zoom_factor
        pan_x = self.image_label.pan_offset_x
        pan_y = self.image_label.pan_offset_y
        # The same picture, view and background as last time: the fitted copy
        # is the same too. Scaling a large picture smoothly costs tens of ms,
        # and every stroke ends in a redraw; marks are painted on a copy.
        sheet = self._picture_underlay()
        fit_key = (pixmap.cacheKey(), size.width(), size.height(), zoom_factor,
                   pan_x, pan_y, self._canvas_key(), self._picture_look(),
                   sheet.rgba() if sheet is not None else None)
        fits = getattr(self, '_fit_cache', None)
        if fits is None:
            fits = self._fit_cache = {}
        if fit_key in fits:
            self.last_size = size
            # Shared, not copied: a painter on it copies it then (Qt's
            # implicit sharing) - a copy every redraw was ~4 ms for nothing.
            return QPixmap(fits[fit_key])
        scaled = self._scale_pixmap_now(pixmap, size, zoom_factor, pan_x, pan_y)
        if len(fits) >= 4:
            fits.pop(next(iter(fits)))
        fits[fit_key] = scaled
        self.last_size = size
        return QPixmap(scaled)

    def _scale_pixmap_now(self, pixmap, size, zoom_factor, pan_x, pan_y):
        """The picture fitted to the view: zoomed, panned, on the background."""
        # UNIFIED coordinate system for ALL zoom levels - no special case for 1.0
        # The fitted size at 100 %, worked out from the sizes alone (QPixmap
        # .scaled rounds the same way): scaling the whole picture smoothly
        # just to read its size doubled the cost of every redraw.
        base_scaled = pixmap.size().scaled(size, Qt.KeepAspectRatio)
        
        # Apply zoom factor to get the final zoomed size
        zoomed_width = int(base_scaled.width() * zoom_factor)
        zoomed_height = int(base_scaled.height() * zoom_factor)
        zoomed_size = QSize(zoomed_width, zoomed_height)
        
        # Scale the original pixmap to the zoomed size
        zoomed_pixmap = pixmap.scaled(zoomed_size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        
        # Create a pixmap the size of the label
        final_pixmap = QPixmap(size)
        self._fill_canvas(final_pixmap)  # The background layer
        
        # Calculate the position to draw the zoomed image
        # Center the zoomed image in the label, then apply pan offset
        draw_x = (size.width() - zoomed_width) // 2 + int(pan_x)
        draw_y = (size.height() - zoomed_height) // 2 + int(pan_y)
        
        # Draw the zoomed image onto the final pixmap - over the sketch's
        # canvas when there is one, with the picture layer's own opacity and
        # blend (🖼 Picture in 📚), so it can be mixed into what is under it.
        painter = QPainter(final_pixmap)
        sheet = self._picture_underlay()
        if sheet is not None:
            painter.fillRect(draw_x, draw_y, zoomed_pixmap.width(), zoomed_pixmap.height(), sheet)
        opacity, blend = self._picture_look()
        painter.setOpacity(opacity / 100.0)
        if blend != 'Normal':
            painter.setCompositionMode(BLEND_MODES[blend])
        painter.drawPixmap(draw_x, draw_y, zoomed_pixmap)
        painter.end()
        
        scaled = final_pixmap
        
        self.last_size = size
        return scaled

    def _manage_cache(self, cache_dict, key, value):
        """Manage cache size with LRU-like behavior"""
        if len(cache_dict) >= self.max_cache_size:
            # Remove oldest entries
            keys_to_remove = list(cache_dict.keys())[:-self.max_cache_size//2]
            for k in keys_to_remove:
                del cache_dict[k]
            # Force garbage collection periodically
            if len(cache_dict) % 10 == 0:
                gc.collect()
        cache_dict[key] = value

    _NUMBERS_MAX_SIDE = 480     # areas for numbers are found on a copy this big

    _GROUP_ROW_TITLES = {'color_groups': "🎨 Color groups", 'object_groups': "🧩 Object colours",
                         'toon_from': "🍭 Rules: from", 'toon_to': "🍭 Rules: to"}
    #: the numbered rows in the palette panel, in order, and whose effect they are
    _GROUP_ROW_EFFECT = {'color_groups': 'color_groups', 'object_groups': 'object_groups',
                         'toon_from': 'toon', 'toon_to': 'toon'}

    _OBJECT_FAMILIES = 12       # \U0001f9e9 object colours are numbered in this many families

    # Segmentation runs on a downscaled copy for speed; labels are upsampled
    # back to full resolution before the per-object colours are measured.
    _OBJECT_SEG_MAX_DIM = 900

    # Seed palette size for the first quantization pass. Only needs to be fine
    # enough that real object boundaries survive it — the neighbour merge below
    # is what actually decides where one object ends and the next begins.
    _OBJECT_SEED_COLORS = 24

    # ───────────── Form Lines (cross-contour line work) ─────────────

    # The flow field is derived at this size at most; strokes are still drawn at
    # full resolution, so the line work stays crisp while the analysis stays cheap.
    _FORM_FIELD_MAX_DIM = 900

    #: The form field is read on a picture at most this big (it is smooth).
    _IRIS_FIELD_MAX_DIM = 768

    #: 🍭 the toon flattening runs on a copy at most this big
    _TOON_FLAT_MAX_DIM = 900

    #: 🍭 colour harmonies: their hues round the wheel, from the base hue (°)
    _TOON_HARMONIES = {
        'compl': (0.0, 180.0),                  # opposites
        'triad': (0.0, 120.0, 240.0),           # three evenly apart
        'analog': (-30.0, 0.0, 30.0),           # neighbours: close colours
        'split': (0.0, 150.0, 210.0),           # one and the two beside its opposite
        'tetrad': (0.0, 90.0, 180.0, 270.0),    # two pairs of opposites
    }

    @staticmethod
    def _toon_targets(fam_L, fam_a, fam_b, counts, spread, turn, np,
                      harmony='free', variant=0):
        """🍭 The rules: each family's (mean colour) replacement hue, degrees.

        'free' (the picture's own hues, pushed apart): greys have no hue of
        their own - a warm / cool tint is taken as their hue (warm grey →
        yellow, cool grey → blue); a true neutral takes the complement of
        the picture's main colour (pink among greens). Then the families are
        pushed apart round the wheel - keeping their order - towards even
        spacing (*spread* 0..1).

        A harmony (_TOON_HARMONIES): the families, in their order round the
        wheel from the main colour, are shared out over the harmony's hues
        (based on the main colour's hue); families sharing one hue fan out
        round it by up to ±30° (*spread*), so they stay apart.

        *variant* > 0: another palette - the base hue thrown anywhere and the
        families dealt to the hues in another order (colours exchanged), the
        same every time for one number. All turned by *turn* at the end."""
        import random as _random
        K = len(fam_L)
        hue = np.degrees(np.arctan2(fam_b, fam_a)) % 360.0
        chroma = np.hypot(fam_a, fam_b)
        colourful = chroma >= 6.0
        if colourful.any():
            main = int(np.argmax(np.where(colourful, counts * chroma, -1)))
            complement = (hue[main] + 180.0) % 360.0
        else:
            complement = 330.0                  # all grey: a pink start
        neutral = chroma < 1.5
        hue = np.where(neutral, complement, hue)
        main_hue = (complement + 180.0) % 360.0
        rng = _random.Random(int(variant) * 7919 + K) if variant else None
        anchors = RandomImageViewer._TOON_HARMONIES.get(harmony)
        if anchors is not None:
            base = main_hue if rng is None else rng.uniform(0.0, 360.0)
            # the families in their order round the wheel, from the main colour
            order = list(np.argsort((hue - main_hue) % 360.0))
            if rng is not None:
                rng.shuffle(order)                  # dealt another way: colours exchanged
            groups = np.array_split(np.array(order, np.int64), len(anchors))
            target = np.empty(K)
            fan = 30.0 * spread
            for anchor, group in zip(anchors, groups):
                n = len(group)
                for j, i in enumerate(group):
                    off = 0.0 if n < 2 else fan * (2.0 * j / (n - 1) - 1.0)
                    target[i] = base + anchor + off
            return (target + turn) % 360.0
        if rng is not None:
            # free, another palette: the hues exchanged between families
            # and the whole set thrown round the wheel
            perm = list(range(K))
            rng.shuffle(perm)
            hue = (hue[perm] + rng.uniform(0.0, 360.0)) % 360.0
        if K > 1 and spread > 0:
            order = np.argsort(hue)
            step = 360.0 / K
            even = np.arange(K) * step
            # the even ring turned to sit as close as it can to the hues as they are
            d = np.radians(hue[order] - even)
            offset = np.degrees(np.arctan2(np.sin(d).mean(), np.cos(d).mean()))
            target = np.empty(K)
            target[order] = (even + offset) % 360.0
            move = (target - hue + 180.0) % 360.0 - 180.0
            hue = hue + spread * move
        return (hue + turn) % 360.0

    def resizeEvent(self, event):
        # Debounced resize handling — longer delay prevents the slider row
        # from flickering hide/show while the user drags the window border.
        self.resize_timer.start(300)  # 300ms debounce
        super().resizeEvent(event)
        self._dock_place_soon()         # 🎨 / 🖌 stay on the right edge
        self._welcome_fit()
        self._study_fit()

    # ── toolbar overflow ('»') popup: replace Qt's hover-close native
    #     popup with our own click-outside-to-close QMenu ──
    def _install_popup_persistence(self):
        """Hijack the native QToolBarExtension '»' button on each toolbar.

        Qt creates the extension button lazily and *reconfigures or
        recreates* it on every relayout, and it uses InstantPopup mode
        (its native popup opens on mouse-press and closes on hover-out).
        We therefore (1) poll continuously, (2) install an event filter
        on whatever extension button currently exists, and (3) swallow
        its mouse-press so the native popup never opens — showing our own
        QMenu instead, which only closes on outside-click / select / Esc."""
        self._filtered_ext_ids = set()   # id() of buttons we've filtered
        self._ext_menu_open = False
        self._ext_capture_timer = QTimer(self)
        self._ext_capture_timer.setInterval(250)
        self._ext_capture_timer.timeout.connect(self._capture_extension_buttons)
        self._ext_capture_timer.start()
        self._capture_extension_buttons()

    def _capture_extension_buttons(self):
        for tb in (getattr(self, 'main_toolbar', None),
                   getattr(self, 'slider_toolbar', None)):
            if tb is None:
                continue
            btn = tb.findChild(QToolButton, "qt_toolbar_ext_button")
            if btn is None:
                continue
            btn._owning_toolbar = tb
            # Re-apply each tick in case Qt recreated/reconfigured the
            # button; only (re)install the filter for buttons we haven't
            # already filtered (tracked by object id).
            if id(btn) not in self._filtered_ext_ids:
                self._filtered_ext_ids.add(id(btn))
                btn.installEventFilter(self)

    def _show_overflow_menu(self, toolbar, anchor_btn):
        """Show our own click-outside-to-close popup for the toolbar's
        clipped items.

        We do NOT move the live widgets into the menu (sliders/combos
        render blank inside a QMenu). Instead, for each clipped button we
        add a proxy QAction that re-fires the original button's click, so
        everything renders natively and the menu only closes on
        outside-click / item-select / Esc — never on hover-leave."""
        if self._ext_menu_open:
            return
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu {
                background-color: #26292c;
                border: 1px solid #3a3d40;
                border-radius: 8px;
                padding: 6px;
            }
            QMenu::item {
                color: #e6e6e6;
                padding: 8px 18px 8px 14px;
                margin: 2px 4px;
                border-radius: 6px;
                font-size: 12px;
            }
            QMenu::item:selected {
                background-color: #3d6fb4;
                color: #ffffff;
            }
            QMenu::item:checked {
                background-color: #2f3338;
            }
            QMenu::separator {
                height: 1px;
                background: #3a3d40;
                margin: 6px 10px;
            }
            QMenu::indicator {
                width: 14px;
                height: 14px;
                left: 6px;
            }
        """)
        vis_w = toolbar.width()
        added = 0
        for action in toolbar.actions():
            w = toolbar.widgetForAction(action)
            # Only buttons make sense as menu entries; skip spacers/labels/sliders/combos.
            if not isinstance(w, QToolButton):
                continue
            geom = toolbar.actionGeometry(action)
            # A button is hidden if Qt gave it no geometry, or it extends
            # past the visible right edge, or the widget itself is hidden.
            clipped = (geom.isEmpty() or geom.right() > vis_w
                       or geom.x() < 0 or not w.isVisible())
            if not clipped:
                continue
            label = w.toolTip() or w.text() or "(button)"
            text = f"{w.text()}  {label}".strip()
            proxy = menu.addAction(text)
            proxy.setCheckable(w.isCheckable())
            if w.isCheckable():
                proxy.setChecked(w.isChecked())
            proxy.triggered.connect(lambda _checked=False, b=w: b.click())
            added += 1
        # Guarantee the menu is never empty: if detection found nothing
        # (window-state quirks), list every button on the toolbar so the
        # user always gets a usable popup.
        if added == 0:
            for action in toolbar.actions():
                w = toolbar.widgetForAction(action)
                if not isinstance(w, QToolButton):
                    continue
                label = w.toolTip() or w.text() or "(button)"
                text = f"{w.text()}  {label}".strip()
                proxy = menu.addAction(text)
                proxy.setCheckable(w.isCheckable())
                if w.isCheckable():
                    proxy.setChecked(w.isChecked())
                proxy.triggered.connect(lambda _checked=False, b=w: b.click())
                added += 1
        if added == 0:
            return
        pos = anchor_btn.mapToGlobal(QPoint(0, anchor_btn.height()))
        self._ext_menu_open = True
        try:
            menu.exec(pos)
        finally:
            self._ext_menu_open = False

    def eventFilter(self, obj, event):
        self._dock_event(obj, event)     # 🎨 / 🖌 follow what they are docked by
        # Reposition floating panels whenever the canvas is resized.
        if getattr(self, '_using_floating_panels', False) and obj is getattr(self, 'image_label', None):
            if event.type() == QEvent.Resize:
                self._dock_place_soon()
                # Restore saved layout once, after the canvas has a real size.
                if not getattr(self, '_panel_layout_restored', True) and self.image_label.width() > 100:
                    self._panel_layout_restored = True
                    self._restore_panel_layout()
                    self._mode_pill_after_restore()
                else:
                    self._arrange_floating_panels()
                if self._mode_pill is not None:
                    self._mode_pill.place()
        # Show/hide the context panel when a PDF/video control appears.
        if getattr(self, '_using_floating_panels', False) and obj in (
                getattr(self, '_pdf_nav_widget', None),
                getattr(self, '_video_controls_widget', None)):
            # ...ToParent too: inside the hidden panel, show() sends no Show.
            if event.type() in (QEvent.Show, QEvent.Hide, QEvent.ShowToParent,
                                QEvent.HideToParent):
                QTimer.singleShot(0, self._refresh_context_panel)
        # Swallow the extension button's mouse-press (which would open
        # Qt's native hover-closing popup) and show our own menu instead.
        if getattr(obj, '_owning_toolbar', None) is not None:
            et = event.type()
            if et in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick):
                try:
                    if event.button() == Qt.LeftButton:
                        self._show_overflow_menu(obj._owning_toolbar, obj)
                        return True
                except Exception:
                    pass
        return super().eventFilter(obj, event)

    def _delayed_resize(self):
        """Handle resize events with a delay to improve performance"""
        # Check if we need to move sliders to second row
        current_width = self.width()
        should_use_two_rows = current_width < self.width_threshold
        
        # Asymmetric hysteresis: easy to ENTER two-row mode, much harder to
        # LEAVE it — once the second row is visible, the user needs to
        # widen the window substantially before it collapses back. This
        # prevents the second panel from flickering away while the user
        # moves the cursor toward its leftmost icons.
        if not getattr(self, '_using_floating_panels', False) and should_use_two_rows != self.two_row_mode:
            enter_buffer = 40   # px below threshold to switch to two rows
            exit_buffer = 250   # px above threshold to switch back to one row
            if should_use_two_rows and current_width < (self.width_threshold - enter_buffer):
                self._update_toolbar_layout(current_width)
            elif not should_use_two_rows and current_width > (self.width_threshold + exit_buffer):
                self._update_toolbar_layout(current_width)
        
        # Handle image display resize using smart caching system
        if self.current_image:
            # A playing film refits its last frame; the next tick decodes at
            # the new size.
            if self._frame_timer.isActive():
                self._refit_sequence_frame()
                return
            # If an animated GIF is playing, update the QMovie source size
            # so frames are rendered at an appropriate resolution.
            # The frame callback (_on_gif_frame_changed) handles the rest.
            if self.image_label.is_animation_active():
                from PySide6.QtGui import QImageReader
                reader = QImageReader(self.current_image)
                gif_size = reader.size()
                if gif_size.isValid():
                    label_size = self.image_label.size()
                    scaled = gif_size.scaled(label_size, Qt.KeepAspectRatio)
                    self.image_label.update_animation_size(scaled)
                    if self.image_label.is_animation_paused():
                        self._redraw_paused_gif_frame()
                return
            # Use smart zoom display to preserve LUT caching during resize
            self._smart_zoom_display()

    def _ui_chrome_visible(self):
        """Return whether the tool UI (floating panels or toolbar) is visible."""
        if getattr(self, '_using_floating_panels', False):
            for p in getattr(self, '_floating_panels', []):
                if p is getattr(self, '_context_panel', None):
                    continue
                if p.isVisible():
                    return True
            return False
        return self.main_toolbar.isVisible()

    def toggle_toolbar_visibility(self, checked):
        """Toggle visibility of toolbars, status bar, and window decorations for immersive viewing."""
        if checked:
            # Show all UI elements
            self._panels_hidden = False
            if hasattr(self, 'panels_btn'):
                self.panels_btn.blockSignals(True)
                self.panels_btn.setChecked(True)
                self.panels_btn.blockSignals(False)
            if getattr(self, '_thumb_grid', None) is not None:
                self._thumb_grid.set_panel_visible(True)
            if getattr(self, '_using_floating_panels', False):
                for p in getattr(self, '_floating_panels', []):
                    if p is getattr(self, '_context_panel', None):
                        self._refresh_context_panel()
                    elif self._panel_wanted(p):
                        p.show()
                        p.raise_()
                self._arrange_floating_panels()
                self._mode_pill_show(True)
            else:
                self.main_toolbar.show()
                if self.two_row_mode:
                    self.slider_toolbar.show()
            self.status.show()
            
            # Restore original window decorations
            if self.original_window_flags is not None:
                self.setWindowFlags(self.original_window_flags)
                self.show()  # Need to call show() after changing window flags
            
            self.status.showMessage("UI elements restored")
        else:
            # Hide all UI elements for immersive experience
            if getattr(self, '_using_floating_panels', False):
                for p in getattr(self, '_floating_panels', []):
                    p.hide()
                self._mode_pill_show(False)
            if getattr(self, '_thumb_grid', None) is not None:
                self._thumb_grid.set_panel_visible(False)
            self.main_toolbar.hide()
            self.slider_toolbar.hide()
            
            # Remove window decorations (borderless window) while preserving always on top
            window_flags = Qt.Window | Qt.FramelessWindowHint
            if self.always_on_top:
                window_flags |= Qt.WindowStaysOnTopHint
            self.setWindowFlags(window_flags)
            self.show()  # Need to call show() after changing window flags
            
            # Show temporary message before hiding status bar
            self.status.showMessage("Immersive mode - Right-click to restore UI")
            QTimer.singleShot(2000, lambda: self.status.hide() if not self._ui_chrome_visible() else None)  # Hide status after 2 seconds

    # Drawing tools: one active at a time. Every tool's toggle calls
    # _deactivate_tools(keep=<itself>), so picking any tool switches all the
    # others off — free draw included, which some tools used to leave on.
    _TOOL_BUTTONS = {'line': 'line_tool_btn', 'hline': 'hline_tool_btn',
                     'free_line': 'free_line_tool_btn', 'free_draw': 'free_draw_tool_btn'}

    def _deactivate_tools(self, keep=None):
        """Silently switch off every drawing tool except *keep* ('line',
        'hline', 'free_line', 'free_draw', 'eraser', 'color_snap', 'fill',
        'crop')."""
        if keep != 'crop':
            self._disable_crop_silent()
        if keep != 'select':
            self._disable_select_silent()
        if keep != 'mask':
            self._disable_mask_silent()         # 🎭
        if keep != 'line':
            self.line_drawing_mode = False
        if keep != 'hline':
            self.horizontal_line_drawing_mode = False
        if keep != 'free_line' and self.free_line_drawing_mode:
            self.free_line_drawing_mode = False
            if self.current_line_start is not None:
                self.current_line_start = None
                self._clear_line_preview()
        if keep not in ('line', 'hline', 'free_line'):
            self.current_line_start = None
        if keep != 'free_draw' and self.free_draw_mode:
            self.free_draw_mode = False
            self.current_stroke = None
            self.is_drawing = False
            if hasattr(self, 'image_label'):
                self.image_label.setAttribute(Qt.WA_TabletTracking, False)
        for name, attr in self._TOOL_BUTTONS.items():
            btn = getattr(self, attr, None)
            if name != keep and btn is not None and btn.isChecked():
                btn.blockSignals(True)
                btn.setChecked(False)
                btn.blockSignals(False)
        if keep != 'eraser':
            self._disable_eraser_silent()
        if keep != 'color_snap':
            self._disable_color_snap_silent()
        if keep != 'fill':
            self._disable_fill_tools_silent()
        self._sync_erase_button()
        QTimer.singleShot(0, self._gpu_recheck)     # 🎮 a tool with a preview: the CPU canvas

    def toggle_line_drawing(self, checked):
        self.line_drawing_mode = checked
        if checked:
            self._deactivate_tools(keep='line')
            self._show_guides_for_tool()
            self._recall_tool_size('line')
        # Don't clear lines when mode is deactivated - keep them visible
        self._update_cursor_and_status()

    def _show_guides_for_tool(self):
        """A guide tool picked up while 👁 hides the guides: they show again,
        or the new one would vanish as it is drawn."""
        if not self.guides_visible:
            self.toggle_line_visibility(True)
            self.status.showMessage("👁 Guides shown again for the new one", 2500)

    def toggle_hline_drawing(self, checked):
        self.horizontal_line_drawing_mode = checked
        if checked:
            self._deactivate_tools(keep='hline')
            self._show_guides_for_tool()
            self._recall_tool_size('hline')
        # Don't clear lines when mode is deactivated - keep them visible
        self._update_cursor_and_status()

    def toggle_free_line_drawing(self, checked):
        self._drop_grad_edit()          # 🌈 handles belong to the line just drawn
        self.free_line_drawing_mode = checked
        if checked:
            self._deactivate_tools(keep='free_line')
            self._show_guides_for_tool()
            self._recall_line_size('free_line')
        if not checked:
            # Reset current line start when mode is deactivated
            had_pending = self.current_line_start is not None
            self.current_line_start = None
            self._clear_line_preview()
            # If a preview line was on screen, repaint the committed image cleanly
            if had_pending and self.current_image:
                self.display_image(self.current_image)
        self._update_cursor_and_status()
        if checked:
            self._mode_tool_hint()

    # -- ▦ the background see-through ------------------------------------
    #
    # A checkerboard where the background shows, as paint programs show
    # transparency; 💾 View as shown saves it transparent there. (The parts
    # of the sheet - 🎨 Painting only ... - never had the background in them.)

    _canvas_override = None     # a colour laid instead, for a moment (see _view_see_through)
    _CHECKER = None

    _IMPORT_MAX_SIDE = 4096     # px: an imported picture is kept at most this big

    # -- ⤓ merge down -----------------------------------------------------
    #
    # The selected layer into the one below, as they look: both laid again
    # at the view's resolution (the export's way, _render_sheet_part) - the
    # lower one plain, the upper one in its blend mode and opacity over it -
    # into one picture, the new layer's only mark (an image mark, as 📥).
    # It keeps the lower layer's name, colour dot, blend, opacity and ✨.
    # As in paint programs, the upper layer's blend is worked out against
    # the lower layer alone: where that is empty, its paint is laid as it is.
    # Ctrl+Z on the merged layer puts the two back (kept whole meanwhile).

    _MERGE_MAX_PIXELS = 40_000_000

    _MODE_LOOK = {'paint': ("🖍", "Paint: the brush lays its own colour"),
                  'knife': ("🔪", "Palette knife: flat paint with sharp edges, the blade kept "
                                  "across the stroke - with 🎨 paint load and 🧵 a weave it skips "
                                  "over the canvas as it runs thin"),
                  'erase': ("🧽", "Erase: the brush rubs out what is drawn on this layer - "
                                  "its tip, size, pressure and opacity - never the picture"),
                  'history': ("🕘", "History: paints the original picture back, the brush colour "
                                   "mixed in by Tint (in 🖌)"),
                  'blend': ("💧", "Blend: the brush colour mixes with what is under it (Mix in 🖌)"),
                  'smudge': ("👆", "Smudge: drags the colours under the pen along (Mix in 🖌)"),
                  'pick': ("🎯", "Pick blend: Blend with the colour under the pen where the "
                                 "stroke starts, picked like the eyedropper (Mix in 🖌)"),
                  'smear': ("🌊", "Smear: drags the paint under the pen into streaks, specks and "
                                  "lines pulled out sharp (Drag in 🖌)"),
                  'push': ("🧊", "Push (liquify): moves the paint under the pen along as a mass, "
                                 "crisp - Ice cracks it into fragments (Strength, Ice in 🖌)"),
                  'noise': ("🌫", "Noise: grain over the paint under the pen - film grain, even, "
                                  "specks or clouds; lines and shapes too (Amount, Grain, Colour in 🖌)"),
                  'distort': ("⚡", "Distort: the pixels under the pen displaced in hard steps, a "
                                    "glitch - bands slid, blocks knocked aside, rows stretched, "
                                    "colours split; lines and shapes too (Amount, Size, Shift, "
                                    "Split in 🖌)"),
                  'sharpen': ("🔍", "Sharpen: the paint under the pen made sharper - unsharp "
                                    "mask, soft edges snapped crisp, or local contrast; lines and "
                                    "shapes too (Amount, Radius, Threshold in 🖌)"),
                  'water': ("💦", "Water: a brush of clean water - the paint under it on this "
                                    "layer comes loose and runs, spreads and settles as it dries "
                                    "(Opacity: how much is wetted; Wetness in 🖌; the Tilt as the wet canvas's)"),
                  'fan': ("🪭", "Fan: the stroke pivots on where it started - rays, specks, "
                                "arcs or a solid sweep between that point and the pen (Fan, "
                                "Hairs, Hair width, Hole, Colour vary in 🖌)")}

    # 🔪 ⛰ what the knife lays is thick paint: its layer lit as relief, deep,
    # with high edges - the ridges along a knife stroke, its lip where it
    # lifted, catching the light and casting shadow (as in palette-knife
    # paintings). Turned on once for a layer that is flat; a layer with
    # its own impasto keeps it. Switched off in the Layers panel as usual.
    _KNIFE_IMPASTO = {'depth': 85, 'grooves': 70, 'edges': 75, 'edge_width': 5, 'gloss': 35}

    # -- 💧 drying: wet and dry paint ------------------------------------------
    #
    # Real paint stays wet for a while: a brush going through wet paint
    # takes it up and mixes it, but dry paint stays put and new paint just
    # lies over it (glazing). With a drying time set (canvas menu → 🎨 Real
    # paint) each layer keeps a clock map: when paint last went down where
    # (coarse - at most _WET_MAP_EDGE cells a side, in picture coordinates).
    # A stroke's stamps are laid onto it as the pen lifts. As a Blend /
    # Smudge / wet-hairs stroke starts, the view it picks up from is
    # weighted by how wet each spot is (brushes.wet_only): dry paint gives
    # nothing, like an empty spot - and a smudge lays what it carries over
    # dry paint instead of in its place. Paint stays fully wet for half the
    # drying time, then dries out by the end of it. What has no clock (the
    # picture, lines, shapes, paint from before) counts as wet - until
    # 🌬 Dry all now, which dries everything there. The clocks are for this
    # picture and this session only (not saved; undo leaves them).

    _WET_MAP_EDGE = 1536
    DRY_CHOICES = ((0, "Off - paint never dries"), (20, "20 s"), (60, "1 min"), (180, "3 min"),
                   (600, "10 min"))
    _WET_MODES = ('blend', 'pick', 'smudge')     # brushes that pick up paint (+ 🖌 wet hairs)
    _NOT_PAINT = ('erase', 'smear', 'push', 'noise', 'distort', 'water', 'sharpen')     # strokes that lay no new paint

    # 🎨 Paint load: the brush is dipped at each pen-down and runs out of
    # paint along the stroke - full, then thinner, down to a dry scrape (see
    # brushes.StampTrail._loaded). Painting brushes only: not Erase, Blend,
    # Smudge and the pixel tools, nor Spray or the plain round pen. The
    # value: tip widths a full brush lays at full opacity.
    LOAD_CHOICES = ((0, "Endless - never runs out"), (60, "Lots (~60 tip widths)"),
                    (24, "Some (~24 tip widths)"), (8, "Little (~8 tip widths)"))

    # 👁 Show wet paint: a cool sheen over the paint still wet, fading as it
    # dries (re-drawn every second while on). Strokes laid with drying on
    # show clearly; older paint (no clock) counts as wet until 🌬 Dry all
    # and shows only faintly, so the fresh strokes stand out.
    _WET_TINT = (70, 170, 255)

    _HOVER_STEP_PX = 4          # moves shorter than this keep the last direction

    # -- ⬚ select + transform ---------------------------------------------------
    #
    # Draw a lasso round marks on the selected layer (or click one): they get
    # a frame. Drag inside it to move them, a corner to scale them (around the
    # opposite corner), outside it to turn them (Shift: 15° steps). Enter or
    # a double-click applies, Esc cancels, Ctrl+Z undoes. Marks are data, so
    # the result is laid again from it - textured strokes stay sharp at any
    # size. While dragging, a picture of the selection made once follows the
    # pointer (cheap); the marks themselves change when it is applied.

    select_mode = False
    _sel = None             # the transform under way: see _start_selection
    _sel_hidden = None      # ids of the marks it holds, left out of the layer meanwhile
    _sel_lasso = None       # label points of a lasso being drawn
    _sel_drag = None        # (part, start pos in picture coords, transform at start, anchor)
    _transform_undo = None  # layer id -> [kept state, ...] for Ctrl+Z
    _SEL_HANDLE = 7         # px: a corner grabs within this
    _SEL_TURN_REACH = 60    # px outside the frame that still turn it; further starts a new lasso

    _SEL_CURSORS = {'move': Qt.SizeAllCursor, 'turn': Qt.PointingHandCursor,
                    'scale0': Qt.SizeFDiagCursor, 'scale2': Qt.SizeFDiagCursor,
                    'scale1': Qt.SizeBDiagCursor, 'scale3': Qt.SizeBDiagCursor}

    # -- ✂ crop ---------------------------------------------------------------
    #
    # A frame dragged over the picture as shown; everything outside it dims.
    # Applying cuts that area from the file at its real resolution - not from
    # the screen-capped pixmap - with the view's rotation / flips and any marks
    # burnt in. The original is never touched: the result is a new picture in
    # Downloads, slotted in right after the original. Effects (LUT, contrast …)
    # stay view settings, so they look the same on it and are not saved in it.

    _CROP_GRAB = 8      # px around the frame's edge that grab it

    # How finely a dragged ellipse is flattened into an outline. 64 segments is
    # smooth at any practical zoom and keeps the shape a plain polygon, so it
    # rotates and flips through the same mapper as every other mark.
    _ELLIPSE_SEGMENTS = 64

    _FILL_BUTTONS = ('lasso_fill_btn', 'polygon_fill_btn', 'polyline_btn', 'rect_fill_btn',
                     'frame_fill_btn',
                     'ellipse_fill_btn', 'triangle_fill_btn', 'gradient_fill_btn')

    # Shapes placed corner by corner with clicks rather than dragged out. A
    # polyline is a polygon fill without the fill: the same clicks, keys and
    # preview, finished as a line in the current colour and brush size.
    _CLICK_SHAPES = ('polygon', 'polyline')

    # -- drag preview ----------------------------------------------------
    #
    # Built to behave like free draw, which is the feel to match: the screen
    # mapping is worked out once per drag (free draw's drawing_cache), each
    # move does constant work, and the image label paces the repaints to the
    # frame rate and repaints only the pixels that changed.

    _EXACT_WITHIN = 0.0015      # this near 1:1, a layer image is shown exactly 1:1

    # -- ✨ stars along a line ---------------------------------------------
    #
    # A free line or polyline with 'stars' holding a 'band' (its width, picture
    # px) and a 'count': that many stars along the way, thrown off it as a
    # cloud is - thick in the middle, thinning out, round at bends and ends.
    # Kept as a count and offsets along / across each piece, so a move, turn
    # or scale takes the very same stars with it.

    _STAR_BAND = 160            # the band's width the first time (the size slider sets it)
    _STAR_BAND_DENSE = 2.0      # stars in it per area, against a shape's
    _STAR_BAND_THIN = 8.0       # a thinner band still gets the stars of one this many specks wide

    # -- 🌈 gradients on lines --------------------------------------------
    #
    # A free line or polyline with a 'gradient'. Straight, or radial: as a
    # fill's ('start', 'end' in picture coords). A bent polyline's is 'path':
    # it runs along the line, from 'a' to 'b' (shares of its length; 'start'
    # and 'end' are those points, where the handles show). Closed, it runs to
    # 'b' both ways round, so there is no seam. Painted only where the line
    # is, in tiles: a long thin diagonal costs its ink, not its whole box.

    _GRADIENT_TILE = 384        # device px

    # -- ✨ starfield fills ------------------------------------------------
    #
    # A shape with 'stars': {'seed', 'density' (stars per megapixel of
    # picture), 'speck' (the smallest star's width, picture px), 'big' (the
    # largest as a multiple of it), 'palette' (0xRRGGBB colours)} - laid as
    # random specks inside it, the same ones at every redraw and any size:
    # most tiny and faint, a few bigger and brighter. Data, like every mark.

    _STARS_MAX = 1_500_000      # stars in one shape, at most
    _STARS_BIG = 5.0            # the biggest star is this many times the smallest
    # A field with depth ('look': 2; a fill without it keeps the old look, 3 %
    # growing): nearly all the stars the smallest, a few medium, the big ones
    # rare - the bigger the fewer - and each as far away as chance puts it:
    # most far and faint, few near, bright and pin sharp.
    _STARS_MEDIUM = 0.007       # share of the stars that are medium (2.6..3.4x) ...
    _STARS_RARE = 0.0007        # ... and big (4..5.5x), about 1 in 1400
    _STARS_NEAR = 0.85          # depth from which a small star sits on one pixel

    # -- 🌈 the last gradient stays editable -------------------------------
    #
    # After a gradient is laid its guide stays on the canvas (while the tool
    # is on and nothing else was done since): its two ends and the middle
    # diamond can be dragged, and it is laid again as they move. A press
    # anywhere else starts a new one.

    _GRAD_GRAB = 16         # px around a handle that take it

    _jitter_patterns = None     # a few recent jitter patterns, see _jitter_pattern

    # -- polygon fill: corners placed by clicking ----------------------------
    #
    # Unlike the drag tools a polygon lives across many clicks, so it stays in
    # current_fill between them. A loose edge follows the pointer, and the
    # shape is filled by a double-click, Enter, or a click back on the first
    # corner. Backspace / Ctrl+Z take back the last corner; Esc cancels.

    _POLYGON_HINT = ("Polygon fill: click to place corners \u2014 double-click, Enter or "
                     "click the first corner to fill; Backspace removes the last corner, "
                     "Esc cancels")
    _POLYLINE_HINT = ("Polyline: click to place corners \u2014 double-click or Enter to finish, "
                      "click the first corner to close it; Backspace removes the last corner, "
                      "Esc cancels")
    _POLYGON_CLOSE_PX = 8     # a click this close to the first corner closes it

    _SPRAY_CURSOR_MAX = 256     # px: a bigger spray shows a cross with its size

    _CURSOR_OUTLINE_MAX = 512   # px: a textured tip's outline is traced for a brush up to this
    _CURSOR_RING_MAX = 512      # px: ... bigger, a ring this big at most

    _CURSOR_CACHE_MAX = 180     # ready outline cursors kept (2 tips × 90 angle steps)

    # Below this size (px) a hair tip's outline is a white blob that hides
    # the paint; it gets a thin ring with a crosshair outside it instead.
    _SMALL_HAIR_CURSOR = 20

    # The brush cursor's colour rim: light and steady (it blinked once, which
    # was distracting while painting).
    _CURSOR_RIM_ALPHA = 70

    # ───────────────────── Color Snap (eyedropper) tool ─────────────────────
    # Tools the eyedropper hands back to after a pick
    _RETURN_TOOLS = ('free_draw_tool_btn', 'eraser_tool_btn', 'line_tool_btn', 'hline_tool_btn',
                     'free_line_tool_btn', 'polyline_btn', 'lasso_fill_btn', 'polygon_fill_btn',
                     'rect_fill_btn', 'frame_fill_btn', 'ellipse_fill_btn', 'triangle_fill_btn',
                     'gradient_fill_btn')

    SNAP_PALETTE_LINES = 3      # lines of swatches the palette shows at most

    # Brush sizes run 1-1000px, but line work lives in the first twenty. A
    # square curve gives that range most of the track and still reaches 1000.
    # (400 until the effects and the stroke went to the graphics card: a big
    # brush costs the same per pen move as a small one there - see
    # tests/bench_paint.py; the Hair brush keeps its hairs' thickness past
    # 400 and takes more of them, see BristleStroke._make)
    _BRUSH_MAX = 1000

    #: Slider steps. 1000 rather than 100 so every px value in the range is
    #: reachable even where the curve is steepest.
    _BRUSH_STEPS = 1000

    _JITTER_KEYS = ('hue_jitter', 'sat_jitter', 'val_jitter')
    _JITTER_SHARE = (1.0, 0.8, 0.6)     # how a jitter from nothing spreads over hue / sat / value

    # 🧲 The colour picker stuck under 🖌 PAINT: its x offset from centred
    # under it (None: not stuck). Dragged near PAINT's bottom edge it snaps
    # there - lined up with PAINT's left edge, middle or right edge when
    # near them - and, let go there, follows PAINT (window moved or resized).
    _color_on_paint = None
    _COLOR_SNAP = 14            # px

    # -- the docks: the canvas's left and right edges -----------------------
    #
    # 🎨 Color, 🖌 Brush, 📚 Layers and 💉 Palette can dock on either side of
    # the canvas: dropped within _DOCK_ZONE of its left or right edge, a panel
    # docks there (a highlight shows the zone while it is dragged). Docked
    # panels stack down from the top in a fixed order - one that no longer
    # fits below starts a new column further in - follow the window when it
    # moves or resizes, and close up when one is shut or changes size. On the
    # right they stand clear of the panels lying on the canvas (DRAW, FILE /
    # NAV, EFFECTS ...). Dropped anywhere else a panel floats where it is put.
    # ⟲ (reset tool panels) docks Color, Brush and Layers on the left again.

    _DOCK_MARGIN = 8
    _DOCK_GAP = 6
    # px from the canvas's edge: dropped in here, a panel docks there (was
    # 200 - a panel put in a column of its own beside the dock snapped into it)
    _DOCK_ZONE = 48
    _DOCK_ORDER = ('color', 'brush', 'layers', 'palette')
    _DOCK_TITLES = {'color': "🎨 Color", 'brush': "🖌 Brush", 'layers': "📚 Layers",
                    'palette': "💉 Palette"}

    def moveEvent(self, event):
        super().moveEvent(event)
        self._dock_place_soon()

    _bake_gpu_failed = False

    _LIVE_FRAME_S = 0.008       # the stroke on screen at most this often (~120 a second)

    _HALO_YOUNG = 0.45          # the bleed's reach while the pen is down, share of its full
    _HALO_SETTLE_S = 1.2        # ... and how long it goes on spreading after the pen-up

    _flow_failed = False

    # the tips that are not water-borne: they never bleed, run or drip, wet canvas or not
    _DRY_TIPS = (brushes.OIL, brushes.FLAT, brushes.CHARCOAL, brushes.PENCIL, brushes.KNIFE)

    _FX_LIVE_S = 0.04       # the effects run at most this often while drawing (whole view)
    _FX_PIECE_S = 0.012     # ... and when only the changed piece runs through them

    # The list of marks each kind of undo step takes from (and ↷ puts back on).
    _UNDO_FIELDS = {'fill': 'drawn_fills', 'erase': 'erase_strokes', 'image': 'drawn_images',
                    'free_stroke': 'drawn_free_strokes', 'free_line': 'drawn_free_lines',
                    'hline': 'drawn_horizontal_lines', 'line': 'drawn_lines'}

    # Guides: marks made with the line tools, to measure against - the rest
    # (brush strokes, fills, snapshots) is the drawing itself.
    _GUIDE_KINDS = ('line', 'hline')        # (free lines and polylines: see _is_guide)
    guides_visible = True
    guides_opacity = 1.0        # 👁 right-click: all guides at once, over what each was drawn with

    # -- ∴ dot grid on the canvas ------------------------------------------
    #
    # Small dots at a fixed spacing in picture pixels, so they stay on the
    # canvas as it zooms, pans and turns - a guide, drawn over the view (the
    # label's paint and the GPU canvas's overlay), never part of the painting
    # nor of what is saved. Each a single pixel of the screen.

    _DOT_GRID_COLOUR = QColor(255, 214, 0, 230)
    _DOT_GRID_SPACINGS = (16, 32, 64, 128, 256, 512, 1024)
    _DOT_GRID_MIN_PX = 7            # at least this far apart on screen: else every 2nd, 4th ...

    _DOT_GRID_SIZES = (1, 2, 3, 4, 6)

    # -- ⌜ corner marks ----------------------------------------------------
    #
    # A small cross on each corner of the canvas (in ◧ Studio on each
    # side's corners): where the sheet starts, when it and the room around
    # it are both dark. Light with a dark rim - seen on any colour; a fixed
    # size on screen at any zoom. Only on screen, never saved; they show
    # with the guides hidden too. Toggled in the ✛ button's right-click menu.

    _CORNER_ARM = 10                        # screen px each way from the corner

    _wet_gpu_failed = False

    # -- ✛ cross grid ------------------------------------------------------
    #
    # Small crosses at a fixed spacing in picture pixels (Density), each a
    # set size in real screen pixels (Cross size, 5 by default) and 1 px thin,
    # in a colour of your own: a guide over the view, as the dot grid - never
    # part of the painting. While it shows it does go into what is saved or
    # copied (see _export_crosses, _view_with_crosses). Its own button beside
    # the grids; right-click it for density, size and colour.

    _CROSS_GRID_SPACINGS = (16, 24, 32, 48, 64, 96, 128, 192, 256, 384, 512, 768, 1024, 1536, 2048)
    _CROSS_GRID_SIZES = (3, 5, 7, 9, 13)

    _CROSS_GRID_THICKS = (1, 2, 3, 4)

    # A light blue-grey (#96A0AF): dark and light strokes both read against
    # it, as on the traditional mid grey - but a neutral grey picked or
    # mixed from a photo no longer melts into it, the cool ground sets warm
    # and neutral greys apart. Studio's canvas, a new sketch, the canvas
    # under a picture and a new Canvas layer all start on it.
    _CANVAS_FILL = (150, 160, 175)

    # ── ◧ Studio: a canvas beside the picture ─────────────────────────────

    # The strip between canvas and picture, as a share of the picture's
    # width: enough to read them as two sheets.
    _STUDIO_GAP = 0.03

    _studio_draw_was = None     # the DRAW panel's state before ◧ Studio moved it

    # -- 💼 Ova projects (.ova) ---------------------------------------------
    #
    # The painting - picture, mode (◧ Studio / sketch / canvas under the
    # picture), layers and every mark, the view - saved to one file to carry
    # on with later (see project_file). Ctrl+S saves (asks where the first
    # time), Ctrl+Shift+S saves as; an .ova opens like any file (Open, a drop,
    # a double-click once .ova is set to open with Ova Viewer).

    _project_path = None

    _lay_tick = None        # called after each mark laid into a layer's image (opening a project)

    # -- 💾 saving the painting, sharp at any size --------------------------
    #
    # Marks are data (stamps, points, outlines in picture coordinates), so
    # they can be laid again at any resolution: 2x is not the view blown up,
    # it is the drawing painted at twice the size. Pen and line widths grow
    # with it, so it looks the same - only finer.

    _exporting = False          # laying marks for a file: no screen caches touched
    _export_weave_over = False  # ... a file the 🧵 weave is laid over afterwards (thick ⛰ paint covers it)
    _export_pen_scale = 1       # ... and pen / line widths times this
    _export_no_paper = False    # ... and without canvas paper (a picture saved hidden)
    _EXPORT_MAX_SIDE = 16384
    _EXPORT_MAX_PIXELS = 80_000_000

    _export_tick = None             # called after each mark laid for a file (💾 progress)
    _export_picture_done = None     # ... and once the picture is down

    def toggle_always_on_top(self, checked):
        self.always_on_top = checked
        self.setWindowFlag(Qt.WindowStaysOnTopHint, checked)
        self._update_title()  # Update title to reflect always on top status
        self.show()  # Necessary to apply the window flag change immediately

    def toggle_fullscreen(self, checked=None):
        """Toggle fullscreen mode with enhanced error handling"""
        # If no parameter provided, toggle current state
        if checked is None:
            checked = not self.is_fullscreen
            
        print(f"toggle_fullscreen called with checked={checked}, current state={self.is_fullscreen}")
        
        try:
            if checked and not self.is_fullscreen:
                # Entering fullscreen
                print("Entering fullscreen mode...")
                self.normal_geometry = self.geometry()
                print(f"Stored geometry: {self.normal_geometry}")
                
                # Hide status bar in fullscreen
                self.statusBar().hide()
                
                # Use Qt's fullscreen method
                self.setWindowState(Qt.WindowFullScreen)
                self.showFullScreen()
                
                self.is_fullscreen = True
                self.activateWindow()
                self.raise_()
                self.setFocus()
                self.status.showMessage("FULLSCREEN MODE - Press Alt+F4 to exit, or Esc")
                
            elif not checked and self.is_fullscreen:
                # Exiting fullscreen
                print("Exiting fullscreen mode...")
                
                # Show status bar again
                self.statusBar().show()
                
                # Exit fullscreen using multiple methods
                self.setWindowState(Qt.WindowNoState)
                self.showNormal()
                
                if self.normal_geometry and self.normal_geometry.isValid():
                    print(f"Restoring geometry: {self.normal_geometry}")
                    self.setGeometry(self.normal_geometry)
                else:
                    print("Using default geometry")
                    self.resize(950, 650)
                    self.move(100, 100)
                
                self.is_fullscreen = False
                self.activateWindow()
                self.raise_()
                self.setFocus()
                self.status.showMessage("Fullscreen mode disabled")
            
            # Update button state
            if hasattr(self, 'fullscreen_btn'):
                self.fullscreen_btn.blockSignals(True)
                self.fullscreen_btn.setChecked(self.is_fullscreen)
                self.fullscreen_btn.blockSignals(False)
                
            print(f"Fullscreen toggle complete. New state: {self.is_fullscreen}")
            
        except Exception as e:
            print(f"Error in toggle_fullscreen: {e}")
            # Fallback: force exit
            self.force_exit_fullscreen()

    def exit_fullscreen(self):
        """Explicitly exit fullscreen mode"""
        print("exit_fullscreen called")
        if self.is_fullscreen:
            self.toggle_fullscreen(False)

    def force_exit_fullscreen(self):
        """Force exit fullscreen mode using multiple methods"""
        print("force_exit_fullscreen called - using all available methods")
        
        try:
            # Method 1: Set state and use showNormal
            self.is_fullscreen = False
            self.showNormal()
            
            # Method 2: Try setWindowState
            self.setWindowState(Qt.WindowNoState)
            
            # Method 3: Windows-specific API call (if available)
            if os.name == "nt" and ctypes:
                try:
                    # Get window handle
                    hwnd = int(self.winId())
                    # Force window to normal state using Windows API
                    ctypes.windll.user32.ShowWindow(hwnd, 1)  # SW_SHOWNORMAL = 1
                    ctypes.windll.user32.SetForegroundWindow(hwnd)
                    print("Used Windows API to force normal window state")
                except Exception as e:
                    print(f"Windows API call failed: {e}")
            
            # Method 4: Show status bar
            self.statusBar().show()
            
            # Method 5: Restore geometry if available
            if self.normal_geometry and self.normal_geometry.isValid():
                print(f"Force restoring geometry: {self.normal_geometry}")
                self.setGeometry(self.normal_geometry)
            else:
                print("No stored geometry, using default size")
                self.resize(950, 650)
                self.move(100, 100)
            
            # Method 6: Force window focus and update
            self.activateWindow()
            self.raise_()
            self.setFocus()
            self.update()
            self.repaint()
            
            # Update button states
            if hasattr(self, 'fullscreen_btn'):
                self.fullscreen_btn.blockSignals(True)
                self.fullscreen_btn.setChecked(False)
                self.fullscreen_btn.blockSignals(False)
            
            self.status.showMessage("Fullscreen mode force exited")
            print(f"Force exit complete. Window state: {self.windowState()}")
            
        except Exception as e:
            print(f"Error in force_exit_fullscreen: {e}")
            # Last resort: try to close and restart
            print("Last resort: attempting emergency close...")
            self.close()

    # ───────────── Effect settings panels (Value / Color / Object) ─────────────

    #: Which state attribute says an effect is on, keyed by panel.
    _EFFECT_ENABLED_ATTR = {
        'value_filter': 'value_filter_enabled',
        'color_groups': 'color_groups_enabled',
        'object_groups': 'object_groups_enabled',
        'edge_detection': 'edge_detection_enabled',
        'form_lines': 'form_lines_enabled',
        'iris': 'iris_enabled',
        'toon': 'toon_enabled',
        'grain': 'grain_enabled',
    }

    #: 🍭 Color Rules sliders: (key, label, lo, hi, default, tooltip)
    _TOON_CONTROLS = (
        ("families", "Families", 2, 12, 6,
         "How many colour families the picture is read in - each gets one "
         "replacement colour, the same in every value"),
        ("turn", "Turn", 0, 360, 0,
         "Turn every replacement colour round the hue wheel (°)"),
        ("variant", "Variant", 0, 99, 0,
         "Another palette: each number deals the colours out another way - the "
         "families exchange colours and the harmony starts elsewhere on the wheel. "
         "0 = from the picture's own main colour"),
        ("spread", "Contrast", 0, 100, 50,
         "Free: push the families apart round the wheel - close colours become "
         "contrasting ones. A harmony: how far the families sharing one of its "
         "colours fan out round it (0 = the very same hue)"),
        ("chroma", "Chroma", 0, 100, 55,
         "How saturated the replacements are: dull → saturated, but kept in the "
         "middle of the chart - less in the darks and lights"),
        ("keep", "Keep", 0, 100, 25,
         "How much of each colour's own variation stays inside its family "
         "(0 = one flat colour per family)"),
        ("flat", "Flat", 0, 100, 40,
         "Toon flattening: merge texture and noise into painted patches first"),
        ("bands", "Bands", 0, 12, 0,
         "Value steps, a toon's cel shading (0 = smooth values)"),
        ("opacity", "Opacity", 0, 100, 100,
         "Blend the effect over the original image (0 = original)"),
    )

    _TOON_GALLERY_SIZE = 9
    _TOON_GALLERY_DIM = 240     # px: the picture is previewed this big (longer side)

    def zoom_actual_size(self):
        """⟲: the picture at its real size - 100 %, one pixel of the file per
        pixel of the screen. Clicked again at 100 %: fitted to the window."""
        label = getattr(self, 'image_label', None)
        per = self._real_pixel_scale() if label is not None else None
        if per is None or per <= 0:
            return self.reset_zoom()
        target = 1.0 / per
        if abs(label.zoom_factor - target) <= 0.01 * target:
            self.reset_zoom()
            self.status.showMessage("Fitted to the window - ⟲ again for the real size (100 %)", 3000)
            return
        clamped = max(label.min_zoom, min(label.max_zoom, target))
        label.zoom_factor = clamped
        label.pan_offset_x = label.pan_offset_y = 0
        if self.current_image:
            self._smart_zoom_display()
        self._update_zoom_readout()
        if clamped != target:
            self.status.showMessage(f"As close to the real size as the zoom goes ({clamped * per * 100:.0f} %)", 3000)
        else:
            self.status.showMessage("Real size: 100 %, one picture pixel per screen pixel - "
                                    "⟲ again to fit the window", 3000)

    def reset_zoom(self):
        """Reset image zoom and pan to 100% with smart LUT caching"""
        if self.image_label and self._studio_floating():
            # (◧ the picture is in the floating panel: fitted is the canvas alone)
            if self._studio_float_fit(self.current_image, force=True):
                self._smart_zoom_display()
            self.status.showMessage("Fitted to the canvas - the picture is in the floating panel")
            return
        if self.image_label:
            self.image_label.reset_zoom()
            if self.current_image:
                self._smart_zoom_display()
            
            # Update status with processing awareness
            if (self.lut_enabled and hasattr(self, '_async_processing_state') and 
                self._async_processing_state and self.current_lut):
                progress = (self._async_processing_state['current_row'] / 
                          self._async_processing_state['total_rows']) * 100
                lut_name = self.current_lut_name if self.current_lut_name != "None" else "LUT"
                self.status.showMessage(f"Zoom reset to 100% - {lut_name} processing... {progress:.0f}%")
            else:
                self.status.showMessage("Zoom reset to 100%")

    def zoom_in(self):
        """Zoom in by 15% with smart LUT caching"""
        if self.image_label:
            current_zoom = getattr(self.image_label, 'zoom_factor', 1.0)
            new_zoom = min(current_zoom * 1.15, 8.0)
            self.image_label.zoom_factor = new_zoom
            if self.current_image:
                self._smart_zoom_display()
            
            # Update status with processing awareness
            if (self.lut_enabled and hasattr(self, '_async_processing_state') and 
                self._async_processing_state and self.current_lut):
                progress = (self._async_processing_state['current_row'] / 
                          self._async_processing_state['total_rows']) * 100
                lut_name = self.current_lut_name if self.current_lut_name != "None" else "LUT"
                self.status.showMessage(f"Zoom: {new_zoom:.1f}x - {lut_name} processing... {progress:.0f}%")
            else:
                self.status.showMessage(f"Zoom: {new_zoom:.1f}x")

    def zoom_out(self):
        """Zoom out by 15% with smart LUT caching"""
        if self.image_label:
            current_zoom = getattr(self.image_label, 'zoom_factor', 1.0)
            new_zoom = max(current_zoom / 1.15, 0.1)
            if current_zoom > 1.0 > new_zoom:
                new_zoom = 1.0              # stop at the fit once, then smaller
            if new_zoom <= 1.0 and not self.studio_mode:     # ◧ Studio keeps its pan
                self.image_label.pan_offset_x = self.image_label.pan_offset_y = 0
            self.image_label.zoom_factor = new_zoom
            if self.current_image:
                self._smart_zoom_display()
            
            # Update status with processing awareness
            if (self.lut_enabled and hasattr(self, '_async_processing_state') and 
                self._async_processing_state and self.current_lut):
                progress = (self._async_processing_state['current_row'] / 
                          self._async_processing_state['total_rows']) * 100
                lut_name = self.current_lut_name if self.current_lut_name != "None" else "LUT"
                self.status.showMessage(f"Zoom: {new_zoom:.1f}x - {lut_name} processing... {progress:.0f}%")
            else:
                self.status.showMessage(f"Zoom: {new_zoom:.1f}x")

    # -- 🎮 the canvas on the graphics card -------------------------------
    #
    # While painting (marks on the canvas, or the brush in hand) and the view
    # is one the graphics card can draw - the picture, the layers' own
    # images, the guides; no effects over the paint, no line / shape / crop /
    # select tool drawing its preview on the label - the GPU window is the
    # display: every redraw (a stroke ending, a zoom settling) is the layer
    # images drawn there, no frame put together on the CPU (~70 ms at each
    # pen-up). The CPU frame is made only when something reads its pixels
    # (_view_pixmap: colour pick, smudge, saving the view ...). The label
    # under it keeps its last frame (its size is what the stroke buffers
    # follow) and paints nothing meanwhile (see ImageLabel.paintEvent).

    _gpu_display = False        # the GPU window is the display now
    _cpu_frame_stale = False    # ... and the label's frame is behind it
    _force_cpu_frame = False    # making that frame now (see _view_pixmap)

    # -- ⛰ the brush pushes the paint it passes ---------------------------------
    #
    # On an impasto layer a brush moves the paint it goes through (GpuView's
    # plough_*): what stands above the level it rides at is scraped off and
    # pushed to its front edge - a bow of paint it carries, ridges it leaves at
    # its sides, a heap where it lifts. Its stamps give the steps (a quarter of
    # its radius apart), run on the card as the stroke is drawn
    # (_live_merge_impasto) and at the pen-up (_plough_close), which gives
    # memory what it did, kept on the mark (_lay_plough lays it again).

    # ⛰ The modes whose strokes move the paint's relief: Paint, and those that
    # work the paint already there (Blend, Smudge, Smear, ...) - they drag the
    # relief with the colour (the push), level what was there and leave the
    # brush's own marks (_bake_blend_stroke keeps their 'relief').
    _RELIEF_MODES = ('paint',) + tuple(brushes.PIXEL_MODES)

    _PLOUGH_LEVEL = 0.3         # the level the brush rides at: this much of its own paint's thickness
    _PLOUGH_KNIFE = 0.9         # 🔪 a knife pushes at least this much

    _FOOT = 64              # a footprint mask's px (see _plough_foot)
    _FOOT_SPAN = 1.2        # bristles: the mask spans this many brush spreads, centred
    _FOOT_STEPS = 8         # bristles: masks for pressure 0, 1/8 .. 1

    def flip_horizontal(self):
        """Flip the current image horizontally"""
        if self.current_image:
            self.flipped_h = not self.flipped_h
            # Update button appearance to show state
            if hasattr(self, 'flip_h_btn'):
                self.flip_h_btn.setChecked(self.flipped_h)
            # Clear caches since flip changes the image
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            self._begin_view_motion()       # the drawing flips at once, laid again after
            self.display_image(self.current_image)
            self.status.showMessage(f"Horizontal flip: {'ON' if self.flipped_h else 'OFF'}")
            # Disable/enable line tools when flip/rotation state changes
            try:
                self._sync_line_tools_state()
            except Exception:
                pass

    def flip_vertical(self):
        """Flip the current image vertically"""
        if self.current_image:
            self.flipped_v = not self.flipped_v
            # Update button appearance to show state
            if hasattr(self, 'flip_v_btn'):
                self.flip_v_btn.setChecked(self.flipped_v)
            # Clear caches since flip changes the image
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            self._begin_view_motion()       # the drawing flips at once, laid again after
            self.display_image(self.current_image)
            self.status.showMessage(f"Vertical flip: {'ON' if self.flipped_v else 'OFF'}")
            # Disable/enable line tools when flip/rotation state changes
            try:
                self._sync_line_tools_state()
            except Exception:
                pass

    def rotate_image_90(self):
        """Rotate the current image by 90 degrees"""
        if self.current_image:
            self.rotation_angle = (self.rotation_angle + 90) % 360
            # Clear caches since rotation changes the image
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            self._begin_view_motion()       # the drawing turns at once, laid again after
            # Redisplay the image with new rotation
            self.display_image(self.current_image)
            self.status.showMessage(f"Rotated to {self.rotation_angle}°")
            # Disable/enable line tools when flip/rotation state changes
            try:
                self._sync_line_tools_state()
            except Exception:
                pass

    def _sync_line_tools_state(self):
        """Enable or disable line tool buttons depending on rotation/flip state.
        When image is rotated or flipped we disable line drawing tools because
        coordinate math for drawing over rotated/flipped images is disabled.
        """
        # If any transform is active, disable line tools
        transforms_active = (getattr(self, 'rotation_angle', 0) != 0) or getattr(self, 'flipped_h', False) or getattr(self, 'flipped_v', False)
        # A textured tip's outline cursor turns with the view.
        if getattr(self, 'free_draw_mode', False) and self._brush_texture() is not None:
            self.apply_tool_cursor()

        # Buttons may not exist yet during startup; guard with hasattr
        for btn_name in ('line_tool_btn', 'hline_tool_btn', 'free_line_tool_btn'):
            if hasattr(self, btn_name):
                btn = getattr(self, btn_name)
                try:
                    btn.setEnabled(not transforms_active)
                    # When disabling, also uncheck and cancel drawing modes
                    if transforms_active:
                        if hasattr(btn, 'setChecked'):
                            try:
                                btn.setChecked(False)
                            except Exception:
                                pass
                except Exception:
                    # ignore failures to set UI state
                    pass

        # Clear any active drawing modes when transforms are active
        if transforms_active:
            self.line_drawing_mode = False
            self.horizontal_line_drawing_mode = False
            self.free_line_drawing_mode = False
            # Ensure the toolbar buttons reflect that
            if hasattr(self, 'line_tool_btn'):
                try: self.line_tool_btn.setChecked(False)
                except Exception: pass
            if hasattr(self, 'hline_tool_btn'):
                try: self.hline_tool_btn.setChecked(False)
                except Exception: pass
            if hasattr(self, 'free_line_tool_btn'):
                try: self.free_line_tool_btn.setChecked(False)
                except Exception: pass


    def copy_to_clipboard(self):
        """Copy the current displayed image (with all enhancements and lines) to clipboard"""
        if not self.current_image or not self._view_pixmap():
            self.status.showMessage("No image to copy")
            return
        
        try:
            # Get the currently displayed pixmap (this includes all enhancements and lines)
            current_pixmap = self.image_label.pixmap()
            
            if current_pixmap and not current_pixmap.isNull():
                # Copy to clipboard
                clipboard = QApplication.clipboard()
                clipboard.setPixmap(self._view_with_crosses(current_pixmap))        # ✛ while they show
                
                # Show confirmation message
                filename = os.path.basename(self.current_image)
                self.status.showMessage(f"Copied {filename} to clipboard (with enhancements and lines)")
            else:
                self.status.showMessage("No image available to copy")
                
        except Exception as e:
            self.status.showMessage(f"Error copying to clipboard: {str(e)}")

    def keyPressEvent(self, event):
        """Handle key press events with robust fullscreen exit"""
        # Debug print to help troubleshoot
        print(f"Key pressed: {event.key()}, Fullscreen: {self.is_fullscreen}")
        
        if event.key() == Qt.Key_Left:
            self.show_previous_image()
        elif event.key() == Qt.Key_Right:
            self.show_next_image()
        elif event.key() == Qt.Key_F11:
            # Toggle fullscreen mode
            print("F11 pressed - toggling fullscreen")
            self.toggle_fullscreen()
        elif event.key() == Qt.Key_Escape:
            # Priority 1: Exit fullscreen if in fullscreen mode
            if self.is_fullscreen:
                print("Escape pressed - exiting fullscreen")
                if event.modifiers() & Qt.ControlModifier:
                    print("Ctrl+Esc pressed - force exiting fullscreen")
                    self.force_exit_fullscreen()
                else:
                    self.exit_fullscreen()
            # Priority 2: Show UI if in minimal mode (UI hidden)
            elif not self._ui_chrome_visible():
                print("Escape pressed - restoring UI from minimal mode")
                self.toggle_toolbar_visibility(True)  # Show UI
            else:
                super().keyPressEvent(event)
        elif event.modifiers() & Qt.ControlModifier:
            if event.key() in (Qt.Key_Plus, Qt.Key_Equal):
                self.zoom_in()
            elif event.key() == Qt.Key_Minus:
                self.zoom_out()
            elif event.key() == Qt.Key_0:
                self.reset_zoom()
            elif event.key() == Qt.Key_H:
                self.flip_horizontal()
            elif event.key() == Qt.Key_V:
                self.flip_vertical()
            elif event.key() == Qt.Key_U:
                # Toggle UI visibility (minimal mode)
                is_ui_visible = self._ui_chrome_visible()
                self.toggle_toolbar_visibility(not is_ui_visible)
            elif event.key() == Qt.Key_R:
                # Reset all enhancements
                self.reset_enhancements()
            elif event.key() == Qt.Key_G:
                # Go to PDF/EPUB page or image number
                self._go_to_image_or_page()
            else:
                super().keyPressEvent(event)
        else:
            super().keyPressEvent(event)

    def mouseDoubleClickEvent(self, event):
        """Handle double-click events - exit fullscreen if in fullscreen mode"""
        if self.is_fullscreen:
            print("Double-click detected - exiting fullscreen")
            self.exit_fullscreen()
        else:
            super().mouseDoubleClickEvent(event)

    def changeEvent(self, event):
        """Pause playing media while minimised; resume it on restore.

        Minimising to the taskbar means the picture is gone, so letting a clip
        run on is just wasted decoding (and, with a dub track, sound from a
        window you cannot see). Only playback that was actually running is
        resumed, so a clip you had paused yourself stays paused.
        """
        try:
            if event.type() == QEvent.WindowStateChange:
                minimized = bool(self.windowState() & Qt.WindowMinimized)
                was = getattr(self, '_was_minimized', False)
                if minimized and not was:
                    self._hide_panels_for_minimize()
                elif was and not minimized:
                    self._show_panels_after_minimize()
                self._was_minimized = minimized
                self._sync_away()
        except Exception as e:
            print(f"changeEvent error: {e}")
        super().changeEvent(event)

    _TOUCH_PAN_PX_PER_MM = 8.0     # screen px the picture moves per mm the fingers move
    _TOUCH_PEN_QUIET_S = 0.4       # touch pans only once the pen has been off the tablet this long

    def closeEvent(self, event):
        """Handle window close event"""
        if not self._project_may_close():       # 💼 unsaved painting: saved, dropped or stay
            event.ignore()
            return
        self._note_last_work()                  # 🛟 ... and what the next start opens again
        self._end_safety()                      # 🛟 closed properly: nothing to recover
        watch = self.__dict__.get('_stall_watch')
        if watch is not None:
            watch.stop()
        player = getattr(getattr(self, 'image_label', None), '_media_player', None)
        if player is not None and self.__dict__.get('_media_path'):
            try:                                # ⏯ the app closed mid-video / song: kept
                self._note_media_position(self._media_path, player.position(),
                                          player.duration(), save=True)
            except RuntimeError:
                pass
        if getattr(self, '_touch_pan', None) is not None:
            self._touch_pan.stop()
        self._close_pdf()
        self._close_epub()
        self._close_cbr()
        worker = getattr(self, '_thumb_worker', None)
        if worker is not None:
            worker.stop()
        self._frame_timer.stop()
        if self._frame_cache is not None:
            self._frame_cache.stop()
        grid = getattr(self, '_thumb_grid', None)
        if grid is not None:
            grid.shutdown()
        from random_image_viewer.services import page_render
        page_render.shutdown()                  # the PDF page helpers stop too
        super().closeEvent(event)

    # -- 🛟 not losing a painting (services/safety) -------------------------
    #
    # A hang ended the app with an hour of painting in it, nothing saved and
    # nothing in the log to say where it stuck. Now: the painting autosaved
    # to the recovery folder when the pen rests, offered again at the next
    # start when the app did not close properly; a hang writes every
    # thread's stack (logs/hang_*.txt), a crash its own (logs/crash_*.txt).

    # Conservative: painting must feel good, a recovery copy a few minutes
    # old is enough (it was 2 s / 30 s, a big painting's save every minute).
    _AUTOSAVE_QUIET_S = 6.0     # this long after the last stroke ...
    _AUTOSAVE_GAP_S = 180.0     # ... and at most this often (longer when saving is slow)

    def report_startup_ready(self, launch_t0=None):
        """Record how long launch-to-interactive took and show it in the corner.

        Prefers the OS process-creation time so the figure covers interpreter
        start-up and the PyInstaller bootloader; ``launch_t0`` (a
        ``time.perf_counter()`` taken at the top of main) is the fallback when
        that is unavailable, and measures from Python entry instead.
        """
        # The GPU view's OpenGL set up now, while idle, not on the first zoom.
        QTimer.singleShot(2500, self._gpu_warm_up)
        QTimer.singleShot(700, self._maybe_welcome)     # 👋 the first start: what the app is for
        QTimer.singleShot(500, self._restore_work_mode)     # Look | Paint, as the app was left
        self._start_safety()
        if self.__dict__.get('_stall_watch') is None:
            # ⏳ busy over a second, whatever it is: a loader, and the cause logged
            from random_image_viewer.services.stall_watch import StallWatch
            self._stall_watch = StallWatch(self)
            self._stall_watch.start()
        try:
            seconds = process_uptime_seconds()
            source = "process launch"
            if seconds is None and launch_t0 is not None:
                seconds = time.perf_counter() - launch_t0
                source = "Python entry"
            if seconds is None:
                return
            self._startup_seconds = seconds
            from PySide6.QtCore import qVersion
            label = getattr(self, 'startup_label', None)
            if label is not None:
                version = get_version()
                # The build's date and time, not the commit hash: which exe
                # this is, at a glance (the full version is in the tooltip).
                built = get_build_time()
                when = (f"{built.day}.{built.month}.{built.year} {built:%H:%M}" if built
                        else "source")
                label.setText(f"v{short_version(version)} \u00b7 {when} \u00b7 {seconds:.2f}s")
                label.setToolTip(
                    f"Ova Viewer {version}\n"
                    + (f"Built {built:%d.%m.%Y %H:%M:%S}\n" if built else "")
                    + f"Ready in {seconds:.2f} s (from {source} to interactive)\n"
                    f"Python {sys.version.split()[0]} \u00b7 Qt {qVersion()}\n"
                    f"{'Frozen build' if getattr(sys, 'frozen', False) else 'Running from source'}")
            print(f"Startup: ready in {seconds:.2f}s (from {source})")
        except Exception as e:
            print(f"report_startup_ready error: {e}")

    def showEvent(self, event):
        """Override showEvent to ensure dark title bar is applied"""
        super().showEvent(event)
        
        # Apply dark title bar when window is shown for the first time
        if not hasattr(self, '_dark_title_applied'):
            self._dark_title_applied = True
            if is_windows_dark_mode():
                print("DEBUG: Ensuring dark title bar in showEvent")
                # Single clean attempt to apply dark mode
                success = enable_windows_dark_title_bar(self)
                if not success:
                    # If first attempt failed, try once more after a brief delay
                    QTimer.singleShot(100, lambda: enable_windows_dark_title_bar(self))

    # -- 📂 recent folders -----------------------------------------------------
    #
    # Every folder opened (the dialog, a drop, this list itself) is remembered,
    # newest first, in the settings - so the same folder is one click away the
    # next time the app starts, not a walk through the dialog.

    _RECENT_FOLDERS_MAX = 15

    def mousePressEvent(self, event):
        """Handle mouse press for window dragging and resizing in frameless mode."""
        # Only handle dragging/resizing when UI is hidden (frameless mode)
        if self.main_toolbar.isVisible() or not (self.windowFlags() & Qt.FramelessWindowHint):
            super().mousePressEvent(event)
            return

        if event.button() == Qt.LeftButton or event.button() == Qt.RightButton:
            self.drag_start_position = event.globalPosition().toPoint()
            
            # Check if we're near an edge for resizing (only for left-click)
            pos = event.position().toPoint()
            window_rect = self.rect()
            margin = self.resize_margin
            
            # Determine resize edge with proper corner detection
            resize_edge = ""
            at_left = pos.x() <= margin
            at_right = pos.x() >= window_rect.width() - margin
            at_top = pos.y() <= margin
            at_bottom = pos.y() >= window_rect.height() - margin
            
            # Handle corners first (combination of edges)
            if at_top and at_left:
                resize_edge = "topleft"
            elif at_top and at_right:
                resize_edge = "topright"
            elif at_bottom and at_left:
                resize_edge = "bottomleft"
            elif at_bottom and at_right:
                resize_edge = "bottomright"
            # Then handle single edges
            elif at_top:
                resize_edge = "top"
            elif at_bottom:
                resize_edge = "bottom"
            elif at_left:
                resize_edge = "left"
            elif at_right:
                resize_edge = "right"
            
            # Left-click: resize if on edge, otherwise drag
            # Right-click: always drag (even on edges)
            if event.button() == Qt.LeftButton and resize_edge:
                self.resizing = True
                self.resize_edge = resize_edge
                self.setCursor(self._get_resize_cursor(resize_edge))
            else:
                self.dragging = True
                self.setCursor(Qt.ClosedHandCursor)
        
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        """Handle mouse move for window dragging and resizing in frameless mode."""
        # Only handle dragging/resizing when UI is hidden (frameless mode)
        if self.main_toolbar.isVisible() or not (self.windowFlags() & Qt.FramelessWindowHint):
            super().mouseMoveEvent(event)
            return

        if event.buttons() & (Qt.LeftButton | Qt.RightButton):
            if self.dragging and self.drag_start_position:
                # Move window (works with both left and right mouse buttons)
                diff = event.globalPosition().toPoint() - self.drag_start_position
                self.move(self.pos() + diff)
                self.drag_start_position = event.globalPosition().toPoint()
            
            elif self.resizing and self.resize_edge and self.drag_start_position:
                # Resize window (only works with left mouse button)
                current_pos = event.globalPosition().toPoint()
                diff = current_pos - self.drag_start_position
                
                geometry = self.geometry()
                min_size = self.minimumSize()
                
                if "left" in self.resize_edge:
                    new_width = geometry.width() - diff.x()
                    if new_width >= min_size.width():
                        geometry.setLeft(geometry.left() + diff.x())
                        geometry.setWidth(new_width)
                
                if "right" in self.resize_edge:
                    new_width = geometry.width() + diff.x()
                    if new_width >= min_size.width():
                        geometry.setWidth(new_width)
                
                if "top" in self.resize_edge:
                    new_height = geometry.height() - diff.y()
                    if new_height >= min_size.height():
                        geometry.setTop(geometry.top() + diff.y())
                        geometry.setHeight(new_height)
                
                if "bottom" in self.resize_edge:
                    new_height = geometry.height() + diff.y()
                    if new_height >= min_size.height():
                        geometry.setHeight(new_height)
                
                self.setGeometry(geometry)
                self.drag_start_position = current_pos
        else:
            # Update cursor when hovering near edges
            pos = event.position().toPoint()
            window_rect = self.rect()
            margin = self.resize_margin
            
            resize_edge = ""
            at_left = pos.x() <= margin
            at_right = pos.x() >= window_rect.width() - margin
            at_top = pos.y() <= margin
            at_bottom = pos.y() >= window_rect.height() - margin
            
            # Handle corners first (combination of edges)
            if at_top and at_left:
                resize_edge = "topleft"
            elif at_top and at_right:
                resize_edge = "topright"
            elif at_bottom and at_left:
                resize_edge = "bottomleft"
            elif at_bottom and at_right:
                resize_edge = "bottomright"
            # Then handle single edges
            elif at_top:
                resize_edge = "top"
            elif at_bottom:
                resize_edge = "bottom"
            elif at_left:
                resize_edge = "left"
            elif at_right:
                resize_edge = "right"
            
            if resize_edge:
                self.setCursor(self._get_resize_cursor(resize_edge))
            else:
                self.setCursor(Qt.ArrowCursor)
        
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        """Handle mouse release to end dragging/resizing."""
        if event.button() == Qt.LeftButton or event.button() == Qt.RightButton:
            self.dragging = False
            self.resizing = False
            self.resize_edge = None
            self.drag_start_position = None
            self.setCursor(Qt.ArrowCursor)
        
        super().mouseReleaseEvent(event)

    def _get_resize_cursor(self, edge):
        """Get appropriate cursor for resize edge - matches standard window resize cursors."""
        if edge == "top" or edge == "bottom":
            return Qt.SizeVerCursor  # Vertical resize (↕)
        elif edge == "left" or edge == "right":
            return Qt.SizeHorCursor  # Horizontal resize (↔)
        elif edge == "topleft" or edge == "bottomright":
            return Qt.SizeFDiagCursor  # Diagonal resize (\)
        elif edge == "topright" or edge == "bottomleft":
            return Qt.SizeBDiagCursor  # Diagonal resize (/)
        else:
            return Qt.ArrowCursor

    def dragEnterEvent(self, event):
        """Accept folder, document, image, and video drops (single or multiple)."""
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            for url in urls:
                if url.isLocalFile():
                    file_path = url.toLocalFile()
                    if os.path.isdir(file_path):
                        event.acceptProposedAction()
                        return
                    ext = os.path.splitext(file_path)[1].lower()
                    if ext in PLAYLIST_EXTENSIONS:
                        event.acceptProposedAction()
                        return
        event.ignore()

    def dragMoveEvent(self, event):
        """Handle drag move events."""
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        """Open dropped folders, documents, images, or videos.

        A single dropped file/folder uses the standalone open path. Multiple
        URLs, or any folder drop, build a mixed playlist that walks images,
        videos, GIFs, PDFs, EPUBs, and CBR/CBZ archives in sequence.
        """
        if not event.mimeData().hasUrls():
            event.ignore()
            return

        # If a background scan is already running, refuse new drops rather
        # than building a half-merged playlist on top of the in-flight one.
        if self._scan_in_progress:
            self.status.showMessage(
                "Already scanning a folder — please wait for the current "
                "scan to finish."
            )
            event.ignore()
            return

        local_paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if self.open_paths(local_paths, source="dropped", append=self._wants_add()):
            event.acceptProposedAction()
        else:
            event.ignore()
