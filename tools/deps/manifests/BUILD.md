# ARMSX3 Android arm64 core — dependency pins and build guide

Scope: configuring and building the Android arm64 emulator core,
`build-android/android/libarmsx3-core.so` (build output), and packaging the
minimal Java shell APK with `:app:assembleRelease`. Machine-readable pins live in
[`deps.json`](deps.json); licence analysis lives in [`LICENSES.md`](LICENSES.md).
`README.md` (Build section) is the reference for the minimal toolchain and
package commands.

> Evidence labels used below:
> - **Source-read** — read from scripts/CMake files in this tree, not executed here.
> - **Build output** — produced by configure/build/Gradle, not tracked in git.
>
> No full core compile, Gradle APK build, or device run was performed for this
> guide. Failure messages in §9 are source-read unless marked observed.

## 1. Toolchain

### 1.1 Core toolchain (pinned by `android/configure.sh`)

| Tool | Pin | Evidence |
|---|---|---|
| Android NDK | `29.0.14206865` (r29, clang 21.0.0) | `android/configure.sh`, `.github/workflows/armsx3.yml`, `README.md` Build |
| CMake | `3.30.5` (from Android SDK, with bundled ninja) | `android/configure.sh`, `.github/workflows/armsx3.yml`, `README.md` Build |
| Android API (configure default) | `33` (`android-33`, ABI `arm64-v8a`) | `android/configure.sh`, `.github/workflows/armsx3.yml`, `README.md` Build |
| Ninja | `$ANDROID_HOME/cmake/3.30.5/bin/ninja` | `android/configure.sh` |
| ARM ISA default | `armv8.2-a+dotprod+fp16` (override with `-DARMSX3_ARM_MARCH=...`) | `buildfiles/cmake/ConfigureCompiler.cmake`, `.github/workflows/armsx3.yml` |
| Python 3 | required at configure (`find_package(Python3 REQUIRED COMPONENTS Interpreter)` for `android/spu_codegen_identity.py`) | `android/CMakeLists.txt` |
| JDK | 17+ (Gradle/app; not needed to run configure/ninja) | `.github/workflows/armsx3.yml`, `README.md` Build |

`ANDROID_HOME` is probed at `$HOME/Android/Sdk` and `$HOME/Library/Android/sdk` when unset.

### 1.2 App toolchain (minimal Java shell)

| Item | Value | Evidence |
|---|---|---|
| Gradle wrapper | `9.9.4` | `android/armsx3-ui/gradle/wrapper/gradle-wrapper.properties` |
| AGP | `9.5.3` | `android/armsx3-ui/build.gradle.kts` |
| JDK | 17 (`compileOptions` source/target 17; README: 17+) | `android/armsx3-ui/app/build.gradle.kts`, `README.md` Build |
| App SDKs | `compileSdk = 36`, `targetSdk = 36`, `minSdk = 33` | `android/armsx3-ui/app/build.gradle.kts`, `README.md` Build |
| Android platform / build-tools | 36 / 36.0.0 | `README.md` Build |
| App version | `versionCode = 1`, `versionName = "0.1-shell"` | `android/armsx3-ui/app/build.gradle.kts` |
| `ndkVersion` | `29.0.14206865` | `android/armsx3-ui/app/build.gradle.kts` |
| JNI glue CMake | `3.22.1`; builds `libarmsx3-jni.so` from `android/armsx3-ui/app/src/main/cpp/jni_bridge.cpp` | `android/armsx3-ui/app/build.gradle.kts`, `android/armsx3-ui/app/src/main/cpp/CMakeLists.txt` |
| Application id / flavors | `com.armsx3`, no product flavors | `android/armsx3-ui/app/build.gradle.kts` |
| ABI | `arm64-v8a` ABI split (`isUniversalApk = false`) | `android/armsx3-ui/app/build.gradle.kts` |
| Build type | `release` (`isMinifyEnabled = false`, `isShrinkResources = false`); unsigned, no signing config | `android/armsx3-ui/app/build.gradle.kts` |
| APK task / output | `:app:assembleRelease`; build output directory `android/armsx3-ui/app/build/outputs/apk/release/` | `README.md` Build, `android/armsx3-ui/app/build.gradle.kts` |
| License assets | `android/armsx3-ui/app/src/main/assets/licenses/GPL-2.0.txt`, `THIRD_PARTY_NOTICES.txt`, and `third-party/` | tree |
| Runtime dependencies | pure Android framework Java, zero declared dependencies; `-DANDROID_STL=c++_static` for the JNI glue | `android/armsx3-ui/app/build.gradle.kts`, `android/armsx3-ui/app/src/main/cpp/CMakeLists.txt` |

