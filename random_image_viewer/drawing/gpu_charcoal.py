"""✏ Charcoal on the graphics card - the only place it is laid.

Charcoal is a dry, crumbly stick dragged over paper: it catches on the
paper's raised grain first and only fills the valleys when pressed hard;
its edge is ragged; going over the same spot in one stroke adds little
(the peaks are already black). So:

* `cov` (RGBA16F): the dabs under GL_MAX - R how far the stick reached
  (its shape, edge feathered and torn by the paper), G how hard it was
  pressed there (opacity x pressure);
* `out` (RGBA8): the charcoal, premultiplied - a pressure threshold
  against the paper's height: light, only the peaks; harder, deeper. The
  GPU canvas draws this texture straight (main_window._gpu_overlay); read
  back once when the pen lifts.

The paper is gpu_water's: brushes._paper_tile('grain') in picture
coordinates, so the same sheet lies under charcoal and watercolour and
every stroke catches on the same peaks. The stick: a round point (Stick
0) to the side of a stick dragged flat (100) - a wide, thin bar turned
as the tip's angle says (Angle: follow the stroke - across it).

✎ The pencil and ✒ ink are laid here too (the tip's .charcoal['kind']: 0
charcoal, 1 pencil, 2 ink): the pencil the same threshold against the
paper, finer and paler (its lead's hardness); ink a crisp, opaque edge
anti-aliased from B (how far inside the nearest dab, px), darker at the
rim it dried to, its outline crept into the fibres (Bleed), skipping the
valleys under a light touch (Dry). A (the dab's opacity) its strength.

There is no CPU charcoal: relays (a zoom, undo, an export, an impasto
layer's relief) go through render() too. GpuCharcoalStroke has
GpuFlatStroke's face (add / preview / bounds / read_overlay / cancel / wait).
"""

import math

from PySide6.QtCore import QRect, QRectF
from PySide6.QtGui import QImage, QTransform

from . import gpu_paint as gp
from .drag_gl import _nearest, _pooled, _prog, _pass
from .gpu_water import _pass_blend, _tile_texture, _Box, GL_RGBA16F, GL_MAX, GL_FUNC_ADD

_failed = False


def available():
    return not _failed


def failed(error):
    global _failed
    if not _failed:
        print(f"✏ charcoal on the graphics card off: {error!r}")
    _failed = True


_PAPER = """
uniform sampler2D grainTile;
uniform vec3 ix;            // layer px -> picture x (the view undone)
uniform vec3 iy;
uniform float tooth;        // picture px a grain tile px
const float TILE = 256.0;
vec2 pic(vec2 p) { vec3 q = vec3(p, 1.0); return vec2(dot(ix, q), dot(iy, q)); }
float paper(vec2 p, float px, vec2 shift) {
    return texture(grainTile, (pic(p) / px + shift + 0.5) / TILE).r;
}
float smooth_(float e0, float e1, float x) {
    float t = clamp((x - e0) / max(e1 - e0, 1e-6), 0.0, 1.0);
    return t * t * (3.0 - 2.0 * t);
}
"""

# a dab: the stick's footprint (R) and how hard it pressed (G), under GL_MAX
_DAB = "#version 330 core\n" + _PAPER + """
uniform vec2 centre;
uniform float R;            // the stick's half length, layer px
uniform float thin;         // its half width as a share of R (1: round)
uniform vec2 axis;          // along the stick (unit)
uniform float press;        // opacity x pressure
uniform float ragged;       // how torn its edge is
uniform float tornAt;       // ... at what paper scale (x tooth)
uniform float ramp;         // the feathered edge, a share of R
uniform float opacity;
out vec4 frag;
void main() {
    vec2 p = gl_FragCoord.xy;
    vec2 d = p - centre;
    float u = dot(d, axis) / R;
    float v = dot(d, vec2(-axis.y, axis.x)) / (R * thin);
    float r = length(vec2(u, v));
    // the edge torn by the paper (coarse) - a stick crumbles, it is no disc
    r += ragged * (paper(p, tooth * tornAt, vec2(31.0, 17.0)) - 0.5);
    float shape = clamp((1.0 - r) / ramp, 0.0, 1.0);
    float inside = max(0.0, (1.0 - r) * R * thin + 1.0);      // px inside the edge, +1 (B)
    frag = vec4(shape, press * shape, inside, r < 1.0 + 0.5 / max(R * thin, 1.0) ? opacity : 0.0);
}
"""

