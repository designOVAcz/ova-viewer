"""💧 The drying clocks on the graphics card.

Each layer has a clock: for each place (on a coarse grid, the picture's px
times `scale`, at most main_window._WET_MAP_EDGE on its long side) the time
paint was last laid there. A stroke's shaders turn them into how wet the
paint under it is (drag_gl._B_WET, gpu_flat.WetCarry).

They were numpy arrays: each stroke marked where it went with OpenCV at its
pen-up (~2 ms), and each pen-down of a brush that picks up paint took the
largest of the layers' clocks (np.maximum, ~4 ms a layer) and sent the
7 MB of it up to the card again (every stroke had changed it). Here they
are R32F framebuffers, one a layer, kept on the card: a stroke's discs
drawn into its layer's clock (one instanced draw), the layers' largest
made by a pass a layer - nothing goes up or comes back. The CPU gets them
(read()) only when it paints a stroke itself, or shows the wet paint view.

Row y of a clock texture is row y of the grid (as the arrays were sent up).
"""

import numpy as np
from PySide6.QtOpenGL import QOpenGLBuffer

from . import gpu_paint as gp

GL_R32F = 0x822E
GL_RED = 0x1903
GL_FLOAT = 0x1406
GL_PACK_ALIGNMENT = 0x0D05

_DISC_VERT = """
#version 330 core
layout(location = 0) in vec2 corner;
layout(location = 1) in vec3 disc;      // centre (grid px, whole), radius
uniform vec2 size;
out vec2 off;                           // from the disc's centre px, in px
out float rad;
void main() {
    vec2 p = disc.xy + 0.5 + (corner * 2.0 - 1.0) * (disc.z + 1.0);
    off = p - disc.xy - 0.5;
    rad = disc.z;
    gl_Position = vec4(p / size * 2.0 - 1.0, 0.0, 1.0);
}
"""

# (cv2.circle's filled disc: the grid px whose centres lie within r of its centre px)
_DISC_FRAG = """
#version 330 core
in vec2 off;
in float rad;
uniform float now;
out vec4 frag;
void main() {
    vec2 d = floor(off + 0.5);
    if (dot(d, d) > rad * rad + 0.25) discard;
    frag = vec4(now, 0.0, 0.0, 1.0);
}
"""

_MAX_FRAG = """
#version 330 core
uniform sampler2D a;
uniform sampler2D b;
out vec4 frag;
void main() {
    ivec2 p = ivec2(gl_FragCoord.xy);
    frag = vec4(max(texelFetch(a, p, 0).r, texelFetch(b, p, 0).r), 0.0, 0.0, 1.0);
}
"""


# (main_window._wet_grid's wetness and paint_wet_view's alpha, per grid px)
_TINT_FRAG = """
#version 330 core
uniform sampler2D clock;
uniform float now;
uniform float dryT;
uniform float dryFloor;     // < 0: none
uniform vec3 tint;
out vec4 frag;
void main() {
    float t = texelFetch(clock, ivec2(gl_FragCoord.xy), 0).r;
    float wet = clamp((dryT - (now - t)) / (0.5 * dryT), 0.0, 1.0);
    if (t <= 0.0) wet = dryFloor >= 0.0 ? 0.0 : 1.0;
    else if (dryFloor >= 0.0 && t <= dryFloor) wet = 0.0;
    float a = floor(wet * (t <= 0.0 ? 0.10 : 0.38) * 255.0 + 0.5) / 255.0;
    frag = vec4(tint * a, a);
}
"""


class _Tex:
    """A texture id and its size, as QOpenGLTexture's face."""

    def __init__(self, tid, w, h):
        self._id, self._w, self._h = int(tid), int(w), int(h)

    def textureId(self):
        return self._id

    def width(self):
        return self._w

    def height(self):
        return self._h


