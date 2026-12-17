import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

android {
    namespace = "com.ovaviewer.app"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.ovaviewer.app"
        minSdk = 29          // Android 10. Effects (AGSL shaders) need 13+ and switch off below it.
        targetSdk = 35
        versionCode = 1
        versionName = "0.1"
    }

    // Two apps from one code for the Play Store (see Tier.kt): the free one and the paid one.
    // `gradlew installProRelease` / `installFreeRelease`; `assembleRelease` builds both.
    flavorDimensions += "tier"
    productFlavors {
        create("free") {
            dimension = "tier"
            applicationIdSuffix = ".free"
            versionNameSuffix = "-free"
            buildConfigField("boolean", "PAID", "false")
            resValue("string", "app_name", "Ova Viewer Free")
        }
        create("pro") {
            dimension = "tier"
            buildConfigField("boolean", "PAID", "true")
            resValue("string", "app_name", "Ova Viewer")
        }
    }

    // Release signing: a real keystore when android/keystore.properties is there
    // (storeFile, storePassword, keyAlias, keyPassword - never committed), else the debug key
    // (sideloading). The Play Store needs the real one, and the same one for every update.
    val keystoreFile = rootProject.file("keystore.properties")
    if (keystoreFile.exists()) {
        val props = Properties().apply { keystoreFile.inputStream().use { load(it) } }
        signingConfigs.create("release") {
            storeFile = rootProject.file(props.getProperty("storeFile"))
            storePassword = props.getProperty("storePassword")
            keyAlias = props.getProperty("keyAlias")
            keyPassword = props.getProperty("keyPassword")
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            signingConfig = if (keystoreFile.exists()) signingConfigs.getByName("release")
                else signingConfigs.getByName("debug")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
    buildFeatures {
        compose = true
        buildConfig = true      // (Tier: BuildConfig.PAID)
    }
    // the release build's lint pass fetches its own tool (fails offline); release = the fast build to use
    lint {
        checkReleaseBuilds = false
    }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2024.12.01")
    implementation(composeBom)

    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.8.7")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")

    // Image loading (content:// URIs, sized decodes, animated GIF/WebP)
    implementation("io.coil-kt.coil3:coil-compose:3.0.4")
    implementation("io.coil-kt.coil3:coil-gif:3.0.4")
    implementation("io.coil-kt.coil3:coil-video:3.0.4")   // video thumbnails in the grid

    // Video playback
    implementation("androidx.media3:media3-exoplayer:1.5.0")
    implementation("androidx.media3:media3-ui:1.5.0")
    // Pinch / double-tap zoom that cooperates with the pager
    implementation("me.saket.telephoto:zoomable-image-coil3:0.14.0")

    debugImplementation("androidx.compose.ui:ui-tooling")

    // The checks (src/debug: the desktop .ova parity check, the GL dab benchmark) run through
    // OvaTestRunner, an Instrumentation of the debug build's own - no test library. See
    // android/GUIDE.md, "Checks on the emulator".
}
