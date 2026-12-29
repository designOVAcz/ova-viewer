"""16 bits a channel for the layers (setting "deep_layers"): the layer's own image is that deep
in memory and on the card, strokes are laid into it on the card, undo and redo keep it, the
depth can be switched and nothing of the painting changes, a project keeps it, and a part
saved as PNG is a 16-bit file.

    .venv/Scripts/python.exe tests/check_deep.py        "check": PASS / FAIL (~30 s)
"""
import math
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ['NO_CANVAS'] = '1'
os.environ['OVA_GPU_CANVAS'] = '1'
os.environ['OVA_DEEP'] = '1'
import isolated            # noqa: E402


def body(v, pump, r, home):
    import numpy as np
    from PIL import Image
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication
    from random_image_viewer import project_file
    from random_image_viewer.drawing import brushes
    app = QApplication.instance()
    ok = {}
    DEEP, PLAIN = QImage.Format_RGBA64_Premultiplied, QImage.Format_ARGB32_Premultiplied
    pic = os.path.join(home, 'pic.png')
    Image.new('RGB', (900, 700), (40, 130, 160)).save(pic)
    v.display_image(pic); pump(0.6)
    v.toggle_studio_mode(True); pump(0.8)
    v.set_wet_canvas(False)
    v.free_draw_tool_btn.setChecked(True); pump(0.2)
    uw, uh = v._sheet_unrotated()
    g = v._gpu_canvas
    ok['the setting is on'] = bool(v.deep_layers)

    def stroke(pts, pressure=0.7, wait=0.4):
        x, y = pts[0]
        v.start_free_draw_stroke(x * uw, y * uh, pressure); app.processEvents()
        for (x, y) in pts[1:]:
            v.add_free_draw_point(x * uw, y * uh, pressure); app.processEvents()
        v.end_free_draw_stroke()
        if wait:
            pump(wait)

    def shot():
        g._full = True; g.update(); pump(0.3)
        im = g.grabFramebuffer().convertToFormat(QImage.Format_ARGB32)
        return np.frombuffer(im.constBits(), np.uint8).reshape(im.height(), im.bytesPerLine())[
            :, :im.width() * 4].astype(np.int16).copy()

    def far(a, b):
        d = np.abs(a - b)
        return [round(float(d.mean()), 3), int((d > 24).sum())]

    def words(image):
        w, h = image.width(), image.height()
        return np.frombuffer(image.constBits(), np.uint16, count=image.bytesPerLine() * h // 2).reshape(
            h, image.bytesPerLine() // 2)[:, :w * 4].reshape(h, w, 4)

    def line(y, x0=0.06, x1=0.40, n=30):
        return [(x0 + (x1 - x0) * j / n, y + 0.01 * math.sin(j / 4.0)) for j in range(n + 1)]

    # paint, then thin coats over it
    v.set_brush_setting('mode', 'paint')
    v.set_brush_texture(brushes.OIL); pump(0.3)
    v.line_thickness = 70
    v.line_color = QColor(200, 90, 40)
    stroke(line(0.30))
    pump(1.5)                   # (the layer's first stroke makes its image: the next one finds it on the card)
    v.line_color = QColor(60, 150, 90)
    stroke(line(0.36), wait=0)
    r['ahead at the pen-up'] = len(getattr(v.active_layer, 'card_ahead', None) or [])
    now = shot()
    pump(2.0)
    ok['a stroke is laid on the card at the pen-up'] = (r['ahead at the pen-up'] == 1
                                                         and not getattr(g, '_lay_failed', False))
    r['pen-up against memory caught up'] = far(now, shot())
    ok['... and memory makes the same of it'] = r['pen-up against memory caught up'][1] == 0
    v.set_brush_texture(brushes.SOFT); pump(0.3)
    v.set_brush_setting('flat', False)
    v.line_thickness = 90
    v.line_color = QColor(240, 240, 250, 14)
    v.line_transparency = 14
    for i in range(12):
        stroke(line(0.27 + 0.006 * i), wait=0.15)
    pump(2.0)
    layer = v.active_layer
    image = layer.raster['image']
    ok['the layer image is 16 bits a channel'] = image.format() == DEEP
    px = words(image)
    painted = px[px[..., 3] > 0]
    fine = float((painted % 257 != 0).mean()) if len(painted) else 0.0
    r['values between the 8-bit steps (share)'] = round(fine, 3)
    ok['... and holds values between the 8-bit steps'] = fine > 0.05
    ok['the card took every stroke'] = not getattr(g, '_lay_failed', False)

    # one faint soft stroke on its own: finer steps than 8 bits have
    def levels(y0, y1):
        kept = v.active_layer.raster
        rect, k = kept['rect'], kept['k']
        img = kept['image']
        if img.format() != DEEP:
            img = img.convertToFormat(DEEP)
        px_ = words(img)
        ya, yb = int((y0 * uh - rect.y()) * k), int((y1 * uh - rect.y()) * k)
        xa, xb = int((0.04 * uw - rect.x()) * k), int((0.42 * uw - rect.x()) * k)
        part = px_[max(0, ya):yb, max(0, xa):xb, 3]
        return int(len(np.unique(part[part > 0])))
    v.line_color = QColor(250, 250, 255, 10)
    v.line_transparency = 10
    stroke(line(0.62)); pump(2.0)
    r['a faint soft stroke: levels of coverage'] = levels(0.52, 0.72)
    ok['a faint soft stroke has more levels than 8 bits give it'] = r['a faint soft stroke: levels of coverage'] > 40
    # ... and a faint oil stroke (the bristles: their coverage is worked out in 8 bits still)
    v.set_brush_texture(brushes.OIL); pump(0.3)
    v.line_thickness = 70
    stroke(line(0.84)); pump(2.0)
    r['a faint oil stroke: levels of coverage'] = levels(0.76, 0.92)
    v.set_brush_texture(brushes.SOFT); pump(0.3)
    v.set_brush_setting('flat', False)
    v.line_thickness = 90

    # a Blend stroke: kept as pixels - those 16 bit too
    v.set_brush_setting('mode', 'blend')
    v.set_brush_setting('mix', 30)
    v.line_color = QColor(60, 150, 90); v.line_transparency = 255
    stroke([(0.10 + 0.25 * j / 30, 0.24 + 0.16 * j / 30) for j in range(31)], wait=0)
    r['a Blend stroke: ahead at the pen-up'] = len(getattr(v.active_layer, 'card_ahead', None) or [])
    pump(2.0)
    kept_marks = [m for m in v.drawn_images if isinstance(m, dict) and m.get('image') is not None]
    ok['a Blend stroke is kept 16 bit'] = bool(kept_marks) and kept_marks[-1]['image'].format() == DEEP
    if kept_marks and kept_marks[-1]['image'].format() == DEEP:
        on = words(kept_marks[-1]['image'])
        on = on[on[..., 3] > 0]
        r['a Blend stroke: values between the 8-bit steps (share)'] = round(float((on % 257 != 0).mean()), 3)
        ok['... with values between the 8-bit steps'] = r['a Blend stroke: values between the 8-bit steps (share)'] > 0.2
    ok['... laid on the card'] = (r['a Blend stroke: ahead at the pen-up'] == 1
                                  and not getattr(g, '_lay_failed', False))
    v.set_brush_setting('mode', 'paint')
    v.line_color = QColor(250, 250, 255, 10); v.line_transparency = 10

    # undo / redo
    with_all = shot()
    v.undo_last_line(); pump(1.5)
    less = shot()
    v.redo_last_line(); pump(1.5)
    r['redo against before the undo'] = far(with_all, shot())
    ok['undo takes a stroke off, redo brings it back'] = (far(with_all, less)[0] > 0.0
                                                           and r['redo against before the undo'][1] == 0)
    ok['... the image still 16 bit'] = v.active_layer.raster['image'].format() == DEEP

    # the depth switched: the same painting
    deep_view = shot()
    v.set_deep_layers(False); pump(2.5)
    ok['8 bits: the layer image is 8 bit'] = (not v.deep_layers and v.active_layer.raster is not None
                                              and v.active_layer.raster['image'].format() == PLAIN)
    r['8 bit against 16 bit'] = far(deep_view, shot())
    # (a few px at the strokes' rims may round the other way: no more than a handful)
    ok['... and looks the same'] = r['8 bit against 16 bit'][1] < 200 and r['8 bit against 16 bit'][0] < 1.0
    v.set_deep_layers(True); pump(2.5)
    r['16 bit again'] = far(deep_view, shot())
    ok['16 bits again: as it was'] = (v.active_layer.raster['image'].format() == DEEP
                                      and r['16 bit again'][1] < 200)

    # a project keeps it
    ova = os.path.join(home, 'deep.ova')
    saved = project_file.save_project(v, ova); pump(0.5)
    before = shot()
    kept_words = words(v.active_layer.raster['image']).copy()
    v.open_project(ova); pump(2.5)
    layer = v.active_layer
    ok['a project: saved and opened'] = bool(saved is not False) and layer.raster is not None
    if layer.raster is not None:
        again = layer.raster['image']
        ok['... its layer image 16 bit, word for word'] = (
            again.format() == DEEP and again.size() == QImage(again).size()
            and words(again).shape == kept_words.shape and bool((words(again) == kept_words).all()))
        r['opened against saved'] = far(before, shot())
        ok['... and it looks the same'] = r['opened against saved'][1] == 0
        opened = [m for m in v.drawn_images if isinstance(m, dict) and m.get('image') is not None]
        ok['... its Blend stroke still 16 bit'] = bool(opened) and opened[-1]['image'].format() == DEEP

    # a gradient fill into the layer: a 16-bit ramp, not 256 dithered steps
    v.toggle_fill_tool('gradient', True); pump(0.3)
    v.line_color = QColor(20, 40, 120); v.line_transparency = 255
    v.start_fill(0.05 * uw, 0.93 * uh); app.processEvents()
    for j in range(1, 21):
        v.add_fill_point((0.05 + 0.38 * j / 20) * uw, 0.95 * uh); app.processEvents()
    v.end_fill(); pump(2.5)
    v.toggle_fill_tool('gradient', False)
    v.free_draw_tool_btn.setChecked(True); pump(0.3)
    kept = v.active_layer.raster
    ok['a gradient: the layer still 16 bit'] = kept is not None and kept['image'].format() == DEEP
    if kept is not None and kept['image'].format() == DEEP:
        g16 = words(kept['image'])
        row = g16[int((0.94 * uh - kept['rect'].y()) * kept['k'])]
        r['a gradient: distinct levels along it'] = int(len(np.unique(row[:, 3])))
        ok['... a ramp of far more than 256 steps'] = r['a gradient: distinct levels along it'] > 400

    # a part saved as PNG: a 16-bit file
    import cv2
    v._export_deep = True
    try:
        base = v.pixmap_cache[v.current_image]
        part = v._render_sheet_part(QRect(0, 0, base.width(), base.height()), 1)
    finally:
        v._export_deep = False
    ok['the sheet laid for a file is 16 bit'] = part.format() == DEEP
    out = os.path.join(home, 'deep.png')
    ok['the PNG is written'] = bool(v._write_png_with_progress(part, out, lambda f: None))
    arr = cv2.imdecode(np.fromfile(out, np.uint8), cv2.IMREAD_UNCHANGED)
    r['png'] = [str(arr.dtype), list(arr.shape)] if arr is not None else None
    ok['... a 16-bit RGBA file'] = arr is not None and arr.dtype == np.uint16 and arr.ndim == 3 and arr.shape[2] == 4
    if arr is not None and arr.dtype == np.uint16:
        ok['... with values between the 8-bit steps'] = float((arr[..., :3] % 257 != 0).mean()) > 0.01
        # (its colours as the 8-bit sheet's: red stays red - the channels in their places)
        v._export_deep = False
        plain = v._render_sheet_part(QRect(0, 0, base.width(), base.height()), 1).convertToFormat(QImage.Format_ARGB32)
        p8 = np.frombuffer(plain.constBits(), np.uint8).reshape(plain.height(), plain.bytesPerLine())[
            :, :plain.width() * 4].reshape(plain.height(), plain.width(), 4)
        d = np.abs((arr[..., :3] >> 8).astype(np.int16) - p8[..., :3].astype(np.int16))
        r['png against the 8-bit sheet'] = [round(float(d.mean()), 3), int((d > 24).sum())]
        ok['... the same picture as the 8-bit one'] = r['png against the 8-bit sheet'][1] == 0
    # impasto and the canvas's tooth in a saved file: lit and toothed 16 bit too
    v.set_canvas_weave('linen'); v.set_canvas_tooth(True)
    v.set_layer_impasto({'depth': 35, 'grooves': 30, 'edges': 50, 'edge_width': 6, 'light': 80, 'gloss': 20})
    pump(2.5)

    def sheet(deep):
        v._export_deep = deep
        try:
            return v._render_sheet_part(QRect(0, 0, base.width(), base.height()), 1)
        finally:
            v._export_deep = False
    lit16, lit8 = sheet(True), sheet(False).convertToFormat(QImage.Format_ARGB32)
    ok['impasto + tooth, for a file: 16 bit'] = lit16.format() == DEEP
    plain16 = lit16.convertToFormat(QImage.Format_RGBA64)       # (kept: the array below is its own memory)
    w16 = words(plain16)
    b8 = np.frombuffer(lit8.constBits(), np.uint8).reshape(lit8.height(), lit8.bytesPerLine())[
        :, :lit8.width() * 4].reshape(lit8.height(), lit8.width(), 4)
    d = np.abs((w16[..., :3] >> 8).astype(np.int16) - b8[..., [2, 1, 0]].astype(np.int16))
    r['impasto file: 16 against 8 bit'] = [round(float(d.mean()), 3), int((d > 24).sum())]
    ok['... the same picture as the 8-bit one'] = (r['impasto file: 16 against 8 bit'][0] < 1.0
                                                   and r['impasto file: 16 against 8 bit'][1] < 400)
    r['impasto file: values between the 8-bit steps (share)'] = round(float((w16[..., :3] % 257 != 0).mean()), 3)
    ok['... with values between the 8-bit steps'] = r['impasto file: values between the 8-bit steps (share)'] > 0.05
    # the layered PSD: 16 bit too
    from random_image_viewer import psd_export
    psd = v.save_psd(1, path=os.path.join(home, 'deep.psd')); pump(0.3)
    ok['a PSD is written'] = bool(psd) and os.path.isfile(psd)
    if psd:
        said = psd_export.read_layers(psd)
        r['psd'] = [(layer['name'], layer['depth'], layer['alpha']) for layer in said]
        ok['... 16 bits a channel, its layers in it'] = (len(said) >= 2 and all(layer['depth'] == 16 for layer in said)
                                                        and said[-1]['alpha'] > 0)

    # a 16-bit picture stays 16 bit in a file saved from it
    yy, xx = np.mgrid[0:300, 0:400]
    ramp = np.dstack([(xx * 65535 // 399), (yy * 65535 // 299), np.full((300, 400), 20000)]).astype(np.uint16)
    pic16 = os.path.join(home, 'ramp16.png')
    cv2.imwrite(pic16, ramp[..., ::-1])
    v.toggle_studio_mode(False); pump(0.5)
    v.display_image(pic16); pump(1.0)
    base16 = v.pixmap_cache[v.current_image]
    v._export_deep = True
    try:
        whole = v._render_sheet_part(QRect(0, 0, base16.width(), base16.height()), 1)
    finally:
        v._export_deep = False
    plain_whole = whole.convertToFormat(QImage.Format_RGBA64)
    ww = words(plain_whole)
    r['a 16-bit picture saved: distinct reds'] = int(len(np.unique(ww[..., 0])))
    ok['a 16-bit picture keeps its fine steps in a saved file'] = r['a 16-bit picture saved: distinct reds'] > 300
    r.update(ok)
    bad = [k for k, val in ok.items() if not val]
    r['check'] = ('FAIL: ' + '; '.join(bad)) if bad else 'PASS'


shutil.rmtree(os.path.join(HERE, 'iso_deep'), ignore_errors=True)
isolated.run('deep', body)
