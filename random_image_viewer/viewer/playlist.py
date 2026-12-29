"""Folders and playlists: next / previous, recent folders, the grid view, the type filter.

A part of the main window (RandomImageViewer inherits PlaylistMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import json
import os
import random
import time

from PySide6.QtWidgets import QApplication, QFileDialog, QMenu
from PySide6.QtGui import QCursor
from PySide6.QtCore import Qt, QThread, QPoint
from random_image_viewer.constants import MEDIA_EXTENSIONS
from random_image_viewer.platform_utils import pick_folders
from random_image_viewer.image_utils import get_images_in_folder, is_audio_file, PlaylistScanner
from random_image_viewer.pdf_utils import is_pdf_file
from random_image_viewer.epub_utils import is_epub_file
from random_image_viewer.cbr_utils import is_cbr_file
from random_image_viewer.widgets.type_filter_window import TypeFilterWindow


class PlaylistMixin:
    def show_previous_image(self):
        # PDF mode: go to previous page (or previous spread in 2/3-page mode).
        # In a mixed playlist, "previous" past page 1 walks to the prior item.
        if getattr(self, '_pdf_doc', None):
            if self._pdf_page > 0:
                self.clear_lines()
                step = self._spread_count()
                self._show_pdf_page(self._pdf_page - step)
            elif self._in_playlist():
                self._advance_in_playlist(-1)
            return

        # EPUB mode: go to previous page
        if getattr(self, '_epub_doc', None):
            if self._epub_page > 0:
                self.clear_lines()
                self._show_epub_page(self._epub_page - 1)
            elif self._in_playlist():
                self._advance_in_playlist(-1)
            return

        # CBR mode: go to previous page (or previous spread in 2/3-page mode)
        if getattr(self, '_cbr_doc', None):
            if self._cbr_page > 0:
                self.clear_lines()
                step = self._spread_count()
                self._show_cbr_page(self._cbr_page - step)
            elif self._in_playlist():
                self._advance_in_playlist(-1)
            return

        if self.history_index > 0:
            self.history_index -= 1
            img_path = self.history[self.history_index]
            # Re-load via the playlist dispatcher so PDF/CBR/EPUB history
            # items open in their correct viewer.
            self._load_playlist_item(img_path, update_history=False)

    def show_next_image(self):
        """Shows the next image, respecting the random or sequential mode."""
        # PDF mode: go to next page (or next spread in 2/3-page mode). In a
        # mixed playlist, advancing past the last page walks to the next item.
        if getattr(self, '_pdf_doc', None):
            step = self._spread_count()
            if self._pdf_page + step < self._pdf_doc.page_count:
                self.clear_lines()
                self._show_pdf_page(self._pdf_page + step)
            elif self._in_playlist():
                # Timer-driven auto-advance: jump to next item; respect
                # random mode the same way as for images.
                if self._auto_advance_active and self.random_mode:
                    self.show_random_image()
                else:
                    self._advance_in_playlist(+1)
            return

        # EPUB mode: go to next page
        if getattr(self, '_epub_doc', None):
            if self._epub_page < self._epub_doc.page_count - 1:
                self.clear_lines()
                self._show_epub_page(self._epub_page + 1)
            elif self._in_playlist():
                if self._auto_advance_active and self.random_mode:
                    self.show_random_image()
                else:
                    self._advance_in_playlist(+1)
            return

        # CBR mode: go to next page (or next spread in 2/3-page mode)
        if getattr(self, '_cbr_doc', None):
            step = self._spread_count()
            if self._cbr_page + step < self._cbr_doc.page_count:
                self.clear_lines()
                self._show_cbr_page(self._cbr_page + step)
            elif self._in_playlist():
                if self._auto_advance_active and self.random_mode:
                    self.show_random_image()
                else:
                    self._advance_in_playlist(+1)
            return

        if not self.images:
            return

        if self.random_mode:
            # In random mode, if at end of history show new random image
            if self.history_index < len(self.history) - 1:
                self.history_index += 1
                img_path = self.history[self.history_index]
                # Re-load via the playlist dispatcher so PDF/CBR/EPUB items
                # in history open correctly instead of failing as images.
                self._load_playlist_item(img_path, update_history=False)
            else:
                self.show_random_image()
        else:
            # Sequential mode - navigate alphabetically through the playlist
            if self.current_image and self.current_image in self.images:
                try:
                    current_list_index = self.images.index(self.current_image)
                    next_index = (current_list_index + 1) % len(self.images)
                except ValueError:
                    next_index = 0
            else:
                next_index = 0

            img_path = self.images[next_index]
            self._load_playlist_item(img_path)

    def choose_folder(self):
        # Set default folder if it exists
        default_folder = r"Y:\_REFERENCES_MAIN"
        start_dir = default_folder if os.path.exists(default_folder) else ""
        # ... or beside the folder opened last (its parent: the next one is usually a neighbour)
        for last in self.recent_folders():
            parent = os.path.dirname(last.rstrip("\\/"))
            if parent and os.path.isdir(parent):
                start_dir = parent
                break
        
        add = self._wants_add()
        title = ("Add Folders to the Current List" if add else "Select Image Folders") + \
            " — Ctrl/Shift-click to pick several"
        # The native Windows picker can select several folders at once;
        # Qt's own dialog (the fallback) only one.
        folders = pick_folders(self, title, start_dir)
        if folders is None:
            folder = QFileDialog.getExistingDirectory(self, title, start_dir)
            folders = [folder] if folder else []
        if folders:
            # Mixed playlist: images, videos, GIFs, and PDF/EPUB/CBR all walk
            # through the same Next/Previous flow.
            self._load_playlist(folders, source="from folder dialog", append=add)

    def recent_folders(self):
        try:
            got = json.loads(self._setting("recent_folders", "[]") or "[]")
        except (TypeError, ValueError):
            got = []
        return [f for f in got if isinstance(f, str) and f]

    def _remember_folders(self, paths):
        """*paths* just opened (files and / or folders): the folders among them -
        a file's own folder for a file - go to the top of the recent list."""
        new = []
        for path in paths or ():
            try:
                folder = path if os.path.isdir(path) else os.path.dirname(path)
                folder = os.path.normpath(os.path.abspath(folder)) if folder else ''
            except (TypeError, ValueError, OSError):
                continue
            if folder and folder not in new:
                new.append(folder)
        if not new or self.__dict__.get('_settings') is None:
            return
        seen = {os.path.normcase(f) for f in new}
        rest = [f for f in self.recent_folders() if os.path.normcase(f) not in seen]
        self._settings.setValue("recent_folders", json.dumps((new + rest)[:self._RECENT_FOLDERS_MAX]))

    def recent_projects(self):
        try:
            got = json.loads(self._setting("recent_projects", "[]") or "[]")
        except (TypeError, ValueError):
            got = []
        return [f for f in got if isinstance(f, str) and f]

    def _remember_project(self, path):
        """An Ova project just saved or opened: to the top of the recent list (a
        project is not a folder of pictures - the folders' list never held it)."""
        try:
            path = os.path.normpath(os.path.abspath(path))
        except (TypeError, ValueError, OSError):
            return
        if self.__dict__.get('_settings') is None:
            return
        rest = [f for f in self.recent_projects() if os.path.normcase(f) != os.path.normcase(path)]
        self._settings.setValue("recent_projects", json.dumps(([path] + rest)[:self._RECENT_FOLDERS_MAX]))

    def open_recent_project(self, path):
        if not os.path.isfile(path):
            self.status.showMessage(f"Not there now: {path}", 4000)
            return
        self.open_project(path)

    def show_recent_folders(self):
        """📂 the folders opened lately in a list under the button: click one to
        open it (Ctrl held, or ➕ add mode: added to the current list)."""
        from PySide6.QtWidgets import QMenu
        from PySide6.QtGui import QCursor
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        projects = self.recent_projects()
        for path in projects:
            # (the saved paintings first: the file's name, then where it is)
            act = menu.addAction(("💼  %s    —  %s" % (os.path.basename(path), os.path.dirname(path))).replace("&", "&&"))
            act.setToolTip(path)
            if os.path.isfile(path):
                act.triggered.connect(lambda _on=False, f=path: self.open_recent_project(f))
            else:
                act.setEnabled(False)
                act.setToolTip(path + "  (not there now)")
        if projects:
            menu.addSeparator()
        folders = self.recent_folders()
        for i, folder in enumerate(folders):
            name = os.path.basename(folder.rstrip("\\/")) or folder
            parent = os.path.dirname(folder.rstrip("\\/"))
            # (the folder's own name first - what is looked for - then where it is)
            text = f"{name}    —  {parent}" if parent else name
            act = menu.addAction(("&%d  " % (i + 1) if i < 9 else "    ") + text.replace("&", "&&"))
            act.setToolTip(folder)
            if os.path.isdir(folder):
                act.triggered.connect(lambda _on=False, f=folder: self.open_recent_folder(f))
            else:
                act.setEnabled(False)       # (a drive not plugged in, a folder moved: kept, greyed)
                act.setToolTip(folder + "  (not there now)")
        if not folders:
            menu.addAction("No folder opened yet").setEnabled(False)
        menu.addSeparator()
        menu.addAction("Open another folder ...  (Ctrl+O)").triggered.connect(lambda _on=False: self.choose_folder())
        if folders or projects:
            menu.addAction("Clear this list").triggered.connect(lambda _on=False: self._clear_recent_folders())
        self._recent_menu = menu        # (kept while it is up)
        btn = self.__dict__.get('recent_btn')
        if btn is not None and btn.isVisible():
            menu.popup(btn.mapToGlobal(QPoint(0, btn.height())))
        else:
            menu.popup(QCursor.pos())

    def open_recent_folder(self, folder):
        if not os.path.isdir(folder):
            self.status.showMessage(f"Not there now: {folder}", 4000)
            return
        self._load_playlist([folder], source="from the recent folders", append=self._wants_add())

    def _clear_recent_folders(self):
        if self.__dict__.get('_settings') is not None:
            self._settings.setValue("recent_folders", "[]")
            self._settings.setValue("recent_projects", "[]")
        self.status.showMessage("Recent folders cleared", 2500)

    def toggle_add_mode(self, checked):
        """➕ on: opening or dropping adds to the current list instead of replacing it."""
        self.add_to_playlist_mode = bool(checked)
        self.status.showMessage(
            "Add mode on — opened or dropped folders and files join the current list"
            if checked else "Add mode off — opening a folder replaces the list", 4000)

    def _wants_add(self):
        """Add instead of replace: add mode is on, or Ctrl is held for a
        one-off add. Only meaningful when there is a list to add to."""
        ctrl = bool(QApplication.keyboardModifiers() & Qt.ControlModifier)
        return bool(self._all_items) and (self.add_to_playlist_mode or ctrl)

    def delete_current_file(self):
        """Move the currently displayed file to the Recycle Bin."""
        # Guard: only available for regular media files, not document page viewers
        if not self.current_image:
            return
        if getattr(self, '_pdf_doc', None) or getattr(self, '_epub_doc', None) or getattr(self, '_cbr_doc', None):
            return

        file_path = self.current_image
        images = self.images
        idx = images.index(file_path) if file_path in images else -1
        # A playing video / GIF keeps its file open, which Windows will not trash.
        self._release_current_media()
        if not self._trash_playlist_item(file_path):
            self._load_playlist_item(file_path, update_history=False)
            return

        self.current_image = None
        if not images:
            # Nothing left — clear display
            self.image_label.clear()
            return

        # Advance: clamp index, then load
        next_idx = min(max(idx, 0), len(images) - 1)
        self._load_playlist_item(images[next_idx])

    def _release_current_media(self):
        """Stop the video / GIF on screen so its file is no longer open."""
        self._stop_current_animation()
        if self._video_playing:
            self._stop_current_video()

    def _trash_playlist_item(self, file_path):
        """Move *file_path* to the Recycle Bin and take it out of the playlist
        and history. True if it went; on failure everything stays."""
        file_name = os.path.basename(file_path)
        from PySide6.QtCore import QFile
        if not QFile.moveToTrash(file_path):
            self.statusBar().showMessage(f"Failed to move to Recycle Bin: {file_name}", 4000)
            return False
        if file_path in self.images:
            self.images.remove(file_path)
        if file_path in self._all_items:
            self._all_items.remove(file_path)
        self.history = [p for p in self.history if p != file_path]
        self.history_index = max(0, min(self.history_index, len(self.history) - 1))
        self._refresh_type_filter_panel()
        self.statusBar().showMessage(f"Moved to Recycle Bin: {file_name}", 3000)
        return True

    def _delete_grid_item(self, path):
        """Delete on a thumbnail: trash that file. The viewer only changes when
        it was showing it; closing the grid then shows the grid's selection."""
        current = path == self.current_image
        if current and self._open_document() is not None:
            self.status.showMessage("Close the document before deleting it")
            return
        if current:
            self._release_current_media()
            self._grid_paused_media = False
        if not self._trash_playlist_item(path):
            if current:
                self._load_playlist_item(path, update_history=False)
                self._grid_paused_media = self._pause_media_for_minimize()
            return
        if current:
            self.current_image = None
            self.image_label.clear()
        self._thumb_grid.remove_item(path)

    def open_paths(self, paths, source="opened", append=False):
        """Open files/folders given by a drop or on the command line (Explorer's
        "Open with" / default-app launch passes the file as an argument).

        A single file uses the standalone open path (its folder becomes the
        playlist). Multiple paths, or any folder, build a mixed playlist that
        walks images, videos, GIFs, PDFs, EPUBs, and CBR/CBZ archives.
        With *append*, everything — a single file included — is added to the
        current list instead. Returns True if anything was opened.
        """
        paths = [p for p in paths if p]
        if not paths:
            return False
        from random_image_viewer import project_file
        projects = [p for p in paths if project_file.is_project(p) and os.path.isfile(p)]
        if projects:
            return self.open_project(projects[0])       # 💼 a painting saved to carry on with
        if append:
            return self._load_playlist(paths, source=source, append=True)
        if len(paths) == 1 and not os.path.isdir(paths[0]):
            return self._open_local_path(paths[0], source=source)
        return self._load_playlist(paths, source=source)

    def _open_local_path(self, file_path, source="opened"):
        """Open a local file or folder (PDF, EPUB, image, video, or directory).

        Returns True if the path was handled, False otherwise. Used by drop and
        clipboard paste handlers to share the same loading logic.
        """
        if not file_path:
            return False

        # --- PDF ---
        if is_pdf_file(file_path):
            print(f"PDF {source}: {file_path}")
            self._load_pdf(file_path)
            return True

        # --- EPUB ---
        if is_epub_file(file_path):
            print(f"EPUB {source}: {file_path}")
            self._load_epub(file_path)
            return True

        # --- CBR / CBZ (comic archive) ---
        if is_cbr_file(file_path):
            print(f"CBR {source}: {file_path}")
            self._load_cbr(file_path)
            return True

        # --- Image / Video file ---
        from random_image_viewer.constants import MEDIA_EXTENSIONS
        ext = os.path.splitext(file_path)[1].lower()
        if ext in MEDIA_EXTENSIONS and os.path.isfile(file_path):
            print(f"Media file {source}: {file_path}")
            self._close_pdf()
            self._close_epub()
            self._close_cbr()
            # Load the parent folder so navigation works
            parent_folder = os.path.dirname(file_path)
            self.folder = parent_folder
            # Opening a file explicitly is a request to see it, so make sure its
            # own type is visible rather than filtering the thing just opened.
            self._hidden_types.discard(ext)
            self._set_playlist_items(get_images_in_folder(parent_folder))
            self.history.clear()
            self.history_list.clear()
            self.history_list.repaint()
            self.current_image = None
            self.history_index = -1
            self.update_image_info()
            self._update_title()
            if file_path in self.images:
                self.current_index = self.images.index(file_path)
            self._display_image_with_lut_preview(file_path)
            self.add_to_history(file_path)
            self.current_image = file_path
            self.update_image_info(file_path)
            self.set_status_path(file_path)
            if self._auto_advance_active:
                self.timer_remaining = self.timer_spin.value()
                self._update_ring()
            self._reset_timer()
            self.status.showMessage(f"Loaded: {os.path.basename(file_path)} ({len(self.images)} files in folder)")
            return True

        # --- Folder ---
        if os.path.isdir(file_path):
            print(f"Folder {source}: {file_path}")
            # A single dropped folder is just a one-element playlist.
            return self._load_playlist([file_path], source=source)

        return False

    # ── File-type filter (File Types palette) ──────────────────────────

    @staticmethod
    def _item_type(path):
        """Lowercase extension used as the filter key (".mp4", ".gif", …)."""
        return os.path.splitext(path or "")[1].lower()

    def _playlist_type_counts(self):
        """Map every extension in the unfiltered playlist to its file count."""
        counts = {}
        for path in self._all_items:
            ext = self._item_type(path)
            if ext:
                counts[ext] = counts.get(ext, 0) + 1
        return counts

    def _rebuild_filtered_items(self):
        """Recompute self.images from self._all_items and the hidden-type set.

        Every navigation path (random, sequential, prev/next, go-to-number,
        delete) already reads self.images, so applying a filter is just a
        matter of installing a narrower list here.
        """
        if self._hidden_types:
            hidden = self._hidden_types
            self.images = [path for path in self._all_items
                           if self._item_type(path) not in hidden]
        else:
            self.images = list(self._all_items)
        if self._grid_visible():
            self._refresh_grid()

    def _set_playlist_items(self, items):
        """Install a freshly scanned playlist and apply the current filter.

        Callers load their first item from self.images afterwards, so this
        deliberately does not navigate on its own.
        """
        self._all_items = list(items)
        # Forget hidden types the new playlist has none of, so a folder can
        # never carry an invisible filter for files it does not contain.
        self._hidden_types &= set(self._playlist_type_counts())
        self._rebuild_filtered_items()
        self._refresh_type_filter_panel()

    def _apply_type_filter(self):
        """React to a filter change: narrow the list, then re-anchor the view."""
        previous = self.current_image
        self._rebuild_filtered_items()
        self._refresh_type_filter_panel()
        self._update_title()

        if not self._all_items:
            return
        if not self.images:
            # Everything is hidden. Leave the current item on screen rather
            # than blanking the window, and say why browsing stopped.
            self.status.showMessage(
                "All file types are hidden — check a type to browse again.")
            return
        if previous is not None and previous in self.images:
            self._show_filter_status()
            return

        # The item on screen no longer passes the filter, so move to one that
        # does, honouring the current random/sequential mode.
        if self.random_mode:
            self.show_random_image()
        else:
            self._load_playlist_item(self.images[0])
        self._show_filter_status()

    def _show_filter_status(self):
        """Report the active filter in the status bar."""
        total = len(self._all_items)
        shown = len(self.images)
        if shown == total:
            self.status.showMessage(f"Showing all {total:,} files.")
        else:
            kinds = ", ".join(sorted(
                ext.lstrip(".").upper() for ext in self._playlist_type_counts()
                if ext not in self._hidden_types))
            self.status.showMessage(
                f"Showing {shown:,} of {total:,} files ({kinds or 'none'}).")

    def _refresh_type_filter_panel(self):
        """Push the current type counts / checked state into the panel."""
        win = getattr(self, "_type_filter_window", None)
        if win is None:
            return
        win.set_types(self._playlist_type_counts(), self._hidden_types)
        win.set_summary(len(self.images), len(self._all_items))

    def _on_hidden_types_changed(self, hidden):
        """Slot: the panel's checkboxes changed."""
        self._hidden_types = {str(ext).lower() for ext in hidden}
        self._apply_type_filter()

    def _ensure_type_filter_window(self):
        """Lazy-create the File Types panel and wire its signals."""
        if self._type_filter_window is None:
            win = TypeFilterWindow(self)
            win.types_changed.connect(self._on_hidden_types_changed)
            win.closed.connect(self._on_type_filter_window_closed)
            self._type_filter_window = win
            self._refresh_type_filter_panel()
        return self._type_filter_window

    # ── Thumbnail grid ────────────────────────────────────────────

    def _grid_visible(self):
        grid = getattr(self, '_thumb_grid', None)
        return grid is not None and grid.isVisible()

    def toggle_grid_view(self, on):
        """Lay the thumbnail grid over the canvas, or take it away again.

        The grid is a sibling stacked over the canvas, not a child of it, so
        the canvas and its tool panels stay exactly as they were underneath.
        It is built on first use only, keeping it out of startup.
        """
        if on and not self.images and self._open_document() is None:
            self.status.showMessage("Open a folder first — the grid shows its thumbnails")
            self.grid_view_btn.blockSignals(True)
            self.grid_view_btn.setChecked(False)
            self.grid_view_btn.blockSignals(False)
            return
        grid = getattr(self, '_thumb_grid', None)
        if on:
            if grid is None:
                from random_image_viewer.widgets.thumb_grid import ThumbGrid
                grid = ThumbGrid(self.image_label.parentWidget(), self._settings)
                grid.activated.connect(self._on_grid_activated)
                grid.delete_requested.connect(self._delete_grid_item)
                grid.close_requested.connect(lambda: self.grid_view_btn.setChecked(False))
                grid.open_folder_requested.connect(self.choose_folder)
                grid.file_types_requested.connect(self._grid_show_file_types)
                grid.progress.connect(self._on_grid_progress)
                grid.pages_toggled.connect(self._on_grid_pages_toggled)
                grid.audio_started.connect(self._on_grid_audio_started)
                grid.slideshow_started.connect(self._slideshow_line.wake)
                # ♪ the viewer's own song, shown and driven from its row (no
                # second copy started from the beginning)
                grid.external_song = self._grid_viewer_song
                grid.external_song_toggle = self._grid_viewer_song_toggle
                # The grid slideshow follows the viewer's ⚡ seconds, 🔀 order and
                # ⏭ autoplay-next (clips play to their end before moving on).
                grid.slideshow_settings = lambda: (self.timer_spin.value(), self.random_mode,
                                                   self.autoplay_next_enabled)
                grid.track(self.image_label)
                self._thumb_grid = grid
                # Panels hidden (▣ off or minimal mode): the GRID panel starts hidden too.
                grid.set_panel_visible(self._ui_chrome_visible()
                                       and not getattr(self, '_panels_hidden', False))
            # A running ⚡ slideshow carries on in the grid (and must not keep
            # changing the picture underneath it).
            carry = self._auto_advance_active
            if carry:
                self.timer_button.setChecked(False)
            # Nothing plays behind the grid; picked back up on return.
            self._grid_paused_media = self._pause_media_for_minimize()
            grid.show()
            grid.raise_()
            # With a PDF / EPUB / comic open, the grid starts on its pages.
            self._grid_shows_pages = True
            self._refresh_grid()
            grid.setFocus()
            if carry:
                grid.start_slideshow()
        elif grid is not None and grid.isVisible():
            # The grid's slideshow carries on in the viewer, from the picture it
            # was on — or from the one just double-clicked.
            carry = grid.slideshow_running()
            item = getattr(self, '_grid_open_item', None) or (grid.slideshow_item() if carry else None)
            if item is None and self.current_image is None:
                item = grid.selected_item()     # the file on screen was deleted in the grid
            self._grid_open_item = None
            # ♪ A song playing in the grid goes on in the viewer, where it was.
            song = grid.take_handoff()
            if song is not None and item is None:
                item = song[0]
            grid.hide()
            grid.suspend()
            if item is not None and self._show_grid_item(item):
                self._grid_paused_media = False     # a new item replaces the paused one
            if song is not None and item == song[0] and self.current_image == song[0]:
                self._play_song_from(song[1])
                self._grid_paused_media = False
            if getattr(self, '_grid_paused_media', False):
                self._resume_media_after_minimize()
            self._grid_paused_media = False
            self.image_label.setFocus()
            if carry:
                if self.timer_button.isChecked():
                    self._reset_timer()
                else:
                    self.timer_button.setChecked(True)

    def _open_document(self):
        """(file, page count, current page, show-page method, uses spreads)
        for the open PDF / EPUB / comic archive, or None."""
        if getattr(self, '_pdf_doc', None):
            return (self._pdf_doc.pdf_path, self._pdf_doc.page_count, self._pdf_page,
                    self._show_pdf_page, True)
        if getattr(self, '_epub_doc', None):
            return (self._epub_doc.epub_path, self._epub_doc.page_count, self._epub_page,
                    self._show_epub_page, False)
        if getattr(self, '_cbr_doc', None):
            return (self._cbr_doc.archive_path, self._cbr_doc.page_count, self._cbr_page,
                    self._show_cbr_page, True)
        return None

    def _refresh_grid(self):
        """Fill the grid: the open document's pages, or the folder's items."""
        from random_image_viewer.services.thumbnails import page_item
        grid = self._thumb_grid
        doc = self._open_document()
        # A document opened on its own has no folder list to switch to.
        pages = doc is not None and (getattr(self, '_grid_shows_pages', True) or not self.images)
        grid.set_pages_toggle(doc is not None and bool(self.images), pages)
        if pages:
            path, count, current, _show, _spreads = doc
            grid.set_items([page_item(path, n) for n in range(count)], page_item(path, current))
        else:
            grid.set_items(self.images, self.current_image)

    def _on_grid_pages_toggled(self, pages):
        self._grid_shows_pages = pages
        self._refresh_grid()

    def _play_song_from(self, ms):
        """Play the song in the viewer from *ms* - once it has loaded, as a
        position set before that is lost."""
        label = self.image_label
        player = getattr(label, '_media_player', None)
        if player is None:
            return
        from PySide6.QtMultimedia import QMediaPlayer
        ready = (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia,
                 QMediaPlayer.MediaStatus.BufferingMedia)

        def go():
            label.video_seek(ms)
            if not label.is_video_playing():
                label.video_toggle_play_pause()

        if player.mediaStatus() in ready:
            go()
            return

        def on_status(status):
            if status in ready:
                try:
                    player.mediaStatusChanged.disconnect(on_status)
                except (RuntimeError, TypeError):
                    pass
                if label._media_player is player:     # still the same song
                    go()

        player.mediaStatusChanged.connect(on_status)

    def _grid_viewer_song(self):
        """♪ The song open in the viewer, for its row in the grid: (path, ms,
        duration ms, paused), or None when the viewer has no song loaded."""
        path = self.current_image
        label = getattr(self, 'image_label', None)
        if not path or label is None or not is_audio_file(path):
            return None
        player = getattr(label, '_media_player', None)
        if player is None:
            return None
        from PySide6.QtMultimedia import QMediaPlayer
        playing = player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        return (path, int(player.position()), int(player.duration()), not playing)

    def _grid_viewer_song_toggle(self):
        """♪ Its row clicked in the grid: the viewer's song paused / resumed."""
        label = getattr(self, 'image_label', None)
        if label is not None:
            label.video_toggle_play_pause()

    def _on_grid_audio_started(self, path):
        """♪ A song started in the grid: the one playing in the viewer stops,
        so only one plays at a time."""
        if self._music_playing():
            self.image_label.video_toggle_play_pause()
        self._grid_paused_media = False

    def _on_grid_activated(self, path):
        """A thumbnail was double-clicked: close the grid and show that item
        (closing the grid shows it, see :meth:`toggle_grid_view`)."""
        self._grid_open_item = path
        self.grid_view_btn.setChecked(False)

    def _show_grid_item(self, path):
        """Show a grid item in the viewer: a page of the open document (snapped
        to its spread) or a playlist item. True if the view changed."""
        from random_image_viewer.services.thumbnails import split_page_item
        page = split_page_item(path)
        if page is not None:
            doc = self._open_document()
            if doc is None or os.path.normcase(doc[0]) != os.path.normcase(page[0]):
                return False
            _path, _count, current, show_page, spreads = doc
            target = self._spread_anchor(page[1]) if spreads else page[1]
            if target == current:
                return False
            self.clear_lines()
            show_page(target)
            return True
        if path == self.current_image:
            return False
        self._load_playlist_item(path)
        if path in self.images:
            self.current_index = self.images.index(path)
        return True

    def toggle_slideshow(self):
        """Tab: start / stop the slideshow — the grid's ▶ while the grid is
        open, the viewer's ⚡ auto-advance otherwise."""
        if self._grid_visible():
            self._thumb_grid.toggle_slideshow()
            on = self._thumb_grid.slideshow_running()
        elif self._auto_advance_has_content():
            self.timer_button.toggle()
            on = self._auto_advance_active
        else:
            return
        self.status.showMessage("Slideshow on" if on else "Slideshow off", 2000)

    def _on_grid_progress(self, done, total):
        """Status-bar progress for the thumbnails around the grid's view."""
        if not self._grid_visible():
            return
        if total and done < total:
            self.status.showMessage(f"Thumbnails {done * 100 // total}%  ({done}/{total})")
        else:
            # (what the grid shows: a PDF's / comic's pages are its items, and
            # the file list is empty then - it said "0 items")
            grid = self.__dict__.get('_thumb_grid')
            count = len(getattr(grid, '_items', None) or self.images)
            self.status.showMessage(f"Thumbnails ready · {count} items", 3000)

    def _grid_show_file_types(self):
        if self.type_filter_btn.isChecked():
            self._show_type_filter_window()
        else:
            self.type_filter_btn.setChecked(True)

    def _toggle_type_filter_window(self, checked):
        """Show/hide the File Types panel from the toolbar button."""
        if checked:
            self._show_type_filter_window()
        else:
            self._hide_type_filter_window()

    def _show_type_filter_window(self):
        """Show the panel near its toolbar button on first open."""
        win = self._ensure_type_filter_window()
        self._refresh_type_filter_panel()
        if win.isVisible():
            win.raise_()
            return
        target = self._type_filter_window_pos
        if target is None:
            btn = getattr(self, "type_filter_btn", None)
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
                w = win.sizeHint().width() or win.width() or 200
                h = win.sizeHint().height() or win.height() or 220
                x = max(geom.left(), min(target.x(), geom.right() - w))
                y = max(geom.top(), min(target.y(), geom.bottom() - h))
                win.move(x, y)
            except Exception:
                win.move(target)
        win.show()
        win.raise_()

    def _hide_type_filter_window(self):
        """Hide the panel; remember its position."""
        win = getattr(self, "_type_filter_window", None)
        if win is not None and win.isVisible():
            try:
                self._type_filter_window_pos = win.pos()
            except Exception:
                pass
            win.hide()

    def _on_type_filter_window_closed(self):
        """Handle the panel's close button: remember pos, un-check the toolbar."""
        win = getattr(self, "_type_filter_window", None)
        if win is not None:
            try:
                self._type_filter_window_pos = win.pos()
            except Exception:
                pass
        btn = getattr(self, "type_filter_btn", None)
        if btn is not None:
            btn.blockSignals(True)
            btn.setChecked(False)
            btn.blockSignals(False)

    # ── Mixed playlist (folder / multi-drop with images + docs) ─────────

    def _is_document_path(self, path):
        """Return True if *path* is a PDF, EPUB, or CBR/CBZ document."""
        if not path:
            return False
        return is_pdf_file(path) or is_epub_file(path) or is_cbr_file(path)

    def _in_playlist(self):
        """True if there is a multi-item playlist anchored on the current item."""
        return (bool(self.images)
                and self.current_image is not None
                and self.current_image in self.images)

    def _load_playlist(self, paths, source="dropped", append=False):
        """Build a unified playlist from *paths* (files and/or folders).

        The actual recursive walk runs on a background :class:`QThread` via
        :class:`PlaylistScanner` so the GUI stays responsive when the user
        drops a folder containing tens of thousands of files. The first
        playlist item is loaded from :meth:`_finish_playlist` once the
        worker emits ``finished``. With *append* the scanned items are added
        to the current list by :meth:`_append_to_playlist` and the view stays
        where it is.

        Returns True if a scan was started, False if the request was rejected
        (e.g. another scan is already running, or no paths were given).
        """
        if not paths:
            return False

        # Re-entrancy guard: a scan is already in progress. We ignore the new
        # request rather than building a half-merged playlist.
        if self._scan_in_progress:
            self.status.showMessage(
                "Already scanning a folder — please wait for the current "
                "scan to finish."
            )
            return False

        self._remember_folders(paths)       # 📂 (the dialog, a drop, the recent list itself)
        append = append and bool(self._all_items)
        if not append:
            # Adding keeps whatever is on screen; replacing starts afresh.
            self._close_pdf()
            self._close_epub()
            self._close_cbr()

        # First folder in the drop is remembered for self.folder (used by
        # status text / open-in-explorer). Loose files don't define a folder.
        first_folder = None
        for p in paths:
            if p and os.path.isdir(p):
                first_folder = p
                break

        self._scan_append = append
        self._begin_scan(list(paths), source=source, first_folder=first_folder)
        return True

    def _begin_scan(self, paths, source, first_folder=None, mode="playlist"):
        """Start a background :class:`PlaylistScanner` for *paths*.

        Sets a wait cursor, shows an initial status message and wires the
        worker's signals to :meth:`_on_scan_progress` /
        :meth:`_on_scan_finished` / :meth:`_on_scan_cancelled`.
        """
        self._scan_in_progress = True
        self._scan_source = source
        self._scan_first_folder = first_folder

        QApplication.setOverrideCursor(Qt.WaitCursor)
        self._scan_wait_cursor_active = True
        self.status.showMessage(f"Scanning folder… 0 files found ({source})")

        thread = QThread(self)
        worker = PlaylistScanner(paths, mode=mode)
        worker.moveToThread(thread)

        thread.started.connect(worker.run)
        worker.progress.connect(self._on_scan_progress)
        worker.finished.connect(self._on_scan_finished)
        worker.cancelled.connect(self._on_scan_cancelled)

        # Cleanup: when the worker signals done (either path), quit the
        # thread; when the thread finishes, delete both objects.
        worker.finished.connect(thread.quit)
        worker.cancelled.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)

        self._scan_thread = thread
        self._scan_worker = worker
        thread.start()

    def _restore_scan_cursor(self):
        """Restore the application cursor if we installed a wait cursor."""
        if self._scan_wait_cursor_active:
            QApplication.restoreOverrideCursor()
            self._scan_wait_cursor_active = False

    def _on_scan_progress(self, found, current_dir):
        """Slot: update the status bar with the running file count."""
        # current_dir can be empty (initial emit). Keep the message short so
        # it doesn't push the permanent path label off-screen.
        if current_dir:
            base = os.path.basename(current_dir.rstrip(os.sep)) or current_dir
            self.status.showMessage(
                f"Scanning folder… {found:,} files found — {base}"
            )
        else:
            self.status.showMessage(f"Scanning folder… {found:,} files found")

    def _on_scan_finished(self, items):
        """Slot: scanner completed, build the playlist and load first item."""
        source = self._scan_source
        first_folder = getattr(self, "_scan_first_folder", None)
        append, self._scan_append = self._scan_append, False
        self._scan_in_progress = False
        self._scan_thread = None
        self._scan_worker = None
        self._restore_scan_cursor()

        if append and self._all_items:
            self._append_to_playlist(items, source=source)
        else:
            self._finish_playlist(items, source=source, first_folder=first_folder)

    def _append_to_playlist(self, items, source="dropped"):
        """Add freshly scanned *items* after the current list, skipping any
        already in it. What is on screen, the history and self.folder stay."""
        known = set(self._all_items)
        new = [p for p in items if p not in known]
        if not new:
            self.status.showMessage(
                f"Nothing new to add — all {len(items):,} items {source} are already in the list")
            return False
        self._set_playlist_items(list(self._all_items) + new)
        if self.current_image in self.images:
            self.current_index = self.images.index(self.current_image)
        self._update_title()
        skipped = len(items) - len(new)
        extra = f", {skipped:,} already in it" if skipped else ""
        self.status.showMessage(
            f"Added {len(new):,} items ({source}{extra}) — {len(self._all_items):,} in the list")
        return True

    def _on_scan_cancelled(self):
        """Slot: scanner was cancelled before completion."""
        self._scan_append = False
        self._scan_in_progress = False
        self._scan_thread = None
        self._scan_worker = None
        self._restore_scan_cursor()
        self.status.showMessage("Folder scan cancelled.")

    def _finish_playlist(self, items, source="dropped", first_folder=None):
        """Apply a freshly scanned playlist to viewer state and show first item."""
        if not items:
            msg = f"No supported files {source}."
            self.image_label.setText(msg)
            self.status.showMessage(msg)
            return False

        self.folder = first_folder
        self._set_playlist_items(items)
        self.history.clear()
        self.history_list.clear()
        self.history_list.repaint()
        self.current_image = None
        self.history_index = -1
        self.update_image_info()
        self._update_title()

        if not self.images:
            # The scan found files, but every type in it is unchecked.
            msg = (f"Loaded {len(items):,} items ({source}), but all their file "
                   "types are hidden — check a type in the File Types panel.")
            self.image_label.setText("All file types are hidden.")
            self.status.showMessage(msg)
            return True

        if self.random_mode:
            self.show_random_image()
        else:
            self._load_playlist_item(self.images[0])

        self._reset_timer()
        if len(self.images) == len(items):
            self.status.showMessage(f"Loaded {len(items):,} items ({source}).")
        else:
            self.status.showMessage(
                f"Loaded {len(items):,} items ({source}) — showing "
                f"{len(self.images):,} after the file-type filter."
            )
        return True

    def _load_playlist_item(self, path, jump_to_last_page=False, update_history=True):
        """Load a single playlist item.

        Dispatches to the appropriate document loader (with
        ``from_playlist=True`` so the playlist itself is preserved) or to
        the regular image/video display path. When *jump_to_last_page* is
        True and the item is a document, navigates to its final page after
        load — used when stepping *backwards* into a doc so the user lands
        at the end and the next "previous" press continues the flow. When
        *update_history* is False, the item is loaded without being pushed
        onto the history stack (used by history-back/forward navigation).
        """
        if not path:
            return

        from random_image_viewer import project_file
        if project_file.is_project(path):
            # 💼 A project in the list: opened as its painting. Its picture is
            # slotted in right after it (see _insert_canvas_into_playlist), so
            # next / previous go on through the folder from here - and that
            # load is what goes into the history.
            if os.path.isfile(path):
                self._project_anchor = path
                try:
                    self.open_project(path)
                finally:
                    self._project_anchor = None
            return

        if is_pdf_file(path):
            self._load_pdf(path, from_playlist=True)
            if jump_to_last_page and getattr(self, '_pdf_doc', None):
                last = self._pdf_doc.page_count - 1
                self._show_pdf_page(self._spread_anchor(last))
        elif is_epub_file(path):
            self._load_epub(path, from_playlist=True)
            if jump_to_last_page and getattr(self, '_epub_doc', None):
                self._show_epub_page(self._epub_doc.page_count - 1)
        elif is_cbr_file(path):
            self._load_cbr(path, from_playlist=True)
            if jump_to_last_page and getattr(self, '_cbr_doc', None):
                last = self._cbr_doc.page_count - 1
                self._show_cbr_page(self._spread_anchor(last))
        else:
            # Image, video, or animated GIF.
            self._close_pdf()
            self._close_epub()
            self._close_cbr()
            self.clear_lines()
            self._display_image_with_lut_preview(path)
            self.current_image = path
            self.update_image_info(path)
            self.set_status_path(path)
            if self._auto_advance_active:
                self.timer_remaining = self.timer_spin.value()
                self._update_ring()

        # Add the item to history (works for both media and docs so the
        # random-mode back/forward history can step across types).
        if update_history:
            try:
                self.add_to_history(path)
            except Exception:
                pass

        # Append playlist position to the status bar.
        if self.images:
            try:
                i = self.images.index(path)
            except ValueError:
                return
            current_msg = self.status.currentMessage()
            suffix = f"  [item {i + 1}/{len(self.images)}]"
            if suffix not in current_msg:
                self.status.showMessage(current_msg + suffix)

    def _advance_in_playlist(self, direction):
        """Move *direction* (+1 or -1) items in the current playlist.

        Wraps around the ends. Used by next/previous when the current item
        is a document and the user has reached its last/first page.
        Returns True if navigation actually happened.
        """
        if not self.images:
            return False
        if self.current_image and self.current_image in self.images:
            try:
                idx = self.images.index(self.current_image)
            except ValueError:
                idx = 0
        else:
            idx = 0
        new_idx = (idx + direction) % len(self.images)
        new_path = self.images[new_idx]
        self.clear_lines()
        # When stepping backwards into a doc, land on its last page so the
        # user keeps reading continuously.
        self._load_playlist_item(new_path, jump_to_last_page=(direction < 0))
        return True

    def paste_from_clipboard(self):
        """Open content from the clipboard (Ctrl+V).

        Supported clipboard contents:
        - Raw image data (e.g. screenshots) — saved to a temp PNG and displayed.
        - File URLs — opened via the same path as drag & drop.
        - Plain text containing a local file or folder path — opened directly.
        """
        clipboard = QApplication.clipboard()
        if clipboard is None:
            return
        mime = clipboard.mimeData()
        if mime is None:
            self.status.showMessage("Clipboard is empty")
            return

        # 1) File URLs (e.g. files copied in Explorer)
        if mime.hasUrls():
            for url in mime.urls():
                if url.isLocalFile():
                    if self._open_local_path(url.toLocalFile(), source="pasted"):
                        return
            # fall through to other types if no URL was openable

        # 2) Raw image data (e.g. screenshot / Snipping Tool / browser image copy)
        if mime.hasImage():
            image = clipboard.image()
            if not image.isNull():
                import tempfile
                tmp_dir = os.path.join(tempfile.gettempdir(), "ova_viewer_paste")
                try:
                    os.makedirs(tmp_dir, exist_ok=True)
                except OSError:
                    tmp_dir = tempfile.gettempdir()
                fname = f"pasted_{int(time.time() * 1000)}.png"
                tmp_path = os.path.join(tmp_dir, fname)
                if image.save(tmp_path, "PNG"):
                    print(f"Pasted clipboard image saved to: {tmp_path}")
                    if self._open_local_path(tmp_path, source="pasted"):
                        self.status.showMessage(f"Pasted image: {fname}")
                        return
                self.status.showMessage("Failed to save pasted image")
                return

        # 3) Plain text that resolves to an existing path
        if mime.hasText():
            text = mime.text().strip().strip('"').strip("'")
            if text:
                # Strip optional file:// prefix
                if text.lower().startswith("file:///"):
                    text = text[8:]
                elif text.lower().startswith("file://"):
                    text = text[7:]
                candidate = os.path.expandvars(os.path.expanduser(text))
                if os.path.exists(candidate):
                    if self._open_local_path(candidate, source="pasted"):
                        return
                self.status.showMessage("Clipboard text is not a valid file or folder path")
                return

        self.status.showMessage("Clipboard does not contain an image or file")
