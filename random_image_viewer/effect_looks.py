"""The effect library's looks: named sets of the view's effect settings.

A look is {'name': ..., 'fx': {...}} where 'fx' holds only what differs from
DEFAULTS (every effect off, every slider where a reset puts it). The keys are
the main window's own attribute names, so a look is applied by setting them
(see viewer/effect_library.py). Three keys are not plain attributes:

    'toon'   the Color Rules as a project keeps them (_toon_state)
    'lut'    a LUT's name as the LUT list shows it, 'lut_strength' with it

BUILT_IN are grouped for the panel; the user's own are kept in a JSON file
beside the app's other data (looks_file).
"""
import json
import os

_FLAT = {"master": 0, "r": 0, "g": 0, "b": 0}
_FULL = {"master": 255, "r": 255, "g": 255, "b": 255}

DEFAULTS = {
    'grayscale_value': 0, 'contrast_value': 50, 'gamma_value': 0,
    'value_filter_enabled': False, 'value_levels': 4, 'value_filter_opacity': 100,
    'color_groups_enabled': False, 'color_groups_count': 8, 'color_groups_field': 0,
    'color_groups_opacity': 100,
    'object_groups_enabled': False, 'object_groups_detail': 45, 'object_groups_min_size': 12,
    'object_groups_mode': 'local', 'object_groups_opacity': 100, 'object_groups_colors': 0,
    'edge_detection_enabled': False, 'edge_mode': 'white_on_black', 'edge_sensitivity': 50,
    'edge_opacity': 100,
    'form_lines_enabled': False, 'form_lines_mode': 'contour', 'form_lines_density': 50,
    'form_lines_smooth': 45, 'form_lines_opacity': 100, 'form_lines_over_image': False,
    'curves_enabled': False, 'curves_opacity': 100,
    'curves_black': _FLAT, 'curves_white': _FULL, 'curves_gamma': _FLAT,
    'iris_enabled': False, 'iris_shift': 60, 'iris_spread': 35, 'iris_flow': 25,
    'iris_vivid': 15, 'iris_opacity': 100,
    'grain_enabled': False, 'grain_amount': 30, 'grain_size': 1, 'grain_colour': 0,
    'grain_kind': 'film',
}
#: Each effect's switch and the start of its settings' names: the settings
#: of an effect that is off are no part of a look.
SWITCHES = (('value_filter_enabled', ('value_levels', 'value_filter_')),
            ('color_groups_enabled', ('color_groups_',)),
            ('object_groups_enabled', ('object_groups_',)),
            ('edge_detection_enabled', ('edge_',)),
            ('form_lines_enabled', ('form_lines_',)),
            ('curves_enabled', ('curves_',)),
            ('iris_enabled', ('iris_',)),
            ('grain_enabled', ('grain_',)))
CURVE_KEYS = ('curves_black', 'curves_white', 'curves_gamma')
SPECIAL_KEYS = ('toon', 'lut', 'lut_strength')


def _curve(**channels):
    return dict(_FLAT, **channels)


def _toon(**over):
    state = {'enabled': True, 'harmony': 'free', 'numbers': False, 'lines': False, 'picked': {}}
    state.update(over)
    return state