## 2. Fetching and verifying dependencies

Only 24 of the 32 submodules are needed for the Android arm64 core. The other
8 (`3rdparty/7zip/7zip`, `3rdparty/FAudio`, `3rdparty/discord-rpc/discord-rpc`,
`3rdparty/feralinteractive/feralinteractive`, `3rdparty/ffmpeg`,
`3rdparty/libsdl-org/SDL`, `3rdparty/opencv/opencv`, `3rdparty/zlib/zlib`) are
marked `core_required: false` (`not-needed-on-android`) in `deps.json`.
CI still checks out all 32 because `.github/workflows/armsx3.yml` uses
`submodules: recursive`.

```sh
# from the repository root
bash tools/deps/manifests/fetch-required.sh               # fetch core-required deps at pins
bash tools/deps/manifests/fetch-required.sh --check       # verify only; exit 1 if missing/drifted
bash tools/deps/manifests/fetch-required.sh --dry-run     # print what would run; exit 1 if missing/drifted
bash tools/deps/manifests/verify-pins.sh                  # offline pin + toolchain verification
bash tools/deps/manifests/verify-pins.sh --manifest-only  # manifest vs gitlinks/.gitmodules only
```

What `fetch-required.sh` does (driven by `deps.json`, never pipes a remote script
to a shell; network access is only `git`):

1. Checks every core-required manifest pin against the gitlink in `HEAD`; aborts
   if they disagree.
2. **24 required submodules** — one
   `git submodule update --init -- <paths>` call. If the repository has no
   configured remote, it supplies the manifest's URLs (the same as in
   `.gitmodules`) via `-c submodule.<name>.url=...`.
3. **`3rdparty/librashader`** (external checkout, ignored by `.gitignore`, pin
   `87e8a97b50516d997defeaa168173dcd185d4022`) — `git init` + shallow fetch of the
   pin + `checkout FETCH_HEAD` (the same commit as `.github/workflows/armsx3.yml`,
   which reads the pin from `ios/scripts/build-librashader-ios.sh`).
4. **`build-deps/abseil-cpp`** — the Abseil `20250512.1` commit
   `76bb24329e8bf5f39704eb10d21b9a80befa7c81` prefetched for offline configure.
5. Optional `--include-app` selects additional app-only entries declared in
   `deps.json`; the core fetch does not require them.

Existing checkouts at the wrong commit are reported as `[DRIFT]` and never
overwritten (non-zero exit). `--check`/`--dry-run` exit 1 while anything
required is missing or drifted; they never modify the worktree.

Manual equivalent for the two non-submodule checkouts (from `deps.json`;
librashader matches the fetch in `.github/workflows/armsx3.yml`):

```sh
git init -q 3rdparty/librashader
git -C 3rdparty/librashader fetch -q --depth 1 \
  https://github.com/SnowflakePowered/librashader.git 87e8a97b50516d997defeaa168173dcd185d4022
git -C 3rdparty/librashader checkout -q FETCH_HEAD

git init -q build-deps/abseil-cpp
git -C build-deps/abseil-cpp fetch -q --depth 1 \
  https://github.com/abseil/abseil-cpp.git 76bb24329e8bf5f39704eb10d21b9a80befa7c81
git -C build-deps/abseil-cpp checkout -q FETCH_HEAD
```

### Observed verification in a fresh clone (uninitialized worktree)

- In this clone (all 32 submodules uninitialized, `3rdparty/librashader` and
  `build-deps/abseil-cpp` absent), `verify-pins.sh` exits 1 with
  `verify-pins: RESULT: FAIL`: the 24 required submodules and `3rdparty/librashader`
  fail, the 8 `not-needed-on-android` submodules are `[SKIP]`, and optional
  entries (Abseil prefetch cache, FFmpeg static build) warn.
- `fetch-required.sh --check` exits 1 with
  `fetch-required: status: failures=0 missing=26` (24 required submodules +
  `3rdparty/librashader` + the Abseil prefetch cache) and prints the exact
  fix/fetch commands without modifying anything.
