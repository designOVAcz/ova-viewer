package com.ovaviewer.app.paint

import android.graphics.Bitmap

/**
 * 🎮 A stroke laid on the graphics card (the GPU canvas's third stone). The brushes keep what
 * makes them themselves - the spacing, the jitter, the paint running out, each hair's way and
 * its dry places - and hand only the drawing over: a dab (the tip's mask, tinted) or a hair's
 * line, in picture pixels, in the order laid. The card draws them straight into the layer's
 * texture, which the screen shows; when the stroke ends its box is read back into the layer's
 * bitmap once (undo, saving and the other brushes work from that, as before).
 *
 * Until then the bitmap does not have the stroke: a brush that reads the paint under it as
 * it goes (wet hairs, Mix, Smudge ...) is not laid this way.
 */
interface CardSink {
    /** The tip [mask] (its alpha) [w] x [h] px round ([cx], [cy]), turned [deg], in [rgb] at [alpha] 0..1. */
    fun dab(mask: Bitmap, cx: Float, cy: Float, w: Float, h: Float, deg: Float, rgb: Int, alpha: Float)
    /** From now the dabs take their colour from [tile] by the picture's pixel (colour jitter: every speck its own). */
    fun speckle(tile: Bitmap) {}
    /** A triangle in [argb], fading along it: [t0] .. [t2] 0..1 at its corners, at 0 only [low] of the colour's strength. */
    fun tri(x0: Float, y0: Float, t0: Float, x1: Float, y1: Float, t1: Float, x2: Float, y2: Float, t2: Float, argb: Int, low: Float) {}
    /** A line [width] px wide with round ends, in [argb] (straight, with its alpha). */
    fun line(x0: Float, y0: Float, x1: Float, y1: Float, width: Float, argb: Int)
    /**
     * 🖌 Colour jitter "every speck" on a hair: from now the hairs laid by [lineFine] carry fine
     * streaks of [tile]'s colours (the palette's speckle) across them, each as its difference
     * from [mean] - a hair carrying wet paint keeps it.
     */
    fun streaks(tile: Bitmap, mean: Int) {}
    /** A hair (as [line]), the [hair]-th of its brush: the same hair the same streaks all along. */
    fun lineFine(x0: Float, y0: Float, x1: Float, y1: Float, width: Float, argb: Int, hair: Int) =
        line(x0, y0, x1, y1, width, argb)
    /**
     * ⛰ Impasto: the brush at ([x], [y]), moving the way ([mx], [my]) (unit), pushes the paint
     * under it (see gl/GlPlough): its swatch [mask] (alpha) in its own frame - [fu], [fv]: picture
     * px -> the mask's uv, rows of an affine map -, [rad] half its width across, [reach] how far
     * the swatch reaches from (x, y); paint above [level] (coverage) is scraped, [strength] of it
     * this step. Only a sink that [ploughs] does anything with it.
     */
    fun plough(x: Float, y: Float, mx: Float, my: Float, fu: FloatArray, fv: FloatArray, mask: Bitmap,
               rad: Float, reach: Float, level: Float, strength: Float) {}
    /** Whether [plough] pushes paint (a stroke on an impasto layer with Move, on the card). */
    val ploughs: Boolean get() = false
    /** What was handed over so far drawn (once a batch of touch points). */
    fun flush()
    /** The stroke is done: the rest drawn, its box read back into the layer's bitmap. */
    fun end()
}

/** 👆🌀 Smudge / the round Mix worked on the card (gl/GlSmudge): a dab at a time, the brush's own soft mask. */
interface CardSmudge {
    /** A dab at ([cx], [cy]) at strength [k0] (the brush's, by the pressure); a shape tip turned by ([c], [s]). */
    fun dab(cx: Int, cy: Int, k0: Float, c: Float = 1f, s: Float = 0f)
    fun flush()
    fun end()
}

/** 🌫⚡ Noise / Distort worked on the card (gl/GlPixels): the brush's round dabs, the effect a pixel. */
interface CardPixels {
    /** A dab round ([cx], [cy]), radius [r], at strength [k] (the pressure's). */
    fun dab(cx: Float, cy: Float, r: Float, k: Float, c: Float = 1f, s: Float = 0f)
    fun flush()
    fun end()
}

/** 🧊 Push worked on the card (gl/GlPush): a step of the brush at a time. */
interface CardPush {
    /** The round brush at ([cx], [cy]) moved on by ([mx], [my]) at strength [str]. */
    fun step(cx: Float, cy: Float, mx: Float, my: Float, str: Float, c: Float = 1f, s: Float = 0f)
    fun flush()
    fun end()
}

/** 🔪 The palette knife laid on the card (gl/GlKnife): the band's pieces as triangles of the blade's strip. */
interface CardKnife {
    /** [vertices] corners of triangles in [v] (x, y, how far along the blade 0..1), laid at [alpha]. */
    fun tris(v: FloatArray, vertices: Int, alpha: Float)
    /** What was laid since last time shown: over the layer's paint as it was. */
    fun lay()
    fun end()
}

