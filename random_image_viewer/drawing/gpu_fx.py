"""🌫⚡ Noise and Distort on the graphics card.

The brush's Noise and Distort modes show what is under the brush changed:
grain over it (noise.py), or its pixels displaced in hard steps (distort.py).
What a pixel becomes depends only on where it is and the stroke's seed, so
the whole effect can be made at once. It was made on the CPU: the view
under the stroke read back at the pen-down, then numpy worked out each
128 px tile the brush came near and sent it up to the card (brushes.
EffectTiles), and Noise's grain tile - an FFT of 512² or 1024² random
numbers - was made anew for every stroke (each its own seed).

Here: the effect made in one pass on the card at the pen-down, from the GPU
canvas's grab of what is under the stroke (never read back) into a texture
the stroke's size; the canvas shows it through the brush's coverage (GpuView.
draw_brush_blend, 'under'); at the pen-up it is masked by that coverage on
the card and read back once, as every stroke is. Noise's grain tile is made
once for each kind / size / colour and kept on the card; each stroke takes
it from a place of its own (its seed), so strokes do not share their grain.

The formulas are noise.apply's and distort.apply_premultiplied's; Distort's
random numbers are a 32-bit hash here (the card has no 64-bit integers): the
same kind of pattern, not the CPU's very bands.

Every texture here: row 0 is the picture's top row (as the layers' textures).
"""

import math

import numpy as np
from PySide6.QtCore import QRect
from PySide6.QtGui import QImage
from PySide6.QtOpenGL import QOpenGLTexture

from . import gpu_paint as gp

GL_RGBA8 = 0x8058

_failed = False


def available():
    return not _failed


def failed(error):
    global _failed
    if not _failed:
        print(f"🌫⚡ Noise / Distort on the graphics card off (on the CPU): {error!r}")
    _failed = True


_COMMON = """
#version 330 core
uniform sampler2D src;      // the canvas's grab: GL's way up (the picture's top row is its last)
uniform int blank;          // 1: nothing under the stroke
uniform ivec2 size;         // the stroke's px (the grab's too)
out vec4 frag;
vec4 srcAt(ivec2 p) {
    if (blank == 1) return vec4(0.0);
    p = clamp(p, ivec2(0), size - 1);
    return texelFetch(src, ivec2(p.x, size.y - 1 - p.y), 0);
}
// premultiplied 0..1 -> straight 0..255, as noise.apply_premultiplied rounds it
vec3 straight255(vec4 c) {
    if (c.a <= 0.0) return vec3(0.0);
    float a = floor(c.a * 255.0 + 0.5);
    if (a >= 255.0) return floor(c.rgb * 255.0 + 0.5);
    return clamp(floor(floor(c.rgb * 255.0 + 0.5) * 255.0 / max(a, 1.0) + 0.5), 0.0, 255.0);
}
vec4 premul(vec3 v255, vec4 c) {
    float a = floor(c.a * 255.0 + 0.5);
    if (a >= 255.0) return vec4(v255 / 255.0, 1.0);
    return vec4(clamp(floor(v255 * a / 255.0 + 0.5), 0.0, 255.0) / 255.0, a / 255.0);
}
"""

