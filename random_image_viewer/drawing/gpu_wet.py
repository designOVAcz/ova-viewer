"""💦 The wet canvas's bleed on the graphics card (main_window._wet_halo).

A painting stroke on a wet canvas bleeds into it: a soft halo of its colour
round it, further where the canvas is low (the 🧵 canvas's gaps), unevenly
(blooms). On the CPU (OpenCV) that was a Gaussian blur of the stroke's whole
picture plus per-pixel work, ~230-280 ms at every pen-up - here it is three
passes on the card and one read back:

  1. the stroke, padded, into a buffer (scaled down for a wide blur: the
     blur of a soft halo does not need every pixel);
  2. a separable Gaussian blur, across then down (RGBA16F);
  3. the halo: the spread colour, its coverage lifted (a thin stroke's blur
     is faint - the water carries its colour out all the same), outside the
     stroke only, times blooms (value noise, seeded per stroke) and the
     canvas's height (its height map, the same one the tooth uses).

The same formula as the CPU path, which stays as the fallback.
"""

import math

import numpy as np
from PySide6.QtCore import QRect
from PySide6.QtGui import QImage
from PySide6.QtOpenGL import (QOpenGLFramebufferObject, QOpenGLFramebufferObjectFormat,
                              QOpenGLTexture)

from random_image_viewer.drawing import gpu_paint as gp

_VERT = """
#version 330 core
layout(location = 0) in vec2 corner;
out vec2 uv;
void main() { uv = corner; gl_Position = vec4(corner * 2.0 - 1.0, 0.0, 1.0); }
"""

_COPY = """
#version 330 core
in vec2 uv;
uniform sampler2D src;
uniform float lod;          // the scale-down, as a mip level: an area average
out vec4 frag;
void main() { frag = textureLod(src, uv, lod); }
"""

_BLUR = """
#version 330 core
in vec2 uv;
uniform sampler2D src;
uniform vec2 step;          // one texel along this pass
uniform float sigma;        // in texels
uniform int radius;
out vec4 frag;
void main() {
    vec4 acc = vec4(0.0);
    float wsum = 0.0;
    for (int i = -radius; i <= radius; ++i) {
        float w = exp(-0.5 * float(i * i) / (sigma * sigma));
        acc += texture(src, uv + step * float(i)) * w;
        wsum += w;
    }
    frag = acc / wsum;
}
"""

_HALO = """
#version 330 core
in vec2 uv;
uniform sampler2D own;      // the stroke, padded (premultiplied)
uniform sampler2D spread;   // its blur
uniform sampler2D toothMap; // the canvas's height (repeats)
uniform int hasCanvas;
uniform vec3 tX;            // uv -> canvas tiles
uniform vec3 tY;
uniform float water;
uniform float seed;
uniform vec2 size;          // the halo's size, px
out vec4 frag;
float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7)) + seed) * 43758.5453); }
float bloom(vec2 p) {
    vec2 i = floor(p), f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    float a = hash(i), b = hash(i + vec2(1.0, 0.0)), c = hash(i + vec2(0.0, 1.0)), d = hash(i + vec2(1.0, 1.0));
    return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}
void main() {
    vec4 b = texture(spread, uv);
    float o = texture(own, uv).a;
    float sa = b.a;
    if (sa <= 0.002 || o >= 0.995) { frag = vec4(0.0); return; }
    vec3 colour = b.rgb / sa;
    float k = pow(clamp(sa, 0.0, 1.0), 0.45) * (0.45 + 0.75 * water) * (1.0 - o);
    // faded out where the spread runs thin: cut at a threshold, the lifted
    // coverage still ~0.04 there - a faint edge round the halo
    k *= smoothstep(0.002, 0.04, sa);
    k *= 0.4 + 1.2 * bloom(uv * size / 24.0);
    // 💦 the pigment pooled where the water stopped: a darker, denser rim along the
    // halo's outer edge (the "cauliflower" of a wet-into-wet wash), more with more water
    float rim = smoothstep(0.012, 0.06, sa) * (1.0 - smoothstep(0.06, 0.18, sa));
    k += rim * (0.25 + 0.5 * water) * (1.0 - o) * (0.6 + 0.8 * bloom(uv * size / 11.0 + 3.7));
    if (hasCanvas == 1) {
        vec3 q = vec3(uv, 1.0);
        float h = texture(toothMap, vec2(dot(tX, q), dot(tY, q))).r;
        k *= 0.45 + 1.1 * (1.0 - h);
    }
    float a = clamp(k, 0.0, 1.0);
    frag = vec4(min(colour, vec3(1.0)) * a, a);
}
"""

