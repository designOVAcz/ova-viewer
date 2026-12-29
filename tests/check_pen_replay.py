"""A real pen's strokes, drawn again: tests/pens/*.ovapen.json.

A recording is made in the app: right-click the status bar > Pen report > "Save the strokes".
Each holds what the hand really did - its jitter as the pen is set down and lifted, its
pressure, its timing - which a made-up pen never has. This draws every recording again with
the hair brush on an impasto layer (the brush that showed the faults at a stroke's ends) and
asks of every stroke:

* no stamp presses harder than the pen ever did in that stroke (the fault of 2026-12-26: 1.99);
* the brush does not spin as the pen is set down or lifted;
* the picture after the pen-up is the picture after undo + redo (laid again from the stamps).

    .venv/Scripts/python.exe tests/check_pen_replay.py        "check": PASS / FAIL

With no recording yet it draws a made-up hand instead and says so: PASS (no recordings).
"""
import glob
import math
import os
import random
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import isolated            # noqa: E402

PENS = sorted(glob.glob(os.path.join(HERE, 'pens', '*.ovapen.json')))
MAX_STROKES = 60            # of a recording (the first ones)


def made_up():
    """A hand with no recording: settles, goes, lifts (as tests/test_units.py's)."""
    rng = random.Random(3)
    strokes = []
    for k in range(6):
        x0, y0 = 150 + 190 * k, 620
        x1, y1 = x0 + 120, 250
        pts, t = [], 0.0
        for i in range(7):
            pts.append([t, x0 + rng.uniform(-1.6, 1.6), y0 + rng.uniform(-1.6, 1.6), 0.15 + 0.6 * i / 7, 0, 0]); t += 8
        for i in range(1, 27):
            q = i / 26
            q = q * q * (3 - 2 * q)
            pts.append([t, x0 + (x1 - x0) * q, y0 + (y1 - y0) * q, 0.8, 0, 0]); t += 8
        for i in range(7):
            pts.append([t, x1 + rng.uniform(-1.6, 1.6), y1 + rng.uniform(-1.6, 1.6), 0.75 - 0.65 * (i + 1) / 7, 0, 0]); t += 8
        strokes.append({'pen': True, 'sheet': [1400, 900], 'unit': 1.0, 'points': pts})
    return strokes


