"""🖌 Brush presets: a brush as one thing with a name - its tip, mode, size, opacity and every
setting - picked with one click, kept as a file (.ovabrush) and passed on.

A preset is a dict:

    {'ova brush': 1, 'name': ..., 'note': ..., 'tip': a built-in tip (':hairs') or a PNG's path,
     'mode': 'paint', 'size': px, 'opacity': 0..255,
     'settings': only what differs from brushes.DEFAULT_SETTINGS}

Its file is that as JSON; a tip that is a PNG file travels inside it ('tip_png': base64,
'tip_name'), and is written out beside the presets when the file is read on another machine.

No Qt here: the window that shows them is widgets/brush_window.py, the app's side
viewer/brush_presets_ui.py.
"""
import base64
import hashlib
import json
import os
import re

from random_image_viewer.drawing import brushes

VERSION = 1
EXT = '.ovabrush'
# what is the panel's or the app's, not the brush's
_NOT_A_SETTING = ('panel_open', 'texture', 'mode')


def user_folder():
    return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "OvaViewer", "brush_presets")


def _is_setting(key):
    if key in _NOT_A_SETTING:
        return False
    # (each mode's own tip, size and mix, as the app remembers them: not this brush's)
    if key.startswith(('texture_', 'size_', 'mix_')) and key not in brushes.DEFAULT_SETTINGS:
        return False
    return True


def capture(settings, size, opacity, name, note=''):
    """The brush in hand as a preset."""
    own = {}
    for key, value in settings.items():
        if _is_setting(key) and brushes.DEFAULT_SETTINGS.get(key, None) != value:
            own[key] = value
    return {'ova brush': VERSION, 'name': str(name).strip() or 'Brush', 'note': str(note or ''),
            'tip': settings.get('texture', '') or '', 'mode': settings.get('mode', 'paint'),
            'size': int(size), 'opacity': max(0, min(255, int(opacity))), 'settings': own}


def settings_of(preset, keep=None):
    """The app's brush settings with *preset* in hand: the defaults, what the app keeps of its
    own (*keep*: the panel's state, each mode's tip and size), the preset's own."""
    out = dict(brushes.DEFAULT_SETTINGS)
    out.update(keep or {})
    mode = preset.get('mode', 'paint')
    out['mode'] = mode
    out['mix'] = brushes.MODE_MIX.get(mode, 50)
    for key, value in (preset.get('settings') or {}).items():
        if _is_setting(key):
            out[key] = value
    return out


def _file_name(name):
    return (re.sub(r'[^A-Za-z0-9 _.-]+', '', name).strip() or 'brush')[:60]


def save(preset, folder, file_name=None):
    """*preset* as a file in *folder* (its path). A PNG tip goes inside."""
    os.makedirs(folder, exist_ok=True)
    data = dict(preset)
    tip = data.get('tip') or ''
    data.pop('path', None)
    data.pop('built_in', None)
    if tip and not tip.startswith(':') and os.path.isfile(tip):
        with open(tip, 'rb') as f:
            data['tip_png'] = base64.b64encode(f.read()).decode('ascii')
        data['tip_name'] = os.path.basename(tip)
    path = os.path.join(folder, (file_name or _file_name(data['name'])) + EXT)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=1)
    return path


def load(path, tips_folder=None):
    """The preset in the file at *path* ('path': where it came from). A tip that travelled
    inside it is written to *tips_folder* (beside the presets) and the preset names it there;
    a PNG tip that is neither inside nor on this machine: ValueError."""
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    if not isinstance(data, dict) or 'ova brush' not in data or not isinstance(data.get('settings', {}), dict):
        raise ValueError("not a brush preset")
    preset = {'ova brush': VERSION, 'name': str(data.get('name') or os.path.basename(path)[:-len(EXT)]),
              'note': str(data.get('note') or ''), 'tip': str(data.get('tip') or ''),
              'mode': str(data.get('mode') or 'paint'), 'size': max(1, int(data.get('size') or 20)),
              'opacity': max(0, min(255, int(data.get('opacity', 255)))), 'settings': dict(data.get('settings') or {}),
              'path': path}
    tip = preset['tip']
    if tip and not tip.startswith(':'):
        png = data.get('tip_png')
        if png:
            raw = base64.b64decode(png)
            folder = tips_folder or os.path.join(os.path.dirname(path), 'tips')
            os.makedirs(folder, exist_ok=True)
            name = os.path.splitext(os.path.basename(str(data.get('tip_name') or 'tip.png')))[0]
            out = os.path.join(folder, f"{_file_name(name)}-{hashlib.sha1(raw).hexdigest()[:8]}.png")
            if not os.path.exists(out):
                with open(out, 'wb') as f:
                    f.write(raw)
            preset['tip'] = out
        elif not os.path.isfile(tip):
            raise ValueError(f"its tip is a picture that is not in the file and not on this computer: {tip}")
    return preset


