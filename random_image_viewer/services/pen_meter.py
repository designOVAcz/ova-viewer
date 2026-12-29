"""✒ What the pen really did, and how fast the app answered it.

Every check of the brushes used a made-up pen. This keeps what a real one sends - the last
strokes, in memory, a few numbers a pen event - so that it can be

* measured (report): how many events a second the tablet sends and how many of them reach
  the stroke, how many pressure levels are used and how the pressure rises and falls, whether
  the pen's lean is reported, how far the pen wanders while it is set down and lifted, and
  how long after a pen event the picture with it is on the screen;
* kept (save) as a file and drawn again (tests/check_pen_replay.py): a check with a real
  hand's jitter, pressure and timing in it.

No Qt here, and nothing of the picture: times and numbers only. The app calls tablet() for
every tablet event over the canvas, down() / move() / up() for the points it feeds a stroke,
and frame() when the canvas has shown a new picture.
"""
import json
import math
import time

MAX_STROKES = 300           # strokes kept (the oldest dropped)
MAX_TABLET = 20000          # tablet events kept for the rates
SETTLE_MS = 80.0            # the set-down / the lift: this long at each end of a stroke
VERSION = 1


def _median(values):
    v = sorted(values)
    n = len(v)
    if not n:
        return None
    return v[n // 2] if n % 2 else 0.5 * (v[n // 2 - 1] + v[n // 2])


def _share(values, q):
    """The value *q* (0..1) of the way through *values*, sorted."""
    v = sorted(values)
    if not v:
        return None
    return v[min(len(v) - 1, int(q * len(v)))]


class PenMeter:
    def __init__(self, clock=time.perf_counter):
        self._clock = clock
        self.strokes = []           # {'pen': bool, 'sheet': [w, h], 'unit': px a screen px, 'points': [[t, x, y, p, tx, ty]]}
        self._stroke = None
        self._tablet = []           # (t, pressure, x, y, down) of tablet events
        self._waiting = []          # times of the points not on the screen yet
        self._lags = []             # ms from a point to the frame that showed it
        self._frames = []           # times of frames shown while a stroke was drawn
        self.tilt_seen = False

    # ---------------------------------------------------------- fed by the app

    def tablet(self, pressure, x, y, tilt=None, down=None):
        """A tablet event over the canvas (the pen's own, before the app makes points of it)."""
        t = self._clock()
        if tilt is not None and (abs(tilt[0]) > 0.5 or abs(tilt[1]) > 0.5):
            self.tilt_seen = True
        self._tablet.append((t, float(pressure), float(x), float(y), bool(pressure > 0) if down is None else bool(down)))
        if len(self._tablet) > MAX_TABLET:
            del self._tablet[:MAX_TABLET // 4]

    def down(self, x, y, pressure, tilt=None, pen=True, sheet=None, unit=1.0):
        self._stroke = {'pen': bool(pen), 'sheet': list(sheet) if sheet else None, 'unit': float(unit), 'points': []}
        self.move(x, y, pressure, tilt)

    def move(self, x, y, pressure, tilt=None):
        if self._stroke is None:
            return
        t = self._clock()
        tx, ty = (tilt or (0.0, 0.0))[:2]
        self._stroke['points'].append([t, float(x), float(y), float(pressure if pressure is not None else 1.0),
                                       float(tx), float(ty)])
        self._waiting.append(t)

    def up(self):
        s, self._stroke = self._stroke, None
        if s is None or not s['points']:
            return
        s['points'].append([self._clock()] + s['points'][-1][1:3] + [0.0] + s['points'][-1][4:])   # (the lift itself)
        self.strokes.append(s)
        if len(self.strokes) > MAX_STROKES:
            del self.strokes[:len(self.strokes) - MAX_STROKES]

    def frame(self):
        """The canvas has shown a new picture: every point so far is on the screen now."""
        if not self._waiting:
            return
        t = self._clock()
        self._frames.append(t)
        # (a frame's lag: its oldest point - the one that waited longest)
        self._lags.append((t - self._waiting[0]) * 1000.0)
        self._waiting = []
        if len(self._lags) > 20000:
            del self._lags[:5000]
            del self._frames[:5000]

    def clear(self):
        self.__init__(self._clock)

    # ---------------------------------------------------------- what it says

    @staticmethod
    def _wander(points, unit, at_start):
        """How much (screen px) the pen wobbles within SETTLE_MS of the stroke's very end
        (start): the way it goes there less the way it gets - a straight start, however
        fast, wobbles 0. (How FAR it gets in that time was measured first: with a hand that
        starts its strokes moving that was the hand's speed, 45 px, and said nothing.)"""
        if len(points) < 3:
            return None
        pts = points if at_start else points[::-1]
        t0 = pts[0][0]
        way, last = 0.0, pts[0]
        for p in pts[1:]:
            if abs(p[0] - t0) * 1000.0 > SETTLE_MS:
                break
            way += math.hypot(p[1] - last[1], p[2] - last[2])
            last = p
        gets = math.hypot(last[1] - pts[0][1], last[2] - pts[0][2])
        return max(0.0, way - gets) / max(unit, 1e-6)

    def hard_press(self):
        """The pressure 98 of 100 of the pen's points stay under: this hand's hard press
        (None: too few points to say)."""
        ps = [p[3] for s in self.strokes if s['pen'] for p in s['points'][:-1]]
        return _share(ps, 0.98) if len(ps) >= 200 else None

    def report(self):
        """The numbers, as a dict (None where there is nothing to say yet)."""
        pen = [s for s in self.strokes if s['pen'] and len(s['points']) >= 3]
        out = {'strokes': len(self.strokes), 'pen strokes': len(pen)}
        # the tablet's own events, while the pen is down
        gaps = [(b[0] - a[0]) * 1000.0 for a, b in zip(self._tablet, self._tablet[1:]) if a[4] and b[4] and b[0] - a[0] < 0.1]
        med = _median(gaps)
        out['tablet events a second'] = round(1000.0 / med) if med else None
        # ... and the points that reach a stroke
        gaps = []
        for s in pen:
            p = s['points'][:-1]
            gaps += [(b[0] - a[0]) * 1000.0 for a, b in zip(p, p[1:]) if b[0] - a[0] < 0.1]
        med = _median(gaps)
        out['stroke points a second'] = round(1000.0 / med) if med else None
        out['longest gap between points (ms)'] = round(max(gaps), 1) if gaps else None
        # positions: whole px only (the mouse's) or finer (the pen's own)
        xs = [v for s in pen for p in s['points'] for v in (p[1], p[2])]
        if xs:
            fine = sum(1 for v in xs if abs(v - round(v)) > 1e-3) / len(xs)
            out['points finer than a px (%)'] = round(100 * fine)
        # pressure
        ps = [p[3] for s in pen for p in s['points'][:-1]]
        if ps:
            out['pressure'] = {'lowest': round(min(ps), 3), 'highest': round(max(ps), 3),
                               'middle': round(_median(ps), 3), 'levels used': len({round(p, 4) for p in ps})}
            first = [s['points'][0][3] for s in pen]
            last = [s['points'][-2][3] for s in pen]
            hard = self.hard_press()
            out['a hard press of this hand (98 of 100 points below)'] = round(hard, 3) if hard else None
            out['pressure at the first point (middle)'] = round(_median(first), 3)
            out['pressure at the last point (middle)'] = round(_median(last), 3)
        out['lean reported'] = bool(self.tilt_seen) if (pen or self._tablet) else None
        # the ends
        down = [w for w in (self._wander(s['points'][:-1], s['unit'], True) for s in pen) if w is not None]
        up = [w for w in (self._wander(s['points'][:-1], s['unit'], False) for s in pen) if w is not None]
        out['set-down: the pen wobbles in its first %d ms (screen px, middle / most)' % SETTLE_MS] = \
            [round(_median(down), 1), round(max(down), 1)] if down else None
        out['lift: the pen wobbles in its last %d ms (screen px, middle / most)' % SETTLE_MS] = \
            [round(_median(up), 1), round(max(up), 1)] if up else None
        # the app's answer
        if self._lags:
            out['pen to screen (ms)'] = {'middle': round(_median(self._lags), 1), '19 of 20 within': round(_share(self._lags, 0.95), 1),
                                         'worst': round(max(self._lags), 1), 'frames': len(self._lags)}
            gaps = [(b - a) * 1000.0 for a, b in zip(self._frames, self._frames[1:]) if b - a < 0.25]
            med = _median(gaps)
            out['pictures a second while drawing'] = round(1000.0 / med) if med else None
        else:
            out['pen to screen (ms)'] = None
        return out

    def findings(self, rep=None):
        """What in the report is worth a look, in plain words (an empty list: nothing)."""
        r = rep or self.report()
        out = []
        if not r.get('pen strokes'):
            return ["No pen strokes yet - draw a few with the pen (the mouse has no pressure) and look again."]
        tab, pts = r.get('tablet events a second'), r.get('stroke points a second')
        if tab and pts and pts < 0.7 * tab:
            out.append(f"The tablet sends {tab} events a second, but only {pts} points a second reach the stroke: "
                       "the stroke is fed by the mouse's moves, not by every pen event.")
        if r.get('points finer than a px (%)') is not None and r['points finer than a px (%)'] < 5:
            out.append("The stroke's points are whole screen px: the pen's finer position is not used "
                       "(slow strokes come out as small steps).")
        p = r.get('pressure') or {}
        if p and p.get('highest', 1) < 0.85:
            out.append(f"The hardest press seen is {p['highest']:.2f} of 1: the brush never reaches full size / strength. "
                       "\"Fit pressure to my hand\" below makes this hand's hard press the full one.")
        if p and p.get('levels used', 99) < 30 and r['pen strokes'] >= 5:
            out.append(f"Only {p['levels used']} different pressure values in all: coarse steps (a driver or tablet mode issue).")
        if r.get('lean reported') is False:
            out.append("The pen's lean (tilt) is not reported: tips that turn with it follow the stroke's direction instead.")
        lag = r.get('pen to screen (ms)')
        if lag and lag['middle'] > 25:
            out.append(f"Half the pictures are on the screen more than {lag['middle']:.0f} ms after the pen moved: it will feel behind the pen.")
        elif lag and lag['19 of 20 within'] > 50:
            out.append(f"One picture in twenty comes more than {lag['19 of 20 within']:.0f} ms after the pen: hitches.")
        fps = r.get('pictures a second while drawing')
        if fps and fps < 50:
            out.append(f"Only {fps} pictures a second while drawing.")
        gap = r.get('longest gap between points (ms)')
        if gap and gap > 60:
            out.append(f"Once the pen's points stopped for {gap:.0f} ms in the middle of a stroke: the app was busy.")
        return out

    def text(self):
        """The report to read."""
        rep = self.report()
        lines = ["Pen report - the last %d strokes (%d with the pen)" % (rep['strokes'], rep['pen strokes']), ""]
        for key, value in rep.items():
            if key in ('strokes', 'pen strokes'):
                continue
            if isinstance(value, dict):
                value = ", ".join(f"{k} {v}" for k, v in value.items())
            elif isinstance(value, list):
                value = " / ".join(str(v) for v in value)
            elif value is None:
                value = "-"
            elif value is True or value is False:
                value = "yes" if value else "no"
            lines.append(f"{key}: {value}")
        found = self.findings(rep)
        lines += ["", "Worth a look:" if found else "Nothing stands out."] + ["- " + f for f in found]
        return "\n".join(lines)

    # ---------------------------------------------------------- kept as a file

    def save(self, path, note=""):
        """The strokes as JSON: times in ms from each stroke's first point."""
        strokes = []
        for s in self.strokes:
            t0 = s['points'][0][0]
            strokes.append({'pen': s['pen'], 'sheet': s['sheet'], 'unit': s['unit'],
                            'points': [[round((p[0] - t0) * 1000.0, 2), round(p[1], 3), round(p[2], 3), round(p[3], 4),
                                        round(p[4], 1), round(p[5], 1)] for p in s['points']]})
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({'ova pen recording': VERSION, 'note': note, 'report': self.report(), 'strokes': strokes}, f)
        return len(strokes)


def load(path):
    """The strokes of a file save() made: [{'pen', 'sheet', 'unit', 'points': [[ms, x, y, pressure, tx, ty]]}]."""
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    if not isinstance(data, dict) or 'ova pen recording' not in data:
        raise ValueError("not a pen recording")
    return data.get('strokes') or []
