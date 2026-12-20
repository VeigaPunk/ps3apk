# PS3APK

A standalone minimal Android surface for running legally owned PS3 software.
It is derived from [ARMSX3](https://github.com/ARMSX2/ARMSX3) and the
[RPCS3](https://github.com/RPCS3/rpcs3) core, licensed GPL-2.0-only.

## Status

Development and verification are in progress. **No public release is ready,
and no PS3 game compatibility is claimed.**

The only commercial-game acceptance target is multiplayer playability and
connectivity for Call of Duty: Modern Warfare 2 (2009 PS3) and Call of Duty:
Black Ops (2010 PS3). Campaign, Zombies, Spec Ops and other local modes are
out of scope. MW2 and Black Ops must pass separately on the exact released APK.
RPCN is not Sony PSN and does not interoperate with real PS3 consoles.

The executable gate is in `tools/gate/`; release refusal is in
`scripts/release/guard.py`; fixture provenance is in `fixtures/`. All rungs
remain open until real evidence exists on physical ARM64 hardware with legal
firmware, games, accounts and peers. Emulator output is preflight only.

## Standalone scope

The APK contains the native core and a pure-framework Java shell with zero
declared runtime dependencies. Remote play/streaming, Discord, ZeroFG, a
companion app and decorative UI features are excluded. User-supplied firmware
and games are imported through Android's storage picker; nothing proprietary
is bundled.

Running the emulator requires a user-supplied PS3 firmware update
(`PS3UPDAT.PUP`) obtained from Sony and legally owned game media. Do not reuse
a PSN password for RPCN.

The shell exposes RPCN host credentials plus a Network section for the core's
`DNS address`, `IP swap list` (`host=ip&&host2=ip2`), `Internet enabled`,
`UPNP Enabled`, `Bind address`, `PSN status` (`Disconnected`, `Simulated` or
`RPCN`) and `PSN Country` (two-letter code such as `us`) settings. These values
are written to `config.yml` and applied on the next boot; a `PSN status` other
than `Disconnected` needs `Internet enabled` (`Connected`), because the core
resets it to `Disconnected` at boot otherwise. They do not make RPCN support
MW2 or Black Ops, and title connectivity still requires its own verified
backend and evidence.

## Build

Toolchain pins:

- **NDK 29.0.14206865** (clang 21). Do not lower to NDK 27 or 28: their clang
  versions reject upstream `[[noreturn]]` exception helpers under `-Werror`.
- **CMake 3.30.5** from the Android SDK and Ninja.
- **JDK 17 or newer**, Gradle 9.9.4 / AGP 9.5.3, Android platform 36 and
  build-tools 36.0.0.
- The core uses **ANDROID_API=33** (`android-33`), matching the app's
  `minSdk` 33. `ANDROID_ABI` is `arm64-v8a`.

Initialize the exact submodule commits and the pinned non-submodule
librashader checkout using `tools/deps/manifests/fetch-required.sh`. Pins,
license evidence and verification live in `tools/deps/manifests/` and
`tools/deps/audit/`.

    export ANDROID_HOME=$HOME/Android/Sdk
    bash android/configure.sh
    cmake --build build-android --target armsx3-core -j4

Two configure-time inputs remain pinned: FFmpeg 8.1.1 is built once from its
official source tarball by `android/build-ffmpeg.sh`, and Abseil is fetched by
protobuf at commit `76bb24329e8bf5f39704eb10d21b9a80befa7c81`. Pass
`-DFETCHCONTENT_SOURCE_DIR_ABSL=<checkout>` for an offline configure.

Stage and package the APK:

    "$ANDROID_HOME/ndk/29.0.14206865/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-strip" \
      --strip-unneeded build-android/android/libarmsx3-core.so
    cp build-android/android/libarmsx3-core.so \
      android/armsx3-ui/app/src/main/jniLibs/arm64-v8a/
    (cd android/armsx3-ui && ./gradlew :app:assembleRelease)

The APK is written under `android/armsx3-ui/app/build/outputs/apk/release/`.
A missing core is reported as an actionable error, never as successful boot.

## Verification

Run narrow checks after integration:

    python3 -m unittest discover -s tools/gate -p 'test_*.py'
    python3 -m unittest discover -s scripts/release -p 'test_*.py'
    python3 -m unittest discover -s fixtures -p 'test_*.py'
    python3 tools/netlab/runner/run_netlab.py
    bash tests/arm64/integration/run_all.sh
    python3 tools/audit/scan_forbidden.py --root . --json

The release guard must refuse while any required rung is open. Passing unit
tests, installing an APK, reaching a menu, or signing in does not establish
multiplayer playability.

## Legal

PS3APK is not affiliated with, endorsed by or sponsored by Sony Interactive
Entertainment. PlayStation, PS3 and XMB are trademarks of Sony Interactive
Entertainment Inc. Call of Duty and related names are trademarks of their
owners.

The combined work is GPL-2.0-only. Required third-party license texts and
source offers are tracked by `tools/deps/audit/NOTICE_INPUTS.md` and the
packaged `assets/licenses/` files. wolfSSL is documented under its bundled
GPLv3 license with the listed RPCS3 exception permitting GPLv2 election;
coverage for this derivative and other third-party license interactions
remain subject to final legal review before any public release.
