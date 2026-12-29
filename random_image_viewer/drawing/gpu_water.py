"""💧 The watercolour wash on the graphics card (brushes.WaterStroke's look).

The CPU's WaterStroke keeps the wet area and the pigment load the dabs
left (two float arrays) and, every frame, lays the wash again over the
piece that changed: the edge wandering with a noise, dry-brush holes, the
rim's blur (wet edges), granulation, blooms, then the glaze looked up by
density. ~2 ms a frame plus the upload, and ~70 ms at the pen-up for the
whole stroke; in a brush blend mode its preview went through numpy too.

Here all of it stays on the card, in the GPU brush's context (gpu_paint):

* `wet` (RGBA16F): R the wet area (the strongest reach), G the pigment
  load - the dabs drawn with GL_MAX blending, a soft disc or a tip's shape;
* `wa` (R16F): the wet area with its wandering edge and holes;
* `b1`, `b2`: its Gaussian blur, across then down (the rim);
* `out` (RGBA8): the wash, premultiplied - the GPU canvas draws this
  texture straight (main_window._gpu_overlay), the brush blend shader
  too; read back once when the pen lifts.

The paper's tiles (brushes._paper_tile) are textures that repeat, sampled
in picture coordinates as the CPU does, so the paper is the same under
every stroke; the glaze is WaterStroke._glaze's table as a 1024 x 1 texture.
The same formulas as WaterStroke: read both together. GpuWaterStroke has
GpuFlatStroke's face (add / preview / bounds / read_overlay / cancel / wait).
"""

import math

import numpy as np
from PySide6.QtCore import QRect, QRectF
from PySide6.QtGui import QImage, QTransform
from PySide6.QtOpenGL import QOpenGLTexture

from . import gpu_paint as gp
from .drag_gl import _fbo, _linear, _nearest, _pooled, _prog, _pass, brush_matrix, GL_RGBA32F

GL_R16F = 0x822D
GL_RGBA16F = 0x881A
GL_MAX = 0x8008
RUN_OUT = 30.0      # Dry: brush widths of travel until the brush has no paint left
GL_FUNC_ADD = 0x8006

_failed = False
STEPS, D_MAX = 1024, 4.0        # WaterStroke._GLAZE_STEPS / _GLAZE_MAX


def available():
    return not _failed


def failed(error):
    global _failed
    if not _failed:
        print(f"💧 watercolour on the graphics card off (on the CPU): {error!r}")
    _failed = True


# -- shaders -------------------------------------------------------------------

# a dab: the wet area it reaches (R) and the pigment it leaves (G), under GL_MAX
_DAB = """
#version 330 core
uniform int mode;           // 0: a soft disc; 1: a tip's shape
uniform vec2 centre;
uniform float R;
uniform float opacity;
uniform sampler2D tip;
uniform float tipLod;
uniform vec3 qx;            // layer px -> the tip's uv
uniform vec3 qy;
uniform vec2 across;        // unit, crosswise to the stroke here ((0, 0): not known yet)
uniform float hairSeed;
uniform float fresh;        // 1 the brush just loaded .. 0 run out (along the stroke)
out vec4 frag;
float hash1(float n) { return fract(sin(n * 127.1 + hairSeed) * 43758.5453); }
float noise1(float x) {
    float i = floor(x), t = fract(x);
    t = t * t * (3.0 - 2.0 * t);
    return mix(hash1(i), hash1(i + 1.0), t);
}
void main() {
    // (gl_FragCoord: layer px already - the passes draw into the layer-sized buffers
    // with the viewport placed at the box; the pixel centre is x + 0.5)
    vec2 p = gl_FragCoord.xy;
    float disc;
    if (mode == 0) {
        float d = length(p - centre);
        disc = clamp((R - d) / max(1.0, R * 0.45), 0.0, 1.0);
    } else {
        vec3 q = vec3(p - 0.5, 1.0);
        vec2 uv = vec2(dot(qx, q), dot(qy, q));
        disc = (uv.x < 0.0 || uv.y < 0.0 || uv.x > 1.0 || uv.y > 1.0) ? 0.0 : textureLod(tip, uv, tipLod).a;
    }
    // dry brush (WaterStroke's Dry): which hairs carry paint - the same hair at the same
    // place across the tip from dab to dab, so under GL_MAX they draw streaks along the
    // stroke; 0.5 while the stroke has no direction yet (a dot: no streaks)
    float ink = 0.5;
    if (dot(across, across) > 0.5) {
        float u = dot(p - centre, across) / max(R, 1.0);
        ink = 0.6 * noise1(u * 7.0) + 0.4 * noise1(u * 19.0 + 11.0);
        ink = clamp((ink - 0.3) / 0.4, 0.0, 1.0);      // (hairs with paint, hairs without)
    }
    float on = disc > 0.0 ? 1.0 : 0.0;
    frag = vec4(disc, min(1.0, opacity) * min(1.0, disc * 3.0), ink * on, fresh * on);
}
"""

