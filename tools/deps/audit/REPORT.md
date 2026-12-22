ARMSX3 core dependency / invariant / remote-play / licence audit
========================================================================
root: ../../..
git:  94a4aee165394ba91ec103b3bb23c8e7f2efe1b3 (tower/polish-20261221) dirty=False
time: 2026-12-22T00:00:18Z

Dependency matrix (34 entries): OFF=6, ON=23, ON_SYSTEM=1, STUB=4
------------------------------------------------------------------------
[ON   ] vulkan             ON         sub=-          ev=android/configure.sh:78
[ON   ] glslang            ON         sub=initialized ev=android/configure.sh:61
[ON   ] spirv-cross        ON         sub=initialized ev=3rdparty/CMakeLists.txt:138
[ON   ] llvm               ON         sub=initialized ev=android/configure.sh:88
[ON   ] asmjit             ON         sub=initialized ev=3rdparty/CMakeLists.txt:280
[ON   ] cubeb              ON         sub=initialized ev=android/configure.sh:68
[ON   ] oboe               ON         sub=initialized ev=3rdparty/CMakeLists.txt:138
[ON   ] soundtouch         ON         sub=initialized ev=3rdparty/CMakeLists.txt:201
[OFF  ] faudio             off        sub=uninitialized ev=android/configure.sh:81
[OFF  ] sdl3               off        sub=uninitialized ev=android/configure.sh:48
[STUB ] openal             off        sub=initialized ev=android/configure.sh:70
[ON   ] hidapi             ON         sub=initialized ev=android/configure.sh:67
[ON   ] libusb             ON         sub=initialized ev=android/configure.sh:54
[ON   ] fusion             ON         sub=initialized ev=3rdparty/CMakeLists.txt:415
[ON   ] miniupnpc          ON         sub=initialized ev=android/configure.sh:64
[ON   ] wolfssl            ON         sub=initialized ev=android/configure.sh:63
[STUB ] curl               off        sub=initialized ev=android/configure.sh:55
[ON   ] protobuf           ON         sub=initialized ev=android/configure.sh:62
[ON   ] pugixml            ON         sub=initialized ev=android/configure.sh:59
[ON   ] yaml-cpp           ON         sub=initialized ev=3rdparty/CMakeLists.txt:145
[ON_SYSTEM] zlib               ON         sub=uninitialized ev=android/configure.sh:58
[ON   ] zstd               ON         sub=initialized ev=android/configure.sh:66
[ON   ] libchdr            ON         sub=initialized ev=3rdparty/CMakeLists.txt:29
[ON   ] libpng             ON         sub=initialized ev=android/configure.sh:60
[STUB ] 7zip               off        sub=-          ev=3rdparty/CMakeLists.txt:59
[ON   ] rtmidi             ON         sub=initialized ev=android/configure.sh:65
[ON   ] librashader        ON         sub=-          ev=android/CMakeLists.txt:142
[ON   ] ffmpeg             ON         sub=-          ev=CMakeLists.txt:133
[ON   ] mimalloc           ON         sub=initialized ev=android/CMakeLists.txt:118
[OFF  ] opencv             off        sub=uninitialized ev=android/configure.sh:56
[OFF  ] discord-rpc        off        sub=uninitialized ev=android/configure.sh:80
[STUB ] feralinteractive   off        sub=uninitialized ev=3rdparty/CMakeLists.txt:418
[OFF  ] zerofg             off        sub=-          ev=android/CMakeLists.txt:193
[OFF  ] remote-play        off        sub=-          ev=android/CMakeLists.txt:298

Invariants (0 errors failed, 0 warnings):
------------------------------------------------------------------------
[PASS] INV-VULKAN: USE_VULKAN=ON effective
     USE_VULKAN effective=ON; missing wiring: none
