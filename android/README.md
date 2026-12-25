# Ova Viewer for Android

A minimal Ova Viewer for phones (tested target: Samsung Galaxy A57). Native Kotlin + Jetpack Compose; it shares ideas with the desktop app, not code.

**Now:**
- **Folders:** open or add folders; random / name / newest order; show pictures, videos and PDFs, or any mix of them.
- **Viewer:** swipe and zoom, slideshow (a video plays to its end before the show moves on) with a ⏳ 1 px yellow time line and a `0:07 / 0:30` readout, random jump.
- **Pictures:** JPEG (also .jfif, .jpe, .pjpeg, .pjp), PNG, APNG, GIF, WebP, BMP, HEIC / HEIF, AVIF.
- **Subtitles:** a `.srt` or `.vtt` beside a video is shown (same name, or the name plus a language such as `clip English.vtt`), with a CC button to hide it.
- **Painting:** brushes (bristle, round, texture, spray, 💧 watercolour), a Dry setting for the bristles (bare streaks), Smudge, Mix, Smear, Push, Erase, a Water brush (re-wets the paint and lets it run), 🌫 Noise, ⚡ Distort and 🪭 Fan; layers with hide-all and merge down; a Transform tool (move, scale, turn a layer; nudge arrows); the picked colour shown as a square with its code; 📸 the effects burnt into a new layer; ⌇ the picture's edges onto a new layer; the colour box as the desktop's ▦ grid of steps (with ◐ values).
- **Projects (.ova):** saved from the painting (💼, to Documents/Ova Viewer) in the desktop's format, and opened from the list (desktop projects too, through their saved layer images).
- **Songs:** music files in the list play in the viewer and go on where they were left.
- **Panels:** docked at the bottom (or side), or popped out as floating windows: dragged anywhere, folded to their title, several at once.
- **Bottom bar:** labelled launchers, each opening its own panel: View (rotate / flip), Guides, Effects, More.
- **Effects** (Android 13+): grayscale, contrast, brightness, value filter (true values in even CIE L* steps, or the old luma bands), 🦚 iridescence, 🍭 color rules (harmonies, variants, 🎲), numbers on the value / group / family areas, 🎞 grain, edges, colour groups, an on / off switch for the whole stack, and `.cube` LUTs from a LUT folder with a strength setting. They apply to pictures, videos and PDF covers.
- **Guides:** all 21 desktop composition grids as 1 px hairlines, combinable and turnable. The Guides button is an on / off switch.
- **Video:** with a seek bar.
- **PDF reader.**
- **Thumbnail grid:** pinch for columns, with video and PDF badges.
- **"Open with"** for pictures, videos and PDFs.

**Next ideas:**
- draggable perspective vanishing points
- EPUB / CBZ
- effects in the PDF reader

## Build and run

```bat
cd android
gradlew installProRelease
```

This builds the app and installs it on the connected phone or the running emulator (`emulator -avd ova_a57`).

Two apps come out of the one code (`pro`: the paid one; `free`: `installFreeRelease`, see `Tier.kt`); the split itself is off until the Play release.

Use the release build for painting: it is optimised (R8), and the pixel brushes and impasto run much faster than in `installDebug`, which is for debugging. Both are signed with the same debug key, so either installs over the other.

**[GUIDE.md](GUIDE.md)** covers the rest:
- the daily commands
- where the SDK and emulator live (`I:\Android`)
- phone and emulator testing
- troubleshooting
- Gradle explained for Maven users

The tools run natively on Windows, with no WSL or Docker needed.
