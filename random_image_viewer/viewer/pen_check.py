"""✒ The pen measured: what it sends, how fast the picture follows, its strokes kept as a file.

A part of the main window (RandomImageViewer inherits PenCheckMixin). The measuring itself is
services/pen_meter.py (no Qt); here it is fed and shown."""
import math
import os
import time

from PySide6.QtWidgets import QFileDialog

from random_image_viewer.services.pen_meter import PenMeter


class PenCheckMixin:
    def _pen(self):
        """The window's pen meter (made when first asked for)."""
        meter = self.__dict__.get('_pen_meter')
        if meter is None:
            meter = self._pen_meter = PenMeter()
        return meter

    # -- the pressure fitted to the hand ---------------------------------
    #
    # A pen's pressure runs 0..1 over the tablet's whole range; a light hand uses the lower
    # part of it only (0.60 at most, in the first report made) and never has the brush at
    # full size or strength. "Full at": the pressure that counts as a full press - what is
    # above is full too. One number for the pen, whatever the brush (the brush's own
    # Firmness bends the curve below it).

    def pen_pressure_top(self):
        top = self.__dict__.get('_pen_top')
        if top is None:
            try:
                top = float(self._settings.value("pen_pressure_top", 1.0))
            except (TypeError, ValueError):
                top = 1.0
            top = self._pen_top = max(0.2, min(1.0, top))
        return top

    def set_pen_pressure_top(self, top):
        top = self._pen_top = max(0.2, min(1.0, float(top)))
        self._settings.setValue("pen_pressure_top", top)
        self.status.showMessage("✒ The pen's full pressure: its whole range" if top >= 1.0 else
                                f"✒ A press of {top:.2f} now counts as a full one", 6000)
        return top

    def fit_pen_pressure(self):
        """The hand's hard press (pen_meter.hard_press) made the full one."""
        hard = self._pen().hard_press()
        if hard is None:
            self.status.showMessage("✒ Too few pen strokes to tell yet - draw a dozen, some pressed hard", 6000)
            return None
        # (a little above it, in steps of 0.05: the hard press reaches full, not every stroke)
        return self.set_pen_pressure_top(min(1.0, math.ceil((hard + 0.02) * 20.0) / 20.0))

    def _pen_pressure(self, pressure):
        """The pen's *pressure* as the strokes take it."""
        top = self.__dict__.get('_pen_top') or self.pen_pressure_top()
        if top >= 1.0 or pressure is None:
            return pressure
        return min(1.0, pressure / top)

    def _pen_text(self):
        top = self.pen_pressure_top()
        line = ("Full pressure at: 1.00 (the tablet's whole range)" if top >= 1.0 else
                f"Full pressure at: {top:.2f} (fitted to the hand; the numbers below are the pen's own)")
        return line + "\n\n" + self._pen().text()

    def _pen_note_down(self, x, y, pressure):
        try:
            label = self.__dict__.get('image_label')
            pen = bool(label is not None and label._pen_down_recently())
            self._pen().down(x, y, pressure, self.__dict__.get('_tablet_tilt') if pen else None, pen,
                             self._sheet_unrotated(), 1.0 / self._view_scale())
        except Exception as e:
            print(f"pen meter: {e!r}")

    def _pen_note_move(self, x, y, pressure):
        meter = self.__dict__.get('_pen_meter')
        if meter is not None:
            meter.move(x, y, pressure, self.__dict__.get('_tablet_tilt'))

    def _pen_note_up(self):
        meter = self.__dict__.get('_pen_meter')
        if meter is not None:
            meter.up()

    def _pen_watch_frames(self, canvas):
        """The card's canvas says when it has shown a picture: how long after the pen."""
        try:
            canvas.frameSwapped.connect(lambda: self._pen().frame())
        except Exception as e:
            print(f"pen meter: no frame times ({e!r})")

    def show_pen_report(self):
        from random_image_viewer.widgets.pen_report_window import PenReportWindow
        win = self.__dict__.get('_pen_report_window')
        if win is None:
            win = self._pen_report_window = PenReportWindow(self._pen_text, self)
            win.save_requested.connect(self.save_pen_recording)
            win.fit_requested.connect(self.fit_pen_pressure)
            win.whole_requested.connect(lambda: self.set_pen_pressure_top(1.0))
            win.clear_requested.connect(lambda: self._pen().clear())
        win.show()
        win.raise_()
        win.activateWindow()

    def save_pen_recording(self, path=None):
        """The pen's last strokes as a file (tests/pens/ is where the replay check looks)."""
        meter = self._pen()
        if not meter.strokes:
            self.status.showMessage("✒ No strokes to save yet", 4000)
            return None
        if not path:
            here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            folder = os.path.join(here, 'tests', 'pens')
            if not os.path.isdir(os.path.join(here, 'tests')):
                folder = os.path.expanduser('~')
            else:
                os.makedirs(folder, exist_ok=True)
            name = time.strftime("pen-%Y%m%d-%H%M.ovapen.json")
            path, _ = QFileDialog.getSaveFileName(self, "Save the pen's strokes", os.path.join(folder, name),
                                                  "Pen recording (*.ovapen.json)")
        if not path:
            return None
        n = meter.save(path)
        self.status.showMessage(f"✒ {n} strokes saved to {path}", 6000)
        return path
