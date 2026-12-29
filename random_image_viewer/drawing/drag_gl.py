"""🌊🧊 Smear and Push on the graphics card (OpenGL, the GPU brush's context).

The CPU's DragStroke / PushStroke (brushes.py) work the view under the stroke
as numpy arrays a step at a time - ~5 ms a pen event, a few steps each. The
OpenCL try (drag_gpu) kept the arrays on the card but read back what the
hairs met at every step, and was slower still (~11 ms). Here everything stays
on the card for the whole stroke, nothing comes back per step:

* the pixels (RGBA8) and per pixel how strongly the tip reached it and how
  far along the stroke it was laid (RGBA32F) - written a step's box at a
  time into a scratch buffer, then copied in (a texture can't be read and
  written in one pass);
* Smear's hairs: their blend, load, what they have been passing, their load's
  amount - one RGBA32F texture, a hair a column, a quantity a row, so a step
  updates them all in one draw;
* Push's displacement field (RGBA32F: dx, dy, reached, laid at); its pixels
  are never stored - taken from the paint as it was, through the field,
  whenever they are shown.

What shows while painting is drawn by the GPU canvas straight from
`overlay_texture_id` (see preview); the CPU gets pixels only when the pen
lifts (compose, compose_layer, cut - one read back).

The same steps and formulas as the CPU's - read both together. The tip's
shape is read from the GPU brush's own tip texture (gpu_paint.tip), through
the stamp's matrix undone, instead of a mask drawn on the CPU.
"""

import math

import numpy as np
from PySide6.QtCore import QPointF, QRect, QRectF
from PySide6.QtGui import QImage, QTransform
from PySide6.QtOpenGL import (QOpenGLFramebufferObject, QOpenGLFramebufferObjectFormat,
                              QOpenGLTexture)

from . import gpu_paint as gp

GL_RGBA32F = 0x8814
GL_RGBA = 0x1908
GL_NEAREST = 0x2600
GL_CLAMP_TO_EDGE = 0x812F
GL_TEXTURE_WRAP_S = 0x2802
GL_TEXTURE_WRAP_T = 0x2803

_failed = False
SMEAR_STEP = 0.04        # Smear's least step, share of the tip (the CPU's: 1 px)


def available():
    return not _failed


def failed(error):
    global _failed
    if not _failed:
        print(f"🌊 Smear / Push on the graphics card off (on the CPU): {error!r}")
    _failed = True


_VERT = """
#version 330 core
layout(location = 0) in vec2 corner;
void main() { gl_Position = vec4(corner * 2.0 - 1.0, 0.0, 1.0); }
"""

# what every pass has: its pixel (origin + the fragment), the tip's alpha there
_HEAD = """
#version 330 core
uniform ivec2 origin;       // the target's px (0, 0) in the picture's px
uniform sampler2D tip;      // the GPU brush's tip (gpu_paint.tip): its mips
uniform float tipLod;
uniform vec3 qx;            // picture px -> the tip's uv (the stamp's matrix undone)
uniform vec3 qy;
out vec4 frag;
ivec2 here() { return origin + ivec2(gl_FragCoord.xy); }
float tipAt(vec2 p) {
    vec3 q = vec3(p, 1.0);
    vec2 uv = vec2(dot(qx, q), dot(qy, q));
    if (uv.x < 0.0 || uv.y < 0.0 || uv.x > 1.0 || uv.y > 1.0) return 0.0;
    // in 8-bit steps, as the CPU's mask (an Alpha8 image) has it: a tip's
    // faint fringe is 0 there - left at a tiny float, its square-rooted
    // strength made an extra row of hair a pixel off the edge (a notched rim)
    return floor(textureLod(tip, uv, tipLod).a * 255.0 + 0.5) / 255.0;
}
"""

# -- 🌊 Smear ------------------------------------------------------------------

# rows of `met`: 0 what each hair met (mean of the samples along its line, 0..255),
# 1 how dense the tip is along it
_MET = _HEAD + """
uniform sampler2D pix;
uniform ivec2 size;
uniform vec2 f;
uniform vec2 u;
uniform vec2 v;
uniform int nss;
uniform int half_;
void main() {
    int j = int(gl_FragCoord.x);
    int row = int(gl_FragCoord.y);
    float js = float(j - 2 * half_) * 0.5;
    if (row == 0) {
        vec4 acc = vec4(0.0);
        for (int k = 0; k < nss; k++) {
            float ss = float(k) * 0.5;
            ivec2 i = ivec2(roundEven(f.x - u.x * ss + v.x * js), roundEven(f.y - u.y * ss + v.y * js));
            i = clamp(i, ivec2(0), size - 1);
            acc += texelFetch(pix, i, 0) * 255.0;
        }
        frag = acc / float(max(nss, 1));
    } else {
        // DragStroke._profile: the tip along the hair's line, 25 points
        float dense = 0.0;
        for (int k = 0; k < 25; k++) {
            float t = -float(half_) + 2.0 * float(half_) * float(k) / 24.0;
            vec2 m = clamp(vec2(roundEven(float(half_) + v.x * js + u.x * t),
                                roundEven(float(half_) + v.y * js + u.y * t)),
                           vec2(0.0), vec2(2.0 * float(half_)));
            dense += tipAt(f + m - float(half_));
        }
        frag = vec4(dense / 25.0, 0.0, 0.0, 0.0);
    }
}
"""

# each hair's strength: the density smoothed ([.25 .5 .25], zeros past the
# ends, as np.convolve 'same'), over its densest, square-rooted
_STRENGTH = _HEAD + """
uniform sampler2D met;
uniform int n;
float smoothed(int j) {
    if (n <= 4) return texelFetch(met, ivec2(j, 1), 0).r;
    float a = j > 0 ? texelFetch(met, ivec2(j - 1, 1), 0).r : 0.0;
    float b = texelFetch(met, ivec2(j, 1), 0).r;
    float c = j < n - 1 ? texelFetch(met, ivec2(j + 1, 1), 0).r : 0.0;
    return 0.25 * a + 0.5 * b + 0.25 * c;
}
void main() {
    int j = int(gl_FragCoord.x);
    float top = 0.0;
    for (int i = 0; i < n; i++) top = max(top, smoothed(i));
    float s = smoothed(j);
    frag = vec4(top > 0.0 ? sqrt(s / top) : s, 0.0, 0.0, 0.0);
}
"""

# a fresh set of hairs, or one refitted to a new count (the middle kept):
# rows 0 hairs, 1 load, 2 around, 3 (amount, -, -, -)
_FIT = _HEAD + """
uniform sampler2D state;    // the old hairs (unused when fresh)
uniform sampler2D met;
uniform int fresh;
uniform int a;              // DragStroke._fit_hairs: old[a + i] -> new[b + i], i < keep
uniform int b;
uniform int keep;
void main() {
    int j = int(gl_FragCoord.x);
    int row = int(gl_FragCoord.y);
    vec4 m = texelFetch(met, ivec2(j, 0), 0);
    if (fresh == 0 && j >= b && j < b + keep) {
        frag = texelFetch(state, ivec2(j - b + a, row), 0);
    } else {
        frag = row == 3 ? vec4(0.0) : m;
    }
}
"""

