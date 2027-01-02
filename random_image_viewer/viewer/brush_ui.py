"""The brush in hand: tip, mode, blend, real paint's settings, the Brush window, size and opacity.

A part of the main window (RandomImageViewer inherits BrushMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import json
import math
import os
import time

from PySide6.QtWidgets import QFileDialog, QToolButton, QMenu
from PySide6.QtGui import QPixmap, QPainter, QColor, QIcon, QTransform, QImage
from PySide6.QtCore import Qt, QTimer, QRectF, QPointF, QPoint
from random_image_viewer.image_utils import is_animated_image, is_video_file
from random_image_viewer.drawing.layers import BLEND_MODES
from random_image_viewer.drawing import brushes
from random_image_viewer.widgets.brush_window import BrushWindow


class BrushMixin:
    # -- 🖌 brush tip ------------------------------------------------------------
    #
    # The free draw tool paints with the round pen, or stamps a PNG texture
    # along the stroke (drawing/brushes.py). The textures listed and the
    # settings are remembered between sessions; each stroke keeps the stamps it
    # was drawn with, so changing the brush never restyles older strokes.

    def _brush_texture(self):
        """The tip to stamp with: the PNG, or for Round the built-in round
        stamp when blending / smudging (painting Round keeps the plain pen)."""
        path = self.brush_settings['texture']
        if self.brush_settings['mode'] == 'knife' and (not path or brushes.load_texture(path) is None):
            path = brushes.KNIFE            # 🔪 the blade, whatever else
        if not path and self.brush_settings['mode'] != 'paint':
            path = brushes.ROUND
        if path == brushes.SPRAY:
            # Its settings ride along in the path the stroke keeps.
            path = brushes.spray_path(self.brush_settings, self.line_thickness)
        elif path == brushes.RAKE:
            path = brushes.rake_path(self.brush_settings)       # its tines ride along too
        elif path == brushes.SOFT:
            path = brushes.soft_path(self.brush_settings)       # ... and its softness
        elif path == brushes.HAIRS:
            path = brushes.hairs_path(dict(self.brush_settings, hair_size=self.line_thickness))  # 🖌 ... its hairs
        elif path == brushes.WATER:
            settings = self.brush_settings
            if self.wet_canvas:
                # 💦 on a wet canvas the wash itself runs: wetter, its edge wandering and pooling
                # more (in the path, so the stroke lays the same again at any zoom)
                w = self.wet_water / 100.0
                settings = dict(settings)
                settings['water_wet'] = max(int(settings.get('water_wet', 55)), int(50 + 50 * w))
                settings['water_edge'] = max(int(settings.get('water_edge', 60)), int(60 + 35 * w))
                settings['water_bleed'] = min(100, int(settings.get('water_bleed', 40)) + int(45 * w))
            path = brushes.water_path(settings)                 # 💧 ... and its water
        elif path == brushes.CHARCOAL:
            path = brushes.charcoal_path(self.brush_settings)   # ✏ ... its grain and stick
        elif path == brushes.PENCIL:
            path = brushes.pencil_path(self.brush_settings)     # ✎ ... its lead
        elif path == brushes.INK:
            path = brushes.ink_path(self.brush_settings)        # ✒ ... its rim and bleed
        elif path == brushes.OIL:
            path = brushes.oil_path(dict(self.brush_settings, hair_size=self.line_thickness))  # 🛢 ... its wetness and hairs
        elif path == brushes.FLAT:
            path = brushes.flat_path(dict(self.brush_settings, hair_size=self.line_thickness))  # 🟧 ... its thickness and streaks
        return brushes.load_texture(path) if path else None

    def _history_picture(self):
        """🕘 History's source: the picture as loaded - before effects, marks,
        rotation - as a QImage in picture coordinates, kept while it is the
        same picture. None where there is no still picture to paint back."""
        path = self.current_image
        if (not path or path not in self.pixmap_cache or is_video_file(path)
                or is_animated_image(path)):
            return None
        base = self._studio_sheet(self.pixmap_cache[path])
        kept = getattr(self, '_history_image', None)
        if kept is None or kept[0] != base.cacheKey():
            kept = self._history_image = (
                base.cacheKey(), base.toImage().convertToFormat(QImage.Format_ARGB32_Premultiplied))
        return kept[1]

    def _show_mode_menu(self):
        """🖍 held down (or right-clicked): every brush mode in a list under
        it - pick one (with the pen: let go over it, or tap it), instead of
        clicking round them all."""
        from PySide6.QtWidgets import QMenu
        btn = self.brush_mode_btn
        menu = QMenu(btn)
        menu.setToolTipsVisible(True)
        now = self.brush_settings.get('mode', 'paint')
        keys = {m: i + 1 for i, m in enumerate(('paint', 'blend', 'smudge', 'history', 'pick', 'erase'))}
        for mode in brushes.MODES:
            emoji, tip = self._MODE_LOOK.get(mode, ("", mode))
            name = tip.split(':', 1)[0]
            key = keys.get(mode)
            act = menu.addAction(f"{emoji}  {name}" + (f"\t{key}" if key else ""))
            act.setCheckable(True)
            act.setChecked(mode == now)
            act.setToolTip(tip)
            act.triggered.connect(lambda _on=False, m=mode: self.set_brush_mode(m))
        self._mode_menu = menu          # (kept while it is up)
        menu.popup(btn.mapToGlobal(QPoint(0, btn.height())))

    def cycle_brush_mode(self):
        """Paint → Blend → Smudge → History → Paint, the toolbar switch."""
        modes = brushes.MODES
        self.set_brush_mode(modes[(modes.index(self.brush_settings['mode']) + 1) % len(modes)])

    def set_brush_mode(self, mode):
        """Switch the brush to *mode* and pick up the brush: keys 1-4 and the
        toolbar switch."""
        self.set_brush_setting('mode', mode)
        self._refresh_brush_window()
        if not self.free_draw_mode and hasattr(self, 'free_draw_tool_btn'):
            self.free_draw_tool_btn.setChecked(True)
        self.status.showMessage(self._MODE_LOOK[mode][1], 3000)
        if mode == 'knife':
            self._knife_impasto()

    def _knife_impasto(self):
        layer = getattr(self, 'active_layer', None)
        if layer is None or layer.impasto or getattr(layer, 'fill', None) is not None:
            return
        from random_image_viewer.drawing import impasto
        self.set_layer_impasto(dict(impasto.DEFAULTS, **self._KNIFE_IMPASTO))
        self._refresh_layer_window()
        self.status.showMessage("🔪 ⛰ Palette knife: impasto turned on for this layer, so the "
                                "paint stands up - ridges along its edges, a lip where it lifts "
                                "(Layers panel ⛰ to change or switch off)", 6000)

    def _update_brush_mode_button(self):
        btn = getattr(self, 'brush_mode_btn', None)
        if btn is not None:
            text, tip = self._MODE_LOOK[self.brush_settings['mode']]
            btn.setText(text)
            btn.setToolTip(f"{tip}. Click: Paint → Blend → Smudge → History → Pick blend "
                           "→ Erase (keys 1 / 2 / 3 / 4 / 5 / 6)")
        self._sync_erase_button()
        self._update_brush_blend_button()
        self._sync_real_paint()             # 🔪 the panel's knife

    @staticmethod
    def _blend_icon(name, size=26, dim=False):
        """◐ what a blend does, drawn with it: a disc of warm paint laid in
        *name* over a dark-to-light ground - Multiply darkens it, Screen
        lightens, Difference inverts ... (a QPixmap, sharp on any screen)."""
        from PySide6.QtGui import QLinearGradient
        dpr = 2.0
        img = QImage(int(size * dpr), int(size * dpr), QImage.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing, True)
        ground = QLinearGradient(0, 0, size, 0)
        ground.setColorAt(0.0, QColor(28, 30, 34))
        ground.setColorAt(0.5, QColor(120, 128, 140))
        ground.setColorAt(1.0, QColor(235, 238, 242))
        p.fillRect(QRectF(0, 0, size, size), ground)
        p.setCompositionMode(BLEND_MODES.get(name, QPainter.CompositionMode_SourceOver))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(232, 122, 58))
        r = size * 0.3
        p.drawEllipse(QPointF(size / 2, size / 2), r, r)
        if dim:     # (not used by this brush mode)
            p.setCompositionMode(QPainter.CompositionMode_SourceAtop)
            p.fillRect(QRectF(0, 0, size, size), QColor(30, 32, 35, 150))
        p.end()
        return QPixmap.fromImage(img)

    def _blend_applies(self):
        return self.brush_settings.get('mode', 'paint') in ('paint', 'knife', 'history')

    def _update_brush_blend_button(self):
        btn = self.__dict__.get('brush_blend_btn')
        if btn is None:
            return
        name = self.brush_settings.get('brush_blend', 'Normal')
        if name not in BLEND_MODES:
            name = 'Normal'
        applies = self._blend_applies()
        # (a mode that does not blend - Noise, Distort, Smudge ... - shows Normal,
        # as it paints: the chosen blend greyed out read as a blend stuck on, with
        # no way back to the plain icon)
        shown = name if applies else 'Normal'
        if getattr(btn, '_shown', None) != (shown, applies):
            btn._shown = (shown, applies)
            btn.set_image(self._blend_icon(shown))
        tip = f"Brush blend: {shown}"
        if not applies and name != 'Normal':
            tip += f" - this mode does not blend ({name} is kept for 🖍 Paint and 🕘 History)"
        btn.setToolTip(tip + "\nHow the stroke mixes with what is under it: Multiply "
                       "darkens, Screen lightens, Overlay / Soft Light add contrast ...\n"
                       "Click: the list · wheel: the next / previous one")

    def _show_blend_menu(self):
        """◐ the brush blends in a list under the button, each drawn as what
        it does - pick one."""
        from PySide6.QtWidgets import QMenu
        from PySide6.QtGui import QIcon
        btn = self.brush_blend_btn
        menu = QMenu(btn)
        now = self.brush_settings.get('brush_blend', 'Normal')
        for name in BLEND_MODES:
            act = menu.addAction(QIcon(self._blend_icon(name, 18)), name)
            act.setCheckable(True)
            act.setChecked(name == now)
            act.triggered.connect(lambda _on=False, n=name: self.set_brush_blend(n))
        self._blend_menu = menu         # (kept while it is up)
        menu.popup(btn.mapToGlobal(QPoint(0, btn.height())))

    def _blend_wheel(self, event):
        step = event.angleDelta().y()
        if not step:
            event.ignore()
            return
        names = list(BLEND_MODES)
        now = self.brush_settings.get('brush_blend', 'Normal')
        i = names.index(now) if now in names else 0
        self.set_brush_blend(names[(i + (1 if step < 0 else -1)) % len(names)])
        event.accept()

    def set_brush_blend(self, name):
        """◐ the brush blend set (the button, its list, its wheel)."""
        if name not in BLEND_MODES:
            return
        self.set_brush_setting('brush_blend', name)
        self._refresh_brush_window()
        msg = f"Brush blend: {name}"
        if not self._blend_applies():
            msg += " (used by 🖍 Paint and 🕘 History)"
        self.status.showMessage(msg, 2500)

    def _sync_erase_button(self):
        """⌫ shows whether the brush is rubbing out (🧽 Erase mode, brush on)."""
        btn = getattr(self, 'eraser_tool_btn', None)
        if btn is None:
            return
        on = self._brush_erasing() and bool(getattr(self, 'free_draw_mode', False))
        if btn.isChecked() != on:
            btn.blockSignals(True); btn.setChecked(on); btn.blockSignals(False)

    def toggle_brush_erase(self, checked):
        """⌫ in the Draw panel: the brush rubs out (🧽 Erase mode) with its
        own tip, size, pressure and opacity - click again for the mode it
        was in before (key 6 / the 🖌 mode switch do the same)."""
        if checked:
            if not self._brush_erasing():
                self._mode_before_erase = self.brush_settings['mode']
            self.set_brush_mode('erase')
        else:
            back = getattr(self, '_mode_before_erase', None)
            if back not in brushes.MODES or back == 'erase':
                back = 'paint'
            if self._brush_erasing():
                self.set_brush_mode(back)
        self._sync_erase_button()

    @property
    def paint_dry_s(self):
        v = self.__dict__.get('_paint_dry_s')
        if v is None:
            if self.__dict__.get('_settings') is None:
                return 0
            try:
                v = max(0, int(float(self._setting("paint_dry_s", 0) or 0)))
            except (TypeError, ValueError):
                v = 0
            self._paint_dry_s = v
        return v

    def set_paint_dry_s(self, seconds):
        self._paint_dry_s = max(0, int(seconds))
        self._settings.setValue("paint_dry_s", self._paint_dry_s)
        if self._paint_dry_s:
            label = dict(self.DRY_CHOICES).get(self._paint_dry_s, f"{self._paint_dry_s} s")
            self.status.showMessage(f"💧 Paint dries in {label}: Blend, Smudge and wet hairs move "
                                    "only wet paint - new paint lies over dry paint", 5000)
        else:
            self.status.showMessage("💧 Drying off: all paint stays wet", 3000)
        self._sync_real_paint()

    @property
    def paint_load(self):
        v = self.__dict__.get('_paint_load')
        if v is None:
            if self.__dict__.get('_settings') is None:
                return 0
            try:
                v = max(0, int(float(self._setting("paint_load", 0) or 0)))
            except (TypeError, ValueError):
                v = 0
            self._paint_load = v
        return v

    def set_paint_load(self, value):
        self._paint_load = max(0, int(value))
        self._settings.setValue("paint_load", self._paint_load)
        if self._paint_load:
            label = dict(self.LOAD_CHOICES).get(self._paint_load, str(self._paint_load))
            self.status.showMessage(f"🎨 Paint load: {label} - each stroke starts with a full "
                                    "brush and runs dry as it goes; lift the pen to dip again", 5000)
        else:
            self.status.showMessage("🎨 Paint load: endless - the brush never runs out", 3000)
        self._sync_real_paint()

    # -- 🎨 the Real paint panel (widgets/real_paint_window.py) -----------------
    #
    # Drying, paint load, the knife, the mixing palette and the weave as big
    # buttons in a floating panel, opened by 🎨 in DRAW - they were in a
    # right-click submenu, where they had to be found first. The panel only
    # shows: every setter calls _sync_real_paint, so it follows changes made
    # anywhere (the old menu stays too).

    def _real_paint_state(self):
        win = self.__dict__.get('_mixing_palette')
        return {'dry': self.paint_dry_s, 'load': self.paint_load, 'weave': self.canvas_weave_set,
                'scale': self.canvas_weave_scale, 'wet_canvas': self.wet_canvas, 'water': self.wet_water,
                'flow': self.wet_flow, 'tilt': self.flow_tilt, 'flow_angle': self.flow_angle,
                'strength': self.canvas_weave_strength, 'tooth': self.canvas_tooth,
                'rough': self.canvas_roughness,
                'wet_view': self.show_wet_paint_set, 'mode': self.brush_settings.get('mode'),
                'canvas_color': self.sheet_color().name(),
                'push_knife': (self.brush_settings.get('mode') == 'push'
                               and self.brush_settings.get('texture') == brushes.KNIFE),
                'mixing': bool(win is not None and win.isVisible())}

    def _real_paint_wanted(self):
        """Any of 🧴 real paint on: the canvas weave, wet canvas, drying, paint load, impasto."""
        return bool(self.canvas_weave or self.wet_canvas or self.paint_dry_s > 0 or self.paint_load > 0
                    or any(getattr(layer, 'impasto', None) for layer in getattr(self, 'layers', [])))

    def _gpu_for_real_paint(self):
        """🎮 Real paint runs on the graphics card - its tooth, bleed, wash, relief
        all have GPU engines that only run on the GPU canvas. With the canvas
        switched off in the settings every one of them fell back to its CPU
        version: seconds-long stalls (the user's stall log: apply_tooth,
        WaterStroke.compose, _finished_render). So real paint switches the GPU
        canvas on, and says so; the right-click menu still turns it off."""
        if self.__dict__.get('_work_mode') == 'look':
            return                  # (Look: nothing is painted - no canvas switched on for it)
        tip = str(self.brush_settings.get('texture') or '')
        dry = {brushes.CHARCOAL: "charcoal", brushes.PENCIL: "the pencil", brushes.INK: "ink"}
        charcoal = next((what for prefix, what in dry.items() if tip.startswith(prefix)), None)
        if (self.current_image and (self._real_paint_wanted() or charcoal) and not self.gpu_canvas_enabled()
                and not os.environ.get('OVA_NO_GPU_CANVAS')):
            self.toggle_gpu_canvas(True)
            what = charcoal if charcoal and not self._real_paint_wanted() else "real paint"
            self.status.showMessage(f"\U0001f3ae GPU canvas switched on: {what} runs on the graphics card "
                                    "(right-click the canvas to change)", 8000)

    def _sync_real_paint(self):
        self._gpu_for_real_paint()
        win = self.__dict__.get('_real_paint_window')
        if win is not None:
            win.set_state(self._real_paint_state())
        btn = self.__dict__.get('real_paint_btn')
        if btn is not None:
            btn.blockSignals(True)
            btn.setChecked(bool(win is not None and win.isVisible()))
            btn.blockSignals(False)

    def toggle_real_paint_panel(self, on=None):
        """🧴 in DRAW: the Real paint panel shown / put away."""
        from random_image_viewer.widgets.real_paint_window import RealPaintWindow
        win = self.__dict__.get('_real_paint_window')
        if on is None:
            on = not (win is not None and win.isVisible())
        if on:
            if win is None:
                win = self._real_paint_window = RealPaintWindow(self)
                win.changed.connect(self._on_real_paint_changed)
                win.action.connect(self._on_real_paint_action)
                win.closed.connect(self._sync_real_paint)
                btn = self.__dict__.get('real_paint_btn')
                win.adjustSize()
                if btn is not None and btn.isVisible():
                    at = btn.mapToGlobal(btn.rect().bottomLeft())
                    win.move(at.x() - win.width() // 2, at.y() + 6)
                else:
                    origin = self.image_label.mapToGlobal(QPoint(0, 0))
                    win.move(origin.x() + 40, origin.y() + 80)
            win.set_state(self._real_paint_state())
            win.show()
            win.raise_()
        elif win is not None:
            win.hide()
        self._settings.setValue("real_paint_open", bool(on))
        self._sync_real_paint()

    def _on_real_paint_changed(self, key, value):
        if key == 'dry':
            self.set_paint_dry_s(value)
        elif key == 'load':
            self.set_paint_load(value)
        elif key == 'weave':
            self.set_canvas_weave(value)
        elif key == 'strength':
            self.set_canvas_weave_strength(value)
        elif key == 'scale':
            self.set_canvas_weave_scale(value)
        elif key == 'rough':
            self.set_canvas_roughness(value)
        elif key == 'wet_canvas':
            self.set_wet_canvas(value)
        elif key == 'water':
            self.set_wet_water(value)
        elif key == 'flow':
            self.set_wet_flow(value)
        elif key == 'tilt':
            self.set_flow_tilt(value)
        elif key == 'flow_angle':
            self.set_flow_angle(value)
        elif key == 'tooth':
            self.set_canvas_tooth(value)
        elif key == 'wet_view':
            self.set_show_wet_paint(value)
        elif key == 'knife':
            self.set_brush_mode('knife' if value else 'paint')
        self._sync_real_paint()

    def _on_real_paint_action(self, name):
        if name == 'dry_all':
            self._halo_settle_finish()      # (paint still flowing: fixed where it is)
            self.dry_all_paint()
        elif name == 'push_knife':
            self.take_palette_knife(scrape=True)
        elif name == 'mixing':
            self.toggle_mixing_palette(True)
        elif name == 'mixing_off':
            self.toggle_mixing_palette(False)
        elif name == 'own_canvas':
            self.choose_canvas_texture()
        elif name == 'canvas_colour':
            # 🎨 the canvas sheet's colour (the grey under the weave): the picker under the panel's swatch
            win = self.__dict__.get('_real_paint_window')
            self.choose_sheet_color(getattr(win, 'colour_button', None) or self.image_label)
        elif name == 'canvas_colour_brush':
            self.set_sheet_color(QColor(self.line_color))
        elif name == 'real':
            # ✨ all of it at once, as a starting point to play with
            self.set_paint_dry_s(60)
            self.set_paint_load(24)
            if not self.canvas_weave:
                self.set_canvas_weave('canvas')
            self.set_canvas_tooth(True)
            self.status.showMessage("✨ Real paint: paint dries in a minute, the brush runs out "
                                    "as it goes, a cotton canvas that catches thin paint - try "
                                    "🔪 the knife and 🎨 the mixing palette too", 6000)
        elif name == 'plain':
            self.set_show_wet_paint(False)
            if self.wet_canvas:
                self.set_wet_canvas(False)
            self.set_paint_dry_s(0)
            self.set_paint_load(0)
            self.set_canvas_weave('')
            self.status.showMessage("Plain digital paint: no drying, endless paint, no weave", 3000)
        self._sync_real_paint()

    def toggle_mixing_palette(self, on=True):
        """🎨 The mixing palette: a slab to mix paint on (widgets/mixing_palette.py);
        a colour taken off it becomes the brush colour."""
        from random_image_viewer.widgets.mixing_palette import MixingPaletteWindow
        win = self.__dict__.get('_mixing_palette')
        if on:
            if win is None:
                win = self._mixing_palette = MixingPaletteWindow(self, brush_colour=lambda: self.line_color)
                win.colour_picked.connect(self._take_mixed_colour)
                win.shown_changed.connect(lambda _on: self._sync_real_paint())
                origin = self.image_label.mapToGlobal(QPoint(0, 0))
                win.move(origin.x() + 60, origin.y() + 120)
            win.show()
            win.raise_()
        elif win is not None:
            win.close()

    def _take_mixed_colour(self, colour):
        self.set_line_color(QColor(colour).name())
        self.status.showMessage(f"🎨 Brush colour from the mixing palette: {QColor(colour).name()}", 2500)

    def take_palette_knife(self, scrape=False):
        """🔪 The palette knife in hand: its blade tip (brushes.KNIFE), dragged
        flat and kept crosswise to the stroke - a band of paint as wide as the
        brush size, with sharp sides. *scrape*: in Push, shoving the paint
        already there along with the blade instead of laying more (tried:
        Smudge picked up the bare canvas and wiped a muddy band; Push moves
        the colours themselves, crisp-sided, a ridge where it stops)."""
        if not scrape:
            self.set_brush_mode('knife')        # (its blade, flat and crosswise: see _trail_settings)
            self._refresh_brush_window()
            return
        self.set_brush_mode('push')
        self.set_brush_texture(brushes.KNIFE)
        self._refresh_brush_window()
        self.status.showMessage(
            "🔪 Palette knife: pushes the paint that is there along with the blade (Push)" if scrape else
            "🔪 Palette knife: flat paint with sharp edges - with 🎨 Paint load and 🧵 a weave "
            "it skips over the threads as it runs thin", 5000)

    def _trail_settings(self, at=None):
        """The brush's settings for a stroke's StampTrail, with 🎨 Paint load;
        🔪 Knife: laid as Paint, the blade flat and crosswise to the stroke.
        *at*: where the stroke comes down (label coords), for a dirty brush."""
        load = self.paint_load
        s = dict(self.brush_settings, paint_load=load) if load else self.brush_settings
        if s.get('mode') in ('paint', 'knife'):
            dirt = self._brush_dirt(at)
            if dirt is not None:
                s = dict(s, dirty_rgb=dirt[0], dirty_left=dirt[1])
        if not s.get('jitter_on', True):
            s = dict(s, hue_jitter=0, sat_jitter=0, val_jitter=0)   # 🎲 switched off, the amounts kept
        fresh = self._jitter_fresh()
        if fresh < 1.0:
            s = dict(s, jitter_fresh=fresh)     # (Settle: what the strokes before left of the jitter)
        if s.get('mode') == 'water':
            # 💦 a mask, not paint: dragged flat, no colours of its own
            s = dict(s, flat=True, hue_jitter=0, sat_jitter=0, val_jitter=0)
        if s.get('mode') == 'knife':
            s = dict(s, mode='paint', angle_mode='direction', angle=0, flat=True)
            if not (s.get('hue_jitter') or s.get('sat_jitter') or s.get('val_jitter')):
                # 🔪 a knife loaded with paint not quite mixed: its colour in
                # lighter and darker streaks along the stroke (marbled), as a
                # knife lays it - unless the brush has a jitter of its own
                s.update(jitter_per_stamp='streaks', hue_jitter=3, sat_jitter=7, val_jitter=10)
        return s

    def _jitter_settings(self):
        """The brush settings as the colour jitter is to be read: switched off
        (🎲 'jitter_on' False), Hue / Sat / Value ± are none - the amounts stay."""
        s = self.brush_settings
        if s.get('jitter_on', True):
            return s
        return dict(s, hue_jitter=0, sat_jitter=0, val_jitter=0)

    def toggle_colour_jitter(self):
        """🎲 The colour jitter off / on again, its amounts kept."""
        on = not self.brush_settings.get('jitter_on', True)
        self.set_brush_setting('jitter_on', on)
        self._refresh_brush_window()
        s = self.brush_settings
        amounts = " ".join(f"{n}{int(s.get(k, 0) or 0)}" for n, k in zip("HSV", self._JITTER_KEYS)
                           if int(s.get(k, 0) or 0))
        if on:
            self.status.showMessage(f"🎲 Colour jitter on ({amounts})" if amounts else
                                    "🎲 Colour jitter on - but Hue / Sat / Value ± are all 0", 3000)
        else:
            self.status.showMessage("🎲 Colour jitter off - its amounts are kept, click 🎲 again "
                                    "to bring it back", 3000)

    def _brush_dirt(self, at=None, trail=None):
        """A dirty brush ('dirty' %): what is on the brush from before, as
        (0xRRGGBB, how much of it is left 0..1), or None (clean). The colour
        painted with before this one - it stays on the brush when another is
        picked, along with what that one was dirty with - or, 'dirty_from'
        'canvas', what is on screen where the stroke comes down (*at*, label
        coords). Every stroke wears it off (brushes.StampTrail) and what it
        left is where the next begins. *trail*: the stroke starting now."""
        own = self.line_color.rgb() & 0xFFFFFF
        st = self.__dict__.get('_dirt')
        if st is None:
            st = self._dirt = {'own': own, 'rgb': None, 'left': 0.0, 'trail': None, 'used': False}
        last = st['trail']
        if last is not None:
            st['left'] = last.dirt_left()
            st['trail'] = None
        if trail is not None:
            st['trail'] = trail
            st['used'] = True       # (this colour has been on the brush now)
            return None
        s = self.brush_settings
        amount = max(0.0, min(1.0, float(s.get('dirty', 0) or 0) / 100.0))
        if st['own'] != own and not st.get('used'):
            st['own'] = own         # (picked but never painted with: it was not on the brush)
        elif st['own'] != own:
            was = st['own']
            if st['rgb'] is not None and st['left'] > 0.01 and amount > 0.0:
                from random_image_viewer.drawing import pigment
                mix = pigment.mix if s.get('pigment', True) else brushes._mix
                was = mix(was, st['rgb'], amount * st['left'])
            st.update(own=own, rgb=was, left=1.0, used=False)
        if amount > 0.0 and s.get('dirty_from') == 'canvas' and at is not None:
            picked = self._sample_screen_color(at)
            if picked is not None:
                st.update(rgb=QColor(picked).rgb() & 0xFFFFFF, left=1.0)
        if st['rgb'] is None or st['left'] <= 0.004:
            return None
        return st['rgb'], st['left']

    def wash_brush(self):
        """A dirty brush washed: the next stroke is the brush colour alone."""
        st = self.__dict__.get('_dirt')
        if st is not None:
            st.update(rgb=None, left=0.0, trail=None, used=False, own=self.line_color.rgb() & 0xFFFFFF)
        self.status.showMessage("Brush washed: the next stroke is your colour alone", 3000)

    def _jitter_fresh(self, trail=None):
        """Colour jitter's Settle: how much of the jitter the strokes since
        the colour last changed have left, 1 all .. 0 none (brushes.StampTrail
        fades it on through each stroke). *trail*: the stroke starting now."""
        st = self.__dict__.get('_jitter_wear')
        # (a new colour, or another brush: the jitter fresh again - switching from
        # one tip to another, the new one began as worn as the last had become)
        rgb = (self.line_color.rgb(), self.brush_settings.get('texture'))
        if st is None or st['rgb'] != rgb:
            st = self._jitter_wear = {'rgb': rgb, 'trail': None, 'fresh': 1.0}
        last = st['trail']
        if last is not None:
            st['fresh'] = last.fresh()
            st['trail'] = None
        if trail is not None:
            st['trail'] = trail
        return st['fresh']

    def _save_brush_settings(self):
        self._settings.setValue("brush_settings", json.dumps(self.brush_settings))
        self._settings.setValue("brush_textures", json.dumps(self.brush_textures))

    def _main_brush_clicked(self):
        """🖌 (B): picked up - the Brush panel opens with it; clicked while in
        hand - the panel shows / hides (the brush stays the tool)."""
        main = self.free_draw_tool_btn
        panel = getattr(self, 'brush_texture_btn', None)
        if panel is None:
            return
        if main.was_on:
            panel.toggle()
        elif not panel.isChecked():
            panel.setChecked(True)

    def _update_brush_button(self):
        texture = self._brush_texture()
        main = getattr(self, 'free_draw_tool_btn', None)
        if main is not None and hasattr(main, 'set_image'):
            # 🖌 the main brush button shows the tip in use (Round: the round tip)
            tip = texture if texture is not None else brushes.load_texture(brushes.ROUND)
            dpr = self.devicePixelRatioF() if hasattr(self, 'devicePixelRatioF') else 1.0
            try:
                image = tip.thumbnail(max(24, int(round(28 * dpr)))) if tip is not None else None
            except Exception:
                image = None
            if image is not None:
                image.setDevicePixelRatio(dpr)
            main.set_image(image)
            name = texture.name if texture is not None else "Round"
            main.setToolTip(f"🖌 Brush (B): {name} - click to pick it up and open the Brush panel "
                            "(tip, mode, hairs ...); click again to show / hide the panel")
        btn = getattr(self, 'brush_texture_btn', None)
        if btn is None:
            return
        if texture is None:
            btn.setIcon(QIcon())
            btn.setText("🖌")
            btn.setToolTip("Brush tip: Round. Click for textured PNG brushes")
        else:
            btn.setText("")
            btn.setIcon(QIcon(QPixmap.fromImage(texture.thumbnail(20))))
            btn.setToolTip(f"Brush tip: {texture.name}. Click to change it or its settings")

    def _brush_window_textures(self):
        entries = []
        for path in [brushes.SOFT, brushes.HAIRS, brushes.OIL, brushes.FLAT, brushes.WATER, brushes.CHARCOAL, brushes.PENCIL,
                     brushes.INK, brushes.KNIFE, brushes.BRISTLES, brushes.RAKE, brushes.DUST,
                     brushes.SPRAY] + self.brush_textures:   # the built-in tips first
            texture = brushes.load_texture(path)
            if texture is not None:
                # (64: the Brush panel's grid of shapes shows them that big; its tips at 40)
                entries.append((path, texture.name, texture.thumbnail(64)))
        return entries

    def _on_panel_size(self, position, done):
        """The Brush panel's size slider: moves the toolbar's with it; the
        size is set as it moves, and applied in full once the drag ends."""
        size = self._brush_slider_to_size(position)
        slider = getattr(self, 'line_thickness_slider', None)
        if slider is not None:
            slider.blockSignals(True)
            slider.setValue(int(position))
            slider.blockSignals(False)
        if getattr(self, 'line_thickness_label', None) is not None:
            self.line_thickness_label.setText(f"{size}px")
        if done:
            self.update_line_thickness(size)
        else:
            self.line_thickness = size
            if self._brush_window is not None:
                self._brush_window.show_size(position, size)

    def _show_size_in_panel(self):
        win = getattr(self, '_brush_window', None)
        if win is not None:
            win.show_size(self._brush_size_to_slider(self.line_thickness), self.line_thickness)
            win.show_opacity(round(self.line_transparency * 100 / 255))

    def _on_panel_opacity(self, pct):
        """🖌 panel's Opacity: the DRAW panel's slider follows (and sets it)."""
        value = max(0, min(255, round(pct * 255 / 100)))
        slider = getattr(self, 'line_transparency_slider', None)
        if slider is not None and slider.value() != value:
            slider.setValue(value)          # -> update_line_transparency
        elif slider is None:
            self.update_line_transparency(value)
        win = getattr(self, '_brush_window', None)
        if win is not None:
            win.show_opacity(pct)

    def _refresh_brush_window(self):
        self._show_size_in_panel()
        if self._brush_window is not None:
            self._brush_window.set_textures(self._brush_window_textures(),
                                            self.brush_settings['texture'])
            self._brush_window.set_settings(self.brush_settings)
            self._refresh_brush_presets()

    def toggle_brush_window(self, checked):
        if checked:
            if self._brush_window is None:
                win = BrushWindow(self)
                win.texture_chosen.connect(self.set_brush_texture)
                win.setting_changed.connect(self.set_brush_setting)
                win.size_changed.connect(self._on_panel_size)
                win.opacity_changed.connect(self._on_panel_opacity)
                win.folder_requested.connect(self.choose_brush_folder)
                win.files_requested.connect(self.add_brush_files)
                win.remove_requested.connect(self.remove_brush_texture)
                win.reset_requested.connect(self.reset_brush_settings)
                win.closed.connect(lambda: self.brush_texture_btn.setChecked(False))
                win.drag_finished.connect(lambda: self._dock_dragged('brush'))
                win.gradient_colour_requested.connect(self.choose_gradient_color)
                win.preset_chosen.connect(self.apply_brush_preset)
                win.preset_save_requested.connect(self.save_brush_preset)
                win.preset_import_requested.connect(self.import_brush_presets)
                win.preset_export_requested.connect(self.export_brush_preset)
                win.preset_delete_requested.connect(self.delete_brush_preset)
                self._brush_window = win
                win.show_second_colour(self.second_color())     # (the shared one)
            self._refresh_brush_window()
            btn = self.free_draw_tool_btn       # (🖌 opens it now; the tip button is not shown)
            self._brush_window.move(self._brush_window_pos
                                    or btn.mapToGlobal(btn.rect().bottomLeft()) + QPoint(0, 4))
            self._brush_window.show()
            self._dock_place()          # docked (the default): on the right edge
            self._brush_window.raise_()
        elif self._brush_window is not None:
            self._brush_window_pos = self._brush_window.pos()
            self._brush_window.hide()

    def set_brush_texture(self, path):
        """Paint with the PNG at *path*, or the round pen for ''."""
        if path and brushes.load_texture(path) is None:
            self.status.showMessage(f"Could not read {os.path.basename(path)} as a brush")
            return
        old = self.brush_settings.get('texture', '') or ''
        if (path or '') != old:
            self._tip_keep(old)                 # the tip put down: its size and opacity kept
        self.brush_settings['texture'] = path
        self.brush_settings[f"texture_{self.brush_settings.get('mode', 'paint')}"] = path   # this mode's tip
        self._save_brush_settings()
        self._update_brush_button()
        if not self.free_draw_mode and hasattr(self, 'free_draw_tool_btn'):
            self.free_draw_tool_btn.setChecked(True)    # picking a tip means painting
        if (path or '') != old:
            self._tip_recall(path or '')        # ... and this one's come back
        self.apply_tool_cursor()
        name = brushes.load_texture(path).name if path else "Round"
        self.status.showMessage(f"Brush: {name}", 2000)
        self._sync_real_paint()

    # -- each tip its own size and opacity ---------------------------------
    #
    # A pencil is drawn thin and dense, a watercolour wash wide and thin: one
    # size and one opacity for every tip had each change of tip followed by two
    # sliders. A tip put down leaves its size and opacity behind (per mode: the
    # eraser's pencil is not the painter's), and has them back when picked again.

    def _tip_memory(self):
        mem = self.__dict__.get('_tip_mem')
        if mem is None:
            try:
                mem = json.loads(self._setting("tip_memory", "{}") or "{}")
            except (TypeError, ValueError):
                mem = {}
            self._tip_mem = mem = mem if isinstance(mem, dict) else {}
        return mem

    def _brush_size_now(self):
        """The brush's size - not a line tool's, when one of those is in hand."""
        sizes = getattr(self, '_tool_sizes', None)
        if sizes is not None and self._size_tool() != 'brush':
            return int(sizes.get('brush', self.line_thickness))
        return int(self.line_thickness)

    def _tip_keep(self, tip):
        key = f"{self.brush_settings.get('mode', 'paint')}|{tip or ''}"
        self._tip_memory()[key] = [self._brush_size_now(), int(self.line_transparency)]
        if self.__dict__.get('_settings') is not None:
            self._settings.setValue("tip_memory", json.dumps(self._tip_mem))

    def _tip_recall(self, tip):
        got = self._tip_memory().get(f"{self.brush_settings.get('mode', 'paint')}|{tip or ''}")
        if not (isinstance(got, list) and len(got) == 2):
            return                              # (never used: what is in hand stays)
        size, alpha = int(got[0]), max(0, min(255, int(got[1])))
        sizes = getattr(self, '_tool_sizes', None)
        if self._size_tool() == 'brush':
            if size != self.line_thickness:
                self.set_brush_size(size)
        elif sizes is not None:
            sizes['brush'] = size               # (a line tool in hand: the brush's, for later)
            self._settings.setValue("tool_sizes", json.dumps(sizes))
        if alpha != int(self.line_transparency):
            slider = self.__dict__.get('line_transparency_slider')
            if slider is not None:
                slider.setValue(alpha)          # -> update_line_transparency
            else:
                self.update_line_transparency(alpha)
        self._show_size_in_panel()

    def reset_brush_settings(self):
        """↺ in the Brush panel: every brush setting back to its default -
        the tip and the mode stay (size and colour are not brush settings)."""
        keep = {k: v for k, v in self.brush_settings.items()
                if k in ('texture', 'mode', 'panel_open') or (k.startswith(('texture_', 'size_'))
                                                and k not in brushes.DEFAULT_SETTINGS)}   # (each mode's tip and size too, not size_pressure)
        self.brush_settings = dict(brushes.DEFAULT_SETTINGS)
        self.brush_settings.update(keep)
        self.brush_settings['mix'] = brushes.MODE_MIX.get(self.brush_settings['mode'], 50)
        self._save_brush_settings()
        self._refresh_brush_window()
        self._update_brush_mode_button()
        self._update_brush_button()
        if self.free_draw_mode:
            self.apply_tool_cursor()
        self.status.showMessage("Brush settings reset to the defaults", 2000)

    def set_brush_setting(self, key, value):
        if key == 'dirty_wash':         # (the panel's button: nothing to keep)
            self.wash_brush()
            return
        if key == 'multi_add':          # 🎨 (the panel's +: the colour in hand onto the brush)
            cols = [c for c in (self.brush_settings.get('multi_colors') or []) if c]
            name = QColor(self.line_color).name()
            if name in cols:
                self.status.showMessage("That colour is on the brush already", 3000)
                return
            if len(cols) >= brushes.MULTI_MAX:
                self.status.showMessage(f"The brush carries {brushes.MULTI_MAX} colours beside its own: "
                                        "click one to take it off first", 4000)
                return
            self.brush_settings['multi_colors'] = cols + [name]
            self.brush_settings['multi_on'] = True
            self._save_brush_settings()
            self._refresh_brush_window()
            self.status.showMessage("On the brush. Now pick the colour to paint with: it goes beside it", 4000)
            return
        settings = self.brush_settings
        if key in ('mode', 'noise_kind', 'noise_size', 'noise_color'):
            # 🌫 (Noise's grain made once the setting rests - not for every step of a slider)
            timer = self.__dict__.get('_grain_timer')
            if timer is None:
                timer = self._grain_timer = QTimer(self)
                timer.setSingleShot(True)
                timer.timeout.connect(self._noise_grain_ready)
            timer.start(300)
        if key == 'mode' and value != settings['mode']:
            # Each mode keeps its own Mix / Carry / Tint.
            settings[f"mix_{settings['mode']}"] = settings['mix']
            settings['mix'] = settings.get(f"mix_{value}", brushes.MODE_MIX.get(value, 50))
        elif key == 'mix':
            settings[f"mix_{settings['mode']}"] = value
        size = None
        if key == 'mode' and value != settings['mode']:
            # ... and its own brush size: Erase big, Blend small, as left. The
            # brush's, not what is in hand: with a line tool out, the mode
            # took the line's 1 px for its size, and the line the mode's 81.
            brush = int(self.line_thickness)
            sizes = getattr(self, '_tool_sizes', None)
            if sizes is not None and self._size_tool() != 'brush':
                brush = int(sizes.get('brush', brush))
            settings[f"size_{settings['mode']}"] = brush
            size = int(settings.get(f"size_{value}") or brush)
            if sizes is not None:
                sizes['brush'] = size
                self._settings.setValue("tool_sizes", json.dumps(sizes))
            # ... and its own tip: hair to Blend, a chalk to Paint, as left.
            settings[f"texture_{settings['mode']}"] = settings.get('texture', '')
            tip = settings.get(f"texture_{value}")
            if tip is None and value == 'knife':
                tip = brushes.KNIFE             # 🔪 first time: the blade
            if tip is not None and (not tip or brushes.load_texture(tip) is not None):
                settings['texture'] = tip           # (a tip since deleted: the one in hand stays)
        settings[key] = value
        self._save_brush_settings()
        if (key in self._JITTER_KEYS or key == 'jitter_on') and self.__dict__.get('_jitter_knob') is not None:
            self._jitter_knob.update()      # 🎲 the knob shows the largest of the three
        if key in ('mode', 'line_stars'):
            self._recall_size_in_hand(size)     # whose size the slider is now
        if key == 'gradient_mid':
            self._regrade_last_gradient()
        if key == 'brush_blend':
            self._update_brush_blend_button()      # (picked in 🖌 too)
        if key == 'mode':
            self._refresh_brush_window()
            self._update_brush_mode_button()
            self._update_brush_button()
        if key in ('angle', 'angle_mode', 'mode', 'spray_spread', 'rake_tines', 'rake_tine',
                   'rake_wobble', 'soft_softness', 'hair_count', 'hair_vary', 'hair_ragged',
                   'hair_soft', 'hair_seed', 'hair_width', 'hair_flat', 'hair_shape',
                   'hair_wet', 'water_tip', 'charcoal_stick', 'oil_flat', 'pencil_tilt', 'oil_tip',
                   'flat_width', 'flat_streaks', 'flat_dry', 'flat_wet',
                   'hair_tip', 'charcoal_tip', 'pencil_tip', 'ink_tip') and self.free_draw_mode:
            self.apply_tool_cursor()

    def _add_brush_textures(self, paths):
        """Add PNGs to the list (unreadable ones are skipped); the first new
        one becomes the brush."""
        import hashlib

        def digest(p):
            try:
                with open(p, "rb") as f:
                    return hashlib.sha1(f.read()).hexdigest()
            except OSError:
                return None
        # The same image under another name or folder counts as imported too.
        seen = {digest(p) for p in self.brush_textures}
        added = []
        for path in paths:
            path = os.path.abspath(path)
            if path in self.brush_textures or brushes.load_texture(path) is None:
                continue
            h = digest(path)
            if h is not None and h in seen:
                continue
            seen.add(h)
            self.brush_textures.append(path)
            added.append(path)
        if added:
            self.set_brush_texture(added[0])
            self._refresh_brush_window()
            self.status.showMessage(f"Added {len(added)} brush texture{'s' if len(added) > 1 else ''}", 3000)
        else:
            self.status.showMessage("No new PNG brush textures there")
        return added

    def choose_brush_folder(self):
        start = os.path.dirname(self.brush_textures[-1]) if self.brush_textures else ""
        folder = QFileDialog.getExistingDirectory(self, "Folder of PNG brush textures", start)
        if folder:
            self._add_brush_textures(brushes.textures_in_folder(folder))

    def add_brush_files(self):
        start = os.path.dirname(self.brush_textures[-1]) if self.brush_textures else ""
        paths, _ = QFileDialog.getOpenFileNames(self, "PNG brush textures", start, "PNG images (*.png)")
        if paths:
            self._add_brush_textures(paths)

    def remove_brush_texture(self, path):
        if path in self.brush_textures:
            self.brush_textures.remove(path)
        if self.brush_settings['texture'] == path:
            self.brush_settings['texture'] = ''
            self._update_brush_button()
        for k, v in list(self.brush_settings.items()):
            if k.startswith('texture_') and v == path:
                self.brush_settings[k] = ''         # (no mode brings a removed tip back)
        self._save_brush_settings()
        self._refresh_brush_window()

    def _current_tilt(self):
        """The pen's (xTilt, yTilt) if a tablet event came in just now."""
        if self._tablet_tilt is not None and time.monotonic() - self._tablet_tilt_time < 0.25:
            return self._tablet_tilt
        return None

    def note_hover_move(self, pos):
        """The pen / mouse moving over the canvas, no stroke: which way it
        goes (screen, smoothed), so a tip turned by the stroke's direction
        shows that way before it touches - as its first stamps will lie."""
        if not self.free_draw_mode or self.is_drawing_free_stroke:
            return
        x, y = pos.x(), pos.y()
        last = self.__dict__.get('_hover_at')
        if last is None:
            self._hover_at = (x, y)
            return
        dx, dy = x - last[0], y - last[1]
        step = math.hypot(dx, dy)
        if step < self._HOVER_STEP_PX:
            return
        self._hover_at = (x, y)
        dx, dy = dx / step, dy / step
        old = self.__dict__.get('_hover_dir')
        if old is not None:
            dx, dy = old[0] * 0.6 + dx * 0.4, old[1] * 0.6 + dy * 0.4     # (a calm turn)
            n = math.hypot(dx, dy)
            if n < 1e-6:
                return
            dx, dy = dx / n, dy / n
        self._hover_dir = (dx, dy)
        self.refresh_texture_cursor()

    def refresh_texture_cursor(self):
        """Turn the outline cursor with the pen's lean or the stroke, when the
        turn has moved on by a step (it is rebuilt only then)."""
        if (not self.free_draw_mode or self._brush_texture() is None
                or not hasattr(self, 'image_label')):
            return
        now = time.monotonic()
        # (while painting: a turn every 0.1 s is enough - rebuilt and set
        # every 30 ms it was ~0.6 ms of each pen event, Windows' setCursor most of it)
        if now - getattr(self, '_cursor_refresh_t', 0.0) < (0.1 if self.is_drawing_free_stroke else 0.03):
            return
        self._cursor_refresh_t = now
        key = self._texture_cursor_key()
        shown = getattr(self, '_cursor_key', None)
        if key[:-2] == shown:
            return
        # A hand's lean trembles: on a 4° step's edge it flipped the cursor
        # to and fro. Only the angle changed, by less than 3°: left as it is.
        at = self.__dict__.get('_cursor_angle')
        if (at is not None and shown is not None and len(shown) == len(key) - 2
                and key[:2] == shown[:2] and key[3:-2] == shown[3:]):
            if abs((math.degrees(key[-2]) - at + 180.0) % 360.0 - 180.0) < 3.0:
                return
        self.image_label.setCursor(self._brush_cursor())

    def _pick_brush_colour(self, screen_pos):
        """Make the colour on screen at *screen_pos* (label coords) the brush
        colour, as the eyedropper would - but light: only the colour, its
        swatch and the picker follow, nothing is redrawn under a stroke that
        is just starting. Nothing there (off the picture): the colour stays."""
        picked = self._sample_screen_color(screen_pos)
        if picked is None:
            return
        self.line_color = QColor(picked)
        self.line_color.setAlpha(self.line_transparency)
        self._grad_node_colour(self.line_color)     # 🌈 a selected gradient node takes it too
        btn = getattr(self, 'line_color_btn', None)
        if btn is not None:
            btn.setStyleSheet(f"QToolButton {{ background-color: {self.line_color.name()}; "
                              f"border: 1px solid #666; }}")
        self._sync_color_popup()

    def toggle_pen_pressure(self, checked):
        """Toggle pen pressure sensitivity"""
        self.pen_pressure_enabled = checked
        # Reset current pressure and tablet pressure to default when disabled
        if not checked:
            self._current_pressure = 1.0
            self._tablet_pressure = 1.0
        # Update button appearance
        if hasattr(self, 'pen_pressure_btn'):
            self.pen_pressure_btn.setText("🎨" if checked else "✏")
            self.pen_pressure_btn.setToolTip("Pen Pressure: ON (varies thickness)" if checked else "Pen Pressure: OFF (fixed thickness)")
        
        # Clear caches to force redraw with new pressure setting
        if hasattr(self, '_lut_process_cache'):
            self._lut_process_cache.clear()
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        
        if self.current_image:
            self.display_image(self.current_image)
        
        self.status.showMessage(f"Pen pressure sensitivity {'enabled' if checked else 'disabled'}")

    def test_pen_pressure(self):
        """Test pen pressure detection - call this to check if your tablet is working"""
        print("🎨 PEN PRESSURE TEST: Click and drag with your pen/stylus to test pressure detection")
        print("🎨 PEN PRESSURE TEST: Look for pressure values in the console output")
        print("🎨 PEN PRESSURE TEST: If you see values other than 1.000, your tablet is working!")
        self.status.showMessage("Pen pressure test active - draw with your pen to check detection")

    def toggle_line_antialiasing(self, checked):
        """Toggle antialiasing for smoother line drawing"""
        self.line_antialiasing = checked
        # Clear caches to force redraw with new antialiasing setting
        if hasattr(self, '_lut_process_cache'):
            self._lut_process_cache.clear()
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        # Update button appearance
        if hasattr(self, 'antialiasing_btn'):
            self.antialiasing_btn.setText("✨" if checked else "⚡")
            self.antialiasing_btn.setToolTip("Antialiasing: ON (Smoother)" if checked else "Antialiasing: OFF (Faster)")
        if self.current_image:
            self.display_image(self.current_image)
        self.status.showMessage(f"Line antialiasing {'enabled' if checked else 'disabled'}")

    @classmethod
    def _brush_slider_to_size(cls, pos):
        """Slider position (0-_BRUSH_STEPS) -> brush size in px."""
        frac = max(0.0, min(float(cls._BRUSH_STEPS), float(pos))) / cls._BRUSH_STEPS
        return max(1, min(cls._BRUSH_MAX, int(round(1 + (frac ** 2) * (cls._BRUSH_MAX - 1)))))

    @classmethod
    def _brush_size_to_slider(cls, size):
        """Brush size in px -> slider position (0-_BRUSH_STEPS)."""
        size = max(1, min(cls._BRUSH_MAX, int(size)))
        frac = ((size - 1) / float(cls._BRUSH_MAX - 1)) ** 0.5
        return int(round(frac * cls._BRUSH_STEPS))

    def _on_brush_slider_changed(self, pos):
        """Slider moved: show the size, and only re-render when not dragging."""
        size = self._brush_slider_to_size(pos)
        if getattr(self, 'line_thickness_label', None) is not None:
            self.line_thickness_label.setText(f"{size}px")
        win = getattr(self, '_brush_window', None)
        if win is not None:
            win.show_size(pos, size)
        if self.line_thickness_slider.isSliderDown():
            # Mid-drag: keep it cheap. Strokes already carry their own size, so
            # nothing on the canvas restyles while the value moves.
            self.line_thickness = size
        else:
            self.update_line_thickness(size)

    def _on_brush_slider_released(self):
        """Commit the size once the drag ends."""
        self.update_line_thickness(
            self._brush_slider_to_size(self.line_thickness_slider.value()))

    def set_brush_size(self, size):
        """Set the brush size from code, keeping the slider and label in step."""
        size = max(1, min(self._BRUSH_MAX, int(size)))
        slider = getattr(self, 'line_thickness_slider', None)
        if slider is not None:
            slider.blockSignals(True)
            slider.setValue(self._brush_size_to_slider(size))
            slider.blockSignals(False)
        if getattr(self, 'line_thickness_label', None) is not None:
            self.line_thickness_label.setText(f"{size}px")
        self.update_line_thickness(size)

    # -- ⟷ scrub knobs (DRAW panel) ---------------------------------------

    def _on_size_knob(self, position, done):
        """⟷ Size knob scrubbed: the size as the panel slider sets it, and
        the brush's outline at its real size under the panel meanwhile."""
        self._on_panel_size(int(round(position)), done)
        preview = self.__dict__.get('_scrub_preview')
        if preview is None:
            return
        if done:
            # (let go, or a wheel step: shown a moment, then gone)
            QTimer.singleShot(450, self._hide_scrub_preview)
            if getattr(self, 'free_draw_mode', False):
                self.apply_tool_cursor()
        try:
            pixmap = self._brush_cursor().pixmap()
        except Exception:
            pixmap = None
        if pixmap is not None and not pixmap.isNull():
            preview.show_under(self._size_knob, pixmap)

    def _hide_scrub_preview(self):
        preview = self.__dict__.get('_scrub_preview')
        if preview is None:
            return
        for knob in (self.__dict__.get('_size_knob'), self.__dict__.get('_jitter_knob')):
            if knob is not None and knob.is_scrubbing():
                return
        preview.hide()

    def _jitter_amount(self):
        """🎲 The knob's one number: the largest of Hue ±, Sat ±, Value ±."""
        s = self.brush_settings
        return max(int(s.get(k, 0) or 0) for k in self._JITTER_KEYS)

    def _on_opacity_knob(self, pct, done):
        """◑ Opacity knob scrubbed: as the DRAW panel's slider (which sets it)."""
        slider = self.__dict__.get('line_transparency_slider')
        value = max(0, min(255, int(round(pct * 255 / 100))))
        if slider is not None:
            slider.setValue(value)
        else:
            self.update_line_transparency(value)

    def _on_jitter_knob_start(self):
        """A drag on 🎲 starts: the three jitters keep the proportions they have."""
        s = self.brush_settings
        now = [int(s.get(k, 0) or 0) for k in self._JITTER_KEYS]
        top = max(now)
        self._jitter_share = tuple(v / top for v in now) if top > 0 else self._JITTER_SHARE

    def _on_jitter_knob(self, amount, done):
        """🎲 Jitter knob scrubbed: Hue ±, Sat ± and Value ± scaled together;
        a sample stroke with that much jitter under the panel meanwhile."""
        share = self.__dict__.get('_jitter_share')
        if share is None:
            self._on_jitter_knob_start()
            share = self._jitter_share
        s = self.brush_settings
        s['jitter_on'] = True       # (scrubbed: it is wanted)
        values = [int(round(amount * k)) for k in share]
        for key, value in zip(self._JITTER_KEYS, values):
            s[key] = value
        if done:
            self._jitter_share = None
            self._save_brush_settings()
            self._refresh_brush_window()
            if not self._jitter_knob.is_scrubbing():
                QTimer.singleShot(500, self._hide_scrub_preview)
        # The sample stroke: laid at most every ~50 ms while dragging.
        self._jitter_wanted = int(round(amount))
        if not self.__dict__.get('_jitter_pending'):
            self._jitter_pending = True
            QTimer.singleShot(0 if done else 40, self._show_jitter_sample)

    def _show_jitter_sample(self):
        self._jitter_pending = False
        preview = self.__dict__.get('_scrub_preview')
        knob = self.__dict__.get('_jitter_knob')
        if preview is None or knob is None:
            return
        amount = self.__dict__.get('_jitter_wanted', 0)
        try:
            pixmap = self._jitter_sample_pixmap()
        except Exception as e:
            print(f"🎲 jitter sample failed: {e!r}")
            pixmap = None
        if pixmap is not None:
            preview.show_under(knob, pixmap, f"Colour jitter  {amount}", amount / 100.0, card=True)

    def _jitter_sample_pixmap(self, w=220, h=86):
        """A short S-stroke with the brush as set now (in Paint, its blend
        mode left out), as a sample of the colour jitter."""
        dpr = self.image_label.devicePixelRatioF() if hasattr(self, 'image_label') else 1.0
        settings = dict(self.brush_settings)
        settings.update(mode='paint', brush_blend='Normal', size_pressure=False, opacity_pressure=False,
                        smoothing=0, scatter=0)
        path = settings['texture'] or brushes.ROUND
        settings['texture'] = path
        if path == brushes.SPRAY:
            path = brushes.spray_path(settings, 26)
        elif path == brushes.RAKE:
            path = brushes.rake_path(settings)
        elif path == brushes.SOFT:
            path = brushes.soft_path(settings)
        elif path == brushes.WATER:
            path = brushes.water_path(settings)
        elif path == brushes.CHARCOAL:
            path = brushes.charcoal_path(settings)
        elif path == brushes.PENCIL:
            path = brushes.pencil_path(settings)
        elif path == brushes.INK:
            path = brushes.ink_path(settings)
        elif path == brushes.OIL:
            path = brushes.oil_path(settings)
        elif path == brushes.FLAT:
            path = brushes.flat_path(settings)
        texture = brushes.load_texture(path)
        if texture is None:
            return None
        W, H = int(w * dpr), int(h * dpr)
        image = QImage(W, H, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        size = max(8.0, min(30.0, float(self.line_thickness))) * dpr
        trail = brushes.StampTrail(settings, texture, QColor(self.line_color), size, QTransform(), False)
        stamps = []
        n = 40
        for i in range(n + 1):
            t = i / n
            x = W * (0.1 + 0.8 * t)
            y = H * (0.5 - 0.26 * math.sin(t * 2 * math.pi))
            stamps += trail.add(x, y, 1.0) or []
        stamps += trail.finish(1.0) or []
        p = QPainter(image)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        brushes.paint_stamps(p, trail.texture, stamps, QTransform(), (W, H), flat=trail.settings['flat'])
        p.end()
        pixmap = QPixmap.fromImage(image)
        pixmap.setDevicePixelRatio(dpr)
        return pixmap

    def step_brush_size(self, sign):
        """[ / ]: brush size down / up by about a tenth (at least 1 px), so
        fine sizes move finely and big ones quickly."""
        size = self.line_thickness
        step = max(1, int(round(size * 0.1)))
        self.set_brush_size(size + sign * step)
        self.status.showMessage(f"Brush size {self.line_thickness}px", 1500)

    def _size_tool(self):
        """Which tool the size slider sets now: 'line', 'hline' (ruler),
        'free_line', 'polyline', 'brush' - or None. A line or shape
        that runs the brush (any mode but Paint) has the brush's size,
        that mode's own."""
        if (self._brush_mode_for_marks() is not None
                and (getattr(self, 'free_line_drawing_mode', False)
                     or getattr(self, 'fill_mode', None) not in (None, 'gradient'))):
            return 'brush'
        if getattr(self, 'free_line_drawing_mode', False):
            return self._line_size_key('free_line')
        if getattr(self, 'line_drawing_mode', False):
            return 'line'
        if getattr(self, 'horizontal_line_drawing_mode', False):
            return 'hline'
        if getattr(self, 'fill_mode', None) == 'polyline':
            return self._line_size_key('polyline')
        if getattr(self, 'free_draw_mode', False):
            return 'brush'
        return None

    def _line_size_key(self, tool):
        """Which remembered size *tool* (free_line / polyline) uses: ✨ star
        bands keep a width of their own."""
        return 'star_band' if self.brush_settings.get('line_stars') else tool

    def _recall_mode_size(self):
        """A line or shape about to run the brush: as big as that mode's brush."""
        sizes = getattr(self, '_tool_sizes', None)
        if sizes is not None and not sizes.get('brush'):
            mode = self.brush_settings.get('mode', 'paint')
            sizes['brush'] = int(self.brush_settings.get(f"size_{mode}") or self.line_thickness)
        self._recall_tool_size('brush')

    def _recall_size_in_hand(self, size=None):
        """The mode or an option changed: the size of what is in hand now."""
        if getattr(self, 'free_line_drawing_mode', False):
            self._recall_line_size('free_line')
        elif getattr(self, 'fill_mode', None) == 'polyline':
            self._recall_line_size('polyline')
        elif self._size_tool() == 'brush':
            self._recall_mode_size()
        elif size and self._size_tool() is None:
            self.set_brush_size(size)           # (nothing with a size of its own)

    def _recall_line_size(self, tool):
        if self._brush_mode_for_marks() is not None:
            self._recall_mode_size()            # the brush runs along it
            return
        key = self._line_size_key(tool)
        sizes = getattr(self, '_tool_sizes', None)
        if key == 'star_band' and sizes is not None:
            # (a line never sized: thin when the stars go off, not a band wide)
            sizes.setdefault(tool, min(8, int(self.line_thickness)))
            if key not in sizes:
                self.set_brush_size(self._STAR_BAND)    # (saved as the band's, its first time)
        self._recall_tool_size(key)

    def _recall_tool_size(self, tool):
        """*tool* picked up: the size it was last used with comes back (one
        size for all of them had a fine ruler line come out as thick as the
        last brush stroke). The first time, it takes the size there is."""
        sizes = getattr(self, '_tool_sizes', None)
        if sizes is None:
            return
        size = sizes.get(tool)
        if size is None:
            sizes[tool] = int(self.line_thickness)
            self._settings.setValue("tool_sizes", json.dumps(sizes))
        elif size != self.line_thickness:
            self.set_brush_size(size)

    def update_line_thickness(self, value):
        self.line_thickness = max(1, min(self._BRUSH_MAX, int(value)))
        tool = self._size_tool()
        sizes = getattr(self, '_tool_sizes', None)
        if tool is not None and sizes is not None and sizes.get(tool) != self.line_thickness:
            sizes[tool] = self.line_thickness       # remembered for this tool (see _recall_tool_size)
            self._settings.setValue("tool_sizes", json.dumps(sizes))
        if getattr(self, 'line_thickness_label', None) is not None:
            self.line_thickness_label.setText(f"{self.line_thickness}px")
        self._show_size_in_panel()
        if getattr(self, 'free_draw_mode', False) and hasattr(self, 'image_label'):
            self.image_label.setCursor(self._brush_cursor())   # the ring follows the size
        # Clear LUT cache since line appearance changed
        if hasattr(self, '_lut_process_cache'):
            self._lut_process_cache.clear()
        # Clear enhancement cache to force full redraw with new thickness
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        # Marks and the crosshair / grid guides all keep the size they were
        # made with, so a new size only needs a repaint for older marks.
        if self.current_image and self._marks_follow_live_style():
            self.display_image(self.current_image)

    def update_line_transparency(self, value):
        """Set the transparency the next marks are drawn with.

        Nothing is redrawn: every mark keeps the colour (alpha included) it
        was drawn with, so the slider cannot change what is on screen. It used
        to clear every cache and render the whole picture again on each tick,
        and a drag sends dozens of ticks - the program seemed to hang.
        """
        self.line_transparency = value
        self.line_color.setAlpha(value)
        label = getattr(self, 'line_opacity_label', None)
        if label is not None:
            label.setText(f"{round(value * 100 / 255)}%")
        win = getattr(self, '_brush_window', None)
        if win is not None:
            win.show_opacity(round(value * 100 / 255))     # the 🖌 panel's twin
        knob = self.__dict__.get('_opacity_knob')
        if knob is not None and not knob.is_scrubbing():
            knob.update()                                   # ◑ in PAINT too
