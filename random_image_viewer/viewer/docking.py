"""Tool windows docked along the window's edges.

A part of the main window (RandomImageViewer inherits DockMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import json

from PySide6.QtWidgets import QApplication, QWidget
from PySide6.QtGui import QCursor
from PySide6.QtCore import Qt, QTimer, QSize, QRect, QEvent, QPoint


class DockMixin:
    def _dock_state(self):
        """{name: 'left' | 'right' | False} - where each panel is docked."""
        state = getattr(self, '_dock', None)
        if state is None:
            state = {'color': 'left', 'brush': 'left', 'layers': 'left', 'palette': False}
            try:
                saved = json.loads(self._settings.value("panel_dock", "{}") or "{}")
                for k, v in saved.items():
                    if k in state:
                        # (True: docked on the left, from before there were two sides)
                        state[k] = 'left' if v is True else (v if v in ('left', 'right') else False)
            except (TypeError, ValueError):
                pass
            self._dock = state
        return state

    def _dock_heights(self):
        """{name: px below the canvas's top} - where each docked panel was
        dropped on its side. It docks at that height (snapped to the side
        only, not to the top); one never dropped by hand stacks from the top."""
        kept = self.__dict__.get('_dock_y')
        if kept is None:
            kept = {}
            try:
                saved = json.loads(self._settings.value("panel_dock_y", "{}") or "{}")
                kept = {k: int(v) for k, v in saved.items() if k in self._DOCK_ORDER and v is not None}
            except (TypeError, ValueError, AttributeError):
                kept = {}
            self._dock_y = kept
        return kept

    def _save_dock_state(self):
        try:
            self._settings.setValue("panel_dock", json.dumps(self._dock_state()))
            self._settings.setValue("panel_dock_y", json.dumps(self._dock_heights()))
        except Exception:
            pass

    def _dock_windows(self):
        """{name: window} of the dockable panels made so far."""
        found = {}
        for name, attr in (('color', '_color_popup'), ('brush', '_brush_window'),
                           ('layers', '_layer_window'), ('palette', '_snap_palette_window')):
            window = getattr(self, attr, None)
            if window is not None:
                found[name] = window
        return found

    def _dock_canvas_rect(self):
        """The canvas on screen (global QRect), or None."""
        canvas = getattr(self, 'image_label', None)
        if canvas is None or not canvas.isVisible():
            return None
        return QRect(canvas.mapToGlobal(QPoint(0, 0)), canvas.size())

    def _dock_right_edge(self, area):
        """Where the right dock ends (global x): clear of the panels lying on
        the right half of the canvas."""
        canvas = self.image_label
        right = area.right() - self._DOCK_MARGIN
        for child in canvas.children():
            if (isinstance(child, QWidget) and not child.isWindow() and child.isVisible()
                    and not getattr(child, 'passes_input', False)
                    and child.geometry().center().x() > canvas.width() / 2):
                right = min(right, area.x() + child.x() - self._DOCK_GAP)
        return right

    def _dock_obstacles(self, area):
        """Global rects of the tool panels lying on the right half of the
        canvas (DRAW, FILE / NAV, TRANSFORM, EFFECTS ...): the right dock
        goes around them."""
        canvas = self.image_label
        rects = []
        for child in canvas.children():
            if (isinstance(child, QWidget) and not child.isWindow() and child.isVisible()
                    and not getattr(child, 'passes_input', False)
                    and child.geometry().center().x() > canvas.width() / 2):
                g = child.geometry()
                rects.append(QRect(area.x() + g.x(), area.y() + g.y(), g.width(), g.height()))
        return rects

    def _dock_targets(self, override=None, heights=None):
        """{name: global QPoint} where each docked panel goes. *override*:
        {name: side} to ask where one would go (the hint while dragging),
        *heights*: {name: px below the canvas's top} for it there."""
        area = self._dock_canvas_rect()
        if area is None:
            return {}
        state = dict(self._dock_state())
        if override:
            state.update(override)
        # Only the open ones: shutting one closes the gap it leaves.
        windows = {k: w for k, w in self._dock_windows().items() if state.get(k) and w.isVisible()}
        if not windows:
            return {}
        m, gap = self._DOCK_MARGIN, self._DOCK_GAP
        top, bottom = area.y() + m, area.bottom() - m
        targets = {}
        # Each at the height it was dropped at (see _dock_heights), top one
        # first; those never dropped by hand before them, stacked from the top.
        kept = dict(self._dock_heights())
        if heights:
            kept.update(heights)
        order = sorted(self._DOCK_ORDER, key=lambda k: (k in kept, kept.get(k, 0), self._DOCK_ORDER.index(k)))

        def wanted(k, h):
            """The top y *k* (h high) asks for, kept on the canvas - or None."""
            if k not in kept:
                return None
            return max(top, min(area.y() + kept[k], bottom - h))

        # Left: down the edge, top first; one that does not fit below the
        # last starts the next column to the right.
        cols = [[area.x() + m, top, area.x() + m]]      # x, the next free y, its right edge
        for k in order:
            window = windows.get(k)
            if window is None or state.get(k) != 'left':
                continue
            w, h = window.width(), window.height()
            want = wanted(k, h)
            spot = None
            if want is not None:
                # at its own height, in the first column free there (and wide enough:
                # not reaching into the column after it)
                for i, c in enumerate(cols):
                    if want >= c[1] and (i + 1 == len(cols) or c[0] + w + gap <= cols[i + 1][0]):
                        spot = (c, want)
                        break
            if spot is None:
                c = cols[-1]
                if c[1] > top and c[1] + h > bottom:
                    x = max(cc[2] for cc in cols) + gap
                    c = [x, top, x]
                    cols.append(c)
                y = c[1]
                if want is not None and want > y:
                    y = want                # (the next column, still at its height)
                spot = (c, y)
            c, y = spot
            targets[k] = QPoint(c[0], y)
            c[1] = y + h + gap
            c[2] = max(c[2], c[0] + w)
        # Right: against the canvas's right edge, top first, going round the
        # tool panels lying there - below them where there is room (the
        # space under TRANSFORM / VIEW), else the next column to the left.
        # (Before, the whole column stood left of the widest tool panel, and
        # the free space under them was never used.)
        # Each panel takes the first column with room for it (so a tall one
        # that goes a column in leaves the space under the tool panels to a
        # shorter one after it).
        obstacles = self._dock_obstacles(area)
        columns = []            # [right edge, next free y, left edge of what is in it]
        # Columns as wide as the widest panel on this side: one placed later
        # in an earlier column can never reach into the next.
        widest = max([w.width() for k, w in windows.items() if state.get(k) == 'right'] or [0])

        def fit(column, w, h, start=None):
            """Top y for a w x h panel down *column* (from *start*, when that
            is free), or None."""
            right, y = column[0], column[1]
            if start is not None:
                if start < y:
                    return None
                y = start
            for _guard in range(64):
                spot = QRect(right - w + 1, y, w, h)
                hit = [o for o in obstacles if o.adjusted(-gap, -gap, gap, gap).intersects(spot)]
                if not hit:
                    return y if (y + h <= bottom or y <= top) else None
                y = max(o.bottom() for o in hit) + gap + 1      # below what is in the way
                if y + h > bottom:
                    return None
            return None

        for k in order:
            window = windows.get(k)
            if window is None or state.get(k) != 'right':
                continue
            w, h = window.width(), window.height()
            want = wanted(k, h)
            spot = None
            if want is not None:
                # at its own height, in the first column free there
                for column in columns:
                    y = fit(column, w, h, want)
                    if y is not None:
                        spot = (column, y)
                        break
            for column in ([] if spot is not None else columns):
                y = fit(column, w, h)
                if y is not None:
                    spot = (column, y)
                    break
            while spot is None:
                # a new column, left of everything in the last one (panels
                # and the tool panels lying across it)
                if columns:
                    last = columns[-1]
                    band = last[0] - widest + 1
                    lefts = [band, last[2]] + [o.left() for o in obstacles
                                               if o.right() >= band and o.left() <= last[0]]
                    right = min(lefts) - gap - 1    # (a full gap clear: fit() keeps one round all)
                else:
                    right = area.right() - m
                column = [right, top, right]
                columns.append(column)
                y = fit(column, w, h, want) if want is not None else None
                if y is None:
                    y = fit(column, w, h)
                if y is not None or right - w <= area.x() or len(columns) > 8:
                    spot = (column, y if y is not None else top)
            column, y = spot
            targets[k] = QPoint(column[0] - w + 1, y)
            column[1] = y + h + gap
            column[2] = min(column[2], column[0] - w + 1)
            obstacles.append(QRect(targets[k], QSize(w, h)))     # later ones go round it too
        return targets

    def _dock_place(self):
        """Move the docked windows (that are shown) to their places."""
        self._dock_pending = False
        self._dock_watch()
        targets = self._dock_targets()
        # (our own moves: not a panel dragged by hand - no dock hint for them,
        # even with the pen down painting)
        self._dock_moving = True
        try:
            for name, window in self._dock_windows().items():
                pos = targets.get(name)
                if pos is not None and window.isVisible() and window.pos() != pos:
                    window.move(pos)
            self._color_follow_paint()
        finally:
            self._dock_moving = False

    def _color_follow_paint(self):
        """The picker, 🧲 stuck under PAINT, moved back under it (PAINT moved,
        dragged or resized)."""
        popup = self.__dict__.get('_color_popup')
        if (self._color_on_paint is None or popup is None or not popup.isVisible()
                or self._dock_state().get('color')):
            return
        under = self._color_under_paint(popup, self._color_on_paint)
        if under is None or popup.pos() == under:
            return
        was = self.__dict__.get('_dock_moving', False)
        self._dock_moving = True        # (our move: not the picker dragged by hand)
        try:
            popup.move(under)
            self._color_popup_pos = under
        finally:
            self._dock_moving = was

    def _dock_place_soon(self):
        if not getattr(self, '_dock_pending', False):
            self._dock_pending = True
            QTimer.singleShot(0, self._dock_place)

    def _dock_watch(self):
        """Re-place the dock when what it lines up with changes size or
        moves: the panels themselves and the tool panels on the canvas."""
        watched = self.__dict__.setdefault('_dock_watched', set())
        widgets = list(self._dock_windows().values()) + list(getattr(self, '_panel_by_key', {}).values())
        for widget in widgets:
            if id(widget) not in watched:
                widget.installEventFilter(self)
                watched.add(id(widget))

    def _dock_side_for(self, window):
        """'left' / 'right' when *window* lies within _DOCK_ZONE of that edge
        of the canvas, else None."""
        area = self._dock_canvas_rect()
        if area is None:
            return None
        geo = window.frameGeometry()
        if not area.adjusted(-self._DOCK_ZONE, 0, self._DOCK_ZONE, 0).intersects(geo):
            return None
        # Right: measured from the window's edge - dragged over the panels
        # lying there (DRAW, FILE / NAV ...) up to the edge. (Measured from
        # their left side, a panel put in a column of its own beside them
        # always snapped into the dock.)
        gaps = [(geo.left() - area.left(), 'left'),
                (area.right() - self._DOCK_MARGIN - geo.right(), 'right')]
        near = [g for g in gaps if g[0] <= self._DOCK_ZONE]
        return min(near)[1] if near else None      # (both: the nearer side)

    def _dock_hint(self, window):
        """While a panel is dragged: the zone it would dock in, lit up."""
        side = self._dock_side_for(window)
        hint = self.__dict__.get('_dock_hint_win')
        if side is None:
            if hint is not None:
                hint.hide()
            return
        if hint is None:
            hint = self._dock_hint_win = QWidget(
                None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
            hint.setAttribute(Qt.WA_TranslucentBackground, True)
            hint.setAttribute(Qt.WA_ShowWithoutActivating, True)
            fill = QWidget(hint)
            fill.setObjectName("dockHintFill")
            fill.setStyleSheet("#dockHintFill { background: rgba(255, 204, 0, 38);"
                               " border: 2px solid rgba(255, 204, 0, 150); border-radius: 6px; }")
            hint._fill = fill
        area = self._dock_canvas_rect()
        # Where it would go, exactly: its own place in that side's dock
        # (below the tool panels, or a column further in).
        name = next((k for k, w in self._dock_windows().items() if w is window), None)
        at = (self._dock_targets({name: side}, {name: window.y() - area.y()}).get(name)
              if name else None)
        if at is not None:
            zone = QRect(at, QSize(window.width(), window.height())).adjusted(-3, -3, 3, 3)
        else:
            edge = self._dock_right_edge(area)
            zone = (QRect(area.x(), area.y(), self._DOCK_ZONE, area.height()) if side == 'left'
                    else QRect(edge - self._DOCK_ZONE + 1, area.y(), self._DOCK_ZONE, area.height()))
        hint.setGeometry(zone)
        hint._fill.setGeometry(0, 0, zone.width(), zone.height())
        if not hint.isVisible():
            hint.show()
            window.raise_()
        # A watch while it shows: the drag's release can be lost (let go
        # over another window, a pen whose release Qt never sees) and then
        # nothing would ever take it away - it went as soon as no button is
        # really down (asked of the system, not Qt's record).
        timer = self.__dict__.get('_dock_hint_timer')
        if timer is None:
            timer = self._dock_hint_timer = QTimer(self)
            timer.setInterval(150)
            timer.timeout.connect(self._dock_hint_check)
        if not timer.isActive():
            timer.start()

    def _dock_hint_check(self):
        if not self._buttons_down():
            self._dock_hint_off()

    def _dock_hint_off(self):
        hint = self.__dict__.get('_dock_hint_win')
        if hint is not None:
            hint.hide()
        timer = self.__dict__.get('_dock_hint_timer')
        if timer is not None:
            timer.stop()

    def _dock_dragged(self, name):
        """A panel was dragged by hand and dropped: in a dock zone it docks
        on that side (and snaps in), anywhere else it stays put, floating."""
        self._dock_hint_off()
        window = self._dock_windows().get(name)
        if window is None:
            return
        state = self._dock_state()
        was = state.get(name)
        side = self._dock_side_for(window)
        if name == 'color':
            # 🧲 let go snapped under PAINT: stuck there (not docked) - else loose
            self._color_on_paint = getattr(window, '_paint_snap', None)
            self._color_paint_by_button = False     # (where you put it, by hand)
            self._color_opened_from = None          # (either 🎨 then puts it away)
            window._paint_snap = None
            if self._color_on_paint is not None:
                side = None
        state[name] = side or False
        area = self._dock_canvas_rect()
        if side and area is not None:
            self._dock_heights()[name] = int(window.y() - area.y())     # (the side only: its height stays)
        else:
            self._dock_heights().pop(name, None)
        title = self._DOCK_TITLES[name]
        if side:
            if was != side:
                self.status.showMessage(f"{title} docked on the {side}", 2000)
        else:
            if name == 'color':
                self._color_popup_pos = window.pos()
                if hasattr(window, 'set_pinned'):
                    window.set_pinned(True)     # left where it was put
            elif name == 'brush':
                self._brush_window_pos = window.pos()
            elif name == 'layers':
                self._layer_window_pos = window.pos()
            else:
                self._snap_palette_window_pos = window.pos()
            if was:
                self.status.showMessage(
                    f"{title} floating — drop it near the left or right edge of the canvas to dock it", 3000)
        self._save_dock_state()
        self._dock_place_soon()

    def dock_panels(self):
        """⟲: 🎨 Color, 🖌 Brush and 📚 Layers close, and open docked on the left again."""
        state = self._dock_state()
        state.update({'color': 'left', 'brush': 'left', 'layers': 'left'})
        self._dock_heights().clear()        # (stacked from the top again)
        self._save_dock_state()
        for btn in ('brush_texture_btn', 'layers_btn'):
            button = getattr(self, btn, None)
            if button is not None and button.isChecked():
                button.setChecked(False)
        popup = getattr(self, '_color_popup', None)
        if popup is not None and popup.isVisible():
            popup.hide()
        self._color_popup_pos = self._brush_window_pos = self._layer_window_pos = None
        self._color_on_paint = None         # (docked again: no longer stuck under PAINT)

    def _dock_event(self, obj, event):
        """From eventFilter: something the dock lines up with changed."""
        watched = getattr(self, '_dock_watched', None)
        if watched and id(obj) in watched and event.type() in (
                QEvent.Resize, QEvent.Move, QEvent.Show, QEvent.Hide):
            if event.type() == QEvent.Move and obj in self._dock_windows().values():
                if (QApplication.mouseButtons() & Qt.LeftButton
                        and not self.__dict__.get('_dock_moving')
                        and not getattr(self, 'is_drawing_free_stroke', False)
                        # dragged by hand: the pointer is on it (by its header)
                        and obj.frameGeometry().contains(QCursor.pos())):
                    self._dock_hint(obj)        # being dragged: the dock zone it is over
            elif event.type() == QEvent.Move and QApplication.mouseButtons() & Qt.LeftButton:
                # a canvas panel being dragged: the dock follows when it is
                # dropped - but a picker 🧲 stuck under PAINT rides along now,
                # as panels stuck to PAINT do
                if obj is getattr(self, '_panel_by_key', {}).get('PAINT'):
                    self._color_follow_paint()
            else:
                self._dock_place_soon()