# noise.apply: the tile laid from the whole's (0, 0) (here plus the stroke's
# offset), BGRA's channels: the tile's 0 on blue, 1 green, 2 red
_NOISE = _COMMON + """
uniform sampler2D tileTex;  // RGBA32F n x n, repeating: the grain (1 channel: grey)
uniform int n;
uniform ivec2 off;
uniform int kind;           // 0 film, 1 even, 2 specks, 3 clouds
uniform int grey;
uniform float gain;         // _STRENGTH * amount * 255
uniform float cut;          // specks: the field's tail past this is a speck
uniform float colourK;      // specks: 0..1 how coloured
void main() {
    ivec2 p = ivec2(gl_FragCoord.xy);
    vec4 c = srcAt(p);
    if (c.a <= 0.0) { frag = vec4(0.0); return; }
    vec4 t = texelFetch(tileTex, ivec2((p.x + off.x) % n, (p.y + off.y) % n), 0);
    vec3 tv = grey == 1 ? vec3(t.r) : vec3(t.b, t.g, t.r);      // (red, green, blue) <- 2, 1, 0
    vec3 s = straight255(c);
    vec3 o;
    if (kind == 2) {
        float f = t.r;
        o = s;
        if (f > cut || f < -cut) {
            float base = f > cut ? 255.0 : 0.0;
            float shift = f > cut ? 0.35 : -0.35;
            if (colourK > 0.0) {
                vec3 tint = clamp(0.5 + 0.3 * tv + shift, 0.0, 1.0) * 255.0;
                o = clamp(floor((1.0 - colourK) * base + colourK * tint + 0.5), 0.0, 255.0);
            } else {
                o = vec3(base);
            }
        }
    } else {
        vec3 add = tv * gain;
        if (kind == 0) {
            float v = s.g / 255.0;
            add *= 0.2 + 3.2 * v * (1.0 - v);       // film: most in the midtones (_FILM_WEIGHT)
        }
        o = clamp(floor(s + add + 0.5), 0.0, 255.0);
    }
    frag = premul(o, c);
}
"""

_DISTORT = _COMMON + """
uniform uint seed;
uniform int kind;           // 0 slices, 1 blocks, 2 stretch, 3 mixed, 4 particles
uniform float amount;
uniform float bsize;
uniform float shift;
uniform int split;
uvec3 pcg(uvec3 v) {
    v = v * 1664525u + 1013904223u;
    v.x += v.y * v.z; v.y += v.z * v.x; v.z += v.x * v.y;
    v ^= v >> 16u;
    v.x += v.y * v.z; v.y += v.z * v.x; v.z += v.x * v.y;
    return v;
}
// a random 0..1 for the place (a, b) and *salt*, the same each time
float rnd(int a, int b, int salt) {
    uvec3 h = pcg(uvec3(uint(a + 16777216), uint(b + 16777216), seed ^ (uint(salt) * 2654435761u)));
    return float(h.x >> 8u) / 16777216.0;
}
float signedR(int a, int b, int salt) {
    float r = rnd(a, b, salt) * 2.0 - 1.0;
    return sign(r) * (0.25 + 0.75 * abs(r));
}
int fdiv(int a, int b) { return int(floor(float(a) / float(b))); }
void main() {
    ivec2 p = ivec2(gl_FragCoord.xy);
    int x = p.x, y = p.y;
    float dx = 0.0, dy = 0.0;
    int sx = x;
    if (kind == 0 || kind == 3) {
        float am = amount * (kind == 3 ? 0.75 : 1.0);
        for (int level = 0; level < 3; level++) {
            float k = level == 0 ? 1.0 : (level == 1 ? 3.3 : 0.3);
            float share = level == 0 ? 1.0 : (level == 1 ? 0.55 : 0.45);
            float reach = level == 0 ? 1.0 : (level == 1 ? 0.7 : 0.4);
            int bandH = max(1, int(roundEven(bsize * k)));
            int offset = int(rnd(level, 0, 90) * float(bandH));
            int band = fdiv(y + offset, bandH);
            if (rnd(band, 0, 10 + level) < am * share) dx += signedR(band, 0, 20 + level) * shift * reach;
        }
    }
    if (kind == 1 || kind == 3) {
        float am = amount * (kind == 3 ? 0.6 : 1.0);
        int bh = max(1, int(roundEven(bsize)));
        int bw = max(1, int(roundEven(bsize * 2.2)));
        int row = fdiv(y, bh);
        int stagger = int(rnd(row, 0, 30) * float(bw));
        int col = fdiv(x + stagger, bw);
        if (rnd(row, col, 31) < am * 0.7) {
            dx += signedR(row, col, 32) * shift;
            if (rnd(row, col, 33) < 0.35) dy += signedR(row, col, 34) * shift * 0.35;
        }
    }
    if (kind == 4) {
        int c = max(1, int(roundEven(bsize / 7.0)));
        int cy = fdiv(y, c), cx = fdiv(x, c);
        if (rnd(cy, cx, 50) < amount) {
            float r = rnd(cy, cx, 51);
            float reachP = shift * r * r + 1.0;
            float angle = rnd(cy, cx, 52) * 6.283185307179586;
            dx += cos(angle) * reachP;
            dy += sin(angle) * reachP;
        }
    }
    if (kind == 2 || kind == 3) {
        float am = amount * (kind == 3 ? 0.4 : 1.0);
        int bandH = max(1, int(roundEven(bsize * 0.6)));
        int band = fdiv(y, bandH);
        if (rnd(band, 0, 40) < am * 0.5) {
            int cutX = int(rnd(band, 0, 41) * float(size.x));
            bool rightward = rnd(band, 0, 42) < 0.5;
            if (rightward ? x > cutX : x < cutX) sx = cutX;
        }
    }
    ivec2 q = ivec2(clamp(sx - int(roundEven(dx)), 0, size.x - 1), clamp(y - int(roundEven(dy)), 0, size.y - 1));
    vec4 o = srcAt(q);
    if (split != 0) {
        vec4 red = srcAt(ivec2(clamp(q.x - split, 0, size.x - 1), q.y));
        vec4 blue = srcAt(ivec2(clamp(q.x + split, 0, size.x - 1), q.y));
        o.r = min(red.r, o.a);
        o.b = min(blue.b, o.a);
    }
    frag = o;
}
"""

