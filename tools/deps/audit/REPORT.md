# ARMSX3 core（Android arm64）依赖 / 符号 / 大小 / 许可证审计报告

- 工作分支：`tower/ps3apk/core-w2`（本报告所在树，仅修改 `tools/deps/audit/**`）
- 被审计树（lead 树，只读参考）：`/home/vgpnk/Projects/ps3apk/.tower/worktrees/core`
  - 分支 `tower/ps3apk/core`，HEAD `2a28d1f598f3d9e7adbd99cbe3d09287d26132d2`（`core: pin android deps, disable ZeroFG and remote play, align toolchain`，基于 `5500d41`），`git status --porcelain` 为空（dirty=False）
  - 生成时间（UTC）：`2026-12-20T04:52:39Z`
- 机器可读结果：`tools/deps/audit/audit-lead.json`（本次运行完整 JSON 快照）；人读摘要全文见运行命令 stdout（下文引用关键原文）。
- 工具版本（本机实测）：`Python 3.14.8`、`GNU bash 5.3.0(1)`、NDK `29.0.14206865` 自带 `LLVM 21.0.0` 的 `llvm-readelf/llvm-nm/llvm-objdump`（路径 `/home/vgpnk/Android/Sdk/ndk/29.0.14206865/toolchains/llvm/prebuilt/linux-x86_64/bin`）。
- 安装记录：**未安装/升级任何工具或软件包**（全部使用现有系统 Python/bash 与 NDK 29 工具链；scratch 仅用 `/fast/scratch/ps3-android-tower/core-w2`）。

## 1. 实际运行命令与退出码

```bash
# 语法自检（用 -B 避免 __pycache__）
rm -rf tools/deps/audit/__pycache__
python3 -B -m py_compile tools/deps/audit/audit.py          # 退出码 0
bash -n tools/deps/audit/so_audit.sh                        # 退出码 0

# 对 lead 树运行审计并生成 JSON 快照
python3 -B tools/deps/audit/audit.py \
  --root /home/vgpnk/Projects/ps3apk/.tower/worktrees/core \
  --json tools/deps/audit/audit-lead.json \
  --shell-root /home/vgpnk/Projects/ps3apk/.tower/worktrees/shell
# 退出码 0（非 strict 模式；人类摘要 247 行）

# strict 模式（当前 lead 树存在 2 项 error 级不变式失败）
python3 -B tools/deps/audit/audit.py \
  --root /home/vgpnk/Projects/ps3apk/.tower/worktrees/core \
  --shell-root /home/vgpnk/Projects/ps3apk/.tower/worktrees/shell --strict --quiet
# 退出码 1

# 对 lead 树运行 .so 审计（产物不存在）
bash tools/deps/audit/so_audit.sh --root /home/vgpnk/Projects/ps3apk/.tower/worktrees/core
# 退出码 3（BLOCKED）
bash tools/deps/audit/so_audit.sh --root /home/vgpnk/Projects/ps3apk/.tower/worktrees/core --allow-missing
# 退出码 0（仍打印 BLOCKED，无伪造数值）

# 解析器 dry-run（仅验证脚本解析路径，不是核心测量）
bash tools/deps/audit/so_audit.sh --root /home/vgpnk/Projects/ps3apk/.tower/worktrees/core \
  --so /bin/true --json /fast/scratch/ps3-android-tower/core-w2/so-dryrun-true.json
# 退出码 1（解析成功；/bin/true 的 libc.so.6 被列为 UNKNOWN NEEDED）
```

`audit.py --strict` 实测输出（只有 `STRICT_EXIT=1`，`--quiet` 抑制摘要；非 quiet 时末尾为）：

```text
STRICT FAILURES: INV-USE-SYSTEM, INV-REMOTE-PLAY-OFF
```

## 2. 有效 backend / 依赖矩阵（34 项）

判定来源：`android/configure.sh` 的 `-D` 覆盖与 `:=` 变量、根 `CMakeLists.txt` 的 `option()` 默认值、`android/CMakeLists.txt`、`android/ffmpeg.cmake`、`3rdparty/CMakeLists.txt` 及 `3rdparty/*/CMakeLists.txt`、`rpcs3/CMakeLists.txt`、`rpcs3/Emu/CMakeLists.txt`；状态统计：`ON=24, ON_SYSTEM=1, OFF=5, STUB=3, OFF_INCONSISTENT=1`。

| key | state | effective | required_submodule | submodule_state | 首个证据 file:line |
|---|---|---|---|---|---|
| vulkan | ON | ON | - | - | android/configure.sh:72 |
| glslang | ON | ON | 3rdparty/glslang/glslang | initialized | android/configure.sh:61 |
| spirv-cross | ON | ON | 3rdparty/spirv-cross/SPIRV-Cross | initialized | 3rdparty/CMakeLists.txt:138 |
| llvm | ON | ON | 3rdparty/llvm/llvm | initialized | android/configure.sh:82 |
| asmjit | ON | ON | 3rdparty/asmjit/asmjit | initialized | 3rdparty/CMakeLists.txt:273 |
| cubeb | ON | ON | 3rdparty/cubeb/cubeb | initialized | android/configure.sh:68 |
| oboe | ON | ON | 3rdparty/oboe/oboe | initialized | 3rdparty/CMakeLists.txt:138 |
| soundtouch | ON | ON | 3rdparty/SoundTouch/soundtouch | initialized | 3rdparty/CMakeLists.txt:201 |
| faudio | OFF | off | 3rdparty/FAudio | uninitialized | android/configure.sh:75 |
| sdl3 | OFF | off | 3rdparty/libsdl-org/SDL | uninitialized | android/configure.sh:48 |
| openal | STUB | off | 3rdparty/OpenAL/openal-soft | initialized | android/configure.sh:70 |
| hidapi | ON | ON | 3rdparty/hidapi/hidapi | initialized | android/configure.sh:67 |
| libusb | ON | ON | 3rdparty/libusb/libusb | initialized | android/configure.sh:54 |
| fusion | ON | ON | 3rdparty/fusion/fusion | initialized | 3rdparty/CMakeLists.txt:400 |
| miniupnpc | ON | ON | 3rdparty/miniupnp/miniupnp | initialized | android/configure.sh:64 |
| wolfssl | ON | ON | 3rdparty/wolfssl/wolfssl | initialized | android/configure.sh:63 |
| curl | ON | ON | 3rdparty/curl/curl | initialized | android/configure.sh:55 |
| protobuf | ON | ON | 3rdparty/protobuf/protobuf | initialized | android/configure.sh:62 |
| pugixml | ON | ON | 3rdparty/pugixml | initialized | android/configure.sh:59 |
| yaml-cpp | ON | ON | 3rdparty/yaml-cpp/yaml-cpp | initialized | 3rdparty/CMakeLists.txt:145 |
| zlib | ON_SYSTEM | ON | 3rdparty/zlib/zlib | uninitialized | android/configure.sh:58 |
| zstd | ON | ON | 3rdparty/zstd/zstd | initialized | android/configure.sh:66 |
| libchdr | ON | ON | 3rdparty/libchdr | initialized | 3rdparty/CMakeLists.txt:29 |
| libpng | ON | ON | 3rdparty/libpng/libpng | initialized | android/configure.sh:60 |
| 7zip | STUB | off | - | - | 3rdparty/CMakeLists.txt:59 |
| rtmidi | ON | ON | 3rdparty/rtmidi/rtmidi | initialized | android/configure.sh:65 |
| librashader | ON | ON | -（外部 checkout） | - | android/CMakeLists.txt:128 |
| ffmpeg | ON | ON | -（tarball 脚本构建） | - | CMakeLists.txt:133 |
| mimalloc | ON | ON | 3rdparty/mimalloc/mimalloc | initialized | android/CMakeLists.txt:106 |
| opencv | OFF | off | 3rdparty/opencv/opencv | uninitialized | android/configure.sh:56 |
| discord-rpc | OFF | off | 3rdparty/discord-rpc/discord-rpc | uninitialized | android/configure.sh:74 |
| feralinteractive | STUB | off | 3rdparty/feralinteractive/feralinteractive | uninitialized | 3rdparty/CMakeLists.txt:403 |
| zerofg | OFF | off | - | - | android/CMakeLists.txt:179 |
| remote-play | OFF_INCONSISTENT | off | - | - | android/CMakeLists.txt:284 |

