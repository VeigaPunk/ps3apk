#!/usr/bin/env bash
# ARMSX3: offline verification that the arm64 core dependency pins and toolchain
# match tools/deps/manifests/deps.json. Never touches the network.
#
# Checks:
#   1. manifest schema
#   2. every submodule gitlink in HEAD vs manifest pin, .gitmodules path/url vs
#      manifest, and submodule checkout state:
#        - core_required uninitialized/missing -> FAIL with fix command
#        - core_required drifted/empty worktree -> FAIL with fix command
#        - not-needed-on-android uninitialized -> SKIP (expected)
#   3. non-submodule checkouts (librashader core; libadrenotools app-jni) pin and
#      required files
#   4. expected_fetch entries (abseil-cpp prefetch cache and configure _deps)
#   5. toolchain: NDK 29.0.14206865 (clang 21 + API 29/33/35 wrappers), CMake
#      3.30.5 + bundled ninja, JDK >= 17, Gradle wrapper / AGP / compileSdk
#      against the manifest (accepts the base/lead app config or the shell
#      branch referenced_app_toolchain), FFmpeg 8.1.1 SHA512 + recipe hash.
#
# Usage:
#   tools/deps/manifests/verify-pins.sh [--include-app | --manifest-only] [--repo-root DIR] [--manifest FILE]
#
# Exit codes: 0 all checks pass; 1 at least one FAIL (uninitialized required
# submodule, missing/drifted checkout, toolchain mismatch); 2 usage/manifest error.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
MANIFEST="$SCRIPT_DIR/deps.json"
INCLUDE_APP=0
MANIFEST_ONLY=0

usage() {
	cat <<'EOF'
Usage: tools/deps/manifests/verify-pins.sh [--include-app | --manifest-only] [--repo-root DIR] [--manifest FILE]

Offline verification of the arm64 core dependency pins and toolchain against
tools/deps/manifests/deps.json. Does not use the network and does not modify
the repository.

  --include-app   also require app-JNI-only checkouts (libadrenotools) to be
                  present at their pin; without it a missing libadrenotools is
                  reported as SKIP (it is not part of the core build)
  --manifest-only only compare the manifest with the gitlinks and .gitmodules;
                  needs no submodule checkout and no Android SDK
  --repo-root DIR override repository root (default: script_dir/../../..)
  --manifest FILE override manifest path (default: script_dir/deps.json)
  -h, --help      show this help

Exit codes: 0 all checks pass, 1 any FAIL, 2 usage/manifest error.
EOF
}

die() { printf 'verify-pins: ERROR: %s\n' "$*" >&2; exit 2; }

