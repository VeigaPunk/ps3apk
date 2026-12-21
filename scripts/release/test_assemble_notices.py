#!/usr/bin/env python3
"""Tests for scripts/release/assemble_notices.py (stdlib unittest only)."""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import assemble_notices  # noqa: E402
from ps3apk_cli import scratch_dir  # noqa: E402


class AssembleNoticesTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="notices-", dir=scratch_dir("tests"))
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        assets = self.root / "assets"
        self.third = assets / "third-party"
        self.third.mkdir(parents=True)
        self.old = self.third / "old.txt"
        self.old.write_text("old notice", encoding="utf-8")
        for name, value in (("ROOT", self.root), ("ASSET_DIR", assets), ("THIRD_DIR", self.third)):
            patcher = mock.patch.object(assemble_notices, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def add_sources(self) -> None:
        for _, paths in assemble_notices.SIMPLE.values():
            for rel in paths:
                self.add(rel, f"license of {rel}\n")
        self.add(
            "3rdparty/cubeb/cubeb/subprojects/speex/speex_resampler.h",
            "/* Copyright (C) 2007 Jean-Marc Valin */\n",
        )
        self.add("3rdparty/wolfssl/wolfssl/COPYING", "GPLv3\n")
        self.add("3rdparty/wolfssl/wolfssl/LICENSING", "exception\n")

    def add(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def run_main(self, *argv: str) -> int:
        with contextlib.redirect_stdout(io.StringIO()):
            return assemble_notices.main(list(argv))

    def test_missing_source_leaves_notices_alone(self) -> None:
        with self.assertRaises(SystemExit):
            self.run_main()
        self.assertEqual([p.name for p in self.third.iterdir()], ["old.txt"])

    def test_check_writes_nothing_and_a_run_makes_it_pass(self) -> None:
        self.add_sources()
        self.assertEqual(self.run_main("--check"), 1)
        self.assertTrue(self.old.exists())
        self.assertFalse((self.root / "NOTICE").exists())

        self.assertEqual(self.run_main(), 0)
        self.assertFalse(self.old.exists())
        self.assertEqual(self.run_main("--check"), 0)


if __name__ == "__main__":
    unittest.main()
