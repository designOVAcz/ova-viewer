"""Wet paint: what is still wet, its clocks, the hairs reading the canvas, flow and halo.

A part of the main window (RandomImageViewer inherits WetPaintMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import math
import os
import time

from PySide6.QtGui import QPixmap, QPainter, QColor, QTransform, QImage
from PySide6.QtCore import Qt, QTimer, QSize, QRect, QRectF, QPointF
from random_image_viewer.image_utils import is_animated_image, is_video_file
from random_image_viewer.drawing import brushes


class WetPaintMixin:
    def _wet_state(self):
        """This picture's drying clocks: {'image', 't0', 'floor', 'size', 'maps'}."""
        st = self.__dict__.get('_wet')
        if st is None or st['image'] != self.current_image:
            st = self._wet = {'image': self.current_image, 't0': time.monotonic() - 1.0,
                              'floor': None, 'size': None, 'maps': {}}
            from random_image_viewer.drawing import gpu_clocks
            if gpu_clocks._shared is not None:
                gpu_clocks._shared.reset()          # (the last picture's clocks on the card, gone)
        return st

    def _wet_clocks_card(self, mw, mh):
        """💧 The drying clocks on the card (gpu_clocks), on a grid mw x mh -
        or None: the card cannot (numpy arrays then)."""
        from random_image_viewer.drawing import gpu_clocks
        clocks = gpu_clocks.shared()
        if clocks is not None and clocks.size != (mw, mh):
            clocks.reset((mw, mh))
            st = self._wet_state()
            st['maps'] = {k: m for k, m in st['maps'].items() if not isinstance(m, str)}
        return clocks

    def _wet_clock_max(self, wanted):
        """The largest of the drying clocks of the layers *wanted*, as a numpy
        array (those on the card read back - for the CPU's own work), or None."""
        import numpy as np
        st = self._wet_state()
        maps = [st['maps'][id(l)] for l in wanted if id(l) in st['maps']]
        arrays = [m for m in maps if not isinstance(m, str)]
        on_card = [id(l) for l in wanted if isinstance(st['maps'].get(id(l)), str)]
        if on_card:
            from random_image_viewer.drawing import gpu_clocks
            clocks = gpu_clocks._shared
            got = None
            if clocks is not None:
                try:
                    got = clocks.read(on_card)
                except Exception as e:
                    gpu_clocks.failed(e)
            if got is not None:
                arrays.append(got)
        if not arrays:
            return None
        return arrays[0] if len(arrays) == 1 else np.maximum.reduce(arrays)

    def dry_all_paint(self):
        """🌬 Everything on the canvas dry, now - paint, lines, the picture."""
        st = self._wet_state()
        st['floor'] = time.monotonic() - st['t0']
        self.status.showMessage("🌬 All paint is dry: the next strokes lie over it and do not "
                                "mix with it", 4000)

    def _wet_record(self, size, stamps=None, points=None, width=None):
        """A stroke just laid: where it went, the active layer's paint is
        wet from now (stamps (x, y, size, ...) or round-pen *points* *width*
        wide, picture px of *size*)."""
        if self.paint_dry_s <= 0 or size is None or not (stamps or points):
            return
        try:
            import cv2
            import numpy as np
            W, H = int(size.width()), int(size.height())
            if W <= 0 or H <= 0:
                return
            st = self._wet_state()
            s = min(1.0, self._WET_MAP_EDGE / max(W, H))
            mw, mh = max(1, int(math.ceil(W * s))), max(1, int(math.ceil(H * s)))
            if st['size'] != (W, H, s):
                st['size'], st['maps'] = (W, H, s), {}
            now = time.monotonic() - st['t0']
            clock = st['maps'].get(id(self.active_layer))
            # 🎮 on the card: the stroke's discs drawn into its layer's clock there
            # (gpu_clocks) - not a mask made and set on the CPU at every pen-up
            card = self._wet_clocks_card(mw, mh) if not isinstance(clock, np.ndarray) else None
            if card is not None:
                from random_image_viewer.drawing import gpu_clocks
                try:
                    card.record(id(self.active_layer),
                                gpu_clocks.discs(stamps=stamps, points=points, width=width, s=s), now)
                    st['maps'][id(self.active_layer)] = 'card'
                    st['ver'] = st.get('ver', 0) + 1
                    return
                except Exception as e:
                    gpu_clocks.failed(e)
                    clock = None
            if isinstance(clock, str):
                clock = None        # (the card's, lost with it: counted as untracked)
            if clock is None:
                clock = st['maps'][id(self.active_layer)] = np.zeros((mh, mw), np.float32)
            mask = np.zeros((mh, mw), np.uint8)
            if stamps:
                for stamp in stamps:
                    cv2.circle(mask, (int(round(stamp[0] * s)), int(round(stamp[1] * s))),
                               max(1, int(round(stamp[2] * s * 0.5))), 255, -1)
            else:
                pts = np.round(np.asarray([(p[0], p[1]) for p in points], np.float64) * s).astype(np.int32)
                thick = max(1, int(round((width or 1) * s)))
                cv2.polylines(mask, [pts.reshape(-1, 1, 2)], False, 255, thickness=thick)
                for x, y in (pts[0], pts[-1]):
                    cv2.circle(mask, (int(x), int(y)), max(1, thick // 2), 255, -1)
            clock[mask > 0] = now
            st['ver'] = st.get('ver', 0) + 1       # (the card's copy of them is old now)
        except Exception as e:      # never let it stop a stroke
            print(f"💧 wet record: {e}")

    def _wet_weights(self, to_screen, w, h, source=None):
        """How wet the paint is under a stroke starting now, as a (h, w)
        uint8 map (255 wet .. 0 dry) of the device whose pixels *to_screen*
        maps picture coordinates to - or None when it is all wet."""
        if self.paint_dry_s <= 0 or w <= 0 or h <= 0 or self.wet_canvas:
            return None             # (💦 a wet canvas: all of it wet)
        try:
            import cv2
            import numpy as np
            st = self._wet_state()
            wet = self._wet_grid(source or self.brush_settings.get('sample', 'below'))
            floor = st['floor']
            if wet is None:
                return None if floor is None else np.zeros((h, w), np.uint8)
            if wet.min() >= 1.0:
                return None
            s = st['size'][2]
            A = np.float64([[to_screen.m11() / s, to_screen.m21() / s, to_screen.dx()],
                            [to_screen.m12() / s, to_screen.m22() / s, to_screen.dy()]])
            return cv2.warpAffine((wet * 255.0 + 0.5).astype(np.uint8), A, (int(w), int(h)),
                                  flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT,
                                  borderValue=0 if floor is not None else 255)
        except Exception as e:
            print(f"💧 wet weights: {e}")
            return None

    def _wet_grid(self, source='all', clock=False):
        """How wet the paint is, 0..1 float32, on the clocks' own coarse grid
        (picture px times st['size'][2]) - the layers *source* reads ('layer':
        the active one, 'below': it and those under it, else all) - or None
        when none has a clock yet. *clock*: (wet, the clocks) instead."""
        import numpy as np
        st = self._wet_state()
        if source == 'layer':
            wanted = [self.active_layer]
        elif source == 'below' and self.active_layer in self.layers:
            wanted = self.layers[:self.layers.index(self.active_layer) + 1]
        else:
            wanted = list(self.layers)
        t = self._wet_clock_max(wanted)     # (🎮 the card's read back: the CPU works on them here)
        if t is None:
            return None
        floor = st['floor']
        T = float(self.paint_dry_s)
        age = (time.monotonic() - st['t0']) - t
        wet = np.clip((T - age) / (0.5 * T), 0.0, 1.0).astype(np.float32)
        wet[t <= 0] = 0.0 if floor is not None else 1.0       # untracked
        if floor is not None:
            wet[(t > 0) & (t <= floor)] = 0.0
        return (wet, t) if clock else wet

    @property
    def show_wet_paint(self):
        """The wet view as it shows: not in Look (see canvas_weave)."""
        return self.show_wet_paint_set and self.__dict__.get('_work_mode') != 'look'

    @property
    def show_wet_paint_set(self):
        return bool(self.__dict__.get('_show_wet_paint', False))

    def set_show_wet_paint(self, on):
        self._show_wet_paint = bool(on)
        timer = self.__dict__.get('_wet_view_timer')
        if on and timer is None:
            from PySide6.QtCore import QTimer
            timer = self._wet_view_timer = QTimer(self)
            timer.setInterval(1000)
            timer.timeout.connect(self._wet_view_tick)
        if timer is not None:
            timer.start() if on else timer.stop()
        self._weave_changed("👁 Wet paint shown (blue sheen: still wet)" if on else "👁 Wet paint view off")

    def _wet_view_tick(self):
        if not self.show_wet_paint or self.paint_dry_s <= 0:
            return
        self.image_label.update()
        gpu = self.__dict__.get('_gpu_canvas')
        if gpu is not None and gpu.active:
            gpu.update()

    def paint_wet_view(self, painter):
        """👁 The wet paint tinted, over the view (label coordinates)."""
        if self.paint_dry_s <= 0:
            return
        try:
            import numpy as np
            st = self._wet_state()
            to_screen = self._fill_screen_mapper()
            if to_screen is None:
                return
            if self._wet_view_on_card(painter, st, to_screen):
                return
            got = self._wet_grid('all', clock=True) if st['size'] is not None else None
            if got is None:
                if st['floor'] is not None:
                    return
                # nothing has a clock: all of it (older paint) still counts as wet
                W, H = self._sheet_unrotated()
                s = 16.0 / max(1, W, H)
                wet = np.ones((max(1, math.ceil(H * s)), max(1, math.ceil(W * s))), np.float32)
                old = np.ones(wet.shape, bool)
            else:
                wet, clock = got
                W, H, s = st['size']
                old = clock <= 0
            if wet.max() <= 0.0:
                return
            h, w = wet.shape
            rgba = np.empty((h, w, 4), np.uint8)
            # fresh paint a clear sheen; older paint that counts as wet (no
            # clock - laid before drying was on) only faintly
            a = (wet * np.where(old, 0.10, 0.38).astype(np.float32) * 255.0 + 0.5).astype(np.uint8)
            r_, g_, b_ = self._WET_TINT
            # premultiplied
            rgba[..., 0] = (a.astype(np.uint16) * b_ // 255).astype(np.uint8)
            rgba[..., 1] = (a.astype(np.uint16) * g_ // 255).astype(np.uint8)
            rgba[..., 2] = (a.astype(np.uint16) * r_ // 255).astype(np.uint8)
            rgba[..., 3] = a
            img = QImage(rgba.data, w, h, 4 * w, QImage.Format_ARGB32_Premultiplied).copy()
            o = QPointF(to_screen(0, 0))
            ex = (QPointF(to_screen(W, 0)) - o) / max(1, W)
            ey = (QPointF(to_screen(0, H)) - o) / max(1, H)
            m = QTransform(ex.x() / s, ex.y() / s, ey.x() / s, ey.y() / s, o.x(), o.y())
            painter.save()
            painter.setTransform(m, True)
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            painter.drawImage(0, 0, img)
            painter.restore()
        except Exception as e:
            print(f"👁 wet view: {e}")

    def _wet_view_on_card(self, painter, st, to_screen):
        """👁 paint_wet_view on the GPU canvas: the sheen made from the clocks
        kept on the card (gpu_clocks.tint) and drawn from there - not read back
        each second, tinted in numpy and sent up again as an image. True: done."""
        gpu = self.__dict__.get('_gpu_canvas')
        if (gpu is None or not getattr(gpu, 'active', False) or getattr(gpu, 'failed', False)
                or painter.device() is self.image_label or not hasattr(gpu, '_blit')):
            return False
        try:
            from PySide6.QtGui import QPaintEngine
            engine = painter.paintEngine()
            if engine is None or engine.type() != QPaintEngine.OpenGL2:
                return False
            W, H = self._sheet_unrotated()
            o = QPointF(to_screen(0, 0))
            ex = (QPointF(to_screen(W, 0)) - o) / max(1, W)
            ey = (QPointF(to_screen(0, H)) - o) / max(1, H)
            keys = [id(l) for l in self.layers if isinstance(st['maps'].get(id(l)), str)]
            if len(keys) != len(st['maps']) and st['maps']:
                return False        # (some kept in numpy: the CPU's way)
            if not keys:
                if st['floor'] is not None:
                    return True
                # nothing has a clock: all of it (older paint) counts as wet, faintly
                a = int(0.10 * 255.0 + 0.5)
                painter.save()
                painter.setTransform(QTransform(ex.x(), ex.y(), ey.x(), ey.y(), o.x(), o.y()), True)
                painter.fillRect(QRectF(0, 0, W, H), QColor(*self._WET_TINT, a))
                painter.restore()
                return True
            from random_image_viewer.drawing import gpu_clocks
            clocks = gpu_clocks._shared
            if clocks is None or st['size'] is None:
                return False
            _W, _H, s = st['size']
            from PySide6.QtGui import QOpenGLContext
            was = QOpenGLContext.currentContext()
            surface = was.surface() if was is not None else None
            try:
                tex = clocks.tint(keys, time.monotonic() - st['t0'], float(self.paint_dry_s), st['floor'],
                                  self._WET_TINT)
            finally:
                if was is not None and QOpenGLContext.currentContext() is not was:
                    was.makeCurrent(surface)        # (the canvas goes on drawing as it was)
            if tex is None:
                return False
            m = QTransform(ex.x() / s, ex.y() / s, ey.x() / s, ey.y() / s, o.x(), o.y()) * painter.worldTransform()
            area = painter.clipBoundingRect() if painter.hasClipping() else None
            painter.beginNativePainting()
            try:
                gpu._blit(tex.textureId(), tex.width(), tex.height(), m, 1.0, area)
            finally:
                painter.endNativePainting()
            return True
        except Exception as e:
            print(f"👁 wet view on the card off: {e!r}")
            return False

    def _wet_for(self, image, to_screen, buffer):
        """_wet_weights for *image* - a view the size of the stroke's
        *buffer*, or a scaled copy of it."""
        if image is None or buffer is None or buffer.width() <= 0:
            return None
        k = image.width() / buffer.width()
        tf = to_screen * QTransform.fromScale(k, k) if abs(k - 1.0) > 1e-6 else to_screen
        return self._wet_weights(tf, image.width(), image.height())

    def _gpu_wet_start(self, model, texture, source, image):
        """🖌 Wet on the card: the hairs of the stroke laid there (GpuBristleStroke)
        pick up paint there - what is under them kept on the card (never read
        back), drying and the paint the stroke pushes read by its shader
        (gpu_flat.WetCarry). False: not on the card - the CPU's way."""
        gflat = self.__dict__.get('_gpu_flat')
        if (gflat is None or getattr(gflat, 'model', None) is not model or not hasattr(gflat, 'wet_start')
                or self.__dict__.get('_gpu_wet_failed')):
            return False
        self._wet_under_free()
        size = image.size()
        under = self._gpu_sample(source or self.brush_settings.get('sample', 'below'), size=size, as_texture=True)
        if under is None:
            return False
        try:
            if under != 'blank':
                self._wet_under_fbo = under
            gflat.wet_start(texture, None if under == 'blank' else under.texture(),
                            (size.width(), size.height()), self._wet_card_spec(source),
                            push=self._wet_push_now)
            return True
        except Exception as e:
            import traceback
            print(f"🖌 wet hairs on the card failed, the CPU's way: {e!r}\n{traceback.format_exc()}")
            self._gpu_wet_failed = True
            self._wet_under_free()
            model.gpu_wet = False
            gflat.wet = None
            return False

    def _wet_under_free(self):
        """The canvas a wet stroke picked up from on the card, let go."""
        fbo = self.__dict__.pop('_wet_under_fbo', None)
        gpu = self.__dict__.get('_gpu_canvas')
        if fbo is not None and gpu is not None:
            try:
                gpu.free_grab(fbo)
            except Exception:
                pass

    def _wet_card_spec(self, source):
        """💧 How wet the paint under a stroke is, for the card (WetCarry.start):
        None all wet, 'dry', or the drying clocks themselves - when each place
        was laid - which its shader turns into wetness (_wet_grid's sums, per
        texel there; sent up again only when a stroke has set them since)."""
        if self.paint_dry_s <= 0 or self.wet_canvas:
            return None
        import numpy as np
        st = self._wet_state()
        source = source or self.brush_settings.get('sample', 'below')
        if source == 'layer':
            wanted = [self.active_layer]
        elif source == 'below' and self.active_layer in self.layers:
            wanted = self.layers[:self.layers.index(self.active_layer) + 1]
        else:
            wanted = list(self.layers)
        have = [l for l in wanted if id(l) in st['maps']]
        if not have or st['size'] is None:
            return None if st['floor'] is None else 'dry'
        spec = {'key': (id(st), st.get('ver', 0), tuple(id(l) for l in have)),
                'scale': st['size'][2], 'T': float(self.paint_dry_s),
                'now': time.monotonic() - st['t0'], 'floor': st['floor']}
        if all(isinstance(st['maps'][id(l)], str) for l in have):
            # 🎮 all on the card (gpu_clocks): the largest made there, its texture
            # given as it is - nothing summed or sent up here
            from random_image_viewer.drawing import gpu_clocks
            clocks = gpu_clocks._shared
            try:
                tex = clocks.combined([id(l) for l in have]) if clocks is not None else None
            except Exception as e:
                gpu_clocks.failed(e)
                tex = None
            if tex is not None:
                spec['tex'] = tex
                return spec
        spec['clock'] = self._wet_clock_max(have)
        if spec['clock'] is None:
            return None if st['floor'] is None else 'dry'
        return spec

    def _wet_push_now(self):
        """⛰ The paint the stroke has pushed so far, for wet hairs to pick up:
        (texture id, its size, picture -> its px), or None."""
        st = self.__dict__.get('_plough_run')
        gpu = self.__dict__.get('_gpu_canvas')
        if st is None or gpu is None or st.get('trail') is not getattr(self, '_stamp_trail', None):
            return None
        tex = gpu.plough_colour_texture()
        return (tex, st['size'], st['tv']) if tex else None

    def _hair_read(self, stroke):
        """🖌 A wet stroke's hair colours, kept on the card at its pen-up, read
        back into its stamps (as BristleStroke.stamped) - once, when memory
        wants them, never at the pen-up."""
        kept = getattr(stroke, 'wet_card', None)
        stroke.wet_card = None
        if kept is None:
            return
        from PySide6.QtGui import QOpenGLContext
        was = QOpenGLContext.currentContext()
        surface = was.surface() if was is not None else None
        try:
            from random_image_viewer.drawing.gpu_flat import read_carried
            colours = read_carried(kept)
            kept['fbo'] = None
            stamps = list(stroke.stamps or [])
            where = kept['map']
            if len(where) != len(stamps):
                return
            start = tuple(int(c) for c in kept['start'])
            per = brushes.BristleStroke.PER_HAIR
            out = []
            for s, g in zip(stamps, where):
                cols = start if g < 0 else tuple(int(c) for c in colours[g].tolist())
                out.append(tuple(s[:5]) + ((per,) + cols,) + tuple(s[6:]))
            if isinstance(stroke.stamps, list):
                stroke.stamps[:] = out      # (the same list: undo knows the mark by what it holds)
            else:
                stroke.stamps = out
        except Exception as e:
            print(f"🖌 a wet stroke's colours not read back from the card: {e!r}")
        finally:
            if was is not None and QOpenGLContext.currentContext() is not was:
                was.makeCurrent(surface)        # (whoever was drawing goes on as it was)

    def _hair_read_all(self):
        pending, self._hair_unread = self.__dict__.get('_hair_unread') or [], []
        for stroke in pending:
            self._hair_read(stroke)

    def _sample_image(self, source=None, size=None):
        """_sample_view as a QImage (premultiplied ARGB32, the screen's real
        pixels where the graphics card gave it), or None. What the brushes
        take: from the card it is an image already - made a QPixmap, given
        its pixel ratio (a copy), turned back into an image and converted
        again, the same 7.7 million pixels were gone over four more times,
        ~6 ms of every such pen-down."""
        source = source or self.brush_settings.get('sample', 'below')
        # (*size*: as big as that - the stroke buffer's: the card scales it before it is read)
        shown = self._gpu_sample(source, image=True, size=size)
        if shown is None:
            pm = self._sample_view(source)
            if pm is None or pm.isNull():
                return None
            shown = pm.toImage().convertToFormat(QImage.Format_ARGB32_Premultiplied)
        if size is not None and shown.size() != size:
            shown = shown.scaled(size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        return shown

    def _gpu_sample(self, source, image=False, size=None, as_texture=False):
        """_sample_view from the GPU canvas while it is the display: the scene
        it shows, without the layers above this one ('below'), or this layer
        alone on nothing ('layer'), or all of it ('all') - drawn off screen
        there and read back once (GpuView.grab_items). A QPixmap in the
        screen's real pixels (its devicePixelRatio set), or None: not the
        display now, or it could not."""
        gpu = self.__dict__.get('_gpu_canvas')
        if (gpu is None or not self.__dict__.get('_gpu_display') or not getattr(gpu, 'active', False)
                or getattr(gpu, 'failed', False) or not hasattr(gpu, 'grab_items')):
            return None
        try:
            def canvas_key(layer):
                own_image = (layer.raster or {}).get('image') if (layer.raster or {}).get('canvas') else None
                return own_image.cacheKey() if own_image is not None else None

            index = self.layers.index(self.active_layer)
            if source == 'layer':
                own = canvas_key(self.active_layer)
                if own is None:
                    # (nothing on it yet: nothing to read)
                    if as_texture:
                        return 'blank'
                    w, h = gpu._device_size(gpu.width(), gpu.height(), gpu.devicePixelRatioF())
                    if size is not None and image:
                        w, h = size.width(), size.height()
                    blank = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
                    blank.fill(0)
                    if image:
                        return blank
                    pm = QPixmap.fromImage(blank)
                    pm.setDevicePixelRatio(gpu.devicePixelRatioF())
                    return pm
                keep = lambda item: item[0] is not None and not hasattr(item[0], 'toImage') \
                    and item[0].cacheKey() == own
                grabbed = gpu.grab_items(keep, clear=True, size=size, as_texture=as_texture)
            else:
                above = set()
                if source == 'below':
                    for layer in self.layers[index + 1:]:
                        key = canvas_key(layer)
                        if key is None and layer.visible and layer.has_content():
                            return None         # (a layer above with no image of its own to tell it by)
                        above.add(key)

                def keep(item):
                    pic, _tf, _op, _mode, fill = item
                    if pic is None:
                        # (the effects pass stays - what is under the brush is what is shown;
                        # the stroke being drawn is not there yet)
                        return not (isinstance(fill, dict) and 'draw' in fill)
                    return hasattr(pic, 'toImage') or pic.cacheKey() not in above
                grabbed = gpu.grab_items(keep, size=size, as_texture=as_texture)
            if grabbed is None:
                return None
            if image or as_texture:
                return grabbed
            pm = QPixmap.fromImage(grabbed)
            pm.setDevicePixelRatio(gpu.devicePixelRatioF())
            return pm
        except Exception as e:
            print(f"🎮 reading under the brush from the canvas failed, the plain way: {e!r}")
            return None

    def _sample_view(self, source=None):
        """What Blend and Smudge read from, by the brush's Sample setting (or
        *source*): the screen as it is ('all'), or the view made again from
        the picture - with its effects - and only this layer and the ones
        under it ('below'), or this layer alone on nothing ('layer'). Made
        once, when the stroke starts."""
        source = source or self.brush_settings.get('sample', 'below')
        # 🎮 MUST: read from the graphics card while it is the display (see _gpu_sample)
        shown = self._gpu_sample(source)
        if shown is not None:
            return shown
        # (the screen's own frame made only where it is what is read: made
        # for nothing, it cost a whole CPU frame - and a new picture for the
        # GPU canvas to take up, ~25 ms at every wet hair brush's pen-down)
        label_pm = self.image_label.pixmap()
        if (source == 'all' or label_pm is None or label_pm.isNull() or not self.current_image
                or getattr(self, 'original_pixmap', None) is None):
            return self._view_pixmap()
        try:
            index = self.layers.index(self.active_layer)
            wanted = self.layers[:index + 1] if source == 'below' else [self.active_layer]
            allowed = {id(layer) for layer in wanted}
            if source == 'below':
                allowed.add(id(self._under_sheet))     # the canvas under the picture is below too
            size = self.image_label.size()
            params = self._fx_view_params()
            if source == 'layer':
                view = QPixmap(size)
                view.fill(Qt.transparent)
            else:
                still = not (is_video_file(self.current_image) or is_animated_image(self.current_image))
                if (still and self._fx_layers_on()
                        and any(id(l) in allowed and l.effects and l.has_content() for l in self.layers)):
                    view = self._fx_under(self.current_image,
                                          allow=lambda layer: layer.effects and id(layer) in allowed)
                    if view is None:
                        return self._view_pixmap()
                    view = self._effect_chain_over_paint(view, self._fx_paint_signature() + "|sample")
                    allowed = {i for i in allowed
                               if not next((l for l in self.layers if id(l) == i),
                                           self._under_sheet).effects}
                elif self.image_visible:
                    view = self._scale_pixmap(self.original_pixmap, self.current_image)
                else:
                    view = QPixmap(size)
                    self._fill_canvas(view)
            painter = QPainter(view)
            self._paint_marks(painter, view.width(), view.height(), *params,
                              which=lambda layer: id(layer) in allowed)
            painter.end()
            return view
        except Exception as e:      # never let sampling stop the stroke
            print(f"_sample_view error: {e}")
            return self._view_pixmap()

    def _screen_sampler(self, to_screen, shown=None):
        """f(x, y, size) -> the colour under a stamp (picture coords) in
        *shown* (the screen by default), averaged over its middle; None where
        it is (nearly) see-through - an empty spot of a layer sampled on its
        own has no colour to give."""
        import numpy as np
        if shown is None:
            shown = self._view_pixmap()
        if shown is None or shown.isNull():
            return None
        image = shown.toImage().convertToFormat(QImage.Format_ARGB32_Premultiplied)
        w, h = image.width(), image.height()
        pixels = np.frombuffer(image.constBits(), np.uint8).reshape(h, image.bytesPerLine())
        pixels = pixels[:, :w * 4].reshape(h, w, 4)
        scale = math.sqrt(abs(to_screen.determinant()))
        t = to_screen
        # A summed-area table of the view (made once, as the stroke starts):
        # the average over any square is 4 lookups however big the brush -
        # averaged pixel by pixel, a big tip read ~15 000 pixels per stamp.
        try:
            import cv2
            sat = cv2.integral(np.ascontiguousarray(pixels), sdepth=cv2.CV_32S)     # ~ms, in C
        except Exception:
            sat = np.zeros((h + 1, w + 1, 4), np.int32)
            np.cumsum(np.cumsum(pixels, axis=0, dtype=np.int32), axis=1, dtype=np.int32, out=sat[1:, 1:])

        def box_mean(x0, x1, y0, y1):
            total = (sat[y1, x1].astype(np.int64) - sat[y0, x1] - sat[y1, x0] + sat[y0, x0])
            return total / np.maximum((x1 - x0) * (y1 - y0), 1)[..., None] if np.ndim(x0) else                 total / max(1, (x1 - x0) * (y1 - y0))

        def sample(x, y, size, _keep=image):
            sx = t.m11() * x + t.m21() * y + t.dx()
            sy = t.m12() * x + t.m22() * y + t.dy()
            r = max(1, int(size * scale * 0.2))
            x0, x1 = max(0, int(sx) - r), min(w, int(sx) + r + 1)
            y0, y1 = max(0, int(sy) - r), min(h, int(sy) + r + 1)
            if x0 >= x1 or y0 >= y1:
                return None
            b, g, r_, a = box_mean(x0, x1, y0, y1)
            if a < brushes.SAMPLE_MIN_ALPHA:
                return None
            k = 255.0 / a                           # premultiplied -> plain colour
            # With how much paint is there: sparse specks are a little of it
            # (see brushes.picked_up for why not just their coverage).
            return brushes.Sampled((min(255, round(r_ * k)) << 16) | (min(255, round(g * k)) << 8)
                                   | min(255, round(b * k)), brushes.picked_up(a / 255.0))

        def many(points, size):
            """sample() for many spots of one size at once (a stamp's streaks)."""
            xy = np.asarray(points, np.float64)
            sx = (t.m11() * xy[:, 0] + t.m21() * xy[:, 1] + t.dx()).astype(np.int64)
            sy = (t.m12() * xy[:, 0] + t.m22() * xy[:, 1] + t.dy()).astype(np.int64)
            r = max(1, int(size * scale * 0.2))
            x0, x1 = np.clip(sx - r, 0, w), np.clip(sx + r + 1, 0, w)
            y0, y1 = np.clip(sy - r, 0, h), np.clip(sy + r + 1, 0, h)
            count = np.maximum(x1 - x0, 0) * np.maximum(y1 - y0, 0)
            mean = box_mean(x0, np.maximum(x1, x0), y0, np.maximum(y1, y0))
            a = mean[:, 3]
            k = 255.0 / np.maximum(a, 1.0)
            rgb = np.minimum(255, np.round(mean[:, 2::-1] * k[:, None])).astype(np.int64)
            packed = ((rgb[:, 0] << 16) | (rgb[:, 1] << 8) | rgb[:, 2]).tolist()
            ok = ((a >= brushes.SAMPLE_MIN_ALPHA) & (count > 0)).tolist()
            share = [brushes.picked_up(x) for x in (a / 255.0).tolist()]
            return [brushes.Sampled(c, s) if good else None for c, s, good in zip(packed, share, ok)]

        sample.many = many
        return sample

    # -- 💦 the bleed of the stroke being drawn (gpu_wet.LiveHalo) ---------------

    def _wet_canvas_for(self, to_picture, x0, y0, bw, bh):
        """gpu_wet's canvas tuple (height map, key, tX, tY) for a halo region
        (layer px): region uv -> the canvas's tiles. None without a canvas."""
        if not self.canvas_weave:
            return None
        regions = self._weave_regions()
        if not regions:
            return None
        from random_image_viewer.drawing import weave
        rx, ry, rw, rh = regions[0]
        side = weave.tile_px(self.canvas_weave, max(rw, rh)) * self.canvas_weave_scale / 100.0
        b = to_picture
        tx = (b.m11() * bw / side, b.m21() * bh / side, (b.m11() * x0 + b.m21() * y0 + b.dx() - rx) / side)
        ty = (b.m12() * bw / side, b.m22() * bh / side, (b.m12() * x0 + b.m22() * y0 + b.dy() - ry) / side)
        return (weave.height_tile(self.canvas_weave, 1024), weave.cache_key(self.canvas_weave), tx, ty)

    def _live_halo_update(self, gflat):
        """The stroke's bleed into the wet canvas, as it is drawn: made on the
        card from the GPU stroke's own texture, drawn under it (see _gpu_overlay).
        Made at the pen-up alone, it popped in late - a blurred copy of the stroke."""
        if self._flow_wanted():
            return      # (Flow on: the paint's soft edge is the simulation's own, no blurred halo)
        if (not self._wet_applies() or self.__dict__.get('_live_halo_failed')
                or self._stamp_trail is None or self._stamp_trail.settings.get('mode') != 'paint'
                or self._brush_erasing() or getattr(gflat, 'overlay_fbo', None) is None
                or getattr(self, '_stamp_to_screen', None) is None):
            return
        try:
            halo = self.__dict__.get('_live_halo')
            if halo is None:
                from random_image_viewer.drawing.gpu_wet import LiveHalo
                ow, oh = gflat.overlay_size
                halo = self._live_halo = LiveHalo(ow, oh)
            water = self.wet_water / 100.0
            size_px = self.line_thickness * self.__dict__.get('_live_scale', 1.0)
            sigma = max(2.0, size_px * (0.35 + 1.1 * water))        # (as _wet_halo)
            pad = int(math.ceil(sigma * 3)) + 2
            to_picture, ok = self._stamp_to_screen.inverted()
            canvas_for = (lambda x0, y0, bw, bh: self._wet_canvas_for(to_picture, x0, y0, bw, bh)) if ok else (lambda *a: None)
            # young while the pen is down: the water has just begun to spread (it goes on
            # to its full reach after the pen-up, see _halo_settle_start - as wet paint does)
            box = halo.update(gflat.overlay_fbo, gflat.bounds(), pad, sigma * self._HALO_YOUNG,
                              water * (0.55 + 0.45 * self._HALO_YOUNG),
                              self.__dict__.get('_wet_seed') or 0.0, canvas_for)
            if box is not None:
                self._mark_live_dirty(box)
        except Exception as e:
            print(f"💦 live bleed off (the pen-up's stays): {e!r}")
            self._live_halo_failed = True
            self._live_halo_release()


    # -- 🌊 wet paint that goes on moving ------------------------------------
    #
    # Flow on (Real paint panel, with the wet canvas): a painting stroke laid
    # by the GPU brush is not burnt into its layer when the pen lifts. Its
    # paint and bleed go into a small simulation on the card (drawing/gpu_flow:
    # pigment afloat, pigment settled, water) that the canvas draws in the
    # stroke's place while it runs down the Tilt, spreads wet into wet and
    # dries. Dry - or at the next pen-down, an undo, a zoom - what it has
    # become is read back once and kept with the stroke (stroke.flow, an image
    # mark laid instead of its stamps), so the layer, undo and projects hold
    # the paint where it ran. It takes the bleed's place (_halo_settle_*).

    @property
    def wet_flow(self):
        v = self.__dict__.get('_wet_flow_on')
        if v is None:
            if self.__dict__.get('_settings') is None:
                return False
            raw = self._setting("wet_flow", False)
            v = self._wet_flow_on = raw in (True, 'true', 'True', '1', 1)
        return v

    @property
    def flow_tilt(self):
        v = self.__dict__.get('_flow_tilt')
        if v is None:
            try:
                v = int(float(self._setting("flow_tilt", 40) or 0))
            except (TypeError, ValueError):
                v = 40
            self._flow_tilt = v = max(0, min(100, v))
        return v

    @property
    def flow_angle(self):
        v = self.__dict__.get('_flow_angle')
        if v is None:
            try:
                v = int(float(self._setting("flow_angle", 90)))
            except (TypeError, ValueError):
                v = 90
            self._flow_angle = v = -1 if v < 0 else v % 360
        return v

    def _flow_centre(self):
        """Runs "from the centre" (flow_angle -1): the middle of the picture in
        the stroke overlay's px - the wet paint runs out from there every way.
        None with a direction set."""
        if self.flow_angle >= 0 or getattr(self, '_stamp_to_screen', None) is None:
            return None
        try:
            uw, uh = self._sheet_unrotated()
            p = self._stamp_to_screen.map(QPointF(uw / 2.0, uh / 2.0))
            return (p.x(), p.y())
        except Exception:
            return None

    def set_wet_flow(self, on):
        self._wet_flow_on = bool(on)
        self._settings.setValue("wet_flow", self._wet_flow_on)
        if on and not self.wet_canvas:
            self.set_wet_canvas(True)       # (it is the wet canvas's paint that flows)
        self.status.showMessage("🌊 Flow: wet paint goes on moving after the pen lifts - it runs down "
                                "the Tilt, spreads and dries (GPU brushes, on a Normal layer)" if on
                                else "🌊 Flow off: a stroke bleeds and stays", 5000)
        self._sync_real_paint()

    def set_flow_tilt(self, value):
        self._flow_tilt = max(0, min(100, int(value)))
        self._settings.setValue("flow_tilt", self._flow_tilt)
        self.status.showMessage(f"🌊 Tilt {self._flow_tilt} %" + (" - flat: the paint only spreads"
                                                                       if self._flow_tilt == 0 else ""), 2000)
        self._sync_real_paint()

    def set_flow_angle(self, value):
        self._flow_angle = -1 if int(value) < 0 else int(value) % 360
        if self._flow_angle < 0:
            self.status.showMessage("🌊 Runs from the centre: the wet paint runs out from the middle "
                                    "of the picture, every way", 4000)
        self._settings.setValue("flow_angle", self._flow_angle)
        self._sync_real_paint()

    def _flow_wanted(self):
        """Flow would take the stroke being drawn (see _flow_start)."""
        return bool(self._wet_applies() and not self._flow_failed and self.__dict__.get('_gpu_display'))

    def _wet_applies(self, texture=None):
        """The wet canvas works on a stroke of the brush in hand (or of
        *texture*): it is on, there is water in it (Water 0 %: a dry sheet),
        and the paint is one that water carries - not oil, charcoal, pencil
        or the knife, which stay where they are put."""
        if not self.wet_canvas or self.wet_water <= 0:
            return False
        path = self.brush_settings.get('texture', '') if texture is None else texture
        return not str(path or '').startswith(self._DRY_TIPS)

    def _flow_tilt_now(self):
        """How steep the sheet stands, 0..1: the Tilt with Flow on, flat without
        (the wet paint then only spreads into the wet paper)."""
        return self.flow_tilt / 100.0 if self.wet_flow else 0.0

    def _flow_view_key(self):
        """The view the flowing paint was laid in: another one (a zoom, a pan,
        a resize) and it is baked where it is."""
        label = self.image_label
        return (label.zoom_factor, int(label.pan_offset_x), int(label.pan_offset_y), label.width(),
                label.height(), self.rotation_angle, self.flipped_h, self.flipped_v)

    def _flow_start(self, stroke):
        """🌊 The stroke just drawn handed to the flow (see above). True when
        it flows; False: the bleed's own way (_halo_settle_start)."""
        if not self._wet_applies(getattr(stroke, 'texture', None)) or self._flow_failed:
            return False        # (the wet canvas's paint is the simulation's; Flow adds the tilt)
        last = self.__dict__.get('_last_gpu_overlay')
        layer = self.active_layer
        if (last is None or self.__dict__.get('_bb_under') is not None
                or getattr(self, '_stamp_to_screen', None) is None or not self.__dict__.get('_gpu_display')
                or self._live_with_effects()):
            return False
        to_picture, ok = self._stamp_to_screen.inverted()
        if not ok:
            return False
        try:
            from random_image_viewer.drawing.gpu_flow import WetFlow
            fbo, _bounds, (ow, oh) = last
            # (no bleed halo under it: the water's own seeping makes the soft edge)
            sim = WetFlow(ow, oh, fbo.texture(), None, self.wet_water / 100.0, self._flow_tilt_now(),
                          self.flow_angle, seed=self.__dict__.get('_wet_seed') or 0.0,
                          size=self.line_thickness * abs(self._stamp_to_screen.determinant()) ** 0.5)
            sim.set_tilt(self._flow_tilt_now(), self.flow_angle, self._flow_centre())
        except Exception as e:
            print(f"🌊 flow off (the bleed as before): {e!r}")
            self._flow_failed = True
            return False
        self.__dict__.pop('_last_gpu_overlay', None)
        stroke.flow = {'pending': True}         # (not laid from its stamps meanwhile: see _paint_marks_loop)
        stroke.halo = None
        stroke.render = None
        self._flow = {'sim': sim, 'stroke': stroke, 'layer': layer, 'to_picture': to_picture,
                      'view': self._flow_view_key(),
                      'picture': self.current_image, 't': time.perf_counter(),
                      'opacity': layer.opacity / 100.0 if layer.visible else 0.0}
        timer = self.__dict__.get('_flow_timer')
        if timer is None:
            timer = self._flow_timer = QTimer(self)
            timer.setInterval(33)
            timer.timeout.connect(self._flow_tick)
        timer.start()
        return True

    # -- 💦 Water: a brush of clean water ------------------------------------
    #
    # The Water mode lays no paint. Its stroke is a mask (the tip, size, pressure
    # and Opacity as always): at the pen-up the paint already on the layer under
    # it comes loose - taken out of the layer (the stroke's `cut`) and handed to
    # the wet-paint flow (gpu_flow.WetFlow, lift_tex) with the water, where it
    # spreads, runs down the tilt and settles as it dries. Dry, it is kept with
    # the stroke as that flow's picture: cut out, then added back (_paint_snapshot).

    def _water_lift(self, layer, size):
        """The paint of *layer* alone as the canvas shows it now - no tooth, no
        light, at full strength - in the stroke buffer's px (*size*): drawn off
        screen on the card from the layer's own texture, and left there - a
        framebuffer (its texture GL's way up) to give back to the canvas's
        free_grab. Nothing is read back. None when it cannot."""
        gpu = self.__dict__.get('_gpu_canvas')
        own = (layer.raster or {}).get('image') if (layer.raster or {}).get('canvas') else None
        if (gpu is None or own is None or not getattr(gpu, 'active', False) or getattr(gpu, 'failed', False)
                or not hasattr(gpu, 'grab_items')):
            return None
        item = next((it for it in gpu._items if it[0] is not None and not hasattr(it[0], 'toImage')
                     and it[0].cacheKey() == own.cacheKey()), None)
        if item is None:
            return None
        image, transform, _opacity, _mode, fill = item
        note = ({k: v for k, v in fill.items() if k not in ('tooth', 'impasto')}
                if isinstance(fill, dict) else {'key': image.cacheKey(), 'rects': [], 'all': False, 'mip': False})
        saved = gpu._items
        gpu._items = [(image, transform, 1.0, None, note)]
        try:
            return gpu.grab_items(lambda _item: True, clear=True, size=size, as_texture=True)
        finally:
            gpu._items = saved

    def _water_start(self, stroke):
        """💦 A stroke of water just drawn (its mask: stroke.render): the paint
        under it goes into the flow. True when it took - then the stroke is kept
        (a cut now, its flowed paint when dry); False: nothing is to be kept."""
        last = self.__dict__.pop('_last_gpu_overlay', None)
        render = stroke.render
        layer = self.active_layer
        buffer = self.__dict__.get('_stroke_image')
        if (last is None or render is None or not self.__dict__.get('_gpu_display')
                or getattr(self, '_stamp_to_screen', None) is None or buffer is None or buffer.isNull()
                or self._flow_failed or self.__dict__.get('_flow') is not None):
            return False
        to_screen, mask, top_left = render
        to_picture, ok = to_screen.inverted()
        if not ok:
            return False
        src = None
        try:
            from random_image_viewer.drawing.gpu_flow import WetFlow
            from random_image_viewer.drawing import gpu_paint
            fbo, _bounds, (ow, oh) = last
            bw, bh = buffer.width(), buffer.height()
            lifted = self._water_lift(layer, QSize(bw, bh))
            if lifted is None:
                return False
            src = lifted
            g = gpu_paint.shared()
            g.current()
            wetness = max(0.05, min(1.0, float(self.brush_settings.get('mix', 60)) / 100.0))
            sim = WetFlow(bw, bh, fbo.texture(), None, wetness, self._flow_tilt_now(), self.flow_angle,
                          seed=self.__dict__.get('_wet_seed') or 0.0,
                          size=self.line_thickness * abs(self._stamp_to_screen.determinant()) ** 0.5,
                          lift_tex=src.texture(), src_scale=(bw / max(1, ow), bh / max(1, oh)),
                          lift_box=QRect(top_left.x(), top_left.y(), mask.width(), mask.height()),
                          lift_flip=True)
            sim.wait()          # (its first passes done before the layer's copy is let go)
            if sim.taken is None:
                sim.release()
                return False
            mask, taken_box = sim.taken             # (what it takes out of the layer: the flow's own count)
            top_left = taken_box.topLeft()
            sim.set_tilt(self._flow_tilt_now(), self.flow_angle, self._flow_centre())
        except Exception as e:
            import traceback
            print(f"💦 water could not start: {e!r}\n{traceback.format_exc()}")
            return False
        finally:
            if src is not None:
                self._gpu_canvas.free_grab(src)
        x, y, w, h = top_left.x(), top_left.y(), mask.width(), mask.height()
        corners = [to_picture.map(QPointF(px, py)) for px, py in ((x, y), (x + w, y), (x, y + h))]
        # (until it is dry the stroke is only what it took out: the card shows the rest running)
        stroke.flow = {'pending': True, 'lift': mask, 'lift_corners': [(c.x(), c.y()) for c in corners],
                       'lift_at': (x, y)}
        stroke.halo = None
        stroke.render = None
        self._flow = {'sim': sim, 'stroke': stroke, 'layer': layer, 'to_picture': to_picture,
                      'view': self._flow_view_key(), 'picture': self.current_image, 't': time.perf_counter(),
                      'opacity': layer.opacity / 100.0 if layer.visible else 0.0, 'water': True}
        timer = self.__dict__.get('_flow_timer')
        if timer is None:
            timer = self._flow_timer = QTimer(self)
            timer.setInterval(33)
            timer.timeout.connect(self._flow_tick)
        timer.start()
        return True

    def _flow_tick(self):
        s = self.__dict__.get('_flow')
        if s is None:
            self._flow_timer.stop()
            return
        if (s['view'] != self._flow_view_key() or s['picture'] != self.current_image
                or getattr(self, '_view_in_motion', False)):
            self._halo_settle_finish()          # the view moved on: baked where it is
            return
        now = time.perf_counter()
        dt, s['t'] = now - s['t'], now
        sim = s['sim']
        try:
            sim.set_tilt(self._flow_tilt_now(), self.flow_angle, self._flow_centre())   # (the dial works while it runs)
            sim.step(dt)
        except Exception as e:
            print(f"🌊 flow step failed: {e!r}")
            self._flow_failed = True
            self._halo_settle_finish()
            return
        gpu = self.__dict__.get('_gpu_canvas')
        if gpu is not None and gpu.active:
            gpu._full = True
            gpu.update()
        if sim.done:
            self._halo_settle_finish()

    # -- a flowing stroke is not laid in memory until it is dry -------------------
    #
    # Its paint runs on the card (WetFlow) for a second or two after the pen-up and
    # is kept with the stroke only then (_flow_finish_now). Until then memory has
    # nothing of it to lay - but it was laid all the same at the pen-up: the paint
    # the brush pushed on an impasto layer (its plough) was read back from the card
    # and painted into the layer's image and thickness map on the CPU, ~20 ms of
    # every pen-up on a wet canvas. Now the stroke is held back: the layer's image
    # stays at the strokes before it, and what it pushed is laid into the layer's
    # textures on the card (lay_on_card, no_stroke) so it does not vanish meanwhile.
    # When the flow is baked those pieces are sent up again from memory - which by
    # then has laid the stroke whole, as ever.

    def _flow_held(self, mark):
        """*mark* is a stroke still flowing that memory does not lay yet."""
        if isinstance(mark, dict):
            return False
        flow = getattr(mark, 'flow', None)
        return bool(flow) and bool(flow.get('pending')) and flow.get('held') is not None

    def _flow_hold(self, layer, stroke):
        """The stroke just handed to the flow held back from memory (see above).
        True when it is; False: laid at once, the way it was."""
        flow = getattr(stroke, 'flow', None)
        if (not flow or not flow.get('pending') or flow.get('lift') is not None
                or os.environ.get('OVA_NO_FLOW_HOLD')):
            return False        # (💦 water took paint out of the layer: memory lays that cut now)
        try:
            held = self._flow_hold_plough(layer, stroke)
        except Exception as e:
            import traceback
            print(f"🌊 a flowing stroke not held back (laid at once): {e!r}\n{traceback.format_exc()}")
            held = None
        if held is None:
            return False
        flow['held'] = held
        return True

    def _flow_hold_plough(self, layer, stroke):
        """The paint *stroke* pushed laid into *layer*'s textures on the card:
        [(the texture's image serial, the piece changed), ...] - empty when it
        pushed none; None when it cannot be (then memory lays it, as before)."""
        closed = self.__dict__.get('_plough_closed') if getattr(layer, 'impasto', None) else None
        if closed is None:
            return []
        gpu = self.__dict__.get('_gpu_canvas')
        if (gpu is None or not self.__dict__.get('_gpu_display') or not getattr(gpu, 'active', False)
                or getattr(gpu, 'failed', False) or getattr(gpu, '_lay_failed', False)
                or not hasattr(gpu, 'lay_on_card') or self._sel_hidden
                or self.rotation_angle or self.flipped_h or self.flipped_v
                or getattr(layer, 'card_ahead', None)):
            return None
        kept = layer.raster if (layer.raster or {}).get('canvas') else None
        hm = getattr(layer, 'height_map', None)
        marks = [(k, m) for k, m in self._ordered_marks(layer) if not self._is_guide(k, m)]
        if (kept is None or not isinstance(kept.get('key'), tuple) or not marks or marks[-1][1] is not stroke
                or kept['count'] != len(marks) - 1
                or hm is None or hm.get('packed') is None or hm['count'] != kept['count']
                or hm['key'] != kept['key'] or hm['canvas'] != (kept['image'].cacheKey() >> 32)):
            return None
        notes = (self.__dict__.get('_canvas_notes') or {}).get('canvas') or {}
        image, packed = kept['image'], hm['packed']
        note, hnote = notes.get(image.cacheKey() >> 32), notes.get(packed.cacheKey() >> 32)
        if note is None or hnote is None:
            return None
        out = []
        b = closed['box']
        if closed.get('ctex') is not None:
            # (its colour: the map's box in the image's px, as _card_lay has it)
            sx, sy = image.width() / max(1, packed.width()), image.height() / max(1, packed.height())
            box = QRect(int(b.x() * sx) - 2, int(b.y() * sy) - 2,
                        int(math.ceil(b.width() * sx)) + 4, int(math.ceil(b.height() * sy)) + 4)
            laid = gpu.lay_on_card(image, note, closed['ctex'], (1, 1),
                                   QTransform.fromTranslate(box.x(), box.y()), plough=(closed['ctex'], box),
                                   no_stroke=True)
            if laid is None:
                return None
            out.append((image.cacheKey() >> 32, QRect(laid)))
        hbox = gpu.lay_on_card(packed, hnote, closed['tex'], (1, 1), QTransform.fromTranslate(b.x(), b.y()),
                               plough=(closed['tex'], QRect(b)), relief=(0.0, 0.0, 0.0), no_stroke=True)
        if hbox is None:
            # (the colour is there already: sent up again from memory, which lays it all now)
            for serial, rect in out:
                entry = notes.get(serial)
                if entry is not None:
                    entry['rects'] = list(entry.get('rects') or []) + [QRect(rect)]
            return None
        out.append((packed.cacheKey() >> 32, QRect(hbox)))
        return out

    def _flow_release(self, stroke):
        """*stroke* is no longer held back: the pieces of the card's textures its
        pushed paint was laid into go up again from memory."""
        flow = getattr(stroke, 'flow', None)
        held = flow.pop('held', None) if flow else None
        if not held:
            return
        notes = (self.__dict__.get('_canvas_notes') or {}).get('canvas') or {}
        for serial, rect in held:
            entry = notes.get(serial)
            if entry is not None:
                entry['rects'] = list(entry.get('rects') or []) + [QRect(rect)]

    def _flow_finish_now(self):
        """The flowing paint baked: read back once and kept with its stroke."""
        s = self.__dict__.pop('_flow', None)
        timer = self.__dict__.get('_flow_timer')
        if timer is not None:
            timer.stop()
        if s is None:
            return
        stroke, sim = s['stroke'], s['sim']
        self._flow_release(stroke)
        flow = None
        try:
            image, box = sim.read()
            if image is not None:
                b = s['to_picture']
                corners = [b.map(QPointF(x, y)) for x, y in ((box.x(), box.y()), (box.x() + box.width(), box.y()),
                                                              (box.x(), box.y() + box.height()))]
                flow = {'image': image, 'corners': [(c.x(), c.y()) for c in corners]}
                if s.get('water'):
                    # 💦 ... and what the water took out of the layer first
                    was = getattr(stroke, 'flow', None) or {}
                    flow['lift'], flow['lift_corners'] = was.get('lift'), was.get('lift_corners')
                    # The paint where it ran to, in two: what lies where the layer's was taken
                    # out - added back there (the mask is in it already) - and what ran out
                    # past that, laid over. All of it laid over, the line the paint was
                    # lifted along showed as a pale hair at any zoom but the stroke's own:
                    # resampled, the layer is half taken out there and the half laid back
                    # over it hides some of what was left (as a push that replaces, see
                    # _paint_snapshot's *cut*).
                    mask, at = was.get('lift'), was.get('lift_at')
                    if mask is not None and at is not None:
                        whole = QImage(image.size(), QImage.Format_ARGB32_Premultiplied)
                        whole.fill(Qt.transparent)
                        qp = QPainter(whole)
                        qp.drawImage(at[0] - box.x(), at[1] - box.y(), mask)
                        qp.end()
                        # (16 bits a channel when the flow's picture is: kept so)
                        keep = (QImage.Format_RGBA64_Premultiplied
                                if image.format() == QImage.Format_RGBA64_Premultiplied
                                else QImage.Format_ARGB32_Premultiplied)
                        inside = image.convertToFormat(keep)
                        qp = QPainter(inside)
                        qp.setCompositionMode(QPainter.CompositionMode_DestinationIn)
                        qp.drawImage(0, 0, whole)
                        qp.end()
                        spill = image.convertToFormat(keep)
                        qp = QPainter(spill)
                        qp.setCompositionMode(QPainter.CompositionMode_DestinationOut)
                        qp.drawImage(0, 0, whole)
                        qp.end()
                        flow['image'], flow['inside'] = spill, inside
        except Exception as e:
            print(f"🌊 the flowed paint could not be read (the stroke as drawn): {e!r}")
            if s.get('water'):
                flow = {'pending': True}    # (💦 water never lays its mask as paint: then it did nothing)
        finally:
            try:
                sim.release()
            except Exception:
                pass
        layer = next((L for L in self.layers if any(m is stroke for _k, m in self._ordered_marks(L))), None)
        if layer is None:
            stroke.flow = flow          # (its painting is not the one shown: kept for when it is laid)
            return
        marks = layer.marks['drawn_free_strokes']
        if marks and marks[-1] is stroke and self.current_image and sum(1 for _ in self._ordered_marks(layer)) > 1:
            # the layer steps back one mark through its kept patches, the stroke
            # comes back with its flowed paint and is laid at the next redraw
            marks.pop()
            try:
                self._layer_canvas(layer, list(self._ordered_marks(layer)))
            except Exception as ex:
                print(f"🌊 the layer's step back failed, laid again whole: {ex!r}")
                layer.raster = None
                layer.canvas_patches = []
                layer.height_map = None
            self._redo_forget(stroke)
            stroke.flow = flow
            marks.append(stroke)
        else:
            stroke.flow = flow
            layer.raster = None
            layer.canvas_patches = []
            layer.height_map = None
            self._invalidate_line_caches()
        self._layer_redraw_timer.start()

    def _halo_settle_start(self, stroke, size_px):
        """💦 After the pen-up the water goes on working: the stroke's bleed on the
        card (the live halo, from the finished GPU stroke's texture) spreads from
        its young reach to the full one over _HALO_SETTLE_S, then the stroke
        bakes its halo (_halo_settle_finish). As Rebelle's wet paint: it moves
        after you lift the pen, it does not pop in. True when it settles so
        (a GPU stroke on the GPU canvas, not a brush blend); else bake now."""
        if self._flow_start(stroke):
            return True         # 🌊 it flows instead (and is baked when dry)
        if self._flow_wanted():
            # (it could not this time - a brush blend, effects over it: then it
            # lies as drawn. Never the wide blurred bleed in its place.)
            self.__dict__.pop('_last_gpu_overlay', None)
            return True
        halo = self.__dict__.get('_live_halo')
        last = self.__dict__.pop('_last_gpu_overlay', None)
        if (halo is None or halo.box is None or last is None or self.__dict__.get('_bb_under') is not None
                or getattr(self, '_stamp_to_screen', None) is None):
            return False
        to_picture, ok = self._stamp_to_screen.inverted()
        if not ok:
            return False
        water = self.wet_water / 100.0
        sigma = max(2.0, size_px * (0.35 + 1.1 * water))
        self._halo_settle = {'stroke': stroke, 'size': size_px, 'fbo': last[0], 'bounds': last[1],
                             'render': stroke.render,       # (the stroke may drop its render once laid)
                             'sigma': sigma, 'pad': int(math.ceil(sigma * 3)) + 2, 'water': water,
                             'seed': self.__dict__.get('_wet_seed') or 0.0, 'to_picture': to_picture,
                             'opacity': self.active_layer.opacity / 100.0 if self.active_layer.visible else 0.0,
                             'blend': getattr(self.active_layer, 'blend', 'Normal'), 't0': time.perf_counter()}
        timer = self.__dict__.get('_halo_timer')
        if timer is None:
            timer = self._halo_timer = QTimer(self)
            timer.setInterval(66)           # (15 a second: a slow spread needs no more; each tick redraws the canvas)
            timer.timeout.connect(self._halo_settle_tick)
        timer.start()
        return True

    def _halo_settle_tick(self):
        s = self.__dict__.get('_halo_settle')
        halo = self.__dict__.get('_live_halo')
        if s is None or halo is None:
            self._halo_timer.stop()
            return
        e = min(1.0, (time.perf_counter() - s['t0']) / self._HALO_SETTLE_S)
        ease = 1.0 - (1.0 - e) ** 2
        young = self._HALO_YOUNG
        k = young + (1.0 - young) * ease
        try:
            halo.update(s['fbo'], s['bounds'], s['pad'], s['sigma'] * k, s['water'] * (0.55 + 0.45 * k),
                        s['seed'], lambda x0, y0, bw, bh: self._wet_canvas_for(s['to_picture'], x0, y0, bw, bh))
        except Exception as ex:
            print(f"💦 settling bleed off: {ex!r}")
            e = 1.0
        gpu = self.__dict__.get('_gpu_canvas')
        if gpu is not None and gpu.active:
            gpu._full = True
            gpu.update()
        if e >= 1.0:
            self._halo_settle_finish()

    def _halo_settle_finish(self):
        """The settling bleed baked: the stroke's halo made (the full reach) and
        the stroke laid again with it - it is the layer's last mark, so taking it
        off and putting it back goes through the layer's kept patches, not the
        whole layer again."""
        if self.__dict__.get('_flow') is not None:
            try:
                self._flow_finish_now()         # 🌊 the flowing paint, baked where it is
            except Exception as ex:
                import traceback
                print(f"🌊 flow finish failed: {ex!r}\n{traceback.format_exc()}")
                self.__dict__.pop('_flow', None)
        try:
            self._halo_settle_finish_now()
        except Exception as ex:
            import traceback
            print(f"💦 settle finish failed: {ex!r}\n{traceback.format_exc()}")
            self.__dict__.pop('_halo_settle', None)
            self._live_halo_release()

    def _halo_settle_finish_now(self):
        s = self.__dict__.pop('_halo_settle', None)
        timer = self.__dict__.get('_halo_timer')
        if timer is not None:
            timer.stop()
        if s is None:
            return
        self._live_halo_release()
        stroke = s['stroke']
        render = stroke.render if stroke.render is not None else s.get('render')
        try:
            halo = self._wet_halo(render, s['size']) if render is not None else None
        except Exception as ex:
            print(f"💦 bleed at the settle's end failed: {ex!r}")
            halo = None
        if halo is None:
            print("💦 the settled bleed came back empty (no render to bleed from)")
            return
        marks = self.drawn_free_strokes
        layer = next((L for L in self.layers if any(m is stroke for _k, m in self._ordered_marks(L))),
                     self.active_layer)
        if marks and marks[-1] is stroke and self.current_image and sum(1 for _ in self._ordered_marks(layer)) <= 1:
            # the layer's only mark: its kept canvas dropped (one mark laid again is cheap -
            # and an emptied list leaves the kept count as it was, so the step-back below
            # would see nothing new when it is put back)
            stroke.halo = halo
            layer.raster = None
            layer.canvas_patches = []
            layer.height_map = None
        elif marks and marks[-1] is stroke and self.current_image:
            # the layer steps back one mark through its kept patches (no display: ~5 ms), the
            # stroke gets its halo and is laid again at the next redraw - one, debounced. Two
            # whole displays here, at every pen-down after a stroke, were a hitch each time.
            marks.pop()
            try:
                self._layer_canvas(layer, list(self._ordered_marks(layer)))
            except Exception as ex:
                print(f"💦 the layer's step back failed, laid again whole: {ex!r}")
                layer.raster = None
                layer.canvas_patches = []
                layer.height_map = None
            self._redo_forget(stroke)
            stroke.halo = halo
            marks.append(stroke)
        else:
            stroke.halo = halo
            self._invalidate_line_caches()
        self._layer_redraw_timer.start()

    def _live_halo_release(self):
        halo = self.__dict__.pop('_live_halo', None)
        if halo is not None:
            try:
                halo.release()
            except Exception:
                pass

    def _gl_live_shown(self, live):
        """🎮 The stroke being drawn works on the card (drag_gl) and the GPU
        canvas draws it from there (no effects over it while it is drawn)."""
        gpu = self.__dict__.get('_gpu_canvas')
        return (getattr(live, '_gl', None) is not None and self.__dict__.get('_gpu_display')
                and gpu is not None and gpu.active and not self._live_with_effects())
