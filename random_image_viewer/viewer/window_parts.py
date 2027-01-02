"""What the main window is built from, beside the window itself: a stroke's record, the
thin status lines, the small overlays (PDF loading, video controls). Moved out of
main_window.py as they were; main_window imports them all, so `from ...main_window import
Stroke` still works."""
import sys
import time

try:
    import ctypes
    import ctypes.wintypes
except ImportError:
    ctypes = None

from PySide6.QtWidgets import (
    QLabel,
    QVBoxLayout,
    QWidget,
    QToolButton,
    QSlider,
    QHBoxLayout,
    QGraphicsOpacityEffect,
)
from PySide6.QtGui import QPixmap, QPainter, QColor, QPen, QFont, QImage, QFontMetrics
from PySide6.QtCore import (
    Qt,
    QTimer,
    QRect,
    QRectF,
    QEvent,
    QPropertyAnimation,
    QEasingCurve,
    QThread,
    QPoint,
    Signal,
    QObject,
)
from random_image_viewer.drawing import brushes
from random_image_viewer import look
from random_image_viewer.widgets.video_timeline import SeekSlider, ThumbnailPopup


class ImageMark(dict):
    """A mark kept as pixels (a Blend stroke), a dict like any other - with a
    place for what Stroke.pending holds: laid into its layer on the card at
    the pen-up, memory not caught up yet (see CanvasRasterMixin._card_lay)."""

    pending = None


class Stroke(list):
    """A brush stroke, plus the size and colour it was drawn with.

    Marks are re-painted from scratch on every render, so without this the
    pen settings were read live and changing the brush size or colour
    retroactively restyled everything already on the canvas. Subclassing
    ``list`` keeps it a plain sequence of points for every other consumer.
    """

    __slots__ = ('thickness', 'color', 'texture', 'stamps', 'flat', 'render', 'history', 'erase',
                 'pic_width', 'clip', 'gpu_render', 'halo', 'flow', 'pending', 'body', 'heap', 'plough', 'wet_card', 'comb')

    def __init__(self, points=(), thickness=None, color=None, texture=None, stamps=None,
                 flat=False):
        super().__init__(points)
        # ⛰ how much paint the brush laid (its Body, 1.0 = 100 %): the stroke's
        # thickness on an impasto layer
        self.body = 1.0
        # ⛰ ... and how much of it was heaped where the brush lifted (its Heap, 1.0 = 100 %)
        self.heap = 1.0
        # ⛰ ... and the furrows its hairs combed along it (its Furrows, 0..1; 0: a
        # stroke from before there were any)
        self.comb = 0.0
        # ⛰ the paint it pushed along on an impasto layer ({'scrape', 'add', 'corners'},
        # see _plough_close), or None
        self.plough = None
        # 🖌 a wet hair stroke's colours, still on the card (gpu_flat.WetCarry.keep):
        # read into its stamps when memory wants them (_hair_read), or None
        self.wet_card = None
        # 🎮 just drawn, laid into its layer's texture on the card and not read back
        # yet: {'to_screen', 'fbo', 'sync', 'box', 'serial', ...} - its .render is made
        # from it when the layer's image in memory catches up (_card_render). Else None.
        self.pending = None
        # 💦 its bleed into a wet canvas ({'image', 'corners'}), or None
        self.halo = None
        # 🌊 its paint as it flowed and dried ({'image', 'corners'}: laid in place
        # of its stamps), {'pending': True} while it still flows on the card, or None
        self.flow = None
        # 🎮 its render came from the GPU brush (an erase one burns in from it too)
        self.gpu_render = False
        # A round-pen stroke's width in picture pixels as drawn (its layer's
        # image keeps it so); None for older ones and textured strokes.
        self.pic_width = None
        # The outline (picture points) it stays inside, or None: a shape run
        # over with the brush (a mode other than Paint).
        self.clip = None
        # (view transform, image, top-left): the stroke as drawn live, reused
        # while the view is unchanged (see RandomImageViewer._paint_layer_marks).
        self.render = None
        # 🕘 History: the tint (0..1) - the stroke paints the picture back.
        self.history = None
        # 🧽 Erase: the stroke rubs paint out of its layer (only the layer's
        # own image - never the picture or the layers under it).
        self.erase = False
        self.thickness = thickness
        self.color = color
        # A textured brush: the PNG and the stamps laid while drawing (see
        # brushes.StampTrail), and whether they build up (see FlatStroke).
        # The points stay for anything reading the path.
        self.texture = texture
        self.stamps = stamps
        self.flat = flat


