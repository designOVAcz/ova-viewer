"""Move: the paint a brush pushes along (the plough).

A part of the main window (RandomImageViewer inherits PloughMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import math
import os

from PySide6.QtGui import QPainter, QTransform, QImage
from PySide6.QtCore import QRect
from random_image_viewer.drawing import brushes


class PloughMixin:
    def _plough_strength(self, trail):
        """How much *trail*'s brush pushes the paint it passes (its Move, 0..1)
        - 0: not a stroke that does (not paint, not an impasto layer)."""
        if (trail is None or trail.settings.get('mode') not in self._RELIEF_MODES
                or self.__dict__.get('_flow') is not None):
            return 0.0
        layer = self.active_layer
        if not getattr(layer, 'impasto', None) or getattr(layer, 'fill', None) is not None:
            return 0.0
        move = float(trail.settings.get('move', 50)) / 100.0
        if getattr(trail.texture, 'path', None) == brushes.KNIFE:
            move = max(move, self._PLOUGH_KNIFE)
        return max(0.0, min(1.0, move))

    @staticmethod
    def _plough_touch(stamp):
        """How much of a stamp's size really touches the paper: a bristle
        brush (its 7th value the pen's pressure) is splayed by the pressure
        and only reaches out as far as its hairs that touch - the middle ones
        first (BristleStroke: spread 0.42 + 0.58 p, a hair's contact
        0.03 + 0.72 reach^1.4). Other tips: their size is what they lay."""
        if len(stamp) < 7:
            return 1.0
        p = max(0.0, min(1.0, float(stamp[6])))
        reach = min(1.0, ((p + 0.005) / 0.72) ** (1.0 / 1.4))
        return max(0.15, (0.42 + 0.58 * p) * reach)

    def _plough_widths(self, texture):
        """How wide a bristle brush really lays, by pressure: 65 half-widths
        across the way it goes (shares of its size; pressure 0 .. 1), from its
        own hairs - those that touch at that pressure (BristleStroke: a hair
        touches from its contact - 0.12, half way at - 0.035), how far out across
        the brush they stand (u), splayed 0.42 + 0.58 p. A Shape puts the hairs
        where that tip is: a palette knife's blade is a quarter of the size wide,
        and pushed as if the hairs filled a round brush, the paint was heaped a
        good way out past the paint laid (a gap). None: not bristles."""
        params = getattr(texture, 'hair_params', None)
        if not params or not brushes.is_bristles(texture):
            return None
        try:
            key = tuple(sorted((str(k), v if isinstance(v, (int, float, str)) else id(v))
                               for k, v in params.items()))
            cache = self.__dict__.setdefault('_plough_width_cache', {})
            table = cache.get(key)
            if table is None:
                import numpy as np
                hairs = brushes.BristleStroke._make(params)
                u = np.abs(np.asarray(hairs['u'], np.float64))
                contact = np.asarray(hairs['contact'], np.float64)
                edge = 0.5 * float(np.max(hairs['thick'])) * (1.0 + 2.0 * float(hairs['soft']))
                table = []
                for i in range(65):
                    p = i / 64.0
                    on = contact - 0.035 <= p
                    half = (float(u[on].max()) if on.any() else float(u.min())) + edge
                    table.append((0.42 + 0.58 * p) * half)
                if len(cache) > 32:
                    cache.clear()
                cache[key] = table
            return table
        except Exception as e:
            print(f"\u26F0 a brush's width for the push: {e!r}")
            return None

    def _plough_foot(self, texture):
        """⛰ The brush's own footprint for the push - its swatch, not a circle:
        {'masks': [QImage ...], 'notes': [...], 'bristles': bool, 'aspect': (ax, ay)}.
        A tip: its picture's alpha (a knife's blade, a flat's slab, a filbert);
        bristles: the hairs that touch at each pressure step (_FOOT_STEPS + 1
        masks), closed into the bundle they make. In the stamp's frame: x along
        (cos a, sin a), y across. Made once a brush. None: none to make."""
        key = (id(texture), getattr(texture, 'path', None),
               tuple(sorted((str(k), v if isinstance(v, (int, float, str)) else id(v))
                            for k, v in (getattr(texture, 'hair_params', None) or {}).items())))
        cache = self.__dict__.setdefault('_plough_foot_cache', {})
        got = cache.get(key)
        if got is not None:
            return got
        try:
            import cv2
            import numpy as np
            N = self._FOOT

            def image_of(a):
                a = np.clip(a * 255.0 + 0.5, 0, 255).astype(np.uint8)
                px = np.empty((N, N, 4), np.uint8)
                px[...] = a[..., None]          # (white, premultiplied: the alpha in every channel)
                return QImage(px.data, N, N, 4 * N, QImage.Format_ARGB32_Premultiplied).copy()

            masks = []
            bristles = brushes.is_bristles(texture) and bool(getattr(texture, 'hair_params', None))
            aspect = (1.0, 1.0)
            if bristles:
                hairs = brushes.BristleStroke._make(texture.hair_params)
                u = np.asarray(hairs['u'], np.float64)
                v = np.asarray(hairs['v'], np.float64)
                contact = np.asarray(hairs['contact'], np.float64)
                edge = 0.5 * float(np.max(hairs['thick'])) * (1.0 + 2.0 * float(hairs['soft']))
                S = 4 * N                       # (drawn 4x and shrunk: smooth edges)
                to_px = S / self._FOOT_SPAN
                for i in range(self._FOOT_STEPS + 1):
                    p = i / self._FOOT_STEPS
                    on = contact - 0.035 <= p
                    if not on.any():
                        on = contact <= contact.min() + 1e-9
                    big = np.zeros((S, S), np.uint8)
                    xs = (v[on] + 0.5 * self._FOOT_SPAN) * to_px
                    ys = (u[on] + 0.5 * self._FOOT_SPAN) * to_px
                    r = max(2, int(round(edge * to_px)))
                    for x, y in zip(xs, ys):
                        cv2.circle(big, (int(round(x)), int(round(y))), r, 255, -1)
                    # the hairs side by side are one bundle: closed by about their spacing
                    pts = np.stack([xs, ys], 1).astype(np.float32)
                    hull = cv2.contourArea(cv2.convexHull(pts)) if len(pts) >= 3 else 0.0
                    gap = int(round(1.0 * math.sqrt(max(hull, 1.0) / max(1, int(on.sum())))))
                    if gap > 1:
                        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * gap + 1, 2 * gap + 1))
                        big = cv2.morphologyEx(big, cv2.MORPH_CLOSE, k)
                    small = cv2.resize(big, (N, N), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
                    masks.append(image_of(cv2.GaussianBlur(small, (0, 0), 0.8)))
            else:
                levels = getattr(texture, '_levels', None)
                if not levels:
                    return None
                best = min(levels, key=lambda im: abs(max(im.width(), im.height()) - N))
                tip = best.convertToFormat(QImage.Format_ARGB32_Premultiplied)
                w, h = tip.width(), tip.height()
                a = np.frombuffer(tip.constBits(), np.uint8, count=tip.bytesPerLine() * h).reshape(
                    h, tip.bytesPerLine())[:, :4 * w].reshape(h, w, 4)[..., 3].astype(np.float32) / 255.0
                a = cv2.resize(a, (N, N), interpolation=cv2.INTER_AREA)
                # a grainy tip (chalk, a sponge) pushes as the shape its grains make
                a = np.clip(cv2.GaussianBlur(a, (0, 0), 1.5) * 1.6, 0.0, 1.0)
                masks.append(image_of(a))
                longest = float(max(w, h))
                aspect = (w / longest, h / longest)
            got = {'masks': masks, 'notes': [{'key': None, 'rects': [], 'all': True, 'mip': True}
                                             for _ in masks],
                   'bristles': bristles, 'aspect': aspect}
            if len(cache) > 32:
                cache.clear()
            cache[key] = got
            return got
        except Exception as e:
            print(f"\u26F0 a brush's footprint for the push (a circle instead): {e!r}")
            return None

    def _plough_foot_step(self, foot, s, tv, rad_pic):
        """Where *foot*'s mask lies for stamp *s* (picture px; *tv* picture ->
        the map's px): (mask index, fu, fv, its longest side in map px) - fu, fv
        map px -> the mask's uv (rows of an affine map)."""
        angle = float(s[3]) if len(s) > 3 else 0.0
        ca, sa = math.cos(angle), math.sin(angle)
        if foot['bristles']:
            p = max(0.0, min(1.0, float(s[6]) if len(s) > 6 else 1.0))
            spread = float(s[2]) * (0.42 + 0.58 * p)
            lx = ly = self._FOOT_SPAN * spread
            index = int(round(p * self._FOOT_STEPS))
        else:
            ax, ay = foot['aspect']
            side = 2.0 * rad_pic                # (the tip's longest side, by its touch)
            lx, ly = side * ax, side * ay
            index = 0
        # the mask's x, y edges in the map's px
        ex = (tv.m11() * ca * lx + tv.m21() * sa * lx, tv.m12() * ca * lx + tv.m22() * sa * lx)
        ey = (tv.m11() * -sa * ly + tv.m21() * ca * ly, tv.m12() * -sa * ly + tv.m22() * ca * ly)
        det = ex[0] * ey[1] - ex[1] * ey[0]
        if abs(det) < 1e-9:
            return None
        cx, cy = tv.map(float(s[0]), float(s[1]))
        # uv = inverse([ex ey]) (y - c) + 0.5
        i11, i12, i21, i22 = ey[1] / det, -ey[0] / det, -ex[1] / det, ex[0] / det
        fu = (i11, i12, 0.5 - (i11 * cx + i12 * cy))
        fv = (i21, i22, 0.5 - (i21 * cx + i22 * cy))
        return index, fu, fv, math.hypot(*ex) * 0.5 + math.hypot(*ey) * 0.5

    def _plough_advance(self, gpu, trail):
        """*trail*'s steps since the last on the card's push field (the
        context current): the field's texture, or None."""
        strength = self._plough_strength(trail)
        if strength <= 0.0 or gpu is None or not hasattr(gpu, 'plough_begin'):
            return None
        layer = self.active_layer
        hm = getattr(layer, 'height_map', None)
        if hm is None or hm.get('packed') is None or layer.raster is None:
            return None
        packed = hm['packed']
        notes = (self.__dict__.get('_canvas_notes') or {}).get('canvas') or {}
        hnote = notes.get(packed.cacheKey() >> 32)
        if hnote is None:
            return None
        st = self.__dict__.get('_plough_run')
        if st is None or st['trail'] is not trail:
            self._plough_run = None
            if not gpu.plough_begin(packed.width(), packed.height()):
                return None
            tv = self._layer_tview(layer) * QTransform.fromScale(self._HEIGHT_SCALE, self._HEIGHT_SCALE)
            st = self._plough_run = {'trail': trail, 'done': 0, 'at': None, 'tv': tv, 'layer': layer,
                                     'k': math.sqrt(abs(tv.determinant())) or 1.0, 'packed': packed,
                                     'size': (packed.width(), packed.height())}
        if st['layer'] is not layer or st['size'] != (packed.width(), packed.height()):
            return None             # (the map changed under it: no more pushing in this stroke)
        stamps = trail.stamps
        if len(stamps) > st['done']:
            tex = gpu._layer_texture(packed, hnote)
            image = layer.raster.get('image')
            cnote = notes.get(image.cacheKey() >> 32) if image is not None else None
            ctex = gpu._layer_texture(image, cnote) if cnote is not None else None
            if tex is None or ctex is None:
                return None
            t = min(1.0, self._HEIGHT_STROKE * float(trail.settings.get('body', 100)) / 100.0)
            knife = getattr(trail.texture, 'path', None) == brushes.KNIFE
            level = self._PLOUGH_LEVEL * t * (0.5 if knife else 1.0)
            tv, k = st['tv'], st['k']
            widths = self._plough_widths(trail.texture)
            # (the brush's own swatch, not a circle: _plough_foot)
            foot = None if os.environ.get('OVA_ROUND_PUSH') else self._plough_foot(trail.texture)
            steps = []
            for s in stamps[st['done']:]:
                px, py = tv.map(float(s[0]), float(s[1]))
                if widths is not None and len(s) > 6:
                    # (its hairs' own width, by the pen's pressure: _plough_widths)
                    rad = float(s[2]) * k * max(0.04, widths[int(round(64 * max(0.0, min(1.0, float(s[6])))))])
                else:
                    rad = 0.5 * float(s[2]) * k * self._plough_touch(s)
                place = (self._plough_foot_step(foot, s, tv, 0.5 * float(s[2]) * self._plough_touch(s))
                         if foot is not None else None)
                if place is not None:
                    index, fu, fv, longest = place
                    place = (foot['masks'][index], foot['notes'][index], fu, fv, max(rad, 0.5 * longest))
                if st['at'] is None:
                    st['at'] = (px, py)
                    continue
                ax, ay = st['at']
                d = math.hypot(px - ax, py - ay)
                # (a tenth of the radius: at a quarter every step left a rim of its own,
                # rows of ripples across the stroke - plain under a Blend, which lays no
                # paint over them)
                step = max(1.5, rad / 10.0)
                if d < step:
                    continue
                n = max(1, int(math.ceil(d / step)))
                mx, my = (px - ax) / d, (py - ay) / d
                # (Move: the share of what stands above the level gone over a radius of travel)
                each = 1.0 - (1.0 - strength) ** ((d / n) / max(rad, 1.0))
                for i in range(1, n + 1):
                    # (the brush catches and lets go as it goes: what it takes swells and falls)
                    st['went'] = st.get('went', 0.0) + d / n
                    u = st['went'] / max(rad, 1.0)
                    catch = 0.55 + 0.45 * math.sin(2.1 * u + 1.3 * math.sin(0.77 * u + 0.4)) ** 2 + 0.25 * math.sin(5.3 * u) ** 2
                    t_ = i / n
                    step_foot = None
                    if place is not None:
                        # (the mask moved with the brush between the stamps: its offset along)
                        img, note, fu, fv, rbox = place
                        sx, sy = (px - ax) * (1.0 - t_), (py - ay) * (1.0 - t_)
                        step_foot = (img, note, (fu[0], fu[1], fu[2] + fu[0] * sx + fu[1] * sy),
                                     (fv[0], fv[1], fv[2] + fv[0] * sx + fv[1] * sy), rbox)
                    steps.append((ax + (px - ax) * t_, ay + (py - ay) * t_, mx, my, rad, level,
                                  min(1.0, each * catch), step_foot))
                st['at'] = (px, py)
            st['done'] = len(stamps)
            if steps:
                gpu.plough_steps(tex.textureId(), steps, ctex.textureId(), cover=self._plough_cover(tv))
        return gpu.plough_texture()

    def _plough_cover(self, tv):
        """⛰ The stroke's own paint as it lies now, for the push to go by (gpu_view
        plough_steps' *cover*): the GPU brush's coverage texture and the map's px ->
        its uv - or None (no stroke on the card: the brush's swatch, as before).
        By the swatch alone - the hairs that should touch at this pressure - the
        push scraped a band wider than the hairs really laid (they lag, run dry,
        skip): a gap of scraped paint, then a ridge, beside the stroke."""
        if os.environ.get('OVA_SWATCH_PUSH'):
            return None
        gflat = self.__dict__.get('_gpu_flat')
        to_buf = self.__dict__.get('_stamp_to_screen')
        tid = getattr(gflat, 'overlay_texture_id', None) if gflat is not None else None
        size = getattr(gflat, 'overlay_size', None) if gflat is not None else None
        if not tid or not size or to_buf is None:
            return None
        back, ok = tv.inverted()
        if not ok:
            return None
        if hasattr(gflat, 'wait'):
            gflat.wait()            # (its draws done on the card before the push reads them)
        m = back * to_buf           # the map's px -> picture px -> the stroke buffer's px
        ow, oh = float(size[0]), float(size[1])
        return (int(tid), (m.m11() / ow, m.m21() / ow, m.dx() / ow), (m.m12() / oh, m.m22() / oh, m.dy() / oh))

    def _plough_close(self, trail):
        """The pen is up: *trail*'s last steps on the card, and what its push
        did for memory - {'scrape', 'add', 'corners', 'tex', 'box'}: the share
        of what was there scraped off and the thickness laid (white, their
        alpha; 16 bits), the picture px of their corners, the card's field and
        its box. None: no push."""
        st = self.__dict__.get('_plough_run')
        gpu = self.__dict__.get('_gpu_canvas')
        if st is None or st['trail'] is not trail or gpu is None:
            self._plough_run = None
            return None
        try:
            import numpy as np
            gpu.makeCurrent()
            self._plough_advance(gpu, trail)
            box = gpu.plough_box()
            notes = (self.__dict__.get('_canvas_notes') or {}).get('canvas') or {}
            hnote = notes.get(st['packed'].cacheKey() >> 32)
            if box is None or hnote is None:
                return None
            tex = gpu._layer_texture(st['packed'], hnote)
            # (kept on the card: read back when memory catches up, not now - _plough_read)
            fields = gpu.plough_fields_card(tex.textureId(), box) if tex is not None else None
            if fields is None:
                return None
            inv, ok = st['tv'].inverted()
            if not ok:
                return None
            x0, y0, x1, y1 = box.x(), box.y(), box.x() + box.width(), box.y() + box.height()
            corners = [tuple(inv.map(float(x0), float(y0))), tuple(inv.map(float(x1), float(y0))),
                       tuple(inv.map(float(x0), float(y1)))]
            return {'card_fields': fields, 'card_colour': gpu.plough_colour_card(box), 'corners': corners,
                    'tex': gpu.plough_texture(), 'ctex': gpu.plough_colour_texture(), 'box': QRect(box)}
        except Exception as e:
            print(f"\u26F0 the paint the brush pushed: not kept ({e!r})")
            return None
        finally:
            self._plough_run = None

    def _plough_kept(self, closed):
        """What a mark keeps of _plough_close's: its fields (still on the card
        - _plough_read makes them the images 'scrape' / 'add') and their place."""
        pl = {'card_fields': closed['card_fields'], 'card_colour': closed.get('card_colour'),
              'corners': list(closed['corners'])}
        self.__dict__.setdefault('_plough_unread', []).append(pl)
        return pl

    def _plough_read(self, pl):
        """A mark's push (*pl*) as memory keeps it: its fields read back from
        the card into the images 'scrape' and 'add' (the share of what was there
        scraped off and the thickness laid: white, their alpha; 16 bits), once.
        Done when memory catches up or a save takes it, never at the pen-up.
        False: it has none."""
        if pl.get('scrape') is not None:
            return True
        fbo = pl.pop('card_fields', None)
        cfbo = pl.pop('card_colour', None)
        gpu = self.__dict__.get('_gpu_canvas')
        if fbo is None or gpu is None:
            return False
        try:
            import numpy as np
            gpu.makeCurrent()
            fields = gpu.plough_fields_read(fbo)
            del fbo                                         # (its buffer freed with the context current)

            def image(a):
                v = np.clip(np.rint(a * 65535.0), 0, 65535).astype(np.uint16)
                px = np.ascontiguousarray(np.repeat(v[:, :, None], 4, axis=2))
                h, w = v.shape
                return QImage(px.data, w, h, w * 8, QImage.Format_RGBA64_Premultiplied).copy()

            pl['scrape'], pl['add'] = image(fields[:, :, 0]), image(fields[:, :, 1])
            if cfbo is not None:
                pl['colour'] = gpu.plough_colour_read(cfbo)     # (the paint pushed, its colour)
                del cfbo
            return True
        except Exception as e:
            print(f"\u26F0 the paint a stroke pushed: not read back ({e!r})")
            return False

    def _plough_read_all(self):
        """Every push still on the card read back (memory catching up, a save)."""
        pending, self._plough_unread = self.__dict__.get('_plough_unread') or [], []
        for pl in pending:
            self._plough_read(pl)

    def _lay_plough_colour(self, painter, pl, tview):
        """⛰ The paint a stroke pushed (*pl*'s 'colour', premultiplied, see
        _plough_read) laid over a layer's colour, as the card did at its pen-up."""
        try:
            if not self._plough_read(pl) or pl.get('colour') is None:
                return
            colour = pl['colour']
            (x0, y0), (x1, y1), (x2, y2) = [(float(c[0]), float(c[1])) for c in pl['corners'][:3]]
            w, h = max(1, colour.width()), max(1, colour.height())
            to_pic = QTransform((x1 - x0) / w, (y1 - y0) / w, (x2 - x0) / h, (y2 - y0) / h, x0, y0)
            world = painter.worldTransform()
            painter.save()
            painter.resetTransform()
            painter.setTransform(to_pic * tview * world)
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            painter.drawImage(0, 0, colour)
            painter.restore()
        except Exception as e:
            print(f"\u26F0 a stroke's pushed paint (its colour) not laid: {e!r}")

    def _lay_plough(self, painter, pl, tview):
        """⛰ What a stroke's push did (*pl*, see _plough_close) laid on a
        thickness map: the share scraped off taken out, the paint pushed laid."""
        try:
            if not self._plough_read(pl):
                return
            scrape, add = pl['scrape'], pl['add']
            (x0, y0), (x1, y1), (x2, y2) = [(float(c[0]), float(c[1])) for c in pl['corners'][:3]]
            w, h = max(1, scrape.width()), max(1, scrape.height())
            to_pic = QTransform((x1 - x0) / w, (y1 - y0) / w, (x2 - x0) / h, (y2 - y0) / h, x0, y0)
            world = painter.worldTransform()
            painter.save()
            painter.resetTransform()
            painter.setTransform(to_pic * tview * world)
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            painter.setCompositionMode(QPainter.CompositionMode_DestinationOut)
            painter.drawImage(0, 0, scrape)
            painter.setCompositionMode(QPainter.CompositionMode_Plus)
            painter.drawImage(0, 0, add)
            painter.restore()
        except Exception as e:
            print(f"\u26F0 a stroke's pushed paint not laid: {e!r}")