关键说明（完整证据在 `audit-lead.json` 每个 matrix 条目的 `evidence[]`）：
- `vulkan`：`USE_VULKAN=ON`；`3rdparty/CMakeLists.txt` `if(USE_VULKAN)` → `find_package(Vulkan)` → `if(VULKAN_FOUND)` → `VULKAN_TARGET=3rdparty_vulkan` → `rpcs3/Emu/CMakeLists.txt` `if(TARGET 3rdparty_vulkan)` 源文件与 `3rdparty::vulkan` 链接；NDK sysroot 下有 `libvulkan.so`/`vulkan_core.h`。
- `llvm`：`WITH_LLVM=ON`、`BUILD_LLVM=ON`、`STATIC_LINK_LLVM=ON`（`android/configure.sh:82-84`）；`3rdparty/llvm/CMakeLists.txt` 在 `BUILD_LLVM` 下 `add_subdirectory(.../llvm/llvm)` 并 `find_package(LLVM 23.1 CONFIG)`，强制 `STATIC_LINK_LLVM ON CACHE ... FORCE`；子模块 `3rdparty/llvm/llvm` 已初始化。
- `zlib`：`USE_SYSTEM_ZLIB=ON`（`android/configure.sh:58`），`3rdparty/zlib/CMakeLists.txt` 走 `find_package(ZLIB QUIET REQUIRED)` → `ZLIB::ZLIB`（NDK sysroot `libz.a`）；`3rdparty/zlib/zlib` 子模块未初始化但本配置不使用。
- `librashader`：外部 checkout（非 submodule），`android/CMakeLists.txt:128` 在本树已存在 `3rdparty/librashader/include/librashader_ld.h`（pin `87e8a97b50516d997defeaa168173dcd185d4022`），缺失时 configure `FATAL_ERROR`；只编译 header-only 的 `dlopen` loader，运行时 `librashader.so` 外置。
- `ffmpeg`：Android 分支由根 `CMakeLists.txt:133` `include(android/ffmpeg.cmake)`，`FFMPEG_VERSION 8.1.1`，缺失时调用 `android/build-ffmpeg.sh`（SHA512 固定）构建静态库到 `build-ffmpeg/`；`3rdparty/ffmpeg` 子模块在 Android 被 `if(NOT ANDROID)` 跳过（未初始化不影响 Android core）。
- `zerofg`：`option(ARMSX3_ENABLE_ZEROFG ... OFF)`（`android/CMakeLists.txt:179`；configure 亦传 OFF）；仅 adapter `VKZeroFG.cpp`/`VKZeroFGLog.cpp` 总是编入 `rpcs3_emu`（无 `ARMSX3_HAS_ZEROFG` 时全为 no-op）；5 处 `FetchContent`/`include(FetchContent)` 全部位于 `if(ARMSX3_ENABLE_ZEROFG AND ...)` 块内（`guarded=5, unguarded=0`）。
- `remote-play`：见第 4 节（当前 lead 树已改为 `ARMSX3_ENABLE_REMOTE_PLAY` 开关，但 OFF 路径仍有一处跨范围未加保护）。
- `7zip`：Android 上 `3rdparty/7zip/CMakeLists.txt` 只创建 `INTERFACE` 目标，不编译 7-Zip 源码；`3rdparty/7zip/7zip` 子模块未初始化但不被 Android 使用。
- `openal`：Android 分支使用 `WITHOUT_OPENAL=1` 的 `INTERFACE` 目标并只提供 `alc.h` 头文件路径（`3rdparty/CMakeLists.txt:299-310`），不链接 OpenAL 库。
- `asmjit`：`3rdparty/asmjit/CMakeLists.txt` 上游配置 `ASMJIT_BUILD_X86 TRUE` / `ASMJIT_BUILD_ARM FALSE`，目标仍构建并由 `rpcs3_emu` 链接（ARM64 JIT 走 LLVM）。
- `protobuf`：`USE_SYSTEM_PROTOBUF=OFF` 使用子模块；但 lead 在 `3rdparty/protobuf/CMakeLists.txt:26-38` 新加 `FetchContent_Declare(absl GIT_TAG 76bb24329e8bf5f39704eb10d21b9a80befa7c81)`（见 WARN-CONFIGURE-NETWORK）。

## 3. 强制不变量检查（`--strict` 结果）

共 13 项检查：**误差级失败 2 项（strict 退出码 1）**，告警级失败 2 项，其余 9 项通过。