_CHAR = "#version 330 core\n" + _PAPER + """
uniform sampler2D cov;
uniform vec3 rgb;
uniform float grain;        // 0..1: how much of the paper shows through
uniform int heightOnly;     // 1: the charcoal as white (an impasto layer's relief)
uniform int kind;           // 0 charcoal, 1 pencil, 2 ink
uniform float hard;         // pencil: its lead, 0 soft .. 1 hard
uniform float rim;          // ink: pooled at the dried edge
uniform float dry;          // ink: a light touch skips the valleys
out vec4 frag;
void main() {
    ivec2 px = ivec2(gl_FragCoord.xy);
    vec4 c4 = texelFetch(cov, px, 0);
    vec2 c = c4.rg;
    if (c.r <= 0.0 && c4.b <= 0.0) { frag = vec4(0.0); return; }
    vec2 p = vec2(px);
    float h = 0.72 * paper(p, tooth, vec2(0.0)) + 0.28 * paper(p, tooth * 0.37, vec2(113.0, 59.0));
    float s = c.g;
    float a;
    if (kind == 2) {
        // ink: a crisp edge (B: px inside, +1), as strong as the dab's opacity
        float d = c4.b - 1.0;
        a = clamp(d + 0.5, 0.0, 1.0) * c4.a;
        // dried: pooled at the rim, the middle paler
        a *= mix(1.0, 1.0 - 0.22 * rim, smooth_(1.0, 2.5 + 7.0 * rim, d));
        // a dry pen: a light touch only on the peaks
        float gap = dry * (1.2 - 1.1 * clamp(s, 0.0, 1.0)) - 0.12;
        if (gap > 0.0) a *= smooth_(gap - 0.06, gap + 0.06, h);
    } else if (kind == 1) {
        // pencil: graphite on the grain, finer; the hard lead pale and grainy
        float reach = s * (0.95 - 0.45 * grain) * (1.0 - 0.3 * hard);
        float soft = 0.04 + 0.14 * (1.0 - grain);
        a = smooth_(1.0 - reach - soft, 1.0 - reach + soft, h);
        a *= smooth_(0.0, 0.35, c.r);
        a *= (0.3 + 0.65 * (1.0 - hard)) * (0.55 + 0.45 * clamp(s * 1.2, 0.0, 1.0));
        a *= 0.92 + 0.16 * paper(p, tooth * 0.21, vec2(7.0, 211.0));
    } else {
        // light: only the peaks take it; pressed: down into the valleys
        float reach = s * (1.05 - 0.4 * grain);         // (pressed hard, the deepest valleys still show)
        float soft = 0.05 + 0.22 * (1.0 - grain);
        a = smooth_(1.0 - reach - soft, 1.0 - reach + soft, h);
        a *= smooth_(0.0, 0.45, c.r);                       // the stick's feathered edge
        a *= 0.55 + 0.45 * clamp(s * 1.3, 0.0, 1.0);        // a light touch is grey, not black
        // crumbs: a few specks darker or missing
        a *= 0.82 + 0.36 * paper(p, tooth * 0.21, vec2(7.0, 211.0));
    }
    a = clamp(a, 0.0, 1.0);
    if (heightOnly == 1) { frag = vec4(a * 0.5); return; }
    frag = vec4(rgb * a, a);
}
"""


