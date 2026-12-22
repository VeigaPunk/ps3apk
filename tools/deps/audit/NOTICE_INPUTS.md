# Shell `THIRD_PARTY_NOTICES.txt` 父级集成输入（core 依赖审计核实项）

- 来源：`tools/deps/audit/audit-lead.json`（lead 树 commit `2a28d1f598f3d9e7adbd99cbe3d09287d26132d2`，`tower/ps3apk/core`）的 `notice_inputs` / `licenses` / `shell_notices`。
- Shell 分支现状（审计时 `tower/ps3apk/shell` HEAD `0a582a47b3d937d2a6ec20b07aa213b929f9fa48`）：
  - `android/armsx3-ui/app/src/main/assets/licenses/open_source_licenses.json` 已删除；
  - `GPL-2.0.txt` 存在，SHA-256 = 仓库 `LICENSE` SHA-256 = `39db8f9acf036595a2566ea3fe560bc7bd65d8749f088e0f4a4ef2f8a6cb4b34`（一致）；
  - `THIRD_PARTY_NOTICES.txt` 存在但第 17-18 行仍为占位：
    ```text
    [PENDING PARENT INTEGRATION — verified third-party entries from Core's dependency
     audit, including the actual bundled wolfSSL license text.]
    ```
  - 已列入 core 条目：0；待补：下面 29 项（24 个 core 第三方 + 5 个子依赖）。

重要：未初始化子模块（FAudio、SDL3、OpenCV、discord-rpc、feralinteractive、7zip）**不得写入未经核实的许可证声明**；这些组件在 Android 默认配置不构建。FFmpeg 许可证文本尚未在树内核实（见第 4 节）。

## 1. 必须写入 NOTICE 的 29 项（逐项来源与文本路径）

