"""The modes that work on what is under the brush - Noise, Distort, Smudge, Blend, Smear,
Push - must read it where the brush is. A picture of four flat colour quarters; a stroke
inside each must come out that quarter's colour (noise aside; a smudge of one flat colour
changes nothing and may leave nothing).

(2026-12-16: what the graphics card gave was in the screen's real pixels, the stroke's buffer
in the window's: at 150 % every one of these modes worked on the wrong place - a stroke on
green came out red. Found a few hours later, by chance.)

    .venv/Scripts/python.exe tests/check_under_brush.py          "check": PASS / FAIL
"""
import os, sys, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolated
os.environ['NO_CANVAS'] = '1'
os.environ['OVA_GPU_CANVAS'] = '1'
D = os.path.dirname(os.path.abspath(__file__))


def body(v, pump, r, home):
    import numpy as np
    from PIL import Image
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication
    from random_image_viewer.drawing import brushes
    app = QApplication.instance()
    pic = os.path.join(home, 'pic.png')
    a = np.zeros((1600, 1600, 3), np.uint8)
    a[:800, :800] = (220, 40, 40); a[:800, 800:] = (40, 200, 60); a[800:, :800] = (40, 60, 220); a[800:, 800:] = (230, 210, 40)
    Image.fromarray(a).save(pic)
    v.display_image(pic); pump(0.8)
    v.free_draw_tool_btn.setChecked(True); pump(0.2)
    v.set_wet_canvas(False); v.set_brush_setting('brush_blend', None)
    v.set_brush_texture(brushes.SOFT)
    # (2026-12-17: Softness now fades further; 39 % is the tip this check was tuned with - the
    # old 60 %. With the softer tip, Blend's mean on red drifts 46 from the quarter, limit 45.)
    v.set_brush_setting('soft_softness', 39)
    uw, uh = v._sheet_unrotated()
    quarters = {'red': (0.25, 0.25, (220, 40, 40)), 'green': (0.75, 0.25, (40, 200, 60)), 'blue': (0.25, 0.75, (40, 60, 220)), 'yellow': (0.75, 0.75, (230, 210, 40))}

    def arr(img):
        im = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        return np.frombuffer(im.constBits(), np.uint8).reshape(im.height(), im.bytesPerLine())[:, :im.width() * 4].reshape(im.height(), im.width(), 4).astype(int)

    failed = []
    for mode in ('noise', 'distort', 'smudge', 'blend', 'smear', 'push', 'sharpen'):
        while v.has_marks():
            v.undo_last_line(); pump(0.05)
        v.set_brush_setting('mode', mode); pump(0.1)
        v.line_thickness = 60
        res = {}
        for name, (cx, cy, rgb) in quarters.items():
            x0, x1, y = (cx - 0.1) * uw, (cx + 0.1) * uw, cy * uh
            v.start_free_draw_stroke(x0, y, 0.8); app.processEvents()
            kind = type(v.__dict__.get('_flat_live')).__name__ + '/' + type(v.__dict__.get('_gpu_flat')).__name__
            under = v.__dict__.get('_blend_under'); buf = v.__dict__.get('_stroke_image')
            sizes = [under.width() if under is not None else None, buf.width() if buf is not None else None]
            for j in range(1, 21):
                v.add_free_draw_point(x0 + (x1 - x0) * j / 20, y + 4 * math.sin(j), 0.8); app.processEvents()
            v.end_free_draw_stroke(); pump(0.3)
            mark = v.drawn_images[-1] if v.drawn_images else None
            if mark is None:
                res[name] = 'no mark'
                continue
            px = arr(mark['image'])
            on = px[..., 3] > 200
            if not on.any():
                res[name] = 'empty'
                continue
            mean = [int(px[..., c][on].mean()) for c in (2, 1, 0)]
            off = max(abs(m - c) for m, c in zip(mean, rgb))
            res[name] = {'mean': mean, 'wanted': list(rgb), 'ok': off < 45}
        right = all((isinstance(q, dict) and q['ok']) or (mode == 'smudge' and q in ('empty', 'no mark')) for q in res.values())
        r[mode] = {'laid by': kind, 'under / buffer width': sizes, 'quarters right': right, 'detail': res}
        if not right:
            failed.append(mode)
    v.set_brush_setting('mode', 'paint')
    r['check'] = 'FAIL: ' + ', '.join(failed) if failed else 'PASS'


isolated.run('underbrush', body)