# 🔍 Sharpen: one way across a picture (dir (1, 0) or (0, 1)) - a Gaussian
# blur (op 0), or the darkest (1) / lightest (2) pixel within reach, whole
# (taken whole, not mixed: a hard edge stays a hard edge). Run across, then
# down: the darkest / lightest of the square around a pixel. Row 0 the top;
# *flip*: *src* is the canvas's grab, GL's way up.
_SHARP_PASS = """
#version 330 core
uniform sampler2D src;
uniform int flip;
uniform ivec2 size;
uniform ivec2 dir;
uniform int op;
uniform int n;              // taps each side
uniform int stepPx;         // px between taps
uniform float sigma;
out vec4 frag;
vec4 at(ivec2 p) {
    p = clamp(p, ivec2(0), size - 1);
    if (flip == 1) p.y = size.y - 1 - p.y;
    return texelFetch(src, p, 0);
}
float lum(vec4 c) { return c.a <= 0.004 ? -1.0 : dot(c.rgb / c.a, vec3(0.299, 0.587, 0.114)); }
void main() {
    ivec2 p = ivec2(gl_FragCoord.xy);
    if (op == 0) {
        vec4 s = vec4(0.0);
        float ws = 0.0;
        for (int i = -n; i <= n; i++) {
            float d = float(i * stepPx);
            float w = exp(-0.5 * d * d / (sigma * sigma));
            s += w * at(p + dir * (i * stepPx));
            ws += w;
        }
        frag = s / ws;
        return;
    }
    vec4 best = at(p);
    float bl = lum(best);
    for (int i = -n; i <= n; i++) {
        vec4 q = at(p + dir * (i * stepPx));
        float l = lum(q);
        if (l < 0.0) continue;          // (bare: not a colour to take)
        if (bl < 0.0 || (op == 1 ? l < bl : l > bl)) { best = q; bl = l; }
    }
    frag = best;
}
"""

