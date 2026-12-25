package com.ovaviewer.app.ui

import android.graphics.Bitmap
import android.graphics.BitmapShader
import android.graphics.RenderEffect
import android.graphics.RuntimeShader
import android.graphics.Shader
import android.os.Build
import android.util.Log
import androidx.annotation.RequiresApi
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.asComposeRenderEffect
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.clipRect
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.LocalContext
import com.ovaviewer.app.data.CubeLut
import com.ovaviewer.app.data.GuideSel
import com.ovaviewer.app.data.PaletteMaker
import com.ovaviewer.app.data.RulesModel
import coil3.imageLoader
import coil3.request.allowHardware
import coil3.toBitmap
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import androidx.compose.ui.text.drawText
import kotlin.math.pow

/** Effects need AGSL runtime shaders (Android 13+); older phones just show the picture. */
val effectsSupported: Boolean get() = Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU

/** Brightness slider (-1..1) to a gamma exponent: + brightens the mid-tones, - darkens them. */
fun gammaExponent(brightness: Float): Float = 2f.pow(-brightness * 1.3f)

const val MAX_GROUPS = 24

// Order: LUT, iridescence, colour rules, contrast, brightness (gamma), colour groups (of the
// picture as those leave it), grayscale, value filter, then the
// edges (found in the picture as it is, drawn by their mode), then 🎞 grain. Same maths as the
// desktop: Rec. 709 luminance; value filter = true values (even CIE L* steps, the palette's
// greys) or the old luma bands (N bands as N evenly spaced greys); edges = Sobel with
// thinning across the edge and the desktop's Canny thresholds; colour groups = each pixel to
// the nearest of the picture's own k-means colours.
private const val EFFECT_AGSL = """
uniform shader content;
uniform shader lut;
uniform float lutSize;
uniform float lutMix;
uniform float gray;
uniform float contrast;
uniform float gammaExp;
uniform float levels;
uniform float groupMix;
uniform float groupCount;
uniform float groupField;
uniform float3 palette[24];
uniform float edgeMix;
uniform float edgeMode;
uniform float edgeLow;
uniform float edgeHigh;
uniform float3 edgeColor;
uniform float trueValues;
uniform float grainAmt;
uniform float grainSize;
uniform float grainColour;
uniform float grainKind;
uniform float grainSeed;
uniform float irisMix;
uniform float irisShift;
uniform float irisTones;
uniform float irisForm;
uniform float irisVivid;
uniform float rulesMix;
uniform float rulesCount;
uniform float3 rulesCentre[12];
uniform float4 rulesFam[12];
uniform float rulesChroma;
uniform float rulesKeep;
uniform float rulesBands;
uniform float rulesLines;

const float3 W = float3(0.2126, 0.7152, 0.0722);

float3 straight(half4 c) {
    return c.a > 0.0 ? clamp(float3(c.rgb) / float(c.a), 0.0, 1.0) : float3(0.0);
}

// ◑ True values (the desktop's _value_bands): sRGB -> linear light -> Y -> CIE L*, the
// nearest of N even L* steps, shown as that step's grey (the palette's value_scale)
float toLinear(float c) { return c <= 0.04045 ? c / 12.92 : pow((c + 0.055) / 1.055, 2.4); }
float toSrgb(float y) { return y <= 0.0031308 ? 12.92 * y : 1.055 * pow(y, 1.0 / 2.4) - 0.055; }

float3 trueValueAt(float3 rgb, float n) {
    float y = dot(float3(toLinear(rgb.r), toLinear(rgb.g), toLinear(rgb.b)), W);
    float l = y > 216.0 / 24389.0 ? 116.0 * pow(y, 1.0 / 3.0) - 16.0 : y * 24389.0 / 27.0;
    float band = clamp(floor(l * (n - 1.0) / 100.0 + 0.5), 0.0, n - 1.0);
    float lightness = 100.0 * band / (n - 1.0);
    float yy = lightness > 8.0 ? pow((lightness + 16.0) / 116.0, 3.0) : lightness / 903.3;
    return float3(floor(clamp(toSrgb(yy), 0.0, 1.0) * 255.0 + 0.5) / 255.0);
}

// CIE Lab (D65) and back, for 🦚 and 🍭
float3 toLab(float3 rgb) {
    float3 l = float3(toLinear(rgb.r), toLinear(rgb.g), toLinear(rgb.b));
    float x = dot(l, float3(0.4124, 0.3576, 0.1805)) / 0.95047;
    float y = dot(l, float3(0.2126, 0.7152, 0.0722));
    float z = dot(l, float3(0.0193, 0.1192, 0.9505)) / 1.08883;
    float3 f = float3(x, y, z);
    f = float3(
        f.x > 0.008856 ? pow(f.x, 1.0 / 3.0) : 7.787 * f.x + 16.0 / 116.0,
        f.y > 0.008856 ? pow(f.y, 1.0 / 3.0) : 7.787 * f.y + 16.0 / 116.0,
        f.z > 0.008856 ? pow(f.z, 1.0 / 3.0) : 7.787 * f.z + 16.0 / 116.0);
    return float3(116.0 * f.y - 16.0, 500.0 * (f.x - f.y), 200.0 * (f.y - f.z));
}

float labInv(float t) { return t > 0.206893 ? t * t * t : (t - 16.0 / 116.0) / 7.787; }

float3 fromLab(float3 lab) {
    float fy = (lab.x + 16.0) / 116.0;
    float x = labInv(fy + lab.y / 500.0) * 0.95047;
    float y = labInv(fy);
    float z = labInv(fy - lab.z / 200.0) * 1.08883;
    float3 l = float3(
        3.2406 * x - 1.5372 * y - 0.4986 * z,
        -0.9689 * x + 1.8758 * y + 0.0415 * z,
        0.0557 * x - 0.2040 * y + 1.0570 * z);
    l = clamp(l, 0.0, 1.0);
    return float3(toSrgb(l.r), toSrgb(l.g), toSrgb(l.b));
}

// 🦚 Iridescence (the desktop's apply_iridescence): the a*/b* turned by Shift + Tones (3 rounds
// over the values) + Form (how the surface faces an upper-left light, from the value's slope,
// weak where it is flat); Vivid adds chroma along the turned hue; L* kept.
float lightAt(float2 p) { return toLab(straight(content.eval(p))).x; }

float3 irisAt(float2 p, float3 rgb) {
    float3 lab = toLab(rgb);
    float face = 0.0;
    if (irisForm > 0.0) {
        // a Sobel of L* over a wide step (the desktop blurs ~1 % of the size first)
        float d = 5.0;
        float tl = lightAt(p + float2(-d, -d)); float tt = lightAt(p + float2(0.0, -d)); float tr = lightAt(p + float2(d, -d));
        float ll = lightAt(p + float2(-d, 0.0)); float rr = lightAt(p + float2(d, 0.0));
        float bl = lightAt(p + float2(-d, d)); float bb = lightAt(p + float2(0.0, d)); float br = lightAt(p + float2(d, d));
        float gx = ((tr + 2.0 * rr + br) - (tl + 2.0 * ll + bl)) * 0.25;
        float gy = ((bl + 2.0 * bb + br) - (tl + 2.0 * tt + tr)) * 0.25;
        float m = length(float2(gx, gy));
        // facing the light (upper left): the value rises towards it
        face = (-(gx + gy) * 0.7071) / (m + 6.0) * (m / (m + 6.0));
    }
    float theta = radians(irisShift) + irisTones * 6.2832 * 3.0 * lab.x / 100.0 + irisForm * 3.1416 * face;
    float c = cos(theta);
    float s = sin(theta);
    float2 ab = float2(lab.y * c - lab.z * s, lab.y * s + lab.z * c);
    float chroma = length(ab);
    float middle = clamp(min(lab.x, 100.0 - lab.x) / 30.0, 0.0, 1.0);
    float add = irisVivid * 50.0 * middle * clamp(1.0 - chroma / 60.0, 0.0, 1.0);
    float hue = chroma > 0.5 ? atan(ab.y, ab.x) : theta;
    ab += float2(cos(hue), sin(hue)) * add;
    return fromLab(float3(lab.x, ab));
}

// 🍭 Color rules: the nearest family (k-means centres in (a·trust, b·trust, 0.35·L)), and its
// rule: (mean a, mean b, new hue, turn) - copied out in the loop (no indexing by a variable)
float3 featOf(float3 lab) {
    float trust = clamp(min(lab.x, 100.0 - lab.x) / 22.0, 0.12, 1.0);
    return float3(lab.y * trust, lab.z * trust, lab.x * 0.35);
}

float famIndex(float3 lab) {
    float3 f = featOf(lab);
    float best = 1e9;
    float bi = 0.0;
    for (int i = 0; i < 12; i++) {
        if (float(i) < rulesCount) {
            float3 d = f - rulesCentre[i];
            float dd = dot(d, d);
            if (dd < best) { best = dd; bi = float(i); }
        }
    }
    return bi;
}

float4 famRule(float index) {
    float4 r = float4(0.0);
    for (int i = 0; i < 12; i++) {
        if (abs(float(i) - index) < 0.5) r = rulesFam[i];
    }
    return r;
}

float3 rulesAt(float2 p, float3 rgb) {
    float3 lab = toLab(rgb);
    float fi = famIndex(lab);
    float4 rule = famRule(fi);
    float l = lab.x;
    if (rulesBands >= 2.0) {
        float step = 100.0 / rulesBands;
        l = clamp((floor(lab.x / step) + 0.5) * step, 0.0, 100.0);
    }
    float middle = clamp(min(l, 100.0 - l) / 30.0, 0.3, 1.0);
    float c = rulesChroma * middle;
    float2 ab = float2(cos(rule.z), sin(rule.z)) * c;
    if (rulesKeep > 0.0) {
        float2 dv = lab.yz - rule.xy;
        float tc = cos(rule.w);
        float ts = sin(rule.w);
        ab += rulesKeep * float2(dv.x * tc - dv.y * ts, dv.x * ts + dv.y * tc);
    }
    if (rulesLines > 0.5) {
        // toon outlines where the family changes
        float right = famIndex(toLab(straight(content.eval(p + float2(1.0, 0.0)))));
        float below = famIndex(toLab(straight(content.eval(p + float2(0.0, 1.0)))));
        if (abs(right - fi) > 0.5 || abs(below - fi) > 0.5) { l *= 0.3; ab *= 0.5; }
    }
    return fromLab(float3(l, ab));
}

// 🎞 Grain: a hash per grain cell (Dave Hoskins' hash12), three summed for a bell-shaped spread
float hash12(float2 p) {
    float3 p3 = fract(float3(p.x, p.y, p.x) * 0.1031);
    p3 += dot(p3, p3.yzx + 33.33);
    return fract((p3.x + p3.y) * p3.z);
}

float bell(float2 cell, float k) {
    float2 o = float2(grainSeed * 17.0 + k * 101.0, grainSeed * 31.0 - k * 57.0);
    return (hash12(cell + o) + hash12(cell + o + 13.7) + hash12(cell + o + 29.3)) / 1.5 - 1.0;
}

float3 grainAt(float2 p, float3 rgb) {
    float2 cell = floor(p / max(1.0, grainSize));
    float g = bell(cell, 0.0);
    float3 n = float3(g);
    if (grainColour > 0.0) n = mix(n, float3(bell(cell, 1.0), bell(cell, 2.0), bell(cell, 3.0)), grainColour);
    if (grainKind > 1.5) {
        // specks: only the tails, as light or dark specks - Amount sets how many
        float h = hash12(cell + grainSeed * 7.0 + 3.1);
        if (h > grainAmt * 0.25) return rgb;
        return clamp(rgb + sign(n) * 0.6, 0.0, 1.0);
    }
    float w = 1.0;
    if (grainKind < 0.5) {
        float l = dot(rgb, W);
        w = 0.25 + 3.0 * l * (1.0 - l);     // film: most in the midtones
    }
    return clamp(rgb + n * grainAmt * 0.35 * w, 0.0, 1.0);
}

float lumAt(float2 p) {
    return dot(straight(content.eval(p)), W);
}

float2 sobel(float2 p) {
    float tl = lumAt(p + float2(-1.0, -1.0));
    float t  = lumAt(p + float2( 0.0, -1.0));
    float tr = lumAt(p + float2( 1.0, -1.0));
    float l  = lumAt(p + float2(-1.0,  0.0));
    float r  = lumAt(p + float2( 1.0,  0.0));
    float bl = lumAt(p + float2(-1.0,  1.0));
    float b  = lumAt(p + float2( 0.0,  1.0));
    float br = lumAt(p + float2( 1.0,  1.0));
    return float2((tr + 2.0 * r + br) - (tl + 2.0 * l + bl),
                  (bl + 2.0 * b + br) - (tl + 2.0 * t + tr));
}

float magOf(float2 g) { return (abs(g.x) + abs(g.y)) * 255.0; }

float edgeAt(float2 p) {
    float2 g = sobel(p);
    float m = magOf(g);
    if (m < edgeLow) return 0.0;
    // keep only the ridge: the strongest across the edge (8 directions)
    float2 d = g / max(length(g), 0.00001);
    float2 s = float2(d.x > 0.38 ? 1.0 : (d.x < -0.38 ? -1.0 : 0.0),
                      d.y > 0.38 ? 1.0 : (d.y < -0.38 ? -1.0 : 0.0));
    if (m < magOf(sobel(p + s)) || m < magOf(sobel(p - s))) return 0.0;
    return smoothstep(edgeLow, edgeHigh, m);
}

float3 sampleLut(float3 c) {
    float n = lutSize;
    float b = c.b * (n - 1.0);
    float b0 = floor(b);
    float b1 = min(b0 + 1.0, n - 1.0);
    float x = c.r * (n - 1.0) + 0.5;
    float y = c.g * (n - 1.0) + 0.5;
    float3 s0 = float3(lut.eval(float2(b0 * n + x, y)).rgb);
    float3 s1 = float3(lut.eval(float2(b1 * n + x, y)).rgb);
    return mix(s0, s1, b - b0);
}

// The colour steps before the colour groups: LUT, iridescence, colour rules, contrast,
// brightness - the groups simplify the picture as these leave it (a blockout of the
// recoloured / corrected picture; the palette is found from it too, see groupPalette)
float3 pre(float2 p, float3 rgb) {
    if (lutMix > 0.0) rgb = mix(rgb, sampleLut(rgb), lutMix);
    if (irisMix > 0.0) rgb = mix(rgb, irisAt(p, rgb), irisMix);
    if (rulesMix > 0.0) rgb = mix(rgb, rulesAt(p, rgb), rulesMix);
    rgb = clamp((rgb - 0.5) * contrast + 0.5, 0.0, 1.0);
    return pow(rgb, float3(gammaExp));
}

float3 groupsAt(float2 p, float3 rgb) {
    float3 c = rgb;
    if (groupField > 0.0) {
        float3 acc = float3(0.0);
        for (int i = -1; i <= 1; i++) {
            for (int j = -1; j <= 1; j++) {
                acc += straight(content.eval(p + float2(float(i), float(j)) * groupField));
            }
        }
        c = pre(p, acc / 9.0);        // (the field: the picture averaged, then the steps before)
    }
    float best = 100.0;
    float3 col = c;
    for (int i = 0; i < 24; i++) {
        if (float(i) < groupCount) {
            float3 d = c - palette[i];
            float dd = dot(d, d);
            if (dd < best) { best = dd; col = palette[i]; }
        }
    }
    return col;
}

half4 main(float2 coord) {
    half4 c = content.eval(coord);
    if (c.a <= 0.0) return c;
    float3 rgb = pre(coord, straight(c));
    if (groupMix > 0.0) rgb = mix(rgb, groupsAt(coord, rgb), groupMix);
    rgb = mix(rgb, float3(dot(rgb, W)), gray);
    if (levels >= 2.0) {
        if (trueValues > 0.5) {
            rgb = trueValueAt(rgb, levels);
        } else {
            float band = min(floor(dot(rgb, W) * levels), levels - 1.0);
            rgb = float3(band / (levels - 1.0));
        }
    }
    if (edgeMix > 0.0) {
        float e = edgeAt(coord);
        float3 img;
        if (edgeMode < 0.5) img = float3(e);                 // white on black
        else if (edgeMode < 1.5) img = float3(1.0 - e);      // black on white
        else img = mix(rgb, edgeColor, e);                   // over the picture
        rgb = mix(rgb, img, edgeMix);
    }
    if (grainAmt > 0.0) rgb = grainAt(coord, rgb);     // last: posterize can't flatten it
    return half4(half3(rgb * float(c.a)), c.a);
}
"""

