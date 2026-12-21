#!/usr/bin/env python3
"""Deterministic synthetic positive/negative tests for tools/gate/run_gate.py."""
from __future__ import annotations

import hashlib
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ps3apk_cli import scratch_dir  # noqa: E402

HERE = Path(__file__).resolve().parent
RUN_GATE = HERE / "run_gate.py"

APK_BYTES = b"ps3apk-synthetic-apk-bytes-v1"
APK_SHA = hashlib.sha256(APK_BYTES).hexdigest()
SOURCE_COMMIT = "a1" * 20
FW_SHA = "f" * 64
BACKEND_CFG = "e" * 64
RSX_ELF_SHA = "9dc85e7dbea46baf5f25eeccacea87167e404d7191f8c079393809ec625fe38a"
VIDEOTEST_ELF_SHA = "e999a3f75e3b96647e9cabb7403b75b14bbb9d9660bd84fa4528cb422fb3afa6"


def png_bytes() -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", 13)
        + b"IHDR"
        + struct.pack(">II", 16, 16)
        + b"\x08\x06\x00\x00\x00"
        + b"\x00\x00\x00\x00"
        + b"\x00" * 16
    )


def ev(t: int, sid: str, cid: str, name: str, fields: dict | None = None) -> dict:
    return {
        "t_mono_ns": t,
        "session_id": sid,
        "client_id": cid,
        "event": name,
        "fields": fields or {},
    }


def evt(t: int, sid: str, cid: str, name: str, fields: dict | None = None) -> dict:
    return ev(t, sid, cid, name, fields)


SID = {"A": "sess-A-001", "B": "sess-B-001"}
CID = {"A": "clientA", "B": "clientB"}


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def write_json(path: Path, obj) -> None:
    write_text(path, json.dumps(obj, indent=2, sort_keys=True) + "\n")


