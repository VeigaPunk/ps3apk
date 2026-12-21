#!/usr/bin/env python3
"""Tests for the snapshot handling of tools/deps/audit/audit.py (stdlib unittest only)."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE))
import audit  # noqa: E402
from ps3apk_cli import scratch_dir  # noqa: E402


class AuditSnapshotTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="audit-test-", dir=scratch_dir("tests"))
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.out = self.root / "reports" / "audit.json"
        self.out.parent.mkdir()

    def test_committed_snapshot_names_no_host_path(self) -> None:
        text = (HERE / "audit-lead.json").read_text(encoding="utf-8")
        self.assertNotRegex(text, r'"/(?:home|Users|root|fast|tmp)/')
        self.assertEqual(json.loads(text)["meta"]["root"], "../../..")

    def test_root_is_relative_only_inside_the_repository(self) -> None:
        self.assertEqual(audit.portable_root(self.root, self.out), "..")
        outside = self.root.parent / "elsewhere.json"
        self.assertEqual(audit.portable_root(self.root, outside), str(self.root))

    def test_check_lists_changed_and_missing_inputs(self) -> None:
        for name in ("same", "changed"):
            (self.root / name).write_text(name, encoding="utf-8")
        hashes = {n: hashlib.sha256(n.encode()).hexdigest() for n in ("same", "changed", "gone")}
        self.out.write_text(
            json.dumps({"meta": {"root": "..", "input_sha256": hashes}}), encoding="utf-8"
        )
        (self.root / "changed").write_text("new", encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(HERE / "audit.py"), "--check", str(self.out)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(
            proc.stdout.splitlines(),
            ["stale audit input: changed: changed", "stale audit input: gone: missing"],
        )

        (self.root / "changed").write_text("changed", encoding="utf-8")
        (self.root / "gone").write_text("gone", encoding="utf-8")
        self.assertEqual(audit.check_snapshot(self.out), [])


if __name__ == "__main__":
    unittest.main()
