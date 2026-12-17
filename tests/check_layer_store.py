"""The layer store's content, step by step. Paint laid on the graphics card ahead of the
layer's image in memory (pen-up without a read back) must be the very paint the image gets
when it catches up - and undo, redo, a stroke past the edge, erasing, a fill, wet paint
must leave screen and image agreeing.

After each step:
  screen : the canvas as shown now  against  the canvas after the image has caught up and
           every texture was sent up again from memory (what the CPU holds is what is shown)
  image  : the layer's painted pixels - they must change the way the step says (more paint
           after a stroke, the same again after undo + redo ...)
At the end: every layer's image against the same marks laid again from nothing.

    .venv/Scripts/python.exe tests/check_layer_store.py          "check": PASS / FAIL
"""
import os, sys, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolated
os.environ['NO_CANVAS'] = '1'
os.environ['OVA_GPU_CANVAS'] = '1'
D = os.path.dirname(os.path.abspath(__file__))
SAVE = '--save' in sys.argv


def body(v, pump, r, home):
    import numpy as np
    from PIL import Image
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication
    from random_image_viewer.drawing import brushes
    app = QApplication.instance()
    pic = os.path.join(home, 'pic.png')
    yy, xx = np.mgrid[0:1600, 0:1600]
    Image.fromarray(np.stack([xx / 7, yy / 7, 128 + 0 * xx], 2).astype(np.uint8)).save(pic)
    v.display_image(pic); pump(0.8)
    v.set_sheet_color(QColor('#d8d0c0')); v.set_canvas_weave('linen'); v.set_canvas_tooth(True)
    v.set_wet_canvas(False)
    v.toggle_studio_mode(True); pump(0.8)
    v.free_draw_tool_btn.setChecked(True); pump(0.2)
    v.set_brush_setting('mode', 'paint'); v.set_brush_setting('brush_blend', None)
    uw, uh = v._sheet_unrotated()
    failed = []
    steps = {}

    def arr(img):
        im = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        return np.frombuffer(im.constBits(), np.uint8).reshape(im.height(), im.bytesPerLine())[:, :im.width() * 4].reshape(
            im.height(), im.width(), 4).astype(np.int16)

    def screen():
        g = v._gpu_canvas
        g._full = True; g.update(); pump(0.25)
        return arr(g.grabFramebuffer())

    def paint_marks(layer):
        return [(k, m) for k, m in v._ordered_marks(layer) if not v._is_guide(k, m)]

    def catch_up():
        """Every layer's image brought up to its marks; every texture sent up again from memory."""
        for layer in v.layers:
            if layer.has_content():
                v._layer_canvas(layer, paint_marks(layer))
        for notes in (v.__dict__.get('_canvas_notes') or {}).values():
            for e in notes.values():
                e['all'] = True
        v.display_image(pic); pump(0.3)

    def ink(layer=None):
        layer = layer or v.active_layer
        if not layer.has_content():
            return 0
        a = arr(v._layer_canvas(layer, paint_marks(layer))[0])
        return int(a[..., 3].astype(np.int64).sum() // 255)

    def ahead():
        return sum(len(getattr(l, 'card_ahead', None) or []) for l in v.layers)

    def stroke(y0, y1=None, x0=0.08, x1=0.36, size=60, col='#c03020', wait=0.3, press=0.7):
        v.line_color = QColor(col); v.line_thickness = size
        y1 = y0 if y1 is None else y1
        v.start_free_draw_stroke(x0 * uw, y0 * uh, press); app.processEvents()
        for j in range(1, 31):
            t = j / 30
            v.add_free_draw_point((x0 + (x1 - x0) * t) * uw, (y0 + (y1 - y0) * t) * uh + 0.02 * uh * math.sin(j / 4), press)
            app.processEvents()
        v.end_free_draw_stroke(); app.processEvents()
        if wait:
            pump(wait)

    def step(name, expect=None, before=None):
        """The screen now against the screen once memory has caught up; *expect*: how the
        active layer's painted pixels must stand to *before* ('more', 'less', 'same')."""
        n_ahead = ahead()
        a = screen()
        catch_up()
        b = screen()
        d = np.abs(a - b).max(2)
        res = {'on the card ahead of memory': n_ahead, 'screen: mean diff': round(float(np.abs(a - b).mean()), 3),
               'screen: px over 24 (%)': round(float((d > 24).mean() * 100), 3), 'gpu': bool(v.__dict__.get('_gpu_display'))}
        now = ink()
        res['painted px'] = now
        bad = []
        if res['screen: px over 24 (%)'] > 0.15 or res['screen: mean diff'] > 0.25:
            bad.append('the screen changed when memory caught up')
            if SAVE:
                Image.fromarray(np.concatenate([a[..., [2, 1, 0]], b[..., [2, 1, 0]]], 1).astype(np.uint8)).save(
                    os.path.join(D, 'layer_store_' + name.split(':')[0].replace(' ', '_') + '.png'))
        if not res['gpu']:
            bad.append('the display left the card')
        if expect and before is not None:
            ok = {'more': now > before + 3000, 'less': now < before - 3000, 'same': abs(now - before) <= max(2, before * 0.0005)}[expect]
            if not ok:
                bad.append(f'painted px {before} -> {now}, expected {expect}')
        if bad:
            res['FAIL'] = bad
            failed.append(name)
        steps[name] = res
        return now

    IMP = {'depth': 45, 'grooves': 20, 'edges': 62, 'edge_width': 6, 'light': 91, 'gloss': 10}
    for kind, impasto, blend in (('flat layer', None, 'Normal'), ('impasto layer', IMP, 'Normal'),
                                 ('impasto layer in Multiply', IMP, 'Multiply')):
        while v.has_marks():
            v.undo_last_line(); pump(0.05)
        v.set_layer_impasto(impasto); v.set_layer_blend(blend)
        v.set_brush_setting('mode', 'paint'); v.set_brush_texture(brushes.OIL); pump(0.2)
        T = kind + ' / '
        stroke(0.20)
        n = step(T + '01: a stroke', 'more', 0)
        stroke(0.28, col='#2050c0', wait=0)
        stroke(0.34, col='#20a050', wait=0)
        stroke(0.40, col='#e0c040', wait=0)
        n = step(T + '02: three strokes with no pause between', 'more', n)
        stroke(0.30, 0.44, col='#804090', size=160)
        n = step(T + '03: a wide stroke across them', 'more', n)
        b4 = n
        v.undo_last_line(); app.processEvents()
        n = step(T + '04: undo', 'less', n)
        v.redo_last_line(); app.processEvents()
        n = step(T + '05: redo', 'same', b4)
        stroke(0.55, col='#101010', wait=0)
        v.undo_last_line(); app.processEvents()
        n = step(T + '06: a stroke undone at once (before memory caught up)', 'same', n)
        stroke(0.02, x0=0.01, x1=0.30, size=200, col='#c06020')
        n = step(T + '07: a stroke past the sheet\'s edge (the image grows)', 'more', n)
        stroke(0.62, col='#3070a0', wait=0)
        stroke(0.05, x0=0.02, x1=0.3, size=220, col='#a03060', wait=0)
        n = step(T + '08: a stroke, then one past the edge, no pause', 'more', n)
        v.set_brush_setting('mode', 'erase'); pump(0.1)
        stroke(0.30, 0.42, x0=0.15, x1=0.25, size=50, wait=0)
        n = step(T + '09: erasing through them', 'less', n)
        v.set_brush_setting('mode', 'paint'); pump(0.1)
        stroke(0.47, x0=0.10, x1=0.30, col='#905010', wait=0)
        v.set_brush_setting('mode', 'erase')
        stroke(0.44, 0.50, x0=0.18, x1=0.22, size=50, wait=0)
        n = step(T + '09b: a stroke, erased into at once', 'more', n)
        v.set_brush_setting('mode', 'paint'); pump(0.1)
        stroke(0.70, col='#207060', wait=0)
        v.set_brush_texture(brushes.KNIFE); pump(0.1)
        stroke(0.78, col='#d0a070', wait=0)
        v.set_brush_texture(brushes.DUST); pump(0.1)
        stroke(0.86, col='#6030a0', wait=0)
        n = step(T + '10: oil, knife and a picture tip, no pause', 'more', n)
        v.set_brush_texture(brushes.OIL); pump(0.1)
        v.set_wet_canvas(True); v.set_wet_water(50); v.set_wet_flow(True)
        v.set_brush_texture(brushes.WATER); pump(0.1)
        stroke(0.50, x0=0.20, x1=0.34, col='#3050d0', wait=0)
        v.set_brush_texture(brushes.OIL); pump(0.1)
        stroke(0.92, col='#b02020', wait=0)
        v._halo_settle_finish(); pump(0.8)
        n = step(T + '11: watercolour running, an oil stroke after it, then dry', 'more', n)
        v.set_wet_canvas(False)
        zoom = getattr(v.image_label, 'zoom_factor', 1.0)
        try:
            v.image_label.zoom_factor = zoom * 1.6
            v.display_image(pic); pump(0.5)
            uw2, uh2 = v._sheet_unrotated()
            stroke(0.50, x0=0.40, x1=0.47, col='#c0c020', wait=0)
            stroke(0.53, x0=0.40, x1=0.47, col='#20c0c0', wait=0)
            n = step(T + '12: two strokes zoomed in (the screen finer than the image)', 'more', n)
        finally:
            v.image_label.zoom_factor = zoom
            v.display_image(pic); pump(0.5)
        stroke(0.66, x0=0.40, x1=0.47, col='#f06090', wait=0)
        for notes in (v.__dict__.get('_canvas_notes') or {}).values():
            for e in notes.values():
                e['all'] = True         # (the card's copies thrown away while a stroke is only there)
        v.display_image(pic); pump(0.7)
        n = step(T + '12b: the textures sent up whole again while a stroke was only on the card', 'more', n)
        stroke(0.72, x0=0.40, x1=0.47, col='#60f090', wait=0)
        v._card_flush() if hasattr(v, '_card_flush') else None
        n = step(T + '12c: a stroke, then a save at once (memory made to catch up)', 'more', n)
        # at the end: the image against the same marks laid again from nothing
        layer = v.active_layer
        a = arr(v._layer_canvas(layer, paint_marks(layer))[0])
        layer.raster = None; layer.canvas_patches = []; layer.height_map = None
        for _k, m in paint_marks(layer):
            if hasattr(m, 'render'):
                m.render = None
        b = arr(v._layer_canvas(layer, paint_marks(layer))[0])
        if a.shape == b.shape:
            ia, ib = int(a[..., 3].sum() // 255), int(b[..., 3].sum() // 255)
            res = {'painted px': [ia, ib], 'mean diff': round(float(np.abs(a - b).mean()), 3)}
            if abs(ia - ib) > 0.06 * max(ia, ib) or res['mean diff'] > 3.0:
                res['FAIL'] = ['the image is not what its marks give']
                failed.append(T + '13')
        else:
            # (laid again from nothing the image is cut closer to its paint: the amounts then)
            ia, ib = int(a[..., 3].sum() // 255), int(b[..., 3].sum() // 255)
            res = {'painted px': [ia, ib], 'sizes': [list(a.shape[:2]), list(b.shape[:2])]}
            if abs(ia - ib) > 0.06 * max(ia, ib):
                res['FAIL'] = ['the image is not what its marks give']
                failed.append(T + '13')
        steps[T + '13: the image against its marks laid again'] = res
        v.display_image(pic); pump(0.4)
    v.set_layer_blend('Normal')
    # a project saved while strokes are only on the card: the layer's image is kept in it, whole
    from random_image_viewer import project_file
    v.set_brush_texture(brushes.OIL); pump(0.1)
    stroke(0.15, x0=0.40, x1=0.47, col='#404040', wait=0)
    stroke(0.19, x0=0.40, x1=0.47, col='#808080', wait=0)
    was_ahead = ahead()
    snap = project_file.snapshot(v, thumbnail=False)
    index = v.layers.index(v.active_layer)
    kept_raster = snap['layers'][index][2]
    n_marks = len(paint_marks(v.active_layer))
    res = {'on the card ahead of memory before': was_ahead, 'after': ahead(), 'layer image in the project': kept_raster is not None,
           'it holds every mark': bool(v.active_layer.raster and v.active_layer.raster.get('count') == n_marks)}
    if not (res['layer image in the project'] and res['it holds every mark'] and res['after'] == 0):
        res['FAIL'] = ['a project saved without the strokes that were only on the card']
        failed.append('14 save')
    steps['14: a project saved with strokes only on the card'] = res
    r['steps'] = steps
    r['check'] = 'FAIL: ' + '; '.join(failed) if failed else 'PASS'


isolated.run('layerstore', body)
