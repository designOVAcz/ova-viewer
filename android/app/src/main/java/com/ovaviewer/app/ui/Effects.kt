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
import kotlin.math.pow

/** Effects need AGSL runtime shaders (Android 13+); older phones just show the picture. */
val effectsSupported: Boolean get() = Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU

/** Brightness slider (-1..1) to a gamma exponent: + brightens the mid-tones, - darkens them. */
fun gammaExponent(brightness: Float): Float = 2f.pow(-brightness * 1.3f)

const val MAX_GROUPS = 24

// Order: LUT, colour groups, grayscale, contrast, brightness (gamma), value filter, then the
// edges (found in the picture as it is, drawn by their mode). Same maths as the desktop:
// Rec. 709 luminance; value filter = N bands as N evenly spaced greys; edges = Sobel with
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

const float3 W = float3(0.2126, 0.7152, 0.0722);

float3 straight(half4 c) {
    return c.a > 0.0 ? clamp(float3(c.rgb) / float(c.a), 0.0, 1.0) : float3(0.0);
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

float3 groupsAt(float2 p, float3 rgb) {
    float3 c = rgb;
    if (groupField > 0.0) {
        float3 acc = float3(0.0);
        for (int i = -1; i <= 1; i++) {
            for (int j = -1; j <= 1; j++) {
                acc += straight(content.eval(p + float2(float(i), float(j)) * groupField));
            }
        }
        c = acc / 9.0;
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

half4 main(float2 coord) {
    half4 c = content.eval(coord);
    if (c.a <= 0.0) return c;
    float3 rgb = straight(c);
    if (lutMix > 0.0) rgb = mix(rgb, sampleLut(rgb), lutMix);
    if (groupMix > 0.0) rgb = mix(rgb, groupsAt(coord, rgb), groupMix);
    rgb = mix(rgb, float3(dot(rgb, W)), gray);
    rgb = clamp((rgb - 0.5) * contrast + 0.5, 0.0, 1.0);
    rgb = pow(rgb, float3(gammaExp));
    if (levels >= 2.0) {
        float band = min(floor(dot(rgb, W) * levels), levels - 1.0);
        rgb = float3(band / (levels - 1.0));
    }
    if (edgeMix > 0.0) {
        float e = edgeAt(coord);
        float3 img;
        if (edgeMode < 0.5) img = float3(e);                 // white on black
        else if (edgeMode < 1.5) img = float3(1.0 - e);      // black on white
        else img = mix(rgb, edgeColor, e);                   // over the picture
        rgb = mix(rgb, img, edgeMix);
    }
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
fun Modifier.mediaEffects(e: Effects, lut: CubeLut?, palette: FloatArray? = null): Modifier {
    val lutOn = lut != null && e.lutStrength > 0f
    if (!(e.active || lutOn) || Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return this
    return this.then(effectLayer(e, if (lutOn) lut else null, palette))
}

private val EMPTY_PALETTE = FloatArray(MAX_GROUPS * 3)

@RequiresApi(Build.VERSION_CODES.TIRAMISU)
private fun effectLayer(e: Effects, lut: CubeLut?, palette: FloatArray?): Modifier {
    val s = EffectShader.shader ?: return Modifier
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

    val effect = RenderEffect.createRuntimeShaderEffect(s, "content").asComposeRenderEffect()
    return Modifier.graphicsLayer { renderEffect = effect }
}

/** The picture's own colours for the colour-groups effect (k-means on a small copy), or null. */
@Composable
fun rememberPalette(model: Any?, e: Effects): FloatArray? {
    if (!e.groups || model == null) return null
    val context = LocalContext.current
    var palette by remember(model, e.groupCount) { mutableStateOf<FloatArray?>(null) }
    LaunchedEffect(model, e.groupCount) {
        palette = PaletteMaker.fromModel(context, model, e.groupCount)
    }
    return palette
}

private val EYE = Color(235, 70, 50)

/**
 * The chosen composition grids over the picture's on-screen bounds (they follow zoom and pan).
 * Lines are hairlines, 1 device pixel (or 2 with [thick]), each grid in its own colour as on
 * the desktop, with no shadow.
 */
@Composable
fun GuidesOverlay(guides: List<GuideSel>, opacity: Float, thick: Boolean, bounds: () -> Rect) {
    Canvas(Modifier.fillMaxSize()) {
        val r = bounds()
        if (guides.isEmpty() || r.isEmpty) return@Canvas
        val stroke = Stroke(width = if (thick) 2f else 1f)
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
                drawPath(path, def.color.copy(alpha = opacity), style = stroke)
                for (e in eyes) drawCircle(EYE.copy(alpha = opacity), radius = if (thick) 5f else 4f, center = e)
            }
        }
    }
}