@RequiresApi(Build.VERSION_CODES.TIRAMISU)
private object EffectShader {
    /** Null when the shader doesn't compile on this phone: the effects then switch off, the app runs on. */
    val shader: RuntimeShader? by lazy {
        runCatching { RuntimeShader(EFFECT_AGSL) }
            .onFailure { Log.e("OvaEffects", "effects shader failed to compile", it) }
            .getOrNull()
    }

    /** A second one for baking off screen (the colour groups' palette) - the view's keeps its settings. */
    val side: RuntimeShader? by lazy { runCatching { RuntimeShader(EFFECT_AGSL) }.getOrNull() }

    /** Stands in for the LUT when none is loaded (the shader always needs an input). */
    val blank: BitmapShader by lazy {
        BitmapShader(Bitmap.createBitmap(1, 1, Bitmap.Config.ARGB_8888), Shader.TileMode.CLAMP, Shader.TileMode.CLAMP)
    }

    private var lutFor: CubeLut? = null
    private var lutShader: BitmapShader? = null

    fun lutShader(lut: CubeLut): BitmapShader {
        if (lutFor !== lut) {
            lutShader = BitmapShader(lut.strip, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP).apply {
                filterMode = BitmapShader.FILTER_MODE_LINEAR
            }
            lutFor = lut
        }
        return lutShader!!
    }
}

