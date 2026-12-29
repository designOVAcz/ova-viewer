package com.ovaviewer.app.paint

import android.content.Context
import org.json.JSONObject

/**
 * The brush definitions shared with the desktop: assets/brushes.json, written by
 * tools/gen_brush_defs.py from the desktop's own code (drawing/brushes.DEFAULT_SETTINGS and
 * the Brush panel's sliders). One source for the defaults and ranges of every setting, the
 * tips in the panel's order, the modes and the layer blend modes - so a default tuned on the
 * desktop is the phone's default too, and a tip the phone does not have yet is at least a
 * known name here (see [tips]).
 *
 * Units are the desktop's: percent where the panel shows %, ‰ for hair_width, px for sizes.
 * [defaultBrush] turns them into [BrushSettings]' shares (0..1), keeping the phone's own
 * value where its engine draws differently (see OVERRIDES).
 */
object BrushDefs {
    /** One setting as the desktop knows it. */
    data class Setting(val key: String, val default: Any?, val label: String?, val min: Double?,
                       val max: Double?, val unit: String?, val help: String?)

    /** A built-in tip: its desktop id (':hairs' ...), name, engine and the settings its panel shows. */
    data class Tip(val id: String, val name: String, val engine: String, val settings: List<String>)

    @Volatile private var loaded: Loaded? = null

    private class Loaded(val settings: Map<String, Setting>, val tips: List<Tip>, val modes: List<String>,
                         val blendModes: List<String>, val sizeMaxPx: Int, val hairSizeCapPx: Int)

    private fun load(context: Context): Loaded {
        loaded?.let { return it }
        val text = context.assets.open("brushes.json").bufferedReader().use { it.readText() }
        val root = JSONObject(text)
        val s = root.getJSONObject("settings")
        val settings = LinkedHashMap<String, Setting>()
        for (key in s.keys()) {
            val o = s.getJSONObject(key)
            settings[key] = Setting(
                key, o.opt("default"), o.optString("label", null),
                if (o.has("min")) o.getDouble("min") else null, if (o.has("max")) o.getDouble("max") else null,
                o.optString("unit", null), o.optString("help", null))
        }
        val tips = ArrayList<Tip>()
        val t = root.getJSONArray("tips")
        for (i in 0 until t.length()) {
            val o = t.getJSONObject(i)
            val own = o.getJSONArray("settings")
            tips += Tip(o.getString("id"), o.getString("name"), o.getString("engine"),
                        List(own.length()) { own.getString(it) })
        }
        fun strings(name: String): List<String> {
            val a = root.getJSONArray(name); return List(a.length()) { a.getString(it) }
        }
        return Loaded(settings, tips, strings("modes"), strings("blend_modes"),
                      root.optInt("size_max_px", 1000), root.optInt("hair_size_cap_px", 400)).also { loaded = it }
    }

    fun settings(context: Context): Map<String, Setting> = load(context).settings
    fun tips(context: Context): List<Tip> = load(context).tips
    fun modes(context: Context): List<String> = load(context).modes
    fun blendModes(context: Context): List<String> = load(context).blendModes
    /** The biggest brush the desktop allows, px. */
    fun sizeMaxPx(context: Context): Int = load(context).sizeMaxPx

    /** A setting's desktop default as a number (0.0 when it is not one). */
    fun number(context: Context, key: String, fallback: Double = 0.0): Double =
        (load(context).settings[key]?.default as? Number)?.toDouble() ?: fallback

    /** A percent setting as a share 0..1. */
    private fun share(context: Context, key: String, fallback: Double) = number(context, key, fallback * 100) / 100.0

    /**
     * The phone's own values where its engine is not the desktop's (a change here is a
     * deliberate look, not drift): the phone's bristles are drawn as CPU lines and read
     * thinner at the desktop's 8 ‰, so they keep 2 %; its stamps keep a closer 12 % spacing.
     */
    private val OVERRIDES = setOf("hair_width", "spacing")