# 🔍 ... the sharpened picture. kind 0 Sharpen (unsharp mask: the difference
# from the blur added again), 1 Crisp edges (a shock filter: a pixel on a
# soft edge's dark side takes the darkest colour near it, on the light side
# the lightest - the soft ramp becomes a step), 2 Clarity (unsharp on the
# lightness alone over a wide reach: local contrast, colours kept). Alpha
# is kept as it was (a sharpened edge of a layer's own paint grows no halo).
_SHARPEN = _COMMON + """
uniform sampler2D soft;
uniform sampler2D dark;
uniform sampler2D light;
uniform int kind;
uniform float strength;
uniform float thresh;       // 0..1 lightness: smaller differences (grain, canvas) left alone
void main() {
    ivec2 p = ivec2(gl_FragCoord.xy);
    vec4 c = srcAt(p);
    if (c.a <= 0.004) { frag = c; return; }
    const vec3 W = vec3(0.299, 0.587, 0.114);
    vec3 cs = c.rgb / c.a;
    vec4 b = texelFetch(soft, p, 0);
    vec3 bs = b.a > 0.004 ? b.rgb / b.a : cs;
    float lc = dot(cs, W);
    float d = lc - dot(bs, W);
    float gate = thresh > 0.0 ? smoothstep(thresh, thresh * 2.0, abs(d)) : 1.0;
    vec3 o;
    if (kind == 0) {
        o = cs + strength * gate * (cs - bs);
    } else if (kind == 2) {
        o = cs + strength * gate * d * (0.3 + 2.8 * lc * (1.0 - lc));
    } else {
        vec4 dk = texelFetch(dark, p, 0);
        vec4 lt = texelFetch(light, p, 0);
        vec3 ds = dk.a > 0.004 ? dk.rgb / dk.a : cs;
        vec3 ls = lt.a > 0.004 ? lt.rgb / lt.a : cs;
        float span = dot(ls - ds, W);
        float lo = max(thresh, 0.02);
        float edge = smoothstep(lo, lo + 0.08, span);           // only where an edge is near
        float side = smoothstep(0.0, 0.12 * span + 1e-4, abs(d));  // its very middle: left soft (anti-aliased)
        o = mix(cs, d < 0.0 ? ds : ls, clamp(strength, 0.0, 1.0) * edge * side);
    }
    frag = vec4(clamp(o, 0.0, 1.0) * c.a, c.a);
}
"""

GL_RGBA16F = 0x881A
_SHARPEN_KIND = {'sharpen': 0, 'crisp': 1, 'clarity': 2}
KINDS_SHARPEN = tuple(_SHARPEN_KIND)

# the effect where the stroke covers (its coverage: the GPU brush's overlay, row 0 the top)
_MASK = """
#version 330 core
uniform sampler2D fx;
uniform sampler2D cover;
uniform ivec2 origin;
uniform int coverBox;       // 1: *cover* is the box alone, GL's way up (a shape: see masked)
out vec4 frag;
void main() {
    ivec2 p = origin + ivec2(gl_FragCoord.xy);
    ivec2 q = p;
    if (coverBox == 1) {
        ivec2 b = ivec2(gl_FragCoord.xy);
        q = ivec2(b.x, textureSize(cover, 0).y - 1 - b.y);
    }
    float a = floor(texelFetch(cover, q, 0).a * 255.0 + 0.5) / 255.0;
    vec4 c = texelFetch(fx, p, 0);
    frag = floor(c * a * 255.0 + 0.5) / 255.0;
}
"""

_NOISE_STRENGTH = {'film': 0.26, 'even': 0.2, 'clouds': 0.14}
_NOISE_KIND = {'film': 0, 'even': 1, 'specks': 2, 'clouds': 3}
_DISTORT_KIND = {'slices': 0, 'blocks': 1, 'stretch': 2, 'mixed': 3, 'particles': 4}
_TILE_SEED = 20261220
_grain = {}         # (kind, size, colour) -> (QOpenGLTexture, n, grey): kept on the card


