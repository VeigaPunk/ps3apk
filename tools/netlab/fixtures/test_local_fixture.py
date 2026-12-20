#!/usr/bin/env python3
"""Deterministic tests for tools/netlab/fixtures/local_fixture.py.

No fixed ports and no external network access are used.  Scratch files live
under PS3APK_NETLAB_SCRATCH or /fast/scratch/ps3-android-tower/<lane>.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import local_fixture  # noqa: E402

FIXTURE = str(Path(__file__).resolve().parent / "local_fixture.py")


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


def wait_readiness(proc: subprocess.Popen[str], ready_path: Path, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if ready_path.exists():
            try:
                data = json.loads(ready_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except (OSError, json.JSONDecodeError):
                pass
        if proc.poll() is not None:
            stderr = proc.stderr.read() if proc.stderr is not None else ""
            raise AssertionError(f"fixture exited before readiness rc={proc.returncode}: {stderr}")
        time.sleep(0.01)
    raise AssertionError("timed out waiting for readiness JSON")


@contextlib.contextmanager
def running_fixture(
    extra_args: tuple[str, ...] = (),
    answers: tuple[str, ...] = ("ps3test.invalid=127.0.0.1",),
    duration: str = "30",
    tcp_mode: str = "echo",
    wait: bool = True,
):
    work = Path(tempfile.mkdtemp(prefix="fixture-test-", dir=scratch_root()))
    ready_path = work / "ready.json"
    log_path = work / "fixture.jsonl"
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
        "--ready-file",
        str(ready_path),
        "--log",
        str(log_path),
        "--duration",
        duration,
        "--tcp-mode",
        tcp_mode,
    ]
    for answer in answers:
        cmd.extend(["--answer", answer])
    cmd.extend(extra_args)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    state = {
        "proc": proc,
        "dir": work,
        "ready_path": ready_path,
        "log_path": log_path,
        "readiness": None,
        "cmd": cmd,
    }
    try:
        if wait:
            state["readiness"] = wait_readiness(proc, ready_path)
        yield state
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
        import shutil

        shutil.rmtree(work, ignore_errors=True)


def terminate_and_wait(proc: subprocess.Popen[str], timeout: float = 5.0) -> int:
    proc.send_signal(signal.SIGTERM)
    return proc.wait(timeout=timeout)


def read_jsonl(path: Path) -> list[dict]:
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records


def tcp_echo(port: int, payload: bytes, chunks: list[bytes] | None = None) -> bytes:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(2.0)
        sock.connect(("127.0.0.1", port))
        for chunk in chunks if chunks is not None else [payload]:
            sock.sendall(chunk)
        sock.shutdown(socket.SHUT_WR)
        received = bytearray()
        while True:
            part = sock.recv(4096)
            if not part:
                break
            received.extend(part)
        return bytes(received)


def udp_exchange(port: int, payload: bytes, timeout: float = 1.0) -> bytes:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        sock.sendto(payload, ("127.0.0.1", port))
        data, peer = sock.recvfrom(65535)
        if not peer[0].startswith("127."):
            raise AssertionError(f"unexpected peer {peer}")
        return data


def dns_query(port: int, qname: str, txid: int = 0x1234, qtype: int = 1, timeout: float = 1.0) -> bytes:
    query = local_fixture.build_dns_query(txid, qname, qtype, 1)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        sock.sendto(query, ("127.0.0.1", port))
        data, _peer = sock.recvfrom(4096)
        return data


def expect_dns_timeout(testcase: unittest.TestCase, port: int, qname: str, qtype: int = 1, raw: bytes | None = None) -> None:
    payload = raw if raw is not None else local_fixture.build_dns_query(0x2222, qname, qtype, 1)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(0.25)
        sock.sendto(payload, ("127.0.0.1", port))
        with testcase.assertRaises(socket.timeout):
            sock.recvfrom(4096)


class TestFixture(unittest.TestCase):
    def test_tcp_echo_byte_exact_and_jsonl_log(self) -> None:
        payload = bytes(range(256)) + b"\x00\xffTCP-MARKER" + bytes(reversed(range(256)))
        with running_fixture() as fx:
            readiness = fx["readiness"]
            self.assertEqual(readiness["host"], "127.0.0.1")
            port = readiness["tcp_port"]
            chunks = [payload[:17], payload[17:300], payload[300:]]
            echoed = tcp_echo(port, payload, chunks)
            self.assertEqual(echoed, payload)
            rc = terminate_and_wait(fx["proc"])
            self.assertEqual(rc, 0)
            self.assertFalse(fx["ready_path"].exists())
            records = read_jsonl(fx["log_path"])
            log_bytes = fx["log_path"].read_bytes()
        self.assertEqual(records[0]["event"], "fixture_start")
        echoes = [r for r in records if r["event"] == "tcp_echo"]
        self.assertTrue(echoes)
        self.assertEqual(sum(r["bytes"] for r in echoes), len(payload))
        for record in echoes:
            self.assertEqual(record["schema"], local_fixture.SCHEMA_LOG)
            self.assertEqual(record["service"], "tcp")
            self.assertEqual(record["peer"].split(":")[0], "127.0.0.1")
            self.assertEqual(len(record["sha256"]), 64)
            self.assertIsInstance(record["monotonic_ns"], int)
            self.assertNotIn("payload", record)
        closes = [r for r in records if r["event"] == "tcp_close"]
        self.assertEqual(len(closes), 1)
        self.assertEqual(closes[0]["total_bytes"], len(payload))
        self.assertEqual(closes[0]["sha256"], hashlib.sha256(payload).hexdigest())
        self.assertTrue(any(r["event"] == "tcp_accept" and r["peer"].startswith("127.0.0.1:") for r in records))
        stop = [r for r in records if r["event"] == "fixture_stop"][-1]
        self.assertEqual(stop["reason"], "signal:SIGTERM")
        self.assertEqual(stop["lingering_threads"], 0)
        self.assertNotIn(b"TCP-MARKER", log_bytes)
        self.assertNotIn(b"payload", log_bytes)

    def test_udp_echo_byte_exact_and_jsonl_log(self) -> None:
        payload = b"\x00\x01UDP-MARKER" + bytes(range(256)) * 2
        with running_fixture() as fx:
            port = fx["readiness"]["udp_port"]
            self.assertEqual(udp_exchange(port, payload), payload)
            echo2 = b"second-datagram\x00\xff"
            self.assertEqual(udp_exchange(port, echo2), echo2)
            rc = terminate_and_wait(fx["proc"])
            self.assertEqual(rc, 0)
            records = read_jsonl(fx["log_path"])
            log_bytes = fx["log_path"].read_bytes()
        udp_echoes = [r for r in records if r["event"] == "udp_echo"]
        self.assertEqual(len(udp_echoes), 2)
        first = udp_echoes[0]
        self.assertEqual(first["service"], "udp")
        self.assertEqual(first["peer"].split(":")[0], "127.0.0.1")
        self.assertEqual(first["bytes"], len(payload))
        self.assertEqual(first["sha256"], hashlib.sha256(payload).hexdigest())
        self.assertIsInstance(first["monotonic_ns"], int)
        self.assertNotIn("payload", first)
        self.assertIn(b"UDP-MARKER", payload)
        self.assertNotIn(b"UDP-MARKER", log_bytes)

    def test_dns_synthetic_a_and_non_match_ignored(self) -> None:
        answers = ("ps3test.invalid=127.0.0.1", "other.invalid=192.0.2.55")
        with running_fixture(answers=answers) as fx:
            readiness = fx["readiness"]
            port = readiness["dns_port"]
            self.assertEqual(readiness["dns"]["recursion"], False)
            query = local_fixture.build_dns_query(0x1234, "ps3test.invalid")
            response = dns_query(port, "ps3test.invalid")
            local_fixture._parse_dns_a_response(response, query, 0x1234, "127.0.0.1")
            other_query = local_fixture.build_dns_query(0x2222, "other.invalid")
            other_resp = dns_query(port, "other.invalid", txid=0x2222)
            local_fixture._parse_dns_a_response(other_resp, other_query, 0x2222, "192.0.2.55")
            # Case-insensitive match while preserving the exact question bytes.
            upper_query = (
                struct.pack("!HHHHHH", 0x3333, 0x0100, 1, 0, 0, 0)
                + b"\x07PS3TEST\x07INVALID\x00"
                + struct.pack("!HH", 1, 1)
            )
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.settimeout(1.0)
                sock.sendto(upper_query, ("127.0.0.1", port))
                upper_resp, _peer = sock.recvfrom(4096)
            local_fixture._parse_dns_a_response(upper_resp, upper_query, 0x3333, "127.0.0.1")
            self.assertNotEqual(upper_query[12:], query[12:])
            expect_dns_timeout(self, port, "unmatched.invalid")
            expect_dns_timeout(self, port, "sub.ps3test.invalid")
            expect_dns_timeout(self, port, "ps3test.invalid", qtype=28)  # AAAA ignored
            expect_dns_timeout(self, port, "x", raw=b"\x12\x34\x01\x00")  # short header
            rc = terminate_and_wait(fx["proc"])
            self.assertEqual(rc, 0)
            records = read_jsonl(fx["log_path"])
        matched = [
            r
            for r in records
            if r["event"] == "dns_query" and r["qname"] == "ps3test.invalid" and r["action"] == "answered_synthetic_a"
        ]
        self.assertGreaterEqual(len(matched), 2)
        for record in matched:
            self.assertTrue(record["matched"])
            self.assertTrue(record["answered"])
            self.assertIs(record["recursion"], False)
        answer_records = [r for r in records if r["event"] == "dns_answer"]
        self.assertEqual([r["answer_ip"] for r in answer_records], ["127.0.0.1", "192.0.2.55", "127.0.0.1"])
        nonmatch = [
            r
            for r in records
            if r["event"] == "dns_query" and r["qname"] == "unmatched.invalid"
        ]
        self.assertEqual(len(nonmatch), 1)
        self.assertFalse(nonmatch[0]["matched"])
        self.assertFalse(nonmatch[0]["answered"])
        self.assertEqual(nonmatch[0]["action"], "ignored_no_recursion")
        self.assertIs(nonmatch[0]["recursion"], False)
        aaaa = [r for r in records if r["event"] == "dns_query" and r["qtype"] == 28]
        self.assertEqual(len(aaaa), 1)
        self.assertEqual(aaaa[0]["action"], "ignored_non_a_no_recursion")
        malformed = [r for r in records if r.get("action") == "ignored_malformed"]
        self.assertEqual(len(malformed), 1)
        self.assertEqual(malformed[0]["reason"], "short_header")

    def test_dns_requires_explicit_answer_and_never_connects_out(self) -> None:
        log_stream = io.StringIO()
        server = local_fixture.FixtureServer(
            host="127.0.0.1",
            answers={"ps3test.invalid": "127.0.0.1"},
            log_stream=log_stream,
        )
        no_answer = local_fixture.FixtureServer(host="127.0.0.1", answers={}, log_stream=io.StringIO())
        orig_connect = socket.socket.connect
        orig_connect_ex = socket.socket.connect_ex
        orig_sendto = socket.socket.sendto
        orig_create_connection = socket.create_connection
        orig_getaddrinfo = socket.getaddrinfo
        destinations: list[tuple[str, int]] = []

        def guarded_connect(self, address):
            raise AssertionError(f"outbound connect attempted: {address!r}")

        def guarded_connect_ex(self, address):
            raise AssertionError(f"outbound connect_ex attempted: {address!r}")

        def guarded_create_connection(address, *args, **kwargs):
            raise AssertionError(f"outbound create_connection attempted: {address!r}")

        def guarded_getaddrinfo(host, *args, **kwargs):
            raise AssertionError(f"outbound getaddrinfo attempted: {host!r}")

        def guarded_sendto(self, data, *args):
            address = args[-1]
            host, port = address[0], int(address[1])
            if not str(host).startswith("127."):
                raise AssertionError(f"outbound sendto attempted: {address!r}")
            destinations.append((host, port))
            return orig_sendto(self, data, *args)

        try:
            ready = server.start()
            ready_no = no_answer.start()
            with mock.patch.object(socket.socket, "connect", new=guarded_connect), mock.patch.object(
                socket.socket, "connect_ex", new=guarded_connect_ex
            ), mock.patch.object(socket, "create_connection", new=guarded_create_connection), mock.patch.object(
                socket, "getaddrinfo", new=guarded_getaddrinfo
            ), mock.patch.object(socket.socket, "sendto", new=guarded_sendto):
                query = local_fixture.build_dns_query(0x4444, "ps3test.invalid")
                response = dns_query(ready["dns_port"], "ps3test.invalid", txid=0x4444)
                local_fixture._parse_dns_a_response(response, query, 0x4444, "127.0.0.1")
                expect_dns_timeout(self, ready["dns_port"], "other.invalid")
                expect_dns_timeout(self, ready_no["dns_port"], "ps3test.invalid")
            self.assertTrue(destinations)
            for host, _port in destinations:
                self.assertTrue(host.startswith("127."))
            self.assertIn((("127.0.0.1"), ready["dns_port"]), [(h, p) for h, p in destinations])
            self.assertIn((("127.0.0.1"), ready_no["dns_port"]), [(h, p) for h, p in destinations])
        finally:
            server.stop(reason="test")
            no_answer.stop(reason="test")
        self.assertEqual(orig_connect, socket.socket.connect)
        self.assertEqual(orig_connect_ex, socket.socket.connect_ex)
        self.assertEqual(orig_create_connection, socket.create_connection)
        self.assertEqual(orig_getaddrinfo, socket.getaddrinfo)
        self.assertEqual(orig_sendto, socket.socket.sendto)
        records = [json.loads(line) for line in log_stream.getvalue().splitlines() if line.strip()]
        self.assertTrue(any(r.get("action") == "ignored_no_recursion" for r in records))

    def test_readiness_atomic_ephemeral_ports_and_cleanup(self) -> None:
        with running_fixture() as fx:
            work = fx["dir"]
            ready_path = fx["ready_path"]
            readiness = fx["readiness"]
            self.assertEqual(readiness["schema"], local_fixture.SCHEMA_READINESS)
            self.assertEqual(readiness["bind"], "127.0.0.1")
            self.assertEqual(readiness["loopback_only"], True)
            ports = [readiness["tcp_port"], readiness["udp_port"], readiness["dns_port"]]
            self.assertEqual(len(set(ports)), 3)
            for port in ports:
                self.assertIsInstance(port, int)
                self.assertGreater(port, 0)
                self.assertLessEqual(port, 65535)
            self.assertEqual(readiness["tcp"]["port"], readiness["tcp_port"])
            self.assertEqual(readiness["udp"]["port"], readiness["udp_port"])
            self.assertEqual(readiness["dns"]["port"], readiness["dns_port"])
            self.assertEqual(readiness["dns"]["answers"], {"ps3test.invalid": "127.0.0.1"})
            self.assertEqual(readiness["pid"], fx["proc"].pid)
            self.assertIsInstance(readiness["started_monotonic_ns"], int)
            for _ in range(20):
                again = json.loads(ready_path.read_text(encoding="utf-8"))
                self.assertEqual(again, readiness)
            self.assertEqual(list(work.glob(".readiness-*")), [])
            # Separate atomic replacement check under concurrent readers.
            atomic_path = work / "atomic.json"
            writer_done = threading.Event()
            writer_error: list[BaseException] = []

            def writer() -> None:
                try:
                    for index in range(20):
                        local_fixture.write_readiness_atomic(
                            str(atomic_path), {"n": index, "pad": "x" * 2048}
                        )
                except BaseException as exc:  # pragma: no cover - failure path
                    writer_error.append(exc)
                finally:
                    writer_done.set()

            thread = threading.Thread(target=writer, name="atomic-writer")
            thread.start()
            while not writer_done.is_set():
                if atomic_path.exists():
                    data = json.loads(atomic_path.read_text(encoding="utf-8"))
                    self.assertEqual(len(data["pad"]), 2048)
                    self.assertIn("n", data)
            thread.join(timeout=5)
            self.assertEqual(writer_error, [])
            self.assertEqual(json.loads(atomic_path.read_text(encoding="utf-8"))["n"], 19)
            self.assertEqual(list(work.glob(".readiness-*")), [])
            self.assertEqual(list(work.glob("*.tmp")), [])
            rc = terminate_and_wait(fx["proc"])
            self.assertEqual(rc, 0)
            self.assertFalse(ready_path.exists())
            # Sockets must be released and no listener survives.
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                probe.settimeout(1.0)
                with self.assertRaises(OSError):
                    probe.connect(("127.0.0.1", readiness["tcp_port"]))
            for port, kind in ((readiness["tcp_port"], socket.SOCK_STREAM), (readiness["udp_port"], socket.SOCK_DGRAM), (readiness["dns_port"], socket.SOCK_DGRAM)):
                sock = socket.socket(socket.AF_INET, kind)
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    sock.bind(("127.0.0.1", port))
                finally:
                    sock.close()
            records = read_jsonl(fx["log_path"])
            stop = [r for r in records if r["event"] == "fixture_stop"][-1]
            self.assertEqual(stop["reason"], "signal:SIGTERM")
            self.assertEqual(stop["lingering_threads"], 0)

    def test_duration_and_sigint_clean_exit(self) -> None:
        with running_fixture(duration="0.3") as fx:
            rc = fx["proc"].wait(timeout=5)
            self.assertEqual(rc, 0)
            self.assertFalse(fx["ready_path"].exists())
            records = read_jsonl(fx["log_path"])
            stop = [r for r in records if r["event"] == "fixture_stop"][-1]
            self.assertEqual(stop["reason"], "duration")
            self.assertEqual(stop["lingering_threads"], 0)
        with running_fixture(duration="0") as fx:
            fx["proc"].send_signal(signal.SIGINT)
            rc = fx["proc"].wait(timeout=5)
            self.assertEqual(rc, 0)
            self.assertFalse(fx["ready_path"].exists())
            records = read_jsonl(fx["log_path"])
            stop = [r for r in records if r["event"] == "fixture_stop"][-1]
            self.assertEqual(stop["reason"], "signal:SIGINT")
            self.assertEqual(stop["lingering_threads"], 0)

    def test_tcp_failure_modes(self) -> None:
        for mode in ("fin", "rst", "refused"):
            with self.subTest(mode=mode):
                with running_fixture(tcp_mode=mode) as fx:
                    readiness = fx["readiness"]
                    self.assertEqual(readiness["tcp"]["mode"], mode)
                    port = readiness["tcp_port"]
                    if mode == "refused":
                        self.assertFalse(readiness["tcp"]["listening"])
                        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                            sock.settimeout(2.0)
                            with self.assertRaises(ConnectionRefusedError):
                                sock.connect(("127.0.0.1", port))
                    else:
                        self.assertTrue(readiness["tcp"]["listening"])
                        received = b""
                        outcome = ""
                        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                            sock.settimeout(2.0)
                            try:
                                sock.connect(("127.0.0.1", port))
                                try:
                                    sock.sendall(b"should-not-echo")
                                except OSError:
                                    pass
                                try:
                                    received = sock.recv(64)
                                    outcome = "eof" if received == b"" else "data"
                                except ConnectionResetError:
                                    outcome = "reset"
                            except ConnectionResetError:
                                outcome = "reset"
                        if mode == "fin":
                            self.assertEqual(outcome, "eof")
                        else:
                            self.assertIn(outcome, {"reset", "eof"})
                        self.assertEqual(received, b"")
                    rc = terminate_and_wait(fx["proc"])
                    self.assertEqual(rc, 0)
                    records = read_jsonl(fx["log_path"])
                self.assertFalse(any(r["event"] == "tcp_echo" for r in records))
                if mode in {"fin", "rst"}:
                    rejects = [r for r in records if r["event"] == "tcp_reject"]
                    self.assertEqual(len(rejects), 1)
                    self.assertEqual(rejects[0]["mode"], mode)
                    self.assertEqual(rejects[0]["peer"].split(":")[0], "127.0.0.1")
                else:
                    self.assertFalse(any(r["event"] == "listen_tcp" for r in records))
                stop = [r for r in records if r["event"] == "fixture_stop"][-1]
                self.assertEqual(stop["lingering_threads"], 0)

    def test_log_schema_no_sensitive_fields_and_threads_clean(self) -> None:
        log_stream = io.StringIO()
        server = local_fixture.FixtureServer(
            host="127.0.0.1",
            answers={"ps3test.invalid": "127.0.0.1"},
            log_stream=log_stream,
        )
        readiness = server.start()
        marker = b"DO-NOT-LOG-PAYLOAD-MARKER"
        self.assertEqual(tcp_echo(readiness["tcp_port"], marker + bytes(range(16))), marker + bytes(range(16)))
        self.assertEqual(udp_exchange(readiness["udp_port"], marker + b"-udp"), marker + b"-udp")
        query = local_fixture.build_dns_query(0x5555, "ps3test.invalid")
        response = dns_query(readiness["dns_port"], "ps3test.invalid", txid=0x5555)
        local_fixture._parse_dns_a_response(response, query, 0x5555, "127.0.0.1")
        server.stop(reason="test")
        server.stop(reason="test-again")  # idempotent
        leftovers = [t.name for t in threading.enumerate() if t.name.startswith(local_fixture.THREAD_PREFIX)]
        self.assertEqual(leftovers, [])
        text = log_stream.getvalue()
        self.assertNotIn("DO-NOT-LOG-PAYLOAD-MARKER", text)
        records = [json.loads(line) for line in text.splitlines() if line.strip()]
        self.assertTrue(records)
        allowed_keys = {
            "schema",
            "event",
            "monotonic_ns",
            "service",
            "peer",
            "host",
            "port",
            "mode",
            "recursion",
            "bytes",
            "length",
            "sha256",
            "total_bytes",
            "chunks",
            "qname",
            "qtype",
            "qclass",
            "id",
            "matched",
            "answered",
            "action",
            "reason",
            "answer_ip",
            "response_bytes",
            "response_sha256",
            "tcp_mode",
            "tcp_port",
            "udp_port",
            "dns_port",
            "answers",
            "lingering_threads",
        }
        forbidden_fragments = ("payload", "password", "secret", "credential", "console", "token", "account", "psn", "xuid")
        for record in records:
            self.assertEqual(record["schema"], local_fixture.SCHEMA_LOG)
            self.assertIsInstance(record["event"], str)
            self.assertIsInstance(record["monotonic_ns"], int)
            self.assertTrue(set(record) <= allowed_keys, set(record) - allowed_keys)
            for key in record:
                for fragment in forbidden_fragments:
                    self.assertNotIn(fragment, key.lower())
            if "peer" in record:
                self.assertTrue(record["peer"].startswith("127.0.0.1:"))
        # Ports are released after stop (listeners closed, no live threads).
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(1.0)
            with self.assertRaises(OSError):
                sock.connect(("127.0.0.1", readiness["tcp_port"]))

    def test_cli_self_test_and_non_loopback_rejection(self) -> None:
        result = subprocess.run(
            [sys.executable, FIXTURE, "--self-test"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["self_test"], "passed")
        self.assertEqual(payload["schema"], local_fixture.SCHEMA_SELFTEST)
        work = Path(tempfile.mkdtemp(prefix="fixture-reject-", dir=scratch_root()))
        try:
            ready_path = work / "ready.json"
            log_path = work / "log.jsonl"
            result = subprocess.run(
                [
                    sys.executable,
                    FIXTURE,
                    "--host",
                    "0.0.0.0",
                    "--ready-file",
                    str(ready_path),
                    "--log",
                    str(log_path),
                    "--duration",
                    "0.2",
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(ready_path.exists())
            self.assertIn("loopback", result.stderr)
        finally:
            import shutil

            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
