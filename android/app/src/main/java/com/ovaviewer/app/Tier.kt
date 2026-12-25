package com.ovaviewer.app

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue

/**
 * ⭐ The free / paid split for the Play Store: one code, two apps (the `free` and `pro`
 * product flavours in build.gradle.kts - `com.ovaviewer.app.free` and `com.ovaviewer.app`).
 *
 * Every place that could be paid-only asks [Tier.has] (or `vm.allow`, which also tells the
 * user) for a [Feature]; nothing else knows about tiers. Until the release the split is off
 * ([GATING]): both builds have everything, so testing covers it all - switch it on, and move
 * features between [FREE] and the rest, when the line is drawn. A debug build can try the free
 * app's limits at any time ([simulateFree], Settings).
 */
enum class Feature(val label: String) {
    REAL_PAINT("Real paint (drying, paint load, canvas texture, wet canvas)"),
    IMPASTO("Impasto"),
    WATERCOLOR("Watercolor"),
    KNIFE("Palette knife"),
    SMEAR("Smear"),
    PUSH("Push"),
    NOISE("Noise"),
    DISTORT("Distort"),
    SHARPEN("Sharpen"),
    FAN("Fan"),
    TEXTURE_TIPS("Texture tips and shape tips"),
    IRIDESCENCE("Iridescence"),
    COLOUR_RULES("Colour rules"),
    EDGES("Edge lines"),
}

object Tier {
    /** Built as the paid app (the `pro` flavour). */
    val paidBuild: Boolean = BuildConfig.PAID

    /** The split switched on. Off until the Play release: both builds have everything. */
    const val GATING = false

    /** Debug: the free app's limits in any build (Settings → "Try the free version"). */
    var simulateFree by mutableStateOf(false)

    /** What the free app keeps of the list above (the rest is Pro). To be settled before the release. */
    val FREE: Set<Feature> = setOf(Feature.EDGES, Feature.NOISE, Feature.FAN)

    val isPro: Boolean get() = paidBuild && !simulateFree

    private val gating: Boolean get() = GATING || simulateFree

    fun has(f: Feature): Boolean = !gating || isPro || f in FREE

    /** The line shown for a feature the free app has not got. */
    fun locked(f: Feature): String = "⭐ ${f.label}: in Ova Viewer Pro"

    /** The label with a star when the feature is Pro-only (for lists of choices). */
    fun mark(label: String, f: Feature?): String = if (f == null || has(f)) label else "$label ⭐"
}