MAX_BLUR_TEXELS = 12.0      # a wider blur is done on a smaller copy (scaled down this far)

_kit = None


class _Kit:
    def __init__(self, g):
        self.copy = g._program(_VERT, _COPY)
        self.blur = g._program(_VERT, _BLUR)
        self.halo = g._program(_VERT, _HALO)
        self.height = None          # (key, QOpenGLTexture)


def _fbo(w, h, half=True):
    fmt = QOpenGLFramebufferObjectFormat()
    fmt.setInternalTextureFormat(gp.GL_RGBA16F if half else gp.GL_RGBA8)
    fbo = QOpenGLFramebufferObject(w, h, fmt)
    if not fbo.isValid():
        raise RuntimeError(f"no {w}x{h} framebuffer")
    return fbo


def _draw(g, prog, target, textures, uniforms, viewport=None):
    """A full-target pass of *prog* into *target* (an FBO) with *textures*
    ({name: texture id}) and *uniforms* - or over *viewport* (x, y, w, h) of it."""
    f = g.f
    target.bind()
    f.glViewport(*(viewport or (0, 0, target.width(), target.height())))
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
    for unit, (name, tid) in enumerate(textures.items()):
        f.glActiveTexture(0x84C0 + unit)
        f.glBindTexture(gp.GL_TEXTURE_2D, int(tid))
        prog.setUniformValue1i(prog.uniformLocation(name), unit)
    f.glActiveTexture(0x84C0)
    for name, value in uniforms.items():
        loc = prog.uniformLocation(name)
        if isinstance(value, int) and not isinstance(value, bool):
            prog.setUniformValue1i(loc, value)
        elif isinstance(value, (tuple, list)):
            prog.setUniformValue(loc, *[float(v) for v in value])
        else:
            prog.setUniformValue1f(loc, float(value))
    f.glDrawArrays(gp.GL_TRIANGLE_STRIP, 0, 4)


def _linear(tid, g):
    f = g.f
    f.glBindTexture(gp.GL_TEXTURE_2D, int(tid))
    f.glTexParameteri(gp.GL_TEXTURE_2D, gp.GL_TEXTURE_MIN_FILTER, gp.GL_LINEAR)
    f.glTexParameteri(gp.GL_TEXTURE_2D, gp.GL_TEXTURE_MAG_FILTER, gp.GL_LINEAR)
    f.glTexParameteri(gp.GL_TEXTURE_2D, 0x2802, 0x812F)        # wrap S: clamp to edge
    f.glTexParameteri(gp.GL_TEXTURE_2D, 0x2803, 0x812F)        # wrap T


