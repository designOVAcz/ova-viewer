"""One drawn icon set for the tool panels (the new look).

The tool buttons keep their text (an emoji or a symbol) - code all over the
app reads and sets it - and nothing about them changes: same widget, same
action, same shortcut, same tooltip. :class:`PanelIcons` only paints them
differently: a thin line icon in place of the glyph, in a round button that
fills with the accent while the tool is on.

Icons are SVG paths on a 24 x 24 grid, stroked, never filled; keyed by the
button's attribute name on the main window, because the same emoji stands
for different tools (the palette is "line colour", "pen pressure" and
"colour groups").
"""

from PySide6.QtCore import QObject, QEvent, QRectF, QByteArray, Qt
from PySide6.QtGui import QPainter, QColor
from PySide6.QtWidgets import QToolButton

from random_image_viewer import look

FOLDER = "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"
TRASH = "M5 7h14M10 7V4h4v3M7 7l1 13h8l1-13M10 11v6M14 11v6"

ICONS = {
    # FILE / NAV
    'open_btn': FOLDER,
    'add_mode_btn': "M12 5v14M5 12h14",
    'new_canvas_btn': "M6 3h8l4 4v14H6zM14 3v4h4M12 11v6M9 14h6",
    'studio_btn': "M4 5h16v14H4zM12 5v14M6.5 9h3M6.5 12h3M6.5 15h3",
    # (a picture pinned up: a small framed view over the corner of the sheet)
    'reference_btn': "M3 8h12v12H3zM9 4h12v10M9 4v4M5.5 17l3-4 2.5 3 1.5-2 2 3",
    'delete_file_btn': TRASH,
    'save_btn': "M5 4h11l3 3v13H5zM8 4v5h7V4M8 20v-6h8v6",
    'crop_btn': "M7 3v14h14M3 7h14v14",
    'prev_btn': "M19 12H5M11 6l-6 6 6 6",
    'next_btn': "M5 12h14M13 6l6 6-6 6",
    'sort_order_button': "M4 7h3c5 0 5 10 10 10h3M4 17h3c2 0 3-1.5 4-3M13 10c1-1.5 2-3 4-3h3M17 4l3 3-3 3M17 14l3 3-3 3",
    'type_filter_btn': "M4 5h16l-6 8v6l-4-2v-4z",
    'grid_view_btn': "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z",
    'timer_button': "M7 5l12 7-12 7z",
    'autoplay_next_btn': "M5 5l9 7-9 7zM18 5v14",
    'loop_btn': "M17 3l3 3-3 3M4 11V9a3 3 0 0 1 3-3h13M7 21l-3-3 3-3M20 13v2a3 3 0 0 1-3 3H4",
    # DRAW
    'line_tool_btn': "M12 3v18M8 6h8M8 18h8",
    'hline_tool_btn': "M3 12h18M6 8v8M18 8v8",
    'free_line_tool_btn': "M5 19L19 5",
    'polyline_btn': "M3 17l6-9 5 6 7-9",
    'lasso_fill_btn': "M5 10c0-4 4-6 8-6s7 3 6 7-5 4-8 5-6-2-6-6zM9 16v5",
    'polygon_fill_btn': "M12 3l8 5v8l-8 5-8-5V8z",
    'rect_fill_btn': "M4 6h16v12H4z",
    'frame_fill_btn': "M4 5h16v14H4zM8 9h8v6H8z",
    'ellipse_fill_btn': "M12 5a8 7 0 1 0 0 14a8 7 0 1 0 0-14z",
    'triangle_fill_btn': "M12 4l9 16H3z",
    'gradient_fill_btn': "M4 5h16v14H4zM8 5v14M11 5v14M13.5 5v14M15.5 5v14M17 5v14M18.5 5v14",
    'palette_extract_btn': "M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8zM18 16v4M16 18h4",
    'palette_clear_btn': "M4 4h9v9H4zM15 15l5 5M20 15l-5 5",
    'antialiasing_btn': "M4 18c4 0 4-12 8-12s4 12 8 12",
    'pen_pressure_btn': "M12 3l5 9-5 9-5-9zM12 12v9",
    'eraser_tool_btn': "M4 16l8-10 8 6-6 8H8zM10 20h10",
    'select_tool_btn': "M4 4h3M10.5 4h3M17 4h3v3M20 10.5v3M20 17v3h-3M13.5 20h-3M7 20H4v-3M4 13.5v-3M4 7V4",
    'mask_tool_btn': "M4 5h16v6a8 8 0 0 1-16 0zM8 10h2M14 10h2",
    'real_paint_btn': "M9 3h6v3l2 3v11H7V9l2-3zM9 6h6M10 13h4",
    'undo_line_btn': "M8 6L3 11l5 5M3 11h11a5 5 0 0 1 0 10h-3",
    'redo_line_btn': "M16 6l5 5-5 5M21 11H10a5 5 0 0 0 0 10h3",
    'clear_lines_btn': TRASH,
    'toggle_lines_btn': "M2 12c3-5 7-7 10-7s7 2 10 7c-3 5-7 7-10 7s-7-2-10-7zM12 9a3 3 0 1 1 0 6 3 3 0 0 1 0-6z",
    'layers_btn': "M12 3l9 5-9 5-9-5zM3 13l9 5 9-5",
    'snapshot_layer_btn': "M4 8h3l2-3h6l2 3h3v11H4zM12 10a3.5 3.5 0 1 0 0 7a3.5 3.5 0 1 0 0-7z",
    # EFFECTS
    'grayscale_toggle_btn': "M12 4a8 8 0 1 0 0 16a8 8 0 1 0 0-16zM12 4v16M12 8h6.9M12 12h8M12 16h6.9",
    'contrast_toggle_btn': "M12 8a4 4 0 1 0 0 8a4 4 0 1 0 0-8zM12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M5 19l2-2M17 7l2-2",
    'gamma_toggle_btn': "M9 18h6M10 21h4M8 14a6 6 0 1 1 8 0c-.7.7-1 1.5-1 2.5H9c0-1-.3-1.8-1-2.5z",
    'lut_toggle_btn': "M5 4h14v16H5zM9 4v16M15 4v16M5 8h4M5 12h4M5 16h4M15 8h4M15 12h4M15 16h4",
    'value_filter_btn': "M4 19h5v-5h5V9h5V4",
    'color_groups_btn': "M12 4a8 8 0 1 0 0 16c1.5 0 2-1 2-2s-.5-2 1-2h2a3 3 0 0 0 3-3c0-5-4-9-8-9zM8 11h.01M11 8h.01M15 9h.01",
    'object_groups_btn': "M4 4h9v9H4zM15 11a5 5 0 1 1 0 10 5 5 0 0 1 0-10z",
    'edge_detection_btn': "M4 20V5l15 15zM8 16v-3l3 3z",
    'form_lines_btn': "M3 9c3-3 6 3 9 0s6 3 9 0M3 15c3-3 6 3 9 0s6 3 9 0",
    'iris_btn': "M12 4a8 8 0 1 0 0 16a8 8 0 1 0 0-16zM12 9a3 3 0 1 0 0 6a3 3 0 1 0 0-6zM12 4v5M19 16l-4.4-2.5M5 16l4.4-2.5",
    'toon_btn': "M4 4h7v7H4zM13 13h7v7h-7zM14 5h5v5M10 19H5v-5",
    'grain_btn': "M6 6h.01M12 5h.01M18 7h.01M8 11h.01M14 10h.01M19 13h.01M5 16h.01M11 15h.01M16 18h.01M9 20h.01",
    'curves_btn': "M4 4v16h16M6 17c5 0 7-10 13-11",
    'fx_library_btn': "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z",
    'studio_ref_clean_btn': "M6 11h12v9H6zM8 11V8a4 4 0 0 1 8 0v3",
    'lut_btn': FOLDER,
    'enh_reset_btn': "M4 12a8 8 0 1 0 3-6.2M4 4v4h4",
    # TRANSFORM / VIEW
    'rotate_btn': "M20 12a8 8 0 1 1-3-6.2M20 4v4h-4",
    'flip_h_btn': "M12 3v18M8 8l-4 4 4 4M16 8l4 4-4 4",
    'flip_v_btn': "M3 12h18M8 8l4-4 4 4M8 16l4 4 4-4",
    'copy_btn': "M9 9h11v11H9zM5 15H4V4h11v1",
    'fullscreen_btn': "M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5",
    'always_on_top_btn': "M9 4h6l-1 6 3 3H7l3-3zM12 13v7",
}

