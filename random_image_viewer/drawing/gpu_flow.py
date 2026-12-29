"""🌊 Wet paint that goes on moving: a small flow simulation on the graphics card.

After the pen lifts on a wet canvas, the stroke's paint (and its bleed) is
not laid at once: it goes into three layer-sized fields here and is stepped
~30 times a second until the water is gone, the canvas showing `out` as it
goes (main_window._flow_*):

  M   the pigment still afloat (premultiplied RGBA16F) - it moves;
  F   the pigment the paper has taken (premultiplied RGBA16F) - it stays;
  W   the water (R of an RGBA16F) - what makes M move.

A step (three passes, then `out` = F + M for the canvas) - a trade between
neighbours, so no paint is made or lost (only what the water takes as it dries):
  * the water runs downhill: each texel sends a share of its water, and of
    the pigment afloat in it, to the one further down the tilt - more where
    it stands deeper; dry paper holds it back until enough has gathered, so
    it collects along a wash's lower edge and breaks out in drops that run;
  * pressure: it also goes down the slope of its own surface, to the lower
    neighbour - the wet patch grows a little past the stroke and stops;
  * afloat pigment evens out between wet neighbours (wet into wet);
  * a share of it settles each step - more as the water goes - and a trail
    is left where it ran;
  * the water dries (exponentially, `tau` seconds).

A simple solver: the pressure is the water's own depth, no velocity is kept
from step to step (so no waves or back-runs). It reads as watercolour that
runs when the sheet is tilted and stops where it dries, at the cost of a few
full-screen passes a step.
"""

import math

from PySide6.QtCore import QRect
from PySide6.QtGui import QImage

from random_image_viewer.drawing import gpu_paint as gp
from random_image_viewer.drawing.gpu_wet import _VERT, _fbo, _draw, _linear

# The paper under it, worked out once (a texture: four noises a texel a pass
# would cost more than the flow itself): r its relief, g how readily its
# fibres pass water, b where a run may leave the stroke (the lanes, stretched
# along the tilt), a its tooth.
_PAPER = """
#version 330 core
in vec2 uv;
uniform vec2 px;
uniform vec2 dir;           // down the tilt
uniform int radial;         // 1: it runs out from `centre` instead
uniform vec2 centre;        // ... in texels
uniform float ringPx;       // ... its lanes as wide as lanePx this far out
uniform float lanePx;       // how wide a run is
uniform float laneOpen;     // the share of the lower edge that lets a run out
uniform float seed;
out vec4 frag;
float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7)) + seed) * 43758.5453); }
float noise(vec2 p) {
    vec2 i = floor(p), f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), f.x), f.y);
}
void main() {
    vec2 q = uv / px;
    vec2 across = vec2(-dir.y, dir.x);
    float along = dot(q, dir);
    float side = dot(q, across);
    if (radial == 1) {
        vec2 c = q - centre;
        along = length(c);
        side = atan(c.y, c.x) * ringPx;
    }
    // b: how hard the dry sheet is to wet here, 0..1 - its sizing is never even: patches a
    // drop's width across, and finer ones in them. Where it is easy a bead breaks out first.
    // (It was a pattern of lanes the runs had to keep to: a comb of ruled threads. Now the
    // water finds its own way - see `need` in _COMMON.)
    float hard = 0.55 * noise(q / (lanePx * 1.6) + 5.0) + 0.30 * noise(q / (lanePx * 0.55) + 31.0)
               + 0.15 * noise(q / 4.0 + 57.0);
    frag = vec4(noise(q / 5.0) * 0.6 + noise(q / 21.0 + 3.0) * 0.4,
                noise(q / 4.0) * (0.5 + noise(q / 19.0 + 7.0)) / 1.5,
                hard,
                noise(q / 3.0));
}
"""

