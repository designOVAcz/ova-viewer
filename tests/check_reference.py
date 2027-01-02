"""The Reference panel (a picture in a floating window of its own) and going on with a
Studio canvas by itself: the canvas becomes a sketch with its layers, the picture goes
into the panel.

    .venv/Scripts/python.exe tests/check_reference.py        "check": PASS / FAIL (~25 s)
"""
import math
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ['NO_CANVAS'] = '1'
os.environ['OVA_GPU_CANVAS'] = '1'
import isolated            # noqa: E402


def body(v, pump, r, home):
    import numpy as np
    from PIL import Image
    from PySide6.QtCore import QPointF, QRect, Qt
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication
    from random_image_viewer.drawing import brushes
    app = QApplication.instance()
    ok = {}
    # (another program in front while this runs - someone working beside it - and the app puts
    # its floating panels away: not what is checked here, and a different check failed each time)
    v._hide_panels_if_away = lambda: None
    # a picture: red on the left, blue on the right
    pic = os.path.join(home, 'ref.png')
    im = Image.new('RGB', (800, 600), (200, 40, 30))
    im.paste((30, 60, 200), (400, 0, 800, 600))
    im.save(pic)
    other = os.path.join(home, 'other.png')
    Image.new('RGB', (300, 500), (40, 160, 70)).save(other)
    v.display_image(pic); pump(0.6)

    def arr(image):
        im8 = image.convertToFormat(QImage.Format_ARGB32)
        return np.frombuffer(im8.constBits(), np.uint8).reshape(im8.height(), im8.bytesPerLine())[
            :, :im8.width() * 4].reshape(im8.height(), im8.width(), 4).astype(np.int16).copy()

    # -- the panel
    ok['its button is there, off'] = hasattr(v, 'reference_btn') and not v.reference_btn.isChecked()
    v.reference_btn.setChecked(True); pump(0.5)
    win = v.__dict__.get('_reference')
    ok['the button shows the panel'] = win is not None and win.isVisible()
    ok['with the picture open in it'] = win is not None and win.path == pic and win.view.has_image()
    if win is None:
        r.update(ok); r['check'] = 'FAIL: no panel'
        return
    ok['a window of its own, on top'] = bool(win.windowFlags() & Qt.WindowStaysOnTopHint) and win.isWindow()
    view = win.view
    t = view.target()
    left = view.colour_at(QPointF(t.x() + t.width() * 0.25, t.center().y()))
    right = view.colour_at(QPointF(t.x() + t.width() * 0.75, t.center().y()))
    ok['it reads the picture\'s colours'] = (left is not None and right is not None
                                              and left.red() > 150 and right.blue() > 150)
    view.picked.emit(left); pump(0.2)
    ok['a colour taken goes to the brush'] = (abs(v.line_color.red() - 200) < 6 and abs(v.line_color.green() - 40) < 6
                                              and abs(v.line_color.blue() - 30) < 6)
    before = view.target().width()
    view.zoom_at(2.0, QPointF(view.width() / 2, view.height() / 2))
    ok['it zooms'] = view.target().width() > before * 1.8
    view.fit()
    ok['... and fits again'] = abs(view.target().width() - before) < 1.0
    win._flip.setChecked(True); pump(0.1)
    flipped = view.colour_at(QPointF(view.target().x() + view.target().width() * 0.25, view.target().center().y()))
    ok['Flip mirrors it'] = flipped is not None and flipped.blue() > 150
    win._flip.setChecked(False)
    win._grey.setChecked(True); pump(0.1)
    grey = view.colour_at(QPointF(view.target().x() + view.target().width() * 0.25, view.target().center().y()))
    ok['Grey shows values'] = grey is not None and abs(grey.red() - grey.blue()) < 3
    win._grey.setChecked(False)
    # the eyedropper (I) picks from it as from the canvas
    from PySide6.QtTest import QTest

    def near(c, rgb):
        return c is not None and all(abs(a - b) < 8 for a, b in zip((c.red(), c.green(), c.blue()), rgb))
    t = view.target()
    on_red = QPointF(t.x() + t.width() * 0.25, t.center().y()).toPoint()
    on_blue = QPointF(t.x() + t.width() * 0.75, t.center().y()).toPoint()
    v.set_line_color('#101010'); v.clear_snapped_palette()
    with isolated.hands():
        QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, on_blue)
        pump(0.15)      # (what was sent, taken in)
    pump(0.2)
    ok['no eyedropper: a click takes nothing'] = near(v.line_color, (16, 16, 16)) and not view.picking
    v.i_shortcut.activated.emit(); pump(0.3)
    ok['I: the panel is picked from'] = v.color_snap_mode and view.picking and 'Eyedropper' in win._hint.text()
    # (looked at as each move is told: with the real pointer lying elsewhere Qt sends the panel
    # a Leave of its own a moment later and the swatch goes, as it should - read after a wait,
    # this failed whenever it did)
    told = []

    def looked(colour, _at):
        swatch = v._color_snap_preview
        told.append(colour is not None and near(colour, (200, 40, 30)) and swatch is not None
                    and swatch.isVisible() and near(swatch.color(), (200, 40, 30)))
    view.hovered.connect(looked)
    with isolated.hands():
        QTest.mouseMove(view, on_red)
        QTest.mouseMove(view, on_red + (on_blue - on_red) / 8)
        pump(0.15)      # (what was sent, taken in)
    view.hovered.disconnect(looked)
    prev = v._color_snap_preview
    ok['the swatch follows over it'] = prev is not None and any(told)
    pump(0.3)
    with isolated.hands():
        QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, on_blue)
        pump(0.15)      # (what was sent, taken in)
    pump(0.3)
    ok['a click takes the colour'] = near(v.line_color, (30, 60, 200))
    ok['... into the palette'] = any(near(QColor(h), (30, 60, 200)) for row in v.snapped_rows for h in row)
    ok['... the eyedropper stays (no tool was in hand)'] = v.color_snap_mode and view.picking
    view.fit()
    t = view.target()
    edge = view.colour_at(QPointF(t.x() + t.width() * 0.5, t.center().y()), 2)
    ok['it averages round the pointer'] = edge is not None and 40 < edge.red() < 190 and 40 < edge.blue() < 190
    with isolated.hands():
        QTest.mouseMove(view, QPointF(3, 3).toPoint())
        pump(0.15)      # (what was sent, taken in)
    pump(0.3)
    ok['off the picture: no swatch'] = t.top() < 4 or not prev.isVisible()
    v.i_shortcut.activated.emit(); pump(0.3)
    ok['I again: put away'] = not v.color_snap_mode and not view.picking and 'Eyedropper' not in win._hint.text()
    v.free_draw_tool_btn.setChecked(True); pump(0.2)
    v.i_shortcut.activated.emit(); pump(0.2)
    with isolated.hands():
        QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, on_red)
        pump(0.15)      # (what was sent, taken in)
    pump(0.4)
    ok['from the brush: a pick, and the brush is back'] = (near(v.line_color, (200, 40, 30)) and not v.color_snap_mode
                                                           and not view.picking and v.free_draw_tool_btn.isChecked())
    v.free_draw_tool_btn.setChecked(False); pump(0.2)
    # Palette: the picture's main colours as a row
    v.clear_snapped_palette()
    win._palette.click(); pump(0.3)
    row = [QColor(h) for h in (v.snapped_rows[-1] if v.snapped_rows else [])]
    ok['Palette: its colours as a row'] = (len(row) == 2 and any(near(c, (200, 40, 30)) for c in row)
                                           and any(near(c, (30, 60, 200)) for c in row))
    ok['another picture shows'] = v.reference_show(other) and win.path == other
    ok['... the last ones kept'] = win.recent[:2] == [other, pic]
    ok['a file that is none: the picture stays'] = (v.reference_show(os.path.join(home, 'nothing.png'))
                                                    and win.path == other)
    # the arrows: through the folder's pictures, by name, round at the ends
    folder = os.path.join(home, 'refs')
    os.makedirs(folder, exist_ok=True)
    for i, n in enumerate(('a2.png', 'a10.png', 'b.jpg', 'a1.png')):
        Image.new('RGB', (60 + 10 * i, 40), (20 * i, 90, 120)).save(os.path.join(folder, n))
    with open(os.path.join(folder, 'notes.txt'), 'w') as f:
        f.write('not a picture')
    order = [os.path.join(folder, n) for n in ('a1.png', 'a2.png', 'a10.png', 'b.jpg')]
    v.reference_show(order[1]); pump(0.1)
    ok['the title says which of how many'] = '(2 / 4)' in win._title.text()
    win._next.click(); pump(0.1)
    ok['next: the one after it by name (10 after 2)'] = win.path == order[2]
    win._next.click(); win._next.click(); pump(0.1)
    ok['... round to the first at the end'] = win.path == order[0]
    win._prev.click(); pump(0.1)
    ok['previous: round to the last'] = win.path == order[3]
    view.stepped.emit(-1); pump(0.1)
    ok['a mouse back button steps too'] = win.path == order[2]
    v.reference_show(other); pump(0.1)
    win.close(); pump(0.3)
    ok['closed: the button off'] = not win.isVisible() and not v.reference_btn.isChecked()
    v.reference_btn.setChecked(True); pump(0.3)
    ok['shown again with the same picture'] = win.isVisible() and win.path == other
    v.reference_btn.setChecked(False); pump(0.3)

    # -- Studio's picture in the panel, the canvas alone in the window
    from PySide6.QtCore import QSize
    label = v.image_label

    def canvas_in_view():
        """Where the canvas and the picture side lie in the view: (canvas left, its
        width, its height, the picture side's left)."""
        b = v.pixmap_cache[v.current_image]
        off = v._studio_offset(b)
        fitted = QSize(off + b.width(), b.height()).scaled(label.size(), Qt.KeepAspectRatio)
        zw = int(fitted.width() * label.zoom_factor)
        s = zw / float(off + b.width())
        x0 = (label.width() - zw) // 2 + int(label.pan_offset_x)
        return x0, b.width() * s, b.height() * s, x0 + off * s

    def view_px(x, y):
        c = v._view_pixmap().toImage().pixelColor(int(x), int(y))
        return c.red(), c.green(), c.blue()
    v.toggle_studio_float(True); pump(1.2)
    ok['float: Studio goes on with it'] = v.studio_mode and v.studio_btn.isChecked()
    ok['the panel is Studio\'s picture side'] = (win.isVisible() and win.studio and win._studio.isChecked()
                                                 and win.path == pic and win._title.text().startswith('Studio'))
    x0, cw, ch, px = canvas_in_view()
    r['float: the canvas in the view'] = [round(x0), round(cw), round(ch), round(px), label.width(), label.height()]
    ok['the canvas fills the window, in the middle'] = (
        abs(x0 + cw / 2.0 - label.width() / 2.0) < 3 and x0 >= -1 and x0 + cw <= label.width() + 1
        and (cw > 0.93 * label.width() or ch > 0.93 * label.height()))
    t = view.target()
    ok['the panel shows the picture'] = (near(view.colour_at(QPointF(t.x() + t.width() * 0.25, t.center().y())), (200, 40, 30))
                                         and near(view.colour_at(QPointF(t.x() + t.width() * 0.75, t.center().y())), (30, 60, 200)))
    if px < label.width() - 12:
        got = view_px((px + label.width()) / 2.0, label.height() / 2.0)
        back = v.canvas_color
        r['float: beside the canvas'] = got
        ok['no picture beside the canvas in the window'] = all(abs(a - b) < 12 for a, b in zip(
            got, (back.red(), back.green(), back.blue())))
    # the window's effects reach the panel's picture
    v.grayscale_value = 100
    v.enhancement_cache.clear()
    v.display_image(v.current_image); pump(0.8)
    grey = view.colour_at(QPointF(view.target().x() + view.target().width() * 0.25, view.target().center().y()))
    r['float: the panel through grey'] = [grey.red(), grey.green(), grey.blue()] if grey else None
    ok['an effect on: the panel\'s picture through it'] = grey is not None and abs(grey.red() - grey.blue()) < 12
    v.grayscale_value = 0
    v.enhancement_cache.clear()
    v.display_image(v.current_image); pump(0.8)
    back_red = view.colour_at(QPointF(view.target().x() + view.target().width() * 0.25, view.target().center().y()))
    ok['... off again: the picture as it is'] = near(back_red, (200, 40, 30))
    # the window's grids lie over the panel's picture
    plain = arr(view.grab().toImage())
    was = (dict(v._comp_grids), v.__dict__.get('_comp_grids_shown', True), v.crosshair_overlay)
    v.crosshair_overlay = True
    v._refresh_grid_view(); pump(0.5)
    crossed = arr(view.grab().toImage())
    ok['a crosshair on: over the panel\'s picture too'] = int((np.abs(crossed - plain).max(2) > 30).sum()) > 200
    v.crosshair_overlay = False
    from random_image_viewer.drawing import comp_grids
    some = ['thirds']
    if some:
        v._comp_grids = {some[0]: 0}
        v._comp_grids_shown = True
        v._refresh_grid_view(); pump(0.5)
        gridded = arr(view.grab().toImage())
        ok['a grid on: over the panel\'s picture too'] = int((np.abs(gridded - plain).max(2) > 20).sum()) > 200
    v._comp_grids, v._comp_grids_shown = was[0], was[1]
    v.crosshair_overlay = was[2]
    v._refresh_grid_view(); pump(0.5)
    ok['grids off: the picture plain again'] = int((np.abs(arr(view.grab().toImage()) - plain).max(2) > 20).sum()) < 50
    # another picture in the window: the panel follows, the canvas fitted anew (a tall one)
    v.display_image(other); pump(1.0)
    x0, cw, ch, px = canvas_in_view()
    ok['another picture: the panel follows'] = (win.path == other and win.studio and near(view.colour_at(
        QPointF(view.target().center())), (40, 160, 70)))
    ok['... and its canvas is fitted'] = abs(x0 + cw / 2.0 - label.width() / 2.0) < 3 and ch > 0.93 * label.height()
    ok['the last ones are a reference\'s own'] = pic not in win.recent[:1] or win.recent[0] != pic
    # the view moved by hand is kept; fitted again when asked
    label.zoom_factor *= 1.5
    v._smart_zoom_display(); pump(0.3)
    moved = label.zoom_factor
    v.display_image(other); pump(0.4)
    ok['a view moved by hand is left alone'] = abs(label.zoom_factor - moved) < 1e-6
    v.reset_zoom(); pump(0.4)
    x0, cw, ch, px = canvas_in_view()
    ok['fit: the canvas again'] = abs(x0 + cw / 2.0 - label.width() / 2.0) < 3 and ch > 0.93 * label.height()
    # the panel's arrows are the window's next / previous here
    stepped = []
    real_next, real_prev = v.show_next_image, v.show_previous_image
    v.show_next_image = lambda: stepped.append(1)
    v.show_previous_image = lambda: stepped.append(-1)
    win._next.click(); win._prev.click(); pump(0.1)
    v.show_next_image, v.show_previous_image = real_next, real_prev
    ok['the arrows: the window\'s next / previous'] = stepped == [1, -1] and win.path == other
    # off: the picture beside the canvas again
    v.display_image(pic); pump(0.8)
    win._studio.click(); pump(1.0)
    x0, cw, ch, px = canvas_in_view()
    ok['off: both sides in the window again'] = (v.studio_mode and not win.studio and not win._studio.isChecked()
                                                 and abs(label.zoom_factor - 1.0) < 1e-6
                                                 and px + cw <= label.width() + 2)
    ok['... the panel a reference again'] = win._title.text().startswith('Reference') and win.path == pic
    got = view_px(px + cw / 4.0, label.height() / 2.0)
    r['float off: the picture side'] = got
    ok['... the picture side shows in the window'] = got[0] > 150 and got[2] < 90
    # on again from the panel, then the panel closed: back beside the canvas
    win._studio.click(); pump(1.0)
    ok['on again from the panel'] = win.studio and v.__dict__.get('_studio_float_on') is True
    win.close(); pump(1.0)
    ok['the panel closed: beside the canvas again'] = (not v.studio_float and v.studio_mode
                                                       and abs(label.zoom_factor - 1.0) < 1e-6)
    # Studio off and on with the choice made: it comes up floating
    v.toggle_studio_float(True); pump(0.8)
    v.toggle_studio_mode(False); pump(0.8)
    ok['Studio off: no longer its side'] = not win.studio and abs(label.zoom_factor - 1.0) < 1e-6
    v.toggle_studio_mode(True); pump(1.0)
    ok['Studio on again: floating, as chosen'] = win.studio and win.isVisible() and label.zoom_factor > 1.05
    v.toggle_studio_float(False); pump(0.6)
    v.toggle_studio_mode(False); pump(0.8)
    v.free_draw_tool_btn.setChecked(False); pump(0.2)
    win.close(); pump(0.3)
    v.display_image(pic); pump(0.6)

    # the panel and Studio meet: synced by itself, no button pressed
    v.toggle_studio_mode(True); pump(0.8)
    ok['Studio alone, the choice off: the picture beside the canvas'] = (not v.__dict__.get('_studio_float_on')
                                                                       and not win.isVisible())
    v.reference_btn.setChecked(True); pump(1.2)
    ok['the panel opened in Studio: Studio\'s picture, by itself'] = (
        win.isVisible() and win.studio and win.path == pic and v.reference_btn.isChecked()
        and v.image_label.zoom_factor > 1.05)
    win._studio.click(); pump(0.8)
    ok['its Studio button off: a reference of its own, and stays'] = not win.studio and win.isVisible()
    v.display_image(other); pump(0.6)
    ok['... another picture in the window leaves it'] = not win.studio and win.path == pic
    v.display_image(pic); pump(0.6)
    v.toggle_studio_mode(False); pump(0.8)
    v.toggle_studio_mode(True); pump(1.2)
    ok['Studio taken with the panel open: synced by itself'] = win.studio and win.path == pic and v.studio_float
    v.toggle_studio_float(False); pump(0.6)
    v.toggle_studio_mode(False); pump(0.8)
    v.free_draw_tool_btn.setChecked(False); pump(0.2)
    win.close(); pump(0.3)
    v.display_image(pic); pump(0.6)

    # -- a Studio canvas, on by itself
    ok['not in Studio: nothing happens'] = v.continue_on_canvas() is None and v.current_image == pic
    v.toggle_studio_mode(True); pump(0.8)
    v.set_wet_canvas(False)
    v.free_draw_tool_btn.setChecked(True); pump(0.2)
    v.set_brush_setting('mode', 'paint')
    v.set_brush_texture(brushes.OIL); pump(0.3)
    v.line_thickness = 50
    uw, uh = v._sheet_unrotated()

    def stroke(y, colour):
        v.line_color = QColor(colour); v.line_transparency = 255
        v.start_free_draw_stroke(0.05 * uw, y * uh, 0.7); app.processEvents()
        for j in range(1, 31):
            v.add_free_draw_point((0.05 + 0.35 * j / 30) * uw, (y + 0.02 * math.sin(j / 4.0)) * uh, 0.7)
            app.processEvents()
        v.end_free_draw_stroke(); pump(0.6)
    stroke(0.30, QColor(240, 220, 40))
    stroke(0.55, QColor(40, 200, 90))
    stroke(0.78, QColor(230, 230, 240))
    pump(1.5)
    base = v.pixmap_cache[v.current_image]
    w, h = base.width(), base.height()
    canvas_before = arr(v._render_sheet_part(QRect(0, 0, w, h), 1))
    layers_before = list(v.layers)
    marks_before = sum(len(layer.marks['drawn_free_strokes']) for layer in v.layers)
    sketch = v.continue_on_canvas(); pump(2.0)
    ok['it makes a sketch'] = bool(sketch) and v.current_image == sketch and os.path.basename(sketch).startswith('sketch_')
    ok['Studio is off'] = not v.studio_mode and not v.studio_btn.isChecked()
    if sketch:
        sbase = v.pixmap_cache[sketch]
        ok['the sketch is the canvas\'s size'] = (sbase.width(), sbase.height()) == (w, h)
        ok['the layers went with it, as they are'] = (all(a is b for a, b in zip(v.layers, layers_before))
                                                      and len(v.layers) == len(layers_before))
        ok['... with their strokes'] = sum(len(layer.marks['drawn_free_strokes']) for layer in v.layers) == marks_before == 3
        now = arr(v._render_sheet_part(QRect(0, 0, w, h), 1))
        d = np.abs(now - canvas_before)
        r['the sketch against the Studio canvas'] = [round(float(d.mean()), 3), int((d.max(2) > 24).sum())]
        ok['the sketch looks as the canvas did'] = d.mean() < 0.5 and (d.max(2) > 24).mean() < 0.002
        ok['the picture kept none of the painting'] = pic not in v.__dict__.get('_kept_paintings', {})
        ok['the picture is in the Reference panel'] = win.isVisible() and win.path == pic and v.reference_btn.isChecked()
        # painting goes on, and undo works across the move
        stroke(0.15, QColor(200, 60, 160)); pump(1.0)
        more = arr(v._render_sheet_part(QRect(0, 0, w, h), 1))
        ok['painting goes on'] = float(np.abs(more - now).mean()) > 0.05
        v.undo_last_line(); pump(1.0)
        ok['undo takes the new stroke off'] = float(np.abs(arr(v._render_sheet_part(QRect(0, 0, w, h), 1)) - now).mean()) < 0.05
        v.undo_last_line(); pump(1.0)
        fewer = arr(v._render_sheet_part(QRect(0, 0, w, h), 1))
        ok['... and one from before the move'] = float(np.abs(fewer - now).mean()) > 0.05
        v.redo_last_line(); pump(1.0)
        ok['redo brings it back'] = float(np.abs(arr(v._render_sheet_part(QRect(0, 0, w, h), 1)) - now).mean()) < 0.05
        # back on the picture: it is the plain picture, the sketch keeps its painting
        v.clear_lines(keep=True)           # (as going to another picture does: the painting put aside)
        v.display_image(pic); pump(1.0)
        ok['the picture again: no paint on it'] = not any(layer.has_content() for layer in v.layers)
        v.clear_lines(keep=True)
        v.display_image(sketch); pump(1.5)
        back = arr(v._render_sheet_part(QRect(0, 0, w, h), 1))
        ok['the sketch again: its painting'] = float(np.abs(back - now).mean()) < 0.5
    win.close(); pump(0.2)
    r.update(ok)
    bad = [k for k, val in ok.items() if not val]
    r['check'] = ('FAIL: ' + '; '.join(bad)) if bad else 'PASS'


shutil.rmtree(os.path.join(HERE, 'iso_reference'), ignore_errors=True)
isolated.run('reference', body)
