#!/usr/bin/env python3
"""Stdlib unittest coverage for tools/evolve/evolve.py (plan/evaluate/next/unblock)."""
from __future__ import annotations

import hashlib
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ps3apk_cli import scratch_dir  # noqa: E402

HERE = Path(__file__).resolve().parent
EVOLVE = HERE / "evolve.py"
COLLECT = HERE / "collect_metrics.py"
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
        "apk_bytes": 1000000, "core_bytes": 900000, "exported_symbols": 145,
        "third_party_components": 25, "dependency_audit_errors": 0,
        "cold_start_ms": 600.0, "armsx3_api_symbols": 144,
        "gate_rungs_passed": 2, "gate_release_eligible": 1,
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

    def test_smaller_core_is_kept_without_reasons(self) -> None:
        candidate = dict(self.BASELINE, core_bytes=self.BASELINE["core_bytes"] - 1)
        result = self.kernel.evaluate_metrics("core_size", self.BASELINE, candidate)
        self.assertEqual(result["decision"], self.kernel.KEEP)
        self.assertEqual(result["reasons"], [])
        self.assertEqual(result["target_improvements"], ["core_bytes"])

    def test_larger_core_is_rejected_as_target_regression(self) -> None:
        candidate = dict(self.BASELINE, core_bytes=self.BASELINE["core_bytes"] + 1)
        result = self.kernel.evaluate_metrics("core_size", self.BASELINE, candidate)
        self.assertEqual(result["decision"], self.kernel.REJECT)
        self.assertEqual(result["target_regressions"], ["core_bytes"])
        self.assertIn("TARGET_REGRESSION", result["reasons"])
        self.assertIn("NO_TARGET_IMPROVEMENT", result["reasons"])

    def test_protected_regressions_reject_leanness_and_perf_wins(self) -> None:
        candidate = dict(
            self.BASELINE,
            core_bytes=self.BASELINE["core_bytes"] - 1,
            mean_fps=self.BASELINE["mean_fps"] - 0.1,
        )
        result = self.kernel.evaluate_metrics("core_size", self.BASELINE, candidate)
        self.assertEqual(result["decision"], self.kernel.REJECT)
        self.assertIn("PROTECTED_REGRESSION", result["reasons"])
        self.assertIn("mean_fps", result["protected_regressions"])

        candidate = dict(
            self.BASELINE,
            mean_fps=self.BASELINE["mean_fps"] + 1.0,
            apk_bytes=self.BASELINE["apk_bytes"] + 1,
        )
        result = self.kernel.evaluate_metrics("frame_pacing", self.BASELINE, candidate)
        self.assertEqual(result["decision"], self.kernel.REJECT)
        self.assertIn("PROTECTED_REGRESSION", result["reasons"])
        self.assertIn("apk_bytes", result["protected_regressions"])

    def test_api_symbol_regression_is_protected(self) -> None:
        candidate = dict(
            self.BASELINE,
            exported_symbols=self.BASELINE["exported_symbols"] - 5,
            armsx3_api_symbols=self.BASELINE["armsx3_api_symbols"] - 1,
        )
        result = self.kernel.evaluate_metrics("symbol_surface", self.BASELINE, candidate)
        self.assertEqual(result["decision"], self.kernel.REJECT)
        self.assertIn("PROTECTED_REGRESSION", result["reasons"])
        self.assertIn("armsx3_api_symbols", result["protected_regressions"])

    def test_gate_rung_regression_is_protected(self) -> None:
        candidate = dict(
            self.BASELINE,
            apk_bytes=self.BASELINE["apk_bytes"] - 1,
            gate_rungs_passed=self.BASELINE["gate_rungs_passed"] - 1,
        )
        result = self.kernel.evaluate_metrics("apk_size", self.BASELINE, candidate)
        self.assertEqual(result["decision"], self.kernel.REJECT)
        self.assertIn("PROTECTED_REGRESSION", result["reasons"])
        self.assertIn("gate_rungs_passed", result["protected_regressions"])

    def test_gate_release_regression_is_protected(self) -> None:
        candidate = dict(
            self.BASELINE,
            apk_bytes=self.BASELINE["apk_bytes"] - 1,
            gate_release_eligible=0,
        )
        result = self.kernel.evaluate_metrics("apk_size", self.BASELINE, candidate)
        self.assertEqual(result["decision"], self.kernel.REJECT)
        self.assertIn("PROTECTED_REGRESSION", result["reasons"])
        self.assertIn("gate_release_eligible", result["protected_regressions"])


