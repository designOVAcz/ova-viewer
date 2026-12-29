"""Video, animated GIF, subtitles, dub audio.

A part of the main window (RandomImageViewer inherits MediaMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import json
import os
import time

from PySide6.QtWidgets import QMenu
from PySide6.QtGui import QPixmap, QPainter, QColor, QFont, QImageReader, QImage, QFontMetrics
from PySide6.QtCore import Qt, QTimer, QRect, QRectF
from random_image_viewer.image_utils import (
    is_video_file,
    is_audio_file,
    find_subtitle_file,
    find_dub_audio_file,
    parse_srt,
)
from random_image_viewer.widgets.video_timeline import ThumbnailWorker


class MediaMixin:
    def _stop_current_animation(self):
        """Stop any currently playing animated GIF"""
        if hasattr(self, 'image_label') and self.image_label:
            self.image_label.stop_animation()

    def _resume_key(self, path):
        return os.path.normcase(os.path.abspath(path)) if path else None

    def _resume_positions(self):
        kept = self.__dict__.get('_resume_pos')
        if kept is None:
            try:
                raw = json.loads(str(self._settings.value("media_resume", "") or "{}"))
                kept = {str(k): int(v) for k, v in raw.items()}
            except Exception:
                kept = {}
            self._resume_pos = kept
        return kept

    def _note_media_position(self, path, pos_ms, dur_ms, save=False):
        """*path* played to *pos_ms* of *dur_ms*: kept to go on from (or let
        go: barely started, or finished). *save*: written to the settings."""
        key = self._resume_key(path)
        if key is None:
            return
        kept = self._resume_positions()
        changed = False
        if (pos_ms < self._RESUME_MIN_MS
                or (dur_ms > 0 and dur_ms - pos_ms < self._RESUME_END_MS)):
            changed = kept.pop(key, None) is not None
        else:
            kept.pop(key, None)             # (to the end: the newest last)
            kept[key] = int(pos_ms)
            changed = True
            while len(kept) > self._RESUME_KEEP:
                kept.pop(next(iter(kept)))
        if changed:
            self._resume_dirty = True
        if save and self.__dict__.get('_resume_dirty'):
            self._resume_dirty = False
            try:
                self._settings.setValue("media_resume", json.dumps(kept))
            except Exception as e:
                print(f"⏯ resume positions not saved: {e!r}")

    def _resume_from_last(self, path, player):
        """⏯ Seek *player* to where *path* was left, once it has loaded."""
        pos = self._resume_positions().get(self._resume_key(path))
        if not pos:
            return
        done = {'seeked': False}

        def go(*_a):
            if done['seeked']:
                return
            try:
                dur = player.duration()
                if dur <= 0 or not player.isSeekable():
                    return      # (not loaded / not seekable yet: the next change)
            except RuntimeError:
                return
            done['seeked'] = True
            if pos >= dur - self._RESUME_END_MS:
                return
            player.setPosition(int(pos))

            def check(tries=[0]):
                # (a seek sent while the backend still opened the file was
                # dropped and it played from the top: sent again)
                try:
                    if player.position() < pos - 1500 and tries[0] < 3:
                        tries[0] += 1
                        player.setPosition(int(pos))
                        QTimer.singleShot(300, check)
                except RuntimeError:
                    pass
            QTimer.singleShot(300, check)
            m, s = divmod(int(pos) // 1000, 60)
            h, m = divmod(m, 60)
            at = f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
            self.status.showMessage(f"⏯ Going on from {at}, where you left it — "
                                    "drag the timeline to the start to begin again", 5000)
        try:
            player.durationChanged.connect(go)
            player.mediaStatusChanged.connect(go)
            player.seekableChanged.connect(go)
        except RuntimeError:
            pass

    def _stop_current_video(self):
        """Stop any currently playing video"""
        if hasattr(self, 'image_label') and self.image_label:
            player = getattr(self.image_label, '_media_player', None)
            # (by the player's own file: when another one is opened,
            # current_image is that one already)
            playing = self.__dict__.get('_media_path')
            if player is not None and playing:
                try:        # ⏯ where it was left, kept (see _note_media_position)
                    self._note_media_position(playing, player.position(),
                                              player.duration(), save=True)
                except RuntimeError:
                    pass
            self._media_path = None
            self.image_label.stop_video()
        self._video_playing = False
        # Clear subtitle state
        self._subtitle_cues = []
        self._subtitle_starts = []
        self._subtitle_path = None
        self._current_subtitle_text = ""
        self._sidecar_subs = None
        self._embedded_subs = []
        self._embedded_sub = -1
        self._video_last_scaled = None
        if hasattr(self, '_video_controls_widget'):
            self._video_controls_widget.hide()
        if hasattr(self, '_video_overlay'):
            self._video_overlay.deactivate()

    def _display_video(self, img_path):
        """Display a video with full enhancement/LUT/zoom support.

        QMediaPlayer + QVideoSink drive frame timing; each frame is
        processed through the normal enhancement pipeline before display.
        """
        self._gpu_make_way()
        self._stop_current_animation()
        self._stop_current_video()
        self._video_pending = None      # (a frame of the last video waiting: not shown on this one)

        self.current_image = img_path
        self._video_playing = True
        self._media_path = img_path     # (what the player plays: current_image moves on first)

        # Load a sibling .srt / .vtt subtitle file if one exists (same base name)
        self._load_subtitles_for(img_path)

        if self.image_label.start_video(img_path):
            self.update_image_info(img_path)
            self.set_status_path(img_path)
            # Wire up player signals to toolbar controls
            player = self.image_label._media_player
            if player and hasattr(self, '_video_controls_widget'):
                try:
                    player.durationChanged.connect(self._on_video_duration_changed)
                    player.positionChanged.connect(self._on_video_position_changed)
                    player.playbackStateChanged.connect(self._on_video_state_changed)
                    player.mediaStatusChanged.connect(self._on_video_media_status)
                    player.errorOccurred.connect(
                        lambda _err, msg, p=img_path: self._on_video_error(p, msg))
                    # 💬 subtitles built into the video (an mkv's tracks)
                    player.tracksChanged.connect(
                        lambda pl=player: self._on_video_tracks_changed(pl))
                    sink = getattr(self.image_label, '_video_sink', None)
                    if sink is not None:
                        sink.subtitleTextChanged.connect(
                            lambda text, pl=player: self._on_embedded_subtitle(pl, text))
                    # ⏯ where it was left last time: back there once it loads
                    self._resume_from_last(img_path, player)
                except RuntimeError:
                    pass
                self._video_controls_widget.show()
                # Apply stored volume/mute
                self.image_label.video_set_volume(self._video_volume)
                self.image_label.video_set_muted(self._media_muted())
                # Activate the floating overlay
                if hasattr(self, '_video_overlay'):
                    self._video_overlay.activate(self._video_volume, self._media_muted())
            if is_audio_file(img_path):
                # ♪ No frames will come: the card is the picture (zoom, effects
                # and the paused redraw all work on it as on a video frame).
                self.original_pixmap = self._audio_card(img_path)
                self._show_video_frame()
            # Announce a dub track last: update_image_info posts its own status
            # message, which would otherwise bury this one.
            if self.image_label.has_dub_audio():
                self._on_dub_audio_started(self.image_label.dub_audio_path())
        else:
            self._video_playing = False

    def _on_video_frame_changed(self, video_frame):
        """Called by QVideoSink on every new video frame.

        Converts the frame to a pixmap and runs it through the same
        enhancement / LUT / rotation / zoom pipeline used for GIF frames.
        Implements frame throttling to avoid overloading the enhancement pipeline.
        """
        if video_frame is None or not video_frame.isValid():
            return
        if is_audio_file(self.current_image):
            return      # ♪ a song's cover comes as a "frame": the card shows it already
        # Only the newest frame is ever worked on. A 4K frame takes ~58 ms
        # here (converting it ~28, the pixmap ~11, scaling ~9) - more than
        # the 33 ms between frames at 30 fps - and every frame queued was
        # worked through in turn: the backlog grew, the video crawled and the
        # app stalled for seconds. Now a frame coming while one is under way
        # only replaces the waiting one, and the app answers in between.
        self._video_pending = video_frame
        self._pump_video_frames()

    def _pump_video_frames(self):
        """The newest waiting frame shown at the next turn of the event loop
        (the input, the controls answered first); ones that come meanwhile
        only replace it. (Converting it off the app's thread does not work:
        QVideoFrame.toImage waits for the app's thread there; OpenCV's own
        NV12 conversion is BT.601 only, and a 709 one made with it was
        slower than Qt's, ~170 ms at 4K.)"""
        if self.__dict__.get('_video_take_due'):
            return                      # (the newest waits; older ones were dropped)
        self._video_take_due = True
        QTimer.singleShot(0, self._take_pending_video_frame)

    def _take_pending_video_frame(self):
        self._video_take_due = False
        video_frame, self._video_pending = self.__dict__.get('_video_pending'), None
        if (video_frame is None or not video_frame.isValid() or not getattr(self, '_video_playing', False)
                or is_audio_file(self.current_image)):
            return
        image = video_frame.toImage()
        if not image.isNull():
            self._take_video_image(image)

    def _take_video_image(self, image):
        """A video frame's image through the effects and onto the screen."""
        # Frame throttling: skip frames if processing can't keep up
        import time as _time
        now = _time.monotonic()
        if hasattr(self.image_label, '_video_last_frame_time'):
            elapsed = now - self.image_label._video_last_frame_time
            if elapsed < 0.020:  # cap at ~50 fps for processing
                return
        self.image_label._video_last_frame_time = now
        self._video_raw_frame = image       # 🎞 as decoded: Paint over this frame takes it

        frame_pixmap = QPixmap.fromImage(image)
        if frame_pixmap.isNull():
            return

        # --- Apply LUT via fast pre-built table ---
        if self.lut_enabled and self.current_lut and self.lut_strength > 0:
            frame_pixmap = self._apply_lut_frame(frame_pixmap)

        # --- Apply enhancements (grayscale / contrast / gamma) ---
        if self.grayscale_value > 0 or self.contrast_value != 50 or self.gamma_value != 0:
            frame_pixmap = self.apply_fast_enhancements(frame_pixmap.copy())

        # --- Apply curves (classical RGB levels) ---
        if self.curves_enabled:
            frame_pixmap = self.apply_curves(frame_pixmap)

        # --- Apply iridescence (hue shift) ---
        if self.iris_enabled:
            frame_pixmap = self.apply_iridescence(frame_pixmap)
        if self.toon_enabled:
            frame_pixmap = self.apply_toon_colors(frame_pixmap)

        # --- Apply value filter (posterize) ---
        if self.value_filter_enabled:
            frame_pixmap = self.apply_value_filter(frame_pixmap)

        # --- Apply color groups (palette quantization) ---
        if self.color_groups_enabled:
            frame_pixmap = self.apply_color_groups(frame_pixmap)

        # --- Apply object groups (cryptomatte-style per-object flattening) ---
        if self.object_groups_enabled:
            frame_pixmap = self.apply_object_groups(frame_pixmap)

        # --- Apply form lines (cross-contour line work) ---
        if self.form_lines_enabled:
            frame_pixmap = self.apply_form_lines(frame_pixmap)

        # --- Apply edge detection (plane changes) ---
        if self.edge_detection_enabled:
            frame_pixmap = self.apply_edge_detection(frame_pixmap)
        # --- 🎞 Noise, last: a moving grain on a playing film ---
        if self.grain_enabled:
            frame_pixmap = self.apply_grain(frame_pixmap, frame=True)

        # --- Apply rotation / flips ---
        if self.rotation_angle != 0 or self.flipped_h or self.flipped_v:
            frame_pixmap = self._apply_cached_transforms(frame_pixmap)

        # Store as original_pixmap so zoom helpers work
        self.original_pixmap = frame_pixmap
        self._show_video_frame()

    def _scale_frame(self):
        """The current video / GIF frame fitted to the label, or just the
        background layer while the picture is hidden."""
        if self.image_visible:
            return self._scale_pixmap(self.original_pixmap, self.current_image)
        blank_pixmap = QPixmap(self.image_label.size())
        self._fill_canvas(blank_pixmap)
        return blank_pixmap

    def _paint_frame_marks(self, final):
        """Marks on a scaled video / GIF frame, *final*. Each frame is painted
        from scratch, so they go on every one of them."""
        if self.lines_visible and self.has_marks():
            tx = self._compute_line_transform()
            if tx:
                painter = QPainter(final)
                self._paint_marks(painter, final.width(), final.height(),
                                  self.original_pixmap.size(), tx['scale_x'], tx['scale_y'],
                                  tx['draw_x'], tx['draw_y'])
                painter.end()
        return final

    def _redraw_paused_video_frame(self):
        """No new frame arrives while paused, so what changes on screen (marks,
        zoom, pan) has to be put on the frozen one here."""
        if self._video_last_scaled is not None and not self.image_label.is_video_playing():
            self._show_video_frame()

    def _show_video_frame(self):
        """Put the current frame on screen with marks and subtitles."""
        # --- Scale / zoom / pan ---
        final = self._paint_frame_marks(self._scale_frame())
        final = self._apply_fixed_overlays_to_pixmap(final)
        # Keep a subtitle-free copy so toggling/seeking can redraw instantly
        self._video_last_scaled = final
        # Refresh the active cue from the player's exact position (frame-accurate)
        if self._subtitle_cues:
            player = getattr(self.image_label, '_media_player', None)
            if player is not None:
                self._current_subtitle_text = self._lookup_subtitle(player.position())
        self.image_label.setPixmap(self._draw_subtitle_on(final))

    # ── Video toolbar signal handlers ─────────────────────────────

    def _on_video_duration_changed(self, duration_ms):
        if hasattr(self, '_video_seek_slider'):
            self._video_seek_slider.setRange(0, max(duration_ms, 0))
            self._video_total_label.setText(self._format_video_time(duration_ms))
        if hasattr(self, '_video_overlay'):
            self._video_overlay.update_duration(duration_ms)

    def request_video_thumbnail(self, ms):
        """Ask for a preview frame of the video on screen at *ms*.

        Decoding happens on ThumbnailWorker's own thread and only for the
        newest position asked for, so hovering never holds up playback.
        """
        path = self.current_image
        if not path or not getattr(self, '_video_playing', False):
            return
        worker = getattr(self, '_thumb_worker', None)
        if worker is None:
            worker = ThumbnailWorker(self)
            worker.ready.connect(self._on_video_thumbnail_ready)
            self._thumb_worker = worker
        worker.request(path, ms)

    def _on_video_thumbnail_ready(self, path, ms, image):
        if path != self.current_image:
            return          # the clip changed while this frame was decoding
        if hasattr(self, '_video_overlay'):
            self._video_overlay.show_thumbnail(ms, image)

    def _on_video_position_changed(self, position_ms):
        # ⏯ kept as it plays (a crash, or the app closed mid-way, loses at
        # most a few seconds): noted every 3 s, written every 20 s
        now = time.monotonic()
        if now - self.__dict__.get('_resume_noted', 0.0) > 3.0 and self.__dict__.get('_media_path'):
            self._resume_noted = now
            player = getattr(self.image_label, '_media_player', None)
            dur = player.duration() if player is not None else 0
            save = now - self.__dict__.get('_resume_saved', 0.0) > 20.0
            if save:
                self._resume_saved = now
            self._note_media_position(self._media_path, position_ms, dur, save=save)
        if hasattr(self, '_video_seek_slider') and not self._video_seek_slider.isSliderDown():
            self._video_seek_slider.setValue(position_ms)
        if hasattr(self, '_video_time_label'):
            self._video_time_label.setText(self._format_video_time(position_ms))
        if hasattr(self, '_video_overlay'):
            self._video_overlay.update_position(position_ms)
        # Keep subtitles in sync while paused / seeking (playback redraws per frame)
        if self._subtitle_cues:
            new_text = self._lookup_subtitle(position_ms)
            if new_text != self._current_subtitle_text:
                self._current_subtitle_text = new_text
                if not self.image_label.is_video_playing():
                    self._redraw_video_subtitle()

    # ── Subtitles (.srt / .vtt) ──────────────────────────────────────────

    def _load_subtitles_for(self, video_path):
        """Load a sibling ``.srt`` / ``.vtt`` (same base name, or it plus a language) for ``video_path`` if present."""
        self._subtitle_cues = []
        self._subtitle_starts = []
        self._subtitle_path = None
        self._current_subtitle_text = ""
        self._vobsub_lang = None
        try:
            srt_path = find_subtitle_file(video_path)
            if srt_path:
                if srt_path.lower().endswith('.idx'):
                    # VobSub: picture subtitles (the .sub beside the .idx), the
                    # language last chosen if it has it (see vobsub.load)
                    from random_image_viewer import vobsub
                    cues, lang = vobsub.load(srt_path, str(self._settings.value("subtitle_language", "") or ""))
                    if cues and lang:
                        self._vobsub_lang = lang
                else:
                    cues = parse_srt(srt_path)
                if cues:
                    self._subtitle_cues = cues
                    self._subtitle_starts = [c[0] for c in cues]
                    self._subtitle_path = srt_path
                    self._sidecar_subs = (cues, self._subtitle_starts, srt_path)
                    self.status.showMessage(
                        f"Subtitles loaded: {os.path.basename(srt_path)}", 3000)
        except Exception as e:
            print(f"subtitle load error: {e}")
        self._embedded_subs = []
        self._embedded_sub = -1
        self._sync_subtitle_button()

    # -- 💬 subtitles built into the video ------------------------------------
    #
    # An mkv (mp4, webm ...) can carry its own subtitle tracks. Qt's player
    # reads text ones (SRT, ASS, WebVTT, mov_text) and hands the line due as
    # the video plays (QVideoSink.subtitleTextChanged); picture subtitles
    # (Blu-ray PGS, DVD VobSub) it does not decode. A track can only be
    # chosen once the player has read the file (tracksChanged) - set before,
    # it is forgotten. A .srt / .vtt beside the video still wins; right-click
    # 💬 picks another (the choice's language is remembered).

    def _on_video_tracks_changed(self, player):
        if player is not getattr(self.image_label, '_media_player', None):
            return          # (a video already left)
        names = []
        for i, meta in enumerate(player.subtitleTracks()):
            from PySide6.QtMultimedia import QMediaMetaData
            title = (meta.stringValue(QMediaMetaData.Title) or '').strip()
            lang = (meta.stringValue(QMediaMetaData.Language) or '').strip()
            if not title or title == lang:
                name = lang
            else:
                name = f"{lang} - {title}" if lang else title
            names.append(name or f"Track {i + 1}")
        self._embedded_subs = names
        if names and self._embedded_sub < 0 and not self._subtitle_cues:
            want = str(self._settings.value("subtitle_language", "") or "")
            pick = next((i for i, n in enumerate(names) if want and n.startswith(want)), 0)
            self._choose_embedded_subtitle(pick, remember=False)
        self._sync_subtitle_button()

    @staticmethod
    def _clean_subtitle(text):
        """An embedded subtitle's line as plain text: ASS override tags
        ({\\an8} ...) and HTML-ish ones (<i>) gone, ASS line breaks made real."""
        import re
        text = re.sub(r"\{[^}]*\}", "", text or "")
        text = text.replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ")
        text = re.sub(r"</?[a-zA-Z][^>]*>", "", text)
        return "\n".join(line.strip() for line in text.strip().splitlines() if line.strip())

    def _on_embedded_subtitle(self, player, text):
        if player is not getattr(self.image_label, '_media_player', None) or self._embedded_sub < 0:
            return
        text = self._clean_subtitle(text)
        if text != self._current_subtitle_text:
            self._current_subtitle_text = text
            self._redraw_video_subtitle()

    def _choose_embedded_subtitle(self, index, remember=True):
        """Show the video's own subtitle track *index* (-1: none of them)."""
        player = getattr(self.image_label, '_media_player', None)
        if player is None:
            return
        self._embedded_sub = index
        if index >= 0:
            # its own lines instead of the file beside it
            self._subtitle_cues, self._subtitle_starts, self._subtitle_path = [], [], None
            if remember and index < len(self._embedded_subs):
                self._settings.setValue("subtitle_language", self._embedded_subs[index].split(" - ")[0])
        self._current_subtitle_text = ""
        try:
            player.setActiveSubtitleTrack(index)
        except RuntimeError:
            return
        self._redraw_video_subtitle()

    def _choose_sidecar_subtitle(self):
        """Back to the .srt / .vtt beside the video."""
        if not self._sidecar_subs:
            return
        self._choose_embedded_subtitle(-1, remember=False)
        cues, starts, path = self._sidecar_subs
        self._subtitle_cues, self._subtitle_starts, self._subtitle_path = cues, starts, path
        player = getattr(self.image_label, '_media_player', None)
        if player is not None:
            self._current_subtitle_text = self._lookup_subtitle(player.position())
        self._redraw_video_subtitle()

    def _choose_vobsub_language(self, name):
        """📄 Another language of the VobSub beside the video: its pictures
        read now (the bitmaps decoded as they are shown), the choice remembered
        as the subtitle language."""
        side = self._sidecar_subs[2] if self._sidecar_subs else None
        if not side:
            return
        from random_image_viewer import vobsub
        cues, lang = vobsub.load(side, name)
        if not cues:
            self.status.showMessage(f"{name}: no subtitles could be read from {os.path.basename(side)}", 4000)
            return
        self._vobsub_lang = lang
        self._sidecar_subs = (cues, [c[0] for c in cues], side)
        self._settings.setValue("subtitle_language", lang)
        self._choose_sidecar_subtitle()

    def _subtitle_name(self):
        if self._subtitle_cues:
            name = os.path.basename(self._subtitle_path or '') or None
            lang = self.__dict__.get('_vobsub_lang')
            if name and lang and name.lower().endswith('.idx'):
                return f"{lang} ({name})"
            return name
        if 0 <= self._embedded_sub < len(self._embedded_subs):
            return f"{self._embedded_subs[self._embedded_sub]} (built in)"
        return None

    def _sync_subtitle_button(self):
        if not hasattr(self, '_video_overlay'):
            return
        available = bool(self._subtitle_cues) or self._embedded_sub >= 0
        side = self._sidecar_subs[2] if self._sidecar_subs else None
        if side and side.lower().endswith('.idx'):
            from random_image_viewer import vobsub
            side_choices = max(1, len(vobsub.tracks(side)))
        else:
            side_choices = 1 if side else 0
        choices = len(self._embedded_subs) + side_choices
        self._video_overlay.update_subtitle_state(available, self._subtitles_enabled,
                                                  self._subtitle_name(), choices)

    def subtitle_track_menu(self, at):
        """💬 right-click: which subtitles - the video's own tracks, the
        file beside it, or none."""
        if not getattr(self, '_video_playing', False):
            return
        menu = QMenu(self)
        group = []
        side = self._sidecar_subs[2] if self._sidecar_subs else None
        langs = []
        if side and side.lower().endswith('.idx'):
            from random_image_viewer import vobsub
            langs = vobsub.tracks(side)
        if side and len(langs) > 1:
            # a VobSub with several languages: each its own entry
            for code, name in langs:
                a = menu.addAction(f"📄 {name} ({os.path.basename(side)})")
                a.setCheckable(True)
                a.setChecked(bool(self._subtitle_cues) and self.__dict__.get('_vobsub_lang') == name)
                a.triggered.connect(lambda _c=False, n=name: (self._choose_vobsub_language(n),
                                                              self.toggle_subtitles(True)))
                group.append(a)
        elif side:
            a = menu.addAction(f"📄 {os.path.basename(side)}")
            a.setCheckable(True)
            a.setChecked(bool(self._subtitle_cues))
            a.triggered.connect(lambda: (self._choose_sidecar_subtitle(), self.toggle_subtitles(True)))
            group.append(a)
        for i, name in enumerate(self._embedded_subs):
            a = menu.addAction(f"💬 {name}")
            a.setCheckable(True)
            a.setChecked(i == self._embedded_sub)
            a.triggered.connect(lambda _c=False, n=i: (self._choose_embedded_subtitle(n),
                                                       self.toggle_subtitles(True)))
            group.append(a)
        if not group:
            a = menu.addAction("No subtitles in or beside this video")
            a.setEnabled(False)
        else:
            menu.addSeparator()
            a = menu.addAction("Off")
            a.triggered.connect(lambda: self.toggle_subtitles(False))
        menu.exec(at)

    def _lookup_subtitle(self, pos_ms):
        """Return the cue text active at ``pos_ms`` (empty string if none)."""
        cues = self._subtitle_cues
        if not cues:
            return ""
        import bisect
        i = bisect.bisect_right(self._subtitle_starts, pos_ms) - 1
        if 0 <= i < len(cues):
            start, end, text = cues[i]
            if start <= pos_ms <= end:
                return text
        return ""

    def _draw_subtitle_on(self, pixmap):
        """Return a copy of ``pixmap`` with the current subtitle drawn, or the
        original if subtitles are hidden / there is no active cue."""
        text = self._current_subtitle_text if self._subtitles_enabled else ""
        if not text or pixmap is None or pixmap.isNull():
            return pixmap
        if not isinstance(text, str):
            return self._draw_subtitle_picture(pixmap, text)
        from PySide6.QtCore import QRect
        result = pixmap.copy()
        painter = QPainter(result)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w, h = result.width(), result.height()

        font = painter.font()
        px = max(14, int(h * 0.045))
        font.setPixelSize(px)
        font.setBold(True)
        painter.setFont(font)

        margin = max(8, int(h * 0.03))
        max_w = int(w * 0.9)
        flags = Qt.AlignHCenter | Qt.AlignBottom | Qt.TextWordWrap
        bounds = painter.boundingRect(0, 0, max_w, h, flags, text)
        tw, th = bounds.width(), bounds.height()
        x = (w - tw) // 2
        y = h - margin - th
        text_rect = QRect(x, y, tw, th)

        pad = max(4, int(px * 0.3))
        painter.fillRect(
            QRect(x - pad, y - pad, tw + 2 * pad, th + 2 * pad),
            QColor(0, 0, 0, 140))

        # Black outline for legibility over any background
        painter.setPen(QColor(0, 0, 0, 230))
        for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1), (0, -1), (0, 1), (-1, 0), (1, 0)):
            painter.drawText(text_rect.translated(dx, dy),
                             Qt.AlignHCenter | Qt.TextWordWrap, text)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(text_rect, Qt.AlignHCenter | Qt.TextWordWrap, text)
        painter.end()
        return result

    def _draw_subtitle_picture(self, pixmap, pic):
        """A VobSub cue (vobsub.SubPicture) drawn where it belongs in the video:
        its coordinates are the DVD frame's (pic.frame), laid over the video's
        place in *pixmap* (letterbox, zoom and pan as the frame)."""
        image = pic.image
        if image.isNull():
            return pixmap
        tx = self._compute_line_transform()
        result = pixmap.copy()
        dpr = result.devicePixelRatio() or 1.0
        if tx:
            vx, vy, vw, vh = tx['draw_x'], tx['draw_y'], tx['zoomed_width'], tx['zoomed_height']
        else:
            vx, vy, vw, vh = 0, 0, result.width() / dpr, result.height() / dpr
        fw, fh = pic.frame
        sx, sy = vw / max(1, fw), vh / max(1, fh)
        target = QRectF(vx + pic.x * sx, vy + pic.y * sy, image.width() * sx, image.height() * sy)
        painter = QPainter(result)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.drawImage(target, image)
        painter.end()
        return result

    def _redraw_video_subtitle(self):
        """Redraw the last video frame with the current subtitle state applied."""
        if not self._video_playing:
            return
        base = getattr(self, '_video_last_scaled', None)
        if base is None or base.isNull():
            return
        self.image_label.setPixmap(self._draw_subtitle_on(base))

    def has_video_subtitles(self):
        """True if subtitles are loaded for the current video (a file beside
        it, or one of its own tracks)."""
        return self._video_playing and (bool(self._subtitle_cues) or self._embedded_sub >= 0)

    def toggle_subtitles(self, checked=None):
        """Show/hide subtitles. With no argument, flips the current state."""
        if checked is None:
            self._subtitles_enabled = not self._subtitles_enabled
        else:
            self._subtitles_enabled = bool(checked)
        self._sync_subtitle_button()
        self._redraw_video_subtitle()

    def toggle_autoplay_next(self, checked):
        """Enable/disable advancing when a video or animated GIF ends."""
        self.autoplay_next_enabled = bool(checked)
        btn = getattr(self, "autoplay_next_btn", None)
        if btn is not None:
            btn.blockSignals(True)
            btn.setChecked(self.autoplay_next_enabled)
            btn.blockSignals(False)
        self._reset_gif_loop_tracking()
        if hasattr(self, '_video_overlay'):
            self._video_overlay.update_autoplay_state(self.autoplay_next_enabled)
        if self.autoplay_next_enabled:
            if self.loop_media_enabled:
                self.toggle_loop_media(False)
            self.status.showMessage(
                "Autoplay next: on — videos and GIFs advance when they finish.")
        else:
            self.status.showMessage("Autoplay next: off.")

    def toggle_loop_media(self, checked):
        """Repeat the video / GIF on screen instead of ending it.

        Looping and autoplay-next are opposite answers to the same question
        ("this clip just finished - now what?"), so turning one on turns the
        other off.
        """
        self.loop_media_enabled = bool(checked)
        btn = getattr(self, "loop_btn", None)
        if btn is not None:
            btn.blockSignals(True)
            btn.setChecked(self.loop_media_enabled)
            btn.blockSignals(False)
        if hasattr(self, '_video_overlay'):
            self._video_overlay.update_loop_state(self.loop_media_enabled)
        if self.loop_media_enabled:
            if self.autoplay_next_enabled:
                self.toggle_autoplay_next(False)
            self.status.showMessage(
                "Loop: on \u2014 this video or GIF repeats when it ends.")
        else:
            self.status.showMessage("Loop: off.")

    def _reset_gif_loop_tracking(self):
        """Start GIF loop detection over for a freshly started animation."""
        self._gif_prev_frame = -1
        self._gif_started_at = time.monotonic()

    def _on_video_error(self, path, message):
        """Slot: QMediaPlayer could not open or decode the current video."""
        name = os.path.basename(path)
        print(f"Video error: {name}: {message or 'unknown error'}")
        self.statusBar().showMessage(
            f"Cannot play {name}: {message or 'unknown error'} (see log ≡)",
            8000)

    def _on_video_media_status(self, status):
        """Slot: QMediaPlayer status changed. EndOfMedia means the clip ended.

        EndOfMedia is used rather than a Stopped playback state because
        stopping happens on manual stop and on teardown too, which must not
        trigger an advance.
        """
        from PySide6.QtMultimedia import QMediaPlayer
        if status == QMediaPlayer.MediaStatus.InvalidMedia:
            print(f"Video error: invalid or unsupported media: "
                  f"{os.path.basename(self.current_image or '')}")
        if status != QMediaPlayer.MediaStatus.EndOfMedia:
            return
        if self.loop_media_enabled:
            self.image_label.video_restart()
            return
        if not self.autoplay_next_enabled:
            return
        self._autoplay_advance()

    def _on_gif_finished(self):
        """A GIF with a finite loop count reached its end.

        Only files that declare how many times to repeat ever get here; the
        usual infinite ones keep going on their own.
        """
        if self.loop_media_enabled:
            self.image_label.gif_restart()
        elif self.autoplay_next_enabled:
            self._autoplay_advance()

    def _check_gif_loop_complete(self, movie, frame_number):
        """Advance when an animated GIF completes a full pass.

        Most GIFs declare an infinite loop count, so QMovie never emits
        finished(). A wrap of the frame counter back towards the start is the
        reliable end-of-pass signal for both finite and infinite loops.
        """
        previous = self._gif_prev_frame
        self._gif_prev_frame = frame_number
        if previous < 0 or frame_number >= previous:
            return
        # Single-frame files are not really animations; leave them alone.
        if movie.frameCount() == 1:
            return
        if time.monotonic() - self._gif_started_at < self._GIF_MIN_DWELL_S:
            # Too quick to be watchable — let it keep looping and re-check on
            # the next pass.
            self._gif_prev_frame = -1
            return
        self._autoplay_advance()

    def _autoplay_advance(self):
        """Move to the next playlist item because the current media ended."""
        if self._autoplay_advancing:
            return
        if not self.images:
            return
        self._autoplay_advancing = True
        try:
            self._reset_gif_loop_tracking()
            self._auto_advance_next()
        finally:
            self._autoplay_advancing = False

    def _media_holds_auto_advance(self):
        """True while playing media should hold the auto-advance countdown.

        With autoplay-on-end enabled, a running video or GIF decides when to
        move on, so the timer must not cut it off mid-clip.
        """
        if not self.autoplay_next_enabled:
            return False
        label = getattr(self, "image_label", None)
        if label is None:
            return False
        if label.is_animation_playing():
            return True
        if not self._video_playing:
            return False
        player = getattr(label, "_media_player", None)
        if player is None:
            return False
        try:
            from PySide6.QtMultimedia import QMediaPlayer
            return player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        except Exception:
            return False

    def _on_video_state_changed(self, state):
        from PySide6.QtMultimedia import QMediaPlayer
        if hasattr(self, '_video_play_btn'):
            if state == QMediaPlayer.PlaybackState.PlayingState:
                self._video_play_btn.setText("⏸")
                self._video_play_btn.setToolTip("Pause")
            else:
                self._video_play_btn.setText("▶")
                self._video_play_btn.setToolTip("Play")
        if hasattr(self, '_video_overlay'):
            self._video_overlay.update_play_state(
                state == QMediaPlayer.PlaybackState.PlayingState)

    @staticmethod
    def _format_video_time(ms):
        s = max(0, ms) // 1000
        m, s = divmod(s, 60)
        h, m = divmod(m, 60)
        if h:
            return f"{h}:{m:02d}:{s:02d}"
        return f"{m}:{s:02d}"

    # ── Dub audio (sibling soundtrack) ────────────────────────────────

    def toggle_dub_audio(self, checked):
        """Enable/disable using a sibling audio file as the soundtrack.

        Takes effect on the next video, and immediately on the one playing —
        the clip is reloaded and resumed at the same position, so switching
        sounds like changing audio track in VLC rather than a setting that
        only applies later.
        """
        self.dub_audio_enabled = bool(checked)
        btn = getattr(self, '_dub_audio_btn', None)
        if btn is not None:
            btn.blockSignals(True)
            btn.setChecked(self.dub_audio_enabled)
            btn.blockSignals(False)
        if hasattr(self, '_video_overlay'):
            self._video_overlay.update_dub_state(self.dub_audio_enabled)

        if not (self._video_playing and self.current_image):
            self.status.showMessage(
                "Dub audio: on — videos will use a matching .mp3 if one sits beside them."
                if self.dub_audio_enabled else "Dub audio: off.")
            return

        # Only reload when it actually changes this video's soundtrack.
        had_dub = self.image_label.has_dub_audio()
        if not self.dub_audio_enabled and not had_dub:
            self.status.showMessage("Dub audio: off.")
            return
        if self.dub_audio_enabled and not find_dub_audio_file(self.current_image):
            self.status.showMessage(
                "Dub audio: on — no matching audio file next to "
                f"{os.path.basename(self.current_image)}.")
            return

        player = self.image_label._media_player
        position = player.position() if player is not None else 0
        was_paused = player is not None and not self.image_label.is_video_playing()
        self._display_video(self.current_image)
        if position > 0:
            # The fresh player needs a moment to load before it can seek.
            QTimer.singleShot(150, lambda p=position: self.image_label.video_seek(p))
        if was_paused:
            QTimer.singleShot(200, self.image_label.video_toggle_play_pause)
        if not self.dub_audio_enabled:
            self.status.showMessage("Dub audio: off — using the video's own track.")

    def _on_dub_audio_started(self, dub_path):
        """Called by the label when a dub track is attached to a video."""
        name = os.path.basename(dub_path)
        self.status.showMessage(f"Dub audio: playing {name} instead of the video's track")
        btn = getattr(self, '_dub_audio_btn', None)
        if btn is not None:
            btn.setToolTip(f"Dub audio: playing {name} (click to use the video's own track)")
        if hasattr(self, '_video_overlay'):
            self._video_overlay.update_dub_state(True, detail=name)

    def _on_video_seek_slider_moved(self, position_ms):
        self.image_label.video_seek(position_ms)

    def _on_video_volume_changed(self, value):
        self._video_volume = value
        self.image_label.video_set_volume(value)

    def _media_muted(self):
        """Mute state for what is playing: music and videos keep their own."""
        return self._audio_muted if is_audio_file(self.current_image) else self._video_muted

    def _toggle_video_mute(self):
        muted = not self._media_muted()
        if is_audio_file(self.current_image):
            self._audio_muted = muted
        else:
            self._video_muted = muted
        self.image_label.video_set_muted(muted)
        if hasattr(self, '_video_mute_btn'):
            self._video_mute_btn.setText("🔇" if muted else "🔊")
            self._video_mute_btn.setToolTip("Unmute" if muted else "Mute")
        if hasattr(self, '_video_overlay'):
            self._video_overlay.update_mute_state(muted)

    def _audio_card(self, path):
        """♪ The "now playing" picture for a song: its cover art (from the
        file's tags) or a note, the title, the artist and album, the file
        name - on a dark card the size of the view."""
        from random_image_viewer.services.audio_tags import read_tags
        tags = read_tags(path, cover=True)
        label = self.image_label
        w = max(640, label.width())
        h = max(400, label.height())
        card = QPixmap(w, h)
        card.fill(QColor(24, 25, 28))
        p = QPainter(card)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        side = int(min(h * 0.5, w * 0.36))
        cover = None
        if tags.get('cover'):
            img = QImage()
            if img.loadFromData(bytes(tags['cover'])) and not img.isNull():
                cover = img
        cx, cy = (w - side) // 2, int(h * 0.12)
        box = QRect(cx, cy, side, side)
        if cover is not None:
            scaled = cover.scaled(side, side, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            p.drawImage(cx + (side - scaled.width()) // 2, cy + (side - scaled.height()) // 2, scaled)
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(38, 40, 44))
            p.drawRoundedRect(box, side * 0.06, side * 0.06)
            f = QFont(self.font())
            f.setPixelSize(int(side * 0.5))
            p.setFont(f)
            p.setPen(QColor(240, 160, 48))
            p.drawText(box, Qt.AlignCenter, "♪")
        y = cy + side + int(h * 0.05)
        lines = [(tags.get('title') or os.path.basename(path), 0.055, QColor(240, 240, 240), True),
                 (" · ".join(x for x in (tags.get('artist'), tags.get('album')) if x), 0.034,
                  QColor(190, 194, 200), False),
                 (os.path.basename(path), 0.024, QColor(120, 124, 130), False)]
        for text, size, colour, bold in lines:
            if not text:
                continue
            f = QFont(self.font())
            f.setPixelSize(max(10, int(h * size)))
            f.setBold(bold)
            fm = QFontMetrics(f)
            p.setFont(f)
            p.setPen(colour)
            p.drawText(QRect(int(w * 0.05), y, int(w * 0.9), fm.height()), Qt.AlignHCenter | Qt.AlignVCenter,
                       fm.elidedText(text, Qt.ElideRight, int(w * 0.9)))
            y += fm.height() + int(h * 0.012)
        p.end()
        return card

    def _video_shortcut_play_pause(self):
        if self._video_playing:
            self.image_label.video_toggle_play_pause()
        elif self.image_label.is_animation_active():
            self.image_label.gif_toggle_play_pause()

    def _video_shortcut_mute(self):
        if self._video_playing:
            self._toggle_video_mute()

    def _clip_step(self, step):
        """↑ / ↓: with a video or song open (playing or paused), the
        previous / next item in the list."""
        path = self.current_image
        if not path or not (is_video_file(path) or is_audio_file(path)):
            return
        if step < 0:
            self.show_previous_image()
        else:
            self._manual_next_image()

    def _video_shortcut_seek(self, offset_ms):
        if self._video_playing and self.image_label._media_player is not None:
            pos = self.image_label._media_player.position()
            self.image_label.video_seek(max(0, pos + offset_ms))
        else:
            # No video playing — fall back to image navigation
            if offset_ms < 0:
                self.show_previous_image()
            else:
                self.show_next_image()

    def _display_animated_gif(self, img_path):
        """Display an animated GIF with full enhancement/LUT/zoom support.
        
        QMovie drives frame timing; each frame is processed through the
        normal enhancement pipeline before being displayed as a pixmap.
        """
        self._gpu_make_way()
        self._stop_current_animation()
        self._stop_current_video()
        label_size = self.image_label.size()
        from PySide6.QtGui import QImageReader
        reader = QImageReader(img_path)
        gif_size = reader.size()
        if gif_size.isValid():
            scaled = gif_size.scaled(label_size, Qt.KeepAspectRatio)
        else:
            scaled = label_size

        self.current_image = img_path

        if self.image_label.start_animation(img_path, scaled):
            self._reset_gif_loop_tracking()
            self.update_image_info(img_path)
            self.set_status_path(img_path)
        else:
            # Fallback: show first frame as a static image through normal path
            self._stop_current_animation()
            # temporarily bypass the animated-gif redirect in display_image
            self._gif_static_fallback = True
            self.display_image(img_path)
            self._gif_static_fallback = False

    def _redraw_paused_gif_frame(self):
        """Re-run the current (frozen) GIF frame through the display pipeline.

        While paused, QMovie no longer emits frameChanged, so enhancement,
        LUT, zoom, and resize changes need to be applied manually here to
        still take effect on screen.
        """
        movie = self.image_label._current_movie
        if movie is not None:
            self._on_gif_frame_changed(movie.currentFrameNumber())

    def _on_gif_frame_changed(self, _frame_number):
        """Called by QMovie on every frame change.
        
        Grabs the current frame pixmap and runs it through the same
        enhancement / LUT / rotation / zoom pipeline used for static images.
        Uses a pre-built fast lookup table for LUT to avoid per-frame overhead.
        """
        movie = self.image_label._current_movie
        if movie is None:
            return

        if self.autoplay_next_enabled:
            self._check_gif_loop_complete(movie, _frame_number)

        frame_pixmap = movie.currentPixmap()
        if frame_pixmap.isNull():
            return

        # --- Apply LUT via fast pre-built table ---
        if self.lut_enabled and self.current_lut and self.lut_strength > 0:
            frame_pixmap = self._apply_lut_frame(frame_pixmap)

        # --- Apply enhancements (grayscale / contrast / gamma) ---
        if self.grayscale_value > 0 or self.contrast_value != 50 or self.gamma_value != 0:
            frame_pixmap = self.apply_fast_enhancements(frame_pixmap.copy())

        # --- Apply curves (classical RGB levels) ---
        if self.curves_enabled:
            frame_pixmap = self.apply_curves(frame_pixmap)

        # --- Apply iridescence (hue shift) ---
        if self.iris_enabled:
            frame_pixmap = self.apply_iridescence(frame_pixmap)
        if self.toon_enabled:
            frame_pixmap = self.apply_toon_colors(frame_pixmap)

        # --- Apply value filter (posterize) ---
        if self.value_filter_enabled:
            frame_pixmap = self.apply_value_filter(frame_pixmap)

        # --- Apply color groups (palette quantization) ---
        if self.color_groups_enabled:
            frame_pixmap = self.apply_color_groups(frame_pixmap)

        # --- Apply object groups (cryptomatte-style per-object flattening) ---
        if self.object_groups_enabled:
            frame_pixmap = self.apply_object_groups(frame_pixmap)

        # --- Apply form lines (cross-contour line work) ---
        if self.form_lines_enabled:
            frame_pixmap = self.apply_form_lines(frame_pixmap)

        # --- Apply edge detection (plane changes) ---
        if self.edge_detection_enabled:
            frame_pixmap = self.apply_edge_detection(frame_pixmap)
        # --- 🎞 Noise, last: a moving grain on a playing film ---
        if self.grain_enabled:
            frame_pixmap = self.apply_grain(frame_pixmap, frame=True)

        # --- Apply rotation / flips ---
        if self.rotation_angle != 0 or self.flipped_h or self.flipped_v:
            frame_pixmap = self._apply_cached_transforms(frame_pixmap)

        # Store as original_pixmap so zoom helpers work
        self.original_pixmap = frame_pixmap

        # --- Scale / zoom / pan ---
        final = self._paint_frame_marks(self._scale_frame())
        final = self._apply_fixed_overlays_to_pixmap(final)
        self.image_label.setPixmap(final)

    def _get_gif_lut_table_np(self):
        """Build a full 256³ → (R,G,B) numpy uint8 lookup table.

        Built once (~80ms with numpy) and cached until LUT or strength changes.
        Returns an ndarray of shape (256, 256, 256, 3) dtype uint8.
        """
        import numpy as np

        lut = self.current_lut
        strength = self.lut_strength
        cache_key = (id(lut), lut['file_path'], lut['size'], strength)

        if hasattr(self, '_gif_np_lut_key') and self._gif_np_lut_key == cache_key:
            return self._gif_np_lut

        lut_data = lut['data']
        lut_size = lut['size']
        sf = strength / 100.0

        # Build flat float32 LUT array (N, 3) from list of tuples
        lut_arr = np.array(lut_data, dtype=np.float32)  # (lut_size³, 3)

        # Generate all 256 levels per channel normalised to 0..1
        vals = np.linspace(0.0, 1.0, 256, dtype=np.float32)

        # Coordinates in LUT space
        scale = lut_size - 1
        coords = vals * scale  # (256,)

        low = np.clip(np.floor(coords).astype(np.int32), 0, lut_size - 1)
        high = np.clip(low + 1, 0, lut_size - 1)
        frac = coords - low  # fractional parts (256,)

        # Pre-index the flat LUT for all 8 corners of triplets (r, g, b)
        # Use meshgrid: axes order = (R, G, B) → output (256,256,256)
        r_low, g_low, b_low = np.meshgrid(low, low, low, indexing='ij')
        r_high = np.clip(r_low + 1, 0, lut_size - 1)
        g_high = np.clip(g_low + 1, 0, lut_size - 1)
        b_high = np.clip(b_low + 1, 0, lut_size - 1)

        rf, gf, bf = np.meshgrid(frac, frac, frac, indexing='ij')

        def _idx(ri, gi, bi):
            return ri + gi * lut_size + bi * lut_size * lut_size

        # Fetch 8 corners → shape (256,256,256,3)
        c000 = lut_arr[_idx(r_low,  g_low,  b_low)]
        c100 = lut_arr[_idx(r_high, g_low,  b_low)]
        c010 = lut_arr[_idx(r_low,  g_high, b_low)]
        c110 = lut_arr[_idx(r_high, g_high, b_low)]
        c001 = lut_arr[_idx(r_low,  g_low,  b_high)]
        c101 = lut_arr[_idx(r_high, g_low,  b_high)]
        c011 = lut_arr[_idx(r_low,  g_high, b_high)]
        c111 = lut_arr[_idx(r_high, g_high, b_high)]

        # Expand fracs to broadcast with (…,3)
        rf = rf[..., np.newaxis]
        gf = gf[..., np.newaxis]
        bf = bf[..., np.newaxis]

        # Trilinear interpolation (vectorised)
        c00 = c000 * (1 - rf) + c100 * rf
        c10 = c010 * (1 - rf) + c110 * rf
        c01 = c001 * (1 - rf) + c101 * rf
        c11 = c011 * (1 - rf) + c111 * rf
        c0 = c00 * (1 - gf) + c10 * gf
        c1 = c01 * (1 - gf) + c11 * gf
        result = c0 * (1 - bf) + c1 * bf  # (256,256,256,3) float32 0..1

        # Blend with identity by strength
        identity_r, identity_g, identity_b = np.meshgrid(vals, vals, vals, indexing='ij')
        identity = np.stack([identity_r, identity_g, identity_b], axis=-1)
        blended = identity * (1 - sf) + result * sf

        table = np.clip(blended * 255 + 0.5, 0, 255).astype(np.uint8)  # (256,256,256,3)

        self._gif_np_lut = table
        self._gif_np_lut_key = cache_key
        return table

    def _apply_lut_frame(self, pixmap):
        """Apply LUT to a single animated frame (GIF or video).

        Fast path 1: GPU (OpenCL) — instant, reuses existing infrastructure.
        Fast path 2: numpy vectorised 256³ lookup table — ~2-5ms per frame.
        """
        # --- GPU fast path (preferred) — uses quiet method, no per-frame prints ---
        if self.gpu_processor.is_available():
            image = pixmap.toImage()
            if image.format() != image.Format.Format_RGB32:
                image = image.convertToFormat(image.Format.Format_RGB32)
            lut = self.current_lut
            result = self.gpu_processor.apply_lut_gpu_quiet(
                image, lut['data'], lut['size'], self.lut_strength / 100.0)
            if result is not None:
                return QPixmap.fromImage(result)

        # --- numpy vectorised fallback ---
        try:
            import numpy as np
            table = self._get_gif_lut_table_np()  # (256,256,256,3) uint8

            image = pixmap.toImage()
            if image.isNull():
                return pixmap
            if image.format() != image.Format.Format_RGB32:
                image = image.convertToFormat(image.Format.Format_RGB32)

            w, h = image.width(), image.height()
            ptr = image.bits()
            arr = np.frombuffer(ptr, dtype=np.uint8).reshape((h, w, 4)).copy()

            # arr is BGRA — channels: B=0 G=1 R=2 A=3
            b_ch = arr[:, :, 0]
            g_ch = arr[:, :, 1]
            r_ch = arr[:, :, 2]

            mapped = table[r_ch, g_ch, b_ch]  # (H, W, 3) — R,G,B out

            arr[:, :, 2] = mapped[:, :, 0]  # R
            arr[:, :, 1] = mapped[:, :, 1]  # G
            arr[:, :, 0] = mapped[:, :, 2]  # B

            out = QImage(arr.data, w, h, w * 4, QImage.Format.Format_RGB32).copy()
            return QPixmap.fromImage(out)
        except ImportError:
            # numpy not available — return unprocessed frame
            return pixmap
