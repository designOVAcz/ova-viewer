"""The stroke as it is drawn must lie where it lies once the pen is lifted - in every brush
mode that shows something through the stroke while it is drawn (History, a brush blend), at
the fit zoom and zoomed in, in Studio and on the plain picture.

The screen is read in the middle of a stroke and again after the pen-up: where each differs
from the screen before the stroke must be the same place.

(2026-12-16: seen in a recording - after zooming in, a History stroke was drawn far from the
pen and in the wrong colours, and jumped into place at the pen-up.)

    .venv/Scripts/python.exe tests/check_live_place.py          "check": PASS / FAIL
"""
import os, sys, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolated
os.environ['NO_CANVAS'] = '1'
os.environ['OVA_GPU_CANVAS'] = '1'


def body(v, pump, r, home):
    import numpy as np
    import cv2
    from PIL import Image
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication
    from random_image_viewer.drawing import brushes
    app = QApplication.instance()
    pic = os.path.join(home, 'pic.png')
    yy, xx = np.mgrid[0:1600, 0:1600]
    a = np.stack([(xx / 1600 * 255), (yy / 1600 * 255), (128 + 100 * np.sin(xx / 90.0) * np.cos(yy / 70.0))], 2).astype(np.uint8)
    Image.fromarray(a).save(pic)
    v.display_image(pic); pump(0.8)

    def arr(img):
        im = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        return np.frombuffer(im.constBits(), np.uint8).reshape(im.height(), im.bytesPerLine())[:, :im.width() * 4].reshape(
            im.height(), im.width(), 4).astype(np.int16)

    def screen():
        g = v._gpu_canvas
        g._full = True; g.update(); pump(0.15)
        return arr(g.grabFramebuffer())

    def changed(now, before):
        return np.abs(now[..., :3] - before[..., :3]).sum(2) > 30

    def paint_under():
        """Something for History to paint the picture back through, and a blend to show on."""
        v.set_brush_setting('mode', 'paint'); v.set_brush_setting('brush_blend', 'Normal'); pump(0.1)
        tip_now = v.brush_settings.get('texture', '')
        v.set_brush_texture(brushes.SOFT)
        v.line_color = QColor('#30e0ff'); v.line_thickness = 160
        uw, uh = v._sheet_unrotated()
        v.start_free_draw_stroke(0.06 * uw, 0.30 * uh, 0.9); app.processEvents()
        for j in range(1, 13):
            v.add_free_draw_point((0.06 + 0.30 * j / 12) * uw, 0.30 * uh, 0.9); app.processEvents()
        v.end_free_draw_stroke(); pump(0.4)
        v.set_brush_texture(tip_now)
        v.line_color = QColor('#e03060'); v.line_thickness = 50

    failed = []
    only = os.environ.get('ONLY_HISTORY') == '1'
    # (FULL=1: every tip at three zooms, ~40 min; else the ones that are laid differently, ~8 min)
    full = os.environ.get('FULL') == '1'
    TIPS = [t for t in os.environ.get('TIPS', 'SOFT,OIL,KNIFE,WATER,CHARCOAL,HAIRS,BRISTLES,RAKE,SPRAY,DUST,PENCIL,INK,ROUND'
                                      if full else 'SOFT,OIL,KNIFE,WATER,CHARCOAL,DUST').split(',') if t]
    ZOOMS = ('fit', 'in 2', 'in 4') if full else ('fit', 'in 3')
    # (in this order: a mode must not leave anything behind for the next - History with a blend, then without, was the fault)
    cases = [('history', None), ('history', 'Multiply'), ('history', None), ('paint', 'Multiply'), ('history', None),
             ('paint', 'Screen'), ('paint', None), ('history', 'Screen')]
    # (the window made smaller part way: the stroke's buffers on the card stay as big as they
    # were, and what is drawn through the stroke must still be read from the right place)
    # (... and the view panned, by two fingers on the tablet or the hand tool: seen in the recording)
    size0 = v.size()
    for studio, small, pan in ((True, False, False), (False, False, False), (True, False, True), (False, False, True),
                               (True, True, False), (True, True, True)):
        v.resize(int(size0.width() * 0.72), int(size0.height() * 0.8)) if small else v.resize(size0)
        pump(0.6)
        if v.studio_mode != studio:
            v.toggle_studio_mode(studio); pump(0.8)
        v.free_draw_tool_btn.setChecked(True); pump(0.2)
        # (WET=1: the wet canvas as the user has it - water, with or without Flow)
        wet = os.environ.get('WET', '')
        v.set_wet_canvas(bool(wet))
        if wet:
            v.set_wet_water(29); v.set_wet_flow(wet == 'flow'); v.set_paint_dry_s(180); v.set_paint_load(60)
        v.line_color = QColor('#30e0ff'); v.line_thickness = 50
        for tip, zoom in [(t, z) for t in TIPS for z in ZOOMS]:
            v.set_brush_texture(getattr(brushes, tip) if tip != 'ROUND' else '')
            # (stamps build up / dragged flat: History lays its stroke flat whatever this says)
            v.set_brush_setting('flat', os.environ.get('BUILD') != '1')
            v.set_brush_setting('spacing', 1)
            v.reset_zoom(); pump(0.3)
            for _ in range(int(zoom.split()[1]) if zoom != 'fit' else 0):
                v.zoom_in(); pump(0.2)
            label = v.image_label
            label.pan_offset_x, label.pan_offset_y = (70, 110) if pan else (0, 0)
            v._smart_zoom_display(); pump(0.3)
            pump(0.3)
            for step, (mode, blend) in enumerate(cases):
                if only and (mode, blend) != ('history', None):
                    continue
                while v.has_marks():
                    v.undo_last_line(); pump(0.05)
                paint_under()
                v.set_brush_setting('mode', mode); v.set_brush_setting('brush_blend', blend or 'Normal'); pump(0.15)
                # (in Studio: on the canvas half, left)
                uw, uh = v._sheet_unrotated()
                x0, x1, y = 0.12 * uw, 0.30 * uw, 0.30 * uh
                before = screen()
                v.start_free_draw_stroke(x0, y, 0.8); app.processEvents()
                for j in range(1, 21):
                    v.add_free_draw_point(x0 + (x1 - x0) * j / 20, y + 0.04 * uh * math.sin(j / 3), 0.8); app.processEvents()
                live = changed(screen(), before)
                v.end_free_draw_stroke(); pump(0.4)
                done = changed(screen(), before)
                name = f"{'studio' if studio else 'plain'}{', window made smaller' if small else ''}{', panned' if pan else ''} / {tip.lower()} / zoom {zoom} / {step}: {mode}, blend {blend or 'Normal'}"
                n_live, n_done = int(live.sum()), int(done.sum())
                if n_live < 200 and n_done < 200:
                    r[name] = 'nothing to see (the stroke is off the screen or changes nothing)'
                    continue
                # the live stroke may lag the pen a little (its end is not laid yet), so it may be
                # SHORTER than the finished one - but none of it may lie where the finished one is not
                near = cv2.dilate(done.astype(np.uint8), np.ones((17, 17), np.uint8)) > 0
                astray = int((live & ~near).sum())
                share = astray / max(1, n_live)
                ok = n_live >= 200 and n_done >= 200 and share < 0.03 and n_live > 0.45 * n_done
                r[name] = {'live px': n_live, 'after pen-up px': n_done, 'live px away from it (%)': round(100 * share, 1), 'ok': ok}
                if not ok:
                    failed.append(name)
    v.image_label.pan_offset_x = v.image_label.pan_offset_y = 0
    v.reset_zoom()
    v.resize(size0); pump(0.3)
    while v.has_marks():
        v.undo_last_line(); pump(0.05)
    v.set_brush_setting('mode', 'paint'); v.set_brush_setting('brush_blend', 'Normal')
    r['check'] = 'FAIL: ' + '; '.join(failed) if failed else 'PASS'


isolated.run('liveplace', body)
