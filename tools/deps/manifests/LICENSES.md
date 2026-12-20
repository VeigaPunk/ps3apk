# ARMSX3 Android arm64 core — dependency licences and compatibility notes

> This is an engineering inventory of observed licence files and declarations,
> **not legal advice**. Compatibility questions are marked UNKNOWN / legal-review
> where a definitive answer requires counsel. Licence texts must be verified on
> an initialized dependency tree before release (commands are given below).

## 1. Baseline and verification status

- **ARMSX3 / RPCS3 is GPL-2.0-only**: `LICENSE`, base `README.md:73-79`
  (`GPL-2.0-only, the same as RPCS3. See LICENSE.` at `:76`), lead
  `README.md:108-114` (`:111` / `:114`); app metadata
  `android/tools/gen_open_source_licenses.py:125` declares `ARMSX3`
  `GPL-2.0-only`.
- **Verification method**: in worktree `core-w1` (commit `5500d41`) all 32
  submodule gitlinks are uninitialized. The 24 core-required submodule licence
  files were read from the lead worktree
  (`/home/vgpnk/Projects/ps3apk/.tower/worktrees/core`), where each submodule
  checkout was checked to be at the exact pinned commit
  (`git -C 3rdparty/<path> rev-parse HEAD` equals the manifest pin, 2026-12-20).
  The 8 `not-needed-on-android` submodules are uninitialized everywhere
  observed, so their licences are marked **UNKNOWN** with the verification
  command.
- Re-verify any individual licence in a fresh worktree with:

```sh
git submodule update --init -- <path>
head -n 40 <path>/<LICENSE file>    # exact paths listed per component below
```

Upstream app licence metadata (`android/tools/gen_open_source_licenses.py`,
output `android/armsx3-ui/app/src/main/assets/licenses/open_source_licenses.json`)
was used as corroborating evidence at base `5500d41`/lead. On the shell branch
(`tower/ps3apk/shell`, commits `6040ff8`/`577b336`) `open_source_licenses.json`
was removed and replaced with
`android/armsx3-ui/app/src/main/assets/licenses/GPL-2.0.txt` and
`THIRD_PARTY_NOTICES.txt` (pending parent integration of the w2 audit).

## 2. Core dependency licence summary (24 required submodules)

Linkage described here is for `libarmsx3-core.so` on arm64 Android with the
lead `android/configure.sh` pins. Every item below was verified at the pinned
commit in the lead checkout unless marked UNKNOWN.

