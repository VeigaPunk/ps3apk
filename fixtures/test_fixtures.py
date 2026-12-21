#!/usr/bin/env python3
"""Tests for fixtures/check_fixtures.py.

Pure standard library, offline. Temporary files are created via
ps3apk_cli.scratch_dir("tests") ($TMPDIR/tests or <repo>/build/tests).
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from ps3apk_cli import scratch_dir  # noqa: E402

FIXTURES_DIR = Path(__file__).resolve().parent
REPO_ROOT = FIXTURES_DIR.parent
MANIFEST_PATH = FIXTURES_DIR / "legal" / "psl1ght_fc534dab.json"
CHECKER_PATH = FIXTURES_DIR / "check_fixtures.py"


def _load_checker():
    spec = importlib.util.spec_from_file_location("check_fixtures", CHECKER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


checker = _load_checker()


def load_manifest() -> dict:
    with open(MANIFEST_PATH, "r", encoding="utf-8") as handle:
        return json.load(handle)


class FixtureCheckTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="ps3apk-fixtures-", dir=scratch_dir("tests"))
        self.addCleanup(tmp.cleanup)
        self.tmp_path = Path(tmp.name)

    def run_cli(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return subprocess.run(
            [sys.executable, "-B", str(CHECKER_PATH), *args],
            capture_output=True,
            text=True,
            env=env,
            cwd=str(REPO_ROOT),
            check=False,
        )

    def write_small_artifacts(self) -> tuple[dict, dict, Path]:
        artifacts_dir = self.tmp_path / "artifacts"
        manifest: dict = {"fixtures": []}
        expected: dict = {}
        for source_fixture in load_manifest()["fixtures"]:
            fixture_id = source_fixture["id"]
            fixture_entry: dict = {"id": fixture_id}
            expected_entry: dict = {}
            for kind in checker.ARTIFACT_KINDS:
                rel = source_fixture[kind]["path"]
                payload = (
                    f"tiny fixture payload for {fixture_id}/{kind}\n".encode("ascii")
                )
                target = artifacts_dir / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(payload)
                meta = {
                    "path": rel,
                    "size_bytes": len(payload),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
                fixture_entry[kind] = dict(meta)
                expected_entry[kind] = dict(meta)
            manifest["fixtures"].append(fixture_entry)
            expected[fixture_id] = expected_entry
        return manifest, expected, artifacts_dir


class TestRealManifest(FixtureCheckTest):
    def test_real_manifest_passes_repo_root_scan(self) -> None:
        self.assertEqual(checker.validate_manifest(load_manifest()), [])
        result = self.run_cli(
            ["--manifest", str(MANIFEST_PATH), "--repo-root", str(REPO_ROOT)]
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("PASS:", result.stdout)
        self.assertIn("rsxtimestamp", result.stdout)

    def test_real_manifest_json_output_passes(self) -> None:
        result = self.run_cli(
            [
                "--manifest",
                str(MANIFEST_PATH),
                "--repo-root",
                str(REPO_ROOT),
                "--json",
            ]
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["errors"], [])

    def test_usage_error_exits_2(self) -> None:
        result = self.run_cli([])
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stderr.lower())


class TestManifestRejections(FixtureCheckTest):
    def test_tampered_hash_rejected(self) -> None:
        manifest = load_manifest()
        original = manifest["fixtures"][0]["elf"]["sha256"]
        tampered = ("1" if original[0] == "0" else "0") + original[1:]
        manifest["fixtures"][0]["elf"]["sha256"] = tampered
        errors = checker.validate_manifest(manifest)
        self.assertTrue(
            any("elf.sha256 does not match pinned expected value" in e for e in errors),
            errors,
        )

    def test_unknown_fixture_rejected(self) -> None:
        manifest = load_manifest()
        extra = copy.deepcopy(manifest["fixtures"][0])
        extra["id"] = "rsxtest_bump"
        manifest["fixtures"].append(extra)
        errors = checker.validate_manifest(manifest)
        self.assertTrue(
            any("unknown fixture id" in e and "rsxtest_bump" in e for e in errors),
            errors,
        )
        self.assertTrue(any("exactly 2 entries" in e for e in errors), errors)

    def test_excluded_videotest_hash_in_active_rejected(self) -> None:
        for excluded_hash in sorted(checker.EXCLUDED_HASHES):
            manifest = load_manifest()
            manifest["fixtures"][1]["fake_self"]["sha256"] = excluded_hash
            errors = checker.validate_manifest(manifest)
            self.assertTrue(
                any(
                    "excluded videoTest hash" in e and excluded_hash in e
                    for e in errors
                ),
                errors,
            )

    def test_wrong_commit_rejected(self) -> None:
        manifest = load_manifest()
        manifest["upstream"]["commit"] = "0" * 40
        errors = checker.validate_manifest(manifest)
        self.assertTrue(
            any(
                "upstream.commit" in e and checker.PINNED_COMMIT in e
                for e in errors
            ),
            errors,
        )

    def test_missing_videotest_exclusion_rejected(self) -> None:
        manifest = load_manifest()
        manifest["excluded"] = []
        errors = checker.validate_manifest(manifest)
        self.assertTrue(any("excluded" in e for e in errors), errors)

    def test_enabled_network_or_commercial_flag_rejected(self) -> None:
        manifest = load_manifest()
        manifest["fixtures"][0]["network_required"] = True
        manifest["fixtures"][1]["commercial_game"] = True
        manifest["fixtures"][0]["license"] = "GPLv3"
        manifest["fixtures"][1]["license_headers_clean"] = False
        errors = checker.validate_manifest(manifest)
        joined = "\n".join(errors)
        self.assertIn("network_required must be false", joined)
        self.assertIn("commercial_game must be false", joined)
        self.assertIn("license must be 'MIT'", joined)
        self.assertIn("license_headers_clean must be true", joined)


class TestFixturesTreeScan(FixtureCheckTest):
    def test_binary_files_in_fixtures_tree_rejected(self) -> None:
        repo_root = self.tmp_path / "repo"
        fixtures_dir = repo_root / "fixtures"
        legal_dir = fixtures_dir / "legal"
        legal_dir.mkdir(parents=True)
        (legal_dir / MANIFEST_PATH.name).write_text(
            MANIFEST_PATH.read_text(encoding="utf-8"), encoding="utf-8"
        )
        (fixtures_dir / "payload.dat").write_bytes(b"\x7fELF" + b"\x00" * 60)
        (fixtures_dir / "bundle.self").write_bytes(b"not a real self container")
        (fixtures_dir / "container.bin").write_bytes(b"SCE\x00" + b"\x00" * 60)

        errors = checker.scan_fixtures_tree(repo_root)
        joined = "\n".join(errors)
        self.assertIn("payload.dat", joined)
        self.assertIn("forbidden binary magic", joined)
        self.assertIn("bundle.self", joined)
        self.assertIn("forbidden binary extension", joined)
        self.assertIn("container.bin", joined)

        result = self.run_cli(
            ["--manifest", str(MANIFEST_PATH), "--repo-root", str(repo_root)]
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL:", result.stdout)
        self.assertIn("payload.dat", result.stdout)


class TestArtifactVerification(FixtureCheckTest):
    def test_injected_small_artifacts_pass(self) -> None:
        manifest, expected, artifacts_dir = self.write_small_artifacts()
        self.assertEqual(
            checker.verify_artifacts(manifest, artifacts_dir, expected=expected), []
        )

    def test_missing_artifact_fails(self) -> None:
        manifest, expected, artifacts_dir = self.write_small_artifacts()
        missing_rel = manifest["fixtures"][0]["fake_self"]["path"]
        (artifacts_dir / missing_rel).unlink()
        errors = checker.verify_artifacts(manifest, artifacts_dir, expected=expected)
        self.assertTrue(
            any(
                "fake_self artifact missing" in e and "rsxtimestamp" in e
                for e in errors
            ),
            errors,
        )

    def test_content_mismatch_same_size_fails(self) -> None:
        manifest, expected, artifacts_dir = self.write_small_artifacts()
        rel = manifest["fixtures"][0]["elf"]["path"]
        target = artifacts_dir / rel
        data = bytearray(target.read_bytes())
        data[0] ^= 0xFF
        target.write_bytes(bytes(data))
        errors = checker.verify_artifacts(manifest, artifacts_dir, expected=expected)
        self.assertTrue(
            any("elf sha256 mismatch" in e and rel in e for e in errors),
            errors,
        )

    def test_size_mismatch_fails(self) -> None:
        manifest, expected, artifacts_dir = self.write_small_artifacts()
        rel = manifest["fixtures"][1]["self"]["path"]
        target = artifacts_dir / rel
        target.write_bytes(target.read_bytes() + b"!")
        errors = checker.verify_artifacts(manifest, artifacts_dir, expected=expected)
        self.assertTrue(
            any("self size mismatch" in e and rel in e for e in errors),
            errors,
        )

    def test_cli_strict_artifacts_missing_fail(self) -> None:
        empty_dir = self.tmp_path / "empty-artifacts"
        empty_dir.mkdir()
        result = self.run_cli(
            [
                "--manifest",
                str(MANIFEST_PATH),
                "--repo-root",
                str(REPO_ROOT),
                "--artifacts",
                str(empty_dir),
            ]
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("FAIL:", result.stdout)
        self.assertIn("artifact missing", result.stdout)
        self.assertIn(
            "samples/graphics/rsxtimestamp/rsxtimestamp.elf", result.stdout
        )

    def test_cli_rejects_artifacts_with_wrong_bytes(self) -> None:
        artifacts_dir = self.tmp_path / "fake-artifacts"
        manifest = load_manifest()
        for fixture in manifest["fixtures"]:
            for kind in checker.ARTIFACT_KINDS:
                rel = fixture[kind]["path"]
                target = artifacts_dir / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"x")
        result = self.run_cli(
            [
                "--manifest",
                str(MANIFEST_PATH),
                "--repo-root",
                str(REPO_ROOT),
                "--artifacts",
                str(artifacts_dir),
            ]
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("size mismatch", result.stdout)


if __name__ == "__main__":
    unittest.main()
