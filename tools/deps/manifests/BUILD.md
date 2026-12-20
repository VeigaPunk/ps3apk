# ARMSX3 Android arm64 core — dependency pins and build guide

Scope: configuring and building the Android arm64 emulator core,
`build-android/android/libarmsx3-core.so`, on top of base commit
`5500d41a3161bb5abf76f07977e79d182e868366` (ARMSX3 1.9.5, versionCode 132).
Machine-readable pins live in [`deps.json`](deps.json); licence analysis lives in
[`LICENSES.md`](LICENSES.md).

> Evidence labels used below:
> - **Observed (lead)** — observed on 2026-12-20 in the lead worktree
>   `/home/vgpnk/Projects/ps3apk/.tower/worktrees/core` (branch `tower/ps3apk/core`,
>   uncommitted edits on top of `5500d41`): bounded clean configure succeeded
>   (lead reports 27s / 12s), `build-android/CMakeCache.txt`, `build-android/build.ninja`,
>   `build-ffmpeg/8.1.1-arm64-v8a-82fe72c4bc/` and `build-android/_deps/absl-src`
>   were inspected read-only. No full core compile, no Gradle build, no variant
>   or Play AAB script was run by this dependency lane.
> - **Observed (this worktree)** — observed in
>   `/home/vgpnk/Projects/ps3apk/.tower/worktrees/core-w1` (commit `5500d41`).
> - **Source-read** — read from scripts/CMake files in `core-w1` or the lead
>   worktree, not executed here.
> - **Lead-reported** — fact reported by the lead lane (clean configure timings),
>   consistent with the files observed.
>
> The lead worktree was still being edited while this file was written (line
> numbers in `android/CMakeLists.txt`, `android/configure.sh`,
> `android/build-variants.sh` and `android/build-play-aab.sh` can shift).
> Script paths and option names are stable; base-commit line numbers are stable
> in `core-w1`. Changes that exist only in the lead worktree are marked **lead**
> and must be integrated by the parent.

## 1. Toolchain

### 1.1 Core toolchain (pinned by `android/configure.sh`)

| Tool | Pin | Evidence |
|---|---|---|
| Android NDK | `29.0.14206865` (r29, clang 21.0.0) | `android/configure.sh:22` (base; lead `:29`), `android/build-variants.sh:96-99` (lead `:106-109`), `.github/workflows/armsx3.yml:34`, lead `README.md:12` |
| CMake | `3.30.5` (from Android SDK, with bundled ninja) | `android/configure.sh:23` (base; lead `:30`), `.github/workflows/armsx3.yml:35` |
| Android API (configure default) | `33` (`android-33`, ABI `arm64-v8a`) | `android/configure.sh:24,33-36` (base; lead `:31,40-43`), `.github/workflows/armsx3.yml:38` |
| Ninja | `$ANDROID_HOME/cmake/3.30.5/bin/ninja` | `android/configure.sh:28,31` (base; lead `:35,38`), `-DCMAKE_MAKE_PROGRAM` at base `:38` / lead `:45` |
| Python 3 | required at configure/build (`find_package(Python3 REQUIRED COMPONENTS Interpreter)` for `spu_codegen_identity.py`) | base `android/CMakeLists.txt:116` |
| JDK | 17+ (Gradle wrapper/app; not needed to run configure/ninja) | `.github/workflows/armsx3.yml:51-54` (Temurin 17), lead `README.md:18` |

Observed on this host (2026-12-20):
- `ANDROID_HOME=/home/vgpnk/Android/Sdk` (lead `configure.sh` probes `$HOME/Android/Sdk`
  and `$HOME/Library/Android/sdk` when unset; base defaulted to
  `$HOME/Library/Android/sdk`).
- `ndk/29.0.14206865/source.properties` → `Pkg.Revision = 29.0.14206865`, `Pkg.ReleaseName = r29`;
  `clang --version` → `Android (...) clang version 21.0.0`; `toolchains/llvm/prebuilt/`
  contains only `linux-x86_64`; `aarch64-linux-android29-clang`,
  `-33-clang`, `-35-clang`, `llvm-strip`, `llvm-readelf` present.
- `cmake/3.30.5/bin/cmake --version` → `cmake version 3.30.5`; `bin/ninja` present.
- `JAVA_HOME=/usr/lib/jvm/java-21-openjdk`; `java -version` → `openjdk version "21.0.13"`.
- `python3` 3.14.8, `jq` 1.8.2, `git` 2.56.0, `shasum`, `unzip`, `/usr/bin/ninja` present.
- `$ANDROID_HOME/platforms` contains only `android-35` and `android-36` (see §10 risks for
  the base/lead app `compileSdk = 37`).
- `~/.gradle/wrapper/dists` contains `gradle-8.13-bin` and `gradle-9.9.4-bin`
  (no `gradle-9.4.1-bin` cached for the base/lead app wrapper).

### 1.2 Release variants (from `android/build-variants.sh`)

Matrix (`android/build-variants.sh:96-99` base; lead `:106-109` — identical values):

| Variant | NDK | API | `-march` | APK suffix | Build dir |
|---|---|---|---|---|---|
| `legacy` | 29.0.14206865 | 29 | `armv8.1-a` | `legacy-armv8.1-sdk29` | `build-legacy` |
| `a11` | 29.0.14206865 | 29 | `armv8.2-a+dotprod+fp16` | `a11-armv8.2-sdk29` | `build-a11` |
| `a13` | 29.0.14206865 | 33 | `armv8.2-a+dotprod+fp16` | `a13-armv8.2-sdk33` | `build-a13` |
| `a15` | 29.0.14206865 | 35 | `armv8.2-a+dotprod+fp16` | `a15-armv8.2-sdk35` | `build-a15` |

