"""▣ Frame tool: rectangular frames - for thumbnails to paint into.

One of the shape tools (fill_mode 'frame', see toggle_fill_tool / start_fill
/ add_fill_point / end_fill): a click lays a frame of the panel's size
with its top-left corner there, a drag one of any size (Shift: the panel's shape). Its line
is so many picture px wide (1 the thinnest), on the inside of the frame's
edge, so the size is the outside size.

Two looks:
  - line: a shape fill whose outline is the ring itself (outside edge, then
    the inside edge, joined by a seam drawn there and back, which encloses
    nothing) - so it is an ordinary fill mark: one Ctrl+Z, layers, moving,
    saving, and the Brush panel's 'shapes fill with texture / gradient'
    all take it as they are;
  - brush: the brush (tip, texture, real paint, its mode) run along the
    middle of the line, a little wider than it, kept to the ring - edges
    clean, the inside the brush's own.

⊞ Fill the sheet: as many frames of the size as fit, the gap apart and
centred; with the line look one mark, one Ctrl+Z.

A mixin of RandomImageViewer: everything here is the viewer's own state.
"""

import math

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

_DEFAULTS = {'w': 600, 'h': 450, 'line': 4, 'style': 'line', 'gap': 60}


class FrameToolMixin:
    _frame = None               # the panel's settings (see _frame_settings)
    _frame_window = None
    _FRAME_DRAG_PX = 3.0        # a drag shorter than this (picture px) either way is a click

    # -- settings ----------------------------------------------------------------

    def _frame_settings(self):
        if self._frame is None:
            s = self._settings
            got = {}
            for key, default in _DEFAULTS.items():
                value = s.value(f"frame_{key}", default)
                if key == 'style':
                    got[key] = value if value in ('line', 'brush') else default
                else:
                    try:
                        got[key] = max(0 if key == 'gap' else 1, int(value))
                    except (TypeError, ValueError):
                        got[key] = default
            self._frame = got
        return self._frame

    def _frame_set(self, state):
        self._frame = dict(self._frame_settings(), **state)
        for key, value in self._frame.items():
            self._settings.setValue(f"frame_{key}", value)

    # -- the panel -----------------------------------------------------------------

    def _ensure_frame_window(self):
        win = self._frame_window
        if win is None:
            from random_image_viewer.widgets.frame_window import FrameWindow
            win = self._frame_window = FrameWindow(self)
            win.changed.connect(self._frame_set)
            win.fill_sheet.connect(self.frame_fill_sheet)
            win.closed.connect(self._frame_window_closed)
        return win

    def _frame_window_sync(self):
        """The panel shown while the frame tool is in hand, hidden otherwise."""
        on = getattr(self, 'fill_mode', None) == 'frame'
        win = self._frame_window
        if not on:
            if win is not None and win.isVisible():
                win.hide()
            return
        win = self._ensure_frame_window()
        win.set_state(self._frame_settings())
        if not win.isVisible():
            win.adjustSize()
            btn = getattr(self, 'frame_fill_btn', None)
            if btn is not None and not getattr(self, '_frame_window_placed', False):
                at = btn.mapToGlobal(btn.rect().bottomLeft())
                win.move(at.x() - win.width() // 2, at.y() + 6)
                self._frame_window_placed = True
            win.show()
            win.raise_()

    def _frame_window_closed(self):
        btn = getattr(self, 'frame_fill_btn', None)
        if btn is not None and btn.isChecked():
            btn.setChecked(False)           # (toggle_fill_tool puts the tool down)

    # -- geometry ------------------------------------------------------------------

    @staticmethod
    def _frame_ring(rect, line):
        """The outline of a frame *rect* (x0, y0, x1, y1) with a line *line*
        px wide inside it: the outside edge, the inside edge the other way
        round, joined at the top-left by a seam there and back - filled, the
        ring. It starts and ends on the outside corner. A line as wide as
        half the frame: the whole rectangle."""
        x0, y0, x1, y1 = rect
        w = float(line)
        outer = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
        if 2.0 * w >= min(x1 - x0, y1 - y0):
            return outer
        a, b, c, d = x0 + w, y0 + w, x1 - w, y1 - w
        return outer + [(a, b), (a, d), (c, d), (c, b), (a, b), (x0, y0)]

    @classmethod
    def _frame_rings(cls, rects, line):
        """Several frames as one outline: each ring, joined corner to corner
        and back again the same way - the joins enclose nothing."""
        rings = [cls._frame_ring(r, line) for r in rects]
        points = [p for ring in rings for p in ring]
        points += [ring[0] for ring in reversed(rings[1:-1])]
        return points

    def _frame_aspect_corner(self, anchor, corner):
        """⇧ Shift while dragging: the frame in the panel's shape, as big as
        the drag's longer way, on the side the drag went."""
        s = self._frame_settings()
        ax, ay = anchor
        dx, dy = corner[0] - ax, corner[1] - ay
        k = max(abs(dx) / s['w'], abs(dy) / s['h'])
        return (ax + math.copysign(k * s['w'], dx or 1.0),
                ay + math.copysign(k * s['h'], dy or 1.0))

    def _frame_outline(self, anchor, corner):
        """The ring being dragged out (see _shape_outline)."""
        x0, x1 = sorted((anchor[0], corner[0]))
        y0, y1 = sorted((anchor[1], corner[1]))
        return self._frame_ring((x0, y0, x1, y1), self._frame_settings()['line'])

    def _frame_rects_of(self, fill):
        """The frames a finished drag / click makes: the dragged rectangle,
        or one of the panel's size with its top-left corner at the click."""
        if fill.get('rects'):
            return list(fill['rects'])
        ax, ay = fill['anchor']
        last = fill.get('last')
        if last is not None and min(abs(last[0] - ax), abs(last[1] - ay)) >= self._FRAME_DRAG_PX:
            x0, x1 = sorted((ax, last[0]))
            y0, y1 = sorted((ay, last[1]))
            return [(x0, y0, x1, y1)]
        s = self._frame_settings()
        return [(ax, ay, ax + s['w'], ay + s['h'])]         # the click is its top-left corner

    def _frame_brushed(self):
        return self._frame_settings()['style'] == 'brush'

    # -- laying them ---------------------------------------------------------------

    def _frame_finish(self, fill):
        """end_fill for a frame. With the brush look the frames are brushed
        here (True: done); with the line look *fill*'s outline is made the
        rings and end_fill lays it as any fill (False)."""
        rects = self._frame_rects_of(fill)
        line = self._frame_settings()['line']
        if not self._frame_brushed():
            fill['points'] = self._frame_rings(rects, line)
            fill['frames'] = len(rects)
            return False
        self.image_label.clear_fill_overlay()
        if not self.current_image:
            return True
        own = self.line_thickness
        # (a little wider than the line: the brush's soft edge goes outside
        # it and is cut away, the line is the brush's full strength)
        self.line_thickness = max(1, round((line * 1.25 + 2.0) * self._view_scale()))
        made = 0
        try:
            def run(report=None):
                nonlocal made
                for i, (x0, y0, x1, y1) in enumerate(rects):
                    h = min(line / 2.0, (x1 - x0) / 2.0, (y1 - y0) / 2.0)
                    # from the middle of the top round to a little past it:
                    # the stroke's ends meet on a straight edge, not a corner
                    mid = (x0 + x1) / 2.0
                    over = min(line * 2.0 + 4.0, (x1 - x0) / 4.0)
                    path = [(mid, y0 + h), (x1 - h, y0 + h), (x1 - h, y1 - h),
                            (x0 + h, y1 - h), (x0 + h, y0 + h), (mid + over, y0 + h)]
                    if self._brush_along(path, clip=self._frame_ring((x0, y0, x1, y1), line)):
                        made += 1
                    if report is not None:
                        report((i + 1) / len(rects), f"frame {i + 1} of {len(rects)}")
            if len(rects) > 1:
                with self._working("▣ Brushing the frames") as card:
                    run(card.set)
            else:
                run()
        finally:
            self.line_thickness = own
        if made:
            self.status.showMessage(
                f"▣ {made} frame{'s' if made != 1 else ''} brushed — Ctrl+Z to undo"
                + (" (one at a time)" if made > 1 else ""), 4000)
        else:
            self.status.showMessage("▣ The brush left nothing — try the line look", 4000)
        return True

    def frame_fill_sheet(self):
        """⊞ As many frames of the panel's size as fit on the sheet, the gap
        apart (round the edges too, where there is room) and centred."""
        if not self.current_image:
            self.status.showMessage("▣ Open a picture or a sketch first", 3000)
            return
        s = self._frame_settings()
        uw, uh = self._sheet_unrotated()
        w, h, gap = s['w'], s['h'], s['gap']

        def count(total, size):
            n = int((total - gap) // (size + gap))          # with a margin of a gap
            if n < 1:
                n = int((total + gap) // (size + gap))      # edge to edge
            return n
        cols, rows = count(uw, w), count(uh, h)
        if cols < 1 or rows < 1:
            self.status.showMessage(
                f"▣ A {w}×{h} frame is bigger than the sheet ({int(uw)}×{int(uh)})", 4000)
            return
        left = (uw - (cols * w + (cols - 1) * gap)) / 2.0
        top = (uh - (rows * h + (rows - 1) * gap)) / 2.0
        rects = [(left + c * (w + gap), top + r * (h + gap),
                  left + c * (w + gap) + w, top + r * (h + gap) + h)
                 for r in range(rows) for c in range(cols)]
        self.cancel_fill()
        self.current_fill = {'shape': 'frame', 'anchor': (rects[0][0], rects[0][1]),
                             'points': [], 'rects': rects}
        self.end_fill()

    def _frame_added_message(self, record, count):
        what = f"{count} frames" if count > 1 else "Frame"
        return f"▣ {what} added — Ctrl+Z to undo" + (" (all at once)" if count > 1 else "")

    def _frame_shift(self):
        return bool(QApplication.keyboardModifiers() & Qt.ShiftModifier)
