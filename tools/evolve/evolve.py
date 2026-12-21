#!/usr/bin/env python3
"""Local, deterministic, idempotent improvement kernel for PS3APK orchestration.

Stdlib only. Consumes a real gate verdict (``ps3apk.gate.verdict.v1``) and an
explicit improvement state, then emits typed receipts:

- ``plan``     : choose the next improvement axis deterministically (bounded).
- ``evaluate`` : compare candidate metrics against the baseline; keep only when
                 every protected metric is no worse and >=1 target improves.
- ``next``     : plan + optional candidate evaluation + explicit state transition.

Hard guarantees:
- Missing evidence is BLOCKED, never silently PASS/keep.
- An unchanged failure signature for an axis is never retried.
- All metric comparisons require finite numbers; deltas are exact and finite.
- Receipts and successor states are content-addressed and immutable inside a
  caller-provided scratch directory confined to /fast/scratch. Identical inputs
  produce byte-identical outputs and perform no writes.
- No source/git edits, no network, no external commands, no wall clock.

Exit codes: 0 actionable/kept (READY or keep), 1 not actionable (BLOCKED,
EXHAUSTED, reject), 2 caller/environment error (bad scratch, bad state/config,
immutable receipt conflict).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ps3apk_cli import StrictArgumentParser  # noqa: E402

VERDICT_SCHEMA = "ps3apk.gate.verdict.v1"
PLAN_SCHEMA = "ps3apk.evolve.plan.v1"
EVALUATE_SCHEMA = "ps3apk.evolve.evaluate.v1"
NEXT_SCHEMA = "ps3apk.evolve.next.v1"
STATE_SCHEMA = "ps3apk.evolve.state.v1"
CONFIG_SCHEMA = "ps3apk.evolve.config.v1"
CLI_SCHEMA = "ps3apk.evolve.cli.v1"
UNBLOCK_SCHEMA = "ps3apk.evolve.unblock.v1"

SCRATCH_ROOT = Path("/fast/scratch")

READY = "READY"
BLOCKED = "BLOCKED"
EXHAUSTED = "EXHAUSTED"
KEEP = "keep"
REJECT = "reject"
DECISION_BLOCKED = "blocked"
NOTHING_TO_UNBLOCK = "NOTHING_TO_UNBLOCK"

DEFAULT_UNBLOCK_MAX_ATTEMPTS = 1

# Pinned blocker classification precedence for `unblock`. Every finding is
# classified; unknown codes fall through to UNCLASSIFIED and are never dropped.
BLOCKER_CLASS_PRIORITY = (
    "EVIDENCE_BUNDLE",
    "PHYSICAL_DEVICE",
    "EVIDENCE_REDACTION",
    "EVIDENCE_SCOPE",
    "METRIC_AXIS",
    "UNCLASSIFIED",
)
BLOCKER_CODE_CLASSES = (
    ("EVIDENCE_BUNDLE", (
        "MISSING_MANIFEST",
        "MISSING_HASHES_MANIFEST",
        "MISSING_ARTIFACT",
        "UNHASHED_ARTIFACT",
        "HASH_MISMATCH",
    )),
    ("PHYSICAL_DEVICE", ("PREFLIGHT_ONLY", "NON_ARM64_DEVICE")),
    ("EVIDENCE_REDACTION", ("UNREDACTED_ARTIFACT", "RAW_IDENTIFIER_KEY")),
    ("EVIDENCE_SCOPE", (
        "OUT_OF_SCOPE_MODE",
        "LOGIN_ONLY_NOT_MATCH",
        "RPCN_PSN_MISREPRESENTATION",
        "FALSE_INTEROP_CLAIM",
        "THERMAL_SEVERE",
    )),
)
BLOCKER_CLASS_BY_CODE = {code: cls for cls, codes in BLOCKER_CODE_CLASSES for code in codes}
METRIC_AXIS_BY_METRIC = {
    "mean_fps": "frame_pacing",
    "p99_frame_ms": "frame_pacing",
    "pct_over_33_3ms": "frame_pacing",
    "input_to_photon_p95_ms": "input_latency",
    "thermal_drift_pct": "thermal",
    "cold_start_ms": "cold_start",
}
METRIC_PATTERNS = {
    metric: re.compile(r"(?<![A-Za-z0-9_])" + re.escape(metric) + r"(?![A-Za-z0-9_])")
    for metric in METRIC_AXIS_BY_METRIC
}

# direction: "min" = lower is better, "max" = higher is better.
METRIC_DIRECTIONS = {
    "mean_fps": "max",
    "p99_frame_ms": "min",
    "pct_over_33_3ms": "min",
    "input_to_photon_p95_ms": "min",
    "thermal_drift_pct": "min",
    "duration_s": "max",
    "frame_count": "max",
    "apk_bytes": "min",
    "core_bytes": "min",
    "exported_symbols": "min",
    "third_party_components": "min",
    "dependency_audit_errors": "min",
    "cold_start_ms": "min",
    "armsx3_api_symbols": "max",
    "gate_rungs_passed": "max",
    "gate_release_eligible": "max",
}

# Axis registry: ids, evidence rungs and metric roles are pinned; callers may
# only reorder axes and bound attempts via the config.
AXIS_REGISTRY = {
    "frame_pacing": {
        "rungs": ["MW2.sustained", "BO1.sustained"],
        "target_metrics": ["mean_fps", "p99_frame_ms", "pct_over_33_3ms"],
        "protected_metrics": [
            "input_to_photon_p95_ms", "thermal_drift_pct", "duration_s",
            "apk_bytes", "core_bytes", "exported_symbols", "third_party_components",
            "dependency_audit_errors", "cold_start_ms", "armsx3_api_symbols",
            "gate_rungs_passed", "gate_release_eligible",
        ],
    },
    "input_latency": {
        "rungs": ["MW2.sustained", "BO1.sustained"],
        "target_metrics": ["input_to_photon_p95_ms"],
        "protected_metrics": [
            "mean_fps", "p99_frame_ms", "pct_over_33_3ms", "thermal_drift_pct", "duration_s",
            "apk_bytes", "core_bytes", "exported_symbols", "third_party_components",
            "dependency_audit_errors", "cold_start_ms", "armsx3_api_symbols",
            "gate_rungs_passed", "gate_release_eligible",
        ],
    },
    "thermal": {
        "rungs": ["MW2.sustained", "BO1.sustained"],
        "target_metrics": ["thermal_drift_pct"],
        "protected_metrics": [
            "mean_fps", "p99_frame_ms", "pct_over_33_3ms", "input_to_photon_p95_ms", "duration_s",
            "apk_bytes", "core_bytes", "exported_symbols", "third_party_components",
            "dependency_audit_errors", "cold_start_ms", "armsx3_api_symbols",
            "gate_rungs_passed", "gate_release_eligible",
        ],
    },
    "apk_size": {
        "rungs": [],
        "target_metrics": ["apk_bytes"],
        "protected_metrics": [
            "armsx3_api_symbols", "cold_start_ms", "core_bytes", "dependency_audit_errors",
            "duration_s", "exported_symbols", "gate_release_eligible", "gate_rungs_passed",
            "input_to_photon_p95_ms", "mean_fps", "p99_frame_ms", "pct_over_33_3ms",
            "thermal_drift_pct", "third_party_components",
        ],
    },
    "core_size": {
        "rungs": [],
        "target_metrics": ["core_bytes"],
        "protected_metrics": [
            "apk_bytes", "armsx3_api_symbols", "cold_start_ms", "dependency_audit_errors",
            "duration_s", "exported_symbols", "gate_release_eligible", "gate_rungs_passed",
            "input_to_photon_p95_ms", "mean_fps", "p99_frame_ms", "pct_over_33_3ms",
            "thermal_drift_pct", "third_party_components",
        ],
    },
    "symbol_surface": {
        "rungs": [],
        "target_metrics": ["exported_symbols"],
        "protected_metrics": [
            "apk_bytes", "armsx3_api_symbols", "cold_start_ms", "core_bytes",
            "dependency_audit_errors", "duration_s", "gate_release_eligible",
            "gate_rungs_passed", "input_to_photon_p95_ms", "mean_fps", "p99_frame_ms",
            "pct_over_33_3ms", "thermal_drift_pct", "third_party_components",
        ],
    },
    "dependency_surface": {
        "rungs": [],
        "target_metrics": ["third_party_components"],
        "protected_metrics": [
            "apk_bytes", "armsx3_api_symbols", "cold_start_ms", "core_bytes",
            "dependency_audit_errors", "duration_s", "exported_symbols",
            "gate_release_eligible", "gate_rungs_passed", "input_to_photon_p95_ms",
            "mean_fps", "p99_frame_ms", "pct_over_33_3ms", "thermal_drift_pct",
        ],
    },
    "dependency_audit": {
        "rungs": [],
        "target_metrics": ["dependency_audit_errors"],
        "protected_metrics": [
            "apk_bytes", "armsx3_api_symbols", "cold_start_ms", "core_bytes", "duration_s",
            "exported_symbols", "gate_release_eligible", "gate_rungs_passed",
            "input_to_photon_p95_ms", "mean_fps", "p99_frame_ms", "pct_over_33_3ms",
            "thermal_drift_pct", "third_party_components",
        ],
    },
    "cold_start": {
        "rungs": ["G1.installed_launch"],
        "target_metrics": ["cold_start_ms"],
        "protected_metrics": [
            "apk_bytes", "armsx3_api_symbols", "core_bytes", "dependency_audit_errors",
            "duration_s", "exported_symbols", "gate_release_eligible", "gate_rungs_passed",
            "input_to_photon_p95_ms", "mean_fps", "p99_frame_ms", "pct_over_33_3ms",
            "thermal_drift_pct", "third_party_components",
        ],
    },
}

GUARD_METRICS = ("armsx3_api_symbols", "gate_rungs_passed", "gate_release_eligible")
ARTIFACT_ONLY = "ARTIFACT_METRICS_ONLY"

DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_CONFIG = {
    "schema": CONFIG_SCHEMA,
    "axes": [
        {"id": "frame_pacing", "max_attempts": 3},
        {"id": "input_latency", "max_attempts": 3},
        {"id": "thermal", "max_attempts": 2},
        {"id": "apk_size", "max_attempts": 3},
        {"id": "core_size", "max_attempts": 3},
        {"id": "symbol_surface", "max_attempts": 3},
        {"id": "dependency_surface", "max_attempts": 2},
        {"id": "dependency_audit", "max_attempts": 2},
        {"id": "cold_start", "max_attempts": 3},
    ],
}


class EvolveError(Exception):
    """Caller/environment error; exit code 2."""


def canonical_bytes(obj) -> bytes:
    return (json.dumps(obj, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def file_ref(path: Path) -> dict:
    return {"path": str(path), "sha256": sha256_file(path)}


def load_json_file(path: Path, what: str) -> object:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise EvolveError(f"cannot read {what} {path}: {exc}") from exc
    try:
        # NaN/Infinity tokens parse to floats; finite validation happens later
        # so non-finite metrics get a typed NONFINITE_METRIC outcome.
        return json.loads(text)
    except ValueError as exc:
        raise EvolveError(f"{what} {path} is not valid JSON: {exc}") from exc


# ---------------------------------------------------------------- scratch IO


def check_scratch(scratch: Path) -> Path:
    root = SCRATCH_ROOT.resolve()
    resolved = scratch.resolve()
    if resolved != root and root not in resolved.parents:
        raise EvolveError(f"scratch {resolved} is outside {root}; receipts must stay under {root}")
    if resolved.exists() and not resolved.is_dir():
        raise EvolveError(f"scratch {resolved} exists and is not a directory")
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def write_immutable(path: Path, payload: bytes) -> bool:
    """Write once; return True if written, False if identical bytes existed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
        try:
            os.link(tmp_name, path)
        except FileExistsError:
            if path.read_bytes() != payload:
                raise EvolveError(f"immutable artifact conflict at {path}: existing bytes differ")
            return False
        return True
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass


def emit_artifact(scratch: Path, kind: str, payload: dict) -> tuple[Path, bool]:
    data = canonical_bytes(payload)
    name = f"{kind}-{sha256_bytes(data)[:16]}.json"
    subdir = "receipts" if kind != "state" else "state"
    path = scratch / subdir / name
    written = write_immutable(path, data)
    return path, written


# ------------------------------------------------------------------- inputs


def initial_state() -> dict:
    return {"schema": STATE_SCHEMA, "baseline_metrics": None, "axes": {}}


def load_state(path: Path | None) -> tuple[dict, dict | None]:
    """Return (state, state_before_ref). Missing path means the initial state."""
    if path is None:
        return initial_state(), None
    if not path.exists():
        return initial_state(), {"path": str(path), "sha256": None}
    state = load_json_file(path, "state")
    if not isinstance(state, dict) or state.get("schema") != STATE_SCHEMA:
        raise EvolveError(f"state {path} must be an object with schema={STATE_SCHEMA}")
    axes = state.get("axes")
    baseline = state.get("baseline_metrics")
    if not isinstance(axes, dict) or not (baseline is None or isinstance(baseline, dict)):
        raise EvolveError(f"state {path} has invalid axes/baseline_metrics")
    if any(not isinstance(v, dict) for v in axes.values()):
        raise EvolveError(f"state {path} axis entries must be objects")
    unblock_actions = state.get("unblock_actions", {})
    if not isinstance(unblock_actions, dict):
        raise EvolveError(f"state {path} unblock_actions must be an object")
    for action_id, entry in unblock_actions.items():
        if not isinstance(entry, dict):
            raise EvolveError(f"state {path} unblock action {action_id} must be an object")
        attempts = entry.get("attempts", 0)
        if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 0:
            raise EvolveError(f"state {path} unblock action {action_id} attempts must be a non-negative int")
        last_sig = entry.get("last_verdict_signature")
        if last_sig is not None and not isinstance(last_sig, str):
            raise EvolveError(
                f"state {path} unblock action {action_id} last_verdict_signature must be a string or null"
            )
    return state, file_ref(path)