Default list: `VARIANTS="${VARIANTS:-${*:-legacy a11 a13 a15}}"` (`build-variants.sh:101`
base; lead `:111`). Each variant configures into its own `build-<name>` directory
(`:149-150` base; lead `:170`); objects are not shared between variants.

### 1.3 App toolchain at base `5500d41` / lead worktree

| Item | Value | Evidence |
|---|---|---|
| Gradle wrapper | `9.4.1`, sha256 `2ab2958f2a1e51120c326cad6f385153bb11ee93b3c216c5fccebfdfbb7ec6cb` | `android/armsx3-ui/gradle/wrapper/gradle-wrapper.properties:4-5` |
| AGP | `9.2.1` | `android/armsx3-ui/gradle/libs.versions.toml:5` |
| JDK | 17+ (daemon toolchain 21 in `gradle-daemon-jvm.properties:12`) | `.github/workflows/armsx3.yml:54`, lead `README.md:18` |
| App SDKs | `compileSdk = 37`, `targetSdk = 37`, default `minSdk = 33` | `android/armsx3-ui/app/build.gradle.kts:28,35-36` |
| JNI glue CMake | `3.30.5` | `android/armsx3-ui/app/build.gradle.kts:124-126` |
| Flavors | `github` (`com.armsx3`, self-updating) and `play` (`com.armsx3.play`) | `android/armsx3-ui/app/build.gradle.kts:87-102` |

### 1.4 `referenced_app_toolchain` — shell branch (not the core build)

The minimal standalone shell landed on branch `tower/ps3apk/shell`
(commits `6040ff8`, `577b336`; worktree
`/home/vgpnk/Projects/ps3apk/.tower/worktrees/shell`). It replaces the app module
config for final integration; it does **not** change the core toolchain above.

| Item | Value | Evidence (shell worktree) |
|---|---|---|
| `compileSdk` / `targetSdk` | `36` / `36` | `android/armsx3-ui/app/build.gradle.kts:14,20` |
| `minSdk` | `29` | `android/armsx3-ui/app/build.gradle.kts:19` |
| `ndkVersion` | `29.0.14206865` | `android/armsx3-ui/app/build.gradle.kts:15` |
| AGP | `9.5.3` | `android/armsx3-ui/build.gradle.kts:4` |
| Gradle wrapper | `9.9.4` | `android/armsx3-ui/gradle/wrapper/gradle-wrapper.properties:3` |
| JNI glue CMake | `3.22.1` | `android/armsx3-ui/app/build.gradle.kts:44-48`, `app/src/main/cpp/CMakeLists.txt:1` |
| Application id / flavors | `com.armsx3`, no product flavors | `app/build.gradle.kts:13,18` |
| APK task | `:app:assembleRelease` | `README.md:41` |
| License assets | `assets/licenses/GPL-2.0.txt`, `assets/licenses/THIRD_PARTY_NOTICES.txt` (`open_source_licenses.json` removed) | `android/armsx3-ui/app/src/main/assets/licenses/` |

## 2. Fetching and verifying dependencies

Only 24 of the 32 submodules are needed for the Android arm64 core. The other
8 (`3rdparty/7zip/7zip`, `3rdparty/FAudio`, `3rdparty/discord-rpc/discord-rpc`,
`3rdparty/feralinteractive/feralinteractive`, `3rdparty/ffmpeg`,
`3rdparty/libsdl-org/SDL`, `3rdparty/opencv/opencv`, `3rdparty/zlib/zlib`) are
marked `not-needed-on-android` in `deps.json` with file:line evidence.
CI still checks out all 32 because `.github/workflows/armsx3.yml:49` uses
`submodules: recursive`.

```sh
# from the repository root
bash tools/deps/manifests/fetch-required.sh             # fetch core-required deps at pins
bash tools/deps/manifests/fetch-required.sh --check     # verify only; exit 1 if missing/drifted
bash tools/deps/manifests/fetch-required.sh --dry-run   # print what would run; exit 1 if missing/drifted
bash tools/deps/manifests/fetch-required.sh --include-app  # also fetch libadrenotools (app-JNI only)
bash tools/deps/manifests/verify-pins.sh                # offline pin + toolchain verification
bash tools/deps/manifests/verify-pins.sh --include-app  # also require libadrenotools
```

What `fetch-required.sh` does (driven by `deps.json`, never pipes a remote script
to a shell; network access is only `git`):

1. Checks every core-required manifest pin against the gitlink in `HEAD`; aborts
   if they disagree.
2. **24 required submodules** — one
   `git submodule update --init -- <paths>` call. If the repository has no
   configured remote, it supplies the manifest's resolved URLs via
   `-c submodule.<name>.url=...` (relative `.gitmodules` URLs otherwise need a remote).
3. **`3rdparty/librashader`** (external checkout, `.gitignore:158-161`, pin
   `87e8a97b50516d997defeaa168173dcd185d4022`) — `git init` + shallow fetch of the
   pin + `checkout FETCH_HEAD` (same pattern as `.github/workflows/armsx3.yml:88-96`).
