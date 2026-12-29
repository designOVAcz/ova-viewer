package com.ovaviewer.app.paint.gl

import android.graphics.Rect
import android.opengl.GLES20
import android.opengl.GLES30
import com.ovaviewer.app.paint.Impasto
import com.ovaviewer.app.paint.ImpastoLook

/**
 * ⛰ Impasto's light on the graphics card - paint/Impasto.light as shader passes over a layer's
 * texture, into a texture of the lit paint that the compositor puts on in its place:
 *
 *  1. coverage (with the canvas's tooth, as the CPU's lighting has it) and the paint's
 *     brightness as laid;
 *  2. blurred - across, then down: the coverage by triangles of half-width 6 (the paint's forms)
 *     and 12 (its body), the brightness by 4 and 12;
 *  3. the relief: the body, the forms in it shallower, single specks a trace; the rim along a
 *     stroke's edge; low ridges where the colour changes over a few px; the canvas's threads in
 *     thin paint;
 *  4. lit: slopes as a normal, from the top left 40° up - a little lighter towards the light,
 *     clearly darker away, hollows darker, the shadow thick paint casts; the shine off crests
 *     only; 🧵 Cover - what the weave laid over the painting takes out of thick paint, given back.
 *
 * Only the box that changed is done again (a stroke's, grown by how far the light reads). The
 * work textures are half floats (the relief's small differences would band in 8 bits): where
 * the card cannot draw into those, [ok] is false and the CPU lights as before.
 */
internal class GlLight(private val width: Int, private val height: Int, private val quad: Int) {
    private val work = IntArray(3)
    private val workFbo = IntArray(3)
    private var prep = 0
    private var blur = 0
    private var hgt = 0
    private var lit = 0
    var ok = false
        private set

