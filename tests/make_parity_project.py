"""The cross-platform parity fixture: a small .ova project saved by the desktop,
and the desktop's own composite of it (the picture with its layers as shown),
for the Android instrumented test OvaParityTest to compare its flatten() against.

    .venv/Scripts/python tests/make_parity_project.py

Writes android/app/src/androidTest/assets/parity.ova and parity_expected.png.
Layers: 1 Normal 100 % (a red Hair stroke), 2 Multiply 70 % (a blue Soft
stroke), 3 Screen 55 % (a yellow pen stroke), 4 hidden (a stroke that must
not show). The expected image is the view cropped to the picture, so the
phone's flatten (picture size) is compared after both are resized alike.
"""
import os, sys, math, shutil
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolated
os.environ['NO_CANVAS'] = '1'
os.environ['OVA_GPU_CANVAS'] = '1'
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), 'android', 'app', 'src', 'androidTest', 'assets')


def body(v, pump, r, home):
    import numpy as np
    from PIL import Image
    from PySide6.QtGui import QColor
    from random_image_viewer.drawing import brushes
    from random_image_viewer import project_file
    w, h = 1200, 800
    yy, xx = np.mgrid[0:h, 0:w]
    img = np.zeros((h, w, 3), np.uint8)
    img[..., 0] = xx * 255 // w
    img[..., 1] = 120 + yy * 100 // h
    img[..., 2] = 200 - xx * 120 // w
    pic = os.path.join(home, 'parity_picture.png')
    Image.fromarray(img).save(pic)
    v.display_image(pic); pump(0.8)
    v.free_draw_tool_btn.setChecked(True); pump(0.3)
    v.brush_settings['mode'] = 'paint'; v.brush_settings['brush_blend'] = None
    v.pen_pressure_enabled = False

    def stroke(tip, colour, size, y, x0=150, x1=1050, n=60):
        v.brush_settings['texture'] = tip
        v.line_color = QColor(colour); v.line_thickness = size
        v.start_free_draw_stroke(x0, y, 1.0)
        for j in range(1, n):
            v.add_free_draw_point(x0 + (x1 - x0) * j / n, y + 40 * math.sin(j / 7.0), 1.0); pump(0.002)
        v.end_free_draw_stroke(); pump(0.3)

    # layer 1: Normal 100 %
    v.rename_layer(v.active_layer, "Red hairs"); stroke(brushes.HAIRS, '#d02020', 70, 200)
    # layer 2: Multiply 70 %
    v.add_layer(); pump(0.2); v.rename_layer(v.active_layer, "Blue multiply")
    v.set_layer_blend('Multiply'); v.set_layer_opacity(70); stroke(brushes.SOFT, '#2040d0', 160, 400)
    # layer 3: Screen 55 %
    v.add_layer(); pump(0.2); v.rename_layer(v.active_layer, "Yellow screen")
    v.set_layer_blend('Screen'); v.set_layer_opacity(55); stroke('', '#f0e040', 40, 600)
    # layer 4: hidden
    v.add_layer(); pump(0.2); v.rename_layer(v.active_layer, "Hidden"); stroke('', '#000000', 60, 300)
    v.set_layer_visible(v.active_layer, False); pump(0.4)
    r['layers'] = [(l.name, l.blend, l.opacity, l.visible) for l in v.layers]
    os.makedirs(OUT, exist_ok=True)
    ova = os.path.join(OUT, 'parity.ova')
    project_file.save_project(v, ova); pump(0.5)
    r['ova_bytes'] = os.path.getsize(ova)
    # the desktop's composite: the view, cropped to the picture
    pm = v._view_pixmap()
    tx = v._compute_line_transform()
    x0, y0, pw, ph = tx['draw_x'], tx['draw_y'], tx['zoomed_width'], tx['zoomed_height']
    dpr = pm.devicePixelRatio() or 1.0
    crop = pm.toImage().copy(int(x0 * dpr), int(y0 * dpr), int(pw * dpr), int(ph * dpr))
    expected = os.path.join(OUT, 'parity_expected.png')
    crop.save(expected)
    r['expected'] = [crop.width(), crop.height()]
    shutil.copy(expected, os.path.join(HERE, 'iso_parity', 'expected_copy.png'))


isolated.run('parity', body)