4. **`build-deps/abseil-cpp`** — the Abseil `20250512.1` commit
   `76bb24329e8bf5f39704eb10d21b9a80befa7c81` prefetched for offline configure.
5. With `--include-app`: **`android/armsx3-ui/app/src/main/cpp/libadrenotools`**
   (app-JNI only, pin `8fae8ce254dfc1344527e05301e43f37dea2df80`, workflow
   `:98-105`) plus its `git submodule update -q --init --depth 1`.

Existing checkouts at the wrong commit are reported as `[DRIFT]` and never
overwritten (non-zero exit). `--check`/`--dry-run` exit 1 while anything
required is missing or drifted; they never modify the worktree.

Manual equivalent for the two non-submodule checkouts (from README/workflow):

```sh
git init -q 3rdparty/librashader
git -C 3rdparty/librashader fetch -q --depth 1 \
  https://github.com/SnowflakePowered/librashader.git 87e8a97b50516d997defeaa168173dcd185d4022
git -C 3rdparty/librashader checkout -q FETCH_HEAD

git init -q android/armsx3-ui/app/src/main/cpp/libadrenotools
git -C android/armsx3-ui/app/src/main/cpp/libadrenotools fetch -q --depth 1 \
  https://github.com/bylaws/libadrenotools.git 8fae8ce254dfc1344527e05301e43f37dea2df80
git -C android/armsx3-ui/app/src/main/cpp/libadrenotools checkout -q FETCH_HEAD
git -C android/armsx3-ui/app/src/main/cpp/libadrenotools submodule update -q --init --depth 1
```

### Observed verification in `core-w1` (uninitialized worktree)

```text
$ bash tools/deps/manifests/verify-pins.sh
verify-pins: OK=51 FAIL=25 WARN=3 SKIP=11
verify-pins: RESULT: FAIL        # exit code 1
```
- 25 FAIL = 24 required submodules `uninitialized/missing` (each prints
  `fix: git submodule update --init -- <path>`) + `3rdparty/librashader: missing`.
- 11 SKIP = 8 `not-needed-on-android` submodules (expected uninitialized) +
  `libadrenotools` (app-JNI; use `--include-app`) + `zerofg`/`fmt` (optional).
- 3 WARN = `abseil-cpp` not prefetched, `android-37` SDK platform missing,
  FFmpeg static build not present yet.
- `fetch-required.sh --check` and `--dry-run` both exit 1 with
  `failures=0 missing=26` (24 submodules + librashader + abseil cache) and print
  the exact fix/fetch commands without modifying anything.

As a read-only cross-check against the lead worktree (all 24 required
submodules initialized, `3rdparty/librashader` and Abseil/FFmpeg present):

```text
$ bash tools/deps/manifests/verify-pins.sh --repo-root /home/vgpnk/Projects/ps3apk/.tower/worktrees/core
verify-pins: OK=78 FAIL=0 WARN=1 SKIP=11
verify-pins: RESULT: PASS        # exit code 0; only WARN is SDK platform android-37 missing
```

## 3. Configure the core

From the repository root (upstream RPCS3 assumes `CMAKE_SOURCE_DIR == repo root`):

```sh
bash android/configure.sh
# CI also stamps the version first and passes the 8.2 ISA:
bash android/stamp-git-version.sh && bash android/configure.sh -DARMSX3_ARM_MARCH=armv8.2-a+dotprod+fp16
```

Defaults in the script: `NDK_VERSION=29.0.14206865`, `CMAKE_VERSION=3.30.5`,
`ANDROID_API=33`, `ANDROID_ABI=arm64-v8a`, `BUILD_DIR=$ROOT/build-android`,
`CMAKE_BUILD_TYPE=Release`, generator `Ninja`, toolchain
`$ANDROID_HOME/ndk/$NDK_VERSION/build/cmake/android.toolchain.cmake`.
Extra arguments are forwarded to CMake (`"$@"`).

Pinned CMake options in the **lead** `android/configure.sh` (base `5500d41` had a
shorter list: no `USE_VULKAN=ON`, no `ARMSX3_ENABLE_ZEROFG`/`REMOTE_PLAY`, fewer
`USE_SYSTEM_*` pins):

```text
-DUSE_NATIVE_INSTRUCTIONS=OFF
-DUSE_SDL=OFF -DUSE_SYSTEM_SDL=OFF -DUSE_GAMEMODE=OFF
-DUSE_SYSTEM_LIBUSB=OFF -DUSE_SYSTEM_CURL=OFF -DUSE_SYSTEM_OPENCV=OFF
-DUSE_SYSTEM_FFMPEG=OFF -DUSE_SYSTEM_ZLIB=ON
-DUSE_SYSTEM_PUGIXML=OFF -DUSE_SYSTEM_LIBPNG=OFF -DUSE_SYSTEM_GLSLANG=OFF
-DUSE_SYSTEM_PROTOBUF=OFF -DUSE_SYSTEM_WOLFSSL=OFF -DUSE_SYSTEM_MINIUPNPC=OFF
-DUSE_SYSTEM_RTMIDI=OFF -DUSE_SYSTEM_ZSTD=OFF -DUSE_SYSTEM_HIDAPI=OFF
-DUSE_SYSTEM_CUBEB=OFF -DUSE_SYSTEM_VULKAN_MEMORY_ALLOCATOR=OFF -DUSE_SYSTEM_OPENAL=OFF
-DUSE_VULKAN=ON
-DUSE_DISCORD_RPC=OFF -DUSE_FAUDIO=OFF -DUSE_LIBEVDEV=OFF
-DARMSX3_ENABLE_ZEROFG=OFF -DARMSX3_ENABLE_REMOTE_PLAY=OFF
-DWITH_LLVM=ON -DBUILD_LLVM=ON -DSTATIC_LINK_LLVM=ON
-DUSE_LTO=OFF -DASMJIT_NO_SHM_OPEN=ON
```

