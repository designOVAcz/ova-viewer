"""The Reference panel, and going on with a Studio canvas by itself.

A part of the main window (RandomImageViewer inherits ReferenceMixin): `self` is the
window and every other part's methods and attributes are on it. See ARCHITECTURE.md,
"The window in parts".

Two ways of painting from a picture were there: over it, and beside it (Studio: a canvas
on the left, the picture on the right, one sheet). This is the third, as other paint
programs have it: the canvas has the whole window - a sketch - and the picture floats
in a panel of its own (widgets/reference_window.py), put wherever it suits.

continue_on_canvas() takes a Studio painting there: the canvas becomes a sketch of the
same size with its layers on it as they are, Studio goes off, and the picture it was
painted from goes into the Reference panel. (Studio off alone goes back to the picture,
and the canvas's paint is out of sight until Studio is on again.)

Studio's picture in the panel (toggle_studio_float): Studio as it is - one sheet, the
canvas and the picture, everything of Studio's going on (the slideshow, next / previous,
the effects, a painting kept with its picture) - only looked at another way: the window
is fitted to the canvas alone, what of the picture side would still be in view is covered
with the background (_studio_float_cover, over the finished view as the clean reference
is), and the panel shows the picture side. Nothing of Studio is done twice: display_image
tells this part before and after it draws.
"""
import os

from PySide6.QtCore import QEventLoop, QPoint, QPointF, QRectF, QSize, QTimer, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from random_image_viewer.image_utils import is_animated_image, is_video_file