def _shift_between(a, b, tol=1e-6):
    """QPoint that moves what transform *a* laid to where *b* lays it, when
    the two differ only by a whole-pixel offset (a pan); else None."""
    lin_a, lin_b = (a.m11(), a.m12(), a.m21(), a.m22()), (b.m11(), b.m12(), b.m21(), b.m22())
    if any(abs(x - y) > tol * max(1.0, abs(x), abs(y)) for x, y in zip(lin_a, lin_b)):
        return None
    dx, dy = b.dx() - a.dx(), b.dy() - a.dy()
    if abs(dx - round(dx)) > 1e-3 or abs(dy - round(dy)) > 1e-3:
        return None
    return QPoint(round(dx), round(dy))


def _same_transform(a, b, tol=1e-6):
    """True when QTransforms *a* and *b* are equal, give or take float noise."""
    return all(abs(x - y) <= tol * max(1.0, abs(x), abs(y)) for x, y in zip(
        (a.m11(), a.m12(), a.m21(), a.m22(), a.dx(), a.dy()),
        (b.m11(), b.m12(), b.m21(), b.m22(), b.dx(), b.dy())))


class _ResizeHook(QObject):
    """Calls *callback* when the widget it watches is resized or shown."""

    def __init__(self, callback, parent=None):
        super().__init__(parent)
        self._callback = callback

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Resize, QEvent.Show, QEvent.LayoutRequest):
            self._callback()
        return False


class _BusyLine(QWidget):
    """A thin line along the bottom of the status bar: work under way in
    the background (marks being laid again after a zoom), filled as far as
    it got. Not in the bar's layout - it lies over its bottom edge."""

    HEIGHT = 3
    FILL = QColor(look.highlight())         # the icons' colour (was amber: it shouted)

    def __init__(self, bar):
        super().__init__(bar)
        self._bar = bar
        self._fraction = 0.0
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setToolTip("")
        self.hide()

    def show_progress(self, fraction):
        self._fraction = max(0.0, min(1.0, fraction))
        bar = self._bar
        self.setGeometry(0, bar.height() - self.HEIGHT, bar.width(), self.HEIGHT)
        self.raise_()
        if not self.isVisible():
            self.show()
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(255, 255, 255, 40))
        p.fillRect(0, 0, round(self.width() * self._fraction), self.height(), self.FILL)
        p.end()


class _SlideshowLine(QWidget):
    """⏳ A 1 px line (look.highlight: the icons' colour) along the top edge of the status bar: how much
    of the slideshow's interval has gone (⚡ in the viewer, ▶ in the grid),
    to time a gesture drawing by, with every panel and toolbar closed. With
    the status bar hidden (immersive, full screen) it lies along the bottom
    edge of the window instead. It asks *progress* (0..1, or None: no show
    running) ~30 times a second and repaints only when its end moves a
    pixel - over the status bar, never over the canvas, nothing is drawn
    again for it there."""

    FILL = QColor(look.highlight())         # the colour of a tool that is on (was yellow)
    TRACK = QColor(255, 255, 255, 28)

    def __init__(self, window, status, progress):
        super().__init__(window)
        self._window = window
        self._status = status
        self._progress = progress
        self._px = -1
        self._on = True
        self._label = None          # ⏳ the small "0:07 / 0:30" readout (see set_label)
        self._total = None
        self._text = None
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.hide()
        self._poll = QTimer(self)
        self._poll.setInterval(33)
        self._poll.timeout.connect(self._refresh)

    def set_enabled(self, on):
        self._on = bool(on)
        self.wake()

    def set_label(self, label, total):
        """Keep *label* showing the time gone / *total*() seconds as the line
        moves - its text changes once a second, hidden with the line."""
        self._label, self._total = label, total
        self._refresh()

    @staticmethod
    def _clock(seconds):
        s = int(seconds)
        m, s = divmod(s, 60)
        return f"{m // 60}:{m % 60:02d}:{s:02d}" if m >= 60 else f"{m}:{s:02d}"

    def _show_time(self, f):
        label = self._label
        if label is None:
            return
        total = self._total() if f is not None else None
        text = (f"{self._clock(f * total)} / {self._clock(round(total))}"
                if total else None)
        if text != self._text:
            self._text = text
            if text is None:
                label.hide()
            else:
                label.setText(text)
                label.show()

    def wake(self):
        """A show started (or the line was turned on): follow it."""
        if self._on and not self._poll.isActive():
            self._poll.start()
        self._refresh()

    def _refresh(self):
        f = self._progress() if self._on else None
        self._show_time(f)
        if f is None or self._window.isMinimized():
            if self.isVisible():
                self.hide()
            self._px = -1
            if f is None:
                self._poll.stop()           # nothing running: no polling either
            return
        st = self._status
        if st.isVisible():
            top = st.mapTo(self._window, QPoint(0, 0))
            geo = QRect(top.x(), top.y(), st.width(), 1)
        else:
            geo = QRect(0, self._window.height() - 1, self._window.width(), 1)
        if self.geometry() != geo:
            self.setGeometry(geo)
            self._px = -1
        px = round(geo.width() * max(0.0, min(1.0, f)))
        if not self.isVisible():
            self.show()
            self.raise_()
        if px != self._px:
            self._px = px
            self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.fillRect(self.rect(), self.TRACK)
        if self._px > 0:
            p.fillRect(0, 0, self._px, self.height(), self.FILL)
        p.end()


