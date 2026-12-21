#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
#
# Build icache_probe.c with the Android NDK for arm64 and run it on an attached device.
# Works on a physical ARM64 device and on the x86_64 emulator's NDK ARM64 translation layer.
#
# Environment:
#   ANDROID_SERIAL   target adb serial (default: first online device)
#   ANDROID_NDK_HOME NDK root (default: $ANDROID_HOME/ndk/29.0.14206865, then newest installed)
#   ANDROID_HOME     SDK root (default: $HOME/Android/Sdk)
#   ICACHE_API       Android API level (default: 29)
#   ICACHE_ROUNDS    publication rounds per phase (default: 256)
#   ICACHE_WORK_DIR  build directory (default: ${TMPDIR:-<repo>/build}/arm64-integration)
#   ADB              adb binary (default: adb, then $ANDROID_HOME/platform-tools/adb)
#
# Exit: 0 probe passed, 1 probe failed, 77 BLOCKED (no NDK or no adb device), 2 setup error.

set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
SRC="${SCRIPT_DIR}/icache_probe.c"
WORK_DIR="${ICACHE_WORK_DIR:-${TMPDIR:-$ROOT_DIR/build}/arm64-integration}"
ROUNDS="${ICACHE_ROUNDS:-256}"
API="${ICACHE_API:-29}"

pick_ndk() {
	if [[ -n "${ANDROID_NDK_HOME:-}" && -x "${ANDROID_NDK_HOME}/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android${API}-clang" ]]; then
		echo "${ANDROID_NDK_HOME}"
		return 0
	fi
	local sdk="${ANDROID_HOME:-$HOME/Android/Sdk}"
	local candidate="${sdk}/ndk/29.0.14206865"
	if [[ -x "${candidate}/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android${API}-clang" ]]; then
		echo "${candidate}"
		return 0
	fi
	if [[ -d "${sdk}/ndk" ]]; then
		for d in "${sdk}"/ndk/*; do
			if [[ -x "${d}/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android${API}-clang" ]]; then
				echo "${d}"
				return 0
			fi
		done
	fi
	return 1
}

pick_adb() {
	if [[ -n "${ADB:-}" && -x "${ADB}" ]]; then
		echo "${ADB}"
		return 0
	fi
	if command -v adb >/dev/null 2>&1; then
		command -v adb
		return 0
	fi
	local sdk="${ANDROID_HOME:-$HOME/Android/Sdk}"
	if [[ -x "${sdk}/platform-tools/adb" ]]; then
		echo "${sdk}/platform-tools/adb"
		return 0
	fi
	return 1
}

NDK="$(pick_ndk)" || { echo "BLOCKED: Android NDK with arm64 clang not found"; exit 77; }
ADB_BIN="$(pick_adb)" || { echo "BLOCKED: adb not found"; exit 77; }

CC="${NDK}/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android${API}-clang"
if [[ ! -x "${CC}" ]]; then
	echo "ERROR: NDK compiler missing: ${CC}" >&2
	exit 2
fi

mkdir -p "${WORK_DIR}"
BIN="${WORK_DIR}/icache_probe"

"${CC}" -O2 -Wall -Wextra -pthread -o "${BIN}" "${SRC}" || exit 2

SERIAL="${ANDROID_SERIAL:-}"
if [[ -z "${SERIAL}" ]]; then
	SERIAL="$("${ADB_BIN}" devices 2>/dev/null | awk 'NR>1 && $2=="device" {print $1; exit}')"
fi
if [[ -z "${SERIAL}" ]]; then
	echo "BLOCKED: no online adb device (attach physical arm64 device or start an emulator)"
	exit 77
fi

REMOTE="/data/local/tmp/ps3apk_icache_probe"
if ! "${ADB_BIN}" -s "${SERIAL}" push "${BIN}" "${REMOTE}" >/dev/null 2>&1; then
	echo "ERROR: adb push to ${SERIAL} failed" >&2
	exit 2
fi

OUT="$("${ADB_BIN}" -s "${SERIAL}" shell "chmod 755 ${REMOTE} && ${REMOTE} ${ROUNDS}; echo __PS3APK_RC=\$?" 2>&1)"
RC_LINE="$(printf '%s\n' "${OUT}" | grep -o '__PS3APK_RC=[0-9]*' | tail -n1)"
RC="${RC_LINE#__PS3APK_RC=}"
"${ADB_BIN}" -s "${SERIAL}" shell "rm -f ${REMOTE}" >/dev/null 2>&1 || true

printf '%s\n' "${OUT}" | grep -v '__PS3APK_RC='

if [[ -z "${RC}" ]]; then
	echo "ERROR: probe produced no exit status on ${SERIAL}" >&2
	exit 2
fi
if [[ "${RC}" != "0" ]]; then
	echo "ICACHE_PROBE_DEVICE serial=${SERIAL} result=FAIL rc=${RC}"
	exit 1
fi
echo "ICACHE_PROBE_DEVICE serial=${SERIAL} result=PASS"
exit 0