class ReferenceMixin:
    # -- the panel ----------------------------------------------------------

    def _reference_window(self):
        win = self.__dict__.get('_reference')
        if win is None:
            from random_image_viewer.widgets.reference_window import ReferenceWindow
            win = self._reference = ReferenceWindow(self)
            win.picked.connect(self._reference_picked)
            win.snapped.connect(self._reference_snapped)
            win.hovered.connect(self._reference_hovered)
            win.palette_requested.connect(self.reference_palette)
            win.studio_requested.connect(self.toggle_studio_float)
            win.open_requested.connect(self.open_reference_file)
            win.path_requested.connect(self.reference_show)
            win.step_requested.connect(self.reference_step)
            win.closed.connect(self._reference_closed)
            win.moved.connect(self._reference_keep_place)
            try:
                kept = self._settings.value("reference_recent", [])
                if isinstance(kept, str):
                    kept = [kept]
                win.recent = [p for p in (kept or []) if isinstance(p, str)]
            except Exception:
                win.recent = []
            self._reference_eyedropper()        # (it may be on already)
            win.view.overlay = self._reference_overlay
        return win

    def toggle_reference_panel(self, on=None):
        """The Reference panel shown / hidden (its toolbar button)."""
        win = self.__dict__.get('_reference')
        shown = win is not None and win.isVisible()
        on = (not shown) if on is None else bool(on)
        if on == shown:
            self._reference_button(on)
            return
        if on:
            if self._studio_float_auto():
                return          # (opened in Studio: it is Studio's picture side, by itself)
            self.reference_show()
        else:
            win.close()

    def reference_show(self, path=None):
        """The panel up, showing *path* - or the picture it showed last; with
        none yet, the picture open now when it is one to paint from (not a
        sketch's own sheet). True when it is up."""
        win = self._reference_window()
        if path is not None and self.__dict__.get('_studio_float_on'):
            self.toggle_studio_float(False)     # (a picture of its own: no longer Studio's side)
        if path is None and not win.view.has_image():
            last = self._settings.value("reference_path", "", type=str)
            if last and os.path.isfile(last):
                path = last
            else:
                now = self.current_image
                if (now and os.path.isfile(now) and not is_video_file(now) and not is_animated_image(now)
                        and not os.path.basename(now).startswith("sketch_")):
                    path = now
        if path is not None:
            if win.show_picture(path, self._reference_place(path)):
                self._settings.setValue("reference_path", path)
                self._settings.setValue("reference_recent", list(win.recent))
            else:
                self.status.showMessage(f"Reference: {os.path.basename(path)} could not be read", 5000)
        self._reference_up(win)
        if not win.view.has_image():
            self.status.showMessage("Reference panel: Open\u2026 a picture, or drop one on it", 5000)
        return True

    def _reference_up(self, win):
        """The panel on screen, where it was put last."""
        if not win.isVisible():
            if self.__dict__.get('_panels_hidden_for_away'):
                return          # (another program is in front: it comes back with the others)
            self._reference_placing = True
            try:
                pos = self._settings.value("reference_pos", None)
                size = self._settings.value("reference_size", None)
                win.place(pos if isinstance(pos, QPoint) else None, size if isinstance(size, QSize) else None)
                if not isinstance(pos, QPoint):
                    # first time: the window's top right, clear of the panels' usual places
                    g = self.geometry()
                    win.move(g.right() - win.width() - 40, g.top() + 120)
                win.show()
                win.raise_()
            finally:
                self._reference_placing = False
        self._reference_button(True)

    def _reference_folder(self, path):
        """The still pictures in *path*'s folder, by name as a file manager lists
        them (numbers by their value): kept while the folder is the same and
        has not changed."""
        import re
        from random_image_viewer.constants import IMAGE_EXTENSIONS
        folder = os.path.dirname(path)
        try:
            stamp = os.stat(folder).st_mtime_ns
        except OSError:
            return []
        kept = self.__dict__.get('_reference_files')
        if kept is not None and kept[0] == (folder, stamp):
            return kept[1]

        def by_name(name):
            return [(0, int(part)) if part.isdigit() else (1, part) for part in re.split(r'(\d+)', name.lower())]
        try:
            names = [e.name for e in os.scandir(folder)
                     if e.is_file() and os.path.splitext(e.name)[1].lower() in IMAGE_EXTENSIONS]
        except OSError:
            return []
        files = [os.path.join(folder, n) for n in sorted(names, key=by_name)]
        self._reference_files = ((folder, stamp), files)
        return files

    def _reference_place(self, path):
        """(its number, how many) of *path* among its folder's pictures, or None."""
        files = self._reference_folder(path)
        same = os.path.normcase(os.path.abspath(path))
        for i, f in enumerate(files):
            if os.path.normcase(os.path.abspath(f)) == same:
                return i + 1, len(files)
        return None

    def reference_step(self, by):
        """The panel's arrows: the picture *by* places on in its folder (round
        at the ends). With none shown yet: the folder of the picture open now."""
        win = self._reference_window()
        if self.__dict__.get('_studio_float_on'):
            # (Studio's picture side: the window's own next / previous)
            (self.show_next_image if by >= 0 else self.show_previous_image)()
            return True
        here = win.path or self.current_image
        if not here or not os.path.isfile(here):
            self.status.showMessage("Reference: Open\u2026 a picture first - the arrows go through its folder", 4000)
            return False
        files = self._reference_folder(here)
        if not files:
            return False
        place = self._reference_place(here)
        step = 1 if by >= 0 else -1
        if win.path is None:
            at = (place[0] - 1) if place else 0         # (nothing shown yet: this one first)
        else:
            at = ((place[0] - 1) if place else -1) + step
        # (one that cannot be read is passed over: at most once round)
        for _ in range(len(files)):
            target = files[at % len(files)]
            if os.path.isfile(target) and self.reference_show(target) and win.path == target:
                return True
            at += step
        return False

    def open_reference_file(self):
        """Open...: a picture file for the Reference panel."""
        from PySide6.QtWidgets import QFileDialog
        from random_image_viewer.constants import IMAGE_EXTENSIONS
        start = self._settings.value("reference_dir", "", type=str)
        if not start or not os.path.isdir(start):
            now = self.current_image
            start = os.path.dirname(now) if now and os.path.isfile(now) else os.path.expanduser("~")
        pattern = " ".join("*" + e for e in sorted(IMAGE_EXTENSIONS))
        path, _ = QFileDialog.getOpenFileName(self, "A picture for the Reference panel", start,
                                              f"Pictures ({pattern});;All files (*)")
        if not path:
            return False
        self._settings.setValue("reference_dir", os.path.dirname(path))
        return self.reference_show(path)

    def _reference_button(self, on):
        btn = getattr(self, 'reference_btn', None)
        if btn is not None and btn.isChecked() != bool(on):
            try:
                btn.blockSignals(True)
                btn.setChecked(bool(on))
                btn.blockSignals(False)
            except RuntimeError:
                pass

    def _reference_closed(self):
        self._reference_button(False)
        if self.__dict__.get('_studio_float_on'):
            self.toggle_studio_float(False)     # (no panel: the picture back beside the canvas)

    def _reference_keep_place(self):
        win = self.__dict__.get('_reference')
        if win is None or not win.isVisible() or self.__dict__.get('_reference_placing'):
            return
        self._settings.setValue("reference_pos", win.pos())
        self._settings.setValue("reference_size", win.size())

    def _reference_picked(self, colour):
        """A colour taken from the reference: the brush's (its transparency kept)."""
        try:
            self.set_line_color(QColor(colour).name())
            self._sync_color_popup()
        except Exception as e:
            print(f"Reference: the colour not taken ({e!r})")
            return
        self.status.showMessage(f"Reference: colour {QColor(colour).name()} taken", 2000)

    def reference_palette(self):
        """The panel's Palette: the main colours of its picture into the colour
        palette as a row of their own (as the toolbar's does it for the canvas)."""
        win = self.__dict__.get('_reference')
        image = win.view.shown_image() if win is not None else None
        if image is None or image.isNull():
            self.status.showMessage("Reference: Open\u2026 a picture first - the palette is made from it", 4000)
            return False
        self.extract_palette_from_image(image)
        return True

    # -- the eyedropper (I) over the panel ----------------------------------

    def _reference_eyedropper(self):
        """The eyedropper went on / off (colour.py tells): the panel's picture is
        picked from as the canvas is while it is on."""
        win = self.__dict__.get('_reference')
        if win is None:
            return
        on = bool(getattr(self, 'color_snap_mode', False))
        try:
            win.set_picking(on, self._cross_cursor() if on else None)
        except Exception as e:
            print(f"Reference: the eyedropper not told ({e!r})")

    def _reference_hovered(self, colour, at):
        """The eyedropper moved over the panel's picture: its swatch follows, as
        over the canvas (*colour* None: off the picture, nothing to show)."""
        if not getattr(self, 'color_snap_mode', False):
            return
        # (a sample still owed to the canvas would take the swatch back there)
        self._color_snap_hover_timer.stop()
        self._color_snap_pending_label_pos = None
        self._color_snap_pending_global_pos = None
        if colour is None:
            prev = self._color_snap_preview
            if prev is not None and prev.isVisible():
                prev.hide()
            return
        self._update_color_snap_preview(at, QColor(colour), None)
        if self._color_snap_preview is not None:
            self._color_snap_preview.raise_()       # (the panel is on top too)

    def _reference_snapped(self, colour):
        """The eyedropper's click on the panel's picture: as its click on the canvas
        (the brush's colour - Alt: the second -, into the palette, the tool back)."""
        if not getattr(self, 'color_snap_mode', False):
            return
        self.commit_color_snap(QColor(colour))
        self.status.showMessage(f"Reference: colour {QColor(colour).name()} taken", 2000)

    # -- Studio's picture in the panel --------------------------------------

    studio_float = False            # the setting, read once (_studio_float_wanted)
    _STUDIO_FLOAT_FILL = 0.96       # of the view the canvas takes when fitted
    _STUDIO_FLOAT_WAIT = 150        # ms: an effect being changed is shown in the panel after this
    _STUDIO_FLOAT_DIM = (900, 1600)     # px: the panel's picture through the effects is made no smaller / bigger
    _STUDIO_FLOAT_SLOW = 0.3        # s: slower than this last time (or a heavy effect on): the loader is shown

    def _studio_float_wanted(self):
        if not self.__dict__.get('_studio_float_read'):
            self._studio_float_read = True
            try:
                self.studio_float = str(self._settings.value("studio_float", False)).lower() in ("true", "1")
            except Exception:
                self.studio_float = False
        return bool(self.studio_float)

    def _studio_floating(self, path=None):
        """Whether *path* (the picture shown) is on a Studio sheet whose picture
        side is the panel's: Studio on, the choice made, a still picture in memory."""
        path = path or self.current_image
        if not (path and self.studio_mode and self._studio_float_wanted()):
            return False
        if is_video_file(path) or is_animated_image(path):
            return False
        if any(getattr(self, a, None) for a in ('_pdf_doc', '_epub_doc', '_cbr_doc')):
            return False
        base = self.pixmap_cache.get(path)
        return base is not None and not base.isNull()

    def toggle_studio_float(self, on=None):
        """Studio's picture in the floating panel, the canvas alone in the window -
        or back beside the canvas. On with Studio off: Studio goes on. The choice is
        kept: Studio comes up this way next time."""
        on = (not self._studio_float_wanted()) if on is None else bool(on)
        self._studio_float_wanted()
        self.studio_float = on
        try:
            self._settings.setValue("studio_float", on)
        except Exception:
            pass
        if on and not self.studio_mode:
            self.toggle_studio_mode(True)
        elif self.current_image:
            self._studio_float_key = None
            self.display_image(self.current_image)
        if on and self.__dict__.get('_studio_float_on'):
            self.status.showMessage("Studio: the picture is in the floating panel, the canvas has the window - "
                                    "the slideshow, next / previous and the effects go on as before", 7000)
        elif on:
            self.status.showMessage("Studio's picture goes into the floating panel with a still picture open", 5000)
        else:
            self.status.showMessage("Studio: the picture is beside the canvas again", 4000)
        return on

    def _studio_float_auto(self):
        """The panel and Studio met - the panel opened while Studio is on, or Studio
        taken while the panel is open: the panel is Studio's picture side from there,
        without its Studio button being pressed (two different references, one in the
        window and one in the panel, were what nobody meant). Its Studio button, or
        Open\u2026 / a picture dropped on it, still makes it a reference of its own -
        until the two meet again. True when it floats now."""
        path = self.current_image
        if not (self.studio_mode and path) or is_video_file(path) or is_animated_image(path):
            return False
        if any(getattr(self, a, None) for a in ('_pdf_doc', '_epub_doc', '_cbr_doc')):
            return False
        if not self.__dict__.get('_studio_float_on'):
            self.toggle_studio_float(True)
        return bool(self.__dict__.get('_studio_float_on'))

    def _studio_float_before(self, path):
        """display_image, before it draws *path*: the window fitted to the canvas
        (when the picture is in memory already - else after, and drawn once more)."""
        if self._studio_floating(path):
            self._studio_float_fit(path)

    def _studio_float_after(self, path):
        """display_image, *path* drawn: the panel given the picture side, the view
        fitted to the canvas - or, no longer floating, both put back. True when the
        view was changed (it is drawn once more)."""
        win = self.__dict__.get('_reference')
        if not self._studio_floating(path):
            if not self.__dict__.get('_studio_float_on'):
                return False
            self._studio_float_on = False
            self._studio_float_key = self._studio_float_shown = None
            timer = self.__dict__.get('_studio_float_timer')
            if timer is not None:
                timer.stop()
            self._studio_float_unfit()
            changed = True              # (the cover goes: drawn once more)
            if win is not None:
                win.set_studio(False)
                if win.isVisible() and win.path and os.path.isfile(win.path):
                    # (it showed the picture through the effects: now the picture, a reference)
                    win.show_picture(win.path, self._reference_place(win.path))
            return changed
        fresh = not self.__dict__.get('_studio_float_on')
        self._studio_float_on = True
        changed = self._studio_float_fit(path) or fresh     # (fresh: the cover comes)
        self._studio_float_picture(path)
        return changed

    def _studio_float_from_view(self, base):
        """The picture side of the sheet as the window has it already, through the
        effects - when the window put them on the sheet itself (not the card's pass
        over the plain sheet: _pic_nofx), upright. None: not there to take. A look
        of heavy effects is then made once, not once for the window and again here."""
        sheet = getattr(self, 'original_pixmap', None)
        if (sheet is None or sheet.isNull() or self.__dict__.get('_pic_nofx')
                or self.rotation_angle % 360 or self.flipped_h or self.flipped_v):
            return None
        off = self._studio_offset(base)
        if sheet.width() != off + base.width() or sheet.height() != base.height():
            return None
        return sheet.copy(off, 0, base.width(), base.height())

    def _studio_float_effected(self, base, win):
        """*base* through the effects as they are set, for the panel: at about the
        panel's size, not the picture's - a look of heavy effects on the whole
        picture took many seconds off the card with nothing to show for it (the
        window's own view runs them on the card, or at the view's size). Made as
        the effect library makes its big preview (_fx_library_preview: what is
        measured in px at that scale, the palette panel's rows left alone), with
        the loader up when it is known or likely to take a while."""
        import time
        low, high = self._STUDIO_FLOAT_DIM
        try:
            side = max(win.view.width(), win.view.height()) * (win.devicePixelRatioF() or 1.0)
        except Exception:
            side = low
        dim = int(max(low, min(high, side)))
        small = base
        if max(base.width(), base.height()) > dim:
            small = base.scaled(dim, dim, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        heavy = any(getattr(self, name, False) for name in (
            'object_groups_enabled', 'form_lines_enabled', 'color_groups_enabled', 'iris_enabled',
            'toon_enabled', 'edge_detection_enabled'))
        slow = heavy or self.__dict__.get('_studio_float_cost', 0.0) > self._STUDIO_FLOAT_SLOW
        t0 = time.perf_counter()
        try:
            if slow:
                with self._working("The reference through the effects\u2026"):
                    QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)    # (the card drawn first)
                    return self._fx_library_preview(small, None)
            return self._fx_library_preview(small, None)
        finally:
            self._studio_float_cost = time.perf_counter() - t0

    def _reference_overlay(self, painter, rect):
        """Over the panel's picture (*rect*: where it lies in the panel) while it is
        Studio's picture side: what the window lays over that side - the crosshair
        and the composition / perspective grids, as set there (drawn by the same
        code: drawing/comp_grids)."""
        if not self.__dict__.get('_studio_float_on') or not getattr(self, 'lines_visible', True):
            return
        if self.crosshair_overlay:
            painter.setPen(self._crosshair_pen or self._guide_pen())
            c = rect.center()
            painter.drawLine(QPointF(c.x(), rect.top()), QPointF(c.x(), rect.bottom()))
            painter.drawLine(QPointF(rect.left(), c.y()), QPointF(rect.right(), c.y()))
        if (self._comp_grids and self.__dict__.get('_comp_grids_shown', True)
                and not self._guides_off_for_video()):
            from random_image_viewer.drawing import comp_grids
            comp_grids.paint_grids(painter, QRectF(rect), list(self._comp_grids.items()),
                                   opacity=self._comp_grid_opacity / 100.0,
                                   params=self.__dict__.get('_grid_points') or {},
                                   width=float(self.__dict__.get('_comp_grid_width', 1)),
                                   colour_over=self.__dict__.get('_comp_grid_colour'))

    def _studio_float_repaint(self):
        """The panel drawn again (a grid came, went or was moved)."""
        win = self.__dict__.get('_reference')
        if win is not None and self.__dict__.get('_studio_float_on'):
            win.view.update()

    def _studio_float_cover(self):
        """The part of the view (label coordinates) the picture side of the sheet
        would show in while it is in the panel - a view wider than the canvas has
        room for its edge - or None: not floating, turned, or it is out of view."""
        if not self.__dict__.get('_studio_float_on') or not self.studio_mode or self.rotation_angle % 360:
            return None
        label = getattr(self, 'image_label', None)
        base = self.pixmap_cache.get(self.current_image) if self.current_image else None
        if label is None or base is None or base.isNull():
            return None
        try:
            tx = self._compute_line_transform()
            if not tx:
                return None
            off = self._studio_offset(base)
            scale = tx['zoomed_width'] / float(off + base.width())
            edge = (base.width() + off) / 2.0 * scale       # (the middle of the strip between the two)
            if self.flipped_h:
                rect = QRectF(0, 0, tx['draw_x'] + tx['zoomed_width'] - edge, label.height())
            else:
                rect = QRectF(tx['draw_x'] + edge, 0, label.width() - (tx['draw_x'] + edge), label.height())
        except Exception:
            return None
        rect = rect.intersected(QRectF(0, 0, label.width(), label.height()))
        return rect if rect.width() >= 1 and rect.height() >= 1 else None

    def _draw_studio_float_cover(self, painter, rect):
        """*rect* of the finished view filled with the background."""
        painter.save()
        try:
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
            painter.setOpacity(1.0)
            painter.setClipping(False)
            painter.fillRect(rect, self._canvas_brush())
        finally:
            painter.restore()

    @staticmethod
    def _same_view(a, b):
        return a is not None and b is not None and all(abs(x - y) < 1e-3 * max(1.0, abs(y)) for x, y in zip(a, b))

    def _studio_float_fit(self, path, force=False):
        """The view on the canvas alone: the sheet zoomed until the canvas fills the
        view, and moved so that it is in the middle (the picture side is off to the
        right, and covered where it would still show). For a new picture, another
        canvas size, or - while the view is still as it was put - another view size;
        a view moved by hand is left alone. True when the view was changed."""
        label = getattr(self, 'image_label', None)
        base = self.pixmap_cache.get(path)
        if label is None or base is None or base.isNull() or self.rotation_angle % 360:
            return False
        vw, vh = label.width(), label.height()
        bw, bh = base.width(), base.height()
        if vw < 60 or vh < 60 or bw < 1 or bh < 1:
            return False
        key = (path, bw, bh, vw, vh, bool(self.flipped_h))
        last = self.__dict__.get('_studio_float_key')
        put = self.__dict__.get('_studio_float_view')
        now = (label.zoom_factor, label.pan_offset_x, label.pan_offset_y)
        if not force:
            if key == last:
                return False
            if last is not None and last[:3] == key[:3] and not self._same_view(now, put):
                self._studio_float_key = key        # (moved by hand: kept through a resize)
                return False
        sheet_w = self._studio_offset(base) + bw
        fitted = QSize(sheet_w, bh).scaled(QSize(vw, vh), Qt.KeepAspectRatio)
        per = fitted.width() / float(sheet_w)           # view px per sheet px at zoom 1
        want = min(vw / float(bw), vh / float(bh)) * self._STUDIO_FLOAT_FILL
        zoom = max(label.min_zoom, min(label.max_zoom, want / per))
        scale = per * zoom
        pan = (int(fitted.width() * zoom) - bw * scale) / 2.0
        view = (zoom, -pan if self.flipped_h else pan, 0.0)
        self._studio_float_key, self._studio_float_view = key, view
        if self._same_view(now, view):
            return False
        label.zoom_factor, label.pan_offset_x, label.pan_offset_y = view
        self._update_zoom_readout()
        return True

    def _studio_float_unfit(self):
        """No longer floating: the whole sheet in view again, unless the view was
        moved by hand since it was put on the canvas. True when changed."""
        label = getattr(self, 'image_label', None)
        put, self._studio_float_view = self.__dict__.get('_studio_float_view'), None
        if label is None or put is None:
            return False
        if not self._same_view((label.zoom_factor, label.pan_offset_x, label.pan_offset_y), put):
            return False
        label.reset_zoom()
        self._update_zoom_readout()
        return True

    def _studio_float_picture(self, path):
        """The panel shows *path*'s picture as Studio's picture side would: through
        the view's effects, unless Studio keeps them off the picture. A new picture
        at once; an effect being changed a moment later (it is worked out for the
        whole picture, off the card - not at every step of a slider)."""
        base = self.pixmap_cache.get(path)
        if base is None or base.isNull():
            return
        through = bool(self.image_visible and self._any_effect_on()
                       and not (self.studio_fx_left or self.studio_ref_clean))
        key = (path, base.cacheKey(), self._fx_settings_sig() if through else None)
        shown = self.__dict__.get('_studio_float_shown')
        win = self._reference_window()
        if key == shown and win.studio:
            self._reference_up(win)
            win.view.update()           # (what lies over it may have changed: the grids)
            return
        if shown is not None and shown[:2] == key[:2] and win.studio and key[2] is not None:
            timer = self.__dict__.get('_studio_float_timer')
            if timer is None:
                timer = self._studio_float_timer = QTimer(self)
                timer.setSingleShot(True)
                timer.timeout.connect(self._studio_float_show)
            self._studio_float_due = (path, key)
            timer.start(self._STUDIO_FLOAT_WAIT)
            return
        self._studio_float_due = (path, key)
        self._studio_float_show()

    def _studio_float_show(self):
        due, self._studio_float_due = self.__dict__.get('_studio_float_due'), None
        if due is None or not self.__dict__.get('_studio_float_on'):
            return
        path, key = due
        base = self.pixmap_cache.get(path)
        if base is None or base.isNull() or path != self.current_image:
            return
        win = self._reference_window()
        picture = base
        if key[2] is not None:
            try:
                picture = self._studio_float_from_view(base)
                if picture is None:
                    picture = self._studio_float_effected(base, win)
            except Exception as e:
                print(f"Studio's picture in the panel: the effects not put on it ({e!r})")
        image = picture.toImage().convertToFormat(QImage.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(1.0)
        shown = self.__dict__.get('_studio_float_shown')
        same = bool(win.studio and shown is not None and shown[:2] == key[:2])
        win.set_studio(True)
        if win.show_image(image, path, keep_view=same):
            self._studio_float_shown = key
        self._reference_up(win)

    # -- a Studio canvas by itself -----------------------------------------

    def studio_menu(self, at=None):
        """Studio's right-click menu."""
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        go = menu.addAction("Continue on the canvas alone (the picture into the Reference panel)",
                            self.continue_on_canvas)
        go.setEnabled(bool(self.studio_mode and self.current_image))
        go.setToolTip("The Studio canvas becomes a sketch of its own, the whole window, with your layers as they "
                      "are; the picture you painted from floats in the Reference panel. Studio off alone goes "
                      "back to the picture and puts the canvas out of sight")
        floats = menu.addAction("The picture in the floating panel (the canvas alone in the window)")
        floats.setCheckable(True)
        floats.setChecked(self._studio_float_wanted())
        floats.triggered.connect(lambda on: self.toggle_studio_float(on))
        floats.setToolTip("Studio as it is - the slideshow, next / previous, the effects - with its picture side "
                          "in the Reference panel: put it, size it, lay it over the canvas as you like")
        menu.addAction("Reference panel: show / hide", lambda: self.toggle_reference_panel())
        btn = getattr(self, 'studio_btn', None)
        menu.exec(at if at is not None else btn.mapToGlobal(btn.rect().bottomLeft()))

    def continue_on_canvas(self):
        """A Studio painting goes on by itself: the canvas as a sketch of the
        same size, its layers on it as they are, Studio off, the picture into
        the Reference panel. The sketch's path, or None when it could not."""
        path = self.current_image
        base = self.pixmap_cache.get(path) if path else None
        if not self.studio_mode or base is None or base.isNull():
            self.status.showMessage("Continue on the canvas alone: that is for a Studio canvas", 4000)
            return None
        if is_video_file(path) or is_animated_image(path) or any(
                getattr(self, a, None) for a in ('_pdf_doc', '_epub_doc', '_cbr_doc')):
            self.status.showMessage("Continue on the canvas alone: a still picture's canvas only", 4000)
            return None
        try:
            self.commit_selection()     # a transform under way goes in as it is
        except Exception:
            pass
        try:
            self._card_flush()          # (memory level with the card)
        except Exception as e:
            print(f"Continue on the canvas: the card not flushed first ({e!r})")
        w, h = base.width(), base.height()
        # the painting put aside as a picture change does it (fresh empty layers in its
        # place), then taken out of the picture's keeping: it is the sketch's from here
        moved = None
        if self._keep_painting():
            moved = self.__dict__.get('_kept_paintings', {}).pop(path, None)
        self.toggle_studio_mode(False)          # (no marks on the picture now: nothing is shifted)
        sketch = self.new_draw_canvas(size=(w, h))
        if not sketch:
            if moved is not None:               # back where it was
                self.__dict__.setdefault('_kept_paintings', {})[path] = moved
                self.toggle_studio_mode(True)
                self.display_image(path)
            self.status.showMessage("Continue on the canvas alone: the sketch could not be made", 5000)
            return None
        if moved is not None:
            for layer in moved['layers']:
                for stroke in layer.marks.get('drawn_free_strokes', []):
                    try:
                        stroke.render = None    # (its picture was the Studio view's)
                    except AttributeError:
                        pass
                # the canvas lay at the sheet's left edge and the sketch's does: the
                # layer's image is the same pixels in the same place, taken up for
                # the new sheet as a Studio switch takes it (not laid again)
                self._shift_raster(layer, 0)
            # ... given to the sketch as a painting it was left with: shown now, it is back on
            self.__dict__.setdefault('_kept_paintings', {})[sketch] = dict(
                moved, studio=False, dx=0, under=None, under_visible=False, hid_picture=False)
            self.display_image(sketch)
        self.reference_show(path)
        QTimer.singleShot(0, lambda: self.status.showMessage(
            f"Your canvas is a sketch of its own now ({w} \u00d7 {h}); the picture is in the Reference panel", 7000))
        return sketch
