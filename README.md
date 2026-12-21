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

## Direct USB DualSense (explicit opt-in)

The setup panel has an off-by-default **Enable Direct USB DualSense (054C:0CE6)** checkbox. When
enabled it asks Android for USB device permission, enumerates the DualSense HID interface, claims
it (forcing the kernel driver aside), and reads the interrupt IN endpoint with the asynchronous
`UsbRequest.queue()` / `UsbDeviceConnection.requestWait()` API. Android's public
`UsbDeviceConnection` API has no `interruptTransfer` method (verified against
`platforms/android-36/android.jar`); `UsbRequest` is the framework path documented for interrupt
endpoints. The kernel programs the endpoint's descriptor `bInterval`; the UI and logcat report the
actual `bInterval`, nominal full-speed and high-speed intervals, and the rate measured from received
reports. No fixed polling rate (including 8000 Hz) is promised or assumed. Stock DualSense USB
descriptors report `bInterval=6` (4 ms high-speed / 6 ms full-speed nominal); a `bInterval=1`
device is shown as 125 us high-speed / 1 ms full-speed nominal. Android's Java USB API does not
expose device speed, so the status text keeps both nominal interpretations and labels the observed
cadence; the measured Hz is evidence only after reports arrive.

Direct mode is independent of the existing Android `InputDevice` path and the touch overlay: with
the checkbox off (or USB unavailable), standard gamepad input and touch work as before. While
active, direct digital bits OR with standard/touch buttons, triggers take the maximum, and direct
sticks are used unless the touch overlay is steering that stick; direct sticks use the same
0.08 centre deadzone as the standard Android stick path. Direct input is gated to a focused,
active running game (state 3) with the
setup panel hidden; standard Android key/motion handling is unchanged. Pending direct digital
transitions are flushed when direct state clears so a queued press cannot replay after detach, and
non-direct/touch holds stay visible. Direct state is cleared on timeout, error, detach, disable,
pause, stop, and destroy, and USB resources are released by the reader thread on detach and
`onStop`/`onDestroy`. Permission denial, a missing HID interrupt IN endpoint,
`claimInterface`/`UsbRequest` failure, five consecutive malformed/short reports, or a no-report stall
(500 ms minimum, scaled from `bInterval`) stop the session and show an error in the status text
instead of simulating input; isolated malformed reports are counted in the status and do not stop
the stream. The manifest declares `android.hardware.usb.host` with `required="false"`; no runtime
library or additional manifest permission is added, and USB access uses Android's runtime USB
permission dialog.

Protocol assumptions and primary sources:

- Device match: Sony USB VID `0x054c`, DualSense PID `0x0ce6`; standard DualSense only (DualSense
  Edge `0x0df2` is not matched). Interface match: USB HID class (3) with an interrupt IN endpoint,
  `wMaxPacketSize >= 64`, and `bInterval >= 1`.