def _grain_texture(kind, size, colour):
    """Noise's grain tile for these settings, on the card (made once)."""
    from . import noise
    key = (kind, size, colour)
    got = _grain.get(key)
    if got is not None:
        return got
    t = noise.tile(kind, size, colour, _TILE_SEED)
    n, _n, ch = t.shape
    rgba = np.zeros((n, n, 4), np.float32)
    if ch == 1:
        rgba[..., 0] = t[..., 0]
    else:
        rgba[..., :3] = t[..., :3]
    tex = QOpenGLTexture(QOpenGLTexture.Target2D)
    tex.setFormat(QOpenGLTexture.RGBA32F)
    tex.setSize(n, n)
    tex.setMipLevels(1)
    tex.allocateStorage(QOpenGLTexture.RGBA, QOpenGLTexture.Float32)
    tex.setData(QOpenGLTexture.RGBA, QOpenGLTexture.Float32, rgba.tobytes())
    tex.setMinMagFilters(QOpenGLTexture.Nearest, QOpenGLTexture.Nearest)
    tex.setWrapMode(QOpenGLTexture.Repeat)
    if len(_grain) >= 6:
        old = _grain.pop(next(iter(_grain)))
        old[0].destroy()
    noise._tiles.clear()        # (its numpy copy: not wanted again)
    _grain[key] = got = (tex, n, ch == 1)
    return got


def grain_ready(kind, size, colour):
    """Noise's grain for these settings made on the card now (when they are
    picked), so the next pen-down finds it there."""
    from . import noise
    kind = kind if kind in noise.KINDS else 'film'
    gp.shared().current()
    _grain_texture(kind, max(1, min(64, int(size))), max(0, min(100, int(colour))))


class _Tex:
    def __init__(self, tid, w, h):
        self._id, self._w, self._h = int(tid), int(w), int(h)

    def textureId(self):
        return self._id

    def width(self):
        return self._w

    def height(self):
        return self._h


