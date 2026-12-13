# Ova Viewer Android: developer guide

Everything needed to pick this up again: daily commands, where things live, testing on the phone and the emulator, and how Gradle maps onto Maven.

---

## 1. Daily loop (the 90 % case)

```bat
cd C:\tools\random-image-viewer-main\android
adb devices                 :: phone or emulator listed as "device"?
gradlew installProDebug     :: build + install (keeps the app's data; the paid flavour - free: installFreeDebug)
adb logcat *:E              :: only errors; Ctrl+C to stop
```

Then open **Ova Viewer** on the device. After every code change, run `gradlew installDebug` again.

| Want to… | Command |
|---|---|
| Build only | `gradlew assembleProDebug` → `app\build\outputs\apk\pro\debug\app-pro-debug.apk` |
| Build + install | `gradlew installProDebug` (`installFreeDebug`: the free app, `com.ovaviewer.app.free`) |
| Start the app from the PC | `adb shell am start -n com.ovaviewer.app/.MainActivity` |
| Read a crash | `adb logcat -d -b crash` |
| Uninstall | `adb uninstall com.ovaviewer.app` |
| Clean build | `gradlew clean assembleProDebug` |
| Small release APK | `gradlew assembleProRelease` → `app\build\outputs\apk\pro\release\app-pro-release.apk` |
| Android code checks | `gradlew lint` → `app\build\reports\lint-results-debug.html` |
| Dependency tree | `gradlew :app:dependencies --configuration debugRuntimeClasspath` |
| List all tasks | `gradlew tasks` |

The app stays on the phone after you unplug it: it is installed like any app, works offline and doesn't expire.

---

## 2. Where things live

| What | Where |
|---|---|
| Android SDK (adb, emulator, platforms, build-tools) | `I:\Android\sdk` |
| Emulator disks (AVD `ova_a57`) | `I:\Android\avd` |
| Standalone Gradle (only used once to create the wrapper) | `I:\Android\gradle\gradle-8.11.1` |
| Gradle caches + downloaded Gradle versions | `%USERPROFILE%\.gradle` (Maven: `~/.m2`) |
| Android CLI (`android sdk …`) | `%USERPROFILE%\.android\bin\android-cli.exe` |
| JDK | Temurin 21, `C:\Users\ova\AppData\Local\Programs\Eclipse Adoptium\jdk-21.0.12.101-hotspot` |

User environment variables: `ANDROID_HOME=I:\Android\sdk`, `ANDROID_AVD_HOME=I:\Android\avd`, and PATH entries `I:\Android\sdk\platform-tools`, `I:\Android\sdk\emulator`, `I:\Android\sdk\cmdline-tools\latest\bin`.
VS Code terminals only see these after VS Code itself is restarted. In an old terminal:
`set PATH=%PATH%;I:\Android\sdk\platform-tools;I:\Android\sdk\emulator`

**Firewall:** this PC blocks programs from going online unless allowed. Outbound rules exist for `android-cli.exe` and Temurin's `java.exe` (Gradle downloads through it). If a JDK update changes its folder, the rule must be added again.

### Project layout

```
android/
├─ settings.gradle.kts        modules + repositories        (≈ parent pom <modules>, <repositories>)
├─ build.gradle.kts           plugin versions for all modules (≈ parent pom <pluginManagement>)
├─ gradle.properties          build JVM flags, AndroidX switch (≈ .mvn/jvm.config + properties)
├─ local.properties           sdk.dir=I:\Android\sdk — per machine, gitignored
├─ gradlew, gradlew.bat       the wrapper scripts            (≈ mvnw, mvnw.cmd)
├─ gradle/wrapper/            wrapper jar + pinned Gradle version (≈ .mvn/wrapper/)
└─ app/
   ├─ build.gradle.kts        the app module: SDK levels, dependencies (≈ module pom.xml)
   ├─ proguard-rules.pro      R8 shrinker rules for release
   └─ src/main/
      ├─ AndroidManifest.xml  app identity, activity, "Open with" filter
      ├─ res/                 icons, strings, theme
      └─ java/com/ovaviewer/app/
         ├─ MainActivity.kt   entry point
         ├─ OvaApp.kt         app start: image loader setup
         ├─ data/             MediaScanner (folder walk, file kinds), Prefs (settings),
         │                    CubeLut (.cube parser), PdfPages (PDF rendering for Coil)
         └─ ui/               ViewerViewModel (state), OvaRoot (start screen),
                              ViewerScreen (pager, bottom bar, panels), VideoPage,
                              PdfScreen, GridScreen, Effects (AGSL shader, guides overlay),
                              CompGrids (port of the desktop's comp_grids.py)
```

---

## 3. Testing on the A57