def _still_answering():
    """Long work in the app's own thread: tell Windows the app is alive.
    Without a look at its message queue for 5 s, Windows takes it for hung -
    'not responding', and its windows (this card too) shown as a frozen black
    ghost. A look that takes nothing out (PM_NOREMOVE) - no click or key is
    handled half way through the work."""
    if sys.platform != 'win32':
        return
    try:
        import ctypes
        from ctypes import wintypes
        msg = wintypes.MSG()
        ctypes.windll.user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
    except Exception:
        pass


class _ProgressCard(QWidget):
    """⏳ A card in the middle of the canvas for work that keeps the app busy
    for a while - saving, opening a project, a shape run over with the
    brush: what it is, how far it got and the step it is on. The work runs
    in the app's own thread, so each change is painted straight away
    (repaint), never left to an event loop that does not come."""

    W, H = 340, 92
    FILL = QColor(look.highlight())         # the icons' colour, as the busy line

    def __init__(self, viewer):
        super().__init__(viewer, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._viewer = viewer
        self.title, self.what, self.fraction = "", "", 0.0
        self._shown_at = 0.0
        self.resize(self.W, self.H)
        self.hide()

    def start(self, title):
        self.title, self.what, self.fraction = title, "", 0.0
        self._last = 0.0
        canvas = getattr(self._viewer, 'image_label', None)
        area = (QRect(canvas.mapToGlobal(QPoint(0, 0)), canvas.size())
                if canvas is not None and canvas.isVisible() else self._viewer.frameGeometry())
        self.move(area.center().x() - self.W // 2, area.center().y() - self.H // 2)
        watch = self._viewer.__dict__.get('_stall_watch')
        if watch is not None and not self.isVisible():
            watch.hold()                # ⏳ this card says it already
        self.show()
        self.raise_()
        self.repaint()
        _still_answering()

    def set(self, fraction, what=None):
        """How far (0..1) and the step it is on; painted at most ~30 times a
        second (the callers report per mark)."""
        self.fraction = max(self.fraction, max(0.0, min(1.0, float(fraction))))
        if what is not None:
            self.what = what
        now = time.monotonic()
        if self.isVisible() and (now - self._last > 0.033 or self.fraction >= 1.0):
            self._last = now
            self.repaint()
            _still_answering()


    def finish(self):
        watch = self._viewer.__dict__.get('_stall_watch')
        if watch is not None and self.isVisible():
            watch.release()
        self.hide()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(QPen(QColor(255, 255, 255, 30), 1))
        p.setBrush(QColor(30, 31, 34, 238))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)
        m = 16
        font = QFont(self.font())
        font.setPointSizeF(10.5)
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor(235, 235, 235))
        p.drawText(QRect(m, 12, self.W - 2 * m - 50, 22), Qt.AlignLeft | Qt.AlignVCenter, self.title)
        p.setPen(self.FILL)
        p.drawText(QRect(self.W - m - 60, 12, 60, 22), Qt.AlignRight | Qt.AlignVCenter,
                   f"{self.fraction * 100:.0f}%")
        bar = QRectF(m, 42, self.W - 2 * m, 8)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 28))
        p.drawRoundedRect(bar, 4, 4)
        if self.fraction > 0:
            p.setBrush(self.FILL)
            p.drawRoundedRect(QRectF(bar.x(), bar.y(), max(8.0, bar.width() * self.fraction), bar.height()), 4, 4)
        font.setBold(False)
        font.setPointSizeF(9)
        p.setFont(font)
        p.setPen(QColor(170, 170, 170))
        p.drawText(QRect(m, 58, self.W - 2 * m, 22), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(font).elidedText(self.what, Qt.ElideRight, self.W - 2 * m))
        p.end()


