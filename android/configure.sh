#!/usr/bin/env bash
# ARMSX3 Android arm64 configure.
#
# Configures from the REPO ROOT, not from android/ -- upstream RPCS3 assumes
# CMAKE_SOURCE_DIR is the repo root (FindWolfSSL.cmake, FindZLIB.cmake,
# 3rdparty/protobuf, 3rdparty/llvm all build paths off it).
#
# Usage:  android/configure.sh [extra cmake args...]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Android Studio's default SDK location is ~/Android/Sdk on Linux and
# ~/Library/Android/sdk on macOS; honour an exported ANDROID_HOME first.
if [ -z "${ANDROID_HOME:-}" ]; then
  for _sdk in "$HOME/Android/Sdk" "$HOME/Library/Android/sdk"; do
    if [ -d "$_sdk" ]; then ANDROID_HOME="$_sdk"; break; fi
  done
fi
: "${ANDROID_HOME:=$HOME/Android/Sdk}"
# NDK 29 (clang 21), NOT NDK 28.2 (clang 19.0.1).
# Upstream's stated floor is clang-19 and 28.2 sits exactly on it, but clang
# 19.0.1 mis-analyses fmt::throw_exception -- that is a CTAD struct whose
# constructor AND destructor are [[noreturn]], not a function -- so every switch
# default: that ends in it trips -Werror,-Wreturn-type. It killed 4 TUs in
# rpcs3_emu (SPUThread.{h,cpp}, SPULLVMRecompiler.cpp, SPUCommonRecompiler.cpp,
# lv2.cpp) at 2510/3123. Verified: all 4 compile with 0 errors under clang 21.
# Do NOT "fix" this with -Wno-error=return-type; the code is fine, the old
# compiler was not. Other Android ports pin the NDK 29 line for the same reason.
: "${NDK_VERSION:=29.0.14206865}"
: "${CMAKE_VERSION:=3.30.5}"
: "${ANDROID_API:=33}"          # standalone app minSdk and core platform are both API 33
: "${BUILD_DIR:=$ROOT/build-android}"

NDK="$ANDROID_HOME/ndk/$NDK_VERSION"
CM="$ANDROID_HOME/cmake/$CMAKE_VERSION/bin"

[ -d "$NDK" ] || { echo "NDK not found: $NDK" >&2; exit 1; }
[ -x "$CM/cmake" ] || { echo "cmake not found: $CM/cmake" >&2; exit 1; }

exec "$CM/cmake" -S "$ROOT" -B "$BUILD_DIR" -G Ninja \
  -DCMAKE_TOOLCHAIN_FILE="$NDK/build/cmake/android.toolchain.cmake" \
  -DANDROID_ABI=arm64-v8a \
  -DANDROID_PLATFORM="android-$ANDROID_API" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_MAKE_PROGRAM="$CM/ninja" \
  `# wrong-for-cross-compile upstream defaults` \
  -DUSE_NATIVE_INSTRUCTIONS=OFF \
  -DUSE_SDL=OFF \
  -DUSE_SYSTEM_SDL=OFF \
  -DUSE_GAMEMODE=OFF \
  `# pinned dependency closure: bundled 3rdparty submodules, never host or pkg-config copies` \
  `# (only zlib comes from the NDK sysroot). Do not let a developer machine's installed libs` \
  `# silently change what is linked.` \
  -DUSE_SYSTEM_LIBUSB=OFF \
  -DUSE_SYSTEM_CURL=OFF \
  -DUSE_SYSTEM_OPENCV=OFF \
  -DUSE_SYSTEM_FFMPEG=OFF \
  -DUSE_SYSTEM_ZLIB=ON \
  -DUSE_SYSTEM_PUGIXML=OFF \
  -DUSE_SYSTEM_LIBPNG=OFF \
  -DUSE_SYSTEM_GLSLANG=OFF \
  -DUSE_SYSTEM_PROTOBUF=OFF \
  -DUSE_SYSTEM_WOLFSSL=OFF \
  -DUSE_SYSTEM_MINIUPNPC=OFF \
  -DUSE_SYSTEM_RTMIDI=OFF \
  -DUSE_SYSTEM_ZSTD=OFF \
  -DUSE_SYSTEM_HIDAPI=OFF \
  -DUSE_SYSTEM_CUBEB=OFF \
  -DUSE_SYSTEM_VULKAN_MEMORY_ALLOCATOR=OFF \
  -DUSE_SYSTEM_OPENAL=OFF \
  -DUSE_SYSTEM_FAUDIO=OFF \
  -DUSE_SYSTEM_MVK=OFF \
  `# unused on Android (zstd legacy frames/dictbuilder, pugixml XPath for trophy/clan XML)` \
  -DZSTD_LEGACY_SUPPORT=OFF \
  -DZSTD_BUILD_DICTBUILDER=OFF \
  -DPUGIXML_NO_XPATH=ON \
  `# required backends: Vulkan RSX, LLVM JIT, RPCN/sys_net, audio and pad support` \
  -DUSE_VULKAN=ON \
  `# desktop-only features` \
  -DUSE_DISCORD_RPC=OFF \
  -DUSE_FAUDIO=OFF \
  -DUSE_LIBEVDEV=OFF \
  `# optional features; OFF means no external ZeroFG FetchContent at configure time and no` \
  `# remote-play capture/UPnP code in the core` \
  -DARMSX3_ENABLE_ZEROFG=OFF \
  -DARMSX3_ENABLE_REMOTE_PLAY=OFF \
  `# LLVM 23 from the pinned submodule, statically linked` \
  -DWITH_LLVM=ON \
  -DBUILD_LLVM=ON \
  -DSTATIC_LINK_LLVM=ON \
  `# LTO off for bring-up: large link RAM/disk cost, no benefit while iterating` \
  -DUSE_LTO=OFF \
  -DASMJIT_NO_SHM_OPEN=ON \
  "$@"