**First time only (done once per phone):**
1. Settings → About phone → Software information → tap **Build number** 7×.
2. Settings → **Developer options** → **USB debugging** on.
3. Plug in USB, accept **Allow USB debugging?** on the phone (tick *Always allow from this computer*).

**Each time:** plug in → `adb devices` shows `R5C…  device` → `gradlew installDebug`.

| `adb devices` shows | Meaning / fix |
|---|---|
| nothing | USB debugging off, or USB tethering on; pick *Transferring files* in the USB notification |
| `unauthorized` | accept the prompt on the phone; if it never comes: Developer options → *Revoke USB debugging authorisations*, replug |
| two devices | phone and emulator both connected: `set ANDROID_SERIAL=<phone serial>` or close the emulator |

**Without a cable (Wi-Fi, same network):** Developer options → *Wireless debugging* → *Pair device with pairing code*, then
`adb pair <ip>:<pair-port>` (enter the code), then `adb connect <ip>:<port>` (the port shown on the Wireless debugging screen, not the pairing one).

**Without adb at all:** copy the APK to the phone and tap it in My Files (allow *Install unknown apps* for My Files once).

---

## 4. Testing on the PC (emulator)

```bat
emulator -avd ova_a57
adb push "C:\some\pictures" /sdcard/Pictures/test
gradlew installDebug
```

`ova_a57`: Android 16, 1080×2340, 400 dpi, 4 GB RAM. It is close to the A57's screen, but not its GPU or Samsung's One UI, so check speed and the effects on the phone.
Mouse: click = tap, drag = swipe, **Ctrl + drag** = pinch. The side toolbar has Back, Home, rotate and screenshot.
In the folder picker, the emulator's storage is under the hamburger menu → *sdk_gphone64…*.

---

## 4b. Your desktop brush textures on the phone

```powershell
powershell -File scripts\push_textures.ps1 -Serial RZGL81BP6SZ
```

This copies every texture the desktop app lists (its `brush_textures` setting in the registry) into Ova Viewer's own texture library on that device (`files/brushes`, inside the app). Run it again after adding textures on the desktop.
- **Needs:** a debug build installed, because it writes through `run-as`.
- **Names:** spaces become `_`, and a name used in two folders gets its folder's name in front.
- **Scope:** your phone only; the textures are not part of the app.

In the app, the texture box (tap the **Tip** knob) also has **+ PNGs** and **Folder** to add more, and **Remove**.

---

## 5. Gradle for a Maven person

### The core difference
Maven is **declarative with a fixed lifecycle**: `validate → compile → test → package → install → deploy`, with plugins bound to phases.
Gradle is a **task graph**: each task declares its inputs and outputs; you ask for a task and Gradle runs only what it depends on, skipping anything whose inputs haven't changed (`UP-TO-DATE`). Build files are code (here Kotlin, `.kts`), not XML.

| Maven | Gradle (this project) |
|---|---|
| `pom.xml` | `build.gradle.kts` (per module) + `settings.gradle.kts` (which modules exist) |
| parent POM `<modules>` | `include(":app")` in `settings.gradle.kts` |
| `<repositories>` | `repositories { google(); mavenCentral() }`: same Maven repos and artifact format |
| `<dependencyManagement>` with a BOM `import` | `implementation(platform("androidx.compose:compose-bom:…"))`, then versionless deps |
| scope `compile` | `implementation` (not exposed to consumers) / `api` (exposed, library modules only) |
| scope `provided` | `compileOnly` |
| scope `runtime` | `runtimeOnly` |
| scope `test` | `testImplementation` (JVM unit tests), `androidTestImplementation` (on-device tests) |
| `mvn package` | `gradlew assembleDebug` / `assembleRelease` |
| `mvn install` (to `~/.m2`) | no equivalent needed here. `installDebug` means *install the app on the device* |
| `mvn clean` | `gradlew clean` |
| `mvn test` | `gradlew test` (JVM), `gradlew connectedAndroidTest` (on device) |
| `mvn dependency:tree` | `gradlew :app:dependencies` |
| `mvn -o` (offline) | `gradlew --offline` |
| `mvn -X` | `gradlew --info` / `--debug` / `--stacktrace` |
| profiles (`-P release`) | **build types** (`debug`, `release`) and optionally **product flavours**; these are first-class in Android |
| `~/.m2/repository` | `~/.gradle/caches/modules-2` |
| `~/.m2/settings.xml` | `~/.gradle/gradle.properties` (user-wide); project-wide `gradle.properties` |
| plugin `<version>` in pluginManagement | `plugins { id("…") version "…" }` in the root `build.gradle.kts` |

