import time

from PySide6.QtWidgets import QLabel, QApplication, QMenu, QWidget
from PySide6.QtGui import (QPainter, QColor, QPen, QAction, QTabletEvent, QMovie,
                           QPolygon, QRegion, QCursor, QPointingDevice)
from PySide6.QtCore import Qt, QTimer, QSize, QEvent, QPoint, QPointF, QRectF, QRect
from PySide6.QtMultimedia import QMediaPlayer, QVideoSink, QAudioOutput



class ImageLabel(QLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.parent_viewer = None
        self.setMouseTracking(True)

        # Animated GIF support
        self._current_movie = None

        # Video playback support
        self._media_player = None
        self._video_sink = None
        self._audio_output = None
        self._fill_overlay = None  # (points, colour) of a shape being dragged
        self._fill_guide = None    # a gradient's guide line while dragged, see set_fill_guide
        self._fill_pending = None  # QRegion waiting for the next paced repaint
        self._fill_last_paint = 0.0
        self._fill_timer = None
        self._video_last_frame_time = 0  # for frame throttling
        # External ("dub") soundtrack: a sibling audio file played in place of
        # the video's own track. See _start_dub_audio().
        self._dub_player = None
        self._dub_audio_output = None
        self._dub_path = None

        # PEN PRESSURE: Start with tablet tracking disabled to allow normal UI interaction
        # It will be enabled only when free draw mode is active
        self.setTabletTracking(False)
        self.setAttribute(Qt.WA_TabletTracking, False)

        # Zoom functionality
        self.zoom_factor = 1.0
        self.min_zoom = 0.1
        self.max_zoom = 10.0
        self.zoom_step = 0.1

        # Pan functionality for when zoomed
        self.pan_offset_x = 0
        self.pan_offset_y = 0
        self.is_panning = False
        self.last_pan_point = None

        # Store original pixmap size for proper zoom calculations
        self.original_pixmap = None

        # Touch support (Wacom finger touch, trackpad, multi-touch)
        # WA_AcceptTouchEvents tells Qt to deliver raw QTouchEvents to this widget
        # instead of silently converting them all to mouse events.
        self.setAttribute(Qt.WA_AcceptTouchEvents, True)
        self._pinch_active = False  # True while a two-finger pinch is in progress
        self._touch_points = {}     # point_id -> (x, y), manual delta tracking

        # Enable context menu
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self.show_context_menu)

    # -- In-progress fill shape ------------------------------------------
    #
    # Drawn here as an overlay rather than baked into the pixmap, and
    # repainted the way free draw is: only the pixels the shape actually
    # changed, and at most once a frame. Mouse and tablet input arrive far
    # faster than the screen refreshes; repainting on every event made each
    # move pay for a full compositor flush, and the backlog read as lag.

    _FILL_FRAME = 1.0 / 60.0

    def set_fill_overlay(self, points, color, appended=False, open_path=False, stroke_width=0, dashed=False):
        """Show *points* (widget coordinates) as a filled shape over the image.

        ``appended`` means the caller only added one vertex to the same outline
        (lasso): the change is then just the triangle between the first point
        and the new last edge. Otherwise it is where the old and new shapes
        differ, which for a resized rectangle is a couple of thin strips.
        ``open_path`` marks a polygon still being placed: its edges and first
        corner are outlined as well, so the repaint covers its bounding box.
        ``stroke_width`` > 0 shows a polyline instead: the edges drawn in that
        width, nothing filled — exactly how the finished line will look.
        """
        previous = self._fill_overlay
        pts = points if appended else list(points)
        from PySide6.QtGui import QBrush
        brush = (color if isinstance(color, QBrush) or (callable(color) and not isinstance(color, QColor))
                 else QColor(color))        # (🌈 a gradient; a line's paints itself)
        self._fill_overlay = (pts, brush, open_path, stroke_width) if pts else None
        if open_path or (previous and previous[2]):
            changed = self._outline_region(
                previous[0] if previous else None, previous[3] if previous else 0).united(
                self._outline_region(pts, stroke_width))
        elif appended and len(pts) >= 3:
            changed = QRegion(QPolygon([pts[0], pts[-2], pts[-1]]))
        else:
            prev_pts = previous[0] if previous else None
            old = (QRegion(QPolygon(prev_pts)) if prev_pts and len(prev_pts) >= 3
                   else QRegion())
            new = QRegion(QPolygon(pts)) if pts and len(pts) >= 3 else QRegion()
            changed = old.xored(new)
        was_dashed, self._fill_dashed = getattr(self, '_fill_dashed', False), bool(dashed)
        if dashed or was_dashed:
            # (the dashes shift along every edge as it grows: all of it again)
            changed = self._outline_region(previous[0] if previous else None,
                                           previous[3] if previous else 0).united(
                self._outline_region(pts, stroke_width)).united(changed)
        self._queue_fill_repaint(changed)

    @staticmethod
    def paint_dashes(painter, points, closed=False):
        """An outline that shows on any paint: white dashes on dark ones."""
        from PySide6.QtGui import QPolygonF
        shape = QPolygonF([QPointF(p) for p in points])
        painter.setBrush(Qt.NoBrush)
        for pen in (QPen(QColor(0, 0, 0, 220), 2), QPen(QColor(255, 255, 255), 2, Qt.DashLine)):
            pen.setCapStyle(Qt.FlatCap)
            painter.setPen(pen)
            if closed:
                painter.drawPolygon(shape)
            else:
                painter.drawPolyline(shape)

    # Radius of the ring marking a polygon's first corner (click it to close).
    _CORNER_RING = 5

    @classmethod
    def _outline_region(cls, pts, stroke_width=0):
        """Bounding box of an open outline, padded for its corner ring (and
        for half the line width of a polyline)."""
        if not pts:
            return QRegion()
        pad = cls._CORNER_RING + 3 + int(stroke_width) // 2 + 1
        return QRegion(QPolygon(pts).boundingRect().adjusted(-pad, -pad, pad, pad))

    # -- the gradient's guide: where it starts and ends, while it is dragged --

    _GUIDE_HANDLE = 8

    def set_fill_guide(self, guide):
        """*guide*: (start, end, radial, start colour, end colour or None for
        transparent) in widget coordinates - drawn over the preview - or None."""
        old = self._fill_guide
        self._fill_guide = guide
        changed = self._guide_region(old).united(self._guide_region(guide))
        self._queue_fill_repaint(changed)

    def _guide_region(self, guide):
        if not guide:
            return QRegion()
        from PySide6.QtCore import QRectF
        import math as _m
        s, e, radial = guide[0], guide[1], guide[2]
        pad = self._GUIDE_HANDLE + 12               # (the selected node's ring too)
        box = QRectF(s, e).normalized().adjusted(-pad, -pad, pad, pad)
        way = guide[7] if len(guide) > 7 else None      # along a polyline
        for p in way or ():
            box = box.united(QRectF(p.x() - pad, p.y() - pad, 2 * pad, 2 * pad))
        if radial:
            r = _m.hypot(e.x() - s.x(), e.y() - s.y()) + 3
            box = box.united(QRectF(s.x() - r, s.y() - r, 2 * r, 2 * r))
        return QRegion(box.toAlignedRect())

    def _paint_fill_guide(self, painter, guide=None):
        guide = guide or self._fill_guide
        if not guide:
            return
        from PySide6.QtCore import QPointF
        import math as _m
        s, e, radial, c0, c1 = guide[:5]
        mid = guide[5] if len(guide) > 5 else 0.5
        picked = guide[6] if len(guide) > 6 else None     # the node a colour picked goes to
        painter.setBrush(Qt.NoBrush)
        if radial:
            r = _m.hypot(e.x() - s.x(), e.y() - s.y())
            painter.setPen(QPen(QColor(0, 0, 0, 160), 3))
            painter.drawEllipse(s, r, r)
            dash = QPen(QColor(255, 255, 255, 230), 1, Qt.DashLine)
            painter.setPen(dash)
            painter.drawEllipse(s, r, r)
        # the line: dark under light, seen on any picture
        way = guide[7] if len(guide) > 7 else None      # along a polyline
        for pen in (QPen(QColor(0, 0, 0, 170), 4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin),
                    QPen(QColor(255, 255, 255, 240), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)):
            painter.setPen(pen)
            if way:
                painter.drawPolyline(way)
            else:
                painter.drawLine(s, e)
        h = self._GUIDE_HANDLE
        # the middle (the brush panel's Middle slider): a small diamond where
        # the two colours are half mixed
        from PySide6.QtGui import QPolygonF
        m = ((guide[8] if len(guide) > 8 else None)
             or QPointF(s.x() + (e.x() - s.x()) * mid, s.y() + (e.y() - s.y()) * mid))
        d = h * 0.7
        diamond = QPolygonF([QPointF(m.x(), m.y() - d), QPointF(m.x() + d, m.y()),
                             QPointF(m.x(), m.y() + d), QPointF(m.x() - d, m.y())])
        painter.setPen(QPen(QColor(0, 0, 0, 200), 3.0))
        painter.setBrush(QColor(255, 255, 255))
        painter.drawPolygon(diamond)
        painter.setPen(QPen(QColor(255, 255, 255), 1.2))
        painter.drawPolygon(diamond)
        for name, at, colour in (('start', s, c0), ('end', e, c1)):
            if name == picked:
                # selected: a wide ring round it (dark under bright), seen on any picture
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(QColor(0, 0, 0, 200), 5.0))
                painter.drawEllipse(at, h + 5, h + 5)
                painter.setPen(QPen(QColor(255, 214, 0), 2.5))
                painter.drawEllipse(at, h + 5, h + 5)
            if colour is None:
                # transparent: a little checkerboard
                painter.setPen(Qt.NoPen)
                for i, shade in enumerate((QColor(255, 255, 255), QColor(150, 150, 150))):
                    painter.setBrush(shade)
                    painter.drawPie(int(at.x() - h), int(at.y() - h), 2 * h, 2 * h, i * 90 * 16, 90 * 16)
                    painter.drawPie(int(at.x() - h), int(at.y() - h), 2 * h, 2 * h, (i * 90 + 180) * 16, 90 * 16)
            else:
                solid = QColor(colour)
                solid.setAlpha(255)
                painter.setPen(Qt.NoPen)
                painter.setBrush(solid)
                painter.drawEllipse(at, h, h)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(0, 0, 0, 200), 3.5))
            painter.drawEllipse(at, h, h)
            painter.setPen(QPen(QColor(255, 255, 255), 1.8))
            painter.drawEllipse(at, h, h)

    def clear_fill_overlay(self):
        """Remove the in-progress shape, repainting straight away (release)."""
        overlay = self._fill_overlay
        self._fill_overlay = None
        region = self._fill_pending if self._fill_pending is not None else QRegion()
        region = region.united(self._guide_region(self._fill_guide))
        self._fill_guide = None
        self._fill_pending = None
        if self._fill_timer is not None:
            self._fill_timer.stop()
        if overlay:
            pts, _colour, open_path, stroke_width = overlay
            if open_path:
                region = region.united(self._outline_region(pts, stroke_width))
            elif len(pts) >= 3:
                region = region.united(QRegion(QPolygon(pts)))
        if not region.isEmpty():
            self._update_overlay(self._grow_region(region))

    def _update_overlay(self, region):
        """The tool overlay changed in *region*: repainted on the canvas that
        shows - the GPU's straight (through the label, under its window, each
        came back as the whole canvas)."""
        viewer = self.parent_viewer
        if viewer is not None and viewer.__dict__.get('_gpu_display'):
            viewer._live_update(region.boundingRect())
        else:
            self.update(region)

    def _queue_fill_repaint(self, region):
        """Collect *region* and repaint it now, or on the next frame tick."""
        if region.isEmpty():
            return
        self._fill_pending = (region if self._fill_pending is None
                              else self._fill_pending.united(region))
        wait = self._FILL_FRAME - (time.monotonic() - self._fill_last_paint)
        if wait <= 0:
            self._flush_fill_repaint()    # a quiet moment: respond at once
            return
        if self._fill_timer is None:
            self._fill_timer = QTimer(self)
            self._fill_timer.setSingleShot(True)
            self._fill_timer.setTimerType(Qt.PreciseTimer)
            self._fill_timer.timeout.connect(self._flush_fill_repaint)
        if not self._fill_timer.isActive():
            self._fill_timer.start(max(1, int(wait * 1000) + 1))

    def _flush_fill_repaint(self):
        self._fill_last_paint = time.monotonic()
        pending, self._fill_pending = self._fill_pending, None
        if pending is not None and not pending.isEmpty():
            self._update_overlay(self._grow_region(pending))

    @staticmethod
    def _grow_region(region, px=2):
        """Pad *region* so antialiased edges get repainted too."""
        grown = QRegion(region)
        for dx, dy in ((px, 0), (-px, 0), (0, px), (0, -px)):
            grown = grown.united(region.translated(dx, dy))
        return grown

    def _paint_crop_frame(self, frame, over=None):
        """Dim everything outside the crop frame and draw the frame itself.
        *over*: a painter to draw with (the GPU canvas's), else on the label."""
        painter = over if over is not None else QPainter(self)
        painter.setClipRegion(QRegion(self.rect()).subtracted(QRegion(frame.toAlignedRect())),
                              Qt.IntersectClip if over is not None else Qt.ReplaceClip)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 160))
        painter.setClipping(False)
        painter.setBrush(Qt.NoBrush)
        # Thirds, for placing a subject; black under white reads on any picture.
        painter.setPen(QPen(QColor(255, 255, 255, 70), 1))
        for i in (1, 2):
            x = frame.left() + frame.width() * i / 3
            y = frame.top() + frame.height() * i / 3
            painter.drawLine(QPointF(x, frame.top()), QPointF(x, frame.bottom()))
            painter.drawLine(QPointF(frame.left(), y), QPointF(frame.right(), y))
        painter.setPen(QPen(QColor(0, 0, 0, 200), 3))
        painter.drawRect(frame)
        painter.setPen(QPen(QColor(255, 255, 255), 1))
        painter.drawRect(frame)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255))
        for corner in (frame.topLeft(), frame.topRight(), frame.bottomLeft(), frame.bottomRight()):
            painter.drawRect(QRectF(corner.x() - 3, corner.y() - 3, 6, 6))
        if over is None:
            painter.end()

    def paintEvent(self, event):
        viewer = self.parent_viewer
        if viewer is not None and viewer.__dict__.get('_gpu_display'):
            # 🎮 The canvas is on the graphics card (see RandomImageViewer.
            # _gpu_display_frame): what would be painted here is drawn there.
            gpu = viewer.__dict__.get('_gpu_canvas')
            if gpu is not None and gpu.active and gpu.isVisible():
                if not getattr(viewer, 'is_drawing_free_stroke', False):
                    # (While a stroke is drawn its changes go there straight,
                    # see RandomImageViewer._live_update - the label's own
                    # repaints, the whole of it under the GPU canvas's
                    # window, would send the whole stroke up every frame.)
                    gpu.update_area(event.rect())   # only the piece that changed
                return
        live = viewer.live_stroke_overlay() if viewer is not None else None
        pm = self.pixmap()
        if live is not None and pm is not None and not pm.isNull():
            # ✏ The stroke being drawn, straight over the view - only the
            # bit that changed is painted, view and stroke both, so the pen
            # feels immediate. (QLabel's own paint scales the whole picture
            # up to the screen on every paint: ~4 ms even for a 5 px dab.)
            image, opacity, mode = live
            dpr = pm.devicePixelRatio() or 1.0
            size = pm.size() / dpr
            x0 = (self.width() - size.width()) // 2
            y0 = (self.height() - size.height()) // 2
            area = event.rect().intersected(QRect(x0, y0, size.width(), size.height()))
            painter = QPainter(self)
            painter.setClipRegion(event.region())
            if not area.isEmpty():
                src = QRectF((area.x() - x0) * dpr, (area.y() - y0) * dpr,
                             area.width() * dpr, area.height() * dpr)
                painter.drawPixmap(QRectF(area), pm, src)
                if opacity < 1.0:
                    painter.setOpacity(opacity)
                if mode is not None:
                    painter.setCompositionMode(mode)
                k = image.width() / max(1.0, size.width())     # stroke pixels per label px
                painter.drawImage(QRectF(area), image,
                                  QRectF((area.x() - x0) * k, (area.y() - y0) * k,
                                         area.width() * k, area.height() * k))
            painter.end()
        else:
            super().paintEvent(event)
        if viewer is not None and (getattr(viewer, 'dot_grid', False) or getattr(viewer, 'cross_grid', False)
                                   or getattr(viewer, 'corner_marks', False)
                                   or getattr(viewer, 'canvas_mask', False)
                                   or getattr(viewer, 'canvas_weave', '')
                                   or getattr(viewer, 'show_wet_paint', False)):
            painter = QPainter(self)
            painter.setClipRegion(event.region())
            viewer.paint_dot_grid(painter)      # ∴ over the view, never in it
            painter.end()
        frame = viewer._crop_screen_rect() if viewer is not None else None
        if frame is not None:
            self._paint_crop_frame(frame)
        if viewer is not None and (viewer._sel is not None or viewer._sel_lasso):
            painter = QPainter(self)
            viewer.paint_selection_overlay(painter)     # ⬚ the selection and its frame
            painter.end()
        if viewer is not None and viewer.mask_mode and viewer._mask_view is not None:
            painter = QPainter(self)
            painter.setClipRegion(event.region())
            viewer.paint_mask_overlay(painter)          # 🎭 the colour mask
            painter.end()
        if (getattr(self, '_fill_overlay', None)
                or (viewer is not None and viewer.__dict__.get('_grad_edit') is not None)):
            painter = QPainter(self)
            painter.setClipRegion(event.region())
            self.paint_tool_overlay(painter)
            painter.end()

    def paint_tool_overlay(self, painter):
        """The shape or polyline being placed, or the last gradient's handles:
        painted on the label, and by the GPU canvas over its frame."""
        viewer = self.parent_viewer
        overlay = getattr(self, '_fill_overlay', None)
        if not overlay:
            # 🌈 the last gradient's handles, left to drag (see _grad_edit_guide)
            guide = viewer._grad_edit_guide() if viewer is not None and hasattr(viewer, '_grad_edit_guide') else None
            if guide:
                painter.setRenderHint(QPainter.Antialiasing, True)
                self._paint_fill_guide(painter, guide)
            return
        points, color, open_path, stroke_width = overlay
        if len(points) < (2 if open_path else 3):
            return
        # The same colour and smoothing the committed fill gets, so letting go
        # of the mouse changes nothing on screen.
        painter.setRenderHint(QPainter.Antialiasing, True)
        if stroke_width:
            # A polyline being placed: just its edges, in the real line width.
            painter.setBrush(Qt.NoBrush)
            if callable(color) and not isinstance(color, QColor):
                color(painter, points)          # 🌈 a line with a gradient paints itself
                painter.setRenderHint(QPainter.Antialiasing, True)
                if self._fill_guide:
                    self._paint_fill_guide(painter)     # a node dragged: no corner ring
                    return
            else:
                painter.setPen(QPen(color, stroke_width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                painter.drawPolyline(QPolygon(points))
                if getattr(self, '_fill_dashed', False):
                    self.paint_dashes(painter, points)      # the brush's way
            first = points[0]
            painter.setPen(QPen(QColor(0, 0, 0, 200), 3))
            painter.drawEllipse(first, self._CORNER_RING, self._CORNER_RING)
            painter.setPen(QPen(QColor(255, 255, 255), 1))
            painter.drawEllipse(first, self._CORNER_RING, self._CORNER_RING)
            return
        if len(points) >= 3:
            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
            painter.drawPolygon(QPolygon(points))
        if getattr(self, '_fill_dashed', False):
            self.paint_dashes(painter, points, closed=not open_path)        # a mode works in here
        if open_path:
            # A polygon being placed: its edges so far plus the loose one to
            # the pointer, and a ring on the first corner - click it to close.
            painter.setBrush(Qt.NoBrush)
            edge = QColor(color)
            edge.setAlpha(255)
            painter.setPen(QPen(edge, 1))
            painter.drawPolyline(QPolygon(points))
            first = points[0]
            painter.setPen(QPen(QColor(0, 0, 0, 200), 3))
            painter.drawEllipse(first, self._CORNER_RING, self._CORNER_RING)
            painter.setPen(QPen(QColor(255, 255, 255), 1))
            painter.drawEllipse(first, self._CORNER_RING, self._CORNER_RING)
        self._paint_fill_guide(painter)     # 🌈 where the gradient runs

    def start_animation(self, file_path, scaled_size=None):
        """Start playing an animated GIF using QMovie as a frame source.
        
        Frames are not rendered by QLabel directly — instead the parent viewer
        receives each frame via the frameChanged signal so it can apply
        enhancements, LUT, zoom, etc. before displaying.
        """
        self.stop_animation()
        movie = QMovie(file_path)
        if not movie.isValid():
            return False
        self._current_movie = movie
        if scaled_size and scaled_size.isValid():
            movie.setScaledSize(scaled_size)
        # Do NOT call self.setMovie(movie) — frames are handled by the viewer
        if self.parent_viewer and hasattr(self.parent_viewer, '_on_gif_frame_changed'):
            movie.frameChanged.connect(self.parent_viewer._on_gif_frame_changed)
        # A GIF that declares a finite loop count stops on its own; the loop
        # toggle restarts it from here (most GIFs loop forever and never emit it).
        if self.parent_viewer and hasattr(self.parent_viewer, '_on_gif_finished'):
            movie.finished.connect(self.parent_viewer._on_gif_finished)
        movie.start()
        return True

    def stop_animation(self):
        """Stop and clean up any running QMovie animation"""
        if self._current_movie is not None:
            self._current_movie.stop()
            for signal in (self._current_movie.frameChanged, self._current_movie.finished):
                try:
                    signal.disconnect()
                except RuntimeError:
                    pass
            self.setMovie(None)
            # Close the file now: deleteLater only gets to it later, and an
            # open file cannot be moved to the Recycle Bin.
            self._current_movie.setFileName("")
            self._current_movie.deleteLater()
            self._current_movie = None

    def _map_label_pos_to_original(self, pos):
        """Map a label-space position to original-image (x, y) coordinates.

        Mirrors the transformation used by the line-drawing pipeline so the
        color-snap tool samples the exact pixel the cursor points at.
        Returns (original_x, original_y) or (None, None) if cursor is outside
        the visible image content.

        It must stay the exact inverse of the mark painter
        (RandomImageViewer._mark_display_mapper): flip, then a clockwise
        quarter turn. The same inverse is repeated in _map_pos_with_cache and
        in the press / move handlers for speed.
        """
        if not (self.parent_viewer and self.pixmap() and not self.pixmap().isNull()
                and self.parent_viewer.current_image):
            return None, None
        try:
            original_size = self.parent_viewer.loaded_image_size()
        except Exception:
            return None, None
        if original_size is None or original_size.isEmpty():
            return None, None
        rotation = self.parent_viewer.rotation_angle
        if rotation == 90 or rotation == 270:
            display_reference_size = QSize(original_size.height(), original_size.width())
        else:
            display_reference_size = original_size

        label_size = self.size()
        base_scaled = display_reference_size.scaled(label_size, Qt.KeepAspectRatio)
        zoomed_width = int(base_scaled.width() * self.zoom_factor)
        zoomed_height = int(base_scaled.height() * self.zoom_factor)
        draw_x = (label_size.width() - zoomed_width) // 2 + int(self.pan_offset_x)
        draw_y = (label_size.height() - zoomed_height) // 2 + int(self.pan_offset_y)

        rel_x = pos.x() - draw_x
        rel_y = pos.y() - draw_y
        if not (0 <= rel_x <= zoomed_width and 0 <= rel_y <= zoomed_height):
            return None, None

        if rotation == 90 or rotation == 270:
            scale_x = zoomed_width / original_size.height()
            scale_y = zoomed_height / original_size.width()
        else:
            scale_x = zoomed_width / original_size.width()
            scale_y = zoomed_height / original_size.height()
        if scale_x == 0 or scale_y == 0:
            return None, None
        display_x = rel_x / scale_x
        display_y = rel_y / scale_y

        if rotation == 0:
            unrotated_x, unrotated_y = display_x, display_y
        elif rotation == 90:
            unrotated_x, unrotated_y = display_y, original_size.height() - display_x
        elif rotation == 180:
            unrotated_x, unrotated_y = original_size.width() - display_x, original_size.height() - display_y
        elif rotation == 270:
            unrotated_x, unrotated_y = original_size.width() - display_y, display_x
        else:
            unrotated_x, unrotated_y = display_x, display_y

        original_x, original_y = unrotated_x, unrotated_y
        if self.parent_viewer.flipped_h:
            original_x = original_size.width() - unrotated_x
        if self.parent_viewer.flipped_v:
            original_y = original_size.height() - unrotated_y
        return original_x, original_y

    def _map_label_pos_to_display(self, pos):
        """Map a label position to pixel coords in the *displayed* image.

        Unlike :meth:`_map_label_pos_to_original`, which walks back to the
        file's own pixel grid, this lands in the coordinate space of the
        viewer's processed pixmap — effects, rotation and flips already baked
        in — so a sample reads the colour that is actually on screen.
        Returns (x, y), or (None, None) when the cursor is off the image.
        """
        viewer = self.parent_viewer
        pix = getattr(viewer, 'original_pixmap', None) if viewer else None
        if pix is None or pix.isNull():
            return None, None
        disp_w, disp_h = pix.width(), pix.height()
        if disp_w < 1 or disp_h < 1:
            return None, None

        label_size = self.size()
        base_scaled = QSize(disp_w, disp_h).scaled(label_size, Qt.KeepAspectRatio)
        zoomed_width = int(base_scaled.width() * self.zoom_factor)
        zoomed_height = int(base_scaled.height() * self.zoom_factor)
        if zoomed_width <= 0 or zoomed_height <= 0:
            return None, None
        draw_x = (label_size.width() - zoomed_width) // 2 + int(self.pan_offset_x)
        draw_y = (label_size.height() - zoomed_height) // 2 + int(self.pan_offset_y)

        rel_x = pos.x() - draw_x
        rel_y = pos.y() - draw_y
        if not (0 <= rel_x <= zoomed_width and 0 <= rel_y <= zoomed_height):
            return None, None
        return rel_x * disp_w / zoomed_width, rel_y * disp_h / zoomed_height

    def _map_pos_with_cache(self, pos, cache):
        """Fast label→original mapping using a precomputed geometry cache.

        Same math as _map_label_pos_to_original but with NO per-event image
        reload — used on the eraser hot path so high-frequency tablet events
        don't freeze the UI. Returns (x, y), which lie outside the picture for a
        position on the background around it, or (None, None) if unmappable.
        """
        draw_x = cache['draw_x']
        draw_y = cache['draw_y']
        zoomed_width = cache['zoomed_width']
        zoomed_height = cache['zoomed_height']
        rel_x = pos.x() - draw_x
        rel_y = pos.y() - draw_y
        original_size = cache['original_size']
        rotation = cache['rotation']
        if rotation == 90 or rotation == 270:
            scale_x = zoomed_width / original_size.height()
            scale_y = zoomed_height / original_size.width()
        else:
            scale_x = zoomed_width / original_size.width()
            scale_y = zoomed_height / original_size.height()
        if scale_x == 0 or scale_y == 0:
            return None, None
        display_x = rel_x / scale_x
        display_y = rel_y / scale_y

        if rotation == 0:
            unrotated_x, unrotated_y = display_x, display_y
        elif rotation == 90:
            unrotated_x, unrotated_y = display_y, original_size.height() - display_x
        elif rotation == 180:
            unrotated_x, unrotated_y = original_size.width() - display_x, original_size.height() - display_y
        elif rotation == 270:
            unrotated_x, unrotated_y = original_size.width() - display_y, display_x
        else:
            unrotated_x, unrotated_y = display_x, display_y

        original_x, original_y = unrotated_x, unrotated_y
        if cache['flipped_h']:
            original_x = original_size.width() - unrotated_x
        if cache['flipped_v']:
            original_y = original_size.height() - unrotated_y
        return original_x, original_y

    def update_animation_size(self, scaled_size):
        """Update the scaled size of the running/paused animation (e.g. on resize)"""
        if self._current_movie is not None and self._current_movie.state() in (QMovie.Running, QMovie.Paused):
            self._current_movie.setScaledSize(scaled_size)

    def is_animation_playing(self):
        """Return True if an animated GIF is currently playing"""
        return self._current_movie is not None and self._current_movie.state() == QMovie.Running

    def is_animation_active(self):
        """Return True if an animated GIF is currently loaded (playing or paused)"""
        return self._current_movie is not None

    def is_animation_paused(self):
        """Return True if the loaded animated GIF is paused"""
        return self._current_movie is not None and self._current_movie.state() == QMovie.Paused

    def gif_toggle_play_pause(self):
        """Toggle play/pause state of the currently loaded animated GIF"""
        if self._current_movie is None:
            return
        self._current_movie.setPaused(self._current_movie.state() == QMovie.Running)

    # ── Video playback ──────────────────────────────────────────────

    def start_video(self, file_path):
        """Start playing a video file using QMediaPlayer + QVideoSink.

        Frames are delivered to the parent viewer via the videoFrameChanged
        signal so it can apply LUT / enhancements before display — same
        pattern as start_animation() for GIFs.
        """
        self.stop_video()

        from PySide6.QtCore import QUrl
        player = QMediaPlayer(self)
        sink = QVideoSink(self)
        audio = QAudioOutput(self)
        from random_image_viewer.services.audio_follow import follow_default
        follow_default(audio)       # 🔊 Windows switched to Bluetooth: the sound goes along

        player.setVideoOutput(sink)
        player.setAudioOutput(audio)
        audio.setVolume(0.5)
        # Set the mute state before play() so a video can never blurt out a
        # frame of sound before the viewer re-applies its stored state below.
        # Default is muted; whatever the user chose this session wins.
        audio.setMuted(bool(getattr(self.parent_viewer, '_video_muted', True)))

        # Connect frame signal to parent viewer
        if self.parent_viewer and hasattr(self.parent_viewer, '_on_video_frame_changed'):
            sink.videoFrameChanged.connect(self.parent_viewer._on_video_frame_changed)

        # Expose player signals for toolbar wiring (done by main_window after start)
        self._media_player = player
        self._video_sink = sink
        self._audio_output = audio
        self._video_last_frame_time = 0

        # Swap in a sibling audio file as the soundtrack, if enabled and present
        self._start_dub_audio(file_path, player, audio)

        player.setSource(QUrl.fromLocalFile(file_path))
        player.play()
        return True

    # Re-seek the dub only past this much drift: smaller offsets are inaudible
    # and every correction is an audible click.
    _DUB_SYNC_TOLERANCE_MS = 300

    def _start_dub_audio(self, video_path, player, video_audio):
        """Play a sibling audio file instead of the video's own track.

        Looks for a file with the same stem (``clip.mp4`` -> ``clip.mp3``) and,
        when found, silences the video's audio and drives a second, audio-only
        QMediaPlayer alongside it. The two are held together by mirroring
        play/pause/stop and by correcting drift on the video's position signal,
        so scrubbing and stepping stay in sync the way VLC's external audio
        track does. No-ops unless the viewer has the feature enabled.
        """
        viewer = self.parent_viewer
        if not getattr(viewer, 'dub_audio_enabled', False):
            return
        try:
            from random_image_viewer.image_utils import find_dub_audio_file, is_audio_file
            if is_audio_file(video_path):
                return                  # a song is its own sound - it has no dub
            dub_path = find_dub_audio_file(video_path)
        except Exception:
            return
        if not dub_path:
            return

        from PySide6.QtCore import QUrl
        dub_player = QMediaPlayer(self)
        dub_audio = QAudioOutput(self)
        from random_image_viewer.services.audio_follow import follow_default
        follow_default(dub_audio)
        dub_player.setAudioOutput(dub_audio)
        dub_audio.setVolume(video_audio.volume())
        dub_audio.setMuted(video_audio.isMuted())
        # The file's own track would double up with the dub — silence it for
        # as long as the dub is attached.
        video_audio.setMuted(True)
        dub_player.setSource(QUrl.fromLocalFile(dub_path))

        self._dub_player = dub_player
        self._dub_audio_output = dub_audio
        self._dub_path = dub_path
        player.positionChanged.connect(self._sync_dub_position)
        player.playbackStateChanged.connect(self._sync_dub_state)
        dub_player.play()

    def has_dub_audio(self):
        """True while an external audio track is driving this video."""
        return self._dub_player is not None

    def dub_audio_path(self):
        """Path of the attached external audio track, or None."""
        return self._dub_path

    def _sync_dub_position(self, position_ms):
        """Hold the dub track to the video's clock (drift, seeks, steps)."""
        dub = self._dub_player
        if dub is None:
            return
        duration = dub.duration()
        if duration > 0 and position_ms > duration:
            # Dub is shorter than the picture: fall silent rather than seek
            # past its end and have it wrap.
            if dub.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
                dub.pause()
            return
        if abs(dub.position() - int(position_ms)) <= self._DUB_SYNC_TOLERANCE_MS:
            return
        dub.setPosition(int(position_ms))
        if (self._media_player is not None
                and self._media_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
                and dub.playbackState() != QMediaPlayer.PlaybackState.PlayingState):
            dub.play()

    def _sync_dub_state(self, state):
        """Mirror the video's play/pause/stop onto the dub track."""
        dub = self._dub_player
        if dub is None:
            return
        if state == QMediaPlayer.PlaybackState.PlayingState:
            dub.play()
        elif state == QMediaPlayer.PlaybackState.PausedState:
            dub.pause()
        else:
            dub.stop()

    def _stop_dub_audio(self):
        """Tear down the external audio track, if any."""
        if self._dub_player is None:
            self._dub_path = None
            return
        self._dub_player.stop()
        self._dub_player.setAudioOutput(None)
        self._dub_player.deleteLater()
        if self._dub_audio_output is not None:
            self._dub_audio_output.deleteLater()
        self._dub_player = None
        self._dub_audio_output = None
        self._dub_path = None

    def stop_video(self):
        """Stop and clean up any running video playback"""
        if self._media_player is not None:
            self._media_player.stop()
            try:
                if self._video_sink is not None:
                    self._video_sink.videoFrameChanged.disconnect()
            except RuntimeError:
                pass
            if self._dub_player is not None:
                for signal, slot in ((self._media_player.positionChanged, self._sync_dub_position),
                                     (self._media_player.playbackStateChanged, self._sync_dub_state)):
                    try:
                        signal.disconnect(slot)
                    except (RuntimeError, TypeError):
                        pass
            self._stop_dub_audio()
            self._media_player.setVideoOutput(None)
            self._media_player.setAudioOutput(None)
            from PySide6.QtCore import QUrl
            self._media_player.setSource(QUrl())    # closes the file (see stop_animation)
            self._media_player.deleteLater()
            if self._video_sink is not None:
                self._video_sink.deleteLater()
            if self._audio_output is not None:
                self._audio_output.deleteLater()
            self._media_player = None
            self._video_sink = None
            self._audio_output = None

    def is_video_playing(self):
        """Return True if a video is currently playing"""
        return (self._media_player is not None and
                self._media_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState)

    def video_toggle_play_pause(self):
        if self._media_player is None:
            return
        if self._media_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._media_player.pause()
        else:
            self._media_player.play()

    def video_seek(self, position_ms):
        if self._media_player is not None:
            self._media_player.setPosition(int(position_ms))
        # Mirror the seek straight onto the dub instead of waiting for the
        # drift check, so scrubbing lands both tracks together.
        if self._dub_player is not None:
            self._dub_player.setPosition(int(position_ms))

    def video_restart(self):
        """Play this video again from the start (the loop toggle)."""
        if self._media_player is None:
            return False
        self._media_player.setPosition(0)
        if self._dub_player is not None:
            self._dub_player.setPosition(0)
            self._dub_player.play()
        self._media_player.play()
        return True

    def gif_restart(self):
        """Play this animation again from its first frame (the loop toggle)."""
        movie = self._current_movie
        if movie is None:
            return False
        movie.jumpToFrame(0)
        movie.start()
        return True

    def video_set_volume(self, value):
        """Set volume 0-100 int → 0.0-1.0 float (the dub track when one is on)"""
        output = self._dub_audio_output or self._audio_output
        if output is not None:
            output.setVolume(value / 100.0)

    def video_set_muted(self, muted):
        if self._dub_audio_output is not None:
            self._dub_audio_output.setMuted(muted)
            # The file's own track stays silent for as long as the dub plays.
            if self._audio_output is not None:
                self._audio_output.setMuted(True)
        elif self._audio_output is not None:
            self._audio_output.setMuted(muted)

    def event(self, event):
        """Route touch events for pinch-zoom and pan; pass everything else through.

        Note: many Windows tablet drivers (incl. Wacom) deliver finger gestures
        as QWheelEvents rather than QTouchEvents — pinch arrives as Ctrl+wheel
        and two-finger pan as a plain wheel. Those are handled in wheelEvent().
        This touch path covers real touchscreens / trackpads that send raw touch.
        """
        t = event.type()
        if t in (QEvent.Type.TouchBegin, QEvent.Type.TouchUpdate, QEvent.Type.TouchEnd,
                 QEvent.Type.NativeGesture):
            self._log_input(event)
        if t == QEvent.Type.TouchBegin:
            # Accepting TouchBegin is required — Qt will not deliver TouchUpdate/End
            # unless the widget explicitly claims the sequence here.  Accepting also
            # prevents Qt from synthesising spurious mouse events from our touch input.
            event.accept()
            return True
        if t in (QEvent.Type.TouchUpdate, QEvent.Type.TouchEnd):
            self._handle_touch_event(event)
            return True
        return super().event(event)

    _INPUT_LOG_MAX = 60     # lines per second at most, so a gesture cannot flood the log

    def _log_input(self, event):
        """One short line per wheel / touch / gesture event while zoomed in,
        to the log (right-click → Show Log): what a tablet's two-finger
        gestures actually send - which differs by driver and its settings -
        so a pan that only works one way can be pinned down."""
        if self.zoom_factor <= 1.0:
            return
        now = time.monotonic()
        second, count = getattr(self, '_input_log_slot', (0, 0))
        if int(now) != second:
            second, count = int(now), 0
        if count >= self._INPUT_LOG_MAX:
            return
        self._input_log_slot = (second, count + 1)
        t = event.type()
        if t == QEvent.Type.Wheel:
            a, px = event.angleDelta(), event.pixelDelta()
            print(f"[input] wheel angle=({a.x()},{a.y()}) pixel=({px.x()},{px.y()}) "
                  f"mods={int(event.modifiers().value) if hasattr(event.modifiers(), 'value') else int(event.modifiers())} "
                  f"phase={event.phase().name} device={event.device().name() if event.device() else '?'}")
        elif t == QEvent.Type.NativeGesture:
            print(f"[input] gesture {event.gestureType().name} value={event.value():.3f}")
        else:
            pts = event.points()
            pos = " ".join(f"({p.position().x():.0f},{p.position().y():.0f})" for p in pts[:2])
            print(f"[input] touch {t.name} points={len(pts)} {pos}")

    def wheelEvent(self, event):
        """Handle mouse wheel events for image navigation (when not zoomed) or zooming (when zoomed)"""
        if (self.parent_viewer and
            self.parent_viewer.current_image and
            self.pixmap() and
            not self.pixmap().isNull()):

            # Accept the event to prevent it from propagating
            event.accept()

            # Vertical and horizontal wheel deltas.
            #   * Mouse wheel: delta_y in ±120 steps, delta_x usually 0
            #   * Wacom/precision touch: pinch → Ctrl+wheel, two-finger pan → plain
            #     wheel with variable delta_x / delta_y values.
            delta_y = event.angleDelta().y()
            delta_x = event.angleDelta().x()
            # High-resolution scrolling (touch, precision pads) may only fill
            # in pixel deltas, the horizontal part in particular.
            if delta_x == 0 and delta_y == 0:
                delta_x, delta_y = event.pixelDelta().x(), event.pixelDelta().y()
            self._log_input(event)

            # Zoom mode: Ctrl+wheel (incl. Wacom pinch) OR right-click+wheel
            zoom_mode = (event.modifiers() & Qt.ControlModifier) or (event.buttons() & Qt.RightButton)

            # When not zoomed in and not in zoom mode, use wheel for image
            # navigation - unless that would throw away an unsaved drawing, in
            # which case fall through and zoom instead (see wheel_should_zoom).
            # Fingers scrolling on a tablet or touchpad pan instead (below).
            if (self.zoom_factor <= 1.0 and not zoom_mode
                    and not self._touch_scroll(event, delta_x, delta_y)):
                protect = False
                try:
                    protect = self.parent_viewer.wheel_should_zoom()
                except AttributeError:
                    protect = False
                if not protect:
                    if delta_y > 0:
                        self.parent_viewer.show_previous_image()
                    elif delta_y < 0:
                        self.parent_viewer.show_next_image()
                    return
                try:
                    self.parent_viewer.note_wheel_nav_blocked()
                except AttributeError:
                    pass

            # When zoomed in and NOT in zoom mode, use the wheel to PAN the image.
            # Many Windows tablet drivers (incl. Wacom) deliver a two-finger pan as
            # a plain wheel event, so this is what lets a Wacom two-finger drag
            # scroll the zoomed image instead of zooming. A normal mouse wheel also
            # pans vertically while zoomed. (Ctrl+wheel / right-drag still zoom.)
            #
            # NOTE: With the Wacom "Two finger -> Scroll" gesture enabled the driver
            # only emits VERTICAL wheel deltas, so horizontal panning is unavailable
            # via this path. For full 2D panning, disable the Wacom Scroll/Zoom
            # gestures so raw QTouchEvents reach _handle_touch_event() instead.
            # At 100 % and below a two-finger scroll pans too (in the plain
            # view as in ◧ Studio), while a mouse wheel still zooms or turns
            # the page (see _touch_scroll).
            finger_scroll = (self.zoom_factor <= 1.0
                             and self._touch_scroll(event, delta_x, delta_y))
            if (self.zoom_factor > 1.0 or finger_scroll) and not zoom_mode:
                if time.monotonic() - getattr(self, '_touch_pan_t', 0.0) < 0.25:
                    # Two fingers on the tablet already pan (read straight from
                    # its touch surface); the driver's scroll for the same
                    # gesture would move the picture twice.
                    return
                pan_factor = 0.5
                # Some drivers report horizontal scroll as Shift+vertical wheel,
                # others as Alt+vertical wheel.
                if delta_x == 0 and (event.modifiers() & (Qt.ShiftModifier | Qt.AltModifier)):
                    delta_x, delta_y = delta_y, 0

                # Natural ("content follows fingers") direction: invert the deltas.
                self.pan_offset_x -= delta_x * pan_factor
                self.pan_offset_y -= delta_y * pan_factor
                self.parent_viewer._smart_zoom_display()
                zoom_percent = int(self.zoom_factor * 100)
                self.parent_viewer.status.showMessage(
                    f"Zoom: {zoom_percent}% (two-finger / wheel to pan, Ctrl+wheel to zoom)")
                return

            # Store mouse position for zoom centering
            mouse_pos = event.position()
            # 🤏 A pinch on the Wacom's touch surface (the driver's Ctrl+wheel):
            # zoomed about the middle of the view, not the pointer - that is
            # wherever the pen last hovered, a different place each pinch.
            touch = getattr(self.parent_viewer, '_touch_pan', None)
            if touch is not None and (event.modifiers() & Qt.ControlModifier) and touch.pinching():
                mouse_pos = QPointF(self.width() / 2, self.height() / 2)

            old_zoom = self.zoom_factor

            delta = delta_y
            if delta > 0:
                # Zoom in
                new_zoom = min(self.zoom_factor * 1.1, self.max_zoom)
            else:
                # Zoom out
                new_zoom = max(self.zoom_factor / 1.1, self.min_zoom)

            if new_zoom != self.zoom_factor:
                # Zooming out stops once at the fit (100 %), so it is easy to
                # land on; the next step goes smaller - the picture as a
                # thumbnail, down to min_zoom.
                if old_zoom > 1.0 > new_zoom:
                    new_zoom = 1.0
                # In and out alike, the point under the pointer stays put.
                # (Zooming out used to scale about the middle of the view, so
                # a picture panned to one side slid back to the centre.)
                zoom_ratio = new_zoom / old_zoom
                offset_from_center_x = mouse_pos.x() - self.width() / 2
                offset_from_center_y = mouse_pos.y() - self.height() / 2
                self.pan_offset_x = self.pan_offset_x * zoom_ratio - offset_from_center_x * (zoom_ratio - 1)
                self.pan_offset_y = self.pan_offset_y * zoom_ratio - offset_from_center_y * (zoom_ratio - 1)
                self.zoom_factor = new_zoom

                # At the fit or smaller the picture sits centred - except in
                # ◧ Studio, where it stays where it was panned to.
                if self.zoom_factor <= 1.0 and not self._studio_pan():
                    self.pan_offset_x = 0
                    self.pan_offset_y = 0

                # ZOOM OPTIMIZATION: Use debounced update to prevent excessive processing
                # during rapid wheel scrolling
                if hasattr(self.parent_viewer, '_zoom_update_timer'):
                    self.parent_viewer._zoom_update_timer.stop()
                else:
                    self.parent_viewer._zoom_update_timer = QTimer()
                    self.parent_viewer._zoom_update_timer.setSingleShot(True)
                    self.parent_viewer._zoom_update_timer.timeout.connect(
                        self.parent_viewer._smart_zoom_display)

                # Trigger immediate fast preview, then debounced final update
                self.parent_viewer._smart_zoom_display()  # Immediate cached display
                self.parent_viewer._zoom_update_timer.start(100)  # Debounced final update

                # Update status to show zoom level (but preserve LUT processing status if active)
                zoom_percent = int(self.zoom_factor * 100)

                # Check if LUT is processing in background
                if (hasattr(self.parent_viewer, '_async_processing_state') and
                    self.parent_viewer._async_processing_state and
                    self.parent_viewer.current_lut):
                    # LUT processing active - show progress instead of just zoom
                    state = self.parent_viewer._async_processing_state
                    progress = (state['current_row'] / state['total_rows']) * 100
                    lut_name = self.parent_viewer.current_lut_name if self.parent_viewer.current_lut_name != "None" else "LUT"
                    if self.zoom_factor > 1.0:
                        self.parent_viewer.status.showMessage(f"Zoom: {zoom_percent}% - {lut_name} processing... {progress:.0f}% (Right-click drag to pan)")
                    else:
                        self.parent_viewer.status.showMessage(f"Zoom: {zoom_percent}% - {lut_name} processing... {progress:.0f}%")
                else:
                    # No LUT processing - show normal zoom status
                    if self.zoom_factor > 1.0:
                        self.parent_viewer.status.showMessage(f"Zoom: {zoom_percent}% (Right-click drag to pan)")
                    else:
                        self.parent_viewer.status.showMessage(f"Zoom: {zoom_percent}%")
        else:
            # Don't accept the event, let it propagate
            event.ignore()

    def mouseDoubleClickEvent(self, event):
        # Double-click fills a polygon. The first click of the pair already
        # placed that corner, so this must not add another.
        viewer = self.parent_viewer
        # ⬚ Double-click inside the frame applies the transform.
        if (event.button() == Qt.LeftButton and viewer is not None and viewer.select_mode
                and viewer.select_double_click(event.position())):
            event.accept()
            return
        # Double-click inside the crop frame cuts it.
        if (event.button() == Qt.LeftButton and viewer is not None
                and viewer.crop_mode and viewer._crop_part_at(event.position()) == 'move'):
            viewer.apply_crop()
            event.accept()
            return
        if (event.button() == Qt.LeftButton and viewer is not None
                and getattr(viewer, 'fill_mode', None) in viewer._CLICK_SHAPES
                and viewer._placing_polygon()):
            viewer.finish_polygon()
            event.accept()
            return
        # Absorb middle-button double-clicks so they don't re-trigger
        # mousePressEvent (Qt's default behaviour), which would skip an image.
        if event.button() == Qt.MiddleButton:
            event.accept()
            return
        # Double-click on the picture opens the thumbnail grid (like G) — only
        # with no drawing / colour-snap tool engaged, so marking stays as it was.
        # With nothing open yet (the start screen) it opens a folder instead.
        # ⏯ the first click of this pair paused / played the video: undone,
        # so a double-click only opens the grid as before
        toggled = self.__dict__.pop('_media_click_toggled', None)
        if (event.button() == Qt.LeftButton and toggled is not None
                and time.monotonic() - toggled < QApplication.doubleClickInterval() / 1000 + 0.1):
            self.video_toggle_play_pause()
        if (event.button() == Qt.LeftButton and viewer is not None
                and self._no_tool_engaged()):
            if viewer.images or viewer._open_document() is not None:
                viewer.grid_view_btn.setChecked(True)
            else:
                viewer.choose_folder()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    @staticmethod
    def _touch_scroll(event, delta_x, delta_y):
        """A wheel event that is fingers on a tablet / touchpad, not a mouse
        wheel: it moves sideways, comes in scroll phases or pixel steps, or
        in steps finer than a wheel notch (120)."""
        return bool(delta_x or event.phase() != Qt.NoScrollPhase
                    or not event.pixelDelta().isNull() or delta_y % 120)

    _pen_pan_last = None    # where a pen-button pan last was (label coords), or None
    _pen_pan_start = None   # ... and where it began: what a Ctrl + drag zooms about
    DRAG_ZOOM = 0.006       # Ctrl + right-drag: the zoom's natural log per px (115 px doubles it)

    @staticmethod
    def _ctrl_held(event):
        try:
            return bool(event.modifiers() & Qt.ControlModifier)
        except Exception:       # (an event that does not say: the keyboard as it is)
            return bool(QApplication.keyboardModifiers() & Qt.ControlModifier)

    def _zoom_about(self, factor, at):
        """Zoom by *factor*, the picture point under view point *at* staying
        there (as the wheel zooms). True when the zoom changed."""
        old = self.zoom_factor
        new = max(self.min_zoom, min(self.max_zoom, old * float(factor)))
        if abs(new - old) < 1e-9:
            return False
        ratio = new / old
        ox, oy = at.x() - self.width() / 2.0, at.y() - self.height() / 2.0
        self.pan_offset_x = self.pan_offset_x * ratio - ox * (ratio - 1)
        self.pan_offset_y = self.pan_offset_y * ratio - oy * (ratio - 1)
        self.zoom_factor = new
        return True

    def _drag_zoom(self, pos, last, about):
        """Ctrl + a right-drag (the pen's side button with Ctrl - a tablet with no
        touch has no pinch): up or right zooms in, down or left out, about where
        the drag began."""
        import math
        travel = (pos.x() - last.x()) - (pos.y() - last.y())
        if travel and self._zoom_about(math.exp(travel * self.DRAG_ZOOM), about):
            viewer = self.parent_viewer
            viewer._smart_zoom_display()
            try:
                viewer.status.showMessage(f"Zoom: {int(round(self.zoom_factor * 100))}% "
                                          "(Ctrl + right-drag: up in, down out; without Ctrl it pans)")
            except Exception:
                pass

    def _pen_button_pan(self, event):
        """The pen's side button held and the pen dragged: pan, wherever a
        right-drag pans (◧ Studio, or zoomed in) - straight from the pen's
        own events. Left to Windows, the button (Wacom: "click & tap") did
        not always come through as a mouse right-drag, so the pen could not
        pan. With Ctrl held: zoom (_drag_zoom), at any zoom. True when the
        event was taken for it."""
        t = event.type()
        if self._pen_pan_last is None:
            if (t == QTabletEvent.TabletPress
                    and event.button() in (Qt.RightButton, Qt.MiddleButton)
                    and self.parent_viewer is not None and self.parent_viewer.current_image
                    and (self.zoom_factor > 1.0 or self._studio_pan() or self._ctrl_held(event))):
                self._pen_pan_last = self._pen_pan_start = event.position()
                self.setCursor(Qt.SizeVerCursor if self._ctrl_held(event) else Qt.ClosedHandCursor)
                event.accept()
                return True
            return False
        if t == QTabletEvent.TabletMove:
            pos = event.position()
            if self._ctrl_held(event):
                self._drag_zoom(pos, self._pen_pan_last, self._pen_pan_start or pos)
                self._pen_pan_last = pos
                event.accept()
                return True
            self.pan_offset_x += pos.x() - self._pen_pan_last.x()
            self.pan_offset_y += pos.y() - self._pen_pan_last.y()
            self._pen_pan_last = pos
            self.parent_viewer._smart_zoom_display()
            event.accept()
            return True
        if t in (QTabletEvent.TabletRelease, QTabletEvent.TabletLeaveProximity):
            self._pen_pan_last = None
            self._right_dragged = True      # no right-click menu after a pan
            try:
                self.parent_viewer.apply_tool_cursor()
            except Exception:
                self.unsetCursor()
            event.accept()
            return True
        return False

    def _studio_pan(self):
        """◧ Studio: the right button pans at any zoom, 100 % and below too."""
        return bool(self.parent_viewer is not None
                    and getattr(self.parent_viewer, 'studio_mode', False))

    def _no_tool_engaged(self):
        """True when no drawing, fill, eraser or colour-snap tool is on — the
        plain left button is then free for panning and opening the grid."""
        viewer = self.parent_viewer
        return bool(viewer) and not (
            viewer.line_drawing_mode or viewer.horizontal_line_drawing_mode
            or viewer.free_line_drawing_mode or viewer.free_draw_mode
            or getattr(viewer, 'eraser_mode', False)
            or getattr(viewer, 'fill_mode', None)
            or getattr(viewer, 'color_snap_mode', False)
            or viewer.crop_mode or viewer.select_mode or viewer.mask_mode)

    def mousePressEvent(self, event):
        # ▦ a perspective grid's vanishing point (the grids palette open):
        # grabbed before anything else - no stroke, no shape starts there
        if (self.parent_viewer is not None and event.button() in (Qt.LeftButton, Qt.RightButton)
                and self.parent_viewer.grid_handle_press(event.position(), event.button())):
            event.accept()
            return
        # ⏯ A plain left click on a playing video / song pauses it (like
        # Space) - decided on release, so a drag (panning) does not count.
        self._media_click_at = None
        if (event.button() == Qt.LeftButton and self._media_player is not None
                and getattr(self.parent_viewer, '_video_playing', False)
                and self._no_tool_engaged()):
            self._media_click_at = event.position()
        # 🎮 A stroke or click while the GPU view still shows a zoom: the
        # plain canvas for this view first (see _finish_view_motion).
        if event.button() == Qt.LeftButton and self.parent_viewer is not None:
            finish = getattr(self.parent_viewer, '_finish_view_motion', None)
            if finish is not None:
                finish()
        # Handle middle-click for next image
        if event.button() == Qt.MiddleButton and self.parent_viewer:
            event.accept()
            # Not over a drawing (or in ◧ Studio): the next image would wipe it.
            if self.parent_viewer.wheel_should_zoom():
                self.parent_viewer.note_wheel_nav_blocked()
            else:
                self.parent_viewer.show_next_image()
            return

        # ✂ Crop: the left button drags the frame
        if (event.button() == Qt.LeftButton and self.parent_viewer
                and self.parent_viewer.crop_mode):
            self.parent_viewer.crop_press(event.position())
            event.accept()
            return

        # ⬚ Select: a lasso, or grabbing the frame
        if (event.button() == Qt.LeftButton and self.parent_viewer
                and self.parent_viewer.select_mode):
            self.parent_viewer.select_press(event.position())
            event.accept()
            return

        # 🎭 Colour mask: a click picks a colour (a drag then sets its threshold)
        if (event.button() == Qt.LeftButton and self.parent_viewer
                and self.parent_viewer.mask_mode):
            self.parent_viewer.mask_press(event.position(), event.modifiers())
            event.accept()
            return

        # Handle right-click for panning when zoomed - in ◧ Studio at any zoom;
        # with Ctrl the drag zooms (_drag_zoom), at any zoom
        if (event.button() == Qt.RightButton and
            (self.zoom_factor > 1.0 or self._studio_pan() or self._ctrl_held(event)) and
            self.pixmap() and
            not self.pixmap().isNull()):

            self.is_panning = True
            self.last_pan_point = event.position()
            self._right_press_at = event.position()
            self._right_dragged = False
            self.setCursor(Qt.SizeVerCursor if self._ctrl_held(event) else Qt.ClosedHandCursor)
            event.accept()
            return

        # Handle LEFT-click drag for panning when zoomed in.
        # On the Wacom (Windows Ink) a single finger reports as a left-button
        # mouse drag, so this provides full 2D finger panning of the zoomed image.
        # Only active when no drawing / color-snap tool is engaged so it never
        # interferes with annotation.
        if (event.button() == Qt.LeftButton and
            self.zoom_factor > 1.0 and
            self.pixmap() and not self.pixmap().isNull() and
            self._no_tool_engaged()):

            self.is_panning = True
            self.last_pan_point = event.position()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return

    # Handle left-click for line drawing / free draw (only if inside image bounds)
        if (self.parent_viewer and event.button() == Qt.LeftButton and
            self.pixmap() and not self.pixmap().isNull()):

            # 💉 Color Snap takes precedence over any drawing mode
            if getattr(self.parent_viewer, 'color_snap_mode', False):
                click_pos = event.position()
                if not self._is_position_over_image(click_pos):
                    super().mousePressEvent(event)
                    return
                ox, oy = self._map_label_pos_to_display(click_pos)
                if ox is None:
                    super().mousePressEvent(event)
                    return
                color = self.parent_viewer._sample_screen_color(click_pos)
                if color is not None:
                    self.parent_viewer.commit_color_snap(color)
                event.accept()
                return

            # Check if any drawing mode is active
            is_any_drawing_mode = (self.parent_viewer.line_drawing_mode or
                                 self.parent_viewer.horizontal_line_drawing_mode or
                                 self.parent_viewer.free_line_drawing_mode or
                                 self.parent_viewer.free_draw_mode or
                                 getattr(self.parent_viewer, 'fill_mode', None) or
                                 getattr(self.parent_viewer, 'eraser_mode', False))

            if not is_any_drawing_mode:
                super().mousePressEvent(event)
                return
            self.parent_viewer.reveal_active_layer()

            # Get click position and verify it's on the canvas (prevents accidental toolbar toggles drawing)
            click_pos = event.position()
            if not self._is_position_on_canvas(click_pos):
                # If we are currently drawing a free stroke and click outside, finalize the stroke
                if (self.parent_viewer.free_draw_mode and self.parent_viewer.is_drawing_free_stroke):
                    self.parent_viewer.end_free_draw_stroke()
                # Also allow this click to pass through so buttons can toggle modes
                super().mousePressEvent(event)
                return
            if self.parent_viewer.active_layer_locked():
                # 🔒 a locked layer: the click draws nothing there
                event.accept()
                return

            # PEN PRESSURE: Capture pressure information from the event
            pressure = 1.0  # Default pressure
            if self.parent_viewer and self.parent_viewer.pen_pressure_enabled:
                pressure = getattr(event, 'pressure', lambda: 1.0)()
                if callable(pressure):
                    pressure = pressure()
                # The pen just went down: its own pressure (the mouse press
                # made from it carries none - it read 1.0, full strength).
                if pressure == 1.0 and self._pen_down_recently():
                    pressure = self.parent_viewer._tablet_pressure
                # Smoothing starts again with each stroke: carried on from
                # the last one (1.0 at launch) the very first stroke after
                # start began at full pressure - a wide, bright block.
                self.parent_viewer._last_pressure = None

            # Normalize pressure to 0.1-1.0 range for better control
            pressure = max(0.1, min(1.0, pressure))

            if self.parent_viewer and self.parent_viewer.pen_pressure_enabled:
                print(f"PEN PRESSURE: Mouse press detected pressure = {pressure:.3f}")
                if pressure != 1.0:
                    print(f"PEN PRESSURE: Pressure varies from default! This means your tablet is working.")

            # Use the original unrotated size for coordinate transformation
            original_size = self.parent_viewer.loaded_image_size()
            if original_size is None:
                return

            # For rotated images, we need to consider the displayed dimensions
            # The displayed image might have swapped width/height due to rotation
            rotation = self.parent_viewer.rotation_angle
            if rotation == 90 or rotation == 270:
                # At 90 and 270, width and height are swapped
                display_reference_size = QSize(original_size.height(), original_size.width())
            else:
                # At 0 and 180, dimensions stay the same
                display_reference_size = original_size

            # UNIFIED coordinate conversion - use the SAME logic as in display_image
            # Calculate the base scaled size that would be used at 100% zoom
            label_size = self.size()
            base_scaled = display_reference_size.scaled(label_size, Qt.KeepAspectRatio)

            # Apply zoom factor to get the actual displayed size
            zoomed_width = int(base_scaled.width() * self.zoom_factor)
            zoomed_height = int(base_scaled.height() * self.zoom_factor)

            # Calculate position within the label (including pan offset)
            draw_x = (label_size.width() - zoomed_width) // 2 + int(self.pan_offset_x)
            draw_y = (label_size.height() - zoomed_height) // 2 + int(self.pan_offset_y)

            # Get click position relative to the zoomed image
            rel_x = click_pos.x() - draw_x
            rel_y = click_pos.y() - draw_y

            # Marks may lie outside the picture, on the background around it:
            # they keep their place relative to it through zoom, pan and turns.
            if zoomed_width > 0 and zoomed_height > 0:
                # Convert to display coordinate space using correct scale factors for rotation
                if rotation == 90 or rotation == 270:
                    scale_x = zoomed_width / original_size.height()
                    scale_y = zoomed_height / original_size.width()
                else:
                    scale_x = zoomed_width / original_size.width()
                    scale_y = zoomed_height / original_size.height()

                # Convert to display coordinates (relative to the rotated image display space)
                display_x = rel_x / scale_x
                display_y = rel_y / scale_y

                # Transform coordinates back to original coordinate space
                flipped_h = self.parent_viewer.flipped_h
                flipped_v = self.parent_viewer.flipped_v

                # Step 1: Undo rotation transformation
                if rotation == 0:
                    unrotated_x = display_x
                    unrotated_y = display_y
                elif rotation == 90:
                    unrotated_x = display_y
                    unrotated_y = original_size.height() - display_x
                elif rotation == 180:
                    unrotated_x = original_size.width() - display_x
                    unrotated_y = original_size.height() - display_y
                elif rotation == 270:
                    unrotated_x = original_size.width() - display_y
                    unrotated_y = display_x
                else:
                    unrotated_x = display_x
                    unrotated_y = display_y

                # Step 2: Undo flip transformations to get original coordinates
                original_x = unrotated_x
                original_y = unrotated_y

                if flipped_h:
                    original_x = original_size.width() - unrotated_x
                if flipped_v:
                    original_y = original_size.height() - unrotated_y

                # Add lines using original coordinates (these will be transformed during display)
                if self.parent_viewer.line_drawing_mode:
                    self.parent_viewer.add_line(original_x)
                if self.parent_viewer.horizontal_line_drawing_mode:
                    self.parent_viewer.add_hline(original_y)
                if self.parent_viewer.free_line_drawing_mode:
                    # Where a line starts, so lifting the pen after a drag can end
                    # it there (no second click); a plain click still starts the
                    # click-click line.
                    starting = getattr(self.parent_viewer, 'current_line_start', None) is None
                    if starting and self.parent_viewer._grad_edit_press(original_x, original_y):
                        self._line_press_pos = None     # 🌈 a node of the line just drawn: no new one
                    else:
                        self._line_press_pos = QPointF(event.position()) if starting else None
                        self.parent_viewer.add_free_line_point(original_x, original_y)
                if self.parent_viewer.free_draw_mode:
                    print(f"Mouse press in free draw mode at ({original_x:.1f}, {original_y:.1f})")
                    self.parent_viewer.start_free_draw_stroke(original_x, original_y, pressure)

                    # PEN PRESSURE: Store current pressure for real-time painting
                    if self.parent_viewer and self.parent_viewer.pen_pressure_enabled:
                        self.parent_viewer._current_pressure = pressure
                if getattr(self.parent_viewer, 'fill_mode', None) in self.parent_viewer._CLICK_SHAPES:
                    # Corners are placed click by click (see polygon_click)
                    self.parent_viewer.polygon_click(original_x, original_y, event.position())
                elif getattr(self.parent_viewer, 'fill_mode', None):
                    self.parent_viewer.start_fill(original_x, original_y)
                if getattr(self.parent_viewer, 'eraser_mode', False):
                    self.parent_viewer.start_erase_stroke(original_x, original_y)

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (self.parent_viewer is not None and self.parent_viewer.__dict__.get('_grid_drag')
                and self.parent_viewer.grid_handle_move(event.position())):
            event.accept()
            return      # ▦ a vanishing point being dragged
        if (self.parent_viewer is not None and not event.buttons()
                and getattr(self.parent_viewer, 'free_draw_mode', False)):
            self.parent_viewer.note_hover_move(event.position())   # a stroke-turned tip's way
        # ✂ Crop: the frame follows a drag; hovering shows what would be grabbed.
        # (Right-drag panning still falls through.)
        if (self.parent_viewer and self.parent_viewer.crop_mode
                and not self.is_panning):
            self.parent_viewer.crop_move(event.position())
            event.accept()
            return
        if (self.parent_viewer and self.parent_viewer.select_mode
                and not self.is_panning):
            self.parent_viewer.select_move(event.position(), event.buttons(), event.modifiers())
            event.accept()
            return
        if (self.parent_viewer and self.parent_viewer.mask_mode
                and not self.is_panning and event.buttons() & Qt.LeftButton):
            self.parent_viewer.mask_move(event.position(), event.buttons())
            event.accept()
            return

        # 🌈 A handle of the last gradient being dragged (see _grad_edit_press) -
        # before the polygon's hover, which would swallow the drag
        if (self.parent_viewer and self.parent_viewer.__dict__.get('_grad_drag')
                and (event.buttons() & Qt.LeftButton)):
            ox, oy = self.parent_viewer.map_fill_input(event.position())
            if ox is not None and oy is not None:
                self.parent_viewer.grad_edit_move(ox, oy)
            event.accept()
            return

        # A polygon being placed: the loose edge follows the pointer, whether
        # or not a button is held (right-drag panning still falls through).
        if self.parent_viewer and getattr(self.parent_viewer, 'fill_mode', None) in self.parent_viewer._CLICK_SHAPES:
            self.parent_viewer.polygon_hover(event.position())
            if event.buttons() & Qt.LeftButton:
                event.accept()
                return

        # Extend a filled shape that is being dragged out. Handled before the
        # other tools so it cannot disturb their branches, and mapped through
        # the viewer's per-drag cache: _map_label_pos_to_original re-decodes
        # the image file on every call, far too slow for a mouse-move path.
        if (self.parent_viewer and getattr(self.parent_viewer, 'current_fill', None)
                and (event.buttons() & Qt.LeftButton)):
            ox, oy = self.parent_viewer.map_fill_input(event.position())
            if ox is not None and oy is not None:
                self.parent_viewer.add_fill_point(ox, oy)
            event.accept()
            return

        # Handle panning (right-button drag, or left-button/finger drag when zoomed)
        if (self.is_panning and self.last_pan_point is not None and
                (event.buttons() & (Qt.RightButton | Qt.LeftButton))):
            current_point = event.position()
            if (event.buttons() & Qt.RightButton) and self._ctrl_held(event):
                # Ctrl + right-drag: zoom about where it began
                start = getattr(self, '_right_press_at', None) or current_point
                self._drag_zoom(current_point, self.last_pan_point, start)
                self.last_pan_point = current_point
                if abs(current_point.x() - start.x()) + abs(current_point.y() - start.y()) > 4:
                    self._right_dragged = True      # a drag, not a click: no menu after
                event.accept()
                return
            delta_x = current_point.x() - self.last_pan_point.x()
            delta_y = current_point.y() - self.last_pan_point.y()

            self.pan_offset_x += delta_x
            self.pan_offset_y += delta_y
            self.last_pan_point = current_point
            start = getattr(self, '_right_press_at', None)
            if start is not None and (abs(current_point.x() - start.x())
                                      + abs(current_point.y() - start.y())) > 4:
                self._right_dragged = True      # a drag, not a click: no menu after

            if self.parent_viewer and self.parent_viewer.current_image:
                self.parent_viewer._smart_zoom_display()

            event.accept()
            return

        # 💉 Color Snap: debounced hover preview (samples after cursor idle)
        if (self.parent_viewer and getattr(self.parent_viewer, 'color_snap_mode', False)
                and self.pixmap() and not self.pixmap().isNull()):
            pos = event.position()
            if self._is_position_over_image(pos):
                global_pos = self.mapToGlobal(pos.toPoint())
                # Hand off to viewer's debounced sampler (timer-based, ~350ms idle)
                if hasattr(self.parent_viewer, 'request_color_snap_hover_sample'):
                    self.parent_viewer.request_color_snap_hover_sample(pos, global_pos)
            else:
                prev = getattr(self.parent_viewer, '_color_snap_preview', None)
                if prev is not None and prev.isVisible():
                    prev.hide()
                # Cancel any pending sample when leaving the image
                t = getattr(self.parent_viewer, '_color_snap_hover_timer', None)
                if t is not None:
                    t.stop()
            # Don't return — let normal hover handling continue (e.g., tooltips)

        # 📏 Free line: live rubber-band preview from the first click to the pen.
        # Triggers on hover (no button) once a start point exists, so the user sees
        # the line forming before committing it with the second click.
        if (self.parent_viewer and getattr(self.parent_viewer, 'free_line_drawing_mode', False)
                and getattr(self.parent_viewer, 'current_line_start', None) is not None
                and self.pixmap() and not self.pixmap().isNull()):
            self.parent_viewer.update_free_line_preview(event.position())
            # Don't return — allow normal hover handling to continue.

        # 🧽 Eraser: live erase while dragging with the left button held
        if (self.parent_viewer and getattr(self.parent_viewer, 'eraser_mode', False) and
            getattr(self.parent_viewer, 'is_erasing', False) and (event.buttons() & Qt.LeftButton) and
            self.pixmap() and not self.pixmap().isNull()):
            # ⚡ Use the precomputed stroke cache for mapping — NO image reload and
            # NO widgetAt()/smooth-scale per event. This is what keeps the tablet's
            # high event rate from saturating the UI thread (which froze the app).
            cache = getattr(self.parent_viewer, 'eraser_cache', None)
            if not cache:
                super().mouseMoveEvent(event)
                return
            ox, oy = self._map_pos_with_cache(event.position(), cache)
            if ox is not None:
                self.parent_viewer.add_erase_point(ox, oy)
            event.accept()
            return

        # OPTIMIZED: Handle free draw mode with ultra-fast real-time painting
        if (self.parent_viewer and self.parent_viewer.free_draw_mode and
            self.parent_viewer.is_drawing_free_stroke and event.buttons() & Qt.LeftButton and
            self.pixmap() and not self.pixmap().isNull()):
            # Abort drawing if cursor left the canvas; finalize stroke so pen can interact with UI
            if not self._is_position_on_canvas(event.position()):
                self.parent_viewer.end_free_draw_stroke()
                super().mouseMoveEvent(event)
                return

            # PEN PRESSURE: Capture pressure from mouse event or stored tablet pressure
            pressure = 1.0  # Default pressure
            if self.parent_viewer and self.parent_viewer.pen_pressure_enabled:
                # First try to get pressure from mouse event
                mouse_pressure = getattr(event, 'pressure', lambda: 1.0)()
                if callable(mouse_pressure):
                    mouse_pressure = mouse_pressure()

                # If pressure is still 1.0, the pen's (a mouse has none: 1.0)
                if mouse_pressure == 1.0 and self._pen_down_recently():
                    pressure = self.parent_viewer._tablet_pressure
                else:
                    pressure = mouse_pressure

            # IMPROVED PRESSURE INTERPOLATION: Better range and smoothing
            pressure = max(0.05, min(1.0, pressure))  # Allow lighter minimum pressure

            # PRESSURE SMOOTHING: Apply smoothing to reduce jitter (not
            # across strokes: the press sets it to None)
            if getattr(self.parent_viewer, '_last_pressure', None) is not None:
                smoothing_factor = 0.3
                pressure = (smoothing_factor * pressure) + ((1 - smoothing_factor) * self.parent_viewer._last_pressure)
            self.parent_viewer._last_pressure = pressure

            # ULTRA-FAST: Use cached coordinate conversion
            if not self.parent_viewer.drawing_cache:
                return  # Cache not ready

            click_pos = event.position()
            cache = self.parent_viewer.drawing_cache

            # LIGHTNING-FAST: Pre-calculated coordinate conversion
            rel_x = click_pos.x() - cache['draw_x']
            rel_y = click_pos.y() - cache['draw_y']

            # The stroke may run on past the picture, onto the background
            if cache['zoomed_width'] > 0 and cache['zoomed_height'] > 0:
                # PRE-COMPUTED SCALE FACTORS: No division during drawing
                rotation = cache['rotation']
                original_size = cache['original_size']

                if rotation == 90 or rotation == 270:
                    scale_x = cache['zoomed_width'] / original_size.height()
                    scale_y = cache['zoomed_height'] / original_size.width()
                else:
                    scale_x = cache['zoomed_width'] / original_size.width()
                    scale_y = cache['zoomed_height'] / original_size.height()

                display_x = rel_x / scale_x
                display_y = rel_y / scale_y

                # OPTIMIZED ROTATION: Pre-calculated transformations
                if rotation == 0:
                    unrotated_x, unrotated_y = display_x, display_y
                elif rotation == 90:
                    unrotated_x, unrotated_y = display_y, original_size.height() - display_x
                elif rotation == 180:
                    unrotated_x, unrotated_y = original_size.width() - display_x, original_size.height() - display_y
                else: # 270
                    unrotated_x, unrotated_y = original_size.width() - display_y, display_x

                # FAST FLIP TRANSFORMATIONS: Pre-calculated
                original_x, original_y = unrotated_x, unrotated_y
                if cache['flipped_h']:
                    original_x = original_size.width() - unrotated_x
                if cache['flipped_v']:
                    original_y = original_size.height() - unrotated_y

                # REAL-TIME PERFORMANCE: Add point with immediate visual feedback
                self.parent_viewer.add_free_draw_point(original_x, original_y, pressure)

                # PEN PRESSURE: Update current pressure for real-time painting
                if self.parent_viewer and self.parent_viewer.pen_pressure_enabled:
                    self.parent_viewer._current_pressure = pressure

            event.accept()
            return

        super().mouseMoveEvent(event)

    def _ui_at(self, global_point, pos):
        """A panel or window of this app in front of the canvas at the point
        (a floating tool window, a popup, a panel lying on the canvas), or
        None. Windows that let input through (the GPU canvas) do not count."""
        own = self.window()
        for w in QApplication.topLevelWidgets():
            if (w is own or not w.isVisible() or getattr(w, 'passes_input', False)
                    or w.windowType() not in (Qt.Tool, Qt.Popup, Qt.ToolTip, Qt.Dialog, Qt.Window)):
                continue
            if w.windowType() == Qt.Window and not w.isActiveWindow():
                continue        # another main window of the app behind: not over this one
            if w.frameGeometry().contains(global_point):
                return w
        local = QPoint(int(pos.x()), int(pos.y()))
        for child in self.children():
            if isinstance(child, QWidget) and not child.isWindow() and child.isVisible() \
                    and not getattr(child, 'passes_input', False) and child.geometry().contains(local):
                return child
        return None

    def _is_position_on_canvas(self, pos):
        """Check if a position is on the canvas: the picture or the background
        around it, with no UI element in front of it"""
        if not self.pixmap() or self.pixmap().isNull():
            return False

        # First, check if the position is over UI elements using widget detection
        if self.parent_viewer:
            # Convert position to global coordinates
            global_pos = self.mapToGlobal(pos)

            # Convert QPointF to QPoint for widgetAt() method
            global_point = global_pos.toPoint()

            # Find which widget is actually at this position - by the panels'
            # own rectangles: asking Windows (QApplication.widgetAt) took
            # ~2.5 ms, and this runs for every pen move.
            widget_at_pos = self._ui_at(global_point, pos)

            # If there's a widget at this position and it's not the ImageLabel itself,
            # then we're over a UI element - return False immediately. (The
            # GPU view lying over the canvas lets input through: not one.)
            if (widget_at_pos and widget_at_pos != self
                    and not getattr(widget_at_pos.window(), 'passes_input', False)):
                return False

            # Additional specific checks for main UI areas
            main_window_pos = self.parent_viewer.mapFromGlobal(global_pos)
            main_window_point = main_window_pos.toPoint()

            # Check if clicking on the main toolbar area
            if (hasattr(self.parent_viewer, 'main_toolbar') and
                self.parent_viewer.main_toolbar.isVisible() and
                self.parent_viewer.main_toolbar.geometry().contains(main_window_point)):
                return False

            # Check if clicking on the timer toolbar area
            if (hasattr(self.parent_viewer, 'timer_toolbar') and
                self.parent_viewer.timer_toolbar.isVisible() and
                self.parent_viewer.timer_toolbar.geometry().contains(main_window_point)):
                return False

            # Check if clicking on the status bar area
            if (hasattr(self.parent_viewer, 'status') and
                self.parent_viewer.status.isVisible() and
                self.parent_viewer.status.geometry().contains(main_window_point)):
                return False

        return True

    def _is_position_over_image(self, pos):
        """Check if a position is over the actual image content (not just the widget)"""
        if not self._is_position_on_canvas(pos):
            return False

        # If no UI element detected, check if position is within actual image bounds
        label_size = self.size()

        base_scaled = self.pixmap().scaled(label_size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        zoomed_width = int(base_scaled.width() * self.zoom_factor)
        zoomed_height = int(base_scaled.height() * self.zoom_factor)

        draw_x = (label_size.width() - zoomed_width) // 2 + int(self.pan_offset_x)
        draw_y = (label_size.height() - zoomed_height) // 2 + int(self.pan_offset_y)

        rel_x = pos.x() - draw_x
        rel_y = pos.y() - draw_y

        return (0 <= rel_x <= zoomed_width and 0 <= rel_y <= zoomed_height)

    # A pen (Windows Ink) does not always make Windows ask the window which
    # cursor to show, the way a mouse does: once the system arrow has been
    # shown (window frame, another window) it stays, over a brush ring or
    # crosshair too. Re-applying our cursor while the pen hovers fixes that.
    _CURSOR_REASSERT_S = 0.15

    def _reassert_cursor_for_pen(self):
        if self.cursor().shape() == Qt.ArrowCursor:
            return                      # the system arrow is right anyway
        now = time.monotonic()
        if now - getattr(self, '_cursor_reassert_t', 0.0) < self._CURSOR_REASSERT_S:
            return
        self._cursor_reassert_t = now
        if not _system_cursor_showing(self.cursor().shape()):
            # Ours is on screen: switching away and back now would only make
            # it blink (it did, several times a second while the pen hovered).
            return
        cur = QCursor(self.cursor())
        # Setting the same cursor again is a no-op in Qt; switching away and
        # back makes it hand the cursor to Windows (SetCursor) right now.
        self.setCursor(Qt.ArrowCursor if cur.shape() != Qt.ArrowCursor else Qt.CrossCursor)
        self.setCursor(cur)

    def _pen_down_recently(self):
        """The pen touched the tablet a moment ago: this mouse event is the
        pen's (its pressure is the tablet's, see tabletEvent), not a mouse's."""
        seen = getattr(self.parent_viewer, '_pen_touch_time', None)
        return seen is not None and time.monotonic() - seen < 0.5

    @staticmethod
    def _tablet_sig(event):
        p = event.globalPosition()
        return (int(event.type()), event.timestamp(), round(p.x(), 2), round(p.y(), 2))

    def tablet_event_seen(self, event):
        """True when *event* is the one this canvas handled last (let pass
        on, it came up to the main window, which would hand it back)."""
        return self.__dict__.get('_tablet_seen') == self._tablet_sig(event)

    def tabletEvent(self, event):
        """Handle tablet events ONLY for pen pressure during active drawing"""
        self._tablet_seen = self._tablet_sig(event)
        viewer = self.parent_viewer
        if viewer is not None and (
                viewer.__dict__.get('_grid_drag')
                or (event.type() == QTabletEvent.TabletPress
                    and viewer.grid_handle_at(event.position()) is not None)):
            # ▦ the pen on a vanishing point: left to the mouse events Qt
            # makes of it (mousePressEvent grabs the handle), not a stroke
            event.ignore()
            return
        if self._pen_button_pan(event):
            return
        if event.type() == QTabletEvent.TabletPress and self.parent_viewer is not None:
            finish = getattr(self.parent_viewer, '_finish_view_motion', None)
            if finish is not None:
                finish()        # 🎮 the plain canvas before the pen paints
        # Only with the canvas itself under the pen: a tool panel or palette
        # lying over it gets these events passed on too, and pushing the
        # canvas cursor to Windows there hid the normal arrow over it.
        hover = (event.type() in (QTabletEvent.TabletMove, QTabletEvent.TabletEnterProximity)
                 and self.rect().contains(event.position().toPoint()))
        if hover:
            # Not a panel lying on it - by the panels' rectangles (see _ui_at):
            # QApplication.widgetAt cost ~3 ms for every pen event.
            hover = self._ui_at(event.globalPosition().toPoint(), event.position()) is None
        if hover:
            self._reassert_cursor_for_pen()
        if self.parent_viewer is not None:
            # Which way the pen leans turns a textured brush's stamps. The
            # mouse events that follow carry no tilt, so it is kept here.
            self.parent_viewer._tablet_tilt = (event.xTilt(), event.yTilt())
            self.parent_viewer._tablet_tilt_time = time.monotonic()
            if event.type() in (QTabletEvent.TabletPress, QTabletEvent.TabletMove):
                # ✒ the pen's own events, counted (services/pen_meter)
                at = event.position()
                self.parent_viewer._pen().tablet(event.pressure(), at.x(), at.y(), self.parent_viewer._tablet_tilt)
            if event.pressure() > 0 and event.type() in (QTabletEvent.TabletPress,
                                                         QTabletEvent.TabletMove):
                # The pen on the tablet (not hovering): a two-finger pan
                # waits a moment after (see _on_touch_pan).
                self.parent_viewer._pen_touch_time = time.monotonic()
                # Its pressure kept from the press on, not only once a stroke
                # is under way: the mouse press that starts the stroke carries
                # none (see mousePressEvent).
                self.parent_viewer._tablet_pressure = event.pressure()
            if hover and not self.parent_viewer.is_drawing_free_stroke:
                self.parent_viewer.note_hover_move(event.position())   # (its way, no lean)
                self.parent_viewer.refresh_texture_cursor()   # hovering: turn with the lean
            # The pen turned round: its eraser end rubs out (🧽 Erase mode).
            if event.type() in (QTabletEvent.TabletEnterProximity, QTabletEvent.TabletMove,
                                QTabletEvent.TabletPress):
                self.parent_viewer.pen_end_changed(
                    event.pointerType() == QPointingDevice.PointerType.Eraser)
        if not (self.parent_viewer and self.parent_viewer.free_draw_mode):
            event.ignore()
            return

        if (self.parent_viewer.is_drawing_free_stroke and
            self._is_position_on_canvas(event.position())):

            if event.type() == QTabletEvent.TabletMove:
                pressure = event.pressure()
                if self.parent_viewer:
                    self.parent_viewer._tablet_pressure = pressure
                event.ignore()
                return

            elif event.type() == QTabletEvent.TabletPress:
                pressure = event.pressure()
                if self.parent_viewer:
                    self.parent_viewer._tablet_pressure = pressure
                event.ignore()
                return

        event.ignore()

    # ------------------------------------------------------------------
    # Touch support (Wacom finger touch, trackpad, multi-touch)
    # ------------------------------------------------------------------

    def _handle_touch_event(self, event):
        """Manual pinch-to-zoom and single-finger pan from raw QTouchEvent points.

        We track previous positions ourselves (self._touch_points) rather than
        relying on QEventPoint.lastPosition(), which is unreliable on Windows/
        Wacom and often returns the same value as position(), giving zero deltas.
        """
        if not (self.parent_viewer and
                self.parent_viewer.current_image and
                self.pixmap() and
                not self.pixmap().isNull()):
            return

        if event.type() == QEvent.Type.TouchEnd:
            self._pinch_active = False
            self._touch_points.clear()
            return

        pts = event.points()

        # Snapshot current positions keyed by stable touch-point ID
        curr = {p.id(): (p.position().x(), p.position().y()) for p in pts}

        if len(pts) >= 2:
            # ---- Two-finger: pinch-to-zoom + midpoint pan ----
            self._pinch_active = True
            p0, p1 = pts[0], pts[1]
            id0, id1 = p0.id(), p1.id()

            cx = (p0.position().x() + p1.position().x()) / 2
            cy = (p0.position().y() + p1.position().y()) / 2
            curr_dist = ((p0.position().x() - p1.position().x()) ** 2 +
                         (p0.position().y() - p1.position().y()) ** 2) ** 0.5

            if id0 in self._touch_points and id1 in self._touch_points:
                lx0, ly0 = self._touch_points[id0]
                lx1, ly1 = self._touch_points[id1]

                prev_cx   = (lx0 + lx1) / 2
                prev_cy   = (ly0 + ly1) / 2
                prev_dist = ((lx0 - lx1) ** 2 + (ly0 - ly1) ** 2) ** 0.5

                # Midpoint translation (pure pan component)
                dx = cx - prev_cx
                dy = cy - prev_cy

                if prev_dist > 1.0:
                    scale      = curr_dist / prev_dist
                    old_zoom   = self.zoom_factor
                    new_zoom   = max(self.min_zoom, min(self.max_zoom, old_zoom * scale))
                    if old_zoom > 1.0 > new_zoom:
                        new_zoom = 1.0                  # stop at the fit once (see wheelEvent)
                    zoom_ratio = new_zoom / old_zoom

                    # Scale anchored to current midpoint
                    ox = cx - self.width()  / 2
                    oy = cy - self.height() / 2
                    self.pan_offset_x = self.pan_offset_x * zoom_ratio - ox * (zoom_ratio - 1)
                    self.pan_offset_y = self.pan_offset_y * zoom_ratio - oy * (zoom_ratio - 1)
                    self.zoom_factor  = new_zoom

                    if old_zoom > 1.0 >= self.zoom_factor and not self._studio_pan():
                        # Pinched back to the fit: centred again, once.
                        self.pan_offset_x = 0
                        self.pan_offset_y = 0

                # Add midpoint translation (pan) on top — at any zoom, 100 %
                # and below too (the fingers moved the picture only zoomed in).
                self.pan_offset_x += dx
                self.pan_offset_y += dy

            self.parent_viewer._smart_zoom_display()
            zoom_pct = int(self.zoom_factor * 100)
            suffix = " (drag to pan)" if self.zoom_factor > 1.0 else ""
            self.parent_viewer.status.showMessage(f"Zoom: {zoom_pct}%{suffix}")

        elif len(pts) == 1 and not self._pinch_active:
            # ---- Single-finger pan (only when already zoomed in) ----
            if self.zoom_factor <= 1.0:
                self._touch_points = curr
                return
            pid = pts[0].id()
            if pid in self._touch_points:
                lx, ly = self._touch_points[pid]
                dx = pts[0].position().x() - lx
                dy = pts[0].position().y() - ly
                if dx != 0 or dy != 0:
                    self.pan_offset_x += dx
                    self.pan_offset_y += dy
                    self.parent_viewer._smart_zoom_display()

        # Always update stored positions for next frame
        self._touch_points = curr

    # ------------------------------------------------------------------

    def mouseReleaseEvent(self, event):
        if self.parent_viewer is not None and self.parent_viewer.grid_handle_release():
            event.accept()
            return      # ▦ a vanishing point let go
        # ⏯ the click on a video / song (see mousePressEvent): play / pause
        press = self.__dict__.pop('_media_click_at', None)
        if press is not None and event.button() == Qt.LeftButton and self._media_player is not None:
            moved = event.position() - press
            if moved.x() ** 2 + moved.y() ** 2 < 36:          # under 6 px: a click
                self.video_toggle_play_pause()
                self._media_click_toggled = time.monotonic()
        # End panning for either the right-button or the left-button/finger drag
        if event.button() in (Qt.RightButton, Qt.LeftButton) and self.is_panning:
            self.is_panning = False
            self.last_pan_point = None
            # Back to the active tool's cursor (not a plain arrow).
            if self.parent_viewer is not None:
                self.parent_viewer.apply_tool_cursor()
            else:
                self.setCursor(Qt.ArrowCursor)
            event.accept()
            return

        if (event.button() == Qt.LeftButton and self.parent_viewer
                and self.parent_viewer.crop_mode):
            self.parent_viewer.crop_release()
            event.accept()
            return
        if (event.button() == Qt.LeftButton and self.parent_viewer
                and self.parent_viewer.select_mode):
            self.parent_viewer.select_release()
            event.accept()
            return
        if (event.button() == Qt.LeftButton and self.parent_viewer
                and self.parent_viewer.mask_mode):
            self.parent_viewer.mask_release()
            event.accept()
            return

        # 📏 A straight line dragged out ends where the pen lifts.
        press = getattr(self, '_line_press_pos', None)
        if (event.button() == Qt.LeftButton and press is not None and self.parent_viewer
                and getattr(self.parent_viewer, 'free_line_drawing_mode', False)
                and getattr(self.parent_viewer, 'current_line_start', None) is not None):
            self._line_press_pos = None
            moved = event.position() - press
            geom = getattr(self.parent_viewer, '_line_preview_geom', None)
            if geom and (moved.x() ** 2 + moved.y() ** 2) >= 36:      # dragged 6 px or more
                x, y = self._map_pos_with_cache(event.position(), geom)
                if x is not None:
                    self.parent_viewer.add_free_line_point(x, y)
                    event.accept()
                    return
            # Hardly moved: a click - the line waits for its second click.

        # Handle free draw mode mouse release
        if (event.button() == Qt.LeftButton and self.parent_viewer and
            self.parent_viewer.free_draw_mode and self.parent_viewer.is_drawing_free_stroke):
            print(f"Mouse release in free draw mode")
            self.parent_viewer.end_free_draw_stroke()
            event.accept()
            return

        # 🌈 a gradient handle let go
        if (event.button() == Qt.LeftButton and self.parent_viewer
                and self.parent_viewer.__dict__.get('_grad_drag')):
            self.parent_viewer.grad_edit_end()
            event.accept()
            return

        # Fill tools: commit the shape that was dragged out
        if (event.button() == Qt.LeftButton and self.parent_viewer and
                getattr(self.parent_viewer, 'current_fill', None)):
            # A polygon / polyline stays open between clicks; only drag shapes end here.
            if self.parent_viewer.current_fill.get('shape') not in self.parent_viewer._CLICK_SHAPES:
                self.parent_viewer.end_fill()
            event.accept()
            return

        # 🧽 Eraser mouse release
        if (event.button() == Qt.LeftButton and self.parent_viewer and
            getattr(self.parent_viewer, 'eraser_mode', False) and
            getattr(self.parent_viewer, 'is_erasing', False)):
            self.parent_viewer.end_erase_stroke()
            event.accept()
            return

        super().mouseReleaseEvent(event)

    def show_context_menu(self, pos, at_global=None):
        """Show context menu with image and zoom options. *at_global*: a
        screen point - the ☰ button in the status bar opens it there, at
        any zoom (the right button pans then)."""
        if not self.parent_viewer:
            return

        if at_global is None:
            # Hide context menu when zoomed in to avoid interfering with panning
            if hasattr(self, 'zoom_factor') and self.zoom_factor > 1.0:
                return
            # ◧ Studio pans with the right button at any zoom: after a drag, no
            # menu; a plain right click still opens it.
            dragged, self._right_dragged = getattr(self, '_right_dragged', False), False
            if dragged and self._studio_pan():
                return

        menu = QMenu(self)

        # --- Main actions ---
        open_action = QAction("Open Folder", self)
        open_action.triggered.connect(self.parent_viewer.choose_folder)
        menu.addAction(open_action)

        menu.addSeparator()

        prev_action = QAction("Previous Image", self)
        prev_action.triggered.connect(self.parent_viewer.show_previous_image)
        menu.addAction(prev_action)

        next_action = QAction("Next Image", self)
        next_action.triggered.connect(self.parent_viewer._manual_next_image)
        menu.addAction(next_action)

        goto_action = QAction("Go to Image…  (Ctrl+G)", self)
        goto_action.triggered.connect(self.parent_viewer._go_to_image_or_page)
        menu.addAction(goto_action)

        # --- GIF pause/resume (only when an animated GIF is loaded) ---
        if self.is_animation_active():
            menu.addSeparator()
            paused = self.is_animation_paused()
            gif_pause_action = QAction("Resume GIF" if paused else "Pause GIF", self)
            gif_pause_action.setShortcut("Space")
            gif_pause_action.triggered.connect(self.gif_toggle_play_pause)
            menu.addAction(gif_pause_action)

        # --- Subtitles (only when a video with a loaded .srt is playing) ---
        if (hasattr(self.parent_viewer, 'has_video_subtitles') and
                self.parent_viewer.has_video_subtitles()):
            menu.addSeparator()
            subtitle_action = QAction("Show Subtitles", self)
            subtitle_action.setCheckable(True)
            subtitle_action.setChecked(
                getattr(self.parent_viewer, '_subtitles_enabled', True))
            subtitle_action.toggled.connect(self.parent_viewer.toggle_subtitles)
            menu.addAction(subtitle_action)

        # --- PDF View submenu (only when a PDF is open) ---
        if getattr(self.parent_viewer, '_pdf_doc', None) is not None:
            menu.addSeparator()
            pdf_menu = menu.addMenu("\U0001F4D6  PDF View")
            current_mode = getattr(
                self.parent_viewer, '_pdf_spread_mode', 'single')
            for mode_key, label in (("single", "\U0001F4C4  Single Page"),
                                    ("2page", "\U0001F4D6  2-Page Spread"),
                                    ("3page", "\U0001F4DA  3-Page Spread")):
                act = QAction(label, self)
                act.setCheckable(True)
                act.setChecked(current_mode == mode_key)
                act.triggered.connect(
                    lambda _checked=False, m=mode_key:
                        self.parent_viewer.set_pdf_spread_mode(m))
                pdf_menu.addAction(act)

        menu.addSeparator()

        # --- Zoom actions ---
        zoom_in_action = QAction("Zoom In", self)
        zoom_in_action.setShortcut("Ctrl++")
        zoom_in_action.triggered.connect(self.parent_viewer.zoom_in)
        menu.addAction(zoom_in_action)

        zoom_out_action = QAction("Zoom Out", self)
        zoom_out_action.setShortcut("Ctrl+-")
        zoom_out_action.triggered.connect(self.parent_viewer.zoom_out)
        menu.addAction(zoom_out_action)

        reset_zoom_action = QAction("Reset Zoom", self)
        reset_zoom_action.setShortcut("Ctrl+0")
        reset_zoom_action.triggered.connect(self.parent_viewer.reset_zoom)
        menu.addAction(reset_zoom_action)

        menu.addSeparator()

        # --- Transform actions ---
        flip_h_action = QAction("Flip Horizontal", self)
        flip_h_action.setShortcut("Ctrl+H")
        flip_h_action.triggered.connect(self.parent_viewer.flip_horizontal)
        menu.addAction(flip_h_action)

        flip_v_action = QAction("Flip Vertical", self)
        flip_v_action.setShortcut("Ctrl+V")
        flip_v_action.triggered.connect(self.parent_viewer.flip_vertical)
        menu.addAction(flip_v_action)

        menu.addSeparator()

        # --- 🟥 The brush colour as a big floating square ---
        if hasattr(self.parent_viewer, 'toggle_colour_swatch'):
            swatch_action = QAction("🟥 Colour swatch (current colour, resizable)", self)
            swatch_action.setCheckable(True)
            swatch_action.setChecked(self.parent_viewer.colour_swatch_shown())
            swatch_action.toggled.connect(self.parent_viewer.toggle_colour_swatch)
            menu.addAction(swatch_action)

        # --- 🎞 A video / GIF frame as a picture to paint on ---
        if hasattr(self.parent_viewer, 'paint_over_frame') and self.parent_viewer._showing_moving():
            frame_action = QAction("🎞 Paint over this frame (as a picture)", self)
            frame_action.setToolTip("Paused, the frame at full size opened as a picture after the "
                                    "video - every tool and panel work on it; back one to the video")
            frame_action.triggered.connect(lambda: self.parent_viewer.paint_over_frame())
            menu.addAction(frame_action)
            menu.addSeparator()

        # --- 💼 Ova projects: the painting saved to carry on with later ---
        if hasattr(self.parent_viewer, 'save_project'):
            save_action = QAction("💼 Save project (.ova)…\tCtrl+S", self)
            save_action.setToolTip("The picture, Studio / sketch, every layer and mark and the view in "
                                   "one file - open it later to carry on painting")
            save_action.triggered.connect(lambda: self.parent_viewer.save_project())
            menu.addAction(save_action)
            open_action = QAction("📂 Open project (.ova)…", self)
            open_action.triggered.connect(lambda: self.parent_viewer.open_project())
            menu.addAction(open_action)
            menu.addSeparator()

        # --- 🎮 The canvas drawn on the graphics card ---
        if hasattr(self.parent_viewer, 'toggle_gpu_canvas'):
            gpu_action = QAction("🎮 GPU canvas while painting", self)
            gpu_action.setCheckable(True)
            gpu_action.setChecked(self.parent_viewer.gpu_canvas_enabled())
            gpu_action.setToolTip("While painting, the canvas is drawn by the graphics card: strokes "
                                  "end at once. Off: the plain canvas, as before")
            gpu_action.toggled.connect(self.parent_viewer.toggle_gpu_canvas)
            menu.addAction(gpu_action)

        # --- 🎨 Real paint: 💧 drying, 🧵 canvas weave ---
        if hasattr(self.parent_viewer, 'add_real_paint_menu'):
            self.parent_viewer.add_real_paint_menu(menu)

        menu.addSeparator()

        # --- View actions ---
        if self.parent_viewer.is_fullscreen:
            exit_fullscreen_action = QAction("Exit Fullscreen", self)
            exit_fullscreen_action.setShortcut("Esc")
            exit_fullscreen_action.triggered.connect(self.parent_viewer.exit_fullscreen)
            menu.addAction(exit_fullscreen_action)

            force_exit_action = QAction("Force Exit Fullscreen", self)
            force_exit_action.setShortcut("Ctrl+Esc")
            force_exit_action.triggered.connect(self.parent_viewer.force_exit_fullscreen)
            menu.addAction(force_exit_action)
        else:
            fullscreen_action = QAction("Enter Fullscreen", self)
            fullscreen_action.setShortcut("F11")
            fullscreen_action.triggered.connect(lambda: self.parent_viewer.toggle_fullscreen(True))
            menu.addAction(fullscreen_action)

        # UI visibility toggle
        ui_toggle_action = QAction("Show/Hide UI Elements", self)
        ui_toggle_action.setCheckable(True)
        # Floating panels replaced the toolbar (now always hidden), so ask the
        # viewer what is actually on screen — the same check Ctrl+U uses.
        ui_toggle_action.setChecked(self.parent_viewer._ui_chrome_visible())
        ui_toggle_action.toggled.connect(self.parent_viewer.toggle_toolbar_visibility)
        menu.addAction(ui_toggle_action)

        # Always on top toggle
        always_on_top_action = QAction("Always on Top", self)
        always_on_top_action.setCheckable(True)
        always_on_top_action.setChecked(self.parent_viewer.always_on_top)
        always_on_top_action.toggled.connect(self.parent_viewer.toggle_always_on_top)
        menu.addAction(always_on_top_action)

        # Log (moved here from the status bar, where ▣ now hides / shows panels)
        log_action = QAction(self.parent_viewer.log_menu_text(), self)
        log_action.triggered.connect(self.parent_viewer._show_log_window)
        menu.addAction(log_action)

        menu.addSeparator()

        # --- Settings ---
        if hasattr(self.parent_viewer, 'toggle_grayscale'):
            grayscale_action = QAction("Grayscale", self)
            grayscale_action.setCheckable(True)
            grayscale_action.setChecked(self.parent_viewer.grayscale_value > 0)
            grayscale_action.toggled.connect(self.parent_viewer.toggle_grayscale)
            menu.addAction(grayscale_action)

        if hasattr(self.parent_viewer, 'toggle_contrast'):
            contrast_action = QAction("Enhanced Contrast", self)
            contrast_action.setCheckable(True)
            contrast_action.setChecked(self.parent_viewer.contrast_value != 50)
            contrast_action.toggled.connect(self.parent_viewer.toggle_contrast)
            menu.addAction(contrast_action)

        if hasattr(self.parent_viewer, 'toggle_gamma'):
            gamma_action = QAction("Enhanced Brightness", self)
            gamma_action.setCheckable(True)
            gamma_action.setChecked(self.parent_viewer.gamma_value != 50)
            gamma_action.toggled.connect(self.parent_viewer.toggle_gamma)
            menu.addAction(gamma_action)

        # Show the menu
        if at_global is not None:
            # (☰ in the status bar: the menu opens upward, its bottom-right
            # corner at the button, kept on the screen)
            hint = menu.sizeHint()
            at = QPoint(at_global.x() - hint.width(), at_global.y() - hint.height())
            screen = QApplication.screenAt(at_global) or self.screen()
            area = screen.availableGeometry()
            at.setX(max(area.left(), min(at.x(), area.right() - hint.width())))
            at.setY(max(area.top(), min(at.y(), area.bottom() - hint.height())))
            menu.exec(at)
            return
        menu.exec(self.mapToGlobal(pos))

    def reset_zoom(self):
        """Reset zoom to 100% and clear pan"""
        self.zoom_factor = 1.0
        self.pan_offset_x = 0
        self.pan_offset_y = 0


_SYSTEM_CURSORS = None


def _system_cursor_showing(own_shape):
    """True when Windows shows one of its stock cursors (arrow, I-beam, the
    frame's resize arrows ...) rather than this widget's own. Off Windows,
    or if it cannot be asked, True: the reassert then runs as it always did."""
    global _SYSTEM_CURSORS
    import sys
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        user32 = ctypes.windll.user32
        user32.GetCursor.restype = ctypes.c_void_p
        user32.LoadCursorW.restype = ctypes.c_void_p
        user32.LoadCursorW.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
        if _SYSTEM_CURSORS is None:
            ids = {32512: Qt.ArrowCursor, 32513: Qt.IBeamCursor, 32514: Qt.WaitCursor,
                   32515: Qt.CrossCursor, 32642: Qt.SizeFDiagCursor, 32643: Qt.SizeBDiagCursor,
                   32644: Qt.SizeHorCursor, 32645: Qt.SizeVerCursor, 32646: Qt.SizeAllCursor,
                   32649: Qt.PointingHandCursor, 32650: Qt.BusyCursor}
            _SYSTEM_CURSORS = {user32.LoadCursorW(None, ctypes.c_void_p(i)): shape
                               for i, shape in ids.items()}
        shown = user32.GetCursor()
        if shown not in _SYSTEM_CURSORS:
            return False                # a custom cursor: ours
        return _SYSTEM_CURSORS[shown] != own_shape
    except Exception:
        return True