| Dependency (path) | Pinned commit | Licence | Usage on Android | Obligations / compatibility notes |
|---|---|---|---|---|
| `3rdparty/llvm/llvm` | `5b10d2d74929eae78912771222c9855af97496f4` | **Apache-2.0 WITH LLVM-exception** (`llvm/LICENSE.TXT`: "The LLVM Project is under the Apache License v2.0 with LLVM Exceptions") | static in-tree LLVM 23.x (release/23.x), AArch64, linked into `rpcs3_emu` | Apache NOTICE/licence text; **GPLv2 compatibility of Apache-2.0 disputed — legal review UNKNOWN** (LLVM exception exists; no guarantee) |
| `3rdparty/asmjit/asmjit` | `416f7356967c1f66784dc1580fe157f9406d8bff` | **Zlib** (`LICENSE.md`) | static compiled library, linked | keep copyright/licence notice; altered-source clause if modified |
| `3rdparty/GPUOpen/VulkanMemoryAllocator` | `0f1a757da579831283413295cc7f3b47eb521c77` | **MIT** (`LICENSE.txt`, AMD) | headers only (`vk_mem_alloc.h`), no compilation of library code | MIT copyright + permission notice |
| `3rdparty/OpenAL/openal-soft` | `b2c48f7718ef3fcf67921a8b6534c4914e328970` | **Unlicense/public domain** for `include/AL/alc.h` (header text: "This is free and unencumbered software released into the public domain"); library `COPYING` is **LGPL-2.0** (GNU Library GPL v2) | **headers only** (`alc.h` included by `cellMic.h`; `WITHOUT_OPENAL=1`, nothing linked) | no LGPL library objects linked on Android; the Unlicense header imposes no notice condition (still credited) |
| `3rdparty/SoundTouch/soundtouch` | `a0fba77b6f9cfbdb71f8bbec58b6ac4e5e3b1097` | **LGPL-2.1-or-later** (`COPYING.TXT` LGPL 2.1; `include/SoundTouch.h:51-52` "version 2.1 of the License, or (at your option) any later version") | static compiled library `soundtouch`, linked into `rpcs3_emu` | LGPL obligations for static linking (source, notices, relinking); app JSON says LGPL-2.1 (source grants or-later) |
| `3rdparty/cubeb/cubeb` | `484857522c73318c06f18ba0a3e17525fa98c608` | **ISC** (`LICENSE`) + bundled Speex resampler **BSD-3-Clause** (app JSON, `subprojects/speex/speex_resampler.h`) | static compiled library, linked | include ISC copyright/permission notice; BSD-3-Clause notice for Speex |
| `3rdparty/curl/curl` | `3163ec065643ba20709f190111f42c3e1fe95273` | **curl licence** (`COPYING`, MIT-like) | static compiled library (wolfSSL TLS), linked as `3rdparty::libcurl` | keep copyright/permission notice; do not imply curl project endorsement |
| `3rdparty/fusion/fusion` | `015d68494274b479b5996bff2530ecbcfdc266f2` | **MIT** (`LICENSE.md`, x-io Technologies) | static compiled library, linked by `armsx3-core` | MIT notice |
| `3rdparty/glslang/glslang` | `f0bd0257c308b9a26562c1a30c4748a0219cc951` | **BSD-3-Clause and others** (`LICENSE.txt`: 3-Clause BSD, 2-Clause BSD, MIT, Apache-2.0 and other terms) | static compiled library, linked into `rpcs3_emu` | reproduce all applicable notices from `LICENSE.txt`; Apache-2.0 portions: see §4.4 |
| `3rdparty/hidapi/hidapi` | `d6b2a974608dec3b76fb1e36c189f22b9cf3650c` | **BSD-3-Clause** (tri-licensed upstream; ARMSX3 uses `LICENSE-bsd.txt`) | static compiled library (`hidapi::libusb`), linked by `armsx3-core` | BSD-3-Clause notice (binary distribution disclaimer) |
| `3rdparty/libchdr` | `607694ca0812edfc9cc2030c64634fc2393668de` | **BSD-3-Clause** (`LICENSE.txt`, Romain Tisserand) + bundled **LZMA SDK public domain** (`deps/lzma-26.02`, including arm64 `LzmaDecOpt.S`) + **miniz MIT** declared by app JSON (`deps/miniz-3.1.2/miniz.c`) | sources compiled directly into `3rdparty_chdr`, linked | BSD-3-Clause notice; LZMA public domain; verify miniz use after init (`CHDR_SYSTEM_ZLIB`/`CHDR_SYSTEM_ZSTD` are set in `3rdparty/CMakeLists.txt:47`) |
| `3rdparty/libpng/libpng` | `cd952f49f95bb27154ae77dbb103032d95f6e580` | **libpng-2.0** (`LICENSE`: PNG Reference Library License version 2) | static `png_static`, linked | libpng notice; attribution/disclaimer |
| `3rdparty/libusb/libusb` | `87a55632db62c9bdc58cd31d3ccfa673f1bb017f` | **LGPL-2.1-or-later** (`COPYING` LGPL 2.1; `libusb/libusb.h:11-13` "version 2.1 ... or any later version") | static compiled library, linked by `rpcs3_emu` and `armsx3-core` | LGPL static-link obligations (source, notices, relinking) |
| `3rdparty/mimalloc/mimalloc` | `20b6189728baa066d555ab39982275c861b27994` | **MIT** (`LICENSE`, Microsoft/Daan Leijen) | `src/static.c` compiled into `armsx3-core` | MIT notice |
| `3rdparty/miniupnp/miniupnp` | `d66872e34d9ff83a07f8b71371b13419b2089953` | **BSD-3-Clause** (`miniupnpc/LICENSE`, Thomas Bernard) | static `libminiupnpc-static`, linked into `rpcs3_emu` | BSD-3-Clause notice |
| `3rdparty/oboe/oboe` | `0da326e4ef878eac0c032e11ea84ca0a6811aafd` | **Apache-2.0** (`LICENSE`) | static compiled library (Android audio backend), linked | Apache NOTICE/licence; **Apache-2.0/GPLv2 compatibility disputed — legal review UNKNOWN** |
| `3rdparty/protobuf/protobuf` | `edaa823d8b36a8656d7b2b9241b7d0bfe50af878` | **BSD-3-Clause** (`LICENSE`, Google) + **utf8_range MIT** (`third_party/utf8_range/LICENSE`) + **Abseil Apache-2.0** (fetched separately) | static `libprotobuf`, linked | BSD/MIT notices; Abseil see §4.4 |
| `3rdparty/pugixml` | `c8033ce9d039e7f9d134877c363397b3cfe20816` | **MIT** (`LICENSE.md`, Arseny Kapoulkine) | compiled library, linked | MIT notice |
| `3rdparty/rtmidi/rtmidi` | `1e5b49925aa60065db52de44c366d446a902547b` | **MIT** (`LICENSE`, Gary P. Scavone) | static compiled library, linked | MIT notice |
| `3rdparty/spirv-cross/SPIRV-Cross` | `a0fba56c34a6700f1724bf9b751da5b488a3775c` | **Apache-2.0** (`LICENSE`) | static `spirv-cross-core`/`spirv-cross-glsl` + `spirv_to_essl.cpp` wrapper, linked | Apache NOTICE/licence; **Apache-2.0/GPLv2 compatibility disputed — legal review UNKNOWN** |
| `3rdparty/stblib/stb` | `013ac3beddff3dbffafd5177e7972067cd2b5083` | **MIT or Unlicense** (`LICENSE`, dual choice) | headers only (`stb_*`), linked as interface | choose one licence; MIT notice if MIT elected |
| `3rdparty/wolfssl/wolfssl` | `3c5eead44904df64e6a5a1f4ebdce377d35a849a` | **GPLv3 with LICENSING exception** allowing GPLv2 election when combined with Exception Software (list includes `RPCS3`; see §4.1) | static compiled library (TLS/crypto for libcurl and RPCN/NP), linked | see §4.1 — documented GPLv2 election basis (ARMSX3 declares RPCS3-derived); residual legal-review risk; no commercial licence obtained |
| `3rdparty/yaml-cpp/yaml-cpp` | `51a5d623e3fde1f58829a56ba910f1cb33596222` | **MIT** (`LICENSE`, Jesse Beder) | static compiled library, linked; headers included by `armsx3-core` | MIT notice |
| `3rdparty/zstd/zstd` | `f8745da6ff1ad1e7bab384bd1f9d742439278e99` | **BSD-3-Clause** (`LICENSE`, Meta Platforms) | static `libzstd_static`, linked by `rpcs3_emu` and `3rdparty_chdr` | BSD-3-Clause notice |