**Plugins that matter here:**
- `com.android.application` is the **Android Gradle Plugin (AGP)**. It knows how to turn Kotlin and resources into a signed APK, and adds tasks like `assembleDebug`, `installDebug` and `lint`. Its version must fit the Gradle version (AGP 8.7 needs Gradle 8.9+).
- `org.jetbrains.kotlin.android` is the Kotlin compiler.
- `org.jetbrains.kotlin.plugin.compose` is the Jetpack Compose compiler.

### The Gradle wrapper
Maven has one too, the **Maven Wrapper** (`mvnw` / `mvnw.cmd` + `.mvn/wrapper/`). It's official since Maven 3.9, but many teams still rely on an installed `mvn`. In the Gradle world the wrapper is the norm:

- `gradlew.bat` / `gradlew` are small scripts that run `gradle/wrapper/gradle-wrapper.jar`.
- `gradle/wrapper/gradle-wrapper.properties` pins the exact Gradle version (`distributionUrl=…gradle-8.11.1-bin.zip`).
- On first run, the jar downloads that Gradle into `%USERPROFILE%\.gradle\wrapper\dists\` and uses it from then on. No Gradle install is needed, and everyone builds with the same version.
- All four files belong in git. To change the Gradle version: `gradlew wrapper --gradle-version X.Y` (or edit the URL).
- Gradle's major versions break builds more often than Maven's, which is why pinning matters.

### The daemon
Gradle keeps a background JVM (the **daemon**) alive between builds, which is why the second build takes seconds. `gradlew --stop` kills it, for example after changing `gradle.properties` or when a build hangs. `org.gradle.jvmargs` in `gradle.properties` is the daemon's heap.

---

## 6. Android basics for a Java developer

- **APK:** the installable zip with DEX bytecode (Android's VM format, compiled from JVM bytecode by D8), resources, the manifest and a signature.
- **Signing:** every APK must be signed. Debug builds use an auto-generated key in `%USERPROFILE%\.android\debug.keystore`. Release here also uses the debug key, which is fine for sideloading. The Play Store would need a real keystore. Updates only install over an app signed with the **same key**; otherwise you get `INSTALL_FAILED_UPDATE_INCOMPATIBLE` → `adb uninstall com.ovaviewer.app` first. That also happens if you install from another PC with a different debug key.
- **`applicationId`** (`com.ovaviewer.app`) is the app's identity on the device, like groupId:artifactId.
- **SDK levels** (`app/build.gradle.kts`):
  - `compileSdk 35`: the API you compile against.
  - `targetSdk 35`: which behaviour rules the app opts into.
  - `minSdk 29`: the oldest Android it installs on (10). The effects need Android 13+, and the A57 runs 16.
- **R8:** the shrinker and obfuscator (ProGuard's successor), used only for release. That's why the release APK is much smaller.
- **Manifest:** declares the activity, the launcher icon, and the "Open with" intent filter for images. The app needs no storage permission, because folders come through the system picker, which grants access per folder.
- **Logcat:** the device-wide log (≈ stdout + syslog). `adb logcat *:E` shows errors; `adb logcat -b crash` shows crash stack traces.
- **Compose:** the UI is Kotlin functions (`@Composable`) that redraw when the state they read changes. There's no XML layout.

---

## 7. Troubleshooting

| Symptom | Fix |
|---|---|
| `'adb' is not recognized` | restart VS Code, or the `set PATH=…` line in section 2 |
| Gradle can't download (`Permission denied: getsockopt`, `Could not resolve plugin`) | firewall: allow `java.exe` of the current JDK |
| `Warning: SDK processing. This version only understands SDK XML versions up to 3…` | harmless: AGP 8.7.3 is older than the SDK tools. Goes away after updating AGP (section 8) |
| `SDK location not found` | `local.properties` missing: `sdk.dir=I\:\\Android\\sdk` |
| Build hangs or acts oddly after a settings change | `gradlew --stop`, then build again |
| `INSTALL_FAILED_UPDATE_INCOMPATIBLE` | different signing key: `adb uninstall com.ovaviewer.app` |
| Emulator won't start / very slow | `emulator -accel-check` should say WHPX usable (Windows feature *Windows Hypervisor Platform*) |
| App crashes | `adb logcat -d -b crash` and read the first `Caused by:` |

---

## 8. Updating versions

All versions live in two files:
- **Plugins:** root `build.gradle.kts`.
- **Libraries:** `app/build.gradle.kts`.

Update AGP and Gradle together, following [the compatibility table](https://developer.android.com/build/releases/gradle-plugin#updating-gradle):
```bat
gradlew wrapper --gradle-version <new>
:: then bump com.android.application in build.gradle.kts, then:
gradlew --stop
gradlew clean assembleDebug
```

Installing extra SDK parts (for example a newer platform when raising `compileSdk`):
```bat
android sdk list --all "platforms/*"
android sdk install platforms/android-36
```
