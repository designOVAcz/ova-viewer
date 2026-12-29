package com.ovaviewer.app.data

import android.content.Context
import android.net.Uri

enum class Order { RANDOM, NAME, NEWEST }

/** A composition grid laid over the picture: its key (see CompGrids) and orientation bits. */
data class GuideSel(val key: String, val orient: Int = 0)

/** Small settings store: folders and viewer options survive restarts. */
class Prefs(context: Context) {
    private val p = context.getSharedPreferences("ova", Context.MODE_PRIVATE)

    var folders: List<Uri>
        get() = p.getString("folders", null)
            ?.split('\n')?.filter { it.isNotBlank() }?.map(Uri::parse)
            ?: emptyList()
        set(v) = p.edit().putString("folders", v.joinToString("\n")).apply()

    /** Folders opened lately, the newest first (the start screen's Recent; their access is kept). */
    var recentFolders: List<Uri>
        get() = p.getString("recentFolders", null)?.split('\n')?.filter { it.isNotBlank() }?.map(Uri::parse) ?: emptyList()
        set(v) = p.edit().putString("recentFolders", v.joinToString("\n")).apply()

    /** 💼 Projects opened or saved lately, the newest first: where each is, and its name. */
    var recentProjects: List<Pair<Uri, String>>
        get() = p.getString("recentProjects", null)?.split('\n')?.filter { it.isNotBlank() }?.map {
            Uri.parse(it.substringBefore('\t')) to it.substringAfter('\t', "project.ova")
        } ?: emptyList()
        set(v) = p.edit().putString("recentProjects", v.joinToString("\n") { "${it.first}\t${it.second.replace('\t', ' ').replace('\n', ' ')}" }).apply()

    var order: Order
        get() = runCatching { Order.valueOf(p.getString("order", null)!!) }.getOrDefault(Order.RANDOM)
        set(v) = p.edit().putString("order", v.name).apply()

    var recursive: Boolean
        get() = p.getBoolean("recursive", true)
        set(v) = p.edit().putBoolean("recursive", v).apply()

    var intervalSec: Float
        get() = p.getFloat("interval", 3f)
        set(v) = p.edit().putFloat("interval", v).apply()

    var gridColumns: Int
        get() = p.getInt("gridColumns", 3)
        set(v) = p.edit().putInt("gridColumns", v).apply()

    /** Which kinds of files are shown (desktop: the file-type filter). */
    var kinds: Set<Kind>
        get() = p.getStringSet("kinds", null)
            ?.mapNotNull { runCatching { Kind.valueOf(it) }.getOrNull() }?.toSet()
            ?.ifEmpty { null } ?: Kind.entries.toSet()
        set(v) = p.edit().putStringSet("kinds", v.map { it.name }.toSet()).apply()

    var guides: List<GuideSel>
        get() = p.getString("guides", null)?.split(',')?.filter { it.isNotBlank() }?.map {
            GuideSel(it.substringBefore(':'), it.substringAfter(':', "0").toIntOrNull() ?: 0)
        } ?: listOf(GuideSel("thirds"))
        set(v) = p.edit().putString("guides", v.joinToString(",") { "${it.key}:${it.orient}" }).apply()

    var guideOpacity: Float
        get() = p.getFloat("guideOpacity", 0.85f)
        set(v) = p.edit().putFloat("guideOpacity", v).apply()

    /** ▦ The guide lines' thickness, device px (1: a hairline). */
    var guideWidth: Float
        get() = p.getFloat("guideWidth", 1f)
        set(v) = p.edit().putFloat("guideWidth", v).apply()

    /** ✍ The stylus pressure that counts as a full press (1: the pen's whole range). */
    var penTop: Float
        get() = p.getFloat("penTop", 1f)
        set(v) = p.edit().putFloat("penTop", v).apply()

    /** ▦ One colour for all the guide lines (ARGB), 0: each grid its own. */
    var guideColour: Int
        get() = p.getInt("guideColour", 0)
        set(v) = p.edit().putInt("guideColour", v).apply()

    var lutFolder: Uri?
        get() = p.getString("lutFolder", null)?.let(Uri::parse)
        set(v) = p.edit().putString("lutFolder", v?.toString()).apply()

    var lutUri: Uri?
        get() = p.getString("lutUri", null)?.let(Uri::parse)
        set(v) = p.edit().putString("lutUri", v?.toString()).apply()

    var lutStrength: Float
        get() = p.getFloat("lutStrength", 1f)
        set(v) = p.edit().putFloat("lutStrength", v).apply()

    /** The Pick button: stays on, every touch a colour (true), or one colour and back to painting. */
    var pickStays: Boolean
        // one colour, then back to painting, by default (the user); a new key so an old "on" is not kept
        get() = p.getBoolean("pickStays2", false)
        set(v) = p.edit().putBoolean("pickStays2", v).apply()

    /** ▦ The colour box as a grid of steps (else the field), its step size and ◐ grey view. */
    var pickerGrid: Boolean
        get() = p.getBoolean("pickerGrid", false)
        set(v) = p.edit().putBoolean("pickerGrid", v).apply()
    var pickerStep: Int
        get() = p.getInt("pickerStep", 3)
        set(v) = p.edit().putInt("pickerStep", v).apply()
    var pickerGrey: Boolean
        get() = p.getBoolean("pickerGrey", false)
        set(v) = p.edit().putBoolean("pickerGrey", v).apply()

    /** ⏳ The slideshow's time: a 1 px yellow line along the bottom and the time readout. */
    var slideshowTimeLine: Boolean
        get() = p.getBoolean("slideshowTimeLine", true)
        set(v) = p.edit().putBoolean("slideshowTimeLine", v).apply()

    /** The name and info text at the top (viewer and painting). */
    var showInfo: Boolean
        get() = p.getBoolean("showInfo", true)
        set(v) = p.edit().putBoolean("showInfo", v).apply()
}