### What configure does (observed in the lead worktree)

- **FFmpeg 8.1.1** (see §6): `android/ffmpeg.cmake` is included from root
  `CMakeLists.txt:133-134` before `add_subdirectory(3rdparty)`. If
  `build-ffmpeg/8.1.1-arm64-v8a-<sha1(build-ffmpeg.sh)[:10]>/lib/libavcodec.a`
  is absent it runs `android/build-ffmpeg.sh "$ANDROID_NDK" "$FFMPEG_PATH"` at
  configure time. Observed lead output:
  `build-ffmpeg/8.1.1-arm64-v8a-82fe72c4bc/{BUILDINFO,lib/libavcodec.a,libavformat.a,libavutil.a,libswscale.a,libswresample.a}`.
- **Abseil 20250512.1** (`76bb24329e8bf5f39704eb10d21b9a80befa7c81`): lead
  `3rdparty/protobuf/CMakeLists.txt:26-38` pins it with `FetchContent_Declare`
  before `add_subdirectory(protobuf)` (base relied on protobuf's own
  `cmake/dependencies.cmake:15` mutable tag `20250512.1`). Observed lead
  `build-android/_deps/` contains exactly `absl-build`, `absl-src`, `absl-subbuild`;
  `absl-src` HEAD is `76bb24329e8bf5f39704eb10d21b9a80befa7c81`, `git describe`
  `20250512.1`, `LICENSE` is Apache-2.0. Configure performs network access for
  this unless `-DFETCHCONTENT_SOURCE_DIR_ABSL=<abs checkout>` is passed (e.g.
  `-DFETCHCONTENT_SOURCE_DIR_ABSL="$PWD/build-deps/abseil-cpp"` after
  `fetch-required.sh`).
- **ZeroFG OFF**: `ARMSX3_ENABLE_ZEROFG=OFF` (lead `configure.sh:79`, lead
  `android/CMakeLists.txt` option default `OFF`); the `include(FetchContent)` /
  `FetchContent_Declare(zerofg...)` / `fmt` block sits inside
  `if(ARMSX3_ENABLE_ZEROFG AND CMAKE_ANDROID_ARCH_ABI STREQUAL "arm64-v8a")`.
  Observed: no `_deps/zerofg*`; the only `zerofg` matches in `build.ninja` are
  the always-built adapter sources `rpcs3/Emu/RSX/VK/ZeroFG/VKZeroFG.cpp` and
  `VKZeroFGLog.cpp` (`build.ninja:64844,64854` in the lead build dir).
- **Remote play OFF**: `ARMSX3_ENABLE_REMOTE_PLAY=OFF` (lead `configure.sh:80`
  and lead `android/CMakeLists.txt`); when OFF the core defines
  `ARMSX3_NO_REMOTE_PLAY` on `rpcs3_emu` (PUBLIC) and `armsx3-core` (PRIVATE),
  and `src/remote_play.cpp` / `src/remote_play_upnp.cpp` are not built. Observed:
  lead `build-android/build.ninja` contains 617 occurrences/lines of
  `ARMSX3_NO_REMOTE_PLAY`. `miniupnpc` remains linked for RPCN/NP UPnP.
- **Lead measured**. Clean bounded configure passed (lead-reported 27s clean / 12s
  reconfigure). Observed `build-android/CMakeCache.txt` confirms
  `ANDROID_PLATFORM=android-33`, `ANDROID_ABI=arm64-v8a`,
  `CMAKE_BUILD_TYPE=Release`, `USE_VULKAN=ON`, all `USE_SYSTEM_*` values above,
  `WITH_LLVM=ON`, `BUILD_LLVM=ON`, `STATIC_LINK_LLVM=ON`,
  `ARMSX3_ENABLE_ZEROFG=OFF`, `ARMSX3_ENABLE_REMOTE_PLAY=OFF`, `USE_LTO=OFF`,
  `ASMJIT_NO_SHM_OPEN=ON`, and `CMAKE_TOOLCHAIN_FILE` under NDK
  `29.0.14206865`. `build-android/build.ninja:65212` defines
  `build android/libarmsx3-core.so`.

## 4. Build the core

```sh
PATH="$ANDROID_HOME/cmake/3.30.5/bin:$PATH" \
  ninja -C build-android android/libarmsx3-core.so
# CI (workflow:114-115):
#   export PATH="$ANDROID_HOME/cmake/$CMAKE_VERSION/bin:$PATH"
#   timeout 19000 ninja -C build-android android/libarmsx3-core.so
```

- Target: `android/libarmsx3-core.so`
- Output: `build-android/android/libarmsx3-core.so` (unstripped; the lead/README
  estimate is ~1.3 GB)
- An always-built custom target `armsx3_spu_codegen_identity` runs
  `python3 android/spu_codegen_identity.py` before `rpcs3_emu` compiles
  (`base android/CMakeLists.txt:111-133`) and depends on LLVM generated-header
  targets (`intrinsics_gen`, `vt_gen`, `analysis_gen`, `target_parser_gen`,
  `omp_gen`, `acc_gen`).
