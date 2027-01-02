"""🎮 The canvas drawn on the graphics card while the view moves.

Zooming or panning, the picture and each layer's own image (see
RandomImageViewer._layer_canvas) are drawn here through OpenGL: the images
go to the graphics card once (again only when they change) and every step
of a zoom or pan is just drawing them at the new size - a fraction of a
millisecond, whole, with nothing to wait for, as in a paint program. The
plain canvas takes over again once the view rests or a stroke starts.

It is a window of its own, frameless, laid exactly over the canvas and
transparent to input - the mouse, wheel and pen go straight through to the
canvas under it. (As a widget inside the main window, its OpenGL made Qt
draw the whole window through OpenGL, and every dab of a stroke cost a
full-window composition: painting ran at half speed.) The tool panels lying
on the canvas are drawn over it as they look (grabbed once per zoom).
"""

import math

from PySide6.QtCore import QSize, QEvent, QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QPainter, QRegion, QTransform
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QWidget

from random_image_viewer.drawing.paint_amount import FURROW_GLSL, FURROW_AT_GLSL, HAIRS


GpuView_PUSHED_PAINT_FN = """
        // the paint pushed onto a place (plough field 1: colour x amount, amount) as
        // paint laid over it: premultiplied, covering once it is a little thick
        vec4 pushedPaint(vec4 pc) {
            float P = max(pc.a, 0.0);
            if (P < 0.0005) return vec4(0.0);
            float cov = smoothstep(0.004, 0.06, P);
            return vec4(clamp(pc.rgb / P, 0.0, 1.0) * cov, cov);
        }
"""


