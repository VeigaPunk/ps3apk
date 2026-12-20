# 依赖 closure：必须保留 vs 已关闭/可移除组件

- 依据：`tools/deps/audit/audit-lead.json`（lead 树 commit `2a28d1f598f3d9e7adbd99cbe3d09287d26132d2`，`tower/ps3apk/core`，dirty=False）的 `closure`、`matrix`、`remote_play` 字段；完整 file:line 证据在 `audit-lead.json`。
- 运行：`python3 -B tools/deps/audit/audit.py --root /home/vgpnk/Projects/ps3apk/.tower/worktrees/core --json tools/deps/audit/audit-lead.json --shell-root /home/vgpnk/Projects/ps3apk/.tower/worktrees/shell`

## 1. 必须保留（25 项，`must_keep`）

| key | state | 保留原因 | 首个证据 |
|---|---|---|---|
| vulkan | ON | Vulkan RSX 后端；`USE_VULKAN=ON`，NDK sysroot `libvulkan.so` + 头文件 | android/configure.sh:72 |
| glslang | ON | Vulkan/GL 着色器编译（静态子模块） | android/configure.sh:61 |
| spirv-cross | ON | Android OpenGL ES GLSL ES 转换（`spirv_to_essl`） | 3rdparty/CMakeLists.txt:138 |
| llvm | ON | AArch64 JIT，`WITH_LLVM=ON`/`BUILD_LLVM=ON`/`STATIC_LINK_LLVM=ON`，LLVM 23.1 子模块 | android/configure.sh:82 |
| asmjit | ON | `rpcs3_emu` 链接的上游 3rdparty | 3rdparty/CMakeLists.txt:273 |
| cubeb | ON | 音频后端（静态子模块 + speex） | android/configure.sh:68 |
| oboe | ON | Android 音频后端（Android-only） | 3rdparty/CMakeLists.txt:138 |
| soundtouch | ON | 音频重采样（LGPL-2.1 静态） | 3rdparty/CMakeLists.txt:201 |
| hidapi | ON | 手柄 HID（`armsx3-core` 链接，Android 走 `hidapi::libusb`） | android/configure.sh:67 |
| libusb | ON | USB 手柄（`armsx3-core` 与 `rpcs3_emu` 链接） | android/configure.sh:54 |
| fusion | ON | PS Move AHRS 姿态解算（`armsx3-core` 链接） | 3rdparty/CMakeLists.txt:400 |
| miniupnpc | ON | RPCN/NP UPnP（`rpcs3/Emu/NP/upnp_handler.cpp:69`），与 remote-play 无关 | android/configure.sh:64 |
| wolfssl | ON | curl/RPCN TLS（许可证见 R6/`NOTICE_INPUTS.md`） | android/configure.sh:63 |
| curl | ON | RPCN/sys_net HTTP(S)，静态 + wolfSSL | android/configure.sh:55 |
| protobuf | ON | NP/RPCN (`np2_structs.pb.cc`)；configure 时 FetchContent Abseil pin `76bb243...` | android/configure.sh:62 |
| pugixml | ON | XML 解析（静态子模块） | android/configure.sh:59 |
| yaml-cpp | ON | 补丁配置/`bin_patch` YAML（静态子模块） | 3rdparty/CMakeLists.txt:145 |
| zlib | ON_SYSTEM | `USE_SYSTEM_ZLIB=ON`，链接 NDK sysroot `libz.a`（子模块未用） | android/configure.sh:58 |
| zstd | ON | 压缩（静态子模块） | android/configure.sh:66 |
| libchdr | ON | CHD 光盘镜像解码（子模块源码直接编入 `3rdparty_chdr`） | 3rdparty/CMakeLists.txt:29 |
| libpng | ON | PNG 解码（静态子模块） | android/configure.sh:60 |
| rtmidi | ON | MIDI（静态子模块） | android/configure.sh:65 |
| librashader | ON | 仅编译 MIT 的 `librashader_ld.h`（dlopen 加载外部 `librashader.so`）；外部 checkout pin `87e8a97b...`，缺失则 configure FATAL_ERROR | android/CMakeLists.txt:128 |
| ffmpeg | ON | Android 由 `android/ffmpeg.cmake` + `android/build-ffmpeg.sh` 从 8.1.1 tarball 构建静态库（非 `3rdparty/ffmpeg` 子模块） | CMakeLists.txt:133 |
| mimalloc | ON | `armsx3-core` 的 `operator new/delete`（`static.c` 直接编入） | android/CMakeLists.txt:106 |

另有 lead commit `2a28d1f` 新增的 required-backend gate（`android/CMakeLists.txt:30-39`）强制检查 16 个目标：
`3rdparty_vulkan, 3rdparty_llvm, glslang, spirv-cross-core, spirv-cross-glsl, libcurl_static, wolfssl, libprotobuf, libminiupnpc-static, yaml-cpp, cubeb, oboe, soundtouch, hidapi::libusb, usb-1.0-static, Fusion`（audit `INV-BACKEND-GATE` PASS，FATAL_ERROR 守卫在 `:36`）。

## 2. 已关闭 / 默认不构建 / 可移除（9 项，`closed_or_removable`）

