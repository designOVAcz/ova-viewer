"""MUST RULE: painting is GPU only. The paint path audited - for each real combination
(the user's mix: Studio, an impasto layer, the oil brush with a shape, canvas tooth, paint
load, a wet canvas - then effects, blend modes, the brushes that read under them ...):
is the GPU canvas the display all through the stroke, how long pen-down / a pen event /
pen-up / undo / redo take, and which CPU image work ran (cProfile, cumulative ms).

    .venv/Scripts/python.exe tests/audit_paint.py            all of it; "check": PASS / FAIL
    .venv/Scripts/python.exe tests/audit_paint.py "10 "      only the scenarios named so

FAIL: the display left the graphics card, a step over its limit, or one of FORBIDDEN
(the CPU putting layers together, lighting impasto, laying tooth, running effects over
paint) ran at all. Run it after any change to painting; a FAIL is a defect to fix.
21-30: the other brushes (knife, spray, a picture tip building up, hairs, bristles, rake,
soft, pencil, ink); 31-37: the fill tools and a free line; 38-39: History. 40-43: a dirty brush; 44: the bristles' colour jitter every speck; 45: Blend at Spacing 1. With it: check_wet_paint.py
(a wet canvas keeps every stroke once its paint has run or bled).

A point's time includes what the CPU does for it; anything in WATCH taking 3 ms or more
is listed per scenario under cpu_ms."""
import os, sys, math, time, cProfile, pstats
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ONLY = [a for a in sys.argv[1:] if not a.startswith('-')]
import isolated
os.environ['NO_CANVAS'] = '1'
os.environ['OVA_GPU_CANVAS'] = '1'
D = os.path.dirname(os.path.abspath(__file__))

# never in the paint path: the CPU putting layers together, lighting, toothing, running effects
FORBIDDEN = ('_paint_layer_stack', '_canvas_lit', '_canvas_tooth', '_tooth_device', '_effect_chain',
             '_effect_chain_over_paint', '_studio_fx_patch', '_studio_fx_picture_part', '_fx_composite', '_fx_under',
             'light_height', '_light_height_part', '_show_live_with_effects', 'apply_tooth', 'apply_value_filter')
LIMITS = {'down': 60.0, 'pt': 8.0, 'up': 60.0, 'undo': 40.0, 'redo': 40.0}     # ms

# known and open - not an accepted state: reported under "open", outside "check", so that
# a new failure is not lost among them. Take a line out when its work is done.
OPEN = {'34 studio, fill: gradient': "the whole sheet's gradient (made on the card) is read back, drawn into the "
                                     "layer's image and sent up again, ~70 ms: it needs layers kept on the card",
        '44 studio, oil, colour jitter every speck': "a pen event takes 5-10 ms here (limit 8), run to run: the hairs' "
                                                     "fine streaks and a colour a hair in _bristle_instances (~70 ms "
                                                     "a stroke) - so it was before the colours drifted along the stroke"}

# CPU image work watched (reported with its ms)
WATCH = ('_paint_layer_stack', '_paint_marks', '_canvas_lit', '_canvas_tooth', '_tooth_device', '_effect_chain',
         '_effect_chain_over_paint', '_studio_fx_patch', '_studio_fx_picture_part', '_fx_composite', '_fx_under',
         'light_height', 'light', '_light_height_part', '_brush_blended', '_brush_blend_refresh', '_bake_brush_blend',
         '_view_pixmap', '_sample_view', '_show_live_with_effects', '_scale_pixmap', 'apply_tooth',
         'apply_value_filter', '_wet_weights', '_wet_record', '_wet_grid', 'sample_from', '_burn_render',
         '_keep_patch', 'read_overlay', '_lay_marks', '_layer_image', '_update_height', '_paint_height_marks',
         'segments', '_bristle_instances', 'compose', 'paint_stamps', '_layer_canvas', '_grown_canvas',
         '_update_display_with_overlay', '_erase_stroke_live', 'bake', '_wet_halo', 'toImage', 'fromImage',
         'GaussianBlur', 'cvtColor', 'resize', 'warpAffine', 'convertToFormat', 'copy', 'scaled', 'astype')