## 3. Non-submodule core dependencies

### 3.1 librashader (`3rdparty/librashader`, pin `87e8a97b50516d997defeaa168173dcd185d4022`)

- **Header compiled into the core**: `include/librashader_ld.h` carries
  `SPDX-License-Identifier: MIT` (`librashader_ld.h:3`, verified in the lead
  checkout at the pin). It is a header-only loader that `dlopen()`s
  `librashader.so` at runtime; the core does not link librashader
  (`android/CMakeLists.txt:101-108` base; `rpcs3/Emu/RSX/VK/upscalers/librashader_pass.h:15-24,38`).
- **Runtime `.so`**: `librashader.so` is a separate arm64-v8a release artifact
  staged in `android/armsx3-ui/app/src/main/jniLibs/arm64-v8a/` and is
  **MPL-2.0** (`jniLibs/arm64-v8a/README.md:8`; `librashader_pass.h:15-21`).
  librashader-capi is offered as `MPL-2.0 OR GPL-3.0-only`; ARMSX3 uses the
  MPL-2.0 option because GPL-3.0-only is incompatible with GPL-2.0-only.
- **Obligations**: MPL-2.0 is file-level copyleft — keep the unmodified `.so`
  available under MPL-2.0 with its licence text and source link; do not
  relicense MPL files as GPL-2.0-only; MIT notice for `librashader_ld.h`.
