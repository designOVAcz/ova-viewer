"""The effect library: the picture through every look, to pick one by eye.

A grid laid over the whole canvas, with the mouse of the folder's thumbnail
grid:

    click                    the look framed big, over the whole grid
                             (click again: back to the grid)
    double-click / Enter     the look used on the picture, back to it
    wheel                    scrolls (framed: the next / previous look)
    Ctrl + wheel             the previews bigger / smaller, around the pointer
    right button + wheel     the same
    right / middle drag      pans
    arrows                   the next / previous look, framed
    Esc                      out of the framed look, then back to the picture

S, M and L are three sizes to jump to. "Save this look" keeps the effects as
they are set now under a name; a right-click on one of your own deletes it.
A pure view: the main window makes the previews and applies the choice.

Signals:
    chosen(int)             a look to use (its index in the tiles given)
    framed(int)             a look framed: a big preview of it is wanted
    save_requested()        "Save this look" clicked
    delete_requested(int)   "Delete" picked on one of the user's own
    closed()                the close button, or Esc
    size_changed(int)       the previews' size changed (px)
"""
import time

from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
                               QToolButton, QScrollArea, QMenu, QFrame, QApplication)
from PySide6.QtCore import Qt, Signal, QSize, QEvent, QRect
from PySide6.QtGui import QPixmap, QColor, QIcon, QPainter, QFont

from random_image_viewer import look

ZOOM_STEP = 1.15


class _Framed(QWidget):
    """One look big, over the grid."""

    def __init__(self, owner):
        super().__init__(owner)
        self._owner = owner
        self.pix = None
        self.name = ""
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.hide()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#1e1f22"))
        box = self.rect().adjusted(8, 8, -8, -34)
        if self.pix is not None and not self.pix.isNull() and box.width() > 0 and box.height() > 0:
            ratio = self.devicePixelRatioF()
            shown = self.pix.scaled(round(box.width() * ratio), round(box.height() * ratio),
                                    Qt.KeepAspectRatio, Qt.SmoothTransformation)
            shown.setDevicePixelRatio(ratio)
            size = shown.deviceIndependentSize()
            p.drawPixmap(int(box.x() + (box.width() - size.width()) / 2),
                         int(box.y() + (box.height() - size.height()) / 2), shown)
        font = QFont(self.font())
        font.setPixelSize(15)
        p.setFont(font)
        p.setPen(QColor("#d8d8d8"))
        p.drawText(QRect(0, self.height() - 30, self.width(), 26), Qt.AlignCenter,
                   self.name + "    \u00b7    double-click or Enter uses it")
        p.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._owner._framed_pressed()
        event.accept()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._owner._framed_pressed()
        event.accept()

    def wheelEvent(self, event):
        dy = event.angleDelta().y()
        if dy:
            self._owner.step(-1 if dy > 0 else 1)
        event.accept()


