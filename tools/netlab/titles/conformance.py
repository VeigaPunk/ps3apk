#!/usr/bin/env python3
"""Staged local-only conformance probes for the PS3 Android network lab.

The conformance runner validates a title profile (tools/netlab/titles/<title>.json),
probes local loopback endpoints only, and emits a staged JSON report.  It never
resolves or contacts official backend hostnames: title hostnames are static
metadata checked for documentation integrity only.  Any transport success is
reported strictly under stages.transport; auth_login, lobby, matchmaking,
joined_match and peer_play always remain "not_tested" in this lab.

CLI contract used by tools/netlab/runner:
  python3 tools/netlab/titles/conformance.py \
      --title mw2 --endpoints <readiness.json> --out <report.json>

Without --endpoints the runner launches tools/netlab/fixtures/local_fixture.py
itself (standalone mode).  Exit status is 0 only when profile validation and
all local transport probes pass.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.netlab.fixtures.local_fixture import (  # noqa: E402
    DNS_CLASS_IN,
    DNS_TYPE_A,
    build_dns_query,
    is_loopback_ipv4,
    write_readiness_atomic,
)

SCHEMA_CONFORMANCE = "ps3apk.netlab.conformance.v1"
FIXTURE_LOG_SCHEMA = "ps3apk.netlab.fixture.log.v1"
DEFAULT_TITLES = {"mw2": "mw2.json", "bo1": "bo1.json"}

PROBE_DNS_NAME = "ps3test.invalid"
PROBE_DNS_ANSWER = "127.0.0.1"
PROBE_DNS_NONMATCH = "not-configured.invalid"

STAGE_CLAIMS = ("auth_login", "lobby", "matchmaking", "joined_match", "peer_play")
EXPECTED_REPLACEMENT = {"mw2": "source_only", "bo1": "not_available"}
EXPECTED_TITLE_UPDATE = {"mw2": ("online_baseline", "v01.14"), "bo1": ("latest_tu", "1.13")}
EXPECTED_RELEASE_YEAR = {"mw2": 2009, "bo1": 2010}
EXPECTED_ENDPOINTS = {
    "mw2": {
        "mw2-ps3-auth.mmp3.demonware.net",
        "mw2-ps3-lsg.live.mmp3.demonware.net",
    },
    "bo1": {
        "cod7-ps3-auth.prod.demonware.net",
        "cod7-ps3-lobby.prod.demonware.net",
    },
}
EXPECTED_PORTS = {
    "mw2": {
        "tcp": {3074, 3478, 3479, 3480, 5223, 8080},
        "udp": {3074, 3075, 3478, 3479, 3658},
    },
    "bo1": {
        "tcp": {80, 81, 443, 3074, 5223},
        "udp": {81, 3074, 3075, 3478, 3658},
    },
}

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
)
BANNED_VALUE_PATTERN = re.compile(
    r"(?i)\b(?:password|passwd|secret|credentials?|console[_ -]?id|idps|psid|xuid|npid|email|auth[_ -]?cookie|session[_ -]?key)\b"
)
CLAIM_KEYS = {
    "auth_login_success",
    "login_success",
    "auth_success",
    "auth_ok",
    "login_ok",
    "lobby_success",
    "matchmaking_success",
    "joined_match_success",
    "peer_play_success",
}
VERIFICATION_KEYS = {"implemented", "validated", "full_match_verified"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _scratch_root() -> str:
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


def _display_path(path: Path) -> str:
    try:
        rel = path.resolve().relative_to(_REPO_ROOT)
        return str(rel)
    except Exception:
        return str(path)


def expand_port_range(text: Any) -> Optional[set[int]]:
    if not isinstance(text, str) or not text:
        return None
    if "-" in text:
        parts = text.split("-", 1)
        try:
            lo, hi = int(parts[0]), int(parts[1])
        except ValueError:
            return None
        if lo < 1 or hi > 65535 or lo > hi:
            return None
        return set(range(lo, hi + 1))
    try:
        port = int(text)
    except ValueError:
        return None
    if not 1 <= port <= 65535:
        return None
    return {port}


def _scan_sensitive_and_claims(node: Any) -> list[str]:
    findings: list[str] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                low = str(key).lower()
                if any(fragment in low for fragment in BANNED_KEY_FRAGMENTS):
                    findings.append("sensitive key detected in profile")
                if low in STAGE_CLAIMS or low in CLAIM_KEYS:
                    if item not in (False, "not_tested", "not_observed", "not observed", None):
                        findings.append("disallowed success claim in profile")
                if low in {"available"} | VERIFICATION_KEYS:
                    if item not in (False, None):
                        findings.append("disallowed availability/verification claim in profile")
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, str):
            if BANNED_VALUE_PATTERN.search(value):
                findings.append("sensitive value detected in profile")

    walk(node)
    return list(dict.fromkeys(findings))


def validate_profile(profile: Any, title: str) -> tuple[list[str], dict[str, Any]]:
    """Validate a title profile; returns (errors, non-sensitive check summary)."""
    errors: list[str] = []
    checks: dict[str, Any] = {"required_fields": False, "rpcn_compatible": False}
    if title not in EXPECTED_REPLACEMENT:
        return [f"unsupported title: {title}"], checks
    if not isinstance(profile, dict):
        return ["profile root must be a JSON object"], checks

    required = (
        "schema",
        "title_id",
        "name",
        "platform",
        "release_year",
        "evidence_policy",
        "title_update",
        "rpcn_compatibility",
        "ports",
        "official_endpoints",
        "replacement_server_evidence",
        "protocol_notes",
    )
    missing = [key for key in required if key not in profile]
    if title == "mw2":
        for key in ("replacement_server", "replacement_server_details"):
            if key not in profile:
                missing.append(key)
    if title == "bo1":
        for key in ("custom_server", "custom_server_details"):
            if key not in profile:
                missing.append(key)
    checks["required_fields"] = not missing
    for key in missing:
        errors.append(f"missing required field: {key}")

    if profile.get("schema") != "ps3apk.netlab.title_profile.v1":
        errors.append("schema mismatch")
    if profile.get("title_id") != title:
        errors.append("title_id mismatch")
    if profile.get("platform") != "PS3":
        errors.append("platform must be PS3")
    if profile.get("release_year") != EXPECTED_RELEASE_YEAR[title]:
        errors.append("release_year mismatch")
    if not isinstance(profile.get("name"), str) or not profile.get("name"):
        errors.append("name must be a non-empty string")

    policy = profile.get("evidence_policy")
    if not isinstance(policy, dict):
        errors.append("evidence_policy must be an object")
    else:
        claims = policy.get("observed_claims")
        if not isinstance(claims, dict):
            errors.append("evidence_policy.observed_claims must be an object")
        else:
            for stage in STAGE_CLAIMS:
                if claims.get(stage) != "not_tested":
                    errors.append(f"evidence_policy.observed_claims.{stage} must be not_tested")
        labels = policy.get("labels")
        if not isinstance(labels, list) or not {"SOURCE", "MEASURED"}.issubset(set(labels)):
            errors.append("evidence_policy.labels must include SOURCE and MEASURED")

    update = profile.get("title_update")
    if not isinstance(update, dict):
        errors.append("title_update must be an object")
    else:
        field_name, expected = EXPECTED_TITLE_UPDATE[title]
        if update.get(field_name) != expected:
            errors.append(f"title_update.{field_name} mismatch")
        if update.get("evidence") not in {"SOURCE", "MEASURED"}:
            errors.append("title_update.evidence must be SOURCE or MEASURED")

    rpcn = profile.get("rpcn_compatibility")
    if not isinstance(rpcn, dict):
        errors.append("rpcn_compatibility must be an object")
    else:
        rpcn_flags = (
            "compatible",
            "connects",
            "create_join_lobbies",
            "match_with_others",
            "online_features_working",
        )
        rpcn_ok = True
        for flag in rpcn_flags:
            if rpcn.get(flag) is not False:
                errors.append(f"rpcn_compatibility.{flag} must be false")
                rpcn_ok = False
        req = rpcn.get("requires_custom_servers")
        if not isinstance(req, str) or req.lower().replace("-", "_").replace(" ", "_") != "not_available":
            errors.append("rpcn_compatibility.requires_custom_servers must be not_available")
            rpcn_ok = False
        if rpcn.get("evidence") not in {"SOURCE", "MEASURED"}:
            errors.append("rpcn_compatibility.evidence must be SOURCE or MEASURED")
            rpcn_ok = False
        checks["rpcn_compatible"] = rpcn_ok

    expected_rep = EXPECTED_REPLACEMENT[title]
    if profile.get("replacement_server_evidence") != expected_rep:
        errors.append("replacement_server_evidence mismatch")
    if title == "mw2":
        if profile.get("replacement_server") != "source_only":
            errors.append("replacement_server must be source_only")
        replacement = profile.get("replacement_server_details")
        if not isinstance(replacement, dict):
            errors.append("replacement_server_details must be an object")
        else:
            if replacement.get("status") != "source_only":
                errors.append("replacement_server_details.status must be source_only")
            if replacement.get("evidence") not in {"SOURCE", "MEASURED"}:
                errors.append("replacement_server_details.evidence must be SOURCE or MEASURED")
            for flag in ("implemented", "validated", "full_match_verified"):
                if replacement.get(flag) is not False:
                    errors.append(f"replacement_server_details.{flag} must be false")
            caveat = replacement.get("security_caveat")
            if not isinstance(caveat, dict) or caveat.get("ticket_signature_validation") != "unverified":
                errors.append("replacement_server_details.security_caveat.ticket_signature_validation must be unverified")
    else:
        if profile.get("custom_server") != "not_available":
            errors.append("custom_server must be not_available")
        custom = profile.get("custom_server_details")
        if not isinstance(custom, dict):
            errors.append("custom_server_details must be an object")
        else:
            if custom.get("status") != "not_available":
                errors.append("custom_server_details.status must be not_available")
            if custom.get("evidence") not in {"SOURCE", "MEASURED"}:
                errors.append("custom_server_details.evidence must be SOURCE or MEASURED")
            for flag in ("available", "implemented", "validated"):
                if custom.get(flag) is not False:
                    errors.append(f"custom_server_details.{flag} must be false")
    checks["replacement_server_evidence"] = expected_rep

    ports = profile.get("ports")
    if not isinstance(ports, dict):
        errors.append("ports must be an object")
    else:
        ports_ok = True
        for proto in ("tcp", "udp"):
            entries = ports.get(proto)
            if not isinstance(entries, list) or not entries:
                errors.append(f"ports.{proto} must be a non-empty list")
                ports_ok = False
                continue
            union: set[int] = set()
            for index, entry in enumerate(entries):
                if not isinstance(entry, dict):
                    errors.append(f"ports.{proto}[{index}] must be an object")
                    ports_ok = False
                    continue
                entry_ports = entry.get("ports")
                if (
                    not isinstance(entry_ports, list)
                    or not entry_ports
                    or not all(isinstance(p, int) and not isinstance(p, bool) and 1 <= p <= 65535 for p in entry_ports)
                ):
                    errors.append(f"ports.{proto}[{index}].ports invalid")
                    ports_ok = False
                else:
                    union.update(entry_ports)
                    if "range" in entry:
                        expanded = expand_port_range(entry.get("range"))
                        if expanded != set(entry_ports):
                            errors.append(f"ports.{proto}[{index}].range mismatch")
                            ports_ok = False
                if entry.get("evidence") not in {"SOURCE", "MEASURED"}:
                    errors.append(f"ports.{proto}[{index}].evidence must be SOURCE or MEASURED")
                    ports_ok = False
                if not isinstance(entry.get("role"), str) or not entry.get("role"):
                    errors.append(f"ports.{proto}[{index}].role required")
                    ports_ok = False
                if not isinstance(entry.get("source"), str) or not entry.get("source"):
                    errors.append(f"ports.{proto}[{index}].source required")
                    ports_ok = False
            missing_ports = sorted(EXPECTED_PORTS[title][proto] - union)
            if missing_ports:
                errors.append(f"ports.{proto} missing required ports")
                ports_ok = False
        tcp_entries = ports.get("tcp") if isinstance(ports.get("tcp"), list) else []
        measured_3074 = any(
            isinstance(entry, dict)
            and entry.get("evidence") == "MEASURED"
            and isinstance(entry.get("ports"), list)
            and 3074 in entry["ports"]
            for entry in tcp_entries
        )
        if not measured_3074:
            errors.append("ports.tcp requires a MEASURED entry covering port 3074")
            ports_ok = False
        checks["ports_consistent"] = ports_ok

    endpoints = profile.get("official_endpoints")
    if not isinstance(endpoints, list) or not endpoints:
        errors.append("official_endpoints must be a non-empty list")
    else:
        hosts: set[str] = set()
        endpoints_ok = True
        for index, endpoint in enumerate(endpoints):
            if not isinstance(endpoint, dict):
                errors.append(f"official_endpoints[{index}] must be an object")
                endpoints_ok = False
                continue
            hostname = endpoint.get("hostname")
            if not isinstance(hostname, str) or not hostname:
                errors.append(f"official_endpoints[{index}].hostname required")
                endpoints_ok = False
            else:
                hosts.add(hostname)
            if endpoint.get("status") != "informational":
                errors.append(f"official_endpoints[{index}].status must be informational")
                endpoints_ok = False
            if endpoint.get("evidence") not in {"SOURCE", "MEASURED"}:
                errors.append(f"official_endpoints[{index}].evidence must be SOURCE or MEASURED")
                endpoints_ok = False
            if "2026-12-20" not in str(endpoint.get("measured_at", "")):
                errors.append(f"official_endpoints[{index}].measured_at must record 2026-12-20")
                endpoints_ok = False
            if endpoint.get("listener_only") is not True or endpoint.get("reachability_only") is not True:
                errors.append(f"official_endpoints[{index}] must be listener_only and reachability_only")
                endpoints_ok = False
            represents = endpoint.get("does_not_represent")
            if not isinstance(represents, list) or not set(STAGE_CLAIMS).issubset(set(represents)):
                errors.append(f"official_endpoints[{index}].does_not_represent incomplete")
                endpoints_ok = False
            usage = str(endpoint.get("hostname_usage", ""))
            if "static_metadata_only" not in usage or "never_resolve_or_connect" not in usage:
                errors.append(f"official_endpoints[{index}].hostname_usage must restrict hostname to static metadata")
                endpoints_ok = False
            boundary = str(endpoint.get("proof_boundary", "")).lower()
            if "not evidence" not in boundary or "listener" not in boundary:
                errors.append(f"official_endpoints[{index}].proof_boundary must state listener-only boundary")
                endpoints_ok = False
            for key, value in endpoint.items():
                if isinstance(value, bool) and value and key not in {"listener_only", "reachability_only"}:
                    errors.append(f"official_endpoints[{index}].{key} must not be a success claim")
                    endpoints_ok = False
            if title == "bo1":
                interpretation = str(endpoint.get("timeout_interpretation", "")).lower()
                if "not evidence of service death" not in interpretation:
                    errors.append(f"official_endpoints[{index}].timeout_interpretation must disclaim service death")
                    endpoints_ok = False
        if hosts != EXPECTED_ENDPOINTS[title]:
            errors.append("official_endpoints hostname set does not match expected static metadata")
            endpoints_ok = False
        checks["endpoints_informational"] = endpoints_ok

    sensitive = _scan_sensitive_and_claims(profile)
    for finding in sensitive:
        errors.append(finding)
    checks["sensitive_and_claim_scan"] = not sensitive
    checks["observed_claims_not_tested"] = not any(
        err.startswith("evidence_policy.observed_claims.") for err in errors
    )
    checks["valid"] = not errors
    return errors, checks


def _load_json_file(path: Path) -> tuple[Optional[Any], Optional[str]]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None, "file missing or unreadable"
    try:
        return json.loads(text), None
    except json.JSONDecodeError:
        return None, "JSON parse error"


def validate_readiness(ready: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(ready, dict):
        return ["readiness root is not a JSON object"]
    host = ready.get("host")
    if not isinstance(host, str) or not is_loopback_ipv4(host):
        errors.append("readiness host must be an IPv4 loopback literal")
    if "loopback_only" in ready and ready.get("loopback_only") is not True:
        errors.append("readiness loopback_only must be true")
    bind = ready.get("bind")
    if bind is not None and (not isinstance(bind, str) or not is_loopback_ipv4(bind)):
        errors.append("readiness bind must be loopback IPv4")
    for key in ("tcp_port", "udp_port", "dns_port"):
        port = ready.get(key)
        if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
            errors.append(f"readiness {key} must be an integer in 1..65535")
    for service in ("tcp", "udp", "dns"):
        detail = ready.get(service)
        if detail is None:
            continue
        if not isinstance(detail, dict):
            errors.append(f"readiness {service} must be an object")
            continue
        sub_host = detail.get("host")
        if sub_host is not None and (not isinstance(sub_host, str) or not is_loopback_ipv4(sub_host)):
            errors.append(f"readiness {service}.host must be loopback IPv4")
        sub_port = detail.get("port")
        if sub_port is not None and sub_port != ready.get(f"{service}_port"):
            errors.append(f"readiness {service}.port differs from {service}_port")
        if service == "tcp":
            mode = detail.get("mode")
            if mode is not None and mode not in {"echo", "fin", "rst", "refused"}:
                errors.append("readiness tcp.mode is unsupported")
        if service == "dns" and detail.get("recursion") is not False:
            errors.append("readiness dns.recursion must be false")
    return errors


def _tcp_payload(title: str) -> bytes:
    return b"ps3apk-netlab-conformance:" + title.encode("ascii") + b":tcp:" + bytes(range(256)) + b"\n"


def _udp_payload(title: str) -> bytes:
    return b"ps3apk-netlab-conformance:" + title.encode("ascii") + b":udp:" + bytes(range(256)) + b"\n"


def _assert_loopback_target(host: Any, port: Any) -> None:
    if not isinstance(host, str) or not is_loopback_ipv4(host):
        raise ValueError("refusing non-loopback target")
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        raise ValueError("invalid target port")


def probe_tcp_echo(host: str, port: int, payload: bytes, timeout: float = 2.0) -> dict[str, Any]:
    expected_sha = hashlib.sha256(payload).hexdigest()
    result: dict[str, Any] = {
        "status": "fail",
        "bytes_sent": len(payload),
        "bytes_received": 0,
        "sha256_expected": expected_sha,
        "sha256_observed": None,
    }
    sock: Optional[socket.socket] = None
    try:
        _assert_loopback_target(host, port)
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.connect((host, port))
        try:
            sock.sendall(payload)
            sock.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        received = bytearray()
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                break
            received.extend(chunk)
            if len(received) > len(payload) + 4096:
                break
        observed = bytes(received)
        result["bytes_received"] = len(observed)
        result["sha256_observed"] = hashlib.sha256(observed).hexdigest()
        if observed == payload:
            result["status"] = "pass"
            result["observed"] = "exact_echo"
        elif not observed:
            result["observed"] = "eof_or_reset_no_data"
        else:
            result["observed"] = "echo_mismatch"
    except Exception as exc:
        result["observed"] = type(exc).__name__
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
    return result


def probe_udp_echo(host: str, port: int, payload: bytes, timeout: float = 2.0) -> dict[str, Any]:
    expected_sha = hashlib.sha256(payload).hexdigest()
    result: dict[str, Any] = {
        "status": "fail",
        "bytes_sent": len(payload),
        "bytes_received": 0,
        "sha256_expected": expected_sha,
        "sha256_observed": None,
    }
    sock: Optional[socket.socket] = None
    try:
        _assert_loopback_target(host, port)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(timeout)
        sock.sendto(payload, (host, port))
        data, _peer = sock.recvfrom(65535)
        result["bytes_received"] = len(data)
        result["sha256_observed"] = hashlib.sha256(data).hexdigest()
        if data == payload:
            result["status"] = "pass"
            result["observed"] = "exact_echo"
        else:
            result["observed"] = "echo_mismatch"
    except Exception as exc:
        result["observed"] = type(exc).__name__
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
    return result


def _verify_dns_a_response(response: bytes, query: bytes, expected_id: int, expected_ip: str) -> None:
    if len(response) < 12:
        raise ValueError("DNS response shorter than header")
    txid, flags, qdcount, ancount, nscount, arcount = struct.unpack("!HHHHHH", response[:12])
    if txid != expected_id:
        raise ValueError("DNS id mismatch")
    if not (flags & 0x8000):
        raise ValueError("DNS QR bit not set")
    if not (flags & 0x0400):
        raise ValueError("DNS AA bit not set")
    if not (flags & 0x0080):
        raise ValueError("DNS RA bit not set")
    if (flags & 0x000F) != 0:
        raise ValueError("DNS RCODE nonzero")
    if (qdcount, ancount, nscount) != (1, 1, 0):
        raise ValueError("DNS counts unexpected")
    question = query[12:]
    if response[12 : 12 + len(question)] != question:
        raise ValueError("DNS question not preserved")
    answer = response[12 + len(question) :]
    if len(answer) != 16 or answer[:2] != b"\xc0\x0c":
        raise ValueError("DNS answer shape unexpected")
    rtype, rclass, _ttl, rdlen = struct.unpack("!HHIH", answer[2:12])
    if (rtype, rclass, rdlen) != (DNS_TYPE_A, DNS_CLASS_IN, 4):
        raise ValueError("DNS answer RR unexpected")
    if socket.inet_ntoa(answer[12:16]) != expected_ip:
        raise ValueError("DNS answer IP mismatch")
    if arcount != 0:
        raise ValueError("DNS ARCOUNT unexpected")


def probe_dns_synthetic(host: str, port: int, timeout: float = 2.0) -> dict[str, Any]:
    result: dict[str, Any] = {
        "status": "fail",
        "qname": PROBE_DNS_NAME,
        "qtype": "A",
        "expected_answer": PROBE_DNS_ANSWER,
    }
    sock: Optional[socket.socket] = None
    try:
        _assert_loopback_target(host, port)
        txid = 0x4E4C
        query = build_dns_query(txid, PROBE_DNS_NAME, DNS_TYPE_A, DNS_CLASS_IN)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(timeout)
        sock.sendto(query, (host, port))
        response, _peer = sock.recvfrom(4096)
        _verify_dns_a_response(response, query, txid, PROBE_DNS_ANSWER)
        result["response_bytes"] = len(response)
        result["status"] = "pass"
        result["observed"] = "synthetic_a_match"
    except Exception as exc:
        result["observed"] = type(exc).__name__
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
    return result


def probe_dns_non_match_no_recursion(host: str, port: int, timeout: float = 0.35) -> dict[str, Any]:
    result: dict[str, Any] = {
        "status": "fail",
        "qname": PROBE_DNS_NONMATCH,
        "replied": False,
        "recursion": False,
    }
    sock: Optional[socket.socket] = None
    try:
        _assert_loopback_target(host, port)
        query = build_dns_query(0x1111, PROBE_DNS_NONMATCH, DNS_TYPE_A, DNS_CLASS_IN)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(timeout)
        sock.sendto(query, (host, port))
        try:
            data, _peer = sock.recvfrom(4096)
            result["replied"] = True
            result["response_bytes"] = len(data)
            result["observed"] = "unexpected_reply"
        except socket.timeout:
            result["status"] = "pass"
            result["observed"] = "ignored_no_reply"
    except Exception as exc:
        result["observed"] = type(exc).__name__
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
    return result


def _close_proc_pipes(proc: subprocess.Popen[str]) -> None:
    for stream in (proc.stdout, proc.stderr):
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass


def _stop_process(proc: Optional[subprocess.Popen[str]], timeout: float = 5.0) -> tuple[Optional[int], bool]:
    if proc is None:
        return None, False
    killed = False
    if proc.poll() is None:
        try:
            proc.send_signal(signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            killed = True
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                pass
    return proc.returncode, killed


def _launch_fixture(
    fixture_path: Path,
    work_dir: Path,
    tcp_mode: str = "echo",
    duration: float = 30.0,
    startup_timeout: float = 5.0,
) -> tuple[Optional[subprocess.Popen[str]], Optional[dict[str, Any]], Path, Path, Optional[str]]:
    work_dir.mkdir(parents=True, exist_ok=True)
    ready_path = work_dir / "readiness.json"
    log_path = work_dir / "fixture.jsonl"
    for stale in (ready_path, log_path):
        try:
            stale.unlink()
        except FileNotFoundError:
            pass
    cmd = [
        sys.executable,
        str(fixture_path),
        "--host",
        "127.0.0.1",
        "--tcp-port",
        "0",
        "--udp-port",
        "0",
        "--dns-port",
        "0",
        "--answer",
        f"{PROBE_DNS_NAME}={PROBE_DNS_ANSWER}",
        "--ready-file",
        str(ready_path),
        "--log",
        str(log_path),
        "--duration",
        str(duration),
        "--tcp-mode",
        tcp_mode,
    ]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    except OSError as exc:
        return None, None, ready_path, log_path, f"fixture launch error: {type(exc).__name__}"
    deadline = time.monotonic() + startup_timeout
    while time.monotonic() < deadline:
        if ready_path.exists():
            try:
                data = json.loads(ready_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                data = None
            if isinstance(data, dict):
                return proc, data, ready_path, log_path, None
        if proc.poll() is not None:
            stderr_text = ""
            if proc.stderr is not None:
                try:
                    stderr_text = proc.stderr.read()
                except Exception:
                    stderr_text = ""
            _close_proc_pipes(proc)
            detail = stderr_text.strip().splitlines()[-1][:200] if stderr_text.strip() else ""
            message = f"fixture exited before readiness (rc={proc.returncode})"
            if detail:
                message += f": {detail}"
            return None, None, ready_path, log_path, message
        time.sleep(0.01)
    _stop_process(proc)
    _close_proc_pipes(proc)
    return None, None, ready_path, log_path, "fixture readiness timeout"


def probe_fixture_failure_mode(fixture_path: Path, work_dir: Path, startup_timeout: float = 5.0) -> dict[str, Any]:
    """Launch a second fixture in immediate-FIN mode and verify the failure path."""
    neg_dir = work_dir / "negative"
    proc, ready, ready_path, _log_path, err = _launch_fixture(
        fixture_path, neg_dir, tcp_mode="fin", duration=10.0, startup_timeout=startup_timeout
    )
    if err is not None:
        return {"status": "fail", "mode": "fin", "observed": "launch_failed", "error": err}
    check: dict[str, Any] = {"status": "fail", "mode": "fin", "observed": "not_observed"}
    try:
        readiness_errors = validate_readiness(ready)
        if readiness_errors:
            check["error"] = "negative fixture readiness invalid"
            return check
        host = str(ready["host"])
        port = int(ready["tcp_port"])
        observed = "unknown"
        sock: Optional[socket.socket] = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(2.0)
            try:
                sock.connect((host, port))
                try:
                    data = sock.recv(64)
                    observed = "eof_no_data" if data == b"" else f"unexpected_data_{len(data)}"
                except ConnectionResetError:
                    observed = "reset"
            except ConnectionRefusedError:
                observed = "refused"
            except ConnectionResetError:
                observed = "reset"
        except Exception as exc:
            observed = f"error_{type(exc).__name__}"
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
        check["observed"] = observed
        if observed in {"eof_no_data", "reset", "refused"}:
            check["status"] = "pass"
        else:
            check["error"] = "failure mode did not refuse or close immediately"
    finally:
        rc, killed = _stop_process(proc)
        readiness_removed = not ready_path.exists()
        check["fixture_exit_code"] = rc
        check["readiness_removed"] = readiness_removed
        check["killed"] = killed
        if rc != 0 or killed or not readiness_removed:
            check["status"] = "fail"
            if "error" not in check:
                check["error"] = "failure-mode fixture lifecycle failed"
        _close_proc_pipes(proc)
    return check


def verify_fixture_log(
    log_path: Path,
    expect_echo: bool = True,
    tcp_payload: Optional[bytes] = None,
    udp_payload: Optional[bytes] = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {"status": "fail", "line_count": 0, "missing_events": [], "checks": {}}
    try:
        text = log_path.read_text(encoding="utf-8")
    except OSError:
        result["error"] = "fixture log unreadable"
        return result
    records: list[dict[str, Any]] = []
    parse_errors = 0
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            parse_errors += 1
            continue
        if isinstance(record, dict):
            records.append(record)
        else:
            parse_errors += 1
    schema_ok = (
        parse_errors == 0
        and bool(records)
        and all(
            record.get("schema") == FIXTURE_LOG_SCHEMA
            and isinstance(record.get("event"), str)
            and isinstance(record.get("monotonic_ns"), int)
            for record in records
        )
    )
    events = {record.get("event") for record in records}
    required = {"fixture_start", "listen_udp", "listen_dns", "udp_echo", "dns_answer", "fixture_stop"}
    if expect_echo:
        required |= {"listen_tcp", "tcp_accept", "tcp_echo", "tcp_close"}
    missing = sorted(required - events)
    payload_marker_absent = "ps3apk-netlab-conformance" not in text
    no_payload_key = all("payload" not in record for record in records)
    stop_records = [r for r in records if r.get("event") == "fixture_stop"]
    lingering_zero = bool(stop_records) and all(r.get("lingering_threads") == 0 for r in stop_records)
    dns_match_logged = any(
        r.get("event") == "dns_query"
        and r.get("qname") == PROBE_DNS_NAME
        and r.get("matched") is True
        and r.get("action") == "answered_synthetic_a"
        and r.get("recursion") is False
        for r in records
    ) and any(
        r.get("event") == "dns_answer"
        and r.get("qname") == PROBE_DNS_NAME
        and r.get("answer_ip") == PROBE_DNS_ANSWER
        for r in records
    )
    dns_nonmatch_logged = any(
        r.get("event") == "dns_query"
        and r.get("qname") == PROBE_DNS_NONMATCH
        and r.get("matched") is False
        and r.get("answered") is False
        and r.get("action") == "ignored_no_recursion"
        and r.get("recursion") is False
        for r in records
    )
    echo_hashes_match = True
    if expect_echo and tcp_payload is not None and udp_payload is not None:
        tcp_sha = hashlib.sha256(tcp_payload).hexdigest()
        udp_sha = hashlib.sha256(udp_payload).hexdigest()
        echo_hashes_match = any(
            r.get("event") == "tcp_close"
            and r.get("total_bytes") == len(tcp_payload)
            and r.get("sha256") == tcp_sha
            for r in records
        ) and any(
            r.get("event") == "udp_echo"
            and r.get("bytes") == len(udp_payload)
            and r.get("sha256") == udp_sha
            for r in records
        )
    peers_loopback = all(
        str(r.get("peer", "")).startswith("127.") for r in records if "peer" in r
    )
    checks = {
        "schema_valid": schema_ok,
        "payload_absent": payload_marker_absent,
        "no_payload_key": no_payload_key,
        "lingering_threads_zero": lingering_zero,
        "dns_match_logged": dns_match_logged,
        "dns_nonmatch_logged": dns_nonmatch_logged,
        "echo_hashes_match": echo_hashes_match,
        "peers_loopback": peers_loopback,
    }
    ok = schema_ok and not missing and all(checks.values())
    result["status"] = "pass" if ok else "fail"
    result["line_count"] = len(records)
    result["missing_events"] = missing
    result["checks"] = checks
    if not ok:
        reasons = [name for name, value in checks.items() if not value]
        if missing:
            reasons.append("missing_events")
        result["failure_reasons"] = reasons
    return result


def _make_report(title: str, profile_display: str, mode: str) -> dict[str, Any]:
    return {
        "schema": SCHEMA_CONFORMANCE,
        "title": title,
        "profile": profile_display,
        "generated_at_utc": _utc_now(),
        "stages": {
            "transport": "fail",
            "endpoint_reachability": "not_tested",
            "auth_login": "not_tested",
            "lobby": "not_tested",
            "matchmaking": "not_tested",
            "joined_match": "not_tested",
            "peer_play": "not_tested",
        },
        "official_backend_contacted": False,
        "live_claim": False,
        "rcpn_compatible": False,
        "replacement_server_evidence": EXPECTED_REPLACEMENT.get(title, "not_available"),
        "ok": False,
        "status": "failed",
        "exit_code": 1,
        "details": {
            "profile_validation": {"valid": False, "errors": [], "checks": {}},
            "transport": {
                "mode": mode,
                "status": "fail",
                "checks": {},
                "failure_reasons": [],
            },
            "endpoint_reachability": {
                "status": "not_tested",
                "scope": "local_fixture_only",
                "official_backend_contacted": False,
            },
        },
    }


def _finalize(report: dict[str, Any]) -> dict[str, Any]:
    profile_valid = bool(report["details"]["profile_validation"].get("valid"))
    transport = report["details"]["transport"]
    checks = transport.get("checks", {})
    failed = [
        name
        for name, check in checks.items()
        if not isinstance(check, dict) or check.get("status") != "pass"
    ]
    prior = list(transport.get("failure_reasons", []))
    reasons: list[str] = []
    for item in prior + failed:
        if item not in reasons:
            reasons.append(item)
    transport["failure_reasons"] = reasons
    transport_ok = bool(checks) and not failed and not prior
    transport["status"] = "pass" if transport_ok and profile_valid else "fail"
    report["stages"]["transport"] = transport["status"]
    # Claims never escalate beyond not_tested in this lab.
    for stage in STAGE_CLAIMS:
        report["stages"][stage] = "not_tested"
    if report["stages"].get("endpoint_reachability") not in {"local_fixture_only", "not_tested"}:
        report["stages"]["endpoint_reachability"] = "not_tested"
    report["official_backend_contacted"] = False
    report["live_claim"] = False
    report["rcpn_compatible"] = False
    report["replacement_server_evidence"] = EXPECTED_REPLACEMENT.get(report["title"], "not_available")
    ok = profile_valid and transport_ok and report["stages"]["transport"] == "pass"
    report["ok"] = ok
    report["status"] = "passed" if ok else "failed"
    report["exit_code"] = 0 if ok else 1
    return report


def run_conformance(
    title: str,
    profile_path: Optional[str] = None,
    endpoints_path: Optional[str] = None,
    fixture_path: Optional[str] = None,
    fixture_tcp_mode: str = "echo",
    work_dir: Optional[str] = None,
    startup_timeout: float = 5.0,
    dns_timeout: float = 0.35,
) -> dict[str, Any]:
    """Run staged local-only conformance probes and return the report object."""
    if title not in EXPECTED_REPLACEMENT:
        raise ValueError(f"unsupported title: {title}")
    title_dir = Path(__file__).resolve().parent
    profile = Path(profile_path) if profile_path else title_dir / DEFAULT_TITLES[title]
    profile_display = _display_path(profile)
    mode = "external_endpoints" if endpoints_path else "self_launched"
    report = _make_report(title, profile_display, mode)

    profile_data, load_err = _load_json_file(profile)
    if load_err is not None:
        report["details"]["profile_validation"] = {
            "valid": False,
            "errors": [f"profile {load_err}"],
            "checks": {"valid": False},
        }
        return _finalize(report)
    errors, checks = validate_profile(profile_data, title)
    report["details"]["profile_validation"] = {"valid": not errors, "errors": errors, "checks": checks}
    if errors:
        return _finalize(report)

    checks_out: dict[str, Any] = {}
    proc: Optional[subprocess.Popen[str]] = None
    ready_path: Optional[Path] = None
    log_path: Optional[Path] = None
    base_work: Optional[Path] = None
    auto_work: Optional[Path] = None
    fixture_file: Optional[Path] = Path(fixture_path) if fixture_path else None
    try:
        if endpoints_path:
            ready_path = Path(endpoints_path)
            readiness, ready_err = _load_json_file(ready_path)
            if ready_err is not None:
                checks_out["readiness_valid"] = {"status": "fail", "errors": [ready_err]}
                report["details"]["transport"]["checks"] = checks_out
                return _finalize(report)
        else:
            if fixture_tcp_mode not in {"echo", "fin", "rst", "refused"}:
                raise ValueError("unsupported fixture_tcp_mode")
            if fixture_file is None:
                fixture_file = title_dir.parent / "fixtures" / "local_fixture.py"
            if work_dir:
                base_work = Path(work_dir)
                base_work.mkdir(parents=True, exist_ok=True)
            else:
                auto_work = Path(tempfile.mkdtemp(prefix="conformance-", dir=_scratch_root()))
                base_work = auto_work
            proc, readiness, ready_path, log_path, launch_err = _launch_fixture(
                fixture_file,
                base_work,
                tcp_mode=fixture_tcp_mode,
                duration=30.0,
                startup_timeout=startup_timeout,
            )
            if launch_err is not None or readiness is None:
                checks_out["readiness_valid"] = {
                    "status": "fail",
                    "errors": [launch_err or "fixture did not provide readiness"],
                }
                report["details"]["transport"]["checks"] = checks_out
                return _finalize(report)

        ready_errors = validate_readiness(readiness)
        if ready_errors:
            checks_out["readiness_valid"] = {"status": "fail", "errors": ready_errors}
            report["details"]["transport"]["checks"] = checks_out
            return _finalize(report)
        checks_out["readiness_valid"] = {"status": "pass"}

        host = str(readiness["host"])
        tcp_port = int(readiness["tcp_port"])
        udp_port = int(readiness["udp_port"])
        dns_port = int(readiness["dns_port"])
        report["stages"]["endpoint_reachability"] = "local_fixture_only"
        report["details"]["endpoint_reachability"].update(
            {
                "status": "local_fixture_only",
                "scope": "local_fixture_only",
                "official_backend_contacted": False,
                "target_host": host,
                "ports": {"tcp": tcp_port, "udp": udp_port, "dns": dns_port},
            }
        )
        tcp_payload = _tcp_payload(title)
        udp_payload = _udp_payload(title)
        checks_out["tcp_echo"] = probe_tcp_echo(host, tcp_port, tcp_payload)
        checks_out["udp_echo"] = probe_udp_echo(host, udp_port, udp_payload)
        checks_out["dns_synthetic_a"] = probe_dns_synthetic(host, dns_port)
        checks_out["dns_non_match_no_recursion"] = probe_dns_non_match_no_recursion(
            host, dns_port, timeout=dns_timeout
        )

        if not endpoints_path:
            assert base_work is not None and fixture_file is not None
            if fixture_tcp_mode == "echo":
                checks_out["tcp_failure_mode"] = probe_fixture_failure_mode(
                    fixture_file, base_work, startup_timeout=startup_timeout
                )
            rc, killed = _stop_process(proc)
            stopping_proc = proc
            proc = None
            if stopping_proc is not None:
                _close_proc_pipes(stopping_proc)
            readiness_removed = bool(ready_path) and not ready_path.exists()
            checks_out["fixture_shutdown"] = {
                "status": "pass" if rc == 0 and not killed and readiness_removed else "fail",
                "exit_code": rc,
                "killed": killed,
                "readiness_removed": readiness_removed,
            }
            if log_path is not None:
                checks_out["fixture_log"] = verify_fixture_log(
                    log_path,
                    expect_echo=(fixture_tcp_mode == "echo"),
                    tcp_payload=tcp_payload,
                    udp_payload=udp_payload,
                )

        report["details"]["transport"]["checks"] = checks_out
        return _finalize(report)
    except Exception as exc:
        checks_out["internal_error"] = {"status": "fail", "error": f"{type(exc).__name__}: {exc}"}
        report["details"]["transport"]["checks"] = checks_out
        return _finalize(report)
    finally:
        if proc is not None:
            _stop_process(proc)
            _close_proc_pipes(proc)
        if auto_work is not None:
            shutil.rmtree(auto_work, ignore_errors=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Staged local-only conformance probes for MW2/BO1 network lab profiles.",
        epilog=(
            "Exit status is 0 only when title profile validation and all local transport "
            "probes pass.  Official backend hostnames are never resolved or contacted."
        ),
    )
    parser.add_argument("--title", choices=("mw2", "bo1"), required=True, help="title profile to validate and probe")
    parser.add_argument(
        "--endpoints",
        default=None,
        metavar="READINESS_JSON",
        help="readiness JSON from an already-running local fixture (external endpoints mode)",
    )
    parser.add_argument("--out", default=None, metavar="REPORT_JSON", help="atomically write the staged JSON report here")
    parser.add_argument("--profile", default=None, metavar="PROFILE_JSON", help="override title profile JSON path")
    parser.add_argument("--fixture", default=None, metavar="FIXTURE_PY", help="fixture script path for standalone mode")
    parser.add_argument(
        "--fixture-tcp-mode",
        choices=("echo", "fin", "rst", "refused"),
        default="echo",
        help="TCP mode for the self-launched fixture (negative test modes must fail)",
    )
    parser.add_argument("--work-dir", default=None, metavar="DIR", help="work directory for self-launched fixture files")
    parser.add_argument("--startup-timeout", type=float, default=5.0, help="seconds to wait for fixture readiness")
    parser.add_argument("--dns-timeout", type=float, default=0.35, help="seconds to wait proving non-matching DNS gets no reply")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    report = run_conformance(
        title=args.title,
        profile_path=args.profile,
        endpoints_path=args.endpoints,
        fixture_path=args.fixture,
        fixture_tcp_mode=args.fixture_tcp_mode,
        work_dir=args.work_dir,
        startup_timeout=args.startup_timeout,
        dns_timeout=args.dns_timeout,
    )
    if args.out:
        try:
            write_readiness_atomic(args.out, report)
        except OSError as exc:
            report["ok"] = False
            report["status"] = "failed"
            report["exit_code"] = 1
            report["details"]["output_error"] = f"could not write --out report: {type(exc).__name__}: {exc}"
    print(json.dumps(report, sort_keys=True, indent=2, ensure_ascii=True))
    return int(report.get("exit_code", 1))


if __name__ == "__main__":
    sys.exit(main())
