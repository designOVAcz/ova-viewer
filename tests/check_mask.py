"""The mask tool (W): a click picks by colour, by value (how light) or by depth (how near), the
picks make one mask, and what is in it is copied to a layer.

- by colour: only that colour; by value: everything that light, whatever its colour;
- by depth: with no model it asks first and a "no" leaves the choice where it was; with a map
  (a made-up one here: near on the left, far on the right) a click takes what is that near, and
  a colour pick takes away from it; in Studio there is no depth on the canvas side;
- with the real model at hand (OVA_TEST_DEPTH_MODEL = its file) the picture's own depth is made
  and a click on it gives a mask.

    .venv/Scripts/python.exe tests/check_mask.py        "check": PASS / FAIL (~15 s)
"""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ['NO_CANVAS'] = '1'
os.environ['OVA_MODELS_DIR'] = os.path.join(HERE, 'iso_mask', 'models')
import isolated            # noqa: E402


def body(v, pump, r, home):
    import numpy as np
    from PIL import Image
    from PySide6.QtCore import QPointF, Qt
    from random_image_viewer import passes
    ok = {}
    v._hide_panels_if_away = lambda: None
    # four fields: dark red | dark blue | light yellow | light blue-grey (the darks alike in
    # lightness, the lights alike)
    W, H = 800, 400
    pic = os.path.join(home, 'fields.png')
    im = Image.new('RGB', (W, H), (0, 0, 0))
    fields = [((0, 200), (120, 30, 30)), ((200, 400), (30, 50, 130)),
              ((400, 600), (235, 225, 150)), ((600, 800), (200, 225, 240))]
    for (x0, x1), c in fields:
        im.paste(c, (x0, 0, x1, H))
    im.save(pic)
    v.display_image(pic); v.current_image = pic; pump(0.6)
    v.mask_tool_btn.setChecked(True); pump(0.5)
    win = v._mask_window
    ok['the tool is up, picking by colour'] = v.mask_mode and win.isVisible() and v._mask['by'] == 'colour'
    ok['Pick by: Colour | Value | Depth'] = list(win._by) == ['colour', 'value', 'depth'] and win._by['colour'].isChecked()
    v._mask_set_contiguous(False)
    v._mask_set_threshold(14)
    v._mask_set('feather', 0)

    def click(x, y, mods=Qt.NoModifier):
        _view, to_label = v._sel_view()
        v.mask_press(to_label.map(QPointF(x, y)), mods)
        v.mask_release()
        v._mask_update(); pump(0.1)

    def share(x0, x1):
        """How much of the columns x0..x1 of the picture is in the mask (0..1)."""
        view = v._mask_view
        if view is None:
            return 0.0
        m, k, rect = view['mask'], view['k'], view['rect']
        a, b = int((x0 - rect.x()) * k) + 2, int((x1 - rect.x()) * k) - 2
        return float(m[:, a:b].mean())

    def shares():
        return [round(share(x0, x1), 2) for (x0, x1), _c in fields]

    click(100, 200)
    r['by colour, the dark red clicked'] = shares()
    ok['by colour: that colour alone'] = shares() == [1.0, 0.0, 0.0, 0.0]
    win._by['value'].click(); pump(0.2)
    ok['Value in'] = v._mask['by'] == 'value' and win._by['value'].isChecked()
    click(100, 200)
    r['by value, the dark red clicked'] = shares()
    ok['by value: everything that dark, either colour'] = shares() == [1.0, 1.0, 0.0, 0.0]
    click(500, 200)
    ok['... and the lights, either colour'] = shares() == [0.0, 0.0, 1.0, 1.0]
    ok['its chip says so'] = win._chips[0].text() == "+V"
    # kinds together: the lights by value, less the yellow by colour
    win._by['colour'].click(); pump(0.1)
    click(500, 200, Qt.AltModifier)
    r['the lights, less the yellow'] = shares()
    ok['a colour taken from a value pick'] = shares() == [0.0, 0.0, 0.0, 1.0] and len(v._mask['seeds']) == 2
    layers = len(v.layers)
    v._mask_action('copy'); pump(0.6)
    ok['Copy: a layer of what was in it'] = len(v.layers) == layers + 1 and v.active_layer.name.startswith("Masked")
    image = v.active_layer.marks['drawn_images'][-1]['image']
    inside, outside = image.pixelColor(700, 200), image.pixelColor(500, 200)
    ok['... the blue-grey there, the yellow not'] = (inside.alpha() > 250 and abs(inside.red() - 200) < 6
                                                    and outside.alpha() < 5)
    v.undo_last_line(); pump(0.4)

    # -- depth: no model
    ok['no model here'] = not passes.depth_ready()
    asked = []
    from PySide6.QtWidgets import QMessageBox
    QMessageBox.question = staticmethod(lambda *a, **k: asked.append(a[1]) or QMessageBox.No)
    win._by['depth'].click(); pump(0.3)
    ok['Depth with no model: it asks'] = asked == ["Depth model"]
    ok['... "no": the choice stays, nothing fetched'] = (v._mask['by'] == 'colour' and win._by['colour'].isChecked()
                                                        and not win._by['depth'].isChecked()
                                                        and not os.path.exists(passes.model_path()))

    # -- depth: a map of our own (near on the left, far on the right)
    made = []

    def fake_depth(rgb, key=None):
        made.append(rgb.shape)
        h, w = rgb.shape[:2]
        d = np.repeat(np.linspace(1.0, 0.0, w, dtype=np.float32)[None, :], h, axis=0)
        passes._LAST[0], passes._LAST[1] = key, d
        return d
    real = (passes.depth_ready, passes.depth_map)
    passes.depth_ready, passes.depth_map = (lambda: True), fake_depth
    v._mask_working = []
    win._by['depth'].click(); pump(0.3)
    ok['Depth in'] = v._mask['by'] == 'depth' and win._by['depth'].isChecked()
    v._mask_set_threshold(20)
    click(100, 200)             # near = 0.875 there: within 0.2 of it is x < 260 or so
    r['by depth, the near side clicked'] = [round(share(0, 200), 2), round(share(300, 400), 2), round(share(600, 800), 2)]
    ok['by depth: what is that near'] = share(0, 200) > 0.97 and share(320, 400) < 0.03 and share(600, 800) == 0.0
    ok['... the picture\'s depth made once, at its size'] = made == [(H, W, 3)]
    ok['... its chip a grey that says how near'] = (win._chips[0].text() == "+D"
                                                    and 215 < v._mask['seeds'][0]['rgb'][0] < 230)
    click(700, 200, Qt.ShiftModifier)
    ok['a far pick added'] = share(0, 200) > 0.97 and share(600, 800) > 0.97 and share(380, 420) < 0.03
    ok['... the depth not made again'] = len(made) == 1
    win._by['colour'].click(); pump(0.1)
    v._mask_set_threshold(14)
    click(100, 200, Qt.AltModifier)
    r['near and far, less the dark red'] = shares()
    ok['a colour taken from a depth pick'] = share(0, 200) == 0.0 and share(210, 250) > 0.9 and share(600, 800) > 0.97
    layers = len(v.layers)
    v._mask_action('copy'); pump(0.6)
    image = v.active_layer.marks['drawn_images'][-1]['image']
    ok['Copy by depth: the picture\'s own pixels'] = (
        len(v.layers) == layers + 1 and image.pixelColor(700, 200).alpha() > 250
        and abs(image.pixelColor(700, 200).blue() - 240) < 6 and image.pixelColor(100, 200).alpha() < 5)
    v.undo_last_line(); pump(0.4)

    # Studio: no depth on the canvas side, the picture's where the picture is
    v.mask_tool_btn.setChecked(False); pump(0.2)
    v.toggle_studio_mode(True); pump(1.0)
    v.mask_tool_btn.setChecked(True); pump(0.4)
    off = v._studio_offset(v.pixmap_cache[pic])
    v._mask_set_contiguous(False)
    v._mask_set_threshold(20)
    ok['kept: still by colour after the last pick'] = v._mask['by'] == 'colour'
    win._by['depth'].click(); pump(0.2)
    seeds = len(v._mask['seeds'])
    click(100, 200)             # (the canvas)
    ok['Studio: a click on the canvas has no depth'] = len(v._mask['seeds']) == seeds
    click(off + 100, 200)       # (the picture's near side)
    view = v._mask_view
    canvas_part = float(view['mask'][:, :int(W * view['k']) - 2].mean()) if view else 1.0
    near_part = float(view['mask'][:, int((off + 10) * view['k']):int((off + 190) * view['k'])].mean()) if view else 0.0
    r['Studio: canvas / the near side'] = [round(canvas_part, 3), round(near_part, 3)]
    ok['Studio: the picture\'s near side, none of the canvas'] = canvas_part == 0.0 and near_part > 0.97

    # Studio, Apply on: Canvas - picked on the picture, used on the canvas at the same place
    from PySide6.QtGui import QImage, QColor
    ok['Studio: the panel offers Picture | Canvas'] = (win._on_row.isVisible() and win._on['picture'].isChecked()
                                                       and not win._actions['bring'].isVisible())
    win._on['canvas'].click(); pump(0.2)
    ok['Canvas in: Bring shows'] = (v._mask_on_canvas() and win._on['canvas'].isChecked()
                                    and win._actions['bring'].isVisible())
    win._by['colour'].click(); pump(0.1)
    v._mask_set_threshold(14)
    click(off + 100, 200)       # (the picture's dark red: x 0..200 of it)
    layers = len(v.layers)
    win._actions['remove'].click(); pump(0.5)
    ok['no paint in the mask: nothing done, the mask stays'] = (len(v.layers) == layers and len(v._mask['seeds']) == 1
                                                                 and not v.active_layer.marks['drawn_images'])
    green = QImage(W, H, QImage.Format_ARGB32_Premultiplied)
    green.fill(QColor(20, 200, 60))
    painted = v.active_layer
    v.drawn_images.append({'image': green, 'corners': [(0.0, 0.0), (float(W), 0.0), (0.0, float(H))]})
    v._undo_stack.append('image')
    painted.raster = None
    v._redraw_layers(); pump(0.3)
    v._mask_src = None
    win._actions['cut'].click(); pump(0.8)
    piece = v.active_layer.marks['drawn_images'][-1]
    inside, outside = piece['image'].pixelColor(100, 200), piece['image'].pixelColor(300, 200)
    r['canvas cut: inside / outside'] = [inside.getRgb(), outside.getRgb()]
    ok['Cut on the canvas: your paint inside the mask, on a layer'] = (
        len(v.layers) == layers + 1 and v.active_layer.name.startswith("Masked")
        and inside.alpha() > 250 and abs(inside.green() - 200) < 6 and outside.alpha() < 5
        and piece['corners'][0] == (0.0, 0.0))
    ok['... and cut out of the layer it was on'] = 'cut' in painted.marks['drawn_images'][-1]
    ok['... the picture still shown, the mask used up'] = v.image_visible and not v._mask['seeds']
    click(off + 100, 200)
    layers = len(v.layers)
    win._actions['bring'].click(); pump(0.8)
    piece = v.active_layer.marks['drawn_images'][-1]
    inside, outside = piece['image'].pixelColor(100, 200), piece['image'].pixelColor(300, 200)
    r['bring: inside / outside'] = [inside.getRgb(), outside.getRgb()]
    ok['Bring: the picture\'s piece on the canvas, as a layer'] = (
        len(v.layers) == layers + 1 and v.active_layer.name.startswith("From picture")
        and inside.alpha() > 250 and abs(inside.red() - 120) < 6 and outside.alpha() < 5
        and piece['corners'][0] == (0.0, 0.0) and v.image_visible)
    v.toggle_studio_mode(False); pump(0.8)
    ok['Studio off: the row goes, the mask is the picture\'s again'] = (
        not win._on_row.isVisible() and not win._actions['bring'].isVisible() and not v._mask_on_canvas())
    v.mask_tool_btn.setChecked(False); pump(0.2)
    passes.depth_ready, passes.depth_map = real
    passes._LAST[0] = passes._LAST[1] = None

    # -- the real thing, when the model is at hand
    model = os.environ.get('OVA_TEST_DEPTH_MODEL')
    if model and os.path.isfile(model):
        os.makedirs(passes.models_dir(), exist_ok=True)
        shutil.copyfile(model, passes.model_path())
        photo = os.path.join(home, 'photo.png')
        # a near thing: a big light disc low in the frame over a dark gradient
        yy, xx = np.mgrid[0:480, 0:640]
        a = np.zeros((480, 640, 3), np.uint8)
        a[..., 0] = a[..., 1] = (40 + yy * 0.12).astype(np.uint8)
        a[..., 2] = (70 + yy * 0.15).astype(np.uint8)
        a[(xx - 320) ** 2 + (yy - 330) ** 2 < 130 ** 2] = (225, 200, 170)
        Image.fromarray(a).save(photo)
        v.display_image(photo); v.current_image = photo; pump(0.8)
        v.mask_tool_btn.setChecked(True); pump(0.4)
        v._mask_set_by('depth'); pump(0.2)
        ok['the real model: Depth in'] = passes.depth_ready() and v._mask['by'] == 'depth'
        v._mask_set_contiguous(False)
        v._mask_set_threshold(15)
        click(320, 330)
        view = v._mask_view
        ok['the real model: a click gives a mask'] = view is not None and 0.0 < float(view['mask'].mean()) < 1.0
        depth = v._mask_src.get('depth')
        ok['... from a real depth map'] = (depth is not None and depth.shape == v._mask_src['alpha'].shape
                                           and float(np.nanmax(depth) - np.nanmin(depth)) > 0.3)
        r['the real model: share of the picture in the mask'] = round(float(view['mask'].mean()), 3) if view else None
        v.mask_tool_btn.setChecked(False); pump(0.2)
        os.remove(passes.model_path())
    else:
        r['the real model'] = 'not run (no OVA_TEST_DEPTH_MODEL)'
    r.update(ok)
    bad = [k for k, val in ok.items() if not val]
    r['check'] = ('FAIL: ' + '; '.join(bad)) if bad else 'PASS'


shutil.rmtree(os.path.join(HERE, 'iso_mask'), ignore_errors=True)
isolated.run('mask', body)