def load_config(path: Path | None) -> tuple[dict, dict | None]:
    if path is None:
        return DEFAULT_CONFIG, None
    config = load_json_file(path, "config")
    if not isinstance(config, dict) or config.get("schema") != CONFIG_SCHEMA:
        raise EvolveError(f"config {path} must be an object with schema={CONFIG_SCHEMA}")
    axes = config.get("axes")
    if not isinstance(axes, list) or not axes:
        raise EvolveError(f"config {path} must declare a non-empty axes list")
    normalized = []
    for entry in axes:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            raise EvolveError(f"config {path} axis entries must be objects with an id")
        budget = entry.get("max_attempts", DEFAULT_MAX_ATTEMPTS)
        if isinstance(budget, bool) or not isinstance(budget, int) or budget < 1:
            raise EvolveError(f"config {path} axis {entry['id']}: max_attempts must be a positive int")
        normalized.append({"id": entry["id"], "max_attempts": budget})
    return {"schema": CONFIG_SCHEMA, "axes": normalized}, file_ref(path)


def axis_spec(axis_id: str) -> dict:
    spec = AXIS_REGISTRY.get(axis_id)
    if spec is None:
        raise KeyError(axis_id)
    for metric in spec["target_metrics"] + spec["protected_metrics"]:
        if metric not in METRIC_DIRECTIONS:
            raise EvolveError(f"axis registry metric {metric} missing direction")
    return spec