class _PenProximityWatch(QObject):
    """Keeps viewer._pen_near: True from the pen coming near the tablet
    until it leaves (Qt sends the application these, not a widget)."""

    def __init__(self, viewer):
        super().__init__(viewer)
        self._viewer = viewer

    def eventFilter(self, obj, event):
        t = event.type()
        if t == QEvent.TabletEnterProximity:
            self._viewer._pen_near = True
        elif t == QEvent.TabletLeaveProximity:
            self._viewer._pen_near = False
        return False


class _StrokeEndWatch(QObject):
    """A stroke (or erase) left open: the pen or mouse let go somewhere the
    canvas never heard of it - over a panel lying on the canvas (a window of
    its own above the GPU canvas), outside the window, the app losing focus.
    Left open, the app took it for a stroke still under way: two fingers
    would not pan or zoom, the tool kept acting as if drawing - until another
    tool was picked. Any release anywhere, or focus going, ends it."""

    def __init__(self, viewer):
        super().__init__(viewer)
        self._viewer = viewer
        self._queued = False

    def eventFilter(self, obj, event):
        t = event.type()
        if t in (QEvent.TabletRelease, QEvent.MouseButtonRelease, QEvent.ApplicationDeactivate,
                 QEvent.WindowDeactivate, QEvent.TabletLeaveProximity):
            v = self._viewer
            if (getattr(v, 'is_drawing_free_stroke', False) or getattr(v, 'is_erasing', False)) \
                    and not self._queued:
                # after the canvas has had the event (its own release ends it)
                self._queued = True
                QTimer.singleShot(0, self._check)
        return False

    def _check(self):
        self._queued = False
        self._viewer._end_stale_stroke()


class RulerLine(float):
    """A vertical / horizontal ruler line position, plus the size and colour
    it was placed with.

    Same idea as :class:`Stroke`: stored as a bare number the line was
    painted with the live pen, so moving the brush slider resized every ruler
    line already on the canvas. Subclassing ``float`` keeps it a plain
    coordinate for every other consumer (arithmetic, ``in`` checks, undo).
    """

    __slots__ = ('thickness', 'color')

    def __new__(cls, position, thickness=None, color=None):
        obj = super().__new__(cls, position)
        obj.thickness = thickness
        obj.color = color
        return obj


class PdfHiresWorker(QThread):
    """Render a single PDF page (or a 2/3-page spread) at high resolution off
    the GUI thread.

    Emits :attr:`ready` with ``(start_page, count, target, QImage)`` when done.
    A ``QImage`` is produced (not a ``QPixmap``) because only ``QImage`` may be
    built off the main thread; the receiver converts it to a ``QPixmap``.
    """

    ready = Signal(int, int, int, object)

    def __init__(self, pdf_doc, start_page, count, target, parent=None):
        super().__init__(parent)
        self._pdf_doc = pdf_doc
        self._start_page = start_page
        self._count = count
        self._target = target

    def run(self):
        try:
            if self._count > 1:
                img = self._pdf_doc.render_spread_qimage(
                    self._start_page, self._count, self._target)
            else:
                img = self._pdf_doc.render_page_qimage(
                    self._start_page, self._target)
        except Exception as e:
            print(f"PdfHiresWorker error: {e}")
            img = None
        if img is not None:
            self.ready.emit(self._start_page, self._count, self._target, img)


