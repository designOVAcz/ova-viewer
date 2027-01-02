"""Fast checks that need no window and no graphics card: a few seconds in all.

    .venv/Scripts/python.exe tests/test_units.py            every test; exit code 1 if one fails
    .venv/Scripts/python.exe tests/test_units.py lift       only the tests with "lift" in their name

Each test is a function named test_...; it fails by raising (an assert). They hold the faults
that were found the slow way - in a screen recording - so they cannot come back unseen.
"""
import math
import os
import random
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtGui import QColor, QTransform            # noqa: E402

from random_image_viewer.drawing import brushes, paint_amount       # noqa: E402


# ---------------------------------------------------------------- helpers

def trail(size=134, **settings):
    """A stamp trail as the app starts one (no tip picture, pressure on, no smoothing: the
    1 EUR filter goes by the clock)."""
    s = dict(brushes.DEFAULT_SETTINGS)
    s.update(smoothing=0, spacing=3)
    s.update(settings)
    return brushes.StampTrail(s, None, QColor('#ffffff'), size, QTransform(), True, seed=7)


def draw(t, points):
    """*points*: (x, y, pressure). The stamps laid, the pen lifted."""
    x, y, _p = points[0]
    t.add(x, y)                                 # (the first point: no pressure yet, as the app feeds it)
    for x, y, p in points[1:]:
        t.add(x, y, pressure=p)
    return list(t.finish(pressure=points[-1][2]))


def hand(x0, y0, x1, y1, n=26, settle=7, jit=1.6, seed=5):
    """A stroke as a hand makes it: the pen settles (jitter, pressure rising), goes, and lifts
    (jitter, pressure falling)."""
    rng = random.Random(seed)
    pts = [(x0 + rng.uniform(-jit, jit), y0 + rng.uniform(-jit, jit), 0.15 + 0.6 * i / settle) for i in range(settle)]
    for i in range(1, n + 1):
        k = i / n
        k = k * k * (3 - 2 * k)
        pts.append((x0 + (x1 - x0) * k, y0 + (y1 - y0) * k, 0.8))
    pts += [(x1 + rng.uniform(-jit, jit), y1 + rng.uniform(-jit, jit), 0.75 - 0.65 * (i + 1) / settle) for i in range(settle)]
    return pts


def swing(stamps, want):
    """The furthest any stamp's angle is from *want* (radians), in degrees."""
    worst = 0.0
    for s in stamps:
        d = (s[3] - want + math.pi) % (2 * math.pi) - math.pi
        worst = max(worst, abs(d))
    return math.degrees(worst)


# ---------------------------------------------------------------- the stamp trail

class _Clock:
    """The pen's smoothing goes by the clock: 8 ms a pen event, the same every run."""

    def __init__(self):
        self.t = 0.0

    def perf_counter(self):
        self.t += 0.008
        return self.t


def test_lift_pressure_stays_in_range():
    """2026-12-26: the pen pressing less made the step shorter than the way already gone; the
    stamp was laid before its piece began and its pressure read off the line past its end -
    1.99, a stamp twice the brush's size where the pen lifted. (It takes the pen's smoothing
    to show: the stroke's last piece, from the smoothed place on to the pen's own.)"""
    # (the hand presses 0.8 at most: no stamp may be bigger or stronger than that gives)
    biggest = 134 * brushes.pressure_size(0.8) + 1e-6
    strongest = brushes.pressure_opacity(0.8) + 1e-6
    real = brushes.time
    try:
        for smoothing in (0, 25, 100):
            for seed in range(40):
                brushes.time = _Clock()
                stamps = draw(trail(smoothing=smoothing), hand(200, 500, 350, 170, seed=seed))
                assert stamps, "a stroke with no stamps"
                size = max(s[2] for s in stamps)
                assert size <= biggest, f"smoothing {smoothing}, seed {seed}: a stamp {size:.0f} px, the brush {biggest:.0f}"
                assert min(s[2] for s in stamps) > 0.0
                assert max(s[4] for s in stamps) <= strongest, f"smoothing {smoothing}, seed {seed}: a stamp stronger than the pen pressed"
    finally:
        brushes.time = real


