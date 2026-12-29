"""Guides: the dot and cross grids, corner marks, the canvas mask, composition grids.

A part of the main window (RandomImageViewer inherits GridsMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import math
import time

from PySide6.QtWidgets import QLabel, QWidget, QHBoxLayout, QMenu, QWidgetAction
from PySide6.QtGui import QPixmap, QPainter, QColor, QIcon, QPolygonF
from PySide6.QtCore import Qt, QTimer, QRectF, QPointF
from random_image_viewer.widgets.clickable_slider import ClickableSlider
from random_image_viewer.widgets.color_picker_popup import ColorPickerPopup


class GridsMixin:
    def _guides_tip(self):
        tip = ("Hide guides (ruler lines, free lines, polylines) - what is painted stays"
               if self.guides_visible else "Show guides (ruler lines, free lines, polylines)")
        return tip + f"\nRight-click: guides opacity ({round(self.guides_opacity * 100)}%)"

    def _guides_opacity_menu(self, pos=None):
        """👁 right-click: a slider for the opacity of all the guides drawn
        so far (and to come) - each keeps its own, this fades them all."""
        btn = self.toggle_lines_btn
        menu = QMenu(btn)
        box = QWidget(menu)
        row = QHBoxLayout(box)
        row.setContentsMargins(10, 6, 10, 6); row.setSpacing(6)
        row.addWidget(QLabel("Guides"))
        slider = ClickableSlider(Qt.Horizontal)
        slider.setRange(0, 100)
        slider.setSingleStep(5); slider.setPageStep(10)
        slider.setFixedWidth(140)
        slider.setValue(round(self.guides_opacity * 100))
        value = QLabel(f"{slider.value()}%")
        value.setFixedWidth(36)
        row.addWidget(slider); row.addWidget(value)
        slider.valueChanged.connect(lambda v: (value.setText(f"{v}%"), self.set_guides_opacity(v / 100.0)))
        act = QWidgetAction(menu)
        act.setDefaultWidget(box)
        menu.addAction(act)
        menu.addSeparator()
        full = menu.addAction("Full opacity (100%)")
        full.triggered.connect(lambda: self.set_guides_opacity(1.0))
        at = btn.mapToGlobal(pos) if pos is not None else btn.mapToGlobal(btn.rect().bottomLeft())
        menu.exec(at)

    def set_guides_opacity(self, value):
        """Opacity of all the guides (0..1); shows them if 👁 hid them."""
        value = min(1.0, max(0.0, float(value)))
        if value == self.guides_opacity:
            return
        self.guides_opacity = value
        if value > 0 and not self.guides_visible:
            self.toggle_line_visibility(True)
        btn = getattr(self, 'toggle_lines_btn', None)
        if btn is not None:
            btn.setToolTip(self._guides_tip())
        self.status.showMessage(f"👁 Guides at {round(value * 100)}% opacity", 1500)
        # (many steps while the slider is dragged: one redraw for them)
        timer = self.__dict__.get('_guides_fade_timer')
        if timer is None:
            timer = self._guides_fade_timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(30)
            timer.timeout.connect(self._redraw_for_guides)
        timer.start()

    def _redraw_for_guides(self):
        if hasattr(self, '_lut_process_cache'):
            self._lut_process_cache.clear()
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if self.current_image:
            self.display_image(self.current_image)

    @classmethod
    def _is_guide(cls, kind, mark):
        """True for a vertical / horizontal ruler line, and a free line or a
        polyline made as a guide (older ones all were; with 'Lines are paint'
        they are painted into the layer - 'guide': False)."""
        if kind in cls._GUIDE_KINDS:
            return True
        if kind == 'free_line' or (kind == 'fill' and isinstance(mark, dict)
                                   and mark.get('shape') == 'polyline'):
            return not isinstance(mark, dict) or mark.get('guide', True)
        return False

    def toggle_line_visibility(self, checked):
        """👁: show / hide the guides - ruler lines, free lines, polylines.
        What is painted (brush strokes, fills, snapshots) stays; a whole
        layer is hidden with its tick in 📚."""
        self.guides_visible = bool(checked)
        btn = getattr(self, 'toggle_lines_btn', None)
        if btn is not None:
            if btn.isChecked() != self.guides_visible:
                btn.blockSignals(True); btn.setChecked(self.guides_visible); btn.blockSignals(False)
            btn.setText("👁" if checked else "🙈")  # Eye open/closed
            btn.setToolTip(self._guides_tip())
        # (Guides are drawn over each layer's image, never into it: nothing
        # to lay again.)
        # Clear LUT cache since line visibility changed
        if hasattr(self, '_lut_process_cache'):
            self._lut_process_cache.clear()
        # Clear enhancement cache to force full redraw
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        
        # Redraw current image to show/hide lines
        if self.current_image:
            # Force full display_image to ensure visibility changes are applied
            self.display_image(self.current_image)

    def toggle_crosshair_overlay(self, checked):
        """Toggle the centered crosshair overlay."""
        self.crosshair_overlay = bool(checked)
        self._crosshair_pen = self._guide_pen() if self.crosshair_overlay else None
        if hasattr(self, 'crosshair_tool_btn'):
            self.crosshair_tool_btn.blockSignals(True)
            self.crosshair_tool_btn.setChecked(self.crosshair_overlay)
            self.crosshair_tool_btn.blockSignals(False)
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if self.current_image:
            self.display_image(self.current_image)

    @property
    def dot_grid(self):
        v = self.__dict__.get('_dot_grid')
        if v is None:
            settings = self.__dict__.get('_settings')
            if settings is None:
                return False            # (asked before the settings are there)
            v = self._dot_grid = str(settings.value("dot_grid", "false")).lower() in ("true", "1")
        return v

    def dot_grid_spacing(self):
        try:
            s = int(self._settings.value("dot_grid_spacing", 64))
        except (TypeError, ValueError):
            s = 64
        return s if s in self._DOT_GRID_SPACINGS else 64

    def dot_grid_colour(self):
        c = QColor(str(self._setting("dot_grid_colour", "") or ""))
        return c if c.isValid() else QColor(self._DOT_GRID_COLOUR)

    def dot_grid_size(self):
        """∴ How big each dot is, screen px (1: a single pixel, as it was)."""
        try:
            s = int(self._setting("dot_grid_size", 1))
        except (TypeError, ValueError):
            s = 1
        return s if s in self._DOT_GRID_SIZES else 1

    def set_dot_grid(self, on=None, spacing=None, colour=None, size=None):
        """∴ The dot grid on / off, its spacing (picture px), colour and dot size, remembered."""
        if on is not None:
            self._dot_grid = bool(on)
            self._settings.setValue("dot_grid", "true" if on else "false")
        if spacing is not None:
            self._settings.setValue("dot_grid_spacing", int(spacing))
        if colour is not None:
            self._settings.setValue("dot_grid_colour", QColor(colour).name(QColor.HexArgb))
        if size is not None:
            self._settings.setValue("dot_grid_size", int(size))
        self.image_label.update()
        gpu = self.__dict__.get('_gpu_canvas')
        if gpu is not None and gpu.active:
            gpu._full = True
            gpu.update()
        if on is not None:
            self.status.showMessage(
                f"∴ Dot grid {'on' if self._dot_grid else 'off'} - right-click the grid button for "
                "its spacing", 3000)

    def paint_dot_grid(self, painter):
        """The ∴ dot grid and the ✛ cross grid, those on, onto *painter*
        (canvas / label coordinates)."""
        if self.canvas_mask and self.current_image and not self._guides_off_for_video():
            self.paint_canvas_mask(painter)         # the paint past the canvas's edges, hidden
        if self.canvas_weave and self.current_image and not self._guides_off_for_video():
            self.paint_canvas_weave(painter)        # 🧵 the canvas's texture, under the guides
        if self.show_wet_paint and self.current_image and not self._guides_off_for_video():
            self.paint_wet_view(painter)            # 👁 what is still wet
        if self.corner_marks and self.current_image and not self._guides_off_for_video():
            self.paint_corner_marks(painter)
        if not (getattr(self, 'lines_visible', True) and self.current_image):
            return
        if self._guides_off_for_video():
            return
        if self.dot_grid:
            self._paint_point_grid(painter, self.dot_grid_spacing(), self.dot_grid_colour(), 0,
                                   thick=self.dot_grid_size())
        if self.cross_grid:
            self._paint_point_grid(painter, self.cross_grid_spacing(), self.cross_grid_colour(),
                                   self.cross_grid_size(), fit=self.cross_grid_fit,
                                   thick=self.cross_grid_thick())

    @staticmethod
    def _grid_axis(start, length, step, fit):
        """Positions along one side: every *step* from *start*; *fit*: the
        step nearest to it that divides *length* evenly, so the first and
        the last land on the canvas edges (its corners)."""
        import numpy as np
        if fit and length > 0:
            n = max(1, int(round(length / step)))
            return start + np.linspace(0.0, float(length), n + 1)
        return start + np.arange(0.0, length + 0.5, step)

    def _paint_point_grid(self, painter, spacing, colour, cross_px, pixel_ratio=None, fit=False, thick=1):
        """Points every *spacing* picture px over the sheet (so they stay on
        it as it zooms, pans and turns): a single screen pixel each, or a
        cross *cross_px* real screen pixels wide, 1 px thin. Every 2nd, 4th
        ... when they would come closer than _DOT_GRID_MIN_PX (crosses: their
        size + a gap) - never a haze. Snapped to whole device pixels: crisp.
        *pixel_ratio*: the painter's, when it is not the screen (the view as
        saved): snapped to its pixels, the same points as on screen."""
        to_screen = self._fill_screen_mapper()
        if to_screen is None:
            return
        try:
            uw, uh = self._sheet_unrotated()
        except Exception:
            return
        # the picture -> screen mapping is affine: three points give it
        o, ax, ay = to_screen(0, 0), to_screen(1000, 0), to_screen(0, 1000)
        ux = ((ax.x() - o.x()) / 1000.0, (ax.y() - o.y()) / 1000.0)
        uy = ((ay.x() - o.x()) / 1000.0, (ay.y() - o.y()) / 1000.0)
        step = float(spacing)
        per = max(math.hypot(*ux), math.hypot(*uy))         # screen px per picture px
        try:
            dpr = float(self.image_label.devicePixelRatioF()) or 1.0
        except Exception:
            dpr = 1.0
        thick = max(1, int(thick))          # (a dot's size / a cross's thickness, device px)
        least = max(self._DOT_GRID_MIN_PX, (cross_px * thick + 4) / dpr if cross_px else (thick + 4) / dpr)
        while step * per < least and step < max(uw, uh):
            step *= 2
        if pixel_ratio:
            dpr = float(pixel_ratio)
        import numpy as np
        # ◧ In Studio each side its own grid from its own left edge - the
        # canvas's from 0, the picture's from where it starts - so the n-th
        # point on one is the n-th on the other (matching, measuring across);
        # from the sheet's edge alone they fell wherever the offset put them.
        regions = [(0.0, 0.0, float(uw), float(uh))]
        if getattr(self, 'studio_mode', False):
            parts = self._export_parts()
            if 'painting' in parts and 'picture' in parts:
                regions = [(float(r.x()), float(r.y()), float(r.width()), float(r.height()))
                           for r in (parts['painting'], parts['picture'])]
        gxs, gys = [], []
        for rx, ry, rw, rh in regions:
            xs = self._grid_axis(rx, rw, step, fit)
            ys = self._grid_axis(ry, rh, step, fit)
            if len(xs) * len(ys) > 400_000:
                return
            mx, my = np.meshgrid(xs, ys)
            gxs.append(mx.ravel())
            gys.append(my.ravel())
        gx, gy = np.concatenate(gxs), np.concatenate(gys)
        sx = o.x() + gx * ux[0] + gy * uy[0]
        sy = o.y() + gx * ux[1] + gy * uy[1]
        w, h = self.image_label.width(), self.image_label.height()
        reach = (cross_px * thick / dpr) if cross_px else thick
        keep = (sx >= -reach) & (sx <= w + reach) & (sy >= -reach) & (sy <= h + reach)
        sx, sy = sx[keep], sy[keep]
        if not len(sx):
            return
        # Each a set of rectangles on whole device pixels: one pixel thin,
        # exactly *cross_px* long - rectangles land on pixel edges the same
        # on the plain canvas and the GPU's (1 px lines' ends did not: 4, 5
        # or 6 px arms by the renderer).
        cx = np.round(sx * dpr).astype(np.int64) - thick // 2      # the centre pixel(s), device px
        cy = np.round(sy * dpr).astype(np.int64) - thick // 2
        u = 1.0 / dpr
        if cross_px:
            rects = self._cross_rects(cx.tolist(), cy.tolist(), cross_px // 2, u, thick)
        else:
            rects = [QRectF(x * u, y * u, thick * u, thick * u) for x, y in zip(cx.tolist(), cy.tolist())]
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, False)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(colour))
        painter.drawRects(rects)
        painter.restore()

    @staticmethod
    def _cross_rects(xs, ys, half, u=1.0, thick=1):
        """Crosses with their centres' first pixel at (xs, ys), *thick* wide,
        arms *half* times that: rectangles that do not overlap (a see-through
        colour stays even), in pixels times *u*."""
        arm = half * thick
        rects = []
        for x, y in zip(xs, ys):
            rects.append(QRectF((x - arm) * u, y * u, (2 * arm + thick) * u, thick * u))
            rects.append(QRectF(x * u, (y - arm) * u, thick * u, arm * u))          # arm above
            rects.append(QRectF(x * u, (y + thick) * u, thick * u, arm * u))        # arm below
        return rects

    @property
    def corner_marks(self):
        v = self.__dict__.get('_corner_marks')
        if v is None:
            if self.__dict__.get('_settings') is None:
                return False
            v = self._corner_marks = str(self._setting("corner_marks", "false")).lower() in ("true", "1")
        return v

    def set_corner_marks(self, on):
        self._corner_marks = bool(on)
        self._settings.setValue("corner_marks", "true" if on else "false")
        self.image_label.update()
        gpu = self.__dict__.get('_gpu_canvas')
        if gpu is not None and gpu.active:
            gpu._full = True
            gpu.update()
        self.status.showMessage(f"⌜ Corner marks {'on' if on else 'off'}", 2500)

    # -- the paint past the canvas's edges, hidden -------------------------------
    #
    # A brush stroke runs on past the sheet's edge, and what lies out there shows
    # on the surround (darker, over the black). With this on, everything outside
    # the canvas - and, in Studio, outside the picture beside it - is covered
    # with the surround's own colour, as a mat over a painting: the paint is
    # still there (a view setting - nothing is cut off, saving is as before).
    # Drawn over the stroke being laid too, so it never shows out there.

    @property
    def canvas_mask(self):
        v = self.__dict__.get('_canvas_mask')
        if v is None:
            if self.__dict__.get('_settings') is None:
                return False
            v = self._canvas_mask = str(self._setting("canvas_mask", "false")).lower() in ("true", "1")
        return v

    def set_canvas_mask(self, on):
        self._canvas_mask = bool(on)
        self._settings.setValue("canvas_mask", "true" if on else "false")
        self.image_label.update()
        gpu = self.__dict__.get('_gpu_canvas')
        if gpu is not None and gpu.active:
            gpu._full = True
            gpu.update()
        self.status.showMessage("Paint past the canvas's edges: " + ("hidden" if on else "shown"), 2500)

    def toggle_canvas_mask(self):
        self.set_canvas_mask(not self.canvas_mask)

    def _sheet_regions(self):
        """The canvas - in Studio the painting and the picture - as
        (x, y, w, h) on the sheet, or None."""
        try:
            uw, uh = self._sheet_unrotated()
        except Exception:
            return None
        regions = [(0, 0, uw, uh)]
        if getattr(self, 'studio_mode', False):
            parts = self._export_parts()
            if 'painting' in parts and 'picture' in parts:
                regions = [(r.x(), r.y(), r.width(), r.height())
                           for r in (parts['painting'], parts['picture'])]
        return regions

    def paint_canvas_mask(self, painter):
        from PySide6.QtGui import QPainterPath
        to_screen = self._fill_screen_mapper()
        regions = self._sheet_regions()
        if to_screen is None or not regions:
            return
        outside = QPainterPath()
        outside.setFillRule(Qt.OddEvenFill)
        label = self.image_label
        outside.addRect(QRectF(-2, -2, label.width() + 4, label.height() + 4))
        try:
            dpr = float(label.devicePixelRatioF()) or 1.0
        except Exception:
            dpr = 1.0
        for rx, ry, rw, rh in regions:
            # (on whole device pixels: the canvas's own edge, not half a pixel of mat over it)
            corners = [to_screen(x, y) for x, y in ((rx, ry), (rx + rw, ry), (rx + rw, ry + rh), (rx, ry + rh))]
            hole = QPainterPath()
            hole.addPolygon(QPolygonF([QPointF(round(c.x() * dpr) / dpr, round(c.y() * dpr) / dpr) for c in corners]))
            hole.closeSubpath()
            outside = outside.subtracted(hole)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, False)
        painter.setPen(Qt.NoPen)
        painter.fillPath(outside, self._canvas_brush())
        painter.restore()

    def paint_corner_marks(self, painter):
        to_screen = self._fill_screen_mapper()
        if to_screen is None:
            return
        try:
            uw, uh = self._sheet_unrotated()
        except Exception:
            return
        regions = [(0, 0, uw, uh)]
        if getattr(self, 'studio_mode', False):
            parts = self._export_parts()
            if 'painting' in parts and 'picture' in parts:
                regions = [(r.x(), r.y(), r.width(), r.height())
                           for r in (parts['painting'], parts['picture'])]
        try:
            dpr = float(self.image_label.devicePixelRatioF()) or 1.0
        except Exception:
            dpr = 1.0
        u = 1.0 / dpr
        arm = int(round(self._CORNER_ARM * dpr))
        lines = []
        for rx, ry, rw, rh in regions:
            for x, y in ((rx, ry), (rx + rw, ry), (rx, ry + rh), (rx + rw, ry + rh)):
                p = to_screen(x, y)
                cx, cy = round(p.x() * dpr), round(p.y() * dpr)     # whole device pixels: crisp
                lines.append((cx - arm, cy, cx + arm + 1, cy + 1))
                lines.append((cx, cy - arm, cx + 1, cy + arm + 1))
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, False)
        painter.setPen(Qt.NoPen)
        rim = max(1, int(round(dpr)))       # one screen px of dark around the light
        painter.setBrush(QColor(0, 0, 0, 170))
        painter.drawRects([QRectF((x0 - rim) * u, (y0 - rim) * u, (x1 - x0 + 2 * rim) * u,
                                  (y1 - y0 + 2 * rim) * u) for x0, y0, x1, y1 in lines])
        painter.setBrush(QColor(235, 235, 235, 230))
        painter.drawRects([QRectF(x0 * u, y0 * u, (x1 - x0) * u, (y1 - y0) * u)
                           for x0, y0, x1, y1 in lines])
        painter.restore()

    def _crosses_exported(self):
        """✛ shows, so what is saved or copied has it too."""
        return bool(self.current_image and self.cross_grid and getattr(self, 'lines_visible', True)
                    and not self._guides_off_for_video())

    def _export_crosses(self, image, rect, k):
        """The ✛ crosses onto *image* (*rect* of the sheet at *k* times, see
        _render_sheet_part): the set spacing in picture px, each side of
        ◧ Studio from its own corner as on screen, and - like the pens there
        - size and thickness times *k*."""
        if not self._crosses_exported():
            return
        import numpy as np
        size = self.cross_grid_size()
        step = float(self.cross_grid_spacing())
        while step < size + 4:              # (never run into each other)
            step *= 2
        parts = self._export_parts()
        regions = [parts['painting'], parts['picture']] if self.studio_mode else [parts['picture']]
        thick = max(1, int(round(k * self.cross_grid_thick())))
        xs, ys = [], []
        for r in regions:
            if not r.intersects(rect):
                continue
            mx, my = np.meshgrid(self._grid_axis(r.x(), r.width(), step, self.cross_grid_fit),
                                 self._grid_axis(r.y(), r.height(), step, self.cross_grid_fit))
            xs += (np.round((mx.ravel() - rect.x()) * k).astype(np.int64) - thick // 2).tolist()
            ys += (np.round((my.ravel() - rect.y()) * k).astype(np.int64) - thick // 2).tolist()
        if not xs:
            return
        p = QPainter(image)
        p.setPen(Qt.NoPen)
        p.setBrush(self.cross_grid_colour())
        p.drawRects(self._cross_rects(xs, ys, size // 2, 1.0, thick))
        p.end()

    def _view_with_crosses(self, pixmap):
        """*pixmap* (the view's frame) with the ✛ crosses as they show."""
        if not self._crosses_exported():
            return pixmap
        out = pixmap.copy()
        ratio = out.devicePixelRatio() or 1.0
        label = self.image_label
        p = QPainter(out)
        # (they are placed on the label; the frame lies centred in it)
        p.translate(-max(0, (label.width() - out.width()) // 2),
                    -max(0, (label.height() - out.height()) // 2))
        self._paint_point_grid(p, self.cross_grid_spacing(), self.cross_grid_colour(),
                               self.cross_grid_size(), pixel_ratio=ratio, fit=self.cross_grid_fit,
                               thick=self.cross_grid_thick())
        p.end()
        return out

    def _setting(self, key, default):
        settings = self.__dict__.get('_settings')
        return settings.value(key, default) if settings is not None else default

    @property
    def cross_grid(self):
        v = self.__dict__.get('_cross_grid')
        if v is None:
            if self.__dict__.get('_settings') is None:
                return False
            v = self._cross_grid = str(self._setting("cross_grid", "false")).lower() in ("true", "1")
        return v

    @property
    def cross_grid_fit(self):
        """✛ Fit to the canvas: the spacing evened out per side so the
        crosses start and end on the canvas corners."""
        return str(self._setting("cross_grid_fit", "false")).lower() in ("true", "1")

    def set_cross_grid_fit(self, on):
        self._settings.setValue("cross_grid_fit", "true" if on else "false")
        self.set_cross_grid(on=True)

    def cross_grid_spacing(self):
        try:
            s = int(self._setting("cross_grid_spacing", 48))
        except (TypeError, ValueError):
            s = 48
        return s if s in self._CROSS_GRID_SPACINGS else 48

    def cross_grid_size(self):
        try:
            s = int(self._setting("cross_grid_size", 5))
        except (TypeError, ValueError):
            s = 5
        return s if s in self._CROSS_GRID_SIZES else 5

    def cross_grid_thick(self):
        """✛ How thick the crosses' lines are, screen px (their arms grow with it)."""
        try:
            s = int(self._setting("cross_grid_thick", 1))
        except (TypeError, ValueError):
            s = 1
        return s if s in self._CROSS_GRID_THICKS else 1

    def cross_grid_colour(self):
        c = QColor(str(self._setting("cross_grid_colour", "#e6ffd600")))
        return c if c.isValid() else QColor(255, 214, 0, 230)

    def set_cross_grid(self, on=None, spacing=None, size=None, colour=None, thick=None):
        """✛ The cross grid on / off, its density, cross size and colour - remembered."""
        if on is not None:
            self._cross_grid = bool(on)
            self._settings.setValue("cross_grid", "true" if on else "false")
            btn = getattr(self, 'cross_grid_btn', None)
            if btn is not None and btn.isChecked() != bool(on):
                btn.blockSignals(True)
                btn.setChecked(bool(on))
                btn.blockSignals(False)
        if spacing is not None:
            self._settings.setValue("cross_grid_spacing", int(spacing))
        if size is not None:
            self._settings.setValue("cross_grid_size", int(size))
        if thick is not None:
            self._settings.setValue("cross_grid_thick", int(thick))
        if colour is not None:
            self._settings.setValue("cross_grid_colour", QColor(colour).name(QColor.HexArgb))
        self.image_label.update()
        gpu = self.__dict__.get('_gpu_canvas')
        if gpu is not None and gpu.active:
            gpu._full = True
            gpu.update()
        if on is not None:
            self.status.showMessage(
                f"✛ Cross grid {'on' if self._cross_grid else 'off'} - right-click ✛ for density, "
                "size and colour", 3000)

    def _pick_cross_grid_colour(self):
        """Ova's colour picker (not the system's) for the crosses, live as it
        moves; their opacity is kept (set it in the ✛ menu)."""
        popup = self.__dict__.get('_cross_grid_popup')
        if popup is None:
            popup = ColorPickerPopup(self)
            popup.set_title("Cross grid colour")

            def picked(c):
                c = QColor(c)
                c.setAlpha(self.cross_grid_colour().alpha())
                self.set_cross_grid(on=True, colour=c)
            popup.color_picked.connect(picked)
            self._cross_grid_popup = popup
        anchor = getattr(self, 'cross_grid_btn', None)
        popup.set_anchor(anchor)
        solid = QColor(self.cross_grid_colour())
        solid.setAlpha(255)
        popup.set_color(solid)
        popup.set_palette_colors(self._snapped_colors())
        popup.adjustSize()
        self._place_color_popup(popup, anchor, None)
        popup.show()
        popup.raise_()

    def _set_cross_grid_opacity(self, pct):
        c = QColor(self.cross_grid_colour())
        c.setAlpha(int(round(255 * pct / 100.0)))
        self.set_cross_grid(on=True, colour=c)

    def show_cross_grid_menu(self, at):
        """Right-click ✛: on / off, density, cross size, colour."""
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        on = menu.addAction("✛ Cross grid")
        on.setCheckable(True)
        on.setChecked(self.cross_grid)
        on.toggled.connect(lambda v: self.set_cross_grid(on=v))
        corners = menu.addAction("⌜ Corner marks (where the canvas starts)")
        corners.setCheckable(True)
        corners.setChecked(self.corner_marks)
        corners.toggled.connect(self.set_corner_marks)
        mat = menu.addAction("▣ Hide the paint past the canvas's edges (Ctrl+Shift+M)")
        mat.setCheckable(True)
        mat.setChecked(self.canvas_mask)
        mat.toggled.connect(self.set_canvas_mask)
        fit = menu.addAction("⊞ Fit to the canvas (start and end on its corners)")
        fit.setCheckable(True)
        fit.setChecked(self.cross_grid_fit)
        fit.toggled.connect(self.set_cross_grid_fit)
        dens = menu.addMenu("Density (a cross every …)")
        now = self.cross_grid_spacing()
        for s in self._CROSS_GRID_SPACINGS:
            a = dens.addAction(f"{s} px")
            a.setCheckable(True)
            a.setChecked(s == now)
            a.triggered.connect(lambda _c=False, s=s: self.set_cross_grid(on=True, spacing=s))
        size = menu.addMenu("Cross size")
        now = self.cross_grid_size()
        for s in self._CROSS_GRID_SIZES:
            a = size.addAction(f"{s} px")
            a.setCheckable(True)
            a.setChecked(s == now)
            a.triggered.connect(lambda _c=False, s=s: self.set_cross_grid(on=True, size=s))
        thick = menu.addMenu("Thickness")
        now = self.cross_grid_thick()
        for t in self._CROSS_GRID_THICKS:
            a = thick.addAction(f"{t} px")
            a.setCheckable(True)
            a.setChecked(t == now)
            a.triggered.connect(lambda _c=False, t=t: self.set_cross_grid(on=True, thick=t))
        menu.addSeparator()
        sw = QPixmap(14, 14)
        sw.fill(self.cross_grid_colour())
        menu.addAction(QIcon(sw), "Colour…", self._pick_cross_grid_colour)
        opac = menu.addMenu("Opacity")
        now = round(self.cross_grid_colour().alphaF() * 100)
        for pct in (100, 80, 60, 40, 25, 15):
            a = opac.addAction(f"{pct} %")
            a.setCheckable(True)
            a.setChecked(abs(now - pct) <= 2)
            a.triggered.connect(lambda _c=False, p=pct: self._set_cross_grid_opacity(p))
        menu.exec(at)

    def show_grid_menu(self, at):
        """Right-click on the grid button: grids off, the dot grid, its spacing."""
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        a = menu.addAction("▦ Composition grids shown")
        a.setCheckable(True)
        a.setChecked(bool(self._comp_grids_shown))
        a.setEnabled(bool(self._comp_grids))
        a.toggled.connect(self.set_comp_grids_shown)
        c = menu.addAction("▦ Clear the chosen grids")
        c.setEnabled(bool(self._comp_grids))
        c.triggered.connect(self.clear_comp_grids)
        d = menu.addAction("∴ Dot grid")
        d.setCheckable(True)
        d.setChecked(self.dot_grid)
        d.toggled.connect(lambda on: self.set_dot_grid(on=on))
        menu.addSeparator()
        now = self.dot_grid_spacing()
        for s in self._DOT_GRID_SPACINGS:
            act = menu.addAction(f"Dots every {s} px")
            act.setCheckable(True)
            act.setChecked(s == now)
            act.triggered.connect(lambda _c=False, s=s: self.set_dot_grid(on=True, spacing=s))
        menu.addSeparator()
        sizes = menu.addMenu("Dot size")
        now = self.dot_grid_size()
        for s in self._DOT_GRID_SIZES:
            act = sizes.addAction(f"{s} px")
            act.setCheckable(True)
            act.setChecked(s == now)
            act.triggered.connect(lambda _c=False, s=s: self.set_dot_grid(on=True, size=s))
        sw = QPixmap(14, 14)
        sw.fill(self.dot_grid_colour())
        menu.addAction(QIcon(sw), "Dot colour…", self._pick_dot_grid_colour)
        opac = menu.addMenu("Dot opacity")
        now = round(self.dot_grid_colour().alphaF() * 100)
        for pct in (100, 80, 60, 40, 25):
            a = opac.addAction(f"{pct} %")
            a.setCheckable(True)
            a.setChecked(abs(now - pct) <= 2)
            a.triggered.connect(lambda _c=False, p=pct: self._set_dot_grid_opacity(p))
        menu.exec(at)

    def _pick_dot_grid_colour(self):
        """Ova's colour picker for the ∴ dots, live; their opacity kept."""
        popup = self.__dict__.get('_dot_grid_popup')
        if popup is None:
            popup = ColorPickerPopup(self)
            popup.set_title("Dot grid colour")

            def picked(c):
                c = QColor(c)
                c.setAlpha(self.dot_grid_colour().alpha())
                self.set_dot_grid(on=True, colour=c)
            popup.color_picked.connect(picked)
            self._dot_grid_popup = popup
        anchor = getattr(self, 'grid_tool_btn', None)
        popup.set_anchor(anchor)
        solid = QColor(self.dot_grid_colour())
        solid.setAlpha(255)
        popup.set_color(solid)
        popup.set_palette_colors(self._snapped_colors())
        popup.adjustSize()
        self._place_color_popup(popup, anchor, None)
        popup.show()
        popup.raise_()

    def _set_dot_grid_opacity(self, pct):
        c = QColor(self.dot_grid_colour())
        c.setAlpha(int(round(255 * pct / 100.0)))
        self.set_dot_grid(on=True, colour=c)

    # -- ▦ composition grids (drawing/comp_grids, widgets/grids_window) -------

    def _settings_int(self, key, default, lo, hi):
        try:
            return max(lo, min(hi, int(self._settings.value(key, default))))
        except (TypeError, ValueError):
            return default

    def _load_comp_grids(self):
        """{key: orient} of the grids left on, from the settings."""
        from random_image_viewer.drawing import comp_grids
        out = {}
        raw = str(self._settings.value("comp_grids", "") or "")
        for part in raw.split(','):
            key, _, orient = part.partition(':')
            if key in comp_grids.GRIDS:
                try:
                    out[key] = int(orient or 0) % 4
                except ValueError:
                    out[key] = 0
        return out

    def _comp_grids_changed(self):
        """Saved, the palette and the button brought up to date, the view
        drawn again."""
        self._settings.setValue("comp_grids", ",".join(f"{k}:{o}" for k, o in self._comp_grids.items()))
        self._settings.setValue("comp_grid_opacity", int(self._comp_grid_opacity))
        self._settings.setValue("comp_grid_width", int(self._comp_grid_width))
        self._settings.setValue("comp_grid_colour", self._comp_grid_colour.name(QColor.HexArgb)
                                if self._comp_grid_colour is not None else "")
        self._settings.setValue("comp_grids_shown", "true" if self._comp_grids_shown else "false")
        self.grid_overlay = bool(self._comp_grids) and self._comp_grids_shown
        win = self.__dict__.get('_grids_window')
        if win is not None:
            win.set_state(self._comp_grids, self._comp_grid_opacity, self._comp_grids_shown,
                          width=self._comp_grid_width, colour=self._comp_grid_colour)
        self._sync_grid_button()
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if self.current_image:
            self.display_image(self.current_image)

    def _grids_on(self):
        """▦ on: the grids shown (the chosen ones drawn), or the palette open
        to choose them - what ▦ turns off."""
        win = self.__dict__.get('_grids_window')
        return bool(self._comp_grids_shown and (self._comp_grids or (win is not None and win.isVisible())))

    def _sync_grid_button(self):
        """The ▦ button lit while the grids are on (see _grids_on)."""
        btn = getattr(self, 'grid_tool_btn', None)
        if btn is None:
            return
        on = self._grids_on()
        if btn.isChecked() != on:
            btn.blockSignals(True)
            btn.setChecked(on)
            btn.blockSignals(False)

    def set_comp_grid(self, key, on, orient=None):
        """Grid *key* on / off (others stay as they are); *orient* its turn."""
        if on:
            self._comp_grids[key] = (orient if orient is not None
                                     else self._comp_grids.get(key, self._grid_palette_orient(key)))
            self._comp_grids_shown = True       # (a grid picked while they were off: shown)
        else:
            self._comp_grids.pop(key, None)
        self._comp_grids_changed()

    def _grid_palette_orient(self, key):
        win = self.__dict__.get('_grids_window')
        return win.orient(key) if win is not None else 0

    def _turn_comp_grid(self, key, orient):
        if key in self._comp_grids:
            self._comp_grids[key] = orient
            self._comp_grids_changed()

    def set_comp_grid_opacity(self, pct):
        self._comp_grid_opacity = max(10, min(100, int(pct)))
        self._comp_grids_changed()

    def set_comp_grid_width(self, px):
        """▦ The grid lines' thickness, 1..8 screen px."""
        self._comp_grid_width = max(1, min(8, int(px)))
        self._comp_grids_changed()

    def set_comp_grid_colour(self, colour):
        """▦ One colour for all the grid lines (*colour*), or None: each grid its own."""
        c = QColor(colour) if colour is not None else None
        self._comp_grid_colour = c if c is not None and c.isValid() else None
        self._comp_grids_changed()

    def _pick_comp_grid_colour(self):
        """Ova's colour picker for the grid lines, live as it moves."""
        popup = self.__dict__.get('_comp_grid_popup')
        if popup is None:
            popup = ColorPickerPopup(self)
            popup.set_title("Grid colour")
            popup.color_picked.connect(lambda c: self.set_comp_grid_colour(QColor(c)))
            self._comp_grid_popup = popup
        win = self.__dict__.get('_grids_window')
        anchor = getattr(win, '_colour_btn', None) if win is not None else None
        popup.set_anchor(anchor)
        popup.set_color(QColor(self._comp_grid_colour) if self._comp_grid_colour is not None
                        else QColor(255, 255, 255))
        popup.set_palette_colors(self._snapped_colors())
        popup.adjustSize()
        self._place_color_popup(popup, anchor, None)
        popup.show()
        popup.raise_()

    def clear_comp_grids(self):
        self._comp_grids.clear()
        self._comp_grids_changed()

    def set_comp_grids_shown(self, on):
        """▦ On / Off: the chosen grids shown or hidden - kept chosen either way.
        Off puts the palette away too, as ▦ does."""
        self._comp_grids_shown = bool(on)
        win = self.__dict__.get('_grids_window')
        if not on and win is not None and win.isVisible():
            win.hide()
            self._refresh_grid_view()       # (its ▦ handles go)
        self._comp_grids_changed()

    def _ensure_grids_window(self):
        win = self.__dict__.get('_grids_window')
        if win is None:
            from random_image_viewer.widgets.grids_window import GridsWindow
            win = self._grids_window = GridsWindow(self)
            win.grid_toggled.connect(self.set_comp_grid)
            win.orient_changed.connect(self._turn_comp_grid)
            win.opacity_changed.connect(self.set_comp_grid_opacity)
            win.width_changed.connect(self.set_comp_grid_width)
            win.colour_requested.connect(self._pick_comp_grid_colour)
            win.own_colours.connect(lambda: self.set_comp_grid_colour(None))
            win.clear_requested.connect(self.clear_comp_grids)
            win.shown_toggled.connect(self.set_comp_grids_shown)
            win.closed.connect(self._sync_grid_button)
            win.closed.connect(self._refresh_grid_view)     # (its ▦ handles go)
            win.set_state(self._comp_grids, self._comp_grid_opacity, self._comp_grids_shown,
                          width=self._comp_grid_width, colour=self._comp_grid_colour)
        return win

    def toggle_grid_overlay(self, _checked=None):
        """▦ clicked - an on / off switch (the user's ask, 2026-12-10):
        on: the grids chosen before shown again and the palette opened to
        pick them; off: the grids hidden (kept chosen for next time) and the
        palette put away. Its ✕ closes only the palette, the grids stay on.
        The first time ever, the rule of thirds is put on."""
        win = self._ensure_grids_window()
        if not self._grids_on():
            self._comp_grids_shown = True
            btn = getattr(self, 'grid_tool_btn', None)
            win.adjustSize()
            if btn is not None and not getattr(self, '_grids_window_placed', False):
                at = btn.mapToGlobal(btn.rect().bottomLeft())
                win.move(at.x() - win.width() // 2, at.y() + 6)
                self._grids_window_placed = True
            win.show()
            win.raise_()
            if not self._comp_grids and not self._settings.contains("comp_grids"):
                self.set_comp_grid('thirds', True)
            else:
                self._comp_grids_changed()
        else:
            self._comp_grids_shown = False
            win.hide()
            self._comp_grids_changed()
        self._sync_grid_button()
        self._refresh_grid_view()       # ▦ the vanishing points' handles come / go with it