# one step's hairs (DragStroke.add, the per-hair part): rows 0 hairs, 1 load,
# 2 around, 3 (amount, carrying - the load's amount as laid here, -, -)
_UPDATE = _HEAD + """
uniform sampler2D state;
uniform sampler2D met;
uniform sampler2D strength;
uniform float travelled;
uniform float carry;
uniform float grab;
uniform float edge;
uniform float reach;
void main() {
    int j = int(gl_FragCoord.x);
    int row = int(gl_FragCoord.y);
    vec4 H = texelFetch(state, ivec2(j, 0), 0);
    vec4 L = texelFetch(state, ivec2(j, 1), 0);
    vec4 A = texelFetch(state, ivec2(j, 2), 0);
    float amount = texelFetch(state, ivec2(j, 3), 0).r * exp(-travelled / carry);
    vec4 m = texelFetch(met, ivec2(j, 0), 0);
    float st = texelFetch(strength, ivec2(j, 0), 0).r;
    vec4 d = abs(m - A);
    float apart = max(max(d.r, d.g), max(d.b, d.a)) / 255.0;
    float stands = clamp((apart - edge) / 0.12, 0.0, 1.0);
    float grabbed = 1.0 - pow(max(1.0 - grab * stands * st, 0.0), travelled);
    vec4 ground = m + (A - m) * grabbed;
    float room = (1.0 - amount) * grabbed;
    float total = amount + room;
    if (row == 0) frag = H + (ground - H) * (1.0 - exp(-travelled / reach));
    else if (row == 1) frag = (L * amount + m * room) / max(total, 1e-6);
    else if (row == 2) frag = A + (m - A) * (1.0 - exp(-travelled / 12.0));
    else frag = vec4(total, amount, 0.0, 0.0);
}
"""

# neighbouring hairs share a little (hairs, load, amount: half way to
# [.25 .5 .25] of them); and what each lays this step: rows 0..3 as _UPDATE's
# (smoothed), 4 the colour laid, 5 (mixing, cover)
_SHARE = _HEAD + """
uniform sampler2D next;     // _UPDATE's rows
uniform sampler2D state;    // the state before it (the load it carried in)
uniform sampler2D strength;
uniform int n;
uniform float press;
uniform float opacity;
vec4 at(int j, int row) { return texelFetch(next, ivec2(j, row), 0); }
vec4 soft(int j, int row) {
    vec4 x = at(j, row);
    if (n <= 2 || j == 0 || j == n - 1) return x;
    vec4 s = (at(j - 1, row) + 2.0 * x + at(j + 1, row)) * 0.25;
    return x + (s - x) * 0.5;
}
void main() {
    int j = int(gl_FragCoord.x);
    int row = int(gl_FragCoord.y);
    float st = texelFetch(strength, ivec2(j, 0), 0).r;
    if (row == 0 || row == 1) { frag = soft(j, row); return; }
    if (row == 2) { frag = at(j, 2); return; }
    if (row == 3) { frag = vec4(soft(j, 3).r, at(j, 3).g, 0.0, 0.0); return; }
    if (row == 4) {
        vec4 hs = soft(j, 0);
        vec4 carried = texelFetch(state, ivec2(j, 1), 0);
        float carrying = at(j, 3).g;
        frag = hs + (carried - hs) * (carrying * st);
        return;
    }
    frag = vec4(st * (0.45 + 0.5 * press), st > 0.02 ? opacity : 0.0, 0.0, 0.0);
}
"""

# the step laid over the area the tip swept: the pixels (target RGBA8) or,
# `meta` 1, how strongly reached and where laid (target RGBA32F)
_LAY = _HEAD + """
uniform sampler2D pix;
uniform sampler2D info;     // the hairs (rows 4, 5: colour laid, mixing / cover)
uniform sampler2D metaTex;
uniform int meta;
uniform vec2 f;
uniform vec2 u;
uniform vec2 v;
uniform float travelled;
uniform float reachBack;
uniform float travel;
uniform int half_;
uniform int n;
uniform int deep;           // 1: 16 bits a channel - the pixels left unrounded
void main() {
    ivec2 p = here();
    vec4 old = meta == 1 ? texelFetch(metaTex, p, 0) : texelFetch(pix, p, 0);
    vec2 g = vec2(p) - f;
    float back = -dot(g, u);
    float across = dot(g, v);
    int hair = int(roundEven(across * 2.0)) + 2 * half_;
    if (back < -0.5 || back >= travelled + reachBack || hair < 0 || hair >= n) { frag = old; return; }
    vec4 mc = texelFetch(info, ivec2(hair, 5), 0);
    if (mc.g <= 0.02) { frag = old; return; }
    if (meta == 1) {
        float shown = floor(mc.g * 255.0) / 255.0;
        frag = vec4(max(old.r, shown), travel - clamp(back, 0.0, travelled), 0.0, 0.0);
    } else {
        vec4 here_ = old * 255.0;
        vec4 lay = texelFetch(info, ivec2(hair, 4), 0);
        vec4 colour = here_ + (lay - here_) * mc.r;
        frag = (deep == 1 ? clamp(colour, 0.0, 255.0) : clamp(floor(colour + 0.5), 0.0, 255.0)) / 255.0;
    }
}
"""

# what shows: the pixels where the brush went, the ends feathered
_SMEAR_SHOW = _HEAD + """
uniform sampler2D pix;
uniform sampler2D metaTex;
uniform float travel;
uniform float fadeLen;
uniform int deep;           // 1: 16 bits a channel - shown unrounded
void main() {
    ivec2 p = here();
    vec4 m = texelFetch(metaTex, p, 0);
    float a = floor(m.r * 255.0 + 0.5) / 255.0;
    if (fadeLen > 0.0) {
        float s = clamp(m.g / fadeLen, 0.0, 1.0);
        float e = clamp((travel - m.g) / fadeLen, 0.0, 1.0);
        a *= s * s * (3.0 - 2.0 * s) * e * e * (3.0 - 2.0 * e);
    }
    frag = deep == 1 ? texelFetch(pix, p, 0) * a : floor(texelFetch(pix, p, 0) * 255.0 * a + 0.5) / 255.0;
}
"""

# -- 🧊 Push -------------------------------------------------------------------

# one step of the field under the tip: (dx, dy, reached, laid at)
_PUSH = _HEAD + """
uniform sampler2D field;
uniform sampler2D lag;
uniform vec2 size;
uniform vec2 move;          // this step's move
uniform float gain;         // Strength x the stamp's opacity
uniform float ice;
uniform float cover;
uniform float travel;
void main() {
    ivec2 p = here();
    vec4 old = texelFetch(field, p, 0);
    float a = tipAt(vec2(p));
    float g = (1.0 - pow(1.0 - a, 3.0)) * gain;
    if (ice > 0.0) g *= 1.0 - ice * texelFetch(lag, p, 0).r;
    // the field carried along with the push (bilinear, edges repeated), then the move added
    vec2 from = vec2(p) - g * move;
    vec2 d = texture(field, (from + 0.5) / size).rg + g * move;
    float reached = old.b, laid = old.a;
    if (a * 255.0 > 5.0) { reached = max(reached, cover); laid = travel; }
    frag = vec4(d, reached, laid);
}
"""

# what shows: the paint as it was, through the field, where the push went;
# mode 0 the pixels, 1 over the backdrop (a push on the layer alone), 2 the
# layer's own paint moved (kept at pen-up), 3 where it replaces (the cut)
_PUSH_SHOW = _HEAD + """
uniform sampler2D field;
uniform sampler2D source;
uniform sampler2D under;
uniform vec2 size;
uniform int mode;
void main() {
    ivec2 p = here();
    vec4 d = texelFetch(field, p, 0);
    float a = floor(d.b * 255.0 + 0.5) / 255.0;
    if (mode == 3) { frag = vec4(0.0, 0.0, 0.0, a); return; }
    vec4 top = texture(source, (vec2(p) - d.rg + 0.5) / size);
    if (mode == 1) {
        vec4 b = texelFetch(under, p, 0);
        frag = (top + b * (1.0 - top.a)) * a;
    } else {
        frag = top * a;
    }
}
"""

_programs = {}
_pool = {}          # (name, w, h, fmt) -> FBO / GpuLayer: a stroke's buffers, kept for the next


def _prog(g, name, frag):
    prog = _programs.get(name)
    if prog is None:
        prog = _programs[name] = g._program(_VERT, frag)
        prog._locs = {}
    return prog


