"""Undo, redo, clear.

A part of the main window (RandomImageViewer inherits UndoMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
from PySide6.QtCore import QTimer
from random_image_viewer.drawing.layers import Layer
from random_image_viewer.drawing import transform as mark_transform


class UndoMixin:
    def has_marks(self):
        """True when the annotation layer holds anything to paint.

        The old inline ``drawn_lines or drawn_horizontal_lines or ...`` test was
        repeated in 25 places, so every new mark type had to be added to all of
        them or it would simply never be drawn. One test now, like _paint_marks.
        """
        return (bool(self.current_fill) or any(layer.has_content() for layer in self.layers)
                or self._under_sheet_layer() is not None)

    def has_unsaved_drawing(self):
        """True when the annotation layer holds marks that are not saved."""
        return bool(self.current_stroke or self.current_fill) or any(
            layer.has_marks() for layer in self.layers)

    def wheel_should_zoom(self):
        """True when a plain wheel scroll must zoom instead of changing image.

        Moving to another image wipes the annotation layer, and there is no
        undo for that, so while marks are on screen - or a stroke or fill is
        being drawn - the wheel zooms and image navigation stays on the
        explicit controls. Merely having a drawing tool armed is not enough:
        with nothing drawn there is nothing to lose, and blocking the wheel
        then only broke browsing (New Canvas arms the pencil, and it stayed
        armed after returning to ordinary images). Turning the tools off does
        not free it either: an hour of painting was lost to one scroll that
        way. In ◧ Studio the wheel always zooms - it is for painting.
        The middle button (next image) follows the same rule.
        """
        if self.current_stroke or self.current_fill:
            return True
        return bool(self.studio_mode) or self.has_unsaved_drawing()

    def note_wheel_nav_blocked(self):
        """Explain, once per drawing, why the wheel did not change image."""
        if getattr(self, '_wheel_nav_hint_shown', False):
            return
        self._wheel_nav_hint_shown = True
        # The zoom path writes its own "Zoom: N%" status later in this same
        # event and again on a 100 ms debounce, so the hint has to land after
        # both or it is overwritten before it can be read.
        QTimer.singleShot(150, lambda: self.status.showMessage(
            "Wheel zooms while something is drawn (and in \u25e7 Studio) \u2014 "
            "\u2190 \u2192 change image - the drawing is kept and comes back with its picture",
            5000))

    def clear_lines(self, keep=True):
        """The drawing off the screen - when another picture (or page) comes.

        *keep*: a picture's painting is not thrown away when going to the
        next one - its layers are kept, as they are (undo, redo, ◧ Studio
        canvas and all), and come back with the picture (see
        _give_back_painting). An hour of painting went to one press of →
        and ← did not bring it back. 🗑 (keep=False) really clears."""
        self._wheel_nav_hint_shown = False
        self.cancel_fill()
        if keep:
            self._study_leaving()       # ◧⏱ a study session keeps the study first
        self._drop_selection()          # its marks go with the rest
        self._mask_new_picture()        # 🎭 colours picked on the last one mean nothing here
        self._transform_undo = {}
        if not keep:
            self.__dict__.get('_kept_paintings', {}).pop(self.current_image, None)
        elif self._keep_painting():
            # (the picture left is not drawn again without it: the next
            # one is shown right after, and drawing this one would give
            # its painting straight back)
            self.current_erase_stroke = None
            self.is_erasing = False
            self.current_line_start = None
            self.current_stroke = None
            self.is_drawing = False
            if hasattr(self, '_lut_process_cache'):
                self._lut_process_cache.clear()
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            return
        # Every layer's marks; the layers themselves stay for the next picture.
        for layer in self.layers:
            layer.clear()
        # The sketch's canvas under the picture goes with it, and a picture
        # the sketch hid comes back.
        self.under_canvas = None
        if getattr(self, '_sketch_hid_picture', False):
            self._sketch_hid_picture = False
            self.image_visible = True
            btn = getattr(self, 'toggle_image_btn', None)
            if btn is not None:
                btn.blockSignals(True); btn.setChecked(True); btn.blockSignals(False)
        self._refresh_layer_window()
        self.current_erase_stroke = None
        self.is_erasing = False
        self.current_line_start = None
        self.current_stroke = None  # NEW: Clear current stroke
        self.is_drawing = False  # NEW: Reset drawing state
        # Clear LUT cache since lines changed
        if hasattr(self, '_lut_process_cache'):
            self._lut_process_cache.clear()
        # Clear enhancement cache to force full redraw
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        # (a picture whose painting was just put aside is not drawn again:
        # that would give it straight back - navigation clears twice)
        if self.current_image and self.current_image not in self.__dict__.get('_kept_paintings', {}):
            # Force full display_image to ensure changes are visible
            self.display_image(self.current_image)

    def _keep_painting(self):
        """Going to another picture: the painting on this one put aside -
        its layers whole, fresh empty ones (same names, blend, opacity ...)
        in their place for the next. True when there was one to keep.
        Not for PDF / book / comic pages (one path, many pages)."""
        path = self.current_image
        if (not path or any(getattr(self, a, None) for a in ('_pdf_doc', '_epub_doc', '_cbr_doc'))
                or not any(layer.has_content() for layer in self.layers)):
            return False
        base = self.pixmap_cache.get(path)
        kept = self.__dict__.setdefault('_kept_paintings', {})
        kept[path] = {
            'layers': self.layers,
            'active': self.layers.index(self.active_layer),
            'layer_count': self._layer_count,
            'under': self.under_canvas, 'under_visible': self.under_canvas_visible,
            'hid_picture': bool(getattr(self, '_sketch_hid_picture', False)),
            'studio': bool(self.studio_mode),
            'dx': self._studio_offset(base) if base is not None and not base.isNull() else 0,
        }
        fresh = []
        for layer in self.layers:
            new = Layer(layer.name)
            new.tag, new.visible, new.opacity = layer.tag, layer.visible, layer.opacity
            new.blend, new.effects, new.impasto = layer.blend, layer.effects, layer.impasto
            new.locked = getattr(layer, 'locked', False)
            fresh.append(new)
        self.layers = fresh
        self._bind_layer(fresh[kept[path]['active']])
        # the canvas under the picture stays with its painting; a picture
        # the sketch hid comes back
        self.under_canvas = None
        if getattr(self, '_sketch_hid_picture', False):
            self._sketch_hid_picture = False
            self.image_visible = True
            btn = getattr(self, 'toggle_image_btn', None)
            if btn is not None:
                btn.blockSignals(True); btn.setChecked(True); btn.blockSignals(False)
        self._refresh_layer_window()
        return True

    def _give_back_painting(self, path):
        """Back on a picture whose painting was put aside: it is on again,
        as it was left (see _keep_painting)."""
        kept = self.__dict__.get('_kept_paintings', {}).pop(path, None)
        if kept is None:
            return False
        self.layers = kept['layers']
        self._layer_count = max(self._layer_count, kept['layer_count'])
        self._bind_layer(self.layers[max(0, min(kept['active'], len(self.layers) - 1))])
        self.under_canvas = kept['under']
        self.under_canvas_visible = kept['under_visible']
        if kept['hid_picture'] and self.image_visible:
            self._sketch_hid_picture = True
            self.image_visible = False
            btn = getattr(self, 'toggle_image_btn', None)
            if btn is not None:
                btn.blockSignals(True); btn.setChecked(False); btn.blockSignals(False)
        # left in ◧ Studio and back without it (or the other way): the marks
        # move with the picture on the sheet, as switching Studio moves them
        if kept['studio'] != bool(self.studio_mode) and kept['dx']:
            self._shift_marks(kept['dx'] if self.studio_mode else -kept['dx'])
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        self._invalidate_line_caches()
        self._refresh_layer_window()
        QTimer.singleShot(0, lambda: self.status.showMessage(
            "✎ Your painting on this picture is back (kept when you went to another)", 5000))
        return True

    def undo_last_line(self):
        """Remove the most recently added annotation in chronological order."""
        if self.__dict__.get('_flow') is not None:
            self._halo_settle_finish()      # 🌊 (paint still flowing: baked first, then undone whole)
        # Cancel a half-drawn free line first (no stack entry for an uncommitted line).
        if self.current_line_start is not None:
            self.current_line_start = None
            self._clear_line_preview()
            self._update_cursor_and_status()
            self.status.showMessage("Cancelled free line")
            return

        # A polygon being placed: take back its last corner first.
        if self.undo_polygon_corner():
            return

        if not self._undo_stack:
            self.status.showMessage(
                f"Nothing to undo on {self.active_layer.name}" if len(self.layers) > 1
                else "No lines to remove")
            return

        if getattr(self, '_sel', None) is not None:
            # ⬚ A transform under way: Ctrl+Z puts the marks back as they were.
            self.cancel_selection()
            self.status.showMessage("Transform cancelled")
            return

        layer = self.active_layer
        action = self._undo_stack.pop()
        if action == 'merge':
            if not self._unmerge(layer):
                self.status.showMessage("Nothing to undo on this layer")
            return
        taken = None                        # what ↷ Redo puts back
        if action == 'transform':
            # ⬚ The marks go back to where (and how big, how turned) they were.
            kept = (self._transform_undo or {}).get(id(layer))
            if kept:
                before = kept.pop()
                after = mark_transform.snapshot([(k, m) for k, m, _s in before])
                mark_transform.restore(before)
                taken = (before, after)
            layer.raster = None
        else:
            field = self._UNDO_FIELDS.get(action)
            marks = layer.marks.get(field) if field else None
            if marks:
                taken = marks.pop()
        redo = self._redo_list(layer)
        if taken is not None:
            # Valid while the layer's history stays this long: anything new
            # drawn after the undo makes it longer, and the redo goes.
            redo.append((action, taken, len(self._undo_stack)))

        self._after_undo_redo()
        self.status.showMessage("↶ Undone" + (" - ↷ Redo (Ctrl+Y) puts it back" if redo else ""))

    def _redo_list(self, layer):
        """*layer*'s ↷ redo steps: (action, what undo took, the history length
        then). Gone once something new is drawn on it (see redo_last_line)."""
        redo = layer.__dict__.get('_redo')
        if redo is None:
            redo = layer._redo = []
        return redo

    def _after_undo_redo(self):
        # (the picture through its effects is NOT thrown away: it holds the picture
        # before any mark goes on - its key has no paint in it - and making it again
        # was an effects pass on the CPU at every undo and redo: 160 ms with edges on)
        self.scaled_cache.clear()
        if self.current_image:
            self.display_image(self.current_image)

    def redo_last_line(self):
        """↷ Put back the last thing ↶ Undo took from the active layer - as
        long as nothing new was drawn there since (that starts a new history,
        as in any paint program)."""
        if self.current_line_start is not None or self._placing_polygon() or self.__dict__.get('_sel'):
            return                          # a line / polygon / transform under way
        layer = self.active_layer
        redo = self._redo_list(layer)
        if redo and redo[-1][2] != len(self._undo_stack):
            redo.clear()                    # drawn on since: those steps are gone
        if not redo:
            self.status.showMessage(
                f"Nothing to redo on {layer.name}" if len(self.layers) > 1 else "Nothing to redo")
            return
        action, taken, _n = redo.pop()
        if action == 'transform':
            before, after = taken
            mark_transform.restore(after)
            if self._transform_undo is None:
                self._transform_undo = {}
            self._transform_undo.setdefault(id(layer), []).append(before)
            layer.raster = None
        else:
            layer.marks[self._UNDO_FIELDS[action]].append(taken)
        self._undo_stack.append(action)
        self._after_undo_redo()
        self.status.showMessage("↷ Redone" + (f" - {len(redo)} more" if redo else ""))