- Input report: USB report ID `0x01`, 64 bytes including the report ID. Linux
  [`hid-playstation.c`](https://github.com/torvalds/linux/blob/4dd10fbbeb9c33709edc89916e19c03c780a0751/drivers/hid/hid-playstation.c)
  defines report IDs/sizes (lines 81-86), button masks (lines 98-113), the packed
  `struct dualsense_input_report` (lines 245-267), the hat mapping (lines 579-582), and USB parsing
  with `data[1]` as the report payload start (lines 1453-1497). USB IDs are in
  [`hid-ids.h`](https://github.com/torvalds/linux/blob/314f3a84a49480488e67fabbae70a2262ea2a33c/drivers/hid/hid-ids.h)
  lines 1360 and 1368. The parser maps bytes 1-2 (left X/Y), 3-4 (right X/Y), 5 (L2), 6 (R2),
  7 (sequence), 8 (hat + square/cross/circle/triangle), 9 (L1/R1/L2/R2/Create/Options/L3/R3), and
  10 (PS); touchpad, mic, motion, battery, audio, LEDs, haptics, Bluetooth report `0x31`, and Edge
  bits are ignored. Hat values 8-15 are treated as centre/null.
- Descriptor corroboration (secondary; linked from the Linux driver's public protocol docs):
  [`lsusb-descriptor-info.txt`](https://nondebug.github.io/dualsense/lsusb-descriptor-info.txt)
  shows HID interface 3, EP `0x84` interrupt IN, max packet 64, `bInterval 6`; the
  [report descriptor](https://github.com/nondebug/dualsense/blob/main/report-descriptor-usb.txt)
  shows report ID 1's six 8-bit axes, hat, 15 buttons, and 52 vendor bytes.
- Linux usbfs [`devio.c`](https://github.com/torvalds/linux/blob/0dd68b5d01d022fc9c5e71c82a82b0a94d3d0671/drivers/usb/core/devio.c)
  converts interrupt endpoint transfers to interrupt URBs (lines 1718-1731) and converts `bInterval`
  to `2^(bInterval-1)` microframes on high/super speed or `bInterval` milliseconds on full speed
  (lines 1900-1907). Android's [`UsbRequest.java`](https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/core/java/android/hardware/usb/UsbRequest.java)
  documents that interrupt endpoints are asynchronous (lines 36-39) and
  [`usbhost.c`](https://android.googlesource.com/platform/system/core/+/refs/heads/main/libusbhost/usbhost.c)
  selects `USBDEVFS_URB_TYPE_INTERRUPT` (lines 686-698).
- Permission responses use a mutable, package-explicit `PendingIntent` so Android can fill in
  `EXTRA_DEVICE` and `EXTRA_PERMISSION_GRANTED`; AOSP
  [`PendingIntentRecord.java`](https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/services/core/java/com/android/server/am/PendingIntentRecord.java)
  drops send-time extras for immutable intents (lines 489-495). The receiver is exported for the
  protected USB attach/detach broadcasts; permission results must carry the per-instance token,
  `UsbManager.hasPermission()` is checked before requesting permission and before non-callback
  connection attempts, a token-validated grant result is trusted, and a failed `openDevice` is
  reported visibly.

Synthetic parser tests (no JUnit/runtime dependency):

    export ANDROID_HOME=${ANDROID_HOME:-$HOME/Android/Sdk}
    rm -rf build/ds5-usb-test && mkdir -p build/ds5-usb-test
    javac -cp "$ANDROID_HOME/platforms/android-36/android.jar" -d build/ds5-usb-test \
      android/armsx3-ui/app/src/main/java/com/armsx3/PadState.java \
      android/armsx3-ui/app/src/main/java/com/armsx3/NativeBridge.java \
      android/armsx3-ui/app/src/main/java/com/armsx3/DualSenseUsb.java \
      tests/java/com/armsx3/DualSenseUsbParserTest.java
    java -cp "build/ds5-usb-test:$ANDROID_HOME/platforms/android-36/android.jar" \
      com.armsx3.DualSenseUsbParserTest

Expected output: `DualSenseUsbParserTest OK (142 checks)`. The tests cover the 64-byte neutral
report, stick/trigger byte mappings, all eight hat directions, centre/null hats, face/shoulder/
menu/PS/Edge-ignore bits, pad-state masks, wrong report IDs and lengths, trailing buffer bytes,
null/negative cases, and nominal/cadence classification (including that bInterval=1 text
distinguishes 125 us from 1 ms without advertising an unobserved 8000 Hz rate), plus the 0.08
stick-deadzone boundary.

Physical caveat: this change was built and tested with synthetic reports only; no physical
DualSense was attached to the build environment, so connectivity, real poll cadence, and any
specific Hz figure require the parent's hardware verification. The release APK is built with:

    (cd android/armsx3-ui && ./gradlew :app:assembleRelease)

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
    bash tests/arm64/integration/run_all.sh   # exits 77 without an adb device
    python3 tools/audit/scan_forbidden.py --root . --json
    bash tools/deps/manifests/verify-pins.sh --manifest-only

Generated files go to `$TMPDIR`, or to the ignored `build/` directory when it is
unset. `.github/workflows/checks.yml` runs the checks that need no device,
native build or submodule on every push.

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
