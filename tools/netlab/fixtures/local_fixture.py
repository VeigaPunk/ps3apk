#!/usr/bin/env python3
"""Deterministic loopback-only network fixture for the PS3 Android network lab.

Services (all bound to a loopback IPv4 address, default 127.0.0.1):
  * TCP echo (or failure modes: immediate FIN, immediate RST, refused)
  * UDP echo
  * Synthetic DNS: answers A/IN only for explicitly configured --answer names;
    every other query is logged and ignored.  The fixture never recurses and
    never creates outbound sockets other than replies to the datagram peer.

Ports default to 0 so the OS chooses ephemeral ports.  The actual ports are
published as a JSON file written atomically (temp file + fsync + rename) via
--ready-file / --readiness, with top-level keys host, tcp_port, udp_port and
dns_port.  Logs are JSON Lines with only metadata (peer, byte count, sha256,
monotonic_ns); payload bytes are never logged.

CLI contract used by tools/netlab/runner:
  python3 tools/netlab/fixtures/local_fixture.py \
      --host 127.0.0.1 --tcp-port 0 --udp-port 0 --dns-port 0 \
      --answer ps3test.invalid=127.0.0.1 \
      --ready-file <path> --log <jsonl> --duration <seconds>

The process exits 0 after --duration, SIGTERM or SIGINT, closing all sockets
and joining all worker threads.  --self-test runs an in-process check without
touching the filesystem.
"""

from __future__ import annotations

import hashlib
import io
import ipaddress
import json
import os
import signal
import socket
import struct
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, TextIO

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ps3apk_cli import StrictArgumentParser  # noqa: E402

SCHEMA_LOG = "ps3apk.netlab.fixture.log.v1"
SCHEMA_READINESS = "ps3apk.netlab.fixture.readiness.v1"
SCHEMA_SELFTEST = "ps3apk.netlab.fixture.selftest.v1"
DEFAULT_HOST = "127.0.0.1"
TCP_MODES = ("echo", "fin", "rst", "refused")
THREAD_PREFIX = "netlab-fixture-"

DNS_TYPE_A = 1
DNS_CLASS_IN = 1


def is_loopback_ipv4(host: str) -> bool:
    """Return True only for an IPv4 loopback literal such as 127.0.0.1."""
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    return addr.version == 4 and addr.is_loopback


def normalize_dns_name(name: str) -> str:
    name = name.strip().rstrip(".")
    if not name:
        raise ValueError("empty DNS name")
    if len(name) > 253:
        raise ValueError(f"DNS name too long: {name!r}")
    labels = name.lower().split(".")
    for label in labels:
        if not label or len(label) > 63:
            raise ValueError(f"invalid DNS label in {name!r}")
        if label[0] == "-" or label[-1] == "-":
            raise ValueError(f"invalid DNS label in {name!r}")
        if not all(ch.isalnum() or ch == "-" or ch == "_" for ch in label):
            raise ValueError(f"invalid character in DNS name {name!r}")
    return ".".join(labels)


def parse_answer_spec(value: str) -> tuple[str, str]:
    """Parse NAME=IPV4 into a normalized DNS name and canonical IPv4 string."""
    if "=" not in value:
        raise ValueError(f"--answer expects name=ip, got {value!r}")
    raw_name, raw_ip = value.split("=", 1)
    name = normalize_dns_name(raw_name)
    try:
        ip = ipaddress.IPv4Address(raw_ip.strip())
    except ValueError as exc:
        raise ValueError(f"invalid IPv4 address in --answer {value!r}") from exc
    return name, str(ip)


