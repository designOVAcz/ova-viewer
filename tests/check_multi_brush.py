"""Colours on the brush (🖌 > Colours on the brush): one stroke lays several colours side by side.

- off, a stroke is one colour across; on, with green and blue beside a yellow in hand, its edges
  are another colour than its middle ("Yours in the middle"), and its two sides differ from each
  other with "Side by side";
- with no colours chosen the brush colour's own neighbours are used: still more than one colour;
- the stroke is drawn on the graphics card (no CPU stroke), no pen event takes long;
- laid again from memory it is the same stroke;
- the panel's + puts the colour in hand on the brush (a chip), a click on the chip takes it off;
- the "Loaded dry oil" preset comes with it switched on.

    .venv/Scripts/python.exe tests/check_multi_brush.py        "check": PASS / FAIL (~30 s)
"""
import math
import os
import sys
import time

os.environ['OVA_GPU_CANVAS'] = '1'
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolated            # noqa: E402


def body(v, pump, r, home):
    import numpy as np
    from PIL import Image
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication
    from random_image_viewer.drawing import brushes, brush_presets
    app = QApplication.instance()
    v._hide_panels_if_away = lambda: None
    pic = os.path.join(home, 'pic.png')
    Image.fromarray(np.zeros((800, 800, 3), np.uint8) + 60).save(pic)
    v.display_image(pic); pump(0.8)
    v.set_sheet_color(QColor('#14261e')); v.set_canvas_tooth(False); v.set_wet_canvas(False)
    v.toggle_studio_mode(True); pump(0.8)
    v.free_draw_tool_btn.setChecked(True); pump(0.2)
    uw, uh = v._sheet_unrotated()
    preset = next((p for p in brush_presets.STARTERS if p['name'] == 'Loaded dry oil'), None)
    ok = {'the preset is there, switched on': bool(preset and preset['settings'].get('multi_on'))}
    v.set_brush_texture(brushes.OIL)
    for k, val in {'oil_dry': 0, 'oil_wet': 0, 'oil_streaks': 30, 'hue_jitter': 0, 'sat_jitter': 0,
                   'val_jitter': 0, 'multi_vary': 0, 'multi_soft': 20, 'multi_share': 40, 'multi_colors': [],
                   'mode': 'paint', 'brush_blend': None}.items():
        v.set_brush_setting(k, val)
    pump(0.3)

    def arr(img):
        im = img.convertToFormat(QImage.Format_RGBA8888)
        return np.frombuffer(im.constBits(), np.uint8).reshape(im.height(), im.bytesPerLine())[:, :im.width() * 4].reshape(
            im.height(), im.width(), 4).astype(np.float32)

    def screen():
        g = v._gpu_canvas
        g._full = True; g.update(); pump(0.25)
        return arr(g.grabFramebuffer())

    def at(a, x, y):
        _view, to_label = v._sel_view()
        p = to_label.map(QPointF(x * uw, y * uh))
        dpr = v._gpu_canvas.devicePixelRatioF()
        px, py = int(p.x() * dpr), int(p.y() * dpr)
        return a[py - 12:py + 13, px - 2:px + 3, :3].reshape(-1, 3).mean(0)

    slow, cpu = [], []
    unit = 1.0 / (math.sqrt(abs(v._sel_view()[1].determinant())) or 1.0)     # picture px a screen px
    SIZE = 120

    def stroke(x):
        v.line_thickness = SIZE
        v.start_free_draw_stroke(x * uw, 0.25 * uh, 0.9); app.processEvents()
        for j in range(1, 31):
            t = time.perf_counter()
            v.add_free_draw_point(x * uw, (0.25 + 0.5 * j / 30) * uh, 0.9); app.processEvents()
            slow.append((time.perf_counter() - t) * 1000)
        cpu.append(v.__dict__.get('_gpu_flat') is None)
        v.end_free_draw_stroke(); app.processEvents(); pump(0.3)

    def across(a, x):
        """The stroke at *x*: its colour left of the middle, in the middle, right of it."""
        off = 0.36 * SIZE * unit / uw
        return [at(a, x + d, 0.5) for d in (-off, 0.0, off)]

    def far(p, q):
        return float(np.abs(p - q).max())

    yellow = QColor('#f0e020')
    v.line_color = yellow
    v.set_brush_setting('multi_on', False); stroke(0.06)                    # one colour
    v.set_brush_setting('multi_on', True); stroke(0.15)                     # its neighbours
    for c in ('#2f7a3a', '#1c3f8a'):
        v.line_color = QColor(c); v.set_brush_setting('multi_add', True)
    ok['+ puts the colour in hand on the brush'] = v.brush_settings['multi_colors'] == ['#2f7a3a', '#1c3f8a']
    v.line_color = yellow
    v.set_brush_setting('multi_layout', 'core'); stroke(0.24)
    v.set_brush_setting('multi_layout', 'side'); stroke(0.33)
    v.set_brush_setting('multi_layout', 'mixed'); stroke(0.42)
    pump(0.4)
    live = screen()
    plain, own, core, side = across(live, 0.06), across(live, 0.15), across(live, 0.24), across(live, 0.33)
    r['plain / neighbours / core / side: left, middle, right'] = [[[round(float(c)) for c in p] for p in s_]
                                                                   for s_ in (plain, own, core, side)]
    ok['off: one colour across the stroke'] = far(plain[0], plain[1]) < 30 and far(plain[2], plain[1]) < 30
    ok['on, none chosen: the colour and its neighbours'] = max(far(own[0], own[1]), far(own[2], own[1])) > 30
    ok['in the middle: both edges another colour than the middle'] = far(core[0], core[1]) > 45 and far(core[2], core[1]) > 45
    ok['side by side: one side differs from the other'] = far(side[0], side[2]) > 45
    ok['drawn on the graphics card'] = not any(cpu)
    ok['no slow pen event'] = max(slow) < 80.0
    r['slowest pen event ms'] = round(max(slow), 1)
    # laid again from memory: the same strokes
    v._card_flush()
    for notes in (v.__dict__.get('_canvas_notes') or {}).values():
        for e in notes.values():
            e['all'] = True
    v.display_image(pic); pump(0.5)
    memory = screen()
    again = max(far(p, q) for x in (0.15, 0.24, 0.33, 0.42) for p, q in zip(across(live, x), across(memory, x)))
    r['memory to live'] = round(again, 1)
    ok['laid again from memory: the same'] = again < 16
    # the panel
    v.toggle_brush_window(True); pump(0.5)
    bw = v._brush_window
    ok['the panel shows the colours as chips'] = list(bw._multi_colors) == ['#2f7a3a', '#1c3f8a'] and bw._multi_on.isChecked()
    bw._multi_chips[0].click(); pump(0.3)
    ok['a click on a chip takes it off'] = v.brush_settings['multi_colors'] == ['#1c3f8a']
    r.update(ok)
    bad = [k for k, val in ok.items() if not val]
    r['check'] = ('FAIL: ' + '; '.join(bad)) if bad else 'PASS'


isolated.run('multi_brush', body)
