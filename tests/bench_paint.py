"""Painting benchmark: how heavy the pen is, in numbers.

Run:  .venv/Scripts/python tests/bench_paint.py [--tip pen|hairs|charcoal|water|erase|smear|push|all] [--fx]

The RESULT line ends with 'check': PASS, or FAIL with every number past its
limit (a light pen: a pen move under 1.5 ms median / 5 ms p95, pen-up under
40 ms, undo / zoom / layer eye / contrast under a frame, nothing printed
per stroke). Run it before and after a change to the painting path.

For each brush: the synchronous cost of a pen move (what the event handler
does before it returns), the cost of pen-up (burn into the layer, undo patch,
texture upload, redraw), undo, a zoom step, a layer eye toggle and an effect
slider change. Prints the lines of stdout the app itself wrote during a stroke
(each one is a synchronous console write on the pen's thread).
"""
import os, sys, io, math, time, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolated
ARGS = sys.argv[1:]          # (isolated strips argv before the app starts)
os.environ['NO_CANVAS'] = '1'
os.environ['OVA_GPU_CANVAS'] = '1'


def body(v, pump, r, home):
    from PIL import Image
    from PySide6.QtGui import QColor
    from random_image_viewer.drawing import brushes
    # name -> (tip, brush mode): the brushes, then the brush's erase / smear / push modes
    tips = {'pen': ('', 'paint'), 'hairs': (brushes.HAIRS, 'paint'), 'charcoal': (brushes.CHARCOAL, 'paint'),
            'water': (brushes.WATER, 'paint'), 'erase': (brushes.HAIRS, 'erase'),
            'smear': (brushes.HAIRS, 'smear'), 'push': (brushes.HAIRS, 'push')}
    want = ARGS[ARGS.index('--tip') + 1] if '--tip' in ARGS else 'all'
    names = list(tips) if want == 'all' else [want]
    pic = os.path.join(home, 'pic.png')
    # (a picture is loaded at most 2048 px wide - image_utils.smart_load_pixmap - so this is the biggest case)
    Image.new('RGB', (3000, 2000), (235, 230, 220)).save(pic)
    v.display_image(pic); pump(1.0)
    v.free_draw_tool_btn.setChecked(True); pump(0.3)
    v.pen_pressure_enabled = True
    v.brush_settings['mode'] = 'paint'
    v.brush_settings['brush_blend'] = None
    v.line_color = QColor('#203040')
    v.line_thickness = 30
    N = 400
    if '--fx' in ARGS:          # painting under an effect (the layer's ✨ on, as new layers are)
        v.update_contrast(70); v.display_image(v.current_image); pump(0.3)

    def t(fn):
        t0 = time.perf_counter(); fn(); return (time.perf_counter() - t0) * 1000.0

    for name in names:
        tip, mode = tips[name]
        v.brush_settings['texture'] = tip
        if hasattr(v, 'set_brush_mode'):
            v.set_brush_mode(mode)
        else:
            v.brush_settings['mode'] = mode
        pump(0.2)
        if mode != 'paint':
            # something to rub, smear or push: a paint stroke first
            v.set_brush_mode('paint') if hasattr(v, 'set_brush_mode') else None
            v.start_free_draw_stroke(200, 800, 0.8)
            for j in range(1, N):
                v.add_free_draw_point(200 + j * 4, 800 + 40 * math.sin(j / 15.0), 0.8)
                if j % 8 == 0:
                    pump(0.001)
            v.end_free_draw_stroke(); pump(0.3)
            v.set_brush_mode(mode) if hasattr(v, 'set_brush_mode') else None
            pump(0.2)
        out = {'mode': mode}
        # first stroke warms shaders / textures
        for warm in (True, False):
            saved, buf = sys.stdout, io.StringIO()
            sys.stdout = buf
            try:
                y = 600 if warm else (800 if mode != 'paint' else 1000)
                t_down = t(lambda: v.start_free_draw_stroke(200, y, 0.5))
                per = []
                for j in range(1, N):
                    x = 200 + j * 4         # (inside the picture: loaded, it is 2048 px wide)
                    yy = y + 40 * math.sin(j / 15.0)
                    per.append(t(lambda: v.add_free_draw_point(x, yy, 0.4 + 0.5 * abs(math.sin(j / 30.0)))))
                    if j % 8 == 0:
                        pump(0.001)     # let the frame timer fire, as between real events
                t_up = t(v.end_free_draw_stroke)
                pump(0.3)
            finally:
                sys.stdout = saved
            lines = [l for l in buf.getvalue().splitlines() if l.strip()]
        per.sort()
        out['pen_down_ms'] = round(t_down, 2)
        out['point_ms_median'] = round(per[len(per) // 2], 3)
        out['point_ms_p95'] = round(per[int(len(per) * 0.95)], 3)
        out['point_ms_max'] = round(per[-1], 2)
        out['pen_up_ms'] = round(t_up, 1)
        out['stdout_lines_per_stroke'] = len(lines)
        out['stdout_sample'] = lines[:3]
        out['undo_ms'] = round(t(v.undo_last_line), 1); pump(0.2)
        out['redo_ms'] = round(t(v.redo_last_line), 1) if hasattr(v, 'redo_last_line') else None; pump(0.2)
        out['zoom_in_ms'] = round(t(v.zoom_in), 1); pump(0.4)
        out['zoom_reset_ms'] = round(t(v.reset_zoom), 1); pump(0.4)
        layer = v.active_layer
        out['eye_off_ms'] = round(t(lambda: v.set_layer_visible(layer, False)), 1); pump(0.2)
        out['eye_on_ms'] = round(t(lambda: v.set_layer_visible(layer, True)), 1); pump(0.2)
        out['contrast_ms'] = round(t(lambda: (v.update_contrast(70), v.display_image(v.current_image))), 1); pump(0.2)
        v.update_contrast(50); v.display_image(v.current_image); pump(0.2)
        out['gpu_display'] = bool(v.__dict__.get('_gpu_display'))
        r[name] = out
        for _ in range(3 if mode != 'paint' else 2):     # (the warm-up stroke too: a clean layer for the next)
            v.undo_last_line(); pump(0.2)
    if hasattr(v, 'set_brush_mode'):
        v.set_brush_mode('paint')
    # --check: the numbers against what a light pen allows (ms)
    limits = {'point_ms_median': 1.5, 'point_ms_p95': 5.0, 'pen_up_ms': 40.0, 'undo_ms': 15.0,
              'zoom_in_ms': 5.0, 'eye_on_ms': 5.0, 'contrast_ms': 5.0, 'stdout_lines_per_stroke': 0}
    failed = []
    for name, out in r.items():
        if not isinstance(out, dict):
            continue
        for key, limit in limits.items():
            value = out.get(key)
            if value is not None and value > limit:
                failed.append(f"{name}.{key}={value} > {limit}")
    r['check'] = 'PASS' if not failed else 'FAIL: ' + '; '.join(failed)


isolated.run('bench', body)