| id | 结果 | 摘要 |
|---|---|---|
| INV-VULKAN | PASS | `USE_VULKAN=ON`，`find_package(Vulkan)` / `VULKAN_TARGET` / Emu `if(TARGET 3rdparty_vulkan)` / `3rdparty::vulkan` 链接齐备 |
| INV-LLVM | PASS | `WITH_LLVM=ON`、`BUILD_LLVM=ON`、`STATIC_LINK_LLVM=ON`，子模块初始化为 `initialized`，接线齐备 |
| INV-NET | PASS | `3rdparty::wolfssl`、`3rdparty::libcurl`、`3rdparty::protobuf`、`3rdparty::miniupnpc` 均在 `rpcs3_emu` 链接；NP 源文件（`NP/rpcn_client.cpp`、`NP/upnp_handler.cpp`、`NP/signaling_handler.cpp`、`NP/generated/np2_structs.pb.cc`）存在 |
| INV-AUDIO | PASS | `3rdparty::cubeb`、`3rdparty::oboe`（Android 生成表达式）、`3rdparty::soundtouch` 均在 `rpcs3_emu` 链接；`Audio/Cubeb/CubebBackend.cpp`、`Audio/Oboe/OboeBackend.cpp`、`Audio/Oboe/OboeCapture.cpp` 存在 |
| INV-PAD | PASS | `armsx3-core` 链接 `3rdparty::fusion`、`3rdparty::hidapi`、`3rdparty::libusb`；`rpcs3_emu` 链接 `3rdparty::libusb`；`ARMSX3_INPUT_SOURCES` 含 `hid_pad_handler.cpp`、`ds3_pad_handler.cpp`、`ds4_pad_handler.cpp`、`dualsense_pad_handler.cpp`、`ps_move_tracker.cpp`、`pad_thread.cpp`；`3rdparty/hidapi/CMakeLists.txt` Android 分支链接 `hidapi::libusb` |
| INV-DISCORD | PASS | `USE_DISCORD_RPC=OFF`（根默认 OFF + configure `-DUSE_DISCORD_RPC=OFF`；`BUILD_DESKTOP_FRONTEND` 在 Android 被强制 OFF） |
| INV-ZEROFG | PASS | `option(ARMSX3_ENABLE_ZEROFG ... OFF)`；configure `-DARMSX3_ENABLE_ZEROFG=OFF`；5 个 `FetchContent`/`include(FetchContent)` 行全部被 `if(ARMSX3_ENABLE_ZEROFG AND ...)` 包含（`guarded=5, unguarded=0`） |
| **INV-USE-SYSTEM** | **FAIL（error）** | 20 个 `USE_SYSTEM_*` 定义，configure.sh 仅显式固定 18 个；**缺少显式 pin：`USE_SYSTEM_FAUDIO`、`USE_SYSTEM_MVK`**（二者 CMake 默认恰好为 OFF，但违反"显式固定"不变量） |
| INV-README-PINS | PASS | README 与 configure.sh/provider 一致：NDK `29.0.14206865`、CMake `3.30.5`、`ANDROID_API=33`；gradle 默认 minSdk=33；`android/build-variants.sh` 4 个 variant 的 NDK 均为 `29.0.14206865`、API 为 29/29/33/35 且 README 均已写明 |
| WARN-README-REFS | WARN（warning） | README/CMake 引用但树中不存在的路径：`tools/deps/manifests/BUILD.md`、`LICENSES.md`、`deps.json`、`fetch-required.sh`（证据：`README.md:37,45,118`、`android/CMakeLists.txt:131`） |
| WARN-CONFIGURE-NETWORK | WARN（warning） | README 声称"configuring does not download anything else"，但 `3rdparty/protobuf/CMakeLists.txt:33-37` 在 `USE_SYSTEM_PROTOBUF=OFF` 且无 `absl::strings` 目标时会 FetchContent 下载 Abseil（pin `76bb24329e8bf5f39704eb10d21b9a80befa7c81`），除非传入 `-DFETCHCONTENT_SOURCE_DIR_ABSL=<checkout>` |
| INV-BACKEND-GATE | PASS | lead commit `2a28d1f` 新增 `android/CMakeLists.txt:30` `foreach(_armsx3_required_target ...)`，16 个目标全部存在：`3rdparty_vulkan 3rdparty_llvm glslang spirv-cross-core spirv-cross-glsl libcurl_static wolfssl libprotobuf libminiupnpc-static yaml-cpp cubeb oboe soundtouch hidapi::libusb usb-1.0-static Fusion`；`android/CMakeLists.txt:36` `if(NOT TARGET ${_armsx3_required_target})` + `FATAL_ERROR` 守卫存在 |
| **INV-REMOTE-PLAY-OFF** | **FAIL（error）** | `ARMSX3_ENABLE_REMOTE_PLAY=OFF` 开关未完全闭合：`android/src/armsx3-core.cpp:2625,2642` 仍有 2 处未保护的 `remote_play_on_run` 引用（详见第 4 节）；cross-scope blocker |

`INV-USE-SYSTEM` 证据（原文节选）：
```text
[FAIL] INV-USE-SYSTEM: Every USE_SYSTEM_* option is explicitly pinned in android/configure.sh
     20 USE_SYSTEM_* definitions across option files; pinned=18; missing explicit pin=['USE_SYSTEM_FAUDIO', 'USE_SYSTEM_MVK']
     ev CMakeLists.txt:67: option(USE_SYSTEM_FAUDIO "Prefer system FAudio instead of the builtin one" OFF)
     ev CMakeLists.txt:75: option(USE_SYSTEM_MVK "Prefer system MoltenVK instead of the builtin one" OFF)
```

`INV-BACKEND-GATE` 证据（原文节选，lead 树的验证点）：
```text
android/CMakeLists.txt:30  foreach(_armsx3_required_target
android/CMakeLists.txt:31      3rdparty_vulkan 3rdparty_llvm
android/CMakeLists.txt:32      glslang spirv-cross-core spirv-cross-glsl
android/CMakeLists.txt:33      libcurl_static wolfssl libprotobuf libminiupnpc-static yaml-cpp
android/CMakeLists.txt:34      cubeb oboe soundtouch
android/CMakeLists.txt:35      hidapi::libusb usb-1.0-static Fusion)
android/CMakeLists.txt:36  if(NOT TARGET ${_armsx3_required_target})
```

## 4. remote-play 现状审计（cross-scope blocker）

当前 lead 树（commit `2a28d1f`）已经比任务下发时的中间状态推进了一步：`ARMSX3_ENABLE_REMOTE_PLAY` 编译期开关已加入，默认 OFF 且 `android/configure.sh:80` 显式传 OFF：

- 选项与默认值：`android/CMakeLists.txt:284` `option(ARMSX3_ENABLE_REMOTE_PLAY "Build remote play capture and UPnP hosting" OFF)`；`android/configure.sh:80` `-DARMSX3_ENABLE_REMOTE_PLAY=OFF`。
- `android/CMakeLists.txt` 基础 `add_library(armsx3-core SHARED ...)` **已不包含** `src/remote_play.cpp` 和 `src/remote_play_upnp.cpp`（audit 对基础块去注释后解析结果均为 False）。
- ON 分支（`android/CMakeLists.txt:285-289`）：`if(ARMSX3_ENABLE_REMOTE_PLAY)` 时才 `target_sources(armsx3-core PRIVATE src/remote_play.cpp src/remote_play_upnp.cpp)`（`:287`、`:288`）。
- OFF 分支（`:290-293`）：`else()` 给 `rpcs3_emu PUBLIC ARMSX3_NO_REMOTE_PLAY`（`:291`）和 `armsx3-core PRIVATE ARMSX3_NO_REMOTE_PLAY`（`:292`）。
- VK 侧引用已全部用 `#ifndef ARMSX3_NO_REMOTE_PLAY` 包裹：`VKPresent.cpp` 73 处（守卫行 `:43,2381,2438,3414,3567`）、`VKGSRender.h` 18 处（守卫行 `:27,441`）、`VKGSRender.cpp` 1 处（守卫行 `:1194`）；共 92 处受保护引用，未保护引用 0。
- **剩余未保护引用（OFF 路径仍编译）**：
  - `android/src/armsx3-core.cpp:2625`：`void remote_play_on_run();`
  - `android/src/armsx3-core.cpp:2642`：`.on_run = [](auto...) { remote_play_on_run(); },`
  - 在 `ARMSX3_ENABLE_REMOTE_PLAY=OFF` 下 `remote_play.cpp` 不编译，但 `armsx3-core.cpp` 仍声明并调用 `remote_play_on_run()`（C++ 全局符号 `_Z17remote_play_on_runv`）→ 链接期或被 Android linker dlopen 时未定义符号失败。