class GpuCharcoalStroke:
    is_charcoal = True      # (main_window: a failure here turns charcoal off, not the GPU brush)

    """A charcoal stroke on the card, for *layer* (a gpu_paint.GpuLayer or a
    _Box: only its size counts). *texture*: the Charcoal tip (.charcoal)."""

    def __init__(self, layer, texture, height=False, name='charcoal'):
        self.layer = layer
        self.gpu = g = gp.shared()
        g.current()
        self.w, self.h = layer.width, layer.height
        self.params = dict(getattr(texture, 'charcoal', None) or {})
        self.height = height
        self.cov = _pooled(name + '-cov', self.w, self.h, GL_RGBA16F)
        self.out = _pooled(name + '-out', self.w, self.h, gp.GL_RGBA8)
        for fbo in (self.cov, self.out):
            _nearest(g, fbo.texture())
            self._clear(fbo)
        self.rgb = None
        self.view = None
        self._bounds = None
        self._dirty = None
        self.sync = None
        self.done = False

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
        return QRect() if self._bounds is None else QRect(self._bounds)

    def _clear(self, fbo):
        f = self.gpu.f
        fbo.bind()
        f.glViewport(0, 0, fbo.width(), fbo.height())
        f.glDisable(gp.GL_SCISSOR_TEST)
        f.glClearColor(0, 0, 0, 0)
        f.glClear(gp.GL_COLOR_BUFFER_BIT)

    def _paper_uniforms(self):
        inv, ok = (self.view or QTransform()).inverted()
        if not ok:
            inv = QTransform()
        paper = self.params.get('paper', 0.45)
        return {'ix': (inv.m11(), inv.m21(), inv.dx()), 'iy': (inv.m12(), inv.m22(), inv.dy()),
                'tooth': (0.5 + 2.2 * paper) / 2.0}

    def add(self, texture, stamps, view=None):
        """Lay *stamps* (picture coords) through *view* (picture -> layer px).
        Returns the layer QRect that changed."""
        g = self.gpu
        g.current()
        f = g.f
        self.params = dict(getattr(texture, 'charcoal', None) or self.params)
        view = QTransform(view) if view is not None else QTransform()
        self.view = view
        scale = math.sqrt(abs(view.determinant())) or 1.0
        kind = int(self.params.get('kind', 0))
        grain = self.params.get('grain', 0.6)
        if kind == 2:       # ✒ ink: a round nib, its edge crept into the fibres per px, not per size
            thin, ragged, torn, ramp = 1.0, 0.0, 0.8, 0.28
        elif kind == 1:     # ✎ the pencil: its point or its side; a clean edge
            thin, ragged, torn, ramp = max(0.2, 1.0 - 0.8 * self.params.get('tilt', 0.0)), 0.05 + 0.08 * grain, 1.3, 0.2
        else:
            thin, ragged, torn, ramp = max(0.12, 1.0 - 0.85 * self.params.get('stick', 0.3)), 0.18 + 0.25 * grain, 3.1, 0.28
        bleed = self.params.get('bleed', 0.0)
        prog = _prog(g, 'charcoal-dab', _DAB)
        base = dict(self._paper_uniforms(), thin=thin, ragged=ragged, tornAt=torn, ramp=ramp)
        tiles = {'grainTile': _tile_texture('grain').textureId()}
        box_all = None
        whole = QRect(0, 0, self.w, self.h)
        f.glEnable(gp.GL_BLEND)
        f.glBlendEquation(GL_MAX)
        try:
            for stamp in stamps:
                x, y, size, angle, opacity, rgb = stamp[:6]
                pressure = float(stamp[6]) if len(stamp) > 6 and stamp[6] is not None else 1.0
                R = size * scale / 2.0
                if R < 0.3 or opacity <= 0:
                    continue
                if self.rgb is None:
                    self.rgb = (((rgb >> 16) & 255) / 255.0, ((rgb >> 8) & 255) / 255.0, (rgb & 255) / 255.0)
                cx = view.m11() * x + view.m21() * y + view.dx()
                cy = view.m12() * x + view.m22() * y + view.dy()
                # the stamp's angle through the view (a turned / flipped view turns the stick too)
                # (the stick lies across the tip's angle: with Angle following the
                # stroke, its side is dragged broadside - a wide bar)
                ca, sa = -math.sin(angle), math.cos(angle)
                ax = view.m11() * ca + view.m21() * sa
                ay = view.m12() * ca + view.m22() * sa
                n = math.hypot(ax, ay) or 1.0
                press = min(1.0, float(opacity)) * (0.3 + 0.7 * max(0.0, min(1.0, pressure)))
                reach = int(R * 1.4) + 2
                box = QRect(int(cx) - reach, int(cy) - reach, 2 * reach + 1, 2 * reach + 1).intersected(whole)
                if box.isEmpty():
                    continue
                extra = {'opacity': min(1.0, float(opacity))}
                if kind == 2:
                    extra['ragged'] = bleed * min(0.8, 9.0 / R)     # (up to ~4 px of fibres)
                _pass_blend(g, prog, self.cov, (box.x(), box.y(), box.width(), box.height()), tiles,
                            dict(base, centre=(cx, cy), R=R, axis=(ax / n, ay / n), press=press, **extra))
                box_all = box if box_all is None else box_all.united(box)
        finally:
            f.glBlendEquation(GL_FUNC_ADD)
            f.glDisable(gp.GL_BLEND)
        if box_all is None:
            return None
        self._bounds = box_all if self._bounds is None else self._bounds.united(box_all)
        self._dirty = box_all if self._dirty is None else self._dirty.united(box_all)
        return box_all

    def preview(self):
        """The charcoal laid again where the dabs since the last preview
        reached. Returns the layer QRect redrawn, or None."""
        g = self.gpu
        g.current()
        if self._dirty is None or self.rgb is None:
            return None
        W, self._dirty = self._dirty, None
        _pass(g, _prog(g, 'charcoal-out', _CHAR), self.out, (W.x(), W.y(), W.width(), W.height()),
              {'cov': self.cov.texture(), 'grainTile': _tile_texture('grain').textureId()},
              dict(self._paper_uniforms(), rgb=self.rgb, grain=self.params.get('grain', 0.6),
                   heightOnly=1 if self.height else 0, kind=int(self.params.get('kind', 0)),
                   hard=self.params.get('hard', 0.4), rim=self.params.get('rim', 0.3),
                   dry=self.params.get('dry', 0.0)))
        self.sync = g.fence()
        g.f.glFlush()
        if self.sync is None:
            g.f.glFinish()
        return W

    def wait(self):
        s, self.sync = self.sync, None
        if s is not None:
            self.gpu.wait_gpu(s)

    def read_overlay(self, rect):
        out = QImage(max(1, rect.width()), max(1, rect.height()), QImage.Format_ARGB32_Premultiplied)
        if rect.isEmpty():
            out.fill(0)
            return out
        g = self.gpu
        g.current()
        self.out.bind()
        f = g.f
        f.glPixelStorei(gp.GL_PACK_ALIGNMENT, 4)
        f.glPixelStorei(gp.GL_PACK_ROW_LENGTH, out.bytesPerLine() // 4)
        f.glReadPixels(rect.x(), rect.y(), rect.width(), rect.height(), gp.GL_BGRA, gp.GL_UNSIGNED_BYTE,
                       out.bits())
        f.glPixelStorei(gp.GL_PACK_ROW_LENGTH, 0)
        return out

    def cancel(self):
        self.gpu.current()
        if self.sync is not None:
            self.gpu.delete_sync(self.sync)
            self.sync = None
        self.done = True

    commit = cancel         # (the app reads the overlay back and lays it itself)


def render(texture, stamps, view, size, height=False):
    """The whole charcoal stroke of *stamps* through *view* (picture ->
    device px) on a device of *size* (w, h): a premultiplied ARGB32 QImage
    of that size, or None when the card cannot."""
    if _failed:
        return None
    try:
        w, h = max(1, size[0]), max(1, size[1])
        stroke = GpuCharcoalStroke(_Box(w, h), texture, height=height, name='charcoal-again')
        stroke.add(texture, stamps, view)
        box = stroke.bounds()
        if box.isEmpty():
            stroke.cancel()
            return None
        stroke.preview()
        image = stroke.read_overlay(box)
        stroke.cancel()
        if box != QRect(0, 0, w, h):
            full = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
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
