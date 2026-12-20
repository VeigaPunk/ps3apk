#!/usr/bin/env bash
# ARMSX3 Android arm64 core shared-library audit (symbols / sizes / dependencies).
#
# Default artifact: <root>/build-android/android/libarmsx3-core.so
# Prefers the NDK 29 llvm-readelf / llvm-nm / llvm-objdump, falls back to host
# readelf / nm / objdump. Static ELF inspection only; never builds or runs the core.
#
# Exit codes:
#   0  all checks passed (or artifact missing with --allow-missing)
#   1  audit findings (forbidden/unknown NEEDED, RPATH/RUNPATH, exec GNU_STACK,
#      PGO recording counters, remote-play/ZeroFG contract mismatch, ...)
#   2  usage error
#   3  BLOCKED: libarmsx3-core.so not found (no measurements printed)
#   4  BLOCKED: missing ELF tools or unreadable/non-ELF artifact
#
# Usage:
#   tools/deps/audit/so_audit.sh [--root DIR] [--so PATH] [--json PATH]
#                                [--allow-missing] [--ndk-version VER]

set -u
set -o pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
SO_PATH=""
JSON_PATH=""
ALLOW_MISSING=0
NDK_VERSION="${NDK_VERSION:-29.0.14206865}"

usage() {
  cat <<'EOF'
Usage: so_audit.sh [options]

  --root DIR          repository root (default: auto-detected from script path)
  --so PATH           ELF to audit (default: <root>/build-android/android/libarmsx3-core.so)
  --json PATH         write a machine-readable JSON report
  --allow-missing     exit 0 instead of 3 when the artifact does not exist
  --ndk-version VER   NDK version under $ANDROID_HOME/ndk (default: 29.0.14206865)
  -h, --help          show this help

Exit codes: 0 pass; 1 findings; 2 usage; 3 artifact missing (BLOCKED);
            4 missing tools or unreadable ELF (BLOCKED).
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --root) ROOT="${2:-}"; shift 2 ;;
    --so) SO_PATH="${2:-}"; shift 2 ;;
    --json) JSON_PATH="${2:-}"; shift 2 ;;
    --allow-missing) ALLOW_MISSING=1; shift ;;
    --ndk-version) NDK_VERSION="${2:-}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "error: unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

if [ -z "$SO_PATH" ]; then
  SO_PATH="$ROOT/build-android/android/libarmsx3-core.so"
fi

ANDROID_HOME="${ANDROID_HOME:-$HOME/Android/Sdk}"

json_escape() {
  printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' | tr '\n\r' '  '
}

# JSON builders (lines "id|status|detail" / "name|status|reason").
CHECK_LINES=()
NEEDED_LINES=()
SECTION_LINES=()
CHECK_FAILS=0
CHECK_WARNS=0

add_check() {
  local id="$1" status="$2" detail="$3"
  CHECK_LINES+=("${id}|${status}|${detail}")
  case "$status" in
    FAIL) CHECK_FAILS=$((CHECK_FAILS + 1)) ;;
    WARN) CHECK_WARNS=$((CHECK_WARNS + 1)) ;;
  esac
  printf '[%-4s] %-24s %s\n' "$status" "$id" "$detail"
}

add_needed() {
  local name="$1" status="$2" reason="$3"
  NEEDED_LINES+=("${name}|${status}|${reason}")
  printf '  NEEDED %-28s %-9s %s\n' "$name" "$status" "$reason"
}

write_blocked_json() {
  local status="$1" detail="$2" code="$3"
  [ -n "$JSON_PATH" ] || return 0
  mkdir -p "$(dirname "$JSON_PATH")" 2>/dev/null || true
  {
    printf '{\n'
    printf '  "schema": "armsx3-so-audit/1",\n'
    printf '  "status": "%s",\n' "$status"
    printf '  "artifact": "%s",\n' "$(json_escape "$SO_PATH")"
    printf '  "detail": "%s",\n' "$(json_escape "$detail")"
    printf '  "exit_code": %s\n' "$code"
    printf '}\n'
  } > "$JSON_PATH"
}

