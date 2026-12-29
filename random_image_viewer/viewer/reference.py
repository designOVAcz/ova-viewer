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
"""
import os

from PySide6.QtCore import QPoint, QSize, QTimer
from PySide6.QtGui import QColor

from random_image_viewer.image_utils import is_animated_image, is_video_file


class ReferenceMixin:
    # -- the panel ----------------------------------------------------------

    def _reference_window(self):
        win = self.__dict__.get('_reference')
        if win is None:
            from random_image_viewer.widgets.reference_window import ReferenceWindow
            win = self._reference = ReferenceWindow(self)
            win.picked.connect(self._reference_picked)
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
            self.reference_show()
        else:
            win.close()

    def reference_show(self, path=None):
        """The panel up, showing *path* - or the picture it showed last; with
        none yet, the picture open now when it is one to paint from (not a
        sketch's own sheet). True when it is up."""
        win = self._reference_window()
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
        if not win.isVisible():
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
        if not win.view.has_image():
            self.status.showMessage("Reference panel: Open\u2026 a picture, or drop one on it", 5000)
        return True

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