# the fields: the paper's tiles in picture coordinates (what every pass shares)
_FIELDS = """
uniform sampler2D wet;
uniform sampler2D grainTile;
uniform sampler2D bleedTile;
uniform vec3 ix;            // layer px -> picture x (the view undone)
uniform vec3 iy;
uniform float tooth;        // picture px a grain tile px
uniform float cloud;        // ... a bleed tile px
uniform vec2 seed;          // the bleed's place on its tile
uniform float wetness;
uniform float bleed;
uniform float dryness;      // Dry: the paint skips the paper's ridges all through the mark
const float TILE = 256.0;
vec2 pic(vec2 p) { vec3 q = vec3(p, 1.0); return vec2(dot(ix, q), dot(iy, q)); }
float field(sampler2D t, vec2 p, float px, vec2 shift) {
    return texture(t, (pic(p) / px + shift + 0.5) / TILE).r;
}
float smooth_(float e0, float e1, float x) {
    float t = clamp((x - e0) / max(e1 - e0, 1e-6), 0.0, 1.0);
    return t * t * (3.0 - 2.0 * t);
}
// WaterStroke.compose: the wet area's edge - wandering (bleed), feathered
// (wet); dry brush: the paper's ridges break it where it thins out
float wetArea(ivec2 px, float S) {
    vec2 p = vec2(px);
    float B = field(bleedTile, p, cloud, seed);
    float t = 0.5 + 0.36 * bleed * B;
    float soft = 0.04 + 0.24 * wetness;
    vec4 w4 = texelFetch(wet, px, 0);
    float K = w4.b;
    // Dry: the hairs without paint reach less far - the mark's ends and sides split into hairs
    S -= dryness * 0.42 * (1.0 - K);
    float Wa = smooth_(t - soft, t + soft, S);
    float dry = 1.0 - wetness;
    if (dry > 0.05) {
        float G = field(grainTile, p, tooth, vec2(0.0));
        float hole = dry * 0.9 * pow(clamp(1.0 - S, 0.0, 1.0), 1.5) - 0.08;
        Wa *= smooth_(hole - 0.06, hole + 0.06, 1.0 - G);
    }
    if (dryness > 0.01) {
        // little paint on the brush: it stays out of the paper's ridges - in patches
        // (the dry moments), more at a light touch and where the mark thins out
        // the paper: its tooth and the coarser lumps of a rough sheet under it (clumps of
        // specks, not an even stipple)
        float G = 0.55 * field(grainTile, p, tooth, vec2(0.0))
                + 0.45 * field(grainTile, p, tooth * 2.9, vec2(37.0, 91.0));
        G = clamp((G - 0.5) * 1.3 + 0.5, 0.0, 1.0);
        float C = field(bleedTile, p, cloud * 0.5, seed + vec2(31.0, 73.0));
        float P = w4.g, F = w4.a;
        // firm and freshly loaded: nearly whole; a light touch, a dry hair, a dry patch,
        // the brush run out: only the paper's valleys take paint, then none
        float thr = dryness * (0.40 - 0.34 * P + 0.34 * C + 0.80 * (0.5 - K) + 0.62 * (1.0 - F)
                               + 0.25 * pow(clamp(1.0 - S, 0.0, 1.0), 1.5));
        Wa *= smooth_(thr - 0.035, thr + 0.035, 1.0 - G);
    }
    return Wa;
}
"""

_WA = "#version 330 core\n" + _FIELDS + """
out vec4 frag;
void main() {
    ivec2 px = ivec2(gl_FragCoord.xy);
    float S = texelFetch(wet, px, 0).r;
    frag = vec4(S > 0.0 ? wetArea(px, S) : 0.0, 0.0, 0.0, 1.0);
}
"""

