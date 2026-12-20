#!/usr/bin/env python3
"""Tests for tools/netlab/titles/conformance.py staged local-only reports."""

from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import conformance  # noqa: E402

TITLES_DIR = Path(__file__).resolve().parent
FIXTURE = str(TITLES_DIR.parent / "fixtures" / "local_fixture.py")
STAGES = ("auth_login", "lobby", "matchmaking", "joined_match", "peer_play")
ALL_STAGE_KEYS = {"transport", "endpoint_reachability", *STAGES}
BANNED_KEY_FRAGMENTS = (
    "password",
    "passwd",
    "secret",
    "credential",
    "console_id",
    "consoleid",
    "idps",
    "psid",
    "xuid",
    "npid",
    "auth_cookie",
    "session_key",
    "email",
    "token",
)
BANNED_VALUE_PATTERN = re.compile(
    r"(?i)\b(?:password|passwd|secret|credentials?|console[_ -]?id|idps|psid|xuid|npid|email)\b"
)


def scratch_root() -> str:
    env = os.environ.get("PS3APK_NETLAB_SCRATCH")
    if env:
        os.makedirs(env, exist_ok=True)
        return env
    base = "/fast/scratch/ps3-android-tower"
    if os.path.isdir(base):
        lane = os.path.join(base, "NetFallback.NetlabFixturesWorker")
        os.makedirs(lane, exist_ok=True)
        return lane
    return tempfile.gettempdir()


def new_scratch(prefix: str) -> Path:
    return Path(tempfile.mkdtemp(prefix=prefix, dir=scratch_root()))


def run_cli(argv: list[str]) -> tuple[int, dict, str]:
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        rc = conformance.main(argv)
    text = buffer.getvalue()
    try:
        report = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AssertionError(f"stdout is not pure JSON: {text[:400]!r}") from exc
    return rc, report, text


def assert_output_hygiene(testcase: unittest.TestCase, text: str) -> None:
    for title in ("mw2", "bo1"):
        for host in conformance.EXPECTED_ENDPOINTS[title]:
            testcase.assertNotIn(host, text)
    data = json.loads(text)

    def walk(node, path: str = "$") -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                low = key.lower()
                for fragment in BANNED_KEY_FRAGMENTS:
                    testcase.assertNotIn(fragment, low, f"{path}.{key}")
                walk(value, f"{path}.{key}")
        elif isinstance(node, list):
            for index, item in enumerate(node):
                walk(item, f"{path}[{index}]")
        elif isinstance(node, str):
            testcase.assertIsNone(BANNED_VALUE_PATTERN.search(node), f"sensitive value at {path}: {node!r}")

    walk(data)


def assert_stages_contract(testcase: unittest.TestCase, report: dict, transport: str, reachability: str) -> None:
    testcase.assertEqual(set(report["stages"]), ALL_STAGE_KEYS)
    testcase.assertEqual(report["stages"]["transport"], transport)
    testcase.assertEqual(report["stages"]["endpoint_reachability"], reachability)
    for stage in STAGES:
        testcase.assertEqual(report["stages"][stage], "not_tested")
    testcase.assertIs(report["official_backend_contacted"], False)
    testcase.assertIs(report["live_claim"], False)
    testcase.assertIs(report["rcpn_compatible"], False)


