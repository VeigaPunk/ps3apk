plugins {
    id("com.android.application")
}

// Minimal standalone shell APK.
//
// Pure Android framework Java, zero declared dependencies. The JNI glue in
// src/main/cpp is built here; the emulator core is a separately built
// libarmsx3-core.so staged into src/main/jniLibs/arm64-v8a by the integration
// build. When it is absent the shell still builds, installs, and reports an
// actionable missing-core error instead of crashing.
android {
    namespace = "com.armsx3"
    compileSdk = 36
    ndkVersion = "29.0.14206865"

    defaultConfig {
        applicationId = "com.armsx3"
        minSdk = 33
        targetSdk = 36
        versionCode = 1
        versionName = "0.1-shell"

        externalNativeBuild {
            cmake {
                // c++_static matches the core, which also links the static STL;
                // the glue and the core exchange std::string/std::string_view.
                arguments += listOf("-DANDROID_STL=c++_static")
            }
        }
    }

    // ABI split, not ndk.abiFilters: AGP rejects both for the same ABI. The core
    // is arm64-v8a only (see R08/R23).
    splits {
        abi {
            isEnable = true
            reset()
            include("arm64-v8a")
            isUniversalApk = false
        }
    }

    externalNativeBuild {
        cmake {
            path = file("src/main/cpp/CMakeLists.txt")
            version = "3.22.1"
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            isShrinkResources = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    packaging {
        // Uncompressed, 16 KB-aligned native libs loaded directly from the APK
        // (extractNativeLibs=false); no extraction copy on install.
        jniLibs {
            useLegacyPackaging = false
        }
    }

    buildFeatures {
        buildConfig = false
    }

    lint {
        abortOnError = true
        checkReleaseBuilds = false
    }
}