_BLUR = """
#version 330 core
uniform sampler2D src;
uniform ivec2 step;
uniform float sigma;
uniform int radius;
out vec4 frag;
void main() {
    ivec2 px = ivec2(gl_FragCoord.xy);
    ivec2 size = textureSize(src, 0);
    float acc = 0.0, wsum = 0.0;
    for (int i = -radius; i <= radius; ++i) {
        float w = exp(-0.5 * float(i * i) / (sigma * sigma));
        ivec2 q = clamp(px + step * i, ivec2(0), size - 1);
        acc += texelFetch(src, q, 0).r * w;
        wsum += w;
    }
    frag = vec4(acc / wsum, 0.0, 0.0, 1.0);
}
"""

_WASH = "#version 330 core\n" + _FIELDS + """
uniform sampler2D wa;
uniform sampler2D blur;
uniform sampler2D glaze;    // 1024 x 1: the pigment at each density (premultiplied)
uniform float edge;
uniform float grain;
uniform int heightOnly;     // 1: the pigment's density as white (an impasto layer's relief)
out vec4 frag;
void main() {
    ivec2 px = ivec2(gl_FragCoord.xy);
    vec2 w2 = texelFetch(wet, px, 0).rg;
    float S = w2.r, P = w2.g;
    float Wa = texelFetch(wa, px, 0).r;
    if (S <= 0.0 || Wa <= 0.0) { frag = vec4(0.0); return; }
    vec2 p = vec2(px);
    float G = field(grainTile, p, tooth, vec2(0.0));
    float B = field(bleedTile, p, cloud, seed);
    float B2 = field(bleedTile, p, cloud * 0.6, seed + vec2(97.0, 41.0));
    // wet edges: pigment drifted to the rim (the area minus its blur), pooled unevenly
    float rim = clamp(Wa - texelFetch(blur, px, 0).r, 0.0, 1.0) * 2.0;
    rim *= clamp(0.75 + 0.9 * B2, 0.15, 1.6);
    float d = P * ((1.0 - 0.38 * edge) + 2.4 * edge * rim);
    d *= 1.0 + grain * 1.5 * (0.5 - G);         // granulation: more in the tooth's valleys
    d *= 1.0 + 0.22 * wetness * B;              // a wet wash dries blotchy
    d *= mix(1.0, 0.55 + 0.75 * texelFetch(wet, px, 0).b, dryness);    // Dry: thin where a hair had little
    float dd = d * Wa;
    if (heightOnly == 1) { float a = clamp(dd, 0.0, 1.0); frag = vec4(a); return; }
    float idx = floor(clamp(dd * (float(STEPS) / D_MAX), 0.0, float(STEPS) - 1.0));
    frag = texture(glaze, vec2((idx + 0.5) / float(STEPS), 0.5));
}
""".replace("STEPS", str(STEPS)).replace("D_MAX", repr(D_MAX))


# -- the paper and the glaze as textures -----------------------------------------

_tiles = {}


def _tile_texture(kind):
    """brushes._paper_tile(kind) as a repeating R32F texture (made once)."""
    tex = _tiles.get(kind)
    if tex is not None:
        return tex
    from .brushes import _paper_tile
    tile = _paper_tile(kind)
    n = tile.shape[0]
    tex = QOpenGLTexture(QOpenGLTexture.Target2D)
    tex.setFormat(QOpenGLTexture.R32F)
    tex.setSize(n, n)
    tex.setMipLevels(1)
    tex.allocateStorage(QOpenGLTexture.Red, QOpenGLTexture.Float32)
    tex.setData(QOpenGLTexture.Red, QOpenGLTexture.Float32, np.ascontiguousarray(tile).tobytes())
    tex.setWrapMode(QOpenGLTexture.Repeat)
    tex.setMinMagFilters(QOpenGLTexture.Linear, QOpenGLTexture.Linear)
    _tiles[kind] = tex
    return tex


_glazes = {}


def _glaze_texture(table, key):
    """WaterStroke._glaze's table (STEPS x 4 BGRA bytes) as a texture, kept per colour."""
    tex = _glazes.get(key)
    if tex is not None:
        return tex
    tex = QOpenGLTexture(QOpenGLTexture.Target2D)
    tex.setFormat(QOpenGLTexture.RGBA8_UNorm)
    tex.setSize(STEPS, 1)
    tex.setMipLevels(1)
    tex.allocateStorage()
    tex.setData(QOpenGLTexture.BGRA, QOpenGLTexture.UInt8, np.ascontiguousarray(table).tobytes())
    tex.setWrapMode(QOpenGLTexture.ClampToEdge)
    tex.setMinMagFilters(QOpenGLTexture.Nearest, QOpenGLTexture.Nearest)
    while len(_glazes) > 16:
        old = next(iter(_glazes))
        _glazes.pop(old).destroy()
    _glazes[key] = tex
    return tex