def write_readiness_atomic(path: str, payload: dict[str, Any]) -> None:
    """Atomically replace *path* with pretty-printed JSON."""
    target = os.path.abspath(path)
    parent = os.path.dirname(target) or "."
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".readiness-", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, sort_keys=True, indent=2, ensure_ascii=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
        try:
            dir_fd = os.open(parent, os.O_DIRECTORY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    except BaseException:
        try:
            os.unlink(tmp_path)
        except FileNotFoundError:
            pass
        raise


def parse_dns_query(data: bytes) -> tuple[Optional[dict[str, Any]], Optional[str], dict[str, Any]]:
    """Parse a single-question DNS query.  Returns (parsed, error, header_meta)."""
    meta: dict[str, Any] = {"id": None, "flags": None, "qdcount": None}
    if len(data) < 12:
        return None, "short_header", meta
    txid, flags, qdcount, ancount, nscount, arcount = struct.unpack("!HHHHHH", data[:12])
    meta = {"id": txid, "flags": flags, "qdcount": qdcount}
    if flags & 0x8000:
        return None, "response_bit_set", meta
    if (flags >> 11) & 0xF != 0:
        return None, "unsupported_opcode", meta
    if qdcount != 1:
        return None, f"qdcount_{qdcount}", meta
    offset = 12
    labels: list[str] = []
    while True:
        if offset >= len(data):
            return None, "truncated_qname", meta
        length = data[offset]
        if length == 0:
            offset += 1
            break
        if length & 0xC0:
            return None, "compressed_qname", meta
        offset += 1
        if offset + length > len(data):
            return None, "truncated_label", meta
        raw = data[offset : offset + length]
        offset += length
        try:
            label = raw.decode("ascii").lower()
        except UnicodeDecodeError:
            return None, "non_ascii_label", meta
        if not label or len(label) > 63:
            return None, "invalid_label", meta
        labels.append(label)
    if not labels:
        return None, "empty_qname", meta
    qname = ".".join(labels)
    if len(qname) > 253:
        return None, "qname_too_long", meta
    if offset + 4 > len(data):
        return None, "truncated_question", meta
    qtype, qclass = struct.unpack("!HH", data[offset : offset + 4])
    question_end = offset + 4
    parsed = {
        "id": txid,
        "flags": flags,
        "qname": qname,
        "qtype": qtype,
        "qclass": qclass,
        "question": data[12:question_end],
    }
    return parsed, None, meta


def build_dns_a_response(parsed: dict[str, Any], answer_ip: str) -> bytes:
    """Build a synthetic A response preserving ID and exact question bytes."""
    req_flags = int(parsed["flags"])
    # QR=1, AA=1, RA=1, preserve RD; RCODE=0, TC=0.
    flags = 0x8000 | 0x0400 | 0x0080 | (req_flags & 0x0100)
    header = struct.pack("!HHHHHH", int(parsed["id"]), flags, 1, 1, 0, 0)
    answer = b"\xc0\x0c" + struct.pack("!HHIH", DNS_TYPE_A, DNS_CLASS_IN, 60, 4)
    answer += socket.inet_aton(answer_ip)
    return header + parsed["question"] + answer


def build_dns_query(txid: int, qname: str, qtype: int = DNS_TYPE_A, qclass: int = DNS_CLASS_IN) -> bytes:
    """Build a minimal DNS query (used by --self-test and tests)."""
    name = normalize_dns_name(qname)
    qname_bytes = b"".join(bytes([len(label)]) + label.encode("ascii") for label in name.split(".")) + b"\x00"
    header = struct.pack("!HHHHHH", txid & 0xFFFF, 0x0100, 1, 0, 0, 0)
    return header + qname_bytes + struct.pack("!HH", qtype, qclass)


class JsonlLogger:
    """Thread-safe JSON Lines writer."""

    def __init__(self, path: Optional[str] = None, stream: Optional[TextIO] = None) -> None:
        self._lock = threading.Lock()
        self._closed = False
        self._owns_file = False
        if path is not None:
            parent = os.path.dirname(os.path.abspath(path)) or "."
            os.makedirs(parent, exist_ok=True)
            self._fp: TextIO = open(path, "w", encoding="utf-8")
            self._owns_file = True
        elif stream is not None:
            self._fp = stream
        else:
            self._fp = sys.stderr

    def write(self, record: dict[str, Any]) -> None:
        out = dict(record)
        out.setdefault("schema", SCHEMA_LOG)
        line = json.dumps(out, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        with self._lock:
            if self._closed:
                return
            self._fp.write(line + "\n")
            self._fp.flush()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._owns_file:
                self._fp.close()
            else:
                try:
                    self._fp.flush()
                except Exception:
                    pass


class FixtureServer:
    """In-process handle for the loopback TCP/UDP/DNS fixture."""

    def __init__(
        self,
        host: str = DEFAULT_HOST,
        answers: Optional[dict[str, str]] = None,
        tcp_mode: str = "echo",
        log_path: Optional[str] = None,
        log_stream: Optional[TextIO] = None,
        tcp_port: int = 0,
        udp_port: int = 0,
        dns_port: int = 0,
    ) -> None:
        if not is_loopback_ipv4(host):
            raise ValueError(f"host must be an IPv4 loopback address, got {host!r}")
        if tcp_mode not in TCP_MODES:
            raise ValueError(f"unsupported tcp_mode {tcp_mode!r}")
        for label, port in (("tcp_port", tcp_port), ("udp_port", udp_port), ("dns_port", dns_port)):
            if not isinstance(port, int) or not 0 <= port <= 65535:
                raise ValueError(f"{label} must be in 0..65535, got {port!r}")
        normalized: dict[str, str] = {}
        for name, ip in (answers or {}).items():
            key = normalize_dns_name(name)
            value = str(ipaddress.IPv4Address(ip))
            normalized[key] = value
        self.host = host
        self.answers = normalized
        self.tcp_mode = tcp_mode
        self._logger = JsonlLogger(path=log_path, stream=log_stream)
        self._stop_event = threading.Event()
        self._stop_lock = threading.Lock()
        self._lock = threading.Lock()
        self._threads: list[threading.Thread] = []
        self._client_threads: list[threading.Thread] = []
        self._client_socks: set[socket.socket] = set()
        self._listeners: dict[str, Optional[socket.socket]] = {"tcp": None, "udp": None, "dns": None}
        self._tcp_port_req = tcp_port
        self._udp_port_req = udp_port
        self._dns_port_req = dns_port
        self._client_seq = 0
        self._started = False
        self._stopped = False
        self.readiness: Optional[dict[str, Any]] = None

    def _log(self, event: str, **fields: Any) -> None:
        record: dict[str, Any] = {"event": event, "monotonic_ns": time.monotonic_ns()}
        record.update(fields)
        self._logger.write(record)

    def _allocate_closed_tcp_port(self, port_req: int) -> int:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((self.host, port_req))
            return int(sock.getsockname()[1])
        finally:
            sock.close()

    def _bind_tcp(self, port_req: int) -> socket.socket:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((self.host, port_req))
            sock.listen(16)
            sock.settimeout(0.15)
            return sock
        except BaseException:
            sock.close()
            raise

    def _bind_udp(self, port_req: int) -> socket.socket:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind((self.host, port_req))
            sock.settimeout(0.15)
            return sock
        except BaseException:
            sock.close()
            raise

    def start(self) -> dict[str, Any]:
        """Bind sockets, start worker threads, and return readiness metadata."""
        if self._started and self.readiness is not None:
            return self.readiness
        if self._stopped:
            raise RuntimeError("server already stopped")
        try:
            if self.tcp_mode == "refused":
                tcp_port = self._allocate_closed_tcp_port(self._tcp_port_req)
                tcp_listening = False
            else:
                tcp_sock = self._bind_tcp(self._tcp_port_req)
                self._listeners["tcp"] = tcp_sock
                tcp_port = int(tcp_sock.getsockname()[1])
                tcp_listening = True
            udp_sock = self._bind_udp(self._udp_port_req)
            self._listeners["udp"] = udp_sock
            udp_port = int(udp_sock.getsockname()[1])
            dns_sock = self._bind_udp(self._dns_port_req)
            self._listeners["dns"] = dns_sock
            dns_port = int(dns_sock.getsockname()[1])

            started_ns = time.monotonic_ns()
            started_utc = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            readiness: dict[str, Any] = {
                "schema": SCHEMA_READINESS,
                "host": self.host,
                "bind": self.host,
                "loopback_only": True,
                "tcp_port": tcp_port,
                "udp_port": udp_port,
                "dns_port": dns_port,
                "tcp": {
                    "host": self.host,
                    "port": tcp_port,
                    "mode": self.tcp_mode,
                    "listening": tcp_listening,
                },
                "udp": {"host": self.host, "port": udp_port, "mode": "echo"},
                "dns": {
                    "host": self.host,
                    "port": dns_port,
                    "answers": dict(sorted(self.answers.items())),
                    "recursion": False,
                },
                "pid": os.getpid(),
                "started_monotonic_ns": started_ns,
                "started_utc": started_utc,
            }
            self.readiness = readiness
            self._log(
                "fixture_start",
                host=self.host,
                tcp_mode=self.tcp_mode,
                tcp_port=tcp_port,
                udp_port=udp_port,
                dns_port=dns_port,
                answers=dict(sorted(self.answers.items())),
            )
            if tcp_listening:
                self._log("listen_tcp", service="tcp", host=self.host, port=tcp_port, mode=self.tcp_mode)
            self._log("listen_udp", service="udp", host=self.host, port=udp_port)
            self._log("listen_dns", service="dns", host=self.host, port=dns_port, recursion=False)

            targets: list[tuple[str, Any, tuple[Any, ...]]] = []
            if tcp_listening:
                targets.append((f"{THREAD_PREFIX}tcp-accept", self._tcp_loop, ()))
            targets.append((f"{THREAD_PREFIX}udp-echo", self._udp_loop, ()))
            targets.append((f"{THREAD_PREFIX}dns", self._dns_loop, ()))
            for name, target, args in targets:
                thread = threading.Thread(target=target, args=args, name=name, daemon=True)
                self._threads.append(thread)
                thread.start()
            self._started = True
            return readiness
        except BaseException:
            self._shutdown_sockets_and_threads()
            raise

    def request_stop(self) -> None:
        self._stop_event.set()

    def wait_stop(self, timeout: Optional[float]) -> bool:
        return self._stop_event.wait(timeout)

    def _shutdown_sockets_and_threads(self) -> int:
        self._stop_event.set()
        for key in ("tcp", "udp", "dns"):
            sock = self._listeners.get(key)
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
                self._listeners[key] = None
        with self._lock:
            clients = list(self._client_socks)
        for conn in clients:
            try:
                conn.close()
            except OSError:
                pass
        deadline = time.monotonic() + 3.0
        current = threading.current_thread()
        for thread in list(self._threads) + list(self._client_threads):
            if thread is current:
                continue
            remaining = max(0.0, deadline - time.monotonic())
            thread.join(remaining)
        with self._lock:
            lingering = sum(1 for t in list(self._threads) + list(self._client_threads) if t.is_alive())
            self._threads.clear()
            self._client_threads.clear()
            self._client_socks.clear()
        return lingering

    def stop(self, reason: str = "stopped") -> None:
        """Close everything, join all threads, log stop, and close the log."""
        with self._stop_lock:
            if self._stopped:
                return
            self._stopped = True
            lingering = self._shutdown_sockets_and_threads()
            if self._started:
                self._log("fixture_stop", reason=reason, lingering_threads=lingering)
            self._logger.close()

    def _tcp_loop(self) -> None:
        listener = self._listeners.get("tcp")
        if listener is None:
            return
        while not self._stop_event.is_set():
            try:
                conn, addr = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            peer = f"{addr[0]}:{addr[1]}"
            self._log("tcp_accept", service="tcp", peer=peer)
            if self.tcp_mode == "fin":
                self._log("tcp_reject", service="tcp", peer=peer, mode="fin")
                try:
                    conn.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
                try:
                    conn.close()
                except OSError:
                    pass
                continue
            if self.tcp_mode == "rst":
                self._log("tcp_reject", service="tcp", peer=peer, mode="rst")
                try:
                    conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                except OSError:
                    pass
                try:
                    conn.close()
                except OSError:
                    pass
                continue
            with self._lock:
                self._client_seq += 1
                name = f"{THREAD_PREFIX}tcp-client-{self._client_seq}"
                thread = threading.Thread(target=self._tcp_client, args=(conn, peer), name=name, daemon=True)
                self._client_threads.append(thread)
                self._client_socks.add(conn)
            thread.start()

    def _tcp_client(self, conn: socket.socket, peer: str) -> None:
        digest = hashlib.sha256()
        total_bytes = 0
        chunks = 0
        try:
            conn.settimeout(0.15)
            while not self._stop_event.is_set():
                try:
                    data = conn.recv(65536)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not data:
                    break
                try:
                    conn.sendall(data)
                except OSError:
                    break
                digest.update(data)
                total_bytes += len(data)
                chunks += 1
                self._log(
                    "tcp_echo",
                    service="tcp",
                    peer=peer,
                    bytes=len(data),
                    length=len(data),
                    sha256=hashlib.sha256(data).hexdigest(),
                )
        finally:
            try:
                conn.close()
            except OSError:
                pass
            with self._lock:
                self._client_socks.discard(conn)
            self._log(
                "tcp_close",
                service="tcp",
                peer=peer,
                total_bytes=total_bytes,
                sha256=digest.hexdigest(),
                chunks=chunks,
            )

    def _udp_loop(self) -> None:
        sock = self._listeners.get("udp")
        if sock is None:
            return
        while not self._stop_event.is_set():
            try:
                data, addr = sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            peer = f"{addr[0]}:{addr[1]}"
            try:
                sock.sendto(data, addr)
            except OSError:
                if self._stop_event.is_set():
                    break
                self._log("udp_error", service="udp", peer=peer, bytes=len(data), reason="send_failed")
                continue
            self._log(
                "udp_echo",
                service="udp",
                peer=peer,
                bytes=len(data),
                length=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
            )

    def _dns_loop(self) -> None:
        sock = self._listeners.get("dns")
        if sock is None:
            return
        while not self._stop_event.is_set():
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            self._handle_dns_query(sock, data, addr, f"{addr[0]}:{addr[1]}")

    def _handle_dns_query(self, sock: socket.socket, data: bytes, addr: Any, peer: str) -> None:
        now_ns = time.monotonic_ns()
        parsed, err, meta = parse_dns_query(data)
        if parsed is None:
            self._logger.write(
                {
                    "event": "dns_query",
                    "service": "dns",
                    "peer": peer,
                    "monotonic_ns": now_ns,
                    "id": meta.get("id"),
                    "qname": None,
                    "qtype": None,
                    "qclass": None,
                    "bytes": len(data),
                    "matched": False,
                    "answered": False,
                    "recursion": False,
                    "action": "ignored_malformed",
                    "reason": err,
                }
            )
            return
        qname = parsed["qname"]
        matched = qname in self.answers
        base: dict[str, Any] = {
            "event": "dns_query",
            "service": "dns",
            "peer": peer,
            "monotonic_ns": now_ns,
            "id": parsed["id"],
            "qname": qname,
            "qtype": parsed["qtype"],
            "qclass": parsed["qclass"],
            "bytes": len(data),
            "matched": matched,
            "answered": False,
            "recursion": False,
        }
        if matched and parsed["qtype"] == DNS_TYPE_A and parsed["qclass"] == DNS_CLASS_IN:
            answer_ip = self.answers[qname]
            response = build_dns_a_response(parsed, answer_ip)
            try:
                sock.sendto(response, addr)
            except OSError:
                base["action"] = "send_failed"
                self._logger.write(base)
                return
            base["answered"] = True
            base["action"] = "answered_synthetic_a"
            self._logger.write(base)
            self._logger.write(
                {
                    "event": "dns_answer",
                    "service": "dns",
                    "peer": peer,
                    "monotonic_ns": time.monotonic_ns(),
                    "id": parsed["id"],
                    "qname": qname,
                    "qtype": parsed["qtype"],
                    "qclass": parsed["qclass"],
                    "answer_ip": answer_ip,
                    "response_bytes": len(response),
                    "response_sha256": hashlib.sha256(response).hexdigest(),
                }
            )
        elif matched:
            base["action"] = "ignored_non_a_no_recursion"
            self._logger.write(base)
        else:
            base["action"] = "ignored_no_recursion"
            self._logger.write(base)


def _parse_dns_a_response(response: bytes, query: bytes, expected_id: int, expected_ip: str) -> None:
    if len(response) < 12:
        raise AssertionError("DNS response shorter than header")
    txid, flags, qdcount, ancount, nscount, arcount = struct.unpack("!HHHHHH", response[:12])
    if txid != expected_id:
        raise AssertionError(f"DNS id mismatch: {txid} != {expected_id}")
    if not (flags & 0x8000) or not (flags & 0x0400) or not (flags & 0x0080):
        raise AssertionError(f"DNS flags missing QR/AA/RA: {flags:#06x}")
    if (flags & 0x000F) != 0:
        raise AssertionError(f"DNS RCODE not zero: {flags:#06x}")
    if (qdcount, ancount, nscount) != (1, 1, 0):
        raise AssertionError(f"DNS counts unexpected: {qdcount}/{ancount}/{nscount}")
    question = query[12:]
    if response[12 : 12 + len(question)] != question:
        raise AssertionError("DNS question not preserved")
    answer = response[12 + len(question) :]
    if len(answer) != 16:
        raise AssertionError(f"DNS answer length unexpected: {len(answer)}")
    if answer[:2] != b"\xc0\x0c":
        raise AssertionError("DNS answer name pointer unexpected")
    rtype, rclass, ttl, rdlen = struct.unpack("!HHIH", answer[2:12])
    if (rtype, rclass, rdlen) != (DNS_TYPE_A, DNS_CLASS_IN, 4):
        raise AssertionError(f"DNS answer RR unexpected: {rtype}/{rclass}/{rdlen}")
    got_ip = socket.inet_ntoa(answer[12:16])
    if got_ip != expected_ip:
        raise AssertionError(f"DNS answer IP {got_ip} != {expected_ip}")
    if arcount != 0:
        raise AssertionError(f"DNS ARCOUNT unexpected: {arcount}")


def run_self_test() -> int:
    """In-process deterministic self-check; writes nothing to disk."""
    server: Optional[FixtureServer] = None
    fin_server: Optional[FixtureServer] = None
    log_stream = io.StringIO()
    try:
        server = FixtureServer(
            host=DEFAULT_HOST,
            answers={"ps3test.invalid": "127.0.0.1"},
            tcp_mode="echo",
            log_stream=log_stream,
        )
        readiness = server.start()
        tcp_port = int(readiness["tcp_port"])
        udp_port = int(readiness["udp_port"])
        dns_port = int(readiness["dns_port"])

        payload = b"netlab-selftest\x00" + bytes(range(256))
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as conn:
            conn.settimeout(2.0)
            conn.connect((DEFAULT_HOST, tcp_port))
            conn.sendall(payload[:17])
            conn.sendall(payload[17:])
            conn.shutdown(socket.SHUT_WR)
            chunks: list[bytes] = []
            while True:
                part = conn.recv(4096)
                if not part:
                    break
                chunks.append(part)
            if b"".join(chunks) != payload:
                raise AssertionError("TCP echo mismatch")

        udp_payload = b"udp-selftest-datagram\x00\xff" * 3
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.settimeout(2.0)
            udp.sendto(udp_payload, (DEFAULT_HOST, udp_port))
            echoed, _peer = udp.recvfrom(4096)
            if echoed != udp_payload:
                raise AssertionError("UDP echo mismatch")

        query = build_dns_query(0x4E4C, "ps3test.invalid")
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as dns:
            dns.settimeout(2.0)
            dns.sendto(query, (DEFAULT_HOST, dns_port))
            response, _peer = dns.recvfrom(4096)
            _parse_dns_a_response(response, query, 0x4E4C, "127.0.0.1")
            dns.settimeout(0.25)
            dns.sendto(build_dns_query(0x1111, "unmatched.invalid"), (DEFAULT_HOST, dns_port))
            try:
                dns.recvfrom(4096)
                raise AssertionError("non-matching DNS query unexpectedly answered")
            except socket.timeout:
                pass

        server.stop(reason="selftest")
        server = None

        fin_stream = io.StringIO()
        fin_server = FixtureServer(host=DEFAULT_HOST, tcp_mode="fin", log_stream=fin_stream)
        fin_ready = fin_server.start()
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as conn:
            conn.settimeout(2.0)
            conn.connect((DEFAULT_HOST, int(fin_ready["tcp_port"])))
            try:
                data = conn.recv(64)
            except ConnectionResetError:
                data = b""
            if data != b"":
                raise AssertionError(f"fin failure mode echoed data: {data!r}")
        fin_server.stop(reason="selftest")
        fin_server = None

        records = [json.loads(line) for line in log_stream.getvalue().splitlines() if line.strip()]
        if not records:
            raise AssertionError("no JSONL records captured")
        for record in records:
            if record.get("schema") != SCHEMA_LOG:
                raise AssertionError("log record missing schema")
            if not isinstance(record.get("monotonic_ns"), int):
                raise AssertionError("log record missing monotonic_ns")
        events = {record["event"] for record in records}
        required = {
            "fixture_start",
            "listen_tcp",
            "listen_udp",
            "listen_dns",
            "tcp_accept",
            "tcp_echo",
            "tcp_close",
            "udp_echo",
            "dns_query",
            "dns_answer",
            "fixture_stop",
        }
        missing = sorted(required - events)
        if missing:
            raise AssertionError(f"missing log events: {missing}")
        fin_records = [json.loads(line) for line in fin_stream.getvalue().splitlines() if line.strip()]
        if not any(r.get("event") == "tcp_reject" and r.get("mode") == "fin" for r in fin_records):
            raise AssertionError("fin failure mode was not logged")
        leftover = [t.name for t in threading.enumerate() if t.name.startswith(THREAD_PREFIX)]
        if leftover:
            raise AssertionError(f"fixture threads still alive: {leftover}")
        print(
            json.dumps(
                {
                    "schema": SCHEMA_SELFTEST,
                    "self_test": "passed",
                    "checks": [
                        "tcp_echo",
                        "udp_echo",
                        "dns_synthetic_a",
                        "dns_non_match_no_recursion",
                        "tcp_fin_failure_mode",
                        "clean_stop",
                    ],
                },
                sort_keys=True,
            )
        )
        return 0
    except Exception as exc:
        print(
            json.dumps(
                {"schema": SCHEMA_SELFTEST, "self_test": "failed", "error": str(exc)},
                sort_keys=True,
            ),
            file=sys.stderr,
        )
        return 1
    finally:
        for candidate in (fin_server, server):
            if candidate is not None:
                try:
                    candidate.stop(reason="selftest_abort")
                except Exception:
                    pass


def build_parser() -> StrictArgumentParser:
    parser = StrictArgumentParser(
        description="Loopback-only deterministic TCP/UDP/DNS network fixture for the PS3 Android network lab.",
        epilog=(
            "Readiness JSON is written atomically to --ready-file and includes host, "
            "tcp_port, udp_port, dns_port.  The file is removed on clean exit."
        ),
        repeatable=("--answer",),
    )
    parser.add_argument("--host", "--bind", dest="host", default=DEFAULT_HOST, help="loopback IPv4 bind address (default: 127.0.0.1)")
    parser.add_argument("--tcp-port", type=int, default=0, help="TCP port; 0 lets the OS choose (default: 0)")
    parser.add_argument("--udp-port", type=int, default=0, help="UDP echo port; 0 lets the OS choose (default: 0)")
    parser.add_argument("--dns-port", type=int, default=0, help="UDP DNS port; 0 lets the OS choose (default: 0)")
    parser.add_argument("--answer", action="append", default=[], metavar="NAME=IP", help="explicit synthetic A record; repeatable; no default answers")
    parser.add_argument("--ready-file", "--readiness", dest="ready_file", default=None, metavar="PATH", help="write readiness JSON atomically here")
    parser.add_argument("--log", dest="log_path", default=None, metavar="JSONL", help="write JSONL event log here (default: stderr)")
    parser.add_argument("--tcp-mode", choices=TCP_MODES, default="echo", help="TCP behavior: echo (default), fin, rst, or refused")
    parser.add_argument("--duration", type=float, default=0.0, help="seconds before clean exit; 0 waits for SIGTERM/SIGINT")
    parser.add_argument("--self-test", action="store_true", help="run in-process self-test and exit")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.self_test:
        return run_self_test()
    if not is_loopback_ipv4(args.host):
        parser.error(f"--host must be an IPv4 loopback address (127.0.0.1), got {args.host!r}")
    if args.duration < 0:
        parser.error("--duration must be >= 0")
    answers: dict[str, str] = {}
    for spec in args.answer:
        try:
            name, ip = parse_answer_spec(spec)
        except ValueError as exc:
            parser.error(str(exc))
        answers[name] = ip
    try:
        server = FixtureServer(
            host=args.host,
            answers=answers,
            tcp_mode=args.tcp_mode,
            log_path=args.log_path,
            tcp_port=args.tcp_port,
            udp_port=args.udp_port,
            dns_port=args.dns_port,
        )
    except (ValueError, OSError) as exc:
        print(json.dumps({"error": "fixture_init_failed", "detail": str(exc)}, sort_keys=True), file=sys.stderr)
        return 1

    stop_reason = {"reason": "stopped"}
    readiness_written = False
    ready_abs = os.path.abspath(args.ready_file) if args.ready_file else None
    log_abs = os.path.abspath(args.log_path) if args.log_path else None

    def _on_signal(signum: int, _frame: Any) -> None:
        stop_reason["reason"] = f"signal:{signal.Signals(signum).name}"
        server.request_stop()

    previous_handlers: dict[int, Any] = {}
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            previous_handlers[sig] = signal.signal(sig, _on_signal)
        except (ValueError, OSError):
            pass

    try:
        readiness = server.start()
        if log_abs is not None:
            readiness["log_path"] = log_abs
        if ready_abs is not None:
            readiness["readiness_path"] = ready_abs
        if ready_abs is not None:
            try:
                write_readiness_atomic(ready_abs, readiness)
            except OSError as exc:
                stop_reason["reason"] = "readiness_write_failed"
                print(
                    json.dumps({"error": "readiness_write_failed", "detail": str(exc)}, sort_keys=True),
                    file=sys.stderr,
                )
                server.stop(reason=stop_reason["reason"])
                return 1
            readiness_written = True
        else:
            print(json.dumps(readiness, sort_keys=True), flush=True)
        deadline = (time.monotonic() + args.duration) if args.duration > 0 else None
        while not server.wait_stop(0.2):
            if deadline is not None and time.monotonic() >= deadline:
                stop_reason["reason"] = "duration"
                break
        server.stop(reason=stop_reason["reason"])
        return 0
    except KeyboardInterrupt:
        stop_reason["reason"] = "signal:SIGINT"
        server.stop(reason=stop_reason["reason"])
        return 0
    except Exception as exc:
        print(json.dumps({"error": "fixture_failed", "detail": str(exc)}, sort_keys=True), file=sys.stderr)
        try:
            server.stop(reason="error")
        except Exception:
            pass
        return 1
    finally:
        if readiness_written and ready_abs is not None:
            try:
                os.unlink(ready_abs)
            except FileNotFoundError:
                pass
            except OSError:
                pass
        for sig, handler in previous_handlers.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass


if __name__ == "__main__":
    sys.exit(main())