/**
 * The view effects on whatever this modifier draws (a picture, a video, a painting).
 * [palette]: the picture's colour-group colours (see [rememberPalette]); without it the colour
 * groups wait.
 */
fun Modifier.mediaEffects(e: Effects, lut: CubeLut?, palette: FloatArray? = null, rules: RulesModel? = null): Modifier {
    val lutOn = lut != null && e.lutStrength > 0f
    if (e.off || !(e.active || lutOn) || Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return this
    return this.then(effectLayer(e, if (lutOn) lut else null, palette, rules))
}

private val EMPTY_PALETTE = FloatArray(MAX_GROUPS * 3)

/** 🍭 The rules model of [model] (a picture, a frame) for [e]'s settings, or null (off / not ready). */
@Composable
fun rememberRules(model: Any?, e: Effects): RulesModel? {
    if (!e.rules || model == null) return null
    val context = LocalContext.current
    val key = listOf(model, e.rulesFamilies, e.rulesHarmony, e.rulesVariant, e.rulesTurn, e.rulesContrast)
    var rules by remember(key) { mutableStateOf<RulesModel?>(null) }
    LaunchedEffect(key) {
        rules = if (model is android.graphics.Bitmap) RulesModel.build(model, e.rulesFamilies, e.rulesContrast, e.rulesTurn, e.rulesHarmony, e.rulesVariant)
        else RulesModel.fromModel(context, model, e.rulesFamilies, e.rulesContrast, e.rulesTurn, e.rulesHarmony, e.rulesVariant)
        lastRules = rules
    }
    return rules
}

/**
 * The numbers on the areas of [model] for what shows on top: ◑ value bands when the value
 * filter is on, else colour groups, else 🍭 rule families; empty when Numbers is off or none of
 * them is on.
 */
@Composable
fun rememberNumbers(model: Any?, e: Effects, palette: FloatArray?, rules: RulesModel?, lut: CubeLut? = null): List<com.ovaviewer.app.data.AreaNumber> {
    val values = e.valueLevels >= 2
    val groups = !values && e.groups && palette != null
    val byRules = !values && !groups && e.rules && rules != null
    if (e.off || !e.numbers || model == null || !(values || groups || byRules)) return emptyList()
    val context = LocalContext.current
    val key = listOf(model, values, groups, byRules, e.valueLevels, e.trueValues, e.grayscale, e.contrast, e.brightness,
        palette?.contentHashCode(), rules)
    var numbers by remember(key) { mutableStateOf<List<com.ovaviewer.app.data.AreaNumber>>(emptyList()) }
    LaunchedEffect(key) {
        val bitmap = if (model is Bitmap) model else {
            val request = coil3.request.ImageRequest.Builder(context).data(model).size(360, 360)
                .allowHardware(false).build()
            (context.imageLoader.execute(request) as? coil3.request.SuccessResult)
                ?.image?.toBitmap() ?: return@LaunchedEffect
        }
        val small = com.ovaviewer.app.data.AreaNumbers.small(bitmap)
        val tmp = FloatArray(3)
        val g = gammaExponent(e.brightness)
        numbers = when {
            values -> com.ovaviewer.app.data.AreaNumbers.place(small, { c ->
                com.ovaviewer.app.data.AreaNumbers.shown(c, e.grayscale, e.contrast, g, tmp)
                com.ovaviewer.app.data.AreaNumbers.valueBand(tmp, e.valueLevels, e.trueValues)
            }) { band -> band >= e.valueLevels / 2 }
            groups -> com.ovaviewer.app.data.AreaNumbers.place(preGroups(small, e, lut, rules), { c -> com.ovaviewer.app.data.AreaNumbers.groupOf(c, palette!!) }) { i ->
                0.2126f * palette!![i * 3] + 0.7152f * palette[i * 3 + 1] + 0.0722f * palette[i * 3 + 2] > 0.55f
            }
            else -> {
                val r = rules!!
                val lightOf = BooleanArray(r.k).also { lt -> for (i in 0 until r.k) lt[r.rank[i]] = r.famL[i] > 55f }
                com.ovaviewer.app.data.AreaNumbers.place(small, { c -> com.ovaviewer.app.data.AreaNumbers.familyOf(c, r, tmp) }) { n -> lightOf[n] }
            }
        }
    }
    return numbers
}

/** The numbers over the picture's on-screen [bounds] (they follow zoom and pan). */
@Composable
fun NumbersOverlay(numbers: List<com.ovaviewer.app.data.AreaNumber>, bounds: () -> Rect) {
    if (numbers.isEmpty()) return
    val measurer = androidx.compose.ui.text.rememberTextMeasurer()
    Canvas(Modifier.fillMaxSize()) {
        val r = bounds()
        if (r.isEmpty) return@Canvas
        // small notes, not labels: about a hundredth of the picture's long side (the desktop's)
        val px = (maxOf(r.width, r.height) / 100f * 1.4f).coerceIn(18f, 64f)
        val style = androidx.compose.ui.text.TextStyle(fontSize = androidx.compose.ui.unit.TextUnit(px / density / fontScale, androidx.compose.ui.unit.TextUnitType.Sp))
        for (n in numbers) {
            val layout = measurer.measure(n.number.toString(), style.copy(color = if (n.darkInk) Color.Black else Color.White))
            val x = r.left + n.x * r.width - layout.size.width / 2f
            val y = r.top + n.y * r.height - layout.size.height / 2f
            drawText(layout, topLeft = androidx.compose.ui.geometry.Offset(x, y))
        }
    }
}

/** 🍭 The rules last worked out (the picture on screen): the panel shows their from / to rows. */
var lastRules by mutableStateOf<RulesModel?>(null)

private val NO_CENTRES = FloatArray(12 * 3)
private val NO_FAMS = FloatArray(12 * 4)

@RequiresApi(Build.VERSION_CODES.TIRAMISU)
private fun effectLayer(e: Effects, lut: CubeLut?, palette: FloatArray?, rules: RulesModel?): Modifier {
    val s = configured(e, lut, palette, rules) ?: return Modifier
    val effect = RenderEffect.createRuntimeShaderEffect(s, "content").asComposeRenderEffect()
    return Modifier.graphicsLayer { renderEffect = effect }
}

/**
 * 📸 [source] through the effects as they are set, as a new bitmap (the desktop's 📸✨: the
 * picture through the effects, to keep as a layer). Drawn off screen by the same shader as the
 * view (on the graphics card, as the view: a software canvas can't run it). Null when the
 * effects can't run here (before Android 13) or nothing is on.
 */
fun bakeEffects(source: Bitmap, e: Effects, lut: CubeLut?, palette: FloatArray?, rules: RulesModel?): Bitmap? {
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return null
    val lutOn = lut != null && e.lutStrength > 0f
    if (!(e.active || lutOn)) return null
    val baked = bake33(source, e, if (lutOn) lut else null, palette, rules) ?: return null
    return effectOnly(baked, source, e, lutOn)
}

/**
 * Just what the effects made, not the picture under it (the user: "just the effect - edges on
 * their own, so in Multiply the canvas shows"): with Edges alone as lines (white on black /
 * black on white), the lines on transparency; otherwise every pixel the effects left as it was
 * made transparent, so the layer holds only what they changed.
 */
private fun effectOnly(baked: Bitmap, source: Bitmap, e: Effects, lutOn: Boolean): Bitmap {
    val w = baked.width; val h = baked.height
    val out = IntArray(w * h)
    baked.getPixels(out, 0, w, 0, 0, w, h)
    val edgesAlone = e.edges && e.edgeMode != EdgeMode.OVERLAY && !lutOn && !e.grayscale && e.contrast == 1f &&
        e.brightness == 0f && e.valueLevels < 2 && !e.groups && e.grain <= 0f && !e.iris && !e.rules
    if (edgesAlone) {
        val white = e.edgeMode == EdgeMode.WHITE_ON_BLACK
        for (i in out.indices) {
            val c = out[i]
            val l = (((c shr 16) and 255) * 0.2126f + ((c shr 8) and 255) * 0.7152f + (c and 255) * 0.0722f).toInt()
            val a = if (white) l else 255 - l
            out[i] = if (a <= 2) 0 else (a.coerceIn(0, 255) shl 24) or (if (white) 0xFFFFFF else 0)
        }
    } else {
        val src = IntArray(w * h)
        val s = if (source.width == w && source.height == h) source else Bitmap.createScaledBitmap(source, w, h, true)
        s.getPixels(src, 0, w, 0, 0, w, h)
        for (i in out.indices) {
            val a = out[i]; val b = src[i]
            val d = maxOf(kotlin.math.abs(((a shr 16) and 255) - ((b shr 16) and 255)),
                kotlin.math.abs(((a shr 8) and 255) - ((b shr 8) and 255)), kotlin.math.abs((a and 255) - (b and 255)))
            if (d <= 6) out[i] = 0
        }
    }
    return Bitmap.createBitmap(out, w, h, Bitmap.Config.ARGB_8888).copy(Bitmap.Config.ARGB_8888, true)
}

@RequiresApi(Build.VERSION_CODES.TIRAMISU)
private fun bake33(source: Bitmap, e: Effects, lut: CubeLut?, palette: FloatArray?, rules: RulesModel?,
                   shader: RuntimeShader? = EffectShader.shader): Bitmap? {
    val s = configured(e.copy(off = false), lut, palette, rules, shader) ?: return null
    val w = source.width; val h = source.height
    val reader = android.media.ImageReader.newInstance(
        w, h, android.graphics.PixelFormat.RGBA_8888, 1,
        android.hardware.HardwareBuffer.USAGE_GPU_SAMPLED_IMAGE or android.hardware.HardwareBuffer.USAGE_GPU_COLOR_OUTPUT,
    )
    val renderer = android.graphics.HardwareRenderer()
    try {
        renderer.setSurface(reader.surface)
        val node = android.graphics.RenderNode("bake")
        node.setPosition(0, 0, w, h)
        node.setRenderEffect(RenderEffect.createRuntimeShaderEffect(s, "content"))
        val c = node.beginRecording()
        c.drawBitmap(if (source.config == Bitmap.Config.HARDWARE) source.copy(Bitmap.Config.ARGB_8888, false) else source, 0f, 0f, null)
        node.endRecording()
        renderer.setContentRoot(node)
        renderer.createRenderRequest().setWaitForPresent(true).syncAndDraw()
        val image = reader.acquireNextImage() ?: return null
        image.use {
            val hb = it.hardwareBuffer ?: return null
            val wrapped = Bitmap.wrapHardwareBuffer(hb, android.graphics.ColorSpace.get(android.graphics.ColorSpace.Named.SRGB))
            val out = wrapped?.copy(Bitmap.Config.ARGB_8888, true)
            hb.close()
            return out
        }
    } catch (t: Throwable) {
        Log.e("OvaEffects", "baking the effects failed", t)
        return null
    } finally {
        renderer.destroy()
        reader.close()
    }
}

/** The effects shader with [e]'s settings in it, or null (it didn't compile). */
@RequiresApi(Build.VERSION_CODES.TIRAMISU)
private fun configured(e: Effects, lut: CubeLut?, palette: FloatArray?, rules: RulesModel?,
                       shader: RuntimeShader? = EffectShader.shader): RuntimeShader? {
    val s = shader ?: return null
    if (lut != null) {
        s.setInputShader("lut", EffectShader.lutShader(lut))
        s.setFloatUniform("lutSize", lut.size.toFloat())
        s.setFloatUniform("lutMix", e.lutStrength)
    } else {
        s.setInputShader("lut", EffectShader.blank)
        s.setFloatUniform("lutSize", 2f)
        s.setFloatUniform("lutMix", 0f)
    }
    s.setFloatUniform("gray", if (e.grayscale) 1f else 0f)
    s.setFloatUniform("contrast", e.contrast)
    s.setFloatUniform("gammaExp", gammaExponent(e.brightness))
    s.setFloatUniform("levels", if (e.valueLevels >= 2) e.valueLevels.toFloat() else 0f)

    val groupsOn = e.groups && palette != null
    s.setFloatUniform("groupMix", if (groupsOn) e.groupOpacity else 0f)
    s.setFloatUniform("groupCount", if (groupsOn) (palette!!.size / 3).coerceAtMost(MAX_GROUPS).toFloat() else 0f)
    s.setFloatUniform("groupField", e.groupField.toFloat())
    s.setFloatUniform("palette", if (groupsOn) palette!!.copyOf(MAX_GROUPS * 3) else EMPTY_PALETTE)

    // The desktop's Canny thresholds: higher sensitivity, lower thresholds, more edges.
    val low = 10f + (100 - e.edgeSensitivity.coerceIn(0, 100)) * 1.4f
    s.setFloatUniform("edgeMix", if (e.edges) e.edgeOpacity else 0f)
    s.setFloatUniform("edgeMode", e.edgeMode.ordinal.toFloat())
    s.setFloatUniform("edgeLow", low)
    s.setFloatUniform("edgeHigh", (low * 2f).coerceAtMost(255f))
    s.setFloatUniform("edgeColor", 1f, 0.25f, 0.2f)
    s.setFloatUniform("trueValues", if (e.trueValues) 1f else 0f)
    s.setFloatUniform("grainAmt", e.grain.coerceIn(0f, 1f))
    s.setFloatUniform("grainSize", e.grainSize.coerceIn(1, 40).toFloat())
    s.setFloatUniform("grainColour", e.grainColour.coerceIn(0f, 1f))
    s.setFloatUniform("grainKind", e.grainKind.ordinal.toFloat())
    s.setFloatUniform("grainSeed", (e.grainSeed % 997).toFloat())
    s.setFloatUniform("irisMix", if (e.iris) e.irisOpacity.coerceIn(0f, 1f) else 0f)
    s.setFloatUniform("irisShift", e.irisShift)
    s.setFloatUniform("irisTones", e.irisTones)
    s.setFloatUniform("irisForm", e.irisForm)
    s.setFloatUniform("irisVivid", e.irisVivid)
    val rulesOn = e.rules && rules != null
    s.setFloatUniform("rulesMix", if (rulesOn) e.rulesOpacity.coerceIn(0f, 1f) else 0f)
    s.setFloatUniform("rulesCount", if (rulesOn) rules!!.k.toFloat() else 0f)
    s.setFloatUniform("rulesCentre", if (rulesOn) rules!!.centres.copyOf(12 * 3) else NO_CENTRES)
    s.setFloatUniform("rulesFam", if (rulesOn) FloatArray(12 * 4).also { f ->
        for (i in 0 until rules!!.k) {
            f[i * 4] = rules.famA[i]; f[i * 4 + 1] = rules.famB[i]; f[i * 4 + 2] = rules.hueTo[i]; f[i * 4 + 3] = rules.turnBy[i]
        }
    } else NO_FAMS)
    s.setFloatUniform("rulesChroma", 10f + 60f * e.rulesChroma.coerceIn(0f, 1f))
    s.setFloatUniform("rulesKeep", e.rulesKeep.coerceIn(0f, 1f))
    s.setFloatUniform("rulesBands", if (e.rulesBands >= 2) e.rulesBands.toFloat() else 0f)
    s.setFloatUniform("rulesLines", if (e.rulesLines) 1f else 0f)

    return s
}

/** Whether any of the steps before the colour groups (see the shader's pre) changes colours. */
private fun preOn(e: Effects, lut: CubeLut?) =
    (lut != null && e.lutStrength > 0f) || e.iris || e.rules || e.contrast != 1f || e.brightness != 0f

/**
 * [small] as the colour groups see it: through the LUT, iridescence, colour rules, contrast and
 * brightness (baked on the graphics card, by the second shader), or [small] itself when none is
 * on or the effects can't run here.
 */
suspend fun preGroups(small: Bitmap, e: Effects, lut: CubeLut?, rules: RulesModel?): Bitmap {
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU || !preOn(e, lut)) return small
    val only = e.copy(off = false, groups = false, grayscale = false, valueLevels = 0, edges = false, grain = 0f)
    return withContext(Dispatchers.Main) {
        bake33(small, only, lut?.takeIf { e.lutStrength > 0f }, null, rules, EffectShader.side)
    } ?: small
}