# (group, [(name, fx)])
BUILT_IN = (
    ("Tone", [
        ("Black and white", {'grayscale_value': 100}),
        ("Strong black and white", {'grayscale_value': 100, 'contrast_value': 105}),
        ("More contrast", {'contrast_value': 90}),
        ("Soft", {'contrast_value': 25}),
        ("Faded", {'curves_enabled': True, 'curves_black': _curve(master=0),
                   'curves_gamma': _curve(master=30), 'contrast_value': 30}),
        ("Warm", {'curves_enabled': True, 'curves_gamma': _curve(r=16, b=-18)}),
        ("Cool", {'curves_enabled': True, 'curves_gamma': _curve(r=-16, b=18)}),
        ("Old photo", {'grayscale_value': 100, 'contrast_value': 65, 'curves_enabled': True,
                       'curves_gamma': _curve(r=22, b=-30), 'grain_enabled': True,
                       'grain_amount': 24, 'grain_size': 2}),
        ("Film grain", {'grain_enabled': True, 'grain_amount': 28, 'grain_size': 2,
                        'contrast_value': 62}),
    ]),
    ("Study", [
        ("Light and shadow", {'value_filter_enabled': True, 'value_levels': 2}),
        ("3 values", {'value_filter_enabled': True, 'value_levels': 3}),
        ("5 values", {'value_filter_enabled': True, 'value_levels': 5}),
        ("5 colours", {'color_groups_enabled': True, 'color_groups_count': 5,
                       'color_groups_field': 4}),
        ("12 colours", {'color_groups_enabled': True, 'color_groups_count': 12,
                        'color_groups_field': 2}),
        ("Shapes", {'object_groups_enabled': True}),
        ("Shapes with outlines", {'object_groups_enabled': True,
                                  'object_groups_mode': 'local_edges'}),
    ]),
    ("Lines", [
        ("Line drawing", {'edge_detection_enabled': True, 'edge_mode': 'black_on_white'}),
        ("Chalk on black", {'edge_detection_enabled': True, 'edge_mode': 'white_on_black',
                            'edge_sensitivity': 65}),
        ("Lines over the picture", {'edge_detection_enabled': True, 'edge_mode': 'overlay'}),
        ("Contours", {'form_lines_enabled': True, 'form_lines_mode': 'contour'}),
        ("Hatching", {'form_lines_enabled': True, 'form_lines_mode': 'hatch',
                      'form_lines_density': 65}),
        ("Wrapping lines", {'form_lines_enabled': True, 'form_lines_mode': 'wrap'}),
    ]),
    ("Stylised", [
        ("Poster", {'color_groups_enabled': True, 'color_groups_count': 6,
                    'color_groups_field': 5, 'contrast_value': 75}),
        ("Comic", {'color_groups_enabled': True, 'color_groups_count': 8,
                   'color_groups_field': 3, 'edge_detection_enabled': True,
                   'edge_mode': 'overlay', 'edge_sensitivity': 40}),
        ("Toon", {'toon': _toon(bands=4, flat=60)}),
        ("Toon, opposites", {'toon': _toon(harmony='compl', bands=4, flat=60, variant=3)}),
        ("Toon, three colours", {'toon': _toon(harmony='triad', flat=55, variant=7)}),
        ("Iridescent", {'iris_enabled': True}),
        ("Iridescent, vivid", {'iris_enabled': True, 'iris_shift': 120, 'iris_vivid': 45}),
    ]),
)


def full(fx):
    """*fx* (the differences) as a whole state: DEFAULTS with it laid over.
    Unknown keys are dropped, curve dictionaries are completed."""
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULTS.items()}
    for k, v in (fx or {}).items():
        if k in CURVE_KEYS and isinstance(v, dict):
            out[k].update({c: int(n) for c, n in v.items() if c in out[k]})
        elif k in DEFAULTS and not isinstance(DEFAULTS[k], dict):
            out[k] = type(DEFAULTS[k])(v)
        elif k in SPECIAL_KEYS:
            out[k] = v
    return out


def differences(state):
    """What of the whole *state* is not the default: a look's 'fx'."""
    out = {}
    for k, v in state.items():
        if k in SPECIAL_KEYS:
            if v not in (None, '', {}):
                out[k] = v
        elif k in DEFAULTS and v != DEFAULTS[k]:
            out[k] = dict(v) if isinstance(v, dict) else v
    if 'lut' not in out:
        out.pop('lut_strength', None)
    for switch, starts in SWITCHES:
        if not state.get(switch):
            for k in [k for k in out if k.startswith(starts)]:
                del out[k]
    return out


# ── the user's own ───────────────────────────────────────────────

def looks_file():
    over = os.environ.get('OVA_FX_LOOKS_FILE')
    if over:
        return over
    from PySide6.QtCore import QStandardPaths
    base = QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation) \
        or os.path.join(os.path.expanduser('~'), '.ova_viewer')
    return os.path.join(base, 'effect_looks.json')


def load_own():
    """The user's looks, [{'name', 'fx'}], oldest first. A missing or broken
    file is no looks."""
    try:
        with open(looks_file(), encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    out = []
    for item in data if isinstance(data, list) else []:
        if isinstance(item, dict) and isinstance(item.get('name'), str) \
                and isinstance(item.get('fx'), dict):
            out.append({'name': item['name'], 'fx': item['fx']})
    return out


def save_own(looks):
    path = looks_file()
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    part = path + '.part'
    with open(part, 'w', encoding='utf-8') as f:
        json.dump(looks, f, indent=1, ensure_ascii=False)
    os.replace(part, path)