while (($# > 0)); do
	case "$1" in
	--help | -h)
		usage
		exit 0
		;;
	--include-app) INCLUDE_APP=1 ;;
	--manifest-only) MANIFEST_ONLY=1 ;;
	--repo-root)
		[[ $# -ge 2 ]] || die "--repo-root requires a directory argument"
		REPO_ROOT="$2"
		shift
		;;
	--manifest)
		[[ $# -ge 2 ]] || die "--manifest requires a file argument"
		MANIFEST="$2"
		shift
		;;
	*) die "unknown argument '$1' (try --help)" ;;
	esac
	shift
done

command -v git >/dev/null 2>&1 || die "git not found on PATH"
command -v jq >/dev/null 2>&1 || die "jq not found on PATH"
[[ -f "$MANIFEST" ]] || die "manifest not found: $MANIFEST"
[[ -d "$REPO_ROOT" ]] || die "repository root not found: $REPO_ROOT"
git -C "$REPO_ROOT" rev-parse --git-dir >/dev/null 2>&1 || die "not a git repository: $REPO_ROOT"
jq -e '.schema == "ps3apk.deps" and .schema_version == 1' "$MANIFEST" >/dev/null 2>&1 ||
	die "unsupported or invalid manifest: $MANIFEST"

OK=0
FAIL=0
WARN=0
SKIP=0
ok() {
	OK=$((OK + 1))
	printf '  [OK]   %s\n' "$*"
}
fail() {
	FAIL=$((FAIL + 1))
	printf '  [FAIL] %s\n' "$*"
}
warn() {
	WARN=$((WARN + 1))
	printf '  [WARN] %s\n' "$*"
}
skip() {
	SKIP=$((SKIP + 1))
	printf '  [SKIP] %s\n' "$*"
}
info() { printf '  [INFO] %s\n' "$*"; }

sha1_hex() {
	local file="$1"
	if command -v sha1sum >/dev/null 2>&1; then
		sha1sum "$file" | awk '{print $1}'
	elif command -v shasum >/dev/null 2>&1; then
		shasum -a 1 "$file" | awk '{print $1}'
	else
		printf ''
	fi
}

printf 'verify-pins: repo=%s\n' "$REPO_ROOT"
printf 'verify-pins: manifest=%s\n' "$MANIFEST"
head_commit="$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || true)"
base_commit="$(jq -r '.project.base_commit' "$MANIFEST")"
if [[ "$head_commit" == "$base_commit" ]]; then
	info "HEAD=$head_commit (matches manifest base_commit)"
else
	info "HEAD=$head_commit (manifest base_commit=$base_commit; expected after merges/edits)"
fi

# --- 1. submodules ----------------------------------------------------------
printf '\n[submodules]\n'
repo_gitlinks="$(git -C "$REPO_ROOT" ls-files -s | awk '$1 == "160000" { print $4 }' | sort)"
manifest_paths="$(jq -r '.submodules[].path' "$MANIFEST" | sort)"
if [[ "$repo_gitlinks" != "$manifest_paths" ]]; then
	fail "manifest submodule paths do not match repository gitlinks"
	printf '         only-in-repo: %s\n' "$(comm -23 <(printf '%s\n' "$repo_gitlinks") <(printf '%s\n' "$manifest_paths") | tr '\n' ' ')"
	printf '         only-in-manifest: %s\n' "$(comm -13 <(printf '%s\n' "$repo_gitlinks") <(printf '%s\n' "$manifest_paths") | tr '\n' ' ')"
else
	ok "manifest lists all $(jq -r '.submodules | length' "$MANIFEST") gitlinks (mode 160000) in the repository"
fi

while IFS= read -r entry; do
	[[ -n "$entry" ]] || continue
	name="$(jq -r '.name' <<<"$entry")"
	path="$(jq -r '.path' <<<"$entry")"
	url="$(jq -r '.url' <<<"$entry")"
	pin="$(jq -r '.pinned_commit' <<<"$entry")"
	class="$(jq -r '.classification' <<<"$entry")"
	required="$(jq -r '.core_required' <<<"$entry")"
	abs="$REPO_ROOT/$path"

	# 1a. gitlink in HEAD matches manifest pin
	tree_line="$(git -C "$REPO_ROOT" ls-tree HEAD -- "$path" 2>/dev/null || true)"
	sha="$(awk '$1 == "160000" && $2 == "commit" { print $3 }' <<<"$tree_line")"
	if [[ "$sha" == "$pin" ]]; then
		ok "gitlink $path == $pin"
	else
		fail "gitlink $path: HEAD=${sha:-missing}, manifest=$pin"
	fi

	# 1b. .gitmodules name/path/url match manifest
	gm_path="$(git -C "$REPO_ROOT" config -f .gitmodules --get "submodule.$name.path" 2>/dev/null || true)"
	gm_url="$(git -C "$REPO_ROOT" config -f .gitmodules --get "submodule.$name.url" 2>/dev/null || true)"
	if [[ "$gm_path" != "$path" || "$gm_url" != "$url" ]]; then
		fail ".gitmodules mismatch for $path (name=$name): path='$gm_path' url='$gm_url', manifest url='$url'"
	fi

	((MANIFEST_ONLY == 0)) || continue

	# 1c. checkout state
	if [[ -e "$abs/.git" ]]; then
		sub_head="$(git -C "$abs" rev-parse HEAD 2>/dev/null || true)"
		if [[ "$sub_head" != "$pin" ]]; then
			fail "submodule $path drifted: HEAD=${sub_head:-unknown}, expected=$pin"
			printf '         fix: git -C %q checkout %s  (or git submodule update --checkout -- %s)\n' "$abs" "$pin" "$path"
		elif [[ -z "$(find "$abs" -mindepth 1 -maxdepth 1 ! -name .git -print -quit 2>/dev/null)" ]]; then
			fail "submodule $path initialized but worktree empty (expected $pin)"
			printf '         fix: git submodule update --init -- %s\n' "$path"
		else
			if [[ "$class" == "not-needed-on-android" ]]; then
				ok "submodule $path @ $pin (initialized; classification=$class)"
			else
				ok "submodule $path @ $pin ($class)"
			fi
		fi
	elif [[ -d "$abs" && -n "$(ls -A "$abs" 2>/dev/null)" ]]; then
		fail "submodule $path: directory exists without .git (not a git checkout; expected $pin)"
	elif [[ "$required" == "true" ]]; then
		fail "submodule $path: uninitialized/missing (expected $pin, classification=$class)"
		printf '         fix: git submodule update --init -- %s\n' "$path"
	else
		skip "submodule $path: uninitialized (classification=$class; expected; skipped by fetch-required.sh)"
	fi
done < <(jq -c '.submodules[]' "$MANIFEST")

summary() {
	printf '\nverify-pins: OK=%d FAIL=%d WARN=%d SKIP=%d\n' "$OK" "$FAIL" "$WARN" "$SKIP"
	if ((FAIL > 0)); then
		printf 'verify-pins: RESULT: FAIL\n'
		exit 1
	fi
	printf 'verify-pins: RESULT: PASS\n'
	exit 0
}
if ((MANIFEST_ONLY == 1)); then
	info "--manifest-only: checkouts and toolchain not checked"
	summary
fi

# --- 2. non-submodule checkouts --------------------------------------------
printf '\n[external checkouts]\n'
while IFS= read -r entry; do
	[[ -n "$entry" ]] || continue
	name="$(jq -r '.name' <<<"$entry")"
	path="$(jq -r '.path' <<<"$entry")"
	pin="$(jq -r '.pin' <<<"$entry")"
	core="$(jq -r '.core_required' <<<"$entry")"
	scope="$(jq -r '.scope' <<<"$entry")"
	abs="$REPO_ROOT/$path"

	if [[ ! -e "$abs/.git" ]]; then
		if [[ -d "$abs" && -n "$(ls -A "$abs" 2>/dev/null)" ]]; then
			fail "external $path: directory exists without .git"
		elif [[ "$core" == "true" ]]; then
			fail "external $path: missing (expected $pin; $scope)"
			printf '         fix: bash tools/deps/manifests/fetch-required.sh\n'
		elif ((INCLUDE_APP == 1)); then
			fail "external $path: missing (expected $pin; $scope; --include-app)"
			printf '         fix: bash tools/deps/manifests/fetch-required.sh --include-app\n'
		else
			skip "external $path: not present ($scope; use --include-app to require it)"
		fi
		continue
	fi

	ext_head="$(git -C "$abs" rev-parse HEAD 2>/dev/null || true)"
	if [[ "$ext_head" != "$pin" ]]; then
		fail "external $path drifted: HEAD=${ext_head:-unknown}, expected=$pin"
		printf '         fix: git -C %q fetch --depth 1 %s %s && git -C %q checkout FETCH_HEAD\n' \
			"$abs" "$(jq -r '.repo' <<<"$entry")" "$pin" "$abs"
		continue
	fi

	bad_file=""
	while IFS= read -r f; do
		[[ -n "$f" ]] || continue
		[[ -e "$abs/$f" ]] || bad_file="$f"
	done < <(jq -r '.required_files[]?' <<<"$entry")
	if [[ -n "$bad_file" ]]; then
		fail "external $path @ $pin is missing required file: $bad_file"
		continue
	fi
	ok "external $path @ $pin ($name)"
done < <(jq -c '.non_submodule | to_entries[] | .value' "$MANIFEST")

# --- 3. expected_fetch ------------------------------------------------------
printf '\n[expected fetch]\n'
while IFS= read -r entry; do
	[[ -n "$entry" ]] || continue
	name="$(jq -r '.name' <<<"$entry")"
	commit="$(jq -r '.commit' <<<"$entry")"
	policy="$(jq -r '.fetch_policy // "unspecified"' <<<"$entry")"
	cache="$(jq -r '.cache_path // ""' <<<"$entry")"
	deps_dir="$(jq -r '.observed_configure_deps_path // ""' <<<"$entry")"
	core="$(jq -r '.core_required // false' <<<"$entry")"

	if [[ "$core" != "true" || "$policy" != "prefetch-cache" ]]; then
		skip "expected_fetch $name ($commit): optional/on-demand only (core_required=$core policy=$policy)"
		continue
	fi

	seen=0
	for rel in "$cache" "$deps_dir"; do
		[[ -n "$rel" ]] || continue
		abs="$REPO_ROOT/$rel"
		[[ -d "$abs" ]] || continue
		seen=1
		if [[ -e "$abs/.git" ]]; then
			head="$(git -C "$abs" rev-parse HEAD 2>/dev/null || true)"
			if [[ "$head" == "$commit" ]]; then
				ok "expected_fetch $name @ $commit present at $rel"
			else
				fail "expected_fetch $name at $rel has HEAD=${head:-unknown}, expected=$commit"
			fi
		else
			warn "expected_fetch $name at $rel exists without .git (cannot verify commit)"
		fi
	done
	if ((seen == 0)); then
		warn "expected_fetch $name: not prefetched (configure FetchContent fetches $commit; run tools/deps/manifests/fetch-required.sh for offline -DFETCHCONTENT_SOURCE_DIR_ABSL=...)"
	fi
done < <(jq -c '.expected_fetch[]?' "$MANIFEST")

if [[ -d "$REPO_ROOT/build-android/_deps/zerofg-src" ]]; then
	info "build-android/_deps/zerofg-src exists (ZeroFG is OFF by default in lead configure.sh)"
fi

# --- 4. toolchain -----------------------------------------------------------
printf '\n[toolchain]\n'
ndk_ver="$(jq -r '.toolchain.ndk.version' "$MANIFEST")"
cmake_ver="$(jq -r '.toolchain.cmake.version' "$MANIFEST")"

if [[ -z "${ANDROID_HOME:-}" ]]; then
	for cand in "$HOME/Android/Sdk" "$HOME/Library/Android/sdk"; do
		if [[ -d "$cand" ]]; then
			ANDROID_HOME="$cand"
			break
		fi
	done
fi
if [[ -n "${ANDROID_HOME:-}" && -d "$ANDROID_HOME" ]]; then
	ok "ANDROID_HOME=$ANDROID_HOME"
else
	fail "ANDROID_HOME not found (set ANDROID_HOME; expected NDK $ndk_ver, CMake $cmake_ver)"
	ANDROID_HOME=""
fi

if [[ -n "$ANDROID_HOME" ]]; then
	# NDK
	ndk_dir="$ANDROID_HOME/ndk/$ndk_ver"
	if [[ -d "$ndk_dir" ]]; then
		rev="$(sed -n 's/^Pkg\.Revision *= *//p' "$ndk_dir/source.properties" 2>/dev/null | head -1)"
		if [[ "$rev" == "$ndk_ver" ]]; then
			ok "NDK $ndk_ver ($ndk_dir)"
		else
			fail "NDK source.properties Pkg.Revision='$rev', expected '$ndk_ver'"
		fi
		clang_bin="$(find "$ndk_dir/toolchains/llvm/prebuilt" -maxdepth 3 -path '*/bin/clang' \( -type f -o -type l \) 2>/dev/null | head -1 || true)"
		if [[ -n "$clang_bin" ]]; then
			clang_line="$("$clang_bin" --version 2>&1 | head -1)"
			if grep -q 'clang version 21\.' <<<"$clang_line"; then
				ok "NDK clang: $clang_line"
			else
				fail "NDK clang version mismatch (expected clang 21.x): $clang_line"
			fi
			bin_dir="$(dirname "$clang_bin")"
			for api in 29 33 35; do
				if [[ -x "$bin_dir/aarch64-linux-android${api}-clang" ]]; then
					ok "NDK compiler wrapper aarch64-linux-android${api}-clang ($bin_dir)"
				else
					fail "missing NDK compiler wrapper: $bin_dir/aarch64-linux-android${api}-clang"
				fi
			done
			for tool in llvm-strip llvm-readelf; do
				if [[ -x "$bin_dir/$tool" ]]; then
					ok "NDK tool $tool ($bin_dir)"
				else
					fail "missing NDK tool: $bin_dir/$tool"
				fi
			done
		else
			fail "no NDK clang found under $ndk_dir/toolchains/llvm/prebuilt/*/bin"
		fi
	else
		fail "NDK $ndk_ver not found: $ndk_dir"
	fi

	# CMake + bundled ninja
	cmake_bin="$ANDROID_HOME/cmake/$cmake_ver/bin/cmake"
	if [[ -x "$cmake_bin" ]]; then
		cmake_line="$("$cmake_bin" --version 2>&1 | head -1)"
		if grep -q "cmake version $cmake_ver" <<<"$cmake_line"; then
			ok "CMake $cmake_ver: $cmake_line"
		else
			fail "CMake version mismatch (expected $cmake_ver): $cmake_line"
		fi
		if [[ -x "$ANDROID_HOME/cmake/$cmake_ver/bin/ninja" ]]; then
			ok "Ninja bundled with SDK CMake: $ANDROID_HOME/cmake/$cmake_ver/bin/ninja"
		else
			fail "missing ninja: $ANDROID_HOME/cmake/$cmake_ver/bin/ninja"
		fi
	else
		fail "CMake $cmake_ver not found: $cmake_bin"
	fi
fi

# JDK >= 17
java_bin=""
if [[ -n "${JAVA_HOME:-}" && -x "$JAVA_HOME/bin/java" ]]; then
	java_bin="$JAVA_HOME/bin/java"
elif command -v java >/dev/null 2>&1; then
	java_bin="$(command -v java)"
fi
if [[ -n "$java_bin" ]]; then
	java_line="$("$java_bin" -version 2>&1 | head -1)"
	java_major="$(sed -n 's/.*version "\([0-9][0-9]*\).*/\1/p' <<<"$java_line" | head -1)"
	if [[ -n "$java_major" && "$java_major" -ge 17 ]]; then
		ok "JDK: $java_line (major $java_major >= 17)"
	else
		fail "JDK version too old or unparsable (need >= 17): $java_line"
	fi
else
	fail "JDK not found (need >= 17; set JAVA_HOME or put java on PATH)"
fi

# Gradle wrapper / AGP / compileSdk / app NDK / JNI glue CMake
ui="$REPO_ROOT/android/armsx3-ui"
ref_gradle="$(jq -r '.referenced_app_toolchain.gradle' "$MANIFEST")"
base_gradle="$(jq -r '.toolchain.gradle.version' "$MANIFEST")"
base_gradle_sha="$(jq -r '.toolchain.gradle.wrapper_sha256' "$MANIFEST")"
ref_agp="$(jq -r '.referenced_app_toolchain.agp' "$MANIFEST")"
base_agp="$(jq -r '.toolchain.agp.version' "$MANIFEST")"
ref_compile_sdk="$(jq -r '.referenced_app_toolchain.compile_sdk' "$MANIFEST")"
base_compile_sdk="$(jq -r '.toolchain.app_config_at_base_and_lead.compile_sdk' "$MANIFEST")"
ref_jni_cmake="$(jq -r '.referenced_app_toolchain.jni_glue_cmake' "$MANIFEST")"
base_jni_cmake="$(jq -r '.toolchain.app_config_at_base_and_lead.jni_glue_cmake' "$MANIFEST")"

wrapper="$ui/gradle/wrapper/gradle-wrapper.properties"
if [[ -f "$wrapper" ]]; then
	act_gradle="$(sed -n 's/^distributionUrl=.*gradle-\([0-9][0-9.]*\)-bin\.zip$/\1/p' "$wrapper" | head -1)"
	act_sha="$(sed -n 's/^distributionSha256Sum=//p' "$wrapper" | head -1)"
	if [[ -z "$act_gradle" ]]; then
		warn "could not parse Gradle version from $wrapper"
	elif [[ "$act_gradle" == "$ref_gradle" ]]; then
		ok "Gradle wrapper $act_gradle (matches referenced_app_toolchain)"
		if [[ "$act_gradle" == "$base_gradle" && -n "$act_sha" && "$act_sha" != "$base_gradle_sha" ]]; then
			fail "Gradle wrapper sha256 $act_sha does not match manifest $base_gradle_sha"
		fi
	elif [[ "$act_gradle" == "$base_gradle" ]]; then
		ok "Gradle wrapper $act_gradle (matches base/lead toolchain; shell branch switches to $ref_gradle)"
		if [[ -n "$act_sha" && "$act_sha" != "$base_gradle_sha" ]]; then
			fail "Gradle wrapper sha256 $act_sha does not match manifest $base_gradle_sha"
		fi
	else
		fail "Gradle wrapper $act_gradle matches neither manifest toolchain.gradle ($base_gradle) nor referenced_app_toolchain ($ref_gradle)"
	fi
else
	fail "missing Gradle wrapper properties: $wrapper"
fi

act_agp="$(grep -o 'id("com.android.application") version "[^"]*"' "$ui/build.gradle.kts" 2>/dev/null | sed -n 's/.*version "\([^"]*\)".*/\1/p' | head -1 || true)"
if [[ -z "$act_agp" && -f "$ui/gradle/libs.versions.toml" ]]; then
	act_agp="$(sed -n 's/^agp *= *"\([^"]*\)".*/\1/p' "$ui/gradle/libs.versions.toml" | head -1)"
fi
if [[ -z "$act_agp" ]]; then
	warn "could not parse AGP version from $ui/build.gradle.kts or libs.versions.toml"
elif [[ "$act_agp" == "$ref_agp" ]]; then
	ok "AGP $act_agp (matches referenced_app_toolchain)"
elif [[ "$act_agp" == "$base_agp" ]]; then
	ok "AGP $act_agp (matches base/lead toolchain; shell branch switches to $ref_agp)"
else
	fail "AGP $act_agp matches neither manifest toolchain.agp ($base_agp) nor referenced_app_toolchain ($ref_agp)"
fi

app_gradle="$ui/app/build.gradle.kts"
if [[ -f "$app_gradle" ]]; then
	act_sdk="$(sed -n 's/^[[:space:]]*compileSdk *= *\([0-9][0-9]*\).*/\1/p' "$app_gradle" | head -1)"
	if [[ -z "$act_sdk" ]]; then
		warn "could not parse compileSdk from $app_gradle"
	elif [[ "$act_sdk" == "$ref_compile_sdk" ]]; then
		ok "app compileSdk=$act_sdk (matches referenced_app_toolchain)"
		if [[ -n "$ANDROID_HOME" && ! -d "$ANDROID_HOME/platforms/android-$act_sdk" ]]; then
			warn "SDK platform android-$act_sdk missing under $ANDROID_HOME/platforms (needed for Gradle APK, not core)"
		elif [[ -n "$ANDROID_HOME" ]]; then
			ok "SDK platform android-$act_sdk present"
		fi
	elif [[ "$act_sdk" == "$base_compile_sdk" ]]; then
		ok "app compileSdk=$act_sdk (matches base/lead app config; shell branch uses $ref_compile_sdk)"
		if [[ -n "$ANDROID_HOME" && ! -d "$ANDROID_HOME/platforms/android-$act_sdk" ]]; then
			warn "SDK platform android-$act_sdk missing under $ANDROID_HOME/platforms (needed for Gradle APK, not core)"
		fi
	else
		fail "app compileSdk=$act_sdk matches neither base/lead ($base_compile_sdk) nor referenced_app_toolchain ($ref_compile_sdk)"
	fi

	act_ndk="$(sed -n 's/^[[:space:]]*ndkVersion *= *"\([^"]*\)".*/\1/p' "$app_gradle" | head -1)"
	if [[ -n "$act_ndk" ]]; then
		if [[ "$act_ndk" == "$ndk_ver" ]]; then
			ok "app ndkVersion=$act_ndk matches core NDK $ndk_ver"
		else
			fail "app ndkVersion=$act_ndk differs from manifest NDK $ndk_ver"
		fi
	fi

	act_jni_cmake="$(grep -o 'version = "[0-9][0-9.]*"' "$app_gradle" | sed -n 's/version = "\([^"]*\)"/\1/p' | tail -1 || true)"
	if [[ -n "$act_jni_cmake" ]]; then
		if [[ "$act_jni_cmake" == "$base_jni_cmake" || "$act_jni_cmake" == "$ref_jni_cmake" ]]; then
			ok "JNI glue CMake version=$act_jni_cmake (manifest base/lead=$base_jni_cmake, shell=$ref_jni_cmake)"
		else
			warn "JNI glue CMake version=$act_jni_cmake (not in manifest: base/lead=$base_jni_cmake, shell=$ref_jni_cmake)"
		fi
	fi
fi

# --- 5. FFmpeg external source ---------------------------------------------
printf '\n[external sources]\n'
ff_url="$(jq -r '.external_sources[0].url' "$MANIFEST")"
ff_ver="$(jq -r '.external_sources[0].version' "$MANIFEST")"
ff_sha="$(jq -r '.external_sources[0].sha512' "$MANIFEST")"
ff_cache="$(jq -r '.external_sources[0].cache_path' "$MANIFEST")"
ff_script="$REPO_ROOT/android/build-ffmpeg.sh"
if [[ -f "$ff_script" ]]; then
	script_ver="$(sed -n 's/^VERSION=//p' "$ff_script" | head -1)"
	script_sha="$(sed -n 's/^SHA512=//p' "$ff_script" | head -1)"
	script_url_raw="$(sed -n 's/^URL="\(.*\)"$/\1/p' "$ff_script" | head -1)"
	script_url="${script_url_raw//\$\{VERSION\}/$script_ver}"
	if [[ "$script_ver" == "$ff_ver" && "$script_url" == "$ff_url" ]]; then
		ok "android/build-ffmpeg.sh pins FFmpeg $ff_ver $ff_url"
	else
		fail "android/build-ffmpeg.sh version/url mismatch: script=$script_ver $script_url manifest=$ff_ver $ff_url"
	fi
	if [[ "$script_sha" == "$ff_sha" && ${#script_sha} -eq 128 ]]; then
		ok "FFmpeg SHA512 in android/build-ffmpeg.sh matches manifest (128 hex chars)"
	else
		fail "FFmpeg SHA512 mismatch between android/build-ffmpeg.sh and manifest"
	fi
	computed_sha1="$(sha1_hex "$ff_script")"
	computed10="${computed_sha1:0:10}"
	cache_suffix="${ff_cache##*/}"
	if [[ -n "$computed10" && "$cache_suffix" == *-"$computed10" ]]; then
		ok "FFmpeg recipe hash sha1(build-ffmpeg.sh)[:10]=$computed10 matches manifest cache_path"
	else
		fail "FFmpeg recipe hash mismatch: sha1(build-ffmpeg.sh)[:10]='$computed10' manifest cache_path suffix='$cache_suffix'"
	fi
else
	fail "missing android/build-ffmpeg.sh"
fi
if [[ -f "$REPO_ROOT/$ff_cache/lib/libavcodec.a" ]]; then
	ok "FFmpeg static build present at $ff_cache (configure skips download)"
else
	warn "FFmpeg static build not present at $ff_cache/lib/libavcodec.a; first configure downloads + SHA512-checks + builds it"
fi

# --- summary ----------------------------------------------------------------
summary