def test_direction_ignores_jitter_at_both_ends():
    """2026-12-26: the direction turned 35 % towards every step however short; a pen settling
    or lifting spun the brush by 90-160 degrees."""
    want = math.atan2(170 - 500, 350 - 200)
    for seed in range(12):
        stamps = draw(trail(), hand(200, 500, 350, 170, seed=seed))
        assert swing(stamps, want) < 25.0, f"seed {seed}: the brush swung {swing(stamps, want):.0f} degrees"


def test_direction_turns_back_with_the_pen():
    """Back over its own stroke: the direction follows, once the pen has really gone back."""
    pts = [(100 + 4 * i, 300, 0.8) for i in range(60)] + [(336 - 4 * i, 300, 0.8) for i in range(60)]
    stamps = draw(trail(), pts)
    there = [s for s in stamps[:len(stamps) // 2 - 6]]
    back = stamps[-10:]
    assert swing(there[6:], 0.0) < 3.0
    assert swing(back, math.pi) < 3.0, "the brush did not turn round going back"


def test_direction_follows_a_curve():
    pts = [(400 + 200 * math.cos(a), 400 + 200 * math.sin(a), 0.8) for a in [i * 0.03 for i in range(105)]]
    stamps = draw(trail(), pts)
    for s in stamps[8:]:
        a = math.atan2(s[1] - 400, s[0] - 400) + math.pi / 2      # the circle's tangent there
        d = abs((s[3] - a + math.pi) % (2 * math.pi) - math.pi)
        assert math.degrees(d) < 12.0, f"off the curve by {math.degrees(d):.0f} degrees"


def test_tap_leaves_one_stamp():
    t = trail()
    t.add(300, 300)
    stamps = list(t.finish(pressure=0.6))
    assert len(stamps) == 1, f"{len(stamps)} stamps for a tap"
    assert abs(stamps[0][0] - 300) < 1e-6 and abs(stamps[0][1] - 300) < 1e-6


def test_short_stroke_is_not_lost():
    """Points held for a direction are laid when the pen lifts, however short the stroke."""
    stamps = draw(trail(), [(300, 300, 0.7), (300.5, 300.2, 0.7), (301, 300.1, 0.7)])
    assert len(stamps) >= 1


def test_stamps_are_evenly_spaced():
    stamps = draw(trail(size=100, spacing=10, size_pressure=False), [(100 + 5 * i, 200, 0.8) for i in range(80)])
    gaps = [math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(stamps[2:], stamps[3:])]
    assert gaps and max(gaps) < 10.5 and min(gaps) > 9.5, f"gaps {min(gaps):.2f} .. {max(gaps):.2f}"


def test_same_points_same_stamps():
    """A stroke is its stamps: the same pen, the same stroke."""
    a = draw(trail(), hand(200, 500, 350, 170))
    b = draw(trail(), hand(200, 500, 350, 170))
    assert len(a) == len(b) and all(tuple(p) == tuple(q) for p, q in zip(a, b))


# ---------------------------------------------------------------- how much paint (impasto)

def stamps_along(points, size=120.0):
    return [(x, y, size, 0.0, 1.0, 0xffffff, 0.8) for x, y in points]


def test_amount_counts_a_second_pass():
    there = [(100 + 6 * i, 300) for i in range(80)]
    one = paint_amount.of_stamps(stamps_along(there))
    two = paint_amount.of_stamps(stamps_along(there + there[::-1]))
    assert one.count.max() <= 1.0
    assert two.count.max() >= 2.0, "going back over the stroke left it no thicker"


def test_field_shapes():
    a = paint_amount.of_stamps(stamps_along([(100 + 6 * i, 300) for i in range(80)]))
    f = a.field(comb=0.6)
    assert f is not None and len(f) == 10
    u8, _x, _y, cell, _top, a8, size, comb, n8, own = f
    assert len(own[0]) == len(own[1]) == 4 and abs(sum(own[1]) - 1.0) < 1e-6
    assert u8.shape == a8.shape == n8.shape
    assert abs(cell - size / paint_amount.CELLS) < 1e-6 and abs(comb - 0.6) < 1e-9
    assert a.field(heap=0.0, comb=0.0) is None, "one pass, no heap, no furrows: nothing to hand on"


def test_furrows_run_along_a_straight_stroke():
    """Across the stroke the furrows change; along it they do not."""
    import numpy as np
    size = 120.0
    a = paint_amount.of_stamps(stamps_along([(100 + 6 * i, 300) for i in range(120)], size), size)
    _u8, ox, oy, cell, _top, a8, _size, _comb, n8, own = a.field(comb=1.0)
    xs = np.linspace(300, 600, 200, dtype=np.float32)

    def at(x, y):
        return paint_amount.furrow_at(a8, n8, (x - ox) / cell, (y - oy) / cell, 40.0, own)

    along = at(xs, np.full_like(xs, 310.0))
    across = at(np.full(200, 450.0, np.float32), np.linspace(250, 350, 200, dtype=np.float32))
    assert float(along.max() - along.min()) < 0.03, f"furrows wave along the stroke: {along.max() - along.min():.3f}"
    assert float(across.max() - across.min()) > 0.3, "no furrows across the stroke"


def test_furrows_keep_their_place_going_back():
    """2026-12-26: going back over its stroke the brush combs the same furrows (the place
    across changed sign at every turn back, and the seams between were drawn as rings)."""
    import numpy as np
    size = 120.0
    there = [(100 + 6 * i, 300) for i in range(100)]
    one = paint_amount.of_stamps(stamps_along(there, size), size)
    two = paint_amount.of_stamps(stamps_along(there + there[::-1], size), size)
    ys = np.linspace(260, 340, 160, dtype=np.float32)
    xs = np.full(160, 400.0, np.float32)

    def profile(a):
        _u8, ox, oy, cell, _top, a8, _size, _comb, n8, own = a.field(comb=1.0)
        return paint_amount.furrow_at(a8, n8, (xs - ox) / cell, (ys - oy) / cell, 40.0, own)

    diff = float(np.abs(profile(one) - profile(two)).max())
    assert diff < 0.03, f"the furrows moved by going back: {diff:.3f}"


def test_no_rings_between_two_lanes():
    """Two lanes side by side in one stroke: between them the furrows cross-fade - the place
    across, blended, ran through every value between the two and drew every furrow between."""
    import numpy as np
    size = 120.0
    lane1 = [(100 + 6 * i, 300) for i in range(100)]
    lane2 = [(694 - 6 * i, 345) for i in range(100)]
    a = paint_amount.of_stamps(stamps_along(lane1 + lane2, size), size)
    _u8, ox, oy, cell, _top, a8, _size, _comb, n8, own = a.field(comb=1.0)
    ys = np.linspace(240, 400, 1600, dtype=np.float32)
    f = paint_amount.furrow_at(a8, n8, (np.full(1600, 400.0, np.float32) - ox) / cell, (ys - oy) / cell, 40.0, own)
    turns = int((np.diff(np.sign(np.diff(f))) != 0).sum())
    # (9.7 waves a brush width is the finest: ~13 over these 160 px, two turns each)
    assert turns < 50, f"{turns} ridges and grooves in 160 px: rings"


def test_thickness_builds_but_never_past_solid():
    assert abs(paint_amount.thickness(0.5, 1) - 0.5) < 1e-9
    assert abs(paint_amount.thickness(0.5, 2) - 0.75) < 1e-9
    assert paint_amount.thickness(0.9, 4) <= 1.0


# ---------------------------------------------------------------- the pen measured

def _meter():
    from random_image_viewer.services import pen_meter
    clock = [0.0]
    return pen_meter, pen_meter.PenMeter(clock=lambda: clock[0]), clock


def test_pen_meter_rates_and_lag():
    _pm, m, clock = _meter()
    for _ in range(3):
        m.down(100.0, 100.0, 0.2, (10, 0), True, [1400, 900], 1.0)
        for i in range(1, 50):
            clock[0] += 0.004                      # the tablet: 250 events a second
            m.tablet(0.5, 100 + i, 100, (10, 0))
            if i % 2 == 0:                          # every second one reaches the stroke: 125 a second
                m.move(100.0 + i, 100.0, 0.5, (10, 0))
                if i % 4 == 0:
                    clock[0] += 0.006               # ... and a picture 6 ms later
                    m.frame()
        m.up()
        clock[0] += 0.5
    r = m.report()
    assert r['pen strokes'] == 3
    assert 90 <= r['tablet events a second'] <= 250, r['tablet events a second']
    assert 60 <= r['stroke points a second'] <= 130, r['stroke points a second']
    assert r['lean reported'] is True
    lag = r['pen to screen (ms)']
    assert lag and 5.0 <= lag['middle'] <= 20.0, lag
    assert any('whole screen px' in f for f in m.findings(r)), "whole-px points not pointed out"


def test_pen_meter_wander_at_the_ends():
    _pm, m, clock = _meter()
    m.down(100.0, 100.0, 0.3, None, True, [1400, 900], 2.0)       # (2 picture px a screen px)
    for dx in (3.0, -2.0, 4.0):                                   # set down, 90 ms: within 4 picture px = 2 screen px
        clock[0] += 0.03
        m.move(100.0 + dx, 100.0, 0.5)
    for i in range(40):
        clock[0] += 0.01
        m.move(110.0 + 10 * i, 100.0, 0.8)
    m.up()
    key = [k for k in m.report() if k.startswith('set-down')][0]
    mid, most = m.report()[key]
    # (within 80 ms: 3 right, 5 back = 8 px gone to get 2: 6 picture px of wobble = 3 screen px)
    assert 2.5 <= most <= 3.5, most


def test_pen_meter_a_fast_straight_start_is_no_wobble():
    """The first report made said 45 px: the hand's speed, not its wobble."""
    _pm, m, clock = _meter()
    m.down(100.0, 100.0, 0.3, None, True, [1400, 900], 1.0)
    for i in range(1, 40):
        clock[0] += 0.005
        m.move(100.0 + 9.0 * i, 100.0 + 2.0 * i, 0.6)        # ~1800 px a second
    m.up()
    rep = m.report()
    for end in ('set-down', 'lift'):
        key = [k for k in rep if k.startswith(end)][0]
        assert rep[key][1] < 0.5, (end, rep[key])


def test_pen_meter_hard_press():
    _pm, m, clock = _meter()
    assert m.hard_press() is None, "too few points to say"
    for s in range(10):
        m.down(0.0, 0.0, 0.1, None, True, [1400, 900], 1.0)
        for i in range(40):
            clock[0] += 0.005
            m.move(float(i), 0.0, 0.2 + 0.4 * i / 39.0)       # up to 0.6, as the hand in the first report
        m.up()
    assert 0.57 <= m.hard_press() <= 0.6001, m.hard_press()


def test_pen_recording_round_trip():
    import tempfile
    pm, m, clock = _meter()
    m.down(10.5, 20.25, 0.4, (5, -3), True, [800, 600], 1.5)
    clock[0] += 0.008
    m.move(12.0, 21.0, 0.6, (5, -3))
    clock[0] += 0.008
    m.up()
    path = os.path.join(tempfile.mkdtemp(), 'x.ovapen.json')
    assert m.save(path) == 1
    s = pm.load(path)[0]
    assert s['pen'] and s['sheet'] == [800, 600] and s['unit'] == 1.5
    assert s['points'][0] == [0.0, 10.5, 20.25, 0.4, 5.0, -3.0]
    assert s['points'][1][:4] == [8.0, 12.0, 21.0, 0.6]
    assert s['points'][-1][3] == 0.0, "the lift is the last point"


# ---------------------------------------------------------------- brush presets

def test_preset_keeps_only_what_differs():
    from random_image_viewer.drawing import brush_presets
    s = dict(brushes.DEFAULT_SETTINGS)
    s.update(texture=brushes.HAIRS, mode='paint', body=250, comb=70, panel_open='tip', texture_blend=':soft', size_erase=80)
    p = brush_presets.capture(s, 90, 200, "  Mine ")
    assert p['name'] == 'Mine' and p['tip'] == brushes.HAIRS and p['size'] == 90 and p['opacity'] == 200
    assert p['settings'] == {'body': 250, 'comb': 70}, p['settings']
    back = brush_presets.settings_of(p, keep={'panel_open': 'stroke', 'size_erase': 80})
    assert back['body'] == 250 and back['comb'] == 70 and back['mode'] == 'paint'
    assert back['panel_open'] == 'stroke' and back['size_erase'] == 80, "the app's own state is not the preset's"
    assert back['spacing'] == brushes.DEFAULT_SETTINGS['spacing']


def test_preset_file_carries_its_picture_tip():
    import tempfile
    from random_image_viewer.drawing import brush_presets
    there, here = tempfile.mkdtemp(), tempfile.mkdtemp()
    tip = os.path.join(there, 'my tip.png')
    data = bytes(range(256)) * 4
    with open(tip, 'wb') as f:
        f.write(data)
    s = dict(brushes.DEFAULT_SETTINGS)
    s.update(texture=tip, spacing=7)
    path = brush_presets.save(brush_presets.capture(s, 40, 255, "Chalk / rough"), there)
    assert os.path.basename(path) == 'Chalk  rough.ovabrush', os.path.basename(path)
    os.remove(tip)                                  # another computer: the picture is not there
    got = brush_presets.load(path, os.path.join(here, 'tips'))
    assert got['name'] == "Chalk / rough" and got['settings'] == {'spacing': 7}
    assert got['tip'] != tip and os.path.dirname(got['tip']) == os.path.join(here, 'tips')
    with open(got['tip'], 'rb') as f:
        assert f.read() == data, "the tip's picture changed on the way"


def test_preset_starters_are_sound():
    from random_image_viewer.drawing import brush_presets
    names = [p['name'] for p in brush_presets.STARTERS]
    assert len(names) == len(set(names))
    for p in brush_presets.STARTERS:
        assert p['tip'].startswith(':'), f"{p['name']}: the app's presets use its own tips"
        assert p['mode'] in brushes.MODE_MIX, p['mode']
        for key in p['settings']:
            assert key in brushes.DEFAULT_SETTINGS, f"{p['name']}: no setting called {key}"


def test_preset_rejects_other_files():
    import tempfile
    from random_image_viewer.drawing import brush_presets
    path = os.path.join(tempfile.mkdtemp(), 'x.ovabrush')
    with open(path, 'w') as f:
        f.write('{"something": "else"}')
    try:
        brush_presets.load(path)
    except ValueError:
        return
    raise AssertionError("a file that is no preset was taken for one")


# ---------------------------------------------------------------- runner

# ---------------------------------------------------------------- other programs: profiles, PSD

def test_profile_a_wide_gamut_picture_is_shown_as_srgb():
    """Adobe RGB / Display P3 (200, 100, 50) mean more red and less blue in sRGB; they were
    shown as their raw numbers (duller)."""
    from PySide6.QtGui import QColorSpace, QImage
    from random_image_viewer import colour_profile
    for space, want in ((QColorSpace.AdobeRgb, (227, 100, 42)), (QColorSpace.DisplayP3, (215, 93, 31))):
        im = QImage(8, 8, QImage.Format_RGB888)
        im.fill(QColor(200, 100, 50))
        im.setColorSpace(QColorSpace(space))
        c = colour_profile.to_srgb(im).pixelColor(3, 3)
        assert max(abs(a - b) for a, b in zip((c.red(), c.green(), c.blue()), want)) <= 1, (space, c.getRgb())


def test_profile_srgb_and_untagged_pictures_are_not_touched():
    """Most files: no profile, or the sRGB one. The very same image comes back (no work, no change)."""
    from PySide6.QtGui import QColorSpace, QImage
    from random_image_viewer import colour_profile
    plain = QImage(8, 8, QImage.Format_RGB888)
    plain.fill(QColor(200, 100, 50))
    assert colour_profile.to_srgb(plain) is plain
    tagged = QImage(plain)
    tagged.setColorSpace(QColorSpace(QColorSpace.SRgb))
    assert colour_profile.to_srgb(tagged) is tagged


def test_profile_a_saved_png_says_it_is_srgb():
    """A PNG from an encoder that writes no profile gets the sRGB one; its pixels are the same."""
    import io as _io
    import cv2
    import numpy as np
    from PIL import Image
    from random_image_viewer import colour_profile
    a = np.random.RandomState(3).randint(0, 255, (20, 30, 4)).astype(np.uint8)
    ok, data = cv2.imencode('.png', a)
    out = colour_profile.png_with_srgb(data.tobytes())
    back = Image.open(_io.BytesIO(out))
    assert back.info.get('icc_profile'), "no profile in the PNG"
    assert (np.asarray(back)[..., [2, 1, 0, 3]] == a).all()
    assert colour_profile.png_with_srgb(out) == out, "a second profile was put in"
    assert colour_profile.png_with_srgb(b'not a png') == b'not a png'


def test_psd_layers_as_another_reader_sees_them():
    """Three layers written, read back by Pillow (its own PSD reader) and by the file's bytes:
    size, names, boxes cut to the paint, blend mode, opacity, the hidden flag, the pixels."""
    import tempfile
    import numpy as np
    from PIL import Image
    from random_image_viewer import psd_export
    w, h = 64, 48
    sheet = np.zeros((h, w, 4), np.uint8); sheet[...] = (150, 160, 175, 255)
    one = np.zeros((h, w, 4), np.uint8); one[10:20, 8:40] = (16, 16, 16, 255)
    two = np.zeros((h, w, 4), np.uint8); two[30:36, 20:60] = (192, 32, 32, 200)
    empty = np.zeros((h, w, 4), np.uint8)
    flat = np.ascontiguousarray(sheet[..., :3]).copy()
    flat[10:20, 8:40] = 16
    path = os.path.join(tempfile.mkdtemp(), 't.psd')
    psd_export.write_psd(path, w, h, flat, [
        {'name': 'Canvas', 'rgba': sheet},
        {'name': 'Čára 1', 'rgba': one, 'visible': False},
        {'name': 'Shade', 'rgba': two, 'opacity': 60, 'blend': 'Multiply'},
        {'name': 'Nothing yet', 'rgba': empty}])
    im = Image.open(path)
    assert im.size == (w, h) and im.mode == 'RGB' and len(im.layers) == 4
    assert im.getpixel((10, 12)) == (16, 16, 16) and im.getpixel((2, 2)) == (150, 160, 175)
    said = psd_export.read_layers(path)
    assert [d['name'] for d in said] == ['Canvas', 'Čára 1', 'Shade', 'Nothing yet']
    assert said[1]['box'] == (10, 8, 20, 40) and said[2]['box'] == (30, 20, 36, 60) and said[3]['box'] == (0, 0, 0, 0)
    assert said[2]['blend'] == b'mul ' and said[2]['opacity'] == 153 and said[2]['alpha'] == 200
    assert not said[1]['visible'] and said[0]['visible'] and said[2]['visible']
    im.seek(3)
    im.load()
    assert im.getpixel((30, 32))[:3] == (192, 32, 32)


def test_psd_refuses_what_the_format_cannot_hold():
    import numpy as np
    from random_image_viewer import psd_export
    try:
        psd_export.write_psd('nowhere.psd', 40000, 10, np.zeros((10, 40000, 3), np.uint8), [])
    except ValueError:
        return
    raise AssertionError("a 40000 px PSD was written")


# ---------------------------------------------------------------- a dirty brush

def _dirty_line(**settings):
    t = trail(size=40, spacing=20, flat=False, **settings)
    return t, draw(t, [(10 + 12 * i, 50, 0.8) for i in range(120)])


def _far(a, b):
    return sum(abs(((a >> k) & 255) - ((b >> k) & 255)) for k in (0, 8, 16))


def test_dirty_brush_starts_dirty_and_comes_clean():
    yellow = 0xEBC828
    t, stamps = _dirty_line(dirty=80, dirty_rgb=yellow, dirty_left=1.0, dirty_length=5)
    first, last = stamps[0][5], stamps[-1][5]
    assert isinstance(first, int) and _far(first, 0xFFFFFF) > 40, hex(first)    # the old paint is in it
    assert last == 0xFFFFFF, (hex(first), hex(last))         # ... and worn off, 36 brush widths on
    seen = [_far(s[5], 0xFFFFFF) for s in stamps]
    assert all(b <= a for a, b in zip(seen, seen[1:])), "the dirt came back along the stroke"
    assert 0.0 < t.dirt_left() < 0.2, t.dirt_left()


def test_dirty_brush_is_not_random():
    a = _dirty_line(dirty=60, dirty_rgb=0x2040A0, dirty_left=0.7)[1]
    b = _dirty_line(dirty=60, dirty_rgb=0x2040A0, dirty_left=0.7)[1]
    assert [s[5] for s in a] == [s[5] for s in b]


def test_clean_brush_paints_as_before():
    plain = _dirty_line()[1]
    for more in (dict(dirty=80), dict(dirty=0, dirty_rgb=0x2040A0, dirty_left=1.0),
                 dict(dirty=80, dirty_rgb=0x2040A0, dirty_left=0.0)):
        assert _dirty_line(**more)[1] == plain, more


def test_dirt_wears_off_even_when_dirty_is_off():
    t, _stamps = _dirty_line(dirty=0, dirty_rgb=0x2040A0, dirty_left=1.0, dirty_length=10)
    assert t.dirt_left() < 0.2, t.dirt_left()


def test_dirty_brush_leaves_other_modes_alone():
    plain = _dirty_line(mode='erase')[1]
    assert _dirty_line(mode='erase', dirty=80, dirty_rgb=0x2040A0, dirty_left=1.0)[1] == plain


def test_trail_keeps_the_pens_pressure():
    """For an impasto layer: a texture tip's stroke stands thinner under a light pen
    (the viewer's _trail_body reads this)."""
    t = trail(size=40, spacing=20)
    assert t.pressed() == 1.0                      # nothing laid yet
    draw(t, [(10 + 12 * i, 50, 0.3) for i in range(40)])
    assert 0.25 < t.pressed() < 0.4, t.pressed()
    firm = trail(size=40, spacing=20)
    draw(firm, [(10 + 12 * i, 50, 0.9) for i in range(40)])
    assert firm.pressed() > t.pressed() + 0.4


def test_canvas_surface_soft_to_rough():
    """The canvas's Surface shapes its maps: soft keeps more of a thin coat and shows
    fainter, rough keeps less and shows harder; 50 is the canvas untouched."""
    import numpy as np
    from random_image_viewer.drawing import weave

    def at(surface):
        weave.set_surface(surface)
        try:
            h = weave.height_tile('canvas', 512)
            px = np.full((512, 512, 4), 128, np.uint8)          # a half-thick coat
            weave.apply_tooth(px, h, weave.tooth_gain(55))
            tile = weave.tile('canvas', 512, 55)
            bits = np.frombuffer(tile.constBits(), np.uint8).reshape(512, 512, 4)
            return float(px[..., 3].mean()), float(px[..., 3].std()), float(bits[..., 3].mean()), weave.cache_key('canvas')
        finally:
            weave.set_surface(50)
    soft, mid, rough = at(0), at(50), at(100)
    assert mid[3] == 'canvas' and soft[3] != mid[3] != rough[3]
    assert soft[0] > mid[0] + 8 > rough[0] + 16, (soft, mid, rough)      # paint kept: more .. less
    assert soft[1] < mid[1], (soft, mid)                                   # ... and more evenly
    assert soft[2] < mid[2] * 0.8 and rough[2] > mid[2] * 1.2, (soft, mid, rough)    # the weave shown


def main(argv):
    only = argv[1] if len(argv) > 1 else ''
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith('test_') and callable(f) and only in n]
    failed = []
    t0 = time.perf_counter()
    for name, fn in tests:
        try:
            fn()
            print(f"  ok    {name}")
        except Exception:
            failed.append(name)
            print(f"  FAIL  {name}")
            traceback.print_exc()
    print(f"{len(tests) - len(failed)} of {len(tests)} passed in {time.perf_counter() - t0:.1f} s")
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
