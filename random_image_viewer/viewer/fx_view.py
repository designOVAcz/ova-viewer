"""The view's effects over picture and painting, on the card; Studio's effect halves.

A part of the main window (RandomImageViewer inherits FxViewMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import math
import os
import time

from PySide6.QtGui import QPixmap, QPainter, QColor, QPen, QFont, QIcon, QImage, QPolygonF
from PySide6.QtCore import Qt, QSize, QRectF, QPointF
from random_image_viewer.image_utils import safe_load_pixmap, is_animated_image, is_video_file
from random_image_viewer.drawing.layers import BLEND_MODES
from random_image_viewer.drawing import transform as mark_transform


class FxViewMixin:
    def _effect_chain(self, base_pixmap, cached=True):
        """*base_pixmap* through the view's effects, in order: LUT and the
        basic enhancements, curves, value filter, colour groups, object
        groups, form lines, edge detection. No rotation or flips.

        *cached*: the LUT result may come from (and go to) the picture's own
        LUT cache. Off for a one-off image (see _fx_composite): that cache is
        keyed by the image object's id, which a later throwaway image can
        reuse, so its entry is dropped again straight away.
        """
        if self._fx_projected() and not self.__dict__.get('_fx_projecting'):
            return base_pixmap      # ◧✨← the effects are on the canvas's study, not on the view
        # SMART LUT PROCESSING: Use full quality when lines are present
        if self.lut_enabled and self.current_lut and self.lut_strength > 0 and not cached:
            work = base_pixmap.copy()
            key = f"lut_{id(work)}_{work.width()}x{work.height()}_{self.current_lut['file_path']}_{self.lut_strength}"
            lut_pixmap = self.apply_lut_to_image(work, self.current_lut, self.lut_strength)
            getattr(self, '_lut_process_cache', {}).pop(key, None)
            pixmap = self.apply_fast_enhancements(lut_pixmap)
        elif self.lut_enabled and self.current_lut and self.lut_strength > 0:
            # Check if we have cached LUT result (with lines)
            lut_cache_key = self._get_lut_cache_key()
            if (hasattr(self, '_lut_process_cache') and 
                lut_cache_key in self._lut_process_cache):
                # Use cached full-quality LUT result
                pixmap = self._lut_process_cache[lut_cache_key].copy()
            else:
                # Need full LUT processing - use SAME processing path regardless of lines
                # Apply LUT BEFORE enhancements for correct color processing
                lut_pixmap = self.apply_lut_to_image(base_pixmap.copy(), self.current_lut, self.lut_strength)
                pixmap = self.apply_fast_enhancements(lut_pixmap)
                
                # No async processing - use direct processing for consistent results
        elif self.grayscale_value > 0 or self.contrast_value != 50 or self.gamma_value != 0:
            # Only basic enhancements needed
            pixmap = self.apply_fast_enhancements(base_pixmap.copy())
        else:
            pixmap = base_pixmap

        # Apply curves (classical RGB levels) AFTER color enhancements / LUT
        if self.curves_enabled:
            pixmap = self.apply_curves(pixmap)

        # 🦚 Iridescence (hue shift) before the value / colour reductions,
        # so they read its colours
        if self.iris_enabled:
            pixmap = self.apply_iridescence(pixmap)
        # 🍭 Color rules (families to their replacement colours)
        if self.toon_enabled:
            pixmap = self.apply_toon_colors(pixmap)

        # Apply value filter (posterize) AFTER color enhancements / LUT
        if self.value_filter_enabled:
            pixmap = self.apply_value_filter(pixmap)

        # Apply color groups (palette quantization) AFTER tonal processing
        if self.color_groups_enabled:
            pixmap = self.apply_color_groups(pixmap)

        # Apply object groups (per-object flattening) AFTER colour reduction
        if self.object_groups_enabled:
            pixmap = self.apply_object_groups(pixmap)

        # Apply form lines (cross-contour line work) AFTER tonal processing
        if self.form_lines_enabled:
            pixmap = self.apply_form_lines(pixmap)

        # Apply edge detection (plane changes) AFTER all tonal processing
        if self.edge_detection_enabled:
            pixmap = self.apply_edge_detection(pixmap)
        # 🎞 Noise last: over the reductions (posterized, it would be gone)
        if self.grain_enabled:
            pixmap = self.apply_grain(pixmap)
        return pixmap

    def _any_effect_on(self):
        """True when any of the view's effects changes the picture."""
        return bool(self.grayscale_value > 0 or self.contrast_value != 50 or self.gamma_value != 0
                    or (self.lut_enabled and self.current_lut and self.lut_strength > 0)
                    or self.curves_enabled or self.value_filter_enabled
                    or self.color_groups_enabled or self.object_groups_enabled
                    or self.form_lines_enabled or self.edge_detection_enabled
                    or self.iris_enabled or self.toon_enabled or self.grain_enabled)

    def _fx_layers_on(self):
        """True when a shown layer with effects on has marks to put under
        them, and some effect is on to put them under."""
        if not (self.lines_visible and self.image_visible and self._any_effect_on()
                and not self._fx_projected()):
            return False
        if self._fx_paint_over():
            return False            # (the paint lies over them: see there)
        layers = [layer for layer in self.layers
                  if layer.visible and layer.effects and layer.has_content()]
        if not layers:
            return False
        if self._studio_fx_picture_only():
            # ◧ Studio, effects on the picture only: paint on the canvas half
            # is never under them, so only paint reaching the picture counts.
            # Painting beside a picture with 💡 gamma (or any effect) on went
            # the slow plain way for every stroke - the GPU canvas off, the
            # whole view put together on the CPU (~1 s on a big screen).
            picture = self._studio_picture_rect()
            if picture is not None:
                return any(self._layer_reaches(layer, picture) for layer in layers)
        return True

    def _studio_picture_rect(self):
        """◧ Where the picture lies on the Studio sheet (sheet coordinates,
        as the marks are), or None."""
        base = self.pixmap_cache.get(self.current_image) if self.current_image else None
        if base is None or base.isNull():
            return None
        return QRectF(self._studio_offset(base), 0, base.width(), base.height())

    def _layer_reaches(self, layer, rect):
        """Does *layer*'s paint reach into *rect* (sheet coordinates)? Its
        paper covers everything. True / False, or (truthy) the marks that do."""
        if layer.fill is not None:
            return True
        reaching = self._marks_reaching(layer, rect)
        return True if reaching is None else (tuple(reaching) or False)

    def _marks_reaching(self, layer, rect):
        """The marks of *layer* whose paint reaches into *rect*, in order
        (None: not known). Kept per layer, worked out again when its marks
        change (their count, the last of each kind, a move); each mark's
        own answer is kept too, so a new stroke costs one mark's bounds."""
        key = (layer.signature(), mark_transform.EDITS, rect.x(), rect.y(), rect.width(), rect.height()) + tuple(
            id(marks[-1]) if marks else 0 for marks in layer.marks.values())
        kept = layer.__dict__.get('_reach_marks')
        if kept is not None and kept[0] == key:
            return kept[1]
        each = self.__dict__.get('_mark_reach')
        if each is None or each[0] != key[1:6] or len(each[1]) > 50000:
            each = self._mark_reach = (key[1:6], {})
        known = each[1]
        out = []
        try:
            for kind, mark in self._ordered_marks(layer):
                hit = known.get(id(mark))
                if hit is None or hit[0] is not mark:
                    area = self._paint_bounds([(kind, mark)])
                    # (the mark itself kept with the answer: its id is not
                    # handed on to another while it is here)
                    inside = bool(not area.isEmpty() and area.intersects(rect))
                    if inside and kind == 'free_stroke':
                        exact = self._stroke_paint_box(mark)        # (its frame reaches in: does its paint?)
                        if exact is not None:
                            inside = bool(not exact.isEmpty() and exact.intersects(rect))
                    hit = known[id(mark)] = (mark, inside)
                if hit[1]:
                    out.append(mark)
        except Exception:
            return None
        layer._reach_marks = (key, out)
        return out

    def _stroke_paint_box(self, mark):
        """Where a brush stroke's paint really is (sheet coordinates), from the
        picture of it kept at the pen-up (its .render) - or None when that is
        not known. A mark's frame is generous (0.75 of the brush round every
        stamp, for undo's patches): a wide brush on the Studio canvas near the
        picture "reached" it with no paint there, and the picture's effects
        patch was made again at that pen-up - all the paint laid on the CPU,
        0.5-0.7 s with an impasto layer, the next stroke not shown until it
        was over. Kept per stroke (it outlives the render)."""
        boxes = self.__dict__.get('_stroke_boxes')
        if boxes is None or len(boxes) > 20000:
            boxes = self._stroke_boxes = {}
        kept = boxes.get(id(mark))
        if kept is not None and kept[0] is mark and kept[1] == mark_transform.EDITS:
            return kept[2]
        if getattr(mark, 'flow', None) or getattr(mark, 'halo', None):
            return None                 # (its paint ran on past the stroke: the frame knows)
        render = getattr(mark, 'render', None)
        if not render:
            return None
        try:
            import numpy as np
            to_screen, image, top_left = render
            to_picture, ok = to_screen.inverted()
            if not ok or image is None or image.isNull():
                return None
            if image.format() not in (QImage.Format_ARGB32_Premultiplied, QImage.Format_ARGB32):
                return None
            a = np.frombuffer(image.constBits(), np.uint8, count=image.bytesPerLine() * image.height())
            a = a.reshape(image.height(), image.bytesPerLine())[:, 3:image.width() * 4:4]
            rows = np.flatnonzero(a.any(1))
            if not len(rows):
                box = QRectF()
            else:
                cols = np.flatnonzero(a.any(0))
                box = to_picture.mapRect(QRectF(top_left.x() + int(cols[0]) - 1, top_left.y() + int(rows[0]) - 1,
                                                int(cols[-1] - cols[0]) + 3, int(rows[-1] - rows[0]) + 3))
        except Exception:
            return None
        boxes[id(mark)] = (mark, mark_transform.EDITS, box)
        return box

    def _fx_paint_signature(self):
        """What is painted under the effects, as a key: effects that sample
        the picture (colour groups' palette) must sample the paint too."""
        if self._fx_paint_over():
            return ""       # (no paint under them: a stroke, an undo leave the effects' picture as it is)
        return "|".join(layer.signature() for layer in self.layers
                        if layer.visible and layer.effects)

    def _effect_chain_over_paint(self, view, signature):
        """_effect_chain on a view with paint in it, *signature* naming that
        paint for the effects' own caches."""
        self._effect_content_sig = signature
        try:
            return self._effect_chain(view, cached=False)
        finally:
            self._effect_content_sig = None

    def _fx_view_params(self):
        """(original size, scale x, scale y, draw x, draw y) of the view."""
        original_size = self.original_pixmap.size()
        label_size = self.image_label.size()
        zoom = self.image_label.zoom_factor
        fitted = original_size.scaled(label_size, Qt.KeepAspectRatio)
        zw, zh = int(fitted.width() * zoom), int(fitted.height() * zoom)
        draw_x = (label_size.width() - zw) // 2 + int(self.image_label.pan_offset_x)
        draw_y = (label_size.height() - zh) // 2 + int(self.image_label.pan_offset_y)
        return original_size, zw / original_size.width(), zh / original_size.height(), draw_x, draw_y

    def _fx_under(self, img_path, allow=None):
        """The plain picture fitted to the view with the effects layers
        painted on: what the effects then run over (see _fx_composite)."""
        if img_path in self.pixmap_cache:
            base = self.pixmap_cache[img_path]
        else:
            base, error = safe_load_pixmap(img_path)
            if error:
                return None
        base = self._studio_sheet(base)
        turn_key = (base.cacheKey(), self.flipped_h, self.flipped_v, self.rotation_angle)
        kept = getattr(self, '_fx_raw', None)
        if kept is None or kept[0] != turn_key:
            kept = self._fx_raw = (turn_key, self._apply_cached_transforms(base))
        view = self._scale_pixmap(kept[1], img_path)
        painter = QPainter(view)
        self._paint_marks(painter, view.width(), view.height(), *self._fx_view_params(),
                          which=allow or (lambda layer: layer.effects))
        painter.end()
        return view

    def _fx_over(self):
        """The layers with effects off, alone on a transparent view-sized
        image: what goes over the effects."""
        size = self.image_label.size()
        over = QPixmap(size)
        over.fill(Qt.transparent)
        painter = QPainter(over)
        self._paint_marks(painter, size.width(), size.height(), *self._fx_view_params(),
                          which=lambda layer: not layer.effects)
        painter.end()
        return over

    def _fx_composite(self, img_path):
        """The view as display_image shows it, but with the effects layers
        painted onto the plain picture *before* the effects run, so the LUT,
        curves, groups ... apply to that paint as to the picture. At screen
        size: the effects run again for every change to those layers, and on
        the full-size picture each stroke would cost a second or more."""
        view = self._fx_under(img_path)
        if view is None:
            return None
        self._fx_palette_last = None
        area = self._studio_canvas_path(view.width(), view.height())
        out = self._studio_fx_picture_part(img_path, view) if area is not None else None
        if out is None:
            out = self._effect_chain_over_paint(view, self._fx_paint_signature())
        if area is not None:
            # ◧ The canvas (and what is painted on it) as it is, untouched by
            # the effects - they are for looking at the picture.
            p = QPainter(out)
            p.setClipPath(area)
            p.drawPixmap(0, 0, view)
            p.end()
        # Kept: a stroke starting on this very view begins from it instead of
        # running the whole view through the effects again (see
        # _show_live_with_effects) - hundreds of ms with the slow ones.
        self._fx_last_full = (self._fx_full_key(img_path, view.size()), out, self._fx_palette_last)
        return out

    def _studio_fx_picture_part(self, img_path, view):
        """◧ Studio, effects on the picture only: *view* with the effects run
        over the picture's part of it alone - and run again only when that
        part changed. Painting or erasing on the canvas then costs no effects
        pass at all (each was ~70 ms for a full screen with a value filter,
        several a second while erasing). None to do it the plain way."""
        import zlib
        base = self.pixmap_cache.get(self.current_image)
        if base is None or base.isNull():
            return None
        try:
            to_view = self._layer_view_transform((view.width(), view.height(), *self._fx_view_params()))
            x = self._studio_offset(base)
            rect = to_view.mapRect(QRectF(x, 0, base.width(), base.height())).toAlignedRect()
            rect = rect.intersected(view.rect())
        except Exception:
            return None
        out = view.copy()
        if rect.isEmpty():
            return out              # the picture is off screen: nothing to filter
        crop = view.copy(rect)
        image = crop.toImage()
        line = image.bytesPerLine() * image.height()
        crc = zlib.crc32(memoryview(image.constBits())[:line])
        key = list(self._fx_full_key(img_path, view.size()))
        key[8] = None               # the paint signature: the pixels say it
        key = (tuple(key), rect.x(), rect.y(), rect.width(), rect.height(), crc)
        kept = getattr(self, '_fx_picture_kept', None)
        if kept is not None and kept[0] == key:
            filtered, self._fx_palette_last = kept[1], kept[2]
        else:
            filtered = self._effect_chain_over_paint(crop, self._fx_paint_signature())
            self._fx_picture_kept = (key, filtered, getattr(self, '_fx_palette_last', None))
        p = QPainter(out)
        p.drawPixmap(rect.topLeft(), filtered)
        p.end()
        return out

    def _gpu_fx_patch_ok(self):
        """◧ Studio, effects on the picture only, paint (layers with effects
        on) reaching into the picture: can the GPU canvas still show it, with
        _studio_fx_patch laid over the picture? Not turned or flipped, and no
        layer with effects off reaching the picture (it would go under the
        patch, where it belongs over the effects)."""
        if not (self._studio_fx_picture_only() and self.image_visible and self.lines_visible
                and self.rotation_angle == 0 and not self.flipped_h and not self.flipped_v):
            return False
        picture = self._studio_picture_rect()
        if picture is None:
            return False
        for layer in self.layers:
            if (layer.visible and not layer.effects and layer.has_content()
                    and self._layer_reaches(layer, picture)):
                return False
        return self._studio_fx_patch() is not None


    # -- ✨ the point-wise effects on the graphics card ---------------------------
    #
    # Grey, contrast + gamma and curves are lookups per pixel. While the GPU
    # canvas is the display they run there (GpuView.draw_fx): the picture
    # goes up plain, the layers with ✨ on and the stroke being drawn go over
    # it, then one shader pass runs the lookups over all of that where the
    # picture lies, and the layers with ✨ off go on top - the order the plain
    # way paints (_fx_composite). So a slider step costs a frame, not the
    # effects over the whole picture (~70 ms at 6 MP), and painting under
    # them stays on the card instead of every pen move going through
    # _show_live_with_effects on the CPU. The frame for the CPU (a colour
    # pick, saving) is made the plain way as before, the same numbers.

    def _gpu_fx_spec(self):
        """✨ The effects on, as the GPU canvas's pass takes them: {'key',
        'gray' 0..1, 'table' (256 bytes, contrast + gamma) or None, 'curves'
        (256 x rgb bytes) or None, 'curves_opacity'}, 'noop' when all of them
        change nothing. None when an effect the pass cannot do is on (a LUT,
        the value filter, groups, edges, form lines, iris, rules, grain)."""
        if not self._any_effect_on():
            return None
        if (self.color_groups_enabled or self.object_groups_enabled
                or self.form_lines_enabled or self.edge_detection_enabled or self.iris_enabled
                or self.toon_enabled):
            return None
        values = bool(self.value_filter_enabled) and int(self.value_filter_opacity) > 0
        if values and self.value_numbers:
            return None         # (◑ the numbers on the areas: the plain way reads the whole picture)
        grain = bool(self.grain_enabled) and int(self.grain_amount) > 0
        lut = self.current_lut if (self.lut_enabled and self.current_lut and self.lut_strength > 0) else None
        if lut is not None and not (2 <= int(lut.get('size') or 0) <= self._GPU_LUT_MAX):
            return None         # (a huge cube: the plain way)
        curves = bool(self.curves_enabled) and int(self.curves_opacity) > 0
        key = (int(self.grayscale_value), self.contrast_value, self.gamma_value,
               self._curves_signature() if curves else None, int(self.curves_opacity) if curves else None,
               (lut['file_path'], int(self.lut_strength)) if lut is not None else None,
               (self.value_filter_mode, int(self.value_levels), int(self.value_filter_opacity)) if values else None,
               (self.grain_kind, int(self.grain_amount), int(self.grain_size), int(self.grain_colour),
                int(self.grain_seed)) if grain else None)
        kept = self.__dict__.get('_gpu_fx_kept')
        if kept is not None and kept[0] == key:
            return kept[1]
        import numpy as np
        spec = {'key': key, 'gray': max(0.0, min(1.0, self.grayscale_value / 100.0)),
                'table': None, 'curves': None, 'curves_opacity': 1.0}
        if lut is not None:
            spec['lut'] = self._gpu_lut_array(lut)
            spec['lut_key'] = lut['file_path']
            spec['lut_size'] = int(lut['size'])
            spec['lut_strength'] = max(0.0, min(1.0, self.lut_strength / 100.0))
        if self.contrast_value != 50 or self.gamma_value != 0:
            spec['table'] = bytes(np.ascontiguousarray(self._contrast_gamma_table(), dtype=np.uint8))
        if curves:
            master = self._build_channel_lut(np, self.curves_black["master"], self.curves_white["master"],
                                             self.curves_gamma["master"])
            rows = [self._build_channel_lut(np, self.curves_black[ch], self.curves_white[ch],
                                            self.curves_gamma[ch])[master] for ch in ("r", "g", "b")]
            identity = np.arange(256, dtype=np.uint8)
            if not all(np.array_equal(row, identity) for row in rows):
                spec['curves'] = bytes(np.stack(rows, axis=1).astype(np.uint8).tobytes())
                spec['curves_opacity'] = max(0, min(100, int(self.curves_opacity))) / 100.0
        if values:
            n = max(2, min(10, int(self.value_levels)))
            spec['values'] = {'mode': 0 if self.value_filter_mode == 'luma' else 1, 'n': n,
                              'tones': [int(t) for t in self._value_tones(n, np)],
                              'opacity': max(0, min(100, int(self.value_filter_opacity))) / 100.0}
        if grain:
            from random_image_viewer.drawing import noise
            amount = max(0.0, min(1.0, int(self.grain_amount) / 100.0))
            kind = self.grain_kind if self.grain_kind in noise.KINDS else 'film'
            tile = noise.tile(kind, int(self.grain_size), int(self.grain_colour), int(self.grain_seed))
            share = 0.002 + 0.15 * amount ** 1.6
            spec['grain'] = {'kind': noise.KINDS.index(kind), 'tile': tile,
                             'key': (kind, int(self.grain_size), int(self.grain_colour), int(self.grain_seed)),
                             'scale': noise._STRENGTH.get(kind, 0.2) * amount * 255.0,
                             'cut': math.sqrt(2.0) * noise._erfinv(1.0 - share),
                             'k': max(0, min(100, int(self.grain_colour))) / 100.0}
        if (spec['gray'] <= 0.0 and spec['table'] is None and spec['curves'] is None
                and spec.get('lut') is None and not values and not grain):
            spec['noop'] = True
        self._gpu_fx_kept = (key, spec)
        return spec

    def _gpu_lut_array(self, lut):
        """*lut*'s cube as a float32 (N, N, N, 4) array, [b][g][r] - the .cube
        order (r fastest) - for a 3D texture; kept per file."""
        import numpy as np
        kept = self.__dict__.setdefault('_gpu_lut_arrays', {})
        arr = kept.get(lut['file_path'])
        if arr is None:
            n = int(lut['size'])
            rgb = np.asarray(lut['data'], dtype=np.float32).reshape(n, n, n, 3)
            arr = np.ones((n, n, n, 4), np.float32)
            arr[..., :3] = rgb
            if len(kept) > 4:
                kept.clear()
            kept[lut['file_path']] = arr
        return arr

    def _gpu_fx_ok(self):
        """✨ Whether the GPU canvas runs the view's effects itself (see
        _gpu_fx_spec): not for the frame the CPU reads, not with the picture
        hidden. In ◧ Studio too, the pass kept to the picture's part of the
        sheet while the effects are for the picture only (_gpu_fx_rect) - paint
        on the picture goes under it there as anywhere. Before, Studio had its
        own way (_studio_fx_patch: the picture and all the paint on it put
        together on the CPU whenever that paint changed - 0.6 s a pen-up with
        an impasto layer); that is now only for the effects the pass cannot do."""
        if self.__dict__.get('_gpu_fx_blocked') or self._force_cpu_frame:
            return False
        return self._gpu_fx_can()

    def _gpu_fx_can(self):
        """Whether the effects that are on are ones the canvas's pass does, in
        a view it can serve (whatever frame is being made just now)."""
        if not self.image_visible or self._fx_projected() or os.environ.get('OVA_NO_GPU_FX'):
            return False
        if self._picture_look() != (100, 'Normal'):
            return False        # (a see-through or blended picture: its effects are in it, the paint over)
        if self.studio_mode and not (self.studio_fx_canvas or (
                self._studio_fx_picture_only() and self.rotation_angle % 90 == 0)):
            return False
        gpu = self.__dict__.get('_gpu_canvas')
        if gpu is not None and (getattr(gpu, '_fx_failed', False) or gpu.__dict__.get('_fx_missed')):
            return False
        return self._gpu_fx_spec() is not None

    def _fx_paint_over(self):
        """MUST: no paint goes through the effects on the CPU. Effects are on
        that the canvas's pass cannot do (colour / object groups, edges, form
        lines, iris, toon, the value numbers, a huge LUT cube - or a view the
        pass cannot serve): the picture shows them - made once when they
        change, not in the paint path - and the paint lies OVER them, on
        screen and in what is saved alike. Before, such paint was put together
        on the CPU and run through the effects again at every pen-up (0.35-
        0.45 s), and outside ◧ Studio the whole display left the graphics
        card while painting (70 ms a pen event)."""
        return bool(self._any_effect_on() and not self._gpu_fx_can())

    def _gpu_fx_rect(self, view, whole):
        """Where the canvas's effects pass works, in view coordinates: *whole*
        (the picture as shown) - or in ◧ Studio with the effects for the
        picture only, the picture's part of the sheet."""
        if self._studio_fx_picture_only():
            picture = self._studio_picture_rect()
            if picture is not None:
                return self._layer_view_transform(view).mapRect(QRectF(picture)).intersected(whole)
        return whole

    def _gpu_stroke_under_fx(self, p, area):
        """The stroke being drawn, under the effects pass (see _gpu_scene) -
        when its layer is one the effects reach (✨ on); else it is drawn over
        the pass with the rest of the overlay."""
        layer = self.active_layer
        if layer is not None and layer.effects and layer.visible:
            self._gpu_overlay(p, area, stroke_only=True)

    def _studio_fx_patch(self):
        """◧ Studio, effects on the picture only: the picture's part of the
        sheet with the paint reaching into it, through the effects - what the
        plain way shows there - as (image, sheet rect), at the picture's own
        size. The GPU canvas lays it over the layers (see _gpu_scene), so it
        stays the display: before, any paint on the picture with 💡 gamma or
        another effect on sent every stroke - on the canvas half too - the
        slow plain way, the whole view put together on the CPU at each pen-up.
        Made again only when that paint or the effects change: a stroke on
        the canvas half leaves it as it is. None when not possible."""
        base = self.pixmap_cache.get(self.current_image) if self.current_image else None
        picture = self._studio_picture_rect()
        if base is None or base.isNull() or picture is None:
            return None
        reach = []
        for layer in self.layers:
            if not (layer.visible and layer.effects and layer.has_content()):
                continue
            if layer.fill is not None:
                return None             # (paper over everything: the plain way)
            marks = self._marks_reaching(layer, picture)
            if marks is None:
                return None
            if marks:
                reach.append((id(layer), layer.opacity, layer.blend, repr(layer.impasto),
                              tuple(id(m) for m in marks)))
        s = min(1.0, self._FX_PATCH_MAX_SIDE / max(base.width(), base.height()))
        key = (self.current_image, base.cacheKey(), self._fx_settings_sig(), tuple(reach),
               mark_transform.EDITS, s, picture.x(), self._canvas_key(),
               tuple(id(layer) for layer in self.layers))
        kept = self.__dict__.get('_fx_patch_kept')
        if kept is not None and kept[0] == key:
            return kept[1]
        try:
            pw, ph = max(1, round(base.width() * s)), max(1, round(base.height() * s))
            patch = base.scaled(pw, ph, Qt.IgnoreAspectRatio, Qt.SmoothTransformation) if s < 1.0 else base.copy()
            if reach:
                uw, uh = self._sheet_unrotated()
                painter = QPainter(patch)
                self._paint_marks(painter, pw, ph, QSize(uw, uh), s, s, -picture.x() * s, 0,
                                  which=lambda layer: layer.effects)
                painter.end()
            out = self._effect_chain_over_paint(patch, self._fx_paint_signature())
        except Exception as e:
            print(f"◧ Studio effects patch failed, the plain way: {e}")
            return None
        result = (out, QRectF(picture.x(), picture.y(), picture.width(), picture.height()))
        self._fx_patch_kept = (key, result)
        return result

    def _studio_fx_picture_only(self):
        """True while Studio keeps the effects off its canvas (the default)."""
        return bool(self.studio_mode and not self.studio_fx_canvas and not self.studio_fx_left
                    and not self.studio_ref_clean
                    and self.current_image
                    and not is_video_file(self.current_image)
                    and not is_animated_image(self.current_image))

    def _fx_projected(self):
        """True while ◧✨← shows the effects on the canvas instead: the view's
        effects then leave the sheet alone (_effect_chain passes it through)
        and the sheet's canvas half is the picture through them."""
        return bool(self.studio_mode and self.studio_fx_left and self.current_image
                    and not is_video_file(self.current_image)
                    and not is_animated_image(self.current_image)
                    and getattr(self, '_pdf_doc', None) is None)

    def _fx_settings_sig(self):
        """The effects' own settings as a key (not the view: a zoom leaves it)."""
        plain = (int, float, str, bool, type(None))
        settings = tuple(sorted(
            (k, v) for k, v in vars(self).items()
            if k.startswith(self._FX_SETTING_PREFIXES) and isinstance(v, plain)))
        colour = self.edge_color.rgba() if getattr(self, 'edge_color', None) is not None else None
        return (self._curves_signature(), colour, settings)

    def _fx_on_picture(self, base):
        """*base* (the picture as loaded) through the view's effects, whatever
        Studio does with them - the study ◧✨← shows and 📸✨ bakes."""
        self._fx_projecting = True
        try:
            return self._effect_chain(base, cached=False)
        finally:
            self._fx_projecting = False

    def toggle_studio_fx_left(self, on):
        """◧✨←: in Studio, the effects on the canvas instead of the picture -
        the picture through them, as a study to paint from, beside the clean
        picture. Off: back to the effects on the picture."""
        self.studio_fx_left = bool(on)
        if on and self.studio_fx_canvas:
            self.toggle_studio_fx_canvas(False)     # (one or the other)
        if on and self.studio_ref_clean:
            self.toggle_studio_ref_clean(False)
        try:
            self._settings.setValue("studio_fx_left", self.studio_fx_left)
        except Exception:
            pass
        btn = getattr(self, 'studio_fx_left_btn', None)
        if btn is not None and btn.isChecked() != self.studio_fx_left:
            btn.blockSignals(True); btn.setChecked(self.studio_fx_left); btn.blockSignals(False)
        self._studio_kept = None
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        self._invalidate_line_caches()      # (the clean picture over its half comes or goes)
        if self.current_image:
            self.display_image(self.current_image)
        if self.studio_mode:
            self.status.showMessage(
                "◧✨← Effects on the canvas: the picture through them, to start from - the "
                "picture stays clean · 📸✨ makes it a layer" if on
                else "◧ Effects back on the picture", 5000)
        elif on:
            self.status.showMessage("◧✨← takes effect in ◧ Studio", 3000)

    def bake_fx_to_canvas(self):
        """📸✨: the picture through the effects now, full size, onto a new
        layer laid exactly over the Studio canvas - a reference to paint
        from (its opacity, blend, hide in 📚; erasable, undoable)."""
        if not self.studio_mode or not self.current_image:
            self.status.showMessage("📸✨ works in ◧ Studio: it lays the picture through the effects "
                                    "on the canvas", 4000)
            return False
        if is_video_file(self.current_image) or is_animated_image(self.current_image):
            self.status.showMessage("📸✨ needs a still picture", 3000)
            return False
        base = self.pixmap_cache.get(self.current_image)
        if base is None or base.isNull():
            return False
        if not self._any_effect_on():
            self.status.showMessage("📸✨ Turn an effect on first (edges, values, colour groups ...)", 4000)
            return False
        self.setCursor(Qt.WaitCursor)
        try:
            fx = self._fx_on_picture(base)
        finally:
            self.unsetCursor()
        image = fx.toImage().convertToFormat(QImage.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(1.0)
        self.commit_selection()
        W, H = base.width(), base.height()
        self.add_layer()
        self.active_layer.name = f"Study {self._layer_count}"
        self.drawn_images.append({'image': image, 'corners': [(0.0, 0.0), (float(W), 0.0), (0.0, float(H))]})
        self._undo_stack.append('image')
        self._keep_group_palette(self.active_layer)     # (its numbers keep their colours)
        self.active_layer.raster = None
        self._refresh_layer_window()
        self._redraw_layers()
        self.status.showMessage(
            f"📸✨ {self.active_layer.name}: the picture through the effects, on the canvas - "
            "lower its opacity in 📚, or add a layer above to paint on", 6000)
        return True

    def _studio_canvas_path(self, width, height):
        """The canvas side of the sheet (with the strip beside it) as a path
        in view coordinates (*width* x *height*, the view now), or None when
        the effects may reach it."""
        if not self._studio_fx_picture_only() or getattr(self, 'original_pixmap', None) is None:
            return None
        base = self.pixmap_cache.get(self.current_image)
        if base is None or base.isNull():
            return None
        from PySide6.QtGui import QPainterPath
        to_view = self._layer_view_transform((width, height, *self._fx_view_params()))
        path = QPainterPath()
        path.addPolygon(to_view.map(QPolygonF(QRectF(0, 0, self._studio_offset(base), base.height()))))
        path.closeSubpath()
        return path

    def _studio_fx_icon(self, kind='both'):
        """◧ with a ✨ in its corner: the effects over the Studio canvas.
        'left': ◧ whose canvas half has the ✨ and an arrow into it (the
        effects on the canvas instead). 'bake': ◧ with 📸 (the study to a layer)."""
        pm = QPixmap(48, 48)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing, True)
        grey = QColor(200, 204, 210)
        p.setPen(QPen(grey, 3))
        p.setBrush(Qt.NoBrush)
        f = QFont(self.font())
        if kind == 'left':
            p.drawRect(QRectF(5, 9, 38, 32))
            p.drawLine(QPointF(24, 9), QPointF(24, 41))                     # the two halves
            f.setPixelSize(18)
            p.setFont(f)
            p.drawText(QRectF(6, 10, 18, 30), Qt.AlignCenter, "✨")        # the effects: the canvas
            p.setPen(QPen(QColor(255, 214, 0), 3))
            p.drawLine(QPointF(40, 25), QPointF(28, 25))                    # from the picture ...
            p.drawLine(QPointF(28, 25), QPointF(33, 20))
            p.drawLine(QPointF(28, 25), QPointF(33, 30))                    # ... to the canvas
        elif kind == 'bake':
            p.drawRect(QRectF(5, 13, 30, 30))
            p.fillRect(QRectF(6.5, 14.5, 13.5, 27), grey)
            f.setPixelSize(22)
            p.setFont(f)
            p.drawText(QRectF(22, 0, 26, 24), Qt.AlignCenter, "📸")
        else:
            p.drawRect(QRectF(5, 13, 30, 30))
            p.fillRect(QRectF(6.5, 14.5, 13.5, 27), grey)                   # the canvas half
            f.setPixelSize(22)
            p.setFont(f)
            p.drawText(QRectF(24, 0, 24, 24), Qt.AlignCenter, "✨")
        p.end()
        return QIcon(pm)

    def toggle_studio_ref_clean(self, on):
        self.studio_ref_clean = bool(on)
        if on:
            # (the effects go onto the canvas: one mode at a time)
            if self.studio_fx_canvas:
                self.toggle_studio_fx_canvas(False)
            if self.studio_fx_left:
                self.toggle_studio_fx_left(False)
        try:
            self._settings.setValue("studio_ref_clean", self.studio_ref_clean)
        except Exception:
            pass
        btn = getattr(self, 'studio_ref_clean_btn', None)
        if btn is not None and btn.isChecked() != self.studio_ref_clean:
            btn.blockSignals(True); btn.setChecked(self.studio_ref_clean); btn.blockSignals(False)
        self._studio_kept = None
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        self._invalidate_line_caches()
        if self.current_image:
            self.display_image(self.current_image)
        if self.studio_mode:
            self.status.showMessage(
                "◧🔒 Reference clean: effects and blends work on your canvas, the picture stays as it is"
                if on else "◧ Effects back on the picture", 5000)
        elif on:
            self.status.showMessage("◧🔒 takes effect in ◧ Studio", 3000)

    def toggle_studio_fx_canvas(self, on):
        """✨◧: in Studio, the effects over the grey canvas too (off: only on
        the picture, the default)."""
        self.studio_fx_canvas = bool(on)
        if on and self.studio_fx_left:
            self.toggle_studio_fx_left(False)       # (one or the other)
        if on and self.studio_ref_clean:
            self.toggle_studio_ref_clean(False)
        try:
            self._settings.setValue("studio_fx_canvas", self.studio_fx_canvas)
        except Exception:
            pass
        btn = getattr(self, 'studio_fx_btn', None)
        if btn is not None and btn.isChecked() != self.studio_fx_canvas:
            btn.blockSignals(True); btn.setChecked(self.studio_fx_canvas); btn.blockSignals(False)
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if self.current_image:
            self.display_image(self.current_image)
        if self.studio_mode:
            self.status.showMessage("◧ Effects on the canvas too" if on
                                    else "◧ Effects on the picture only - the canvas stays as painted", 3000)

    def _fx_full_key(self, img_path, size):
        """Everything a view run through the effects depends on: the
        picture, the view, the paint under the effects and the effects'
        own settings."""
        plain = (int, float, str, bool, type(None))
        settings = tuple(sorted(
            (k, v) for k, v in vars(self).items()
            if k.startswith(self._FX_SETTING_PREFIXES) and isinstance(v, plain)))
        colour = self.edge_color.rgba() if getattr(self, 'edge_color', None) is not None else None
        return (img_path, size.width(), size.height(), self._fx_view_params()[1:],
                self.rotation_angle, self.flipped_h, self.flipped_v, self._canvas_key(),
                self._fx_paint_signature(), self._curves_signature(), colour, settings)

    def _picture_look(self):
        """(opacity %, blend) of the picture layer - 🖼 Picture in 📚."""
        return (getattr(self, 'picture_opacity', 100), getattr(self, 'picture_blend', 'Normal'))

    def _picture_underlay(self):
        """The sketch's canvas under a shown picture (a QColor), or None.
        (With the picture hidden it is painted with the marks instead, see
        _under_sheet_layer.)"""
        if (getattr(self, 'under_canvas', None) is None
                or not getattr(self, 'under_canvas_visible', True)):
            return None
        return self.under_canvas

    def set_picture_opacity(self, value):
        self.picture_opacity = max(0, min(100, int(value)))
        self._picture_look_changed()

    def set_picture_blend(self, mode):
        if mode in BLEND_MODES:
            self.picture_blend = mode
            self._picture_look_changed()

    def _picture_look_changed(self):
        # A slider drag sends many of these: the redraw is debounced.
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        self._layer_redraw_timer.start()
