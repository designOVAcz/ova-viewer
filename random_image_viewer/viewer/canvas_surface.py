"""The canvas's surface: weave, tooth, the wet canvas.

A part of the main window (RandomImageViewer inherits CanvasSurfaceMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import math
import os
import random
import time

from PySide6.QtWidgets import QFileDialog
from PySide6.QtGui import QPainter, QTransform, QImage, QPolygonF, QBrush
from PySide6.QtCore import Qt, QRect, QRectF, QPointF


class CanvasSurfaceMixin:
    # -- 🧵 canvas weave ---------------------------------------------------
    #
    # The canvas's own texture - fine linen, cotton canvas or coarse jute
    # (see drawing/weave.py) - lit from the top left and laid over the sheet
    # as light and shade, so it shows through the paint as a real canvas
    # does. Its threads are a set count across the sheet's long side (the
    # painting side in ◧ Studio), so it is the same canvas at any zoom; on
    # screen it is made at the screen's own pixels (crisp) and fades out
    # when the threads get too fine to show. It goes into what is saved
    # too (not into "painting only", which is on transparent).

    @property
    def canvas_weave(self):
        """The weave as it shows and works: none in Look (work_mode.py) - a picture
        being looked at is not laid over with a canvas at every repaint, its layers
        are not broken up on the threads. The one chosen stays (canvas_weave_set)
        and is back when Look is left."""
        if self.__dict__.get('_work_mode') == 'look':
            return ''
        return self.canvas_weave_set

    @property
    def canvas_weave_set(self):
        """The weave chosen (what the panel, the menu and a project say), in Look too."""
        v = self.__dict__.get('_canvas_weave')
        if v is None:
            if self.__dict__.get('_settings') is None:
                return ''
            from random_image_viewer.drawing import weave
            v = str(self._setting("canvas_weave", "") or "")
            self.canvas_roughness               # (the surface set with it)
            self._canvas_weave = v = weave.canon(v)      # (an old 'jute': the rough canvas)
        return v

    @property
    def canvas_weave_strength(self):
        v = self.__dict__.get('_canvas_weave_strength')
        if v is None:
            try:
                v = int(float(self._setting("canvas_weave_strength", 55) or 55))
            except (TypeError, ValueError):
                v = 55
            self._canvas_weave_strength = v = max(5, min(100, v))
        return v

    @property
    def canvas_weave_scale(self):
        """🧵 How big the canvas's threads are, % of the canvas kind's own (25..400)."""
        v = self.__dict__.get('_canvas_weave_scale')
        if v is None:
            try:
                v = int(float(self._setting("canvas_weave_scale", 100) or 100))
            except (TypeError, ValueError):
                v = 100
            self._canvas_weave_scale = v = max(25, min(400, v))
        return v

    @property
    def canvas_roughness(self):
        """The canvas's surface, soft .. rough (0..100, 50: as the canvas kind is - see
        weave.SURFACE, which this sets)."""
        v = self.__dict__.get('_canvas_roughness')
        if v is None:
            from random_image_viewer.drawing import weave
            try:
                v = int(float(self._setting("canvas_roughness", 50)))
            except (TypeError, ValueError):
                v = 50
            self._canvas_roughness = v = max(0, min(100, v))
            weave.set_surface(v)
        return v

    def set_canvas_roughness(self, value):
        from random_image_viewer.drawing import weave
        self._canvas_roughness = max(0, min(100, int(value)))
        self._settings.setValue("canvas_roughness", self._canvas_roughness)
        weave.set_surface(self._canvas_roughness)
        v = self._canvas_roughness
        word = "as the canvas is" if v == 50 else ("softer" if v < 50 else "rougher")
        self._weave_changed(f"🧵 Surface {v} %: {word}")

    def set_canvas_weave_scale(self, value):
        self._canvas_weave_scale = max(25, min(400, int(value)))
        self._settings.setValue("canvas_weave_scale", self._canvas_weave_scale)
        self._weave_changed(f"🧵 Canvas scale {self._canvas_weave_scale} %")

    # 💦 Wet canvas: water on the canvas - all paint stays wet (Smudge, Blend and
    # wet hairs move all of it), and a painting stroke bleeds into the wet
    # canvas when the pen lifts: a soft halo of its colour, further where the
    # canvas is low (the 🧵 weave's gaps), unevenly (blooms). Water: how far.
    @property
    def wet_canvas(self):
        v = self.__dict__.get('_wet_canvas_on')
        if v is None:
            if self.__dict__.get('_settings') is None:
                return False
            raw = self._setting("wet_canvas", False)
            v = self._wet_canvas_on = raw in (True, 'true', 'True', '1', 1)
        return v

    @property
    def wet_water(self):
        v = self.__dict__.get('_wet_water')
        if v is None:
            try:
                v = int(float(self._setting("wet_water", 50) or 50))
            except (TypeError, ValueError):
                v = 50
            self._wet_water = v = max(0, min(100, v))
        return v

    def set_wet_canvas(self, on):
        self._wet_canvas_on = bool(on)
        self._settings.setValue("wet_canvas", self._wet_canvas_on)
        if not on and self.wet_flow:
            # (Flow is the wet canvas's: left lit on a dry sheet it reads as water still in play)
            self._wet_flow_on = False
            self._settings.setValue("wet_flow", False)
        if not on:
            self._halo_settle_finish()      # what was still running is laid where it is
        self.status.showMessage("💦 Wet canvas: paint stays wet and bleeds into the canvas as you lift "
                                "the pen (Water: how far)" if on else "💦 The canvas is dry again", 4000)
        self._sync_real_paint()

    def set_wet_water(self, value):
        self._wet_water = max(0, min(100, int(value)))
        self._settings.setValue("wet_water", self._wet_water)
        self.status.showMessage(f"💦 Water {self._wet_water} %", 2000)
        self._sync_real_paint()

    def _wet_halo_gpu(self, src, to_screen, top_left, pad, sigma, water):
        """💦 _wet_halo on the graphics card (drawing/gpu_wet): the mark, or
        None when the card cannot (then the CPU does it)."""
        if self._wet_gpu_failed:
            return None
        try:
            import random as _random
            from random_image_viewer.drawing import gpu_wet, weave
            to_picture, ok = to_screen.inverted()
            if not ok:
                return None
            x0, y0 = top_left.x() - pad, top_left.y() - pad
            bw, bh = src.width() + 2 * pad, src.height() + 2 * pad
            canvas = None
            if self.canvas_weave:
                regions = self._weave_regions()
                if regions:
                    rx, ry, rw, rh = regions[0]
                    side = weave.tile_px(self.canvas_weave, max(rw, rh)) * self.canvas_weave_scale / 100.0
                    b = to_picture
                    # halo uv -> its px (x0 + u bw) -> picture -> canvas tiles
                    tx = (b.m11() * bw / side, b.m21() * bh / side,
                          (b.m11() * x0 + b.m21() * y0 + b.dx() - rx) / side)
                    ty = (b.m12() * bw / side, b.m22() * bh / side,
                          (b.m12() * x0 + b.m22() * y0 + b.dy() - ry) / side)
                    canvas = (weave.height_tile(self.canvas_weave, 1024), weave.cache_key(self.canvas_weave), tx, ty)
            seed = self.__dict__.get('_wet_seed')
            if seed is None:
                seed = _random.random() * 1000.0
            img = gpu_wet.halo(src, pad, sigma, water, seed, canvas)
            corners = [to_picture.map(QPointF(px, py)) for px, py in ((x0, y0), (x0 + bw, y0), (x0, y0 + bh))]
            return {'image': img, 'corners': [(c.x(), c.y()) for c in corners]}
        except Exception as e:
            print(f"💦 wet halo on the graphics card off (on the CPU): {e!r}")
            self._wet_gpu_failed = True
            return None

    def _wet_halo(self, render, size_px):
        """💦 A painting stroke bled into the wet canvas: from its *render*
        (view transform, image, top-left - see _finished_render), a halo of
        its colour round it, as {'image', 'corners'} in picture coordinates
        (drawn with it, see _paint_snapshot) - or None. *size_px*: the brush
        size in the render's pixels."""
        try:
            import cv2
            import numpy as np
            from random_image_viewer.drawing import weave
            to_screen, image, top_left = render
            water = self.wet_water / 100.0
            if water <= 0.0 or image is None or image.isNull():
                return None
            # how far it runs: a brush width and a half at full water (was 0.6 of it: "weak,
            # not like more water"); the GPU blurs a scaled-down copy, so a wide sigma is cheap
            sigma = max(2.0, size_px * (0.35 + 1.1 * water))
            pad = int(math.ceil(sigma * 3)) + 2
            src = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
            gpu = self._wet_halo_gpu(src, to_screen, top_left, pad, sigma, water)
            if gpu is not None:
                return gpu          # (🎮 on the card: the CPU below is the fallback)
            w, h = src.width(), src.height()
            a = np.frombuffer(src.constBits(), np.uint8, count=src.bytesPerLine() * h).reshape(
                h, src.bytesPerLine())[:, :w * 4].reshape(h, w, 4).astype(np.float32)
            big = np.zeros((h + 2 * pad, w + 2 * pad, 4), np.float32)
            big[pad:pad + h, pad:pad + w] = a
            blurred = cv2.GaussianBlur(big, (0, 0), sigma)
            own = big[..., 3:4] / 255.0
            # the colour as it spread (straight), and how far: the blurred
            # coverage lifted (a thin stroke's blur is faint - the water
            # carries its colour out all the same), outside the stroke only
            spread = blurred[..., 3:4] / 255.0
            colour = blurred[..., :3] / np.maximum(spread, 1e-4)
            k = np.power(np.clip(spread, 0.0, 1.0), 0.45) * (0.45 + 0.75 * water) * (1.0 - own)
            fade = np.clip((spread - 0.002) / 0.038, 0.0, 1.0)
            k = k * fade * fade * (3.0 - 2.0 * fade)      # (as gpu_wet's: no faint edge where it runs thin)

            def _sm(e0, e1, x):
                t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
                return t * t * (3.0 - 2.0 * t)
            rim = _sm(0.012, 0.06, spread) * (1.0 - _sm(0.06, 0.18, spread))     # 💦 pooled at the water's edge
            bh, bw = big.shape[:2]
            # blooms: the water spreads unevenly - a slow noise
            rng = np.random.default_rng()
            cells = rng.random((max(2, bh // 24), max(2, bw // 24))).astype(np.float32)
            bloom = cv2.resize(cells, (bw, bh), interpolation=cv2.INTER_CUBIC)
            k = k * (0.4 + 1.2 * bloom[..., None])
            k = k + rim * (0.25 + 0.5 * water) * (1.0 - own) * (0.6 + 0.8 * bloom[..., None])
            x0, y0 = top_left.x() - pad, top_left.y() - pad
            if self.canvas_weave:
                # further where the canvas is low: the water runs in its gaps
                regions = self._weave_regions()
                if regions:
                    rx, ry, rw, rh = regions[0]
                    side = weave.tile_px(self.canvas_weave, max(rw, rh)) * self.canvas_weave_scale / 100.0
                    hm = weave.heights_for(self.canvas_weave, side, (rx, ry), to_screen, (x0, y0, bw, bh))
                    if hm is not None:
                        k = k * (0.45 + 1.1 * (1.0 - hm.astype(np.float32) / 255.0))[..., None]
            alpha = np.clip(k, 0.0, 1.0)
            halo = np.empty_like(blurred)
            halo[..., :3] = np.clip(colour, 0, 255) * alpha               # premultiplied
            halo[..., 3:4] = alpha * 255.0
            out8 = np.ascontiguousarray(halo.astype(np.uint8))
            img = QImage(out8.data, bw, bh, bw * 4, QImage.Format_ARGB32_Premultiplied).copy()
            to_picture, ok = to_screen.inverted()
            if not ok:
                return None
            corners = [to_picture.map(QPointF(px, py)) for px, py in ((x0, y0), (x0 + bw, y0), (x0, y0 + bh))]
            return {'image': img, 'corners': [(c.x(), c.y()) for c in corners]}
        except Exception as e:
            print(f"💦 wet halo: {e!r}")
            return None

    def _weave_changed(self, message):
        timer = self.__dict__.get('_layer_redraw_timer')
        if timer is not None:
            timer.start()               # 🧵 the layers again: their tooth follows the weave
        self.image_label.update()
        gpu = self.__dict__.get('_gpu_canvas')
        if gpu is not None and gpu.active:
            gpu._full = True
            gpu.update()
        self.status.showMessage(message, 3000)
        self._sync_real_paint()

    def set_canvas_weave(self, kind):
        from random_image_viewer.drawing import weave
        kind = weave.canon(kind)
        if kind:
            try:
                weave._load(kind)       # (your own texture: read now, a bad one said now)
            except Exception as e:
                self.status.showMessage(f"🧵 Could not use that as a canvas: {e}", 5000)
                return
        self.canvas_roughness
        self._canvas_weave = kind
        self._settings.setValue("canvas_weave", kind)
        look = " (it shows when Look is left)" if kind and self.__dict__.get('_work_mode') == 'look' else ""
        self._weave_changed((f"🧵 Canvas: {weave.name(kind)}" if kind else "🧵 Canvas weave off") + look)

    def choose_canvas_texture(self):
        """📁 Your own canvas: a photo or scan of one, tiled (see weave._own_maps)."""
        from PySide6.QtWidgets import QFileDialog
        from random_image_viewer.drawing import weave
        path, _ = QFileDialog.getOpenFileName(self, "A photo of a canvas (it is tiled over the sheet)",
                                              self._setting("canvas_texture_dir", "") or "",
                                              "Pictures (*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff)")
        if path:
            self._settings.setValue("canvas_texture_dir", os.path.dirname(path))
            self.set_canvas_weave(weave.FILE + path)

    def set_canvas_weave_strength(self, value):
        self._canvas_weave_strength = max(5, min(100, int(value)))
        self._settings.setValue("canvas_weave_strength", self._canvas_weave_strength)
        self._weave_changed(f"🧵 Canvas weave strength {self._canvas_weave_strength} %")

    def _weave_regions(self):
        """The parts of the sheet the weave covers, as (x, y, w, h) in picture px."""
        uw, uh = self._sheet_unrotated()
        if getattr(self, 'studio_mode', False):
            part = self._export_parts().get('painting')
            if part is not None:
                return [(part.x(), part.y(), part.width(), part.height())]
        return [(0, 0, uw, uh)]

    # -- 🧵 tooth: thin paint breaks up on the threads (see weave.apply_tooth).
    # Done to each layer's paint as a whole, where impasto is: the layer's
    # picture-sized image (_canvas_tooth: the GPU canvas, _layer_image) and,
    # for a file, the layer laid at the file's size (_tooth_device). Kept per
    # layer until its paint or the weave changes. The stroke being drawn shows
    # without it; it settles into the threads when the pen lifts.

    @property
    def canvas_tooth(self):
        v = self.__dict__.get('_canvas_tooth_on')
        if v is None:
            if self.__dict__.get('_settings') is None:
                return True
            raw = self._setting("canvas_tooth", True)
            v = self._canvas_tooth_on = raw not in (False, 'false', 'False', '0', 0)
        return v

    def set_canvas_tooth(self, on):
        self._canvas_tooth_on = bool(on)
        self._settings.setValue("canvas_tooth", self._canvas_tooth_on)
        self._weave_changed("🧵 Thin paint catches on the threads" if on else
                            "🧵 Tooth off: thin paint lies evenly over the weave")

    def _tooth_on(self):
        return bool(self.canvas_weave and self.canvas_tooth and self.current_image)

    def _tooth_key(self):
        from random_image_viewer.drawing import weave
        return (weave.cache_key(self.canvas_weave), self.canvas_weave_strength, self.canvas_weave_scale,
                tuple(self._weave_regions()))

    def _tooth_device(self, image, to_device):
        """*image* (a layer's paint, premultiplied) with 🧵 tooth: a new image,
        or *image* itself when there is nothing to do. *to_device*: picture ->
        the image's pixels."""
        if not self._tooth_on() or image is None or image.isNull():
            return image
        try:
            import cv2
            import numpy as np
            from random_image_viewer.drawing import weave
            deep = image.format() == QImage.Format_RGBA64_Premultiplied        # (16 bits a channel: kept so)
            out = image if deep else image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
            if out.cacheKey() == image.cacheKey():
                out = out.copy()
            w, h, line = out.width(), out.height(), out.bytesPerLine()
            if deep:
                arr = np.frombuffer(out.bits(), np.uint16, count=line * h // 2).reshape(h, line // 2)[:, :w * 4]
                arr = arr.reshape(h, w, 4)
                px, py, pw, ph = cv2.boundingRect((arr[..., 3] > 0).astype(np.uint8))
            else:
                arr = np.frombuffer(out.bits(), np.uint8, count=line * h).reshape(h, line)[:, :w * 4]
                arr = arr.reshape(h, w, 4)
                px, py, pw, ph = cv2.boundingRect(np.ascontiguousarray(arr[..., 3]))   # where paint is
            if pw == 0 or ph == 0:
                return image
            paint = QRect(px, py, pw, ph)
            gain = weave.tooth_gain(self.canvas_weave_strength)
            for rx, ry, rw, rh in self._weave_regions():
                if rw <= 0 or rh <= 0:
                    continue
                box = to_device.mapRect(QRectF(rx, ry, rw, rh)).toAlignedRect().intersected(paint)
                if box.isEmpty():
                    continue
                side = weave.tile_px(self.canvas_weave, max(rw, rh)) * self.canvas_weave_scale / 100.0
                h8 = weave.heights_for(self.canvas_weave, side, (rx, ry), to_device,
                                       (box.x(), box.y(), box.width(), box.height()))
                if h8 is None:
                    continue
                part = arr[box.y():box.bottom() + 1, box.x():box.right() + 1]
                if deep:
                    weave.apply_tooth_deep(part, h8, gain)
                else:
                    weave.apply_tooth(part, h8, gain)
            return out
        except Exception as e:
            print(f"🧵 tooth: {e!r}")
            return image

    def _tooth_spec(self, canvas, rect, k):
        """🧵 The tooth for the GPU canvas's shader (GpuView._draw_toothed): a
        layer's image *canvas* (*rect* of the picture, *k* px per picture px)
        -> the canvas's height tiles, and the height map itself."""
        from random_image_viewer.drawing import weave
        kind = self.canvas_weave
        rx, ry, rw, rh = (self._weave_regions() or [(0, 0, 1, 1)])[0]
        side = weave.tile_px(kind, max(rw, rh)) * self.canvas_weave_scale / 100.0
        kept = self.__dict__.get('_tooth_height_image')
        key = weave.cache_key(kind)
        if kept is None or kept[0] != key:
            h8 = weave.height_tile(kind, 1024)
            n = h8.shape[0]
            img = QImage(h8.tobytes(), n, n, n, QImage.Format_Grayscale8).copy()
            kept = self._tooth_height_image = (key, img)
        span = max(1e-6, k * side)
        # image uv -> picture (rect.x + uv W / k) -> canvas tiles, as two affine rows
        return {'key': key, 'height': kept[1],
                'tX': (canvas.width() / span, 0.0, (rect.x() - rx) / side),
                'tY': (0.0, canvas.height() / span, (rect.y() - ry) / side),
                'limit': (rw / side, rh / side),
                'gain': weave.tooth_gain(self.canvas_weave_strength)}

    def _tooth_spec_stroke(self, w, h):
        """🧵 The tooth for the stroke being drawn (its GPU preview, *w* x *h* of
        the stroke buffer's px): uv -> buffer px -> picture (_stamp_to_screen
        undone) -> canvas tiles - so it shows on the threads as it is laid,
        not only once the pen lifts. None when it cannot."""
        to_screen = self.__dict__.get('_stamp_to_screen')
        if to_screen is None or not self._tooth_on():
            return None
        back, ok = to_screen.inverted()
        if not ok:
            return None
        from random_image_viewer.drawing import weave
        kind = self.canvas_weave
        rx, ry, rw, rh = (self._weave_regions() or [(0, 0, 1, 1)])[0]
        side = weave.tile_px(kind, max(rw, rh)) * self.canvas_weave_scale / 100.0
        base = self._tooth_spec(QImage(1, 1, QImage.Format_ARGB32_Premultiplied), QRectF(0, 0, 1, 1), 1.0)
        base['tX'] = (back.m11() * w / side, back.m21() * h / side, (back.dx() - rx) / side)
        base['tY'] = (back.m12() * w / side, back.m22() * h / side, (back.dy() - ry) / side)
        return base

    def _canvas_tooth(self, layer, image, rect, k):
        """_tooth_device for a layer's picture-sized image (*rect* of the
        picture, *k* px per picture px), kept per layer."""
        if not self._tooth_on():
            return image
        key = (image.cacheKey(), image.width(), image.height(), rect.x(), rect.y(), round(k, 5),
               self._tooth_key())
        kept = getattr(layer, '_tooth_kept', None)
        if kept is not None and kept[0] == key:
            return kept[1]
        to_canvas = QTransform.fromTranslate(-rect.x(), -rect.y()) * QTransform.fromScale(k, k)
        out = self._tooth_device(image, to_canvas)
        layer._tooth_kept = (key, out, image)       # (the source kept too: its cacheKey stays unique)
        return out

    def _lay_weave(self, painter, regions, to_device, k_device, logical=1.0):
        """Fill *regions* (picture px) with the weave on *painter*: *to_device*
        maps picture px to the painter's coordinates, *k_device* device px
        per picture px, *logical* painter units per device px."""
        from PySide6.QtGui import QBrush, QPolygonF
        from random_image_viewer.drawing import weave
        kind = self.canvas_weave
        for rx, ry, rw, rh in regions:
            if rw <= 0 or rh <= 0:
                continue
            scale = self.canvas_weave_scale / 100.0          # (🧵 Scale)
            shown = weave.thread_px(kind, max(rw, rh)) * scale * k_device
            amount = weave.fade(shown)
            if amount <= 0:
                continue
            side = weave.tile_px(kind, max(rw, rh)) * scale  # picture px a texture tile
            img = weave.tile(kind, side * k_device, self.canvas_weave_strength * amount)
            f = side / img.width()                          # picture px per tile px
            # (across the whole region: the screen's mapper gives whole pixels)
            o = QPointF(to_device(rx, ry))
            ex = (QPointF(to_device(rx + rw, ry)) - o) / rw
            ey = (QPointF(to_device(rx, ry + rh)) - o) / rh
            brush = QBrush(img)
            brush.setTransform(QTransform(ex.x() * f, ex.y() * f, ey.x() * f, ey.y() * f, o.x(), o.y()))
            poly = QPolygonF([to_device(x, y) for x, y in
                              ((rx, ry), (rx + rw, ry), (rx + rw, ry + rh), (rx, ry + rh))])
            painter.save()
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setPen(Qt.NoPen)
            painter.setBrush(brush)
            painter.drawPolygon(poly)
            painter.restore()

    def paint_canvas_weave(self, painter):
        """🧵 over the view (label coordinates)."""
        to_screen = self._fill_screen_mapper()
        if to_screen is None:
            return
        try:
            regions = self._weave_regions()
            dpr = float(self.image_label.devicePixelRatioF()) or 1.0
        except Exception:
            return
        uw, uh = self._sheet_unrotated()
        o = QPointF(to_screen(0, 0))
        ex, ey = (QPointF(to_screen(uw, 0)) - o) / max(1, uw), (QPointF(to_screen(0, uh)) - o) / max(1, uh)
        scale = math.sqrt(abs(ex.x() * ey.y() - ex.y() * ey.x()))
        self._lay_weave(painter, regions, to_screen, scale * dpr)

    def _export_weave(self, image, rect, k):
        """🧵 onto *image* (*rect* of the sheet at *k* times, see _render_sheet_part)."""
        if not (self.canvas_weave and self.current_image) or self._guides_off_for_video():
            return
        regions = [r for r in self._weave_regions()
                   if QRectF(*r).intersects(QRectF(rect))]
        if not regions:
            return
        p = QPainter(image)
        self._lay_weave(p, regions,
                        lambda x, y: QPointF((x - rect.x()) * k, (y - rect.y()) * k), k)
        p.end()

    def add_real_paint_menu(self, menu):
        """🎨 Real paint: 💧 drying and 🧵 canvas weave, in *menu* (the canvas's right-click menu)."""
        from random_image_viewer.drawing import weave
        sub = menu.addMenu("🧴 Real paint (drying, paint load, knife, mixing, weave)")
        dry = sub.addMenu("💧 Drying time")
        for secs, label in self.DRY_CHOICES:
            act = dry.addAction(label)
            act.setCheckable(True)
            act.setChecked(secs == self.paint_dry_s)
            act.triggered.connect(lambda _=False, v=secs: self.set_paint_dry_s(v))
        dry.setToolTip("Wet paint mixes and smears; dry paint stays put and new paint lies over it")
        dry.setToolTipsVisible(True)
        now = sub.addAction("🌬 Dry all paint now (then glaze over it)")
        now.setEnabled(self.paint_dry_s > 0)
        now.triggered.connect(self.dry_all_paint)
        view = sub.addAction("👁 Show wet paint (blue sheen)")
        view.setCheckable(True)
        view.setChecked(self.show_wet_paint_set)
        view.setEnabled(self.paint_dry_s > 0 or self.show_wet_paint_set)
        view.triggered.connect(self.set_show_wet_paint)
        sub.addSeparator()
        load = sub.addMenu("🎨 Paint load (the brush runs out)")
        for value, label in self.LOAD_CHOICES:
            act = load.addAction(label)
            act.setCheckable(True)
            act.setChecked(value == self.paint_load)
            act.triggered.connect(lambda _=False, v=value: self.set_paint_load(v))
        mixing = sub.addAction("🎨 Mixing palette… (mix colours like paint)")
        mixing.triggered.connect(lambda: self.toggle_mixing_palette(True))
        knife = sub.addAction("🔪 Palette knife: lay paint")
        knife.triggered.connect(lambda: self.take_palette_knife(False))
        scrape = sub.addAction("🔪 Palette knife: push / spread the paint (Push)")
        scrape.triggered.connect(lambda: self.take_palette_knife(True))
        sub.addSeparator()
        cloth = sub.addMenu("🧵 Canvas weave")
        off = cloth.addAction("Off")
        off.setCheckable(True)
        off.setChecked(not self.canvas_weave_set)
        off.triggered.connect(lambda: self.set_canvas_weave(''))
        for kind in weave.ORDER:
            act = cloth.addAction(weave.name(kind))
            act.setCheckable(True)
            act.setChecked(kind == self.canvas_weave_set)
            act.triggered.connect(lambda _=False, v=kind: self.set_canvas_weave(v))
        own = cloth.addAction("📁 Your own canvas texture…")
        own.setCheckable(True)
        own.setChecked(self.canvas_weave_set.startswith(weave.FILE))
        own.triggered.connect(lambda: self.choose_canvas_texture())
        cloth.addSeparator()
        for value, label in weave.STRENGTHS:
            act = cloth.addAction(f"Strength: {label}")
            act.setCheckable(True)
            act.setChecked(value == self.canvas_weave_strength)
            act.triggered.connect(lambda _=False, v=value: self.set_canvas_weave_strength(v))
        cloth.addSeparator()
        tooth = cloth.addAction("Thin paint catches on the threads (tooth)")
        tooth.setCheckable(True)
        tooth.setChecked(self.canvas_tooth)
        tooth.setEnabled(bool(self.canvas_weave_set))
        tooth.triggered.connect(self.set_canvas_tooth)
        return sub