def body(v, pump, r, home):
    import numpy as np
    from PIL import Image
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication
    from random_image_viewer.drawing import brushes, impasto
    from random_image_viewer.services import pen_meter
    app = QApplication.instance()
    sets = [(os.path.basename(p), pen_meter.load(p)) for p in PENS] or [('a made-up hand', made_up())]
    failed = []

    def picture():
        im = v._render_sheet_part(QRect(0, 0, sheet[0], sheet[1]), 1).convertToFormat(QImage.Format_RGB888)
        a = np.frombuffer(im.constBits(), np.uint8, count=im.sizeInBytes())
        return a.reshape(im.height(), im.bytesPerLine())[:, :im.width() * 3].reshape(im.height(), im.width(), 3).astype(np.int16)

    for name, strokes in sets:
        strokes = [s for s in strokes if s.get('pen', True) and len(s['points']) >= 3][:MAX_STROKES]
        if not strokes:
            r[name] = 'no pen strokes in it'
            continue
        sheet = [int(n) for n in (strokes[0].get('sheet') or [1400, 900])]
        pic = os.path.join(home, 'pic.png')
        Image.new('RGB', (sheet[0], sheet[1]), (60, 62, 66)).save(pic)
        v.display_image(pic); pump(0.8)
        v.set_wet_canvas(False)
        v.free_draw_tool_btn.setChecked(True); pump(0.2)
        v.set_brush_setting('mode', 'paint'); v.set_brush_setting('brush_blend', None)
        v.set_brush_texture(brushes.HAIRS); pump(0.3)
        v.set_layer_impasto(dict(impasto.DEFAULTS, **impasto.THICK_OIL))
        for key, val in (('body', 200), ('move', 0), ('heap', 150), ('comb', 60), ('spacing', 3)):
            v.set_brush_setting(key, val)
        v.line_thickness = 90
        v.line_color = QColor('#e8e8e8')
        v._pen().clear()
        worst_press, worst_spin, spins, drawn = 0.0, 0.0, [], 0
        for s in strokes:
            pts = s['points']
            if pts[-1][3] <= 0 and len(pts) > 3:
                pts = pts[:-1]                  # (the lift itself: no point of the stroke)
            hardest = max(p[3] for p in pts)
            before = len([1 for k, m in v._ordered_marks(v.active_layer) if k == 'free_stroke'])
            v._tablet_tilt = (pts[0][4], pts[0][5])
            v.start_free_draw_stroke(pts[0][1], pts[0][2], pts[0][3]); app.processEvents()
            for a, b in zip(pts, pts[1:]):
                time.sleep(min(0.025, max(0.0, (b[0] - a[0]) / 1000.0)))
                v._tablet_tilt = (b[4], b[5])
                v.add_free_draw_point(b[1], b[2], b[3]); app.processEvents()
            v.end_free_draw_stroke(); pump(0.25)
            marks = [m for k, m in v._ordered_marks(v.active_layer) if k == 'free_stroke']
            if len(marks) == before:
                continue                        # (a stroke that laid nothing: off the sheet)
            drawn += 1
            stamps = marks[-1].stamps
            if not stamps:
                continue
            press = max((st[6] for st in stamps if len(st) > 6), default=0.0)
            curve = max(0.0, min(1.0, hardest))
            firm = v.brush_settings.get('pressure_curve', 0)
            curve = curve ** (2.0 ** (firm / 50.0)) if firm else curve
            worst_press = max(worst_press, press - curve)
            # the brush's turn over the stamps laid while the pen is hardly moving, at both ends:
            # against the heading of the stroke a brush width further in
            size = 90.0 * s.get('unit', 1.0)
            n = len(stamps)
            for end in (stamps[:max(2, n // 6)], stamps[::-1][:max(2, n // 6)]):
                far = None
                for st in (stamps if end[0] is stamps[0] else stamps[::-1]):
                    if math.hypot(st[0] - end[0][0], st[1] - end[0][1]) > size:
                        far = st
                        break
                if far is None:
                    continue                    # (a stroke shorter than the brush: nothing to hold it to)
                ref = far[3]
                spin = max(abs((st[3] - ref + math.pi) % (2 * math.pi) - math.pi) for st in end
                           if math.hypot(st[0] - end[0][0], st[1] - end[0][1]) < 0.15 * size)
                spins.append(math.degrees(spin))
        pump(1.5)
        up = picture()
        steps = 0
        while v.has_marks() and steps < 400:
            v.undo_last_line(); steps += 1
            app.processEvents()
        pump(0.3)
        for _ in range(steps):
            v.redo_last_line(); app.processEvents()
        pump(2.0)
        again = picture()
        relaid = float(np.abs(up - again).mean())
        spins.sort()
        # (a real hand does turn at a stroke's end now and then: the middle one must be small,
        # and hardly any may swing far)
        mid = spins[len(spins) // 2] if spins else 0.0
        wide = sum(1 for d in spins if d > 60.0) / max(1, len(spins))
        ok = worst_press <= 0.02 and mid < 25.0 and wide <= 0.15 and relaid < 1.0
        r[name] = {'strokes drawn': drawn, 'a stamp presses harder than the pen by': round(worst_press, 3),
                   "the brush's turn at the ends (degrees, middle)": round(mid, 1),
                   'ends where it swings past 60 degrees (%)': round(100 * wide, 1),
                   'pen-up vs undo + redo': round(relaid, 3),
                   'pen to screen (ms)': v._pen().report().get('pen to screen (ms)'), 'ok': ok}
        if not ok:
            failed.append(name)
        while v.has_marks():
            v.undo_last_line(); app.processEvents()
    if failed:
        r['check'] = 'FAIL: ' + ', '.join(failed)
    else:
        r['check'] = 'PASS' if PENS else 'PASS (no recordings in tests/pens: a made-up hand only)'


isolated.run('penreplay', body)