_COMMON = """
#version 330 core
in vec2 uv;
uniform sampler2D M;        // afloat
uniform sampler2D W;        // water (r), and where the stroke was laid (g)
uniform sampler2D P;        // the paper: see _PAPER
uniform sampler2D B;        // the water, blurred a drop's width: how much stands round a place
uniform float wetGive;      // the share of its free water a texel gives a dry neighbour it wets
uniform vec2 px;            // one texel
uniform float spread;       // wet into wet: the share two wet neighbours trade a pass
uniform float settle;       // share of the afloat pigment settling a pass
uniform float dry;          // the water kept a pass
uniform float reachPx;      // how far the water reaches a pass, px
uniform float press;        // the share of its water a texel sends down a unit of slope
uniform float give;         // ... and the most of it one neighbour takes a pass
uniform float soak;         // the slope too slight to move it (the paper holds that much)
uniform float creep;        // how readily water enters dry paper, of how it moves in wet
uniform float carry;        // the pigment going with that water
uniform float paperK;       // the paper's relief, in units of water
uniform vec2 hop;           // one hop down the tilt, in whole texels
uniform float rate;         // the share going down it at full water
uniform float keep;         // the water the paper keeps for itself: only what is over it runs
uniform float carryRun;     // the pigment going with the water that runs
uniform float carryIn;      // ... and with the water moving inside the stroke
uniform float trail;        // how much sooner pigment settles out of the stroke than in it
uniform float heap;         // the most water that stands in one place
uniform float feed;         // the share of what it gives a run that the stroke's edge loses
uniform float contact;      // the water that must stand at its edge before it wets dry paper
uniform float uneven;       // ... how much that differs from place to place (the paper's `hard`)
uniform float grav;         // ... and how much less it takes straight down the tilt (more, up it)
uniform float slope;        // the tilt as a slope of the water's surface, a reach along it
uniform float seep;         // how much slower water goes down the tilt inside the stroke
uniform vec2 down;          // down the tilt, a unit vector
uniform int radial;         // 1: the tilt runs out from `centre`
uniform vec2 centre;        // ... in texels
uniform float hopLen;       // ... a hop's length there
// one hop down the tilt from *at*, in uv
vec2 hopAt(vec2 at) {
    if (radial == 0) return hop * px;
    vec2 c = at / px - centre;
    float r = length(c);
    if (r < 1.0) return vec2(0.0);
    vec2 h = round(c / r * hopLen);
    return (h == vec2(0.0) ? round(c / r) : h) * px;
}
uniform float rich;         // how much denser than the wash a run leaves it
out vec4 frag;
// down the tilt at *at*: one way everywhere, or out from the centre
vec2 downAt(vec2 at) {
    if (radial == 0) return down;
    vec2 c = at / px - centre;
    float r = length(c);
    return r < 1.0 ? vec2(0.0) : c / r;
}
// Water is held together by its skin. Paper already wet takes it freely; DRY
// paper is wetted only where enough water stands ROUND the edge - not at the one
// texel but over a drop's width (*round*: B, the water blurred that wide). That
// is what a skin does: a thread of water cannot push on, a bead can. How much it
// takes is `contact`, more or less by how the sheet is there (*hard*: P.b), and
// less the more nearly the way is straight down the tilt (*along*: 1 down it, 0
// across, -1 up). So a wash on a tilted sheet seeps down inside itself and
// gathers along its lower edge as a bead; where the bead stands deepest over the
// easiest paper it breaks out, as wide as a drop, and the run draws the bead
// beside it down with it - a drop here, another further along, not a curtain and
// not a comb. The drop's head goes on while enough water comes down its track
// behind it; when that thins it stops, round, where it is. Behind it a film
// stays (`keep`) that the next water runs down freely.
float wets(float round, float hard, float along) {
    float need = contact * (1.0 + uneven * (hard - 0.5)) - grav * along;
    return smoothstep(need, need + 0.10, round);
}
// The tilt: the share of its water a texel sends on to the one `hop` further
// down the slope this pass - of what stands there over what the paper keeps,
// and only to paper already wet (dry paper is wetted a texel at a time, by its
// neighbours - `wets`: a hop onto it laid a dotted line).
// *inside*: both ends in the stroke - there the paper and the paint hold it, and it
// only seeps down (`seep` of the rate): the bead along the lower edge builds over a
// second or two, slowly enough for a run that has broken out to draw it down beside
// itself before it breaks out there too. Down a run's own wet track it goes at once.
float sent(float w, float wTo, float inside) {
    float over = w - keep;
    if (rate <= 0.0 || over <= 0.0 || wTo <= 0.03) return 0.0;
    // (0.4 at most: with the 8 x give of the pressure, never more than it has)
    return clamp(rate * mix(1.0, seep, inside) * over * (0.35 + 0.65 * over) / w, 0.0, 0.4);
}
// Pressure, wet into wet and the tilt, as a trade between neighbours: water
// stands higher where there is more of it and a share goes down the slope of
// its surface (the paper's relief under it) to the neighbour standing lower,
// with a share of the pigment afloat. What one gives the other takes - none
// is made (read from upstream instead, a dry texel would COPY the wet one's
// paint: a stroke swelling into a dark disc). Dry paper takes it slowly and
// below `soak` it stays: the wet patch creeps a little past the stroke.
// (Whole texels throughout: read between two, what one gives is not what
// the other gets, and paint goes missing.)
void traded(vec2 at, out vec4 m, out float w) {
    vec4 here = texture(W, at);
    vec4 paper = texture(P, at);
    float w0 = here.r;
    float h0 = w0 + paperK * paper.r;
#ifdef PIGMENT
    vec4 m0 = texture(M, at);
    m = m0;
#else
    m = vec4(0.0);
#endif
    w = w0;
    vec2 dn = downAt(at);
    // (only what stands over the paper's own film moves)
    float free0 = max(w0 - keep, 0.0) / max(w0, 1e-4);
    float round0 = texture(B, at).r;
    for (int i = 0; i < 8; ++i) {
        float a = 0.7853982 * float(i);
        vec2 od = vec2(cos(a), sin(a));
        float along = dot(od, dn);
        // -- between wet neighbours, a reach apart: the water's surface evens out,
        //    the tilt in it (this is what draws a bead along to where a run has left it)
        // (straight across and up and down an odd count of texels, cornerwise as it comes:
        // all even, and the sheet falls into four that never trade - it showed as a hatch)
        vec2 o = ((i & 1) == 0 ? od * (2.0 * floor(reachPx * 0.5) + 1.0) : round(od * reachPx)) * px;
        vec4 there = texture(P, at + o);
        float w1 = texture(W, at + o).r;
        float dh = h0 - (w1 + paperK * there.r) + slope * along;
        // the paper's fibres between the two: readily here, hardly there
        float fibre = 0.3 + 1.05 * texture(P, at + o * 0.5).g;
        float gone = clamp((dh - soak) * press, 0.0, 1.0) * give * fibre * step(0.03, w1) * free0;
        float come = clamp((-dh - soak) * press, 0.0, 1.0) * give * fibre * step(0.03, w0)
            * max(w1 - keep, 0.0) / max(w1, 1e-4);
        w += w1 * come - w0 * gone;
#ifdef PIGMENT
        vec4 m1 = texture(M, at + o);
        m += (m1 * come - m0 * gone) * carry;
        // (deep water mixes more: what gathers along the lower edge spreads back up into a band)
        // (bounded: with the evening below, never more traded away than is there)
        m += (m1 - m0) * min(spread * min(min(w0, w1), 2.5) * 0.125, 0.07);
#endif
        // -- onto DRY paper, the next texel: only where a drop's worth stands round the edge
        vec2 n1 = round(od) * px;
        float wn = texture(W, at + n1).r;
        float out1 = wn > 0.03 ? 0.0 : wets(round0, texture(P, at + n1).b, along) * wetGive * free0;
        float in1 = w0 > 0.03 ? 0.0 : wets(texture(B, at + n1).r, paper.b, -along) * wetGive
            * max(wn - keep, 0.0) / max(wn, 1e-4);
        w += wn * in1 - w0 * out1;
        // -- and where it stands deep, its skin evens it texel to texel (the trade a reach
        //    apart leaves the texels between to themselves: a bead came out hatched)
        float even = 0.03 * smoothstep(0.35, 1.1, min(w0, wn));
        w += (wn - w0) * even;
#ifdef PIGMENT
        vec4 mn = texture(M, at + n1);
        m += (mn * in1 - m0 * out1) * carryRun + (mn - m0) * even;
#endif
    }
    // ... and down the tilt: what this one sends on, what the one above sends it
    vec2 d = hopAt(at);
    float wu = texture(W, at - d).r;
    vec4 under = texture(W, at + d);
    float below = under.g;
    float gone = sent(w0, under.r, here.g * under.g);
    float come = sent(wu, w0, texture(W, at - d).g * here.g);
    w += wu * come - w0 * gone;
#ifdef PIGMENT
    // (inside the stroke the water runs through the paint more than with it: the
    // stroke stays as drawn, and less pigment heaps up along its lower edge)
    // Where a run leaves the stroke the edge gives it paint without losing as
    // much (`feed`): the one place paint is made, and on purpose - a run as
    // rich as the wash it comes from, which a true share of that one edge
    // texel could never colour. It is bounded: by the water, which is not made.
    // (and `rich`: the bead that gathers at the edge is denser than the wash)
    m += texture(M, at - d) * come * mix(carryRun * mix(1.0, rich, texture(W, at - d).g), carryIn, here.g)
       - m0 * gone * mix(carryRun * mix(1.0, feed, here.g), carryIn, below);
    m = max(m, vec4(0.0));
    // (where it heaps far past what the paper can show: scaled back whole - the half floats
    // it is kept in end at 65504 a channel, and paint heaped that high came out white)
    if (m.a > 6.0) m *= 6.0 / m.a;
#endif
    // (what heaps up where no lane lets it out soaks away: the paper takes it)
    w = clamp(w, 0.0, heap);
}
float taken(float w, float laid) {
    // the share settling this pass: slow while it is wet, most of it once dry -
    // and sooner out on the bare paper, which drinks a run as it passes (its trail)
    return clamp(settle * (1.0 + trail * (1.0 - laid)) + (1.0 - smoothstep(0.02, 0.25, w)) * 0.5, 0.0, 0.9);
}
"""

