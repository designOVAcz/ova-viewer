"""A study session, and the Look | Paint switch.

The session: a folder, a clock, ◧ Studio on; a stroke painted beside each of two pictures; the
clock moves on by itself; each study is a file with the picture on its right and the paint
on its left; the session ends by itself after the last, with a sheet of both, and puts the
clock back. A picture with nothing painted is not kept.

The switch: Look puts the paint panels and windows away and brings them back; Paint puts
the folder and slideshow tools away and brings them back.

    .venv/Scripts/python.exe tests/check_study.py        "check": PASS / FAIL (~40 s)
"""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ['NO_CANVAS'] = '1'
import isolated            # noqa: E402


class _Said(dict):
    def __setitem__(self, key, value):          # (each step said as it is done: a crash is then placed)
        sys.__stdout__.write(f"  {'ok ' if value else 'NO '} {key}\n"); sys.__stdout__.flush()
        super().__setitem__(key, value)


def body(v, pump, r, home):
    import numpy as np
    from PIL import Image
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    ok = _Said()
    pics = os.path.join(home, 'pics')
    out = os.path.join(home, 'session')
    for d in (pics, out):
        shutil.rmtree(d, ignore_errors=True)
    os.makedirs(pics)
    # three pictures, each of one colour (the reference half of a study is known by it)
    colours = {'a': (200, 60, 50), 'b': (50, 160, 70), 'c': (60, 80, 200)}
    for name, rgb in colours.items():
        Image.new('RGB', (800, 600), rgb).save(os.path.join(pics, name + '.png'))

    def wait(test, seconds):
        for _ in range(int(seconds / 0.1)):
            if test():
                return True
            pump(0.1)
        return bool(test())

    def pixels(path):
        im = QImage(path).convertToFormat(QImage.Format_RGB888)
        a = np.frombuffer(im.constBits(), np.uint8, count=im.sizeInBytes())
        return a.reshape(im.height(), im.bytesPerLine())[:, :im.width() * 3].reshape(im.height(), im.width(), 3).copy()

    def stroke():
        v.line_thickness = 40
        v.line_color = QColor('#101010')
        v.start_free_draw_stroke(150, 300, 0.8); app.processEvents()
        for j in range(1, 30):
            v.add_free_draw_point(150 + j * 16, 300, 0.8); app.processEvents()
        v.end_free_draw_stroke(); pump(0.3)

    # -- the title says what the app is for while nothing is open
    from random_image_viewer import about
    ok['the title carries the line'] = about.TAGLINE in v.windowTitle()

    # -- the session
    if v.random_mode:
        v.sort_order_button.click(); pump(0.2)      # (in order: a, b, c)
    r['order'] = 'random' if v.random_mode else 'in order'
    ok['started'] = v.start_study(3, 2, folder=pics, out=out)
    ok['running, Studio and the clock on'] = (wait(v.study_running, 8) and v.studio_mode
                                              and v._auto_advance_active and v.timer_spin.value() == 3)
    pump(0.6)
    chip = v.__dict__.get('study_chip')
    ok['the chip at the bottom'] = chip is not None and chip.isVisible() and 'Study 1 / 2' in chip.text()
    first = v.current_image
    v.set_wet_canvas(False)
    stroke()
    ok['painted'] = any(layer.has_content() for layer in v.layers)
    # the clock goes on to the second picture by itself; its study is kept as it goes
    ok['the clock moved on'] = wait(lambda: v.current_image != first, 8)
    files = sorted(f for f in os.listdir(out)) if os.path.isdir(out) else []
    ok['the first study kept'] = len(files) == 1 and files[0].startswith('01 ')
    if files:
        a = pixels(os.path.join(out, files[0]))
        r['study size'] = [a.shape[1], a.shape[0]]
        want = colours[os.path.splitext(os.path.basename(first))[0]]
        right = a[300, a.shape[1] - 200]
        ok['the picture on its right'] = bool(np.abs(right.astype(int) - want).max() < 12)
        ok['the paint on its left'] = bool(a[300, 380].astype(int).max() < 60)
    pump(0.5)
    ok['a clean canvas for the second'] = not any(layer.has_content() for layer in v.layers)
    stroke()
    # the second is the last: when its time is up the session is over, by itself
    ok['over by itself after the last'] = wait(lambda: not v.study_running(), 8)
    pump(0.5)
    files = sorted(os.listdir(out))
    ok['two studies and the sheet'] = files == sorted(files) and len(files) == 3 and 'session.png' in files
    card = v.__dict__.get('_study_sheet_card')
    ok['the sheet is shown'] = card is not None and card.isVisible()
    if 'session.png' in files:
        sheet = pixels(os.path.join(out, 'session.png'))
        r['sheet size'] = [sheet.shape[1], sheet.shape[0]]
        ok['the sheet holds both'] = sheet.shape[0] > 2 * 500
    v.grab().save(os.path.join(home, 'sheet_card.png'))
    r['picture'] = os.path.join(home, 'sheet_card.png')
    if card is not None:
        card.put_away()
    ok['the clock as before, the chip gone'] = not v._auto_advance_active and (chip is None or not chip.isVisible())
    # a session with nothing painted keeps nothing
    out2 = os.path.join(home, 'session2')
    shutil.rmtree(out2, ignore_errors=True)
    while v.has_marks():
        v.undo_last_line(); pump(0.05)
    v.start_study(0, 0, out=out2)
    wait(v.study_running, 5)
    v.show_next_image(); pump(0.5)
    v.finish_study(); pump(0.3)
    ok['nothing painted, nothing kept'] = not os.path.isdir(out2) or not os.listdir(out2)

    # -- the setup card
    v.show_study_setup(); pump(0.3)
    setup = v.__dict__.get('_study_setup')
    ok['the setup card'] = setup is not None and setup.isVisible()
    v.grab().save(os.path.join(home, 'setup_card.png'))
    if setup is not None:
        setup.put_away()

    # -- Look | Paint
    if v.studio_mode:
        v.studio_btn.setChecked(False); pump(0.5)
    panels = v._panel_by_key
    v.brush_texture_btn.setChecked(True); pump(0.5)
    v.set_comp_grid('thirds', True); v.toggle_crosshair_overlay(True); v.set_cross_grid(on=True)
    v.line_tool_btn.setChecked(True); pump(0.3)
    ok['(guides on before Look)'] = bool(v._grids_on() and v.crosshair_overlay and v._cross_grid)
    v.look_mode_btn.click(); pump(0.6)
    ok['Look takes the guides and the drawing tool off'] = (
        not v._grids_on() and not v.crosshair_overlay and not v._cross_grid
        and not v.grid_tool_btn.isChecked() and not v.line_tool_btn.isChecked())
    ok['Look: paint panels and the Brush window away'] = (
        not panels['PAINT'].isVisible() and not panels['DRAW'].isVisible()
        and not v.brush_texture_btn.isChecked() and not v.free_draw_mode
        and panels['FILE / NAV'].isVisible())
    v.panels_btn.click(); pump(0.2); v.panels_btn.click(); pump(0.3)
    ok['Look: the panels switch does not bring them back'] = not panels['PAINT'].isVisible()
    v.grab().save(os.path.join(home, 'look.png'))
    v.look_mode_btn.click(); pump(0.6)
    ok['out of Look: they are back'] = panels['PAINT'].isVisible() and v.brush_texture_btn.isChecked()
    ok['... and so are the guides'] = bool(v._grids_on() and v.crosshair_overlay and v._cross_grid
                                         and v.grid_tool_btn.isChecked())
    v.set_comp_grids_shown(False); v.toggle_crosshair_overlay(False); v.set_cross_grid(on=False)
    v.paint_mode_btn.click(); pump(0.6)
    ok['Paint: the slideshow and folder tools away'] = (
        v.timer_button.isHidden() and v.grid_view_btn.isHidden() and not v.next_btn.isHidden()
        and not v.save_btn.isHidden() and panels['PAINT'].isVisible())
    v.grab().save(os.path.join(home, 'paint.png'))
    v.look_mode_btn.click(); pump(0.6)
    ok['Look from Paint: one state at a time'] = (not v.paint_mode_btn.isChecked() and not v.timer_button.isHidden()
                                                  and not panels['PAINT'].isVisible())
    v.free_draw_tool_btn.setChecked(True); pump(0.6)
    ok['the brush taken up in Look: Paint'] = v.work_mode() == 'paint' and panels['PAINT'].isVisible()
    v.paint_mode_btn.click(); pump(0.5)
    ok['neither: every tool'] = v.work_mode() == 'all' and not v.timer_button.isHidden()

    # Look: real paint's surface (the canvas weave, the wet view) is off, the choice kept
    import time
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QImage

    def sheet():
        im = v.image_label.grab().toImage().convertToFormat(QImage.Format_ARGB32)      # (the view: the weave is laid over it)
        return bytes(im.constBits())

    def repaint_ms():
        t = time.perf_counter()
        for _ in range(10):
            v.image_label.grab()
        return round((time.perf_counter() - t) * 100.0, 2)
    v.free_draw_tool_btn.setChecked(False); pump(0.2)
    v.set_canvas_weave('')
    plain = sheet()
    v.set_canvas_weave('canvas'); v.set_show_wet_paint(True); pump(0.4)
    woven = sheet()
    ok['(the weave shows before Look)'] = woven != plain and v.canvas_weave == 'canvas'
    r['a repaint, the weave on / in Look (ms)'] = [repaint_ms()]
    v.look_mode_btn.click(); pump(0.6)
    in_look = sheet()
    r['a repaint, the weave on / in Look (ms)'].append(repaint_ms())
    v.set_canvas_weave(''); pump(0.3)
    none = sheet()                      # (in Look with no weave chosen at all: the same view)
    v.set_canvas_weave('canvas'); pump(0.3)
    ok['Look: the weave and the wet view are off'] = (v.canvas_weave == '' and not v.show_wet_paint
                                                      and in_look == none == sheet() and not v._tooth_on())
    ok['... the choice is kept'] = (v.canvas_weave_set == 'canvas' and v.show_wet_paint_set
                                    and v._settings.value("canvas_weave", "") == 'canvas'
                                    and v._real_paint_state()['weave'] == 'canvas')
    v.look_mode_btn.click(); pump(0.6)
    ok['out of Look: the weave is back'] = v.canvas_weave == 'canvas' and v.show_wet_paint and sheet() == woven
    v.set_show_wet_paint(False); v.set_canvas_weave('')

    r.update(ok)
    bad = [k for k, val in ok.items() if not val]
    r['check'] = ('FAIL: ' + '; '.join(bad)) if bad else 'PASS'


shutil.rmtree(os.path.join(HERE, 'iso_study'), ignore_errors=True)
isolated.run('study', body)