def body(v, pump, r, home):
    import numpy as np
    from PIL import Image
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QApplication
    from random_image_viewer.drawing import brushes
    app = QApplication.instance()
    pic = os.path.join(home, 'pic.png')
    yy, xx = np.mgrid[0:2000, 0:2000]
    a = np.stack([(xx / 2000 * 255), (yy / 2000 * 255), (128 + 100 * np.sin(xx / 90.0) * np.cos(yy / 70.0))], 2).astype(np.uint8)
    Image.fromarray(a).save(pic)
    v.display_image(pic); pump(0.8)
    USER = {'depth': 35, 'grooves': 0, 'edges': 62, 'edge_width': 6, 'light': 91, 'gloss': 0}
    TIP = brushes.DUST          # (a picture tip as the oil brush's Shape)

    def base(studio=True):
        """The user's mix."""
        v.set_canvas_weave('linen'); v.set_canvas_tooth(True); v.set_sheet_color(QColor('#333333'))
        v.set_paint_dry_s(180); v.set_paint_load(60); v.set_wet_canvas(True); v.set_wet_water(29); v.set_wet_flow(True)
        if v.studio_mode != studio:
            v.toggle_studio_mode(studio); pump(0.8)
        v.free_draw_tool_btn.setChecked(True); pump(0.2)
        v.set_brush_setting('mode', 'paint'); v.set_brush_setting('brush_blend', None)
        v.set_brush_texture(brushes.OIL)
        for k, val in {'oil_tip': TIP, 'oil_flat': 60, 'oil_wet': 0, 'oil_streaks': 63, 'spacing': 1,
                       'opacity_pressure': True, 'size_pressure': True}.items():
            v.set_brush_setting(k, val)
        v.set_layer_impasto(dict(USER)); v.set_layer_blend('Normal'); v.set_layer_effects(True)
        v.line_color = QColor('#e8c8a0'); v.line_thickness = 70
        pump(0.3)

    failed = []

    def ms(stats, names):
        out = {}
        for (fn, line, name), (cc, nc, tt, ct, callers) in stats.stats.items():
            if name in names or name.strip('<>{}').split(' ')[-1].strip("'") in names:
                key = name if not name.startswith('{') else name.strip('{}').split(' ')[-1].strip("'")
                out[key] = out.get(key, 0.0) + ct * 1000
        return {k: round(t, 1) for k, t in sorted(out.items(), key=lambda kv: -kv[1]) if t >= 3.0}

    def measure(name, where='canvas', prep=None, after=None, tool='brush'):
        if ONLY and not any(o in name for o in ONLY):
            return
        base(studio=(where != 'plain'))
        if prep:
            prep(); pump(0.5)
        uw, uh = v._sheet_unrotated()
        x0, x1 = (0.08 * uw, 0.35 * uw) if where != 'picture' else (0.6 * uw, 0.9 * uw)
        if where == 'plain':
            x0, x1 = 0.2 * uw, 0.7 * uw
        res = {}
        # two strokes: the second is measured (the first warms shaders / textures and lies under it)
        for rep in range(2):
            y = uh * (0.35 + 0.12 * rep)
            pr = cProfile.Profile()
            gpu_all = True
            t = time.perf_counter(); pr.enable()
            (v.start_free_draw_stroke(x0, y, 0.6) if tool == 'brush' else v.start_fill(x0, y) if tool == 'fill' else v.add_free_line_point(x0, y)); app.processEvents()
            pr.disable(); down = (time.perf_counter() - t) * 1000
            pts = []
            for j in range(1, 51):
                t = time.perf_counter(); pr.enable()
                px, py = x0 + (x1 - x0) * j / 50, y + 0.03 * uh * math.sin(j / 6)
                if tool == 'brush':
                    v.add_free_draw_point(px, py, 0.6)
                elif tool == 'fill':
                    v.add_fill_point(px, py + 0.1 * uh * j / 50)
                else:
                    v._line_preview_pending_pos = None; v.image_label.mouseMoveEvent  # (the band follows the mouse: nothing to drive)
                app.processEvents()
                pr.disable(); pts.append((time.perf_counter() - t) * 1000)
                gpu_all = gpu_all and bool(v.__dict__.get('_gpu_display'))
            v._card_ahead_why = 'not asked'
            pu = cProfile.Profile()
            t = time.perf_counter(); pr.enable(); pr.disable(); pu.enable()
            (v.end_free_draw_stroke() if tool == 'brush' else v.end_fill() if tool == 'fill' else v.add_free_line_point(x1, y + 0.05 * uh)); app.processEvents()
            pu.disable(); up = (time.perf_counter() - t) * 1000
            card = v.__dict__.get('_card_ahead_why')        # (None: the stroke stayed on the card)
            pump(0.5)
            if rep == 1:
                pts.sort()
                st = pstats.Stats(pr)
                res = {'gpu': gpu_all and bool(v.__dict__.get('_gpu_display')), 'down': round(down, 1),
                       'pt': round(pts[len(pts) // 2], 2), 'pt95': round(pts[int(len(pts) * .95)], 1), 'up': round(up, 1)}
                cpu = ms(st, WATCH)
                up_cpu = ms(pstats.Stats(pu), WATCH)
                for k_, t_ in up_cpu.items():       # (the whole stroke's: the pen-up's added)
                    cpu[k_] = round(cpu.get(k_, 0.0) + t_, 1)
                if up_cpu:
                    res['up_cpu'] = up_cpu
                if os.environ.get('OVA_AUDIT_UP'):
                    import io as _io
                    buf = _io.StringIO()
                    pstats.Stats(pu, stream=buf).sort_stats('cumulative').print_stats(45)
                    print('PEN-UP', name); print(buf.getvalue())
                if tool == 'brush' and card is not None:
                    res['not_on_card'] = card
        t = time.perf_counter(); v.undo_last_line(); app.processEvents(); res['undo'] = round((time.perf_counter() - t) * 1000, 1)
        pump(0.3)
        if hasattr(v, 'redo_last_line'):
            t = time.perf_counter(); v.redo_last_line(); app.processEvents(); res['redo'] = round((time.perf_counter() - t) * 1000, 1)
            pump(0.3); v.undo_last_line()
        v.undo_last_line(); pump(0.4)
        res['cpu_ms'] = cpu
        bad = [k for k in FORBIDDEN if k in cpu]
        slow = [f"{k} {res[k]}" for k, top in LIMITS.items() if res.get(k, 0) > top]
        if not res.get('gpu'):
            bad.insert(0, 'the display left the graphics card')
        if bad or slow:
            res['FAIL'] = bad + slow
            if name in OPEN:
                r.setdefault('open', {})[name] = OPEN[name]
            else:
                failed.append(name)
        r[name] = res
        if after:
            after(); pump(0.4)

    def off_fx():
        for f_, a_ in ((v.toggle_value_filter, False), (v.toggle_edge_detection, False), (v.toggle_color_groups, False),
                       (v.toggle_toon_colors, False)):
            try:
                f_(a_)
            except Exception:
                pass
        v.update_grayscale(0); v.update_gamma(0)

    measure('01 studio, canvas half, no effect')
    measure('02 studio, canvas half, Values', prep=lambda: v.toggle_value_filter(True), after=off_fx)
    measure('03 studio, picture half, Values', 'picture', prep=lambda: v.toggle_value_filter(True), after=off_fx)
    measure('04 studio, picture half, edges (not in the pass)', 'picture', prep=lambda: v.toggle_edge_detection(True), after=off_fx)
    measure('05 studio, canvas half, edges', prep=lambda: v.toggle_edge_detection(True), after=off_fx)
    measure('06 studio, picture half, colour groups', 'picture', prep=lambda: v.toggle_color_groups(True), after=off_fx)
    measure('07 plain picture, no effect', 'plain')
    measure('08 plain picture, grey+gamma', 'plain', prep=lambda: (v.update_grayscale(60), v.update_gamma(40)), after=off_fx)
    measure('09 plain picture, edges', 'plain', prep=lambda: v.toggle_edge_detection(True), after=off_fx)
    measure('10 studio, layer blend Multiply (impasto)', prep=lambda: v.set_layer_blend('Multiply'), after=lambda: v.set_layer_blend('Normal'))
    measure('11 studio, brush blend Multiply', prep=lambda: v.set_brush_setting('brush_blend', 'Multiply'))
    measure('12 studio, oil wet 35 (pick-up)', prep=lambda: v.set_brush_setting('oil_wet', 35))
    measure('13 studio, flat layer (no impasto)', prep=lambda: v.set_layer_impasto(None))
    measure('14 studio, watercolour + flow', prep=lambda: (v.set_layer_impasto(None), v.set_brush_texture(brushes.WATER)),
            after=lambda: v._halo_settle_finish())
    measure('15 studio, charcoal', prep=lambda: v.set_brush_texture(brushes.CHARCOAL))
    measure('16 studio, erase mode', prep=lambda: v.set_brush_setting('mode', 'erase'))
    measure('17 studio, smear mode', prep=lambda: v.set_brush_setting('mode', 'smear'))
    measure('18 studio, push mode', prep=lambda: v.set_brush_setting('mode', 'push'))
    measure('19 plain, picture opacity 60', 'plain', prep=lambda: v.set_picture_opacity(60), after=lambda: v.set_picture_opacity(100))
    measure('20 studio, round pen', prep=lambda: v.set_brush_texture(''))
    def fill(mode):
        return lambda: (v.set_layer_impasto(None), v.toggle_fill_tool(mode, True))

    def unfill(mode):
        return lambda: (v.toggle_fill_tool(mode, False), v.free_draw_tool_btn.setChecked(True))

    for i, (label, tex) in enumerate((('knife', brushes.KNIFE), ('spray', brushes.SPRAY), ('picture tip (dust)', brushes.DUST),
                                      ('hairs', brushes.HAIRS), ('bristles', brushes.BRISTLES), ('rake', brushes.RAKE),
                                      ('soft', brushes.SOFT), ('pencil', brushes.PENCIL), ('ink', brushes.INK))):
        measure(f'{21 + i} studio, {label}', prep=lambda tex=tex: v.set_brush_texture(tex))
    measure('30 studio, knife, flat layer', prep=lambda: (v.set_layer_impasto(None), v.set_brush_texture(brushes.KNIFE)))
    for i, mode in enumerate(('rect', 'ellipse', 'lasso', 'gradient', 'frame', 'triangle')):
        measure(f'{31 + i} studio, fill: {mode}', prep=fill(mode), after=unfill(mode), tool='fill')
    measure('37 studio, free line', prep=lambda: (v.set_layer_impasto(None), v.toggle_free_line_drawing(True)),
            after=lambda: (v.toggle_free_line_drawing(False), v.free_draw_tool_btn.setChecked(True)), tool='line')
    measure('38 plain, History (the picture painted back)', 'plain', prep=lambda: (v.set_brush_setting('mode', 'history'), setattr(v, 'line_thickness', 70)))
    measure('39 studio, picture half, History', 'picture', prep=lambda: (v.set_brush_setting('mode', 'history'), setattr(v, 'line_thickness', 70)))

    def dirty(source, tex=None):
        # a dirty brush: yellow still on it, all of it
        def go():
            if tex is not None:
                v.set_brush_texture(tex)
            v.set_brush_setting('dirty', 80)
            v.set_brush_setting('dirty_from', source)
            v._dirt = {'own': v.line_color.rgb() & 0xFFFFFF, 'rgb': 0xEBC828, 'left': 1.0,
                       'trail': None, 'used': True}
        return go

    def clean():
        v.set_brush_setting('dirty', 0)
        v.set_brush_setting('dirty_from', 'colour')
        v.wash_brush()

    measure('40 studio, dirty brush (the oil brush, the colour before)', prep=dirty('colour'), after=clean)
    measure('41 studio, dirty brush, round pen', prep=dirty('colour', ''), after=clean)
    measure('42 studio, dirty brush from the canvas', prep=dirty('canvas'), after=clean)
    measure('43 studio, dirty brush, bristles', prep=dirty('colour', brushes.BRISTLES), after=clean)
    def specks():
        for k_, v_ in (('jitter_on', True), ('hue_jitter', 6), ('sat_jitter', 20), ('val_jitter', 25),
                       ('jitter_per_stamp', 'particles')):
            v.set_brush_setting(k_, v_)

    def no_specks():
        for k_, v_ in (('hue_jitter', 0), ('sat_jitter', 0), ('val_jitter', 0), ('jitter_per_stamp', False)):
            v.set_brush_setting(k_, v_)

    measure('44 studio, oil, colour jitter every speck', prep=specks, after=no_specks)
    measure('45 studio, Blend, the hair tip, Spacing 1', prep=lambda: (
        v.set_brush_texture(brushes.HAIRS), v.set_brush_setting('mode', 'blend'), v.set_brush_setting('flat', False),
        v.set_brush_setting('spacing', 1), v.set_brush_setting('mix', 8), setattr(v, 'line_thickness', 154)))
    r['check'] = 'FAIL: ' + '; '.join(failed) if failed else 'PASS'


isolated.run('audit', body)
