# Ova Viewer for Android

A minimal Ova Viewer for phones (tested target: Samsung Galaxy A57). Native Kotlin + Jetpack Compose; it shares ideas with the desktop app, not code.

**Now:**
- **Folders:** open or add folders; random / name / newest order; show pictures, videos and PDFs, or any mix of them.
- **Viewer:** swipe and zoom, slideshow (a video plays to its end before the show moves on), random jump.
- **Bottom bar:** labelled launchers, each opening its own panel: View (rotate / flip), Guides, Effects, More.
- **Effects** (Android 13+): grayscale, contrast, brightness, value filter, and `.cube` LUTs from a LUT folder with a strength setting. They apply to pictures, videos and PDF covers.
- **Guides:** all 21 desktop composition grids as 1 px hairlines, combinable and turnable.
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
gradlew installDebug
```

This builds the app and installs it on the connected phone or the running emulator (`emulator -avd ova_a57`).

**[GUIDE.md](GUIDE.md)** covers the rest:
- the daily commands
- where the SDK and emulator live (`I:\Android`)
- phone and emulator testing
- troubleshooting
- Gradle explained for Maven users

The tools run natively on Windows, with no WSL or Docker needed.
