"""🖌 Brush presets, the app's side: one taken in hand, the brush in hand kept as one, presets
brought in and passed on as .ovabrush files.

A part of the main window (RandomImageViewer inherits BrushPresetsMixin). What a preset is and
how its file is read and written: drawing/brush_presets.py (no Qt)."""
import os

from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

from random_image_viewer.drawing import brushes, brush_presets


class BrushPresetsMixin:
    def _brush_presets(self):
        """[(preset, its tip's picture or None)]: the app's, then the user's own."""
        out = []
        for preset in brush_presets.STARTERS + brush_presets.list_user():
            tip = preset.get('tip') or ''
            texture = brushes.load_texture(tip) if tip else None
            out.append((preset, texture.thumbnail(40) if texture is not None else None))
        return out

    def _refresh_brush_presets(self):
        win = self.__dict__.get('_brush_window')
        if win is not None:
            win.set_presets(self._brush_presets(), self.__dict__.get('_brush_preset_name'))

    def apply_brush_preset(self, preset):
        """*preset* in hand: its tip, mode, size, opacity and settings (the panel's own state
        and each mode's remembered tip and size stay the app's)."""
        tip = preset.get('tip') or ''
        if tip and brushes.load_texture(tip) is None:
            self.status.showMessage(f"🖌 {preset.get('name', 'The preset')}: its tip cannot be read ({tip})", 6000)
            return False
        if tip and not tip.startswith(':') and tip not in self.brush_textures:
            self._add_brush_textures([tip])         # a picture tip: in the list of tips from now on
        keep = {k: v for k, v in self.brush_settings.items()
                if k in ('texture', 'panel_open') or (k.startswith(('texture_', 'size_', 'mix_'))
                                                      and k not in brushes.DEFAULT_SETTINGS)}
        old_tip = self.brush_settings.get('texture', '') or ''
        self._tip_keep(old_tip)                     # the tip put down: its size and opacity kept
        self.brush_settings = brush_presets.settings_of(preset, keep)
        mode = self.brush_settings['mode']
        self.brush_settings['texture'] = tip
        self.brush_settings[f"texture_{mode}"] = tip
        self._save_brush_settings()
        if not self.free_draw_mode and hasattr(self, 'free_draw_tool_btn'):
            self.free_draw_tool_btn.setChecked(True)        # picking a brush means painting
        size = max(1, int(preset.get('size') or self.line_thickness))
        if self._size_tool() == 'brush':
            self.set_brush_size(size)
        alpha = max(0, min(255, int(preset.get('opacity', 255))))
        if alpha != int(self.line_transparency):
            slider = self.__dict__.get('line_transparency_slider')
            if slider is not None:
                slider.setValue(alpha)              # -> update_line_transparency
            else:
                self.update_line_transparency(alpha)
        self._brush_preset_name = preset.get('name')
        self._refresh_brush_window()
        self._update_brush_mode_button()
        self._update_brush_button()
        self._update_brush_blend_button()
        self.apply_tool_cursor()
        self._sync_real_paint()
        note = preset.get('note') or ''
        self.status.showMessage(f"🖌 {preset.get('name', 'Brush')}" + (f" — {note}" if note else ""), 5000)
        return True

    def save_brush_preset(self, name=None):
        """The brush in hand as a preset of the user's own (asked for its name)."""
        if not name:
            name, ok = QInputDialog.getText(self, "Keep this brush", "Its name:",
                                            text=self.__dict__.get('_brush_preset_name') or "")
            if not ok or not str(name).strip():
                return None
        name = str(name).strip()
        if any(p['name'] == name for p in brush_presets.STARTERS):
            name += " (mine)"                       # (the app's own keep their names)
        preset = brush_presets.capture(self.brush_settings, self._brush_size_now(), self.line_transparency, name)
        path = brush_presets.save(preset, brush_presets.user_folder())
        self._brush_preset_name = name
        self._refresh_brush_presets()
        self.status.showMessage(f"🖌 Kept as the preset “{name}”", 4000)
        return path

    def import_brush_presets(self, paths=None):
        if not paths:
            paths, _ = QFileDialog.getOpenFileNames(self, "Bring in brush presets", "",
                                                    f"Brush presets (*{brush_presets.EXT})")
        folder = brush_presets.user_folder()
        got, bad = [], []
        for path in paths or []:
            try:
                preset = brush_presets.load(path, os.path.join(folder, 'tips'))
                brush_presets.save(preset, folder)
                got.append(preset)
            except (OSError, ValueError, TypeError) as e:
                bad.append(f"{os.path.basename(path)}: {e}")
        self._refresh_brush_presets()
        if got:
            mine = {p['name']: p for p in brush_presets.list_user()}
            self.apply_brush_preset(mine.get(got[-1]['name'], got[-1]))     # the last one in hand
        if bad:
            self.status.showMessage("🖌 Not brought in — " + "; ".join(bad), 8000)
        elif got:
            self.status.showMessage(f"🖌 {len(got)} preset{'s' if len(got) != 1 else ''} brought in", 4000)
        return got

    def export_brush_preset(self, preset, folder=None):
        if not folder:
            folder = QFileDialog.getExistingDirectory(self, f"Where to write “{preset.get('name', 'the preset')}”")
        if not folder:
            return None
        path = brush_presets.save(preset, folder)
        self.status.showMessage(f"🖌 Written: {path} — pass that file on", 6000)
        return path

    def delete_brush_preset(self, preset):
        path = preset.get('path')
        if preset.get('built_in') or not path:
            self.status.showMessage("🖌 The app's own presets stay; yours can be removed", 4000)
            return False
        if QMessageBox.question(self, "Remove the preset", f"Remove “{preset.get('name')}”?") != QMessageBox.Yes:
            return False
        try:
            os.remove(path)
        except OSError as e:
            self.status.showMessage(f"🖌 Could not remove it: {e}", 5000)
            return False
        self._refresh_brush_presets()
        return True