/** 🌊 Smear worked on the card (gl/GlSmear): a step of the brush at a time, its hairs there. */
interface CardSmear {
    /** The brush at ([x], [y]), half its width across the way ([nx], [ny]), with this step's rates (see SmearStroke.step). */
    fun step(x: Float, y: Float, nx: Float, ny: Float, kA: Float, kPull: Float, decay: Float, str: Float)
    fun flush()
    fun end()
}

/** 💧 Watercolour's wash worked on the card (gl/GlWash): the dabs' wet area and pigment, laid again a touch event at a time. */
interface CardWash {
    /** A dab round ([cx], [cy]) reaching [rr] px with pigment [pig]; a shape tip turned by ([c], [s]) at [scale] (the pressure's). */
    fun dab(cx: Float, cy: Float, rr: Float, pig: Float, c: Float, s: Float, scale: Float)
    fun flush()
    fun end()
}

/** ✏ ✎ ✒ Charcoal, Pencil or Ink laid on the card (gl/GlDry). */
interface CardDry {
    /**
     * A dab: the stick's middle, its half length [radius], lying along ([ax], [ay]); pressed [press] (opacity x
     * pressure) at [opacity]. [ragged] >= 0: how torn its edge is here (ink: by its size), [wander]: ink's outline.
     */
    fun dab(cx: Float, cy: Float, radius: Float, ax: Float, ay: Float, press: Float, opacity: Float, ragged: Float, wander: Float)
    fun flush()
    fun end()
}

/** Where a stroke can be laid on the card (the paint screen's GPU canvas, while it shows). */
interface Card {
    /** A sink for a stroke on [layer] ([erase]: it takes paint away), or null: lay it as before. */
    fun sink(doc: PaintDoc, layer: PaintLayer, erase: Boolean): CardSink?
    /** ⛰ A sink for a Paint stroke on impasto [layer] that pushes the paint it passes (Move), or null: [sink]. */
    fun plough(doc: PaintDoc, layer: PaintLayer): CardSink? = null
    /** Smudge ([blend] false) or Mix on [layer] with a round brush of radius [r], or null: as before. */
    fun smudge(doc: PaintDoc, layer: PaintLayer, r: Int, blend: Boolean, pigment: Boolean, strength: Float,
               tip: Bitmap? = null, tipW: Float = 0f, tipH: Float = 0f): CardSmudge? = null
    /** Noise ([kind] 0) or Distort (1) on [layer] with its settings (see GlPixels.FRAG), or null: as before. */
    fun pixels(doc: PaintDoc, layer: PaintLayer, kind: Int, ints: IntArray, floats: FloatArray,
               tip: Bitmap? = null, tipW: Float = 0f, tipH: Float = 0f): CardPixels? = null
    /** Push on [layer] with a round brush of radius [r] and [ice], or null: as before. */
    fun push(doc: PaintDoc, layer: PaintLayer, r: Int, ice: Float, tip: Bitmap? = null, tipW: Float = 0f, tipH: Float = 0f): CardPush? = null
    /** A stroke on [layer] in brush blend mode [mode] (PaintBlend's order): a sink for the brush's own engine, or null. */
    fun blend(doc: PaintDoc, layer: PaintLayer, mode: Int): CardSink? = null
    /** The knife on [layer] with its blade's [strip] (colour and thickness across it), or null: as before. */
    fun knife(doc: PaintDoc, layer: PaintLayer, strip: Bitmap): CardKnife? = null
    /** Smear on [layer]: [n] hairs with their weights [rim], what stands out ([edge], 0..255) and how firmly it is grabbed. */
    fun smear(doc: PaintDoc, layer: PaintLayer, n: Int, rim: FloatArray, edge: Float, grab: Float): CardSmear? = null
    /** Water alone over [layer] along [path] ([pathN] points), [reach] px round it: true when the card did it. */
    fun soften(doc: PaintDoc, layer: PaintLayer, path: FloatArray, pathN: Int, reach: Float, size: Float, water: Float): Boolean = false
    /**
     * A watercolour wash on [layer]. [p]: wet, edges, granulate, bleed, body, the brush's radius, the rim's blur px,
     * the colour in linear light (3) and itself (3); [seed] the stroke's own; [paper] the paper's 512 px tile.
     */
    fun wash(doc: PaintDoc, layer: PaintLayer, p: FloatArray, seed: Int, paper: FloatArray,
             tip: Bitmap? = null, tipW: Float = 0f, tipH: Float = 0f): CardWash? = null
    /** A wash (see [wash]) as the engine of a blend mode's stroke: laid into [blend]'s buffer (a sink [blend] gave). */
    fun washInto(blend: CardSink, p: FloatArray, seed: Int, paper: FloatArray,
                 tip: Bitmap? = null, tipW: Float = 0f, tipH: Float = 0f): CardWash? = null
    /** A dry-media stroke on [layer]: [kind] 0 charcoal, 1 pencil, 2 ink, in [rgb], with [p] (DryStroke.params). */
    fun dry(doc: PaintDoc, layer: PaintLayer, kind: Int, rgb: Int, p: FloatArray): CardDry? = null
    /** Whether the card lights impasto itself (then a stroke on an impasto layer can be laid on it). */
    fun lights(doc: PaintDoc): Boolean = false
    /** The stroke under way is dropped (a pinch): the layer is as its bitmap has it. */
    fun abort()
}