- **Not run by this lane** (no full compile was attempted).

### Strip and stage (what the app packages)

CI on Linux (`workflow:124-129`):

```sh
strip="$ANDROID_HOME/ndk/$NDK_VERSION/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-strip"
mkdir -p android/armsx3-ui/app/src/main/jniLibs/arm64-v8a
"$strip" --strip-unneeded \
  -o android/armsx3-ui/app/src/main/jniLibs/arm64-v8a/libarmsx3-core.so \
  build-android/android/libarmsx3-core.so
```

`android/build-variants.sh` (lead) probes the installed NDK host directory
instead of hardcoding `darwin-x86_64`
(`lead build-variants.sh:146-156,227-234`):

```sh
# finds $ANDROID_HOME/ndk/<ndk>/toolchains/llvm/prebuilt/*/bin containing
# llvm-strip and llvm-readelf, then:
"$strip" --strip-unneeded -o "$UI/app/src/main/jniLibs/arm64-v8a/libarmsx3-core.so" \
  "$build_dir/android/libarmsx3-core.so"
```

Staged path expected by Gradle: `android/armsx3-ui/app/src/main/jniLibs/arm64-v8a/libarmsx3-core.so`.
The README (lead) also shows the manual `llvm-strip` + `cp` into that directory.

## 5. Variants and Play AAB

### 5.1 `android/build-variants.sh`

```sh
android/build-variants.sh                 # all four: legacy a11 a13 a15 (sequential)
android/build-variants.sh a13             # one variant
android/build-variants.sh a13 a15         # subset
VARIANTS="a13" android/build-variants.sh
ARMSX3_PGO=generate android/build-variants.sh a15   # instrumented core; APK name gets -PGO-RECORD
ARMSX3_PGO=use ARMSX3_PGO_PROFILE=/abs/merged.profdata android/build-variants.sh a15
ARMSX3_LTO=on android/build-variants.sh a15
```

Environment: `ANDROID_HOME` (lead probes `~/Android/Sdk`, `~/Library/Android/sdk`),
`JAVA_HOME` (lead falls back to Android Studio jbr, then `java` on PATH),
`CMAKE_VERSION=3.30.5`, `OUT_DIR=$HOME/Downloads`, `NINJA_JOBS`,
`ARMSX3_PGO=off|generate|use` (default off), `ARMSX3_PGO_PROFILE` (required for
`use`), `ARMSX3_LTO=off|on` (default off; `configure.sh` defaults `-DUSE_LTO=OFF`).

Per variant (`base build-variants.sh:135-243`; lead `:160-260`):
1. Configure if `build-<name>/build.ninja` is missing or does not contain
   `aarch64-none-linux-android<api>`, `-march=<march>`, matching PGO/LTO state:
   `NDK_VERSION=<ndk> ANDROID_API=<api> BUILD_DIR=build-<name> bash android/configure.sh -DARMSX3_ARM_MARCH=<march> -DARMSX3_PGO=<pgo> -DARMSX3_PGO_PROFILE=<profile> -DUSE_LTO=<ON|OFF>`.
2. `PATH="$ANDROID_HOME/cmake/3.30.5/bin:$PATH" ninja -C build-<name> android/libarmsx3-core.so`
3. `llvm-readelf -S` checks `__llvm_prf_cnts` matches the PGO mode; mismatch refuses to package.
4. Strip into `jniLibs/arm64-v8a/libarmsx3-core.so`.
5. `(cd android/armsx3-ui && ./gradlew --quiet :app:assembleGithubRelease -Parmsx3.minSdk=<api> -Parmsx3.needsDotprod=<true|false>)`
6. Copy `app/build/outputs/apk/github/release/app-github-release.apk` to
   `$OUT_DIR/ARMSX3-<versionName>-<suffix>.apk` (PGO generate adds `-PGO-RECORD`).

Note: the gateway/base app has `github`/`play` flavors; the shell branch app has
no flavors and uses `:app:assembleRelease` — see §10.

### 5.2 `android/build-play-aab.sh`

Preconditions:
- Legacy core present at `build-legacy/android/libarmsx3-core.so` (build with
  `android/build-variants.sh legacy`, or directly
  `ninja -C build-legacy android/libarmsx3-core.so`); otherwise it exits:
  `FAIL: legacy core not built. Run: ninja -C build-legacy android/libarmsx3-core.so`
  (`base build-play-aab.sh:86-88`; lead `:100-102`).
- `android/armsx3-ui/keystore.properties` with a real upload key (`storeFile`,
  `storePassword`, `keyAlias`, `keyPassword`; placeholders rejected). See
  `base build-play-aab.sh:49-75`; lead `:63-...`.
- `JAVA_HOME`/java (lead falls back to Android Studio jbr, then PATH java).
- `PLAY_MIN_SDK` (default `30`, `base :31`), `OUT_DIR`, `ANDROID_HOME`,
  `NDK_VERSION=29.0.14206865` (lead).

Steps (`base build-play-aab.sh:83-216`; lead `:105-236`):
1. Stamp version (`android/stamp-git-version.sh`).
2. Probe NDK LLVM tools (lead `:105-115`), reject PGO recording core via
   `llvm-readelf -S` (`__llvm_prf_cnts`), strip legacy core into
   `jniLibs/arm64-v8a/libarmsx3-core.so`, remove stale `libarmsx3_lsfg.so`.