if [ ! -e "$SO_PATH" ]; then
  CODE=3
  [ "$ALLOW_MISSING" -eq 1 ] && CODE=0
  {
    echo "ARMSX3 core .so audit"
    echo "======================"
    echo "artifact: $SO_PATH"
    echo "STATUS: BLOCKED"
    echo "BLOCKED: artifact not found: $SO_PATH"
    echo "reason: no build artifact in tree; static ELF audit not run, no measurements fabricated."
    echo "hint: build with 'bash android/configure.sh && ninja -C build-android android/libarmsx3-core.so',"
    echo "      or pass --so PATH; --allow-missing makes this exit 0."
    echo "exit_code: $CODE"
  }
  write_blocked_json "BLOCKED" "artifact not found: $SO_PATH" "$CODE"
  exit "$CODE"
fi

if [ ! -r "$SO_PATH" ] || [ ! -s "$SO_PATH" ]; then
  {
    echo "ARMSX3 core .so audit"
    echo "======================"
    echo "artifact: $SO_PATH"
    echo "STATUS: BLOCKED"
    echo "BLOCKED: artifact is not readable or is empty: $SO_PATH"
    echo "exit_code: 4"
  }
  write_blocked_json "BLOCKED" "artifact unreadable or empty: $SO_PATH" 4
  exit 4
fi