@contextlib.contextmanager
def running_external_fixture(tcp_mode: str = "echo"):
    work = new_scratch("conformance-ext-")
    ready = work / "ready.json"
    log = work / "fixture.jsonl"
    cmd = [
        sys.executable,
        FIXTURE,
        "--host",
        "127.0.0.1",
        "--tcp-port",
        "0",
        "--udp-port",
        "0",
        "--dns-port",
        "0",
        "--answer",
        "ps3test.invalid=127.0.0.1",
        "--ready-file",
        str(ready),
        "--log",
        str(log),
        "--duration",
        "30",
        "--tcp-mode",
        tcp_mode,
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    state = {"proc": proc, "dir": work, "ready": ready, "log": log}
    try:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if ready.exists():
                try:
                    state["readiness"] = json.loads(ready.read_text(encoding="utf-8"))
                    break
                except (OSError, json.JSONDecodeError):
                    pass
            if proc.poll() is not None:
                stderr = proc.stderr.read() if proc.stderr is not None else ""
                raise AssertionError(f"fixture exited early rc={proc.returncode}: {stderr}")
            time.sleep(0.01)
        else:
            raise AssertionError("readiness timeout")
        yield state
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        if proc.stderr is not None:
            proc.stderr.close()
        shutil.rmtree(work, ignore_errors=True)


class TestConformance(unittest.TestCase):
    def test_finalize_never_promotes_claims_from_reachability(self) -> None:
        report = conformance._make_report("mw2", "tools/netlab/titles/mw2.json", "external_endpoints")
        report["details"]["profile_validation"] = {"valid": True, "errors": [], "checks": {"valid": True}}
        report["stages"]["endpoint_reachability"] = "local_fixture_only"
        for stage in STAGES:
            report["stages"][stage] = "pass"
        report["details"]["transport"]["checks"] = {"reachability_open": {"status": "pass"}}
        result = conformance._finalize(report)
        self.assertEqual(result["stages"]["transport"], "pass")
        self.assertEqual(result["stages"]["endpoint_reachability"], "local_fixture_only")
        for stage in STAGES:
            self.assertEqual(result["stages"][stage], "not_tested")
        self.assertIs(result["official_backend_contacted"], False)
        self.assertIs(result["live_claim"], False)
        self.assertIs(result["rcpn_compatible"], False)

    def test_mw2_standalone_passes_and_never_escalates_stages(self) -> None:
        rc, report, text = run_cli(["--title", "mw2"])
        self.assertEqual(rc, 0)
        self.assertEqual(report["title"], "mw2")
        self.assertEqual(report["replacement_server_evidence"], "source_only")
        self.assertTrue(report["ok"])
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["exit_code"], 0)
        assert_stages_contract(self, report, "pass", "local_fixture_only")
        checks = report["details"]["transport"]["checks"]
        for name in (
            "readiness_valid",
            "tcp_echo",
            "udp_echo",
            "dns_synthetic_a",
            "dns_non_match_no_recursion",
            "tcp_failure_mode",
            "fixture_shutdown",
            "fixture_log",
        ):
            self.assertIn(name, checks)
            self.assertEqual(checks[name]["status"], "pass", name)
        self.assertTrue(report["details"]["profile_validation"]["valid"])
        self.assertEqual(report["details"]["profile_validation"]["errors"], [])
        assert_output_hygiene(self, text)

    def test_bo1_standalone_passes_and_reports_not_available(self) -> None:
        rc, report, text = run_cli(["--title", "bo1"])
        self.assertEqual(rc, 0)
        self.assertEqual(report["title"], "bo1")
        self.assertEqual(report["replacement_server_evidence"], "not_available")
        self.assertTrue(report["ok"])
        assert_stages_contract(self, report, "pass", "local_fixture_only")
        self.assertTrue(report["details"]["profile_validation"]["valid"])
        self.assertNotIn("custom_server_available", json.dumps(report))
        assert_output_hygiene(self, text)

    def test_runner_contract_external_endpoints_passes_and_writes_out(self) -> None:
        work = new_scratch("conformance-runner-")
        try:
            out_path = work / "report.json"
            with running_external_fixture("echo") as fx:
                rc, report, text = run_cli(
                    [
                        "--title",
                        "mw2",
                        "--endpoints",
                        str(fx["ready"]),
                        "--out",
                        str(out_path),
                    ]
                )
                self.assertEqual(rc, 0)
                self.assertIsNone(fx["proc"].poll(), "conformance must not stop an externally owned fixture")
                self.assertTrue(out_path.exists())
                self.assertEqual(json.loads(out_path.read_text(encoding="utf-8")), report)
                self.assertEqual(list(work.glob("*.tmp")), [])
            assert_stages_contract(self, report, "pass", "local_fixture_only")
            self.assertEqual(report["replacement_server_evidence"], "source_only")
            self.assertTrue(report["ok"])
            checks = report["details"]["transport"]["checks"]
            self.assertEqual(
                set(checks),
                {
                    "readiness_valid",
                    "tcp_echo",
                    "udp_echo",
                    "dns_synthetic_a",
                    "dns_non_match_no_recursion",
                },
            )
            for check in checks.values():
                self.assertEqual(check["status"], "pass")
            assert_output_hygiene(self, text)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def test_negative_fixture_modes_fail_not_pass(self) -> None:
        for mode in ("fin", "rst"):
            with self.subTest(mode=mode):
                rc, report, text = run_cli(["--title", "mw2", "--fixture-tcp-mode", mode])
                self.assertEqual(rc, 1)
                self.assertFalse(report["ok"])
                self.assertEqual(report["status"], "failed")
                self.assertEqual(report["exit_code"], 1)
                assert_stages_contract(self, report, "fail", "local_fixture_only")
                self.assertEqual(report["details"]["transport"]["checks"]["tcp_echo"]["status"], "fail")
                self.assertIn("tcp_echo", report["details"]["transport"]["failure_reasons"])
                assert_output_hygiene(self, text)
        work = new_scratch("conformance-neg-ext-")
        try:
            out_path = work / "report.json"
            with running_external_fixture("fin") as fx:
                rc, report, text = run_cli(
                    ["--title", "bo1", "--endpoints", str(fx["ready"]), "--out", str(out_path)]
                )
                self.assertEqual(rc, 1)
                self.assertEqual(report["replacement_server_evidence"], "not_available")
                assert_stages_contract(self, report, "fail", "local_fixture_only")
                self.assertFalse(report["ok"])
                self.assertEqual(report["details"]["transport"]["checks"]["tcp_echo"]["status"], "fail")
                self.assertEqual(json.loads(out_path.read_text(encoding="utf-8")), report)
            assert_output_hygiene(self, text)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def test_bad_fixture_invalid_profile_and_bad_endpoints_fail(self) -> None:
        rc, report, text = run_cli(["--title", "mw2", "--fixture", "/bin/false"])
        self.assertEqual(rc, 1)
        self.assertFalse(report["ok"])
        assert_stages_contract(self, report, "fail", "not_tested")
        self.assertEqual(report["details"]["transport"]["checks"]["readiness_valid"]["status"], "fail")
        assert_output_hygiene(self, text)

        work = new_scratch("conformance-badprofile-")
        try:
            bo1 = json.loads((TITLES_DIR / "bo1.json").read_text(encoding="utf-8"))
            mutated = copy.deepcopy(bo1)
            mutated["custom_server"] = "available"
            mutated["custom_server_details"]["status"] = "available"
            mutated["custom_server_details"]["available"] = True
            profile_path = work / "bad_bo1.json"
            profile_path.write_text(json.dumps(mutated), encoding="utf-8")
            out_path = work / "bad_profile_report.json"
            rc, report, text = run_cli(
                ["--title", "bo1", "--profile", str(profile_path), "--out", str(out_path)]
            )
            self.assertEqual(rc, 1)
            self.assertFalse(report["ok"])
            assert_stages_contract(self, report, "fail", "not_tested")
            self.assertEqual(report["replacement_server_evidence"], "not_available")
            self.assertFalse(report["details"]["profile_validation"]["valid"])
            self.assertTrue(report["details"]["profile_validation"]["errors"])
            self.assertEqual(json.loads(out_path.read_text(encoding="utf-8")), report)
            assert_output_hygiene(self, text)

            bad_json = work / "bad_endpoints.json"
            bad_json.write_text("{not json", encoding="utf-8")
            rc, report, text = run_cli(["--title", "mw2", "--endpoints", str(bad_json)])
            self.assertEqual(rc, 1)
            assert_stages_contract(self, report, "fail", "not_tested")
            self.assertFalse(report["ok"])
            self.assertTrue(report["details"]["profile_validation"]["valid"])
            self.assertEqual(report["details"]["transport"]["checks"]["readiness_valid"]["status"], "fail")
            assert_output_hygiene(self, text)

            non_loopback = {
                "schema": "ps3apk.netlab.fixture.readiness.v1",
                "host": "8.8.8.8",
                "loopback_only": True,
                "tcp_port": 1,
                "udp_port": 2,
                "dns_port": 3,
            }
            nl_path = work / "non_loopback.json"
            nl_path.write_text(json.dumps(non_loopback), encoding="utf-8")
            with mock.patch.object(
                socket.socket,
                "connect",
                side_effect=AssertionError("no connection allowed for invalid readiness"),
            ):
                rc, report, text = run_cli(["--title", "mw2", "--endpoints", str(nl_path)])
            self.assertEqual(rc, 1)
            assert_stages_contract(self, report, "fail", "not_tested")
            self.assertEqual(report["details"]["transport"]["checks"]["readiness_valid"]["status"], "fail")
            assert_output_hygiene(self, text)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def test_socket_monkeypatch_no_official_hostname_or_external_connection(self) -> None:
        orig_connect = socket.socket.connect
        orig_connect_ex = socket.socket.connect_ex
        orig_sendto = socket.socket.sendto
        orig_create_connection = socket.create_connection
        orig_getaddrinfo = socket.getaddrinfo
        connect_calls: list[tuple[str, int]] = []
        sendto_calls: list[tuple[str, int]] = []
        getaddrinfo_calls: list[str] = []
        create_connection_calls: list[object] = []
        official = conformance.EXPECTED_ENDPOINTS["mw2"]

        def guarded_connect(self, address):
            host = str(address[0])
            if host in official or not host.startswith("127."):
                raise AssertionError(f"unexpected connect target: {address!r}")
            connect_calls.append((host, int(address[1])))
            return orig_connect(self, address)

        def guarded_connect_ex(self, address):
            host = str(address[0])
            if host in official or not host.startswith("127."):
                raise AssertionError(f"unexpected connect_ex target: {address!r}")
            return orig_connect_ex(self, address)

        def guarded_sendto(self, data, *args):
            address = args[-1]
            host = str(address[0])
            if host in official or not host.startswith("127."):
                raise AssertionError(f"unexpected sendto target: {address!r}")
            sendto_calls.append((host, int(address[1])))
            return orig_sendto(self, data, *args)

        def guarded_create_connection(address, *args, **kwargs):
            create_connection_calls.append(address)
            raise AssertionError(f"create_connection must not be called: {address!r}")

        def guarded_getaddrinfo(host, *args, **kwargs):
            getaddrinfo_calls.append(str(host))
            raise AssertionError(f"getaddrinfo must not be called: {host!r}")

        with mock.patch.object(socket.socket, "connect", new=guarded_connect), mock.patch.object(
            socket.socket, "connect_ex", new=guarded_connect_ex
        ), mock.patch.object(socket.socket, "sendto", new=guarded_sendto), mock.patch.object(
            socket, "create_connection", new=guarded_create_connection
        ), mock.patch.object(socket, "getaddrinfo", new=guarded_getaddrinfo):
            report = conformance.run_conformance("mw2")
        self.assertTrue(report["ok"], report["details"]["transport"]["failure_reasons"])
        assert_stages_contract(self, report, "pass", "local_fixture_only")
        self.assertTrue(connect_calls)
        self.assertTrue(sendto_calls)
        for host, _port in connect_calls + sendto_calls:
            self.assertEqual(host, "127.0.0.1")
            self.assertNotIn(host, official)
        self.assertEqual(getaddrinfo_calls, [])
        self.assertEqual(create_connection_calls, [])
        self.assertIs(orig_connect, socket.socket.connect)
        self.assertIs(orig_sendto, socket.socket.sendto)
        text = json.dumps(report)
        for host in official:
            self.assertNotIn(host, text)

    def test_out_atomic_cleanup_and_auto_workdir(self) -> None:
        root = Path(scratch_root())
        before = {p.name for p in root.glob("conformance-*")}
        work = new_scratch("conformance-out-")
        try:
            out_path = work / "out" / "report.json"
            work_dir = work / "work"
            rc, report, text = run_cli(
                ["--title", "mw2", "--out", str(out_path), "--work-dir", str(work_dir)]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out_path.read_text(encoding="utf-8")), report)
            self.assertEqual(list(out_path.parent.glob("*.tmp")), [])
            self.assertEqual(list(out_path.parent.glob(".readiness-*")), [])
            self.assertFalse((work_dir / "readiness.json").exists())
            self.assertFalse((work_dir / "negative" / "readiness.json").exists())
            self.assertTrue((work_dir / "fixture.jsonl").exists())
            self.assertTrue((work_dir / "negative" / "fixture.jsonl").exists())
            rc, report, text = run_cli(["--title", "bo1"])
            self.assertEqual(rc, 0)
            rc, report, text = run_cli(["--title", "mw2", "--fixture", "/bin/false"])
            self.assertEqual(rc, 1)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        after = {p.name for p in root.glob("conformance-*")}
        self.assertEqual(after - before, set())


if __name__ == "__main__":
    unittest.main()