class CardFx:
    """A Noise or Distort stroke's effect, made on the card: *which* 'noise'
    or 'distort', *grab* the canvas's framebuffer of what is under the stroke
    (or 'blank'), *size* (w, h) the stroke's px, *amount* 0..1, *how* the
    mode's settings (brushes' noise_tiles / distort_tiles take the same)."""

    def __init__(self, which, grab, size, amount, how, seed=None):
        from .drag_gl import _fbo, _linear, _nearest, _pass, _prog
        self.g = g = gp.shared()
        g.current()
        w, h = int(size[0]), int(size[1])
        self.w, self.h = w, h
        self.fbo = _fbo(w, h, GL_RGBA8)
        _nearest(g, self.fbo.texture())
        amount = max(0.0, min(1.0, float(amount)))
        rng = np.random.default_rng(seed)
        textures = {}
        if grab != 'blank':
            _nearest(g, grab.texture())
            textures['src'] = grab.texture()
        common = {'blank': 1 if grab == 'blank' else 0, 'size': (w, h)}
        if which == 'sharpen':
            self._sharpen(grab, amount, how, common)
            g.f.glFlush()
            _linear(g, self.fbo.texture())
            return
        if which == 'noise':
            from . import noise
            kind = how.get('kind', 'film')
            kind = kind if kind in noise.KINDS else 'film'
            gsize = max(1, min(64, int(how.get('size', 1))))
            colour = max(0, min(100, int(how.get('colour', 0))))
            tex, n, grey = _grain_texture(kind, gsize, colour)
            textures['tileTex'] = tex.textureId()
            share = 0.002 + 0.15 * amount ** 1.6
            uniforms = dict(common, n=n, off=(int(rng.integers(n)), int(rng.integers(n))),
                            kind=_NOISE_KIND[kind], grey=1 if grey else 0,
                            gain=_NOISE_STRENGTH.get(kind, 0.2) * amount * 255.0,
                            cut=math.sqrt(2.0) * noise._erfinv(1.0 - share), colourK=colour / 100.0)
            if amount <= 0.0:
                uniforms['gain'] = 0.0
                uniforms['cut'] = 1e9
            prog = _prog(g, 'fx_noise', _NOISE)
        else:
            from . import distort
            kind = how.get('kind', 'slices')
            kind = kind if kind in distort.KINDS else 'slices'
            uniforms = dict(common, kind=_DISTORT_KIND[kind], amount=amount,
                            bsize=max(1.0, float(how.get('size', 14))), shift=max(0.0, float(how.get('shift', 40))),
                            split=int(round(max(0, int(how.get('split', 0))))))
            prog = _prog(g, 'fx_distort', _DISTORT)
            prog.bind()
            loc = prog.uniformLocation('seed')
            g.f.glUniform1ui(loc, int(rng.integers(1 << 31)))
        _pass(g, prog, self.fbo, (0, 0, w, h), textures, uniforms)
        g.f.glFlush()           # (the canvas's grab may be let go; the canvas draws from it)
        _linear(g, self.fbo.texture())

    def _sharpen(self, grab, amount, how, common):
        """🔍 Sharpen into self.fbo: the blur (and for Crisp edges the darkest
        and lightest near each pixel) made in passes across and down, then
        put together. *how*: kind, radius (stroke px), threshold (0..255)."""
        from .drag_gl import _fbo, _nearest, _pass, _prog
        g, w, h = self.g, self.w, self.h
        kind = how.get('kind', 'sharpen')
        kind = kind if kind in _SHARPEN_KIND else 'sharpen'
        radius = max(0.5, float(how.get('radius', 3)))
        thresh = max(0.0, min(255.0, float(how.get('threshold', 0)))) / 255.0
        strength = {'sharpen': 3.0, 'crisp': 1.0, 'clarity': 2.0}[kind] * amount
        uniforms = dict(common, kind=_SHARPEN_KIND[kind], strength=strength, thresh=thresh)
        prog = _prog(g, 'fx_sharpen', _SHARPEN)
        if grab == 'blank':
            _pass(g, prog, self.fbo, (0, 0, w, h), {}, uniforms)
            return
        one = _prog(g, 'fx_sharp_pass', _SHARP_PASS)
        made = []

        def two_ways(op, reach, sigma=1.0, source=None):
            """*op* across then down, from *source* (an FBO, row 0 the top) or
            the grab: the result's FBO."""
            step = max(1, int(math.ceil(reach / 40.0)))
            n = max(1, int(math.ceil(reach / step)))
            across, out = _fbo(w, h, GL_RGBA16F), _fbo(w, h, GL_RGBA16F)
            made.extend((across, out))
            how1 = {'size': (w, h), 'op': op, 'n': n, 'stepPx': step, 'sigma': float(sigma)}
            first = grab.texture() if source is None else source.texture()
            _pass(g, one, across, (0, 0, w, h), {'src': first},
                  dict(how1, flip=1 if source is None else 0, dir=(1, 0)))
            _nearest(g, across.texture())
            _pass(g, one, out, (0, 0, w, h), {'src': across.texture()}, dict(how1, flip=0, dir=(0, 1)))
            _nearest(g, out.texture())
            return out

        sigma = radius * (6.0 if kind == 'clarity' else 1.0)
        soft = two_ways(0, 2.5 * sigma, sigma)
        dark = light = soft
        if kind == 'crisp':
            # the darkest / lightest taken from a lightly smoothed copy: from
            # the grab itself a grainy, textured stroke's single specks were
            # the extremes - the edge broke up into a mosaic of them
            reach = max(1.0, radius)
            s = max(0.8, 0.35 * radius)
            calm = two_ways(0, 2.5 * s, s)
            dark, light = two_ways(1, reach, source=calm), two_ways(2, reach, source=calm)
        _pass(g, prog, self.fbo, (0, 0, w, h),
              {'src': grab.texture(), 'soft': soft.texture(), 'dark': dark.texture(),
               'light': light.texture()}, uniforms)
        made.clear()            # (freed: the context is current)

    @property
    def texture(self):
        """The effect, for the canvas to show through the stroke (row 0 the top)."""
        return _Tex(self.fbo.texture(), self.w, self.h)

    def shape_box(self, polygon):
        """*polygon* (QPolygonF, stroke px)'s box inside the stroke (QRect)."""
        return polygon.boundingRect().toAlignedRect().adjusted(-1, -1, 1, 1).intersected(
            QRect(0, 0, self.w, self.h))

    def _shape_cover(self, polygon, box):
        """*polygon* filled (smooth edges) into a texture *box* big, drawn on the
        card (QPainter's OpenGL engine, multisampled): GL's way up. Its FBO."""
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor, QPainter
        from PySide6.QtOpenGL import (QOpenGLFramebufferObject, QOpenGLFramebufferObjectFormat,
                                      QOpenGLPaintDevice)
        from .drag_gl import _fbo, _nearest
        fmt = QOpenGLFramebufferObjectFormat()
        fmt.setAttachment(QOpenGLFramebufferObject.CombinedDepthStencil)
        fmt.setSamples(4)
        ms = QOpenGLFramebufferObject(box.width(), box.height(), fmt)
        if not ms.isValid():
            raise RuntimeError("no framebuffer for the shape")
        ms.bind()
        f = self.g.f
        f.glViewport(0, 0, box.width(), box.height())
        f.glClearColor(0, 0, 0, 0)
        f.glClear(gp.GL_COLOR_BUFFER_BIT)
        device = QOpenGLPaintDevice(box.width(), box.height())
        p = QPainter(device)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 255))
        p.drawPolygon(polygon.translated(-box.x(), -box.y()))
        p.end()
        cover = _fbo(box.width(), box.height(), GL_RGBA8)
        QOpenGLFramebufferObject.blitFramebuffer(cover, QRect(0, 0, box.width(), box.height()),
                                                 ms, QRect(0, 0, box.width(), box.height()))
        ms.release()
        del ms
        _nearest(self.g, cover.texture())
        return cover

    def masked(self, cover_id, box, polygon=None):
        """The effect inside *box* (stroke px) where the stroke covers -
        *cover_id* the brush's coverage texture (row 0 the top, at least the
        stroke's size) - read back: a premultiplied ARGB32 QImage. *polygon*
        (QPolygonF, stroke px): a shape run over - that is its coverage."""
        from .drag_gl import _fbo, _nearest, _pass, _prog
        g = self.g
        g.current()
        box = QRect(box).intersected(QRect(0, 0, self.w, self.h))
        out = QImage(max(1, box.width()), max(1, box.height()), QImage.Format_ARGB32_Premultiplied)
        if box.isEmpty():
            out.fill(0)
            return out
        shape = self._shape_cover(polygon, box) if polygon is not None else None
        if shape is not None:
            cover_id = shape.texture()
        _nearest(g, self.fbo.texture())
        _nearest(g, cover_id)
        tmp = _fbo(box.width(), box.height(), GL_RGBA8)
        _pass(g, _prog(g, 'fx_mask', _MASK), tmp, (0, 0, box.width(), box.height()),
              {'fx': self.fbo.texture(), 'cover': cover_id},
              {'origin': (box.x(), box.y()), 'coverBox': 1 if shape is not None else 0})
        del shape
        f = g.f
        tmp.bind()
        f.glPixelStorei(gp.GL_PACK_ALIGNMENT, 4)
        f.glPixelStorei(0x0D02, out.bytesPerLine() // 4)       # GL_PACK_ROW_LENGTH
        f.glReadPixels(0, 0, box.width(), box.height(), 0x80E1, 0x1401, out.bits())   # BGRA, bytes
        f.glPixelStorei(0x0D02, 0)
        tmp.release()
        del tmp
        return out

    def release(self):
        try:
            self.g.current()
            self.fbo = None
        except Exception:
            pass
