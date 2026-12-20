#!/usr/bin/env bash
# ARMSX3: initialise the dependency set required to configure and build the
# arm64 Android core (libarmsx3-core.so), driven by tools/deps/manifests/deps.json.
#
# What it fetches (core_required entries only by default):
#   * submodules with core_required=true: 24 pinned gitlinks
#     -> git submodule update --init -- <paths>
#   * non-submodule core checkouts (librashader): git init + fetch <pin> + checkout
#   * expected_fetch prefetch-cache entries (abseil-cpp): fetched into
#     build-deps/abseil-cpp for -DFETCHCONTENT_SOURCE_DIR_ABSL=...
#
# It intentionally never initialises the 8 not-needed-on-android submodules
# (set .core_required=false in deps.json) unless they are added there, and never
# runs a remote script. Only git is used for network access.
#
# Usage:
#   tools/deps/manifests/fetch-required.sh [options]
#
# Options:
#   --check         do not modify anything; exit non-zero if any required
#                   dependency is missing or drifted
#   --dry-run       print the commands that would run; do not modify anything;
#                   exit non-zero if anything is missing or drifted
#   --include-app   also fetch app-JNI-only checkouts (libadrenotools) and
#                   report them; off by default because they are not part of
#                   the core build
#   --repo-root DIR repository root (default: three levels above this script)
#   --manifest FILE manifest path (default: deps.json next to this script)
#   -h, --help      show this help
#
# Exit codes: 0 all required dependencies present at pins, 1 missing/drifted or
# fetch failed, 2 usage/manifest error.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
MANIFEST="$SCRIPT_DIR/deps.json"
MODE="fetch" # fetch | check | dry-run
INCLUDE_APP=0

usage() {
	cat <<'EOF'
Usage: tools/deps/manifests/fetch-required.sh [--check | --dry-run] [--include-app]

Initialise the pinned dependencies required for the ARMSX3 arm64 Android core
(libarmsx3-core.so) from tools/deps/manifests/deps.json.

  (default)       fetch missing core-required dependencies at their pins
  --check         verify only; do not modify anything; non-zero if missing/drifted
  --dry-run       print what would be done; do not modify anything;
                  non-zero if missing/drifted
  --include-app   also fetch app-JNI-only checkouts (libadrenotools)
  --repo-root DIR override repository root (default: script_dir/../../..)
  --manifest FILE override manifest path (default: script_dir/deps.json)
  -h, --help      show this help

What is fetched by default (core only):
  * 24 required 3rdparty submodules via `git submodule update --init -- <paths>`
  * 3rdparty/librashader at its pinned commit (header-only loader)
  * build-deps/abseil-cpp at its pinned commit (for offline configure with
    -DFETCHCONTENT_SOURCE_DIR_ABSL=<repo>/build-deps/abseil-cpp)

Existing checkouts at the wrong commit are reported as DRIFT and never
overwritten; the script exits non-zero instead. The 8 not-needed-on-android
submodules in deps.json are skipped.
EOF
}

die() { printf 'fetch-required: ERROR: %s\n' "$*" >&2; exit 2; }
info() { printf 'fetch-required: %s\n' "$*"; }
print_cmd() {
	printf '  [dry-run]'
	printf ' %q' "$@"
	printf '\n'
}

while (($# > 0)); do
	case "$1" in
	--help | -h)
		usage
		exit 0
		;;
	--check) MODE="check" ;;
	--dry-run) MODE="dry-run" ;;
	--include-app) INCLUDE_APP=1 ;;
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
	*)
		die "unknown argument '$1' (try --help)"
		;;
	esac
	shift
done

command -v git >/dev/null 2>&1 || die "git not found on PATH"
command -v jq >/dev/null 2>&1 || die "jq not found on PATH (needed to read $MANIFEST)"
[[ -f "$MANIFEST" ]] || die "manifest not found: $MANIFEST"
[[ -d "$REPO_ROOT" ]] || die "repository root not found: $REPO_ROOT"
git -C "$REPO_ROOT" rev-parse --git-dir >/dev/null 2>&1 || die "not a git repository: $REPO_ROOT"
jq -e '.schema == "ps3apk.deps" and .schema_version == 1' "$MANIFEST" >/dev/null 2>&1 ||
	die "unsupported or invalid manifest: $MANIFEST"

