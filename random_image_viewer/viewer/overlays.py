"""Fixed overlays over the picture: guides, the composition grids' handles, the clean reference.

A part of the main window (RandomImageViewer inherits OverlaysMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import json
import math
import time

from PySide6.QtGui import QPixmap, QPainter, QColor, QPen, QIcon, QImage
from PySide6.QtCore import Qt, QRectF, QPointF
from random_image_viewer.image_utils import is_animated_image, is_video_file


class OverlaysMixin:
    # ...existing code...
    def _create_overlay_icon(self, icon_type):
        """Create a QPainter-drawn icon for overlay tool buttons.
        icon_type: 'crosshair' or 'grid'
        """
        size = 18
        img = QImage(size, size, QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing, False)
        pen = QPen(QColor("#c8c8c8"), 1, Qt.SolidLine)
        p.setPen(pen)

        if icon_type == 'crosshair':
            cx, cy = size // 2, size // 2
            gap = 3  # gap around center
            # Vertical arm: top segment + bottom segment
            p.drawLine(cx, 0, cx, cy - gap)
            p.drawLine(cx, cy + gap, cx, size - 1)
            # Horizontal arm: left segment + right segment
            p.drawLine(0, cy, cx - gap, cy)
            p.drawLine(cx + gap, cy, size - 1, cy)
        elif icon_type == 'crossgrid':
            # ✛ small crosses in a 3 x 3 grid
            for cx in (3, 9, 15):
                for cy in (3, 9, 15):
                    p.drawLine(cx - 2, cy, cx + 2, cy)
                    p.drawLine(cx, cy - 2, cx, cy + 2)
        elif icon_type == 'grid':
            # Outer border
            p.drawRect(0, 0, size - 1, size - 1)
            # Two vertical dividers at 1/3 and 2/3
            v1 = size // 3
            v2 = (size * 2) // 3
            p.drawLine(v1, 0, v1, size - 1)
            p.drawLine(v2, 0, v2, size - 1)
            # Two horizontal dividers at 1/3 and 2/3
            h1 = size // 3
            h2 = (size * 2) // 3
            p.drawLine(0, h1, size - 1, h1)
            p.drawLine(0, h2, size - 1, h2)

        p.end()
        return QIcon(QPixmap.fromImage(img))

    def _guide_pen(self):
        """A copy of the current pen, for a guide being switched on.

        Guides keep it from then on, the way lines keep the size and colour
        they were drawn with, so the brush slider and colour picker only
        affect what you draw next. Switch a guide off and on to restyle it.
        """
        return QPen(QColor(self.line_color), max(1, int(self.line_thickness)), Qt.SolidLine)

    def _draw_fixed_overlays(self, painter, draw_x, draw_y, zoomed_width, zoomed_height):
        """Draw crosshair and/or 3x3 grid overlay onto an already-active QPainter.
        Coordinates are in display/pixmap space.
        """
        if self.crosshair_overlay:
            painter.setPen(self._crosshair_pen or self._guide_pen())
            cx = draw_x + zoomed_width // 2
            cy = draw_y + zoomed_height // 2
            # Full-length vertical and horizontal cross through image center
            painter.drawLine(cx, draw_y, cx, draw_y + zoomed_height)
            painter.drawLine(draw_x, cy, draw_x + zoomed_width, cy)

        if (self._comp_grids and self.__dict__.get('_comp_grids_shown', True)
                and not self._guides_off_for_video()):
            from random_image_viewer.drawing import comp_grids
            grids = list(self._comp_grids.items())
            points = self.__dict__.get('_grid_points') or {}
            for rect in self._comp_grid_rects(draw_x, draw_y, zoomed_width, zoomed_height):
                comp_grids.paint_grids(painter, rect, grids, opacity=self._comp_grid_opacity / 100.0,
                                       params=points, width=float(self.__dict__.get('_comp_grid_width', 1)),
                                       colour_over=self.__dict__.get('_comp_grid_colour'))
            self._draw_grid_handles(painter, draw_x, draw_y, zoomed_width, zoomed_height)

    def _guides_off_for_video(self):
        """A video (or music) shown: the ▦ grids and the ∴ / ✛ point grids
        stay off it, though on (their buttons keep their state, and they are
        back on the next picture). The crosshair still shows."""
        return is_video_file(self.current_image)

    def _grid_handles_on(self):
        win = self.__dict__.get('_grids_window')
        return bool(win is not None and win.isVisible() and self._comp_grids
                    and not self._guides_off_for_video()
                    and self.__dict__.get('_comp_grids_shown', True)
                    and getattr(self, 'lines_visible', True))

    def _grid_handles(self):
        """[(key, index, true point, shown point, rect, orient)] - label
        coords; *shown* is the true point kept inside the view."""
        if not self._grid_handles_on():
            return []
        from random_image_viewer.drawing import comp_grids
        tx = self._compute_line_transform()
        if not tx:
            return []
        label = self.image_label
        m = self._GRID_HANDLE_R + 4
        view = QRectF(m, m, max(1, label.width() - 2 * m), max(1, label.height() - 2 * m))
        stored = self.__dict__.get('_grid_points') or {}
        out = []
        rects = self._comp_grid_rects(tx['draw_x'], tx['draw_y'], tx['zoomed_width'], tx['zoomed_height'])
        for key, orient in self._comp_grids.items():
            pts = comp_grids.points(key, stored.get(key))
            if not pts:
                continue
            for rect in rects[:1]:          # (◧ Studio: on the canvas half)
                for i, f in enumerate(pts):
                    x, y = comp_grids.point_on(rect, orient, f)
                    shown = QPointF(min(max(x, view.left()), view.right()),
                                    min(max(y, view.top()), view.bottom()))
                    out.append((key, i, QPointF(x, y), shown, rect, orient))
        return out

    def _draw_grid_handles(self, painter, draw_x, draw_y, zoomed_width, zoomed_height):
        handles = self._grid_handles()
        if not handles:
            return
        from random_image_viewer.drawing import comp_grids
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        r = self._GRID_HANDLE_R
        held = self.__dict__.get('_grid_drag')
        for key, i, true, shown, _rect, _o in handles:
            colour = comp_grids.colour(key, 1.0)
            off = (true - shown).manhattanLength() > 0.5
            if off:
                # off the view: a short line from the handle towards it
                d = true - shown
                n = math.hypot(d.x(), d.y()) or 1.0
                tip = shown + QPointF(d.x() / n, d.y() / n) * (r + 9)
                for pen in (QPen(QColor(0, 0, 0, 200), 3.2), QPen(colour, 1.6)):
                    painter.setPen(pen)
                    painter.drawLine(shown, tip)
            grabbed = held is not None and held[0] == key and held[1] == i
            painter.setPen(QPen(QColor(0, 0, 0, 210), 3.0))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(shown, r, r)
            painter.setPen(QPen(QColor(255, 255, 255, 240), 1.4))
            painter.setBrush(QColor(colour.red(), colour.green(), colour.blue(), 230 if grabbed else 150))
            painter.drawEllipse(shown, r, r)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(255, 255, 255))
            painter.drawEllipse(shown, 1.6, 1.6)
        painter.restore()

    def grid_handle_at(self, pos):
        """The handle under *pos* (label coords): (key, index, ...), or None."""
        best = None
        for h in self._grid_handles():
            d = math.hypot(h[3].x() - pos.x(), h[3].y() - pos.y())
            if d <= self._GRID_HANDLE_GRAB and (best is None or d < best[0]):
                best = (d, h)
        return best[1] if best else None

    def grid_handle_press(self, pos, button=Qt.LeftButton):
        """A press on a handle: dragged from here on (right-click: that
        grid's points back to their defaults). True when taken."""
        h = self.grid_handle_at(pos)
        if h is None:
            return False
        key, i, true, shown, rect, orient = h
        if button == Qt.RightButton:
            pts = self.__dict__.get('_grid_points') or {}
            pts.pop(key, None)
            self._grid_points = pts
            self._save_grid_points()
            self._refresh_grid_view()
            self.status.showMessage("▦ Perspective points back to where they were", 2500)
            return True
        # (grabbed off the view: the point jumps to the pen, then follows it)
        self._grid_drag = (key, i, rect, orient, true - shown if (true - shown).manhattanLength() < 0.5
                           else QPointF(0, 0))
        self.image_label.setCursor(Qt.ClosedHandCursor)
        self._refresh_grid_view()
        return True

    def grid_handle_move(self, pos):
        drag = self.__dict__.get('_grid_drag')
        if drag is None:
            return False
        from random_image_viewer.drawing import comp_grids
        key, i, rect, orient, _off = drag
        stored = self.__dict__.get('_grid_points') or {}
        pts = comp_grids.points(key, stored.get(key))
        fx, fy = comp_grids.fraction_of(rect, orient, pos.x(), pos.y())
        pts[i] = (fx, fy)
        if key in comp_grids.HORIZON_PAIR and i in (0, 1):
            pts[1 - i] = (pts[1 - i][0], fy)            # one horizon
        stored[key] = [list(p) for p in pts]
        self._grid_points = stored
        now = time.monotonic()
        if now - self.__dict__.get('_grid_drag_paint', 0.0) > 0.016:
            self._grid_drag_paint = now
            self._refresh_grid_view(live=True)
        return True

    def grid_handle_release(self):
        if self.__dict__.pop('_grid_drag', None) is None:
            return False
        self._save_grid_points()
        self.apply_tool_cursor()
        self._refresh_grid_view()
        return True

    def _save_grid_points(self):
        try:
            self._settings.setValue("comp_grid_points", json.dumps(self.__dict__.get('_grid_points') or {}))
        except Exception as e:
            print(f"▦ grid points not saved: {e!r}")

    def _load_grid_points(self):
        try:
            raw = json.loads(str(self._settings.value("comp_grid_points", "") or "{}"))
            return {k: [[float(x), float(y)] for x, y in v] for k, v in raw.items()}
        except Exception:
            return {}

    def _refresh_grid_view(self, live=False):
        """The grids drawn again: on the GPU canvas a repaint (they are its
        overlay), else the view made again."""
        self._studio_float_repaint()        # ◧ (the picture's are in the floating panel)
        gpu = self.__dict__.get('_gpu_canvas')
        if self.__dict__.get('_gpu_display') and gpu is not None and getattr(gpu, 'active', False):
            gpu._full = True
            gpu.update()
            return
        if live and not self.current_image:
            return
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if self.current_image:
            self.display_image(self.current_image)

    def _comp_grid_rects(self, draw_x, draw_y, zoomed_width, zoomed_height):
        """Where the ▦ grids go (display coords): the picture - in ◧ Studio
        each half, the canvas and the picture, the same grid on both (the
        study and its model measured alike)."""
        from PySide6.QtCore import QRectF
        whole = [QRectF(draw_x, draw_y, zoomed_width, zoomed_height)]
        if not self.studio_mode or not self.current_image:
            return whole
        base = self.pixmap_cache.get(self.current_image)
        if base is None or base.isNull():
            return whole
        offset = self._studio_offset(base)
        sheet = offset + base.width()
        if self.rotation_angle % 180 == 0:
            k = zoomed_width / sheet
            if self.__dict__.get('_studio_float_on'):
                # (the picture is in the floating panel, and its grid with it: _reference_overlay)
                return [QRectF(draw_x, draw_y, base.width() * k, zoomed_height)]
            return [QRectF(draw_x, draw_y, base.width() * k, zoomed_height),
                    QRectF(draw_x + offset * k, draw_y, base.width() * k, zoomed_height)]
        k = zoomed_height / sheet           # turned a quarter: the halves one above the other
        return [QRectF(draw_x, draw_y, zoomed_width, base.width() * k),
                QRectF(draw_x, draw_y + offset * k, zoomed_width, base.width() * k)]

    def _fixed_overlays_on(self):
        """Something is laid over the finished view: crosshair, ▦ grids, or
        ◧🔒 the clean reference."""
        grids = self.grid_overlay and not self._guides_off_for_video()
        return bool(self.crosshair_overlay or grids or self._clean_reference_on()
                    or self._studio_float_cover() is not None)

    def _clean_reference_on(self):
        """◧🔒 Studio keeps the picture clean: effects, blends and anything
        on a layer go to the canvas, the picture is shown as it is. ◧✨←
        (the effects as a study on the canvas) keeps it clean too: there the
        effects left the picture alone already, but a layer's blend still
        changed it."""
        path = self.current_image
        return bool(self.studio_mode and path
                    and (getattr(self, 'studio_ref_clean', False) or getattr(self, 'studio_fx_left', False))
                    and self.image_visible and not is_video_file(path) and not is_animated_image(path)
                    and getattr(self, '_pdf_doc', None) is None)

    def _clean_reference_view(self):
        """The plain Studio sheet fitted to the view exactly as the display
        fits it (turned, scaled, placed - _scale_pixmap_now), no effects, no
        marks. Kept while the view stays. (Laid through the marks' transform
        instead, the picture came out ~2 px wider than the display's own.)"""
        base = self.pixmap_cache.get(self.current_image)
        if base is None or base.isNull():
            return None, None
        sheet = self._studio_sheet(base)
        label = self.image_label
        size = label.size()
        key = (sheet.cacheKey(), size.width(), size.height(), label.zoom_factor,
               label.pan_offset_x, label.pan_offset_y, self.rotation_angle, self.flipped_h,
               self.flipped_v, self._canvas_key(), self._picture_look())
        kept = self.__dict__.get('_clean_ref_kept')
        if kept is None or kept[0] != key:
            turned = self._apply_cached_transforms(sheet)
            view = self._scale_pixmap_now(turned, size, label.zoom_factor,
                                          label.pan_offset_x, label.pan_offset_y)
            kept = self._clean_ref_kept = (key, view)
        return base, kept[1]

    def _draw_clean_reference(self, painter):
        """◧🔒 The picture, untouched, laid over its half of the Studio sheet -
        whatever the effects, a layer's blend or a mark did there is covered."""
        if getattr(self, 'original_pixmap', None) is None:
            return
        base, view = self._clean_reference_view()
        tx = self._compute_line_transform()
        if view is None or not tx:
            return
        try:
            original_size = self.original_pixmap.size()
            if self.rotation_angle in (90, 270):
                unrot_w, unrot_h = original_size.height(), original_size.width()
            else:
                unrot_w, unrot_h = original_size.width(), original_size.height()
            to_view = self._picture_to_display(
                self._mark_display_mapper(original_size, tx['scale_x'], tx['scale_y'],
                                          tx['draw_x'], tx['draw_y']), unrot_w, unrot_h)
            # where the picture's half is: its rect, a few px over into the
            # gap (the clean view has the same gap there)
            area = to_view.mapRect(QRectF(self._studio_offset(base), 0, base.width(),
                                          base.height())).adjusted(-4, -4, 4, 4)
        except Exception:
            return
        painter.save()
        painter.setClipRect(area)
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        painter.setOpacity(1.0)
        painter.drawPixmap(0, 0, view)
        # the guides over it again: the clean picture covered them too - a guide
        # drawn on the picture showed on the canvas (its copy) but was gone from
        # the picture itself (◧✨← and ◧🔒; the user). Guides are no marks of
        # the picture's, they are for measuring against it.
        if getattr(self, 'lines_visible', True):
            guides = [(kind, mark) for layer in self.layers if layer.visible
                      for kind, mark in self._ordered_marks(layer) if self._is_guide(kind, mark)]
            if guides:
                try:
                    label = self.image_label
                    self._paint_layer_marks(painter, guides, label.width(), label.height(),
                                            *self._fx_view_params())
                except Exception as e:
                    print(f"◧ guides over the clean picture: {e}")
        painter.restore()

    def _apply_fixed_overlays_to_pixmap(self, pixmap):
        """Apply crosshair/grid overlay on top of pixmap (display space).
        Returns a copy with overlays painted, or the original if nothing to draw.
        """
        clean = self._clean_reference_on()
        cover = self._studio_float_cover()      # ◧ the picture is in the floating panel
        grids = self.grid_overlay and not self._guides_off_for_video()
        if not (self.crosshair_overlay or grids or clean or cover is not None):
            return pixmap
        if not getattr(self, 'lines_visible', True) and not clean and cover is None:
            return pixmap
        if not pixmap or pixmap.isNull():
            return pixmap

        tx = self._compute_line_transform()
        if not tx:
            return pixmap

        result = pixmap.copy()
        painter = QPainter(result)
        painter.setRenderHint(QPainter.Antialiasing, False)
        if clean and cover is None:
            self._draw_clean_reference(painter)
        if cover is not None:
            self._draw_studio_float_cover(painter, cover)
        if getattr(self, 'lines_visible', True):
            self._draw_fixed_overlays(
                painter,
                tx['draw_x'], tx['draw_y'],
                tx['zoomed_width'], tx['zoomed_height']
            )
        painter.end()
        return result