class Clocks:
    """The layers' drying clocks, on the card (one for the app: see shared())."""

    def __init__(self):
        self.g = g = gp.shared()
        g.current()
        self.size = None            # (w, h) of the grid
        self.maps = {}              # layer key -> FBO (R32F)
        self.ver = 0                # bumped at each change
        self._combined = {}         # (keys, ver) -> _Tex, the last one kept
        self._pair = []             # ping-pong FBOs for the largest of several
        self._disc = g._program(_DISC_VERT, _DISC_FRAG)
        self._discs = QOpenGLBuffer(QOpenGLBuffer.VertexBuffer)
        self._discs.setUsagePattern(QOpenGLBuffer.StreamDraw)
        self._discs.create()
        self._disc_bytes = 0

    # -- the grid ------------------------------------------------------------

    def reset(self, size=None):
        """All clocks gone (a new picture, or the grid's new *size* (w, h))."""
        self.g.current()
        self.maps.clear()
        self._combined.clear()
        self._pair = []
        self.size = tuple(size) if size is not None else None
        self.ver += 1

    def _fbo(self):
        from .drag_gl import _fbo, _nearest
        w, h = self.size
        fbo = _fbo(w, h, GL_R32F)
        _nearest(self.g, fbo.texture())
        f = self.g.f
        fbo.bind()
        f.glViewport(0, 0, w, h)
        f.glDisable(gp.GL_SCISSOR_TEST)
        f.glClearColor(0, 0, 0, 0)
        f.glClear(gp.GL_COLOR_BUFFER_BIT)
        return fbo

    def has(self, key):
        return key in self.maps

    # -- a stroke laid -------------------------------------------------------

    def record(self, key, discs, now):
        """Layer *key*'s clock set to *now* inside *discs* ((n, 3) float: centre
        x, y and radius, grid px - whole numbers, as cv2.circle draws them)."""
        if self.size is None or discs is None or len(discs) == 0:
            return
        g = self.g
        g.current()
        fbo = self.maps.get(key)
        if fbo is None:
            fbo = self.maps[key] = self._fbo()
        data = np.ascontiguousarray(discs, np.float32)
        raw = data.tobytes()
        f = g.f
        g.vao.bind()
        self._discs.bind()
        if len(raw) > self._disc_bytes:
            self._disc_bytes = max(len(raw), 2 * self._disc_bytes)
            self._discs.allocate(self._disc_bytes)
        self._discs.write(0, raw, len(raw))
        w, h = self.size
        fbo.bind()
        f.glViewport(0, 0, w, h)
        f.glDisable(gp.GL_BLEND)
        f.glDisable(gp.GL_SCISSOR_TEST)
        p = self._disc
        p.bind()
        for loc in (2, 3, 4):
            f.glDisableVertexAttribArray(loc)
        g.quad.bind()
        p.enableAttributeArray(0)
        p.setAttributeBuffer(0, gp.GL_FLOAT, 0, 2, 8)
        f.glVertexAttribDivisor(0, 0)
        self._discs.bind()
        p.enableAttributeArray(1)
        p.setAttributeBuffer(1, gp.GL_FLOAT, 0, 3, 12)
        f.glVertexAttribDivisor(1, 1)
        p.setUniformValue(p.uniformLocation('size'), float(w), float(h))
        p.setUniformValue1f(p.uniformLocation('now'), float(now))
        f.glDrawArraysInstanced(gp.GL_TRIANGLE_STRIP, 0, 4, len(data))
        f.glVertexAttribDivisor(1, 0)
        f.glDisableVertexAttribArray(1)
        fbo.release()
        f.glFlush()
        self.ver += 1

    # -- what a stroke reads -------------------------------------------------

    def combined(self, keys):
        """The largest of the clocks of *keys* (those that have one) as a
        texture (_Tex), or None: none has. Kept while nothing changes."""
        keys = tuple(k for k in keys if k in self.maps)
        if not keys:
            return None
        if len(keys) == 1:
            fbo = self.maps[keys[0]]
            return _Tex(fbo.texture(), fbo.width(), fbo.height())
        want = (keys, self.ver)
        got = self._combined.get(want)
        if got is not None:
            return got
        from .drag_gl import _pass, _prog
        g = self.g
        g.current()
        if len(self._pair) != 2:
            self._pair = [self._fbo(), self._fbo()]
        w, h = self.size
        prog = _prog(g, 'clock_max', _MAX_FRAG)
        src = self.maps[keys[0]].texture()
        out = None
        for i, k in enumerate(keys[1:]):
            out = self._pair[i % 2]
            _pass(g, prog, out, (0, 0, w, h), {'a': src, 'b': self.maps[k].texture()}, {})
            src = out.texture()
        g.f.glFlush()
        self._combined = {want: _Tex(out.texture(), w, h)}
        return self._combined[want]

    def tint(self, keys, now, T, floor, colour):
        """👁 The wet paint view's sheen (main_window.paint_wet_view) made here
        from the clocks of *keys*: an RGBA8 texture (_Tex) of the grid, the
        *colour* (r, g, b) premultiplied by how wet each place is - fresh paint
        clearly, older (no clock) faintly - or None: no clocks."""
        src = self.combined(keys)
        if src is None:
            return None
        from .drag_gl import _fbo, _linear, _pass, _prog
        g = self.g
        g.current()
        w, h = self.size
        fbo = getattr(self, '_tint_fbo', None)
        if fbo is None or (fbo.width(), fbo.height()) != (w, h):
            fbo = self._tint_fbo = _fbo(w, h, 0x8058)        # GL_RGBA8
            _linear(g, fbo.texture())
        _pass(g, _prog(g, 'clock_tint', _TINT_FRAG), fbo, (0, 0, w, h), {'clock': src.textureId()},
              {'now': float(now), 'dryT': float(T), 'dryFloor': -1.0 if floor is None else float(floor),
               'tint': tuple(c / 255.0 for c in colour)})
        g.f.glFlush()           # (for the canvas's context to draw it)
        return _Tex(fbo.texture(), w, h)

    def read(self, keys):
        """The largest of the clocks of *keys* as a (h, w) float32 array, or
        None - for the CPU (a stroke it paints, the wet paint view)."""
        tex = self.combined(keys)
        if tex is None:
            return None
        g = self.g
        g.current()
        keys = tuple(k for k in keys if k in self.maps)
        fbo = self.maps[keys[0]] if len(keys) == 1 else None
        if fbo is None:
            fbo = next(f for f in self._pair if f.texture() == tex.textureId())
        w, h = self.size
        out = np.empty((h, w), np.float32)
        fbo.bind()
        g.f.glPixelStorei(GL_PACK_ALIGNMENT, 4)
        g.f.glReadPixels(0, 0, w, h, GL_RED, GL_FLOAT, out)
        fbo.release()
        return out