- Once the required checkouts are present at their pins, `verify-pins.sh` passes
  (`RESULT: PASS`, exit 0).

## 3. Configure the core

From the repository root (upstream RPCS3 assumes `CMAKE_SOURCE_DIR == repo root`):

```sh
export ANDROID_HOME=${ANDROID_HOME:-$HOME/Android/Sdk}
bash android/configure.sh
# CI also stamps the version first and passes the 8.2 ISA:
bash android/stamp-git-version.sh && bash android/configure.sh -DARMSX3_ARM_MARCH="armv8.2-a+dotprod+fp16"
```

Defaults in the script: `NDK_VERSION=29.0.14206865`, `CMAKE_VERSION=3.30.5`,
`ANDROID_API=33`, `ANDROID_ABI=arm64-v8a`, `BUILD_DIR=$ROOT/build-android`
(build output), `CMAKE_BUILD_TYPE=Release`, generator `Ninja`, toolchain
`$ANDROID_HOME/ndk/$NDK_VERSION/build/cmake/android.toolchain.cmake`.
`ANDROID_HOME` is probed at `$HOME/Android/Sdk` then `$HOME/Library/Android/sdk`
when unset. Extra arguments are forwarded to CMake (`"$@"`).

Pinned CMake options in `android/configure.sh`:

```text
-DUSE_NATIVE_INSTRUCTIONS=OFF
-DUSE_SDL=OFF -DUSE_SYSTEM_SDL=OFF -DUSE_GAMEMODE=OFF
-DUSE_SYSTEM_LIBUSB=OFF -DUSE_SYSTEM_CURL=OFF -DUSE_SYSTEM_OPENCV=OFF
-DUSE_SYSTEM_FFMPEG=OFF -DUSE_SYSTEM_ZLIB=ON
-DUSE_SYSTEM_PUGIXML=OFF -DUSE_SYSTEM_LIBPNG=OFF -DUSE_SYSTEM_GLSLANG=OFF
-DUSE_SYSTEM_PROTOBUF=OFF -DUSE_SYSTEM_WOLFSSL=OFF -DUSE_SYSTEM_MINIUPNPC=OFF
-DUSE_SYSTEM_RTMIDI=OFF -DUSE_SYSTEM_ZSTD=OFF -DUSE_SYSTEM_HIDAPI=OFF
-DUSE_SYSTEM_CUBEB=OFF -DUSE_SYSTEM_VULKAN_MEMORY_ALLOCATOR=OFF
-DUSE_SYSTEM_OPENAL=OFF -DUSE_SYSTEM_FAUDIO=OFF -DUSE_SYSTEM_MVK=OFF
-DZSTD_LEGACY_SUPPORT=OFF -DZSTD_BUILD_DICTBUILDER=OFF -DPUGIXML_NO_XPATH=ON
-DUSE_VULKAN=ON
-DUSE_DISCORD_RPC=OFF -DUSE_FAUDIO=OFF -DUSE_LIBEVDEV=OFF
-DARMSX3_ENABLE_ZEROFG=OFF -DARMSX3_ENABLE_REMOTE_PLAY=OFF
-DWITH_LLVM=ON -DBUILD_LLVM=ON -DSTATIC_LINK_LLVM=ON
-DUSE_LTO=OFF -DASMJIT_NO_SHM_OPEN=ON
```

Only zlib comes from the NDK sysroot (`USE_SYSTEM_ZLIB=ON`); the other bundled
dependencies are built from their submodules or fetched checkouts.

Optional build modes (source-read from `android/CMakeLists.txt`):
- **PGO**: pass `-DARMSX3_PGO=generate` to instrument `rpcs3_emu` and
  `armsx3-core` (writes `.profraw`), or
  `-DARMSX3_PGO=use -DARMSX3_PGO_PROFILE=<absolute .profdata>`; configure in a
  separate build directory (e.g. `BUILD_DIR=build-pgo bash android/configure.sh ...`)
  so instrumented objects do not mix with normal ones. `use` fails if the profile
  path is empty or does not exist.
- **ThinLTO**: `-DUSE_LTO=ON` (the configure default is `OFF`).

