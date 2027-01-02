"""The palette panel's wheel button: the colour harmonies of the brush colour, and the
one chosen added to the palette as a row.

    .venv/Scripts/python.exe tests/check_harmony.py        "check": PASS / FAIL (~10 s)
"""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ['NO_CANVAS'] = '1'
import isolated            # noqa: E402


def body(v, pump, r, home):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from random_image_viewer.drawing import okhsl
    from random_image_viewer.widgets.harmony_popup import harmonies
    ok = {}
    # (another program in front while this runs - someone working beside it - and the app puts
    # its floating panels away: not what is checked here, and a different check failed each time)
    v._hide_panels_if_away = lambda: None

    def hsl(hex_colour):
        c = QColor(hex_colour)
        return okhsl.from_rgb(c.redF(), c.greenF(), c.blueF())

    def turn(a, b):
        """Degrees round the wheel from colour a to colour b (0..360)."""
        return ((hsl(b)[0] - hsl(a)[0]) * 360.0) % 360.0

    def about(x, want, by=4.0):
        return abs(((x - want + 180.0) % 360.0) - 180.0) <= by

    base = '#c8503c'
    sets = {name: colours for name, _what, colours in harmonies(base)}
    r['sets'] = sets
    ok['eight sets of a colour'] = list(sets) == ['Opposite', 'Split opposite', 'Neighbours', 'Triad', 'Tetrad',
                                                  'Square', 'Tints & shades', 'Tones']
    ok['the base is in every one, as it is'] = all(base in c for c in sets.values())
    ok['the opposite is across the wheel'] = len(sets['Opposite']) == 2 and about(turn(base, sets['Opposite'][1]), 180)
    ok['a triad: thirds'] = [about(turn(base, c), t) for c, t in zip(sets['Triad'], (0, 120, 240))] == [True] * 3
    ok['split opposite: beside the opposite'] = (about(turn(base, sets['Split opposite'][1]), 150)
                                                 and about(turn(base, sets['Split opposite'][2]), 210))
    ok['neighbours: either side'] = (about(turn(base, sets['Neighbours'][0]), 330)
                                     and about(turn(base, sets['Neighbours'][2]), 30))
    ok['a square: quarters'] = [about(turn(base, c), t) for c, t in zip(sets['Square'], (0, 90, 180, 270))] == [True] * 4
    ok['a tetrad: two pairs'] = [about(turn(base, c), t) for c, t in zip(sets['Tetrad'], (0, 60, 180, 240))] == [True] * 4
    light = hsl(base)[2]
    ok['the hue turns, the lightness stays'] = all(abs(hsl(c)[2] - light) < 0.02
                                                   for n in ('Opposite', 'Triad', 'Square') for c in sets[n])
    lights = [hsl(c)[2] for c in sets['Tints & shades']]
    ok['tints & shades: dark to light, one hue'] = (len(lights) == 5 and lights == sorted(lights)
                                                    and lights[-1] - lights[0] > 0.4)
    sats = [hsl(c)[1] for c in sets['Tones']]
    ok['tones: down to grey'] = len(sats) == 4 and sats == sorted(sats, reverse=True) and sats[-1] < 0.03
    grey = harmonies('#808080')
    ok['a grey: its tints & shades only'] = [n for n, _w, _c in grey] == ['Tints & shades']

    # -- in the panel
    def offered():
        # (the popup watches the app's presses to close itself, and the watcher set last is
        # asked first: the filter that keeps a hand on the real mouse out goes before it again)
        shown = win.show_harmonies()
        if shown is not None:
            QApplication.instance().removeEventFilter(v._no_hands)
            QApplication.instance().installEventFilter(v._no_hands)
        return shown
    v.clear_snapped_palette()
    v.set_line_color(base)
    v._show_snap_palette_window(); pump(0.4)
    win = v._snap_palette_window
    ok['the wheel button is in the title row'] = win._harmony_btn.isVisible() and not win._harmony_btn.icon().isNull()
    popup = offered(); pump(0.4)
    ok['it offers the brush colour\'s harmonies'] = (popup.isVisible() and [row.name for row in popup.rows] == list(sets)
                                                     and popup.rows[3].colours == sets['Triad'])
    with isolated.hands():
        QTest.mouseClick(popup.rows[3], Qt.LeftButton)
        pump(0.15)      # (what was sent, taken in)
    pump(0.4)
    ok['a click: the triad is a row of the palette'] = v.snapped_rows == [sets['Triad']]
    ok['... shown in the panel'] = len(win._picked_swatches) == 3
    ok['... and the popup is gone'] = win._harmony_popup is None or not win._harmony_popup.isVisible()
    row = v.add_harmony_to_palette('Opposite', sets['Opposite']); pump(0.2)
    ok['another one: the colour already there is not doubled'] = (row == [sets['Opposite'][1]]
                                                                  and v.snapped_rows == [sets['Triad'], row])
    ok['one all there already: nothing added'] = (v.add_harmony_to_palette('Triad', sets['Triad']) == []
                                                  and len(v.snapped_rows) == 2)
    v.set_line_color('#3c78c8'); pump(0.1)
    popup = offered(); pump(0.3)
    ok['it follows the brush colour'] = popup.rows[0].colours[0] == '#3c78c8'
    ok['the button again puts it away'] = offered() is None and win._harmony_popup is None
    popup = offered(); pump(0.3)
    with isolated.hands():
        QTest.mouseClick(win._header, Qt.LeftButton)
        pump(0.15)      # (what was sent, taken in)
    pump(0.3)
    ok['a press elsewhere puts it away, nothing taken'] = win._harmony_popup is None and len(v.snapped_rows) == 2
    # -- the same wheel in the colour picker's top row
    v.clear_snapped_palette()
    v.set_line_color(base)
    v.choose_line_color(); pump(0.5)
    picker = v._color_popup
    ok['the picker has the wheel too'] = picker.isVisible() and picker._harmony_btn.isVisible()
    popup = picker.show_harmonies()
    QApplication.instance().removeEventFilter(v._no_hands)
    QApplication.instance().installEventFilter(v._no_hands)
    pump(0.4)
    ok['... offering its colour\'s harmonies'] = popup.isVisible() and popup.rows[0].colours == sets['Opposite']
    with isolated.hands():
        QTest.mouseClick(popup.rows[0], Qt.LeftButton)
        pump(0.15)      # (what was sent, taken in)
    pump(0.4)
    ok['a click there: the row in the palette'] = v.snapped_rows == [sets['Opposite']]
    ok['... and the picker is still open'] = picker.isVisible()
    picker.hide(); pump(0.2)
    r.update(ok)
    bad = [k for k, val in ok.items() if not val]
    r['check'] = ('FAIL: ' + '; '.join(bad)) if bad else 'PASS'


shutil.rmtree(os.path.join(HERE, 'iso_harmony'), ignore_errors=True)
isolated.run('harmony', body)