- UPnP 伴生文件：`android/src/remote_play_upnp.cpp` 存在（194 行），已随 OFF 分支排除；app 侧 `android/armsx3-ui/app/src/main/cpp/native-lib.cpp:241-252` 用 `dlsym(handle, "_armsx3_remotePlay*")` 共 12 个符号，符号缺失时解析为 NULL（需调用方判空；app 侧判空逻辑不在本审计范围）。
- `miniupnpc` 仍独立链接给 RPCN/NP UPnP：`3rdparty/CMakeLists.txt` `add_subdirectory(miniupnp EXCLUDE_FROM_ALL)`，`rpcs3/Emu/CMakeLists.txt` 链接 `3rdparty::miniupnpc`，`rpcs3/Emu/NP/upnp_handler.cpp:69` 调用 `upnpDiscover(...)`；与 remote-play 开关无关。

**结论（cross-scope blocker）**：`android/src/armsx3-core.cpp`（不在 `tools/deps/audit/**` 与 `android/CMakeLists.txt` 内）需要为 `remote_play_on_run` 声明和 `.on_run` 调用加 `#ifndef ARMSX3_NO_REMOTE_PLAY ... #else no-op #endif`（或等价处理），否则默认 OFF 配置无法正常链接/加载。在该文件修复前，`InV-REMOTE-PLAY-OFF` 失败且 `strict` 退出码为 1。

```text
[FAIL] INV-REMOTE-PLAY-OFF: ARMSX3_ENABLE_REMOTE_PLAY=OFF path has no unguarded remote_play references
     ARMSX3_ENABLE_REMOTE_PLAY=OFF switch incomplete: remote_play.cpp and remote_play_upnp.cpp are excluded from the OFF path and VK files are guarded, but 2 unguarded reference(s) remain in android/src/armsx3-core.cpp ...
     ev android/src/armsx3-core.cpp:2625: void remote_play_on_run();
     ev android/src/armsx3-core.cpp:2642: .on_run = [](auto...) { remote_play_on_run(); },
```

## 5. 许可证审计

扫描依据：根 `LICENSE`、SPDX/文件头（如 `rpcs3/Crypto/*`、`VKZeroFG.*`）、`.gitmodules`、各 `3rdparty/*/CMakeLists.txt`、`android/armsx3-ui/app/src/main/assets/licenses/open_source_licenses.json`（base 分支）、`android/tools/gen_open_source_licenses.py`、`ios/` 与 `ios/jit-enabler/LICENSES/ATTRIBUTION.md`、以及 lead 树中已初始化的子模块内 `LICENSE*`/`COPYING*`/`LICENSING` 文件。未初始化子模块一律输出 `UNKNOWN`，不编造许可证。

状态统计（39 条）：`OBSERVED_FILE=25, UNKNOWN_SUBMODULE_UNINITIALIZED=6, JSON_ONLY_CLAIM=3, UNKNOWN_EXTERNAL_SOURCE=1, OBSERVED_ENV_HEADER=1, OBSERVED_HEADER=1, DECLARED_ONLY_NOT_BUILT=1, SYSTEM_PLATFORM=1`。

### 5.1 逐依赖许可证表（含子依赖）