# --- collect core-required submodules from the manifest ---------------------
declare -a SUB_PATHS=() SUB_NAMES=() SUB_PINS=() SUB_URLS=()
while IFS=$'\t' read -r name path pin url; do
	[[ -n "$path" ]] || continue
	SUB_NAMES+=("$name")
	SUB_PATHS+=("$path")
	SUB_PINS+=("$pin")
	SUB_URLS+=("$url")
done < <(jq -r '.submodules[] | select(.core_required == true) |
	[.name, .path, .pinned_commit, .url_resolved] | @tsv' "$MANIFEST")
((${#SUB_PATHS[@]} > 0)) || die "manifest has no core_required submodules"

# Manifest pins must agree with the gitlinks in HEAD before we touch anything.
gitlink_mismatch=0
for i in "${!SUB_PATHS[@]}"; do
	path="${SUB_PATHS[$i]}"
	pin="${SUB_PINS[$i]}"
	tree_line="$(git -C "$REPO_ROOT" ls-tree HEAD -- "$path" 2>/dev/null || true)"
	sha="$(awk '$1 == "160000" && $2 == "commit" { print $3 }' <<<"$tree_line")"
	if [[ "$sha" != "$pin" ]]; then
		printf '[FAIL]    gitlink %s: manifest=%s HEAD=%s\n' "$path" "$pin" "${sha:-missing}" >&2
		gitlink_mismatch=$((gitlink_mismatch + 1))
	fi
done
if ((gitlink_mismatch > 0)); then
	die "manifest pins do not match gitlinks in HEAD; fix deps.json or checkout first"
fi

submodule_worktree_nonempty() {
	local abs="$1"
	[[ -n "$(find "$abs" -mindepth 1 -maxdepth 1 ! -name .git -print -quit 2>/dev/null)" ]]
}

checkout_head() {
	local abs="$1"
	git -C "$abs" rev-parse HEAD 2>/dev/null || true
}

# --- scan state (no modifications) -----------------------------------------
SCAN_FAILS=0
declare -a MISSING_SUB_PATHS=() MISSING_SUB_NAMES=() MISSING_SUB_PINS=() MISSING_SUB_URLS=()
declare -a MISSING_EXT_PATHS=() MISSING_EXT_REPOS=() MISSING_EXT_PINS=() MISSING_EXT_NAMES=() MISSING_EXT_INITSUB=()
declare -a MISSING_FETCH_NAMES=() MISSING_FETCH_REPOS=() MISSING_FETCH_COMMITS=() MISSING_FETCH_CACHES=()

scan_state() {
	SCAN_FAILS=0
	MISSING_SUB_PATHS=()
	MISSING_SUB_NAMES=()
	MISSING_SUB_PINS=()
	MISSING_SUB_URLS=()
	MISSING_EXT_PATHS=()
	MISSING_EXT_REPOS=()
	MISSING_EXT_PINS=()
	MISSING_EXT_NAMES=()
	MISSING_EXT_INITSUB=()
	MISSING_FETCH_NAMES=()
	MISSING_FETCH_REPOS=()
	MISSING_FETCH_COMMITS=()
	MISSING_FETCH_CACHES=()

	# 1. submodules
	for i in "${!SUB_PATHS[@]}"; do
		local path="${SUB_PATHS[$i]}" pin="${SUB_PINS[$i]}" name="${SUB_NAMES[$i]}" url="${SUB_URLS[$i]}"
		local abs="$REPO_ROOT/$path"
		if [[ -e "$abs/.git" ]]; then
			local head
			head="$(checkout_head "$abs")"
			if [[ "$head" != "$pin" ]]; then
				printf '[DRIFT]   submodule %s: HEAD=%s expected=%s\n' "$path" "${head:-unknown}" "$pin"
				SCAN_FAILS=$((SCAN_FAILS + 1))
				printf '          fix: git -C %q checkout %s  (or reset the submodule to its gitlink)\n' "$REPO_ROOT/$path" "$pin"
			elif ! submodule_worktree_nonempty "$abs"; then
				printf '[DRIFT]   submodule %s: initialized metadata but empty worktree (expected %s)\n' "$path" "$pin"
				SCAN_FAILS=$((SCAN_FAILS + 1))
				printf '          fix: git submodule update --init -- %s\n' "$path"
			else
				printf '[OK]      submodule %s @ %s\n' "$path" "$pin"
			fi
		elif [[ -d "$abs" && -n "$(ls -A "$abs" 2>/dev/null)" ]]; then
			printf '[FAIL]    submodule %s: directory exists without .git (not a git checkout)\n' "$path"
			SCAN_FAILS=$((SCAN_FAILS + 1))
		else
			printf '[MISSING] submodule %s (uninitialized; pin %s)\n' "$path" "$pin"
			printf '          fix: git submodule update --init -- %s\n' "$path"
			MISSING_SUB_PATHS+=("$path")
			MISSING_SUB_NAMES+=("$name")
			MISSING_SUB_PINS+=("$pin")
			MISSING_SUB_URLS+=("$url")
		fi
	done

	# 2. non-submodule checkouts (librashader; libadrenotools only with --include-app)
	while IFS= read -r entry; do
		[[ -n "$entry" ]] || continue
		local name path repo pin init_sub
		name="$(jq -r '.name' <<<"$entry")"
		path="$(jq -r '.path' <<<"$entry")"
		repo="$(jq -r '.repo' <<<"$entry")"
		pin="$(jq -r '.pin' <<<"$entry")"
		init_sub="$(jq -r '.init_submodules // false' <<<"$entry")"
		local abs="$REPO_ROOT/$path"
		if [[ -e "$abs/.git" ]]; then
			local head bad_file=""
			head="$(checkout_head "$abs")"
			if [[ "$head" != "$pin" ]]; then
				printf '[DRIFT]   external %s: HEAD=%s expected=%s\n' "$path" "${head:-unknown}" "$pin"
				SCAN_FAILS=$((SCAN_FAILS + 1))
			else
				while IFS= read -r f; do
					[[ -n "$f" ]] || continue
					[[ -e "$abs/$f" ]] || bad_file="$f"
				done < <(jq -r '.required_files[]?' <<<"$entry")
				if [[ -n "$bad_file" ]]; then
					printf '[FAIL]    external %s: pin matches but required file missing: %s\n' "$path" "$bad_file"
					SCAN_FAILS=$((SCAN_FAILS + 1))
				else
					printf '[OK]      external %s @ %s\n' "$path" "$pin"
				fi
			fi
		elif [[ -d "$abs" && -n "$(ls -A "$abs" 2>/dev/null)" ]]; then
			printf '[FAIL]    external %s: directory exists without .git\n' "$path"
			SCAN_FAILS=$((SCAN_FAILS + 1))
		else
			printf '[MISSING] external %s (checkout at %s)\n' "$path" "$pin"
			printf '          fetch: git init -q %q && git -C %q fetch -q --depth 1 %s %s && git -C %q checkout -q FETCH_HEAD\n' \
				"$abs" "$abs" "$repo" "$pin" "$abs"
			MISSING_EXT_PATHS+=("$path")
			MISSING_EXT_REPOS+=("$repo")
			MISSING_EXT_PINS+=("$pin")
			MISSING_EXT_NAMES+=("$name")
			MISSING_EXT_INITSUB+=("$init_sub")
		fi
	done < <(jq -c --argjson app "$INCLUDE_APP" \
		'.non_submodule | to_entries[] | .value |
		select(.core_required == true or ($app == 1 and .scope != "core"))' "$MANIFEST")

	# 3. expected_fetch entries
	while IFS= read -r entry; do
		[[ -n "$entry" ]] || continue
		local name repo commit policy cache core
		name="$(jq -r '.name' <<<"$entry")"
		repo="$(jq -r '.repo' <<<"$entry")"
		commit="$(jq -r '.commit' <<<"$entry")"
		policy="$(jq -r '.fetch_policy // "unspecified"' <<<"$entry")"
		cache="$(jq -r '.cache_path // ""' <<<"$entry")"
		core="$(jq -r '.core_required // false' <<<"$entry")"
		if [[ "$core" != "true" || "$policy" != "prefetch-cache" ]]; then
			printf '[INFO]    expected_fetch %s: skipped (core_required=%s policy=%s; fetched only on demand: %s)\n' \
				"$name" "$core" "$policy" "$commit"
			continue
		fi
		[[ -n "$cache" ]] || die "expected_fetch $name has fetch_policy=prefetch-cache but no cache_path"
		local abs="$REPO_ROOT/$cache"
		if [[ -e "$abs/.git" ]]; then
			local head
			head="$(checkout_head "$abs")"
			if [[ "$head" == "$commit" ]]; then
				printf '[OK]      expected_fetch %s @ %s (%s)\n' "$name" "$commit" "$cache"
			else
				printf '[DRIFT]   expected_fetch %s: HEAD=%s expected=%s (%s)\n' "$name" "${head:-unknown}" "$commit" "$cache"
				SCAN_FAILS=$((SCAN_FAILS + 1))
			fi
		elif [[ -d "$abs" && -n "$(ls -A "$abs" 2>/dev/null)" ]]; then
			printf '[FAIL]    expected_fetch %s: %s exists without .git\n' "$name" "$cache"
			SCAN_FAILS=$((SCAN_FAILS + 1))
		else
			printf '[MISSING] expected_fetch %s (cache %s @ %s)\n' "$name" "$cache" "$commit"
			printf '          fetch: git init -q %q && git -C %q fetch -q --depth 1 %s %s && git -C %q checkout -q FETCH_HEAD\n' \
				"$abs" "$abs" "$repo" "$commit" "$abs"
			MISSING_FETCH_NAMES+=("$name")
			MISSING_FETCH_REPOS+=("$repo")
			MISSING_FETCH_COMMITS+=("$commit")
			MISSING_FETCH_CACHES+=("$cache")
		fi
	done < <(jq -c '.expected_fetch[]?' "$MANIFEST")

	return 0
}

missing_count() {
	printf '%d\n' "$((${#MISSING_SUB_PATHS[@]} + ${#MISSING_EXT_PATHS[@]} + ${#MISSING_FETCH_NAMES[@]}))"
}

# --- phase 1: scan ---------------------------------------------------------
printf 'fetch-required: mode=%s repo=%s\n' "$MODE" "$REPO_ROOT"
scan_state
total_missing="$(missing_count)"
printf 'fetch-required: status: failures=%d missing=%s\n' "$SCAN_FAILS" "$total_missing"

if [[ "$MODE" == "check" || "$MODE" == "dry-run" ]]; then
	if [[ "$MODE" == "dry-run" && ${#MISSING_SUB_PATHS[@]} -gt 0 ]]; then
		CMD=(git -C "$REPO_ROOT")
		if [[ -z "$(git -C "$REPO_ROOT" remote 2>/dev/null)" ]]; then
			for i in "${!MISSING_SUB_PATHS[@]}"; do
				CMD+=(-c "submodule.${MISSING_SUB_NAMES[$i]}.url=${MISSING_SUB_URLS[$i]}")
			done
		fi
		CMD+=(submodule update --init -- "${MISSING_SUB_PATHS[@]}")
		print_cmd "${CMD[@]}"
	fi
	if ((SCAN_FAILS > 0 || total_missing > 0)); then
		printf 'fetch-required: %d missing, %d drifted/failed; nothing was modified (mode=%s)\n' \
			"$total_missing" "$SCAN_FAILS" "$MODE"
		exit 1
	fi
	printf 'fetch-required: all core-required dependencies are present at their pins\n'
	exit 0
fi

# --- phase 2: fetch (default mode) -----------------------------------------
if ((SCAN_FAILS > 0)); then
	printf 'fetch-required: refusing to modify anything: resolve %d drift/error item(s) first\n' "$SCAN_FAILS" >&2
	exit 1
fi

if ((total_missing > 0)); then
	if ((${#MISSING_SUB_PATHS[@]} > 0)); then
		info "initialising ${#MISSING_SUB_PATHS[@]} submodule(s): ${MISSING_SUB_PATHS[*]}"
		CMD=(git -C "$REPO_ROOT")
		# Relative .gitmodules URLs need a configured remote. When none exists,
		# pass the manifest's resolved URL explicitly via -c.
		if [[ -z "$(git -C "$REPO_ROOT" remote 2>/dev/null)" ]]; then
			for i in "${!MISSING_SUB_PATHS[@]}"; do
				CMD+=(-c "submodule.${MISSING_SUB_NAMES[$i]}.url=${MISSING_SUB_URLS[$i]}")
			done
		fi
		CMD+=(submodule update --init -- "${MISSING_SUB_PATHS[@]}")
		printf '  + %s\n' "${CMD[*]}"
		"${CMD[@]}" || die "git submodule update failed"
	fi

	for i in "${!MISSING_EXT_PATHS[@]}"; do
		path="${MISSING_EXT_PATHS[$i]}"
		repo="${MISSING_EXT_REPOS[$i]}"
		pin="${MISSING_EXT_PINS[$i]}"
		abs="$REPO_ROOT/$path"
		info "fetching external $path @ $pin from $repo"
		mkdir -p "$(dirname "$abs")"
		git init -q "$abs"
		git -C "$abs" fetch -q --depth 1 "$repo" "$pin" || die "git fetch failed for $path ($repo @ $pin)"
		git -C "$abs" checkout -q FETCH_HEAD || die "git checkout failed for $path @ $pin"
		if [[ "${MISSING_EXT_INITSUB[$i]}" == "true" ]]; then
			git -C "$abs" submodule update -q --init --depth 1 || die "submodule update failed for $path"
		fi
	done

	for i in "${!MISSING_FETCH_NAMES[@]}"; do
		name="${MISSING_FETCH_NAMES[$i]}"
		repo="${MISSING_FETCH_REPOS[$i]}"
		commit="${MISSING_FETCH_COMMITS[$i]}"
		cache="${MISSING_FETCH_CACHES[$i]}"
		abs="$REPO_ROOT/$cache"
		info "fetching expected_fetch $name @ $commit into $cache"
		mkdir -p "$(dirname "$abs")"
		git init -q "$abs"
		git -C "$abs" fetch -q --depth 1 "$repo" "$commit" || die "git fetch failed for $name ($repo @ $commit)"
		git -C "$abs" checkout -q FETCH_HEAD || die "git checkout failed for $name @ $commit"
	done
fi

# --- phase 3: re-verify ----------------------------------------------------
scan_state
total_missing="$(missing_count)"
if ((SCAN_FAILS > 0 || total_missing > 0)); then
	printf 'fetch-required: incomplete: %s missing, %d failed/drifted\n' "$total_missing" "$SCAN_FAILS" >&2
	exit 1
fi

absl_cache="$(jq -r '.expected_fetch[]? | select(.name == "abseil-cpp") | .cache_path // empty' "$MANIFEST" | head -1)"
if [[ -n "$absl_cache" ]]; then
	info "all core-required dependencies verified at pins"
	info "offline configure hint: bash android/configure.sh -DFETCHCONTENT_SOURCE_DIR_ABSL=\"$REPO_ROOT/$absl_cache\""
else
	info "all core-required dependencies verified at pins"
fi
exit 0
