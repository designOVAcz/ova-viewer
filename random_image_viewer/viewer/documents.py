"""PDF, EPUB and comic archives.

A part of the main window (RandomImageViewer inherits DocumentsMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import os

from PySide6.QtGui import QPixmap
from PySide6.QtCore import QThread
from random_image_viewer.image_utils import safe_load_pixmap
from random_image_viewer.pdf_utils import PdfDocument
from random_image_viewer.epub_utils import EpubDocument
from random_image_viewer.cbr_utils import CbrDocument
from random_image_viewer.viewer.window_parts import PdfHiresWorker


class DocumentsMixin:
    
    def _maybe_schedule_pdf_hires(self):
        """Decide whether the current PDF page/spread needs a sharper re-render.

        Runs for single-page and 2/3-page spread PDF views (never for images,
        GIFs or video). At zoom ≤ 1.0 it restores the normal fit-resolution page
        so memory stays low; when zoomed in far enough that the current base
        pixmap would be upscaled, it (re)starts a short debounce before
        rendering at a matching higher resolution on a background thread.
        """
        doc = getattr(self, '_pdf_doc', None)
        if doc is None:
            return
        if self.image_label.is_animation_playing():
            return

        zoom = getattr(self.image_label, 'zoom_factor', 1.0)

        # Back at (or below) 100%: drop any hi-res render and restore the normal
        # fit-resolution base so we don't keep a big pixmap around.
        if zoom <= 1.0:
            if self._pdf_hires_page != -1:
                self._restore_pdf_base_resolution()
            return

        base = self.pixmap_cache.get(self.current_image)
        if base is None or base.isNull():
            return

        label = self.image_label.size()
        # Longest side the zoomed page/spread will occupy on screen. It fits
        # inside the label, so label long edge × zoom is a safe upper bound.
        required = int(max(label.width(), label.height()) * zoom)
        current_long = max(base.width(), base.height())
        count = self._spread_count()

        # Already sharp enough (current base has at least the needed pixels), or
        # we already have a hi-res render for this exact page/spread at ≥ size.
        if current_long >= required:
            return
        if (self._pdf_hires_page == self._pdf_page
                and self._pdf_hires_count == count
                and self._pdf_hires_target >= required):
            return

        self._pdf_hires_timer.start()

    def _start_pdf_hires_render(self):
        """Kick off the background hi-res render for the current page/spread."""
        doc = getattr(self, '_pdf_doc', None)
        if doc is None:
            return
        zoom = getattr(self.image_label, 'zoom_factor', 1.0)
        if zoom <= 1.0:
            return
        # Don't stack workers; a newer one will be scheduled if still needed.
        if self._pdf_hires_thread is not None and self._pdf_hires_thread.isRunning():
            return

        base = self.pixmap_cache.get(self.current_image)
        if base is None or base.isNull():
            return

        label = self.image_label.size()
        required = int(max(label.width(), label.height()) * zoom)
        count = self._spread_count()
        page = self._pdf_page

        if count > 1:
            # For spreads the long edge is the composite width; scale the whole
            # composite by (required / current width) and pass the target HEIGHT
            # so render_spread_qimage reproduces the same side-by-side layout.
            base_long = max(base.width(), base.height())
            scale = required / base_long if base_long else 1.0
            target = max(1, int(base.height() * scale))
        else:
            target = required  # single page: target is the long edge

        worker = PdfHiresWorker(doc, page, count, target, self)
        worker.ready.connect(self._on_pdf_hires_ready)
        worker.finished.connect(self._on_pdf_hires_finished)
        self._pdf_hires_thread = worker
        self.status.showMessage(f"Sharpening page {page + 1}…")
        worker.start()

    def _on_pdf_hires_finished(self):
        """Clear the worker handle once the QThread has finished."""
        self._pdf_hires_thread = None

    def _on_pdf_hires_ready(self, page, count, target, qimage):
        """Swap in the freshly rendered high-resolution page/spread (main thread)."""
        # Ignore stale results: PDF closed, page/spread changed, or zoomed out.
        if getattr(self, '_pdf_doc', None) is None:
            return
        if page != self._pdf_page or count != self._spread_count():
            return
        if getattr(self.image_label, 'zoom_factor', 1.0) <= 1.0:
            return
        if qimage is None or qimage.isNull():
            return

        pixmap = QPixmap.fromImage(qimage)
        if pixmap.isNull():
            return

        # Replace the base pixmap for this page so display/zoom paths pick up the
        # sharper raster, then invalidate derived caches and redraw.
        self.pixmap_cache[self.current_image] = pixmap
        self.original_pixmap = pixmap
        self._pdf_hires_page = page
        self._pdf_hires_count = count
        self._pdf_hires_target = target
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if hasattr(self, '_lut_process_cache'):
            self._lut_process_cache.clear()
        self._last_processed_image = None
        self._last_processed_has_lut = False
        # Full redraw so any LUT/enhancements re-apply at the new resolution.
        self.display_image(self.current_image)
        zoom = getattr(self.image_label, 'zoom_factor', 1.0)
        self.status.showMessage(f"Zoom: {zoom:.1f}x (sharp)")

    def _restore_pdf_base_resolution(self):
        """Drop the hi-res render and reload the normal fit-resolution page."""
        self._pdf_hires_timer.stop()
        self._pdf_hires_page = -1
        self._pdf_hires_count = 1
        self._pdf_hires_target = 0
        doc = getattr(self, '_pdf_doc', None)
        if doc is None:
            return
        path = self.current_image
        if not path:
            return
        base, error = safe_load_pixmap(path)
        if error or base is None or base.isNull():
            return
        self.pixmap_cache[path] = base
        self.original_pixmap = base
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if hasattr(self, '_lut_process_cache'):
            self._lut_process_cache.clear()
        self._last_processed_image = None
        self._last_processed_has_lut = False
        self.display_image(path)

    def _load_pdf(self, pdf_path, from_playlist=False):
        """Open a PDF for on-demand page-by-page viewing.

        When *from_playlist* is True the doc is being loaded as one item
        of a mixed playlist (`self.images`); in that case we keep the
        playlist + history intact and just point `current_image` at the
        PDF's path.
        """
        # Close any previously open PDF, EPUB, or CBR
        self._close_pdf()
        self._close_epub()
        self._close_cbr()

        self._pdf_name = os.path.basename(pdf_path)
        self.status.showMessage(f"Opening PDF: {self._pdf_name} …")

        try:
            self._pdf_doc = PdfDocument(pdf_path)
        except Exception as e:
            self.image_label.setText(f"Failed to open PDF: {e}")
            self.status.showMessage("PDF open failed")
            return

        self._pdf_page = 0  # 0-based current page
        page_count = self._pdf_doc.page_count

        if not from_playlist:
            # Reset viewer state (standalone document mode)
            self.folder = None
            self._set_playlist_items([])
            self.history.clear()
            self.history_list.clear()
            self.history_list.repaint()
            self.current_image = None
            self.history_index = -1
            self.update_image_info()

            if self.random_mode:
                self.random_mode = False
                if hasattr(self, 'random_mode_btn'):
                    self.random_mode_btn.setChecked(False)
        else:
            # Playlist mode: keep self.images/history; just point current_image
            # at this doc so playlist index lookups work.
            self.current_image = pdf_path
            self.update_image_info(pdf_path)

        self.setWindowTitle(
            f"Ova Viewer - {self._pdf_name} ({page_count} pages)")

        # Show PDF page nav in toolbar
        self._pdf_page_spin.blockSignals(True)
        self._pdf_page_spin.setRange(1, page_count)
        self._pdf_page_spin.setValue(1)
        self._pdf_page_spin.blockSignals(False)
        self._pdf_total_label.setText(f"/ {page_count}")
        self._pdf_nav_widget.show()

        # Apply persisted spread mode: sync toolbar checks, range label, and
        # disable drawing tools while in 2/3-page spread.
        in_spread = self._pdf_spread_mode != "single"
        self._set_drawing_tools_enabled(not in_spread)
        self._sync_pdf_spread_ui()

        # Show first page (or first spread)
        self._show_pdf_page(0)
        self._reset_timer()
        self.status.showMessage(
            f"Loaded PDF: {self._pdf_name} ({page_count} pages) — "
            f"use arrows/middle-click to browse, or type page number in toolbar")

    def _spread_count(self):
        """Return number of pages per spread for the current view mode."""
        return {"single": 1, "2page": 2, "3page": 3}.get(
            getattr(self, "_pdf_spread_mode", "single"), 1)

    def _spread_anchor(self, page_num, count=None):
        """Snap *page_num* down to the start of its spread (multiples of count)."""
        if count is None:
            count = self._spread_count()
        if count <= 1:
            return page_num
        return (page_num // count) * count

    def set_pdf_spread_mode(self, mode):
        """Switch single / 2-page / 3-page spread view and refresh the display."""
        if mode not in ("single", "2page", "3page"):
            return
        if mode == self._pdf_spread_mode:
            # Still re-sync UI in case checked state was clicked off
            self._sync_pdf_spread_ui()
            return
        self._pdf_spread_mode = mode
        try:
            self._settings.setValue("pdf_spread_mode", mode)
        except Exception:
            pass

        # Drawing tools are disabled while in 2/3-page spread because
        # coordinates would have to be split across pages.
        in_spread = mode != "single"
        if in_spread:
            self.clear_lines()
        self._set_drawing_tools_enabled(not in_spread)

        self._sync_pdf_spread_ui()

        # If a PDF is open, snap current page to a spread anchor and refresh.
        if getattr(self, "_pdf_doc", None):
            anchor = self._spread_anchor(self._pdf_page)
            self._show_pdf_page(anchor)
        # Same for CBR/CBZ.
        if getattr(self, "_cbr_doc", None):
            anchor = self._spread_anchor(self._cbr_page)
            self._show_cbr_page(anchor)

    def _sync_pdf_spread_ui(self):
        """Update toolbar button + range label + context-menu checks."""
        mode = self._pdf_spread_mode
        # Toolbar button checked actions
        for m, act in getattr(self, "_pdf_spread_actions", {}).items():
            try:
                act.setChecked(m == mode)
            except Exception:
                pass
        # Range label visible only in 2/3-page mode and only with a PDF or
        # CBR open (EPUB doesn't support spreads).
        label = getattr(self, "_pdf_range_label", None)
        if label is not None:
            active_doc = getattr(self, "_pdf_doc", None) or getattr(self, "_cbr_doc", None)
            current_page = self._pdf_page if getattr(self, "_pdf_doc", None) else getattr(self, "_cbr_page", 0)
            if active_doc and mode != "single":
                count = self._spread_count()
                start = self._spread_anchor(current_page, count)
                end = min(start + count - 1, active_doc.page_count - 1)
                if start == end:
                    label.setText(f"  [{start + 1}]")
                else:
                    label.setText(f"  [{start + 1}-{end + 1}]")
                label.show()
            else:
                label.setText("")
                label.hide()

    def _set_drawing_tools_enabled(self, enabled):
        """Enable/disable line/free-draw toolbar buttons (used in spread mode)."""
        for name in (
            "line_tool_btn", "hline_tool_btn", "free_line_tool_btn",
            "free_draw_tool_btn", "lasso_fill_btn", "polygon_fill_btn", "polyline_btn",
            "rect_fill_btn", "frame_fill_btn", "ellipse_fill_btn",
            "triangle_fill_btn", "gradient_fill_btn",
            "antialiasing_btn", "pen_pressure_btn",
            "brush_size_widget", "line_opacity_widget",
            "line_color_btn", "undo_line_btn", "redo_line_btn",
        ):
            btn = getattr(self, name, None)
            if btn is not None:
                try:
                    btn.setEnabled(enabled)
                except Exception:
                    pass

    def _show_pdf_page(self, page_num):
        """Render and display a single PDF page (or a 2/3-page spread)."""
        if not self._pdf_doc:
            return
        page_num = max(0, min(page_num, self._pdf_doc.page_count - 1))

        # Snap to spread anchor so 2/3-page mode always starts on a multiple.
        count = self._spread_count()
        page_num = self._spread_anchor(page_num, count)
        self._pdf_page = page_num

        # A different page invalidates any high-resolution render we were holding
        # for the previous page; the base pixmap below is the fit-resolution one.
        self._pdf_hires_timer.stop()
        self._pdf_hires_page = -1
        self._pdf_hires_count = 1
        self._pdf_hires_target = 0

        if count > 1:
            img_path = self._pdf_doc.render_spread(page_num, count)
        else:
            img_path = self._pdf_doc.render_page(page_num)
        if not img_path:
            self.image_label.setText(f"Failed to render page {page_num + 1}")
            return

        self._display_image_with_lut_preview(img_path)
        self.current_image = img_path
        self.update_image_info(img_path)
        self.set_status_path(img_path)

        total = self._pdf_doc.page_count
        if count > 1:
            end = min(page_num + count - 1, total - 1)
            if end == page_num:
                msg = f"{self._pdf_name}  —  page {page_num + 1} / {total}"
            else:
                msg = (f"{self._pdf_name}  —  pages "
                       f"{page_num + 1}-{end + 1} / {total}")
        else:
            msg = f"{self._pdf_name}  —  page {page_num + 1} / {total}"
        self.status.showMessage(msg)

        # Keep toolbar spinner in sync (always shows the left/anchor page)
        self._pdf_page_spin.blockSignals(True)
        self._pdf_page_spin.setValue(page_num + 1)
        self._pdf_page_spin.blockSignals(False)

        # Update the spread range label next to the spinner
        self._sync_pdf_spread_ui()

        # Pre-fetch nearby pages/spreads in background
        if count > 1:
            self._pdf_doc.prefetch_spread_around(page_num, count)
        else:
            self._pdf_doc.prefetch_around(page_num)

        # If the user was already zoomed in, sharpen the new page/spread too.
        if getattr(self.image_label, 'zoom_factor', 1.0) > 1.0:
            self._maybe_schedule_pdf_hires()

    def _go_to_image_or_page(self):
        """Ctrl+G handler: jump to PDF/EPUB/CBR page or image number."""
        if getattr(self, '_pdf_doc', None):
            self._pdf_go_to_page()
        elif getattr(self, '_epub_doc', None):
            self._epub_go_to_page()
        elif getattr(self, '_cbr_doc', None):
            self._cbr_go_to_page()
        else:
            self._go_to_image()

    def _go_to_image(self):
        """Show an input dialog to jump to a specific image by number."""
        if not self.images:
            return
        from PySide6.QtWidgets import QInputDialog
        total = len(self.images)
        current = 1
        if self.current_image and self.current_image in self.images:
            try:
                current = self.images.index(self.current_image) + 1
            except ValueError:
                current = 1
        num, ok = QInputDialog.getInt(
            self, "Go to Image",
            f"Image number (1\u2013{total}):",
            value=current, minValue=1, maxValue=total)
        if ok:
            img_path = self.images[num - 1]
            self.clear_lines()
            self._display_image_with_lut_preview(img_path)
            self.add_to_history(img_path)
            self.current_image = img_path
            self.update_image_info(img_path)
            self.set_status_path(img_path)

    def _pdf_go_to_page(self):
        """Show an input dialog to jump to a specific PDF page."""
        if not self._pdf_doc:
            return
        from PySide6.QtWidgets import QInputDialog
        total = self._pdf_doc.page_count
        page, ok = QInputDialog.getInt(
            self, "Go to Page",
            f"Page number (1\u2013{total}):",
            value=self._pdf_page + 1, minValue=1, maxValue=total)
        if ok:
            self._show_pdf_page(page - 1)

    def _on_pdf_page_spin_changed(self, value):
        """User typed or arrow-clicked a page number in the toolbar spinner."""
        if self._pdf_doc:
            self._show_pdf_page(value - 1)
        elif self._epub_doc:
            self._show_epub_page(value - 1)
        elif getattr(self, '_cbr_doc', None):
            self._show_cbr_page(value - 1)

    def _close_pdf(self):
        """Close the current PDF document if one is open."""
        # Stop any pending / running high-resolution zoom render first.
        if hasattr(self, '_pdf_hires_timer'):
            self._pdf_hires_timer.stop()
        self._pdf_hires_page = -1
        self._pdf_hires_count = 1
        self._pdf_hires_target = 0
        worker = getattr(self, '_pdf_hires_thread', None)
        if worker is not None and worker.isRunning():
            worker.wait(2000)
        self._pdf_hires_thread = None
        if hasattr(self, '_pdf_doc') and self._pdf_doc is not None:
            self._pdf_doc.close()
            self._pdf_doc = None
            self._pdf_page = 0
        # Hide nav widget only if no EPUB or CBR is open either
        if (hasattr(self, '_pdf_nav_widget')
                and not getattr(self, '_epub_doc', None)
                and not getattr(self, '_cbr_doc', None)):
            self._pdf_nav_widget.hide()
        # Restore drawing tools and clear the spread range label
        self._set_drawing_tools_enabled(True)
        if hasattr(self, '_pdf_range_label'):
            self._pdf_range_label.hide()
            self._pdf_range_label.setText("")

    # ── EPUB support ────────────────────────────────────────────

    def _load_epub(self, epub_path, from_playlist=False):
        """Open an EPUB for on-demand page-by-page viewing.

        See :meth:`_load_pdf` for the semantics of *from_playlist*.
        """
        self._close_pdf()
        self._close_epub()
        self._close_cbr()

        self._epub_name = os.path.basename(epub_path)
        self.status.showMessage(f"Opening EPUB: {self._epub_name} \u2026")

        try:
            self._epub_doc = EpubDocument(epub_path)
        except Exception as e:
            self.image_label.setText(f"Failed to open EPUB: {e}")
            self.status.showMessage("EPUB open failed")
            return

        self._epub_page = 0
        page_count = self._epub_doc.page_count

        if not from_playlist:
            # Reset viewer state (standalone document mode)
            self.folder = None
            self._set_playlist_items([])
            self.history.clear()
            self.history_list.clear()
            self.history_list.repaint()
            self.current_image = None
            self.history_index = -1
            self.update_image_info()

            if self.random_mode:
                self.random_mode = False
                if hasattr(self, 'random_mode_btn'):
                    self.random_mode_btn.setChecked(False)
        else:
            self.current_image = epub_path
            self.update_image_info(epub_path)

        self.setWindowTitle(
            f"Ova Viewer - {self._epub_name} ({page_count} pages)")

        # Show page nav in toolbar (reuses PDF nav widget)
        self._pdf_page_spin.blockSignals(True)
        self._pdf_page_spin.setRange(1, page_count)
        self._pdf_page_spin.setValue(1)
        self._pdf_page_spin.blockSignals(False)
        self._pdf_total_label.setText(f"/ {page_count}")
        self._pdf_nav_widget.show()

        self._show_epub_page(0)
        self._reset_timer()
        self.status.showMessage(
            f"Loaded EPUB: {self._epub_name} ({page_count} pages) \u2014 "
            f"use arrows/middle-click to browse, or type page number in toolbar")

    def _show_epub_page(self, page_num):
        """Render and display a single EPUB page."""
        if not self._epub_doc:
            return
        page_num = max(0, min(page_num, self._epub_doc.page_count - 1))
        self._epub_page = page_num

        img_path = self._epub_doc.render_page(page_num)
        if not img_path:
            self.image_label.setText(f"Failed to render page {page_num + 1}")
            return

        self._display_image_with_lut_preview(img_path)
        self.current_image = img_path
        self.update_image_info(img_path)
        self.set_status_path(img_path)

        total = self._epub_doc.page_count
        self.status.showMessage(
            f"{self._epub_name}  \u2014  page {page_num + 1} / {total}")

        self._pdf_page_spin.blockSignals(True)
        self._pdf_page_spin.setValue(page_num + 1)
        self._pdf_page_spin.blockSignals(False)

        self._epub_doc.prefetch_around(page_num)

    def _epub_go_to_page(self):
        """Show an input dialog to jump to a specific EPUB page."""
        if not self._epub_doc:
            return
        from PySide6.QtWidgets import QInputDialog
        total = self._epub_doc.page_count
        page, ok = QInputDialog.getInt(
            self, "Go to Page",
            f"Page number (1\u2013{total}):",
            value=self._epub_page + 1, minValue=1, maxValue=total)
        if ok:
            self._show_epub_page(page - 1)

    def _close_epub(self):
        """Close the current EPUB document if one is open."""
        if hasattr(self, '_epub_doc') and self._epub_doc is not None:
            self._epub_doc.close()
            self._epub_doc = None
            self._epub_page = 0
        # Hide nav widget only if no PDF or CBR is open either
        if (hasattr(self, '_pdf_nav_widget')
                and not getattr(self, '_pdf_doc', None)
                and not getattr(self, '_cbr_doc', None)):
            self._pdf_nav_widget.hide()

    # ── CBR / CBZ support ───────────────────────────────────────

    def _load_cbr(self, archive_path, from_playlist=False):
        """Open a CBR/CBZ comic archive for on-demand page viewing.

        See :meth:`_load_pdf` for the semantics of *from_playlist*.
        """
        self._close_pdf()
        self._close_epub()
        self._close_cbr()

        self._cbr_name = os.path.basename(archive_path)
        self.status.showMessage(f"Opening comic: {self._cbr_name} \u2026")

        try:
            self._cbr_doc = CbrDocument(archive_path)
        except Exception as e:
            self.image_label.setText(f"Failed to open comic archive: {e}")
            self.status.showMessage(f"Comic open failed: {e}")
            return

        self._cbr_page = 0
        page_count = self._cbr_doc.page_count

        if not from_playlist:
            # Reset viewer state (standalone document mode)
            self.folder = None
            self._set_playlist_items([])
            self.history.clear()
            self.history_list.clear()
            self.history_list.repaint()
            self.current_image = None
            self.history_index = -1
            self.update_image_info()

            if self.random_mode:
                self.random_mode = False
                if hasattr(self, 'random_mode_btn'):
                    self.random_mode_btn.setChecked(False)
        else:
            self.current_image = archive_path
            self.update_image_info(archive_path)

        self.setWindowTitle(
            f"Ova Viewer - {self._cbr_name} ({page_count} pages)")

        # Show page nav in toolbar (reuses PDF nav widget)
        self._pdf_page_spin.blockSignals(True)
        self._pdf_page_spin.setRange(1, page_count)
        self._pdf_page_spin.setValue(1)
        self._pdf_page_spin.blockSignals(False)
        self._pdf_total_label.setText(f"/ {page_count}")
        self._pdf_nav_widget.show()

        # Apply persisted spread mode (shared with PDF).
        in_spread = self._pdf_spread_mode != "single"
        self._set_drawing_tools_enabled(not in_spread)
        self._sync_pdf_spread_ui()

        self._show_cbr_page(0)
        self._reset_timer()
        self.status.showMessage(
            f"Loaded comic: {self._cbr_name} ({page_count} pages) \u2014 "
            f"use arrows/middle-click to browse, or type page number in toolbar")

    def _show_cbr_page(self, page_num):
        """Render and display a single CBR page (or a 2/3-page spread)."""
        if not self._cbr_doc:
            return
        page_num = max(0, min(page_num, self._cbr_doc.page_count - 1))

        # Snap to spread anchor so 2/3-page mode always starts on a multiple.
        count = self._spread_count()
        page_num = self._spread_anchor(page_num, count)
        self._cbr_page = page_num

        if count > 1:
            img_path = self._cbr_doc.render_spread(page_num, count)
        else:
            img_path = self._cbr_doc.render_page(page_num)
        if not img_path:
            self.image_label.setText(f"Failed to render page {page_num + 1}")
            return

        self._display_image_with_lut_preview(img_path)
        self.current_image = img_path
        self.update_image_info(img_path)
        self.set_status_path(img_path)

        total = self._cbr_doc.page_count
        if count > 1:
            end = min(page_num + count - 1, total - 1)
            if end == page_num:
                msg = f"{self._cbr_name}  \u2014  page {page_num + 1} / {total}"
            else:
                msg = (f"{self._cbr_name}  \u2014  pages "
                       f"{page_num + 1}-{end + 1} / {total}")
        else:
            msg = f"{self._cbr_name}  \u2014  page {page_num + 1} / {total}"
        self.status.showMessage(msg)

        # Keep toolbar spinner in sync (always shows the left/anchor page)
        self._pdf_page_spin.blockSignals(True)
        self._pdf_page_spin.setValue(page_num + 1)
        self._pdf_page_spin.blockSignals(False)

        self._sync_pdf_spread_ui()

        # Pre-fetch nearby pages/spreads in background
        if count > 1:
            self._cbr_doc.prefetch_spread_around(page_num, count)
        else:
            self._cbr_doc.prefetch_around(page_num)

    def _cbr_go_to_page(self):
        """Show an input dialog to jump to a specific CBR page."""
        if not self._cbr_doc:
            return
        from PySide6.QtWidgets import QInputDialog
        total = self._cbr_doc.page_count
        page, ok = QInputDialog.getInt(
            self, "Go to Page",
            f"Page number (1\u2013{total}):",
            value=self._cbr_page + 1, minValue=1, maxValue=total)
        if ok:
            self._show_cbr_page(page - 1)

    def _close_cbr(self):
        """Close the current CBR/CBZ document if one is open."""
        if hasattr(self, '_cbr_doc') and self._cbr_doc is not None:
            try:
                self._cbr_doc.close()
            except Exception:
                pass
            self._cbr_doc = None
            self._cbr_page = 0
        # Hide nav widget only if no PDF or EPUB is open either
        if (hasattr(self, '_pdf_nav_widget')
                and not getattr(self, '_pdf_doc', None)
                and not getattr(self, '_epub_doc', None)):
            self._pdf_nav_widget.hide()
        # Restore drawing tools and clear the spread range label
        self._set_drawing_tools_enabled(True)
        if hasattr(self, '_pdf_range_label'):
            self._pdf_range_label.hide()
            self._pdf_range_label.setText("")