| # | component | license（审计结论） | 证据/文本来源 |
|---|---|---|---|
| 1 | glslang | BSD-3-Clause and others（多许可证） | `3rdparty/glslang/glslang/LICENSE.txt`（另见 `license-checker.cfg`） |
| 2 | SPIRV-Cross | Apache-2.0 | `3rdparty/spirv-cross/SPIRV-Cross/LICENSE` |
| 3 | LLVM (with libc++) | Apache-2.0 WITH LLVM-exception | `3rdparty/llvm/llvm/LICENSE.TXT`（或 `3rdparty/llvm/llvm/llvm/LICENSE.TXT`，两者均存在） |
| 4 | asmjit | Zlib | `3rdparty/asmjit/asmjit/LICENSE.md` |
| 5 | cubeb | ISC | `3rdparty/cubeb/cubeb/LICENSE` |
| 6 | Oboe | Apache-2.0 | `3rdparty/oboe/oboe/LICENSE` |
| 7 | SoundTouch | LGPL-2.1（静态链接义务） | `3rdparty/SoundTouch/soundtouch/COPYING.TXT` |
| 8 | HIDAPI | BSD-3-Clause（三选一：GPLv3 / BSD-3-Clause / original；本仓库选 BSD-3-Clause） | `3rdparty/hidapi/hidapi/LICENSE.txt` + `LICENSE-bsd.txt` |
| 9 | libusb | LGPL-2.1（COPYING；JSON 写 LGPL-2.1-or-later；静态链接义务） | `3rdparty/libusb/libusb/COPYING` |
| 10 | Fusion | MIT | `3rdparty/fusion/fusion/LICENSE.md` |
| 11 | miniupnpc | BSD-3-Clause | `3rdparty/miniupnp/miniupnp/miniupnpc/LICENSE` |
| 12 | **wolfSSL** | **见第 2 节（GPLv3 默认 + RPCS3 GPLv2 选择权例外 + 商业许可未取得）** | `3rdparty/wolfssl/wolfssl/COPYING` + `LICENSING` + `src/ssl.c` 头 |
| 13 | curl（已移除：Android 不再链接 libcurl，APK 无需该声明） | curl license | `3rdparty/curl/curl/COPYING` |
| 14 | Protocol Buffers | BSD-3-Clause | `3rdparty/protobuf/protobuf/LICENSE` |
| 15 | pugixml | MIT | `3rdparty/pugixml/LICENSE.md` |
| 16 | yaml-cpp | MIT | `3rdparty/yaml-cpp/yaml-cpp/LICENSE` |
| 17 | zlib (NDK sysroot) | zlib（NDK sysroot `libz.a`；仓库内无许可证文件，`zlib.h` 版权头已观察） | NDK `.../sysroot/usr/include/zlib.h:4`；`open_source_licenses.json` 当前**缺失**该组件，必须补 |
| 18 | Zstandard | BSD-3-Clause | `3rdparty/zstd/zstd/LICENSE` |
| 19 | libchdr | BSD-3-Clause | `3rdparty/libchdr/LICENSE.txt` |
| 20 | libpng | libpng-2.0 | `3rdparty/libpng/libpng/LICENSE` |
| 21 | RtMidi | MIT | `3rdparty/rtmidi/rtmidi/LICENSE` |
| 22 | librashader | MPL-2.0（外部 `librashader.so` 运行时）/ MIT（`librashader_ld.h`，SPDX） | `3rdparty/librashader/LICENSE.md`（MPL-2.0）、`LICENSE-GPL.md`（GPLv3 备选）、`include/librashader_ld.h:3`（`SPDX-License-Identifier: MIT`） |
| 23 | FFmpeg | JSON 声称 LGPL-2.1-or-later；本地文本 UNKNOWN，需取自 8.1.1 tarball（见第 4 节） | `android/ffmpeg.cmake:22`、`android/build-ffmpeg.sh:20-21`（SHA512）；`3rdparty/ffmpeg/copyright` 当前缺失 |
| 24 | mimalloc | MIT | `3rdparty/mimalloc/mimalloc/LICENSE` |
| 25 | Abseil（protobuf 子依赖） | Apache-2.0（JSON 声称；configure 时 FetchContent，pin `76bb24329e8bf5f39704eb10d21b9a80befa7c81`） | `3rdparty/protobuf/CMakeLists.txt:33-35`；源码未在仓库树内 |
| 26 | utf8_range（protobuf 子依赖） | MIT（JSON 声称） | 无本地许可证文件；需随 protobuf 源码/上游确认后填入 |
| 27 | Speex resampler（cubeb 子依赖） | BSD-3-Clause（JSON 声称） | `3rdparty/cubeb/cubeb/subprojects/speex/`（`BUNDLE_SPEEX=TRUE`） |
| 28 | LZMA SDK（libchdr 子依赖） | Public domain | `3rdparty/libchdr/deps/lzma-26.02/LICENSE`（"LZMA SDK is placed in the public domain."） |
| 29 | miniz（libchdr 子依赖） | MIT | `3rdparty/libchdr/deps/miniz-3.1.2/miniz.c` / `miniz.h` 头部版权与 MIT 许可文字 |

## 2. wolfSSL（R6，逐字证据与父级 NOTICE 要求）

- 子模块：`3rdparty/wolfssl/wolfssl` @ `3c5eead44904df64e6a5a1f4ebdce377d35a849a`。
- `3rdparty/wolfssl/wolfssl/LICENSING:1-6` 逐字：
  > The wolfSSL, Inc. software (“wolfSSL Software”) to which this text is appended is made available under the GNU General Public License version 3 (“GPLv3”) with the following exception:  When this wolfSSL Software is combined with the software listed below (“Exception Software”), licensee may elect to license this wolfSSL Software under the GNU General Public License version 2 (“GPLv2”) instead of GPLv3.
- `LICENSING:22`（Exception Software 段落）列出：`RPCS3`。
- `LICENSING:29`：无法使用 GPLv3 的用户可联系 wolfSSL Inc. 获取商业许可（本仓库**未取得商业许可**）。
- `COPYING:1-2`：`GNU GENERAL PUBLIC LICENSE` / `Version 3, 29 June 2007`（GPLv3 正文）。
- `src/ssl.c:7-10`：`wolfSSL is free software; you can redistribute it and/or modify it under the terms of the GNU General Public License ... either version 3 of the License, or (at your option) any later version.`
- 结论（Main 裁决）：ARMSX3 是声明 RPCS3 衍生作品（`README.md:114`："Based on RPCS3, https://github.com/RPCS3/rpcs3"），据此作为 GPLv2 选择权的 documented basis；**残留风险**：衍生作品覆盖范围与最终法律复核（不是已确立冲突）。旧 JSON 的 `GPL-3.0-or-later` 错误/不完整，**不得**仅抄录该行。
- 父级 `THIRD_PARTY_NOTICES.txt` 应包含：wolfSSL 版权声明 + 上述 `LICENSING` 例外全文（含 Exception Software 列表与商业许可段落）+ `COPYING`（GPLv3 正文）或指向随 APK 分发的 GPL 文本；并注明 ARMSX3 作为 RPCS3 衍生作品依据该例外选择 GPLv2 与残留法律复核状态。

