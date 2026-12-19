"""Deterministic first-test selection never proposes destructive actions."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "agent/triage.py"
spec = importlib.util.spec_from_file_location("triage", SCRIPT)
triage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(triage)


class TriageTest(unittest.TestCase):
    def test_stale_video_checks_power_without_claiming_target_failure(self):
        result = triage.recommend({"video_health": {"ok": False, "last_frame_age_s": None},
                                   "power": {"state": "unknown"}})
        self.assertEqual(result["hypotheses"][0]["cause"], "no_signal_capture")
        self.assertEqual(result["next_test"]["id"], "check_power_state")
        self.assertEqual(result["next_test"]["method"], "GET")
        self.assertEqual(result["automatic_actions"], [])
        self.assertFalse(result["destructive_actions_enabled"])

    def test_memory_finding_prefers_live_sel_then_local_edac(self):
        observation = {"video_health": {"ok": True},
                       "memory_finding": {"confidence": 0.8, "evidence": ["edac: corrected=7"]}}
        result = triage.recommend(observation)
        self.assertEqual(result["next_test"]["id"], "collect_edac")
        observation["bmc_health"] = {"reachable": True, "stale": False}
        self.assertEqual(triage.recommend(observation)["next_test"]["id"], "read_bmc_events")
        observation["bmc_health"]["stale"] = True
        self.assertEqual(triage.recommend(observation)["next_test"]["id"], "collect_edac")

    def test_power_off_and_unknown_do_not_jump_to_cmos(self):
        for observation in ({"power": {"state": "off"}}, {}):
            result = triage.recommend(observation)
            self.assertEqual(result["next_test"]["id"], "check_power_state")
            self.assertNotIn("cmos", json.dumps(result))

    def test_shared_cases_match_the_console_rules(self):
        # web/triage_rules.js is checked against the same file by the frontend tests.
        fixture = json.loads((SCRIPT.parent / "triage-cases.json").read_text())
        cases = fixture["cases"]
        self.assertEqual(triage.TESTS, fixture["catalog"])
        self.assertEqual({case["next_test"] for case in cases}, set(triage.TESTS))
        self.assertEqual(len({case["name"] for case in cases}), len(cases))
        for case in cases:
            with self.subTest(case["name"]):
                result = triage.recommend(case["observation"])
                self.assertEqual([h["cause"] for h in result["hypotheses"]], case["causes"])
                evidence = result["hypotheses"][0]["evidence"]
                if case["evidence_prefix"] is None:
                    self.assertEqual(evidence, [])
                else:
                    self.assertTrue(evidence[0].startswith(case["evidence_prefix"]))
                first = case["next_test"]
                self.assertIn(first, fixture["catalog"])
                self.assertEqual(result["next_test"], {"id": first, **fixture["catalog"][first],
                                                       "approval_required": False})
                self.assertEqual(result["automatic_actions"], [])
                self.assertFalse(result["destructive_actions_enabled"])

    def test_cli_reads_a_piped_observation(self):
        result = subprocess.run([sys.executable, str(SCRIPT), "-"], text=True, capture_output=True, timeout=5,
                                input=json.dumps({"power": {"state": "off", "source": "gpio_led"}}))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["hypotheses"][0]["cause"], "power_path")
        result = subprocess.run([sys.executable, str(SCRIPT), "-"], text=True, capture_output=True, timeout=5,
                                input="not json")
        self.assertEqual(result.returncode, 1)

    def test_fixture_cli_and_malformed_input(self):
        fixture = SCRIPT.parent / "example-observation.json"
        result = subprocess.run([sys.executable, str(SCRIPT), str(fixture)],
                                text=True, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["state"], "triage")
        with self.assertRaises(triage.TriageError):
            triage.recommend({"power": "off"})


if __name__ == "__main__":
    unittest.main()