What configure does (source-read):
- **FFmpeg 8.1.1** (see §6): `android/ffmpeg.cmake` is included from root
  `CMakeLists.txt` before `add_subdirectory(3rdparty)`. If
  `build-ffmpeg/8.1.1-arm64-v8a-<first 10 hex chars of sha1(build-ffmpeg.sh)>/lib/libavcodec.a`
  (build output) is absent it runs
  `android/build-ffmpeg.sh "$ANDROID_NDK" "$FFMPEG_PATH"` at configure time. The
  current recipe hash is `82fe72c4bc`
  (`build-ffmpeg/8.1.1-arm64-v8a-82fe72c4bc`, build output).
- **Abseil 20250512.1** (see §7): `3rdparty/protobuf/CMakeLists.txt` pins Abseil
  commit `76bb24329e8bf5f39704eb10d21b9a80befa7c81` with
  `FetchContent_Declare(absl ...)`, `ABSL_BUILD_TESTING=OFF`, and
  `FetchContent_MakeAvailable(absl)` before `add_subdirectory(protobuf)`.
  Configure performs network access for this unless
  `-DFETCHCONTENT_SOURCE_DIR_ABSL=<abs checkout>` is passed (e.g.
  `-DFETCHCONTENT_SOURCE_DIR_ABSL="$PWD/build-deps/abseil-cpp"` after
  `fetch-required.sh`).
- **ZeroFG OFF** (see §8): `ARMSX3_ENABLE_ZEROFG=OFF` is passed by
  `android/configure.sh` and the option default in `android/CMakeLists.txt` is
  `OFF`; `include(FetchContent)` and the ZeroFG/`{fmt}` declarations sit inside
  `if(ARMSX3_ENABLE_ZEROFG AND CMAKE_ANDROID_ARCH_ABI STREQUAL "arm64-v8a")`.
  The adapter sources `rpcs3/Emu/RSX/VK/ZeroFG/VKZeroFG.cpp` and
  `VKZeroFGLog.cpp` are always built (no-ops without `ARMSX3_HAS_ZEROFG`).
- **Remote play OFF**: `ARMSX3_ENABLE_REMOTE_PLAY=OFF` is passed by
  `android/configure.sh` and the option default is `OFF`. When OFF the core
  defines `ARMSX3_NO_REMOTE_PLAY` on `rpcs3_emu` (PUBLIC) and `armsx3-core`
  (PRIVATE), and `android/src/remote_play.cpp` / `android/src/remote_play_upnp.cpp`
  are not built. `miniupnpc` remains linked for RPCN/NP UPnP.
- **Required backends**: `android/CMakeLists.txt` fails configure if `USE_VULKAN`
  or `WITH_LLVM` is off, or if a required target (`3rdparty_vulkan`,
  `3rdparty_llvm`, `glslang`, `spirv-cross-core`, `spirv-cross-glsl`,
  `wolfssl`, `libprotobuf`, `libminiupnpc-static`, `yaml-cpp`, `cubeb`, `oboe`,
  `soundtouch`, `hidapi::libusb`, `usb-1.0-static`, `Fusion`) is missing.
- **librashader**: `android/CMakeLists.txt` fails configure if
  `3rdparty/librashader/include/librashader_ld.h` is absent, naming the pin
  (see §9).
- **Version stamp**: `android/stamp-git-version.sh` refreshes
  `rpcs3/git-version.h` from `HEAD` and refuses when a submodule checkout
  differs from the recorded commit (`git submodule status` `+`). CI runs it
  before configure.

## 4. Build the core

```sh
# README
cmake --build build-android --target armsx3-core -j4

# CI (.github/workflows/armsx3.yml)
export PATH="$ANDROID_HOME/cmake/$CMAKE_VERSION/bin:$PATH"
timeout 19000 ninja -C build-android android/libarmsx3-core.so  # writes build output build-android/android/libarmsx3-core.so
```

- Target: `armsx3-core`; ninja writes `build-android/android/libarmsx3-core.so`
  (unstripped build output; the CMake comment cites a ~1.2 GB unstripped
  artifact).
- An always-built custom target `armsx3_spu_codegen_identity` runs
  `python3 android/spu_codegen_identity.py` before `rpcs3_emu` compiles and
  depends on LLVM generated-header targets (`intrinsics_gen`, `vt_gen`,
  `analysis_gen`, `target_parser_gen`, `omp_gen`, `acc_gen`).