| key | component | status | license | 来源 file:line |
|---|---|---|---|---|
| vulkan | Vulkan (platform library) | SYSTEM_PLATFORM | Platform library (NDK sysroot libvulkan.so and headers) | 3rdparty/CMakeLists.txt:249 |
| glslang | glslang | OBSERVED_FILE | BSD-3-Clause and others (multi-license; LICENSE.txt) | 3rdparty/glslang/glslang/LICENSE.txt:1 |
| spirv-cross | SPIRV-Cross | OBSERVED_FILE | Apache-2.0 | 3rdparty/spirv-cross/SPIRV-Cross/LICENSE:2 |
| llvm | LLVM | OBSERVED_FILE | Apache-2.0 WITH LLVM-exception | 3rdparty/llvm/llvm/LICENSE.TXT:1 |
| asmjit | asmjit | OBSERVED_FILE | Zlib | 3rdparty/asmjit/asmjit/LICENSE.md:1 |
| cubeb | cubeb | OBSERVED_FILE | ISC | 3rdparty/cubeb/cubeb/LICENSE:1 |
| oboe | oboe | OBSERVED_FILE | Apache-2.0 | 3rdparty/oboe/oboe/LICENSE:2 |
| soundtouch | SoundTouch | OBSERVED_FILE | LGPL-2.1 | 3rdparty/SoundTouch/soundtouch/COPYING.TXT:1 |
| faudio | FAudio | UNKNOWN_SUBMODULE_UNINITIALIZED | UNKNOWN | -（子模块未初始化，未构建） |
| sdl3 | SDL3 | UNKNOWN_SUBMODULE_UNINITIALIZED | UNKNOWN | -（子模块未初始化，USE_SDL=OFF） |
| openal | OpenAL | OBSERVED_FILE | LGPL-2.0 (Android: headers only, WITHOUT_OPENAL=1, not linked) | 3rdparty/OpenAL/openal-soft/COPYING:1 |
| hidapi | hidapi | OBSERVED_FILE | BSD-3-Clause (chosen from tri-license: GPLv3 / BSD-3-Clause / original) | 3rdparty/hidapi/hidapi/LICENSE.txt:1 |
| libusb | libusb | OBSERVED_FILE | LGPL-2.1 | 3rdparty/libusb/libusb/COPYING:1 |
| fusion | fusion | OBSERVED_FILE | MIT | 3rdparty/fusion/fusion/LICENSE.md:2 |
| miniupnpc | miniupnpc | OBSERVED_FILE | BSD-3-Clause | 3rdparty/miniupnp/miniupnp/miniupnpc/LICENSE:1 |
| wolfssl | wolfSSL | OBSERVED_FILE | GPL-3.0-or-later default (COPYING + source headers) OR GPL-2.0 election under wolfSSL LICENSING Exception Software entry 'RPCS3' (ARMSX3 is a declared RPCS3 derivative) OR commercial license (not obtained) | 3rdparty/wolfssl/wolfssl/COPYING:2；LICENSING:1-6,22,29；src/ssl.c:7-10 |
| curl | curl | OBSERVED_FILE | curl | 3rdparty/curl/curl/COPYING:1 |
| protobuf | protobuf | OBSERVED_FILE | BSD-3-Clause | 3rdparty/protobuf/protobuf/LICENSE:1 |
| pugixml | pugixml | OBSERVED_FILE | MIT | 3rdparty/pugixml/LICENSE.md:1 |
| yaml-cpp | yaml-cpp | OBSERVED_FILE | MIT | 3rdparty/yaml-cpp/yaml-cpp/LICENSE:1 |
| zlib | zlib (NDK sysroot) | OBSERVED_ENV_HEADER | zlib (NDK sysroot libz.a; zlib.h header observed) | NDK sysroot `.../usr/include/zlib.h:4`（`Copyright (C) 1995-2023 Jean-loup Gailly and Mark Adler`） |
| zstd | zstd | OBSERVED_FILE | BSD-3-Clause | 3rdparty/zstd/zstd/LICENSE:1 |
| libchdr | libchdr | OBSERVED_FILE | BSD-3-Clause | 3rdparty/libchdr/LICENSE.txt:1 |
| libpng | libpng | OBSERVED_FILE | libpng-2.0 | 3rdparty/libpng/libpng/LICENSE:1 |
| 7zip | 7zip (SDK) | UNKNOWN_SUBMODULE_UNINITIALIZED | UNKNOWN | -（Android 仅 INTERFACE 目标，不编译源码） |
| rtmidi | RtMidi | OBSERVED_FILE | MIT | 3rdparty/rtmidi/rtmidi/LICENSE:2 |
| librashader | librashader | OBSERVED_FILE | MPL-2.0（外部运行时 librashader.so）/ MIT（纳入编译的 `librashader_ld.h`，SPDX） | 3rdparty/librashader/LICENSE.md:1；include/librashader_ld.h:3 |
| ffmpeg | FFmpeg | UNKNOWN_EXTERNAL_SOURCE | UNKNOWN（本地无许可证文本；open_source_licenses.json 声称 LGPL-2.1-or-later；构建参数无 `--enable-gpl`/`--enable-nonfree`） | android/ffmpeg.cmake:22；android/build-ffmpeg.sh:20-21 |
| mimalloc | mimalloc | OBSERVED_FILE | MIT | 3rdparty/mimalloc/mimalloc/LICENSE:1 |
| opencv | OpenCV | UNKNOWN_SUBMODULE_UNINITIALIZED | UNKNOWN | -（子模块未初始化，未构建） |
| discord-rpc | discord-rpc | UNKNOWN_SUBMODULE_UNINITIALIZED | UNKNOWN | -（子模块未初始化，USE_DISCORD_RPC=OFF） |
| feralinteractive | feralinteractive (GameMode) | UNKNOWN_SUBMODULE_UNINITIALIZED | UNKNOWN | -（子模块未初始化，Android 不匹配 Linux 分支） |
| zerofg | ZeroFG | DECLARED_ONLY_NOT_BUILT | GPL-2.0-or-later (declared; Apache-2.0 OR GPL-2.0-or-later dual license) | android/CMakeLists.txt:179（仅注释声明；默认 OFF 未拉取源码） |
| remote-play | remote-play (in-repo ARMSX3 code) | OBSERVED_FILE | GPL-2.0-only (in-repo ARMSX3 sources; no separate third-party licence) | LICENSE:1；README.md:111 |
| abseil | Abseil | JSON_ONLY_CLAIM | Apache-2.0（JSON 声称；configure 时按 pin 76bb24329e8bf5f39704eb10d21b9a80befa7c81 FetchContent） | 3rdparty/protobuf/CMakeLists.txt:33-35 |
| utf8_range | utf8_range | JSON_ONLY_CLAIM | MIT（JSON 声称；protobuf 子依赖） | - |
| speex | Speex resampler | JSON_ONLY_CLAIM | BSD-3-Clause（JSON 声称；cubeb subprojects/speex） | 3rdparty/cubeb/cubeb/subprojects/speex/speex_resampler.h:1 |
| lzma-sdk | LZMA SDK | OBSERVED_FILE | Public domain (LZMA SDK LICENSE file observed) | 3rdparty/libchdr/deps/lzma-26.02/LICENSE:1 |
| miniz | miniz | OBSERVED_HEADER | MIT (copyright/licence header in miniz.c observed; JSON lists MIT) | 3rdparty/libchdr/deps/miniz-3.1.2/miniz.c:4 |

### 5.2 风险表

#### R6 / RISK-WOLFSSL（按 Main 裁决口径，severity=MEDIUM，status=`DOCUMENTED_BASIS_RESIDUAL_LEGAL_RISK`）

- 子模块 commit：`3c5eead44904df64e6a5a1f4ebdce377d35a849a`（`3rdparty/wolfssl/wolfssl`）。
- `3rdparty/wolfssl/wolfssl/LICENSING:1-6` 逐字：
  > The wolfSSL, Inc. software (“wolfSSL Software”) to which this text is appended is made available under the GNU General Public License version 3 (“GPLv3”) with the following exception:  When this wolfSSL Software is combined with the software listed below (“Exception Software”), licensee may elect to license this wolfSSL Software under the GNU General Public License version 2 (“GPLv2”) instead of GPLv3.
- `LICENSING:22`：Exception Software 列表包含 `RPCS3`。
- `LICENSING:29`：无法使用 GPLv3 的用户可获得商业许可（**未取得商业许可**）。
- `COPYING:1-2` 是 GPLv3 正文；`src/ssl.c:7-10` 为 "either version 3 of the License, or (at your option) any later version"。
- **结论**：ARMSX3 是声明 RPCS3 衍生作品（`README.md`："Based on RPCS3"），据此作为 GPLv2 选择权（GPLv2 election）的 documented basis；**残留风险**（explicit residual risk，**不标为 established conflict**）：衍生作品覆盖范围与最终法律复核。旧 app `open_source_licenses.json` 的 `"wolfSSL": "GPL-3.0-or-later"` 是**错误/不完整**的（遗漏例外、GPLv2 选择权、商业许可选项）；Shell 已改为 `THIRD_PARTY_NOTICES.txt`，需父级填入 wolfSSL 实际 `COPYING`（GPLv3 正文）+ `LICENSING` 例外文本。

#### 其余风险项

