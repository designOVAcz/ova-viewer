"""The window away / minimised, stale strokes, touch panning, autosave and recovery.

A part of the main window (RandomImageViewer inherits WindowStateMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import os
import sys
import time

try:
    import ctypes
    import ctypes.wintypes
except ImportError:
    ctypes = None

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt, QTimer
from random_image_viewer.image_utils import is_audio_file
from random_image_viewer.viewer.window_parts import Stroke, _PenProximityWatch, _StrokeEndWatch


class WindowStateMixin:
    # -- playback holds while the app is away ------------------------------

    def _is_away(self):
        """Minimised, or another program is in front (a small always-on-top
        helper beside this window does not count)."""
        if self.windowState() & Qt.WindowMinimized:
            return True
        if QApplication.applicationState() == Qt.ApplicationActive:
            return False
        return not self._foreground_is_topmost()

    def _sync_away(self):
        """Hold the slideshow, the video and the animated GIF while the app is
        away; pick up exactly what was held when it is back. Only what was
        running is resumed, so a clip or a show you paused yourself stays
        paused. Music plays on: it is for listening."""
        away = self._is_away()
        held = getattr(self, '_away_held', None)
        if away and held is None:
            held = {'media': self._pause_media_for_minimize(), 'timer': False, 'grid': False}
            music = self._music_playing()
            # The slideshow's countdown (or the film, in fps units) - not
            # under a song, which moves the list on by itself.
            if self._auto_advance_active and not self._timer_paused and not music:
                self.toggle_timer_pause()
                held['timer'] = True
            # The grid's slideshow and in-place clip hold too.
            held['grid'] = bool(self._grid_visible() and self._thumb_grid.hold_activity())
            self._away_held = held
        elif not away and held is not None:
            self._away_held = None
            if held['media']:
                self._resume_media_after_minimize()
            if held['timer'] and self._auto_advance_active and self._timer_paused:
                self.toggle_timer_pause()
            if held['grid'] and self._grid_visible():
                self._thumb_grid.release_activity()

    def _panel_windows(self):
        """The floating panels (colour, brush, layers, effects, curves,
        palette ...): visible tool windows owned by this window. They may sit
        outside it, but they belong to it."""
        found = []
        for w in QApplication.topLevelWidgets():
            if w is self or not w.isVisible() or w.windowType() != Qt.Tool:
                continue
            p = w.parentWidget()
            while p is not None and p is not self:
                p = p.parentWidget()
            if p is self:
                found.append(w)
        return found

    def _hide_panels_for_minimize(self):
        """Minimised: the panels go to the taskbar with the window instead of
        floating over other programs. Signals are held so hiding does not
        count as closing one (the buttons stay checked)."""
        panels = self._panel_windows()
        for w in panels:
            w.blockSignals(True)
            try:
                w.hide()
            finally:
                w.blockSignals(False)
        self._panels_hidden_by_minimize = panels
        preview = getattr(self, '_color_snap_preview', None)
        if preview is not None:
            preview.hide()

    # -- panels away while another program is in front --------------------

    def _on_app_state(self, state):
        """Another program came to the front (or Show desktop): the floating
        panels go too, instead of staying on top of it; back with this app.
        Checked a moment later, so a brief switch does not blink them."""
        if state == Qt.ApplicationActive:
            panels, self._panels_hidden_for_away = getattr(self, '_panels_hidden_for_away', []), []
            for w in panels:
                try:
                    w.show()
                except RuntimeError:
                    pass
            if panels:
                self._dock_place_soon()
            self._sync_away()
        else:
            QTimer.singleShot(300, self._hide_panels_if_away)
            QTimer.singleShot(300, self._sync_away)     # (a brief switch does not pause)

    def _hide_panels_if_away(self):
        if (QApplication.applicationState() == Qt.ApplicationActive
                or getattr(self, '_panels_hidden_for_away', None)
                or self.windowState() & Qt.WindowMinimized):
            return
        if self._foreground_is_topmost():
            return      # a small always-on-top helper (a colour palette ...): keep them
        panels = self._panel_windows()
        for w in panels:
            w.blockSignals(True)
            try:
                w.hide()
            finally:
                w.blockSignals(False)
        self._panels_hidden_for_away = panels
        preview = getattr(self, '_color_snap_preview', None)
        if preview is not None:
            preview.hide()

    @staticmethod
    def _foreground_is_topmost():
        """Windows: the window in front is an always-on-top one (palette
        apps, overlays) - used beside this one, not instead of it."""
        if sys.platform != 'win32':
            return False
        try:
            import ctypes
            user32 = ctypes.windll.user32
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return False
            return bool(user32.GetWindowLongW(hwnd, -20) & 0x00000008)     # WS_EX_TOPMOST
        except Exception:
            return False

    def _show_panels_after_minimize(self):
        """Restored: the panels hidden by the minimise come back where they were."""
        panels, self._panels_hidden_by_minimize = getattr(self, '_panels_hidden_by_minimize', []), []
        for w in panels:
            try:
                w.show()
            except RuntimeError:        # deleted meanwhile
                pass

    def _music_playing(self):
        """♪ A song (mp3, flac ...) is playing in the viewer."""
        label = getattr(self, 'image_label', None)
        return bool(label is not None and self.current_image and is_audio_file(self.current_image)
                    and self._video_playing and label.is_video_playing())

    def _pause_media_for_minimize(self):
        """Pause a running video/GIF. True if something was actually paused.
        Music is left playing: it is for listening, not watching - minimised,
        or behind the grid while the next song is chosen."""
        label = getattr(self, 'image_label', None)
        if label is None or self._music_playing():
            return False
        # The dub track follows the video's own state signal, so pausing the
        # picture silences the external audio with it.
        if self._video_playing and label.is_video_playing():
            label.video_toggle_play_pause()
            return True
        if label.is_animation_playing():
            label.gif_toggle_play_pause()
            return True
        return False

    def _resume_media_after_minimize(self):
        """Restart whatever :meth:`_pause_media_for_minimize` paused."""
        label = getattr(self, 'image_label', None)
        if label is None:
            return
        if self._video_playing and label._media_player is not None:
            if not label.is_video_playing():
                label.video_toggle_play_pause()
        elif label.is_animation_paused():
            label.gif_toggle_play_pause()

    def _stroke_really_down(self):
        """True while a pen or mouse is actually pressed - a stroke under
        way, not one only left marked as such."""
        if self._buttons_down():
            return True
        return time.monotonic() - getattr(self, '_pen_touch_time', 0.0) < 0.15

    def _buttons_down(self):
        """A mouse button (or the pen's tip, which Windows reports as the
        left button) really pressed now. Asked of Windows itself: Qt's own
        record (QApplication.mouseButtons) is kept from mouse events, and
        with the brush taking the pen's tablet events a release could leave
        it 'pressed' - two fingers then never panned until the brush was
        switched off (the pen a plain mouse again, the record put right)."""
        if sys.platform == 'win32':
            try:
                import ctypes
                state = ctypes.windll.user32.GetAsyncKeyState
                return any(state(vk) & 0x8000 for vk in (0x01, 0x02, 0x04))
            except Exception:
                pass
        return QApplication.mouseButtons() != Qt.NoButton

    def _end_stale_stroke(self):
        """A stroke / erase still marked under way with nothing pressed:
        finished now, as its release would have (see _StrokeEndWatch).
        True when one was ended."""
        if self._stroke_really_down():
            return False
        ended = False
        if getattr(self, 'is_drawing_free_stroke', False):
            try:
                self.end_free_draw_stroke()
            except Exception as e:
                print(f"Stale stroke end: {e}")
            self.is_drawing_free_stroke = False
            ended = True
        if getattr(self, 'is_erasing', False):
            try:
                self.end_erase_stroke()
            except Exception as e:
                print(f"Stale erase end: {e}")
            self.is_erasing = False
            ended = True
        if ended:
            print("Stroke left open (its release went elsewhere) - ended")
        return ended

    def _start_touch_pan(self):
        """Two fingers on a Wacom tablet's touch surface pan the zoomed
        picture, any direction (see widgets/wacom_touch.py: the driver itself
        only passes on vertical scrolling)."""
        try:
            from random_image_viewer.widgets.wacom_touch import WacomTwoFingerPan
            pan = WacomTwoFingerPan(self)
            why = pan.start()
        except Exception as e:
            why = str(e)
            pan = None
        if pan is None or why:
            print(f"Wacom two-finger pan: off ({why})")
            return
        pan.panned.connect(self._on_touch_pan)
        self._touch_pan = pan
        # The pen near the tablet (hovering or drawing): touch is a resting
        # hand then, not a gesture. Proximity events go to the application.
        self._pen_near = False
        self._pen_watch = _PenProximityWatch(self)
        QApplication.instance().installEventFilter(self._pen_watch)
        self._touch_pan_timer = QTimer(self)
        self._touch_pan_timer.setSingleShot(True)
        self._touch_pan_timer.setInterval(16)          # one redraw per frame, however many packets
        self._touch_pan_timer.timeout.connect(self._smart_zoom_display)
        print("Wacom two-finger pan: on")

    def _app_active(self):
        """This window, or one of its own (a floating panel - Brush, Colour,
        Layers ... - a dialog), has the focus: Ova is the program in use.
        Only this window counted, and once a panel was clicked (a brush
        tip picked) two fingers did nothing until the canvas was clicked."""
        if self.isActiveWindow():
            return True
        w = QApplication.activeWindow()
        while w is not None:
            if w is self:
                return True
            w = w.parentWidget()
        # The GPU canvas (brush mode) is a bare QWindow: with the pen on it,
        # it can hold the focus and no widget window counts as active - pan
        # was refused as if another program were in front, until the brush
        # was switched off (that hides it). Any window of ours in focus, or
        # the app active, is Ova in use.
        from PySide6.QtGui import QGuiApplication
        focus = QGuiApplication.focusWindow()
        gpu = self.__dict__.get('_gpu_canvas')
        if focus is not None and (focus is gpu or focus is getattr(self, '_gpu_view', None)):
            return True
        return QGuiApplication.applicationState() == Qt.ApplicationActive

    def _on_touch_pan(self, dx_mm, dy_mm):
        """Two fingers moved on the tablet: the picture follows them - at any
        zoom, 100 % and below too, in the plain view as in ◧ Studio."""
        label = getattr(self, 'image_label', None)
        if label is None or not self.current_image:
            return
        if not self._app_active():
            now = time.monotonic()
            if now - getattr(self, '_touch_pan_refused_t', 0.0) > 2.0:
                self._touch_pan_refused_t = now
                print("Two-finger pan held back: Ova is not the program in use")
            return
        # Painting: a wrist or palm on the tablet must not move the picture.
        # A stroke or erase under way, a button held, or the pen on the
        # tablet in the last moment - no touch pan. The pen only hovering
        # does not count: with the freehand tool on, the canvas follows a
        # hovering pen all the time (its cursor, its lean), and that alone
        # kept two fingers from ever panning while painting (the driver
        # already ignores a touch it takes for a resting hand).
        if ((getattr(self, 'is_drawing_free_stroke', False) or getattr(self, 'is_erasing', False))
                and time.monotonic() - getattr(self, '_pen_touch_time', 0.0) > self._TOUCH_PEN_QUIET_S):
            self._end_stale_stroke()        # marked under way, but the pen is long off: left open
        why = ('a stroke under way' if getattr(self, 'is_drawing_free_stroke', False)
               else 'an erase under way' if getattr(self, 'is_erasing', False)
               else 'a button pressed' if self._buttons_down()
               else 'the pen just on the tablet'
               if time.monotonic() - getattr(self, '_pen_touch_time', 0.0) < self._TOUCH_PEN_QUIET_S
               else None)
        if why is not None:
            now = time.monotonic()
            if now - getattr(self, '_touch_pan_refused_t', 0.0) > 2.0:
                self._touch_pan_refused_t = now
                print(f"Two-finger pan held back: {why}")
            return
        label.pan_offset_x += dx_mm * self._TOUCH_PAN_PX_PER_MM
        label.pan_offset_y += dy_mm * self._TOUCH_PAN_PX_PER_MM
        label._touch_pan_t = time.monotonic()
        if not self._touch_pan_timer.isActive():
            self._touch_pan_timer.start()

    def _start_safety(self):
        if self.__dict__.get('_safety_started'):
            return
        self._safety_started = True
        try:
            from random_image_viewer.services import safety
            safety.crash_log()
            self._hang_watch = safety.HangWatch()
            self._hang_watch.start()
            beat = self._beat_timer = QTimer(self)
            beat.setInterval(500)
            beat.timeout.connect(self._hang_watch.beat)
            beat.start()
            ended = safety.start_session()
            self._autosave_gap = self._AUTOSAVE_GAP_S
            timer = self._autosave_timer = QTimer(self)
            timer.setInterval(1500)
            timer.timeout.connect(self._autosave_tick)
            timer.start()
            files = safety.recoverable(ended)
            if files:
                QTimer.singleShot(800, lambda: self._offer_recovery(files))
            else:
                QTimer.singleShot(300, self._reopen_last_work)
        except Exception as e:
            print(f"🛟 Safety off: {e}")

    def _autosave_tick(self):
        """The painting into the recovery folder, when there is something
        new, the pen has rested a moment and nothing else is under way.

        Only a snapshot is taken here (project_file.snapshot: ms); it is
        written by a thread of its own. Written here, a big painting held
        the app 3-9 s every minute or two - just when the pen rested, as it
        does while picking another layer: the next stroke waited."""
        job = self.__dict__.get('_autosave_job')
        if job is not None:
            if job['thread'].is_alive():
                return                  # (one at a time)
            self._autosave_job = None
            self._autosave_finished(job)
        try:
            if (self.is_drawing_free_stroke or self.current_stroke or self.current_fill
                    or not self.current_image or not os.path.isfile(self.current_image)
                    or any(getattr(self, a, None) for a in ('_pdf_doc', '_epub_doc', '_cbr_doc'))):
                return
            card = self.__dict__.get('_progress_card')
            if card is not None and card.isVisible():
                return
            if not any(layer.has_content() for layer in self.layers):
                return
            sig = (self.current_image, self._marks_signature())
            if sig == self.__dict__.get('_autosaved_sig'):
                return
            now = time.monotonic()
            if (now - self.__dict__.get('_last_paint_t', 0.0) < self._AUTOSAVE_QUIET_S
                    or now - self.__dict__.get('_autosave_t', -1e9) < self._autosave_gap):
                return
            from random_image_viewer import project_file
            from random_image_viewer.services import safety
            import threading
            path = safety.recovery_path(self.current_image)
            t0 = time.perf_counter()
            snap = project_file.snapshot(self, thumbnail=False, patches=False)
            job = {'path': path, 'sig': sig, 'held_ms': (time.perf_counter() - t0) * 1000,
                   'error': None, 'took': None}
            self._autosave_t = time.monotonic()

            def write():
                if sys.platform == 'win32':
                    try:            # below the painting (THREAD_PRIORITY_BELOW_NORMAL)
                        import ctypes
                        k32 = ctypes.WinDLL('kernel32')
                        k32.GetCurrentThread.restype = ctypes.c_void_p
                        k32.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
                        k32.SetThreadPriority(k32.GetCurrentThread(), -1)
                    except Exception:
                        pass
                t = time.perf_counter()

                def painting():
                    # (read from this thread: plain attributes, a moment old at worst)
                    return bool(self.is_drawing_free_stroke or self.current_stroke
                                or time.monotonic() - self.__dict__.get('_last_paint_t', 0.0) < 1.5)
                try:
                    project_file.write_snapshot(snap, path, pause=painting)
                except Exception as e:
                    job['error'] = e
                job['took'] = time.perf_counter() - t
            job['thread'] = threading.Thread(target=write, name="autosave", daemon=True)
            job['thread'].start()
            self._autosave_job = job
        except Exception as e:
            self._autosave_t = time.monotonic()
            print(f"🛟 Autosave failed: {e}")

    def _autosave_finished(self, job):
        """A written autosave: noted (or why not)."""
        from random_image_viewer.services import safety
        if job['error'] is not None:
            print(f"🛟 Autosave failed: {job['error']}")
            return
        took = job['took'] or 0.0
        self._autosaved_sig, self._autosave_t = job['sig'], time.monotonic()
        # (in the background now, but still not more often than every ~30x its time)
        self._autosave_gap = max(self._AUTOSAVE_GAP_S, 30.0 * took)
        try:
            safety.prune_recovery()
        except Exception:
            pass
        print(f"🛟 Autosaved {os.path.basename(job['path'])} in {took:.2f} s "
              f"(in the background; the app held {job['held_ms']:.0f} ms)")

    def _offer_recovery(self, files):
        """The last session ended without closing: its newest painting
        offered back (the others in the recovery folder)."""
        from PySide6.QtWidgets import QMessageBox
        newest = files[0]
        when = time.strftime("%d.%m. %H:%M", time.localtime(os.path.getmtime(newest)))
        more = f"\n\n{len(files) - 1} more in the recovery folder." if len(files) > 1 else ""
        box = QMessageBox(self)
        box.setWindowTitle("Recover painting")
        box.setIcon(QMessageBox.Question)
        box.setText("Ova Viewer did not close properly last time.\n\n"
                    f"Open the painting saved at {when}?{more}\n\n"
                    "(Use 💼 Save as afterwards to keep it where you want.)")
        open_btn = box.addButton("Open it", QMessageBox.AcceptRole)
        folder_btn = box.addButton("Show folder", QMessageBox.ActionRole)
        box.addButton("Not now", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is open_btn:
            self.open_project(newest)
        elif box.clickedButton() is folder_btn:
            from PySide6.QtGui import QDesktopServices
            from PySide6.QtCore import QUrl
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(newest)))

    # -- the last painting, back at the next start (2027-01-02) ---------------
    #
    # "Forgot to save": a painting that was never saved as a project closed
    # with the app without a word, and was gone. Now the close writes it to the
    # recovery folder (as an autosave does), and the next start opens what the
    # app was closed with: the project, or that copy - still unsaved, so Save
    # asks where to keep it.

    def _note_last_work(self):
        """At a proper close: what the next start opens again - the project,
        or the never-saved painting written to the recovery folder now."""
        try:
            settings = self.__dict__.get('_settings')
            if settings is None or os.environ.get('OVA_NO_WELCOME') == '1':
                return
            settings.setValue("last_work", "")
            picture = self.current_image
            if (not picture or not os.path.isfile(picture)
                    or any(getattr(self, a, None) for a in ('_pdf_doc', '_epub_doc', '_cbr_doc'))
                    or not any(layer.has_content() for layer in self.layers)):
                return
            path = self._project_path
            if path and picture == getattr(self, '_project_picture', None) and os.path.isfile(path):
                settings.setValue("last_work", path)        # (saved, or its changes dropped on purpose)
                return
            from random_image_viewer import project_file
            from random_image_viewer.services import safety
            job = self.__dict__.get('_autosave_job')
            if job is not None:
                job['thread'].join()            # (one being written: finished first)
                self._autosave_job = None
                self._autosave_finished(job)
            path = safety.recovery_path(picture)
            sig = (picture, self._marks_signature())
            if sig != self.__dict__.get('_autosaved_sig') or not os.path.isfile(path):
                QApplication.setOverrideCursor(Qt.WaitCursor)
                try:
                    self.status.showMessage("\U0001F6DF Keeping the unsaved painting for the next start ...")
                    self.status.repaint()
                    project_file.write_snapshot(project_file.snapshot(self, thumbnail=False, patches=False), path)
                finally:
                    QApplication.restoreOverrideCursor()
            settings.setValue("last_work", path)
        except Exception as e:
            print(f"\U0001F6DF The last painting not kept for the next start: {e}")

    def _reopen_last_work(self):
        """At a start: the painting the app was closed with, again - unless it
        was started with a file, or this is switched off."""
        try:
            if os.environ.get('OVA_NO_WELCOME') == '1' or any(os.path.exists(a) for a in sys.argv[1:]):
                return
            if not self._settings.value("reopen_last_work", True, type=bool):
                return
            path = str(self._settings.value("last_work", "") or "")
            if not path or not os.path.isfile(path):
                return
            from random_image_viewer.services import safety
            unsaved = os.path.normcase(os.path.dirname(os.path.abspath(path))) == os.path.normcase(safety.recovery_dir())
            if not self.open_project(path):
                return
            if unsaved:
                # (not a project yet: Save asks where to keep it)
                self._project_path = None
                self._update_title()
                self.status.showMessage("\U0001F6DF Your last painting is back - it was not saved: "
                                        "\U0001F4BC Save keeps it where you want", 10000)
            else:
                self.status.showMessage(f"\U0001F4BC {os.path.basename(path)}: open again, as you left it", 6000)
        except Exception as e:
            print(f"\U0001F6DF The last painting not opened again: {e}")

    def _end_safety(self):
        """Closed properly: the session's lock goes, the watch stops."""
        try:
            from random_image_viewer.services import safety
            safety.end_session()
            watch = self.__dict__.get('_hang_watch')
            if watch is not None:
                watch.stop()
        except Exception:
            pass
