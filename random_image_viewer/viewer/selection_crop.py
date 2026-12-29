"""The select tool (move / scale marks) and the crop tool.

A part of the main window (RandomImageViewer inherits SelectionCropMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import math
import os

from PySide6.QtGui import QPixmap, QPainter, QColor, QPen, QImageReader, QTransform, QImage, QPolygonF
from PySide6.QtCore import Qt, QRectF, QPointF
from random_image_viewer.constants import JPEG_EXTENSIONS
from random_image_viewer.image_utils import read_image_region, is_animated_image, is_video_file
from random_image_viewer.drawing import transform as mark_transform


class SelectionCropMixin:
    def toggle_select_tool(self, checked):
        if checked:
            self._deactivate_tools(keep='select')
            self.select_mode = True
            self.status.showMessage(
                "⬚ Select: draw a lasso round marks (or click one) on this layer — drag inside to "
                "move, a corner to scale, outside to turn (Shift: 15°) · Enter applies, Esc cancels")
        else:
            self._disable_select_silent()
        self.apply_tool_cursor()

    def _disable_select_silent(self):
        """Select off: a transform under way is applied (as switching tools
        in a paint app does)."""
        if not self.select_mode and self._sel is None:
            return
        self.commit_selection()
        self.select_mode = False
        self._sel_lasso = None
        btn = getattr(self, 'select_tool_btn', None)
        if btn is not None and btn.isChecked():
            btn.blockSignals(True); btn.setChecked(False); btn.blockSignals(False)
        self.image_label.update()

    def _sel_view(self):
        """The current view as _paint_marks takes it, and picture -> label."""
        pix = self._view_pixmap()
        if pix is None or pix.isNull() or getattr(self, 'original_pixmap', None) is None:
            return None, None
        view = (pix.width(), pix.height(), *self._fx_view_params())
        return view, self._layer_view_transform(view)

    def _to_picture(self, pos):
        _view, to_label = self._sel_view()
        if to_label is None:
            return None
        back, ok = to_label.inverted()
        return back.map(QPointF(pos)) if ok else None

    def _start_selection(self, lasso_label):
        """Take the marks the lasso (label points) holds, on the active layer."""
        view, to_label = self._sel_view()
        if to_label is None:
            return
        back, ok = to_label.inverted()
        if not ok:
            return
        if len(lasso_label) < 3 or QPolygonF(lasso_label).boundingRect().width() + \
                QPolygonF(lasso_label).boundingRect().height() < 8:
            # A click: whatever is under it.
            c = QPointF(lasso_label[0]) if lasso_label else QPointF()
            r = 6
            lasso_label = [c + QPointF(-r, -r), c + QPointF(r, -r), c + QPointF(r, r), c + QPointF(-r, r)]
        lasso = QPolygonF([back.map(QPointF(p)) for p in lasso_label])
        layer = self.active_layer
        taken = [(k, m) for k, m in self._ordered_marks(layer) if mark_transform.lasso_takes(k, m, lasso)]
        self._take_marks(layer, taken, view, to_label)

    def select_all_marks(self):
        """Ctrl+A with ⬚ on: everything movable on the active layer."""
        if not self.select_mode:
            return
        self.commit_selection()
        view, to_label = self._sel_view()
        if to_label is None:
            return
        layer = self.active_layer
        self._take_marks(layer, [(k, m) for k, m in self._ordered_marks(layer)
                                 if k in mark_transform.SELECTABLE], view, to_label)

    def _take_marks(self, layer, taken, view, to_label):
        if not taken:
            self.status.showMessage(f"⬚ Nothing drawn there on {layer.name}", 3000)
            self.image_label.update()
            return
        box = mark_transform.bounds(taken)
        if box.isEmpty():
            box = box.adjusted(-1, -1, 1, 1)
        self._sel = {'layer': layer, 'marks': taken, 'box': box, 't': QTransform(),
                     'kept': mark_transform.snapshot(taken), 'to_label': QTransform(to_label),
                     'image': None}
        # The selection on its own, as it looks now: what follows the pointer.
        image = QImage(view[0], view[1], QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        self._paint_layer_marks(painter, taken, *view)
        painter.end()
        self._sel['image'] = image
        # ... and the layer without it underneath.
        self._sel_hidden = {id(m) for _k, m in taken}
        self._relay_layer(layer)
        n = len(taken)
        self.status.showMessage(
            f"⬚ {n} mark{'s' if n != 1 else ''} — drag inside to move, a corner to scale, "
            "outside to turn · Enter applies, Esc cancels")

    def _relay_layer(self, layer):
        for sc in getattr(self, '_sel_shortcuts', ()):
            sc.setEnabled(self._sel is not None)
        layer.raster = None
        self._invalidate_line_caches()
        if self.current_image:
            self.display_image(self.current_image)

    def commit_selection(self):
        """Apply the transform under way to the marks (one Ctrl+Z step)."""
        sel = self._sel
        if sel is None:
            return
        t = sel['t']
        self._sel, self._sel_hidden, self._sel_drag = None, None, None
        if not t.isIdentity():
            mark_transform.apply(sel['marks'], t)
            layer = sel['layer']
            if self._transform_undo is None:
                self._transform_undo = {}
            self._transform_undo.setdefault(id(layer), []).append(sel['kept'])
            layer.marks['_undo_stack'].append('transform')
            scale, turn = mark_transform.scale_and_turn(t)
            self.status.showMessage(
                f"⬚ Applied: {scale * 100:.0f} %, {math.degrees(turn):.0f}° — Ctrl+Z undoes", 4000)
        self._relay_layer(sel['layer'])

    def cancel_selection(self):
        """Esc: the marks stay as they were."""
        sel = self._sel
        if sel is None:
            return
        self._sel, self._sel_hidden, self._sel_drag = None, None, None
        self._relay_layer(sel['layer'])

    def _drop_selection(self):
        """The marks are going (another picture): nothing to put back."""
        self._sel, self._sel_hidden, self._sel_drag, self._sel_lasso = None, None, None, None

    def _sel_frame(self):
        """The frame's corners in label coords (tl, tr, br, bl), or None."""
        sel = self._sel
        _view, to_label = self._sel_view()
        if sel is None or to_label is None:
            return None
        b = sel['box']
        m = sel['t'] * to_label
        return [m.map(p) for p in (b.topLeft(), b.topRight(), b.bottomRight(), b.bottomLeft())]

    def _sel_part_at(self, pos):
        """'scale<i>' (corner i), 'move', 'turn' or None (far outside)."""
        frame = self._sel_frame()
        if frame is None:
            return None
        pos = QPointF(pos)
        for i, corner in enumerate(frame):
            if (corner - pos).manhattanLength() <= self._SEL_HANDLE * 2:
                return f"scale{i}"
        poly = QPolygonF(frame)
        if poly.containsPoint(pos, Qt.OddEvenFill):
            return 'move'
        # distance to the frame: near it turns, far away starts afresh
        near = min(self._dist_to_segment(pos, frame[i], frame[(i + 1) % 4]) for i in range(4))
        return 'turn' if near <= self._SEL_TURN_REACH else None

    @staticmethod
    def _dist_to_segment(p, a, b):
        ab = b - a
        length = QPointF.dotProduct(ab, ab)
        k = 0.0 if length == 0 else max(0.0, min(1.0, QPointF.dotProduct(p - a, ab) / length))
        q = a + ab * k
        return math.hypot(p.x() - q.x(), p.y() - q.y())

    def select_press(self, pos):
        if self._sel is not None and self._sel['layer'] is not self.active_layer:
            self.commit_selection()
        part = self._sel_part_at(pos) if self._sel is not None else None
        if part is None:
            # Afresh: what is there now goes in, a new lasso starts.
            self.commit_selection()
            self._sel_lasso = [QPointF(pos)]
            self.image_label.update()
            return
        start = self._to_picture(pos)
        if start is None:
            return
        sel = self._sel
        anchor = None
        b = sel['box']
        corners = (b.topLeft(), b.topRight(), b.bottomRight(), b.bottomLeft())
        if part.startswith('scale'):
            anchor = sel['t'].map(corners[(int(part[-1]) + 2) % 4])
        elif part == 'turn':
            anchor = sel['t'].map(b.center())
        self._sel_drag = (part, start, QTransform(sel['t']), anchor)

    def select_move(self, pos, buttons, modifiers=Qt.NoModifier):
        label = self.image_label
        if self._sel_lasso is not None and buttons & Qt.LeftButton:
            self._sel_lasso.append(QPointF(pos))
            label.update()
            return
        drag = self._sel_drag
        if drag is None or not buttons & Qt.LeftButton:
            part = self._sel_part_at(pos) if self._sel is not None else None
            label.setCursor(self._SEL_CURSORS.get(part) or self._cross_cursor())
            return
        now = self._to_picture(pos)
        if now is None:
            return
        part, start, t0, anchor = drag
        if part == 'move':
            step = QTransform.fromTranslate(now.x() - start.x(), now.y() - start.y())
        elif part.startswith('scale'):
            d0 = math.hypot(start.x() - anchor.x(), start.y() - anchor.y())
            d1 = math.hypot(now.x() - anchor.x(), now.y() - anchor.y())
            step = mark_transform.about(anchor, max(0.02, d1 / d0) if d0 > 1e-6 else 1.0)
        else:
            a0 = math.atan2(start.y() - anchor.y(), start.x() - anchor.x())
            a1 = math.atan2(now.y() - anchor.y(), now.x() - anchor.x())
            degrees = math.degrees(a1 - a0)
            if modifiers & Qt.ShiftModifier:
                # Shift: the frame's whole turn in 15° steps
                total = math.degrees(mark_transform.scale_and_turn(t0)[1]) + degrees
                degrees = round(total / 15.0) * 15.0 - math.degrees(mark_transform.scale_and_turn(t0)[1])
            step = mark_transform.about(anchor, 1.0, degrees)
        self._sel['t'] = t0 * step
        scale, turn = mark_transform.scale_and_turn(self._sel['t'])
        self.status.showMessage(f"⬚ {scale * 100:.0f} %, {math.degrees(turn):.0f}°")
        label.update()

    def select_release(self):
        if self._sel_lasso is not None:
            lasso, self._sel_lasso = self._sel_lasso, None
            self._start_selection(lasso)
            self.image_label.update()
            return
        self._sel_drag = None

    def select_double_click(self, pos):
        if self._sel is not None and self._sel_part_at(pos) == 'move':
            self.commit_selection()
            return True
        return False

    def paint_selection_overlay(self, painter):
        """On the label: the lasso being drawn, the selection following the
        pointer and its frame with corner handles."""
        if self._sel_lasso and len(self._sel_lasso) > 1:
            poly = QPolygonF(self._sel_lasso)
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setPen(QPen(QColor(0, 0, 0, 200), 3))
            painter.drawPolyline(poly)
            painter.setPen(QPen(QColor(255, 255, 255), 1, Qt.DashLine))
            painter.drawPolyline(poly)
        sel = self._sel
        if sel is None:
            return
        _view, to_label = self._sel_view()
        if to_label is None:
            return
        back, ok = sel['to_label'].inverted()
        if ok and sel['image'] is not None:
            # the picture made when it was taken -> picture -> moved -> the view now
            painter.save()
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            layer = sel['layer']
            painter.setOpacity(layer.opacity / 100 if layer.visible else 0.0)
            painter.setTransform(back * sel['t'] * to_label, True)
            painter.drawImage(0, 0, sel['image'])
            painter.restore()
        frame = self._sel_frame()
        if frame is None:
            return
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        poly = QPolygonF(frame + [frame[0]])
        painter.setPen(QPen(QColor(0, 0, 0, 200), 3))
        painter.drawPolyline(poly)
        painter.setPen(QPen(QColor(240, 160, 48), 1, Qt.DashLine))
        painter.drawPolyline(poly)
        h = self._SEL_HANDLE
        painter.setPen(QPen(QColor(0, 0, 0, 220), 1))
        painter.setBrush(QColor(255, 255, 255))
        for corner in frame:
            painter.drawRect(QRectF(corner.x() - h / 2, corner.y() - h / 2, h, h))
        painter.restore()

    def _can_crop(self):
        path = self.current_image
        return bool(path) and self._open_document() is None and not (
            is_video_file(path) or is_animated_image(path))

    def toggle_crop_tool(self, checked):
        if checked:
            if not self._can_crop():
                self.crop_btn.blockSignals(True)
                self.crop_btn.setChecked(False)
                self.crop_btn.blockSignals(False)
                self.status.showMessage("Crop works on still pictures", 3000)
                return
            # A slideshow would change the picture under the frame.
            self.timer_button.setChecked(False)
            self._deactivate_tools(keep='crop')
            self.crop_mode = True
            self.apply_tool_cursor()
            self.status.showMessage(
                "Crop: drag a frame, then Enter or double-click — Esc cancels")
        else:
            self._disable_crop_silent()
            self.apply_tool_cursor()

    def _disable_crop_silent(self):
        """Turn the crop tool off and drop its frame, without emitting signals."""
        self.crop_mode = False
        self._crop_drag = None
        self._set_crop_sel(None)
        btn = getattr(self, 'crop_btn', None)
        if btn is not None and btn.isChecked():
            btn.blockSignals(True)
            btn.setChecked(False)
            btn.blockSignals(False)

    def _set_crop_sel(self, sel):
        self._crop_sel = sel
        self._crop_path = self.current_image if sel is not None else None
        for shortcut in getattr(self, '_crop_shortcuts', ()):
            shortcut.setEnabled(sel is not None)
        label = getattr(self, 'image_label', None)
        if label is not None:
            label.update()

    def _crop_picture_rect(self):
        """The whole picture in label coords (QRectF), or None."""
        geometry = self._fill_input_geometry()
        if geometry is None:
            return None
        return QRectF(geometry['draw_x'], geometry['draw_y'],
                      geometry['zoomed_width'], geometry['zoomed_height'])

    def _crop_screen_rect(self):
        """The frame in label coords (QRectF), or None with no frame to show."""
        sel = self._crop_sel
        if not self.crop_mode or sel is None:
            return None
        if self._crop_path != self.current_image:      # moved to another picture
            self._set_crop_sel(None)
            return None
        pic = self._crop_picture_rect()
        if pic is None:
            return None
        return QRectF(pic.x() + sel.x() * pic.width(), pic.y() + sel.y() * pic.height(),
                      sel.width() * pic.width(), sel.height() * pic.height())

    def _crop_part_at(self, pos):
        """What a press at *pos* grabs: 'move', an edge / corner made of the
        letters l r t b, or 'new' to drag a fresh frame."""
        rect = self._crop_screen_rect()
        if rect is None:
            return 'new'
        grab = self._CROP_GRAB
        if not rect.adjusted(-grab, -grab, grab, grab).contains(pos):
            return 'new'
        part = ''
        if abs(pos.x() - rect.left()) <= grab:
            part += 'l'
        elif abs(pos.x() - rect.right()) <= grab:
            part += 'r'
        if abs(pos.y() - rect.top()) <= grab:
            part += 't'
        elif abs(pos.y() - rect.bottom()) <= grab:
            part += 'b'
        return part or 'move'

    def _crop_cursor(self, part):
        if part == 'new':
            return self._cross_cursor()
        return {'move': Qt.SizeAllCursor,
                'l': Qt.SizeHorCursor, 'r': Qt.SizeHorCursor,
                't': Qt.SizeVerCursor, 'b': Qt.SizeVerCursor,
                'lt': Qt.SizeFDiagCursor, 'rb': Qt.SizeFDiagCursor,
                'lb': Qt.SizeBDiagCursor, 'rt': Qt.SizeBDiagCursor}[part]

    def _crop_fraction(self, pos, pic):
        """*pos* as a fraction of the picture, held inside it."""
        return (min(1.0, max(0.0, (pos.x() - pic.x()) / pic.width())),
                min(1.0, max(0.0, (pos.y() - pic.y()) / pic.height())))

    def crop_press(self, pos):
        if not self._can_crop():
            self.status.showMessage("Crop works on still pictures", 3000)
            return
        pic = self._crop_picture_rect()
        if pic is None or pic.isEmpty():
            return
        part = self._crop_part_at(pos)
        if part == 'new':
            x, y = self._crop_fraction(pos, pic)
            self._set_crop_sel(QRectF(x, y, 0, 0))
        self._crop_drag = (part, QRectF(self._crop_sel), pos)

    def crop_move(self, pos):
        if self._crop_drag is None:
            self.image_label.setCursor(self._crop_cursor(self._crop_part_at(pos)))
            return
        pic = self._crop_picture_rect()
        if pic is None or pic.isEmpty():
            return
        part, start, press = self._crop_drag
        x, y = self._crop_fraction(pos, pic)
        if part == 'new':
            sel = QRectF(QPointF(start.x(), start.y()), QPointF(x, y)).normalized()
        elif part == 'move':
            dx = (pos.x() - press.x()) / pic.width()
            dy = (pos.y() - press.y()) / pic.height()
            sel = QRectF(start)
            sel.moveTo(min(1.0 - start.width(), max(0.0, start.x() + dx)),
                       min(1.0 - start.height(), max(0.0, start.y() + dy)))
        else:
            sel = QRectF(start)
            if 'l' in part:
                sel.setLeft(x)
            elif 'r' in part:
                sel.setRight(x)
            if 't' in part:
                sel.setTop(y)
            elif 'b' in part:
                sel.setBottom(y)
            sel = sel.normalized()
        self._set_crop_sel(sel)

    def crop_release(self):
        self._crop_drag = None
        rect = self._crop_screen_rect()
        if rect is None:
            return
        if rect.width() < 3 or rect.height() < 3:       # a click, not a frame
            self._set_crop_sel(None)
            return
        size = self._crop_output_size()
        self.status.showMessage(
            f"Crop: {size[0]}×{size[1]} — Enter or double-click to cut, "
            "drag the frame to adjust, Esc cancels")

    def _crop_full_size(self):
        """The file's real size, as the picture is shown (rotation applied)."""
        size = QImageReader(self.current_image).size()
        if not size.isValid():
            size = self.original_pixmap.size() if self.rotation_angle % 180 == 0 \
                else self.original_pixmap.size().transposed()
        return size.transposed() if self.rotation_angle % 180 == 90 else size

    def _crop_output_size(self):
        full = self._crop_full_size()
        sel = self._crop_sel
        return (max(1, round(sel.width() * full.width())),
                max(1, round(sel.height() * full.height())))

    def _crop_file_box(self, sel):
        """The frame as (left, top, right, bottom) fractions of the file:
        undoes the rotation, then the flips (the inverse of the display)."""
        def to_file(u, v):
            if self.rotation_angle == 90:
                u, v = v, 1.0 - u
            elif self.rotation_angle == 180:
                u, v = 1.0 - u, 1.0 - v
            elif self.rotation_angle == 270:
                u, v = 1.0 - v, u
            return (1.0 - u if self.flipped_h else u,
                    1.0 - v if self.flipped_v else v)
        ax, ay = to_file(sel.left(), sel.top())
        bx, by = to_file(sel.right(), sel.bottom())
        return min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)

    def _burn_marks(self, pixmap, sel):
        """Marks on the cropped *pixmap*, at the size and place they have on
        screen (a pen's width is in screen pixels)."""
        full = self._crop_full_size()
        reference = self.original_pixmap.size()     # the space marks map from
        pic = self._crop_picture_rect()
        full_scale = full.width() / reference.width()
        view_scale = pic.width() / reference.width()
        zoom = full_scale / view_scale
        left, top = round(sel.x() * full.width()), round(sel.y() * full.height())

        marked = pixmap.copy()
        painter = QPainter(marked)
        painter.scale(zoom, zoom)
        painter.translate(-left / zoom, -top / zoom)
        self._paint_marks(painter, int(pic.width()), int(pic.height()),
                          reference, view_scale, view_scale)
        painter.end()
        return marked

    def apply_crop(self):
        """Cut the framed area out into a new picture and show it."""
        sel = self._crop_sel
        path = self.current_image
        if not self.crop_mode or sel is None or self._crop_path != path or sel.isEmpty():
            return
        image = read_image_region(path, *self._crop_file_box(sel))
        if image.isNull():
            self.status.showMessage("Crop failed: could not read the picture")
            return
        if self.flipped_h:
            image = image.transformed(QTransform().scale(-1, 1))
        if self.flipped_v:
            image = image.transformed(QTransform().scale(1, -1))
        if self.rotation_angle:
            image = image.transformed(QTransform().rotate(self.rotation_angle))
        pixmap = QPixmap.fromImage(image)
        if self.lines_visible and self.has_marks():
            pixmap = self._burn_marks(pixmap, sel)

        # JPEG stays JPEG (saved as .jpg, whatever it was called: .jfif,
        # .jpe ...); PNG for the rest, so nothing else loses quality.
        source_ext = os.path.splitext(path)[1].lower()
        is_jpeg = source_ext in JPEG_EXTENSIONS
        base = os.path.splitext(os.path.basename(path))[0]
        out_path = self._unique_download_path(f"{base}_crop", ".jpg" if is_jpeg else ".png")
        if not pixmap.save(out_path, "JPG" if is_jpeg else "PNG", 95 if is_jpeg else -1):
            self.status.showMessage("Crop failed: could not write to Downloads")
            return

        # Orientation is in the new file now and must not be applied twice.
        self._disable_crop_silent()
        self.apply_tool_cursor()
        self.rotation_angle = 0
        self.flipped_h = self.flipped_v = False
        for btn in (getattr(self, 'flip_h_btn', None), getattr(self, 'flip_v_btn', None)):
            if btn is not None:
                btn.setChecked(False)
        self.image_label.reset_zoom()
        self._insert_canvas_into_playlist(out_path)
        self._sync_line_tools_state()
        self.status.showMessage(
            f"Cropped to {pixmap.width()}×{pixmap.height()} — saved to Downloads: "
            f"{os.path.basename(out_path)} (← back to the original)")
