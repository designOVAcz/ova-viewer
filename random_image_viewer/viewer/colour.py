"""Colour: the eyedropper, the snapped palette, the picker, the pen's colour.

A part of the main window (RandomImageViewer inherits ColourMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import time

from PySide6.QtWidgets import QApplication, QToolButton
from PySide6.QtGui import QPixmap, QPainter, QColor, QPen, QImage, QCursor
from PySide6.QtCore import Qt, QTimer, QSize, QRect, QPointF, QPoint
from random_image_viewer.widgets.image_label import ImageLabel
from random_image_viewer.widgets.color_snap_preview import ColorSnapPreview
from random_image_viewer.widgets.snapped_palette_window import SnappedPaletteWindow
from random_image_viewer.widgets.color_picker_popup import ColorPickerPopup
from random_image_viewer.widgets.floating_panel import FloatingPanel


class ColourMixin:
    def _shortcut_color_snap(self):
        """I: toggle the colour snap eyedropper, exactly like its button.

        Going through the button keeps its checked state, the tool exclusion
        and the status bar in step with a click, and a disabled button means
        the key does nothing either.
        """
        btn = getattr(self, 'color_snap_btn', None)
        if btn is not None and btn.isEnabled():
            btn.toggle()

    def _eyedropper_from_popup(self, on):
        """The colour picker's eyedropper button: the eyedropper tool on / off, as its
        own button (or I) would."""
        btn = getattr(self, 'color_snap_btn', None)
        if btn is not None and btn.isEnabled():
            btn.setChecked(bool(on))
        else:
            self._sync_popup_eyedropper()

    def _sync_popup_eyedropper(self):
        """The eyedropper went on / off: the picker's button and the Reference
        panel (picked from while it is on - viewer/reference.py) follow."""
        popup = self.__dict__.get('_color_popup')
        if popup is not None:
            popup.set_eyedropper_on(getattr(self, 'color_snap_mode', False))
        self._reference_eyedropper()

    def toggle_color_snap(self, checked):
        """Toggle the eyedropper color-snap tool.

        While active: cursor becomes a crosshair over the image; a floating
        preview swatch follows the mouse showing the (5×5 averaged) sampled
        color; left-click commits that color as the current line color.
        Mode stays active until toggled off.
        """
        self.color_snap_mode = bool(checked)
        if self.color_snap_mode:
            # The tool in hand goes back on after a pick (see commit_color_snap)
            self._tool_before_snap = next(
                (btn for btn in (getattr(self, name, None) for name in self._RETURN_TOOLS)
                 if btn is not None and btn.isChecked()), None)
            # Mutually exclude with all drawing tools
            self._deactivate_tools(keep='color_snap')
            if self._color_snap_preview is None:
                self._color_snap_preview = ColorSnapPreview(self)
            # Show floating palette panel (re-open if user previously closed it)
            self._show_snap_palette_window()
        else:
            if self._color_snap_preview is not None:
                self._color_snap_preview.hide()
            self._color_snap_last_label_pos = None
            self._color_snap_last_color = None
            # Cancel any pending debounced hover sample
            if hasattr(self, '_color_snap_hover_timer'):
                self._color_snap_hover_timer.stop()
            self._color_snap_pending_label_pos = None
            self._color_snap_pending_global_pos = None
            # NOTE: palette panel stays open — only the ✕ close button hides it.
            try:
                self._update_display_with_overlay()
            except Exception:
                pass
        self._sync_popup_eyedropper()
        self._update_cursor_and_status()

    def _disable_color_snap_silent(self):
        """Turn off color snap without triggering recursive toggle events."""
        if getattr(self, 'color_snap_mode', False):
            self.color_snap_mode = False
            btn = getattr(self, 'color_snap_btn', None)
            if btn is not None:
                btn.blockSignals(True); btn.setChecked(False); btn.blockSignals(False)
            if self._color_snap_preview is not None:
                self._color_snap_preview.hide()
            self._color_snap_last_label_pos = None
            self._color_snap_last_color = None
            # Cancel any pending debounced hover sample
            if hasattr(self, '_color_snap_hover_timer'):
                self._color_snap_hover_timer.stop()
            self._color_snap_pending_label_pos = None
            self._color_snap_pending_global_pos = None
            # NOTE: palette panel stays open — only the ✕ close button hides it.
        self._sync_popup_eyedropper()

    def _sample_color_at(self, display_x, display_y, radius=2):
        """Sample a (2*radius+1)² averaged colour from the on-screen image."""
        img = self._get_color_snap_source_image()
        if img is None:
            return None
        try:
            w, h = img.width(), img.height()
            cx = int(round(display_x)); cy = int(round(display_y))
            if not (0 <= cx < w and 0 <= cy < h):
                return None
            x0 = max(0, cx - radius); x1 = min(w - 1, cx + radius)
            y0 = max(0, cy - radius); y1 = min(h - 1, cy + radius)
            r_sum = g_sum = b_sum = n = 0
            for y in range(y0, y1 + 1):
                for x in range(x0, x1 + 1):
                    c = img.pixelColor(x, y)
                    r_sum += c.red(); g_sum += c.green(); b_sum += c.blue()
                    n += 1
            if n == 0:
                return None
            return QColor(r_sum // n, g_sum // n, b_sum // n)
        except Exception:
            return None

    def _gpu_screen_color(self, label_pos, radius=2):
        """🎮 _sample_screen_color from the GPU canvas while it is the display:
        the scene drawn there off screen and only the (2*radius+1)² pixels
        read back - the CPU's frame made again for it took ~40 ms of a Pick
        stroke's pen-down. A QColor, 'none' (nothing there), or None (the
        CPU's way then)."""
        gpu = self.__dict__.get('_gpu_canvas')
        if gpu is None or not hasattr(gpu, 'read_grab_box'):
            return None
        fbo = self._gpu_sample('all', as_texture=True)
        if fbo is None or fbo == 'blank':
            return None
        try:
            dpr = gpu.devicePixelRatioF() or 1.0
            cx, cy = int(label_pos.x() * dpr), int(label_pos.y() * dpr)
            img = gpu.read_grab_box(fbo, cx - radius, cy - radius, 2 * radius + 1, 2 * radius + 1)
            if img is None:
                return 'none'
            img = img.convertToFormat(QImage.Format_ARGB32)
            r_sum = g_sum = b_sum = n = 0
            for y in range(img.height()):
                for x in range(img.width()):
                    c = img.pixelColor(x, y)
                    if c.alpha() < 128:
                        continue
                    r_sum += c.red(); g_sum += c.green(); b_sum += c.blue()
                    n += 1
            return QColor(r_sum // n, g_sum // n, b_sum // n) if n else 'none'
        except Exception as e:
            print(f"🎮 eyedropper on the card failed, the CPU's frame: {e!r}")
            return None
        finally:
            gpu.free_grab(fbo)

    def _sample_screen_color(self, label_pos, radius=2):
        """The colour on screen under *label_pos* (label coords), averaged
        over (2*radius+1)² screen pixels.

        Reads the label's shown pixmap, so painted strokes, layers and
        fills count - the picture alone would give the colour under the
        paint (a grey canvas picks grey whatever was painted on it).
        Falls back to the picture when nothing is shown there.
        """
        label = getattr(self, 'image_label', None)
        picked = self._gpu_screen_color(label_pos, radius) if label is not None else None
        if picked is not None:
            if picked != 'none':
                return picked
            ox, oy = label._map_label_pos_to_display(label_pos)     # (nothing shown there: the picture)
            return None if ox is None else self._sample_color_at(ox, oy)
        pix = self._view_pixmap() if label is not None else None
        if pix is not None and not pix.isNull():
            try:
                key = pix.cacheKey()
                if getattr(self, '_color_snap_screen_key', None) != key:
                    self._color_snap_screen_image = pix.toImage().convertToFormat(
                        QImage.Format_ARGB32)
                    self._color_snap_screen_key = key
                img = self._color_snap_screen_image
                dpr = pix.devicePixelRatio() or 1.0
                off_x = (label.width() - pix.width() / dpr) / 2.0
                off_y = (label.height() - pix.height() / dpr) / 2.0
                cx = int((label_pos.x() - off_x) * dpr)
                cy = int((label_pos.y() - off_y) * dpr)
                w, h = img.width(), img.height()
                if 0 <= cx < w and 0 <= cy < h:
                    r_sum = g_sum = b_sum = n = 0
                    for y in range(max(0, cy - radius), min(h, cy + radius + 1)):
                        for x in range(max(0, cx - radius), min(w, cx + radius + 1)):
                            c = img.pixelColor(x, y)
                            if c.alpha() < 128:
                                continue
                            r_sum += c.red(); g_sum += c.green(); b_sum += c.blue()
                            n += 1
                    if n:
                        return QColor(r_sum // n, g_sum // n, b_sum // n)
            except Exception:
                pass
        ox, oy = label._map_label_pos_to_display(label_pos) if label is not None else (None, None)
        return None if ox is None else self._sample_color_at(ox, oy)

    def _get_color_snap_source_image(self):
        """The processed image as shown on screen, cached for cheap sampling.

        Samples come from ``original_pixmap`` — the full-resolution pixmap
        after LUT, curves, value filter, colour/object groups, edge detection
        and rotation — so the eyedropper picks the colour the user can see
        rather than the untouched file on disk. The cache is keyed on the
        pixmap itself, so any re-render (new image, effect change, opacity
        tweak) invalidates it automatically.
        """
        pix = getattr(self, 'original_pixmap', None)
        if pix is None or pix.isNull():
            self._color_snap_src_image = None
            self._color_snap_src_key = None
            return None
        try:
            key = pix.cacheKey()
            if (self._color_snap_src_image is not None
                    and self._color_snap_src_key == key):
                return self._color_snap_src_image
            self._color_snap_src_image = pix.toImage()
            self._color_snap_src_key = key
            return self._color_snap_src_image
        except Exception:
            self._color_snap_src_image = None
            self._color_snap_src_key = None
            return None

    def request_color_snap_hover_sample(self, label_pos, global_pos):
        """Debounced hover entry point called by ImageLabel.

        Stores pending positions and (re)starts the idle timer. Hides preview
        immediately so the user gets feedback that sampling is paused while
        the cursor is moving.
        """
        self._color_snap_pending_label_pos = label_pos
        self._color_snap_pending_global_pos = global_pos
        # Live: the swatch follows the cursor and shows the colour under it
        # as it moves (about 30 times a second; the last position is always
        # caught). Waiting for the cursor to rest first, it was never there
        # while looking for a colour.
        now = time.monotonic()
        if now - getattr(self, '_color_snap_live_t', 0.0) >= 0.033:
            self._color_snap_live_t = now
            self._color_snap_hover_timer.stop()
            self._on_color_snap_hover_timeout()
        else:
            self._color_snap_hover_timer.start(35)

    def _on_color_snap_hover_timeout(self):
        """Fired when cursor has been still long enough — sample + show preview."""
        if not self.color_snap_mode:
            return
        label_pos = self._color_snap_pending_label_pos
        global_pos = self._color_snap_pending_global_pos
        if label_pos is None or global_pos is None:
            return
        if not (hasattr(self, 'image_label') and self.image_label):
            return
        ox, oy = self.image_label._map_label_pos_to_display(label_pos)
        color = self._sample_screen_color(label_pos) if ox is not None else None
        if color is not None:
            self._update_color_snap_preview(global_pos, color, label_pos)
        elif self._color_snap_preview is not None and self._color_snap_preview.isVisible():
            self._color_snap_preview.hide()         # off the picture: nothing to show

    def _update_color_snap_preview(self, global_pos, color, label_point):
        """Reposition + recolor the floating preview swatch."""
        if not self.color_snap_mode or color is None:
            return
        if self._color_snap_preview is None:
            self._color_snap_preview = ColorSnapPreview(self)
        prev = self._color_snap_preview
        prev.set_color(color)
        prev.set_current(getattr(self, 'line_color', None))
        try:
            screen = self.screen() if hasattr(self, 'screen') else None
            screen_rect = screen.availableGeometry() if screen else None
        except Exception:
            screen_rect = None
        offset_x, offset_y = 18, 18
        x = int(global_pos.x()) + offset_x
        y = int(global_pos.y()) + offset_y
        if screen_rect is not None:
            if x + prev.width() > screen_rect.right():
                x = int(global_pos.x()) - offset_x - prev.width()
            if y + prev.height() > screen_rect.bottom():
                y = int(global_pos.y()) - offset_y - prev.height()
        prev.move(x, y)
        if not prev.isVisible():
            prev.show()
        self._color_snap_last_label_pos = label_point
        self._color_snap_last_color = color

    def commit_color_snap(self, color):
        """Commit a sampled color as current line color + add to saved palette."""
        if color is None:
            return
        if QApplication.keyboardModifiers() & Qt.AltModifier:
            self.set_second_color(color)        # Alt: the second colour
        else:
            self.set_line_color(color.name())
        self._add_to_snapped_palette(color.name())
        self._sync_color_popup()   # show the new swatch in a pinned picker
        btn = getattr(self, 'line_color_btn', None)
        if btn is not None:
            try:
                original_style = btn.styleSheet()
                pulse_style = (f"QToolButton {{ background-color: {color.name()}; "
                               f"border: 2px solid #ffcc00; }}")
                btn.setStyleSheet(pulse_style)
                QTimer.singleShot(180, lambda: btn.setStyleSheet(original_style))
            except Exception:
                pass
        # Back to the tool the eyedropper was picked up from, after this click
        # has been handled. With none, the eyedropper stays on for more picks.
        tool = getattr(self, '_tool_before_snap', None)
        if self.color_snap_mode and tool is not None:
            self._tool_before_snap = None
            QTimer.singleShot(0, lambda: tool.setChecked(True) if self.color_snap_mode else None)

    # ───────────── Snap palette (visible swatches) ─────────────
    def _palette_contains(self, hex_color):
        """Global dedup check: True if hex_color appears in any row."""
        h = (hex_color or "").lower()
        for row in self.snapped_rows:
            if h in row:
                return True
        return False

    def _add_to_snapped_palette(self, hex_color):
        """Append a hex color to the most-recent row (creates one if needed).

        Globally deduplicated — if the color already exists in any row, no-op.
        """
        if not hex_color:
            return
        h = hex_color.lower()
        if self._palette_contains(h):
            return
        if not self.snapped_rows:
            self.snapped_rows.append([])
        self.snapped_rows[-1].append(h)
        self._trim_snapped_palette()
        self._rebuild_snap_palette_ui()

    def _trim_snapped_palette(self):
        """At most SNAP_PALETTE_LINES lines of swatches (each line up to the
        panel's PER_LINE): past that the oldest colours make room."""
        per_line = SnappedPaletteWindow.PER_LINE

        def lines():
            return sum(-(-len(row) // per_line) for row in self.snapped_rows if row)

        while self.snapped_rows and lines() > self.SNAP_PALETTE_LINES:
            self.snapped_rows[0].pop(0)
            self.snapped_rows = [r for r in self.snapped_rows if r]

    def _remove_from_snapped_palette(self, hex_color):
        h = (hex_color or "").lower()
        for row in self.snapped_rows:
            if h in row:
                row.remove(h)
                break
        # Drop any rows that are now empty
        self.snapped_rows = [r for r in self.snapped_rows if r]
        self._rebuild_snap_palette_ui()

    def clear_snapped_palette(self):
        """Clear all saved palette swatches."""
        if not self.snapped_rows:
            return
        self.snapped_rows = []
        self._rebuild_snap_palette_ui()

    def add_harmony_to_palette(self, name, colours):
        """A colour harmony chosen in the palette panel (its wheel button): its
        colours as a new row - those the palette has already are not doubled.
        The row added."""
        new_row = []
        for c in colours or []:
            h = QColor(c).name().lower()
            if not self._palette_contains(h) and h not in new_row:
                new_row.append(h)
        if not new_row:
            self.status.showMessage(f"Color palette: {name} - all its colours are in the palette already", 4000)
            return []
        self.snapped_rows.append(new_row)
        self._trim_snapped_palette()
        self._rebuild_snap_palette_ui()
        self._show_snap_palette_window()
        self.status.showMessage(f"Color palette: {name} - {len(new_row)} colour(s) added as a row", 4000)
        return new_row

    def _rebuild_snap_palette_ui(self):
        """Push current snapped_rows into the floating palette window (if any)."""
        win = getattr(self, '_snap_palette_window', None)
        if win is not None:
            try:
                win.set_rows(self.snapped_rows)
            except Exception:
                pass

    def _ensure_snap_palette_window(self):
        """Lazy-create the floating palette window and wire its signals."""
        if self._snap_palette_window is None:
            win = SnappedPaletteWindow(self)
            win.swatch_clicked.connect(self._palette_swatch_clicked)
            win.group_swatch_double_clicked.connect(self._toon_pick_rule_colour)    # 🍭
            win.swatch_removed.connect(self._remove_from_snapped_palette)
            win.base_colour = lambda: QColor(self.line_color)       # the harmonies' colour: the brush's
            win.harmony_chosen.connect(self.add_harmony_to_palette)
            win.closed.connect(self._hide_snap_palette_window)
            win.drag_finished.connect(lambda: self._dock_dragged('palette'))
            try:
                win.set_value_steps(int(self._settings.value("palette_value_steps", 10)))
            except (TypeError, ValueError):
                pass
            win.values_changed.connect(lambda n: self._settings.setValue("palette_value_steps", int(n)))
            win.values_changed.connect(self._values_from_palette)      # ◑ Levels, when linked
            self._snap_palette_window = win
            QTimer.singleShot(0, self._push_group_swatches)            # 🎨 / 🧩 rows already made
        return self._snap_palette_window

    def _show_snap_palette_window(self):
        """Show the floating palette panel.

        If already visible, only refresh its contents — don't reposition
        it (preserves any user drag). If hidden, place at last remembered
        drag position, or below the 💉 button on first open.
        """
        win = self._ensure_snap_palette_window()
        try:
            win.set_rows(self.snapped_rows)
        except Exception:
            pass
        if win.isVisible():
            # Already on-screen — leave it where the user put it
            win.raise_()
            return
        if self._dock_state().get('palette'):
            # Docked: it goes to its place in the dock once shown.
            win.show()
            win.raise_()
            self._dock_place_soon()
            return
        # Decide position for first show / reopen after close
        target = self._snap_palette_window_pos
        if target is None:
            # First-time placement: just below the 💉 button on the toolbar
            btn = getattr(self, 'color_snap_btn', None)
            if btn is not None:
                try:
                    target = btn.mapToGlobal(btn.rect().bottomLeft())
                    from PySide6.QtCore import QPoint
                    target = target + QPoint(0, 4)
                except Exception:
                    target = None
        if target is not None:
            # Screen-edge clamp
            try:
                from PySide6.QtGui import QGuiApplication
                scr = QGuiApplication.screenAt(target)
                if scr is None:
                    scr = QGuiApplication.primaryScreen()
                geom = scr.availableGeometry()
                w = win.sizeHint().width() or win.width() or 200
                h = win.sizeHint().height() or win.height() or 60
                x = max(geom.left(), min(target.x(), geom.right() - w))
                y = max(geom.top(), min(target.y(), geom.bottom() - h))
                win.move(x, y)
            except Exception:
                win.move(target)
        win.show()
        win.raise_()

    def _hide_snap_palette_window(self):
        """Hide the floating palette panel; remember its current position."""
        win = getattr(self, '_snap_palette_window', None)
        if win is not None and win.isVisible():
            try:
                self._snap_palette_window_pos = win.pos()
            except Exception:
                pass
            win.hide()

    def _shown_picture_image(self):
        """The picture's part of the screen as a QImage - with everything
        painted on it - or None. The background around it is left out, so
        a zoomed-out picture does not fill the palette with that."""
        label = getattr(self, 'image_label', None)
        pix = self._view_pixmap() if label is not None else None
        src = getattr(self, 'original_pixmap', None)
        if pix is None or pix.isNull() or src is None or src.isNull():
            return None
        try:
            base = QSize(src.width(), src.height()).scaled(label.size(), Qt.KeepAspectRatio)
            zw, zh = base.width() * label.zoom_factor, base.height() * label.zoom_factor
            x0 = (label.width() - zw) / 2 + label.pan_offset_x
            y0 = (label.height() - zh) / 2 + label.pan_offset_y
            dpr = pix.devicePixelRatio() or 1.0
            off_x = (label.width() - pix.width() / dpr) / 2.0
            off_y = (label.height() - pix.height() / dpr) / 2.0
            rect = QRect(int((x0 - off_x) * dpr), int((y0 - off_y) * dpr),
                         int(zw * dpr), int(zh * dpr)).intersected(QRect(0, 0, pix.width(), pix.height()))
            if rect.width() < 2 or rect.height() < 2:
                return None
            return pix.copy(rect).toImage()
        except Exception:
            return None

    def extract_palette_from_image(self, image=None):
        """Auto-extract a small set of dominant colors from the current image -
        or from *image* (a QImage: the Reference panel's picture).

        Method: downscale image to ≤80px on the long edge, bin RGB into a
        4×4×4 cube (64 buckets), keep the top buckets by population, use the
        per-bucket average color. Cheap (~ms) and good enough for a UI palette.
        """
        # What is on screen - paint, layers and effects included; the picture
        # alone is only the canvas under them (a new sketch: all grey).
        if isinstance(image, QImage) and not image.isNull():
            img = image
        else:       # (a button's click hands its 'checked' here)
            img = self._shown_picture_image() or self._get_color_snap_source_image()
        if img is None:
            self.status.showMessage("Color palette: no image loaded")
            return
        try:
            # Downscale for speed
            target = 80
            w, h = img.width(), img.height()
            if max(w, h) > target:
                if w >= h:
                    sw = target; sh = max(1, int(h * target / w))
                else:
                    sh = target; sw = max(1, int(w * target / h))
                small = img.scaled(sw, sh, Qt.KeepAspectRatio, Qt.FastTransformation)
            else:
                small = img
            sw, sh = small.width(), small.height()
            # Bin into 4×4×4 cube — bucket key = (r>>6, g>>6, b>>6)
            buckets = {}  # key -> [r_sum, g_sum, b_sum, count]
            for y in range(sh):
                for x in range(sw):
                    c = small.pixelColor(x, y)
                    r, g, b = c.red(), c.green(), c.blue()
                    # Skip near-pure black/white to avoid filling palette with borders
                    if r + g + b < 30 or r + g + b > 735:
                        # Allow if image is dominated by them — still add later if needed
                        pass
                    key = ((r >> 6) << 4) | ((g >> 6) << 2) | (b >> 6)
                    bk = buckets.get(key)
                    if bk is None:
                        buckets[key] = [r, g, b, 1]
                    else:
                        bk[0] += r; bk[1] += g; bk[2] += b; bk[3] += 1
            if not buckets:
                self.status.showMessage("Color palette: no colors extracted")
                return
            # Sort by population desc, take top 6 — build a NEW ROW
            top = sorted(buckets.values(), key=lambda v: -v[3])[:6]
            new_row = []
            for r_sum, g_sum, b_sum, n in top:
                avg = QColor(r_sum // n, g_sum // n, b_sum // n)
                hex_color = avg.name().lower()
                if not self._palette_contains(hex_color) and hex_color not in new_row:
                    new_row.append(hex_color)
            if not new_row:
                self.status.showMessage("Color palette: no new colors to extract (all already in palette)")
                # Still show the panel so user sees existing palette
                self._show_snap_palette_window()
                return
            self.snapped_rows.append(new_row)
            # At most three lines of swatches: the oldest make room
            self._trim_snapped_palette()
            self._rebuild_snap_palette_ui()
            # Auto-show panel so user can see the new row
            self._show_snap_palette_window()
            self.status.showMessage(f"Color palette: extracted {len(new_row)} color(s) into new row")
        except Exception as e:
            print(f"extract_palette_from_image failed: {e}")
            self.status.showMessage("Color palette: extraction failed")

    def _update_cursor_and_status(self):
        """Update cursor and status message based on active drawing modes"""
        self.apply_tool_cursor()
        self._gpu_recheck()             # the GPU canvas on or off to suit the tool now in hand
        if getattr(self, 'eraser_mode', False):
            self.status.showMessage("Eraser: drag over lines/drawings to erase them (the image stays intact)")
        elif getattr(self, 'color_snap_mode', False):
            self.status.showMessage("Color Snap: hover over image or the Reference panel and click to pick a color (toggle button to exit)")
        elif self.free_draw_mode:
            self.status.showMessage("Free draw mode - Drag mouse to draw continuous lines")
        elif self.free_line_drawing_mode:
            if self.current_line_start is None:
                self.status.showMessage("Free line drawing mode - Click first point to start line")
            else:
                self.status.showMessage("Free line drawing mode - Click second point to complete line")
        elif self.line_drawing_mode and self.horizontal_line_drawing_mode:
            self.status.showMessage("Drawing mode active - Click to draw both vertical and horizontal lines")
        elif self.line_drawing_mode:
            self.status.showMessage("Vertical line drawing mode active - Click on image to draw vertical lines")
        elif self.horizontal_line_drawing_mode:
            self.status.showMessage("Horizontal line drawing mode active - Click on image to draw horizontal lines")
        elif getattr(self, 'fill_mode', None):
            pass        # the fill tool has just shown its own hint — keep it
        else:
            self.status.showMessage("")

    def apply_tool_cursor(self):
        """The canvas cursor for the active tool: brush ring for free draw,
        eraser ring, crosshair for the line / fill / snap tools, arrow with no
        tool. Also called after a pan, which shows a hand while dragging."""
        label = getattr(self, 'image_label', None)
        if label is None:
            return
        if getattr(self, 'eraser_mode', False):
            self._update_eraser_cursor()
        elif self.free_draw_mode:
            label.setCursor(self._brush_cursor())
        elif (getattr(self, 'color_snap_mode', False) or self.free_line_drawing_mode
                or self.line_drawing_mode or self.horizontal_line_drawing_mode
                or getattr(self, 'fill_mode', None) or self.crop_mode
                or getattr(self, 'select_mode', False) or self.mask_mode):
            label.setCursor(self._cross_cursor())
        else:
            label.setCursor(Qt.ArrowCursor)

    def _cross_cursor(self):
        """✛ The line / shape / select / snap tools' crosshair: a white line
        in a dark outline, so it shows on any background. Windows' own cross
        is drawn inverted - on the middle-grey canvas (128 -> 127) it was
        gone; so is any 'difference' cursor there. Two tones always differ
        from what is under one of them."""
        dpr = self.image_label.devicePixelRatioF() if hasattr(self, 'image_label') else 1.0
        kept = self.__dict__.get('_cross_cursor_kept')
        if kept is not None and kept[0] == dpr:
            return kept[1]
        edge, gap, arm = 25, 3.0, 9.0          # odd: a centre pixel
        pix = QPixmap(int(round(edge * dpr)), int(round(edge * dpr)))
        pix.setDevicePixelRatio(dpr)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.Antialiasing, True)
        c = edge / 2.0
        for colour, width in ((QColor(0, 0, 0, 215), 3.0), (QColor(255, 255, 255, 245), 1.2)):
            p.setPen(QPen(colour, width, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(c, c - gap), QPointF(c, c - gap - arm))
            p.drawLine(QPointF(c, c + gap), QPointF(c, c + gap + arm))
            p.drawLine(QPointF(c - gap, c), QPointF(c - gap - arm, c))
            p.drawLine(QPointF(c + gap, c), QPointF(c + gap + arm, c))
        # the exact point: a dot in the middle, dark-rimmed too
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 215))
        p.drawEllipse(QPointF(c, c), 1.6, 1.6)
        p.setBrush(QColor(255, 255, 255, 245))
        p.drawEllipse(QPointF(c, c), 0.7, 0.7)
        p.end()
        cursor = QCursor(pix)           # hot spot: the middle
        self._cross_cursor_kept = (dpr, cursor)
        return cursor

    def choose_line_color(self, anchor=None):
        """Drop the inline colour picker under the colour button.

        The platform dialog is modal and hides the picture behind it, which is
        no use when the colour you want is a response to what you are looking
        at. This one previews live onto the canvas as you drag, and offers the
        colours already snapped from images as one-click swatches.

        *anchor* (🎨 in PAINT): opened centred under that button instead -
        not where it was left pinned; docked, it stays on its edge.
        """
        popup = getattr(self, '_color_popup', None)
        if popup is None:
            popup = ColorPickerPopup(self)
            popup.color_picked.connect(self.apply_line_color)
            popup.enable_second(True)
            popup.set_second_color(self.second_color())
            popup.second_requested.connect(self._pick_second_from_popup)
            popup.swap_requested.connect(self.swap_colors)
            popup.second_picked.connect(self.set_second_color)
            popup.enable_eyedropper(True)
            popup.eyedropper_requested.connect(self._eyedropper_from_popup)
            popup.set_eyedropper_on(getattr(self, 'color_snap_mode', False))
            popup.enable_harmonies(True)
            popup.harmony_chosen.connect(self.add_harmony_to_palette)
            popup.fold_key = 'color_window_folded'      # (folded to its title row: kept)
            popup.folded_changed.connect(lambda _on: self._dock_place_soon())
            popup.set_anchor(getattr(self, 'line_color_btn', None))
            popup.drag_finished.connect(lambda: self._dock_dragged('color'))
            popup.snap_hook = self._color_snap_to_paint
            self._color_popup = popup
        # The button toggles: a second click puts the picker away again -
        # the same 🎨 that opened it. The other one (🎨 in PAINT / 🎨 in
        # DRAW) brings it over to itself instead: closing it from there
        # felt like that button did nothing.
        source = 'paint' if anchor is not None else 'draw'
        if popup.isVisible():
            opened = self.__dict__.get('_color_opened_from')     # None: not by a 🎨 (either closes it)
            if opened is not None and opened != source:
                popup.hide()                # (and open again below, at this button)
            else:
                if popup.is_pinned() and source == 'draw' and not self.__dict__.get('_color_paint_by_button'):
                    self._color_popup_pos = popup.pos()
                popup.hide()
                return
        self._color_opened_from = source
        self._sync_color_popup(force=True)
        popup.adjustSize()
        popup.set_anchor(anchor if anchor is not None else getattr(self, 'line_color_btn', None))
        if anchor is not None:
            # 🎨 in PAINT: under it, out of the dock (left there, it opened
            # on the window's edge, away from the button) - pinned, so a
            # stroke does not click it away; the button puts it away again
            state = self._dock_state()
            if state.get('color'):
                state['color'] = False
                self._save_dock_state()
            self._place_color_popup(popup, anchor, None, centred=True)
            under = self._color_under_paint(popup, 0)
            if under is not None and anchor is self.__dict__.get('paint_color_btn'):
                popup.move(under)
                self._color_on_paint = 0    # 🧲 stuck under PAINT, centred: follows it
                self._color_paint_by_button = True  # (put there by the button, not dragged)
            popup.show()
            popup.set_pinned(True)
            # (where 🎨 in DRAW opens it, _color_popup_pos, is left as it was)
            popup.raise_()
            self._dock_place()          # (the docks close up where it was)
            return
        if self.__dict__.get('_color_paint_by_button'):
            # 🎨 in PAINT put it under PAINT; 🎨 in DRAW opens it by DRAW
            # (stuck there by a drag of yours, it still goes back there)
            self._color_on_paint = None
            self._color_paint_by_button = False
        self._place_color_popup(popup, getattr(self, 'line_color_btn', None),
                                getattr(self, '_color_popup_pos', None))
        if self._color_on_paint is not None and not self._dock_state().get('color'):
            under = self._color_under_paint(popup, self._color_on_paint)
            if under is not None:
                popup.move(under)           # 🧲 left stuck under PAINT: back there
        popup.show()
        if self._dock_state().get('color'):
            popup.set_pinned(True)      # docked: it stays open on the edge
            self._dock_place()
        popup.raise_()

    def _color_under_paint(self, popup, dx):
        """Where *popup* (top-left, global) sits under PAINT with offset *dx*
        from centred; None when PAINT is not shown."""
        paint = getattr(self, '_panel_by_key', {}).get('PAINT')
        if paint is None or not paint.isVisible():
            return None
        top_left = paint.mapToGlobal(QPoint(0, 0))
        return QPoint(top_left.x() + (paint.width() - popup.width()) // 2 + int(dx),
                      top_left.y() + paint.height())     # (touching: no gap)

    def _color_snap_to_paint(self, pos):
        """The picker dragged to *pos* (global top-left; None: Shift held, no
        snapping): pulled under PAINT when near its bottom edge."""
        popup = self.__dict__.get('_color_popup')
        if popup is None:
            return pos
        popup._paint_snap = None
        if pos is None:
            return pos
        home = self._color_under_paint(popup, 0)
        if home is None:
            return pos
        paint = self._panel_by_key['PAINT']
        left = paint.mapToGlobal(QPoint(0, 0)).x()
        snap = self._COLOR_SNAP
        overlaps = pos.x() < left + paint.width() and pos.x() + popup.width() > left
        if not overlaps or abs(pos.y() - home.y()) > snap:
            return pos
        dx = pos.x() - home.x()
        for want in (0, left - home.x(), left + paint.width() - popup.width() - home.x()):
            if abs(dx - want) <= snap:      # centred, left edges, right edges lined up
                dx = want
                break
        popup._paint_snap = dx
        return QPoint(home.x() + dx, home.y())

    def _open_canvas_menu(self):
        """☰: the canvas's right-click menu, opened above the button."""
        label = getattr(self, 'image_label', None)
        btn = getattr(self, 'menu_btn', None)
        if label is None or btn is None:
            return
        # (opened upward from the status bar; Qt keeps it on the screen)
        at = btn.mapToGlobal(QPoint(btn.width(), 0))
        label.show_context_menu(QPoint(0, 0), at_global=at)

    def _show_color_box_for_painting(self, always=False):
        """Free draw picked up: open the colour picker beside it, pinned so
        the first stroke does not click it away. Left alone when already open,
        and not while the window is hidden or minimised. (*always*: kept for
        the callers - a new sketch, Studio on.)"""
        if not self.isVisible() or self.isMinimized():
            return
        popup = getattr(self, '_color_popup', None)
        if popup is not None and popup.isVisible():
            return
        # Shown without taking focus: the next press paints, and keys
        # (1-4, I ...) still reach this window.
        popup = getattr(self, '_color_popup', None)
        if popup is None:
            self.choose_line_color()
            popup = self._color_popup
            popup.hide()
        popup.setAttribute(Qt.WA_ShowWithoutActivating, True)
        try:
            self.choose_line_color()
        finally:
            popup.setAttribute(Qt.WA_ShowWithoutActivating, False)
        popup.set_pinned(True)
        self._color_opened_from = None      # (opened by itself: either 🎨 puts it away)
        self.activateWindow()

    def _snapped_colors(self):
        return [c for row in getattr(self, 'snapped_rows', []) for c in row]

    @staticmethod
    def _place_color_popup(popup, btn, pinned_pos, centred=False):
        """Put a colour picker under *btn* (*centred* on it, else from its
        left edge), kept on its screen."""
        if popup.is_pinned() and pinned_pos is not None:
            # A pinned picker comes back exactly where you left it.
            popup.move(pinned_pos)
        elif btn is not None:
            below = btn.height() + 4
            if centred:
                # (🎨 in PAINT: under the panel it sits in, clear of its edge)
                panel = btn.parentWidget().parentWidget() if btn.parentWidget() is not None else None
                if panel is not None and type(panel).__name__ == 'FloatingPanel':
                    below = btn.mapFrom(panel, QPoint(0, panel.height())).y() + 4
            x0 = (btn.width() - popup.width()) // 2 if centred else 0
            target = btn.mapToGlobal(QPoint(x0, below))
            try:
                from PySide6.QtGui import QGuiApplication
                screen = QGuiApplication.screenAt(target) or QGuiApplication.primaryScreen()
                geom = screen.availableGeometry()
                x = max(geom.left(), min(target.x(), geom.right() - popup.width()))
                y = max(geom.top(), min(target.y(), geom.bottom() - popup.height()))
                target = QPoint(x, y)
            except Exception:
                pass
            popup.move(target)

    def _sync_color_popup(self, force=False):
        """Mirror the current colour and snapped palette into the picker.

        Matters once it is pinned: the eyedropper, the quick-colour buttons and
        new palette entries all change colour behind its back, and a picker
        left open on the canvas has to keep showing the truth.
        """
        for knob in (self.__dict__.get('_jitter_knob'), self.__dict__.get('paint_color_btn'),
                     self.__dict__.get('_opacity_knob')):
            if knob is not None:
                knob.update()       # 🎲 / 🎨 their disc is the brush colour
        if self._canvas_popup is not None and self._canvas_popup.isVisible():
            self._canvas_popup.set_palette_colors(self._snapped_colors())
        popup = getattr(self, '_color_popup', None)
        if popup is None or (not force and not popup.isVisible()):
            return
        popup.set_color(self.line_color)
        popup.set_palette_colors(self._snapped_colors())

    def apply_line_color(self, color):
        """Adopt *color* as the line colour and refresh what depends on it."""
        if color is not None and color.isValid():
            self.line_color = QColor(color)
            # Preserve current transparency setting
            self.line_color.setAlpha(self.line_transparency)
            self._grad_node_colour(self.line_color)     # 🌈 a selected gradient node takes it too
            # Drive the edge-detection line color too (opaque copy)
            self.edge_color = QColor(color.red(), color.green(), color.blue())
            # Update button background to show selected color
            self.line_color_btn.setStyleSheet(f"QToolButton {{ background-color: {self.line_color.name()}; border: 1px solid #666; }}")
            for knob in (self.__dict__.get('_jitter_knob'), self.__dict__.get('paint_color_btn'),
                     self.__dict__.get('_opacity_knob')):
                if knob is not None:
                    knob.update()       # 🎲 / 🎨 their disc is the brush colour
            # Clear LUT cache since line appearance changed
            if hasattr(self, '_lut_process_cache'):
                self._lut_process_cache.clear()
            # Clear enhancement cache to force full redraw with new color
            self.enhancement_cache.clear()
            self.scaled_cache.clear()
            # Only re-render what actually follows the live colour. Every
            # mark - ruler lines, free lines, brush strokes, fills - carries
            # the colour it was made with, so it never needs redrawing here,
            # which keeps the picker responsive while you drag it.
            follows_live_color = (self._marks_follow_live_style()
                                  or self.edge_detection_enabled
                                  or self.form_lines_enabled)
            if self.current_image and follows_live_color:
                self.display_image(self.current_image)

    def pick_colour_under_mouse(self):
        """F8: the colour on screen under the mouse - anywhere, other windows
        too - as the brush colour."""
        from PySide6.QtGui import QCursor, QGuiApplication
        pos = QCursor.pos()
        screen = QGuiApplication.screenAt(pos) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.geometry()
        grab = screen.grabWindow(0, pos.x() - geo.x(), pos.y() - geo.y(), 1, 1).toImage()
        if grab.isNull() or grab.width() < 1:
            return
        self._on_synced_colour(QColor(grab.pixel(0, 0)), "🎨 Colour from the screen")

    def _on_synced_colour(self, colour, source="🎨 Colour from the screen"):
        """A colour from F8 (the screen): the brush colour, as a swatch
        click would make it. Mid-stroke it waits for the pen to lift (a stroke
        keeps one colour)."""
        if getattr(self, 'is_drawing_free_stroke', False) or getattr(self, 'is_drawing', False):
            self._synced_waiting = (QColor(colour), source)
            if not getattr(self, '_synced_retry', False):
                self._synced_retry = True
                QTimer.singleShot(120, self._apply_waiting_synced_colour)
            return
        self.set_line_color(QColor(colour).name())
        if getattr(self, 'free_draw_mode', False):
            self.apply_tool_cursor()        # the cursor's rim shows the new colour
        self.status.showMessage(f"{source}: {QColor(colour).name()}", 2000)

    def _apply_waiting_synced_colour(self):
        self._synced_retry = False
        waiting, self._synced_waiting = getattr(self, '_synced_waiting', None), None
        if waiting is not None:
            self._on_synced_colour(*waiting)

    # -- 🟥 the brush colour as a big floating square ---------------------------

    @property
    def line_color(self):
        return self._line_color

    @line_color.setter
    def line_color(self, colour):
        # Whatever sets the brush colour (picker, palette, eyedropper,
        # F8 ...), the floating swatch follows it.
        self._line_color = colour
        swatch = self.__dict__.get('_colour_swatch')
        if swatch is not None and swatch.isVisible():
            swatch.set_colour(colour)

    def colour_swatch_shown(self):
        swatch = self.__dict__.get('_colour_swatch')
        return swatch is not None and swatch.isVisible()

    def toggle_colour_swatch(self, on):
        """🟥 The current brush colour in a big, resizable floating square."""
        from random_image_viewer.widgets.colour_swatch_window import ColourSwatchWindow
        swatch = self.__dict__.get('_colour_swatch')
        if on:
            if swatch is None:
                swatch = self._colour_swatch = ColourSwatchWindow(self)
                swatch.closed.connect(lambda: self._settings.setValue("colour_swatch_open", False))
                swatch.moved_or_resized.connect(self._save_colour_swatch_place)
                geo = self._settings.value("colour_swatch_geometry")
                if geo:
                    swatch.restoreGeometry(geo)
                else:
                    origin = self.image_label.mapToGlobal(QPoint(0, 0))
                    swatch.move(origin.x() + self.image_label.width() // 2 - swatch.width() // 2,
                                origin.y() + 40)
            swatch.set_colour(self.line_color)
            swatch.show()
            swatch.raise_()
        elif swatch is not None:
            swatch.hide()
        self._settings.setValue("colour_swatch_open", bool(on))

    def _save_colour_swatch_place(self):
        swatch = self.__dict__.get('_colour_swatch')
        if swatch is not None and swatch.isVisible():
            self._settings.setValue("colour_swatch_geometry", swatch.saveGeometry())

    def set_line_color(self, color_hex):
        """Set line color from hex string (used by preset color buttons)"""
        self.line_color = QColor(color_hex)
        # Preserve current transparency setting
        self.line_color.setAlpha(self.line_transparency)
        self._grad_node_colour(self.line_color)     # 🌈 a selected gradient node takes it too
        # Drive the edge-detection line color too (opaque copy)
        self.edge_color = QColor(color_hex)
        # Update main color button background to show selected color
        self.line_color_btn.setStyleSheet(f"QToolButton {{ background-color: {self.line_color.name()}; border: 1px solid #666; }}")
        # Clear LUT cache since line appearance changed
        if hasattr(self, '_lut_process_cache'):
            self._lut_process_cache.clear()
        # Clear enhancement cache to force full redraw with new color
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        self._sync_color_popup()
        # Every mark carries its own colour, so only the edge / form-line
        # renders need a redraw here.
        follows_live_color = (self._marks_follow_live_style()
                              or self.edge_detection_enabled
                              or self.form_lines_enabled)
        if self.current_image and follows_live_color:
            self.display_image(self.current_image)
