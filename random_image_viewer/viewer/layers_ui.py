"""Layers as the user works them: the window, add / remove / merge, canvas colour, snapshots.

A part of the main window (RandomImageViewer inherits LayersMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import os

from PySide6.QtWidgets import QApplication, QLabel, QFileDialog, QToolButton, QMenu, QGraphicsOpacityEffect
from PySide6.QtGui import QPixmap, QPainter, QColor, QImageReader, QImage, QCursor, QBrush
from PySide6.QtCore import Qt, QTimer, QRect, QRectF, QPointF, QPropertyAnimation, QPoint
from random_image_viewer.constants import IMAGE_EXTENSIONS
from random_image_viewer.image_utils import read_qimage, is_animated_image, is_video_file, is_audio_file
from random_image_viewer.widgets.layer_window import LayerWindow
from random_image_viewer.drawing.layers import Layer, MARK_FIELDS
from random_image_viewer.drawing import transform as mark_transform
from random_image_viewer.widgets.color_picker_popup import ColorPickerPopup


class LayersMixin:
    # -- layers ---------------------------------------------------------------

    def _bind_layer(self, layer):
        """Make *layer* the active one. The viewer's mark lists become its lists,
        not copies, so every tool draws, undoes and erases on it unawares."""
        if getattr(self, '_sel', None) is not None and self._sel['layer'] is not layer:
            self.commit_selection()     # a transform belongs to the layer it began on
        self.active_layer = layer
        for field in MARK_FIELDS:
            setattr(self, field, layer.marks[field])

    def _layers_plain(self):
        return all(layer.is_plain() for layer in self.layers) and not self._fx_layers_on()

    def _layers_signature(self):
        return "|".join([str(self._canvas_key())] + [layer.signature() for layer in self.layers])

    def _redraw_layers(self):
        self._update_layer_chip()
        self._invalidate_line_caches()
        if self.current_image:
            self.display_image(self.current_image)

    def _update_layer_chip(self):
        """The status bar chip: the layer drawn on now, with ✨ when the
        effects reach it, 📄 for a canvas layer, dimmed and struck through
        while it is hidden."""
        chip = getattr(self, 'layer_chip', None)
        if chip is None or not getattr(self, 'layers', None):
            return
        layer = self.active_layer
        if len(self.layers) < 2 and layer.fill is None:
            chip.hide()
            return
        marks = ("📄 " if layer.fill is not None else "") + layer.name
        try:
            reached = layer.effects and self._any_effect_on()
        except AttributeError:      # still starting up: no effect settings yet
            reached = False
        if reached:
            marks += " ✨"
        chip.setText(f"✎ {marks}")
        position = len(self.layers) - self.layers.index(layer)
        chip.setToolTip(f"Drawing on {layer.name} ({position} of {len(self.layers)} from the top)"
                        + ("" if layer.visible else " - hidden: drawing shows it again")
                        + ". Click for 📚 Layers")
        color = "#d6dade" if layer.visible else "#6f757b"
        strike = "" if layer.visible else "text-decoration: line-through;"
        # min-height: the app's 24 px for buttons plus this 1 px border made
        # it 2 px taller than the bar - shown at the 2nd layer, it grew the
        # status bar, the canvas shrank and the docked panels jumped (once,
        # at the first added layer). 20 + border fits the bar as it is.
        # (the bar's own background: a long message running under it does not show through)
        bar_bg = self.statusBar().palette().color(self.statusBar().backgroundRole()).name()
        chip.setStyleSheet(
            f"QToolButton {{ color: {color}; font-size: 10px; padding: 0 6px; min-height: 20px; {strike}"
            f" border: 1px solid #4a4f55; border-radius: 8px; background: {bar_bg}; }}"
            f" QToolButton:hover {{ border-color: #8a9096; }}")
        chip.show()
        self._place_layer_chip()

    def _place_layer_chip(self):
        """The layer chip centred in the status bar (see its setup)."""
        chip = self.__dict__.get('layer_chip')
        if chip is None or not chip.isVisible():
            return
        bar = self.statusBar()
        chip.adjustSize()
        x = (bar.width() - chip.width()) // 2
        y = (bar.height() - chip.height()) // 2
        if chip.pos() != QPoint(x, y):
            chip.move(x, y)
        chip.raise_()

    def _update_layer_badge(self, flash=False):
        """◧ Studio: the ✎ badge at the top of the canvas - the layer painted
        on now, its colour dot, place in the stack, ⛰ / blend / opacity,
        struck through while hidden. *flash*: it just changed."""
        import html
        label = getattr(self, 'image_label', None)
        if label is None or not getattr(self, 'layers', None):
            return
        badge = self.__dict__.get('_layer_badge')
        if not getattr(self, 'studio_mode', False):
            if badge is not None:
                badge.dismiss()
            return
        if badge is None:
            from random_image_viewer.widgets.layer_badge import LayerBadge
            badge = self._layer_badge = LayerBadge(label)
        layer = self.active_layer
        extras = []
        if layer.impasto:
            extras.append("⛰")
        if layer.blend != 'Normal':
            extras.append(layer.blend)
        if layer.opacity != 100:
            extras.append(f"{layer.opacity}%")
        name = ("📄 " if layer.fill is not None else "") + html.escape(layer.name)
        badge.show_layer(name, getattr(layer, 'tag', QColor("#8ab4f8")),
                         len(self.layers) - self.layers.index(layer), len(self.layers),
                         hidden=not layer.visible, extras=" · ".join(extras), flash=flash)

    def _flash_layer_name(self, layer):
        """The layer's name over the picture's corner for a moment, fading
        out - the cue at the moment it changes, where the eye is."""
        label = getattr(self, '_layer_flash', None)
        if label is None:
            from PySide6.QtWidgets import QGraphicsOpacityEffect
            label = self._layer_flash = QLabel(self.image_label)
            label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            label.setStyleSheet(
                "QLabel { color: #f1f3f4; background: rgba(32, 33, 36, 190); font-size: 13px;"
                " padding: 4px 10px; border-radius: 10px; }")
            effect = QGraphicsOpacityEffect(label)
            label.setGraphicsEffect(effect)
            self._layer_flash_anim = QPropertyAnimation(effect, b"opacity", self)
            self._layer_flash_anim.setDuration(1400)
            self._layer_flash_anim.setKeyValueAt(0.0, 1.0)
            self._layer_flash_anim.setKeyValueAt(0.6, 1.0)
            self._layer_flash_anim.setKeyValueAt(1.0, 0.0)
            self._layer_flash_anim.finished.connect(label.hide)
        label.setText(f"✎ {'📄 ' if layer.fill is not None else ''}{layer.name}"
                      + ("" if layer.visible else "  (hidden)"))
        label.adjustSize()
        # Beside the pointer, where the eye is (a fixed corner can lie under
        # a tool panel); kept inside the picture area.
        area = self.image_label.rect()
        at = self.image_label.mapFromGlobal(QCursor.pos())
        if not area.contains(at):
            at = QPoint(area.width() // 2, area.height() // 2)
        x = min(max(8, at.x() + 22), max(8, area.width() - label.width() - 8))
        y = min(max(8, at.y() + 18), max(8, area.height() - label.height() - 8))
        label.move(x, y)
        label.show()
        label.raise_()
        self._layer_flash_anim.stop()
        self._layer_flash_anim.start()

    def _refresh_layer_window(self):
        self._update_layer_chip()
        self._update_layer_badge()
        self._push_group_swatches()     # 📸 a layer's kept colours come and go with it
        if self._layer_window is not None:
            self._layer_window.set_layers(self.layers, self.active_layer)
            self._layer_window.set_background(self.canvas_color, self.canvas_clear)
            self._layer_window.set_picture(
                self.image_visible,
                None if self.under_canvas is None else self.under_canvas_visible,
                self.picture_opacity, self.picture_blend)

    def set_canvas_color(self, color):
        """The background layer: what shows around the picture, and instead of
        it when hidden. Marks can be drawn on it like on the picture."""
        if not color.isValid() or (color == self.canvas_color and not self.canvas_clear):
            return
        self.canvas_color = QColor(color)
        self._settings.setValue("canvas_color", self.canvas_color.name())
        if self.canvas_clear:           # (a colour picked: a colour wanted, not ▦)
            self.canvas_clear = False
            self._settings.setValue("canvas_clear", False)
        if self._layer_window is not None:
            self._layer_window.set_background(self.canvas_color, self.canvas_clear)
        self._layer_redraw_timer.start()    # a picker drag sends many of these
        self._sync_real_paint()             # (🧴 the panel's swatch)

    @classmethod
    def _checker_tile(cls):
        if cls._CHECKER is None:
            n = 8
            tile = QPixmap(2 * n, 2 * n)
            tile.fill(QColor('#8c8c8c'))
            p = QPainter(tile)
            light = QColor('#a9a9a9')
            p.fillRect(0, 0, n, n, light)
            p.fillRect(n, n, n, n, light)
            p.end()
            cls._CHECKER = tile
        return cls._CHECKER

    def _canvas_brush(self):
        """What the background layer is laid with: its colour, or ▦ the checkerboard."""
        if self._canvas_override is not None:
            return QBrush(self._canvas_override)
        if self.__dict__.get('canvas_clear'):
            return QBrush(self._checker_tile())
        return QBrush(self.canvas_color)

    def _canvas_key(self):
        """The background, for the caches' keys."""
        if self._canvas_override is not None:
            return ('over', self._canvas_override.rgba())
        return 'clear' if self.__dict__.get('canvas_clear') else self.canvas_color.rgba()

    def _fill_canvas(self, target):
        """*target* (QPixmap / QImage) filled with the background layer."""
        brush = self._canvas_brush()
        if brush.style() == Qt.SolidPattern:
            target.fill(brush.color())
            return
        p = QPainter(target)
        p.fillRect(QRect(0, 0, target.width(), target.height()), brush)
        p.end()

    def set_canvas_clear(self, on):
        """▦ in 📚: the background see-through (a checkerboard), or its colour."""
        on = bool(on)
        if on == self.canvas_clear:
            return
        self.canvas_clear = on
        self._settings.setValue("canvas_clear", on)
        if self._layer_window is not None:
            self._layer_window.set_background(self.canvas_color, on)
        self._layer_redraw_timer.start()
        self.status.showMessage("▦ Background see-through - 💾 View as shown saves it transparent"
                                if on else "Background colour", 3000)

    def _view_see_through(self):
        """The view as shown with the background transparent: drawn once on
        black and once on white - where the two differ, the background
        showed through (that much), so effects and soft edges come out right
        whatever the effects do. None when it cannot."""
        try:
            import numpy as np
            shots = []
            for colour in (QColor(0, 0, 0), QColor(255, 255, 255)):
                self._canvas_override = colour
                self._force_cpu_frame = True
                try:
                    self._display_image_now(self.current_image)
                finally:
                    self._force_cpu_frame = False
                    self._canvas_override = None
                pm = self.image_label.pixmap()
                if pm is None or pm.isNull():
                    return None
                shots.append(pm.toImage().convertToFormat(QImage.Format_RGB32))
            # (and the view as it was)
            self._force_cpu_frame = True
            try:
                self._display_image_now(self.current_image)
            finally:
                self._force_cpu_frame = False
            self._cpu_frame_stale = False
            black, white = shots
            if black.size() != white.size():
                return None
            w, h = black.width(), black.height()

            def arr(img):
                a = np.frombuffer(img.constBits(), np.uint8).reshape(h, img.bytesPerLine())
                return a[:, :w * 4].reshape(h, w, 4)[:, :, :3].astype(np.float32)

            b, wh = arr(black), arr(white)
            alpha = np.clip(1.0 - (wh - b).mean(axis=2) / 255.0, 0.0, 1.0)
            rgb = np.where(alpha[..., None] > 1e-3, b / np.maximum(alpha[..., None], 1e-3), 0)
            out = np.empty((h, w, 4), np.uint8)
            out[:, :, :3] = np.clip(rgb + 0.5, 0, 255).astype(np.uint8)
            out[:, :, 3] = (alpha * 255 + 0.5).astype(np.uint8)
            image = QImage(out.data, w, h, w * 4, QImage.Format_ARGB32).copy()
            image.setDevicePixelRatio(black.devicePixelRatio())
            return image
        except Exception as e:
            print(f"▦ see-through view failed: {e!r}")
            return None

    def choose_canvas_color(self, anchor=None):
        """Drop the line colour's picker under the background swatch (or
        *anchor*: the Real paint panel's), in its own copy, so the canvas
        follows it live against the picture."""
        popup = self._canvas_popup
        btn = anchor if anchor is not None else self._layer_window.background_button
        if popup is None:
            popup = ColorPickerPopup(self)
            popup.set_title("Background")
            popup.color_picked.connect(self.set_canvas_color)
            self._canvas_popup = popup
        popup.set_anchor(btn)
        # The swatch toggles, like the colour button.
        if popup.isVisible():
            if popup.is_pinned():
                self._canvas_popup_pos = popup.pos()
            popup.hide()
            return
        popup.set_color(self.canvas_color)
        popup.set_palette_colors(self._snapped_colors())
        popup.adjustSize()
        self._place_color_popup(popup, btn, self._canvas_popup_pos)
        popup.show()
        popup.raise_()

    # -- the second colour ---------------------------------------------
    #
    # As a paint program's background colour: one, shared - the \U0001F308
    # gradient's other end. Shown beside the pen colour in \U0001F3A8, set by
    # Alt+click (a palette swatch, the eyedropper) or its own swatch,
    # swapped with X / ⇄. Kept between sessions.

    def second_color(self):
        c = self.__dict__.get('_second_color')
        if c is None:
            c = QColor(str(self._settings.value(
                "second_color", self.brush_settings.get('gradient_to') or "#f0a030")))
            if not c.isValid():
                c = QColor("#f0a030")
            self._second_color = c
        return QColor(c)

    def set_second_color(self, color, to_gradient=False, from_picker=False):
        """The second colour is *color*: everywhere it shows, and the
        gradient's other end. *to_gradient*: the gradient goes to it now
        (it was picked for the gradient), not only when set to a colour."""
        c = QColor(color)
        if not c.isValid():
            return
        c.setAlpha(255)
        self._second_color = c
        try:
            self._settings.setValue("second_color", c.name())
        except Exception:
            pass
        win = getattr(self, '_brush_window', None)
        if win is not None:
            if to_gradient:
                win.set_gradient_colour(c)
            else:
                win.show_second_colour(c)
        elif to_gradient or self.brush_settings.get('gradient_to'):
            self.set_brush_setting('gradient_to', c.name())
        popup = getattr(self, '_color_popup', None)
        if popup is not None:
            popup.set_second_color(c)
        gp = self.__dict__.get('_gradient_popup')
        if gp is not None and gp.isVisible() and not from_picker:
            gp.set_color(c)
        if not from_picker:
            self.status.showMessage(f"Second colour {c.name()} (the \U0001F308 gradient's other end) "
                                    "- X swaps it with the pen colour", 2500)

    def swap_colors(self):
        """X / ⇄: the pen colour and the second colour change places."""
        pen, second = QColor(self.line_color), self.second_color()
        self.set_line_color(second.name())
        self.set_second_color(pen)
        self._sync_color_popup(force=True)

    def _palette_swatch_clicked(self, hex_color):
        """A 💉 palette / value swatch: the pen colour - Alt: the second colour."""
        if QApplication.keyboardModifiers() & Qt.AltModifier:
            self.set_second_color(QColor(hex_color))
        else:
            self.set_line_color(hex_color)

    def choose_gradient_color(self):
        """🌈 The gradient's second colour: Ova's colour picker (the palette
        row with it) under the brush panel's swatch, live as it moves."""
        win = getattr(self, '_brush_window', None)
        if win is None:
            return
        self._open_second_picker(win.gradient_swatch(), to_gradient=True)

    def _pick_second_from_popup(self):
        """🎨's second-colour swatch clicked: the picker for it, beside."""
        popup = getattr(self, '_color_popup', None)
        if popup is not None:
            self._open_second_picker(popup._second_btn, to_gradient=False)

    def _open_second_picker(self, anchor, to_gradient):
        """Ova's colour picker for the second colour, under *anchor*."""
        popup = self.__dict__.get('_gradient_popup')
        if popup is None:
            popup = ColorPickerPopup(self)
            popup.set_title("Second colour")
            popup.color_picked.connect(
                lambda c: self.set_second_color(c, to_gradient=getattr(popup, '_to_gradient', False),
                                                from_picker=True))
            self._gradient_popup = popup
        popup._to_gradient = to_gradient
        popup.set_anchor(anchor)
        if popup.isVisible():               # the swatch toggles, like the colour button
            if popup.is_pinned():
                self._gradient_popup_pos = popup.pos()
            popup.hide()
            return
        popup.set_color(self.second_color())
        popup.set_palette_colors(self._snapped_colors())
        popup.adjustSize()
        self._place_color_popup(popup, anchor, self.__dict__.get('_gradient_popup_pos'))
        popup.show()
        popup.raise_()

    def _ensure_layer_window(self):
        if self._layer_window is None:
            win = LayerWindow(self)
            win.drag_finished.connect(lambda: self._dock_dragged('layers'))
            win.layer_selected.connect(self.select_layer)
            win.visibility_changed.connect(self.set_layer_visible)
            win.lock_changed.connect(self.set_layer_locked)
            win.name_changed.connect(self.rename_layer)
            win.opacity_changed.connect(self.set_layer_opacity)
            win.blend_changed.connect(self.set_layer_blend)
            win.effects_changed.connect(self.set_layer_effects)
            win.impasto_changed.connect(self.set_layer_impasto)
            win.add_requested.connect(self.add_layer)
            win.canvas_requested.connect(self.add_canvas_layer)
            win.import_requested.connect(self.import_image_to_layer)
            win.pass_requested.connect(self.pass_to_layer)
            win.remove_requested.connect(self.remove_layer)
            win.merge_requested.connect(self.merge_layer_down)
            win.all_visible_requested.connect(self.toggle_all_layers_visible)
            win.move_requested.connect(self.move_layer)
            win.background_requested.connect(self.choose_canvas_color)
            win.background_clear_toggled.connect(self.set_canvas_clear)
            win.picture_toggled.connect(self.toggle_image_visibility)
            win.under_canvas_toggled.connect(self.set_under_canvas)
            win.picture_opacity_changed.connect(self.set_picture_opacity)
            win.picture_blend_changed.connect(self.set_picture_blend)
            win.closed.connect(lambda: self.layers_btn.setChecked(False))
            self._layer_window = win
        self._refresh_layer_window()
        return self._layer_window

    def toggle_layer_window(self, checked):
        if checked:
            win = self._ensure_layer_window()
            btn = self.layers_btn
            win.move(self._layer_window_pos or btn.mapToGlobal(btn.rect().bottomLeft()) + QPoint(0, 4))
            win.show()
            self._dock_place()          # docked (the default): down the left edge
            win.raise_()
        elif self._layer_window is not None:
            self._layer_window_pos = self._layer_window.pos()
            self._layer_window.hide()

    def select_layer(self, layer):
        changed = layer is not getattr(self, 'active_layer', None)
        self._bind_layer(layer)
        self._refresh_layer_window()
        self.status.showMessage(f"Drawing on {layer.name}", 2000)
        if changed:
            if getattr(self, 'studio_mode', False):
                self._update_layer_badge(flash=True)    # ◧ the badge at the top lights up
            else:
                self._flash_layer_name(layer)

    def add_layer(self):
        self._layer_count += 1
        layer = Layer(f"Layer {self._layer_count}")
        self.layers.insert(self.layers.index(self.active_layer) + 1, layer)
        self.select_layer(layer)

    def add_canvas_layer(self):
        """📄 A canvas layer above the selected one: paper over the picture
        to sketch on, a layer like any other (hide it to see the picture,
        Opacity for tracing paper, ✨ for effects on it or not). Drawing
        switches to it."""
        if not self.current_image:
            self.status.showMessage("Open a picture first - the canvas goes over it")
            return None
        self._canvas_count = getattr(self, '_canvas_count', 0) + 1
        layer = Layer(f"Canvas {self._canvas_count}")
        layer.fill = QColor(*self._CANVAS_FILL)
        self.layers.insert(self.layers.index(self.active_layer) + 1, layer)
        self.select_layer(layer)
        self._redraw_layers()
        btn = getattr(self, 'free_draw_tool_btn', None)
        if btn is not None and not btn.isChecked():
            btn.setChecked(True)
        self.status.showMessage(
            f"{layer.name}: sketch on it; untick it in 📚 to see the picture, Opacity for tracing paper", 5000)
        return layer

    def snapshot_to_layer(self):
        """📸: what is on screen now - effects, marks, background - onto a new
        layer above the selected one, the very view 💾 would save.

        It is kept in picture coordinates like any mark, so it zooms, pans and
        turns with the picture, can be blended, erased and undone, and goes
        when you move to another file, as marks do."""
        shown = self._view_pixmap()
        tx = self._compute_line_transform()
        if not self.current_image or shown is None or shown.isNull() or not tx:
            self.status.showMessage("Nothing on screen to snapshot")
            return
        original_size = self.original_pixmap.size()
        if self.rotation_angle in (90, 270):
            unrot_w, unrot_h = original_size.height(), original_size.width()
        else:
            unrot_w, unrot_h = original_size.width(), original_size.height()
        to_display = self._mark_display_mapper(original_size, tx['scale_x'], tx['scale_y'],
                                               tx['draw_x'], tx['draw_y'])
        to_picture, ok = self._picture_to_display(to_display, unrot_w, unrot_h).inverted()
        if not ok:
            return
        image = shown.toImage()
        w = image.width() / shown.devicePixelRatio()
        h = image.height() / shown.devicePixelRatio()
        corners = [to_picture.map(QPointF(x, y)) for x, y in ((0, 0), (w, 0), (0, h))]
        self.add_layer()
        self.active_layer.name = f"Snapshot {self._layer_count}"
        self.drawn_images.append({'image': image,
                                  'corners': [(p.x(), p.y()) for p in corners]})
        self._undo_stack.append('image')
        kept = self._keep_group_palette(self.active_layer)
        self._refresh_layer_window()
        self._redraw_layers()
        self.status.showMessage(f"View copied to {self.active_layer.name}"
                                + (" - its numbered colours stay in 💉 Palette" if kept else ""), 3000)

    def _on_snapshot_clicked(self):
        """📸: over a video / GIF, the frame as a picture to paint on (see
        paint_over_frame); over a picture, the view onto a layer."""
        if self._showing_moving():
            self.paint_over_frame()
        else:
            self.snapshot_to_layer()

    def _showing_moving(self):
        path = self.current_image
        return bool(path and (is_video_file(path) or is_animated_image(path))
                    and not is_audio_file(path))

    def _frame_at_full_size(self):
        """(QImage of the frame on screen at the file's own size, its name
        part) of the video / GIF shown, or (None, why)."""
        path = self.current_image
        label = self.image_label
        if is_video_file(path):
            image = self.__dict__.get('_video_raw_frame')
            if image is None or image.isNull():
                return None, "no frame shown yet - play or seek the video first"
            player = getattr(label, '_media_player', None)
            ms = int(player.position()) if player is not None else 0
            return image.copy(), f"{ms // 60000:02d}m{ms // 1000 % 60:02d}s{ms % 1000:03d}"
        movie = getattr(label, '_current_movie', None)
        number = movie.currentFrameNumber() if movie is not None else 0
        # (the movie's own frames are scaled to the view: read the file again)
        from PySide6.QtGui import QImageReader
        reader = QImageReader(path)
        image = QImage()
        if number > 0 and reader.jumpToImage(number):
            image = reader.read()
        if image.isNull():
            reader = QImageReader(path)
            for _ in range(max(0, number) + 1):
                frame = reader.read()
                if frame.isNull():
                    break
                image = frame
        if image.isNull() and movie is not None:
            image = movie.currentImage()
        if image.isNull():
            return None, "the frame could not be read"
        return image, f"frame{number + 1:04d}"

    def paint_over_frame(self):
        """🎞→🖼 The video / GIF frame on screen as a picture of its own to
        paint on: paused, the frame at the file's full size saved as a PNG
        (in the canvas temp folder) and opened right after the video in the
        playlist - every tool, layer, effect, panel, 💾 and 💼 then work on
        it as on any picture. The video stays where it was: back one."""
        path = self.current_image
        if not self._showing_moving():
            self.status.showMessage("🎞 Paint over a frame: open a video or an animated GIF first", 4000)
            return None
        label = self.image_label
        if label.is_video_playing():
            label.video_toggle_play_pause()
        movie = getattr(label, '_current_movie', None)
        if movie is not None and label.is_animation_playing():
            movie.setPaused(True)
        image, part = self._frame_at_full_size()
        if image is None:
            self.status.showMessage(f"🎞 Paint over a frame: {part}", 4000)
            return None
        import tempfile
        folder = os.path.join(tempfile.gettempdir(), "ova_viewer_canvas")
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError:
            folder = tempfile.gettempdir()
        stem = os.path.splitext(os.path.basename(path))[0][:60]
        out = os.path.join(folder, f"{stem}_{part}.png")
        image = image.convertToFormat(QImage.Format_RGB32)     # a frame is opaque
        if not image.save(out, "PNG"):
            self.status.showMessage("🎞 The frame could not be saved", 4000)
            return None
        if not self._insert_canvas_into_playlist(out):
            self.status.showMessage("🎞 The frame could not be opened", 4000)
            return None
        self.status.showMessage(
            f"🎞 Frame {image.width()}×{image.height()} to paint on - {os.path.basename(out)}; "
            f"back one (←) to the video", 6000)
        # Ready to paint, as a new sketch: the brush, unless a tool is on.
        if self.image_label._no_tool_engaged():
            btn = getattr(self, 'free_draw_tool_btn', None)
            if btn is not None and not btn.isChecked():
                btn.setChecked(True)
            elif not self.free_draw_mode:
                self.toggle_free_draw(True)
        QTimer.singleShot(0, self._sketch_panels)
        return out

    def _snapshot_menu(self, pos):
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        if self._showing_moving():
            menu.addAction("🎞 This frame as a picture to paint on", self.paint_over_frame)
        menu.addAction("📸 The view onto a layer", self.snapshot_to_layer)
        menu.addAction("⌇ The picture's edges onto a layer (transparent"
                       + (", over the canvas)" if self.studio_mode else ")"), self.edges_to_layer)
        from random_image_viewer import passes
        sub = menu.addMenu("◫ A pass of the picture onto a layer")
        sub.setToolTipsVisible(True)
        for entry in passes.PASSES:
            if entry is None:
                sub.addSeparator()
                continue
            key, name, tip = entry
            sub.addAction(name, lambda k=key: self.pass_to_layer(k)).setToolTip(tip)
        menu.exec(self.snapshot_layer_btn.mapToGlobal(pos))

    def edges_to_layer(self):
        """⌇ The picture's edges (Canny, as the ✨ Edges effect: its
        sensitivity, its colour) onto a new layer - only the lines, the rest
        transparent. In ◧ Studio over the canvas on the left, pixel for pixel
        where the picture's are on the right: the layer's blend and opacity
        then act on the painting alone, a check of its precision against
        the reference. (📸 took the whole view - both halves, the grey
        canvas, opaque - so a blend on it changed the picture too.)"""
        if not self.current_image or is_video_file(self.current_image):
            self.status.showMessage("Open a picture first - its edges go onto the layer", 3000)
            return False
        base = self.pixmap_cache.get(self.current_image)
        if base is None or base.isNull():
            return False
        try:
            import cv2
            import numpy as np
        except ImportError:
            self.status.showMessage("Edges need OpenCV (opencv-python)", 4000)
            return False
        img = base.toImage().convertToFormat(QImage.Format_RGBA8888)
        w, h = img.width(), img.height()
        arr = np.frombuffer(img.constBits(), np.uint8).reshape(h, img.bytesPerLine())[:, :w * 4]
        rgb = np.ascontiguousarray(arr.reshape(h, w, 4)[..., :3])
        gray = cv2.GaussianBlur(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), (3, 3), 0)
        s = max(0, min(100, int(getattr(self, 'edge_sensitivity', 50))))
        low = int(10 + (100 - s) * 1.4)             # as apply_edge_detection
        edges = cv2.Canny(gray, low, min(255, low * 2))
        colour = getattr(self, 'edge_color', None) or QColor(255, 255, 255)
        out = np.zeros((h, w, 4), np.uint8)         # premultiplied: colour x alpha
        on = edges > 0
        out[on] = (colour.red(), colour.green(), colour.blue(), 255)
        lines = QImage(np.ascontiguousarray(out).tobytes(), w, h, w * 4,
                       QImage.Format_RGBA8888_Premultiplied).copy()
        lines = lines.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        layer = self._picture_onto_new_layer(lines, "Edges")
        where = "over the canvas" if self.studio_mode else "over the picture"
        self.status.showMessage(
            f"⌇ Edges on {layer.name} {where} - set its blend (Screen, Difference) and "
            "opacity in 📚 to check against your painting", 6000)
        return True

    def _picture_onto_new_layer(self, image, name):
        """*image* (the picture's size) as an image mark on a new layer
        called *name* and its number. The layer."""
        w, h = image.width(), image.height()
        self.commit_selection()
        self.add_layer()
        layer = self.active_layer
        layer.name = f"{name} {self._layer_count}"
        # the canvas on the left in Studio (marks at 0..w there), else the picture
        self.drawn_images.append({'image': image, 'corners': [(0, 0), (w, 0), (0, h)]})
        self._undo_stack.append('image')
        layer.raster = None
        self._invalidate_line_caches()
        self._refresh_layer_window()
        self._redraw_layers()
        return layer

    def pass_to_layer(self, kind):
        """◫ A pass of the picture (see passes.py: its values, its colour
        blocks, its depth ...) onto a new layer, opaque, the picture's size:
        untick the layer to see the picture, lower its opacity or set a
        blend to read the two together. In ◧ Studio it lies over the canvas
        on the left, as the edges do. Depth passes need a model that is
        fetched once, after asking (see _fetch_depth_model)."""
        from random_image_viewer import passes
        if kind == 'edges':
            return self.edges_to_layer()
        if kind not in passes.NAMES:
            return False
        name = passes.NAMES[kind]
        if not self.current_image or is_video_file(self.current_image):
            self.status.showMessage("Open a picture first - the pass is made from it", 3000)
            return False
        base = self.pixmap_cache.get(self.current_image)
        if base is None or base.isNull():
            return False
        try:
            import cv2  # noqa: F401
            import numpy as np
        except ImportError:
            self.status.showMessage("Passes need OpenCV (opencv-python)", 4000)
            return False
        if kind in passes.NEEDS_DEPTH and not passes.depth_ready():
            self._fetch_depth_model(kind)
            return False
        img = base.toImage().convertToFormat(QImage.Format_RGBA8888)
        w, h = img.width(), img.height()
        arr = np.frombuffer(img.constBits(), np.uint8).reshape(h, img.bytesPerLine())[:, :w * 4]
        rgb = np.ascontiguousarray(arr.reshape(h, w, 4)[..., :3])
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            out = passes.make(kind, rgb, key=self.current_image)
        except Exception as e:
            print(f"Pass {kind} failed: {e}")
            self.status.showMessage(f"◫ {name}: it could not be made ({e})", 6000)
            return False
        finally:
            QApplication.restoreOverrideCursor()
        picture = QImage(np.ascontiguousarray(out).tobytes(), w, h, w * 4,
                         QImage.Format_RGBA8888_Premultiplied).copy()
        picture = picture.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        layer = self._picture_onto_new_layer(picture, name)
        where = "over the canvas" if self.studio_mode else "over the picture"
        self.status.showMessage(
            f"◫ {name} on {layer.name} {where} - untick it in 📚 to see the picture, "
            "or set its opacity and blend", 6000)
        return True

    def _fetch_depth_model(self, kind, then=None):
        """Ask, then download the depth model in the background (the bar
        at the bottom shows how far it is) and make the pass *kind* when
        it has come - or call *then* instead (the 🎭 mask's pick by depth).
        Nothing is fetched without a yes."""
        from PySide6.QtWidgets import QMessageBox
        from random_image_viewer import passes
        state = getattr(self, '_depth_fetch', None)
        if state is not None and not state['over']:
            state['kind'] = kind            # (already coming: make this one when it is here)
            state['then'] = then
            self.status.showMessage("◫ The depth model is still downloading", 3000)
            return
        mb = passes.MODEL_BYTES / 1e6
        answer = QMessageBox.question(
            self, "Depth model",
            f"Depth passes need a model that is not part of the app: Depth Anything V2 Small "
            f"({mb:.0f} MB, Apache-2.0 licence).\n\nDownload it once from huggingface.co into\n"
            f"{passes.models_dir()} ?\n\nIt then works with no connection; the picture never "
            f"leaves this computer.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        if answer != QMessageBox.Yes:
            return
        import threading
        state = {'kind': kind, 'then': then, 'done': 0, 'over': False, 'error': None}
        self._depth_fetch = state

        def work():
            try:
                passes.fetch_model(progress=lambda done, total: state.__setitem__('done', done))
            except Exception as e:
                state['error'] = str(e) or type(e).__name__
            state['over'] = True

        print(f"Depth model: downloading to {passes.model_path()}")
        threading.Thread(target=work, daemon=True).start()
        timer = QTimer(self)
        timer.setInterval(250)

        def look():
            if not state['over']:
                self.status.showMessage(
                    f"◫ Depth model: {state['done'] / 1e6:.0f} of {mb:.0f} MB", 2000)
                return
            timer.stop()
            timer.deleteLater()
            if state['error']:
                print(f"Depth model: download failed: {state['error']} (from {passes.MODEL_URL} "
                      f"to {passes.model_path()})")
                self.status.showMessage(
                    f"◫ The depth model could not be downloaded: {state['error']}", 15000)
                QMessageBox.warning(
                    self, "Depth model",
                    f"The depth model could not be downloaded:\n{state['error']}\n\n"
                    f"You can also fetch it yourself from\n{passes.MODEL_URL}\nand save it as\n"
                    f"{passes.model_path()}")
            elif state.get('then') is not None:
                state['then']()
            else:
                self.pass_to_layer(state['kind'])

        timer.timeout.connect(look)
        timer.start()

    def import_image_to_layer(self, path=None):
        """📥 in 📚: a PNG (or any picture) onto the selected layer, its
        transparency kept. It is an image mark like a 📸 snapshot - picture
        coordinates, zooms and turns with the view, erases, undoes - placed
        in the middle of the canvas (◧ Studio) or the picture, shrunk to fit
        if bigger, and handed to ⬚ select to move, scale and turn."""
        if self.active_layer_locked():
            return
        if not self.current_image:
            self.status.showMessage("Open a picture first - the import goes onto its layer", 3000)
            return False
        base = self.pixmap_cache.get(self.current_image)
        if base is None or base.isNull():
            return False
        if path is None:
            start = self._settings.value("layer_import_dir", "") or ""
            path, _ = QFileDialog.getOpenFileName(
                self, "Import a picture onto the layer", start,
                "Pictures (" + " ".join("*" + e for e in sorted(IMAGE_EXTENSIONS)) + ")")
            if not path:
                return False
            self._settings.setValue("layer_import_dir", os.path.dirname(path))
        image = read_qimage(path)          # (AVIF, JPEG XL ...: through Pillow)
        if image.isNull():
            self.status.showMessage(f"Could not read {os.path.basename(path)}", 4000)
            return False
        if max(image.width(), image.height()) > self._IMPORT_MAX_SIDE:
            image = image.scaled(self._IMPORT_MAX_SIDE, self._IMPORT_MAX_SIDE,
                                 Qt.KeepAspectRatio, Qt.SmoothTransformation)
        image = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        self.commit_selection()
        # Where it goes: the canvas in Studio (where you paint), else the picture.
        W, H = base.width(), base.height()
        k = min(1.0, 0.9 * W / image.width(), 0.9 * H / image.height())
        w, h = image.width() * k, image.height() * k
        x, y = (W - w) / 2, (H - h) / 2
        mark = {'image': image, 'corners': [(x, y), (x + w, y), (x, y + h)]}
        self.drawn_images.append(mark)
        self._undo_stack.append('image')
        layer = self.active_layer
        layer.raster = None
        self._invalidate_line_caches()
        self.display_image(self.current_image)
        self._refresh_layer_window()
        # ⬚ picked up, ready to place.
        btn = getattr(self, 'select_tool_btn', None)
        if btn is not None and not btn.isChecked():
            btn.setChecked(True)
        view, to_label = self._sel_view()
        if self.select_mode and to_label is not None:
            self._take_marks(layer, [('image', mark)], view, to_label)
        self.status.showMessage(
            f"📥 {os.path.basename(path)} on {layer.name} — drag to move, a corner to scale, "
            "outside to turn · Enter applies · Ctrl+Z takes it away", 6000)
        return True

    def remove_layer(self):
        layer = self.active_layer
        position = self.layers.index(layer)
        if len(self.layers) == 1:
            layer.clear()       # the last one stays, empty
        else:
            self.layers.remove(layer)
            self._bind_layer(self.layers[max(0, position - 1)])
        self._refresh_layer_window()
        self._redraw_layers()

    def merge_layer_down(self):
        layer = self.active_layer
        position = self.layers.index(layer)
        if position == 0:
            self.status.showMessage("⤓ Nothing below this layer to merge into", 3000)
            return False
        below = self.layers[position - 1]
        if not self.current_image or self.pixmap_cache.get(self.current_image) is None:
            return False
        if not (layer.visible and below.visible):
            self.status.showMessage("⤓ Show both layers (👁) to merge them", 3000)
            return False
        self.commit_selection()
        parts = self._export_parts()
        sheet = parts.get('both' if self.studio_mode else 'picture')
        if sheet is None:
            return False
        marks = list(self._ordered_marks(below)) + list(self._ordered_marks(layer))
        area = QRectF(sheet)
        b = mark_transform.bounds(marks)
        if not b.isEmpty():
            area = area.united(b.adjusted(-8, -8, 8, 8))    # (paint past the sheet's edge kept)
        rect = area.toAlignedRect()
        # as sharp as the view shows it now (at least the picture's own px), within reason
        dpr = self.devicePixelRatioF() or 1.0
        k = max(1.0, min(4.0, self._view_scale() * dpr))
        while k > 1.0 and rect.width() * rect.height() * k * k > self._MERGE_MAX_PIXELS:
            k = max(1.0, k * 0.8)
        saved = [(l, l.visible, l.blend, l.opacity) for l in self.layers]
        try:
            for l in self.layers:
                l.visible = l is layer or l is below
            below.blend, below.opacity = 'Normal', 100
            with self._working("⤓ Merging the layers"):
                image = self._render_sheet_part(rect, k, paper=True, grey=False,
                                                picture=False, sheet=False)
        finally:
            for l, visible, blend, opacity in saved:
                l.visible, l.blend, l.opacity = visible, blend, opacity
        image = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        merged = Layer(below.name)
        merged.tag = below.tag
        merged.blend, merged.opacity, merged.effects = below.blend, below.opacity, below.effects
        merged.palette = list(getattr(below, 'palette', []) or [])
        x0, y0, x1, y1 = rect.x(), rect.y(), rect.x() + rect.width(), rect.y() + rect.height()
        merged.marks['drawn_images'].append({'image': image, 'corners': [(x0, y0), (x1, y0), (x0, y1)]})
        merged.marks['_undo_stack'].append('merge')
        merged._merged_from = (below, layer)
        self.layers[position - 1:position + 1] = [merged]
        self._bind_layer(merged)
        self._refresh_layer_window()
        self._redraw_layers()
        self.status.showMessage(
            f"⤓ {layer.name} merged into {below.name}"
            + (f" ({layer.blend} baked in)" if layer.blend != 'Normal' else "")
            + " — Ctrl+Z splits them again", 5000)
        return True

    def _unmerge(self, merged):
        """Ctrl+Z on a merged layer: the two it was made of back in its place
        (what was drawn on it since goes with it)."""
        kept = merged.__dict__.get('_merged_from')
        if not kept or merged not in self.layers:
            return False
        below, upper = kept
        at = self.layers.index(merged)
        self.layers[at:at + 1] = [below, upper]
        self._bind_layer(upper)
        self._refresh_layer_window()
        self._redraw_layers()
        self.status.showMessage(f"↶ {upper.name} and {below.name} apart again", 3000)
        return True

    def move_layer(self, step):
        position = self.layers.index(self.active_layer)
        target = position + step
        if 0 <= target < len(self.layers):
            self.layers[position], self.layers[target] = self.layers[target], self.layers[position]
            self._refresh_layer_window()
            self._redraw_layers()

    def rename_layer(self, layer, name):
        layer.name = name

    def set_layer_visible(self, layer, visible):
        layer.visible = visible
        self._update_layer_badge()
        self._redraw_layers()

    def set_layer_locked(self, layer, locked):
        """🔒 A locked layer takes no new marks (drawing, fills, the eraser,
        an import) until it is unlocked; undo still works on it."""
        layer.locked = bool(locked)
        self._refresh_layer_window()
        self.status.showMessage(
            f"🔒 {layer.name} locked: nothing is drawn on it until you unlock it in 📚 Layers"
            if layer.locked else f"🔓 {layer.name} unlocked", 4000)

    def active_layer_locked(self):
        """🔒 True (and says so) when the selected layer is locked."""
        layer = self.active_layer
        if layer is None or not getattr(layer, 'locked', False):
            return False
        self.status.showMessage(
            f"🔒 {layer.name} is locked - choose another layer, or click its lock in "
            "📚 Layers to draw on it", 4000)
        return True

    def toggle_active_layer_visible(self):
        """👁 H: the selected layer hidden, or shown again - its eye in 📚
        Layers follows."""
        layer = self.active_layer
        if layer is None:
            return
        self.set_layer_visible(layer, not layer.visible)
        self._refresh_layer_window()
        self.status.showMessage(
            f"👁 {layer.name}: " + ("shown" if layer.visible
                                   else "hidden (H shows it again; painting on it stays unseen)"), 3000)

    def toggle_all_layers_visible(self):
        """👁 Shift+H (or 👁 in 📚): every shown layer hidden at once - to see
        the picture, and the effects on it, without the paint over it - and
        then the same layers shown again (the ones hidden before stay hidden).
        With nothing remembered and all hidden: all shown."""
        shown = [layer for layer in self.layers if layer.visible]
        kept = [layer for layer in self.__dict__.get('_all_hidden', ())
                if any(layer is l for l in self.layers)]
        if shown:
            self._all_hidden = shown
            for layer in shown:
                layer.visible = False
            note = (f"👁 {len(shown)} layer{'s' if len(shown) != 1 else ''} hidden - "
                    "Shift+H shows them again")
        else:
            back = kept or list(self.layers)
            self._all_hidden = []
            for layer in back:
                layer.visible = True
            note = f"👁 {len(back)} layer{'s' if len(back) != 1 else ''} shown again"
        self._update_layer_badge()
        self._redraw_layers()
        self._refresh_layer_window()
        self.status.showMessage(note, 3000)

    def set_layer_opacity(self, value):
        self.active_layer.opacity = value
        self._update_layer_badge()
        self._layer_redraw_timer.start()     # a slider drag: at most one per 30 ms

    def set_layer_blend(self, mode):
        self.active_layer.blend = mode
        self._update_layer_badge()
        self._redraw_layers()

    def set_layer_effects(self, on):
        """Run the view's effects over the selected layer's paint too."""
        self.active_layer.effects = on
        self._redraw_layers()
        moving = getattr(self, '_video_playing', False) or (
            self.current_image and (is_video_file(self.current_image)
                                    or is_animated_image(self.current_image)))
        if on and moving:
            self.status.showMessage("Effects on a layer work on still pictures; "
                                    "over a video / GIF the paint stays on top", 4000)

    def reveal_active_layer(self):
        """Marks made on a hidden layer would vanish, so drawing shows it."""
        if not self.active_layer.visible and not getattr(self.active_layer, 'locked', False):
            self.active_layer.visible = True
            self._refresh_layer_window()
            self._redraw_layers()
