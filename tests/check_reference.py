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
