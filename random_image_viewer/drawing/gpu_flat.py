"""🖌 Flat strokes on the graphics card: brushes.FlatStroke, draw for draw.

GpuFlatStroke runs FlatStroke's own geometry (head, swept body pieces cut to
their mitre joints, tail; the same motion frames) in Python, but every
QPainter.drawImage becomes one instanced quad, all of an add() in one draw
call per buffer. The images are not drawn on the CPU at all: the white
masks they come from (the tip's mip copies and BrushTexture.motion_frame's
'profile' / 'front' / 'back') sit in one R8 atlas, and the shader makes each
texel what the CPU's cached variant holds:

* grey (coverage): the mask x the stamp's opacity step, as Qt's const-alpha
  byte multiply - texture.grey / frame_variant(step=...);
* colour: a palette colour x the mask (premultiplied), the colour picked per
  texel by an index map for streaks / particles (_streaked's bands and
  scatter, made exactly as there) - texture.coloured / frame_variant(rgb=).

The texels are then filtered as Qt's raster engine filters a transformed
image under SmoothPixmapTransform (bilinear on 8-bit texels, 4- or 8-bit
sub-pixel weights picked by qdrawhelper's rules), the coverage kept as the
max (GL_MAX on an R8 buffer: the CPU's grey RGB32 under Lighten), the colour
laid SourceOver on an RGBA8 buffer (the CPU's ARGB32 premultiplied), the
body's colour at Qt's const alpha for 0.35. compose: the colour
un-premultiplied, made opaque and cut by the coverage, as FlatStroke.compose.

The buffers cover the whole layer (one stroke at a time per GpuPainter); the
tail and the body's waiting piece, which move with the pen, are drawn on a
small copy of the buffers around them whenever the stroke is shown
(preview) or laid (commit), never into the buffers - as compose() does on
the CPU.

Usage (see GpuFlatStroke):

    stroke = GpuFlatStroke(layer)              # layer: gpu_paint.GpuLayer
    stroke.add(texture, new_stamps, view)      # every pen event
    stroke.preview()                           # every frame; then draw
                                               # layer.texture_id and over it
                                               # stroke.overlay_texture_id
    undo = layer.read(stroke.bounds())         # before laying it
    stroke.commit()
"""

import math

import numpy as np
from PySide6.QtCore import QRect
from PySide6.QtGui import QImage, QPainter, QTransform
from PySide6.QtOpenGL import (QOpenGLBuffer, QOpenGLFramebufferObject,
                              QOpenGLFramebufferObjectFormat, QOpenGLTexture,
                              QOpenGLVertexArrayObject)

from random_image_viewer.drawing import gpu_paint as _gp
from random_image_viewer.drawing.gpu_paint import (GL_BGRA, GL_BLEND, GL_COLOR_BUFFER_BIT,
                                                   GL_DEPTH_TEST, GL_FLOAT, GL_FUNC_ADD, GL_MAX,
                                                   GL_ONE, GL_ONE_MINUS_SRC_ALPHA,
                                                   GL_PACK_ALIGNMENT, GL_PACK_ROW_LENGTH,
                                                   GL_RGBA8, GL_SCISSOR_TEST, GL_TEXTURE_2D,
                                                   GL_TRIANGLE_STRIP, GL_UNPACK_ALIGNMENT,
                                                   GL_UNSIGNED_BYTE, OPACITY_STEPS)

GL_R8 = 0x8229
GL_RED = 0x1903
GL_RGBA = 0x1908
GL_NEAREST = 0x2600
GL_READ_FRAMEBUFFER = 0x8CA8
GL_DRAW_FRAMEBUFFER = 0x8CA9
GL_RGBA16F = 0x881A

ATLAS_SIZE = 4096       # the R8 atlas of tip / motion-frame masks and index maps
PALETTE_W = 64          # colours a palette row holds (STREAKS is 32)
PALETTE_ROWS = 1024
STRIDE = 32             # floats an instance

_FLAT_VERT = """
#version 330 core
layout(location = 0) in vec4 c01;       // corners 0 and 1 (layer px; strip order)
layout(location = 1) in vec4 c23;       // corners 2 and 3
layout(location = 2) in vec4 inv;       // device -> image: du/dx, dv/dx, du/dy, dv/dy
layout(location = 3) in vec4 anchor;    // image u, v at device point (x, y)
layout(location = 4) in vec4 src;       // the mask in the atlas: x, y, w, h
layout(location = 5) in vec4 idx;       // index map in the atlas: x, y, w, h (w = 0: none)
layout(location = 6) in vec4 params;    // grey alpha, colour alpha, palette row, weight bits
layout(location = 7) in vec4 taper;     // body piece: width at its start, end (share of the widest)
uniform vec2 target;
uniform vec2 origin;
flat out vec2 vTaper;
flat out float vFine;
flat out int vStreaks;
flat out vec4 vInv;
flat out vec4 vAnchor;
flat out ivec4 vSrc;
flat out ivec4 vIdx;
flat out ivec4 vParams;
void main() {
    vec2 p = gl_VertexID == 0 ? c01.xy : gl_VertexID == 1 ? c01.zw : gl_VertexID == 2 ? c23.xy : c23.zw;
    gl_Position = vec4((p - origin) / target * 2.0 - 1.0, 0.0, 1.0);
    vInv = inv;
    vTaper = taper.xy;
    vFine = taper.z;
    vStreaks = int(taper.w + 0.5);      // 🖌 fine streaks: the colour's column + 64 x (their palette row + 1); 0 none
    vAnchor = anchor;
    vSrc = ivec4(src + 0.5);
    vIdx = ivec4(idx + 0.5);
    vParams = ivec4(params + 0.5);
}
"""

_FLAT_FRAG = """
#version 330 core
flat in vec2 vTaper;
flat in float vFine;
flat in int vStreaks;
flat in vec4 vInv;
flat in vec4 vAnchor;
flat in ivec4 vSrc;
flat in ivec4 vIdx;
flat in ivec4 vParams;
uniform sampler2D atlas;
uniform sampler2D palette;
uniform sampler2D carried;  // 🖌 Wet on the card: each hair's colour, stamp by stamp (WetCarry)
uniform int pass;           // 0: grey coverage (R), 1: premultiplied colour
uniform vec2 origin;
out vec4 frag;

// a colour: palette column *col* of the instance's row - or, a row below 0,
// the hair's carried colour (WetCarry's record, 512 texels a row)
ivec3 own(int col) {
    if (vParams.z < 0) {
        int i = -vParams.z - 1;
        return ivec3(clamp(texelFetch(carried, ivec2(i & 511, i >> 9), 0).rgb, 0.0, 1.0) * 255.0 + 0.5);
    }
    return ivec3(texelFetch(palette, ivec2(col, vParams.z), 0).rgb * 255.0 + 0.5);
}

int bmul(int x, int a) {    // Qt's BYTE_MUL
    int t = x * a + 128;
    return (t + (t >> 8)) >> 8;
}

int fetch8(ivec2 p) { return int(texelFetch(atlas, p, 0).r * 255.0 + 0.5); }

ivec4 texel(ivec2 t) {
    int a = fetch8(vSrc.xy + t);
    if (pass == 0)
        return ivec4(vParams.x >= 255 ? a : bmul(a, vParams.x), 0, 0, 0);
    int i = 0;
    if (vIdx.z > 0)
        i = fetch8(vIdx.xy + min(t, vIdx.zw - 1));
    ivec3 c;
    if (vStreaks >= 64) {
        // 🖌 a hair with fine streaks (Colour jitter: every speck): its own colour
        // (it may be carrying wet paint), and across it, about a pixel each, the
        // jitter's colours as their difference from their mean (the row's last column)
        int row = (vStreaks >> 6) - 1;
        c = own(vStreaks & 63)
            + ivec3(texelFetch(palette, ivec2(i, row), 0).rgb * 255.0 + 0.5)
            - ivec3(texelFetch(palette, ivec2(63, row), 0).rgb * 255.0 + 0.5);
        c = clamp(c, ivec3(0), ivec3(255));
    } else {
        c = own(i);
    }
    return ivec4(bmul(c.r, a), bmul(c.g, a), bmul(c.b, a), a);
}

void main() {
    vec2 rel = gl_FragCoord.xy + origin - vAnchor.zw;
    vec2 uv = vAnchor.xy + vec2(vInv.x * rel.x + vInv.z * rel.y, vInv.y * rel.x + vInv.w * rel.y);
    if (vTaper.x != 1.0 || vTaper.y != 1.0) {
        // a body piece narrowing / widening along its way (a trapezoid, as
        // FlatStroke's quadToQuad): the profile squeezed across to the width here
        float r = mix(vTaper.x, vTaper.y, clamp(uv.x / float(vSrc.z), 0.0, 1.0));
        if (r <= 0.0)
            discard;
        float mid = float(vSrc.w) * 0.5;
        uv.y = (uv.y - mid) / r + mid;
    }
    if (uv.x < 0.0 || uv.y < 0.0 || uv.x >= float(vSrc.z) || uv.y >= float(vSrc.w))
        discard;
    int bits = vParams.w;
    int W = 1 << bits;
    vec2 f = uv - 0.5;
    vec2 fl = floor(f);
    ivec2 d = clamp(ivec2(floor((f - fl) * float(W))), ivec2(0), ivec2(W - 1));
    ivec2 p1 = ivec2(fl);
    ivec2 hi = vSrc.zw - 1;
    ivec2 a = clamp(p1, ivec2(0), hi);
    ivec2 b = clamp(p1 + 1, ivec2(0), hi);
    ivec4 tl = texel(a);
    ivec4 tr = texel(ivec2(b.x, a.y));
    ivec4 bl = texel(ivec2(a.x, b.y));
    ivec4 br = texel(b);
    ivec4 v = (tl * ((W - d.x) * (W - d.y)) + tr * (d.x * (W - d.y))
               + bl * ((W - d.x) * d.y) + br * (d.x * d.y)) >> (2 * bits);
    if (pass == 0) {
        frag = vec4(float(v.x) / 255.0, 0.0, 0.0, 1.0);
        return;
    }
    int ca = vParams.y;
    if (ca < 255)
        v = ivec4(bmul(v.r, ca), bmul(v.g, ca), bmul(v.b, ca), bmul(v.a, ca));
    frag = vec4(v) / 255.0;
    if (vFine > 0.0)
        frag *= vFine;      // (a build-up stamp's own opacity, unrounded: GpuBuildStroke)
}
"""

_COMPOSE_VERT = """
#version 330 core
uniform vec4 box;          // x, y, w, h: layer px
uniform vec2 target;       // target size
uniform vec2 origin;       // target's top-left, layer px
void main() {
    vec2 c = vec2(gl_VertexID & 1, gl_VertexID >> 1);
    vec2 p = box.xy + c * box.zw - origin;
    gl_Position = vec4(p / target * 2.0 - 1.0, 0.0, 1.0);
}
"""

_COMPOSE_FRAG = """
#version 330 core
uniform sampler2D mask;
uniform sampler2D colour;
uniform sampler2D tmask;
uniform sampler2D tcolour;
uniform vec4 tbox;          // the tail's copy of the buffers: layer px x, y, w, h (w = 0: none)
uniform vec2 origin;
uniform sampler2D grainTile;    // the paper's tooth (brushes._paper_tile('grain'))
uniform float dry;          // 0: off. A dry brush: the paint only where the canvas stands high
uniform float ref;          // the stroke's own opacity (coverage of a fully loaded hair)
uniform vec3 ix;            // layer px -> picture x (the view undone)
uniform vec3 iy;
uniform vec2 shift;         // each stroke its own piece of the tooth
uniform int speckOn;        // 1: particles all along - the colour is the speckle's (FlatStroke._speck_field)
uniform sampler2D speckTex; // brushes._speck_tile: a colour a cell, SPECK_TILE square, repeating
uniform vec3 sx;            // layer px -> speckle cell x
uniform vec3 sy;
out vec4 frag;

int bmul(int x, int a) {
    int t = x * a + 128;
    return (t + (t >> 8)) >> 8;
}

float speck(vec2 c) { return fract(sin(dot(c, vec2(127.1, 311.7))) * 43758.5453); }

float tile(vec2 q, float px, vec2 shift) {
    return texture(grainTile, (q / px + shift + 0.5) / 256.0).r;
}

void main() {
    ivec2 P = ivec2(floor(gl_FragCoord.xy + origin));
    ivec4 tb = ivec4(tbox + 0.5);
    ivec2 q = P - tb.xy;
    vec4 m;
    vec4 c;
    if (tb.z > 0 && q.x >= 0 && q.y >= 0 && q.x < tb.z && q.y < tb.w) {
        m = texelFetch(tmask, q, 0);
        c = texelFetch(tcolour, q, 0);
    } else {
        m = texelFetch(mask, P, 0);
        c = texelFetch(colour, P, 0);
    }
    int m8 = int(m.r * 255.0 + 0.5);
    if (m8 == 0) {
        frag = vec4(0.0);
        return;
    }
    if (dry > 0.0) {
        // a brush with little paint: it catches on the canvas's peaks and
        // skips the valleys - the less paint a hair still has here (its
        // coverage against the stroke's own), the higher a peak must be.
        // The canvas: fine tooth on slow lumps, fixed to the picture.
        vec3 q3 = vec3(vec2(P) + 0.5, 1.0);
        vec2 q = vec2(dot(ix, q3), dot(iy, q3));
        // (fine only: the gaps are the hairs' - brushes.BristleStroke's starved
        // hairs -, the canvas just roughens them. Slow lumps of it punched the
        // same blotches into every stroke)
        // (specks a picture px small, no shapes of their own: the paper tile read
        // bigger than that gave every hole the same rounded blob, whatever the brush)
        vec2 cell = floor(q) + floor(shift);
        float h = 0.50 * speck(cell) + 0.30 * speck(floor(q * 0.5) + floor(shift) + 37.0)
                + 0.20 * tile(q, 1.2, shift);
        h = clamp(0.5 + (h - 0.5) * 1.8, 0.0, 1.0);
        float rel = clamp(float(m8) / (255.0 * ref), 0.0, 1.0);
        float need = dry * (0.95 - 0.80 * rel) - 0.05;
        float gate = smoothstep(need - 0.10, need, h);
        // (what does land is paint, not a tint: thin places kept nearer the full strength)
        m8 = int(gate * ref * pow(rel, 1.0 - 0.85 * dry) * 255.0 + 0.5);
        if (m8 <= 0) {
            frag = vec4(0.0);
            return;
        }
    }
    ivec4 c8 = ivec4(c * 255.0 + 0.5);
    ivec3 s = ivec3(0);
    if (speckOn == 1) {
        // the speckle hung on the first stamp, its cells crisp (as FlatStroke.compose's brush fill)
        vec3 q3 = vec3(vec2(P) + 0.5, 1.0);
        ivec2 n = textureSize(speckTex, 0);
        ivec2 cell = ivec2(floor(vec2(dot(sx, q3), dot(sy, q3))));
        cell = ((cell % n) + n) % n;
        s = ivec3(texelFetch(speckTex, cell, 0).rgb * 255.0 + 0.5);
    } else if (c8.a >= 255)
        s = c8.rgb;
    else if (c8.a > 0)
        s = min(ivec3(255), (c8.rgb * 255 + c8.a / 2) / c8.a);
    frag = vec4(float(bmul(s.r, m8)), float(bmul(s.g, m8)), float(bmul(s.b, m8)), float(m8)) / 255.0;
}
"""


