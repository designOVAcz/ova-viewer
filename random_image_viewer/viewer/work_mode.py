"""Look | Paint: one switch at the bottom, two states of the same window.

The window shows a viewer's tools and a paint program's at once. "Look" puts the paint
tools away (the PAINT and DRAW panels, the Brush, Layers, colour and paint windows), lays
the brush and every drawing tool down, and takes off the guides whose switches went with
the DRAW panel (the grids and their palette, the crosshair, the cross and dot grids) - they
could not be turned off there otherwise; "Paint" puts away what browses a folder (order, file types, the
grid, the slideshow and its clock) and keeps the picture itself, with ← → to change it.
With neither chosen everything shows, as before - and that is how the app starts until
one is picked. What a state puts away comes back when it is left.

A part of the main window (RandomImageViewer inherits WorkModeMixin)."""

LOOK, PAINT, ALL = 'look', 'paint', 'all'

# FILE / NAV's tools for going through a folder (not ← → themselves: the reference)
BROWSE = ('add_mode_btn', 'delete_file_btn', 'sort_order_button', 'type_filter_btn', 'grid_view_btn',
          'timer_button', 'timer_spin_box', 'timer_unit_btn', 'circle_timer', 'autoplay_next_btn', 'loop_btn')
PAINT_PANELS = ('PAINT', 'DRAW')
# DRAW's tools: laid down in Look (their buttons are not there to do it)
DRAW_TOOLS = ('line_tool_btn', 'hline_tool_btn', 'free_line_tool_btn', 'polyline_btn',
              'lasso_fill_btn', 'polygon_fill_btn', 'rect_fill_btn', 'frame_fill_btn',
              'ellipse_fill_btn', 'triangle_fill_btn', 'gradient_fill_btn',
              'eraser_tool_btn', 'select_tool_btn', 'mask_tool_btn')


