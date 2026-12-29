"""🌈 A gradient fill's pixels on the graphics card (main_window._paint_gradient_fill).

The gradient over a whole sheet is ~18 million pixels: the step along it for
each, its colour from a table, a fraction of a step of dither, cut to bytes.
In numpy that was ~0.6 s every time the mouse was let go (and for every redraw
of the mark: undo past it, a project opened). Here: one pass of a shader and
one read back. The same table, the same dither tile tied to the device pixel,
the same arithmetic - the step along it in 32-bit floats on both sides.
"""

import numpy as np
from PySide6.QtGui import QImage
from PySide6.QtOpenGL import (QOpenGLFramebufferObject, QOpenGLFramebufferObjectFormat,
                              QOpenGLTexture)

from random_image_viewer.drawing import gpu_paint as gp

GL_UNSIGNED_SHORT = 0x1403
GL_RGBA = 0x1908
MAX_SIDE = 16384
MAX_PIXELS = 96_000_000

_VERT = """
#version 330 core
layout(location = 0) in vec2 corner;
void main() { gl_Position = vec4(corner * 2.0 - 1.0, 0.0, 1.0); }
"""

_FRAG = """
#version 330 core
uniform sampler2D table;        // n x 1: B G R A premultiplied, 1/256ths of a step
uniform sampler2D tile;         // the dither: T x T, 0..255 a channel
uniform vec2 origin;            // the area's top-left, device px
uniform int radial;
uniform vec4 lin;               // linear: cx, cy, c0, -
uniform vec4 ma;                // radial: m11, m21, ox ; mb: m12, m22, oy ; k in ma.w
uniform vec4 mb;
uniform int steps;
uniform int side;
uniform int deep;               // 1: 16 bits a channel - between the table's steps, no dither, unrounded
out vec4 frag;
void main() {
    vec2 P = gl_FragCoord.xy + origin;          // (pixel + 0.5), device
    float t;
    if (radial == 1) {
        float px = ma.x * P.x + (ma.y * P.y + ma.z);
        float py = mb.x * P.x + (mb.y * P.y + mb.z);
        t = length(vec2(px, py)) * ma.w;
    } else {
        t = (lin.x * P.x + lin.z) + lin.y * P.y;
    }
    if (deep == 1) {
        float u = clamp(t, 0.0, float(steps - 1));
        int i0 = int(floor(u));
        int i1 = min(i0 + 1, steps - 1);
        vec4 w = mix(texelFetch(table, ivec2(i0, 0), 0), texelFetch(table, ivec2(i1, 0), 0), u - float(i0))
                 * (65535.0 / 65280.0);         // (the table's 255 x 256 is full)
        w = clamp(w, 0.0, 1.0);
        w.xyz = min(w.xyz, vec3(w.w));
        frag = vec4(w.z, w.y, w.x, w.w);
        return;
    }
    int i = int(clamp(t + 0.5, 0.0, float(steps - 1)));
    ivec4 v = ivec4(texelFetch(table, ivec2(i, 0), 0) * 65535.0 + 0.5);
    ivec2 d = ivec2(floor(P));
    v += ivec4(texelFetch(tile, ivec2(d.x % side, d.y % side), 0) * 65535.0 + 0.5);
    v >>= 8;
    v.xyz = min(v.xyz, ivec3(v.w));             // premultiplied: colour <= alpha
    frag = vec4(v.z, v.y, v.x, v.w) / 255.0;    // (read back as B G R A)
}
"""

_prog = None
_failed = False
_kept = {}          # 'table' / 'tile' -> (key, QOpenGLTexture)


def available():
    return not _failed


def failed(error):
    global _failed
    _failed = True
    print(f"🌈 gradient on the card off, numpy fills: {error!r}")


