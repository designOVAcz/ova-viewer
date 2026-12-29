"""The brush's and the eraser's cursors; erasing.

A part of the main window (RandomImageViewer inherits CursorsMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import math
import time

from PySide6.QtGui import QPixmap, QPainter, QColor, QPen, QTransform, QImage, QCursor
from PySide6.QtCore import Qt, QSize, QRectF, QPointF
from random_image_viewer.drawing import brushes
from random_image_viewer.widgets.image_label import ImageLabel


class CursorsMixin:
    def toggle_free_draw(self, checked):
        """Toggle free draw mode (continuous drawing)"""
        self.free_draw_mode = checked
        if checked:
            if self.work_mode() == 'look':
                self.set_work_mode('paint')     # (the brush taken up: its tools with it)
            self._deactivate_tools(keep='free_draw')
            # Enable tablet tracking for pressure sensitivity, but handle events carefully
            if hasattr(self, 'image_label'):
                self.image_label.setAttribute(Qt.WA_TabletTracking, True)
            self._show_color_box_for_painting()
            self._recall_tool_size('brush')     # the brush's own size, not the last line tool's
            print(f"Free draw mode activated - pen pressure enabled")
        if not checked:
            # Reset drawing state when mode is deactivated
            self.current_stroke = None
            self.is_drawing = False
            # Disable tablet tracking for normal UI interaction
            if hasattr(self, 'image_label'):
                self.image_label.setAttribute(Qt.WA_TabletTracking, False)
            print(f"Free draw mode deactivated")
        self._sync_erase_button()
        self._update_cursor_and_status()

    # ───────────────────── Eraser tool ─────────────────────
    def toggle_eraser(self, checked):
        """Toggle the eraser tool (partial pixel-erase of the drawing layer)."""
        self.eraser_mode = bool(checked)
        if self.eraser_mode:
            self._deactivate_tools(keep='eraser')
            # Tablet tracking not required; eraser is mouse-driven
            if hasattr(self, 'image_label'):
                self.image_label.setAttribute(Qt.WA_TabletTracking, False)
        else:
            self.current_erase_stroke = None
            self.is_erasing = False
        self._update_eraser_cursor()
        self._update_cursor_and_status()

    def _disable_eraser_silent(self):
        """Turn the eraser off without recursive signal emission."""
        self.eraser_mode = False
        self.current_erase_stroke = None
        self.is_erasing = False
        # ⌫ belongs to the brush's 🧽 Erase mode now (see _sync_erase_button).
        self._update_eraser_cursor()

    def update_eraser_size(self, value):
        """Update eraser diameter (1-30 screen px) and refresh the cursor."""
        self.eraser_size = int(value)
        self._update_eraser_cursor()

    def _view_turn(self):
        """How the view turns the picture on screen (rotation, mirror; no
        scale), as a QTransform."""
        tx = self._compute_line_transform()
        if not tx or self.original_pixmap is None:
            return QTransform()
        original_size = self.original_pixmap.size()
        if self.rotation_angle in (90, 270):
            unrot_w, unrot_h = original_size.height(), original_size.width()
        else:
            unrot_w, unrot_h = original_size.width(), original_size.height()
        t = self._picture_to_display(
            self._mark_display_mapper(original_size, tx['scale_x'], tx['scale_y'],
                                      tx['draw_x'], tx['draw_y']), unrot_w, unrot_h)
        s = math.sqrt(abs(t.determinant())) or 1.0
        return QTransform(t.m11() / s, t.m12() / s, t.m21() / s, t.m22() / s, 0, 0)

    def _texture_cursor_turn(self):
        """(picture angle, view turn) the next stamp would get: the stroke's
        last stamp while drawing, else the pen's lean (or none) plus Angle."""
        trail = self._stamp_trail
        if trail is not None and trail.angle is not None:
            t = self._stamp_to_screen
            s = math.sqrt(abs(t.determinant())) or 1.0
            return trail.angle, QTransform(t.m11() / s, t.m12() / s, t.m21() / s, t.m22() / s, 0, 0)
        turn = self._view_turn()
        settings = self.brush_settings
        sx, sy = 1.0, 0.0
        tilt = self._current_tilt()
        mode = settings['angle_mode']
        if (mode == 'auto' and tilt is not None
                and math.hypot(*tilt) >= brushes.TILT_MIN):
            sx, sy = tilt
        elif mode in ('auto', 'direction') and self.__dict__.get('_hover_dir') is not None:
            sx, sy = self._hover_dir        # no lean: the way the pen is moving
        back, _ = turn.inverted()
        px, py = back.m11() * sx + back.m21() * sy, back.m12() * sx + back.m22() * sy
        return math.atan2(py, px) + math.radians(settings['angle']), turn

    def _spray_cursor(self):
        """Spray: a dotted ring the size of the cloud; a cloud bigger than a
        cursor can be gets a cross and a small ring instead."""
        self._cursor_key = self._texture_cursor_key()[:-2]
        spread = max(1, int(self.brush_settings.get('spray_spread', 1)))
        d = int(self._cursor_size() * spread)
        big = d > self._SPRAY_CURSOR_MAX
        edge = 33 if big else max(8, d) + 3
        pix = QPixmap(edge, edge)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.Antialiasing, True)
        c = edge / 2.0
        for colour, width in ((QColor(0, 0, 0, 200), 3), (QColor(255, 255, 255, 230), 1)):
            pen = QPen(colour, width)
            if not big:
                pen.setStyle(Qt.DotLine)
            p.setPen(pen)
            r = 6.0 if big else (edge - 3) / 2.0
            p.drawEllipse(QPointF(c, c), r, r)
            if big:
                p.drawLine(QPointF(c, 0), QPointF(c, c - 9))
                p.drawLine(QPointF(c, c + 9), QPointF(c, edge))
                p.drawLine(QPointF(0, c), QPointF(c - 9, c))
                p.drawLine(QPointF(c + 9, c), QPointF(edge, c))
        p.end()
        return QCursor(pix)

    # -- the cursor at the pen's pressure ---------------------------------
    #
    # With size by pressure on, the brush cursor is the size the pen paints
    # at, not the brush's full size: while a stroke is under way at the
    # pressure now (smoothed a little), between strokes at the last stroke's
    # usual pressure (its upper quarter: a stroke's tapered ends left out).
    # Before any stroke: the brush's set size. Sizes in 5 % steps of the
    # brush, so the cursor is not rebuilt for every small change.

    def _size_by_pressure(self):
        if not self.__dict__.get('pen_pressure_enabled', False):
            return False
        if self._brush_texture() is not None:
            return bool(self.brush_settings.get('size_pressure', True))
        return True

    def _cursor_size(self):
        base = max(1, int(self.line_thickness))
        if not self._size_by_pressure():
            return base
        p = self.__dict__.get('_stroke_cursor_p')
        if p is None:
            p = self.__dict__.get('_hover_cursor_p')
        if p is None:
            return base
        texture = self._brush_texture()
        if texture is not None:
            # as the stamps take it: through the brush's Firmness first
            firm = self.brush_settings.get('pressure_curve', 0)
            p = max(0.0, min(1.0, p))
            if firm:
                p = p ** (2.0 ** (firm / 50.0))
        k = brushes.pressure_size(p)
        if texture is not None and brushes.is_bristles(texture):
            k *= self._bristle_reach(texture, p)
        k = round(k / 0.05) * 0.05
        return max(1, int(round(base * k)))

    def _bristle_reach(self, texture, p):
        """🖌 How far the hairs that touch reach at pressure *p*, as a share
        of the stamp size (BristleStroke): the bundle splays only to
        0.42 + 0.58 p of it, and the outer hairs need a firmer press to touch
        at all - a light stroke is much narrower than the brush's size. Was
        left out: the cursor showed ~3x the painted width at a light touch."""
        import numpy as np
        hairs = getattr(texture, '_cursor_hairs', None)
        if hairs is None:
            hairs = texture._cursor_hairs = brushes.BristleStroke._make(
                getattr(texture, 'hair_params', None) or {})
        reach = np.hypot(hairs['u'], hairs['v'])
        full = float(reach.max()) or 1.0
        c = hairs['contact']
        touch = brushes.BristleStroke._smooth(c - 0.12, c + 0.05, p)
        on = touch > 0.4
        share = float(reach[on].max()) / full if on.any() else 0.15
        return (0.42 + 0.58 * p) * max(0.15, share)

    def _cursor_follow_pressure(self, pressure):
        """A stroke's point: the cursor follows its pressure."""
        if pressure is None or pressure < 0 or not self._size_by_pressure():
            return
        was = self.__dict__.get('_stroke_cursor_p')
        p = pressure if was is None else was * 0.5 + pressure * 0.5
        self._stroke_cursor_p = p
        self._stroke_pressures.append(pressure)
        if self._brush_texture() is None:
            # the round pen's ring: made again only when its size changes
            now = time.monotonic()
            if now - self.__dict__.get('_ring_refresh_t', 0.0) < 0.03:
                return
            d = max(6, min(128, self._cursor_size()))
            if d != self.__dict__.get('_ring_shown'):
                self._ring_refresh_t = now
                self.image_label.setCursor(self._brush_cursor())

    def _cursor_stroke_started(self):
        self._stroke_cursor_p = None
        self._stroke_pressures = []

    def _cursor_stroke_ended(self):
        """Between strokes the cursor is the last stroke's usual size."""
        ps = sorted(p for p in self.__dict__.get('_stroke_pressures') or () if p > 0)
        if len(ps) >= 3 and self._size_by_pressure() and len(set(ps)) > 1:
            self._hover_cursor_p = ps[int(len(ps) * 0.75)]
        self._stroke_cursor_p = None
        self._stroke_pressures = []
        if self._brush_texture() is None and self.free_draw_mode and self._size_by_pressure():
            self.image_label.setCursor(self._brush_cursor())    # (a textured one: apply_tool_cursor)

    def _texture_cursor_key(self):
        angle, turn = self._texture_cursor_turn()
        # (the tip's own path: a procedural tip's settings are in it - the
        # 🖌 bristle cursor changes with Hairs, Flatness, Bristle ...)
        tip = self._brush_texture()
        return (getattr(tip, 'path', None) or self.brush_settings['texture'], self._cursor_size(),
                round(math.degrees(angle) / 4) % 90,     # 4° steps
                round(turn.m11()), round(turn.m12()), round(turn.m21()), round(turn.m22()),
                angle, turn)

    def _brush_cursor(self):
        """Free draw: the textured tip's outline, or for the round pen a ring
        the size of the brush (a small one for thin brushes), black and white
        so it shows on any picture."""
        texture = self._brush_texture()
        if texture is not None and getattr(texture, 'procedural', False):
            return self._spray_cursor()
        rim = QColor(self.line_color)
        rim.setAlpha(self._CURSOR_RIM_ALPHA)
        if texture is not None and self._small_hair_cursor_wanted(texture):
            self._cursor_key = self._texture_cursor_key()[:-2]
            return self._small_brush_cursor()
        if texture is not None and self._cursor_size() <= self._CURSOR_OUTLINE_MAX:
            key = self._texture_cursor_key()
            self._cursor_key = key[:-2]
            self._cursor_angle = math.degrees(key[-2])
            dpr = self.image_label.devicePixelRatioF() if hasattr(self, 'image_label') else 1.0
            # Ready cursors kept by angle step (and tip, size, view turn, rim
            # colour): the lean going back and forth over the same angles
            # takes them as they are - no outline traced, no rim, no new
            # Windows cursor (~2-7 ms each, up to 30 times a second).
            cache = self.__dict__.get('_cursor_cache')
            if cache is None:
                from collections import OrderedDict
                cache = self._cursor_cache = OrderedDict()
            ck = (key[:-2], dpr, rim.rgba())
            ready = cache.get(ck)
            if ready is not None:
                cache.move_to_end(ck)
                return ready
            # (the outline at the step's own angle, so a kept one is right
            # whatever angle within the step comes next)
            stepped = math.radians(key[2] * 4)
            image = texture.outline(max(4, self._cursor_size()),
                                    QTransform().rotateRadians(stepped) * key[-1], dpr)
            if image is not None:
                ready = QCursor(QPixmap.fromImage(self._rimmed_outline(image, rim)))
                cache[ck] = ready
                while len(cache) > self._CURSOR_CACHE_MAX:
                    cache.popitem(last=False)
                return ready
        # (a big brush: a ring its size, up to _CURSOR_RING_MAX - its outline
        # traced at 1200 px cost ~40-80 ms at every new size, the Windows
        # cursor of it more; the stroke itself shows the brush's reach)
        if texture is not None:
            self._cursor_key = self._texture_cursor_key()[:-2]
            d = max(6, min(self._CURSOR_RING_MAX, self._cursor_size()))
        else:
            d = max(6, min(128, self._cursor_size()))
        self._ring_shown = d
        pix = QPixmap(d + 7, d + 7)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(QPen(rim, 2))                      # the brush colour, round the ring
        p.drawEllipse(QRectF(1, 1, d + 4, d + 4))
        p.setPen(QPen(QColor(0, 0, 0, 210), 1))
        p.drawEllipse(3, 3, d, d)
        p.setPen(QPen(QColor(255, 255, 255, 230), 1))
        p.drawEllipse(4, 4, d - 2, d - 2)
        p.end()
        return QCursor(pix)          # hot spot in the centre: the stroke's centre

    def _small_hair_cursor_wanted(self, texture):
        path = getattr(texture, 'path', '') or ''
        hair = any(path == t or path.startswith(t + '?')
                   for t in (brushes.HAIRS, brushes.BRISTLES, brushes.RAKE))
        return hair and self._cursor_size() < self._SMALL_HAIR_CURSOR

    def _small_brush_cursor(self):
        """A minimal cursor for a small brush: a thin ring the brush's size
        and four short arms outside it, black under white, the middle left
        clear so the paint under the pen stays visible."""
        dpr = self.image_label.devicePixelRatioF() if hasattr(self, 'image_label') else 1.0
        d = max(3.0, float(self._cursor_size()))
        gap, arm = 3.0, 6.0
        edge = int(math.ceil(d + 2 * (gap + arm) + 4)) | 1     # odd: a centre pixel
        pix = QPixmap(int(edge * dpr), int(edge * dpr))
        pix.setDevicePixelRatio(dpr)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.Antialiasing, True)
        c = edge / 2.0
        r = d / 2.0
        # (a dark outline strong enough to hold the white line on mid grey -
        # at 170 / 2.6 px the arms faded into the grey canvas)
        for colour, width in ((QColor(0, 0, 0, 215), 3.0), (QColor(255, 255, 255, 245), 1.2)):
            p.setPen(QPen(colour, width, Qt.SolidLine, Qt.RoundCap))
            if d >= 6:
                p.drawEllipse(QPointF(c, c), r, r)
            a, b = r + gap, r + gap + arm
            p.drawLine(QPointF(c, c - a), QPointF(c, c - b))
            p.drawLine(QPointF(c, c + a), QPointF(c, c + b))
            p.drawLine(QPointF(c - a, c), QPointF(c - b, c))
            p.drawLine(QPointF(c + a, c), QPointF(c + b, c))
        p.end()
        return QCursor(pix)

    @staticmethod
    def _rimmed_outline(image, rim):
        """A tip's outline cursor with a 2 px rim of *rim* round its lines."""
        dpr = image.devicePixelRatio()
        src = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        src.setDevicePixelRatio(1.0)
        solid = QColor(rim)
        solid.setAlpha(255)
        tint = QImage(src.size(), QImage.Format_ARGB32_Premultiplied)
        tint.fill(solid)
        p = QPainter(tint)
        p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        p.drawImage(0, 0, src)
        p.end()
        # The rim made solid first, its strength applied once: the offset
        # copies overlap, and would stack a faint rim up to a strong one.
        ring = QImage(src.width() + 4, src.height() + 4, QImage.Format_ARGB32_Premultiplied)
        ring.fill(Qt.transparent)
        p = QPainter(ring)
        for dx, dy in ((0, 2), (4, 2), (2, 0), (2, 4), (1, 1), (3, 3), (1, 3), (3, 1)):
            p.drawImage(dx, dy, tint)
        p.end()
        # ... and a thin dark edge right round the white lines, inside the
        # colour: the white alone vanished over white or pale paint.
        dark = QImage(src.size(), QImage.Format_ARGB32_Premultiplied)
        dark.fill(QColor(0, 0, 0))
        p = QPainter(dark)
        p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        p.drawImage(0, 0, src)
        p.end()
        edge = QImage(ring.size(), QImage.Format_ARGB32_Premultiplied)
        edge.fill(Qt.transparent)
        p = QPainter(edge)
        for dx, dy in ((1, 2), (3, 2), (2, 1), (2, 3)):
            p.drawImage(dx, dy, dark)
        p.end()
        out = QImage(ring.size(), QImage.Format_ARGB32_Premultiplied)
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.setOpacity(rim.alphaF())
        p.drawImage(0, 0, ring)
        p.setOpacity(0.55)
        p.drawImage(0, 0, edge)
        p.setOpacity(1.0)
        p.drawImage(2, 2, src)
        p.end()
        out.setDevicePixelRatio(dpr)
        return out

    def _update_eraser_cursor(self):
        """Show a round cursor sized to the eraser while active, else default."""
        if not hasattr(self, 'image_label'):
            return
        if getattr(self, 'eraser_mode', False):
            d = max(4, int(self.eraser_size))
            pix = QPixmap(d + 2, d + 2)
            pix.fill(Qt.transparent)
            p = QPainter(pix)
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setPen(QPen(QColor(0, 0, 0, 200), 1))
            p.drawEllipse(1, 1, d, d)
            p.setPen(QPen(QColor(255, 255, 255, 200), 1))
            p.drawEllipse(2, 2, d - 2, d - 2)
            p.end()
            self.image_label.setCursor(QCursor(pix))
        else:
            self.image_label.unsetCursor()

    def start_erase_stroke(self, x, y):
        """Begin an erase stroke at ORIGINAL image coords (x, y)."""
        radius = self._eraser_radius_in_original_px()
        self.current_erase_stroke = [(x, y, radius)]
        self.is_erasing = True
        # ⚡ Build a one-time coordinate cache so each live erase point maps
        # label→original WITHOUT reloading/decoding the image per event (that
        # per-event reload is what froze the UI under the tablet's high event rate).
        self.eraser_cache = self._build_display_geometry_cache()
        self._invalidate_line_caches()
        if self.current_image:
            self.display_image(self.current_image)

    def _build_display_geometry_cache(self, original_size=None):
        """Precompute display geometry for fast original↔label coordinate mapping.

        Mirrors the math in ImageLabel._map_label_pos_to_original but resolves the
        original image size ONCE here instead of on every move event. Shared by the
        eraser hot-path and the free-line live preview."""
        try:
            label = self.image_label
            if not label or not label.pixmap() or label.pixmap().isNull():
                return None
            if original_size is None:
                original_size = self.loaded_image_size()
                if original_size is None:
                    return None
            rotation = self.rotation_angle
            if rotation == 90 or rotation == 270:
                display_reference_size = QSize(original_size.height(), original_size.width())
            else:
                display_reference_size = original_size
            label_size = label.size()
            base_scaled = display_reference_size.scaled(label_size, Qt.KeepAspectRatio)
            zoom_factor = label.zoom_factor
            zoomed_width = int(base_scaled.width() * zoom_factor)
            zoomed_height = int(base_scaled.height() * zoom_factor)
            draw_x = (label_size.width() - zoomed_width) // 2 + int(label.pan_offset_x)
            draw_y = (label_size.height() - zoomed_height) // 2 + int(label.pan_offset_y)
            if rotation == 90 or rotation == 270:
                scale_x = zoomed_width / original_size.height() if original_size.height() else 1.0
                scale_y = zoomed_height / original_size.width() if original_size.width() else 1.0
            else:
                scale_x = zoomed_width / original_size.width() if original_size.width() else 1.0
                scale_y = zoomed_height / original_size.height() if original_size.height() else 1.0
            return {
                'original_size': original_size,
                'rotation': rotation,
                'flipped_h': self.flipped_h,
                'flipped_v': self.flipped_v,
                'zoomed_width': zoomed_width,
                'zoomed_height': zoomed_height,
                'draw_x': draw_x,
                'draw_y': draw_y,
                'scale_x': scale_x,
                'scale_y': scale_y,
            }
        except Exception as e:
            print(f"_build_display_geometry_cache error: {e}")
            return None

    def _build_eraser_cache(self):
        """Backward-compatible alias for the shared geometry cache."""
        return self._build_display_geometry_cache()

    def add_erase_point(self, x, y):
        """Append a point to the active erase stroke and live-update."""
        if not self.is_erasing or self.current_erase_stroke is None:
            return
        radius = self._eraser_radius_in_original_px()
        self.current_erase_stroke.append((x, y, radius))
        # ⚡ Throttle: coalesce bursts of tablet move events into ~60 FPS redraws
        # instead of running the full erase-aware redraw on every single event.
        if not self.erase_update_timer.isActive():
            self.erase_update_timer.start()

    def _flush_erase_update(self):
        """Render the in-progress erase stroke (driven by the throttle timer)."""
        if self.current_image and (self.is_erasing or self.current_erase_stroke):
            self.display_image(self.current_image)

    def end_erase_stroke(self):
        """Finalize the active erase stroke."""
        self.erase_update_timer.stop()
        if self.current_erase_stroke and len(self.current_erase_stroke) > 0:
            self.erase_strokes.append(self.current_erase_stroke)
            self._undo_stack.append('erase')
        self.current_erase_stroke = None
        self.is_erasing = False
        self.eraser_cache = None
        self._invalidate_line_caches()
        if self.current_image:
            self.display_image(self.current_image)

    def _eraser_radius_in_original_px(self):
        """Convert the eraser screen-px radius to original-image px so erased
        holes stay anchored to the image content at any zoom level."""
        scale = getattr(self, '_last_display_scale_x', None)
        if not scale or scale <= 0:
            scale = 1.0
        return max(1.0, (self.eraser_size / 2.0) / scale)

    def _transform_point_to_display(self, x, y, scale_x, scale_y, draw_x, draw_y, original_size):
        """Map an ORIGINAL-coords point to display coords.

        *original_size* is the picture as displayed (already rotated), which is
        what display_image passes. This hands off to the mark painter's mapper
        so erase holes and overlays land exactly on the marks they belong to;
        it used to turn the other way and mix rotated with unrotated sizes,
        which put the holes beside the strokes on a 90/270 picture.
        """
        return self._mark_display_mapper(original_size, scale_x, scale_y, draw_x, draw_y)(x, y)

    def _invalidate_line_caches(self):
        """Clear caches so the next render repaints lines/erases."""
        if isinstance(getattr(self, 'enhancement_cache', None), dict):
            self.enhancement_cache.clear()
        if isinstance(getattr(self, 'scaled_cache', None), dict):
            self.scaled_cache.clear()