- **Not run for this guide** (no full compile was attempted).

### Strip and stage (what the app packages)

CI on Linux (`.github/workflows/armsx3.yml`):

```sh
# staged build output (git-ignored):
# android/armsx3-ui/app/src/main/jniLibs/arm64-v8a/libarmsx3-core.so
strip="$ANDROID_HOME/ndk/$NDK_VERSION/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-strip"
mkdir -p android/armsx3-ui/app/src/main/jniLibs/arm64-v8a
"$strip" --strip-unneeded \
  -o android/armsx3-ui/app/src/main/jniLibs/arm64-v8a/libarmsx3-core.so \
  build-android/android/libarmsx3-core.so
```

README's manual equivalent (input is the §4 build output, staged build output is
the destination):

```sh
"$ANDROID_HOME/ndk/29.0.14206865/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-strip" \
  --strip-unneeded build-android/android/libarmsx3-core.so
cp build-android/android/libarmsx3-core.so \
  android/armsx3-ui/app/src/main/jniLibs/arm64-v8a/
```

Staged build output expected by Gradle:
`android/armsx3-ui/app/src/main/jniLibs/arm64-v8a/libarmsx3-core.so`
(git-ignored; see `android/armsx3-ui/app/src/main/jniLibs/arm64-v8a/README.md`).
When it is absent the shell still builds, installs, and reports an actionable
missing-core error (see `README.md` Build and `android/armsx3-ui/app/build.gradle.kts`).

## 5. Package the APK

The app is a minimal pure-framework Java shell with one `:app` module, no
product flavors, and a `release` build type
(`android/armsx3-ui/app/build.gradle.kts`). From the repository root:

```sh
(cd android/armsx3-ui && ./gradlew :app:assembleRelease)
```

- Task: `:app:assembleRelease`; the APK is unsigned (no signing config).
- Build output directory: `android/armsx3-ui/app/build/outputs/apk/release/`.
- ABI: `arm64-v8a` only (`isUniversalApk = false`).
- `minSdk = 33`, `targetSdk = 36`, `compileSdk = 36`, JNI glue CMake `3.22.1`,
  Java 17, `-DANDROID_STL=c++_static`.
- `README.md` Build is the reference for the full configure → build → stage →
  package flow.
- **Not run for this guide** (no Gradle build was attempted).

## 6. External FFmpeg 8.1.1 (configure-time download + build)

| Field | Value | Evidence |
|---|---|---|
| Version | `8.1.1` | `android/build-ffmpeg.sh`, `android/ffmpeg.cmake` |
| URL | `https://github.com/ffmpeg/ffmpeg/archive/n8.1.1.tar.gz` | `android/build-ffmpeg.sh` |
| SHA512 | `e858e92e5eb08d562302cde371af55917df6e1fe53994e18462a3c929a40ede1828c2bd53c2a7d65a2cfd791782ead3cd94efb2def904f49cb5dd8ab5cd4256f` (128 hex) | `android/build-ffmpeg.sh` |
| Builder | `android/build-ffmpeg.sh <ndk dir> <install prefix>` | script usage |
| Invocation | `android/ffmpeg.cmake` runs it at configure time when `lib/libavcodec.a` is missing; included from root `CMakeLists.txt` before `add_subdirectory(3rdparty)` | source-read |
| Cache path | `build-ffmpeg/8.1.1-arm64-v8a-<first 10 hex chars of sha1(build-ffmpeg.sh)>` = `build-ffmpeg/8.1.1-arm64-v8a-82fe72c4bc` (build output; `sha1sum` verified in this tree) | `android/ffmpeg.cmake` |
| API default | `FFMPEG_API=29` (overridable; one build serves the core) | `android/build-ffmpeg.sh` |
| Installed libs | `libavcodec.a`, `libavformat.a`, `libavutil.a`, `libswscale.a`, `libswresample.a` | `android/ffmpeg.cmake` |
| License | LGPL-2.1-or-later (no `--enable-gpl`, `--enable-version3`, or `--enable-nonfree` in script) | `android/build-ffmpeg.sh`, `android/armsx3-ui/app/src/main/assets/licenses/third-party/ffmpeg.txt` |

Script behavior (`android/build-ffmpeg.sh`):
- Host tag: `Darwin` → `darwin-x86_64`, `Linux` → `linux-x86_64`, other hosts
  exit 1; uses `$NDK/toolchains/llvm/prebuilt/$HOST_TAG`.