# --- Tool selection: NDK llvm-* first, host binutils fallback -----------------
find_ndk_bin() {
  local d
  for d in "$ANDROID_HOME/ndk/$NDK_VERSION"/toolchains/llvm/prebuilt/*/bin; do
    if [ -x "$d/llvm-readelf" ] && [ -x "$d/llvm-nm" ]; then
      printf '%s\n' "$d"
      return 0
    fi
  done
  return 1
}

TOOLCHAIN=""
OBJDUMP=""
if NDK_BIN="$(find_ndk_bin)"; then
  READELF="$NDK_BIN/llvm-readelf"
  NM="$NDK_BIN/llvm-nm"
  OBJDUMP="$NDK_BIN/llvm-objdump"
  TOOLCHAIN="NDK $NDK_VERSION ($NDK_BIN)"
else
  READELF="$(command -v readelf || true)"
  NM="$(command -v nm || true)"
  OBJDUMP="$(command -v objdump || true)"
  if [ -z "$READELF" ] || [ -z "$NM" ]; then
    {
      echo "ARMSX3 core .so audit"
      echo "======================"
      echo "artifact: $SO_PATH"
      echo "STATUS: BLOCKED"
      echo "BLOCKED: no usable readelf/nm (NDK llvm-* under $ANDROID_HOME/ndk/$NDK_VERSION and host binutils both unavailable)"
      echo "exit_code: 4"
    }
    write_blocked_json "BLOCKED" "no readelf/nm tools available" 4
    exit 4
  fi
  TOOLCHAIN="host binutils ($READELF, $NM)"
fi

if [ -n "${ANDROID_HOME:-}" ] && [ -n "${OBJDUMP:-}" ]; then
  :
fi

HDR_OUT="$("$READELF" -h "$SO_PATH" 2>&1)"
if [ $? -ne 0 ] || ! printf '%s\n' "$HDR_OUT" | grep -q '^ELF Header:'; then
  {
    echo "ARMSX3 core .so audit"
    echo "======================"
    echo "artifact: $SO_PATH"
    echo "toolchain: $TOOLCHAIN"
    echo "STATUS: BLOCKED"
    echo "BLOCKED: not a readable ELF file ($READELF -h failed)"
    echo "exit_code: 4"
  }
  write_blocked_json "BLOCKED" "not a readable ELF file: $SO_PATH" 4
  exit 4
fi

file_size="$(stat -c '%s' "$SO_PATH" 2>/dev/null || echo 0)"
elf_class="$(printf '%s\n' "$HDR_OUT" | sed -n 's/^[[:space:]]*Class:[[:space:]]*//p' | head -1)"
elf_machine="$(printf '%s\n' "$HDR_OUT" | sed -n 's/^[[:space:]]*Machine:[[:space:]]*//p' | head -1)"

echo "ARMSX3 core .so audit"
echo "======================"
echo "artifact:  $SO_PATH"
echo "toolchain: $TOOLCHAIN"
echo "file_size: $file_size bytes"
echo "elf:       class=${elf_class:-unknown} machine=${elf_machine:-unknown}"

if printf '%s\n' "$elf_machine" | grep -qi 'AArch64'; then
  add_check "ELF_ARCH" "PASS" "ELF64 AArch64 (arm64-v8a) as expected"
else
  add_check "ELF_ARCH" "WARN" "machine is '${elf_machine:-unknown}', not AArch64 (dry-run / non-core ELF?)"
fi

# --- Dynamic section: NEEDED / RPATH / RUNPATH / SONAME / BIND_NOW -----------
DYN_OUT="$("$READELF" -d "$SO_PATH" 2>/dev/null || true)"
NEEDED_LIST="$(printf '%s\n' "$DYN_OUT" | sed -n 's/.*(NEEDED).*Shared library: \[\(.*\)\].*/\1/p' | sort -u)"
SONAME="$(printf '%s\n' "$DYN_OUT" | sed -n 's/.*(SONAME).*Library soname: \[\(.*\)\].*/\1/p' | head -1)"
RPATH_LINES="$(printf '%s\n' "$DYN_OUT" | grep -E '\((RPATH|RUNPATH)\)' || true)"

echo
echo "NEEDED libraries (whitelist / forbidden audit):"
if [ -z "$NEEDED_LIST" ]; then
  echo "  (none)"
  add_check "NEEDED_EMPTY" "WARN" "no DT_NEEDED entries found"
fi

while IFS= read -r lib; do
  [ -n "$lib" ] || continue
  case "$lib" in
    libc.so|libm.so|libdl.so|liblog.so|libandroid.so|libaaudio.so|libOpenSLES.so|libvulkan.so|libz.so|libnativewindow.so|libmediandk.so|libcamera2ndk.so|libjnigraphics.so|librt.so|libstdc++.so|libsync.so|libamidi.so)
      add_needed "$lib" "ALLOWED" "Android platform/bionic library (NDK sysroot)"
      ;;
    libGLESv2.so|libGLESv3.so|libEGL.so)
      add_needed "$lib" "FORBIDDEN" "must be dlopen()ed: rpcs3/Emu/RSX/GL/OpenGL_ES.cpp:1408/1420-1423 (custom driver/ANGLE)"
      ;;
    libOpenAL.so|libopenal.so*)
      add_needed "$lib" "FORBIDDEN" "OpenAL disabled on Android: 3rdparty/CMakeLists.txt:299-310 WITHOUT_OPENAL=1"
      ;;
    libSDL3.so*|libSDL2*.so*)
      add_needed "$lib" "FORBIDDEN" "USE_SDL=OFF: 3rdparty/CMakeLists.txt:277-296, android/configure.sh -DUSE_SDL=OFF"
      ;;
    *discord*)
      add_needed "$lib" "FORBIDDEN" "USE_DISCORD_RPC=OFF; app-side Discord SDK is optional/proprietary"
      ;;
    libc++_shared.so)
      add_needed "$lib" "FORBIDDEN" "core expected c++_static (NDK 29 toolchain default; app/build.gradle.kts:74,80; jniLibs README:9); libc++_shared.so belongs to external librashader.so"
      ;;
    libavcodec.so*|libavformat.so*|libavutil.so*|libswscale.so*|libswresample.so*)
      add_needed "$lib" "FORBIDDEN" "FFmpeg is linked statically via android/ffmpeg.cmake imported .a libraries"
      ;;
    libwolfssl.so*|libcurl.so*|libprotobuf.so*|libminiupnpc.so*|libcubeb.so*|libyaml-cpp.so*|libpng*.so*|libzstd.so*|libglslang*.so*|libSPIRV*.so*|libhidapi*.so*|libusb-1.0.so*|libchdr*.so*|libmimalloc*.so*)
      add_needed "$lib" "FORBIDDEN" "3rdparty dependency should be static (USE_SYSTEM_*=OFF in configure.sh)"
      ;;
    *)
      add_needed "$lib" "UNKNOWN" "not on whitelist or forbidden list; inspect before shipping"
      ;;
  esac
done <<< "$NEEDED_LIST"

FORBIDDEN_NEEDED=0
UNKNOWN_NEEDED=0
while IFS='|' read -r n s r; do
  case "$s" in
    FORBIDDEN) FORBIDDEN_NEEDED=$((FORBIDDEN_NEEDED + 1)) ;;
    UNKNOWN) UNKNOWN_NEEDED=$((UNKNOWN_NEEDED + 1)) ;;
  esac