| 编号 | ID | severity / status | 观察与义务 |
|---|---|---|---|
| R1 | RISK-WOLFSSL | 见上（R6） | 同上 |
| R2 | RISK-APACHE2-GPLV2 | UNKNOWN / LEGAL_REVIEW_REQUIRED | LLVM 为 Apache-2.0 WITH LLVM-exception；SPIRV-Cross、Oboe、Abseil 为 Apache-2.0；FSF 认为 Apache-2.0 与 GPLv2 不兼容（LLVM exception 有专门例外），需法律复核 |
| R3 | RISK-MPL-LIBRASHADER | MEDIUM / LEGAL_REVIEW_REQUIRED | librashader 外部 `.so` 为 MPL-2.0（另有 GPLv3 备选）；编入 `rpcs3_emu` 的只有 `librashader_ld.h`（SPDX MIT）；若 APK 分发 `.so` 需满足 MPL-2.0 对该独立作品的源码/声明义务 |
| R4 | RISK-LGPL-STATIC | MEDIUM / COMPLIANCE_OBLIGATIONS | FFmpeg（8.1.1 静态，JSON 声称 LGPL-2.1-or-later，无 `--enable-gpl`/`--enable-nonfree`）、libusb（LGPL-2.1）、SoundTouch（LGPL-2.1）静态链入 `libarmsx3-core.so`：LGPL-2.1 第 6 条要求提供对应源码与可重新链接机制（目标文件或文档化的静态库+重链路径） |
| R5 | RISK-ZEROFG | INFO / NOT_BUILT_DEFAULT | `ARMSX3_ENABLE_ZEROFG=OFF`，只编译 no-op adapter；JSON 仍列 ZeroFG/Xenia/{fmt} |
| R6-remote | RISK-REMOTEPLAY | MEDIUM / CONFIG_AND_LICENCE_REVIEW | OFF 开关在 `armsx3-core.cpp` 未闭合（见第 4 节）；app 仍带 `libs.streamWebrtc`（`app/build.gradle.kts:324`）且 JNI 仍 dlsym `_armsx3_remotePlay*`；JSON 列 WebRTC 及其 17 项 app-side 子库 |
| R7 | RISK-DISCORD-SDK | MEDIUM / PROPRIETARY_OPTIONAL | Discord Social SDK 为专有软件，仅当 `app/libs/discord_partner_sdk.aar` 存在时引入；core `USE_DISCORD_RPC=OFF` |
| R8 | RISK-ZLIB-JSON | LOW / DISCLOSURE_GAP | NDK sysroot `libz.a` 静态链入 core，但 `open_source_licenses.json` 没有 zlib 组件（仅有 miniz）；需在 NOTICE 补 zlib 许可证 |
| R9 | RISK-FFMPEG-SUBMODULE | MEDIUM / UNKNOWN_LOCAL_LICENSE | `3rdparty/ffmpeg` 未初始化（state=uninitialized），Android 从官方 tarball 8.1.1 构建；`gen_open_source_licenses.py:76` 依赖 `3rdparty/ffmpeg/copyright`（缺失），本地无法核验 LGPL 文本 |
| R10 | RISK-7ZIP | INFO / UNKNOWN_SUBMODULE_UNINITIALIZED | `3rdparty/7zip/7zip` 未初始化；Android 仅 INTERFACE 目标不编译 7zip 源码；许可 UNKNOWN |
| R11 | RISK-ABSL-FETCH | MEDIUM / SUPPLY_CHAIN_AND_LICENSE | protobuf CMake 在 configure 时 FetchContent Abseil（pin `76bb24329e8bf5f39704eb10d21b9a80befa7c81`），无本地源码时需联网；与 README"configure 不下载其他东西"矛盾；Apache-2.0 合规见 R2 |

## 6. `open_source_licenses.json` 对比与 Shell 分支最终状态

### 6.1 base 分支 / lead 树 license JSON 与依赖集对比

- 文件：`android/armsx3-ui/app/src/main/assets/licenses/open_source_licenses.json`（存在），`components=75`，SHA-256 `0eb3ed4ae22d5d556510840a816bf65f6a77a7a76cf61672b549e6caed40c516`。
- 对比基线：任务要求的 `3rdparty/BUILD` 与 README 引用的 `tools/deps/manifests/deps.json`、`LICENSES.md`、`fetch-required.sh` 在当前树中**均不存在**（`basis_files` 全为 False）；实际以 `3rdparty/CMakeLists.txt` 依赖集 + `.gitmodules` + 矩阵回退对比（`basis` 字段有记录）。
- `missing from JSON (1)`：`zlib (NDK sysroot)`（`USE_SYSTEM_ZLIB=ON` 链接 NDK `libz.a`，JSON 无 zlib 组件）。
- 生成脚本缺失文本源：`android/tools/gen_open_source_licenses.py:76` 读取 `3rdparty/ffmpeg/copyright`，文件不存在（`ffmpeg` 子模块未初始化），因此当前树无法重新生成该 JSON；其 `TEXTS["llvm"]` 读取 `3rdparty/llvm/llvm/llvm/LICENSE.TXT`（该文件存在）。
- JSON 多出项（相对 core 依赖集，按类别）：
  - `core_optional_off_default`（3）：`ZeroFG`、`Xenia`、`{fmt}`（默认不构建）。
  - `app_side_native`（17）：`ARMSX2 Turnip (Mesa)`、`libadrenotools`、`Flurry`、`Really Slick Screensavers`、`ANGLE`、`WebRTC`、`stream-webrtc-android`、`BoringSSL`、`libvpx`、`libaom`、`dav1d`、`libsrtp`、`usrsctp`、`libyuv`、`Opus`、`libevent`、`Discord Social SDK`。
  - `app_side_ui`（18）：AndroidX/Jetpack Compose、Material、Accompanist、Kotlin 系列、JetBrains annotations、Coil、OkHttp/Okio、Guava ListenableFuture、Error Prone annotations、JSpecify、compose-icons、Font Awesome Free、Line Awesome、Bebas Neue、Echoes of the Past、Solar System Scope maps、Planck CMB map、HYG star database。
  - `project`（1）：`ARMSX3`。
  - 注：`unordered_dense`、`stb`、`sse2neon`、`Vulkan Memory Allocator`、`FSR1`、`SGSR`、`lsfg-vk`、`DXVK (DXBC translation)`、protobuf 子依赖（`Abseil`/`utf8_range`）、cubeb 子依赖（`Speex resampler`）、libchdr 子依赖（`LZMA SDK`/`miniz`/`Zstandard`）均归入 core 预期集合，JSON 中存在。
- JSON 明显缺陷：wolfSSL 只写 `GPL-3.0-or-later`（错误/不完整）；`librashader` 只写 `MPL-2.0`（未说明编入的是 MIT header、`.so` 为外部运行时）；`FFmpeg` 的许可证文本引用未初始化的 `3rdparty/ffmpeg/copyright`。

### 6.2 Shell 分支（`tower/ps3apk/shell`）最终状态核验

- 审计时 shell worktree HEAD：`0a582a47b3d937d2a6ec20b07aa213b929f9fa48`（`tower/ps3apk/shell`；注意该分支在审计过程中仍由 shell worker 提交推进）。
- 文件状态：`android/armsx3-ui/app/src/main/assets/licenses/open_source_licenses.json` = **已删除（False）**；`GPL-2.0.txt` 存在，SHA-256 `39db8f9acf036595a2566ea3fe560bc7bd65d8749f088e0f4a4ef2f8a6cb4b34` 与本仓库 `LICENSE` SHA-256 完全一致（`gpl_matches_repo_license=True`）；`THIRD_PARTY_NOTICES.txt` 存在。
- `THIRD_PARTY_NOTICES.txt` 待补项核验：当前全文 18 行，仅第 17-18 行是占位：
  ```text
  [PENDING PARENT INTEGRATION — verified third-party entries from Core's dependency
   audit, including the actual bundled wolfSSL license text.]
  ```
  audit 检测到 `pending_markers` 第 17 行、`pending_integration=True`；`present_core_notice_entries=[]`（占位文字里的 "wolfSSL" 不计为已列入）；`missing_core_notice_entries` 共 **29 项**：
  `glslang, SPIRV-Cross, LLVM, asmjit, cubeb, oboe, SoundTouch, hidapi, libusb, fusion, miniupnpc, wolfSSL, curl, protobuf, pugixml, yaml-cpp, zlib (NDK sysroot), zstd, libchdr, libpng, RtMidi, librashader, FFmpeg, mimalloc, Abseil, utf8_range, Speex resampler, LZMA SDK, miniz`。