/** [model] (a picture, a frame, a bitmap) as a copy of at most [edge] px a side, or null. */
private suspend fun smallOf(context: android.content.Context, model: Any, edge: Int): Bitmap? {
    if (model is Bitmap) {
        val s = edge.toFloat() / maxOf(model.width, model.height)
        return if (s >= 1f) model
        else Bitmap.createScaledBitmap(model, maxOf(1, (model.width * s).toInt()), maxOf(1, (model.height * s).toInt()), true)
    }
    val request = coil3.request.ImageRequest.Builder(context).data(model).size(edge, edge).allowHardware(false).build()
    return (context.imageLoader.execute(request) as? coil3.request.SuccessResult)?.image?.toBitmap()
}

/**
 * The colours for the colour-groups effect (k-means on a small copy), or null - found in the
 * picture as the steps before the groups leave it ([preGroups]): with iridescence, colour rules
 * or a colour correction on, the groups simplify what they made (a blockout of it) instead of
 * pulling every pixel back to the picture's own colours.
 */
@Composable
fun rememberPalette(model: Any?, e: Effects, lut: CubeLut?, rules: RulesModel?): FloatArray? {
    if (!e.groups || model == null) return null
    val context = LocalContext.current
    // (kept while a new one is worked out: no flicker while a slider moves)
    var palette by remember(model, e.groupCount) { mutableStateOf<FloatArray?>(null) }
    val pre = if (!preOn(e, lut)) null else listOf(
        lut, e.lutStrength, e.contrast, e.brightness,
        e.iris, e.irisShift, e.irisTones, e.irisForm, e.irisVivid, e.irisOpacity,
        e.rules, rules, e.rulesOpacity, e.rulesChroma, e.rulesKeep, e.rulesBands, e.rulesLines,
    )
    LaunchedEffect(model, e.groupCount, pre) {
        val small = smallOf(context, model, 128) ?: return@LaunchedEffect
        palette = PaletteMaker.fromBitmap(preGroups(small, e, lut, rules), e.groupCount)
    }
    return palette
}

