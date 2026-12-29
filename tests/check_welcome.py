"""The welcome card: up at the first start, not at the second; four big pictures to click;
"Paint" gives a canvas, the brush and its presets, "Study" the study session's card.

    .venv/Scripts/python.exe tests/check_welcome.py        "check": PASS / FAIL
"""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ['OVA_NO_WELCOME'] = '0'          # (this check is about the card)
os.environ['NO_CANVAS'] = '1'               # ... and starts as a new user does: nothing open
import isolated            # noqa: E402


def body(v, pump, r, home):
    from PySide6.QtWidgets import QApplication
    from random_image_viewer.widgets.brush_window import BrushWindow
    pump(1.2)
    card = v.__dict__.get('_welcome_card')
    ok = {}
    ok['the card is up at the first start'] = card is not None and card.isVisible()
    if card is None:
        r.update(ok); r['check'] = 'FAIL: no card'
        return
    ok['it covers the window'] = card.geometry() == v.rect()
    from random_image_viewer import about
    from PySide6.QtWidgets import QLabel
    words = sum(len(w.text().split()) for w in card.findChildren(QLabel)) + sum(
        len(b.text().split()) for b in card.buttons.values())
    r['words on the card'] = words
    ok['four big pictures, few words'] = (
        list(card.buttons) == ['view', 'practice', 'paint', 'study'] and words <= 16
        and all(b.iconSize().width() >= 64 and not b.icon().isNull() for b in card.buttons.values())
        and any(w.text() == about.TAGLINE for w in card.findChildren(QLabel)))
    v.grab().save(os.path.join(home, 'welcome.png'))
    r['picture'] = os.path.join(home, 'welcome.png')
    # Esc puts it away, and it is not shown again by itself
    card.put_away(); pump(0.3)
    ok['put away'] = not card.isVisible() and v._settings.value("welcome_seen", False, type=bool)
    v._maybe_welcome(); pump(0.3)
    ok['not again by itself'] = not card.isVisible()
    # asked for: there; "Paint" starts painting
    v.show_welcome(); pump(0.3)
    ok['there when asked for'] = card.isVisible()
    card.buttons['paint'].click(); pump(2.0)
    wins = [w for w in QApplication.topLevelWidgets() if isinstance(w, BrushWindow) and w.isVisible()]
    ok['Paint: a canvas, the brush tool, the Brush window with presets'] = (
        not card.isVisible() and bool(v.current_image) and v.free_draw_mode
        and bool(wins) and wins[0]._presets.count() >= 12)
    v.show_welcome(); pump(0.3)
    card.buttons['study'].click(); pump(0.6)
    setup = v.__dict__.get('_study_setup')
    ok['Study: the session card'] = not card.isVisible() and setup is not None and setup.isVisible()
    r.update(ok)
    bad = [k for k, val in ok.items() if not val]
    r['check'] = ('FAIL: ' + '; '.join(bad)) if bad else 'PASS'


shutil.rmtree(os.path.join(HERE, 'iso_welcome'), ignore_errors=True)
isolated.run('welcome', body)
