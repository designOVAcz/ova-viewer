"""Every check, with one command and one answer.

    .venv/Scripts/python.exe tests/run_all.py           the quick set (~4 min): run it after any change
    .venv/Scripts/python.exe tests/run_all.py paint     the paint guards only (~2 min): after a change to
                                                        painting, layers or undo / redo
    .venv/Scripts/python.exe tests/run_all.py full      ... and the slow ones (speed, the live stroke's
                                                        place in every mode: ~22 min more)
    .venv/Scripts/python.exe tests/run_all.py units     only the checks that need no window (a second)
    .venv/Scripts/python.exe tests/run_all.py refs wet  only those whose name has one of these words
    .venv/Scripts/python.exe tests/run_all.py -j1       one check at a time, as it was (~11 min)

Exit code 0: all passed. Each check runs as its own program (its own copy of the app, its own
settings); what it printed is kept in tests/last_run/<name>.txt for a failure to be read.

A check that starts the app opens its window on the screen for as long as it runs. Leave the
speed check (bench_paint) to run alone: anything else using the graphics card slows it.

Four checks run at a time (-jN: N of them): each is its own program with its own settings and
folders, and starting the app is ~10 s of every one. Those that measure time (ALONE) run one
by one, before the others, with nothing beside them. A check that fails beside others is run
once more alone: only a failure there counts (the first output is kept as <name>.first.txt).
"""
import os
import subprocess
import sys
import threading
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
    ('fold_zoom',         ['check_fold_zoom.py'],           "the colour panel folds to its title; Ctrl + right-drag zooms", False),
    ('mask',              ['check_mask.py'],                "the mask tool: picks by colour, value and depth make one mask", False),
    ('erase_gpu',         ['check_erase_gpu.py'],           "the eraser shown by the graphics card alone: no CPU frame, no slow pen event", False),
    ('settle_gpu',        ['check_settle_gpu.py'],          "zoom and pan of thick paint on the GPU canvas: nothing lit on the CPU", False),
    ('save_bg',           ['check_save_bg.py'],             "Save project written in the background: the app goes on answering", False),
    ('height_card',       ['check_height_card.py'],         "thick paint: memory takes a stroke's thickness from the card, none laid on the CPU", False),
    ('multi_brush',       ['check_multi_brush.py'],         "colours on the brush: one stroke lays several colours side by side, on the card", False),
    ('harmony',           ['check_harmony.py'],            "the palette's colour harmonies: the sets, the one chosen as a row", False),
    ('deep',              ['check_deep.py'],                "16 bits a channel: the layers, the card, a project, a PNG", False),
    ('bench_paint',       ['bench_paint.py', 'check'],       "painting is as fast as it was", True),
    ('live_place',        ['check_live_place.py'],           "the stroke being drawn lies where it ends up", True),
]


# these measure time (the study session's clock too), or need the pointer to themselves (the
# eyedropper's swatch under it): never beside another check
ALONE = {'audit_paint', 'erase_gpu', 'settle_gpu', 'save_bg', 'bench_paint', 'live_place', 'reference',
         'study'}
# the long ones start first, so the last worker is not left with one of them
LONG = ('layer_store', 'effect_library', 'deep', 'stroke_refs', 'height_card')
# the paint guards: after any change to painting, layers or undo / redo
PAINT = ('units', 'stroke_refs', 'layer_store', 'under_brush', 'wet_paint', 'audit_paint', 'height_card',
         'erase_gpu', 'multi_brush')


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


def run_one(check, keep, suffix=''):
    """(passed, what it said, seconds) - its output kept in tests/last_run/<name><suffix>.txt."""
    name, args, _what, _slow = check
    t0 = time.perf_counter()
    try:
        done = subprocess.run([PY] + [os.path.join(HERE, args[0])] + args[1:], cwd=os.path.dirname(HERE),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=1800)
        out, code = done.stdout.decode('utf-8', 'replace'), done.returncode
    except subprocess.TimeoutExpired as e:
        out, code = (e.stdout or b'').decode('utf-8', 'replace') + '\n(stopped after 30 minutes)', 1
    with open(os.path.join(keep, name + suffix + '.txt'), 'w', encoding='utf-8') as f:
        f.write(out)
    ok, said = verdict(name, out, code)
    return ok, said, time.perf_counter() - t0


def main(argv):
    args = argv[1:]
    jobs = 4
    for a in list(args):
        if a.startswith('-j'):
            jobs = max(1, int(a[2:] or 1))
            args.remove(a)
    full = 'full' in args
    paint = 'paint' in args
    words = [a for a in args if a not in ('full', 'paint')]
    if paint:
        chosen = [c for c in CHECKS if c[0] in PAINT]
    else:
        chosen = [c for c in CHECKS if (any(w in c[0] for w in words) if words else (full or not c[3]))]
    if not chosen:
        print("no check has a name with:", ' '.join(words))
        return 2
    keep = os.path.join(HERE, 'last_run')
    os.makedirs(keep, exist_ok=True)
    failed = []
    said_lock = threading.Lock()
    t_all = time.perf_counter()

    def report(check, ok, said, took, note=''):
        with said_lock:
            print(f"  {'ok  ' if ok else 'FAIL'}  {check[0]:<15} {said}{note}   ({took:.0f} s)", flush=True)

    alone = [c for c in chosen if c[0] in ALONE or jobs == 1 or c[0] == 'units']
    beside = [c for c in chosen if c not in alone]
    for check in alone:
        ok, said, took = run_one(check, keep)
        report(check, ok, said, took)
        if not ok:
            failed.append(check[0])
    again = []
    queue = sorted(beside, key=lambda c: LONG.index(c[0]) if c[0] in LONG else len(LONG))

    def worker():
        while True:
            with said_lock:
                if not queue:
                    return
                check = queue.pop(0)
            ok, said, took = run_one(check, keep)
            if ok:
                report(check, ok, said, took)
            else:
                with said_lock:
                    again.append((check, said))

    threads = [threading.Thread(target=worker) for _ in range(min(jobs, len(beside)))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for check, first in again:
        # (beside others it failed: once more alone - the first output kept beside the second)
        name = check[0]
        try:
            os.replace(os.path.join(keep, name + '.txt'), os.path.join(keep, name + '.first.txt'))
        except OSError:
            pass
        ok, said, took = run_one(check, keep)
        report(check, ok, said, took, note='   (alone; beside others: ' + first[:60] + ')')
        if not ok:
            failed.append(name)
    took = time.perf_counter() - t_all
    if failed:
        print(f"\nFAILED: {', '.join(failed)}  ({took:.0f} s) - what each printed: tests/last_run/<name>.txt")
        return 1
    print(f"\nall {len(chosen)} passed ({took:.0f} s)" + ("" if full or words or paint else "  - the slow ones: run_all.py full"))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