class GpuView(QOpenGLWidget):
    passes_input = True     # the canvas under it gets the mouse and pen (see ImageLabel)

    def __init__(self, window, canvas, embedded=False):
        # *embedded*: the canvas itself, a child widget of it inside the main
        # window (the GPU canvas while painting) - the pen goes straight to
        # the canvas, its panels lie over it as they are, and Qt draws a
        # frame per screen refresh. Else a window of its own laid over the
        # canvas (zoom / pan on the plain canvas): no Qt parent - made with
        # the main window as parent it left every stroke on the plain canvas
        # after it about twice as slow; it belongs to the main window through
        # Windows only (owner, see _own).
        self.embedded = embedded
        if embedded:
            super().__init__(canvas)
        else:
            super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowTransparentForInput
                             | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self._owner = window
        self._owned = False
        self._canvas = canvas
        # The last frame kept between paints: a pen move redraws only the
        # piece it changed (see update_area) - drawn whole, every move sent
        # the whole stroke image to the graphics card again (~15 ms).
        self.setUpdateBehavior(QOpenGLWidget.PartialUpdate)
        self._full = True       # the next paint draws everything
        self._textures = {}     # image serial -> (QOpenGLTexture, size): layers on the card
        self._used_textures = set()
        self._area = None       # ... else only this (canvas coords)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.NoFocus)
        self._background = QColor(0, 0, 0)
        self._items = []        # (image, transform, opacity, composition mode or None, fill)
        self._overlay = None    # callable(painter): lines drawn over it all (guides)
        self._panels = []       # (pixmap, QPoint): tool panels on the canvas, as they look
        self._painted = set()   # cacheKeys of the images drawn last: on the graphics card already
        self.failed = False
        self.active = False     # showing (opaque) - else there but see-through, preloading
        # Drawn over the scene each frame: the stroke being drawn, the grid
        # (see RandomImageViewer._gpu_overlay) - the canvas as the label
        # would show it, when this is the display.
        self.on_top = None
        # The panels lying on the canvas show through holes in this window,
        # live (a hover, a slider) - see refresh_holes.
        self._holes = None
        self._watched = set()
        self._hole_timer = QTimer(self)
        self._hole_timer.setSingleShot(True)
        self._hole_timer.timeout.connect(self.refresh_holes)
        canvas.installEventFilter(self)
        if not embedded:
            window.installEventFilter(self)
        else:
            self.hide()

    def eventFilter(self, obj, event):
        t = event.type()
        if obj is self._owner:
            if t in (QEvent.Move, QEvent.Resize, QEvent.WindowStateChange) and self.isVisible():
                self.place()
        elif obj is self._canvas:
            if self.embedded:
                if t == QEvent.Resize:
                    self.place()
                return False
            if t in (QEvent.Move, QEvent.Resize) and self.isVisible():
                self.place()
            elif t in (QEvent.ChildAdded, QEvent.ChildRemoved):
                self._hole_timer.start(0)
            elif t == QEvent.Hide and self.isVisible():
                # The canvas gave way (the thumbnail grid, a video): so does this.
                hidden = getattr(self._owner, '_gpu_canvas_hidden', None)
                if hidden is not None:
                    hidden()
        elif t in (QEvent.Move, QEvent.Resize, QEvent.Show, QEvent.Hide):
            self._hole_timer.start(0)
        return False

    def refresh_holes(self):
        """Holes where the tool panels lie on the canvas, so they show
        (and answer) as they are - drawn as pictures over this window,
        they froze until the next zoom. (Embedded, the panels are its
        siblings above it: nothing to cut.)"""
        if self.embedded:
            return
        region = QRegion(self.rect())
        for child in self._canvas.children():
            if not isinstance(child, QWidget) or child.isWindow():
                continue
            if child not in self._watched:
                child.installEventFilter(self)
                self._watched.add(child)
            if child.isVisible():
                region = region.subtracted(QRegion(child.geometry()))
        if region != self._holes:
            self._holes = region
            if region == QRegion(self.rect()):
                self.clearMask()
            else:
                self.setMask(region)

    # Off the screen until used: shown over the canvas only once it has
    # drawn the view (a window shown first was black while the images went
    # to the graphics card). Not hidden by window opacity: that made it a
    # layered window, and Windows draws OpenGL in one through a slow copy -
    # painting on it lagged far behind the pen.
    _AWAY = QPoint(-32000, -32000)

    def ensure_shown(self):
        """There (see-through until active, see activate)."""
        if self.embedded:
            return              # shown by activate, under the canvas's panels
        if not self.isVisible():
            if not self.active:
                self.setWindowOpacity(0.0)      # see-through until used (see activate)
            self._own()
            self.place()
            self.show()

    def nativeEvent(self, event_type, message):
        """Windows asks what is under the pointer (WM_NCHITTEST): nothing
        here - the mouse and the pen go on to the canvas under it (the main
        window, same thread). Qt lets input through with a layered window,
        which made the drawing here slow (see _AWAY)."""
        try:
            if event_type == b"windows_generic_MSG" or event_type == "windows_generic_MSG":
                import ctypes.wintypes
                msg = ctypes.wintypes.MSG.from_address(int(message))
                if msg.message == 0x0084:           # WM_NCHITTEST
                    return True, -1                 # HTTRANSPARENT
        except Exception:
            pass
        return super().nativeEvent(event_type, message)

    def _unlayer(self):
        """No WS_EX_LAYERED on it (see _AWAY)."""
        try:
            import ctypes
            u32 = ctypes.windll.user32
            u32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
            u32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
            hwnd = ctypes.c_void_p(int(self.winId()))
            ex = u32.GetWindowLongPtrW(hwnd, -20)           # GWL_EXSTYLE
            if ex & 0x80000:                                # WS_EX_LAYERED
                u32.SetWindowLongPtrW(hwnd, -20, ex & ~0x80000)
        except Exception:
            pass

    def _own(self):
        """The main window as this window's owner, window to window only
        (a transient parent, not a widget parent): above it, minimised
        with it."""
        if self._owned:
            return
        try:
            self.winId()
            mine, theirs = self.windowHandle(), self._owner.windowHandle()
            if mine is not None and theirs is not None:
                mine.setTransientParent(theirs)
                self._owned = True
        except Exception as e:
            print(f"GPU view owner not set: {e}")

    def ready_for(self, items):
        """Every image in *items* is on the graphics card already (drawn
        before): showing it now shows them at once, not black."""
        for image, *_rest in items:
            if image is not None and image.cacheKey() not in self._painted:
                return False
        return True

    def activate(self):
        """Seen from now on - drawn with this view first: made opaque with
        an update still waiting, it showed what it drew last (the view
        before, for a frame - a blink)."""
        if not self.active:
            self.active = True
            self._keep()
            if self.embedded:
                self.place()
                self.show()
                self.lower()        # the panels lying on the canvas stay over it
                return
            self.repaint()          # drawn first, then seen
            self.setWindowOpacity(1.0)

    def put_away_soon(self, ms=50):
        """Away once the canvas under it is on screen: hidden at once, the
        canvas from before the zoom showed for a frame - a blink. A zoom
        again meanwhile keeps it (see set_scene)."""
        from PySide6.QtCore import QTimer
        timer = getattr(self, '_away_timer', None)
        if timer is None:
            timer = self._away_timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self.put_away)
        timer.start(ms)

    def _keep(self):
        timer = getattr(self, '_away_timer', None)
        if timer is not None:
            timer.stop()

    def put_away(self):
        """Gone until the next zoom - hidden, not just see-through: a window
        kept over the canvas slowed every dab of painting. Shown again, it
        draws once see-through before it is used (see ready_for)."""
        self.active = False
        self._panels = []
        self._painted = set()
        if self.isVisible():
            if not self.embedded:
                self.setWindowOpacity(0.0)
            self.hide()

    def place(self):
        """Exactly over the canvas, on screen."""
        if self.embedded:
            if self.geometry() != self._canvas.rect():
                self.setGeometry(self._canvas.rect())
            return
        top_left = self._canvas.mapToGlobal(QPoint(0, 0))
        rect = QRect(top_left, self._canvas.size())
        if self.geometry() != rect:
            resized = self.size() != rect.size()
            self.setGeometry(rect)
            if resized:
                self._holes = None
                self.refresh_holes()

    def grab_panels(self, panels):
        """The tool panels lying on the canvas, as pictures to draw on top."""
        self._panels = []
        for panel in panels:
            try:
                if panel.isVisible():
                    self._panels.append((panel.grab(), panel.mapTo(self._canvas, QPoint(0, 0))))
            except RuntimeError:
                pass

    _grabbing = False       # grab_items under way: 'clear' on nothing, True on the background
    _grab_fbo = 0           # ... the framebuffer it draws into (0: the window's)

    def read_grab_box(self, fbo, x, y, w, h):
        """*x, y, w, h* (device px, row 0 at the top) of a framebuffer
        grab_items(as_texture=True) gave, read back alone: a premultiplied
        ARGB32 QImage, or None (outside it). For a few pixels (the eyedropper)
        - not the whole view brought into memory for them."""
        fw, fh = fbo.width(), fbo.height()
        x0, y0 = max(0, int(x)), max(0, int(y))
        x1, y1 = min(fw, int(x) + int(w)), min(fh, int(y) + int(h))
        if x0 >= x1 or y0 >= y1:
            return None
        from PySide6.QtGui import QImage
        out = QImage(x1 - x0, y1 - y0, QImage.Format_ARGB32_Premultiplied)
        self.makeCurrent()
        try:
            f = self.context().functions()
            fbo.bind()
            f.glPixelStorei(0x0D05, 4)                      # GL_PACK_ALIGNMENT
            f.glReadPixels(x0, fh - y1, x1 - x0, y1 - y0, 0x80E1, 0x1401, out.bits())   # GL_BGRA, bytes
            fbo.release()
        finally:
            self.doneCurrent()
        return out.mirrored(False, True)                    # (GL's rows go up)

    def free_grab(self, fbo):
        """A framebuffer grab_items(as_texture=True) gave, done with: freed here, in this
        canvas's own context."""
        if fbo is None:
            return
        try:
            self.makeCurrent()
            try:
                import shiboken6
                shiboken6.delete(fbo)
            finally:
                self.doneCurrent()
        except Exception as e:
            print(f"\U0001F3AE a grabbed texture not freed: {e!r}")

    def grab_items(self, keep, clear=False, size=None, as_texture=False, edit=None):
        # (*as_texture*: nothing is read back - the framebuffer itself is returned, its
        # texture() for a shader of the shared context (GL's way up: the picture's top
        # row is its last). Give it back to free_grab when done.)
        # (*edit*(item) -> item: each kept item drawn as that instead - a layer's own
        # paint at full strength, unlit, for a push on it alone: see main_window._layer_only_cards)
        """The scene's items that *keep*(item) says, drawn off screen as they
        are on it (lit, toothed, blended, through the effects pass) - a QImage
        in real pixels, premultiplied; None when it cannot. *clear*: on
        nothing, not on the background. For what a brush reads from under it
        (main_window._sample_view): put together on the CPU that was the
        layers laid again, an impasto layer lit there - 0.2 s at the pen-down
        of every brush that picks up, blends, smears or pushes paint. The
        textures are the ones already on the card; nothing shown changes."""
        if self.failed or not self.active:
            return None
        saved = (self._items, self._overlay, self.on_top, self._panels, self._full, self._area,
                 getattr(self, 'busy_note', None), getattr(self, '_area_dev', None),
                 getattr(self, '_live_merged', False), getattr(self, '_fx_missed', False))
        fbo = None
        kept = None
        try:
            from PySide6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLFramebufferObjectFormat, QOpenGLPaintDevice
            self._items = [(edit(item) if edit is not None else item) for item in self._items if keep(item)]
            self._overlay, self.on_top, self._panels, self.busy_note = None, None, [], None
            self._full = True
            self._grabbing = 'clear' if clear else True
            self.makeCurrent()
            dpr = self.devicePixelRatioF()
            dw, dh = self._device_size(self.width(), self.height(), dpr)
            fmt = QOpenGLFramebufferObjectFormat()
            fmt.setAttachment(QOpenGLFramebufferObject.CombinedDepthStencil)
            # (16 bits a channel: what a Blend / Smudge takes up from the canvas, kept on
            # the card, as deep as the layers it is drawn from - gpu_paint.DEEP)
            deep = False
            if as_texture:
                try:
                    from random_image_viewer.drawing import gpu_paint as _gp
                    deep = bool(_gp.DEEP)
                except Exception:
                    deep = False
            if deep:
                fmt.setInternalTextureFormat(0x805B)        # GL_RGBA16
            fbo = QOpenGLFramebufferObject(dw, dh, fmt)
            if not fbo.isValid():
                raise RuntimeError("no framebuffer")
            fbo.bind()
            self._grab_fbo = fbo.handle()
            self.context().functions().glViewport(0, 0, dw, dh)
            device = QOpenGLPaintDevice(dw, dh)
            device.setDevicePixelRatio(dpr)
            self._paint_scene(QPainter(device))
            if size is not None and (size.width(), size.height()) != (dw, dh):
                # (*size*: wanted that big - the stroke buffer's pixels, not the screen's
                # real ones: scaled here on the card, and the smaller picture read back.
                # Read back whole and scaled in memory it was 7.7 million pixels twice.)
                if deep:
                    small_fmt = QOpenGLFramebufferObjectFormat()
                    small_fmt.setInternalTextureFormat(0x805B)
                    small = QOpenGLFramebufferObject(size.width(), size.height(), small_fmt)
                else:
                    small = QOpenGLFramebufferObject(size.width(), size.height())
                if small.isValid():
                    QOpenGLFramebufferObject.blitFramebuffer(
                        small, QRect(0, 0, size.width(), size.height()), fbo, QRect(0, 0, dw, dh),
                        0x4000, 0x2601)         # GL_COLOR_BUFFER_BIT, GL_LINEAR
                    if as_texture:
                        kept, image = small, None
                    else:
                        image = small.toImage()
                        small.release()
                        del small
                else:
                    image = None if as_texture else fbo.toImage()
            elif as_texture:
                kept, fbo, image = fbo, None, None      # (the size wanted already: itself)
                kept.release()
            else:
                image = fbo.toImage()
            if as_texture:
                self.context().functions().glFlush()    # (for the other context to see it)
        except Exception as e:
            print(f"\U0001F3AE reading the canvas for the brush failed: {e!r}")
            image = None
        finally:
            self._grabbing = False
            self._grab_fbo = 0
            try:
                if fbo is not None:
                    fbo.release()
                    del fbo
                self.doneCurrent()
            except Exception:
                pass
            (self._items, self._overlay, self.on_top, self._panels, self._full, self._area,
             self.busy_note, self._area_dev, self._live_merged, missed) = saved
            if missed != getattr(self, '_fx_missed', False):
                self._fx_missed = missed
        if as_texture:
            if self.failed and kept is not None:
                self.free_grab(kept)
                return None
            return kept
        if image is None or image.isNull() or self.failed:
            return None
        from PySide6.QtGui import QImage
        return image.convertToFormat(QImage.Format_ARGB32_Premultiplied)

    def set_scene(self, background, items, overlay=None):
        """*items*: (QImage | QPixmap | None, QTransform, opacity, mode, fill)
        drawn in order - an image through its transform, or (image None)
        fill = (QRectF, QColor) through it; *overlay* draws on top,
        untransformed (canvas coordinates)."""
        self._keep()
        self._background = background if isinstance(background, QBrush) else QColor(background)
        self._items = list(items)
        self._overlay = overlay
        self.place()
        self._full = True
        self.update()

    busy_note = None        # (text, 0..1): a loader over the canvas (see paint_busy)
    live_erase = False      # 🧽 the live stroke handed over is the eraser's rub (set by the live_merge* callbacks)

    def _draw_busy(self, p):
        """The loader: a dark rounded box in the middle, its text and a bar."""
        text, share = self.busy_note
        p.save()
        p.resetTransform()
        p.setClipping(False)
        p.setOpacity(1.0)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        p.setRenderHint(QPainter.Antialiasing, True)
        font = p.font()
        font.setPointSizeF(max(font.pointSizeF(), 10.0) * 1.15)
        p.setFont(font)
        fm = p.fontMetrics()
        w = max(260, fm.horizontalAdvance(text) + 48)
        h = fm.height() + 46
        box = QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(28, 28, 30, 225))
        p.drawRoundedRect(box, 10, 10)
        p.setPen(QColor(235, 235, 235))
        p.drawText(QRectF(box.x(), box.y() + 12, w, fm.height()), Qt.AlignCenter, text)
        track = QRectF(box.x() + 24, box.bottom() - 22, w - 48, 6)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 45))
        p.drawRoundedRect(track, 3, 3)
        p.setBrush(QColor(90, 170, 255))
        p.drawRoundedRect(QRectF(track.x(), track.y(), track.width() * max(0.0, min(1.0, share)),
                                 track.height()), 3, 3)
        p.restore()

    def paint_busy(self, note):
        """Show *note* ((text, share done) or None) now, while the app works
        on the main thread: one whole frame painted at once - the event
        loop is not run (a redraw let in would start the same work again).
        The OpenGL context current before (the brush engine's) is made
        current again after."""
        from PySide6.QtCore import QCoreApplication, QEvent
        from PySide6.QtGui import QOpenGLContext
        self.busy_note = note
        if not self.isExposed():
            return False
        ctx = QOpenGLContext.currentContext()
        surface = ctx.surface() if ctx is not None else None
        try:
            self._full = True
            self.update()
            QCoreApplication.sendEvent(self, QEvent(QEvent.UpdateRequest))
        finally:
            if ctx is not None and QOpenGLContext.currentContext() is not ctx:
                ctx.makeCurrent(surface)
        return True

    def update_area(self, rect):
        """*rect* (canvas coords) changed: the next paint redraws the whole
        canvas. (Redrawing just that piece left bare 1 px rows of the canvas
        grey along its edges at 150 %: QPainter's part (the sheet, the
        picture) and the GL part (layer textures) a device row apart - a
        ladder through the paint while a polygon's corners were placed, its
        rubber band repainting a box round it at every move. The whole
        canvas is cheap here - every layer is a texture already - and is how
        a stroke being drawn repaints too, see RandomImageViewer._live_update.)"""
        self._full = True
        self._area = None
        self.update()

    def resizeGL(self, w, h):
        self._full = True

    def paintGL(self):
        self._paint_scene(QPainter(self))

    def _paint_scene(self, p):
        """The scene drawn with *p*: on the window (paintGL) or into a
        framebuffer off screen (grab_items)."""
        self._live_merged = False       # set by _blend_layer when it took the stroke this frame
        area = None if self._full else self._area
        if self._full or area is None:
            area = None
            self._full = False
        self._area = None
        self._area_dev = None
        try:
            if area is not None:
                # The piece snapped to whole device pixels, and that one
                # rectangle used for both clips - QPainter's (picture,
                # background) and the scissor (layer and stroke textures):
                # rounded each its own way at 150 % scaling, a 1 px strip at
                # the edges got only one of them - thin lines in the stroke.
                dpr = self.devicePixelRatioF()
                x0, y0 = math.floor(area.x() * dpr), math.floor(area.y() * dpr)
                x1 = math.ceil((area.x() + area.width()) * dpr)
                y1 = math.ceil((area.y() + area.height()) * dpr)
                # (the GL side inside the canvas: a blend copies what is under
                # that rectangle, and one reaching past it copies nothing)
                dw, dh = self._device_size(self.width(), self.height(), dpr)
                self._area_dev = QRect(x0, y0, x1 - x0, y1 - y0).intersected(QRect(0, 0, dw, dh))
                area = QRectF(x0 / dpr, y0 / dpr, (x1 - x0) / dpr, (y1 - y0) / dpr)
                # QPainter's clip a hair inside those device pixels: x0 / 1.5
                # * 1.5 came back as x0 - 1e-13 now and then, Qt took the row
                # above for part of the clip and laid the background there -
                # where the scissor (layer, stroke textures) does not reach: a
                # bare 1 px row at the top of each piece redrawn while painting,
                # a ladder of grey lines through a GPU stroke.
                eps = 1e-3 / dpr
                p.setClipRect(area.adjusted(eps, eps, -eps, -eps))
            if self._grabbing == 'clear':
                # (a layer alone on nothing: see grab_items)
                p.setCompositionMode(QPainter.CompositionMode_Source)
                p.fillRect(self.rect(), QColor(0, 0, 0, 0))
                p.setCompositionMode(QPainter.CompositionMode_SourceOver)
            else:
                p.fillRect(self.rect(), self._background)
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            if not self._grabbing:
                self._painted = {image.cacheKey() for image, *_r in self._items if image is not None}
            for image, transform, opacity, mode, fill in self._items:
                p.save()
                p.setTransform(transform)
                p.setOpacity(opacity)
                if mode is not None:
                    p.setCompositionMode(mode)
                if image is None:
                    if isinstance(fill, dict):
                        if 'draw' in fill:
                            fill['draw'](p, area)           # (the stroke being drawn, under the effects)
                        elif 'fx' in fill:
                            # ✨ the effects over what is drawn so far (see draw_fx)
                            if not self.draw_fx(p, fill['fx'], fill['rect'], area):
                                self._fx_missed = True
                    elif fill is not None:
                        rect, colour = fill
                        p.fillRect(QRectF(rect), colour)
                elif (mode is not None and mode != QPainter.CompositionMode_SourceOver
                        and not hasattr(image, 'toImage')
                        and self._blend_layer(p, image, fill if isinstance(fill, dict) else None,
                                              transform, opacity, mode, area)):
                    pass        # a layer in Multiply, Screen ... (see _blend_layer)
                elif (isinstance(fill, dict) and fill.get('impasto') is not None and mode is None
                        and not self._textures_failed
                        and self._draw_impasto(p, image, fill, transform, opacity, area)):
                    pass        # ⛰ lit from its thickness map, here (see _draw_impasto)
                elif (isinstance(fill, dict) and mode is None and not self._textures_failed
                        and self._draw_layer_texture(p, image, fill, transform, opacity, area)):
                    pass        # a layer's own image, kept on the graphics card (see _layer_texture)
                elif hasattr(image, 'toImage'):
                    p.drawPixmap(0, 0, image)
                else:
                    p.drawImage(0, 0, image)
                p.restore()
            if self._overlay is not None:
                self._overlay(p)
            if self.on_top is not None:
                p.resetTransform()
                p.setOpacity(1.0)
                p.setCompositionMode(QPainter.CompositionMode_SourceOver)
                self.on_top(p, area)
            if self.active:
                for pixmap, at in self._panels:
                    p.drawPixmap(at, pixmap)
            if getattr(self, 'busy_note', None) is not None:
                self._draw_busy(p)
        except Exception as e:          # a driver that will not: the plain path from now on
            print(f"🎮 GPU view failed, drawing on the CPU: {e}")
            self.failed = True
        finally:
            p.end()
        if not self._grabbing:
            self._drop_unused_textures()

    # -- layers kept on the graphics card --------------------------------
    #
    # A layer's image is a texture of its own here, sent once and then only
    # where it changed (the main window notes each change: see
    # RandomImageViewer._canvas_note). Drawn through QPainter, every change
    # sent the whole image again - ~70 MB, ~20 ms at every pen-up. With
    # mipmaps, so a zoomed-out view is smooth rather than grainy.

    _textures_failed = False

    # -- a stroke laid into its layer on the card -------------------------------
    #
    # At the pen-up the stroke is a texture (the GPU brush's) and its layer is a
    # texture: laid one into the other here, nothing is read back or sent up
    # while the pen waits. The layer's image in memory catches up afterwards
    # (main_window._card_catch_up) and is told its texture has that paint already.
    # A wide stroke's pen-up was the stroke read back, burnt in, its box sent up
    # again, the relief made and packed and sent up: 60-150 ms.

    _LAY_FRAG = """
        uniform sampler2D dstTex;       // the layer's texture (or its packed thickness map)
        uniform sampler2D srcTex;       // the stroke, premultiplied
        uniform vec2 boxOrigin;         // the piece worked on: its top-left, layer px
        uniform vec2 boxSize;
        uniform vec2 dstSize;
        uniform vec2 srcSize;
        uniform vec3 rowX;              // layer px -> stroke px
        uniform vec3 rowY;
        uniform int kind;               // 0: the stroke over the layer; 1: its relief into the map
        uniform float eraseK;           // kind 0, 1: the stroke is the eraser's rub - taken out of the layer
        uniform float noSrc;            // 1: no stroke at all - only the paint it pushed is laid (its own still runs: a wet canvas)
        uniform float o1;               // relief: how much of what is under it is levelled
        uniform float o2;               // relief: the stroke's thickness
        // relief: how often the brush passed each place in this stroke, and the heap
        // where it lifted (paint_amount.Amount.field: 0 = once .. 1 = 4 times)
        uniform sampler2D amtTex;
        uniform int hasAmt;
        uniform vec3 amtX;              // this map's px -> that picture's uv
        uniform vec3 amtY;
        uniform float knifeR;           // relief, a palette knife: the blur its edges' ridges are found with (its sigma, stroke px); 0 a brush
        uniform sampler2D ploughTex;    // relief: the paint the brush pushed (see plough_step), the map's own px
        uniform int hasPlough;
        uniform sampler2D pushColTex;   // colour: the paint the brush pushed (plough field 1), the same uv
        uniform int hasPushCol;
        """ + GpuView_PUSHED_PAINT_FN + """
        uniform float combK;            // relief: Furrows - how deep the hairs comb (0: none)
        uniform float combW;            // ... the brush's width in the map's texels
        """ + FURROW_GLSL + """
#define AMT(uv) TEX(amtTex, uv)
        """ + FURROW_AT_GLSL + """
        float covered(vec2 q) {
            if (q.x < 0.0 || q.y < 0.0 || q.x > srcSize.x || q.y > srcSize.y) return 0.0;
            return TEX(srcTex, q / srcSize).a;
        }
        void main() {
            vec2 P = boxOrigin + tc * boxSize;
            vec4 d = TEX(dstTex, P / dstSize);
            if (kind == 2) {            // (read_card: the piece as it is)
                OUT = d;
                return;
            }
            vec2 q = vec2(dot(rowX, vec3(P, 1.0)), dot(rowY, vec3(P, 1.0)));
            vec4 s = vec4(0.0);
            if (q.x >= 0.0 && q.y >= 0.0 && q.x <= srcSize.x && q.y <= srcSize.y)
                s = TEX(srcTex, q / srcSize);
            if (noSrc > 0.5) s = vec4(0.0);
            if (kind == 0) {
                if (eraseK > 0.5) {
                    OUT = d * (1.0 - s.a);
                    return;
                }
                if (hasPushCol == 1) {
                    // ⛰ the paint it pushed, under the stroke's own
                    vec4 pp = pushedPaint(TEX(pushColTex, P / dstSize));
                    d = pp + d * (1.0 - pp.a);
                }
                OUT = s + d * (1.0 - s.a);
                return;
            }
            // the thickness: 16 bits as R (high) and G (low) - main_window._pack_height;
            // levelled where the stroke covers, the stroke laid over (_lay_height_render)
            float H = (d.r * 65280.0 + d.g * 255.0) / 65535.0;
            if (hasPlough == 1) H = clamp(H + TEX(ploughTex, P / dstSize).r, 0.0, 1.0);
            float blade = 1.0;
            if (knifeR > 0.0) {
                // 🔪 a knife's paint: piled along the blade's edges, the middle scraped
                // low (_lay_height_render's, from the stroke's own picture: how far inside
                // the stroke this point is - its coverage blurred a tenth of the blade
                // wide, a Gaussian as memory's: 7 x 7 samples 0.85 sigma apart. Nine
                // samples on one ring gave the ridge in steps, a second outline inside
                // the stroke's edge.)
                float inside = 0.0, sum = 0.0;
                for (int j = -3; j <= 3; j++) {
                    for (int i = -3; i <= 3; i++) {
                        float g = exp(-0.36125 * float(i * i + j * j));
                        inside += g * covered(q + 0.85 * knifeR * vec2(float(i), float(j)));
                        sum += g;
                    }
                }
                blade = 0.22 + 0.78 * clamp((1.0 - inside / sum) / 0.42, 0.0, 1.0);
            }
            // (what is under it levelled as much as the knife leaves there; a brush: all of it)
            H *= 1.0 - s.a * o1 * blade;
            float t = o2;
            if (hasAmt == 1) {
                // a coat over a coat: passed c times, 1 - (1 - t)^c high
                vec2 auv = vec2(dot(amtX, vec3(P, 1.0)), dot(amtY, vec3(P, 1.0)));
                vec4 am = TEX(amtTex, auv);
                float c = 1.0 + 3.0 * am.r;
                t = 1.0 - pow(max(1.0 - t, 0.0), c);
                // the furrows its hairs combed along the stroke (paint_amount.furrow_at)
                if (combK > 0.0) t *= 1.0 - combK * furrowAt(auv, amtCells, combW);
            }
            t *= blade;
            H = s.a * t + H * (1.0 - s.a * t);
            float v = floor(clamp(H, 0.0, 1.0) * 65535.0 + 0.5);
            float hi = floor(v / 256.0);
            OUT = vec4(hi / 255.0, (v - hi * 256.0) / 255.0, 0.0, 1.0);
        }
    """

    _card_seq = 0

    def card_rev(self, image):
        """The number lay_on_card last gave *image*'s texture, or None: never
        painted into on the card, or sent up whole from memory since."""
        return (self.__dict__.get('_card_revs') or {}).get(image.cacheKey() >> 32)

    def _card_rev(self, *images):
        """How often each of *images*' textures was painted into on the card
        (lay_on_card): the image itself did not change then, so whatever is
        kept by its cacheKey (the lit impasto picture) is kept by this too."""
        revs = self.__dict__.get('_card_revs') or {}
        return tuple(revs.get(im.cacheKey() >> 32, 0) for im in images)

    def _amount_texture(self, spec):
        """A stroke's paint amount (main_window._amount_spec) as a texture, kept
        while it is the same picture."""
        from PySide6.QtOpenGL import QOpenGLTexture
        key = spec['image'].cacheKey()
        kept = self.__dict__.get('_amount_tex')
        if kept is None or kept[0] != key:
            if kept is not None:
                kept[1].destroy()
            tex = QOpenGLTexture(spec['image'], QOpenGLTexture.DontGenerateMipMaps)
            tex.setWrapMode(QOpenGLTexture.ClampToEdge)
            tex.setMinMagFilters(QOpenGLTexture.Linear, QOpenGLTexture.Linear)
            kept = self._amount_tex = (key, tex)
        return kept[1]

    # -- ⛰ the brush pushes the paint it passes (impasto) ------------------------
    #
    # A field of how much thickness the stroke being drawn has moved, in the
    # layer's thickness map's own px (signed, half floats): at each step of the
    # brush the paint under it standing above the brush's own level is scraped
    # off, and laid at the front edge of where it is - at the same place across
    # the brush. What lands ahead is under the brush again at the next step and
    # goes on with it (a bow of paint it carries); what lands at the sides stays
    # behind (ridges along the stroke); what it carries is left where it lifts.
    # Scraped and laid as the same amounts (one point a texel): no paint made or
    # lost. The impasto shader lights the map with it while the stroke is drawn;
    # at the pen-up lay_on_card adds it to the map before the stroke's own
    # paint, and plough_fields gives memory what it did.

    # The paint keeps its colour as it goes: beside the thickness moved (field
    # 0, R) a second field (1) holds the paint pushed onto each place - its
    # colour times its amount (rgb) and the amount (a). What is scraped comes
    # off the top: first paint this stroke pushed there, then the layer's own
    # (its colour on the card), and lands with that colour where it goes.
    _PUSHED_PAINT_FN = GpuView_PUSHED_PAINT_FN

    _PLOUGH_NOISE = """
        float unpack(vec4 p) { return (p.r * 65280.0 + p.g * 255.0) / 65535.0; }
        float hash1(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
        // lanes along the way the brush goes: some bristles take more than others
        float lanes(float t) { float i = floor(t); float u = t - i; u = u * u * (3.0 - 2.0 * u);
                               return mix(hash1(vec2(i, 7.13)), hash1(vec2(i + 1.0, 7.13)), u); }
        float takes(vec2 y, vec2 centre, vec2 ahead, float radius) {
            float across = dot(y - centre, vec2(-ahead.y, ahead.x));
            float l = 0.6 * lanes(across / max(1.5, radius * 0.07)) + 0.4 * lanes(across / max(3.0, radius * 0.23) + 31.0);
            return 0.5 + 0.5 * l;
        }
        // the brush's own swatch (main_window._plough_foot): its alpha, the stamp's
        // frame - fu, fv: the map's px -> its uv. hasFoot 0: a circle, as before
        uniform sampler2D footTex;
        uniform int hasFoot;
        uniform vec3 fu;
        uniform vec3 fv;
        uniform float footLod;
        uniform float footSpan;     // how far its edge may be from a place under it (map px)
        // ... or the stroke's own paint as it lies on the canvas (the GPU brush's coverage): the
        // push goes by what is really there, not by what the brush should lay at this pressure
        // (that was wider than its hairs really paint - a gap of scraped paint, then a ridge,
        // beside the stroke). cu, cv: the map's px -> the coverage texture's uv
        uniform sampler2D coverTex;
        uniform int hasCover;
        uniform vec3 cu;
        uniform vec3 cv;
        float coverAt(vec2 y) {
            vec3 c3 = vec3(y, 1.0);
            vec2 uv = vec2(dot(cu, c3), dot(cv, c3));
            if (uv.x < 0.0 || uv.y < 0.0 || uv.x > 1.0 || uv.y > 1.0) return 0.0;
            vec2 dx = vec2(cu.x, cv.x), dy = vec2(cu.y, cv.y);       // (a map px in uv)
            // (a px of slack each way: the gaps between hairs are the stroke too)
            float a = texture(coverTex, uv).a;
            a = max(a, max(texture(coverTex, uv + dx).a, texture(coverTex, uv - dx).a));
            a = max(a, max(texture(coverTex, uv + dy).a, texture(coverTex, uv - dy).a));
            return smoothstep(0.02, 0.25, a);
        }
        float swatchAt(vec2 y) {
            vec3 q = vec3(y, 1.0);
            vec2 uv = vec2(dot(fu, q), dot(fv, q));
            if (uv.x < 0.0 || uv.y < 0.0 || uv.x > 1.0 || uv.y > 1.0) return 0.0;
            return textureLod(footTex, uv, footLod).a;
        }
        float footAt(vec2 y) {
            float sw = swatchAt(y);
            // where the brush is now (its swatch) AND its paint really lies (the coverage): the
            // swatch alone was wider than the hairs paint (a gap, then a ridge, beside the
            // stroke); the coverage alone reached along the whole stroke (rings at its edge)
            return hasCover == 1 ? min(sw, coverAt(y)) : sw;
        }
        float reach(vec2 y, vec2 centre, float radius) {
            if (hasFoot == 1) return smoothstep(0.12, 0.55, footAt(y));
            return 1.0 - smoothstep(0.6, 1.0, length(y - centre) / radius);
        }
        // the last place still under the brush from *y* on, the way *dir* goes: its
        // edge there - each lane of hairs its own (a ragged front, not a bow)
        // (*front*: the brush's own front, by its swatch - the coverage comes a frame behind the
        // brush, and taken from it the front was last frame's: a ridge left inside the stroke at
        // every frame. The sides by the paint really laid.)
        vec2 edgeFrom(vec2 y, vec2 dir, bool front) {
            float stepL = max(0.5, footSpan / 40.0);
            vec2 p = y;
            for (int i = 0; i < 40; i++) {
                vec2 q = p + dir * stepL;
                if ((front ? swatchAt(q) : footAt(q)) < 0.45) break;     // (half in: the paint's own edge - at 0.3 the mask's soft rim, past it)
                p = q;
            }
            return p;
        }
    """

    _PLOUGH_SCRAPE = """
        uniform sampler2D packedTex;
        uniform sampler2D prevTex;
        uniform sampler2D prevCol;
        uniform vec2 centre;
        uniform float radius;
        uniform float level;
        uniform float strength;
        uniform vec2 ahead;
    """ + _PLOUGH_NOISE + """
        void main() {
            ivec2 q = ivec2(gl_FragCoord.xy);
            float e = unpack(texelFetch(packedTex, q, 0)) + texelFetch(prevTex, q, 0).r;
            float r = max(e - level, 0.0) * reach(gl_FragCoord.xy, centre, radius)
                      * takes(gl_FragCoord.xy, centre, ahead, radius) * strength;
            OUT = vec4(-r, 0.0, 0.0, 0.0);
            // (off the top: the paint pushed here first)
            vec4 pc = texelFetch(prevCol, q, 0);
            float P = max(pc.a, 0.0);
            OUT2 = P > 1e-5 ? -pc * (min(r, P) / P) : vec4(0.0);
        }
    """

    _PLOUGH_SCATTER_V = """#version 330
        uniform sampler2D packedTex;
        uniform sampler2D prevTex;
        uniform sampler2D prevCol;
        uniform sampler2D layerTex;     // the layer's colour (premultiplied), the same uv as the map's
        uniform ivec4 box;
        uniform vec2 centre;
        uniform float radius;
        uniform float level;
        uniform float strength;
        uniform vec2 ahead;
        uniform vec2 size;
        uniform float spill;        // the share pushed out to the sides (the rest goes ahead)
        uniform int part;           // 0: what goes ahead; 1: what spills to the sides
        out float amount;
        out vec3 carried;
    """ + _PLOUGH_NOISE + """
        void main() {
            ivec2 q = box.xy + ivec2(gl_VertexID % box.z, gl_VertexID / box.z);
            vec2 y = vec2(q) + 0.5;
            float e = unpack(texelFetch(packedTex, q, 0)) + texelFetch(prevTex, q, 0).r;
            float r = max(e - level, 0.0) * reach(y, centre, radius) * takes(y, centre, ahead, radius) * strength;
            // its colour: what this stroke pushed here first, then the layer's own
            vec4 pc = texelFetch(prevCol, q, 0);
            float P = max(pc.a, 0.0);
            float fromP = min(r, P);
            vec4 lc = textureLod(layerTex, y / size, 0.0);
            vec3 own = lc.a > 0.002 ? clamp(lc.rgb / lc.a, 0.0, 1.0) : vec3(0.0);
            vec3 C = (P > 1e-5 ? pc.rgb * (fromP / P) : vec3(0.0)) + own * (r - fromP);
            vec2 side = vec2(-ahead.y, ahead.x);
            float b = clamp(dot(y - centre, side) / radius, -1.0, 1.0);
            // where each bit lands is loose: a band past the edge, not a line
            // (lines left one by one as the brush steps read as rings)
            float h = hash1(y + centre * 0.37);
            // close against the brush's edge: up to 8 % of its half width past it (it was 7..33 %,
            // the pile a good 20 px off a big brush - the user: "narrow the pile, closer")
            float far = 1.0 + 0.08 * h * h;
            float drift = (hash1(y.yx + centre.yx * 0.61 + 3.7) - 0.5) * 0.06;
            vec2 dest;
            float share;
            if (part == 0) {
                // to the front edge, at its own place across the brush (just past the edge)
                if (hasFoot == 1)
                    dest = edgeFrom(y, ahead, true) + radius * (ahead * (far - 1.0) + side * drift);
                else
                    dest = centre + radius * far * (ahead * sqrt(max(1.0 - b * b, 0.0)) + side * (b + drift));
                share = 1.0 - spill;
            } else {
                // out to the nearer side, where it is along the brush: stays behind as a ridge
                float a = clamp(dot(y - centre, ahead) / radius, -1.0, 1.0);
                float s = b < 0.0 ? -1.0 : 1.0;
                if (hasFoot == 1)
                    dest = edgeFrom(y, side * s, false) + radius * (side * s * (far - 1.0) + ahead * drift);
                else
                    dest = centre + radius * (ahead * (a + drift) + side * s * far * sqrt(max(1.0 - a * a, 0.0)));
                share = spill;
            }
            amount = r * share;
            carried = C * share;
            gl_Position = r > 0.0 ? vec4(dest / size * 2.0 - 1.0, 0.0, 1.0) : vec4(4.0, 4.0, 0.0, 1.0);
            gl_PointSize = 3.0;
        }
    """
    _PLOUGH_SCATTER_F = """#version 330
        in float amount;
        in vec3 carried;
        layout(location = 0) out vec4 o;
        layout(location = 1) out vec4 o2;
        void main() {
            // laid soft over 3 x 3 texels (weights 1 2 1 each way: sums to the amount)
            vec2 d = abs(gl_PointCoord - 0.5) * 3.0;
            vec2 w = 1.0 - 0.5 * min(d, vec2(1.0));
            float k = w.x * w.y * 0.25;
            o = vec4(amount * k, 0.0, 0.0, 0.0);
            o2 = vec4(carried * k, amount * k);
        }
    """

    # ... and what was piled settles: spread a little to its neighbours (a ridge,
    # not a wall a texel wide), never higher than the map holds - its colour with it
    _PLOUGH_SETTLE = """
        uniform sampler2D packedTex;
        uniform sampler2D prevTex;
        uniform sampler2D prevCol;
        uniform float spread;
        float unpack(vec4 p) { return (p.r * 65280.0 + p.g * 255.0) / 65535.0; }
        void main() {
            ivec2 q = ivec2(gl_FragCoord.xy);
            float d = texelFetch(prevTex, q, 0).r;
            float n = 0.25 * (texelFetch(prevTex, q + ivec2(1, 0), 0).r + texelFetch(prevTex, q - ivec2(1, 0), 0).r
                              + texelFetch(prevTex, q + ivec2(0, 1), 0).r + texelFetch(prevTex, q - ivec2(0, 1), 0).r);
            float e = unpack(texelFetch(packedTex, q, 0));
            OUT = vec4(min(mix(d, n, spread), 1.0 - e), 0.0, 0.0, 0.0);
            vec4 c = texelFetch(prevCol, q, 0);
            vec4 nc = 0.25 * (texelFetch(prevCol, q + ivec2(1, 0), 0) + texelFetch(prevCol, q - ivec2(1, 0), 0)
                              + texelFetch(prevCol, q + ivec2(0, 1), 0) + texelFetch(prevCol, q - ivec2(0, 1), 0));
            OUT2 = mix(c, nc, spread);
        }
    """

    _PLOUGH_FIELDS = """
        uniform sampler2D packedTex;
        uniform sampler2D ploughTex;
        uniform ivec2 origin;
        float unpack(vec4 p) { return (p.r * 65280.0 + p.g * 255.0) / 65535.0; }
        void main() {
            ivec2 q = origin + ivec2(gl_FragCoord.xy);
            float e = unpack(texelFetch(packedTex, q, 0));
            float d = texelFetch(ploughTex, q, 0).r;
            // what memory lays to come to the same: a share of what was there taken
            // away, and paint added (H (1 - scraped) + added = H + d)
            float scraped = d < 0.0 ? clamp(-d / max(e, 1.0 / 65535.0), 0.0, 1.0) : 0.0;
            OUT = vec4(scraped, max(d, 0.0), 0.0, 1.0);
        }
    """

    # ... and the paint pushed, as memory lays it over the layer (premultiplied)
    _PLOUGH_COLOUR = """
        uniform sampler2D ploughCol;
        uniform ivec2 origin;
    """ + _PUSHED_PAINT_FN + """
        void main() {
            OUT = pushedPaint(texelFetch(ploughCol, origin + ivec2(gl_FragCoord.xy), 0));
        }
    """

    _plough_failed = False
    _PLOUGH_SPILL = 0.4         # the share of what the brush scrapes that goes out to its sides

    def _quad_program330(self, name, frag_body, two=False):
        """As _quad_program, in GLSL 3.30 whatever the context's own heads
        (texelFetch, gl_VertexID - a compatibility context of 3.3 has them too).
        *two*: it writes two framebuffer attachments (OUT and OUT2)."""
        from PySide6.QtOpenGL import QOpenGLShaderProgram, QOpenGLShader, QOpenGLBuffer, QOpenGLVertexArrayObject
        import struct
        vert = ("#version 330\nin vec2 pos;\nuniform mat4 matrix;\nout vec2 tc;\n"
                "void main() { tc = pos; gl_Position = matrix * vec4(pos, 0.0, 1.0); }\n")
        if two:
            frag = ("#version 330\n#define TEX texture\n#define OUT fragColour\n#define OUT2 fragColour2\n"
                    "in vec2 tc;\nlayout(location = 0) out vec4 fragColour;\nlayout(location = 1) out vec4 fragColour2;\n"
                    + frag_body)
        else:
            frag = ("#version 330\n#define TEX texture\n#define OUT fragColour\nin vec2 tc;\nout vec4 fragColour;\n"
                    + frag_body)
        prog = QOpenGLShaderProgram()
        if not (prog.addShaderFromSourceCode(QOpenGLShader.Vertex, vert)
                and prog.addShaderFromSourceCode(QOpenGLShader.Fragment, frag)
                and prog.link()):
            raise RuntimeError(f"{name} shader: " + prog.log())
        vao = QOpenGLVertexArrayObject()
        vao.create()
        vao.bind()
        buf = QOpenGLBuffer(QOpenGLBuffer.VertexBuffer)
        buf.create()
        buf.bind()
        data = struct.pack('8f', 0, 0, 1, 0, 0, 1, 1, 1)
        buf.allocate(data, len(data))
        prog.bind()
        loc = prog.attributeLocation("pos")
        prog.enableAttributeArray(loc)
        prog.setAttributeBuffer(loc, 0x1406, 0, 2)          # GL_FLOAT
        prog.release()
        buf.release()
        vao.release()
        return prog, vao, buf

    def _float_fbo(self, w, h):
        from PySide6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLFramebufferObjectFormat
        fmt = QOpenGLFramebufferObjectFormat()
        fmt.setInternalTextureFormat(0x881A)                # GL_RGBA16F
        fbo = QOpenGLFramebufferObject(w, h, fmt)
        if not fbo.isValid():
            raise RuntimeError("no half-float framebuffer")
        return fbo

    _GL_COLOR_ATTACHMENT0 = 0x8CE0

    def _plough_prev(self, w, h, linear=False):
        from PySide6.QtOpenGL import QOpenGLTexture
        t = QOpenGLTexture(QOpenGLTexture.Target2D)
        t.setFormat(QOpenGLTexture.RGBA16F)
        t.setSize(w, h)
        t.setMipLevels(1)
        t.allocateStorage(QOpenGLTexture.RGBA, QOpenGLTexture.Float16)
        f = QOpenGLTexture.Linear if linear else QOpenGLTexture.Nearest
        t.setMinMagFilters(f, f)
        t.setWrapMode(QOpenGLTexture.ClampToEdge)
        return t

    def plough_begin(self, w, h):
        """A stroke starts pushing paint over a thickness map *w* x *h*: its
        fields made (or kept) and cleared. False when the card cannot."""
        if self._plough_failed:
            return False
        try:
            if self.context().isOpenGLES():
                raise RuntimeError("needs desktop OpenGL 3.3")
            from PySide6.QtOpenGL import QOpenGLShaderProgram, QOpenGLShader, QOpenGLVertexArrayObject
            GL_TEXTURE_2D = 0x0DE1
            A0 = self._GL_COLOR_ATTACHMENT0
            f = self.context().functions()
            ef = self.context().extraFunctions()
            st = self.__dict__.get('_plough')
            if st is None or (st['w'], st['h']) != (w, h):
                if st is not None:
                    st['prev'].destroy()
                    st['prevC'].destroy()
                field = self._float_fbo(w, h)
                field.addColorAttachment(w, h, 0x881A)          # GL_RGBA16F: the paint pushed, its colour
                ctex = field.textures()[1]
                f.glBindTexture(GL_TEXTURE_2D, ctex)
                for name, value in ((0x2801, 0x2601), (0x2800, 0x2601), (0x2802, 0x812F), (0x2803, 0x812F)):
                    f.glTexParameteri(GL_TEXTURE_2D, name, value)   # (linear: laid over a layer twice its size)
                f.glBindTexture(GL_TEXTURE_2D, 0)
                field.bind()
                ef.glDrawBuffers(2, [A0, A0 + 1])
                f.glBindFramebuffer(0x8D40, self._grab_fbo or self.defaultFramebufferObject())
                st = {'w': w, 'h': h, 'field': field, 'prev': self._plough_prev(w, h),
                      'prevC': self._plough_prev(w, h)}
                if self.__dict__.get('_plough_kits') is None:
                    scatter = QOpenGLShaderProgram()
                    if not (scatter.addShaderFromSourceCode(QOpenGLShader.Vertex, self._PLOUGH_SCATTER_V)
                            and scatter.addShaderFromSourceCode(QOpenGLShader.Fragment, self._PLOUGH_SCATTER_F)
                            and scatter.link()):
                        raise RuntimeError("plough shader: " + scatter.log())
                    vao = QOpenGLVertexArrayObject()
                    vao.create()
                    self._plough_kits = {'scrape': self._quad_program330('plough', self._PLOUGH_SCRAPE, two=True),
                                         'fields': self._quad_program330('plough fields', self._PLOUGH_FIELDS),
                                         'colour': self._quad_program330('plough colour', self._PLOUGH_COLOUR),
                                         'settle': self._quad_program330('plough settle', self._PLOUGH_SETTLE, two=True),
                                         'scatter': (scatter, vao)}
                self._plough = st
            st['field'].bind()
            try:
                f.glDisable(0x0C11)                         # GL_SCISSOR_TEST
                f.glViewport(0, 0, w, h)
                f.glClearColor(0.0, 0.0, 0.0, 0.0)
                f.glClear(0x4000)                           # (both fields)
            finally:
                f.glBindFramebuffer(0x8D40, self._grab_fbo or self.defaultFramebufferObject())
            st['box'] = None
            return True
        except Exception as e:
            print(f"\u26F0 the brush pushing paint: off on this card ({e!r})")
            self._plough_failed = True
            return False

    def plough_texture(self):
        st = self.__dict__.get('_plough')
        return st['field'].texture() if st is not None else None

    def plough_colour_texture(self):
        """The paint pushed so far (colour x amount, amount), the map's px."""
        st = self.__dict__.get('_plough')
        return st['field'].textures()[1] if st is not None else None

    def plough_box(self):
        """Where the stroke has pushed paint so far (the map's px), or None."""
        st = self.__dict__.get('_plough')
        return QRect(st['box']) if (st is not None and st.get('box') is not None) else None

    def _plough_copy_prev(self, f, ef, st, r):
        """The fields as they are inside *r*, into 'prev' (unit 1) and 'prevC'
        (unit 2): read while they are written. The field bound."""
        GL_TEXTURE_2D, GL_TEXTURE0 = 0x0DE1, 0x84C0
        A0 = self._GL_COLOR_ATTACHMENT0
        for unit, key, att in ((1, 'prev', A0), (2, 'prevC', A0 + 1)):
            ef.glReadBuffer(att)
            f.glActiveTexture(GL_TEXTURE0 + unit)
            f.glBindTexture(GL_TEXTURE_2D, st[key].textureId())
            f.glCopyTexSubImage2D(GL_TEXTURE_2D, 0, r.x(), r.y(), r.x(), r.y(), r.width(), r.height())
        ef.glReadBuffer(A0)
        f.glActiveTexture(GL_TEXTURE0)

    def _plough_foot_uniforms(self, prog, foot, f, r=None):
        """*foot* (a step's: mask image, its note, fu, fv, reach) on *prog*, the
        mask bound to unit 4 - or the circle (hasFoot 0). The stroke's coverage
        (plough_steps' *cover*), where given, in its place: unit 5."""
        GL_TEXTURE_2D, GL_TEXTURE0 = 0x0DE1, 0x84C0
        cover = self.__dict__.get('_plough_cover') if foot is not None else None
        prog.setUniformValue1i("coverTex", 5)
        if cover is not None:
            # (the stroke's own paint: the swatch cut to where it really lies - see footAt)
            tid, cu, cv = cover
            f.glActiveTexture(GL_TEXTURE0 + 5)
            f.glBindTexture(GL_TEXTURE_2D, int(tid))
            f.glActiveTexture(GL_TEXTURE0)
            prog.setUniformValue("cu", float(cu[0]), float(cu[1]), float(cu[2]))
            prog.setUniformValue("cv", float(cv[0]), float(cv[1]), float(cv[2]))
        prog.setUniformValue1i("hasCover", 1 if cover is not None else 0)
        tex = None
        if foot is not None:
            tex = self._layer_texture(foot[0], foot[1])
        prog.setUniformValue1i("footTex", 4)
        if tex is None:
            prog.setUniformValue1i("hasFoot", 0)
            return
        f.glActiveTexture(GL_TEXTURE0 + 4)
        f.glBindTexture(GL_TEXTURE_2D, tex.textureId())
        f.glActiveTexture(GL_TEXTURE0)
        _img, _note, fu, fv, reach = foot
        prog.setUniformValue1i("hasFoot", 1)
        prog.setUniformValue("fu", float(fu[0]), float(fu[1]), float(fu[2]))
        prog.setUniformValue("fv", float(fv[0]), float(fv[1]), float(fv[2]))
        # (sampled about as fine as the map has px for it, a little softer)
        prog.setUniformValue1f("footLod", max(0.0, math.log2(max(1.0, foot[0].width() / max(1.0, 2.0 * reach))) + 0.3))
        prog.setUniformValue1f("footSpan", float(2.0 * reach))

    def plough_steps(self, packed_tex, steps, colour_tex, cover=None):
        """The brush's *steps* - (x, y, mx, my, radius, level, strength, foot): where it
        is now, the way it moved (unit), how far it reaches, the level it rides
        at and how much of what stands above it goes, all in the map's px - on
        the thickness map texture *packed_tex*; *colour_tex*: the layer's colour
        (the paint scraped takes its colour from it). *cover*: (texture id, cu, cv)
        - the stroke's own coverage and the map's px -> its uv: the push goes by
        the paint really laid, not the swatch. The context must be current."""
        st = self.__dict__.get('_plough')
        if st is None or not steps:
            return
        self._plough_cover = cover
        GL_TEXTURE_2D, GL_TEXTURE0, GL_BLEND, GL_SCISSOR_TEST = 0x0DE1, 0x84C0, 0x0BE2, 0x0C11
        from PySide6.QtGui import QMatrix4x4, QTransform
        f = self.context().functions()
        ef = self.context().extraFunctions()
        w, h = st['w'], st['h']
        whole = QRect(0, 0, w, h)
        scrape, svao, _sbuf = self._plough_kits['scrape']
        scatter, pvao = self._plough_kits['scatter']
        settle, tvao, _tbuf = self._plough_kits['settle']
        unit_matrix = QMatrix4x4(QTransform(2.0, 0, 0, 2.0, -1.0, -1.0))
        st['field'].bind()
        try:
            f.glViewport(0, 0, w, h)
            f.glActiveTexture(GL_TEXTURE0 + 3)
            f.glBindTexture(GL_TEXTURE_2D, int(colour_tex))
            f.glActiveTexture(GL_TEXTURE0)
            f.glBindTexture(GL_TEXTURE_2D, int(packed_tex))
            for (x, y, mx, my, rad, level, strength, *more) in steps:
                foot = more[0] if more else None
                # (*foot*: the brush's swatch - its box reaches as far as the swatch does)
                r = max(1.5, rad, foot[4] if foot is not None else 0.0)
                box = QRect(int(x - r) - 1, int(y - r) - 1, int(2 * r) + 3, int(2 * r) + 3).intersected(whole)
                if box.isEmpty():
                    continue
                grow = int(0.45 * r) + 3
                reach = box.adjusted(-grow, -grow, grow, grow).intersected(whole)
                st['box'] = reach if st.get('box') is None else st['box'].united(reach)
                # what the fields were under the brush, to read while they are written
                self._plough_copy_prev(f, ef, st, box)
                f.glEnable(GL_BLEND)
                f.glBlendFunc(1, 1)                         # GL_ONE, GL_ONE: added (taken off as negative)
                # scraped off ...
                f.glEnable(GL_SCISSOR_TEST)
                f.glScissor(box.x(), box.y(), box.width(), box.height())
                scrape.bind()
                scrape.setUniformValue("matrix", unit_matrix)
                scrape.setUniformValue1i("packedTex", 0)
                scrape.setUniformValue1i("prevTex", 1)
                scrape.setUniformValue1i("prevCol", 2)
                scrape.setUniformValue("centre", float(x), float(y))
                scrape.setUniformValue1f("radius", float(r))
                scrape.setUniformValue1f("level", float(level))
                scrape.setUniformValue1f("strength", float(strength))
                scrape.setUniformValue("ahead", float(mx), float(my))
                self._plough_foot_uniforms(scrape, foot, f, r)
                svao.bind()
                f.glDrawArrays(0x0005, 0, 4)
                svao.release()
                scrape.release()
                f.glDisable(GL_SCISSOR_TEST)
                # ... and laid at the front edge and the sides, with its colour
                scatter.bind()
                scatter.setUniformValue1i("packedTex", 0)
                scatter.setUniformValue1i("prevTex", 1)
                scatter.setUniformValue1i("prevCol", 2)
                scatter.setUniformValue1i("layerTex", 3)
                f.glUniform4i(scatter.uniformLocation("box"), box.x(), box.y(), box.width(), box.height())
                scatter.setUniformValue("centre", float(x), float(y))
                scatter.setUniformValue1f("radius", float(r))
                scatter.setUniformValue1f("level", float(level))
                scatter.setUniformValue1f("strength", float(strength))
                scatter.setUniformValue("ahead", float(mx), float(my))
                scatter.setUniformValue("size", float(w), float(h))
                scatter.setUniformValue1f("spill", self._PLOUGH_SPILL)
                self._plough_foot_uniforms(scatter, foot, f, r)
                pvao.bind()
                f.glEnable(0x8642)                          # GL_PROGRAM_POINT_SIZE
                for part in (0, 1):
                    scatter.setUniformValue1i("part", part)
                    f.glDrawArrays(0x0000, 0, box.width() * box.height())      # GL_POINTS
                f.glDisable(0x8642)
                pvao.release()
                scatter.release()
                # ... settled (as it is now, round where it went: read while written)
                f.glDisable(GL_BLEND)
                self._plough_copy_prev(f, ef, st, reach.adjusted(-1, -1, 1, 1).intersected(whole))
                f.glEnable(GL_SCISSOR_TEST)
                f.glScissor(reach.x(), reach.y(), reach.width(), reach.height())
                settle.bind()
                settle.setUniformValue("matrix", unit_matrix)
                settle.setUniformValue1i("packedTex", 0)
                settle.setUniformValue1i("prevTex", 1)
                settle.setUniformValue1i("prevCol", 2)
                settle.setUniformValue1f("spread", 0.15)     # (0.3 spread the pile out again, away from the edge)
                tvao.bind()
                f.glDrawArrays(0x0005, 0, 4)
                tvao.release()
                settle.release()
                f.glDisable(GL_SCISSOR_TEST)
            f.glDisable(GL_BLEND)
            for unit in (5, 4, 3, 2, 1, 0):
                f.glActiveTexture(GL_TEXTURE0 + unit)
                f.glBindTexture(GL_TEXTURE_2D, 0)
            f.glFlush()         # (wet hairs read the paint pushed from the other context: gpu_flat.WetCarry)
        finally:
            f.glBindFramebuffer(0x8D40, self._grab_fbo or self.defaultFramebufferObject())

    def plough_fields(self, packed_tex, box):
        """What the stroke's push did inside *box* (the map's px), for memory:
        a float array (h, w, 2) - the share of what was there scraped off, and
        the thickness added. The thickness map must not have the push in it yet.
        The context must be current."""
        fbo = self.plough_fields_card(packed_tex, box)
        return None if fbo is None else self.plough_fields_read(fbo)

    def plough_fields_card(self, packed_tex, box):
        """As plough_fields, kept on the card: a half-float framebuffer the
        size of *box* (no reading back - the pen-up pays nothing for it;
        plough_fields_read when memory wants it). The context must be current."""
        from PySide6.QtGui import QMatrix4x4, QTransform
        st = self.__dict__.get('_plough')
        if st is None or box is None or box.isEmpty():
            return None
        GL_TEXTURE_2D, GL_TEXTURE0 = 0x0DE1, 0x84C0
        f = self.context().functions()
        fbo = self._float_fbo(box.width(), box.height())
        prog, vao, _buf = self._plough_kits['fields']
        fbo.bind()
        try:
            f.glDisable(0x0C11)
            f.glDisable(0x0BE2)
            f.glViewport(0, 0, box.width(), box.height())
            f.glActiveTexture(GL_TEXTURE0 + 1)
            f.glBindTexture(GL_TEXTURE_2D, st['field'].texture())
            f.glActiveTexture(GL_TEXTURE0)
            f.glBindTexture(GL_TEXTURE_2D, int(packed_tex))
            prog.bind()
            prog.setUniformValue("matrix", QMatrix4x4(QTransform(2.0, 0, 0, 2.0, -1.0, -1.0)))
            prog.setUniformValue1i("packedTex", 0)
            prog.setUniformValue1i("ploughTex", 1)
            f.glUniform2i(prog.uniformLocation("origin"), box.x(), box.y())
            vao.bind()
            f.glDrawArrays(0x0005, 0, 4)
            vao.release()
            prog.release()
            f.glActiveTexture(GL_TEXTURE0 + 1)
            f.glBindTexture(GL_TEXTURE_2D, 0)
            f.glActiveTexture(GL_TEXTURE0)
        finally:
            f.glBindFramebuffer(0x8D40, self._grab_fbo or self.defaultFramebufferObject())
        return fbo

    def plough_colour_card(self, box):
        """The paint pushed inside *box* (the map's px) as memory lays it over
        the layer: an 8-bit framebuffer (premultiplied), kept on the card until
        plough_colour_read. The context must be current."""
        from PySide6.QtGui import QMatrix4x4, QTransform
        from PySide6.QtOpenGL import QOpenGLFramebufferObject
        st = self.__dict__.get('_plough')
        if st is None or box is None or box.isEmpty():
            return None
        GL_TEXTURE_2D, GL_TEXTURE0 = 0x0DE1, 0x84C0
        f = self.context().functions()
        fbo = QOpenGLFramebufferObject(box.width(), box.height())
        if not fbo.isValid():
            return None
        prog, vao, _buf = self._plough_kits['colour']
        fbo.bind()
        try:
            f.glDisable(0x0C11)
            f.glDisable(0x0BE2)
            f.glViewport(0, 0, box.width(), box.height())
            f.glActiveTexture(GL_TEXTURE0)
            f.glBindTexture(GL_TEXTURE_2D, st['field'].textures()[1])
            prog.bind()
            prog.setUniformValue("matrix", QMatrix4x4(QTransform(2.0, 0, 0, 2.0, -1.0, -1.0)))
            prog.setUniformValue1i("ploughCol", 0)
            f.glUniform2i(prog.uniformLocation("origin"), box.x(), box.y())
            vao.bind()
            f.glDrawArrays(0x0005, 0, 4)
            vao.release()
            prog.release()
            f.glBindTexture(GL_TEXTURE_2D, 0)
        finally:
            f.glBindFramebuffer(0x8D40, self._grab_fbo or self.defaultFramebufferObject())
        return fbo

    def plough_colour_read(self, fbo):
        """plough_colour_card's framebuffer read back: a premultiplied QImage
        (row 0 = the map's row box.y). The context must be current."""
        from PySide6.QtGui import QImage
        try:
            img = fbo.toImage(False)
        finally:
            self.context().functions().glBindFramebuffer(0x8D40, self._grab_fbo or self.defaultFramebufferObject())
        return img.convertToFormat(QImage.Format_ARGB32_Premultiplied)

    def plough_fields_read(self, fbo):
        """plough_fields_card's framebuffer read back: (h, w, 2) floats. The
        context must be current."""
        import numpy as np
        from PySide6.QtGui import QImage
        try:
            img = fbo.toImage(False)                        # (row 0 = the map's row box.y)
        finally:
            self.context().functions().glBindFramebuffer(0x8D40, self._grab_fbo or self.defaultFramebufferObject())
        if img.format() != QImage.Format_RGBA32FPx4:
            img = img.convertToFormat(QImage.Format_RGBA32FPx4)
        a = np.frombuffer(img.constBits(), np.float32, count=img.bytesPerLine() // 4 * img.height())
        a = a.reshape(img.height(), img.bytesPerLine() // 4)[:, :img.width() * 4].reshape(img.height(), img.width(), 4)
        return np.ascontiguousarray(a[:, :, :2])

    def lay_on_card(self, image, note, stroke_tex, stroke_size, to_image, relief=None, sync=None, amount=None,
                    plough=None, erase=False, no_stroke=False):
        """Texture *stroke_tex* (*stroke_size*: its w, h; row 0 = top,
        premultiplied) laid into *image*'s texture through *to_image* (stroke
        px -> image px): over it - or, *relief* = (levelled, thickness), as
        thickness into a packed thickness map. *note*: the image's (it must be
        up to date: nothing waiting to go up). *sync*: the stroke's fence.
        *no_stroke*: nothing of the stroke itself - only *plough*, the paint it
        pushed, is laid (its own paint still runs on a wet canvas).
        The QRect of the image changed (empty: none of it), or None when it
        cannot - then nothing was changed."""
        if self.failed or not self.active or getattr(self, '_lay_failed', False):
            return None
        deep = image.format() == image.Format.Format_RGBA64_Premultiplied      # (16 bits a channel)
        if (image.format() != image.Format.Format_ARGB32_Premultiplied and not deep) or note is None:
            return None
        serial = image.cacheKey() >> 32
        kept = (getattr(self, '_textures', None) or {}).get(serial)
        w, h = image.width(), image.height()
        if (kept is None or kept[1] != (w, h) or note.get('all') or note.get('rects')
                or note.get('key') != image.cacheKey()):
            return None
        back, ok = to_image.inverted()
        if not ok:
            return None
        sw, sh = stroke_size
        box = to_image.mapRect(QRectF(0, 0, sw, sh)).toAlignedRect().adjusted(-1, -1, 1, 1).intersected(
            QRect(0, 0, w, h))
        if plough is not None:
            box = box.united(plough[1]).intersected(QRect(0, 0, w, h))     # (⛰ the paint it pushed: past its edge)
        if box.isEmpty():
            return box
        from PySide6.QtGui import QMatrix4x4, QTransform
        from PySide6.QtOpenGL import QOpenGLFramebufferObject
        GL_TEXTURE_2D, GL_TEXTURE0, GL_BLEND, GL_SCISSOR_TEST, GL_DEPTH_TEST = 0x0DE1, 0x84C0, 0x0BE2, 0x0C11, 0x0B71
        GL_LINEAR, GL_CLAMP = 0x2601, 0x812F
        done = False
        try:
            self.makeCurrent()
            f = self.context().functions()
            if sync is not None:
                from random_image_viewer.drawing import gpu_paint
                gpu_paint.shared().wait_gpu(sync)       # (the stroke's last draws, before it is sampled here)
            kit = self.__dict__.get('_lay_kit')
            if kit is None:
                kit = self._lay_kit = self._quad_program('lay', self._LAY_FRAG)
            prog, vao, _buf = kit
            # (the piece is worked out in a buffer as deep as the layer's texture)
            temp_name = '_lay_temp16' if deep else '_lay_temp'
            temp = self.__dict__.get(temp_name)
            if temp is None or temp.width() < box.width() or temp.height() < box.height():
                tw = max(box.width(), temp.width() if temp is not None else 256)
                th = max(box.height(), temp.height() if temp is not None else 256)
                setattr(self, temp_name, None)
                if deep:
                    from PySide6.QtOpenGL import QOpenGLFramebufferObjectFormat
                    fmt = QOpenGLFramebufferObjectFormat()
                    fmt.setInternalTextureFormat(0x805B)        # GL_RGBA16
                    temp = QOpenGLFramebufferObject(tw, th, fmt)
                else:
                    temp = QOpenGLFramebufferObject(tw, th)
                setattr(self, temp_name, temp)
                if not temp.isValid():
                    raise RuntimeError("no framebuffer")
            tex = kept[0]
            atex = self._amount_texture(amount) if (amount is not None and relief is not None) else None
            temp.bind()
            f.glViewport(0, 0, box.width(), box.height())
            f.glDisable(GL_BLEND)
            f.glDisable(GL_SCISSOR_TEST)
            f.glDisable(GL_DEPTH_TEST)
            f.glActiveTexture(GL_TEXTURE0 + 1)
            f.glBindTexture(GL_TEXTURE_2D, int(stroke_tex))
            for name, value in ((0x2801, GL_LINEAR), (0x2800, GL_LINEAR), (0x2802, GL_CLAMP), (0x2803, GL_CLAMP)):
                f.glTexParameteri(GL_TEXTURE_2D, name, value)
            f.glActiveTexture(GL_TEXTURE0)
            f.glBindTexture(GL_TEXTURE_2D, tex.textureId())
            prog.bind()
            prog.setUniformValue("matrix", QMatrix4x4(QTransform(2.0, 0, 0, 2.0, -1.0, -1.0)))
            prog.setUniformValue1i("dstTex", 0)
            prog.setUniformValue1i("srcTex", 1)
            prog.setUniformValue("boxOrigin", float(box.x()), float(box.y()))
            prog.setUniformValue("boxSize", float(box.width()), float(box.height()))
            prog.setUniformValue("dstSize", float(w), float(h))
            prog.setUniformValue("srcSize", float(sw), float(sh))
            prog.setUniformValue("rowX", float(back.m11()), float(back.m21()), float(back.dx()))
            prog.setUniformValue("rowY", float(back.m12()), float(back.m22()), float(back.dy()))
            prog.setUniformValue1i("kind", 0 if relief is None else 1)
            prog.setUniformValue1f("eraseK", 1.0 if (erase and relief is None) else 0.0)   # 🧽 (the rub, out of the colour)
            prog.setUniformValue1f("noSrc", 1.0 if no_stroke else 0.0)
            prog.setUniformValue1f("o1", float(relief[0]) if relief is not None else 0.0)
            prog.setUniformValue1f("o2", float(relief[1]) if relief is not None else 0.0)
            prog.setUniformValue1f("knifeR", float(relief[2]) if (relief is not None and len(relief) > 2) else 0.0)
            if atex is not None:
                f.glActiveTexture(GL_TEXTURE0 + 2)
                f.glBindTexture(GL_TEXTURE_2D, atex.textureId())
                f.glActiveTexture(GL_TEXTURE0)
                prog.setUniformValue1i("amtTex", 2)
                prog.setUniformValue1i("hasAmt", 1)
                prog.setUniformValue("amtX", *[float(v) for v in amount['X']])
                prog.setUniformValue("amtY", *[float(v) for v in amount['Y']])
                prog.setUniformValue1f("combK", float(amount.get('comb', 0.0)))
                prog.setUniformValue1f("combW", float(amount.get('combW', 0.0)))
                own = amount.get('hairs') or HAIRS
                prog.setUniformValue("combPh", *[float(v) for v in own[0]])
                prog.setUniformValue("combSh", *[float(v) for v in own[1]])
                prog.setUniformValue("amtCells", float(amount['image'].width()), float(amount['image'].height()))
            else:
                prog.setUniformValue1i("hasAmt", 0)
            if plough is not None and relief is not None:
                f.glActiveTexture(GL_TEXTURE0 + 3)
                f.glBindTexture(GL_TEXTURE_2D, int(plough[0]))
                f.glActiveTexture(GL_TEXTURE0)
                prog.setUniformValue1i("ploughTex", 3)
                prog.setUniformValue1i("hasPlough", 1)
            else:
                prog.setUniformValue1i("hasPlough", 0)
            if plough is not None and relief is None:
                f.glActiveTexture(GL_TEXTURE0 + 4)
                f.glBindTexture(GL_TEXTURE_2D, int(plough[0]))
                f.glActiveTexture(GL_TEXTURE0)
                prog.setUniformValue1i("pushColTex", 4)
                prog.setUniformValue1i("hasPushCol", 1)
            else:
                prog.setUniformValue1i("hasPushCol", 0)
            vao.bind()
            f.glDrawArrays(0x0005, 0, 4)                # GL_TRIANGLE_STRIP
            vao.release()
            prog.release()
            if atex is not None:
                f.glActiveTexture(GL_TEXTURE0 + 2)
                f.glBindTexture(GL_TEXTURE_2D, 0)
                f.glActiveTexture(GL_TEXTURE0)
            if plough is not None:
                f.glActiveTexture(GL_TEXTURE0 + (3 if relief is not None else 4))
                f.glBindTexture(GL_TEXTURE_2D, 0)
                f.glActiveTexture(GL_TEXTURE0)
            # ... and that piece into the layer's own texture (the framebuffer read is the temp one)
            f.glBindTexture(GL_TEXTURE_2D, tex.textureId())
            f.glCopyTexSubImage2D(GL_TEXTURE_2D, 0, box.x(), box.y(), 0, 0, box.width(), box.height())
            f.glActiveTexture(GL_TEXTURE0 + 1)
            f.glBindTexture(GL_TEXTURE_2D, 0)
            f.glActiveTexture(GL_TEXTURE0)
            f.glBindTexture(GL_TEXTURE_2D, 0)
            tex._mips_stale = True
            # (a number never used before: whoever laid this can tell later whether
            # the texture still is what it left - a texture sent up whole again from
            # memory loses its number, see _layer_texture)
            revs = self.__dict__.setdefault('_card_revs', {})
            GpuView._card_seq += 1
            revs[serial] = GpuView._card_seq
            if len(revs) > 256:
                for old in [k for k in revs if k not in self._textures]:
                    del revs[old]
            done = True
        except Exception as e:
            print(f"\U0001F3AE a stroke laid into its layer on the card: off ({e!r})")
            self._lay_failed = True
        finally:
            try:
                self.context().functions().glBindFramebuffer(0x8D40, self.defaultFramebufferObject())
                self.doneCurrent()
            except Exception:
                pass
        if not done:
            return None
        self._full = True
        return box

    def read_card(self, image, box):
        """*box* of *image*'s texture as the card holds it now - what
        lay_on_card left there - read back: a QImage of the image's format
        (row 0 = the box's top), or None when it cannot. For memory catching
        up with the card: the piece copied, not worked out again on the CPU."""
        if self.failed or not self.active or getattr(self, '_lay_failed', False):
            return None
        deep = image.format() == image.Format.Format_RGBA64_Premultiplied
        if image.format() != image.Format.Format_ARGB32_Premultiplied and not deep:
            return None
        serial = image.cacheKey() >> 32
        kept = (getattr(self, '_textures', None) or {}).get(serial)
        w, h = image.width(), image.height()
        box = QRect(box).intersected(QRect(0, 0, w, h))
        if kept is None or kept[1] != (w, h) or box.isEmpty():
            return None
        from PySide6.QtGui import QMatrix4x4, QTransform
        from PySide6.QtOpenGL import QOpenGLFramebufferObject
        from random_image_viewer.drawing import gpu_paint
        GL_TEXTURE_2D, GL_TEXTURE0, GL_BLEND, GL_SCISSOR_TEST, GL_DEPTH_TEST = 0x0DE1, 0x84C0, 0x0BE2, 0x0C11, 0x0B71
        out = None
        try:
            self.makeCurrent()
            f = self.context().functions()
            kit = self.__dict__.get('_lay_kit')
            if kit is None:
                kit = self._lay_kit = self._quad_program('lay', self._LAY_FRAG)
            prog, vao, _buf = kit
            temp_name = '_lay_temp16' if deep else '_lay_temp'
            temp = self.__dict__.get(temp_name)
            if temp is None or temp.width() < box.width() or temp.height() < box.height():
                tw = max(box.width(), temp.width() if temp is not None else 256)
                th = max(box.height(), temp.height() if temp is not None else 256)
                setattr(self, temp_name, None)
                if deep:
                    from PySide6.QtOpenGL import QOpenGLFramebufferObjectFormat
                    fmt = QOpenGLFramebufferObjectFormat()
                    fmt.setInternalTextureFormat(0x805B)        # GL_RGBA16
                    temp = QOpenGLFramebufferObject(tw, th, fmt)
                else:
                    temp = QOpenGLFramebufferObject(tw, th)
                setattr(self, temp_name, temp)
                if not temp.isValid():
                    raise RuntimeError("no framebuffer")
            tex = kept[0]
            temp.bind()
            f.glViewport(0, 0, box.width(), box.height())
            f.glDisable(GL_BLEND)
            f.glDisable(GL_SCISSOR_TEST)
            f.glDisable(GL_DEPTH_TEST)
            f.glActiveTexture(GL_TEXTURE0 + 1)
            f.glBindTexture(GL_TEXTURE_2D, tex.textureId())
            f.glActiveTexture(GL_TEXTURE0)
            f.glBindTexture(GL_TEXTURE_2D, tex.textureId())
            prog.bind()
            prog.setUniformValue("matrix", QMatrix4x4(QTransform(2.0, 0, 0, 2.0, -1.0, -1.0)))
            prog.setUniformValue1i("dstTex", 0)
            prog.setUniformValue1i("srcTex", 1)
            prog.setUniformValue("boxOrigin", float(box.x()), float(box.y()))
            prog.setUniformValue("boxSize", float(box.width()), float(box.height()))
            prog.setUniformValue("dstSize", float(w), float(h))
            prog.setUniformValue("srcSize", float(w), float(h))
            prog.setUniformValue1i("kind", 2)
            prog.setUniformValue1i("hasAmt", 0)
            prog.setUniformValue1i("hasPlough", 0)
            prog.setUniformValue1i("hasPushCol", 0)
            vao.bind()
            f.glDrawArrays(0x0005, 0, 4)                # GL_TRIANGLE_STRIP
            vao.release()
            prog.release()
            f.glActiveTexture(GL_TEXTURE0 + 1)
            f.glBindTexture(GL_TEXTURE_2D, 0)
            f.glActiveTexture(GL_TEXTURE0)
            f.glBindTexture(GL_TEXTURE_2D, 0)
            out = gpu_paint.read_pixels(f, temp, QRect(0, 0, box.width(), box.height()))
        except Exception as e:
            print(f"\U0001F3AE a layer's piece read back from the card: off ({e!r})")
            out = None
        finally:
            try:
                self.context().functions().glBindFramebuffer(0x8D40, self.defaultFramebufferObject())
                self.doneCurrent()
            except Exception:
                pass
        return out

    def _layer_texture(self, image, note):
        """*image*'s texture, brought up to date (see _canvas_note)."""
        from PySide6.QtOpenGL import QOpenGLTexture
        GL_TEXTURE_2D, GL_BGRA, GL_UNSIGNED_BYTE = 0x0DE1, 0x80E1, 0x1401
        GL_UNPACK_ROW_LENGTH, GL_UNPACK_ALIGNMENT = 0x0CF2, 0x0CF5
        if not hasattr(self, '_textures'):
            self._textures = {}
        # (16 bits a channel: a layer's image with the setting on - its texture as deep)
        deep = image.format() == image.Format.Format_RGBA64_Premultiplied
        if image.format() != image.Format.Format_ARGB32_Premultiplied and not deep:
            return None
        serial = image.cacheKey() >> 32
        w, h = image.width(), image.height()
        kept = self._textures.get(serial)
        f = self.context().functions()
        full = (kept is None or kept[1] != (w, h) or note.get('all')
                or note.get('key') != image.cacheKey())
        if full:
            if kept is not None:
                kept[0].destroy()
            (self.__dict__.get('_card_revs') or {}).pop(serial, None)   # (as memory has it, from here)
            tex = QOpenGLTexture(QOpenGLTexture.Target2D)
            tex.setFormat(QOpenGLTexture.RGBA16_UNorm if deep else QOpenGLTexture.RGBA8_UNorm)
            tex.setSize(w, h)
            mip = note.get('mip', True)        # the live stroke (drawn 1:1) needs none
            tex.setMipLevels(tex.maximumMipLevels() if mip else 1)
            if deep:
                tex.allocateStorage(QOpenGLTexture.RGBA, QOpenGLTexture.UInt16)
            else:
                tex.allocateStorage(QOpenGLTexture.BGRA, QOpenGLTexture.UInt8)
            tex.setMinMagFilters(QOpenGLTexture.LinearMipMapLinear if mip else QOpenGLTexture.Linear,
                                 QOpenGLTexture.Linear)
            tex.setWrapMode(QOpenGLTexture.ClampToEdge)
            rects = [QRect(0, 0, w, h)]
            self._textures[serial] = kept = (tex, (w, h))
        else:
            tex = kept[0]
            rects = [r.intersected(QRect(0, 0, w, h)) for r in note.get('rects', [])]
            rects = [r for r in rects if not r.isEmpty()]
        if rects:
            f.glBindTexture(GL_TEXTURE_2D, tex.textureId())
            f.glPixelStorei(GL_UNPACK_ALIGNMENT, 4)
            for r in rects:
                # Just the rectangle, as a small image of its own: handed a
                # slice of the whole image, the binding copied all the rest
                # of it (megabytes) for every upload.
                piece = image if r == image.rect() else image.copy(r)
                if deep:
                    # (QImage's RGBA64: R G B A, a 16-bit word each, as the machine has them)
                    f.glPixelStorei(GL_UNPACK_ROW_LENGTH, piece.bytesPerLine() // 8)
                    f.glTexSubImage2D(GL_TEXTURE_2D, 0, r.x(), r.y(), r.width(), r.height(),
                                      0x1908, 0x1403, piece.constBits())     # GL_RGBA, GL_UNSIGNED_SHORT
                    continue
                f.glPixelStorei(GL_UNPACK_ROW_LENGTH, piece.bytesPerLine() // 4)
                f.glTexSubImage2D(GL_TEXTURE_2D, 0, r.x(), r.y(), r.width(), r.height(),
                                  GL_BGRA, GL_UNSIGNED_BYTE, piece.constBits())
            f.glPixelStorei(GL_UNPACK_ROW_LENGTH, 0)
            if note.get('mip', True):
                # made when a zoom needs them (see _sharp_filter): shown at
                # half size or more they are not used, and making them over a
                # whole layer image (7.7 MP at 4K) after every stroke was waste
                tex._mips_stale = True
        note['key'] = image.cacheKey()
        note['rects'] = []
        note['all'] = False
        self._used_textures.add(serial)
        return tex

    def _draw_layer_texture(self, p, image, note, transform, opacity, area):
        """Draw a layer's texture through *transform* (image px -> canvas
        coords) at *opacity*, premultiplied, clipped to *area*. False when
        it cannot (then QPainter draws it the plain way)."""
        try:
            from PySide6.QtGui import QMatrix4x4, QTransform
            from PySide6.QtOpenGL import QOpenGLTextureBlitter
            GL_BLEND, GL_SCISSOR_TEST = 0x0BE2, 0x0C11
            GL_ONE, GL_ONE_MINUS_SRC_ALPHA, GL_CONSTANT_ALPHA = 1, 0x0303, 0x8003
            p.beginNativePainting()
            try:
                tex = self._layer_texture(image, note)
                if tex is None:
                    return False
                self._sharp_filter(tex, transform)
                spec = note.get('tooth')
                if spec is not None and not self._tooth_failed:
                    try:
                        # the stroke being drawn on this very layer (or its paint still
                        # flowing), if it is: (texture id, w, h, k, x0, y0, alpha)
                        live = None
                        merge = getattr(self, 'live_merge_tooth', None)
                        if merge is not None:
                            try:
                                live = merge(self, image, area)
                            except Exception as e:
                                print(f"\U0001F3AE live stroke not laid into its layer: {e}")
                        self._draw_toothed(image, tex, spec, transform, opacity, area, live=live)    # 🧵
                        if live is not None:
                            self._live_merged = True        # (the overlay leaves it out this frame)
                        return True
                    except Exception as e:
                        print(f"🧵 Tooth on the graphics card off: {e}")
                        self._tooth_failed = True
                erasing = getattr(self, 'live_erasing', None)
                merge = getattr(self, 'live_merge_tooth', None)
                if erasing is not None and merge is not None and not self._tooth_failed and erasing():
                    # 🧽 the eraser on this (plain) layer: the rub taken out of it - the tooth
                    # shader with no tooth, as a toothed layer's above
                    try:
                        live = merge(self, image, area)
                        if live is not None and self.live_erase:
                            self._draw_toothed(image, tex, None, transform, opacity, area, live=live)
                            self._live_merged = True
                            return True
                    except Exception as e:
                        print(f"\U0001F9FD the rub not taken out of its layer on the card: {e}")
                        self._tooth_failed = True
                self._blit(tex.textureId(), image.width(), image.height(), transform, opacity, area)
                return True
            finally:
                p.endNativePainting()
        except Exception as e:
            print(f"🎮 Layer textures off (drawn the plain way): {e}")
            self._textures_failed = True
            return False

    _MIP_BELOW = 0.5        # screen px per texture px under which the mipmaps come in

    def _sharp_filter(self, tex, transform):
        """The full-size image alone (bilinear) while it is shown at half its
        size or more; the mipmaps only zoomed further out. Trilinear all the
        time blended in the half-size copy already at 0.8 (a layer image
        1.25x the picture, shown about 1:1): a third of every pixel from a
        copy at half the resolution - the soft look next to HeavyPaint's."""
        from PySide6.QtOpenGL import QOpenGLTexture
        if tex.mipLevels() <= 1:
            return
        k = math.sqrt(abs(transform.determinant())) * self.devicePixelRatioF()
        want = (QOpenGLTexture.Linear if k >= self._MIP_BELOW
                else QOpenGLTexture.LinearMipMapLinear)
        if want != QOpenGLTexture.Linear and getattr(tex, '_mips_stale', True):
            tex.generateMipMaps()       # zoomed out: now they are wanted
            tex._mips_stale = False
        if tex.minificationFilter() != want:
            tex.setMinificationFilter(want)

    def draw_texture_id(self, p, texture_id, w, h, transform, opacity, area):
        """A texture of another context (shared - the GPU stroke's preview)
        drawn like a layer's (see _blit). False when it cannot."""
        try:
            p.beginNativePainting()
            try:
                self._blit(texture_id, w, h, transform, opacity, area)
                return True
            finally:
                p.endNativePainting()
        except Exception as e:
            print(f"🎮 GPU stroke not drawn: {e}")
            return False

    @staticmethod
    def _device_size(W, H, dpr):
        """The canvas in real pixels, as Qt sizes what is drawn into: half a
        pixel rounds up. Never round() - it goes to the even number, so at
        150 % every other odd height came out a row short (1011 high: 1516,
        not 1517): the scissor a row off QPainter's clip, and each piece
        redrawn while painting left one row of bare sheet - a line."""
        size = QSize(W, H) * dpr
        return size.width(), size.height()

    @staticmethod
    def _clip_space(W, H, dpr):
        """Canvas coords -> clip space of the viewport, which is whole real
        pixels: 1329 high at 150 % is 1994 of them, not 1993.5 - taken as
        that, every texture was stretched half a pixel down the window, and
        a layer shown 1:1 had its rows between two."""
        from PySide6.QtGui import QTransform
        dw, dh = GpuView._device_size(W, H, dpr)
        return QTransform(2.0 * dpr / dw, 0, 0, -2.0 * dpr / dh, -1.0, 1.0)

    def _blit(self, texture_id, w, h, transform, opacity, area):
        """Texture *texture_id* (w x h, row 0 = top, premultiplied) through
        *transform* (texture px -> canvas coords) at *opacity*, clipped to
        *area*. Native painting must be on."""
        from PySide6.QtGui import QMatrix4x4, QTransform
        from PySide6.QtOpenGL import QOpenGLTextureBlitter
        GL_BLEND, GL_SCISSOR_TEST = 0x0BE2, 0x0C11
        GL_ONE, GL_ONE_MINUS_SRC_ALPHA, GL_CONSTANT_ALPHA = 1, 0x0303, 0x8003
        if True:
            if True:
                if getattr(self, '_blitter', None) is None:
                    self._blitter = QOpenGLTextureBlitter()
                    self._blitter.create()
                f = self.context().functions()
                dpr = self.devicePixelRatioF()
                W, H = self.width(), self.height()
                dw, dh = self._device_size(W, H, dpr)
                f.glViewport(0, 0, dw, dh)
                if area is not None:
                    dev = getattr(self, '_area_dev', None)
                    if dev is None:
                        dev = QRect(math.floor(area.x() * dpr), math.floor(area.y() * dpr),
                                    math.ceil(area.width() * dpr), math.ceil(area.height() * dpr))
                    f.glEnable(GL_SCISSOR_TEST)
                    f.glScissor(dev.x(), dh - dev.y() - dev.height(), dev.width(), dev.height())
                # The blitter's quad (-1..1) -> image px -> canvas -> clip space.
                quad = QTransform(w / 2.0, 0, 0, h / 2.0, w / 2.0, h / 2.0)
                clip = self._clip_space(W, H, dpr)
                matrix = QMatrix4x4(quad * transform * clip)
                f.glEnable(GL_BLEND)
                # Premultiplied, at the layer's opacity: colour * opacity
                # (the constant), what is under kept by 1 - alpha * opacity
                # (the blitter scales alpha by its opacity).
                f.glBlendColor(0.0, 0.0, 0.0, float(opacity))
                f.glBlendFuncSeparate(GL_CONSTANT_ALPHA, GL_ONE_MINUS_SRC_ALPHA, GL_ONE, GL_ONE_MINUS_SRC_ALPHA)
                b = self._blitter
                b.bind()
                b.setOpacity(float(opacity))
                b.blit(texture_id, matrix, QOpenGLTextureBlitter.OriginBottomLeft)
                b.release()
                if area is not None:
                    f.glDisable(GL_SCISSOR_TEST)

    # -- layer blend modes, on the graphics card --------------------------
    #
    # QPainter on OpenGL knows SourceOver and little else: a layer in
    # Multiply, Screen, Overlay ... was not drawn at all. Here a shader does
    # what the CPU's QPainter does: what is drawn so far is copied to a
    # texture, and the layer goes on with the W3C compositing formula
    #   out = (1 - Sa) D + (1 - Da) S + Sa Da B(Sc, Dc)     (premultiplied)
    # B being the mode's blend of the unpremultiplied colours.

    _BLEND_IDS = None
    _blend_failed = False

    @classmethod
    def _blend_id(cls, mode):
        if cls._BLEND_IDS is None:
            M = QPainter
            cls._BLEND_IDS = {
                M.CompositionMode_Multiply: 1, M.CompositionMode_Screen: 2,
                M.CompositionMode_Overlay: 3, M.CompositionMode_SoftLight: 4,
                M.CompositionMode_HardLight: 5, M.CompositionMode_Darken: 6,
                M.CompositionMode_Lighten: 7, M.CompositionMode_ColorDodge: 8,
                M.CompositionMode_ColorBurn: 9, M.CompositionMode_Difference: 10,
                M.CompositionMode_Exclusion: 11, M.CompositionMode_Plus: 12}
        return cls._BLEND_IDS.get(mode)

    _BLEND_FRAG = """
        uniform sampler2D src;
        uniform sampler2D dst;
        uniform vec2 dstSize;
        uniform float opacity;
        uniform int mode;
        float soft(float s, float d) {
            if (s <= 0.5) return d - (1.0 - 2.0 * s) * d * (1.0 - d);
            float e = d <= 0.25 ? ((16.0 * d - 12.0) * d + 4.0) * d : sqrt(d);
            return d + (2.0 * s - 1.0) * (e - d);
        }
        float hard(float s, float d) {
            return s <= 0.5 ? 2.0 * s * d : 1.0 - 2.0 * (1.0 - s) * (1.0 - d);
        }
        float dodge(float s, float d) {
            if (d <= 0.0) return 0.0;
            if (s >= 1.0) return 1.0;
            return min(1.0, d / (1.0 - s));
        }
        float burn(float s, float d) {
            if (d >= 1.0) return 1.0;
            if (s <= 0.0) return 0.0;
            return 1.0 - min(1.0, (1.0 - d) / s);
        }
        float one(float s, float d) {
            if (mode == 1) return s * d;
            if (mode == 2) return s + d - s * d;
            if (mode == 3) return hard(d, s);
            if (mode == 4) return soft(s, d);
            if (mode == 5) return hard(s, d);
            if (mode == 6) return min(s, d);
            if (mode == 7) return max(s, d);
            if (mode == 8) return dodge(s, d);
            if (mode == 9) return burn(s, d);
            if (mode == 10) return abs(s - d);
            if (mode == 11) return s + d - 2.0 * s * d;
            return min(1.0, s + d);
        }
        uniform sampler2D live;     // the stroke being drawn on this layer (see _blend_layer)
        uniform int hasLive;
        uniform vec2 liveSize;      // its size (stroke px)
        uniform float liveK;        // stroke px per canvas px
        uniform vec2 liveOrigin;    // canvas coords of its top-left
        uniform float liveAlpha;
        uniform float liveErase;    // 1: the eraser's rub - taken out of the layer, not laid into it
        uniform float dpr;
        vec4 blended(vec2 tc, vec2 frag) {
            vec4 s = TEX(src, tc);
            if (hasLive == 1 && liveErase > 0.5) {
                // 🧽 the eraser's rub: out of the layer first, the tooth then over what is
                // left (as the layer shows it once the rub is part of it)
                vec2 cp = vec2(frag.x, dstSize.y - frag.y) / dpr;
                vec2 uv = (cp - liveOrigin) * liveK / liveSize;
                if (uv.x >= 0.0 && uv.y >= 0.0 && uv.x <= 1.0 && uv.y <= 1.0)
                    s *= 1.0 - TEX(live, uv).a * liveAlpha;
            }
            s = tooth(s, tc);                       // (🧵 thin paint off the canvas's gaps)
            if (hasLive == 1 && liveErase < 0.5) {
                // the stroke laid into the layer first (plain painting
                // within it), then the two blended once - as when the pen
                // lifts. Laid over the blended view instead, Overlay & co
                // applied twice where the layer had paint: dark, with seams.
                vec2 cp = vec2(frag.x, dstSize.y - frag.y) / dpr;
                vec2 uv = (cp - liveOrigin) * liveK / liveSize;
                if (uv.x >= 0.0 && uv.y >= 0.0 && uv.x <= 1.0 && uv.y <= 1.0) {
                    vec4 t = TEX(live, uv) * liveAlpha;
                    s = t + s * (1.0 - t.a);
                }
            }
            s = s * opacity;
            vec4 d = TEX(dst, frag / dstSize);
            vec3 sc = s.a > 0.0 ? s.rgb / s.a : vec3(0.0);
            vec3 dc = d.a > 0.0 ? d.rgb / d.a : vec3(0.0);
            vec3 b = vec3(one(sc.r, dc.r), one(sc.g, dc.g), one(sc.b, dc.b));
            return vec4((1.0 - s.a) * d.rgb + (1.0 - d.a) * s.rgb + s.a * d.a * b,
                        s.a + d.a - s.a * d.a);
        }
    """

    # -- ⛰ impasto lit on the graphics card --------------------------------
    #
    # A layer's colour and its thickness map (16 bits packed into R high, G
    # low - mipmapped, so a blur of it is one lookup with a bias) lit per
    # pixel every frame: nothing to work out on the CPU at a pen-up. See
    # impasto.py (light_height) for the model; this is the same, on the GPU.

    _IMPASTO_FRAG = """
        uniform sampler2D colour;
        uniform sampler2D height;
        uniform vec2 texel;         // 1 / the textures' size
        uniform float bump;         // slope per unit of thickness per texel
        uniform float detail;       // the hairs' fine relief (Grooves)
        uniform float edges;        // ridges along stroke edges
        uniform float gloss;
        uniform float occl;         // how dark the hollows get
        uniform float opacity;
        uniform vec3 L;             // to the light
        uniform vec3 Hv;            // half vector (light, eye)
        uniform float weaveK;       // the canvas's threads standing in thin paint's relief
        uniform float shadowK;      // the shadow thick paint casts
        uniform float reach;        // that shadow's length per unit of thickness, in the map's texels
        uniform float melt;         // wet: the fine relief run together
        uniform float showK;        // Show-through: how much thin paint lets what is under it show
        // The stroke being drawn on this layer (the GPU brush's own picture of it):
        // laid into the layer's colour and into its thickness here, exactly as it
        // will be when the pen lifts (_LAY_FRAG) - so the paint stands up, is lit
        // and covers the canvas under the brush, not only once the pen is up.
        uniform sampler2D live;
        uniform int hasLive;
        uniform vec2 liveSize;      // its size (stroke px)
        uniform float liveK;        // stroke px per canvas px
        uniform vec2 liveOrigin;    // canvas coords of its top-left
        uniform float liveAlpha;
        uniform float liveErase;    // 1: the eraser's rub - taken out of the layer, not laid into it
        uniform vec3 uvX;           // this layer's uv -> canvas coords
        uniform vec3 uvY;
        uniform float liveLevel;    // how much of the relief under it the stroke levels
        uniform float liveThick;    // the stroke's thickness
        uniform sampler2D amtTex;   // ... how often the brush passed each place so far (see _LAY_FRAG)
        uniform sampler2D ploughTex;    // ... the paint it has pushed so far (plough_step), the map's own px
        uniform int hasPlough;
        uniform sampler2D ploughCol;    // ... and that paint's colour (field 1)
        """ + GpuView_PUSHED_PAINT_FN + """
        uniform float combK;        // Furrows of the stroke being drawn (see _LAY_FRAG)
        uniform float combW;
        """ + FURROW_GLSL + """
#define AMT(uv) TEXB(amtTex, uv, 0.0)
        """ + FURROW_AT_GLSL + """
        uniform int hasAmt;
        uniform vec3 amtX;          // this layer's uv -> that picture's uv
        uniform vec3 amtY;
        vec4 liveAt(vec2 uv) {
            vec3 q = vec3(uv, 1.0);
            vec2 lu = (vec2(dot(uvX, q), dot(uvY, q)) - liveOrigin) * liveK / liveSize;
            if (lu.x < 0.0 || lu.y < 0.0 || lu.x > 1.0 || lu.y > 1.0) return vec4(0.0);
            return TEXB(live, lu, 0.0) * liveAlpha;
        }
        // the layer's colour, the stroke over it
        vec4 col(vec2 uv) {
            vec4 c = TEXB(colour, uv, 0.0);
            if (hasPlough == 1) {
                vec4 pp = pushedPaint(TEXB(ploughCol, uv, 0.0));       // ⛰ the paint it pushed
                c = pp + c * (1.0 - pp.a);
            }
            if (hasLive == 1) {
                vec4 t = liveAt(uv);
                c = liveErase > 0.5 ? c * (1.0 - t.a) : t + c * (1.0 - t.a);
            }
            return c;
        }
        uniform sampler2D weaveTile;    // the weave as it is laid over the view afterwards (weave.tile)
        uniform int hasCover;
        uniform float coverK;       // how much of it thick paint hides
        uniform float streakK;      // the bristles' streaks of colour as ridges (Grooves)
        uniform vec4 pic;           // this layer's uv -> picture px (origin, size)
        uniform float varyK;        // how uneven the grain, the rims and the gloss are over the picture
        uniform float tintK;        // how much the relief changes the paint's colour
        // Slow, uneven waves over the picture, 0..1 (sines only: the same to the last
        // bit in impasto._waves, for a file). *size*: picture px per radian.
        float waves(vec2 p, float size, vec2 ph) {
            vec2 q = p / size + ph;
            float a = sin(q.x + 1.7 * sin(q.y * 0.73 + 0.5)) * sin(q.y * 1.13 + 1.3 * sin(q.x * 0.61 + 2.1));
            float b = sin(q.x * 2.3 + q.y * 1.1 + 3.0 * a);
            return 0.5 + 0.5 * (0.6 * a + 0.4 * b);
        }
        // (2027-01-02) Nothing in real paint is the same everywhere: here the weave
        // stands more, there less; a stroke's lip is heavy for a stretch and gone
        // the next; the gloss has sunk in in patches. Set once a pixel, in lit().
        float vWeave = 1.0;
        float vDetail = 1.0;
        float vRim = 1.0;
        float vGloss = 1.0;
        // the paint's own lightness (its colour without its coverage)
        float lum(vec2 uv) {
            vec4 p = col(uv);
            return dot(p.rgb, vec3(0.299, 0.587, 0.114)) / max(p.a, 0.05);
        }
        // how thick the paint is here, 0 (a thin coat, in the weave) .. 1 (it fills the weave)
        float thick(float body) { return smoothstep(0.12, 0.5, body); }
        float pushed(vec2 uv, float bias) {
            // (no mipmaps: four lookups as far apart as the map's blur is wide)
            if (bias < 0.5) return TEXB(ploughTex, uv, 0.0).r;
            vec2 r = texel * (0.5 * exp2(bias));
            return 0.25 * (TEXB(ploughTex, uv + r, 0.0).r + TEXB(ploughTex, uv - r, 0.0).r
                           + TEXB(ploughTex, uv + vec2(r.x, -r.y), 0.0).r + TEXB(ploughTex, uv + vec2(-r.x, r.y), 0.0).r);
        }
        float th(vec2 uv, float bias) {
            vec4 p = TEXB(height, uv, bias);
            float H = (p.r * 65280.0 + p.g * 255.0) / 65535.0;
            if (hasPlough == 1) H = clamp(H + pushed(uv, bias), 0.0, 1.0);
            if (hasLive == 1) {
                // (the map is blurred by its mipmaps, the stroke has none: four
                // lookups as far apart as that blur is wide)
                float a;
                if (bias < 0.5) {
                    a = liveAt(uv).a;
                } else {
                    vec2 r = texel * (0.5 * exp2(bias));
                    a = 0.25 * (liveAt(uv + r).a + liveAt(uv - r).a
                                + liveAt(uv + vec2(r.x, -r.y)).a + liveAt(uv + vec2(-r.x, r.y)).a);
                }
                if (liveErase > 0.5) return H * (1.0 - a);     // (the rub takes the thickness with the paint)
                H *= 1.0 - a * liveLevel;
                float t = liveThick;
                if (hasAmt == 1) {
                    vec3 q = vec3(uv, 1.0);
                    vec2 auv = vec2(dot(amtX, q), dot(amtY, q));
                    vec4 am = TEXB(amtTex, auv, 0.0);
                    float c = 1.0 + 3.0 * am.r;
                    t = 1.0 - pow(max(1.0 - liveThick, 0.0), c);
                    // (a blurred lookup of the map: its furrows as fine as that blur fade too)
                    if (combK > 0.0) t *= 1.0 - combK * furrowAt(auv, amtCells, combW * exp2(-0.5 * max(bias - 0.8, 0.0)));
                }
                H = a * t + H * (1.0 - a * t);
            }
            return H;
        }
        // the canvas's threads (its height tile, as tooth() reads it), about their middle
        float threads(vec2 uv) {
            if (hasTooth == 0 || weaveK <= 0.0) return 0.0;
            vec3 q = vec3(uv, 1.0);
            vec2 t = vec2(dot(tX, q), dot(tY, q));
            if (t.x < 0.0 || t.y < 0.0 || t.x > hLimit.x || t.y > hLimit.y) return 0.0;
            return TOOTHTEX(toothMap, t).r - 0.5;
        }
        float rel(vec2 uv) {
            // Paint is a paste: it runs together. Its relief is its thickness run
            // together over several px (the body: soft, broad forms), the brush's
            // marks in that shallower (the hairs' grooves, a few px wide), and of
            // single specks and hairs only a trace. Lit speck by speck - a sparse tip,
            // a dry stroke, each hair its own wall - it was grit and foil, not paint.
            // (biases in the map's texels: half the colour's)
            float h0 = th(uv, 0.8);
            float mid = th(uv, 1.6);
            float body = th(uv, 2.6);
            if (melt > 0.0) {
                float run = th(uv, 3.2);
                h0 = mix(h0, run, melt);
                mid = mix(mid, run, melt);
                body = mix(body, run, melt);
            }
            float r = body + 0.75 * (mid - body) + 0.35 * detail * vDetail * (h0 - mid);
            float soft = th(uv, 3.2);
            r += edges * vRim * max(mid - soft, 0.0) * min(mid * 3.0, 1.0);
            // thin paint lies in the weave - the threads stand in its relief; thick paint fills them
            r += weaveK * vWeave * threads(uv) * (1.0 - thick(body));
            return r;
        }
        // how far a point *d* texels towards the light, standing higher, shadows this one
        float cast(vec2 uv, vec2 dir, float d, float here) {
            float up = th(uv + dir * d, 1.0 + 0.15 * d);
            return clamp(((up - here) * reach - d) / (0.6 * d + 1.0), 0.0, 1.0);
        }
        vec4 lit(vec2 uv) {
            vec4 c = tooth(col(uv), uv);                       // (🧵 thin paint off the gaps)
            if (c.a <= 0.0) return vec4(0.0);
            if (varyK > 0.0) {
                vec2 pp = pic.xy + uv * pic.zw;
                vWeave = max(1.0 + varyK * (waves(pp, 30.0, vec2(0.0)) * 2.0 - 1.0), 0.0);
                vDetail = max(1.0 + varyK * (waves(pp, 20.0, vec2(5.3, 1.9)) * 1.6 - 0.8), 0.0);
                vRim = max(1.0 + varyK * (waves(pp, 6.0, vec2(2.7, 8.1)) * 2.6 - 1.3), 0.0);
                vGloss = max(1.0 + varyK * (waves(pp, 55.0, vec2(9.4, 4.2)) * 1.4 - 0.7), 0.0);
            }
            vec2 dx = vec2(texel.x, 0.0), dy = vec2(0.0, texel.y);
            float gx = (rel(uv + dx) - rel(uv - dx)) * bump;
            float gy = (rel(uv + dy) - rel(uv - dy)) * bump;
            if (streakK > 0.0) {
                // Each hair carried its own load: the fine streaks of colour it combed
                // into the paint stand as ridges and grooves. Only the fine ones - the
                // slope over a texel less the slope over three, and never steep: an
                // edge between two colours is one low ridge, not a wall. (A solid
                // stroke's thickness is its coverage: flat, a slab, without this.)
                vec2 fx = vec2(texel.x, 0.0), fy = vec2(0.0, texel.y);
                vec2 g = vec2(lum(uv + fx) - lum(uv - fx) - (lum(uv + 3.0 * fx) - lum(uv - 3.0 * fx)) / 3.0,
                              lum(uv + fy) - lum(uv - fy) - (lum(uv + 3.0 * fy) - lum(uv - 3.0 * fy)) / 3.0);
                g = clamp(g, vec2(-0.04), vec2(0.04)) * (0.25 + 0.75 * thick(th(uv, 0.8)));
                gx += streakK * g.x;
                gy += streakK * g.y;
            }
            // Thin paint is a film: it has little relief of its own (a dry scumble's
            // specks, each lit as a tiny wall, made the paint a grainy foil). And no
            // slope is a cliff: steep ones are eased (SLOPE), gentle ones as they are.
            float film = 0.3 + 0.7 * thick(th(uv, 0.8));
            gx *= film;
            gy *= film;
            float ease = inversesqrt(1.0 + (gx * gx + gy * gy) / (1.5 * 1.5));
            gx *= ease;
            gy *= ease;
            vec3 n = normalize(vec3(-gx, -gy, 1.0));
            float wrap = 0.45;
            float now = max((dot(n, L) + wrap) / (1.0 + wrap), 0.0);
            float level = (L.z + wrap) / (1.0 + wrap);     // what flat paint gets
            // (a flank turned to the light is a little lighter, one turned away clearly
            // darker - paint is not a mirror: lit as much as shaded it bleached to white)
            float turn = (now - level) / level;
            float shade = 1.0 + (turn > 0.0 ? 0.45 : 0.9) * turn;
            float r0 = rel(uv);
            float around = th(uv, 3.6);
            float occ = clamp((around - r0) * occl, 0.0, 1.0);
            shade *= 1.0 - 0.38 * occ;
            if (tintK > 0.0) {
                // (2027-01-02) The relief is in the paint, not a light laid over a flat
                // picture: where it stands above what is around it there is more pigment -
                // richer; a furrow holds the paint the hairs left - deeper and darker (in
                // its own colour, not greyed). Flat paint, thick or thin: as it was picked.
                float d = clamp((th(uv, 1.0) - around) * 6.0, -1.0, 1.0) * (0.15 + 0.85 * thick(th(uv, 0.8)));
                vec3 pc0 = clamp(c.rgb / max(c.a, 0.0001), 0.0, 1.0);
                float l0 = dot(pc0, vec3(0.299, 0.587, 0.114));
                pc0 = clamp(vec3(l0) + (pc0 - vec3(l0)) * (1.0 + 0.45 * tintK * max(d, 0.0)), 0.0, 1.0);
                pc0 = pow(pc0, vec3(1.0 + 0.7 * tintK * max(-d, 0.0)));
                c.rgb = pc0 * c.a;
            }
            shade = clamp(shade, 0.5, 1.2);
            if (shadowK > 0.0) {
                vec2 dir = L.xy / max(length(L.xy), 0.0001) * texel;
                float here = th(uv, 1.0);
                float sh = max(max(cast(uv, dir, 1.5, here), cast(uv, dir, 3.0, here)),
                               max(cast(uv, dir, 5.0, here), cast(uv, dir, 8.0, here)));
                shade *= 1.0 - shadowK * sh;
            }
            vec3 sp = vec3(0.0);
            if (gloss > 0.0) {
                // Oil paint's shine is two things (2027-01-01: one tight white glint on
                // every ridge, the same everywhere, read as cling film over the picture):
                // a broad, soft sheen over the paint's forms, mostly in the paint's own
                // colour - and a small sparkle, whiter, only on the crests that stand
                // out. Neither on a glaze: see-through paint has sunk in, it is matt.
                // The shine comes off the paint's own forms - a ridge's flank, a stroke's
                // lip, a heap - not off every thread of the canvas, hair gap and streak.
                // Taken from the full relief it glittered on each of those: a sheet of
                // foil, shining nearly everywhere. So: the slope of the thickness a little
                // smoothed (none of the threads or streaks in it), only on the upper part
                // of what stands above its surroundings, and little on thin paint (a dry
                // scumble is matt).
                float hs = th(uv, 1.0);
                float sx = (th(uv + dx, 1.0) - th(uv - dx, 1.0)) * bump;
                float sy = (th(uv + dy, 1.0) - th(uv - dy, 1.0)) * bump;
                float crest = smoothstep(0.35, 0.75, clamp((hs - around) * 6.0 + 0.5, 0.0, 1.0))
                              * (0.15 + 0.85 * thick(th(uv, 0.8)));
                vec3 pc = clamp(c.rgb / max(c.a, 0.05), 0.0, 1.0);      // the paint's own colour
                float body = 0.15 + 0.85 * thick(th(uv, 0.8));
                // the sheen: off the broad forms (the thickness run together wide)
                float bx = (th(uv + 2.0 * dx, 2.4) - th(uv - 2.0 * dx, 2.4)) * bump * 0.5;
                float by = (th(uv + 2.0 * dy, 2.4) - th(uv - 2.0 * dy, 2.4)) * bump * 0.5;
                vec3 nb = normalize(vec3(-bx * 1.6, -by * 1.6, 1.0));
                float sheen = max(pow(max(dot(nb, Hv), 0.0), 12.0) - pow(Hv.z, 12.0), 0.0);
                // the sparkle: a thin bright line where a crest's flank turns to the light
                vec3 n2 = normalize(vec3(-sx * 1.8, -sy * 1.8, 1.0));
                float glint = max(pow(max(dot(n2, Hv), 0.0), 90.0) - pow(Hv.z, 90.0), 0.0);
                sp = 0.55 * sheen * body * mix(vec3(1.0), pc, 0.65)
                     + 0.45 * glint * crest * mix(vec3(1.0), pc, 0.3);
                sp *= gloss * vGloss * smoothstep(0.3, 0.9, c.a);
            }
            vec3 rgb = min(c.rgb * shade + sp * c.a, vec3(c.a));
            if (hasCover == 1) {
                // Thick paint covers the canvas. The weave is laid over the whole view
                // after the layers (light and shade: w over this, rgb (1 - w.a) + w.rgb),
                // so the paint is given here what that takes back out - by as much as
                // the paint is thick. (Exact through whatever lies over this layer:
                // laying over is linear.)
                vec3 q = vec3(uv, 1.0);
                vec2 t = vec2(dot(tX, q), dot(tY, q));
                if (t.x >= 0.0 && t.y >= 0.0 && t.x <= hLimit.x && t.y <= hLimit.y) {
                    vec4 w = TOOTHTEX(weaveTile, t);
                    float cov = coverK * thick(th(uv, 0.8));
                    float back = 1.0 / max(1.0 - w.a, 0.2);
                    rgb = max(rgb * (1.0 - w.a * (1.0 - cov)) * back - w.rgb * (cov * c.a * back), vec3(0.0));
                }
            }
            if (showK > 0.0) {
                // thin paint is not opaque: a scumble, a dry trail, a stroke's thin end
                // let what is under them show; from a Body 100 stroke's thickness on it
                // covers (impasto.SHOW_THIN / SHOW_FULL)
                float keep = 1.0 - showK * (1.0 - smoothstep(0.02, 0.30, th(uv, 0.8)));
                return vec4(rgb, c.a) * (opacity * keep);
            }
            return vec4(rgb, c.a) * opacity;
        }
    """

    # -- 🧵 the canvas's tooth, on the graphics card -------------------------
    #
    # Thin paint off the canvas's gaps (weave.apply_tooth) as the layer is
    # drawn: its height map a repeating texture, laid over the layer's image
    # by hScale / hOffset (image uv -> canvas tiles), only inside the canvas
    # (hLimit, in tiles). Done on the CPU it was ~50 ms at every pen-up - the
    # whole layer image toothed again and sent up to the card whole, not
    # just where it changed.

    # The tooth itself, shared by this shader, impasto's and the blend modes':
    # c (premultiplied, sampled at uv of its texture) with thin paint taken
    # off the canvas's gaps. tX / tY: uv -> canvas tiles (an affine map, so a
    # turned view or the live stroke's own pixels work too); hLimit: the
    # canvas, in tiles (outside: as it is). The height map on texture unit 3.
    _TOOTH_FN = """
        uniform sampler2D toothMap;
        uniform int hasTooth;
        uniform vec3 tX;
        uniform vec3 tY;
        uniform vec2 hLimit;
        uniform float gain;
        vec4 tooth(vec4 c, vec2 uv) {
            if (hasTooth == 0 || c.a <= 0.0) return c;
            vec3 q = vec3(uv, 1.0);
            vec2 t = vec2(dot(tX, q), dot(tY, q));
            if (t.x < 0.0 || t.y < 0.0 || t.x > hLimit.x || t.y > hLimit.y) return c;
            float h = TOOTHTEX(toothMap, t).r;
            float a2 = clamp((1.0 + gain) * c.a - gain * (1.0 - h), 0.0, 1.0);
            return vec4(c.rgb * (a2 / c.a), a2);
        }
    """

    _TOOTH_FRAG = """
        uniform sampler2D colour;
        uniform float opacity;
        // the stroke being drawn on this layer (or its paint still flowing): laid
        // into the layer first, the canvas's tooth then over both at once - as the
        // layer shows them once the stroke is part of it. Toothed on its own, a
        // thin glaze vanished and a nearly solid stroke went solid while drawn,
        // and both changed look when they were laid (see _draw_layer_texture).
        uniform sampler2D live;
        uniform int hasLive;
        uniform vec2 liveSize;      // its size (stroke px)
        uniform float liveK;        // stroke px per canvas px
        uniform vec2 liveOrigin;    // canvas coords of its top-left
        uniform float liveAlpha;
        uniform float liveErase;    // 1: the eraser's rub - taken out of the layer, not laid into it
        uniform float dpr;
        uniform vec2 dstSize;
        vec4 toothed(vec2 uv) {
            vec4 c = TEXB(colour, uv, 0.0);
            if (hasLive == 1) {
                vec2 cp = vec2(gl_FragCoord.x, dstSize.y - gl_FragCoord.y) / dpr;
                vec2 lu = (cp - liveOrigin) * liveK / liveSize;
                if (lu.x >= 0.0 && lu.y >= 0.0 && lu.x <= 1.0 && lu.y <= 1.0) {
                    vec4 t = TEXB(live, lu, 0.0) * liveAlpha;
                    c = liveErase > 0.5 ? c * (1.0 - t.a) : t + c * (1.0 - t.a);
                }
            }
            return tooth(c, uv) * opacity;
        }
    """

    _tooth_failed = False

    def _tooth_program(self):
        """The tooth shader for this context (made once)."""
        prog = getattr(self, '_tooth_prog', None)
        if prog is not None:
            return prog
        from PySide6.QtGui import QSurfaceFormat
        from PySide6.QtOpenGL import QOpenGLShaderProgram, QOpenGLShader
        ctx = self.context()
        fmt = ctx.format()
        if ctx.isOpenGLES():
            head = "#version 100\nprecision highp float;\n"
            vin, vout, fin, tex, outv, decl = "attribute", "varying", "varying", "texture2D", "gl_FragColor", ""
        elif fmt.profile() == QSurfaceFormat.CoreProfile:
            head = "#version 330 core\n"
            vin, vout, fin, tex, outv, decl = "in", "out", "in", "texture", "fragColour", "out vec4 fragColour;\n"
        else:
            head = "#version 120\n"
            vin, vout, fin, tex, outv, decl = "attribute", "varying", "varying", "texture2D", "gl_FragColor", ""
        vert = (head + f"{vin} vec2 pos;\nuniform mat4 matrix;\n{vout} vec2 tc;\n"
                "void main() { tc = pos; gl_Position = matrix * vec4(pos, 0.0, 1.0); }\n")
        frag = (head + f"#define TEXB {tex}\n#define TOOTHTEX {tex}\n{fin} vec2 tc;\n{decl}"
                + self._TOOTH_FN + self._TOOTH_FRAG + f"void main() {{ {outv} = toothed(tc); }}\n")
        prog = QOpenGLShaderProgram()
        if not (prog.addShaderFromSourceCode(QOpenGLShader.Vertex, vert)
                and prog.addShaderFromSourceCode(QOpenGLShader.Fragment, frag)
                and prog.link()):
            raise RuntimeError("tooth shader: " + prog.log())
        self._blend_program()           # (its quad: the same unit square)
        self._tooth_prog = prog
        prog.bind()
        loc = prog.attributeLocation("pos")
        self._blend_vao.bind()
        self._blend_buf.bind()
        prog.enableAttributeArray(loc)
        prog.setAttributeBuffer(loc, 0x1406, 0, 2)          # GL_FLOAT
        self._blend_buf.release()
        self._blend_vao.release()
        prog.release()
        return prog

    def _tooth_texture(self, spec):
        """The canvas's height map as a repeating, mipmapped texture (kept by its key)."""
        from PySide6.QtOpenGL import QOpenGLTexture
        cache = self.__dict__.setdefault('_tooth_textures', {})
        tex = cache.get(spec['key'])
        if tex is None:
            for old in cache.values():
                old.destroy()
            cache.clear()
            tex = QOpenGLTexture(spec['height'], QOpenGLTexture.GenerateMipMaps)
            tex.setWrapMode(QOpenGLTexture.Repeat)
            tex.setMinMagFilters(QOpenGLTexture.LinearMipMapLinear, QOpenGLTexture.Linear)
            cache[spec['key']] = tex
        return tex

    def _cover_texture(self, spec):
        """The weave's light and shade (main_window._weave_cover_spec) as a
        repeating texture, kept while it is the same picture."""
        from PySide6.QtOpenGL import QOpenGLTexture
        key = spec['image'].cacheKey()
        kept = self.__dict__.get('_cover_tex')
        if kept is None or kept[0] != key:
            if kept is not None:
                kept[1].destroy()
            tex = QOpenGLTexture(spec['image'], QOpenGLTexture.DontGenerateMipMaps)
            tex.setWrapMode(QOpenGLTexture.Repeat)
            tex.setMinMagFilters(QOpenGLTexture.Linear, QOpenGLTexture.Linear)
            kept = self._cover_tex = (key, tex)
        return kept[1]

    @staticmethod
    def _cover_key(spec):
        if spec is None:
            return None
        return (spec['image'].cacheKey(), tuple(round(v, 7) for v in spec['tX']),
                tuple(round(v, 7) for v in spec['tY']))

    def _bind_tooth(self, prog, spec):
        """The tooth's uniforms on *prog* (bound) and its height map on unit
        3 - or hasTooth 0 when *spec* is None."""
        GL_TEXTURE_2D, GL_TEXTURE0 = 0x0DE1, 0x84C0
        if spec is None:
            prog.setUniformValue1i("hasTooth", 0)
            return
        f = self.context().functions()
        htex = self._tooth_texture(spec)
        f.glActiveTexture(GL_TEXTURE0 + 3)
        f.glBindTexture(GL_TEXTURE_2D, htex.textureId())
        f.glActiveTexture(GL_TEXTURE0)
        prog.setUniformValue1i("toothMap", 3)
        prog.setUniformValue1i("hasTooth", 1)
        prog.setUniformValue("tX", *[float(v) for v in spec['tX']])
        prog.setUniformValue("tY", *[float(v) for v in spec['tY']])
        prog.setUniformValue("hLimit", float(spec['limit'][0]), float(spec['limit'][1]))
        prog.setUniformValue1f("gain", float(spec['gain']))

    def _unbind_tooth(self):
        GL_TEXTURE_2D, GL_TEXTURE0 = 0x0DE1, 0x84C0
        f = self.context().functions()
        f.glActiveTexture(GL_TEXTURE0 + 3)
        f.glBindTexture(GL_TEXTURE_2D, 0)
        f.glActiveTexture(GL_TEXTURE0)

    def draw_texture_toothed(self, p, texture_id, w, h, transform, opacity, area, spec):
        """A texture of another context (the GPU stroke's preview) drawn like
        draw_texture_id, with the canvas's tooth (*spec*, its uv mapped to the
        canvas's tiles). False when it cannot."""
        if self._tooth_failed:
            return False
        try:
            p.beginNativePainting()
            try:
                self._draw_toothed((w, h), texture_id, spec, transform, opacity, area)
                return True
            finally:
                p.endNativePainting()
        except Exception as e:
            print(f"🧵 Tooth on the graphics card off: {e}")
            self._tooth_failed = True
            return False

    def _draw_toothed(self, image, tex, spec, transform, opacity, area, live=None):
        """The layer's texture *tex* drawn with the canvas's tooth (see above)
        through *transform*, at *opacity*. Native painting must be on. *live*:
        the stroke laid into it first (see _TOOTH_FRAG), or None."""
        from PySide6.QtGui import QMatrix4x4
        GL_TEXTURE_2D, GL_TEXTURE0, GL_BLEND, GL_SCISSOR_TEST = 0x0DE1, 0x84C0, 0x0BE2, 0x0C11
        GL_ONE, GL_ONE_MINUS_SRC_ALPHA, GL_TRIANGLE_STRIP = 1, 0x0303, 0x0005
        prog = self._tooth_program()
        f = self.context().functions()
        dpr = self.devicePixelRatioF()
        W, H = self.width(), self.height()
        dw, dh = self._device_size(W, H, dpr)
        f.glViewport(0, 0, dw, dh)
        dev = getattr(self, '_area_dev', None) if area is not None else None
        if dev is not None:
            f.glEnable(GL_SCISSOR_TEST)
            f.glScissor(dev.x(), dh - dev.y() - dev.height(), dev.width(), dev.height())
        f.glEnable(GL_BLEND)
        f.glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA)          # premultiplied
        # (*image*: a QImage, or the (w, h) of another context's texture; *tex*:
        # its QOpenGLTexture or that texture's id)
        iw, ih = (image.width(), image.height()) if hasattr(image, 'width') else image
        tid = tex.textureId() if hasattr(tex, 'textureId') else int(tex)
        f.glActiveTexture(GL_TEXTURE0)
        f.glBindTexture(GL_TEXTURE_2D, tid)
        quad = QTransform(iw, 0, 0, ih, 0, 0)
        prog.bind()
        prog.setUniformValue("matrix", QMatrix4x4(quad * transform * self._clip_space(W, H, dpr)))
        prog.setUniformValue1i("colour", 0)
        self._bind_tooth(prog, spec)
        prog.setUniformValue1f("opacity", float(opacity))
        if live is not None:
            ltid, lw, lh, lk, lx, ly, la = live
            f.glActiveTexture(GL_TEXTURE0 + 2)
            f.glBindTexture(GL_TEXTURE_2D, int(ltid))
            f.glActiveTexture(GL_TEXTURE0)
            prog.setUniformValue1i("live", 2)
            prog.setUniformValue1i("hasLive", 1)
            prog.setUniformValue("liveSize", float(lw), float(lh))
            prog.setUniformValue1f("liveK", float(lk))
            prog.setUniformValue("liveOrigin", float(lx), float(ly))
            prog.setUniformValue1f("liveAlpha", float(la))
            prog.setUniformValue1f("liveErase", 1.0 if self.live_erase else 0.0)
            prog.setUniformValue1f("dpr", float(dpr))
            prog.setUniformValue("dstSize", float(dw), float(dh))
        else:
            prog.setUniformValue1i("hasLive", 0)
        self._blend_vao.bind()
        f.glDrawArrays(GL_TRIANGLE_STRIP, 0, 4)
        self._blend_vao.release()
        prog.release()
        if dev is not None:
            f.glDisable(GL_SCISSOR_TEST)
        if live is not None:
            f.glActiveTexture(GL_TEXTURE0 + 2)
            f.glBindTexture(GL_TEXTURE_2D, 0)
            f.glActiveTexture(GL_TEXTURE0)
        self._unbind_tooth()

    def _tooth_of(self, note):
        """The layer's tooth (see main_window._tooth_spec) unless it failed here."""
        spec = note.get('tooth') if isinstance(note, dict) else None
        return None if (spec is None or self._tooth_failed) else spec

    @staticmethod
    def _tooth_key(spec):
        if spec is None:
            return None
        return (spec['key'], tuple(round(v, 7) for v in spec['tX']),
                tuple(round(v, 7) for v in spec['tY']), round(spec['gain'], 5))

    def _impasto_program(self):
        """The impasto shader for this context (made once), or None."""
        prog = getattr(self, '_impasto_prog', None)
        if prog is not None:
            return prog
        from PySide6.QtGui import QSurfaceFormat
        from PySide6.QtOpenGL import QOpenGLShaderProgram, QOpenGLShader
        ctx = self.context()
        fmt = ctx.format()
        if ctx.isOpenGLES():
            head = "#version 100\nprecision highp float;\n"
            vin, vout, fin, tex, outv, decl = "attribute", "varying", "varying", "texture2D", "gl_FragColor", ""
        elif fmt.profile() == QSurfaceFormat.CoreProfile:
            head = "#version 330 core\n"
            vin, vout, fin, tex, outv, decl = "in", "out", "in", "texture", "fragColour", "out vec4 fragColour;\n"
        else:
            head = "#version 120\n"
            vin, vout, fin, tex, outv, decl = "attribute", "varying", "varying", "texture2D", "gl_FragColor", ""
        vert = (head + f"{vin} vec2 pos;\nuniform mat4 matrix;\n{vout} vec2 tc;\n"
                "void main() { tc = pos; gl_Position = matrix * vec4(pos, 0.0, 1.0); }\n")
        frag = (head + f"#define TEXB {tex}\n#define TOOTHTEX {tex}\n{fin} vec2 tc;\n{decl}"
                + self._TOOTH_FN + self._IMPASTO_FRAG + f"void main() {{ {outv} = lit(tc); }}\n")
        prog = QOpenGLShaderProgram()
        if not (prog.addShaderFromSourceCode(QOpenGLShader.Vertex, vert)
                and prog.addShaderFromSourceCode(QOpenGLShader.Fragment, frag)
                and prog.link()):
            raise RuntimeError("impasto shader: " + prog.log())
        self._blend_program()           # (its quad: the same unit square)
        self._impasto_prog = prog
        prog.bind()
        loc = prog.attributeLocation("pos")
        self._blend_vao.bind()
        self._blend_buf.bind()
        prog.enableAttributeArray(loc)
        prog.setAttributeBuffer(loc, 0x1406, 0, 2)          # GL_FLOAT
        self._blend_buf.release()
        self._blend_vao.release()
        prog.release()
        return prog

    def _draw_impasto(self, p, image, note, transform, opacity, area):
        """⛰ A layer (premultiplied *image*, its note) lit from its thickness
        map (note['impasto']) on the graphics card. False when it cannot.

        The lit layer is kept as a picture of the screen (a framebuffer of
        the window's size) and only blitted while nothing about it changes.
        Lit again every frame - 18 lookups of the thickness map a pixel over
        the whole window, every frame of a stroke (painting asks for whole
        frames) - each pen event waited ~5 ms on it, 0.5 ms without
        impasto. Lit straight onto the screen while it changes (painted
        into, the view moving); kept once a frame finds it the same."""
        imp = note.get('impasto') if isinstance(note, dict) else None
        if imp is None or getattr(self, '_impasto_failed', False):
            return False
        from PySide6.QtOpenGL import QOpenGLTexture
        hnote = imp['note']
        # (anything still to send up to the card: it changed)
        pending = any(n.get('all') or n.get('rects') or n.get('key') != img.cacheKey()
                      for n, img in ((note, image), (hnote, imp['packed'])))
        try:
            p.beginNativePainting()
            try:
                tex = self._layer_texture(image, note)
                htex = self._layer_texture(imp['packed'], hnote)
                if tex is None or htex is None:
                    return False
                if getattr(htex, '_mips_stale', True):
                    htex.generateMipMaps()
                    htex._mips_stale = False
                if htex.minificationFilter() != QOpenGLTexture.LinearMipMapLinear:
                    htex.setMinificationFilter(QOpenGLTexture.LinearMipMapLinear)
                self._sharp_filter(tex, transform)
                dpr = self.devicePixelRatioF()
                dw, dh = self._device_size(self.width(), self.height(), dpr)
                serial = image.cacheKey() >> 32
                key = (image.cacheKey(), imp['packed'].cacheKey(), self._card_rev(image, imp['packed']),
                       dw, dh, round(dpr, 4),
                       tuple(round(v, 9) for v in (transform.m11(), transform.m12(), transform.m13(),
                                                   transform.m21(), transform.m22(), transform.m23(),
                                                   transform.m31(), transform.m32(), transform.m33())),
                       round(float(opacity), 5),
                       tuple(sorted(imp['uniforms'].items())),
                       self._tooth_key(note.get('tooth')), self._cover_key(imp.get('cover')))
                cache = self.__dict__.setdefault('_impasto_kept', {})
                kept = cache.get(serial)
                self.__dict__.setdefault('_impasto_used', set()).add(serial)
                to_canvas = QTransform.fromScale(1.0 / dpr, 1.0 / dpr)
                # the stroke being drawn on this very layer: lit with it, straight
                # onto the screen (the picture kept is of the layer without it)
                live = None
                merge = getattr(self, 'live_merge_impasto', None)
                if merge is not None:
                    try:
                        live = merge(self, image, area)
                    except Exception as e:
                        print(f"\u26F0 live stroke not lit with its layer: {e!r}")
                if live is not None:
                    self._impasto_lit(image, imp, tex, htex, transform, opacity, area, dw, dh, dpr,
                                      tooth=self._tooth_of(note), live=live)
                    self._live_merged = True        # (the overlay leaves it out this frame)
                    return True
                if kept is not None and kept[0] == key and kept[1] is not None and not pending:
                    self._blit(kept[1].texture(), dw, dh, to_canvas, 1.0, area)
                    return True
                if (pending or kept is None or kept[0] != key
                        or getattr(self, '_impasto_fbo_failed', False)):
                    cache[serial] = (key, None)     # (a picture kept before: freed)
                    self._impasto_lit(image, imp, tex, htex, transform, opacity, area, dw, dh, dpr,
                                      tooth=self._tooth_of(note))
                    return True
                # the same as the frame before: lit once more, into a picture kept
                f = self.context().functions()
                fbo = None
                try:
                    from PySide6.QtOpenGL import QOpenGLFramebufferObject
                    fbo = QOpenGLFramebufferObject(dw, dh)
                    if not fbo.isValid():
                        raise RuntimeError("framebuffer not made")
                    fbo.bind()
                    f.glDisable(0x0C11)                     # GL_SCISSOR_TEST: all of it
                    f.glClearColor(0.0, 0.0, 0.0, 0.0)
                    f.glClear(0x4000)                       # GL_COLOR_BUFFER_BIT
                    self._impasto_lit(image, imp, tex, htex, transform, opacity, None, dw, dh, dpr,
                                      flip=True, tooth=self._tooth_of(note))
                except Exception as e:
                    print(f"⛰ Impasto lit every frame (no picture kept): {e}")
                    self._impasto_fbo_failed = True
                    fbo = None
                finally:
                    # (back to what is being drawn into: the window, or grab_items' own)
                    f.glBindFramebuffer(0x8D40, self._grab_fbo or self.defaultFramebufferObject())   # GL_FRAMEBUFFER
                cache[serial] = (key, fbo)
                if fbo is None:
                    self._impasto_lit(image, imp, tex, htex, transform, opacity, area, dw, dh, dpr,
                                      tooth=self._tooth_of(note))
                else:
                    self._blit(fbo.texture(), dw, dh, to_canvas, 1.0, area)
                return True
            finally:
                p.endNativePainting()
        except Exception as e:
            print(f"⛰ Impasto on the graphics card off (lit on the CPU): {e}")
            self._impasto_failed = True
            return False

    def _impasto_lit(self, image, imp, tex, htex, transform, opacity, area, dw, dh, dpr, flip=False,
                     tooth=None, live=None):
        """The lit layer drawn into what is bound: the screen, or the picture
        kept (*flip*: row 0 at the top, a texture as _blit takes it)."""
        from PySide6.QtGui import QMatrix4x4
        GL_TEXTURE_2D, GL_TEXTURE0, GL_BLEND, GL_SCISSOR_TEST = 0x0DE1, 0x84C0, 0x0BE2, 0x0C11
        GL_ONE, GL_ONE_MINUS_SRC_ALPHA, GL_TRIANGLE_STRIP = 1, 0x0303, 0x0005
        prog = self._impasto_program()
        f = self.context().functions()
        W, H = self.width(), self.height()
        cover = imp.get('cover')
        ctex = self._cover_texture(cover) if cover is not None else None   # (made before anything is bound)
        amount = live[9] if (live is not None and len(live) > 9) else None
        atex = self._amount_texture(amount) if amount is not None else None
        ptex = live[10] if (live is not None and len(live) > 10) else None
        f.glActiveTexture(GL_TEXTURE0)
        f.glViewport(0, 0, dw, dh)
        dev = getattr(self, '_area_dev', None) if area is not None else None
        if dev is not None:
            f.glEnable(GL_SCISSOR_TEST)
            f.glScissor(dev.x(), dh - dev.y() - dev.height(), dev.width(), dev.height())
        f.glEnable(GL_BLEND)
        f.glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA)          # premultiplied
        f.glActiveTexture(GL_TEXTURE0 + 1)
        f.glBindTexture(GL_TEXTURE_2D, htex.textureId())
        f.glActiveTexture(GL_TEXTURE0)
        f.glBindTexture(GL_TEXTURE_2D, tex.textureId())
        quad = QTransform(image.width(), 0, 0, image.height(), 0, 0)
        clip = self._clip_space(W, H, dpr)
        if flip:
            clip = clip * QTransform(1, 0, 0, -1, 0, 0)
        prog.bind()
        prog.setUniformValue("matrix", QMatrix4x4(quad * transform * clip))
        prog.setUniformValue1i("colour", 0)
        prog.setUniformValue1i("height", 1)
        # (the slopes are taken a texel of the thickness map apart: it is smaller)
        prog.setUniformValue("texel", 1.0 / imp['packed'].width(), 1.0 / imp['packed'].height())
        for name, value in imp['uniforms'].items():
            if isinstance(value, tuple):
                prog.setUniformValue(name, *[float(v) for v in value])
            else:
                prog.setUniformValue1f(name, float(value))
        prog.setUniformValue1f("opacity", float(opacity))
        self._bind_tooth(prog, tooth)
        if ctex is not None:
            f.glActiveTexture(GL_TEXTURE0 + 4)
            f.glBindTexture(GL_TEXTURE_2D, ctex.textureId())
            f.glActiveTexture(GL_TEXTURE0)
            prog.setUniformValue1i("weaveTile", 4)
            prog.setUniformValue1i("hasCover", 1)
            # (the canvas's tiles, as the tooth has them - set here too: the tooth may be off)
            prog.setUniformValue("tX", *[float(v) for v in cover['tX']])
            prog.setUniformValue("tY", *[float(v) for v in cover['tY']])
            prog.setUniformValue("hLimit", float(cover['limit'][0]), float(cover['limit'][1]))
        else:
            prog.setUniformValue1i("hasCover", 0)
        if live is not None:
            # (texture id, w, h, stroke px per canvas px, x0, y0, alpha, levelled, thickness)
            ltid, lw, lh, lk, lx, ly, la, level, thick = live[:9]
            f.glActiveTexture(GL_TEXTURE0 + 2)
            f.glBindTexture(GL_TEXTURE_2D, int(ltid))
            f.glActiveTexture(GL_TEXTURE0)
            to_canvas = quad * transform
            prog.setUniformValue1i("live", 2)
            prog.setUniformValue1i("hasLive", 1)
            prog.setUniformValue("liveSize", float(lw), float(lh))
            prog.setUniformValue1f("liveK", float(lk))
            prog.setUniformValue("liveOrigin", float(lx), float(ly))
            prog.setUniformValue1f("liveAlpha", float(la))
            prog.setUniformValue1f("liveErase", 1.0 if self.live_erase else 0.0)
            prog.setUniformValue("uvX", float(to_canvas.m11()), float(to_canvas.m21()), float(to_canvas.dx()))
            prog.setUniformValue("uvY", float(to_canvas.m12()), float(to_canvas.m22()), float(to_canvas.dy()))
            prog.setUniformValue1f("liveLevel", float(level))
            prog.setUniformValue1f("liveThick", float(thick))
        else:
            prog.setUniformValue1i("hasLive", 0)
        if ptex is not None:
            f.glActiveTexture(GL_TEXTURE0 + 6)
            f.glBindTexture(GL_TEXTURE_2D, int(ptex))
            f.glActiveTexture(GL_TEXTURE0)
            prog.setUniformValue1i("ploughTex", 6)
            prog.setUniformValue1i("hasPlough", 1)
            pctex = self.plough_colour_texture()
            f.glActiveTexture(GL_TEXTURE0 + 7)
            f.glBindTexture(GL_TEXTURE_2D, int(pctex) if pctex is not None else 0)
            f.glActiveTexture(GL_TEXTURE0)
            prog.setUniformValue1i("ploughCol", 7)
        else:
            prog.setUniformValue1i("hasPlough", 0)
        if atex is not None:
            f.glActiveTexture(GL_TEXTURE0 + 5)
            f.glBindTexture(GL_TEXTURE_2D, atex.textureId())
            f.glActiveTexture(GL_TEXTURE0)
            prog.setUniformValue1i("amtTex", 5)
            prog.setUniformValue1i("hasAmt", 1)
            prog.setUniformValue("amtX", *[float(v) for v in amount['X']])
            prog.setUniformValue("amtY", *[float(v) for v in amount['Y']])
            prog.setUniformValue1f("combK", float(amount.get('comb', 0.0)))
            prog.setUniformValue1f("combW", float(amount.get('combW', 0.0)))
            own = amount.get('hairs') or HAIRS
            prog.setUniformValue("combPh", *[float(v) for v in own[0]])
            prog.setUniformValue("combSh", *[float(v) for v in own[1]])
            prog.setUniformValue("amtCells", float(amount['image'].width()), float(amount['image'].height()))
        else:
            prog.setUniformValue1i("hasAmt", 0)
        self._blend_vao.bind()
        f.glDrawArrays(GL_TRIANGLE_STRIP, 0, 4)
        self._blend_vao.release()
        prog.release()
        if dev is not None:
            f.glDisable(GL_SCISSOR_TEST)
        if tooth is not None:
            self._unbind_tooth()
        if ctex is not None:
            f.glActiveTexture(GL_TEXTURE0 + 4)
            f.glBindTexture(GL_TEXTURE_2D, 0)
        if live is not None:
            f.glActiveTexture(GL_TEXTURE0 + 2)
            f.glBindTexture(GL_TEXTURE_2D, 0)
        if atex is not None:
            f.glActiveTexture(GL_TEXTURE0 + 5)
            f.glBindTexture(GL_TEXTURE_2D, 0)
        if ptex is not None:
            f.glActiveTexture(GL_TEXTURE0 + 6)
            f.glBindTexture(GL_TEXTURE_2D, 0)
            f.glActiveTexture(GL_TEXTURE0 + 7)
            f.glBindTexture(GL_TEXTURE_2D, 0)
        f.glActiveTexture(GL_TEXTURE0 + 1)
        f.glBindTexture(GL_TEXTURE_2D, 0)
        f.glActiveTexture(GL_TEXTURE0)

    # 🖍 Brush blend, live: the stroke being drawn (the GPU brush's preview)
    # blended in its mode with what was under it when the pen went down -
    # the CPU's _brush_blended, per pixel here, so a hair brush in Multiply
    # paints as fast as in Normal. Opaque where the stroke has any paint,
    # nothing elsewhere; laid over the view at the layer's opacity.
    _BRUSH_BLEND_MAIN = """
        uniform sampler2D stroke;
        uniform sampler2D under;
        uniform vec2 strokeScale;   // the stroke's size / its texture's (it may be bigger)
        uniform float ink;
        uniform float hist;         // History: how much of the picture shows (1 - the tint)
        uniform int asLayer;        // 1: the blended colour at the stroke's own coverage (⛰ laid into its layer)
        void main() {
            vec4 s = TEX(stroke, tc * strokeScale);
            if (s.a < 0.5 / 255.0) discard;
            s *= ink;
            vec4 d = TEX(under, tc);
            vec3 sc = s.a > 0.0 ? s.rgb / s.a : vec3(0.0);
            if (mode == 98) {
                // an effect under the brush (Noise, Distort): its picture where the stroke is
                OUT = clamp(d * s.a, 0.0, 1.0) * opacity;
                return;
            }
            if (mode == 99) {
                // History (FlatStroke.compose): the picture's own pixels over the
                // brush colour, cut by the stroke's coverage
                vec3 c = sc * (1.0 - hist * d.a) + d.rgb * hist;
                OUT = clamp(vec4(c * s.a, s.a), 0.0, 1.0) * opacity;
                return;
            }
            vec3 dc = d.a > 0.0 ? d.rgb / d.a : vec3(0.0);
            vec3 b = vec3(one(sc.r, dc.r), one(sc.g, dc.g), one(sc.b, dc.b));
            vec4 o = vec4((1.0 - s.a) * d.rgb + (1.0 - d.a) * s.rgb + s.a * d.a * b,
                          s.a + d.a - s.a * d.a);
            if (asLayer == 1) {
                // what the stroke lays into its layer: the blended colour where it is, at its coverage
                vec3 c = o.a > 0.0 ? clamp(o.rgb / o.a, 0.0, 1.0) : sc;
                OUT = vec4(c * s.a, s.a);
                return;
            }
            OUT = clamp(o, 0.0, 1.0) * opacity;
        }
    """

    def _blend_program(self, brush=False):
        """The blend shader for this context (made once), or None. *brush*:
        the brush-blend one (see _BRUSH_BLEND_MAIN)."""
        attr = '_brush_blend_prog' if brush else '_blend_prog'
        prog = getattr(self, attr, None)
        if prog is not None:
            return prog
        from PySide6.QtGui import QSurfaceFormat
        from PySide6.QtOpenGL import QOpenGLShaderProgram, QOpenGLShader
        ctx = self.context()
        fmt = ctx.format()
        if ctx.isOpenGLES():
            head_v = head_f = "#version 100\nprecision highp float;\n"
            vin, vout, fin, tex, outv = "attribute", "varying", "varying", "texture2D", "gl_FragColor"
            decl = ""
        elif fmt.profile() == QSurfaceFormat.CoreProfile:
            head_v = head_f = "#version 330 core\n"
            vin, vout, fin, tex, outv = "in", "out", "in", "texture", "fragColour"
            decl = "out vec4 fragColour;\n"
        else:
            head_v = head_f = "#version 120\n"
            vin, vout, fin, tex, outv = "attribute", "varying", "varying", "texture2D", "gl_FragColor"
            decl = ""
        vert = (head_v + f"{vin} vec2 pos;\nuniform mat4 matrix;\n{vout} vec2 tc;\n"
                "void main() { tc = pos; gl_Position = matrix * vec4(pos, 0.0, 1.0); }\n")
        if brush:
            frag = (head_f + f"#define TEX {tex}\n#define TOOTHTEX {tex}\n#define OUT {outv}\n{fin} vec2 tc;\n{decl}"
                    + self._TOOTH_FN + self._BLEND_FRAG + self._BRUSH_BLEND_MAIN)
        else:
            frag = (head_f + f"#define TEX {tex}\n#define TOOTHTEX {tex}\n{fin} vec2 tc;\n{decl}"
                    + self._TOOTH_FN + self._BLEND_FRAG
                    + f"void main() {{ {outv} = blended(tc, gl_FragCoord.xy); }}\n")
        prog = QOpenGLShaderProgram()
        if not (prog.addShaderFromSourceCode(QOpenGLShader.Vertex, vert)
                and prog.addShaderFromSourceCode(QOpenGLShader.Fragment, frag)
                and prog.link()):
            raise RuntimeError("blend shader: " + prog.log())
        from PySide6.QtOpenGL import QOpenGLBuffer, QOpenGLVertexArrayObject
        import struct
        vao = QOpenGLVertexArrayObject()
        vao.create()
        vao.bind()
        buf = QOpenGLBuffer(QOpenGLBuffer.VertexBuffer)
        buf.create()
        buf.bind()
        data = struct.pack('8f', 0, 0, 1, 0, 0, 1, 1, 1)
        buf.allocate(data, len(data))
        prog.bind()
        loc = prog.attributeLocation("pos")
        prog.enableAttributeArray(loc)
        prog.setAttributeBuffer(loc, 0x1406, 0, 2)          # GL_FLOAT
        prog.release()
        buf.release()
        vao.release()
        if brush:
            self._brush_blend_prog, self._brush_blend_vao, self._brush_blend_buf = prog, vao, buf
        else:
            self._blend_prog, self._blend_vao, self._blend_buf = prog, vao, buf
        return prog

    _brush_blend_failed = False

    def draw_brush_blend(self, p, stroke_id, stroke_size, size, under, note, transform,
                         opacity, ink, mode, area):
        """🖍 The live stroke in brush blend *mode* (a QPainter CompositionMode):
        texture *stroke_id* (*stroke_size*: the texture's w, h; the stroke
        fills *size* of it from the top-left, row 0 = top, premultiplied)
        blended with *under* (a premultiplied QImage of *size*, sent once -
        *note* as for a layer) at *ink*, laid over what is drawn at *opacity*
        through *transform* (stroke px -> canvas coords), clipped to *area*.
        False when it cannot."""
        hist = 0.0
        if isinstance(mode, tuple) and mode[0] == 'history':
            code, hist = 99, float(mode[1])
        elif isinstance(mode, tuple) and mode[0] == 'under':
            code = 98
        else:
            code = self._blend_id(mode)
        if code is None or self._brush_blend_failed:
            return False
        from PySide6.QtGui import QMatrix4x4, QTransform
        GL_TEXTURE_2D, GL_TEXTURE0, GL_BLEND, GL_SCISSOR_TEST = 0x0DE1, 0x84C0, 0x0BE2, 0x0C11
        GL_TRIANGLE_STRIP, GL_ONE, GL_ONE_MINUS_SRC_ALPHA = 0x0005, 1, 0x0303
        try:
            p.beginNativePainting()
            try:
                # (*under*: a QImage sent up, or a texture on the card already - textureId())
                tex = under if hasattr(under, 'textureId') else self._layer_texture(under, note)
                if tex is None:
                    return False
                prog = self._blend_program(brush=True)
                f = self.context().functions()
                dpr = self.devicePixelRatioF()
                W, H = self.width(), self.height()
                dw, dh = self._device_size(W, H, dpr)
                f.glViewport(0, 0, dw, dh)
                if area is not None:
                    dev = getattr(self, '_area_dev', None)
                    if dev is None:
                        dev = QRect(math.floor(area.x() * dpr), math.floor(area.y() * dpr),
                                    math.ceil(area.width() * dpr), math.ceil(area.height() * dpr))
                    f.glEnable(GL_SCISSOR_TEST)
                    f.glScissor(dev.x(), dh - dev.y() - dev.height(), dev.width(), dev.height())
                f.glActiveTexture(GL_TEXTURE0 + 1)
                f.glBindTexture(GL_TEXTURE_2D, tex.textureId())
                f.glActiveTexture(GL_TEXTURE0)
                f.glBindTexture(GL_TEXTURE_2D, int(stroke_id))
                f.glEnable(GL_BLEND)
                f.glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA)      # premultiplied, over
                w, h = size
                quad = QTransform(float(w), 0, 0, float(h), 0, 0)
                clip = self._clip_space(W, H, dpr)
                prog.bind()
                prog.setUniformValue("matrix", QMatrix4x4(quad * transform * clip))
                prog.setUniformValue1i("stroke", 0)
                prog.setUniformValue1i("under", 1)
                prog.setUniformValue("strokeScale", float(w) / max(1, stroke_size[0]),
                                     float(h) / max(1, stroke_size[1]))
                prog.setUniformValue1f("ink", float(ink))
                prog.setUniformValue1f("hist", hist)
                prog.setUniformValue1f("opacity", float(opacity))
                prog.setUniformValue1i("mode", int(code))
                self._brush_blend_vao.bind()
                f.glDrawArrays(GL_TRIANGLE_STRIP, 0, 4)
                self._brush_blend_vao.release()
                prog.release()
                if area is not None:
                    f.glDisable(GL_SCISSOR_TEST)
                f.glActiveTexture(GL_TEXTURE0 + 1)
                f.glBindTexture(GL_TEXTURE_2D, 0)
                f.glActiveTexture(GL_TEXTURE0)
                return True
            finally:
                p.endNativePainting()
        except Exception as e:
            print(f"\U0001F3AE Brush blend off on the GPU (the CPU blends): {e}")
            self._brush_blend_failed = True
            return False

    def brush_blend_texture(self, stroke_id, stroke_size, size, under, note, ink, mode):
        """⛰ 🖍 The live stroke in brush blend *mode* as it will be laid into
        its layer - the blended colour at the stroke's own coverage - drawn into
        a texture of *size* (row 0 at the top, premultiplied): for an impasto
        layer to light the stroke with it while it is drawn. (The overlay draws
        it over the view instead, unlit.) (texture id, w, h), or None.
        Native painting must be on."""
        code = self._blend_id(mode)
        if code is None or self._brush_blend_failed:
            return None
        from PySide6.QtGui import QMatrix4x4
        from PySide6.QtOpenGL import QOpenGLFramebufferObject
        GL_TEXTURE_2D, GL_TEXTURE0, GL_BLEND, GL_SCISSOR_TEST = 0x0DE1, 0x84C0, 0x0BE2, 0x0C11
        w, h = int(size[0]), int(size[1])
        tex = self._layer_texture(under, note)
        if tex is None:
            return None
        fbo = self.__dict__.get('_bb_layer_fbo')
        if fbo is None or fbo.width() != w or fbo.height() != h:
            fbo = self._bb_layer_fbo = QOpenGLFramebufferObject(w, h)
            if not fbo.isValid():
                self._bb_layer_fbo = None
                return None
        prog = self._blend_program(brush=True)
        f = self.context().functions()
        fbo.bind()
        try:
            f.glViewport(0, 0, w, h)
            f.glDisable(GL_SCISSOR_TEST)
            f.glDisable(GL_BLEND)
            f.glClearColor(0.0, 0.0, 0.0, 0.0)
            f.glClear(0x4000)                               # GL_COLOR_BUFFER_BIT
            f.glActiveTexture(GL_TEXTURE0 + 1)
            f.glBindTexture(GL_TEXTURE_2D, tex.textureId())
            f.glActiveTexture(GL_TEXTURE0)
            f.glBindTexture(GL_TEXTURE_2D, int(stroke_id))
            prog.bind()
            # (the unit square onto the whole framebuffer: texture row 0 = the stroke's row 0)
            prog.setUniformValue("matrix", QMatrix4x4(2.0, 0, 0, -1.0, 0, 2.0, 0, -1.0, 0, 0, 1.0, 0, 0, 0, 0, 1.0))
            prog.setUniformValue1i("stroke", 0)
            prog.setUniformValue1i("under", 1)
            prog.setUniformValue("strokeScale", float(w) / max(1, stroke_size[0]), float(h) / max(1, stroke_size[1]))
            prog.setUniformValue1f("ink", float(ink))
            prog.setUniformValue1f("hist", 0.0)
            prog.setUniformValue1f("opacity", 1.0)
            prog.setUniformValue1i("mode", int(code))
            prog.setUniformValue1i("asLayer", 1)
            self._brush_blend_vao.bind()
            f.glDrawArrays(0x0005, 0, 4)                    # GL_TRIANGLE_STRIP
            self._brush_blend_vao.release()
            prog.setUniformValue1i("asLayer", 0)
            prog.release()
            f.glActiveTexture(GL_TEXTURE0 + 1)
            f.glBindTexture(GL_TEXTURE_2D, 0)
            f.glActiveTexture(GL_TEXTURE0)
        finally:
            f.glBindFramebuffer(0x8D40, self._grab_fbo or self.defaultFramebufferObject())   # GL_FRAMEBUFFER
        return fbo.texture(), w, h

    def _impasto_picture(self, image, note, tex, transform, opacity):
        """For _blend_layer (native painting begun): the impasto layer
        *image* lit from its thickness map, with its tooth, at *opacity*, as a
        framebuffer of the window's size (row 0 at the top) - or None: not an
        impasto layer, or it could not. Kept while nothing about it changes."""
        imp = note.get('impasto') if isinstance(note, dict) else None
        if imp is None or getattr(self, '_impasto_failed', False):
            return None
        try:
            from PySide6.QtOpenGL import QOpenGLTexture, QOpenGLFramebufferObject
            hnote = imp['note']
            pending = any(n.get('all') or n.get('rects') or n.get('key') != img.cacheKey()
                          for n, img in ((note, image), (hnote, imp['packed'])))
            htex = self._layer_texture(imp['packed'], hnote)
            if htex is None:
                return None
            if getattr(htex, '_mips_stale', True):
                htex.generateMipMaps()
                htex._mips_stale = False
            if htex.minificationFilter() != QOpenGLTexture.LinearMipMapLinear:
                htex.setMinificationFilter(QOpenGLTexture.LinearMipMapLinear)
            dpr = self.devicePixelRatioF()
            dw, dh = self._device_size(self.width(), self.height(), dpr)
            serial = image.cacheKey() >> 32
            key = (image.cacheKey(), imp['packed'].cacheKey(), self._card_rev(image, imp['packed']),
                   dw, dh, round(dpr, 4),
                   tuple(round(v, 9) for v in (transform.m11(), transform.m12(), transform.m13(),
                                               transform.m21(), transform.m22(), transform.m23(),
                                               transform.m31(), transform.m32(), transform.m33())),
                   round(float(opacity), 5), tuple(sorted(imp['uniforms'].items())),
                   self._tooth_key(note.get('tooth')))
            cache = self.__dict__.setdefault('_blend_lit', {})
            kept = cache.get(serial)
            if kept is not None and kept[0] == key and not pending:
                return kept[1]
            fbo = kept[1] if kept is not None else None
            if fbo is None or fbo.width() != dw or fbo.height() != dh:
                fbo = QOpenGLFramebufferObject(dw, dh)
                if not fbo.isValid():
                    return None
            f = self.context().functions()
            fbo.bind()
            try:
                f.glDisable(0x0C11)                     # GL_SCISSOR_TEST: all of it
                f.glClearColor(0.0, 0.0, 0.0, 0.0)
                f.glClear(0x4000)                       # GL_COLOR_BUFFER_BIT
                self._impasto_lit(image, imp, tex, htex, transform, opacity, None, dw, dh, dpr,
                                  flip=True, tooth=self._tooth_of(note))
            finally:
                f.glBindFramebuffer(0x8D40, self._grab_fbo or self.defaultFramebufferObject())   # GL_FRAMEBUFFER
            while len(cache) > 6:
                cache.pop(next(iter(cache)))
            cache[serial] = (key, fbo)
            return fbo
        except Exception as e:
            print(f"\u26F0 an impasto layer in a blend mode not lit on the graphics card: {e!r}")
            return None

    def _blend_layer(self, p, image, note, transform, opacity, mode, area):
        """Draw a layer's image in blend mode *mode* (a QPainter
        CompositionMode) over what is drawn so far. False when it cannot."""
        code = self._blend_id(mode)
        if code is None or self._blend_failed:
            return False
        from PySide6.QtGui import QMatrix4x4, QTransform
        from PySide6.QtOpenGL import QOpenGLTexture
        GL_TEXTURE_2D, GL_TEXTURE0, GL_BLEND, GL_SCISSOR_TEST = 0x0DE1, 0x84C0, 0x0BE2, 0x0C11
        GL_TRIANGLE_STRIP = 0x0005
        try:
            p.beginNativePainting()
            try:
                if note is None:
                    # (an image of its own each time - an impasto-lit layer):
                    # sent whole when it is a new one, else kept
                    notes = self.__dict__.setdefault('_blend_notes', {})
                    note = notes.setdefault(image.cacheKey() >> 32, {'key': None, 'rects': [], 'all': True})
                if image.format() != image.Format.Format_ARGB32_Premultiplied:
                    image = image.convertToFormat(image.Format.Format_ARGB32_Premultiplied)
                tex = self._layer_texture(image, note)
                if tex is None:
                    return False
                # (zoomed out: its mipmaps made now - sampled unmade, a layer
                # in Overlay, Multiply ... came out empty, gone from view)
                self._sharp_filter(tex, transform)
                # ⛰ an impasto layer in a blend mode: lit here first (its thickness
                # map, the canvas's tooth), into a picture of the screen - and that
                # is what is blended. (It was lit on the CPU, the whole layer at
                # every pen-up and undo: 130 ms, and its tooth there too, 40 ms.)
                lit = self._impasto_picture(image, note, tex, transform, opacity)
                # the stroke being drawn on this very layer, if it is (see
                # RandomImageViewer._live_merge): (texture id, w, h, k, x0, y0, alpha)
                live = None
                merge = getattr(self, 'live_merge', None)
                if merge is not None:
                    try:
                        live = merge(self, image, area)
                    except Exception as e:
                        print(f"\U0001F3AE live stroke not merged: {e}")
                        live = None
                prog = self._blend_program()
                f = self.context().functions()
                dpr = self.devicePixelRatioF()
                W, H = self.width(), self.height()
                dw, dh = self._device_size(W, H, dpr)
                # What is drawn so far, as a texture (the part being drawn).
                dst = self._dst_texture(dw, dh)
                dev = getattr(self, '_area_dev', None) if area is not None else None
                box = dev if dev is not None else QRect(0, 0, dw, dh)
                gx, gy = box.x(), dh - box.y() - box.height()       # GL: from the bottom
                f.glViewport(0, 0, dw, dh)
                f.glActiveTexture(GL_TEXTURE0 + 1)
                f.glBindTexture(GL_TEXTURE_2D, dst.textureId())
                f.glCopyTexSubImage2D(GL_TEXTURE_2D, 0, gx, gy, gx, gy, box.width(), box.height())
                f.glActiveTexture(GL_TEXTURE0)
                f.glBindTexture(GL_TEXTURE_2D, tex.textureId())
                if dev is not None:
                    f.glEnable(GL_SCISSOR_TEST)
                    f.glScissor(gx, gy, box.width(), box.height())
                f.glDisable(GL_BLEND)           # the shader writes the result itself
                # unit quad -> image px -> canvas -> clip space
                quad = QTransform(image.width(), 0, 0, image.height(), 0, 0)
                clip = self._clip_space(W, H, dpr)
                prog.bind()
                if lit is not None:
                    # (the lit picture: the screen's own pixels, opacity and tooth already in it)
                    f.glBindTexture(GL_TEXTURE_2D, int(lit.texture()))
                    prog.setUniformValue("matrix", QMatrix4x4(
                        QTransform(dw, 0, 0, dh, 0, 0) * QTransform.fromScale(1.0 / dpr, 1.0 / dpr) * clip))
                else:
                    prog.setUniformValue("matrix", QMatrix4x4(quad * transform * clip))
                prog.setUniformValue1i("src", 0)
                prog.setUniformValue1i("dst", 1)
                prog.setUniformValue("dstSize", float(dw), float(dh))
                prog.setUniformValue1f("opacity", 1.0 if lit is not None else float(opacity))
                prog.setUniformValue1i("mode", int(code))
                prog.setUniformValue1i("live", 2)
                prog.setUniformValue1f("dpr", float(dpr))
                tooth = None if lit is not None else self._tooth_of(note)
                self._bind_tooth(prog, tooth)
                if live is not None:
                    tid, lw, lh, lk, lx, ly, la = live
                    f.glActiveTexture(GL_TEXTURE0 + 2)
                    f.glBindTexture(GL_TEXTURE_2D, int(tid))
                    f.glActiveTexture(GL_TEXTURE0)
                    prog.setUniformValue1i("hasLive", 1)
                    prog.setUniformValue("liveSize", float(lw), float(lh))
                    prog.setUniformValue1f("liveK", float(lk))
                    prog.setUniformValue("liveOrigin", float(lx), float(ly))
                    prog.setUniformValue1f("liveAlpha", float(la))
                    prog.setUniformValue1f("liveErase", 1.0 if self.live_erase else 0.0)
                    self._live_merged = True        # (the overlay leaves it out this frame)
                else:
                    prog.setUniformValue1i("hasLive", 0)
                self._blend_vao.bind()
                f.glDrawArrays(GL_TRIANGLE_STRIP, 0, 4)
                self._blend_vao.release()
                prog.release()
                if dev is not None:
                    f.glDisable(GL_SCISSOR_TEST)
                if live is not None:
                    f.glActiveTexture(GL_TEXTURE0 + 2)
                    f.glBindTexture(GL_TEXTURE_2D, 0)
                if tooth is not None:
                    self._unbind_tooth()
                f.glActiveTexture(GL_TEXTURE0 + 1)
                f.glBindTexture(GL_TEXTURE_2D, 0)
                f.glActiveTexture(GL_TEXTURE0)
                return True
            finally:
                p.endNativePainting()
        except Exception as e:
            print(f"\U0001F3AE Layer blend modes off on the GPU: {e}")
            self._blend_failed = True
            return False


    # -- ✨ the view's point-wise effects, on the graphics card -----------------
    #
    # Grey, contrast + gamma and curves each only map a pixel's value to
    # another (a lookup), the same on the picture and on the paint under the
    # effects. So instead of the CPU running them over the whole picture at
    # every slider step and every pen-up (~70 ms at 6 MP, the paint under
    # them put together on the CPU too), the picture goes up plain and this
    # pass runs them over what is drawn so far (the picture, the layers with
    # ✨ on, the stroke being drawn), where the picture lies - a fraction of a
    # ms, the same numbers as the CPU's tables (see
    # RandomImageViewer._gpu_fx_spec). The other effects (a LUT, groups,
    # edges ...) still go the plain way.

    _FX_FRAG = """
uniform sampler2D dst;          // what is drawn so far (the framebuffer copied)
uniform sampler2D tables;       // 256 x 2: row 0 contrast + gamma (r = g = b), row 1 curves r, g, b
uniform sampler3D lut;          // the 3D LUT: x = r, y = g, z = b (trilinear)
uniform vec2 dstSize;
uniform float gray;             // 0..1 grey mixed in
uniform int hasTable;
uniform int hasCurves;
uniform float curvesOpacity;
uniform int hasLut;
uniform float lutN;             // its size along an axis
uniform float lutStrength;      // 0..1 mixed in
uniform int valuesMode;         // -1 off, 0 luma bands, 1 true values (L*)
uniform int valuesN;
uniform float tones[10];        // the greys shown, darkest first
uniform float valuesOpacity;
uniform int grainKind;          // -1 off, 0 film, 1 even, 2 specks, 3 clouds
uniform sampler2D grainTile;    // the noise tile (R, or RGB when coloured), repeating
uniform float grainN;           // its side
uniform int grainColoured;
uniform float grainScale;       // film / even / clouds: the field x this, in levels
uniform float grainCut;         // specks: the field past this is a speck
uniform float grainK;           // specks: how coloured (0..1)
uniform float dpr;              // device px per canvas px (the CPU grains the canvas px)
uniform float viewH;            // the canvas in device px, for the top-left origin
float toneAt(int i) {
    // (a constant-indexed walk: GLSL 1.20 / ES 1.00 cannot index a uniform array freely everywhere)
    for (int k = 0; k < 10; k++) if (k == i) return tones[k];
    return tones[0];
}
vec3 valueFilter(vec3 v) {
    float L;
    int band;
    if (valuesMode == 0) {
        // luma bands: Rec. 709 on the stored values, N even bands
        float lum = floor(dot(v, vec3(0.2126, 0.7152, 0.0722)) + 0.5);
        band = int(floor(lum * float(valuesN) / 256.0));
    } else {
        // true values: the sRGB curve undone, luminance in 16 bits, CIE L*
        vec3 x = v / 255.0;
        vec3 lin = mix(x / 12.92, pow((x + 0.055) / 1.055, vec3(2.4)), step(0.04045, x));
        vec3 l16 = floor(lin * 65535.0 + 0.5);
        float y = floor(dot(l16, vec3(0.2126, 0.7152, 0.0722)) + 0.5) / 65535.0;
        L = y > 216.0 / 24389.0 ? 116.0 * pow(y, 1.0 / 3.0) - 16.0 : y * 24389.0 / 27.0;
        band = int(floor(L * float(valuesN - 1) / 100.0 + 0.5));
    }
    band = int(clamp(float(band), 0.0, float(valuesN - 1)));
    vec3 tone = vec3(toneAt(band));
    return floor(v * (1.0 - valuesOpacity) + tone * valuesOpacity + 0.5);
}
vec3 grain(vec3 v) {
    vec2 p = floor(vec2(gl_FragCoord.x, viewH - gl_FragCoord.y) / dpr);
    vec4 t = TEX(grainTile, (p + 0.5) / grainN);
    vec3 n = grainColoured == 1 ? t.rgb : t.rrr;
    if (grainKind == 2) {
        // specks: the field's far tails, light and dark
        float f = n.r;
        float base; float shift;
        if (f > grainCut) { base = 255.0; shift = 0.35; }
        else if (f < -grainCut) { base = 0.0; shift = -0.35; }
        else return v;
        if (grainK > 0.0) {
            vec3 tint = clamp(0.5 + 0.3 * n + shift, 0.0, 1.0) * 255.0;
            return clamp(floor((1.0 - grainK) * base + grainK * tint + 0.5), 0.0, 255.0);
        }
        return vec3(base);
    }
    n *= grainScale;
    if (grainKind == 0) {
        // film: most in the midtones (the green channel stands for the value)
        float g = v.g / 255.0;
        n *= 0.2 + 3.2 * g * (1.0 - g);
    }
    return clamp(floor(v + n + 0.5), 0.0, 255.0);
}
vec3 lookup(vec3 v, float row) {
    float y = (row + 0.5) / 2.0;
    return vec3(TEX(tables, vec2((v.r + 0.5) / 256.0, y)).r,
                TEX(tables, vec2((v.g + 0.5) / 256.0, y)).g,
                TEX(tables, vec2((v.b + 0.5) / 256.0, y)).b) * 255.0;
}
void main() {
    vec4 c = TEX(dst, gl_FragCoord.xy / dstSize);
    vec3 v = floor(c.rgb * 255.0 + 0.5);
    if (hasLut == 1) {
        // the cube sampled at its texel centres: linear filtering interpolates
        // the 8 corners as the CPU's trilinear does
        vec3 x = v / 255.0;
        vec3 l = TEX3(lut, (x * (lutN - 1.0) + 0.5) / lutN).rgb;
        v = floor((x * (1.0 - lutStrength) + l * lutStrength) * 255.0 + 0.5);
        v = clamp(v, 0.0, 255.0);
    }
    if (gray > 0.0) {
        // Qt's grey, mixed in as cv2.addWeighted does. Qt 6 makes Grayscale8 as
        // the luminance in linear light (sRGB undone, Rec. 709 weights, sRGB
        // again) - not qGray's (11 r + 16 g + 5 b) / 32, which this was: grey
        // and near-grey pictures agreed, a pure green came out 127 for the
        // CPU's 220, and the canvas's pass showed saturated colours darker.
        vec3 c = v / 255.0;
        vec3 lin = mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(vec3(0.04045), c));
        float lum = dot(lin, vec3(0.2126, 0.7152, 0.0722));
        float g = floor((lum <= 0.0031308 ? lum * 12.92 : 1.055 * pow(lum, 1.0 / 2.4) - 0.055) * 255.0 + 0.5);
        v = gray >= 1.0 ? vec3(g) : floor(v * (1.0 - gray) + g * gray + 0.5);
    }
    if (hasTable == 1) v = lookup(v, 0.0);
    if (hasCurves == 1) {
        vec3 cv = lookup(v, 1.0);
        v = curvesOpacity >= 1.0 ? cv : floor(v * (1.0 - curvesOpacity) + cv * curvesOpacity + 0.5);
    }
    if (valuesMode >= 0) v = valueFilter(v);
    if (grainKind >= 0) v = grain(v);
    OUT = vec4(v / 255.0, 1.0);
}
"""
    _fx_failed = False

    def _shader_heads(self):
        """(vertex head, fragment head, texture fn, output name, output decl)
        for this context's GLSL."""
        from PySide6.QtGui import QSurfaceFormat
        ctx = self.context()
        fmt = ctx.format()
        if ctx.isOpenGLES():
            return ("#version 100\nprecision highp float;\n", "attribute", "varying", "varying",
                    "texture2D", "gl_FragColor", "")
        if fmt.profile() == QSurfaceFormat.CoreProfile:
            return ("#version 330 core\n", "in", "out", "in", "texture", "fragColour", "out vec4 fragColour;\n")
        return ("#version 120\n", "attribute", "varying", "varying", "texture2D", "gl_FragColor", "")

    def _quad_program(self, name, frag_body):
        """A program drawing the unit quad (attribute pos, uniform matrix)
        with *frag_body* (TEX / OUT defined), and its VAO: (program, vao, buffer)."""
        from PySide6.QtOpenGL import QOpenGLShaderProgram, QOpenGLShader, QOpenGLBuffer, QOpenGLVertexArrayObject
        import struct
        head, vin, vout, fin, tex, outv, decl = self._shader_heads()
        vert = (head + f"{vin} vec2 pos;\nuniform mat4 matrix;\n{vout} vec2 tc;\n"
                "void main() { tc = pos; gl_Position = matrix * vec4(pos, 0.0, 1.0); }\n")
        tex3 = "texture" if tex == "texture" else "texture3D"
        frag = (head + f"#define TEX {tex}\n#define TEX3 {tex3}\n#define OUT {outv}\n{fin} vec2 tc;\n{decl}"
                + frag_body)
        prog = QOpenGLShaderProgram()
        if not (prog.addShaderFromSourceCode(QOpenGLShader.Vertex, vert)
                and prog.addShaderFromSourceCode(QOpenGLShader.Fragment, frag)
                and prog.link()):
            raise RuntimeError(f"{name} shader: " + prog.log())
        vao = QOpenGLVertexArrayObject()
        vao.create()
        vao.bind()
        buf = QOpenGLBuffer(QOpenGLBuffer.VertexBuffer)
        buf.create()
        buf.bind()
        data = struct.pack('8f', 0, 0, 1, 0, 0, 1, 1, 1)
        buf.allocate(data, len(data))
        prog.bind()
        loc = prog.attributeLocation("pos")
        prog.enableAttributeArray(loc)
        prog.setAttributeBuffer(loc, 0x1406, 0, 2)          # GL_FLOAT
        prog.release()
        buf.release()
        vao.release()
        return prog, vao, buf

    def _dst_texture(self, dw, dh):
        """A texture the size of the canvas (device px) to copy the
        framebuffer into - kept, made again when the canvas changes size."""
        from PySide6.QtOpenGL import QOpenGLTexture
        dst = getattr(self, '_blend_dst', None)
        if dst is None or (dst.width(), dst.height()) != (dw, dh):
            if dst is not None:
                dst.destroy()
            dst = self._blend_dst = QOpenGLTexture(QOpenGLTexture.Target2D)
            dst.setFormat(QOpenGLTexture.RGBA8_UNorm)
            dst.setSize(dw, dh)
            dst.setMipLevels(1)
            dst.allocateStorage(QOpenGLTexture.RGBA, QOpenGLTexture.UInt8)
            dst.setMinMagFilters(QOpenGLTexture.Nearest, QOpenGLTexture.Nearest)
            dst.setWrapMode(QOpenGLTexture.ClampToEdge)
        return dst

    def _fx_tables(self, spec):
        """The 256 x 2 lookup texture for *spec* (see draw_fx), kept by its key."""
        from PySide6.QtOpenGL import QOpenGLTexture
        kept = getattr(self, '_fx_tab', None)
        if kept is not None and kept[0] == spec['key']:
            return kept[1]
        identity = bytes(range(256))
        table = spec.get('table') or identity
        curves = spec.get('curves')
        row0 = bytearray()
        row1 = bytearray()
        for i in range(256):
            t = table[i]
            row0 += bytes((t, t, t, 255))
            if curves is not None:
                row1 += bytes((curves[3 * i], curves[3 * i + 1], curves[3 * i + 2], 255))
            else:
                row1 += bytes((i, i, i, 255))
        tex = kept[1] if kept is not None else None
        if tex is None:
            tex = QOpenGLTexture(QOpenGLTexture.Target2D)
            tex.setFormat(QOpenGLTexture.RGBA8_UNorm)
            tex.setSize(256, 2)
            tex.setMipLevels(1)
            tex.allocateStorage(QOpenGLTexture.RGBA, QOpenGLTexture.UInt8)
            tex.setMinMagFilters(QOpenGLTexture.Nearest, QOpenGLTexture.Nearest)
            tex.setWrapMode(QOpenGLTexture.ClampToEdge)
        tex.setData(QOpenGLTexture.RGBA, QOpenGLTexture.UInt8, bytes(row0 + row1))
        self._fx_tab = (spec['key'], tex)
        return tex

    def _fx_lut_texture(self, spec):
        """The 3D texture of *spec*'s LUT ('lut': float32 (N, N, N, 4) numpy
        array, [b][g][r]; 'lut_key': its file), kept until another is used."""
        from PySide6.QtOpenGL import QOpenGLTexture
        kept = getattr(self, '_fx_lut', None)
        if kept is not None and kept[0] == spec['lut_key']:
            return kept[1]
        if kept is not None:
            kept[1].destroy()
        arr = spec['lut']
        n = int(spec['lut_size'])
        tex = QOpenGLTexture(QOpenGLTexture.Target3D)
        tex.setFormat(QOpenGLTexture.RGBA32F)
        tex.setSize(n, n, n)
        tex.setMipLevels(1)
        tex.allocateStorage(QOpenGLTexture.RGBA, QOpenGLTexture.Float32)
        tex.setMinMagFilters(QOpenGLTexture.Linear, QOpenGLTexture.Linear)
        tex.setWrapMode(QOpenGLTexture.ClampToEdge)
        tex.setData(QOpenGLTexture.RGBA, QOpenGLTexture.Float32, arr.tobytes())
        self._fx_lut = (spec['lut_key'], tex)
        return tex

    def _fx_grain_texture(self, grain):
        """The noise tile of *grain* (see _gpu_fx_spec: 'tile' float32
        (n, n, 1 | 3), 'key') as a repeating texture, kept until another."""
        from PySide6.QtOpenGL import QOpenGLTexture
        kept = getattr(self, '_fx_grain', None)
        if kept is not None and kept[0] == grain['key']:
            return kept[1]
        if kept is not None:
            kept[1].destroy()
        tile = grain['tile']
        n, channels = tile.shape[0], tile.shape[2]
        tex = QOpenGLTexture(QOpenGLTexture.Target2D)
        tex.setFormat(QOpenGLTexture.R32F if channels == 1 else QOpenGLTexture.RGB32F)
        tex.setSize(n, n)
        tex.setMipLevels(1)
        tex.allocateStorage(QOpenGLTexture.Red if channels == 1 else QOpenGLTexture.RGB, QOpenGLTexture.Float32)
        tex.setMinMagFilters(QOpenGLTexture.Nearest, QOpenGLTexture.Nearest)
        tex.setWrapMode(QOpenGLTexture.Repeat)
        tex.setData(QOpenGLTexture.Red if channels == 1 else QOpenGLTexture.RGB, QOpenGLTexture.Float32,
                    tile.tobytes())
        self._fx_grain = (grain['key'], tex)
        return tex

    def draw_fx(self, p, spec, rect, area):
        """✨ The point-wise effects of *spec* (gray, table, curves,
        curves_opacity - see RandomImageViewer._gpu_fx_spec) run over what is
        drawn so far inside *rect* (canvas coords, the picture): that part of
        the framebuffer copied to a texture and written back through the
        shader. False when the card cannot (then the plain way)."""
        if self._fx_failed:
            return False
        from PySide6.QtGui import QMatrix4x4, QTransform
        GL_TEXTURE_2D, GL_TEXTURE0, GL_BLEND, GL_SCISSOR_TEST = 0x0DE1, 0x84C0, 0x0BE2, 0x0C11
        GL_TRIANGLE_STRIP = 0x0005
        try:
            p.beginNativePainting()
            try:
                prog = getattr(self, '_fx_prog', None)
                if prog is None:
                    prog, self._fx_vao, self._fx_buf = self._quad_program('effects', self._FX_FRAG)
                    self._fx_prog = prog
                f = self.context().functions()
                dpr = self.devicePixelRatioF()
                W, H = self.width(), self.height()
                dw, dh = self._device_size(W, H, dpr)
                box = QRect(math.floor(rect.x() * dpr), math.floor(rect.y() * dpr),
                            math.ceil(rect.width() * dpr) + 1, math.ceil(rect.height() * dpr) + 1)
                box = box.intersected(QRect(0, 0, dw, dh))
                dev = getattr(self, '_area_dev', None) if area is not None else None
                if dev is not None:
                    box = box.intersected(dev)
                if box.isEmpty():
                    return True
                dst = self._dst_texture(dw, dh)
                gx, gy = box.x(), dh - box.y() - box.height()       # GL: from the bottom
                f.glViewport(0, 0, dw, dh)
                f.glActiveTexture(GL_TEXTURE0)
                f.glBindTexture(GL_TEXTURE_2D, dst.textureId())
                f.glCopyTexSubImage2D(GL_TEXTURE_2D, 0, gx, gy, gx, gy, box.width(), box.height())
                tables = self._fx_tables(spec)
                f.glActiveTexture(GL_TEXTURE0 + 1)
                f.glBindTexture(GL_TEXTURE_2D, tables.textureId())
                lut = spec.get('lut')
                if lut is not None:
                    GL_TEXTURE_3D = 0x806F
                    f.glActiveTexture(GL_TEXTURE0 + 2)
                    f.glBindTexture(GL_TEXTURE_3D, self._fx_lut_texture(spec).textureId())
                grain = spec.get('grain')
                if grain is not None:
                    f.glActiveTexture(GL_TEXTURE0 + 3)
                    f.glBindTexture(GL_TEXTURE_2D, self._fx_grain_texture(grain).textureId())
                f.glActiveTexture(GL_TEXTURE0)
                f.glEnable(GL_SCISSOR_TEST)
                f.glScissor(gx, gy, box.width(), box.height())
                f.glDisable(GL_BLEND)           # the shader writes the result itself
                quad = QTransform(W, 0, 0, H, 0, 0)
                prog.bind()
                prog.setUniformValue("matrix", QMatrix4x4(quad * self._clip_space(W, H, dpr)))
                prog.setUniformValue1i("dst", 0)
                prog.setUniformValue1i("tables", 1)
                prog.setUniformValue("dstSize", float(dw), float(dh))
                prog.setUniformValue1f("gray", float(spec.get('gray') or 0.0))
                prog.setUniformValue1i("hasTable", 1 if spec.get('table') is not None else 0)
                prog.setUniformValue1i("hasCurves", 1 if spec.get('curves') is not None else 0)
                prog.setUniformValue1f("curvesOpacity", float(spec.get('curves_opacity', 1.0)))
                prog.setUniformValue1i("lut", 2)
                prog.setUniformValue1i("hasLut", 1 if lut is not None else 0)
                prog.setUniformValue1f("lutN", float(spec.get('lut_size') or 2))
                prog.setUniformValue1f("lutStrength", float(spec.get('lut_strength') or 0.0))
                values = spec.get('values')
                prog.setUniformValue1i("valuesMode", int(values['mode']) if values is not None else -1)
                if values is not None:
                    prog.setUniformValue1i("valuesN", int(values['n']))
                    prog.setUniformValue1f("valuesOpacity", float(values['opacity']))
                    for i, tone in enumerate(values['tones'][:10]):
                        prog.setUniformValue1f(f"tones[{i}]", float(tone))
                prog.setUniformValue1i("grainTile", 3)
                prog.setUniformValue1i("grainKind", int(grain['kind']) if grain is not None else -1)
                if grain is not None:
                    prog.setUniformValue1f("grainN", float(grain['tile'].shape[0]))
                    prog.setUniformValue1i("grainColoured", 1 if grain['tile'].shape[2] == 3 else 0)
                    prog.setUniformValue1f("grainScale", float(grain['scale']))
                    prog.setUniformValue1f("grainCut", float(grain['cut']))
                    prog.setUniformValue1f("grainK", float(grain['k']))
                    prog.setUniformValue1f("dpr", float(dpr))
                    prog.setUniformValue1f("viewH", float(dh))
                self._fx_vao.bind()
                f.glDrawArrays(GL_TRIANGLE_STRIP, 0, 4)
                self._fx_vao.release()
                prog.release()
                f.glDisable(GL_SCISSOR_TEST)
                if lut is not None:
                    f.glActiveTexture(GL_TEXTURE0 + 2)
                    f.glBindTexture(0x806F, 0)
                if grain is not None:
                    f.glActiveTexture(GL_TEXTURE0 + 3)
                    f.glBindTexture(GL_TEXTURE_2D, 0)
                f.glActiveTexture(GL_TEXTURE0 + 1)
                f.glBindTexture(GL_TEXTURE_2D, 0)
                f.glActiveTexture(GL_TEXTURE0)
                f.glBindTexture(GL_TEXTURE_2D, 0)
                return True
            finally:
                p.endNativePainting()
        except Exception as e:
            print(f"\U0001F3AE Effects on the GPU off: {e}")
            self._fx_failed = True
            return False

    def _drop_unused_textures(self):
        """Textures of images no longer drawn: freed (their memory)."""
        used = getattr(self, '_used_textures', None)
        textures = getattr(self, '_textures', None)
        if textures:
            gone = [s for s in textures if s not in (used or ())]
            if gone:
                # Freed with this window's own context current - switching
                # it away (doneCurrent) while the native window was still
                # finishing its frame crashed it.
                from PySide6.QtGui import QOpenGLContext
                ours = QOpenGLContext.currentContext() is self.context()
                if not ours:
                    self.makeCurrent()
                for s in gone:
                    textures.pop(s)[0].destroy()
                if not ours:
                    self.doneCurrent()
        self._used_textures = set()
        kept = self.__dict__.get('_impasto_kept')
        if kept:
            # lit pictures of layers no longer drawn: freed (this context current)
            used_lit = self.__dict__.get('_impasto_used') or set()
            gone = [s_ for s_ in kept if s_ not in used_lit]
            if gone:
                from PySide6.QtGui import QOpenGLContext
                ours = QOpenGLContext.currentContext() is self.context()
                if not ours:
                    self.makeCurrent()
                for s_ in gone:
                    kept.pop(s_)
                if not ours:
                    self.doneCurrent()
        self._impasto_used = set()


# -- 🎮 the GPU canvas: a native OpenGL window inside the canvas ---------------
#
# The canvas drawn on the graphics card while painting. A native child window
# of the canvas (QOpenGLWindow in a window container): Windows composes it
# directly and the main window stays an ordinary one - 0.07 ms an update, Qt
# showing a frame per screen refresh. The two tried before were both slow: an
# OpenGL widget inside the main window made Qt draw the whole window through
# OpenGL (~55 ms a pen move), and a window of its own laid over the canvas
# needed a layered window / hit-test tricks and fell behind the pen.
#
# The mouse, pen, wheel and touch reach this window first: they are handed
# to the canvas (ImageLabel) as they are - its coordinates are the canvas's.
# The panels lying on the canvas become native too, above it.

from PySide6.QtGui import QOpenGLContext  # noqa: E402
from PySide6.QtOpenGL import QOpenGLWindow  # noqa: E402


class GpuCanvasWindow(QOpenGLWindow):
    passes_input = True
    embedded = True

    # the scene drawing, shared with GpuView
    set_scene = GpuView.set_scene
    grab_items = GpuView.grab_items
    free_grab = GpuView.free_grab
    read_grab_box = GpuView.read_grab_box
    _paint_scene = GpuView._paint_scene
    _grabbing = False
    _grab_fbo = 0
    update_area = GpuView.update_area
    _draw_busy = GpuView._draw_busy
    paint_busy = GpuView.paint_busy
    paintGL = GpuView.paintGL
    _layer_texture = GpuView._layer_texture
    _draw_layer_texture = GpuView._draw_layer_texture
    _drop_unused_textures = GpuView._drop_unused_textures
    draw_texture_id = GpuView.draw_texture_id
    _blit = GpuView._blit
    _blend_id = GpuView._blend_id
    _BLEND_FRAG = GpuView._BLEND_FRAG
    _blend_program = GpuView._blend_program
    _blend_layer = GpuView._blend_layer
    _impasto_picture = GpuView._impasto_picture
    _blend_failed = False
    _BRUSH_BLEND_MAIN = GpuView._BRUSH_BLEND_MAIN
    draw_brush_blend = GpuView.draw_brush_blend
    _LAY_FRAG = GpuView._LAY_FRAG
    lay_on_card = GpuView.lay_on_card
    read_card = GpuView.read_card
    _card_rev = GpuView._card_rev
    card_rev = GpuView.card_rev
    _brush_blend_failed = False
    _IMPASTO_FRAG = GpuView._IMPASTO_FRAG
    _TOOTH_FRAG = GpuView._TOOTH_FRAG
    _TOOTH_FN = GpuView._TOOTH_FN
    _bind_tooth = GpuView._bind_tooth
    _unbind_tooth = GpuView._unbind_tooth
    _tooth_of = GpuView._tooth_of
    _tooth_key = staticmethod(GpuView._tooth_key)
    draw_texture_toothed = GpuView.draw_texture_toothed
    _tooth_program = GpuView._tooth_program
    _tooth_texture = GpuView._tooth_texture
    _draw_toothed = GpuView._draw_toothed
    _tooth_failed = False
    _impasto_program = GpuView._impasto_program
    _draw_impasto = GpuView._draw_impasto
    _impasto_lit = GpuView._impasto_lit
    _cover_texture = GpuView._cover_texture
    brush_blend_texture = GpuView.brush_blend_texture
    _float_fbo = GpuView._float_fbo
    _quad_program330 = GpuView._quad_program330
    _plough_failed = False
    plough_begin = GpuView.plough_begin
    plough_texture = GpuView.plough_texture
    plough_box = GpuView.plough_box
    plough_steps = GpuView.plough_steps
    _plough_foot_uniforms = GpuView._plough_foot_uniforms
    plough_fields = GpuView.plough_fields
    plough_fields_card = GpuView.plough_fields_card
    plough_colour_card = GpuView.plough_colour_card
    plough_colour_read = GpuView.plough_colour_read
    plough_colour_texture = GpuView.plough_colour_texture
    _plough_prev = GpuView._plough_prev
    _plough_copy_prev = GpuView._plough_copy_prev
    _GL_COLOR_ATTACHMENT0 = GpuView._GL_COLOR_ATTACHMENT0
    _PUSHED_PAINT_FN = GpuView._PUSHED_PAINT_FN
    _PLOUGH_NOISE = GpuView._PLOUGH_NOISE
    _PLOUGH_COLOUR = GpuView._PLOUGH_COLOUR
    plough_fields_read = GpuView.plough_fields_read
    _PLOUGH_SCRAPE = GpuView._PLOUGH_SCRAPE
    _PLOUGH_SCATTER_V = GpuView._PLOUGH_SCATTER_V
    _PLOUGH_SCATTER_F = GpuView._PLOUGH_SCATTER_F
    _PLOUGH_FIELDS = GpuView._PLOUGH_FIELDS
    _PLOUGH_SETTLE = GpuView._PLOUGH_SETTLE
    _PLOUGH_SPILL = GpuView._PLOUGH_SPILL
    _amount_texture = GpuView._amount_texture
    _cover_key = staticmethod(GpuView._cover_key)
    _sharp_filter = GpuView._sharp_filter
    _FX_FRAG = GpuView._FX_FRAG
    _shader_heads = GpuView._shader_heads
    _quad_program = GpuView._quad_program
    _dst_texture = GpuView._dst_texture
    _fx_tables = GpuView._fx_tables
    _fx_lut_texture = GpuView._fx_lut_texture
    _fx_grain_texture = GpuView._fx_grain_texture
    draw_fx = GpuView.draw_fx
    _fx_failed = False
    _clip_space = staticmethod(GpuView._clip_space)
    _device_size = staticmethod(GpuView._device_size)
    _MIP_BELOW = GpuView._MIP_BELOW
    _keep = GpuView._keep
    ready_for = GpuView.ready_for
    _textures_failed = False

    _INPUT = None

    def __init__(self, window, canvas):
        super().__init__(QOpenGLWindow.PartialUpdateBlit)
        # Presented without waiting for the screen's refresh (swap interval 0):
        # with it, the GPU brush - its own context - waited for the frame just
        # shown every time it was made current again after one, ~6 ms a frame
        # in the middle of the pen's events (makeCurrent: 232 ms in a 120-event
        # stroke; now 9 ms). Windows composes the window itself (no tearing);
        # frames still come only when one is asked for. OVA_VSYNC=1: as before.
        import os as _os
        if _os.environ.get('OVA_VSYNC') != '1':
            fmt = self.format()
            fmt.setSwapInterval(0)
            self.setFormat(fmt)
        self._owner = window
        self._canvas = canvas
        self._full = True
        self._area = None
        self._textures = {}
        self._used_textures = set()
        self._background = QColor(0, 0, 0)
        self._items = []
        self._overlay = None
        self._panels = []
        self._painted = set()
        self.failed = False
        self.active = False
        self.on_top = None
        self.setFlag(Qt.WindowDoesNotAcceptFocus, True)
        from PySide6.QtWidgets import QWidget as _W
        self.box = _W.createWindowContainer(self, canvas)
        self.box.setAttribute(Qt.WA_NativeWindow, True)
        self.box.setFocusPolicy(Qt.NoFocus)
        self.box.passes_input = True        # not a panel over the canvas (see ImageLabel._ui_at)
        self.box.hide()
        canvas.installEventFilter(self)
        self._natives = set()

    # -- what GpuView's drawing asks of it
    def rect(self):
        return QRect(0, 0, self.width(), self.height())

    def devicePixelRatioF(self):
        return self.devicePixelRatio()

    def place(self):
        if self.box.geometry() != self._canvas.rect():
            self.box.setGeometry(self._canvas.rect())
            self._full = True

    def refresh_holes(self):
        self._panels_over()

    def grab_panels(self, panels):
        self._panels = []

    def ensure_shown(self):
        pass

    def isVisible(self):
        return self.box.isVisible()

    def activate(self):
        if not self.active:
            self.active = True
            self.place()
            self.box.show()
            self.box.lower()
            self._raised = set()        # shown again: every panel raised over it once
            self._panels_over()
            self._full = True
            self.requestUpdate()

    def put_away_soon(self, ms=50):
        self.put_away()

    def put_away(self):
        self.active = False
        self._painted = set()
        if self.box.isVisible():
            self.box.hide()

    def _panels_over(self):
        """The panels lying on the canvas: native windows above this one
        (a plain widget under a native window is hidden by it)."""
        # Raised once while shown, not at every frame: each raise of a native
        # window is ~2.3 ms, and with the tool panels on the canvas that was
        # ~10 ms of every zoom step (see activate: the set starts again).
        raised = self.__dict__.setdefault('_raised', set())
        for child in self._canvas.children():
            if (child is self.box or not isinstance(child, QWidget) or child.isWindow()
                    or not child.isVisible()):
                continue
            if child not in self._natives:
                child.setAttribute(Qt.WA_NativeWindow, True)
                self._natives.add(child)
                # dragged across the canvas, it left copies of itself behind:
                # where it was is drawn again when it moves (see eventFilter)
                child.installEventFilter(self)
            if id(child) not in raised:
                child.raise_()
                raised.add(id(child))
                again = getattr(child, '_see_through', None)
                if again is not None:
                    again()             # (a panel: see-through over the canvas - look.see_through)

    def eventFilter(self, obj, event):
        t = event.type()
        if obj is not self._canvas and obj in self._natives and t in (QEvent.Move, QEvent.Resize, QEvent.Hide):
            # a tool panel moved (dragged), resized or shut over the canvas:
            # the place it left drawn again (the next frame, whole - a drag
            # is a few frames, and pieces would miss the corners it swept)
            if self.active and self.box.isVisible():
                self._full = True
                self.requestUpdate()
            return False
        if obj is self._canvas:
            if t == QEvent.Resize:
                self.place()
            elif t == QEvent.CursorChange:
                self.setCursor(self._canvas.cursor())       # the brush ring over the GPU canvas too
            elif t == QEvent.ChildAdded and self.active:
                QTimer.singleShot(0, self._panels_over)
        return False

    # -- keys: back to the app's window. Clicked (the pen on it), this
    # window can take the keyboard focus even with WindowDoesNotAcceptFocus,
    # and it is a bare QWindow: the app's shortcuts (1-8 modes, [ ], I, X,
    # G ...) live on the main window and never saw a key pressed here.
    _KEYS = (QEvent.KeyPress, QEvent.KeyRelease, QEvent.ShortcutOverride)

    def _shortcut_for(self, e):
        """Fire the app's shortcut for key press *e*; True if there was one."""
        from PySide6.QtGui import QKeySequence, QShortcut
        try:
            pressed = QKeySequence(e.keyCombination())
        except Exception:
            return False
        for sc in self._owner.findChildren(QShortcut):
            if not sc.isEnabled() or sc.key().isEmpty():
                continue
            if sc.key().matches(pressed) != QKeySequence.ExactMatch:
                continue
            if e.isAutoRepeat() and not sc.autoRepeat():
                return True
            sc.activated.emit()
            return True
        return False

    def _give_focus_back(self):
        """The keyboard to the main window again (the next keys go the
        usual way, its shortcuts and all)."""
        try:
            handle = self._owner.windowHandle()
            if handle is not None:
                handle.requestActivate()
            self._owner.activateWindow()
            self._canvas.setFocus(Qt.OtherFocusReason)
        except RuntimeError:
            pass

    # -- input: on to the canvas, as it is
    def event(self, e):
        types = self._input_types()
        t = e.type()
        if t in self._KEYS:
            from PySide6.QtWidgets import QApplication
            if t == QEvent.KeyPress and not self._shortcut_for(e):
                QApplication.sendEvent(self._owner, e)      # its own keys (Esc, arrows ...)
            elif t == QEvent.KeyRelease:
                QApplication.sendEvent(self._owner, e)
            QTimer.singleShot(0, self._give_focus_back)
            return True
        if t == QEvent.FocusIn:
            QTimer.singleShot(0, self._give_focus_back)
        if t in types:
            from PySide6.QtWidgets import QApplication
            QApplication.sendEvent(self._canvas, e)
            if t == QEvent.MouseButtonRelease and e.button() == Qt.RightButton:
                # the canvas's right-click menu (it asks for it on this event)
                from PySide6.QtGui import QContextMenuEvent
                pos = e.position().toPoint()
                QApplication.sendEvent(self._canvas, QContextMenuEvent(
                    QContextMenuEvent.Mouse, pos, self._canvas.mapToGlobal(pos), e.modifiers()))
            if t in (QEvent.TabletPress, QEvent.TabletMove, QEvent.TabletRelease):
                return e.isAccepted()       # not taken: Qt makes the mouse event, handed on too
            return True
        return super().event(e)

    @classmethod
    def _input_types(cls):
        if cls._INPUT is None:
            cls._INPUT = {QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseMove,
                          QEvent.MouseButtonDblClick, QEvent.Wheel, QEvent.TabletPress,
                          QEvent.TabletMove, QEvent.TabletRelease, QEvent.TabletEnterProximity,
                          QEvent.TabletLeaveProximity, QEvent.TouchBegin, QEvent.TouchUpdate,
                          QEvent.TouchEnd, QEvent.TouchCancel, QEvent.Enter, QEvent.Leave,
                          QEvent.NativeGesture}
        return cls._INPUT
