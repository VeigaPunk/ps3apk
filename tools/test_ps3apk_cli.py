#!/usr/bin/env python3
"""Tests for tools/ps3apk_cli.py shared CLI conventions."""

from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ps3apk_cli  # noqa: E402


class StrictArgumentParserTest(unittest.TestCase):
    def make_parser(self) -> ps3apk_cli.StrictArgumentParser:
        parser = ps3apk_cli.StrictArgumentParser(prog="tool")
        parser.add_argument("--a")
        return parser

    def test_duplicate_option_exits_2(self) -> None:
        for argv in (["--a", "1", "--a", "2"], ["--a=1", "--a=2"]):
            with self.subTest(argv=argv):
                with contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as raised:
                        self.make_parser().parse_args(argv)
                self.assertEqual(raised.exception.code, 2)

    def test_repeatable_option_allows_repeats(self) -> None:
        parser = ps3apk_cli.StrictArgumentParser(prog="tool", repeatable=("--answer",))
        parser.add_argument("--answer", action="append", default=[])
        args = parser.parse_args(["--answer", "a=127.0.0.1", "--answer=b=127.0.0.2"])
        self.assertEqual(args.answer, ["a=127.0.0.1", "b=127.0.0.2"])

    def test_abbreviated_option_rejected(self) -> None:
        parser = ps3apk_cli.StrictArgumentParser(prog="tool")
        parser.add_argument("--action")
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as raised:
                parser.parse_args(["--act", "release"])
        self.assertEqual(raised.exception.code, 2)


class WriteAtomicTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="ps3apk-cli-", dir=ps3apk_cli.scratch_dir("tests"))
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_replaces_content_and_keeps_existing_mode(self) -> None:
        path = self.root / "artifact.txt"
        path.write_text("old", encoding="utf-8")
        os.chmod(path, 0o640)
        ps3apk_cli.write_atomic(path, "new")
        self.assertEqual(path.read_text(encoding="utf-8"), "new")
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)

    def test_replace_failure_keeps_old_content_and_removes_temp(self) -> None:
        path = self.root / "artifact.txt"
        path.write_bytes(b"old")
        with mock.patch.object(ps3apk_cli.os, "replace", side_effect=OSError("replace failed")):
            with self.assertRaises(OSError):
                ps3apk_cli.write_atomic(path, "new")
        self.assertEqual(path.read_bytes(), b"old")
        self.assertEqual(list(self.root.iterdir()), [path])


class ScratchDirTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="ps3apk-cli-", dir=ps3apk_cli.scratch_dir("tests"))
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()

    def test_honours_tmpdir(self) -> None:
        tmpdir = self.root / "tmproot"
        with mock.patch.dict(os.environ, {"TMPDIR": str(tmpdir)}):
            with mock.patch.object(ps3apk_cli, "REPO_ROOT", self.repo):
                path = ps3apk_cli.scratch_dir("netlab")
        self.assertEqual(path, tmpdir / "netlab")
        self.assertTrue(path.is_dir())

    def test_without_tmpdir_uses_repo_build_not_tmp(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            with mock.patch.object(ps3apk_cli, "REPO_ROOT", self.repo):
                path = ps3apk_cli.scratch_dir("netlab")
        self.assertEqual(path, self.repo / "build" / "netlab")
        self.assertTrue(path.is_relative_to(self.repo))
        self.assertTrue(path.is_dir())


if __name__ == "__main__":
    unittest.main()