def list_user(folder=None):
    """The presets kept in *folder* (the user's), by name. Unreadable files are left out."""
    folder = folder or user_folder()
    out = []
    try:
        names = sorted(n for n in os.listdir(folder) if n.lower().endswith(EXT))
    except OSError:
        return out
    for n in names:
        try:
            out.append(load(os.path.join(folder, n), os.path.join(folder, 'tips')))
        except (OSError, ValueError, TypeError) as e:
            print(f"brush preset {n} left out: {e!r}")
    return sorted(out, key=lambda p: p['name'].lower())


def _starter(name, tip, size, opacity=255, mode='paint', note='', **settings):
    return {'ova brush': VERSION, 'name': name, 'note': note, 'tip': tip, 'mode': mode, 'size': size,
            'opacity': opacity, 'settings': settings, 'built_in': True}


_THICK = "Thick paint: needs a layer with Impasto on (Layers > Thick oil)"
# the brushes the app comes with: a place to start from, by what one wants to do
STARTERS = [
    _starter("Pencil", brushes.PENCIL, 6, note="Sketching: a graphite line, darker when pressed"),
    _starter("Ink liner", brushes.INK, 5, note="A crisp, opaque line"),
    _starter("Charcoal", brushes.CHARCOAL, 34, note="A stick catching on the paper's grain"),
    _starter("Soft airbrush", brushes.SOFT, 90, 110, note="Soft shading: builds up slowly", soft_softness=85),
    _starter("Flat block-in", brushes.FLAT, 70, note="Square-ended and opaque: big shapes first"),
    _starter("Oil", brushes.OIL, 46, note="A dense, soft oil brush"),
    _starter("Oil, loaded", brushes.OIL, 60, note=_THICK, body=200, heap=120, comb=50),
    _starter("Bristle impasto", brushes.HAIRS, 90, note=_THICK, body=250, move=60, heap=200, comb=70),
    _starter("Palette knife", brushes.KNIFE, 90, mode='knife', note=_THICK + ". A blade: lays and scrapes"),
    _starter("Dry bristle", brushes.BRISTLES, 50, note="A row of hairs: streaky, runs dry"),
    _starter("Watercolour wash", brushes.WATER, 90, 150, note="A wet wash with darker edges"),
    _starter("Blender", brushes.SOFT, 60, mode='blend', note="Blends the paint it passes; lays none"),
    # thin, dry paint: translucent, the surface showing through - all from the app's own
    # tips (nothing picked up from the paint under it: it has dried)
    _starter("Dry oil", brushes.OIL, 60, 165, note="Thin, dry oil dragged over the canvas: broken, translucent",
             oil_dry=70, oil_wet=0, oil_streaks=55, oil_load=75, body=30, heap=0, comb=20),
    _starter("Loaded dry oil", brushes.OIL, 80, 240,
             note="Several colours on one brush, dragged dry: a core of your colour with a deeper and a lighter one at "
                  "its edges (or your own: Colours on the brush), broken where the brush runs out",
             oil_dry=38, oil_wet=20, oil_streaks=70, oil_load=70, body=110, heap=30, comb=45,
             multi_on=True, multi_layout='core', multi_share=45, multi_soft=30, multi_vary=40,
             jitter_per_stamp=False, hue_jitter=2, sat_jitter=6, val_jitter=8),
    _starter("Dry acrylic", brushes.FLAT, 60, 185, note="A flat brush of fast-drying acrylic: crisp-sided, scumbled",
             flat_dry=65, flat_streaks=45, flat_wet=0, body=30, heap=0, comb=20),
    _starter("Oil sketch", brushes.OIL, 42, 120, note="Paint thinned to a stain for laying a picture in: thin, streaky, runs out",
             oil_dry=35, oil_wet=10, oil_streaks=65, oil_load=55, oil_flat=45, body=15, heap=0, comb=10),
    _starter("Dry watercolour", brushes.WATER, 70, 200, note="Dry brush on rough paper: hair streaks and white specks of paper, thinner as the brush runs out",
             water_wet=5, water_edge=20, water_grain=70, water_bleed=15, water_paper=85, water_body=10,
             water_dry=90),
]
