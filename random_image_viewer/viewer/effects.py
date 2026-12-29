"""The picture effects: curves, values, colour groups, objects, toon, form lines, edges, grain.

A part of the main window (RandomImageViewer inherits EffectsMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import math
import random
import time

from PySide6.QtGui import QPixmap, QPainter, QColor, QImage
from PySide6.QtCore import Qt, QTimer, QRectF
from random_image_viewer import look
from random_image_viewer.viewer.window_parts import Stroke


class EffectsMixin:
    def _build_channel_lut(self, np, black, white, gamma_slider):
        """Build a 256-entry uint8 levels LUT for one channel.

        Classical levels: remap [black, white] -> [0, 255] then apply a midtone
        (gamma) curve. ``gamma_slider`` is -100..100 (0 = neutral); positive
        brightens midtones, negative darkens them.
        """
        black = max(0, min(254, int(black)))
        white = max(black + 1, min(255, int(white)))
        x = np.arange(256, dtype=np.float32)
        t = np.clip((x - black) / float(white - black), 0.0, 1.0)
        # Map slider to gamma exponent in [0.25, 4.0]; neutral at 1.0
        gamma = 2.0 ** (float(gamma_slider) / 50.0)
        t = np.power(t, 1.0 / gamma)
        return np.clip(t * 255.0 + 0.5, 0, 255).astype(np.uint8)

    def apply_curves(self, pixmap):
        """Apply the classical per-channel curves (levels) effect.

        Builds a 256-entry LUT for master + each RGB channel and applies them
        (master first, then per-channel) via numpy. Returns a new QPixmap. If
        the effect is disabled or numpy is unavailable, returns ``pixmap``.
        """
        try:
            if not pixmap or pixmap.isNull() or not self.curves_enabled:
                return pixmap

            opacity = max(0, min(100, int(self.curves_opacity))) / 100.0
            if opacity <= 0.0:
                return pixmap  # fully transparent effect = original

            import numpy as np
            master = self._build_channel_lut(
                np, self.curves_black["master"], self.curves_white["master"],
                self.curves_gamma["master"])
            channel_luts = []
            for ch in ("r", "g", "b"):
                ch_lut = self._build_channel_lut(
                    np, self.curves_black[ch], self.curves_white[ch],
                    self.curves_gamma[ch])
                # Apply master first, then the channel curve
                channel_luts.append(ch_lut[master])

            # Identity fast-path: nothing to do
            identity = np.arange(256, dtype=np.uint8)
            if all(np.array_equal(l, identity) for l in channel_luts):
                return pixmap

            image = pixmap.toImage()
            if image.isNull():
                return pixmap
            if image.format() != QImage.Format.Format_RGBA8888:
                image = image.convertToFormat(QImage.Format.Format_RGBA8888)

            w, h = image.width(), image.height()
            bpl = image.bytesPerLine()
            ptr = image.constBits()
            buf = bytes(ptr)[: bpl * h]
            arr = np.frombuffer(buf, dtype=np.uint8).reshape(h, bpl)[:, : w * 4].reshape(h, w, 4)

            out = arr.copy()
            out[:, :, 0] = channel_luts[0][arr[:, :, 0]]
            out[:, :, 1] = channel_luts[1][arr[:, :, 1]]
            out[:, :, 2] = channel_luts[2][arr[:, :, 2]]
            # Alpha (index 3) left unchanged

            # Blend the curve result with the original by opacity
            if opacity < 1.0:
                orig = arr[:, :, :3].astype(np.float32)
                curved = out[:, :, :3].astype(np.float32)
                blended = orig * (1.0 - opacity) + curved * opacity
                out[:, :, :3] = np.clip(blended + 0.5, 0, 255).astype(np.uint8)

            out = np.ascontiguousarray(out)
            result = QImage(out.tobytes(), w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
            return QPixmap.fromImage(result)
        except Exception as e:
            print(f"apply_curves error: {e}")
            return pixmap

    def _blend_effect(self, original, effected, opacity):
        """Cross-fade *effected* back over *original* at *opacity* (0-100).

        Lets an effect sit as a layer over the untouched image the way LUT
        strength already works, so a value study or colour flattening can be
        dialled back instead of being all-or-nothing. Returns *effected*
        unchanged at 100, *original* at 0, and a blend in between.
        """
        try:
            o = max(0, min(100, int(opacity)))
            if o >= 100 or effected is original:
                return effected
            if o <= 0:
                return original
            if (not original or original.isNull()
                    or not effected or effected.isNull()):
                return effected
            if original.size() != effected.size():
                return effected

            import numpy as np

            def _rgba(pix):
                img = pix.toImage()
                if img.format() != QImage.Format.Format_RGBA8888:
                    img = img.convertToFormat(QImage.Format.Format_RGBA8888)
                w, h = img.width(), img.height()
                bpl = img.bytesPerLine()
                buf = bytes(img.constBits())[: bpl * h]
                return np.frombuffer(buf, np.uint8).reshape(h, bpl)[:, : w * 4].reshape(h, w, 4)

            base = _rgba(original)
            top = _rgba(effected)
            if base.shape != top.shape:
                return effected

            a = o / 100.0
            out = np.empty_like(top)
            # Colour blends; alpha follows the effect so transparency survives.
            out[:, :, :3] = np.rint(
                base[:, :, :3].astype(np.float32) * (1.0 - a)
                + top[:, :, :3].astype(np.float32) * a).astype(np.uint8)
            out[:, :, 3] = top[:, :, 3]
            out = np.ascontiguousarray(out)
            h, w = out.shape[:2]
            blended = QImage(out.tobytes(), w, h, w * 4,
                             QImage.Format.Format_RGBA8888).copy()
            return QPixmap.fromImage(blended)
        except Exception as e:
            print(f"_blend_effect error: {e}")
            return effected

    def apply_value_filter(self, pixmap):
        """◑ Values: the picture in N grey values (a value study).

        'true' (True values): each pixel's perceived lightness - CIE L* of
        its real luminance (the sRGB curve undone first) - to the nearest of
        the palette's ◐ Values greys (value_scale: N steps even in L*), so
        an area here is exactly one of those swatches, numbered alike.
        'luma' (Luma bands): the quick way it always was - Rec. 709 weights
        on the stored (gamma) RGB, N even bands to N even greys; saturated
        reds and blues come out one or two values too dark there.
        With value_numbers each area large enough gets its number (1 =
        black). Returns a new pixmap; *pixmap* unchanged when off.
        """
        try:
            if not pixmap or pixmap.isNull() or not self.value_filter_enabled:
                return pixmap
            if int(self.value_filter_opacity) <= 0:
                return pixmap  # fully transparent effect = original, skip the work
            n = max(2, min(10, int(self.value_levels)))

            import numpy as np
            image = pixmap.toImage()
            if image.isNull():
                return pixmap
            if image.format() not in (QImage.Format.Format_ARGB32, QImage.Format.Format_RGB32,
                                      QImage.Format.Format_ARGB32_Premultiplied):
                image = image.convertToFormat(QImage.Format.Format_ARGB32)

            w, h = image.width(), image.height()
            bpl = image.bytesPerLine()
            # Read in place (BGRA bytes), no copy of the whole frame.
            arr = np.frombuffer(image.constBits(), dtype=np.uint8,
                                count=bpl * h).reshape(h, bpl)[:, : w * 4].reshape(h, w, 4)
            bands = self._value_bands(arr, n, np)
            tones = self._value_tones(n, np)
            quantized = np.ascontiguousarray(tones[bands])
            out = QImage(quantized.data, w, h, w, QImage.Format.Format_Grayscale8).copy()
            if self.value_numbers:
                out = out.convertToFormat(QImage.Format.Format_RGB32)
                self._draw_value_numbers(out, bands, tones, np)
            return self._blend_effect(pixmap, QPixmap.fromImage(out),
                                      self.value_filter_opacity)
        except Exception as e:
            print(f"apply_value_filter error: {e}")
            return pixmap

    def _value_tones(self, n, np):
        """The N greys (uint8) the values are shown in, darkest first."""
        if self.value_filter_mode == 'luma':
            return np.linspace(0, 255, n, dtype=np.uint8)
        from random_image_viewer.widgets.snapped_palette_window import value_scale
        return np.array([int(hex_[1:3], 16) for hex_, _l in value_scale(n)], np.uint8)


    def _value_bands(self, arr, n, np):
        """(h, w) uint8: each pixel's value, 0 (black) .. n-1, from BGRA *arr*."""
        h, w = arr.shape[:2]
        try:
            import cv2
        except Exception:
            cv2 = None
        if self.value_filter_mode == 'luma':
            table = np.clip(np.arange(256) * n // 256, 0, n - 1).astype(np.uint8)
            if cv2 is not None:
                # Two OpenCV passes: the float arrays channel by channel took
                # ~70 ms a full-screen frame, on every redraw while painting.
                lum = cv2.transform(arr, np.array([[0.0722, 0.7152, 0.2126, 0.0]], np.float32))
                return np.ascontiguousarray(cv2.LUT(lum, table).reshape(h, w))
            lum = (0.0722 * arr[:, :, 0] + 0.7152 * arr[:, :, 1]
                   + 0.2126 * arr[:, :, 2]).astype(np.uint8)
            return table[lum]
        kept = self.__dict__.get('_value_tables')
        if kept is None or kept[0] != n:
            c = np.arange(256, dtype=np.float64) / 255.0
            light = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
            to_light = np.round(light * 65535).astype(np.uint16)       # sRGB -> light, 16 bit
            y = np.arange(65536, dtype=np.float64) / 65535.0
            lstar = np.where(y > 216 / 24389, 116.0 * np.cbrt(y) - 16.0, y * 24389 / 27)
            # the nearest of the N values (even steps of L*), as the swatches
            band = np.clip(np.rint(lstar * (n - 1) / 100.0), 0, n - 1).astype(np.uint8)
            kept = self._value_tables = (n, to_light, band)
        _n, to_light, band = kept
        weights = (0.0722, 0.7152, 0.2126)              # B, G, R (Rec. 709, on light)
        if cv2 is not None:
            # in 16-bit integers: ~35 ms a 2400 x 1500 frame (as floats ~110)
            y = cv2.transform(cv2.LUT(arr, to_light),
                              np.array([[*weights, 0.0]], np.float32)).reshape(h, w)
        else:
            light = to_light[arr[..., :3]].astype(np.float32)
            y = np.clip(light @ np.array(weights, np.float32) + 0.5, 0, 65535).astype(np.uint16)
        return band[y]

    def _draw_value_numbers(self, out, bands, tones, np):
        """◑ Numbers: each value area gets its number, 1 = black - the
        palette's ◐ Values numbering. Into *out* (the size of *bands*)."""
        inks = {v: (str(v + 1), int(tones[v]) > 128) for v in range(len(tones))}
        self._draw_area_numbers(out, bands, inks, np)

    def _numbers_map(self, labels, np):
        """(small uint8 copy of *labels*, its scale) - specks cleaned away."""
        import cv2
        h, w = labels.shape
        scale = min(1.0, float(self._NUMBERS_MAX_SIDE) / max(w, h))
        sw, sh = max(1, round(w * scale)), max(1, round(h * scale))
        small = cv2.resize(np.ascontiguousarray(labels.astype(np.uint8)), (sw, sh),
                           interpolation=cv2.INTER_NEAREST)
        return cv2.medianBlur(small, 5), scale

    def _draw_area_numbers(self, out, labels, inks, np, small=None):
        """Numbers on areas: each connected area of one label (big enough to
        hold one) gets *inks*[label] = (text, dark ink?) at its most inward
        point. *labels*: (h, w) the size of *out*, or *small* = (copy, scale)
        made already. Not on a live piece (a stroke under the effects: only
        a bit of the view goes through them - see _show_live_with_effects)."""
        if self.__dict__.get('_fx_piece'):
            return
        import cv2
        if small is None:
            small, scale = self._numbers_map(labels, np)
        else:
            small, scale = small
        w, h = out.width(), out.height()
        font_px = max(7, round(max(w, h) / 100.0))      # small: a note on the area, not a label
        reach = max(3.0, font_px * 0.75 * scale)        # room a number needs, on the copy
        spots = []
        for v in np.unique(small):
            if int(v) not in inks:
                continue
            mask = (small == v).astype(np.uint8)
            count, found, stats, _c = cv2.connectedComponentsWithStats(mask, connectivity=4)
            if count <= 1:
                continue
            # (a border of 0 round it: outside the picture counts as an edge,
            # or the numbers sat on the picture's rim)
            dist = cv2.distanceTransform(cv2.copyMakeBorder(mask, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0),
                                         cv2.DIST_L2, 3)[1:-1, 1:-1]
            order = np.argsort(-stats[1:, cv2.CC_STAT_AREA])[:60] + 1
            for lab in order:
                if stats[lab, cv2.CC_STAT_AREA] < reach * reach * 3:
                    break
                x0, y0 = stats[lab, cv2.CC_STAT_LEFT], stats[lab, cv2.CC_STAT_TOP]
                bw, bh = stats[lab, cv2.CC_STAT_WIDTH], stats[lab, cv2.CC_STAT_HEIGHT]
                d = np.where(found[y0:y0 + bh, x0:x0 + bw] == lab, dist[y0:y0 + bh, x0:x0 + bw], 0)
                at = np.unravel_index(int(np.argmax(d)), d.shape)
                if d[at] < reach:
                    continue        # too thin for a number
                spots.append((int(v), (x0 + at[1] + 0.5) / scale, (y0 + at[0] + 0.5) / scale))
        if not spots:
            return
        p = QPainter(out)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        font = p.font()
        font.setPixelSize(font_px)
        font.setBold(True)
        p.setFont(font)
        box = font_px * 3
        for v, x, y in spots:
            text, dark = inks[v]
            p.setPen(QColor(0, 0, 0) if dark else QColor(255, 255, 255))
            p.drawText(QRectF(x - box / 2, y - box / 2, box, box), Qt.AlignCenter, text)
        p.end()

    @staticmethod
    def _rgb_lstar(rgb, np):
        """CIE L* of (n, 3) sRGB 0..255."""
        c = np.asarray(rgb, np.float64) / 255.0
        light = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
        y = light @ np.array([0.2126, 0.7152, 0.0722])
        return np.where(y > 216 / 24389, 116.0 * np.cbrt(y) - 16.0, y * 24389 / 27)

    def _group_swatches_set(self, key, colors):
        """The numbered colours of an effect (🎨 color groups / 🧩 object
        groups) for the palette panel's rows; [] or None takes the row away.
        Pushed to the panel after the frame (not from inside the effect)."""
        rows = self.__dict__.setdefault('_group_swatches', {})
        colors = list(colors or [])
        if rows.get(key, []) == colors:
            return
        if colors:
            rows[key] = colors
        else:
            rows.pop(key, None)
        QTimer.singleShot(0, self._push_group_swatches)

    def _push_group_swatches(self):
        """The palette panel's numbered rows: the group effects on now, then
        the ones a 📸 snapshot kept on its layer (see _keep_group_palette)."""
        win = getattr(self, '_snap_palette_window', None)
        if win is None:
            return
        rows = self.__dict__.get('_group_swatches', {})
        out = [(self._GROUP_ROW_TITLES[k], rows[k])
               for k in self._GROUP_ROW_EFFECT if rows.get(k)]
        for layer in getattr(self, 'layers', []):
            for title, colors in getattr(layer, 'palette', None) or []:
                if colors:
                    out.append((f"📸 {layer.name} · {title}", list(colors)))
        win.set_group_rows(out)

    def _keep_group_palette(self, layer):
        """📸 A snapshot / 📸✨ study of the view with 🎨 color groups or 🧩
        object groups on: their numbered colours kept with the new *layer*,
        so the numbers it shows still have their palette once the effect is
        off. They go when the layer goes (and are saved in the 💼 project)."""
        rows = self.__dict__.get('_group_swatches', {})
        kept = []
        for key, effect in self._GROUP_ROW_EFFECT.items():
            on = getattr(self, self._EFFECT_ENABLED_ATTR[effect], False)
            if on and rows.get(key):
                kept.append((self._GROUP_ROW_TITLES[key], list(rows[key])))
        layer.palette = kept
        if kept:
            self._push_group_swatches()
        return bool(kept)

    @staticmethod
    def _hex_of(rgb):
        r, g, b = (int(max(0, min(255, round(float(c))))) for c in rgb[:3])
        return f"#{r:02x}{g:02x}{b:02x}"

    def _numbers_small_of(self, labels, number_of, np):
        """The (copy, scale) for _draw_area_numbers from int *labels* mapped
        through *number_of* (label -> its number's index)."""
        import cv2
        h, w = labels.shape
        scale = min(1.0, float(self._NUMBERS_MAX_SIDE) / max(w, h))
        sw, sh = max(1, round(w * scale)), max(1, round(h * scale))
        ys = np.minimum(((np.arange(sh) + 0.5) * h / sh).astype(np.int64), h - 1)
        xs = np.minimum(((np.arange(sw) + 0.5) * w / sw).astype(np.int64), w - 1)
        small = labels[ys[:, None], xs[None, :]]        # nearest, the labels as they are
        small = number_of[np.clip(small, 0, len(number_of) - 1)].astype(np.uint8)
        return cv2.medianBlur(small, 5), scale

    def _color_groups_numbered(self, qout, color_img, palette, np):
        """\U0001f3a8 Color groups' colours, numbered dark to light (1 = darkest):
        a row in the palette panel, and - Numbers on - each colour field
        labelled with its number."""
        palette = np.asarray(palette, np.float64)
        lstar = self._rgb_lstar(np.clip(palette, 0, 255), np)
        order = np.argsort(lstar)                       # darkest first
        rank = np.empty(len(order), np.int64)
        rank[order] = np.arange(len(order))
        if not self.__dict__.get('_fx_piece'):
            self._group_swatches_set('color_groups', [self._hex_of(palette[i]) for i in order])
        if not self.color_numbers:
            return
        import cv2
        h, w = color_img.shape[:2]
        scale = min(1.0, float(self._NUMBERS_MAX_SIDE) / max(w, h))
        sw, sh = max(1, round(w * scale)), max(1, round(h * scale))
        small = cv2.resize(np.ascontiguousarray(color_img), (sw, sh), interpolation=cv2.INTER_NEAREST)
        d = ((small.reshape(-1, 1, 3).astype(np.float32) - palette[None, :, :].astype(np.float32)) ** 2).sum(2)
        small = rank[np.argmin(d, axis=1)].reshape(sh, sw).astype(np.uint8)
        inks = {int(rank[i]): (str(int(rank[i]) + 1), bool(lstar[i] > 55)) for i in range(len(palette))}
        self._draw_area_numbers(qout, None, inks, np, small=(cv2.medianBlur(small, 5), scale))

    def _object_families(self, labels, flat_labels, count, rgb, np, k=None):
        """\U0001f9e9 The objects' own colours gathered into a few families (k-means
        on their mean colours, weighted by size), numbered dark to light: a
        row in the palette panel, and (number index per object, inks,
        family colours dark to light (n, 3)) for the numbers and the 🎨
        Colors limit. *k*: how many families (default _OBJECT_FAMILIES).
        None when there is nothing to number."""
        sizes = np.bincount(flat_labels, minlength=count).astype(np.float64)
        keep = sizes > 0
        if not keep.any():
            return None
        means = np.zeros((count, 3), np.float64)
        for c in range(3):
            means[:, c] = np.bincount(flat_labels, weights=rgb[:, :, c].ravel().astype(np.float64),
                                      minlength=count) / np.maximum(sizes, 1)
        # a sample where each object counts by its size (at least once)
        reps = np.where(keep, np.maximum(1, np.rint(sizes / sizes.sum() * 4000)), 0).astype(np.int64)
        sample = np.repeat(means, reps, axis=0).astype(np.float32)
        k = int(min(k or self._OBJECT_FAMILIES, int(keep.sum())))
        centres = np.asarray(self._kmeans_palette(sample, k, np), np.float64)
        lstar = self._rgb_lstar(np.clip(centres, 0, 255), np)
        order = np.argsort(lstar)
        rank = np.empty(len(order), np.int64)
        rank[order] = np.arange(len(order))
        d = ((means[:, None, :] - centres[None, :, :]) ** 2).sum(2)
        fam_of = rank[np.argmin(d, axis=1)]
        if not self.__dict__.get('_fx_piece'):
            self._group_swatches_set('object_groups', [self._hex_of(centres[i]) for i in order])
        inks = {int(rank[i]): (str(int(rank[i]) + 1), bool(lstar[i] > 55)) for i in range(len(centres))}
        return fam_of, inks, centres[order]

    def _kmeans_palette(self, sample, k, np, iters=8, start=None):
        """Compute ``k`` dominant colours from ``sample`` (N,3) via k-means.

        Uses k-means++ seeding for stable, representative centres and a few
        Lloyd iterations. Returns a (k,3) float32 array of palette colours.

        *start*: the palette so far (k, 3) - the centres begin there instead,
        so a little new paint moves the colours a little. Seeded afresh, one
        more stroke could reshuffle the whole palette and strokes far from it
        jumped to another colour. A colour with nothing near it stays.
        """
        n = sample.shape[0]
        if k >= n:
            return sample.astype(np.float32)
        if start is not None and len(start) == k:
            centers = np.array(start, np.float32)
            for _ in range(iters):
                d = np.sum((sample[:, None, :] - centers[None, :, :]) ** 2, axis=2)
                labels = np.argmin(d, axis=1)
                moved = False
                for j in range(k):
                    pts = sample[labels == j]
                    if pts.shape[0] > 0:
                        nc = pts.mean(axis=0)
                        if not np.allclose(nc, centers[j]):
                            centers[j] = nc
                            moved = True
                if not moved:
                    break
            return centers
        rng = np.random.default_rng(12345)
        centers = np.empty((k, 3), np.float32)
        centers[0] = sample[rng.integers(0, n)]
        closest = np.sum((sample - centers[0]) ** 2, axis=1)
        for i in range(1, k):
            total = float(closest.sum())
            if total <= 1e-12:
                centers[i] = sample[rng.integers(0, n)]
            else:
                idx = int(rng.choice(n, p=closest / total))
                centers[i] = sample[idx]
            dist = np.sum((sample - centers[i]) ** 2, axis=1)
            closest = np.minimum(closest, dist)
        for _ in range(iters):
            d = np.sum((sample[:, None, :] - centers[None, :, :]) ** 2, axis=2)
            labels = np.argmin(d, axis=1)
            moved = False
            for j in range(k):
                pts = sample[labels == j]
                if pts.shape[0] > 0:
                    nc = pts.mean(axis=0)
                    if not np.allclose(nc, centers[j]):
                        centers[j] = nc
                        moved = True
            if not moved:
                break
        return centers.astype(np.float32)

    def _box_blur_2d(self, a, radius, np):
        """Fast separable box blur of a 2-D float array via cumulative sums.

        Edge pixels are normalised by the actual (clipped) window size, so
        borders stay correct. O(n) regardless of ``radius``. Returns a new
        float32 array of the same shape.
        """
        r = int(radius)
        if r < 1:
            return a
        a = a.astype(np.float32, copy=False)
        h, w = a.shape
        # Horizontal pass
        cs = np.cumsum(a, axis=1)
        cs = np.concatenate([np.zeros((h, 1), np.float32), cs], axis=1)
        left = np.clip(np.arange(w) - r, 0, w)
        right = np.clip(np.arange(w) + r + 1, 0, w)
        horiz = (cs[:, right] - cs[:, left]) / (right - left).astype(np.float32)[None, :]
        # Vertical pass
        cs2 = np.cumsum(horiz, axis=0)
        cs2 = np.concatenate([np.zeros((1, w), np.float32), cs2], axis=0)
        top = np.clip(np.arange(h) - r, 0, h)
        bot = np.clip(np.arange(h) + r + 1, 0, h)
        out = (cs2[bot, :] - cs2[top, :]) / (bot - top).astype(np.float32)[:, None]
        return out

    def _smooth_color_fields(self, color_img, palette_u8, radius, np):
        """Round jagged quantised boundaries into smooth curves.

        Runs a soft majority (mode) filter: each palette colour's membership
        mask is box-blurred, then every pixel takes whichever colour wins
        locally. This removes single-pixel stair-stepping at field edges while
        preserving the flat colour fields. Returns a new (h,w,3) uint8 array.
        """
        r = max(1, int(radius))
        h, w, _ = color_img.shape
        best_score = None
        best_idx = np.zeros((h, w), np.int32)
        for k in range(palette_u8.shape[0]):
            mask = np.all(color_img == palette_u8[k], axis=2).astype(np.float32)
            if not mask.any():
                continue
            blurred = self._box_blur_2d(mask, r, np)
            if best_score is None:
                best_score = blurred
                best_idx[:] = k
            else:
                better = blurred > best_score
                best_idx[better] = k
                np.maximum(best_score, blurred, out=best_score)
        return palette_u8[best_idx]

    def _upstream_tone_signature(self):
        """Identity of every stage that alters pixels before Color Groups runs.

        The colour palette is cached per image so that video and GIF frames
        keep the same flat colours instead of flickering frame to frame. That
        makes the key's contents load-bearing: anything that re-tones the
        picture upstream — LUT, the grayscale/contrast/gamma sliders, curves,
        the value filter — has to appear here, or the palette would keep being
        reused from the pre-adjustment version of the image.
        """
        lut = f"{int(self.lut_enabled)}.{self.current_lut_name}.{self.lut_strength}"
        enh = f"{self.grayscale_value}.{self.contrast_value}.{self.gamma_value}"
        vf = (f"{int(self.value_filter_enabled)}.{self.value_levels}"
              f".{self.value_filter_opacity}{self._value_filter_sig()}")
        return f"{lut}|{enh}|{self._curves_signature()}|{vf}"

    def _value_filter_sig(self):
        return f"{self.value_filter_mode}{int(self.value_numbers)}"

    def _numbers_sig(self):
        return f"n{int(self.color_numbers)}{int(self.object_numbers)}"

    def apply_color_groups(self, pixmap):
        """Reduce the image to N dominant colours sampled from the image itself.

        Builds a small palette via numpy k-means on a downsampled colour
        sample, then maps every pixel to its nearest palette colour, producing
        flat colour fields (a "colour map" of the image). ``color_groups_count``
        sets the number of colours (2-32); ``color_groups_field`` optionally
        pre-smooths the image to merge small regions into larger fields
        (0 = off). Alpha is preserved. Returns ``pixmap`` unchanged if disabled
        or numpy is unavailable.
        """
        try:
            if not pixmap or pixmap.isNull() or not self.color_groups_enabled:
                return pixmap
            if int(self.color_groups_opacity) <= 0:
                return pixmap  # fully transparent effect = original, skip the work
            n = max(2, min(32, int(self.color_groups_count)))
            field = max(0, min(20, int(self.color_groups_field)))

            import numpy as np
            image = pixmap.toImage()
            if image.isNull():
                return pixmap
            if image.format() != QImage.Format.Format_RGBA8888:
                image = image.convertToFormat(QImage.Format.Format_RGBA8888)

            w, h = image.width(), image.height()
            if w < 1 or h < 1:
                return pixmap
            bpl = image.bytesPerLine()
            ptr = image.constBits()
            buf = bytes(ptr)[: bpl * h]
            arr = np.frombuffer(buf, dtype=np.uint8).reshape(h, bpl)[:, : w * 4].reshape(h, w, 4)

            rgb = arr[:, :, :3].astype(np.float32)
            alpha = arr[:, :, 3].copy()

            # Optional field-size pre-smoothing: a smooth separable box blur
            # (not block averaging) so colour fields merge with soft, curved
            # boundaries instead of hard pixel-art blocks. Two passes approximate
            # a Gaussian for extra smoothness.
            work = rgb
            if field > 0:
                radius = max(1, int(field))
                gpu = getattr(self, 'gpu_processor', None)
                blurred = gpu.box_blur_rgb_gpu(rgb, radius, 2) if gpu is not None else None
                work = blurred if blurred is not None else np.empty_like(rgb)
                for c in (range(3) if blurred is None else ()):
                    ch = self._box_blur_2d(rgb[:, :, c], radius, np)
                    ch = self._box_blur_2d(ch, radius, np)
                    work[:, :, c] = ch

            # Build palette from a downsampled colour sample (speed), with cache.
            flat = work.reshape(-1, 3)
            # What is painted under the effects is part of the picture here:
            # without it the palette came from the picture before any paint
            # and every stroke was forced into its colours.
            cache_key = (self.current_image, n, field, w, h,
                         self._upstream_tone_signature(),
                         getattr(self, '_effect_content_sig', None))
            # Painting under the effects, the changed piece alone runs through
            # them: it keeps the palette of the whole view (see
            # _show_live_with_effects) - its own would be a different one.
            palette = getattr(self, '_fx_palette_pin', None)
            if palette is None:
                palette = self._color_palette_cache.get(cache_key)
            if palette is None:
                max_samples = 20000
                if flat.shape[0] > max_samples:
                    idx = np.linspace(0, flat.shape[0] - 1, max_samples).astype(np.int64)
                    sample = flat[idx]
                else:
                    sample = flat
                k = min(n, sample.shape[0])
                # The same picture and settings as the palette before (only
                # the paint or the view changed): carry on from it.
                warm_key = (self.current_image, n, field, self._upstream_tone_signature())
                warm = getattr(self, '_palette_warm', None)
                if warm is None:
                    warm = self._palette_warm = {}
                palette = self._kmeans_palette(sample, k, np, start=warm.get(warm_key))
                if len(warm) > 12:
                    warm.clear()
                warm[warm_key] = palette
                if len(self._color_palette_cache) > 12:
                    self._color_palette_cache.clear()
                self._color_palette_cache[cache_key] = palette
            self._fx_palette_last = palette

            # Quantize to the palette and (when a field size is set) smooth the
            # colour fields. Prefer a single GPU pass — the majority smoothing
            # is far too slow on the CPU. Fall back to numpy when unavailable.
            smooth_radius = max(1, field // 2) if field > 0 else 0
            color_img = None
            gpu = getattr(self, 'gpu_processor', None)
            if gpu is not None:
                gpu_res = gpu.color_groups_gpu(flat, palette, w, h, smooth_radius)
                if gpu_res is not None:
                    color_img = gpu_res.reshape(h, w, 3)

            if color_img is None:
                # CPU fallback: chunked nearest-colour assignment...
                labels = np.empty(flat.shape[0], np.int64)
                chunk = 1 << 20
                for start in range(0, flat.shape[0], chunk):
                    seg = flat[start:start + chunk]
                    d = np.sum((seg[:, None, :] - palette[None, :, :]) ** 2, axis=2)
                    labels[start:start + chunk] = np.argmin(d, axis=1)
                color_img = np.clip(palette[labels].reshape(h, w, 3), 0, 255).astype(np.uint8)
                # ...then round jagged boundaries into smooth curves.
                if smooth_radius > 0:
                    palette_u8 = np.clip(np.rint(palette), 0, 255).astype(np.uint8)
                    color_img = self._smooth_color_fields(color_img, palette_u8, smooth_radius, np)

            out = np.empty((h, w, 4), np.uint8)
            out[:, :, :3] = color_img
            out[:, :, 3] = alpha
            out = np.ascontiguousarray(out)
            qout = QImage(out.tobytes(), w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
            self._color_groups_numbered(qout, color_img, palette, np)
            return self._blend_effect(pixmap, QPixmap.fromImage(qout),
                                      self.color_groups_opacity)
        except Exception as e:
            print(f"apply_color_groups error: {e}")
            return pixmap

    def _seed_regions(self, small_rgb, cv2, np):
        """Split ``small_rgb`` into connected patches of near-identical colour.

        Quantizes to a small k-means palette (via a 32³ colour-cube lookup, so
        the per-pixel step is a table index rather than a distance search), then
        runs connected components per palette colour. Two objects sharing a
        colour therefore land in different patches — the cryptomatte-style
        spatial separation that Color Groups can't make. Returns an (h,w) int32
        label image with ids ``1..n`` and the patch count.
        """
        h, w = small_rgb.shape[:2]
        flat = small_rgb.reshape(-1, 3).astype(np.float32)
        max_samples = 20000
        if flat.shape[0] > max_samples:
            idx = np.linspace(0, flat.shape[0] - 1, max_samples).astype(np.int64)
            sample = np.ascontiguousarray(flat[idx])
        else:
            sample = flat
        k = int(min(self._OBJECT_SEED_COLORS, sample.shape[0]))
        criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 8, 1.0)
        # Fixed seed: k-means++ is randomised, and an unseeded run would give a
        # slightly different segmentation every time the image is re-rendered.
        cv2.setRNGSeed(12345)
        _, _, centers = cv2.kmeans(sample, k, None, criteria, 1, cv2.KMEANS_PP_CENTERS)

        # Nearest palette colour for every cell of a 5-bit RGB cube, then one
        # fancy-index to label the image.
        grid = np.arange(32, dtype=np.float32) * 8.0 + 4.0
        cube = np.stack(np.meshgrid(grid, grid, grid, indexing='ij'), axis=-1).reshape(-1, 3)
        cube_lut = np.argmin(((cube[:, None, :] - centers[None, :, :]) ** 2).sum(axis=2), axis=1)
        codes = (((small_rgb[:, :, 0] >> 3).astype(np.int32) << 10)
                 | ((small_rgb[:, :, 1] >> 3).astype(np.int32) << 5)
                 | (small_rgb[:, :, 2] >> 3).astype(np.int32))
        quantized = cube_lut[codes]

        quantized = quantized.astype(np.uint8)
        labels = np.zeros((h, w), np.int32)
        offset = 0
        for i in range(k):
            # cv2.compare gives the 0/255 mask connectedComponents wants without
            # a Python-level boolean pass over the image.
            mask = cv2.compare(quantized, i, cv2.CMP_EQ)
            n_comp, comp = cv2.connectedComponents(mask, connectivity=4)
            if n_comp <= 1:
                continue
            # Masked add writes only this colour's pixels, leaving the rest.
            cv2.add(labels, comp + offset, dst=labels, mask=mask)
            offset += n_comp - 1
        return labels, offset

    def _merge_similar_neighbors(self, labels, count, source, tol, np):
        """Agglomerate touching patches whose colours are close (< ``tol``).

        This is what turns quantization patches back into objects: a shaded
        surface arrives as a stack of thin bands, and merging neighbours by
        colour distance walks along it until a real edge stops the chain, while
        a genuinely different object beside it stays separate. Merges are taken
        cheapest-first and re-checked against the running cluster mean, so one
        object never swallows the frame. Returns a densely relabelled map and
        the new count.
        """
        flat = labels.ravel()
        sizes = np.bincount(flat, minlength=count + 1).astype(np.float64)
        sums = np.empty((count + 1, 3), np.float64)
        for c in range(3):
            sums[:, c] = np.bincount(flat, weights=source[:, :, c].ravel().astype(np.float64),
                                     minlength=count + 1)
        means = sums / np.maximum(sizes, 1.0)[:, None]

        # Unique unordered pairs of 4-neighbour-adjacent labels.
        left = np.concatenate([labels[:, :-1].ravel(), labels[:-1, :].ravel()])
        right = np.concatenate([labels[:, 1:].ravel(), labels[1:, :].ravel()])
        differing = left != right
        left, right = left[differing], right[differing]
        if left.size == 0:
            return labels, count
        lo = np.minimum(left, right).astype(np.int64)
        hi = np.maximum(left, right).astype(np.int64)
        stride = np.int64(count + 1)
        pairs = np.unique(lo * stride + hi)
        pa = (pairs // stride).astype(np.int32)
        pb = (pairs % stride).astype(np.int32)

        dist = np.sqrt(((means[pa] - means[pb]) ** 2).sum(axis=1))
        # Only pairs already within tolerance can ever merge; ordering the rest
        # of the work cheapest-first keeps the agglomeration stable.
        candidates = np.flatnonzero(dist <= tol)
        order = candidates[np.argsort(dist[candidates], kind='stable')]

        # Plain Python lists for the union-find: this loop runs once per
        # candidate pair (tens of thousands at high detail) and scalar list
        # access is several times cheaper than indexing numpy arrays.
        parent = list(range(count + 1))
        area = sizes.tolist()
        acc = [sums[:, 0].tolist(), sums[:, 1].tolist(), sums[:, 2].tolist()]
        avg = [means[:, 0].tolist(), means[:, 1].tolist(), means[:, 2].tolist()]
        pa_l, pb_l = pa.tolist(), pb.tolist()
        tol_sq = float(tol) * float(tol)

        def find(node):
            root = node
            while parent[root] != root:
                root = parent[root]
            while parent[node] != root:
                parent[node], node = root, parent[node]
            return root

        for i in order.tolist():
            ra, rb = find(pa_l[i]), find(pb_l[i])
            if ra == rb:
                continue
            dr = avg[0][ra] - avg[0][rb]
            dg = avg[1][ra] - avg[1][rb]
            db = avg[2][ra] - avg[2][rb]
            if dr * dr + dg * dg + db * db > tol_sq:
                continue
            if area[ra] < area[rb]:
                ra, rb = rb, ra
            parent[rb] = ra
            total = area[ra] + area[rb]
            area[ra] = total
            inv = 1.0 / total if total else 0.0
            for c in range(3):
                acc[c][ra] += acc[c][rb]
                avg[c][ra] = acc[c][ra] * inv

        # Resolve every label to its root by pointer jumping (log-depth, and
        # each step is one vectorised gather instead of count Python calls).
        roots = np.asarray(parent, dtype=np.int32)
        while True:
            jumped = roots[roots]
            if np.array_equal(jumped, roots):
                break
            roots = jumped
        unique_roots, dense = np.unique(roots, return_inverse=True)
        return dense.astype(np.int32)[labels], int(unique_roots.size) - 1

    def _merge_small_objects(self, labels, count, guide_rgb, min_area, cv2, np):
        """Drop regions below ``min_area`` and grow the survivors over them.

        The kept regions become watershed markers, so the reclaimed pixels are
        handed to whichever neighbour the image's own edges point at rather
        than to the nearest label by distance. Returns a relabelled int32 map.
        """
        counts = np.bincount(labels.ravel(), minlength=count + 1)
        keep = counts >= min_area
        keep[0] = False
        if not keep.any():
            # Everything is below the threshold — keep the biggest handful so
            # the watershed still has markers to grow from.
            biggest = np.argsort(counts[1:])[::-1][:8] + 1
            keep[biggest] = True
        kept_ids = np.flatnonzero(keep)
        if kept_ids.size == count:
            return labels
        remap = np.zeros(count + 1, np.int32)
        remap[kept_ids] = np.arange(1, kept_ids.size + 1, dtype=np.int32)
        markers = np.ascontiguousarray(remap[labels])
        cv2.watershed(cv2.cvtColor(guide_rgb, cv2.COLOR_RGB2BGR), markers)
        # watershed leaves -1 on the ridges it found; hand those pixels to a
        # neighbouring region so no unassigned seams remain.
        if (markers <= 0).any():
            m = markers.astype(np.float32)
            m[m < 0] = 0
            kernel = np.ones((3, 3), np.uint8)
            for _ in range(3):
                if not (m <= 0).any():
                    break
                grown = cv2.dilate(m, kernel)
                m = np.where(m <= 0, grown, m)
            markers = np.maximum(m, 0).astype(np.int32)
        return markers

    def _segment_objects(self, rgb, cv2, np):
        """Split ``rgb`` into per-object regions (the cryptomatte-style pass).

        Flattens surface texture, cuts the frame into connected same-colour
        patches, merges neighbouring patches that belong to the same object,
        then absorbs anything smaller than the requested minimum. Returns a
        full-resolution int32 label map.
        """
        h, w = rgb.shape[:2]
        detail = max(0, min(100, int(self.object_groups_detail)))
        min_size = max(0, min(100, int(self.object_groups_min_size)))

        scale = min(1.0, self._OBJECT_SEG_MAX_DIM / float(max(h, w)))
        if scale < 1.0:
            sw, sh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
            small = cv2.resize(rgb, (sw, sh), interpolation=cv2.INTER_AREA)
        else:
            sw, sh, small = w, h, rgb

        # Flatten texture/noise but keep object silhouettes crisp: two cheap
        # bilateral passes approximate the mean-shift look at a fraction of the
        # cost. Low detail smooths harder, so fine surface variation stops
        # spawning objects of its own.
        sigma_color = float(np.interp(detail, [0, 100], [90.0, 25.0]))
        smooth = cv2.bilateralFilter(small, 9, sigma_color, 9)
        smooth = np.ascontiguousarray(cv2.bilateralFilter(smooth, 9, sigma_color, 9))

        labels, count = self._seed_regions(smooth, cv2, np)
        if count < 1:
            return np.zeros((h, w), np.int32)

        # Detail -> how far apart two touching areas must be to stay separate
        # objects. High detail = tight tolerance = more, smaller objects.
        tol = float(np.interp(detail, [0, 100], [72.0, 6.0]))
        labels, count = self._merge_similar_neighbors(labels, count, smooth, tol, np)

        # Minimum object size as a fraction of the frame (0 keeps every speck).
        min_area = int((sw * sh) * ((min_size / 100.0) ** 2) * 0.05)
        if min_area > 1 and count > 1:
            labels = self._merge_small_objects(labels, count, smooth, min_area, cv2, np)

        if scale < 1.0:
            labels = cv2.resize(labels.astype(np.float32), (w, h),
                                interpolation=cv2.INTER_NEAREST).astype(np.int32)
        return labels

    def _object_id_palette(self, count, cv2, np):
        """Deterministic, well-separated ID colours (the cryptomatte look)."""
        ids = np.arange(count, dtype=np.float32)
        hue = np.mod(ids * 0.61803398875, 1.0) * 179.0  # golden-ratio hue spacing
        hsv = np.stack([
            hue.astype(np.uint8),
            np.full(count, 190, np.uint8),
            np.full(count, 235, np.uint8),
        ], axis=1).reshape(1, count, 3)
        return cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB).reshape(count, 3)

    def apply_object_groups(self, pixmap):
        """Simplify the image object by object, cryptomatte style.

        Where Color Groups collapses the whole image onto one global palette,
        this segments it spatially first: every region gets its own id, so two
        objects that happen to share a colour stay separate. Each region is then
        filled flat with the mean of its *own* pixels, keeping local object
        colour. ``object_groups_mode`` picks the look:

          - local: each object flat-filled with its own average colour
          - local_edges: the same, plus region outlines in the line colour
          - id: random-but-stable ID colours (a literal cryptomatte matte)

        ``object_groups_detail`` sets how finely the image is split and
        ``object_groups_min_size`` merges regions below that size into their
        neighbours. Alpha is preserved. Returns ``pixmap`` unchanged if
        disabled, on error, or if OpenCV is missing.
        """
        try:
            if not pixmap or pixmap.isNull() or not self.object_groups_enabled:
                return pixmap
            if int(self.object_groups_opacity) <= 0:
                return pixmap  # fully transparent effect = original, skip the work

            try:
                import cv2
            except ImportError:
                # Graceful fallback: disable and inform the user once
                self.object_groups_enabled = False
                self._sync_effect_window('object_groups')
                self.statusBar().showMessage(
                    "Object Groups requires opencv-python (pip install opencv-python)", 5000)
                return pixmap

            import numpy as np
            image = pixmap.toImage()
            if image.isNull():
                return pixmap
            if image.format() != QImage.Format.Format_RGBA8888:
                image = image.convertToFormat(QImage.Format.Format_RGBA8888)

            w, h = image.width(), image.height()
            if w < 2 or h < 2:
                return pixmap
            bpl = image.bytesPerLine()
            ptr = image.constBits()
            buf = bytes(ptr)[: bpl * h]
            arr = np.frombuffer(buf, dtype=np.uint8).reshape(h, bpl)[:, : w * 4].reshape(h, w, 4)
            rgb = np.ascontiguousarray(arr[:, :, :3])
            alpha = arr[:, :, 3].copy()

            labels = self._segment_objects(rgb, cv2, np)
            flat_labels = labels.ravel()
            count = int(flat_labels.max()) + 1

            mode = self.object_groups_mode
            if mode == "id":
                lut = self._object_id_palette(count, cv2, np)
            else:
                # Per-region mean of the original pixels — the "local colour".
                sizes = np.bincount(flat_labels, minlength=count).astype(np.float32)
                sizes[sizes == 0] = 1.0
                means = np.empty((count, 3), np.float32)
                for c in range(3):
                    means[:, c] = np.bincount(
                        flat_labels, weights=rgb[:, :, c].ravel().astype(np.float32),
                        minlength=count) / sizes
                lut = np.clip(np.rint(means), 0, 255).astype(np.uint8)

            # 🎨 Colors: the objects limited to that many colours - each one
            # filled with its family's colour (the families the palette row
            # and the numbers show). 0: each object its own colour.
            limit = int(getattr(self, 'object_groups_colors', 0) or 0)
            limit = limit if limit >= 2 and mode != "id" else 0
            families = self._object_families(labels, flat_labels, count, rgb, np, k=limit or None)
            if limit and families is not None:
                fam_of, _inks, colours = families
                lut = np.clip(np.rint(colours[fam_of]), 0, 255).astype(np.uint8)
            out_rgb = lut[labels]

            if mode == "local_edges":
                boundary = np.zeros((h, w), bool)
                boundary[:, 1:] |= labels[:, 1:] != labels[:, :-1]
                boundary[1:, :] |= labels[1:, :] != labels[:-1, :]
                lc = self.edge_color if self.edge_color is not None else self.line_color
                out_rgb[boundary] = (lc.red(), lc.green(), lc.blue())

            out = np.empty((h, w, 4), np.uint8)
            out[:, :, :3] = out_rgb
            out[:, :, 3] = alpha
            out = np.ascontiguousarray(out)
            qout = QImage(out.tobytes(), w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
            if families is not None and self.object_numbers:
                fam_of, inks, _colours = families
                self._draw_area_numbers(qout, None, inks, np, small=self._numbers_small_of(labels, fam_of, np))
            return self._blend_effect(pixmap, QPixmap.fromImage(qout),
                                      self.object_groups_opacity)
        except Exception as e:
            print(f"apply_object_groups error: {e}")
            return pixmap

    def _form_tangent_field(self, gray, smooth, cv2, np):
        """Direction along the surface at every pixel, plus how pronounced it is.

        Uses the smoothed structure tensor: its principal axis follows the
        luminance gradient (straight up the form), so the perpendicular runs
        *along* the shading — which is exactly the direction an artist's
        cross-contour line travels. Returns (tx, ty, strength).
        """
        gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=5)
        gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=5)
        e, f, g = gx * gx, gx * gy, gy * gy
        # Coherence smoothing: without it the field is noisy and strokes wander.
        sigma = max(1.0, smooth * 0.6)
        e = cv2.GaussianBlur(e, (0, 0), sigma)
        f = cv2.GaussianBlur(f, (0, 0), sigma)
        g = cv2.GaussianBlur(g, (0, 0), sigma)
        theta = 0.5 * np.arctan2(2.0 * f, e - g)
        strength = np.sqrt(np.maximum((e - g) ** 2 + 4.0 * f * f, 0.0))
        return (-np.sin(theta)).astype(np.float32), np.cos(theta).astype(np.float32), strength

    def _form_contour_ink(self, gray, density, cv2, np):
        """Iso-brightness contours — a topographic map of the shading."""
        levels = int(round(np.interp(density, [0, 100], [4, 40])))
        bands = np.floor(np.clip(gray, 0, 255) * levels / 256.0).astype(np.int32)
        ink = np.zeros(bands.shape, np.float32)
        ink[:, 1:] = np.maximum(ink[:, 1:], (bands[:, 1:] != bands[:, :-1]).astype(np.float32))
        ink[1:, :] = np.maximum(ink[1:, :], (bands[1:, :] != bands[:-1, :]).astype(np.float32))
        return ink

    def _form_hatch_ink(self, gray, tx, ty, density, cv2, np):
        """Pencil hatching that flows along the surface.

        Line-integral convolution: a field of noise dots is smeared along the
        tangent field, turning scattered specks into continuous strokes that
        follow the form. Stroke ink is then weighted by tone, so shadow sides
        fill in and lit sides stay open — the way hatching is actually used.
        """
        h, w = gray.shape
        steps = int(round(np.interp(density, [0, 100], [6, 20])))
        dots = float(np.interp(density, [0, 100], [0.10, 0.32]))
        rng = np.random.default_rng(9731)
        noise = (rng.random((h, w)) < dots).astype(np.float32)
        acc = noise.copy()
        count = 1.0
        ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
        for direction in (1.0, -1.0):
            px, py = xs.copy(), ys.copy()
            for _ in range(steps):
                ix = np.clip(px, 0, w - 1).astype(np.int32)
                iy = np.clip(py, 0, h - 1).astype(np.int32)
                px += direction * tx[iy, ix]
                py += direction * ty[iy, ix]
                ix = np.clip(px, 0, w - 1).astype(np.int32)
                iy = np.clip(py, 0, h - 1).astype(np.int32)
                acc += noise[iy, ix]
                count += 1.0
        lic = acc / count
        lo, hi = float(lic.min()), float(lic.max())
        lic = (lic - lo) / max(hi - lo, 1e-6)
        tone = np.clip(gray / 255.0, 0.0, 1.0)
        return np.clip((1.0 - tone) * 1.6 - lic, 0.0, 1.0)

    def _form_wrap_ink(self, gray, tx, ty, strength, density, scale_x, scale_y,
                       out_shape, cv2, np):
        """Sparse strokes drawn across the form, the way you'd wrap a cylinder.

        Seeds sit on a grid and are traced along the tangent field in both
        directions. A stroke stops once it has turned too far, which is what
        keeps the marks reading as separate contour strokes instead of curling
        into spirals. Traced on the small field, drawn at full size.
        """
        h, w = gray.shape
        spacing = int(round(np.interp(density, [0, 100], [26, 9])))
        steps = int(round(np.interp(density, [0, 100], [14, 26])))
        canvas = np.zeros(out_shape, np.uint8)
        coherence = cv2.GaussianBlur(strength, (0, 0), 6.0)
        floor = float(np.percentile(coherence, 40))
        max_turn = 1.9  # radians of accumulated turning before a stroke ends

        for sy in range(spacing // 2, h, spacing):
            for sx in range(spacing // 2, w, spacing):
                if coherence[sy, sx] < floor:
                    continue  # flat area: no form to describe here
                for direction in (1.0, -1.0):
                    px, py = float(sx), float(sy)
                    prev_dx = prev_dy = None
                    turned = 0.0
                    pts = []
                    for _ in range(steps):
                        ix, iy = int(px), int(py)
                        if not (0 <= ix < w and 0 <= iy < h):
                            break
                        pts.append((int(round(px * scale_x)), int(round(py * scale_y))))
                        dx = direction * float(tx[iy, ix])
                        dy = direction * float(ty[iy, ix])
                        if prev_dx is not None:
                            dot = max(-1.0, min(1.0, dx * prev_dx + dy * prev_dy))
                            if dot < 0.0:        # field flipped 180°, keep going straight
                                dx, dy = -dx, -dy
                                dot = -dot
                            turned += float(np.arccos(dot))
                            if turned > max_turn:
                                break
                        prev_dx, prev_dy = dx, dy
                        px += dx
                        py += dy
                    if len(pts) > 3:
                        cv2.polylines(canvas, [np.array(pts, np.int32)], False,
                                      255, 1, cv2.LINE_AA)
        return canvas.astype(np.float32) / 255.0

    def _iris_sig(self):
        """🦚 The iridescence settings, for the effect cache key."""
        if not getattr(self, 'iris_enabled', False):
            return "_i0"
        return (f"_i1-{self.iris_shift}-{self.iris_spread}-{self.iris_flow}"
                f"-{self.iris_vivid}-{self.iris_opacity}")

    def _grain_sig(self):
        """🎞 The noise settings, for the effect cache key."""
        if not getattr(self, 'grain_enabled', False):
            return "_g0"
        return (f"_g1-{self.grain_amount}-{self.grain_size}-{self.grain_colour}"
                f"-{self.grain_kind}-{self.grain_seed}")

    def apply_grain(self, pixmap, frame=False):
        """🎞 Noise over the whole *pixmap* (see drawing/noise.py): Amount,
        Grain (size, px of the picture), Colour, and the kind. A piece of
        the view run through the effects alone (the live stroke) gets the
        same grain as the whole would, from where it sits (_fx_piece_at).
        *frame*: a video / GIF frame - with Moving, each its own grain."""
        try:
            if not pixmap or pixmap.isNull() or not self.grain_enabled or int(self.grain_amount) <= 0:
                return pixmap
            import numpy as np
            from random_image_viewer.drawing import noise
            image = pixmap.toImage()
            if image.isNull():
                return pixmap
            if image.format() != QImage.Format.Format_RGBA8888:
                image = image.convertToFormat(QImage.Format.Format_RGBA8888)
            w, h = image.width(), image.height()
            bpl = image.bytesPerLine()
            arr = np.frombuffer(image.constBits(), np.uint8, count=bpl * h).reshape(h, bpl)[:, :w * 4]
            arr = arr.reshape(h, w, 4)
            seed = int(self.grain_seed)
            if frame and self.grain_moving:
                self._grain_frame = (self.__dict__.get('_grain_frame', 0) + 1) % 4096
                seed += 7919 * self._grain_frame
            origin = self.__dict__.get('_fx_piece_at') or (0, 0)
            out = np.empty((h, w, 4), np.uint8)
            out[..., :3] = noise.apply(arr[..., :3], int(self.grain_amount) / 100.0, self.grain_kind,
                                       int(self.grain_size), int(self.grain_colour), seed, origin)
            out[..., 3] = arr[..., 3]
            qout = QImage(out.data, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
            return QPixmap.fromImage(qout)
        except Exception as e:
            print(f"apply_grain error: {e}")
            return pixmap

    def _refresh_grain(self):
        if self.grain_enabled:
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            if self.current_image:
                self.display_image(self.current_image)

    def toggle_grain(self, checked):
        """🎞 The noise effect on / off."""
        self.grain_enabled = bool(checked)
        self._sync_effect_window('grain')
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if self.current_image:
            self.display_image(self.current_image)

    def apply_iridescence(self, pixmap):
        """🦚 Turn the colours round the hue wheel, keeping their values.

        Each colour's hue (its a*/b* angle in CIE Lab) is rotated by
          - ``iris_shift`` degrees everywhere (a plain hue shift),
          - plus up to three rounds from dark to light (``iris_spread``): bands
            of colour through the tones, like oil on water,
          - plus up to half a round as the surface turns towards / away from
            an upper-left light (``iris_flow``): read from the smoothed shading,
            a sheen over the forms like a beetle's shell.
        L* is left alone, so the values - what a value study sees - stay.
        ``iris_vivid`` gives greys and dull colours chroma along that same
        turning hue, so they shimmer too. ``iris_opacity`` blends it back.
        """
        try:
            if not pixmap or pixmap.isNull() or not self.iris_enabled:
                return pixmap
            if int(self.iris_opacity) <= 0:
                return pixmap
            try:
                import cv2
            except ImportError:
                self.iris_enabled = False
                self._sync_effect_window('iris')
                self.statusBar().showMessage(
                    "Iridescence requires opencv-python (pip install opencv-python)", 5000)
                return pixmap
            import numpy as np
            image = pixmap.toImage()
            if image.isNull():
                return pixmap
            if image.format() != QImage.Format.Format_RGBA8888:
                image = image.convertToFormat(QImage.Format.Format_RGBA8888)
            w, h = image.width(), image.height()
            if w < 2 or h < 2:
                return pixmap
            bpl = image.bytesPerLine()
            buf = bytes(image.constBits())[: bpl * h]
            arr = np.frombuffer(buf, np.uint8).reshape(h, bpl)[:, : w * 4].reshape(h, w, 4)
            rgb = arr[:, :, :3].astype(np.float32) * (1.0 / 255.0)
            lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2Lab)
            L, a, b = lab[:, :, 0], lab[:, :, 1], lab[:, :, 2]

            theta = np.full((h, w), np.radians(float(self.iris_shift) % 360.0), np.float32)
            spread = max(0, min(100, int(self.iris_spread))) / 100.0
            if spread > 0:
                theta += L * np.float32(spread * 3.0 * 2.0 * np.pi / 100.0)
            flow = max(0, min(100, int(self.iris_flow))) / 100.0
            if flow > 0:
                scale = min(1.0, self._IRIS_FIELD_MAX_DIM / float(max(h, w)))
                sw, sh = max(2, int(round(w * scale))), max(2, int(round(h * scale)))
                small = cv2.resize(L, (sw, sh), interpolation=cv2.INTER_AREA) if scale < 1.0 else L
                sigma = 1.0 + 0.012 * max(sw, sh)
                small = cv2.GaussianBlur(small, (0, 0), sigma)
                gx = cv2.Sobel(small, cv2.CV_32F, 1, 0, ksize=3)
                gy = cv2.Sobel(small, cv2.CV_32F, 0, 1, ksize=3)
                mag = np.sqrt(gx * gx + gy * gy)
                # facing the upper-left light: brighter that way
                facing = -(gx + gy) * np.float32(0.70710678) / (mag + 1e-6)
                knee = float(np.median(mag)) + 1e-3
                field = facing * (mag / (mag + knee))     # flat areas: no sheen
                field = cv2.GaussianBlur(field, (0, 0), max(1.0, sigma * 0.5))
                if (sw, sh) != (w, h):
                    field = cv2.resize(field, (w, h), interpolation=cv2.INTER_LINEAR)
                theta += field * np.float32(flow * np.pi)
            c, s = np.cos(theta), np.sin(theta)
            a2 = a * c - b * s
            b2 = a * s + b * c
            vivid = max(0, min(100, int(self.iris_vivid))) / 100.0
            if vivid > 0:
                K = np.float32(50.0)
                chroma = np.sqrt(a * a + b * b)
                add = np.float32(vivid) * K * np.clip(1.0 - chroma / K, 0.0, 1.0)
                # less at the black and white ends, where colour cannot go
                add *= np.clip(np.minimum(L, 100.0 - L) / 25.0, 0.0, 1.0)
                a2 += add * c
                b2 += add * s
            lab[:, :, 1], lab[:, :, 2] = a2, b2
            out_rgb = cv2.cvtColor(lab, cv2.COLOR_Lab2RGB)
            out = np.empty((h, w, 4), np.uint8)
            out[:, :, :3] = np.clip(out_rgb * 255.0 + 0.5, 0, 255).astype(np.uint8)
            out[:, :, 3] = arr[:, :, 3]
            qout = QImage(out.tobytes(), w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
            return self._blend_effect(pixmap, QPixmap.fromImage(qout), self.iris_opacity)
        except Exception as e:
            print(f"apply_iridescence error: {e}")
            return pixmap

    def _toon_sig(self):
        """🍭 The color rules' settings, for the effect cache key."""
        if not getattr(self, 'toon_enabled', False):
            return "_t0"
        vals = "-".join(str(getattr(self, f"toon_{c[0]}")) for c in self._TOON_CONTROLS)
        picked = ",".join(f"{k}{v}" for k, v in sorted(self.toon_overrides.items()))
        return (f"_t1-{vals}-{int(self.toon_numbers)}{int(self.toon_lines)}"
                f"-{self.toon_harmony}-{picked}")

    def _toon_flattened(self, rgb, flat, cv2, np):
        """🍭 *rgb* (h, w, 3 uint8) merged into painted patches (mean shift on a
        smaller copy, scaled back), kept for the next slider move."""
        if flat <= 0:
            return rgb
        import hashlib
        h, w = rgb.shape[:2]
        sig = (w, h, flat, hashlib.md5(np.ascontiguousarray(rgb[::5, ::5]).tobytes()).hexdigest())
        kept = self.__dict__.get('_toon_flat_kept')
        if kept is not None and kept[0] == sig:
            return kept[1]
        scale = min(1.0, self._TOON_FLAT_MAX_DIM / float(max(h, w)))
        small = rgb if scale >= 1.0 else cv2.resize(
            rgb, (max(2, round(w * scale)), max(2, round(h * scale))), interpolation=cv2.INTER_AREA)
        small = cv2.pyrMeanShiftFiltering(np.ascontiguousarray(small),
                                          3.0 + flat * 0.10, 6.0 + flat * 0.34)
        out = small if scale >= 1.0 else cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)
        self._toon_flat_kept = (sig, out)
        return out

    def apply_toon_colors(self, pixmap):
        """🍭 Color rules: the picture's colour families, each to its own
        replacement colour - the same in every value.

        After the painters' rule cards ("brown → orange, khaki → green, warm
        grey → yellow, cool grey → blue... but be consistent"):
          - the picture is read in ``toon_families`` families (k-means on
            a*, b* and a little L*, after the ``toon_flat`` toon flattening);
          - each family gets one replacement hue (see _toon_targets: greys
            to their tint or the complement, families pushed apart by
            ``toon_spread`` for contrast, all turned by ``toon_turn``);
          - its chroma is ``toon_chroma`` - dull → saturated, but "in the
            middle of the chart": less towards black and white;
          - ``toon_keep`` lets each pixel keep some of its own variation in
            the family (turned the same way); 0 = one flat colour;
          - L* is kept (``toon_bands`` steps it, cel shading), so the values
            stay what they were.
        The rules - each family's colour before and after - are the palette
        panel's 'from' / 'to' rows, numbered alike; Numbers writes them on the
        areas, Lines draws toon outlines between families."""
        try:
            if not pixmap or pixmap.isNull() or not self.toon_enabled:
                return pixmap
            if int(self.toon_opacity) <= 0:
                return pixmap
            try:
                import cv2
            except ImportError:
                self.toon_enabled = False
                self._sync_effect_window('toon')
                self.statusBar().showMessage(
                    "Color Rules requires opencv-python (pip install opencv-python)", 5000)
                return pixmap
            import numpy as np
            image = pixmap.toImage()
            if image.isNull():
                return pixmap
            if image.format() != QImage.Format.Format_RGBA8888:
                image = image.convertToFormat(QImage.Format.Format_RGBA8888)
            w, h = image.width(), image.height()
            if w < 4 or h < 4:
                return pixmap
            bpl = image.bytesPerLine()
            buf = bytes(image.constBits())[: bpl * h]
            arr = np.frombuffer(buf, np.uint8).reshape(h, bpl)[:, : w * 4].reshape(h, w, 4)
            rgb = np.ascontiguousarray(arr[:, :, :3])
            flat = max(0, min(100, int(self.toon_flat)))
            src = self._toon_flattened(rgb, flat, cv2, np)
            lab = cv2.cvtColor(src.astype(np.float32) * (1.0 / 255.0), cv2.COLOR_RGB2Lab)
            L, a, b = lab[:, :, 0], lab[:, :, 1], lab[:, :, 2]

            # the families: k-means on a sample, every pixel to its nearest
            K = max(2, min(12, int(self.toon_families)))
            LW = np.float32(0.35)               # value counts a little: dark / light of one hue can part
            # near black / white the hue is mostly noise (a JPEG's blocks in the
            # shadows): there the families part by value, not by that noise
            trust = np.clip(np.minimum(L, 100.0 - L) / 22.0, 0.12, 1.0).astype(np.float32)
            a_f, b_f = a * trust, b * trust
            feat = np.stack([a_f, b_f, L * LW], axis=-1).reshape(-1, 3)
            stride = max(1, feat.shape[0] // 30000)
            sample = np.ascontiguousarray(feat[::stride])
            K = min(K, max(2, len(np.unique(np.round(sample[:4000]), axis=0))))
            cv2.setRNGSeed(12345)               # the same families every time: consistent
            crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 0.5)
            _c, _lab, centres = cv2.kmeans(sample, K, None, crit, 2, cv2.KMEANS_PP_CENTERS)
            best = np.full((h, w), np.inf, np.float32)
            fam = np.zeros((h, w), np.uint8)
            for i, (ca, cb, cl) in enumerate(centres):
                d = (a_f - ca) ** 2 + (b_f - cb) ** 2 + (L * LW - cl) ** 2
                closer = d < best
                best[closer] = d[closer]
                fam[closer] = i
            if flat >= 10:
                fam = cv2.medianBlur(fam, 5)    # the patches clean, no specks

            flat_fam = fam.ravel()
            counts = np.bincount(flat_fam, minlength=K).astype(np.float64)
            safe = np.maximum(counts, 1)
            fam_L = np.bincount(flat_fam, L.ravel(), K) / safe
            fam_a = np.bincount(flat_fam, a.ravel(), K) / safe
            fam_b = np.bincount(flat_fam, b.ravel(), K) / safe
            hue_to = self._toon_targets(fam_L, fam_a, fam_b, counts,
                                        max(0, min(100, int(self.toon_spread))) / 100.0,
                                        float(int(self.toon_turn) % 360), np,
                                        harmony=self.toon_harmony, variant=int(self.toon_variant))
            chroma_to = 10.0 + 0.6 * max(0, min(100, int(self.toon_chroma)))   # 10..70

            def middle(lv):
                """less colour towards black and white: the chart's middle"""
                return np.clip(np.minimum(lv, 100.0 - lv) / 30.0, 0.3, 1.0)

            # the families numbered dark to light (the palette's rows, Numbers)
            order = np.argsort(fam_L)
            rank = np.empty(K, np.int64)
            rank[order] = np.arange(K)
            # each family's chroma (in the chart's middle); a colour picked by
            # hand for a family (double-click its 'to' swatch) sets its hue and
            # chroma - so at that family's own value it is that very colour
            fam_chroma = np.full(K, chroma_to, np.float64)
            for i in range(K):
                picked = self.toon_overrides.get(int(rank[i]) + 1)
                if picked:
                    q = QColor(picked)
                    plab = cv2.cvtColor(np.float32([[[q.redF(), q.greenF(), q.blueF()]]]),
                                        cv2.COLOR_RGB2Lab)[0, 0]
                    hue_to[i] = math.degrees(math.atan2(plab[2], plab[1])) % 360.0
                    fam_chroma[i] = math.hypot(plab[1], plab[2]) / float(middle(fam_L[i]))
            hue_from = np.degrees(np.arctan2(fam_b, fam_a))
            turn_by = np.radians(hue_to - hue_from).astype(np.float32)

            # value: kept, or stepped into bands
            bands = int(self.toon_bands)
            L_out = L
            if bands >= 2:
                step = np.float32(100.0 / bands)
                L_out = np.clip((np.floor(L / step) + 0.5) * step, 0, 100).astype(np.float32)
            # colour: the family's replacement, plus some of the pixel's own way
            ht = np.radians(hue_to).astype(np.float32)
            dir_a, dir_b = np.cos(ht)[fam], np.sin(ht)[fam]
            c_pix = fam_chroma.astype(np.float32)[fam] * middle(L_out).astype(np.float32)
            keep = max(0, min(100, int(self.toon_keep))) / 100.0
            a_out = c_pix * dir_a
            b_out = c_pix * dir_b
            if keep > 0:
                da = a - fam_a.astype(np.float32)[fam]
                db = b - fam_b.astype(np.float32)[fam]
                tc, ts = np.cos(turn_by)[fam], np.sin(turn_by)[fam]
                a_out = a_out + np.float32(keep) * (da * tc - db * ts)
                b_out = b_out + np.float32(keep) * (da * ts + db * tc)
            if self.toon_lines:
                edge = np.zeros((h, w), bool)
                edge[:, 1:] |= fam[:, 1:] != fam[:, :-1]
                edge[1:, :] |= fam[1:, :] != fam[:-1, :]
                if max(w, h) > 1400:
                    edge = cv2.dilate(edge.astype(np.uint8), np.ones((2, 2), np.uint8)).astype(bool)
                L_out = np.where(edge, L_out * 0.3, L_out).astype(np.float32)
                a_out = np.where(edge, a_out * 0.5, a_out)
                b_out = np.where(edge, b_out * 0.5, b_out)
            out_lab = np.stack([L_out, a_out, b_out], axis=-1).astype(np.float32)
            out_rgb = cv2.cvtColor(out_lab, cv2.COLOR_Lab2RGB)
            out = np.empty((h, w, 4), np.uint8)
            out[:, :, :3] = np.clip(out_rgb * 255.0 + 0.5, 0, 255).astype(np.uint8)
            out[:, :, 3] = arr[:, :, 3]
            qout = QImage(np.ascontiguousarray(out).tobytes(), w, h, w * 4,
                          QImage.Format.Format_RGBA8888).copy()

            # the rules, numbered dark to light: the palette's from / to rows
            def hexes(lab_rows):
                rgb_rows = cv2.cvtColor(np.asarray(lab_rows, np.float32).reshape(1, -1, 3),
                                        cv2.COLOR_Lab2RGB).reshape(-1, 3) * 255.0
                return [self._hex_of(rgb_rows[i]) for i in order]
            c_fam = fam_chroma * middle(fam_L)
            to_rows = np.stack([fam_L, c_fam * np.cos(np.radians(hue_to)),
                                c_fam * np.sin(np.radians(hue_to))], axis=-1)
            from_hex = hexes(np.stack([fam_L, fam_a, fam_b], axis=-1))
            to_hex = hexes(to_rows)
            self._toon_last_rows = (from_hex, to_hex)       # (🎲 the previews' palette strips)
            if not self.__dict__.get('_fx_piece'):
                self._group_swatches_set('toon_from', from_hex)
                self._group_swatches_set('toon_to', to_hex)
            if self.toon_numbers:
                inks = {int(rank[i]): (str(int(rank[i]) + 1), bool(fam_L[i] > 55)) for i in range(K)}
                self._draw_area_numbers(qout, rank[fam], inks, np)
            return self._blend_effect(pixmap, QPixmap.fromImage(qout), self.toon_opacity)
        except Exception as e:
            import traceback
            traceback.print_exc()
            print(f"apply_toon_colors error: {e}")
            return pixmap

    def apply_form_lines(self, pixmap):
        """Draw cross-contour line work that follows the subject's form.

        Shading is the only cue a single photo gives about surface direction,
        so all three modes read the form from luminance: the tangent of the
        luminance gradient is the direction a line should travel to wrap the
        surface. ``form_lines_mode`` picks how that is drawn:

          - contour: iso-brightness contours, a topographic map of the form
          - hatch: flowing pencil hatching, denser in shadow
          - wrap: sparse strokes drawn across the form

        ``form_lines_smooth`` sets how much surface texture is ignored first
        (too little and the lines chase noise), ``form_lines_density`` how many
        lines there are, and ``form_lines_opacity`` blends the result back over
        the picture. Returns ``pixmap`` unchanged if disabled or OpenCV is
        missing.
        """
        try:
            if not pixmap or pixmap.isNull() or not self.form_lines_enabled:
                return pixmap
            if int(self.form_lines_opacity) <= 0:
                return pixmap  # fully transparent effect = original, skip the work

            try:
                import cv2
            except ImportError:
                self.form_lines_enabled = False
                self._sync_effect_window('form_lines')
                self.statusBar().showMessage(
                    "Form Lines requires opencv-python (pip install opencv-python)", 5000)
                return pixmap

            import numpy as np
            image = pixmap.toImage()
            if image.isNull():
                return pixmap
            if image.format() != QImage.Format.Format_RGBA8888:
                image = image.convertToFormat(QImage.Format.Format_RGBA8888)

            w, h = image.width(), image.height()
            if w < 4 or h < 4:
                return pixmap
            bpl = image.bytesPerLine()
            buf = bytes(image.constBits())[: bpl * h]
            arr = np.frombuffer(buf, np.uint8).reshape(h, bpl)[:, : w * 4].reshape(h, w, 4)
            rgb = np.ascontiguousarray(arr[:, :, :3])
            alpha = arr[:, :, 3].copy()

            density = max(0, min(100, int(self.form_lines_density)))
            smooth = float(np.interp(max(0, min(100, int(self.form_lines_smooth))),
                                     [0, 100], [0.6, 12.0]))
            mode = self.form_lines_mode

            gray_full = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
            gray_full = cv2.GaussianBlur(gray_full, (0, 0), smooth)

            if mode == "contour":
                # Cheap enough to run at full resolution, which keeps the
                # contours hairline-crisp instead of resampled.
                ink = self._form_contour_ink(gray_full, density, cv2, np)
            else:
                scale = min(1.0, self._FORM_FIELD_MAX_DIM / float(max(h, w)))
                if scale < 1.0:
                    sw = max(4, int(round(w * scale)))
                    sh = max(4, int(round(h * scale)))
                    small = cv2.resize(gray_full, (sw, sh), interpolation=cv2.INTER_AREA)
                else:
                    sw, sh, small = w, h, gray_full
                tx, ty, strength = self._form_tangent_field(small, smooth, cv2, np)
                if mode == "hatch":
                    ink = self._form_hatch_ink(small, tx, ty, density, cv2, np)
                    if (sw, sh) != (w, h):
                        ink = cv2.resize(ink, (w, h), interpolation=cv2.INTER_LINEAR)
                else:  # wrap
                    ink = self._form_wrap_ink(small, tx, ty, strength, density,
                                              w / float(sw), h / float(sh),
                                              (h, w), cv2, np)

            ink = np.clip(ink, 0.0, 1.0)[:, :, None]
            # Ink colour follows the line-colour tools when one has been picked.
            # On white paper the default is near-black; drawn onto the photo it
            # falls back to the line colour, which is what stays legible there.
            if self.edge_color is not None:
                src_color = self.edge_color
            elif self.form_lines_over_image:
                src_color = self.line_color
            else:
                src_color = None
            if src_color is not None:
                line_rgb = np.array([src_color.red(), src_color.green(),
                                     src_color.blue()], np.float32)
            else:
                line_rgb = np.array([25.0, 25.0, 25.0], np.float32)
            # Lay the ink on white paper, or straight onto the picture itself.
            if self.form_lines_over_image:
                paper = rgb.astype(np.float32)
            else:
                paper = np.full((1, 1, 3), 255.0, np.float32)
            drawn = paper * (1.0 - ink) + line_rgb[None, None, :] * ink

            out = np.empty((h, w, 4), np.uint8)
            out[:, :, :3] = np.clip(np.rint(drawn), 0, 255).astype(np.uint8)
            out[:, :, 3] = alpha
            out = np.ascontiguousarray(out)
            qout = QImage(out.tobytes(), w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
            return self._blend_effect(pixmap, QPixmap.fromImage(qout),
                                      self.form_lines_opacity)
        except Exception as e:
            print(f"apply_form_lines error: {e}")
            return pixmap

    def apply_edge_detection(self, pixmap):
        """Run Canny edge detection to reveal plane changes (art reference).

        Renders the result according to ``self.edge_mode``:
          - white_on_black: edge lines on a black background (default white)
          - black_on_white: edge lines on a white background (default black)
          - overlay: edge lines drawn over the original image

        Edge line color follows ``self.edge_color`` when set by the line-color
        tools/presets; otherwise each mode uses its default look.

        ``self.edge_sensitivity`` (0-100) drives the Canny thresholds. Returns
        ``pixmap`` unchanged if disabled, on error, or if OpenCV is missing.
        """
        try:
            if not pixmap or pixmap.isNull() or not self.edge_detection_enabled:
                return pixmap
            if int(self.edge_opacity) <= 0:
                return pixmap  # fully transparent effect = original, skip the work

            try:
                import cv2
            except ImportError:
                # Graceful fallback: disable and inform the user once
                self.edge_detection_enabled = False
                self._sync_effect_window('edge_detection')
                self.statusBar().showMessage(
                    "Edge detection requires opencv-python (pip install opencv-python)", 5000)
                return pixmap

            import numpy as np
            image = pixmap.toImage()
            if image.isNull():
                return pixmap
            if image.format() != QImage.Format.Format_RGBA8888:
                image = image.convertToFormat(QImage.Format.Format_RGBA8888)

            w, h = image.width(), image.height()
            bpl = image.bytesPerLine()
            ptr = image.constBits()
            buf = bytes(ptr)[: bpl * h]
            arr = np.frombuffer(buf, dtype=np.uint8).reshape(h, bpl)[:, : w * 4].reshape(h, w, 4)
            rgb = np.ascontiguousarray(arr[:, :, :3])

            gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
            # Light blur reduces noise edges; map sensitivity (0-100) -> thresholds.
            # Higher sensitivity => lower thresholds => more edges.
            s = max(0, min(100, int(self.edge_sensitivity)))
            low = int(10 + (100 - s) * 1.4)      # ~10..150
            high = min(255, low * 2)
            blurred = cv2.GaussianBlur(gray, (3, 3), 0)
            edges = cv2.Canny(blurred, low, high)  # uint8 (h, w), 0 or 255

            mode = self.edge_mode
            mask = edges > 0
            # Resolve the edge line color. None => each mode's default look;
            # once the user picks a line color it drives every mode.
            if self.edge_color is not None:
                ec = (self.edge_color.red(), self.edge_color.green(), self.edge_color.blue())
            else:
                ec = None

            if mode == "overlay":
                out_rgb = rgb.copy()
                lc = self.line_color
                line_rgb = ec if ec is not None else (lc.red(), lc.green(), lc.blue())
                out_rgb[mask] = line_rgb
            elif mode == "black_on_white":
                # White background; default edge color black
                out_rgb = np.full((h, w, 3), 255, dtype=np.uint8)
                out_rgb[mask] = ec if ec is not None else (0, 0, 0)
            else:  # white_on_black
                # Black background; default edge color white
                out_rgb = np.zeros((h, w, 3), dtype=np.uint8)
                out_rgb[mask] = ec if ec is not None else (255, 255, 255)

            out_rgba = np.dstack([
                out_rgb,
                np.full((h, w), 255, dtype=np.uint8),
            ])
            out_rgba = np.ascontiguousarray(out_rgba)
            out = QImage(out_rgba.tobytes(), w, h, w * 4,
                         QImage.Format.Format_RGBA8888).copy()
            return self._blend_effect(pixmap, QPixmap.fromImage(out),
                                      self.edge_opacity)
        except Exception as e:
            print(f"apply_edge_detection error: {e}")
            return pixmap

    def apply_fast_enhancements(self, pixmap):
        """Grayscale, contrast and gamma, in one pass (the LUT: the caller's, before).

        Contrast and gamma are stacks of blend passes (see
        _apply_fast_enhancements_painted), but every pass only maps each
        channel's value to another, the same way in every channel - so the
        whole stack is a 256-entry table, made once per setting by running
        it over a 0..255 strip, and laid over the picture in one go. Same
        pixels, a fraction of the time: drawn on the whole picture, the
        passes cost tens of ms per slider step."""
        try:
            if not pixmap or pixmap.isNull():
                return pixmap
            import cv2
            import numpy as np
            if self.grayscale_value <= 0 and self.contrast_value == 50 and self.gamma_value == 0:
                return pixmap
            image = pixmap.toImage()
            if image.format() not in (QImage.Format_RGB32, QImage.Format_ARGB32):
                # Straight (not premultiplied) colour, so the table applies to
                # the colour itself; RGB32 / ARGB32 are taken as they are.
                image = image.convertToFormat(QImage.Format_ARGB32)
            w, h = image.width(), image.height()
            line = image.bytesPerLine()
            # bits() (not constBits) gives this image its own pixels to change,
            # so the picture it came from stays as it was.
            px = np.frombuffer(image.bits(), np.uint8, count=line * h).reshape(h, line)[:, :w * 4] \
                .reshape(h, w, 4)                          # B, G, R, A - the image's own pixels
            alpha = px[..., 3].copy() if image.format() == QImage.Format_ARGB32 else None
            if self.grayscale_value > 0:
                # The grey mixed in by the slider, the picture staying opaque
                # (the old two-pass blend left it part see-through between
                # 0 and 100 %, so it showed darker over the background).
                # Qt's own grey, as before - the values a value study is judged
                # by (OpenCV's quicker luma differs by up to ~30 levels).
                gray_img = image.convertToFormat(QImage.Format_Grayscale8)
                gline = gray_img.bytesPerLine()
                gray = np.frombuffer(gray_img.constBits(), np.uint8, count=gline * h).reshape(h, gline)[:, :w]
                gray = cv2.cvtColor(np.ascontiguousarray(gray), cv2.COLOR_GRAY2BGRA)
                a = self.grayscale_value / 100.0
                if a >= 1.0:
                    px[...] = gray
                else:
                    cv2.addWeighted(px, 1.0 - a, gray, a, 0.0, dst=px)
            if self.contrast_value != 50 or self.gamma_value != 0:
                table = self._contrast_gamma_table()
                lut = np.stack([table, table, table, np.arange(256, dtype=np.uint8)], axis=1)
                cv2.LUT(px, lut.reshape(256, 1, 4), dst=px)
            if alpha is not None:
                px[..., 3] = alpha                         # see-through stays as it was
            # (the LUT is not applied here: every caller - _effect_chain, the
            # video / GIF / sequence frames - runs it before this, so doing it
            # here too laid it twice: a LUT at 100 % showed as itself squared)
            return QPixmap.fromImage(image)
        except Exception as e:
            print(f"Fast enhancements fell back to painting: {e!r}")
            return self._apply_fast_enhancements_painted(pixmap)

    def _contrast_gamma_table(self):
        """Contrast + gamma as a 256-entry table (numpy uint8): the painted
        passes run once over a strip holding every value, kept per setting."""
        import numpy as np
        key = (self.contrast_value, self.gamma_value)
        kept = getattr(self, '_cg_table', None)
        if kept is not None and kept[0] == key:
            return kept[1]
        strip = QImage(256, 1, QImage.Format_ARGB32)
        for v in range(256):
            strip.setPixel(v, 0, 0xFF000000 | (v << 16) | (v << 8) | v)
        saved = self.grayscale_value, self.current_lut
        self.grayscale_value, self.current_lut = 0, None       # contrast and gamma only
        try:
            done = self._apply_fast_enhancements_painted(QPixmap.fromImage(strip)).toImage()
        finally:
            self.grayscale_value, self.current_lut = saved
        done = done.convertToFormat(QImage.Format_ARGB32)
        table = np.array([done.pixel(v, 0) & 0xFF for v in range(256)], dtype=np.uint8)
        self._cg_table = (key, table)
        return table

    def _apply_fast_enhancements_painted(self, pixmap):
        """Apply fast image enhancements using Qt's optimized color effects."""
        try:
            if not pixmap or pixmap.isNull():
                return pixmap

            # Fast grayscale conversion using Qt's built-in weighted average
            if self.grayscale_value > 0:
                # Create a grayscale version using Qt's optimized conversion
                image = pixmap.toImage()
                gray_image = image.convertToFormat(image.Format.Format_Grayscale8)
                gray_pixmap = QPixmap.fromImage(gray_image)
                
                if self.grayscale_value == 100:
                    pixmap = gray_pixmap
                else:
                    # Fast blend using Qt's composition modes
                    result = QPixmap(pixmap.size())
                    result.fill(Qt.transparent)
                    
                    painter = QPainter(result)
                    painter.setRenderHint(QPainter.Antialiasing)
                    
                    # Draw original image
                    painter.setOpacity(1.0 - (self.grayscale_value / 100.0))
                    painter.drawPixmap(0, 0, pixmap)
                    
                    # Draw grayscale overlay
                    painter.setOpacity(self.grayscale_value / 100.0)
                    painter.drawPixmap(0, 0, gray_pixmap)
                    
                    painter.end()
                    pixmap = result
            
            # Apply contrast and gamma using fast QPainter effects instead of pixel manipulation
            if self.contrast_value != 50 or self.gamma_value != 0:
                # Create enhanced version using QPainter composition
                enhanced = QPixmap(pixmap.size())
                enhanced.fill(Qt.transparent)
                
                painter = QPainter(enhanced)
                painter.setRenderHint(QPainter.Antialiasing)
                
                # Fast contrast approximation using opacity and blend modes
                if self.contrast_value != 50:
                    # Range: -130 to +200, where 50 is normal
                    contrast_offset = self.contrast_value - 50  # Convert to offset from normal
                    contrast_factor = contrast_offset / 50.0  # Normalize to reasonable range
                    
                    if contrast_factor > 0:
                        # Increase contrast using multiple overlay passes
                        painter.drawPixmap(0, 0, pixmap)
                        painter.setCompositionMode(QPainter.CompositionMode_Overlay)
                        
                        # Strong base effect for immediate visibility
                        base_opacity = min(1.0, abs(contrast_factor) * 0.8)
                        painter.setOpacity(base_opacity)
                        painter.drawPixmap(0, 0, pixmap)
                        
                        # Add multiple passes for stronger effect
                        num_passes = max(1, int(abs(contrast_factor) * 2))
                        for i in range(min(num_passes, 4)):  # Up to 4 passes
                            painter.setOpacity(min(0.7, abs(contrast_factor) * 0.3))
                            painter.drawPixmap(0, 0, pixmap)
                            
                        # For extreme values, add even more dramatic effects
                        if self.contrast_value > 150:
                            painter.setCompositionMode(QPainter.CompositionMode_HardLight)
                            painter.setOpacity(0.6)
                            painter.drawPixmap(0, 0, pixmap)
                    else:
                        # Decrease contrast - make image flat and gray
                        # Create a much more dramatic low-contrast effect
                        
                        # Start with original image
                        painter.drawPixmap(0, 0, pixmap)
                        
                        # Blend heavily with gray using multiple techniques for maximum effect
                        mid_gray = QPixmap(pixmap.size())
                        mid_gray.fill(QColor(128, 128, 128))  # 50% gray
                        
                        # Method 1: Direct overlay with gray using multiply mode for washing out
                        painter.setCompositionMode(QPainter.CompositionMode_Multiply)
                        gray_strength = abs(contrast_factor)  # 0 to 3.6 for range -130 to 50
                        
                        # Much stronger effect - make it very noticeable immediately
                        base_opacity = min(1.0, gray_strength * 0.7)  # Strong immediate effect
                        painter.setOpacity(base_opacity)
                        painter.drawPixmap(0, 0, mid_gray)
                        
                        # Method 2: Add screen blend to further wash out the image
                        painter.setCompositionMode(QPainter.CompositionMode_Screen)
                        painter.setOpacity(min(0.8, gray_strength * 0.5))
                        painter.drawPixmap(0, 0, mid_gray)
                        
                        # Method 3: For extreme negative values, add direct color burn for maximum flattening
                        if self.contrast_value < 0:  # For truly negative values
                            painter.setCompositionMode(QPainter.CompositionMode_ColorBurn)
                            painter.setOpacity(min(0.6, gray_strength * 0.3))
                            painter.drawPixmap(0, 0, mid_gray)
                            
                        # Method 4: Final soft light pass to complete the washed-out look
                        painter.setCompositionMode(QPainter.CompositionMode_SoftLight)
                        painter.setOpacity(min(0.9, gray_strength * 0.6))
                        painter.drawPixmap(0, 0, mid_gray)
                else:
                    painter.drawPixmap(0, 0, pixmap)
                
                # Fast gamma approximation using multiply blend
                if self.gamma_value != 0:
                    # Range: -200 to +500, where 0 is normal  
                    gamma_factor = self.gamma_value / 100.0  # -2 to +5
                    
                    if gamma_factor > 0:
                        # Brighten dramatically using multiple screen passes
                        painter.setCompositionMode(QPainter.CompositionMode_Screen)
                        
                        # Much stronger base brightening effect
                        base_opacity = min(1.0, abs(gamma_factor) * 0.7)  # Much stronger: 0.7 instead of 0.2
                        painter.setOpacity(base_opacity)
                        painter.drawPixmap(0, 0, pixmap)
                        
                        # Add multiple screen passes for dramatic brightening even at low values
                        num_passes = max(1, int(abs(gamma_factor) * 1.8))  # More passes
                        for i in range(min(num_passes, 4)):  # Up to 4 passes
                            painter.setOpacity(min(0.6, abs(gamma_factor) * 0.25))  # Much stronger passes
                            painter.drawPixmap(0, 0, pixmap)
                        
                        # For extreme brightness, add color dodge for blown-out effect
                        if self.gamma_value > 300:
                            painter.setCompositionMode(QPainter.CompositionMode_ColorDodge)
                            painter.setOpacity(0.4)
                            painter.drawPixmap(0, 0, pixmap)
                    else:
                        # Darken dramatically using multiply with very dark overlays
                        painter.setCompositionMode(QPainter.CompositionMode_Multiply)
                        
                        # Create much darker overlay for dramatic effect
                        dark_overlay = QPixmap(pixmap.size())
                        # Make it much darker: range from black to dark gray
                        darkness_level = max(5, int(60 + gamma_factor * 40))  # Much darker range
                        dark_overlay.fill(QColor(darkness_level, darkness_level, darkness_level))
                        
                        # Much stronger base darkening effect
                        base_opacity = min(1.0, abs(gamma_factor) * 0.8)  # Much stronger: 0.8 instead of 0.2
                        painter.setOpacity(base_opacity)
                        painter.drawPixmap(0, 0, dark_overlay)
                        
                        # Add multiple dark overlay passes for very dark effect
                        num_passes = max(1, int(abs(gamma_factor) * 1.5))
                        for i in range(min(num_passes, 3)):
                            # Use even darker overlay for additional passes
                            very_dark = QPixmap(pixmap.size())
                            very_dark.fill(QColor(20, 20, 20))  # Very dark overlay
                            painter.setOpacity(min(0.7, abs(gamma_factor) * 0.3))
                            painter.drawPixmap(0, 0, very_dark)
                
                painter.end()
                pixmap = enhanced
        
            # Apply LUT if one is loaded
            if self.current_lut and self.lut_strength > 0:
                pixmap = self.apply_lut_to_image(pixmap, self.current_lut, self.lut_strength)
        
            return pixmap
        
        except Exception as e:
            print(f"Error in apply_fast_enhancements: {e}")
            # Return original pixmap if enhancement fails
            import traceback
            traceback.print_exc()
            return pixmap