    init {
        try {
            for (i in 0..2) {
                val ids = IntArray(1)
                GLES20.glGenTextures(1, ids, 0)
                work[i] = ids[0]
                GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, work[i])
                GLES30.glTexStorage2D(GLES20.GL_TEXTURE_2D, 1, GLES30.GL_RGBA16F, width, height)
                GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_NEAREST)
                GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MAG_FILTER, GLES20.GL_NEAREST)
                GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_S, GLES20.GL_CLAMP_TO_EDGE)
                GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_T, GLES20.GL_CLAMP_TO_EDGE)
                GLES20.glGenFramebuffers(1, ids, 0)
                workFbo[i] = ids[0]
                GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, workFbo[i])
                GLES20.glFramebufferTexture2D(GLES20.GL_FRAMEBUFFER, GLES20.GL_COLOR_ATTACHMENT0, GLES20.GL_TEXTURE_2D, work[i], 0)
                check(GLES20.glCheckFramebufferStatus(GLES20.GL_FRAMEBUFFER) == GLES20.GL_FRAMEBUFFER_COMPLETE) { "no half-float framebuffer" }
            }
            prep = GlEnv.program(VERT, PREP)
            blur = GlEnv.program(VERT, BLUR)
            hgt = GlEnv.program(VERT, HEIGHT)
            lit = GlEnv.program(VERT, LIGHT)
            check(GLES20.glGetError() == GLES20.GL_NO_ERROR) { "GL error making the light" }
            ok = true
        } catch (t: Throwable) {
            android.util.Log.w("OvaGl", "impasto is lit by the CPU: $t")
            while (GLES20.glGetError() != GLES20.GL_NO_ERROR) { /* (cleared: the canvas goes on) */ }
            ok = false
        }
    }

    private fun bind(unit: Int, texture: Int, program: Int, name: String) {
        GLES20.glActiveTexture(GLES20.GL_TEXTURE0 + unit)
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, texture)
        GLES20.glUniform1i(GLES20.glGetUniformLocation(program, name), unit)
    }

    private fun f1(p: Int, name: String, v: Float) = GLES20.glUniform1f(GLES20.glGetUniformLocation(p, name), v)

    private fun pass(program: Int, fbo: Int, box: Rect) {
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, fbo)
        GLES20.glViewport(0, 0, width, height)
        GLES20.glDisable(GLES20.GL_BLEND)
        GLES20.glEnable(GLES20.GL_SCISSOR_TEST)
        GLES20.glScissor(box.left, box.top, box.width(), box.height())
        GLES20.glUniform2f(GLES20.glGetUniformLocation(program, "px"), 1f / width, 1f / height)
        GLES20.glUniform2f(GLES20.glGetUniformLocation(program, "size"), width.toFloat(), height.toFloat())
        GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, quad)
        val pos = GLES20.glGetAttribLocation(program, "pos")
        GLES20.glEnableVertexAttribArray(pos)
        GLES20.glVertexAttribPointer(pos, 2, GLES20.GL_FLOAT, false, 8, 0)
        GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)
        GLES20.glDisable(GLES20.GL_SCISSOR_TEST)
    }

    /**
     * [layerTex] (premultiplied) lit into [litFbo] inside [region] (null: all of it), as [look].
     * [toothTex] 0: no tooth; else the canvas's heights (1024², one tile [toothSide] px), [toothGain].
     * [reliefTex] 0: no Cover; else the weave laid over the painting ([reliefSize]², one tile
     * [reliefSide] px), shown at [reliefGain].
     */
    fun light(layerTex: Int, litFbo: Int, region: Rect?, look: ImpastoLook,
              toothTex: Int, toothGain: Float, toothSide: Float,
              reliefTex: Int, reliefSize: Int, reliefSide: Float, reliefGain: Float,
              thickTex: Int = 0, reliefLevel: Int = 0) {
        val whole = Rect(0, 0, width, height)
        val out = Rect(region ?: whole)
        if (!out.intersect(whole)) return
        val read = Rect(out.left - HALO, out.top - HALO, out.right + HALO, out.bottom + HALO)
        read.intersect(whole)
        // 1. coverage and brightness
        GLES20.glUseProgram(prep)
        bind(0, layerTex, prep, "src")
        bind(1, if (toothTex != 0) toothTex else layerTex, prep, "heights")
        f1(prep, "tooth", if (toothTex != 0) toothGain else 0f)
        f1(prep, "toothSide", toothSide)
        // ⛰ how thick the paint stands (ThickMap, a byte a pixel; none: as its coverage says)
        bind(2, if (thickTex != 0) thickTex else layerTex, prep, "thickMap")
        f1(prep, "thickOn", if (thickTex != 0) 1f else 0f)
        pass(prep, workFbo[0], read)
        // 2. blurred across, then down
        GLES20.glUseProgram(blur)
        bind(0, work[0], blur, "src")
        GLES20.glUniform2f(GLES20.glGetUniformLocation(blur, "dir"), 1f / width, 0f)
        GLES20.glUniform1i(GLES20.glGetUniformLocation(blur, "first"), 1)
        pass(blur, workFbo[1], read)
        bind(0, work[1], blur, "src")
        GLES20.glUniform2f(GLES20.glGetUniformLocation(blur, "dir"), 0f, 1f / height)
        GLES20.glUniform1i(GLES20.glGetUniformLocation(blur, "first"), 0)
        pass(blur, workFbo[2], read)
        // 3. the relief (into the texture the first blur used): (relief, the forms, the body)
        GLES20.glUseProgram(hgt)
        bind(0, work[0], hgt, "prep")
        bind(1, work[2], hgt, "blurred")
        val threads = toothTex != 0 && look.canvas > 0f
        bind(2, if (threads) toothTex else work[0], hgt, "heights")
        f1(hgt, "canvasK", if (threads) Impasto.WEAVE * look.canvas else 0f)
        f1(hgt, "toothSide", toothSide)
        f1(hgt, "melt", Impasto.MELT * look.wet)
        f1(hgt, "detail", 0.25f + 0.9f * look.grooves)
        f1(hgt, "grooves", look.grooves)
        f1(hgt, "edges", Impasto.EDGES)
        pass(hgt, workFbo[1], read)
        // 4. lit
        GLES20.glUseProgram(lit)
        bind(0, layerTex, lit, "src")
        bind(1, work[0], lit, "prep")
        bind(2, work[1], lit, "heightMap")
        val cover = reliefTex != 0 && look.cover > 0f && reliefGain > 0f
        bind(3, if (cover) reliefTex else work[0], lit, "relief")
        f1(lit, "bump", Impasto.bump(look.depth))
        f1(lit, "reach", Impasto.reach(look.depth))
        f1(lit, "occl", 3f * look.depth + 0.5f)
        f1(lit, "gloss", 1.6f * look.gloss)
        f1(lit, "shadowK", Impasto.SHADOW * look.shadow)
        f1(lit, "coverK", if (cover) look.cover else 0f)
        f1(lit, "reliefGain", reliefGain)
        f1(lit, "reliefSide", reliefSide)
        f1(lit, "reliefSize", reliefSize.toFloat())
        f1(lit, "reliefLod", reliefLevel.toFloat())
        pass(lit, litFbo, out)
        GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
    }

    fun release() {
        GLES20.glDeleteTextures(3, work, 0)
        GLES20.glDeleteFramebuffers(3, workFbo, 0)
        for (p in intArrayOf(prep, blur, hgt, lit)) if (p != 0) GLES20.glDeleteProgram(p)
    }

    companion object {
        /** How far the lighting of a pixel reads round it (as Impasto.HALO). */
        const val HALO = Impasto.HALO
        /** How far a changed pixel changes the light round it (as Impasto.REACH). */
        const val REACH = Impasto.REACH

        private const val VERT = """#version 300 es
in vec2 pos;
out vec2 uv;
void main() { uv = pos; gl_Position = vec4(pos * 2.0 - 1.0, 0.0, 1.0); }
"""
        private const val PREP = """#version 300 es
precision highp float;
uniform sampler2D src;
uniform sampler2D heights;
uniform sampler2D thickMap;
uniform float thickOn;
uniform float tooth;
uniform float toothSide;
uniform vec2 size;
uniform vec2 px;
in vec2 uv;
out vec4 o;
void main() {
    vec4 s = texture(src, uv);
    if (tooth > 0.0 && s.a > 0.0 && s.a < 1.0) {
        float hh = texture(heights, ((uv * size - 0.5) / toothSide * 1024.0 + 0.5) / 1024.0).r;
        s *= clamp((1.0 + tooth) * s.a - tooth * (1.0 - hh), 0.0, 1.0) / s.a;
    }
    // the coverage; the brightness of the paint as laid (premultiplied) and the paint's
    // height - both times how thick it stands (128 of 255: as the coverage says)
    float tk = thickOn > 0.0 ? floor(texture(thickMap, uv).r * 255.0 + 0.5) / 128.0 : 1.0;
    o = vec4(s.a, dot(s.rgb, vec3(0.299, 0.587, 0.114)) * tk, s.a * tk, 1.0);
}
"""
        // Triangles (a box run twice: weights h + 1 - |k|): first across from the coverage and
        // the brightness (r: coverage by 6, g: by 12, b: brightness by 4, a: by 12), then down,
        // each channel by its own (Impasto.tri, tap for tap)
        private const val BLUR = """#version 300 es
precision highp float;
uniform sampler2D src;
uniform vec2 dir;
uniform int first;
uniform vec2 px;
in vec2 uv;
out vec4 o;
void main() {
    vec4 s = vec4(0.0);
    for (int k = -12; k <= 12; k++) {
        vec4 t = texture(src, uv + dir * float(k));
        if (first == 1) t = vec4(t.b, t.b, t.g, t.g);
        float d = abs(float(k));
        if (d <= 6.0) s.r += (7.0 - d) * t.r;
        s.g += (13.0 - d) * t.g;
        if (d <= 4.0) s.b += (5.0 - d) * t.b;
        s.a += (13.0 - d) * t.a;
    }
    o = s / vec4(49.0, 169.0, 25.0, 169.0);
}
"""
        private const val HEIGHT = """#version 300 es
precision highp float;
uniform sampler2D prep;
uniform sampler2D blurred;
uniform sampler2D heights;
uniform float canvasK;
uniform float toothSide;
uniform float melt;
uniform float detail;
uniform float grooves;
uniform float edges;
uniform vec2 size;
uniform vec2 px;
in vec2 uv;
out vec4 o;
float thick(float a) { return smoothstep(0.3, 0.85, a); }
void main() {
    float fine = 0.0;
    for (int j = -1; j <= 1; j++) for (int i = -1; i <= 1; i++) fine += texture(prep, uv + vec2(float(i), float(j)) * px).b;
    fine /= 9.0;
    vec4 b = texture(blurred, uv);
    float body = b.g;
    float mid = b.r;
    fine += (body - fine) * melt;
    mid += (body - mid) * melt;
    float r = body + 0.75 * (mid - body) + 0.35 * detail * (fine - mid);
    r += edges * max(mid - body, 0.0) * min(mid * 3.0, 1.0);
    float lm = b.b / max(b.r, 0.05);
    float lb = b.a / max(b.g, 0.05);
    r += 0.5 * grooves * (1.0 - melt) * clamp(lm - lb, -0.08, 0.08) * mid;
    if (canvasK > 0.0) {
        // the canvas's threads under this pixel (as RealPaint.heightsInto: whole px, no filtering)
        vec2 p = floor(uv * size);
        float f = 1024.0 / toothSide;
        ivec2 q = ivec2(mod(floor(p * f), 1024.0));
        r += canvasK * (texelFetch(heights, q, 0).r - 0.5) * (1.0 - thick(body));
    }
    o = vec4(r, mid, body, 1.0);
}
"""
        private const val LIGHT = """#version 300 es
precision highp float;
uniform sampler2D src;
uniform sampler2D prep;
uniform sampler2D heightMap;
uniform sampler2D relief;
uniform float bump;
uniform float reach;
uniform float occl;
uniform float gloss;
uniform float shadowK;
uniform float coverK;
uniform float reliefGain;
uniform float reliefSide;
uniform float reliefSize;
uniform float reliefLod;
uniform vec2 size;
uniform vec2 px;
in vec2 uv;
out vec4 o;
float thick(float a) { return smoothstep(0.3, 0.85, a); }
// the relief (r), the forms (g), the body (b) at an offset of whole pixels
vec4 M(float ox, float oy) { return texture(heightMap, uv + vec2(ox, oy) * px); }
void main() {
    vec4 s = texture(src, uv);
    float a = texture(prep, uv).r;          // (with the tooth)
    if (a <= 0.0 || s.a <= 0.0) { o = vec4(0.0); return; }
    vec4 m00 = M(-1.0, -1.0), m10 = M(0.0, -1.0), m20 = M(1.0, -1.0);
    vec4 m01 = M(-1.0, 0.0), m11 = M(0.0, 0.0), m21 = M(1.0, 0.0);
    vec4 m02 = M(-1.0, 1.0), m12 = M(0.0, 1.0), m22 = M(1.0, 1.0);
    float gx = ((m20.r + 2.0 * m21.r + m22.r) - (m00.r + 2.0 * m01.r + m02.r)) * bump;
    float gy = ((m02.r + 2.0 * m12.r + m22.r) - (m00.r + 2.0 * m10.r + m20.r)) * bump;
    float mid = m11.g;
    float body = m11.b;
    // thin paint is a film; no slope is a cliff
    float film = 0.3 + 0.7 * thick(mid);
    gx *= film; gy *= film;
    float ease = inversesqrt(1.0 + (gx * gx + gy * gy) / 2.25);
    gx *= ease; gy *= ease;
    // from the top left, 40 degrees up
    const vec3 L = vec3(-0.5416752, -0.5416752, 0.6427876);
    float ndl = dot(vec3(-gx, -gy, 1.0), L) * inversesqrt(gx * gx + gy * gy + 1.0);
    float now = max((ndl + 0.45) / 1.45, 0.0);
    float level = (L.z + 0.45) / 1.45;
    float turn = (now - level) / level;
    float shade = 1.0 + (turn > 0.0 ? 0.45 : 0.9) * turn;
    shade *= 1.0 - 0.38 * clamp((body - m11.r) * occl, 0.0, 1.0);
    shade = clamp(shade, 0.5, 1.2);
    if (shadowK > 0.0) {
        // the shadow thick paint casts: a point towards the light, standing higher
        float sh = 0.0;
        for (int i = 0; i < 4; i++) {
            float k = i == 0 ? 2.0 : i == 1 ? 4.0 : i == 2 ? 7.0 : 11.0;
            float up = M(-k, -k).g;
            float d = k * 1.4142135;
            sh = max(sh, clamp(((up - mid) * reach - d) / (0.6 * d + 2.0), 0.0, 1.0));
        }
        shade *= 1.0 - shadowK * sh;
    }
    float sp = 0.0;
    if (gloss > 0.0) {
        // the shine off the paint's forms, on crests and rims of thick paint
        float sx = ((m20.g + 2.0 * m21.g + m22.g) - (m00.g + 2.0 * m01.g + m02.g)) * bump;
        float sy = ((m02.g + 2.0 * m12.g + m22.g) - (m00.g + 2.0 * m10.g + m20.g)) * bump;
        float crest = smoothstep(0.35, 0.75, clamp((mid - body) * 6.0 + 0.5, 0.0, 1.0)) * (0.15 + 0.85 * thick(mid));
        vec3 hv = normalize(L + vec3(0.0, 0.0, 1.0));
        float ndh = max(dot(vec3(-sx, -sy, 1.0), hv) * inversesqrt(sx * sx + sy * sy + 1.0), 0.0);
        float ndh2 = max(dot(vec3(-1.8 * sx, -1.8 * sy, 1.0), hv) * inversesqrt(3.24 * (sx * sx + sy * sy) + 1.0), 0.0);
        sp = (0.12 * max(pow(ndh, 28.0) - pow(hv.z, 28.0), 0.0) + 1.1 * max(pow(ndh2, 90.0) - pow(hv.z, 90.0), 0.0)) * gloss * crest;
    }
    vec3 c = min(s.rgb / s.a * shade + sp, 1.0) * a;
    if (coverK > 0.0) {
        // Cover: what the weave laid over the painting takes out, given back as far as the
        // paint is thick. Read as the screen lays the weave (RealPaint.drawCanvas, reliefInto):
        // its halved copy reliefLod, between its px - whole px of the full one did not cancel it
        vec2 p = floor(uv * size) + 0.5;
        float sv = (textureLod(relief, p / reliefSide, reliefLod).r * 255.0 - 128.0) / 128.0;
        float wa = abs(sv) * reliefGain;
        float wc = sv > 0.0 ? wa : 0.0;
        float cov = coverK * thick(body);
        float back = 1.0 / max(1.0 - wa, 0.2);
        c = clamp(c * (1.0 - wa * (1.0 - cov)) * back - wc * cov * a * back, 0.0, a);
    }
    o = vec4(c, a);
}
"""
    }
}