[PASS] INV-LLVM: WITH_LLVM=ON, BUILD_LLVM=ON, STATIC_LINK_LLVM=ON
     WITH_LLVM=ON BUILD_LLVM=ON STATIC_LINK_LLVM=ON; submodule 3rdparty/llvm/llvm state=initialized; missing wiring: none
[PASS] INV-NET: RPCN/sys_net keeps wolfssl, protobuf, miniupnpc wired
     problems: none
[PASS] INV-AUDIO: Audio cubeb/oboe/SoundTouch still wired
     problems: none
[PASS] INV-PAD: Pad hidapi/libusb/fusion still wired
     problems: none
[PASS] INV-DISCORD: USE_DISCORD_RPC=OFF effective
     USE_DISCORD_RPC effective=OFF (root default OFF, configure override)
[PASS] INV-ZEROFG: ARMSX3_ENABLE_ZEROFG defaults OFF and OFF path does not enter FetchContent
     option default OFF evidence=True; effective=OFF; FetchContent/include lines=5 (guarded=5, unguarded=0)
[PASS] INV-USE-SYSTEM: Every USE_SYSTEM_* option is explicitly pinned in android/configure.sh
     20 USE_SYSTEM_* definitions across option files; pinned=20; missing explicit pin=none (CMake defaults still apply, but the invariant requires explicit -D in configure.sh)
[PASS] INV-README-PINS: README and configure.sh NDK/CMake/API pins agree (face value)
     NDK=29.0.14206865 CMake=3.30.5 ANDROID_API=33; problems: none
[PASS] WARN-README-REFS: Paths referenced by README/CMake (tools/deps/manifests/...) exist
     referenced missing paths: none
[PASS] WARN-CONFIGURE-NETWORK: configure-time Abseil FetchContent is pinned and documented in README
     protobuf CMake declares FetchContent for Abseil (pinned 76bb243...) when USE_SYSTEM_PROTOBUF=OFF; README documents the pin and the -DFETCHCONTENT_SOURCE_DIR_ABSL=<checkout> offline path
[PASS] INV-BACKEND-GATE: Required-backend configure gate covers Vulkan, LLVM, RPCN/sys_net, audio and pad
     gate present=True line=30 targets=15 missing_expected=[] fatal_error_guard=True
[PASS] INV-REMOTE-PLAY-OFF: ARMSX3_ENABLE_REMOTE_PLAY=OFF path has no unguarded remote_play references
     ARMSX3_ENABLE_REMOTE_PLAY=OFF consistent: remote_play.cpp and remote_play_upnp.cpp are only added in the ON branch; ARMSX3_NO_REMOTE_PLAY is defined for rpcs3_emu and armsx3-core; all core references are guarded; app-side UPnP entry points are dlsym()'d and absent (nullptr) when excluded; miniupnpc remains linked for RPCN/NP UPnP.

Required-backend gate (android/CMakeLists.txt:30): targets=15 missing_expected=[] fatal_guard=True

Remote play (cross-scope audit):
------------------------------------------------------------------------
option=ARMSX3_ENABLE_REMOTE_PLAY default=OFF configure=OFF effective=OFF consistent=True
base add_library includes remote_play.cpp=False remote_play_upnp.cpp=False
ON-branch sources: android/CMakeLists.txt:301, android/CMakeLists.txt:302
OFF macro lines: android/CMakeLists.txt:305, android/CMakeLists.txt:306
unguarded references: 0
guarded references: 94
dlsym UPnP entry points: -
verdict: ARMSX3_ENABLE_REMOTE_PLAY=OFF consistent: remote_play.cpp and remote_play_upnp.cpp are only added in the ON branch; ARMSX3_NO_REMOTE_PLAY is defined for rpcs3_emu and armsx3-core; all core references are guarded; app-side UPnP entry points are dlsym()'d and absent (nullptr) when excluded; miniupnpc remains linked for RPCN/NP UPnP.