# -- the stroke -----------------------------------------------------------------

class GpuWaterStroke:
    is_water = True         # (main_window: a failure here turns the wash off, not the GPU brush)

    """A watercolour stroke on the card, for *layer* (a gpu_paint.GpuLayer:
    its size is the screen's). *texture*: the Watercolor tip (its .watercolor
    params; .water_masks when a tip's shape is the dab)."""

    def __init__(self, layer, texture, height=False, name='water'):
        self.layer = layer
        self.gpu = g = gp.shared()
        g.current()
        self.w, self.h = layer.width, layer.height
        self.texture = texture
        self.params = dict(getattr(texture, 'watercolor', None) or {})
        self.shaped = getattr(texture, 'water_masks', None) is not None
        self.height = height
        w, h = self.w, self.h
        self.wet = _pooled(name + '-wet', w, h, GL_RGBA16F)
        self.wa = _pooled(name + '-wa', w, h, GL_R16F)
        self.b1 = _pooled(name + '-b1', w, h, GL_R16F)
        self.b2 = _pooled(name + '-b2', w, h, GL_R16F)
        self.out = _pooled(name + '-out', w, h, gp.overlay_format())
        for fbo in (self.wet, self.wa, self.b1, self.b2, self.out):
            _nearest(g, fbo.texture())
            self._clear(fbo)
        self.model = None           # (WaterStroke's own state lives here)
        self.rgb = None
        self.radius = None
        self.view = None
        self.seed = (0.0, 0.0)
        self._bounds = None
        self._dirty = None
        self.sync = None
        self.done = False

    # -- the app's side -------------------------------------------------------

    @property
    def overlay_texture_id(self):
        return self.out.texture()

    @property
    def overlay_size(self):
        return self.w, self.h

    @property
    def overlay_fbo(self):
        return self.out

    def bounds(self):
        if self._bounds is None:
            return QRect()
        m = self.margin()
        return self._bounds.adjusted(-m, -m, m, m).intersected(QRect(0, 0, self.w, self.h))

    def _clear(self, fbo):
        f = self.gpu.f
        fbo.bind()
        f.glViewport(0, 0, fbo.width(), fbo.height())
        f.glDisable(gp.GL_SCISSOR_TEST)
        f.glClearColor(0, 0, 0, 0)
        f.glClear(gp.GL_COLOR_BUFFER_BIT)

    def _rim_sigma(self):
        r = self.radius or 4.0
        return max(1.0, r * (0.05 + 0.10 * self.params.get('wet', 0.5)))

    def margin(self):
        return int(3 * self._rim_sigma()) + 3

    def add(self, texture, stamps, view=None):
        """Lay *stamps* (picture coords) through *view* (picture -> layer px).
        Returns the layer QRect that changed (the rim around it included)."""
        from .brushes import _water_rgb
        g = self.gpu
        g.current()
        f = g.f
        self.params = dict(getattr(texture, 'watercolor', None) or self.params)
        view = QTransform(view) if view is not None else QTransform()
        self.view = view
        scale = math.sqrt(abs(view.determinant())) or 1.0
        prog = _prog(g, 'water-dab', _DAB)
        tex = None
        if self.shaped:
            _t, tex, _longest = g.tip(texture)
        box_all = None
        f.glEnable(gp.GL_BLEND)
        f.glBlendEquation(GL_MAX)
        try:
            for stamp in stamps:
                x, y, size, _angle, opacity, rgb = stamp[:6]
                R = size * scale / 2.0
                if R < 0.3 or opacity <= 0:
                    continue
                if self.rgb is None:
                    self.rgb = _water_rgb(rgb)
                    self.radius = R
                    self._last = None       # the dab before (layer px): the stroke's direction
                    self._across = (0.0, 0.0)
                    self._travel = 0.0      # how far the brush has gone, in its own widths
                    h = (int(x * 73856093) ^ int(y * 19349663)) & 0xFFFF
                    self.seed = (h % 251 * 1.7, (h // 251) % 251 * 2.3)
                cx = view.m11() * x + view.m21() * y + view.dx()
                cy = view.m12() * x + view.m22() * y + view.dy()
                last = getattr(self, '_last', None)
                if last is not None:
                    dx, dy = cx - last[0], cy - last[1]
                    step = math.hypot(dx, dy)
                    if step > 0.5:
                        # (turned slowly: a jittery pen does not shake the hairs about)
                        ax, ay = self._across
                        nx, ny = -dy / step, dx / step
                        if ax or ay:
                            if ax * nx + ay * ny < 0:
                                nx, ny = -nx, -ny
                            nx, ny = ax + 0.35 * (nx - ax), ay + 0.35 * (ny - ay)
                            n = math.hypot(nx, ny) or 1.0
                            nx, ny = nx / n, ny / n
                        self._across = (nx, ny)
                        self._travel = getattr(self, '_travel', 0.0) + step / max(2.0 * R, 1.0)
                        self._last = (cx, cy)
                else:
                    self._last = (cx, cy)
                # (the brush is dry after about RUN_OUT of its widths)
                fresh = max(0.0, 1.0 - getattr(self, '_travel', 0.0) / RUN_OUT)
                uniforms = {'mode': 0, 'centre': (cx, cy), 'R': R, 'opacity': float(opacity), 'tipLod': 0.0,
                            'qx': (0.0, 0.0, 0.0), 'qy': (0.0, 0.0, 0.0),
                            'across': getattr(self, '_across', (0.0, 0.0)),
                            'hairSeed': float(self.seed[0]), 'fresh': fresh}
                textures = {}
                if self.shaped and tex is not None:
                    level = texture.level(size * scale)
                    image = texture._levels[level]
                    m = brush_matrix(stamp, image, view)
                    inv, ok = m.inverted()
                    if not ok:
                        continue
                    t = inv * QTransform.fromScale(1.0 / image.width(), 1.0 / image.height())
                    uniforms.update(mode=1, tipLod=float(level), qx=(t.m11(), t.m21(), t.dx()),
                                    qy=(t.m12(), t.m22(), t.dy()))
                    textures['tip'] = tex.textureId()
                    box = m.mapRect(QRectF(0, 0, image.width(), image.height())).toAlignedRect()
                    box = box.adjusted(-1, -1, 2, 2)
                else:
                    box = QRect(int(cx - R) - 1, int(cy - R) - 1, 0, 0)
                    box.setRight(int(cx + R) + 2)
                    box.setBottom(int(cy + R) + 2)
                box = box.intersected(QRect(0, 0, self.w, self.h))
                if box.isEmpty():
                    continue
                _pass_blend(g, prog, self.wet, (box.x(), box.y(), box.width(), box.height()), textures, uniforms)
                box_all = box if box_all is None else box_all.united(box)
        finally:
            f.glBlendEquation(GL_FUNC_ADD)
            f.glDisable(gp.GL_BLEND)
        if box_all is None:
            return None
        self._bounds = box_all if self._bounds is None else self._bounds.united(box_all)
        self._dirty = box_all if self._dirty is None else self._dirty.united(box_all)
        m = self.margin()
        return box_all.adjusted(-m, -m, m, m).intersected(QRect(0, 0, self.w, self.h))

    def _field_uniforms(self):
        inv, ok = self.view.inverted()
        if not ok:
            inv = QTransform()
        p = self.params
        paper = p.get('paper', .4)
        scale = math.sqrt(abs(self.view.determinant())) or 1.0
        tooth = (0.7 + 2.6 * paper) / 2.0
        cloud = max(0.25, (self.radius or 8.0) / scale * 0.8 / 64.0)
        return {'ix': (inv.m11(), inv.m21(), inv.dx()), 'iy': (inv.m12(), inv.m22(), inv.dy()),
                'tooth': tooth, 'cloud': cloud, 'seed': self.seed,
                'wetness': p.get('wet', .55), 'bleed': p.get('bleed', .4),
                'dryness': p.get('dry', 0.0)}

    def preview(self):
        """The wash laid again where the dabs since the last preview reached
        (and the rim round it). Returns the layer QRect redrawn, or None."""
        g = self.gpu
        g.current()
        if self._dirty is None or self.rgb is None:
            return None
        whole = QRect(0, 0, self.w, self.h)
        m = self.margin()
        W = self._dirty.adjusted(-m, -m, m, m).intersected(whole)      # written
        C = W.adjusted(-m, -m, m, m).intersected(whole)                 # worked out (the blur reads it)
        self._dirty = None
        if W.isEmpty():
            return None
        fields = self._field_uniforms()
        tiles = {'wet': self.wet.texture(), 'grainTile': _tile_texture('grain').textureId(),
                 'bleedTile': _tile_texture('bleed').textureId()}
        vp = lambda r: (r.x(), r.y(), r.width(), r.height())
        _pass(g, _prog(g, 'water-wa', _WA), self.wa, vp(C), tiles, fields)
        sigma = self._rim_sigma()
        radius = int(math.ceil(3.0 * sigma))
        blur = _prog(g, 'water-blur', _BLUR)
        _pass(g, blur, self.b1, vp(C), {'src': self.wa.texture()},
              {'step': (1, 0), 'sigma': sigma, 'radius': radius})
        _pass(g, blur, self.b2, vp(W), {'src': self.b1.texture()},
              {'step': (0, 1), 'sigma': sigma, 'radius': radius})
        glaze = self._glaze()
        p = self.params
        _pass(g, _prog(g, 'water-wash', _WASH), self.out, vp(W),
              dict(tiles, wa=self.wa.texture(), blur=self.b2.texture(), glaze=glaze.textureId()),
              dict(fields, edge=p.get('edge', .6), grain=p.get('grain', .45),
                   heightOnly=1 if self.height else 0))
        # the canvas window draws `out` from its own context: it waits on the
        # card for these draws (wait), the CPU goes on
        self.sync = g.fence()
        g.f.glFlush()
        if self.sync is None:
            g.f.glFinish()
        return W

    def wait(self):
        """In the context about to draw the overlay: wait (on the card) for the last preview."""
        s, self.sync = self.sync, None
        if s is not None:
            self.gpu.wait_gpu(s)

    def _glaze(self):
        from .brushes import WaterStroke
        key = (self.rgb, self.params.get('body'))
        tex = _glazes.get(key)
        if tex is not None:
            return tex
        model = WaterStroke(QRect(0, 0, 1, 1))
        model.rgb = self.rgb
        model.params = self.params
        return _glaze_texture(model._glaze(), key)

    def read_overlay(self, rect):
        out = QImage(max(1, rect.width()), max(1, rect.height()), QImage.Format_ARGB32_Premultiplied)
        if rect.isEmpty():
            out.fill(0)
            return out
        g = self.gpu
        g.current()
        return gp.read_pixels(g.f, self.out, rect)      # (16 bits a channel when the overlay is)

    def cancel(self):
        self.gpu.current()
        if self.sync is not None:
            self.gpu.delete_sync(self.sync)
            self.sync = None
        self.done = True

    commit = cancel         # (the app reads the overlay back and lays it itself)


def _pass_blend(g, prog, target, viewport, textures, uniforms):
    """drag_gl._pass, but with blending left as set (GL_MAX for the dabs)."""
    f = g.f
    target.bind()
    f.glViewport(*viewport)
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


class _Box:
    """A layer-like size for render(): width / height only."""
    def __init__(self, w, h):
        self.width, self.height = w, h


def render(texture, stamps, view, size, height=False):
    """The whole wash of *stamps* through *view* (picture -> device px) on a
    device of *size* (w, h): a premultiplied ARGB32 QImage, or None when the
    card cannot. For paint_stamps' relays (a zoom, an export) and an impasto
    layer's relief (*height*: the density as white)."""
    if _failed:
        return None
    try:
        w, h = size
        stroke = GpuWaterStroke(_Box(max(1, w), max(1, h)), texture, height=height, name='water-again')
        stroke.add(texture, stamps, view)
        box = stroke.bounds()
        if box.isEmpty():
            stroke.cancel()
            return None
        stroke.preview()
        image = stroke.read_overlay(box)
        stroke.cancel()
        if box.topLeft() != QRect(0, 0, w, h).topLeft() or box.size() != QRect(0, 0, w, h).size():
            full = QImage(w, h, image.format())
            full.fill(0)
            from PySide6.QtGui import QPainter
            p = QPainter(full)
            p.setCompositionMode(QPainter.CompositionMode_Source)
            p.drawImage(box.topLeft(), image)
            p.end()
            return full
        return image
    except Exception as e:
        failed(e)
        return None