_STEP_M = _COMMON.replace('#version 330 core', '#version 330 core\n#define PIGMENT') + """
void main() {
    vec4 m; float w;
    traded(uv, m, w);
    frag = m * (1.0 - taken(w, texture(W, uv).g));
}
"""

_STEP_W = _COMMON + """
void main() {
    vec4 m; float w;
    traded(uv, m, w);
    w *= dry;
    frag = vec4(w < 0.004 ? 0.0 : w, texture(W, uv).g, 0.0, 1.0);
}
"""

# the water blurred a drop's width (two passes: across, then down)
_BLUR = """
#version 330 core
in vec2 uv;
uniform sampler2D src;
uniform vec2 stride;        // a tap's step, in uv
out vec4 frag;
void main() {
    float s = texture(src, uv).r * 0.2270;
    s += (texture(src, uv + stride * 1.0).r + texture(src, uv - stride * 1.0).r) * 0.1945;
    s += (texture(src, uv + stride * 2.0).r + texture(src, uv - stride * 2.0).r) * 0.1216;
    s += (texture(src, uv + stride * 3.0).r + texture(src, uv - stride * 3.0).r) * 0.0541;
    s += (texture(src, uv + stride * 4.0).r + texture(src, uv - stride * 4.0).r) * 0.0163;
    frag = vec4(s, 0.0, 0.0, 1.0);
}
"""

