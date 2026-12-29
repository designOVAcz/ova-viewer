"""Passes of the picture onto a layer (random_image_viewer/passes.py).

- the Layers panel's pass button lists them all, and a pick asks for that pass;
- each arithmetic pass makes a new layer, named after it, opaque, the picture's size,
  and Ctrl+Z takes it away;
- the value passes hold the number of greys they say;
- a depth pass with no model asks first, and a "no" fetches nothing and makes no layer;
- a file that is not the model is refused and nothing of it is left;
- with the model at hand (OVA_TEST_DEPTH_MODEL = its file) depth, planes and normals are made,
  the nearer thing lighter.

    .venv/Scripts/python.exe tests/check_passes.py        "check": PASS / FAIL (~15 s)
"""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import isolated            # noqa: E402


def body(v, pump, r, home):
    import numpy as np
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtWidgets import QMessageBox
    from random_image_viewer import passes
    ok = {}
    models = os.path.join(home, 'models')
    os.environ['OVA_MODELS_DIR'] = models

    # a picture: a floor running back, a red box in front, a blue ball behind
    W, H = 640, 480
    im = QImage(W, H, QImage.Format_RGB888)
    p = QPainter(im)
    for y in range(H):
        p.setPen(QColor(60 + y // 4, 80 + y // 5, 90 + y // 6)); p.drawLine(0, y, W, y)
    p.fillRect(60, 220, 200, 250, QColor(200, 60, 40))
    p.setBrush(QColor(60, 180, 200)); p.setPen(QColor(60, 180, 200)); p.drawEllipse(410, 140, 120, 120)
    p.end()
    path = os.path.join(home, 'scene.png')
    im.save(path)
    v.display_image(path); pump(0.8)

    v.layers_btn.setChecked(True); pump(0.6)
    win = v._layer_window
    asked = []
    win.pass_requested.connect(asked.append)
    keys = [e[0] for e in passes.PASSES if e]
    ok['the list has edges, values, blocks and depth'] = all(
        k in keys for k in ('edges', 'values', 'values3', 'blocks', 'temperature', 'depth', 'normals'))

    def top_image():
        return v.drawn_images[-1]['image'] if v.drawn_images else None

    def array(image):
        image = image.convertToFormat(QImage.Format_RGBA8888)
        a = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())
        return a[:, :image.width() * 4].reshape(image.height(), image.width(), 4).copy()

    greys = {}
    for kind in ('edges', 'values', 'values2', 'values3', 'values5', 'blocks', 'saturation', 'temperature'):
        layers = len(v.layers)
        made = v.pass_to_layer(kind); pump(0.3)
        a = array(top_image()) if made and v.drawn_images else None      # (the new layer's own marks)
        good = (made is True and len(v.layers) == layers + 1 and a is not None
                and a.shape[:2] == (H, W) and v.active_layer.name.startswith(passes.NAMES[kind]))
        if good and kind != 'edges':
            good = int(a[..., 3].min()) == 255
        if good and kind.startswith('values'):
            greys[kind] = len(np.unique(a[..., 0]))
            good = bool((a[..., 0] == a[..., 1]).all() and (a[..., 1] == a[..., 2]).all())
        if not good:
            r['why ' + kind] = [made, len(v.layers) - layers, None if a is None else list(a.shape), v.active_layer.name]
        ok[f'{kind}: a layer of its own, the picture\'s size'] = good
    r['greys'] = greys
    ok['2, 3 and 5 values are that many greys'] = (greys.get('values2') == 2 and greys.get('values3') == 3
                                                  and greys.get('values5') == 5)
    a = array(top_image())                      # temperature: the red box warm, the ball cool
    box, ball = a[340, 160], a[200, 470]
    r['warm and cool'] = [box[:3].tolist(), ball[:3].tolist()]
    ok['the red box is warm, the blue ball cool'] = bool(box[0] > box[2] + 40 and ball[2] > ball[0] + 40)

    marks = len(v.drawn_images)
    v.undo_last_line(); pump(0.3)
    ok['Ctrl+Z takes the pass away'] = len(v.drawn_images) == marks - 1

    # depth with no model: asks, and "no" does nothing
    questions = []
    QMessageBox.question = staticmethod(lambda *a, **k: (questions.append(a[2]), QMessageBox.No)[1])
    layers = len(v.layers)
    made = v.pass_to_layer('depth'); pump(0.5)
    r['asked'] = questions[0][:60] if questions else None
    ok['depth with no model asks first'] = len(questions) == 1 and 'huggingface.co' in questions[0]
    ok['... and a no fetches nothing, makes nothing'] = (
        made is False and len(v.layers) == layers and not os.path.exists(passes.model_path())
        and getattr(v, '_depth_fetch', None) is None)

    # a file that is not the model
    fake = os.path.join(home, 'fake.bin')
    with open(fake, 'wb') as f:
        f.write(b'not a model' * 100)
    refused = False
    try:
        passes.fetch_model(url='file:///' + fake.replace('\\', '/'))
    except (ValueError, OSError):
        refused = True
    left = os.listdir(models) if os.path.isdir(models) else []
    r['left after a wrong file'] = left
    ok['a wrong file is refused, nothing of it left'] = refused and not left and not passes.depth_ready()

    # the real thing, when the model is at hand
    model = os.environ.get('OVA_TEST_DEPTH_MODEL')
    if model and os.path.isfile(model):
        os.makedirs(models, exist_ok=True)
        shutil.copyfile(model, passes.model_path())
        ok['the model is recognised'] = passes.depth_ready()
        for kind in ('depth', 'planes', 'normals'):
            layers = len(v.layers)
            made = v.pass_to_layer(kind); pump(0.3)
            a = array(top_image())
            ok[f'{kind}: made'] = made is True and len(v.layers) == layers + 1 and a.shape[:2] == (H, W)
            if kind == 'depth':
                near, far = int(a[440, 320, 0]), int(a[20, 320, 0])
                r['depth near the bottom, far at the top'] = [near, far]
                ok['near is lighter than far'] = near > far + 10
            if kind == 'planes':
                ok['three planes'] = len(np.unique(a[..., 0])) == 3
            top_image().save(os.path.join(home, f'{kind}.png'))
        os.remove(passes.model_path())
    else:
        r['depth itself'] = 'not run (no OVA_TEST_DEPTH_MODEL)'
    r.update(ok)
    bad = [k for k, val in ok.items() if not val]
    r['check'] = ('FAIL: ' + '; '.join(bad)) if bad else 'PASS'


shutil.rmtree(os.path.join(HERE, 'iso_passes'), ignore_errors=True)
isolated.run('passes', body)
