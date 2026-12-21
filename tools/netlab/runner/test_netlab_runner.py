import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ps3apk_cli import scratch_dir  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_netlab  # noqa: E402


class ConformanceValidationTests(unittest.TestCase):
    def base_report(self, title: str) -> dict:
        return {
            "title": title,
            "official_backend_contacted": False,
            "live_claim": False,
            "rcpn_compatible": False,
            "replacement_server_evidence": "source_only" if title == "mw2" else "not_available",
            "stages": {
                "transport": "pass",
                "endpoint_reachability": "local_fixture_only",
                "auth_login": "not_tested",
                "lobby": "not_tested",
                "matchmaking": "not_tested",
                "joined_match": "not_tested",
                "peer_play": "not_tested",
            },
        }

    def test_valid_mw2_and_bo1_reports_pass(self):
        self.assertEqual(run_netlab.validate_conformance(self.base_report("mw2"), "mw2"), [])
        self.assertEqual(run_netlab.validate_conformance(self.base_report("bo1"), "bo1"), [])

    def test_reachability_cannot_claim_live_or_auth_stage(self):
        report = self.base_report("mw2")
        report["live_claim"] = True
        self.assertTrue(run_netlab.validate_conformance(report, "mw2"))

        report = self.base_report("mw2")
        report["official_backend_contacted"] = True
        self.assertTrue(run_netlab.validate_conformance(report, "mw2"))

        report = self.base_report("mw2")
        report["stages"]["auth_login"] = "pass"
        self.assertTrue(run_netlab.validate_conformance(report, "mw2"))

        report = self.base_report("bo1")
        report["stages"]["joined_match"] = "pass"
        self.assertTrue(run_netlab.validate_conformance(report, "bo1"))

    def test_bo1_cannot_claim_custom_server_and_mw2_only_source(self):
        report = self.base_report("bo1")
        report["replacement_server_evidence"] = "working"
        self.assertTrue(run_netlab.validate_conformance(report, "bo1"))

        report = self.base_report("mw2")
        report["replacement_server_evidence"] = "working"
        self.assertTrue(run_netlab.validate_conformance(report, "mw2"))

    def test_title_mismatch_rejected(self):
        self.assertTrue(run_netlab.validate_conformance(self.base_report("bo1"), "mw2"))


class GateEventsTests(unittest.TestCase):
    def test_schema_and_sensitive_field_guard(self):
        with tempfile.TemporaryDirectory(dir=scratch_dir("tests")) as tmp:
            path = Path(tmp) / "gate_events.jsonl"
            events = run_netlab.GateEvents(path, "sess", "client")
            events.emit("net", scope="local_fixture", status="pass")
            record = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(set(record), {"t_mono_ns", "session_id", "client_id", "event", "fields"})
            self.assertEqual(record["event"], "net")
            self.assertIsInstance(record["t_mono_ns"], int)

            with self.assertRaises(ValueError):
                events.emit("net", password="hidden")
            with self.assertRaises(ValueError):
                events.emit("net", console_id_hash="x")
            with self.assertRaises(ValueError):
                events.emit("not_an_event", x=1)


if __name__ == "__main__":
    unittest.main()