# what settled this pass, from what is left afloat: m' = m (1 - t), so m t = m' t / (1 - t)
# (M and W here are the NEW ones; the water as it was before drying gives the same t)
_STEP_F = """
#version 330 core
in vec2 uv;
uniform sampler2D M;
uniform sampler2D F;
uniform sampler2D W;
uniform float settle;
uniform float dry;
uniform float trail;
out vec4 frag;
void main() {
    vec4 water = texture(W, uv);
    float w = water.r / dry;
    float t = clamp(settle * (1.0 + trail * (1.0 - water.g)) + (1.0 - smoothstep(0.02, 0.25, w)) * 0.5, 0.0, 0.9);
    vec4 f = texture(F, uv) + texture(M, uv) * (t / (1.0 - t));
    // (more than the paper can show: scaled back whole - cut channel by channel its colour would shift)
    frag = f.a > 1.0 ? f / f.a : f;
}
"""

# the fields from the stroke (and its bleed under it): what floats, what the paper has, the water
_INIT = """
#version 330 core
in vec2 uv;
uniform sampler2D stroke;
uniform sampler2D halo;
uniform int hasHalo;
uniform sampler2D lift;     // clean water (hasLift): the layer's own paint, the stroke only where it is wetted
uniform int hasLift;
uniform int liftFlip;       // 1: that texture is GL's way up (drawn by the canvas, not read back)
uniform vec2 srcScale;      // the stroke's part of its texture (the card's buffers only grow)
uniform float mobile;       // share of the paint afloat at the start
uniform float water;
uniform int what;           // 0 afloat, 1 settled, 2 water, 3 (lift) what is taken out of the layer
uniform vec2 px;            // a texel of the flow, in uv
uniform float reach;        // (lift) how far in from the water's edge it thins out, px
uniform float seed;
out vec4 frag;
float hash2(vec2 c) { return fract(sin(dot(c, vec2(127.1, 311.7)) + seed) * 43758.5453); }
float vnoise(vec2 q) {
    vec2 i = floor(q), f = fract(q);
    f = f * f * (3.0 - 2.0 * f);
    return mix(mix(hash2(i), hash2(i + vec2(1.0, 0.0)), f.x),
               mix(hash2(i + vec2(0.0, 1.0)), hash2(i + vec2(1.0, 1.0)), f.x), f.y);
}
void main() {
    vec4 s = texture(stroke, uv * srcScale);
    vec4 h = hasHalo == 1 ? texture(halo, uv) : vec4(0.0);
    vec4 p = s + h * (1.0 - s.a);                   // the stroke over its bleed
    float wet = p.a;
    if (hasLift == 1) {
        // water alone: what it covers of the paint already there comes loose - none is made
        // all of it where the brush went (a hard edge: taken out of the layer whole there, so
        // laid back over what is left it is the same paint) - how much of it floats goes by
        // the brush's own strength there (its soft edge, a light touch: wetted, hardly moved)
        // Water has no outline of its own. Taken out along the brush's exact edge, and all
        // of it set afloat right up to that edge, the paint inside moved and the paint a
        // pixel outside did not: a cut like the rim of a piece of glass, the brush's shape
        // drawn in it. So: the brush's coverage spread (two rings of taps), its edge made
        // to wander (slow and quick noise, each stroke its own), the paint lifted inside
        // that line - and how much of it floats, and how much water lies there, rising
        // from nothing at the line to full well inside it. At the line nothing moves.
        float cov = s.a * 2.0;
        for (int i = 0; i < 12; i++) {
            float a = 6.2831853 * (float(i) + 0.5) / 12.0;
            float rr = (i % 2 == 0) ? reach : reach * 0.5;
            cov += texture(stroke, (uv + vec2(cos(a), sin(a)) * rr * px) * srcScale).a;
        }
        cov /= 14.0;
        vec2 q = uv / px;
        float wander = 0.6 * vnoise(q / (reach * 1.6)) + 0.4 * vnoise(q / (reach * 0.45) + 17.0) - 0.5;
        float e = cov + 0.34 * wander;
        // (a hard line, texel by texel: nothing moves at it, so what is taken out and laid
        // back there is the same paint - a soft one left a pale seam, half taken, laid over itself)
        float all = step(0.59, e);
        float soft = smoothstep(0.60, 0.95, e);
        p = texture(lift, liftFlip == 1 ? vec2(uv.x, 1.0 - uv.y) : uv) * all;
        if (what == 3) { frag = vec4(0.0, 0.0, 0.0, all); return; }
        float afloat = mobile * soft;
        if (what < 2) { frag = what == 0 ? p * afloat : p * (1.0 - afloat); return; }
        // (the water: thin at its edge - it dries there first and carries little)
        frag = vec4(soft * water, smoothstep(0.0, 0.3, soft), 0.0, 1.0);
        return;
    }
    if (what == 0) frag = p * mobile;
    else if (what == 1) frag = p * (1.0 - mobile);
    // (wet wherever the brush went - a thin glaze is as wet as a thick one; a little more under more paint)
    else frag = vec4(smoothstep(0.0, 0.10, wet) * (0.7 + 0.3 * clamp(wet * 1.6, 0.0, 1.0)) * water,
                     smoothstep(0.0, 0.10, wet), 0.0, 1.0);
}
"""