_shared = None
_failed = False


def shared():
    """The app's clocks on the card, or None: the card cannot (numpy then)."""
    global _shared, _failed
    if _failed:
        return None
    if _shared is None:
        try:
            _shared = Clocks()
        except Exception as e:
            failed(e)
            return None
    return _shared


def failed(error):
    global _failed, _shared
    if not _failed:
        print(f"💧 drying clocks on the graphics card off (numpy): {error!r}")
    _failed = True
    _shared = None


def discs(stamps=None, points=None, width=None, s=1.0):
    """main_window._wet_record's marks as discs ((n, 3) float32: centre x, y,
    radius, grid px): each stamp's (cv2.circle's), or a round-pen line
    *width* wide along *points* - discs at most a third of it apart (as
    cv2.polylines' thick line, with its round ends)."""
    if stamps:
        a = np.asarray([(st[0], st[1], st[2]) for st in stamps], np.float64)
        out = np.empty((len(a), 3), np.float32)
        out[:, 0] = np.round(a[:, 0] * s)
        out[:, 1] = np.round(a[:, 1] * s)
        out[:, 2] = np.maximum(1, np.round(a[:, 2] * s * 0.5))
        return out
    if not points:
        return None
    pts = np.round(np.asarray([(p[0], p[1]) for p in points], np.float64) * s)
    thick = max(1, int(round((width or 1) * s)))
    r = max(1, -(-thick // 2)) + 0.5        # (cv2.polylines: 2 ceil(t / 2) + 1 px across, more on a slant)
    step = max(0.5, thick / 3.0)
    out = [pts[:1]]
    for a, b in zip(pts[:-1], pts[1:]):
        n = max(1, int(np.ceil(np.hypot(*(b - a)) / step)))
        t = (np.arange(1, n + 1, dtype=np.float64) / n)[:, None]
        out.append(np.round(a + (b - a) * t))
    c = np.concatenate(out)
    res = np.empty((len(c), 3), np.float32)
    res[:, :2] = c
    res[:, 2] = r
    return res
