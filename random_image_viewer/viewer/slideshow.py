"""History, the slideshow's timer and time line, playing a folder as frames.

A part of the main window (RandomImageViewer inherits SlideshowMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import os
import random
import subprocess
import sys
import time

from PySide6.QtWidgets import QListWidgetItem
from PySide6.QtGui import QPixmap, QPainter
from PySide6.QtCore import Qt
from random_image_viewer.image_utils import load_thumbnail_pixmap
from random_image_viewer.services.frame_cache import FrameCache


class SlideshowMixin:
    def add_to_history(self, img_path):
        # If we've navigated back in history and now show a new random image,
        # remove all forward history.
        if self.history_index < len(self.history) - 1:
            self.history = self.history[:self.history_index + 1]
            self.history_list.clear()
            for path in self.history:
                self._add_history_item(path)
        # Only add if not duplicating last
        if not self.history or (self.history and self.history[-1] != img_path):
            self.history.append(img_path)
            self._add_history_item(img_path)
        self.history_index = len(self.history) - 1

    def _add_history_item(self, img_path):
        item = QListWidgetItem(os.path.basename(img_path))
        
        # Only create thumbnails if history panel is visible to improve performance
        if self.show_history_checkbox.isChecked() and self.history_list.isVisible():
            try:
                # Use faster thumbnail loading for large collections
                thumb = load_thumbnail_pixmap(img_path, 40)
                if thumb:
                    item.setIcon(thumb)
            except Exception:
                # Skip thumbnail on error to avoid slowdown
                pass
        
        item.setToolTip(img_path)
        item.setData(Qt.UserRole, img_path)
        self.history_list.addItem(item)
        
        # Only scroll to bottom if history panel is visible
        if self.show_history_checkbox.isChecked() and self.history_list.isVisible():
            self.history_list.scrollToBottom()

    def on_history_clicked(self, item):
        img_path = item.data(Qt.UserRole)
        if img_path:
            # Update history_index to match clicked item
            try:
                idx = self.history.index(img_path)
                self.history_index = idx
            except ValueError:
                self.history_index = len(self.history) - 1
            self.display_image(img_path)
            self.current_image = img_path
            self.update_image_info(img_path)
            self.set_status_path(img_path)
            if self._auto_advance_active:
                self.timer_remaining = self.timer_spin.value()
                self._update_ring()

    def toggle_history_panel(self, checked):
        self.history_list.setVisible(bool(checked))

    def update_timer_interval(self, value):
        self.timer_interval = value
        self.circle_timer.set_total_time(value)
        if self._auto_advance_active:
            self.timer_remaining = value
            self._update_ring()

    def toggle_timer(self, checked):
        self._auto_advance_active = bool(checked)
        self._reset_timer()

    def _auto_advance_has_content(self):
        """True when auto-advance has something to browse: an image playlist or
        an open document (PDF / EPUB / CBR)."""
        return bool(self.images
                    or getattr(self, '_pdf_doc', None)
                    or getattr(self, '_epub_doc', None)
                    or getattr(self, '_cbr_doc', None))

    def _auto_advance_next(self):
        """Advance one step for the auto-advance timer.

        For a standalone document (PDF / EPUB / CBR that is not part of a mixed
        playlist) this walks to the next page/spread and loops back to the first
        page at the end, so timed page-browsing keeps going. Otherwise it falls
        back to the normal image navigation (random or sequential)."""
        doc_pdf = getattr(self, '_pdf_doc', None)
        doc_epub = getattr(self, '_epub_doc', None)
        doc_cbr = getattr(self, '_cbr_doc', None)

        if (doc_pdf or doc_epub or doc_cbr) and not self._in_playlist():
            if doc_pdf:
                step = self._spread_count()
                nxt = self._pdf_page + step
                if nxt >= doc_pdf.page_count:
                    nxt = 0
                self.clear_lines()
                self._show_pdf_page(nxt)
            elif doc_cbr:
                step = self._spread_count()
                nxt = self._cbr_page + step
                if nxt >= doc_cbr.page_count:
                    nxt = 0
                self.clear_lines()
                self._show_cbr_page(nxt)
            else:  # EPUB
                nxt = self._epub_page + 1
                if nxt >= doc_epub.page_count:
                    nxt = 0
                self.clear_lines()
                self._show_epub_page(nxt)
            return

        # Images / mixed playlist: keep the existing mode-aware behavior.
        if self.random_mode:
            self.show_random_image()
        else:
            self._manual_next_image()

    def set_status_path(self, image_path):
        # For Windows, convert slashes and prepend file:///
        url = os.path.abspath(image_path)
        # Cross-platform file URL
        file_url = 'file:///' + url.replace("\\", "/") if os.name == "nt" else 'file://' + url
        display_name = os.path.basename(url)
        color = "#b7bcc1"
        self.path_label.setText(
            f'<a href="{file_url}" style="color: {color}; text-decoration: none;">{display_name}</a>'
        )
        self.path_label.setToolTip(url)
        self.path_label.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.path_label.setOpenExternalLinks(False)  # We'll handle clicks

    def open_in_explorer(self, file_url):
        path = file_url.replace('file:///', '') if os.name == "nt" else file_url.replace('file://', '')
        path = os.path.abspath(path)
        folder = os.path.dirname(path)
        if os.name == "nt":
            os.startfile(folder)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", folder])
        else:  # linux
            subprocess.Popen(["xdg-open", folder])

    def _reset_timer(self):
        if self._fps_mode:
            self.timer.stop()
            self.circle_timer.set_remaining_time(0)
            if self._auto_advance_active and self.images:
                self._start_frame_playback()
            else:
                self._stop_frame_playback()
            return
        self._stop_frame_playback()
        if self._auto_advance_active and self._auto_advance_has_content():
            self.timer.stop()
            self.timer_remaining = self.timer_spin.value()
            self.circle_timer.set_total_time(self.timer_spin.value())
            self._update_ring()
            self.timer.start()
            self._slideshow_line.wake()     # (the ring's wake came before the start)
        else:
            self.timer.stop()
            self.circle_timer.set_remaining_time(0)

    def _on_timer_tick(self):
        if not self._auto_advance_active or not self._auto_advance_has_content():
            self.timer.stop()
            self.circle_timer.set_remaining_time(0)
            return
        
        # A video / GIF that will advance itself keeps the countdown parked,
        # so a short interval can't cut a long clip short.
        if self._media_holds_auto_advance():
            self._update_ring()
            return

        # Don't decrease timer if paused
        if not self._timer_paused:
            self.timer_remaining -= 1
            if self.timer_remaining <= 0:
                if self._study_time_up():       # ◧⏱ the study session's last picture: over
                    return
                # Advance images or document pages (mode-aware).
                self._auto_advance_next()
                # Reset the countdown for the next page/image. Image paths
                # (_manual_next_image / show_random_image) also reset this, but
                # the document paths (_show_pdf_page etc.) do not — without this
                # the timer would fire every tick instead of every interval.
                self.timer_remaining = self.timer_spin.value()
                self._update_ring()
            else:
                self._update_ring()
        # If paused, just update the ring display
        else:
            self._update_ring()

    def toggle_timer_pause(self):
        """Toggle pause/resume state of the timer when it's active"""
        if self._auto_advance_active:
            self._timer_paused = not self._timer_paused
            self.circle_timer.set_paused(self._timer_paused)
            if self._fps_mode:
                self._on_frame_pause_changed()

            # Update tooltip to show current state
            if self._timer_paused:
                self.circle_timer.setToolTip("Timer Paused - Click to Resume")
            else:
                self.circle_timer.setToolTip("Timer Running - Click to Pause")

    def _update_ring(self):
        self.circle_timer.set_total_time(self.timer_spin.value())
        self.circle_timer.set_remaining_time(self.timer_remaining)
        line = getattr(self, '_slideshow_line', None)
        if line is not None:
            line.wake()

    def toggle_slideshow_line(self, on):
        """⏳ The slideshow's time line on / off (kept for next time)."""
        self._slideshow_line.set_enabled(on)
        self._settings.setValue("slideshow_line", bool(on))
        self.status.showMessage("⏳ Time line on: a thin line along the status bar fills over each "
                                "slideshow interval" if on else "⏳ Time line off", 3000)

    def _slideshow_total(self):
        """The slideshow's interval in seconds (the grid's ▶: a picture's whole
        turn, its flight included), or None with none running."""
        grid = getattr(self, '_thumb_grid', None)
        if grid is not None and grid.isVisible():
            ms = grid.slideshow_interval_ms()
            return ms / 1000.0 if ms else None
        spin = getattr(self, 'timer_spin', None)
        return float(max(1, spin.value())) if spin is not None else None

    def _slideshow_progress(self):
        """How much of the slideshow's interval has gone, 0..1 - smooth, the
        second under way counted in - or None with no show running (the ⚡
        timer in seconds, or the grid's ▶)."""
        grid = getattr(self, '_thumb_grid', None)
        if grid is not None and grid.isVisible():
            return grid.slideshow_progress()
        spin = getattr(self, 'timer_spin', None)
        if (spin is None or not self._auto_advance_active or self._fps_mode
                or not self.timer.isActive()):
            return None
        total = max(1, spin.value())
        gone = total - max(0, min(total, self.timer_remaining))
        if not self._timer_paused and not self._media_holds_auto_advance():
            left_ms = self.timer.remainingTime()
            if left_ms >= 0:
                gone += 1.0 - min(1000, left_ms) / 1000.0
        return max(0.0, min(1.0, gone / total))

    def toggle_sort_order(self, checked):
        """Toggle between random and alphabetical image order."""
        self.random_mode = checked
        if self.random_mode:
            self.sort_order_button.setToolTip("Order: Random")
            self.status.showMessage("Image order set to Random")
            # A film only plays in order: random goes back to seconds.
            if self._fps_mode:
                self.timer_unit_btn.setChecked(False)
        else:
            self.sort_order_button.setToolTip("Order: Alphabetical")
            self.status.showMessage("Image order set to Alphabetical")

    # ── Frame playback (⚡ in fps) ────────────────────────────────
    #
    # The folder's pictures, in alphabetical order, played as a film. Frames
    # are decoded ahead at screen size by a FrameCache; a precise timer shows
    # whichever frame the clock has reached. Only the cheap adjustments (LUT,
    # grayscale / contrast / gamma, curves, rotation / flips) run per frame;
    # pausing or stopping redraws the frame through the full display path,
    # with every effect, marks and full resolution.

    def toggle_fps_mode(self, checked):
        """Switch the slideshow box between seconds per picture and fps."""
        self._fps_mode = bool(checked)
        self.timer_unit_btn.setText("fps" if self._fps_mode else "s")
        self.timer_spin.setVisible(not self._fps_mode)
        self.fps_spin.setVisible(self._fps_mode)
        if self._fps_mode:
            self.timer_unit_btn.setToolTip(
                "Slideshow unit: fps — the folder's pictures play in alphabetical order "
                "as a film. Click for seconds per picture")
            if self.random_mode:
                self.sort_order_button.setChecked(False)
            self.status.showMessage(
                f"Film playback: ⚡ plays the pictures in order at {self.fps_spin.value()} fps", 4000)
        else:
            self.timer_unit_btn.setToolTip(
                "Slideshow unit: seconds per picture. Click for fps — plays the folder's "
                "pictures in alphabetical order as a film")
        self._timer_paused = False
        self.circle_timer.set_paused(False)
        self._reset_timer()

    def _on_fps_changed(self, fps):
        if self._frame_timer.isActive():
            # Re-time from the frame on screen so the speed changes, not the place.
            self._frame_anchor = (time.perf_counter(), self._frame_count)
            self._frame_timer.setInterval(max(1, int(1000 / fps / 2)))
            self._frame_cache.seek(self._frame_index, fps)

    def _frame_playback_active(self):
        return self._fps_mode and bool(self._frame_paths)

    def _frame_target_box(self):
        """Size to decode frames at: the canvas, turned with a 90° rotation."""
        box = self.image_label.size()
        if self.rotation_angle % 180 == 90:
            box = box.transposed()
        return box

    def _start_frame_playback(self):
        from random_image_viewer.services.thumbnails import PAGE_SEP, item_kind
        paths = [p for p in self.images if PAGE_SEP not in p and item_kind(p) == 'image']
        if not paths:
            self._stop_frame_playback()
            self.status.showMessage("Film playback: no pictures to play here", 3000)
            return
        # Start on the picture on screen, or the first one after it.
        start = 0
        current = self.current_image
        if current in paths:
            start = paths.index(current)
        elif current in self.images:
            pos = self.images.index(current)
            start = next((paths.index(p) for p in self.images[pos:] if p in paths), 0)

        # Leave any document / clip; frames paint straight onto the canvas.
        self._close_pdf()
        self._close_epub()
        self._close_cbr()
        self._stop_current_animation()
        self._stop_current_video()

        if self._frame_cache is None:
            self._frame_cache = FrameCache()
        self._frame_paths = paths
        self._frame_box = self._frame_target_box()
        self._frame_cache.reset(paths, self._frame_box, self.loop_media_enabled)
        self._frame_index = start
        self._frame_count = 0
        self._frame_shown_path = None
        self._frame_cache.seek(start, self.fps_spin.value())
        if not self._timer_paused:
            self._resume_frame_clock()
        # Paused: the first frame still shows once it is decoded.
        else:
            self.current_image = paths[start]
            self.display_image(paths[start])
            self._frame_shown_path = paths[start]

    def _resume_frame_clock(self):
        """(Re)start the film from the frame on screen."""
        self._frame_anchor = (time.perf_counter(), self._frame_count)
        # Tick at twice the frame rate so a frame is never shown a tick late.
        self._frame_timer.setInterval(max(1, int(1000 / self.fps_spin.value() / 2)))
        self._frame_timer.start()

    def _stop_frame_playback(self):
        """Stop the film and redraw the frame on screen at full quality."""
        was_playing = bool(self._frame_paths)
        self._frame_timer.stop()
        self._frame_paths = []
        self._frame_last_pixmap = None
        if self._frame_cache is not None:
            self._frame_cache.clear()
        if was_playing and self._frame_shown_path:
            self._show_frame_full_quality()
        self._frame_shown_path = None

    def _show_frame_full_quality(self):
        path = self.current_image
        if not path:
            return
        self.display_image(path)
        self.add_to_history(path)
        self.update_image_info(path)
        self.set_status_path(path)

    def _on_frame_pause_changed(self):
        if not self._frame_playback_active():
            return
        if self._timer_paused:
            self._frame_timer.stop()
            self._show_frame_full_quality()
            # Full quality is on screen now; the next tick must not re-sync to it.
            self._frame_shown_path = self.current_image
        else:
            self._resume_frame_clock()

    def _on_frame_tick(self):
        paths = self._frame_paths
        cache = self._frame_cache
        if not paths or cache is None:
            self._frame_timer.stop()
            return
        n = len(paths)
        loop = self.loop_media_enabled
        cache.set_loop(loop)

        # The viewer moved on its own (arrow keys, history): carry on from there.
        if self._frame_shown_path is not None and self.current_image != self._frame_shown_path:
            if self.current_image not in paths:
                self.timer_button.setChecked(False)
                return
            self._frame_index = paths.index(self.current_image)
            self._frame_shown_path = self.current_image
            self._frame_anchor = (time.perf_counter(), self._frame_count)
            cache.seek(self._frame_index, self.fps_spin.value())

        # The canvas changed size: decode at the new size from here on.
        box = self._frame_target_box()
        if box != self._frame_box:
            self._frame_box = box
            cache.reset(paths, box, loop)
            cache.seek(self._frame_index, self.fps_spin.value())

        fps = self.fps_spin.value()
        now = time.perf_counter()
        first = self._frame_shown_path is None
        if first:
            steps = 0                       # show the start frame itself
        else:
            t0, count0 = self._frame_anchor
            steps = count0 + int((now - t0) * fps) - self._frame_count
            if steps <= 0:
                return
            if steps > cache.ahead():
                # Far behind (the window was busy): don't leap, re-time instead.
                steps = 1
                self._frame_anchor = (now, self._frame_count + 1)
            if not loop:
                steps = min(steps, n - 1 - self._frame_index)
                if steps <= 0:
                    self.timer_button.setChecked(False)
                    self.status.showMessage("Film playback: end of the sequence (\U0001f501 loops it)", 4000)
                    return

        # Show the frame the clock has reached, or else the newest decoded one
        # before it (dropping frames to keep time). With none ready, hold and
        # re-time the film from here: a slow disk slows it down, never jumps it.
        for k in (range(steps, 0, -1) if steps else (0,)):
            index = (self._frame_index + k) % n
            image = cache.frame(index)
            if image is not None:
                break
        else:
            self._frame_anchor = (now, self._frame_count)
            return

        self._frame_index = index
        self._frame_count += k
        cache.seek(index, fps)
        if not image.isNull():              # unreadable file: skip the frame
            self._paint_sequence_frame(paths[index], image)
        self.current_image = self._frame_shown_path = paths[index]

        if now - self._frame_status_time > 0.25:
            self._frame_status_time = now
            self.set_status_path(paths[index])
            self.status.showMessage(
                f"▶ {os.path.basename(paths[index])} · {index + 1}/{n} · {fps} fps")

    def _paint_sequence_frame(self, path, image):
        pixmap = QPixmap.fromImage(image)
        if self.lut_enabled and self.current_lut and self.lut_strength > 0:
            pixmap = self._apply_lut_frame(pixmap)
        if self.grayscale_value > 0 or self.contrast_value != 50 or self.gamma_value != 0:
            pixmap = self.apply_fast_enhancements(pixmap.copy())
        if self.curves_enabled:
            pixmap = self.apply_curves(pixmap)
        if self.rotation_angle != 0 or self.flipped_h or self.flipped_v:
            pixmap = self._apply_cached_transforms(pixmap)
        # Zoom helpers measure against this, as with video frames.
        self.original_pixmap = pixmap
        self._frame_last_pixmap = pixmap
        self._show_sequence_pixmap(pixmap, path)

    def _show_sequence_pixmap(self, pixmap, path):
        """Fit *pixmap* to the canvas. A frame decoded at canvas size needs no
        rescale at 100 % zoom, only centring — one blit per frame."""
        size = self.image_label.size()
        if (self.image_label.zoom_factor == 1.0
                and pixmap.size().scaled(size, Qt.KeepAspectRatio) == pixmap.size()
                and self._picture_look() == (100, 'Normal') and self._picture_underlay() is None):
            final = QPixmap(size)
            self._fill_canvas(final)
            painter = QPainter(final)
            painter.drawPixmap((size.width() - pixmap.width()) // 2 + int(self.image_label.pan_offset_x),
                               (size.height() - pixmap.height()) // 2 + int(self.image_label.pan_offset_y),
                               pixmap)
            painter.end()
        else:
            final = self._scale_pixmap(pixmap, path)
        self.image_label.setPixmap(self._apply_fixed_overlays_to_pixmap(final))

    def _refit_sequence_frame(self):
        if self._frame_last_pixmap is not None and self._frame_shown_path:
            self._show_sequence_pixmap(self._frame_last_pixmap, self._frame_shown_path)