done <<< "$(printf '%s\n' "${NEEDED_LINES[@]:-}")"

if [ "$FORBIDDEN_NEEDED" -gt 0 ] || [ "$UNKNOWN_NEEDED" -gt 0 ]; then
  add_check "NEEDED_AUDIT" "FAIL" "${FORBIDDEN_NEEDED} forbidden / ${UNKNOWN_NEEDED} unknown DT_NEEDED entries"
else
  add_check "NEEDED_AUDIT" "PASS" "all DT_NEEDED entries are allowed platform libraries"
fi

if [ -n "$RPATH_LINES" ]; then
  add_check "RPATH_RUNPATH" "FAIL" "$(printf '%s' "$RPATH_LINES" | tr '\n' ' ')"
else
  add_check "RPATH_RUNPATH" "PASS" "no DT_RPATH / DT_RUNPATH entries"
fi

if [ -n "$SONAME" ]; then
  add_check "SONAME" "INFO" "SONAME=$SONAME"
  if [ "$SONAME" != "libarmsx3-core.so" ]; then
    add_check "SONAME_MATCH" "WARN" "expected libarmsx3-core.so, got $SONAME"
  fi
else
  add_check "SONAME" "WARN" "no DT_SONAME entry"
fi

# --- Section table: sizes and totals -----------------------------------------
SEC_TSV="$("$READELF" -S -W "$SO_PATH" 2>/dev/null | awk '
  function hex2dec(h,   i, c, v, val) {
    sub(/^0[xX]/, "", h); h = tolower(h); val = 0
    for (i = 1; i <= length(h); i++) {
      c = substr(h, i, 1)
      v = index("0123456789abcdef", c) - 1
      if (v < 0) return -1
      val = val * 16 + v
    }
    return val
  }
  /^[[:space:]]*\[[[:space:]]*[0-9]+\]/ {
    line = $0
    sub(/^[[:space:]]*\[[[:space:]]*[0-9]+\][[:space:]]*/, "", line)
    n = split(line, a, /[[:space:]]+/)
    if (n >= 5 && a[1] != "" && a[5] ~ /^[0-9a-fA-F]+$/) {
      printf "%d\t%s\t%s\n", hex2dec(a[5]), a[1], a[2]
    }
  }')"

TOTAL_SECTION_BYTES="$(printf '%s\n' "$SEC_TSV" | awk -F '\t' 'NF==3 {s += $1} END {printf "%d", s+0}')"
echo
echo "Sections (top 15 by size, total section bytes=$TOTAL_SECTION_BYTES, file_size=$file_size):"
printf '%s\n' "$SEC_TSV" | sort -nr -k1,1 | head -15 | while IFS=$'\t' read -r sz nm ty; do
  [ -n "${nm:-}" ] || continue
  printf '  %12s  %-24s %s\n' "$sz" "$nm" "$ty"
done

echo
echo "Section names present (selected):"
SECTION_NAMES="$(printf '%s\n' "$SEC_TSV" | awk -F '\t' 'NF==3 {print $2}' | sort)"
for want in .text .rodata .data .bss .rela.dyn .dynsym .dynstr .symtab .strtab __llvm_prf_cnts __llvm_prf_data __llvm_prf_names; do
  if printf '%s\n' "$SECTION_NAMES" | grep -qx "$want"; then
    sz="$(printf '%s\n' "$SEC_TSV" | awk -F '\t' -v n="$want" '$2==n {print $1; exit}')"
    printf '  %-20s size=%s\n' "$want" "$sz"
    SECTION_LINES+=("${want}|${sz}")
  fi
done

# --- Program headers: GNU_STACK, GNU_RELRO, LOAD totals ----------------------
PHDR_OUT="$("$READELF" -l -W "$SO_PATH" 2>/dev/null || true)"
STACK_LINE="$(printf '%s\n' "$PHDR_OUT" | awk '$1=="GNU_STACK" {print; exit}')"
STACK_FLAGS="$(printf '%s\n' "$STACK_LINE" | awk '$1=="GNU_STACK" {print $7}')"