def _positive_int(value, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise EvolveError(f"{what} must be a positive int")
    return value


def load_unblock_config(path: Path | None) -> tuple[dict, dict | None]:
    """Load config for `unblock`; `axes` is optional, `unblock` bounds actions."""
    if path is None:
        return {"max_attempts": DEFAULT_UNBLOCK_MAX_ATTEMPTS, "classes": {}, "actions": {}}, None
    config = load_json_file(path, "config")
    if not isinstance(config, dict) or config.get("schema") != CONFIG_SCHEMA:
        raise EvolveError(f"config {path} must be an object with schema={CONFIG_SCHEMA}")
    if "axes" in config:
        axes = config["axes"]
        if not isinstance(axes, list):
            raise EvolveError(f"config {path} axes must be a list")
        for entry in axes:
            if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
                raise EvolveError(f"config {path} axis entries must be objects with an id")
            budget = entry.get("max_attempts", DEFAULT_MAX_ATTEMPTS)
            _positive_int(budget, f"config {path} axis {entry['id']}: max_attempts")
    unblock = config.get("unblock", {})
    if not isinstance(unblock, dict):
        raise EvolveError(f"config {path} unblock must be an object")
    default = unblock.get("max_attempts", config.get("max_attempts", DEFAULT_UNBLOCK_MAX_ATTEMPTS))
    default = _positive_int(default, f"config {path} unblock max_attempts")
    classes = unblock.get("classes", {})
    if not isinstance(classes, dict):
        raise EvolveError(f"config {path} unblock.classes must be an object")
    norm_classes = {}
    for cls, budget in classes.items():
        if not isinstance(cls, str):
            raise EvolveError(f"config {path} unblock.classes keys must be strings")
        norm_classes[cls] = _positive_int(budget, f"config {path} unblock.classes[{cls}]")
    actions = unblock.get("actions", {})
    if not isinstance(actions, dict):
        raise EvolveError(f"config {path} unblock.actions must be an object")
    norm_actions = {}
    for action_id, budget in actions.items():
        if not isinstance(action_id, str):
            raise EvolveError(f"config {path} unblock.actions keys must be strings")
        norm_actions[action_id] = _positive_int(budget, f"config {path} unblock.actions[{action_id}]")
    return {"max_attempts": default, "classes": norm_classes, "actions": norm_actions}, file_ref(path)


# --------------------------------------------------------------------- plan


def verdict_rungs(verdict: dict | None) -> dict[str, dict]:
    """Flatten verdict rungs to {'MW2.sustained': {'status','reasons'}, ...}."""
    out: dict[str, dict] = {}
    if not isinstance(verdict, dict):
        return out
    groups = verdict.get("rungs")
    if not isinstance(groups, dict):
        return out
    for group, results in groups.items():
        if not isinstance(results, dict):
            continue
        for rung, res in results.items():
            if isinstance(res, dict):
                reasons = res.get("reasons")
                out[f"{group}.{rung}"] = {
                    "status": res.get("status"),
                    "reasons": sorted(r for r in reasons if isinstance(r, str)) if isinstance(reasons, list) else [],
                }
    return out


def failure_signature(rung_results: dict[str, dict]) -> str:
    """Stable hash of the non-PASS rung statuses for one axis ('' when all PASS)."""
    rows = [
        f"{rung}:{res['status']}:{','.join(res['reasons'])}"
        for rung, res in sorted(rung_results.items())
        if res["status"] != "PASS"
    ]
    if not rows:
        return ""
    return sha256_bytes("\n".join(rows).encode("utf-8"))


def analyze_axis(axis_id: str, budget: int, rungs: dict[str, dict], state_axes: dict) -> dict:
    spec = axis_spec(axis_id)
    entry = state_axes.get(axis_id)
    entry = entry if isinstance(entry, dict) else {}
    attempts = entry.get("attempts", 0)
    if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 0:
        raise EvolveError(f"state axis {axis_id} attempts must be a non-negative int")
    last_sig = entry.get("last_failure_signature")
    analysis = {
        "id": axis_id,
        "attempts": attempts,
        "max_attempts": budget,
        "target_metrics": spec["target_metrics"],
        "protected_metrics": spec["protected_metrics"],
        "rungs": {},
    }
    missing = [r for r in spec["rungs"] if r not in rungs]
    if missing:
        analysis.update({"status": BLOCKED, "reasons": ["MISSING_RUNG_EVIDENCE"], "missing_rungs": missing,
                         "failure_signature": None})
        return analysis
    scoped = {r: rungs[r] for r in spec["rungs"]}
    blocked = sorted(r for r, res in scoped.items() if res["status"] == "BLOCKED")
    invalid = sorted(r for r, res in scoped.items() if res["status"] not in ("PASS", "FAIL", "BLOCKED"))
    analysis["rungs"] = scoped
    if blocked or invalid:
        analysis.update({"status": BLOCKED, "reasons": ["RUNG_EVIDENCE_BLOCKED"], "failure_signature": None,
                         "blocked_rungs": blocked, "invalid_rungs": invalid})
        return analysis
    sig = failure_signature(scoped)
    analysis["failure_signature"] = sig
    if attempts >= budget:
        analysis.update({"status": EXHAUSTED, "reasons": ["AXIS_BUDGET_EXHAUSTED"]})
    elif sig and isinstance(last_sig, str) and last_sig == sig:
        analysis.update({"status": EXHAUSTED, "reasons": ["UNCHANGED_FAILURE"],
                         "detail": "identical failure signature already attempted; never retried unchanged"})
    else:
        analysis.update({"status": READY, "reasons": [], "attempt": attempts + 1})
    return analysis


def build_plan(verdict_path: Path, state: dict, state_ref: dict | None, config: dict,
               config_ref: dict | None) -> dict:
    plan: dict = {
        "schema": PLAN_SCHEMA,
        "status": BLOCKED,
        "reasons": [],
        "axis": None,
        "attempt": None,
        "max_attempts": None,
        "target_metrics": [],
        "protected_metrics": [],
        "axes": [],
        "baseline_metrics_present": isinstance(state.get("baseline_metrics"), dict),
        "inputs": {
            "state": state_ref,
            "config": config_ref if config_ref is not None else {"path": None, "sha256": None, "default": True},
        },
        "rollback": {"state_path": state_ref["path"] if state_ref else None,
                     "state_sha256": state_ref["sha256"] if state_ref else None},
    }
    # Unknown axis ids in the config block the whole plan deterministically.
    unknown = [a["id"] for a in config["axes"] if a["id"] not in AXIS_REGISTRY]
    if unknown:
        plan["reasons"] = ["UNKNOWN_AXIS"]
        plan["unknown_axes"] = sorted(unknown)
        plan["inputs"]["verdict"] = {"path": str(verdict_path), "sha256": None}
        return plan

    verdict = None
    verdict_ref: dict = {"path": str(verdict_path), "sha256": None}
    if not verdict_path.is_file():
        plan["reasons"] = ["MISSING_VERDICT"]
        plan["inputs"]["verdict"] = verdict_ref
        return plan
    try:
        verdict = load_json_file(verdict_path, "verdict")
    except EvolveError:
        plan["reasons"] = ["INVALID_VERDICT"]
        plan["inputs"]["verdict"] = file_ref(verdict_path)
        return plan
    verdict_ref = file_ref(verdict_path)
    plan["inputs"]["verdict"] = verdict_ref
    if not isinstance(verdict, dict) or verdict.get("schema") != VERDICT_SCHEMA:
        plan["reasons"] = ["INVALID_VERDICT_SCHEMA"]
        return plan

    plan["verdict_summary"] = {
        "overall_status": verdict.get("overall_status"),
        "release_eligible": verdict.get("release_eligible"),
        "run_id": verdict.get("run_id"),
    }
    overall = verdict.get("overall_status")
    if overall not in ("PASS", "FAIL", BLOCKED):
        plan["status"] = BLOCKED
        plan["reasons"] = ["EVIDENCE_BLOCKED"]
        return plan
    rungs = verdict_rungs(verdict)
    state_axes = state.get("axes", {})
    analyses = [analyze_axis(a["id"], a["max_attempts"], rungs, state_axes) for a in config["axes"]]
    if overall == BLOCKED:
        # Gate evidence is incomplete. Only axes with no evidence rungs are
        # actionable, and only on their already-measured artifact metrics: the
        # axis is a size/dependency lever, never a release claim.
        plan["evidence_mode"] = ARTIFACT_ONLY
        plan["release_eligible"] = False
        for analysis in analyses:
            if axis_spec(analysis["id"])["rungs"]:
                analysis.update({"status": BLOCKED, "reasons": ["EVIDENCE_BLOCKED"], "attempt": None})
    plan["axes"] = analyses
    selected = next((a for a in analyses if a["status"] == READY), None)
    if selected is not None:
        plan.update({
            "status": READY,
            "axis": selected["id"],
            "attempt": selected["attempt"],
            "max_attempts": selected["max_attempts"],
            "target_metrics": selected["target_metrics"],
            "protected_metrics": selected["protected_metrics"],
        })
        return plan
    if overall == BLOCKED:
        # Leanness budget, not evidence, is what stops the loop here: report
        # the rung-free axes' own skip reasons instead of the evidence gap.
        leanness = [a for a in analyses if not axis_spec(a["id"])["rungs"]]
        plan["status"] = EXHAUSTED
        plan["reasons"] = sorted({r for a in leanness for r in a["reasons"]})
        if not leanness:
            plan["status"] = BLOCKED
            plan["reasons"] = ["EVIDENCE_BLOCKED"]
        return plan
    if any(a["status"] == BLOCKED for a in analyses):
        plan["status"] = BLOCKED
        plan["reasons"] = sorted({r for a in analyses if a["status"] == BLOCKED for r in a["reasons"]})
    else:
        plan["status"] = EXHAUSTED
        plan["reasons"] = sorted({r for a in analyses for r in a["reasons"]})
    return plan


# ----------------------------------------------------------------- evaluate


def _numeric(value) -> tuple[str, float | None]:
    """Classify a metric value: 'missing', 'nonnumeric', 'nonfinite' or 'ok'."""
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return ("missing" if value is None else "nonnumeric"), None
    if not math.isfinite(value):
        return "nonfinite", None
    return "ok", float(value)


def evaluate_metrics(axis_id: str, baseline: dict, candidate: dict,
                     measured_only: bool = False) -> dict:
    """Pure keep/reject decision; never mutates anything."""
    result: dict = {
        "decision": REJECT,
        "reasons": [],
        "axis": axis_id,
        "metrics": {},
        "target_improvements": [],
        "target_regressions": [],
        "protected_regressions": [],
        "nonfinite_metrics": [],
        "missing_metrics": [],
    }
    try:
        spec = axis_spec(axis_id)
    except KeyError:
        result.update({"decision": DECISION_BLOCKED, "reasons": ["UNKNOWN_AXIS"]})
        return result

    unknown = sorted(set(baseline) | set(candidate))
    unknown = [m for m in unknown if m not in METRIC_DIRECTIONS]
    if unknown:
        result.update({"decision": DECISION_BLOCKED, "reasons": ["UNKNOWN_METRIC"], "unknown_metrics": unknown})
        return result

    required = spec["target_metrics"] + spec["protected_metrics"]
    if measured_only:
        # Judge only metrics already measured on one side; guards stay required.
        required = [m for m in required if m in GUARD_METRICS or m in baseline or m in candidate]
        result["required_metrics"] = required
    values: dict[str, tuple[float, float]] = {}
    for metric in required:
        b_kind, b_val = _numeric(baseline.get(metric))
        c_kind, c_val = _numeric(candidate.get(metric))
        if c_kind == "nonfinite" or b_kind == "nonfinite":
            result["nonfinite_metrics"].append(metric)
        if c_kind in ("missing", "nonnumeric") or b_kind in ("missing", "nonnumeric"):
            result["missing_metrics"].append(metric)
        if b_kind == "ok" and c_kind == "ok":
            values[metric] = (b_val, c_val)

    if result["nonfinite_metrics"]:
        # A non-finite baseline also blocks comparison, but the candidate can
        # never be kept either way; reject is the safe terminal decision.
        result["reasons"].append("NONFINITE_METRIC")
    if result["missing_metrics"]:
        result["decision"] = DECISION_BLOCKED
        result["reasons"].append("MISSING_METRIC_EVIDENCE")
        return result
    if result["nonfinite_metrics"]:
        return result

    for metric in required:
        b_val, c_val = values[metric]
        if measured_only and metric in GUARD_METRICS and b_val != c_val:
            # No leanness change can move a gate guard; a moved guard means the
            # candidate was measured against different evidence, not a win.
            result.update({"decision": DECISION_BLOCKED, "reasons": ["GUARD_DRIFT"],
                           "guard_drift": sorted(m for m in GUARD_METRICS if m in values
                                                 and values[m][0] != values[m][1])})
            return result
        direction = METRIC_DIRECTIONS[metric]
        delta = c_val - b_val
        improved = delta > 0 if direction == "max" else delta < 0
        worsened = delta < 0 if direction == "max" else delta > 0
        role = "target" if metric in spec["target_metrics"] else "protected"
        result["metrics"][metric] = {
            "baseline": b_val,
            "candidate": c_val,
            "direction": direction,
            "role": role,
            "delta": round(delta, 9),
            "improved": improved,
            "worsened": worsened,
        }
        if role == "target" and improved:
            result["target_improvements"].append(metric)
        if role == "target" and worsened:
            result["target_regressions"].append(metric)
        if role == "protected" and worsened:
            result["protected_regressions"].append(metric)

    if result["protected_regressions"]:
        result["reasons"].append("PROTECTED_REGRESSION")
    if result["target_regressions"]:
        # A gain in one target must not mask a loss in another target of the same axis.
        result["reasons"].append("TARGET_REGRESSION")
    if not result["target_improvements"]:
        result["reasons"].append("NO_TARGET_IMPROVEMENT")
    result["decision"] = KEEP if not result["reasons"] else REJECT
    return result


def build_evaluation(candidate_path: Path, state: dict, state_ref: dict | None,
                     baseline_override: Path | None, measured_only: bool = False,
                     axis_default: str | None = None) -> dict:
    evaluation: dict = {
        "schema": EVALUATE_SCHEMA,
        "decision": DECISION_BLOCKED,
        "reasons": [],
        "axis": None,
        "inputs": {"candidate": {"path": str(candidate_path), "sha256": None}, "state": state_ref},
    }
    if not candidate_path.is_file():
        evaluation["reasons"] = ["MISSING_CANDIDATE"]
        return evaluation
    try:
        candidate_doc = load_json_file(candidate_path, "candidate")
    except EvolveError as exc:
        evaluation["reasons"] = ["INVALID_CANDIDATE"]
        evaluation["detail"] = str(exc)
        evaluation["inputs"]["candidate"] = file_ref(candidate_path)
        return evaluation
    evaluation["inputs"]["candidate"] = file_ref(candidate_path)
    if not isinstance(candidate_doc, dict) or not isinstance(candidate_doc.get("metrics"), dict):
        evaluation["reasons"] = ["INVALID_CANDIDATE"]
        evaluation["detail"] = "candidate must be an object with an 'axis' id and a 'metrics' object"
        return evaluation
    axis_id = candidate_doc.get("axis")
    evaluation["axis"] = axis_id if isinstance(axis_id, str) else None
    candidate_metrics = candidate_doc["metrics"]

    baseline_metrics = None
    if baseline_override is not None:
        if not baseline_override.is_file():
            evaluation["reasons"] = ["MISSING_BASELINE"]
            evaluation["inputs"]["baseline"] = {"path": str(baseline_override), "sha256": None}
            return evaluation
        try:
            baseline_doc = load_json_file(baseline_override, "baseline")
        except EvolveError as exc:
            evaluation["reasons"] = ["INVALID_BASELINE"]
            evaluation["detail"] = str(exc)
            evaluation["inputs"]["baseline"] = file_ref(baseline_override)
            return evaluation
        evaluation["inputs"]["baseline"] = file_ref(baseline_override)
        baseline_metrics = baseline_doc.get("metrics") if isinstance(baseline_doc, dict) else None
        if baseline_metrics is None and isinstance(baseline_doc, dict):
            baseline_metrics = baseline_doc
        if not isinstance(baseline_metrics, dict):
            evaluation["reasons"] = ["INVALID_BASELINE"]
            return evaluation
    else:
        baseline_metrics = state.get("baseline_metrics")
        evaluation["inputs"]["baseline"] = dict(state_ref) if state_ref else {"path": None, "sha256": None}
        if not isinstance(baseline_metrics, dict):
            evaluation["reasons"] = ["MISSING_BASELINE"]
            return evaluation

    if not isinstance(axis_id, str):
        evaluation["reasons"] = ["UNKNOWN_AXIS"]
        return evaluation
    if axis_id not in AXIS_REGISTRY:
        # Snapshot producers emit one payload per metric set, not per axis. Under
        # artifact-only evidence the metrics are judged on the planned axis.
        if axis_default in AXIS_REGISTRY:
            evaluation["axis_source"] = axis_id
            axis_id = axis_default
            evaluation["axis"] = axis_id
        else:
            evaluation["reasons"] = ["UNKNOWN_AXIS"]
            return evaluation
    outcome = evaluate_metrics(axis_id, baseline_metrics, candidate_metrics, measured_only)
    evaluation.update(outcome)
    evaluation["comparison"] = {
        "baseline_path": evaluation["inputs"]["baseline"].get("path"),
        "baseline_sha256": evaluation["inputs"]["baseline"].get("sha256"),
        "candidate_path": str(candidate_path),
        "candidate_sha256": evaluation["inputs"]["candidate"]["sha256"],
    }
    evaluation["rollback"] = {
        "action": "restore_baseline_metrics",
        "restore_metrics": baseline_metrics if outcome["decision"] == KEEP else None,
        "state_before_path": state_ref["path"] if state_ref else None,
        "comparison": evaluation["comparison"],
    }
    evaluation["kept_baseline_metrics"] = (
        candidate_metrics if outcome["decision"] == KEEP else baseline_metrics
    )
    return evaluation


# --------------------------------------------------------------------- next


def state_transition(state: dict, plan: dict, evaluation: dict | None) -> dict:
    """Pure state transition; at most one axis is advanced per next step."""
    new_state = {
        "schema": STATE_SCHEMA,
        "baseline_metrics": state.get("baseline_metrics"),
        "axes": {k: dict(v) for k, v in state.get("axes", {}).items()},
    }
    analyses = {a["id"]: a for a in plan.get("axes", [])}

    def record(axis_id: str, decision: str | None) -> None:
        analysis = analyses.get(axis_id)
        entry = new_state["axes"].setdefault(axis_id, {"attempts": 0, "last_failure_signature": None,
                                                       "last_decision": None})
        entry["attempts"] = int(entry.get("attempts", 0)) + 1
        if analysis is not None and analysis.get("failure_signature") is not None:
            entry["last_failure_signature"] = analysis["failure_signature"]
        entry["last_decision"] = decision
        entry["last_verdict_sha256"] = plan["inputs"]["verdict"].get("sha256")

    if evaluation is not None and evaluation["decision"] in (KEEP, REJECT):
        axis_id = evaluation["axis"]
        record(axis_id, evaluation["decision"])
        if evaluation["decision"] == KEEP:
            candidate_doc = load_json_file(Path(evaluation["inputs"]["candidate"]["path"]), "candidate")
            kept = dict(candidate_doc["metrics"])
            if plan.get("evidence_mode") == ARTIFACT_ONLY:
                # The gate guards describe the verdict, not the candidate. A
                # leanness win must never rewrite them, or a hand-typed "1"
                # would launder release eligibility into the baseline.
                verdict_summary = plan.get("verdict_summary", {})
                previous = state.get("baseline_metrics") or {}
                for metric in GUARD_METRICS:
                    if metric in previous:
                        kept[metric] = previous[metric]
                kept["gate_release_eligible"] = (
                    1 if verdict_summary.get("release_eligible") is True else 0
                )
                kept["gate_rungs_passed"] = evaluation.get("gate_rungs_passed", kept.get("gate_rungs_passed"))
            new_state["baseline_metrics"] = kept
    elif evaluation is None and plan["status"] == READY:
        record(plan["axis"], None)
    return new_state


def _evidence_usable(plan: dict) -> bool:
    if "verdict_summary" not in plan:
        return False
    if plan["verdict_summary"].get("overall_status") in ("PASS", "FAIL"):
        return not any(a["status"] == BLOCKED for a in plan.get("axes", []))
    return plan.get("status") == READY and plan.get("evidence_mode") == ARTIFACT_ONLY


def do_next(verdict_path: Path, state: dict, state_ref: dict | None, config: dict,
            config_ref: dict | None, candidate_path: Path | None,
            baseline_override: Path | None) -> tuple[dict, dict]:
    plan = build_plan(verdict_path, state, state_ref, config, config_ref)
    evaluation = None
    if candidate_path is not None:
        if not _evidence_usable(plan):
            # Gate evidence is missing/invalid (or config is unusable): the
            # candidate can never be evaluated or kept on absent evidence.
            evaluation = {
                "schema": EVALUATE_SCHEMA,
                "decision": DECISION_BLOCKED,
                "reasons": sorted({"BLOCKED_EVIDENCE", *plan["reasons"]}),
                "axis": None,
                "inputs": {
                    "candidate": file_ref(candidate_path) if candidate_path.is_file()
                    else {"path": str(candidate_path), "sha256": None},
                    "state": state_ref,
                },
            }
        else:
            mode = plan.get("evidence_mode")
            evaluation = build_evaluation(candidate_path, state, state_ref, baseline_override,
                                          measured_only=mode == ARTIFACT_ONLY,
                                          axis_default=plan.get("axis") if mode == ARTIFACT_ONLY else None)
            if mode == ARTIFACT_ONLY and evaluation.get("decision") != DECISION_BLOCKED:
                try:
                    rung_free = not axis_spec(evaluation.get("axis"))["rungs"]
                except (KeyError, TypeError):
                    rung_free = False
                if not rung_free:
                    evaluation.update({"decision": DECISION_BLOCKED,
                                       "reasons": ["RUNG_EVIDENCE_REQUIRED"]})
                elif evaluation.get("axis") != plan.get("axis"):
                    evaluation.update({"decision": DECISION_BLOCKED, "reasons": ["AXIS_MISMATCH"],
                                       "expected_axis": plan.get("axis")})
    state_after = state_transition(state, plan, evaluation)
    status = plan["status"]
    if evaluation is not None:
        status = {KEEP: "KEEP", REJECT: "REJECT", DECISION_BLOCKED: BLOCKED}[evaluation["decision"]]
    receipt = {
        "schema": NEXT_SCHEMA,
        "status": status,
        "plan": plan,
        "evaluation": evaluation,
        "state_before": state_ref,
        "rollback": {
            "state_before_path": state_ref["path"] if state_ref else None,
            "state_before_sha256": state_ref["sha256"] if state_ref else None,
            "comparison": evaluation.get("comparison") if evaluation else None,
        },
    }
    return receipt, state_after


# ------------------------------------------------------------------ unblock


def required_inputs_for(blocker_class: str, code: str, axis: str | None) -> list[str]:
    base = {
        "EVIDENCE_BUNDLE": ["evidence-bundle"],
        "PHYSICAL_DEVICE": ["physical-arm64-device"],
        "EVIDENCE_REDACTION": ["redacted-evidence"],
        "EVIDENCE_SCOPE": ["scoped-evidence"],
        "METRIC_AXIS": ["metric-evidence"],
        "UNCLASSIFIED": ["manual-triage"],
    }.get(blocker_class, ["manual-triage"])
    extras: list[str] = []
    if blocker_class == "EVIDENCE_SCOPE":
        if code in (
            "OUT_OF_SCOPE_MODE",
            "LOGIN_ONLY_NOT_MATCH",
            "RPCN_PSN_MISREPRESENTATION",
            "FALSE_INTEROP_CLAIM",
        ):
            extras.extend(["legal-firmware-4.93", "game-media"])
        elif code == "THERMAL_SEVERE":
            extras.append("thermal-evidence")
    elif blocker_class == "METRIC_AXIS" and axis:
        extras.append(f"{axis.replace('_', '-')}-metrics")
    return sorted(set(base + extras))


def verification_for(blocker_class: str, code: str, scope: str, axis: str | None) -> str:
    target = scope or "global"
    if blocker_class == "EVIDENCE_BUNDLE":
        return (
            f"Produce the missing or invalid evidence bundle item(s) for {target} ({code}), "
            f"re-run tools/gate/run_gate.py, and confirm verdict.findings no longer contains "
            f"{code} for scope {target}."
        )
    if blocker_class == "PHYSICAL_DEVICE":
        return (
            f"Re-run preflight and the affected gate rung on a physical arm64 Android device for "
            f"{target}, and confirm verdict.findings no longer contains {code} for scope {target}."
        )
    if blocker_class == "EVIDENCE_REDACTION":
        return (
            f"Re-run the gate on redacted artifacts for {target} and confirm verdict.findings no "
            f"longer contains {code} for scope {target}."
        )
    if blocker_class == "EVIDENCE_SCOPE":
        return (
            f"Re-run the gate with in-scope legal evidence covering {target} and confirm "
            f"verdict.findings no longer contains {code} for scope {target}."
        )
    if blocker_class == "METRIC_AXIS":
        return (
            f"Collect candidate metrics on a physical arm64 device and evaluate them on axis "
            f"{axis}; confirm the gate verdict no longer reports {code} for {target}."
        )
    return (
        f"Triage the unknown blocker {code} for {target}, fix its cause, re-run "
        f"tools/gate/run_gate.py, and confirm the finding disappears from verdict.findings."
    )


def _normalize_finding(finding) -> dict:
    if not isinstance(finding, dict):
        return {"code": "MALFORMED_FINDING", "message": "", "path": "", "scope": "", "status": ""}

    def text(key: str) -> str:
        value = finding.get(key)
        return value if isinstance(value, str) else ""

    return {
        "code": text("code") or "UNKNOWN_FINDING",
        "message": text("message"),
        "path": text("path"),
        "scope": text("scope"),
        "status": text("status"),
    }


def verdict_signature(verdict: dict) -> str:
    """Stable hash of the verdict's findings and rung failure reasons."""
    findings = verdict.get("findings")
    rows: list[list[str]] = []
    if isinstance(findings, list):
        for finding in findings:
            if isinstance(finding, dict):
                rows.append([
                    str(finding.get("code")),
                    str(finding.get("message")),
                    str(finding.get("path")),
                    str(finding.get("scope")),
                    str(finding.get("status")),
                ])
            else:
                rows.append(["MALFORMED_FINDING", str(finding)])
    rows.sort(key=lambda row: json.dumps(row, sort_keys=True))
    rungs = verdict_rungs(verdict)
    rung_rows = [[name, rungs[name]["status"], rungs[name]["reasons"]] for name in sorted(rungs)]
    material = {
        "schema": verdict.get("schema"),
        "overall_status": verdict.get("overall_status"),
        "findings": rows,
        "rungs": rung_rows,
    }
    return sha256_bytes(canonical_bytes(material))


def classify_blockers(verdict: dict) -> tuple[list[dict], int, int]:
    """Classify every finding plus metric-referencing rung reasons into actions."""
    findings = verdict.get("findings")
    if not isinstance(findings, list):
        findings = []
    groups: dict[tuple[str, str, str], dict] = {}
    for raw in findings:
        finding = _normalize_finding(raw)
        code = finding["code"]
        blocker_class = BLOCKER_CLASS_BY_CODE.get(code, "UNCLASSIFIED")
        scope = finding["scope"]
        key = (blocker_class, code, scope)
        group = groups.get(key)
        if group is None:
            group = {
                "class": blocker_class,
                "code": code,
                "scope": scope,
                "axis": None,
                "count": 0,
                "paths": set(),
                "rows": [],
            }
            groups[key] = group
        group["count"] += 1
        group["paths"].add(finding["path"])
        group["rows"].append([
            finding["code"],
            finding["message"],
            finding["path"],
            finding["scope"],
            finding["status"],
        ])

    rungs = verdict_rungs(verdict)
    for rung_name in sorted(rungs):
        result = rungs[rung_name]
        if result["status"] == "PASS":
            continue
        for reason in sorted(set(result["reasons"])):
            for metric in sorted(METRIC_AXIS_BY_METRIC):
                if not METRIC_PATTERNS[metric].search(reason):
                    continue
                axis = METRIC_AXIS_BY_METRIC[metric]
                key = ("METRIC_AXIS", metric, rung_name)
                group = groups.get(key)
                if group is None:
                    group = {
                        "class": "METRIC_AXIS",
                        "code": metric,
                        "scope": rung_name,
                        "axis": axis,
                        "count": 0,
                        "paths": set(),
                        "rows": [],
                    }
                    groups[key] = group
                group["count"] += 1
                group["rows"].append(["METRIC_AXIS", reason, rung_name, result["status"], axis])

    actions: list[dict] = []
    for (blocker_class, code, scope), group in groups.items():
        action_id = f"{blocker_class}:{code}:{scope}"
        rows = sorted(group["rows"], key=lambda row: json.dumps(row, sort_keys=True))
        actions.append({
            "action_id": action_id,
            "class": blocker_class,
            "code": code,
            "scope": scope,
            "axis": group["axis"],
            "blocker_codes": sorted({code}),
            "blocker_count": group["count"],
            "paths": sorted(group["paths"]),
            "required_inputs": required_inputs_for(blocker_class, code, group["axis"]),
            "verification": verification_for(blocker_class, code, scope, group["axis"]),
            "action_signature": sha256_bytes(canonical_bytes({"action_id": action_id, "rows": rows})),
        })
    actions.sort(key=lambda action: (BLOCKER_CLASS_PRIORITY.index(action["class"]), action["action_id"]))
    return actions, len(findings), len(findings)


def unblock_state_transition(state: dict, actions: list[dict], verdict_sig: str | None) -> dict:
    """Pure successor state; input state is never mutated or written."""
    new_state = {
        "schema": STATE_SCHEMA,
        "baseline_metrics": state.get("baseline_metrics"),
        "axes": {k: dict(v) for k, v in state.get("axes", {}).items()},
        "unblock_actions": {k: dict(v) for k, v in state.get("unblock_actions", {}).items()},
    }
    if verdict_sig is None:
        return new_state
    for action in actions:
        if not action["eligible"]:
            continue
        action_id = action["action_id"]
        entry = new_state["unblock_actions"].get(action_id, {})
        prior_attempts = entry.get("attempts", 0)
        last_sig = entry.get("last_verdict_signature")
        if last_sig is not None and last_sig != verdict_sig:
            prior_attempts = 0
        new_state["unblock_actions"][action_id] = {
            "attempts": prior_attempts + 1,
            "last_verdict_signature": verdict_sig,
        }
    return new_state


def build_unblock(verdict_path: Path, state: dict, state_ref: dict | None, config: dict,
                  config_ref: dict | None) -> tuple[dict, dict]:
    state_unblock = state.get("unblock_actions", {})
    payload: dict = {
        "schema": UNBLOCK_SCHEMA,
        "status": BLOCKED,
        "reasons": [],
        "verdict_summary": None,
        "verdict_signature": None,
        "findings_total": 0,
        "findings_classified": 0,
        "actions": [],
        "action_count": 0,
        "eligible_action_count": 0,
        "inputs": {
            "verdict": {"path": str(verdict_path), "sha256": None},
            "state": state_ref,
            "config": config_ref if config_ref is not None
            else {"path": None, "sha256": None, "default": True},
        },
        "rollback": {
            "state_before_path": state_ref["path"] if state_ref else None,
            "state_before_sha256": state_ref["sha256"] if state_ref else None,
        },
    }
    if not verdict_path.is_file():
        payload["reasons"] = ["MISSING_VERDICT"]
        return payload, unblock_state_transition(state, [], None)
    try:
        verdict = load_json_file(verdict_path, "verdict")
    except EvolveError as exc:
        payload["reasons"] = ["INVALID_VERDICT"]
        payload["detail"] = str(exc)
        payload["inputs"]["verdict"] = file_ref(verdict_path)
        return payload, unblock_state_transition(state, [], None)
    payload["inputs"]["verdict"] = file_ref(verdict_path)
    if not isinstance(verdict, dict) or verdict.get("schema") != VERDICT_SCHEMA:
        payload["reasons"] = ["INVALID_VERDICT_SCHEMA"]
        return payload, unblock_state_transition(state, [], None)
    overall = verdict.get("overall_status")
    payload["verdict_summary"] = {
        "overall_status": overall,
        "release_eligible": verdict.get("release_eligible"),
        "run_id": verdict.get("run_id"),
    }
    if overall == "PASS":
        payload["status"] = NOTHING_TO_UNBLOCK
        findings = verdict.get("findings")
        payload["findings_total"] = len(findings) if isinstance(findings, list) else 0
        return payload, unblock_state_transition(state, [], None)
    if overall not in ("FAIL", "BLOCKED"):
        payload["reasons"] = ["UNUSABLE_VERDICT"]
        payload["detail"] = f"unsupported overall_status {overall!r}"
        return payload, unblock_state_transition(state, [], None)
    findings = verdict.get("findings", [])
    if not isinstance(findings, list):
        payload["reasons"] = ["INVALID_FINDINGS"]
        return payload, unblock_state_transition(state, [], None)

    sig = verdict_signature(verdict)
    payload["verdict_signature"] = sig
    actions, total, classified = classify_blockers(verdict)
    payload["findings_total"] = total
    payload["findings_classified"] = classified
    if not actions:
        payload["reasons"] = ["NO_ACTIONABLE_FINDINGS"]
        return payload, unblock_state_transition(state, [], sig)

    for action in actions:
        action_id = action["action_id"]
        entry = state_unblock.get(action_id, {})
        prior_attempts = entry.get("attempts", 0)
        last_sig = entry.get("last_verdict_signature")
        effective_attempts = 0 if (last_sig is not None and last_sig != sig) else prior_attempts
        max_attempts = config["actions"].get(
            action_id,
            config["classes"].get(action["class"], config["max_attempts"]),
        )
        action["attempts"] = effective_attempts
        action["max_attempts"] = max_attempts
        action["attempt"] = None
        action["reasons"] = []
        if effective_attempts >= max_attempts:
            action["eligible"] = False
            action["status"] = EXHAUSTED
            action["reasons"] = ["AXIS_BUDGET_EXHAUSTED"]
        elif last_sig is not None and last_sig == sig:
            action["eligible"] = False
            action["status"] = EXHAUSTED
            action["reasons"] = ["UNCHANGED_FAILURE"]
        else:
            action["eligible"] = True
            action["status"] = READY
            action["attempt"] = effective_attempts + 1
    actions.sort(key=lambda action: (BLOCKER_CLASS_PRIORITY.index(action["class"]), action["action_id"]))
    payload["actions"] = actions
    payload["action_count"] = len(actions)
    eligible_count = sum(1 for action in actions if action["eligible"])
    payload["eligible_action_count"] = eligible_count
    if eligible_count:
        payload["status"] = READY
        payload["reasons"] = []
    else:
        payload["status"] = EXHAUSTED
        payload["reasons"] = sorted({reason for action in actions for reason in action["reasons"]})
    return payload, unblock_state_transition(state, actions, sig)


def exit_code_for_unblock(status: str) -> int:
    return 0 if status in (READY, NOTHING_TO_UNBLOCK) else 1


# ---------------------------------------------------------------------- CLI


def stdout_payload(receipt_path: Path, payload: dict, state_after_path: Path | None = None) -> None:
    wrapper = {"schema": CLI_SCHEMA, "receipt_path": str(receipt_path), "payload": payload}
    if state_after_path is not None:
        wrapper["state_after_path"] = str(state_after_path)
    sys.stdout.write((json.dumps(wrapper, indent=2, sort_keys=True, allow_nan=False) + "\n"))


def exit_code_for(status: str) -> int:
    return 0 if status in (READY, KEEP, "KEEP") else 1


def main(argv: list[str] | None = None) -> int:
    parser = StrictArgumentParser(description="PS3APK local idempotent improvement kernel (stdlib only)")
    sub = parser.add_subparsers(dest="command", required=True)

    common = StrictArgumentParser(add_help=False)
    common.add_argument("--scratch", type=Path, required=True,
                        help="caller-provided receipt/state directory; must be inside /fast/scratch")
    common.add_argument("--state", type=Path, default=None, help="improvement state JSON (missing = initial)")
    common.add_argument("--config", type=Path, default=None,
                        help="config JSON (axes for plan/evaluate/next; unblock bounds for unblock)")

    p_plan = sub.add_parser("plan", parents=[common], help="choose the next axis; no state transition")
    p_plan.add_argument("--verdict", type=Path, required=True, help="gate verdict JSON (ps3apk.gate.verdict.v1)")

    p_eval = sub.add_parser("evaluate", parents=[common], help="keep/reject candidate metrics vs baseline")
    p_eval.add_argument("--candidate", type=Path, required=True, help="{'axis': id, 'metrics': {...}} JSON")
    p_eval.add_argument("--baseline", type=Path, default=None,
                        help="baseline metrics JSON (default: state.baseline_metrics)")
    p_eval.add_argument("--artifact-only", action="store_true",
                        help="judge only metrics measured on both sides; guards stay required")

    p_next = sub.add_parser("next", parents=[common], help="plan + optional evaluation + state transition")
    p_next.add_argument("--verdict", type=Path, required=True)
    p_next.add_argument("--candidate", type=Path, default=None)
    p_next.add_argument("--baseline", type=Path, default=None)

    p_unblock = sub.add_parser("unblock", parents=[common],
                               help="classify blocked verdict findings into bounded next actions")
    p_unblock.add_argument("--verdict", type=Path, required=True,
                           help="gate verdict JSON (ps3apk.gate.verdict.v1)")

    args = parser.parse_args(argv)
    try:
        scratch = check_scratch(args.scratch)
        state, state_ref = load_state(args.state)

        if args.command == "unblock":
            uconfig, uconfig_ref = load_unblock_config(args.config)
            payload, state_after = build_unblock(args.verdict, state, state_ref, uconfig, uconfig_ref)
            state_path, _ = emit_artifact(scratch, "state", state_after)
            payload["state_after"] = {"path": str(state_path), "sha256": sha256_file(state_path)}
            receipt_path, _ = emit_artifact(scratch, "unblock", payload)
            stdout_payload(receipt_path, payload, state_after_path=state_path)
            return exit_code_for_unblock(payload["status"])

        config, config_ref = load_config(args.config)

        if args.command == "plan":
            plan = build_plan(args.verdict, state, state_ref, config, config_ref)
            receipt_path, _ = emit_artifact(scratch, "plan", plan)
            stdout_payload(receipt_path, plan)
            return exit_code_for(plan["status"])

        if args.command == "evaluate":
            evaluation = build_evaluation(args.candidate, state, state_ref, args.baseline,
                                          measured_only=args.artifact_only)
            receipt_path, _ = emit_artifact(scratch, "evaluate", evaluation)
            stdout_payload(receipt_path, evaluation)
            return exit_code_for(evaluation["decision"])

        receipt, state_after = do_next(args.verdict, state, state_ref, config, config_ref,
                                       args.candidate, args.baseline)
        state_path, _ = emit_artifact(scratch, "state", state_after)
        receipt["state_after"] = {"path": str(state_path), "sha256": sha256_file(state_path)}
        next_path, _ = emit_artifact(scratch, "next", receipt)
        stdout_payload(next_path, receipt, state_after_path=state_path)
        return exit_code_for(receipt["status"])
    except EvolveError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