def _qt_alpha(opacity):
    """Qt's const alpha (0..255) for a QPainter opacity, as the raster engine
    turns it: qRound(opacity * 256), then (a * 255) >> 8."""
    return (int(math.floor(opacity * 256 + 0.5)) * 255) >> 8


BODY_ALPHA = _qt_alpha(0.35)    # brushes.FlatStroke.BODY_COLOUR_MIX
_GREY_ALPHA = [255 if s >= OPACITY_STEPS else _qt_alpha(s / OPACITY_STEPS)
               for s in range(OPACITY_STEPS + 1)]
BODY_STEPS = 255        # brushes.BODY_STEPS: the swept body's opacity, full 8-bit


def _is_speckled(rgb):
    from .brushes import is_speckled
    return is_speckled(rgb)


def _affine(m):
    """A QTransform (or None) as (m11, m12, m21, m22, dx, dy)."""
    if m is None:
        return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    return (m.m11(), m.m12(), m.m21(), m.m22(), m.dx(), m.dy())


def _mul(a, b):
    """*a* then *b* (Qt's a * b)."""
    return (a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3],
            a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3],
            a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5])


def _place(x, y, size, angle, w, h, tip_long):
    """Image (w x h) px -> picture: centred on (x, y), turned, size/tip_long
    (brushes._stamp_matrix and FlatStroke._frame_matrix)."""
    k = size / tip_long
    c, s = math.cos(angle) * k, math.sin(angle) * k
    hw, hh = w / 2.0, h / 2.0
    return (c, s, -s, c, x - c * hw + s * hh, y - s * hw - c * hh)


def _band_map(axis, n, w, h):
    """_streaked's bands: *n* colours across axis *axis* of a w x h image, as
    Qt scales the n-pixel stripe (nearest). (1, w) or (h, 1) uint8 indices."""
    mw, mh = (w, 1) if axis == 0 else (1, h)
    sw, sh = (n, 1) if axis == 0 else (1, n)
    v = np.arange(n, dtype=np.uint8)
    px = np.empty((n, 4), np.uint8)
    px[:, 0], px[:, 1], px[:, 2], px[:, 3] = v, v, v, 255
    stripe = QImage(px.tobytes(), sw, sh, sw * 4, QImage.Format_ARGB32_Premultiplied).copy()
    image = QImage(mw, mh, QImage.Format_ARGB32_Premultiplied)
    image.fill(0)
    p = QPainter(image)
    p.setCompositionMode(QPainter.CompositionMode_Source)
    p.drawImage(QRect(0, 0, mw, mh), stripe)
    p.end()
    a = np.frombuffer(image.constBits(), np.uint8).reshape(mh, image.bytesPerLine())
    return a[:, :mw * 4].reshape(mh, mw, 4)[..., 0].copy()