if [ -z "$STACK_LINE" ]; then
  add_check "GNU_STACK" "WARN" "no PT_GNU_STACK program header found"
elif printf '%s' "$STACK_FLAGS" | grep -q 'E'; then
  add_check "GNU_STACK" "FAIL" "executable stack: $(printf '%s' "$STACK_LINE" | tr -s ' ')"
else
  add_check "GNU_STACK" "PASS" "non-executable stack (flags=${STACK_FLAGS:-none})"
fi

RELRO_LINE="$(printf '%s\n' "$PHDR_OUT" | awk '$1=="GNU_RELRO" {print; exit}')"
HAS_BIND_NOW=0
if printf '%s\n' "$DYN_OUT" | grep -qE '\(BIND_NOW\)'; then HAS_BIND_NOW=1; fi
if printf '%s\n' "$DYN_OUT" | grep -qE '\(FLAGS_1\).*\bNOW\b'; then HAS_BIND_NOW=1; fi
if printf '%s\n' "$DYN_OUT" | grep -qE '\(FLAGS\).*BIND_NOW'; then HAS_BIND_NOW=1; fi
if [ -n "$RELRO_LINE" ] && [ "$HAS_BIND_NOW" -eq 1 ]; then
  add_check "RELRO" "PASS" "full RELRO (GNU_RELRO + BIND_NOW)"
elif [ -n "$RELRO_LINE" ]; then
  add_check "RELRO" "WARN" "partial RELRO (GNU_RELRO without BIND_NOW)"
else
  add_check "RELRO" "WARN" "no GNU_RELRO segment"
fi

LOAD_TOTALS="$(printf '%s\n' "$PHDR_OUT" | awk '
  function hex2dec(h,   i, c, v, val) {
    sub(/^0[xX]/, "", h); h = tolower(h); val = 0
    for (i = 1; i <= length(h); i++) {
      c = substr(h, i, 1)
      v = index("0123456789abcdef", c) - 1
      if (v < 0) return -1
      val = val * 16 + v
    }
    return val
  }
  $1=="LOAD" { fs += hex2dec($5); ms += hex2dec($6); n++ }
  END { printf "%d %d %d", fs+0, ms+0, n+0 }')"
read -r LOAD_FILESZ LOAD_MEMSZ LOAD_COUNT <<< "$LOAD_TOTALS"
add_check "LOAD_SEGMENTS" "INFO" "count=${LOAD_COUNT} file_bytes=${LOAD_FILESZ} mem_bytes=${LOAD_MEMSZ}"

# --- Symbols: exported / undefined -------------------------------------------
NM_DYN="$("$NM" -D "$SO_PATH" 2>/dev/null || true)"
NM_DEF="$(printf '%s\n' "$NM_DYN" | awk '$1 != "U" && $1 != "u" && NF >= 2 {print}' | wc -l | tr -d ' ')"
NM_UNDEF="$(printf '%s\n' "$NM_DYN" | awk '$1 == "U" || $1 == "u" {n++} END {print n+0}')"
NM_WEAK_UNDEF="$(printf '%s\n' "$NM_DYN" | awk '$1 == "w" || $1 == "v" {n++} END {print n+0}')"
NM_UNDEF_DEFINED="$(printf '%s\n' "$NM_DYN" | awk '
  $1 ~ /^[0-9a-fA-F]+$/ && $2 ~ /^[A-Za-z]$/ {d++}
  $1 == "U" || $1 == "u" {u++}
  $1 == "w" || $1 == "v" {w++}
  END {printf "%d %d %d", d+0, u+0, w+0}')"
read -r DYN_DEFINED DYN_UNDEF DYN_WEAK_UNDEF <<< "$NM_UNDEF_DEFINED"
# Prefer the simpler defined count if the pattern above found none (e.g. odd nm format).
if [ "${DYN_DEFINED:-0}" -eq 0 ] && [ "${NM_DEF:-0}" -gt 0 ] 2>/dev/null; then
  DYN_DEFINED="$NM_DEF"
fi

