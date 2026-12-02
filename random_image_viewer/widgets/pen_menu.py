"""The pen's side button opens right-click menus, as the mouse's right
button does.

A right-click menu opens on a context-menu event, which Windows sends after
a mouse right-click (WM_CONTEXTMENU) - but not for the pen's side button
(Wacom "right click"): the press and release come through, no menu. Seen on
✛ cross grid's menu (density, cross size, colour); ▦ grid, 💾 save, 📸
snapshot and the canvas's own menu the same.

Here, app-wide: a side-button click (pressed and let go without moving the
pen - a drag is a pan) sends that event to the widget under the pen. Should
the system send one as well (another driver, another setting), it is
dropped, so a menu never opens twice.
"""

import time

from PySide6.QtCore import QObject, QEvent, QPoint, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication, QWidget

_MOVE_PX = 6            # moved further between press and release: a drag, not a click
_SYSTEM_GRACE_S = 0.6   # a system menu event this soon after ours: the same click


class PenContextMenu(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._press = None          # (global pos, time) of the side button's press
        self._system_seen = False   # the system sent a menu event for this click itself
        self._posted_at = 0.0

    def eventFilter(self, obj, event):
        t = event.type()
        if t == QEvent.TabletPress:
            # (the first widget it is seen on is the one under the pen - Qt
            # delivers it there, then up to the parents)
            if (event.button() == Qt.RightButton and self._press is None
                    and isinstance(obj, QWidget)):
                self._press = (obj, event.globalPosition().toPoint(), time.monotonic())
                self._system_seen = False
        elif t == QEvent.TabletRelease:
            if event.button() == Qt.RightButton and self._press is not None:
                widget, start, _t0 = self._press
                self._press = None
                at = event.globalPosition().toPoint()
                if (not self._system_seen
                        and (at - start).manhattanLength() <= _MOVE_PX):
                    self._open_menu(widget, at)
        elif t == QEvent.ContextMenu and event.spontaneous():
            if self._press is not None:
                self._system_seen = True        # (the system did it: ours is not needed)
            elif time.monotonic() - self._posted_at < _SYSTEM_GRACE_S:
                return True                     # the system's, for the click ours served
        return False

    def _open_menu(self, widget, global_pos):
        try:
            if widget is None or not widget.isVisible():
                widget = QApplication.widgetAt(global_pos)
        except RuntimeError:            # (gone meanwhile)
            widget = QApplication.widgetAt(global_pos)
        if not isinstance(widget, QWidget):
            return
        local = widget.mapFromGlobal(global_pos)
        self._posted_at = time.monotonic()
        # (posted: delivered as the system's would be - to that widget, and
        # up to its parents when it does not take it)
        QApplication.postEvent(widget, QContextMenuEvent(QContextMenuEvent.Mouse, local, global_pos))