private val EYE = Color(235, 70, 50)

/**
 * ▦ How the guide lines are drawn: [width] in device px (1: a hairline), and one [colour] for
 * all of them (0: each grid its own, as on the desktop) - one that shows on the canvas in hand.
 */
data class GuideStyle(val width: Float = 1f, val colour: Int = 0)

/**
 * The chosen composition grids over the picture's on-screen bounds (they follow zoom and pan).
 * Lines [style].width device px, each grid in its own colour as on the desktop (or the style's
 * one colour), with no shadow.
 */
@Composable
fun GuidesOverlay(guides: List<GuideSel>, opacity: Float, style: GuideStyle, bounds: () -> Rect) {
    Canvas(Modifier.fillMaxSize()) {
        val r = bounds()
        if (guides.isEmpty() || r.isEmpty) return@Canvas
        val w = style.width.coerceIn(1f, 12f)
        val stroke = Stroke(
            width = w,
            cap = if (w > 1.5f) androidx.compose.ui.graphics.StrokeCap.Round else androidx.compose.ui.graphics.StrokeCap.Butt,
            join = androidx.compose.ui.graphics.StrokeJoin.Round,
        )
        val one = if (style.colour != 0) Color(style.colour) else null
        clipRect(r.left, r.top, r.right, r.bottom) {
            for (g in guides) {
                val def = CompGrids.byKey[g.key] ?: continue
                val path = Path()
                val eyes = ArrayList<androidx.compose.ui.geometry.Offset>()
                for (line in CompGrids.lines(g.key, r, g.orient)) {
                    if (line.size == 1) { eyes += line[0]; continue }
                    path.moveTo(line[0].x, line[0].y)
                    for (i in 1 until line.size) path.lineTo(line[i].x, line[i].y)
                }
                val ink = one ?: def.color
                drawPath(path, ink.copy(alpha = ink.alpha * opacity), style = stroke)
                for (e in eyes) drawCircle(EYE.copy(alpha = opacity), radius = maxOf(4f, 2.6f * w), center = e)
            }
        }
    }
}
