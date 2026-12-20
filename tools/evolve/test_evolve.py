#!/usr/bin/env python3
"""Stdlib unittest coverage for tools/evolve/evolve.py (plan/evaluate/next/unblock)."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVOLVE = HERE / "evolve.py"
SCRATCH_ROOT = Path("/fast/scratch")

VERDICT_SCHEMA = "ps3apk.gate.verdict.v1"
STATE_SCHEMA = "ps3apk.evolve.state.v1"
CONFIG_SCHEMA = "ps3apk.evolve.config.v1"
CLI_SCHEMA = "ps3apk.evolve.cli.v1"
UNBLOCK_SCHEMA = "ps3apk.evolve.unblock.v1"


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def real_shape_verdict() -> dict:
    """Mirror the 22-finding BLOCKED verdict shape from tools/gate/run_gate.py."""
    findings = [
        {
            "code": "MISSING_HASHES_MANIFEST",
            "message": "hashes.sha256 is missing or empty",
            "path": "hashes.sha256",
            "scope": "",
            "status": "BLOCKED",
        },
        {
            "code": "MISSING_MANIFEST",
            "message": "manifest.json is missing",
            "path": "manifest.json",
            "scope": "",
            "status": "BLOCKED",
        },
    ]
    rungs = {}
    groups = {
        "G1": ["installed_launch", "legal_fixture"],
        "MW2": [
            "lobby",
            "login",
            "matchmaking",
            "menu",
            "reconnect",
            "save_pause_exit",
            "sustained",
            "synchronized_multiplayer",
            "two_peers",
        ],
        "BO1": [
            "lobby",
            "login",
            "matchmaking",
            "menu",
            "reconnect",
            "save_pause_exit",
            "sustained",
            "synchronized_multiplayer",
            "two_peers",
        ],
    }
    for group, names in groups.items():
        rungs[group] = {}
        for name in names:
            evidence = f"g1/{name}" if group == "G1" else f"g2/{group}/{name}"
            findings.append({
                "code": "MISSING_MANIFEST",
                "message": "manifest.json unavailable",
                "path": evidence,
                "scope": f"{group}.{name}",
                "status": "BLOCKED",
            })
            rungs[group][name] = {
                "status": "BLOCKED",
                "detail": "manifest.json unavailable",
                "evidence": evidence,
                "reasons": ["MISSING_MANIFEST"],
            }
    return {
        "schema": VERDICT_SCHEMA,
        "gate_version": 1.0,
        "generated_by": "tools/gate/run_gate.py",
        "overall_status": "BLOCKED",
        "release_eligible": False,
        "run_id": None,
        "findings": findings,
        "rungs": rungs,
    }


def pass_verdict() -> dict:
    return {
        "schema": VERDICT_SCHEMA,
        "overall_status": "PASS",
        "release_eligible": True,
        "run_id": "run-pass-1",
        "findings": [],
        "rungs": {
            "MW2": {"sustained": {"status": "PASS", "reasons": []}},
            "BO1": {"sustained": {"status": "PASS", "reasons": []}},
        },
    }


def empty_state() -> dict:
    return {"schema": STATE_SCHEMA, "baseline_metrics": None, "axes": {}}


def load_kernel():
    import importlib.util

    spec = importlib.util.spec_from_file_location("ps3apk_evolve_kernel", EVOLVE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class EvaluateMetricsTest(unittest.TestCase):
    BASELINE = {
        "mean_fps": 59.0, "p99_frame_ms": 16.0, "pct_over_33_3ms": 1.0,
        "input_to_photon_p95_ms": 40.0, "thermal_drift_pct": 2.0, "duration_s": 600.0,
    }

    def setUp(self) -> None:
        self.kernel = load_kernel()

    def test_target_gain_does_not_mask_another_target_regression(self) -> None:
        candidate = dict(self.BASELINE, mean_fps=60.0, p99_frame_ms=25.0)
        result = self.kernel.evaluate_metrics("frame_pacing", self.BASELINE, candidate)
        self.assertEqual(result["decision"], self.kernel.REJECT)
        self.assertEqual(result["reasons"], ["TARGET_REGRESSION"])
        self.assertEqual(result["target_regressions"], ["p99_frame_ms"])
        self.assertEqual(result["target_improvements"], ["mean_fps"])

    def test_target_gain_with_no_regression_is_kept(self) -> None:
        candidate = dict(self.BASELINE, mean_fps=60.0, p99_frame_ms=15.5)
        result = self.kernel.evaluate_metrics("frame_pacing", self.BASELINE, candidate)
        self.assertEqual(result["decision"], self.kernel.KEEP)
        self.assertEqual(result["reasons"], [])
        self.assertEqual(result["target_regressions"], [])

    def test_unchanged_candidate_is_rejected_without_regression(self) -> None:
        result = self.kernel.evaluate_metrics("frame_pacing", self.BASELINE, dict(self.BASELINE))
        self.assertEqual(result["decision"], self.kernel.REJECT)
        self.assertEqual(result["reasons"], ["NO_TARGET_IMPROVEMENT"])


class EvolveCliTest(unittest.TestCase):
    def setUp(self) -> None:
        SCRATCH_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(prefix="ps3apk-evolve-test-", dir=str(SCRATCH_ROOT)))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.scratch = self.tmp / "scratch"
        self.verdict = self.tmp / "verdict.json"
        self.state = self.tmp / "state.json"

    def run_cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(EVOLVE), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def run_unblock(self, verdict: Path | None = None, state: Path | None = None,
                    scratch: Path | None = None, config: Path | None = None) -> tuple[int, dict, str]:
        cmd = [
            "unblock",
            "--verdict", str(verdict or self.verdict),
            "--state", str(state or self.state),
            "--scratch", str(scratch or self.scratch),
        ]
        if config is not None:
            cmd.extend(["--config", str(config)])
        proc = self.run_cli(*cmd)
        wrapper = json.loads(proc.stdout) if proc.stdout.strip() else {}
        return proc.returncode, wrapper, proc.stderr

    def test_real_shape_blocked_verdict_yields_ready_evidence_bundle_actions(self) -> None:
        write_json(self.verdict, real_shape_verdict())
        write_json(self.state, empty_state())
        state_bytes = self.state.read_bytes()

        code, wrapper, stderr = self.run_unblock()
        self.assertEqual(code, 0, stderr)
        self.assertEqual(wrapper["schema"], CLI_SCHEMA)
        self.assertIn("receipt_path", wrapper)
        self.assertIn("state_after_path", wrapper)
        payload = wrapper["payload"]
        self.assertEqual(payload["schema"], UNBLOCK_SCHEMA)
        self.assertEqual(payload["status"], "READY")
        self.assertEqual(payload["findings_total"], 22)
        self.assertEqual(payload["findings_classified"], 22)
        self.assertEqual(payload["action_count"], 22)
        self.assertEqual(payload["eligible_action_count"], 22)
        self.assertEqual(sum(action["blocker_count"] for action in payload["actions"]), 22)
        self.assertEqual(
            {action["class"] for action in payload["actions"]},
            {"EVIDENCE_BUNDLE"},
        )
        codes = {
            code
            for action in payload["actions"]
            for code in action["blocker_codes"]
        }
        self.assertEqual(codes, {"MISSING_MANIFEST", "MISSING_HASHES_MANIFEST"})
        action_ids = [action["action_id"] for action in payload["actions"]]
        self.assertEqual(action_ids, sorted(action_ids))
        for action in payload["actions"]:
            self.assertTrue(action["eligible"])
            self.assertEqual(action["attempts"], 0)
            self.assertEqual(action["max_attempts"], 1)
            self.assertEqual(action["blocker_codes"], sorted(set(action["blocker_codes"])))
            self.assertIn("evidence-bundle", action["required_inputs"])
            self.assertTrue(action["verification"])
        # Input state is never mutated, and artifacts are content-addressed under scratch.
        self.assertEqual(self.state.read_bytes(), state_bytes)
        receipt_path = Path(wrapper["receipt_path"])
        state_after_path = Path(wrapper["state_after_path"])
        self.assertTrue(receipt_path.is_file())
        self.assertTrue(state_after_path.is_file())
        self.assertTrue(receipt_path.is_relative_to(self.scratch / "receipts"))
        self.assertTrue(state_after_path.is_relative_to(self.scratch / "state"))
        self.assertEqual(json.loads(receipt_path.read_text(encoding="utf-8")), payload)

    def test_idempotent_rerun_reuses_paths_and_writes_nothing_new(self) -> None:
        write_json(self.verdict, real_shape_verdict())
        write_json(self.state, empty_state())

        code1, wrapper1, stderr1 = self.run_unblock()
        self.assertEqual(code1, 0, stderr1)
        files1 = {
            path.relative_to(self.scratch): path.read_bytes()
            for path in sorted(self.scratch.rglob("*"))
            if path.is_file()
        }
        code2, wrapper2, stderr2 = self.run_unblock()
        self.assertEqual(code2, 0, stderr2)
        files2 = {
            path.relative_to(self.scratch): path.read_bytes()
            for path in sorted(self.scratch.rglob("*"))
            if path.is_file()
        }
        self.assertEqual(wrapper1["receipt_path"], wrapper2["receipt_path"])
        self.assertEqual(wrapper1["state_after_path"], wrapper2["state_after_path"])
        self.assertEqual(wrapper1, wrapper2)
        self.assertEqual(files1, files2)

    def test_immutable_conflict_is_hard_error_exit_2(self) -> None:
        write_json(self.verdict, real_shape_verdict())
        write_json(self.state, empty_state())
        code1, wrapper1, stderr1 = self.run_unblock()
        self.assertEqual(code1, 0, stderr1)
        receipt_path = Path(wrapper1["receipt_path"])
        receipt_path.write_bytes(b'{"tampered": true}\n')

        code2, wrapper2, stderr2 = self.run_unblock()
        self.assertEqual(code2, 2)
        self.assertEqual(wrapper2, {})
        self.assertIn("immutable artifact conflict", stderr2)

    def test_attempt_exhaustion_and_changed_verdict_reenable(self) -> None:
        write_json(self.verdict, real_shape_verdict())
        write_json(self.state, empty_state())

        code1, wrapper1, stderr1 = self.run_unblock()
        self.assertEqual(code1, 0, stderr1)
        payload1 = wrapper1["payload"]
        state_after = Path(wrapper1["state_after_path"])
        state_doc = json.loads(state_after.read_text(encoding="utf-8"))
        self.assertEqual(len(state_doc["unblock_actions"]), 22)
        for entry in state_doc["unblock_actions"].values():
            self.assertEqual(entry["attempts"], 1)
            self.assertEqual(entry["last_verdict_signature"], payload1["verdict_signature"])

        # Identical verdict with the successor state: exhausted, exit 1.
        code2, wrapper2, stderr2 = self.run_unblock(state=state_after)
        self.assertEqual(code2, 1, stderr2)
        payload2 = wrapper2["payload"]
        self.assertEqual(payload2["status"], "EXHAUSTED")
        self.assertEqual(payload2["reasons"], ["AXIS_BUDGET_EXHAUSTED"])
        self.assertEqual(payload2["eligible_action_count"], 0)
        for action in payload2["actions"]:
            self.assertFalse(action["eligible"])
            self.assertEqual(action["reasons"], ["AXIS_BUDGET_EXHAUSTED"])
            self.assertEqual(action["attempts"], 1)

        # Changed verdict signature re-enables actions and resets per-signature attempts.
        changed = real_shape_verdict()
        changed["findings"][0]["message"] = "hashes.sha256 changed evidence"
        changed_verdict = self.tmp / "changed-verdict.json"
        write_json(changed_verdict, changed)
        code3, wrapper3, stderr3 = self.run_unblock(verdict=changed_verdict, state=state_after)
        self.assertEqual(code3, 0, stderr3)
        payload3 = wrapper3["payload"]
        self.assertEqual(payload3["status"], "READY")
        self.assertNotEqual(payload3["verdict_signature"], payload1["verdict_signature"])
        self.assertEqual(payload3["eligible_action_count"], 22)
        self.assertTrue(all(action["attempts"] == 0 for action in payload3["actions"]))
        state_after3 = json.loads(Path(wrapper3["state_after_path"]).read_text(encoding="utf-8"))
        self.assertTrue(
            all(entry["attempts"] == 1 for entry in state_after3["unblock_actions"].values())
        )

    def test_unchanged_failure_reason_with_higher_budget(self) -> None:
        write_json(self.verdict, real_shape_verdict())
        write_json(self.state, empty_state())
        config = self.tmp / "config.json"
        write_json(config, {
            "schema": CONFIG_SCHEMA,
            "unblock": {"max_attempts": 2, "classes": {"EVIDENCE_BUNDLE": 2}},
        })

        code1, wrapper1, stderr1 = self.run_unblock(config=config)
        self.assertEqual(code1, 0, stderr1)
        self.assertEqual(wrapper1["payload"]["actions"][0]["max_attempts"], 2)
        state_after = Path(wrapper1["state_after_path"])

        code2, wrapper2, stderr2 = self.run_unblock(state=state_after, config=config)
        self.assertEqual(code2, 1, stderr2)
        self.assertEqual(wrapper2["payload"]["status"], "EXHAUSTED")
        self.assertEqual(wrapper2["payload"]["reasons"], ["UNCHANGED_FAILURE"])
        self.assertTrue(all(
            action["reasons"] == ["UNCHANGED_FAILURE"] for action in wrapper2["payload"]["actions"]
        ))

        changed = real_shape_verdict()
        changed["findings"].append({
            "code": "PREFLIGHT_ONLY",
            "message": "preflight only",
            "path": "preflight",
            "scope": "G1.installed_launch",
            "status": "BLOCKED",
        })
        changed_verdict = self.tmp / "changed-verdict.json"
        write_json(changed_verdict, changed)
        code3, wrapper3, stderr3 = self.run_unblock(
            verdict=changed_verdict, state=state_after, config=config
        )
        self.assertEqual(code3, 0, stderr3)
        self.assertEqual(wrapper3["payload"]["status"], "READY")

    def test_pass_verdict_reports_nothing_to_unblock(self) -> None:
        write_json(self.verdict, pass_verdict())
        write_json(self.state, empty_state())
        code, wrapper, stderr = self.run_unblock()
        self.assertEqual(code, 0, stderr)
        payload = wrapper["payload"]
        self.assertEqual(payload["status"], "NOTHING_TO_UNBLOCK")
        self.assertEqual(payload["actions"], [])
        self.assertEqual(payload["reasons"], [])
        self.assertTrue(Path(wrapper["receipt_path"]).is_file())
        self.assertTrue(Path(wrapper["state_after_path"]).is_file())

    def test_unknown_finding_is_classified_unclassified_and_never_dropped(self) -> None:
        verdict = {
            "schema": VERDICT_SCHEMA,
            "overall_status": "FAIL",
            "release_eligible": False,
            "run_id": "run-unknown",
            "findings": [
                {
                    "code": "MISSING_MANIFEST",
                    "message": "manifest.json is missing",
                    "path": "manifest.json",
                    "scope": "",
                    "status": "BLOCKED",
                },
                {
                    "code": "BRAND_NEW_BLOCKER",
                    "message": "unknown blocker",
                    "path": "some/path",
                    "scope": "MW2.menu",
                    "status": "FAIL",
                },
            ],
            "rungs": {},
        }
        write_json(self.verdict, verdict)
        write_json(self.state, empty_state())
        code, wrapper, stderr = self.run_unblock()
        self.assertEqual(code, 0, stderr)
        payload = wrapper["payload"]
        self.assertEqual(payload["findings_total"], 2)
        self.assertEqual(payload["findings_classified"], 2)
        self.assertEqual(sum(action["blocker_count"] for action in payload["actions"]), 2)
        by_id = {action["action_id"]: action for action in payload["actions"]}
        unknown = by_id["UNCLASSIFIED:BRAND_NEW_BLOCKER:MW2.menu"]
        self.assertEqual(unknown["class"], "UNCLASSIFIED")
        self.assertEqual(unknown["blocker_codes"], ["BRAND_NEW_BLOCKER"])
        self.assertEqual(unknown["blocker_count"], 1)
        self.assertEqual(unknown["required_inputs"], ["manual-triage"])
        self.assertTrue(unknown["eligible"])
        self.assertEqual(
            [action["class"] for action in payload["actions"]],
            ["EVIDENCE_BUNDLE", "UNCLASSIFIED"],
        )

    def test_metric_axis_rung_reasons_and_class_ordering(self) -> None:
        verdict = {
            "schema": VERDICT_SCHEMA,
            "overall_status": "FAIL",
            "release_eligible": False,
            "run_id": "run-metric",
            "findings": [
                {
                    "code": "RAW_IDENTIFIER_KEY",
                    "message": "raw key",
                    "path": "log.json",
                    "scope": "MW2.login",
                    "status": "FAIL",
                },
            ],
            "rungs": {
                "MW2": {
                    "sustained": {
                        "status": "FAIL",
                        "reasons": [
                            "mean_fps below 60",
                            "input_to_photon_p95_ms above budget",
                            "thermal_drift_pct above 5",
                        ],
                    },
                },
            },
        }
        write_json(self.verdict, verdict)
        write_json(self.state, empty_state())
        code, wrapper, stderr = self.run_unblock()
        self.assertEqual(code, 0, stderr)
        payload = wrapper["payload"]
        by_id = {action["action_id"]: action for action in payload["actions"]}
        self.assertEqual(
            by_id["METRIC_AXIS:mean_fps:MW2.sustained"]["axis"], "frame_pacing"
        )
        self.assertEqual(
            by_id["METRIC_AXIS:input_to_photon_p95_ms:MW2.sustained"]["axis"], "input_latency"
        )
        self.assertEqual(
            by_id["METRIC_AXIS:thermal_drift_pct:MW2.sustained"]["axis"], "thermal"
        )
        for metric, axis in (
            ("mean_fps", "frame_pacing"),
            ("input_to_photon_p95_ms", "input_latency"),
            ("thermal_drift_pct", "thermal"),
        ):
            action = by_id[f"METRIC_AXIS:{metric}:MW2.sustained"]
            self.assertEqual(action["class"], "METRIC_AXIS")
            self.assertIn(f"{axis.replace('_', '-')}-metrics", action["required_inputs"])
            self.assertTrue(action["eligible"])
        classes = [action["class"] for action in payload["actions"]]
        self.assertEqual(classes, ["EVIDENCE_REDACTION", "METRIC_AXIS", "METRIC_AXIS", "METRIC_AXIS"])

    def test_unusable_verdict_and_caller_errors(self) -> None:
        # Missing verdict -> typed BLOCKED payload, exit 1.
        code, wrapper, _ = self.run_unblock()
        self.assertEqual(code, 1)
        self.assertEqual(wrapper["payload"]["status"], "BLOCKED")
        self.assertEqual(wrapper["payload"]["reasons"], ["MISSING_VERDICT"])

        # Malformed verdict JSON -> BLOCKED INVALID_VERDICT, exit 1.
        self.verdict.write_text("{not json", encoding="utf-8")
        code, wrapper, _ = self.run_unblock()
        self.assertEqual(code, 1)
        self.assertEqual(wrapper["payload"]["status"], "BLOCKED")
        self.assertEqual(wrapper["payload"]["reasons"], ["INVALID_VERDICT"])

        # Wrong schema -> BLOCKED INVALID_VERDICT_SCHEMA, exit 1.
        write_json(self.verdict, {"schema": "wrong", "overall_status": "PASS"})
        code, wrapper, _ = self.run_unblock()
        self.assertEqual(code, 1)
        self.assertEqual(wrapper["payload"]["reasons"], ["INVALID_VERDICT_SCHEMA"])

        # Scratch outside /fast/scratch -> exit 2 (path is rejected before any mkdir).
        write_json(self.verdict, real_shape_verdict())
        code, wrapper, stderr = self.run_unblock(
            scratch=Path("/fast/scratch-elsewhere/evolve-outside-scratch")
        )
        self.assertEqual(code, 2)
        self.assertEqual(wrapper, {})
        self.assertIn("outside", stderr)

        # Malformed state -> exit 2.
        self.state.write_text("{bad state", encoding="utf-8")
        code, wrapper, stderr = self.run_unblock()
        self.assertEqual(code, 2)
        self.assertIn("not valid JSON", stderr)

        # Malformed config -> exit 2.
        write_json(self.state, empty_state())
        bad_config = self.tmp / "bad-config.json"
        write_json(bad_config, {"schema": CONFIG_SCHEMA, "unblock": {"max_attempts": 0}})
        code, wrapper, stderr = self.run_unblock(config=bad_config)
        self.assertEqual(code, 2)
        self.assertIn("positive int", stderr)

    def test_existing_plan_evaluate_next_smoke_behavior(self) -> None:
        write_json(self.verdict, pass_verdict())
        write_json(self.state, empty_state())
        plan = self.run_cli(
            "plan", "--verdict", str(self.verdict), "--state", str(self.state),
            "--scratch", str(self.scratch),
        )
        self.assertEqual(plan.returncode, 0, plan.stderr)
        wrapper = json.loads(plan.stdout)
        self.assertEqual(wrapper["schema"], CLI_SCHEMA)
        self.assertEqual(wrapper["payload"]["schema"], "ps3apk.evolve.plan.v1")
        self.assertEqual(wrapper["payload"]["status"], "READY")
        self.assertEqual(wrapper["payload"]["axis"], "frame_pacing")
        self.assertNotIn("state_after_path", wrapper)

        metrics = {
            "mean_fps": 30.0,
            "p99_frame_ms": 50.0,
            "pct_over_33_3ms": 20.0,
            "input_to_photon_p95_ms": 100.0,
            "thermal_drift_pct": 5.0,
            "duration_s": 60.0,
        }
        baseline_state = self.tmp / "baseline-state.json"
        write_json(baseline_state, {
            "schema": STATE_SCHEMA,
            "baseline_metrics": metrics,
            "axes": {},
        })
        candidate = self.tmp / "candidate.json"
        candidate_metrics = dict(metrics)
        candidate_metrics["mean_fps"] = 40.0
        candidate_metrics["p99_frame_ms"] = 45.0
        candidate_metrics["pct_over_33_3ms"] = 15.0
        write_json(candidate, {"axis": "frame_pacing", "metrics": candidate_metrics})
        evaluation = self.run_cli(
            "evaluate", "--candidate", str(candidate), "--state", str(baseline_state),
            "--scratch", str(self.scratch),
        )
        self.assertEqual(evaluation.returncode, 0, evaluation.stderr)
        eval_payload = json.loads(evaluation.stdout)["payload"]
        self.assertEqual(eval_payload["schema"], "ps3apk.evolve.evaluate.v1")
        self.assertEqual(eval_payload["decision"], "keep")

        baseline_bytes = baseline_state.read_bytes()
        nxt = self.run_cli(
            "next", "--verdict", str(self.verdict), "--state", str(baseline_state),
            "--scratch", str(self.scratch),
        )
        self.assertEqual(nxt.returncode, 0, nxt.stderr)
        next_wrapper = json.loads(nxt.stdout)
        self.assertEqual(next_wrapper["payload"]["schema"], "ps3apk.evolve.next.v1")
        self.assertEqual(next_wrapper["payload"]["status"], "READY")
        self.assertEqual(baseline_state.read_bytes(), baseline_bytes)
        next_state = json.loads(Path(next_wrapper["state_after_path"]).read_text(encoding="utf-8"))
        self.assertEqual(next_state["axes"]["frame_pacing"]["attempts"], 1)

        # Existing plan behavior on a BLOCKED overall verdict stays EVIDENCE_BLOCKED.
        blocked = real_shape_verdict()
        write_json(self.verdict, blocked)
        plan_blocked = self.run_cli(
            "plan", "--verdict", str(self.verdict), "--state", str(self.state),
            "--scratch", str(self.scratch),
        )
        self.assertEqual(plan_blocked.returncode, 1, plan_blocked.stderr)
        blocked_payload = json.loads(plan_blocked.stdout)["payload"]
        self.assertEqual(blocked_payload["status"], "BLOCKED")
        self.assertEqual(blocked_payload["reasons"], ["EVIDENCE_BLOCKED"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
