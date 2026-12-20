#!/usr/bin/env python3
"""Tests for tools/netlab/titles/{mw2,bo1}.json title profiles."""

from __future__ import annotations

import copy
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import conformance  # noqa: E402

TITLES_DIR = Path(__file__).resolve().parent
MW2_PATH = TITLES_DIR / "mw2.json"
BO1_PATH = TITLES_DIR / "bo1.json"
STAGES = ("auth_login", "lobby", "matchmaking", "joined_match", "peer_play")


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def flatten_ports(profile: dict, proto: str) -> set[int]:
    result: set[int] = set()
    for entry in profile["ports"][proto]:
        result.update(entry["ports"])
    return result


def collect_strings_outside_endpoints(profile: dict) -> list[str]:
    strings: list[str] = []

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "official_endpoints":
                    continue
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, str):
            strings.append(node)

    walk(profile)
    return strings


class TestTitleProfiles(unittest.TestCase):
    def test_mw2_profile_evidence_and_fields(self) -> None:
        profile = load(MW2_PATH)
        errors, checks = conformance.validate_profile(profile, "mw2")
        self.assertEqual(errors, [])
        self.assertTrue(checks["valid"])

        self.assertEqual(profile["title_id"], "mw2")
        self.assertEqual(profile["platform"], "PS3")
        self.assertEqual(profile["title_update"]["online_baseline"], "v01.14")
        self.assertEqual(profile["title_update"]["evidence"], "SOURCE")

        rpcn = profile["rpcn_compatibility"]
        self.assertIs(rpcn["compatible"], False)
        self.assertIs(rpcn["connects"], False)
        self.assertIs(rpcn["create_join_lobbies"], False)
        self.assertIs(rpcn["match_with_others"], False)
        self.assertIs(rpcn["online_features_working"], False)
        self.assertEqual(rpcn["requires_custom_servers"], "not_available")
        self.assertIn("No | No | No | No | Not available", rpcn["row"])

        self.assertEqual(profile["replacement_server"], "source_only")
        replacement = profile["replacement_server_details"]
        self.assertEqual(replacement["status"], "source_only")
        self.assertEqual(profile["replacement_server_evidence"], "source_only")
        self.assertEqual(replacement["evidence"], "SOURCE")
        self.assertEqual(replacement["project"], "elliot1377/mw2-ps3-server")
        self.assertIs(replacement["implemented"], False)
        self.assertIs(replacement["validated"], False)
        self.assertIs(replacement["full_match_verified"], False)
        self.assertEqual(replacement["security_caveat"]["ticket_signature_validation"], "unverified")
        self.assertEqual(replacement["security_caveat"]["open_issues"], [1, 2])

        endpoints = {ep["hostname"]: ep for ep in profile["official_endpoints"]}
        self.assertEqual(
            set(endpoints),
            {"mw2-ps3-auth.mmp3.demonware.net", "mw2-ps3-lsg.live.mmp3.demonware.net"},
        )
        for endpoint in endpoints.values():
            self.assertEqual(endpoint["status"], "informational")
            self.assertEqual(endpoint["evidence"], "MEASURED")
            self.assertIn("2026-12-20", endpoint["measured_at"])
            self.assertIs(endpoint["listener_only"], True)
            self.assertIs(endpoint["reachability_only"], True)
            self.assertEqual(endpoint["tcp_3074"], "open")
            self.assertIn("not evidence", endpoint["proof_boundary"].lower())
            self.assertEqual(set(endpoint["does_not_represent"]), set(STAGES))
            self.assertIn("static_metadata_only", endpoint["hostname_usage"])
            self.assertIn("never_resolve_or_connect", endpoint["hostname_usage"])

        self.assertEqual(flatten_ports(profile, "tcp"), {3074, 3478, 3479, 3480, 5223, 8080})
        self.assertEqual(flatten_ports(profile, "udp"), {3074, 3075, 3478, 3479, 3658})
        for proto in ("tcp", "udp"):
            for entry in profile["ports"][proto]:
                self.assertIn(entry["evidence"], {"SOURCE", "MEASURED"})
                self.assertTrue(entry["source"])
                self.assertEqual(conformance.expand_port_range(entry["range"]), set(entry["ports"]))
        measured_tcp = [
            e for e in profile["ports"]["tcp"] if e["evidence"] == "MEASURED" and 3074 in e["ports"]
        ]
        self.assertEqual(len(measured_tcp), 1)
        self.assertIn("listener reachability only", measured_tcp[0]["notes"].lower())
        self.assertIn("does not represent authentication", measured_tcp[0]["notes"].lower())
        for entry in profile["ports"]["udp"]:
            self.assertEqual(entry["evidence"], "SOURCE")
        claims = profile["evidence_policy"]["observed_claims"]
        self.assertEqual(set(claims), set(STAGES))
        for stage in STAGES:
            self.assertEqual(claims[stage], "not_tested")
        self.assertEqual(conformance._scan_sensitive_and_claims(profile), [])
        outside = collect_strings_outside_endpoints(profile)
        for host in endpoints:
            self.assertFalse(any(host in text for text in outside), host)

    def test_bo1_profile_evidence_and_fields(self) -> None:
        profile = load(BO1_PATH)
        errors, checks = conformance.validate_profile(profile, "bo1")
        self.assertEqual(errors, [])
        self.assertTrue(checks["valid"])

        self.assertEqual(profile["title_id"], "bo1")
        self.assertEqual(profile["platform"], "PS3")
        self.assertEqual(profile["title_update"]["latest_tu"], "1.13")
        self.assertEqual(profile["title_update"]["evidence"], "SOURCE")
        self.assertIn("no map packs", profile["title_update"]["online_baseline"].lower())

        rpcn = profile["rpcn_compatibility"]
        self.assertIs(rpcn["compatible"], False)
        self.assertIs(rpcn["connects"], False)
        self.assertIs(rpcn["create_join_lobbies"], False)
        self.assertIs(rpcn["match_with_others"], False)
        self.assertIs(rpcn["online_features_working"], False)
        self.assertEqual(rpcn["requires_custom_servers"], "not_available")
        self.assertIn("No | No | No | No | Not available", rpcn["row"])

        self.assertEqual(profile["custom_server"], "not_available")
        custom = profile["custom_server_details"]
        self.assertEqual(custom["status"], "not_available")
        self.assertIs(custom["available"], False)
        self.assertIs(custom["implemented"], False)
        self.assertIs(custom["validated"], False)
        self.assertEqual(profile["replacement_server_evidence"], "not_available")
        self.assertNotIn("replacement_server", profile)

        endpoints = {ep["hostname"]: ep for ep in profile["official_endpoints"]}
        self.assertEqual(
            set(endpoints),
            {"cod7-ps3-auth.prod.demonware.net", "cod7-ps3-lobby.prod.demonware.net"},
        )
        for endpoint in endpoints.values():
            self.assertEqual(endpoint["status"], "informational")
            self.assertEqual(endpoint["evidence"], "MEASURED")
            self.assertIn("2026-12-20", endpoint["measured_at"])
            self.assertIs(endpoint["listener_only"], True)
            self.assertIs(endpoint["reachability_only"], True)
            self.assertEqual(endpoint["tcp_3074"], "open")
            self.assertEqual(endpoint["tcp_443"], "timeout_inconclusive")
            self.assertIn("not evidence of service death", endpoint["timeout_interpretation"].lower())
            self.assertIn("not evidence", endpoint["proof_boundary"].lower())
            self.assertEqual(set(endpoint["does_not_represent"]), set(STAGES))
            self.assertIn("static_metadata_only", endpoint["hostname_usage"])
            self.assertIn("never_resolve_or_connect", endpoint["hostname_usage"])

        self.assertEqual(flatten_ports(profile, "tcp"), {80, 81, 443, 3074, 5223})
        self.assertEqual(flatten_ports(profile, "udp"), {81, 3074, 3075, 3478, 3658})
        for proto in ("tcp", "udp"):
            for entry in profile["ports"][proto]:
                self.assertIn(entry["evidence"], {"SOURCE", "MEASURED"})
                self.assertTrue(entry["source"])
                self.assertEqual(conformance.expand_port_range(entry["range"]), set(entry["ports"]))
        measured_tcp = [
            e for e in profile["ports"]["tcp"] if e["evidence"] == "MEASURED" and 3074 in e["ports"]
        ]
        self.assertEqual(len(measured_tcp), 1)
        self.assertIn("listener reachability only", measured_tcp[0]["notes"].lower())
        self.assertIn("not evidence of service death", measured_tcp[0]["notes"].lower())
        timeout_entries = [
            e
            for e in profile["ports"]["tcp"] + profile["ports"]["udp"]
            if "443" in e["range"] or "3478" in e["range"]
        ]
        self.assertTrue(timeout_entries)
        for entry in timeout_entries:
            self.assertIn("not evidence of service death", entry["notes"].lower())
        for entry in profile["ports"]["udp"]:
            self.assertEqual(entry["evidence"], "SOURCE")
        claims = profile["evidence_policy"]["observed_claims"]
        self.assertEqual(set(claims), set(STAGES))
        for stage in STAGES:
            self.assertEqual(claims[stage], "not_tested")
        self.assertEqual(conformance._scan_sensitive_and_claims(profile), [])

    def test_raw_profiles_have_no_sensitive_values(self) -> None:
        pattern = re.compile(
            r"(?i)\b(?:password|passwd|secret|credentials?|console[_ -]?id|idps|psid|xuid|npid|email)\b"
        )
        for path in (MW2_PATH, BO1_PATH):
            text = path.read_text(encoding="utf-8")
            json.loads(text)
            self.assertIsNone(pattern.search(text), path.name)
            self.assertNotIn("http://", text)
            self.assertNotIn("https://", text)

    def test_profile_validation_rejects_mutated_claims(self) -> None:
        bo1 = load(BO1_PATH)
        mutated = copy.deepcopy(bo1)
        mutated["custom_server"] = "available"
        mutated["custom_server_details"]["status"] = "available"
        mutated["custom_server_details"]["available"] = True
        errors, _checks = conformance.validate_profile(mutated, "bo1")
        self.assertTrue(errors)

        mutated = copy.deepcopy(bo1)
        mutated["rpcn_compatibility"]["compatible"] = True
        errors, _checks = conformance.validate_profile(mutated, "bo1")
        self.assertTrue(errors)

        mutated = copy.deepcopy(bo1)
        mutated["official_endpoints"][0]["status"] = "auth_verified"
        errors, _checks = conformance.validate_profile(mutated, "bo1")
        self.assertTrue(errors)

        mutated = copy.deepcopy(bo1)
        mutated["evidence_policy"]["observed_claims"]["auth_login"] = "passed"
        errors, _checks = conformance.validate_profile(mutated, "bo1")
        self.assertTrue(errors)

        mutated = copy.deepcopy(bo1)
        mutated["replacement_server_evidence"] = "validated"
        errors, _checks = conformance.validate_profile(mutated, "bo1")
        self.assertTrue(errors)

        mutated = copy.deepcopy(bo1)
        mutated["official_endpoints"][0]["tcp_443"] = "open"
        mutated["official_endpoints"][0]["timeout_interpretation"] = "server is dead"
        errors, _checks = conformance.validate_profile(mutated, "bo1")
        self.assertTrue(errors)

        mutated = copy.deepcopy(bo1)
        mutated["ports"]["udp"] = [e for e in mutated["ports"]["udp"] if 3658 not in e["ports"]]
        errors, _checks = conformance.validate_profile(mutated, "bo1")
        self.assertTrue(errors)

        mutated = copy.deepcopy(bo1)
        mutated["ports"]["tcp"][0]["evidence"] = "INFERENCE"
        errors, _checks = conformance.validate_profile(mutated, "bo1")
        self.assertTrue(errors)

        mw2 = load(MW2_PATH)
        mutated = copy.deepcopy(mw2)
        mutated["replacement_server"] = "implemented"
        mutated["replacement_server_details"]["status"] = "implemented"
        errors, _checks = conformance.validate_profile(mutated, "mw2")
        self.assertTrue(errors)

        mutated = copy.deepcopy(mw2)
        mutated["replacement_server_details"]["security_caveat"]["ticket_signature_validation"] = "verified"
        errors, _checks = conformance.validate_profile(mutated, "mw2")
        self.assertTrue(errors)

        mutated = copy.deepcopy(mw2)
        mutated["credentials"] = {"console_id": "should-fail"}
        errors, _checks = conformance.validate_profile(mutated, "mw2")
        self.assertTrue(errors)

        # The unmutated originals remain valid.
        self.assertEqual(conformance.validate_profile(mw2, "mw2")[0], [])
        self.assertEqual(conformance.validate_profile(bo1, "bo1")[0], [])


if __name__ == "__main__":
    unittest.main()