- **Crates**: the app's licence generator embeds
  `android/tools/licenses/librashader-crates.json` as child licences of
  `librashader` (`gen_open_source_licenses.py:106-122` `crate_children()`;
  `:192-196` `librashader` entry with `children=crate_children()`); the shell
  branch replaces the JSON with `THIRD_PARTY_NOTICES.txt` (must preserve crate
  notices there).

### 3.2 FFmpeg 8.1.1 (external tarball built at configure time)

- Source: `https://github.com/ffmpeg/ffmpeg/archive/n8.1.1.tar.gz`, SHA512
  `e858e92e5eb08d562302cde371af55917df6e1fe53994e18462a3c929a40ede1828c2bd53c2a7d65a2cfd791782ead3cd94efb2def904f49cb5dd8ab5cd4256f`
  (`android/build-ffmpeg.sh:20-22`).
- Licence: **LGPL-2.1-or-later** (app metadata
  `gen_open_source_licenses.py:132-133`; the build script passes no
  `--enable-gpl`, `--enable-version3` or `--enable-nonfree` — verified in the
  lead `BUILDINFO` `FFMPEG_CONFIGURATION`).
- Usage: static libraries `libavcodec.a`, `libavformat.a`, `libavutil.a`,
  `libswscale.a`, `libswresample.a` linked into `libarmsx3-core.so`
  (`android/ffmpeg.cmake:57-70`).
- **Static-linking obligations (LGPL-2.1 §4–§6)**: ship the licence text and
  copyright notice, provide corresponding source (including any patches) and a
  way for recipients to relink a modified FFmpeg against the core (object files
  or a separate shared library are typical approaches). Static linking into the
  GPL-2.0-only core is generally compatible, but the exact distribution
  mechanism (APK/AAB relinking offer, source offer) must be reviewed.
- **UNKNOWN until tarball inspection**: the exact FFmpeg `COPYING`/`LICENSE.md`
  text was not extracted in this worktree (the lead build directory keeps
  `BUILDINFO` + `lib/` only). Verify from the downloaded tarball
  (`ffmpeg-n8.1.1/COPYING.md` / `LICENSE.md`).

### 3.3 Abseil (`20250512.1`, commit `76bb24329e8bf5f39704eb10d21b9a80befa7c81`)

- Fetched by protobuf's configure via FetchContent (lead pin in
  `3rdparty/protobuf/CMakeLists.txt:26-38`); **Apache-2.0**
  (`build-android/_deps/absl-src/LICENSE`, observed in the lead build dir).
- Compiled into `libprotobuf` (static), which is linked into `rpcs3_emu`.
- Obligations: Apache-2.0 licence/NOTICE text. **Apache-2.0/GPLv2 compatibility
  disputed — legal review UNKNOWN** (see §4.4).

### 3.4 ZeroFG / fmt (optional, OFF by default)

- ZeroFG `1.3.0` commit `2d15f6e935aae056fabb57a8fde196475fb92a77`: dual
  **Apache-2.0 OR GPL-2.0-or-later**; `android/CMakeLists.txt` comments and app
  metadata declare it taken under **GPL-2.0-or-later**. Parts of ZeroFG's
  presenter come from Xenia (**BSD-3-Clause**).
- `{fmt}` `11.1.4` commit `123913715afeb8a437e6388b4473fcc4753e1c9a`:
  **MIT** (`android/tools/licenses/fmt-LICENSE.txt`,
  `gen_open_source_licenses.py:180`).
- ZeroFG is **OFF by default** in the lead tree (`ARMSX3_ENABLE_ZEROFG=OFF`) and
  is not fetched at configure; no ZeroFG code is in the default core build.

### 3.5 Non-core app-side components (context; not linked into the core)

