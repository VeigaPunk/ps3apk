ARMSX3
======

Uses the latest RPCS3 upstream code (the recent ARM64 improvements included). 


Building
--------

 arm64-v8a and armv8.2 is supported. The toolchain is pinned:

 - **NDK 29.0.14206865** (clang 21). Do not lower this to NDK 27 or 28: their
   clang 18/19 does not propagate `[[noreturn]]` through temporaries, so
   `fmt::throw_exception` fails `-Werror=return-type` across the core. The tree
   does not weaken that warning.
 - **CMake 3.30.5** from the Android SDK (`$ANDROID_HOME/cmake/3.30.5`), plus
   Ninja.
 - **JDK 17 or newer** for Gradle 9.9.4 / AGP 9.5.3 (the host used for
   verification runs OpenJDK 21).
 - Android SDK: platform 36 and build-tools 36.0.0 for the app module
   (`compileSdk`/`targetSdk` 36, `minSdk` 29). The core itself only needs the
   NDK sysroot.

`android/configure.sh` defaults to `ANDROID_API=33` (`android-33`) and
`ANDROID_ABI=arm64-v8a`. The app's `minSdk` is 29: for devices below API 33
build the core with `ANDROID_API=29` (what `android/build-variants.sh` does for
`legacy` and `a11`). `android/build-variants.sh` builds the release variants at
API 29 (`legacy`/`a11`), API 33 (`a13`) and API 35 (`a15`) with the same NDK 29
and CMake 3.30.5.

Clone with submodules, then fetch the non-submodule checkouts at their pinned
commits (the full manifest, licences and offline verification script live in
`tools/deps/manifests/`):

    git clone --recursive https://github.com/ARMSX2/ARMSX3.git
    cd ARMSX3
    bash tools/deps/manifests/fetch-required.sh
    # or manually:
    git clone https://github.com/SnowflakePowered/librashader 3rdparty/librashader
    git -C 3rdparty/librashader checkout 87e8a97b50516d997defeaa168173dcd185d4022
    git clone https://github.com/bylaws/libadrenotools android/armsx3-ui/app/src/main/cpp/libadrenotools
    git -C android/armsx3-ui/app/src/main/cpp/libadrenotools checkout 8fae8ce254dfc1344527e05301e43f37dea2df80

All 3rdparty submodules are used at the commits recorded in this repository's
gitlinks (`.gitmodules` + `tools/deps/manifests/deps.json`). Two configure-time
downloads remain, both pinned:

- FFmpeg 8.1.1 is built once from the official source tarball by
  `android/build-ffmpeg.sh` (SHA512 pinned there; cache under `build-ffmpeg/`).
- Abseil is fetched by protobuf's wrapper at commit
  `76bb24329e8bf5f39704eb10d21b9a80befa7c81` (20250512.1); pass
  `-DFETCHCONTENT_SOURCE_DIR_ABSL=<checkout>` for an offline configure.

ZeroFG is off by default, so no ZeroFG fetch runs. Remote play is also off by
default (`ARMSX3_ENABLE_REMOTE_PLAY=OFF`, which defines
`ARMSX3_NO_REMOTE_PLAY` for both the core and the app glue).

Build the core. This is the long part and produces an unstripped library of
around 1.3 GB:

    export ANDROID_HOME=$HOME/Android/Sdk   # or $HOME/Library/Android/sdk on macOS
    bash android/configure.sh
    PATH="$ANDROID_HOME/cmake/3.30.5/bin:$PATH" \
      ninja -C build-android android/libarmsx3-core.so

Strip it and put it where the app expects it:

    llvm-strip --strip-unneeded build-android/android/libarmsx3-core.so
    cp build-android/android/libarmsx3-core.so \
       android/armsx3-ui/app/src/main/jniLibs/arm64-v8a/

Then build the app:

    cd android/armsx3-ui
    export JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"
    ./gradlew :app:assembleRelease

The apk lands in app/build/outputs/apk/release/.

Note that the core library has to be rebuilt and copied again whenever anything
under rpcs3/ or android/src/ changes. Gradle does not build it for you.

The Discord Social SDK is proprietary and is not redistributed here. Get it from
Discord's developer portal and drop it in app/libs/ and
app/src/main/cpp/discord_sdk/ if you want that feature. The build skips it
otherwise.

Running it needs PS3 firmware, which is not included.

Legal
-----

ARMSX3 includes no PS3 firmware, games or other files of Sony's. Install your own
copy of the PS3 firmware and play games you own.

Installing the firmware decrypts Sony's official update and unpacks the console's
internal flash (dev_flash) into ARMSX3's data folder, as RPCS3 does on every platform.
Boot XMB runs the PS3's own system software from there. XMB Mode runs none of Sony's
code: it is ARMSX3's own interface, which reads the PS3's words, icons, fonts, startup
sound and the settings behind its wave from that firmware install. None of those
files ship with ARMSX3.

ARMSX3 is not affiliated with, endorsed by or sponsored by Sony Interactive
Entertainment. PlayStation, PS3 and XMB (XrossMediaBar) are trademarks or registered
trademarks of Sony Interactive Entertainment Inc., used here only to say what ARMSX3
is compatible with.

 License
-------

GPL-2.0-only, the same as RPCS3. See LICENSE. Some files may be licensed
differently, check the file headers.

Based on RPCS3, https://github.com/RPCS3/rpcs3

Corresponding source: this repository at the release commit together with the
pinned dependency commits and licences listed in
`tools/deps/manifests/deps.json` and `tools/deps/manifests/LICENSES.md`.

Check out our [Google Play release](https://play.google.com/store/apps/details?id=com.armsx3.play&hl=en_US)
