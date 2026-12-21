#!/usr/bin/env python3
"""Release/remote guard for PS3APK.

Refuses any release or remote action while the executable Godspeed quality gate
is open. This script NEVER performs network access, uploads, pushes, or remote
mutations: it only reads local files and prints a deterministic JSON decision.

Exit codes: 0 allowed (local release readiness only, no upload),
            1 refused (open/missing gates or identity mismatch),
            3 refused (remote action permanently disabled).
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from ps3apk_cli import StrictArgumentParser  # noqa: E402

VERDICT_SCHEMA = "ps3apk.gate.verdict.v1"
HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")

MANDATORY_RUNGS = {
    "G1": ["installed_launch", "legal_fixture"],
    "MW2": [
        "menu",
        "login",
        "lobby",
        "two_peers",
        "matchmaking",
        "synchronized_multiplayer",
        "sustained",
        "reconnect",
        "save_pause_exit",
    ],
    "BO1": [
        "menu",
        "login",
        "lobby",
        "two_peers",
        "matchmaking",
        "synchronized_multiplayer",
        "sustained",
        "reconnect",
        "save_pause_exit",
    ],
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def evaluate(
    verdict_path: Path | None,
    action: str,
    apk: Path | None,
    source_commit: str | None,
) -> dict:
    refusals: list[str] = []
    verdict = None
    if verdict_path is None:
        refusals.append("NO_VERDICT: gates are open by default; all gates must PASS")
    elif not verdict_path.is_file():
        refusals.append("MISSING_VERDICT: gate verdict file not found")
    else:
        try:
            verdict = json.loads(verdict_path.read_text(encoding="utf-8"))
        except Exception:
            refusals.append("INVALID_VERDICT: verdict is not valid JSON")

    identity: dict = {}
    if isinstance(verdict, dict):
        if verdict.get("schema") != VERDICT_SCHEMA:
            refusals.append("INVALID_VERDICT_SCHEMA: expected " + VERDICT_SCHEMA)
        if verdict.get("overall_status") != "PASS":
            refusals.append(f"GATES_NOT_PASSED: overall_status={verdict.get('overall_status')!r}")
        if verdict.get("release_eligible") is not True:
            refusals.append("RELEASE_NOT_ELIGIBLE: verdict.release_eligible is not true")
        rungs = verdict.get("rungs")
        if not isinstance(rungs, dict):
            refusals.append("MISSING_RUNG_RESULTS: verdict.rungs missing")
        else:
            for group, names in MANDATORY_RUNGS.items():
                group_res = rungs.get(group)
                if not isinstance(group_res, dict):
                    refusals.append(f"MISSING_RUNG_GROUP: {group}")
                    continue
                for name in names:
                    res = group_res.get(name)
                    if not isinstance(res, dict):
                        refusals.append(f"MISSING_RUNG: {group}.{name}")
                        continue
                    status = res.get("status")
                    if status != "PASS":
                        reasons = ",".join(res.get("reasons", []) or [])
                        refusals.append(f"OPEN_RUNG: {group}.{name}={status} {reasons}".rstrip())
        for title in ("MW2", "BO1"):
            ti = (verdict.get("title_identity") or {}).get(title)
            if not isinstance(ti, dict) or ti.get("status") != "PASS":
                refusals.append(f"TITLE_IDENTITY_NOT_PASS: {title}")
        identity = verdict.get("identity") if isinstance(verdict.get("identity"), dict) else {}
        if identity.get("apk_sha256_verified") is not True:
            refusals.append("APK_NOT_VERIFIED: identity.apk_sha256_verified is not true")
        if not (isinstance(identity.get("apk_sha256"), str) and HEX64.match(identity["apk_sha256"])):
            refusals.append("INVALID_APK_SHA256: identity.apk_sha256 missing/invalid")
        if not (isinstance(identity.get("source_commit"), str) and HEX40.match(identity["source_commit"])):
            refusals.append("INVALID_SOURCE_COMMIT: identity.source_commit missing/invalid")
        fw = identity.get("firmware")
        if not isinstance(fw, dict) or not isinstance(fw.get("sha256"), str) or not HEX64.match(fw["sha256"]):
            refusals.append("MISSING_FIRMWARE_IDENTITY: firmware sha256 missing")
        titles = identity.get("titles") if isinstance(identity.get("titles"), dict) else {}
        for title in ("MW2", "BO1"):
            tobj = titles.get(title)
            if not isinstance(tobj, dict):
                refusals.append(f"MISSING_TITLE_IDENTITY: {title}")
                continue
            for field in ("update_sha256", "eboot_sha256"):
                val = tobj.get(field)
                if not (isinstance(val, str) and HEX64.match(val)):
                    refusals.append(f"MISSING_TITLE_HASH: {title}.{field}")
            if tobj.get("apk_sha256") != identity.get("apk_sha256"):
                refusals.append(f"STALE_TITLE_APK_SHA: {title}")
            if tobj.get("source_commit") != identity.get("source_commit"):
                refusals.append(f"TITLE_SOURCE_COMMIT_MISMATCH: {title}")

    # Verify the exact APK file when provided (required for any allow decision).
    apk_sha = None
    if apk is None:
        refusals.append("APK_FILE_NOT_PROVIDED: --apk is required to verify exact APK SHA-256")
    elif not apk.is_file():
        refusals.append("MISSING_APK_FILE")
    else:
        apk_sha = sha256_file(apk)
        if isinstance(identity, dict) and apk_sha != identity.get("apk_sha256"):
            refusals.append("STALE_APK_SHA: APK file sha256 differs from verdict identity")

    if source_commit is None:
        refusals.append("SOURCE_COMMIT_NOT_PROVIDED: --source-commit is required")
    elif isinstance(identity, dict) and source_commit != identity.get("source_commit"):
        refusals.append("SOURCE_COMMIT_MISMATCH: --source-commit differs from verdict identity")

    if action == "remote":
        refusals.append(
            "REMOTE_OPERATIONS_DISABLED: this guard never network-uploads, pushes, or mutates remotes"
        )

    allowed = action == "release" and not refusals
    return {
        "schema": "ps3apk.release_guard.v1",
        "action": action,
        "allowed": allowed,
        "network_access": False,
        "uploads_performed": 0,
        "apk_sha256": apk_sha,
        "source_commit": source_commit,
        "refusals": refusals,
        "note": "local readiness decision only; no network or remote operation is ever performed",
    }


def main(argv: list[str] | None = None) -> int:
    parser = StrictArgumentParser(description="PS3APK release/remote gate guard (never uploads)")
    parser.add_argument("--verdict", type=Path, default=None, help="verdict.json from tools/gate/run_gate.py")
    parser.add_argument("--action", choices=["release", "remote"], required=True)
    parser.add_argument("--apk", type=Path, default=None)
    parser.add_argument("--source-commit", default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    decision = evaluate(args.verdict, args.action, args.apk, args.source_commit)
    payload = json.dumps(decision, indent=2, sort_keys=True) + "\n"
    if args.json:
        sys.stdout.write(payload)
    else:
        if decision["allowed"]:
            print("ALLOWED: gates PASS; local release readiness only (no network upload performed)")
        else:
            for refusal in decision["refusals"]:
                print(f"REFUSED: {refusal}")
    if decision["allowed"]:
        return 0
    return 3 if args.action == "remote" and len(decision["refusals"]) == 1 else 1


if __name__ == "__main__":
    sys.exit(main())