NM_ALL="$("$NM" "$SO_PATH" 2>/dev/null || true)"
if [ -n "$NM_ALL" ]; then
  ALL_SYMS="$(printf '%s\n' "$NM_ALL" | awk 'NF >= 2 && ($1 == "U" || $1 == "u" || $1 == "w" || $1 == "v" || $1 ~ /^[0-9a-fA-F]+$/) {n++} END {print n+0}')"
  add_check "SYMBOLS" "INFO" "dynamic: exported=${DYN_DEFINED} undefined=${DYN_UNDEF} weak_undefined=${DYN_WEAK_UNDEF}; full symtab lines=${ALL_SYMS}"
else
  ALL_SYMS=0
  add_check "SYMBOLS" "INFO" "dynamic: exported=${DYN_DEFINED} undefined=${DYN_UNDEF} weak_undefined=${DYN_WEAK_UNDEF} (no static symtab)"
fi

# --- PGO recording build? ----------------------------------------------------
PGO_PRESENT=0
if printf '%s\n' "$SEC_TSV" | awk -F '\t' '$2=="__llvm_prf_cnts"{f=1} END{exit(f?0:1)}'; then
  PGO_PRESENT=1
fi
if [ "$PGO_PRESENT" -eq 1 ]; then
  add_check "PGO_PRF_CNTS" "FAIL" "__llvm_prf_cnts present: PGO recording build (ARMSX3_PGO=generate); reject for release (see android/build-play-aab.sh and android/build-variants.sh guards)"
else
  add_check "PGO_PRF_CNTS" "PASS" "no __llvm_prf_cnts section (not a PGO recording build)"
fi

# --- Configure hints (optional cache) ----------------------------------------
CACHE="${ROOT}/build-android/CMakeCache.txt"
cfg_cache_bool() {
  local key="$1" def="$2"
  if [ -f "$CACHE" ]; then
    local v
    v="$(sed -n "s/^${key}:BOOL=//p" "$CACHE" | head -1)"
    if [ -n "$v" ]; then printf '%s\n' "$v"; return 0; fi
  fi
  printf '%s\n' "$def"
}
ZEROFG_CFG="$(cfg_cache_bool ARMSX3_ENABLE_ZEROFG OFF)"
REMOTE_CFG="$(cfg_cache_bool ARMSX3_ENABLE_REMOTE_PLAY OFF)"

# --- ZeroFG / remote-play symbols --------------------------------------------
# Use full nm when available (unstripped core), plus dynamic nm; keep lines unique.
SYM_POOL="$(printf '%s\n%s\n' "$NM_ALL" "$NM_DYN" | awk 'NF >= 2 {print}' | sort -u)"

symbol_matches() {
  printf '%s\n' "$SYM_POOL" | grep -iE "$1" || true
}

is_undef_line() {
  printf '%s\n' "$1" | awk '$1 == "U" || $1 == "u" || $1 == "w" || $1 == "v" {exit 0} {exit 1}'
}

ZEROFG_ALL="$(symbol_matches 'VKZeroFG|zerofg')"
ZEROFG_COUNT="$(printf '%s\n' "$ZEROFG_ALL" | awk 'NF>=2 {n++} END{print n+0}')"
ZEROFG_ADAPTER_COUNT="$(printf '%s\n' "$ZEROFG_ALL" | grep -c 'VKZeroFG' || true)"
ZEROFG_ENGINE_COUNT="$(printf '%s\n' "$ZEROFG_ALL" | grep -vi 'VKZeroFG' | grep -c 'zerofg' || true)"
ZEROFG_UNDEF_COUNT="$(printf '%s\n' "$ZEROFG_ALL" | awk '$1 == "U" || $1 == "u" || $1 == "w" || $1 == "v" {n++} END {print n+0}')"

REMOTE_ALL="$(symbol_matches 'remote_play|_armsx3_remotePlay|remote_capture')"
REMOTE_DEF_COUNT="$(printf '%s\n' "$REMOTE_ALL" | awk '$1 != "U" && $1 != "u" && $1 != "w" && $1 != "v" && NF >= 2 {n++} END {print n+0}')"
REMOTE_UNDEF_COUNT="$(printf '%s\n' "$REMOTE_ALL" | awk '$1 == "U" || $1 == "u" || $1 == "w" || $1 == "v" {n++} END {print n+0}')"
REMOTE_ON_RUN_UNDEF="$(printf '%s\n' "$REMOTE_ALL" | awk '($1 == "U" || $1 == "u" || $1 == "w" || $1 == "v") && $0 ~ /remote_play_on_run/ {n++} END {print n+0}')"
REMOTE_ON_RUN_DEF="$(printf '%s\n' "$REMOTE_ALL" | awk '($1 != "U" && $1 != "u" && $1 != "w" && $1 != "v") && $0 ~ /remote_play_on_run/ {n++} END {print n+0}')"
REMOTE_JNI_DEF="$(printf '%s\n' "$REMOTE_ALL" | awk '($1 != "U" && $1 != "u" && $1 != "w" && $1 != "v") && $0 ~ /_armsx3_remotePlay/ {n++} END {print n+0}')"

