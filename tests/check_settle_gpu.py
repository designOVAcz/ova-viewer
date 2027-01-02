"""A zoom or pan of a painting with thick paint, the GPU canvas showing: nothing lit on the CPU.

2027-01-01: once the view came to rest the plain canvas's frame was made for it every time
(_settle_view -> _smart_zoom_display(settled=True)) though the GPU canvas covers it: the
layers laid and an impasto layer lit again on the CPU - the app not answering for 3-13 s
after each zoom of a big painting (stalls.log: impasto.light_height under _settle_view).

- after a zoom in, a zoom out and a pan, each left to rest: impasto.light_height not called
  once, no event held the app long, the GPU canvas still the display;
- the plain frame is still made when asked for (_view_pixmap), and is then up to date.

    .venv/Scripts/python.exe tests/check_settle_gpu.py        "check": PASS / FAIL (~20 s)
"""
import os
import sys
import time

os.environ['OVA_GPU_CANVAS'] = '1'
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolated            # noqa: E402


def body(v, pump, r, home):
    import numpy as np
    from PIL import Image
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QApplication
    from random_image_viewer.drawing import brushes, impasto
    app = QApplication.instance()
    v._hide_panels_if_away = lambda: None
    pic = os.path.join(home, 'pic.png')
    Image.fromarray(np.zeros((1200, 1200, 3), np.uint8) + 60).save(pic)
    v.display_image(pic); pump(0.8)
    v.set_sheet_color(QColor('#b9b59c')); v.set_canvas_tooth(False); v.set_wet_canvas(False)
    v.toggle_studio_mode(True); pump(0.8)
    v.set_layer_impasto(dict(impasto.DEFAULTS, **impasto.THICK_OIL))
    v.free_draw_tool_btn.setChecked(True); pump(0.2)
    uw, uh = v._sheet_unrotated()
    v.set_brush_texture(brushes.OIL)
    v.line_color = QColor('#f06a20')
    v.line_thickness = 90
    for i in range(5):
        x = 0.12 + 0.18 * i
        v.start_free_draw_stroke(x * uw, 0.2 * uh, 0.9); app.processEvents()
        for j in range(1, 31):
            v.add_free_draw_point(x * uw, (0.2 + 0.6 * j / 30) * uh, 0.9); app.processEvents()
        v.end_free_draw_stroke(); app.processEvents(); pump(0.3)
    pump(0.6)

    lit = [0]
    real = impasto.light_height

    def counted(*a, **k):
        lit[0] += 1
        return real(*a, **k)
    impasto.light_height = counted

    def rest(seconds=0.9):
        """The app left to itself: the longest it did not answer, ms."""
        worst, end = 0.0, time.perf_counter() + seconds
        while time.perf_counter() < end:
            t = time.perf_counter()
            app.processEvents()
            worst = max(worst, (time.perf_counter() - t) * 1000)
            time.sleep(0.005)
        return worst

    held = []
    try:
        v.zoom_in(); v.zoom_in(); held.append(rest())
        v.zoom_out(); held.append(rest())
        v.image_label.pan_offset_x += 40; v._smart_zoom_display(); held.append(rest())
        on_cpu = lit[0]
        shown = bool(v.__dict__.get('_gpu_display'))
        stale = bool(v.__dict__.get('_cpu_frame_stale'))
        pm = v._view_pixmap()
        asked = lit[0] - on_cpu
    finally:
        impasto.light_height = real
    r['held ms (zoom in, zoom out, pan)'] = [round(h, 1) for h in held]
    r['lit on the CPU while the view moved and rested'] = on_cpu
    r['lit when the plain frame was asked for'] = asked
    ok = {'a zoom and a pan light nothing on the CPU': on_cpu == 0,
          'the app answers all the while': max(held) < 250.0,
          'the GPU canvas is still the display': shown,
          'the plain frame is known to be behind': stale,
          '... and is made when asked for': pm is not None and not pm.isNull()
          and not v.__dict__.get('_cpu_frame_stale')}
    r.update(ok)
    r['check'] = 'PASS' if all(ok.values()) else 'FAIL: ' + '; '.join(k for k, good in ok.items() if not good)


isolated.run('settle_gpu', body)
