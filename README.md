# Ova Viewer

**Study from your pictures: view, time, paint.**

A fast media viewer and painting companion for Windows, built with PySide6. Images, PDFs, EPUBs, comics, GIFs, videos and music in one window, with layered painting tools and a non-destructive effects stack.

---

## Features

**Studying**
- ◧⏱ **Study session**: pick a folder, a time for a picture and how many. Each picture comes up with a blank canvas beside it; when its time is up the study is kept (the picture and your painting side by side) and the next one comes. At the end, all of them on one sheet. From the welcome card (Study) or the status bar's right-click menu; the sessions are kept in `Pictures\Ova Viewer studies`
- **Look | Paint** at the right of the status bar: Look puts the paint tools away, Paint puts the folder and slideshow tools away. Click the lit one again and every tool shows, as before
- 👋 A welcome card at the first start: Look, Practice, Paint, Study

**Viewing**
- 🖼 Images (JPEG incl. .jfif / .jpe / .pjpeg, PNG / APNG, WebP, AVIF, JPEG XL, TIFF, BMP, JPEG 2000), 📄 PDF (book spreads), 📚 EPUB, 🗜 CBR/CBZ, 🎞 GIF/WebP animations, 🎬 video
- ▦ Thumbnail grid (**G**): instant on huge folders, zoom and pan like PureRef, with a fly-through slideshow
- ⚡ Slideshow and film playback (seconds or fps), ⏳ a 1 px yellow time line along the status bar for timed gesture drawing, ⏭ autoplay-next, 🔁 loop. Videos: ← → seek, ↑ ↓ previous / next clip
- 🔍 Zoom, pan, rotate, flip, fullscreen: drawn on the GPU while the view moves, with each layer kept as one picture-resolution image, so they are instant even over a big painting. ⟲ shows the real size (100 %), click again to fit. Two-finger Wacom / touchpad pan works at any zoom
- ➕ Add mode for combining folders, 🗂 file-type filter, history, alphabetical or random order

**Music**
- ♪ MP3, FLAC, WAV, M4A, AAC, OGG, Opus, WMA with cover art and tags
- Song list in the grid with track lengths. Playback continues while minimised and while you browse

**Painting**
- ✏ Freehand brush (**B**) with pen pressure, tilt and the pen's eraser end
- 🖌 Textured brush tips (load PNG packs), plus built-in Round, Soft (adjustable softness), Bristles, Rake, Dust and Spray
- Brush modes: Paint, Blend, Smudge, History, Pick blend, Erase, 🌊 **Smear** (hair-style transport of paint) and 🧊 **Push** (liquify, with an "ice" crack option), 🌫 Noise, ⚡ Distort and 🪭 **Fan** (the stroke pivots on where it started: rays, fading specks, arcs or a solid sweep)
- **Brush blend** for Paint and History: Multiply, Screen, Overlay, Soft / Hard Light, Darken, Lighten, Color Dodge / Burn, Difference, blending the stroke with everything under it (History in a blend mode mixes the original picture back into the painting)
- Lines, polylines, lasso / polygon / shape fills, ⬚ select and transform, ✂ crop
- Lines are paint (brushes smudge and blend them) or guides drawn over it. In a brush mode other than Paint, the line tools run the brush along the line, and the shape tools run it over the whole shape, kept inside it (a lasso in Blend softens just that area; in Erase it cuts it out)
- 🌈 **Gradient**: linear or radial, the pen colour fading out or into a second colour, mixed in OKLab and dithered (no banding). A guide line shows where it runs while you drag (**Shift**: 15° steps). Shapes can fill with it too. On a Multiply / Overlay layer it shades or lights the painting
- 📝 New sketch and ◧ **Studio**: a grey canvas beside the picture for copying from reference. **Right-click 📝** for a sketch of a chosen size (Full HD, 4K, A4 / A3 at 300 dpi, 8K, or your own): up to 6144 px it is painted pixel for pixel, and 💾 saves it at exactly its size

**Other programs**
- 🗂 **PSD with layers** (💾 menu): one file Photoshop, Krita, Clip Studio, Affinity and others open with the layers apart, each with its name, opacity, blend mode and whether it shows; the picture is the bottom layer
- **Colour profiles**: a picture in Adobe RGB, Display P3 or any other profile is shown as it is meant (converted to sRGB when opened), and saved PNGs and PSDs say they are sRGB

**Layers**
- 📚 Layers (**L**) with opacity, blend modes, visibility and import of PNGs
- ⛰ **Impasto**: per-layer paint relief (grooves, raised edges, gloss), lit on the GPU
- 📸 Snapshot to layer. Undo per layer

**Colour**
- 💉 Eyedropper (**I**) with a live preview, a palette panel (3 rows) and auto-extract
- A **second colour** beside the pen colour (as a paint program's background colour): the 🌈 gradient's other end. **Alt+click** a swatch or with the eyedropper to set it, **X** swaps the two
- 🟥 A floating, resizable swatch of the current colour. **F8** picks a colour from anywhere on screen

**Effects** (non-destructive)
- Grayscale, contrast, gamma, curves, 🎞 CUBE LUTs (GPU)
- Value filter, colour groups, object groups, edge detection, form lines, each with its own opacity

**Saving**
- 💾 The view, the painting only (transparent) or both, at 1×, 2× or 4×, painted again at full resolution
- 💼 Projects (`.ova`, **Ctrl+S**): the picture, Studio / sketch mode, every layer and mark, the palette and the view in one file. Open it later and carry on painting, with undo

See [SHORTCUTS.md](SHORTCUTS.md) for keyboard shortcuts.

---

## Installation

Requires **Python 3.15** on Windows.

```bat
git clone https://github.com/designOVAcz/ova-viewer.git
cd ova-viewer
py -3.15 -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
python main.py
```

GPU features use OpenCL (`pyopencl`). Without a working driver, the CPU is used instead.

## Build an executable

Run `build_exe.bat`. The output is `dist/Ova Viewer/Ova Viewer.exe` (keep the folder together).

## Versioning

The version comes from git tags (SemVer, e.g. `v1.2.0`). Commits after a tag get `1.2.0+3.gabc1234`. It shows in the status bar and in the exe's properties.

---

## Screenshot

![Main Window](screenshots/main_window.png)

## License

MIT License.
