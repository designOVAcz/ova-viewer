"""On a wet canvas a stroke is taken off its layer and put back when its paint has run
(Flow) or bled: is it in the layer's image afterwards - every stroke, not only the first?
(2026-12-16: undo's kept pixels were put back in place of the dried stroke; every stroke
but a layer's first vanished when it dried.)  "check": PASS / FAIL

    .venv/Scripts/python.exe tests/check_wet_paint.py"""
import os, sys, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolated
os.environ['NO_CANVAS'] = '1'
os.environ['OVA_GPU_CANVAS'] = '1'


def body(v, pump, r, home):
    import numpy as np
    from PIL import Image
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication
    from random_image_viewer.drawing import brushes
    app = QApplication.instance()
    pic = os.path.join(home, 'pic.png')
    Image.fromarray(np.full((1500, 1500, 3), 200, np.uint8)).save(pic)
    v.display_image(pic); pump(0.8)
    v.set_sheet_color(QColor('#eeeeee'))
    v.toggle_studio_mode(True); pump(0.8)
    v.free_draw_tool_btn.setChecked(True); pump(0.2)
    v.set_brush_setting('mode', 'paint'); v.set_brush_setting('brush_blend', None)
    v.line_color = QColor('#2040c0'); v.line_thickness = 60
    uw, uh = v._sheet_unrotated()

    def stroke(y):
        x0, x1 = 0.08 * uw, 0.35 * uw
        v.start_free_draw_stroke(x0, y, 0.7); app.processEvents()
        for j in range(1, 41):
            v.add_free_draw_point(x0 + (x1 - x0) * j / 40, y, 0.7); app.processEvents()
        v.end_free_draw_stroke(); app.processEvents()

    def alpha_sum():
        layer = v.active_layer
        img, rect, k = v._layer_canvas(layer, list(v._ordered_marks(layer)))
        im = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        a = np.frombuffer(im.constBits(), np.uint8).reshape(im.height(), im.bytesPerLine())[:, 3:im.width() * 4:4]
        return int(a.astype(np.int64).sum() // 255)

    for name, flow, tex in (('flow watercolour', True, brushes.WATER), ('halo (flow off) watercolour', False, brushes.WATER),
                            ('flow soft', True, brushes.SOFT)):
        while v.has_marks():
            v.undo_last_line(); pump(0.1)
        v.set_wet_canvas(True); v.set_wet_water(60); v.set_wet_flow(flow)
        v.set_brush_texture(tex); pump(0.2)
        out = []
        for i in range(3):
            stroke(uh * (0.3 + 0.12 * i)); pump(0.3)
            v._halo_settle_finish(); pump(1.0)
            out.append(alpha_sum())
        r[name] = {'painted px after strokes 1,2,3': out, 'grows': out[0] > 1000 and out[1] > out[0] * 1.5 and out[2] > out[1] * 1.2}
        v.undo_last_line(); pump(0.3); a = alpha_sum()
        v.redo_last_line(); pump(0.3); b = alpha_sum()
        r[name]['undo/redo'] = [a, b, 'same' if b == out[2] else 'DIFFERENT']

    r['check'] = 'PASS' if all(d['grows'] and d['undo/redo'][2] == 'same' for d in r.values() if isinstance(d, dict)) else 'FAIL'


isolated.run('wetpaint', body)
