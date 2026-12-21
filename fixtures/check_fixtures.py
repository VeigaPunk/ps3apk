#!/usr/bin/env python3
"""Audit the MIT-clean PSL1GHT fixture manifest.

Pure standard library. This tool never stores, downloads, builds or executes
fixture binaries. Use --artifacts to hash-check files fetched or rebuilt
outside the repository.

Exit codes: 0 = valid, 1 = validation failed, 2 = usage error.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from ps3apk_cli import StrictArgumentParser  # noqa: E402

SCHEMA_VERSION = 1
SET_ID = "psl1ght-fc534dab-mit-clean"
PINNED_COMMIT = "fc534dabc8dcf907fccb694385f6e7933bd2873c"

UPSTREAM_EXPECTED: dict[str, Any] = {
    "project": "ps3dev/PSL1GHT",
    "url": "https://github.com/ps3dev/PSL1GHT",
    "commit": PINNED_COMMIT,
    "license": "MIT",
    "ci_run_id": 50565579364,
    "artifact_id": 17341405951,
    "artifact_name": "psl1ght-samples_fc534dab",
    "artifact_bytes": 27038562,
    "artifact_ephemeral": True,
}

ARTIFACT_KINDS = ("elf", "self", "fake_self")
ACTIVE_IDS = ("rsxtimestamp", "threadtest")

ACTIVE_EXPECTED: dict[str, dict[str, dict[str, Any]]] = {
    "rsxtimestamp": {
        "elf": {
            "path": "samples/graphics/rsxtimestamp/rsxtimestamp.elf",
            "size_bytes": 1080440,
            "sha256": "9dc85e7dbea46baf5f25eeccacea87167e404d7191f8c079393809ec625fe38a",
        },
        "self": {
            "path": "samples/graphics/rsxtimestamp/rsxtimestamp.self",
            "size_bytes": 111184,
            "sha256": "5383c440052abce8849d9ae0f73feb9cf24e575919d9a5f59a1d178d6b1060d1",
        },
        "fake_self": {
            "path": "samples/graphics/rsxtimestamp/rsxtimestamp.fake.self",
            "size_bytes": 401704,
            "sha256": "c34a1439016259e7d898ca549f271cbcd7e47c58a68e5ca07569d98d2ac6cf42",
        },
    },
    "threadtest": {
        "elf": {
            "path": "samples/sys/threadtest/threadtest.elf",
            "size_bytes": 931176,
            "sha256": "fe6e0a609d09488410b882c057ea093aed4106e2ac6428ec13848efa5ab156dd",
        },
        "self": {
            "path": "samples/sys/threadtest/threadtest.self",
            "size_bytes": 72560,
            "sha256": "a30bed0e6855abda7eb13f0d772d718adb849c3f2abb452e8277882b78f5d273",
        },
        "fake_self": {
            "path": "samples/sys/threadtest/threadtest.fake.self",
            "size_bytes": 336168,
            "sha256": "89461afb06e83956da26a90d1931321feb42000a0a737ef135c80e996e840a24",
        },
    },
}

ACTIVE_ROLES = {
    "rsxtimestamp": "primary_rsx_timestamp_selfcheck",
    "threadtest": "ppu_only_control",
}
ACTIVE_SOURCE_PATHS = {
    "rsxtimestamp": "samples/graphics/rsxtimestamp",
    "threadtest": "samples/sys/threadtest",
}
ALLOWED_MARKERS = {
    "rsxtimestamp": (["rsxtimestamp done:", "PASS"],),
    "threadtest": (["done:", "PASS"], ["threadtest"]),
}

EXCLUDED_ARTIFACTS: dict[str, dict[str, Any]] = {
    "e999a3f75e3b96647e9cabb7403b75b14bbb9d9660bd84fa4528cb422fb3afa6": {
        "path": "samples/graphics/videoTest/videoTest.elf",
        "size_bytes": 947424,
    },
    "698bcb5b325a780399c44ed3c75706120bc106448e688983c4d75e5211be5bda": {
        "path": "samples/graphics/videoTest/videoTest.self",
        "size_bytes": 95840,
    },
    "abcb7f99484fdb7e387091a52a99a0b3783c66144a6f791754285422e5da0853": {
        "path": "samples/graphics/videoTest/videoTest.fake.self",
        "size_bytes": 401696,
    },
}
EXCLUDED_HASHES = frozenset(EXCLUDED_ARTIFACTS)
EXCLUDED_VIDEOTEST_PATH = "samples/graphics/videoTest"
EXCLUDED_VIDEOTEST_ARTIFACT_PATHS = frozenset(
    artifact["path"] for artifact in EXCLUDED_ARTIFACTS.values()
)

FORBIDDEN_EXTENSIONS = frozenset(
    {
        ".elf",
        ".self",
        ".pkg",
        ".pup",
        ".rap",
        ".edat",
        ".sdat",
        ".sprx",
        ".sbi",
        ".iso",
        ".dec",
        ".pk8",
        ".keystore",
        ".jks",
        ".p12",
        ".pem",
    }
)
FORBIDDEN_MAGICS = (b"\x7fELF", b"SCE\x00")

SOURCE_URL_PREFIX = f"https://github.com/ps3dev/PSL1GHT/blob/{PINNED_COMMIT}/"
SOURCE_URL_SUFFIXES = (
    "samples/graphics/rsxtimestamp/source/main.c",
    "samples/sys/threadtest/source/main.c",
    "LICENSE",
)

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_pos_int(value: Any) -> bool:
    return _is_int(value) and value > 0


def _is_sha256(value: Any) -> bool:
    return isinstance(value, str) and SHA256_RE.match(value) is not None


def _same_scalar(actual: Any, expected: Any) -> bool:
    return type(actual) is type(expected) and actual == expected


def _collect_sha256(node: Any, found: list[str], errors: list[str]) -> None:
    if isinstance(node, dict):
        if "sha256" in node:
            sha = node.get("sha256")
            if isinstance(sha, str):
                found.append(sha)
            else:
                errors.append("excluded entry sha256 must be a string")
        for value in node.values():
            _collect_sha256(value, found, errors)
    elif isinstance(node, list):
        for value in node:
            _collect_sha256(value, found, errors)


def _validate_upstream(manifest: dict[str, Any], errors: list[str]) -> None:
    upstream = manifest.get("upstream")
    if not isinstance(upstream, dict):
        errors.append("upstream must be an object")
        return
    for key, expected in UPSTREAM_EXPECTED.items():
        if key not in upstream:
            errors.append(f"upstream.{key} is missing")
        elif not _same_scalar(upstream[key], expected):
            errors.append(
                f"upstream.{key} must be {expected!r}, got {upstream[key]!r}"
            )


def _validate_artifact_entry(
    fid: str,
    kind: str,
    artifact: Any,
    expected: dict[str, Any],
    errors: list[str],
) -> None:
    if not isinstance(artifact, dict):
        errors.append(f"fixture {fid!r}: {kind} must be an object")
        return

    rel = artifact.get("path")
    size = artifact.get("size_bytes")
    sha = artifact.get("sha256")

    if not isinstance(rel, str) or not rel:
        errors.append(f"fixture {fid!r}: {kind}.path must be a non-empty string")
    elif rel != expected["path"]:
        errors.append(
            f"fixture {fid!r}: {kind}.path must be {expected['path']!r}, got {rel!r}"
        )

    if not _is_pos_int(size):
        errors.append(f"fixture {fid!r}: {kind}.size_bytes must be a positive integer")
    elif size != expected["size_bytes"]:
        errors.append(
            f"fixture {fid!r}: {kind}.size_bytes does not match pinned expected value "
            f"{expected['size_bytes']}, got {size}"
        )

    if not _is_sha256(sha):
        errors.append(
            f"fixture {fid!r}: {kind}.sha256 must be 64 lowercase hexadecimal characters"
        )
    else:
        if sha in EXCLUDED_HASHES:
            errors.append(
                f"fixture {fid!r}: {kind}.sha256 {sha} is an excluded videoTest hash "
                "and must not be active"
            )
        if sha != expected["sha256"]:
            errors.append(
                f"fixture {fid!r}: {kind}.sha256 does not match pinned expected value"
            )


def _validate_excluded(manifest: dict[str, Any], errors: list[str]) -> None:
    excluded = manifest.get("excluded")
    if not isinstance(excluded, list) or not excluded:
        errors.append("excluded must be a non-empty list")
        return

    found_hashes: list[str] = []
    _collect_sha256(excluded, found_hashes, errors)

    for sha in found_hashes:
        if not _is_sha256(sha):
            errors.append(
                "excluded sha256 must be 64 lowercase hexadecimal characters: "
                f"{sha!r}"
            )
        elif sha not in EXCLUDED_HASHES:
            errors.append(
                f"unknown excluded sha256 (not in pinned videoTest table): {sha}"
            )

    missing_hashes = sorted(sha for sha in EXCLUDED_HASHES if sha not in found_hashes)
    if missing_hashes:
        errors.append(
            "excluded must record all three pinned videoTest sha256 values; missing: "
            + ", ".join(missing_hashes)
        )

    videotest: dict[str, Any] | None = None
    for entry in excluded:
        if isinstance(entry, dict) and (
            entry.get("id") == "videoTest"
            or entry.get("path") == EXCLUDED_VIDEOTEST_PATH
        ):
            videotest = entry
            break
    if videotest is None:
        errors.append("excluded must contain a videoTest entry")
        return

    if videotest.get("path") != EXCLUDED_VIDEOTEST_PATH:
        errors.append(
            f"excluded videoTest entry path must be {EXCLUDED_VIDEOTEST_PATH!r}"
        )

    reason = videotest.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        errors.append("excluded videoTest entry must include a non-empty reason")
    else:
        for token in ("MIT", "GPLv3", "rsxutil"):
            if token not in reason:
                errors.append(
                    f"excluded videoTest reason must mention {token!r}"
                )

    artifacts = videotest.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        errors.append(
            "excluded videoTest entry must contain a non-empty artifacts list"
        )
        return

    recorded_paths: set[str] = set()
    for index, artifact in enumerate(artifacts):
        if not isinstance(artifact, dict):
            errors.append(
                f"excluded videoTest artifacts[{index}] must be an object"
            )
            continue
        sha = artifact.get("sha256")
        rel = artifact.get("path")
        size = artifact.get("size_bytes")
        if not isinstance(rel, str) or not rel:
            errors.append(
                f"excluded videoTest artifacts[{index}].path must be a non-empty string"
            )
        if not _is_pos_int(size):
            errors.append(
                f"excluded videoTest artifacts[{index}].size_bytes must be a positive integer"
            )
        if not _is_sha256(sha):
            errors.append(
                f"excluded videoTest artifacts[{index}].sha256 must be 64 lowercase "
                "hexadecimal characters"
            )
            continue
        if sha not in EXCLUDED_ARTIFACTS:
            # Unknown hashes are already reported by _collect_sha256.
            continue
        pinned = EXCLUDED_ARTIFACTS[sha]
        if rel != pinned["path"]:
            errors.append(
                f"excluded videoTest artifact path for {sha} must be {pinned['path']!r}"
            )
        if size != pinned["size_bytes"]:
            errors.append(
                f"excluded videoTest artifact size_bytes for {sha} must be "
                f"{pinned['size_bytes']}"
            )
        recorded_paths.add(pinned["path"])

    missing_paths = sorted(EXCLUDED_VIDEOTEST_ARTIFACT_PATHS - recorded_paths)
    if missing_paths:
        errors.append(
            "excluded videoTest artifacts must record all three pinned files; missing: "
            + ", ".join(missing_paths)
        )


def _validate_binaries_policy(manifest: dict[str, Any], errors: list[str]) -> None:
    policy = manifest.get("binaries_policy")
    if not isinstance(policy, str) or not policy.strip():
        errors.append("binaries_policy must be a non-empty string")
        return
    lowered = policy.lower()
    if "二进制" not in policy and "binary" not in lowered:
        errors.append(
            "binaries_policy must state that binaries are not stored in the repository"
        )
    if "sha256" not in lowered:
        errors.append("binaries_policy must mention sha256 verification")


def _validate_source_urls(manifest: dict[str, Any], errors: list[str]) -> None:
    urls = manifest.get("source_urls")
    if not isinstance(urls, list) or not urls:
        errors.append("source_urls must be a non-empty list")
        return
    pinned_urls: list[str] = []
    for index, url in enumerate(urls):
        if not isinstance(url, str) or not url:
            errors.append(f"source_urls[{index}] must be a non-empty string")
        elif not url.startswith(SOURCE_URL_PREFIX):
            errors.append(
                f"source_urls[{index}] is not pinned to PSL1GHT commit "
                f"{PINNED_COMMIT}: {url}"
            )
        else:
            pinned_urls.append(url)
    for suffix in SOURCE_URL_SUFFIXES:
        expected_url = SOURCE_URL_PREFIX + suffix
        if expected_url not in pinned_urls:
            errors.append(f"source_urls must include pinned source URL: {expected_url}")


def validate_manifest(manifest: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(manifest, dict):
        return ["manifest root must be a JSON object"]

    if not _same_scalar(manifest.get("schema_version"), SCHEMA_VERSION):
        errors.append(
            f"schema_version must be {SCHEMA_VERSION}, got "
            f"{manifest.get('schema_version')!r}"
        )
    if manifest.get("set_id") != SET_ID:
        errors.append(f"set_id must be {SET_ID!r}, got {manifest.get('set_id')!r}")

    _validate_upstream(manifest, errors)

    fixtures = manifest.get("fixtures")
    if not isinstance(fixtures, list):
        errors.append("fixtures must be a list")
        fixtures = []
    elif len(fixtures) != len(ACTIVE_IDS):
        errors.append(
            f"fixtures must contain exactly {len(ACTIVE_IDS)} entries "
            f"({', '.join(ACTIVE_IDS)}), got {len(fixtures)}"
        )

    seen: set[str] = set()
    for index, fixture in enumerate(fixtures):
        if not isinstance(fixture, dict):
            errors.append(f"fixtures[{index}] must be an object")
            continue
        fid = fixture.get("id")
        if not isinstance(fid, str) or not fid:
            errors.append(f"fixtures[{index}].id must be a non-empty string")
            continue
        if fid in seen:
            errors.append(f"duplicate fixture id: {fid!r}")
            continue
        seen.add(fid)
        if fid not in ACTIVE_EXPECTED:
            errors.append(
                f"unknown fixture id: {fid!r} (active fixtures must be exactly "
                f"{', '.join(ACTIVE_IDS)})"
            )
            continue

        if fixture.get("role") != ACTIVE_ROLES[fid]:
            errors.append(f"fixture {fid!r}: role must be {ACTIVE_ROLES[fid]!r}")
        if fixture.get("source_path") != ACTIVE_SOURCE_PATHS[fid]:
            errors.append(
                f"fixture {fid!r}: source_path must be "
                f"{ACTIVE_SOURCE_PATHS[fid]!r}"
            )
        markers = fixture.get("expected_markers")
        if not (
            isinstance(markers, list)
            and markers
            and all(isinstance(marker, str) and marker for marker in markers)
        ):
            errors.append(
                f"fixture {fid!r}: expected_markers must be a non-empty list of "
                "non-empty strings"
            )
        elif markers not in ALLOWED_MARKERS[fid]:
            errors.append(
                f"fixture {fid!r}: expected_markers {markers!r} is not an allowed "
                "marker set"
            )

        if fixture.get("license") != "MIT":
            errors.append(f"fixture {fid!r}: license must be 'MIT'")
        if fixture.get("license_headers_clean") is not True:
            errors.append(f"fixture {fid!r}: license_headers_clean must be true")
        if fixture.get("network_required") is not False:
            errors.append(f"fixture {fid!r}: network_required must be false")
        if fixture.get("commercial_game") is not False:
            errors.append(f"fixture {fid!r}: commercial_game must be false")

        for kind in ARTIFACT_KINDS:
            _validate_artifact_entry(
                fid, kind, fixture.get(kind), ACTIVE_EXPECTED[fid][kind], errors
            )

    missing_ids = sorted(set(ACTIVE_IDS) - seen)
    if missing_ids:
        errors.append(
            "active fixture set must be exactly "
            f"{', '.join(ACTIVE_IDS)}; missing: {', '.join(missing_ids)}"
        )

    _validate_excluded(manifest, errors)
    _validate_binaries_policy(manifest, errors)
    _validate_source_urls(manifest, errors)
    return errors


def scan_fixtures_tree(repo_root: str | os.PathLike[str]) -> list[str]:
    root = Path(repo_root) / "fixtures"
    if not root.is_dir():
        return [f"fixtures directory not found under repo root: {root}"]

    errors: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        filenames.sort()
        for name in filenames:
            path = Path(dirpath) / name
            rel = path.relative_to(root).as_posix()
            suffix = path.suffix.lower()
            if suffix in FORBIDDEN_EXTENSIONS:
                errors.append(
                    f"forbidden binary extension in fixtures tree: fixtures/{rel} "
                    f"({suffix})"
                )
                continue
            try:
                with open(path, "rb") as handle:
                    head = handle.read(8)
            except OSError as exc:
                errors.append(f"cannot read fixtures file fixtures/{rel}: {exc}")
                continue
            for magic in FORBIDDEN_MAGICS:
                if head.startswith(magic):
                    errors.append(
                        f"forbidden binary magic in fixtures tree: fixtures/{rel} "
                        f"({magic!r})"
                    )
                    break
    return errors


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_artifacts(
    manifest: Any,
    artifacts_dir: str | os.PathLike[str],
    expected: dict[str, dict[str, dict[str, Any]]] | None = None,
) -> list[str]:
    """Verify manifest artifacts under artifacts_dir.

    ``expected`` defaults to the pinned built-in table. It is injectable so
    tests can verify tiny deterministic files; the CLI always passes the
    built-in strict table.
    """
    expected_table = ACTIVE_EXPECTED if expected is None else expected
    base = Path(artifacts_dir)
    if not base.is_dir():
        return [f"artifacts directory not found: {base}"]
    if not isinstance(manifest, dict) or not isinstance(manifest.get("fixtures"), list):
        return ["manifest must contain a fixtures list"]

    errors: list[str] = []
    base_resolved = base.resolve()
    for fixture in manifest["fixtures"]:
        if not isinstance(fixture, dict):
            errors.append("fixture entry must be an object")
            continue
        fid = fixture.get("id")
        exp_fixture = expected_table.get(fid) if isinstance(fid, str) else None
        if not isinstance(exp_fixture, dict):
            errors.append(f"fixture {fid!r}: no entry in the expected artifact table")
            continue
        for kind in ARTIFACT_KINDS:
            exp_artifact = exp_fixture.get(kind)
            artifact = fixture.get(kind)
            if not isinstance(exp_artifact, dict):
                errors.append(f"fixture {fid!r}: expected table is missing {kind}")
                continue
            if not isinstance(artifact, dict):
                errors.append(f"fixture {fid!r}: missing {kind} artifact entry")
                continue

            rel = artifact.get("path")
            size = artifact.get("size_bytes")
            sha = artifact.get("sha256")
            exp_rel = exp_artifact.get("path")
            exp_size = exp_artifact.get("size_bytes")
            exp_sha = exp_artifact.get("sha256")

            if isinstance(sha, str) and sha in EXCLUDED_HASHES:
                errors.append(
                    f"fixture {fid!r}: {kind}.sha256 {sha} is an excluded videoTest "
                    "hash and must not be active"
                )
            if rel != exp_rel or size != exp_size or sha != exp_sha:
                errors.append(
                    f"fixture {fid!r}: {kind} manifest entry does not match the "
                    "expected artifact table"
                )
                continue
            if not isinstance(rel, str) or not rel or Path(rel).is_absolute():
                errors.append(f"fixture {fid!r}: {kind}.path must be a relative path")
                continue
            if not _is_pos_int(size) or not _is_sha256(sha):
                errors.append(
                    f"fixture {fid!r}: {kind} has invalid size_bytes or sha256"
                )
                continue

            target = (base / rel).resolve()
            try:
                target.relative_to(base_resolved)
            except ValueError:
                errors.append(
                    f"fixture {fid!r}: {kind}.path escapes artifacts directory: {rel}"
                )
                continue
            if not target.is_file():
                errors.append(f"fixture {fid!r}: {kind} artifact missing: {rel}")
                continue
            actual_size = target.stat().st_size
            if actual_size != exp_size:
                errors.append(
                    f"fixture {fid!r}: {kind} size mismatch for {rel}: "
                    f"expected {exp_size}, got {actual_size}"
                )
                continue
            actual_sha = _sha256_file(target)
            if actual_sha != exp_sha:
                errors.append(
                    f"fixture {fid!r}: {kind} sha256 mismatch for {rel}: "
                    f"expected {exp_sha}, got {actual_sha}"
                )
    return errors


def check(
    manifest_path: str | os.PathLike[str],
    artifacts_dir: str | os.PathLike[str] | None = None,
    repo_root: str | os.PathLike[str] = ".",
) -> list[str]:
    errors: list[str] = []
    manifest: Any = None
    try:
        with open(manifest_path, "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
    except OSError as exc:
        errors.append(f"cannot read manifest {manifest_path}: {exc}")
    except json.JSONDecodeError as exc:
        errors.append(f"manifest {manifest_path} is not valid JSON: {exc}")

    if manifest is not None:
        errors.extend(validate_manifest(manifest))
    errors.extend(scan_fixtures_tree(repo_root))

    if artifacts_dir is not None:
        if manifest is None:
            errors.append("cannot verify artifacts because the manifest could not be loaded")
        else:
            errors.extend(
                verify_artifacts(manifest, artifacts_dir, expected=ACTIVE_EXPECTED)
            )
    return errors


def build_parser() -> StrictArgumentParser:
    parser = StrictArgumentParser(
        description=(
            "Validate the MIT-clean PSL1GHT fixture manifest and repository hygiene."
        )
    )
    parser.add_argument(
        "--manifest",
        required=True,
        metavar="MANIFEST",
        help="path to fixtures/legal/psl1ght_fc534dab.json",
    )
    parser.add_argument(
        "--artifacts",
        metavar="DIR",
        help="verify elf/self/fake_self files under DIR against the pinned table",
    )
    parser.add_argument(
        "--repo-root",
        default=".",
        metavar="DIR",
        help="repository root whose fixtures/ tree is scanned (default: .)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit a JSON result object",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    errors = check(args.manifest, artifacts_dir=args.artifacts, repo_root=args.repo_root)
    ok = not errors
    if args.json:
        print(
            json.dumps(
                {
                    "ok": ok,
                    "manifest": args.manifest,
                    "repo_root": args.repo_root,
                    "artifacts": args.artifacts,
                    "errors": errors,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    elif ok:
        detail = "active fixtures: rsxtimestamp, threadtest; fixtures tree clean"
        if args.artifacts:
            detail += "; artifacts verified"
        print(f"PASS: {args.manifest} ({detail})")
    else:
        print(f"FAIL: {args.manifest}: {len(errors)} error(s)")
        for error in errors:
            print(f"  - {error}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
