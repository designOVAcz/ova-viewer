"""Every brush's stroke, as a saved file shows it, against a picture kept of it.

A change that was not meant to touch a brush must leave these pictures as they are; one that
was meant to shows here what it did, and the pictures are then taken again on purpose.

    .venv/Scripts/python.exe tests/check_stroke_refs.py            "check": PASS / FAIL (~40 s)
    .venv/Scripts/python.exe tests/check_stroke_refs.py update     take the pictures again (tests/refs/*.png)

A FAIL leaves, beside each kept picture that differs, <name>.now.png (as it is now) and
<name>.diff.png (where they differ) in tests/refs/. The pictures are this machine's (its
graphics card's): on another one, take them once with "update" before relying on them.

The same pen for every brush: a wave, a straight stroke with the pressure rising and falling,
a turn back, a tap. No pen smoothing (it goes by the clock) and nothing wet (it dries by it).
"""
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import isolated            # noqa: E402

REFS = os.path.join(HERE, 'refs')
UPDATE = len(sys.argv) > 1 and sys.argv[1] == 'update'
# (how far a sheet may be from its picture: the mean difference of its px, 0..255, and the
# share of px that differ by more than 40 - the card's own noise from run to run is far below)
MEAN_MAX = 0.6
SHARE_MAX = 0.004

SHEETS = [
    # name, tips (a row each), impasto
    ('plain_1', ['ROUND', 'SOFT', 'OIL', 'HAIRS', 'BRISTLES'], False),
    ('plain_2', ['KNIFE', 'CHARCOAL', 'PENCIL', 'INK', 'RAKE'], False),
    ('impasto', ['OIL', 'HAIRS', 'KNIFE', 'BRISTLES'], True),
]


def pen(row, rows):
    """The strokes of one row: lists of (x, y, pressure), in shares of the sheet."""
    y = (row + 0.5) / rows
    h = 0.28 / rows
    wave = [(0.04 + 0.30 * j / 40, y + h * math.sin(j / 40 * 2 * math.pi), 0.8) for j in range(41)]
    swell = [(0.40 + 0.22 * j / 30, y, 0.15 + 0.75 * math.sin(j / 30 * math.pi)) for j in range(31)]
    back = ([(0.68 + 0.14 * j / 16, y - 0.3 * h, 0.8) for j in range(17)]
            + [(0.82 - 0.14 * j / 16, y + 0.3 * h, 0.8) for j in range(1, 17)])
    tap = [(0.92, y, 0.9)]
    return [wave, swell, back, tap]


