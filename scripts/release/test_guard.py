#!/usr/bin/env python3
"""Narrow tests for scripts/release/guard.py."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from ps3apk_cli import scratch_dir  # noqa: E402

HERE = Path(__file__).resolve().parent
GUARD = HERE / "guard.py"

APK_BYTES = b"guard-test-apk-bytes"
APK_SHA = hashlib.sha256(APK_BYTES).hexdigest()
SRC = "b2" * 20

RUNG_NAMES = {
    "G1": ["installed_launch", "legal_fixture"],
    "MW2": [
        "menu",
        "login",
        "lobby",
        "two_peers",
        "matchmaking",
        "synchronized_multiplayer",
        "sustained",
        "reconnect",
        "save_pause_exit",
    ],
    "BO1": [
        "menu",
        "login",
        "lobby",
        "two_peers",
        "matchmaking",
        "synchronized_multiplayer",
        "sustained",
        "reconnect",
        "save_pause_exit",
    ],
}


def pass_verdict() -> dict:
    return {
        "schema": "ps3apk.gate.verdict.v1",
        "gate_version": "1.0",
        "overall_status": "PASS",
        "release_eligible": True,
        "identity": {
            "apk_sha256": APK_SHA,
            "apk_sha256_verified": True,
            "source_commit": SRC,
            "firmware": {"version": "4.93", "sha256": "f" * 64},
            "titles": {
                "MW2": {
                    "title_id": "BLUS30377",
                    "update_sha256": "1" * 64,
                    "eboot_sha256": "2" * 64,
                    "apk_sha256": APK_SHA,
                    "source_commit": SRC,
                },
                "BO1": {
                    "title_id": "BLUS30591",
                    "update_sha256": "3" * 64,
                    "eboot_sha256": "4" * 64,
                    "apk_sha256": APK_SHA,
                    "source_commit": SRC,
                },
            },
        },
        "title_identity": {"MW2": {"status": "PASS"}, "BO1": {"status": "PASS"}},
        "rungs": {
            group: {name: {"status": "PASS", "reasons": []} for name in names}
            for group, names in RUNG_NAMES.items()
        },
    }


class ReleaseGuardTest(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="release-guard-test-", dir=scratch_dir("tests"))
        self.root = Path(self._td.name)
        self.apk = self.root / "app.apk"
        self.apk.write_bytes(APK_BYTES)

    def tearDown(self) -> None:
        self._td.cleanup()

    def write_verdict(self, obj: dict | None) -> Path:
        path = self.root / "verdict.json"
        if obj is not None:
            path.write_text(json.dumps(obj), encoding="utf-8")
        return path

    def run_guard(self, *args: str) -> tuple[int, dict, str]:
        proc = subprocess.run(
            [sys.executable, str(GUARD), *args, "--json"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        try:
            decision = json.loads(proc.stdout)
        except Exception:
            decision = {}
        return proc.returncode, decision, proc.stdout + proc.stderr

    def test_no_verdict_refuses_release(self) -> None:
        rc, d, out = self.run_guard("--action", "release", "--apk", str(self.apk), "--source-commit", SRC)
        self.assertEqual(rc, 1, out)
        self.assertFalse(d["allowed"])
        self.assertIn("NO_VERDICT", " ".join(d["refusals"]))
        self.assertFalse(d["network_access"])
        self.assertEqual(d["uploads_performed"], 0)

    def test_open_gates_refuse_release_and_remote(self) -> None:
        obj = pass_verdict()
        obj["overall_status"] = "BLOCKED"
        obj["release_eligible"] = False
        obj["rungs"]["MW2"]["sustained"]["status"] = "PREFLIGHT_ONLY"
        path = self.write_verdict(obj)
        for action in ("release", "remote"):
            rc, d, out = self.run_guard(
                "--verdict", str(path), "--action", action, "--apk", str(self.apk), "--source-commit", SRC
            )
            self.assertNotEqual(rc, 0, out)
            self.assertFalse(d["allowed"])
            joined = " ".join(d["refusals"])
            self.assertIn("GATES_NOT_PASSED", joined)
            self.assertIn("OPEN_RUNG: MW2.sustained=PREFLIGHT_ONLY", joined)

    def test_pass_verdict_allows_local_release_plan_only(self) -> None:
        path = self.write_verdict(pass_verdict())
        rc, d, out = self.run_guard(
            "--verdict", str(path), "--action", "release", "--apk", str(self.apk), "--source-commit", SRC
        )
        self.assertEqual(rc, 0, out)
        self.assertTrue(d["allowed"])
        self.assertFalse(d["network_access"])
        self.assertEqual(d["uploads_performed"], 0)
        self.assertEqual(d["apk_sha256"], APK_SHA)

    def test_remote_is_always_refused_even_when_gates_pass(self) -> None:
        path = self.write_verdict(pass_verdict())
        rc, d, out = self.run_guard(
            "--verdict", str(path), "--action", "remote", "--apk", str(self.apk), "--source-commit", SRC
        )
        self.assertNotEqual(rc, 0, out)
        self.assertFalse(d["allowed"])
        self.assertIn("REMOTE_OPERATIONS_DISABLED", " ".join(d["refusals"]))

    def test_stale_apk_refused(self) -> None:
        path = self.write_verdict(pass_verdict())
        other = self.root / "other.apk"
        other.write_bytes(b"stale-apk")
        rc, d, out = self.run_guard(
            "--verdict", str(path), "--action", "release", "--apk", str(other), "--source-commit", SRC
        )
        self.assertEqual(rc, 1, out)
        self.assertIn("STALE_APK_SHA", " ".join(d["refusals"]))

    def test_mismatched_source_commit_refused(self) -> None:
        path = self.write_verdict(pass_verdict())
        rc, d, out = self.run_guard(
            "--verdict", str(path), "--action", "release", "--apk", str(self.apk), "--source-commit", "c3" * 20
        )
        self.assertEqual(rc, 1, out)
        self.assertIn("SOURCE_COMMIT_MISMATCH", " ".join(d["refusals"]))

    def test_guard_never_imports_network_modules(self) -> None:
        text = GUARD.read_text(encoding="utf-8")
        for forbidden in ("import socket", "import urllib", "import http", "import requests", "subprocess", "git push"):
            self.assertNotIn(forbidden, text)

    def test_duplicate_action_option_exits_2(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(GUARD), "--action", "release", "--action", "remote"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
