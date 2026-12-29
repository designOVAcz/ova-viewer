"""Working with other programs: colour profiles in and out, a sketch of a chosen size, a
PSD with the layers apart.

- a Display P3 picture is shown as what it means in sRGB (not its raw numbers);
- a sketch of 3000 x 2000 is painted in its own pixels and saved at exactly that size, the
  file saying it is sRGB;
- a PSD of two painted layers (the second Multiply at 60 %) over the sheet: another reader
  (Pillow's) opens it at the right size with three layers, the names, boxes, blend mode,
  opacity and the hidden flag are in it, and a layer's paint is in it whole (not thinned by
  its opacity).

    .venv/Scripts/python.exe tests/check_interop.py        "check": PASS / FAIL (~30 s)
"""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ['NO_CANVAS'] = '1'
os.environ['OVA_DEEP'] = '0'      # (8 bits a channel here: Pillow, the other reader below, opens no 16-bit PSD - that one: check_deep)
import isolated            # noqa: E402


class _Said(dict):
    def __setitem__(self, key, value):          # (each step said as it is done: a crash is then placed)
        sys.__stdout__.write(f"  {'ok ' if value else 'NO '} {key}\n"); sys.__stdout__.flush()
        super().__setitem__(key, value)


def body(v, pump, r, home):
    from PIL import Image
    from PySide6.QtGui import QColor, QColorSpace, QImage
    from PySide6.QtWidgets import QApplication
    from random_image_viewer import psd_export
    app = QApplication.instance()
    ok = _Said()
    v._unique_download_path = lambda base, ext: os.path.join(home, base + ext)     # (not the user's Downloads)

    # -- a profile in
    p3 = os.path.join(home, 'p3.png')
    im = QImage(400, 300, QImage.Format_RGB888)
    im.fill(QColor(200, 100, 50))
    im.setColorSpace(QColorSpace(QColorSpace.DisplayP3))
    im.save(p3)
    v.display_image(p3); pump(0.8)
    c = v.pixmap_cache[p3].toImage().pixelColor(50, 50)
    r['P3 (200, 100, 50) shown as'] = [c.red(), c.green(), c.blue()]
    ok['a Display P3 picture is shown as sRGB'] = (abs(c.red() - 215) <= 1 and abs(c.green() - 93) <= 1
                                                    and abs(c.blue() - 31) <= 1)

    # -- a sketch of a chosen size
    path = v.new_draw_canvas(size=(3000, 2000)); pump(1.2)
    ok['a 3000 x 2000 sketch'] = bool(path) and Image.open(path).size == (3000, 2000)
    base = v.pixmap_cache[path]
    W, H = base.width(), base.height()
    v.set_wet_canvas(False)
    v.set_brush_texture(''); pump(0.3)
    v.set_brush_setting('smoothing', 0)

    def stroke(y, colour):
        v.line_thickness = 40
        v.line_color = QColor(colour)
        v.start_free_draw_stroke(W * 0.2, H * y, 0.8); app.processEvents()
        for j in range(1, 30):
            v.add_free_draw_point(W * (0.2 + 0.6 * j / 29), H * y, 0.8); app.processEvents()
        v.end_free_draw_stroke(); pump(0.4)

    stroke(0.3, '#101010')
    first = v.active_layer
    raster = first.raster or {}
    image = raster.get('image')
    r['layer image'] = [image.width(), image.height()] if image is not None else None
    ok['painted in its own pixels'] = image is not None and abs(image.width() - 3000) <= 4
    v.add_layer(); pump(0.3)
    second = v.active_layer
    v.set_layer_blend('Multiply'); v.set_layer_opacity(60); pump(0.2)
    stroke(0.7, '#c02020')
    ok['two painted layers'] = second is not first and first.has_content() and second.has_content()

    # -- the PNG at its own size, saying it is sRGB
    real = v._file_size()
    v.save_sheet_part('picture', v._file_scale(), size=real); pump(0.2)
    png = [f for f in os.listdir(home) if f.endswith('_3000x2000.png')]
    saved = Image.open(os.path.join(home, png[0])) if png else None
    ok['saved at exactly its size, tagged sRGB'] = (saved is not None and saved.size == (3000, 2000)
                                                    and 'icc_profile' in saved.info)

    # -- the PSD
    psd = v.save_psd(v._file_scale(), size=real, path=os.path.join(home, 'layers.psd')); pump(0.2)
    ok['a PSD written'] = bool(psd) and os.path.isfile(psd)
    if psd:
        r['PSD MB'] = round(os.path.getsize(psd) / 1e6, 1)
        other = Image.open(psd)
        ok['another reader opens it: size, RGB, three layers, the profile'] = (
            other.size == (3000, 2000) and other.mode == 'RGB' and len(other.layers) == 3
            and bool(other.info.get('icc_profile')))
        px = other.getpixel((1500, 600))
        ok['its flattened picture has the paint'] = max(px[:3]) < 60
        said = psd_export.read_layers(psd)
        r['layers'] = [(d['name'], d['blend'].decode(), d['opacity'], d['visible'], list(d['box'])) for d in said]
        ok['names, bottom first'] = [d['name'] for d in said] == ['Canvas', first.name, second.name]
        ok['the sheet is whole, a layer is cut to its paint'] = (
            said[0]['box'] == (0, 0, 2000, 3000) and 0 < said[1]['box'][2] - said[1]['box'][0] < 400)
        ok['Multiply at 60 %'] = said[2]['blend'] == b'mul ' and said[2]['opacity'] == 153 and said[1]['opacity'] == 255
        box = other.layers[2][2]
        other.seek(3)
        other.load()
        mid = other.getpixel(((box[0] + box[2]) // 2, (box[1] + box[3]) // 2))
        r['second layer, mid stroke'] = list(mid)
        ok['a layer keeps its paint whole (the opacity is a number beside it)'] = (
            tuple(mid[:3]) == (192, 32, 32) and said[2]['alpha'] > 240)
    # a hidden layer goes in hidden, with its paint
    v.set_layer_visible(first, False); pump(0.3)
    psd2 = v.save_psd(1, path=os.path.join(home, 'hidden.psd')); pump(0.2)
    if psd2:
        said = psd_export.read_layers(psd2)
        ok['a hidden layer: in the file, marked hidden'] = (len(said) == 3 and not said[1]['visible']
                                                           and said[1]['box'][2] > said[1]['box'][0] and said[2]['visible'])
        ok['... and shown again in the app'] = (not first.visible) and second.visible and second.opacity == 60 \
            and second.blend == 'Multiply'
    else:
        ok['a hidden layer: in the file, marked hidden'] = False

    r.update(ok)
    bad = [k for k, val in ok.items() if not val]
    r['check'] = ('FAIL: ' + '; '.join(bad)) if bad else 'PASS'


shutil.rmtree(os.path.join(HERE, 'iso_interop'), ignore_errors=True)
isolated.run('interop', body)