    /** The default [BrushSettings], from the desktop's defaults (see OVERRIDES). */
    fun defaultBrush(context: Context): BrushSettings {
        val base = BrushSettings()
        fun pct(key: String, own: Float) = if (key in OVERRIDES) own else share(context, key, own.toDouble()).toFloat()
        fun int(key: String, own: Int) = number(context, key, own.toDouble()).toInt()
        return base.copy(
            hairs = int("hair_count", base.hairs),
            hairWidth = if ("hair_width" in OVERRIDES) base.hairWidth else (number(context, "hair_width", 8.0) / 1000.0).toFloat(),
            wet = pct("hair_wet", base.wet),
            spacing = pct("spacing", base.spacing),
            scatter = pct("scatter", base.scatter),
            sizeJitter = pct("size_jitter", base.sizeJitter),
            angleJitter = number(context, "angle_jitter", base.angleJitter.toDouble()).toFloat(),
            hueJitter = pct("hue_jitter", base.hueJitter),
            satJitter = pct("sat_jitter", base.satJitter),
            valJitter = pct("val_jitter", base.valJitter),
            smoothing = pct("smoothing", base.smoothing),
            firmness = int("pressure_curve", base.firmness),
            sprayDensity = int("spray_density", base.sprayDensity),
            spraySpeck = number(context, "spray_speck", base.spraySpeck.toDouble()).toFloat(),
            spraySpread = int("spray_spread", base.spraySpread),
            smearGrab = pct("smear_grab", base.smearGrab),
            smearEdge = pct("smear_edge", base.smearEdge),
            ice = pct("push_ice", base.ice),
            pigment = (load(context).settings["pigment"]?.default as? Boolean) ?: base.pigment,
            noiseSize = int("noise_size", base.noiseSize),
            noiseColour = pct("noise_color", base.noiseColour),
            distortSize = int("distort_size", base.distortSize),
            distortShift = int("distort_shift", base.distortShift),
            distortSplit = int("distort_split", base.distortSplit),
            sharpenRadius = int("sharpen_radius", base.sharpenRadius),
            body = pct("body", base.body),
            heap = pct("heap", base.heap),
            comb = pct("comb", base.comb),
            flatWidth = pct("flat_width", base.flatWidth),
            flatStreaks = pct("flat_streaks", base.flatStreaks),
            flatDry = pct("flat_dry", base.flatDry),
            flatWet = pct("flat_wet", base.flatWet),
            sharpenThreshold = int("sharpen_threshold", base.sharpenThreshold),
            fanHairs = int("fan_hairs", base.fanHairs),
            fanWidth = pct("fan_width", base.fanWidth),
            fanInner = pct("fan_inner", base.fanInner),
            fanVary = pct("fan_vary", base.fanVary),
            waterWet = pct("water_wet", base.waterWet),
            waterEdge = pct("water_edge", base.waterEdge),
            waterGrain = pct("water_grain", base.waterGrain),
            waterBleed = pct("water_bleed", base.waterBleed),
            waterPaper = pct("water_paper", base.waterPaper),
            waterBody = pct("water_body", base.waterBody),
        )
    }

    /** Where the phone's compiled-in defaults differ from the desktop's: "key: phone -> desktop". */
    fun drift(context: Context): List<String> {
        val own = BrushSettings()
        val shared = defaultBrush(context)
        val out = ArrayList<String>()
        fun cmp(name: String, a: Any, b: Any) { if (a != b) out += "$name: $a -> $b" }
        cmp("hairs", own.hairs, shared.hairs); cmp("wet", own.wet, shared.wet)
        cmp("smoothing", own.smoothing, shared.smoothing); cmp("sprayDensity", own.sprayDensity, shared.sprayDensity)
        cmp("spraySpeck", own.spraySpeck, shared.spraySpeck); cmp("smearGrab", own.smearGrab, shared.smearGrab)
        cmp("smearEdge", own.smearEdge, shared.smearEdge); cmp("ice", own.ice, shared.ice)
        cmp("fanHairs", own.fanHairs, shared.fanHairs); cmp("fanWidth", own.fanWidth, shared.fanWidth)
        cmp("fanVary", own.fanVary, shared.fanVary); cmp("waterWet", own.waterWet, shared.waterWet)
        cmp("waterEdge", own.waterEdge, shared.waterEdge); cmp("waterGrain", own.waterGrain, shared.waterGrain)
        cmp("waterBleed", own.waterBleed, shared.waterBleed); cmp("waterPaper", own.waterPaper, shared.waterPaper)
        cmp("waterBody", own.waterBody, shared.waterBody)
        return out
    }
}