## 3. LGPL 与其他义务提示

- **SoundTouch / libusb / FFmpeg（LGPL-2.1 / LGPL-2.1-or-later）** 静态编入 `libarmsx3-core.so`：按 LGPL-2.1 第 6 条，需提供对应源码与可重新链接机制（例如随附目标文件或文档化的静态库重链方式）；NOTICE 中应给出源码获取方式与 LGPL 全文。
- **librashader**：core 内只有 MIT 的 `librashader_ld.h`；若 APK 分发外部 `librashader.so`，其本身为 MPL-2.0，需附 MPL-2.0 声明/源码获取方式（`LICENSE-GPL.md` 为 GPLv3 备选，但 README/JSON 采用 MPL-2.0）。`libc++_shared.so` 仅 `librashader.so` 需要（core 与 app JNI 为 `c++_static`）。
- **Abseil / SPIRV-Cross / Oboe / LLVM**：Apache-2.0（LLVM 带 LLVM exception）与 GPL-2.0-only 的兼容性争议记入 `RISK-APACHE2-GPLV2`（UNKNOWN，需法律复核）；NOTICE 保留完整许可证与版权声明。

## 4. 阻塞与未核实项

1. **FFmpeg 许可证文本**：`3rdparty/ffmpeg` 子模块未初始化，`android/tools/gen_open_source_licenses.py:76` 依赖的 `3rdparty/ffmpeg/copyright` 不存在；Android 实际从官方 tarball `ffmpeg-8.1.1` 构建（`android/build-ffmpeg.sh:20-21` 固定 SHA512），配置参数无 `--enable-gpl`/`--enable-nonfree`，JSON 声称 LGPL-2.1-or-later。父级需从 8.1.1 tarball 取 `COPYING.LGPLv2.1` 填入 NOTICE，或初始化对应子模块后重跑生成脚本。
2. **ONLY-JSON 子依赖**：Abseil（pin 已知）、utf8_range、Speex resampler 无本地独立许可证文件；NOTICE 内容应来自上游对应版本许可证文本（Abseil Apache-2.0 需含 NOTICE 文件）。
3. **不构建、不写许可证的组件**（未初始化子模块，许可 UNKNOWN）：FAudio、SDL3、OpenCV、discord-rpc、feralinteractive、7zip；OpenAL 在 Android 只用到头文件（不链接）；ZeroFG/Xenia/{fmt} 默认 OFF（若未来 `ARMSX3_ENABLE_ZEROFG=ON`，需补 ZeroFG GPL-2.0-or-later/Apache-2.0、Xenia BSD-3-Clause、{fmt} MIT 条目）；Discord Social SDK 为专有可选 AAR（仅在 `app/libs/discord_partner_sdk.aar` 存在时打包，不应作为 FOSS 条款列入？按 JSON 现状为透明披露，保留其 Proprietary 条目即可）。
4. **remote-play / WebRTC**：core `ARMSX3_ENABLE_REMOTE_PLAY=OFF`，但 app 当前仍带 `libs.streamWebrtc`（`app/build.gradle.kts:324`）；若 APK 仍打包 WebRTC，JSON 中 WebRTC/BoringSSL/libvpx/libaom/dav1d/libsrtp/usrsctp/libyuv/Opus/libevent/stream-webrtc-android 条目应继续保留在 app 侧 NOTICE；若 shell 移除该依赖，则相应条目可删（需父级/shell 决定）。
5. **`open_source_licenses.json` 待修项**（base 分支遗留）：wolfSSL 行改为含 `COPYING` + `LICENSING` 例外；补 `zlib (NDK sysroot)` 组件；librashader 注明 MIT header + 外部 MPL-2.0 `.so`；修复 `TEXTS["lgpl-2.1"]` 对缺失 `3rdparty/ffmpeg/copyright` 的依赖。