| Component | Licence | Where / evidence |
|---|---|---|
| libadrenotools (`8fae8ce254dfc1344527e05301e43f37dea2df80`) | **BSD-2-Clause** | `android/tools/licenses/libadrenotools-LICENSE.txt`; app JNI glue `android/armsx3-ui/app/src/main/cpp/CMakeLists.txt:12-23`; pin `.github/workflows/armsx3.yml:98-105` |
| librashader.so (prebuilt arm64 release) | **MPL-2.0** | `android/armsx3-ui/app/src/main/jniLibs/arm64-v8a/README.md:8`; separate `.so`, not linked |
| `libc++_shared.so` (NDK 29 sysroot) | **Apache-2.0 WITH LLVM-exception** (libc++) | required at runtime by `librashader.so` (`jniLibs/.../README.md:9`); also app metadata lists "LLVM (with libc++)" |
| ANGLE prebuilts (`libEGL_angle.so`, `libGLESv2_angle.so`) | **BSD-3-Clause** | `android/tools/licenses/angle-LICENSE.txt`; tracked in git under `jniLibs/arm64-v8a/README.md` |
| Discord Social SDK (`libdiscord_partner_sdk.so`) | **Proprietary** (Discord Developer Terms); not redistributed | README Discord section; `gen_open_source_licenses.py` declaration; optional |
| WebRTC / stream-webrtc-android / BoringSSL / libvpx / libaom / dav1d / libsrtp / usrsctp / libyuv / Opus / libevent | BSD-3-Clause / Apache-2.0 / others as listed in `android/tools/licenses/*` and `gen_open_source_licenses.py` | app-side remote-play transport (Gradle dependency `io.getstream:stream-webrtc-android:1.3.10`), not core |
| `rpcs3/Emu/CPU/sse2neon.h` | MIT | vendored header (`gen_open_source_licenses.py` reads its notice) |
| `3rdparty/dxbc` (vendored in-repo, not a submodule) | Zlib | `3rdparty/dxbc/LICENSE.md` |

## 4. Special compatibility notes

### 4.1 wolfSSL — documented GPLv2 election basis + residual risk

Pinned commit `3c5eead44904df64e6a5a1f4ebdce377d35a849a`, path
`3rdparty/wolfssl/wolfssl`:

- `COPYING` is the **GNU GPL version 3** text (`COPYING:1-3`).
- Source headers, e.g. `src/ssl.c:8-10`, say: *"GNU General Public License as
  published by the Free Software Foundation; either version 3 of the License,
  or (at your option) any later version."*
- `3rdparty/wolfssl/wolfssl/LICENSING` (verbatim):

```text
The wolfSSL, Inc. software (“wolfSSL Software”) to which this text is appended
is made available under the GNU General Public License version 3 (“GPLv3”) with
the following exception:  When this wolfSSL Software is combined with the
software listed below (“Exception Software”), licensee may elect to license
this wolfSSL Software under the GNU General Public License version 2 (“GPLv2”)
instead of GPLv3.

Exception Software:

MariaDB Server

MariaDB Client Libraries

OpenVPN-NL

Fetchmail

OpenVPN

SWUpdate

RPCS3

VDE - Virtual Distributed Ethernet

U-Boot (from Cisco Systems, Inc. only)


For our users who cannot use wolfSSL under GPLv3, a commercial license to
wolfSSL and wolfCrypt is available.
```

- **Documented basis for the GPLv2 election**: `RPCS3` is named in the Exception
  Software list (`LICENSING:22`), and ARMSX3 declares itself a derivative of
  RPCS3 (`README.md:79` base / `README.md:114` lead: "Based on RPCS3,
  https://github.com/RPCS3/rpcs3"; licence statement `README.md:73-79` base /
  `:108-114` lead). Under that election, wolfSSL is used under GPLv2 alongside
  the GPL-2.0-only core.
- **Explicit residual risk (legal review, not an established conflict)**: the
  scope of the RPCS3-derived-work claim and whether the exception covers ARMSX3
  in every distribution jurisdiction should be confirmed by counsel before
  release. **No commercial wolfSSL licence has been obtained.**
- **Old app metadata was wrong/incomplete**: `gen_open_source_licenses.py:159-160`
  declared wolfSSL `GPL-3.0-or-later` (and embedded only `COPYING`, not
  `LICENSING`), which omits the exception and is incompatible with GPL-2.0-only
  on its face. The shell branch removed `open_source_licenses.json`; the parent
  will include the wolfSSL text and the `LICENSING` exception in the final
  `THIRD_PARTY_NOTICES.txt`/NOTICE.
