"""The floating tool panels and the mode pill: built, placed, shown, their layout kept.

A part of the main window (RandomImageViewer inherits PanelsMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import json
import time

from PySide6.QtWidgets import QMenu
from PySide6.QtCore import QRect
from random_image_viewer.widgets.floating_panel import FloatingPanel, ModePill
from random_image_viewer import look, log_capture
from random_image_viewer.widgets.log_window import LogWindow


class PanelsMixin:
    def _build_floating_panels(self):
        """Replace the top toolbars with HeavyPaint-style floating panels.

        Existing tool widgets (already created and wired to their slots) are
        reparented into four draggable, semi-transparent panels overlaid on the
        image canvas. The original toolbars are hidden but kept alive because
        other code references ``self.main_toolbar``.
        """
        self._using_floating_panels = True

        # PDF / video context controls stay on a thin toolbar shown on demand.
        # Detach them from the main toolbar so hiding it does not hide them.
        # (They are re-shown via their own show()/hide() call sites.)

        # Group tool widgets into panels by attribute name. Only widgets that
        # exist are added, so this is resilient to future changes.
        groups = [
            ("FILE / NAV", [
                'open_btn', 'add_mode_btn', 'new_canvas_btn', 'studio_btn', 'reference_btn', 'delete_file_btn', 'save_btn', 'crop_btn',
                'prev_btn', 'next_btn', 'sort_order_button', 'type_filter_btn',
                'grid_view_btn', 'timer_button', 'timer_spin_box', 'timer_unit_btn', 'circle_timer', 'autoplay_next_btn',
                'loop_btn',
            ]),
            # Everything for drawing lives in this one panel, one row per job,
            # top to bottom in the order you reach for it: make a mark, fill a
            # shape, pick its colour, set how it looks, fix it, then the view
            # helpers. Each size control sits by its tool (brush size by the
            # brush, eraser size by the eraser). Colour used to be a separate
            # LINE / COLOR panel, a trip away from the brush every time.
            # 🖌 PAINT: the main tools, a small panel of their own - the brush
            # (its tip; opens the Brush panel), ⟷ size, 🎲 jitter, 💉 colour
            # snap - all round, one size
            ("PAINT", [
                'free_draw_tool_btn', 'brush_mode_btn', 'brush_blend_btn', 'brush_size_widget',
                'color_snap_btn', 'paint_color_btn',
            ]),
            ("DRAW", [
                'line_tool_btn', 'hline_tool_btn', 'free_line_tool_btn', 'polyline_btn',
                '__sep__',
                'lasso_fill_btn', 'polygon_fill_btn',
                'rect_fill_btn', 'frame_fill_btn', 'ellipse_fill_btn', 'triangle_fill_btn',
                'gradient_fill_btn',
                '__sep__',
                'line_color_btn', '__quick_colors__',
                'palette_extract_btn', 'palette_clear_btn',
                '__sep__',
                'line_opacity_widget', 'antialiasing_btn', 'pen_pressure_btn',
                '__sep__',
                # ⌫ is the brush in 🧽 Erase mode (its size is the brush size),
                # so the old eraser's own size box is not placed.
                'eraser_tool_btn', 'select_tool_btn', 'mask_tool_btn', 'real_paint_btn',
                'undo_line_btn', 'redo_line_btn', 'clear_lines_btn',
                '__sep__',
                'crosshair_tool_btn', 'grid_tool_btn', 'cross_grid_btn',
                # The picture is shown / hidden by its own row in 📚 Layers now,
                # so its toolbar button (toggle_image_btn) is not placed.
                'toggle_lines_btn', 'layers_btn', 'snapshot_layer_btn',
            ]),
            ("EFFECTS", [
                'grayscale_toggle_btn', 'contrast_toggle_btn', 'gamma_toggle_btn',
                'lut_toggle_btn', 'value_filter_btn',
                'color_groups_btn', 'object_groups_btn',
                'edge_detection_btn', 'form_lines_btn', 'iris_btn', 'toon_btn', 'grain_btn',
                'curves_btn', 'fx_library_btn', 'studio_fx_btn', 'studio_fx_left_btn', 'studio_ref_clean_btn',
                'studio_fx_bake_btn',
                'grayscale_slider', 'contrast_slider', 'gamma_slider',
                'lut_btn', 'lut_combo', 'lut_strength_slider', 'enh_reset_btn',
            ]),
            ("TRANSFORM / VIEW", [
                'rotate_btn', 'flip_h_btn', 'flip_v_btn', 'reset_zoom_btn',
                'copy_btn', 'fullscreen_btn', 'always_on_top_btn',
                'show_history_checkbox',
            ]),
        ]

        self._floating_panels = []
        self._panel_by_key = {}
        # (new look) one drawn icon set: the buttons are the same ones, only
        # painted differently - see line_icons.PanelIcons
        icons = None
        if look.is_graphite():
            from random_image_viewer.widgets.line_icons import PanelIcons
            icons = self._panel_icons = PanelIcons(self)
        for title, attrs in groups:
            panel = FloatingPanel(title, self.image_label)
            panel._persist_key = title
            for attr in attrs:
                if attr == '__sep__':
                    panel.add_separator()
                    continue
                if attr == '__quick_colors__':
                    for btn in getattr(self, 'quick_color_btns', []):
                        panel.add_tool(btn)
                        if icons is not None:
                            name = btn.toolTip().rsplit(' ', 1)[-1]
                            icons.adopt_dot(btn, {'White': '#ffffff', 'Black': '#000000',
                                                  'Grey': '#808080'}.get(name, '#808080'))
                    continue
                w = getattr(self, attr, None)
                if w is not None:
                    panel.add_tool(w)
                    if icons is not None:
                        icons.adopt(w, attr)
            panel.finalize()
            panel.moved_by_user.connect(self._on_panel_moved)
            panel.changed.connect(self._save_panel_layout)
            self._floating_panels.append(panel)
            self._panel_by_key[title] = panel

        # Context panel (PDF page nav / video controls) — hidden until a PDF or
        # video is loaded. The child widgets keep their existing show()/hide()
        # call sites; an event filter refreshes this panel when they change.
        # Pages of a PDF / EPUB / comic only: a video or song has its own bar
        # on the picture (play, seek, volume, mute, dub), which this panel
        # only repeated. The key stays, so saved layouts still apply.
        self._context_panel = FloatingPanel("PAGES", self.image_label)
        self._context_panel._persist_key = "PDF / VIDEO"
        for attr in ('_pdf_nav_widget',):
            w = getattr(self, attr, None)
            if w is not None:
                self._context_panel.add_tool(w, show=False)
                w.installEventFilter(self)
        self._context_panel.hide()
        self._floating_panels.append(self._context_panel)

        self._build_mode_pill()

        # Hide the now-empty toolbars (kept alive; referenced elsewhere).
        self.main_toolbar.hide()
        if hasattr(self, 'slider_toolbar'):
            self.slider_toolbar.hide()

        # Reposition panels whenever the canvas resizes.
        self.image_label.installEventFilter(self)

        self._arrange_floating_panels()
        # Defer restoring saved layout until the canvas has its real size
        # (the window is not shown yet here, so image_label is still tiny —
        # restoring now would clamp moved panels into a small area and overlap
        # them). The first real resize triggers _restore_panel_layout() once.
        self._panel_layout_restored = False

    def _build_mode_pill(self):
        """The pill at the top middle of the canvas (new look only): one
        segment per tool panel, lit while that panel is open. The panels are
        the same ones - nothing moved out of them - so every tool is where
        it was; the pill opens them and puts them away."""
        # Off unless asked for (status bar right-click > "Pill at the top"):
        # tried, and not found useful - the panels are opened as ever.
        if not look.is_graphite() or not self._settings.value("ui_mode_pill", False, type=bool):
            return
        # 🖌 PAINT's home is the top middle too: it sits under the pill.
        FloatingPanel.HOME_GAP = ModePill.TOP + ModePill.HEIGHT + 6
        pill = ModePill(self.image_label)
        for key, label, tip in (
                ("FILE / NAV", "File", "Open, save, new canvas, browse, slideshow"),
                ("PAINT", "Paint", "The brush: tip, mode, size, colour"),
                ("DRAW", "Draw", "Lines, shapes, fills, colours, eraser, undo, grids, layers"),
                ("EFFECTS", "Effects", "Greyscale, contrast, gamma, LUTs, filters, curves"),
                ("TRANSFORM / VIEW", "View", "Rotate, flip, zoom, copy, fullscreen, history")):
            panel = self._panel_by_key.get(key)
            if panel is not None:
                pill.add_mode(key, label, panel,
                              f"{tip}\nClick: open this panel - click again: put it away")
        pill.mode_toggled.connect(self._mode_pill_toggled)
        try:
            import json
            self._pill_hidden = set(json.loads(self._settings.value("pill_hidden_panels", "[]") or "[]"))
        except Exception:
            self._pill_hidden = set()
        self._mode_pill = pill
        pill.place()
        pill.show()
        pill.raise_()
        pill.sync()

    def _mode_pill_toggled(self, key, on):
        panel = getattr(self, '_panel_by_key', {}).get(key)
        if panel is None:
            return
        if on:
            panel.show()
            if panel.collapsed:
                panel.set_collapsed(False)
            panel.clamp_into_parent()
            self._pill_place_free(panel)
            panel.raise_()
        else:
            panel.hide()
        self._note_panel_shown(key, on)
        self._dock_place_soon()

    def _pill_place_free(self, panel):
        """A panel opened from the pill that lands on another one (unfolded
        out of the folded stack in the corner, say) goes under the pill
        instead: the first free place down the middle of the canvas, where it
        stays centred. One that is clear of the others stays where it was."""
        from PySide6.QtCore import QRect
        others = [p for p in getattr(self, '_floating_panels', [])
                  if p is not panel and not p.isHidden()]

        def blockers(rect):
            return [o for o in others if rect.intersects(o.geometry().adjusted(-4, -4, 4, 4))]

        if not blockers(panel.geometry()):
            return
        canvas = self.image_label
        x = max(8, (canvas.width() - panel.width()) // 2)
        y = FloatingPanel.HOME_GAP
        while True:
            if y + panel.height() > canvas.height() - 8:
                return                  # (no room: left where it is)
            hit = blockers(QRect(x, y, panel.width(), panel.height()))
            if not hit:
                break
            y = max(o.geometry().bottom() for o in hit) + 1 + 8
        panel.stick_to(None)
        panel.move(int(x), int(y))
        panel.mark_user_moved(True)
        panel.update_anchor()
        self._save_panel_layout()

    def _note_panel_shown(self, key, shown):
        """Remember (new look) which panels were put away, so ▣ and the next
        start bring back only the ones in use."""
        if self._mode_pill is None:
            return
        hidden = set(self._pill_hidden)
        if shown:
            hidden.discard(key)
        else:
            hidden.add(key)
        self._pill_hidden = hidden
        try:
            import json
            self._settings.setValue("pill_hidden_panels", json.dumps(sorted(hidden)))
        except Exception:
            pass
        self._mode_pill.sync()

    def _panel_wanted(self, panel):
        """Not one put away from the pill."""
        key = getattr(panel, '_persist_key', None)
        return key not in self._pill_hidden and key not in self._work_mode_hides()     # (nor by Look)

    def _mode_pill_show(self, visible):
        pill = self._mode_pill
        if pill is None:
            return
        pill.setVisible(bool(visible))
        if visible:
            pill.place()
            pill.raise_()
            pill.sync()

    def _mode_pill_after_restore(self):
        """The saved layout is back: the panels put away stay away, and a
        🖌 PAINT saved at its old home (the very top middle) moves under the pill."""
        if self._mode_pill is None:
            # no pill (any more): a PAINT it had moved under itself goes back up
            paint = getattr(self, '_panel_by_key', {}).get('PAINT')
            under = ModePill.TOP + ModePill.HEIGHT + 6
            if (paint is not None and paint._anchor_h == 'center' and paint._anchor_v == 'top'
                    and paint._top_pos == under and paint.stuck_to() is None):
                paint._top_pos = FloatingPanel.HOME_GAP
                paint.reposition_to_anchor()
            return
        for key, panel in self._panel_by_key.items():
            if key in self._pill_hidden:
                panel.hide()
            elif (panel._anchor_h == 'center' and panel._anchor_v == 'top'
                    and panel._top_pos < FloatingPanel.HOME_GAP and panel.stuck_to() is None):
                panel._top_pos = FloatingPanel.HOME_GAP
                panel.reposition_to_anchor()
        self._mode_pill.place()
        self._mode_pill.raise_()
        self._mode_pill.sync()

    def _refresh_context_panel(self):
        """Show/size the context panel when a PDF/video control becomes visible."""
        panel = getattr(self, '_context_panel', None)
        if panel is None:
            return
        pdf_w = getattr(self, '_pdf_nav_widget', None)
        # isHidden(), not isVisible(): the controls' own state, which still
        # counts while the panel holding them is hidden.
        visible = bool(pdf_w is not None and not pdf_w.isHidden())
        if visible and not getattr(self, '_panels_hidden', False):
            panel.relayout()
            panel.show()
            panel.raise_()
        else:
            panel.hide()
        self._arrange_floating_panels()

    def _on_panel_moved(self):
        """A panel was dragged by the user — keep all panels on-screen."""
        for p in getattr(self, '_floating_panels', []):
            p.clamp_into_parent()
        self._dock_place_soon()         # the right dock stands clear of where it was dropped

    def _save_panel_layout(self):
        """Persist per-panel width / collapsed / position across restarts."""
        settings = getattr(self, '_settings', None)
        if settings is None:
            return
        try:
            import json
            data = {}
            for key, panel in getattr(self, '_panel_by_key', {}).items():
                data[key] = panel.state()
            ctx = getattr(self, '_context_panel', None)
            if ctx is not None:
                data[ctx._persist_key] = ctx.state()
            settings.setValue("floating_panels_layout", json.dumps(data))
        except Exception as e:
            print(f"Could not save panel layout: {e}")

    def _restore_panel_layout(self):
        """Restore per-panel layout saved by :meth:`_save_panel_layout`."""
        settings = getattr(self, '_settings', None)
        if settings is None:
            return
        raw = settings.value("floating_panels_layout", "")
        if not raw:
            return
        try:
            import json
            data = json.loads(raw)
        except Exception:
            return
        for key, panel in getattr(self, '_panel_by_key', {}).items():
            st = data.get(key)
            if st:
                panel.apply_state(st)
        if not data.get('PAINT'):
            self._paint_panel_home()        # new: at the top middle, not packed in at the top left
        ctx = getattr(self, '_context_panel', None)
        if ctx is not None and data.get(ctx._persist_key):
            # Width, folded and place, as the others; whether it shows is
            # driven by whether a PDF / EPUB / comic is open.
            ctx.apply_state(dict(data[ctx._persist_key]))
        # Re-pack any panels the user never moved so restored widths tile neatly.
        self._arrange_floating_panels()

    def _paint_panel_home(self):
        """🖌 PAINT open at the top middle of the canvas, kept centred as the
        window resizes - its default place (dragged near it, it snaps back
        there)."""
        paint = getattr(self, '_panel_by_key', {}).get('PAINT')
        if paint is None:
            return None
        paint.show()
        if paint.collapsed:
            paint.set_collapsed(False, emit=False)
        paint.stick_to(None)
        paint.dock('center', 'top', gap_y=paint.HOME_GAP)
        paint.raise_()
        return paint

    def _place_paint_panel(self, under_draw=False):
        """🖌 PAINT laid next to DRAW, right-aligned with it: just above it
        (or under it when *under_draw*, or when there is no room above),
        anchored to the same corner so the two stay together."""
        by_key = getattr(self, '_panel_by_key', {})
        paint, draw = by_key.get('PAINT'), by_key.get('DRAW')
        if paint is None:
            return
        paint.show()
        if paint.collapsed:
            paint.set_collapsed(False, emit=False)
        canvas = self.image_label
        gap = 8
        if draw is None or draw.isHidden():
            paint.dock('right', 'top')
            paint.raise_()
            return
        x = draw.x() + draw.width() - paint.width()
        above = draw.y() - gap - paint.height()
        if under_draw or above < gap:
            y = draw.y() + draw.height() + gap
        else:
            y = above
        x = max(gap, min(canvas.width() - paint.width() - gap, x))
        y = max(gap, min(canvas.height() - paint.height() - gap, y))
        paint.move(int(x), int(y))
        paint.mark_user_moved(True)
        paint.update_anchor()
        paint.raise_()
        if y < draw.y():
            # 🧲 DRAW stuck under it: moving PAINT takes DRAW along (dragged
            # away and let go elsewhere, DRAW comes loose)
            draw.stick_to(paint, 'below', draw.x() - paint.x())
            draw.update_anchor()

    def _arrange_floating_panels(self):
        """Pack panels left-to-right along the top edge, wrapping as needed.

        Panels the user has dragged keep their position (only clamped on-screen).
        """
        panels = getattr(self, '_floating_panels', None)
        if not panels:
            return
        canvas = self.image_label
        avail_w = max(1, canvas.width())
        margin = 8
        gap = 8
        x = margin
        y = margin
        if self._mode_pill is not None:
            # (new look) the top middle belongs to the pill, and to 🖌 PAINT
            # under it: the packed rows start below them
            y = FloatingPanel.HOME_GAP
            paint = getattr(self, '_panel_by_key', {}).get('PAINT')
            if (paint is not None and not paint.isHidden() and paint.user_moved
                    and paint._anchor_h == 'center' and paint._anchor_v == 'top'):
                y = paint._top_pos + paint.height() + gap
        row_h = 0
        for p in panels:
            if p.isHidden():
                continue
            pw = p.width()
            ph = p.height()
            if p.user_moved:
                # Re-dock to the panel's corner anchor so right/bottom-docked
                # panels keep their relative position when the canvas resizes
                # (maximize / restore / fullscreen).
                p.reposition_to_anchor()
                p.raise_()
                continue
            if x > margin and x + pw > avail_w - margin:
                # wrap to next row
                x = margin
                y += row_h + gap
                row_h = 0
            p.move(x, y)
            p.raise_()
            x += pw + gap
            row_h = max(row_h, ph)

    def _show_log_window(self):
        if self._log_window is None:
            self._log_window = LogWindow(self._log_bridge, self)
        self._log_window.show()
        self._log_window.raise_()
        self._log_window.activateWindow()
        self._log_unseen_level = log_capture.LEVEL_INFO

    def _on_log_line(self, _line, level):
        if self._log_window is not None and self._log_window.isVisible():
            return
        if level > self._log_unseen_level:
            self._log_unseen_level = level

    def log_menu_text(self):
        """Right-click menu label for the log, flagging what has not been seen."""
        text = "Show Log"
        if self._log_unseen_level == log_capture.LEVEL_ERROR:
            text += " — new errors"
        elif self._log_unseen_level == log_capture.LEVEL_WARNING:
            text += " — new warnings"
        return text

    def set_panels_visible(self, visible):
        """▣ in the status bar: hide or show every tool panel (frame and status
        bar stay, unlike minimal mode)."""
        self._panels_hidden = not visible
        if visible:
            self._panels_off_for_video = False      # (shown: no longer hidden for a 🎬 video)
        btn = getattr(self, 'panels_btn', None)
        if btn is not None and btn.isChecked() != visible:
            btn.blockSignals(True)
            btn.setChecked(visible)
            btn.blockSignals(False)
        grid = getattr(self, '_thumb_grid', None)
        if grid is not None:
            grid.set_panel_visible(visible)
        self._floating_windows_visible(visible)
        if not getattr(self, '_using_floating_panels', False):
            self.main_toolbar.setVisible(visible)
            return
        for p in getattr(self, '_floating_panels', []):
            if p is getattr(self, '_context_panel', None):
                continue
            p.setVisible(visible and self._panel_wanted(p))
            if visible:
                p.raise_()
        self._mode_pill_show(visible)
        self._refresh_context_panel()

    def show_panels_menu(self, global_pos):
        """Right-click on the status bar: every panel to show or put away -
        the toolbar panels one by one, and the windows (🎨 Real paint, the
        mixing palette, 🖌 Brush, 📚 Layers ...), each through its own switch
        so its button stays in step. A tool you cannot find is here."""
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        head = menu.addAction("Panels")
        head.setEnabled(False)
        panels = getattr(self, '_panel_by_key', {}) or {}
        for key, panel in panels.items():
            act = menu.addAction(key.title())
            act.setCheckable(True)
            act.setChecked(panel.isVisible())
            act.setToolTip(f"The {key} panel of tools: shown or hidden (this session)")

            def flip(on, p=panel, k=key):
                p.setVisible(on)
                if on:
                    p.raise_()
                    p.clamp_into_parent()
                self._note_panel_shown(k, on)
            act.toggled.connect(flip)
        every = menu.addAction("▣ Show all panels")

        def show_all():
            for k in list(self._pill_hidden):
                self._note_panel_shown(k, True)
            self.set_panels_visible(True)
        every.triggered.connect(show_all)
        menu.addSeparator()
        head = menu.addAction("Windows")
        head.setEnabled(False)

        def window(label, shown, toggle, tip):
            act = menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(bool(shown))
            act.setToolTip(tip)
            act.toggled.connect(toggle)

        rp = self.__dict__.get('_real_paint_window')
        window("🧴 Real paint (drying, knife, mixing, canvas)", rp is not None and rp.isVisible(),
               lambda on: self.toggle_real_paint_panel(on),
               "Paint that dries, a brush that runs out, the palette knife, a mixing palette and "
               "real canvas textures")
        mp = self.__dict__.get('_mixing_palette')
        window("🎨 Mixing palette", mp is not None and mp.isVisible(),
               lambda on: self.toggle_mixing_palette(on), "Mix colours like paint before painting")
        for attr, label, tip in (('brush_texture_btn', "🖌 Brush", "The brush's tip, mode and settings"),
                                 ('layers_btn', "📚 Layers", "Layers: opacity, blend, impasto ..."),
                                 ('curves_btn', "📈 Curves", "RGB levels")):
            btn = getattr(self, attr, None)
            if btn is not None:
                window(label, btn.isChecked(), lambda on, b=btn: b.setChecked(on), tip)
        gw = self.__dict__.get('_grids_window')
        window("▦ Grids", gw is not None and gw.isVisible(),
               lambda on: self.toggle_grid_overlay() if on != bool(gw is not None and gw.isVisible()) else None,
               "Composition grids: thirds, golden section, spiral ...")
        window("🟥 Colour swatch", self.colour_swatch_shown(), lambda on: self.toggle_colour_swatch(on),
               "The brush colour as a big floating square")
        hello = menu.addAction("👋 Welcome…")
        hello.setToolTip("The four ways in: look at pictures, timed drawing practice, paint, a study session")
        hello.triggered.connect(self.show_welcome)
        study = menu.addAction("■ Finish the study session" if self.study_running() else "◧ Study session…")
        study.setToolTip("A canvas beside each picture of a folder and a time for each; every study is kept, "
                         "and at the end all of them on one sheet")
        study.triggered.connect(self.show_study_setup)
        pen = menu.addAction("✒ Pen report…")
        pen.setToolTip("What the pen sends (events a second, pressure, lean), how far it wanders as it is set down "
                       "and lifted, and how long after it the picture follows - and its strokes kept as a file")
        pen.triggered.connect(self.show_pen_report)
        menu.addSeparator()
        reset = menu.addAction("↺ Reset the panels' layout")
        reset.triggered.connect(self._reset_panel_layout)
        menu.addSeparator()
        from PySide6.QtGui import QActionGroup
        looks = QActionGroup(menu)
        for name, text in ((look.GRAPHITE, "Look: Graphite (grey)"),
                           (look.GLASS, "Look: Glass (blue, see-through tool windows)"),
                           (look.CLASSIC, "Look: Classic")):
            act = menu.addAction(text)
            act.setCheckable(True)
            act.setChecked(look.saved() == name)
            act.setToolTip("Applies the next time the app starts")
            looks.addAction(act)

            def set_look(on, name=name, text=text):
                if on:
                    look.save(name)
                    self.status.showMessage(text + " chosen - restart Ova Viewer to apply it", 6000)
            act.toggled.connect(set_look)
        pill = menu.addAction("Pill at the top (File / Paint / Draw / Effects / View)")
        pill.setCheckable(True)
        pill.setChecked(self._settings.value("ui_mode_pill", False, type=bool))
        pill.setToolTip("New look only: a pill at the top middle that opens the tool panels and puts "
                        "them away - applies the next time the app starts")

        def set_pill(on):
            self._settings.setValue("ui_mode_pill", bool(on))
            self.status.showMessage("Pill " + ("on" if on else "off") + " - restart Ova Viewer to apply it", 6000)
        pill.toggled.connect(set_pill)
        menu.popup(global_pos)
        self._panels_menu = menu        # (kept while it is up)

    def _floating_windows(self):
        """The panels in windows of their own: 🎨 Color, 🖌 Brush, 📚 Layers,
        💉 Palette, the effect panels, curves, the colour swatch and the
        pickers opened from them."""
        found = list(self._dock_windows().values())
        found += list((getattr(self, '_effect_windows', None) or {}).values())
        for attr in ('_curves_window', '_colour_swatch', '_canvas_popup', '_gradient_popup',
                     '_type_filter_window', '_toon_gallery', '_real_paint_window', '_mixing_palette'):
            win = self.__dict__.get(attr) or getattr(self, attr, None)
            if win is not None:
                found.append(win)
        return found

    def _floating_windows_visible(self, visible):
        """▣ hides them with the rest - and shows again just the ones that
        were open (never one that was closed meanwhile)."""
        if not visible:
            shown = [w for w in self._floating_windows() if w.isVisible()]
            self._windows_hidden_by_panels = shown
            for w in shown:
                w.hide()
            return
        for w in self.__dict__.pop('_windows_hidden_by_panels', None) or []:
            try:
                w.show()
                w.raise_()
            except RuntimeError:
                pass                # (gone meanwhile)
        self._dock_place_soon()

    def _reset_panel_layout(self):
        """Snap all tool panels into the default right-side vertical stack.

        Reproduces the screenshot arrangement: panels collapsed and stacked
        bottom-to-top against the bottom-right corner of the canvas (FILE / NAV
        on top, DRAW at the bottom). Each panel is corner-anchored so it stays
        docked when the window is resized, and the layout is persisted.
        """
        by_key = getattr(self, '_panel_by_key', None)
        if not by_key:
            return
        canvas = self.image_label
        margin = 8
        gap = 8
        # Top-to-bottom order matching the default right-hand stack.
        order = ["FILE / NAV", "TRANSFORM / VIEW", "EFFECTS", "PAINT", "DRAW"]
        # Collapse panels first so heights reflect the default (closed) look -
        # all but 🖌 PAINT, the main tools: small, and always in use.
        panels = []
        for key in order:
            panel = by_key.get(key)
            if panel is None or panel.isHidden():
                continue
            if key == 'PAINT':
                continue                # (its own place: the top middle, below)
            if not panel.collapsed:
                panel.set_collapsed(True, emit=False)
            panels.append(panel)
        # The PAGES panel (a PDF / EPUB / comic open) goes on top of the
        # stack, left open: it is small, and its page buttons are in use.
        ctx = getattr(self, '_context_panel', None)
        if ctx is not None and not ctx.isHidden():
            panels.insert(0, ctx)
        # Stack bottom-to-top against the bottom-right corner.
        y = canvas.height() - margin
        for panel in reversed(panels):
            y -= panel.height()
            x = max(margin, canvas.width() - margin - panel.width())
            panel.stick_to(None)        # (loose: DRAW no longer follows PAINT up top)
            panel.move(int(x), int(y))
            panel.mark_user_moved(True)
            panel.update_anchor()
            panel.raise_()
            y -= gap
        paint = by_key.get('PAINT')
        if paint is not None and not paint.isHidden():
            self._paint_panel_home()
        self._save_panel_layout()
        if self._mode_pill is not None:
            self._mode_pill.sync()
        # 🎨 Color, 🖌 Brush and 📚 Layers close (they open docked again).
        self.dock_panels()