| key | state | effective | 现状与依据 |
|---|---|---|---|
| faudio | OFF | off | `USE_FAUDIO=OFF`（android/configure.sh:75；根默认 ON 被覆盖）；3rdparty 与 Emu 均 `if(USE_FAUDIO)` 保护；子模块 `3rdparty/FAudio` 未初始化 |
| sdl3 | OFF | off | `USE_SDL=OFF` / `USE_SYSTEM_SDL=OFF`；`SDL3_TARGET=3rdparty_dummy_lib`；子模块 `3rdparty/libsdl-org/SDL` 未初始化 |
| openal | STUB | off | Android 走 `WITHOUT_OPENAL=1` INTERFACE 目标（3rdparty/CMakeLists.txt:299-310），只为 `cellMic.h` 暴露 `alc.h` 头文件路径，不链接 OpenAL；`USE_SYSTEM_OPENAL=OFF` |
| opencv | OFF | off | `USE_SYSTEM_OPENCV=OFF` 进入 `3rdparty/opencv/CMakeLists.txt` else 分支：告警并保持 `OPENCV_TARGET=3rdparty_dummy_lib`；子模块未初始化 |
| discord-rpc | OFF | off | `USE_DISCORD_RPC=OFF`（根默认 OFF + configure OFF）；`BUILD_DESKTOP_FRONTEND` 在 Android 强制 OFF；app 侧 Discord Social SDK 为独立可选专有 AAR |
| feralinteractive | STUB | off | `CMAKE_SYSTEM_NAME=Android` 不匹配 `CMAKE_SYSTEM MATCHES "Linux"`；`USE_GAMEMODE=OFF`；仅 INTERFACE；子模块未初始化 |
| 7zip | STUB | off | Android 上 `3rdparty/7zip/CMakeLists.txt` 仅 `add_library(3rdparty_7zip INTERFACE)`，不编译 7zip 源码；子模块 `3rdparty/7zip/7zip` 未初始化（许可 UNKNOWN） |
| zerofg | OFF | off | `option(ARMSX3_ENABLE_ZEROFG ... OFF)`（android/CMakeLists.txt:179）+ configure OFF；仅 no-op adapter `VKZeroFG.cpp`/`VKZeroFGLog.cpp` 编译；FetchContent 全在 `if(ARMSX3_ENABLE_ZEROFG AND ...)` 内（5/5 guarded） |
| remote-play | OFF_INCONSISTENT | off | `option(ARMSX3_ENABLE_REMOTE_PLAY ... OFF)`（android/CMakeLists.txt:284）+ configure OFF；基础 `add_library` 不含 `remote_play.cpp`/`remote_play_upnp.cpp`；VK 引用 92 处已 guard；但 `android/src/armsx3-core.cpp:2625,2642` 仍调用 `remote_play_on_run`（未 guard）→ 需跨范围修复（见下） |

## 3. 未初始化子模块（8 个，均非 Android core 构建所需）

| submodule path | state | needed_by_android_core | 对应矩阵 key |
|---|---|---|---|
| 3rdparty/7zip/7zip | uninitialized | False | （7zip INTERFACE-only） |
| 3rdparty/FAudio | uninitialized | False | faudio (OFF) |
| 3rdparty/discord-rpc/discord-rpc | uninitialized | False | discord-rpc (OFF) |
| 3rdparty/feralinteractive/feralinteractive | uninitialized | False | feralinteractive (STUB) |
| 3rdparty/ffmpeg | uninitialized | False | （Android 用 tarball 脚本，不用该子模块） |
| 3rdparty/libsdl-org/SDL | uninitialized | False | sdl3 (OFF) |
| 3rdparty/opencv/opencv | uninitialized | False | opencv (OFF) |
| 3rdparty/zlib/zlib | uninitialized | False | zlib (ON_SYSTEM，NDK sysroot) |

已初始化并用于 Android core 的关键子模块：`glslang, SPIRV-Cross, llvm, asmjit, cubeb, oboe, SoundTouch, OpenAL(头文件), hidapi, libusb, fusion, miniupnp, wolfssl, curl, protobuf, pugixml, yaml-cpp, zstd, libchdr, libpng, rtmidi, mimalloc`。外部 checkout：`3rdparty/librashader`（存在，非 submodule，pin `87e8a97b50516d997defeaa168173dcd185d4022`）。

## 4. 运行时/外置与跨范围事项

- 运行时外置：`librashader.so`（MPL-2.0，由 app `dlopen`，不在 core 链接）；`libc++_shared.so` 仅 `librashader.so` 需要（`jniLibs/arm64-v8a/README.md:9`；core 与 app JNI 均为 `c++_static`）；WebRTC/`libjingle_peerconnection_so.so` 等为 app 侧 remote play 依赖（当前 app `build.gradle.kts:324` 仍带 `streamWebrtc`）。
- 跨范围 blocker（非 `tools/deps/audit/**` 可修）：
  1. `android/src/armsx3-core.cpp:2625`（`void remote_play_on_run();`）与 `:2642`（`.on_run = [](auto...) { remote_play_on_run(); },`）在 `ARMSX3_ENABLE_REMOTE_PLAY=OFF` 时没有 `ARMSX3_NO_REMOTE_PLAY` 保护 → 符号 `_Z17remote_play_on_runv` 未定义。
  2. `android/configure.sh` 缺少显式 `-DUSE_SYSTEM_FAUDIO=OFF`、`-DUSE_SYSTEM_MVK=OFF`（20 个 `USE_SYSTEM_*` 中仅 pin 18 个；CMake 默认恰为 OFF 但违反 `INV-USE-SYSTEM`）。
  3. `tools/deps/manifests/{deps.json,LICENSES.md,BUILD.md,fetch-required.sh}` 当前缺失（README/CMake 引用），待 DepsManifests 分支合入；`3rdparty/ffmpeg/copyright` 缺失导致 `gen_open_source_licenses.py` 无法重生成 JSON。