Licences (39): DECLARED_ONLY_NOT_BUILT=1, JSON_ONLY_CLAIM=3, OBSERVED_ENV_HEADER=1, OBSERVED_FILE=25, OBSERVED_HEADER=1, SYSTEM_PLATFORM=1, UNKNOWN_EXTERNAL_SOURCE=1, UNKNOWN_SUBMODULE_UNINITIALIZED=6
------------------------------------------------------------------------
[SYSTEM_PLATFORM           ] Vulkan (platform library)  Platform library (NDK sysroot libvulkan.so and headers) (src=3rdparty/CMakeLists.txt:256)
[OBSERVED_FILE             ] glslang                    BSD-3-Clause and others (multi-license; LICENSE.txt) (src=3rdparty/glslang/glslang/LICENSE.txt:1)
[OBSERVED_FILE             ] SPIRV-Cross                Apache-2.0 (src=3rdparty/spirv-cross/SPIRV-Cross/LICENSE:2)
[OBSERVED_FILE             ] LLVM                       Apache-2.0 WITH LLVM-exception (src=3rdparty/llvm/llvm/LICENSE.TXT:1)
[OBSERVED_FILE             ] asmjit                     Zlib (src=3rdparty/asmjit/asmjit/LICENSE.md:1)
[OBSERVED_FILE             ] cubeb                      ISC (src=3rdparty/cubeb/cubeb/LICENSE:1)
[OBSERVED_FILE             ] oboe                       Apache-2.0 (src=3rdparty/oboe/oboe/LICENSE:2)
[OBSERVED_FILE             ] SoundTouch                 LGPL-2.1 (src=3rdparty/SoundTouch/soundtouch/COPYING.TXT:1)
[UNKNOWN_SUBMODULE_UNINITIALIZED] FAudio                     UNKNOWN (src=-)
[UNKNOWN_SUBMODULE_UNINITIALIZED] SDL3                       UNKNOWN (src=-)
[OBSERVED_FILE             ] OpenAL                     LGPL-2.0 (Android: headers only, WITHOUT_OPENAL=1, not linked) (src=3rdparty/OpenAL/openal-soft/COPYING:1)
[OBSERVED_FILE             ] hidapi                     BSD-3-Clause (chosen from tri-license: GPLv3 / BSD-3-Clause / original) (src=3rdparty/hidapi/hidapi/LICENSE.txt:1)
[OBSERVED_FILE             ] libusb                     LGPL-2.1 (src=3rdparty/libusb/libusb/COPYING:1)
[OBSERVED_FILE             ] fusion                     MIT (src=3rdparty/fusion/fusion/LICENSE.md:2)
[OBSERVED_FILE             ] miniupnpc                  BSD-3-Clause (src=3rdparty/miniupnp/miniupnp/miniupnpc/LICENSE:1)
[OBSERVED_FILE             ] wolfSSL                    GPL-3.0-or-later default (COPYING + source headers) OR GPL-2.0 election under wolfSSL LICE (src=3rdparty/wolfssl/wolfssl/COPYING:2)
     JSON DISCREPANCY: open_source_licenses.json says GPL-3.0-or-later only; erroneous/incomplete: omits LICENSING GPLv2 election for RPCS3 (ARMSX3 is a declared RPCS3 derivative) and the GPLv3-default / commercial options.