def _texture(name, key, data):
    """An RGBA16 texture of *data* ((h, w, 4) uint16), kept while *key* stays."""
    kept = _kept.get(name)
    h, w = data.shape[:2]
    if kept is not None and kept[0] == key:
        return kept[1]
    g = gp.shared()
    tex = kept[1] if kept is not None and (kept[1].width(), kept[1].height()) == (w, h) else None
    if tex is None:
        tex = QOpenGLTexture(QOpenGLTexture.Target2D)
        tex.setFormat(QOpenGLTexture.RGBA16_UNorm)
        tex.setSize(w, h)
        tex.setMipLevels(1)
        tex.allocateStorage()
        tex.setMinMagFilters(QOpenGLTexture.Nearest, QOpenGLTexture.Nearest)
        tex.setWrapMode(QOpenGLTexture.ClampToEdge)
    f = g.f
    f.glBindTexture(gp.GL_TEXTURE_2D, tex.textureId())
    f.glPixelStorei(gp.GL_UNPACK_ALIGNMENT, 1)
    f.glTexSubImage2D(gp.GL_TEXTURE_2D, 0, 0, 0, w, h, GL_RGBA, GL_UNSIGNED_SHORT,
                      np.ascontiguousarray(data, np.uint16).tobytes())
    f.glPixelStorei(gp.GL_UNPACK_ALIGNMENT, 4)
    _kept[name] = (key, tex)
    return tex


def fill(w, h, origin, table, tile, linear=None, radial=None, deep=False):
    """The gradient over a *w* x *h* area whose top-left is device px *origin*:
    a premultiplied ARGB32 QImage. *table*: (n, 4) uint16; *tile*: (T, T, 4)
    uint16. *linear*: (cx, cy, c0) - the step is cx X + c0 + cy Y; *radial*:
    (m11, m21, ox, m12, m22, oy, k) - k times the length of the picture point
    from the centre. None where it cannot (too big for the card)."""
    global _prog
    if w > MAX_SIDE or h > MAX_SIDE or w * h > MAX_PIXELS or w < 1 or h < 1:
        return None
    g = gp.shared()
    g.current()
    if _prog is None:
        _prog = g._program(_VERT, _FRAG)
    n = int(table.shape[0])
    ttex = _texture('table', table.tobytes(), table.reshape(1, n, 4))
    dtex = _texture('tile', id(tile), tile)
    fmt = QOpenGLFramebufferObjectFormat()
    # (*deep*: for a layer 16 bits a channel - RGBA64 comes back)
    fmt.setInternalTextureFormat(gp.GL_RGBA16 if deep else gp.GL_RGBA8)
    out = QOpenGLFramebufferObject(w, h, fmt)
    if not out.isValid():
        raise RuntimeError(f"no {w}x{h} framebuffer")
    try:
        f = g.f
        out.bind()
        f.glViewport(0, 0, w, h)
        f.glDisable(gp.GL_BLEND)
        f.glDisable(gp.GL_SCISSOR_TEST)
        p = _prog
        p.bind()
        g.vao.bind()
        g.quad.bind()
        for loc in (1, 2, 3, 4):
            f.glDisableVertexAttribArray(loc)
        p.enableAttributeArray(0)
        p.setAttributeBuffer(0, gp.GL_FLOAT, 0, 2, 8)
        f.glVertexAttribDivisor(0, 0)
        for unit, (name, tex) in enumerate((('table', ttex), ('tile', dtex))):
            f.glActiveTexture(0x84C0 + unit)
            f.glBindTexture(gp.GL_TEXTURE_2D, tex.textureId())
            p.setUniformValue1i(p.uniformLocation(name), unit)
        f.glActiveTexture(0x84C0)
        p.setUniformValue(p.uniformLocation('origin'), float(origin[0]), float(origin[1]))
        p.setUniformValue1i(p.uniformLocation('steps'), n)
        p.setUniformValue1i(p.uniformLocation('side'), int(tile.shape[0]))
        p.setUniformValue1i(p.uniformLocation('deep'), int(bool(deep)))
        if radial is not None:
            m11, m21, ox, m12, m22, oy, k = (float(v) for v in radial)
            p.setUniformValue1i(p.uniformLocation('radial'), 1)
            p.setUniformValue(p.uniformLocation('ma'), m11, m21, ox, k)
            p.setUniformValue(p.uniformLocation('mb'), m12, m22, oy, 0.0)
        else:
            cx, cy, c0 = (float(v) for v in linear)
            p.setUniformValue1i(p.uniformLocation('radial'), 0)
            p.setUniformValue(p.uniformLocation('lin'), cx, cy, c0, 0.0)
        f.glDrawArrays(gp.GL_TRIANGLE_STRIP, 0, 4)
        from PySide6.QtCore import QRect
        return gp.read_pixels(f, out, QRect(0, 0, w, h))
    finally:
        out.release()
        del out
