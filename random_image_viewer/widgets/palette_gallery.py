"""🍭 Random palettes: the picture in a few random colour rules, to pick from.

A small frameless, draggable, always-on-top panel like the effect panels: a
grid of previews - the picture as 🍭 Color Rules would turn it, each in
another harmony / variant, with its palette as a strip under it. Click one to
use it; 🎲 deals a new batch. A pure view: the main window makes the
previews and applies the choice.

Signals:
    chosen(int)     — a preview clicked (its index in the batch)
    reroll()        — 🎲 New palettes clicked
    closed()        — ✕ clicked
"""

from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
                               QToolButton, QSizePolicy)
from PySide6.QtCore import Qt, Signal, QSize
from PySide6.QtGui import QPixmap, QPainter, QColor, QIcon

from random_image_viewer.widgets.title_drag import on_title_row
from random_image_viewer import look


class PaletteGallery(QWidget):
    chosen = Signal(int)
    reroll = Signal()
    closed = Signal()

    COLUMNS = 3
    THUMB = 150         # px, the longer side of a preview
    STRIP = 12          # px, the palette strip under it

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle("Random palettes")
        self._drag_offset = None
        self._buttons = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        bg = QWidget(self)
        bg.setObjectName("galleryBg")
        bg.setStyleSheet("#galleryBg { background-color: #2b2d30; border: 1px solid #4a4d50;"
                         " border-radius: 8px; }")
        outer.addWidget(bg)
        inner = QVBoxLayout(bg)
        inner.setContentsMargins(10, 6, 10, 10)
        inner.setSpacing(6)

        header = QHBoxLayout()
        self._header = QLabel("\U0001f36d Random palettes")
        self._header.setStyleSheet("QLabel { color: #c8c8c8; font-size: 10pt; font-weight: bold;"
                                   " padding: 2px 4px; background: transparent; }")
        self._header.setCursor(Qt.SizeAllCursor)
        self._header.setToolTip("Drag to move")
        header.addWidget(self._header, 1)
        close = QToolButton()
        close.setText("✕")
        close.setFixedSize(18, 18)
        close.setToolTip("Close")
        close.setStyleSheet("QToolButton { color: #c8c8c8; background: transparent; border: none;"
                            " font-weight: bold; font-size: 10pt; padding: 0px; }"
                            "QToolButton:hover { color: #fff; background: #c54040; border-radius: 3px; }")
        close.clicked.connect(self._on_close)
        header.addWidget(close, 0)
        inner.addLayout(header)

        self._grid = QGridLayout()
        self._grid.setSpacing(6)
        inner.addLayout(self._grid)

        self._note = QLabel("")
        self._note.setStyleSheet("QLabel { color: #9aa0a6; font-size: 8pt; background: transparent; }")
        self._note.setWordWrap(True)
        inner.addWidget(self._note)

        footer = QHBoxLayout()
        self._only_btn = QToolButton()
        self._only_btn.setText("\U0001f3a8 Palettes only")
        self._only_btn.setCheckable(True)
        self._only_btn.setToolTip("Show just the palettes - wide strips of their colours, no pictures")
        self._only_btn.setCursor(Qt.PointingHandCursor)
        self._only_btn.setStyleSheet(
            "QToolButton { color: #d0d0d0; background: #34363a; border: 1px solid #4a4d50;"
            " border-radius: 3px; padding: 2px 8px; font-size: 9pt; }"
            "QToolButton:hover { background: #4a4d50; }"
            "QToolButton:checked { background: #4a4d50; border: 1px solid #7aa2ff; }")
        self._only_btn.toggled.connect(lambda _on: self._rebuild())
        footer.addWidget(self._only_btn, 0)
        footer.addStretch(1)
        again = QToolButton()
        again.setText("\U0001f3b2 New palettes")
        again.setToolTip("Deal a new batch of random palettes")
        again.setCursor(Qt.PointingHandCursor)
        again.setStyleSheet("QToolButton { color: #d0d0d0; background: #34363a; border: 1px solid #4a4d50;"
                            " border-radius: 3px; padding: 2px 8px; font-size: 9pt; }"
                            "QToolButton:hover { background: #4a4d50; }")
        again.clicked.connect(self.reroll.emit)
        footer.addWidget(again, 0)
        inner.addLayout(footer)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def set_previews(self, previews, current=None):
        """*previews*: [(QPixmap, [hex, ...] the palette, label)]; *current*:
        the index of the one in use (outlined), or None."""
        self._previews, self._current = list(previews), current
        self._rebuild()

    def palettes_only(self):
        return self._only_btn.isChecked()

    def _rebuild(self):
        """The grid again: pictures with their strips, or the palettes alone."""
        previews = getattr(self, '_previews', [])
        current = getattr(self, '_current', None)
        only = self._only_btn.isChecked()
        for b in self._buttons:
            self._grid.removeWidget(b)
            b.setParent(None)
            b.deleteLater()
        self._buttons = []
        columns = 1 if only else self.COLUMNS
        for i, (pixmap, colours, label) in enumerate(previews):
            icon = self._palette_strip(colours) if only else self._with_strip(pixmap, colours)
            b = QToolButton()
            b.setIcon(QIcon(icon))
            b.setIconSize(icon.size())
            b.setToolTip(f"{label} — click to use it")
            b.setCursor(Qt.PointingHandCursor)
            b.setCheckable(True)
            b.setChecked(i == current)
            b.setStyleSheet("QToolButton { background: #222; border: 2px solid #34363a; border-radius: 4px;"
                            " padding: 1px; }"
                            "QToolButton:hover { border: 2px solid " + look.highlight() + "; }"
                            "QToolButton:checked { border: 2px solid #7aa2ff; }")
            b.clicked.connect(lambda _c=False, k=i: self._pick(k))
            self._grid.addWidget(b, i // columns, i % columns)
            self._buttons.append(b)
        self._note.setText("Click a palette to use it on the picture - its colours, dark to light."
                           if only else
                           "Click a preview to use it on the picture. The palette strip under each: "
                           "its colours, dark to light.")
        # (the old buttons go only once the event loop has run: fitted then,
        # so the panel grows or shrinks to the new grid)
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self._fit)

    def _fit(self):
        lay = self.layout()
        if lay is not None:
            lay.activate()
        self.resize(self.sizeHint())

    def _pick(self, index):
        self._current = index
        for k, b in enumerate(self._buttons):
            b.setChecked(k == index)
        self.chosen.emit(index)

    PALETTE_W = 320
    PALETTE_H = 30

    def _palette_strip(self, colours):
        """A palette alone: its colours side by side, a hair apart."""
        w, h = self.PALETTE_W, self.PALETTE_H
        out = QPixmap(QSize(w, h))
        out.fill(QColor("#222"))
        p = QPainter(out)
        n = max(1, len(colours))
        for i, c in enumerate(colours):
            x0, x1 = round(i * w / n), round((i + 1) * w / n)
            p.fillRect(x0 + (1 if i else 0), 0, x1 - x0 - (1 if i else 0), h, QColor(c))
        p.end()
        return out

    def _with_strip(self, pixmap, colours):
        """The preview with its palette as a strip of swatches under it."""
        thumb = pixmap.scaled(self.THUMB, self.THUMB, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        w, h = thumb.width(), thumb.height()
        out = QPixmap(QSize(w, h + 2 + self.STRIP))
        out.fill(QColor("#222"))
        p = QPainter(out)
        p.drawPixmap(0, 0, thumb)
        n = max(1, len(colours))
        for i, c in enumerate(colours):
            x0, x1 = round(i * w / n), round((i + 1) * w / n)
            p.fillRect(x0, h + 2, x1 - x0, self.STRIP, QColor(c))
        p.end()
        return out

    def _on_close(self):
        self.closed.emit()
        self.hide()

    # dragging by the title row
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_offset = (event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                                 if on_title_row(self, self._header, event) else None)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and (event.buttons() & Qt.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_offset = None
            event.accept()
        else:
            super().mouseReleaseEvent(event)