- Downloads with `curl -fL --retry 3`, verifies with `shasum -a 512`, extracts
  with `tar -xzf ... --strip-components=1`, cross-configures
  `--target-os=android --arch=aarch64 --enable-cross-compile --cc=...aarch64-linux-android${API}-clang --enable-static --disable-shared --enable-pic ...`,
  runs `make -j$JOBS` and `make install`, writes `$PREFIX/BUILDINFO`
  (`ffmpeg <version> (<url>, sha512 <sha512>)`, `api <api>, ndk <ndk basename>`,
  `FFMPEG_CONFIGURATION`), and removes the work directory.
- The script always downloads; there is no local-tarball switch (source-read).
  A pre-built `build-ffmpeg/<version>-arm64-v8a-<hash>/lib/libavcodec.a`
  (build output) makes configure skip the download and build.

## 7. Abseil (expected FetchContent, non-submodule)

- Pinned version `20250512.1` (Abseil LTS), commit
  `76bb24329e8bf5f39704eb10d21b9a80befa7c81`, repo
  `https://github.com/abseil/abseil-cpp.git`.
- `3rdparty/protobuf/CMakeLists.txt` declares
  `FetchContent_Declare(absl ... GIT_TAG 76bb24329e8bf5f39704eb10d21b9a80befa7c81)`,
  sets `ABSL_BUILD_TESTING=OFF`, and calls `FetchContent_MakeAvailable(absl)`
  before `add_subdirectory(protobuf)`. Its comment notes protobuf's own fallback
  uses the mutable tag `20250512.1`; the explicit pin keeps a clean configure
  reproducible.
- Protobuf is the pinned `3rdparty/protobuf/protobuf` gitlink
  (`edaa823d8b36a8656d7b2b9241b7d0bfe50af878` in `HEAD`); `deps.json` records
  protobuf `33.4` / `libprotobuf 6.33.4` (submodule contents are not checked out
  in a fresh clone; unverified here).
- Offline: prefetch with `fetch-required.sh` into `build-deps/abseil-cpp` (a
  checkout, not tracked), then pass
  `-DFETCHCONTENT_SOURCE_DIR_ABSL="$PWD/build-deps/abseil-cpp"` to
  `android/configure.sh`.

## 8. ZeroFG (default OFF; no FetchContent)

- `option(ARMSX3_ENABLE_ZEROFG "Build ZeroFG frame generation" OFF)` in
  `android/CMakeLists.txt`; `android/configure.sh` passes
  `-DARMSX3_ENABLE_ZEROFG=OFF`.
- The adapter sources `rpcs3/Emu/RSX/VK/ZeroFG/VKZeroFG.cpp` and
  `rpcs3/Emu/RSX/VK/ZeroFG/VKZeroFGLog.cpp` are always compiled (no-ops without
  `ARMSX3_HAS_ZEROFG`), but `include(FetchContent)` and the ZeroFG/`{fmt}`
  declarations are inside
  `if(ARMSX3_ENABLE_ZEROFG AND CMAKE_ANDROID_ARCH_ABI STREQUAL "arm64-v8a")`.
- Optional pins if enabled: ZeroFG `1.3.0` commit
  `2d15f6e935aae056fabb57a8fde196475fb92a77`
  (`https://github.com/hy300leosquizz-ctrl/ZeroFG.git`), `{fmt}` `11.1.4` commit
  `123913715afeb8a437e6388b4473fcc4753e1c9a`
  (`https://github.com/fmtlib/fmt.git`); `-DZEROFG_SOURCE_DIR=<local checkout>`
  avoids the ZeroFG fetch (`{fmt}` is still declared and fetched).
- With ZeroFG OFF, no ZeroFG or `{fmt}` FetchContent occurs (source-read).

## 9. Failure modes and exact messages