echo
echo "ZeroFG symbols (configured ARMSX3_ENABLE_ZEROFG=${ZEROFG_CFG} from cache or default OFF):"
echo "  total matches=${ZEROFG_COUNT} adapter(VKZeroFG)=${ZEROFG_ADAPTER_COUNT} engine(zerofg, non-VKZeroFG)=${ZEROFG_ENGINE_COUNT} undefined=${ZEROFG_UNDEF_COUNT}"
if [ -n "$ZEROFG_ALL" ]; then
  printf '%s\n' "$ZEROFG_ALL" | head -5 | while IFS= read -r l; do echo "    $l"; done
fi
if [ "$ZEROFG_CFG" != "ON" ] && [ "$ZEROFG_ENGINE_COUNT" -gt 0 ]; then
  add_check "ZEROFG_SYMBOLS" "WARN" "ZeroFG engine symbols present although ARMSX3_ENABLE_ZEROFG=${ZEROFG_CFG}"
elif [ "$ZEROFG_ADAPTER_COUNT" -eq 0 ]; then
  add_check "ZEROFG_SYMBOLS" "WARN" "no VKZeroFG adapter symbols found (adapter is normally always compiled; LTO/strip?)"
else
  add_check "ZEROFG_SYMBOLS" "PASS" "adapter=${ZEROFG_ADAPTER_COUNT} engine=${ZEROFG_ENGINE_COUNT} (expected: adapter no-op stub, no engine when OFF)"
fi

echo
echo "Remote-play symbols (configured ARMSX3_ENABLE_REMOTE_PLAY=${REMOTE_CFG} from cache or default OFF):"
echo "  defined=${REMOTE_DEF_COUNT} undefined=${REMOTE_UNDEF_COUNT} remote_play_on_run defined=${REMOTE_ON_RUN_DEF} undefined=${REMOTE_ON_RUN_UNDEF} _armsx3_remotePlay defined=${REMOTE_JNI_DEF}"
if [ -n "$REMOTE_ALL" ]; then
  printf '%s\n' "$REMOTE_ALL" | head -8 | while IFS= read -r l; do echo "    $l"; done
fi
if [ "$REMOTE_CFG" != "ON" ]; then
  if [ "$REMOTE_ON_RUN_UNDEF" -gt 0 ]; then
    add_check "REMOTE_PLAY_SYMBOLS" "FAIL" "remote_play_on_run is undefined in an OFF build (unguarded reference; android/src/armsx3-core.cpp:2625/2642)"
  elif [ "$REMOTE_DEF_COUNT" -gt 0 ]; then
    add_check "REMOTE_PLAY_SYMBOLS" "FAIL" "remote-play symbols defined although ARMSX3_ENABLE_REMOTE_PLAY=${REMOTE_CFG}"
  else
    add_check "REMOTE_PLAY_SYMBOLS" "PASS" "no remote-play symbols in OFF build"
  fi
else
  add_check "REMOTE_PLAY_SYMBOLS" "INFO" "ON build: remote-play defined=${REMOTE_DEF_COUNT} JNI=${REMOTE_JNI_DEF} undefined=${REMOTE_UNDEF_COUNT}"
fi

# --- Final status ------------------------------------------------------------
if [ "$CHECK_FAILS" -gt 0 ]; then
  FINAL_STATUS="FAIL"
  EXIT_CODE=1
else
  FINAL_STATUS="PASS"
  EXIT_CODE=0
fi

echo
echo "SUMMARY: status=${FINAL_STATUS} fails=${CHECK_FAILS} warns=${CHECK_WARNS} exit_code=${EXIT_CODE}"

