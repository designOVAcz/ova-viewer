"""Fills and shapes: gradients, stars, texture fills, polygons, the gradient's editing.

A part of the main window (RandomImageViewer inherits FillsMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import math
import random
import time

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QPainter, QColor, QPen, QTransform, QImage, QPolygonF, QBrush, QRadialGradient
from PySide6.QtCore import Qt, QTimer, QSize, QRect, QRectF, QPointF, QThread, QPoint
from random_image_viewer.image_utils import safe_load_pixmap
from random_image_viewer.drawing import brushes
from random_image_viewer.widgets.image_label import ImageLabel
from random_image_viewer import look


class FillsMixin:
    def toggle_fill_tool(self, mode, checked):
        """Arm one of the fill tools, or disarm it."""
        self._drop_grad_edit()
        buttons = {
            'lasso': getattr(self, 'lasso_fill_btn', None),
            'polygon': getattr(self, 'polygon_fill_btn', None),
            'polyline': getattr(self, 'polyline_btn', None),
            'rect': getattr(self, 'rect_fill_btn', None),
            'frame': getattr(self, 'frame_fill_btn', None),
            'ellipse': getattr(self, 'ellipse_fill_btn', None),
            'triangle': getattr(self, 'triangle_fill_btn', None),
            'gradient': getattr(self, 'gradient_fill_btn', None),
        }
        if checked:
            # A polygon still being placed belongs to the tool being left.
            self.cancel_fill()
            self.fill_mode = mode
            # Fill tools are mutually exclusive with each other and with every
            # other drawing tool.
            for key, btn in buttons.items():
                if key != mode and btn is not None and btn.isChecked():
                    btn.blockSignals(True)
                    btn.setChecked(False)
                    btn.blockSignals(False)
            self._deactivate_tools(keep='fill')
            if mode == 'polyline':
                self._show_guides_for_tool()
                self._recall_line_size('polyline')
            elif mode != 'gradient' and self._brush_mode_for_marks() is not None:
                self._recall_mode_size()        # the brush runs over it
            if mode in self._CLICK_SHAPES:
                self.status.showMessage(self._click_shape_hint(mode))
            elif mode == 'gradient':
                kind = self.brush_settings.get('gradient', 'linear')
                self.status.showMessage(
                    f"🌈 Gradient ({kind}): drag from where it starts to where it ends "
                    "- 🖌 Brush panel for radial / a second colour")
            elif mode == 'frame':
                self.status.showMessage(
                    "▣ Frame: click for one of the panel's size (its top-left corner there), "
                    "drag for any size "
                    "(Shift: the panel's shape) - ⊞ Fill the sheet in the panel")
            else:
                self.status.showMessage(
                    f"{mode.capitalize()} fill: drag to lay down a filled shape")
        elif self.fill_mode == mode:
            self.cancel_fill()
            self.fill_mode = None
        self._frame_window_sync()
        self._update_cursor_and_status()
        if checked and mode != 'gradient':
            self._mode_tool_hint()

    def _disable_fill_tools_silent(self):
        """Turn off any armed fill tool without emitting signals."""
        self.cancel_fill()
        self.fill_mode = None
        self._drop_grad_edit()
        for name in self._FILL_BUTTONS:
            btn = getattr(self, name, None)
            if btn is not None and btn.isChecked():
                btn.blockSignals(True)
                btn.setChecked(False)
                btn.blockSignals(False)
        self._frame_window_sync()

    def start_fill(self, x, y):
        """Begin dragging out a filled shape at image coords (x, y)."""
        if not self.fill_mode:
            return
        if self._grad_edit_press(x, y):
            return          # 🌈 a handle of the last gradient taken: it is moved, not a new one
        self._grad_edit = None
        self.current_fill = {'shape': self.fill_mode, 'anchor': (x, y),
                             'points': [(x, y)]}
        self.image_label.clear_fill_overlay()
        self._rebuild_fill_screen()
        self._fill_input_cache = self._fill_input_geometry()
        self._fill_input_sig = (self.current_image, self._fill_view_signature())

    def _pixel_exact(self, to_window, width, height):
        """*to_window* (a layer image -> the window), made exactly a pixel a
        pixel of the screen where it is within rounding of that - a layer
        image is made as fine as the screen at fit. The fitted view is a
        whole number of window pixels, so it was off by a pixel over the
        height: every row between two, a 1 px line two at half strength.
        Its middle stays put: under a pixel moved at the edges."""
        try:
            ratio = float(self.image_label.devicePixelRatioF()) or 1.0
        except Exception:
            return to_window
        t = to_window * QTransform.fromScale(ratio, ratio)
        linear = (t.m11(), t.m12(), t.m21(), t.m22())
        whole = [round(c) for c in linear]
        if (any(abs(c - n) > self._EXACT_WITHIN for c, n in zip(linear, whole))
                or abs(whole[0] * whole[3] - whole[1] * whole[2]) != 1):
            return to_window
        a, b, c, d = whole
        x, y = width / 2.0, height / 2.0
        at = t.map(QPointF(x, y))
        exact = QTransform(a, b, c, d, round(at.x() - a * x - c * y), round(at.y() - b * x - d * y))
        return exact * QTransform.fromScale(1.0 / ratio, 1.0 / ratio)

    def _pixmap_mark_mapper(self):
        """Map image coords to the displayed pixmap's coords, or None."""
        pixmap = self.image_label.pixmap()
        if (pixmap is None or pixmap.isNull()
                or not getattr(self, 'original_pixmap', None)):
            return None
        tx = self._compute_line_transform()
        if not tx:
            return None
        if (pixmap.width() == tx['zoomed_width']
                and pixmap.height() == tx['zoomed_height']):
            ox = oy = 0
        else:
            ox, oy = tx['draw_x'], tx['draw_y']
        return self._mark_display_mapper(
            self.original_pixmap.size(), tx['scale_x'], tx['scale_y'], ox, oy)

    def _fill_view_signature(self):
        """Everything the image -> screen mapping depends on."""
        lbl = self.image_label
        pm = lbl.pixmap()
        return (getattr(lbl, 'zoom_factor', 1.0),
                getattr(lbl, 'pan_offset_x', 0), getattr(lbl, 'pan_offset_y', 0),
                lbl.width(), lbl.height(),
                pm.width() if pm is not None else 0,
                pm.height() if pm is not None else 0,
                self.rotation_angle, self.flipped_h, self.flipped_v)

    def _fill_screen_mapper(self):
        """Return f(x, y) -> QPoint in image-label widget coords, or None."""
        mapper = self._pixmap_mark_mapper()
        if mapper is None:
            return None
        pixmap = self.image_label.pixmap()
        # The label centres a pixmap smaller than itself.
        pad_x = max(0, (self.image_label.width() - pixmap.width()) // 2)
        pad_y = max(0, (self.image_label.height() - pixmap.height()) // 2)

        def to_screen(x, y):
            dx, dy = mapper(x, y)
            return QPoint(dx + pad_x, dy + pad_y)

        return to_screen

    def _rebuild_fill_screen(self):
        """(Re)build the mapping and remap the whole outline with it."""
        self._fill_to_screen = self._fill_screen_mapper()
        self._fill_view_sig = self._fill_view_signature()
        fill, to_screen = self.current_fill, self._fill_to_screen
        if fill and to_screen is not None:
            self._fill_screen_pts = [to_screen(px, py) for px, py in fill['points']]
        else:
            self._fill_screen_pts = []

    def loaded_image_size(self):
        """The size marks are stored against, or None, without decoding if
        possible: display_image keeps the loaded pixmap in pixmap_cache, so
        normally no file is read at all."""
        # Video and GIF frames: the frame on screen, turned back upright.
        if self._video_playing or self.image_label.is_animation_active():
            frame = getattr(self, 'original_pixmap', None)
            if frame is None or frame.isNull():
                return None
            return frame.size().transposed() if self.rotation_angle in (90, 270) else frame.size()
        cache = getattr(self, 'pixmap_cache', None)
        base = cache.get(self.current_image) if cache is not None else None
        if base is None or base.isNull():
            base, error = safe_load_pixmap(self.current_image)
            if error or base.isNull():
                return None
        # ◧ Studio: marks live on the whole sheet (canvas + strip + picture),
        # so pointer mapping must use the sheet's size, not the picture's.
        if getattr(self, 'studio_mode', False):
            return QSize(self._studio_offset(base) + base.width(), base.height())
        return base.size()

    def _fill_input_geometry(self):
        """Geometry for label -> image mapping, without decoding if possible."""
        return self._build_display_geometry_cache()

    def map_fill_input(self, pos):
        """Label position -> image coords for a fill drag, with no disk I/O.

        The generic label->image helper re-decodes the image file on every
        call - 37-44 ms per mouse move on a real photo - which is why fills
        crawled on photos while the pencil, with its own cache, did not. This
        uses geometry built once per drag and rebuilt only when the image or
        the view changes. It deliberately leaves the on-screen outline alone:
        add_fill_point spots the same view change and remaps that itself.
        """
        sig = (self.current_image, self._fill_view_signature())
        if self._fill_input_cache is None or sig != self._fill_input_sig:
            self._fill_input_cache = self._fill_input_geometry()
            self._fill_input_sig = sig
        cache = self._fill_input_cache
        if cache is None:
            return None, None
        return self.image_label._map_pos_with_cache(pos, cache)

    def _mark_color(self):
        """The colour of the line or shape being made: the pen colour, or -
        with 'Jitter lines & shapes too' - one jittered by the brush's Hue /
        Sat / Value ±. Picked once and kept until the mark is done, so its
        preview shows the colour it gets (see _roll_mark_color)."""
        settings = self._jitter_settings()
        key = (self.line_color.rgba(), bool(settings.get('jitter_marks')), settings['hue_jitter'],
               settings['sat_jitter'], settings['val_jitter'])
        kept = getattr(self, '_next_mark_colour', None)
        if kept is None or kept[0] != key:
            # Jittered per stamp / streak / speck, the mark keeps the pen's
            # colour and varies around it as it is painted (_mark_jitter).
            colour = (brushes.jitter_color(self.line_color, settings)
                      if settings.get('jitter_marks') and self._mark_jitter() is None
                      else QColor(self.line_color))
            kept = self._next_mark_colour = (key, colour)
        return QColor(kept[1])

    def _roll_mark_color(self):
        """A mark was made: the next one gets a colour of its own."""
        self._next_mark_colour = None

    def _mark_jitter(self, angle=0.0, force=False):
        """For a new line or shape with 'Jitter lines & shapes too' and a
        Colour jitter mode other than once per stroke: how its colour varies
        as it is painted ({'mode', 'h', 's', 'v', 'seed', 'cell', 'angle'}),
        kept with the mark so later brush changes never restyle it. None:
        one colour (see _mark_color). *force*: whether or not that box is
        ticked (🖌 a shape filled through the brush's tip is the brush's)."""
        s = self._jitter_settings()
        mode = s.get('jitter_per_stamp')
        if not (s.get('jitter_marks') or force) or mode in (False, None, 0):
            return None
        if not (s['hue_jitter'] or s['sat_jitter'] or s['val_jitter']):
            return None
        mode = mode if mode in ('streaks', 'particles') else 'stamps'
        return {'mode': mode, 'h': s['hue_jitter'], 's': s['sat_jitter'], 'v': s['val_jitter'],
                'seed': random.getrandbits(31), 'angle': float(angle),
                # 'stamps': a block a line-width long; streaks: bands across it
                'cell': max(2.0, float(self.line_thickness)) if mode == 'stamps'
                else max(1.0, float(self.line_thickness) / 10.0) if mode == 'streaks' else 1.0}

    # -- 🌈 gradients ----------------------------------------------------
    #
    # A gradient is a fill (a shape, or the whole sheet for the gradient
    # tool) with 'gradient': {'type': 'linear' | 'radial', 'start', 'end'
    # (picture coords), 'to': '#rrggbb' or None (transparent), 'mid': 0..1
    # where the colours are half mixed (gradient_bias; missing = 0.5)}. Laid pixel by
    # pixel where it is drawn: the colours mixed in OKLab (gradient_lut), a
    # fine dither so a wide one shows no steps, cut to its shape.

    def _paint_gradient_fill(self, painter, fill, to_display, color, antialias=True):
        import numpy as np
        g = fill['gradient']
        pts = [(p.x(), p.y()) if isinstance(p, QPointF) else tuple(p[:2]) for p in fill['points']]
        to_dev = self._picture_to_display(to_display, 1000.0, 1000.0)
        full = to_dev * painter.worldTransform()
        device = painter.device()
        outline = full.map(QPolygonF([QPointF(x, y) for x, y in pts]))
        area = outline.boundingRect().toAlignedRect().adjusted(-1, -1, 1, 1).intersected(
            QRect(0, 0, device.width(), device.height()))
        if area.isEmpty():
            return
        inverse, ok = full.inverted()
        if not ok:
            return
        w, h = area.width(), area.height()
        # device -> picture is affine: x = m11 X + m21 Y + dx, y = m12 X + m22 Y + dy
        m11, m21, m12, m22 = inverse.m11(), inverse.m21(), inverse.m12(), inverse.m22()
        (sx, sy), (ex, ey) = g['start'][:2], g['end'][:2]
        n = 1024
        table = self._gradient_table(g, color, n)
        # dithered: a fraction of a step of noise (0..255/256) from a fixed
        # tile, tied to the device pixel - the same for a redraw of the same
        # place (no banding, no crawling) - then cut to whole steps
        tile = self._gradient_dither()
        is_radial = g.get('type') == 'radial'
        if is_radial:
            radius = max(1e-6, math.hypot(ex - sx, ey - sy))
            radial, linear = (m11, m21, inverse.dx() - sx, m12, m22, inverse.dy() - sy, (n - 1) / radius), None
        else:
            # t along it is affine in X, Y too: one pass, no picture coords
            dx, dy = ex - sx, ey - sy
            k = (n - 1) / max(1e-9, dx * dx + dy * dy)
            cx = (m11 * dx + m12 * dy) * k
            cy = (m21 * dx + m22 * dy) * k
            c0 = ((inverse.dx() - sx) * dx + (inverse.dy() - sy) * dy) * k
            radial, linear = None, (cx, cy, c0)
        # 🎮 its pixels on the graphics card (drawing/gpu_gradient): the whole
        # sheet's 18 million in one pass and one read back - in numpy ~0.6 s
        # at every release of the mouse. numpy below where the card cannot.
        image = None
        # (into a layer 16 bits a channel: the gradient as deep - between the
        # table's steps, nothing dithered, nothing cut to whole steps)
        device = painter.device()
        deep = isinstance(device, QImage) and device.format() == QImage.Format_RGBA64_Premultiplied
        if w * h >= 65536 and QThread.currentThread() is QApplication.instance().thread():
            from random_image_viewer.drawing import gpu_gradient
            if gpu_gradient.available():
                try:
                    image = gpu_gradient.fill(w, h, (area.x(), area.y()), table, tile, linear=linear,
                                              radial=radial, deep=deep)
                except Exception as e:
                    gpu_gradient.failed(e)
        if image is None and deep:
            X = (np.arange(w, dtype=np.float32) + area.x() + 0.5)[None, :]
            Y = (np.arange(h, dtype=np.float32) + area.y() + 0.5)[:, None]
            if is_radial:
                t = np.hypot(m11 * X + (m21 * Y + radial[2]), m12 * X + (m22 * Y + radial[5])) * radial[6]
            else:
                t = (cx * X + c0) + cy * Y
            np.clip(t, 0, n - 1, out=t)
            i0 = t.astype(np.int32)
            frac = (t - i0)[..., None]
            lo = np.take(table, i0, axis=0).astype(np.float32)
            hi = np.take(table, np.minimum(i0 + 1, n - 1), axis=0).astype(np.float32)
            vals = np.clip((lo + (hi - lo) * frac) * np.float32(65535.0 / 65280.0), 0, 65535)
            vals[:, :, :3] = np.minimum(vals[:, :, :3], vals[:, :, 3:4])       # premultiplied: colour <= alpha
            q16 = np.ascontiguousarray((vals + 0.5).astype(np.uint16)[:, :, [2, 1, 0, 3]])    # (B G R A -> R G B A)
            image = QImage(q16.data, w, h, w * 8, QImage.Format_RGBA64_Premultiplied).copy()
        if image is None:
            X = (np.arange(w, dtype=np.float32) + area.x() + 0.5)[None, :]
            Y = (np.arange(h, dtype=np.float32) + area.y() + 0.5)[:, None]
            if is_radial:
                px = m11 * X + (m21 * Y + radial[2])
                py = m12 * X + (m22 * Y + radial[5])
                t = np.hypot(px, py)
                t *= radial[6]
            else:
                t = (cx * X + c0) + cy * Y
            t += 0.5
            np.clip(t, 0, n - 1, out=t)
            idx = t.astype(np.int32)                        # (h, w): the step along it
            vals = np.take(table, idx, axis=0)              # (h, w, 4)
            T = tile.shape[0]
            ox, oy = area.x() % T, area.y() % T
            vals += np.tile(tile, ((h + oy) // T + 1, (w + ox) // T + 1, 1))[oy:oy + h, ox:ox + w]
            vals >>= 8
            q = vals.astype(np.uint8)
            np.minimum(q[:, :, :3], q[:, :, 3:4], out=q[:, :, :3])     # premultiplied: colour <= alpha
            image = QImage(q.data, w, h, w * 4, QImage.Format_ARGB32_Premultiplied).copy()
        # cut to its shape (edges smoothed) - unless the shape is a rectangle
        # square to the device that holds all of the area (the gradient tool's
        # own: the whole sheet): nothing to cut, and the mask was 18 million
        # pixels cleared, drawn and multiplied in
        box = outline.boundingRect()
        whole = (outline.size() in (4, 5)
                 and all(min(abs(pt.x() - box.left()), abs(pt.x() - box.right())) < 1e-6
                         and min(abs(pt.y() - box.top()), abs(pt.y() - box.bottom())) < 1e-6 for pt in outline)
                 and len({(round(pt.x(), 3), round(pt.y(), 3)) for pt in outline}) == 4
                 and box.contains(QRectF(area)))
        if not whole:
            mask = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
            mask.fill(Qt.transparent)
            mp = QPainter(mask)
            mp.setRenderHint(QPainter.Antialiasing, antialias)
            mp.setPen(Qt.NoPen)
            mp.setBrush(QColor(0, 0, 0))
            mp.drawPolygon(outline.translated(-area.x(), -area.y()))
            mp.end()
            ip = QPainter(image)
            ip.setCompositionMode(QPainter.CompositionMode_DestinationIn)
            ip.drawImage(0, 0, mask)
            ip.end()
        painter.save()
        painter.resetTransform()
        painter.drawImage(area.topLeft(), image)
        painter.restore()

    def _gradient_table(self, g, color, n=1024):
        """🌈 (n, 4) B G R A premultiplied, in 1/256ths of a step: the colours
        of gradient *g* from its start to its end."""
        import numpy as np
        # Everything else is a table of n steps: the Middle slider's bend,
        # the colours mixed in OKLab, the fade - premultiplied, B G R A as
        # the image keeps them, 0..255.
        u = brushes.gradient_bias(np.linspace(0.0, 1.0, n), g.get('mid', 0.5))
        alpha0 = color.alphaF()
        rgb0 = (color.redF(), color.greenF(), color.blueF())
        to = g.get('to')
        if to:
            end = QColor(to)
            key = (rgb0, end.rgb())
            lut = self.__dict__.get('_gradient_lut')
            if lut is None or lut[0] != key:
                lut = self._gradient_lut = (key, brushes.gradient_lut(
                    rgb0, (end.redF(), end.greenF(), end.blueF()), n).astype(np.float32))
            rgb = lut[1][np.minimum((u * (n - 1) + 0.5).astype(np.int32), n - 1)]
            a = np.full(n, alpha0)
        else:
            rgb = np.broadcast_to(np.array(rgb0), (n, 3))
            a = (1.0 - u) * alpha0                   # pen colour -> transparent
        table = np.empty((n, 4), np.float64)
        table[:, 0] = rgb[:, 2] * a
        table[:, 1] = rgb[:, 1] * a
        table[:, 2] = rgb[:, 0] * a
        table[:, 3] = a
        # in 1/256ths of an 8-bit step (integers: half the work of floats)
        table = np.clip(np.round(table * (255.0 * 256.0)), 0, 255 * 256).astype(np.uint16)
        return table

    def _gradient_dither(self):
        import numpy as np
        tile = self.__dict__.get('_gradient_noise')
        if tile is None:
            tile = self._gradient_noise = np.random.default_rng(0x5EED).integers(
                0, 256, (128, 128, 4), dtype=np.uint16)
        return tile

    def _line_gets_stars(self):
        """True when a new line / polyline paints stars."""
        return bool(self.brush_settings.get('line_stars')) and self._brush_mode_for_marks() is None

    def _stars_for_line(self, record):
        """*record*, a line or polyline just made, turned into a band of
        stars as wide as the size: always paint, never a guide."""
        colour = QColor(self.line_color)
        colour.setAlpha(getattr(self, 'line_transparency', 255))
        stars = self._stars_of(QColor(self.line_color))
        band = record['thickness'] / self._view_scale()
        length = self._path_lengths(self._line_points(record))[-1]
        wide = max(band, self._STAR_BAND_THIN * stars['speck'])
        count = stars['density'] * self._STAR_BAND_DENSE * length * wide / 1e6
        stars.update(band=band, count=max(1, int(min(self._STARS_MAX, count))))
        record.update(color=colour, stars=stars, guide=False, pic_width=band + 12.0 * stars['speck'])
        record.pop('jitter', None)
        record.pop('gradient', None)

    @staticmethod
    def _stars_along(rng, pts, band, n):
        """(x, y, middle) of *n* stars along *pts*: *middle* 1 on the line,
        0 at the band's rim."""
        import numpy as np
        corners = np.asarray(pts, np.float64)
        steps = np.diff(corners, axis=0)
        lengths = np.hypot(steps[:, 0], steps[:, 1])
        kept = lengths > 1e-9
        if not kept.any():
            zero = np.zeros(n, np.float32)
            return zero + float(corners[0, 0]), zero + float(corners[0, 1]), zero
        starts, steps, lengths = corners[:-1][kept], steps[kept], lengths[kept]
        ends = np.cumsum(lengths) / lengths.sum()
        share = rng.random(n)
        piece = np.minimum(np.searchsorted(ends, share, side='right'), len(lengths) - 1)
        begun = np.concatenate(([0.0], ends[:-1]))[piece]
        t = (share - begun) / np.maximum(ends[piece] - begun, 1e-12)
        unit = steps[piece] / lengths[piece][:, None]
        off = rng.standard_normal((n, 2)) * 0.43        # (half the band: 1)
        far = np.hypot(off[:, 0], off[:, 1])
        out = far > 1.0                     # past the rim: put somewhere back inside
        off[out] *= (rng.random(int(out.sum())) / far[out])[:, None]
        half = band / 2.0
        x = starts[piece, 0] + steps[piece, 0] * t + (off[:, 0] * unit[:, 0] - off[:, 1] * unit[:, 1]) * half
        y = starts[piece, 1] + steps[piece, 1] * t + (off[:, 0] * unit[:, 1] + off[:, 1] * unit[:, 0]) * half
        middle = 1.0 - np.minimum(np.hypot(off[:, 0], off[:, 1]), 1.0)
        return x.astype(np.float32), y.astype(np.float32), middle.astype(np.float32)

    def _line_shows_band(self):
        """A line being placed shows as a see-through band: where the stars
        will go, or where the brush will run."""
        return self._brush_mode_for_marks() is not None or self._line_gets_stars()

    def _star_band_colour(self):
        """The see-through band shown while a star or brush-mode line is placed."""
        if self._brush_mode_for_marks() is not None:
            return QColor(255, 255, 255, 38)    # (no colour is laid: not the pen's, and dashed)
        colour = QColor(self.line_color)
        colour.setAlpha(min(55, getattr(self, 'line_transparency', 255)))
        return colour

    @staticmethod
    def _is_line_mark(mark):
        return 'points' not in mark or mark.get('shape') == 'polyline'

    @staticmethod
    def _line_points(mark):
        """A line's corners as (x, y), a closed one back to its first."""
        points = mark['points'] if 'points' in mark else (mark['start'], mark['end'])
        pts = [(float(p.x()), float(p.y())) if isinstance(p, QPointF)
               else (float(p[0]), float(p[1])) for p in points]
        if mark.get('closed') and len(pts) > 2:
            pts.append(pts[0])
        return pts

    @staticmethod
    def _path_lengths(pts):
        """The length of the way to each of *pts*, the last the whole."""
        out = [0.0]
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            out.append(out[-1] + math.hypot(x1 - x0, y1 - y0))
        return out

    @staticmethod
    def _path_span(g, closed):
        """How far, and which way, a path gradient runs from 'a' (shares)."""
        span = g['b'] - g['a']
        if closed:
            span %= 1.0
            if span > 0.5:
                span -= 1.0
        return span

    def _path_point(self, pts, share, closed=False):
        """The point *share* (0..1) of the way along *pts*."""
        at = self._path_lengths(pts)
        share = share % 1.0 if closed else min(1.0, max(0.0, share))
        want = share * at[-1]
        for i in range(1, len(pts)):
            if at[i] >= want and at[i] > at[i - 1]:
                u = (want - at[i - 1]) / (at[i] - at[i - 1])
                (x0, y0), (x1, y1) = pts[i - 1], pts[i]
                return x0 + (x1 - x0) * u, y0 + (y1 - y0) * u
        return pts[-1]

    def _path_share(self, pts, x, y):
        """How far along *pts* (0..1) the point of it nearest (x, y) is."""
        at = self._path_lengths(pts)
        best = (float('inf'), 0.0)
        for i, ((x0, y0), (x1, y1)) in enumerate(zip(pts, pts[1:])):
            dx, dy = x1 - x0, y1 - y0
            length = math.hypot(dx, dy)
            if length < 1e-9:
                continue
            u = min(1.0, max(0.0, ((x - x0) * dx + (y - y0) * dy) / (length * length)))
            best = min(best, (math.hypot(x0 + u * dx - x, y0 + u * dy - y), at[i] + u * length))
        return best[1] / max(1e-9, at[-1])

    def _line_gets_gradient(self):
        """True when a new line / polyline takes the gradient."""
        return bool(self.brush_settings.get('line_gradient')) and self._brush_mode_for_marks() is None

    def _line_gradient(self, points, closed=False):
        """The 'gradient' a new line through *points* gets."""
        pts = self._line_points({'points': points, 'closed': closed})
        g = self._gradient_of('polyline', pts)
        if g['type'] == 'radial':
            return g                        # from its middle out, as a shape's
        if len(pts) == 2:
            g['start'], g['end'] = pts      # straight: just from end to end
            return g
        a, b = 0.0, 0.5 if closed else 1.0
        g.update(type='path', a=a, b=b, start=self._path_point(pts, a, closed),
                 end=self._path_point(pts, b, closed))
        return g

    def _paint_gradient_line(self, painter, mark, to_display, width, antialias=True):
        """🌈 *mark* (a free line or polyline with a gradient), *width* wide."""
        import numpy as np
        g, color = mark['gradient'], QColor(mark.get('color') or self.line_color)
        pts = self._line_points(mark)
        if len(pts) < 2:
            return
        free = 'points' not in mark             # (square ends, as a plain one)
        closed = bool(mark.get('closed')) and len(pts) > 3
        # (whole-pixel mappers: far apart points pin the mapping down finely)
        to_dev = self._picture_to_display(to_display, 100000.0, 100000.0)
        ratio = self._pixel_ratio(painter)
        world = painter.worldTransform() * QTransform.fromScale(ratio, ratio)      # -> real pixels
        full = to_dev * world
        inverse, ok = full.inverted()
        if not ok:
            return
        half = width * math.sqrt(abs(world.determinant())) / 2.0
        reach = half * (1.5 if free else 1.0) + 3.0
        shown = self._hairline_points(painter, [to_display(x, y) for x, y in pts], width)
        dev = [world.map(p) for p in shown]
        boxes = [(min(p.x(), q.x()) - reach, min(p.y(), q.y()) - reach,
                  max(p.x(), q.x()) + reach, max(p.y(), q.y()) + reach) for p, q in zip(dev, dev[1:])]
        device = painter.device()
        x0 = max(0, math.floor(min(b[0] for b in boxes)))
        y0 = max(0, math.floor(min(b[1] for b in boxes)))
        x1 = min(math.ceil(device.width() * ratio), math.ceil(max(b[2] for b in boxes)))
        y1 = min(math.ceil(device.height() * ratio), math.ceil(max(b[3] for b in boxes)))
        if x0 >= x1 or y0 >= y1:
            return
        n = 1024
        table = self._gradient_table(g, color, n)
        noise = self._gradient_dither()
        N = noise.shape[0]
        kind = g.get('type')
        (sx, sy), (ex, ey) = g['start'][:2], g['end'][:2]
        at = self._path_lengths(pts)
        total = max(1e-9, at[-1])
        if kind == 'path':
            span = self._path_span(g, closed)
            span = span if abs(span) > 1e-6 else 1e-6
        near = reach / max(1e-9, math.sqrt(abs(full.determinant())))       # in picture px
        pen = QPen(QColor(0, 0, 0), width, Qt.SolidLine,
                   Qt.SquareCap if free else Qt.RoundCap, Qt.BevelJoin if free else Qt.RoundJoin)
        step = self._GRADIENT_TILE
        painter.save()
        painter.resetTransform()
        for top in range(y0, y1, step):
            for left in range(x0, x1, step):
                w, h = min(step, x1 - left), min(step, y1 - top)
                here = [i for i, b in enumerate(boxes)
                        if b[0] < left + w and b[2] > left and b[1] < top + h and b[3] > top]
                if not here:
                    continue
                tile = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
                tile.fill(Qt.transparent)
                tp = QPainter(tile)
                tp.setRenderHint(QPainter.Antialiasing, antialias)
                tp.setWorldTransform(world * QTransform.fromTranslate(-left, -top))
                tp.setPen(pen)
                tp.setBrush(Qt.NoBrush)
                if free:
                    tp.drawLine(shown[0], shown[1])
                elif closed:
                    tp.drawPolygon(QPolygonF(shown[:-1]))
                else:
                    tp.drawPolyline(QPolygonF(shown))
                tp.end()
                data = np.frombuffer(tile.constBits(), np.uint8, count=w * h * 4).reshape(h, w, 4).copy()
                ys, xs = np.nonzero(data[..., 3])
                if not len(xs):
                    continue
                X, Y = xs + left + 0.5, ys + top + 0.5
                px = (inverse.m11() * X + inverse.m21() * Y + inverse.dx()).astype(np.float32)
                py = (inverse.m12() * X + inverse.m22() * Y + inverse.dy()).astype(np.float32)
                if kind == 'radial':
                    t = np.hypot(px - sx, py - sy) / max(1e-6, math.hypot(ex - sx, ey - sy))
                elif kind == 'path':
                    # Each piece of the line says how far along it a pixel is,
                    # weighed by how near it runs: one piece on the straight,
                    # shared at a bend (the nearest alone left a seam there).
                    t = np.zeros(len(xs), np.float32)
                    weight = np.full(len(xs), 1e-12, np.float32)
                    for i in here:
                        (ax, ay), (bx, by) = pts[i], pts[i + 1]
                        dx, dy = bx - ax, by - ay
                        length2 = dx * dx + dy * dy
                        if length2 < 1e-12:
                            continue
                        u = np.clip(((px - ax) * dx + (py - ay) * dy) / length2, 0.0, 1.0)
                        d = np.hypot(px - ax - u * dx, py - ay - u * dy)
                        share = (at[i] + u * (at[i + 1] - at[i])) / total - g['a']
                        if closed:
                            share %= 1.0
                            share = np.minimum(share, 1.0 - share) / abs(span)
                        else:
                            share /= span
                        # (a hair over 0: a pixel just past the reach still gets a colour)
                        w_i = np.maximum(1.0 - d / near, 1e-3) ** 4
                        t += w_i * np.clip(share, 0.0, 1.0)
                        weight += w_i
                    t /= weight
                else:
                    dx, dy = ex - sx, ey - sy
                    t = ((px - sx) * dx + (py - sy) * dy) / max(1e-9, dx * dx + dy * dy)
                idx = (np.clip(t, 0.0, 1.0) * (n - 1) + 0.5).astype(np.intp)
                vals = (table[idx] + noise[(ys + top) % N, (xs + left) % N]) >> 8
                cover = data[ys, xs, 3].astype(np.uint16)[:, None]
                ink = ((vals * cover + 127) // 255).astype(np.uint8)
                np.minimum(ink[:, :3], ink[:, 3:4], out=ink[:, :3])
                data[ys, xs] = ink
                piece = QImage(data.data, w, h, w * 4, QImage.Format_ARGB32_Premultiplied).copy()
                piece.setDevicePixelRatio(ratio)
                painter.drawImage(QPointF(left / ratio, top / ratio), piece)
        painter.restore()

    def _line_preview(self, colour, width, closed=False, free=False):
        """🌈 f(painter, points): a gradient line being placed, as it will be
        (points and width in the painter's own pixels; *free*: a straight
        line, its ends square as it is laid)."""
        def paint(painter, points):
            pts = [(p.x(), p.y()) if hasattr(p, 'x') else tuple(p) for p in points]
            if len(pts) < 2 or self._path_lengths(pts)[-1] < 1.0:
                return
            mark = {'points': pts, 'closed': closed, 'color': colour,
                    'gradient': self._line_gradient(pts, closed)}
            if free:
                del mark['points']
                mark['start'], mark['end'] = pts
            self._paint_gradient_line(painter, mark, lambda x, y: (x, y), width)
        return paint

    def _fill_gets_stars(self, shape):
        """True when a fill of *shape* is a starfield (✨ 'Shapes fill with
        stars'; not a polyline, not the gradient tool, the brush in Paint)."""
        return (shape not in ('polyline', 'gradient', 'frame') and bool(self.brush_settings.get('shape_stars'))
                and self._brush_mode_for_marks() is None)

    def _fill_texture_tip(self, shape):
        """🖌 'Shapes fill with the brush texture': the tip (its path, as
        brushes.load_texture takes it) a new fill of *shape* goes through,
        or None - not a polyline, the gradient tool, stars, nor the brush in
        another mode than Paint; the round pen has no tip."""
        if (shape in ('polyline', 'gradient') or not self.brush_settings.get('shape_texture')
                or self._fill_gets_stars(shape) or self._brush_mode_for_marks() is not None):
            return None
        tip = self._brush_texture()
        return getattr(tip, 'path', None) if tip is not None else None

    def _fill_tip_mask(self, path, tip):
        """The tip as a fill's mask: its own grain, but at full strength - a
        tip is often faint (a stamp builds up over many dabs), and laid once
        it left a shape all but empty. Its alpha scaled so the strongest 1 %
        is opaque. Kept per tip."""
        import numpy as np
        kept = self.__dict__.setdefault('_fill_tip_masks', {})
        mask = kept.get(path)
        if mask is not None:
            return mask
        src = tip._levels[0].convertToFormat(QImage.Format_ARGB32_Premultiplied)
        w, h = src.width(), src.height()
        a = np.frombuffer(src.constBits(), np.uint8, count=src.sizeInBytes()).reshape(
            h, src.bytesPerLine())[:, :w * 4].reshape(h, w, 4)[..., 3].astype(np.float32)
        nz = a[a > 0]
        if len(nz):
            # a curve, not one gain: the strongest 1 % opaque and the tip's
            # middle at half - a faint wash with a few bright specks (alpha
            # ~4 with specks at 166) came out all but empty when only scaled
            top = max(1.0, float(np.percentile(nz, 99)))
            mid = max(1.0, float(np.percentile(nz, 50)))
            ratio = min(0.95, mid / top)
            g = max(0.2, min(1.0, math.log(0.5) / math.log(ratio))) if ratio > 0 else 1.0
            alpha = (np.clip(a / top, 0, 1) ** g * 255.0).astype(np.uint8)
        else:
            alpha = a.astype(np.uint8)
        out = np.empty((h, w, 4), np.uint8)
        out[..., :3] = alpha[..., None]         # premultiplied white
        out[..., 3] = alpha
        mask = QImage(out.data, w, h, w * 4, QImage.Format_ARGB32_Premultiplied).copy()
        if len(kept) > 16:
            kept.clear()
        kept[path] = mask
        return mask

    def _paint_texture_fill(self, painter, fill, to_display, antialias=True):
        """🖌 A fill seen through its brush tip: the fill as it would be
        (colour, gradient, jitter) laid into a buffer over the shape, then
        kept only where the tip - stretched to cover the shape's box, its
        aspect kept - has paint; cut to the shape as the fill is. False when
        the tip cannot be read (then the fill is painted plain)."""
        tip = brushes.load_texture(fill.get('fill_tip'))
        if tip is None or not tip._levels:
            return False
        pts = [to_display(*tuple(p[:2])) if not isinstance(p, QPointF) else to_display(p.x(), p.y())
               for p in fill['points']]
        poly = QPolygonF([QPointF(*p) if not isinstance(p, QPointF) else p for p in pts])
        box = poly.boundingRect()
        if box.width() < 1 or box.height() < 1:
            return True
        k = math.sqrt(abs(painter.worldTransform().determinant())) or 1.0     # device px per unit
        k = min(k, 8000.0 / max(box.width(), box.height()))
        w, h = max(1, math.ceil(box.width() * k)), max(1, math.ceil(box.height() * k))
        buf = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
        buf.fill(Qt.transparent)
        bp = QPainter(buf)
        bp.scale(k, k)
        bp.translate(-box.x(), -box.y())
        self._paint_one_fill(bp, {key: v for key, v in fill.items() if key != 'fill_tip'},
                             to_display, antialias)
        # the tip over it: covering the box, its own aspect kept, centred
        mask = self._fill_tip_mask(fill.get('fill_tip'), tip)
        mw, mh = mask.width(), mask.height()
        cover = max(box.width() / max(1, mw), box.height() / max(1, mh))
        tw, th = mw * cover, mh * cover
        bp.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        bp.setRenderHint(QPainter.SmoothPixmapTransform, True)
        bp.drawImage(QRectF(box.center().x() - tw / 2, box.center().y() - th / 2, tw, th), mask)
        bp.end()
        painter.save()
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.drawImage(box, buf)
        painter.restore()
        return True

    def _stars_of(self, colour):
        """The 'stars' a new starfield fill gets, from the brush settings."""
        s = self.brush_settings
        amount = max(1, min(100, int(s.get('stars_amount', 40))))
        size_px = max(1.0, float(s.get('stars_size', 1)))
        try:
            real = self._view_scale() * self.image_label.devicePixelRatioF()   # real screen px per picture px
        except Exception:
            real = 1.0
        # colours: the pen's, spread by the brush's Hue / Sat / Value ±
        palette = [colour.rgb() & 0xFFFFFF]
        if s.get('jitter_on', True) and (s.get('hue_jitter') or s.get('sat_jitter') or s.get('val_jitter')):
            palette = [brushes.jitter_color(colour, s).rgb() & 0xFFFFFF for _ in range(24)]
        return {'seed': random.randrange(1 << 31), 'density': 20.0 * amount * amount, 'look': 2,
                'speck': size_px / max(1e-6, real), 'big': self._STARS_BIG, 'palette': palette}

    def _paint_star_fill(self, painter, fill, to_display, color):
        import numpy as np
        stars = fill['stars']
        band = float(stars.get('band') or 0.0)      # along a line, this wide (see _stars_along)
        pts = (self._line_points(fill) if band else
               [(p.x(), p.y()) if isinstance(p, QPointF) else tuple(p[:2]) for p in fill['points']])
        to_dev = self._picture_to_display(to_display, 1000.0, 1000.0)
        full = to_dev * painter.worldTransform()
        device = painter.device()
        outline = full.map(QPolygonF([QPointF(x, y) for x, y in pts]))
        margin, over = 6, 4
        if band:
            per = math.sqrt(abs(full.determinant()))
            over = math.ceil(6.0 * stars['speck'] * per) + 4
            margin = math.ceil(band / 2.0 * per) + over
        area = outline.boundingRect().toAlignedRect().adjusted(-margin, -margin, margin, margin).intersected(
            QRect(0, 0, device.width(), device.height()))
        if area.isEmpty():
            return
        # every star of the shape, in picture coords (the same set each time:
        # the seed), then only those that land in what is drawn now
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        x0, y0 = min(xs), min(ys)
        bw, bh = max(xs) - x0, max(ys) - y0
        n = int(min(self._STARS_MAX, stars['count'] if band else stars['density'] * bw * bh / 1e6))
        if n <= 0:
            return
        rng = np.random.default_rng(int(stars['seed']))
        if band:
            px, py, middle = self._stars_along(rng, pts, band, n)
        else:
            px = x0 + rng.random(n, dtype=np.float32) * bw
            py = y0 + rng.random(n, dtype=np.float32) * bh
        u_size = rng.random(n, dtype=np.float32)
        u_lum = rng.random(n, dtype=np.float32)
        palette = np.array(stars.get('palette') or [color.rgb() & 0xFFFFFF], np.uint32)
        pick = rng.integers(0, len(palette), n)
        X = full.m11() * px + full.m21() * py + full.dx()
        Y = full.m12() * px + full.m22() * py + full.dy()
        scale = math.sqrt(abs(full.determinant())) or 1.0
        big = stars.get('big', self._STARS_BIG)
        near = np.zeros(n, bool)
        if stars.get('look', 1) >= 2:
            rare_from = 1.0 - self._STARS_RARE
            medium_from = rare_from - self._STARS_MEDIUM
            medium = (u_size >= medium_from) & (u_size < rare_from)
            rare = u_size >= rare_from
            times = np.ones(n, np.float32)
            v = (u_size[medium] - medium_from) / self._STARS_MEDIUM
            times[medium] = 2.6 + 0.8 * v ** 3              # the bigger the fewer
            v = (u_size[rare] - rare_from) / self._STARS_RARE
            times[rare] = 0.8 * big + 0.3 * big * v ** 3
            width = stars['speck'] * scale * times
            # depth: most far and faint, few near and bright; a bigger one is
            # seen, but may as well be a dimmer, farther one
            bright = 0.16 + 0.84 * u_lum ** 2.6
            bright[medium] = 0.35 + 0.65 * u_lum[medium] ** 1.5
            bright[rare] = 0.65 + 0.35 * u_lum[rare]
            lum = color.alphaF() * bright
            near = (u_lum >= self._STARS_NEAR) & ~medium & ~rare
        else:
            # widths: almost all the smallest; ~3 % grow, up to `big` times it
            grow = np.clip((u_size - 0.97) / 0.03, 0.0, 1.0) ** 2
            width = stars['speck'] * scale * (1.0 + (big - 1.0) * grow)
            # brightness: many faint, few bright - the bigger the brighter
            lum = color.alphaF() * np.clip(0.18 + 0.82 * u_lum ** 2.2 + 0.5 * grow, 0.0, 1.0)
        if band:
            lum = lum * (0.6 + 0.4 * middle)        # brightest along the middle of the band
        inside = ((X >= area.x() - over) & (X < area.right() + over)
                  & (Y >= area.y() - over) & (Y < area.bottom() + over))
        X, Y, width, lum, pick = X[inside], Y[inside], width[inside], lum[inside], pick[inside]
        near = near[inside]
        W, H = area.width(), area.height()
        rgb = palette[pick]
        cols = ((rgb & 0xFF).astype(np.float32) / 255.0,             # B G R
                ((rgb >> 8) & 0xFF).astype(np.float32) / 255.0,
                ((rgb >> 16) & 0xFF).astype(np.float32) / 255.0)
        # Every star splatted with numpy (no QPainter call per star): its
        # light on the pixels round it, as a disc's coverage - under 2 px
        # the 4 pixels round its centre (bilinear), bigger ones a small
        # window of soft-edged disc. All gathered with bincount.
        idx_all, wgt_all, col_idx = [], [], []
        small = width < 2.0
        if small.any():
            sel = np.flatnonzero(small)
            sx, sy = X[sel] - area.x() - 0.5, Y[sel] - area.y() - 0.5
            pin = near[sel]                 # a near one whole on one pixel, sharp; far ones soft
            sx[pin], sy[pin] = np.rint(sx[pin]), np.rint(sy[pin])
            ix, iy = np.floor(sx).astype(np.int64), np.floor(sy).astype(np.int64)
            fx, fy = sx - ix, sy - iy
            a = lum[sel] * np.minimum(1.0, width[sel] ** 2)     # a 1 px speck: full strength
            for dx, dy, wgt in ((0, 0, (1 - fx) * (1 - fy)), (1, 0, fx * (1 - fy)),
                                (0, 1, (1 - fx) * fy), (1, 1, fx * fy)):
                jx, jy = ix + dx, iy + dy
                ok = (jx >= 0) & (jx < W) & (jy >= 0) & (jy < H)
                idx_all.append(jy[ok] * W + jx[ok])
                wgt_all.append((a * wgt)[ok])
                col_idx.append(sel[ok])
        if (~small).any():
            sel = np.flatnonzero(~small)
            rad = width[sel] / 2.0
            reach = int(math.ceil(float(rad.max()))) + 1
            cx, cy = X[sel] - area.x(), Y[sel] - area.y()
            bx, by = np.floor(cx).astype(np.int64), np.floor(cy).astype(np.int64)
            for oy in range(-reach, reach + 1):
                for ox in range(-reach, reach + 1):
                    jx, jy = bx + ox, by + oy
                    d = np.hypot(jx + 0.5 - cx, jy + 0.5 - cy)
                    cover = np.clip(rad + 0.5 - d, 0.0, 1.0) * np.clip(1.25 - d / np.maximum(rad, 1e-6), 0.0, 1.0)
                    ok = (cover > 0) & (jx >= 0) & (jx < W) & (jy >= 0) & (jy < H)
                    if ok.any():
                        idx_all.append(jy[ok] * W + jx[ok])
                        wgt_all.append((lum[sel] * cover)[ok])
                        col_idx.append(sel[ok])
        if not idx_all:
            return
        idx = np.concatenate(idx_all)
        wgt = np.concatenate(wgt_all)
        who = np.concatenate(col_idx)
        # Only the pixels a star touched are worked out (a few hundred
        # thousand of a 7.8 MP canvas): the whole image in floats, four
        # channels, took most of a second.
        hit, where = np.unique(idx, return_inverse=True)        # the pixels touched, compacted
        a_sum = np.bincount(where, weights=wgt, minlength=len(hit))
        a = np.minimum(a_sum, 1.0)
        k = a / np.maximum(a_sum, 1e-9)                         # piled past full: brought back to it
        px4 = np.empty((len(hit), 4), np.float64)
        for ch in range(3):
            px4[:, ch] = np.bincount(where, weights=wgt * cols[ch][who], minlength=len(hit)) * k
        px4[:, 3] = a
        px4 = np.clip(px4 * 255.0 + 0.5, 0, 255).astype(np.uint8)
        np.minimum(px4[:, :3], px4[:, 3:4], out=px4[:, :3])     # premultiplied: colour <= alpha
        image = QImage(W, H, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        view = np.frombuffer(image.bits(), np.uint8).reshape(H, image.bytesPerLine() // 4, 4)
        flat = view[:, :W].reshape(-1, 4) if image.bytesPerLine() == W * 4 else None
        if flat is not None:
            flat[hit] = px4                         # straight into the image (no 31 MB copy)
        else:
            view[hit // W, hit % W] = px4
        # a rectangle (unturned) holds exactly its stars: nothing to cut
        b = outline.boundingRect()
        poly_area = abs(sum(outline[i].x() * outline[(i + 1) % len(outline)].y()
                            - outline[(i + 1) % len(outline)].x() * outline[i].y()
                            for i in range(len(outline)))) / 2.0
        if band or (len(outline) == 4 and poly_area >= 0.999 * b.width() * b.height()):
            painter.save()
            painter.resetTransform()
            painter.drawImage(area.topLeft(), image)
            painter.restore()
            return
        # cut to the shape (edges smoothed)
        mask = QImage(W, H, QImage.Format_ARGB32_Premultiplied)
        mask.fill(Qt.transparent)
        mp = QPainter(mask)
        mp.setRenderHint(QPainter.Antialiasing, True)
        mp.setPen(Qt.NoPen)
        mp.setBrush(QColor(0, 0, 0))
        mp.drawPolygon(outline.translated(-area.x(), -area.y()))
        mp.end()
        ip = QPainter(image)
        ip.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        ip.drawImage(0, 0, mask)
        ip.end()
        painter.save()
        painter.resetTransform()
        painter.drawImage(area.topLeft(), image)
        painter.restore()

    def _gradient_of(self, shape, points, anchor=None, last=None):
        """The 'gradient' a new fill gets ({'type', 'start', 'end', 'to'}):
        the gradient tool's drag, or for a shape - linear along the way it
        was dragged (a rectangle, ellipse, triangle) or its longer way
        (lasso, polygon); radial from its middle out to its farthest point."""
        s = self.brush_settings
        kind = 'radial' if s.get('gradient') == 'radial' else 'linear'
        to = s.get('gradient_to') or None
        pts = [(float(p[0]), float(p[1])) for p in points]
        if shape == 'gradient' and anchor is not None and last is not None:
            start, end = tuple(anchor), tuple(last)
        elif kind == 'radial':
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            start = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
            far = max(pts, key=lambda p: math.hypot(p[0] - start[0], p[1] - start[1]))
            end = far
        elif anchor is not None and last is not None and shape in ('rect', 'ellipse', 'triangle'):
            start, end = tuple(anchor), tuple(last)
        else:
            a = math.radians(self._shape_angle(pts))
            ca, sa = math.cos(a), math.sin(a)
            proj = [p[0] * ca + p[1] * sa for p in pts]
            lo, hi = pts[proj.index(min(proj))], pts[proj.index(max(proj))]
            # from the side the outline was begun on
            d_lo = math.hypot(lo[0] - pts[0][0], lo[1] - pts[0][1])
            d_hi = math.hypot(hi[0] - pts[0][0], hi[1] - pts[0][1])
            start, end = (lo, hi) if d_lo <= d_hi else (hi, lo)
            # straight along the way, not corner to corner
            u0 = start[0] * ca + start[1] * sa
            u1 = end[0] * ca + end[1] * sa
            mid_v = sum(-p[0] * sa + p[1] * ca for p in pts) / len(pts)
            start = (u0 * ca - mid_v * sa, u0 * sa + mid_v * ca)
            end = (u1 * ca - mid_v * sa, u1 * sa + mid_v * ca)
        mid = min(95, max(5, int(s.get('gradient_mid', 50)))) / 100.0
        return {'type': kind, 'start': (float(start[0]), float(start[1])),
                'end': (float(end[0]), float(end[1])), 'to': to, 'mid': mid}

    def _regrade_last_gradient(self):
        """🌈 The Middle slider moved: the gradient just laid (still the last
        thing done on this layer) takes the new middle, so it can be tuned
        while looking at it. Anything drawn after it leaves it as it is."""
        record = self._grad_last_mark()
        if record is None:
            return
        mid = min(95, max(5, int(self.brush_settings.get('gradient_mid', 50)))) / 100.0
        if abs(record['gradient'].get('mid', 0.5) - mid) < 1e-6:
            return
        grad = dict(record['gradient'])      # (a new one: an undo snapshot keeps the old)
        grad['mid'] = mid
        record['gradient'] = grad
        self._grad_relay(now=True)

    def _grad_relay(self, now=False):
        """🌈 The last gradient changed (its middle, an end): laid again. The
        layer's baked image counts its marks, not what is in them, so it is
        built anew, as after a transform. While a handle is dragged the moves
        are gathered into one re-lay per turn of the event loop."""
        self.image_label.update()           # the handles
        if now:
            self.__dict__['_grad_relay_due'] = False
            self.active_layer.raster = None
            if hasattr(self, '_lut_process_cache'):
                self._lut_process_cache.clear()
            # From the clean picture: painted over the frame on screen, the
            # gradient as it was showed through wherever the new one is clear.
            self.scaled_cache.clear()
            if self.current_image:
                self.display_image(self.current_image)
            return
        if self.__dict__.get('_grad_relay_due'):
            return
        self._grad_relay_due = True
        QTimer.singleShot(0, lambda: self._grad_relay(now=True)
                          if self.__dict__.get('_grad_relay_due') else None)

    def _drop_grad_edit(self):
        """The handles go (another tool): the gradient stays as it is."""
        self._grad_unhold()
        self._grad_pick = None
        if self.__dict__.get('_grad_edit') is not None:
            self._grad_edit = None
            self._grad_drag = None
            label = getattr(self, 'image_label', None)
            if label is not None:
                label.update()

    def _grad_edit_record(self):
        """The gradient fill whose handles show, or None."""
        record = self.__dict__.get('_grad_edit')
        if record is None or self.__dict__.get('current_fill'):
            return None
        if 'points' in record:
            if not self.fill_mode:
                return None
        elif not self.free_line_drawing_mode or self.current_line_start is not None:
            return None                     # ╱ not its tool, or the next line under way
        return record if self._grad_last_mark() is record else None

    def _grad_last_mark(self):
        """The last thing done on this layer, when it is a gradient (fill,
        line or polyline) - what can still be tuned - or None."""
        stack = getattr(self, '_undo_stack', None)
        field = {'fill': 'drawn_fills', 'free_line': 'drawn_free_lines'}.get(stack[-1]) if stack else None
        marks = getattr(self, field, None) if field else None
        if not marks or not isinstance(marks[-1], dict) or not marks[-1].get('gradient'):
            return None
        return marks[-1]

    def _grad_edit_guide(self):
        """Its guide (ImageLabel.set_fill_guide's form) on screen now, or None."""
        record = self._grad_edit_record()
        if record is None:
            return None
        to_screen = self._fill_screen_mapper()
        if to_screen is None:
            return None
        return self._gradient_guide(record['gradient'], to_screen, QColor(record['color']),
                                    self._grad_picked_node(record), record)

    def _grad_picked_node(self, record):
        """'start' / 'end': the end of *record*'s gradient last clicked - a
        colour picked now goes to it (see _grad_node_colour) - or None."""
        pick = self.__dict__.get('_grad_pick')
        if pick is None or pick[0] is not record:
            return None
        return pick[1]

    def _grad_node_colour(self, colour):
        """🌈 A colour picked (picker, palette, quick colours, eyedropper,
        F8) while a node of the gradient just laid is selected:
        that end takes it, laid again at once - tuned before going on."""
        record = self._grad_edit_record()
        which = self._grad_picked_node(record) if record is not None else None
        if which is None:
            return False
        c = QColor(colour)
        if not c.isValid():
            return False
        if which == 'start':
            old = QColor(record['color'])
            c.setAlpha(old.alpha())          # (its opacity stays)
            record['color'] = c
        else:
            g = dict(record['gradient'])     # (a new one: an undo snapshot keeps the old)
            g['to'] = QColor(c.red(), c.green(), c.blue()).name()
            record['gradient'] = g
        self._grad_relay(now=True)
        self.image_label.update()
        self.status.showMessage(
            f"🌈 Gradient {'start' if which == 'start' else 'end'} colour {c.name()} - "
            "click the other node to colour it, or start a new shape", 3000)
        return True

    def _grad_edit_press(self, x, y):
        """A press at picture (x, y): True if it took a handle (then dragged
        by grad_edit_move)."""
        self._grad_drag = None
        guide = self._grad_edit_guide()
        if guide is None:
            return False
        if self._is_line_mark(self._grad_edit) and QApplication.keyboardModifiers() & Qt.ControlModifier:
            return False        # Ctrl: the next line starts on the node (joined to this one)
        q = self._fill_screen_mapper()(x, y)
        s, e, mid = guide[0], guide[1], guide[5]
        m = guide[8] or QPointF(s.x() + (e.x() - s.x()) * mid, s.y() + (e.y() - s.y()) * mid)
        best = None
        for name, at in (('mid', m), ('start', s), ('end', e)):
            d = math.hypot(at.x() - q.x(), at.y() - q.y())
            if d <= self._GRAD_GRAB and (best is None or d < best[0]):
                best = (d, name)
        if best is None:
            return False
        self._grad_drag = best[1]
        if best[1] in ('start', 'end'):
            # 🌈 selected: the next colour picked goes to this end
            self._grad_pick = (self._grad_edit, best[1])
            self._show_grad_node_colour(self._grad_edit, best[1])
        self._fill_input_cache = None           # map_fill_input builds it anew
        # While dragged it is left out of the layer and shown by the quick
        # preview (as when it was first dragged): laying it for real takes
        # ~0.1 s on a full sheet, too slow for every move. Laid on letting go.
        record = self._grad_edit
        self._grad_held = record
        self._grad_relay(now=True)
        self._grad_preview(record)
        return True

    def _grad_preview(self, record):
        """The held gradient drawn by the label's fill preview, with its guide."""
        to_screen = self._fill_screen_mapper()
        if to_screen is None:
            return
        colour = QColor(record['color'])
        if self._is_line_mark(record):
            self._grad_preview_line(record, to_screen, colour)
            return
        pts = [to_screen(px, py) for px, py in (
            (p.x(), p.y()) if isinstance(p, QPointF) else tuple(p[:2]) for p in record['points'])]
        label = self.image_label
        label.set_fill_guide(self._gradient_guide(record['gradient'], to_screen, colour,
                                                  self._grad_picked_node(record)))
        label.set_fill_overlay(pts, self._gradient_preview_brush(record['gradient'], to_screen, colour))

    def _grad_preview_line(self, record, to_screen, colour):
        """The held line's gradient drawn by the label, with its handles."""
        def xy(p):
            q = to_screen(*p[:2])
            return (q.x(), q.y())
        line = self._line_points(record)
        g = record['gradient']
        width = float(record.get('thickness') or self.line_thickness)
        if not record.get('guide', True) and record.get('pic_width'):
            width = record['pic_width'] * self._view_scale()        # paint: it zooms
        shown = dict(record, color=colour, gradient=dict(g, start=xy(g['start']), end=xy(g['end'])))
        if 'points' in record:
            shown['points'] = [xy(p) for p in record['points']]
        else:
            shown['start'], shown['end'] = xy(record['start']), xy(record['end'])

        def paint(painter, _points):
            self._paint_gradient_line(painter, shown, lambda x, y: (x, y), width)
        label = self.image_label
        label.set_fill_guide(self._gradient_guide(g, to_screen, colour,
                                                  self._grad_picked_node(record), record))
        label.set_fill_overlay([QPoint(*map(int, xy(p))) for p in line], paint, open_path=True,
                               stroke_width=max(1, math.ceil(width * 1.5) + 4))

    def _show_grad_node_colour(self, record, which):
        """The 🎨 picker (when open) shows the selected node's colour, so it
        is tuned from there; the pen colour is left as it is until a colour
        is picked."""
        popup = getattr(self, '_color_popup', None)
        if popup is None or not popup.isVisible():
            return
        if which == 'start':
            c = QColor(record['color'])
        else:
            to = record['gradient'].get('to')
            c = QColor(to) if to else None
        if c is not None and c.isValid():
            c.setAlpha(255)
            popup.set_color(c)

    def _grad_unhold(self):
        """The held gradient back in its layer, laid as it now is."""
        if self.__dict__.get('_grad_held') is None:
            return
        self._grad_held = None
        self.image_label.clear_fill_overlay()
        self._grad_relay(now=True)

    def grad_edit_move(self, x, y):
        """A handle dragged to picture (x, y)."""
        record = self._grad_edit_record()
        which = self.__dict__.get('_grad_drag')
        if record is None or not which:
            self._grad_drag = None
            return
        g = dict(record['gradient'])        # (a new one: an undo snapshot keeps the old)
        (sx, sy), (ex, ey) = g['start'][:2], g['end'][:2]
        if g.get('type') == 'path':
            # along the line: a node slides on it
            pts, closed = self._line_points(record), bool(record.get('closed'))
            share = self._path_share(pts, x, y)
            if which == 'mid':
                span, off = self._path_span(g, closed), share - g['a']
                if closed:
                    off %= 1.0
                    off, span = min(off, 1.0 - off), abs(span)
                g['mid'] = min(0.95, max(0.05, off / (span or 1e-6)))
            else:
                g['a' if which == 'start' else 'b'] = share
                if abs(self._path_span(g, closed)) < 0.01:
                    return
                g[which] = self._path_point(pts, share, closed)
        elif which == 'mid':
            dx, dy = ex - sx, ey - sy
            length2 = dx * dx + dy * dy
            if length2 < 1e-9:
                return
            t = ((x - sx) * dx + (y - sy) * dy) / length2
            g['mid'] = min(0.95, max(0.05, t))
        else:
            ox, oy = (ex, ey) if which == 'start' else (sx, sy)
            if QApplication.keyboardModifiers() & Qt.ShiftModifier:
                # Shift: straight in 15° steps from the other end
                length = math.hypot(x - ox, y - oy)
                step = math.radians(15)
                angle = round(math.atan2(y - oy, x - ox) / step) * step
                x, y = ox + length * math.cos(angle), oy + length * math.sin(angle)
            if math.hypot(x - ox, y - oy) < 2.0:
                return
            g[which] = (float(x), float(y))
        record['gradient'] = g
        if self.__dict__.get('_grad_held') is record:
            self._grad_preview(record)
        else:
            self._grad_relay()

    def grad_edit_end(self):
        """The handle let go: laid for good; a moved middle becomes the Middle
        slider's value (the next gradient starts from it)."""
        which = self.__dict__.get('_grad_drag')
        self._grad_drag = None
        record = self._grad_edit_record()
        held = self.__dict__.get('_grad_held') is not None
        self._grad_unhold()
        if record is None or not which:
            return
        if not held:
            self._grad_relay(now=True)
        if which == 'mid':
            self.brush_settings['gradient_mid'] = int(round(record['gradient'].get('mid', 0.5) * 100))
            self._save_brush_settings()
            bw = self.__dict__.get('_brush_window')
            if bw is not None:
                try:
                    bw.set_settings(self.brush_settings)
                except Exception:
                    pass
        self.status.showMessage("🌈 Gradient changed — drag its handles again, or start a new one "
                                "anywhere else", 4000)

    def _fill_gets_gradient(self, shape):
        """True when a fill of *shape* is a gradient: the gradient tool, or
        a shape with 'Shapes fill with the gradient' (not a polyline)."""
        if shape == 'gradient':
            return True
        return (shape not in ('polyline',) and bool(self.brush_settings.get('shape_gradient'))
                and self._brush_mode_for_marks() is None)

    def _gradient_guide(self, gradient, to_screen, colour, picked=None, mark=None):
        """🌈 The guide shown while a gradient is dragged (see
        ImageLabel.set_fill_guide): its line on screen, the ends' colours,
        and which end is selected (*picked*: ringed)."""
        def at(p):
            q = to_screen(*p)
            return QPointF(q.x(), q.y()) if hasattr(q, 'x') else QPointF(q[0], q[1])
        mid = gradient.get('mid', 0.5)
        way = middle = None
        if mark is not None and gradient.get('type') == 'path':
            # along a polyline: the guide follows its bends
            pts, closed = self._line_points(mark), bool(mark.get('closed'))
            a, span = gradient['a'], self._path_span(gradient, closed)
            lo, hi = sorted((a, a + span))
            lengths = self._path_lengths(pts)
            corners = {s / max(1e-9, lengths[-1]) + turn for s in lengths
                       for turn in ((-1, 0, 1) if closed else (0,))}
            stops = [lo, *sorted(c for c in corners if lo < c < hi), hi]
            way = [at(self._path_point(pts, c, closed)) for c in stops]
            middle = at(self._path_point(pts, a + span * mid, closed))
        return (at(gradient['start']), at(gradient['end']), gradient.get('type') == 'radial',
                QColor(colour), QColor(gradient['to']) if gradient.get('to') else None,
                mid, picked, way, middle)

    def _gradient_preview_brush(self, gradient, to_screen, colour):
        """A QBrush showing *gradient* on screen while it is dragged (Qt's
        own gradient - near enough; the committed one is mixed in OKLab)."""
        from PySide6.QtGui import QBrush, QLinearGradient, QRadialGradient
        def xy(p):
            q = to_screen(*p)
            return (q.x(), q.y()) if hasattr(q, 'x') else (q[0], q[1])
        sx, sy = xy(gradient['start'])
        ex, ey = xy(gradient['end'])
        if gradient['type'] == 'radial':
            grad = QRadialGradient(QPointF(sx, sy), max(1.0, math.hypot(ex - sx, ey - sy)))
        else:
            grad = QLinearGradient(QPointF(sx, sy), QPointF(ex, ey))
        end = QColor(gradient['to']) if gradient.get('to') else QColor(colour)
        if gradient.get('to'):
            end.setAlpha(colour.alpha())
        else:
            end.setAlpha(0)
        grad.setColorAt(0.0, QColor(colour))
        # stops between, bent by the Middle slider (and mixed in OKLab), so
        # the preview matches the result
        mid = gradient.get('mid', 0.5)
        steps = 16
        if gradient.get('to'):
            lut = brushes.gradient_lut((colour.redF(), colour.greenF(), colour.blueF()),
                                       (end.redF(), end.greenF(), end.blueF()), 257)
        for i in range(1, steps):
            u = float(brushes.gradient_bias(i / steps, mid))
            if gradient.get('to'):
                c = QColor.fromRgbF(*[float(v) for v in lut[int(round(u * 256))]])
                c.setAlpha(colour.alpha())
            else:
                c = QColor(colour)
                c.setAlphaF(colour.alphaF() * (1.0 - u))
            grad.setColorAt(i / steps, c)
        grad.setColorAt(1.0, end)
        return QBrush(grad)

    @staticmethod
    def _shape_angle(points):
        """The way a shape's streaks run (degrees): from its first point to
        its last when it was drawn along a way (lasso, polyline), else along
        its longer side."""
        pts = [(p.x(), p.y()) if isinstance(p, QPointF) else p for p in points]
        if len(pts) < 2:
            return 0.0
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        w, h = max(xs) - min(xs), max(ys) - min(ys)
        dx, dy = pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1]
        if math.hypot(dx, dy) > 0.5 * max(w, h, 1e-6):
            return math.degrees(math.atan2(dy, dx))
        return 0.0 if w >= h else 90.0

    def _jitter_pattern(self, mark, color, pic_box):
        """(image, transform to picture coords) of *mark*'s jitter colours
        over *pic_box* (picture coords): one pixel per cell - a speck, a
        stamp-long block, or a band of a streak (turned to the mark)."""
        import numpy as np
        jit = mark['jitter']
        cell = max(0.25, float(jit.get('cell', 1.0)))
        if jit.get('mode') == 'streaks':
            a = math.radians(jit.get('angle', 0.0))
            ca, sa = math.cos(a), math.sin(a)
            corners = [(pic_box.left(), pic_box.top()), (pic_box.right(), pic_box.top()),
                       (pic_box.left(), pic_box.bottom()), (pic_box.right(), pic_box.bottom())]
            us = [x * ca + y * sa for x, y in corners]
            vs = [-x * sa + y * ca for x, y in corners]
            i0, i1 = math.floor(min(vs) / cell), math.ceil(max(vs) / cell)
            cols, rows = 1, max(1, i1 - i0)
            ix, iy = np.zeros(rows, np.int64), np.arange(i0, i0 + rows, dtype=np.int64)
            u0, ulen = min(us), max(1e-3, max(us) - min(us))
            to_pic = (QTransform.fromScale(ulen, cell) * QTransform.fromTranslate(u0, i0 * cell)
                      * QTransform(ca, sa, -sa, ca, 0, 0))
            shape = (rows, 1)
        else:
            # Over a big picture, specks of a picture pixel would be millions:
            # coarser past ~4 M cells (that many show at once only zoomed out).
            area_cells = pic_box.width() * pic_box.height() / (cell * cell)
            if area_cells > 4e6:
                cell *= math.sqrt(area_cells / 4e6)
            i0, i1 = math.floor(pic_box.left() / cell), math.ceil(pic_box.right() / cell)
            j0, j1 = math.floor(pic_box.top() / cell), math.ceil(pic_box.bottom() / cell)
            cols, rows = max(1, i1 - i0), max(1, j1 - j0)
            ix, iy = np.meshgrid(np.arange(i0, i0 + cols, dtype=np.int64),
                                 np.arange(j0, j0 + rows, dtype=np.int64))
            to_pic = QTransform.fromScale(cell, cell) * QTransform.fromTranslate(i0 * cell, j0 * cell)
            shape = (rows, cols)
        key = (jit.get('mode'), jit.get('seed'), jit.get('h'), jit.get('s'), jit.get('v'),
               round(cell, 4), color.rgb(), int(ix.flat[0]), int(iy.flat[0]), cols, rows,
               round(jit.get('angle', 0.0), 3))
        kept = self._jitter_patterns
        if kept is None:
            kept = self._jitter_patterns = {}
        hit = kept.get(key)
        if hit is not None:
            return hit
        argb = np.ascontiguousarray(brushes.jitter_cells(color, jit, ix, iy).reshape(shape))
        image = QImage(argb.data, shape[1], shape[0], shape[1] * 4, QImage.Format_ARGB32).copy()
        if len(kept) > 12:
            kept.pop(next(iter(kept)))
        kept[key] = (image, to_pic)
        return kept[key]

    def _paint_jittered(self, painter, mark, to_display, color, points, reach, draw):
        """*mark* (a line or shape with a 'jitter') drawn by *draw*(painter,
        colour) solid, then coloured by its jitter pattern and laid at
        *color*'s opacity. *points*: its corners (picture coords); *reach*:
        how far its pen goes past them (device px)."""
        if not points:
            return
        points = [(p.x(), p.y()) if isinstance(p, QPointF) else p for p in points]
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        to_dev = self._picture_to_display(to_display, 1000.0, 1000.0)
        world = painter.worldTransform()
        device = painter.device()
        box = to_dev.mapRect(QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)))
        box = box.adjusted(-reach - 2, -reach - 2, reach + 2, reach + 2)
        area = world.mapRect(box).toAlignedRect().intersected(
            QRect(0, 0, device.width(), device.height()))
        if area.isEmpty():
            return
        full = to_dev * world * QTransform.fromTranslate(-area.x(), -area.y())
        inverse, ok = full.inverted()
        if not ok:
            return
        # Only the part that shows: the pattern costs per cell drawn.
        pic_box = inverse.mapRect(QRectF(0, 0, area.width(), area.height()))
        image = QImage(area.size(), QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        lp = QPainter(image)
        lp.setWorldTransform(world * QTransform.fromTranslate(-area.x(), -area.y()))
        solid = QColor(color)
        solid.setAlpha(255)
        draw(lp, solid)
        pattern, to_pic = self._jitter_pattern(mark, solid, pic_box)
        lp.setCompositionMode(QPainter.CompositionMode_SourceIn)
        lp.setRenderHint(QPainter.SmoothPixmapTransform, False)     # crisp specks
        lp.setWorldTransform(to_pic * full)
        lp.drawImage(0, 0, pattern)
        lp.end()
        painter.save()
        painter.resetTransform()
        painter.setOpacity(painter.opacity() * color.alphaF())
        painter.drawImage(area.topLeft(), image)
        painter.restore()

    def _fill_preview_color(self):
        """The colour the fill will be committed in, so the preview is exact."""
        colour = self._mark_color()
        colour.setAlpha(getattr(self, 'line_transparency', 255))
        return colour

    def add_fill_point(self, x, y):
        """Extend the shape being dragged."""
        fill = self.current_fill
        if not fill or fill['shape'] in self._CLICK_SHAPES:
            return      # a polygon / polyline is placed by clicks, see polygon_click
        # Zooming or panning mid-drag invalidates the cached mapping.
        remapped = self._fill_view_signature() != self._fill_view_sig
        if remapped:
            self._rebuild_fill_screen()
        to_screen = self._fill_to_screen
        colour = self._fill_preview_color()
        worked = ((fill['shape'] != 'gradient' and self._brush_mode_for_marks() is not None)
                  or (fill['shape'] == 'frame' and self._frame_brushed()))
        if worked:
            colour = self._star_band_colour()       # the brush will run over it: no colour laid
        if fill['shape'] == 'lasso':
            last = fill['points'][-1]
            # Skip sub-pixel jitter so the outline stays a manageable polygon.
            moved = abs(x - last[0]) >= 1.0 or abs(y - last[1]) >= 1.0
            if moved:
                fill['points'].append((x, y))
                if to_screen is not None:
                    # Only the new vertex is mapped; the rest are reused.
                    self._fill_screen_pts.append(to_screen(x, y))
            if to_screen is not None and (moved or remapped):
                self.image_label.set_fill_overlay(
                    self._fill_screen_pts, colour, appended=moved and not remapped, dashed=worked)
        else:
            if fill['shape'] == 'gradient' and QApplication.keyboardModifiers() & Qt.ShiftModifier:
                # Shift: straight in 15° steps (as select's turn)
                ax, ay = fill['anchor']
                length = math.hypot(x - ax, y - ay)
                step = math.radians(15)
                angle = round(math.atan2(y - ay, x - ax) / step) * step
                x, y = ax + length * math.cos(angle), ay + length * math.sin(angle)
            elif (fill['shape'] in ('rect', 'ellipse', 'triangle')
                    and QApplication.keyboardModifiers() & Qt.ShiftModifier):
                x, y = self._shape_even_corner(fill['shape'], fill['anchor'], (x, y))
            elif fill['shape'] == 'frame' and self._frame_shift():
                x, y = self._frame_aspect_corner(fill['anchor'], (x, y))
            fill['last'] = (x, y)
            if fill['shape'] == 'gradient':
                uw, uh = self._sheet_unrotated()        # 🌈 over the whole sheet
                fill['points'] = [(0.0, 0.0), (float(uw), 0.0), (float(uw), float(uh)), (0.0, float(uh))]
            else:
                fill['points'] = self._shape_outline(fill['shape'], fill['anchor'], (x, y))
            if to_screen is not None:
                self._fill_screen_pts = [to_screen(px, py) for px, py in fill['points']]
                if self._fill_gets_stars(fill['shape']):
                    colour.setAlpha(min(colour.alpha(), 55))      # ✨ where the stars will go
                elif self._fill_gets_gradient(fill['shape']):
                    gradient = self._gradient_of(fill['shape'], fill['points'], fill['anchor'], (x, y))
                    self.image_label.set_fill_guide(self._gradient_guide(gradient, to_screen, colour))
                    colour = self._gradient_preview_brush(gradient, to_screen, colour)
                self.image_label.set_fill_overlay(self._fill_screen_pts, colour, dashed=worked)

    def end_fill(self):
        """Commit the dragged shape, if it encloses anything."""
        fill = self.current_fill
        self._reset_fill_progress()
        if not fill:
            self.image_label.clear_fill_overlay()
            return
        if fill.get('shape') == 'frame' and self._frame_finish(fill):
            return          # ▣ brushed (otherwise its points are the rings now)
        points = fill.get('points') or []
        if fill.get('shape') == 'polyline':
            if len(points) < 2 or self._polyline_length(points) < 2.0:
                self.image_label.clear_fill_overlay()
                self.status.showMessage("Polyline needs at least 2 corners \u2014 nothing was drawn")
                return
        elif fill.get('shape') == 'gradient':
            last = fill.get('last')
            if last is None or math.hypot(last[0] - fill['anchor'][0], last[1] - fill['anchor'][1]) < 2.0:
                self.image_label.clear_fill_overlay()
                self.status.showMessage("🌈 Gradient: drag from where it starts to where it ends")
                return
        elif len(points) < 3 or self._outline_area(points) < 4.0:
            # Nothing was ever painted into the picture; just drop the preview.
            self.image_label.clear_fill_overlay()
            if fill.get('shape') == 'polygon':
                self.status.showMessage("Polygon needs at least 3 corners \u2014 nothing was filled")
            else:
                self.status.showMessage("Fill too small \u2014 drag out a larger shape")
            return
        mode = self._brush_mode_for_marks() if fill['shape'] != 'gradient' else None
        if mode is not None:
            # The brush's mode, not a colour: run the brush along it / over it.
            self.image_label.clear_fill_overlay()
            if fill['shape'] == 'polyline':
                path = list(points) + ([points[0]] if fill.get('closed') else [])
                self._brush_along(path)
                self.status.showMessage(
                    f"Polyline run with the brush in {mode.capitalize()} — set the brush to "
                    "Paint for a coloured line", 5000)
            else:
                self._brush_over_shape(points)
            return
        record = {'shape': fill['shape'], 'points': points,
                  'color': self._fill_preview_color()}
        if self._fill_gets_stars(fill['shape']):
            # ✨ a starfield: random specks inside the shape (see _paint_star_fill)
            record['color'] = QColor(self.line_color)
            record['color'].setAlpha(getattr(self, 'line_transparency', 255))
            record['stars'] = self._stars_of(QColor(self.line_color))
        elif fill['shape'] == 'polyline' and self._line_gets_gradient():
            # 🌈 along it, round its bends (see _paint_gradient_line)
            record['gradient'] = self._line_gradient(points, bool(fill.get('closed')))
            record['color'] = QColor(self.line_color)
            record['color'].setAlpha(getattr(self, 'line_transparency', 255))
        elif self._fill_gets_gradient(fill['shape']):
            # 🌈 the pen colour fading out (or into the second colour)
            record['gradient'] = self._gradient_of(fill['shape'], points, fill.get('anchor'),
                                                   fill.get('last'))
            record['color'] = QColor(self.line_color)
            record['color'].setAlpha(getattr(self, 'line_transparency', 255))
        else:
            # (🖌 filled through the brush's tip: the brush's colour jitter
            # too, 'Jitter lines & shapes too' or not - it is a dab of it)
            textured = bool(self._fill_texture_tip(fill['shape']))
            jitter = self._mark_jitter(self._shape_angle(points), force=textured)
            if jitter:
                record['jitter'] = jitter       # 🎲 a colour per stamp / streak / speck
            elif textured and not self.brush_settings.get('jitter_marks'):
                s = self._jitter_settings()
                if s.get('hue_jitter') or s.get('sat_jitter') or s.get('val_jitter'):
                    # once per stroke: the shape one jittered colour, as a stroke is
                    c = brushes.jitter_color(QColor(record['color']), s)
                    c.setAlpha(QColor(record['color']).alpha())
                    record['color'] = c
        tip = self._fill_texture_tip(fill['shape'])
        if tip:
            record['fill_tip'] = tip            # 🖌 seen through the brush's tip (_paint_texture_fill)
        self._roll_mark_color()
        if fill['shape'] == 'polyline':
            # Its own width and open / closed state, so later brush changes
            # never restyle it (as with strokes).
            record['thickness'] = max(1, int(self.line_thickness))
            record['closed'] = bool(fill.get('closed'))
            self._line_kind(record)     # paint or guide ('Lines are paint')
            if self._line_gets_stars():
                self._stars_for_line(record)        # ✨ a band of stars instead
        self.drawn_fills.append(record)
        self._undo_stack.append('fill')
        # A cached LUT composite can have the marks baked in; it is stale now.
        if hasattr(self, '_lut_process_cache'):
            self._lut_process_cache.clear()
        if fill['shape'] == 'polyline' and (record.get('gradient') or record.get('stars')):
            # its edges as the layer has them, not as patched onto the frame
            self.scaled_cache.clear()
            self.display_image(self.current_image)
        elif not self._commit_fill_to_view(record):
            self._refresh_marks()
        self.image_label.clear_fill_overlay()
        if record.get('gradient'):
            # 🌈 its handles stay: drag them to move its ends or its middle
            self._grad_edit = record
            self.image_label.update()
        if fill['shape'] == 'polyline':
            self.status.showMessage(
                f"{'Closed' if record['closed'] else 'Open'} polyline added "
                f"({len(points)} corners) \u2014 Ctrl+Z to undo")
        elif fill['shape'] == 'frame':
            self.status.showMessage(self._frame_added_message(record, fill.get('frames', 1)))
        else:
            self.status.showMessage(
                f"{fill['shape'].capitalize()} fill added \u2014 Ctrl+Z to undo")

    def _commit_fill_to_view(self, fill):
        """Paint just the new fill onto what is already on screen.

        It is the newest mark, so in strict draw order it belongs on top of
        everything displayed and nothing else needs repainting. The full
        repaint this replaces redrew every mark and grew with the drawing
        (60-80 ms with a few dozen strokes) - the hitch felt on letting go.
        Returns False where patching in place would be wrong, and the caller
        falls back to a full refresh.
        """
        if not self.lines_visible:
            return True            # marks are hidden: nothing to show
        if (not self._layers_plain() or self.current_erase_stroke
                or self.__dict__.get('_gpu_display')
                or self.active_layer is not self.layers[-1]
                or self._fixed_overlays_on()
                or getattr(self, '_video_playing', False)):
            # Erase holes and guide overlays are composited around the marks,
            # and video repaints every frame regardless.
            return False
        mapper = self._pixmap_mark_mapper()
        if mapper is None:
            return False
        try:
            canvas = self._view_pixmap().copy()
            painter = QPainter(canvas)
            self._paint_one_fill(painter, fill, mapper)
            painter.end()
            self.image_label.setPixmap(canvas)
            return True
        except Exception as e:
            print(f"_commit_fill_to_view error: {e}")
            return False

    def _reset_fill_progress(self):
        """Forget the shape in progress and its per-shape caches."""
        self.current_fill = None
        self._fill_to_screen = None
        self._fill_view_sig = None
        self._fill_screen_pts = []
        self._fill_input_cache = None
        self._fill_input_sig = None
        self._polygon_hover_pos = None
        self._set_polygon_keys(False)

    def cancel_fill(self):
        """Drop a shape in progress without adding it; True if there was one."""
        had = getattr(self, 'current_fill', None) is not None
        self._reset_fill_progress()
        label = getattr(self, 'image_label', None)
        if label is not None:
            label.clear_fill_overlay()
        return had

    def _click_shape_hint(self, shape):
        return self._POLYLINE_HINT if shape == 'polyline' else self._POLYGON_HINT

    def _click_shape_progress(self, points):
        """Status text while corners are being placed."""
        n = len(points)
        if self.current_fill.get('shape') == 'polyline':
            return (f"Polyline: {n} corner{'s' if n != 1 else ''} \u2014 double-click or "
                    "Enter to finish, click the first corner to close")
        return (f"Polygon fill: {n} corners \u2014 double-click, Enter or "
                "click the first corner to fill")

    @staticmethod
    def _polyline_length(points):
        import math
        return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:]))

    def _placing_polygon(self):
        """True while a polygon or polyline is being placed click by click."""
        fill = getattr(self, 'current_fill', None)
        return bool(fill) and fill.get('shape') in self._CLICK_SHAPES

    def _set_polygon_keys(self, enabled):
        for shortcut in getattr(self, '_polygon_shortcuts', ()):
            shortcut.setEnabled(enabled)

    def polygon_click(self, x, y, pos):
        """A click with the polygon tool: start, add a corner, or close.

        (x, y) is the click in image coordinates, *pos* in label coordinates.
        """
        if not self._placing_polygon():
            if self._grad_edit_press(x, y):
                return      # 🌈 a handle of the gradient just laid: dragged, no new polygon
            self.start_fill(x, y)
            if not self.current_fill:
                return
            self._set_polygon_keys(True)
            self._update_polygon_preview(pos)
            self.status.showMessage(self._click_shape_hint(self.fill_mode))
            return
        self._sync_polygon_screen()
        points = self.current_fill['points']
        if len(points) >= 3 and self._near_first_corner(pos):
            # Back on the first corner: a polygon fills, a polyline closes.
            if self.current_fill.get('shape') == 'polyline':
                self.current_fill['closed'] = True
            self.finish_polygon()
            return
        last = points[-1]
        if abs(x - last[0]) < 0.5 and abs(y - last[1]) < 0.5:
            return          # the same spot twice adds nothing
        points.append((x, y))
        if self._fill_to_screen is not None:
            self._fill_screen_pts.append(self._fill_to_screen(x, y))
        self._update_polygon_preview(pos)
        self.status.showMessage(self._click_shape_progress(points))

    def polygon_hover(self, pos):
        """Pointer moved while placing a polygon: the loose edge follows it."""
        if self._placing_polygon():
            self._update_polygon_preview(pos)

    def _sync_polygon_screen(self):
        """Remap the corners if the view was zoomed / panned between clicks."""
        if self._fill_view_signature() != self._fill_view_sig:
            self._rebuild_fill_screen()

    def _near_first_corner(self, pos):
        pts = self._fill_screen_pts
        if not pts or pos is None:
            return False
        first = pts[0]
        return (abs(pos.x() - first.x()) <= self._POLYGON_CLOSE_PX
                and abs(pos.y() - first.y()) <= self._POLYGON_CLOSE_PX)

    def _update_polygon_preview(self, pos=None):
        if pos is not None:
            self._polygon_hover_pos = (pos.x(), pos.y())
        self._sync_polygon_screen()
        if self._fill_to_screen is None:
            return
        pts = list(self._fill_screen_pts)
        if self._polygon_hover_pos is not None:
            hx, hy = self._polygon_hover_pos
            pts.append(QPoint(int(round(hx)), int(round(hy))))
        width = (self._line_window_width(max(1, int(self.line_thickness)))
                 if self.current_fill.get('shape') == 'polyline' else 0)
        colour = self._fill_preview_color()
        worked = self._brush_mode_for_marks() is not None
        if worked or (width and self._line_shows_band()):
            colour = self._star_band_colour()       # where the stars / the brush will go
        elif width and self._line_gets_gradient():
            base = QColor(self.line_color)
            base.setAlpha(getattr(self, 'line_transparency', 255))
            colour = self._line_preview(base, width)
        self.image_label.set_fill_overlay(pts, colour, open_path=True, stroke_width=width, dashed=worked)

    def finish_polygon(self):
        """Fill the polygon / draw the polyline placed so far (double-click,
        Enter, first corner)."""
        if not self._placing_polygon():
            return False
        self.end_fill()
        return True

    def undo_polygon_corner(self):
        """Take back the last corner; with none left the polygon is cancelled."""
        if not self._placing_polygon():
            return False
        points = self.current_fill['points']
        label = "Polyline" if self.current_fill.get('shape') == 'polyline' else "Polygon"
        if len(points) <= 1:
            self.cancel_fill()
            self.status.showMessage(f"{label} cancelled")
            return True
        points.pop()
        self._rebuild_fill_screen()
        self._update_polygon_preview()
        self.status.showMessage(
            f"{label}: {len(points)} corner{'s' if len(points) != 1 else ''} "
            "\u2014 last corner removed")
        return True

    @staticmethod
    def _shape_even_corner(shape, anchor, corner):
        """⇧ Shift while dragging a shape: the corner moved so the rectangle
        is a square, the ellipse a circle, the triangle equilateral - as big
        as the drag's longer way, on the side the drag went."""
        ax, ay = anchor
        dx, dy = corner[0] - ax, corner[1] - ay
        sx = 1.0 if dx >= 0 else -1.0
        sy = 1.0 if dy >= 0 else -1.0
        if shape == 'triangle':
            r = math.sqrt(3.0) / 2.0                    # height per side
            side = max(abs(dx), abs(dy) / r)
            return ax + sx * side, ay + sy * side * r
        side = max(abs(dx), abs(dy))
        return ax + sx * side, ay + sy * side

    def _shape_outline(self, shape, anchor, corner):
        """Flatten a dragged rectangle / triangle / ellipse into an outline."""
        ax, ay = anchor
        cx_, cy_ = corner
        x0, x1 = min(ax, cx_), max(ax, cx_)
        y0, y1 = min(ay, cy_), max(ay, cy_)
        if shape == 'rect':
            return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        if shape == 'frame':
            return self._frame_outline(anchor, corner)      # ▣ the ring
        if shape == 'triangle':
            # Apex on the edge the drag started from, base on the far edge:
            # drag down for a triangle pointing up, drag up for one pointing down.
            mid = (x0 + x1) / 2.0
            if cy_ >= ay:
                return [(mid, y0), (x1, y1), (x0, y1)]
            return [(mid, y1), (x0, y0), (x1, y0)]
        import math
        rx, ry = (x1 - x0) / 2.0, (y1 - y0) / 2.0
        mx, my = x0 + rx, y0 + ry
        steps = self._ELLIPSE_SEGMENTS
        return [(mx + rx * math.cos(2 * math.pi * i / steps),
                 my + ry * math.sin(2 * math.pi * i / steps))
                for i in range(steps)]

    @staticmethod
    def _outline_area(points):
        """Absolute polygon area (shoelace), used to reject stray clicks."""
        total = 0.0
        n = len(points)
        for i in range(n):
            x0, y0 = points[i]
            x1, y1 = points[(i + 1) % n]
            total += x0 * y1 - x1 * y0
        return abs(total) / 2.0

    def _refresh_marks(self):
        """Redraw the annotation layer after a fill changes."""
        if self.current_image:
            self._fast_line_update()