class WorkModeMixin:
    def work_mode(self):
        return self.__dict__.get('_work_mode', ALL)

    def _work_mode_hides(self):
        """The tool panels the state keeps away (▣ does not bring them back)."""
        return PAINT_PANELS if self.work_mode() == LOOK else ()

    def _restore_work_mode(self):
        """At a start: the state the app was left in."""
        try:
            mode = self._settings.value("work_mode", ALL, type=str)
        except Exception:
            mode = ALL
        if mode in (LOOK, PAINT):
            self.set_work_mode(mode, save=False)

    def set_work_mode(self, mode, save=True):
        mode = mode if mode in (LOOK, PAINT) else ALL
        old = self.work_mode()
        self._work_mode = mode
        for name, which in (('look_mode_btn', LOOK), ('paint_mode_btn', PAINT)):
            btn = self.__dict__.get(name)
            if btn is not None and btn.isChecked() != (mode == which):
                btn.blockSignals(True); btn.setChecked(mode == which); btn.blockSignals(False)
        if mode == old:
            return
        if save:
            self._settings.setValue("work_mode", mode)
        if old == PAINT:
            self._browse_tools(True)
        if mode == PAINT:
            self._browse_tools(False)
        if mode == LOOK:
            self._paint_windows_away()
            self._guides_away()
        panels = getattr(self, '_panel_by_key', {}) or {}
        shown = not getattr(self, '_panels_hidden', False) and self._ui_chrome_visible()
        for key in PAINT_PANELS:
            panel = panels.get(key)
            if panel is None:
                continue
            want = shown and self._panel_wanted(panel)
            if panel.isVisible() != want:
                panel.setVisible(want)
                if want:
                    panel.raise_()
                    panel.clamp_into_parent()
        if old == LOOK:
            self._paint_windows_back()
            self._guides_back()
        if LOOK in (old, mode):
            self._real_paint_look_changed()
        self.status.showMessage(
            {LOOK: "Look: the paint tools, the guides and the canvas texture are put away - "
                   "click Look again for everything",
             PAINT: "Paint: the folder and slideshow tools are put away (← → still change the picture) - "
                    "click Paint again for everything",
             ALL: "Every tool is shown"}[mode], 5000)

    def _work_mode_clicked(self, which, on):
        self.set_work_mode(which if on else ALL)

    def _browse_tools(self, show):
        """Paint: FILE / NAV without its folder and slideshow tools (the ones showing are
        hidden, and just those come back)."""
        panel = (getattr(self, '_panel_by_key', {}) or {}).get('FILE / NAV')
        if show:
            hidden, width = self.__dict__.pop('_browse_hidden', ((), None))
            for w in hidden:
                w.show()
        else:
            hidden = [w for w in (getattr(self, a, None) for a in BROWSE)
                      if w is not None and not w.isHidden()]
            for w in hidden:
                w.hide()
            width = getattr(panel, '_content_width', None)
            self._browse_hidden = (hidden, width)
        if panel is None:
            return
        try:
            if show:
                if width:
                    panel._apply_content_width(width)
            else:
                natural = panel._flow.natural_row_width()
                if width and natural < width:
                    panel._apply_content_width(natural)     # (no empty half of a panel)
            panel.relayout()
            panel.clamp_into_parent()
        except Exception as e:
            print(f"work mode: FILE / NAV not laid again: {e!r}")

    def _paint_windows_away(self):
        """Look: the brush laid down, the paint windows closed (remembered, to come back)."""
        was = []
        draw = getattr(self, 'free_draw_tool_btn', None)
        if draw is not None and draw.isChecked():
            draw.setChecked(False)
        for name in ('brush_texture_btn', 'layers_btn'):
            btn = getattr(self, name, None)
            if btn is not None and btn.isChecked():
                was.append(name)
                btn.setChecked(False)
        popup = getattr(self, '_color_popup', None)
        if popup is not None and popup.isVisible():
            was.append('colour')
            popup.hide()
        rp = self.__dict__.get('_real_paint_window')
        if rp is not None and rp.isVisible():
            was.append('real')
            self.toggle_real_paint_panel(False)
        mp = self.__dict__.get('_mixing_palette')
        if mp is not None and mp.isVisible():
            was.append('mix')
            self.toggle_mixing_palette(False)
        self._look_put_away = was

    def _guides_away(self):
        """Look: what the DRAW panel switches is off with it - the drawing tools laid
        down, the guides taken off the picture. The guides are remembered (in the
        settings too: the app may be closed in Look) and come back when Look is left."""
        for name in DRAW_TOOLS:
            btn = getattr(self, name, None)
            if btn is not None and btn.isChecked():
                btn.setChecked(False)
        was = []
        try:
            if self._grids_on():
                was.append('grids')
                self.set_comp_grids_shown(False)
                self._sync_grid_button()
            if getattr(self, 'crosshair_overlay', False):
                was.append('crosshair')
                self.toggle_crosshair_overlay(False)
            if getattr(self, '_cross_grid', False):
                was.append('cross')
                self.set_cross_grid(on=False)
            if getattr(self, '_dot_grid', False):
                was.append('dots')
                self.set_dot_grid(on=False)
        except Exception as e:
            print(f"work mode: the guides not all taken off: {e!r}")
        if was:         # (none on: what an earlier Look put away stays remembered)
            self._settings.setValue("look_guides_away", ",".join(was))

    def _guides_back(self):
        try:
            was = str(self._settings.value("look_guides_away", "") or "").split(",")
            self._settings.remove("look_guides_away")
            if 'grids' in was and not self._grids_on():
                self._comp_grids_shown = True       # (the grids, not their palette)
                self._comp_grids_changed()
                self._sync_grid_button()
                self._refresh_grid_view()
            if 'crosshair' in was:
                self.toggle_crosshair_overlay(True)
            if 'cross' in was:
                self.set_cross_grid(on=True)
            if 'dots' in was:
                self.set_dot_grid(on=True)
        except Exception as e:
            print(f"work mode: the guides not all brought back: {e!r}")

    def _real_paint_look_changed(self):
        """Look taken or left: real paint's surface - the canvas weave over the view, thin
        paint broken up on its threads, the wet view - is off in Look (canvas_weave and
        show_wet_paint answer for it), so pictures are gone through without it laid over
        each one. Nothing is changed in the settings: here the view is only drawn again."""
        if not (self.canvas_weave_set or self.show_wet_paint_set):
            return
        try:
            timer = self.__dict__.get('_wet_view_timer')
            if timer is not None:
                timer.start() if self.show_wet_paint else timer.stop()
            redraw = self.__dict__.get('_layer_redraw_timer')
            if redraw is not None and self.canvas_weave_set:
                redraw.start()              # (the layers: with or without their tooth)
            self.image_label.update()
            gpu = self.__dict__.get('_gpu_canvas')
            if gpu is not None and gpu.active:
                gpu._full = True
                gpu.update()
            if self.work_mode() != LOOK:
                self._sync_real_paint()
        except Exception as e:
            print(f"work mode: real paint's surface not drawn again: {e!r}")

    def _paint_windows_back(self):
        for name in self.__dict__.pop('_look_put_away', None) or ():
            if name in ('brush_texture_btn', 'layers_btn'):
                btn = getattr(self, name, None)
                if btn is not None and not btn.isChecked():
                    btn.setChecked(True)
            elif name == 'colour':
                self._show_color_box_for_painting(always=True)
            elif name == 'real':
                self.toggle_real_paint_panel(True)
            elif name == 'mix':
                self.toggle_mixing_palette(True)
