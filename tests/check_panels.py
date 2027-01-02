"""The 📚 Layers panel: as small as the 🖌 Brush one lets itself be.

- a click on its title folds it to that one row and opens it again (kept for the next start),
  and the title says which layer is in hand;
- "Picture & background" and "Impasto" are parts that fold, shut at first, each saying on its
  header what is set inside;
- shut, the panel is clearly shorter than it was with everything laid out (about 360 px);
- what was moved still works: the layer's opacity, blend, ✨, the picture's opacity, impasto;
- the parts' titles are the look's colour in both panels (no blue left in Graphite).
- a slider pinned to the top of the Brush panel moves the real one and follows it;
- a drag along a shut part's header changes its main value, a click still opens it.

    .venv/Scripts/python.exe tests/check_panels.py        "check": PASS / FAIL (~15 s)
"""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import isolated            # noqa: E402


def body(v, pump, r, home):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from random_image_viewer import look
    from random_image_viewer.widgets.fold_section import title_colours
    ok = {}
    v.layers_btn.setChecked(True); pump(0.8)
    win = v._layer_window
    ok['the panel is up'] = win is not None and win.isVisible()
    layer = v.active_layer
    ok['its title is the layer in hand'] = layer.name in win._header.text()
    sections = win._sections
    ok['two parts, shut at first'] = list(sections) == ['picture', 'impasto'] and not any(
        s.is_open() for s in sections.values())
    r['notes'] = {k: s.head.text() for k, s in sections.items()}
    ok['each says what is set inside'] = ('100%' in sections['picture'].head.text()
                                          and 'off' in sections['impasto'].head.text())
    shut_h = win.height()
    r['height, parts shut'] = shut_h
    ok['shorter than before (about 360 px)'] = shut_h <= 300
    from PySide6.QtWidgets import QWidget
    need = win.findChild(QWidget, 'layerBg').layout().minimumSize().width()
    r['width, and what it holds needs'] = [win.width(), need]
    ok['as wide as it is meant to be, nothing cut off'] = win.width() == win.WIDTH and need <= win.WIDTH
    win.grab().save(os.path.join(home, 'layers_shut.png'))
    # a part opened: taller, and kept
    sections['picture'].head.click(); pump(0.4)
    open_h = win.height()
    r['height, picture open'] = open_h
    ok['a part opens'] = sections['picture'].is_open() and open_h > shut_h + 50 and win._picture.isVisible()
    need = win.findChild(QWidget, 'layerBg').layout().minimumSize().width()
    r['width needed, picture open'] = need
    ok['... also with a part open'] = win.width() == win.WIDTH and need <= win.WIDTH
    win.grab().save(os.path.join(home, 'layers_open.png'))
    ok['... and that is kept'] = 'picture' in win._opened_sections()
    sections['picture'].head.click(); pump(0.3)
    # the title: a click folds to one row, another opens
    at = win._header.mapTo(win, QPoint(40, win._header.height() // 2))
    with isolated.hands():
        QTest.mouseClick(win, Qt.LeftButton, Qt.NoModifier, at)
    pump(0.4)
    folded_h = win.height()
    r['height, folded'] = folded_h
    ok['a click on the title folds it'] = win.folded() and folded_h < 50 and not win._list.isVisible()
    win.grab().save(os.path.join(home, 'layers_folded.png'))
    with isolated.hands():
        QTest.mouseClick(win, Qt.LeftButton, Qt.NoModifier, at)
    pump(0.4)
    ok['... and opens it again'] = not win.folded() and win._list.isVisible() and win.height() == shut_h
    # what was moved still does its work
    win._opacity.setValue(40); pump(0.2)
    win._blend.setCurrentText('Multiply'); pump(0.2)
    win._effects.setChecked(not layer.effects); was_fx = layer.effects; pump(0.2)
    ok['opacity, blend and the effects tick reach the layer'] = (layer.opacity == 40 and layer.blend == 'Multiply'
                                                                 and win._effects.isChecked() == was_fx)
    win._picture_opacity.setValue(70); pump(0.2)
    ok['the picture part says its new state while shut'] = '70%' in sections['picture'].head.text()
    win._impasto.setChecked(True); pump(0.5)
    ok['impasto on: the layer has it, the header says so'] = (bool(layer.impasto)
                                                             and 'depth' in sections['impasto'].head.text())
    win._impasto.setChecked(False); pump(0.3)
    v.add_layer(); pump(0.4)
    ok['a new layer: the title follows'] = v.active_layer.name in win._header.text()
    # the colour of the parts' titles: the look's, in both panels
    v.brush_texture_btn.setChecked(True); pump(0.8)
    brush = v._brush_window
    colour = title_colours()[0].lower()
    parts = list(sections.values()) + list(brush._sections.values())
    heads = [s.head.styleSheet().lower() for s in parts]
    r['look'] = look.current()
    r['title colour'] = colour
    # (an open part's title is the lighter one - its card is lighter too: fold_section._restyle)
    lit = title_colours()[1].lower()
    ok['one title colour in both panels'] = bool(heads) and all(
        f"color: {lit if s.is_open() else colour};" in s.head.styleSheet().lower() for s in parts)
    ok['an open part is a lighter card, a shut one is not'] = all(
        ('rgba(255, 255, 255' in s.styleSheet()) == s.is_open() for s in parts)
    ok['no blue titles in Graphite'] = look.current() != look.GRAPHITE or not any('#8fb0d0' in h for h in heads)
    # 📌 a slider kept at the top: a second one that moves the real one, and follows it
    for key in ('stamps', 'thick'):
        if brush._sections[key].is_open():
            brush._sections[key].head.click()
    pump(0.3)
    plain_h = brush.height()
    brush._pin('spacing', True); brush._pin('body', True); pump(0.5)
    row, top_slider, top_value = brush._pins['spacing']
    real = brush._sliders['spacing'][0]
    ok['pinned: at the top, in sight while its part is shut'] = (
        brush.pinned() == ['spacing', 'body'] and row.isVisible() and not real.isVisible()
        and top_slider.value() == real.value() and brush.height() > plain_h)
    top_slider.setValue(37); pump(0.3)
    ok['the one at the top sets the brush'] = (real.value() == 37 and int(v.brush_settings.get('spacing')) == 37
                                               and top_value.text() == '37%')
    real.setValue(22); pump(0.3)
    ok['... and follows the real one'] = top_slider.value() == 22 and top_value.text() == '22%'
    ok['kept for the next start'] = brush._pinned_keys() == ['spacing', 'body']
    brush.grab().save(os.path.join(home, 'brush_pinned.png'))
    brush._pin('body', False); brush._pin('spacing', False); pump(0.4)
    ok['taken off: gone, the panel as tall as it was'] = (not brush.pinned() and brush._pin_box.isHidden()
                                                        and brush.height() == plain_h)
    # a shut part's header: a drag along it changes its main value, a click still opens it
    # (with a tip in hand: the plain round pen has none of these settings - its headers only open)
    from random_image_viewer.drawing import brushes
    for i in range(brush._list.count()):          # (picked in the panel's own list, as a hand does)
        if brush._list.item(i).data(Qt.UserRole) == brushes.OIL:
            brush._list.setCurrentRow(i)
    pump(0.8)
    r['tip in hand'] = str(v.brush_settings.get('texture'))
    if brush._sections['stroke'].is_open():
        brush._sections['stroke'].head.click()      # (as a hand shuts it: the app keeps that)
    pump(0.4)
    head = brush._sections['stroke'].head
    real = brush._sliders['smoothing'][0]
    before = real.value()
    sec = brush._sections['stroke']
    r['before the drag'] = [sec.is_open(), real.isEnabled(), sec._scrub is not None, head.isVisible(), head.width()]
    mid = QPoint(60, head.height() // 2)
    with isolated.hands():
        QTest.mousePress(head, Qt.LeftButton, Qt.NoModifier, mid)
        for dx in (10, 25, 40):
            QTest.mouseMove(head, mid + QPoint(dx, 0))
        QTest.mouseRelease(head, Qt.LeftButton, Qt.NoModifier, mid + QPoint(40, 0))
    pump(0.3)
    r['smoothing scrubbed'] = [before, real.value(), head.text()]
    ok['a drag along a shut header changes its value'] = (
        real.value() > before and int(v.brush_settings.get('smoothing')) == real.value()
        and f"smooth {real.value()}%" in head.text())
    ok['... and leaves it shut'] = not brush._sections['stroke'].is_open()
    with isolated.hands():
        QTest.mouseClick(head, Qt.LeftButton, Qt.NoModifier, mid)
    pump(0.3)
    ok['a plain click still opens it'] = brush._sections['stroke'].is_open()
    # the Layers panel's parts the same: the picture's opacity from its shut header
    head = sections['picture'].head
    was = win._picture_opacity.value()
    with isolated.hands():
        QTest.mousePress(head, Qt.LeftButton, Qt.NoModifier, mid)
        for dx in (-10, -25, -40):
            QTest.mouseMove(head, mid + QPoint(dx, 0))
        QTest.mouseRelease(head, Qt.LeftButton, Qt.NoModifier, mid + QPoint(-40, 0))
    pump(0.3)
    r['picture opacity scrubbed'] = [was, win._picture_opacity.value(), head.text()]
    ok['Layers: the picture part too'] = (win._picture_opacity.value() < was and not sections['picture'].is_open()
                                          and f"{win._picture_opacity.value()}%" in head.text())
    brush.grab().save(os.path.join(home, 'brush.png'))
    r.update(ok)
    bad = [k for k, val in ok.items() if not val]
    r['check'] = ('FAIL: ' + '; '.join(bad)) if bad else 'PASS'


shutil.rmtree(os.path.join(HERE, 'iso_panels'), ignore_errors=True)
isolated.run('panels', body)
