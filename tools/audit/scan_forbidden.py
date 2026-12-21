#!/usr/bin/env python3
"""Forbidden-content audit scanner for the PS3 Android emulator project.

Pure standard library. Scans a tree for:
  * proprietary_blob             proprietary firmware/game/license containers
  * signing_key                  private keys / keystores / AOSP test keys
  * fixed_psid                   hard-coded console PSID / console ID constants
  * remote_play_streaming        remote-play / streaming / companion integrations
  * discord_or_proprietary_sdk   third-party chat/analytics/cloud SDK integrations

The last two rules look for integrations, not for the words.  They skip Markdown,
whole-line comments, the dependency-inventory tools that must name what they check
for, code guarded by a feature switch that is OFF by default, and the few lines in
``REVIEWED_LINES``.  Every skipped match is counted in ``summary.not_integration``.
The blob, key and PSID rules have none of these exceptions.

Inherited upstream files may be exempted explicitly by relative path + sha256 in
``baseline_allowlist.json`` (beside this script).  Any hash change or new file
is reported.  Binary files are only checked by extension / filename / magic and
are never text-scanned.

Exit codes: 0 = clean, 1 = findings, 2 = usage error.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ps3apk_cli import StrictArgumentParser  # noqa: E402

SCHEMA_VERSION = 1

RULE_PROPRIETARY_BLOB = "proprietary_blob"
RULE_SIGNING_KEY = "signing_key"
RULE_FIXED_PSID = "fixed_psid"
RULE_REMOTE_PLAY_STREAMING = "remote_play_streaming"
RULE_DISCORD_OR_PROPRIETARY_SDK = "discord_or_proprietary_sdk"

RULE_ORDER = (
    RULE_PROPRIETARY_BLOB,
    RULE_SIGNING_KEY,
    RULE_FIXED_PSID,
    RULE_REMOTE_PLAY_STREAMING,
    RULE_DISCORD_OR_PROPRIETARY_SDK,
)

# Directories skipped everywhere (``build*`` is matched by prefix).
SKIP_DIR_NAMES = {".git", ".gradle", "__pycache__", "node_modules"}
SKIP_DIR_PREFIXES = ("build",)

# Inherited upstream source trees.  Project-scoped rules do not apply there and
# ``--scope project`` does not scan them at all.
UPSTREAM_PREFIXES = ("rpcs3/", "3rdparty/", "ios/", "darwin/")

# The scanner and its own fixtures necessarily contain rule strings / synthetic
# samples; skip text rules for these exact repository-relative paths.
SELF_EXEMPT_PATHS = {
    "tools/audit/scan_forbidden.py",
    "tools/audit/test_scan_forbidden.py",
    "tools/audit/baseline_allowlist.json",
}

PROPRIETARY_BLOB_EXTS = {
    ".pkg", ".pup", ".rap", ".edat", ".sdat", ".sbi", ".iso", ".dec",
}
SIGNING_KEY_EXTS = {".pk8", ".keystore", ".jks", ".p12", ".pfx", ".pem"}
SIGNING_KEY_FILENAMES = {"testkey.pk8", "testkey.x509.pem"}

PEM_PRIVATE_KEY_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")

# 32-hex PSID with the known 0000000100850001 prefix (or the bare prefix).
PSID_PREFIX_RE = re.compile(
    r"(?i)(?<![0-9a-f])(?:0x)?0000000100850001(?:[0-9a-f]{16})?(?![0-9a-f])"
)
# Assignment of a non-zero 16..32 hex constant to a PSID / console ID field.
PSID_ASSIGN_RE = re.compile(
    r"(?i)\b(?:console[ _-]?(?:psid|id)|psid)\b\s*[:=]\s*"
    r"(?:0x)?[\"']?([0-9a-f]{16,32})\b"
)

REMOTE_PLAY_STREAMING_RE = re.compile(
    r"remote[ _-]?play|scrcpy|moonlight|companion[ _-]?app|zerofg",
    re.IGNORECASE,
)
DISCORD_OR_PROPRIETARY_SDK_RE = re.compile(
    r"discord|firebase|crashlytics|play-services|com\.google\.android\.gms",
    re.IGNORECASE,
)

FEATURE_RULES = (
    (RULE_REMOTE_PLAY_STREAMING, REMOTE_PLAY_STREAMING_RE),
    (RULE_DISCORD_OR_PROPRIETARY_SDK, DISCORD_OR_PROPRIETARY_SDK_RE),
)

# These name the excluded features in order to detect, pin or attribute them.
FEATURE_INVENTORY_PATHS = {
    "android/tools/gen_open_source_licenses.py",
    "tools/deps/audit/audit-lead.json",
    "tools/deps/audit/audit.py",
    "tools/deps/audit/so_audit.sh",
    "tools/deps/manifests/deps.json",
    "tools/deps/manifests/verify-pins.sh",
    "tools/evolve/test_evolve.py",
}

# CMake switches of the excluded features, all declared OFF by default in SWITCH_FILES.
SWITCH_FILES = ("CMakeLists.txt", "android/CMakeLists.txt")
FEATURE_SWITCHES = ("ARMSX3_ENABLE_ZEROFG", "ARMSX3_ENABLE_REMOTE_PLAY", "USE_DISCORD_RPC")
# Preprocessor symbol the build defines while a switch is OFF.
OFF_SYMBOLS = {"ARMSX3_NO_REMOTE_PLAY": "ARMSX3_ENABLE_REMOTE_PLAY"}

_SWITCH = "(" + "|".join(FEATURE_SWITCHES) + ")"
OPTION_OFF_RE = re.compile(r"\boption\(\s*" + _SWITCH + r'\s+"[^"]*"\s+OFF\s*\)')
CMAKE_GUARD_RE = re.compile(r"^\s*if\s*\(\s*" + _SWITCH + r"(?:\s+AND\s[^()]*)?\)\s*$")
CPP_GUARD_RE = re.compile(r"^\s*#\s*ifndef\s+(" + "|".join(OFF_SYMBOLS) + r")\b")
# Text that turns a feature off, or tests its switch, is not a use of the feature.
SWITCH_OFF_TEXT_RE = re.compile(
    OPTION_OFF_RE.pattern
    + r"|-D" + _SWITCH + r"=OFF\b"
    + r"|\b(?:" + "|".join(OFF_SYMBOLS) + r")\b"
)

# Exact lines (whitespace-stripped) that match a feature rule without integrating
# the feature.  An edited or additional line is reported.
REVIEWED_LINES = {
    # The renderer calls this adapter unconditionally; with ARMSX3_ENABLE_ZEROFG OFF
    # every entry point in it is an empty stub and no ZeroFG code is fetched or linked.
    "android/CMakeLists.txt": {
        'set(_zerofg_adapter "${CMAKE_SOURCE_DIR}/rpcs3/Emu/RSX/VK/ZeroFG/VKZeroFG.cpp")',
        'target_sources(rpcs3_emu PRIVATE "${_zerofg_adapter}"',
        '"${CMAKE_SOURCE_DIR}/rpcs3/Emu/RSX/VK/ZeroFG/VKZeroFGLog.cpp")',
        'set_source_files_properties("${_zerofg_adapter}"',
    },
    # PS3 system dialog text (cellCrossController), shown when a game asks for it.
    "android/src/armsx3-core.cpp": {
        '"[%0], go to [Remote Play] on the PS Vita system and start "',
    },
}

C_LIKE_EXTS = {".c", ".cc", ".cpp", ".h", ".hpp", ".java", ".kt", ".kts", ".gradle"}
HASH_COMMENT_EXTS = {".cmake", ".ps1", ".py", ".sh", ".toml", ".yaml", ".yml"}
HASH_COMMENT_NAMES = {"cmakelists.txt", ".gitignore", ".gitmodules"}

HEAD_BYTES = 8192
MAGIC_WINDOW = 512
MAX_EVIDENCE = 96
HEX_RUN_RE = re.compile(r"(?i)(?:0x)?[0-9a-f]{16,}")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_upstream(rel_path: str) -> bool:
    return rel_path.startswith(UPSTREAM_PREFIXES)


def should_skip_dir(name: str) -> bool:
    return name in SKIP_DIR_NAMES or name.startswith(SKIP_DIR_PREFIXES)


def redact_hex(value: str) -> str:
    def repl(match: re.Match[str]) -> str:
        token = match.group(0)
        if len(token) <= 16:
            return "…"
        return token[:6] + "…" + token[-4:]

    return HEX_RUN_RE.sub(repl, value)


def truncate_evidence(value: str) -> str:
    collapsed = " ".join(value.strip().split())
    if len(collapsed) > MAX_EVIDENCE:
        return collapsed[: MAX_EVIDENCE - 3] + "..."
    return collapsed


def sanitize_evidence(line: str, rule: str) -> str:
    if rule == RULE_SIGNING_KEY:
        return "[redacted: private key block header]"
    if rule == RULE_FIXED_PSID:
        return truncate_evidence(redact_hex(line))
    return truncate_evidence(line)


def parse_allowlist(path: Path) -> dict:
    if not path.exists():
        return {"schema": SCHEMA_VERSION, "entries": [], "present": False}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read baseline allowlist {path}: {exc}") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("entries"), list):
        raise ValueError(f"baseline allowlist {path}: expected object with 'entries' list")
    entries = []
    for index, entry in enumerate(raw["entries"]):
        if not isinstance(entry, dict):
            raise ValueError(f"baseline allowlist {path}: entry #{index} is not an object")
        for key in ("rule", "path", "sha256"):
            if not isinstance(entry.get(key), str) or not entry[key]:
                raise ValueError(
                    f"baseline allowlist {path}: entry #{index} missing string field {key!r}"
                )
        rel = entry["path"].replace(os.sep, "/")
        while rel.startswith("./"):
            rel = rel[2:]
        if rel.startswith("/") or ".." in rel.split("/"):
            raise ValueError(
                f"baseline allowlist {path}: entry #{index} has invalid relative path"
            )
        digest = entry["sha256"].lower()
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError(
                f"baseline allowlist {path}: entry #{index} has invalid sha256"
            )
        entries.append(
            {
                "rule": entry["rule"],
                "path": rel,
                "sha256": digest,
                "reason": str(entry.get("reason", "")),
            }
        )
    return {"schema": int(raw.get("schema", SCHEMA_VERSION)), "entries": entries, "present": True}


def allowlist_status(allowlist: dict, root: Path) -> list[dict]:
    status = []
    for entry in allowlist["entries"]:
        target = root / entry["path"]
        exists = target.is_file()
        actual = sha256_file(target) if exists else None
        if not exists:
            state = "missing"
        elif actual == entry["sha256"]:
            state = "hash_ok"
        else:
            state = "hash_mismatch"
        status.append(
            {
                "rule": entry["rule"],
                "path": entry["path"],
                "sha256": entry["sha256"],
                "state": state,
                "reason": entry["reason"],
            }
        )
    return status


class Finding:
    __slots__ = ("rule", "path", "line", "evidence", "baseline_mismatch")

    def __init__(self, rule: str, path: str, line: int, evidence: str) -> None:
        self.rule = rule
        self.path = path
        self.line = line
        self.evidence = evidence
        self.baseline_mismatch = False

    def sort_key(self) -> tuple[str, int, str]:
        return (self.path, self.line, self.rule)

    def to_dict(self) -> dict:
        data = {
            "path": self.path,
            "line": self.line,
            "rule": self.rule,
            "evidence": self.evidence,
        }
        if self.baseline_mismatch:
            data["baseline_mismatch"] = True
        return data


def switches_off(root: Path) -> set[str]:
    """Feature switches whose CMake declaration defaults to OFF in this tree."""
    off: set[str] = set()
    for rel in SWITCH_FILES:
        try:
            text = (root / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
        off.update(match.group(1) for match in OPTION_OFF_RE.finditer(code))
    return off


def comment_lines(rel: str, lines: list[str]) -> set[int]:
    """1-based numbers of lines that hold nothing but a comment."""
    name = rel.rsplit("/", 1)[-1].lower()
    ext = os.path.splitext(name)[1]
    if name in HASH_COMMENT_NAMES or ext in HASH_COMMENT_EXTS:
        # `# text` is the shell idiom for a comment inside a continued command.
        inline = re.compile(r"`#[^`]*`\s*\\?$")
        return {
            number
            for number, line in enumerate(lines, 1)
            if line.lstrip().startswith("#") or inline.match(line.lstrip())
        }
    if ext not in C_LIKE_EXTS:
        return set()
    result = set()
    in_block = False
    for number, line in enumerate(lines, 1):
        stripped = line.strip()
        if not in_block and stripped.startswith("//"):
            result.add(number)
            continue
        if not in_block and not stripped.startswith("/*"):
            continue
        end = stripped.find("*/", 0 if in_block else 2)
        in_block = end < 0
        if in_block or end + 2 == len(stripped):
            result.add(number)
    return result


def guarded_lines(rel: str, lines: list[str], off: set[str]) -> set[int]:
    """1-based numbers of lines compiled only when a switched-off feature is on."""
    name = rel.rsplit("/", 1)[-1].lower()
    ext = os.path.splitext(name)[1]
    if name == "cmakelists.txt" or ext == ".cmake":
        guard, opens, other, closes = (
            CMAKE_GUARD_RE, r"\s*if\s*\(", r"\s*else(?:if)?\s*\(", r"\s*endif\s*\("
        )
    elif ext in C_LIKE_EXTS:
        guard, opens, other, closes = (
            CPP_GUARD_RE, r"\s*#\s*if", r"\s*#\s*el", r"\s*#\s*endif"
        )
    else:
        return set()
    result = set()
    stack: list[bool] = []  # one entry per open conditional: is this branch switched off?
    for number, line in enumerate(lines, 1):
        if re.match(opens, line):
            match = guard.match(line)
            switch = OFF_SYMBOLS.get(match.group(1), match.group(1)) if match else None
            stack.append(switch in off)
            if stack[-1]:
                result.add(number)
        elif stack and re.match(other, line):
            stack[-1] = False
        elif stack and re.match(closes, line):
            stack.pop()
        if any(stack):
            result.add(number)
    return result


def scan_features(
    rel: str, lines: list[str], off: set[str], skipped: dict[str, int]
) -> list[Finding]:
    """Findings of the two feature rules; matches that are no integration go to skipped."""
    hits = [
        (number, line, rule, pattern)
        for number, line in enumerate(lines, 1)
        for rule, pattern in FEATURE_RULES
        if pattern.search(line)
    ]
    if not hits:
        return []
    if rel.lower().endswith(".md"):
        skipped["documentation"] += len(hits)
        return []
    if rel in FEATURE_INVENTORY_PATHS:
        skipped["inventory"] += len(hits)
        return []
    comments = comment_lines(rel, lines)
    guarded = guarded_lines(rel, lines, off)
    reviewed = REVIEWED_LINES.get(rel, set())
    findings = []
    for number, line, rule, pattern in hits:
        if number in comments:
            skipped["comment"] += 1
        elif number in guarded or not pattern.search(SWITCH_OFF_TEXT_RE.sub("", line)):
            skipped["switched_off"] += 1
        elif line.strip() in reviewed:
            skipped["reviewed_line"] += 1
        else:
            findings.append(Finding(rule, rel, number, sanitize_evidence(line, rule)))
    return findings


def scan_tree(
    root: Path,
    scope: str,
    allowlist: dict,
) -> tuple[list[Finding], dict]:
    findings: list[Finding] = []
    files_scanned = 0
    files_binary = 0
    files_exempt_text = 0
    off = switches_off(root)
    not_integration = dict.fromkeys(
        ("documentation", "inventory", "comment", "switched_off", "reviewed_line"), 0
    )

    # Cache file hashes lazily: only files with findings (or allowlist paths)
    # need a digest.
    allow_by_path: dict[str, list[dict]] = {}
    for entry in allowlist["entries"]:
        allow_by_path.setdefault(entry["path"], []).append(entry)
    hash_cache: dict[str, str] = {}

    def file_sha(rel: str, full: Path) -> str:
        if rel not in hash_cache:
            hash_cache[rel] = sha256_file(full)
        return hash_cache[rel]

    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not should_skip_dir(d))
        for filename in sorted(filenames):
            if filename == ".git":
                continue
            full = Path(dirpath) / filename
            if full.is_symlink():
                continue
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if scope == "project" and is_upstream(rel):
                continue

            files_scanned += 1
            lower_name = filename.lower()
            ext = os.path.splitext(lower_name)[1]
            file_level_reasons: list[tuple[str, str]] = []

            if ext in PROPRIETARY_BLOB_EXTS:
                file_level_reasons.append(
                    (RULE_PROPRIETARY_BLOB, f"extension {ext} (proprietary container)")
                )
            if ext in SIGNING_KEY_EXTS or lower_name in SIGNING_KEY_FILENAMES:
                if lower_name in SIGNING_KEY_FILENAMES:
                    detail = f"key material filename {lower_name}"
                else:
                    detail = f"key material extension {ext}"
                file_level_reasons.append((RULE_SIGNING_KEY, detail))

            try:
                with full.open("rb") as handle:
                    head = handle.read(HEAD_BYTES)
                    is_binary = b"\x00" in head
                    if is_binary:
                        raw = head
                    else:
                        raw = head + handle.read()
            except OSError:
                continue

            if is_binary:
                files_binary += 1
                magic_reasons = []
                magic_head = head[:MAGIC_WINDOW]
                if magic_head.startswith(b"SCE\x00"):
                    magic_reasons.append("SCE\\x00 magic header")
                if b"PS3UPDAT.PUP" in magic_head:
                    magic_reasons.append("PS3UPDAT.PUP header marker")
                if magic_reasons and not any(r == RULE_PROPRIETARY_BLOB for r, _ in file_level_reasons):
                    file_level_reasons.append((RULE_PROPRIETARY_BLOB, "; ".join(magic_reasons)))
                elif magic_reasons:
                    # Merge with extension reason, keeping one file-level finding.
                    file_level_reasons = [
                        (r, e + "; " + "; ".join(magic_reasons) if r == RULE_PROPRIETARY_BLOB else e)
                        for r, e in file_level_reasons
                    ]
            else:
                text: str | None = raw.decode("utf-8", "replace")
                if rel in SELF_EXEMPT_PATHS:
                    files_exempt_text += 1
                    text = None

            # File-level findings (deduplicated per rule).
            seen_file_rules: set[str] = set()
            for rule, detail in file_level_reasons:
                if rule in seen_file_rules:
                    continue
                seen_file_rules.add(rule)
                findings.append(Finding(rule, rel, 0, truncate_evidence(detail)))

            if not is_binary and text is not None:
                upstream = is_upstream(rel)
                lines = text.splitlines()
                if upstream:
                    # Only signing_key (PEM header) applies inside upstream trees.
                    if "-----BEGIN " in text and "PRIVATE KEY-----" in text:
                        for lineno, line in enumerate(lines, 1):
                            if PEM_PRIVATE_KEY_RE.search(line):
                                findings.append(
                                    Finding(
                                        RULE_SIGNING_KEY,
                                        rel,
                                        lineno,
                                        sanitize_evidence(line, RULE_SIGNING_KEY),
                                    )
                                )
                else:
                    for lineno, line in enumerate(lines, 1):
                        if PEM_PRIVATE_KEY_RE.search(line):
                            findings.append(
                                Finding(
                                    RULE_SIGNING_KEY,
                                    rel,
                                    lineno,
                                    sanitize_evidence(line, RULE_SIGNING_KEY),
                                )
                            )
                        psid_hit = bool(PSID_PREFIX_RE.search(line))
                        if not psid_hit:
                            assign = PSID_ASSIGN_RE.search(line)
                            if assign and assign.group(1).strip("0"):
                                psid_hit = True
                        if psid_hit:
                            findings.append(
                                Finding(
                                    RULE_FIXED_PSID,
                                    rel,
                                    lineno,
                                    sanitize_evidence(line, RULE_FIXED_PSID),
                                )
                            )
                    findings.extend(scan_features(rel, lines, off, not_integration))

    # Apply allowlist: exact relative path + rule (+ wildcard) + sha256.
    kept: list[Finding] = []
    baseline_hash_mismatches = 0
    for finding in findings:
        entries = allow_by_path.get(finding.path, [])
        if entries:
            full = root / finding.path
            try:
                actual = file_sha(finding.path, full)
            except OSError:
                actual = ""
            matched = False
            had_same_rule = False
            for entry in entries:
                if entry["rule"] not in (finding.rule, "*"):
                    continue
                had_same_rule = True
                if actual and entry["sha256"] == actual:
                    matched = True
                    break
            if matched:
                continue
            if had_same_rule:
                finding.baseline_mismatch = True
                baseline_hash_mismatches += 1
        kept.append(finding)

    kept.sort(key=lambda item: item.sort_key())

    by_rule = {rule: 0 for rule in RULE_ORDER}
    for finding in kept:
        by_rule[finding.rule] = by_rule.get(finding.rule, 0) + 1

    stats = {
        "files_scanned": files_scanned,
        "files_binary": files_binary,
        "files_exempt_text": files_exempt_text,
        "baseline_hash_mismatches": baseline_hash_mismatches,
        "by_rule": by_rule,
        "not_integration": not_integration,
    }
    return kept, stats


def build_parser() -> StrictArgumentParser:
    parser = StrictArgumentParser(
        prog="scan_forbidden.py",
        description="Scan a tree for forbidden blobs, keys, PSID constants, "
        "streaming/companion features and proprietary SDK references.",
    )
    parser.add_argument("--root", default=".", help="tree to scan (default: .)")
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit deterministic JSON to stdout",
    )
    parser.add_argument(
        "--scope",
        choices=("all", "project"),
        default="all",
        help="all: whole tree with upstream exemptions for project rules; "
        "project: project-owned paths only (default: all)",
    )
    parser.add_argument(
        "--baseline",
        default=None,
        help="path to baseline_allowlist.json "
        "(default: beside this script)",
    )
    parser.add_argument(
        "--show-baseline",
        action="store_true",
        help="print baseline allowlist entries and their current hash state, then exit",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    root = Path(args.root)
    if not root.is_dir():
        print(f"scan_forbidden: root is not a directory: {args.root}", file=sys.stderr)
        return 2
    root = root.resolve()

    baseline_path = (
        Path(args.baseline).resolve()
        if args.baseline
        else (Path(__file__).resolve().with_name("baseline_allowlist.json"))
    )
    if args.baseline and not baseline_path.exists():
        print(
            f"scan_forbidden: baseline allowlist not found: {args.baseline}",
            file=sys.stderr,
        )
        return 2
    try:
        allowlist = parse_allowlist(baseline_path)
    except ValueError as exc:
        print(f"scan_forbidden: {exc}", file=sys.stderr)
        return 2

    if args.show_baseline:
        status = allowlist_status(allowlist, root)
        if args.json:
            print(
                json.dumps(
                    {
                        "schema": SCHEMA_VERSION,
                        "baseline": str(baseline_path),
                        "entries": status,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print(f"baseline: {baseline_path} (entries={len(status)})")
            for item in status:
                print(
                    f"{item['state']:<14} {item['rule']:<28} {item['path']}  sha256={item['sha256'][:12]}…"
                )
                if item["reason"]:
                    print(f"               reason: {item['reason']}")
        return 0

    findings, stats = scan_tree(root, args.scope, allowlist)
    clean = not findings
    summary = {
        "total": len(findings),
        "by_rule": stats["by_rule"],
        "files_scanned": stats["files_scanned"],
        "files_binary": stats["files_binary"],
        "baseline_hash_mismatches": stats["baseline_hash_mismatches"],
        "not_integration": stats["not_integration"],
    }
    result = {
        "schema": SCHEMA_VERSION,
        "root": str(root),
        "scope": args.scope,
        "baseline": str(baseline_path),
        "clean": clean,
        "summary": summary,
        "findings": [finding.to_dict() for finding in findings],
    }

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for finding in findings:
            print(
                f"{finding.path}:{finding.line}: {finding.rule}: {finding.evidence}"
            )
        rule_summary = ", ".join(
            f"{rule}={count}" for rule, count in stats["by_rule"].items()
        )
        print(
            f"scan_forbidden: root={root} scope={args.scope} "
            f"files={stats['files_scanned']} findings={len(findings)} ({rule_summary})",
            file=sys.stderr,
        )
    return 0 if clean else 1


if __name__ == "__main__":
    sys.exit(main())
