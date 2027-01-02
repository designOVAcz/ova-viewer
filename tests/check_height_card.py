"""Thick paint: memory takes a stroke's thickness from the graphics card - not laid again on the CPU.

2027-01-01: a stroke's relief was laid on the card as it was drawn (_card_lay) and then once
more in memory on the CPU when memory caught up (_update_height -> _paint_height_marks ->
_lay_height_once -> _amount_mask: 50-60 ms a pen-up in the audit, seconds on a big painting).
Now the piece of the map the card changed is read back (GpuView.read_card) and put into
memory's map as it is.

- oil, bristle and hair strokes, a Blend and an eraser's rub on an impasto layer, memory left
  to catch up: _paint_height_marks is not called once;
- memory's map is then the card's, to the bit (its packed picture against the texture);
- undo puts the map back as it was before the stroke, redo as after it; after both, memory
  and the card still agree.

    .venv/Scripts/python.exe tests/check_height_card.py        "check": PASS / FAIL (~30 s)
"""
import os
import sys

os.environ['OVA_GPU_CANVAS'] = '1'
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolated            # noqa: E402


def body(v, pump, r, home):
    import numpy as np
    from PIL import Image
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QColor, QImage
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
    layer = v.active_layer

    cpu = [0]
    real = v._paint_height_marks

    def counted(*a, **k):
        cpu[0] += 1
        return real(*a, **k)

    def stroke(x, tip, mode='paint', y0=0.2, y1=0.8, bb=None):
        v.set_brush_texture(tip)
        for key, val in {'mode': mode, 'brush_blend': bb, 'multi_on': False, 'body': 100, 'move': 50,
                         'heap': 100, 'comb': 40}.items():
            v.set_brush_setting(key, val)
        v.line_thickness = 90
        v.start_free_draw_stroke(x * uw, y0 * uh, 0.9); app.processEvents()
        for j in range(1, 31):
            v.add_free_draw_point((x + 0.02 * (j % 5)) * uw, (y0 + (y1 - y0) * j / 30) * uh, 0.9)
            app.processEvents()
        v.end_free_draw_stroke(); app.processEvents()

    def arr8(img):
        im = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        return np.frombuffer(im.constBits(), np.uint8, count=im.bytesPerLine() * im.height()).reshape(
            im.height(), im.bytesPerLine())[:, :im.width() * 4].reshape(im.height(), im.width(), 4).copy()

    def height():
        hm = layer.height_map
        im = hm['image']
        return np.frombuffer(im.constBits(), np.uint16, count=im.bytesPerLine() * im.height() // 2).reshape(
            im.height(), im.bytesPerLine() // 2)[:, :im.width() * 4].reshape(im.height(), im.width(), 4)[..., 3].copy()

    def card_against_memory():
        """The most a byte of the card's packed map differs from memory's (R, G)."""
        hm = layer.height_map
        packed = hm['packed']
        got = v._gpu_canvas.read_card(packed, QRect(0, 0, packed.width(), packed.height()))
        if got is None:
            return None
        a, b = arr8(got).astype(np.int16), arr8(packed).astype(np.int16)
        return int(np.abs(a[..., 1:3] - b[..., 1:3]).max())

    def colour_against_memory():
        """The layer's own picture: the card's against memory's - (the most, the mean) of 255."""
        img = layer.raster['image']
        # (the part the Blend, Smear, Push and Smudge strokes cross: the whole of it took 1.5 s)
        box = QRect(int(0.26 * img.width()), int(0.25 * img.height()), int(0.2 * img.width()), int(0.5 * img.height()))
        got = v._gpu_canvas.read_card(img, box)
        if got is None:
            return None
        a, b = arr8(got).astype(np.int16), arr8(img.copy(box)).astype(np.int16)
        d = np.abs(a - b)
        return int(d.max()), round(float(d.mean()), 3)

    # one stroke laid the plain way first: the layer's image and map are there
    stroke(0.10, brushes.OIL); pump(0.8)
    v._card_flush(); pump(0.2)
    v._paint_height_marks = counted
    ahead_seen = []
    cases = [('oil', brushes.OIL, 'paint'), ('hairs', brushes.HAIRS, 'paint'),
             ('bristles', brushes.BRISTLES, 'paint'), ('blend', brushes.OIL, 'blend'),
             ('eraser', brushes.OIL, 'erase'), ('smear', brushes.OIL, 'smear'),
             ('push', brushes.OIL, 'push'), ('smudge', brushes.OIL, 'smudge'),
             ('multiply', brushes.OIL, 'Multiply')]
    per = {}
    for i, (name, tip, mode) in enumerate(cases):
        before = cpu[0]
        if mode == 'paint':
            stroke(0.22 + 0.14 * i, tip, mode)
        else:
            at = 0.30 + 0.07 * (i - 3)                      # (across paint already there, each its own height)
            bb = mode if mode == 'Multiply' else None      # (a brush in a blend mode)
            stroke(0.30, tip, 'paint' if bb else mode, y0=at, y1=at + 0.06, bb=bb)
        ahead_seen.append(bool(getattr(layer, 'card_ahead', None)))
        why = v.__dict__.get('_card_ahead_why')
        pump(0.9)                                           # memory catches up (_card_tick)
        v._card_flush(); pump(0.1)
        per[name] = {'on the card ahead of memory': ahead_seen[-1], 'laid on the CPU': cpu[0] - before,
                     'card against memory': card_against_memory(),
                     'colour, card against memory (most, mean)': colour_against_memory()}
        if not ahead_seen[-1]:
            per[name]['why not'] = why
    r['strokes'] = per
    ok = {'the strokes were laid on the card ahead of memory': all(ahead_seen),
          'none of their thickness laid on the CPU': cpu[0] == 0,
          "memory's map is the card's, to the bit": all(p['card against memory'] == 0 for p in per.values()),
          'the map holds thickness': int(height().max()) > 2000}
    # undo / redo of the last paint stroke's kind: a fresh one
    stroke(0.90, brushes.OIL); pump(0.9); v._card_flush(); pump(0.1)
    after = height()
    v.undo_last_line(); pump(0.6)
    v._card_flush(); pump(0.1)
    undone = height()
    v.redo_last_line(); pump(0.6)
    v._card_flush(); pump(0.1)
    redone = height()
    x0 = int(0.86 * after.shape[1])
    ok['undo takes the stroke out of the map'] = int(undone[:, x0:].max()) < int(after[:, x0:].max()) // 4
    ok['redo puts it back as it was'] = after.shape == redone.shape and int(
        np.abs(after.astype(np.int32) - redone.astype(np.int32)).max()) <= 2
    ok['after undo and redo the card and memory agree'] = card_against_memory() in (0, 1)
    # a wet canvas: the stroke's paint runs on the card for a while after the pen-up - memory
    # lays nothing of it until it is dry (no pushed paint read back and painted on the CPU)
    v.set_wet_canvas(True); v.set_wet_water(29); v.set_wet_flow(True); pump(0.2)
    reads, lays = [0], [0]
    real_read, real_lay = v._plough_read, v._lay_marks

    def read_counted(*a, **k):
        reads[0] += 1
        return real_read(*a, **k)

    def lay_counted(*a, **k):
        lays[0] += 1
        return real_lay(*a, **k)

    v._plough_read, v._lay_marks = read_counted, lay_counted
    stroke(0.62, brushes.BRISTLES, y0=0.3, y1=0.7)      # (over the bristle stroke already there: paint to push)
    paint = [(k_, m_) for k_, m_ in v._ordered_marks(layer) if not v._is_guide(k_, m_)]
    wet = {'held back while it runs': v._flow_held(paint[-1][1]),
           'pushed paint read back at the pen-up': reads[0], 'laid in memory at the pen-up': lays[0],
           "memory's strokes at the pen-up": (layer.raster['count'], len(paint))}
    v._halo_settle_finish(); pump(0.8); v._card_flush(); pump(0.2)
    wet["memory's strokes once dry"] = (layer.raster['count'], len(paint))
    wet['card against memory once dry'] = card_against_memory()
    wet['colour, card against memory once dry (most, mean)'] = colour_against_memory()
    v._plough_read, v._lay_marks = real_read, real_lay
    v.set_wet_canvas(False)
    r['wet canvas'] = wet
    ok['a flowing stroke is held back: nothing read back or laid at its pen-up'] = (
        wet['held back while it runs'] and wet['pushed paint read back at the pen-up'] == 0
        and wet['laid in memory at the pen-up'] == 0
        and wet["memory's strokes at the pen-up"][0] == len(paint) - 1)
    ok['once dry it is in memory, and the card agrees'] = (
        wet["memory's strokes once dry"][0] == len(paint) and wet['card against memory once dry'] in (0, 1))
    colours = [p['colour, card against memory (most, mean)'] for p in per.values()]
    ok["the layer's colour on the card is memory's (mean under 1 of 255)"] = all(
        c is not None and c[1] < 1.0 for c in colours)
    r['redo against before (most, of 65535)'] =int(np.abs(after.astype(np.int32) - redone.astype(np.int32)).max())
    r.update(ok)
    r['check'] = 'PASS' if all(ok.values()) else 'FAIL: ' + '; '.join(k for k, good in ok.items() if not good)


isolated.run('height_card', body)