class PdfLoadingOverlay(QWidget):
    """Semi-transparent overlay with a spinning arc and progress text."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.setAutoFillBackground(False)
        self._angle = 0
        self._text = "Loading PDF…"
        self._progress_text = ""
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        if parent:
            parent.installEventFilter(self)
        self.hide()

    # ── public API ──────────────────────────────────────────────
    def start(self, text="Loading PDF…"):
        self._text = text
        self._progress_text = ""
        self._angle = 0
        self._reposition()
        self.show()
        self.raise_()
        self._timer.start(30)  # ~33 fps spinner

    def set_progress(self, done, total):
        pct = int(done / total * 100) if total else 0
        self._progress_text = f"{done} / {total} pages  ({pct}%)"
        self.update()

    def finish(self):
        self._timer.stop()
        self.hide()

    # ── internals ──────────────────────────────────────────────
    def _tick(self):
        self._angle = (self._angle + 5) % 360
        self.update()

    def _reposition(self):
        if self.parent():
            self.setGeometry(self.parent().rect())

    def eventFilter(self, obj, event):
        if obj is self.parent() and event.type() == QEvent.Resize:
            self._reposition()
        return False

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        # Dim background
        p.fillRect(self.rect(), QColor(0, 0, 0, 140))

        cx, cy = self.width() // 2, self.height() // 2

        # Spinning arc
        arc_size = min(self.width(), self.height()) // 5
        arc_rect = QRect(cx - arc_size // 2, cy - arc_size // 2 - 20,
                         arc_size, arc_size)
        pen = QPen(QColor(100, 180, 255), 4)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawArc(arc_rect, self._angle * 16, 270 * 16)

        # Title text
        p.setPen(QColor(255, 255, 255))
        p.setFont(QFont("Segoe UI", 13, QFont.Bold))
        p.drawText(self.rect().adjusted(0, arc_size // 2 + 10, 0, 0),
                   Qt.AlignHCenter | Qt.AlignTop, self._text)

        # Progress text
        if self._progress_text:
            p.setFont(QFont("Segoe UI", 10))
            p.setPen(QColor(180, 180, 180))
            p.drawText(self.rect().adjusted(0, arc_size // 2 + 40, 0, 0),
                       Qt.AlignHCenter | Qt.AlignTop, self._progress_text)

        p.end()


class VideoControlsOverlay(QWidget):
    """Floating translucent video controls panel that appears on mouse hover.

    Sits at the top of the image label (kept clear of bottom-anchored
    subtitles, which it would otherwise visually collide with), auto-hides
    after a few seconds of inactivity — classic video-player behaviour.
    """

    HIDE_DELAY_MS = 2500
    PANEL_HEIGHT = 56
    PANEL_MARGIN = 16

    def __init__(self, parent_label):
        super().__init__(parent_label)
        self._parent_label = parent_label
        self.setAutoFillBackground(False)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setCursor(Qt.ArrowCursor)

        self._opacity = QGraphicsOpacityEffect(self)
        self._opacity.setOpacity(0.0)
        self.setGraphicsEffect(self._opacity)

        self._fade_anim = QPropertyAnimation(self._opacity, b"opacity", self)
        self._fade_anim.setDuration(250)
        self._fade_anim.setEasingCurve(QEasingCurve.InOutQuad)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._fade_out)

        self._visible_state = False
        self._duration_ms = 0
        self._position_ms = 0
        self._is_playing = False
        self._is_muted = False
        self._viewer = None

        self._build_ui()
        # Preview card for the position under the pointer (see _on_hover_time)
        self._thumb = ThumbnailPopup(parent_label)
        self._thumb_ms = None
        self._thumb_x = 0
        self.hide()
        parent_label.installEventFilter(self)

    # ── build UI ──────────────────────────────────────────────
    def _build_ui(self):
        self.setStyleSheet("VideoControlsOverlay { background: transparent; }")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        container = QWidget(self)
        container.setObjectName("vco_container")
        container.setStyleSheet("""
            #vco_container {
                background: rgba(20, 20, 20, 200);
                border-radius: 10px;
            }
            QLabel { color: #ddd; font-size: 11px; }
            QToolButton {
                color: #ddd; background: transparent;
                border: none; font-size: 14px;
            }
            QToolButton:hover {
                background: rgba(255,255,255,40);
                border-radius: 4px;
            }
            QToolButton:checked {
                background: rgba(100, 180, 255, 170);
                border-radius: 4px;
            }
            QToolButton:disabled { color: #777; }
            QSlider::groove:horizontal {
                height: 6px;
                background: rgba(255,255,255,50);
                border-radius: 3px;
            }
            QSlider::handle:horizontal {
                background: #fff;
                width: 14px; height: 14px;
                margin: -4px 0;
                border-radius: 7px;
            }
            QSlider::sub-page:horizontal {
                background: rgba(100, 180, 255, 200);
                border-radius: 3px;
            }
        """)

        c_layout = QVBoxLayout(container)
        c_layout.setContentsMargins(12, 6, 12, 8)
        c_layout.setSpacing(4)

        self._seek_slider = SeekSlider(Qt.Horizontal)
        self._seek_slider.setRange(0, 0)
        self._seek_slider.setFixedHeight(18)
        self._seek_slider.sliderMoved.connect(self._on_seek)
        self._seek_slider.hover_time.connect(self._on_hover_time)
        self._seek_slider.hover_left.connect(self.hide_thumbnail)
        c_layout.addWidget(self._seek_slider)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(6)

        self._play_btn = QToolButton()
        self._play_btn.setText("\u25b6")
        self._play_btn.setFixedSize(28, 28)
        self._play_btn.clicked.connect(self._on_play_pause)
        ctrl_row.addWidget(self._play_btn)

        self._time_label = QLabel("0:00 / 0:00")
        self._time_label.setFixedHeight(22)
        ctrl_row.addWidget(self._time_label)

        ctrl_row.addStretch()

        # Autoplay next / dub audio also live on the main toolbar, but that is
        # hidden in minimal and panel layouts — mirror them here so they are
        # reachable whenever a video is on screen.
        self._loop_btn = QToolButton()
        self._loop_btn.setText("\U0001f501")
        self._loop_btn.setCheckable(True)
        self._loop_btn.setToolTip("Loop: play this video or GIF again when it ends")
        self._loop_btn.setFixedSize(28, 28)
        self._loop_btn.clicked.connect(self._on_loop_toggle)
        ctrl_row.addWidget(self._loop_btn)

        self._autoplay_btn = QToolButton()
        self._autoplay_btn.setText("\u23ed")
        self._autoplay_btn.setCheckable(True)
        self._autoplay_btn.setToolTip(
            "Autoplay next: advance when this video or GIF finishes")
        self._autoplay_btn.setFixedSize(28, 28)
        self._autoplay_btn.clicked.connect(self._on_autoplay_toggle)
        ctrl_row.addWidget(self._autoplay_btn)

        self._subs_btn = QToolButton()
        self._subs_btn.setText("\U0001f4ac")
        self._subs_btn.setCheckable(True)
        self._subs_btn.setFixedSize(28, 28)
        self._subs_btn.clicked.connect(self._on_subs_toggle)
        # right-click: which subtitles - built into the video (an mkv's tracks)
        # or the .srt / .vtt beside it
        self._subs_btn.setContextMenuPolicy(Qt.CustomContextMenu)
        self._subs_btn.customContextMenuRequested.connect(
            lambda pos: self._viewer and self._viewer.subtitle_track_menu(
                self._subs_btn.mapToGlobal(pos)))
        ctrl_row.addWidget(self._subs_btn)

        self._dub_btn = QToolButton()
        self._dub_btn.setText("\U0001f3b5")
        self._dub_btn.setCheckable(True)
        self._dub_btn.setToolTip(
            "Dub audio: play a sibling audio file with the same name "
            "(clip.mp4 \u2192 clip.mp3) instead of the video's own track")
        self._dub_btn.setFixedSize(28, 28)
        self._dub_btn.clicked.connect(self._on_dub_toggle)
        ctrl_row.addWidget(self._dub_btn)

        self._mute_btn = QToolButton()
        self._mute_btn.setText("\U0001f50a")
        self._mute_btn.setFixedSize(28, 28)
        self._mute_btn.clicked.connect(self._on_mute_toggle)
        ctrl_row.addWidget(self._mute_btn)

        self._volume_slider = QSlider(Qt.Horizontal)
        self._volume_slider.setRange(0, 100)
        self._volume_slider.setValue(50)
        self._volume_slider.setFixedWidth(70)
        self._volume_slider.setFixedHeight(18)
        self._volume_slider.valueChanged.connect(self._on_volume)
        ctrl_row.addWidget(self._volume_slider)

        c_layout.addLayout(ctrl_row)
        layout.addWidget(container)

    # ── public API (called by MainWindow) ───────────────────────
    def set_viewer(self, viewer):
        self._viewer = viewer

    def activate(self, volume=50, muted=False):
        """Show the overlay and prepare for a new video."""
        self._duration_ms = 0
        self._position_ms = 0
        self._is_playing = True
        self._is_muted = muted
        self._volume_slider.blockSignals(True)
        self._volume_slider.setValue(volume)
        self._volume_slider.blockSignals(False)
        self._mute_btn.setText("\U0001f507" if muted else "\U0001f50a")
        if self._viewer is not None:
            self.update_autoplay_state(getattr(self._viewer, 'autoplay_next_enabled', False))
            self.update_loop_state(getattr(self._viewer, 'loop_media_enabled', False))
            self.update_dub_state(getattr(self._viewer, 'dub_audio_enabled', False))
            self._viewer._sync_subtitle_button()
        self._play_btn.setText("\u23f8")
        self._time_label.setText("0:00 / 0:00")
        self._seek_slider.setRange(0, 0)
        self._reposition()
        self.show()
        self.raise_()
        self._fade_in()

    def deactivate(self):
        self.hide_thumbnail()
        self._hide_timer.stop()
        self._fade_anim.stop()
        self._opacity.setOpacity(0.0)
        self.hide()
        self._visible_state = False

    def update_duration(self, ms):
        self._duration_ms = ms
        self._seek_slider.setRange(0, max(ms, 0))
        self._update_time_text()

    def update_position(self, ms):
        self._position_ms = ms
        if not self._seek_slider.isSliderDown():
            self._seek_slider.setValue(ms)
        self._update_time_text()

    def update_play_state(self, playing):
        self._is_playing = playing
        self._play_btn.setText("\u23f8" if playing else "\u25b6")

    def update_mute_state(self, muted):
        self._is_muted = muted
        self._mute_btn.setText("\U0001f507" if muted else "\U0001f50a")

    def update_loop_state(self, enabled):
        """Mirror the toolbar's loop toggle."""
        self._loop_btn.blockSignals(True)
        self._loop_btn.setChecked(bool(enabled))
        self._loop_btn.blockSignals(False)

    def update_autoplay_state(self, enabled):
        """Mirror the toolbar's autoplay-next toggle."""
        self._autoplay_btn.blockSignals(True)
        self._autoplay_btn.setChecked(bool(enabled))
        self._autoplay_btn.blockSignals(False)

    def update_subtitle_state(self, available, enabled, name=None, choices=0):
        """Mirror subtitle availability and on/off state.

        A video with no subtitles greys the button out rather than hiding
        it, so the control does not jump around between clips. *choices*:
        how many subtitles there are to choose from (right-click).
        """
        self._subs_btn.setEnabled(bool(available) or choices > 0)
        self._subs_btn.blockSignals(True)
        self._subs_btn.setChecked(bool(available) and bool(enabled))
        self._subs_btn.blockSignals(False)
        more = " - right-click: choose" if choices > 1 else ""
        if not available:
            self._subs_btn.setToolTip(
                "Subtitles: off - right-click: choose" if choices
                else "Subtitles: none (no .srt / .vtt / .idx+.sub beside this video, none built in)")
        elif enabled:
            self._subs_btn.setToolTip(
                (f"Subtitles: showing {name} (click to hide)" if name
                 else "Subtitles: on (click to hide)") + more)
        else:
            self._subs_btn.setToolTip(
                (f"Subtitles: {name} hidden (click to show)" if name
                 else "Subtitles: off (click to show)") + more)

    def update_dub_state(self, enabled, detail=None):
        """Mirror the toolbar's dub-audio toggle; *detail* names the track."""
        self._dub_btn.blockSignals(True)
        self._dub_btn.setChecked(bool(enabled))
        self._dub_btn.blockSignals(False)
        if detail:
            self._dub_btn.setToolTip(
                f"Dub audio: playing {detail} (click to use the video's own track)")
        elif enabled:
            self._dub_btn.setToolTip(
                "Dub audio: on \u2014 no matching audio file beside this video")
        else:
            self._dub_btn.setToolTip(
                "Dub audio: play a sibling audio file with the same name "
                "(clip.mp4 \u2192 clip.mp3) instead of the video's own track")

    # ── internal ──────────────────────────────────────────────
    def _update_time_text(self):
        cur = self._fmt(self._position_ms)
        tot = self._fmt(self._duration_ms)
        self._time_label.setText(f"{cur} / {tot}")

    @staticmethod
    def _fmt(ms):
        s = max(0, ms) // 1000
        m, s = divmod(s, 60)
        h, m = divmod(m, 60)
        return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"

    def _reposition(self):
        if self._parent_label:
            pw = self._parent_label.width()
            w = pw - 2 * self.PANEL_MARGIN
            if w < 200:
                w = pw
            x = (pw - w) // 2
            y = 10
            self.setGeometry(x, y, w, self.PANEL_HEIGHT)

    def _fade_in(self):
        self._fade_anim.stop()
        self._fade_anim.setStartValue(self._opacity.opacity())
        self._fade_anim.setEndValue(0.95)
        self._fade_anim.start()
        self._visible_state = True
        self._hide_timer.start(self.HIDE_DELAY_MS)

    def _fade_out(self):
        if self._seek_slider.isSliderDown() or self._volume_slider.isSliderDown():
            self._hide_timer.start(self.HIDE_DELAY_MS)
            return
        self.hide_thumbnail()
        self._fade_anim.stop()
        self._fade_anim.setStartValue(self._opacity.opacity())
        self._fade_anim.setEndValue(0.0)
        self._fade_anim.start()
        self._visible_state = False

    # ── hover preview ─────────────────────────────────────────
    def _on_hover_time(self, ms, x):
        """Pointer over the timeline: show that time, and the frame there."""
        if self._duration_ms <= 0:
            return
        if self._thumb_ms is None or abs(ms - self._thumb_ms) >= 1000:
            self._thumb.clear_frame()      # another second: drop the stale frame
        self._thumb_ms = ms
        self._thumb.set_text(self._fmt(ms))
        self._place_thumbnail(x)
        self._hide_timer.start(self.HIDE_DELAY_MS)   # keep the panel up while hovering
        if self._viewer is not None:
            self._viewer.request_video_thumbnail(ms)

    def show_thumbnail(self, ms, image):
        """A decoded frame arrived; ignore it if the pointer has moved on."""
        if self._thumb_ms is None or abs(ms - self._thumb_ms) >= 1000:
            return
        self._thumb.set_frame(image)
        self._place_thumbnail(self._thumb_x)

    def hide_thumbnail(self):
        self._thumb_ms = None
        self._thumb.hide()

    def _place_thumbnail(self, x):
        """Centre the card on the pointer, just below the panel."""
        self._thumb_x = x
        label = self._parent_label
        if label is None:
            return
        pos = self._seek_slider.mapTo(label, QPoint(int(x), 0))
        w, h = self._thumb.width(), self._thumb.height()
        left = max(4, min(pos.x() - w // 2, max(4, label.width() - w - 4)))
        top = self.y() + self.height() + 6
        if top + h > label.height():        # no room below: sit above the panel
            top = max(4, self.y() - h - 6)
        self._thumb.move(int(left), int(top))
        self._thumb.show()
        self._thumb.raise_()

    def _on_seek(self, pos):
        if self._viewer:
            self._viewer.image_label.video_seek(pos)
        self._hide_timer.start(self.HIDE_DELAY_MS)

    def _on_play_pause(self):
        if self._viewer:
            self._viewer.image_label.video_toggle_play_pause()
        self._hide_timer.start(self.HIDE_DELAY_MS)

    def _on_mute_toggle(self):
        if self._viewer:
            self._viewer._toggle_video_mute()
        self._hide_timer.start(self.HIDE_DELAY_MS)

    def _on_subs_toggle(self, checked):
        if self._viewer:
            self._viewer.toggle_subtitles(checked)
        self._hide_timer.start(self.HIDE_DELAY_MS)

    def _on_loop_toggle(self, checked):
        if self._viewer:
            self._viewer.toggle_loop_media(checked)
        self._hide_timer.start(self.HIDE_DELAY_MS)

    def _on_autoplay_toggle(self, checked):
        if self._viewer:
            self._viewer.toggle_autoplay_next(checked)
        self._hide_timer.start(self.HIDE_DELAY_MS)

    def _on_dub_toggle(self, checked):
        if self._viewer:
            self._viewer.toggle_dub_audio(checked)
        self._hide_timer.start(self.HIDE_DELAY_MS)

    def _on_volume(self, val):
        if self._viewer:
            self._viewer._on_video_volume_changed(val)
        self._hide_timer.start(self.HIDE_DELAY_MS)

    # ── event filter: track mouse on parent label ─────────────
    # Shown only with the pointer near it - the top of the view, where it
    # sits (a "hot zone", as mpv's): moving the mouse anywhere over the
    # picture brought it up every time and covered the video. Away from it,
    # it goes a moment later.
    HOT_ZONE = 60           # px below the bar that still bring it up

    def _in_hot_zone(self, pos):
        return pos.y() <= self.geometry().bottom() + self.HOT_ZONE

    def eventFilter(self, obj, event):
        if obj is self._parent_label:
            etype = event.type()
            if etype == QEvent.MouseMove:
                if self.isVisible() and self._viewer and self._viewer._video_playing:
                    self._reposition()
                    if self._in_hot_zone(event.position()):
                        if not self._visible_state:
                            self._fade_in()
                        else:
                            self._hide_timer.start(self.HIDE_DELAY_MS)
                    elif self._visible_state and not self.underMouse():
                        if not self._hide_timer.isActive() or self._hide_timer.remainingTime() > 700:
                            self._hide_timer.start(700)
            elif etype == QEvent.Resize:
                self._reposition()
            elif etype == QEvent.Enter:
                pos = getattr(event, 'position', None)
                if (self.isVisible() and self._viewer and self._viewer._video_playing
                        and pos is not None and self._in_hot_zone(pos())):
                    self._fade_in()
            elif etype == QEvent.Leave:
                if self._visible_state:
                    self._hide_timer.start(800)
        return False

    def enterEvent(self, event):
        self._hide_timer.stop()
        if not self._visible_state:
            self._fade_in()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hide_timer.start(self.HIDE_DELAY_MS)
        super().leaveEvent(event)
