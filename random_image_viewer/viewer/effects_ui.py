"""The effects' controls: toggles, the Effect and Curves windows, toon's gallery.

A part of the main window (RandomImageViewer inherits EffectsUiMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import random

from PySide6.QtWidgets import QToolButton
from PySide6.QtGui import QColor
from PySide6.QtCore import Qt, QTimer, QPoint
from random_image_viewer.image_utils import smart_load_pixmap, is_animated_image, is_video_file
from random_image_viewer.widgets.curves_window import CurvesWindow
from random_image_viewer.widgets.effect_window import EffectWindow
from random_image_viewer import look


class EffectsUiMixin:
    def toggle_grayscale(self, checked):
        try:
            self.grayscale_value = 100 if checked else 0
            
            # Safely update slider value
            if hasattr(self, 'grayscale_slider') and self.grayscale_slider is not None:
                self.grayscale_slider.setValue(self.grayscale_value)
            
            # Update toggle button state (block signals to prevent infinite loop)
            if hasattr(self, 'grayscale_toggle_btn') and self.grayscale_toggle_btn is not None:
                self.grayscale_toggle_btn.blockSignals(True)
                self.grayscale_toggle_btn.setChecked(checked)
                self.grayscale_toggle_btn.blockSignals(False)
            
            # Clear caches and force immediate update
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            self._update_enhancement_menu_states()
            
            # Safely update image display
            if self.current_image:
                self.display_image(self.current_image)
                
        except Exception as e:
            print(f"Error in toggle_grayscale: {e}")
            # Don't let the error crash the app, just log it
            import traceback
            traceback.print_exc()

    def toggle_contrast(self, checked=None):
        """Toggle contrast between normal (50) and enhanced (100)"""
        try:
            if checked is None:
                # Toggle between current and normal
                self.contrast_value = 50 if self.contrast_value != 50 else 100
                checked = self.contrast_value != 50
            else:
                # Set based on checked state
                self.contrast_value = 100 if checked else 50
            
            # Safely update slider value
            if hasattr(self, 'contrast_slider') and self.contrast_slider is not None:
                self.contrast_slider.setValue(self.contrast_value)
            
            # Update toggle button state (block signals to prevent infinite loop)
            if hasattr(self, 'contrast_toggle_btn') and self.contrast_toggle_btn is not None:
                self.contrast_toggle_btn.blockSignals(True)
                self.contrast_toggle_btn.setChecked(checked)
                self.contrast_toggle_btn.blockSignals(False)
            
            # Clear caches and force immediate update
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            self._update_enhancement_menu_states()
            
            # Safely update image display
            if self.current_image:
                self.display_image(self.current_image)
                
        except Exception as e:
            print(f"Error in toggle_contrast: {e}")
            # Don't let the error crash the app, just log it
            import traceback
            traceback.print_exc()

    def toggle_gamma(self, checked=None):
        """Toggle gamma between normal (0) and enhanced (100)"""
        try:
            if checked is None:
                # Toggle between current and normal
                self.gamma_value = 0 if self.gamma_value != 0 else 100
                checked = self.gamma_value != 0
            else:
                # Set based on checked state
                self.gamma_value = 100 if checked else 0
            
            # Safely update slider value
            if hasattr(self, 'gamma_slider') and self.gamma_slider is not None:
                self.gamma_slider.setValue(self.gamma_value)
            
            # Update toggle button state (block signals to prevent infinite loop)
            if hasattr(self, 'gamma_toggle_btn') and self.gamma_toggle_btn is not None:
                self.gamma_toggle_btn.blockSignals(True)
                self.gamma_toggle_btn.setChecked(checked)
                self.gamma_toggle_btn.blockSignals(False)
            
            # Clear caches and force immediate update
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            self._update_enhancement_menu_states()
            
            # Safely update image display
            if self.current_image:
                self.display_image(self.current_image)
                
        except Exception as e:
            print(f"Error in toggle_gamma: {e}")
            # Don't let the error crash the app, just log it
            import traceback
            traceback.print_exc()

    def toggle_image_visibility(self, checked):
        """Toggle image visibility while keeping lines visible"""
        try:
            self.image_visible = checked
            
            # Update button state
            if hasattr(self, 'toggle_image_btn'):
                self.toggle_image_btn.blockSignals(True)
                self.toggle_image_btn.setChecked(checked)
                self.toggle_image_btn.blockSignals(False)
            
            if checked:
                self._sketch_hid_picture = False    # shown by hand: stays shown
            self._refresh_layer_window()            # 🖼 Picture in 📚 is the same switch
            # Force immediate update
            if self.current_image:
                self.display_image(self.current_image)

            # Update status
            if checked:
                self.status.showMessage("Image visible")
            else:
                self.status.showMessage("Image hidden - lines only")
                
        except Exception as e:
            print(f"Error in toggle_image_visibility: {e}")
            import traceback
            traceback.print_exc()

    def _update_enhancement_menu_states(self):
        """Update the checked state of enhancement menu actions"""
        if hasattr(self, 'grayscale_menu_action'):
            self.grayscale_menu_action.setChecked(self.grayscale_value > 0)
        if hasattr(self, 'contrast_menu_action'):
            self.contrast_menu_action.setChecked(self.contrast_value != 50)
        if hasattr(self, 'gamma_menu_action'):
            self.gamma_menu_action.setChecked(self.gamma_value != 0)

    def update_grayscale(self, value):
        self.grayscale_value = value
        # Update toggle button state (block signals to prevent loops)
        if hasattr(self, 'grayscale_toggle_btn') and self.grayscale_toggle_btn is not None:
            self.grayscale_toggle_btn.blockSignals(True)
            self.grayscale_toggle_btn.setChecked(value > 0)
            self.grayscale_toggle_btn.blockSignals(False)
        # Clear enhancement cache when settings change
        self.enhancement_cache.clear()
        self.scaled_cache.clear()  # Also clear scaled cache to force refresh
        self._update_enhancement_menu_states()
        self._redraw_soon()

    def _redraw_soon(self):
        """A slider step: redraw once the steps in hand are taken, with the
        newest value. A drag sends dozens of steps, and redrawing each one in
        turn left the picture catching up long after the slider stopped."""
        if getattr(self, '_redraw_pending', False):
            return
        self._redraw_pending = True
        QTimer.singleShot(0, self._redraw_now)

    def _redraw_now(self):
        self._redraw_pending = False
        if self.current_image:
            self.display_image(self.current_image)

    def _curves_signature(self):
        """Compact string of all curves params for cache invalidation."""
        if not self.curves_enabled:
            return "0"
        parts = ["1"]
        for ch in ("master", "r", "g", "b"):
            parts.append(f"{self.curves_black[ch]}.{self.curves_white[ch]}.{self.curves_gamma[ch]}")
        parts.append(f"o{self.curves_opacity}")
        return "_".join(parts)

    def _sync_curves_sliders(self):
        """Push the active channel's stored values into the curves window."""
        win = getattr(self, '_curves_window', None)
        if win is not None:
            ch = self.curves_channel
            win.set_values(self.curves_black[ch], self.curves_white[ch],
                           self.curves_gamma[ch])
            win.set_opacity(self.curves_opacity)

    def _refresh_curves(self):
        """Redisplay after a curve value changes, auto-enabling the effect.

        Mirrors the contrast/gamma sliders: dragging a curve slider turns the
        effect on so the change is visible immediately. The window's Enable
        checkbox and the toolbar button are kept in sync.
        """
        if not self.curves_enabled:
            self.curves_enabled = True
            self._sync_curves_enabled_ui()
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if self.current_image:
            self.display_image(self.current_image)

    def _sync_curves_enabled_ui(self):
        """Reflect ``curves_enabled`` on the window checkbox and toolbar button."""
        win = getattr(self, '_curves_window', None)
        if win is not None:
            win.set_enabled_state(self.curves_enabled)

    def toggle_curves(self, checked):
        """Enable/disable the classical curves (RGB levels) effect."""
        self.curves_enabled = bool(checked)
        self._sync_curves_enabled_ui()
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if self.current_image:
            self.display_image(self.current_image)

    def set_curves_channel(self, channel):
        """Switch which channel (master/r/g/b) the curve sliders edit."""
        if channel not in ("master", "r", "g", "b"):
            return
        self.curves_channel = channel
        win = getattr(self, '_curves_window', None)
        if win is not None:
            win.set_channel(channel)
        self._sync_curves_sliders()

    def update_curves_black(self, value):
        """Set the black point for the active channel (0-254)."""
        try:
            value = int(value)
        except (TypeError, ValueError):
            return
        value = max(0, min(254, value))
        # Keep black below white
        if value >= self.curves_white[self.curves_channel]:
            value = self.curves_white[self.curves_channel] - 1
            self._sync_curves_sliders()
        self.curves_black[self.curves_channel] = value
        self._refresh_curves()

    def update_curves_white(self, value):
        """Set the white point for the active channel (1-255)."""
        try:
            value = int(value)
        except (TypeError, ValueError):
            return
        value = max(1, min(255, value))
        # Keep white above black
        if value <= self.curves_black[self.curves_channel]:
            value = self.curves_black[self.curves_channel] + 1
            self._sync_curves_sliders()
        self.curves_white[self.curves_channel] = value
        self._refresh_curves()

    def update_curves_gamma(self, value):
        """Set the midtone (gamma) slider for the active channel (-100..100)."""
        try:
            value = int(value)
        except (TypeError, ValueError):
            return
        self.curves_gamma[self.curves_channel] = max(-100, min(100, value))
        self._refresh_curves()

    def update_curves_opacity(self, value):
        """Set the curve effect opacity/strength (0-100)."""
        try:
            value = int(value)
        except (TypeError, ValueError):
            return
        self.curves_opacity = max(0, min(100, value))
        self._refresh_curves()

    def reset_curves(self):
        """Reset all curve channels to neutral (keeps the panel open)."""
        self.curves_black = {"master": 0, "r": 0, "g": 0, "b": 0}
        self.curves_white = {"master": 255, "r": 255, "g": 255, "b": 255}
        self.curves_gamma = {"master": 0, "r": 0, "g": 0, "b": 0}
        self.curves_opacity = 100
        self.curves_enabled = False
        self._sync_curves_enabled_ui()
        self._sync_curves_sliders()
        if hasattr(self, 'curves_btn') and self.curves_btn is not None:
            # keep the panel-open state; only the effect is reset
            pass
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if self.current_image:
            self.display_image(self.current_image)

    def _effect_panel_spec(self, key):
        """Return the EffectWindow spec (title / sliders / modes) for *key*."""
        if key == 'value_filter':
            return dict(
                title="\u25d1 Values",
                controls=[
                    ("levels", "Levels", 2, 10, self.value_levels,
                     "Number of values from black to white (2-10)"),
                    ("opacity", "Opacity", 0, 100, self.value_filter_opacity,
                     "Blend the effect over the original image (0 = original)"),
                ],
                choices=(self.value_filter_mode, [
                    ("true", "True values",
                     "The real value of every colour: its perceived lightness (CIE L*), "
                     "to the nearest of the palette's \u25d0 Values greys - an area here is "
                     "exactly that swatch, same number"),
                    ("luma", "Luma bands",
                     "Quick bands of the stored RGB (the earlier Value Filter): close for "
                     "muted colours, saturated reds and blues come out too dark"),
                ]),
                toggles=[
                    ("numbers", "Numbers", self.value_numbers,
                     "Write each area's value number on it (1 = black) - a value map "
                     "to paint from"),
                    ("link", "Same as palette", self.value_link_palette,
                     "Levels and the palette's \u25d0 Values count move together"),
                ],
                reset_tip="Reset the values effect to its defaults",
            )
        if key == 'color_groups':
            return dict(
                title="\U0001f3a8 Color Groups",
                controls=[
                    ("count", "Colors", 2, 32, self.color_groups_count,
                     "Number of flat colors sampled from the image (2-32)"),
                    ("field", "Field", 0, 20, self.color_groups_field,
                     "Field size: merge small regions into larger color fields (0 = off)"),
                    ("opacity", "Opacity", 0, 100, self.color_groups_opacity,
                     "Blend the effect over the original image (0 = original)"),
                ],
                choices=None,
                toggles=[("numbers", "Numbers", self.color_numbers,
                          "Write each colour field's number on it - the colours are in the "
                          "\U0001f489 Palette panel, numbered alike (1 = darkest)")],
                reset_tip="Reset color groups to its defaults",
            )
        if key == 'form_lines':
            return dict(
                title="\u3030\ufe0f Form Lines",
                controls=[
                    ("density", "Density", 0, 100, self.form_lines_density,
                     "How many lines / how dense the strokes are"),
                    ("smooth", "Smooth", 0, 100, self.form_lines_smooth,
                     "How much surface texture to ignore before reading the form"),
                    ("opacity", "Opacity", 0, 100, self.form_lines_opacity,
                     "Blend the line work over the original image"),
                ],
                choices=(self.form_lines_mode, [
                    ("contour", "Contour", "Iso-brightness contours that wrap the form like a topographic map"),
                    ("hatch", "Hatch", "Pencil hatching that flows along the surface"),
                    ("wrap", "Wrap", "Sparse cross-contour strokes drawn across the form"),
                ]),
                toggles=[("over_image", "Over image", self.form_lines_over_image,
                          "Draw the lines straight onto the photo instead of onto "
                          "white paper \u2014 Opacity then fades only the lines")],
                reset_tip="Reset form lines to its defaults",
            )
        if key == 'toon':
            return dict(
                title="\U0001f36d Color Rules",
                controls=[(k, lab, lo, hi, getattr(self, f"toon_{k}"), tip)
                          for k, lab, lo, hi, _d, tip in self._TOON_CONTROLS],
                choices=(self.toon_harmony, [
                    ("free", "Free", "The picture's own colours, pushed apart (Contrast)"),
                    ("compl", "Opp", "Complementary: two opposite colours - the strongest contrast"),
                    ("triad", "Tri", "Triad: three colours evenly round the wheel"),
                    ("analog", "Near", "Analogous: close neighbours - calm, harmonious"),
                    ("split", "Split", "Split complementary: one colour and the two beside its opposite"),
                    ("tetrad", "Quad", "Tetrad: two pairs of opposites - rich, many colours"),
                ]),
                toggles=[
                    ("numbers", "Numbers", self.toon_numbers,
                     "Write each area's family number on it - the rules are in the "
                     "\U0001f489 Palette panel: 'from' and 'to' rows, numbered alike "
                     "(1 = darkest)"),
                    ("lines", "Lines", self.toon_lines,
                     "Dark toon outlines where one family meets another"),
                ],
                buttons=[
                    ("dice", "\U0001f3b2", "A random palette: another Variant of this harmony "
                                           "(the same number gives it back - see Variant)"),
                    ("gallery", "\U0001f3b2 Previews…",
                     "Random palette generator: your picture in nine random palettes "
                     "(harmonies and variants) - click one to use it"),
                ],
                reset_tip="Reset color rules to its defaults",
            )
        if key == 'iris':
            return dict(
                title="\U0001f99a Iridescence",
                controls=[
                    ("shift", "Shift", 0, 360, self.iris_shift,
                     "Turn every colour this far round the hue wheel (°) - "
                     "with Tones and Form at 0 this is a plain hue shift"),
                    ("spread", "Tones", 0, 100, self.iris_spread,
                     "The hue keeps turning from dark to light: bands of colour "
                     "through the tones, like oil on water (100 = three rounds)"),
                    ("flow", "Form", 0, 100, self.iris_flow,
                     "The hue changes as the surface turns towards / away from the "
                     "light - a sheen over the forms, like a beetle's shell"),
                    ("vivid", "Vivid", 0, 100, self.iris_vivid,
                     "Greys and dull colours take on the shifting colour too"),
                    ("opacity", "Opacity", 0, 100, self.iris_opacity,
                     "Blend the effect over the original image (0 = original)"),
                ],
                choices=None,
                reset_tip="Reset iridescence to its defaults",
            )
        if key == 'grain':
            return dict(
                title="\U0001f39e Noise",
                controls=[
                    ("amount", "Amount", 0, 100, self.grain_amount,
                     "How strong the noise is - a faint grain at a few %, heavy grit at 100 "
                     "(Specks: how many)"),
                    ("size", "Grain", 1, 40, self.grain_size,
                     "The grain's size in pixels of the picture - 1 fine, bigger coarse and "
                     "blotchy (Clouds: its smallest mottles)"),
                    ("colour", "Colour", 0, 100, self.grain_colour,
                     "0: grey grain (lighter / darker only); 100: every colour channel its own, "
                     "a coloured grain like a digital camera's in the dark"),
                ],
                choices=(self.grain_kind, [
                    ("film", "Film", "Film grain: strongest in the midtones, fading in deep "
                                     "shadows and highlights"),
                    ("even", "Even", "The same noise everywhere (Gaussian)"),
                    ("specks", "Specks", "Salt and pepper: scattered light and dark specks"),
                    ("clouds", "Clouds", "Soft mottling from big to small - an uneven, "
                                         "painterly surface"),
                ]),
                toggles=[("moving", "Moving", self.grain_moving,
                          "Videos and GIFs: new grain every frame, as on film (off: the grain "
                          "stays put, like dust on the screen)")],
                buttons=[("reseed", "\U0001f3b2 New grain", "Another random grain, the same settings")],
                reset_tip="Reset noise to its defaults",
            )
        if key == 'edge_detection':
            return dict(
                title="\U0001f4d0 Edge Detection",
                controls=[
                    ("sensitivity", "Detail", 0, 100, self.edge_sensitivity,
                     "Edge sensitivity: higher finds more, finer edges"),
                    ("opacity", "Opacity", 0, 100, self.edge_opacity,
                     "Blend the result over the original image \u2014 in Over mode this "
                     "is the line transparency"),
                ],
                choices=(self.edge_mode, [
                    ("white_on_black", "Dark", "Light edges on a dark background"),
                    ("black_on_white", "Light", "Dark edges on a white background"),
                    ("overlay", "Over", "Edges drawn over the image itself"),
                ]),
                reset_tip="Reset edge detection to its defaults",
            )
        return dict(
            title="\U0001f9e9 Object Groups",
            controls=[
                ("detail", "Detail", 0, 100, self.object_groups_detail,
                 "How different two touching areas must be to stay separate objects"),
                ("minsize", "Min size", 0, 100, self.object_groups_min_size,
                 "Minimum object size (0 keeps every speck)"),
                ("colors", "Colors", 0, 24, self.object_groups_colors,
                 "Limit the objects to this many colours: each object takes its colour family's "
                 "colour (the families in the \U0001f489 Palette panel). 0 = every object its own colour"),
                ("opacity", "Opacity", 0, 100, self.object_groups_opacity,
                 "Blend the effect over the original image (0 = original)"),
            ],
            choices=(self.object_groups_mode, [
                ("local", "Color", "Flatten each object to its own local color"),
                ("local_edges", "Lines", "Local colors plus object outlines"),
                ("id", "IDs", "Cryptomatte ID colors"),
            ]),
            toggles=[("numbers", "Numbers", self.object_numbers,
                      "Write a number on each object: its colour family - the families are in "
                      "the \U0001f489 Palette panel, numbered alike (1 = darkest)")],
            reset_tip="Reset object groups to its defaults",
        )

    def _on_effect_enable(self, key, checked):
        """Enable checkbox in a panel toggled."""
        if key == 'value_filter':
            self.toggle_value_filter(checked)
        elif key == 'color_groups':
            self.toggle_color_groups(checked)
        elif key == 'edge_detection':
            self.toggle_edge_detection(checked)
        elif key == 'form_lines':
            self.toggle_form_lines(checked)
        elif key == 'iris':
            self.toggle_iridescence(checked)
        elif key == 'toon':
            self.toggle_toon_colors(checked)
        elif key == 'grain':
            self.toggle_grain(checked)
        else:
            self.toggle_object_groups(checked)

    def _on_effect_value(self, key, control, value):
        """A slider moved in one of the effect panels."""
        if key == 'value_filter':
            if control == 'levels':
                self.update_value_levels(value)
            elif control == 'opacity':
                self.update_value_filter_opacity(value)
        elif key == 'color_groups':
            if control == 'count':
                self.update_color_groups_count(value)
            elif control == 'field':
                self.update_color_groups_field(value)
            elif control == 'opacity':
                self.update_color_groups_opacity(value)
        elif key == 'edge_detection':
            if control == 'sensitivity':
                self.update_edge_sensitivity(value)
            elif control == 'opacity':
                self.update_edge_opacity(value)
        elif key == 'form_lines':
            if control == 'density':
                self.form_lines_density = max(0, min(100, int(value)))
            elif control == 'smooth':
                self.form_lines_smooth = max(0, min(100, int(value)))
            elif control == 'opacity':
                self.form_lines_opacity = max(0, min(100, int(value)))
            self._refresh_form_lines()
        elif key == 'iris':
            hi = 360 if control == 'shift' else 100
            if control in ('shift', 'spread', 'flow', 'vivid', 'opacity'):
                setattr(self, f"iris_{control}", max(0, min(hi, int(value))))
            self._refresh_iridescence()
        elif key == 'toon':
            for k, _lab, lo, hi, _d, _tip in self._TOON_CONTROLS:
                if k == control:
                    if k == 'families' and int(value) != self.toon_families:
                        self.toon_overrides = {}    # other families: the picked colours no longer fit
                    setattr(self, f"toon_{k}", max(lo, min(hi, int(value))))
            self._refresh_toon()
        elif key == 'grain':
            lo, hi = (1, 40) if control == 'size' else (0, 100)
            if control in ('amount', 'size', 'colour'):
                setattr(self, f"grain_{control}", max(lo, min(hi, int(value))))
            self._refresh_grain()
        else:
            if control == 'detail':
                self.update_object_groups_detail(value)
            elif control == 'minsize':
                self.update_object_groups_min_size(value)
            elif control == 'colors':
                self.update_object_groups_colors(value)
            elif control == 'opacity':
                self.update_object_groups_opacity(value)

    def _on_effect_toggle(self, key, name, state):
        """An option checkbox was flipped in one of the panels."""
        if key == 'form_lines' and name == 'over_image':
            self.form_lines_over_image = bool(state)
            self._refresh_form_lines()
        elif key == 'toon' and name in ('numbers', 'lines'):
            setattr(self, f"toon_{name}", bool(state))
            self._refresh_toon()
        elif key == 'grain' and name == 'moving':
            self.grain_moving = bool(state)
        elif key in ('color_groups', 'object_groups') and name == 'numbers':
            attr = 'color_numbers' if key == 'color_groups' else 'object_numbers'
            setattr(self, attr, bool(state))
            self._settings.setValue(attr, bool(state))
            if getattr(self, self._EFFECT_ENABLED_ATTR[key], False):
                self.enhancement_cache.clear()
                self.scaled_cache.clear()
                if self.current_image:
                    self.display_image(self.current_image)
        elif key == 'value_filter':
            if name == 'numbers':
                self.value_numbers = bool(state)
                self._settings.setValue("value_numbers", self.value_numbers)
            elif name == 'link':
                self.value_link_palette = bool(state)
                self._settings.setValue("value_link_palette", self.value_link_palette)
                if self.value_link_palette:
                    self._values_to_palette(self.value_levels)
            self._redraw_values()

    def _redraw_values(self):
        if self.value_filter_enabled:
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            if self.current_image:
                self.display_image(self.current_image)

    def _values_to_palette(self, n):
        """Levels moved, linked: the palette's ◐ Values count follows."""
        self._settings.setValue("palette_value_steps", int(n))
        win = getattr(self, '_snap_palette_window', None)
        if win is not None:
            win.set_value_steps(int(n))

    def _values_from_palette(self, n):
        """The palette's ◐ Values count changed: Levels follow when linked."""
        if not self.value_link_palette or int(n) == self.value_levels:
            return
        self.value_levels = max(2, min(10, int(n)))
        win = self._effect_windows.get('value_filter') if hasattr(self, '_effect_windows') else None
        if win is not None:
            win.set_values({"levels": self.value_levels})
        self._redraw_values()

    def _on_effect_choice(self, key, mode):
        """A segmented mode button was clicked in one of the panels."""
        if key == 'edge_detection':
            self.set_edge_mode(mode)
        elif key == 'value_filter':
            if mode in ('true', 'luma') and mode != self.value_filter_mode:
                self.value_filter_mode = mode
                self._settings.setValue("value_filter_mode", mode)
                self._redraw_values()
        elif key == 'form_lines':
            self.set_form_lines_mode(mode)
        elif key == 'toon':
            if mode in ('free',) + tuple(self._TOON_HARMONIES) and mode != self.toon_harmony:
                self.toon_harmony = mode
                self._refresh_toon()
        elif key == 'object_groups':
            self.set_object_groups_mode(mode)
        elif key == 'grain':
            from random_image_viewer.drawing import noise
            if mode in noise.KINDS and mode != self.grain_kind:
                self.grain_kind = mode
                self._refresh_grain()

    def _on_effect_reset(self, key):
        """Reset button in a panel clicked."""
        if key == 'value_filter':
            self.value_filter_opacity = 100
            self.value_filter_enabled = False
            self.value_filter_mode = 'true'
            self.value_numbers = False
            self.value_link_palette = True
            for name, val in (("value_filter_mode", 'true'), ("value_numbers", False),
                              ("value_link_palette", True)):
                self._settings.setValue(name, val)
            try:
                self.value_levels = max(2, min(10, int(self._settings.value("palette_value_steps", 10))))
            except (TypeError, ValueError):
                self.value_levels = 4
            win = self._effect_windows.get('value_filter')
            if win is not None:
                win.set_choice('true')
                win.set_toggles({"numbers": False, "link": True})
        elif key == 'color_groups':
            self.color_groups_count = 8
            self.color_groups_field = 0
            self.color_groups_opacity = 100
            self.color_groups_enabled = False
            self._color_palette_cache.clear()
        elif key == 'form_lines':
            self.form_lines_density = 50
            self.form_lines_smooth = 45
            self.form_lines_opacity = 100
            self.form_lines_mode = "contour"
            self.form_lines_over_image = False
            self.form_lines_enabled = False
        elif key == 'iris':
            self._reset_iris()
        elif key == 'grain':
            self._reset_grain()
            win = self._effect_windows.get('grain')
            if win is not None:
                win.set_choice(self.grain_kind)
                win.set_toggles({"moving": self.grain_moving})
        elif key == 'toon':
            self.toon_enabled = False
            self._reset_toon()
            win = self._effect_windows.get('toon')
            if win is not None:
                win.set_toggles({"numbers": False, "lines": False})
        elif key == 'edge_detection':
            self.edge_sensitivity = 50
            self.edge_opacity = 100
            self.edge_mode = "white_on_black"
            self.edge_detection_enabled = False
        else:
            self.object_groups_detail = 45
            self.object_groups_min_size = 12
            self.object_groups_colors = 0
            self.object_groups_mode = "local"
            self.object_groups_opacity = 100
            self.object_groups_enabled = False
        self._sync_effect_window(key)
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if self.current_image:
            self.display_image(self.current_image)

    def _ensure_effect_window(self, key):
        """Lazy-create one effect panel and wire its signals."""
        win = self._effect_windows.get(key)
        if win is None:
            spec = self._effect_panel_spec(key)
            win = EffectWindow(spec["title"], spec["controls"],
                               choices=spec["choices"],
                               toggles=spec.get("toggles"),
                               reset_tip=spec["reset_tip"], parent=self,
                               buttons=spec.get("buttons"))
            win.button_clicked.connect(lambda name, k=key: self._on_effect_button(k, name))
            win.enable_toggled.connect(
                lambda checked, k=key: self._on_effect_enable(k, checked))
            win.value_changed.connect(
                lambda ctrl, val, k=key: self._on_effect_value(k, ctrl, val))
            # Each panel's segmented selector drives its own effect.
            win.choice_changed.connect(
                lambda mode, k=key: self._on_effect_choice(k, mode))
            win.toggle_changed.connect(
                lambda name, state, k=key: self._on_effect_toggle(k, name, state))
            win.reset_requested.connect(lambda k=key: self._on_effect_reset(k))
            win.closed.connect(lambda k=key: self._on_effect_window_closed(k))
            self._effect_windows[key] = win
        self._sync_effect_window(key)
        return win

    def _effect_panel_values(self, key):
        """Current slider values for one panel, as a {control: value} map."""
        if key == 'value_filter':
            return {"levels": self.value_levels,
                    "opacity": self.value_filter_opacity}
        if key == 'color_groups':
            return {"count": self.color_groups_count,
                    "field": self.color_groups_field,
                    "opacity": self.color_groups_opacity}
        if key == 'edge_detection':
            return {"sensitivity": self.edge_sensitivity,
                    "opacity": self.edge_opacity}
        if key == 'form_lines':
            return {"density": self.form_lines_density,
                    "smooth": self.form_lines_smooth,
                    "opacity": self.form_lines_opacity}
        if key == 'toon':
            return {c[0]: getattr(self, f"toon_{c[0]}") for c in self._TOON_CONTROLS}
        if key == 'iris':
            return {k: getattr(self, f"iris_{k}")
                    for k in ("shift", "spread", "flow", "vivid", "opacity")}
        if key == 'grain':
            return {k: getattr(self, f"grain_{k}") for k in ("amount", "size", "colour")}
        return {"detail": self.object_groups_detail,
                "minsize": self.object_groups_min_size,
                "colors": self.object_groups_colors,
                "opacity": self.object_groups_opacity}

    def _sync_effect_window(self, key):
        """Push state into a panel and light up its toolbar icon when active.

        The icon is checkable for panel visibility (like Curves), so an extra
        ring is what tells you the effect itself is running.
        """
        enabled = bool(getattr(self, self._EFFECT_ENABLED_ATTR[key], False))
        if not enabled:
            for row, effect in self._GROUP_ROW_EFFECT.items():
                if effect == key:
                    self._group_swatches_set(row, None)     # its numbered colours leave the palette
        btn = getattr(self, f"{key}_btn", None)
        if btn is not None:
            btn.setStyleSheet(
                "QToolButton { border: 1px solid #7aa2ff; border-radius: 4px; }"
                if enabled else "")
        win = self._effect_windows.get(key)
        if win is None:
            return
        win.set_enabled_state(enabled)
        win.set_values(self._effect_panel_values(key))
        if key == 'object_groups':
            win.set_choice(self.object_groups_mode)
        elif key == 'edge_detection':
            win.set_choice(self.edge_mode)
        elif key == 'form_lines':
            win.set_choice(self.form_lines_mode)
            win.set_toggles({"over_image": self.form_lines_over_image})
        elif key == 'toon':
            win.set_choice(self.toon_harmony)
            win.set_toggles({"numbers": self.toon_numbers, "lines": self.toon_lines})
        elif key == 'grain':
            win.set_choice(self.grain_kind)
            win.set_toggles({"moving": self.grain_moving})

    def _toggle_effect_window(self, key, checked):
        """Toggle an effect and its settings panel together from the toolbar.

        The icon is the effect's on/off switch as well as its panel button, so
        a single click turns the effect on and opens its controls. The panel's
        own \u2715 closes only the panel and leaves the effect running, and the
        Enable checkbox still toggles the effect with the panel open \u2014 handy
        for A/B while tuning.
        """
        enabled = bool(getattr(self, self._EFFECT_ENABLED_ATTR[key], False))
        if checked:
            self._show_effect_window(key)
            if not enabled:
                self._on_effect_enable(key, True)
        else:
            self._hide_effect_window(key)
            if enabled:
                self._on_effect_enable(key, False)

    def _show_effect_window(self, key):
        """Show one effect panel near its toolbar button on first open."""
        win = self._ensure_effect_window(key)
        if win.isVisible():
            win.raise_()
            return
        target = self._effect_window_pos.get(key)
        if target is None:
            btn = getattr(self, f"{key}_btn", None)
            if btn is not None:
                try:
                    target = btn.mapToGlobal(btn.rect().bottomLeft()) + QPoint(0, 4)
                except Exception:
                    target = None
        if target is not None:
            try:
                from PySide6.QtGui import QGuiApplication
                scr = QGuiApplication.screenAt(target) or QGuiApplication.primaryScreen()
                geom = scr.availableGeometry()
                w = win.sizeHint().width() or win.width() or 300
                h = win.sizeHint().height() or win.height() or 180
                x = max(geom.left(), min(target.x(), geom.right() - w))
                y = max(geom.top(), min(target.y(), geom.bottom() - h))
                win.move(x, y)
            except Exception:
                win.move(target)
        win.show()
        win.raise_()

    def _hide_effect_window(self, key):
        """Hide one effect panel; remember where it was."""
        win = self._effect_windows.get(key)
        if win is not None and win.isVisible():
            try:
                self._effect_window_pos[key] = win.pos()
            except Exception:
                pass
            win.hide()

    def _on_effect_window_closed(self, key):
        """Panel ✕ clicked: remember position and un-check the toolbar icon."""
        win = self._effect_windows.get(key)
        if win is not None:
            try:
                self._effect_window_pos[key] = win.pos()
            except Exception:
                pass
        btn = getattr(self, f"{key}_btn", None)
        if btn is not None:
            btn.blockSignals(True)
            btn.setChecked(False)
            btn.blockSignals(False)

    def update_value_filter_opacity(self, value):
        """Change how strongly the value filter is layered over the original."""
        try:
            value = int(value)
        except (TypeError, ValueError):
            return
        self.value_filter_opacity = max(0, min(100, value))
        if self.value_filter_enabled:
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            if self.current_image:
                self.display_image(self.current_image)

    def update_color_groups_opacity(self, value):
        """Change how strongly color groups is layered over the original."""
        try:
            value = int(value)
        except (TypeError, ValueError):
            return
        self.color_groups_opacity = max(0, min(100, value))
        if self.color_groups_enabled:
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            if self.current_image:
                self.display_image(self.current_image)

    def _refresh_form_lines(self):
        """Re-render only when the form-line effect is actually on."""
        if self.form_lines_enabled:
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            if self.current_image:
                self.display_image(self.current_image)

    def toggle_form_lines(self, checked):
        """Enable/disable the Form Lines effect."""
        self.form_lines_enabled = bool(checked)
        self._sync_effect_window('form_lines')
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if self.current_image:
            self.display_image(self.current_image)

    def _refresh_iridescence(self):
        """🦚 Re-render only when the iridescence is actually on."""
        if self.iris_enabled:
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            if self.current_image:
                self.display_image(self.current_image)

    def toggle_iridescence(self, checked):
        """🦚 Turn the iridescence (hue shift) on / off."""
        self.iris_enabled = bool(checked)
        self._sync_effect_window('iris')
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if self.current_image:
            self.display_image(self.current_image)

    def _refresh_toon(self):
        """🍭 Re-render only when the color rules are actually on."""
        if self.toon_enabled:
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            if self.current_image:
                self.display_image(self.current_image)

    def toggle_toon_colors(self, checked):
        """🍭 Turn the color rules on / off."""
        self.toon_enabled = bool(checked)
        self._sync_effect_window('toon')
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if self.current_image:
            self.display_image(self.current_image)

    def _reset_toon(self):
        """🍭 Sliders and toggles back to their defaults (on / off is left)."""
        for k, _lab, _lo, _hi, default, _tip in self._TOON_CONTROLS:
            setattr(self, f"toon_{k}", default)
        self.toon_numbers = False
        self.toon_lines = False
        self.toon_harmony = 'free'      # or one of _TOON_HARMONIES
        self.toon_overrides = {}        # family number (1 = darkest) -> '#rrggbb' picked by hand

    # -- 🎲 random palettes --------------------------------------------------

    def _on_effect_button(self, key, name):
        """One of an effect panel's extra buttons (see EffectWindow buttons)."""
        if key == 'toon' and name == 'dice':
            self._toon_roll_dice()
        elif key == 'toon' and name == 'gallery':
            self._toon_gallery_show()
        elif key == 'grain' and name == 'reseed':
            import random
            self.grain_seed = random.randrange(1, 1 << 30)
            if not self.grain_enabled:
                self._on_effect_enable('grain', True)
            else:
                self._refresh_grain()

    def _toon_set(self, harmony=None, variant=None):
        """🍭 Harmony / variant set from outside the panel (🎲, a preview): the
        panel follows, the effect is turned on if it was off, redrawn."""
        if harmony is not None:
            self.toon_harmony = harmony
        if variant is not None:
            self.toon_variant = max(0, min(99, int(variant)))
        if not self.toon_enabled:
            self.toggle_toon_colors(True)
        else:
            self._sync_effect_window('toon')
            self._refresh_toon()

    def _toon_roll_dice(self):
        """🎲 Another variant of this harmony, at random (never the one shown)."""
        import random as _random
        choices = [n for n in range(1, 100) if n != self.toon_variant]
        n = _random.choice(choices)
        self._toon_set(variant=n)
        self.status.showMessage(f"🎲 Color Rules: variant {n} - the same number gives it back", 3000)

    def _toon_gallery_show(self):
        """🎲 The random palette generator: the picture in nine random palettes."""
        from random_image_viewer.widgets.palette_gallery import PaletteGallery
        gal = self.__dict__.get('_toon_gallery')
        if gal is None:
            gal = self._toon_gallery = PaletteGallery(self)
            gal.chosen.connect(self._toon_gallery_pick)
            gal.reroll.connect(self._toon_gallery_deal)
        if not self._toon_gallery_deal():
            return
        if not gal.isVisible():
            win = self._effect_windows.get('toon')
            if win is not None and win.isVisible():
                gal.move(win.frameGeometry().topRight() + QPoint(8, 0))
            gal.show()
        gal.raise_()

    def _toon_gallery_source(self):
        """The picture the previews are made of, small."""
        path = self.current_image
        if not path or is_video_file(path) or is_animated_image(path):
            return None
        pic, _err = smart_load_pixmap(path, self._TOON_GALLERY_DIM)    # (AVIF ... too)
        if pic is None or pic.isNull():
            return None
        return pic.scaled(self._TOON_GALLERY_DIM, self._TOON_GALLERY_DIM,
                          Qt.KeepAspectRatio, Qt.SmoothTransformation)

    def _toon_gallery_deal(self):
        """🎲 A new batch: each a random harmony and variant, the picture
        through the color rules as now set otherwise (families, chroma, flat
        ...). The effect's own state - and its cache of the big picture's
        flattening - is left as it was. True when there was a picture."""
        import random as _random
        small = self._toon_gallery_source()
        if small is None:
            self.status.showMessage("🎲 Random palettes: open a still picture first", 4000)
            return False
        rng = _random.Random()
        modes = list(self._TOON_HARMONIES) + ['free']
        batch = []
        seen = set()
        while len(batch) < self._TOON_GALLERY_SIZE:
            cfg = (rng.choice(modes), rng.randint(1, 99))
            if cfg not in seen:
                seen.add(cfg)
                batch.append(cfg)
        kept = {k: self.__dict__.get(k) for k in ('toon_enabled', 'toon_harmony', 'toon_variant',
                                                  'toon_overrides', 'toon_numbers', '_toon_flat_kept',
                                                  '_toon_last_rows')}
        previews = []
        names = {'free': "Free", 'compl': "Opposites", 'triad': "Triad", 'analog': "Near",
                 'split': "Split", 'tetrad': "Quad"}
        self._fx_piece = True           # (the palette panel's rows stay the picture's)
        try:
            self.toon_enabled, self.toon_overrides, self.toon_numbers = True, {}, False
            for harmony, variant in batch:
                self.toon_harmony, self.toon_variant = harmony, variant
                out = self.apply_toon_colors(small)
                colours = list((self.__dict__.get('_toon_last_rows') or ([], []))[1])
                previews.append((out, colours, f"{names[harmony]} · variant {variant}"))
        finally:
            self._fx_piece = False
            for k, v in kept.items():
                if v is None:
                    self.__dict__.pop(k, None)
                else:
                    setattr(self, k, v)
        self._toon_gallery_batch = batch
        current = next((i for i, cfg in enumerate(batch)
                        if self.toon_enabled and cfg == (self.toon_harmony, self.toon_variant)), None)
        self._toon_gallery.set_previews(previews, current)
        return True

    def _toon_gallery_pick(self, index):
        """A preview clicked: its harmony and variant used on the picture."""
        batch = self.__dict__.get('_toon_gallery_batch') or []
        if 0 <= index < len(batch):
            harmony, variant = batch[index]
            self._toon_set(harmony, variant)
            self.status.showMessage(f"🍭 Color Rules: {harmony}, variant {variant}", 3000)

    # -- 💼 the color rules in a project -------------------------------------

    def _toon_state(self):
        """🍭 What a project keeps of the color rules: on / off, every slider,
        the harmony, the toggles and the colours picked by hand."""
        state = {'enabled': bool(self.toon_enabled), 'harmony': self.toon_harmony,
                 'numbers': bool(self.toon_numbers), 'lines': bool(self.toon_lines),
                 'picked': {str(k): v for k, v in sorted(self.toon_overrides.items())}}
        for k, *_rest in self._TOON_CONTROLS:
            state[k] = int(getattr(self, f"toon_{k}"))
        return state

    def _toon_restore(self, state):
        """🍭 The color rules as a project kept them (see _toon_state). None
        (a project saved before they were kept): as they are."""
        if not isinstance(state, dict):
            return
        self._reset_toon()
        for k, _lab, lo, hi, _d, _tip in self._TOON_CONTROLS:
            try:
                setattr(self, f"toon_{k}", max(lo, min(hi, int(state.get(k, getattr(self, f"toon_{k}"))))))
            except (TypeError, ValueError):
                pass
        harmony = state.get('harmony', 'free')
        self.toon_harmony = harmony if harmony in ('free',) + tuple(self._TOON_HARMONIES) else 'free'
        self.toon_numbers = bool(state.get('numbers', False))
        self.toon_lines = bool(state.get('lines', False))
        picked = {}
        for k, v in (state.get('picked') or {}).items():
            try:
                if QColor(v).isValid():
                    picked[int(k)] = QColor(v).name()
            except (TypeError, ValueError):
                pass
        self.toon_overrides = picked
        self.toon_enabled = bool(state.get('enabled', False))
        self._sync_effect_window('toon')
        self.enhancement_cache.clear()
        self.scaled_cache.clear()

    def _toon_pick_rule_colour(self, title, number, current):
        """🍭 A swatch double-clicked in the palette panel. On the 'to' row:
        pick that family's colour by hand (its hue and chroma - the value
        stays the picture's). On the 'from' row: that family back to the
        rules (its own colour picked by hand forgotten)."""
        if not getattr(self, 'toon_enabled', False):
            return
        if title.startswith(self._GROUP_ROW_TITLES['toon_from']):
            if self.toon_overrides.pop(int(number), None) is not None:
                self.status.showMessage(f"🍭 Family {number}: back to the rules", 3000)
                self._refresh_toon()
            return
        if not title.startswith(self._GROUP_ROW_TITLES['toon_to']):
            return
        from PySide6.QtWidgets import QColorDialog
        start = QColor(self.toon_overrides.get(int(number), current))
        picked = QColorDialog.getColor(start, self, f"🍭 Family {number}: its colour")
        if not picked.isValid():
            return
        self.toon_overrides[int(number)] = picked.name()
        self.status.showMessage(
            f"🍭 Family {number} → {picked.name()} (its values kept) · double-click its "
            f"'from' swatch to give it back to the rules", 5000)
        self._refresh_toon()

    def _reset_iris(self):
        self.iris_enabled = False
        self.iris_shift, self.iris_spread, self.iris_flow = 60, 35, 25
        self.iris_vivid, self.iris_opacity = 15, 100

    def _reset_grain(self):
        self.grain_enabled = False
        self.grain_amount, self.grain_size, self.grain_colour = 30, 1, 0
        self.grain_kind = 'film'
        self.grain_moving = True        # videos / GIFs: new grain every frame, as film
        self.grain_seed = 7

    def set_form_lines_mode(self, mode):
        """Set the form-line technique (contour/hatch/wrap)."""
        if mode not in ("contour", "hatch", "wrap"):
            return
        self.form_lines_mode = mode
        win = self._effect_windows.get('form_lines')
        if win is not None:
            win.set_choice(mode)
        self._refresh_form_lines()

    def update_edge_opacity(self, value):
        """Change how strongly the edge render is layered over the original."""
        try:
            value = int(value)
        except (TypeError, ValueError):
            return
        self.edge_opacity = max(0, min(100, value))
        if self.edge_detection_enabled:
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            if self.current_image:
                self.display_image(self.current_image)

    def update_object_groups_opacity(self, value):
        """Change how strongly object groups is layered over the original."""
        try:
            value = int(value)
        except (TypeError, ValueError):
            return
        self.object_groups_opacity = max(0, min(100, value))
        self._refresh_object_groups()

    # ───────────── Curves floating window ─────────────
    def _ensure_curves_window(self):
        """Lazy-create the curves window and wire its signals."""
        if self._curves_window is None:
            win = CurvesWindow(self)
            win.enable_toggled.connect(self.toggle_curves)
            win.channel_changed.connect(self.set_curves_channel)
            win.black_changed.connect(self.update_curves_black)
            win.white_changed.connect(self.update_curves_white)
            win.gamma_changed.connect(self.update_curves_gamma)
            win.opacity_changed.connect(self.update_curves_opacity)
            win.reset_requested.connect(self.reset_curves)
            win.closed.connect(self._on_curves_window_closed)
            self._curves_window = win
            # Push current state into the freshly created window
            win.set_channel(self.curves_channel)
            win.set_enabled_state(self.curves_enabled)
            self._sync_curves_sliders()
        return self._curves_window

    def _toggle_curves_window(self, checked):
        """Show/hide the curves window from the toolbar 📈 button."""
        if checked:
            self._show_curves_window()
        else:
            self._hide_curves_window()

    def _show_curves_window(self):
        """Show the floating curves panel near the 📈 button on first open."""
        win = self._ensure_curves_window()
        win.set_channel(self.curves_channel)
        win.set_enabled_state(self.curves_enabled)
        self._sync_curves_sliders()
        if win.isVisible():
            win.raise_()
            return
        target = self._curves_window_pos
        if target is None:
            btn = getattr(self, 'curves_btn', None)
            if btn is not None:
                try:
                    from PySide6.QtCore import QPoint
                    target = btn.mapToGlobal(btn.rect().bottomLeft()) + QPoint(0, 4)
                except Exception:
                    target = None
        if target is not None:
            try:
                from PySide6.QtGui import QGuiApplication
                scr = QGuiApplication.screenAt(target) or QGuiApplication.primaryScreen()
                geom = scr.availableGeometry()
                w = win.sizeHint().width() or win.width() or 280
                h = win.sizeHint().height() or win.height() or 180
                x = max(geom.left(), min(target.x(), geom.right() - w))
                y = max(geom.top(), min(target.y(), geom.bottom() - h))
                win.move(x, y)
            except Exception:
                win.move(target)
        win.show()
        win.raise_()

    def _hide_curves_window(self):
        """Hide the curves panel; remember its position."""
        win = getattr(self, '_curves_window', None)
        if win is not None and win.isVisible():
            try:
                self._curves_window_pos = win.pos()
            except Exception:
                pass
            win.hide()

    def _on_curves_window_closed(self):
        """Handle the window's ✕ button: remember pos and un-check toolbar button."""
        win = getattr(self, '_curves_window', None)
        if win is not None:
            try:
                self._curves_window_pos = win.pos()
            except Exception:
                pass
        if hasattr(self, 'curves_btn') and self.curves_btn is not None:
            self.curves_btn.blockSignals(True)
            self.curves_btn.setChecked(False)
            self.curves_btn.blockSignals(False)

    def toggle_value_filter(self, checked):
        """Enable/disable the posterize value filter."""
        self.value_filter_enabled = bool(checked)
        self._sync_effect_window('value_filter')
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if self.current_image:
            self.display_image(self.current_image)

    def update_value_levels(self, value):
        """Change the number of posterize tones (2-10). Does not auto-enable."""
        try:
            value = int(value)
        except (TypeError, ValueError):
            return
        self.value_levels = max(2, min(10, value))
        if self.value_link_palette:
            self._values_to_palette(self.value_levels)
        # Only need to re-render if the filter is currently on
        if self.value_filter_enabled:
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            if self.current_image:
                self.display_image(self.current_image)

    def toggle_color_groups(self, checked):
        """Enable/disable the Color Groups (palette quantization) effect."""
        self.color_groups_enabled = bool(checked)
        self._sync_effect_window('color_groups')
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if self.current_image:
            self.display_image(self.current_image)

    def update_color_groups_count(self, value):
        """Change the number of palette colours (2-32). Does not auto-enable."""
        try:
            value = int(value)
        except (TypeError, ValueError):
            return
        self.color_groups_count = max(2, min(32, value))
        self._color_palette_cache.clear()
        if self.color_groups_enabled:
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            if self.current_image:
                self.display_image(self.current_image)

    def update_color_groups_field(self, value):
        """Change the field-size pre-smoothing (0-20). Does not auto-enable."""
        try:
            value = int(value)
        except (TypeError, ValueError):
            return
        self.color_groups_field = max(0, min(20, value))
        self._color_palette_cache.clear()
        if self.color_groups_enabled:
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            if self.current_image:
                self.display_image(self.current_image)

    def _refresh_object_groups(self):
        """Re-render only when the object-group effect is actually on."""
        if self.object_groups_enabled:
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            if self.current_image:
                self.display_image(self.current_image)

    def toggle_object_groups(self, checked):
        """Enable/disable the Object Groups (cryptomatte-style) effect."""
        self.object_groups_enabled = bool(checked)
        self._sync_effect_window('object_groups')
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if self.current_image:
            self.display_image(self.current_image)

    def set_object_groups_mode(self, mode):
        """Set the Object Groups look (local/local_edges/id)."""
        if mode not in ("local", "local_edges", "id"):
            return
        self.object_groups_mode = mode
        win = self._effect_windows.get('object_groups')
        if win is not None:
            win.set_choice(mode)
        self._refresh_object_groups()

    def update_object_groups_detail(self, value):
        """Change the object detail level (0-100). Does not auto-enable."""
        try:
            value = int(value)
        except (TypeError, ValueError):
            return
        self.object_groups_detail = max(0, min(100, value))
        self._refresh_object_groups()

    def update_object_groups_colors(self, value):
        """🎨 Limit the objects to this many colours (0 or 1: each its own)."""
        try:
            value = int(value)
        except (TypeError, ValueError):
            return
        self.object_groups_colors = max(0, min(24, value))
        self._refresh_object_groups()

    def update_object_groups_min_size(self, value):
        """Change the minimum object size (0-100). Does not auto-enable."""
        try:
            value = int(value)
        except (TypeError, ValueError):
            return
        self.object_groups_min_size = max(0, min(100, value))
        self._refresh_object_groups()

    def toggle_edge_detection(self, checked):
        """Enable/disable the Canny edge-detection filter."""
        self.edge_detection_enabled = bool(checked)
        self._sync_effect_window('edge_detection')
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if self.current_image:
            self.display_image(self.current_image)

    def set_edge_mode(self, mode):
        """Set the edge-detection look (white_on_black/black_on_white/overlay)."""
        if mode not in ("white_on_black", "black_on_white", "overlay"):
            return
        self.edge_mode = mode
        win = self._effect_windows.get('edge_detection')
        if win is not None:
            win.set_choice(mode)
        if self.edge_detection_enabled:
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            if self.current_image:
                self.display_image(self.current_image)

    def update_edge_sensitivity(self, value):
        """Change edge sensitivity (0-100). Does not auto-enable."""
        try:
            value = int(value)
        except (TypeError, ValueError):
            return
        self.edge_sensitivity = max(0, min(100, value))
        if self.edge_detection_enabled:
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            if self.current_image:
                self.display_image(self.current_image)

    def update_contrast(self, value):
        self.contrast_value = value
        # Update toggle button state (block signals to prevent loops)
        if hasattr(self, 'contrast_toggle_btn') and self.contrast_toggle_btn is not None:
            self.contrast_toggle_btn.blockSignals(True)
            self.contrast_toggle_btn.setChecked(value != 50)
            self.contrast_toggle_btn.blockSignals(False)
        # Clear enhancement cache when settings change
        self.enhancement_cache.clear()
        self.scaled_cache.clear()  # Also clear scaled cache to force refresh
        self._update_enhancement_menu_states()
        self._redraw_soon()

    def update_gamma(self, value):
        self.gamma_value = value
        # Update toggle button state (block signals to prevent loops)
        if hasattr(self, 'gamma_toggle_btn') and self.gamma_toggle_btn is not None:
            self.gamma_toggle_btn.blockSignals(True)
            self.gamma_toggle_btn.setChecked(value != 0)  # Fixed: was checking != 50, should be != 0
            self.gamma_toggle_btn.blockSignals(False)
        # Clear enhancement cache when settings change
        self.enhancement_cache.clear()
        self.scaled_cache.clear()  # Also clear scaled cache to force refresh
        self._update_enhancement_menu_states()
        self._redraw_soon()

    def reset_enhancements(self):
        # Block signals to prevent triggering toggle functions during reset
        if hasattr(self, 'grayscale_slider') and self.grayscale_slider is not None:
            self.grayscale_slider.blockSignals(True)
            self.grayscale_slider.setValue(0)
            self.grayscale_slider.blockSignals(False)
        
        if hasattr(self, 'contrast_slider') and self.contrast_slider is not None:
            self.contrast_slider.blockSignals(True)
            self.contrast_slider.setValue(50)
            self.contrast_slider.blockSignals(False)
        
        if hasattr(self, 'gamma_slider') and self.gamma_slider is not None:
            self.gamma_slider.blockSignals(True)
            self.gamma_slider.setValue(0)
            self.gamma_slider.blockSignals(False)
        
        if hasattr(self, 'lut_strength_slider') and self.lut_strength_slider is not None:
            self.lut_strength_slider.blockSignals(True)
            self.lut_strength_slider.setValue(100)
            self.lut_strength_slider.blockSignals(False)
        
        if hasattr(self, 'lut_combo') and self.lut_combo is not None:
            self.lut_combo.blockSignals(True)
            self.lut_combo.setCurrentText("None")
            self.lut_combo.blockSignals(False)
        
        self.grayscale_value = 0
        self.contrast_value = 50
        self.gamma_value = 0
        self.current_lut = None
        self.current_lut_name = "None"
        self.lut_strength = 100
        self.value_filter_enabled = False
        self.value_levels = 4

        self.value_filter_opacity = 100

        # Reset Color Groups (palette quantization)
        self.color_groups_enabled = False
        self.color_groups_count = 8
        self.color_groups_field = 0
        self.color_groups_opacity = 100
        if hasattr(self, '_color_palette_cache'):
            self._color_palette_cache.clear()

        # Reset Object Groups (cryptomatte-style per-object flattening)
        self.object_groups_enabled = False
        self.object_groups_detail = 45
        self.object_groups_min_size = 12
        self.object_groups_colors = 0
        self.object_groups_mode = "local"
        self.object_groups_opacity = 100
        self.edge_opacity = 100
        self.form_lines_enabled = False
        self.form_lines_mode = "contour"
        self.form_lines_density = 50
        self.form_lines_smooth = 45
        self.form_lines_opacity = 100
        self.form_lines_over_image = False
        self._reset_iris()
        self._reset_grain()
        self.toon_enabled = False
        self._reset_toon()
        for key in ('value_filter', 'color_groups', 'object_groups',
                    'edge_detection', 'form_lines', 'iris', 'toon', 'grain'):
            self._sync_effect_window(key)

        # Reset Curves (classical RGB levels)
        self.curves_enabled = False
        self.curves_channel = "master"
        self.curves_black = {"master": 0, "r": 0, "g": 0, "b": 0}
        self.curves_white = {"master": 255, "r": 255, "g": 255, "b": 255}
        self.curves_gamma = {"master": 0, "r": 0, "g": 0, "b": 0}
        self.curves_opacity = 100
        win = getattr(self, '_curves_window', None)
        if win is not None:
            win.set_channel("master")
            win.set_enabled_state(False)
        self._sync_curves_sliders()

        # Update toggle button states (block signals to prevent loops)
        if hasattr(self, 'grayscale_toggle_btn') and self.grayscale_toggle_btn is not None:
            self.grayscale_toggle_btn.blockSignals(True)
            self.grayscale_toggle_btn.setChecked(False)
            self.grayscale_toggle_btn.blockSignals(False)
        
        if hasattr(self, 'contrast_toggle_btn') and self.contrast_toggle_btn is not None:
            self.contrast_toggle_btn.blockSignals(True)
            self.contrast_toggle_btn.setChecked(False)
            self.contrast_toggle_btn.blockSignals(False)
        
        if hasattr(self, 'gamma_toggle_btn') and self.gamma_toggle_btn is not None:
            self.gamma_toggle_btn.blockSignals(True)
            self.gamma_toggle_btn.setChecked(False)
            self.gamma_toggle_btn.blockSignals(False)
        
        # Clear all caches when resetting
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        
        # CRITICAL: Clear zoom optimization cache when resetting enhancements
        if hasattr(self, '_lut_process_cache'):
            self._lut_process_cache.clear()
        if hasattr(self, '_last_processed_image'):
            self._last_processed_image = None
        self._last_processed_has_lut = False
        self._update_enhancement_menu_states()
        if self.current_image:
            self.display_image(self.current_image)