def _scatter_map(number, n, w, h):
    """_streaked's particles: the colour index of each pixel of a w x h
    image, for map *number* (the same scatter: the same random numbers)."""
    cell = max(1, round(max(w, h) / 160))
    rng = np.random.default_rng(number * 7919 + w * 31 + h)
    idx = rng.integers(0, n, (-(-h // cell), -(-w // cell)))
    idx = np.repeat(np.repeat(idx, cell, 0), cell, 1)[:h, :w]
    return idx.astype(np.uint8)


def _alpha_of(image):
    w, h = image.width(), image.height()
    a = np.frombuffer(image.constBits(), np.uint8).reshape(h, image.bytesPerLine())
    return a[:, :w * 4].reshape(h, w, 4)[..., 3].copy()


class _FlatKit:
    """What flat strokes share on the card: shaders, the mask atlas, the
    palette, and the stroke's buffers (mask R8 + colour RGBA8 over the whole
    layer, a small copy of them for the tail, and the preview overlay)."""

    def __init__(self, gpu):
        self.gpu = gpu
        gpu.current()
        f = gpu.f
        self.program = gpu._program(_FLAT_VERT, _FLAT_FRAG)
        self.compose_program = gpu._program(_COMPOSE_VERT, _COMPOSE_FRAG)
        self.vao = QOpenGLVertexArrayObject()
        self.vao.create()
        self.vao.bind()
        self.instances = QOpenGLBuffer(QOpenGLBuffer.VertexBuffer)
        self.instances.setUsagePattern(QOpenGLBuffer.StreamDraw)
        self.instances.create()
        self.instances.bind()
        self._bytes = 256 * STRIDE * 4
        self.instances.allocate(self._bytes)
        p = self.program
        for loc in range(8):
            p.enableAttributeArray(loc)
            p.setAttributeBuffer(loc, GL_FLOAT, loc * 16, 4, STRIDE * 4)
            f.glVertexAttribDivisor(loc, 1)
        self.vao.release()
        self.empty_vao = QOpenGLVertexArrayObject()     # the compose quad (gl_VertexID)
        self.empty_vao.create()
        self.u = {n: p.uniformLocation(n) for n in ('atlas', 'palette', 'carried', 'pass', 'origin', 'target')}
        self.carried = None     # 🖌 the texture of hairs' carried colours to draw with (WetCarry), or None
        c = self.compose_program
        self.cu = {n: c.uniformLocation(n) for n in ('mask', 'colour', 'tmask', 'tcolour', 'tbox',
                                                     'origin', 'box', 'target', 'grainTile', 'dry',
                                                     'ref', 'ix', 'iy', 'shift', 'speckOn', 'speckTex',
                                                     'sx', 'sy')}
        self._speck_textures = {}   # particles tuple -> QOpenGLTexture (brushes._speck_tile, on the card)
        self.atlas = self._texture(QOpenGLTexture.R8_UNorm, ATLAS_SIZE, ATLAS_SIZE)
        self.palette = self._texture(QOpenGLTexture.RGBA8_UNorm, PALETTE_W, PALETTE_ROWS)
        self._entries = {}      # key -> (x, y, w, h) in the atlas
        self._keep = {}         # id(texture) -> texture (so its id stays its own)
        self._shelf = [0, 0, 0]  # x, y, height of the shelf being filled
        self._rows = {}         # colours tuple -> palette row
        self._slots = {}        # 0xRRGGBB -> (row, column): single colours, packed from the last row up
        self.buffers = None     # (mask, colour) over the layer
        self.overlay = None
        self.temp = None        # (mask, colour) for the tail
        self.last_bounds = None  # the last stroke's bounds (cleared before the next)
        self.busy = None        # the stroke using the buffers now (a live one: lay others on the CPU)

    @staticmethod
    def _texture(fmt, w, h):
        t = QOpenGLTexture(QOpenGLTexture.Target2D)
        t.setFormat(fmt)
        t.setSize(w, h)
        t.setMipLevels(1)
        t.allocateStorage()
        t.setMinMagFilters(QOpenGLTexture.Nearest, QOpenGLTexture.Nearest)
        t.setWrapMode(QOpenGLTexture.ClampToEdge)
        return t

    # -- buffers --------------------------------------------------------------

    @staticmethod
    def _fbo(w, h, internal):
        fmt = QOpenGLFramebufferObjectFormat()
        fmt.setInternalTextureFormat(internal)
        fbo = QOpenGLFramebufferObject(w, h, fmt)
        if not fbo.isValid():
            raise RuntimeError(f"No {w}x{h} framebuffer")
        return fbo

    def layer_buffers(self, w, h):
        """Mask, colour (and the overlay), at least w x h, made / grown here."""
        if (self.buffers is None or self.buffers[0].width() < w or self.buffers[0].height() < h
                or self.overlay.format().internalTextureFormat() != _gp.overlay_format()):
            if self.buffers is not None:
                w, h = max(w, self.buffers[0].width()), max(h, self.buffers[0].height())
            self.buffers = self.overlay = None
            self.buffers = (self._fbo(w, h, GL_R8), self._fbo(w, h, GL_RGBA8))
            # (the stroke as it is laid: 16 bits a channel with the layers - gpu_paint.DEEP)
            self.overlay = self._fbo(w, h, _gp.overlay_format())
            for fbo in self.buffers + (self.overlay,):
                self.clear(fbo, None)
            self.last_bounds = None
        return self.buffers

    def temp_buffers(self, w, h):
        if self.temp is None or self.temp[0].width() < w or self.temp[0].height() < h:
            if self.temp is not None:
                w, h = max(w, self.temp[0].width()), max(h, self.temp[0].height())
            w, h = max(256, w), max(256, h)
            self.temp = (self._fbo(w, h, GL_R8), self._fbo(w, h, GL_RGBA8))
        return self.temp

    def clear(self, fbo, rect):
        f = self.gpu.f
        fbo.bind()
        f.glViewport(0, 0, fbo.width(), fbo.height())
        if rect is not None:
            f.glEnable(GL_SCISSOR_TEST)
            f.glScissor(rect.x(), rect.y(), rect.width(), rect.height())
        f.glClearColor(0, 0, 0, 0)
        f.glClear(GL_COLOR_BUFFER_BIT)
        f.glDisable(GL_SCISSOR_TEST)

    def copy(self, source, rect, target):
        """*rect* of *source* into *target* at (0, 0) (glBlitFramebuffer)."""
        f = self.gpu.f
        f.glBindFramebuffer(GL_READ_FRAMEBUFFER, source.handle())
        f.glBindFramebuffer(GL_DRAW_FRAMEBUFFER, target.handle())
        x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
        f.glBlitFramebuffer(x, y, x + w, y + h, 0, 0, w, h, GL_COLOR_BUFFER_BIT, GL_NEAREST)
        f.glBindFramebuffer(GL_READ_FRAMEBUFFER, 0)
        f.glBindFramebuffer(GL_DRAW_FRAMEBUFFER, 0)

    # -- the atlas and the palette -------------------------------------------

    def reset_atlas(self):
        self._entries.clear()
        self._keep.clear()
        self._shelf = [0, 0, 0]
        self._rows.clear()
        self._slots.clear()
        self.__dict__.pop('_slot_info', None)     # (🖌 bristle colours' places, see _bristle_instances)

    def entry(self, key, make):
        """(x, y, w, h) of *key* in the atlas; *make*() -> (h, w) uint8 array,
        uploaded on first use. MemoryError when the atlas is full."""
        e = self._entries.get(key)
        if e is not None:
            return e
        a = np.ascontiguousarray(make(), np.uint8)
        h, w = a.shape
        sx, sy, sh = self._shelf
        if sx + w > ATLAS_SIZE:
            sx, sy, sh = 0, sy + sh, 0
        if sy + h > ATLAS_SIZE or w > ATLAS_SIZE:
            raise MemoryError("atlas full")
        f = self.gpu.f
        f.glBindTexture(GL_TEXTURE_2D, self.atlas.textureId())
        f.glPixelStorei(GL_UNPACK_ALIGNMENT, 1)
        f.glTexSubImage2D(GL_TEXTURE_2D, 0, sx, sy, w, h, GL_RED, GL_UNSIGNED_BYTE, a.tobytes())
        f.glPixelStorei(GL_UNPACK_ALIGNMENT, 4)
        e = (sx, sy, w, h)
        self._entries[key] = e
        self._shelf = [sx + w, sy, max(sh, h)]
        return e

    def row(self, colours):
        """The palette row holding *colours* (0xRRGGBB ints)."""
        r = self._rows.get(colours)
        if r is not None:
            return r
        if len(self._rows) >= PALETTE_ROWS - (len(self._slots) + PALETTE_W - 1) // PALETTE_W:
            raise MemoryError("palette full")
        r = len(self._rows)
        c = np.array(colours[:PALETTE_W], np.uint32)
        px = np.empty((len(c), 4), np.uint8)
        px[:, 0], px[:, 1], px[:, 2], px[:, 3] = (c >> 16) & 255, (c >> 8) & 255, c & 255, 255
        f = self.gpu.f
        f.glBindTexture(GL_TEXTURE_2D, self.palette.textureId())
        f.glPixelStorei(GL_UNPACK_ALIGNMENT, 1)
        f.glTexSubImage2D(GL_TEXTURE_2D, 0, 0, r, len(c), 1, GL_RGBA, GL_UNSIGNED_BYTE, px.tobytes())
        f.glPixelStorei(GL_UNPACK_ALIGNMENT, 4)
        self._rows[colours] = r
        return r

    def slot(self, rgb):
        """(row, column) of the single colour *rgb* in the palette: packed
        PALETTE_W to a row from the last row up (🖌 bristles, each hair its
        own colour - a row each ran out at 1024 colours)."""
        s = self._slots.get(rgb)
        if s is not None:
            return s
        n = len(self._slots)
        row, col = PALETTE_ROWS - 1 - n // PALETTE_W, n % PALETTE_W
        if row < len(self._rows):
            raise MemoryError("palette full")
        px = bytes(((rgb >> 16) & 255, (rgb >> 8) & 255, rgb & 255, 255))
        f = self.gpu.f
        f.glBindTexture(GL_TEXTURE_2D, self.palette.textureId())
        f.glPixelStorei(GL_UNPACK_ALIGNMENT, 1)
        f.glTexSubImage2D(GL_TEXTURE_2D, 0, col, row, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, px)
        f.glPixelStorei(GL_UNPACK_ALIGNMENT, 4)
        self._slots[rgb] = (row, col)
        return row, col

    # -- drawing --------------------------------------------------------------

    def draw(self, data, targets, size, origin, passes=(0, 1)):
        """The (n, STRIDE) float32 instances into *targets* (mask fbo, colour
        fbo), whose top-left is layer px *origin*, *size* their size.
        *passes*: which of the two to draw (0 coverage, 1 colour) - the
        targets given are those passes' buffers, in that order."""
        f = self.gpu.f
        raw = data.tobytes()
        p = self.program
        p.bind()
        self.vao.bind()
        self.instances.bind()
        if len(raw) > self._bytes:
            self._bytes = max(len(raw), 2 * self._bytes)
            self.instances.allocate(self._bytes)
        self.instances.write(0, raw, len(raw))
        f.glActiveTexture(0x84C0)
        f.glBindTexture(GL_TEXTURE_2D, self.atlas.textureId())
        f.glActiveTexture(0x84C1)
        f.glBindTexture(GL_TEXTURE_2D, self.palette.textureId())
        f.glActiveTexture(0x84C2)
        f.glBindTexture(GL_TEXTURE_2D, int(self.carried) if self.carried else self.palette.textureId())
        f.glActiveTexture(0x84C0)
        u = self.u
        p.setUniformValue1i(u['atlas'], 0)
        p.setUniformValue1i(u['palette'], 1)
        p.setUniformValue1i(u['carried'], 2)
        p.setUniformValue(u['origin'], float(origin[0]), float(origin[1]))
        p.setUniformValue(u['target'], float(size[0]), float(size[1]))
        f.glDisable(GL_DEPTH_TEST)
        f.glDisable(GL_SCISSOR_TEST)
        f.glEnable(GL_BLEND)
        n = len(data)
        for i, fbo in zip(passes, targets):
            fbo.bind()
            f.glViewport(0, 0, size[0], size[1])
            if i == 0:
                f.glBlendEquation(GL_MAX)
                f.glBlendFunc(GL_ONE, GL_ONE)
            else:
                f.glBlendEquation(GL_FUNC_ADD)
                f.glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA)
            p.setUniformValue1i(u['pass'], i)
            f.glDrawArraysInstanced(GL_TRIANGLE_STRIP, 0, 4, n)
        f.glBlendEquation(GL_FUNC_ADD)
        self.vao.release()

    def speck_texture(self, rgb):
        """The speckle for particles tuple *rgb* on the card (made once, a few kept)."""
        tex = self._speck_textures.get(rgb)
        if tex is None:
            from .brushes import _speck_tile
            tile = _speck_tile(rgb).convertToFormat(QImage.Format_RGBA8888)
            tex = QOpenGLTexture(QOpenGLTexture.Target2D)
            tex.setFormat(QOpenGLTexture.RGBA8_UNorm)
            tex.setSize(tile.width(), tile.height())
            tex.setMipLevels(1)
            tex.allocateStorage(QOpenGLTexture.RGBA, QOpenGLTexture.UInt8)
            tex.setData(QOpenGLTexture.RGBA, QOpenGLTexture.UInt8, tile.constBits())
            tex.setMinMagFilters(QOpenGLTexture.Nearest, QOpenGLTexture.Nearest)
            if len(self._speck_textures) >= 8:
                self._speck_textures.pop(next(iter(self._speck_textures))).destroy()
            self._speck_textures[rgb] = tex
        return tex

    def compose(self, target, rect, tbox, blend, size, dry=None, specks=None):
        """The stroke inside *rect* (layer px) into *target* (layer-sized):
        mask + colour (the tail's copy inside *tbox*) as FlatStroke.compose.
        *blend*: SourceOver onto what is there (commit), else replace it.
        *dry*: {'dry', 'ref', 'ix', 'iy'} - broken on the canvas's tooth
        (🛢 Oil's Dry, see GpuBristleStroke.dry_from)."""
        f = self.gpu.f
        mask, colour = self.buffers
        tm, tc = self.temp if self.temp is not None else self.buffers
        target.bind()
        f.glViewport(0, 0, size[0], size[1])
        f.glDisable(GL_DEPTH_TEST)
        f.glDisable(GL_SCISSOR_TEST)
        if blend:
            f.glEnable(GL_BLEND)
            f.glBlendEquation(GL_FUNC_ADD)
            f.glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA)
        else:
            f.glDisable(GL_BLEND)
        p = self.compose_program
        p.bind()
        self.empty_vao.bind()
        for unit, tex in enumerate((mask.texture(), colour.texture(), tm.texture(), tc.texture())):
            f.glActiveTexture(0x84C0 + unit)
            f.glBindTexture(GL_TEXTURE_2D, tex)
        f.glActiveTexture(0x84C0)
        cu = self.cu
        for unit, name in enumerate(('mask', 'colour', 'tmask', 'tcolour')):
            p.setUniformValue1i(cu[name], unit)
        if tbox is None or tbox.isEmpty():
            p.setUniformValue(cu['tbox'], 0.0, 0.0, 0.0, 0.0)
        else:
            p.setUniformValue(cu['tbox'], float(tbox.x()), float(tbox.y()),
                              float(tbox.width()), float(tbox.height()))
        p.setUniformValue(cu['origin'], 0.0, 0.0)
        p.setUniformValue(cu['target'], float(size[0]), float(size[1]))
        p.setUniformValue(cu['box'], float(rect.x()), float(rect.y()),
                          float(rect.width()), float(rect.height()))
        if dry:
            from .gpu_water import _tile_texture
            f.glActiveTexture(0x84C4)
            f.glBindTexture(GL_TEXTURE_2D, _tile_texture('grain').textureId())
            f.glActiveTexture(0x84C0)
            p.setUniformValue1i(cu['grainTile'], 4)
            p.setUniformValue1f(cu['dry'], float(dry['dry']))
            p.setUniformValue1f(cu['ref'], float(dry['ref']))
            p.setUniformValue(cu['ix'], *[float(v) for v in dry['ix']])
            p.setUniformValue(cu['iy'], *[float(v) for v in dry['iy']])
            p.setUniformValue(cu['shift'], float(dry['shift'][0]), float(dry['shift'][1]))
        else:
            p.setUniformValue1f(cu['dry'], 0.0)
        if specks is not None:
            # particles all along: (the speckle's texture, layer px -> cell: (sx, sy))
            tex, (ax, ay) = specks
            f.glActiveTexture(0x84C5)
            f.glBindTexture(GL_TEXTURE_2D, tex.textureId())
            f.glActiveTexture(0x84C0)
            p.setUniformValue1i(cu['speckTex'], 5)
            p.setUniformValue1i(cu['speckOn'], 1)
            p.setUniformValue(cu['sx'], *[float(v) for v in ax])
            p.setUniformValue(cu['sy'], *[float(v) for v in ay])
        else:
            p.setUniformValue1i(cu['speckOn'], 0)
        f.glDrawArrays(GL_TRIANGLE_STRIP, 0, 4)
        f.glEnable(GL_BLEND)
        self.empty_vao.release()


def keep_overlay(gpu, overlay_fbo, rect):
    """*rect* of a finished stroke's overlay kept as a framebuffer of its own
    (the overlay is the next stroke's): (fbo, fence). For a stroke laid into
    its layer on the card (GpuView.lay_on_card) and read back only when the
    layer's image in memory catches up (read_kept)."""
    gpu.current()
    f = gpu.f
    fmt = QOpenGLFramebufferObjectFormat()
    fmt.setInternalTextureFormat(overlay_fbo.format().internalTextureFormat())     # (as deep as the overlay)
    fbo = QOpenGLFramebufferObject(rect.width(), rect.height(), fmt)
    if not fbo.isValid():
        raise RuntimeError(f"No {rect.width()}x{rect.height()} framebuffer")
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    f.glBindFramebuffer(GL_READ_FRAMEBUFFER, overlay_fbo.handle())
    f.glBindFramebuffer(GL_DRAW_FRAMEBUFFER, fbo.handle())
    f.glDisable(GL_SCISSOR_TEST)
    f.glBlitFramebuffer(x, y, x + w, y + h, 0, 0, w, h, GL_COLOR_BUFFER_BIT, GL_NEAREST)
    f.glBindFramebuffer(GL_READ_FRAMEBUFFER, 0)
    f.glBindFramebuffer(GL_DRAW_FRAMEBUFFER, 0)
    sync = gpu.fence()
    f.glFlush()
    if sync is None:
        f.glFinish()
    return fbo, sync


def read_kept(gpu, fbo):
    """A kept stroke (keep_overlay) as a premultiplied ARGB32 QImage."""
    gpu.current()
    out = _gp.read_pixels(gpu.f, fbo, QRect(0, 0, fbo.width(), fbo.height()))
    fbo.release()
    return out


def flat_kit(gpu=None):
    """The GpuPainter's flat-stroke machinery, made on first use."""
    gpu = gpu or _gp.shared()
    kit = getattr(gpu, '_flat_kit', None)
    if kit is None:
        kit = gpu._flat_kit = _FlatKit(gpu)
    return kit


class GpuFlatStroke:
    """A flat stroke (brushes.FlatStroke) painted on the card, for *layer* (a
    gpu_paint.GpuLayer). One at a time per GpuPainter (they share buffers).

        stroke = GpuFlatStroke(layer)
        stroke.add(texture, stamps, view)  # per pen event: StampTrail's new stamps
        stroke.preview()                   # per frame: refresh the overlay
        ... draw layer.texture_id, then stroke.overlay_texture_id over it
        before = layer.read(stroke.bounds())   # undo patch
        stroke.commit()                    # onto the layer; the stroke is done

    *view*: QTransform picture -> layer px (None: the same). The look is
    FlatStroke's: head, swept body, tail, coverage the max, colour laid over
    itself, OPACITY_STEPS, streak / particle colours."""

    FLARE = 1.5
    TURN_EASE = 0.35
    REVERSE_COS = 0.5

    def __init__(self, layer):
        self.layer = layer
        self.gpu = layer.gpu
        self.gpu.current()
        self.kit = k = flat_kit(self.gpu)
        k.busy = self           # (the buffers are this stroke's until it ends - see _end)
        k.layer_buffers(layer.width, layer.height)
        if k.last_bounds is not None:
            for fbo in k.buffers + (k.overlay,):
                k.clear(fbo, k.last_bounds)
            k.last_bounds = None
        self._records = []      # draws waiting for the card (see _flush)
        self._first = None
        self._prev = None
        self._dir = None
        self._reach = None
        self._width = None
        self._tail = None
        self._pend = None
        self._restart = False
        self.head = None
        self._bounds = None     # layer px laid so far (QRect)
        self._dirty = None      # changed since the last preview()
        self._tbox = None       # the tail's copy, at the last preview
        self._levels = {}       # id(texture) -> [(w, h)] per level
        self.sync = None        # the last preview's fence (see wait)
        self.done = False
        self._dry_set = None    # 🛢 Oil's Dry (GpuBristleStroke.dry_from): compose's *dry*
        self._specks = None     # particles all along: compose's *specks* (see _speck_field)

    # -- the app's side -------------------------------------------------------

    @property
    def overlay_texture_id(self):
        """The preview: premultiplied RGBA8, as big as the layer (or bigger -
        see overlay_size), row 0 = the layer's top; the stroke as commit()
        would lay it, transparent elsewhere."""
        return self.kit.overlay.texture()

    @property
    def overlay_size(self):
        return self.kit.overlay.width(), self.kit.overlay.height()

    @property
    def overlay_fbo(self):
        """The preview's framebuffer (to blit from: 💦 the live bleed)."""
        return self.kit.overlay

    def bounds(self):
        """Layer px the stroke covers so far, tail included (QRect)."""
        b = self._bounds
        t = self._tail_records()
        tb = self._records_box(t) if t else None
        if tb is not None:
            b = tb if b is None else b.united(tb)
        if b is None:
            return QRect()
        return b.intersected(QRect(0, 0, self.layer.width, self.layer.height))

    def add(self, texture, stamps, view=None):
        """Lay *stamps* (x, y, size, angle, opacity, rgb), picture coords,
        through *view* (picture -> layer px). Returns the layer QRect laid
        (not counting the tail, see preview), or None."""
        self.gpu.current()
        self._lay_stamps(texture, stamps, view)
        return self._flush()

    def preview(self):
        """The overlay brought up to date (the tail and the body's waiting
        piece included). Returns the layer QRect redrawn, or None."""
        g = self.gpu
        g.current()
        self._flush()
        tbox = self._draw_tail_copy()
        rect = self._dirty
        for r in (tbox, self._tbox):
            if r is not None and not r.isEmpty():
                rect = r if rect is None else rect.united(r)
        self._tbox = tbox
        self._dirty = None
        if rect is None:
            return None
        rect = rect.intersected(QRect(0, 0, self.layer.width, self.layer.height))
        if rect.isEmpty():
            return None
        k = self.kit
        k.compose(k.overlay, rect, tbox, False, self.overlay_size, dry=self._dry_set, specks=self._specks)
        # Finished before the canvas samples it: the canvas window draws this
        # texture from its own (shared) context, and with glFlush alone it
        # sampled it half written - the stroke torn by bare 1 px rows, a
        # ladder of grey lines through it while the pen was down. A fence
        # the canvas waits on, on the card (see wait); glFinish, which made
        # the CPU wait ~3 ms a frame, only where there are no sync objects.
        if self.sync is not None:
            g.delete_sync(self.sync)
        self.sync = g.fence()
        g.f.glFlush()
        if self.sync is None:
            g.f.glFinish()
        return rect

    def wait(self):
        """In the context about to draw the overlay (the GPU canvas): its next
        commands wait, on the card, for the last preview's draws."""
        s, self.sync = self.sync, None
        if s is not None:
            self.gpu.wait_gpu(s)

    def commit(self):
        """Lay the stroke on the layer (SourceOver), tail and all. Returns the
        layer QRect changed, or None (read it from the layer *before*, for
        undo: layer.read(stroke.bounds()))."""
        g = self.gpu
        g.current()
        self._flush()
        tbox = self._draw_tail_copy()
        rect = self.bounds()
        if not rect.isEmpty():
            self.kit.compose(self.layer.fbo, rect, tbox, True, (self.layer.width, self.layer.height),
                             dry=self._dry_set, specks=self._specks)
        g.f.glFlush()
        self._end(rect)
        return rect if not rect.isEmpty() else None

    def cancel(self):
        """Drop the stroke (the overlay is cleared when the next one starts)."""
        self.gpu.current()
        self._end(self.bounds())

    def _end(self, rect):
        if self.sync is not None:
            self.gpu.delete_sync(self.sync)
            self.sync = None
        b = rect if not rect.isEmpty() else None
        if self._tbox is not None:
            b = self._tbox if b is None else b.united(self._tbox)
        self.kit.last_bounds = b
        self.done = True
        if self.kit.busy is self:
            self.kit.busy = None

    def read_overlay(self, rect):
        """The preview inside *rect* as a premultiplied ARGB32 QImage."""
        self.gpu.current()
        return _gp.read_pixels(self.gpu.f, self.kit.overlay, rect)     # (16 bits a channel when the overlay is)

    # -- FlatStroke's geometry (see brushes.FlatStroke for the why) -----------

    def _dims(self, texture):
        d = self._levels.get(id(texture))
        if d is None:
            d = self._levels[id(texture)] = [(im.width(), im.height()) for im in texture._levels]
        return d

    @staticmethod
    def _turn(stamp, direction):
        return math.degrees(stamp[3] - math.atan2(direction[1], direction[0]))

    def _body(self, texture, level, stamp, tip_long, scale):
        """FlatStroke._body, line for line."""
        self.head = None
        if self._first is None:
            self._first = self._prev = stamp
            return []
        prev = self._prev
        dx, dy = stamp[0] - prev[0], stamp[1] - prev[1]
        moved = math.hypot(dx, dy)
        if moved < max(0.25, (0.04 * stamp[2]) if self._dir is None else 0.25):
            return []
        self._prev = stamp
        step = (dx / moved, dy / moved)
        if self._dir is None:
            self._dir = step
        else:
            e = self.TURN_EASE
            nx, ny = self._dir[0] + (step[0] - self._dir[0]) * e, self._dir[1] + (step[1] - self._dir[1]) * e
            n = math.hypot(nx, ny)
            self._dir = (nx / n, ny / n) if n > 1e-6 else step
        d = self._dir
        turn = self._turn(stamp, d)
        frame = texture.motion_frame(level, turn)
        k = stamp[2] / tip_long
        width = frame['h'] * k
        if self._reach is None:
            first = self._first
            f_frame = texture.motion_frame(level, self._turn(first, d))
            # The body grows from the first stamp's middle, inside the tip
            # laid there whole (holes closed, see motion_frame 'whole'). From
            # its front edge, with the tip's front filled out to it, the
            # start was a square slab that stood out as the stroke curved.
            self._reach = (first[0], first[1])
            self._width = f_frame['h'] * first[2] / tip_long
            self.head = (first, self._turn(first, d), d)
            # The reach starts at the first stamp's front edge, half a tip
            # ahead: the next few stamps lie behind it. That is the pen
            # still crossing the first stamp, not turning back - taken for
            # a turn, every stroke restarted at its second stamp, its head
            # the raw tip (a speckled tip's holes as a dark blob at the
            # start) and never the filled 'front'.
            self._in_head = True
        tx, ty = stamp[0], stamp[1]
        rx, ry = self._reach
        vx, vy = tx - rx, ty - ry
        far = math.hypot(vx, vy)
        if (not getattr(self, '_in_head', False) and far >= 0.25
                and vx * d[0] + vy * d[1] < self.REVERSE_COS * far):
            self._dir = step
            frame = texture.motion_frame(level, self._turn(stamp, step))
            self._reach = (tx, ty)
            self._width = frame['h'] * k
            self.head = (stamp, self._turn(stamp, step), step)
            self._restart = True
            return []
        if (tx - rx) * d[0] + (ty - ry) * d[1] < 0.25:
            return []
        self._reach = (tx, ty)
        self._in_head = False
        span = math.hypot(tx - rx, ty - ry)
        was = self._width
        width = min(max(width, was - self.FLARE * span), was + self.FLARE * span)
        self._width = width
        pieces = max(1, min(32, math.ceil(span * scale / 6.0)))
        fh = frame['h']
        out = []
        for i in range(pieces):
            a, b = i / pieces, (i + 1) / pieces
            out.append({'s': (rx + (tx - rx) * a, ry + (ty - ry) * a),
                        'e': (rx + (tx - rx) * b, ry + (ty - ry) * b),
                        'w0': was + (width - was) * a, 'w1': was + (width - was) * b,
                        'd': d, 'turn': turn, 'fh': fh})
        return out

    @staticmethod
    def _bisector(d1, d2):
        bx, by = d1[0] + d2[0], d1[1] + d2[1]
        n = math.hypot(bx, by)
        return (bx / n, by / n) if n > 1e-6 else d2

    def _push_piece(self, piece, sink):
        pend = self._pend
        if pend is not None:
            joint = self._bisector(pend['d'], piece['d'])
            pend['end_cut'] = joint
            piece['start_cut'] = joint
            self._piece_record(pend, sink, BODY_ALPHA)
        else:
            piece['start_cut'] = None
        self._pend = piece

    def _flush_piece(self, sink):
        pend, self._pend = self._pend, None
        if pend is not None:
            pend['end_cut'] = None
            self._piece_record(pend, sink, BODY_ALPHA)

    def _piece_record(self, piece, sink, colour_alpha, end_cut=Ellipsis):
        """FlatStroke._piece_strip + _draw_piece: the 1-px profile stretched
        over the piece, cut to its joints by a clip quad. *end_cut* given:
        that instead of the piece's own (None: square-ended, as compose)."""
        d = piece['d']
        ax, ay = -d[1], d[0]
        (sx, sy), (ex, ey) = piece['s'], piece['e']
        half = max(piece['w0'], piece['w1']) / 2
        view, scale = piece['view']
        px = 1.0 / max(scale, 1e-6)
        start_cut = piece.get('start_cut')
        end_cut = piece.get('end_cut') if end_cut is Ellipsis else end_cut

        def reach(cut):
            if cut is None:
                return 0.0
            c = abs(cut[0] * d[0] + cut[1] * d[1])
            s = math.sqrt(max(0.0, 1.0 - c * c))
            return half * s / max(c, 0.3)

        back = reach(start_cut) + px
        fwd = reach(end_cut) + px
        bx, by = sx - d[0] * back, sy - d[1] * back
        fx, fy = ex + d[0] * fwd, ey + d[1] * fwd
        # a trapezoid from its start's width to its end's (FlatStroke.piece_widths):
        # the strip at the widest, the shader squeezes the profile to each place's
        from random_image_viewer.drawing.brushes import FlatStroke
        wb, wf = FlatStroke.piece_widths(piece, back, fwd)
        wd = max(wb, wf, 1e-6)
        taper = (wb / wd, wf / wd)
        h = piece['fh']
        m = (fx - bx, fy - by, ax * wd / h, ay * wd / h, bx - ax * wd / 2, by - ay * wd / 2)
        side = half * 1.6 + px

        def line(centre, cut, shift):
            if cut is None:
                cx, cy = -d[1], d[0]
            else:
                cx, cy = -cut[1], cut[0]
            k = side / max(abs(cx * ax + cy * ay), 0.3)
            ox, oy = centre[0] + d[0] * shift, centre[1] + d[1] * shift
            return (ox - cx * k, oy - cy * k), (ox + cx * k, oy + cy * k)

        s0, s1 = line(piece['s'], start_cut, -px)
        e0, e1 = line(piece['e'], end_cut, px)
        if (e0[0] - s0[0]) * d[0] + (e0[1] - s0[1]) * d[1] <= 0 \
                or (e1[0] - s1[0]) * d[0] + (e1[1] - s1[1]) * d[1] <= 0:
            s0 = (bx - ax * side * 2 - d[0] * half, by - ay * side * 2 - d[1] * half)
            s1 = (bx + ax * side * 2 - d[0] * half, by + ay * side * 2 - d[1] * half)
        v = view
        clip = [(v[0] * x + v[2] * y + v[4], v[1] * x + v[3] * y + v[5]) for x, y in (s0, e0, s1, e1)]
        level, turn, step, rgb, texture = piece['lay']
        sink.append((_mul(m, view), 1, h, texture, ('mf', level, turn, 'profile'),
                     step, colour_alpha, ('frame', rgb), clip, taper))

    def _speck_field(self, texture, stamp, view):
        """Particles all along (FlatStroke._speck_field, to the cell): the colour a
        speckle of its own under the whole stroke, cells a speck big, hung on
        the first stamp - its place, turn and size. Kept as layer px -> cell."""
        x, y, size, angle = stamp[:4]
        tip = texture._levels[0]
        long_side = max(tip.width(), tip.height())
        cell = size * max(1, round(long_side / 160)) / long_side
        place = QTransform()
        place.translate(x, y)
        place.rotateRadians(angle)
        place.scale(cell, cell)
        m = place * view if view is not None else place
        inv, ok = m.inverted()
        if not ok:
            return
        self._specks = (self.kit.speck_texture(stamp[5]),
                        ((inv.m11(), inv.m21(), inv.dx()), (inv.m12(), inv.m22(), inv.dy())))

    def _lay_stamps(self, texture, stamps, view):
        v = _affine(view)
        scale = math.sqrt(abs(v[0] * v[3] - v[1] * v[2]))
        dims = self._dims(texture)
        sink = self._records
        stamp_max = getattr(texture, 'stamp_max', False)
        fs = texture.FRAME_STEP
        for stamp in stamps:
            on_screen = stamp[2] * scale
            step = round(stamp[4] * OPACITY_STEPS)
            if on_screen < 0.4 or step <= 0:
                continue
            level = texture.level(on_screen)
            step = min(OPACITY_STEPS, step)
            lw, lh = dims[level]
            tip_long = max(lw, lh)
            if stamp_max:
                sink.append((_mul(_place(stamp[0], stamp[1], stamp[2], stamp[3], lw, lh, tip_long), v),
                             lw, lh, texture, ('tip', level), step, 255, ('tip', stamp[5]), None))
                continue
            is_first = self._first is None
            if is_first and _is_speckled(stamp[5]):
                self._speck_field(texture, stamp, view)
            self._restart = False
            pieces = self._body(texture, level, stamp, tip_long, scale)
            if is_first:
                sink.append((_mul(_place(stamp[0], stamp[1], stamp[2], stamp[3], lw, lh, tip_long), v),
                             lw, lh, texture, ('tip', level), step, 255, ('tip', stamp[5]), None))
                continue
            if self.head is not None:
                first, turn, d = self.head
                if self._restart:
                    self._flush_piece(sink)
                    frame = texture.motion_frame(level, turn)
                    tq = int(round(turn / fs) * fs) % 360
                    m = _place(first[0], first[1], first[2], math.atan2(d[1], d[0]),
                               frame['w'], frame['h'], tip_long)
                    sink.append((_mul(m, v), frame['w'], frame['h'], texture, ('mf', level, tq, 'whole'),
                                 step, 255, ('frame-end', first[5]), None))
                else:
                    frame = texture.motion_frame(level, turn)
                    tq = int(round(turn / fs) * fs) % 360
                    m = _place(first[0], first[1], first[2], math.atan2(d[1], d[0]),
                               frame['w'], frame['h'], tip_long)
                    sink.append((_mul(m, v), frame['w'], frame['h'], texture, ('mf', level, tq, 'whole'),
                                 step, 255, ('frame-end', first[5]), None))
            for piece in pieces:
                # the body at full 8-bit opacity (brushes.BODY_STEPS), as FlatStroke
                fine = max(1, min(BODY_STEPS, round(stamp[4] * BODY_STEPS)))
                piece['lay'] = (level, int(round(piece['turn'] / fs) * fs) % 360,
                                ('alpha', _qt_alpha(fine / BODY_STEPS)), stamp[5], texture)
                piece['view'] = (v, scale)
                self._push_piece(piece, sink)
            if self._reach is not None:
                self._tail = (texture, level, step, stamp, v, self._dir)

    def _tail_records(self):
        """FlatStroke.compose's extras: the body's waiting piece (square-ended,
        its colour at full strength) and _draw_tail's tip and 'back' fill."""
        out = []
        if self._pend is not None:
            self._piece_record(self._pend, out, 255, end_cut=None)
        if self._tail is not None:
            texture, level, step, stamp, v, d = self._tail
            lw, lh = self._dims(texture)[level]
            tip_long = max(lw, lh)
            turn = self._turn(stamp, d)
            frame = texture.motion_frame(level, turn)
            fs = texture.FRAME_STEP
            tq = int(round(turn / fs) * fs) % 360
            m = _place(stamp[0], stamp[1], stamp[2], math.atan2(d[1], d[0]), frame['w'], frame['h'],
                       tip_long)
            # the tip itself, its holes closed, streaks along the stroke (BrushTexture.motion_frame)
            out.append((_mul(m, v), frame['w'], frame['h'], texture, ('mf', level, tq, 'whole'),
                        step, 255, ('frame-end', stamp[5]), None))
            rx, ry = self._reach
            big = 4 * (frame['w'] + frame['h']) * stamp[2] / tip_long + 4
            ax, ay = d
            lx, ly = -ay, ax
            corners = [(rx + lx * big, ry + ly * big), (rx - lx * big, ry - ly * big),
                       (rx + lx * big + ax * big, ry + ly * big + ay * big),
                       (rx - lx * big + ax * big, ry - ly * big + ay * big)]
            clip = [(v[0] * x + v[2] * y + v[4], v[1] * x + v[3] * y + v[5]) for x, y in corners]
            m = _place(stamp[0], stamp[1], stamp[2], math.atan2(d[1], d[0]), frame['w'], frame['h'],
                       tip_long)
            out.append((_mul(m, v), frame['w'], frame['h'], texture, ('mf', level, tq, 'back'),
                        step, 255, ('frame-end', stamp[5]), clip))
        return out

    # -- records -> instances on the card -------------------------------------
    # a record: (image -> layer px affine, w, h, texture, mask key, opacity
    # step, colour alpha, colour spec, clip quad in layer px or None)

    @staticmethod
    def _records_box(records):
        x0 = y0 = math.inf
        x1 = y1 = -math.inf
        for rec in records:
            m, w, h, clip = rec[0], rec[1], rec[2], rec[8]
            pts = [(m[4], m[5]), (m[0] * w + m[4], m[1] * w + m[5]),
                   (m[2] * h + m[4], m[3] * h + m[5]),
                   (m[0] * w + m[2] * h + m[4], m[1] * w + m[3] * h + m[5])]
            ax0, ax1 = min(p[0] for p in pts), max(p[0] for p in pts)
            ay0, ay1 = min(p[1] for p in pts), max(p[1] for p in pts)
            if clip is not None:
                # drawn where both the strip and the clip are
                ax0, ax1 = max(ax0, min(p[0] for p in clip)), min(ax1, max(p[0] for p in clip))
                ay0, ay1 = max(ay0, min(p[1] for p in clip)), min(ay1, max(p[1] for p in clip))
            x0, y0, x1, y1 = min(x0, ax0), min(y0, ay0), max(x1, ax1), max(y1, ay1)
        if x0 > x1 or y0 > y1:
            return None
        bx, by = math.floor(x0) - 1, math.floor(y0) - 1
        return QRect(bx, by, math.ceil(x1) + 2 - bx, math.ceil(y1) + 2 - by)

    def _colour_spec(self, spec, w, h):
        """(palette row, index map entry or None) for a colour spec."""
        kind, rgb = spec
        k = self.kit
        if isinstance(rgb, int):
            return k.row((int(rgb),)), None
        axis, colours = rgb[0], tuple(rgb[1:])
        if kind == 'frame' and axis < 0:
            # particles in the body: their average (as frame_variant)
            from random_image_viewer.drawing.brushes import particles_mean
            return k.row((particles_mean(rgb),)), None
        n = len(colours)
        if kind == 'frame' or (kind == 'frame-end' and axis >= 0):
            axis = 1                    # frame_variant: bands run along the motion
        # ('frame-end': the front and the tail - particles keep their speckle
        # there, as frame_variant does)
        if axis < 0:
            num = -1 - axis
            e = k.entry(('scatter', num, n, w, h), lambda: _scatter_map(num, n, w, h))
        elif axis == 0:
            e = k.entry(('band', 0, n, w), lambda: _band_map(0, n, w, h))
        else:
            e = k.entry(('band', 1, n, h), lambda: _band_map(1, n, w, h))
        return k.row(colours), e

    def _source(self, texture, key):
        k = self.kit
        full = (id(texture),) + key
        e = k._entries.get(full)
        if e is not None:
            return e
        k._keep[id(texture)] = texture
        if key[0] == 'tip':
            return k.entry(full, lambda: _alpha_of(texture._levels[key[1]]))
        _, level, turn, part = key
        return k.entry(full, lambda: _alpha_of(texture.motion_frame(level, turn)[part]))

    def _instances(self, records):
        rows = []
        for rec in records:
            m, w, h, texture, key, step, colour_alpha, spec, clip = rec[:9]
            taper = rec[9] if len(rec) > 9 else (1.0, 1.0)
            det = m[0] * m[3] - m[1] * m[2]
            if abs(det) < 1e-12:
                continue
            sx, sy, _, _ = self._source(texture, key)
            row, ie = self._colour_spec(spec, w, h)
            if clip is None:
                c0 = (m[4], m[5])
                c = (m[4], m[5], m[0] * w + m[4], m[1] * w + m[5], m[2] * h + m[4], m[3] * h + m[5],
                     m[0] * w + m[2] * h + m[4], m[1] * w + m[3] * h + m[5])
            else:
                c0 = clip[0]
                c = clip[0] + clip[1] + clip[2] + clip[3]
            i11, i12, i21, i22 = m[3] / det, -m[1] / det, -m[2] / det, m[0] / det
            rx, ry = c0[0] - m[4], c0[1] - m[5]
            # Qt's bilinear sub-pixel precision (qdrawhelper's fast paths:
            # 8 bits scaling up, 4 bits scaling down or turned)
            fdx, fdy = int(i11 * 65536), int(i12 * 65536)
            if fdy == 0:
                bits = 8 if (abs(fdx) <= 2 * 65536 or abs(i22) < 0.125) else 4
            else:
                bits = 8 if (abs(i11) < 0.125 or abs(i22) < 0.125) else 4
            ix, iy, iw, ih = ie if ie is not None else (0, 0, 0, 0)
            rows.append(c + (i11, i12, i21, i22, i11 * rx + i21 * ry, i12 * rx + i22 * ry, c0[0], c0[1],
                             sx, sy, w, h, ix, iy, iw, ih,
                             step[1] if isinstance(step, tuple) else _GREY_ALPHA[step],
                             colour_alpha, row, bits,
                             taper[0], taper[1], taper[2] if len(taper) > 2 else 0.0, 0.0))
        return np.array(rows, np.float32).reshape(-1, STRIDE)

    def _resolve(self, records):
        try:
            return self._instances(records)
        except MemoryError:
            # (only between draws: the records keep keys, not atlas places)
            self.kit.reset_atlas()
            return self._instances(records)

    def _flush(self):
        """The waiting draws onto the buffers; their layer QRect, or None."""
        records = self._records
        if not records:
            return None
        self._records = []
        data = self._resolve(records)
        if not len(data):
            return None
        k = self.kit
        k.draw(data, k.buffers, (k.buffers[0].width(), k.buffers[0].height()), (0, 0))
        box = self._records_box(records)
        if box is None:
            return None
        box = box.intersected(QRect(0, 0, self.layer.width, self.layer.height))
        if box.isEmpty():
            return None
        self._bounds = box if self._bounds is None else self._bounds.united(box)
        self._dirty = box if self._dirty is None else self._dirty.united(box)
        return box

    def _draw_tail_copy(self):
        """The buffers inside the tail's box copied, the waiting piece and the
        tail drawn on the copy (never into the buffers). Its layer QRect, or
        None."""
        records = self._tail_records()
        if not records:
            return None
        box = self._records_box(records)
        if box is None:
            return None
        box = box.intersected(QRect(0, 0, self.layer.width, self.layer.height))
        if box.isEmpty():
            return None
        k = self.kit
        data = self._resolve(records)
        tm, tc = k.temp_buffers(box.width(), box.height())
        k.copy(k.buffers[0], box, tm)
        k.copy(k.buffers[1], box, tc)
        k.draw(data, (tm, tc), (tm.width(), tm.height()), (box.x(), box.y()))
        self._bounds = box if self._bounds is None else self._bounds.united(box)
        return box


# -- 🖌 bristles on the card ----------------------------------------------------

BRISTLE_PH = 32         # a bristle's cross-section, texels across
FINE_COLOURS = 16       # 🖌 fine streaks: the jitter's colours they are picked from
FINE_VARIANTS = 16      # ... how many different runs of them the hairs share
FINE_PX = 1.0           # ... a streak's width, device px (as near as the profile's texels allow)


def _bristle_profile(soft):
    """A hair's cross-section (BRISTLE_PH x 1): solid in the core, a faint
    halo out to the edge for a soft hair - as BristleStroke's CPU drawing
    lays a core line over a 35 % halo 1 + 2 soft as wide."""
    core = 1.0 / (1.0 + 2.0 * soft)
    t = np.abs((np.arange(BRISTLE_PH) + 0.5) / BRISTLE_PH - 0.5) * 2.0     # 0 middle .. 1 edge
    edge = 1.5 / BRISTLE_PH                                               # (about a texel of softness)
    inner = np.clip((core - t) / edge + 0.5, 0.0, 1.0)
    outer = np.clip((1.0 - t) / edge + 0.5, 0.0, 1.0) * (0.35 if soft > 0 else 0.0)
    a = np.maximum(inner, outer)
    return (a * 255.0 + 0.5).astype(np.uint8).reshape(BRISTLE_PH, 1)


class GpuBristleStroke(GpuFlatStroke):
    """🖌 The Hair brush's bristles laid on the card: every hair's line a
    one-texel strip (its cross-section) stretched along it - one instance a
    segment, all of a pen event in one draw, as HeavyPaint lays its
    bristles in WebGL. The bristles themselves (where each hair goes, how
    wide, how strong, its colour) are brushes.BristleStroke.segments, the
    same as on the CPU; only the drawing is here. Coverage under GL_MAX,
    colour laid over itself in the order laid - as FlatStroke / its CPU
    drawing. preview / bounds / read_overlay / commit / cancel: as
    GpuFlatStroke (no tail: a bristle has no tip to show)."""

    def __init__(self, layer, model):
        super().__init__(layer)
        self.model = model          # brushes.BristleStroke(rect, buffers=False)
        self.wet = None             # 🖌 Wet on the card: the WetCarry this stroke's hairs carry paint by

    def _tail_records(self):
        return []

    def wet_start(self, texture, under, under_size, wetness, push=None):
        """🖌 Wet, on the card (*texture*: the brush's): the hairs pick up paint from *under* (a texture
        id of what is under the stroke in the stroke's px, GL's way up - None:
        nothing there), *wetness* how wet it is (WetCarry.start), *push*() the
        paint the stroke pushes (or None). The model then gives only where the
        hairs are; what each carries is worked out here (no colour read back)."""
        self.gpu.current()
        k = self.kit
        carry = k.__dict__.get('wet_carry')
        if carry is None:
            carry = k.wet_carry = WetCarry(k)
        hairs = self.model._hairs
        if hairs is None:
            self.model._hairs = hairs = self.model._make(getattr(texture, 'hair_params', None) or {})
        carry.start(hairs, under, under_size, wetness, push)
        self.wet = carry
        self.model.gpu_wet = True

    def wet_kept(self):
        """The colours the hairs carried, stamp by stamp, kept on the card for
        the stroke (WetCarry.keep) - None: not wet on the card."""
        if self.wet is None:
            return None
        self.gpu.current()
        return self.wet.keep()

    def add(self, texture, stamps, view=None):
        from PySide6.QtGui import QTransform
        self.gpu.current()
        view = view if view is not None else QTransform()
        self.dry_from(texture, stamps, view)
        segs = self.model.segments(texture, stamps, view)
        self.model.last_segments = segs
        rows = self.model.__dict__.pop('wet_rows', None)
        carry = None
        if self.wet is not None and rows is not None:
            idx = self.wet.run(rows, view)
            if idx is not None and len(idx) == len(segs):
                carry = idx
        return self.add_segments(segs, carry)

    def dry_from(self, texture, stamps, view):
        """🛢 Oil's Dry for this stroke: how dry (the tip's .oil['d']), the
        stroke's own opacity (its strongest stamp - a hair's coverage is read
        against it: how much paint it still has), and the view undone, so the
        canvas's tooth is fixed to the picture (the same at any zoom, and under
        every stroke). Broken up where the stroke is composed, on the card."""
        from PySide6.QtGui import QTransform
        d = float((getattr(texture, 'oil', None) or {}).get('d', 0)) / 100.0
        if d <= 0.0 or not stamps:
            return
        r = self.model.rect
        inv, ok = (QTransform(view) * QTransform.fromTranslate(-r.x(), -r.y())).inverted()
        if not ok:
            return
        was = self._dry_set['ref'] if self._dry_set else 0.0
        ref = max(was, 1.0 / 255.0, max(float(s[4]) for s in stamps))
        if was and ref > was + 0.01 and self._bounds is not None:
            self._dirty = QRect(self._bounds)       # (read against another strength: all of it again)
        if self._dry_set:
            shift = self._dry_set['shift']
        else:
            x0, y0 = float(stamps[0][0]), float(stamps[0][1])
            shift = (math.fmod(abs(math.sin(x0 * 12.9898 + y0 * 78.233) * 43758.5453), 1.0) * 256.0,
                     math.fmod(abs(math.sin(x0 * 39.3468 + y0 * 11.135) * 24634.6345), 1.0) * 256.0)
        self._dry_set = {'dry': min(1.0, d), 'ref': min(1.0, ref), 'shift': shift,
                         'ix': (inv.m11(), inv.m21(), inv.dx()), 'iy': (inv.m12(), inv.m22(), inv.dy())}

    def add_segments(self, segs, carry=None):
        """*segs* (as BristleStroke.segments gives them) laid: the box touched.
        *carry*: (len(segs), hairs) - each hair's colour in WetCarry's record."""
        self.gpu.current()
        if not segs:
            return None
        # Each strip end to end with the next, overlapping by a hair (3/4 px),
        # coverage and colour alike. Reaching half its width past its ends,
        # the overlap showed at every joint: a carried colour (Wet) laid twice
        # there, hairs of different colours on one track (particles - the
        # bundle's hairs trail each other) taking turns, a dashed ladder along
        # the strands; with the colour drawn shorter than the coverage, the
        # bare coverage composed dark. (The wedge a strip leaves outside a
        # curve is a fraction of a pixel: the brush turns a few degrees a step.)
        try:
            data, box = self._bristle_instances(segs, reach=False, carry=carry)
        except MemoryError:
            self.kit.reset_atlas()          # (between draws: rebuilt from the keys)
            data, box = self._bristle_instances(segs, reach=False, carry=carry)
        if data is None:
            return None
        k = self.kit
        k.carried = self.wet.record.texture() if carry is not None else None
        try:
            k.draw(data, k.buffers, (k.buffers[0].width(), k.buffers[0].height()), (0, 0))
        finally:
            k.carried = None
        box = box.intersected(QRect(0, 0, self.layer.width, self.layer.height))
        if box.isEmpty():
            return None
        self._bounds = box if self._bounds is None else self._bounds.united(box)
        self._dirty = box if self._dirty is None else self._dirty.united(box)
        return box

    def _bristle_instances(self, segs, reach=True, carry=None):
        """The segments as instance rows (see _FLAT_VERT), built in numpy.
        *reach*: each strip half its width past both ends (False: end to end).
        *carry*: each hair's colour as its place in WetCarry's record instead."""
        k = self.kit
        soft = float(self.model._hairs['soft'])
        q = round(soft * 20) / 20
        sx, sy, _w, ph = k.entry(('bristle-profile', q), lambda: _bristle_profile(q))
        p0 = np.concatenate([s[0] for s in segs])
        p1 = np.concatenate([s[1] for s in segs])
        width = np.concatenate([s[2] for s in segs])
        alpha = np.concatenate([s[3] for s in segs])
        colours = np.concatenate([s[4] for s in segs])
        hair = np.concatenate([np.arange(len(s[3])) for s in segs])     # (which hair of the brush each is)
        cidx = np.concatenate([np.asarray(c, np.int64) for c in carry]) if carry is not None else None
        keep = alpha > 0.01
        if not keep.any():
            return None, None
        p0, p1, width, alpha, colours = p0[keep], p1[keep], width[keep], alpha[keep], colours[keep]
        hair = hair[keep]
        if cidx is not None:
            cidx = cidx[keep]
        # the strip: the segment, reaching half its width past both ends (the
        # next one overlaps it: one line), as wide as the hair with its halo
        full = width * (1.0 + 2.0 * soft) if soft > 0 else width
        d = p1 - p0
        ln = np.hypot(d[:, 0], d[:, 1])
        tiny = ln < 1e-6
        ln[tiny] = 1.0
        ux, uy = d[:, 0] / ln, d[:, 1] / ln
        ux[tiny], uy[tiny] = 1.0, 0.0
        # (end to end the joints left hairline gaps without colour under the
        # coverage - dark dots along the hair: a hair's breadth over instead)
        half = width * 0.5 if reach else np.minimum(width * 0.5, 0.75)
        bx, by = p0[:, 0] - ux * half, p0[:, 1] - uy * half
        fx, fy = p1[:, 0] + ux * half, p1[:, 1] + uy * half
        ax, ay = -uy, ux                                        # across
        m0, m1 = fx - bx, fy - by
        m2, m3 = ax * full / ph, ay * full / ph
        m4, m5 = bx - ax * full / 2, by - ay * full / 2
        det = m0 * m3 - m1 * m2
        ok = np.abs(det) > 1e-12
        if not ok.all():
            m0, m1, m2, m3, m4, m5, det = (a[ok] for a in (m0, m1, m2, m3, m4, m5, det))
            alpha, colours, hair, full = alpha[ok], colours[ok], hair[ok], full[ok]
            if cidx is not None:
                cidx = cidx[ok]
            if not len(alpha):
                return None, None
        n = len(alpha)
        rows = np.empty((n, STRIDE), np.float32)
        rows[:, 0], rows[:, 1] = m4, m5
        rows[:, 2], rows[:, 3] = m0 + m4, m1 + m5
        rows[:, 4], rows[:, 5] = m2 * ph + m4, m3 * ph + m5
        rows[:, 6], rows[:, 7] = m0 + m2 * ph + m4, m1 + m3 * ph + m5
        rows[:, 8], rows[:, 9] = m3 / det, -m1 / det            # device -> image
        rows[:, 10], rows[:, 11] = -m2 / det, m0 / det
        rows[:, 12], rows[:, 13] = 0.0, 0.0                     # image (0, 0) at the corner ...
        rows[:, 14], rows[:, 15] = m4, m5                       # ... here
        rows[:, 16], rows[:, 17], rows[:, 18], rows[:, 19] = sx, sy, 1, ph
        # each colour: its palette slot; the column through a 1 x 1 index map
        # (the distinct colours looked up once, each segment's row by index)
        # (a wet brush: nearly every hair a colour of its own, so a colour's
        # place is kept with the slots - one lookup, not slot() and entry())
        if cidx is not None:
            # 🖌 Wet on the card: the colour is the hair's in WetCarry's record (the
            # palette row below 0 says so: -(place + 2), see own() in _FLAT_FRAG)
            ix, iy, _, _ = k.entry(('const', 0), lambda: np.zeros((1, 1), np.uint8))
            info = np.empty((n, 4), np.float32)
            info[:, 0] = -(cidx + 2).astype(np.float32)
            info[:, 1], info[:, 2], info[:, 3] = ix, iy, 0.0
        else:
            uniq, inv = np.unique(colours, return_inverse=True)
            known = k.__dict__.setdefault('_slot_info', {})        # (cleared by reset_atlas)
            found = [known.get(c) for c in uniq.tolist()]
            for j, c in enumerate(uniq.tolist()):
                if found[j] is None:
                    row, col = k.slot(c)
                    ix, iy, _, _ = k.entry(('const', col), lambda col=col: np.full((1, 1), col, np.uint8))
                    found[j] = known[c] = (row, ix, iy, col)
            info = np.array(found, np.float32)[inv.reshape(-1)]
        rows[:, 20], rows[:, 21] = info[:, 1], info[:, 2]
        rows[:, 22], rows[:, 23] = 1, 1
        rows[:, 28], rows[:, 29], rows[:, 30], rows[:, 31] = 1.0, 1.0, 0.0, 0.0
        # 🖌 Colour jitter "every speck": fine streaks inside every hair - across
        # it, a pixel or so each, the jitter's colours (an index map ph x 1 in
        # place of the one colour's; the shader adds their difference from their
        # mean to the hair's own colour, so a hair carrying wet paint keeps it).
        # The same hair the same streaks all along the stroke.
        fine = getattr(self.model, '_fine_set', None)
        if fine and len(set(fine)) > 1:
            count = min(len(fine), FINE_COLOURS)
            c = np.array(fine[:count], np.int64)
            mean = (int(((c >> 16) & 255).mean() + 0.5) << 16 | int(((c >> 8) & 255).mean() + 0.5) << 8
                    | int((c & 255).mean() + 0.5))
            frow = k.row(tuple(int(v) for v in fine[:count]) + (mean,) * (PALETTE_W - count))
            # texels of the profile a streak: a device px of the hair's width, a power of two
            run = np.clip(ph / np.maximum(full * FINE_PX, 1e-3), 1.0, float(ph))
            run = np.exp2(np.rint(np.log2(run))).astype(np.int64)
            # (hairs on the same track share their streaks: each its own, two that
            # overlap took turns on top stamp by stamp - rungs along the strand)
            place = getattr(self.model, '_fine_variant', None)
            if place is not None and len(place) > int(hair.max()):
                which = np.asarray(place)[hair.astype(np.int64)] % FINE_VARIANTS
            else:
                which = hair % FINE_VARIANTS
            code = which * 64 + run
            for value in np.unique(code).tolist():
                v, r = divmod(int(value), 64)

                def make(v=v, r=r, count=count):
                    picks = np.random.default_rng(7001 + 131 * v + r).integers(0, count, -(-ph // r))
                    return np.repeat(picks, r)[:ph].astype(np.uint8).reshape(ph, 1)
                ix, iy, _, _ = k.entry(('fine', v, r, count, ph), make)
                at = code == value
                rows[at, 20], rows[at, 21] = ix, iy
            rows[:, 22], rows[:, 23] = 1, ph
            rows[:, 31] = info[:, 3] + 64.0 * (frow + 1)
        rows[:, 24] = np.clip(np.rint(alpha * 255.0), 1, 255)   # coverage
        # the colour laid whole - or, carried (Wet), partly over what the hair
        # laid before it (brushes.BristleStroke.CARRY_MIX)
        rows[:, 25] = round(255 * self.model.CARRY_MIX) if (self.model.carries or cidx is not None) else 255
        rows[:, 26] = info[:, 0]
        rows[:, 27] = 8                                         # bilinear weight bits
        xs = np.concatenate([rows[:, 0], rows[:, 2], rows[:, 4], rows[:, 6]])
        ys = np.concatenate([rows[:, 1], rows[:, 3], rows[:, 5], rows[:, 7]])
        x0, y0 = math.floor(float(xs.min())) - 1, math.floor(float(ys.min())) - 1
        box = QRect(x0, y0, math.ceil(float(xs.max())) + 2 - x0, math.ceil(float(ys.max())) + 2 - y0)
        return rows, box


# -- 🖌 Wet: the paint the hairs pick up, on the card ----------------------------
#
# A wet hair brush's every hair carries a colour that changes as it goes: it
# takes up the paint under it (by how wet the hair is, how far it moved, how
# wet that paint still is) and is topped up with the brush's own. That was
# worked out on the CPU from a copy of the canvas read back at every pen-down
# (and a drying mask warped over it, and the hairs' pixels looked up in numpy).
# Here: the canvas stays on the card (GpuView.grab_items as_texture), and one
# pass a pen event works out every hair's colour for every stamp of it into a
# float record - 512 texels a row, a row a stamp - that the bristles' strips
# are coloured from (own() in _FLAT_FRAG). The record is read back only when
# memory wants the stroke's colours (keep / read).
#
# The paint picked up is the canvas under the stroke at its pen-down, with the
# paint this stroke has pushed (GpuView.plough_colour_texture) over it - and it
# is taken up unevenly: hairs side by side in lanes, each catching and letting
# go along the way, so the colours it drags marble instead of blending flat.

_CARRY_FRAG = """
#version 330 core
uniform sampler2D posTex;       // RGBA32F hairs x rows: picture x, y, step / size, travel / size
uniform sampler2D freshTex;     // RGBA8 hairs x rows: the brush's own colour for that hair
uniform sampler2D hairTex;      // RGBA32F hairs x 1: how wet the hair is, its lane, its own seed
uniform sampler2D carryTex;     // RGBA32F 512 x 1: what each carries so far (a 0: nothing yet)
uniform sampler2D underTex;     // the canvas under the stroke, its px, GL's way up
uniform int hasUnder;
uniform ivec2 underSize;
uniform vec3 vx;                // picture -> the stroke's px
uniform vec3 vy;
uniform sampler2D clockTex;     // 💧 drying: when the paint was laid (R32F, the clocks' coarse grid)
uniform int wetMode;            // 0 all wet, 1 by the clocks, 2 all dry
uniform float clockScale;       // picture px -> clock px
uniform ivec2 clockSize;
uniform float dryT;             // seconds paint takes to dry
uniform float now;              // the clocks' time now
uniform float dryFloor;         // all laid up to this is dry (below 0: none)
uniform sampler2D pushTex;      // ⛰ paint pushed by this stroke (colour x amount, amount)
uniform int hasPush;
uniform vec3 hx;                // picture -> the push field's px
uniform vec3 hy;
uniform vec2 pushSize;
uniform int row0;
out vec4 frag;
""" + r"""
vec4 pushedPaint(vec4 pc) { float P = max(pc.a, 0.0); if (P < 0.0005) return vec4(0.0);
    float cov = smoothstep(0.004, 0.06, P); return vec4(clamp(pc.rgb / P, 0.0, 1.0) * cov, cov); }

float h1(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
float vn(float t, float s) { float i = floor(t); float u = t - i; u = u * u * (3.0 - 2.0 * u);
                             return mix(h1(vec2(i, s)), h1(vec2(i + 1.0, s)), u); }

float wetAt(ivec2 c) {
    if (c.x < 0 || c.y < 0 || c.x >= clockSize.x || c.y >= clockSize.y)
        return dryFloor >= 0.0 ? 0.0 : 1.0;
    float t = texelFetch(clockTex, c, 0).r;
    if (t <= 0.0)
        return dryFloor >= 0.0 ? 0.0 : 1.0;         // (untracked)
    if (dryFloor >= 0.0 && t <= dryFloor)
        return 0.0;
    return clamp((dryT - (now - t)) / (0.5 * dryT), 0.0, 1.0);
}

float wetness(vec2 p) {
    if (wetMode == 0)
        return 1.0;
    if (wetMode == 2)
        return 0.0;
    vec2 g = p * clockScale - 0.5;                  // (texel centres: as cv2.warpAffine read them)
    vec2 f = floor(g);
    vec2 w = g - f;
    ivec2 c = ivec2(f);
    return mix(mix(wetAt(c), wetAt(c + ivec2(1, 0)), w.x),
               mix(wetAt(c + ivec2(0, 1)), wetAt(c + ivec2(1, 1)), w.x), w.y);
}

void main() {
    int j = int(gl_FragCoord.x);
    int r = int(gl_FragCoord.y) - row0;
    vec4 c0 = texelFetch(carryTex, ivec2(j, 0), 0);
    vec3 carry = c0.a > 0.5 ? c0.rgb : texelFetch(freshTex, ivec2(j, 0), 0).rgb;
    vec4 hp = texelFetch(hairTex, ivec2(j, 0), 0);
    for (int i = 0; i <= r; i++) {
        vec4 p = texelFetch(posTex, ivec2(j, i), 0);
        if (p.z <= 0.0)
            continue;                               // (not moved: nothing taken, nothing topped up)
        vec3 fresh = texelFetch(freshTex, ivec2(j, i), 0).rgb;
        vec3 q = vec3(p.xy, 1.0);
        vec4 u = vec4(0.0);
        if (hasUnder == 1) {
            ivec2 t = clamp(ivec2(floor(vec2(dot(vx, q), dot(vy, q)) + 0.5)), ivec2(0), underSize - 1);
            u = texelFetch(underTex, ivec2(t.x, underSize.y - 1 - t.y), 0) * wetness(p.xy);
        }
        if (hasPush == 1)                           // (pushed this stroke: on top, and wet)
        {
            vec4 pp = pushedPaint(texture(pushTex, vec2(dot(hx, q), dot(hy, q)) / pushSize));
            u = pp + u * (1.0 - pp.a);
        }
        vec3 under = u.a > 0.002 ? clamp(u.rgb / u.a, 0.0, 1.0) : vec3(0.0);
        // how readily it takes up just here: lanes of hairs, each catching and letting go
        float lane = 0.6 * vn(p.w * 0.9, hp.y * 7.31) + 0.4 * vn(p.w * 3.3, hp.z * 3.17 + 11.0);
        float marble = 0.25 + 1.5 * lane;
        float take = (1.0 - exp(-hp.x * marble * p.z / 0.5)) * u.a;
        float reload = (1.0 - hp.x) * (1.0 - exp(-p.z / 0.8));
        carry += (under - carry) * take;
        carry += (fresh - carry) * reload;
    }
    frag = vec4(carry, 1.0);
}
"""

GL_RGBA32F = 0x8814
GL_R32F = 0x822E


class WetCarry:
    """🖌 The colours a wet hair brush's hairs carry, worked out on the card
    (see above). One a kit; start() for each stroke, run() each pen event,
    keep() at its pen-up, read() when memory wants them."""

    W = 512         # texels a record row (hairs a brush has, at most 400)

    def __init__(self, kit):
        self.kit = kit
        gpu = kit.gpu
        gpu.current()
        self.gpu = gpu
        self.program = gpu._program(_COMPOSE_VERT, _CARRY_FRAG)
        p = self.program
        self.u = {n: p.uniformLocation(n) for n in (
            'posTex', 'freshTex', 'hairTex', 'carryTex', 'underTex', 'hasUnder', 'underSize', 'vx', 'vy',
            'clockTex', 'wetMode', 'clockScale', 'clockSize', 'dryT', 'now', 'dryFloor',
            'pushTex', 'hasPush', 'hx', 'hy', 'pushSize', 'row0', 'box', 'target', 'origin')}
        self.record = None              # RGBA32F W x height: a row a stamp laid
        self.carry = self._tex(QOpenGLTexture.RGBA32F, self.W, 1)
        self.hair = self._tex(QOpenGLTexture.RGBA32F, self.W, 1)
        self.pos = self.fresh = None    # (grown to the rows of a pen event)
        self.clock = None               # (the drying clocks, kept while they do not change)
        self.clock_key = None
        self.rows = 0

    @staticmethod
    def _tex(fmt, w, h):
        t = QOpenGLTexture(QOpenGLTexture.Target2D)
        t.setFormat(fmt)
        t.setSize(w, h)
        t.setMipLevels(1)
        if fmt == QOpenGLTexture.RGBA8_UNorm:
            t.allocateStorage(QOpenGLTexture.RGBA, QOpenGLTexture.UInt8)
        elif fmt == QOpenGLTexture.R32F:
            t.allocateStorage(QOpenGLTexture.Red, QOpenGLTexture.Float32)
        else:
            t.allocateStorage(QOpenGLTexture.RGBA, QOpenGLTexture.Float32)
        t.setMinMagFilters(QOpenGLTexture.Nearest, QOpenGLTexture.Nearest)
        t.setWrapMode(QOpenGLTexture.ClampToEdge)
        return t

    def _upload(self, tex, w, h, data, fmt=GL_RGBA, kind=GL_FLOAT):
        f = self.gpu.f
        f.glBindTexture(GL_TEXTURE_2D, tex.textureId())
        f.glPixelStorei(GL_UNPACK_ALIGNMENT, 1)
        f.glTexSubImage2D(GL_TEXTURE_2D, 0, 0, 0, w, h, fmt, kind, data)
        f.glPixelStorei(GL_UNPACK_ALIGNMENT, 4)
        f.glBindTexture(GL_TEXTURE_2D, 0)

    def start(self, hairs, under, under_size, wetness, push=None):
        """A stroke starts: *hairs* (BristleStroke._make's), *under* the texture
        id of what is under it (GL's way up, *under_size* its px; None: bare),
        *wetness* None (all wet), 'dry', or {'clock': (h, w) float32 when each
        place was laid, 'key', 'scale': picture px -> clock px, 'T', 'now',
        'floor'} (see main_window._wet_grid), *push*() -> (texture id, (w, h),
        QTransform picture -> its px) or None: the paint this stroke pushes."""
        n = len(hairs['u'])
        if n > self.W:
            raise ValueError("too many hairs to carry on the card")
        self.n = n
        self.under = int(under) if under else None
        self.under_size = (int(under_size[0]), int(under_size[1]))
        self.push = push
        self.wetness = wetness
        self.clock_on_card = None
        if isinstance(wetness, dict) and wetness.get('tex') is not None:
            # 💧 the clocks kept on the card (gpu_clocks): their texture, as it is
            self.clock_on_card = wetness['tex']
        elif isinstance(wetness, dict):
            clock = np.ascontiguousarray(wetness['clock'], np.float32)
            key = (wetness.get('key'), clock.shape)
            if self.clock is None or self.clock_key != key or wetness.get('key') is None:
                h, w = clock.shape
                if self.clock is None or (self.clock.width(), self.clock.height()) != (w, h):
                    self.clock = self._tex(QOpenGLTexture.R32F, w, h)
                self._upload(self.clock, w, h, clock.tobytes(), GL_RED)
                self.clock_key = key
        hp = np.zeros((self.W, 4), np.float32)
        u = np.asarray(hairs['u'], np.float64)
        hp[:n, 0] = np.asarray(hairs['wet'], np.float64)
        hp[:n, 1] = np.floor((u + 0.5) * 7.0)               # (lanes of hairs side by side)
        hp[:n, 2] = (np.arange(n) * 0.6180339887) % 1.0 * 97.0
        self._upload(self.hair, self.W, 1, hp.tobytes())
        self._upload(self.carry, self.W, 1, np.zeros((self.W, 4), np.float32).tobytes())
        self.rows = 0
        self.travel = 0.0
        self.map = []           # per stamp: its record row (-1: the start colours)
        self.start_colours = None

    def _clock_tex(self):
        """The drying clocks this stroke reads: the card's own (gpu_clocks), or the copy sent up."""
        on_card = getattr(self, 'clock_on_card', None)
        return on_card if on_card is not None else self.clock

    def _grow(self, rows):
        k = self.kit
        if self.record is not None and self.record.height() >= rows:
            return
        h = 1024
        while h < rows:
            h *= 2
        old = self.record
        self.record = k._fbo(self.W, h, GL_RGBA32F)
        if old is not None and self.rows:
            f = self.gpu.f
            f.glBindFramebuffer(GL_READ_FRAMEBUFFER, old.handle())
            f.glBindFramebuffer(GL_DRAW_FRAMEBUFFER, self.record.handle())
            f.glBlitFramebuffer(0, 0, self.W, self.rows, 0, 0, self.W, self.rows, GL_COLOR_BUFFER_BIT, GL_NEAREST)
            f.glBindFramebuffer(GL_READ_FRAMEBUFFER, 0)
            f.glBindFramebuffer(GL_DRAW_FRAMEBUFFER, 0)

    def run(self, rows, view):
        """A pen event's laid stamps (BristleStroke.wet_rows): every hair's
        colour for each worked out into the record. (m, hairs) int64: each
        one's place there, or None (none laid)."""
        keys = rows['keys']
        new = rows['new']
        if self.start_colours is None:
            self.start_colours = tuple(int(c) for c in rows['start'])
        m = 0 if new is None else int(new.shape[0])
        r = self.rows
        for kind in keys:
            if kind == 'lay':
                self.map.append(r)
                r += 1
            else:
                self.map.append(self.map[-1] if (kind == 'skip' and self.map) else -1)
        if not m:
            return None
        n = self.n
        g0 = self.rows
        self._grow(g0 + m)
        side = 1 << max(0, int(math.ceil(math.log2(max(1, m)))))
        if self.pos is None or self.pos.height() < side:
            self.pos = self._tex(QOpenGLTexture.RGBA32F, self.W, side)
            self.fresh = self._tex(QOpenGLTexture.RGBA8_UNorm, self.W, side)
        step = np.asarray(rows['step'], np.float64)
        size = np.maximum(np.asarray(rows['size'], np.float64), 1e-6)
        rel = step / size
        trav = self.travel + np.cumsum(rel)
        self.travel = float(trav[-1])
        pos = np.zeros((m, self.W, 4), np.float32)
        pos[:, :n, 0], pos[:, :n, 1] = new.real, new.imag
        pos[:, :n, 2] = rel[:, None]
        pos[:, :n, 3] = trav[:, None]
        c = np.asarray(rows['fresh'], np.int64)
        fresh = np.zeros((m, self.W, 4), np.uint8)
        fresh[:, :n, 0], fresh[:, :n, 1], fresh[:, :n, 2] = (c >> 16) & 255, (c >> 8) & 255, c & 255
        fresh[:, :n, 3] = 255
        self._upload(self.pos, self.W, m, pos.tobytes())
        self._upload(self.fresh, self.W, m, fresh.tobytes(), GL_RGBA, GL_UNSIGNED_BYTE)

        f = self.gpu.f
        k = self.kit
        p = self.program
        u = self.u
        self.record.bind()
        f.glViewport(0, 0, self.W, self.record.height())
        f.glDisable(GL_DEPTH_TEST)
        f.glDisable(GL_SCISSOR_TEST)
        f.glDisable(GL_BLEND)
        p.bind()
        k.empty_vao.bind()
        units = [('posTex', self.pos.textureId()), ('freshTex', self.fresh.textureId()),
                 ('hairTex', self.hair.textureId()), ('carryTex', self.carry.textureId()),
                 ('underTex', self.under or self.carry.textureId()),
                 ('clockTex', self._clock_tex().textureId() if self._clock_tex() is not None
                  else self.carry.textureId())]
        pushed = self.push() if self.push is not None else None
        units.append(('pushTex', int(pushed[0]) if pushed else self.carry.textureId()))
        for unit, (name, tex) in enumerate(units):
            f.glActiveTexture(0x84C0 + unit)
            f.glBindTexture(GL_TEXTURE_2D, int(tex))
            p.setUniformValue1i(u[name], unit)
        f.glActiveTexture(0x84C0)
        f.glUniform1i(u['hasUnder'], 1 if self.under else 0)
        f.glUniform2i(u['underSize'], *self.under_size)
        p.setUniformValue(u['vx'], float(view.m11()), float(view.m21()), float(view.dx()))
        p.setUniformValue(u['vy'], float(view.m12()), float(view.m22()), float(view.dy()))
        wet = self.wetness
        if isinstance(wet, dict):
            f.glUniform1i(u['wetMode'], 1)
            p.setUniformValue1f(u['clockScale'], float(wet['scale']))
            f.glUniform2i(u['clockSize'], self._clock_tex().width(), self._clock_tex().height())
            p.setUniformValue1f(u['dryT'], float(wet['T']))
            p.setUniformValue1f(u['now'], float(wet['now']))
            p.setUniformValue1f(u['dryFloor'], -1.0 if wet.get('floor') is None else float(wet['floor']))
        else:
            f.glUniform1i(u['wetMode'], 2 if wet == 'dry' else 0)
        if pushed:
            t = pushed[2]
            f.glUniform1i(u['hasPush'], 1)
            p.setUniformValue(u['hx'], float(t.m11()), float(t.m21()), float(t.dx()))
            p.setUniformValue(u['hy'], float(t.m12()), float(t.m22()), float(t.dy()))
            p.setUniformValue(u['pushSize'], float(pushed[1][0]), float(pushed[1][1]))
        else:
            f.glUniform1i(u['hasPush'], 0)
        f.glUniform1i(u['row0'], g0)
        p.setUniformValue(u['box'], 0.0, float(g0), float(n), float(m))
        p.setUniformValue(u['target'], float(self.W), float(self.record.height()))
        p.setUniformValue(u['origin'], 0.0, 0.0)
        f.glDrawArrays(GL_TRIANGLE_STRIP, 0, 4)
        # what each carries now: the last row, for the next pen event
        f.glBindTexture(GL_TEXTURE_2D, self.carry.textureId())
        f.glCopyTexSubImage2D(GL_TEXTURE_2D, 0, 0, 0, 0, g0 + m - 1, n, 1)
        for unit in range(len(units)):
            f.glActiveTexture(0x84C0 + unit)
            f.glBindTexture(GL_TEXTURE_2D, 0)
        f.glActiveTexture(0x84C0)
        f.glEnable(GL_BLEND)
        k.empty_vao.release()
        self.record.release()
        self.rows = g0 + m
        return (g0 + np.arange(m, dtype=np.int64))[:, None] * self.W + np.arange(n, dtype=np.int64)[None, :]

    def keep(self):
        """The stroke's record, kept on the card at its pen-up (the next
        stroke writes over this one's): {'fbo' (hairs x rows), 'map' (per
        stamp its row, -1: the start colours), 'start', 'n'} - or None."""
        if not self.rows or self.record is None:
            return None
        n, rows = self.n, self.rows
        fbo = self.kit._fbo(n, rows, GL_RGBA32F)
        f = self.gpu.f
        f.glBindFramebuffer(GL_READ_FRAMEBUFFER, self.record.handle())
        f.glBindFramebuffer(GL_DRAW_FRAMEBUFFER, fbo.handle())
        f.glBlitFramebuffer(0, 0, n, rows, 0, 0, n, rows, GL_COLOR_BUFFER_BIT, GL_NEAREST)
        f.glBindFramebuffer(GL_READ_FRAMEBUFFER, 0)
        f.glBindFramebuffer(GL_DRAW_FRAMEBUFFER, 0)
        f.glFlush()
        return {'fbo': fbo, 'map': list(self.map), 'start': self.start_colours, 'n': n}


def read_carried(kept, gpu=None):
    """WetCarry.keep's record read back: (rows, hairs) 0xRRGGBB int64."""
    gpu = gpu or _gp.shared()
    gpu.current()
    f = gpu.f
    fbo = kept['fbo']
    w, h = fbo.width(), fbo.height()
    out = np.empty((h, w, 4), np.float32)
    fbo.bind()
    f.glPixelStorei(GL_PACK_ALIGNMENT, 4)
    f.glReadPixels(0, 0, w, h, GL_RGBA, GL_FLOAT, out)
    fbo.release()
    c = np.clip(np.rint(out[..., :3] * 255.0), 0, 255).astype(np.int64)
    return (c[..., 0] << 16) | (c[..., 1] << 8) | c[..., 2]


# -- build-up and spray on the card -------------------------------------------
#
# A tip not dragged flat builds up: every stamp laid over the ones before it,
# each at its own opacity (brushes.paint_stamps). Here: one instance a stamp,
# the colour pass alone (the tip's mask x its colour, SourceOver) into a
# buffer of 16-bit floats - laid on 8 bits, faint stamps were rounded and a
# soft build-up came out in bands (as paint_stamps says of its own buffer) -
# and that copied into the overlay the canvas shows.


class GpuBuildStroke(GpuFlatStroke):
    """A build-up stroke (brushes.paint_stamps, not flat) laid on the card.
    add / preview / bounds / read_overlay / cancel as GpuFlatStroke."""

    def __init__(self, layer):
        super().__init__(layer)
        k = self.kit
        b = k.__dict__.get('build')
        if b is None or b.width() < k.overlay.width() or b.height() < k.overlay.height():
            b = k.build = k._fbo(k.overlay.width(), k.overlay.height(), GL_RGBA16F)
            k.clear(b, None)
            k.build_bounds = None
        if k.__dict__.get('build_bounds') is not None:
            k.clear(b, k.build_bounds)
            k.build_bounds = None

    def _tail_records(self):
        return []

    def _lay_stamps(self, texture, stamps, view):
        v = _affine(view)
        scale = math.sqrt(abs(v[0] * v[3] - v[1] * v[2]))
        dims = self._dims(texture)
        sink = self._records
        for stamp in stamps:
            on_screen = stamp[2] * scale
            if on_screen < 0.4 or stamp[4] <= 0:
                continue
            level = texture.level(on_screen)
            lw, lh = dims[level]
            sink.append((_mul(_place(stamp[0], stamp[1], stamp[2], stamp[3], lw, lh, max(lw, lh)), v),
                         lw, lh, texture, ('tip', level), OPACITY_STEPS, 255, ('tip', stamp[5]), None,
                         (1.0, 1.0, min(1.0, float(stamp[4])))))

    def _laid(self, data, box):
        k = self.kit
        b = k.build
        k.draw(data, (b,), (b.width(), b.height()), (0, 0), passes=(1,))
        if box is None:
            return None
        box = box.intersected(QRect(0, 0, self.layer.width, self.layer.height))
        if box.isEmpty():
            return None
        self._bounds = box if self._bounds is None else self._bounds.united(box)
        self._dirty = box if self._dirty is None else self._dirty.united(box)
        return box

    def _flush(self):
        records = self._records
        if not records:
            return None
        self._records = []
        data = self._resolve(records)
        if not len(data):
            return None
        return self._laid(data, self._records_box(records))

    def preview(self):
        g = self.gpu
        g.current()
        self._flush()
        rect, self._dirty = self._dirty, None
        if rect is None:
            return None
        rect = rect.intersected(QRect(0, 0, self.layer.width, self.layer.height))
        if rect.isEmpty():
            return None
        k = self.kit
        f = g.f
        x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
        f.glBindFramebuffer(GL_READ_FRAMEBUFFER, k.build.handle())
        f.glBindFramebuffer(GL_DRAW_FRAMEBUFFER, k.overlay.handle())
        f.glDisable(GL_SCISSOR_TEST)
        f.glBlitFramebuffer(x, y, x + w, y + h, x, y, x + w, y + h, GL_COLOR_BUFFER_BIT, GL_NEAREST)
        f.glBindFramebuffer(GL_READ_FRAMEBUFFER, 0)
        f.glBindFramebuffer(GL_DRAW_FRAMEBUFFER, 0)
        if self.sync is not None:
            g.delete_sync(self.sync)
        self.sync = g.fence()
        f.glFlush()
        if self.sync is None:
            f.glFinish()
        return rect

    def commit(self):
        raise RuntimeError("a build-up stroke is read back (read_overlay), not laid on the card's layer")

    def _end(self, rect):
        b = rect if not rect.isEmpty() else None
        old = self.kit.__dict__.get('build_bounds')
        self.kit.build_bounds = b if old is None else (old if b is None else old.united(b))
        super()._end(rect)


SPRAY_DISCS = (1, 2, 4, 8, 16, 32, 64, 128, 256)     # a speck's dot: the mask next above its size


def _disc_mask(d):
    """A round dot *d* px across, antialiased, a pixel of room round it."""
    n = d + 2
    c = (n - 1) / 2.0
    yy, xx = np.mgrid[0:n, 0:n]
    a = np.clip(d / 2.0 + 0.5 - np.hypot(xx - c, yy - c), 0.0, 1.0)
    return (a * 255.0 + 0.5).astype(np.uint8)


class GpuSprayStroke(GpuBuildStroke):
    """The procedural spray (brushes._paint_spray) on the card: the same
    specks - each stamp seeds the same random numbers from its place and size
    - every speck one instance, a round dot. (On the CPU: 150 dots a stamp
    through QPainter, ~17 ms a pen event with a big brush.)"""

    def add(self, texture, stamps, view=None):
        import struct
        import zlib
        self.gpu.current()
        v = _affine(view)
        scale = math.sqrt(abs(v[0] * v[3] - v[1] * v[2])) or 1.0
        n = int(getattr(texture, 'specks', 150))
        rel = float(getattr(texture, 'speck', 0.02))
        W, H = self.layer.width, self.layer.height
        parts = []
        for stamp in stamps:
            x, y, size, angle, opacity, rgb = stamp[:6]
            if opacity <= 0:
                continue
            radius = size * 0.5 * scale
            cx = v[0] * x + v[2] * y + v[4]
            cy = v[1] * x + v[3] * y + v[5]
            if cx + radius < -4 or cy + radius < -4 or cx - radius > W + 4 or cy - radius > H + 4:
                continue
            rng = np.random.default_rng(zlib.crc32(struct.pack('<4d', x, y, size, angle)))
            r = np.minimum(0.98, np.abs(rng.normal(0.0, 0.45, n)))
            turn = rng.uniform(0.0, 2.0 * math.pi, n)
            d = rel * size * scale * rng.uniform(0.45, 1.0, n) * (1.0 - 0.35 * r)
            alpha = rng.uniform(0.55, 1.0, n) * opacity
            colours = np.array(list(rgb[1:]) if isinstance(rgb, tuple) else [rgb], np.int64)
            pick = rng.integers(0, len(colours), n)
            parts.append((cx + np.cos(turn) * r * radius, cy + np.sin(turn) * r * radius, d, alpha,
                          colours[pick]))
        if not parts:
            return None
        px, py, d, alpha, colour = (np.concatenate(c) for c in zip(*parts))
        keep = (px > -d) & (py > -d) & (px < W + d) & (py < H + d)
        px, py, d, alpha, colour = px[keep], py[keep], d[keep], alpha[keep], colour[keep]
        if not len(px):
            return None
        tiny = d < 1.0
        alpha[tiny] *= d[tiny] * d[tiny]        # a pixel with the speck's share of ink
        d = np.maximum(d, 1.0)
        # (the CPU's steps: sizes ~19 % apart, eight of opacity - the same dots)
        d = 2.0 ** (np.round(np.log2(d) * 4) / 4.0)
        alpha = np.clip(np.round(alpha * 8), 0, 8) / 8.0
        drawn = alpha > 0
        px, py, d, alpha, colour = (a[drawn] for a in (px, py, d, alpha, colour))
        if not len(px):
            return None
        try:
            rows = self._spray_rows(px, py, d, alpha, colour)
        except MemoryError:
            self.kit.reset_atlas()
            rows = self._spray_rows(px, py, d, alpha, colour)
        x0, y0 = math.floor(float((px - d).min())) - 2, math.floor(float((py - d).min())) - 2
        box = QRect(x0, y0, math.ceil(float((px + d).max())) + 3 - x0, math.ceil(float((py + d).max())) + 3 - y0)
        return self._laid(rows, box)

    def _spray_rows(self, px, py, d, alpha, colour):
        k = self.kit
        discs = np.array(SPRAY_DISCS, np.float64)
        level = np.minimum(np.searchsorted(discs, d - 1e-9), len(discs) - 1)
        places = np.array([k.entry(('disc', L), lambda L=L: _disc_mask(L))[:2] for L in SPRAY_DISCS], np.float32)
        L = discs[level]
        side = L + 2.0
        sc = d / L
        m4, m5 = px - sc * side / 2.0, py - sc * side / 2.0
        far = sc * side
        n = len(px)
        rows = np.zeros((n, STRIDE), np.float32)
        rows[:, 0], rows[:, 1] = m4, m5
        rows[:, 2], rows[:, 3] = m4 + far, m5
        rows[:, 4], rows[:, 5] = m4, m5 + far
        rows[:, 6], rows[:, 7] = m4 + far, m5 + far
        rows[:, 8], rows[:, 11] = 1.0 / sc, 1.0 / sc
        rows[:, 14], rows[:, 15] = m4, m5
        rows[:, 16], rows[:, 17] = places[level, 0], places[level, 1]
        rows[:, 18], rows[:, 19] = side, side
        uniq, inv = np.unique(colour, return_inverse=True)
        known = k.__dict__.setdefault('_slot_info', {})        # (cleared by reset_atlas)
        found = [known.get(c) for c in uniq.tolist()]
        for j, c in enumerate(uniq.tolist()):
            if found[j] is None:
                row, col = k.slot(c)
                ix, iy, _, _ = k.entry(('const', col), lambda col=col: np.full((1, 1), col, np.uint8))
                found[j] = known[c] = (row, ix, iy, col)
        info = np.array(found, np.float32)[inv.reshape(-1)]
        rows[:, 20], rows[:, 21] = info[:, 1], info[:, 2]
        rows[:, 22], rows[:, 23] = 1, 1
        rows[:, 24], rows[:, 25] = 255, 255
        rows[:, 26] = info[:, 0]
        rows[:, 27] = 8
        rows[:, 28], rows[:, 29] = 1.0, 1.0
        rows[:, 30] = alpha
        return rows