[OBSERVED_FILE             ] curl                       curl (src=3rdparty/curl/curl/COPYING:1)
[OBSERVED_FILE             ] protobuf                   BSD-3-Clause (src=3rdparty/protobuf/protobuf/LICENSE:1)
[OBSERVED_FILE             ] pugixml                    MIT (src=3rdparty/pugixml/LICENSE.md:1)
[OBSERVED_FILE             ] yaml-cpp                   MIT (src=3rdparty/yaml-cpp/yaml-cpp/LICENSE:1)
[OBSERVED_ENV_HEADER       ] zlib (NDK sysroot)         zlib (NDK sysroot libz.a; zlib.h header observed) (src=$ANDROID_HOME/ndk/29.0.14206865/toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/include/zlib.h:4)
[OBSERVED_FILE             ] zstd                       BSD-3-Clause (src=3rdparty/zstd/zstd/LICENSE:1)
[OBSERVED_FILE             ] libchdr                    BSD-3-Clause (src=3rdparty/libchdr/LICENSE.txt:1)
[OBSERVED_FILE             ] libpng                     libpng-2.0 (src=3rdparty/libpng/libpng/LICENSE:1)
[UNKNOWN_SUBMODULE_UNINITIALIZED] 7zip (SDK)                 UNKNOWN (src=-)
[OBSERVED_FILE             ] RtMidi                     MIT (src=3rdparty/rtmidi/rtmidi/LICENSE:2)
[OBSERVED_FILE             ] librashader                MPL-2.0 (external runtime librashader.so) / MIT (included header librashader_ld.h, SPDX) (src=3rdparty/librashader/LICENSE.md:1)
     JSON DISCREPANCY: JSON lists MPL-2.0 only; the included header is MIT (SPDX) and librashader.so is not linked into the core.