def _fbo(w, h, fmt=GL_RGBA32F):
    f = QOpenGLFramebufferObjectFormat()
    f.setInternalTextureFormat(fmt)
    fbo = QOpenGLFramebufferObject(max(1, w), max(1, h), f)
    if not fbo.isValid():
        raise RuntimeError(f"no {w}x{h} framebuffer")
    return fbo


def _nearest(g, tid):
    f = g.f
    f.glBindTexture(gp.GL_TEXTURE_2D, int(tid))
    f.glTexParameteri(gp.GL_TEXTURE_2D, gp.GL_TEXTURE_MIN_FILTER, GL_NEAREST)
    f.glTexParameteri(gp.GL_TEXTURE_2D, gp.GL_TEXTURE_MAG_FILTER, GL_NEAREST)
    f.glTexParameteri(gp.GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
    f.glTexParameteri(gp.GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)


def _linear(g, tid):
    f = g.f
    f.glBindTexture(gp.GL_TEXTURE_2D, int(tid))
    f.glTexParameteri(gp.GL_TEXTURE_2D, gp.GL_TEXTURE_MIN_FILTER, gp.GL_LINEAR)
    f.glTexParameteri(gp.GL_TEXTURE_2D, gp.GL_TEXTURE_MAG_FILTER, gp.GL_LINEAR)
    f.glTexParameteri(gp.GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
    f.glTexParameteri(gp.GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)


def _pass(g, prog, target, viewport, textures, uniforms):
    """Draw *prog* over *viewport* (x, y, w, h) of *target* (an FBO)."""
    f = g.f
    target.bind()
    f.glViewport(*viewport)
    f.glDisable(gp.GL_BLEND)
    f.glDisable(gp.GL_SCISSOR_TEST)
    prog.bind()
    g.vao.bind()
    g.quad.bind()
    for loc in (1, 2, 3, 4):
        f.glDisableVertexAttribArray(loc)
    prog.enableAttributeArray(0)
    prog.setAttributeBuffer(0, gp.GL_FLOAT, 0, 2, 8)
    f.glVertexAttribDivisor(0, 0)
    locs = prog._locs
    for unit, (name, tid) in enumerate(textures.items()):
        f.glActiveTexture(0x84C0 + unit)
        f.glBindTexture(gp.GL_TEXTURE_2D, int(tid))
        loc = locs.get(name)
        if loc is None:
            loc = locs[name] = prog.uniformLocation(name)
        prog.setUniformValue1i(loc, unit)
    f.glActiveTexture(0x84C0)
    for name, value in uniforms.items():
        loc = locs.get(name)
        if loc is None:
            loc = locs[name] = prog.uniformLocation(name)
        if isinstance(value, bool) or isinstance(value, int):
            prog.setUniformValue1i(loc, int(value))
        elif isinstance(value, tuple):
            if len(value) == 2 and all(isinstance(v, int) for v in value):
                f.glUniform2i(loc, value[0], value[1])
            else:
                prog.setUniformValue(loc, *[float(v) for v in value])
        else:
            prog.setUniformValue1f(loc, float(value))
    f.glDrawArrays(gp.GL_TRIANGLE_STRIP, 0, 4)


def _pooled(name, w, h, fmt=GL_RGBA32F, layer=False):
    """A buffer kept from stroke to stroke (made, and freed, with the GPU
    brush's context current - not at every pen-down). *layer*: a GpuLayer
    (it uploads a QImage), else an FBO."""
    # (16 bits a channel, gpu_paint.DEEP: the pixels a stroke works on kept in half floats -
    # a Blend's smear is a run of fine steps, and 8 bits rounded each one as it was laid)
    deep = bool(layer and gp.DEEP)
    key = (name, w, h, fmt, layer, deep)
    got = _pool.get(key)
    if got is None:
        for k in [k for k in _pool if k[0] == name]:
            del _pool[k]            # (another size: freed, the context is current)
        if layer:
            got = gp.GpuLayer(w, h, precision='half' if deep else 'byte', painter=gp.shared())
        else:
            got = _fbo(w, h, fmt)
        _pool[key] = got
    return got


def _copy_in(target, box, scratch):
    """The scratch buffer's (0, 0, w, h) into *target* at *box* (x, y, w, h)."""
    x, y, w, h = box
    QOpenGLFramebufferObject.blitFramebuffer(target, QRect(x, y, w, h), scratch, QRect(0, 0, w, h))


class _Base:
    """What Smear and Push share: the card, the stroke's size, the tip's
    texture and its mapping, the preview, reading back."""

    def __init__(self, owner):
        self.g = g = gp.shared()
        g.current()
        self.owner = owner
        if getattr(owner, 'reached', None) is not None:
            h, w = owner.reached.shape
        else:
            w, h = owner.rect.width(), owner.rect.height()      # (Blend / Smudge: no arrays)
        self.w, self.h = w, h
        self.preview_fbo = _pooled('preview', w, h, gp.overlay_format())     # (16 bits a channel with the layers)
        self._clear(self.preview_fbo)
        self._scratch = {}

    # (the GPU canvas draws the preview from here: see main_window._gpu_overlay)
    @property
    def overlay_texture_id(self):
        return self.preview_fbo.texture()

    @property
    def overlay_size(self):
        return (self.w, self.h)

    def _start_from(self, target):
        """What is under the stroke into *target* (an FBO the stroke's size):
        from the GPU canvas's grab when the owner has one (nothing read
        back), else its *work* image sent up."""
        return self._fill_from(target, getattr(self.owner, 'card_under', None))

    def _fill_from(self, target, card):
        """*target* (an FBO the stroke's size) made the GPU canvas's grab
        *card* (a framebuffer GL's way up, or 'blank'). False: no grab."""
        if card is None:
            return False
        if card == 'blank':
            self._clear(target)
        else:
            _linear(self.g, card.texture())
            _pass(self.g, _prog(self.g, 'b_copy', _B_COPY), target, (0, 0, self.w, self.h),
                  {'src': card.texture()}, {'origin': (0, 0), 'size': (float(self.w), float(self.h))})
        return True

    def _clear(self, fbo):
        f = self.g.f
        fbo.bind()
        f.glViewport(0, 0, fbo.width(), fbo.height())
        f.glDisable(gp.GL_SCISSOR_TEST)
        f.glClearColor(0, 0, 0, 0)
        f.glClear(gp.GL_COLOR_BUFFER_BIT)

    def scratch(self, key, w, h, fmt):
        """A scratch buffer at least w x h (kept: grown in steps of 256)."""
        s = self._scratch.get(key)
        if s is None or s.width() < w or s.height() < h:
            sw = max(256, ((w + 255) // 256) * 256, s.width() if s else 0)
            sh = max(256, ((h + 255) // 256) * 256, s.height() if s else 0)
            s = self._scratch[key] = _pooled('scratch-' + key, sw, sh, fmt)
            _nearest(self.g, s.texture())
        return s

    def tip_uniforms(self, texture, level, tip, m):
        """The tip's texture and picture px (this stroke's) -> its uv."""
        _t, tex, _longest = self.g.tip(texture)
        inv, ok = m.inverted()
        if not ok:
            return None
        ox, oy = self.owner.rect.x(), self.owner.rect.y()
        # local px -> device (+ the rect's corner) -> tip px -> uv
        t = QTransform.fromTranslate(ox, oy) * inv * QTransform.fromScale(1.0 / tip.width(), 1.0 / tip.height())
        return tex.textureId(), float(level), (t.m11(), t.m21(), t.dx()), (t.m12(), t.m22(), t.dy())

    def read(self, fbo, rect):
        """*rect* (local px) of *fbo* as a premultiplied QImage: ARGB32, or
        RGBA64 from a 16-bit buffer."""
        return gp.read_pixels(self.g.f, fbo, rect)

    def _local(self, rect):
        return rect.translated(-self.owner.rect.x(), -self.owner.rect.y()).intersected(
            QRect(0, 0, self.w, self.h))



class SmearGL(_Base):
    """🌊 DragStroke's work on the card (*owner*: the DragStroke - its
    settings, its pixels to start from)."""

    NMAX = 8192

    def __init__(self, owner):
        super().__init__(owner)
        g = self.g
        self.pix = _pooled('pix', self.w, self.h, layer=True)
        if not self._start_from(self.pix.fbo):
            self.pix.write(owner.work)
        _nearest(g, self.pix.fbo.texture())
        self.meta = _pooled('meta', self.w, self.h)
        self._clear(self.meta)
        _nearest(g, self.meta.texture())
        self.met = _pooled('met', self.NMAX, 2)
        self.strength = _pooled('strength', self.NMAX, 1)
        self.states = [_pooled(f'state{i}', self.NMAX, 6) for i in range(3)]
        for fbo in [self.met, self.strength] + self.states:
            _nearest(g, fbo.texture())
        self.cur = 0
        self.n = 0              # hairs now (0: none yet)
        g.f.glFlush()           # (the canvas's grab may be let go once this is done)

    def add(self, texture, stamps, view):
        o = self.owner
        g = self.g
        g.current()
        scale = math.sqrt(abs(view.determinant()))
        w, h = self.w, self.h
        ox, oy = o.rect.x(), o.rect.y()
        dirty = None
        for stamp in stamps:
            on_screen = stamp[2] * scale
            if on_screen < 0.4 or stamp[4] <= 0:
                continue
            level = texture.level(on_screen)
            tip = texture._levels[level]
            m = brush_matrix(stamp, tip, view)
            centre = m.map(QPointF(tip.width() / 2.0, tip.height() / 2.0))
            fx_c, fy_c = centre.x() - ox, centre.y() - oy
            if o.last is None:
                o.last = (fx_c, fy_c)
                continue
            dx, dy = fx_c - o.last[0], fy_c - o.last[1]
            travelled = math.hypot(dx, dy)
            # (a step of at least 4 % of the tip: each step is a few passes on
            # the card, and the CPU's 1 px steps were most of a pen event)
            if travelled < max(1.0, SMEAR_STEP * on_screen):
                continue
            o.last = (fx_c, fy_c)
            o.travel += travelled
            o.fade = max(o.fade, 0.5 * on_screen)
            ux, uy = dx / travelled, dy / travelled
            if o.way is not None:
                ux, uy = o.way[0] * 0.85 + ux * 0.15, o.way[1] * 0.85 + uy * 0.15
                nn = math.hypot(ux, uy) or 1.0
                ux, uy = ux / nn, uy / nn
            prev_way = o.way
            o.way = (ux, uy)
            vx, vy = -uy, ux
            k = math.hypot(m.m11(), m.m12())
            half = int(math.hypot(tip.width(), tip.height()) * k / 2) + 2
            n = 4 * half + 1
            if n > self.NMAX:
                raise RuntimeError("tip too big for the card's hairs")
            # (nowhere near the picture: nothing to drag)
            xs = (fx_c - ux * travelled + vx * half, fx_c - ux * travelled - vx * half,
                  fx_c + vx * half, fx_c - vx * half)
            ys = (fy_c - uy * travelled + vy * half, fy_c - uy * travelled - vy * half,
                  fy_c + vy * half, fy_c - vy * half)
            if max(xs) < 0 or max(ys) < 0 or min(xs) >= w or min(ys) >= h:
                continue
            tu = self.tip_uniforms(texture, level, tip, m)
            if tu is None:
                continue
            tid, lod, qx, qy = tu
            common_t = {'tip': tid}
            common_u = {'tipLod': lod, 'qx': qx, 'qy': qy, 'origin': (0, 0)}
            nss = max(1, int(math.ceil(travelled / 0.5)))
            _pass(g, _prog(g, 'met', _MET), self.met, (0, 0, n, 2),
                  dict(common_t, pix=self.pix.fbo.texture()),
                  dict(common_u, size=(w, h), f=(fx_c, fy_c), u=(ux, uy), v=(vx, vy), nss=nss, half_=half))
            _pass(g, _prog(g, 'strength', _STRENGTH), self.strength, (0, 0, n, 1),
                  dict(common_t, met=self.met.texture()), dict(common_u, n=n))
            cur = self.states[self.cur]
            if self.n != n:
                # the hairs fresh (first step) or refitted to the tip's new size
                nxt = self.states[(self.cur + 1) % 3]
                keep = min(self.n, n)
                _pass(g, _prog(g, 'fit', _FIT), nxt, (0, 0, n, 4),
                      dict(common_t, state=cur.texture(), met=self.met.texture()),
                      dict(common_u, fresh=int(self.n == 0), a=(self.n - keep) // 2, b=(n - keep) // 2,
                           keep=keep))
                self.cur = (self.cur + 1) % 3
                cur = nxt
                self.n = n
            press = max(0.0, min(1.0, stamp[4]))
            nxt = self.states[(self.cur + 1) % 3]
            out = self.states[(self.cur + 2) % 3]
            _pass(g, _prog(g, 'update', _UPDATE), nxt, (0, 0, n, 4),
                  dict(common_t, state=cur.texture(), met=self.met.texture(), strength=self.strength.texture()),
                  dict(common_u, travelled=travelled, carry=o.carry, grab=o.grab, edge=o.edge,
                       reach=o.blend + o.pull * (0.25 + 0.75 * press)))
            _pass(g, _prog(g, 'share', _SHARE), out, (0, 0, n, 6),
                  dict(common_t, next=nxt.texture(), state=cur.texture(), strength=self.strength.texture()),
                  dict(common_u, n=n, press=press, opacity=min(1.0, stamp[4])))
            self.cur = (self.cur + 2) % 3
            info = out
            # the area the tip swept since the last step (round a bend, back over the wedge)
            reach_back = 1.0
            if prev_way is not None:
                turn = abs(prev_way[0] * vx + prev_way[1] * vy)
                reach_back += half * min(1.0, turn) * 1.2
            cx = [fx_c + vx * half, fx_c - vx * half,
                  fx_c - ux * (travelled + reach_back) + vx * half,
                  fx_c - ux * (travelled + reach_back) - vx * half]
            cy = [fy_c + vy * half, fy_c - vy * half,
                  fy_c - uy * (travelled + reach_back) + vy * half,
                  fy_c - uy * (travelled + reach_back) - vy * half]
            bx0, bx1 = max(0, int(math.floor(min(cx)))), min(w, int(math.ceil(max(cx))) + 1)
            by0, by1 = max(0, int(math.floor(min(cy)))), min(h, int(math.ceil(max(cy))) + 1)
            if bx0 >= bx1 or by0 >= by1:
                continue
            bw, bh = bx1 - bx0, by1 - by0
            lay_u = dict(common_u, origin=(bx0, by0), f=(fx_c, fy_c), u=(ux, uy), v=(vx, vy),
                         travelled=travelled, reachBack=reach_back, travel=o.travel, half_=half, n=n,
                         deep=int(bool(gp.DEEP)))
            lay_t = dict(common_t, pix=self.pix.fbo.texture(), info=info.texture(),
                         metaTex=self.meta.texture())
            s8 = self.scratch('pix', bw, bh, gp.GL_RGBA16F if gp.DEEP else gp.GL_RGBA8)     # (as deep as the pixels it works on)
            _pass(g, _prog(g, 'lay', _LAY), s8, (0, 0, bw, bh), lay_t, dict(lay_u, meta=0))
            s32 = self.scratch('meta', bw, bh, GL_RGBA32F)
            _pass(g, _prog(g, 'lay', _LAY), s32, (0, 0, bw, bh), lay_t, dict(lay_u, meta=1))
            _copy_in(self.pix.fbo, (bx0, by0, bw, bh), s8)
            _copy_in(self.meta, (bx0, by0, bw, bh), s32)
            box = QRect(bx0 + ox, by0 + oy, bw, bh)
            o._recent.append((o.travel, box))
            dirty = box if dirty is None else dirty.united(box)
        if dirty is not None:
            since = o.travel - o.fade - 2.0
            o._recent = [(t, b) for t, b in o._recent if t >= since]
            for _t, b in o._recent:
                dirty = dirty.united(b)
        return dirty

    def preview(self, rect):
        """What shows inside device *rect*, laid into the preview texture."""
        local = self._local(rect)
        if local.isEmpty():
            return
        g = self.g
        g.current()
        _pass(g, _prog(g, 'smear_show', _SMEAR_SHOW), self.preview_fbo,
              (local.x(), local.y(), local.width(), local.height()),
              {'pix': self.pix.fbo.texture(), 'metaTex': self.meta.texture()},
              {'origin': (0, 0), 'travel': self.owner.travel, 'fadeLen': self.owner.fade,
               'deep': int(bool(gp.DEEP))})
        g.f.glFlush()

    def compose(self, rect):
        """DragStroke.compose: the smeared pixels where the brush went (read back)."""
        local = self._local(rect)
        self.preview(rect)
        return self.read(self.preview_fbo, local)


class PushGL(_Base):
    """🧊 PushStroke's work on the card (*owner*: the PushStroke)."""

    def __init__(self, owner):
        super().__init__(owner)
        g = self.g
        self.source = _pooled('source', self.w, self.h, layer=True)
        if not self._start_from(self.source.fbo):
            self.source.write(owner.work)
        _linear(g, self.source.fbo.texture())
        self.field = _pooled('field', self.w, self.h)
        self._clear(self.field)
        _linear(g, self.field.texture())
        # (on its layer alone: what is under the layer, the layer's own paint -
        # the canvas's grabs copied in, or the images sent up)
        self.under = None
        if getattr(owner, 'card_backdrop', None) is not None or owner.backdrop_image is not None:
            self.under = _pooled('under', self.w, self.h, layer=True)
            if not self._fill_from(self.under.fbo, getattr(owner, 'card_backdrop', None)):
                self.under.write(owner.backdrop_image)
            _nearest(g, self.under.fbo.texture())
        self.paint = None
        if getattr(owner, 'card_paint', None) is not None or owner.paint_image is not None:
            self.paint = _pooled('paint', self.w, self.h, layer=True)
            if not self._fill_from(self.paint.fbo, getattr(owner, 'card_paint', None)):
                self.paint.write(owner.paint_image)
            _linear(g, self.paint.fbo.texture())
        self.lag = _lag_texture(self.w, self.h) if owner.ice else None
        g.f.glFlush()           # (the canvas's grab may be let go once this is done)

    def add(self, texture, stamps, view):
        o = self.owner
        g = self.g
        g.current()
        scale = math.sqrt(abs(view.determinant()))
        w, h = self.w, self.h
        ox, oy = o.rect.x(), o.rect.y()
        dirty = None
        for stamp in stamps:
            on_screen = stamp[2] * scale
            if on_screen < 0.4 or stamp[4] <= 0:
                continue
            level = texture.level(on_screen)
            tip = texture._levels[level]
            m = brush_matrix(stamp, tip, view)
            centre = m.map(QPointF(tip.width() / 2.0, tip.height() / 2.0))
            fx_c, fy_c = centre.x() - ox, centre.y() - oy
            if o.last is None:
                o.last = (fx_c, fy_c)
                continue
            dx, dy = fx_c - o.last[0], fy_c - o.last[1]
            travelled = math.hypot(dx, dy)
            if travelled < max(1.0, 0.01 * on_screen):
                continue
            o.last = (fx_c, fy_c)
            o.travel += travelled
            k = math.hypot(m.m11(), m.m12())
            half = int(math.hypot(tip.width(), tip.height()) * k / 2) + 2
            size = 2 * half + 1
            cx, cy = round(fx_c), round(fy_c)
            x0, y0 = cx - half, cy - half
            ax0, ay0 = max(0, x0), max(0, y0)
            ax1, ay1 = min(w, x0 + size), min(h, y0 + size)
            if ax0 >= ax1 or ay0 >= ay1:
                continue
            tu = self.tip_uniforms(texture, level, tip, m)
            if tu is None:
                continue
            tid, lod, qx, qy = tu
            bw, bh = ax1 - ax0, ay1 - ay0
            s32 = self.scratch('field', bw, bh, GL_RGBA32F)
            textures = {'tip': tid, 'field': self.field.texture()}
            if self.lag is not None:
                textures['lag'] = self.lag.textureId()
            _pass(g, _prog(g, 'push', _PUSH), s32, (0, 0, bw, bh), textures,
                  {'tipLod': lod, 'qx': qx, 'qy': qy, 'origin': (ax0, ay0), 'size': (float(w), float(h)),
                   'move': (dx, dy), 'gain': o.strength * min(1.0, stamp[4]),
                   'ice': o.ice if self.lag is not None else 0.0,
                   'cover': round(255 * min(1.0, stamp[4])) / 255.0, 'travel': o.travel})
            _copy_in(self.field, (ax0, ay0, bw, bh), s32)
            box = QRect(ax0 + ox, ay0 + oy, bw, bh)
            o._recent.append((o.travel, box))
            dirty = box if dirty is None else dirty.united(box)
        if dirty is not None:
            since = o.travel - o.fade - 2.0
            o._recent = [(t, b) for t, b in o._recent if t >= since]
            for _t, b in o._recent:
                dirty = dirty.united(b)
        return dirty

    def _show(self, rect, mode, target=None):
        local = self._local(rect)
        if local.isEmpty():
            return local
        g = self.g
        g.current()
        textures = {'field': self.field.texture(), 'source': self.source.fbo.texture()}
        if mode == 1:
            textures['under'] = self.under.fbo.texture()
        if mode == 2:
            textures['source'] = self.paint.fbo.texture()
        _pass(g, _prog(g, 'push_show', _PUSH_SHOW), target or self.preview_fbo,
              (local.x(), local.y(), local.width(), local.height()), textures,
              {'origin': (0, 0), 'size': (float(self.w), float(self.h)), 'mode': mode})
        g.f.glFlush()
        return local

    def preview(self, rect):
        self._show(rect, 1 if self.under is not None else 0)

    def compose(self, rect):
        local = self._show(rect, 1 if self.under is not None else 0)
        return self.read(self.preview_fbo, local)

    def _read_mode(self, rect, mode):
        out = self.scratch('read', self.w, self.h, gp.overlay_format())
        local = self._show(rect, mode, out)
        return self.read(out, local)

    def compose_layer(self, rect):
        """PushStroke.compose_layer: the layer's own paint moved (read back)."""
        return self._read_mode(rect, 2 if self.paint is not None else 0)

    def cut(self, rect):
        """PushStroke.cut: where the push replaces the layer's paint (read back)."""
        return self._read_mode(rect, 3)


# -- 💧👆 Blend and Smudge ----------------------------------------------------
#
# brushes.SmearStroke / SmudgeStroke on the card. The brush carries a patch
# of pixels the tip's size (RGBA32F, a tip px a texel), lays it in the tip's
# shape at each stamp, and takes up some of what was under it (the view as
# it was: `orig`, times its wetness when paint dries) into the patch - like
# paint (Kubelka-Munk, pigment.py's model, here in GLSL) or like light. The
# pixels it works (`pix`, RGBA8) and where the tip reached (`mask`) stay on
# the card for the whole stroke; the CPU gets pixels only when the pen lifts.


def _km_glsl():
    """pigment.py's paint mixing as GLSL (its tables as constants)."""
    from . import pigment
    prim = ', '.join(f'{float(v):.7f}' for v in pigment._PRIMARIES.reshape(-1))
    sense = ', '.join(f'vec3({float(r):.7f}, {float(g):.7f}, {float(b):.7f})'
                      for r, g, b in pigment._SENSE)
    return """
const float PRIM[70] = float[70](%s);
const vec3 SENSE[10] = vec3[10](%s);
float toLin(float v) {
    v = clamp(v / 255.0, 0.0, 1.0);
    return v <= 0.04045 ? v / 12.92 : pow((v + 0.055) / 1.055, 2.4);
}
float toSrgb(float v) {
    v = clamp(v, 0.0, 1.0);
    v = v <= 0.0031308 ? v * 12.92 : 1.055 * pow(v, 1.0 / 2.4) - 0.055;
    return v * 255.0;
}
void latent(vec3 c, out float ks[10], out vec3 residual, out float strength) {
    vec3 lin = vec3(toLin(c.r), toLin(c.g), toLin(c.b));
    float w = min(min(lin.r, lin.g), lin.b);
    float r = lin.r - w, g = lin.g - w, b = lin.b - w;
    float cy = min(g, b), mg = min(r, b), ye = min(r, g);
    float wt[7] = float[7](w, cy, mg, ye, max(r - mg - ye, 0.0), max(g - cy - ye, 0.0), max(b - cy - mg, 0.0));
    vec3 back = vec3(0.0);
    for (int k = 0; k < 10; k++) {
        float refl = 0.0;
        for (int i = 0; i < 7; i++) refl += wt[i] * PRIM[i * 10 + k];
        refl = clamp(refl, 0.01, 1.0);
        ks[k] = (1.0 - refl) * (1.0 - refl) / (2.0 * refl);
        back += refl * SENSE[k];
    }
    residual = lin - back;
    strength = sqrt(max(dot(lin, vec3(0.2126, 0.7152, 0.0722)), 0.002));
}
// straight 0..255 RGB *a* and *b* mixed like paint, *t* of the way to *b*
vec3 kmMix(vec3 a, vec3 b, float t) {
    if (t <= 0.0) return a;
    if (t >= 1.0) return b;
    vec3 d = abs(a - b);
    if (d.r + d.g + d.b <= 12.0) return a + (b - a) * t;     // alike: light mixing
    float ka[10]; float kb[10]; vec3 ra; vec3 rb; float sa; float sb;
    latent(a, ka, ra, sa);
    latent(b, kb, rb, sb);
    float wa = (1.0 - t) * sa, wb = t * sb;
    float share = wb / max(wa + wb, 1e-12);
    vec3 lin = ra + (rb - ra) * share;
    for (int k = 0; k < 10; k++) {
        float ks = ka[k] + (kb[k] - ka[k]) * share;
        float refl = 1.0 + ks - sqrt(ks * ks + 2.0 * ks);
        lin += refl * SENSE[k];
    }
    return vec3(toSrgb(lin.r), toSrgb(lin.g), toSrgb(lin.b));
}
""" % (prim, sense)


# what the tip covers now, in the tip's own px: the view as it was there
# (bilinear, as the CPU's QPainter draws it with SmoothPixmapTransform)
_B_UNDER = _HEAD + """
uniform sampler2D orig;
uniform sampler2D wet;
uniform int hasWet;
uniform vec2 size;
uniform vec3 mx;            // tip px -> the stroke's local px
uniform vec3 my;
void main() {
    vec3 t = vec3(gl_FragCoord.xy, 1.0);
    vec2 p = vec2(dot(mx, t), dot(my, t));
    if (p.x < 0.0 || p.y < 0.0 || p.x > size.x || p.y > size.y) { frag = vec4(0.0); return; }
    vec4 c = texture(orig, p / size);
    if (hasWet == 1) c *= texture(wet, p / size).r;
    frag = c;
}
"""

# the patch carried, at a new size (the tip's level changed)
_B_RESAMPLE = _HEAD + """
uniform sampler2D old;
uniform vec2 newSize;
void main() { frag = texture(old, gl_FragCoord.xy / newSize); }
"""

# the patch laid in the tip's shape (pass 0: the pixels), and where the tip
# reached, the most (pass 1: the mask)
_B_LAY = _HEAD + """
uniform sampler2D pix;
uniform sampler2D carried;
uniform sampler2D maskTex;
uniform float op;
uniform float stepK;
uniform int replaces;
uniform int pass_;
void main() {
    ivec2 p = here();
    vec2 c = vec2(p) + 0.5;
    float a = tipAt(c);
    if (pass_ == 1) {
        float old = texelFetch(maskTex, p, 0).r;
        frag = vec4(max(old, floor(a * stepK * 255.0 + 0.5) / 255.0), 0.0, 0.0, 1.0);
        return;
    }
    vec4 old = texelFetch(pix, p, 0);
    if (a <= 0.0) { frag = old; return; }
    vec3 q = vec3(c, 1.0);
    vec4 lay = texture(carried, vec2(dot(qx, q), dot(qy, q))) * (a * op);
    // Blend: laid over what is there; Smudge: in place of it (the tip's
    // see-through parts take paint away too)
    frag = clamp(replaces == 1 ? old * (1.0 - a * op) + lay : lay + old * (1.0 - lay.a), 0.0, 1.0);
}
"""

# the patch takes up what was under the tip, and the brush's own colour
_B_PICK = _HEAD + "%KM%" + """
uniform sampler2D carried;
uniform sampler2D under;
uniform float pick;
uniform float tintA;
uniform vec3 rgb;           // 0..255
uniform int paint;
void main() {
    ivec2 t = ivec2(gl_FragCoord.xy);
    vec4 d = texelFetch(carried, t, 0);
    vec4 s = texelFetch(under, t, 0);
    if (paint == 0) {
        vec4 o = s * pick + d * (1.0 - s.a * pick);
        if (tintA > 0.0) o.rgb = rgb / 255.0 * tintA * o.a + o.rgb * (1.0 - tintA);
        frag = o;
        return;
    }
    // pigment.over: SourceOver at *pick*, the colours mixed like paint, then tinted
    float da = d.a * 255.0, sA = s.a * 255.0, sa = sA * pick;
    float oa = sa + da * (1.0 - sa / 255.0);
    float share = oa > 0.0 ? sa / max(oa, 1e-6) : 0.0;
    vec3 dc = d.rgb * 255.0 * (255.0 / max(da, 1.0));
    vec3 sc = s.rgb * 255.0 * (255.0 / max(sA, 1.0));
    vec3 c = (da > 0.0 && sa > 0.0) ? kmMix(dc, sc, share) : dc + (sc - dc) * share;
    if (tintA > 0.0 && oa > 0.0) c = kmMix(c, rgb, tintA);
    frag = vec4(clamp(c * (oa / 255.0) / 255.0, 0.0, 1.0), oa / 255.0);
}
"""

# what shows: mode 0 the worked pixels where the tip went (dry paint kept under
# a smudge), 1 over the backdrop (a smudge on the layer alone), 2 the cut
_B_SHOW = _HEAD + """
uniform sampler2D pix;
uniform sampler2D maskTex;
uniform sampler2D orig;
uniform sampler2D wet;
uniform sampler2D under;
uniform int mode;
uniform int dry;
void main() {
    ivec2 p = here();
    float a = texelFetch(maskTex, p, 0).r;
    float w = dry == 1 ? texelFetch(wet, p, 0).r : 1.0;
    if (mode == 2) { frag = vec4(0.0, 0.0, 0.0, a * w); return; }
    vec4 top = texelFetch(pix, p, 0);
    if (dry == 1) top += texelFetch(orig, p, 0) * (1.0 - top.a) * (1.0 - w);
    if (mode == 1) top += texelFetch(under, p, 0) * (1.0 - top.a);
    frag = top * a;
}
"""


# what is under the stroke, from the GPU canvas's grab (GL's way up: flipped)
_B_COPY = _HEAD + """
uniform sampler2D src;
uniform vec2 size;
void main() {
    vec2 uv = (vec2(here()) + 0.5) / size;
    frag = texture(src, vec2(uv.x, 1.0 - uv.y));
}
"""

# 💧 how wet the paint under each px is, from the drying clocks (main_window's
# _wet_card_spec, as gpu_flat.WetCarry reads them): 1 wet .. 0 dry
_B_WET = _HEAD + """
uniform sampler2D clockTex;
uniform float clockScale;
uniform ivec2 clockSize;
uniform float dryT;
uniform float now;
uniform float dryFloor;
uniform vec3 px;            // the stroke's px -> picture px
uniform vec3 py;
float wetAt(ivec2 c) {
    if (c.x < 0 || c.y < 0 || c.x >= clockSize.x || c.y >= clockSize.y)
        return dryFloor >= 0.0 ? 0.0 : 1.0;
    float t = texelFetch(clockTex, c, 0).r;
    if (t <= 0.0)
        return dryFloor >= 0.0 ? 0.0 : 1.0;
    if (dryFloor >= 0.0 && t <= dryFloor)
        return 0.0;
    return clamp((dryT - (now - t)) / (0.5 * dryT), 0.0, 1.0);
}
void main() {
    vec3 q = vec3(vec2(here()) + 0.5, 1.0);
    vec2 g = vec2(dot(px, q), dot(py, q)) * clockScale - 0.5;
    vec2 f = floor(g);
    vec2 w = g - f;
    ivec2 c = ivec2(f);
    float v = mix(mix(wetAt(c), wetAt(c + ivec2(1, 0)), w.x),
                  mix(wetAt(c + ivec2(0, 1)), wetAt(c + ivec2(1, 1)), w.x), w.y);
    frag = vec4(v, 0.0, 0.0, 1.0);
}
"""

_clock = {}         # the drying clocks on the card: {'key', 'tex'} (sent up again only when they change)


def _clock_texture(spec):
    """The drying clocks of *spec* (_wet_card_spec's dict) as an R32F texture."""
    if spec.get('tex') is not None:
        return spec['tex']          # (kept on the card already: gpu_clocks)
    clock = np.ascontiguousarray(spec['clock'], np.float32)
    key = (spec.get('key'), clock.shape)
    if _clock.get('key') == key and spec.get('key') is not None:
        return _clock['tex']
    h, w = clock.shape
    tex = _clock.get('tex')
    if tex is None or (tex.width(), tex.height()) != (w, h):
        tex = QOpenGLTexture(QOpenGLTexture.Target2D)
        tex.setFormat(QOpenGLTexture.R32F)
        tex.setSize(w, h)
        tex.allocateStorage(QOpenGLTexture.Red, QOpenGLTexture.Float32)
        tex.setMinMagFilters(QOpenGLTexture.Nearest, QOpenGLTexture.Nearest)
        tex.setWrapMode(QOpenGLTexture.ClampToEdge)
    tex.setData(QOpenGLTexture.Red, QOpenGLTexture.Float32, clock.tobytes())
    _clock.clear()
    _clock.update(key=key, tex=tex)
    return tex


def _wet_texture(wet):
    """A (h, w) uint8 wetness map as an R8 texture (linear)."""
    from PySide6.QtGui import QOpenGLPixelTransferOptions
    h, w = wet.shape
    tex = QOpenGLTexture(QOpenGLTexture.Target2D)
    tex.setFormat(QOpenGLTexture.R8_UNorm)
    tex.setSize(w, h)
    tex.allocateStorage(QOpenGLTexture.Red, QOpenGLTexture.UInt8)
    opts = QOpenGLPixelTransferOptions()
    opts.setAlignment(1)
    tex.setData(QOpenGLTexture.Red, QOpenGLTexture.UInt8, np.ascontiguousarray(wet).tobytes(), opts)
    tex.setMinMagFilters(QOpenGLTexture.Linear, QOpenGLTexture.Linear)
    tex.setWrapMode(QOpenGLTexture.ClampToEdge)
    return tex


class BlendGL(_Base):
    """💧 SmearStroke's (Blend) and 👆 SmudgeStroke's work on the card
    (*owner*: the stroke - its settings and the view to start from)."""

    def __init__(self, owner):
        super().__init__(owner)
        g = self.g
        self.orig = _pooled('borig', self.w, self.h, layer=True)
        self.pix = _pooled('bpix', self.w, self.h, layer=True)
        card = getattr(owner, 'card_under', None)
        if card is not None:
            # what is under it straight from the GPU canvas's grab - never read back
            for target in (self.orig.fbo, self.pix.fbo):
                if card == 'blank':
                    self._clear(target)
                else:
                    _linear(g, card.texture())
                    _pass(g, _prog(g, 'b_copy', _B_COPY), target, (0, 0, self.w, self.h),
                          {'src': card.texture()}, {'origin': (0, 0), 'size': (float(self.w), float(self.h))})
        else:
            self.orig.write(owner.work)
            self.pix.write(owner.work)
        _linear(g, self.orig.fbo.texture())
        _nearest(g, self.pix.fbo.texture())
        self.mask = _pooled('bmask', self.w, self.h, gp.GL_RGBA8)
        self._clear(self.mask)
        _nearest(g, self.mask.texture())
        self.wet = None             # (its texture id)
        spec = getattr(owner, 'wet_card', None)
        if spec is not None:
            # 💧 the wetness made here from the drying clocks (the CPU's per px: 10-15 ms)
            wet, to_picture = spec
            fbo = self._wet_fbo = _pooled('bwet', self.w, self.h, gp.GL_RGBA8)
            if wet == 'dry':
                self._clear(fbo)
            else:
                clock = _clock_texture(wet)
                _pass(g, _prog(g, 'b_wet', _B_WET), fbo, (0, 0, self.w, self.h),
                      {'clockTex': clock.textureId()},
                      {'origin': (0, 0), 'clockScale': float(wet['scale']),
                       'clockSize': (clock.width(), clock.height()), 'dryT': float(wet['T']),
                       'now': float(wet['now']),
                       'dryFloor': -1.0 if wet.get('floor') is None else float(wet['floor']),
                       'px': (to_picture.m11(), to_picture.m21(), to_picture.dx()),
                       'py': (to_picture.m12(), to_picture.m22(), to_picture.dy())})
            _linear(g, fbo.texture())
            self.wet = fbo.texture()
        elif owner.wet_map is not None and owner.wet_map.shape == (self.h, self.w):
            self._wet_tex = _wet_texture(owner.wet_map)
            self.wet = self._wet_tex.textureId()
        self.under = None
        backdrop = getattr(owner, 'backdrop_image', None)
        grabbed = getattr(owner, 'card_backdrop', None)
        if backdrop is not None or grabbed is not None:
            # 👆 on its layer alone: what is under the layer (the canvas's grab, or sent up)
            self.under = _pooled('bunder', self.w, self.h, layer=True)
            if not self._fill_from(self.under.fbo, grabbed):
                self.under.write(backdrop)
            _nearest(g, self.under.fbo.texture())
        g.f.glFlush()           # (the canvas's grabs may be let go once this is done)
        self.patch = None       # [carried, next, under] FBOs the tip's size
        self.patch_size = None
        self.has = False        # the patch holds paint (taken up at the first stamp)

    def _patches(self, tw, th):
        """The patch buffers for a tip of tw x th: made, or the carried patch
        resampled to the tip's new size (Qt's smooth scaling, bilinear)."""
        if self.patch_size == (tw, th):
            return
        g = self.g
        fresh = [_fbo(tw, th) for _ in range(3)]
        for fbo in fresh:
            _linear(g, fbo.texture())
        if self.has and self.patch is not None:
            _pass(g, _prog(g, 'b_resample', _B_RESAMPLE), fresh[0], (0, 0, tw, th),
                  {'old': self.patch[0].texture()}, {'origin': (0, 0), 'newSize': (float(tw), float(th))})
        self.patch, self.patch_size = fresh, (tw, th)

    def add(self, texture, stamps, view):
        from . import brushes
        o = self.owner
        g = self.g
        g.current()
        scale = math.sqrt(abs(view.determinant()))
        w, h = self.w, self.h
        ox, oy = o.rect.x(), o.rect.y()
        dirty = None
        for stamp in stamps:
            on_screen = stamp[2] * scale
            step = min(brushes.OPACITY_STEPS, round(stamp[4] * brushes.OPACITY_STEPS))
            if on_screen < 0.4 or step <= 0:
                continue
            level = texture.level(on_screen)
            tip = texture._levels[level]
            tw, th = tip.width(), tip.height()
            m = brush_matrix(stamp, tip, view)              # tip px -> device px
            local = m * QTransform.fromTranslate(-ox, -oy)  # tip px -> the stroke's px
            box = local.mapRect(QRectF(0, 0, tw, th)).toAlignedRect().adjusted(-1, -1, 1, 1).intersected(
                QRect(0, 0, w, h))
            tu = self.tip_uniforms(texture, level, tip, m)
            if tu is None:
                continue
            tid, lod, qx, qy = tu
            self._patches(tw, th)
            o.waiting += 1
            take = (not self.has) or o.waiting >= o.every
            carried, spare, taken = self.patch        # (the patch, the next one, what is under the tip)
            common_u = {'tipLod': lod, 'qx': qx, 'qy': qy, 'origin': (0, 0)}
            if take:
                textures = {'tip': tid, 'orig': self.orig.fbo.texture()}
                if self.wet is not None:
                    textures['wet'] = self.wet
                _pass(g, _prog(g, 'b_under', _B_UNDER), taken, (0, 0, tw, th), textures,
                      dict(common_u, hasWet=int(self.wet is not None), size=(float(w), float(h)),
                           mx=(local.m11(), local.m21(), local.dx()), my=(local.m12(), local.m22(), local.dy())))
            if not self.has:
                # the first stamp: the patch is what is under it
                _pass(g, _prog(g, 'b_resample', _B_RESAMPLE), carried, (0, 0, tw, th),
                      {'old': taken.texture()}, {'origin': (0, 0), 'newSize': (float(tw), float(th))})
                self.has = True
            if not box.isEmpty():
                bx, by, bw, bh = box.x(), box.y(), box.width(), box.height()
                lay_t = {'tip': tid, 'pix': self.pix.fbo.texture(), 'carried': carried.texture(),
                         'maskTex': self.mask.texture()}
                lay_u = dict(common_u, origin=(bx, by), op=min(1.0, max(0.0, stamp[4])),
                             stepK=step / brushes.OPACITY_STEPS, replaces=int(bool(o.REPLACES)))
                s8 = self.scratch('bpix', bw, bh, gp.GL_RGBA16F if gp.DEEP else gp.GL_RGBA8)
                _pass(g, _prog(g, 'b_lay', _B_LAY), s8, (0, 0, bw, bh), lay_t, dict(lay_u, pass_=0))
                _copy_in(self.pix.fbo, (bx, by, bw, bh), s8)
                sm = self.scratch('bmask', bw, bh, gp.GL_RGBA8)
                _pass(g, _prog(g, 'b_lay', _B_LAY), sm, (0, 0, bw, bh), lay_t, dict(lay_u, pass_=1))
                _copy_in(self.mask, (bx, by, bw, bh), sm)
                dev = QRect(bx + ox, by + oy, bw, bh)
                dirty = dev if dirty is None else dirty.united(dev)
            if take and o.waiting > 0:
                # ... then the patch takes up some of what was here, and some of the
                # brush's own colour (SmearStroke.add, after the lay)
                n, o.waiting = o.waiting, 0
                rgb = stamp[5] if isinstance(stamp[5], int) else stamp[5][1]
                if o.paint_like:
                    pick = 1.0 - (1.0 - o.pickup) ** n
                    tint = 1.0 - (1.0 - o.tint) ** n if o.tint > 0 else 0.0
                else:
                    pick, tint = o.pickup, o.tint
                prog = _programs.get('b_pick') or _prog(g, 'b_pick', _B_PICK.replace('%KM%', _km_glsl()))
                _pass(g, prog, spare, (0, 0, tw, th),
                      {'carried': carried.texture(), 'under': taken.texture()},
                      {'origin': (0, 0), 'pick': pick, 'tintA': tint,
                       'rgb': (float((rgb >> 16) & 255), float((rgb >> 8) & 255), float(rgb & 255)),
                       'paint': int(bool(o.paint_like))})
                self.patch = [spare, carried, taken]      # (the new patch carried on)
        return None if dirty is None else dirty.adjusted(-1, -1, 1, 1).intersected(o.rect)

    def _show(self, rect, mode, target=None):
        local = self._local(rect)
        if local.isEmpty():
            return local
        g = self.g
        g.current()
        textures = {'pix': self.pix.fbo.texture(), 'maskTex': self.mask.texture(),
                    'orig': self.orig.fbo.texture()}
        dry = int(self.wet is not None and bool(self.owner.REPLACES))
        if self.wet is not None:
            textures['wet'] = self.wet
        if mode == 1:
            textures['under'] = self.under.fbo.texture()
        _pass(g, _prog(g, 'b_show', _B_SHOW), target or self.preview_fbo,
              (local.x(), local.y(), local.width(), local.height()), textures,
              {'origin': (0, 0), 'mode': mode, 'dry': dry})
        g.f.glFlush()
        return local

    def preview(self, rect):
        self._show(rect, 1 if self.under is not None else 0)

    def compose(self, rect):
        """SmearStroke / SmudgeStroke.compose (read back)."""
        local = self._show(rect, 1 if self.under is not None else 0)
        return self.read(self.preview_fbo, local)

    def _read_mode(self, rect, mode):
        out = self.scratch('bread', self.w, self.h, gp.overlay_format())
        local = self._show(rect, mode, out)
        return self.read(out, local)

    def compose_layer(self, rect):
        """SmudgeStroke.compose_layer: the layer's own smudged paint (read back)."""
        return self._read_mode(rect, 0)

    def cut(self, rect):
        """SmudgeStroke.cut: where the smudge replaces the layer's paint (read back)."""
        return self._read_mode(rect, 2)


_lags = {}


def _lag_texture(w, h):
    """PushStroke's Ice lag (the same seeded, clumped noise) as an R32F
    texture - made once per size (it was made again at every pen-down)."""
    tex = _lags.get((w, h))
    if tex is not None:
        return tex
    rng = np.random.default_rng(20261112)
    lag = rng.random((h, w), dtype=np.float32)
    try:
        import cv2
        lag = cv2.GaussianBlur(lag, (0, 0), 1.2)
        lo, hi = float(lag.min()), float(lag.max())
        lag = (lag - lo) / max(1e-6, hi - lo)
    except Exception:
        pass
    tex = QOpenGLTexture(QOpenGLTexture.Target2D)
    tex.setFormat(QOpenGLTexture.R32F)
    tex.setSize(w, h)
    tex.allocateStorage(QOpenGLTexture.Red, QOpenGLTexture.Float32)
    tex.setData(QOpenGLTexture.Red, QOpenGLTexture.Float32, np.ascontiguousarray(lag).tobytes())
    tex.setMinMagFilters(QOpenGLTexture.Nearest, QOpenGLTexture.Nearest)
    tex.setWrapMode(QOpenGLTexture.ClampToEdge)
    _lags.clear()
    _lags[(w, h)] = tex
    return tex


def brush_matrix(stamp, image, view):
    """brushes._stamp_matrix (here so this module needs nothing else of brushes)."""
    x, y, size, angle = stamp[:4]
    k = size / max(image.width(), image.height())
    m = QTransform()
    m.translate(x, y)
    m.rotateRadians(angle)
    m.scale(k, k)
    m.translate(-image.width() / 2.0, -image.height() / 2.0)
    return m * view
