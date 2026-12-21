#!/usr/bin/env python3
"""Executable Godspeed quality gate for PS3APK.

Stdlib-only. Evaluates a pinned evidence bundle and emits a deterministic
verdict JSON. Exit code 0 only when every mandatory rung PASSes.
Missing evidence or artifacts never PASS (BLOCKED/FAIL). AVD/emulator runs are
PREFLIGHT_ONLY and can never satisfy acceptance or physical thresholds.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ps3apk_cli import StrictArgumentParser, write_atomic  # noqa: E402

SPEC_PATH = Path(__file__).resolve().parent / "gate_spec.json"

PASS = "PASS"
FAIL = "FAIL"
BLOCKED = "BLOCKED"
PREFLIGHT_ONLY = "PREFLIGHT_ONLY"
STATUS_PRIORITY = {FAIL: 3, PREFLIGHT_ONLY: 2, BLOCKED: 1, PASS: 0}

HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
HEX16PLUS = re.compile(r"^[0-9a-f]{16,64}$")
EVENT_KEYS = {"t_mono_ns", "session_id", "client_id", "event", "fields"}
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
MODEL_KEYS = ("mode", "mode_class", "playlist", "menu", "menu_mode", "game_mode")
ALLOWED_MP = {"multiplayer", "mp", "online_multiplayer", "online", "multi"}
OUT_OF_SCOPE_TOKENS = (
    "campaign",
    "zombie",
    "specop",
    "spec_op",
    "spec ops",
    "specops",
    "special ops",
    "local",
    "split",
    "combat training",
    "survival",
    "co-op",
    "coop",
    "single player",
    "singleplayer",
)
CRASH_RE = re.compile(
    r"FATAL EXCEPTION|Fatal signal \d+|Abort message|ANR in |am_anr|E AndroidRuntime|"
    r"ANR in .+|tombstone"
)
EXIT_CRASH_RE = re.compile(
    r"(?i)(\breason\s*[=:]\s*(?:4|5|6)\b|\b(?:crash|anr|fatal|abort|signal)\b)"
)
THERMAL_SEVERE_RE = re.compile(r"(?i)(\bemergency\b|\bshutdown\b|thermal[^\n]*\bsevere\b)")

SECRET_PATTERNS = [
    ("SECRET_EMAIL", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    (
        "SECRET_ASSIGNMENT",
        re.compile(
            r"(?i)\b(?:password|passwd|token|secret|api[_-]?key)\b[\"']?\s*[:=]\s*[\"']?([^\s\"',}]{6,})"
        ),
    ),
    ("SECRET_PSID", re.compile(r"(?i)" + "00000001" + "00850001" + "[0-9a-f]{16}")),
    ("SECRET_HOST_PATH", re.compile(r"/(?:home|Users)/[A-Za-z0-9._-]+/")),
    ("SECRET_RAW_IP", re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")),
]

FORBIDDEN_KEYS = {
    "psn_id",
    "rpcn_id",
    "npid",
    "online_id",
    "account",
    "account_name",
    "account_id",
    "email",
    "password",
    "passwd",
    "token",
    "access_token",
    "refresh_token",
    "secret",
    "api_key",
    "serial",
    "serial_number",
    "serialno",
    "android_id",
    "mac",
    "mac_address",
    "hostname",
    "username",
    "user_name",
    "match_id",
    "console_id",
    "console_psid",
    "psid",
    "device_serial",
    "raw_serial",
}

CLAIM_KEYS = {
    "claims_psn",
    "claims_real_ps3_interop",
    "real_ps3_interop",
    "psn_connectivity",
    "psn_connected",
    "claims_real_ps3",
    "real_ps3_peer",
}

BINARY_EXTS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".mp4",
    ".webm",
    ".mkv",
    ".wav",
    ".mp3",
    ".ogg",
    ".gz",
    ".zip",
    ".7z",
    ".apk",
    ".so",
    ".elf",
    ".self",
    ".bin",
}
TEXT_EXTS = {".json", ".jsonl", ".txt", ".log", ".md", ".csv", ".yml", ".yaml", ""}


class Issue(Exception):
    def __init__(self, status: str, code: str, message: str, path: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.path = path


def load_spec() -> dict:
    with SPEC_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize_client(value: str) -> str:
    low = value.strip().lower()
    if low in ("a", "clienta", "client_a", "client-a"):
        return "A"
    if low in ("b", "clientb", "client_b", "client-b"):
        return "B"
    return value.strip()


def percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    idx = max(0, math.ceil(pct / 100.0 * len(ordered)) - 1)
    return ordered[idx]


def worst_status(statuses: list[str]) -> str:
    if not statuses:
        return PASS
    return max(statuses, key=lambda s: STATUS_PRIORITY.get(s, 0))


class Evaluator:
    def __init__(self, evidence: Path, apk: Path | None, spec: dict):
        self.evidence = evidence
        self.apk = apk
        self.spec = spec
        self.thresholds = spec["thresholds"]
        self.manifest: dict | None = None
        self.findings: list[dict] = []
        self.rungs: dict[str, dict[str, dict]] = {"G1": {}, "MW2": {}, "BO1": {}}
        self.title_identity: dict[str, dict] = {}
        self.identity: dict = {}
        self.apk_verified = False
        self.all_fail_identity = False

    # ---------- bookkeeping ----------
    def rel(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.evidence.resolve()).as_posix()
        except Exception:
            return path.name

    def add_finding(
        self,
        status: str,
        code: str,
        message: str,
        path: str = "",
        scope: str = "",
    ) -> None:
        self.findings.append(
            {
                "status": status,
                "code": code,
                "message": message,
                "path": path,
                "scope": scope,
            }
        )

    # ---------- artifacts ----------
    def require_artifact(self, directory: Path, name: str) -> Path:
        path = directory / name
        if not path.is_file() or path.stat().st_size == 0:
            raise Issue(
                BLOCKED,
                "MISSING_ARTIFACT",
                f"missing or empty required artifact: {name}",
                self.rel(path),
            )
        return path

    def read_text(self, path: Path) -> str:
        if not path.is_file() or path.stat().st_size == 0:
            raise Issue(
                BLOCKED,
                "MISSING_ARTIFACT",
                f"missing or empty required artifact: {path.name}",
                self.rel(path),
            )
        text = path.read_text(encoding="utf-8", errors="replace")
        if not text.strip():
            raise Issue(FAIL, "EMPTY_ARTIFACT", "artifact is empty", self.rel(path))
        return text

    def read_json(self, path: Path) -> dict:
        text = self.read_text(path)
        try:
            obj = json.loads(text)
        except Exception as exc:
            raise Issue(FAIL, "INVALID_JSON", f"invalid JSON: {exc}", self.rel(path))
        if not isinstance(obj, dict):
            raise Issue(FAIL, "INVALID_JSON", "expected a JSON object", self.rel(path))
        return obj

    def check_png(self, path: Path) -> None:
        if not path.is_file() or path.stat().st_size == 0:
            raise Issue(
                BLOCKED,
                "MISSING_ARTIFACT",
                f"missing or empty required artifact: {path.name}",
                self.rel(path),
            )
        data = path.read_bytes()
        if len(data) < 33 or not data.startswith(PNG_MAGIC):
            raise Issue(FAIL, "INVALID_PNG", "file is not a PNG image", self.rel(path))
        if data[12:16] != b"IHDR":
            raise Issue(FAIL, "INVALID_PNG", "PNG missing IHDR chunk", self.rel(path))
        width, height = struct.unpack(">II", data[16:24])
        if width == 0 or height == 0:
            raise Issue(FAIL, "INVALID_PNG", "PNG has zero dimensions", self.rel(path))

    def check_crash_tokens(self, text: str, path: str) -> None:
        match = CRASH_RE.search(text)
        if match:
            raise Issue(
                FAIL,
                "CRASH_OR_ANR",
                f"crash/ANR signature in logcat: {match.group(0)!r}",
                path,
            )

    # ---------- mode checks ----------
    def check_mode_value(self, key: str, value, path: str) -> None:
        if not isinstance(value, str):
            raise Issue(FAIL, "OUT_OF_SCOPE_MODE", f"{key} must be a string", path)
        low = value.strip().lower()
        if any(tok in low for tok in OUT_OF_SCOPE_TOKENS):
            raise Issue(
                FAIL,
                "OUT_OF_SCOPE_MODE",
                f"{key}={value!r} is campaign/Zombies/Spec Ops/local; only online multiplayer can satisfy commercial multiplayer",
                path,
            )
        if low not in ALLOWED_MP:
            raise Issue(
                FAIL,
                "OUT_OF_SCOPE_MODE",
                f"{key}={value!r} is not an online multiplayer mode",
                path,
            )

    def check_mode_fields(self, fields: dict, path: str) -> None:
        for key in MODEL_KEYS:
            if key in fields:
                self.check_mode_value(key, fields[key], path)

    def is_mp_fields(self, fields: dict) -> bool:
        for key in MODEL_KEYS:
            val = fields.get(key)
            if isinstance(val, str) and val.strip().lower() in ALLOWED_MP:
                return True
        return False

    def require_mp(self, obj: dict, key: str, path: str) -> None:
        if key not in obj:
            raise Issue(FAIL, "OUT_OF_SCOPE_MODE", f"missing required {key}", path)
        self.check_mode_value(key, obj[key], path)

    # ---------- events ----------
    def load_events(self, path: Path, expected_client: str | None) -> list[dict]:
        text = self.read_text(path)
        rel = self.rel(path)
        events: list[dict] = []
        prev_t = None
        for idx, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except Exception as exc:
                raise Issue(
                    FAIL,
                    "MALFORMED_JSONL",
                    f"line {idx} is not valid JSON: {exc}",
                    rel,
                )
            if not isinstance(obj, dict) or set(obj.keys()) != EVENT_KEYS:
                raise Issue(
                    FAIL,
                    "INVALID_EVENT_SCHEMA",
                    f"line {idx} must have exactly keys {sorted(EVENT_KEYS)}",
                    rel,
                )
            t = obj["t_mono_ns"]
            if isinstance(t, bool) or not isinstance(t, int) or t < 0:
                raise Issue(FAIL, "INVALID_EVENT_SCHEMA", f"line {idx}: bad t_mono_ns", rel)
            if not isinstance(obj["session_id"], str) or not obj["session_id"].strip():
                raise Issue(FAIL, "INVALID_EVENT_SCHEMA", f"line {idx}: bad session_id", rel)
            if not isinstance(obj["client_id"], str) or not obj["client_id"].strip():
                raise Issue(FAIL, "INVALID_EVENT_SCHEMA", f"line {idx}: bad client_id", rel)
            if obj["event"] not in self.spec["events"]:
                raise Issue(
                    FAIL,
                    "INVALID_EVENT_SCHEMA",
                    f"line {idx}: unknown event {obj['event']!r}",
                    rel,
                )
            if not isinstance(obj["fields"], dict):
                raise Issue(FAIL, "INVALID_EVENT_SCHEMA", f"line {idx}: fields must be object", rel)
            if prev_t is not None and t < prev_t:
                raise Issue(FAIL, "NON_MONOTONIC_EVENTS", f"line {idx}: t_mono_ns decreased", rel)
            prev_t = t
            norm = normalize_client(obj["client_id"])
            if expected_client is not None and norm != expected_client:
                raise Issue(
                    FAIL,
                    "CLIENT_ID_MISMATCH",
                    f"line {idx}: client_id {obj['client_id']!r} in client{expected_client} evidence",
                    rel,
                )
            self.check_mode_fields(obj["fields"], rel)
            events.append(obj)
        if not events:
            raise Issue(BLOCKED, "MISSING_EVIDENCE", "gate_events.jsonl has no events", rel)
        sessions = {e["session_id"] for e in events}
        if len(sessions) != 1:
            raise Issue(FAIL, "SESSION_ID_INCONSISTENT", "multiple session_id values in one run", rel)
        if not any(e["event"] == "session_start" for e in events):
            raise Issue(FAIL, "MISSING_SESSION_START", "gate_events.jsonl lacks session_start", rel)
        return events

    @staticmethod
    def events_of(events: list[dict], name: str) -> list[dict]:
        return [e for e in events if e["event"] == name]

    def net_events(self, events: list[dict]) -> list[dict]:
        return self.events_of(events, "net")

    # ---------- global checks ----------
    def verify_hashes_manifest(self) -> None:
        hp = self.evidence / "hashes.sha256"
        if not hp.is_file() or hp.stat().st_size == 0:
            self.add_finding(BLOCKED, "MISSING_HASHES_MANIFEST", "hashes.sha256 is missing or empty", "hashes.sha256")
            return
        listed: dict[str, str] = {}
        text = hp.read_text(encoding="utf-8", errors="replace")
        for idx, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            match = re.match(r"^([0-9a-f]{64}) [ *](.+)$", line)
            if not match:
                self.add_finding(FAIL, "INVALID_HASHES_MANIFEST", f"bad line {idx}", "hashes.sha256")
                continue
            digest, rel = match.group(1), match.group(2).strip()
            if rel.startswith("/") or ".." in Path(rel).parts:
                self.add_finding(FAIL, "INVALID_HASHES_PATH", "path must be bundle-relative", "hashes.sha256")
                continue
            if rel in listed:
                self.add_finding(FAIL, "DUPLICATE_HASH_ENTRY", f"duplicate entry for {rel}", "hashes.sha256")
                continue
            listed[rel] = digest
        if (self.evidence / "manifest.json").is_file() and "manifest.json" not in listed:
            self.add_finding(FAIL, "HASHES_MANIFEST_INCOMPLETE", "manifest.json is not hashed", "hashes.sha256")
        actual_files = sorted(
            p.relative_to(self.evidence).as_posix()
            for p in self.evidence.rglob("*")
            if p.is_file() and p.name != "hashes.sha256" and p.parent.name != "__pycache__"
        )
        for rel in actual_files:
            if rel not in listed:
                self.add_finding(FAIL, "UNHASHED_ARTIFACT", f"{rel} is not listed in hashes.sha256", rel)
        for rel, expected in sorted(listed.items()):
            path = self.evidence / rel
            if not path.is_file():
                self.add_finding(FAIL, "HASHED_ARTIFACT_MISSING", f"{rel} is listed but missing", rel)
                continue
            actual = sha256_file(path)
            if actual != expected:
                self.add_finding(
                    FAIL,
                    "HASH_MISMATCH",
                    f"sha256 mismatch for {rel}",
                    rel,
                )

    def scan_redaction(self) -> None:
        # Redaction declaration in manifest.
        if isinstance(self.manifest, dict):
            red = self.manifest.get("redaction")
            if not isinstance(red, dict) or red.get("verified") is not True or not str(red.get("method", "")).strip():
                self.add_finding(
                    FAIL,
                    "REDACTION_NOT_VERIFIED",
                    "manifest.redaction.verified must be true with a non-empty method",
                    "manifest.json",
                )
        for path in sorted(self.evidence.rglob("*")):
            if not path.is_file():
                continue
            rel = self.rel(path)
            if path.name == "hashes.sha256":
                continue
            ext = path.suffix.lower()
            if ext in BINARY_EXTS:
                continue
            data = path.read_bytes()
            if b"\x00" in data[:1024]:
                continue
            text = data.decode("utf-8", errors="replace")
            for code, pattern in SECRET_PATTERNS:
                match = pattern.search(text)
                if match:
                    token = match.group(0)
                    redacted = token[:3] + "***"
                    self.add_finding(
                        FAIL,
                        "UNREDACTED_ARTIFACT",
                        f"secret/raw identifier pattern in artifact ({code}: {redacted})",
                        rel,
                    )
                    break
            self._scan_json_keys(path, rel, text)

    def _scan_json_keys(self, path: Path, rel: str, text: str) -> None:
        ext = path.suffix.lower()
        objects: list = []
        if ext == ".json":
            try:
                objects.append(json.loads(text))
            except Exception:
                return
        elif ext == ".jsonl":
            for line in text.splitlines():
                if not line.strip():
                    continue
                try:
                    objects.append(json.loads(line))
                except Exception:
                    continue
        else:
            return
        stack = list(objects)
        while stack:
            obj = stack.pop()
            if isinstance(obj, dict):
                for key, val in obj.items():
                    if key in FORBIDDEN_KEYS:
                        self.add_finding(
                            FAIL,
                            "RAW_IDENTIFIER_KEY",
                            f"forbidden raw identifier key {key!r}; use a hash field instead",
                            rel,
                        )
                    stack.append(val)
            elif isinstance(obj, list):
                stack.extend(obj)

    def find_claim_flags(self, obj, path: str) -> list[tuple[str, object]]:
        found: list[tuple[str, object]] = []
        stack = [obj]
        while stack:
            cur = stack.pop()
            if isinstance(cur, dict):
                for key, val in cur.items():
                    if key in CLAIM_KEYS and val not in (False, None):
                        found.append((key, val))
                    stack.append(val)
            elif isinstance(cur, list):
                stack.extend(cur)
        return found

    # ---------- identity ----------
    def parse_identity(self) -> None:
        m = self.manifest
        if not isinstance(m, dict):
            return
        spec = self.spec
        apk_sha = m.get("apk_sha256")
        source_commit = m.get("source_commit")
        identity = {
            "apk_sha256": apk_sha,
            "apk_sha256_verified": False,
            "source_commit": source_commit,
            "firmware": m.get("firmware"),
            "backend": None,
            "titles": {},
        }
        self.identity = identity

        def req(cond: bool, code: str, msg: str, path: str = "manifest.json") -> bool:
            if not cond:
                self.add_finding(FAIL, code, msg, path)
            return cond

        req(m.get("gate_version") == spec["gate_version"], "GATE_VERSION_MISMATCH", "manifest gate_version mismatch")
        req(isinstance(m.get("run_id"), str) and bool(m.get("run_id", "").strip()), "MISSING_RUN_ID", "run_id required")
        req(isinstance(source_commit, str) and bool(HEX40.match(source_commit)), "INVALID_SOURCE_COMMIT", "source_commit must be 40 hex")
        req(isinstance(apk_sha, str) and bool(HEX64.match(apk_sha)), "INVALID_APK_SHA256", "apk_sha256 must be 64 hex")

        fw = m.get("firmware")
        if isinstance(fw, dict):
            if fw.get("version") not in spec["firmware_allowed_versions"]:
                self.add_finding(
                    FAIL,
                    "FIRMWARE_VERSION_MISMATCH",
                    f"firmware version {fw.get('version')!r} not in {spec['firmware_allowed_versions']}",
                )
            if not (isinstance(fw.get("sha256"), str) and HEX64.match(fw["sha256"])):
                self.add_finding(FAIL, "INVALID_FIRMWARE_SHA256", "firmware.sha256 must be 64 hex")
        else:
            self.add_finding(FAIL, "MISSING_FIRMWARE_IDENTITY", "firmware {version, sha256} required")

        clients = m.get("clients")
        if not isinstance(clients, dict) or set(clients.keys()) != {"A", "B"}:
            self.add_finding(FAIL, "INVALID_CLIENTS", "clients must contain exactly A and B")
        else:
            serials, accounts = [], []
            for side in ("A", "B"):
                client = clients.get(side)
                if not isinstance(client, dict):
                    self.add_finding(FAIL, "INVALID_CLIENT", f"client {side} must be an object")
                    continue
                dev = client.get("device")
                if not isinstance(dev, dict):
                    self.add_finding(FAIL, "MISSING_DEVICE", f"client {side} device required")
                    continue
                hc = dev.get("hardware_class")
                if hc not in ("physical", "avd", "emulator"):
                    self.add_finding(FAIL, "INVALID_HARDWARE_CLASS", f"client {side} hardware_class invalid: {hc!r}")
                if not (isinstance(dev.get("serial_hash"), str) and HEX16PLUS.match(dev["serial_hash"])):
                    self.add_finding(FAIL, "INVALID_SERIAL_HASH", f"client {side} device.serial_hash must be hashed hex")
                else:
                    serials.append(dev["serial_hash"])
                if not (isinstance(client.get("account_hash"), str) and HEX16PLUS.match(client["account_hash"])):
                    self.add_finding(FAIL, "INVALID_ACCOUNT_HASH", f"client {side} account_hash must be hashed hex")
                else:
                    accounts.append(client["account_hash"])
                if not isinstance(dev.get("abi"), str) or not dev.get("abi"):
                    self.add_finding(FAIL, "MISSING_ABI", f"client {side} device.abi required")
                if not isinstance(dev.get("model"), str) or not dev.get("model"):
                    self.add_finding(FAIL, "MISSING_MODEL", f"client {side} device.model required")
            if len(serials) == 2 and serials[0] == serials[1]:
                self.add_finding(FAIL, "DUPLICATE_DEVICE", "client A and B must be independent devices")
            if len(accounts) == 2 and accounts[0] == accounts[1]:
                self.add_finding(FAIL, "DUPLICATE_ACCOUNT", "client A and B must use distinct accounts")

        backend = m.get("backend")
        if not isinstance(backend, dict):
            self.add_finding(FAIL, "MISSING_BACKEND", "backend {type, server_config_sha256} required")
        else:
            btype = backend.get("type")
            if btype not in ("RPCN", "PSN", "custom"):
                self.add_finding(FAIL, "INVALID_BACKEND", f"backend.type invalid: {btype!r}")
            if not (isinstance(backend.get("server_config_sha256"), str) and HEX64.match(backend["server_config_sha256"])):
                self.add_finding(FAIL, "INVALID_BACKEND_CONFIG_HASH", "backend.server_config_sha256 must be 64 hex")
            identity["backend"] = {
                "type": btype,
                "server_config_sha256": backend.get("server_config_sha256"),
            }
            claims = self.find_claim_flags(m, "manifest.json")
            for key, val in claims:
                if key in ("claims_real_ps3_interop", "real_ps3_interop", "real_ps3_peer", "claims_real_ps3"):
                    self.add_finding(
                        FAIL,
                        "FALSE_INTEROP_CLAIM",
                        f"manifest claims {key}={val!r}; RPCN/emulator clients cannot interoperate with real PS3s",
                    )
                elif key in ("claims_psn", "psn_connectivity", "psn_connected") and btype != "PSN":
                    self.add_finding(
                        FAIL,
                        "RPCN_PSN_MISREPRESENTATION",
                        f"manifest claims {key}={val!r} with backend {btype!r}; RPCN != PSN",
                    )

        titles = m.get("titles")
        if not isinstance(titles, dict) or set(titles.keys()) != {"MW2", "BO1"}:
            self.add_finding(FAIL, "MISSING_TITLE", "manifest.titles must contain exactly MW2 and BO1")
        else:
            for title in ("MW2", "BO1"):
                tspec = spec["titles"][title]
                tobj = titles.get(title)
                ident = {"title_key": title}
                identity["titles"][title] = ident
                if not isinstance(tobj, dict):
                    self.add_finding(FAIL, "INVALID_TITLE_IDENTITY", f"titles.{title} must be object")
                    continue
                tid = tobj.get("title_id")
                ident["title_id"] = tid
                if tid not in tspec["allowed_title_ids"]:
                    self.add_finding(
                        FAIL,
                        "WRONG_TITLE",
                        f"titles.{title}.title_id {tid!r} is not a {title} title ID",
                    )
                media_raw = str(tobj.get("media", "")).strip().lower()
                media = {
                    "disc": "disc",
                    "blu-ray": "disc",
                    "bluray": "disc",
                    "bd": "disc",
                    "digital": "digital",
                    "psn": "digital",
                }.get(media_raw)
                ident["media"] = media
                if media not in tspec["media"]:
                    self.add_finding(FAIL, "WRONG_MEDIA", f"titles.{title}.media invalid: {tobj.get('media')!r}")
                app_ver = tobj.get("app_ver")
                ident["app_ver"] = app_ver
                if app_ver != tspec["app_ver"]:
                    self.add_finding(
                        FAIL,
                        "APP_VER_MISMATCH",
                        f"titles.{title}.app_ver {app_ver!r} != {tspec['app_ver']!r}",
                    )
                for field in ("update_sha256", "eboot_sha256"):
                    val = tobj.get(field)
                    ident[field] = val
                    if not (isinstance(val, str) and HEX64.match(val)):
                        self.add_finding(FAIL, "INVALID_TITLE_HASH", f"titles.{title}.{field} must be 64 hex")
                module = tobj.get("module")
                ident["module"] = module
                if not isinstance(module, str) or not module.strip():
                    self.add_finding(FAIL, "MISSING_MODULE", f"titles.{title}.module required")
                elif tspec.get("required_module") and module != tspec["required_module"]:
                    self.add_finding(
                        FAIL,
                        "WRONG_MODULE",
                        f"titles.{title}.module {module!r} != {tspec['required_module']!r}",
                    )
                ident["apk_sha256"] = tobj.get("apk_sha256")
                ident["source_commit"] = tobj.get("source_commit")
                if tobj.get("apk_sha256") != apk_sha:
                    self.add_finding(
                        FAIL,
                        "STALE_APK_SHA",
                        f"titles.{title}.apk_sha256 does not equal manifest apk_sha256",
                    )
                if tobj.get("source_commit") != source_commit:
                    self.add_finding(
                        FAIL,
                        "SOURCE_COMMIT_MISMATCH",
                        f"titles.{title}.source_commit does not equal manifest source_commit",
                    )

    def verify_apk(self) -> None:
        if not isinstance(self.manifest, dict):
            return
        expected = self.manifest.get("apk_sha256")
        if self.apk is None:
            self.add_finding(BLOCKED, "APK_ARTIFACT_NOT_PROVIDED", "--apk is required to verify the exact APK SHA-256")
            return
        if not self.apk.is_file():
            self.add_finding(BLOCKED, "MISSING_APK_ARTIFACT", "APK file does not exist", self.apk.name)
            return
        actual = sha256_file(self.apk)
        if not isinstance(expected, str) or actual != expected:
            self.add_finding(
                FAIL,
                "STALE_APK_SHA",
                "APK file sha256 does not match manifest apk_sha256",
            )
            return
        self.apk_verified = True
        if self.identity:
            self.identity["apk_sha256_verified"] = True

    def verify_title_run_identity(self, title: str) -> dict:
        result = {"status": PASS, "reasons": []}
        path = self.evidence / "g2" / title / "run_identity.json"
        rel = self.rel(path)
        try:
            obj = self.read_json(path)
        except Issue as issue:
            result["status"] = issue.status
            result["reasons"] = [issue.code]
            self.add_finding(issue.status, issue.code, issue.message, rel, f"{title}.run_identity")
            return result
        m = self.manifest if isinstance(self.manifest, dict) else {}
        titles = m.get("titles") if isinstance(m.get("titles"), dict) else {}
        tobj = titles.get(title) if isinstance(titles.get(title), dict) else {}
        checks = [
            ("apk_sha256", m.get("apk_sha256"), "STALE_APK_SHA", "run_identity apk_sha256 differs from manifest"),
            ("source_commit", m.get("source_commit"), "SOURCE_COMMIT_MISMATCH", "run_identity source_commit differs from manifest"),
            ("title_id", tobj.get("title_id"), "WRONG_TITLE", "run_identity title_id differs from manifest"),
        ]
        for field, expected, code, msg in checks:
            if obj.get(field) != expected:
                result["status"] = FAIL
                result["reasons"].append(code)
                self.add_finding(FAIL, code, msg, rel, f"{title}.run_identity")
        return result

    # ---------- rung helpers ----------
    def hardware_gate(self, sides: list[str], path: str) -> None:
        if not isinstance(self.manifest, dict):
            raise Issue(BLOCKED, "MISSING_MANIFEST", "manifest unavailable", path)
        clients = self.manifest.get("clients")
        if not isinstance(clients, dict):
            raise Issue(FAIL, "INVALID_CLIENTS", "manifest clients missing", path)
        for side in sides:
            client = clients.get(side)
            dev = client.get("device") if isinstance(client, dict) else None
            if not isinstance(dev, dict):
                raise Issue(FAIL, "MISSING_DEVICE", f"client {side} device missing", path)
            hc = dev.get("hardware_class")
            if hc in ("avd", "emulator"):
                raise Issue(
                    PREFLIGHT_ONLY,
                    "EMULATOR_PREFLIGHT_ONLY",
                    f"client {side} is an AVD/emulator; preflight only, cannot satisfy acceptance or physical thresholds",
                    path,
                )
            if hc != "physical":
                raise Issue(BLOCKED, "DEVICE_HARDWARE_CLASS_MISSING", f"client {side} hardware_class unknown", path)
            if dev.get("abi") != "arm64-v8a":
                raise Issue(
                    FAIL,
                    "NON_ARM64_DEVICE",
                    f"client {side} abi {dev.get('abi')!r} is not arm64-v8a; x86_64 translation cannot satisfy physical acceptance",
                    path,
                )

    def require_event(self, events: list[dict], name: str, path: str) -> list[dict]:
        found = self.events_of(events, name)
        if not found:
            raise Issue(FAIL, "MISSING_REQUIRED_EVENT", f"missing required event: {name}", path)
        return found

    def check_roster(self, path: Path) -> set[str]:
        obj = self.read_json(path)
        rel = self.rel(path)
        members = obj.get("members")
        if not isinstance(members, list) or len(members) != 2:
            raise Issue(FAIL, "ROSTER_NOT_TWO_MEMBERS", "roster must list exactly 2 members", rel)
        hashes: set[str] = set()
        for member in members:
            if not isinstance(member, dict):
                raise Issue(FAIL, "INVALID_ROSTER_MEMBER", "roster member must be object", rel)
            h = member.get("member_hash")
            if not isinstance(h, str) or not HEX16PLUS.match(h):
                raise Issue(FAIL, "INVALID_ROSTER_MEMBER_HASH", "member needs hashed member_hash", rel)
            hashes.add(h)
        if len(hashes) != 2:
            raise Issue(FAIL, "ROSTER_DUPLICATE_MEMBERS", "roster members must be distinct", rel)
        return hashes

    def check_net_matches(self, events: list[dict], fields_filter: dict, path: str) -> list[dict]:
        out = []
        for ev in self.net_events(events):
            f = ev["fields"]
            if all(f.get(k) == v for k, v in fields_filter.items()):
                out.append(ev)
        return out

    # ---------- G1 ----------
    def validate_g1_rung(self, rung: str, rung_spec: dict) -> dict:
        directory = self.evidence / "g1" / rung
        rel_dir = f"g1/{rung}"
        if not directory.is_dir():
            raise Issue(BLOCKED, "MISSING_RUNG_EVIDENCE", f"missing {rel_dir}", rel_dir)
        for artifact in rung_spec["required_artifacts"]:
            self.require_artifact(directory, artifact)
        for artifact in rung_spec["required_artifacts"]:
            if artifact.endswith(".png"):
                self.check_png(directory / artifact)
        events = self.load_events(directory / "gate_events.jsonl", "A")
        self.check_crash_tokens(self.read_text(directory / "logcat.txt"), f"{rel_dir}/logcat.txt")
        self.hardware_gate(["A"], rel_dir)

        if rung == "installed_launch":
            boots = self.require_event(events, "boot", f"{rel_dir}/gate_events.jsonl")
            boot = boots[0]
            f = boot["fields"]
            if f.get("debug_intent") is True or f.get("launch_origin") in (
                "debug_intent",
                "adb_am_start",
                "private_intent",
                "intent",
                "debug",
            ):
                raise Issue(
                    FAIL,
                    "PRIVATE_LAUNCH_INTENT",
                    "fixture must launch via consumer UI, not a private/debug intent",
                    f"{rel_dir}/gate_events.jsonl",
                )
            if f.get("launch_origin") not in ("ui", "launcher") or f.get("launcher_entry") is not True:
                raise Issue(
                    FAIL,
                    "LAUNCH_NOT_VIA_UI",
                    "boot event must record launch_origin ui/launcher and launcher_entry true",
                    f"{rel_dir}/gate_events.jsonl",
                )
            if not isinstance(f.get("package"), str) or not f.get("package"):
                raise Issue(FAIL, "MISSING_PACKAGE_IDENTITY", "boot event must record package", f"{rel_dir}/gate_events.jsonl")
            if not isinstance(f.get("activity"), str) or not f.get("activity"):
                raise Issue(FAIL, "MISSING_ACTIVITY_IDENTITY", "boot event must record activity", f"{rel_dir}/gate_events.jsonl")
            ui = self.read_text(directory / "uiautomator.txt")
            if "package=" not in ui:
                raise Issue(FAIL, "INVALID_UI_DUMP", "uiautomator.txt lacks package= attributes", f"{rel_dir}/uiautomator.txt")
            return {"detail": "installed and launched via consumer UI"}

        if rung == "legal_fixture":
            boots = self.require_event(events, "boot", f"{rel_dir}/gate_events.jsonl")
            if boots[0]["fields"].get("launch_origin") not in ("ui", "launcher"):
                raise Issue(FAIL, "LAUNCH_NOT_VIA_UI", "fixture must launch via consumer UI", f"{rel_dir}/gate_events.jsonl")
            states = self.require_event(events, "fixture_state", f"{rel_dir}/gate_events.jsonl")
            state = states[-1]["fields"]
            fixture_id = state.get("fixture_id")
            legal = self.spec["legal_fixtures"]
            if fixture_id in self.spec["excluded_fixtures"]:
                raise Issue(
                    FAIL,
                    "FIXTURE_NOT_MIT_CLEAN",
                    f"fixture {fixture_id!r} excluded: {self.spec['excluded_fixtures'][fixture_id]}",
                    f"{rel_dir}/gate_events.jsonl",
                )
            if fixture_id not in legal:
                raise Issue(
                    FAIL,
                    "FIXTURE_NOT_LEGAL",
                    f"fixture_id {fixture_id!r} not in pinned MIT-clean fixture set",
                    f"{rel_dir}/gate_events.jsonl",
                )
            digest = state.get("fixture_sha256")
            if not isinstance(digest, str) or digest not in legal[fixture_id]["sha256"]:
                raise Issue(
                    FAIL,
                    "FIXTURE_HASH_MISMATCH",
                    f"fixture_sha256 for {fixture_id} does not match pinned fc534dab hash",
                    f"{rel_dir}/gate_events.jsonl",
                )
            if state.get("result") != "PASS":
                raise Issue(FAIL, "FIXTURE_NOT_PASS", "fixture_state result must be PASS", f"{rel_dir}/gate_events.jsonl")
            if state.get("commercial_game") is not False or state.get("network") is not False:
                raise Issue(
                    FAIL,
                    "FIXTURE_POLICY_VIOLATION",
                    "legal fixture must record commercial_game=false and network=false",
                    f"{rel_dir}/gate_events.jsonl",
                )
            self.require_event(events, "input", f"{rel_dir}/gate_events.jsonl")
            self.require_event(events, "frame", f"{rel_dir}/gate_events.jsonl")
            exits = self.require_event(events, "exit", f"{rel_dir}/gate_events.jsonl")
            if exits[-1]["fields"].get("clean") is not True:
                raise Issue(FAIL, "UNCLEAN_EXIT", "fixture exit must be clean", f"{rel_dir}/gate_events.jsonl")
            tty = self.read_text(directory / "fixture_tty.log")
            if "PASS" not in tty:
                raise Issue(FAIL, "FIXTURE_TTY_NO_PASS", "fixture TTY log lacks PASS marker", f"{rel_dir}/fixture_tty.log")
            return {"detail": f"legal MIT fixture {fixture_id} PASS at pinned hash"}

        raise Issue(FAIL, "UNKNOWN_RUNG", f"unknown G1 rung {rung}", rel_dir)

    # ---------- G2 ----------
    def load_g2_clients(self, title: str, rung: str, rung_spec: dict) -> dict[str, dict]:
        base = self.evidence / "g2" / title / rung
        rel_base = f"g2/{title}/{rung}"
        if not base.is_dir():
            raise Issue(BLOCKED, "MISSING_RUNG_EVIDENCE", f"missing {rel_base}", rel_base)
        sides: dict[str, dict] = {}
        for side, dirname in (("A", "clientA"), ("B", "clientB")):
            directory = base / dirname
            rel_dir = f"{rel_base}/{dirname}"
            if not directory.is_dir():
                raise Issue(BLOCKED, "MISSING_CLIENT_EVIDENCE", f"missing {rel_dir}", rel_dir)
            for artifact in rung_spec["required_artifacts"]:
                self.require_artifact(directory, artifact)
            for artifact in rung_spec["required_artifacts"]:
                if artifact.endswith(".png"):
                    self.check_png(directory / artifact)
            events = self.load_events(directory / "gate_events.jsonl", side)
            logcat = self.read_text(directory / "logcat.txt")
            self.check_crash_tokens(logcat, f"{rel_dir}/logcat.txt")
            sides[side] = {"dir": directory, "rel": rel_dir, "events": events}
        if sides["A"]["events"][0]["session_id"] == sides["B"]["events"][0]["session_id"]:
            raise Issue(FAIL, "SHARED_SESSION_ID", "client A and B must have distinct session_id", rel_base)
        self.hardware_gate(["A", "B"], rel_base)
        return sides

    def validate_g2_rung(self, title: str, rung: str, rung_spec: dict) -> dict:
        sides = self.load_g2_clients(title, rung, rung_spec)
        ev_a = sides["A"]["events"]
        ev_b = sides["B"]["events"]
        rel_base = f"g2/{title}/{rung}"

        if rung == "menu":
            for side, events in (("A", ev_a), ("B", ev_b)):
                boots = self.require_event(events, "boot", f"{rel_base}/client{side}/gate_events.jsonl")
                if not any(self.is_mp_fields(b["fields"]) for b in boots):
                    raise Issue(
                        FAIL,
                        "MENU_NOT_MULTIPLAYER",
                        f"client {side} boot did not record the online multiplayer menu",
                        f"{rel_base}/client{side}/gate_events.jsonl",
                    )
            return {"detail": "both clients booted to online multiplayer menu"}

        if rung == "login":
            btype = str((self.manifest or {}).get("backend", {}).get("type", ""))
            for side, events in (("A", ev_a), ("B", ev_b)):
                nets = self.net_events(events)
                logins = [
                    e
                    for e in nets
                    if e["fields"].get("event") in ("login", "connect_login") or e["fields"].get("logged_in") is True
                ]
                if not logins:
                    raise Issue(
                        FAIL,
                        "LOGIN_EVIDENCE_MISSING",
                        f"client {side} has no net login event",
                        f"{rel_base}/client{side}/gate_events.jsonl",
                    )
                f = logins[-1]["fields"]
                if f.get("logged_in") is not True or f.get("connected") is not True:
                    raise Issue(
                        FAIL,
                        "LOGIN_NOT_CONNECTED",
                        f"client {side} login not connected/logged_in",
                        f"{rel_base}/client{side}/gate_events.jsonl",
                    )
                state = str(f.get("state", "")).upper()
                if state not in ("RPCN", "PSN", "CUSTOM"):
                    raise Issue(
                        FAIL,
                        "LOGIN_UNKNOWN_BACKEND",
                        f"client {side} login state unknown: {state!r}",
                        f"{rel_base}/client{side}/gate_events.jsonl",
                    )
                if btype == "RPCN":
                    if state != "RPCN":
                        raise Issue(
                            FAIL,
                            "RPCN_PSN_MISREPRESENTATION",
                            f"client {side} reports state {state} with RPCN backend; RPCN is not PSN",
                            f"{rel_base}/client{side}/gate_events.jsonl",
                        )
                    if f.get("psn_connected") is True or f.get("real_ps3_interop") is True:
                        raise Issue(
                            FAIL,
                            "RPCN_PSN_MISREPRESENTATION",
                            "RPCN login cannot claim PSN connectivity or real-PS3 interop",
                            f"{rel_base}/client{side}/gate_events.jsonl",
                        )
                elif btype == "PSN" and state != "PSN":
                    raise Issue(
                        FAIL,
                        "LOGIN_BACKEND_MISMATCH",
                        f"client {side} state {state} != backend PSN",
                        f"{rel_base}/client{side}/gate_events.jsonl",
                    )
                elif btype == "custom" and state not in ("CUSTOM", "RPCN", "PSN"):
                    raise Issue(FAIL, "LOGIN_BACKEND_MISMATCH", "custom backend state mismatch", f"{rel_base}/client{side}/gate_events.jsonl")
            return {"detail": f"both clients logged in on {btype or 'backend'}"}

        if rung in ("lobby", "two_peers"):
            roster_a = self.check_roster(sides["A"]["dir"] / "roster.json")
            roster_b = self.check_roster(sides["B"]["dir"] / "roster.json")
            if roster_a != roster_b:
                raise Issue(FAIL, "ROSTER_MISMATCH", "client A and B rosters differ", rel_base)
            creates = self.check_net_matches(ev_a, {"event": "lobby_create"}, rel_base)
            joins = self.check_net_matches(ev_b, {"event": "lobby_join"}, rel_base)
            if not creates:
                raise Issue(FAIL, "MISSING_LOBBY_CREATE", "client A has no lobby_create net event", f"{rel_base}/clientA/gate_events.jsonl")
            if not joins:
                raise Issue(FAIL, "MISSING_LOBBY_JOIN", "client B has no lobby_join net event", f"{rel_base}/clientB/gate_events.jsonl")
            for side, events in (("A", ev_a), ("B", ev_b)):
                nets = self.net_events(events)
                if not any(e["fields"].get("peer_count") == 2 for e in nets):
                    raise Issue(
                        FAIL,
                        "LOBBY_PEER_COUNT",
                        f"client {side} never reported peer_count=2",
                        f"{rel_base}/client{side}/gate_events.jsonl",
                    )
                updates = [e for e in nets if e["fields"].get("event") == "roster_update"]
                drop_idx = next((i for i, e in enumerate(updates) if e["fields"].get("peer_count") == 1), None)
                if drop_idx is None:
                    raise Issue(FAIL, "ROSTER_SYNC_FAILED", f"client {side} has no roster drop to 1 member", f"{rel_base}/client{side}/gate_events.jsonl")
                readd = next(
                    (e for e in updates[drop_idx + 1 :] if e["fields"].get("peer_count") == 2),
                    None,
                )
                if readd is None:
                    raise Issue(FAIL, "ROSTER_SYNC_FAILED", f"client {side} has no roster re-add to 2 members", f"{rel_base}/client{side}/gate_events.jsonl")
                delta_ns = readd["t_mono_ns"] - updates[drop_idx]["t_mono_ns"]
                if delta_ns > self.thresholds["roster_sync_s_max"] * 1e9:
                    raise Issue(FAIL, "ROSTER_SYNC_TIMEOUT", f"client {side} roster sync exceeded threshold", f"{rel_base}/client{side}/gate_events.jsonl")
            if rung == "two_peers":
                t_create = creates[0]["t_mono_ns"]
                t_join = joins[0]["t_mono_ns"]
                if abs(t_join - t_create) > self.thresholds["join_within_s_max"] * 1e9:
                    raise Issue(FAIL, "JOIN_TIMEOUT", "second peer did not join within 60 s of lobby create", rel_base)
                return {"detail": "two independent peers share a 2-member lobby; leave/rejoin synced"}
            return {"detail": "lobby created and joined with synced 2-member roster"}

        if rung == "matchmaking":
            match_events = {}
            for side, events in (("A", ev_a), ("B", ev_b)):
                found = self.check_net_matches(events, {"event": "match_start"}, rel_base)
                if not found:
                    login_only = any(
                        e["fields"].get("event") in ("login", "connect_login")
                        or e["fields"].get("logged_in") is True
                        for e in self.net_events(events)
                    )
                    if login_only:
                        raise Issue(
                            FAIL,
                            "LOGIN_ONLY_NOT_MATCH",
                            f"client {side} has only login evidence; login is not matchmaking or a joined match",
                            f"{rel_base}/client{side}/gate_events.jsonl",
                        )
                    raise Issue(FAIL, "MISSING_MATCH_START", f"client {side} has no match_start net event", f"{rel_base}/client{side}/gate_events.jsonl")
                match_events[side] = found[0]
            hash_a = match_events["A"]["fields"].get("match_id_hash")
            hash_b = match_events["B"]["fields"].get("match_id_hash")
            if not (isinstance(hash_a, str) and HEX16PLUS.match(hash_a)) or hash_a != hash_b:
                raise Issue(FAIL, "MATCH_ID_MISMATCH", "both clients must record the same hashed match_id_hash", rel_base)
            meta = {}
            for side in ("A", "B"):
                meta[side] = self.read_json(sides[side]["dir"] / "match_meta.json")
                self.require_mp(meta[side], "mode_class", f"{rel_base}/client{side}/match_meta.json")
                mh = meta[side].get("map_mode_hash")
                if not (isinstance(mh, str) and HEX16PLUS.match(mh)):
                    raise Issue(FAIL, "INVALID_MAP_MODE_HASH", f"client {side} match_meta missing hashed map_mode_hash", f"{rel_base}/client{side}/match_meta.json")
            if meta["A"].get("map_mode_hash") != meta["B"].get("map_mode_hash"):
                raise Issue(FAIL, "MATCH_META_MISMATCH", "client A and B map/mode hashes differ", rel_base)
            sa = meta["A"].get("match_start_mono_ns")
            sb = meta["B"].get("match_start_mono_ns")
            if isinstance(sa, bool) or isinstance(sb, bool) or not isinstance(sa, int) or not isinstance(sb, int):
                raise Issue(FAIL, "INVALID_MATCH_START", "match_start_mono_ns must be integers", rel_base)
            if abs(sa - sb) > self.thresholds["match_start_skew_s_max"] * 1e9:
                raise Issue(FAIL, "MATCH_START_SKEW", "match start timestamps differ by more than 2 s", rel_base)
            return {"detail": "both clients entered the same match within 2 s"}

        if rung == "synchronized_multiplayer":
            for side, events in (("A", ev_a), ("B", ev_b)):
                if not self.check_net_matches(events, {"event": "match_start"}, rel_base):
                    login_only = any(
                        e["fields"].get("logged_in") is True for e in self.net_events(events)
                    )
                    code = "LOGIN_ONLY_NOT_MATCH" if login_only else "MISSING_MATCH_START"
                    raise Issue(
                        FAIL,
                        code,
                        f"client {side} lacks match_start; login alone cannot satisfy synchronized multiplayer",
                        f"{rel_base}/client{side}/gate_events.jsonl",
                    )
                if not self.events_of(events, "input"):
                    raise Issue(FAIL, "MISSING_INPUT_EVENT", f"client {side} has no input events", f"{rel_base}/client{side}/gate_events.jsonl")
                if not self.events_of(events, "frame"):
                    raise Issue(FAIL, "MISSING_FRAME_EVENT", f"client {side} has no frame events", f"{rel_base}/client{side}/gate_events.jsonl")
            for side in ("A", "B"):
                rel = f"{rel_base}/client{side}/sync.json"
                sync = self.read_json(sides[side]["dir"] / "sync.json")
                self.require_mp(sync, "mode_class", rel)
                if sync.get("mutual_visibility") is not True:
                    raise Issue(FAIL, "NO_MUTUAL_VISIBILITY", "mutual player visibility not proven", rel)
                kill_obs = sync.get("kill_observed")
                if not isinstance(kill_obs, dict) or kill_obs.get("A") is not True or kill_obs.get("B") is not True:
                    raise Issue(FAIL, "KILLFEED_NOT_SYNCED", "killfeed/score kill not observed on both clients", rel)
                lat = sync.get("kill_to_feed_latency_ms")
                if not isinstance(lat, dict):
                    raise Issue(FAIL, "MISSING_KILLFEED_LATENCY", "kill_to_feed_latency_ms required", rel)
                for key in ("A", "B"):
                    val = lat.get(key)
                    if isinstance(val, bool) or not isinstance(val, (int, float)) or val < 0:
                        raise Issue(FAIL, "INVALID_KILLFEED_LATENCY", "killfeed latency must be non-negative number", rel)
                    if val > self.thresholds["kill_feed_sync_ms_max"]:
                        raise Issue(FAIL, "KILLFEED_SYNC_LATENCY", "killfeed sync exceeded 5000 ms", rel)
                score = sync.get("score")
                if (
                    not isinstance(score, dict)
                    or isinstance(score.get("A"), bool)
                    or isinstance(score.get("B"), bool)
                    or not isinstance(score.get("A"), int)
                    or not isinstance(score.get("B"), int)
                    or score.get("A") != score.get("B")
                    or score.get("A") < 1
                ):
                    raise Issue(FAIL, "SCORE_MISMATCH", "score must increment equally (>=1) on both clients", rel)
                if sync.get("input_affects_only_own_player") is not True:
                    raise Issue(FAIL, "INPUT_CROSS_AFFECT", "input must affect only the local player", rel)
                if sync.get("desync") is not False:
                    raise Issue(FAIL, "DESYNC_NOT_CLEARED", "desync must be explicitly false", rel)
            return {"detail": "synchronized multiplayer gameplay; killfeed/score agreed on both clients"}

        if rung == "sustained":
            return self.validate_sustained(sides, rel_base)

        if rung == "reconnect":
            for side, events in (("A", ev_a), ("B", ev_b)):
                rel_tl = f"{rel_base}/client{side}/timeline.jsonl"
                text = self.read_text(sides[side]["dir"] / "timeline.jsonl")
                entries = []
                prev = None
                for idx, line in enumerate(text.splitlines(), 1):
                    if not line.strip():
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception:
                        raise Issue(FAIL, "MALFORMED_JSONL", f"timeline line {idx} invalid JSON", rel_tl)
                    if not isinstance(obj, dict) or set(obj.keys()) != {"t_mono_ns", "event", "client_id"}:
                        raise Issue(FAIL, "INVALID_TIMELINE_SCHEMA", f"timeline line {idx} bad schema", rel_tl)
                    t = obj["t_mono_ns"]
                    if isinstance(t, bool) or not isinstance(t, int) or t < 0:
                        raise Issue(FAIL, "INVALID_TIMELINE_SCHEMA", f"timeline line {idx} bad t_mono_ns", rel_tl)
                    if normalize_client(str(obj["client_id"])) != side:
                        raise Issue(FAIL, "CLIENT_ID_MISMATCH", f"timeline client_id mismatch for client{side}", rel_tl)
                    if prev is not None and t < prev:
                        raise Issue(FAIL, "NON_MONOTONIC_EVENTS", "timeline t_mono_ns decreased", rel_tl)
                    prev = t
                    entries.append(obj)
                names = [e["event"] for e in entries]
                for needed in ("net_cut", "disconnect_detected", "net_restore", "rejoined"):
                    if needed not in names:
                        raise Issue(FAIL, "RECONNECT_EVENT_MISSING", f"client {side} timeline missing {needed}", rel_tl)
                by_name = {e["event"]: e["t_mono_ns"] for e in entries}
                if not (
                    by_name["net_cut"] <= by_name["disconnect_detected"] <= by_name["net_restore"] <= by_name["rejoined"]
                ):
                    raise Issue(FAIL, "RECONNECT_ORDER_INVALID", f"client {side} timeline out of order", rel_tl)
                if by_name["disconnect_detected"] - by_name["net_cut"] > self.thresholds["disconnect_detect_s_max"] * 1e9:
                    raise Issue(FAIL, "DISCONNECT_DETECT_TIMEOUT", f"client {side} disconnect detection > 15 s", rel_tl)
                if by_name["rejoined"] - by_name["net_restore"] > self.thresholds["reconnect_recover_s_max"] * 1e9:
                    raise Issue(FAIL, "RECONNECT_TIMEOUT", f"client {side} recovery > 60 s", rel_tl)
                nets = self.net_events(events)
                if not any(e["fields"].get("event") in ("disconnect", "disconnected") for e in nets):
                    raise Issue(FAIL, "MISSING_DISCONNECT_EVENT", f"client {side} has no disconnect net event", f"{rel_base}/client{side}/gate_events.jsonl")
                if not any(e["fields"].get("event") in ("reconnect", "reconnected", "lobby_rejoin", "match_rejoin") for e in nets):
                    raise Issue(FAIL, "MISSING_RECONNECT_EVENT", f"client {side} has no reconnect net event", f"{rel_base}/client{side}/gate_events.jsonl")
                if len(self.events_of(events, "session_start")) != 1:
                    raise Issue(FAIL, "APP_RESTARTED_DURING_RECONNECT", f"client {side} restarted session during reconnect", f"{rel_base}/client{side}/gate_events.jsonl")
            return {"detail": "both clients detected disconnect <=15 s and recovered <=60 s in the same session"}

        if rung == "save_pause_exit":
            for side, events in (("A", ev_a), ("B", ev_b)):
                d = sides[side]["dir"]
                rel_dir = f"{rel_base}/client{side}"
                saves = self.require_event(events, "save", f"{rel_dir}/gate_events.jsonl")
                sf = saves[-1]["fields"]
                if not isinstance(sf.get("slot"), str) or not sf.get("slot"):
                    raise Issue(FAIL, "INVALID_SAVE_EVENT", "save event needs slot", f"{rel_dir}/gate_events.jsonl")
                if not (isinstance(sf.get("sha256"), str) and HEX64.match(sf["sha256"])):
                    raise Issue(FAIL, "INVALID_SAVE_EVENT", "save event needs sha256", f"{rel_dir}/gate_events.jsonl")
                self.require_event(events, "pause", f"{rel_dir}/gate_events.jsonl")
                self.require_event(events, "resume", f"{rel_dir}/gate_events.jsonl")
                exits = self.require_event(events, "exit", f"{rel_dir}/gate_events.jsonl")
                ef = exits[-1]["fields"]
                if ef.get("clean") is not True:
                    raise Issue(FAIL, "UNCLEAN_EXIT", f"client {side} exit not clean", f"{rel_dir}/gate_events.jsonl")
                if isinstance(ef.get("reason"), str) and EXIT_CRASH_RE.search(ef["reason"]):
                    raise Issue(FAIL, "UNCLEAN_EXIT", f"client {side} exit reason indicates crash/ANR", f"{rel_dir}/gate_events.jsonl")
                sd = self.read_json(d / "savedata.json")
                if not isinstance(sd.get("slot"), str) or not sd.get("slot"):
                    raise Issue(FAIL, "INVALID_SAVEDATA", "savedata.json needs slot", f"{rel_dir}/savedata.json")
                files = sd.get("files")
                if not isinstance(files, list) or not files:
                    raise Issue(FAIL, "INVALID_SAVEDATA", "savedata.json needs non-empty files", f"{rel_dir}/savedata.json")
                for item in files:
                    if not isinstance(item, dict):
                        raise Issue(FAIL, "INVALID_SAVEDATA", "savedata file entry must be object", f"{rel_dir}/savedata.json")
                    pth = item.get("path")
                    if (
                        not isinstance(pth, str)
                        or not pth
                        or pth.startswith("/")
                        or ".." in Path(pth).parts
                    ):
                        raise Issue(FAIL, "INVALID_SAVEDATA", "savedata path must be relative and confined", f"{rel_dir}/savedata.json")
                    if not (isinstance(item.get("sha256"), str) and HEX64.match(item["sha256"])):
                        raise Issue(FAIL, "INVALID_SAVEDATA", "savedata file entry needs sha256", f"{rel_dir}/savedata.json")
                for flag in ("reloaded", "persisted", "pause_frozen", "resume_restored"):
                    if sd.get(flag) is not True:
                        raise Issue(FAIL, "SAVE_RESTORE_FAILED", f"savedata.{flag} must be true", f"{rel_dir}/savedata.json")
                if not (isinstance(sd.get("state_token_sha256"), str) and HEX64.match(sd["state_token_sha256"])):
                    raise Issue(FAIL, "INVALID_SAVEDATA", "state_token_sha256 must be 64 hex", f"{rel_dir}/savedata.json")
                exit_info = self.read_text(d / "exit-info.txt")
                if EXIT_CRASH_RE.search(exit_info):
                    raise Issue(FAIL, "EXIT_INFO_CRASH", "exit-info shows crash/ANR reason", f"{rel_dir}/exit-info.txt")
            return {"detail": "save/reload persisted, pause/resume frozen/restored, clean exit"}

        raise Issue(FAIL, "UNKNOWN_RUNG", f"unknown G2 rung {rung}", rel_base)

    def validate_sustained(self, sides: dict[str, dict], rel_base: str) -> dict:
        th = self.thresholds
        results = {}
        for side in ("A", "B"):
            d = sides[side]["dir"]
            rel_dir = f"{rel_base}/client{side}"
            events = sides[side]["events"]
            frames = self.events_of(events, "frame")
            if len(frames) < th["sample_frames_min"]:
                raise Issue(
                    FAIL,
                    "INSUFFICIENT_FRAME_SAMPLE",
                    f"client {side} has {len(frames)} frame events; need >= {th['sample_frames_min']}",
                    f"{rel_dir}/gate_events.jsonl",
                )
            present = []
            last_id = None
            for idx, ev in enumerate(frames):
                f = ev["fields"]
                fid = f.get("frame_id")
                if isinstance(fid, bool) or not isinstance(fid, int) or (last_id is not None and fid <= last_id):
                    raise Issue(FAIL, "INVALID_FRAME_EVENT", f"client {side} frame_id not increasing", f"{rel_dir}/gate_events.jsonl")
                last_id = fid
                sub = f.get("submit_mono_ns")
                pre = f.get("present_mono_ns")
                interval = f.get("interval_ms")
                if (
                    isinstance(sub, bool)
                    or isinstance(pre, bool)
                    or not isinstance(sub, int)
                    or not isinstance(pre, int)
                    or pre < 0
                    or sub < 0
                ):
                    raise Issue(FAIL, "INVALID_FRAME_EVENT", f"client {side} frame timestamps invalid", f"{rel_dir}/gate_events.jsonl")
                if isinstance(interval, bool) or not isinstance(interval, (int, float)) or interval <= 0:
                    raise Issue(FAIL, "INVALID_FRAME_EVENT", f"client {side} interval_ms invalid", f"{rel_dir}/gate_events.jsonl")
                if present and pre < present[-1]:
                    raise Issue(FAIL, "NON_MONOTONIC_FRAMES", f"client {side} present_mono_ns decreased", f"{rel_dir}/gate_events.jsonl")
                present.append(pre)
            span_s = (present[-1] - present[0]) / 1e9
            if span_s < th["sample_window_s_min"]:
                raise Issue(
                    FAIL,
                    "INSUFFICIENT_FRAME_WINDOW",
                    f"client {side} frame sample spans {span_s:.2f} s; need >= {th['sample_window_s_min']} s",
                    f"{rel_dir}/gate_events.jsonl",
                )
            intervals_ms = [(present[i] - present[i - 1]) / 1e6 for i in range(1, len(present))]
            sample_mean_fps = 1000.0 / (sum(intervals_ms) / len(intervals_ms))
            sample_p99 = percentile(intervals_ms, 99)
            sample_over = 100.0 * sum(1 for x in intervals_ms if x > 33.3) / len(intervals_ms)
            if sample_mean_fps < th["mean_fps_min"]:
                raise Issue(FAIL, "THRESHOLD_MISS", f"client {side} sample mean fps {sample_mean_fps:.2f} < {th['mean_fps_min']}", f"{rel_dir}/gate_events.jsonl")
            if sample_p99 > th["p99_frame_ms_max"]:
                raise Issue(FAIL, "THRESHOLD_MISS", f"client {side} sample p99 {sample_p99:.2f} ms > {th['p99_frame_ms_max']}", f"{rel_dir}/gate_events.jsonl")
            if sample_over > th["pct_over_33_3ms_max"]:
                raise Issue(FAIL, "THRESHOLD_MISS", f"client {side} sample >33.3ms frames {sample_over:.3f}% > {th['pct_over_33_3ms_max']}%", f"{rel_dir}/gate_events.jsonl")
            inputs = self.events_of(events, "input")
            if len(inputs) < th["sample_inputs_min"]:
                raise Issue(
                    FAIL,
                    "INSUFFICIENT_INPUT_SAMPLE",
                    f"client {side} has {len(inputs)} input events; need >= {th['sample_inputs_min']}",
                    f"{rel_dir}/gate_events.jsonl",
                )
            latencies = []
            j = 0
            for ev in inputs:
                t = ev["t_mono_ns"]
                while j < len(frames) and frames[j]["fields"]["present_mono_ns"] < t:
                    j += 1
                if j < len(frames):
                    latencies.append((frames[j]["fields"]["present_mono_ns"] - t) / 1e6)
            if len(latencies) < th["sample_inputs_min"]:
                raise Issue(FAIL, "INPUT_NOT_PAIRED", f"client {side} too few inputs paired with frames", f"{rel_dir}/gate_events.jsonl")
            p95 = percentile(latencies, 95)
            if p95 > th["input_to_photon_p95_ms_max"]:
                raise Issue(FAIL, "THRESHOLD_MISS", f"client {side} input-to-photon p95 {p95:.2f} ms > {th['input_to_photon_p95_ms_max']}", f"{rel_dir}/gate_events.jsonl")

            stats = self.read_json(d / "stats.json")
            rel_stats = f"{rel_dir}/stats.json"
            numeric_fields = ("duration_s", "mean_fps", "p99_frame_ms", "pct_over_33_3ms", "input_to_photon_p95_ms", "thermal_drift_pct")
            for field in numeric_fields:
                val = stats.get(field)
                if isinstance(val, bool) or not isinstance(val, (int, float)):
                    raise Issue(FAIL, "INVALID_STATS", f"stats.{field} must be numeric", rel_stats)
            if stats["duration_s"] < th["sustained_duration_s_min"]:
                raise Issue(FAIL, "THRESHOLD_MISS", f"client {side} sustained duration {stats['duration_s']} s < {th['sustained_duration_s_min']} s", rel_stats)
            if stats["mean_fps"] < th["mean_fps_min"]:
                raise Issue(FAIL, "THRESHOLD_MISS", f"client {side} mean fps {stats['mean_fps']} < {th['mean_fps_min']}", rel_stats)
            if stats["p99_frame_ms"] > th["p99_frame_ms_max"]:
                raise Issue(FAIL, "THRESHOLD_MISS", f"client {side} p99 {stats['p99_frame_ms']} ms > {th['p99_frame_ms_max']} ms", rel_stats)
            if stats["pct_over_33_3ms"] > th["pct_over_33_3ms_max"]:
                raise Issue(FAIL, "THRESHOLD_MISS", f"client {side} >33.3ms pct {stats['pct_over_33_3ms']} > {th['pct_over_33_3ms_max']}", rel_stats)
            if stats["input_to_photon_p95_ms"] > th["input_to_photon_p95_ms_max"]:
                raise Issue(FAIL, "THRESHOLD_MISS", f"client {side} input-to-photon p95 {stats['input_to_photon_p95_ms']} > {th['input_to_photon_p95_ms_max']}", rel_stats)
            if stats["thermal_drift_pct"] > th["thermal_drift_pct_max"]:
                raise Issue(FAIL, "THERMAL_DRIFT", f"client {side} thermal drift {stats['thermal_drift_pct']}% > {th['thermal_drift_pct_max']}%", rel_stats)
            fc = stats.get("frame_count")
            if isinstance(fc, bool) or not isinstance(fc, int) or fc < th["frame_count_min"]:
                raise Issue(FAIL, "INVALID_STATS", f"stats.frame_count must be >= {th['frame_count_min']} for 30 min", rel_stats)
            ws, we = stats.get("window_start_mono_ns"), stats.get("window_end_mono_ns")
            if (
                isinstance(ws, bool)
                or isinstance(we, bool)
                or not isinstance(ws, int)
                or not isinstance(we, int)
                or (we - ws) < th["sustained_duration_s_min"] * 1e9
            ):
                raise Issue(FAIL, "INVALID_STATS", "stats window must span >= 30 min", rel_stats)
            if present[0] < ws or present[-1] > we:
                raise Issue(FAIL, "SAMPLE_OUTSIDE_WINDOW", "frame samples must lie within the sustained stats window", rel_stats)
            thermal = self.read_text(d / "thermal.txt")
            if THERMAL_SEVERE_RE.search(thermal):
                raise Issue(FAIL, "THERMAL_SEVERE", "thermal dump reports severe/emergency/shutdown status", f"{rel_dir}/thermal.txt")
            results[side] = {
                "sample_mean_fps": round(sample_mean_fps, 3),
                "sample_p99_ms": round(sample_p99, 3),
                "sample_pct_over_33_3ms": round(sample_over, 4),
                "input_to_photon_p95_ms": round(p95, 3),
            }
        return {"detail": "sustained physical 30-min gate passed on both clients", "sample_stats": results}

    # ---------- top-level ----------
    def evaluate(self) -> dict:
        if not self.evidence.is_dir():
            self.add_finding(BLOCKED, "MISSING_EVIDENCE_DIR", "evidence directory does not exist")
            self.manifest = None
            for title in ("MW2", "BO1"):
                self.title_identity[title] = {"status": BLOCKED, "reasons": ["MISSING_EVIDENCE_DIR"]}
        else:
            mpath = self.evidence / "manifest.json"
            if not mpath.is_file():
                self.add_finding(BLOCKED, "MISSING_MANIFEST", "manifest.json is missing", "manifest.json")
            else:
                try:
                    self.manifest = json.loads(mpath.read_text(encoding="utf-8"))
                except Exception as exc:
                    self.add_finding(FAIL, "INVALID_MANIFEST", f"manifest.json invalid JSON: {exc}", "manifest.json")
                    self.manifest = None
            self.verify_hashes_manifest()
            if isinstance(self.manifest, dict):
                self.parse_identity()
            self.verify_apk()
            if self.evidence.is_dir():
                self.scan_redaction()
            for title in ("MW2", "BO1"):
                if isinstance(self.manifest, dict) and self.evidence.is_dir():
                    self.title_identity[title] = self.verify_title_run_identity(title)
                else:
                    self.title_identity[title] = {"status": BLOCKED, "reasons": ["MISSING_MANIFEST"]}

        # G1 rungs
        for rung_spec in self.spec["rungs"]["g1"]:
            self.rungs["G1"][rung_spec["id"]] = self.run_rung("G1", None, rung_spec)

        # G2 rungs per title
        for title in ("MW2", "BO1"):
            for rung_spec in self.spec["rungs"]["g2"]:
                self.rungs[title][rung_spec["id"]] = self.run_rung(title, title, rung_spec)

        all_statuses = [f["status"] for f in self.findings]
        for title in ("G1", "MW2", "BO1"):
            for res in self.rungs[title].values():
                all_statuses.append(res["status"])
        if any(s == FAIL for s in all_statuses):
            overall = FAIL
        elif all_statuses and all(s == PASS for s in all_statuses):
            overall = PASS
        else:
            overall = BLOCKED
        if not isinstance(self.manifest, dict):
            overall = FAIL if any(s == FAIL for s in all_statuses) else BLOCKED
        release_eligible = overall == PASS and self.apk_verified
        if overall == PASS and not self.apk_verified:
            overall = BLOCKED

        verdict = {
            "schema": self.spec["verdict_schema"],
            "gate_version": self.spec["gate_version"],
            "generated_by": "tools/gate/run_gate.py",
            "run_id": (self.manifest or {}).get("run_id") if isinstance(self.manifest, dict) else None,
            "overall_status": overall,
            "release_eligible": release_eligible,
            "identity": self.identity
            if isinstance(self.manifest, dict)
            else {"apk_sha256": None, "apk_sha256_verified": False},
            "title_identity": {t: self.title_identity.get(t, {"status": BLOCKED, "reasons": ["MISSING_TITLE"]}) for t in ("MW2", "BO1")},
            "rungs": {
                "G1": self.rungs["G1"],
                "MW2": self.rungs["MW2"],
                "BO1": self.rungs["BO1"],
            },
            "findings": sorted(
                self.findings,
                key=lambda f: (f["scope"], f["path"], f["code"], f["message"]),
            ),
        }
        return verdict

    def run_rung(self, group: str, title: str | None, rung_spec: dict) -> dict:
        rung = rung_spec["id"]
        rel = f"g1/{rung}" if group == "G1" else f"g2/{group}/{rung}"
        try:
            if isinstance(self.manifest, dict) is False:
                raise Issue(BLOCKED, "MISSING_MANIFEST", "manifest.json unavailable", rel)
            if group == "G1":
                detail = self.validate_g1_rung(rung, rung_spec)
            else:
                detail = self.validate_g2_rung(group, rung, rung_spec)
            return {"status": PASS, "reasons": [], "detail": detail, "evidence": rel}
        except Issue as issue:
            self.add_finding(issue.status, issue.code, issue.message, issue.path or rel, f"{group}.{rung}")
            return {
                "status": issue.status,
                "reasons": [issue.code],
                "detail": issue.message,
                "evidence": rel,
            }


def evaluate_bundle(evidence: Path, apk: Path | None = None) -> dict:
    spec = load_spec()
    ev = Evaluator(Path(evidence), Path(apk) if apk is not None else None, spec)
    return ev.evaluate()


def build_arg_parser() -> StrictArgumentParser:
    parser = StrictArgumentParser(description="Executable Godspeed quality gate for PS3APK")
    parser.add_argument("--evidence", required=True, type=Path, help="evidence/<run_id> bundle directory")
    parser.add_argument("--apk", type=Path, default=None, help="APK file to verify against manifest apk_sha256")
    parser.add_argument("--out", type=Path, default=None, help="write verdict JSON to this path")
    parser.add_argument("--json", action="store_true", help="emit verdict JSON on stdout")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    verdict = evaluate_bundle(args.evidence, args.apk)
    payload = json.dumps(verdict, indent=2, sort_keys=True) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(args.out, payload)
    if args.json:
        sys.stdout.write(payload)
    else:
        rungs = verdict["rungs"]
        total = 0
        passed = 0
        for group in ("G1", "MW2", "BO1"):
            for name, res in rungs[group].items():
                total += 1
                if res["status"] == PASS:
                    passed += 1
                print(f"{group}.{name}: {res['status']} {','.join(res['reasons'])}")
        print(f"overall_status={verdict['overall_status']} release_eligible={verdict['release_eligible']} rungs={passed}/{total}")
    return 0 if verdict["overall_status"] == PASS else 1


if __name__ == "__main__":
    sys.exit(main())
