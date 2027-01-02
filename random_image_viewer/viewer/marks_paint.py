"""Laying the marks of the layers: lines, strokes, erasing, the brush along a shape.

A part of the main window (RandomImageViewer inherits MarksPaintMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import math
import time

from PySide6.QtGui import QPixmap, QPainter, QColor, QPen, QTransform, QImage, QPolygonF
from PySide6.QtCore import Qt, QSize, QRect, QRectF, QPointF, QPoint
from random_image_viewer.drawing.layers import BLEND_MODES
from random_image_viewer.drawing import brushes
from random_image_viewer.viewer.window_parts import _shift_between, RulerLine


class MarksPaintMixin:
    def _compute_line_transform(self):
        """Compute scaling and offset for mapping original image coords to current displayed pixmap.
        Returns dict with scale_x, scale_y, draw_x, draw_y. Now supports rotation and flips."""
        try:
            if not hasattr(self, 'original_pixmap') or not self.original_pixmap:
                return None
            if not self.image_label or not self.image_label.pixmap():
                return None
            
            original_size = self.original_pixmap.size()
            label_size = self.image_label.size()
            zoom_factor = getattr(self.image_label, 'zoom_factor', 1.0)
            
            # original_pixmap has already had the rotation applied, so its size
            # *is* the display reference. Swapping it here (as this used to do)
            # produced a width measured on the rotated image divided by the
            # unrotated one, which put annotations on a 90/270 image at a
            # different scale than display_image used for the very same marks.
            display_reference_size = original_size
            
            # Base scaled size at 100% (aspect fit) using the correct reference dimensions
            base_scaled = display_reference_size.scaled(label_size, Qt.KeepAspectRatio)
            zoomed_width = int(base_scaled.width() * zoom_factor)
            zoomed_height = int(base_scaled.height() * zoom_factor)
            draw_x = (label_size.width() - zoomed_width) // 2 + int(getattr(self.image_label, 'pan_offset_x', 0))
            draw_y = (label_size.height() - zoomed_height) // 2 + int(getattr(self.image_label, 'pan_offset_y', 0))
            scale_x = zoomed_width / original_size.width() if original_size.width() else 1.0
            scale_y = zoomed_height / original_size.height() if original_size.height() else 1.0
            return {
                'scale_x': scale_x,
                'scale_y': scale_y,
                'draw_x': draw_x,
                'draw_y': draw_y,
                'zoomed_width': zoomed_width,
                'zoomed_height': zoomed_height
            }
        except Exception as e:
            print(f"_compute_line_transform error: {e}")
            return None
    # ───────────── Annotation painting (single source of truth) ─────────────
    #
    # Every mark the user makes is stored in original-image coordinates and
    # painted on top of the processed picture. Rotation, flips, scale and the
    # letterbox offset all have to be re-applied here, and that math used to be
    # copy-pasted into fifteen render blocks across _fast_line_update(),
    # display_image() and _smart_zoom_display(). The helpers below are the one
    # place it lives now, so a new mark type only has to be taught once.

    def _mark_display_mapper(self, original_size, scale_x, scale_y, offset_x, offset_y):
        """Return f(x, y) mapping original-image coords to display coords."""
        rot = self.rotation_angle
        flip_h = self.flipped_h
        flip_v = self.flipped_v
        # Marks are stored against the *unrotated* picture, but original_size is
        # the already-rotated pixmap, so un-swap it before using it to mirror.
        # Getting this wrong flips around the short edge on a 90/270 image.
        if rot in (90, 270):
            unrot_w, unrot_h = original_size.height(), original_size.width()
        else:
            unrot_w, unrot_h = original_size.width(), original_size.height()

        def to_display(x, y):
            fx = (unrot_w - x) if flip_h else x
            fy = (unrot_h - y) if flip_v else y
            if rot == 90:
                return int((unrot_h - fy) * scale_x) + offset_x, int(fx * scale_y) + offset_y
            if rot == 180:
                return int((unrot_w - fx) * scale_x) + offset_x, int((unrot_h - fy) * scale_y) + offset_y
            if rot == 270:
                return int(fy * scale_x) + offset_x, int((unrot_w - fx) * scale_y) + offset_y
            return int(fx * scale_x) + offset_x, int(fy * scale_y) + offset_y

        return to_display

    def _ordered_marks(self, layer):
        """Yield ``(kind, payload)`` for every mark of *layer* in the order it was made.

        ``_undo_stack`` already records the kind of each mark chronologically
        (it is what Ctrl+Z walks), so replaying it alongside a per-kind cursor
        recovers true creation order across all types. If the stack and the
        lists ever disagree — an older session, or a mark added without a stack
        entry — whatever is left over is emitted afterwards in list order, so
        nothing is silently dropped.
        """
        marks = layer.marks
        buckets = {
            'line': list(marks['drawn_lines']),
            'hline': list(marks['drawn_horizontal_lines']),
            'free_line': list(marks['drawn_free_lines']),
            'free_stroke': list(marks['drawn_free_strokes']),
            'fill': list(marks['drawn_fills']),
            'image': list(marks['drawn_images']),
            'erase': list(marks['erase_strokes']),
        }
        cursor = {k: 0 for k in buckets}
        for kind in marks['_undo_stack']:
            items = buckets.get(kind)
            if items is None:
                continue  # anything this painter does not draw
            i = cursor[kind]
            if i < len(items):
                cursor[kind] = i + 1
                yield kind, items[i]
        for kind, items in buckets.items():
            for item in items[cursor[kind]:]:
                yield kind, item

    def _paint_marks(self, painter, canvas_width, canvas_height, original_size,
                     scale_x, scale_y, offset_x=0, offset_y=0, which=None):
        """Paint every visible layer onto *painter*, bottom to top.

        Each layer goes through a transparent image of the painter's device,
        which is then blended on as one piece. On screen that image is kept (see
        _layer_image), so a drawing costs the same however much of it there is.
        A caller that paints scaled (the crop does) gets a one-off image with
        its transform, or none where the layer needs none. *which*: only the
        layers it accepts (a callable) - those under or over the effects.
        """
        view = (canvas_width, canvas_height, original_size, scale_x, scale_y, offset_x, offset_y)
        # The canvas under the picture, where the hidden picture would be -
        # under every layer. Effects treat it like the picture.
        sheet = self._under_sheet_layer()
        if sheet is not None and (which is None or which(sheet)) and not self._export_no_paper:
            self._paint_layer_fill(painter, sheet, view)
        if not self.lines_visible:
            return
        on_screen = painter.worldTransform().isIdentity() and not self._exporting
        # 🖼 Picture hidden: the layers blend with each other (Overlay on the
        # painting below), on a transparent stack that then goes over the
        # flat background as it is - blending with a black background would
        # swallow a Multiply layer whole.
        target = painter
        stack = None
        if not self.image_visible and any(
                layer.visible and layer.blend != 'Normal' and layer.has_content()
                for layer in self.layers if which is None or which(layer)):
            device = painter.device()
            stack = QImage(device.width(), device.height(), self._stack_format(device))
            stack.fill(Qt.transparent)
            painter = QPainter(stack)
            painter.setRenderHints(target.renderHints())
            painter.setWorldTransform(target.worldTransform())
        try:
            self._paint_layer_stack(painter, view, on_screen, which, blend=stack is not None)
        finally:
            if stack is not None:
                painter.end()
                target.save()
                target.resetTransform()
                target.drawImage(0, 0, stack)
                target.restore()

    @staticmethod
    def _stack_format(device):
        """The format of a layer laid for *device*: 16 bits a channel when the
        device is (a file saved that deep, see _render_sheet_part), else 8."""
        deep = QImage.Format_RGBA64_Premultiplied
        return deep if (isinstance(device, QImage) and device.format() == deep) \
            else QImage.Format_ARGB32_Premultiplied

    def _paint_layer_stack(self, painter, view, on_screen, which, blend):
        """The layers of _paint_marks, bottom to top. *blend*: their blend
        modes apply even with the picture hidden (painting on a stack)."""
        canvas_width, canvas_height, original_size, scale_x, scale_y, offset_x, offset_y = view
        for layer in self.layers:
            if not layer.visible or not layer.has_content():
                continue
            if which is not None and not which(layer):     # see _fx_composite
                continue
            erasing = layer is self.active_layer and self.current_erase_stroke
            rubbing = (self._live_rub_image(painter.device()) if on_screen
                       and layer is self.active_layer else None)
            # 💾 for a file (or a small picture of the canvas): the layer's own image -
            # the painting as it stands - brought to that size, when the file is no finer
            # than it. Every stroke laid again for it took 20-84 s with a few hundred.
            kept = (self._file_layer_from_canvas(layer, painter, view)
                    if not on_screen and not erasing else None)
            height = None
            if not on_screen and layer.is_plain() and not erasing and not self._tooth_on():
                if kept is not None:
                    painter.save()
                    painter.resetTransform()
                    painter.drawImage(0, 0, kept[0])
                    painter.restore()
                else:
                    self._paint_layer_marks(painter, self._ordered_marks(layer), *view)
                continue
            device = painter.device()
            if on_screen:
                image = self._layer_image(layer, device, view)
            elif kept is not None:
                image, height = kept
            else:
                image = QImage(device.width(), device.height(), self._stack_format(device))
                image.fill(Qt.transparent)
                layer_painter = QPainter(image)
                layer_painter.setWorldTransform(painter.worldTransform())
                if layer.fill is not None and not self._export_no_paper:
                    self._paint_layer_fill(layer_painter, layer, view)
                self._paint_layer_marks(layer_painter, self._ordered_marks(layer), *view)
                layer_painter.end()
            if erasing:
                # Live, so on a copy: the stroke is not a mark until it ends.
                image = image.copy()
                layer_painter = QPainter(image)
                layer_painter.setWorldTransform(painter.worldTransform())
                self._paint_erase_stroke(
                    layer_painter, self.current_erase_stroke,
                    self._mark_display_mapper(original_size, scale_x, scale_y, offset_x, offset_y),
                    scale_x)
                layer_painter.end()
            if rubbing is not None:
                # 🧽 An erase brush stroke being drawn: what it has laid so
                # far (screen space, like the view) takes this layer's paint
                # away - on a copy, it is not a mark until the pen lifts.
                image = image.copy()
                layer_painter = QPainter(image)
                layer_painter.setCompositionMode(QPainter.CompositionMode_DestinationOut)
                layer_painter.setOpacity(getattr(self, '_live_ink_alpha', 1.0))   # the pen's transparency
                layer_painter.drawImage(0, 0, rubbing)
                layer_painter.end()
            if layer.impasto and not erasing and rubbing is None and self._exporting:
                # ⛰ 💾 lit from the paint's thickness laid again at the file's
                # size, as on screen - lit from its colours instead (the old
                # way), every stepped edge of the paint became a lit ridge
                image = self._impasto_export(layer, image, view, painter.worldTransform(), height=height)
            elif layer.impasto and not erasing and rubbing is None:
                # ⛰ Lit as relief (cached; erasing shows it flat until done).
                image = self._impasto_layer(layer, image, view, painter.worldTransform())
            if not on_screen:
                # 🧵 for a file: thin paint on the threads, at the file's size
                # (on screen _layer_image has done it)
                image = self._tooth_device(image, self._layer_view_transform(view) * painter.worldTransform())
            painter.save()
            painter.resetTransform()
            painter.setOpacity(layer.opacity / 100)
            # With the picture hidden there is only the flat background to blend
            # with, and a black one would swallow a Multiply layer whole.
            if self.image_visible or blend:
                painter.setCompositionMode(BLEND_MODES[layer.blend])
            painter.drawImage(0, 0, image)
            painter.restore()

    _FILE_FROM_CANVAS_UP = 1.1      # a file up to this much finer than the layer's image is made of it

    def _file_layer_from_canvas(self, layer, painter, view):
        """💾 *layer* for a file, from its own image (_layer_canvas) instead of
        its strokes laid again: (its image the device's size, its thickness map
        for _impasto_export or None) - or None: the file is finer than the
        image, the image does not hold just the layer's marks, the paper is
        to be left out. What is saved is then what was painted, pixel for
        pixel brought to the file's size - and made in a moment."""
        try:
            if self._sel_hidden or (layer.fill is not None and self._export_no_paper):
                return None
            marks = list(self._ordered_marks(layer))
            paint = [(kind, m) for kind, m in marks if not self._is_guide(kind, m)]
            guides = [(kind, m) for kind, m in marks if self._is_guide(kind, m)]
            if not paint:
                return None
            kept = layer.raster if (layer.raster or {}).get('canvas') else None
            if kept is None and not getattr(layer, 'card_ahead', None):
                return None                 # (no image of its own yet: not made for this)
            canvas, rect, k = self._layer_canvas(layer, paint)
            world = painter.worldTransform()
            device = painter.device()
            w, h = device.width(), device.height()
            to_picture = QTransform()
            to_picture.translate(rect.x(), rect.y())
            to_picture.scale(1.0 / k, 1.0 / k)
            tf = to_picture * self._layer_view_transform(view) * world
            if (abs(tf.m12()) > 1e-6 or abs(tf.m21()) > 1e-6 or tf.m11() <= 0 or tf.m22() <= 0
                    or max(tf.m11(), tf.m22()) > self._FILE_FROM_CANVAS_UP):
                return None
            image = self._image_through(canvas, tf, w, h, self._stack_format(device))
            if guides:
                p = QPainter(image)
                p.setWorldTransform(world)
                self._paint_layer_marks(p, guides, *view)
                p.end()
            height = None
            if layer.impasto and self._exporting:
                hm = getattr(layer, 'height_map', None)
                if (hm is None or hm.get('count') != len(paint) or hm.get('key') != (layer.raster or {}).get('key')
                        or hm.get('canvas') != (canvas.cacheKey() >> 32)):
                    return None
                share = 1.0 if w * h <= self._EXPORT_HEIGHT_FULL else 0.5
                hs = self._HEIGHT_SCALE
                htf = QTransform.fromScale(1.0 / hs, 1.0 / hs) * tf * QTransform.fromScale(share, share)
                height = self._image_through(hm['image'], htf, max(1, math.ceil(w * share)),
                                             max(1, math.ceil(h * share)), QImage.Format_RGBA64_Premultiplied)
            return image, height
        except Exception as e:
            print(f"\U0001F4BE a layer for a file not taken from its image (laid again): {e!r}")
            return None

    @staticmethod
    def _image_through(source, tf, w, h, fmt):
        """*source* through *tf* (a scale and a move) as a *w* x *h* image of
        *fmt*, on transparent. Made much smaller it is averaged down first
        (a painter's own filter takes four pixels: it would sparkle)."""
        out = QImage(w, h, fmt)
        out.fill(Qt.transparent)
        sx, sy = tf.m11(), tf.m22()
        p = QPainter(out)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        if min(sx, sy) < 0.75:
            small = source.scaled(max(1, round(source.width() * sx)), max(1, round(source.height() * sy)),
                                  Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            p.drawImage(QRectF(tf.dx(), tf.dy(), source.width() * sx, source.height() * sy), small)
        else:
            p.setTransform(tf)
            p.drawImage(0, 0, source)
        p.end()
        return out

    def _layer_image(self, layer, device, view, raw=False):
        """*layer* as a transparent image for this view: its picture-sized
        image (see _layer_canvas) drawn to the view, the guides over it.
        *raw*: its paint alone, as it is kept - not lit, no guides."""
        marks = list(self._ordered_marks(layer))
        paint = [(kind, m) for kind, m in marks if not self._is_guide(kind, m)]
        guides = [] if raw else [(kind, m) for kind, m in marks if self._is_guide(kind, m)]
        canvas, rect, k = self._layer_canvas(layer, paint)
        lit = bool(layer.impasto) and not raw
        source = self._canvas_lit(layer, canvas, k) if lit else canvas
        if not raw:
            source = self._canvas_tooth(layer, source, rect, k)     # 🧵 thin paint on the threads
        out = QImage(device.width(), device.height(), QImage.Format_ARGB32_Premultiplied)
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        to_picture = QTransform()
        to_picture.translate(rect.x(), rect.y())
        to_picture.scale(1.0 / k, 1.0 / k)
        p.setTransform(to_picture * self._layer_view_transform(view))
        p.drawImage(0, 0, source)
        p.resetTransform()
        if guides:
            self._paint_layer_marks(p, guides, *view)
        p.end()
        if lit:
            if self._prelit is None or len(self._prelit) > 64:
                self._prelit = set()
            self._prelit.add(out.cacheKey())        # already lit: not again at screen size
        return out

    def _keeps_step_at(self, done, total):
        """Whether laying a whole drawing keeps its image at *done* of
        *total* marks: so undo after a zoom or turn is a copy plus a few
        marks, however far back it goes (within _RASTER_STEPS)."""
        left = total - done
        return done > 0 and left > 0 and (left <= self._STEPS_NEAR_END or left % self._STEPS_EVERY == 0)

    def _keep_raster_step(self, layer, key, marks, count, image):
        """Keep *image* - *layer*'s first *count* marks, for *key* - for undo."""
        if key and key[0] == 'canvas':
            return      # a layer's own image: undo puts patches back (see _keep_patch)
        steps = [s for s in layer.raster_steps if s['key'] == key and s['count'] != count]
        steps.append({'key': key, 'count': count, 'last': marks[count - 1][1], 'image': image.copy()})
        steps.sort(key=lambda s: s['count'])
        steps = steps[-self._RASTER_STEPS:]
        layer.raster_steps = steps
        total = sum(s['image'].sizeInBytes() for layer_ in self.layers for s in layer_.raster_steps)
        while total > self._RASTER_STEPS_BYTES and steps:
            total -= steps.pop(0)['image'].sizeInBytes()    # the oldest go first

    def _raster_step_for(self, layer, key, marks):
        """The kept image with the most of *marks* in it (all of them still
        there, nothing after them yet), or None."""
        best = None
        for step in layer.raster_steps:
            count = step['count']
            if (step['key'] == key and 0 < count <= len(marks)
                    and marks[count - 1][1] is step['last']
                    and (best is None or count > best['count'])):
                best = step
        return best

    def _lay_marks(self, layer, image, marks, done, view, key):
        """Paint marks[done:] onto *image*. A long run (a whole drawing after
        a zoom or undo) goes a mark at a time: it keeps the images before
        its last few marks (the next undos are a copy), and once it has
        taken a while the busy line at the bottom shows how far it got."""
        todo = len(marks) - done
        if todo <= 2:
            painter = QPainter(image)
            self._paint_layer_marks(painter, marks[done:], *view)
            painter.end()
            return
        started = time.perf_counter()
        busy = getattr(self, '_busy_line', None)
        shown = False
        try:
            for i in range(done, len(marks)):
                if i > done and self._keeps_step_at(i, len(marks)):
                    self._keep_raster_step(layer, key, marks, i, image)
                painter = QPainter(image)
                self._paint_layer_marks(painter, marks[i:i + 1], *view)
                painter.end()
                if busy is not None and time.perf_counter() - started > self._BUSY_SYNC_S:
                    busy.show_progress((i + 1 - done) / todo)
                    busy.repaint()              # the app is busy: draw it now
                    shown = True
        finally:
            if shown and getattr(self, '_settle_job', None) is None:
                busy.hide()

    def _brush_erasing(self):
        """True while the brush is in 🧽 Erase mode."""
        return getattr(self, 'brush_settings', {}).get('mode') == 'erase'

    def pen_end_changed(self, eraser):
        """The pen turned round. Its eraser end puts the brush in 🧽 Erase
        mode (with Erase's own size); the tip end brings back the mode it
        was in. Only while free drawing, and never in the middle of a stroke
        - it is picked up on the next event after."""
        if eraser == self._pen_eraser_end:
            return
        if not getattr(self, 'free_draw_mode', False) or self.is_drawing_free_stroke:
            return
        self._pen_eraser_end = eraser
        if eraser:
            if self._brush_erasing():
                self._pen_mode_back = None      # already erasing: leave it so
                return
            self._pen_mode_back = self.brush_settings['mode']
            self.set_brush_mode('erase')
        else:
            back, self._pen_mode_back = self._pen_mode_back, None
            if back in brushes.MODES and back != 'erase' and self._brush_erasing():
                self.set_brush_mode(back)
        self._sync_erase_button()

    def _live_rub_image(self, device):
        """The 🧽 erase brush stroke being drawn, as laid on screen so far -
        for _paint_marks to take out of the active layer - or None."""
        if not (getattr(self, 'is_drawing_free_stroke', False) and self._brush_erasing()):
            return None
        image = getattr(self, '_stroke_image', None)
        if image is None or image.isNull() or device is None:
            return None
        if image.width() != device.width() or image.height() != device.height():
            return None
        return image

    def _paint_erase_stroke(self, painter, stroke, to_display, scale_x):
        """Clear an erase stroke's band out of a layer's own image.

        A round-cap pen is solid and safe against self-overlap (back-and-forth
        drags), and being painted in draw order, whatever is drawn afterwards
        stays on top of the hole.
        """
        if not stroke:
            return
        from PySide6.QtGui import QPolygonF
        pts = [QPointF(*to_display(x, y)) for x, y, _ in stroke]
        radius = max(1.0, max(r for _, _, r in stroke) * scale_x)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setCompositionMode(QPainter.CompositionMode_Clear)
        if len(pts) == 1:
            # Single tap: a dot
            painter.setPen(Qt.NoPen)
            painter.setBrush(Qt.black)
            painter.drawEllipse(pts[0], radius, radius)
        else:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(Qt.black, radius * 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawPolyline(QPolygonF(pts))
        painter.restore()

    def _paint_layer_marks(self, painter, marks, canvas_width, canvas_height, original_size,
                           scale_x, scale_y, offset_x=0, offset_y=0):
        """Paint ``(kind, mark)`` pairs onto *painter*, in the order they were drawn.

        Draw order is chronological rather than grouped by type, so a fill laid
        down after a line covers it, and a line drawn after a fill sits on top.
        """
        to_display = self._mark_display_mapper(
            original_size, scale_x, scale_y, offset_x, offset_y)
        rot = self.rotation_angle
        # Ruler lines span the whole picture, so they have no second coordinate
        # to map - they need the unrotated extents directly (see the mapper).
        if rot in (90, 270):
            unrot_w, unrot_h = original_size.height(), original_size.width()
        else:
            unrot_w, unrot_h = original_size.width(), original_size.height()
        pen = QPen(self.line_color, self.line_thickness, Qt.SolidLine)
        hidden = self._sel_hidden       # ⬚ marks being transformed show on their own
        guide_off = self._studio_guide_offset()
        if guide_off:
            marks = self._with_studio_guides(marks, guide_off, hidden)

        guides = self.guides_visible
        # 👁 the guides' own opacity (right-click 👁): over what each was drawn with
        fade = min(1.0, max(0.0, float(self.guides_opacity)))
        own_opacity = painter.opacity()
        tick = self._export_tick if self._exporting else self._lay_tick      # 💾 progress
        try:
            self._paint_marks_loop(painter, marks, guides, fade, own_opacity, hidden, tick,
                                   to_display, rot, unrot_w, unrot_h, canvas_width, canvas_height,
                                   original_size, scale_x, scale_y, offset_x, offset_y)
        finally:
            painter.setOpacity(own_opacity)
        painter.setPen(pen)

    def _paint_marks_loop(self, painter, marks, guides, fade, own_opacity, hidden, tick,
                          to_display, rot, unrot_w, unrot_h, canvas_width, canvas_height,
                          original_size, scale_x, scale_y, offset_x, offset_y):
        if self.__dict__.get('_hair_unread'):
            self._hair_read_all()       # (wet hairs' colours still on the card: before they are laid)
        for kind, mark in marks:
            if tick is not None:
                tick()
            if hidden and id(mark) in hidden:
                continue
            is_guide = self._is_guide(kind, mark)
            if not guides and is_guide:
                continue                # 👁 off: the guides alone are hidden
            if fade < 1.0:
                if is_guide and fade <= 0.0:
                    continue
                painter.setOpacity(own_opacity * fade if is_guide else own_opacity)
            if kind == 'free_stroke' and getattr(mark, 'clip', None) and id(mark) not in self._clip_busy:
                # A shape run over with the brush: kept inside the shape.
                from PySide6.QtGui import QPainterPath
                outline = QPainterPath()
                outline.addPolygon(QPolygonF([
                    QPointF(*to_display(*((p.x(), p.y()) if isinstance(p, QPointF) else p[:2])))
                    for p in mark.clip]))
                painter.save()
                painter.setClipPath(outline, Qt.IntersectClip)
                self._clip_busy.add(id(mark))
                try:
                    self._paint_layer_marks(painter, ((kind, mark),), canvas_width, canvas_height,
                                            original_size, scale_x, scale_y, offset_x, offset_y)
                finally:
                    self._clip_busy.discard(id(mark))
                    painter.restore()
                continue
            pl = mark.get('plough') if isinstance(mark, dict) else getattr(mark, 'plough', None)
            if (pl and not (kind == 'free_stroke' and getattr(mark, 'clip', None) and id(mark) not in self._clip_busy)
                    and painter.compositionMode() == QPainter.CompositionMode_SourceOver):
                # ⛰ the paint it pushed, under its own (as the card lays it: _card_lay)
                self._lay_plough_colour(painter, pl, self._picture_to_display(to_display, *self._sheet_unrotated()))
            if (kind == 'free_stroke' and getattr(mark, 'erase', False)
                    and painter.compositionMode() != QPainter.CompositionMode_DestinationOut):
                # 🧽 An erase stroke: laid exactly like any brush stroke, but
                # what it lays takes paint away (its alpha: soft tips, low
                # opacity and light pressure rub out less).
                painter.save()
                painter.setCompositionMode(QPainter.CompositionMode_DestinationOut)
                self._paint_layer_marks(painter, ((kind, mark),), canvas_width, canvas_height,
                                        original_size, scale_x, scale_y, offset_x, offset_y)
                painter.restore()
                continue
            if kind in ('line', 'hline'):
                # Ruler lines carry the size and colour they were placed with
                # (see RulerLine); bare numbers from older code follow the pen.
                width_ = getattr(mark, 'thickness', None) or self.line_thickness
                if not self._exporting:
                    width_ = self._line_window_width(width_, self._pixel_ratio(painter))
                line_pen = QPen(getattr(mark, 'color', None) or self.line_color,
                                width_ * self._export_pen_scale, Qt.SolidLine)
            if kind == 'line':
                # A ruler line spans the whole picture, so it has no second
                # coordinate to map - under 90/270 it becomes a horizontal one.
                tx = (unrot_w - mark) if self.flipped_h else mark
                if rot == 90:
                    dy = int(tx * scale_y) + offset_y
                    if 0 <= dy < canvas_height:
                        painter.setRenderHint(QPainter.Antialiasing, False)
                        painter.setPen(line_pen)
                        painter.drawLine(0, dy, canvas_width, dy)
                elif rot == 180:
                    dx = int((unrot_w - tx) * scale_x) + offset_x
                    if 0 <= dx < canvas_width:
                        painter.setRenderHint(QPainter.Antialiasing, False)
                        painter.setPen(line_pen)
                        painter.drawLine(dx, 0, dx, canvas_height)
                elif rot == 270:
                    dy = int((unrot_w - tx) * scale_y) + offset_y
                    if 0 <= dy < canvas_height:
                        painter.setRenderHint(QPainter.Antialiasing, False)
                        painter.setPen(line_pen)
                        painter.drawLine(0, dy, canvas_width, dy)
                else:
                    dx = int(tx * scale_x) + offset_x
                    if 0 <= dx < canvas_width:
                        painter.setRenderHint(QPainter.Antialiasing, False)
                        painter.setPen(line_pen)
                        painter.drawLine(dx, 0, dx, canvas_height)

            elif kind == 'hline':
                ty = (unrot_h - mark) if self.flipped_v else mark
                if rot == 90:
                    dx = int((unrot_h - ty) * scale_x) + offset_x
                    if 0 <= dx < canvas_width:
                        painter.setRenderHint(QPainter.Antialiasing, False)
                        painter.setPen(line_pen)
                        painter.drawLine(dx, 0, dx, canvas_height)
                elif rot == 180:
                    dy = int((unrot_h - ty) * scale_y) + offset_y
                    if 0 <= dy < canvas_height:
                        painter.setRenderHint(QPainter.Antialiasing, False)
                        painter.setPen(line_pen)
                        painter.drawLine(0, dy, canvas_width, dy)
                elif rot == 270:
                    dx = int(ty * scale_x) + offset_x
                    if 0 <= dx < canvas_width:
                        painter.setRenderHint(QPainter.Antialiasing, False)
                        painter.setPen(line_pen)
                        painter.drawLine(dx, 0, dx, canvas_height)
                else:
                    dy = int(ty * scale_y) + offset_y
                    if 0 <= dy < canvas_height:
                        painter.setRenderHint(QPainter.Antialiasing, False)
                        painter.setPen(line_pen)
                        painter.drawLine(0, dy, canvas_width, dy)

            elif kind == 'free_line':
                if mark is self.__dict__.get('_grad_held'):
                    continue        # 🌈 a handle being dragged: the preview shows it
                if mark.get('stars'):
                    self._paint_star_fill(painter, mark, to_display,
                                          QColor(mark.get('color') or self.line_color))
                    continue
                if mark.get('gradient'):
                    self._paint_gradient_line(painter, mark, to_display, self._line_pen_width(mark, painter))
                    continue
                sx_, sy_ = to_display(*mark['start'])
                ex_, ey_ = to_display(*mark['end'])
                tolerance = 10
                if (max(sx_, ex_) >= -tolerance and min(sx_, ex_) <= canvas_width + tolerance
                        and max(sy_, ey_) >= -tolerance and min(sy_, ey_) <= canvas_height + tolerance):
                    width_ = self._line_pen_width(mark, painter)

                    def line_(p, c, a=((sx_, sy_), (ex_, ey_)), w=width_):
                        p.setRenderHint(QPainter.Antialiasing, True)
                        p.setPen(QPen(c, w, Qt.SolidLine))
                        p.drawLine(*self._hairline_points(p, a, w))
                        p.setRenderHint(QPainter.Antialiasing, False)
                    if mark.get('jitter'):
                        # 🎲 a colour per stamp / streak / speck (_mark_jitter)
                        self._paint_jittered(painter, mark, to_display,
                                             QColor(mark.get('color') or self.line_color),
                                             [mark['start'], mark['end']], width_, line_)
                    else:
                        line_(painter, mark.get('color') or self.line_color)

            elif kind == 'free_stroke':
                flowed = getattr(mark, 'flow', None)
                if flowed is not None:
                    # 🌊 its paint where it ran (or nothing yet: the card shows it flowing)
                    if flowed.get('lift') is not None:
                        # 💦 water: what it took out of the layer (still running: only that so far),
                        # then that paint where it ran to, laid over what was left
                        painter.save()
                        painter.setCompositionMode(QPainter.CompositionMode_DestinationOut)
                        self._paint_snapshot(painter, {'image': flowed['lift'], 'corners': flowed['lift_corners']},
                                             to_display, unrot_w, unrot_h)
                        painter.restore()
                    if flowed.get('inside') is not None:
                        # (where it was taken out: added, not laid over - see _flow_finish_now)
                        painter.save()
                        painter.setCompositionMode(QPainter.CompositionMode_Plus)
                        self._paint_snapshot(painter, {'image': flowed['inside'], 'corners': flowed['corners']},
                                             to_display, unrot_w, unrot_h)
                        painter.restore()
                    if flowed.get('image') is not None:
                        self._paint_snapshot(painter, flowed, to_display, unrot_w, unrot_h)
                    continue
                if getattr(mark, 'stamps', None) and getattr(mark, 'halo', None):
                    # 💦 its bleed into the wet canvas, under it
                    self._paint_snapshot(painter, mark.halo, to_display, unrot_w, unrot_h)
                if getattr(mark, 'stamps', None):
                    view = self._picture_to_display(to_display, unrot_w, unrot_h)
                    render = getattr(mark, 'render', None)
                    if render is None and getattr(mark, 'pending', None) is not None:
                        render = self._card_render(mark)        # 🎮 kept on the card until now
                    on_screen = painter.worldTransform().isIdentity() and not self._exporting
                    shift = _shift_between(render[0], view) if render is not None and on_screen else None
                    if shift is not None:
                        # The stroke as last laid, at this scale and turn: the
                        # same pixels, at most moved (a pan) - no laying it all
                        # again. Just drawn, it is the live render itself.
                        painter.drawImage(render[2] + shift, render[1])
                        if self._canvas_k is not None:
                            # (into a layer's image: its relief from this picture too -
                            # _lay_height_render; without it every hair / rake / soft /
                            # ink stroke was laid a second time for it, 100-270 ms)
                            self._relief_render = (mark, render)
                        continue
                    if (render is not None and on_screen and self._canvas_k is not None
                            # (🧽 an erase stroke from the GPU brush too: its rub
                            # as drawn, taken out - laying all the hairs again
                            # cost ~200 ms at the pen-up)
                            and (not getattr(mark, 'erase', False) or getattr(mark, 'gpu_render', False))
                            and self._burn_render(painter, mark, render, view)):
                        continue
                    tint = getattr(mark, 'history', None)
                    picture = self._history_picture() if tint is not None else None
                    made = brushes.paint_stamps(
                        painter, brushes.load_texture(mark.texture), mark.stamps,
                        view, (canvas_width, canvas_height), flat=getattr(mark, 'flat', False),
                        history=(picture, tint) if picture is not None else None)
                    if made is not None and made[2] and on_screen:
                        mark.render = (QTransform(view), made[0], made[1])
                    continue
                if len(mark) < 2:
                    continue
                # Honour the antialiasing toggle for brush strokes. The old
                # code only consulted it on untransformed images and forced it
                # on once anything was rotated; this keeps one answer.
                # Size and colour come from the stroke itself when it carries
                # them, so editing the brush never restyles older strokes.
                base = (getattr(mark, 'thickness', None) or self.line_thickness) * self._export_pen_scale
                if self._canvas_k is not None:
                    # Into a layer image: the width the stroke had on screen
                    # when drawn, in picture pixels (older strokes: as at the
                    # fitted view), so it zooms with the paint.
                    width = getattr(mark, 'pic_width', None)
                    base = (width if width else base / self._canvas_fit) * self._canvas_k
                ink = getattr(mark, 'color', None) or self.line_color
                smooth = bool(self.line_antialiasing) and base > 1
                painter.setRenderHint(QPainter.Antialiasing, smooth)
                painter.setRenderHint(QPainter.SmoothPixmapTransform, smooth)
                if ink.alpha() == 255:
                    self._draw_pen_stroke(painter, mark, to_display, base, ink)
                else:
                    # See-through ink, as paint: the stroke drawn solid once,
                    # then laid down at the ink's opacity. Drawn piece by
                    # piece, every overlap of the round-ended pieces built
                    # up, so a stroke at 10 % came out all but opaque.
                    self._draw_see_through_stroke(painter, mark, to_display, base, ink, smooth)
                painter.setRenderHint(QPainter.Antialiasing, False)

            elif kind == 'fill':
                self._paint_one_fill(painter, mark, to_display)

            elif kind == 'image':
                self._paint_snapshot(painter, mark, to_display, unrot_w, unrot_h)

            elif kind == 'erase':
                self._paint_erase_stroke(painter, mark, to_display, scale_x)

    def _brush_mode_for_marks(self):
        """The brush mode lines and shapes take - whichever is chosen, but
        Paint - or None: they lay their colour. (A tick box could switch
        this off: lost unseen, Push then drew plain rectangles.)"""
        mode = self.brush_settings.get('mode', 'paint')
        return mode if mode not in ('paint', 'knife', 'water') and mode in brushes.MODES else None

    def _brush_along(self, path, clip=None, report=None):
        """Run the brush (its mode, tip, size) along *path* (picture points)
        as one stroke - as if drawn with a perfectly steady hand. *clip*: an
        outline (picture points) the result is kept inside. True when it
        left a mark."""
        path = [(float(p[0]), float(p[1])) for p in path]
        if len(path) < 2 or not self.current_image:
            return False
        scale = self._view_scale()
        step = max(2.0, 0.25 * float(self.line_thickness)) / scale      # picture px
        points = [path[0]]
        for (x0, y0), (x1, y1) in zip(path, path[1:]):
            n = max(1, int(math.hypot(x1 - x0, y1 - y0) / step))
            points += [(x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n) for i in range(1, n + 1)]
        settings = self.brush_settings
        steady = settings.get('smoothing')
        settings['smoothing'] = 0          # its corners where they are
        images, strokes = len(self.drawn_images), len(self.drawn_free_strokes)
        # Taken by the mark as it is made (end_free_draw_stroke /
        # _bake_blend_stroke), so it is never laid outside the shape.
        self._pending_clip = [tuple(p[:2]) for p in clip] if clip else None
        try:
            self.start_free_draw_stroke(points[0][0], points[0][1], 1.0)
            if not self.is_drawing_free_stroke:
                return False
            count = len(points) - 1
            for i, (x, y) in enumerate(points[1:]):
                self.add_free_draw_point(x, y, 1.0)
                if report is not None:
                    report(0.92 * (i + 1) / count, "brushing")
            if report is not None:
                report(0.93, "laying it into the layer")
            self.end_free_draw_stroke()
        finally:
            settings['smoothing'] = steady
            self._pending_clip = None
        return (len(self.drawn_images) > images or len(self.drawn_free_strokes) > strokes)

    def _clip_image_mark(self, mark, clip):
        """A kept-pixels mark (Blend / Smear / Push: see _bake_blend_stroke)
        cut to the outline *clip* (picture points): outside it, nothing."""
        image = mark['image']
        (x0, y0), (x1, y1), (x2, y2) = [tuple(c[:2]) for c in mark['corners'][:3]]
        w, h = image.width(), image.height()
        to_picture = QTransform((x1 - x0) / w, (y1 - y0) / w, (x2 - x0) / h, (y2 - y0) / h, x0, y0)
        to_image, ok = to_picture.inverted()
        if not ok:
            return
        mask = QImage(image.size(), QImage.Format_ARGB32_Premultiplied)
        mask.fill(Qt.transparent)
        p = QPainter(mask)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0))
        p.drawPolygon(QPolygonF([to_image.map(QPointF(x, y)) for x, y in clip]))
        p.end()
        # A push's cut with it: left whole, it took away the paint outside
        # the shape wherever the brush had swept.
        for part in ('image', 'cut'):
            if mark.get(part) is None:
                continue
            clipped = mark[part].convertToFormat(QImage.Format_ARGB32_Premultiplied)
            p = QPainter(clipped)
            p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
            p.drawImage(0, 0, mask)
            p.end()
            mark[part] = clipped

    def _mode_tool_hint(self):
        """A line or shape tool is in hand with the brush in a mode: say
        what it will do, and where colour is."""
        mode = self._brush_mode_for_marks()
        if mode is not None:
            self.status.showMessage(
                f"{mode.capitalize()}: the brush runs along the line / over the inside of the shape - "
                "switch the brush to Paint for colour, gradient or stars", 6000)

    def _brush_over_shape(self, outline):
        """Run the brush over the whole shape *outline* (picture points):
        back and forth in rows half a brush apart, along its longer way,
        kept inside the shape - a lasso in Blend softens just that area,
        in Erase cuts it out."""
        pts = [(float(p[0]), float(p[1])) for p in outline]
        if self.brush_settings.get('mode') in ('noise', 'distort', 'sharpen'):
            return self._noise_over_shape(pts)
        a = math.radians(self._shape_angle(pts))
        ca, sa = math.cos(a), math.sin(a)
        uv = [(x * ca + y * sa, -x * sa + y * ca) for x, y in pts]
        v_lo, v_hi = min(v for _, v in uv), max(v for _, v in uv)
        # A brush far smaller than the shape runs it in hundreds of rows: a
        # 1 px Push over a hand-sized lasso was minutes of work for next to
        # nothing to see. At least so wide that it takes _SHAPE_ROWS rows.
        across = (v_hi - v_lo) * self._view_scale()                     # screen px
        size = max(float(self.line_thickness), 2.0 * across / self._SHAPE_ROWS)
        self._shape_run_size = round(size)
        spacing = max(1.0, 0.5 * size) / self._view_scale()
        rows = max(1, int(math.ceil((v_hi - v_lo) / spacing)))
        first = v_lo + ((v_hi - v_lo) - (rows - 1) * spacing) / 2
        path = []
        edges = list(zip(uv, uv[1:] + uv[:1]))
        for r in range(rows):
            v = first + r * spacing
            cuts = sorted(u0 + (v - v0) * (u1 - u0) / (v1 - v0)
                          for (u0, v0), (u1, v1) in edges
                          if (v0 <= v < v1) or (v1 <= v < v0))
            spans = [(cuts[i], cuts[i + 1]) for i in range(0, len(cuts) - 1, 2)]
            if r % 2:
                spans = [(b, c) for c, b in reversed(spans)]
            for u_from, u_to in spans:
                path += [(u_from, v), (u_to, v)]
        if len(path) < 2:
            return False
        path = [(u * ca - v * sa, u * sa + v * ca) for u, v in path]
        # As much brushing as covering the shape by hand: a second or a few
        # for a big shape in Smear / Push - say so meanwhile.
        mode = self.brush_settings.get('mode', '')
        own = self.line_thickness
        wider = round(size) > own
        self.line_thickness = max(1, round(size))       # (for this run: the size slider keeps its own)
        try:
            with self._working(f"Brushing the shape — {mode.capitalize()}") as card:
                made = self._brush_along(path, clip=pts, report=card.set)
        finally:
            self.line_thickness = own
        note = (f" with a {round(size)} px brush - {own} px is too small for a shape" if wider else "")
        self.status.showMessage(
            f"Shape run over in {mode.capitalize()}{note} — Ctrl+Z to undo" if made
            else "Nothing to work on inside the shape", 6000 if wider else 3000)
        return made

    def _noise_over_shape(self, pts):
        """🌫 A shape in Noise: the grain laid evenly over all of its inside
        at once (NoiseStroke.fill) - run over in rows like the other modes,
        the tip's soft edges left stripes of stronger and weaker grain. Kept
        as the pixels it made, like a Noise stroke. True when it left a mark."""
        if len(pts) < 3 or not self.current_image:
            return False
        images = len(self.drawn_images)
        self._pending_clip = [tuple(p[:2]) for p in pts]
        try:
            x0 = sum(p[0] for p in pts) / len(pts)
            y0 = sum(p[1] for p in pts) / len(pts)
            self.start_free_draw_stroke(x0, y0, 1.0)
            if not self.is_drawing_free_stroke:
                return False
            live = self.__dict__.get('_flat_live')
            to_device = self.__dict__.get('_stamp_to_screen')
            fxs = self.__dict__.get('_tile_fx')
            if fxs is not None and fxs.get('card') is not None and to_device is not None:
                # 🎮 on the card: the shape is the stroke's coverage there (_card_fx_finished)
                # - by tiles, the shape was left as it was (only the stroke's one stamp)
                self._card_fx_shape = QPolygonF([to_device.map(QPointF(x, y)) for x, y in pts])
            elif isinstance(live, brushes.NoiseStroke) and to_device is not None:
                box = live.fill(QPolygonF([to_device.map(QPointF(x, y)) for x, y in pts]))
                if box is not None:
                    old = self.__dict__.get('_flat_live_box')
                    self._flat_live_box = box if old is None else old.united(box)
                    self._flat_live_count = len(self._stamp_trail.stamps) if self._stamp_trail else 0
            self.end_free_draw_stroke()
        finally:
            self._pending_clip = None
        made = len(self.drawn_images) > images
        if self.brush_settings.get('mode') == 'distort':
            self.status.showMessage("⚡ Shape distorted — Ctrl+Z to undo" if made
                                    else "Nothing to distort inside the shape", 3000)
        elif self.brush_settings.get('mode') == 'sharpen':
            self.status.showMessage("🔍 Shape sharpened — Ctrl+Z to undo" if made
                                    else "Nothing to sharpen inside the shape", 3000)
        else:
            self.status.showMessage("🌫 Shape noised — Ctrl+Z to undo" if made
                                    else "Nothing to noise inside the shape", 3000)
        return made

    def _line_kind(self, mark):
        """A new free line / polyline (dict): paint, with its width in
        picture px as drawn now, or a guide - by 'Lines are paint'."""
        if self.brush_settings.get('lines_paint', True):
            mark['guide'] = False
            width = self._line_window_width(mark.get('thickness', self.line_thickness))
            mark['pic_width'] = width / self._view_scale()
        else:
            mark['guide'] = True

    def _line_window_width(self, thickness, ratio=None):
        """A line of *thickness* in window px, where there are *ratio* real
        pixels to one (the screen's, 1.5 at 150 %): half such a pixel or so
        less, at every size alike, so 1 is one pixel of the screen - it was
        1.5 of them, smeared over two to five."""
        if ratio is None:
            try:
                ratio = float(self.image_label.devicePixelRatioF())
            except Exception:
                ratio = 1.0
        if ratio <= 1.0 or thickness < 1:
            return float(thickness)
        return thickness - (1.0 - 1.0 / ratio)

    @staticmethod
    def _pixel_ratio(painter):
        """Real pixels to one of *painter*'s: the GPU canvas's 1.5 at 150 %,
        an image's 1."""
        try:
            return float(painter.device().devicePixelRatioF()) or 1.0
        except Exception:
            return 1.0

    def _hairline_points(self, painter, points, width):
        """*points* (painter coords) as QPointF - for a line about a pixel
        wide on pixel centres: between two (where whole-number coords put
        it), it came out as two rows at half strength."""
        out = [QPointF(p) if hasattr(p, 'x') else QPointF(*p) for p in points]
        world = painter.worldTransform() * QTransform.fromScale(*[self._pixel_ratio(painter)] * 2)
        if width * math.sqrt(abs(world.determinant())) > 1.3:
            return out
        back, ok = world.inverted()
        if not ok:
            return out
        snapped = []
        for p in out:
            q = world.map(p)
            snapped.append(back.map(QPointF(math.floor(q.x() + 1e-6) + 0.5, math.floor(q.y() + 1e-6) + 0.5)))
        return snapped

    def _line_pen_width(self, mark, painter=None):
        """The pen width of a free line or polyline (a dict) on this device:
        a guide keeps its screen width; one painted into a layer image keeps
        its width in picture px (pic_width), so it zooms with the paint -
        never under one pixel of that image (a fainter, greyer line)."""
        width = mark.get('thickness') or self.line_thickness
        if self._canvas_k is not None:
            return max(1.0, (mark.get('pic_width') or width / self._canvas_fit) * self._canvas_k)
        if painter is not None and not self._exporting:
            width = self._line_window_width(width, self._pixel_ratio(painter))
        return width * self._export_pen_scale

    def _draw_pen_stroke(self, painter, mark, to_display, base, ink):
        """A round-pen stroke (points with pressure) in *ink*: runs of one
        width go down as one polyline, a C++ call instead of one per piece."""
        run = [QPoint(*to_display(mark[0][0], mark[0][1]))]
        run_width = None
        for i in range(len(mark) - 1):
            a, b = mark[i], mark[i + 1]
            ap = a[2] if len(a) == 3 else 1.0
            bp = b[2] if len(b) == 3 else 1.0
            thickness = self._pressure_to_thickness((ap + bp) / 2.0, base)
            if len(run) > 1 and thickness != run_width:
                painter.setPen(QPen(ink, run_width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                painter.drawPolyline(self._hairline_points(painter, run, run_width) if run_width <= 1 else run)
                run = run[-1:]
            run_width = thickness
            run.append(QPoint(*to_display(b[0], b[1])))
        painter.setPen(QPen(ink, run_width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        # (a 1 px pen on pixel centres too, see _hairline_points)
        painter.drawPolyline(self._hairline_points(painter, run, run_width) if run_width <= 1 else run)

    def _draw_see_through_stroke(self, painter, mark, to_display, base, ink, smooth):
        """*mark* in see-through *ink*: solid on an image of its own (just
        the box it covers), laid on *painter* at the ink's opacity."""
        pts = [to_display(p[0], p[1]) for p in mark]
        reach = max(base * 1.5, 1.0) / 2.0 + 2         # pressure can widen it to 150 %
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        box = QRectF(min(xs) - reach, min(ys) - reach,
                     max(xs) - min(xs) + 2 * reach, max(ys) - min(ys) + 2 * reach)
        world = painter.worldTransform()
        device = painter.device()
        area = world.mapRect(box).toAlignedRect().intersected(
            QRect(0, 0, device.width(), device.height()))
        if area.isEmpty():
            return
        layer = QImage(area.size(), QImage.Format_ARGB32_Premultiplied)
        layer.fill(Qt.transparent)
        lp = QPainter(layer)
        lp.setWorldTransform(world * QTransform.fromTranslate(-area.x(), -area.y()))
        lp.setRenderHint(QPainter.Antialiasing, smooth)
        solid = QColor(ink)
        solid.setAlpha(255)
        self._draw_pen_stroke(lp, mark, to_display, base, solid)
        lp.end()
        painter.save()
        painter.resetTransform()
        painter.setOpacity(painter.opacity() * ink.alphaF())
        painter.drawImage(area.topLeft(), layer)
        painter.restore()

    def _studio_guide_offset(self):
        """◧ Studio: where the picture starts on the sheet (picture px), for
        the guides copied onto the canvas - None when there are none to copy
        (Studio off, or laying marks for a file: the copies are a drawing
        aid, the saved picture keeps only what was drawn)."""
        if not self.studio_mode or self._exporting or not self.current_image:
            return None
        base = self.pixmap_cache.get(self.current_image)
        if base is None or base.isNull():
            return None
        return self._studio_offset(base)

    @staticmethod
    def _with_studio_guides(marks, off, hidden=None):
        """*marks*, each guide drawn on the picture followed by a copy at the
        same place on the canvas: vertical ruler lines, free lines and
        polylines - lines to measure against while painting what you see.
        Horizontal ruler lines span both sides already. A guide reaching
        onto the canvas is left as it is. Copies, made as they are painted:
        moving, undoing or hiding the guide takes its copy with it."""
        def shifted(p):
            if isinstance(p, QPointF):
                return QPointF(p.x() - off, p.y())
            return (p[0] - off, *p[1:])

        def x_of(p):
            return p.x() if isinstance(p, QPointF) else p[0]

        for kind, mark in marks:
            yield kind, mark
            if hidden and id(mark) in hidden:
                continue
            if kind == 'line':
                if float(mark) >= off:
                    yield kind, (RulerLine(float(mark) - off, getattr(mark, 'thickness', None),
                                           getattr(mark, 'color', None))
                                 if isinstance(mark, RulerLine) else mark - off)
            elif not (isinstance(mark, dict) and mark.get('guide', True)):
                continue            # a line painted into the picture: not a guide to copy
            elif kind == 'free_line':
                if min(x_of(mark['start']), x_of(mark['end'])) >= off:
                    copy = dict(mark)
                    copy['start'], copy['end'] = shifted(mark['start']), shifted(mark['end'])
                    if mark.get('gradient'):
                        g = mark['gradient']
                        copy['gradient'] = dict(g, start=shifted(g['start']), end=shifted(g['end']))
                    yield kind, copy
            elif kind == 'fill' and mark.get('shape') == 'polyline':
                points = mark.get('points') or []
                if points and min(x_of(p) for p in points) >= off:
                    copy = dict(mark)
                    copy['points'] = [shifted(p) for p in points]
                    if mark.get('gradient'):
                        g = mark['gradient']
                        copy['gradient'] = dict(g, start=shifted(g['start']), end=shifted(g['end']))
                    yield kind, copy

    @staticmethod
    def _picture_to_display(to_display, unrot_w, unrot_h):
        """*to_display* as a QTransform, so it can be inverted and carry
        whole images. It is affine (scale, flip, quarter turns, offset), so
        where it sends three corners of the picture pins it down."""
        x0, y0 = to_display(0, 0)
        xw, yw = to_display(unrot_w, 0)
        xh, yh = to_display(0, unrot_h)
        return QTransform((xw - x0) / unrot_w, (yw - y0) / unrot_w,
                          (xh - x0) / unrot_h, (yh - y0) / unrot_h, x0, y0)

    def _paint_snapshot(self, painter, snap, to_display, unrot_w, unrot_h):
        """A 📸 snapshot: its image stretched between where its top-left,
        top-right and bottom-left corners now land."""
        image = snap['image']
        t = self._picture_to_display(to_display, unrot_w, unrot_h)
        p0, p1, p2 = (t.map(QPointF(x, y)) for x, y in snap['corners'])
        w, h = image.width(), image.height()
        painter.save()
        painter.setTransform(QTransform((p1.x() - p0.x()) / w, (p1.y() - p0.y()) / w,
                                        (p2.x() - p0.x()) / h, (p2.y() - p0.y()) / h,
                                        p0.x(), p0.y()), True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        cut = snap.get('cut')
        if cut is not None:
            # \U0001F9CA a push that replaces: the layer's paint taken out where
            # it went, then its pushed paint laid in (what was moved away
            # - or the empty canvas pushed in - is gone from there)
            painter.save()
            painter.setCompositionMode(QPainter.CompositionMode_DestinationOut)
            painter.drawImage(0, 0, cut)
            painter.restore()
            # ... added, not laid over: the pushed paint carries the mask in
            # it already. Laid over, that took the layer's paint away a second
            # time wherever the mask is partly in (its resampled edge, a brush
            # under 100 %) - outlines round every hair, see-through to below.
            painter.setCompositionMode(QPainter.CompositionMode_Plus)
        painter.drawImage(0, 0, image)
        painter.restore()

    def _push_paint(self, size):
        """The active layer's own paint in the view, for a push on it alone
        to keep. What that push reads and shows is the layer as seen - faded
        by its opacity, lit, guides on - and kept like that it went through
        all of it a second time. None where the two are the same."""
        layer = self.active_layer
        if not self._push_paint_differs():
            return None
        view = (size.width(), size.height(), *self._fx_view_params())
        return self._layer_image(layer, QImage(size, QImage.Format_ARGB32_Premultiplied), view, raw=True)

    def _push_paint_differs(self):
        """The active layer as seen is not its own paint (faded, lit, guides
        on it): see _push_paint."""
        layer = self.active_layer
        if not layer.visible or not layer.has_content():
            return False
        return (layer.opacity != 100 or bool(layer.impasto)
                or any(self._is_guide(k, m) for k, m in self._ordered_marks(layer)))

    def _layer_only_cards(self, size, backdrop=True, paint=False):
        """🎮 A smudge / push on this layer alone, on the card: what is under
        the layer (*backdrop*: the view without it and the layers above it -
        _backdrop_view's) and its own paint (*paint*: at full strength,
        unlit - _push_paint's), grabbed from the GPU canvas as framebuffers
        (or 'blank'), *size* big - nothing read back. Made on the CPU they
        were the layers laid again there, 30-150 ms at the pen-down. A dict
        {'backdrop', 'paint'} (each None where not wanted), or None: cannot.
        Each grab is noted to be let go (_blend_grabs)."""
        gpu = self.__dict__.get('_gpu_canvas')
        if (gpu is None or not self.__dict__.get('_gpu_display') or not getattr(gpu, 'active', False)
                or getattr(gpu, 'failed', False) or not hasattr(gpu, 'grab_items')):
            return None
        out = {'backdrop': None, 'paint': None}
        try:
            def canvas_key(layer):
                own_image = (layer.raster or {}).get('image') if (layer.raster or {}).get('canvas') else None
                return own_image.cacheKey() if own_image is not None else None

            index = self.layers.index(self.active_layer)
            own = canvas_key(self.active_layer)
            if own is None and self.active_layer.visible and self.active_layer.has_content():
                return None         # (its paint with no image of its own to tell it by)
            if backdrop:
                hidden = set()
                for layer in self.layers[index:]:
                    key = canvas_key(layer)
                    if key is None and layer.visible and layer.has_content():
                        return None
                    hidden.add(key)

                def keep(item):
                    pic, _tf, _op, _mode, fill = item
                    if pic is None:
                        return not (isinstance(fill, dict) and 'draw' in fill)
                    return hasattr(pic, 'toImage') or pic.cacheKey() not in hidden
                got = gpu.grab_items(keep, size=size, as_texture=True)
                if got is None:
                    return None
                self.__dict__.setdefault('_blend_grabs', []).append(got)
                out['backdrop'] = got
            if paint:
                if own is None:
                    out['paint'] = 'blank'
                else:
                    def raw(item):
                        pic, tf, _op, _mode, fill = item
                        note = ({k: v for k, v in fill.items() if k not in ('impasto', 'tooth')}
                                if isinstance(fill, dict) else fill)
                        return (pic, tf, 1.0, None, note)
                    got = gpu.grab_items(lambda item: item[0] is not None and not hasattr(item[0], 'toImage')
                                         and item[0].cacheKey() == own,
                                         clear=True, size=size, as_texture=True, edit=raw)
                    if got is None:
                        return None
                    self.__dict__.setdefault('_blend_grabs', []).append(got)
                    out['paint'] = got
            return out
        except Exception as e:
            print(f"🎮 this layer's backdrop / paint not grabbed on the card: {e!r}")
            return None

    def _backdrop_view(self, size):
        """The view without the active layer and those above it - the
        picture (or the canvas colour) and the layers under it - for a push
        on this layer alone to show what it uncovers. None when it cannot."""
        try:
            index = self.layers.index(self.active_layer)
            allowed = {id(layer) for layer in self.layers[:index]}
            allowed.add(id(self._under_sheet))
            params = self._fx_view_params()
            if self.image_visible and getattr(self, 'original_pixmap', None) is not None:
                view = self._scale_pixmap(self.original_pixmap, self.current_image)
            else:
                view = QPixmap(self.image_label.size())
                self._fill_canvas(view)
            if view.size() != size:
                return None
            painter = QPainter(view)
            self._paint_marks(painter, view.width(), view.height(), *params,
                              which=lambda layer: id(layer) in allowed)
            painter.end()
            return view.toImage()
        except Exception as e:
            print(f"_backdrop_view: {e}")
            return None

    def _paint_one_fill(self, painter, fill, to_display, antialias=True):
        """Paint a single filled shape (lasso / rectangle / ellipse), or a
        polyline (the polygon tool's outline-only sibling)."""
        if fill is self.__dict__.get('_grad_held'):
            return      # 🌈 a handle being dragged: shown by the drag preview instead
        points = fill.get('points') or []
        color = QColor(fill.get('color', self.line_color))
        alpha = fill.get('alpha')
        if alpha is not None:
            color.setAlpha(int(alpha))
        if fill.get('stars') and (len(points) >= 3 or fill['stars'].get('band')):
            self._paint_star_fill(painter, fill, to_display, color)
            return
        if (fill.get('fill_tip') and len(points) >= 3 and fill.get('shape') != 'polyline'
                and self._paint_texture_fill(painter, fill, to_display, antialias)):
            return          # 🖌 through the brush's tip
        if fill.get('gradient') and fill.get('shape') == 'polyline':
            self._paint_gradient_line(painter, dict(fill, color=color), to_display,
                                      self._line_pen_width(fill, painter), antialias)
            return
        if fill.get('gradient') and len(points) >= 3:
            self._paint_gradient_fill(painter, fill, to_display, color, antialias)
            return
        if fill.get('jitter') and len(points) >= 2:
            # 🎲 a colour per stamp / streak / speck (_mark_jitter): the shape
            # drawn solid, coloured by its pattern.
            plain = {k: v for k, v in fill.items() if k not in ('jitter', 'alpha')}
            reach = (self._line_pen_width(fill, painter)
                     if fill.get('shape') == 'polyline' else 1.0)
            self._paint_jittered(painter, fill, to_display, color, points, reach,
                                 lambda p, c: self._paint_one_fill(p, dict(plain, color=c), to_display, antialias))
            return
        if fill.get('shape') == 'polyline':
            if len(points) < 2:
                return
            painter.setRenderHint(QPainter.Antialiasing, antialias)
            painter.setBrush(Qt.NoBrush)
            width = self._line_pen_width(fill, painter)
            painter.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            corners = QPolygonF(self._hairline_points(
                painter, [to_display(x, y) for x, y in points], width))
            if fill.get('closed'):
                painter.drawPolygon(corners)
            else:
                painter.drawPolyline(corners)
            painter.setRenderHint(QPainter.Antialiasing, False)
            return
        if len(points) < 3:
            return
        painter.setRenderHint(QPainter.Antialiasing, antialias)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        # Every shape is stored as an outline in image coordinates — rectangles
        # and ellipses are flattened to points when committed — so one polygon
        # draw covers all of them and they transform like any other mark.
        painter.drawPolygon([QPoint(*to_display(x, y)) for x, y in points])
        painter.setBrush(Qt.NoBrush)
        painter.setRenderHint(QPainter.Antialiasing, False)

    def _fast_line_update(self):
        """Fast path to redraw only lines over current displayed image using GPU if available.
        Falls back to full display_image if prerequisites missing.
        Assumes self.current_image is path to original image file."""
        try:
            if not self.current_image:
                return
            if not (self.has_marks()):
                return
            if not self.lines_visible:
                return
            if self.__dict__.get('_gpu_display'):
                self.display_image(self.current_image)      # 🎮 the label's frame is not what shows
                return
            # Semi-transparent lines cannot use the incremental overlay path:
            #   • the GPU kernel overwrites pixels (ignoring alpha), and
            #   • painting onto the already-drawn pixmap double-blends existing
            #     lines.
            # Render from the clean base image in a single pass so every line
            # (new and existing) reflects the current transparency level.
            if getattr(self, 'line_transparency', 255) < 255 or self.guides_opacity < 1.0:
                self.display_image(self.current_image)      # (👁 faded guides: the same)
                return
            # Erased marks, layer opacity and blend modes: the fast overlay path
            # paints onto the already-drawn pixmap, so they would pile up.
            if not self._layers_plain() or self.current_erase_stroke:
                self.display_image(self.current_image)
                return
            # Get currently displayed pixmap (may already have LUT/enhancements applied)
            current_pixmap = self._view_pixmap()
            if (not current_pixmap) or current_pixmap.isNull():
                # Fallback: full redraw
                self.display_image(self.current_image)
                return
            # Every mark carries its own size and colour, and the GPU overlay
            # kernel paints all of them with one pen (and drops strokes and
            # fills), so marks are always composited with the CPU painter below.
            # A handful of lines costs well under a millisecond there.
            # CPU fallback: manually paint over current_pixmap copy
            overlay = current_pixmap.copy()
            painter = QPainter(overlay)
            # Default to no antialiasing (vertical/horizontal lines remain crisp).
            painter.setRenderHint(QPainter.Antialiasing, False)
            painter.setPen(QPen(self.line_color, self.line_thickness, Qt.SolidLine))
            tx = self._compute_line_transform()
            if tx:
                scale_x = tx['scale_x']; scale_y = tx['scale_y']
                draw_x = tx['draw_x']; draw_y = tx['draw_y']
                if overlay.width() == tx['zoomed_width'] and overlay.height() == tx['zoomed_height']:
                    offset_x = 0; offset_y = 0
                else:
                    offset_x = draw_x; offset_y = draw_y
                
                # Get original size for transformation calculations
                original_size = self.original_pixmap.size() if hasattr(self, 'original_pixmap') and self.original_pixmap else QSize(1, 1)
                
                # Apply coordinate transformations based on rotation and flips
                # One painter for every mark type, in creation order.
                self._paint_marks(painter, overlay.width(), overlay.height(),
                                  original_size, scale_x, scale_y, offset_x, offset_y)
            else:
                # Fallback simple proportional scaling when transform computation fails
                if hasattr(self, 'original_pixmap') and self.original_pixmap:
                    original_size = self.original_pixmap.size()
                else:
                    original_size = current_pixmap.size()
                scale_x = current_pixmap.width() / original_size.width() if original_size.width() else 1.0
                scale_y = current_pixmap.height() / original_size.height() if original_size.height() else 1.0
                self._paint_marks(painter, overlay.width(), overlay.height(),
                                  original_size, scale_x, scale_y, 0, 0)
            painter.end()
            overlay = self._apply_fixed_overlays_to_pixmap(overlay)
            self.image_label.setPixmap(overlay)
        except Exception as e:
            print(f"_fast_line_update failed: {e}; skipping line overlay to prevent loops")
