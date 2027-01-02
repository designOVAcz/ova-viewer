"""Sheets and projects: a new canvas, Studio, saving / opening a project, saving pictures.

A part of the main window (RandomImageViewer inherits ProjectMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import contextlib
import os
import time

from PySide6.QtWidgets import QApplication, QFileDialog, QMenu
from PySide6.QtGui import QPixmap, QPainter, QColor, QImageReader, QImage
from PySide6.QtCore import Qt, QTimer, QSize, QRect, QRectF, QPointF
from random_image_viewer.image_utils import is_animated_image, is_video_file
from random_image_viewer import colour_profile
from random_image_viewer.drawing.layers import Layer
from random_image_viewer.widgets.color_picker_popup import ColorPickerPopup
from random_image_viewer.viewer.window_parts import _still_answering, _ProgressCard, RulerLine


class ProjectMixin:
    def sheet_color(self):
        return QColor(*self._CANVAS_FILL)

    def set_sheet_color(self, color):
        """🎨 The canvas sheet's colour: the grey under the 🧵 weave - Studio's
        canvas, the canvas under a hidden picture, Canvas layers (the ones still
        in the old colour follow) and every new sketch from now. Not the
        background (that is the layer window's swatch)."""
        color = QColor(color)
        if not color.isValid():
            return
        old = QColor(*self._CANVAS_FILL)
        self._CANVAS_FILL = (color.red(), color.green(), color.blue())
        self._settings.setValue("sheet_color", color.name())
        if getattr(self, 'under_canvas', None) is not None:
            self.under_canvas = QColor(color)
        for layer in getattr(self, 'layers', []):
            fill = getattr(layer, 'fill', None)
            if fill is not None and QColor(fill).rgb() == old.rgb():
                layer.fill = QColor(color)
        if self.studio_mode and self.current_image and old.rgb() != color.rgb():
            # the Studio canvas is part of the sheet the view is made from: made again
            self._studio_kept = None
            self.clear_lut_cache()
            self._invalidate_line_caches()
            self.display_image(self.current_image)
        elif not self._recolour_sketch(old, color):
            self._layer_redraw_timer.start()
        self._sync_real_paint()

    def _recolour_sketch(self, old, color):
        """The sketch being painted on (a flat PNG in the sheet colour) takes the
        new sheet colour at once - its picture in memory now (the picker's
        drags follow live), the file a moment later. True when it did."""
        path = self.current_image
        if not path or not os.path.basename(path).startswith('sketch_'):
            return False
        pm = self.pixmap_cache.get(path)
        img = pm.toImage() if pm is not None else QImage(path)
        if img.isNull():
            return False
        w, h = img.width(), img.height()
        seen = {img.pixelColor(0, 0).rgb(), img.pixelColor(w - 1, h - 1).rgb(), img.pixelColor(w // 2, h // 2).rgb(),
                img.pixelColor(w - 1, 0).rgb(), img.pixelColor(0, h - 1).rgb()}
        if seen != {old.rgb()} and seen != {QColor(color).rgb()}:
            return False            # (not a flat sheet any more: a picture loaded onto it)
        filled = QImage(w, h, QImage.Format_RGB32)
        filled.fill(QColor(color))
        self.pixmap_cache[path] = QPixmap.fromImage(filled)
        self._invalidate_line_caches()
        self._sketch_save = (path, filled)
        timer = self.__dict__.get('_sketch_save_timer')
        if timer is None:
            timer = self._sketch_save_timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(600)
            timer.timeout.connect(self._sketch_save_now)
        timer.start()                   # (the file: once the picker rests)
        self.display_image(path)
        return True

    def _sketch_save_now(self):
        got = self.__dict__.pop('_sketch_save', None)
        if got is None:
            return
        path, image = got
        try:
            image.save(path, 'PNG')
        except Exception as e:
            print(f"sketch recolour not saved: {e!r}")

    def choose_sheet_color(self, anchor):
        """The sheet colour's picker (the Ova palette in it) under *anchor*."""
        popup = self.__dict__.get('_sheet_popup')
        if popup is None:
            popup = self._sheet_popup = ColorPickerPopup(self)
            popup.set_title("Canvas sheet")
            popup.color_picked.connect(self.set_sheet_color)
        popup.set_anchor(anchor)
        if popup.isVisible():
            if popup.is_pinned():
                self._sheet_popup_pos = popup.pos()
            popup.hide()
            return
        popup.set_color(self.sheet_color())
        popup.set_palette_colors(self._snapped_colors())
        popup.adjustSize()
        self._place_color_popup(popup, anchor, self.__dict__.get('_sheet_popup_pos'))
        popup.show()
        popup.raise_()

    def _insert_canvas_into_playlist(self, path):
        """Show a new canvas without replacing what you were browsing.

        Opening it like any other file loads its folder as the playlist - and
        that folder is the temp folder holding every sketch made so far - so
        scrolling on walked through old sketches instead of returning to your
        images. Instead the canvas is slotted in right after the current item:
        next / previous carry on through your own images, and the sketch stays
        in the list so you can come back to it.
        """
        if not path or not os.path.isfile(path):
            return False
        # A type filter must not hide the canvas that was just made.
        self._hidden_types.discard(os.path.splitext(path)[1].lower())
        items = list(getattr(self, '_all_items', []) or [])
        if path not in items:
            # (💼 opened from the list: after the project's own entry)
            anchor = self.__dict__.get('_project_anchor') or self.current_image
            idx = items.index(anchor) + 1 if anchor in items else len(items)
            items.insert(idx, path)
        self._set_playlist_items(items)
        self._update_title()
        self._load_playlist_item(path)
        if path in self.images:
            self.current_index = self.images.index(path)
        return True

    # 📝's sizes (right-click): a name, width x height in px - None: the window's
    CANVAS_SIZES = (
        ("The window's size", None),
        ("Full HD", (1920, 1080)),
        ("Square 2K", (2048, 2048)),
        ("4K", (3840, 2160)),
        ("Square 4K", (4096, 4096)),
        ("A4 at 300 dpi", (2480, 3508)),
        ("A4 at 300 dpi, on its side", (3508, 2480)),
        ("A3 at 300 dpi", (3508, 4960)),
        ("6K", (6144, 3456)),
        ("8K", (7680, 4320)),
    )

    def show_canvas_size_menu(self, at=None):
        """📝 right-click: a new sketch of a chosen size."""
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        head = menu.addAction("New sketch")
        head.setEnabled(False)
        for name, size in self.CANVAS_SIZES:
            text = name if size is None else f"{name}   {size[0]} × {size[1]}"
            menu.addAction(text, lambda s=size: self.new_draw_canvas(size=s))
        menu.addSeparator()
        menu.addAction("Another size…", self.new_draw_canvas_asked)
        if self.studio_mode and self.current_image:
            # (a Studio canvas, on by itself: viewer/reference.py)
            menu.addSeparator()
            menu.addAction("From the Studio canvas: continue on it alone", self.continue_on_canvas)
        btn = getattr(self, 'new_canvas_btn', None)
        menu.exec(at if at is not None else btn.mapToGlobal(btn.rect().bottomLeft()))

    def new_draw_canvas_asked(self):
        """A new sketch, its size typed: "3000 x 2000"."""
        import re
        from PySide6.QtWidgets import QInputDialog
        last = self._settings.value("canvas_size", "3000 x 2000", type=str)
        text, ok = QInputDialog.getText(self, "New sketch", "Width x height, in pixels:", text=last)
        if not ok:
            return None
        got = re.findall(r'\d+', text or '')
        if len(got) != 2:
            self.status.showMessage("New sketch: a width and a height, as 3000 x 2000", 5000)
            return None
        self._settings.setValue("canvas_size", f"{got[0]} x {got[1]}")
        return self.new_draw_canvas(size=(int(got[0]), int(got[1])))

    def new_draw_canvas(self, *_clicked, size=None):
        """Open a blank mid-grey canvas with the free-draw tool switched on.

        The canvas is a real PNG in a temp folder rather than an in-memory
        pixmap, so it travels the same path as any opened image: drawing,
        effects, undo and 💾 Save current view all work on it untouched. It is
        sized to the drawing area so it displays 1:1 — saving captures the view,
        so a larger canvas would only be scaled back down.
        """
        # Over a picture: the middle grey canvas goes under the picture, and
        # the picture is hidden to draw on it - ticking 🖼 Picture in 📚
        # brings it back under the paint. Nothing open: a blank sketch.
        # (A size asked for: always a sheet of its own.)
        if (size is None and self.current_image and not is_video_file(self.current_image)
                and not is_animated_image(self.current_image)
                and not os.path.basename(self.current_image).startswith("sketch_")):
            self.under_canvas = QColor(*self._CANVAS_FILL)
            self.under_canvas_visible = True
            if self.image_visible:
                self._sketch_hid_picture = True
                self.toggle_image_visibility(False)
            else:
                self.display_image(self.current_image)
            self._refresh_layer_window()
            btn = getattr(self, 'free_draw_tool_btn', None)
            if btn is not None and not btn.isChecked():
                btn.setChecked(True)
            self.status.showMessage(
                "New sketch on a canvas under the picture - tick 🖼 Picture in 📚 Layers "
                "to see the picture under your paint", 6000)
            QTimer.singleShot(0, self._sketch_panels)
            return self.current_image
        try:
            import tempfile

            # The drawing area's size in screen pixels (Windows scaling in):
            # the sketch covers the window at 100 %, a pixel a pixel.
            label = getattr(self, 'image_label', None)
            try:
                dpr = float(label.devicePixelRatioF()) if label is not None else 1.0
            except Exception:
                dpr = 1.0
            width = max(640, round(label.width() * dpr) if label is not None else 1280)
            height = max(480, round(label.height() * dpr) if label is not None else 800)
            if size is not None:
                # (as big as a file may be saved: 16384 px, 80 MP)
                width, height = max(16, int(size[0])), max(16, int(size[1]))
                if max(width, height) > self._EXPORT_MAX_SIDE or width * height > self._EXPORT_MAX_PIXELS:
                    self.status.showMessage(
                        f"New sketch: {width} × {height} is too big - at most "
                        f"{self._EXPORT_MAX_SIDE} px a side and {self._EXPORT_MAX_PIXELS // 1_000_000} megapixels", 6000)
                    return None

            canvas = QPixmap(width, height)
            canvas.fill(QColor(*self._CANVAS_FILL))

            tmp_dir = os.path.join(tempfile.gettempdir(), "ova_viewer_canvas")
            try:
                os.makedirs(tmp_dir, exist_ok=True)
            except OSError:
                tmp_dir = tempfile.gettempdir()
            name = f"sketch_{int(time.time() * 1000)}.png"
            path = os.path.join(tmp_dir, name)
            if not canvas.save(path, "PNG"):
                self.status.showMessage("Could not create a new canvas")
                return None

            if not self._insert_canvas_into_playlist(path):
                self.status.showMessage("Could not open the new canvas")
                return None

            # Hand over a tool that is ready to draw with.
            btn = getattr(self, 'free_draw_tool_btn', None)
            if btn is not None and not btn.isChecked():
                btn.setChecked(True)
            elif not self.free_draw_mode:
                self.toggle_free_draw(True)

            note = ""
            if size is not None:
                # what it is painted at: its own pixels up to the layer's limits, and laid
                # again at its full size when it is saved
                self.display_image(path)
                base = self.pixmap_cache.get(path)
                if base is not None and not base.isNull():
                    k = self._canvas_scale_for(QRectF(0, 0, base.width(), base.height()))
                    pw, ph = round(base.width() * k), round(base.height() * k)
                    if pw < width - 2:
                        note = f" (painted at {pw} × {ph}, saved at {width} × {height})"
            self.status.showMessage(
                f"New canvas {width}\u00d7{height}{note} \u2014 draw, then 💾 to save", 8000)
            QTimer.singleShot(0, self._sketch_panels)
            return path
        except Exception as e:
            print(f"new_draw_canvas error: {e}")
            return None

    def _sketch_panels(self):
        """📝 New sketch: the panels for painting - 🖌 Brush snapped to the
        top left with 📚 Layers under it (the left dock; one that does not
        fit below starts the next column), and the 🎨 colour box open with
        them. Docked, they follow the
        window; dragged away, one stays where it is dropped."""
        self._show_color_box_for_painting(always=True)
        state = self._dock_state()
        for k in ('brush', 'layers'):
            state[k] = state.get(k) or 'left'       # docked: on the side they were, else the left
        self._save_dock_state()
        self._brush_window_pos = self._layer_window_pos = None
        for name in ('brush_texture_btn', 'layers_btn'):
            btn = getattr(self, name, None)
            if btn is not None and not btn.isChecked():
                btn.setChecked(True)
        QTimer.singleShot(0, self._place_sketch_panels)

    def _place_sketch_panels(self):
        # The DRAW panel open (unfolded) and snapped to the top right corner,
        # as ◧ Studio does - not while the panels are hidden (▣ off).
        draw = getattr(self, '_panel_by_key', {}).get('DRAW')
        if (draw is not None and not getattr(self, '_panels_hidden', False)
                and self._ui_chrome_visible()):
            self._dock_paint_and_draw()     # 🖌 PAINT top middle, DRAW top right
        self._dock_place()
        for win in (getattr(self, '_brush_window', None), getattr(self, '_layer_window', None)):
            if win is not None and win.isVisible():
                win.raise_()

    def _studio_offset(self, base):
        """Where the picture starts on the Studio sheet built from *base*."""
        return base.width() + max(8, round(base.width() * self._STUDIO_GAP))

    def _studio_sheet(self, base):
        """*base* - the picture as loaded - as ◧ Studio shows it: a mid-grey
        canvas of the same size on the left, a strip, then the picture.

        Everything downstream (effects, turning, zoom, layers, marks, 💾)
        takes this sheet for the picture, so it all works on both halves
        alike - a value or colour study shows the painting and the picture
        through the same filter. *base* itself while Studio is off.
        """
        if not self.studio_mode or base is None or base.isNull():
            return base
        # ◧✨← the canvas shows the picture through the effects (a study to
        # start from); kept while the picture and the effects stay the same.
        study = self._fx_projected() and self._any_effect_on()
        # (the sheet's colour in the key: kept by the picture alone, the canvas stayed
        # the colour it was first made in whatever was picked afterwards)
        key = (base.cacheKey(), self._fx_settings_sig() if study else None, tuple(self._CANVAS_FILL))
        kept = self._studio_kept
        if kept is not None and kept[0] == key:
            return kept[1]
        x = self._studio_offset(base)
        sheet = QPixmap(x + base.width(), base.height())
        sheet.fill(Qt.transparent)
        painter = QPainter(sheet)
        painter.fillRect(0, 0, base.width(), base.height(), QColor(*self._CANVAS_FILL))
        if study:
            painter.drawPixmap(0, 0, self._fx_on_picture(base))
        painter.drawPixmap(x, 0, base)
        painter.end()
        self._studio_kept = (key, sheet, x)
        return sheet

    def _shift_marks(self, dx):
        """Move every layer's marks *dx* along the picture's x axis: switching
        Studio moves the picture on the sheet, and its marks go with it (the
        ones on the canvas go off the picture and come back with Studio)."""
        if not dx:
            return

        def moved(p):
            if isinstance(p, QPointF):
                return QPointF(p.x() + dx, p.y())
            return (p[0] + dx, *p[1:])

        for layer in self.layers:
            marks = layer.marks
            marks['drawn_lines'][:] = [
                RulerLine(x + dx, x.thickness, x.color) if isinstance(x, RulerLine) else x + dx
                for x in marks['drawn_lines']]
            # drawn_horizontal_lines: a y position, which does not move
            for line in marks['drawn_free_lines']:
                line['start'], line['end'] = moved(line['start']), moved(line['end'])
            for mark in (*marks['drawn_free_lines'], *marks['drawn_fills']):
                if mark.get('gradient'):        # 🌈 it runs where it ran on the mark
                    g = mark['gradient']
                    mark['gradient'] = dict(g, start=moved(g['start']), end=moved(g['end']))
            for stroke in marks['drawn_free_strokes']:
                stroke[:] = [moved(p) for p in stroke]
                if getattr(stroke, 'stamps', None):
                    stroke.stamps = [moved(s) for s in stroke.stamps]
                stroke.render = None            # laid for the old place
            for fill in marks['drawn_fills']:
                fill['points'] = [moved(p) for p in fill.get('points') or []]
            for image in marks['drawn_images']:
                image['corners'] = [moved(p) for p in image['corners']]
            for stroke in marks['erase_strokes']:
                stroke[:] = [moved(p) for p in stroke]
            self._shift_raster(layer, dx)

    def _shift_raster(self, layer, dx):
        """*layer*'s image moved *dx* with its marks: the same pixels in a
        new place, taken up again as a project's image is ('adopt': keyed
        anew for the new sheet). Thrown away instead, every ◧ Studio on /
        off laid every stroke again - 48 s with 1038 strokes."""
        kept = layer.raster
        if not (kept or {}).get('canvas') or kept.get('image') is None:
            layer.raster = None
            return
        old_key = kept.get('key')
        # ('shifted': it held its paint before, and still does - the check
        # a project's image gets measures every stroke, ~1 s twice here)
        layer.raster = dict(kept, rect=QRectF(kept['rect']).translated(dx, 0), key='adopt',
                            shifted=True)
        for patch in getattr(layer, 'canvas_patches', None) or []:
            if patch.get('key') == old_key:
                patch['key'] = 'adopt'      # (its undo patches go with it)

    def _studio_draw_panel(self, on):
        """◧ Studio on: the DRAW panel open (unfolded) and snapped to the top
        right corner. Off: back where and how it was. Not while the panels
        are hidden (▣ off / minimal mode)."""
        panel = getattr(self, '_panel_by_key', {}).get('DRAW')
        if panel is None:
            return
        if on:
            if getattr(self, '_panels_hidden', False) or not self._ui_chrome_visible():
                return
            paint = getattr(self, '_panel_by_key', {}).get('PAINT')
            if self._studio_draw_was is None:
                self._studio_draw_was = (panel.state(), panel.isHidden(),
                                         (paint.state(), paint.isHidden()) if paint is not None else None)
            self._dock_paint_and_draw()
        elif self._studio_draw_was is not None:
            st, hidden, paint_was = self._studio_draw_was
            self._studio_draw_was = None
            paint = getattr(self, '_panel_by_key', {}).get('PAINT')
            for p, (pst, phidden) in ((panel, (st, hidden)),) + (((paint, paint_was),)
                                                                 if paint is not None and paint_was else ()):
                p.apply_state(pst)
                if not pst.get('moved'):
                    p.mark_user_moved(False)
                if phidden:
                    p.hide()
            self._arrange_floating_panels()

    def _dock_paint_and_draw(self):
        """🖌 PAINT open at the top middle, DRAW open in the top right corner
        - under PAINT's line when the two would overlap (◧ Studio, a new
        sketch)."""
        by_key = getattr(self, '_panel_by_key', {})
        draw = by_key.get('DRAW')
        paint = self._paint_panel_home()
        if draw is not None:
            draw.show()
            draw.set_collapsed(False, emit=False)
            draw.stick_to(None)
            top = 8
            right = self.image_label.width() - 8 - draw.width()
            if paint is not None and paint.x() + paint.width() + 8 > right:
                top = 8 + paint.height() + 8
            draw.dock('right', 'top', gap_y=top)
            draw.raise_()

    def toggle_studio_mode(self, on):
        """◧ Studio on / off: a blank grey canvas the size of the picture on
        its left, with the brush ready, to paint what you see on the right.

        It stays on from picture to picture. A drawing already on the picture
        keeps its place on it; switching Studio off hides what was painted
        on the canvas and switching it back on shows it again. Moving to
        another picture puts the painting aside; it comes back with its
        picture (see _keep_painting).
        """
        on = bool(on)
        btn = getattr(self, 'studio_btn', None)
        if btn is not None and btn.isChecked() != on:
            btn.blockSignals(True); btn.setChecked(on); btn.blockSignals(False)
        if on == self.studio_mode:
            return
        self.cancel_fill()
        path = self.current_image
        base = self.pixmap_cache.get(path) if path else None
        if base is not None and not base.isNull() and any(
                layer.has_marks() for layer in self.layers):
            dx = self._studio_offset(base)
            self._shift_marks(dx if on else -dx)
        self.studio_mode = on
        self._studio_kept = None
        self.clear_lut_cache()
        self._invalidate_line_caches()
        if hasattr(self, 'image_label'):
            self.image_label.reset_zoom()   # fit the sheet: both halves in view
        if path:
            self.display_image(path)
        brush_btn = getattr(self, 'brush_texture_btn', None)
        if on:
            draw = getattr(self, 'free_draw_tool_btn', None)
            if draw is not None and not draw.isChecked():
                draw.setChecked(True)
            # The 🖌 Brush panel comes up with it (docked on the left).
            self._studio_opened_brush = brush_btn is not None and not brush_btn.isChecked()
            if self._studio_opened_brush:
                brush_btn.setChecked(True)
            QTimer.singleShot(0, lambda: self._show_color_box_for_painting(always=True))   # 🎨 open
        elif getattr(self, '_studio_opened_brush', False):
            # Studio put it up: Studio takes it away again.
            self._studio_opened_brush = False
            if brush_btn is not None and brush_btn.isChecked():
                brush_btn.setChecked(False)
        self._studio_draw_panel(on)
        self._update_layer_badge()          # ◧ the ✎ layer badge comes and goes with Studio
        if on:
            still = path and not is_video_file(path) and not is_animated_image(path)
            self.status.showMessage(
                "◧ Studio: paint on the grey canvas on the left — 💾 saves both side by side"
                if still or not path else
                "◧ Studio: the canvas shows beside still pictures and pages, not videos or animations",
                6000)
        else:
            self.status.showMessage("◧ Studio off", 3000)
        if on:
            # (the Reference panel is open: it is Studio's picture side from here - viewer/reference.py)
            ref = self.__dict__.get('_reference')
            if ref is not None and ref.isVisible() and not self.__dict__.get('_studio_float_on'):
                self._studio_float_auto()
        if self.mask_mode:
            self._mask_new_picture()    # 🎭 (the picture moved on the sheet: a new mask, its panel's ◧ row)

    def _working(self, title):
        """⏳ with self._working("Saving ...") as card: the loader card
        (see _ProgressCard) and a wait cursor while the block runs;
        card.set(fraction, step) moves it on."""
        from contextlib import contextmanager

        @contextmanager
        def run():
            card = self.__dict__.get('_progress_card')
            if card is None:
                card = self._progress_card = _ProgressCard(self)
            outer = card.isVisible()        # (inside another: that one goes on)
            if not outer:
                card.start(title)
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                yield card
            finally:
                QApplication.restoreOverrideCursor()
                if not outer:
                    card.finish()
        return run()

    def save_project(self, ask=False, wait=False):
        """💼 Save the painting as an Ova project. True when saved - or, in
        the background, when the saving has begun.

        What is saved is taken here in a moment (project_file.snapshot) and
        written by a thread of its own, as an autosave is: the thin line along
        the bottom and the status bar say how far it got, and the app goes on
        answering - painting too, the writing gives way to the pen. Written
        here, a big painting held the app 11 s (Windows' busy cursor, "not
        answering"). *wait*: written before this returns (the painting is
        about to go: closing, another project)."""
        from random_image_viewer import project_file
        job = self.__dict__.get('_save_job')
        if job is not None:
            if not wait:
                self.status.showMessage(f"💼 Still saving {os.path.basename(job['path'])} ...", 3000)
                return True
            self._save_join()
        if not self.current_image or not os.path.isfile(self.current_image):
            self.status.showMessage("💼 Nothing to save - open a picture or start a sketch first", 4000)
            return False
        if self.__dict__.get('_flow') is not None:
            self._halo_settle_finish()      # (paint still running: saved where it is, not as it was drawn)
        path = self._project_path
        if path and self.current_image != getattr(self, '_project_picture', None):
            ask = True          # another picture since: not into that project unasked
        if ask or not path:
            from PySide6.QtWidgets import QFileDialog
            start = path or os.path.join(
                self._settings.value("project_dir", os.path.join(os.path.expanduser("~"), "Documents")),
                os.path.splitext(os.path.basename(self.current_image))[0] + project_file.SUFFIX)
            path, _ = QFileDialog.getSaveFileName(self, "Save Ova project", start,
                                                  "Ova project (*.ova)")
            if not path:
                return False
            if not path.lower().endswith(project_file.SUFFIX):
                path += project_file.SUFFIX
        import threading
        try:
            snap = project_file.snapshot(self, thumbnail=True)
        except Exception as e:
            self.status.showMessage(f"💼 Project not saved: {e}", 6000)
            return False
        job = self._save_job = {'path': path, 'picture': self.current_image, 'sig': self._marks_signature(),
                                'error': None, 'at': (0.01, "starting"), 'waited': bool(wait)}

        def progress(fraction, what=None):
            job['at'] = (fraction, what)        # (read by the main thread's timer)

        def painting():
            # (read from the thread: plain attributes, a moment old at worst)
            return bool(not job['waited'] and (
                self.is_drawing_free_stroke or self.current_stroke
                or time.monotonic() - self.__dict__.get('_last_paint_t', 0.0) < 1.0))

        def write():
            try:
                project_file.write_snapshot(snap, path, progress, pause=painting)
            except Exception as e:
                job['error'] = e

        job['thread'] = threading.Thread(target=write, name="save", daemon=True)
        job['thread'].start()
        if wait:
            return self._save_join()
        timer = self.__dict__.get('_save_timer')
        if timer is None:
            timer = self._save_timer = QTimer(self)
            timer.setInterval(80)
            timer.timeout.connect(self._save_tick)
        timer.start()
        self._save_tick()
        return True

    def _save_tick(self):
        """The save in the background: how far it got, shown; done, noted."""
        job = self.__dict__.get('_save_job')
        if job is None:
            self._save_timer.stop()
            return
        if job['thread'].is_alive():
            fraction, what = job['at']
            busy = getattr(self, '_busy_line', None)
            if busy is not None:
                busy.show_progress(fraction)
            self.status.showMessage(
                f"💼 Saving {os.path.basename(job['path'])} - {what or ''} {fraction * 100:.0f}%")
            return
        self._save_timer.stop()
        self._save_done()

    def _save_join(self):
        """The save under way finished before going on (the wait cursor
        meanwhile). True when it was saved."""
        job = self.__dict__.get('_save_job')
        if job is None:
            return True
        job['waited'] = True                # (no giving way to the pen any more)
        busy = getattr(self, '_busy_line', None)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            while job['thread'].is_alive():
                job['thread'].join(0.05)
                fraction, what = job['at']
                if busy is not None:
                    busy.show_progress(fraction)
                    busy.repaint()
                self.status.showMessage(
                    f"💼 Saving {os.path.basename(job['path'])} - {what or ''} {fraction * 100:.0f}%")
                self.status.repaint()
                _still_answering()
        finally:
            QApplication.restoreOverrideCursor()
        timer = self.__dict__.get('_save_timer')
        if timer is not None:
            timer.stop()
        return self._save_done()

    def _save_done(self):
        """A written save: the project is this file from here (or why not)."""
        job, self._save_job = self.__dict__.get('_save_job'), None
        busy = getattr(self, '_busy_line', None)
        if busy is not None and getattr(self, '_settle_job', None) is None:
            busy.hide()
        if job is None:
            return True
        if job['error'] is not None:
            self.status.showMessage(f"💼 Project not saved: {job['error']}", 6000)
            return False
        path = job['path']
        self._project_path = path
        self._project_picture = job['picture']
        self._project_saved_marks = job['sig']      # (as it was when taken: strokes since are unsaved)
        self._autosaved_sig = (job['picture'], job['sig'])      # (... and nothing to autosave till then)
        self._settings.setValue("project_dir", os.path.dirname(path))
        self._remember_project(path)
        self._update_title()
        self.status.showMessage(f"💼 Saved {os.path.abspath(path)}", 6000)
        return True

    def open_project(self, path=None):
        """💼 Open an Ova project: the painting as it was saved."""
        from random_image_viewer import project_file
        if not path:
            from PySide6.QtWidgets import QFileDialog
            path, _ = QFileDialog.getOpenFileName(
                self, "Open Ova project",
                self._settings.value("project_dir", os.path.join(os.path.expanduser("~"), "Documents")),
                "Ova project (*.ova)")
            if not path:
                return False
        if not self._project_may_close():
            return False
        try:
            with self._working(f"💼 Opening {os.path.basename(path)}") as card:
                project_file.load_project(self, path, progress=card.set)
        except Exception as e:
            self.status.showMessage(f"💼 Project not opened: {e}", 6000)
            return False
        self._project_path = path
        self._project_picture = self.current_image
        self._project_saved_marks = self._marks_signature()
        self._settings.setValue("project_dir", os.path.dirname(path))
        self._remember_project(path)
        self._update_title()
        # (just opened: nothing new to keep safe - an autosave of all of it started a
        # moment later all the same, 5-7 s of writing beside the first strokes)
        self._autosaved_sig = (self.current_image, self._marks_signature())
        self.status.showMessage(f"💼 Opened {os.path.basename(path)}", 4000)
        return True

    def _apply_project_real_paint(self, real):
        """🧴 The real paint canvas a project was painted on, brought back with it:
        weave, strength, scale, tooth, the sheet colour, wet canvas and water,
        drying and paint load. None (an older project): the app's own stay."""
        if not real:
            return
        try:
            weave = real.get('weave')
            if weave is not None and weave != self.canvas_weave_set:
                if weave.startswith('file:') and not os.path.isfile(weave[5:]):
                    weave = 'canvas'                # (your own texture, not on this machine)
                self.set_canvas_weave(weave)
            if 'strength' in real and int(real['strength']) != self.canvas_weave_strength:
                self.set_canvas_weave_strength(int(real['strength']))
            if 'rough' in real and int(real['rough']) != self.canvas_roughness:
                self.set_canvas_roughness(int(real['rough']))
            if 'scale' in real and int(real['scale']) != self.canvas_weave_scale:
                self.set_canvas_weave_scale(int(real['scale']))
            if 'tooth' in real and bool(real['tooth']) != bool(self.canvas_tooth):
                self.set_canvas_tooth(bool(real['tooth']))
            if real.get('sheet_color'):
                colour = QColor(real['sheet_color'])
                if colour.isValid() and colour.rgb() != self.sheet_color().rgb():
                    self.set_sheet_color(colour)
            if 'wet_canvas' in real and bool(real['wet_canvas']) != bool(self.wet_canvas):
                self.set_wet_canvas(bool(real['wet_canvas']))
            if 'water' in real and int(real['water']) != self.wet_water:
                self.set_wet_water(int(real['water']))
            if 'dry' in real and int(real['dry']) != self.paint_dry_s:
                self.set_paint_dry_s(int(real['dry']))
            if 'load' in real and int(real['load']) != self.paint_load:
                self.set_paint_load(int(real['load']))
        except Exception as e:
            print(f"\U0001f9f4 the project's real paint canvas not restored: {e!r}")

    def apply_project(self, picture, manifest, layers, progress=None):
        """From project_file.load_project: the picture opened, the mode, the
        layers with their marks and the view put back as they were saved."""
        from random_image_viewer.drawing.layers import Layer
        mode = manifest.get('mode', {})
        view = manifest.get('view', {})
        # Studio off and an empty stack first: switching Studio moves the
        # marks there are, and the saved ones are where Studio puts them.
        if self.studio_mode:
            self.toggle_studio_mode(False)
        self.layers = [Layer("Layer 1")]
        self._bind_layer(self.layers[0])
        self._insert_canvas_into_playlist(picture)
        if mode.get('studio'):
            self.toggle_studio_mode(True)
        under = mode.get('under_canvas')
        self.under_canvas = QColor(under) if under else None
        self.under_canvas_visible = bool(mode.get('under_canvas_visible', True))
        if bool(mode.get('image_visible', True)) != bool(self.image_visible):
            self.toggle_image_visibility(bool(mode.get('image_visible', True)))
        for layer in layers:
            layer.raster = None
        self.layers = layers or [Layer("Layer 1")]
        for layer in self.layers:
            self._adopt_saved_raster(layer)
        self._layer_count = max(int(manifest.get('layer_count', 1)), len(self.layers))
        active = int(manifest.get('active_layer', 0))
        self._bind_layer(self.layers[max(0, min(active, len(self.layers) - 1))])
        if 'lines_visible' in mode and bool(mode['lines_visible']) != bool(self.lines_visible):
            try:
                self.toggle_line_visibility(bool(mode['lines_visible']))
            except Exception:
                self.lines_visible = bool(mode['lines_visible'])
        self.guides_opacity = min(1.0, max(0.0, float(mode.get('guides_opacity', 1.0))))
        self._apply_project_real_paint(manifest.get('real_paint'))
        if getattr(self, 'toggle_lines_btn', None) is not None:
            self.toggle_lines_btn.setToolTip(self._guides_tip())
        self.rotation_angle = int(view.get('rotation', 0)) % 360
        self.flipped_h = bool(view.get('flip_h', False))
        self.flipped_v = bool(view.get('flip_v', False))
        label = self.image_label
        label.zoom_factor = float(view.get('zoom', 1.0))
        label.pan_offset_x, label.pan_offset_y = (float(v) for v in view.get('pan', (0.0, 0.0)))
        rows = manifest.get('palette')
        if rows is not None:
            self.snapped_rows = [list(r) for r in rows]
            win = getattr(self, '_snap_palette_window', None)
            if win is not None:
                win.set_rows(self.snapped_rows)
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        self._invalidate_line_caches()
        self._refresh_layer_window()
        self._update_layer_chip()
        self._update_layer_badge()
        # Painting every layer again from its marks is most of the time:
        # each mark laid moves the loader on (see _paint_layer_marks).
        total = max(1, sum(len(list(self._ordered_marks(layer))) for layer in self.layers))
        laid = [0]

        def tick():
            laid[0] += 1
            if progress is not None:
                progress(0.35 + 0.63 * min(1.0, laid[0] / total), f"painting mark {laid[0]} of {total}")
        self._lay_tick = tick
        try:
            self.display_image(self.current_image)
        finally:
            self._lay_tick = None

    def _layer_paint_marks(self, layer):
        """*layer*'s marks painted into its image (the guides left out), in
        order - what its image holds (see _layer_image)."""
        return [(kind, m) for kind, m in self._ordered_marks(layer) if not self._is_guide(kind, m)]

    def _adopt_saved_raster(self, layer):
        """\U0001F4BC A layer opened from a project: the image saved with it
        becomes its own (see project_file._save_raster) when it holds just
        its marks - no laying them all again."""
        saved = layer.__dict__.pop('saved_raster', None)
        if not saved:
            return
        paint = self._layer_paint_marks(layer)
        if saved['count'] != len(paint):
            return
        want = self._layer_format()
        if saved['image'].format() != want:
            # (saved in the other depth: brought to the one in use, its undo pieces with it)
            saved['image'] = saved['image'].convertToFormat(want)
            for p in saved['patches']:
                p['image'] = p['image'].convertToFormat(want)
        layer.raster = {'canvas': True, 'key': 'adopt', 'image': saved['image'], 'count': len(paint),
                        'last': paint[-1][1] if paint else None, 'rect': saved['rect'], 'k': saved['k']}
        layer.canvas_patches = [
            {'key': 'adopt', 'count': p['count'], 'last': paint[p['count'] - 1][1] if p['count'] else None,
             'box': p['box'], 'image': p['image']}
            for p in saved['patches'] if 0 <= p['count'] <= len(paint)]
        height = saved.get('height')
        if height is not None and getattr(layer, 'impasto', None):
            # ⛰ its thickness map too (see _update_height: taken as this view's own
            # with the image) - not laid again stroke by stroke, its undo pieces with it
            layer.height_map = {
                'key': 'adopt', 'canvas': None, 'image': height['image'], 'count': len(paint),
                'last': paint[-1][1] if paint else None, 'dirty': None, 'serial': 1,
                'patches': [{'count': p['count'], 'last': paint[p['count'] - 1][1] if p['count'] else None,
                             'box': p['box'], 'image': p['image']}
                            for p in height['patches'] if 0 <= p['count'] <= len(paint)],
                'packed': None, 'rect': QRectF(saved['rect']), 'k': height['k']}

    def _marks_signature(self):
        """What the painting is now, cheaply: changed when a mark is added,
        removed or a layer changes (to know if there is anything unsaved)."""
        sig = []
        for layer in self.layers:
            sig.append((id(layer), layer.visible, layer.opacity, layer.blend,
                        tuple(len(layer.marks[f]) for f in sorted(layer.marks)),
                        tuple(id(m) for m in layer.marks.get('_undo_stack', [])[-3:])))
        return tuple(sig)

    def project_unsaved(self):
        return (self._project_path is not None
                and self.current_image == getattr(self, '_project_picture', None)
                and self.__dict__.get('_project_saved_marks') != self._marks_signature())

    def _project_may_close(self):
        """Before the project's painting goes (another project, quitting):
        its unsaved changes saved, dropped - or the action cancelled."""
        if self.__dict__.get('_save_job') is not None:
            self._save_join()               # (a save still being written: finished first)
        if not self.project_unsaved():
            return True
        from PySide6.QtWidgets import QMessageBox
        answer = QMessageBox.question(
            self, "Unsaved painting",
            f"Save the changes to {os.path.basename(self._project_path)} first?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if answer == QMessageBox.Save:
            return self.save_project(wait=True)
        return answer == QMessageBox.Discard

    def _unique_download_path(self, base, ext):
        """A free "OvaViewer_<base>_<timestamp><ext>" path in Downloads."""
        downloads_dir = os.path.join(os.path.expanduser("~"), "Downloads")
        try:
            if not os.path.isdir(downloads_dir):
                os.makedirs(downloads_dir, exist_ok=True)
        except Exception:
            # Fall back to the home directory if Downloads is unavailable
            downloads_dir = os.path.expanduser("~")

        from datetime import datetime
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        file_path = os.path.join(downloads_dir, f"OvaViewer_{base}_{timestamp}{ext}")

        # Guard against collisions (e.g. multiple saves within the same second)
        counter = 1
        while os.path.exists(file_path):
            file_path = os.path.join(downloads_dir, f"OvaViewer_{base}_{timestamp}_{counter}{ext}")
            counter += 1
        return file_path

    def _export_parts(self):
        """{name: QRect on the sheet} of what can be saved on its own."""
        base = self.pixmap_cache.get(self.current_image) if self.current_image else None
        if base is None or base.isNull():
            return {}
        if not self.studio_mode:
            # (the painting lies on the picture: the same piece, without it - and on the
            # 🧴 real paint canvas: the sheet colour and the weave under it, no picture)
            whole = QRect(0, 0, base.width(), base.height())
            return {'picture': whole, 'painting': QRect(whole), 'canvas': QRect(whole)}
        off = self._studio_offset(base)
        # 'canvas': the painting on its canvas (grey and paper), not transparent
        return {'canvas': QRect(0, 0, base.width(), base.height()),
                'painting': QRect(0, 0, base.width(), base.height()),
                'picture': QRect(off, 0, base.width(), base.height()),
                'both': QRect(0, 0, off + base.width(), base.height())}

    def _export_fits(self, rect, k):
        w, h = rect.width() * k, rect.height() * k
        return max(w, h) <= self._EXPORT_MAX_SIDE and w * h <= self._EXPORT_MAX_PIXELS

    def _render_sheet_part(self, rect, k, paper=True, grey=True, picture=True, sheet=True, size=None):
        """*rect* of the sheet (picture coordinates, upright, unflipped) at
        *k* times its size: the canvas, the picture from its file and every
        shown layer laid again at that size. The view's effects are left
        out - they are a way of looking, and they depend on the view's size.
        *paper* False: no canvas paper (📄 layers, the sketch's sheet) - the
        marks alone, on transparent. *grey* False: no ◧ Studio grey under
        the canvas (🎨 Painting only is saved on transparent). *picture*
        False: not the picture (the painting over it alone); *sheet* False:
        not the canvas under the picture (a sketch's grey) either. *size*: the
        image's size in px, exactly (the file's own: *k* times the rect, give
        or take a pixel of rounding)."""
        if not sheet and self.__dict__.get('under_canvas_visible'):
            self.under_canvas_visible = False
            try:
                return self._render_sheet_part(rect, k, paper, grey, picture, size=size)
            finally:
                self.under_canvas_visible = True
        path = self.current_image
        base = self.pixmap_cache[path]
        off = self._studio_offset(base) if self.studio_mode else 0
        sheet = QSize(off + base.width(), base.height())
        w, h = max(1, round(rect.width() * k)), max(1, round(rect.height() * k))
        kx = ky = float(k)
        if size is not None:
            w, h = size.width(), size.height()
            kx, ky = w / float(rect.width()), h / float(rect.height())
        # (16 bits a channel for a file saved that deep: save_sheet_part's _export_deep)
        out = QImage(w, h, QImage.Format_RGBA64_Premultiplied if self.__dict__.get('_export_deep')
                     else QImage.Format_ARGB32_Premultiplied)
        out.fill(Qt.transparent)
        painter = QPainter(out)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        ox, oy = -rect.x() * kx, -rect.y() * ky
        if (self.studio_mode or self.__dict__.get('_export_sheet_fill')) and grey:
            # (Studio's sheet; or 🧴 "Painting on the real paint canvas": the sheet colour
            # under the painting, the picture left out)
            painter.fillRect(QRectF(ox, oy, base.width() * kx, base.height() * ky),
                             QColor(*self._CANVAS_FILL))
        target = QRectF(ox + off * kx, oy, base.width() * kx, base.height() * ky)
        if picture and self.image_visible and target.intersects(QRectF(0, 0, w, h)):
            painter.save()
            painter.setOpacity(self._picture_look()[0] / 100)
            painter.drawImage(target, self._picture_at(path, target.size().toSize(), base))
            painter.restore()
        if self._export_picture_done is not None:
            self._export_picture_done()
        saved = (self.rotation_angle, self.flipped_h, self.flipped_v)
        self._exporting, self._export_pen_scale, self._export_no_paper = True, k, not paper
        self.rotation_angle, self.flipped_h, self.flipped_v = 0, False, False
        try:
            self._paint_marks(painter, w, h, sheet, kx, ky, ox, oy)
        finally:
            self.rotation_angle, self.flipped_h, self.flipped_v = saved
            self._exporting, self._export_pen_scale, self._export_no_paper = False, 1, False
            painter.end()
        return out

    def _picture_at(self, path, size, base):
        """The picture at *size*, from the file when the one in memory is
        smaller (large pictures are held at screen size) - and, for a file saved
        16 bits a channel (_export_deep), when the picture's file is that deep
        itself: the one in memory is 8 bit."""
        deep_file = False
        if self.__dict__.get('_export_deep'):
            try:
                from PySide6.QtGui import QImageReader
                deep_file = QImageReader(path).imageFormat() in (
                    QImage.Format_RGBA64, QImage.Format_RGBA64_Premultiplied, QImage.Format_RGBX64,
                    QImage.Format_Grayscale16)
            except Exception:
                deep_file = False
        if not deep_file and size.width() <= base.width() and size.height() <= base.height():
            return base.toImage().scaled(size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        try:
            from PySide6.QtGui import QImageReader
            reader = QImageReader(path)
            reader.setAutoTransform(True)
            full = reader.size()
            if full.isValid() and (full.width() > size.width() or full.height() > size.height()):
                reader.setScaledSize(size)      # decoded straight at that size
            image = colour_profile.to_srgb(reader.read())
            if not image.isNull():
                if image.size() != size:
                    image = image.scaled(size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
                return image
        except Exception:
            pass
        return base.toImage().scaled(size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)

    def save_sheet_part(self, part, k, size=None):
        """💾 menu: save *part* ('painting', 'canvas', 'picture', 'both') at *k* times -
        or at *size* px exactly (the file's own size: *k* is then that, about)."""
        self.commit_selection()         # a transform under way goes in as it is
        rect = self._export_parts().get(part)
        if rect is None:
            self.status.showMessage("Nothing to save", 3000)
            return
        busy = getattr(self, '_busy_line', None)
        exact = size
        size = (f"{exact.width()} × {exact.height()}" if exact is not None
                else f"{round(rect.width() * k)} × {round(rect.height() * k)}")

        def progress(fraction, what):
            # Shown at once: the work runs in this call, no event loop between.
            if busy is not None:
                busy.show_progress(fraction)
                busy.repaint()
            card.set(fraction, what)
            self.status.showMessage(f"💾 Saving {size} — {what} {fraction * 100:.0f}%")
            self.status.repaint()

        # The bottom line grows with the work: the picture (0-15 %), each
        # mark laid again at the size (15-85 %), the PNG written (85-100 %).
        total = max(1, sum(len(list(self._ordered_marks(layer)))
                           for layer in self.layers if layer.visible))
        done = [0, 0.0]

        def tick():
            done[0] += 1
            now = time.monotonic()
            if now - done[1] > 0.05:
                done[1] = now
                progress(0.15 + 0.70 * min(1.0, done[0] / total), "painting")

        working = self._working(f"\U0001F4BE Saving {size} px")      # ⏳ the loader card
        card = working.__enter__()
        progress(0.02, "picture")
        try:
            # The picture saved on its own while 🖼 Picture is unticked in 📚:
            # what is drawn over it, on transparent - no grey paper behind.
            # 🎨 Painting only: just the strokes, on transparent - no grey.
            self._export_tick = tick
            self._export_picture_done = lambda: progress(0.15, "painting")
            self._export_sheet_fill = part == 'canvas'
            self._export_weave_over = part != 'painting'
            # 16 bits a channel (the layers' setting): the file as deep. (Not with the
            # crosses saved along: they are worked into 8-bit pixels.)
            self._export_deep = bool(self.deep_layers) and not self._crosses_exported()
            try:
                image = self._render_sheet_part(
                    rect, k, paper=not (part == 'picture' and not self.image_visible),
                    grey=part != 'painting', picture=part not in ('painting', 'canvas'),
                    sheet=part != 'painting', size=exact)
            finally:
                self._export_tick = self._export_picture_done = None
                self._export_sheet_fill = False
                self._export_weave_over = False
                self._export_deep = False
            if part != 'painting':
                self._export_weave(image, rect, k)      # 🧵 the canvas's texture
            self._export_crosses(image, rect, k)        # ✛ while they show
            stem = os.path.splitext(os.path.basename(self.current_image))[0]
            name = {'painting': 'painting', 'canvas': 'painting_canvas',
                    'picture': 'sketch' if self._is_sketch() else 'picture',
                    'both': 'studio'}[part]
            times = f"{exact.width()}x{exact.height()}" if exact is not None else f"{k:g}x"
            file_path = self._unique_download_path(f"{stem}_{name}_{times}", ".png")
            progress(0.85, "writing PNG")
            if self._write_png_with_progress(image, file_path,
                                             lambda f: progress(0.85 + 0.15 * f, "writing PNG")):
                self.status.showMessage(
                    f"Saved to Downloads: {os.path.basename(file_path)} "
                    f"({image.width()} × {image.height()})", 6000)
            else:
                self.status.showMessage("Failed to save image", 4000)
        except Exception as e:
            print(f"Error saving {part}: {e!r}")
            self.status.showMessage("Error saving", 4000)
        finally:
            working.__exit__(None, None, None)
            if busy is not None and getattr(self, '_settle_job', None) is None:
                busy.hide()

    def _is_sketch(self):
        """📝 The picture is a new sketch's blank sheet (not a picture of yours)."""
        return bool(self.current_image) and os.path.basename(self.current_image).startswith("sketch_")

    def _layers_to_save(self):
        """The layers 'Each layer as its own PNG' saves: the shown ones with
        anything on them, bottom to top."""
        return [layer for layer in self.layers if layer.visible and layer.has_content()]

    def save_layers(self, k):
        """💾 menu: every shown layer as a PNG of its own, at *k* times, on
        transparent and the size of the whole sheet - so they lie on each other
        again in any program. Its opacity is in it; a blend mode (Multiply ...)
        is not, it needs what is under it - set it again there. The picture
        goes in too, as the bottom one (not a sketch's blank sheet). Into one
        folder in Downloads, numbered bottom to top."""
        import re
        self.commit_selection()
        parts = self._export_parts()
        rect = parts.get('both' if self.studio_mode else 'picture')
        layers = self._layers_to_save()
        if rect is None or not layers:
            self.status.showMessage("No layer with anything on it to save", 4000)
            return
        stem = os.path.splitext(os.path.basename(self.current_image))[0]
        folder = self._unique_download_path(f"{stem}_layers_{k}x", "")
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            print(f"save_layers: {e!r}")
            self.status.showMessage("Could not make the folder in Downloads", 4000)
            return
        busy = getattr(self, '_busy_line', None)
        size = f"{rect.width() * k} × {rect.height() * k}"
        with_picture = self.image_visible and not self._is_sketch()
        # (✛ the crosses, while they show: a PNG of their own on top)
        jobs = ((['picture'] if with_picture else []) + layers
                + (['crosses'] if self._crosses_exported() else []))
        working = self._working(f"\U0001F4BE Saving {len(jobs)} layers, {size} px")
        card = working.__enter__()

        def progress(fraction, what):
            if busy is not None:
                busy.show_progress(fraction)
                busy.repaint()
            card.set(fraction, what)
            self.status.showMessage(f"💾 Saving layers {size} — {what} {fraction * 100:.0f}%")
            self.status.repaint()

        shown = [layer.visible for layer in self.layers]
        written = 0
        try:
            for n, job in enumerate(jobs):
                share = (n / len(jobs), (n + 1) / len(jobs))
                if job == 'picture':
                    what, name = "picture", "picture"
                    for layer in self.layers:
                        layer.visible = False
                    try:
                        progress(share[0], what)
                        image = self._render_sheet_part(rect, k, paper=False, grey=False, sheet=False)
                    finally:
                        for layer, was in zip(self.layers, shown):
                            layer.visible = was
                elif job == 'crosses':
                    what, name = "cross grid", "cross_grid"
                    progress(share[0], what)
                    image = QImage(rect.width() * k, rect.height() * k, QImage.Format_ARGB32_Premultiplied)
                    image.fill(Qt.transparent)
                    self._export_crosses(image, rect, k)
                else:
                    what = name = job.name
                    for layer in self.layers:
                        layer.visible = layer is job
                    try:
                        progress(share[0], what)
                        image = self._render_sheet_part(rect, k, grey=False, picture=False, sheet=False)
                    finally:
                        for layer, was in zip(self.layers, shown):
                            layer.visible = was
                safe = re.sub(r'[^\w\- ]+', '_', name).strip() or "layer"
                path = os.path.join(folder, f"{n + (0 if with_picture else 1):02d}_{safe}.png")
                lo, hi = share
                if self._write_png_with_progress(
                        image, path, lambda f: progress(lo + (hi - lo) * (0.5 + 0.5 * f), what)):
                    written += 1
            self.status.showMessage(
                f"Saved {written} layers to Downloads\\{os.path.basename(folder)} ({size})", 8000)
        except Exception as e:
            print(f"Error saving layers: {e!r}")
            self.status.showMessage("Error saving the layers", 4000)
        finally:
            for layer, was in zip(self.layers, shown):
                layer.visible = was
            working.__exit__(None, None, None)
            if busy is not None and getattr(self, '_settle_job', None) is None:
                busy.hide()

    @staticmethod
    def _image_rgba(image):
        """A QImage as (h, w, 4) uint8: red, green, blue, alpha - the colour not multiplied
        by the alpha (what a file holds)."""
        import numpy as np
        if image.depth() == 64:
            # 16 bits a channel: (h, w, 4) uint16 the same way
            plain = image.convertToFormat(QImage.Format_RGBA64)
            w, h = plain.width(), plain.height()
            a = np.frombuffer(plain.constBits(), np.uint16, count=plain.sizeInBytes() // 2)
            return a.reshape(h, plain.bytesPerLine() // 2)[:, :w * 4].reshape(h, w, 4).copy()
        plain = image.convertToFormat(QImage.Format_RGBA8888)
        w, h = plain.width(), plain.height()
        a = np.frombuffer(plain.constBits(), np.uint8, count=plain.sizeInBytes())
        return a.reshape(h, plain.bytesPerLine())[:, :w * 4].reshape(h, w, 4).copy()

    def save_psd(self, k, size=None, path=None):
        """💾 menu: the painting as a Photoshop file with its layers apart - each with its
        name, opacity, blend mode and whether it shows - at *k* times (or *size* px exactly,
        the file's own). The picture (or a sketch's sheet) is the bottom layer; the whole
        painting is in it flattened too, for programs that do not read layers. Into
        Downloads (or *path*). The path when written."""
        from random_image_viewer import psd_export
        self.commit_selection()
        parts = self._export_parts()
        rect = parts.get('both' if self.studio_mode else 'picture')
        if rect is None:
            self.status.showMessage("Nothing to save", 3000)
            return None
        if self.__dict__.get('_flow') is not None:
            self._halo_settle_finish()      # (paint still running: saved where it is)
        painted = [layer for layer in self.layers if layer.has_content()]
        w = size.width() if size is not None else round(rect.width() * k)
        h = size.height() if size is not None else round(rect.height() * k)
        busy = getattr(self, '_busy_line', None)
        working = self._working(f"\U0001F4BE Saving a PSD, {len(painted) + 1} layers, {w} × {h} px")
        card = working.__enter__()

        def progress(fraction, what):
            if busy is not None:
                busy.show_progress(fraction)
                busy.repaint()
            card.set(fraction, what)
            self.status.showMessage(f"💾 Saving PSD {w} × {h} — {what} {fraction * 100:.0f}%")
            self.status.repaint()

        was = [(layer.visible, layer.opacity, layer.blend) for layer in self.layers]
        steps = len(painted) + 3
        out = []
        try:
            # the whole painting, as it shows: what a program without layers opens
            progress(0.02, "the whole picture")
            # (16 bits a channel with the layers' setting: the file as deep)
            deep = self._export_deep = bool(self.deep_layers) and not self._crosses_exported()
            self._export_weave_over = True
            try:
                whole = self._render_sheet_part(rect, k, size=size)
            finally:
                self._export_weave_over = False
            self._export_weave(whole, rect, k)
            flat = QImage(whole.size(), QImage.Format_RGBX64 if deep else QImage.Format_RGB32)
            flat.fill(Qt.white)
            painter = QPainter(flat)
            painter.drawImage(0, 0, whole)
            painter.end()
            composite = self._image_rgba(flat)[..., :3]
            del whole, flat
            # the bottom layer: the picture, or the sketch's sheet (◧ Studio: both)
            progress(1 / steps, "the picture")
            for layer in self.layers:
                layer.visible = False
            under = self._render_sheet_part(rect, k, size=size)
            self._export_weave(under, rect, k)
            name = ("Canvas and picture" if self.studio_mode else "Canvas" if self._is_sketch() else "Picture")
            out.append({'name': name, 'rgba': self._image_rgba(under)})
            del under
            # each layer by itself, whole: its opacity and blend go into the file as numbers
            for n, layer in enumerate(painted):
                progress((n + 2) / steps, layer.name)
                for other in self.layers:
                    other.visible = other is layer
                layer.opacity, layer.blend = 100, 'Normal'
                try:
                    image = self._render_sheet_part(rect, k, grey=False, picture=False, sheet=False, size=size)
                finally:
                    _v, layer.opacity, layer.blend = was[self.layers.index(layer)]
                shown, opacity, blend = was[self.layers.index(layer)]
                out.append({'name': layer.name, 'rgba': self._image_rgba(image), 'opacity': opacity,
                            'blend': blend, 'visible': bool(shown)})
                del image
            for layer, (shown, opacity, blend) in zip(self.layers, was):
                layer.visible, layer.opacity, layer.blend = shown, opacity, blend
            if psd_export.size_of(w, h, out) > psd_export.MAX_BYTES:
                self.status.showMessage("Too big for a PSD (2 GB) - save it smaller", 6000)
                return None
            if path is None:
                stem = os.path.splitext(os.path.basename(self.current_image))[0]
                times = f"{w}x{h}" if size is not None else f"{k:g}x"
                path = self._unique_download_path(f"{stem}_layers_{times}", ".psd")
            lo = (len(painted) + 2) / steps
            psd_export.write_psd(path, w, h, composite, out, icc=colour_profile.srgb_icc(),
                                 progress=lambda f: progress(lo + (1 - lo) * f, "writing"))
            self.status.showMessage(
                f"Saved {os.path.basename(path)} - {len(out)} layers, {w} × {h} "
                f"({os.path.getsize(path) / 1e6:.0f} MB)", 8000)
            return path
        except Exception as e:
            print(f"Error saving PSD: {e!r}")
            self.status.showMessage(f"PSD not saved: {e}", 6000)
            return None
        finally:
            self._export_deep = False
            for layer, (shown, opacity, blend) in zip(self.layers, was):
                layer.visible, layer.opacity, layer.blend = shown, opacity, blend
            working.__exit__(None, None, None)
            if busy is not None and getattr(self, '_settle_job', None) is None:
                busy.hide()

    def _write_png_with_progress(self, image, path, report):
        """Write *image* as PNG, encoded on a worker thread (OpenCV lets go of
        Python meanwhile), so the save line keeps moving - an 8000 px PNG
        takes seconds. *report*(0..1): an estimate, as the encoder says
        nothing. Falls back to Qt's writer. True when written."""
        try:
            import threading
            import cv2
            import numpy as np
            if image.format() in (QImage.Format_RGBA64_Premultiplied, QImage.Format_RGBA64):
                # 16 bits a channel: a 16-bit PNG (its words R G B A - the encoder wants B G R A)
                plain = image.convertToFormat(QImage.Format_RGBA64)  # not premultiplied
                w, h = plain.width(), plain.height()
                rgba = np.frombuffer(plain.constBits(), np.uint16, count=plain.bytesPerLine() * h // 2).reshape(
                    h, plain.bytesPerLine() // 2)[:, :w * 4].reshape(h, w, 4)
                bgra = np.ascontiguousarray(rgba[..., [2, 1, 0, 3]])
            else:
                plain = image.convertToFormat(QImage.Format_ARGB32)      # not premultiplied
                w, h = plain.width(), plain.height()
                bgra = np.frombuffer(plain.constBits(), np.uint8).reshape(h, plain.bytesPerLine())
                bgra = bgra[:, :w * 4].reshape(h, w, 4)
            result = {}

            def encode():
                try:
                    result['ok'], result['data'] = cv2.imencode(
                        '.png', bgra, [cv2.IMWRITE_PNG_COMPRESSION, 3])
                except Exception as e:      # reported below, Qt writes it instead
                    result['error'] = e

            worker = threading.Thread(target=encode, daemon=True)
            started = time.monotonic()
            # A rough guess of the time it takes, for the line to move evenly.
            expected = max(0.3, w * h / 25_000_000)
            worker.start()
            while worker.is_alive():
                worker.join(0.05)
                t = (time.monotonic() - started) / expected
                report(min(0.95, t / (1 + t) * 1.6))
            if result.get('ok'):
                with open(path, 'wb') as f:
                    f.write(colour_profile.png_with_srgb(result['data'].tobytes()))     # (it says it is sRGB)
                report(1.0)
                return True
        except Exception as e:
            print(f"PNG via OpenCV failed, Qt writes it: {e!r}")
        return colour_profile.tagged(image).save(path, 'PNG')

    def show_save_menu(self, at=None):
        """💾's menu: the view as shown, or a part of the sheet at 1x / 2x / 4x."""
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        menu.addAction("💾 View as shown (effects included)", self.save_current_view)
        parts = self._export_parts()
        if self.studio_mode:
            # (the picture alone is the file it came from: the painting on
            # its canvas instead - the transparent one is below)
            first = ('canvas', "🎨 Painting on its canvas")
        elif self._is_sketch():
            first = ('picture', "📝 Sketch")
        else:
            first = ('picture', "🖼 Picture with its drawing")
        # the file's own size: a sketch of a chosen size, a picture held smaller than its file
        real, kf = self._file_size(), self._file_scale()
        rect = parts.get(first[0])
        if (real is not None and rect is not None and kf > 1.01
                and all(abs(kf - n) > 0.004 for n in (1, 2, 4)) and self._export_fits(rect, kf)):
            menu.addSeparator()
            menu.addAction(f"{first[1]} — its own size  ({real.width()} × {real.height()})",
                           lambda p=first[0], s=kf, z=real: self.save_sheet_part(p, s, size=z))
        labels = (first, ('painting', "🎨 Painting only, transparent"),
                  ('both', "◧ Both side by side"))
        if not self.studio_mode:
            # 🧴 the painting on the real paint canvas: its sheet colour and weave, the picture left out
            labels = (first, ('canvas', "🧴 Painting on the real paint canvas (sheet colour + texture)"),
                      ('painting', "🎨 Painting only, transparent"))
        for part, label in labels:
            rect = parts.get(part)
            if rect is None:
                continue
            menu.addSeparator()
            for k in (1, 2, 4):
                act = menu.addAction(f"{label} — {k}×  ({rect.width() * k} × {rect.height() * k})",
                                     lambda p=part, s=k: self.save_sheet_part(p, s))
                act.setEnabled(self._export_fits(rect, k))
        # 📚 each layer a PNG of its own (into one folder)
        rect = parts.get('both' if self.studio_mode else 'picture')
        if rect is not None:
            layers = self._layers_to_save()
            menu.addSeparator()
            for k in (1, 2, 4):
                act = menu.addAction(
                    f"📚 Each layer as its own PNG ({len(layers)}) — {k}×  "
                    f"({rect.width() * k} × {rect.height() * k})",
                    lambda s=k: self.save_layers(s))
                act.setEnabled(bool(layers) and self._export_fits(rect, k))
                act.setToolTip("Every shown layer on transparent, the size of the whole sheet, "
                               "numbered bottom to top in a folder in Downloads - they lie on "
                               "each other again in any program")
        # 🗂 one Photoshop file with the layers apart (names, opacity, blend mode)
        from random_image_viewer import psd_export
        if rect is not None:
            menu.addSeparator()
            tip = ("One file other paint programs open with the layers apart: Photoshop, Krita, Clip Studio, "
                   "Procreate, Affinity ... Each layer keeps its name, opacity, blend mode and whether it shows; "
                   "the picture is the bottom layer")
            sizes = [(k, None) for k in (1, 2, 4)]
            if real is not None and kf > 1.01 and all(abs(kf - n) > 0.004 for n in (1, 2, 4)):
                sizes.insert(0, (kf, real if not self.studio_mode else None))
            for k, exact in sizes:
                pw = exact.width() if exact is not None else round(rect.width() * k)
                ph = exact.height() if exact is not None else round(rect.height() * k)
                label = "its own size" if exact is not None else f"{k:g}×"
                act = menu.addAction(f"🗂 PSD with layers — {label}  ({pw} × {ph})",
                                     lambda s=k, z=exact: self.save_psd(s, size=z))
                act.setToolTip(tip)
                act.setEnabled(self._export_fits(rect, k) and max(pw, ph) <= psd_export.MAX_SIDE)
        if len(parts):
            menu.addSeparator()
            deep = menu.addAction("16 bits a channel: the painting, and the PNG / PSD saved from it")
            deep.setCheckable(True)
            deep.setChecked(bool(self.deep_layers))
            deep.setToolTip("The layers and the strokes hold 65536 levels a channel, not 256: thin coats, soft "
                            "strokes, blends and gradients keep their fine steps, and a part saved as PNG or a PSD "
                            "with layers is a 16-bit file. Twice the memory for the layers. The view on screen, "
                            "\"View as shown\" and the effects stay 8 bits")
            deep.triggered.connect(lambda on: self.set_deep_layers(on))
            note = menu.addAction("Parts are laid again at that size, upright, without effects")
            note.setEnabled(False)
        if self._crosses_exported():
            note = menu.addAction("✛ The crosses are saved too - switch ✛ off to save without them")
            note.setEnabled(False)
        btn = getattr(self, 'save_btn', None)
        menu.exec(at if at is not None else btn.mapToGlobal(btn.rect().bottomLeft()))

    def _save_clicked(self):
        """💾: the menu (what, what size, each layer) - in ◧ Studio, a sketch
        or a picture alike; with nothing open, the view."""
        if self.current_image and self._export_parts():
            self.show_save_menu()
        else:
            self.save_current_view()

    def save_current_view(self):
        """Save the currently displayed view to a file, including LUT/enhancements and visible lines."""
        # Create the final pixmap representing current view
        try:
            # If there is a currently displayed pixmap, use it (includes LUT/enhancements and possibly lines)
            if self.image_label and self._view_pixmap() and not self.image_label.pixmap().isNull():
                final_pixmap = self.image_label.pixmap().copy()
            else:
                # Fallback: render current image as display_image would
                if not self.current_image:
                    self.status.showMessage("No image loaded to save")
                    return
                # Force a full render into pixmap
                self.display_image(self.current_image)
                if not self.image_label.pixmap() or self.image_label.pixmap().isNull():
                    self.status.showMessage("Failed to render image for saving")
                    return
                final_pixmap = self.image_label.pixmap().copy()

            if self.__dict__.get('canvas_clear') and self.current_image:
                clear = self._view_see_through()    # ▦ transparent where the background shows
                if clear is not None:
                    final_pixmap = QPixmap.fromImage(clear)
            final_pixmap = self._view_with_crosses(final_pixmap)    # ✛ while they show
            # Auto-save to the Downloads folder with a unique name (no dialog)
            if self.current_image:
                base = os.path.splitext(os.path.basename(self.current_image))[0]
            else:
                base = "view"
            file_path = self._unique_download_path(base, ".png")
            file_name = os.path.basename(file_path)

            # Save as PNG - preserves pixel data including lines and transparency
            saved = colour_profile.tagged(final_pixmap.toImage()).save(file_path, 'PNG')
            if saved:
                self.status.showMessage(f"Saved to Downloads: {file_name}")
            else:
                self.status.showMessage("Failed to save image")

        except Exception as e:
            print(f"Error saving current view: {e}")
            self.status.showMessage("Error saving current view")
