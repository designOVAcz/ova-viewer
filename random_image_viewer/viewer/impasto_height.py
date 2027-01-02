"""Impasto: how thick the paint stands (the height map), laid stroke by stroke.

A part of the main window (RandomImageViewer inherits ImpastoHeightMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import contextlib
import math
import time

from PySide6.QtWidgets import QApplication, QProgressBar
from PySide6.QtGui import QPainter, QColor, QTransform, QImage
from PySide6.QtCore import Qt, QSize, QRect, QRectF, QPointF, QEvent
from random_image_viewer.drawing import brushes, transform as mark_transform


class ImpastoHeightMixin:
    _TIP_BODY = 0.75        # a texture tip's paint against the oil brush's, at the same Body

    def _trail_body(self, trail):
        """How much paint the stroke of *trail* is laid with (1.0 = Body 100 %),
        the brushes made alike: a texture tip (a picture, the soft tip, charcoal
        ...) stood half again as thick as the oil brush with the same pen and
        Body, twice at its peaks - its stamps are solid where the oil brush's
        hairs are not, and they keep no pressure, so a light touch counted as a
        firm one. Here: _TIP_BODY of it, and thinner for a light touch as the
        bristles are (_HEIGHT_PRESS; not where Pressure: size already says so -
        _height_factor reads that). The bristle brushes, watercolour, the knife
        and the round pen: their Body as it is."""
        body = max(0.0, float(trail.settings.get('body', 100)) / 100.0)
        tex = trail.texture
        if (tex is None or getattr(tex, 'bristle_engine', False) or getattr(tex, 'watercolor', None)
                or getattr(tex, 'path', None) == brushes.KNIFE):
            return body
        body *= self._TIP_BODY
        by_size = bool(getattr(trail, '_pressure_on', False) and trail.settings.get('size_pressure'))
        if not by_size:
            body *= 1.0 - self._HEIGHT_PRESS * (1.0 - max(0.0, min(1.0, trail.pressed())))
        return body

    @staticmethod
    def _mark_body(mark):
        """⛰ How much paint *mark* was laid with (the brush's Body), 1.0 = 100 %:
        a stroke's own, or a baked stroke's (its 'relief')."""
        try:
            if isinstance(mark, dict):
                return max(0.0, float((mark.get('relief') or {}).get('body', 1.0)))
            return max(0.0, float(getattr(mark, 'body', 1.0) or 0.0))
        except (TypeError, ValueError):
            return 1.0

    # ⛰ Paint builds up where the brush passes again within one stroke, and is
    # heaped where it lifts (drawing/paint_amount.py): a small picture of the
    # passes, from the stroke's stamps alone, that every way the thickness is
    # laid multiplies in - the card at the pen-up (_card_lay), the card while
    # the stroke is drawn (_live_merge_impasto), and the two ways it is laid
    # again from memory (_lay_height_render, _lay_height_once).

    def _mark_amount(self, mark, stamps=None, live=None, heaps=True):
        """The paint amount field of a brush stroke (paint_amount.Amount.field:
        (8-bit array, x, y, cell, top)) or None: none to speak of, or not such
        a stroke. Kept by its list of stamps. *live*: the Amount kept while it
        was drawn - finished from there, so what was seen is what is laid."""
        from random_image_viewer.drawing import paint_amount
        # the heap where it lifted, by the brush's Heap. 🔪 a knife: a lip where it
        # lifted and, half that, where it set down (*heaps* False: its stamps carry
        # them already, _height_stamps). History uncovers the picture: no heap.
        if isinstance(mark, dict):
            relief = mark.get('relief') or {}
            if stamps is None:
                stamps = relief.get('stamps')
            much, knife, plain = float(relief.get('heap', 1.0)), relief.get('fill_tip') == brushes.KNIFE, False
            comb = float(relief.get('comb', 0.0) or 0.0)
        else:
            if stamps is None:
                stamps = getattr(mark, 'stamps', None)
            if getattr(mark, 'erase', False):
                return None
            much = float(getattr(mark, 'heap', 1.0) or 0.0)
            knife = getattr(mark, 'texture', '') == brushes.KNIFE
            plain = getattr(mark, 'history', None) is not None
            comb = float(getattr(mark, 'comb', 0.0) or 0.0)
        if knife or plain:
            comb = 0.0                  # (a blade leaves no furrows; History lays no paint)
        if not isinstance(stamps, list) or len(stamps) < 2:
            return None
        end = start = 0.0
        if heaps and not plain:
            end = much * (1.6 * self._KNIFE_LIP if knife else paint_amount.HEAP)
            start = 0.8 * self._KNIFE_LIP * much if knife else 0.0
        cache = self.__dict__.setdefault('_amount_cache', {})
        key = (id(stamps), round(end, 4), round(start, 4), round(comb, 3))
        got = cache.get(key)
        if got is not None and got[0] is stamps and got[1] == len(stamps):
            return got[2]
        field = None
        try:
            amount = live if live is not None else paint_amount.Amount(max(float(s[2]) for s in stamps))
            amount.add(stamps)
            field = amount.field(heap=end, start=start, comb=comb)
        except Exception as e:
            print(f"\u26F0 paint amount: {e!r}")
        while len(cache) > 64:
            cache.pop(next(iter(cache)))
        cache[key] = (stamps, len(stamps), field)
        return field

    @staticmethod
    def _amount_spec(field, back):
        """*field* for a shader: its picture and the two rows that take a point
        (through *back*: that point -> picture px) to the picture's uv."""
        import numpy as np
        u8, ox, oy, cell = field[:4]
        h, w = u8.shape
        sx, sy = 1.0 / (w * cell), 1.0 / (h * cell)
        spec = {'X': (back.m11() * sx, back.m21() * sx, (back.dx() - ox) * sx),
                'Y': (back.m12() * sy, back.m22() * sy, (back.dy() - oy) * sy)}
        if len(field) > 7 and field[7] > 0.0:
            # ⛰ Furrows: how far across the stroke each place lies, in green, and
            # which way "across" is, in blue (paint_amount.furrow_at); the caller
            # sets 'combW' (the brush's width in the map's texels)
            rgb = np.ascontiguousarray(np.dstack([u8, field[5], field[8]]))
            spec['image'] = QImage(rgb.data, w, h, w * 3, QImage.Format_RGB888).copy()
            spec['comb'], spec['size'] = float(field[7]), float(field[6])
            spec['hairs'] = field[9] if len(field) > 9 else None
        else:
            u8 = np.ascontiguousarray(u8)
            spec['image'] = QImage(u8.data, w, h, w, QImage.Format_Grayscale8).copy()
        return spec

    @staticmethod
    def _amount_mask(field, t, to_device, size):
        """For the CPU's ways of laying thickness: (a white premultiplied picture
        *size* big whose alpha is how high the paint stands at each place as a
        share of the most it stands, that most). *t*: the stroke's thickness
        where the brush passed once; *to_device*: picture px -> that picture."""
        import numpy as np
        from random_image_viewer.drawing import paint_amount
        u8, ox, oy, cell = field[:4]
        t = max(1e-4, min(1.0, float(t)))
        stands = 1.0 - (1.0 - t) ** (1.0 + u8.astype(np.float32) * ((paint_amount.TOP - 1.0) / 255.0))
        most = max(float(stands.max()), t)
        a8 = np.clip(np.rint(stands / most * 255.0), 0, 255).astype(np.uint8)
        px = np.ascontiguousarray(np.repeat(a8[:, :, None], 4, axis=2))
        small = QImage(px.data, a8.shape[1], a8.shape[0], a8.shape[1] * 4, QImage.Format_ARGB32_Premultiplied)
        mask = QImage(size, QImage.Format_ARGB32_Premultiplied)
        base = int(round(t / most * 255.0))
        mask.fill(QColor(255, 255, 255, base))
        p = QPainter(mask)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.setTransform(QTransform(cell, 0, 0, cell, ox, oy) * to_device)
        p.drawImage(0, 0, small)
        p.end()
        if len(field) > 7 and field[7] > 0.0:
            # ⛰ Furrows (GpuView's furrowAt(), as the card cuts them): the thickness
            # cut by the furrows' wave, over the part of this picture the field covers
            mw, mh = mask.width(), mask.height()
            box = to_device.mapRect(QRectF(ox, oy, a8.shape[1] * cell, a8.shape[0] * cell))
            x0, y0 = max(0, int(math.floor(box.left()))), max(0, int(math.floor(box.top())))
            x1, y1 = min(mw, int(math.ceil(box.right()))), min(mh, int(math.ceil(box.bottom())))
            inv, ok = to_device.inverted()
            if ok and x1 > x0 and y1 > y0:
                X = (np.arange(x0, x1, dtype=np.float32) + 0.5)[None, :]
                Y = (np.arange(y0, y1, dtype=np.float32) + 0.5)[:, None]
                cx = (inv.m11() * X + inv.m21() * Y + inv.dx() - ox) / cell
                cy = (inv.m12() * X + inv.m22() * Y + inv.dy() - oy) / cell
                width = float(field[6]) * math.sqrt(abs(to_device.determinant()))
                keep = 1.0 - float(field[7]) * paint_amount.furrow_at(field[5], field[8], cx, cy, width,
                                                                               field[9] if len(field) > 9 else None)
                px = np.frombuffer(mask.bits(), np.uint8, count=mask.bytesPerLine() * mh)
                px = px.reshape(mh, mask.bytesPerLine())[:, :mw * 4].reshape(mh, mw, 4)[y0:y1, x0:x1]
                px[...] = np.clip(np.rint(px * keep[:, :, None]), 0, 255).astype(np.uint8)
        return mask, most

    def _height_stamps(self, stamps, knife=False, body=1.0, heap=1.0):
        n = len(stamps)
        out = []
        if knife:
            # 🔪 a knife lays its paint evenly (no brush running dry) and leaves
            # a lip of it where it set down and, higher, where it lifted off
            for i, s in enumerate(stamps):
                u = i / max(1, n - 1)
                lip = (1.0 + heap * self._KNIFE_LIP * math.exp(-((1.0 - u) / self._KNIFE_LIP_SHARE) ** 2)
                       + 0.5 * heap * self._KNIFE_LIP * math.exp(-(u / (0.5 * self._KNIFE_LIP_SHARE)) ** 2))
                out.append((s[0], s[1], s[2], s[3], min(1.0, s[4] * self._HEIGHT_STROKE * self._KNIFE_THICK * lip * body), 0xFFFFFF)
                           + tuple(s[6:]))
            return out
        # ⛰ pressed harder, more paint: the pen's pressure where the stamp
        # keeps it (bristles), else what it made of the size (Pressure: size)
        # - a stroke of one size throughout counts as pressed evenly
        f = self._HEIGHT_STROKE * self._height_factor(stamps) * body
        return [(s[0], s[1], s[2], s[3], min(1.0, s[4] * f), 0xFFFFFF) + tuple(s[6:]) for s in stamps]

    def _height_factor(self, stamps):
        """How thick a stroke's paint stands, as a share of _HEIGHT_STROKE: one
        number for the stroke - its pressure (where the stamps keep it, else
        what it made of the size) and the brush running dry along it, averaged.
        One number, so the relief is the stroke's coverage times it - and the
        picture of the stroke the graphics card already made at the pen-up
        gives the relief (_lay_height_render) with nothing laid a second time.
        (Stamp by stamp, as it was, the whole stroke was laid again for it:
        60-80 ms of every pen-up on an impasto layer.)"""
        n = len(stamps)
        if not n:
            return 1.0
        import numpy as np
        sizes = np.fromiter((s[2] for s in stamps), np.float64, n)
        biggest = float(sizes.max())
        by_size = biggest > 0.0 and float(sizes.min()) < biggest * 0.95
        if len(stamps[0]) > 6 and all(len(s) > 6 and isinstance(s[6], (int, float)) for s in (stamps[0], stamps[-1])):
            try:
                press = np.clip(np.fromiter((s[6] for s in stamps), np.float64, n), 0.0, 1.0)
            except (TypeError, ValueError, IndexError):
                press = None        # (not every stamp keeps a number there: one by one, below)
        else:
            press = None
        if press is None:
            press = np.array([max(0.0, min(1.0, float(s[6]))) if len(s) > 6 and isinstance(s[6], (int, float))
                              else (s[2] / biggest if by_size else 1.0) for s in stamps], np.float64)
        load = 1.0 - self._HEIGHT_DRY * (np.arange(n) / max(1, n - 1)) ** 1.2
        return float((load * (1.0 - self._HEIGHT_PRESS * (1.0 - press))).mean())

    def _lay_height_render(self, painter, mark, tview, stamps=None, knife=False, coat=None):
        """⛰ A stroke's thickness from the picture of it made at the pen-up
        (its coverage, times _height_factor): levelled out of the map under
        it, then laid over - as _lay_height_once, without the stroke laid
        again. False when there is no such picture (a stroke from a project,
        an undo's rebuild: _lay_height_once)."""
        kept = self.__dict__.get('_relief_render')
        if kept is None or kept[0] is not mark:
            return False
        self._relief_render = None
        try:
            import numpy as np
            to_screen, image, top_left = kept[1]
            inv, ok = to_screen.inverted()
            if not ok or image is None or image.isNull():
                return False
            if image.format() != QImage.Format_ARGB32_Premultiplied:
                image = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
            w, h = image.width(), image.height()
            laid = mark.stamps if stamps is None else stamps
            if not knife:
                # a brush: its coverage times one thickness (_height_factor) - the
                # picture itself drawn into the map's own pixels and made white, the
                # thickness as the opacity it is laid at. (Its alpha taken out in
                # numpy, multiplied, repeated to four channels and drawn from there
                # went over every pixel of the stroke five times: 17 ms of a wide
                # stroke's pen-up.)
                # (*coat*: a thin coat of that thickness instead, nothing levelled - History)
                f = coat if coat is not None else (self._HEIGHT_STROKE * self._height_factor(laid)
                                                   * self._mark_body(mark))
                device = painter.device()
                world = painter.worldTransform()
                to_map = QTransform.fromTranslate(top_left.x(), top_left.y()) * inv * tview * world
                box = to_map.mapRect(QRectF(0, 0, w, h)).toAlignedRect().adjusted(-1, -1, 1, 1).intersected(
                    QRect(0, 0, device.width(), device.height()))
                if box.isEmpty():
                    return True
                scratch = QImage(box.size(), QImage.Format_ARGB32_Premultiplied)
                scratch.fill(Qt.transparent)
                sp = QPainter(scratch)
                sp.setRenderHint(QPainter.SmoothPixmapTransform, True)
                sp.setTransform(to_map * QTransform.fromTranslate(-box.x(), -box.y()))
                sp.drawImage(0, 0, image)
                sp.resetTransform()
                sp.setCompositionMode(QPainter.CompositionMode_SourceIn)
                sp.fillRect(scratch.rect(), QColor(255, 255, 255))
                sp.end()
                painter.save()
                painter.resetTransform()
                if coat is None:
                    painter.setCompositionMode(QPainter.CompositionMode_DestinationOut)
                    painter.setOpacity(min(1.0, f * self._HEIGHT_LEVEL / self._HEIGHT_STROKE))
                    painter.drawImage(box.topLeft(), scratch)
                    painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
                stands = min(1.0, f)
                field = self._mark_amount(mark, stamps=stamps)
                if field is not None:
                    # ⛰ where the brush passed again, and the heap where it lifted (_card_lay's)
                    mask, stands = self._amount_mask(field, stands, tview * world
                                                     * QTransform.fromTranslate(-box.x(), -box.y()), scratch.size())
                    sp = QPainter(scratch)
                    sp.setCompositionMode(QPainter.CompositionMode_DestinationIn)
                    sp.drawImage(0, 0, mask)
                    sp.end()
                painter.setOpacity(stands)
                painter.drawImage(box.topLeft(), scratch)
                painter.restore()
                return True
            a = np.frombuffer(image.constBits(), np.uint8, count=image.bytesPerLine() * h)
            a = a.reshape(h, image.bytesPerLine())[:, 3:w * 4:4].astype(np.float32)
            knife_field, over = None, 1.0
            if knife:
                # 🔪 a knife's paint: piled along the blade's edges and where it set
                # down and lifted, the middle scraped low (as KNIFE_RELIEF's profile:
                # 0.22 of the ridges' height) - from the stroke's own picture: how far
                # inside the stroke a point is, by its coverage blurred a tenth of the
                # blade wide. (Its stamps laid again with the relief tip: 220-250 ms
                # of every pen-up.)
                import cv2
                size_px = max((st[2] for st in laid), default=8.0) * math.sqrt(abs(to_screen.determinant()))
                sigma = max(1.5, 0.10 * size_px)
                inside = cv2.GaussianBlur(a, (0, 0), sigma) / 255.0
                ridge = np.clip((1.0 - inside) / 0.42, 0.0, 1.0)
                f = min(1.0, self._HEIGHT_STROKE * self._KNIFE_THICK * self._mark_body(mark))
                # ⛰ where the knife passed again, its lips where it set down and lifted:
                # laid *over* times too thick, brought down to each place's below
                knife_field = self._mark_amount(mark, stamps=stamps)
                if knife_field is not None:
                    from random_image_viewer.drawing import paint_amount
                    over = max(1.0, paint_amount.thickness(f, knife_field[4]) / max(f, 1e-4))
                t = np.clip(np.rint(a * f * over * (0.22 + 0.78 * ridge)), 0, 255).astype(np.uint8)
            else:
                f = self._HEIGHT_STROKE * self._height_factor(laid) * self._mark_body(mark)
                t = np.clip(np.rint(a * f), 0, 255).astype(np.uint8)
            src = np.repeat(t[:, :, None], 4, axis=2)          # white, premultiplied: its alpha in all four
            thick = QImage(src.data, w, h, w * 4, QImage.Format_ARGB32_Premultiplied)
            device = painter.device()
            world = painter.worldTransform()
            to_map = QTransform.fromTranslate(top_left.x(), top_left.y()) * inv * tview * world
            box = to_map.mapRect(QRectF(0, 0, w, h)).toAlignedRect().adjusted(-1, -1, 1, 1).intersected(
                QRect(0, 0, device.width(), device.height()))
            if box.isEmpty():
                return True
            scratch = QImage(box.size(), QImage.Format_RGBA64_Premultiplied)
            scratch.fill(Qt.transparent)
            sp = QPainter(scratch)
            sp.setRenderHint(QPainter.SmoothPixmapTransform, True)
            sp.setTransform(to_map * QTransform.fromTranslate(-box.x(), -box.y()))
            sp.drawImage(0, 0, thick)
            sp.end()
            painter.save()
            painter.resetTransform()
            painter.setCompositionMode(QPainter.CompositionMode_DestinationOut)
            painter.setOpacity(min(1.0, self._HEIGHT_LEVEL / self._HEIGHT_STROKE / over))
            painter.drawImage(box.topLeft(), scratch)
            if knife_field is not None:
                mask, _most = self._amount_mask(knife_field, f, tview * world
                                                * QTransform.fromTranslate(-box.x(), -box.y()), scratch.size())
                sp = QPainter(scratch)
                sp.setCompositionMode(QPainter.CompositionMode_DestinationIn)
                sp.drawImage(0, 0, mask)
                sp.end()
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
            painter.setOpacity(1.0)
            painter.drawImage(box.topLeft(), scratch)
            painter.restore()
            return True
        except Exception as e:
            print(f"⛰ relief from the stroke's picture failed, laid again: {e!r}")
            return False

    def _lay_height_once(self, painter, texture, stamps, tview, canvas_width, canvas_height, flat,
                         amount=None):
        """⛰ A textured stroke's thickness (*stamps*, see _height_stamps) laid
        into a scratch once, then: out of the map under it (levelled), and
        over it. False when it cannot (nothing on the device): lay it the
        old way."""
        try:
            device = painter.device()
            world = painter.worldTransform()
            view = tview * world
            box = brushes._stamps_box(stamps, view, math.sqrt(abs(view.determinant())) or 1.0).intersected(
                QRect(0, 0, device.width(), device.height()))
            if box.isEmpty():
                return True             # (off the map: nothing to lay)
            scratch = QImage(box.size(), QImage.Format_RGBA64_Premultiplied)
            scratch.fill(Qt.transparent)
            sp = QPainter(scratch)
            sp.setWorldTransform(world * QTransform.fromTranslate(-box.x(), -box.y()))
            brushes.paint_stamps(sp, texture, stamps, tview, (canvas_width, canvas_height), flat=flat)
            sp.end()
            # (*amount* = (field, thickness, over): the stamps were laid *over* times
            # too thick - up to the most the paint stands; brought down to what it
            # stands at each place here)
            over = amount[2] if amount is not None else 1.0
            painter.save()
            painter.resetTransform()
            painter.setCompositionMode(QPainter.CompositionMode_DestinationOut)
            painter.setOpacity(min(1.0, self._HEIGHT_LEVEL / self._HEIGHT_STROKE / over))
            painter.drawImage(box.topLeft(), scratch)
            if amount is not None:
                mask, _most = self._amount_mask(amount[0], amount[1],
                                                view * QTransform.fromTranslate(-box.x(), -box.y()), scratch.size())
                sp = QPainter(scratch)
                sp.setCompositionMode(QPainter.CompositionMode_DestinationIn)
                sp.drawImage(0, 0, mask)
                sp.end()
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
            painter.setOpacity(1.0)
            painter.drawImage(box.topLeft(), scratch)
            painter.restore()
            return True
        except Exception as e:
            print(f"⛰ height in one pass failed, in two: {e!r}")
            return False

    def _amount_over(self, mark, stamps=None, knife=False):
        """For _lay_height_once: (the stroke's paint amount field, its thickness,
        how many times that the most it stands is) - or None. (🔪 a knife's
        stamps carry its lips themselves: the field without them.)"""
        field = self._mark_amount(mark, stamps=stamps, heaps=not knife)
        if field is None:
            return None
        from random_image_viewer.drawing import paint_amount
        laid = stamps if stamps is not None else mark.stamps
        t = min(1.0, self._HEIGHT_STROKE * self._mark_body(mark)
                * (self._KNIFE_THICK if knife else self._height_factor(laid)))
        if t <= 1e-4:
            return None
        return field, t, max(1.0, paint_amount.thickness(t, field[4]) / t)

    @staticmethod
    def _corners_moved(then, now):
        """The picture transform taking an image mark's corners *then* (top-left,
        top-right, bottom-left) to *now*; None when it cannot."""
        try:
            def frame(c):
                (x0, y0), (x1, y1), (x2, y2) = [(float(p[0]), float(p[1])) if not isinstance(p, QPointF)
                                                 else (p.x(), p.y()) for p in c[:3]]
                return QTransform(x1 - x0, y1 - y0, x2 - x0, y2 - y0, x0, y0)
            back, ok = frame(then).inverted()
            return back * frame(now) if ok else None
        except Exception:
            return None

    def _paint_height_marks(self, painter, marks, view):
        """Lay *marks*' thickness onto *painter* (a thickness map, see above)."""
        canvas_width, canvas_height, original_size, sx, sy, ox, oy = view
        to_display = self._mark_display_mapper(original_size, sx, sy, ox, oy)
        uw, uh = self._sheet_unrotated()
        tview = self._picture_to_display(to_display, uw, uh)
        from random_image_viewer.drawing import transform as mark_transform
        with self._busy_progress("⛰ Impasto: building the relief", len(marks)) as tick:
            self._paint_height_each(painter, marks, view, tview, mark_transform, tick)

    def _paint_height_each(self, painter, marks, view, tview, mark_transform, tick):
        canvas_width, canvas_height = view[0], view[1]
        hook = self.__dict__.get('_height_patch_hook')      # (see _update_height: undo pieces kept)
        for i, (kind, mark) in enumerate(marks):
            tick(i)
            if hook is not None:
                hook(i)
            if self._is_guide(kind, mark):
                continue
            pl = mark.get('plough') if isinstance(mark, dict) else getattr(mark, 'plough', None)
            if pl:
                self._lay_plough(painter, pl, tview)        # ⛰ the paint it pushed, before its own
            if kind == 'erase' or (kind == 'free_stroke' and getattr(mark, 'erase', False)):
                rub = self.__dict__.get('_relief_render')
                if kind == 'free_stroke' and rub is not None and rub[0] is mark:
                    # 🧽 from the rub's own picture (kept when its colour was taken out:
                    # _burn_render) - its hairs laid again for this were 100-150 ms
                    self._relief_render = None
                    to_screen, image, top_left = rub[1]
                    inv, ok = to_screen.inverted()
                    if ok and image is not None and not image.isNull():
                        painter.save()
                        painter.setCompositionMode(QPainter.CompositionMode_DestinationOut)
                        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
                        painter.setTransform(QTransform.fromTranslate(top_left.x(), top_left.y()) * inv * tview, True)
                        painter.drawImage(0, 0, image)
                        painter.restore()
                        continue
                self._paint_layer_marks(painter, [(kind, mark)], *view)      # takes thickness away too
                continue
            flowed = getattr(mark, 'flow', None) if kind == 'free_stroke' else None
            if flowed is not None:
                # 🌊 paint that ran on a wet canvas: still running, it lies flat (wet
                # paint has no relief yet); dried, its relief is where it ended up -
                # its coverage there, at the stroke's thickness. (Its stamps laid
                # for it instead - twice: at the pen-up, and again when it dried -
                # put relief where the paint no longer was, 100-500 ms each time.)
                if flowed.get('image') is not None:
                    self._lay_height_coat(painter, kind, mark, view, tview, mark_transform,
                                          min(1.0, self._HEIGHT_STROKE * self._mark_body(mark)
                                              * self._height_factor(getattr(mark, 'stamps', None) or [])),
                                          level=True)
                continue
            if (kind == 'free_stroke' and getattr(mark, 'stamps', None) and not getattr(mark, 'clip', None)
                    and getattr(mark, 'history', None) is None):
                texture = brushes.load_texture(mark.texture)
                if texture is not None:
                    # new paint levels what is under it: where it covers, most
                    # of the old relief goes first (laid only over, the grooves
                    # of every stroke beneath showed through at full depth)
                    # The stroke's thickness laid once, into a scratch the size
                    # of its box, and used twice: taken out of what is there
                    # (levelling), then laid over it. Laid twice, a hair stroke
                    # cost two bristle passes (~150-200 ms each at the pen-up).
                    # Levelling goes with the thickness (a light, thin touch
                    # levels less), _HEIGHT_LEVEL / _HEIGHT_STROKE where full.
                    knife = getattr(mark, 'texture', '') == brushes.KNIFE
                    if self._lay_height_render(painter, mark, tview, knife=knife):
                        continue        # (from the picture of it the card made: nothing laid again)
                    if knife:
                        # 🔪 the knife's paint: ridges along both sides, the middle scraped low
                        texture = brushes.load_texture(brushes.KNIFE_RELIEF) or texture
                    heap = float(getattr(mark, 'heap', 1.0) or 0.0)
                    amount = self._amount_over(mark, knife=knife)
                    if amount is not None:
                        hs = self._height_stamps(mark.stamps, knife=knife, body=self._mark_body(mark) * amount[2],
                                                 heap=heap)
                        if self._lay_height_once(painter, texture, hs, tview, canvas_width, canvas_height,
                                                 getattr(mark, 'flat', False), amount=amount):
                            continue
                    hs = self._height_stamps(mark.stamps, knife=knife, body=self._mark_body(mark), heap=heap)
                    if self._lay_height_once(painter, texture, hs, tview, canvas_width, canvas_height,
                                             getattr(mark, 'flat', False)):
                        continue
                    level = [(s[0], s[1], s[2], s[3], s[4] * self._HEIGHT_LEVEL, 0xFFFFFF) + tuple(s[6:])
                             for s in mark.stamps]
                    painter.save()
                    painter.setCompositionMode(QPainter.CompositionMode_DestinationOut)
                    brushes.paint_stamps(painter, texture, level, tview, (canvas_width, canvas_height),
                                         flat=getattr(mark, 'flat', False))
                    painter.restore()
                    brushes.paint_stamps(painter, texture, hs, tview,
                                         (canvas_width, canvas_height), flat=getattr(mark, 'flat', False))
                    continue
            relief = mark.get('relief') if kind == 'image' and isinstance(mark, dict) else None
            if relief and relief.get('stamps') and mark.get('cut') is None:
                # 🖍 a brush blend stroke, kept as pixels: its relief from the
                # brush it was laid with (see _bake_brush_blend), moved as the
                # mark was since (its corners then -> now)
                texture = brushes.load_texture(relief.get('fill_tip'))
                moved = self._corners_moved(relief.get('corners'), mark.get('corners'))
                if (texture is not None and moved is not None
                        and self._lay_height_render(painter, mark, tview, stamps=relief['stamps'],
                                                    knife=relief.get('fill_tip') == brushes.KNIFE)):
                    continue            # (from the stroke's own picture: nothing laid again)
                if texture is not None and moved is not None:
                    knife = relief.get('fill_tip') == brushes.KNIFE
                    if knife:
                        texture = brushes.load_texture(brushes.KNIFE_RELIEF) or texture
                    heap = float(relief.get('heap', 1.0))
                    amount = self._amount_over(mark, stamps=relief['stamps'], knife=knife)
                    if amount is not None:
                        hs = self._height_stamps(relief['stamps'], knife=knife,
                                                 body=self._mark_body(mark) * amount[2], heap=heap)
                        if self._lay_height_once(painter, texture, hs, moved * tview, canvas_width,
                                                 canvas_height, relief.get('flat', False), amount=amount):
                            continue
                    hs = self._height_stamps(relief['stamps'], knife=knife, body=self._mark_body(mark), heap=heap)
                    if self._lay_height_once(painter, texture, hs, moved * tview, canvas_width,
                                             canvas_height, relief.get('flat', False)):
                        continue
            # anything else: its coverage, as a thin coat
            if (kind == 'free_stroke' and getattr(mark, 'history', None) is not None
                    and getattr(mark, 'stamps', None) and not getattr(mark, 'clip', None)
                    and self._lay_height_render(painter, mark, tview, coat=self._HEIGHT_COAT)):
                # a History stroke just drawn: from the picture of it the card made (its
                # coverage laid again for the coat was the whole stroke by the CPU: 1.8 s)
                continue
            self._lay_height_coat(painter, kind, mark, view, tview, mark_transform, self._HEIGHT_COAT)

    def _lay_height_coat(self, painter, kind, mark, view, tview, mark_transform, thick, level=False):
        """⛰ A mark's coverage as relief *thick* high. *level*: what is under it
        levelled first, as a brush stroke's paint does."""
        canvas_width, canvas_height = view[0], view[1]
        b = mark_transform.bounds([(kind, mark)])
        if b.isEmpty():
            return
        width = 0.0
        if isinstance(mark, dict):
            width = float(mark.get('pic_width') or mark.get('thickness') or 0)
        else:
            width = float(getattr(mark, 'pic_width', None) or getattr(mark, 'thickness', 0) or 0)
        b = b.adjusted(-width, -width, width, width)
        box = tview.mapRect(b).toAlignedRect().adjusted(-4, -4, 4, 4).intersected(
            QRect(0, 0, canvas_width, canvas_height))
        if box.isEmpty():
            return
        scratch = QImage(box.size(), QImage.Format_ARGB32_Premultiplied)
        scratch.fill(Qt.transparent)
        sp = QPainter(scratch)
        sp.translate(-box.x(), -box.y())
        self._paint_layer_marks(sp, [(kind, mark)], *view)
        sp.end()
        tint = QPainter(scratch)
        tint.setCompositionMode(QPainter.CompositionMode_SourceIn)
        tint.fillRect(scratch.rect(), QColor(255, 255, 255))
        tint.end()
        painter.save()
        if level:
            painter.setCompositionMode(QPainter.CompositionMode_DestinationOut)
            painter.setOpacity(min(1.0, thick * self._HEIGHT_LEVEL / self._HEIGHT_STROKE))
            painter.drawImage(box.topLeft(), scratch)
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        painter.setOpacity(min(1.0, thick))
        painter.drawImage(box.topLeft(), scratch)
        painter.restore()

    @contextlib.contextmanager
    def _busy_progress(self, text, total):
        """A loader for long work on the main thread, e.g. ⛰ impasto laying
        every stroke again: a bar in the status bar, with the wait cursor
        (the status bar hidden: the cursor alone). Yields tick(i) to call
        per item; it shows only once the work has taken _BUSY_AFTER.
        Painted at once (repaint()) - no event loop runs: a redraw coming
        in would lay the same strokes again.
        (It was a box in the middle of the GPU canvas. It could stay there
        for good: the canvas kept the note whenever it was handed one it
        could not paint that moment - not exposed, a paint that threw -
        and then nobody knew to take it back; the next frame drew it, over
        the painting, with the work long done. Not in the middle of the
        picture at all now, and every canvas's note is cleared when the
        work ends, whoever set it.)"""
        start = time.perf_counter()
        state = {'shown': False, 'drawn': 0.0, 'gpu': None}
        status = getattr(self, 'status', None)

        def tick(i):
            if total < 2:
                return
            now = time.perf_counter()
            if now - start < self._BUSY_AFTER or now - state['drawn'] < self._BUSY_EVERY:
                return
            state['drawn'] = now
            if not state['shown']:
                state['shown'] = True
                QApplication.setOverrideCursor(Qt.WaitCursor)
                watch = self.__dict__.get('_stall_watch')
                if watch is not None:
                    watch.hold()            # ⏳ this loader says it already
                    state['held'] = watch
            if status is None or not status.isVisible():
                return
            bar = self.__dict__.get('_busy_box')
            if bar is None:
                bar = QProgressBar()
                bar.setTextVisible(True)
                bar.setAlignment(Qt.AlignCenter)
                status.insertPermanentWidget(0, bar)
                self._busy_box = bar
            if not bar.isVisible():
                bar.setRange(0, total)
                bar.setFormat(f"{text}  %v / %m")
                # (wide enough for its text: the status bar's message
                # beside it squeezed a label to nothing)
                bar.setFixedWidth(bar.fontMetrics().horizontalAdvance(f"{text}  {total} / {total}") + 40)
                bar.show()
                # laid out now (a posted layout request waits for the event
                # loop, which does not run until the work is done)
                QApplication.sendEvent(status, QEvent(QEvent.LayoutRequest))
                status.layout().activate()
            bar.setValue(i)
            status.repaint()

        try:
            yield tick
        finally:
            if state['shown']:
                QApplication.restoreOverrideCursor()
                if state.get('held') is not None:
                    state['held'].release()
                bar = self.__dict__.get('_busy_box')
                if bar is not None:
                    bar.hide()
            self._busy_note_off()

    def _busy_note_off(self):
        """No loader left on any canvas (see _busy_progress)."""
        for name in ('_gpu_canvas', '_gpu_view'):
            gpu = self.__dict__.get(name)
            if gpu is not None and getattr(gpu, 'busy_note', None) is not None:
                gpu.busy_note = None
                try:
                    gpu._full = True
                    gpu.update()
                except Exception:
                    pass
                            # (a quarter of the pixels: laying it cost more than the pen-up)

    def _update_height(self, layer, marks, rect, k, key, canvas):
        """*layer*'s thickness map brought up to its marks (see above), at
        _HEIGHT_SCALE of the colour image's size."""
        hm = getattr(layer, 'height_map', None)
        n = len(marks)
        serial = canvas.cacheKey() >> 32
        k = k * self._HEIGHT_SCALE
        want = QSize(max(1, math.ceil(rect.width() * k)), max(1, math.ceil(rect.height() * k)))
        if hm is not None and hm['key'] == 'adopt':
            # 💼 opened from a project: the map saved with it, this view's own
            # when it fits the image it was saved with (else laid again)
            if (hm['image'].size() == want and abs(hm['k'] - k) < 1e-9
                    and hm['rect'] == QRectF(rect) and (layer.raster or {}).get('image') is canvas):
                hm['key'], hm['canvas'] = key, serial
            else:
                hm = layer.height_map = None
        if hm is not None and hm['count'] > n:
            if hm['key'] == key:
                self._keep_redo_height(hm, marks, key)
            if self._height_undo(layer, marks, key, canvas):
                return                      # undo: its patches put back
        box = None
        from_card = None
        if (hm is not None and hm['key'] == key and hm['canvas'] == serial
                and hm['image'].size() == want and hm['count'] <= n
                and (hm['count'] == 0 or marks[hm['count'] - 1][1] is hm['last'])):
            if hm['count'] == n:
                if hm.get('packed') is None:
                    # (💼 a map opened from a project: for the card now. Left without, the
                    # layer was lit on the CPU - 4 s at the opening of a big painting - and
                    # no stroke went onto the card ahead of memory until one packed it)
                    self._pack_height(hm, None)
                return
            done, img = hm['count'], hm['image']
            box = self._marks_canvas_box(marks[done:], rect, k, img)
            card = self.__dict__.get('_height_on_card')
            if isinstance(card, dict) and n - done == card['count'] and hm.get('packed') is not None:
                # 🎮 these strokes' thickness is on the card already (_card_lay): every
                # piece of the map it changed there, with what the marks cover
                for b in card['boxes']:
                    box = box.united(b)
                box = box.intersected(img.rect())
                from_card = (hm['packed'], box)
            # (in the colour image's pixels, for its lighting - the map is smaller)
            up = 1.0 / self._HEIGHT_SCALE
            cbox = QRectF(box.x() * up, box.y() * up, box.width() * up, box.height() * up).toAlignedRect()
            dirty = None if hm.get('dirty') is None else list(hm['dirty']) + ([cbox] if not box.isEmpty() else [])
            patches = list(hm.get('patches') or [])
            if not box.isEmpty():
                # what the new marks cover, kept: undo puts it back (not all laid again)
                patches.append({'count': done, 'last': marks[done - 1][1] if done else None,
                                'box': QRect(box), 'image': img.copy(box)})
                patches = patches[-self._PATCHES_KEPT:]
            packed = hm.get('packed')
        elif (grown := self._grown_height(hm, marks, rect, k, key, want)) is not None:
            # the layer image grew (a stroke past its edge): the map moved
            # into a bigger one, only the new marks laid - all of them laid
            # again took seconds at every stroke past the edge
            img, done, patches = grown
            box = self._marks_canvas_box(marks[done:], rect, k, img)
            dirty, packed = None, None
            if not box.isEmpty():
                patches.append({'count': done, 'last': marks[done - 1][1],
                                'box': QRect(box), 'image': img.copy(box)})
                patches = patches[-self._PATCHES_KEPT:]
        else:
            img = QImage(want, QImage.Format_RGBA64_Premultiplied)
            img.fill(Qt.transparent)
            done, dirty, patches, packed = 0, None, [], None
        view = self._canvas_view(rect, k)
        if from_card is not None and self._height_from_card(img, *from_card):
            self._relief_render = None      # (the stroke's picture, kept for its relief: not needed)
        elif not self._redo_height_blit(img, marks, done, key):
            if done == 0 and n:
                # all laid again (an undo past the pieces kept, a project opened without
                # its map): what each of the last marks covers, kept as it is laid - the
                # next undos put pieces back. (Without, every undo laid it all again:
                # a thousand bristle strokes, 13 s an undo.)
                first = max(0, n - self._PATCHES_KEPT)

                def keep(i, img=img, patches=patches, first=first):
                    if i < first:
                        return
                    b = self._marks_canvas_box(marks[i:i + 1], rect, k, img)
                    if not b.isEmpty():
                        patches.append({'count': i, 'last': marks[i - 1][1] if i else None,
                                        'box': QRect(b), 'image': img.copy(b)})
                self._height_patch_hook = keep
            try:
                with self._laying_canvas(k):
                    p = QPainter(img)
                    p.setRenderHint(QPainter.Antialiasing, True)
                    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
                    self._paint_height_marks(p, marks[done:], view)
                    p.end()
            finally:
                self.__dict__.pop('_height_patch_hook', None)
        layer.height_map = {'key': key, 'canvas': serial, 'image': img, 'count': n,
                            'last': marks[-1][1] if marks else None, 'dirty': dirty,
                            'serial': (hm['serial'] + 1) if hm is not None else 1,
                            'patches': patches, 'packed': packed, 'rect': QRectF(rect), 'k': k}
        self._pack_height(layer.height_map, [box] if (box is not None and not box.isEmpty()) else None)

    def _height_from_card(self, img, packed, box):
        """🎮 *box* of the thickness map *img* taken from the graphics card: the
        piece of its packed texture (*packed*'s) as the strokes laid there left
        it, its two bytes put back as the map's 16 bits - _pack_height the other
        way round. Memory then holds what the card shows, to the bit, and no
        stroke's relief is worked out a second time on the CPU (that was most
        of a pen-up's catching up: 50-60 ms, seconds on a big painting). False
        when it cannot: laid the old way."""
        import numpy as np
        gpu = self.__dict__.get('_gpu_canvas')
        if gpu is None or box.isEmpty() or not hasattr(gpu, 'read_card'):
            return False
        try:
            got = gpu.read_card(packed, box)
            if got is None or got.width() != box.width() or got.height() != box.height():
                return False
            bw, bh = box.width(), box.height()
            src = np.frombuffer(got.constBits(), np.uint8, count=got.bytesPerLine() * bh).reshape(
                bh, got.bytesPerLine())[:, :bw * 4].reshape(bh, bw, 4)
            value = (src[:, :, 2].astype(np.uint16) << 8) | src[:, :, 1]        # R high, G low
            w, h = img.width(), img.height()
            dst = np.frombuffer(img.bits(), np.uint16, count=img.bytesPerLine() * h // 2).reshape(
                h, img.bytesPerLine() // 2)[:, :w * 4].reshape(h, w, 4)
            dst[box.y():box.y() + bh, box.x():box.x() + bw, :] = value[:, :, None]
            return True
        except Exception as e:
            print(f"\u26f0 the thickness not taken from the card (laid in memory): {e!r}")
            return False

    def _grown_height(self, hm, marks, rect, k, key, want):
        """The thickness map *hm* moved whole into one of size *want* for the
        layer image's bigger *rect* (same marks before, same scale *k*, the
        map's): (image, marks done, patches moved) or None."""
        if (hm is None or hm.get('rect') is None or not hm['count'] or hm['count'] > len(marks)
                or marks[hm['count'] - 1][1] is not hm['last'] or abs(hm['k'] - k) > 1e-9
                or not isinstance(key, tuple) or not isinstance(hm['key'], tuple)
                or len(key) != len(hm['key']) or key[:3] != hm['key'][:3] or key[7:] != hm['key'][7:]):
            return None
        old = hm['rect']
        fx, fy = (old.x() - rect.x()) * k, (old.y() - rect.y()) * k
        dx, dy = round(fx), round(fy)
        if (abs(fx - dx) > 1e-3 or abs(fy - dy) > 1e-3 or dx < 0 or dy < 0
                or dx + hm['image'].width() > want.width() + 1 or dy + hm['image'].height() > want.height() + 1):
            return None             # (not a whole-pixel move into a bigger one: laid again)
        img = QImage(want, QImage.Format_RGBA64_Premultiplied)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.drawImage(dx, dy, hm['image'])
        p.end()
        patches = [dict(pt, box=pt['box'].translated(dx, dy)) for pt in (hm.get('patches') or [])]
        return img, hm['count'], patches

    def _height_undo(self, layer, marks, key, canvas):
        """The thickness map back to fewer *marks* from its kept patches (as
        the colour's undo). True when it could."""
        hm = getattr(layer, 'height_map', None)
        if hm is None or hm['key'] != key or hm['canvas'] != (canvas.cacheKey() >> 32):
            return False
        want = len(marks)
        patches = hm.get('patches') or []
        need = []
        for pt in reversed(patches):
            if pt['count'] > hm['count'] or (need and pt['count'] >= need[-1]['count']):
                break
            need.append(pt)
            if pt['count'] <= want:
                break
        if not need:
            return False
        got = need[-1]['count']
        # (short of *want* - the last marks shared a piece: the few between are laid
        # again by the caller, each with its own piece)
        if (got > want or want - got > self._UNDO_NEAR
                or (got and marks[got - 1][1] is not need[-1]['last'])):
            return False
        p = QPainter(hm['image'])
        p.setCompositionMode(QPainter.CompositionMode_Source)
        for pt in need:
            p.drawImage(pt['box'].topLeft(), pt['image'])
        p.end()
        hm['patches'] = patches[:len(patches) - len(need)]
        hm['count'] = got
        hm['last'] = marks[got - 1][1] if got else None
        boxes = [QRect(pt['box']) for pt in need]
        if hm.get('dirty') is not None:
            up = 1.0 / self._HEIGHT_SCALE           # (the lighting's boxes: the colour's pixels)
            hm['dirty'] = list(hm['dirty']) + [
                QRectF(b.x() * up, b.y() * up, b.width() * up, b.height() * up).toAlignedRect() for b in boxes]
        hm['serial'] += 1
        self._pack_height(hm, boxes)
        return got == want          # (short: the caller lays the rest on, as new marks)

    def _pack_height(self, hm, boxes):
        """🎮 The thickness map for the graphics card: 16 bits as R (high)
        and G (low) of an 8-bit image (the GPU blurs it by its mipmaps; a
        linear mix of the two bytes is the mix of the 16-bit value). Only
        *boxes* (None: all), and their change noted for the texture."""
        import numpy as np
        img = hm['image']
        packed = hm.get('packed')
        if packed is None or packed.size() != img.size():
            packed = QImage(img.size(), QImage.Format_ARGB32_Premultiplied)
            packed.fill(QColor(0, 0, 0, 255))
            boxes = None
        before = packed.cacheKey()
        w, h = img.width(), img.height()
        # (the thickness is the map's alpha, 16 bits: its two bytes read as they
        # lie in memory - low, high - not shifted and masked out of a copy)
        src = np.frombuffer(img.constBits(), np.uint8, count=img.bytesPerLine() * h).reshape(
            h, img.bytesPerLine())[:, :w * 8].reshape(h, w, 8)
        dst = np.frombuffer(packed.bits(), np.uint8, count=packed.bytesPerLine() * h).reshape(
            h, packed.bytesPerLine())[:, :w * 4].reshape(h, w, 4)
        areas = [QRect(0, 0, w, h)] if boxes is None else [b.intersected(QRect(0, 0, w, h)) for b in boxes]
        for b in areas:
            if b.isEmpty():
                continue
            s = src[b.y():b.bottom() + 1, b.x():b.right() + 1]
            d = dst[b.y():b.bottom() + 1, b.x():b.right() + 1]
            d[:, :, 2] = s[:, :, 7]         # R: high byte
            d[:, :, 1] = s[:, :, 6]         # G: low byte
            d[:, :, 0] = 0
            d[:, :, 3] = 255
        hm['packed'] = packed
        self._canvas_note(packed, [] if boxes is None else areas, before,
                          skip='canvas' if (boxes is not None and self.__dict__.get('_height_on_card')) else None)
        if boxes is None:
            # a new image, or all of it: its texture goes up whole
            for notes in (self.__dict__.get('_canvas_notes') or {}).values():
                entry = notes.get(packed.cacheKey() >> 32)
                if entry is not None:
                    entry['all'] = True

    def _impasto_uniforms(self, settings, k):
        """The impasto shader's settings (see GpuView._IMPASTO_FRAG)."""
        import math as _m
        from random_image_viewer.drawing import impasto
        s = dict(impasto.DEFAULTS, **(settings or {}))
        az, up = _m.radians(s['light']), impasto.LIGHT_UP
        lx, ly, lz = _m.cos(az) * _m.cos(up), _m.sin(az) * _m.cos(up), _m.sin(up)
        hx, hy, hz = lx, ly, lz + 1.0
        hn = _m.sqrt(hx * hx + hy * hy + hz * hz)
        return {'bump': 4.2 * s['depth'] / 100.0 * max(0.3, k), 'detail': 0.25 + 0.9 * s['grooves'] / 100.0,
                'edges': 1.2 * s['edges'] / 100.0, 'gloss': 1.6 * s['gloss'] / 100.0,
                'occl': 3.0 * s['depth'] / 100.0 + 0.5,
                'weaveK': impasto.WEAVE * s['canvas'] / 100.0, 'shadowK': impasto.SHADOW * s['shadow'] / 100.0,
                'reach': impasto.REACH * s['depth'] / 100.0 * max(0.3, k), 'melt': impasto.MELT * s['wet'] / 100.0,
                'coverK': s['cover'] / 100.0,
                'showK': impasto.SHOW_MOST * s.get('show', 0) / 100.0,      # (thin paint showing what is under it)
                # (ridges from the paint's streaks of colour: off - with Colour jitter every
                # speck of colour became a ridge, the paint a wormy foil. See impasto.STREAK)
                'streakK': impasto.STREAK * s['grooves'] / 100.0 * s['depth'] / 100.0 * max(0.3, k),
                'varyK': impasto.VARY, 'tintK': impasto.TINT * min(1.0, s['depth'] / 60.0),
                'pic': (0.0, 0.0, 1.0, 1.0),       # (set by the caller: the layer image's place in the picture)
                'L': (lx, ly, lz), 'Hv': (hx / hn, hy / hn, hz / hn)}

    def _weave_cover_spec(self, canvas, rect, k, k_device):
        """🧵 ⛰ For an impasto layer's shader: the weave as it is laid over the
        view after the layers (_lay_weave: the same picture of it, the same
        tiles) - so thick paint can cover it (GpuView._IMPASTO_FRAG). *canvas*:
        the layer's image (*rect* of the picture, *k* px per picture px);
        *k_device*: device px per picture px. None: no weave shows."""
        if not (self.canvas_weave and self.current_image) or self._guides_off_for_video():
            return None
        from random_image_viewer.drawing import weave
        kind = self.canvas_weave
        rx, ry, rw, rh = (self._weave_regions() or [(0, 0, 0, 0)])[0]
        if rw <= 0 or rh <= 0:
            return None
        scale = self.canvas_weave_scale / 100.0
        amount = weave.fade(weave.thread_px(kind, max(rw, rh)) * scale * k_device)
        if amount <= 0:
            return None
        side = weave.tile_px(kind, max(rw, rh)) * scale
        span = max(1e-6, k * side)
        tile = weave.tile(kind, side * k_device, self.canvas_weave_strength * amount)
        kept = self.__dict__.get('_weave_cover_image')
        if kept is None or kept[0] != tile.cacheKey():
            # (as a texture Qt would take the alpha back out of its colours - QOpenGLTexture
            # converts to plain RGBA: the same premultiplied bytes, called plain)
            pre = tile.convertToFormat(QImage.Format_RGBA8888_Premultiplied)
            plain = QImage(pre.constBits(), pre.width(), pre.height(), pre.bytesPerLine(),
                           QImage.Format_RGBA8888).copy()
            kept = self._weave_cover_image = (tile.cacheKey(), plain, tile)
        return {'image': kept[1],
                'tX': (canvas.width() / span, 0.0, (rect.x() - rx) / side),
                'tY': (0.0, canvas.height() / span, (rect.y() - ry) / side),
                'limit': (rw / side, rh / side)}

    def _canvas_lit(self, layer, image, k):
        """⛰ *layer*'s image lit as impasto, once per change of its paint or
        settings - not for every zoom. From its thickness map (see
        _update_height) where there is one: only where it changed."""
        from random_image_viewer.drawing import impasto
        hm = getattr(layer, 'height_map', None)
        if hm is not None and hm['canvas'] == (image.cacheKey() >> 32):
            key = ('h', hm['serial'], image.cacheKey(), impasto.settings_key(layer.impasto), round(k, 5))
            kept = layer.impasto_lit
            if kept is not None and kept[0] == key:
                return kept[1]
            # (what changed since it was last lit is gathered in 'dirty' until
            # it is lit again: None after a whole new map - then all of it)
            same = (kept is not None and kept[0][0] == 'h' and kept[0][3:] == key[3:]
                    and hm.get('dirty') is not None)
            lit = impasto.light_height(image, hm['image'], layer.impasto, k,
                                       boxes=hm['dirty'] if same else None,
                                       into=kept[1] if same else None)
            hm['dirty'] = []                # lit up to here: from now on, only what changes
            layer.impasto_lit = (key, lit, image)
            return lit
        key = (image.cacheKey(), impasto.settings_key(layer.impasto), round(k, 5))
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
        lit = impasto.light(image, layer.impasto, k)
        layer.impasto_lit = (key, lit, image)
        return lit
