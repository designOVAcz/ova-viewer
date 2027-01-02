"""A layer's canvas: its raster, the card's copy of it, undo / redo patches, the view's scale.

A part of the main window (RandomImageViewer inherits CanvasRasterMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import contextlib
import math
import os
import time

from PySide6.QtGui import QPainter, QImageReader, QTransform, QImage, QPolygonF
from PySide6.QtCore import Qt, QTimer, QSize, QRect, QRectF, QPointF
from random_image_viewer.drawing import brushes, transform as mark_transform
from random_image_viewer import look
from random_image_viewer.viewer.window_parts import Stroke


class CanvasRasterMixin:
    # 16 bits a channel (setting "deep_layers"): a layer's own image - what its
    # marks are laid into, in memory and on the card - holds 65536 levels a
    # channel, not 256. Strokes still come 8 bits each (their buffers on the card);
    # what gains is everything laid over everything else: glazes, soft build-up,
    # blends - nothing rounded to 1/255 at every coat. Off: as it always was.
    deep_layers = False

    def _deep_to_card(self):
        """The brushes on the card told how deep a stroke's overlay is to be."""
        try:
            from random_image_viewer.drawing import gpu_paint
            gpu_paint.set_deep(self.deep_layers)
        except Exception as e:
            print(f"16 bit: the brushes on the card not told ({e!r})")

    def _deep_render_ok(self, trail):
        """Whether the stroke of *trail*, read back from the card, may stay 16
        bits a channel: a paint or History stroke - from here it goes through
        the painter, or through what converts for itself (a wet canvas's bleed,
        _wet_halo; its relief, _lay_height_render). Not what is worked over byte
        by byte afterwards: the pixel effects' coverage, an eraser's rub, water,
        a brush blend."""
        return bool(self.deep_layers and trail.settings.get('mode') in ('paint', 'history')
                    and self.__dict__.get('_bb_under') is None)

    def _layer_format(self):
        """The pixel format of a layer's own image."""
        return (QImage.Format_RGBA64_Premultiplied if self.deep_layers
                else QImage.Format_ARGB32_Premultiplied)

    def set_deep_layers(self, on):
        """16 bits a channel for the layers, on / off: every layer's image is
        laid again from its marks in the new depth (nothing of the painting is
        lost: the marks are the painting)."""
        on = bool(on)
        if on == bool(self.deep_layers):
            return
        try:
            self._card_flush()              # (memory level with the card first)
        except Exception as e:
            print(f"16 bit: the card not flushed first ({e!r})")
        self.deep_layers = on
        self._deep_to_card()
        try:
            self._settings.setValue("deep_layers", on)
        except Exception:
            pass
        for layer in self.layers:
            layer.raster = None
            layer.canvas_patches = []
            layer.card_ahead = []
            layer.height_map = None
            layer.impasto_lit = None
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if self.current_image:
            self.display_image(self.current_image)
        self.status.showMessage(
            "Layers: 16 bits a channel - glazes and soft build-up keep their fine steps (twice the memory)"
            if on else "Layers: 8 bits a channel", 5000)

    def _impasto_scale(self, view, world=None):
        """Device px per picture px for *view* (and a painter's own transform)."""
        tf = self._layer_view_transform(view)
        if world is not None:
            tf = tf * world
        return math.sqrt(abs(tf.determinant())) or 1.0

    def _impasto_layer(self, layer, image, view, world=None):
        """⛰ *layer*'s image lit as impasto. Kept per layer: lit again only
        when its paint, its settings or the zoom change (on the GPU ~50 ms
        for a full screen, the CPU several times that) - not every frame."""
        from random_image_viewer.drawing import impasto
        prelit = self._prelit or set()
        if image.cacheKey() in prelit:
            return image                    # already lit (moved while zooming)
        scale = self._impasto_scale(view, world)
        key = (image.cacheKey(), image.width(), image.height(),
               impasto.settings_key(layer.impasto), round(scale, 4))
        kept = layer.impasto_lit
        if kept is not None and kept[0] == key:
            return kept[1]
        if not getattr(self, '_impasto_gpu_set', False):
            self._impasto_gpu_set = True
            gpu = getattr(self, 'gpu_processor', None)
            try:
                if gpu is not None and gpu.is_available():
                    impasto.use_gpu(gpu)
            except Exception as e:
                print(f"⛰ Impasto: no GPU ({e}), on the CPU")
        lit = impasto.light(image, layer.impasto, scale)
        layer.impasto_lit = (key, lit, image)
        return lit

    def _impasto_export(self, layer, image, view, world=None, height=None):
        """⛰ For a file: *layer*'s image (laid at the file's size) lit from
        its thickness, laid again at that size too - the screen's look
        (impasto.light_height), as fine as the file. Not kept: the screen's
        caches stay the screen's."""
        from random_image_viewer.drawing import impasto
        scale = self._impasto_scale(view, world)
        w, h = image.width(), image.height()
        if height is not None:
            # (the layer's own thickness map, brought to the file's size:
            # _file_layer_from_canvas - no stroke's relief laid again)
            threads, over = self._impasto_export_weave(layer, w, h, view, world)
            return impasto.light_height(image, height, layer.impasto, scale, threads=threads, over=over)
        share = 1.0 if w * h <= self._EXPORT_HEIGHT_FULL else 0.5
        height = QImage(max(1, math.ceil(w * share)), max(1, math.ceil(h * share)),
                        QImage.Format_RGBA64_Premultiplied)
        height.fill(Qt.transparent)
        p = QPainter(height)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        tf = QTransform()
        tf.scale(share, share)
        p.setWorldTransform((world if world is not None else QTransform()) * tf)
        try:
            marks = [(kind, m) for kind, m in self._ordered_marks(layer) if not self._is_guide(kind, m)]
            self._paint_height_marks(p, marks, view)
        except Exception as e:
            print(f"⛰ export thickness failed, lit from the colour: {e!r}")
            p.end()
            return impasto.light(image, layer.impasto, scale)
        p.end()
        threads, over = self._impasto_export_weave(layer, w, h, view, world)
        return impasto.light_height(image, height, layer.impasto, scale, threads=threads, over=over)

    def _impasto_export_weave(self, layer, w, h, view, world=None):
        """🧵 ⛰ For a file's impasto (*w* x *h*, laid through *view* and *world*):
        the canvas's thread heights under each of its pixels (uint8, or None:
        no tooth) and the weave as it is laid over the file afterwards
        (premultiplied ARGB32 QImage, or None: none is) - what the screen's
        shader has as its tooth map and its weave tile."""
        threads = over = None
        try:
            import numpy as np
            from random_image_viewer.drawing import impasto, weave
            s = dict(impasto.DEFAULTS, **(layer.impasto or {}))
            regions = [r for r in (self._weave_regions() if self.canvas_weave else []) if r[2] > 0 and r[3] > 0]
            if not regions:
                return None, None
            tf = self._layer_view_transform(view)
            if world is not None:
                tf = tf * world
            k_device = math.sqrt(abs(tf.determinant())) or 1.0
            if s['canvas'] and self._tooth_on():
                rx, ry, rw, rh = regions[0]
                box = tf.mapRect(QRectF(rx, ry, rw, rh)).toAlignedRect().intersected(QRect(0, 0, w, h))
                if not box.isEmpty():
                    side = weave.tile_px(self.canvas_weave, max(rw, rh)) * self.canvas_weave_scale / 100.0
                    h8 = weave.heights_for(self.canvas_weave, side, (rx, ry), tf,
                                           (box.x(), box.y(), box.width(), box.height()))
                    if h8 is not None:
                        threads = np.full((h, w), 128, np.uint8)
                        threads[box.y():box.bottom() + 1, box.x():box.right() + 1] = h8
            if s['cover'] and self._export_weave_over and not self._guides_off_for_video():
                over = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
                over.fill(Qt.transparent)
                p = QPainter(over)
                self._lay_weave(p, regions, lambda x, y: tf.map(QPointF(x, y)), k_device)
                p.end()
        except Exception as e:
            print(f"🧵 the weave for a file's impasto: {e!r}")
        return threads, over

    def set_layer_impasto(self, settings):
        """⛰ Impasto on the selected layer: its settings, or None (flat)."""
        self.active_layer.impasto = dict(settings) if settings else None
        self._update_layer_badge()
        self._layer_redraw_timer.start()     # a slider drag: at most one per 30 ms

    def _under_sheet_layer(self):
        """The canvas under the picture as a sheet to paint (layer-like:
        a fill, effects on), or None while it does not show - none set, or
        the picture is shown over it."""
        if (getattr(self, 'under_canvas', None) is None or self.image_visible
                or not self.under_canvas_visible):
            return None
        sheet = self._under_sheet
        sheet.fill = self.under_canvas
        return sheet

    def set_under_canvas(self, on):
        """📄 Canvas's tick in 📚: show or hide the sheet under the picture
        (made by new sketch). It shows while the picture is hidden."""
        self.under_canvas_visible = bool(on)
        self._refresh_layer_window()
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if self.current_image:
            self.display_image(self.current_image)
        if on and self.image_visible:
            self.status.showMessage("Canvas under the picture - untick 🖼 Picture to draw on it", 4000)

    def _paint_layer_fill(self, painter, layer, view):
        """A canvas layer's paper: its colour over the whole picture, as the
        picture lies in *view* (turned, flipped, zoomed) - not past its edges."""
        from PySide6.QtGui import QPolygonF
        _w, _h, original_size, scale_x, scale_y, offset_x, offset_y = view
        if self.rotation_angle in (90, 270):
            unrot_w, unrot_h = original_size.height(), original_size.width()
        else:
            unrot_w, unrot_h = original_size.width(), original_size.height()
        to_display = self._mark_display_mapper(original_size, scale_x, scale_y, offset_x, offset_y)
        sheet = self._picture_to_display(to_display, unrot_w, unrot_h).map(
            QPolygonF(QRectF(0, 0, unrot_w, unrot_h)))
        painter.save()
        painter.setPen(Qt.NoPen)
        painter.setBrush(layer.fill)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.drawPolygon(sheet)
        painter.restore()

    def _layer_view_transform(self, view):
        """Picture -> device for *view* (a _paint_marks view tuple)."""
        _w, _h, original_size, scale_x, scale_y, offset_x, offset_y = view
        if self.rotation_angle in (90, 270):
            unrot_w, unrot_h = original_size.height(), original_size.width()
        else:
            unrot_w, unrot_h = original_size.width(), original_size.height()
        return self._picture_to_display(
            self._mark_display_mapper(original_size, scale_x, scale_y, offset_x, offset_y),
            unrot_w, unrot_h)

    def _update_zoom_readout(self):
        """The status bar's zoom: the picture as shown, in % of its real size."""
        label = getattr(self, 'zoom_label', None)
        if label is None:
            return
        per = self._real_pixel_scale()
        if per is None:
            label.setText("")
            return
        percent = per * self.image_label.zoom_factor * 100
        label.setText(f"{percent:.0f}%" if percent >= 10 else f"{percent:.1f}%")

    def _file_size(self):
        """The picture's size in its file, turned as it is held (a big one is held smaller,
        see image_utils.smart_load_pixmap). None when it is not known."""
        path = self.current_image
        pic = self.pixmap_cache.get(path) if path else None
        if pic is None or pic.isNull():
            return None
        kept = self.__dict__.get('_file_size_kept')
        if kept is None or kept[0] != path:
            from PySide6.QtGui import QImageReader
            real = QImageReader(path).size()
            kept = self._file_size_kept = (path, real if real.isValid() and not real.isEmpty() else None)
        real = kept[1]
        if real is None:
            return None
        if (real.width() > real.height()) != (pic.width() > pic.height()) and real.width() != real.height():
            real = real.transposed()        # (turned by its EXIF as it was read)
        return real

    def _file_scale(self):
        """File pixels per held pixel: 1 for a picture held whole, 3.75 for an 8K one."""
        real = self._file_size()
        if real is None:
            return 1.0
        pic = self.pixmap_cache.get(self.current_image)
        return max(1.0, max(real.width(), real.height()) / float(max(1, pic.width(), pic.height())))

    def _real_pixel_scale(self):
        """Physical screen pixels per pixel of the file, at zoom 1 (fitted):
        what the zoom readout shows, and what 1:1 (⟲) undoes. None without
        a picture."""
        pic = getattr(self, 'original_pixmap', None)
        if pic is None or pic.isNull() or not self.current_image:
            return None
        fitted = pic.size().scaled(self.image_label.size(), Qt.KeepAspectRatio)
        per = fitted.width() / max(1, pic.width())
        # Large pictures are held smaller than the file: count against the
        # file's own size, read from its header once.
        kept = getattr(self, '_real_size', None)
        if kept is None or kept[0] != self.current_image:
            from PySide6.QtGui import QImageReader
            real = QImageReader(self.current_image).size()
            kept = self._real_size = (self.current_image, real if real.isValid() else None)
        real = kept[1]
        if real is not None and min(real.width(), real.height()) > 0:
            if getattr(self, 'studio_mode', False):
                # ◧ The sheet is the canvas and the picture side by side:
                # as tall as the picture, twice as wide.
                held = min(pic.width(), pic.height())
                per *= held / min(real.width(), real.height())
            else:
                per *= max(pic.width(), pic.height()) / max(real.width(), real.height())
        # On a scaled display (Windows at 150 % ...) a window pixel is more
        # than one pixel of the screen: 100 % is one picture pixel per screen pixel.
        try:
            per *= self.image_label.devicePixelRatioF()
        except Exception:
            pass
        return per

    @staticmethod
    def _marks_follow_pen(marks):
        """True when any of *marks* ((kind, mark) pairs) has no colour or
        size of its own and is painted with the pen's current ones (bare
        numbers and dicts from older code)."""
        for kind, mark in marks:
            if kind in ('line', 'hline', 'free_stroke'):
                if not (getattr(mark, 'color', None) and getattr(mark, 'thickness', None)):
                    return True
            elif kind in ('free_line', 'fill'):
                if not isinstance(mark, dict) or 'color' not in mark:
                    return True
                # A width only where there is a line: a filled shape (or a
                # 🌈 gradient) has none - counted as following the pen, a
                # single fill put the pen's colour and size into the layer's
                # key, and every colour change laid the whole layer again
                # (the "loading" every few strokes in a big painting).
                if (kind == 'free_line' or mark.get('shape') == 'polyline') and not mark.get('thickness'):
                    return True
        return False

    def _layer_raster_key(self, width, height, view, count, marks=None):
        """(key, fixed) of a layer's image: everything it depends on, and
        the part of it that a zoom / pan / turn leaves alone.

        The pen's colour and size are in it only when a mark is painted with
        them (*marks*: the layer's (kind, mark) pairs; None: assume so) -
        every stroke carries its own, so changing the brush size or colour
        used to lay the whole drawing again at the next redraw (~1 s with a
        few dozen textured strokes) for the very same pixels."""
        pen = ((self.line_color.rgba(), self.line_thickness)
               if marks is None or self._marks_follow_pen(marks) else ())
        key = (width, height, view[0], view[1], view[2].width(), view[2].height(), *view[3:],
               self.rotation_angle, self.flipped_h, self.flipped_v,
               *pen, self.line_antialiasing, self.pen_pressure_enabled, self.guides_visible,
               self.guides_opacity)
        # A zoom, pan, quarter turn, flip or resize only moves the pixels:
        # view_tf carries all of them (see _layer_image).
        fixed = (*pen, self.line_antialiasing, self.pen_pressure_enabled, self.guides_visible,
                 self.guides_opacity, count)
        return key, fixed

    def _settle_view(self):
        """The view has stopped moving: lay the marks properly for it - a
        slice at a time, between which the app keeps answering (the moved and
        scaled images stay on screen meanwhile). Laid in one go, a few dozen
        textured strokes froze it for most of a second after every zoom."""
        self._settle_job = job = object()
        started = time.perf_counter()
        wanted = dict(self._settle_wanted)
        self._settle_wanted.clear()
        work = []
        for layer in self.layers:
            got = wanted.get(id(layer))
            if got is None or not layer.visible or not layer.has_content():
                continue
            width, height, view = got
            marks = list(self._ordered_marks(layer))
            image = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
            image.fill(Qt.transparent)
            if layer.fill is not None:
                paper = QPainter(image)
                self._paint_layer_fill(paper, layer, view)
                paper.end()
            work.append([layer, image, marks, 0, width, height, view])
        total = sum(len(item[2]) for item in work) or 1
        busy = getattr(self, '_busy_line', None)

        def finish():
            self._settle_job = None             # done: nothing under way any more
            for layer, image, marks, _done, width, height, view in work:
                key, fixed = self._layer_raster_key(width, height, view, len(marks), marks)
                layer.raster = {'key': key, 'image': image, 'count': len(marks),
                                'last': marks[-1][1] if marks else None,
                                'fixed': fixed, 'view_tf': self._layer_view_transform(view)}
            self._view_in_motion = False
            if busy is not None and busy.isVisible():
                busy.show_progress(1.0)
            if self.current_image:
                self._settled_frame()
            self._hide_gpu_view()           # the plain canvas is there now, for this view
            if busy is not None:
                busy.hide()

        def step():
            if self._settle_job is not job:
                return                          # moved again: a new settle follows
            start = time.perf_counter()
            for item in work:
                layer, image, marks, done, width, height, view = item
                while done < len(marks):
                    if self._keeps_step_at(done, len(marks)):
                        # Kept for undo: the next few undos are a copy.
                        self._keep_raster_step(
                            layer, self._layer_raster_key(width, height, view, len(marks), marks)[0],
                            marks, done, image)
                    painter = QPainter(image)
                    self._paint_layer_marks(painter, marks[done:done + 1], *view)
                    painter.end()
                    done += 1
                    item[3] = done
                    if time.perf_counter() - start > self._SETTLE_SLICE_S:
                        # Taking a while: the line at the bottom of the status
                        # bar says so, and how far it got.
                        if busy is not None and time.perf_counter() - started > self._BUSY_AFTER_S:
                            busy.show_progress(sum(i[3] for i in work) / total)
                        QTimer.singleShot(0, step)
                        return
            finish()

        step()

    def _sheet_unrotated(self):
        """(w, h) of the picture (◧ the sheet) as marks are stored, unturned."""
        pic = self.original_pixmap
        if self.rotation_angle in (90, 270):
            return pic.height(), pic.width()
        return pic.width(), pic.height()

    def _canvas_geometry(self, marks, room=False):
        """(QRect in picture coords, scale) of a layer image holding *marks*:
        the picture, and whatever is painted past its edges."""
        from random_image_viewer.drawing import transform as mark_transform
        uw, uh = self._sheet_unrotated()
        area = QRectF(0, 0, uw, uh)
        drawn = self._paint_bounds(marks)
        if not drawn.isEmpty():
            area = area.united(drawn.adjusted(-4, -4, 4, 4))
        rect = area.toAlignedRect()
        k = self._canvas_scale_for(rect)
        if room:
            # Growing: room around it, so the next strokes past the edge
            # fit too - but never so much that it would be coarser.
            pad = int(max(128, 0.12 * max(uw, uh)))
            while pad >= 32:
                padded = rect.adjusted(-pad, -pad, pad, pad)
                if self._canvas_scale_for(padded) >= k - 1e-9:
                    return padded, k
                pad //= 2
        return rect, k

    def _canvas_reach(self):
        """How far past the sheet a spray stroke's cloud grows a layer image."""
        uw, uh = self._sheet_unrotated()
        m = self._CANVAS_REACH * max(uw, uh)
        return QRectF(-m, -m, uw + 2 * m, uh + 2 * m)

    def _paint_bounds(self, marks):
        """What a layer image must hold of *marks* (picture coords): all of
        their paint, wherever it is - but a 🌫 spray stroke only as far as
        _canvas_reach. Its bounds are its whole cloud (thousands of px, mostly
        empty), which grew the image to 5550 x 5406 and, to stay in the size
        limits, made the whole layer coarser (0.69 px per picture px). Limiting
        every mark the same cut off paint painted far past the sheet (a hard
        edge, other layers going on past it)."""
        spray, other = [], []
        for kind, mark in marks:
            texture = str(getattr(mark, 'texture', '') or '') if kind == 'free_stroke' else ''
            (spray if texture.startswith(brushes.SPRAY) else other).append((kind, mark))
        area = mark_transform.bounds(other) if other else QRectF()
        if spray:
            cloud = mark_transform.bounds(spray).intersected(self._canvas_reach())
            if not cloud.isEmpty():
                area = cloud if area.isEmpty() else area.united(cloud)
        return area

    def _canvas_scale_for(self, rect):
        w, h = max(1.0, rect.width()), max(1.0, rect.height())
        k = min(self._canvas_top_scale(), self._CANVAS_MAX_SIDE / max(w, h),
                math.sqrt(self._CANVAS_MAX_PIXELS / (w * h)))
        return max(0.05, k)

    def _canvas_top_scale(self):
        """The finest a layer image is made: 1.25 picture px - or as fine as
        the screen shows the picture fitted, in its real pixels, where that
        is finer. On a 4K screen at 150 % a sketch is shown ~1.9 screen px
        per picture px: at 1.25 the paint was stretched 1.5x on its way to
        the screen - the soft look next to HeavyPaint. Now one paint pixel
        lands on one screen pixel at fit (the size limits still apply)."""
        top = self._CANVAS_MAX_SCALE
        try:
            dpr = self.image_label.devicePixelRatioF()
            top = max(top, self._fitted_scale() * dpr)
            if self._is_sketch():
                # 📝 a sketch of a chosen size (4K, A4 ...): painted in its own pixels, not the
                # screen's - as far as the size limits let it (6144 px, 30 MP)
                top = max(top, self._file_scale())
        except Exception:
            pass
        return min(self._CANVAS_TOP_SCALE, top)

    def _grown_canvas(self, layer, kept, need, k):
        """*kept* (a layer image) moved whole into a bigger one holding the
        picture area *need*, at the same scale *k*: a copy, not every mark
        laid again (seconds with a few hundred strokes, at every stroke past
        the edge). Its undo patches move with it. (image, rect, k).

        *kept* at another scale than *k* (a project's image saved finer than
        this screen needs: k 2.5 against 1.8): it grows at its own scale while
        that stays inside the size limits, else it is resampled once to *k*.
        Laid again from every stroke instead, one 👆 smudge line past the
        edge took 42 s (889 strokes) - and came out coarser."""
        old = QRectF(kept['rect'])
        need = QRectF(need).united(old)
        if abs(k - kept['k']) > 1e-9:
            kk = kept['k']
            w, h = need.width() * kk, need.height() * kk
            if kk > k and max(w, h) <= self._CANVAS_MAX_SIDE and w * h <= self._CANVAS_MAX_PIXELS:
                k = kk                      # (room to stay as fine as it is)
            else:
                return self._resampled_canvas(layer, kept, need, k)
        # Whole pixels of offset, so the old image is copied, not resampled -
        # an even number: the thickness map (half the size) moves whole
        # pixels too, and is copied the same way (see _update_height).
        step = max(1, round(1.0 / self._HEIGHT_SCALE))
        dx = step * max(0, math.ceil(((old.x() - need.x()) * k - 1e-6) / step))
        dy = step * max(0, math.ceil(((old.y() - need.y()) * k - 1e-6) / step))
        x, y = old.x() - dx / k, old.y() - dy / k
        rect = QRectF(x, y, need.right() - x, need.bottom() - y)
        w, h = self._canvas_view(rect, k)[:2]
        image = QImage(w, h, self._layer_format())
        image.fill(Qt.transparent)
        painter = QPainter(image)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.drawImage(dx, dy, kept['image'])
        painter.end()
        for patch in getattr(layer, 'canvas_patches', None) or []:
            patch['box'] = patch['box'].translated(dx, dy)
        return image, rect, k

    def _resampled_canvas(self, layer, kept, need, k):
        """*kept* drawn into a new layer image of picture area *need* at scale
        *k* (smooth resampling: milliseconds, where laying every stroke again
        took seconds). Its undo patches are at the old scale, so they go -
        an undo past this lays the layer again."""
        rect = QRectF(need)
        w, h = self._canvas_view(rect, k)[:2]
        image = QImage(w, h, self._layer_format())
        image.fill(Qt.transparent)
        old = QRectF(kept['rect'])
        target = QRectF((old.x() - rect.x()) * k, (old.y() - rect.y()) * k,
                        old.width() * k, old.height() * k)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.drawImage(target, kept['image'], QRectF(kept['image'].rect()))
        painter.end()
        layer.canvas_patches = []
        return image, rect, k

    def _canvas_view(self, rect, k):
        """The _paint_marks view tuple that lays picture coords into a layer
        image of *rect* at *k* (turns and flips off while laying)."""
        uw, uh = self._sheet_unrotated()
        return (max(1, math.ceil(rect.width() * k)), max(1, math.ceil(rect.height() * k)),
                QSize(uw, uh), k, k, -rect.x() * k, -rect.y() * k)

    def _laying_canvas(self, k):
        """Context: marks laid into a layer image - unturned, unflipped, pen
        widths in picture pixels (see _paint_layer_marks)."""
        from contextlib import contextmanager

        @contextmanager
        def ctx():
            saved = (self.rotation_angle, self.flipped_h, self.flipped_v, self._canvas_k, self._canvas_fit)
            fit = self._fitted_scale()
            self.rotation_angle, self.flipped_h, self.flipped_v = 0, False, False
            self._canvas_k, self._canvas_fit = k, fit
            try:
                yield
            finally:
                (self.rotation_angle, self.flipped_h, self.flipped_v,
                 self._canvas_k, self._canvas_fit) = saved
        return ctx()

    def _fitted_scale(self):
        """Screen pixels per picture pixel with the picture fitted (zoom 1)."""
        try:
            pic = self.original_pixmap
            fitted = pic.size().scaled(self.image_label.size(), Qt.KeepAspectRatio)
            return max(1e-3, fitted.width() / max(1, pic.width()))
        except Exception:
            return 1.0

    def _view_scale(self):
        """Screen pixels per picture pixel now."""
        try:
            return max(1e-3, self._fx_view_params()[1])
        except Exception:
            return 1.0

    def _card_ahead_wanted(self, trail, blend=None, blended=False):
        """Whether the stroke ending now can be laid into its layer on the card.
        *blend*: a Blend stroke's (brushes.SmearStroke, worked on the card) -
        kept as its pixels, they are laid there likewise (_bake_blend_stroke).
        What turned it away, when it cannot: self._card_ahead_why (the audit shows it)."""
        why = self._card_ahead_reason(trail, blend, blended)
        self._card_ahead_why = why
        return why is None

    def _card_ahead_reason(self, trail, blend=None, blended=False):
        """None: the stroke ending now can be laid on the card; else what stops it.
        *blended*: a brush in a blend mode (Multiply ...) - kept as the pixels it made
        of what was under it, they are laid there (_bake_brush_blend)."""
        try:
            gflat = self.__dict__.get('_gpu_flat')
            gpu = self.__dict__.get('_gpu_canvas')
            layer = self.active_layer
            if blend is not None:
                # (Blend, Pick, Smudge, 🌊 Smear, 🧊 Push: all worked on the card - drag_gl -
                # and kept as the pixels their preview there holds. Not one on its layer
                # alone: that takes paint out of the layer as well - its cut, in memory)
                if (type(blend) not in (brushes.SmearStroke, brushes.SmudgeStroke, brushes.DragStroke,
                                        brushes.PushStroke)
                        or getattr(blend, '_gl', None) is None
                        or getattr(blend, 'backdrop', None) is not None
                        or trail.settings['mode'] not in brushes.BLENDING + ('smudge', 'smear', 'push')):
                    return 'not a Blend stroke worked on the card'
            elif gflat is None or getattr(gflat, 'overlay_fbo', None) is None:
                return 'no stroke buffer on the card'
            if (gpu is None
                    or not self.__dict__.get('_gpu_display') or not getattr(gpu, 'active', False)
                    or getattr(gpu, 'failed', False) or getattr(gpu, '_lay_failed', False)
                    or not hasattr(gpu, 'lay_on_card') or os.environ.get('OVA_NO_CARD_AHEAD')
                    or self.__dict__.get('_card_ahead_failed')):
                return 'the GPU canvas is not the display'
            # 🧽 the eraser's rub: taken out of the layer there (_card_lay) - it does not
            # run on a wet canvas, and a knife's ridges are nothing to it
            erase = blend is None and trail.settings['mode'] == 'erase'
            if ((blend is None and trail.settings['mode'] not in ('paint', 'erase'))
                    or (self.__dict__.get('_bb_under') is not None) != bool(blended)
                    or (blended and erase)
                    or self.__dict__.get('_pending_clip') or self._sel_hidden
                    or (blend is None and not erase and self._wet_applies(trail.texture.path))    # (paint runs on a wet canvas: a Blend stroke does not)
                    or self.rotation_angle or self.flipped_h or self.flipped_v):
                return 'mode, brush blend, a shape run over, a hidden selection, a wet canvas or a turned view'
            kept = layer.raster if (layer.raster or {}).get('canvas') else None
            if kept is None or not isinstance(kept.get('key'), tuple):
                return 'the layer has no image yet'
            ahead = getattr(layer, 'card_ahead', None) or []
            marks = [(k, m) for k, m in self._ordered_marks(layer) if not self._is_guide(k, m)]
            if kept['count'] + len(ahead) != len(marks) or not self._card_same(layer, kept, marks):
                return 'memory and the card are not at the same strokes'
            if len(ahead) >= self._CARD_AHEAD_MAX or sum(
                    m.pending['bytes'] for l in self.layers for m in (getattr(l, 'card_ahead', None) or [])
                    if m.pending) > self._CARD_AHEAD_BYTES:
                return 'too many strokes ahead'
            if layer.impasto:
                hm = getattr(layer, 'height_map', None)
                # (🔪 a knife too: its ridges are found on the card as memory found them - _LAY_FRAG)
                if (hm is None or hm.get('packed') is None
                        or hm['count'] != kept['count'] or hm['key'] != kept['key']
                        or hm['canvas'] != (kept['image'].cacheKey() >> 32)):
                    return "the thickness map is not at the layer's strokes"
            return None
        except Exception as e:
            print(f"🎮 stroke on the card ahead of memory: not this one ({e!r})")
            return 'error: %r' % (e,)

    def _card_same(self, layer, kept, marks):
        """*layer*'s strokes on the card ahead of memory are exactly the marks
        its image does not hold yet, in order, laid into this very image."""
        ahead = getattr(layer, 'card_ahead', None) or []
        tail = marks[kept['count']:]
        serial = kept['image'].cacheKey() >> 32
        if not (len(tail) == len(ahead) and all(m is a for (_k, m), a in zip(tail, ahead))
                and all(a.pending is not None and a.pending.get('serial') == serial for a in ahead)):
            return False
        # ... and the card's textures still are what those strokes left: each laid on
        # what the one before left, the last one's number the texture's now (a texture
        # sent up whole from memory in between has none of them)
        gpu = self.__dict__.get('_gpu_canvas')
        if not ahead:
            return True
        if gpu is None or not hasattr(gpu, 'card_rev'):
            return False
        hm = getattr(layer, 'height_map', None) if layer.impasto else None
        for rev, prev, image in (('rev', 'prev', kept['image']),
                                 ('hrev', 'hprev', hm.get('packed') if hm is not None else None)):
            if image is None:
                if rev == 'hrev' and any(a.pending.get('hrev') is not None for a in ahead):
                    return False
                continue
            if rev == 'hrev' and any(a.pending.get('hserial') != (image.cacheKey() >> 32) for a in ahead):
                return False
            if gpu.card_rev(image) != ahead[-1].pending.get(rev):
                return False
            if any(b.pending.get(prev) != a.pending.get(rev) for a, b in zip(ahead, ahead[1:])):
                return False
        return True

    def _card_lay(self, layer, stroke):
        """*stroke* (just drawn, kept on the card: its .pending) laid into
        *layer*'s texture, its relief into the thickness map's. False when it
        could not - nothing changed then (or what did is sent up again)."""
        gpu = self.__dict__.get('_gpu_canvas')
        pend = stroke.pending
        kept = layer.raster
        image, rect, k = kept['image'], kept['rect'], kept['k']
        # (a Blend stroke, kept as pixels: an ImageMark - its relief's stamps and tip)
        pixels = isinstance(stroke, dict)
        relief_of = (stroke.get('relief') or {}) if pixels else None
        stamps = (relief_of.get('stamps') or []) if pixels else stroke.stamps
        tip = relief_of.get('fill_tip', '') if pixels else getattr(stroke, 'texture', '')
        erase = (not pixels) and bool(getattr(stroke, 'erase', False))      # 🧽 its rub: taken out
        new = self._paint_bounds([('image' if pixels else 'free_stroke', stroke)])
        if new.isEmpty() or not QRectF(rect).contains(new):
            return False                # (past the image's edge: it grows, in memory)
        notes = (self.__dict__.get('_canvas_notes') or {}).get('canvas') or {}
        serial = image.cacheKey() >> 32
        note = notes.get(serial)
        back, ok = pend['to_screen'].inverted()
        if note is None or not ok:
            return False
        view = self._canvas_view(rect, k)
        with self._laying_canvas(k):
            to_display = self._mark_display_mapper(view[2], view[3], view[4], view[5], view[6])
            uw, uh = self._sheet_unrotated()
            tview = self._picture_to_display(to_display, uw, uh)
        box = pend['box']
        if pend.get('tex') is not None:
            # (the whole stroke buffer, as the card showed it: its corner in the buffer's px)
            to_image = QTransform.fromTranslate(pend['origin'].x(), pend['origin'].y()) * back * tview
            size = tuple(pend['size'])
            tex = pend['tex']
        else:
            to_image = QTransform.fromTranslate(box.x(), box.y()) * back * tview
            size = (box.width(), box.height())
            tex = pend['fbo'].texture()
        w_img, h_img = image.width(), image.height()
        hm = getattr(layer, 'height_map', None) if layer.impasto else None
        hnote = notes.get(hm['packed'].cacheKey() >> 32) if hm is not None else None
        if layer.impasto and hnote is None:
            return False
        sync, pend['sync'] = pend.get('sync'), None
        pend['prev'] = gpu.card_rev(image)
        pushed = None
        closed = self.__dict__.get('_plough_closed') if layer.impasto else None
        if closed is not None and closed.get('ctex') is not None and hm is not None and not erase:
            # ⛰ the paint it pushed, with its colour (the map's box, in this image's px)
            sx, sy = w_img / max(1, hm['packed'].width()), h_img / max(1, hm['packed'].height())
            b = closed['box']
            pushed = (closed['ctex'], QRect(int(b.x() * sx) - 2, int(b.y() * sy) - 2,
                                            int(math.ceil(b.width() * sx)) + 4, int(math.ceil(b.height() * sy)) + 4))
        laid = gpu.lay_on_card(image, note, tex, size, to_image, sync=sync, plough=pushed, erase=erase)
        if laid is None:
            return False
        pend['serial'], pend['laid'], pend['rev'] = serial, QRect(laid), gpu.card_rev(image)
        if layer.impasto and erase:
            # 🧽 the thickness goes with the paint: all of it levelled where the rub
            # covers, nothing laid over (as memory takes it out: _paint_height_each)
            pend['hprev'] = gpu.card_rev(hm['packed'])
            self._live_amount = None
            hbox = gpu.lay_on_card(hm['packed'], hnote, tex, size,
                                   to_image * QTransform.fromScale(self._HEIGHT_SCALE, self._HEIGHT_SCALE),
                                   relief=(1.0, 0.0, 0.0))
            if hbox is None:
                note['rects'] = list(note.get('rects') or []) + [QRect(laid)]   # (the colour back from memory)
                return False
            pend['hserial'], pend['hlaid'] = hm['packed'].cacheKey() >> 32, QRect(hbox)
            pend['hrev'] = gpu.card_rev(hm['packed'])
        elif layer.impasto:
            f = self._HEIGHT_STROKE * self._height_factor(stamps) * self._mark_body(stroke)
            edge = 0.0
            if tip == brushes.KNIFE and stamps:
                # 🔪 a knife: thicker, even along the stroke, ridges along the blade's
                # edges (as _lay_height_render's - on the card it was a flat slab)
                # (the blur that finds the ridges: a tenth of the blade, in the stroke's px)
                f = self._HEIGHT_STROKE * self._KNIFE_THICK * self._mark_body(stroke)
                edge = max(1.5, 0.10 * max(float(s[2]) for s in stamps)
                           * math.sqrt(abs(pend['to_screen'].determinant())))
            pend['hprev'] = gpu.card_rev(hm['packed'])
            # ⛰ where the brush passed again, and the heap where it lifted
            amount = None
            lived, self._live_amount = self.__dict__.get('_live_amount'), None
            if lived is not None:
                # (only the one kept while this very stroke was drawn)
                drawn = getattr(lived[0], 'stamps', None) or []
                if not (stamps and len(drawn) == len(stamps)
                        and tuple(drawn[0][:3]) == tuple(stamps[0][:3])):
                    lived = None
            field = self._mark_amount(stroke, live=lived[1] if lived is not None else None)
            to_map = tview * QTransform.fromScale(self._HEIGHT_SCALE, self._HEIGHT_SCALE)
            from_map, ok = to_map.inverted()
            if field is not None and ok:
                amount = self._amount_spec(field, from_map)
                if 'comb' in amount:
                    amount['combW'] = amount['size'] * math.sqrt(abs(to_map.determinant()))
            closed = self.__dict__.get('_plough_closed')
            rtex, rsize, r_to_image = tex, size, to_image
            if pend.get('relief_tex') is not None:
                # (a brush blend: the colour is what it made of what was under it - its
                # relief is the stroke's own picture, kept on the card beside it)
                rtex, rsize, at = pend['relief_tex']
                r_to_image = QTransform.fromTranslate(at.x(), at.y()) * back * tview
            hbox = gpu.lay_on_card(hm['packed'], hnote, rtex, rsize,
                                   r_to_image * QTransform.fromScale(self._HEIGHT_SCALE, self._HEIGHT_SCALE),
                                   plough=(closed['tex'], closed['box']) if closed is not None else None,
                                   relief=(min(1.0, f * self._HEIGHT_LEVEL / self._HEIGHT_STROKE), min(1.0, f),
                                           edge),
                                   amount=amount)
            if hbox is None:
                note['rects'] = list(note.get('rects') or []) + [QRect(laid)]   # (the colour back from memory)
                return False
            pend['hserial'], pend['hlaid'] = hm['packed'].cacheKey() >> 32, QRect(hbox)
            pend['hrev'] = gpu.card_rev(hm['packed'])
        layer.card_ahead = list(getattr(layer, 'card_ahead', None) or []) + [stroke]
        timer = self.__dict__.get('_card_timer')
        if timer is None:
            timer = self._card_timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._card_tick)
        timer.start(self._CARD_CATCH_UP_MS)
        return True

    def _card_render(self, mark):
        """A stroke kept on the card (its .pending) read back: its .render, as a
        pen-up made it before. None when it cannot."""
        pend, mark.pending = mark.pending, None
        if isinstance(mark, dict):
            return None         # (a Blend stroke: its pixels are in memory already - mark['image'])
        if pend is None:
            return mark.render
        try:
            from random_image_viewer.drawing import gpu_paint
            from random_image_viewer.drawing.gpu_flat import read_kept
            g = gpu_paint.shared()
            if pend.get('sync') is not None:
                g.current()
                g.delete_sync(pend['sync'])
            image = read_kept(g, pend['fbo'])
            mark.render = (QTransform(pend['to_screen']), image, pend['box'].topLeft())
        except Exception as e:
            print(f"🎮 a stroke kept on the card could not be read back (laid from its stamps): {e!r}")
            self._card_ahead_failed = True
        finally:
            pend['fbo'] = None
        return mark.render

    def _card_catch_up(self, layer, kept, marks):
        """Memory catches up with the card for *layer*: its strokes ahead get
        their .render, _layer_canvas then lays them as ever. Where the card
        has paint memory will not get (a stroke undone before this), or not as
        it has it, those pieces are sent up again from memory."""
        ahead, layer.card_ahead = list(getattr(layer, 'card_ahead', None) or []), []
        layer.card_ahead = ahead
        self._plough_read_all()             # (the pushes kept on the card, before memory lays them)
        self._hair_read_all()               # (... and wet hairs' colours)
        same = (kept is not None and not self._sel_hidden and len(ahead) > 0
                and self._card_same(layer, kept, marks))
        layer.card_ahead = []
        notes = (self.__dict__.get('_canvas_notes') or {}).get('canvas') or {}
        if not same:
            for a in ahead:
                pend = a.pending
                if not pend:
                    continue
                for skey, bkey in (('serial', 'laid'), ('hserial', 'hlaid')):
                    entry = notes.get(pend.get(skey))
                    if entry is not None and pend.get(bkey) is not None:
                        entry['rects'] = list(entry.get('rects') or []) + [QRect(pend[bkey])]
        # (⛰ where each of them changed the card's thickness map: memory takes those
        # pieces from the card as they are - _update_height)
        hboxes = [QRect(a.pending['hlaid']) for a in ahead if a.pending and a.pending.get('hlaid') is not None]
        for a in ahead:
            self._card_render(a)
        if same:
            self._card_laid = (kept['image'].cacheKey() >> 32, len(ahead), hboxes)
        else:
            self.__dict__.pop('_card_laid', None)

    def _card_flush(self):
        """Memory catches up with the card now, every layer (before a save)."""
        self._plough_read_all()
        self._hair_read_all()
        for layer in self.layers:
            if getattr(layer, 'card_ahead', None):
                self._layer_canvas(layer, [(k, m) for k, m in self._ordered_marks(layer)
                                           if not self._is_guide(k, m)])

    def _card_tick(self):
        if (getattr(self, 'is_drawing_free_stroke', False) or getattr(self, '_view_in_motion', False)):
            self._card_timer.start(150)         # not while the pen is down
            return
        for layer in self.layers:
            if getattr(layer, 'card_ahead', None):
                try:
                    self._layer_canvas(layer, [(k, m) for k, m in self._ordered_marks(layer)
                                               if not self._is_guide(k, m)])
                except Exception as e:
                    import traceback
                    print(f"🎮 memory catching up with the card failed: {e!r}\n{traceback.format_exc()}")
                    layer.card_ahead = []
                    layer.raster = None
                    layer.canvas_patches = []
                    layer.height_map = None
                if any(getattr(l, 'card_ahead', None) for l in self.layers):
                    self._card_timer.start(0)   # one layer a turn
                return

    def _layer_canvas(self, layer, marks, ahead_ok=False):
        """*layer*'s paint (*marks*, guides left out) as its image in picture
        coordinates: (image, rect, k). Kept; new marks go onto it, undo takes
        a kept step or lays it again (see _lay_marks). *ahead_ok*: the caller
        draws the layer's texture on the card (the GPU canvas): where that is
        ahead of the image by strokes just drawn, the image as it is will do."""
        # 🌊 (a stroke whose paint still runs on the card is not in the image until
        # it is dry - _flow_hold: nothing of it laid, nothing read back, at its pen-up)
        while marks and self._flow_held(marks[-1][1]):
            marks = marks[:-1]
        if getattr(layer, 'card_ahead', None):
            kept0 = layer.raster if (layer.raster or {}).get('canvas') else None
            if (ahead_ok and kept0 is not None and not self._sel_hidden
                    and self._card_same(layer, kept0, marks)):
                return kept0['image'], kept0['rect'], kept0['k']
            self._card_catch_up(layer, kept0, marks)
        else:
            self.__dict__.pop('_card_laid', None)
        carded = self.__dict__.pop('_card_laid', None)
        hidden = self._sel_hidden
        if hidden:
            marks = [(kind, m) for kind, m in marks if id(m) not in hidden]
        pen = ((self.line_color.rgba(), self.line_thickness)
               if self._marks_follow_pen(marks) else ())
        kept = layer.raster if (layer.raster or {}).get('canvas') else None
        if (kept is not None and kept.get('key') == 'adopt' and marks and not kept.get('shifted')
                and (kept['k'] < 0.9 * self._canvas_geometry(marks)[1]
                     # (or cut short of its paint: saved while layer images
                     # stopped a quarter of the sheet past its edges)
                     or not QRectF(kept['rect']).adjusted(-2, -2, 2, 2).contains(
                         QRectF(self._canvas_geometry(marks)[0])))):
            # 💼 a project's image saved coarser than this screen shows it
            # (made at 1.25 before layer images followed the screen): laid
            # again from its strokes, once, at the finer scale
            kept = layer.raster = None
            layer.canvas_patches = []
        rect, k = (kept['rect'], kept['k']) if kept is not None else self._canvas_geometry(marks)
        uw, uh = self._sheet_unrotated()

        def key_for(rect, k):
            return ('canvas', uw, uh, rect.x(), rect.y(), rect.width(), rect.height(), round(k, 5),
                    *pen, self.line_antialiasing, self.pen_pressure_enabled,
                    frozenset(hidden) if hidden else None,
                    layer.fill.rgba() if layer.fill is not None else None)

        if kept is not None and kept.get('key') == 'adopt':
            # \U0001F4BC opened from a project: the image saved with it, as
            # this view's own (its undo patches with it)
            kept['key'] = key_for(rect, k)
            for patch in getattr(layer, 'canvas_patches', None) or []:
                if patch.get('key') == 'adopt':
                    patch['key'] = kept['key']
        if kept is not None and len(marks) > kept['count']:
            # Something new past the image's edge: a bigger image - the one
            # there moved into it when nothing else changed (see _grown_canvas).
            from random_image_viewer.drawing import transform as mark_transform
            new = self._paint_bounds(marks[kept['count']:])
            if not new.isEmpty() and not QRectF(rect).contains(new):
                need, k = self._canvas_geometry(marks, room=True)
                rect = need
                if (kept['key'] == key_for(kept['rect'], kept['k']) and layer.fill is None
                        and (not kept['count'] or marks[kept['count'] - 1][1] is kept['last'])):
                    grown = self._grown_canvas(layer, kept, need, k)
                    if grown is not None:
                        image, rect, k = grown
                        new_key = key_for(rect, k)
                        for patch in getattr(layer, 'canvas_patches', None) or []:
                            if patch['key'] == kept['key']:
                                patch['key'] = new_key
                        kept = dict(kept, image=image, rect=rect, key=new_key, k=k)
                        layer.raster = kept
        key = key_for(rect, k)
        view = self._canvas_view(rect, k)
        key_before = kept['image'].cacheKey() if kept is not None else None
        self.__dict__.pop('_undo_boxes', None)
        back = None
        if (kept is not None and kept['key'] == key and len(marks) < kept['count']
                and (self._keep_redo(layer, kept, marks, key) or True)):
            back = self._undo_patches(layer, kept, marks)
        if back is not None:
            # Undo: the patches the last marks covered, put back - not the
            # whole image laid again (2 s with a few hundred strokes; 18 s with a
            # thousand bristle strokes). Short of *marks* (no patch of the last
            # one's own): the few between laid again, each with its patch.
            image, done = kept['image'], back
            while done < len(marks) - 1:
                self._keep_patch(layer, key, kept, marks[:done + 1], done, rect, k, image)
                with self._laying_canvas(k):
                    self._lay_marks(layer, image, marks[:done + 1], done, view, key)
                done += 1
            if done < len(marks):
                self._keep_patch(layer, key, kept, marks, done, rect, k, image)
        elif (kept is not None and kept['key'] == key and kept['count'] <= len(marks)
                and (not kept['count'] or marks[kept['count'] - 1][1] is kept['last'])):
            image, done = kept['image'], kept['count']
            if done < len(marks):
                self._keep_patch(layer, key, kept, marks, done, rect, k, image)
        else:
            layer.canvas_patches = []
            step = self._raster_step_for(layer, key, marks)
            if step is not None:
                image, done = step['image'].copy(), step['count']
            else:
                image = QImage(view[0], view[1], self._layer_format())
                image.fill(Qt.transparent)
                done = 0
                if layer.fill is not None:
                    with self._laying_canvas(k):
                        paper = QPainter(image)
                        self._paint_layer_fill(paper, layer, view)
                        paper.end()
        laid_from = done
        if done < len(marks) and not self._redo_blit(image, marks, done, key):
            self.__dict__.pop('_refine_wanted', None)
            with self._laying_canvas(k):
                self._lay_marks(layer, image, marks, done, view, key)
        if kept is not None and image is kept['image']:
            # 🎮 Where it changed, for its texture on the graphics card.
            rects = list(self.__dict__.pop('_undo_boxes', None) or [])
            if laid_from < len(marks):
                rects.append(self._marks_canvas_box(marks[laid_from:], rect, k, image))
            # (🎮 the strokes laid now are on the card's copy already - _card_lay)
            on_card = (carded is not None and carded[0] == (key_before >> 32) and not rects[:-1]
                       and len(marks) - laid_from == carded[1])
            self._canvas_note(image, rects, key_before, skip='canvas' if on_card else None)
            self._height_on_card = {'count': carded[1], 'boxes': carded[2]} if on_card else False
        layer.raster = {'canvas': True, 'key': key, 'image': image, 'count': len(marks),
                        'last': marks[-1][1] if marks else None, 'rect': rect, 'k': k}
        if layer.impasto:
            self._update_height(layer, marks, rect, k, key, image)      # ⛰ its thickness, alongside
        self._height_on_card = False
        self._queue_refines(layer, key)
        return image, rect, k

    def _burn_render(self, painter, mark, render, view):
        """Lay *mark* into a layer image from its live render (screen
        pixels) through *view*. False when it cannot."""
        inv, ok = render[0].inverted()
        if not ok:
            return False
        burn = inv * view
        painter.save()
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.setTransform(burn, True)
        painter.drawImage(QPointF(render[2]), render[1])
        painter.restore()
        mark.render = None          # it is in the layer now: its screen picture not needed
        # (... but for its relief, on an impasto layer: _lay_height_render takes it from here)
        self._relief_render = (mark, render)
        scale_render = math.sqrt(abs(render[0].determinant()))
        scale_view = math.sqrt(abs(view.determinant()))
        exact = (abs(burn.m12()) < 1e-6 and abs(burn.m21()) < 1e-6
                 and scale_render >= scale_view * 0.98)
        if not exact and mark.stamps and getattr(mark, 'history', None) is None:
            self.__dict__.setdefault('_refine_wanted', []).append((mark, QTransform(view)))
        return True

    def _queue_refines(self, layer, key):
        """The strokes just burnt coarser than the layer: to lay again exactly.
        Off: the stroke laid again came out different (a hard grey rim round
        soft strokes, ~2 s after drawing them) and the work in the background
        competed with the pen. The burnt stroke - as it was seen while drawn -
        stays."""
        wanted = self.__dict__.pop('_refine_wanted', None)
        if not wanted or not self.__dict__.get('_refine_on', False):
            return
        jobs = [j for j in getattr(self, '_refine_jobs', []) if j['layer'] is not layer]
        mark, view = wanted[-1]     # only the newest can be put back (see _refine_valid)
        jobs.append({'layer': layer, 'mark': mark, 'key': key, 'view': view, 'work': None, 'done': 0})
        self._refine_jobs = jobs
        timer = getattr(self, '_refine_timer', None)
        if timer is None:
            timer = self._refine_timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._refine_tick)
        timer.start(150)

    def _refine_valid(self, job):
        """Its layer image unchanged since: the stroke still the last thing
        in it, its undo patch (the image before it) there."""
        kept = job['layer'].raster
        if not kept or not kept.get('canvas') or kept['key'] != job['key'] or kept['last'] is not job['mark']:
            return None
        patches = getattr(job['layer'], 'canvas_patches', None) or []
        if not patches:
            return None
        patch = patches[-1]
        if patch['key'] != job['key'] or patch['count'] != kept['count'] - 1:
            return None
        return kept, patch

    def _refine_tick(self):
        jobs = getattr(self, '_refine_jobs', None)
        if not jobs:
            return
        timer = self._refine_timer
        if (getattr(self, 'is_drawing_free_stroke', False) or getattr(self, '_view_in_motion', False)
                or getattr(self, '_settle_job', None) is not None):
            timer.start(120)        # not while painting or zooming
            return
        job = jobs[0]
        valid = self._refine_valid(job)
        if valid is None:
            jobs.pop(0)
            if jobs:
                timer.start(0)
            return
        kept, patch = valid
        mark, view = job['mark'], job['view']
        try:
            if job['work'] is None:
                texture = brushes.load_texture(mark.texture)
                if texture is None or getattr(texture, 'procedural', False):
                    jobs.pop(0)
                    return
                scale = math.sqrt(abs(view.determinant()))
                box = brushes._stamps_box(mark.stamps, view, scale).intersected(patch['box'])
                if box.isEmpty():
                    jobs.pop(0)
                    return
                if mark.flat:
                    work = brushes.flat_stroke(texture, box, None)
                else:
                    work = QImage(box.size(), QImage.Format_ARGB32_Premultiplied)
                    work.fill(Qt.transparent)
                job.update(work=work, box=box, texture=texture, image=kept['image'])
            if kept['image'] is not job['image']:
                jobs.pop(0)
                return
            stamps, box, work = mark.stamps, job['box'], job['work']
            started = time.perf_counter()
            while job['done'] < len(stamps) and time.perf_counter() - started < self._REFINE_SLICE_S:
                chunk = stamps[job['done']:job['done'] + self._REFINE_CHUNK]
                if mark.flat:
                    work.add(job['texture'], chunk, view)
                else:
                    p = QPainter(work)
                    p.translate(-box.x(), -box.y())
                    brushes.paint_stamps(p, job['texture'], chunk, view)
                    p.end()
                job['done'] += len(chunk)
            if job['done'] < len(stamps):
                timer.start(0)
                return
            # Laid exactly: the image before the stroke back, the stroke on it.
            stroke = work.compose(box) if mark.flat else work
            before = kept['image'].cacheKey()
            p = QPainter(kept['image'])
            p.setClipRect(patch['box'])
            p.setCompositionMode(QPainter.CompositionMode_Source)
            p.drawImage(patch['box'].topLeft(), patch['image'])
            p.setCompositionMode(QPainter.CompositionMode_SourceOver)
            p.drawImage(box.topLeft(), stroke)
            p.end()
            self._canvas_note(kept['image'], [QRect(patch['box'])], before)
            jobs.pop(0)
            if self.current_image:
                self.display_image(self.current_image)
        except Exception as e:
            print(f"🔥 Stroke refine skipped: {e}")
            jobs.pop(0)
        if jobs:
            timer.start(0)

    @staticmethod
    def _redo_sig(mark):
        """What *mark* holds, by identity: the pixels undo kept are only ever
        put back for the very mark they were taken from, unchanged. (A stroke
        on a wet canvas is taken off its layer and put back when its paint has
        run or bled - the same mark, now with that paint: its kept pixels were
        the stroke before it, and put back they left the layer without the
        stroke at all. Every stroke but a layer's first was lost so.)"""
        try:
            if isinstance(mark, dict):
                return tuple(sorted((str(k), id(v)) for k, v in mark.items()))
            names = [n for n in getattr(type(mark), '__slots__', ()) if n not in ('render', 'pending', 'wet_card')]
            return (len(mark) if hasattr(mark, '__len__') else 0,) + tuple(id(getattr(mark, n, None)) for n in names)
        except Exception:
            return object()         # (never equal: laid again)

    def _redo_forget(self, mark):
        """*mark* is about to change: what undo kept of it is not it any more."""
        for name in ('_redo_pixels', '_redo_heights'):
            store = self.__dict__.get(name)
            if store:
                store.pop(id(mark), None)

    def _keep_redo(self, layer, kept, marks, key):
        """Before undo takes the last mark off *kept* (a layer image): its
        pixels there, for redo."""
        try:
            last = kept.get('last')
            if kept['count'] != len(marks) + 1 or last is None:
                return
            patch = next((pt for pt in reversed(getattr(layer, 'canvas_patches', None) or [])
                          if pt['key'] == key and pt['count'] == len(marks)), None)
            if patch is None:
                return
            store = self.__dict__.setdefault('_redo_pixels', {})
            while len(store) >= self._REDO_KEPT:
                store.pop(next(iter(store)))
            store[id(last)] = (last, key, QRect(patch['box']), kept['image'].copy(patch['box']),
                               mark_transform.EDITS, self._redo_sig(last))
        except Exception as e:
            print(f"↷ redo's pixels not kept: {e!r}")

    def _redo_blit(self, image, marks, done, key):
        """marks[done:] is one mark whose pixels undo kept: put back. True when done."""
        store = self.__dict__.get('_redo_pixels')
        if not store or len(marks) - done != 1:
            return False
        mark = marks[-1][1]
        entry = store.pop(id(mark), None)
        if (entry is None or entry[0] is not mark or entry[1] != key or entry[4] != mark_transform.EDITS
                or entry[5] != self._redo_sig(mark) or not image.rect().contains(entry[2])):
            return False
        p = QPainter(image)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.drawImage(entry[2].topLeft(), entry[3])
        p.end()
        return True

    def _keep_redo_height(self, hm, marks, key):
        """As _keep_redo, for an impasto layer's thickness map."""
        try:
            n = len(marks)
            last = hm.get('last')
            if hm['count'] != n + 1 or last is None:
                return
            patch = next((pt for pt in reversed(hm.get('patches') or []) if pt['count'] == n), None)
            if patch is None:
                return
            store = self.__dict__.setdefault('_redo_heights', {})
            while len(store) >= self._REDO_KEPT:
                store.pop(next(iter(store)))
            store[id(last)] = (last, key, QRect(patch['box']), hm['image'].copy(patch['box']),
                               mark_transform.EDITS, hm['image'].size(), self._redo_sig(last))
        except Exception as e:
            print(f"↷ redo's relief not kept: {e!r}")

    def _redo_height_blit(self, img, marks, done, key):
        store = self.__dict__.get('_redo_heights')
        if not store or len(marks) - done != 1:
            return False
        mark = marks[-1][1]
        entry = store.pop(id(mark), None)
        if (entry is None or entry[0] is not mark or entry[1] != key or entry[4] != mark_transform.EDITS
                or entry[5] != img.size() or entry[6] != self._redo_sig(mark)
                or not img.rect().contains(entry[2])):
            return False
        p = QPainter(img)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.drawImage(entry[2].topLeft(), entry[3])
        p.end()
        return True

    def _keep_patch(self, layer, key, kept, marks, done, rect, k, image):
        """Before marks[done:] go onto *image*: the part of it they will
        cover, kept, so undo puts that back (as a paint program does)."""
        box = self._marks_canvas_box(marks[done:], rect, k, image)
        if box.isEmpty():
            return
        patches = getattr(layer, 'canvas_patches', None) or []
        patches.append({'key': key, 'count': done, 'last': marks[done - 1][1] if done else None,
                        'box': box, 'image': image.copy(box)})
        patches = patches[-self._PATCHES_KEPT:]
        layer.canvas_patches = patches
        total = sum(p['image'].sizeInBytes() for l in self.layers
                    for p in (getattr(l, 'canvas_patches', None) or []))
        while total > self._PATCHES_BYTES and patches:
            total -= patches.pop(0)['image'].sizeInBytes()      # the oldest go first

    def _marks_canvas_box(self, marks, rect, k, image):
        """The part of a layer image (*rect*, *k*) that *marks* paint into,
        with room for every stroke's width there: a round pen's width is
        kept in picture px (pic_width), wider than its screen thickness
        when drawn zoomed out - a box from the screen width left its edge
        out (undo left a rim; the graphics card's copy missed it)."""
        from random_image_viewer.drawing import transform as mark_transform
        area = mark_transform.bounds(marks)
        if area.isEmpty():
            return QRect()
        extra = 0.0
        for kind, mark in marks:
            if kind == 'free_stroke' and not getattr(mark, 'stamps', None):
                width = getattr(mark, 'pic_width', None) or getattr(mark, 'thickness', None) or 1
                extra = max(extra, width * 0.75)
            elif isinstance(mark, dict) and kind in ('free_line', 'fill') and (
                    kind == 'free_line' or mark.get('shape') == 'polyline'):
                width = (mark.get('pic_width') or (mark.get('thickness') or 1) / self._canvas_fit)
                extra = max(extra, width * 0.75)
        area = area.adjusted(-extra, -extra, extra, extra)
        for kind, mark in marks:
            pl = mark.get('plough') if isinstance(mark, dict) else getattr(mark, 'plough', None)
            if pl:
                # ⛰ the paint it pushed reaches past its stamps
                xs = [float(c[0]) for c in pl['corners'][:3]]
                ys = [float(c[1]) for c in pl['corners'][:3]]
                xs.append(xs[1] + xs[2] - xs[0])
                ys.append(ys[1] + ys[2] - ys[0])
                area = area.united(QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)))
        box = QRectF((area.x() - rect.x()) * k, (area.y() - rect.y()) * k,
                     area.width() * k, area.height() * k).toAlignedRect().adjusted(-4, -4, 4, 4)
        return box.intersected(image.rect())

    def _canvas_note(self, image, rects, before, skip=None):
        """🎮 *image* (a layer's own) changed in *rects* since cacheKey
        *before*: its texture on the graphics card gets just those (see
        GpuView._layer_texture). A change not noted breaks the chain of
        keys, and the whole image goes up again - never a stale copy."""
        # One record per GPU window (the canvas, the zoom window): each keeps
        # its own copy of the image. Shared, the zoom window (zooming with a
        # shape or gradient tool on) took the changes up into its copy and
        # marked them done - the canvas's copy stayed without them: gradients
        # gone on going back to the brush, back a stroke's box at a time.
        # *skip*: the GPU window ('canvas') whose copy has these changes already
        # (a stroke laid into it on the card - _card_lay): nothing to send it.
        for target, notes in (self.__dict__.get('_canvas_notes') or {}).items():
            entry = notes.get(image.cacheKey() >> 32)
            if entry is None:
                continue            # not on that card yet: it goes up whole
            if entry.get('key') != before:
                entry['all'] = True
            elif target == skip:
                pass
            else:
                entry['rects'] = list(entry.get('rects') or []) + [QRect(r) for r in rects if not r.isEmpty()]
                if len(entry['rects']) > 64:
                    entry['all'] = True
            entry['key'] = image.cacheKey()

    def _undo_patches(self, layer, kept, marks):
        """*layer*'s image back towards *marks* (fewer than it holds) by putting
        back the patches kept before the ones gone: the count of marks it then
        holds - *marks*' own, or fewer when the last of them has no patch of
        its own (strokes caught up from the graphics card together share one:
        the caller lays the few between again). None when it cannot (then it
        is all laid again)."""
        patches = getattr(layer, 'canvas_patches', None) or []
        want = len(marks)
        need = []
        for p in reversed(patches):
            if p['key'] != kept['key'] or p['count'] > kept['count']:
                break
            if need and p['count'] >= need[-1]['count']:
                break               # (not a run back in time: stop)
            need.append(p)
            if p['count'] <= want:
                break
        if not need:
            return None
        got = need[-1]['count']
        if (got > want or want - got > self._UNDO_NEAR
                or (got and (got > len(marks) or marks[got - 1][1] is not need[-1]['last']))):
            return None
        painter = QPainter(kept['image'])
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        for p in need:                      # newest first, back to *want*
            painter.drawImage(p['box'].topLeft(), p['image'])
        painter.end()
        self._undo_boxes = [QRect(p['box']) for p in need]
        layer.canvas_patches = patches[:len(patches) - len(need)]
        return got