if [ -n "$JSON_PATH" ]; then
  mkdir -p "$(dirname "$JSON_PATH")" 2>/dev/null || true
  {
    printf '{\n'
    printf '  "schema": "armsx3-so-audit/1",\n'
    printf '  "status": "%s",\n' "$FINAL_STATUS"
    printf '  "artifact": "%s",\n' "$(json_escape "$SO_PATH")"
    printf '  "toolchain": "%s",\n' "$(json_escape "$TOOLCHAIN")"
    printf '  "file_size_bytes": %s,\n' "$file_size"
    printf '  "section_total_bytes": %s,\n' "${TOTAL_SECTION_BYTES:-0}"
    printf '  "exported_dynamic_symbols": %s,\n' "${DYN_DEFINED:-0}"
    printf '  "undefined_dynamic_symbols": %s,\n' "${DYN_UNDEF:-0}"
    printf '  "weak_undefined_dynamic_symbols": %s,\n' "${DYN_WEAK_UNDEF:-0}"
    printf '  "rpath_runpath": ['
    FIRST=1
    while IFS= read -r l; do
      [ -n "$l" ] || continue
      [ "$FIRST" -eq 1 ] || printf ', '
      FIRST=0
      printf '"%s"' "$(json_escape "$(printf '%s' "$l" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')")"
    done <<< "$RPATH_LINES"
    printf '],\n'
    printf '  "gnu_stack": "%s",\n' "$(json_escape "${STACK_LINE:-none}")"
    printf '  "relro_full": %s,\n' "$([ -n "$RELRO_LINE" ] && [ "$HAS_BIND_NOW" -eq 1 ] && echo true || echo false)"
    printf '  "pgo_prf_cnts": %s,\n' "$([ "$PGO_PRESENT" -eq 1 ] && echo true || echo false)"
    printf '  "zerofg": {"total": %s, "adapter": %s, "engine": %s, "undefined": %s},\n' \
      "$ZEROFG_COUNT" "$ZEROFG_ADAPTER_COUNT" "$ZEROFG_ENGINE_COUNT" "$ZEROFG_UNDEF_COUNT"
    printf '  "remote_play": {"defined": %s, "undefined": %s, "remote_play_on_run_defined": %s, "remote_play_on_run_undefined": %s, "jni_defined": %s},\n' \
      "$REMOTE_DEF_COUNT" "$REMOTE_UNDEF_COUNT" "$REMOTE_ON_RUN_DEF" "$REMOTE_ON_RUN_UNDEF" "$REMOTE_JNI_DEF"
    printf '  "needed": [\n'
    FIRST=1
    for item in "${NEEDED_LINES[@]:-}"; do
      [ -n "$item" ] || continue
      IFS='|' read -r n s r <<< "$item"
      [ "$FIRST" -eq 1 ] || printf ',\n'
      FIRST=0
      printf '    {"name": "%s", "status": "%s", "reason": "%s"}' \
        "$(json_escape "$n")" "$(json_escape "$s")" "$(json_escape "$r")"
    done
    printf '\n  ],\n'
    printf '  "sections_top": [\n'
    FIRST=1
    while IFS=$'\t' read -r sz nm ty; do
      [ -n "${nm:-}" ] || continue
      [ "$FIRST" -eq 1 ] || printf ',\n'
      FIRST=0
      printf '    {"name": "%s", "type": "%s", "size": %s}' \
        "$(json_escape "$nm")" "$(json_escape "$ty")" "$sz"
    done <<< "$(printf '%s\n' "$SEC_TSV" | sort -nr -k1,1 | head -15)"
    printf '\n  ],\n'
    printf '  "checks": [\n'
    FIRST=1
    for item in "${CHECK_LINES[@]:-}"; do
      [ -n "$item" ] || continue
      IFS='|' read -r id st de <<< "$item"
      [ "$FIRST" -eq 1 ] || printf ',\n'
      FIRST=0
      printf '    {"id": "%s", "status": "%s", "detail": "%s"}' \
        "$(json_escape "$id")" "$(json_escape "$st")" "$(json_escape "$de")"
    done
    printf '\n  ],\n'
    printf '  "exit_code": %s\n' "$EXIT_CODE"
    printf '}\n'
  } > "$JSON_PATH"
fi

exit "$EXIT_CODE"
