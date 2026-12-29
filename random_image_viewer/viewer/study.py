"""◧⏱ A study session: a canvas beside each picture of a folder, a time for each; every
study kept as a picture, and at the end all of them on one sheet.

It is made of what was there: ◧ Studio (the canvas beside the picture), the slideshow's
clock, and the export that lays the sheet again from its marks. What the session adds is
the keeping: leaving a picture saves "reference | study" into the session's folder, and
finish_study() puts them on a sheet and shows it.

A part of the main window (RandomImageViewer inherits StudyMixin)."""
import os
import re
import time

from PySide6.QtCore import QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QImage, QPainter
from PySide6.QtWidgets import QToolButton

from random_image_viewer import about, colour_profile
from random_image_viewer.image_utils import is_animated_image, is_video_file


class StudyMixin:
    def _study_root(self):
        """Where sessions are kept: a folder of its own in Pictures."""
        over = os.environ.get('OVA_STUDY_DIR')
        if over:
            return over
        home = os.path.expanduser("~")
        pictures = os.path.join(home, "Pictures")
        return os.path.join(pictures if os.path.isdir(pictures) else home, "Ova Viewer studies")

    def study_running(self):
        s = self.__dict__.get('_study')
        return bool(s and s.get('running'))

    # -- before: how long, how many -------------------------------------------------

    def show_study_setup(self):
        from random_image_viewer.widgets.study_card import StudySetupCard
        if self.study_running():
            self.finish_study()
            return
        card = self.__dict__.get('_study_setup')
        if card is None:
            card = self._study_setup = StudySetupCard(self)
            card.start.connect(self._study_setup_start)
        folder = os.path.basename(self.folder.rstrip("\\/")) if self.images and self.folder else ""
        if self.images and not folder:
            folder = f"{len(self.images)} pictures"
        card.show_for(folder, self._settings.value("study_seconds", 120, type=int),
                      self._settings.value("study_count", 10, type=int))

    def _study_setup_start(self, seconds, count, other):
        self._settings.setValue("study_seconds", int(seconds))
        self._settings.setValue("study_count", int(count))
        # (a moment later: the card is put away first, the folder dialog comes up over the window)
        QTimer.singleShot(0, lambda: self.start_study(seconds, count, ask_folder=other))

    # -- the session ----------------------------------------------------------------

    def start_study(self, seconds, count=0, folder=None, out=None, ask_folder=False):
        """*seconds* a picture (0: no clock, → goes on), *count* pictures (0: until stopped),
        from *folder* (None: the pictures open now). *out*: the session's folder."""
        if self.study_running():
            self.finish_study()
        scanning_before = bool(self._scan_in_progress)
        if folder:
            self._load_playlist([folder], source="study session")
        elif ask_folder:
            self.choose_folder()
            if not self._scan_in_progress or scanning_before:
                self.status.showMessage("Study session: no folder chosen", 4000)
                return False
        elif not self.images:
            self.status.showMessage("Study session: open a folder of pictures first", 4000)
            return False
        self._study = {
            'seconds': max(0, int(seconds)), 'count': max(0, int(count)),
            'out': out or os.path.join(self._study_root(), time.strftime("%Y-%m-%d %H.%M.%S")),
            'files': {},        # picture -> its study's file
            'marks': {},        # picture -> the marks it was saved with (not saved twice the same)
            'left': set(),      # the pictures gone past
            'running': False,
        }
        self._study_wait()
        return True

    def _study_wait(self):
        """The folder is still being read: the session starts when its first picture is up."""
        s = self.__dict__.get('_study')
        if s is None:
            return
        if self._scan_in_progress:
            QTimer.singleShot(100, self._study_wait)
            return
        QTimer.singleShot(0, self._study_begin)

    def _study_begin(self):
        s = self.__dict__.get('_study')
        if s is None or s['running']:
            return
        if not self.images:
            self._study = None
            self.status.showMessage("Study session: no pictures in that folder", 4000)
            return
        s['was'] = (bool(self._auto_advance_active), self.timer_spin.value())
        if self._fps_mode:
            self.timer_unit_btn.setChecked(False)       # (seconds a picture, not a film)
        if not self.studio_mode:
            self.studio_btn.setChecked(True)            # -> toggle_studio_mode: canvas, brush, colours
        if s['seconds']:
            self.timer_spin.setValue(s['seconds'])
            if self._auto_advance_active:
                self._reset_timer()
            else:
                self.timer_button.setChecked(True)
        elif self._auto_advance_active:
            self.timer_button.setChecked(False)
        s['running'] = True
        self._study_chip_update()
        each = self._study_time_text(s['seconds'])
        self.status.showMessage(
            f"◧ Study session: paint on the left what you see on the right - {each}. "
            "Each study is kept; click ■ Study at the bottom to finish", 9000)

    @staticmethod
    def _study_time_text(seconds):
        if not seconds:
            return "no clock, → for the next picture"
        return f"{seconds // 60} min a picture" if seconds % 60 == 0 else f"{seconds} s a picture"

    def _study_leaving(self):
        """The picture is about to change (clear_lines): its study is kept first."""
        s = self.__dict__.get('_study')
        if not s or not s['running'] or s.get('busy'):
            return
        path = self.current_image
        if not path:
            return
        self._study_keep()
        if path not in s['left']:
            s['left'].add(path)
            if s['count'] and len(s['left']) >= s['count']:
                QTimer.singleShot(0, self.finish_study)     # (that was the last one)
        QTimer.singleShot(0, self._study_chip_update)

    def _study_time_up(self):
        """The clock ran out on a picture. True: it was the session's last, and the session
        is over (the slideshow does not go on)."""
        s = self.__dict__.get('_study')
        if not s or not s['running']:
            return False
        if s['count'] and len(s['left'] | {self.current_image}) >= s['count']:
            self.finish_study()
            return True
        return False

    def _study_keep(self):
        """The picture and what is painted beside it, as one PNG in the session's folder -
        when something is painted, and not again while nothing changed."""
        s = self._study
        path = self.current_image
        if (not path or not os.path.isfile(path) or is_video_file(path) or is_animated_image(path)
                or not any(layer.has_content() for layer in self.layers)):
            return None
        s['busy'] = True
        try:
            if self.__dict__.get('_flow') is not None:
                self._halo_settle_finish()      # (paint still running: kept where it is)
            marks = self._marks_signature()
            if s['marks'].get(path) == marks and path in s['files']:
                return s['files'][path]
            parts = self._export_parts()
            rect = parts.get('both') or parts.get('picture')
            if rect is None:
                return None
            self._export_weave_over = True
            try:
                image = self._render_sheet_part(rect, 1)
            finally:
                self._export_weave_over = False
            try:
                self._export_weave(image, rect, 1)      # the canvas's texture
            except Exception as e:
                print(f"study: canvas texture left out: {e!r}")
            file = s['files'].get(path)
            if file is None:
                os.makedirs(s['out'], exist_ok=True)
                stem = re.sub(r'[^\w\- ]+', '_', os.path.splitext(os.path.basename(path))[0]).strip() or "study"
                file = os.path.join(s['out'], f"{len(s['files']) + 1:02d} {stem[:60]}.png")
            if colour_profile.tagged(image).save(file, 'PNG'):
                s['files'][path] = file
                s['marks'][path] = marks
                return file
        except Exception as e:
            print(f"study: not kept: {e!r}")
        finally:
            s['busy'] = False
        return None

    def finish_study(self):
        """The session is over: the last study kept, the sheet made and shown, the clock
        as it was before (◧ Studio stays: the last study is still on it)."""
        s = self.__dict__.get('_study')
        if not s or not s['running']:
            self._study = None
            self._study_chip_update()
            return None
        self._study_keep()
        s['running'] = False
        timer, seconds = s['was']
        if self._auto_advance_active != timer:
            self.timer_button.setChecked(timer)
        self.timer_spin.setValue(seconds)
        files = [f for f in s['files'].values() if os.path.isfile(f)]
        self._study_chip_update()
        self._study_last = s
        self._study = None
        if not files:
            self.status.showMessage("Study session over - nothing was painted, so nothing was kept", 6000)
            return None
        sheet = self._study_sheet(sorted(files), s)
        sheet_file = os.path.join(s['out'], "session.png")
        colour_profile.tagged(sheet).save(sheet_file, 'PNG')
        s['sheet'] = sheet_file
        from random_image_viewer.widgets.study_card import StudySheetCard
        card = self.__dict__.get('_study_sheet_card')
        if card is None:
            card = self._study_sheet_card = StudySheetCard(self)
            card.open_folder.connect(self._study_open_folder)
            card.again.connect(self.show_study_setup)
        n = len(files)
        card.show_sheet(sheet, f"{n} stud{'y' if n == 1 else 'ies'} kept in {s['out']}")
        self.status.showMessage(f"◧ Study session over: {n} kept in {s['out']}", 8000)
        return sheet_file

    def _study_open_folder(self):
        s = self.__dict__.get('_study_last')
        if s and os.path.isdir(s['out']):
            self.open_in_explorer(('file:///' if os.name == "nt" else 'file://')
                                  + os.path.join(s['out'], "session.png").replace("\\", "/"))

    def _study_sheet(self, files, s):
        """The session on one sheet: each "reference | study" picture, in one column up to
        three and in two from four, under a line that says what it is."""
        columns = 1 if len(files) <= 3 else 2
        cell_w = 1600 if columns == 1 else 1100
        gap, top = 24, 70
        tiles = []
        for f in files:
            image = QImage(f)
            if not image.isNull():
                tiles.append(image.scaledToWidth(cell_w, Qt.SmoothTransformation)
                             if image.width() > cell_w else image)
        rows = [tiles[i:i + columns] for i in range(0, len(tiles), columns)]
        heights = [max(t.height() for t in row) for row in rows]
        width = gap + columns * (cell_w + gap)
        height = top + sum(heights) + gap * len(rows) + gap
        sheet = QImage(width, max(height, top + gap), QImage.Format_RGB32)
        sheet.fill(QColor('#1d1e21'))
        painter = QPainter(sheet)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        painter.setPen(QColor('#e6e8eb'))
        font = QFont("Segoe UI")
        font.setPixelSize(24)
        painter.setFont(font)
        n = len(tiles)
        text = (f"{n} stud{'y' if n == 1 else 'ies'}  ·  {self._study_time_text(s['seconds'])}"
                f"  ·  {time.strftime('%Y-%m-%d')}")
        painter.drawText(QRect(gap, 0, width - 2 * gap, top), Qt.AlignVCenter | Qt.AlignLeft, text)
        painter.setPen(QColor('#7d838a'))
        painter.drawText(QRect(gap, 0, width - 2 * gap, top), Qt.AlignVCenter | Qt.AlignRight, about.NAME)
        y = top
        for row, h in zip(rows, heights):
            for i, tile in enumerate(row):
                x = gap + i * (cell_w + gap) + (cell_w - tile.width()) // 2
                painter.drawImage(QRectF(x, y + (h - tile.height()) // 2, tile.width(), tile.height()), tile)
            y += h + gap
        painter.end()
        return sheet

    # -- the bar at the bottom: where the session is, and its end -----------------

    def _study_chip_update(self):
        chip = self.__dict__.get('study_chip')
        s = self.__dict__.get('_study')
        if not s or not s['running']:
            if chip is not None:
                chip.hide()
            return
        if chip is None:
            chip = self.study_chip = QToolButton()
            chip.setCursor(Qt.PointingHandCursor)
            chip.setToolTip("The study session: click to finish it and see the sheet of your studies")
            chip.setStyleSheet("QToolButton { border: 1px solid #55595f; border-radius: 8px; padding: 0px 8px;"
                               " color: #e6e8eb; background: transparent; }"
                               "QToolButton:hover { border: 1px solid #ffffff; }")
            chip.clicked.connect(self.finish_study)
            self.statusBar().addPermanentWidget(chip)
        at = len(s['left'] | ({self.current_image} if self.current_image else set()))
        chip.setText(f"■ Study {at}" + (f" / {s['count']}" if s['count'] else "")
                     + (f"  ·  {len(s['files'])} kept" if s['files'] else ""))
        chip.show()

    def _study_fit(self):
        for name in ('_study_setup', '_study_sheet_card'):
            card = self.__dict__.get(name)
            if card is not None:
                card.fit()