3. `(cd android/armsx3-ui && ./gradlew --quiet :app:bundlePlayRelease -Parmsx3.minSdk=$MIN_SDK -Parmsx3.noMinify -Parmsx3.uploadSigning)`
   → `android/armsx3-ui/app/build/outputs/bundle/playRelease/app-play-release.aab`.
4. Extract AAB to a temp dir and fail closed unless forbidden permissions
   (`REQUEST_INSTALL_PACKAGES`, `MANAGE_EXTERNAL_STORAGE`, foreground
   microphone/media-playback services), `applicationId com.armsx3.play`, and
   `libarmsx3-core.so` are all as expected.
5. Copy to `$OUT_DIR/ARMSX3-<versionName>-play.aab`.

**Not run by this lane** (no Gradle/Play build was attempted). Shell branch has
no flavors: `:app:bundlePlayRelease` and the `com.armsx3.play` check need parent
integration.

## 6. External FFmpeg 8.1.1 (configure-time download + build)

| Field | Value | Evidence |
|---|---|---|
| Version | `8.1.1` | `android/build-ffmpeg.sh:20`, `android/ffmpeg.cmake:22` |
| URL | `https://github.com/ffmpeg/ffmpeg/archive/n8.1.1.tar.gz` | `android/build-ffmpeg.sh:22` |
| SHA512 | `e858e92e5eb08d562302cde371af55917df6e1fe53994e18462a3c929a40ede1828c2bd53c2a7d65a2cfd791782ead3cd94efb2def904f49cb5dd8ab5cd4256f` (128 hex) | `android/build-ffmpeg.sh:21` |
| Builder | `android/build-ffmpeg.sh <ndk dir> <install prefix>` | script usage `:16` |
| Invocation | `android/ffmpeg.cmake:38-45` at configure time when `lib/libavcodec.a` missing; `include(android/ffmpeg.cmake)` at root `CMakeLists.txt:133-134` | source-read |
| Cache path | `build-ffmpeg/8.1.1-arm64-v8a-<sha1(build-ffmpeg.sh)[:10]>` = `build-ffmpeg/8.1.1-arm64-v8a-82fe72c4bc` | `android/ffmpeg.cmake:31-34`; observed hash `82fe72c4bc9de2917dd38245c8e38e9c4e7f6bdc` |
| API default | `FFMPEG_API=29` (lowest variant; one build serves all variants) | `android/build-ffmpeg.sh:26` |
| Installed libs | `libavcodec.a`, `libavformat.a`, `libavutil.a`, `libswscale.a`, `libswresample.a` | `android/ffmpeg.cmake:57-61`; observed in lead `build-ffmpeg/.../lib/` |
| License | LGPL-2.1-or-later (no `--enable-gpl`, `--enable-version3`, or `--enable-nonfree` in script or observed `FFMPEG_CONFIGURATION`) | `android/build-ffmpeg.sh:101-112`; observed lead `BUILDINFO` |

Script behavior (`android/build-ffmpeg.sh`):
- Host tag: `Darwin` → `darwin-x86_64`, `Linux` → `linux-x86_64`, other hosts
  exit 1 (`:28-32`); uses `$NDK/toolchains/llvm/prebuilt/$HOST_TAG`.
- Downloads with `curl -fL --retry 3` (`:45`), verifies with
  `shasum -a 512` (`:46-52`), extracts (`:54-55`), cross-configures
  `--target-os=android --arch=aarch64 --enable-cross-compile --cc=...aarch64-linux-android${API}-clang --enable-static --disable-shared --enable-pic ...`
  (`:100-112`), `make -j$JOBS && make install` (`:114-116`), writes
  `$PREFIX/BUILDINFO` (`:118-123`), removes the work directory.
- Observed lead `build-ffmpeg/8.1.1-arm64-v8a-82fe72c4bc/BUILDINFO`:
  - line 1: `ffmpeg 8.1.1 (https://github.com/ffmpeg/ffmpeg/archive/n8.1.1.tar.gz, sha512 e858e92e...)`
  - line 2: `api 29, ndk 29.0.14206865`
  - line 3: `#define FFMPEG_CONFIGURATION "--prefix=.../build-ffmpeg/8.1.1-arm64-v8a-82fe72c4bc --target-os=android --arch=aarch64 --enable-cross-compile --cc=.../aarch64-linux-android29-clang ..."`
- The script always downloads; there is no local-tarball switch (source-read).
  A pre-built `build-ffmpeg/<version>-arm64-v8a-<hash>/lib/libavcodec.a` makes
  configure skip the download+build (`android/ffmpeg.cmake:38`).

## 7. Abseil (expected FetchContent, non-submodule)

- Pinned version `20250512.1` (Abseil LTS), commit
  `76bb24329e8bf5f39704eb10d21b9a80befa7c81`, repo
  `https://github.com/abseil/abseil-cpp.git`.
- Lead change: `3rdparty/protobuf/CMakeLists.txt:26-38` adds
  `FetchContent_Declare(absl ... GIT_TAG 76bb24329e8bf5f39704eb10d21b9a80befa7c81)`,
  `ABSL_BUILD_TESTING=OFF`, `FetchContent_MakeAvailable(absl)` before
  `add_subdirectory(protobuf)`. Base `5500d41` relied on protobuf's own
  `cmake/dependencies.cmake:15` (`set(abseil-cpp-version "20250512.1")`, a
  mutable tag); the pinned commit matches protobuf's
  `protobuf_deps.bzl:89` (`Abseil LTS 20250512.1`).