def write_jsonl(path: Path, rows: list[dict]) -> None:
    write_text(path, "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))


def write_bin(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def regenerate_hashes(root: Path) -> None:
    lines = []
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.name != "hashes.sha256":
            rel = p.relative_to(root).as_posix()
            lines.append(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {rel}")
    write_text(root / "hashes.sha256", "\n".join(lines) + "\n")


def manifest_obj() -> dict:
    return {
        "gate_version": "1.0",
        "run_id": "synthetic-run-001",
        "source_commit": SOURCE_COMMIT,
        "apk_sha256": APK_SHA,
        "firmware": {"version": "4.93", "sha256": FW_SHA},
        "clients": {
            "A": {
                "device": {
                    "hardware_class": "physical",
                    "model": "Pixel 8",
                    "serial_hash": "aa" * 16,
                    "abi": "arm64-v8a",
                    "os": "Android 16",
                },
                "account_hash": "a1" * 16,
            },
            "B": {
                "device": {
                    "hardware_class": "physical",
                    "model": "Pixel 8",
                    "serial_hash": "bb" * 16,
                    "abi": "arm64-v8a",
                    "os": "Android 16",
                },
                "account_hash": "b1" * 16,
            },
        },
        "backend": {"type": "RPCN", "server_config_sha256": BACKEND_CFG},
        "titles": {
            "MW2": {
                "title_id": "BLUS30377",
                "media": "disc",
                "app_ver": "01.14",
                "update_sha256": "1" * 64,
                "eboot_sha256": "2" * 64,
                "module": "EBOOT.BIN",
                "apk_sha256": APK_SHA,
                "source_commit": SOURCE_COMMIT,
            },
            "BO1": {
                "title_id": "BLUS30591",
                "media": "disc",
                "app_ver": "01.13",
                "update_sha256": "3" * 64,
                "eboot_sha256": "4" * 64,
                "module": "t5mp_ps3f.self",
                "apk_sha256": APK_SHA,
                "source_commit": SOURCE_COMMIT,
            },
        },
        "redaction": {"verified": True, "method": "regex-scan-and-manual-review"},
    }


def g2_rung_files(rung: str, side: str) -> dict[str, object]:
    """Return {relative_name: bytes_or_str_or_json_obj} for one client rung."""
    sid, cid = SID[side], CID[side]
    events: list[dict] = [ev(0, sid, cid, "session_start")]
    files: dict[str, object] = {}
    if rung == "menu":
        events.append(
            ev(
                1_000_000_000,
                sid,
                cid,
                "boot",
                {"menu": "multiplayer", "mode_class": "multiplayer", "package": "com.armsx3.ps3apk", "activity": ".MainActivity"},
            )
        )
        files["menu.png"] = png_bytes()
    elif rung == "login":
        events.append(ev(1_000_000_000, sid, cid, "boot", {"launch_origin": "ui"}))
        events.append(
            ev(
                2_000_000_000,
                sid,
                cid,
                "net",
                {"state": "RPCN", "event": "login", "connected": True, "logged_in": True},
            )
        )
        files["login.png"] = png_bytes()
    elif rung in ("lobby", "two_peers"):
        base = 1_000_000_000 if side == "A" else 1_200_000_000
        create_or_join = "lobby_create" if side == "A" else "lobby_join"
        events.append(ev(base, sid, cid, "net", {"state": "RPCN", "event": create_or_join, "peer_count": 2}))
        events.append(ev(base + 1_000_000_000, sid, cid, "net", {"event": "roster_update", "peer_count": 1}))
        events.append(ev(base + 1_500_000_000, sid, cid, "net", {"event": "roster_update", "peer_count": 2}))
        files["lobby.png"] = png_bytes()
        files["roster.json"] = {"members": [{"member_hash": "11" * 16}, {"member_hash": "22" * 16}]}
    elif rung == "matchmaking":
        events.append(
            ev(
                1_000_000_000,
                sid,
                cid,
                "net",
                {"event": "match_start", "match_id_hash": "ab" * 16, "peer_count": 2},
            )
        )
        files["match.png"] = png_bytes()
        files["match_meta.json"] = {
            "mode_class": "multiplayer",
            "map_mode_hash": "cd" * 16,
            "match_start_mono_ns": 1_000_000_000,
        }
    elif rung == "synchronized_multiplayer":
        events.append(ev(1_500_000_000, sid, cid, "input", {"source": "controller", "code": "BTN_CROSS", "value": 1, "mapped_pad": "CROSS"}))
        events.append(
            ev(
                1_520_000_000,
                sid,
                cid,
                "frame",
                {"frame_id": 1, "submit_mono_ns": 1_510_000_000, "present_mono_ns": 1_520_000_000, "interval_ms": 16.6, "dropped": False},
            )
        )
        events.append(ev(2_000_000_000, sid, cid, "net", {"event": "match_start", "match_id_hash": "ab" * 16, "peer_count": 2}))
        files["sync.png"] = png_bytes()
        files["sync.json"] = {
            "mode_class": "multiplayer",
            "mutual_visibility": True,
            "kill_observed": {"A": True, "B": True},
            "kill_to_feed_latency_ms": {"A": 800.0, "B": 900.0},
            "score": {"A": 1, "B": 1},
            "input_affects_only_own_player": True,
            "desync": False,
        }
    elif rung == "sustained":
        start = 10_000_000_000
        step = 16_666_667
        n_frames = 360
        rows: list[dict] = [ev(start - 2_000_000, sid, cid, "session_start")]
        for i in range(n_frames):
            present = start + i * step
            rows.append(
                ev(
                    present,
                    sid,
                    cid,
                    "frame",
                    {
                        "frame_id": i,
                        "submit_mono_ns": present - 2_000_000,
                        "present_mono_ns": present,
                        "interval_ms": 16.666667,
                        "dropped": False,
                    },
                )
            )
        for k in range(10):
            t = start + 100_000_000 + k * 500_000_000
            rows.append(
                ev(
                    t,
                    sid,
                    cid,
                    "input",
                    {"source": "controller", "axis": 0, "value": 1, "mapped_pad": "RIGHT_STICK", "transition": "down"},
                )
            )
        rows.sort(key=lambda e: e["t_mono_ns"])
        events = rows
        files["stats.json"] = {
            "duration_s": 1800.0,
            "window_start_mono_ns": 1_000_000_000,
            "window_end_mono_ns": 1_801_000_000_000,
            "frame_count": 108000,
            "mean_fps": 59.95,
            "p99_frame_ms": 18.2,
            "pct_over_33_3ms": 0.05,
            "input_to_photon_p95_ms": 42.0,
            "thermal_drift_pct": 3.5,
        }
        files["thermal.txt"] = "Thermal Status: 0\n"
    elif rung == "reconnect":
        events.append(ev(10_000_000_000, sid, cid, "net", {"event": "disconnect", "peer_count": 0}))
        events.append(ev(13_000_000_000, sid, cid, "net", {"event": "reconnect", "peer_count": 2}))
        events.append(ev(14_000_000_000, sid, cid, "net", {"event": "lobby_rejoin", "peer_count": 2}))
        files["reconnect.png"] = png_bytes()
        files["timeline.jsonl"] = [
            {"t_mono_ns": 10_000_000_000, "event": "net_cut", "client_id": side},
            {"t_mono_ns": 10_500_000_000, "event": "disconnect_detected", "client_id": side},
            {"t_mono_ns": 11_500_000_000, "event": "net_restore", "client_id": side},
            {"t_mono_ns": 13_000_000_000, "event": "rejoined", "client_id": side},
        ]
    elif rung == "save_pause_exit":
        events.append(ev(1_000_000_000, sid, cid, "save", {"slot": "1", "sha256": "ab" * 32}))
        events.append(ev(2_000_000_000, sid, cid, "pause", {"reason": "start_button"}))
        events.append(ev(3_000_000_000, sid, cid, "resume", {"reason": "start_button"}))
        events.append(ev(4_000_000_000, sid, cid, "exit", {"clean": True, "reason": "user_exit"}))
        files["savedata.json"] = {
            "slot": "1",
            "files": [{"path": "savedata/profile.bin", "sha256": "cd" * 32}],
            "reloaded": True,
            "persisted": True,
            "pause_frozen": True,
            "resume_restored": True,
            "state_token_sha256": "ef" * 32,
        }
        files["exit-info.txt"] = "reason=1 (EXIT_SELF)\n"
    else:
        raise ValueError(rung)
    return {"events": events, "files": files}


def build_bundle(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    write_json(root / "manifest.json", manifest_obj())

    # G1
    g1_launch = root / "g1" / "installed_launch"
    write_jsonl(
        g1_launch / "gate_events.jsonl",
        [
            ev(0, SID["A"], CID["A"], "session_start"),
            ev(
                1_000_000_000,
                SID["A"],
                CID["A"],
                "boot",
                {
                    "launch_origin": "ui",
                    "launcher_entry": True,
                    "package": "com.armsx3.ps3apk",
                    "activity": ".MainActivity",
                },
            ),
            ev(2_000_000_000, SID["A"], CID["A"], "exit", {"clean": True, "reason": "user_exit"}),
        ],
    )
    write_text(g1_launch / "logcat.txt", "I PS3APK_GATE: session_start\n")
    write_bin(g1_launch / "before.png", png_bytes())
    write_bin(g1_launch / "after.png", png_bytes())
    write_text(
        g1_launch / "uiautomator.txt",
        '<hierarchy><node package="com.armsx3.ps3apk" bounds="[0,0][100,100]"/></hierarchy>\n',
    )

    g1_fix = root / "g1" / "legal_fixture"
    write_jsonl(
        g1_fix / "gate_events.jsonl",
        [
            ev(0, SID["A"], CID["A"], "session_start"),
            ev(1_000_000_000, SID["A"], CID["A"], "boot", {"launch_origin": "ui"}),
            ev(
                2_000_000_000,
                SID["A"],
                CID["A"],
                "fixture_state",
                {
                    "fixture_id": "rsxtimestamp",
                    "fixture_sha256": RSX_ELF_SHA,
                    "result": "PASS",
                    "commercial_game": False,
                    "network": False,
                },
            ),
            ev(3_000_000_000, SID["A"], CID["A"], "input", {"source": "controller", "code": "BTN_START", "value": 1, "mapped_pad": "START"}),
            ev(3_020_000_000, SID["A"], CID["A"], "frame", {"frame_id": 1, "submit_mono_ns": 3_010_000_000, "present_mono_ns": 3_020_000_000, "interval_ms": 16.6, "dropped": False}),
            ev(4_000_000_000, SID["A"], CID["A"], "exit", {"clean": True, "reason": "fixture_done"}),
        ],
    )
    write_text(g1_fix / "logcat.txt", "I PS3APK_GATE: fixture ok\n")
    write_bin(g1_fix / "frame.png", png_bytes())
    write_text(g1_fix / "fixture_tty.log", "rsxtimestamp done: 1800 frames: PASS\n")

    # G2
    for title, rung_ids in (
        ("MW2", [
            "menu", "login", "lobby", "two_peers", "matchmaking",
            "synchronized_multiplayer", "sustained", "reconnect", "save_pause_exit",
        ]),
        ("BO1", [
            "menu", "login", "lobby", "two_peers", "matchmaking",
            "synchronized_multiplayer", "sustained", "reconnect", "save_pause_exit",
        ]),
    ):
        write_json(
            root / "g2" / title / "run_identity.json",
            {
                "apk_sha256": APK_SHA,
                "source_commit": SOURCE_COMMIT,
                "title_id": manifest_obj()["titles"][title]["title_id"],
            },
        )
        for rung in rung_ids:
            for side, dirname in (("A", "clientA"), ("B", "clientB")):
                d = root / "g2" / title / rung / dirname
                data = g2_rung_files(rung, side)
                write_jsonl(d / "gate_events.jsonl", data["events"])
                write_text(d / "logcat.txt", "I PS3APK_GATE: ok\n")
                for name, content in data["files"].items():
                    if isinstance(content, bytes):
                        write_bin(d / name, content)
                    elif isinstance(content, str):
                        write_text(d / name, content)
                    elif name.endswith(".jsonl"):
                        write_jsonl(d / name, content)
                    else:
                        write_json(d / name, content)
    regenerate_hashes(root)


class GateRunnerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._base_tmp = tempfile.TemporaryDirectory(prefix="gate-test-base-", dir=scratch_dir("tests"))
        cls.base = Path(cls._base_tmp.name) / "evidence"
        build_bundle(cls.base)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._base_tmp.cleanup()

    def make_case(self) -> tuple[tempfile.TemporaryDirectory, Path, Path]:
        td = tempfile.TemporaryDirectory(prefix="gate-test-case-", dir=scratch_dir("tests"))
        root = Path(td.name)
        evidence = root / "evidence"
        shutil.copytree(self.base, evidence)
        apk = root / "app.apk"
        apk.write_bytes(APK_BYTES)
        return td, evidence, apk

    def run_cli(self, ev: Path, apk: Path | None, extra: list[str] | None = None) -> tuple[int, dict, str]:
        args = [sys.executable, str(RUN_GATE), "--evidence", str(ev), "--json"]
        if apk is not None:
            args += ["--apk", str(apk)]
        if extra:
            args += extra
        proc = subprocess.run(args, capture_output=True, text=True, timeout=60)
        verdict = None
        try:
            verdict = json.loads(proc.stdout)
        except Exception:
            pass
        return proc.returncode, verdict, proc.stdout + proc.stderr

    def codes(self, verdict: dict) -> set[str]:
        out = {f["code"] for f in verdict["findings"]}
        for group in ("G1", "MW2", "BO1"):
            for res in verdict["rungs"][group].values():
                out.update(res["reasons"])
        return out

    def test_positive_full_bundle_passes_and_is_deterministic(self) -> None:
        td, ev, apk = self.make_case()
        try:
            rc1, v1, out1 = self.run_cli(ev, apk)
            self.assertEqual(rc1, 0, out1)
            self.assertIsNotNone(v1)
            self.assertEqual(v1["overall_status"], "PASS", v1["findings"])
            self.assertTrue(v1["release_eligible"])
            for group, expected in (("G1", 2), ("MW2", 9), ("BO1", 9)):
                self.assertEqual(len(v1["rungs"][group]), expected)
                for name, res in v1["rungs"][group].items():
                    self.assertEqual(res["status"], "PASS", f"{group}.{name}: {res}")
            rc2, _, out2 = self.run_cli(ev, apk)
            self.assertEqual(rc2, 0)
            self.assertEqual(out1, out2)
        finally:
            td.cleanup()

    def test_missing_rung_evidence_is_blocked(self) -> None:
        td, ev, apk = self.make_case()
        try:
            shutil.rmtree(ev / "g2" / "BO1" / "matchmaking")
            regenerate_hashes(ev)
            rc, v, out = self.run_cli(ev, apk)
            self.assertEqual(rc, 1, out)
            self.assertEqual(v["overall_status"], "BLOCKED")
            self.assertFalse(v["release_eligible"])
            self.assertEqual(v["rungs"]["BO1"]["matchmaking"]["status"], "BLOCKED")
            self.assertIn("MISSING_RUNG_EVIDENCE", self.codes(v))
        finally:
            td.cleanup()

    def test_missing_artifact_is_blocked(self) -> None:
        td, ev, apk = self.make_case()
        try:
            (ev / "g2" / "MW2" / "sustained" / "clientB" / "stats.json").unlink()
            regenerate_hashes(ev)
            rc, v, out = self.run_cli(ev, apk)
            self.assertEqual(rc, 1, out)
            self.assertEqual(v["overall_status"], "BLOCKED")
            self.assertEqual(v["rungs"]["MW2"]["sustained"]["status"], "BLOCKED")
            self.assertIn("MISSING_ARTIFACT", self.codes(v))
        finally:
            td.cleanup()

    def test_stale_sha_in_title_run_identity_fails(self) -> None:
        td, ev, apk = self.make_case()
        try:
            p = ev / "g2" / "BO1" / "run_identity.json"
            obj = json.loads(p.read_text())
            obj["apk_sha256"] = "0" * 64
            write_json(p, obj)
            regenerate_hashes(ev)
            rc, v, out = self.run_cli(ev, apk)
            self.assertEqual(rc, 1, out)
            self.assertEqual(v["overall_status"], "FAIL")
            self.assertIn("STALE_APK_SHA", self.codes(v))
        finally:
            td.cleanup()

    def test_stale_apk_file_fails(self) -> None:
        td, ev, apk = self.make_case()
        try:
            apk.write_bytes(b"different-apk-bytes")
            rc, v, out = self.run_cli(ev, apk)
            self.assertEqual(rc, 1, out)
            self.assertEqual(v["overall_status"], "FAIL")
            self.assertIn("STALE_APK_SHA", self.codes(v))
        finally:
            td.cleanup()

    def test_login_only_cannot_satisfy_matchmaking(self) -> None:
        td, ev, apk = self.make_case()
        try:
            for side, dirname in (("A", "clientA"), ("B", "clientB")):
                d = ev / "g2" / "MW2" / "matchmaking" / dirname
                write_jsonl(
                    d / "gate_events.jsonl",
                    [
                        evt(0, SID[side], CID[side], "session_start"),
                        evt(
                            2_000_000_000,
                            SID[side],
                            CID[side],
                            "net",
                            {"state": "RPCN", "event": "login", "connected": True, "logged_in": True},
                        ),
                    ],
                )
                write_json(d / "match_meta.json", {})
            regenerate_hashes(ev)
            rc, v, out = self.run_cli(ev, apk)
            self.assertEqual(rc, 1, out)
            self.assertEqual(v["rungs"]["MW2"]["matchmaking"]["status"], "FAIL")
            self.assertIn("LOGIN_ONLY_NOT_MATCH", self.codes(v))
            self.assertEqual(v["overall_status"], "FAIL")
        finally:
            td.cleanup()

    def test_wrong_title_id_fails(self) -> None:
        td, ev, apk = self.make_case()
        try:
            p = ev / "manifest.json"
            obj = json.loads(p.read_text())
            obj["titles"]["BO1"]["title_id"] = "BLUS30377"
            write_json(p, obj)
            regenerate_hashes(ev)
            rc, v, out = self.run_cli(ev, apk)
            self.assertEqual(rc, 1, out)
            self.assertEqual(v["overall_status"], "FAIL")
            self.assertIn("WRONG_TITLE", self.codes(v))
        finally:
            td.cleanup()

    def test_emulator_performance_is_preflight_only(self) -> None:
        td, ev, apk = self.make_case()
        try:
            p = ev / "manifest.json"
            obj = json.loads(p.read_text())
            for side in ("A", "B"):
                obj["clients"][side]["device"]["hardware_class"] = "avd"
                obj["clients"][side]["device"]["abi"] = "x86_64"
            write_json(p, obj)
            regenerate_hashes(ev)
            rc, v, out = self.run_cli(ev, apk)
            self.assertEqual(rc, 1, out)
            self.assertEqual(v["overall_status"], "BLOCKED")
            self.assertFalse(v["release_eligible"])
            self.assertEqual(v["rungs"]["MW2"]["sustained"]["status"], "PREFLIGHT_ONLY")
            self.assertIn("EMULATOR_PREFLIGHT_ONLY", self.codes(v))
        finally:
            td.cleanup()

    def test_secret_leak_fails(self) -> None:
        td, ev, apk = self.make_case()
        try:
            log = ev / "g2" / "MW2" / "login" / "clientA" / "logcat.txt"
            log.write_text(log.read_text() + "I rpcn: login user@example.com password=hunter2secret\n")
            regenerate_hashes(ev)
            rc, v, out = self.run_cli(ev, apk)
            self.assertEqual(rc, 1, out)
            self.assertEqual(v["overall_status"], "FAIL")
            self.assertIn("UNREDACTED_ARTIFACT", self.codes(v))
        finally:
            td.cleanup()

    def test_raw_identifier_key_fails(self) -> None:
        td, ev, apk = self.make_case()
        try:
            p = ev / "g2" / "MW2" / "lobby" / "clientA" / "roster.json"
            obj = json.loads(p.read_text())
            obj["members"][0]["psn_id"] = "raw-account"
            write_json(p, obj)
            regenerate_hashes(ev)
            rc, v, out = self.run_cli(ev, apk)
            self.assertEqual(rc, 1, out)
            self.assertEqual(v["overall_status"], "FAIL")
            self.assertIn("RAW_IDENTIFIER_KEY", self.codes(v))
        finally:
            td.cleanup()

    def test_campaign_mode_cannot_satisfy_multiplayer(self) -> None:
        td, ev, apk = self.make_case()
        try:
            p = ev / "g2" / "MW2" / "synchronized_multiplayer" / "clientA" / "sync.json"
            obj = json.loads(p.read_text())
            obj["mode_class"] = "campaign"
            write_json(p, obj)
            regenerate_hashes(ev)
            rc, v, out = self.run_cli(ev, apk)
            self.assertEqual(rc, 1, out)
            self.assertEqual(v["overall_status"], "FAIL")
            self.assertIn("OUT_OF_SCOPE_MODE", self.codes(v))
        finally:
            td.cleanup()

    def test_rpcn_psn_misrepresentation_fails(self) -> None:
        td, ev, apk = self.make_case()
        try:
            p = ev / "manifest.json"
            obj = json.loads(p.read_text())
            obj["backend"]["claims_psn"] = True
            write_json(p, obj)
            regenerate_hashes(ev)
            rc, v, out = self.run_cli(ev, apk)
            self.assertEqual(rc, 1, out)
            self.assertEqual(v["overall_status"], "FAIL")
            self.assertIn("RPCN_PSN_MISREPRESENTATION", self.codes(v))
        finally:
            td.cleanup()

    def test_missing_update_hash_fails(self) -> None:
        td, ev, apk = self.make_case()
        try:
            p = ev / "manifest.json"
            obj = json.loads(p.read_text())
            del obj["titles"]["BO1"]["update_sha256"]
            write_json(p, obj)
            regenerate_hashes(ev)
            rc, v, out = self.run_cli(ev, apk)
            self.assertEqual(rc, 1, out)
            self.assertEqual(v["overall_status"], "FAIL")
            self.assertIn("INVALID_TITLE_HASH", self.codes(v))
        finally:
            td.cleanup()

    def test_malformed_jsonl_fails(self) -> None:
        td, ev, apk = self.make_case()
        try:
            p = ev / "g2" / "MW2" / "menu" / "clientA" / "gate_events.jsonl"
            p.write_text(p.read_text() + "{not json\n")
            regenerate_hashes(ev)
            rc, v, out = self.run_cli(ev, apk)
            self.assertEqual(rc, 1, out)
            self.assertEqual(v["overall_status"], "FAIL")
            self.assertIn("MALFORMED_JSONL", self.codes(v))
        finally:
            td.cleanup()

    def test_threshold_miss_fails(self) -> None:
        td, ev, apk = self.make_case()
        try:
            p = ev / "g2" / "MW2" / "sustained" / "clientA" / "stats.json"
            obj = json.loads(p.read_text())
            obj["p99_frame_ms"] = 21.0
            write_json(p, obj)
            regenerate_hashes(ev)
            rc, v, out = self.run_cli(ev, apk)
            self.assertEqual(rc, 1, out)
            self.assertEqual(v["overall_status"], "FAIL")
            self.assertEqual(v["rungs"]["MW2"]["sustained"]["status"], "FAIL")
            self.assertIn("THRESHOLD_MISS", self.codes(v))
        finally:
            td.cleanup()

    def test_uncleared_fixture_fails(self) -> None:
        td, ev, apk = self.make_case()
        try:
            p = ev / "g1" / "legal_fixture" / "gate_events.jsonl"
            rows = [json.loads(l) for l in p.read_text().splitlines() if l.strip()]
            for row in rows:
                if row["event"] == "fixture_state":
                    row["fields"]["fixture_id"] = "videoTest"
                    row["fields"]["fixture_sha256"] = VIDEOTEST_ELF_SHA
            write_jsonl(p, rows)
            regenerate_hashes(ev)
            rc, v, out = self.run_cli(ev, apk)
            self.assertEqual(rc, 1, out)
            self.assertEqual(v["overall_status"], "FAIL")
            self.assertIn("FIXTURE_NOT_MIT_CLEAN", self.codes(v))
        finally:
            td.cleanup()

    def test_missing_manifest_is_blocked(self) -> None:
        td, ev, apk = self.make_case()
        try:
            (ev / "manifest.json").unlink()
            regenerate_hashes(ev)
            rc, v, out = self.run_cli(ev, apk)
            self.assertEqual(rc, 1, out)
            self.assertEqual(v["overall_status"], "BLOCKED")
            self.assertFalse(v["release_eligible"])
        finally:
            td.cleanup()

    def test_missing_apk_argument_is_blocked(self) -> None:
        td, ev, _apk = self.make_case()
        try:
            rc, v, out = self.run_cli(ev, None)
            self.assertEqual(rc, 1, out)
            self.assertEqual(v["overall_status"], "BLOCKED")
            self.assertFalse(v["release_eligible"])
            self.assertIn("APK_ARTIFACT_NOT_PROVIDED", self.codes(v))
        finally:
            td.cleanup()

    def test_legal_fixture_manifest_matches_gate_spec(self) -> None:
        repo_root = HERE.parents[1]
        manifest_path = repo_root / "fixtures" / "legal" / "psl1ght_fc534dab.json"
        self.assertTrue(manifest_path.is_file(), "fixtures manifest must be present")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        spec = json.loads((HERE / "gate_spec.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["upstream"]["commit"], "fc534dabc8dcf907fccb694385f6e7933bd2873c")
        active = {f["id"]: f for f in manifest["fixtures"]}
        self.assertEqual(set(active.keys()), set(spec["legal_fixtures"].keys()))
        for fid, entry in active.items():
            hashes = {entry[k]["sha256"] for k in ("elf", "self", "fake_self")}
            self.assertEqual(hashes, set(spec["legal_fixtures"][fid]["sha256"]))
            self.assertFalse(entry["commercial_game"])
            self.assertFalse(entry["network_required"])


if __name__ == "__main__":
    unittest.main()
