"""Brush presets in the app: one clicked is the brush in hand; the brush in hand kept as one;
written out as a file and brought in again; removed. And the pen report opens and saves.

    .venv/Scripts/python.exe tests/check_brush_presets.py        "check": PASS / FAIL
"""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import isolated            # noqa: E402


def body(v, pump, r, home):
    from PIL import Image
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMessageBox
    from random_image_viewer.drawing import brushes, brush_presets
    from random_image_viewer.services import pen_meter
    from random_image_viewer.widgets.brush_window import BrushWindow
    app = QApplication.instance()
    pic = os.path.join(home, 'pic.png')
    Image.new('RGB', (1000, 700), (120, 120, 120)).save(pic)
    v.display_image(pic); pump(0.6)
    v.toggle_brush_window(True); pump(0.8)
    win = [w for w in QApplication.topLevelWidgets() if isinstance(w, BrushWindow)][0]
    lst = win._presets
    names = [lst.item(i).text() for i in range(lst.count())]
    r['presets shown'] = len(names)
    ok = {}
    ok['the app\'s presets are listed'] = names[:len(brush_presets.STARTERS)] == [p['name'] for p in brush_presets.STARTERS]

    def click(name):
        for i in range(lst.count()):
            if lst.item(i).text() == name:
                lst.setCurrentRow(i)
                lst.itemClicked.emit(lst.item(i))
                pump(0.5)
                return True
        return False

    # one clicked: in hand
    click("Bristle impasto")
    s = v.brush_settings
    ok['a preset clicked is in hand'] = (s['texture'] == brushes.HAIRS and s['body'] == 250 and s['comb'] == 70
                                         and s['mode'] == 'paint' and int(v.line_thickness) == 90)
    click("Palette knife")
    ok['... its mode too'] = v.brush_settings['mode'] == 'knife' and v.brush_settings['texture'] == brushes.KNIFE
    click("Soft airbrush")
    ok['... and its opacity; the one before left nothing behind'] = (
        int(v.line_transparency) == 110 and v.brush_settings['body'] == brushes.DEFAULT_SETTINGS['body']
        and v.brush_settings['soft_softness'] == 85 and v.brush_settings['mode'] == 'paint')
    # it paints
    uw, uh = v._sheet_unrotated()
    v.start_free_draw_stroke(0.2 * uw, 0.5 * uh, 0.8); app.processEvents()
    for j in range(1, 20):
        v.add_free_draw_point((0.2 + 0.03 * j) * uw, 0.5 * uh, 0.8); app.processEvents()
    v.end_free_draw_stroke(); pump(0.4)
    ok['it paints'] = v.has_marks()
    # the brush in hand kept as one
    v.set_brush_setting('spacing', 9)
    path = v.save_brush_preset("Mine, soft")
    pump(0.3)
    names = [lst.item(i).text() for i in range(lst.count())]
    ok['kept as my own'] = bool(path) and os.path.isfile(path) and "Mine, soft" in names
    # written out, removed, brought in again
    out = os.path.join(home, 'to_pass_on')
    shutil.rmtree(out, ignore_errors=True)
    mine = [p for p in brush_presets.list_user() if p['name'] == "Mine, soft"][0]
    file = v.export_brush_preset(mine, out)
    ok['written out'] = bool(file) and os.path.isfile(file)
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
    ok['removed'] = v.delete_brush_preset(mine) and not os.path.exists(path)
    ok['the app\'s own cannot be removed'] = not v.delete_brush_preset(brush_presets.STARTERS[0])
    click("Pencil")
    got = v.import_brush_presets([file]); pump(0.4)
    ok['brought in again, and in hand'] = (len(got) == 1 and v.brush_settings['spacing'] == 9
                                           and v.brush_settings['soft_softness'] == 85 and int(v.line_transparency) == 110)
    # the four thick-paint sliders have their own part, explained
    ok['Thick paint has its own part'] = all(win._sliders[k][0].parentWidget() is win._sections['thick'].body
                                             for k in ('body', 'move', 'heap', 'comb'))
    # the pen report: opens, says something, saves what can be read back
    v.show_pen_report(); pump(0.5)
    text = v._pen().text()
    saved = v.save_pen_recording(os.path.join(home, 'x.ovapen.json'))
    ok['the pen report'] = 'Pen report' in text and bool(saved) and len(pen_meter.load(saved)) >= 1
    v._pen_report_window.hide()
    for section in ('presets', 'thick'):
        win._sections[section].set_open(True)
    win._fit(); pump(0.6)
    win.grab().save(os.path.join(home, 'brush_window.png'))
    r['picture'] = os.path.join(home, 'brush_window.png')
    r.update(ok)
    bad = [k for k, val in ok.items() if not val]
    r['check'] = ('FAIL: ' + '; '.join(bad)) if bad else 'PASS'


shutil.rmtree(os.path.join(HERE, 'iso_brushpresets'), ignore_errors=True)
isolated.run('brushpresets', body)