- Protobuf version: `33.4` / C++ `libprotobuf 6.33.4`
  (`3rdparty/protobuf/protobuf/CMakeLists.txt:93`, `version.json`).
- Offline: prefetch with `fetch-required.sh` into `build-deps/abseil-cpp`, then
  pass `-DFETCHCONTENT_SOURCE_DIR_ABSL="$PWD/build-deps/abseil-cpp"` to
  `android/configure.sh`.
- Observed: lead `build-android/_deps/absl-src` (HEAD `76bb2432...`,
  `git describe` `20250512.1`, `LICENSE` Apache-2.0).

## 8. ZeroFG (default OFF; no FetchContent)

- Lead: `option(ARMSX3_ENABLE_ZEROFG "Build ZeroFG frame generation" OFF)` and
  `android/configure.sh` passes `-DARMSX3_ENABLE_ZEROFG=OFF`. The adapter files
  `rpcs3/Emu/RSX/VK/ZeroFG/VKZeroFG.cpp` and `VKZeroFGLog.cpp` are always
  compiled (no-op without `ARMSX3_HAS_ZEROFG`), but `include(FetchContent)` and
  the ZeroFG/`{fmt}` declarations are inside the `if(ARMSX3_ENABLE_ZEROFG AND
  CMAKE_ANDROID_ARCH_ABI STREQUAL "arm64-v8a")` block.
- Base `5500d41`: `option(ARMSX3_ENABLE_ZEROFG ... ON)` (`android/CMakeLists.txt:148`)
  — would FetchContent at configure unless overridden.
- Optional pins if enabled: ZeroFG `1.3.0` commit
  `2d15f6e935aae056fabb57a8fde196475fb92a77`
  (`https://github.com/hy300leosquizz-ctrl/ZeroFG.git`), `{fmt}` `11.1.4` commit
  `123913715afeb8a437e6388b4473fcc4753e1c9a`
  (`https://github.com/fmtlib/fmt.git`); `-DZEROFG_SOURCE_DIR=<local checkout>`
  avoids the ZeroFG fetch (fmt is still declared).
- Observed lead configure: no `_deps/zerofg` or `_deps/fmt`; only `absl-*` in
  `_deps`.

## 9. Failure modes and exact messages

| Situation | Message / behaviour | Source |
|---|---|---|
| NDK missing | `NDK not found: <path>` (exit 1) | `configure.sh:30` base; lead `:37` |
| SDK CMake missing | `cmake not found: <path>` (exit 1) | `configure.sh:31` base; lead `:38` |
| Required submodule missing | CMake fails when the submodule directory is absent, e.g. `add_subdirectory` given a non-existent source dir (CMake-generated; not triggered here), or the script's own error below | source-read / inferred |
| LLVM submodule missing / LLVM not built | `Couldn't build LLVM from the submodule. You might need to run \`git submodule update --init\`` | `3rdparty/llvm/CMakeLists.txt:56` (FATAL_ERROR; `add_subdirectory(llvm/llvm ...)` at `:49`) |
| `3rdparty/librashader` missing (lead) | `ARMSX3: 3rdparty/librashader is missing; fetch SnowflakePowered/librashader at 87e8a97b50516d997defeaa168173dcd185d4022 (see tools/deps/manifests/BUILD.md)` | lead `android/CMakeLists.txt` configure check (FATAL_ERROR); base has no check |
| `3rdparty/librashader` missing (base `5500d41`) | No configure check; compile fails on `#include <librashader_ld.h>` in `rpcs3/Emu/RSX/VK/upscalers/librashader_pass.h:38` (`'librashader_ld.h' file not found`, inferred, not triggered) | source-read |
| Abseil not reachable and no offline override | FetchContent failure at configure (git clone error for `https://github.com/abseil/abseil-cpp.git`); use `-DFETCHCONTENT_SOURCE_DIR_ABSL=<checkout>` | lead `3rdparty/protobuf/CMakeLists.txt:26-38`; not triggered |
| FFmpeg build fails at configure | `ARMSX3: building ffmpeg failed (android/build-ffmpeg.sh)` | `android/ffmpeg.cmake:45` (FATAL_ERROR) |
| FFmpeg SHA512 mismatch | `build-ffmpeg.sh: SHA512 mismatch for <URL>` / `expected <sha512>` / `got <sha512>` (exit 1) | `android/build-ffmpeg.sh:47-52` |
| FFmpeg wrong arch / host / compiler | `ARMSX3: android/build-ffmpeg.sh only builds ffmpeg for arm64` (`ffmpeg.cmake:25`); `build-ffmpeg.sh: unsupported host <uname -s>` (`build-ffmpeg.sh:32`); `build-ffmpeg.sh: no compiler at <CC>` (`:37`) | source-read |
| Stale variant build dir (API/march/PGO/LTO mismatch) | `<name>: configure did not produce API <api> / -march=<march> / PGO <pgo> / LTO <lto> -- stale build dir? remove <build_dir>` | base `build-variants.sh:191-194`; lead `:215-217` |
| NDK has no llvm-strip/llvm-readelf (lead scripts) | `no llvm-strip/llvm-readelf under <ndk>/toolchains/llvm/prebuilt/*/bin` / `FAIL: llvm-strip/llvm-readelf not found under <NDK_DIR>` | lead `build-variants.sh:154`; lead `build-play-aab.sh:114` |
| Base scripts on Linux host (`5500d41`) | Hardcoded `toolchains/llvm/prebuilt/darwin-x86_64/bin/llvm-strip` / `llvm-readelf` fail on Linux (`No such file or directory`) | base `android/build-variants.sh:202,208`; base `android/build-play-aab.sh:92,102` — fixed in lead tree |
| Play AAB without legacy core | `FAIL: legacy core not built. Run: ninja -C build-legacy android/libarmsx3-core.so` | base `build-play-aab.sh:86-88`; lead `:100-102` |
| Play AAB without upload key | `FAIL: upload key not configured ...` with `keystore.properties` template instructions | base `build-play-aab.sh:49-75` |
| Play AAB with PGO-recording core | `FAIL: the legacy core is a PGO recording build (ARMSX3_PGO=generate). Rebuild it without.` | base `build-play-aab.sh:103-105` |
| Gradle APK build with missing SDK platform | Base/lead `compileSdk = 37` needs `$ANDROID_HOME/platforms/android-37`; this host has only `android-35`/`android-36` (not triggered; shell branch uses `compileSdk = 36`) | observed host / `app/build.gradle.kts:28`; `shell:app/build.gradle.kts:14` |