ICON_PX = 16            # the drawing's size inside its button
LIGHT = '#E3E5EA'
DIM = '#6B6F78'         # a tool that cannot be used now
ON_ACCENT = '#101114'   # on the accent circle


def _svg(d, colour, dots=False):
    width = 2.6 if dots else 1.7
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
            f'<path d="{d}" fill="none" stroke="{colour}" stroke-width="{width}" '
            f'stroke-linecap="round" stroke-linejoin="round"/></svg>')


class PanelIcons(QObject):
    """Paints the panels' tool buttons: line icon, round, accent while on."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._icon = {}         # id(button) -> path
        self._dot = {}          # id(button) -> a colour (the quick colours)
        self._renderers = {}    # (path, colour) -> QSvgRenderer
        self.accent = QColor(look.active())

    def adopt(self, button, key):
        """*button* (the main window's attribute *key*) drawn from now on."""
        path = ICONS.get(key)
        if path is None or not isinstance(button, QToolButton):
            return False
        self._icon[id(button)] = path
        button.installEventFilter(self)
        button.update()
        return True

    def adopt_dot(self, button, colour):
        """A quick-colour button: a plain dot of that colour."""
        self._dot[id(button)] = QColor(colour)
        button.installEventFilter(self)
        button.update()

    def _renderer(self, path, colour):
        key = (path, colour)
        r = self._renderers.get(key)
        if r is None:
            from PySide6.QtSvg import QSvgRenderer
            r = QSvgRenderer(QByteArray(_svg(path, colour, dots=path.count('h.01') > 4).encode('ascii')))
            self._renderers[key] = r
        return r

    def eventFilter(self, obj, event):
        if event.type() != QEvent.Paint:
            return False
        path = self._icon.get(id(obj))
        dot = self._dot.get(id(obj))
        if path is None and dot is None:
            return False
        p = QPainter(obj)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(obj.rect())
        side = min(rect.width(), rect.height())
        circle = QRectF(rect.center().x() - side / 2.0 + 0.5, rect.center().y() - side / 2.0 + 0.5,
                        side - 1.0, side - 1.0)
        p.setPen(Qt.NoPen)
        if dot is not None:
            if obj.underMouse():
                p.setBrush(QColor(255, 255, 255, 30))
                p.drawEllipse(circle)
            inner = circle.adjusted(4, 4, -4, -4)
            p.setPen(QColor(255, 255, 255, 70))
            p.setBrush(dot)
            p.drawEllipse(inner)
            p.end()
            return True
        on = obj.isCheckable() and obj.isChecked()
        if on:
            fill = QColor(self.accent)
            if obj.underMouse():
                fill = fill.lighter(112)
            p.setBrush(fill)
            p.drawEllipse(circle)
        elif obj.isDown():
            p.setBrush(QColor(255, 255, 255, 56))
            p.drawEllipse(circle)
        elif obj.underMouse() and obj.isEnabled():
            p.setBrush(QColor(255, 255, 255, 30))
            p.drawEllipse(circle)
        colour = ON_ACCENT if on else (LIGHT if obj.isEnabled() else DIM)
        box = QRectF(rect.center().x() - ICON_PX / 2.0, rect.center().y() - ICON_PX / 2.0,
                     ICON_PX, ICON_PX)
        self._renderer(path, colour).render(p, box)
        p.end()
        return True
