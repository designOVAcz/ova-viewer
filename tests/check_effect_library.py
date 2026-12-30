"""The effect library: the picture through named looks, picked by eye.

- its toolbar button opens the panel: "Original", then every built-in look in its group;
- every tile gets a preview, and making them leaves the window's own effects as they were;
- a click on a look sets its effects (and marks its toolbar icons), "Original" takes all off;
- the look in use is the marked tile when the panel opens again;
- "Save this look" keeps the effects set by hand as one of the user's own, first in the list,
  it comes back the same, and it can be deleted.

    .venv/Scripts/python.exe tests/check_effect_library.py        "check": PASS / FAIL (~25 s)
"""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import isolated            # noqa: E402


def body(v, pump, r, home):
    from PySide6.QtGui import QColor, QImage, QPainter
    from random_image_viewer import effect_looks
    ok = {}
    os.environ['OVA_FX_LOOKS_FILE'] = os.path.join(home, 'looks.json')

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
    if os.environ.get('OVA_TEST_PHOTO'):
        path = os.environ['OVA_TEST_PHOTO']        # (to look at the panel with a real photo)
    v.display_image(path); pump(0.8)

    def wait_previews(limit=40):
        import time
        t = time.perf_counter()
        while v.__dict__.get('_fx_library_todo') and time.perf_counter() - t < limit:
            pump(0.2)
        return not v.__dict__.get('_fx_library_todo')

    before = effect_looks.differences(v._fx_state())
    ok['nothing on at the start'] = before == {}
    v.fx_library_btn.setChecked(True); pump(0.5)
    win = v.__dict__.get('_fx_library')
    ok['the button opens the panel'] = win is not None and win.isVisible()
    looks = v._fx_library_shown
    built = sum(len(items) for _g, items in effect_looks.BUILT_IN)
    r['tiles'] = [win.count(), built]
    ok['Original first, then every built-in look'] = (looks[0][1] == "Original"
                                                      and win.count() == built + 1)
    ok['every tile gets a preview'] = wait_previews()
    blank = win._buttons[0].icon().pixmap(win._buttons[0].iconSize()).toImage()
    same = 0
    for i, b in enumerate(win._buttons[1:], 1):
        if b.icon().pixmap(b.iconSize()).toImage() == blank:
            same += 1
    r['previews the same as Original'] = same
    ok['... and they differ from the plain picture'] = same == 0
    ok['making them left the effects alone'] = effect_looks.differences(v._fx_state()) == {}
    ok['Original is the marked tile'] = win._buttons[0].isChecked()
    win.grab().save(os.path.join(home, 'library.png'))
    win._body.grab().save(os.path.join(home, 'library_all.png'))
    b1 = win._buttons[1]
    r['tile'] = [b1.width(), b1.height()]
    ok['the tiles keep their size in the list'] = b1.height() >= win.THUMB * 3 // 4 + win.NAME

    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt, QPoint
    widths = {}
    for size in ('small', 'medium', 'large'):
        win._size_btns[size].click(); pump(0.3)
        widths[size] = win._buttons[1].width()
        win.grab().save(os.path.join(home, 'library_' + size + '.png'))
    r['tile widths'] = widths
    ok['S, M and L change the tiles, previews kept'] = (
        widths['small'] < widths['medium'] < widths['large']
        and all(one is not None for one in win._pix))
    ok['the size is remembered'] = int(v._settings.value('fx_library_thumb')) == win.SIZES['large']
    # the folder grid's mouse: Ctrl + wheel sizes, a right drag pans
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication
    def wheel(widget, dy, mods):
        c = widget.rect().center()
        QApplication.sendEvent(widget, QWheelEvent(c, widget.mapToGlobal(c), QPoint(0, 0), QPoint(0, dy),
                                                   Qt.NoButton, mods, Qt.NoScrollPhase, False))
    wheel(win._buttons[1], -120, Qt.ControlModifier); pump(0.3)
    smaller = win.THUMB
    wheel(win._buttons[1], 240, Qt.ControlModifier); pump(0.3)
    r['wheel sizes'] = [win.SIZES['large'], smaller, win.THUMB]
    ok['Ctrl + wheel makes the previews smaller and bigger'] = (
        smaller < win.SIZES['large'] < win.THUMB and win._buttons[1].width() >= win.THUMB
        and all(one is not None for one in win._pix))
    bar = win._scroll.verticalScrollBar()
    bar.setValue(0)
    wheel(win._scroll.viewport(), -120, Qt.NoModifier); pump(0.3)
    ok['a plain wheel scrolls'] = bar.value() > 0
    bar.setValue(0)
    port = win._scroll.viewport()
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtCore import QPointF
    def mouse(kind, y, button, held):
        at = QPointF(300, y)
        QApplication.sendEvent(port, QMouseEvent(kind, at, QPointF(port.mapToGlobal(at.toPoint())),
                                                 button, held, Qt.NoModifier))
    mouse(QMouseEvent.MouseButtonPress, 400, Qt.RightButton, Qt.RightButton)
    mouse(QMouseEvent.MouseMove, 250, Qt.NoButton, Qt.RightButton)
    mouse(QMouseEvent.MouseMove, 200, Qt.NoButton, Qt.RightButton)
    mouse(QMouseEvent.MouseButtonRelease, 200, Qt.RightButton, Qt.NoButton); pump(0.2)
    r['panned'] = bar.value()
    ok['a right drag pans'] = bar.value() > 100
    bar.setValue(0)
    win._size_btns['large'].click(); pump(0.3)
    # a click frames a look big; a click again steps back; a double-click uses it
    win._buttons[2].click(); pump(1.5)
    ok['a click frames the look big'] = (win.framed_index() == 2 and win._frame.isVisible()
                                         and effect_looks.differences(v._fx_state()) == {})
    big = win._frame.pix
    r['framed px'] = [big.width(), big.height()] if big is not None else None
    ok['... with a preview as sharp as the picture allows'] = big is not None and not big.isNull()
    win.grab().save(os.path.join(home, 'library_framed.png'))
    def key(k):
        with isolated.hands():      # (through the window's shortcuts, as a real key goes)
            QTest.keyClick(win, k)
    key(Qt.Key_Right); pump(0.3)
    ok['an arrow goes on to the next look'] = win.framed_index() == 3
    key(Qt.Key_Escape); pump(0.3)
    ok['Esc steps out of it, the grid stays'] = win.framed_index() == -1 and win.isVisible()
    win._buttons[2].click(); pump(1.0)
    with isolated.hands():
        QTest.mouseClick(win._frame, Qt.LeftButton)
    pump(0.3)
    ok['a click on it steps back out'] = win.framed_index() == -1 and win.isVisible()
    pump(0.8)
    ok['it lies over the whole canvas'] = win.geometry() == v.image_label.geometry()
    r['columns'] = win.COLUMNS
    ok['as many in a row as fit'] = win.COLUMNS == win._columns_for(win.width()) >= 1

    def tile(name):
        return next(i for i, look in enumerate(v._fx_library_shown) if look[1] == name)

    win._buttons[tile("3 values")].click(); pump(0.1)
    with isolated.hands():
        QTest.mouseDClick(win._frame, Qt.LeftButton)
    pump(0.6)
    ok['a double-click uses the look'] = v.value_filter_enabled
    ok['a click goes back to the picture'] = not win.isVisible() and not v.fx_library_btn.isChecked()
    ok['3 values: the value filter on at 3'] = v.value_filter_enabled and v.value_levels == 3
    ok['... its toolbar icon ringed'] = bool(v.value_filter_btn.styleSheet())
    win.use(tile("Comic")); pump(0.6)
    ok['Comic: colours and edges, values off again'] = (
        v.color_groups_enabled and v.color_groups_count == 8 and v.edge_detection_enabled
        and v.edge_mode == 'overlay' and not v.value_filter_enabled)
    win.use(tile("Warm")); pump(0.6)
    ok['Warm: curves on, red up, blue down'] = (v.curves_enabled and v.curves_gamma['r'] > 0
                                               and v.curves_gamma['b'] < 0 and not v.color_groups_enabled)
    win.use(tile("Toon, opposites")); pump(0.8)
    ok['Toon, opposites: color rules on, that harmony'] = v.toon_enabled and v.toon_harmony == 'compl'
    win.use(tile("Strong black and white")); pump(0.6)
    ok['Strong black and white: the sliders follow'] = (
        v.grayscale_value == 100 and v.grayscale_slider.value() == 100
        and v.contrast_slider.value() == v.contrast_value != 50 and not v.toon_enabled)
    v.fx_library_btn.setChecked(True); pump(0.4)
    v.fx_library_btn.setChecked(False); pump(0.3)
    ok['the button closes it'] = not win.isVisible()
    v.fx_library_btn.setChecked(True); pump(0.4)
    ok['open again: the look in use is marked'] = win._buttons[tile("Strong black and white")].isChecked()
    wait_previews()
    win.use(0); pump(0.6)
    v.fx_library_btn.setChecked(True); pump(0.4)
    key(Qt.Key_Escape); pump(0.3)
    ok['Esc goes back'] = not win.isVisible() and not v.fx_library_btn.isChecked()
    ok['Original takes everything off'] = (effect_looks.differences(v._fx_state()) == {}
                                           and v.grayscale_slider.value() == 0)

    # a look of the user's own
    ok['nothing set: nothing to save'] = v.save_effect_look("Empty") is None
    v.update_contrast(80); v.toggle_grain(True); v.grain_amount = 55; pump(0.4)
    mine = effect_looks.differences(v._fx_state())
    v.fx_library_btn.setChecked(True); pump(0.4)
    saved = v.save_effect_look("My look"); pump(0.4)
    ok['saved under its name'] = bool(saved) and effect_looks.load_own() == [{'name': "My look", 'fx': mine}]
    ok['... first in the list, under Yours'] = (v._fx_library_shown[1][:2] == ("Yours", "My look")
                                                and win._buttons[1].isChecked())
    wait_previews()
    win.use(0); pump(0.5)
    win.use(1); pump(0.6)
    ok['it comes back the same'] = effect_looks.differences(v._fx_state()) == mine
    v.fx_library_btn.setChecked(True); pump(0.4)
    win.delete_requested.emit(1); pump(0.4)
    ok['and can be deleted'] = effect_looks.load_own() == [] and win.count() == built + 1
    wait_previews()
    win.use(0); pump(0.4)
    v.fx_library_btn.setChecked(False); pump(0.2)
    # Studio: the previews show the canvas (what is being painted), or the reference
    ok['outside Studio: no Canvas | Reference'] = win._source_btns[True].isHidden()
    v.toggle_studio_mode(True); pump(1.0)
    v.fx_library_btn.setChecked(True); pump(0.5)
    wait_previews()
    ok['Studio: Canvas | Reference, the canvas at first'] = (not win._source_btns[True].isHidden()
                                                             and win._source_btns[True].isChecked())

    def at_the_red(i=0):
        # (where the picture has its red block: 0.25 across, 0.72 down)
        shot = win._buttons[i].icon().pixmap(win._buttons[i].iconSize()).toImage()
        c = shot.pixelColor(int(shot.width() * 0.25), int(shot.height() * 0.72))
        return c.red(), c.green(), c.blue()
    cr, cg, cb = r['canvas preview'] = at_the_red()
    ok['... its previews are of the canvas (no picture there)'] = cr < cg + 30
    win._source_btns[False].click(); pump(0.5)
    wait_previews()
    rr, rg, rb = r['reference preview'] = at_the_red()
    ok['Reference: of the picture'] = rr > rg + 60 and not v._fx_library_on_canvas()
    win._source_btns[True].click(); pump(0.5)
    wait_previews()
    ok['... and back to the canvas'] = v._fx_library_on_canvas() and at_the_red() == (cr, cg, cb)
    was = v.studio_fx_canvas
    win.use(tile("3 values")); pump(0.8)
    ok['a look chosen by the canvas shows over the canvas'] = v.value_filter_enabled and v.studio_fx_canvas and not was
    v.fx_library_btn.setChecked(True); pump(0.4)
    wait_previews()
    win.use(0); pump(0.4)
    v.toggle_studio_fx_canvas(False)
    # "As a layer": the look laid as a new layer, the effects left as they are
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QColor

    def canvas_at_the_red():
        b = v.pixmap_cache[v.current_image]
        image = v._render_sheet_part(QRect(0, 0, b.width(), b.height()), 1)
        c = QColor(image.pixelColor(int(b.width() * 0.25), int(b.height() * 0.72)))
        return c.red(), c.green(), c.blue()
    v.fx_library_btn.setChecked(True); pump(0.4)
    ok['"As a layer" is there, off'] = not win._layer_btn.isHidden() and not win.as_layer()
    win._source_btns[False].click(); pump(0.4)
    win._layer_btn.click(); pump(0.1)
    wait_previews()
    plain_canvas = canvas_at_the_red()
    layers, names = len(v.layers), [layer.name for layer in v.layers]
    win.use(tile("Strong black and white")); pump(1.0)
    ok['as a layer: a new layer, named after the look'] = (len(v.layers) == layers + 1
                                                           and v.active_layer.name == "Strong black and white"
                                                           and v.active_layer.name not in names)
    ok['... the effects left as they were'] = (effect_looks.differences(v._fx_state()) == {}
                                               and v.grayscale_slider.value() == 0 and not v.studio_fx_canvas)
    got = r['as a layer: the canvas at the red block'] = canvas_at_the_red()
    r['as a layer: the canvas before'] = plain_canvas
    ok['... the reference through the look lies on the canvas'] = (
        max(got) - min(got) < 14 and max(abs(a - b) for a, b in zip(got, plain_canvas)) > 12)
    ok['... the choice is kept'] = str(v._settings.value('fx_library_layer')).lower() in ('true', '1')
    v.undo_last_line(); pump(0.6)
    ok['undo takes its picture off'] = max(abs(a - b) for a, b in zip(canvas_at_the_red(), plain_canvas)) < 6
    v.fx_library_btn.setChecked(True); pump(0.4)
    ok['open again: still "As a layer"'] = win.as_layer()
    win.use(0); pump(0.5)
    ok['Original as a layer: nothing laid'] = len(v.layers) == layers + 1
    v.fx_library_btn.setChecked(True); pump(0.4)
    win._layer_btn.click(); win._source_btns[True].click(); pump(0.4)
    v.fx_library_btn.setChecked(False); pump(0.3)
    v.toggle_studio_mode(False); pump(0.8)
    r.update(ok)
    bad = [k for k, val in ok.items() if not val]
    r['check'] = ('FAIL: ' + '; '.join(bad)) if bad else 'PASS'


shutil.rmtree(os.path.join(HERE, 'iso_effect_library'), ignore_errors=True)
isolated.run('effect_library', body)
