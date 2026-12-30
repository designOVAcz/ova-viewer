"""The effect library: the picture through named sets of the view's effects, picked by eye.

A part of the main window (RandomImageViewer inherits EffectLibraryMixin), so `self` is the
window and every other part's methods and attributes are on it. The looks themselves are in
effect_looks.py, the panel in widgets/effect_library_window.py."""
import os

from PySide6.QtCore import Qt, QEventLoop, QTimer, QPoint, QRect
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QApplication

from random_image_viewer import effect_looks
from random_image_viewer.image_utils import smart_load_pixmap, is_animated_image, is_video_file


class EffectLibraryMixin:
    _FX_LIB_DIM = 600       # px: the picture is previewed this big (longer side)
    #: What the effects leave behind for the palette panel and their own next
    #: run: put back after a preview, so it stays the big picture's.
    _FX_LIB_KEPT = ('_fx_palette_last', '_toon_flat_kept', '_toon_last_rows', '_cg_table')

    # -- the effects' state ------------------------------------------------

    def _fx_toon_attrs(self):
        return (['toon_enabled', 'toon_harmony', 'toon_numbers', 'toon_lines', 'toon_overrides']
                + [f"toon_{c[0]}" for c in self._TOON_CONTROLS])

    def _fx_state(self):
        """Every effect setting as it is now: a whole state (see effect_looks)."""
        state = {}
        for k, default in effect_looks.DEFAULTS.items():
            v = getattr(self, k, default)
            state[k] = dict(v) if isinstance(v, dict) else v
        if self.toon_enabled:
            state['toon'] = self._toon_state()
        if self.lut_enabled and self.current_lut and self.current_lut_name not in (None, '', 'None'):
            state['lut'] = self.current_lut_name
            state['lut_strength'] = int(self.lut_strength)
        return state

    def _fx_raw(self):
        """The attributes a look touches, as they are - to put back exactly."""
        names = list(effect_looks.DEFAULTS) + self._fx_toon_attrs() + [
            'lut_enabled', 'current_lut', 'current_lut_name', 'lut_strength']
        raw = {}
        for k in names:
            v = getattr(self, k, None)
            raw[k] = dict(v) if isinstance(v, dict) else v
        return raw

    def _fx_lut_named(self, name):
        """The loaded LUT called *name* in the LUT list, or None."""
        wanted = os.path.splitext(str(name))[0].replace('\\', '/')
        for lut_file in getattr(self, 'lut_files', None) or []:
            if self._lut_display_name(lut_file) in (name, wanted):
                cache = self.__dict__.setdefault('lut_cache', {})
                lut = cache.get(lut_file)
                if lut is None:
                    lut = self.load_cube_lut(lut_file)
                    if lut:
                        cache[lut_file] = lut
                return lut or None
        return None

    def _fx_set_plain(self, state):
        """*state* (a whole one) onto the attributes, and nothing else: no
        panel, no cache, no redraw. For a preview, and the first half of
        apply_effect_look."""
        for k, default in effect_looks.DEFAULTS.items():
            if k == 'value_levels' and not state.get('value_filter_enabled'):
                continue        # (it is the palette's Values count too: left alone while off)
            v = state.get(k, default)
            setattr(self, k, dict(v) if isinstance(v, dict) else v)
        # Color Rules: the defaults, then what the look says
        self.toon_enabled = False
        for c in self._TOON_CONTROLS:
            setattr(self, f"toon_{c[0]}", c[4])
        self.toon_numbers, self.toon_lines, self.toon_harmony, self.toon_overrides = False, False, 'free', {}
        toon = state.get('toon')
        if isinstance(toon, dict):
            for k, _lab, lo, hi, _d, _tip in self._TOON_CONTROLS:
                try:
                    setattr(self, f"toon_{k}", max(lo, min(hi, int(toon.get(k, getattr(self, f"toon_{k}"))))))
                except (TypeError, ValueError):
                    pass
            harmony = toon.get('harmony', 'free')
            self.toon_harmony = harmony if harmony in ('free',) + tuple(self._TOON_HARMONIES) else 'free'
            self.toon_numbers = bool(toon.get('numbers', False))
            self.toon_lines = bool(toon.get('lines', False))
            picked = {}
            for k, v in (toon.get('picked') or {}).items():
                try:
                    if QColor(v).isValid():
                        picked[int(k)] = QColor(v).name()
                except (TypeError, ValueError):
                    pass
            self.toon_overrides = picked
            self.toon_enabled = bool(toon.get('enabled', True))
        lut = self._fx_lut_named(state['lut']) if state.get('lut') else None
        if lut:
            self.current_lut, self.current_lut_name, self.lut_enabled = lut, state['lut'], True
            self.lut_strength = max(0, min(100, int(state.get('lut_strength', 100))))
        else:
            self.current_lut, self.current_lut_name, self.lut_enabled = None, "None", False

    def apply_effect_look(self, fx, name=None):
        """The look *fx* (differences from the defaults) on the picture:
        every effect set as it says, the panels, sliders and toolbar marks
        brought in step, the picture shown again."""
        state = effect_looks.full(fx)
        self._fx_set_plain(state)
        if self.value_filter_enabled and getattr(self, 'value_link_palette', False):
            self._values_to_palette(self.value_levels)
        for attr, value in (('grayscale_slider', self.grayscale_value),
                            ('contrast_slider', self.contrast_value),
                            ('gamma_slider', self.gamma_value),
                            ('lut_strength_slider', self.lut_strength)):
            self._fx_quiet(attr, lambda w, v=value: w.setValue(int(v)))
        for attr, on in (('grayscale_toggle_btn', self.grayscale_value > 0),
                         ('contrast_toggle_btn', self.contrast_value != 50),
                         ('gamma_toggle_btn', self.gamma_value != 0),
                         ('lut_toggle_btn', self.lut_enabled)):
            self._fx_quiet(attr, lambda w, v=on: w.setChecked(bool(v)))
        self._fx_quiet('lut_combo', lambda w: w.setCurrentText(self.current_lut_name or "None"))
        if hasattr(self, '_update_lut_item_tooltips'):
            self._update_lut_item_tooltips()
        for key in self._EFFECT_ENABLED_ATTR:
            self._sync_effect_window(key)
        self.curves_channel = "master"
        win = getattr(self, '_curves_window', None)
        if win is not None:
            win.set_channel("master")
            win.set_enabled_state(self.curves_enabled)
        self._sync_curves_sliders()
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if hasattr(self, '_lut_process_cache'):
            self._lut_process_cache.clear()
        if hasattr(self, '_color_palette_cache'):
            self._color_palette_cache.clear()
        if hasattr(self, '_last_processed_image'):
            self._last_processed_image = None
        self._last_processed_has_lut = False
        self._update_enhancement_menu_states()
        if self.current_image:
            self.display_image(self.current_image)
        if name:
            self.status.showMessage(f"Effect library: {name}", 3000)

    def _fx_quiet(self, attr, do):
        """*do(widget)* on the widget called *attr*, its signals held."""
        w = getattr(self, attr, None)
        if w is None:
            return
        try:
            w.blockSignals(True)
            do(w)
            w.blockSignals(False)
        except RuntimeError:        # (a toolbar widget rebuilt and gone)
            pass

    # -- the panel ----------------------------------------------------------

    def _fx_library_looks(self):
        """[(group, name, fx, own)] in the panel's order."""
        own = effect_looks.load_own()
        # (Original leads the first group: a row of its own is a lot of room at this size)
        looks = [("Yours" if own else effect_looks.BUILT_IN[0][0], "Original", {}, False)]
        looks += [("Yours", item['name'], item['fx'], True) for item in own]
        for group, items in effect_looks.BUILT_IN:
            looks += [(group, name, fx, False) for name, fx in items]
        return looks

    def toggle_effect_library(self, on=None):
        win = self.__dict__.get('_fx_library')
        shown = win is not None and win.isVisible()
        if on is None:
            on = not shown
        if not on:
            if win is not None:
                win.hide()
            self._fx_library_closed()
            return
        self.effect_library_show()

    def effect_library_show(self):
        from random_image_viewer.widgets.effect_library_window import EffectLibraryWindow
        win = self.__dict__.get('_fx_library')
        if win is None:
            # (laid over the canvas like the folder's thumbnail grid: a sibling of it)
            win = self._fx_library = EffectLibraryWindow(self.image_label.parentWidget())
            win.track(self.image_label)
            win.chosen.connect(self._fx_library_pick)
            win.save_requested.connect(self.save_effect_look)
            win.delete_requested.connect(self._fx_library_delete)
            win.closed.connect(self._fx_library_closed)
            win.framed.connect(self._fx_library_frame)
            win.source_changed.connect(self._fx_library_source_set)
            win.layer_changed.connect(lambda on: self._settings.setValue("fx_library_layer", bool(on)))
            win.set_thumb_size(self._settings.value("fx_library_thumb", win.THUMB))
            win.size_changed.connect(lambda px: self._settings.setValue("fx_library_thumb", int(px)))
            watch = self._fx_library_watch = QTimer(self)
            watch.setInterval(600)
            watch.timeout.connect(self._fx_library_follow)
        if self._grid_visible():            # (one grid over the canvas at a time)
            self.grid_view_btn.setChecked(False)
        # (a GPU window drawing the view lies over the canvas: it gives way, as for the folder's grid)
        if hasattr(self, '_gpu_canvas_hidden'):
            self._gpu_canvas_hidden()
        win.setGeometry(self.image_label.geometry())
        win.show()
        win.raise_()
        win.setFocus()
        win.set_canvas_choice(bool(self.studio_mode), self._fx_library_on_canvas())
        win.set_as_layer(str(self._settings.value("fx_library_layer", False)).lower() in ("true", "1"))
        self._fx_library_fill()
        self._fx_library_watch.start()
        self._fx_quiet('fx_library_btn', lambda w: w.setChecked(True))

    def _fx_library_closed(self):
        watch = self.__dict__.get('_fx_library_watch')
        if watch is not None:
            watch.stop()
        self.__dict__.pop('_fx_library_todo', None)
        self.__dict__.pop('_fx_library_big', None)
        self.image_label.setFocus()
        self._fx_quiet('fx_library_btn', lambda w: w.setChecked(False))

    def _fx_library_on_canvas(self):
        """Studio: the previews show the canvas - the painting - through each
        look, not the reference beside it (the library's Canvas | Reference;
        kept, the canvas at first: it is what is being worked on)."""
        if not self.studio_mode:
            return False
        return str(self._settings.value("fx_library_canvas", True)).lower() in ("true", "1")

    def _fx_library_source_set(self, on_canvas):
        self._settings.setValue("fx_library_canvas", bool(on_canvas))
        self.__dict__.pop('_fx_library_big', None)
        win = self.__dict__.get('_fx_library')
        if win is not None and win.isVisible():
            win.unframe()
            self._fx_library_fill()

    def _fx_library_canvas_picture(self, dim):
        """Studio's canvas half as it is now - its grey, the paint on it - *dim*
        px on its longer side. None: it could not be made."""
        try:
            base = self.pixmap_cache.get(self.current_image)
            if base is None or base.isNull():
                return None
            w, h = base.width(), base.height()
            k = dim / float(max(w, h, 1))
            image = self._render_sheet_part(QRect(0, 0, w, h), k)
            if image is None or image.isNull():
                return None
            return QPixmap.fromImage(image)
        except Exception as e:
            print(f"Effect library: no picture of the canvas: {e}")
            return None

    def _fx_library_source(self, dim=None):
        """The picture the previews are made of, small (*dim* px on its
        longer side). None: no still picture."""
        dim = dim or self._FX_LIB_DIM
        path = self.current_image
        if not path or is_video_file(path) or is_animated_image(path):
            return None
        if self._fx_library_on_canvas():
            pic = self._fx_library_canvas_picture(dim)
            if pic is not None:
                return pic
        pic, _err = smart_load_pixmap(path, dim)
        if pic is None or pic.isNull():
            return None
        if max(pic.width(), pic.height()) <= dim:
            return pic if dim != self._FX_LIB_DIM else pic.scaled(dim, dim, Qt.KeepAspectRatio,
                                                                 Qt.SmoothTransformation)
        return pic.scaled(dim, dim, Qt.KeepAspectRatio, Qt.SmoothTransformation)

    def _fx_library_frame(self, index):
        """A look was framed big: its small preview is up already, a
        sharp one at the window's size follows in a moment."""
        QTimer.singleShot(40, lambda: self._fx_library_frame_now(index))

    def _fx_library_frame_now(self, index):
        win = self.__dict__.get('_fx_library')
        looks = self.__dict__.get('_fx_library_shown') or []
        if (win is None or not win.isVisible() or win.framed_index() != index
                or not (0 <= index < len(looks))):
            return
        dim = int(min(1600, max(win.width(), win.height()) * win.devicePixelRatioF()))
        if dim <= self._FX_LIB_DIM:
            return
        key = (self.current_image, dim, self._fx_library_on_canvas())
        held = self.__dict__.get('_fx_library_big')
        if held is None or held[0] != key:
            held = self._fx_library_big = (key, self._fx_library_source(dim))
        if held[1] is None:
            return
        try:
            win.set_framed(index, self._fx_library_preview(held[1], looks[index][2]))
        except Exception as e:
            print(f"Effect library: no big preview of {looks[index][1]}: {e}")

    def _fx_library_fill(self):
        """The tiles laid out, the one in use marked, and the previews
        started: one each time the app has a moment, so the panel is there
        at once and the picture stays live while it fills."""
        win = self._fx_library
        looks = self._fx_library_shown = self._fx_library_looks()
        now = effect_looks.differences(self._fx_state())
        current = next((i for i, look in enumerate(looks)
                        if effect_looks.differences(effect_looks.full(look[2])) == now), None)
        win.set_tiles([(g, name, own) for g, name, _fx, own in looks], current)
        self._fx_library_path = self.current_image
        self._fx_library_studio = bool(self.studio_mode)
        small = self._fx_library_small = self._fx_library_source()
        if small is None:
            self._fx_library_todo = []
            self.status.showMessage("Effect library: open a still picture to see the previews", 4000)
            return
        self._fx_library_todo = list(range(len(looks)))
        QTimer.singleShot(0, self._fx_library_next)

    def _fx_library_next(self):
        todo = self.__dict__.get('_fx_library_todo')
        win = self.__dict__.get('_fx_library')
        if not todo or win is None or not win.isVisible():
            return
        index = todo.pop(0)
        looks = self._fx_library_shown
        if index < len(looks):
            try:
                win.set_thumb(index, self._fx_library_preview(self._fx_library_small, looks[index][2]))
            except Exception as e:
                print(f"Effect library: no preview of {looks[index][1]}: {e}")
        if todo:
            QTimer.singleShot(0, self._fx_library_next)

    def _fx_library_preview(self, small, fx):
        """*small* through the look *fx* - None: through the effects as they are
        set now (Studio's picture in the floating panel: viewer/reference.py).
        Everything of the window's own effects - settings, what they keep for
        the palette panel - is as it was after."""
        raw = self._fx_raw()
        kept = {k: self.__dict__.get(k) for k in self._FX_LIB_KEPT}
        flags = {k: self.__dict__.get(k) for k in ('_fx_piece', '_fx_projecting', '_fx_palette_pin')}
        # (the palette panel's rows stay the picture's: a preview sets none)
        self._group_swatches_set = lambda *a, **k: None
        self._push_group_swatches = lambda *a, **k: None
        self._fx_piece, self._fx_projecting, self._fx_palette_pin = True, True, None
        try:
            if fx is not None:
                self._fx_set_plain(effect_looks.full(fx))
            # what is measured in pixels, at the preview's scale: a field of 10 px on
            # the picture is a fraction of one on a preview this small
            base = self.pixmap_cache.get(self.current_image) if self.current_image else None
            if base is not None and not base.isNull() and base.width() > small.width():
                k = small.width() / float(base.width())
                self.color_groups_field = int(round(self.color_groups_field * k))
                self.grain_size = max(1, int(round(self.grain_size * k)))
            return self._effect_chain(small, cached=False)
        finally:
            for k, v in raw.items():
                setattr(self, k, v)
            for k, v in list(kept.items()) + list(flags.items()):
                if v is None:
                    self.__dict__.pop(k, None)
                else:
                    setattr(self, k, v)
            self.__dict__.pop('_group_swatches_set', None)
            self.__dict__.pop('_push_group_swatches', None)

    def _fx_library_follow(self):
        """Another picture came while the panel is open: its previews."""
        win = self.__dict__.get('_fx_library')
        if win is None or not win.isVisible():
            return
        if self._grid_visible():            # the folder's grid was opened: it has the canvas now
            self.toggle_effect_library(False)
            return
        if bool(self.studio_mode) != self.__dict__.get('_fx_library_studio'):
            win.set_canvas_choice(bool(self.studio_mode), self._fx_library_on_canvas())
            self.__dict__.pop('_fx_library_big', None)
            self._fx_library_fill()
        elif self.current_image != self.__dict__.get('_fx_library_path'):
            self._fx_library_fill()

    def _fx_library_pick(self, index):
        looks = self.__dict__.get('_fx_library_shown') or []
        if 0 <= index < len(looks):
            _g, name, fx, _own = looks[index]
            on_canvas = self._fx_library_on_canvas()
            win = self.__dict__.get('_fx_library')
            as_layer = bool(win is not None and win.as_layer())
            self.toggle_effect_library(False)       # back to the picture, to see it there
            if as_layer:
                self.effect_look_to_layer(fx, name, on_canvas)
                return
            # (a look of heavy effects takes a second or more on the whole picture: the loader
            # is up while it is made - before, the app just stood still)
            state = effect_looks.full(fx)
            heavy = any(state.get(k) for k in self._FX_LIB_HEAVY)
            if heavy:
                with self._working(f"{name}\u2026"):
                    QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)   # (the card drawn first)
                    self._fx_library_apply(fx, name, on_canvas)
            else:
                self._fx_library_apply(fx, name, on_canvas)

    def effect_look_to_layer(self, fx, name, on_canvas=None):
        """The look *fx* laid as a new layer over the canvas, the view's effects left
        as they are: what the library's previews show - Studio's canvas with its
        paint (*on_canvas*), or its reference picture; outside Studio the picture
        with the paint on it - through the look, at full size. An image mark on a
        layer of its own, named after the look: its opacity, blend and eye are in
        Layers, undo takes it off. The layer, or None."""
        path = self.current_image
        base = self.pixmap_cache.get(path) if path else None
        if base is None or base.isNull() or is_video_file(path) or is_animated_image(path):
            self.status.showMessage("Effect library: a look as a layer needs a still picture", 4000)
            return None
        if not effect_looks.differences(effect_looks.full(fx)):
            self.status.showMessage("Effect library: Original has no effect to lay as a layer", 4000)
            return None
        if on_canvas is None:
            on_canvas = self._fx_library_on_canvas()
        w, h = base.width(), base.height()
        self.commit_selection()
        with self._working(f"{name or 'The look'} as a layer\u2026"):
            QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)   # (the card drawn first)
            try:
                if self.studio_mode and not on_canvas:
                    source = base
                else:
                    # (the canvas - or, outside Studio, the picture - with the paint on it)
                    source = QPixmap.fromImage(self._render_sheet_part(QRect(0, 0, w, h), 1))
                made = self._fx_library_preview(source, fx)
            except Exception as e:
                print(f"Effect library: {name!r} not made as a layer: {e!r}")
                self.status.showMessage("Effect library: the look could not be made as a layer", 5000)
                return None
            image = made.toImage().convertToFormat(QImage.Format_ARGB32_Premultiplied)
            image.setDevicePixelRatio(1.0)
            if image.width() != w or image.height() != h:
                image = image.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            self.add_layer()
            layer = self.active_layer
            layer.name = str(name or f"Look {self._layer_count}")
            self.drawn_images.append({'image': image, 'corners': [(0.0, 0.0), (float(w), 0.0), (0.0, float(h))]})
            self._undo_stack.append('image')
            self._keep_group_palette(layer)     # (its numbers keep their colours)
            layer.raster = None
            self._refresh_layer_window()
            self._redraw_layers()
        self.status.showMessage(f"{layer.name}: a new layer over the canvas - its opacity and blend are in "
                                "Layers; the effects are as they were", 6000)
        return layer

    #: The effects that take long on a whole picture (a look with one of them on: the loader)
    _FX_LIB_HEAVY = ('object_groups_enabled', 'form_lines_enabled', 'color_groups_enabled', 'iris_enabled',
                     'toon_enabled', 'edge_detection_enabled')

    def _fx_library_apply(self, fx, name, on_canvas):
        if on_canvas and self._studio_fx_picture_only():
            # chosen by how the canvas looked through it: shown there too (Studio keeps the
            # effects off its canvas until asked). Set first, quietly: the look is then made
            # once, for the canvas and the picture - not for the picture, then again for both
            self.studio_fx_canvas = True
            try:
                self._settings.setValue("studio_fx_canvas", True)
            except Exception:
                pass
            self._fx_quiet('studio_fx_btn', lambda w: w.setChecked(True))
            self._studio_kept = None
            self.apply_effect_look(fx, name)
            self.status.showMessage(f"{name}: shown over the canvas too (the effects over the Studio "
                                    "canvas are on now)", 5000)
        else:
            self.apply_effect_look(fx, name)

    def save_effect_look(self, name=None):
        """The effects as they are now kept as a look of the user's own.
        *name* None asks for one. The look saved, or None."""
        fx = effect_looks.differences(self._fx_state())
        if not fx:
            self.status.showMessage("Effect library: no effect is on - set some, then save the look", 4000)
            return None
        if name is None:
            from PySide6.QtWidgets import QInputDialog
            name, ok = QInputDialog.getText(self, "Save this look", "A name for it:")
            if not ok:
                return None
        name = (name or "").strip()[:60]
        if not name:
            return None
        own = [item for item in effect_looks.load_own() if item['name'] != name]
        look = {'name': name, 'fx': fx}
        own.append(look)
        try:
            effect_looks.save_own(own)
        except OSError as e:
            self.status.showMessage(f"Effect library: the look could not be saved ({e})", 6000)
            return None
        self.status.showMessage(f"Effect library: {name} saved", 3000)
        win = self.__dict__.get('_fx_library')
        if win is not None and win.isVisible():
            self._fx_library_fill()
        return look

    def _fx_library_delete(self, index):
        looks = self.__dict__.get('_fx_library_shown') or []
        if 0 <= index < len(looks) and looks[index][3]:
            self.delete_effect_look(looks[index][1])

    def delete_effect_look(self, name):
        own = effect_looks.load_own()
        left = [item for item in own if item['name'] != name]
        if len(left) == len(own):
            return False
        effect_looks.save_own(left)
        self.status.showMessage(f"Effect library: {name} deleted", 3000)
        win = self.__dict__.get('_fx_library')
        if win is not None and win.isVisible():
            self._fx_library_fill()
        return True