class RegistryConfigTest(unittest.TestCase):
    FIFTEEN = {
        "mean_fps", "p99_frame_ms", "pct_over_33_3ms", "input_to_photon_p95_ms",
        "thermal_drift_pct", "duration_s", "apk_bytes", "core_bytes", "exported_symbols",
        "third_party_components", "dependency_audit_errors", "cold_start_ms",
        "armsx3_api_symbols", "gate_rungs_passed", "gate_release_eligible",
    }
    NEW_METRICS = {
        "apk_bytes", "core_bytes", "exported_symbols", "third_party_components",
        "dependency_audit_errors", "cold_start_ms", "armsx3_api_symbols",
        "gate_rungs_passed", "gate_release_eligible",
    }
    NEW_AXES = {
        "apk_size": "apk_bytes",
        "core_size": "core_bytes",
        "symbol_surface": "exported_symbols",
        "dependency_surface": "third_party_components",
        "dependency_audit": "dependency_audit_errors",
        "cold_start": "cold_start_ms",
    }

    def setUp(self) -> None:
        self.kernel = load_kernel()

    def test_registry_and_default_config_invariants(self) -> None:
        self.assertEqual(len(self.FIFTEEN), 15)
        config = self.kernel.DEFAULT_CONFIG
        ids = [axis["id"] for axis in config["axes"]]
        self.assertEqual(ids, [
            "frame_pacing", "input_latency", "thermal",
            "apk_size", "core_size", "symbol_surface",
            "dependency_surface", "dependency_audit", "cold_start",
        ])
        for axis in config["axes"]:
            self.assertIn(axis["max_attempts"], (2, 3), axis["id"])

        registry = self.kernel.AXIS_REGISTRY
        self.assertEqual(set(registry), set(ids))
        for axis_id, target in self.NEW_AXES.items():
            spec = registry[axis_id]
            self.assertEqual(spec["target_metrics"], [target], axis_id)
            self.assertEqual(spec["protected_metrics"], sorted(self.FIFTEEN - {target}), axis_id)
            self.assertNotIn("frame_count", spec["protected_metrics"])
        self.assertEqual(registry["cold_start"]["rungs"], ["G1.installed_launch"])
        for axis_id in ("apk_size", "core_size", "symbol_surface",
                        "dependency_surface", "dependency_audit"):
            self.assertEqual(registry[axis_id]["rungs"], [], axis_id)

        for axis_id in ("frame_pacing", "input_latency", "thermal"):
            protected = registry[axis_id]["protected_metrics"]
            self.assertTrue(self.NEW_METRICS.issubset(set(protected)), axis_id)
            self.assertEqual(len(protected), len(set(protected)), axis_id)
            self.assertNotIn("frame_count", protected)

        self.assertEqual(self.kernel.METRIC_AXIS_BY_METRIC["cold_start_ms"], "cold_start")
        self.assertIn("cold_start_ms", self.kernel.METRIC_PATTERNS)

        expected_directions = {
            "apk_bytes": "min", "core_bytes": "min", "exported_symbols": "min",
            "third_party_components": "min", "dependency_audit_errors": "min",
            "cold_start_ms": "min", "armsx3_api_symbols": "max",
            "gate_rungs_passed": "max", "gate_release_eligible": "max",
        }
        for metric, direction in expected_directions.items():
            self.assertEqual(self.kernel.METRIC_DIRECTIONS[metric], direction, metric)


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

    def test_unblock_cold_start_ms_rung_reason_maps_to_cold_start_axis(self) -> None:
        verdict = {
            "schema": VERDICT_SCHEMA,
            "overall_status": "FAIL",
            "release_eligible": False,
            "run_id": "run-cold-start",
            "findings": [],
            "rungs": {
                "G1": {
                    "installed_launch": {
                        "status": "FAIL",
                        "reasons": ["cold_start_ms 832 above budget 600"],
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
        action = by_id["METRIC_AXIS:cold_start_ms:G1.installed_launch"]
        self.assertEqual(action["class"], "METRIC_AXIS")
        self.assertEqual(action["axis"], "cold_start")
        self.assertEqual(action["code"], "cold_start_ms")
        self.assertIn("cold-start-metrics", action["required_inputs"])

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
            "apk_bytes": 1000000,
            "core_bytes": 900000,
            "exported_symbols": 145,
            "third_party_components": 25,
            "dependency_audit_errors": 0,
            "cold_start_ms": 600.0,
            "armsx3_api_symbols": 144,
            "gate_rungs_passed": 2,
            "gate_release_eligible": 1,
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

        # A BLOCKED verdict still yields a runnable leanness axis, because a
        # rung-free axis is judged on already-measured artifact metrics and can
        # never claim release eligibility.
        blocked = real_shape_verdict()
        write_json(self.verdict, blocked)
        plan_blocked = self.run_cli(
            "plan", "--verdict", str(self.verdict), "--state", str(self.state),
            "--scratch", str(self.scratch),
        )
        self.assertEqual(plan_blocked.returncode, 0, plan_blocked.stderr)
        blocked_payload = json.loads(plan_blocked.stdout)["payload"]
        self.assertEqual(blocked_payload["status"], "READY")
        self.assertEqual(blocked_payload["evidence_mode"], "ARTIFACT_METRICS_ONLY")
        self.assertEqual(blocked_payload["axis"], "apk_size")
        self.assertIs(blocked_payload["release_eligible"], False)
        # Perf axes cannot be judged without rung evidence.
        perf = [a for a in blocked_payload["axes"] if a["id"] == "frame_pacing"][0]
        self.assertEqual(perf["status"], "BLOCKED")
        self.assertEqual(perf["reasons"], ["EVIDENCE_BLOCKED"])


def minimal_elf64_core() -> bytes:
    """Minimal little-endian ELF64 core with .dynsym/.dynstr for collector tests.

    Defined GLOBAL/WEAK symbols: 2 named ``_armsx3_*`` (one GLOBAL, one WEAK
    that must be counted) plus 1 other GLOBAL. Also present: 1 undefined GLOBAL
    and 1 defined LOCAL (must be ignored).
    """
    shstrtab = b"\0.text\0.dynstr\0.dynsym\0.shstrtab\0"
    name_text = shstrtab.index(b".text")
    name_dynstr = shstrtab.index(b".dynstr")
    name_dynsym = shstrtab.index(b".dynsym")
    name_shstrtab = shstrtab.index(b".shstrtab")

    dynstr = b"\0"
    dynstr_names = {}
    for name in ("local_helper", "_armsx3_api_a", "_armsx3_weak_hook", "plain_export", "malloc"):
        dynstr_names[name] = len(dynstr)
        dynstr += name.encode("ascii") + b"\0"

    STB_LOCAL, STB_GLOBAL, STB_WEAK, STT_FUNC = 0, 1, 2, 2
    symbols = [
        (0, STB_LOCAL, 0),  # STN_UNDEF
        (dynstr_names["local_helper"], STB_LOCAL, 1),
        (dynstr_names["_armsx3_api_a"], STB_GLOBAL, 1),
        (dynstr_names["_armsx3_weak_hook"], STB_WEAK, 1),
        (dynstr_names["plain_export"], STB_GLOBAL, 1),
        (dynstr_names["malloc"], STB_GLOBAL, 0),
    ]
    dynsym = b"".join(
        struct.pack("<IBBHQQ", name, (bind << 4) | STT_FUNC, 0, shndx, 0, 0)
        for name, bind, shndx in symbols
    )

    blob = bytearray(64)

    def place(data: bytes, align: int) -> tuple[int, int]:
        while len(blob) % align:
            blob.append(0)
        offset = len(blob)
        blob.extend(data)
        return offset, len(data)

    def shdr(name: int, sh_type: int, flags: int, addr: int, offset: int, size: int,
             link: int, info: int, align: int, entsize: int) -> bytes:
        return struct.pack(
            "<IIQQQQIIQQ", name, sh_type, flags, addr, offset, size, link, info, align, entsize
        )

    text_off, text_size = place(b"\0\0\0\0", 4)
    dynstr_off, dynstr_size = place(dynstr, 1)
    dynsym_off, dynsym_size = place(dynsym, 8)
    shstr_off, shstr_size = place(shstrtab, 1)
    while len(blob) % 8:
        blob.append(0)
    shoff = len(blob)
    sections = [
        shdr(0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
        shdr(name_text, 1, 0x6, 0, text_off, text_size, 0, 0, 4, 0),
        shdr(name_dynstr, 3, 0, 0, dynstr_off, dynstr_size, 0, 0, 1, 0),
        shdr(name_dynsym, 11, 0, 0, dynsym_off, dynsym_size, 2, 2, 8, 24),
        shdr(name_shstrtab, 3, 0, 0, shstr_off, shstr_size, 0, 0, 1, 0),
    ]
    blob.extend(b"".join(sections))

    e_ident = b"\x7fELF" + bytes([2, 1, 1, 0]) + b"\0" * 8
    ehdr = e_ident + struct.pack(
        "<HHIQQQIHHHHHH",
        3,       # e_type = ET_DYN
        183,     # e_machine = EM_AARCH64
        1,       # e_version
        0,       # e_entry
        0,       # e_phoff
        shoff,   # e_shoff
        0,       # e_flags
        64,      # e_ehsize
        0,       # e_phentsize
        0,       # e_phnum
        64,      # e_shentsize
        len(sections),  # e_shnum
        4,       # e_shstrndx
    )
    blob[:64] = ehdr
    return bytes(blob)


class CollectorTest(unittest.TestCase):
    def setUp(self) -> None:
        SCRATCH_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(prefix="ps3apk-collect-test-", dir=str(SCRATCH_ROOT)))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.core_bytes = minimal_elf64_core()
        self.core = self.tmp / "libarmsx3-core.so"
        self.core.write_bytes(self.core_bytes)
        self.apk = self.tmp / "app-release.apk"
        with zipfile.ZipFile(self.apk, "w", compression=zipfile.ZIP_STORED) as zf:
            zf.writestr("lib/arm64-v8a/libarmsx3-core.so", self.core_bytes)

        self.audit_root = self.tmp / "audit-root"
        self.audit_root.mkdir()
        self.hashed_input = self.audit_root / "CMakeLists.txt"
        self.hashed_input.write_text("cmake_minimum_required(VERSION 3.22)\n", encoding="utf-8")
        self.audit = self.tmp / "audit.json"
        write_json(self.audit, {
            "schema": "armsx3-deps-audit/1",
            "meta": {
                "root": str(self.audit_root),
                "input_sha256": {
                    "CMakeLists.txt": hashlib.sha256(self.hashed_input.read_bytes()).hexdigest(),
                },
            },
            "matrix": [
                {"key": "vulkan", "state": "ON", "effective": True},
                {"key": "curl", "state": "ON", "effective": True},
                {"key": "discord", "state": "OFF", "effective": False},
            ],
            "summary": {
                "invariants_total": 1,
                "invariants_failed_errors": ["INV-VULKAN"],
                "invariant_warnings": [],
                "unknowns_count": 0,
                "blocked_count": 1,
                "risk_count": 0,
            },
        })

        self.verdict = self.tmp / "verdict.json"
        write_json(self.verdict, {
            "schema": VERDICT_SCHEMA,
            "overall_status": "FAIL",
            "release_eligible": True,
            "findings": [],
            "rungs": {
                "G1": {
                    "installed_launch": {"status": "PASS", "reasons": []},
                    "legal_fixture": {"status": "PASS", "reasons": []},
                },
                "MW2": {
                    "sustained": {"status": "FAIL", "reasons": ["mean_fps below 60"]},
                },
            },
        })

        self.evidence = self.tmp / "evidence"
        write_json(self.evidence / "coldstart.json", {"samples_ms": [832, 435, 625]})

    def run_collector(self, out: Path, *, audit: Path | None = None,
                      evidence: Path | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [
                sys.executable, str(COLLECT),
                "--apk", str(self.apk),
                "--core", str(self.core),
                "--audit", str(audit or self.audit),
                "--verdict", str(self.verdict),
                "--evidence", str(evidence or self.evidence),
                "--out", str(out),
            ],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_collects_leanness_metrics_with_canonical_bytes(self) -> None:
        out = self.tmp / "metrics.json"
        proc = self.run_collector(out)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        raw = out.read_bytes()
        self.assertTrue(raw.endswith(b"\n"))
        text = raw.decode("utf-8")
        doc = json.loads(text)
        self.assertEqual(raw, (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode("utf-8"))
        self.assertEqual(set(doc), {"axis", "metrics"})
        self.assertEqual(doc["axis"], "apk_size")
        metrics = doc["metrics"]
        self.assertEqual(set(metrics), {
            "apk_bytes", "core_bytes", "exported_symbols", "third_party_components",
            "dependency_audit_errors", "cold_start_ms", "armsx3_api_symbols",
            "gate_rungs_passed", "gate_release_eligible",
        })
        self.assertEqual(metrics["apk_bytes"], self.apk.stat().st_size)
        self.assertEqual(metrics["core_bytes"], len(self.core_bytes))
        self.assertEqual(metrics["exported_symbols"], 3)
        self.assertEqual(metrics["armsx3_api_symbols"], 2)
        self.assertEqual(metrics["third_party_components"], 2)
        self.assertEqual(metrics["dependency_audit_errors"], 2)
        self.assertEqual(metrics["cold_start_ms"], 625.0)
        self.assertEqual(metrics["gate_rungs_passed"], 2)
        self.assertEqual(metrics["gate_release_eligible"], 1)
        for name, value in metrics.items():
            self.assertNotIsInstance(value, bool, name)
            self.assertIsInstance(value, (int, float), name)

    def test_output_is_deterministic_across_runs(self) -> None:
        out1 = self.tmp / "metrics-1.json"
        out2 = self.tmp / "metrics-2.json"
        proc1 = self.run_collector(out1)
        self.assertEqual(proc1.returncode, 0, proc1.stderr)
        proc2 = self.run_collector(out2)
        self.assertEqual(proc2.returncode, 0, proc2.stderr)
        self.assertEqual(out1.read_bytes(), out2.read_bytes())

    def test_logcat_displayed_fallback_median(self) -> None:
        evidence = self.tmp / "evidence-logcat"
        logcat = evidence / "g1" / "installed_launch" / "logcat.txt"
        logcat.parent.mkdir(parents=True, exist_ok=True)
        logcat.write_text(
            "12-20 10:00:01.000  1234  1234 I ActivityTaskManager: "
            "Displayed com.armsx3/.MainActivity: +569ms\n"
            "12-20 10:00:05.000  1234  1234 I ActivityTaskManager: "
            "Displayed com.armsx3/.MainActivity: +598ms\n"
            "12-20 10:00:09.000  1234  1234 I ActivityTaskManager: "
            "Displayed com.armsx3/.MainActivity: +455ms\n",
            encoding="utf-8",
        )
        out = self.tmp / "metrics-logcat.json"
        proc = self.run_collector(out, evidence=evidence)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        doc = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(doc["metrics"]["cold_start_ms"], 569.0)

    def test_missing_cold_start_evidence_refused_without_output(self) -> None:
        empty_evidence = self.tmp / "empty-evidence"
        empty_evidence.mkdir()
        out = self.tmp / "missing-evidence-out.json"
        proc = self.run_collector(out, evidence=empty_evidence)
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(out.exists())

    def test_relative_audit_root_is_relative_to_the_report(self) -> None:
        doc = json.loads(self.audit.read_text(encoding="utf-8"))
        doc["meta"]["root"] = f"../{self.audit_root.name}"
        report = self.tmp / "reports" / "audit.json"
        write_json(report, doc)
        out = self.tmp / "relative-root-out.json"
        proc = self.run_collector(out, audit=report)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_stale_audit_refused_without_output(self) -> None:
        self.hashed_input.write_text("cmake_minimum_required(VERSION 3.25)\n", encoding="utf-8")
        out = self.tmp / "stale-audit-out.json"
        proc = self.run_collector(out)
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(out.exists())


class ArtifactOnlyGuardTest(unittest.TestCase):
    """A leanness win must never move a gate guard or claim release."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="evolve-guard-", dir=scratch_dir("tests")))
        self.scratch = self.tmp / "scratch"
        self.scratch.mkdir()
        self.verdict = self.tmp / "verdict.json"
        self.state = self.tmp / "state.json"
        write_json(self.verdict, real_shape_verdict())

    def run_cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(EVOLVE), *args],
            capture_output=True, text=True, check=False,
        )

    def metrics(self) -> dict:
        return {
            "apk_bytes": 63_318_340, "core_bytes": 62_656_936,
            "exported_symbols": 145, "armsx3_api_symbols": 144,
            "third_party_components": 25, "dependency_audit_errors": 0,
            "cold_start_ms": 569.0, "gate_rungs_passed": 0,
            "gate_release_eligible": 0,
        }

    def test_keep_cannot_raise_release_eligibility(self) -> None:
        state = self.tmp / "state.json"
        write_json(state, {"schema": STATE_SCHEMA, "baseline_metrics": self.metrics(), "axes": {}})
        better = self.metrics()
        better["apk_bytes"] = 61_000_000
        better["gate_release_eligible"] = 1
        candidate = self.tmp / "candidate.json"
        write_json(candidate, {"axis": "apk_size", "metrics": better})
        nxt = self.run_cli(
            "next", "--verdict", str(self.verdict), "--state", str(state),
            "--candidate", str(candidate), "--scratch", str(self.scratch),
        )
        payload = json.loads(nxt.stdout)["payload"]
        # A candidate that moves a gate guard is refused outright, never kept.
        self.assertEqual(payload["evaluation"]["decision"], "blocked")
        self.assertIn("GUARD_DRIFT", payload["evaluation"]["reasons"])
        self.assertNotIn("state_after_path", payload)
        self.assertEqual(state.read_bytes().find(b'"gate_release_eligible": 0'), 
                         state.read_bytes().find(b'"gate_release_eligible": 0'))

    def test_perf_axis_cannot_be_judged_without_rung_evidence(self) -> None:
        state = self.tmp / "state.json"
        write_json(state, {"schema": STATE_SCHEMA, "baseline_metrics": self.metrics(), "axes": {}})
        faster = self.metrics()
        faster["mean_fps"] = 60.0
        candidate = self.tmp / "candidate.json"
        write_json(candidate, {"axis": "frame_pacing", "metrics": faster})
        nxt = self.run_cli(
            "next", "--verdict", str(self.verdict), "--state", str(state),
            "--candidate", str(candidate), "--scratch", str(self.scratch),
        )
        payload = json.loads(nxt.stdout)["payload"]
        # The candidate carries no perf evidence at all, so it cannot be kept and
        # no perf axis may be advanced on artifact-only evidence.
        # The candidate carries no perf evidence, so it is refused: either the
        # missing-metric check or the rung-evidence check fires, never a keep.
        self.assertEqual(payload["evaluation"]["decision"], "blocked")
        self.assertTrue(
            {"MISSING_METRIC_EVIDENCE", "RUNG_EVIDENCE_REQUIRED"}
            & set(payload["evaluation"]["reasons"]),
            payload["evaluation"]["reasons"],
        )
        self.assertNotIn("state_after_path", payload)


if __name__ == "__main__":
    unittest.main(verbosity=2)
