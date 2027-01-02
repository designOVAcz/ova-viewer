"""The eraser (the brush in Erase mode) is shown by the graphics card alone while it is drawn.

On a flat layer with the canvas's tooth, a flat layer without it, a layer in Multiply and an
impasto layer:
- while the pen is down the rub shows on the canvas (where it passed the paint is gone, beside it
  the paint is as it was), and it is what the layer shows once the pen is up;
- no frame is put together by the CPU for it (_erase_parts never runs) and the rub is not read
  back from the card while it is drawn;
- no pen event of the stroke takes long (the CPU's way: one of 150-450 ms at every stroke);
- when the pen lifts the rub is laid into the layer on the card (nothing read back while the pen
  waits), looks the same at once, and memory has the same once it has caught up;
- on a wet canvas with paint still running the same holds.

    .venv/Scripts/python.exe tests/check_erase_gpu.py        "check": PASS / FAIL (~40 s)
"""
import math
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolated            # noqa: E402

SLOW_MS = 80.0


def body(v, pump, r, home):
    import numpy as np
    from PIL import Image
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication
    from random_image_viewer.drawing import brushes
    app = QApplication.instance()
    v._hide_panels_if_away = lambda: None
    pic = os.path.join(home, 'pic.png')
    yy, xx = np.mgrid[0:1600, 0:1600]
    Image.fromarray(np.stack([xx / 7, yy / 7, 128 + 0 * xx], 2).astype(np.uint8)).save(pic)
    v.display_image(pic); pump(0.8)
    v.set_sheet_color(QColor('#d8d0c0')); v.set_canvas_weave('linen'); v.set_canvas_tooth(True)
    v.set_wet_canvas(False)
    v.toggle_studio_mode(True); pump(0.8)
    v.free_draw_tool_btn.setChecked(True); pump(0.2)
    v.set_brush_setting('brush_blend', None)
    v.set_brush_texture(brushes.OIL)
    uw, uh = v._sheet_unrotated()
    ok = {}
    made = [0]
    parts = v._erase_parts

    def counted():
        made[0] += 1
        return parts()
    v._erase_parts = counted

    def arr(img):
        im = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        return np.frombuffer(im.constBits(), np.uint8).reshape(im.height(), im.bytesPerLine())[:, :im.width() * 4].reshape(
            im.height(), im.width(), 4).astype(np.float32)

    def screen():
        g = v._gpu_canvas
        g._full = True; g.update(); pump(0.25)
        return arr(g.grabFramebuffer())

    def patch(a, x, y):
        """The screen's colour about the picture point (x, y), a 9 px patch's mean."""
        _view, to_label = v._sel_view()
        at = to_label.map(QPointF(x, y))
        dpr = v._gpu_canvas.devicePixelRatioF()
        px, py = int(at.x() * dpr), int(at.y() * dpr)
        return a[py - 4:py + 5, px - 4:px + 5, :3].reshape(-1, 3).mean(0)

    def far(a, b):
        return float(np.abs(a - b).max())

    def stroke(x0, y0, x1, y1, size, mid=None):
        v.line_thickness = size
        times = []
        t = time.perf_counter()
        v.start_free_draw_stroke(x0, y0, 0.8); app.processEvents()
        times.append((time.perf_counter() - t) * 1000)
        for j in range(1, 31):
            t = time.perf_counter()
            v.add_free_draw_point(x0 + (x1 - x0) * j / 30, y0 + (y1 - y0) * j / 30, 0.8)
            app.processEvents()
            times.append((time.perf_counter() - t) * 1000)
        got = mid() if mid is not None else None
        t = time.perf_counter()
        v.end_free_draw_stroke(); app.processEvents()
        up = (time.perf_counter() - t) * 1000
        # (laid into its layer on the card, memory not caught up yet: how many strokes are ahead)
        ahead = len(getattr(v.active_layer, 'card_ahead', None) or [])
        g = v._gpu_canvas
        g._full = True; g.update(); app.processEvents(); app.processEvents()
        card = arr(g.grabFramebuffer()) if mid is not None else None
        pump(0.5)
        return got, times, up, ahead, card

    P, Q = (0.20 * uw, 0.45 * uh), (0.31 * uw, 0.45 * uh)

    def case(name, prep):
        v.set_layer_impasto(None); v.set_layer_blend('Normal'); v.set_canvas_tooth(True)
        prep(); pump(0.3)
        v.set_brush_setting('mode', 'paint')
        v.line_color = QColor('#b02818')
        for i in range(4):
            y = (0.39 + 0.04 * i) * uh
            stroke(0.08 * uw, y, 0.38 * uw, y, 110)
        pump(0.4)
        before = screen()
        v.set_brush_setting('mode', 'erase'); pump(0.2)
        made[0] = 0
        mid, times, up, ahead, card = stroke(P[0], 0.30 * uh, P[0], 0.60 * uh, 70, mid=screen)
        after = screen()
        # ... and once memory has caught up, every texture sent up again from it
        v._card_flush()
        for notes in (v.__dict__.get('_canvas_notes') or {}).values():
            for e in notes.values():
                e['all'] = True
        v.display_image(pic); pump(0.3)
        memory = screen()
        rub, kept, laid = far(patch(mid, *P), patch(before, *P)), far(patch(mid, *Q), patch(before, *Q)), \
            far(patch(mid, *P), patch(after, *P))
        r[name + ' P before/mid/after'] = [[round(float(c)) for c in patch(x, *P)] for x in (before, mid, after)]
        r[name + ' bare sheet'] = [round(float(c)) for c in patch(after, 0.20 * uw, 0.80 * uh)]
        r[name] = {'rubbed live': round(rub, 1), 'beside it': round(kept, 1), 'live to laid': round(laid, 1),
                   'cpu frames': made[0], 'slowest event ms': round(max(times), 1),
                   'pen-up ms': round(up, 1), 'laid on the card': ahead,
                   'card to live': round(far(patch(card, *P), patch(mid, *P)), 1),
                   'memory to live': round(far(patch(memory, *P), patch(mid, *P)), 1),
                   'memory beside': round(far(patch(memory, *Q), patch(before, *Q)), 1),
                   'gpu': bool(v.__dict__.get('_gpu_display'))}
        ok[name + ': the rub shows while the pen is down'] = rub > 25
        ok[name + ': the paint beside it stays'] = kept < 8
        ok[name + ': as the layer shows it once the pen is up'] = laid < 16
        ok[name + ': no frame made by the CPU'] = made[0] == 0
        ok[name + ': no slow pen event'] = max(times) < SLOW_MS
        ok[name + ': the pen-up lays the rub on the card'] = ahead == 1 and up < 60.0
        ok[name + ': ... looking the same at once'] = far(patch(card, *P), patch(mid, *P)) < 16
        ok[name + ': memory, caught up, has the same'] = (far(patch(memory, *P), patch(mid, *P)) < 16
                                                          and far(patch(memory, *Q), patch(before, *Q)) < 8)
        v.set_brush_setting('mode', 'paint')
        for _ in range(6):
            v.undo_last_line()
        app.processEvents(); pump(0.5)

    USER = {'depth': 35, 'grooves': 0, 'edges': 62, 'edge_width': 6, 'light': 91, 'gloss': 0}
    case('flat layer, tooth', lambda: None)
    case('flat layer, no tooth', lambda: v.set_canvas_tooth(False))
    case('layer in Multiply', lambda: v.set_layer_blend('Multiply'))
    case('impasto layer', lambda: v.set_layer_impasto(dict(USER)))
    # a wet canvas, the paint still running when the eraser comes down: baked at its start, the card's way
    case('wet canvas, paint still flowing', lambda: (v.set_wet_canvas(True), v.set_wet_water(29), v.set_wet_flow(True)))
    v.set_wet_canvas(False)
    r.update(ok)
    bad = [k for k, val in ok.items() if not val]
    r['check'] = ('FAIL: ' + '; '.join(bad)) if bad else 'PASS'


isolated.run('erase_gpu', body)
