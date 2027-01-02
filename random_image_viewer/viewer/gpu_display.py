"""The view on the graphics card: the scene, the live stroke merged in, zooming and panning.

A part of the main window (RandomImageViewer inherits GpuDisplayMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import math
import os
import time

from PySide6.QtGui import QPixmap, QPainter, QColor, QPen, QTransform, QImage
from PySide6.QtCore import Qt, QTimer, QRectF, QPointF
from random_image_viewer.image_utils import safe_load_pixmap, is_animated_image, is_video_file, is_audio_file
from random_image_viewer.drawing.layers import BLEND_MODES
from random_image_viewer.drawing import brushes
from random_image_viewer import look


class GpuDisplayMixin:
    def _begin_view_motion(self):
        """The view is moving (zoom, pan, a quarter turn, a flip): marks
        follow cheaply - the last image of each layer, moved (see
        _layer_image) - and are laid properly once the view rests for a
        moment, a slice at a time (see _settle_view). With the GPU canvas the
        display, even with no marks yet: only a view in motion is drawn there
        (_gpu_frame) - a fresh sketch zoomed and panned under a GPU canvas
        still showing the old view, until the first mark redrew it."""
        if not self.has_marks() and not self.__dict__.get('_gpu_display'):
            return
        self._view_in_motion = True
        self._settle_job = None             # a settle under way starts over
        timer = getattr(self, '_view_settle_timer', None)
        if timer is None:
            timer = self._view_settle_timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(200)
            timer.timeout.connect(self._settle_view)
        timer.start()

    def _heavy_view(self):
        """True when a full redraw runs effects over the view each time:
        layers under the effects, or an effect the fast path cannot keep."""
        return bool(self._fx_layers_on() or getattr(self, 'value_filter_enabled', False)
                    or getattr(self, 'edge_detection_enabled', False)
                    or getattr(self, 'color_groups_enabled', False)
                    or getattr(self, 'object_groups_enabled', False)
                    or getattr(self, 'form_lines_enabled', False)
                    or getattr(self, 'iris_enabled', False)
                    or getattr(self, 'toon_enabled', False)
                    or getattr(self, 'grain_enabled', False)
                    or getattr(self, 'curves_enabled', False))

    def _gpu_view_get(self):
        """The GPU window (made once), or None where OpenGL will not."""
        gpu = getattr(self, '_gpu_view', None)
        label = getattr(self, 'image_label', None)
        if gpu is None and not getattr(self, '_gpu_view_tried', True) and label is not None:
            self._gpu_view_tried = True
            try:
                from random_image_viewer.widgets.gpu_view import GpuView
                gpu = self._gpu_view = GpuView(self, label)
            except Exception as e:
                print(f"🎮 GPU view off: {e}")
                gpu = None
        return gpu if gpu is not None and not gpu.failed else None

    def _gpu_scene(self, target='canvas'):
        """(background, items, overlay) of the view now for the GPU window -
        the picture as shown (effects in) and each layer's own image through
        the view, the guides over them - or None where it cannot show it.
        *target*: which GPU window it is for ('canvas' / 'view'), each with
        its own record of where the layer images changed (_canvas_note)."""
        label = getattr(self, 'image_label', None)
        pic = getattr(self, 'original_pixmap', None)
        path = self.current_image
        if (label is None or pic is None or pic.isNull() or not path
                or is_video_file(path) or is_animated_image(path) or is_audio_file(path)
                or getattr(self, '_pdf_doc', None) is not None or self._frame_timer.isActive()):
            return None
        if not self.image_visible and any(
                layer.visible and layer.blend != 'Normal' and layer.has_content() for layer in self.layers):
            return None     # (picture hidden: those blend on a stack of their own - the plain way)
        w, h = label.width(), label.height()
        params = self._fx_view_params()
        view = (w, h, *params)
        original_size, sx, sy, draw_x, draw_y = params
        items = []
        pic_tf = QTransform()
        pic_tf.translate(draw_x, draw_y)
        pic_tf.scale(original_size.width() * sx / pic.width(), original_size.height() * sy / pic.height())
        # 📝 A new sketch made over a picture: its sheet under the picture
        # (seen through a see-through one), or in its place with the picture
        # hidden. Before, the GPU canvas gave up on any sketch made over a
        # picture, and every zoom of it went the slow plain way (~110 ms).
        sheet = self._picture_underlay()
        if sheet is not None:
            solid = self.__dict__.get('_gpu_sheet_img')
            if solid is None or solid[0] != sheet.rgba():
                img = QImage(16, 16, QImage.Format_ARGB32_Premultiplied)
                img.fill(sheet)
                solid = self._gpu_sheet_img = (sheet.rgba(), img)
            sheet_tf = QTransform()
            sheet_tf.translate(draw_x, draw_y)
            sheet_tf.scale(original_size.width() * sx / 16.0, original_size.height() * sy / 16.0)
            items.append((solid[1], sheet_tf, 1.0, None, None))
        if self.image_visible:
            # (the picture's own opacity and blend mode, here too: with either set
            # the whole view left the graphics card - 50 ms a pen event, 0.3 s a pen-up)
            look_opacity, look_blend = self._picture_look()
            if look_blend != 'Normal' and look_blend in BLEND_MODES:
                kept = self.__dict__.get('_gpu_pic_image')
                if kept is None or kept[0] != pic.cacheKey():
                    kept = self._gpu_pic_image = (pic.cacheKey(), pic.toImage().convertToFormat(
                        QImage.Format_ARGB32_Premultiplied))
                items.append((kept[1], pic_tf, look_opacity / 100.0, BLEND_MODES[look_blend], None))
            else:
                items.append((pic, pic_tf, look_opacity / 100.0, None, None))
        # ✨ the effects as the canvas's own pass (see _gpu_fx_spec): the
        # layers with ✨ on go under it, the others over it
        fx = self._gpu_fx_spec() if self.__dict__.get('_pic_nofx') else None
        fx_pass = bool(fx is not None and not fx.get('noop') and self.image_visible)
        under, over = [], []
        guides_all = []
        seen = set()
        if self.lines_visible:
            to_view = self._layer_view_transform(view)
            painting_on = (self.active_layer if getattr(self, 'is_drawing_free_stroke', False)
                           and (self.active_layer.blend != 'Normal' or self.active_layer.impasto) else None)
            for layer in self.layers:
                if not layer.visible:
                    continue
                if not layer.has_content() and layer is not painting_on:
                    # (a blended layer's first stroke: the layer is drawn, empty,
                    # so the stroke is laid into it and blended - see _live_merge)
                    continue
                marks = list(self._ordered_marks(layer))
                paint = [(kind, m) for kind, m in marks if not self._is_guide(kind, m)]
                guides_all += [(kind, m) for kind, m in marks if self._is_guide(kind, m)]
                canvas, rect, k = self._layer_canvas(layer, paint, ahead_ok=(target == 'canvas'))
                mode = BLEND_MODES[layer.blend] if layer.blend != 'Normal' else None
                window = self.__dict__.get('_gpu_canvas') if target == 'canvas' else self.__dict__.get('_gpu_view')
                hm = getattr(layer, 'height_map', None) if layer.impasto else None
                # ⛰ lit on the graphics card from its thickness map (every
                # frame, nothing on the CPU) - a Normal layer whose map is there
                # (in a blend mode too: lit there into a picture, and that blended -
                # GpuView._impasto_picture)
                on_gpu = (hm is not None and hm.get('packed') is not None
                          and hm['canvas'] == (canvas.cacheKey() >> 32)
                          and not (window is not None and window.__dict__.get('_impasto_failed')))
                source = self._canvas_lit(layer, canvas, k) if (layer.impasto and not on_gpu) else canvas
                # 🧵 thin paint on the threads: on the graphics card as the layer
                # is drawn - its own texture (kept, sent up only where it
                # changed): Normal, a blend mode, impasto lit there. The CPU
                # (_canvas_tooth, the whole image at every change) only when
                # the card cannot.
                tooth_gpu = (self._tooth_on() and source is canvas and window is not None
                             and not getattr(window, '_tooth_failed', False))
                if self._tooth_on() and not tooth_gpu:
                    source = self._canvas_tooth(layer, source, rect, k)
                to_picture = QTransform()
                to_picture.translate(rect.x(), rect.y())
                to_picture.scale(1.0 / k, 1.0 / k)
                note = None
                if source is canvas:
                    # Kept on the graphics card, updated where it changed (see _canvas_note).
                    notes = self.__dict__.setdefault('_canvas_notes', {}).setdefault(target, {})
                    note = notes.setdefault(canvas.cacheKey() >> 32, {'key': None, 'rects': [], 'all': True})
                    seen.add(canvas.cacheKey() >> 32)
                    if on_gpu:
                        packed = hm['packed']
                        hnote = notes.setdefault(packed.cacheKey() >> 32, {'key': None, 'rects': [], 'all': True})
                        seen.add(packed.cacheKey() >> 32)
                        note['impasto'] = {'packed': packed, 'note': hnote,
                                           'uniforms': self._impasto_uniforms(layer.impasto,
                                                                              k * self._HEIGHT_SCALE)}
                        note['impasto']['uniforms']['pic'] = (float(rect.x()), float(rect.y()),
                                                              canvas.width() / k, canvas.height() / k)
                        # 🧵 thick paint covers the weave laid over the view (a Normal
                        # layer: in a blend mode what is laid over it is not a sum)
                        if mode is None and note['impasto']['uniforms']['coverK'] > 0 and window is not None:
                            cover = self._weave_cover_spec(
                                canvas, rect, k, math.sqrt(abs(to_view.determinant()))
                                * (float(window.devicePixelRatioF()) or 1.0))
                            if cover is not None:
                                note['impasto']['cover'] = cover
                    else:
                        note.pop('impasto', None)
                    if tooth_gpu:
                        note['tooth'] = self._tooth_spec(canvas, rect, k)
                    else:
                        note.pop('tooth', None)
                shown = self._pixel_exact(to_picture * to_view, canvas.width(), canvas.height())
                (under if fx_pass and layer.effects else over).append(
                    (source, shown, layer.opacity / 100.0, mode, note))
        if fx_pass:
            items += under
            # (the stroke being drawn, when its layer is under the effects -
            # decided as each frame is drawn: the scene outlives the pen-down)
            items.append((None, QTransform(), 1.0, None, {'draw': self._gpu_stroke_under_fx}))
            items.append((None, QTransform(), 1.0, None,
                          {'fx': fx, 'rect': self._gpu_fx_rect(
                              view, pic_tf.mapRect(QRectF(0, 0, pic.width(), pic.height())))}))
        items += over
        notes = (self.__dict__.get('_canvas_notes') or {}).get(target)
        if notes:
            for serial in [s_ for s_ in notes if s_ not in seen]:
                del notes[serial]       # images no longer shown
        overlay = None
        if guides_all:
            overlay = lambda p, g=guides_all, v=view: self._paint_layer_marks(p, g, *v)
        return self._canvas_brush(), items, overlay

    def _gpu_warm_up(self):
        """Shown once see-through and put away: OpenGL starting up took more
        than a second, the first zoom of a session froze for it."""
        if getattr(self, '_view_in_motion', False) or getattr(self, 'is_drawing_free_stroke', False):
            QTimer.singleShot(2000, self._gpu_warm_up)
            return
        if not self.isVisible() or self.isMinimized():
            return
        try:
            # 🌊🧊 Smear / Push kernels built now too (see drag_gpu).
            processor = getattr(self, 'gpu_processor', None)
            if processor is not None and processor.is_available():
                from random_image_viewer.drawing import drag_gpu
                drag_gpu.use_gpu(processor)
                drag_gpu.prebuild()
        except Exception as e:
            print(f"GPU kernels not built ahead: {e}")
        gpu = self._gpu_view_get()
        if gpu is None or gpu.isVisible():
            return
        try:
            gpu.ensure_shown()
            gpu.set_scene(self._canvas_brush(), [])
            gpu.repaint()
            QTimer.singleShot(300, lambda: None if gpu.active else gpu.put_away())
        except Exception as e:
            print(f"GPU warm-up failed: {e}")

    def _gpu_frame(self):
        """Zooming / panning: the view drawn on the graphics card - a
        fraction of a ms a step, whole (see GpuView). Only once its images
        are on the graphics card: the window shows see-through first and
        takes them, the plain path drawing meanwhile - a window shown
        waiting for them was black. True when it
        showed one; the plain canvas takes over once the view rests."""
        if not getattr(self, '_view_in_motion', False) or getattr(self, 'is_drawing_free_stroke', False):
            return False
        on_canvas = bool(self.__dict__.get('_gpu_display'))
        gpu = self.__dict__.get('_gpu_canvas') if on_canvas else self._gpu_view_get()
        if gpu is None:
            return False
        try:
            scene = self._gpu_scene('canvas' if on_canvas else 'view')
            if scene is None:
                return False
            if not gpu.active and not gpu.ready_for(scene[1]):
                # Not on the graphics card yet: send them now (see-through)
                # and draw this step the plain way.
                self._gpu_show(gpu)
                gpu.set_scene(*scene)
                return False
            # The tool panels lying on the canvas show through holes in it.
            gpu.on_top = self._gpu_overlay
            self._gpu_show(gpu)
            gpu.refresh_holes()
            gpu.set_scene(*scene)
            if not gpu.active:
                gpu.activate()
            return not gpu.failed
        except Exception as e:
            print(f"🎮 GPU frame failed: {e}")
            return False

    def _gpu_show(self, gpu):
        """The GPU window there (see-through until used), the floating
        panels (Brush, Layers ...) raised over it at once - raised only once
        it was seen, they were covered for a frame (a blink)."""
        if gpu.isVisible():
            return
        gpu.ensure_shown()
        for w in self._panel_windows():
            if w is not gpu:
                w.raise_()

    def _gpu_canvas_get(self):
        """The GPU canvas: an OpenGL child of the canvas inside the main
        window (made when first used), or None."""
        gpu = self.__dict__.get('_gpu_canvas')
        if gpu is None and not self.__dict__.get('_gpu_canvas_tried'):
            self._gpu_canvas_tried = True
            try:
                from random_image_viewer.widgets.gpu_view import GpuCanvasWindow
                gpu = self._gpu_canvas = GpuCanvasWindow(self, self.image_label)
                gpu.live_merge = self._live_merge   # a blended layer takes its stroke in (see _blend_layer)
                gpu.live_merge_tooth = self._live_merge_tooth   # ... and a toothed Normal one (_draw_layer_texture)
                gpu.live_merge_impasto = self._live_merge_impasto   # ... and an impasto one, lit with it (_draw_impasto)
                gpu.live_erasing = self._erase_on_card      # 🧽 ... the eraser's rub taken out of it instead
                self._pen_watch_frames(gpu)         # ✒ how long after the pen a picture is shown
            except Exception as e:
                print(f"🎮 GPU canvas off: {e}")
                gpu = None
        return gpu if gpu is not None and not gpu.failed else None

    def _gpu_target(self):
        """What draws on the graphics card now: the GPU canvas when it is the
        display, else the window laid over the plain canvas while zooming."""
        if self.__dict__.get('_gpu_display'):
            return self.__dict__.get('_gpu_canvas')
        return self.__dict__.get('_gpu_view')

    def _gpu_display_ok(self):
        """Whether the GPU window can be the display for the view now."""
        label = getattr(self, 'image_label', None)
        if (label is None or not label.isVisible() or self.isMinimized() or not self.current_image
                or os.environ.get('OVA_NO_GPU_CANVAS')
                or (os.environ.get('OVA_GPU_CANVAS') != '1'       # (tests: on without touching the settings)
                    and str(self._settings.value("gpu_canvas_experimental", "true")).lower() in ("false", "0"))):
            return False
        if not (self.has_marks() or getattr(self, 'free_draw_mode', False)
                or getattr(self, 'fill_mode', None) or getattr(self, 'line_drawing_mode', False)
                or getattr(self, 'horizontal_line_drawing_mode', False)
                or getattr(self, 'free_line_drawing_mode', False)
                # (a bare picture with effects the canvas's own pass can do: its
                # sliders move at no cost there too - see _gpu_fx_spec)
                or self._gpu_fx_ok()):
            return False
        path = self.current_image
        if (is_video_file(path) or is_audio_file(path) or getattr(self, '_video_playing', False)
                or (is_animated_image(path) and not getattr(self, '_gif_static_fallback', False))
                or self.image_label.is_animation_active()):
            return False        # (they play on the plain canvas)
        # (Line and shape tools show their previews there too - see
        # _gpu_tool_overlay. Sent to the plain canvas, the whole view went
        # down to the window's resolution while one was in hand: at 150 %
        # every fine line and star 1.5x stretched and soft.)
        # (paint under the effects: the plain way - but in ◧ Studio with the
        # effects on the picture only, the picture's part laid over as one
        # patch, see _studio_fx_patch)
        # (paint under effects: the canvas's own pass, or - effects it cannot do - the
        # paint over them, _fx_paint_over. Never the CPU's patch: that is gone.)
        # (crop and select - and a selection being moved - stay on the card too: their
        # frames, the dimming, the selection's picture following the pointer are drawn
        # over it by _gpu_tool_overlay. On the plain canvas every pointer move was the
        # whole view put together by the CPU.)
        if (getattr(self, 'eraser_mode', False)
                # (not the eyedropper: it reads the view's own frame - _view_pixmap makes
                # it when the canvas is ahead - and only needs the cursor. Sent to the
                # plain canvas for the time of a pick, the whole painting changed under
                # the cursor: the window's resolution, the canvas's tooth laid the CPU's
                # way, flowing paint fixed where it was)
                or self.current_erase_stroke):
            return False
        if (getattr(self, 'is_drawing_free_stroke', False) and self._brush_erasing()
                and self.__dict__.get('_erase_live') is False):
            return False        # 🧽 erasing the whole-redraw way: the label shows it as it goes
        gpu = self.__dict__.get('_gpu_canvas')
        return not (gpu is not None and gpu.failed)

    def _gpu_tool_overlay(self, p, area=None):
        """🎮 What a line or shape tool shows while it is used - the shape,
        the rubber band, a gradient's handles - over the GPU canvas."""
        label = self.image_label
        p.save()
        if area is not None:
            p.setClipRect(area)     # (only that piece is redrawn: no piling up)
        p.setRenderHint(QPainter.Antialiasing, True)
        start, to = self.current_line_start, self.__dict__.get('_line_preview_pending_pos')
        if start is not None and to is not None:
            to_screen = self._fill_screen_mapper()
            if to_screen is not None:
                ends = [QPointF(to_screen(*start)), QPointF(*to)]
                colour = QColor(self.line_color) if self._line_gets_gradient() else self._mark_color()
                colour.setAlpha(self.line_transparency)
                width = self._line_window_width(self.line_thickness)
                if self._line_shows_band():
                    p.setPen(QPen(self._star_band_colour(), width, Qt.SolidLine, Qt.RoundCap))
                    p.drawLine(*ends)
                    if self._brush_mode_for_marks() is not None:
                        label.paint_dashes(p, ends)
                elif self._line_gets_gradient():
                    self._line_preview(colour, width, free=True)(p, ends)
                else:
                    p.setPen(QPen(colour, width, Qt.SolidLine, Qt.SquareCap))
                    p.drawLine(*self._hairline_points(p, ends, width))
        label.paint_tool_overlay(p)
        frame = self._crop_screen_rect()
        if frame is not None:
            label._paint_crop_frame(frame, p)       # ✂ the crop frame, the rest dimmed
            p.setClipping(False)
            if area is not None:
                p.setClipRect(area)
        if self._sel is not None or self._sel_lasso:
            self.paint_selection_overlay(p)         # ⬚ the selection and its frame
        if self.mask_mode and self._mask_view is not None:
            # 🎭 the colour mask in red (drawn on the plain canvas only, it
            # sat hidden under this one wherever there was paint - ◧ Studio)
            self.paint_mask_overlay(p)
        p.restore()

    def _gpu_display_frame(self, img_path):
        """Show the view on the graphics card (see above). True when shown."""
        label = self.image_label
        pm = label.pixmap()
        if pm is None or pm.isNull() or pm.size() != label.size():
            return False        # the label's frame first (the stroke buffers take its size)
        gpu = self._gpu_canvas_get()
        if gpu is None:
            return False
        window_view = self.__dict__.get('_gpu_view')
        if window_view is not None and window_view.isVisible():
            window_view.put_away()      # the zoom window: the canvas itself draws now
        self.current_image = img_path
        try:
            scene = self._gpu_scene()
            if scene is None:
                return False
            gpu.on_top = self._gpu_overlay
            self._gpu_show(gpu)
            gpu.refresh_holes()
            gpu.set_scene(*scene)
            if not gpu.active:
                gpu.activate()          # drawn first, then seen: no black frame
            if gpu.failed:
                return False
        except Exception as e:
            print(f"🎮 GPU canvas failed, drawing on the CPU: {e}")
            return False
        self._gpu_display = True
        self._cpu_frame_stale = True
        self._shown_frame = None
        return True

    def _gpu_leave_display(self):
        """The CPU frame is the display again (just made): the GPU window
        goes once the label shows it (see _hide_gpu_view)."""
        if self.__dict__.get('_gpu_display'):
            self._gpu_display = False
            self._cpu_frame_stale = False
            canvas = self.__dict__.get('_gpu_canvas')
            if canvas is not None:
                try:
                    self.image_label.repaint()      # the plain frame first ...
                except Exception:
                    pass
                canvas.put_away()                   # ... then the GPU canvas goes

    def gpu_canvas_enabled(self):
        return str(self._settings.value("gpu_canvas_experimental", "true")).lower() not in ("false", "0")

    def toggle_gpu_canvas(self, on):
        """🎮 The GPU canvas on or off (canvas right-click menu), remembered."""
        self._settings.setValue("gpu_canvas_experimental", "true" if on else "false")
        self._gpu_recheck()
        self.status.showMessage("🎮 GPU canvas " + ("on" if on else "off - the plain canvas"), 3000)

    def _gpu_recheck(self):
        """A tool or mode changed: the GPU canvas on or off to suit it."""
        if not self.current_image:
            return
        on = bool(self.__dict__.get('_gpu_display'))
        if on != bool(self._gpu_display_ok()):
            self.display_image(self.current_image)

    def _gpu_canvas_hidden(self):
        """The canvas gave way (thumbnail grid ...): the GPU window too, the
        label's frame brought up to date for when it comes back."""
        if self.__dict__.get('_gpu_display'):
            self._view_pixmap()
            self._gpu_display = False
        for name in ('_gpu_view', '_gpu_canvas'):
            gpu = self.__dict__.get(name)
            if gpu is not None:
                gpu.put_away()

    def _gpu_thumb(self):
        """The view as the GPU canvas shows it, read back from the card - or
        None: it is not the display (the plain frame is the view then)."""
        if not self.__dict__.get('_gpu_display'):
            return None
        gpu = self.__dict__.get('_gpu_canvas')
        try:
            image = gpu.grabFramebuffer() if gpu is not None and not gpu.failed else None
        except Exception:
            image = None
        return image if image is not None and not image.isNull() else None

    def _view_pixmap(self):
        """The view as a picture (the label's frame), made now when the GPU
        canvas is ahead of it."""
        if self.__dict__.get('_cpu_frame_stale') and self.current_image:
            self._force_cpu_frame = True
            try:
                self._display_image_now(self.current_image)
            finally:
                self._force_cpu_frame = False
            self._cpu_frame_stale = False
        return self.image_label.pixmap()

    def _live_merge_impasto(self, gpu, layer_image, area):
        """For GpuView._draw_impasto: the GPU stroke being drawn on *layer_image*
        (a Normal impasto layer), to be lit with it while it is drawn - as
        _live_merge_tooth's, and how much of the relief under it the stroke
        levels and how thick it stands (as _card_lay lays it when the pen
        lifts: the stroke so far, as if it ended here). None: not such a
        stroke (the overlay draws it, flat)."""
        if self._erase_on_card():
            # 🧽 the rub: out of the colour and the thickness alike (no level, no paint)
            live = self._live_merge_tooth(gpu, layer_image, area, impasto=True, blended=True)
            return None if live is None else tuple(live) + (0.0, 0.0, None, None)
        trail = self.__dict__.get('_stamp_trail')
        if (trail is None or self.__dict__.get('_flow') is not None
                or trail.settings.get('mode') not in self._RELIEF_MODES or not trail.stamps):
            return None
        knife = getattr(trail.texture, 'path', None) == brushes.KNIFE
        live = self._live_merge_tooth(gpu, layer_image, area, impasto=True, blended=True)
        if live is None:
            return None
        f = self._HEIGHT_STROKE * self._height_factor(trail.stamps) * self._trail_body(trail)
        if knife:
            # 🔪 (its ridges and lips come when it lifts: here its paint at about
            # what it stands on average, 0.55 of the ridges' height)
            f = (0.55 * self._HEIGHT_STROKE * self._KNIFE_THICK
                 * max(0.0, float(trail.settings.get('body', 100)) / 100.0))
        # ⛰ where the brush has passed again so far (the heap comes when it lifts)
        amount = None
        try:
            from random_image_viewer.drawing import paint_amount
            lived = self.__dict__.get('_live_amount')
            if lived is None or lived[0] is not trail:
                lived = self._live_amount = (trail, paint_amount.Amount(max(1.0, float(trail._size))))
            lived[1].add(trail.stamps)
            comb = 0.0 if (knife or trail.settings.get('mode') == 'history') else \
                float(trail.settings.get('comb', 0)) / 100.0
            field = lived[1].field(lifted=False, comb=comb)
            kept = self.active_layer.raster
            if field is not None and kept is not None:
                view = self._canvas_view(kept['rect'], kept['k'])
                with self._laying_canvas(kept['k']):
                    to_display = self._mark_display_mapper(view[2], view[3], view[4], view[5], view[6])
                    uw, uh = self._sheet_unrotated()
                    tview = self._picture_to_display(to_display, uw, uh)
                back, ok = tview.inverted()
                if ok:
                    amount = self._amount_spec(field, QTransform.fromScale(layer_image.width(),
                                                                           layer_image.height()) * back)
                    if 'comb' in amount:
                        amount['combW'] = (amount['size'] * math.sqrt(abs(tview.determinant()))
                                           * self._HEIGHT_SCALE)
        except Exception as e:
            print(f"\u26F0 paint amount while drawing: {e!r}")
        ptex = None
        try:
            ptex = self._plough_advance(gpu, trail)         # ⛰ the paint it pushes, as it goes
        except Exception as e:
            print(f"\u26F0 the brush pushing paint: {e!r}")
            self._plough_run = None
        return tuple(live) + (min(1.0, f * self._HEIGHT_LEVEL / self._HEIGHT_STROKE), min(1.0, f), amount, ptex)

    def _layer_tview(self, layer):
        """Picture px -> *layer*'s image px, as its image is laid."""
        kept = layer.raster
        view = self._canvas_view(kept['rect'], kept['k'])
        with self._laying_canvas(kept['k']):
            to_display = self._mark_display_mapper(view[2], view[3], view[4], view[5], view[6])
            uw, uh = self._sheet_unrotated()
            return self._picture_to_display(to_display, uw, uh)

    def _live_stroke_inside(self, layer):
        """Whether the stroke being drawn lies inside *layer*'s image so far
        (picture px): laid into the layer's texture where it is drawn, a stroke
        past it was cut off there until the pen lifted and the image grew - the
        overlay draws it then, as before. Its stamps' box, kept as it grows."""
        trail = self.__dict__.get('_stamp_trail')
        kept = getattr(layer, 'raster', None) or {}
        rect = kept.get('rect')
        if trail is None or rect is None:
            return True
        box = self.__dict__.get('_live_box')
        if box is None or box[0] is not trail:
            box = self._live_box = [trail, 0, math.inf, math.inf, -math.inf, -math.inf]
        stamps = trail.stamps
        for s in stamps[box[1]:]:
            r = 0.5 * float(s[2]) + 2.0
            x, y = float(s[0]), float(s[1])
            if x - r < box[2]: box[2] = x - r
            if y - r < box[3]: box[3] = y - r
            if x + r > box[4]: box[4] = x + r
            if y + r > box[5]: box[5] = y + r
        box[1] = len(stamps)
        if box[4] < box[2]:
            return True
        r = QRectF(rect)
        return (box[2] >= r.left() and box[3] >= r.top() and box[4] <= r.right() and box[5] <= r.bottom())

    def _live_merge_tooth(self, gpu, layer_image, area, impasto=False, blended=False):
        """For GpuView._draw_layer_texture: the paint to lay into *layer_image*
        (a Normal layer drawn with the canvas's tooth) before the tooth - the
        GPU stroke being drawn on it, or its last stroke's paint still flowing -
        as (texture id, w, h, stroke px per canvas px, x0, y0, alpha). So the
        stroke looks while it is drawn (and while it flows) as it will in its
        layer: toothed on its own it did not - a thin white glaze over red
        showed nothing until the pen lifted and the next stroke fixed it.
        None otherwise (the overlay draws it, _gpu_overlay)."""
        label = self.image_label
        pm = label.pixmap()
        if pm is None or pm.isNull():
            return None
        dpr = pm.devicePixelRatio() or 1.0
        sw, sh = pm.width() / dpr, pm.height() / dpr
        x0, y0 = (label.width() - sw) // 2, (label.height() - sh) // 2
        gpu.live_erase = False
        erase = self._erase_on_card()       # 🧽 the rub: taken out of the layer, not laid into it

        def on(layer):
            canvas = (layer.raster or {}).get('image') if layer is not None else None
            return (canvas is not None and (canvas.cacheKey() >> 32) == (layer_image.cacheKey() >> 32)
                    and bool(layer.impasto) == impasto and layer.visible
                    and getattr(layer, 'blend', 'Normal') == 'Normal')

        flowing = self.__dict__.get('_flow')
        if flowing is not None:
            if flowing['view'] != self._flow_view_key() or not on(flowing.get('layer')):
                return None
            sim = flowing['sim']
            sim.wait()
            return (sim.texture_id, sim.w, sim.h, sim.w / max(1.0, sw), x0, y0, 1.0)
        live = self.live_stroke_overlay()
        gflat = self.__dict__.get('_gpu_flat')
        under = self.__dict__.get('_bb_under')
        trail = self.__dict__.get('_stamp_trail')
        if (impasto and gflat is None and live is not None and live[2] is None
                and self.__dict__.get('_flat_live') is not None and trail is not None
                and trail.settings.get('mode') in brushes.PIXEL_MODES and under is None
                and self.__dict__.get('_tile_fx') is None and not self.__dict__.get('_erase_live')
                and on(self.active_layer) and self._live_stroke_inside(self.active_layer)):
            # ⛰ a Blend / Smudge / Smear ... stroke on an impasto layer: worked
            # on the CPU (its buffer, sent up as the overlay's is), lit with its layer
            # - the relief under it levelled and pushed as it goes, not a flat film
            flat_live = self.__dict__.get('_flat_live')
            k = live[0].width() / max(1.0, sw)
            if self._gl_live_shown(flat_live):
                # 🎮 worked on the card (drag_gl): its own texture, nothing sent up
                gl = flat_live._gl
                if hasattr(gl, 'wait'):
                    gl.wait()
                ow, oh = gl.overlay_size
                return (gl.overlay_texture_id, ow, oh, k, x0, y0, getattr(self, '_live_ink_alpha', 1.0))
            return self._live_mirror_texture(gpu, live[0], area, k, x0, y0,
                                             getattr(self, '_live_ink_alpha', 1.0))
        if (live is None or gflat is None or live[2] is not None or self.__dict__.get('_erase_live')
                or (self._brush_erasing() and not erase) or (under is not None and not blended)
                or self.__dict__.get('_live_halo') is not None and self._live_halo.box is not None
                # (History, and an effect under the brush: the stroke is only their coverage, in
                # the brush colour - the overlay's shader puts the picture in its place. Laid in
                # here it showed as plain brush colour until the pen lifted)
                or self.__dict__.get('_hist_under') is not None or self.__dict__.get('_tile_fx') is not None
                or not on(self.active_layer)
                or (not erase and not self._live_stroke_inside(self.active_layer))):
            return None
        gpu.live_erase = erase
        if hasattr(gflat, 'wait'):
            gflat.wait()
        ow, oh = gflat.overlay_size
        # stroke px per canvas px from the stroke's own buffer: the card's texture may be
        # bigger than it (its buffers only grow - a bigger window earlier), and counted by
        # the texture's width the stroke was drawn shrunk towards the top-left corner
        k = live[0].width() / max(1.0, sw)
        if under is not None:
            # 🖍 ⛰ a brush blend stroke: blended on the card as it will be laid (the overlay
            # draws it unlit over the view otherwise - an impasto layer's relief and shadow
            # came only at the pen-up)
            note = self.__dict__.get('_bb_note')
            if note is None:
                note = self._bb_note = {'key': None, 'rects': [], 'all': True, 'mip': False}
            got = gpu.brush_blend_texture(gflat.overlay_texture_id, (ow, oh), (under.width(), under.height()),
                                          under, note, getattr(self, '_live_ink_alpha', 1.0), self._bb_mode)
            if got is None:
                return None
            return (got[0], got[1], got[2], k, x0, y0, 1.0)
        return (gflat.overlay_texture_id, ow, oh, k, x0, y0, getattr(self, '_live_ink_alpha', 1.0))

    def _live_merge(self, gpu, layer_image, area):
        """For GpuView._blend_layer: the stroke being drawn, when it is on
        *layer_image* (the active layer's image, in a blend mode), as
        (texture id, w, h, stroke px per canvas px, x0, y0, alpha) - to be
        laid into the layer before it is blended. None otherwise. Its last
        stroke's paint still flowing (🌊 _flow) is laid in the same way."""
        flowing = self.__dict__.get('_flow')
        if flowing is not None:
            fl = flowing.get('layer')
            fcanvas = (fl.raster or {}).get('image') if fl is not None else None
            pm_ = self.image_label.pixmap()
            if (fcanvas is None or (fcanvas.cacheKey() >> 32) != (layer_image.cacheKey() >> 32)
                    or flowing['view'] != self._flow_view_key() or pm_ is None or pm_.isNull()
                    or fl.impasto or not fl.visible):
                return None
            dpr_ = pm_.devicePixelRatio() or 1.0
            sw_, sh_ = pm_.width() / dpr_, pm_.height() / dpr_
            sim = flowing['sim']
            sim.wait()
            return (sim.texture_id, sim.w, sim.h, sim.w / max(1.0, sw_), (self.image_label.width() - sw_) // 2,
                    (self.image_label.height() - sh_) // 2, 1.0)
        gpu.live_erase = False
        live = self.live_stroke_overlay()
        if live is None:
            return None
        image, _opacity, mode = live
        layer = self.active_layer
        if (mode is None or layer.impasto or not layer.visible or self.__dict__.get('_erase_live')
                or self.__dict__.get('_hist_under') is not None):       # (History: see _live_merge_tooth)
            return None
        canvas = (layer.raster or {}).get('image')
        if canvas is None or (canvas.cacheKey() >> 32) != (layer_image.cacheKey() >> 32):
            return None
        label = self.image_label
        pm = label.pixmap()
        if pm is None or pm.isNull():
            return None
        dpr = pm.devicePixelRatio() or 1.0
        sw, sh = pm.width() / dpr, pm.height() / dpr
        x0, y0 = (label.width() - sw) // 2, (label.height() - sh) // 2
        k = image.width() / max(1.0, sw)                    # stroke px per canvas px
        ink = getattr(self, '_live_ink_alpha', 1.0)
        gflat = self.__dict__.get('_gpu_flat')
        if gflat is not None:
            ow, oh = gflat.overlay_size
            gpu.live_erase = self._erase_on_card()      # 🧽 the rub: out of the layer, then blended
            if gpu.live_erase and hasattr(gflat, 'wait'):
                gflat.wait()
            return (gflat.overlay_texture_id, ow, oh, k, x0, y0, ink)       # (k: see _live_merge_tooth)
        return self._live_mirror_texture(gpu, image, area, k, x0, y0, ink)

    def _live_mirror_texture(self, gpu, image, area, k, x0, y0, ink):
        """The CPU's stroke buffer *image* on the card: (texture id, w, h, k,
        x0, y0, ink) as _live_merge gives, or None."""
        # the CPU's stroke buffer: a premultiplied copy kept beside it, the
        # piece redrawn this frame brought over and sent up (not all of it)
        kept = self.__dict__.get('_live_mirror')
        if kept is None or kept[0] is not image or kept[1].size() != image.size():
            mirror = QImage(image.size(), QImage.Format_ARGB32_Premultiplied)
            mirror.fill(Qt.transparent)
            kept = self._live_mirror = (image, mirror)
            src = image.rect()
        elif area is None:
            src = image.rect()
        else:
            src = QRectF((area.x() - x0) * k, (area.y() - y0) * k, area.width() * k,
                         area.height() * k).toAlignedRect().adjusted(-2, -2, 2, 2).intersected(image.rect())
        mirror = kept[1]
        if not src.isEmpty():
            piece = image.copy(src).convertToFormat(QImage.Format_ARGB32_Premultiplied)
            mp = QPainter(mirror)
            mp.setCompositionMode(QPainter.CompositionMode_Source)
            mp.drawImage(src.topLeft(), piece)
            mp.end()
        note = {'key': mirror.cacheKey(), 'rects': [src] if not src.isEmpty() else [], 'all': False, 'mip': False}
        tex = gpu._layer_texture(mirror, note)
        if tex is None:
            return None
        return (tex.textureId(), mirror.width(), mirror.height(), k, x0, y0, ink)

    def _gpu_overlay(self, p, area=None, stroke_only=False):
        """Drawn over the GPU canvas each frame: the stroke being drawn (or
        the eraser's frame) and the grid / crosshair - what the label paints
        over its frame. *area* (canvas coords): only that piece is redrawn,
        so only that piece of the stroke goes to the graphics card.
        *stroke_only*: the stroke alone, drawn under the ✨ effects pass (see
        _gpu_scene) - the call over it all then leaves the stroke out."""
        label = self.image_label
        if not stroke_only and self.__dict__.pop('_stroke_under_fx_drawn', False):
            self._gpu_overlay_rest(p, area)
            return
        live = self.live_stroke_overlay()
        gflat = self.__dict__.get('_gpu_flat')
        gpu = self.__dict__.get('_gpu_canvas')
        flat_live = self.__dict__.get('_flat_live')
        settle = self.__dict__.get('_halo_settle')
        shalo = self.__dict__.get('_live_halo')
        if settle is not None and shalo is not None and shalo.box is not None and gpu is not None and live is None:
            # 💦 the last stroke's bleed still spreading (see _halo_settle_start): over the
            # layers - it is nothing where the stroke's paint is opaque, so the same as under
            pm = label.pixmap()
            if pm is not None and not pm.isNull():
                dpr = pm.devicePixelRatio() or 1.0
                sw, sh = pm.width() / dpr, pm.height() / dpr
                sx0, sy0 = (label.width() - sw) // 2, (label.height() - sh) // 2
                k = shalo.w / max(1.0, sw)
                to_canvas = QTransform(1.0 / k, 0, 0, 1.0 / k, sx0, sy0)
                shalo.wait()
                hspec = self._tooth_spec_stroke(shalo.w, shalo.h) if settle['blend'] == 'Normal' else None
                if not (hspec is not None and gpu.draw_texture_toothed(
                        p, shalo.texture_id, shalo.w, shalo.h, to_canvas, settle['opacity'], area, hspec)):
                    gpu.draw_texture_id(p, shalo.texture_id, shalo.w, shalo.h, to_canvas, settle['opacity'], area)
        flowing = self.__dict__.get('_flow')
        if (flowing is not None and gpu is not None and flowing['view'] == self._flow_view_key()
                and not gpu.__dict__.get('_live_merged')):       # (else laid into its layer: _live_merge_tooth)
            # 🌊 the last stroke's paint, still running: in its place among the layers
            pm = label.pixmap()
            if pm is not None and not pm.isNull():
                sim = flowing['sim']
                dpr = pm.devicePixelRatio() or 1.0
                sw, sh = pm.width() / dpr, pm.height() / dpr
                fx0, fy0 = (label.width() - sw) // 2, (label.height() - sh) // 2
                fk = sim.w / max(1.0, sw)
                sim.wait()
                ft = QTransform(1.0 / fk, 0, 0, 1.0 / fk, fx0, fy0)
                # on the canvas's threads, as the stroke was while it was drawn and as its
                # layer will show it: drawn plain, it changed look at the pen-up and again dry
                fspec = self._tooth_spec_stroke(sim.w, sim.h)
                if not (fspec is not None and gpu.draw_texture_toothed(
                        p, sim.texture_id, sim.w, sim.h, ft, flowing['opacity'], area, fspec)):
                    gpu.draw_texture_id(p, sim.texture_id, sim.w, sim.h, ft, flowing['opacity'], area)
        if live is not None and gflat is None and self._gl_live_shown(flat_live):
            # 🎮 Smear / Push on the card: drawn from their own texture
            gflat = flat_live._gl
        if gflat is not None and hasattr(gflat, 'wait'):
            gflat.wait()        # (on the card: the brush's last draws before this context samples them)
        if live is not None and gpu is not None and gpu.__dict__.get('_live_merged'):
            live = None         # laid into its blended layer already (see _live_merge)
        if (live is not None and gflat is not None and gpu is not None
                and not self._brush_erasing()):         # (🧽: the frame, not the rub)
            pm = label.pixmap()
            if pm is not None and not pm.isNull():
                image, opacity, mode = live
                dpr = pm.devicePixelRatio() or 1.0
                sw, sh = pm.width() / dpr, pm.height() / dpr
                x0, y0 = (label.width() - sw) // 2, (label.height() - sh) // 2
                k = image.width() / max(1.0, sw)
                ow, oh = gflat.overlay_size
                to_canvas = QTransform(1.0 / k, 0, 0, 1.0 / k, x0, y0)
                under = self.__dict__.get('_bb_under')
                halo = self.__dict__.get('_live_halo')
                if halo is not None and halo.box is not None:
                    # 💦 the stroke's bleed into the wet canvas, under it (as the baked one is laid)
                    halo.wait()
                    drawn = False
                    if under is not None:
                        # 🖍 a brush blend stroke's bleed is blended too (as _brush_blended bakes it)
                        hnote = self.__dict__.get('_bb_halo_note')
                        if hnote is None:
                            hnote = self._bb_halo_note = {'key': None, 'rects': [], 'all': True, 'mip': False}
                        drawn = gpu.draw_brush_blend(p, halo.texture_id, (halo.w, halo.h),
                                                     (under.width(), under.height()), under, hnote, to_canvas,
                                                     opacity, getattr(self, '_live_ink_alpha', 1.0), self._bb_mode, area)
                    if not drawn:
                        hspec = (self._tooth_spec_stroke(halo.w, halo.h)
                                 if under is None and getattr(self.active_layer, 'blend', 'Normal') == 'Normal' else None)
                        if not (hspec is not None and gpu.draw_texture_toothed(
                                p, halo.texture_id, halo.w, halo.h, to_canvas, opacity, area, hspec)):
                            gpu.draw_texture_id(p, halo.texture_id, halo.w, halo.h, to_canvas, opacity, area)
                if under is not None:
                    # 🖍 brush blend: blended with what was under it, on the card
                    note = self.__dict__.get('_bb_note')
                    if note is None:
                        note = self._bb_note = {'key': None, 'rects': [], 'all': True, 'mip': False}
                    if gpu.draw_brush_blend(p, gflat.overlay_texture_id, (ow, oh),
                                            (under.width(), under.height()), under, note, to_canvas,
                                            opacity, getattr(self, '_live_ink_alpha', 1.0),
                                            self._bb_mode, area):
                        live = None
                    elif gpu.draw_texture_id(p, gflat.overlay_texture_id, ow, oh, to_canvas, opacity, area):
                        live = None     # (the shader would not: the stroke as it is, blended at pen-up)
                elif self.__dict__.get('_tile_fx') is not None:
                    # an effect under the brush (Noise, Distort): its picture through the stroke
                    fxs = self._tile_fx
                    # (🎮 on the card: its texture there - else the CPU's tiles, sent up)
                    shown = fxs['card'].texture if fxs.get('card') is not None else fxs['tiles'].image
                    if gpu.draw_brush_blend(p, gflat.overlay_texture_id, (ow, oh),
                                            (shown.width(), shown.height()), shown, fxs['note'], to_canvas,
                                            opacity, 1.0, ('under',), area):
                        live = None
                    elif gpu.draw_texture_id(p, gflat.overlay_texture_id, ow, oh, to_canvas, opacity, area):
                        live = None
                elif self.__dict__.get('_hist_under') is not None:
                    # 🕘 History: the picture through the stroke, on the card
                    hist = self._hist_under
                    note = self.__dict__.get('_hist_note')
                    if note is None:
                        note = self._hist_note = {'key': None, 'rects': [], 'all': True, 'mip': False}
                    keep = 1.0 - max(0.0, min(1.0, self.brush_settings.get('mix', 0) / 100.0))
                    if gpu.draw_brush_blend(p, gflat.overlay_texture_id, (ow, oh),
                                            (hist.width(), hist.height()), hist, note, to_canvas,
                                            opacity, getattr(self, '_live_ink_alpha', 1.0),
                                            ('history', keep), area):
                        live = None
                    elif gpu.draw_texture_id(p, gflat.overlay_texture_id, ow, oh, to_canvas, opacity, area):
                        live = None
                else:
                    # 🧵 on the canvas's threads as it is laid (the layer is
                    # toothed on the card too: no change when the pen lifts)
                    spec = (self._tooth_spec_stroke(ow, oh)
                            if getattr(self.active_layer, 'blend', 'Normal') == 'Normal' else None)
                    if spec is not None and gpu.draw_texture_toothed(
                            p, gflat.overlay_texture_id, ow, oh, to_canvas, opacity, area, spec):
                        live = None
                    elif gpu.draw_texture_id(p, gflat.overlay_texture_id, ow, oh, to_canvas, opacity, area):
                        live = None
        if live is not None:
            pm = label.pixmap()
            if pm is not None and not pm.isNull():
                image, opacity, mode = live
                dpr = pm.devicePixelRatio() or 1.0
                sw, sh = pm.width() / dpr, pm.height() / dpr
                x0, y0 = (label.width() - sw) // 2, (label.height() - sh) // 2
                k = image.width() / max(1.0, sw)            # stroke pixels per canvas px
                target = QRectF(x0, y0, sw, sh)
                if area is not None:
                    target = target.intersected(QRectF(area))
                gpu = self.__dict__.get('_gpu_canvas')
                if (mode is None and gpu is not None and getattr(gpu, 'embedded', False)
                        and image.format() == QImage.Format_ARGB32_Premultiplied):
                    # The stroke as a texture of its own, kept on the graphics
                    # card: only the piece that changed goes up each frame
                    # (QPainter took every piece for a new texture: ~4.7 ms).
                    if area is None:
                        # A whole frame: still only what changed since the last
                        # upload goes up (_live_upload, see _mark_live_dirty) -
                        # sent whole every frame, the screen-sized stroke image
                        # cost ~2 ms a frame (Smudge, Blend, Smear ...). All of
                        # it once at a stroke's start (its buffer was cleared).
                        up = self.__dict__.pop('_live_upload', None)
                        full = self.__dict__.get('_live_upload_full', True)
                        self._live_upload_full = False
                        if full:
                            note = {'key': None, 'rects': [], 'all': True, 'mip': False}
                        else:
                            rects = ([up.adjusted(-2, -2, 2, 2).intersected(image.rect())]
                                     if up is not None else [])
                            note = {'key': image.cacheKey(), 'rects': rects, 'all': False, 'mip': False}
                    else:
                        src = QRectF((target.x() - x0) * k, (target.y() - y0) * k,
                                     target.width() * k, target.height() * k).toAlignedRect().adjusted(
                                         -2, -2, 2, 2).intersected(image.rect())
                        note = {'key': image.cacheKey(), 'rects': [src], 'all': False, 'mip': False}
                    to_canvas = QTransform(1.0 / k, 0, 0, 1.0 / k, x0, y0)
                    if gpu._draw_layer_texture(p, image, note, to_canvas, opacity, area):
                        live = None
            if live is not None and pm is not None and not pm.isNull():
                p.save()
                if opacity < 1.0:
                    p.setOpacity(opacity)
                if mode is not None:
                    p.setCompositionMode(mode)
                p.setRenderHint(QPainter.SmoothPixmapTransform, True)
                if area is None:
                    p.drawImage(target, image)
                elif not target.isEmpty():
                    src = QRectF((target.x() - x0) * k, (target.y() - y0) * k,
                                 target.width() * k, target.height() * k).toAlignedRect().intersected(image.rect())
                    # Only inside the area redrawn this frame: the piece, cut
                    # to whole stroke pixels, reaches a fraction past it when
                    # the stroke is finer than the canvas (the screen's own
                    # pixels, 1.5x) - and there the picture under it is last
                    # frame's, stroke and all: laid twice, thin lines at the
                    # edges of the pieces (glaring with Overlay and the like).
                    p.setClipRect(target)
                    if not src.isEmpty():
                        piece = image.copy(src)     # a small upload, not the whole stroke image
                        p.drawImage(QRectF(src.x() / k + x0, src.y() / k + y0,
                                           src.width() / k, src.height() / k), piece)
                p.restore()
        if stroke_only:
            self._stroke_under_fx_drawn = True
            return
        self._gpu_overlay_rest(p, area)

    def _gpu_overlay_rest(self, p, area):
        """What _gpu_overlay draws over the stroke: the clean reference, the
        grid / crosshair, the dot grid, a tool's preview."""
        cover = self._studio_float_cover()
        if cover is not None:
            self._draw_studio_float_cover(p, cover)     # ◧ the picture is in the floating panel
        elif self._clean_reference_on():
            self._draw_clean_reference(p)       # ◧🔒 the picture as it is
        if (self.crosshair_overlay or self.grid_overlay) and self.lines_visible:
            tx = self._compute_line_transform()
            if tx:
                p.save()
                self._draw_fixed_overlays(p, tx['draw_x'], tx['draw_y'],
                                          tx['zoomed_width'], tx['zoomed_height'])
                p.restore()
        self.paint_dot_grid(p)               # ∴ the dot grid, over it all
        self._gpu_tool_overlay(p, area)      # a line / shape being placed, 🌈 handles

    def _hide_gpu_view(self):
        """The plain canvas shows again: drawn now, on screen, and the GPU
        window goes away a moment after - not before it is there (a blink)."""
        gpu = getattr(self, '_gpu_view', None)
        if gpu is None or self.__dict__.get('_gpu_display'):
            return      # it is the display (see _gpu_display_frame): it stays
        if not gpu.active:
            gpu.put_away()
            return
        try:
            self.image_label.repaint()
        except Exception:
            pass
        gpu.put_away_soon()

    def _finish_view_motion(self):
        """A stroke (or anything that needs the plain canvas) is starting
        while the GPU view still shows: the canvas made for this view now,
        then the GPU view put away."""
        gpu = self._gpu_target()
        if gpu is None or not gpu.active:
            return
        if not getattr(self, '_view_in_motion', False):
            if not self.__dict__.get('_gpu_display'):
                gpu.put_away()  # at rest already, only going away: the canvas is there
            return
        timer = getattr(self, '_view_settle_timer', None)
        if timer is not None:
            timer.stop()
        self._view_in_motion = False
        self._settle_job = None
        if self.current_image:
            self._settled_frame()
        self._hide_gpu_view()

    def _settled_frame(self):
        """The view has come to rest: the plain canvas's frame made for it -
        unless the GPU canvas is the display. There the view is on screen
        already, drawn from the layers' own images, and the plain frame under
        it is only made when something asks for it (_view_pixmap). Made here
        every time, a painting with thick paint was lit again on the CPU after
        each zoom and pan: the app not answering for 3-13 s."""
        if self.__dict__.get('_gpu_display') and not self._force_cpu_frame:
            gpu = self.__dict__.get('_gpu_canvas')
            try:
                scene = self._gpu_scene('canvas') if gpu is not None and not gpu.failed else None
                if scene is not None:
                    gpu.set_scene(*scene)
                    self._cpu_frame_stale = True
                    return
            except Exception as e:
                print(f"\U0001F3AE GPU frame at rest failed, the plain one made: {e}")
        self._smart_zoom_display(settled=True)

    def _motion_frame(self):
        """Zooming / panning with effects on: the last finished frame moved
        and scaled to the new view - a few ms - instead of the picture, the
        layers and the effects done again for every step (~250 ms each with
        a value filter over a few hundred strokes: the app seemed to hang).
        The real frame follows once the view rests (see _begin_view_motion),
        the layers laid again a slice at a time. True when it showed one."""
        kept = getattr(self, '_shown_frame', None)
        label = getattr(self, 'image_label', None)
        if (kept is None or label is None or kept[0] != self.current_image
                or not getattr(self, '_view_in_motion', False) or not self._heavy_view()
                or getattr(self, '_pdf_doc', None) is not None or self._video_playing
                or self.image_label.is_animation_active() or self._frame_timer.isActive()):
            return False
        _path, old, old_tf = kept
        w, h = label.width(), label.height()
        try:
            params = self._fx_view_params()
            new_tf = self._layer_view_transform((w, h, *params))
        except Exception:
            return False
        back, ok = old_tf.inverted()
        if not ok:
            return False
        # At the screen's own resolution: drawn 1:1, where a window-sized
        # frame was scaled up again by the label on every paint (150 % display).
        dpr = label.devicePixelRatioF() or 1.0
        frame = QPixmap(max(1, round(w * dpr)), max(1, round(h * dpr)))
        frame.setDevicePixelRatio(dpr)
        self._fill_canvas(frame)
        p = QPainter(frame)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.setTransform(back * new_tf)
        p.drawPixmap(0, 0, old)
        p.end()
        label.setPixmap(frame)
        return True

    def _smart_zoom_display(self, settled=False):
        """OPTIMIZED zoom display - avoids GPU reprocessing during interactive zoom"""
        if not self.current_image:
            return
        self._update_zoom_readout()
        if not settled:
            self._begin_view_motion()
            if self._gpu_frame() or self._motion_frame():
                return

        # A playing film: refit the frame on screen, the next one follows suit.
        if self._frame_timer.isActive():
            self._refit_sequence_frame()
            return

        # For animated GIFs the frame callback already handles zoom via _scale_pixmap;
        # nothing extra to do here — next frame will pick up the new zoom factor.
        if self.image_label.is_animation_playing():
            return
        if self.image_label.is_animation_paused():
            self._redraw_paused_gif_frame()
            return
        # A video likewise; there is no file below to read a picture from.
        if self._video_playing:
            self._redraw_paused_video_frame()
            return
        # Layers under the effects need them run again over the new view,
        # which only the full render does (see _fx_composite).
        if self._fx_layers_on() and getattr(self, '_pdf_doc', None) is None:
            self.display_image(self.current_image)
            return

        # PDF only: schedule a sharper re-render of the page if we've zoomed in
        # past the current raster's resolution (no-op for images/spreads).
        if getattr(self, '_pdf_doc', None) is not None:
            self._maybe_schedule_pdf_hires()

        # The fast zoom path reuses a cached image from before the effects
        # below, which would drop them on pan / zoom / resize. With any of them
        # on, use the full display path — its enhancement cache keeps the
        # finished effect, so the heavy work still runs once per setting.
        if (getattr(self, 'value_filter_enabled', False) or getattr(self, 'edge_detection_enabled', False)
                or getattr(self, 'color_groups_enabled', False)
                or getattr(self, 'object_groups_enabled', False)
                or getattr(self, 'form_lines_enabled', False)
                or getattr(self, 'iris_enabled', False)
                or getattr(self, 'toon_enabled', False)
                or getattr(self, 'grain_enabled', False)
                or getattr(self, 'curves_enabled', False)
                or getattr(self, 'erase_strokes', None) or getattr(self, 'current_erase_stroke', None)):
            self.display_image(self.current_image)
            return
            
        try:
            # CRITICAL OPTIMIZATION: During zoom, use the last processed image to avoid GPU calls
            # This prevents freezing during interactive zoom operations
            
            # If we have a recently processed image cached, use it for zoom
            if (hasattr(self, '_last_processed_image') and 
                self._last_processed_image and
                not self._last_processed_image.isNull() and
                (self.lut_enabled or not self._last_processed_has_lut)):
                
                # Use the cached processed image for zoom operations
                processed_pixmap = QPixmap.fromImage(self._last_processed_image)
                
                # Apply transforms if needed (these are fast)
                if self.rotation_angle != 0 or self.flipped_h or self.flipped_v:
                    processed_pixmap = self._apply_cached_transforms(processed_pixmap)
                
                # Scale and display - FAST operation, no GPU processing
                final_pixmap = self._scale_pixmap(processed_pixmap, self.current_image)
                
                # Draw lines directly on the scaled pixmap if any exist
                if self.lines_visible and (self.has_marks()):
                    painter = QPainter(final_pixmap)
                    painter.setRenderHint(QPainter.Antialiasing, False)
                    # Determine zoom_factor first, then compute base thickness for non-pressure primitives
                    zoom_factor = getattr(self.image_label, 'zoom_factor', 1.0)
                    zoom_scaled_thickness = max(1, self.line_thickness)
                    painter.setPen(QPen(self.line_color, zoom_scaled_thickness, Qt.SolidLine))
                    
                    # Get transformation parameters
                    original_size = processed_pixmap.size()
                    label_size = self.image_label.size()
                    
                    # Calculate scaling factors
                    # original_size is the already-rotated pixmap, so it is the
                    # display reference as-is (see _compute_line_transform).
                    display_ref = original_size
                        
                    base_scaled = display_ref.scaled(label_size, Qt.KeepAspectRatio)
                    zoomed_width = int(base_scaled.width() * zoom_factor)
                    zoomed_height = int(base_scaled.height() * zoom_factor)
                    
                    draw_x = (label_size.width() - zoomed_width) // 2 + int(self.image_label.pan_offset_x)
                    draw_y = (label_size.height() - zoomed_height) // 2 + int(self.image_label.pan_offset_y)
                    
                    scale_x = zoomed_width / original_size.width()
                    scale_y = zoomed_height / original_size.height()
                    
                    # Draw vertical lines
                    # Every mark type, in creation order (see _paint_marks).
                    self._paint_marks(painter, final_pixmap.width(), final_pixmap.height(),
                                      original_size, scale_x, scale_y, draw_x, draw_y)
                    painter.end()
                
                # Handle image visibility toggle
                if not self.image_visible:
                    # Create a blank pixmap with the same size but keep lines visible
                    blank_pixmap = QPixmap(final_pixmap.size())
                    self._fill_canvas(blank_pixmap)  # The background layer
                    
                    # If there are lines, copy them from final_pixmap to blank_pixmap
                    if self.lines_visible and (self.has_marks()):
                        painter = QPainter(blank_pixmap)
                        painter.setRenderHint(QPainter.Antialiasing, False)
                        # Apply zoom scaling to line thickness for consistent visual appearance
                        zoom_scaled_thickness = max(1, self.line_thickness)
                        painter.setPen(QPen(self.line_color, zoom_scaled_thickness, Qt.SolidLine))
                        
                        # Use the same coordinate transformations as above
                        original_size = processed_pixmap.size()
                        label_size = self.image_label.size()
                        zoom_factor = getattr(self.image_label, 'zoom_factor', 1.0)
                        
                        # original_size is the already-rotated pixmap, so it is the
                        # display reference as-is (see _compute_line_transform).
                        display_ref = original_size
                            
                        base_scaled = display_ref.scaled(label_size, Qt.KeepAspectRatio)
                        zoomed_width = int(base_scaled.width() * zoom_factor)
                        zoomed_height = int(base_scaled.height() * zoom_factor)
                        
                        draw_x = (label_size.width() - zoomed_width) // 2 + int(self.image_label.pan_offset_x)
                        draw_y = (label_size.height() - zoomed_height) // 2 + int(self.image_label.pan_offset_y)
                        
                        scale_x = zoomed_width / original_size.width()
                        scale_y = zoomed_height / original_size.height()
                        
                        # Draw vertical lines
                        # Every mark type, in creation order (see _paint_marks).
                        self._paint_marks(painter, blank_pixmap.width(), blank_pixmap.height(),
                                          original_size, scale_x, scale_y, draw_x, draw_y)
                        painter.end()
                    
                    final_pixmap = blank_pixmap
                
                self.image_label.setPixmap(self._apply_fixed_overlays_to_pixmap(final_pixmap))
                
                # Show zoom status
                zoom = getattr(self.image_label, 'zoom_factor', 1.0)
                self.status.showMessage(f"Zoom: {zoom:.1f}x (GPU cached)")
                return
            
            # If no cached processed image, check LUT cache
            if self.lut_enabled and self.current_lut and self.lut_strength > 0:
                cache_key = self._get_lut_cache_key()
                
                # Check if we have cached LUT result
                if (hasattr(self, '_lut_process_cache') and 
                    cache_key in self._lut_process_cache):
                    
                    cached_pixmap = self._lut_process_cache[cache_key]
                    
                    # Apply transforms if needed
                    if self.rotation_angle != 0 or self.flipped_h or self.flipped_v:
                        processed_pixmap = self._apply_cached_transforms(cached_pixmap)
                    else:
                        processed_pixmap = cached_pixmap
                    
                    # Scale and display with lines
                    final_pixmap = self._scale_pixmap(processed_pixmap, self.current_image)
                    
                    # Draw lines directly on the scaled pixmap if any exist
                    if self.lines_visible and (self.has_marks()):
                        painter = QPainter(final_pixmap)
                        painter.setRenderHint(QPainter.Antialiasing, False)
                        # Apply zoom scaling to line thickness for consistent visual appearance
                        zoom_factor = getattr(self.image_label, 'zoom_factor', 1.0)
                        zoom_scaled_thickness = max(1, self.line_thickness)
                        painter.setPen(QPen(self.line_color, zoom_scaled_thickness, Qt.SolidLine))
                        
                        # Get transformation parameters
                        original_size = processed_pixmap.size()
                        label_size = self.image_label.size()
                        zoom_factor = self.image_label.zoom_factor
                        
                        # Calculate scaling factors
                        # original_size is the already-rotated pixmap, so it is the
                        # display reference as-is (see _compute_line_transform).
                        display_ref = original_size
                            
                        base_scaled = display_ref.scaled(label_size, Qt.KeepAspectRatio)
                        zoomed_width = int(base_scaled.width() * zoom_factor)
                        zoomed_height = int(base_scaled.height() * zoom_factor)
                        
                        draw_x = (label_size.width() - zoomed_width) // 2 + int(self.image_label.pan_offset_x)
                        draw_y = (label_size.height() - zoomed_height) // 2 + int(self.image_label.pan_offset_y)
                        
                        scale_x = zoomed_width / original_size.width()
                        scale_y = zoomed_height / original_size.height()
                        
                        # Draw vertical lines
                        # Every mark type, in creation order (see _paint_marks).
                        self._paint_marks(painter, final_pixmap.width(), final_pixmap.height(),
                                          original_size, scale_x, scale_y, draw_x, draw_y)
                        painter.end()
                    
                    # Handle image visibility toggle
                    if not self.image_visible:
                        # Create a blank pixmap with the same size but keep lines visible
                        blank_pixmap = QPixmap(final_pixmap.size())
                        self._fill_canvas(blank_pixmap)  # The background layer
                        
                        # If there are lines, copy them from final_pixmap to blank_pixmap
                        if self.lines_visible and (self.has_marks()):
                            painter = QPainter(blank_pixmap)
                            painter.setRenderHint(QPainter.Antialiasing, False)
                            # Apply zoom scaling to line thickness for consistent visual appearance
                            zoom_factor = getattr(self.image_label, 'zoom_factor', 1.0)
                            zoom_scaled_thickness = max(1, self.line_thickness)
                            painter.setPen(QPen(self.line_color, zoom_scaled_thickness, Qt.SolidLine))
                            
                            # Use the same coordinate transformations as above
                            original_size = processed_pixmap.size()
                            label_size = self.image_label.size()
                            zoom_factor = getattr(self.image_label, 'zoom_factor', 1.0)
                            
                            # original_size is the already-rotated pixmap, so it is the
                            # display reference as-is (see _compute_line_transform).
                            display_ref = original_size
                                
                            base_scaled = display_ref.scaled(label_size, Qt.KeepAspectRatio)
                            zoomed_width = int(base_scaled.width() * zoom_factor)
                            zoomed_height = int(base_scaled.height() * zoom_factor)
                            
                            draw_x = (label_size.width() - zoomed_width) // 2 + int(self.image_label.pan_offset_x)
                            draw_y = (label_size.height() - zoomed_height) // 2 + int(self.image_label.pan_offset_y)
                            
                            scale_x = zoomed_width / original_size.width()
                            scale_y = zoomed_height / original_size.height()
                            
                            # Draw vertical lines
                            # Every mark type, in creation order (see _paint_marks).
                            self._paint_marks(painter, blank_pixmap.width(), blank_pixmap.height(),
                                              original_size, scale_x, scale_y, draw_x, draw_y)
                            painter.end()
                        
                        final_pixmap = blank_pixmap
                    
                    self.image_label.setPixmap(self._apply_fixed_overlays_to_pixmap(final_pixmap))
                    
                    zoom = getattr(self.image_label, 'zoom_factor', 1.0)
                    self.status.showMessage(f"Zoom: {zoom:.1f}x (LUT cached)")
                    return
            
            # Last resort: use original image without LUT processing during zoom
            # This prevents freezing when no cache is available, but respect current LUT strength
            base_pixmap = None
            if self.current_image in self.pixmap_cache:
                base_pixmap = self.pixmap_cache[self.current_image]
            else:
                base_pixmap, error = safe_load_pixmap(self.current_image)
                if error or (not base_pixmap) or base_pixmap.isNull():
                    return
            picture_only = self._studio_fx_picture_only()
            projected = self._fx_projected()        # ◧✨← the sheet has its study: no effects over it
            if not picture_only:
                base_pixmap = self._studio_sheet(base_pixmap)
            # Apply fast enhancements first (grayscale/contrast/gamma)
            preview_pixmap = self.apply_fast_enhancements(base_pixmap.copy()) if (not projected and (self.grayscale_value!=0 or self.contrast_value!=50 or self.gamma_value!=0)) else base_pixmap
            # Apply lightweight LUT preview at current strength (no caching write to avoid thrash)
            if self.lut_enabled and self.current_lut and self.lut_strength>0 and not projected:
                try:
                    preview_pixmap = self.apply_lut_to_image(preview_pixmap, self.current_lut, self.lut_strength)
                except Exception as _e:
                    pass
            if picture_only:
                preview_pixmap = self._studio_sheet(preview_pixmap)    # ◧ the canvas left as it is
            # Apply transforms
            if self.rotation_angle != 0 or self.flipped_h or self.flipped_v:
                preview_pixmap = self._apply_cached_transforms(preview_pixmap)
            final_pixmap = self._scale_pixmap(preview_pixmap, self.current_image)
            
            # Draw lines directly on the scaled pixmap if any exist
            if self.lines_visible and (self.has_marks()):
                painter = QPainter(final_pixmap)
                painter.setRenderHint(QPainter.Antialiasing, False)
                # Apply zoom scaling to line thickness for consistent visual appearance
                zoom_factor = getattr(self.image_label, 'zoom_factor', 1.0)
                zoom_scaled_thickness = max(1, self.line_thickness)
                painter.setPen(QPen(self.line_color, zoom_scaled_thickness, Qt.SolidLine))
                
                # Get transformation parameters
                original_size = preview_pixmap.size()
                label_size = self.image_label.size()
                zoom_factor = self.image_label.zoom_factor
                
                # Calculate scaling factors
                # original_size is the already-rotated pixmap, so it is the
                # display reference as-is (see _compute_line_transform).
                display_ref = original_size
                    
                base_scaled = display_ref.scaled(label_size, Qt.KeepAspectRatio)
                zoomed_width = int(base_scaled.width() * zoom_factor)
                zoomed_height = int(base_scaled.height() * zoom_factor)
                
                draw_x = (label_size.width() - zoomed_width) // 2 + int(self.image_label.pan_offset_x)
                draw_y = (label_size.height() - zoomed_height) // 2 + int(self.image_label.pan_offset_y)
                
                scale_x = zoomed_width / original_size.width()
                scale_y = zoomed_height / original_size.height()
                
                # Draw vertical lines
                # Every mark type, in creation order (see _paint_marks).
                self._paint_marks(painter, final_pixmap.width(), final_pixmap.height(),
                                  original_size, scale_x, scale_y, draw_x, draw_y)
                painter.end()
            
            # Handle image visibility toggle
            if not self.image_visible:
                # Create a blank pixmap with the same size but keep lines visible
                blank_pixmap = QPixmap(final_pixmap.size())
                self._fill_canvas(blank_pixmap)  # The background layer
                
                # If there are lines, copy them from final_pixmap to blank_pixmap
                if self.lines_visible and (self.has_marks()):
                    painter = QPainter(blank_pixmap)
                    painter.setRenderHint(QPainter.Antialiasing, False)
                    # Apply zoom scaling to line thickness for consistent visual appearance
                    zoom_factor = getattr(self.image_label, 'zoom_factor', 1.0)
                    zoom_scaled_thickness = max(1, self.line_thickness)
                    painter.setPen(QPen(self.line_color, zoom_scaled_thickness, Qt.SolidLine))
                    
                    # Use the same coordinate transformations as above
                    original_size = preview_pixmap.size()
                    label_size = self.image_label.size()
                    zoom_factor = self.image_label.zoom_factor
                    
                    # original_size is the already-rotated pixmap, so it is the
                    # display reference as-is (see _compute_line_transform).
                    display_ref = original_size
                        
                    base_scaled = display_ref.scaled(label_size, Qt.KeepAspectRatio)
                    zoomed_width = int(base_scaled.width() * zoom_factor)
                    zoomed_height = int(base_scaled.height() * zoom_factor)
                    
                    draw_x = (label_size.width() - zoomed_width) // 2 + int(self.image_label.pan_offset_x)
                    draw_y = (label_size.height() - zoomed_height) // 2 + int(self.image_label.pan_offset_y)
                    
                    scale_x = zoomed_width / original_size.width()
                    scale_y = zoomed_height / original_size.height()
                    
                    # Draw vertical lines
                    # Every mark type, in creation order (see _paint_marks).
                    self._paint_marks(painter, blank_pixmap.width(), blank_pixmap.height(),
                                      original_size, scale_x, scale_y, draw_x, draw_y)
                    painter.end()
                
                final_pixmap = blank_pixmap
            
            self.image_label.setPixmap(self._apply_fixed_overlays_to_pixmap(final_pixmap))
            zoom = getattr(self.image_label, 'zoom_factor', 1.0)
            # Show more specific status based on whether LUT was applied
            if self.lut_enabled and self.current_lut and self.lut_strength > 0:
                lut_name = self.current_lut_name if self.current_lut_name != "None" else "LUT"
                self.status.showMessage(f"Zoom: {zoom:.1f}x (live {lut_name} preview)")
            else:
                self.status.showMessage(f"Zoom: {zoom:.1f}x (no LUT)")
            
        except Exception as e:
            print(f"Error in smart zoom display: {e}")
            # Emergency fallback - show original image
            try:
                if self.current_image in self.pixmap_cache:
                    original_pixmap = self.pixmap_cache[self.current_image]
                else:
                    original_pixmap, error = safe_load_pixmap(self.current_image)
                    if error or original_pixmap.isNull():
                        return
                original_pixmap = self._studio_sheet(original_pixmap)
                final_pixmap = self._scale_pixmap(original_pixmap, self.current_image)
                
                # Draw lines on emergency fallback if any exist
                if self.lines_visible and (self.has_marks()):
                    painter = QPainter(final_pixmap)
                    painter.setRenderHint(QPainter.Antialiasing, False)
                    # Apply zoom scaling to line thickness for consistent visual appearance
                    zoom_factor = getattr(self.image_label, 'zoom_factor', 1.0)
                    zoom_scaled_thickness = max(1, self.line_thickness)
                    painter.setPen(QPen(self.line_color, zoom_scaled_thickness, Qt.SolidLine))
                    
                    # Simple scaling for emergency fallback
                    original_size = original_pixmap.size()
                    scale_x = final_pixmap.width() / original_size.width()
                    scale_y = final_pixmap.height() / original_size.height()
                    
                    # Draw vertical lines
                    # Every mark type, in creation order (see _paint_marks).
                    self._paint_marks(painter, final_pixmap.width(), final_pixmap.height(),
                                      original_size, scale_x, scale_y, 0, 0)
                    painter.end()
                
                # Handle image visibility toggle
                if not self.image_visible:
                    # Create a blank pixmap with the same size but keep lines visible
                    blank_pixmap = QPixmap(final_pixmap.size())
                    self._fill_canvas(blank_pixmap)  # The background layer
                    
                    # If there are lines, copy them from final_pixmap to blank_pixmap
                    if self.lines_visible and (self.has_marks()):
                        painter = QPainter(blank_pixmap)
                        painter.setRenderHint(QPainter.Antialiasing, False)
                        # Apply zoom scaling to line thickness for consistent visual appearance
                        zoom_factor = getattr(self.image_label, 'zoom_factor', 1.0)
                        zoom_scaled_thickness = max(1, self.line_thickness)
                        painter.setPen(QPen(self.line_color, zoom_scaled_thickness, Qt.SolidLine))
                        
                        # Use the same coordinate transformations as above
                        original_size = original_pixmap.size()
                        scale_x = final_pixmap.width() / original_size.width()
                        scale_y = final_pixmap.height() / original_size.height()
                        
                        # Draw vertical lines
                        # Every mark type, in creation order (see _paint_marks).
                        self._paint_marks(painter, blank_pixmap.width(), blank_pixmap.height(),
                                          original_size, scale_x, scale_y, 0, 0)
                        painter.end()
                    
                    final_pixmap = blank_pixmap
                
                self.image_label.setPixmap(self._apply_fixed_overlays_to_pixmap(final_pixmap))
            except Exception as fallback_e:
                print(f"Fallback also failed: {fallback_e}")
                pass