- **Verify in a fresh worktree**:

```sh
git submodule update --init -- 3rdparty/wolfssl/wolfssl
sed -n '1,35p' 3rdparty/wolfssl/wolfssl/LICENSING
sed -n '1,10p' 3rdparty/wolfssl/wolfssl/src/ssl.c
head -5 3rdparty/wolfssl/wolfssl/COPYING
```

### 4.2 librashader

See §3.1. Core only compiles the MIT `librashader_ld.h` loader. The MPL-2.0
`librashader.so` is a separate prebuilt `.so`; keep it unmodified and its MPL
source/text available. Do not link MPL code into the core.

### 4.3 FFmpeg

See §3.2. LGPL-2.1-or-later static libs are linked into the core. The build
script does not enable GPL (`--enable-gpl` absent), version 3
(`--enable-version3` absent) or nonfree code; verified against the observed
lead `BUILDINFO`. Exact `COPYING` text must be pulled from the official tarball
for the NOTICE and source offer.

### 4.4 Apache-2.0 components vs GPL-2.0-only (legal review UNKNOWN)

Linked Apache-2.0 components: **LLVM** (`Apache-2.0 WITH LLVM-exception`),
**SPIRV-Cross** (`Apache-2.0`), **Oboe** (`Apache-2.0`), **Abseil**
(`Apache-2.0`, inside protobuf), plus Apache-2.0 portions of **glslang** and
the app-side prebuilt `libc++_shared.so`.

- The FSF considers Apache-2.0 incompatible with GPLv2 (patent-termination and
  additional-condition differences). Many projects rely on the LLVM exception,
  and some courts/commentators differ, but **ARMSX3 must not assume
  compatibility**: mark as legal review UNKNOWN.
- Apache-2.0 requires retaining copyright, licence and NOTICE files (if any) and
  stating modifications.

### 4.5 LGPL components and static linking

- **libusb** (LGPL-2.1-or-later), **SoundTouch** (LGPL-2.1-or-later) and
  **FFmpeg** (LGPL-2.1-or-later) are linked statically into
  `libarmsx3-core.so`.
- **OpenAL Soft** library is LGPL-2.0 but **not linked on Android**; only the
  Unlicense `include/AL` headers are used.
- LGPL-2.1 §4/§6 requires allowing users to modify the LGPL library and relink
  it (object files, static archive in a relinkable form, or separate shared
  library), plus licence/notice/change documentation and source availability.
  The current single-SO distribution needs a documented compliance approach.

### 4.6 Permissive components

MIT (VMA, fusion, mimalloc, pugixml, rtmidi, yaml-cpp, fmt, stb option),
ISC (cubeb), BSD-2/3-Clause (hidapi, libchdr, miniupnpc, zstd, Speex resampler,
glslang portions, Xenia), Zlib (asmjit, dxbc), libpng-2.0, curl licence,
Unlicense (OpenAL headers, stb option), public domain (LZMA SDK), MIT
(utf8_range, miniz). These require reproducing copyright/licence notices in the
distributed APK/AAB and corresponding source package; BSD-3-Clause additionally
prohibits using contributor names to endorse the product.

## 5. `not-needed-on-android` submodules (UNKNOWN licenses)

These 8 submodules are never configured or compiled for the arm64 core (see
`deps.json` for file:line evidence), and they are uninitialized in every
observed worktree. `.github/workflows/armsx3.yml:49` (`submodules: recursive`)
still fetches them in CI, but they must not contribute code to the core binary.