class EffectLibraryWindow(QWidget):
    chosen = Signal(int)
    framed = Signal(int)
    save_requested = Signal()
    delete_requested = Signal(int)
    closed = Signal()
    size_changed = Signal(int)
    source_changed = Signal(bool)       # Studio: previews of the canvas (True) or of the reference
    layer_changed = Signal(bool)        # "As a layer": a look used is laid as a new layer (True) or set as the effects

    # the box a preview is fitted in (px): the three sizes to jump to
    SIZES = {'small': 220, 'medium': 360, 'large': 520}
    SMALLEST = 140
    THUMB = 520
    NAME = 22               # px, the name's row under it
    GAP = 8                 # px between tiles
    COLUMNS = 1             # as many as the width has room for (see _columns_for)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("fxLibBg")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet("#fxLibBg { background-color: #1e1f22; }")
        self.setFocusPolicy(Qt.StrongFocus)
        self._buttons = []
        self._own = []
        self._tiles = []
        self._pix = []
        self._names = []
        self._size_btns = {}
        self._tracked = None
        self._current = -1
        self._pan = None            # a right / middle drag under way
        self._framed_index = -1
        self._framed_at = 0.0       # when a look was framed / stepped out of
        self._left_index = -1       # the look just stepped out of (a double-click uses it)

        inner = QVBoxLayout(self)
        inner.setContentsMargins(12, 8, 8, 8)
        inner.setSpacing(6)

        header = QHBoxLayout()
        header.setSpacing(6)
        self._header = QLabel("Effect library")
        self._header.setStyleSheet("QLabel { color: #c8c8c8; font-size: 11pt; font-weight: bold;"
                                   " padding: 2px 4px; background: transparent; }")
        header.addWidget(self._header, 0)
        self._note = QLabel("Click: see it big  \u00b7  double-click: use it  \u00b7  Ctrl + wheel: size"
                            "  \u00b7  right drag: pan  \u00b7  Esc: back")
        self._note.setStyleSheet("QLabel { color: #9aa0a6; font-size: 8pt; background: transparent; }")
        header.addWidget(self._note, 1)
        plain = ("QToolButton { color: #d0d0d0; background: #34363a; border: 1px solid #4a4d50;"
                 " border-radius: 3px; padding: 2px 8px; font-size: 9pt; }"
                 "QToolButton:hover { background: #4a4d50; }"
                 "QToolButton:checked { background: #5a5d61; color: #fff; }")
        for key, text in (('small', 'S'), ('medium', 'M'), ('large', 'L')):
            b = QToolButton()
            b.setText(text)
            b.setCheckable(True)
            b.setChecked(self.SIZES[key] == self.THUMB)
            b.setFixedWidth(26)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setToolTip("Previews: " + key + " (Ctrl + wheel for any size)")
            b.setStyleSheet(plain.replace("padding: 2px 8px", "padding: 2px 0px"))
            b.clicked.connect(lambda _c=False, k=key: self._size_picked(k))
            self._size_btns[key] = b
            header.addWidget(b, 0)
        # Studio: which half the previews show (hidden outside Studio)
        self._source_btns = {}
        for on_canvas, text, tip in ((True, "Canvas", "Previews of your canvas: the painting through each look"),
                                     (False, "Reference", "Previews of the reference picture through each look")):
            b = QToolButton()
            b.setText(text)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setToolTip(tip)
            b.setStyleSheet(plain)
            b.clicked.connect(lambda _c=False, on=on_canvas: self._source_picked(on))
            b.hide()
            self._source_btns[on_canvas] = b
            header.addWidget(b, 0)
        layer = QToolButton()
        layer.setText("As a layer")
        layer.setCheckable(True)
        layer.setCursor(Qt.PointingHandCursor)
        layer.setFocusPolicy(Qt.NoFocus)
        layer.setToolTip("A look you use is laid as a new layer - what the previews show, through the look, "
                         "at full size - and the effects stay as they are. Its opacity, blend and eye are "
                         "in Layers; undo takes it off. Off: the look is set as the effects over the view")
        layer.setStyleSheet(plain)
        layer.clicked.connect(lambda on: self.layer_changed.emit(bool(on)))
        self._layer_btn = layer
        header.addWidget(layer, 0)
        save = QToolButton()
        save.setText("\uff0b Save this look")
        save.setToolTip("Keep the effects as they are set now under a name - it joins the library")
        save.setCursor(Qt.PointingHandCursor)
        save.setFocusPolicy(Qt.NoFocus)
        save.setStyleSheet(plain)
        save.clicked.connect(self.save_requested.emit)
        self._save_btn = save
        header.addWidget(save, 0)
        close = QToolButton()
        close.setText("\u2715")
        close.setFixedSize(22, 22)
        close.setToolTip("Back to the picture (Esc)")
        close.setFocusPolicy(Qt.NoFocus)
        close.setStyleSheet("QToolButton { color: #c8c8c8; background: transparent; border: none;"
                            " font-weight: bold; font-size: 10pt; padding: 0px; }"
                            "QToolButton:hover { color: #fff; background: #c54040; border-radius: 3px; }")
        close.clicked.connect(self._on_close)
        header.addWidget(close, 0)
        inner.addLayout(header)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setFocusPolicy(Qt.NoFocus)
        self._scroll.setStyleSheet("QScrollArea { background: transparent; }")
        self._body = QWidget()
        self._body.setStyleSheet("background: transparent;")
        self._grid = QGridLayout(self._body)
        self._grid.setContentsMargins(0, 0, 8, 0)
        self._grid.setSpacing(self.GAP)
        self._scroll.setWidget(self._body)
        inner.addWidget(self._scroll, 1)
        # (the mouse of the folder's grid: taken before the tiles and the list get it)
        self._body.installEventFilter(self)
        self._scroll.viewport().installEventFilter(self)

        self._frame = _Framed(self)

    # -- over the canvas ----------------------------------------------------

    def track(self, widget):
        """Keep this grid laid exactly over *widget* (the image canvas)."""
        self._tracked = widget
        widget.installEventFilter(self)
        self.setGeometry(widget.geometry())

    def eventFilter(self, obj, event):
        kind = event.type()
        if obj is self._tracked:
            if kind in (QEvent.Resize, QEvent.Move):
                self.setGeometry(obj.geometry())
            return False
        if kind == QEvent.Wheel:
            return self._wheel(event)
        if kind == QEvent.MouseButtonPress:
            self.setFocus()
        if kind == QEvent.MouseButtonPress and event.button() in (Qt.RightButton, Qt.MiddleButton):
            self._pan = {'y': event.globalPosition().y(), 'at': self._scroll.verticalScrollBar().value(),
                         'moved': False, 'wheeled': False}
            return True
        if kind == QEvent.MouseMove and self._pan is not None:
            if event.buttons() & (Qt.RightButton | Qt.MiddleButton):
                dy = event.globalPosition().y() - self._pan['y']
                if abs(dy) > 4:
                    self._pan['moved'] = True
                if self._pan['moved']:
                    self._scroll.verticalScrollBar().setValue(int(self._pan['at'] - dy))
                return True
            self._pan = None
            return False
        if kind == QEvent.MouseButtonRelease and event.button() in (Qt.RightButton, Qt.MiddleButton):
            pan, self._pan = self._pan, None
            if (pan is not None and event.button() == Qt.RightButton
                    and not pan['moved'] and not pan['wheeled']):
                self._own_menu_at(event.globalPosition().toPoint())
            return True
        if kind == QEvent.ContextMenu:
            return True         # (the right button pans and sizes here; the menu comes on a plain click)
        return False

    def _wheel(self, event):
        """Ctrl, or the right button held: the previews' size, around the
        pointer. Otherwise the list scrolls as it does."""
        if not (event.buttons() & Qt.RightButton or event.modifiers() & Qt.ControlModifier):
            return False
        if self._pan is not None:
            self._pan['wheeled'] = True
        dy = event.angleDelta().y()
        if dy:
            self.zoom_at(ZOOM_STEP ** (dy / 120), event.globalPosition().toPoint())
        return True

    def _columns_for(self, width):
        room = width - 12 - 8 - 8 - 18          # the margins and the scroll bar
        return max(1, (room + self.GAP) // (self.THUMB + 10 + self.GAP))

    def _biggest(self):
        return max(self.SMALLEST, self.width() - 12 - 8 - 8 - 18 - 10)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._frame.setGeometry(self._scroll.geometry())
        if self._tiles and self._columns_for(event.size().width()) != self.COLUMNS:
            self._relayout()

    def showEvent(self, event):
        super().showEvent(event)
        self._frame.setGeometry(self._scroll.geometry())

    _KEYS = (Qt.Key_Escape, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space,
             Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down)

    def event(self, event):
        # (the window's own shortcuts - next picture, play - would take these keys first)
        if event.type() == QEvent.ShortcutOverride and event.key() in self._KEYS:
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key_Escape:
            self.escape()
        elif key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            index = self._framed_index if self._framed_index >= 0 else self.current()
            if index >= 0:
                self.use(index)
        elif key in (Qt.Key_Left, Qt.Key_Up):
            self.step(-1)
        elif key in (Qt.Key_Right, Qt.Key_Down):
            self.step(1)
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def escape(self):
        """Esc: out of the framed look, or back to the picture."""
        if self._framed_index >= 0:
            self.unframe()
        else:
            self._on_close()

    # -- the previews' size -------------------------------------------------

    def thumb(self):
        return self.THUMB

    def set_thumb_size(self, px, around=None):
        """The previews' box, *px* wide. The tiles are laid out again with
        the previews they already have; *around* (a global point) keeps the
        tile under it where it is."""
        try:
            px = int(px)
        except (TypeError, ValueError):
            return
        px = max(self.SMALLEST, min(self._biggest() if self.width() > 400 else 4000, px))
        anchor = self._anchor(around) if around is not None else None
        changed = px != self.THUMB
        self.THUMB = px
        for key, b in self._size_btns.items():
            b.setChecked(self.SIZES[key] == px)
        if changed:
            self._relayout()
            if anchor is not None:
                self._to_anchor(anchor)

    def set_canvas_choice(self, shown, on_canvas):
        """Studio's Canvas | Reference buttons: there or not, and which is in."""
        for key, b in self._source_btns.items():
            b.setVisible(bool(shown))
            b.setChecked(key == bool(on_canvas))

    def set_as_layer(self, on):
        """The "As a layer" button in or out, without a signal."""
        self._layer_btn.blockSignals(True)
        self._layer_btn.setChecked(bool(on))
        self._layer_btn.blockSignals(False)

    def as_layer(self):
        return self._layer_btn.isChecked()

    def _source_picked(self, on_canvas):
        for key, b in self._source_btns.items():    # (a click on the one in use leaves it marked)
            b.setChecked(key == on_canvas)
        self.source_changed.emit(bool(on_canvas))

    def set_size(self, name):
        """One of the three sizes: 'small', 'medium' or 'large'."""
        if name in self.SIZES:
            self.set_thumb_size(self.SIZES[name])

    def zoom_at(self, factor, around=None):
        before = self.THUMB
        self.set_thumb_size(round(self.THUMB * factor), around)
        if self.THUMB != before:
            self.size_changed.emit(self.THUMB)

    def _size_picked(self, name):
        before = self.THUMB
        self.set_size(name)
        for key, b in self._size_btns.items():      # (a click on the one in use leaves it marked)
            b.setChecked(self.SIZES[key] == self.THUMB)
        if self.THUMB != before:
            self.size_changed.emit(self.THUMB)

    def _anchor(self, point):
        """(tile, how far down it the point is 0..1, the point's y in the list's window)."""
        for k, b in enumerate(self._buttons):
            local = b.mapFromGlobal(point)
            if b.rect().contains(local):
                return (k, local.y() / max(1, b.height()),
                        self._scroll.viewport().mapFromGlobal(point).y())
        return None

    def _to_anchor(self, anchor):
        k, part, y = anchor
        if not (0 <= k < len(self._buttons)):
            return
        self._grid.activate()
        self._body.adjustSize()
        b = self._buttons[k]
        self._scroll.verticalScrollBar().setValue(int(b.y() + part * b.height() - y))

    def _relayout(self):
        if not self._tiles:
            return
        pix = list(self._pix)
        current = self._current
        self.set_tiles(self._tiles, current if current >= 0 else None, keep_frame=True)
        for k, one in enumerate(pix):
            if one is not None:
                self.set_thumb(k, one)

    # -- the tiles ----------------------------------------------------------

    def set_tiles(self, tiles, current=None, keep_frame=False):
        """*tiles*: [(group, name, own)] in order - a new *group* starts a
        titled row; *own* marks the user's (they can be deleted). Previews
        come one by one after (set_thumb). *current*: the tile in use."""
        if not keep_frame:
            self.unframe()
        for old_row in range(self._grid.rowCount()):
            self._grid.setRowMinimumHeight(old_row, 0)
            self._grid.setRowStretch(old_row, 0)
        for old_col in range(self._grid.columnCount()):
            self._grid.setColumnStretch(old_col, 0)
        while self._grid.count():
            item = self._grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.removeEventFilter(self)
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._buttons, self._own = [], []
        self._current = -1 if current is None else current
        self._tiles = list(tiles)
        self._pix = [None] * len(self._tiles)
        self._names = [name for _g, name, _own in tiles]
        self.COLUMNS = self._columns_for(self.width())
        tile_h = self.THUMB * 3 // 4 + self.NAME + 10
        row, col, group = 0, 0, None
        for i, (g, name, own) in enumerate(tiles):
            if g != group:
                group = g
                if col:
                    row, col = row + 1, 0
                title = QLabel(g)
                title.setStyleSheet("QLabel { color: " + look.highlight() + "; font-size: 10pt;"
                                    " font-weight: bold; padding: 6px 2px 0px 2px; background: transparent; }")
                self._grid.addWidget(title, row, 0, 1, self.COLUMNS + 1)
                row += 1
            b = QToolButton()
            tile = self._tile(None, name)
            b.setIcon(QIcon(tile))
            b.setIconSize(tile.deviceIndependentSize().toSize())
            b.setToolTip(name + (" (yours - right-click to delete)" if own else ""))
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCheckable(True)
            b.setChecked(i == current)
            b.setFixedSize(self.THUMB + 10, tile_h)     # (or the list squeezes it)
            b.setStyleSheet("QToolButton { color: #c8c8c8; font-size: 8pt; background: #222;"
                            " border: 2px solid #34363a; border-radius: 4px; padding: 1px; }"
                            "QToolButton:hover { border: 2px solid " + look.highlight() + "; }"
                            "QToolButton:checked { border: 2px solid #7aa2ff; }")
            b.clicked.connect(lambda _c=False, k=i: self._pick(k))
            b.installEventFilter(self)
            self._grid.addWidget(b, row, col)
            # (the app's style gives every button a minimum of its own, and the list
            # then squeezes the tiles to it: the row holds the height instead)
            self._grid.setRowMinimumHeight(row, tile_h)
            self._buttons.append(b)
            self._own.append(bool(own))
            col += 1
            if col == self.COLUMNS:
                row, col = row + 1, 0
        self._grid.setRowStretch(row + 1, 1)
        self._grid.setColumnStretch(self.COLUMNS, 1)    # the tiles stay to the left

    def _tile(self, pixmap, name):
        """A tile's picture: the preview (a dark box until it comes) in the
        middle of its place, the name under it. Made at the screen's own
        pixel ratio - an icon is never drawn bigger than its pixels."""
        ratio = self.devicePixelRatioF()
        w, h = self.THUMB, self.THUMB * 3 // 4
        out = QPixmap(QSize(round(w * ratio), round((h + self.NAME) * ratio)))
        out.setDevicePixelRatio(ratio)
        out.fill(QColor("#222"))
        p = QPainter(out)
        if pixmap is not None and not pixmap.isNull():
            thumb = pixmap.scaled(round(w * ratio), round(h * ratio), Qt.KeepAspectRatio,
                                  Qt.SmoothTransformation)
            thumb.setDevicePixelRatio(ratio)
            size = thumb.deviceIndependentSize()
            p.drawPixmap(int((w - size.width()) / 2), int((h - size.height()) / 2), thumb)
        font = QFont(self.font())
        font.setPixelSize(11 if self.THUMB < 200 else 13)
        p.setFont(font)
        p.setPen(QColor("#c8c8c8"))
        text = p.fontMetrics().elidedText(name, Qt.ElideRight, w - 4)
        p.drawText(0, h, w, self.NAME, Qt.AlignCenter, text)
        p.end()
        return out

    def set_thumb(self, index, pixmap):
        if 0 <= index < len(self._buttons) and pixmap is not None and not pixmap.isNull():
            self._pix[index] = pixmap
            tile = self._tile(pixmap, self._names[index])
            self._buttons[index].setIcon(QIcon(tile))
            self._buttons[index].setIconSize(tile.deviceIndependentSize().toSize())
            if index == self._framed_index and self._frame.pix is None:
                self._frame.pix = pixmap
                self._frame.update()

    def set_current(self, index):
        self._current = -1 if index is None else index
        for k, b in enumerate(self._buttons):
            b.setChecked(k == index)

    def current(self):
        return self._current

    def count(self):
        return len(self._buttons)

    # -- one look big -------------------------------------------------------

    def framed_index(self):
        return self._framed_index

    def frame(self, index):
        """The look *index* big over the grid: its preview at once, a sharp
        one when the main window has made it (set_framed)."""
        if not (0 <= index < len(self._buttons)):
            return
        self.setFocus()             # (the keys are this grid's while it is up)
        self._left_index = -1
        self._framed_index = index
        self._framed_at = time.monotonic()
        self._frame.pix = self._pix[index]
        self._frame.name = self._names[index]
        self._frame.setGeometry(self._scroll.geometry())
        self._frame.show()
        self._frame.raise_()
        self._frame.update()
        self.framed.emit(index)

    def set_framed(self, index, pixmap):
        if index == self._framed_index and pixmap is not None and not pixmap.isNull():
            self._frame.pix = pixmap
            self._frame.update()

    def unframe(self):
        self._left_index = -1
        self._framed_index = -1
        self._frame.hide()
        self._frame.pix = None

    def step(self, by):
        """The next / previous look framed (from the one in use, when none is)."""
        n = len(self._buttons)
        if not n:
            return
        at = self._framed_index if self._framed_index >= 0 else max(0, self.current()) - (by > 0)
        self.frame(max(0, min(n - 1, at + by)))

    def use(self, index):
        """This look on the picture."""
        if 0 <= index < len(self._buttons):
            self.unframe()
            self._left_index = -1
            self.set_current(index)
            self.chosen.emit(index)

    def _soon(self):
        """Within a double-click of the last framing / stepping out."""
        return time.monotonic() - self._framed_at < QApplication.doubleClickInterval() / 1000 + 0.15

    def _framed_pressed(self):
        # the second click of a double-click on a tile lands here: it uses the look
        if self._soon():
            self.use(self._framed_index)
        else:
            left = self._framed_index
            self.unframe()
            # (a second click right after this one makes a double-click: it uses this look)
            self._left_index, self._framed_at = left, time.monotonic()

    def _pick(self, index):
        self.set_current(self._current)         # (a click frames: the mark stays on the look in use)
        if self._left_index >= 0 and self._soon():
            # the second click of a double-click on the framed look: the grid is
            # back under the pointer, but that look was meant
            self.use(self._left_index)
            return
        self.frame(index)

    def _own_menu_at(self, point):
        for k, b in enumerate(self._buttons):
            if self._own[k] and b.rect().contains(b.mapFromGlobal(point)):
                menu = QMenu(self)
                menu.addAction("Delete this look", lambda k=k: self.delete_requested.emit(k))
                menu.exec(point)
                return

    def _on_close(self):
        self.unframe()
        self.hide()
        self.closed.emit()