[UNKNOWN_EXTERNAL_SOURCE   ] FFmpeg                     UNKNOWN locally (external FFmpeg 8.1.1 source tarball; JSON claims LGPL-2.1-or-later; buil (src=android/ffmpeg.cmake:22)
[OBSERVED_FILE             ] mimalloc                   MIT (src=3rdparty/mimalloc/mimalloc/LICENSE:1)
[UNKNOWN_SUBMODULE_UNINITIALIZED] OpenCV                     UNKNOWN (src=-)
[UNKNOWN_SUBMODULE_UNINITIALIZED] discord-rpc                UNKNOWN (src=-)
[UNKNOWN_SUBMODULE_UNINITIALIZED] feralinteractive (GameMode) UNKNOWN (src=-)
[DECLARED_ONLY_NOT_BUILT   ] ZeroFG                     GPL-2.0-or-later (declared; Apache-2.0 OR GPL-2.0-or-later dual license) (src=android/CMakeLists.txt:193)
     JSON DISCREPANCY: JSON lists ZeroFG/Xenia/{fmt} although not built by default.
[OBSERVED_FILE             ] remote-play (in-repo ARMSX3 code) GPL-2.0-only (in-repo ARMSX3 sources; no separate third-party licence) (src=LICENSE:1)
[JSON_ONLY_CLAIM           ] Abseil                     Apache-2.0 (open_source_licenses.json claim; Abseil fetched at configure time at pinned co (src=3rdparty/protobuf/CMakeLists.txt:33)
[JSON_ONLY_CLAIM           ] utf8_range                 MIT (open_source_licenses.json claim; bundled with protobuf) (src=-)
[JSON_ONLY_CLAIM           ] Speex resampler            BSD-3-Clause (open_source_licenses.json claim; bundled in cubeb subprojects/speex) (src=3rdparty/cubeb/cubeb/subprojects/speex/speex_resampler.h:1)
[OBSERVED_FILE             ] LZMA SDK                   Public domain (LZMA SDK LICENSE file observed) (src=3rdparty/libchdr/deps/lzma-26.02/LICENSE:1)
[OBSERVED_HEADER           ] miniz                      MIT (copyright/licence header in miniz.c observed; JSON lists MIT) (src=3rdparty/libchdr/deps/miniz-3.1.2/miniz.c:4)

Risk table:
------------------------------------------------------------------------
[MEDIUM] RISK-WOLFSSL (DOCUMENTED_BASIS_RESIDUAL_LEGAL_RISK) - wolfSSL
     observed: wolfSSL submodule commit 3c5eead44904df64e6a5a1f4ebdce377d35a849a. LICENSING verbatim (lines 1-6): "The wolfSSL, Inc. software (“wolfSSL Software”) to which this text is appended is made available under the GNU General Public License version 3 (“GPLv3”) with the following exception:  When this wolfSSL Software is combined with the software listed below (“Exception Software”), licensee may elect to license this wolfSSL Software under the GNU General Public License version 2 (“GPLv2”) instead of GPLv3." COPYING is the GPLv3 text (COPYING:1-2); src/ssl.c headers are GPLv3-or-later (src/ssl.c:7-10). LICENSING Exception Software list includes RPCS3 (LICENSING:22): when combined with RPCS3 the licensee may elect GPLv2; commercial license offered (LICENSING:29), not obtained. Old app open_source_licenses.json says GPL-3.0-or-later only, which is erroneous/incomplete.
     issue:    ARMSX3 is a declared RPCS3 derivative work (README: 'Based on RPCS3'), which is the documented basis for the GPLv2 election when combined with RPCS3 under the LICENSING exception. Residual risk (NOT an established conflict): whether the derivative-work scope is covered by the literal 'RPCS3' entry, and final legal review. Shell has moved to THIRD_PARTY_NOTICES.txt, which must include the actual wolfSSL COPYING (GPLv3 text) and LICENSING exception text when the parent fills it in.
[UNKNOWN] RISK-APACHE2-GPLV2 (LEGAL_REVIEW_REQUIRED) - LLVM, SPIRV-Cross, Oboe, Abseil (and app-side Apache-2.0 libs)
     observed: LLVM: Apache-2.0 WITH LLVM-exception; SPIRV-Cross: Apache-2.0; Oboe: Apache-2.0; Abseil (pinned 76bb24329e8bf5f39704eb10d21b9a80befa7c81): Apache-2.0.
     issue:    FSF considers Apache-2.0 incompatible with GPLv2; it is disputed/cleared for GPLv2 via exceptions (LLVM exception) but plain Apache-2.0 (SPIRV-Cross, Oboe, Abseil) would need legal review for combination with GPL-2.0-only.
[MEDIUM] RISK-MPL-LIBRASHADER (LEGAL_REVIEW_REQUIRED) - librashader
     observed: External checkout LICENSE.md is MPL-2.0 (LICENSE-GPL.md also offers GPLv3); the only header compiled into rpcs3_emu is librashader_ld.h, whose own header says SPDX-License-Identifier: MIT. librashader.so is a separate dlopen()ed runtime artifact.
     issue:    If librashader.so ships in the APK, MPL-2.0 source/notice obligations apply to that separate work; nothing MPL-licensed is linked into libarmsx3-core.so. JSON entry says only 'MPL-2.0', not the MIT header.
[MEDIUM] RISK-LGPL-STATIC (COMPLIANCE_OBLIGATIONS) - FFmpeg, libusb, SoundTouch
     observed: FFmpeg: built static from 8.1.1 tarball (JSON claims LGPL-2.1-or-later; no --enable-gpl/--enable-nonfree in android/build-ffmpeg.sh). libusb: LGPL-2.1 (COPYING; JSON says LGPL-2.1-or-later). SoundTouch: LGPL-2.1 (COPYING.TXT).
     issue:    LGPL-2.1 static linking into libarmsx3-core.so triggers relinking/source-provision obligations (LGPL-2.1 section 6): provide corresponding source and a relinking path (e.g. object files or documented static archive + relink). No legal conclusion here.
[INFO] RISK-ZEROFG (NOT_BUILT_DEFAULT) - ZeroFG / {fmt} / Xenia
     observed: ARMSX3_ENABLE_ZEROFG=OFF default + configure override; only no-op adapter compiled. JSON lists ZeroFG (GPL-2.0-or-later; dual Apache-2.0 OR GPL-2.0-or-later), Xenia (BSD-3-Clause) and {fmt} (MIT) even though off by default.
     issue:    No licence obligation from these sources in the default build; enabling FetchContents ZeroFG and {fmt} from GitHub at configure time and adds GPL-2.0-or-later code.
[MEDIUM] RISK-REMOTEPLAY (CONFIG_AND_LICENCE_REVIEW) - remote-play / WebRTC
     observed: ARMSX3_ENABLE_REMOTE_PLAY=OFF default + configure override (new switch); current lead tree excludes remote_play.cpp/upnp.cpp in OFF path, but android/src/armsx3-core.cpp still calls remote_play_on_run() unguarded; app build.gradle still includes libs.streamWebrtc and app JNI still dlsym()s _armsx3_remotePlay* entry points.
     issue:    OFF switch incomplete in android/src/armsx3-core.cpp (build/runtime failure risk); app still bundles WebRTC (BSD-3-Clause + third-party stack) even when core remote play is off. JSON lists WebRTC and its bundled libraries for remote play.
[MEDIUM] RISK-DISCORD-SDK (PROPRIETARY_OPTIONAL) - Discord Social SDK (app-side)
     observed: JSON lists Discord Social SDK as Proprietary; README says not redistributed; build.gradle adds app/libs/discord_partner_sdk.aar only if the file exists. Core USE_DISCORD_RPC=OFF.
     issue:    Proprietary SDK cannot be relicensed under GPL-2.0-only; must remain optional/downloaded by user if used; not part of core build.
[LOW] RISK-ZLIB-JSON (DISCLOSURE_GAP) - zlib (NDK sysroot)
     observed: USE_SYSTEM_ZLIB=ON links NDK sysroot libz.a into the core; open_source_licenses.json has no zlib component (only miniz).
     issue:    zlib-licensed code is compiled into libarmsx3-core.so; its notice should appear in third-party notices.
[MEDIUM] RISK-FFMPEG-SUBMODULE (UNKNOWN_LOCAL_LICENSE) - FFmpeg / 3rdparty/ffmpeg
     observed: 3rdparty/ffmpeg submodule state=uninitialized; Android FFmpeg comes from tarball 8.1.1 with SHA512; gen_open_source_licenses.py expects 3rdparty/ffmpeg/copyright.
     issue:    Cannot reproduce or verify LGPL text from the tree without initialising the submodule or reading the tarball; licence generator fails on missing 3rdparty/ffmpeg/copyright.
[INFO] RISK-7ZIP (UNKNOWN_SUBMODULE_UNINITIALIZED) - 7zip SDK
     observed: 3rdparty/7zip/7zip submodule state=uninitialized; on Android 3rdparty/7zip/CMakeLists only creates an INTERFACE target (no sources compiled).
     issue:    Unknown licence locally; does not affect the Android core build because no 7zip source is compiled on Android.
[MEDIUM] RISK-ABSL-FETCH (SUPPLY_CHAIN_AND_LICENSE) - Abseil (configure-time FetchContent)
     observed: 3rdparty/protobuf/CMakeLists.txt declares FetchContent absl pinned at 76bb24329e8bf5f39704eb10d21b9a80befa7c81 when no target absl::strings exists and USE_SYSTEM_PROTOBUF=OFF; LICENSE JSON lists Abseil Apache-2.0.
     issue:    Configure performs a network fetch from GitHub unless -DFETCHCONTENT_SOURCE_DIR_ABSL is supplied; README documents the pinned commit and the offline override. The commit pin fixes provenance but Apache-2.0/GPLv2 compatibility remains in RISK-APACHE2-GPLV2.

open_source_licenses.json comparison:
------------------------------------------------------------------------
path=android/armsx3-ui/app/src/main/assets/licenses/open_source_licenses.json exists=False components=0 sha256=-
basis: tools/deps/manifests/deps.json
basis files: {'tools/deps/manifests/deps.json': True, 'tools/deps/manifests/LICENSES.md': True, '3rdparty/BUILD': False}
missing from JSON (36): glslang, SPIRV-Cross, LLVM (with libc++), AsmJit, cubeb, Speex resampler, Oboe, SoundTouch, HIDAPI, libusb, Fusion, miniupnpc, wolfSSL, Protocol Buffers, Abseil, utf8_range, pugixml, yaml-cpp, Zstandard, libchdr, LZMA SDK, miniz, libpng, RtMidi, librashader, FFmpeg, mimalloc, sse2neon, unordered_dense, stb, Vulkan Memory Allocator, AMD FidelityFX Super Resolution 1, Snapdragon Game Super Resolution, lsfg-vk, DXVK (DXBC translation), zlib (NDK sysroot)
gen script missing text sources: android/tools/gen_open_source_licenses.py:76 3rdparty/ffmpeg/copyright

Shell branch THIRD_PARTY_NOTICES status:
------------------------------------------------------------------------
root=../../.. head=94a4aee165394ba91ec103b3bb23c8e7f2efe1b3 branch=tower/polish-20261221
files={'open_source_licenses.json': False, 'GPL-2.0.txt': True, 'THIRD_PARTY_NOTICES.txt': True}
GPL-2.0.txt matches repo LICENSE: True
pending markers: none
present core entries: glslang, SPIRV-Cross, LLVM, asmjit, cubeb, oboe, SoundTouch, hidapi, libusb, fusion, miniupnpc, wolfSSL, protobuf, pugixml, yaml-cpp, zlib (NDK sysroot), zstd, libchdr, libpng, RtMidi, librashader, FFmpeg, mimalloc, Abseil, utf8_range, Speex resampler, LZMA SDK, miniz
missing core entries (0): none

Closure: must_keep=24 closed_or_removable=10 uninitialized_submodules=8
  submodule 3rdparty/7zip/7zip: state=uninitialized needed_by_android_core=False keys=[]
  submodule 3rdparty/FAudio: state=uninitialized needed_by_android_core=False keys=['faudio']
  submodule 3rdparty/discord-rpc/discord-rpc: state=uninitialized needed_by_android_core=False keys=['discord-rpc']
  submodule 3rdparty/feralinteractive/feralinteractive: state=uninitialized needed_by_android_core=False keys=['feralinteractive']
  submodule 3rdparty/ffmpeg: state=uninitialized needed_by_android_core=False keys=[]
  submodule 3rdparty/libsdl-org/SDL: state=uninitialized needed_by_android_core=False keys=['sdl3']
  submodule 3rdparty/opencv/opencv: state=uninitialized needed_by_android_core=False keys=['opencv']
  submodule 3rdparty/zlib/zlib: state=uninitialized needed_by_android_core=False keys=['zlib']

UNKNOWN (17):
  - [license] FAudio: UNKNOWN_SUBMODULE_UNINITIALIZED
  - [license] SDL3: UNKNOWN_SUBMODULE_UNINITIALIZED
  - [license] 7zip (SDK): UNKNOWN_SUBMODULE_UNINITIALIZED
  - [license] FFmpeg: UNKNOWN_EXTERNAL_SOURCE
  - [license] OpenCV: UNKNOWN_SUBMODULE_UNINITIALIZED
  - [license] discord-rpc: UNKNOWN_SUBMODULE_UNINITIALIZED
  - [license] feralinteractive (GameMode): UNKNOWN_SUBMODULE_UNINITIALIZED
  - [license] ZeroFG: DECLARED_ONLY_NOT_BUILT
  - [license] Abseil: JSON_ONLY_CLAIM
  - [license] utf8_range: JSON_ONLY_CLAIM
  - [license] Speex resampler: JSON_ONLY_CLAIM
  - [submodule] FAudio: uninitialized
  - [submodule] SDL3: uninitialized
  - [submodule] zlib: uninitialized
  - [submodule] OpenCV: uninitialized
  - [submodule] discord-rpc: uninitialized
  - [submodule] feralinteractive (GameMode): uninitialized

BLOCKED (1):
  - [so_artifact] libarmsx3-core.so not built in tree; so_audit.sh will report BLOCKED

All error-severity invariants pass.
