"""The brush definitions both apps read, generated from the desktop's code.

    .venv/Scripts/python tools/gen_brush_defs.py          # writes shared/brushes.json and the Android copy
    .venv/Scripts/python tools/gen_brush_defs.py --check  # exit 1 when either file is out of date

shared/brushes.json holds, for every brush setting the desktop knows
(drawing/brushes.DEFAULT_SETTINGS): its default, and where the Brush panel
has a slider for it (widgets/brush_window.BrushWindow._SLIDERS) its label,
range, unit and help; the built-in tips in the panel's order with the
settings each one shows; the brush modes; the layer blend modes. The Android
app reads its copy (app/src/main/assets/brushes.json) through BrushDefs.kt,
so a default tuned here is the phone's default too, and a new tip or
setting shows up there as a known name rather than a surprise.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
OUT = os.path.join(ROOT, 'shared', 'brushes.json')
ANDROID = os.path.join(ROOT, 'android', 'app', 'src', 'main', 'assets', 'brushes.json')

# the Brush panel's tip order (RandomImageViewer._brush_window_textures), the
# engine each is laid by, and the setting prefixes its panel shows
TIPS = [
    ('SOFT', 'Soft', 'soft', ('soft_',)),
    ('HAIRS', 'Hair brush', 'bristle', ('hair_',)),
    ('OIL', 'Oil paint', 'bristle', ('oil_',)),
    ('FLAT', 'Flat brush', 'bristle', ('flat_',)),
    ('WATER', 'Watercolor', 'water', ('water_',)),
    ('CHARCOAL', 'Charcoal', 'dry', ('charcoal_',)),
    ('PENCIL', 'Pencil', 'dry', ('pencil_',)),
    ('INK', 'Ink', 'dry', ('ink_',)),
    ('KNIFE', 'Palette knife', 'stamp', ()),
    ('BRISTLES', 'Bristles', 'stamp', ()),
    ('RAKE', 'Rake', 'stamp', ('rake_',)),
    ('DUST', 'Dust', 'stamp', ()),
    ('SPRAY', 'Spray', 'spray', ('spray_',)),
]
# settings every tip shares (the rest are a tip's or a mode's own, by prefix)
COMMON = ('spacing', 'scatter', 'size_jitter', 'smoothing', 'pressure_curve', 'flat',
          'hue_jitter', 'sat_jitter', 'val_jitter', 'jitter_per_stamp', 'mode', 'brush_blend',
          'sample', 'mix', 'pigment')


def build():
    from random_image_viewer.drawing import brushes
    from random_image_viewer.drawing.layers import BLEND_MODES
    from random_image_viewer.widgets.brush_window import BrushWindow
    sliders = {key: {'label': label, 'min': lo, 'max': hi, 'unit': unit, 'help': ' '.join(tip.split())}
               for key, label, (lo, hi), unit, tip in BrushWindow._SLIDERS}
    settings = {}
    for key, default in brushes.DEFAULT_SETTINGS.items():
        entry = {'default': default}
        entry.update(sliders.get(key, {}))
        settings[key] = entry
    tips = []
    for const, name, engine, prefixes in TIPS:
        path = getattr(brushes, const)
        own = sorted(k for k in settings if k.startswith(prefixes)) if prefixes else []
        tips.append({'id': path, 'name': name, 'engine': engine, 'settings': own})
    return {
        'version': 1,
        'generated_by': 'tools/gen_brush_defs.py (do not edit by hand)',
        'tips': tips,
        'common_settings': [k for k in COMMON if k in settings],
        'modes': list(brushes.MODES),
        'blend_modes': list(BLEND_MODES),
        'size_max_px': 1000,
        'hair_size_cap_px': brushes.HAIR_SIZE_CAP,
        'settings': settings,
    }


def main():
    text = json.dumps(build(), indent=1, ensure_ascii=False, sort_keys=False) + "\n"
    if '--check' in sys.argv:
        stale = [p for p in (OUT, ANDROID)
                 if not os.path.exists(p) or open(p, encoding='utf-8').read() != text]
        if stale:
            print("brush definitions out of date: " + ", ".join(os.path.relpath(p, ROOT) for p in stale)
                  + " - run tools/gen_brush_defs.py")
            return 1
        print("brush definitions up to date")
        return 0
    for p in (OUT, ANDROID):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
        print("wrote", os.path.relpath(p, ROOT))
    return 0


if __name__ == '__main__':
    sys.exit(main())