def body(v, pump, r, home):
    import numpy as np
    from PIL import Image
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication
    from random_image_viewer.drawing import brushes, impasto
    app = QApplication.instance()
    # always on the first screen: on another one (another scale) the window has another
    # number of px, and the screen another picture
    first = app.primaryScreen()
    if first is not None:
        handle = v.windowHandle()
        if handle is not None and handle.screen() is not first:
            handle.setScreen(first)
        v.move(first.availableGeometry().topLeft() + QPoint(30, 30))
    # ... and the same size, once it stays that (the app sets its window right a moment
    # after it starts: asked too early, the size did not hold)
    steady = 0
    for _ in range(30):
        if v.isMaximized() or v.isFullScreen():
            v.showNormal()
        if (v.width(), v.height()) != (1500, 1000):
            v.resize(1500, 1000)
            steady = 0
        else:
            steady += 1
            if steady >= 4:
                break
        pump(0.25)
    r['window'] = [v.width(), v.height(), v.isMaximized(), v.isFullScreen(), bool(getattr(v, 'studio_mode', False))]
    r['screen'] = [first.name() if first is not None else '', round(float(v.devicePixelRatioF()), 2)]
    pic = os.path.join(home, 'pic.png')
    Image.new('RGB', (1400, 900), (198, 190, 176)).save(pic)
    v.display_image(pic); pump(0.8)
    v.set_wet_canvas(False)
    v.free_draw_tool_btn.setChecked(True); pump(0.2)
    v.set_brush_setting('mode', 'paint'); v.set_brush_setting('brush_blend', None)
    v.set_brush_setting('smoothing', 0)
    uw, uh = v._sheet_unrotated()
    g = v._gpu_canvas
    os.makedirs(REFS, exist_ok=True)
    r['canvas'] = [g.width(), g.height()]

    def screen():
        # the sheet as a file of it is made (the save menu), at the picture's own size: the
        # window's px are not the same from run to run (which monitor it opens on, its scale)
        from PySide6.QtCore import QRect
        im = v._render_sheet_part(QRect(0, 0, 1400, 900), 1).convertToFormat(QImage.Format_RGB888)
        a = np.frombuffer(im.constBits(), np.uint8, count=im.sizeInBytes())
        return a.reshape(im.height(), im.bytesPerLine())[:, :im.width() * 3].reshape(im.height(), im.width(), 3).copy()

    def stroke(points):
        x, y, p = points[0]
        v.start_free_draw_stroke(x * uw, y * uh, p); app.processEvents()
        for x, y, p in points[1:]:
            v.add_free_draw_point(x * uw, y * uh, p); app.processEvents()
        v.end_free_draw_stroke(); pump(0.3)

    colours = ['#22324a', '#7a2f2a', '#2f5d3a', '#8a6a1f', '#4a2f6a']
    failed, taken = [], []
    for name, tips, relief in SHEETS:
        while v.has_marks():
            v.undo_last_line(); pump(0.05)
        if relief:
            v.set_layer_impasto(dict(impasto.DEFAULTS, **impasto.THICK_OIL))
            for key, val in (('body', 200), ('move', 0), ('heap', 100), ('comb', 60)):
                v.set_brush_setting(key, val)
        for row, tip in enumerate(tips):
            v.set_brush_texture(getattr(brushes, tip) if tip != 'ROUND' else '')
            pump(0.3)           # (a tip brings its own size and settings back, a moment later)
            v.set_brush_setting('smoothing', 0)
            v.line_thickness = 46
            v.line_color = QColor(colours[row % len(colours)])
            pump(0.2)
            for points in pen(row, len(tips)):
                stroke(points)
        pump(1.5 if relief else 0.5)
        now = screen()
        path = os.path.join(REFS, name + '.png')
        if UPDATE or not os.path.exists(path):
            Image.fromarray(now).save(path)
            r[name] = 'picture taken'
            taken.append(name)
            for extra in ('.now.png', '.diff.png'):
                if os.path.exists(os.path.join(REFS, name + extra)):
                    os.remove(os.path.join(REFS, name + extra))
            continue
        kept = np.asarray(Image.open(path).convert('RGB'))
        d = np.abs(kept.astype(np.int16) - now.astype(np.int16)).max(axis=2)
        mean, share = float(d.mean()), float((d > 40).mean())
        ok = mean <= MEAN_MAX and share <= SHARE_MAX
        r[name] = {'mean difference': round(mean, 3), 'px far off (%)': round(100 * share, 3), 'ok': ok}
        for extra in ('.now.png', '.diff.png'):
            if os.path.exists(os.path.join(REFS, name + extra)):
                os.remove(os.path.join(REFS, name + extra))
        if not ok:
            failed.append(name)
            Image.fromarray(now).save(os.path.join(REFS, name + '.now.png'))
            Image.fromarray(np.clip(d.astype(np.int16) * 4, 0, 255).astype(np.uint8)).save(os.path.join(REFS, name + '.diff.png'))
    if failed:
        r['check'] = 'FAIL: ' + ', '.join(failed)
    elif taken and not UPDATE:
        r['check'] = 'PASS (no picture yet: taken now - ' + ', '.join(taken) + ')'
    else:
        r['check'] = 'PASS (pictures taken)' if UPDATE else 'PASS'


# (a fresh home every run: what an earlier run left there - where the panels were, which
# mode - gave the window another size, and the screen another picture)
import shutil            # noqa: E402
shutil.rmtree(os.path.join(HERE, 'iso_strokerefs'), ignore_errors=True)
isolated.run('strokerefs', body)
