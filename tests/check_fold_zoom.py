"""The colour panel folds to its title row (a click on its title, as Layers and Brush do), and
Ctrl + a right-drag - the pen's side button with Ctrl - zooms where the drag alone pans.

    .venv/Scripts/python.exe tests/check_fold_zoom.py        "check": PASS / FAIL (~12 s)
"""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ['NO_CANVAS'] = '1'
import isolated            # noqa: E402


def body(v, pump, r, home):
    from PIL import Image
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QColor, QMouseEvent, QTabletEvent
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    ok = {}
    # (another program in front while this runs and the app puts its floating panels away)
    v._hide_panels_if_away = lambda: None
    pic = os.path.join(home, 'pic.png')
    im = Image.new('RGB', (800, 600), (200, 40, 30))
    im.paste((30, 60, 200), (400, 0, 800, 600))
    im.save(pic)
    v.display_image(pic); v.current_image = pic; pump(0.6)

    # -- the colour panel
    v.set_line_color('#c8503c')
    v.choose_line_color(); pump(0.5)
    picker = v._color_popup
    whole = picker.height()
    ok['open: whole'] = picker.isVisible() and not picker.folded() and picker._body.isVisible()
    title = picker._title
    with isolated.hands():
        QTest.mouseClick(title, Qt.LeftButton, Qt.NoModifier, QPoint(12, title.height() // 2))
        pump(0.15)      # (what was sent, taken in)
    pump(0.4)
    r['heights: whole, folded'] = [whole, picker.height()]
    ok['a click on the title folds it'] = (picker.folded() and not picker._body.isVisible()
                                           and picker.height() < 60 and picker.isVisible())
    ok['... pinned, so it stays'] = picker.is_pinned()
    ok['... the colour shows beside the title'] = (picker._fold_chip.isVisible()
                                                   and '#c8503c' in picker._fold_chip.styleSheet().lower())
    ok['... its buttons are still there'] = picker._drop_btn.isVisible() and picker._harmony_btn.isVisible()
    v.set_line_color('#3c78c8'); v._sync_color_popup(); pump(0.2)
    ok['... and follows the brush colour'] = '#3c78c8' in picker._fold_chip.styleSheet().lower()
    ok['kept for the next start'] = str(v._settings.value('color_window_folded')).lower() in ('true', '1')
    with isolated.hands():
        QTest.mouseClick(title, Qt.LeftButton, Qt.NoModifier, QPoint(12, title.height() // 2))
        pump(0.15)      # (what was sent, taken in)
    pump(0.4)
    ok['another click opens it again'] = (not picker.folded() and picker._body.isVisible()
                                          and picker.height() > 200)
    # a drag of the title moves it, and is no click
    at = picker.pos()
    with isolated.hands():
        QTest.mousePress(title, Qt.LeftButton, Qt.NoModifier, QPoint(12, 8))
        QTest.mouseMove(title, QPoint(52, 38))
        QTest.mouseRelease(title, Qt.LeftButton, Qt.NoModifier, QPoint(52, 38))
        pump(0.15)      # (what was sent, taken in)
    pump(0.3)
    ok['a drag moves it and does not fold'] = not picker.folded() and (picker.pos() - at).manhattanLength() > 20
    # folded and hidden, shown again pinned: folded as left; opened for a pick: whole
    picker.set_folded(True); pump(0.2)
    picker.hide(); pump(0.2)
    picker.show(); pump(0.4)
    ok['shown again pinned: folded as it was left'] = picker.folded()
    picker.hide(); picker.set_pinned(False); pump(0.1)
    picker.show(); pump(0.4)
    ok['opened for a pick (not pinned): whole'] = not picker.folded() and picker._body.isVisible()
    picker.hide(); pump(0.2)

    # -- Ctrl + right-drag zooms
    label = v.image_label
    v.reset_zoom(); pump(0.3)
    mid = QPoint(label.width() // 2, label.height() // 2)
    off = QPoint(int(label.width() * 0.62), int(label.height() * 0.5))

    def right_drag(start, by, ctrl):
        mods = Qt.ControlModifier if ctrl else Qt.NoModifier
        with isolated.hands():
            QTest.mousePress(label, Qt.RightButton, mods, start)
            for i in range(1, 11):
                # (QTest's own move says nothing of the keys held)
                at = QPointF(start + QPoint(0, by * i // 10))
                QApplication.sendEvent(label, QMouseEvent(QEvent.MouseMove, at, QPointF(label.mapToGlobal(at.toPoint())),
                                                          Qt.NoButton, Qt.RightButton, mods))
                pump(0.01)
            QTest.mouseRelease(label, Qt.RightButton, mods, start + QPoint(0, by))

            pump(0.15)      # (what was sent, taken in)
        pump(0.3)
    def under(point):
        """The sheet point (0..1 across) under a view point."""
        ox, _oy = label._map_label_pos_to_display(QPointF(point))
        return None if ox is None else ox

    ok['fitted at first'] = abs(label.zoom_factor - 1.0) < 1e-6
    before = under(off)
    right_drag(off, -120, True)
    grown = label.zoom_factor
    r['zoom after Ctrl + right-drag up 120 px'] = round(grown, 3)
    ok['Ctrl + right-drag up zooms in (from the fit too)'] = 1.8 < grown < 2.4
    after = under(off)
    r['the point under the pen, before / after'] = [before, after]
    ok['... about where the drag began'] = before is not None and after is not None and abs(before - after) < 3
    pan_was = (label.pan_offset_x, label.pan_offset_y)
    right_drag(off, 60, False)
    ok['without Ctrl the drag pans, as before'] = (abs(label.zoom_factor - grown) < 1e-6
                                                  and abs(label.pan_offset_y - pan_was[1] - 60) < 2)
    right_drag(mid, 200, True)
    ok['Ctrl + right-drag down zooms out'] = label.zoom_factor < grown * 0.45
    ok['no menu, no other picture after it'] = v.current_image == pic

    # the pen's side button: its own events (not always a mouse right-drag on Windows)
    v.reset_zoom(); pump(0.3)

    class Pen:
        def __init__(self, kind, pos, button=Qt.NoButton, mods=Qt.NoModifier):
            self._k, self._p, self._b, self._m = kind, QPointF(pos), button, mods
            self.accepted = False

        def type(self): return self._k
        def position(self): return self._p
        def button(self): return self._b
        def modifiers(self): return self._m
        def accept(self): self.accepted = True

    took = label._pen_button_pan(Pen(QTabletEvent.TabletPress, off, Qt.RightButton, Qt.ControlModifier))
    for i in range(1, 11):
        label._pen_button_pan(Pen(QTabletEvent.TabletMove, off + QPoint(0, -12 * i), mods=Qt.ControlModifier))
    label._pen_button_pan(Pen(QTabletEvent.TabletRelease, off + QPoint(0, -120)))
    pump(0.3)
    ok['the pen\'s side button + Ctrl zooms too'] = took and 1.8 < label.zoom_factor < 2.4
    ok['... and lets go'] = label._pen_pan_last is None
    fitted = label.zoom_factor
    took = label._pen_button_pan(Pen(QTabletEvent.TabletPress, off, Qt.RightButton))
    label._pen_button_pan(Pen(QTabletEvent.TabletMove, off + QPoint(30, 0)))
    label._pen_button_pan(Pen(QTabletEvent.TabletRelease, off + QPoint(30, 0)))
    ok['the side button alone still pans'] = took and abs(label.zoom_factor - fitted) < 1e-6
    v.reset_zoom(); pump(0.2)
    took = label._pen_button_pan(Pen(QTabletEvent.TabletPress, off, Qt.RightButton))
    ok['fitted, no Ctrl: the side button is left alone (its menu)'] = not took
    r.update(ok)
    bad = [k for k, val in ok.items() if not val]
    r['check'] = ('FAIL: ' + '; '.join(bad)) if bad else 'PASS'


shutil.rmtree(os.path.join(HERE, 'iso_fold_zoom'), ignore_errors=True)
isolated.run('fold_zoom', body)