def halo(image, pad, sigma, water, seed, canvas=None):
    """The halo of *image* (premultiplied ARGB32, the stroke) padded by
    *pad* px each side: a premultiplied ARGB32 QImage (image size + 2 pad).
    *sigma*: the blur, px; *water* 0..1; *seed*: the blooms' noise.
    *canvas*: None, or (height map uint8 n x n, key, tX, tY) - uv of the
    halo -> the canvas's tiles."""
    global _kit
    g = gp.shared()
    g.current()
    if _kit is None:
        _kit = _Kit(g)
    kit = _kit
    w, h = image.width() + 2 * pad, image.height() + 2 * pad
    src = gp.GpuLayer(w, h, precision='byte', painter=g)       # cleared, the stroke at (pad, pad)
    try:
        src.write(image, (pad, pad))
        _linear(src.fbo.texture(), g)
        # a wide blur on a smaller copy: never more than MAX_BLUR_TEXELS a sigma
        scale = max(1.0, sigma / MAX_BLUR_TEXELS)
        sw, sh = max(1, int(math.ceil(w / scale))), max(1, int(math.ceil(h / scale)))
        a, b = _fbo(sw, sh), _fbo(sw, sh)
        try:
            # scaled down by an area average (mipmaps), not one sample a
            # pixel: that skipped most of a hair stroke's thin lines, and
            # the halo came out fainter and shorter than the CPU's
            lod = math.log2(scale) if scale > 1.0 else 0.0
            if lod > 0.0:
                f = g.f
                f.glBindTexture(gp.GL_TEXTURE_2D, int(src.fbo.texture()))
                f.glGenerateMipmap(gp.GL_TEXTURE_2D)
                f.glTexParameteri(gp.GL_TEXTURE_2D, gp.GL_TEXTURE_MIN_FILTER, 0x2703)   # LINEAR_MIPMAP_LINEAR
            _draw(g, kit.copy, a, {'src': src.fbo.texture()}, {'lod': lod})
            if lod > 0.0:
                _linear(src.fbo.texture(), g)       # (the halo pass reads it 1:1)
            _linear(a.texture(), g)
            _linear(b.texture(), g)
            s = sigma / scale
            radius = int(math.ceil(3.0 * s))
            _draw(g, kit.blur, b, {'src': a.texture()},
                  {'step': (1.0 / sw, 0.0), 'sigma': s, 'radius': radius})
            _draw(g, kit.blur, a, {'src': b.texture()},
                  {'step': (0.0, 1.0 / sh), 'sigma': s, 'radius': radius})
            out = _fbo(w, h, half=False)
            try:
                textures = {'own': src.fbo.texture(), 'spread': a.texture()}
                uniforms = {'water': water, 'seed': seed, 'size': (w, h), 'hasCanvas': 0,
                            'tX': (0.0, 0.0, 0.0), 'tY': (0.0, 0.0, 0.0)}
                if canvas is not None:
                    hm, key, tx, ty = canvas
                    if kit.height is None or kit.height[0] != key:
                        if kit.height is not None:
                            kit.height[1].destroy()
                        n = hm.shape[0]
                        img = QImage(np.ascontiguousarray(hm).tobytes(), n, n, n, QImage.Format_Grayscale8).copy()
                        tex = QOpenGLTexture(img, QOpenGLTexture.GenerateMipMaps)
                        tex.setWrapMode(QOpenGLTexture.Repeat)
                        tex.setMinMagFilters(QOpenGLTexture.LinearMipMapLinear, QOpenGLTexture.Linear)
                        kit.height = (key, tex)
                    textures['toothMap'] = kit.height[1].textureId()
                    uniforms.update(hasCanvas=1, tX=tx, tY=ty)
                _draw(g, kit.halo, out, textures, uniforms)
                result = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
                f = g.f
                out.bind()
                f.glPixelStorei(gp.GL_PACK_ALIGNMENT, 4)
                f.glPixelStorei(gp.GL_PACK_ROW_LENGTH, result.bytesPerLine() // 4)
                f.glReadPixels(0, 0, w, h, gp.GL_BGRA, gp.GL_UNSIGNED_BYTE, result.bits())
                f.glPixelStorei(gp.GL_PACK_ROW_LENGTH, 0)
                return result
            finally:
                out.release()
                del out
        finally:
            a.release(); b.release()
            del a, b
    finally:
        src.release()


# -- 💦 the bleed of the stroke being drawn ----------------------------------------

class LiveHalo:
    """The wet canvas's bleed of the stroke being drawn, on the card, under the
    stroke as it is laid (main_window._flush_flat_live / _gpu_overlay). Made at
    the pen-up only, the halo popped in after the stroke - a blurred copy of
    it appearing late. halo()'s passes, from the GPU brush's overlay texture
    (the stroke's box blitted into a scratch), into a layer-sized texture the
    canvas draws; the same seed as the baked halo, so the pen-up changes
    nothing. The scratches are stepped sizes (256), with the box's rest left
    transparent: the passes run over the whole scratch, so uv and texture agree."""

    def __init__(self, layer_w, layer_h):
        global _kit
        self.g = g = gp.shared()
        g.current()
        if _kit is None:
            _kit = _Kit(g)
        self.kit = _kit
        self.w, self.h = layer_w, layer_h
        from .drag_gl import _pooled
        self.out = _pooled('halo-live', layer_w, layer_h, gp.GL_RGBA8)
        _linear(self.out.texture(), g)
        self._clear(self.out, None)
        self.box = None             # where `out` holds a halo (layer px)
        self.sync = None
        self._src = None            # (w, h, FBO) RGBA8, the stroke's box
        self._half = {}             # key -> (w, h, FBO) RGBA16F, the blur's

    @property
    def texture_id(self):
        return self.out.texture()

    def _clear(self, fbo, rect):
        f = self.g.f
        fbo.bind()
        f.glViewport(0, 0, fbo.width(), fbo.height())
        if rect is None:
            f.glDisable(gp.GL_SCISSOR_TEST)
        else:
            f.glEnable(gp.GL_SCISSOR_TEST)
            f.glScissor(rect.x(), rect.y(), rect.width(), rect.height())
        f.glClearColor(0, 0, 0, 0)
        f.glClear(gp.GL_COLOR_BUFFER_BIT)
        f.glDisable(gp.GL_SCISSOR_TEST)

    @staticmethod
    def _step(n):
        return max(256, ((n + 255) // 256) * 256)

    def _buffer(self, key, w, h, half):
        got = self._src if key == 'src' else self._half.get(key)
        if got is None or got[0] < w or got[1] < h:
            w, h = max(w, got[0] if got else 0), max(h, got[1] if got else 0)
            got = (w, h, _fbo(w, h, half=half))
            _linear(got[2].texture(), self.g)
            if key == 'src':
                self._src = got
            else:
                self._half[key] = got
        return got[2]

    def update(self, overlay_fbo, bounds, pad, sigma, water, seed, canvas_for):
        """The halo of the stroke's *bounds* (layer px) in *overlay_fbo* brought
        up to date; *canvas_for*(x0, y0, w, h) gives halo()'s canvas tuple for a
        region, or None. Returns the layer QRect written, or None."""
        g = self.g
        g.current()
        f = g.f
        whole = QRect(0, 0, self.w, self.h)
        B = bounds.adjusted(-pad, -pad, pad, pad).intersected(whole)
        if B.isEmpty():
            return None
        SW, SH = self._step(B.width()), self._step(B.height())
        src = self._buffer('src', SW, SH, half=False)
        self._clear(src, None)
        QOpenGLFramebufferObject.blitFramebuffer(src, QRect(0, 0, B.width(), B.height()), overlay_fbo, B)
        scale = max(1.0, sigma / MAX_BLUR_TEXELS)
        sw, sh = max(1, int(math.ceil(SW / scale))), max(1, int(math.ceil(SH / scale)))
        a = self._buffer('a', sw, sh, half=True)
        b = self._buffer('b', sw, sh, half=True)
        tex = src.texture()
        lod = math.log2(scale) if scale > 1.0 else 0.0
        if lod > 0.0:
            f.glBindTexture(gp.GL_TEXTURE_2D, int(tex))
            f.glGenerateMipmap(gp.GL_TEXTURE_2D)
            f.glTexParameteri(gp.GL_TEXTURE_2D, gp.GL_TEXTURE_MIN_FILTER, 0x2703)
        # (the scratches may be bigger than this box: the passes run over the
        # size this box needs, uv over the whole texture - see _Kit's shaders)
        vp = (0, 0, sw, sh)
        _draw(g, self.kit.copy, a, {'src': tex}, {'lod': lod}, viewport=None)
        if lod > 0.0:
            _linear(tex, g)
        s = sigma / scale
        radius = int(math.ceil(3.0 * s))
        _draw(g, self.kit.blur, b, {'src': a.texture()}, {'step': (1.0 / a.width(), 0.0), 'sigma': s, 'radius': radius})
        _draw(g, self.kit.blur, a, {'src': b.texture()}, {'step': (0.0, 1.0 / a.height()), 'sigma': s, 'radius': radius})
        # the halo over the scratch's whole span, at the box's corner (clipped by the layer)
        region = QRect(B.x(), B.y(), src.width(), src.height())
        if self.box is not None:
            self._clear(self.out, self.box)
        textures = {'own': tex, 'spread': a.texture()}
        uniforms = {'water': water, 'seed': seed, 'size': (src.width(), src.height()), 'hasCanvas': 0,
                    'tX': (0.0, 0.0, 0.0), 'tY': (0.0, 0.0, 0.0)}
        canvas = canvas_for(region.x(), region.y(), region.width(), region.height())
        if canvas is not None:
            hm, key, tx, ty = canvas
            kit = self.kit
            if kit.height is None or kit.height[0] != key:
                if kit.height is not None:
                    kit.height[1].destroy()
                n = hm.shape[0]
                img = QImage(np.ascontiguousarray(hm).tobytes(), n, n, n, QImage.Format_Grayscale8).copy()
                t = QOpenGLTexture(img, QOpenGLTexture.GenerateMipMaps)
                t.setWrapMode(QOpenGLTexture.Repeat)
                t.setMinMagFilters(QOpenGLTexture.LinearMipMapLinear, QOpenGLTexture.Linear)
                kit.height = (key, t)
            textures['toothMap'] = kit.height[1].textureId()
            uniforms.update(hasCanvas=1, tX=tx, tY=ty)
        _draw(g, self.kit.halo, self.out, textures, uniforms,
              viewport=(region.x(), region.y(), region.width(), region.height()))
        self.box = region.intersected(whole)
        if self.sync is not None:
            g.delete_sync(self.sync)
        self.sync = g.fence()
        f.glFlush()
        if self.sync is None:
            f.glFinish()
        return self.box

    def wait(self):
        """In the context about to draw `out`: wait on the card for the last update."""
        s, self.sync = self.sync, None
        if s is not None:
            self.g.wait_gpu(s)

    def release(self):
        """The halo gone (the texture cleared where it was); the scratches freed."""
        g = self.g
        g.current()
        if self.sync is not None:
            g.delete_sync(self.sync)
            self.sync = None
        if self.box is not None:
            self._clear(self.out, self.box)
            self.box = None
        self._src = None
        self._half = {}


# -- 🖍 a brush blend stroke kept at pen-up (main_window._brush_blended) ----------
#
# What the stroke makes of what is under it, in the brush's blend mode: opaque
# where the stroke touches (Qt's composition: Sa Da B + S (1 - Da) + D (1 - Sa)),
# and its 💦 wet bleed, blended the same way but laid see-through - only as
# much as the bleed is there: (bled) - D (1 - a) = a Da B + H (1 - Da), alpha a.
# Was numpy over the stroke's box, ~60 ms at a pen-up. The mode functions are
# GpuView._BLEND_FRAG's (the GPU canvas's own layer blending).

_BAKE = """
#version 330 core
in vec2 uv;
uniform sampler2D under;
uniform sampler2D stroke;
uniform sampler2D wet;
uniform int hasWet;
uniform float ink;
uniform int mode;
out vec4 frag;
float soft(float s, float d) {
    if (s <= 0.5) return d - (1.0 - 2.0 * s) * d * (1.0 - d);
    float e = d <= 0.25 ? ((16.0 * d - 12.0) * d + 4.0) * d : sqrt(d);
    return d + (2.0 * s - 1.0) * (e - d);
}
float hard(float s, float d) { return s <= 0.5 ? 2.0 * s * d : 1.0 - 2.0 * (1.0 - s) * (1.0 - d); }
float dodge(float s, float d) { if (d <= 0.0) return 0.0; if (s >= 1.0) return 1.0; return min(1.0, d / (1.0 - s)); }
float burn(float s, float d) { if (d >= 1.0) return 1.0; if (s <= 0.0) return 0.0; return 1.0 - min(1.0, (1.0 - d) / s); }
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
vec3 mixed(vec4 s, vec4 d) {       // Sa Da B(s, d), straight colours in
    vec3 sc = s.a > 0.0 ? s.rgb / s.a : vec3(0.0);
    vec3 dc = d.a > 0.0 ? d.rgb / d.a : vec3(0.0);
    return s.a * d.a * vec3(one(sc.r, dc.r), one(sc.g, dc.g), one(sc.b, dc.b));
}
void main() {
    vec4 d = texture(under, uv);
    vec4 raw = texture(stroke, uv);
    if (raw.a > 0.0) {
        vec4 s = raw * ink;
        vec3 c = mode == 12 ? min(s.rgb + d.rgb, vec3(1.0))
                            : mixed(s, d) + s.rgb * (1.0 - d.a) + d.rgb * (1.0 - s.a);
        float a = s.a + d.a - s.a * d.a;
        frag = vec4(min(c, vec3(a)), a);
        return;
    }
    if (hasWet == 1) {
        vec4 h = texture(wet, uv) * ink;
        if (h.a > 0.0) {
            vec3 c = mode == 12 ? h.rgb + d.rgb * h.a : mixed(h, d) + h.rgb * (1.0 - d.a);
            frag = vec4(min(c, vec3(h.a)), h.a);
            return;
        }
    }
    frag = vec4(0.0);
}
"""

_bake_prog = None


def bake(under, stroke, wet, mode, ink, keep=None):
    """*under*, *stroke*, *wet* (None or the bleed): premultiplied ARGB32
    QImages of one size; *mode*: GpuView._blend_id's number. A premultiplied
    ARGB32 QImage of that size (see _BAKE). *keep* (a list): the framebuffer
    it was made in is put there too (row 0 = the top) - the very pixels, left
    on the card for the stroke to be laid into its layer there."""
    global _bake_prog
    g = gp.shared()
    g.current()
    if _bake_prog is None:
        _bake_prog = g._program(_VERT, _BAKE)
    w, h = under.width(), under.height()
    images = [under, stroke] + ([wet] if wet is not None else [])
    layers = []
    try:
        for image in images:
            layer = gp.GpuLayer(w, h, precision='byte', painter=g)
            layers.append(layer)
            layer.write(image)
            f = g.f
            f.glBindTexture(gp.GL_TEXTURE_2D, int(layer.fbo.texture()))
            f.glTexParameteri(gp.GL_TEXTURE_2D, gp.GL_TEXTURE_MIN_FILTER, 0x2600)    # nearest: 1:1
            f.glTexParameteri(gp.GL_TEXTURE_2D, gp.GL_TEXTURE_MAG_FILTER, 0x2600)
        out = _fbo(w, h, half=False)
        try:
            textures = {'under': layers[0].fbo.texture(), 'stroke': layers[1].fbo.texture()}
            if wet is not None:
                textures['wet'] = layers[2].fbo.texture()
            _draw(g, _bake_prog, out, textures, {'hasWet': 1 if wet is not None else 0,
                                                'ink': float(ink), 'mode': int(mode)})
            result = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
            f = g.f
            out.bind()
            f.glPixelStorei(gp.GL_PACK_ALIGNMENT, 4)
            f.glPixelStorei(gp.GL_PACK_ROW_LENGTH, result.bytesPerLine() // 4)
            f.glReadPixels(0, 0, w, h, gp.GL_BGRA, gp.GL_UNSIGNED_BYTE, result.bits())
            f.glPixelStorei(gp.GL_PACK_ROW_LENGTH, 0)
            if keep is not None:
                keep.append(out)
            return result
        finally:
            out.release()
            del out
    finally:
        for layer in layers:
            layer.release()
