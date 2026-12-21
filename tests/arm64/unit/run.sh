#!/usr/bin/env bash
# Host unit tests for the SPU compile-claim protocol and ARM64 trampoline encoders.
#
# Usage: tests/arm64/unit/run.sh
# Header root defaults to <repo>/rpcs3 and can be overridden with SPU_HEADER_ROOT
# (either a directory containing Emu/Cell/... or one containing rpcs3/Emu/Cell/...).
# Build directory defaults to ${TMPDIR:-<repo>/build}/arm64-unit and can be
# overridden with ARM64_UNIT_WORK_DIR.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
HEADER_ROOT="${SPU_HEADER_ROOT:-$ROOT/rpcs3}"

if [[ -f "$HEADER_ROOT/Emu/Cell/SPUCompileClaim.h" && -f "$HEADER_ROOT/Emu/Cell/SPUArm64Trampoline.h" ]]; then
	INCLUDE_DIR="$HEADER_ROOT"
elif [[ -f "$HEADER_ROOT/rpcs3/Emu/Cell/SPUCompileClaim.h" && -f "$HEADER_ROOT/rpcs3/Emu/Cell/SPUArm64Trampoline.h" ]]; then
	INCLUDE_DIR="$HEADER_ROOT/rpcs3"
else
	echo "error: SPU headers not found under '$HEADER_ROOT'" >&2
	echo "       expected Emu/Cell/SPUCompileClaim.h and Emu/Cell/SPUArm64Trampoline.h" >&2
	echo "       (or rpcs3/Emu/Cell/... when SPU_HEADER_ROOT points at a parent directory)" >&2
	exit 1
fi

CXX="${CXX:-g++}"
CXXFLAGS=(-std=c++20 -O2 -Wall -Wextra -pthread)
BUILD_ROOT="${ARM64_UNIT_WORK_DIR:-${TMPDIR:-$ROOT/build}/arm64-unit}"
mkdir -p "$BUILD_ROOT"
BUILD_DIR="$(mktemp -d "$BUILD_ROOT/unit.XXXXXX")"
trap 'rm -rf "$BUILD_DIR"' EXIT

echo "Using SPU headers from $INCLUDE_DIR"

for test_name in test_spu_compile_claim test_spu_arm64_trampoline; do
	"$CXX" "${CXXFLAGS[@]}" -I"$INCLUDE_DIR" "$SCRIPT_DIR/$test_name.cpp" -o "$BUILD_DIR/$test_name"
	timeout 30 "$BUILD_DIR/$test_name"
done

echo "PASS tests/arm64/unit"
