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

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

VERDICT_SCHEMA = "ps3apk.gate.verdict.v1"
PLAN_SCHEMA = "ps3apk.evolve.plan.v1"
EVALUATE_SCHEMA = "ps3apk.evolve.evaluate.v1"
NEXT_SCHEMA = "ps3apk.evolve.next.v1"
STATE_SCHEMA = "ps3apk.evolve.state.v1"
CONFIG_SCHEMA = "ps3apk.evolve.config.v1"
CLI_SCHEMA = "ps3apk.evolve.cli.v1"

SCRATCH_ROOT = Path("/fast/scratch")

READY = "READY"
BLOCKED = "BLOCKED"
EXHAUSTED = "EXHAUSTED"
KEEP = "keep"
REJECT = "reject"
DECISION_BLOCKED = "blocked"

# direction: "min" = lower is better, "max" = higher is better.
METRIC_DIRECTIONS = {
    "mean_fps": "max",
    "p99_frame_ms": "min",
    "pct_over_33_3ms": "min",
    "input_to_photon_p95_ms": "min",
    "thermal_drift_pct": "min",
    "duration_s": "max",
    "frame_count": "max",
}

# Axis registry: ids, evidence rungs and metric roles are pinned; callers may
# only reorder axes and bound attempts via the config.
AXIS_REGISTRY = {
    "frame_pacing": {
        "rungs": ["MW2.sustained", "BO1.sustained"],
        "target_metrics": ["mean_fps", "p99_frame_ms", "pct_over_33_3ms"],
        "protected_metrics": ["input_to_photon_p95_ms", "thermal_drift_pct", "duration_s"],
    },
    "input_latency": {
        "rungs": ["MW2.sustained", "BO1.sustained"],
        "target_metrics": ["input_to_photon_p95_ms"],
        "protected_metrics": ["mean_fps", "p99_frame_ms", "pct_over_33_3ms", "thermal_drift_pct", "duration_s"],
    },
    "thermal": {
        "rungs": ["MW2.sustained", "BO1.sustained"],
        "target_metrics": ["thermal_drift_pct"],
        "protected_metrics": ["mean_fps", "p99_frame_ms", "pct_over_33_3ms", "input_to_photon_p95_ms", "duration_s"],
    },
}

DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_CONFIG = {
    "schema": CONFIG_SCHEMA,
    "axes": [
        {"id": "frame_pacing", "max_attempts": 3},
        {"id": "input_latency", "max_attempts": 3},
        {"id": "thermal", "max_attempts": 2},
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
    try:
        with path.open("xb") as fh:
            fh.write(payload)
        return True
    except FileExistsError:
        if path.read_bytes() != payload:
            raise EvolveError(f"immutable artifact conflict at {path}: existing bytes differ")
        return False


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
    if verdict.get("overall_status") not in ("PASS", "FAIL"):
        plan["status"] = BLOCKED
        plan["reasons"] = ["EVIDENCE_BLOCKED"]
        return plan
    rungs = verdict_rungs(verdict)
    state_axes = state.get("axes", {})
    analyses = [analyze_axis(a["id"], a["max_attempts"], rungs, state_axes) for a in config["axes"]]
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


def evaluate_metrics(axis_id: str, baseline: dict, candidate: dict) -> dict:
    """Pure keep/reject decision; never mutates anything."""
    result: dict = {
        "decision": REJECT,
        "reasons": [],
        "axis": axis_id,
        "metrics": {},
        "target_improvements": [],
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
        if role == "protected" and worsened:
            result["protected_regressions"].append(metric)

    if result["protected_regressions"]:
        result["reasons"].append("PROTECTED_REGRESSION")
    if not result["target_improvements"]:
        result["reasons"].append("NO_TARGET_IMPROVEMENT")
    result["decision"] = KEEP if not result["reasons"] else REJECT
    return result


def build_evaluation(candidate_path: Path, state: dict, state_ref: dict | None,
                     baseline_override: Path | None) -> dict:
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
    outcome = evaluate_metrics(axis_id, baseline_metrics, candidate_metrics)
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
            new_state["baseline_metrics"] = candidate_doc["metrics"]
    elif evaluation is None and plan["status"] == READY:
        record(plan["axis"], None)
    return new_state


def _evidence_usable(plan: dict) -> bool:
    if "verdict_summary" not in plan:
        return False
    if plan["verdict_summary"].get("overall_status") not in ("PASS", "FAIL"):
        return False
    return not any(a["status"] == BLOCKED for a in plan.get("axes", []))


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
            evaluation = build_evaluation(candidate_path, state, state_ref, baseline_override)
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


# ---------------------------------------------------------------------- CLI


def stdout_payload(receipt_path: Path, payload: dict, state_after_path: Path | None = None) -> None:
    wrapper = {"schema": CLI_SCHEMA, "receipt_path": str(receipt_path), "payload": payload}
    if state_after_path is not None:
        wrapper["state_after_path"] = str(state_after_path)
    sys.stdout.write((json.dumps(wrapper, indent=2, sort_keys=True, allow_nan=False) + "\n"))


def exit_code_for(status: str) -> int:
    return 0 if status in (READY, KEEP, "KEEP") else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PS3APK local idempotent improvement kernel (stdlib only)")
    sub = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--scratch", type=Path, required=True,
                        help="caller-provided receipt/state directory; must be inside /fast/scratch")
    common.add_argument("--state", type=Path, default=None, help="improvement state JSON (missing = initial)")
    common.add_argument("--config", type=Path, default=None, help="axis config JSON (default: built-in axes)")

    p_plan = sub.add_parser("plan", parents=[common], help="choose the next axis; no state transition")
    p_plan.add_argument("--verdict", type=Path, required=True, help="gate verdict JSON (ps3apk.gate.verdict.v1)")

    p_eval = sub.add_parser("evaluate", parents=[common], help="keep/reject candidate metrics vs baseline")
    p_eval.add_argument("--candidate", type=Path, required=True, help="{'axis': id, 'metrics': {...}} JSON")
    p_eval.add_argument("--baseline", type=Path, default=None,
                        help="baseline metrics JSON (default: state.baseline_metrics)")

    p_next = sub.add_parser("next", parents=[common], help="plan + optional evaluation + state transition")
    p_next.add_argument("--verdict", type=Path, required=True)
    p_next.add_argument("--candidate", type=Path, default=None)
    p_next.add_argument("--baseline", type=Path, default=None)

    args = parser.parse_args(argv)
    try:
        scratch = check_scratch(args.scratch)
        state, state_ref = load_state(args.state)
        config, config_ref = load_config(args.config)

        if args.command == "plan":
            plan = build_plan(args.verdict, state, state_ref, config, config_ref)
            receipt_path, _ = emit_artifact(scratch, "plan", plan)
            stdout_payload(receipt_path, plan)
            return exit_code_for(plan["status"])

        if args.command == "evaluate":
            evaluation = build_evaluation(args.candidate, state, state_ref, args.baseline)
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