## 10. Risks / unfinished work (do not treat as verified)

1. **Worktree submodules uninitialized**: `core-w1` has all 32 submodules
   uninitialized (gitlinks only). Run `fetch-required.sh` before configure; the
   24 required ones must be at the pins in `deps.json` (verified against HEAD
   gitlinks by `verify-pins.sh`).
2. **Base-commit script bugs fixed only in the lead worktree** (not modified by
   `tools/deps/manifests/`; parent must integrate):
   - `darwin-x86_64` hardcoding (`base build-variants.sh:202,208`,
     `base build-play-aab.sh:92,102`) → lead probes
     `$NDK/toolchains/llvm/prebuilt/*/bin` (`lead build-variants.sh:146-156,227-234`;
     `lead build-play-aab.sh:105-115,124`).
   - `ANDROID_HOME` / `JAVA_HOME` Linux fallbacks (base defaulted to macOS paths).
   - No configure-time check for missing `3rdparty/librashader` (lead adds
     FATAL_ERROR).
   - `ARMSX3_ENABLE_ZEROFG` default ON at base (lead sets OFF + pins in configure).
   - Remote-play source removal / `ARMSX3_NO_REMOTE_PLAY` (lead; `miniupnpc`
     stays linked for RPCN/NP).
3. **Shell branch app integration**: shell branch has no product flavors and
   `:app:assembleRelease`; `android/build-play-aab.sh` still expects
   `:app:bundlePlayRelease -Parmsx3.noMinify -Parmsx3.uploadSigning` and
   `com.armsx3.play`. App toolchain also changes (Gradle 9.4.1→9.9.4,
   AGP 9.2.1→9.5.3, compileSdk 37→36, minSdk 33→29, JNI CMake 3.30.5→3.22.1).
   `deps.json` records both under `toolchain` and `referenced_app_toolchain`.
4. **Host SDK platform gap**: this host has Android platforms 35/36 only;
   base/lead `compileSdk = 37` would fail Gradle until platform 37 is installed
   (core configure/ninja only use the NDK sysroot).
5. **Network at configure**: even with ZeroFG OFF, configure downloads Abseil
   (pinned commit) unless `-DFETCHCONTENT_SOURCE_DIR_ABSL` is set, and builds
   FFmpeg 8.1.1 from a GitHub tarball on first configure (`build-ffmpeg.sh`
   always curls; no local tarball option). Both are SHA/pin verified.
6. **Legal review items** (see `LICENSES.md`): Apache-2.0 components linked into
   GPL-2.0-only core (LLVM with LLVM exception, SPIRV-Cross, Oboe, Abseil) —
   compatibility disputed, legal review UNKNOWN; wolfSSL GPLv2 election via the
   `LICENSING` exception (RPCS3 listed; ARMSX3 declares itself RPCS3-derived) —
   residual scope risk for legal review, not an established conflict, no
   commercial licence obtained; FFmpeg/libusb/SoundTouch LGPL static-link
   relinking/source obligations.
7. **Licenses UNKNOWN for 8 not-needed submodules** (uninitialized everywhere):
   7zip, FAudio, discord-rpc, feralinteractive, ffmpeg, SDL, opencv, zlib.
   Verification commands are in `LICENSES.md`; CI's `submodules: recursive`
   still fetches them even though Android does not build them.
8. **Not run/verified by this lane**: full ninja compile, variant builds, PGO/LTO
   builds, Gradle APK/AAB builds, device install/run, actual failure-message
   triggers (all messages above are source-read unless marked observed).
9. **`android/build-variants.sh` comment/stale message**: base script comments
   say "all three"/"Both variants" while shipping four (`legacy/a11/a13/a15`);
   lead fixes the "four variants" comment. Not a functional issue.
10. **`android/armsx3-ui/app/src/main/jniLibs/arm64-v8a/libc++_shared.so`** is
    required at runtime by prebuilt `librashader.so` (jniLibs README) but is not
    a core dependency; not staged by the core commands above.
