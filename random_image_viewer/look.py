"""The app's look: one place for its colours, so the panels, the top pill
and the stylesheet agree.

'graphite' is the new look (dark graphite, light grey for what is on);
'glass' is graphite with a light blue accent, thin sliders, chip buttons and
see-through tool windows; 'classic' is the look before them. Chosen once per run
from the "ui_look" setting (status bar right-click > New look), so a session
never mixes the two.
"""

GRAPHITE = 'graphite'
CLASSIC = 'classic'

# Graphite's colours
GROUND = '#17181B'      # behind the picture
PANEL = '#1F2125'       # panels, bars, menus
RAISED = '#2A2D32'      # hover
LINE = '#2C2F35'        # hairlines, slider grooves
LINE_STRONG = '#3A3D44'
TEXT = '#E6E7EA'
TEXT_DIM = '#A4A9B2'
ACCENT = '#F5B83D'
ACCENT_RGB = '245, 184, 61'
# a tool that is on: light grey, not the accent (that shone too much on a panel full of tools)
ACTIVE = '#C5C8CE'
ACTIVE_RGB = '197, 200, 206'

# Glass: the same graphite, a light blue for what is on, see-through tool windows
GLASS = 'glass'
GLASS_ACTIVE = '#6CB8F5'
GLASS_ACTIVE_RGB = '108, 184, 245'

_LOOKS = (GRAPHITE, CLASSIC, GLASS)
_current = None


def _read():
    try:
        from PySide6 import QtCore
        value = str(QtCore.QSettings("OvaViewer", "RandomImageViewer").value("ui_look", GRAPHITE))
        return value if value in _LOOKS else GRAPHITE
    except Exception:
        return GRAPHITE


def current():
    """'graphite', 'glass' or 'classic' - read once, then fixed for this run."""
    global _current
    if _current is None:
        _current = _read()
    return _current


def is_graphite():
    """The new look, in either of its two colourings (Graphite or Glass)."""
    return current() != CLASSIC


def is_glass():
    return current() == GLASS


def active():
    """The colour of a tool that is on."""
    return GLASS_ACTIVE if is_glass() else ACTIVE


def highlight():
    """The colour of small marks that say "this one": the slideshow's time
    line, the ring round a swatch under the pointer - the icons' colour (the
    old look keeps its yellow)."""
    return active() if is_graphite() else '#ffcc00'


def active_rgb():
    return GLASS_ACTIVE_RGB if is_glass() else ACTIVE_RGB


def saved():
    """The look the next start will use (the setting, not this run's)."""
    return _read()


def save(look):
    from PySide6 import QtCore
    QtCore.QSettings("OvaViewer", "RandomImageViewer").setValue("ui_look", look)


# The tool windows (Brush, Layers, Color, the effect panels ...) each carry
# their own card: a child named "...Bg" with these three values in its style.
# Glass swaps them when the window is first shown, so the fourteen windows
# need not each know about the look. They are translucent top-level windows,
# so the alpha here really shows the picture through.
_CARD = (('#2b2d30', 'rgba(22, 23, 28, 226)'),
         ('1px solid #4a4d50', '1px solid rgba(255, 255, 255, 34)'),
         ('border-radius: 8px', 'border-radius: 16px'))


def _make_filter(app):
    from PySide6.QtCore import QObject, QEvent, Qt
    from PySide6.QtWidgets import QWidget

    class GlassCards(QObject):
        def eventFilter(self, obj, event):
            if (event.type() == QEvent.Show and isinstance(obj, QWidget) and obj.isWindow()
                    and obj.windowType() == Qt.Tool and not obj.property('_glass_done')):
                obj.setProperty('_glass_done', True)
                for card in obj.findChildren(QWidget):
                    if not card.objectName().endswith('Bg'):
                        continue
                    css = card.styleSheet()
                    if _CARD[0][0] not in css:
                        continue
                    for old, new in _CARD:
                        css = css.replace(old, new)
                    # the bare row holders inside would paint the app's ground colour over the glass
                    card.setStyleSheet(css + " .QWidget { background: transparent; }")
            return False
    return GlassCards(app)


def install(app):
    """Call once, after the QApplication exists."""
    if is_glass():
        app._glass_cards = _make_filter(app)
        app.installEventFilter(app._glass_cards)