_OUT = """
#version 330 core
in vec2 uv;
uniform sampler2D M;
uniform sampler2D F;
out vec4 frag;
void main() {
    vec4 c = texture(F, uv) + texture(M, uv);       // one paint in two states: summed
    frag = c.a > 1.0 ? c / c.a : c;
}
"""

_kit = None


def _fbo32(w, h):
    from PySide6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLFramebufferObjectFormat
    fmt = QOpenGLFramebufferObjectFormat()
    fmt.setInternalTextureFormat(0x8814)        # GL_RGBA32F
    fbo = QOpenGLFramebufferObject(w, h, fmt)
    if not fbo.isValid():
        return _fbo(w, h)
    return fbo


class _Kit:
    def __init__(self, g):
        self.m = g._program(_VERT, _STEP_M)
        self.f = g._program(_VERT, _STEP_F)
        self.w = g._program(_VERT, _STEP_W)
        self.init = g._program(_VERT, _INIT)
        self.paper = g._program(_VERT, _PAPER)
        self.out = g._program(_VERT, _OUT)
        self.blur = g._program(_VERT, _BLUR)


class WetFlow:
    """The flowing paint of one stroke, in the stroke overlay's pixels
    (*w* x *h*: the layer on screen). `texture_id` is what the canvas draws."""

    STEP_S = 1.0 / 30.0
    HOP_PX = 5.0            # the longest hop down the tilt in one pass
    CONTACT = 1.9          # the water that must stand at its edge to wet dry paper (a stroke lays 0.4-1.4)
    UNEVEN = 1.8            # ... differing this much over the sheet
    GRAV = 0.75             # ... and this much less straight down a full tilt
    SLOPE = 0.5             # a full tilt as a slope of the water's surface
    SEEP = 0.12             # inside the stroke the water goes down the tilt this much slower
    BEAD = 0.14             # a drop's width, of the brush's
    WET_GIVE = 0.05         # the share of its free water a texel gives a dry neighbour it wets, a pass
    MAX_PASSES = 4
    RATE = 0.6
    OPEN = 0.34
    KEEP = 0.3
    LANE = 0.22
    CREEP = 0.04
    CARRY_RUN = 0.95
    CARRY_IN = (0.08, 0.1)
    TRAIL = 1.5
    HEAP = 4.0
    FEED = 0.3
    RICH = 0.45
    MOBILE = (0.15, 0.5)    # the share of the paint afloat at pen-up: dry sheet, soaked sheet

    def __init__(self, w, h, stroke_tex, halo_tex, water, tilt, angle_deg, seed=0.0, size=60.0,
                 lift_tex=None, src_scale=(1.0, 1.0), lift_box=None, lift_flip=False):
        # (*lift_tex*: a stroke of clean water - the paint is that texture's, the layer's
        # own in the flow's px, taken where the stroke's alpha is; *src_scale*: the part of
        # *stroke_tex* the flow's w x h px are)
        global _kit
        self.g = g = gp.shared()
        g.current()
        if _kit is None:
            _kit = _Kit(g)
        self.kit = _kit
        self.w, self.h = w, h
        self.water = max(0.05, min(1.0, float(water)))
        self.seed = float(seed) % 1000.0
        # the brush on screen, px: the runs and the reach of the water go by it
        self.size = max(4.0, float(size))
        self.set_tilt(tilt, angle_deg)
        # how long it stays wet, and with it how fast it settles
        self.tau = 1.0 + 4.0 * self.water
        self.age = 0.0
        self.steps = 0
        self.sync = None
        self.M = [_fbo(w, h), _fbo(w, h)]
        # (full floats: what settles in a pass is far less than a half float's
        # step at the paint already there - it would round away, pass after pass)
        self.F = [_fbo32(w, h), _fbo32(w, h)]
        self.W = [_fbo(w, h), _fbo(w, h)]
        self.B = [_fbo(w, h), _fbo(w, h)]       # the water blurred (across; across and down)
        self.out = _fbo(w, h, half=False)
        if gp.DEEP:
            # 16 bits a channel: the paint as it lies, shown and read back that deep
            from PySide6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLFramebufferObjectFormat
            deep_fmt = QOpenGLFramebufferObjectFormat()
            deep_fmt.setInternalTextureFormat(gp.GL_RGBA16)
            deep_out = QOpenGLFramebufferObject(w, h, deep_fmt)
            if deep_out.isValid():
                self.out = deep_out
        self.P = _fbo(w, h, half=False)
        self._paper_for = None
        for fbo in self.M + self.F + self.W + self.B + [self.out, self.P]:
            _linear(fbo.texture(), g)
        mobile = self.MOBILE[0] + self.MOBILE[1] * self.water
        # the water a stroke lays: at full, three times what the paper keeps
        self.wet0 = 0.4 + 1.0 * self.water
        textures = {'stroke': stroke_tex}
        if halo_tex is not None:
            textures['halo'] = halo_tex
        if lift_tex is not None:
            textures['lift'] = lift_tex
        # (clean water's edge, see _INIT: thinning out over a fifth of the brush)
        edge = {'px': (1.0 / w, 1.0 / h), 'reach': max(3.0, min(48.0, self.size * 0.22)), 'seed': self.seed}
        for what, target in ((0, self.M[0]), (1, self.F[0]), (2, self.W[0])):
            _draw(g, self.kit.init, target, textures,
                  {'hasHalo': 1 if halo_tex is not None else 0, 'mobile': mobile,
                   'hasLift': 1 if lift_tex is not None else 0, 'liftFlip': 1 if lift_flip else 0,
                   'srcScale': (float(src_scale[0]), float(src_scale[1])),
                   'water': self.wet0, 'what': what, **edge})
        # (clean water: what it takes out of its layer - black, its alpha - read back in
        # *lift_box* (the stroke's, the flow's px) for the stroke to keep: `taken`)
        self.taken = None
        if lift_tex is not None and lift_box is not None and not lift_box.isEmpty():
            _draw(g, self.kit.init, self.out, textures,
                  {'hasHalo': 0, 'mobile': mobile, 'hasLift': 1, 'liftFlip': 1 if lift_flip else 0,
                   'srcScale': (float(src_scale[0]), float(src_scale[1])), 'water': self.wet0, 'what': 3,
                   **edge})
            box = lift_box.intersected(QRect(0, 0, w, h))
            image = QImage(box.width(), box.height(), QImage.Format_ARGB32_Premultiplied)
            self.out.bind()
            f = g.f
            f.glPixelStorei(gp.GL_PACK_ALIGNMENT, 4)
            f.glPixelStorei(gp.GL_PACK_ROW_LENGTH, image.bytesPerLine() // 4)
            f.glReadPixels(box.x(), box.y(), box.width(), box.height(), gp.GL_BGRA, gp.GL_UNSIGNED_BYTE,
                           image.bits())
            f.glPixelStorei(gp.GL_PACK_ROW_LENGTH, 0)
            self.taken = (image, box)
        self._compose()

    def set_tilt(self, tilt, angle_deg, centre=None):
        """*tilt* 0..1 how steep, *angle_deg* which way the paint runs on
        screen (90: straight down, 0: to the right) - or, with *centre* (x, y
        in the flow's px, y down), out from that point every way."""
        self.tilt = max(0.0, min(1.0, float(tilt)))
        a = math.radians(float(angle_deg))
        self.dir = (math.cos(a), math.sin(a))
        # (the fields are GL's way up: row 0 at the bottom)
        self.centre = None if centre is None else (float(centre[0]), self.h - float(centre[1]))

    @property
    def texture_id(self):
        return self.out.texture()

    @property
    def done(self):
        """Dry: nothing moves any more."""
        return self.age >= 3.2 * self.tau

    def _compose(self):
        g = self.g
        _draw(g, self.kit.out, self.out, {'M': self.M[0].texture(), 'F': self.F[0].texture()}, {})
        if self.sync is not None:
            g.delete_sync(self.sync)
        self.sync = g.fence()
        g.f.glFlush()
        if self.sync is None:
            g.f.glFinish()

    def step(self, dt=None):
        """One step of *dt* seconds (STEP_S)."""
        g = self.g
        g.current()
        dt = self.STEP_S if dt is None else max(0.001, min(0.1, dt))
        # px a step at full water: a steep, soaked sheet runs ~a quarter of the canvas a second
        run = (0.10 + 0.16 * self.water) * self.h * self.tilt * dt
        # (in short hops - a long one would lay an echo of the edge, not a run - so
        # a fast one takes a few passes a step)
        n = max(1, min(self.MAX_PASSES, int(math.ceil(run / (0.5 * self.HOP_PX)))))
        hop = max(1.5, run / (0.5 * n))
        hx, hy = round(self.dir[0] * hop), round(self.dir[1] * hop)
        if not hx and not hy:
            hx, hy = round(self.dir[0]), round(self.dir[1])
        slow = hop / math.hypot(hx, hy)         # (the whole-texel hop is that much longer)
        sub = dt / n
        k = sub / self.STEP_S
        lane = max(12.0, min(90.0, self.size * self.LANE))
        radial = self.centre is not None
        centre = self.centre or (0.0, 0.0)
        if self._paper_for != (self.dir, self.centre):
            _draw(g, self.kit.paper, self.P, {}, {
                'px': (1.0 / self.w, 1.0 / self.h), 'dir': self.dir, 'lanePx': lane,
                'radial': 1 if radial else 0, 'centre': centre, 'ringPx': 0.3 * math.hypot(self.w, self.h),
                'laneOpen': self.OPEN, 'seed': self.seed})
            self._paper_for = (self.dir, self.centre)
        uniforms = {
            'px': (1.0 / self.w, 1.0 / self.h),
            'hop': (hx, hy),
            'rate': self.RATE * min(1.5, slow) if run > 0.0 else 0.0,
            'keep': self.KEEP,
            'contact': self.CONTACT,
            'uneven': self.UNEVEN,
            'grav': self.GRAV * self.tilt,
            'slope': self.SLOPE * self.tilt,
            'down': self.dir,
            'seep': self.SEEP,
            'wetGive': self.WET_GIVE,
            'radial': 1 if radial else 0,
            'centre': centre,
            'hopLen': hop,
            'creep': self.CREEP,
            'carryRun': self.CARRY_RUN,
            # (a steep, soaked sheet takes the paint down with it; a gentle one leaves the stroke as drawn)
            'carryIn': self.CARRY_IN[0] + self.CARRY_IN[1] * self.tilt * self.water,
            'trail': self.TRAIL,
            'heap': self.HEAP,
            'feed': self.FEED,
            'rich': 1.0 + self.RICH * self.water,
            'spread': min(1.0, (0.08 + 0.20 * self.water) * k),
            'reachPx': max(1.5, min(8.0, self.size * 0.05)),
            'press': 1.5 + 3.5 * self.water,
            'give': min(0.06, (0.02 + 0.04 * self.water) * k),
            'soak': 0.05,
            'carry': 0.6,
            'paperK': 0.10,
            # the paper takes it up: a share a second, so most has settled as it dries
            'settle': 1.0 - math.exp(-sub / (0.45 * self.tau)),
            'dry': math.exp(-sub / self.tau),
        }
        paper = self.P.texture()
        # a drop's width: the least a run can be (thinner, its skin holds it back)
        bead = max(3.0, min(40.0, self.size * self.BEAD)) / 4.0
        for _ in range(n):
            _draw(g, self.kit.blur, self.B[1], {'src': self.W[0].texture()}, {'stride': (bead / self.w, 0.0)})
            _draw(g, self.kit.blur, self.B[0], {'src': self.B[1].texture()}, {'stride': (0.0, bead / self.h)})
            textures = {'M': self.M[0].texture(), 'W': self.W[0].texture(), 'P': paper, 'B': self.B[0].texture()}
            _draw(g, self.kit.m, self.M[1], textures, uniforms)
            _draw(g, self.kit.w, self.W[1], textures, uniforms)
            _draw(g, self.kit.f, self.F[1],
                  {'M': self.M[1].texture(), 'F': self.F[0].texture(), 'W': self.W[1].texture()},
                  {'settle': uniforms['settle'], 'dry': uniforms['dry'], 'trail': self.TRAIL})
            for pair in (self.M, self.F, self.W):
                pair.reverse()
        self.age += dt
        self.steps += 1
        self._compose()

    def wait(self):
        """In the context about to draw `out`: wait on the card for the last step."""
        s, self.sync = self.sync, None
        if s is not None:
            self.g.wait_gpu(s)

    def read(self):
        """The paint as it lies now: (premultiplied ARGB32 QImage of its box,
        the box QRect in the flow's px), or (None, None) when nothing is left."""
        import numpy as np
        g = self.g
        g.current()
        self.wait()
        image = gp.read_pixels(g.f, self.out, QRect(0, 0, self.w, self.h))
        if image.format() == QImage.Format_RGBA64_Premultiplied:
            a = np.frombuffer(image.constBits(), np.uint16, count=image.bytesPerLine() * self.h // 2).reshape(
                self.h, image.bytesPerLine() // 2)[:, 3:self.w * 4:4]
        else:
            a = np.frombuffer(image.constBits(), np.uint8, count=image.bytesPerLine() * self.h).reshape(
                self.h, image.bytesPerLine())[:, 3:self.w * 4:4]
        rows = np.flatnonzero(a.any(1))
        if not len(rows):
            return None, None
        cols = np.flatnonzero(a.any(0))
        box = QRect(int(cols[0]), int(rows[0]), int(cols[-1] - cols[0]) + 1, int(rows[-1] - rows[0]) + 1)
        return image.copy(box), box

    def release(self):
        g = self.g
        g.current()
        if self.sync is not None:
            g.delete_sync(self.sync)
            self.sync = None
        self.M = self.F = self.W = self.B = []
        self.out = self.P = None
