"""Save project (the canvas menu, Ctrl+S): written in the background, the app goes on answering.

2027-01-01: the save was written in the call itself - a 70 MB painting held the app 11 s
(stalls.log: project_file._write_snapshot under save_project; Windows' busy cursor and
"not answering"). Now what is saved is taken in a moment and a thread writes it.

- save_project() returns at once, the app answers while the file is written, and the file is
  a whole project: its manifest, its layers' images, a thumbnail (read off the GPU canvas);
- done, the painting counts as saved; a stroke drawn while it was written counts as unsaved;
- a second save while one is written starts none; save_project(wait=True) (closing) is
  written before it returns.

    .venv/Scripts/python.exe tests/check_save_bg.py        "check": PASS / FAIL (~25 s)
"""
import json
import os
import sys
import time
import zipfile

os.environ['OVA_GPU_CANVAS'] = '1'
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolated            # noqa: E402


def body(v, pump, r, home):
    import numpy as np
    from PIL import Image
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
    from random_image_viewer.drawing import brushes, impasto
    app = QApplication.instance()
    # (no dialog may come up in a test)
    QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: ("", ""))
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Discard)
    v._hide_panels_if_away = lambda: None
    pic = os.path.join(home, 'pic.png')
    Image.fromarray(np.zeros((2400, 2400, 3), np.uint8) + 60).save(pic)
    v.display_image(pic); pump(0.8)
    v.set_sheet_color(QColor('#b9b59c')); v.set_canvas_tooth(False); v.set_wet_canvas(False)
    v.toggle_studio_mode(True); pump(0.8)
    v.set_layer_impasto(dict(impasto.DEFAULTS, **impasto.THICK_OIL))
    v.free_draw_tool_btn.setChecked(True); pump(0.2)
    uw, uh = v._sheet_unrotated()
    v.set_brush_texture(brushes.OIL)
    v.line_color = QColor('#f06a20')
    v.line_thickness = 160

    def stroke(x):
        v.start_free_draw_stroke(x * uw, 0.15 * uh, 0.9); app.processEvents()
        for j in range(1, 31):
            v.add_free_draw_point(x * uw, (0.15 + 0.7 * j / 30) * uh, 0.9); app.processEvents()
        v.end_free_draw_stroke(); app.processEvents(); pump(0.3)

    for i in range(6):
        stroke(0.1 + 0.15 * i)
    pump(0.5)
    ova = os.path.join(home, 'painting.ova')
    if os.path.exists(ova):
        os.remove(ova)
    v._project_path, v._project_picture = ova, v.current_image     # (as after Save as: no dialog)

    t = time.perf_counter()
    began = v.save_project()
    call_ms = (time.perf_counter() - t) * 1000
    under_way = v.__dict__.get('_save_job') is not None
    second = v.save_project()                       # one at a time
    one_thread = sum(1 for th in __import__('threading').enumerate() if th.name == 'save') <= 1
    held, t_end = 0.0, time.perf_counter() + 60
    while v.__dict__.get('_save_job') is not None and time.perf_counter() < t_end:
        t = time.perf_counter()
        app.processEvents()
        held = max(held, (time.perf_counter() - t) * 1000)
        time.sleep(0.005)
    pump(0.2)
    ok = {'save_project returns at once': bool(began) and call_ms < 400.0,
          'the writing goes on after it': under_way,
          'a second save meanwhile starts none': bool(second) and one_thread,
          'the app answers while it is written': held < 250.0,
          'the file is there': os.path.isfile(ova) and not os.path.exists(ova + '.saving'),
          'the painting counts as saved': not v.project_unsaved()}
    r['the call held (ms)'] = round(call_ms, 1)
    r['longest the app did not answer meanwhile (ms)'] = round(held, 1)
    if ok['the file is there']:
        with zipfile.ZipFile(ova) as zf:
            names = zf.namelist()
            manifest = json.loads(zf.read('manifest.json'))
        r['file MB'] = round(os.path.getsize(ova) / 1e6, 2)
        ok['a whole project: manifest, layers, thumbnail'] = (
            len(manifest.get('layers', [])) == len(v.layers) and 'thumbnail.png' in names
            and any(layer.get('raster') for layer in manifest['layers']))
    # a stroke drawn while a save is written: unsaved after it
    v.save_project()
    stroke(0.5)
    t_end = time.perf_counter() + 60
    while v.__dict__.get('_save_job') is not None and time.perf_counter() < t_end:
        app.processEvents(); time.sleep(0.005)
    ok['a stroke drawn meanwhile is unsaved after it'] = v.project_unsaved()
    # closing: written before it returns
    done = v.save_project(wait=True)
    ok['wait=True: written before it returns'] = bool(done) and v.__dict__.get('_save_job') is None \
        and not v.project_unsaved()
    r.update(ok)
    r['check'] = 'PASS' if all(ok.values()) else 'FAIL: ' + '; '.join(k for k, good in ok.items() if not good)


isolated.run('save_bg', body)