| Path | Commit | Status / expected | Verify command |
|---|---|---|---|
| `3rdparty/7zip/7zip` | `f9d78aff31a5f2521ae7ddbdc97c4a8855808959` | **UNKNOWN** (expected LGPL-2.1-or-later + unRAR restriction; desktop Qt only) | `git submodule update --init -- 3rdparty/7zip/7zip && sed -n '1,40p' 3rdparty/7zip/7zip/DOC/License.txt` |
| `3rdparty/FAudio` | `c54eb8f1223fe3b89e46ce929dbc3fd1a0601029` | **UNKNOWN** (expected Zlib; `USE_FAUDIO=OFF`) | `... 3rdparty/FAudio && sed -n '1,40p' 3rdparty/FAudio/LICENSE*` |
| `3rdparty/discord-rpc/discord-rpc` | `3dc2c326cb4dc5815c6069970c13154898f58d48` | **UNKNOWN** (expected MIT; `USE_DISCORD_RPC=OFF`) | `... 3rdparty/discord-rpc/discord-rpc && sed -n '1,40p' 3rdparty/discord-rpc/discord-rpc/LICENSE` |
| `3rdparty/feralinteractive/feralinteractive` | `c54d6d4243b0dd0afcb49f2c9836d432da171a2b` | **UNKNOWN** (expected BSD-2-Clause; Linux only) | `... 3rdparty/feralinteractive/feralinteractive && sed -n '1,40p' 3rdparty/feralinteractive/feralinteractive/COPYING` |
| `3rdparty/ffmpeg` | `649d9d9353184a17ae78d9df4a6fbbe7456f0428` | **UNKNOWN** (RPCS3 ffmpeg-core packaging; not used on Android — external FFmpeg 8.1.1 used instead) | `... 3rdparty/ffmpeg && sed -n '1,60p' 3rdparty/ffmpeg/copyright` |
| `3rdparty/libsdl-org/SDL` | `f87239e71e42da91ca317a12eefb82cfbf3393eb` | **UNKNOWN** (expected Zlib; `USE_SDL=OFF`) | `... 3rdparty/libsdl-org/SDL && sed -n '1,40p' 3rdparty/libsdl-org/SDL/LICENSE.txt` |
| `3rdparty/opencv/opencv` | `6900a1265b8e1b0a19d7955b5bd6599a4a8b8576` | **UNKNOWN** (Megamouse/opencv_minimal fork; expected Apache-2.0; `USE_SYSTEM_OPENCV=OFF` and no add_subdirectory) | `... 3rdparty/opencv/opencv && sed -n '1,40p' 3rdparty/opencv/opencv/LICENSE.txt` |
| `3rdparty/zlib/zlib` | `da607da739fa6047df13e66a2af6b8bec7c2a498` | **UNKNOWN** for the submodule; Android uses the NDK sysroot zlib (`USE_SYSTEM_ZLIB=ON`) whose `zlib.h:1-4` is Copyright (C) 1995-2023 Jean-loup Gailly and Mark Adler under the zlib licence | `... 3rdparty/zlib/zlib && sed -n '1,40p' 3rdparty/zlib/zlib/LICENSE` |

All eight are uninitialized in `core-w1` and `core`; `verify-pins.sh` reports
them as `[SKIP] ... classification=not-needed-on-android`, and
`fetch-required.sh` skips them.

## 6. Distribution obligations checklist (to complete before release)

1. **Corresponding source**: publish the exact ARMSX3 commit + the pins in
   `deps.json` (24 core submodules, librashader header pin, Abseil commit,
   FFmpeg 8.1.1 tarball SHA512, and any zeroFG enablement if turned on), plus
   changes to GPL/LGPL files (GPLv2 §2(a) notices/dates).
2. **Notices in the APK/AAB**: ship GPL-2.0, LGPL-2.1/2.1+, Apache-2.0 (+NOTICE),
   MPL-2.0 (librashader.so), BSD/MIT/ISC/Zlib/curl/libpng/Unlicense texts and
   copyright lines for every component actually linked. Shell branch assets
   `GPL-2.0.txt` + `THIRD_PARTY_NOTICES.txt` are the target; the parent w2 audit
   must merge the wolfSSL `LICENSING` exception and all core dependency notices.
3. **LGPL relinking**: document how recipients can replace/re-link FFmpeg,
   libusb and SoundTouch (or ship relinkable objects/shared libs).
4. **MPL-2.0**: keep `librashader.so` as a separate unmodified file with its
   source available; retain its crate notices (`librashader-crates.json`).
5. **Legal review**: confirm the Apache-2.0/GPLv2 position (LLVM, SPIRV-Cross,
   Oboe, Abseil), the wolfSSL GPLv2 election scope (RPCS3-derived claim), and
   the LGPL static-linking mechanism. These remain explicit UNKNOWN / residual
   risks, **not** guaranteed-compatible statements.
