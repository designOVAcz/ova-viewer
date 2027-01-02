"""A stroke as it is drawn: stamps, the live picture, brush blends, the card's flat stroke, pen-up.

A part of the main window (RandomImageViewer inherits StrokeMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import math
import os
import random
import time

from PySide6.QtGui import QPixmap, QPainter, QColor, QPen, QTransform, QImage
from PySide6.QtCore import Qt, QSize, QRect, QRectF, QPointF, QPoint
from random_image_viewer.image_utils import is_animated_image, is_video_file
from random_image_viewer.drawing.layers import BLEND_MODES
from random_image_viewer.drawing import brushes
from random_image_viewer import look
from random_image_viewer.viewer.window_parts import Stroke, RulerLine, ImageMark


class StrokeMixin:
    def _start_stamp_trail(self, x, y):
        """A textured stroke: lay its stamps from this first point on."""
        self._live_upload = None
        self._live_upload_full = True       # (its texture on the card: all of it once, see _gpu_overlay)
        self._halo_settle_finish()          # 💦 (the last stroke's bleed, still spreading: baked now)
        self._gpu_for_real_paint()          # 🎮 (real paint on the plain canvas: the GPU one instead)
        import random as _random
        self._wet_seed = _random.random() * 1000.0      # 💦 the bleed's blooms: live and baked alike
        texture = self._brush_texture()
        cache = self.drawing_cache
        if texture is None or not cache:
            self._stamp_trail = None
            return
        size = cache['original_size']
        to_screen = self._picture_to_display(
            lambda px, py: self._stroke_cache_to_screen(cache, px, py), size.width(), size.height())
        # (the trail keeps window pixels - the brush size, the smoothing are
        # in them; only the stamps are drawn into the buffer's own pixels)
        to_picture, ok = to_screen.inverted()
        if not ok:
            self._stamp_trail = None
            return
        scale = self.__dict__.get('_live_scale', 1.0)
        if scale != 1.0:
            to_screen = to_screen * QTransform.fromScale(scale, scale)    # the buffer's own pixels
        self._stamp_to_screen = to_screen
        buffer = self.__dict__.get('_stroke_image')
        # 🎮 Blend / Smudge on the card: what is under the stroke kept there (the
        # canvas's grab), not read back and sent up again (see _blend_card)
        card = (self._blend_card(buffer, to_screen)
                if self.brush_settings['mode'] in ('blend', 'smudge', 'pick', 'smear', 'push') else None)
        # 🎮 Noise / Distort on the card (gpu_fx): what is under it the canvas's grab too
        fx_grab = (self._card_fx_grab(buffer)
                   if self.brush_settings['mode'] in ('noise', 'distort', 'sharpen') else None)
        under = (self._sample_image(size=buffer.size() if buffer is not None and not buffer.isNull() else None)
                 if card is None and fx_grab is None
                 and self.brush_settings['mode'] in ('blend', 'smudge', 'pick', 'smear', 'push', 'noise', 'distort')
                 else None)
        sampler = None      # (👆 Smudge moves the pixels themselves now: see SmudgeStroke)
        buffer = self.__dict__.get('_stroke_image')
        if (under is not None and buffer is not None and not buffer.isNull()
                and under.size() != buffer.size()):
            # in the stroke buffer's own pixels: read from the graphics card it comes
            # in the screen's real ones (2232 wide at 150 %, the buffer 1488) - taken
            # as it was, every one of these modes worked on the wrong place of the
            # picture (a stroke on green smeared red from up and to the left of it)
            under = under.scaled(buffer.size(), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        self._blend_under = (under
                             if under is not None
                             and self.brush_settings['mode'] in brushes.PIXEL_MODES else None)
        # 💧 Drying: how wet the paint under it is (None: all wet / drying off)
        wet = (self._wet_for(self._blend_under, to_screen, self.__dict__.get('_stroke_image'))
               if self._blend_under is not None and self.brush_settings['mode'] in self._WET_MODES
               else None)
        if self.brush_settings['mode'] == 'pick':
            # 🎯 Pick blend: the eyedropper first - what is on screen under
            # the first touch becomes the brush colour, then it blends.
            self._pick_brush_colour(to_screen.map(QPointF(x, y)))
        self._stamp_trail = brushes.StampTrail(
            self._trail_settings(at=to_screen.map(QPointF(x, y))), texture,
            # (💦 water shows as a pale sheen while it is drawn, whatever the brush colour)
            QColor(150, 195, 235) if self.brush_settings['mode'] == 'water' else QColor(self.line_color),
            self.line_thickness, to_picture, self.pen_pressure_enabled, sampler=sampler)
        self._jitter_fresh(self._stamp_trail)
        self._brush_dirt(trail=self._stamp_trail)
        live = getattr(self, '_stroke_image', None)
        # Stamps go down premultiplied, as on the layer's own image: the
        # stroke kept from this buffer (see _live_stroke_render) is then the
        # same pixels as it laid again later, not rounded differently. A
        # stroke whose stamps build up gathers them at 16 bits a channel,
        # rounded to 8 once (see brushes.paint_stamps): rounded at every
        # faint stamp, a soft or see-through build-up came out in bands.
        wanted = (QImage.Format_RGBA64_Premultiplied
                  if not self._stamp_trail.settings['flat'] and not self._live_with_effects()
                  else QImage.Format_ARGB32_Premultiplied)
        if live is not None and live.format() != wanted:
            self._stroke_image = self._clear_buffer(live.width(), live.height(), wanted)
        self._stamp_trail.add(x, y, None, self._current_tilt())
        image = getattr(self, '_stroke_image', None)
        mode = self._stamp_trail.settings['mode']      # (🔪 the knife lays as Paint)
        history = mode == 'history'
        picture = self._history_picture() if history else None
        source = (picture, to_screen, self.brush_settings['mix'] / 100.0) if picture is not None else None
        old = self.__dict__.pop('_gpu_flat', None)
        if old is not None:
            try:
                old.cancel()
            except Exception:
                pass
        self._gpu_flat = None
        from random_image_viewer.drawing import drag_gl
        if (mode in ('push', 'smear') and self._blend_under is not None and image is not None
                and not drag_gl.available()):
            # 🌊🧊 numpy's, with OpenCL's help (see drag_gpu) - on the card (drag_gl) none of it
            # (starting that processor took ~100 ms of the pen-down)
            gpu = getattr(self, 'gpu_processor', None)
            try:
                if gpu is not None and gpu.is_available():
                    from random_image_viewer.drawing import drag_gpu
                    drag_gpu.use_gpu(gpu)
            except Exception:
                pass
        if mode == 'push' and (self._blend_under is not None or card is not None) and image is not None:
            # 🧊 Push: liquify - moves the pixels under it (see PushStroke).
            s = self.brush_settings
            # (🎮 on the card: both grabbed there - see _blend_card)
            backdrop = (self._backdrop_view(image.size()) if s.get('sample', 'below') == 'layer'
                        and card is None else None)
            paint = self._push_paint(image.size()) if backdrop is not None else None
            self._flat_live = brushes.PushStroke(image.rect(), self._blend_under, s['mix'] / 100.0,
                                                 ice=s.get('push_ice', 40) / 100.0, backdrop=backdrop,
                                                 paint=paint, card=card)
        elif mode == 'noise' and (self._blend_under is not None or fx_grab is not None) and image is not None:
            # 🌫 Noise: grain over the paint under it (see NoiseStroke); its
            # size in screen px as drawn, the buffer's own px here
            s = self.brush_settings
            scale = self.__dict__.get('_live_scale', 1.0)
            how = dict(kind=s.get('noise_kind', 'film'),
                       size=max(1, round(int(s.get('noise_size', 1)) * scale)),
                       colour=int(s.get('noise_color', 0)))
            if not (self._card_fx_start(image, texture, 'noise', s['mix'] / 100.0, how, fx_grab)
                    or self._tile_fx_start(image, texture, brushes.noise_tiles, s['mix'] / 100.0, how)):
                self._flat_live = brushes.NoiseStroke(image.rect(), self._blend_under, s['mix'] / 100.0, **how)
        elif mode == 'distort' and (self._blend_under is not None or fx_grab is not None) and image is not None:
            # ⚡ Distort: the pixels under it displaced, a glitch (see
            # DistortStroke); its sizes in screen px as drawn, the buffer's here
            s = self.brush_settings
            scale = self.__dict__.get('_live_scale', 1.0)
            how = dict(kind=s.get('distort_kind', 'slices'),
                       size=max(1, round(int(s.get('distort_size', 14)) * scale)),
                       shift=max(0, round(int(s.get('distort_shift', 40)) * scale)),
                       split=max(0, round(int(s.get('distort_split', 0)) * scale)))
            if not (self._card_fx_start(image, texture, 'distort', s['mix'] / 100.0, how, fx_grab)
                    or self._tile_fx_start(image, texture, brushes.distort_tiles, s['mix'] / 100.0, how)):
                self._flat_live = brushes.DistortStroke(image.rect(), self._blend_under, s['mix'] / 100.0, **how)
        elif mode == 'sharpen' and image is not None:
            # 🔍 Sharpen: on the card only (gpu_fx.CardFx) - no CPU way: off the
            # card the stroke leaves nothing (start_free_draw_stroke says so first)
            s = self.brush_settings
            scale = self.__dict__.get('_live_scale', 1.0)
            how = dict(kind=s.get('sharpen_kind', 'sharpen'),
                       radius=max(0.5, float(s.get('sharpen_radius', 3)) * scale),
                       threshold=int(s.get('sharpen_threshold', 4)))
            if fx_grab is None or not self._card_fx_start(image, texture, 'sharpen', s['mix'] / 100.0,
                                                          how, fx_grab):
                self.status.showMessage("🔍 Sharpen works on the graphics card only — not "
                                        "available here", 4000)
        elif mode == 'fan' and image is not None:
            # 🪭 Fan: paint laid between where the stroke started and the pen
            # (see FanStroke) - kept as its pixels, like Noise
            s = self.brush_settings
            self._flat_live = brushes.FanStroke(
                image.rect(), kind=s.get('fan_kind', 'rays'), hairs=s.get('fan_hairs', 40),
                width=s.get('fan_width', 8), inner=s.get('fan_inner', 0), vary=s.get('fan_vary', 30))
        elif mode == 'smear' and (self._blend_under is not None or card is not None) and image is not None:
            # 🌊 Smear: drags the pixels under it into streaks (see DragStroke).
            s = self.brush_settings
            self._flat_live = brushes.DragStroke(image.rect(), self._blend_under, s['mix'] / 100.0,
                                                 grab=s.get('smear_grab', 70) / 100.0,
                                                 edge=s.get('smear_edge', 25) / 100.0,
                                                 blur=s.get('smear_blur', 20) / 100.0, card=card)
        elif mode == 'smudge' and (self._blend_under is not None or card is not None) and image is not None:
            # 👆 Smudge: the pixels under the tip pulled along with it (see SmudgeStroke);
            # on this layer alone it takes paint away too, showing what is under it
            s = self.brush_settings
            backdrop = None
            if s.get('sample', 'below') == 'layer' and card is None and not self._push_paint_differs():
                backdrop = self._backdrop_view(image.size())    # (🎮 on the card: see _blend_card)
            self._flat_live = brushes.SmudgeStroke(image.rect(), self._blend_under, s['mix'] / 100.0,
                                                   brushes.smudge_spacing(s), backdrop=backdrop,
                                                   wet=wet, card=card)
        elif mode in brushes.BLENDING and (self._blend_under is not None or card is not None) and image is not None:
            # Blend: a blender brush moving the pixels under it (see SmearStroke).
            from random_image_viewer.drawing import drag_gl
            if self.brush_settings.get('pigment', True) and not drag_gl.available():
                # Its paint mixing runs on the GPU (started once, ~0.3 s).
                gpu = getattr(self, 'gpu_processor', None)
                if gpu is not None and gpu.is_available():
                    brushes.pigment.use_gpu(gpu)
            self._flat_live = brushes.SmearStroke(image.rect(), self._blend_under,
                                                  self.brush_settings['mix'] / 100.0,
                                                  self.brush_settings['spacing'],
                                                  self.brush_settings.get('pigment', True), wet=wet, card=card)
        else:
            # laid on the graphics card where it can be (see _gpu_flat_stroke) -
            # the CPU's stroke and its buffers only otherwise (made and thrown
            # away, its six screen-sized buffers cost ~15-20 ms at every pen-down)
            self._gpu_flat = (self._gpu_flat_stroke(image, 'paint', False, texture, plain=True)
                              if mode == 'water'      # 💦 its coverage alone, on the card
                              else self._gpu_flat_stroke(image, mode, history, texture))
            self._hist_under = (self._history_under(source, image)
                                if history and self._gpu_flat is not None else None)
            if history and self._gpu_flat is not None and self._hist_under is None:
                self._gpu_flat_off()        # (no picture to show through it: the CPU's stroke)
            self._flat_live = (brushes.flat_stroke(texture, image.rect(), source)
                               if (self._gpu_flat is None and image is not None
                                   and (self._stamp_trail.settings['flat'] or history))
                               else None)
            live_hairs = (self._flat_live if self._flat_live is not None
                          else getattr(self._gpu_flat, 'model', None))     # (🖌 on the card: its bristles)
            if (isinstance(live_hairs, brushes.BristleStroke) and mode == 'paint'
                    and int((getattr(texture, 'hair_params', None) or {}).get(
                        'x', self.brush_settings.get('hair_wet', 0)) or 0) > 0):
                # 🖌 Wet: the hairs pick up what is under them (as Sample reads it);
                # 🛢 oil only the wet paint on its own layer - not the picture or
                # the bare canvas (they turned every first stroke pale)
                source = 'layer' if getattr(texture, 'oil', None) else None
                under = (None if self._gpu_wet_start(live_hairs, texture, source, image)
                         else self._sample_image(source, size=image.size()))
                if under is not None and not under.isNull():
                    under_img = under
                    if under_img.size() != image.size():       # (the buffer in the screen's own px)
                        under_img = under_img.scaled(image.size(), Qt.IgnoreAspectRatio,
                                                     Qt.SmoothTransformation)
                    # 💧 drying: the hairs take up only wet paint
                    under_img = brushes.wet_only(under_img, self._wet_for(under_img, to_screen, image))
                    live_hairs.sample_from(under_img)
        for grab in self.__dict__.pop('_blend_grabs', None) or []:
            # 🎮 the canvas's grabs: copied into the stroke on the card (drag_gl), let go
            gpu = self.__dict__.get('_gpu_canvas')
            try:
                if gpu is not None:
                    gpu.free_grab(grab)
            except Exception:
                pass
        self._flat_live_box, self._flat_live_count = None, 0
        self._flat_pending = None
        self._live_stamp_count = 0
        self._live_stamp_box = None

    def _paint_live_stamps(self, stamps):
        if not stamps or getattr(self, '_stroke_image', None) is None:
            return
        gflat = self.__dict__.get('_gpu_flat')
        if gflat is not None:
            # 🎮 The stamps laid on the graphics card (~0.3 ms, not ~3 ms on the CPU).
            try:
                rect = gflat.add(self._stamp_trail.texture, stamps, self._stamp_to_screen)
            except Exception as e:
                print(f"🎮 GPU brush failed, back to the CPU one: {e}")
                self._gpu_flat_off(e)
                return
            if self.__dict__.get('_tile_fx') is not None:
                # (an effect under the brush: its tiles where the brush is now, and a
                # brush's width round it - the stroke's tip and tail reach past the stamps)
                t = self._stamp_to_screen
                scale = math.sqrt(abs(t.determinant())) or 1.0
                for st in stamps:
                    c = t.map(QPointF(st[0], st[1]))
                    half = st[2] * scale * 0.9 + 8
                    self._tile_fx_fill(QRectF(c.x() - half, c.y() - half, 2 * half, 2 * half).toAlignedRect())
            self._flat_live_count = getattr(self, '_flat_live_count', 0) + len(stamps)
            self._gpu_flat_dirty = True
            if not self.stroke_update_timer.isActive():
                self._schedule_live_frame()
            return
        painter = QPainter(self._stroke_image)
        if self._flat_live is not None:
            # Only what the new stamps touched is composed again.
            dirty = self._flat_live.add(self._stamp_trail.texture, stamps, self._stamp_to_screen)
            self._flat_live_count = getattr(self, '_flat_live_count', 0) + len(stamps)
            if dirty is not None and not dirty.isEmpty():
                box = getattr(self, '_flat_live_box', None)
                self._flat_live_box = dirty if box is None else box.united(dirty)
                # Composed (tail and all) once per frame, not per pen event:
                # only the last one before a frame is ever seen, and composing
                # every event cost ~1.6 ms of each 5 ms (see _flush_flat_live).
                pending = self.__dict__.get('_flat_pending')
                self._flat_pending = dirty if pending is None else pending.united(dirty)
                self._mark_live_dirty(dirty)
        else:
            brushes.paint_stamps(painter, self._stamp_trail.texture, stamps, self._stamp_to_screen)
            self._live_stamp_count = getattr(self, '_live_stamp_count', 0) + len(stamps)
            # what they cover on screen (a turned stamp reaches its diagonal)
            t = self._stamp_to_screen
            scale = math.sqrt(abs(t.determinant())) or 1.0
            box = self.__dict__.get('_live_stamp_box')
            for x, y, size, *_rest in stamps:
                p = t.map(QPointF(x, y))
                half = size * scale * 0.75 + 2
                r = QRectF(p.x() - half, p.y() - half, 2 * half, 2 * half).toAlignedRect()
                self._mark_live_dirty(r)
                box = r if box is None else box.united(r)
            # all the stroke has covered: where _live_stroke_render looks for
            # it (scanning the whole buffer - 7.7 MP in the screen's pixels -
            # took ~30 ms at every pen-up)
            self._live_stamp_box = box
        painter.end()
        if not self.stroke_update_timer.isActive():
            self._schedule_live_frame()

    def _ruler_line(self, position):
        """A ruler line at *position* that keeps the current size and colour."""
        colour = self._mark_color()
        if self._mark_jitter() is not None:
            # a guide across the whole picture: one jittered colour, whatever the mode
            colour = brushes.jitter_color(self.line_color, self.brush_settings)
        self._roll_mark_color()
        return RulerLine(position, thickness=max(1, int(self.line_thickness)), color=colour)

    def _marks_follow_live_style(self):
        """True if any mark still paints with the live pen size / colour.

        Marks freeze their pen when they are made (Stroke, RulerLine and the
        free-line dict), so this only holds for marks added by code that
        predates that. It decides whether a pen change needs a repaint.
        """
        if any(not isinstance(p, RulerLine) for p in self.drawn_lines):
            return True
        if any(not isinstance(p, RulerLine) for p in self.drawn_horizontal_lines):
            return True
        if any(not line.get('thickness') for line in self.drawn_free_lines):
            return True
        return any(getattr(st, 'thickness', None) is None for st in self.drawn_free_strokes)

    def add_line(self, x_position):
        if x_position not in self.drawn_lines:
            self.drawn_lines.append(self._ruler_line(x_position))
            self._undo_stack.append('line')
            # Clear LUT cache since lines changed
            if hasattr(self, '_lut_process_cache'):
                self._lut_process_cache.clear()
            # Clear enhancement cache to force full redraw with lines
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            if self.current_image:
                # Use fast GPU-accelerated line update instead of full display_image
                self._fast_line_update()

    def add_hline(self, y_position):
        if y_position not in self.drawn_horizontal_lines:
            self.drawn_horizontal_lines.append(self._ruler_line(y_position))
            self._undo_stack.append('hline')
            # Clear LUT cache since lines changed
            if hasattr(self, '_lut_process_cache'):
                self._lut_process_cache.clear()
            # Clear enhancement cache to force full redraw with lines
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            if self.current_image:
                # Use fast GPU-accelerated line update instead of full display_image
                self._fast_line_update()

    def add_free_line_point(self, x, y):
        """Handle clicks for free line drawing - first click sets start, second click completes line"""
        if self.current_line_start is None:
            # First click - set start point
            self.current_line_start = (x, y)
            if self.__dict__.get('_grad_edit') is not None:
                self._grad_edit = self._grad_pick = None        # 🌈 the last line's handles go
                self.image_label.update()
            # ⚡ Prepare live-preview state: snapshot the currently displayed pixmap
            # (with all committed lines baked in) and precompute display geometry so
            # the rubber-band preview can be composited cheaply on each pen move.
            self._line_preview_geom = self._build_display_geometry_cache()
            self._line_preview_base = None
            if not self.__dict__.get('_gpu_display'):       # (there it is drawn over the canvas)
                base = self._view_pixmap()
                self._line_preview_base = base.copy() if base and not base.isNull() else None
            self.status.showMessage(f"Line start set at ({x:.0f}, {y:.0f}) - drag and lift the pen, "
                                    "or click the end point")
        else:
            # Second click - complete the line
            start_x, start_y = self.current_line_start
            end_x, end_y = x, y
            
            mode = self._brush_mode_for_marks()
            if mode is not None:
                # The brush's mode, not a colour: the brush runs along it.
                self.current_line_start = None
                self._clear_line_preview()
                self._brush_along([(start_x, start_y), (end_x, end_y)])
                self.status.showMessage(
                    f"Line run with the brush in {mode.capitalize()} — set the brush to Paint "
                    "for a coloured line", 5000)
                return

            # Add the completed line to our list
            line = {
                'start': (start_x, start_y),
                'end': (end_x, end_y)
            }
            line['thickness'] = max(1, int(self.line_thickness))
            self._line_kind(line)       # paint or guide ('Lines are paint')
            line['color'] = self._mark_color()
            graded = (self._line_gets_gradient()
                      and math.hypot(end_x - start_x, end_y - start_y) >= 2.0)
            if graded:
                line['gradient'] = self._line_gradient([line['start'], line['end']])
                line['color'] = QColor(self.line_color)
                line['color'].setAlpha(getattr(self, 'line_transparency', 255))
            else:
                jitter = self._mark_jitter(math.degrees(math.atan2(end_y - start_y, end_x - start_x)))
                if jitter:
                    line['jitter'] = jitter
            if self._line_gets_stars() and math.hypot(end_x - start_x, end_y - start_y) >= 2.0:
                self._stars_for_line(line)          # ✨ a band of stars instead
                graded = False
            self._roll_mark_color()
            self._grad_edit, self._grad_pick = (line if graded else None), None
            self.drawn_free_lines.append(line)
            self._undo_stack.append('free_line')
            
            # Clear LUT cache since lines changed
            if hasattr(self, '_lut_process_cache'):
                self._lut_process_cache.clear()
            # Clear enhancement cache to force full redraw with lines
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            
            # Reset for next line
            self.current_line_start = None
            self._clear_line_preview()
            
            # Update display - use fast GPU-accelerated update instead of full display_image
            if self.current_image:
                # Use display_image for proper line rendering with GPU acceleration
                self.display_image(self.current_image)
            
            if graded:
                self.image_label.update()       # its handles
                self.status.showMessage("🌈 Line drawn — drag its nodes, or click one and pick a colour · "
                                        "Ctrl+click a node starts the next line there", 5000)
            else:
                self.status.showMessage(f"Line drawn from ({start_x:.0f}, {start_y:.0f}) to ({end_x:.0f}, {end_y:.0f})")

    def _clear_line_preview(self):
        """Drop the free-line live-preview snapshot and geometry."""
        self._line_preview_base = None
        self._line_preview_geom = None
        if hasattr(self, 'line_preview_timer'):
            self.line_preview_timer.stop()
        self._line_preview_pending_pos = None
        if self.__dict__.get('_gpu_display'):
            self._live_update(None)         # 🎮 the rubber band off the canvas

    def update_free_line_preview(self, label_pos):
        """Render a live rubber-band preview from the first click to the current
        pen position. Throttled to ~60 FPS so the tablet's high event rate can't
        saturate the UI thread."""
        if self.current_line_start is None or (self._line_preview_base is None
                                               and not self.__dict__.get('_gpu_display')):
            return
        self._line_preview_pending_pos = (label_pos.x(), label_pos.y())
        if not self.line_preview_timer.isActive():
            self.line_preview_timer.start()

    def _flush_line_preview(self):
        """Composite the pending free-line preview onto the snapshot and show it."""
        if self.current_line_start is None or self._line_preview_pending_pos is None:
            return
        if self.__dict__.get('_gpu_display'):
            self._live_update(None)         # 🎮 drawn over the canvas (_gpu_tool_overlay)
            return
        if self._line_preview_base is None:
            return
        geom = self._line_preview_geom
        if not geom:
            return
        sx, sy = self.current_line_start
        shown = geom['original_size']
        if geom.get('rotation') in (90, 270):
            shown = QSize(shown.height(), shown.width())   # the picture as displayed
        start_dx, start_dy = self._transform_point_to_display(
            sx, sy, geom['scale_x'], geom['scale_y'],
            geom['draw_x'], geom['draw_y'], shown)
        end_x, end_y = self._line_preview_pending_pos

        preview = self._line_preview_base.copy()
        painter = QPainter(preview)
        painter.setRenderHint(QPainter.Antialiasing, True)
        pen_color = self._mark_color()
        pen_color.setAlpha(self.line_transparency)
        if self._line_shows_band():
            painter.setPen(QPen(self._star_band_colour(), self.line_thickness, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(int(start_dx), int(start_dy), int(end_x), int(end_y))
            if self._brush_mode_for_marks() is not None:
                self.image_label.paint_dashes(
                    painter, [QPointF(start_dx, start_dy), QPointF(end_x, end_y)])
        elif self._line_gets_gradient():
            base = QColor(self.line_color)
            base.setAlpha(self.line_transparency)
            self._line_preview(base, self.line_thickness, free=True)(
                painter, [(start_dx, start_dy), (end_x, end_y)])
        else:
            painter.setPen(QPen(pen_color, self.line_thickness, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawLine(int(start_dx), int(start_dy), int(end_x), int(end_y))
        painter.end()
        self.image_label.setPixmap(preview)

    def start_free_draw_stroke(self, x, y, pressure=1.0):
        """⚡ PERFORMANCE: Start a new free draw stroke with aggressive caching"""
        # the stroke image's texture on the card: all of it at the first frame
        # (its buffer is cleared for each stroke - see _gpu_overlay)
        self._live_upload = None
        self._live_upload_full = True
        self._pen_note_down(x, y, pressure)         # ✒ the pen measured (viewer/pen_check.py)
        pressure = self._pen_pressure(pressure)     # ... and its pressure fitted to the hand
        if self.brush_settings.get('mode') == 'sharpen' and not self._sharpen_on_card():
            self.status.showMessage("🔍 Sharpen works on the graphics card only — not "
                                    "available here", 4000)
            return
        # strokes on the card ahead of memory (_card_lay): only plain painting goes
        # on over them as they are - erasing, the modes that move paint, a brush
        # blend work on the layer's image in memory, so that catches up first
        if (any(getattr(l, 'card_ahead', None) for l in self.layers)
                and (self.brush_settings.get('mode', 'paint') not in ('paint', 'knife')
                     or self._brush_blend() is not None)):
            try:
                self._card_flush()
            except Exception as e:
                print(f"memory catching up with the card before the stroke failed: {e!r}")

        # 🎨 PEN PRESSURE: Store initial pressure immediately
        if self.pen_pressure_enabled:
            self._current_pressure = pressure
            pass
        
        # Initialize stroke data with pressure information, but mark first point's pressure as pending
        self.current_stroke = [(x, y, -1)] # Use -1 to indicate pending pressure
        self._cursor_stroke_started()
        self._cursor_follow_pressure(pressure if self.pen_pressure_enabled else None)
        self._stamp_trail = None
        self.is_drawing_free_stroke = True
        self.last_draw_point = None # Reset last draw point
        
        # ⚡ AGGRESSIVE CACHING: Pre-calculate all coordinate conversion data
        try:
            # Get current display state once and cache it
            label = self.image_label
            if not label or not label.pixmap() or label.pixmap().isNull():
                self.is_drawing_free_stroke = False     # (not left marked as under way)
                return
                
            # Cache display parameters for ultra-fast coordinate conversion
            self.drawing_cache = {
                'label_size': label.size(),
                'zoom_factor': label.zoom_factor,
                'pan_offset_x': label.pan_offset_x,
                'pan_offset_y': label.pan_offset_y,
                'rotation': self.rotation_angle,
                'flipped_h': self.flipped_h,
                'flipped_v': self.flipped_v
            }
            
            # Original image dimensions, once
            original_size = self.loaded_image_size()
            if original_size is None:
                return
            self.drawing_cache['original_size'] = original_size
            
            # Pre-calculate display transformation matrices
            rotation = self.drawing_cache['rotation']
            original_size = self.drawing_cache['original_size']
            
            if rotation == 90 or rotation == 270:
                display_reference_size = QSize(original_size.height(), original_size.width())
            else:
                display_reference_size = original_size
            
            label_size = self.drawing_cache['label_size']
            base_scaled = display_reference_size.scaled(label_size, Qt.KeepAspectRatio)
            
            zoom_factor = self.drawing_cache['zoom_factor']
            zoomed_width = int(base_scaled.width() * zoom_factor)
            zoomed_height = int(base_scaled.height() * zoom_factor)
            
            draw_x = (label_size.width() - zoomed_width) // 2 + int(self.drawing_cache['pan_offset_x'])
            draw_y = (label_size.height() - zoomed_height) // 2 + int(self.drawing_cache['pan_offset_y'])
            
            # Cache all transformation parameters
            self.drawing_cache.update({
                'display_reference_size': display_reference_size,
                'zoomed_width': zoomed_width,
                'zoomed_height': zoomed_height,
                'draw_x': draw_x,
                'draw_y': draw_y
            })
            
            # ⚡ DIRECT-TO-SCREEN: Create temporary overlay for real-time drawing
            current_pixmap = label.pixmap()
            # In the screen's own pixels where it can be (see _live_scale_wanted):
            # at 150 % a 2548 px wide window is 3822 real pixels, and the stroke
            # made at 2548 was stretched 1.5x on screen - and burnt into the
            # layer like that when the pen lifted (the soft look).
            self._live_scale = self._live_scale_wanted()
            self._make_stroke_buffers(current_pixmap.size(), self._live_scale)

            # Initialize last point for incremental drawing
            self.last_draw_point = None
            self._start_stamp_trail(x, y)
            if self._live_scale != 1.0 and getattr(self, '_stamp_trail', None) is None:
                # (no stamp trail after all: the round pen draws in window px)
                self._live_scale = 1.0
                self._make_stroke_buffers(current_pixmap.size(), 1.0)
            if ((self.active_layer.blend != 'Normal' or self.active_layer.impasto)
                    and not self.active_layer.has_content() and self.__dict__.get('_gpu_display')):
                # a blended layer's first stroke: the (empty) layer into the GPU
                # canvas's scene, for the stroke to be laid into it (_live_merge);
                # ⛰ an impasto layer's: to be lit with it (_live_merge_impasto)
                gpu = self.__dict__.get('_gpu_canvas')
                scene = self._gpu_scene() if gpu is not None else None
                if scene is not None:
                    gpu.set_scene(*scene)
            # Straight to the screen: each frame as soon as the pen events
            # in hand are painted, no fixed wait (the old 8 ms was up to a
            # frame of lag). Under the effects or erasing, the view is made
            # again each frame, so that keeps its pace.
            self._live_direct, self._live_dirty = False, None
            self._erase_live = None
            self.stroke_update_timer.setInterval(0 if self._live_direct_ok() else 8)
            # The round pen's transparency, for the stroke as a whole (it is
            # drawn solid into the buffer). Textured stamps carry their own.
            self._live_ink_alpha = (1.0 if self._stamp_trail is not None
                                    else self.line_transparency / 255.0)
            if self._stamp_trail is not None and self._stamp_trail.settings['mode'] == 'water':
                self._live_ink_alpha = 0.35     # 💦 a sheen where the water goes, not paint
            self._brush_blend_start()       # 🖍 / 🕘 in a blend mode: what is under it, kept

            pass
            self.status.showMessage("Ultra-fast real-time free drawing active")
            
        except Exception as e:
            print(f"Error initializing drawing cache: {e}")
            self.is_drawing_free_stroke = False

    @staticmethod
    def _stroke_cache_to_screen(cache, x, y):
        """Image coords -> label coords for the live brush stroke.

        The same flip-then-clockwise-turn as _mark_display_mapper, kept in
        floats, so the stroke under the pen is where it will be committed.
        The old version flipped in screen space after turning, which only
        matched a mirror-image error in the click maths.
        """
        size = cache['original_size']          # unrotated picture
        w, h = size.width(), size.height()
        rotation = cache['rotation']
        if rotation in (90, 270):
            scale_x = cache['zoomed_width'] / h
            scale_y = cache['zoomed_height'] / w
        else:
            scale_x = cache['zoomed_width'] / w
            scale_y = cache['zoomed_height'] / h
        fx = w - x if cache['flipped_h'] else x
        fy = h - y if cache['flipped_v'] else y
        if rotation == 90:
            sx, sy = (h - fy) * scale_x, fx * scale_y
        elif rotation == 180:
            sx, sy = (w - fx) * scale_x, (h - fy) * scale_y
        elif rotation == 270:
            sx, sy = fy * scale_x, (w - fx) * scale_y
        else:
            sx, sy = fx * scale_x, fy * scale_y
        return sx + cache['draw_x'], sy + cache['draw_y']

    def add_free_draw_point(self, x, y, pressure=1.0):
        """⚡ INCREMENTAL PAINTING: Add point with ultra-fast incremental drawing"""
        if not self.is_drawing_free_stroke or not self.drawing_cache:
            return

        self._pen_note_move(x, y, pressure)
        pressure = self._pen_pressure(pressure)
        # Add to stroke data (store original coordinates with pressure)
        self.current_stroke.append((x, y, pressure))
        self._cursor_follow_pressure(pressure if self.pen_pressure_enabled else None)
        if self._stamp_trail is not None:
            self._paint_live_stamps(self._stamp_trail.add(x, y, pressure, self._current_tilt()))
            self.refresh_texture_cursor()
            return

        # ⚡ ULTRA-FAST coordinate conversion using cached data
        cache = self.drawing_cache
        label_size = cache['label_size']
        zoom_factor = cache['zoom_factor']

        final_x, final_y = self._stroke_cache_to_screen(cache, x, y)

        # ⚡ INCREMENTAL PAINTING: Only paint the new segment
        if self.last_draw_point is not None:
            # A single round-capped/round-joined line already renders smoothly, so we
            # paint one segment per point instead of subdividing it into many collinear
            # micro-segments (which only added CPU cost and made the pen feel heavy).
            self._paint_stroke_segment_realtime(self.last_draw_point, (final_x, final_y), pressure)
        else:
            # First point - paint a small dot with correct pressure
            # 🎨 PEN PRESSURE: Ensure first point uses the actual pressure, not default
            if self.pen_pressure_enabled:
                self._current_pressure = pressure
            self._paint_stroke_segment_realtime((final_x, final_y), (final_x, final_y), pressure)

        self.last_draw_point = (final_x, final_y)

    def _pressure_to_thickness(self, pressure, base=None):
        """🎨 SINGLE SOURCE OF TRUTH: Map pen pressure to line thickness.

        Used by BOTH the live preview (while drawing) and the final committed
        render (after pen release) so the stroke keeps the exact same width.
        When pen pressure is disabled, returns the plain base thickness.
        """
        base = max(1, int(base if base is not None else self.line_thickness))
        if not self.pen_pressure_enabled:
            return base

        # 🎨 ENHANCED PRESSURE MAPPING: Use a curve for more natural feel
        # Apply a slight curve to make light pressure more usable
        curved_pressure = max(0.0, pressure) ** 0.8  # Power curve for natural response

        # Map pressure to thickness with a better range
        min_thickness = max(1, int(base * 0.2))   # Minimum 20% of base thickness
        max_thickness = int(base * 1.5)           # Maximum 150% of base thickness
        thickness_range = max_thickness - min_thickness
        base_thickness = min_thickness + int(thickness_range * curved_pressure)
        return max(1, base_thickness)

    def _paint_stroke_segment_realtime(self, start_point, end_point, pressure=1.0):
        """⚡ ULTRA-FAST: Hybrid drawing with performance/quality options and pressure support"""
        if not self.temp_stroke_overlay:
            return
            
        # Choose drawing method based on performance mode and antialiasing settings
        # Use smooth drawing more aggressively for better quality, especially for free draw
        use_smooth = self.line_antialiasing or not self.performance_mode or self.free_draw_mode
        
        # 🎨 PEN PRESSURE: Improved pressure handling with better interpolation
        if self.pen_pressure_enabled:
            # Use the pressure parameter with better fallback logic
            if pressure != 1.0:
                actual_pressure = pressure
            elif hasattr(self, '_current_pressure') and self._current_pressure != 1.0:
                actual_pressure = self._current_pressure
            elif hasattr(self, '_tablet_pressure') and self._tablet_pressure != 1.0:
                actual_pressure = self._tablet_pressure
            else:
                actual_pressure = 1.0

            # 🎨 Use shared formula so the final render matches this preview exactly
            dynamic_thickness = self._pressure_to_thickness(actual_pressure)
        else:
            dynamic_thickness = max(1, self.line_thickness)
        
        if use_smooth:
            # ✨ HIGH-QUALITY: Use QPainter with antialiasing for smooth lines
            self._paint_smooth_segment(start_point, end_point, dynamic_thickness)
        else:
            # ⚡ ULTRA-FAST: Direct pixel manipulation for maximum speed
            self._paint_fast_segment(start_point, end_point, dynamic_thickness)
        
        # ⚡ TIMER-BASED UPDATE: Schedule a display refresh. Use a "start only if
        # not already pending" pattern (NOT stop+restart): restarting on every pen
        # move meant a continuous fast stroke never left an idle gap for the timer
        # to fire, so the line only appeared once the pen slowed/lifted. This way
        # the overlay refreshes at a steady cadence *during* the stroke.
        if not self.stroke_update_timer.isActive():
            self._schedule_live_frame()

    def _paint_smooth_segment(self, start_point, end_point, thickness=None):
        """✨ HIGH-QUALITY: Smooth antialiased line drawing with improved interpolation"""
        if not hasattr(self, '_stroke_image'):
            self._stroke_image = self.temp_stroke_overlay.toImage()
            
        # Use provided thickness directly - it's already calculated with pressure
        line_thickness = thickness if thickness is not None else self.line_thickness
        
        # Create painter for smooth drawing with proper error handling
        painter = QPainter()
        if not painter.begin(self._stroke_image):
            print("ERROR: Failed to begin painting on stroke image")
            return
            
        try:
            # ✨ ENHANCED ANTIALIASING: Use highest quality rendering
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            painter.setRenderHint(QPainter.VerticalSubpixelPositioning, True)
            painter.setRenderHint(QPainter.LosslessImageRendering, True)
            
            # Solid here: the ink's transparency goes on the stroke as a whole
            # when it is shown (see _live_ink_alpha) - per piece, every
            # overlap of the round-ended pieces built the colour up.
            line_color_with_alpha = QColor(self.line_color)
            line_color_with_alpha.setAlpha(255)
            pen = QPen(line_color_with_alpha, line_thickness, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(pen)
            
            # Get coordinates
            x0, y0 = start_point
            x1, y1 = end_point

            # A round cap + round join pen renders a straight segment perfectly
            # smooth on its own; subdividing it into collinear sub-segments only
            # multiplied painter work and made fast strokes feel laggy.
            painter.drawLine(x0, y0, x1, y1)
            r = line_thickness / 2.0 + 2
            self._mark_live_dirty(QRectF(QPointF(x0, y0), QPointF(x1, y1)).normalized()
                                  .adjusted(-r, -r, r, r).toAlignedRect())

        finally:
            painter.end()

    def _paint_fast_segment(self, start_point, end_point, thickness=None):
        """⚡ ULTRA-FAST: Direct pixel manipulation for maximum speed"""
        if not hasattr(self, '_stroke_image'):
            self._stroke_image = self.temp_stroke_overlay.toImage()
            
        # Use provided thickness directly - it's already calculated with pressure
        line_thickness = thickness if thickness is not None else self.line_thickness
            
        image = self._stroke_image

        # ⚡ ULTRA-FAST: Bresenham's algorithm for direct pixel access
        x0, y0 = int(start_point[0]), int(start_point[1])
        x1, y1 = int(end_point[0]), int(end_point[1])
        r = int(line_thickness) // 2 + 2
        self._mark_live_dirty(QRect(min(x0, x1) - r, min(y0, y1) - r,
                                    abs(x1 - x0) + 2 * r + 1, abs(y1 - y0) + 2 * r + 1))
        
        # Handle single point (dot) - ultra-fast
        if x0 == x1 and y0 == y1:
            if 0 <= x0 < image.width() and 0 <= y0 < image.height():
                image.setPixel(x0, y0, self._get_pixel_color())
            return
            
        # ⚡ OPTIMIZED BRESENHAM: Integer-only arithmetic for maximum speed
        dx = abs(x1 - x0)
        dy = abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx - dy
        
        # Pre-calculate bounds and color
        width = image.width()
        height = image.height()
        pixel_color = self._get_pixel_color()
        
        # Draw thicker lines if needed
        if line_thickness == 1:
            # Single pixel line
            while True:
                if 0 <= x0 < width and 0 <= y0 < height:
                    image.setPixel(x0, y0, pixel_color)
                    
                if x0 == x1 and y0 == y1:
                    break
                    
                e2 = 2 * err
                if e2 > -dy:
                    err -= dy
                    x0 += sx
                if e2 < dx:
                    err += dx
                    y0 += sy
        else:
            # Multi-pixel thickness - draw multiple parallel lines
            for t in range(-(line_thickness//2), line_thickness//2 + 1):
                cx0, cy0 = x0, y0
                cx1, cy1 = x1, y1
                
                # Offset perpendicular to line direction
                if dx > dy:
                    cy0 += t
                    cy1 += t
                else:
                    cx0 += t
                    cy1 += t
                
                # Draw offset line
                dx_t = abs(cx1 - cx0)
                dy_t = abs(cy1 - cy0)
                sx_t = 1 if cx0 < cx1 else -1
                sy_t = 1 if cy0 < cy1 else -1
                err_t = dx_t - dy_t
                
                while True:
                    if 0 <= cx0 < width and 0 <= cy0 < height:
                        image.setPixel(cx0, cy0, pixel_color)
                        
                    if cx0 == cx1 and cy0 == cy1:
                        break
                        
                    e2 = 2 * err_t
                    if e2 > -dy_t:
                        err_t -= dy_t
                        cx0 += sx_t
                    if e2 < dx_t:
                        err_t += dx_t
                        cy0 += sy_t

    def _get_pixel_color(self):
        """Get pixel color value for direct pixel access in ARGB32 format"""
        # Convert QColor to ARGB32 format for QImage.setPixel with current transparency
        color = QColor(self.line_color)
        color.setAlpha(255)     # solid: transparency goes on the whole stroke (_live_ink_alpha)
        return (color.alpha() << 24) | (color.red() << 16) | (color.green() << 8) | color.blue()

    def _reset_stroke_image(self):
        """Reset the stroke image to prevent painter conflicts"""
        if hasattr(self, '_stroke_image'):
            # Clear the reference to allow garbage collection
            self._stroke_image = None

    def _erase_on_card(self):
        """🧽 The eraser's stroke is shown by the graphics card alone: its rub
        (laid on the card, _gpu_flat) is taken out of the active layer in the
        layer's own shader each frame (GpuView liveErase - as a paint stroke is
        laid into it: _live_merge_tooth / _live_merge_impasto / _live_merge),
        the tooth, the relief's light and the blend mode then over what is
        left. Nothing is read back and no frame is put together by the CPU
        (_erase_partial made the view's three parts at every stroke's start:
        0.15 s on a flat layer, 0.45 s on an impasto one, seconds the first
        time - and read the rub back every frame). False where it cannot (no
        GPU stroke or canvas, a shader that failed): _erase_partial then.
        (Paint still flowing on the layer never meets it: every stroke's start
        bakes that first - _start_stamp_trail. A selection held is no matter:
        its marks are out of the layer's texture already.)
        When the pen lifts the rub goes into the layer's texture on the card
        as a paint stroke does (_card_ahead_wanted / _card_lay)."""
        if not self._brush_erasing() or self.__dict__.get('_erase_live') is not None:
            return False        # (not erasing - or this stroke went the CPU's way already)
        gpu = self.__dict__.get('_gpu_canvas')
        if (self.__dict__.get('_gpu_flat') is None or not self.__dict__.get('_gpu_display')
                or gpu is None or not gpu.active or gpu.failed
                or getattr(gpu, '_tooth_failed', False) or getattr(gpu, '_textures_failed', False)
                or getattr(gpu, '_impasto_failed', False)
                or self.__dict__.get('_flow') is not None):
            return False
        layer = self.active_layer
        return bool(layer in self.layers and layer.visible and (layer.raster or {}).get('canvas'))

    def _erase_partial(self):
        """🧽 An erase stroke's frame, made only where it changed: what is
        under the active layer, the layer itself and what is over it are
        made once when the stroke starts; each frame puts the changed piece
        together from them (the layer with the rub taken out) and the label
        repaints just that. Making the whole view again for every move -
        all the layers and effects - cost ~35-60 ms. False where it cannot
        (effects over the paint, overlays, blend modes over the layer)."""
        live = self.__dict__.get('_erase_live')
        if live is None:
            try:
                live = self._erase_parts()
            except Exception as e:
                print(f"🧽 Erase: whole redraws ({e})")
                live = False
            self._erase_live = live
        if not live:
            return False
        rub = getattr(self, '_stroke_image', None)
        frame = live['frame']
        if rub is None or rub.size() != frame.size():
            self._erase_live = False
            return False
        dirty, self._live_dirty = self._live_dirty, None
        self._live_direct = True
        label = self.image_label
        if dirty is None:
            label.update()
            return True
        area = dirty.adjusted(-2, -2, 2, 2).intersected(frame.rect())
        if area.isEmpty():
            return True
        origin = QPoint(0, 0)
        piece = QImage(area.size(), QImage.Format_ARGB32_Premultiplied)
        p = QPainter(piece)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.drawImage(origin, live['under'], area)
        layer_part = live['active'].copy(area)
        lp = QPainter(layer_part)
        lp.setCompositionMode(QPainter.CompositionMode_DestinationOut)
        lp.setOpacity(getattr(self, '_live_ink_alpha', 1.0))
        lp.drawImage(origin, rub, area)
        lp.end()
        p.setCompositionMode(live['mode'])
        p.setOpacity(live['opacity'])
        p.drawImage(origin, layer_part)
        p.setOpacity(1.0)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        if live['above'] is not None:
            p.drawImage(origin, live['above'], area)
        p.end()
        fp = QPainter(frame)
        fp.setCompositionMode(QPainter.CompositionMode_Source)
        fp.drawImage(area.topLeft(), piece)
        fp.end()
        pm = label.pixmap()
        dpr = pm.devicePixelRatio() if pm is not None and not pm.isNull() else 1.0
        ox = (label.width() - round(frame.width() / dpr)) // 2
        oy = (label.height() - round(frame.height() / dpr)) // 2
        self._live_update(QRect(int(area.x() / dpr) + ox - 1, int(area.y() / dpr) + oy - 1,
                           int(area.width() / dpr) + 3, int(area.height() / dpr) + 3))
        return True

    def _erase_parts(self):
        """The three images _erase_partial puts together, or False."""
        rub = getattr(self, '_stroke_image', None)
        label = self.image_label
        pm = label.pixmap()
        if (rub is None or pm is None or pm.isNull() or not self.current_image
                or self._fx_layers_on() or self._live_with_effects()
                or self._fixed_overlays_on() or not self.lines_visible
                or self._sel is not None):
            return False
        layer = self.active_layer
        if layer not in self.layers or not layer.visible:
            return False
        index = self.layers.index(layer)
        above = [l for l in self.layers[index + 1:] if l.visible and l.has_content()]
        if any(l.blend != 'Normal' for l in above):
            return False
        if not self.image_visible and any(l.blend != 'Normal' for l in self.layers
                                          if l.visible and l.has_content()):
            return False
        w, h = rub.width(), rub.height()
        if (pm.width(), pm.height()) != (w, h):
            return False
        params = self._fx_view_params()
        view = (w, h, *params)
        fmt = QImage.Format_ARGB32_Premultiplied
        if self.image_visible:
            under = self._scale_pixmap(self.original_pixmap, self.current_image).toImage().convertToFormat(fmt)
            if (under.width(), under.height()) != (w, h):
                return False
        else:
            under = QImage(w, h, fmt)
            self._fill_canvas(under)
        sheet = self._under_sheet_layer()
        below = {id(l) for l in self.layers[:index]}
        p = QPainter(under)
        self._paint_marks(p, w, h, *params,
                          which=lambda l: id(l) in below or (sheet is not None and l is sheet))
        p.end()
        active = self._layer_image(layer, under, view) if layer.has_content() else None
        if active is None:
            active = QImage(w, h, fmt)
            active.fill(Qt.transparent)
        top = None
        if above:
            top = QImage(w, h, fmt)
            top.fill(Qt.transparent)
            ids = {id(l) for l in above}
            p = QPainter(top)
            self._paint_marks(p, w, h, *params, which=lambda l: id(l) in ids)
            p.end()
        mode = (BLEND_MODES[layer.blend] if self.image_visible
                else QPainter.CompositionMode_SourceOver)
        # The frame as on screen now (the layer whole), changed piece by piece.
        frame = under.copy()
        p = QPainter(frame)
        p.setCompositionMode(mode)
        p.setOpacity(layer.opacity / 100)
        p.drawImage(0, 0, active)
        p.setOpacity(1.0)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        if top is not None:
            p.drawImage(0, 0, top)
        p.end()
        return {'under': under, 'active': active, 'above': top, 'frame': frame,
                'mode': mode, 'opacity': layer.opacity / 100}

    def _live_scale_wanted(self):
        """Live stroke pixels per window pixel for the stroke starting: the
        screen's own scale (1.5 at 150 %) for a textured stroke in Paint drawn
        straight over the view - so it is as sharp as the screen, and burnt
        into the layer (as fine now, see _canvas_top_scale) 1:1. 1 where the
        stroke works with the view's pixels (Blend, Smudge, Smear, Push, Pick,
        History, the eraser, the effects) - those read the view at its size."""
        try:
            dpr = float(self.image_label.devicePixelRatioF())
        except Exception:
            return 1.0
        if (dpr <= 1.01 or self._brush_texture() is None
                or self.brush_settings.get('mode') not in ('paint', 'knife') or not self._live_direct_ok()
                or self._brush_blend() is not None):        # (blends with the view, at its size)
            return 1.0
        return dpr

    def _make_stroke_buffers(self, size, scale):
        """The live stroke's buffers, *size* (window px) times *scale*."""
        w, h = max(1, math.ceil(size.width() * scale)), max(1, math.ceil(size.height() * scale))
        self.temp_stroke_overlay = self._clear_buffer(w, h, None)
        # ⚡ PRE-ALLOCATE: Create QImage for direct pixel access
        self._stroke_image = self._clear_buffer(w, h, QImage.Format.Format_ARGB32)

    def _clear_buffer(self, w, h, fmt):
        """A see-through image (*fmt*; None: a pixmap) of the screen's size for
        the stroke starting now - the last stroke's, as it is, when nothing was
        ever drawn into it. The graphics card lays the stroke, and these stayed
        empty: made and cleared again all the same, three of them (7.7 million
        pixels each at 4K), ~8 ms of every pen-down. Whether one was drawn into
        is the image's own cacheKey: Qt gives it a new one at every change (a
        painter opened on it, its bits taken to write) - nothing to keep track
        of by hand, no writer to forget."""
        pool = self.__dict__.setdefault('_clear_buffers', {})
        key = (w, h, fmt)
        kept = pool.get(key)
        if kept is not None and kept[0].cacheKey() == kept[1]:
            return kept[0]
        if len(pool) > 6:
            pool.clear()            # (other sizes: the window was resized)
        buffer = QPixmap(w, h) if fmt is None else QImage(w, h, fmt)
        buffer.fill(Qt.transparent)
        pool[key] = (buffer, buffer.cacheKey())
        return buffer

    def _brush_blend(self):
        """🖍 / 🕘 Brush blend: the QPainter mode the stroke being drawn (or
        about to be) blends with what is under it in, or None (Normal, or a
        mode it does not apply to)."""
        s = getattr(self, 'brush_settings', None) or {}
        name = s.get('brush_blend', 'Normal')
        if name == 'Normal' or name not in BLEND_MODES or s.get('mode') not in ('paint', 'knife', 'history'):
            return None
        if self._brush_erasing() or getattr(self, 'eraser_mode', False):
            return None
        return BLEND_MODES[name]

    def _brush_blend_start(self):
        """The stroke starting blends (see _brush_blend): what is under it -
        the picture and the layers up to this one, as Sample 'below' reads
        them - kept at the stroke buffer's size, and the blended preview."""
        self._bb_under = self._bb_preview = self._bb_note = None
        mode = self._brush_blend()
        image = getattr(self, '_stroke_image', None)
        if mode is None or image is None or image.isNull():
            return
        under = self._sample_image('below', size=image.size())
        if under is None or under.isNull():
            return
        if under.size() != image.size():
            under = under.scaled(image.size(), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        self._bb_mode = mode
        self._bb_under = under.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        self._bb_preview = QImage(image.size(), QImage.Format_ARGB32_Premultiplied)
        self._bb_preview.fill(Qt.transparent)

    def _brush_blended(self, stroke, rect, ink=1.0, halo=None, gpu=False, keep=None):
        """What the stroke makes of what is under it inside *rect* (stroke
        buffer px): blended in the brush's mode, opaque where the stroke
        touches, see-through elsewhere (premultiplied ARGB32). *halo* (the
        stroke buffer's size): 💦 its wet bleed, blended in the same mode and
        laid see-through - as much as the bleed is there (opaque, a faint
        bleed would keep a wide box of what was under it). *keep* (a list):
        made on the card, its framebuffer is put there (gpu_wet.bake)."""
        import numpy as np
        under = self._bb_under.copy(rect).convertToFormat(QImage.Format_ARGB32_Premultiplied)
        piece = stroke.copy(rect)
        if gpu and not self._bake_gpu_failed:
            # 🎮 on the card (drawing/gpu_wet.bake); the numpy below is the fallback.
            # (*gpu*: the pen-up's whole stroke - the live preview's small
            # pieces each frame cost more in buffers and a read back than this)
            try:
                from random_image_viewer.drawing import gpu_wet
                from random_image_viewer.widgets.gpu_view import GpuView
                mode = GpuView._blend_id(self._bb_mode)
                if mode is not None:
                    return gpu_wet.bake(under, piece.convertToFormat(QImage.Format_ARGB32_Premultiplied),
                                        halo.copy(rect) if halo is not None else None, mode, ink, keep=keep)
            except Exception as e:
                print(f"🖍 brush blend bake on the graphics card off (on the CPU): {e!r}")
                type(self)._bake_gpu_failed = True
        out = under.copy()
        p = QPainter(out)
        p.setOpacity(ink)
        p.setCompositionMode(self._bb_mode)
        p.drawImage(0, 0, piece)
        p.end()
        alpha = self._image_words(piece.convertToFormat(QImage.Format_ARGB32_Premultiplied)) >> 24
        words = self._image_words(out)
        if halo is not None:
            wet = halo.copy(rect).convertToFormat(QImage.Format_ARGB32_Premultiplied)
            bled = under.copy()
            p = QPainter(bled)
            p.setOpacity(ink)
            p.setCompositionMode(self._bb_mode)
            p.drawImage(0, 0, wet)
            p.end()
            # bled = under (1 - a) + B a: B a (premultiplied, alpha a) is bled - under (1 - a)
            a = ((self._image_words(wet) >> 24).astype(np.float32) * ink / 255.0)[..., None]
            sh = np.array([0, 8, 16], np.uint32)
            b = ((self._image_words(bled)[..., None] >> sh) & 0xFF).astype(np.float32)
            u = ((self._image_words(under.convertToFormat(QImage.Format_ARGB32_Premultiplied))[..., None]
                  >> sh) & 0xFF).astype(np.float32)
            rgb = np.clip(b - u * (1.0 - a), 0.0, a * 255.0).astype(np.uint32)
            only = (alpha == 0) & (a[..., 0] > 0.0)
            soft = ((np.round(a[..., 0] * 255.0).astype(np.uint32) << 24)
                    | (rgb[..., 2] << 16) | (rgb[..., 1] << 8) | rgb[..., 0])
            words = np.where(only, soft, np.where(alpha == 0, 0, words)).astype(np.uint32)
        else:
            words[alpha == 0] = 0
        w, h = out.width(), out.height()
        data = np.ascontiguousarray(words)
        result = QImage(data.data, w, h, w * 4, QImage.Format_ARGB32_Premultiplied).copy()
        return result

    def _brush_blend_refresh(self, rect=None):
        """The blended preview brought up to date inside *rect* (stroke px; None: all)."""
        image = getattr(self, '_stroke_image', None)
        preview = self.__dict__.get('_bb_preview')
        if preview is None or image is None:
            return
        if rect is None:
            rect = image.rect()
        else:
            rect = rect.toAlignedRect() if isinstance(rect, QRectF) else QRect(rect)
            rect = rect.adjusted(-2, -2, 2, 2).intersected(image.rect())
        if rect.isEmpty():
            return
        piece = self._brush_blended(image, rect, getattr(self, '_live_ink_alpha', 1.0))
        p = QPainter(preview)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.drawImage(rect.topLeft(), piece)
        p.end()

    def _bake_brush_blend(self, trail, stamps):
        """Pen up, a stroke in a brush blend mode: kept as what it made of what
        was under it - an image mark, like a Blend stroke (laid again later it
        would blend with whatever is there by then). True when kept."""
        import numpy as np
        if self.__dict__.get('_bb_under') is None:
            return False
        image = getattr(self, '_stroke_image', None)
        if image is None:
            return False
        halo = None
        own = None          # (the stroke's own picture, kept on the card: for its relief there)
        ahead_layer = None
        if trail is not None:
            # (on the card where it can be - below: then the stroke's own picture stays there too)
            if stamps and self._card_ahead_wanted(trail, blended=True):
                ahead_layer = self.active_layer
            render = self._finished_render(trail, stamps, keep=ahead_layer is not None) if stamps else None
            if isinstance(render, dict):
                own, render = render, None
                try:
                    from random_image_viewer.drawing import gpu_paint
                    from random_image_viewer.drawing.gpu_flat import read_kept
                    g = gpu_paint.shared()
                    g.current()
                    g.delete_sync(own.pop('sync', None))
                    got = read_kept(g, own['fbo'])
                    if got.format() != QImage.Format_ARGB32_Premultiplied and not self._deep_render_ok(trail):
                        got = got.convertToFormat(QImage.Format_ARGB32_Premultiplied)
                    render = (QTransform(own['to_screen']), got, own['box'].topLeft())
                except Exception as e:
                    print(f"🖍 the stroke kept on the card could not be read: {e!r}")
                    own = None
            render = render or (self._live_stroke_render(trail, stamps) if stamps else None)
            if render is None:
                return False
            to_screen, piece, top_left = render
            buffer = QImage(image.size(), QImage.Format_ARGB32_Premultiplied)
            buffer.fill(Qt.transparent)
            p = QPainter(buffer)
            p.drawImage(top_left, piece)
            p.end()
            box = QRect(top_left, piece.size()).intersected(buffer.rect())
            ink = 1.0
            if self._wet_applies() and trail.settings['mode'] == 'paint' and not self._flow_wanted():
                # 💦 bled into the wet canvas too, in the brush's mode (see _brush_blended)
                # (not where the wet paint flows: no wide blurred bleed there, on any path -
                # blended in Multiply over a dark sheet it was a dark disc round the stroke)
                wet = self._wet_halo(render, self.line_thickness * self.__dict__.get('_live_scale', 1.0))
                if wet is not None:
                    p0 = to_screen.map(QPointF(*wet['corners'][0]))
                    halo = QImage(image.size(), QImage.Format_ARGB32_Premultiplied)
                    halo.fill(Qt.transparent)
                    p = QPainter(halo)
                    at = QPoint(round(p0.x()), round(p0.y()))
                    p.drawImage(at, wet['image'])
                    p.end()
                    box = box.united(QRect(at, wet['image'].size())).intersected(buffer.rect())
        else:
            cache = self.drawing_cache
            if not cache or 'original_size' not in cache:
                return False
            size = cache['original_size']
            to_screen = self._picture_to_display(
                lambda px, py: self._stroke_cache_to_screen(cache, px, py), size.width(), size.height())
            buffer = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
            alpha = self._image_words(buffer) >> 24
            rows, cols = np.flatnonzero(alpha.any(1)), np.flatnonzero(alpha.any(0))
            if not len(rows):
                return False
            box = QRect(int(cols[0]), int(rows[0]), int(cols[-1] - cols[0]) + 1, int(rows[-1] - rows[0]) + 1)
            ink = getattr(self, '_live_ink_alpha', 1.0)
        if box.isEmpty():
            return False
        baked = [] if (own is not None and ahead_layer is not None) else None
        kept = self._brush_blended(buffer, box, ink, halo=halo, gpu=True, keep=baked)
        to_picture, ok = to_screen.inverted()
        if not ok:
            return False
        x, y, w, h = box.x(), box.y(), box.width(), box.height()
        corners = [to_picture.map(QPointF(px, py)) for px, py in ((x, y), (x + w, y), (x, y + h))]
        mark = ImageMark({'image': kept, 'corners': [(p.x(), p.y()) for p in corners]})
        clip = self.__dict__.get('_pending_clip')
        if clip:
            self._clip_image_mark(mark, clip)       # a shape run over: inside it only
        elif trail is not None and stamps:
            # ⛰ the brush it was laid with, for an impasto layer's relief: the
            # hairs' grooves, as a stroke has (pixels alone gave a thin flat
            # coat). Its corners now: moved later, the stamps go with them.
            mark['relief'] = {'stamps': list(stamps), 'fill_tip': trail.texture.path,
                              'flat': bool(trail.settings['flat']), 'corners': list(mark['corners']),
                              'body': float(trail.settings.get('body', 100)) / 100.0,
                              'heap': float(trail.settings.get('heap', 100)) / 100.0,
                              'comb': float(trail.settings.get('comb', 0)) / 100.0}
            if trail.texture.path != brushes.KNIFE:
                # (the stroke's own picture, for its relief: _lay_height_render)
                self._relief_render = (mark, (QTransform(to_screen), piece, top_left))
        if (baked and not clip and halo is None
                and (mark.get('relief') or not getattr(ahead_layer, 'impasto', None))):
            # 🎮 what it made is on the card as well (the bake's own framebuffer): from
            # there into the layer's texture - and the stroke's own picture, kept there,
            # as its relief into the thickness map's - with nothing painted by the CPU
            # now. (Memory has the pixels already: it lays them when it catches up.)
            try:
                from random_image_viewer.drawing import gpu_paint
                g = gpu_paint.shared()
                g.current()
                ob = own['box']
                mark.pending = {'to_screen': QTransform(to_screen), 'fbo': None, 'sync': g.fence(),
                                'tex': int(baked[0].texture()), 'size': (w, h), 'origin': box.topLeft(),
                                'box': QRect(box), 'bytes': 0,
                                'relief_tex': (int(own['fbo'].texture()), (ob.width(), ob.height()), ob.topLeft()),
                                'hold': (baked[0], own['fbo'])}
            except Exception as e:
                print(f"🖍 brush blend stroke not laid on the card, the usual way: {e!r}")
                mark.pending = None
        self.drawn_images.append(mark)
        self._undo_stack.append('image')
        if mark.pending is not None:
            done = False
            try:
                done = self._card_lay(ahead_layer, mark)
            except Exception as e:
                import traceback
                print(f"🖍 brush blend stroke not laid on the card, the usual way: {e!r}\n{traceback.format_exc()}")
                self._card_ahead_failed = True
            if done:
                mark.pending.pop('hold', None)      # (laid: the card's copies are done with)
            else:
                mark.pending = None
        return True

    def _live_direct_ok(self):
        """The stroke being drawn can go straight over the view: it is not
        rubbing paint out (🧽) and not drawn under the effects."""
        return not self._brush_erasing() and not self._live_with_effects()

    def live_stroke_overlay(self):
        """(image, opacity, composition mode or None) the label paints over
        the view while a stroke is drawn, or None."""
        if not (getattr(self, 'is_drawing_free_stroke', False) and getattr(self, '_live_direct', False)):
            return None
        erase = self.__dict__.get('_erase_live')
        if erase:
            return erase['frame'], 1.0, None        # 🧽 the view with the rub so far (see _erase_partial)
        image = getattr(self, '_stroke_image', None)
        if image is None or image.isNull():
            return None
        layer = self.active_layer
        preview = self.__dict__.get('_bb_preview')
        if preview is not None:
            # 🖍 / 🕘 brush blend: the stroke blended with what is under it (ink in it already)
            return preview, (layer.opacity / 100 if layer.visible else 0.0), None
        mode = BLEND_MODES[layer.blend] if layer.blend != 'Normal' else None
        ink = getattr(self, '_live_ink_alpha', 1.0)
        return image, (layer.opacity / 100 * ink if layer.visible else 0.0), mode

    def _mark_live_dirty(self, rect):
        """*rect* (stroke-image pixels) changed: repaint it at the next frame."""
        if rect is None or rect.isEmpty():
            return
        kept = getattr(self, '_live_dirty', None)
        self._live_dirty = rect if kept is None else kept.united(rect)
        # ... and to send up to its texture on the card (see _gpu_overlay)
        up = self.__dict__.get('_live_upload')
        self._live_upload = rect if up is None else up.united(rect)

    def _schedule_live_frame(self):
        """The stroke being drawn shown on screen: at once when the last
        frame was a while ago (the first dab never waits), else when the
        frame time is up - the pen events in between go into that one frame.
        Shown after every pen event (~200 a second, against the screen's
        60), the repaints took most of each event's time and with a big
        brush the app fell behind the pen."""
        if self.stroke_update_timer.interval() > 0 and not self._live_direct_ok():
            self.stroke_update_timer.start()        # the effects' own pace (see _show_live_with_effects)
            return
        since = time.perf_counter() - self.__dict__.get('_live_frame_t', 0.0)
        wait = self._LIVE_FRAME_S - since
        self.stroke_update_timer.start(0 if wait <= 0 else int(wait * 1000) + 1)

    def _live_update(self, rect):
        """The stroke being drawn changed in *rect* (canvas coords; None: all
        of it): repainted there - on the GPU canvas straight (going through
        the label, under the GPU canvas's native window, came back as the
        whole canvas each time), else on the label."""
        if self.__dict__.get('_gpu_display'):
            gpu = self.__dict__.get('_gpu_canvas')
            if gpu is not None and gpu.active:
                if (rect is None or self.__dict__.get('_gpu_flat') is not None
                        or self.__dict__.get('_flat_live') is not None
                        or self.__dict__.get('_bb_preview') is not None):
                    # (a stroke laid on the card: the whole canvas each frame -
                    # every layer is a texture there already, so it is cheap.
                    # A piece redrawn left a bare 1 px row along its top: Qt's
                    # own painting (the background, the clip) and the GL drawing
                    # (layers, the stroke) a row apart at its edge - a ladder of
                    # grey lines through the stroke while the pen was down.
                    # The same for a flat stroke laid on the CPU - 👆 Smudge,
                    # Blend, Smear, Push, and a brush blend's preview: a grey
                    # line along the bottom of the stroke's box, following the pen.)
                    gpu._full = True
                    gpu.update()
                else:
                    gpu.update_area(rect)
                return
        if rect is None:
            self.image_label.update()
        else:
            self.image_label.update(rect)

    def _blend_card(self, buffer, to_screen):
        """🎮 For Blend / Smudge worked on the card (drag_gl.BlendGL): what is
        under the stroke as the GPU canvas's grab (a framebuffer, kept there -
        nothing read back) and how wet the paint is as the drying clocks (made
        into wetness there), with the CPU's ways of making both if it paints the
        stroke after all - the *card* SmearStroke takes. None: not on the card."""
        from random_image_viewer.drawing import drag_gl
        if (not drag_gl.available() or buffer is None or buffer.isNull()
                or not self.__dict__.get('_gpu_display')):
            return None
        source = self.brush_settings.get('sample', 'below')
        size = buffer.size()
        got = self._gpu_sample(source, size=size, as_texture=True)
        if got is None:
            return None
        if got != 'blank':
            # (let go once the stroke has it: _start_stamp_trail)
            self.__dict__.setdefault('_blend_grabs', []).append(got)
        mode = self.brush_settings['mode']
        wet = None
        if mode in self._WET_MODES:
            spec = self._wet_card_spec(source)
            back, ok = to_screen.inverted()
            if spec is not None and ok:
                wet = (spec, back)
        wets = mode in self._WET_MODES
        card = {'under': got, 'wet': wet,
                'work': lambda: self._sample_image(size=size),
                'wet_map': lambda work: self._wet_for(work, to_screen, buffer) if wets else None,
                'backdrop': None, 'paint': None}
        if source == 'layer' and mode in ('smudge', 'push'):
            # on this layer alone: what is under it (and a push: the layer's own
            # paint, where it is shown faded or lit) - on the card as well
            differs = self._push_paint_differs()
            if mode == 'push' or not differs:
                more = self._layer_only_cards(size, backdrop=True, paint=mode == 'push' and differs)
                if more is None:
                    return None         # (the CPU's way, as a whole)
                card.update(more)
                card['backdrop_cpu'] = lambda: self._backdrop_view(size)
                card['paint_cpu'] = lambda: self._push_paint(size)
        return card

    def _gpu_flat_stroke(self, image, mode, history, texture, plain=False):
        """🎮 The flat stroke laid on the graphics card (drawing/gpu_flat:
        FlatStroke's look, ~0.3 ms a pen event instead of ~3 ms) while the GPU
        canvas is the display: the stroke as the screen shows it, in a layer
        of the screen's size on the card; read back once when the pen lifts
        and burnt in like the CPU's. None where it does not do: other modes,
        History, Spray, the plain canvas."""
        # (🧽 Erase too: the rub laid on the card, the piece that changed read
        # back each frame for _erase_partial - see _flush_flat_live)
        # (🕘 History too: the stroke's coverage laid on the card like any other,
        # the picture's pixels put in its place by the canvas's shader as it is
        # drawn and once more at the pen-up - _history_under, _history_render.
        # With a brush blend mode on top of it: the CPU's, as before.)
        if history and (self._brush_blend() is not None or self._history_picture() is None):
            return None
        if (not self.__dict__.get('_gpu_display') or image is None
                or mode not in ('paint', 'erase', 'history')
                # (a brush blend mode: blended on the card too, see _gpu_overlay -
                # unless that shader would not, then the CPU's _brush_blend_refresh)
                or (self._brush_blend() is not None and not self._gpu_brush_blend_ok())
                or texture is None or self.__dict__.get('_gpu_flat_failed')):
            return None
        # a tip not dragged flat builds up, stamp over stamp - on the card too
        # (GpuBuildStroke; the spray's specks: GpuSprayStroke). They were laid by
        # the CPU as the pen moved: ~1 ms a stamp, a big spray 17 ms a pen event.
        # (*plain*: the tip's coverage alone, dragged flat - for an effect shown through
        # it, _tile_fx_start - whatever the brush would lay of its own)
        build = not self._stamp_trail.settings['flat'] and not history and not plain   # (History is always flat)
        spray = bool(getattr(texture, 'procedural', False))
        if not build and (spray or (self._stamp_trail.speckled and history)):
            # (a spray dragged flat, History speckled: the CPU's FlatStroke lays that -
            # a Paint stroke speckled all along is the card's: GpuFlatStroke._speck_field)
            return None
        water = None if (build or plain) else getattr(texture, 'watercolor', None)
        if water is not None:
            # 💧 the wash on the card too (gpu_water) - unless that failed once
            from random_image_viewer.drawing import gpu_water
            if not gpu_water.available():
                return None
        charcoal = None if (build or plain) else getattr(texture, 'charcoal', None)
        if charcoal is not None:
            # ✏ charcoal is laid only on the card (gpu_charcoal)
            from random_image_viewer.drawing import gpu_charcoal
            if not gpu_charcoal.available():
                return None
        try:
            from random_image_viewer.drawing.gpu_paint import GpuLayer, GpuFlatStroke
            from random_image_viewer.drawing.gpu_flat import GpuBristleStroke
            w, h = image.width(), image.height()
            layer = self.__dict__.get('_gpu_flat_layer')
            if layer is None or (layer.width, layer.height) != (w, h):
                if layer is not None:
                    try:
                        layer.release()
                    except Exception:
                        pass
                layer = self._gpu_flat_layer = GpuLayer(w, h, precision='byte')
            self._gpu_flat_dirty = False
            if build:
                from random_image_viewer.drawing.gpu_flat import GpuBuildStroke, GpuSprayStroke
                return GpuSprayStroke(layer) if spray else GpuBuildStroke(layer)
            if water is not None:
                from random_image_viewer.drawing.gpu_water import GpuWaterStroke
                return GpuWaterStroke(layer, texture)
            if charcoal is not None:
                from random_image_viewer.drawing.gpu_charcoal import GpuCharcoalStroke
                return GpuCharcoalStroke(layer, texture)
            if brushes.is_bristles(texture) and not plain:
                # 🖌 every hair a strip on the card, a pen event one draw: a
                # couple of hundred hairs at ~0.5 ms (the CPU's lines: ~15 ms)
                return GpuBristleStroke(layer, brushes.BristleStroke(QRect(0, 0, w, h), buffers=False))
            return GpuFlatStroke(layer)
        except Exception as e:
            if water is not None:
                from random_image_viewer.drawing import gpu_water
                gpu_water.failed(e)
                return None
            if charcoal is not None:
                from random_image_viewer.drawing import gpu_charcoal
                gpu_charcoal.failed(e)
                return None
            print(f"🎮 GPU brush off, the CPU one paints: {e}")
            self._gpu_flat_failed = True
            return None

    def _tile_fx_start(self, image, texture, tiles_of, amount, how):
        """Noise / Distort on the card: the brush's coverage laid there as a
        flat stroke's, the effect made once a tile and shown through it
        (brushes.EffectTiles). False when it cannot - then the CPU's stroke."""
        self._tile_fx = None
        under = self._blend_under
        if (under is None or under.size() != image.size() or os.environ.get('OVA_NO_TILE_FX')
                or under.format() != QImage.Format_ARGB32_Premultiplied):
            return False
        gflat = self._gpu_flat_stroke(image, 'paint', False, texture, plain=True)
        if gflat is None:
            return False
        try:
            tiles = tiles_of(under, amount, into=self.__dict__.get('_tile_fx_image'), **how)
        except Exception as e:
            print(f"effect by tiles off for this stroke: {e!r}")
            gflat.cancel()
            return False
        note = self.__dict__.get('_tile_fx_note')
        if note is None or tiles.image is not self.__dict__.get('_tile_fx_image'):
            note = self._tile_fx_note = {'key': None, 'rects': [], 'all': True, 'mip': False}
        self._tile_fx_image = tiles.image
        self._gpu_flat = gflat
        self._tile_fx = {'tiles': tiles, 'note': note}
        return True

    def _noise_grain_ready(self):
        """🌫 Noise's grain for the settings in hand made on the card now, when
        they are picked - not at the next pen-down (a big Clouds grain is ~0.4 s
        of FFT, once for each kind / size / colour: gpu_fx._grain_texture)."""
        s = self.brush_settings
        if s.get('mode') != 'noise' or not self.__dict__.get('_gpu_display'):
            return
        try:
            from random_image_viewer.drawing import gpu_fx
            if not gpu_fx.available():
                return
            scale = self._live_scale_wanted()       # (as the next pen-down sets it)
            gpu_fx.grain_ready(s.get('noise_kind', 'film'), max(1, round(int(s.get('noise_size', 1)) * scale)),
                               int(s.get('noise_color', 0)))
        except Exception as e:
            print(f"🌫 Noise's grain not made ahead: {e!r}")

    def _card_fx_grab(self, buffer):
        """🎮 For Noise / Distort on the card: what is under the stroke as the
        GPU canvas's grab (a framebuffer, let go once the effect is made from
        it - see _blend_grabs), or 'blank', or None: not on the card."""
        from random_image_viewer.drawing import gpu_fx
        if (not gpu_fx.available() or buffer is None or buffer.isNull() or os.environ.get('OVA_NO_TILE_FX')
                or not self.__dict__.get('_gpu_display')):
            return None
        got = self._gpu_sample(self.brush_settings.get('sample', 'below'), size=buffer.size(), as_texture=True)
        if got is not None and got != 'blank':
            self.__dict__.setdefault('_blend_grabs', []).append(got)
        return got

    def _sharpen_on_card(self):
        """🔍 Whether Sharpen can work now: it is made on the card alone (gpu_fx)."""
        from random_image_viewer.drawing import gpu_fx
        return (bool(self.__dict__.get('_gpu_display')) and gpu_fx.available()
                and not os.environ.get('OVA_NO_TILE_FX'))

    def _card_fx_start(self, image, texture, which, amount, how, grab):
        """🌫⚡ Noise / Distort on the card (gpu_fx.CardFx): the brush's coverage
        laid there as a flat stroke's, the effect made whole there at once from
        *grab* and shown through it - nothing read back, nothing worked out on
        the CPU tile by tile. False: not on the card (the CPU's way then)."""
        if grab is None or image is None:
            return False
        from random_image_viewer.drawing import gpu_fx
        gflat = self._gpu_flat_stroke(image, 'paint', False, texture, plain=True)
        if gflat is None:
            self._card_fx_cpu_under(image)
            return False
        try:
            fx = gpu_fx.CardFx(which, grab, (image.width(), image.height()), amount, how)
        except Exception as e:
            import traceback
            print(traceback.format_exc())
            gpu_fx.failed(e)
            gflat.cancel()
            self._card_fx_cpu_under(image)
            return False
        self._gpu_flat = gflat
        self._tile_fx = {'card': fx, 'note': None}
        return True

    def _card_fx_cpu_under(self, image):
        """Not on the card after all: what is under the stroke read for the CPU's way
        (🔍 Sharpen has none: nothing read)."""
        if self._blend_under is None and self.brush_settings.get('mode') != 'sharpen':
            self._blend_under = self._sample_image(size=image.size())

    def _card_fx_finished(self, trail, stamps):
        """The pen is up on a Noise / Distort stroke made on the card: (view
        transform, image, top-left) as _finished_render gives - the effect
        masked by the brush's coverage there, read back once."""
        fxs = self.__dict__.get('_tile_fx')
        gflat = self.__dict__.pop('_gpu_flat', None)
        shape = self.__dict__.pop('_card_fx_shape', None)
        self._flat_live = None
        if gflat is None or fxs is None:
            return None
        try:
            if shape is not None:
                # a shape run over (_noise_over_shape): all of its inside
                box = fxs['card'].shape_box(shape)
                self._flat_live_box, self._flat_live_count = None, 0
                if box.isEmpty():
                    return None
                image = fxs['card'].masked(None, box, polygon=shape)
                return (QTransform(self._stamp_to_screen), image, box.topLeft())
            done = getattr(self, '_flat_live_count', 0)
            if done < len(stamps):          # a tap: its stamp came with finish()
                gflat.add(trail.texture, stamps[done:], self._stamp_to_screen)
            gflat.preview()
            box = gflat.bounds()
            self._flat_live_box, self._flat_live_count = None, 0
            if box.isEmpty():
                return None
            image = fxs['card'].masked(gflat.overlay_texture_id, box)    # (the same context: in order)
            return (QTransform(self._stamp_to_screen), image, box.topLeft())
        except Exception as e:
            from random_image_viewer.drawing import gpu_fx
            gpu_fx.failed(e)
            return None
        finally:
            try:
                gflat.cancel()
            except Exception:
                pass

    def _tile_fx_fill(self, rect):
        """The effect's tiles *rect* (stroke buffer px) touches, made; their
        pieces noted for the card's copy of the effect's picture."""
        fxs = self.__dict__.get('_tile_fx')
        if fxs is None or fxs.get('card') is not None:
            return      # (🎮 on the card: made whole at the pen-down)
        tiles, note = fxs['tiles'], fxs['note']
        before = tiles.image.cacheKey()
        made = tiles.fill(rect)
        if not made:
            return
        if note.get('key') == before and not note.get('all'):
            note['rects'] = list(note.get('rects') or []) + made
            note['key'] = tiles.image.cacheKey()
        else:
            note['all'] = True

    def _tile_fx_render(self, render):
        """The stroke read back (its coverage) as the effect's pixels where it is."""
        fxs = self.__dict__.get('_tile_fx')
        if fxs is None or render is None:
            return render
        to_screen, image, top_left = render
        box = QRect(top_left, image.size())
        self._tile_fx_fill(box)
        out = fxs['tiles'].image.copy(box)
        p = QPainter(out)
        p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        p.drawImage(0, 0, image)
        p.end()
        return (to_screen, out, top_left)

    def _history_under(self, source, image):
        """🕘 The picture History paints back, in the stroke buffer's own pixels
        (*source*: (picture, view, tint) as FlatStroke takes it): what the
        canvas's shader shows through the stroke. Kept while the view and the
        picture stay - the next strokes cost nothing."""
        if source is None or image is None or image.isNull():
            return None
        picture, view, _tint = source
        key = (picture.cacheKey(), image.width(), image.height(),
               tuple(round(v, 6) for v in (view.m11(), view.m12(), view.m21(), view.m22(), view.dx(), view.dy())))
        kept = self.__dict__.get('_hist_cache')
        if kept is not None and kept[0] == key:
            return kept[1]
        under = QImage(image.size(), QImage.Format_ARGB32_Premultiplied)
        under.fill(Qt.transparent)
        p = QPainter(under)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.setTransform(view)
        p.drawImage(0, 0, picture)
        p.end()
        self._hist_cache = (key, under)
        self._hist_note = None          # (a new picture for the card)
        return under

    def _history_render(self, render, tint):
        """🕘 A History stroke read back from the card (its coverage, in the brush
        colour) as FlatStroke.compose makes it: the picture's own pixels where
        the stroke is, the brush colour mixed in by *tint*."""
        under = self.__dict__.get('_hist_under')
        if render is None or under is None:
            return render
        to_screen, image, top_left = render
        box = QRect(top_left, image.size())
        if image.format() == QImage.Format_RGBA64_Premultiplied:
            # (16 bits a channel: the same, in that depth)
            straight = image.convertToFormat(QImage.Format_RGBA64)
            straight.reinterpretAsFormat(QImage.Format_RGBX64)
            out = straight.convertToFormat(QImage.Format_RGBA64_Premultiplied)
        else:
            straight = image.convertToFormat(QImage.Format_ARGB32)
            straight.reinterpretAsFormat(QImage.Format_RGB32)       # (the colour, opaque - not laid over black)
            out = straight.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        p = QPainter(out)
        p.setOpacity(max(0.0, min(1.0, 1.0 - tint)))
        p.drawImage(0, 0, under, box.x(), box.y(), box.width(), box.height())
        p.setOpacity(1.0)
        p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        p.drawImage(0, 0, image)
        p.end()
        return (to_screen, out, top_left)

    def _gpu_brush_blend_ok(self):
        """🖍 A brush blend mode can be shown by the GPU canvas's shader (see
        GpuView.draw_brush_blend): the stroke then stays on the card."""
        gpu = self.__dict__.get('_gpu_canvas')
        return (gpu is not None and not getattr(gpu, '_brush_blend_failed', False)
                and hasattr(gpu, 'draw_brush_blend')
                and gpu._blend_id(self._brush_blend()) is not None)

    def _gpu_flat_off(self, error=None):
        self.__dict__.pop('_halo_settle', None)
        self._live_halo_release()
        gflat = self.__dict__.pop('_gpu_flat', None)
        if getattr(gflat, 'is_water', False):
            from random_image_viewer.drawing import gpu_water
            gpu_water.failed(error)         # (💧 the wash alone: the other brushes stay on the card)
        elif getattr(gflat, 'is_charcoal', False):
            from random_image_viewer.drawing import gpu_charcoal
            gpu_charcoal.failed(error)
        else:
            self._gpu_flat_failed = True
        if gflat is not None:
            try:
                gflat.cancel()
            except Exception:
                pass

    def _gpu_flat_finished(self, trail, stamps, keep=False):
        """Pen up, the stroke laid on the card: (view transform, image,
        top-left) as _finished_render gives - read back once."""
        gflat = self.__dict__.pop('_gpu_flat', None)
        self._flat_live = None
        try:
            done = getattr(self, '_flat_live_count', 0)
            if done < len(stamps):          # a tap: its stamp came with finish()
                gflat.add(trail.texture, stamps[done:], self._stamp_to_screen)
            gflat.preview()
            box = gflat.bounds()
            self._flat_live_box, self._flat_live_count = None, 0
            if box.isEmpty():
                gflat.cancel()
                return None
            if keep:
                # 🎮 kept on the card (not read back): for _card_lay
                try:
                    from random_image_viewer.drawing.gpu_flat import keep_overlay
                    from random_image_viewer.drawing import gpu_paint
                    kept_fbo, sync = keep_overlay(gpu_paint.shared(), gflat.overlay_fbo, box)
                    gflat.cancel()
                    return {'to_screen': QTransform(self._stamp_to_screen), 'fbo': kept_fbo, 'sync': sync,
                            'box': QRect(box), 'bytes': box.width() * box.height() * 4}
                except Exception as e:
                    print(f"🎮 stroke not kept on the card, read back: {e!r}")
                    self._card_ahead_failed = True
            image = gflat.read_overlay(box)
            if (image.format() != QImage.Format_ARGB32_Premultiplied and not self._deep_render_ok(trail)):
                # (16 bits a channel off the card: 8 for what works it over byte by byte)
                image = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
            fbo = getattr(gflat, 'overlay_fbo', None)
            if fbo is not None:
                # (💦 the bleed goes on spreading from it after the pen-up: _halo_settle_start)
                self._last_gpu_overlay = (fbo, QRect(box), gflat.overlay_size)
            gflat.cancel()
            return (QTransform(self._stamp_to_screen), image, box.topLeft())
        except Exception as e:
            print(f"🎮 GPU brush read back failed: {e}")
            if getattr(gflat, 'is_water', False):
                from random_image_viewer.drawing import gpu_water
                gpu_water.failed(e)
            elif getattr(gflat, 'is_charcoal', False):
                from random_image_viewer.drawing import gpu_charcoal
                gpu_charcoal.failed(e)
            else:
                self._gpu_flat_failed = True
            return None

    def _flush_flat_live(self):
        """The flat / smear / push stroke's pieces changed since the last
        frame, composed into the live buffer now (see _paint_live_stamps)."""
        gflat = self.__dict__.get('_gpu_flat')
        if gflat is not None and self.__dict__.get('_gpu_flat_dirty'):
            self._gpu_flat_dirty = False
            try:
                rect = gflat.preview()
            except Exception as e:
                print(f"🎮 GPU brush preview failed: {e}")
                rect = None
            if rect is not None and self._brush_erasing() and not self._erase_on_card():
                # 🧽 the rub, as the CPU's erase puts the frame together from it
                # (not on the card: it stays there, see _erase_on_card)
                image = getattr(self, '_stroke_image', None)
                try:
                    if image is not None and not image.isNull():
                        rect = rect.intersected(image.rect())
                        if not rect.isEmpty():
                            piece = gflat.read_overlay(rect)
                            painter = QPainter(image)
                            painter.setCompositionMode(QPainter.CompositionMode_Source)
                            painter.drawImage(rect.topLeft(), piece)
                            painter.end()
                except Exception as e:
                    print(f"🎮 GPU rub read back failed: {e}")
            if rect is not None:
                self._mark_live_dirty(rect)
                self._live_halo_update(gflat)
        pending = self.__dict__.get('_flat_pending')
        self._flat_pending = None
        live = getattr(self, '_flat_live', None)
        image = getattr(self, '_stroke_image', None)
        if pending is None or pending.isEmpty() or live is None or image is None or image.isNull():
            return
        if self._gl_live_shown(live):
            # 🎮 Smear / Push on the card: composed there, into the texture the
            # GPU canvas draws (see _gpu_overlay) - no CPU image, no upload
            try:
                live._gl.preview(pending)
                return
            except Exception as e:
                live._gl_off(e)
        painter = QPainter(image)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.drawImage(pending.topLeft(), live.compose(pending))
        painter.end()

    def _update_display_with_overlay(self):
        """⚡ TIMER-BASED: Update display only when timer fires for optimal performance"""
        if not hasattr(self, '_stroke_image') or not self.temp_stroke_overlay:
            return

        self._live_frame_t = time.perf_counter()
        self._flush_flat_live()
        if self._live_direct_ok() or self._erase_on_card():
            # (🧽 the eraser on the card: the same - the canvas takes the rub out of its layer)
            # ✏ Straight onto the screen: the view stays as it is and the
            # label paints the stroke over it (see live_stroke_overlay), only
            # where it changed since the last frame. Compositing the whole view
            # and swapping it in cost ~8 ms a frame at 1.5x - for a 5 px dab.
            self._live_direct = True
            dirty, self._live_dirty = self._live_dirty, None
            if self.__dict__.get('_bb_preview') is not None and self.__dict__.get('_gpu_flat') is None:
                self._brush_blend_refresh(dirty)    # (a GPU stroke: blended by the canvas)
            label = self.image_label
            if dirty is None:
                self._live_update(None)
            else:
                pm = label.pixmap()
                # stroke pixels per window pixel (the screen's scale for a sharp one)
                dpr = (self._stroke_image.width() / max(1, pm.width())
                       if pm is not None and not pm.isNull() else 1.0)
                ox = (label.width() - round(self._stroke_image.width() / dpr)) // 2
                oy = (label.height() - round(self._stroke_image.height() / dpr)) // 2
                self._live_update(QRect(int(dirty.x() / dpr) + ox - 1, int(dirty.y() / dpr) + oy - 1,
                                        int(dirty.width() / dpr) + 3, int(dirty.height() / dpr) + 3))
            return

        # ⚠️ FIX: Ensure no active painters before converting back to pixmap
        # Create a copy of the image to avoid conflicts with active painters
        stroke_image_copy = QImage(self._stroke_image)
        self.temp_stroke_overlay = QPixmap.fromImage(stroke_image_copy)
            
        label = self.image_label
        if not label or not label.pixmap():
            return

        if self._brush_erasing():
            # 🧽 Erase: the stroke is not laid over the view but taken out of
            # the active layer - only where it changed (see _erase_partial),
            # else the view is made again with it (see _live_rub_image).
            if self._erase_partial():
                return
            if self.current_image:
                self.display_image(self.current_image)
            return

        # ⚡ PRE-ALLOCATED COMPOSITE: Reuse composite buffer to avoid allocation overhead
        if not hasattr(self, '_composite_buffer'):
            base_pixmap = label.pixmap()
            self._composite_buffer = QPixmap(base_pixmap.size())
            
        layer = self.active_layer
        tinted = layer.opacity != 100 or layer.blend != 'Normal'
        if self._live_with_effects():
            self._show_live_with_effects(tinted)
            return
        # Over the view as it was when the stroke started, every pass: the
        # label shows the previous composite, and drawing onto that piled the
        # stroke up pass after pass, so soft edges and anything under 100 %
        # opacity looked denser while drawing than once done.
        if self._stroke_base is None:
            self._stroke_base = label.pixmap().copy()
        base_pixmap = self._stroke_base

        # ⚡ FAST COMPOSITE: Direct painter operations without transparency fill
        painter = QPainter(self._composite_buffer)
        painter.drawPixmap(0, 0, base_pixmap)
        ink = getattr(self, '_live_ink_alpha', 1.0)         # the round pen's transparency
        if tinted:
            painter.setOpacity(layer.opacity / 100 * ink)
            painter.setCompositionMode(BLEND_MODES[layer.blend])
        elif ink < 1.0:
            painter.setOpacity(ink)
        # (fitted to the view: a stroke buffer in the screen's own pixels is bigger)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.drawPixmap(QRect(0, 0, base_pixmap.width(), base_pixmap.height()), self.temp_stroke_overlay)
        painter.end()
        
        # ⚡ INSTANT DISPLAY: Set pixmap directly
        label.setPixmap(self._composite_buffer)

    def _bake_blend_stroke(self, trail, stamps):
        """A Blend stroke is what it made of what was under it, so it is kept
        as those pixels - like a 📸 snapshot, in picture coordinates: it zooms,
        turns, erases and undoes like any mark. (Laid again from its stamps
        later, it would blend with whatever is there by then instead.)
        True when kept."""
        live = getattr(self, '_flat_live', None)
        fxs = self.__dict__.get('_tile_fx')
        # 🎮 laid into its layer on the card when the pen lifts (below), as a paint stroke
        ahead_layer = (self.active_layer if fxs is None and live is not None
                       and self._card_ahead_wanted(trail, blend=live) else None)
        if fxs is not None and fxs.get('card') is not None:
            render = self._card_fx_finished(trail, stamps)     # 🎮 Noise / Distort on the card
        else:
            render = self._tile_fx_render(self._finished_render(trail, stamps))
        self._blend_under = None
        if render is None:
            return False
        to_screen, image, top_left = render
        to_picture, ok = to_screen.inverted()
        if not ok:
            return False
        x, y, w, h = top_left.x(), top_left.y(), image.width(), image.height()
        corners = [to_picture.map(QPointF(px, py)) for px, py in ((x, y), (x + w, y), (x, y + h))]
        mark = ImageMark({'image': image, 'corners': [(p.x(), p.y()) for p in corners]})
        if getattr(live, 'backdrop', None) is not None:
            # \U0001F9CA a push on this layer alone: its own pushed paint, and
            # where it replaces what was there (see _paint_snapshot)
            box = QRect(x, y, w, h)
            mark['image'] = live.compose_layer(box)
            mark['cut'] = live.cut(box)
        clip = self.__dict__.get('_pending_clip')
        if clip:
            self._clip_image_mark(mark, clip)       # a shape run over: inside it only
        elif getattr(self.active_layer, 'impasto', None) and mark.get('cut') is None and stamps:
            # ⛰ on an impasto layer the paint it worked moves as paint: what stood
            # there levelled, the brush's own marks laid (as a brush blend's, see
            # _bake_brush_blend). Kept as a thin flat coat, the old ridges stood lit
            # through the blend and it read as a tinted film over unchanged paint.
            mark['relief'] = {'stamps': list(stamps), 'fill_tip': trail.texture.path,
                              'flat': bool(trail.settings['flat']), 'corners': list(mark['corners']),
                              'body': float(trail.settings.get('body', 100)) / 100.0,
                              'heap': float(trail.settings.get('heap', 100)) / 100.0,
                              'comb': float(trail.settings.get('comb', 0)) / 100.0}
            if trail.texture.path != brushes.KNIFE:
                self._relief_render = (mark, (QTransform(to_screen), image, top_left))
        gl = getattr(live, '_gl', None)
        if (ahead_layer is not None and gl is not None and not clip and mark.get('cut') is None
                and (mark.get('relief') or not getattr(ahead_layer, 'impasto', None))):
            # 🎮 the card has the stroke as it was shown (the preview, the stroke
            # buffer's size): from there into the layer's texture - and its relief
            # into the thickness map's - with nothing painted by the CPU now. (Its
            # pixels were read back above: memory lays them when it catches up.)
            try:
                gl.g.current()
                mark.pending = {'to_screen': QTransform(to_screen), 'fbo': None, 'sync': gl.g.fence(),
                                'tex': int(gl.overlay_texture_id), 'size': tuple(gl.overlay_size),
                                'origin': live.rect.topLeft(), 'box': QRect(x, y, w, h), 'bytes': 0}
            except Exception as e:
                print(f"🎮 Blend stroke not laid on the card, the usual way: {e!r}")
                mark.pending = None
        self.drawn_images.append(mark)
        self._undo_stack.append('image')
        if mark.pending is not None:
            done = False
            try:
                done = self._card_lay(ahead_layer, mark)
            except Exception as e:
                import traceback
                print(f"🎮 Blend stroke not laid on the card, the usual way: {e!r}\n{traceback.format_exc()}")
                self._card_ahead_failed = True
            if not done:
                mark.pending = None
        return True

    def _live_stroke_render(self, trail, stamps):
        """A build-up or spray stroke just drawn, as the live buffer has it:
        (view transform, image, top-left) cut to the stroke, or None. Laid
        again from its stamps after the pen lifts, a big spray took ~0.3 s
        for the very pixels already on screen."""
        image = getattr(self, '_stroke_image', None)
        to_screen = getattr(self, '_stamp_to_screen', None)
        if (image is None or image.isNull() or to_screen is None
                or trail.settings['flat'] or trail.settings['mode'] == 'history'):
            return None
        done = getattr(self, '_live_stamp_count', 0)
        self._live_stamp_count = 0
        where = self.__dict__.pop('_live_stamp_box', None)
        if done < len(stamps):
            # What came with the pen lifting (a tap's stamp) is not in it yet.
            painter = QPainter(image)
            brushes.paint_stamps(painter, trail.texture, stamps[done:], to_screen)
            painter.end()
            where = None            # (its place not counted: look everywhere)
        # Looked for only where the stamps went (see _paint_live_stamps).
        area = image.rect() if where is None else where.adjusted(-2, -2, 2, 2).intersected(image.rect())
        try:
            import numpy as np
            piece = image.copy(area)
            words = (piece if piece.format() == QImage.Format_ARGB32_Premultiplied
                     else piece.convertToFormat(QImage.Format_ARGB32_Premultiplied))
            alpha = self._image_words(words) >> 24
            rows = np.flatnonzero(alpha.any(1))
            if not len(rows):
                return None
            cols = np.flatnonzero(alpha.any(0))
            box = QRect(area.x() + int(cols[0]), area.y() + int(rows[0]),
                        int(cols[-1] - cols[0]) + 1, int(rows[-1] - rows[0]) + 1)
        except Exception:
            box = image.rect()
        part = image.copy(box).convertToFormat(QImage.Format_ARGB32_Premultiplied)
        return (QTransform(to_screen), part, box.topLeft())

    def _finished_render(self, trail, stamps, keep=False):
        """The flat stroke just drawn, as the live buffers have it: (view
        transform, image, top-left), or None. Laying all its stamps again for
        the redraw after the pen lifts took tens of ms, for the same pixels."""
        gflat = self.__dict__.get('_gpu_flat')
        if gflat is not None:
            return self._gpu_flat_finished(trail, stamps, keep=keep)
        live = self._flat_live
        self._flat_live = None
        if live is None or getattr(self, '_stamp_to_screen', None) is None:
            return None
        done = getattr(self, '_flat_live_count', 0)
        if done < len(stamps):          # a tap: its stamp came with finish()
            dirty = live.add(trail.texture, stamps[done:], self._stamp_to_screen)
            if dirty is not None:
                box = getattr(self, '_flat_live_box', None)
                self._flat_live_box = dirty if box is None else box.united(dirty)
        box = getattr(self, '_flat_live_box', None)
        self._flat_live_box, self._flat_live_count = None, 0
        self._flat_pending = None
        if box is None or box.isEmpty():
            return None
        return (QTransform(self._stamp_to_screen), live.compose(box), box.topLeft())

    def _live_with_effects(self):
        """Whether the stroke being drawn goes under the effects as it is
        drawn (an effects layer, an effect on, a still picture). Not in
        ◧ Studio while the effects are for the picture only: the canvas
        never gets them, and running them over the whole view several times
        a second (a value filter ~70 ms each) made painting and erasing
        there stall - a stroke over the picture gets them when the pen lifts."""
        if self._studio_fx_picture_only() or self._fx_projected():
            return False
        if self.__dict__.get('_pic_nofx') and self.__dict__.get('_gpu_display'):
            return False        # ✨ the effects are the GPU canvas's pass: the stroke goes under it there
        if self._fx_paint_over() or self._gpu_display_ok():
            return False        # (never on the CPU while the graphics card shows the view)
        return (self.active_layer.effects and self._any_effect_on()
                and self.lines_visible and self.image_visible and self.current_image
                and not is_video_file(self.current_image)
                and not is_animated_image(self.current_image)
                and getattr(self, '_pdf_doc', None) is None)

    def _fx_live_margin(self):
        """How far past a changed area the effects read (px): what a changed
        piece needs around it to come out as in the whole view. None when one
        of them looks at the whole picture at once (object groups, form
        lines): then the whole view runs through them again."""
        if ((self.object_groups_enabled and int(self.object_groups_opacity) > 0)
                or (self.form_lines_enabled and int(self.form_lines_opacity) > 0)):
            return None
        margin = 0
        if self.color_groups_enabled:
            field = max(0, min(20, int(self.color_groups_field)))
            margin = max(margin, 3 * field + 4 if field else 0)    # its blur and field smoothing
        if self.edge_detection_enabled:
            margin = max(margin, 12)
        return margin

    @staticmethod
    def _image_words(image):
        """A 32-bit QImage's pixels as an (h, w) uint32 array (a copy)."""
        import numpy as np
        w, h, line = image.width(), image.height(), image.bytesPerLine()
        data = np.frombuffer(image.constBits(), np.uint8, count=line * h).reshape(h, line)
        return data[:, :w * 4].copy().view(np.uint32).reshape(h, w)

    def _show_live_with_effects(self, tinted):
        """The view with the stroke being drawn under the effects, as it will
        look once done: picture + effects layers + the stroke, the effects
        over that, the other layers on top. The parts that do not change
        during the stroke are made once, when it starts.

        After the first frame only the piece the stroke changed since the
        last one goes through the effects (with a margin for those that look
        around a pixel), and is patched into the frame kept from before: a
        few ms however slow the effects are on the whole view - colour groups
        with smoothing took ~400 ms a frame, so the paint showed up in lumps."""
        import numpy as np
        live = self._fx_live
        margin = self._fx_live_margin()
        piecewise = margin is not None and live is not None and live[2] is not None
        now = time.monotonic()
        # At most every _FX_LIVE_S, and never more than ~40 % of the time on
        # the effects: slow ones (a big LUT, object groups) on a slower PC
        # would otherwise starve the pen events.
        floor = self._FX_PIECE_S if piecewise else self._FX_LIVE_S
        gap = max(floor, 2.5 * getattr(self, '_fx_live_cost', 0.0))
        wait = gap - (now - getattr(self, '_fx_live_t', 0.0))
        if wait > 0:
            self.stroke_update_timer.start(int(wait * 1000) + 1)
            return
        self._fx_live_t = now
        if live is None:
            under = self._fx_under(self.current_image)
            if under is None:
                return
            # under, over, the effects' output so far, the stroke it was
            # made with (pixels), the colour groups palette of the whole view
            live = self._fx_live = [under, self._fx_over(), None, None, None]
            kept = getattr(self, '_fx_last_full', None)
            if (margin is not None and kept is not None
                    and kept[0] == self._fx_full_key(self.current_image, under.size())):
                # The view on screen is this one through the effects, and the
                # stroke has nothing in it yet: start from that.
                live[2], live[4] = kept[1].copy(), kept[2]
                live[3] = np.zeros((self._stroke_image.height(), self._stroke_image.width()), np.uint32)
                piecewise = True
        under, over = live[0], live[1]
        stroke_now = self._image_words(self._stroke_image)
        t0 = time.perf_counter()

        def with_stroke(area):
            part = under.copy(area)
            painter = QPainter(part)
            ink = getattr(self, '_live_ink_alpha', 1.0)     # the round pen's transparency
            if tinted:
                painter.setOpacity(self.active_layer.opacity / 100 * ink)
                painter.setCompositionMode(BLEND_MODES[self.active_layer.blend])
            elif ink < 1.0:
                painter.setOpacity(ink)
            painter.drawPixmap(QPoint(0, 0), self.temp_stroke_overlay, area)
            painter.end()
            return part

        if piecewise and live[3] is not None and live[3].shape == stroke_now.shape:
            changed = stroke_now != live[3]
            rows = np.flatnonzero(changed.any(1))
            if not len(rows):
                return                          # nothing new under the effects
            cols = np.flatnonzero(changed.any(0))
            box = QRect(int(cols[0]), int(rows[0]), int(cols[-1] - cols[0]) + 1, int(rows[-1] - rows[0]) + 1)
            area = box.adjusted(-margin, -margin, margin, margin).intersected(under.rect())
            self._fx_palette_pin = live[4]
            self._fx_piece = True       # (no numbers on a piece: they'd be the piece's)
            self._fx_piece_at = (area.x(), area.y())    # (🎞 its grain: the whole's, from there)
            try:
                piece = self._effect_chain_over_paint(with_stroke(area), "live-piece")
            finally:
                self._fx_palette_pin = None
                self._fx_piece = False
                self._fx_piece_at = None
            painter = QPainter(live[2])
            painter.setCompositionMode(QPainter.CompositionMode_Source)
            painter.drawPixmap(box.topLeft(), piece, box.translated(-area.topLeft()))
            painter.end()
        else:
            stroke = self.current_stroke or []
            trail = self._stamp_trail
            self._fx_palette_last = None
            live[2] = self._effect_chain_over_paint(
                with_stroke(under.rect()), f"{self._fx_paint_signature()}|live{len(stroke)}-"
                                           f"{len(trail.stamps) if trail is not None else 0}")
            live[4] = self._fx_palette_last
        live[3] = stroke_now
        # The pace follows what the next passes will cost: after a whole
        # view, those are pieces again (if the effects allow).
        self._fx_live_cost = time.perf_counter() - t0 if (piecewise or margin is None) else 0.0
        frame = live[2].copy()
        painter = QPainter(frame)
        area = self._studio_canvas_path(frame.width(), frame.height())
        if area is not None:
            # ◧ On the canvas the stroke shows as painted, without the effects
            painter.save()
            painter.setClipPath(area)
            painter.drawPixmap(0, 0, under)
            ink = getattr(self, '_live_ink_alpha', 1.0)
            layer = self.active_layer
            if tinted:
                painter.setOpacity(layer.opacity / 100 * ink)
                painter.setCompositionMode(BLEND_MODES[layer.blend])
            elif ink < 1.0:
                painter.setOpacity(ink)
            painter.drawPixmap(0, 0, self.temp_stroke_overlay)
            painter.restore()
        painter.drawPixmap(0, 0, over)
        painter.end()
        # (◧🔒 the clean picture, ▦ grids: kept on while painting too)
        self.image_label.setPixmap(self._apply_fixed_overlays_to_pixmap(frame))

    def end_free_draw_stroke(self):
        """⚡ OPTIMIZED FINALIZATION: Clean finalization with single redraw"""
        self._last_paint_t = time.monotonic()      # 🛟 the autosave waits for the pen to rest
        self._pen_note_up()
        self._cursor_stroke_ended()                 # the cursor: the stroke's usual size from now

        trail, self._stamp_trail = self._stamp_trail, None
        rubbing = self._brush_erasing()
        # ⛰ the paint the brush pushed: its last steps, and what it did, before anything is laid
        self._plough_closed = self._plough_close(trail) if trail is not None and not rubbing else None
        if rubbing and not self.active_layer.has_content():
            # 🧽 Nothing on this layer to rub out: no mark, no undo step.
            self.current_stroke = None
            if trail is not None:
                self._flat_live = None
                self.apply_tool_cursor()
            self.status.showMessage("🧽 Erase: nothing drawn on this layer to rub out", 3000)
        elif trail is not None and self.current_stroke is not None:
            # A textured stroke: a tap leaves a stamp too.
            stamps = trail.finish(self._tablet_pressure if self.pen_pressure_enabled else 1.0)
            if stamps and trail.settings['mode'] not in self._NOT_PAINT:
                self._wet_record((self.drawing_cache or {}).get('original_size'), stamps=stamps)  # 💧
            if self.__dict__.get('_bb_under') is not None:
                baked = bool(stamps) and self._bake_brush_blend(trail, stamps)    # 🖍 / 🕘 brush blend
            else:
                baked = (self._bake_blend_stroke(trail, stamps)
                         if stamps and trail.settings['mode'] in brushes.PIXEL_MODES else False)
                if trail.settings['mode'] in ('fan', 'sharpen'):
                    baked = True    # 🪭 (a tap swept nothing: no stamp of the tip instead; 🔍 nor sharpened)
            if stamps and not baked:
                stroke = Stroke(
                    self.current_stroke,
                    thickness=max(1, int(self.line_thickness)),
                    color=QColor(self.line_color),
                    texture=trail.texture.path, stamps=list(stamps),
                    flat=bool(trail.settings['flat']))
                stroke.body = self._trail_body(trail)     # ⛰ how much paint
                stroke.heap = float(trail.settings.get('heap', 100)) / 100.0     # ... heaped where it lifted
                stroke.comb = float(trail.settings.get('comb', 0)) / 100.0       # ... the furrows combed along it
                if trail.settings['mode'] == 'history':
                    stroke.history = trail.settings['mix'] / 100.0
                    stroke.flat = True
                stroke.erase = trail.settings['mode'] == 'erase'
                stroke.clip = self.__dict__.get('_pending_clip')    # a shape run over (_brush_along)
                live_hairs = (self._flat_live if self._flat_live is not None
                              else getattr(self.__dict__.get('_gpu_flat'), 'model', None))
                stroke.gpu_render = self.__dict__.get('_gpu_flat') is not None
                gwet = self.__dict__.get('_gpu_flat')      # (wet on the card: its colours kept below)
                ahead_layer = self.active_layer if self._card_ahead_wanted(trail) else None
                made = self._finished_render(trail, stamps, keep=ahead_layer is not None)
                if isinstance(made, dict):
                    stroke.pending = made       # 🎮 on the card: laid into its layer there (below)
                else:
                    stroke.render = made or self._live_stroke_render(trail, stamps)
                if stroke.gpu_render and trail.settings['mode'] == 'history':
                    stroke.render = self._history_render(stroke.render, trail.settings['mix'] / 100.0)
                if (self._wet_applies(stroke.texture) and stroke.render is not None
                        and trail.settings['mode'] == 'paint'):
                    # 💦 bled into the wet canvas (the brush size in the render's px) - after
                    # the water has spread for a moment where the card shows it spreading
                    size_px = self.line_thickness * self.__dict__.get('_live_scale', 1.0)
                    if not self._halo_settle_start(stroke, size_px):
                        stroke.halo = self._wet_halo(stroke.render, size_px)
                if isinstance(live_hairs, brushes.BristleStroke) and live_hairs.recorded:
                    # 🖌 Wet: the colours each hair picked up, kept with the stroke
                    stroke.stamps = live_hairs.stamped(list(stroke.stamps))
                if hasattr(gwet, 'wet_kept') and gwet.wet is not None:
                    # 🖌 ... worked out on the card: kept there, read when memory wants them
                    try:
                        kept = gwet.wet_kept()
                    except Exception as e:
                        print(f"🖌 a wet stroke's colours not kept: {e!r}")
                        kept = None
                    if kept is not None:
                        stroke.wet_card = kept
                        self.__dict__.setdefault('_hair_unread', []).append(stroke)
                self._wet_under_free()
                watered = trail.settings['mode'] != 'water' or self._water_start(stroke)
                if not watered:
                    # 💦 (no paint on this layer here, or not on the graphics card: no mark)
                    self.status.showMessage("💦 Water: nothing it could wet here - it works on the "
                                            "paint of the layer in hand, on the graphics card's canvas", 4000)
                else:
                    self.drawn_free_strokes.append(stroke)
                    self._undo_stack.append('free_stroke')
                if watered and stroke.pending is not None:
                    done = False
                    try:
                        done = self._card_lay(ahead_layer, stroke)
                    except Exception as e:
                        import traceback
                        print(f"🎮 stroke not laid on the card, the usual way: {e!r}\n{traceback.format_exc()}")
                        self._card_ahead_failed = True
                    if not done:
                        self._card_render(stroke)       # read back now: the pen-up as it was
                elif watered:
                    self._flow_hold(self.active_layer, stroke)      # 🌊 still running: not laid in memory yet
            self.apply_tool_cursor()    # the outline turns back to the pen's lean
        elif (self.current_stroke is not None and len(self.current_stroke) > 1
                and self.__dict__.get('_bb_under') is not None and self._bake_brush_blend(None, None)):
            pass        # 🖍 the round pen in a brush blend mode: kept as the pixels it made
        elif self.current_stroke is not None and len(self.current_stroke) > 1:
            # Add completed stroke to the permanent list
            # Freeze the pen settings into the stroke so later changes to the
            # brush size or colour only affect what you draw next.
            stroke = Stroke(
                self.current_stroke,
                thickness=max(1, int(self.line_thickness)),
                color=QColor(self.line_color))
            stroke.erase = rubbing
            # Its width in picture pixels as drawn now: in the layer's image
            # it stays exactly as seen when the pen lifted, and zooms with it.
            stroke.pic_width = max(1, int(self.line_thickness)) / self._view_scale()
            if not rubbing:
                self._wet_record((self.drawing_cache or {}).get('original_size'),
                                 points=self.current_stroke, width=stroke.pic_width)      # 💧
            self.drawn_free_strokes.append(stroke)
            self._undo_stack.append('free_stroke')
            pass
            
            self.status.showMessage(f"Stroke finalized ({len(self.current_stroke)} points)")
        else:
            print(f"Stroke too short or invalid: {self.current_stroke}")
        
        closed, self._plough_closed = self.__dict__.get('_plough_closed'), None
        if closed is not None and self._undo_stack:
            # ⛰ the mark just made keeps what its push did (memory lays it again: _paint_height_each)
            last = self._undo_stack[-1]
            if last == 'free_stroke' and self.drawn_free_strokes:
                self.drawn_free_strokes[-1].plough = self._plough_kept(closed)
            elif last == 'image' and self.drawn_images and isinstance(self.drawn_images[-1], dict):
                self.drawn_images[-1]['plough'] = self._plough_kept(closed)

        # ⚡ CLEANUP: Reset all performance optimization state
        self.current_stroke = None
        self.is_drawing_free_stroke = False
        self._live_direct, self._live_dirty = False, None
        if self.__dict__.get('_halo_settle') is None:
            self._live_halo_release()       # 💦 (the baked halo takes over; or it settles on, see above)
        self._bb_halo_note = None
        self.__dict__.pop('_last_gpu_overlay', None)
        self._erase_live = None
        self._bb_under = self._bb_preview = None
        self._hist_under = None
        fxs, self._tile_fx = self.__dict__.get('_tile_fx'), None
        if fxs is not None and fxs.get('card') is not None:
            fxs['card'].release()       # (its texture freed with its context current)
        self.stroke_update_timer.stop()
        self.drawing_cache = None
        self.temp_stroke_overlay = None
        self.last_draw_point = None
        self._stroke_base = None
        self._fx_live = None

        # ⚡ CLEANUP: Reset ultra-fast drawing buffers
        if hasattr(self, '_stroke_image'):
            delattr(self, '_stroke_image')
        if hasattr(self, '_composite_buffer'):
            delattr(self, '_composite_buffer')
        
        # ⚡ SINGLE FINAL REDRAW: "Bake" the stroke into the image with full processing
        if self.current_image:
            pass
            self.display_image(self.current_image)