- 父级 NOTICE 输入清单与逐项文本要求见 `tools/deps/audit/NOTICE_INPUTS.md`。

## 7. `so_audit.sh` 实测输出与 BLOCKED 状态

当前 lead 树中**没有** `build-android/android/libarmsx3-core.so`（也没有 `jniLibs/arm64-v8a/libarmsx3-core.so`），因此真实 .so 测量处于 BLOCKED，脚本不输出伪造数值。

实测缺失产物输出（`bash tools/deps/audit/so_audit.sh --root /home/vgpnk/Projects/ps3apk/.tower/worktrees/core`，退出码 3）：

```text
ARMSX3 core .so audit
======================
artifact: /home/vgpnk/Projects/ps3apk/.tower/worktrees/core/build-android/android/libarmsx3-core.so
STATUS: BLOCKED
BLOCKED: artifact not found: /home/vgpnk/Projects/ps3apk/.tower/worktrees/core/build-android/android/libarmsx3-core.so
reason: no build artifact in tree; static ELF audit not run, no measurements fabricated.
hint: build with 'bash android/configure.sh && ninja -C build-android android/libarmsx3-core.so',
      or pass --so PATH; --allow-missing makes this exit 0.
exit_code: 3
```

`--allow-missing` 实测：打印相同 BLOCKED 信息，`exit_code: 0`，进程退出码 0。

解析器 dry-run（**仅用于验证解析逻辑，不是核心测量**）对 `/bin/true`：
- 使用 NDK `llvm-readelf/llvm-nm`（LLVM 21.0.0）；输出 `elf: class=ELF64 machine=Advanced Micro Devices X86-64`（触发非 AArch64 WARN）、`NEEDED libc.so.6 UNKNOWN`（FAIL，因不在 Android bionic 白名单）、`RPATH_RUNPATH PASS`、`GNU_STACK PASS (flags=RW)`、`RELRO PASS (full RELRO)`、`LOAD_SEGMENTS count=4 file_bytes=33805 mem_bytes=34281`、`SYMBOLS dynamic: exported=11 undefined=45 weak_undefined=4`、`PGO_PRF_CNTS PASS`、ZeroFG/remote-play symbols=0，`SUMMARY: status=FAIL fails=1 warns=3 exit_code=1`；`--json` 输出可被 `json.load` 解析（`status=FAIL, checks=11, needed=1`）。

脚本内写明的审计项：NEEDED 白名单（bionic `libc/libm/libdl/liblog/libandroid/libaaudio/libOpenSLES/libvulkan/libz/...`）与禁用项（`libGLESv2/libGLESv3/libEGL` 须 dlopen（证据 `rpcs3/Emu/RSX/GL/OpenGL_ES.cpp:1408,1420-1423`）、`libOpenAL`（`3rdparty/CMakeLists.txt:299-310 WITHOUT_OPENAL=1`）、`libSDL3`（`USE_SDL=OFF`）、`*discord*`、`libc++_shared`（core 为 `c++_static`：NDK 29 默认 + `app/build.gradle.kts:74,80` + `jniLibs/arm64-v8a/README.md:9`）、FFmpeg/3rdparty 动态库）；section 大小与总字节、导出/未定义符号数、RPATH/RUNPATH、GNU_STACK 可执行性、RELRO、`__llvm_prf_cnts` PGO 录制构建拒绝、ZeroFG 符号（`VKZeroFG` adapter vs `zerofg` engine）与 remote-play 符号存在性（含 `remote_play_on_run` 未定义检测，可在产物出现后直接捕获第 4 节缺陷）。

## 8. UNKNOWN / BLOCKED 列表（实测）

### UNKNOWN（17 项，`audit-lead.json` → `unknowns`）

- 许可证 UNKNOWN（11）：
  - `FAudio`、`SDL3`、`7zip (SDK)`、`OpenCV`、`discord-rpc`、`feralinteractive (GameMode)`：`UNKNOWN_SUBMODULE_UNINITIALIZED`（对应子模块未初始化；其中 FAudio/SDL3/OpenCV/discord-rpc/feralinteractive 在 Android 未构建，7zip 仅 INTERFACE 目标）。
  - `FFmpeg`：`UNKNOWN_EXTERNAL_SOURCE`（外部 tarball 8.1.1，本地无许可证文本；JSON 声称 LGPL-2.1-or-later）。
  - `ZeroFG`：`DECLARED_ONLY_NOT_BUILT`（仅在 CMake 注释与 JSON 中声明 GPL-2.0-or-later / Apache-2.0 双许可；默认 OFF 未拉取源）。
  - `Abseil`、`utf8_range`、`Speex resampler`：`JSON_ONLY_CLAIM`（本地源码/许可证文本未直接读取，仅 JSON 声称 Apache-2.0 / MIT / BSD-3-Clause；Abseil 有 configure pin `76bb24329e8bf5f39704eb10d21b9a80befa7c81`）。
- 子模块 UNKNOWN（6，矩阵条目 `submodule_state=uninitialized`）：`FAudio`、`SDL3`、`zlib`（实际用 NDK sysroot，子模块未用）、`OpenCV`、`discord-rpc`、`feralinteractive (GameMode)`。
- 另有 `closure.uninitialized_submodules` 列出 8 个未初始化子模块，均 `needed_by_android_core=False`：`3rdparty/7zip/7zip`、`3rdparty/FAudio`、`3rdparty/discord-rpc/discord-rpc`、`3rdparty/feralinteractive/feralinteractive`、`3rdparty/ffmpeg`、`3rdparty/libsdl-org/SDL`、`3rdparty/opencv/opencv`、`3rdparty/zlib/zlib`。

### BLOCKED（4 项，`audit-lead.json` → `blocked`）

1. `[license_manifest]`：license manifest 路径缺失或不存在（`tools/deps/manifests/deps.json`、`LICENSES.md` 与 `3rdparty/BUILD` 均不存在；`gen_open_source_licenses.py:76` 所需 `3rdparty/ffmpeg/copyright` 亦缺失）。
2. `[so_artifact]`：`libarmsx3-core.so` 尚未构建（搜索 `build-android/android/libarmsx3-core.so` 与 `jniLibs/arm64-v8a/libarmsx3-core.so` 均不存在）；`so_audit.sh` 真实运行输出 BLOCKED（退出码 3）。
3. `[remote_play_cross_scope]`：`ARMSX3_ENABLE_REMOTE_PLAY=OFF` 开关未闭合，`android/src/armsx3-core.cpp:2625,2642` 未保护引用 `remote_play_on_run`（需跨范围修改，非本审计目录可修复）。
4. `[shell_notice_pending]`：shell 分支 `THIRD_PARTY_NOTICES.txt:17`（占位延续到第 18 行）仍为 `[PENDING PARENT INTEGRATION ...]`，29 项 core 第三方条目待父级填入。

## 9. Closure 摘要（必须保留 vs 已关闭/可移除）