| Situation | Message / behaviour | Source |
|---|---|---|
| NDK missing | `NDK not found: <path>` (exit 1) | `android/configure.sh` |
| SDK CMake missing | `cmake not found: <path>` (exit 1) | `android/configure.sh` |
| Required backend disabled or missing | `ARMSX3 Android requires USE_VULKAN=ON and WITH_LLVM=ON`; `ARMSX3 Android: required target '<name>' is missing; a required backend would otherwise fall back to a dummy target` | `android/CMakeLists.txt` |
| Required submodule missing | CMake fails when the submodule directory is absent, e.g. `add_subdirectory` given a non-existent source dir (CMake-generated; not triggered here) | source-read / inferred |
| LLVM submodule missing / LLVM not built | `Couldn't build LLVM from the submodule. You might need to run \`git submodule update --init\`` | `3rdparty/llvm` submodule CMake (not checked out here; previously source-read, unverified) |
| `3rdparty/librashader` missing | `ARMSX3: 3rdparty/librashader is missing; fetch SnowflakePowered/librashader at 87e8a97b50516d997defeaa168173dcd185d4022 (see tools/deps/manifests/BUILD.md)` | `android/CMakeLists.txt` |
| Abseil not reachable and no offline override | FetchContent failure at configure (git clone error for `https://github.com/abseil/abseil-cpp.git`); use `-DFETCHCONTENT_SOURCE_DIR_ABSL=<checkout>` | `3rdparty/protobuf/CMakeLists.txt`; not triggered |
| FFmpeg build fails at configure | `ARMSX3: building ffmpeg failed (android/build-ffmpeg.sh)` | `android/ffmpeg.cmake` |
| FFmpeg SHA512 mismatch | `build-ffmpeg.sh: SHA512 mismatch for <URL>` / `expected <sha512>` / `got <sha512>` (exit 1) | `android/build-ffmpeg.sh` |
| FFmpeg wrong arch / host / compiler | `ARMSX3: android/build-ffmpeg.sh only builds ffmpeg for arm64`; `build-ffmpeg.sh: unsupported host <uname -s>`; `build-ffmpeg.sh: no compiler at <CC>` | `android/ffmpeg.cmake`, `android/build-ffmpeg.sh` |
| Submodule checkout differs from recorded commit | `FAIL: these submodules are not checked out at the commit this tree records:` with fix command | `android/stamp-git-version.sh` |
| PGO `use` without valid profile | `ARMSX3_PGO=use requires -DARMSX3_PGO_PROFILE=<absolute .profdata>`; `ARMSX3_PGO_PROFILE does not exist: <path>` | `android/CMakeLists.txt` |

## 10. Risks / unfinished work (do not treat as verified)

1. **Plain clone has uninitialized submodules**: all 32 submodules start
   uninitialized (gitlinks only). Run `fetch-required.sh` before configure; the
   24 core-required checkouts must be at the pins in `deps.json` (verified
   against HEAD gitlinks by `verify-pins.sh` and `fetch-required.sh`).
2. **`3rdparty/librashader` is an external checkout**: not a submodule and
   ignored by `.gitignore`; configure fails until it is fetched at
   `87e8a97b50516d997defeaa168173dcd185d4022` (CI reads the pin from
   `ios/scripts/build-librashader-ios.sh`).
3. **Network at configure**: even with ZeroFG OFF, configure downloads Abseil
   (pinned commit) unless `-DFETCHCONTENT_SOURCE_DIR_ABSL` is set, and builds
   FFmpeg 8.1.1 from a GitHub tarball on first configure
   (`android/build-ffmpeg.sh` always curls; no local tarball option). Both are
   SHA/pin verified.
4. **Legal review items** (see `LICENSES.md`): Apache-2.0 components linked into
   GPL-2.0-only core (LLVM with LLVM exception, SPIRV-Cross, Oboe, Abseil) —
   compatibility disputed, legal review UNKNOWN; wolfSSL GPLv2 election via the
   `LICENSING` exception (RPCS3 listed; ARMSX3 declares itself RPCS3-derived) —
   residual scope risk for legal review, not an established conflict, no
   commercial licence obtained; FFmpeg/libusb/SoundTouch LGPL static-link
   relinking/source obligations.
5. **Licenses UNKNOWN for 8 not-needed submodules** (uninitialized here):
   7zip, FAudio, discord-rpc, feralinteractive, ffmpeg, SDL, opencv, zlib.
   Verification commands are in `LICENSES.md`; CI's `submodules: recursive`
   still fetches them even though Android does not build them.
6. **Not run/verified for this guide**: full ninja compile, FFmpeg static build,
   Gradle APK build, device install/run, and actual failure-message triggers
   (all messages above are source-read unless marked observed).
