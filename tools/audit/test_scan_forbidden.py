#!/usr/bin/env python3
"""Unit tests for tools/audit/scan_forbidden.py (stdlib unittest only)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().with_name("scan_forbidden.py")
sys.path.insert(0, str(SCRIPT.parents[1]))
from ps3apk_cli import scratch_dir  # noqa: E402


class ScanForbiddenTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(
            prefix="scan_forbidden_test_", dir=scratch_dir("tests")
        )
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.root = self.base / "root"
        self.root.mkdir()
        self.baseline = self.base / "baseline.json"
        self.write_baseline([])

    # -- helpers ---------------------------------------------------------
    def write(self, rel: str, data: str | bytes) -> Path:
        target = self.root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            data = data.encode("utf-8")
        target.write_bytes(data)
        return target

    def write_baseline(self, entries: list[dict]) -> None:
        self.baseline.write_text(
            json.dumps({"schema": 1, "entries": entries}, ensure_ascii=False),
            encoding="utf-8",
        )

    def run_scan(self, *args: str, json_output: bool = True) -> subprocess.CompletedProcess:
        cmd = [
            sys.executable,
            str(SCRIPT),
            "--root",
            str(self.root),
            "--baseline",
            str(self.baseline),
        ]
        if json_output:
            cmd.append("--json")
        cmd.extend(args)
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return subprocess.run(cmd, capture_output=True, text=True, env=env)

    def findings(self, proc: subprocess.CompletedProcess) -> list[dict]:
        return json.loads(proc.stdout)["findings"]

    # -- tests -----------------------------------------------------------
    def test_clean_tree_passes(self) -> None:
        self.write("README.md", "# Clean tree\nNo forbidden references.\n")
        self.write("android/app/src/main/App.kt", "package app\nclass App\n")
        self.write("tools/helper.py", "print('hello')\n")
        proc = self.run_scan()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["clean"])
        self.assertEqual(data["findings"], [])
        self.assertEqual(data["summary"]["total"], 0)

    def test_proprietary_blob_extensions_and_magic(self) -> None:
        self.write("firmware/PS3UPDAT.PUP", b"PS3UPDAT.PUP\x00payload")
        self.write("games/game.pkg", b"\x7fPKG\x00payload")
        self.write("bin/fake.self", b"SCE\x00\x00\x00\x00\x02payload")
        self.write("bin/fake2.bin", b"PS3UPDAT.PUP\x00payload")
        self.write("games/disc.dat", b"SCE\x00\x00\x00\x00\x02")
        proc = self.run_scan()
        self.assertEqual(proc.returncode, 1)
        findings = self.findings(proc)
        blob_paths = {
            f["path"] for f in findings if f["rule"] == "proprietary_blob"
        }
        self.assertEqual(
            blob_paths,
            {
                "firmware/PS3UPDAT.PUP",
                "games/game.pkg",
                "bin/fake.self",
                "bin/fake2.bin",
                "games/disc.dat",
            },
        )

    def test_signing_keys_reported(self) -> None:
        self.write("keys/testkey.pk8", b"dummy-key-material")
        self.write(
            "keys/server.pem",
            "-----BEGIN RSA PRIVATE KEY-----\nMIIESECRETKEYDATA\n-----END RSA PRIVATE KEY-----\n",
        )
        self.write(
            "notes.txt",
            "embedded key:\n-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n",
        )
        self.write("keys/store.jks", b"\xfe\xed\xfe\xed")
        proc = self.run_scan()
        self.assertEqual(proc.returncode, 1)
        findings = self.findings(proc)
        sig = [f for f in findings if f["rule"] == "signing_key"]
        paths = {f["path"] for f in sig}
        self.assertEqual(
            paths,
            {"keys/testkey.pk8", "keys/server.pem", "notes.txt", "keys/store.jks"},
        )
        for finding in sig:
            self.assertNotIn("MIIESECRETKEYDATA", finding["evidence"])
            self.assertNotIn("OPENSSH", finding["evidence"])
            self.assertLessEqual(len(finding["evidence"]), 96)
        # the PEM body must never appear in raw output
        self.assertNotIn("MIIESECRETKEYDATA", proc.stdout)

    def test_project_discord_and_sdk_references(self) -> None:
        self.write(
            "android/app/src/main/DiscordPresence.kt",
            'val client = "discord-rpc"\n',
        )
        self.write(
            "android/app/build.gradle.kts",
            'implementation("com.google.android.gms:play-services-auth:1.0")\n',
        )
        self.write(
            "android/app/src/main/analytics.kt",
            'val tracker = "FirebaseCrashlytics"\n',
        )
        # upstream trees are exempt for project-scoped rules in default scope
        self.write("rpcs3/rpcs3qt/_discord_utils.cpp", "// discord rich presence\n")
        self.write("3rdparty/discord-rpc/CMakeLists.txt", "# discord-rpc\n")
        self.write("ios/app/Bridge/Bridge.swift", "// discord\n")
        proc = self.run_scan()
        self.assertEqual(proc.returncode, 1)
        sdk = [
            f
            for f in self.findings(proc)
            if f["rule"] == "discord_or_proprietary_sdk"
        ]
        paths = {f["path"] for f in sdk}
        self.assertEqual(
            paths,
            {
                "android/app/src/main/DiscordPresence.kt",
                "android/app/build.gradle.kts",
                "android/app/src/main/analytics.kt",
            },
        )

    def test_project_remote_play_streaming_references(self) -> None:
        self.write(
            "android/app/src/main/RemotePlayHost.kt", 'val mode = "remote play"\n'
        )
        self.write("android/app/src/main/ZeroFgCard.kt", 'val z = "ZeroFG"\n')
        self.write("tools/stream.py", 'subprocess.run(["scrcpy"])\n')
        self.write("android/app/src/main/Safe.kt", 'val x = "hello"\n')
        # PS3 system API module inside upstream rpcs3/ must not be reported
        self.write(
            "rpcs3/Emu/Cell/Modules/cellRemotePlay.cpp",
            "// cellRemotePlay PS3 system API\n",
        )
        proc = self.run_scan()
        self.assertEqual(proc.returncode, 1)
        rp = [
            f for f in self.findings(proc) if f["rule"] == "remote_play_streaming"
        ]
        paths = {f["path"] for f in rp}
        self.assertEqual(
            paths,
            {
                "android/app/src/main/RemotePlayHost.kt",
                "android/app/src/main/ZeroFgCard.kt",
                "tools/stream.py",
            },
        )

    def test_mentions_are_counted_but_not_reported(self) -> None:
        self.write("README.md", "Remote play, Discord and ZeroFG are excluded.\n")
        self.write("tools/a.py", "# no scrcpy here\nx = 1\n")
        self.write(
            "android/src/a.cpp",
            "// moonlight\n/* zerofg\n   discord\n*/\nint x;\n",
        )
        proc = self.run_scan()
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertEqual(
            json.loads(proc.stdout)["summary"]["not_integration"],
            {
                "documentation": 2,
                "inventory": 0,
                "comment": 4,
                "switched_off": 0,
                "reviewed_line": 0,
            },
        )

    def test_code_next_to_comments_is_reported(self) -> None:
        self.write(
            "android/src/a.cpp",
            "/* note */ start_scrcpy();\n"
            "*remote_play = 1;\n"
            "/* open\n"
            "close */ zerofg();\n"
            "discord(); // off\n",
        )
        proc = self.run_scan()
        self.assertEqual([f["line"] for f in self.findings(proc)], [1, 2, 4, 5])

    def test_switched_off_feature_is_reported_once_enabled(self) -> None:
        cmake = (
            'option(ARMSX3_ENABLE_REMOTE_PLAY "Build remote play" %s)\n'
            "if(ARMSX3_ENABLE_REMOTE_PLAY)\n"
            "    if(WIN32)\n"
            "    endif()\n"
            "    target_sources(core PRIVATE src/remote_play.cpp)\n"
            "else()\n"
            "    target_compile_definitions(core PRIVATE ARMSX3_NO_REMOTE_PLAY)\n"
            "endif()\n"
        )
        self.write(
            "android/src/remote_play.cpp",
            "#ifndef ARMSX3_NO_REMOTE_PLAY\nvoid remote_play_run() {}\n#endif\n",
        )
        self.write("android/configure.sh", "cmake -DARMSX3_ENABLE_REMOTE_PLAY=OFF .\n")
        self.write("android/CMakeLists.txt", cmake % "OFF")
        proc = self.run_scan()
        self.assertEqual(proc.returncode, 0, proc.stdout)

        self.write("android/CMakeLists.txt", cmake % "ON")
        reported = {(f["path"], f["line"]) for f in self.findings(self.run_scan())}
        self.assertEqual(
            reported,
            {
                ("android/CMakeLists.txt", 1),
                ("android/CMakeLists.txt", 2),
                ("android/CMakeLists.txt", 5),
                ("android/src/remote_play.cpp", 2),
            },
        )

        # Turning the switch on from outside, or using the feature outside the
        # guard (including in its else branch), is reported as well.
        self.write("android/configure.sh", "cmake -DARMSX3_ENABLE_REMOTE_PLAY=ON .\n")
        self.write(
            "android/CMakeLists.txt",
            cmake % "OFF" + "if(ARMSX3_ENABLE_REMOTE_PLAY)\nelse()\nadd(remote_play)\nendif()\n",
        )
        reported = {(f["path"], f["line"]) for f in self.findings(self.run_scan())}
        self.assertEqual(
            reported, {("android/configure.sh", 1), ("android/CMakeLists.txt", 11)}
        )

    def test_feature_exceptions_do_not_cover_keys_or_ids(self) -> None:
        secret = (
            "# -----BEGIN RSA PRIVATE KEY-----\n"
            "# console_psid = 0000000100850001aabbccddeeff0011\n"
        )
        for rel in ("NOTES.md", "tools/x.py", "tools/deps/audit/audit.py"):
            self.write(rel, secret)
        rules = {(f["path"], f["rule"]) for f in self.findings(self.run_scan())}
        self.assertEqual(len(rules), 6)

    def test_repository_is_clean(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(SCRIPT.parents[2]), "--json"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, json.dumps(self.findings(proc), indent=1))

    def test_fixed_psid_detected_and_zero_allowed(self) -> None:
        self.write(
            "android/app/src/main/Config.kt",
            'val console_psid = "0000000100850001aabbccddeeff0011"\n',
        )
        self.write(
            "android/app/src/main/Const.kt",
            'const val PSID = "00112233445566778899aabbccddeeff"\n',
        )
        self.write(
            "android/app/src/main/Zero.yml",
            "Console PSID: 0x00000000000000000000000000000000\n",
        )
        # upstream default config handling is exempt
        self.write(
            "rpcs3/Emu/system_config.h",
            'cfg::uint128 console_psid{this, "Console PSID", get_random_psid()};\n',
        )
        proc = self.run_scan()
        self.assertEqual(proc.returncode, 1)
        psid = [f for f in self.findings(proc) if f["rule"] == "fixed_psid"]
        paths = {f["path"] for f in psid}
        self.assertEqual(
            paths,
            {"android/app/src/main/Config.kt", "android/app/src/main/Const.kt"},
        )
        for finding in psid:
            self.assertNotIn("0000000100850001aabbccddeeff0011", finding["evidence"])
            self.assertNotIn("00112233445566778899aabbccddeeff", finding["evidence"])
            self.assertLessEqual(len(finding["evidence"]), 96)
        self.assertNotIn("0000000100850001aabbccddeeff0011", proc.stdout)

    def test_allowlist_exempts_pinned_baseline_and_flags_tamper(self) -> None:
        blob = b"SCE\x00\x00\x00\x00\x02baseline-binary"
        self.write("bin/test/spurs_test.self", blob)
        digest = hashlib.sha256(blob).hexdigest()
        self.write_baseline(
            [
                {
                    "rule": "proprietary_blob",
                    "path": "bin/test/spurs_test.self",
                    "sha256": digest,
                    "reason": "upstream test fixture",
                }
            ]
        )
        proc = self.run_scan()
        self.assertEqual(proc.returncode, 0, proc.stdout)
        data = json.loads(proc.stdout)
        self.assertTrue(data["clean"])
        self.assertEqual(data["findings"], [])

        # Tampering changes the hash: the allowlist entry no longer applies.
        self.write("bin/test/spurs_test.self", blob + b"tampered")
        proc2 = self.run_scan()
        self.assertEqual(proc2.returncode, 1)
        data2 = json.loads(proc2.stdout)
        self.assertFalse(data2["clean"])
        self.assertEqual(len(data2["findings"]), 1)
        finding = data2["findings"][0]
        self.assertEqual(finding["rule"], "proprietary_blob")
        self.assertEqual(finding["path"], "bin/test/spurs_test.self")
        self.assertTrue(finding.get("baseline_mismatch"))
        self.assertEqual(data2["summary"]["baseline_hash_mismatches"], 1)

    def test_allowlist_requires_exact_hash_for_text_findings(self) -> None:
        content = "add_subdirectory(discord-rpc)\n"
        self.write("CMakeLists.txt", content)
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        self.write_baseline(
            [
                {
                    "rule": "discord_or_proprietary_sdk",
                    "path": "CMakeLists.txt",
                    "sha256": digest,
                    "reason": "inherited upstream build option",
                }
            ]
        )
        proc = self.run_scan()
        self.assertEqual(proc.returncode, 0, proc.stdout)

        self.write("CMakeLists.txt", content + "# modified upstream file\n")
        proc2 = self.run_scan()
        self.assertEqual(proc2.returncode, 1)
        data2 = json.loads(proc2.stdout)
        self.assertTrue(
            any(f["path"] == "CMakeLists.txt" for f in data2["findings"])
        )

    def test_scope_project_skips_upstream_trees(self) -> None:
        self.write(
            "rpcs3/Emu/Cell/Modules/cellRemotePlay.cpp", "// remote play API\n"
        )
        self.write("3rdparty/discord-rpc/README.md", "discord rpc\n")
        self.write("bin/test/spurs_test.self", b"SCE\x00\x00\x00\x00\x02")

        data_all = json.loads(self.run_scan("--scope", "all").stdout)
        self.assertEqual(
            {f["rule"] for f in data_all["findings"]}, {"proprietary_blob"}
        )
        data_proj = json.loads(self.run_scan("--scope", "project").stdout)
        self.assertEqual(
            {f["rule"] for f in data_proj["findings"]}, {"proprietary_blob"}
        )

        (self.root / "bin/test/spurs_test.self").unlink()
        self.write("3rdparty/bad/server.pem", "-----BEGIN PRIVATE KEY-----\nabc\n")
        proc_proj = self.run_scan("--scope", "project")
        self.assertEqual(proc_proj.returncode, 0, proc_proj.stdout)
        proc_all = self.run_scan("--scope", "all")
        self.assertEqual(proc_all.returncode, 1)
        self.assertEqual(
            {f["rule"] for f in self.findings(proc_all)}, {"signing_key"}
        )

    def test_deterministic_ordering_and_redaction(self) -> None:
        self.write(
            "z/Config.kt",
            'val console_psid = "0000000100850001aabbccddeeff0011"\n',
        )
        self.write("a/Notes.txt", "discord and remote play\n")
        self.write(
            "a/b/Key.txt", "-----BEGIN EC PRIVATE KEY-----\nSECRETKEYDATA\n"
        )
        proc = self.run_scan()
        self.assertEqual(proc.returncode, 1)
        data = json.loads(proc.stdout)
        keys = [(f["path"], f["line"], f["rule"]) for f in data["findings"]]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(len(keys), len(set(keys)))
        self.assertNotIn("SECRETKEYDATA", proc.stdout)
        self.assertNotIn("0000000100850001aabbccddeeff0011", proc.stdout)

    def test_binary_files_are_not_text_scanned(self) -> None:
        self.write(
            "assets/blob.dat",
            b"\x00discord remote play 0000000100850001aabbccddeeff0011\x00",
        )
        proc = self.run_scan()
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertTrue(json.loads(proc.stdout)["clean"])

    def test_show_baseline_reports_state(self) -> None:
        blob = b"SCE\x00\x00\x00\x00\x02"
        self.write("bin/test/spurs_test.self", blob)
        digest = hashlib.sha256(blob).hexdigest()
        self.write_baseline(
            [
                {
                    "rule": "proprietary_blob",
                    "path": "bin/test/spurs_test.self",
                    "sha256": digest,
                    "reason": "fixture",
                }
            ]
        )
        proc = self.run_scan("--show-baseline")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(len(data["entries"]), 1)
        self.assertEqual(data["entries"][0]["state"], "hash_ok")

    def test_usage_errors_exit_2(self) -> None:
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--root",
                str(self.root),
                "--scope",
                "bogus",
            ],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(proc.returncode, 2)
        proc2 = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--root",
                str(self.root / "missing"),
            ],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(proc2.returncode, 2)


if __name__ == "__main__":
    unittest.main()
