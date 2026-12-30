"""Every check, with one command and one answer.

    .venv/Scripts/python.exe tests/run_all.py           the quick set (~5 min): run it after any change
    .venv/Scripts/python.exe tests/run_all.py full      ... and the slow ones (speed, the live stroke's
                                                        place in every mode: ~22 min more)
    .venv/Scripts/python.exe tests/run_all.py units     only the checks that need no window (a second)
    .venv/Scripts/python.exe tests/run_all.py refs wet  only those whose name has one of these words

Exit code 0: all passed. Each check runs as its own program (its own copy of the app, its own
settings); what it printed is kept in tests/last_run/<name>.txt for a failure to be read.

A check that starts the app opens its window on the screen for as long as it runs. Leave the
speed check (bench_paint) to run alone: anything else using the graphics card slows it.
"""
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable

# name, the program's arguments, what it guards, slow
CHECKS = [
    ('units',             ['test_units.py'],                "stamps and paint amounts: the faults found before, no window", False),
    ('stroke_refs',       ['check_stroke_refs.py'],         "every brush's stroke against its kept picture", False),
    ('layer_store',       ['check_layer_store.py', 'check'], "layers, undo and redo keep what they should", False),
    ('under_brush',       ['check_under_brush.py', 'check'], "what a brush reads under itself", False),
    ('wet_paint',         ['check_wet_paint.py', 'check'],   "wet paint: mixing, drying", False),
    ('audit_paint',       ['audit_paint.py', 'check'],       "no painting step on the CPU", False),
    ('pen_replay',        ['check_pen_replay.py'],          "a real pen's recorded strokes drawn again (tests/pens)", False),
    ('brush_presets',     ['check_brush_presets.py'],       "presets: taken in hand, kept, passed on; the pen report", False),
    ('welcome',           ['check_welcome.py'],             "the first start's card and its ways in", False),
    ('study',             ['check_study.py'],               "a study session kept and put on a sheet; Look | Paint", False),
    ('interop',           ['check_interop.py'],             "colour profiles, a sketch of a chosen size, a PSD with layers", False),
    ('panels',            ['check_panels.py'],              "the Layers panel folds, its parts fold, one title colour", False),
    ('passes',            ['check_passes.py'],              "passes of the picture onto a layer; the depth model is asked for", False),
    ('effect_library',    ['check_effect_library.py'],      "the effect library: previews, a look applied, saved, deleted", False),
    ('reference',         ['check_reference.py'],           "the Reference panel, its eyedropper and palette; a Studio canvas going on by itself as a sketch", False),
    ('harmony',           ['check_harmony.py'],             "the palette's colour harmonies: the sets, the one chosen as a row", False),
    ('deep',              ['check_deep.py'],                "16 bits a channel: the layers, the card, a project, a PNG", False),
    ('bench_paint',       ['bench_paint.py', 'check'],       "painting is as fast as it was", True),
    ('live_place',        ['check_live_place.py'],           "the stroke being drawn lies where it ends up", True),
]


def verdict(name, out, code):
    """(passed, a line about it) from what a check printed."""
    if name == 'units':
        last = [ln for ln in out.splitlines() if ' passed in ' in ln]
        return code == 0, (last[-1].strip() if last else 'no result')
    line = [ln for ln in out.splitlines() if ln.startswith('RESULT ')]
    if not line:
        return False, 'no result (it stopped before the end: see the kept output)'
    text = line[-1]
    at = text.find('"check": "')
    if at < 0:
        err = text.find('"error": "')
        return False, ('error: ' + text[err + 10:err + 200]) if err >= 0 else 'no "check" in the result'
    said = text[at + 10:text.find('"', at + 10)]
    return said.startswith('PASS'), said[:160]


def main(argv):
    words = [a for a in argv[1:] if a != 'full']
    full = 'full' in argv[1:]
    chosen = [c for c in CHECKS if (any(w in c[0] for w in words) if words else (full or not c[3]))]
    if not chosen:
        print("no check has a name with:", ' '.join(words))
        return 2
    keep = os.path.join(HERE, 'last_run')
    os.makedirs(keep, exist_ok=True)
    failed = []
    t_all = time.perf_counter()
    for name, args, what, _slow in chosen:
        print(f"{name:<12} {what} ...", flush=True)
        t0 = time.perf_counter()
        try:
            done = subprocess.run([PY] + [os.path.join(HERE, args[0])] + args[1:], cwd=os.path.dirname(HERE),
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=1800)
            out, code = done.stdout.decode('utf-8', 'replace'), done.returncode
        except subprocess.TimeoutExpired as e:
            out, code = (e.stdout or b'').decode('utf-8', 'replace') + '\n(stopped after 30 minutes)', 1
        with open(os.path.join(keep, name + '.txt'), 'w', encoding='utf-8') as f:
            f.write(out)
        ok, said = verdict(name, out, code)
        print(f"  {'ok  ' if ok else 'FAIL'}  {said}   ({time.perf_counter() - t0:.0f} s)", flush=True)
        if not ok:
            failed.append(name)
    took = time.perf_counter() - t_all
    if failed:
        print(f"\nFAILED: {', '.join(failed)}  ({took:.0f} s) - what each printed: tests/last_run/<name>.txt")
        return 1
    print(f"\nall {len(chosen)} passed ({took:.0f} s)" + ("" if full or words else "  - the slow ones: run_all.py full"))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