详见 `tools/deps/audit/closure.md`。要点：
- **必须保留（25 项）**：`vulkan, glslang, spirv-cross, llvm, asmjit, cubeb, oboe, soundtouch, hidapi, libusb, fusion, miniupnpc, wolfssl, curl, protobuf, pugixml, yaml-cpp, zlib(NDK), zstd, libchdr, libpng, rtmidi, librashader(header-only), ffmpeg(tarball), mimalloc`。
- **已关闭/默认不构建（9 项）**：`faudio`（OFF）、`sdl3`（OFF）、`openal`（Android STUB，仅头文件）、`opencv`（OFF）、`discord-rpc`（OFF）、`feralinteractive`（INTERFACE no-op）、`7zip`（Android INTERFACE，无源码）、`zerofg`（默认 OFF，仅 no-op adapter）、`remote-play`（默认 OFF，但 OFF 路径在 `armsx3-core.cpp` 尚未闭合）。

## 10. 未完成 / 风险 / 跨范围需求

1. **跨范围（需 lead/其他 owner 处理）**：`android/src/armsx3-core.cpp:2625,2642` 加 `ARMSX3_NO_REMOTE_PLAY` 保护（或启用 remote play）→ 修复 `INV-REMOTE-PLAY-OFF`（strict 失败项之一）。
2. **跨范围（configure.sh）**：在 `android/configure.sh` 显式补 `-DUSE_SYSTEM_FAUDIO=OFF`、`-DUSE_SYSTEM_MVK=OFF` → 修复 `INV-USE-SYSTEM`（strict 失败项之二）。
3. **文档/清单**：`tools/deps/manifests/{deps.json,LICENSES.md,BUILD.md,fetch-required.sh}` 当前缺失（可能由 DepsManifests 分支后续合入）；合入后重跑 audit 可自动以其为对比基线。
4. **README 网络声明**：`3rdparty/protobuf/CMakeLists.txt:33-37` 的 Abseil FetchContent 与 README:44 "configuring does not download anything else" 矛盾；建议 README 明示 `-DFETCHCONTENT_SOURCE_DIR_ABSL=<checkout>` 离线开关。
5. **许可证文本/合规**：`open_source_licenses.json` 中 wolfSSL 条目需改为含 COPYING（GPLv3）+ LICENSING 例外（RPCS3 GPLv2 选择权）+ 商业许可说明；补 zlib（NDK sysroot）条目；说明 librashader header 为 MIT、`.so` 外置 MPL-2.0；补 FFmpeg 8.1.1 实际 LGPL 文本（当前 `3rdparty/ffmpeg/copyright` 缺失导致生成脚本不可用）。
6. **法律复核（UNKNOWN，非本审计可裁决）**：Apache-2.0/LLVM-exception 与 GPLv2 的兼容性（RISK-APACHE2-GPLV2）；LGPL-2.1 静态链接义务（FFmpeg/libusb/SoundTouch）；wolfSSL 衍生作品覆盖范围的残留风险（R6）；librashader.so 分发时的 MPL-2.0 义务；Discord 专有 SDK 的可选分发。
7. **.so 审计阻塞**：当前树无 `libarmsx3-core.so`；待真实构建产物出现后运行：
   `bash tools/deps/audit/so_audit.sh --root /home/vgpnk/Projects/ps3apk/.tower/worktrees/core --json /fast/scratch/ps3-android-tower/core-w2/so-audit.json`
   预期能直接暴露（若未修复）`remote_play_on_run` 未定义符号、PGO 计数器、错误 NEEDED、`libc++_shared.so` 等。
8. **未在本次范围**：不完整编译、全量测试、设备操作均未执行；`audit.py` 仅静态解析（未读取 lead 的 `build-android/CMakeCache.txt` 作为结论依据；`so_audit.sh` 仅在产物存在时把 `CMakeCache.txt` 的 `ARMSX3_ENABLE_REMOTE_PLAY/ARMSX3_ENABLE_ZEROFG` 当作提示）。

## 11. Lead 整合后复跑记录（`tower/ps3apk/core` HEAD `f5f2ebe4b9`）

- 合并 w1 `7889213`、w2 `6a968a4`；lead 在 `android/configure.sh` 补 `-DUSE_SYSTEM_FAUDIO=OFF`、`-DUSE_SYSTEM_MVK=OFF`，并更新 `audit.py` 的 README Abseil 检查以匹配新 README（已明示 pinned Abseil fetch 与 `-DFETCHCONTENT_SOURCE_DIR_ABSL`）。
- 复跑 `python3 -B tools/deps/audit/audit.py --root . --shell-root ../shell --strict`：12 项 PASS（`INV-VULKAN/LLVM/NET/AUDIO/PAD/DISCORD/ZEROFG/USE-SYSTEM/README-PINS/BACKEND-GATE`、`WARN-README-REFS`、`WARN-CONFIGURE-NETWORK`），仅 `INV-REMOTE-PLAY-OFF` FAIL，证据仅为 `android/src/armsx3-core.cpp:2625,2642`（不在 core 轴路径）。该两处在 Shell 分支 commit `577b336d8e` 已由 `#ifndef ARMSX3_NO_REMOTE_PLAY` 保护（Main 协调，待整合）。
- `bash tools/deps/manifests/verify-pins.sh`（lead 树）：`OK=78 FAIL=0 WARN=1 SKIP=11`，`RESULT: PASS`（唯一 WARN：host 缺 `platforms/android-37`；Shell 分支 compileSdk=36 匹配 host）。
- 实测 `ANDROID_HOME=/home/vgpnk/Android/Sdk bash android/configure.sh`：退出 0（Clang 21.0.0 / CMake 3.30.5 / android-33；`ARMSX3_ENABLE_ZEROFG=OFF`、`ARMSX3_ENABLE_REMOTE_PLAY=OFF`、`USE_VULKAN=ON`、`WITH_LLVM=ON`；Abseil `_deps/absl-src` HEAD `76bb24329e8bf5f39704eb10d21b9a80befa7c81`；FFmpeg 8.1.1 `BUILDINFO` 匹配 SHA512 缓存；`build.ninja` 中 `remote_play` 规则 0 处、`ARMSX3_NO_REMOTE_PLAY` 617 处）。`-DARMSX3_ENABLE_REMOTE_PLAY=ON` 复跑退出 0（remote_play 规则 5 处、宏 0 处）。
- `bash tools/deps/audit/so_audit.sh --root .`：产物不存在，真实输出 `STATUS: BLOCKED`（exit 3）；`--allow-missing` exit 0，无伪造测量。
- wolfSSL：见 `tools/deps/manifests/LICENSES.md` §4.1 与 `tools/deps/audit/NOTICE_INPUTS.md`（commit `3c5eead44904df64e6a5a1f4ebdce377d35a849a`；COPYING GPLv3 正文；LICENSING 例外列表含 `RPCS3` 可选 GPLv2；ARMSX3 作为声明 RPCS3 衍生作品为 documented basis；衍生覆盖范围与最终法律复核为 residual risk；未取得商业许可）。
