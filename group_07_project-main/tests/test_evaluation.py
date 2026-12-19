"""Fault-run scoring and rejection of fabricated or malformed input shapes."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "evaluation/score.py"
spec = importlib.util.spec_from_file_location("evaluation_score", SCRIPT)
evaluation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evaluation)


def run(scenario, start, end, first, mode="hardware"):
    return {"scenario_id": scenario, "mode": mode, "fault_injected_at": start,
            "recovered_at": end, "expected_first_tests": ["collect_edac", "read_bmc_events"],
            "agent_first_test": first, "evidence": ["audit/actions.jsonl:line-10"]}


class EvaluationTest(unittest.TestCase):
    def test_review_separates_fault_classes_and_evidence_types(self):
        case = dict(run("a", "2026-11-15T12:00:00Z", "2026-11-15T12:00:10Z", "collect_edac"), fault="hung_os")
        repeat = dict(case, scenario_id="b", fault="Hung-OS")
        replay = dict(case, scenario_id="c", mode="replay", fault="wont_boot")
        incomplete = {"scenario_id": "d", "reasons": ["aborted"]}
        report = evaluation.score({"runs": [case, repeat, replay], "incomplete": [incomplete]})
        self.assertTrue(report["summary"]["minimum_hardware_runs_recorded"])
        review = report["review"]
        self.assertEqual(review["hardware"]["fault_classes"], ["hung_os"])
        self.assertEqual(review["hardware"]["run_count"], 2)
        self.assertEqual(review["replay"]["fault_classes"], ["wont_boot"])
        self.assertEqual(review["incomplete"], [incomplete])
        self.assertEqual(review["hardware_cases_awaiting_review"], ["a", "b"])
        self.assertEqual(review["hardware"]["cases"][0]["evidence"], case["evidence"])
        self.assertEqual(evaluation.score({"runs": [case, replay]})["review"]["hardware"]["distinct_fault_count"], 1)
        second = dict(replay, mode="hardware", agent_first_test=None)
        result = evaluation.score({"runs": [case, second]})["review"]
        self.assertEqual(result["hardware"]["distinct_fault_count"], 2)
        self.assertEqual(result["human_review_count_pending"], 2)
        self.assertEqual(result["hardware"]["first_test_coverage"], 0.5)
        self.assertEqual(result["hardware"]["accuracy_among_comparable"], 1)
        self.assertIsNone(result["hardware"]["cases"][1]["accepted"])

    def test_review_excludes_unknown_ids_from_comparisons(self):
        from unittest.mock import patch
        case = run("a", "2026-11-15T12:00:00Z", "2026-11-15T12:00:10Z", "check_power_state")
        unknown = dict(case, scenario_id="b", expected_first_tests=["unknown"], agent_first_test="unknown")
        result = evaluation.score({"runs": [case, unknown]})["review"]["hardware"]
        self.assertEqual(result["distinct_fault_count"], 0)
        self.assertEqual(result["observed_count"], 2)
        self.assertEqual(result["comparable_coverage"], 0.5)
        self.assertEqual(result["accepted_count"], 0)
        self.assertEqual(result["accuracy_among_comparable"], 0)
        self.assertEqual(result["cases"][1]["unrecognized_test_ids"], ["unknown"])
        self.assertIsNone(result["cases"][1]["accepted"])
        with patch.object(evaluation, "known_test_ids", return_value=None):
            review = evaluation.score({"runs": [case]})["review"]
        self.assertFalse(review["catalog_available"])
        self.assertEqual(review["hardware"]["comparable_count"], 0)
        self.assertIsNone(review["hardware"]["accuracy_among_comparable"])

    def test_two_hardware_faults_and_first_test_rate(self):
        report = evaluation.score({"runs": [
            run("memory-fault", "2026-11-15T12:00:00Z", "2026-11-15T12:04:30Z", "collect_edac"),
            run("boot-fault", "2026-11-15T13:00:00Z", "2026-11-15T13:02:00Z", "check_power_state"),
        ]})
        self.assertEqual(report["summary"]["hardware_median_time_to_recovery_s"], 195)
        self.assertEqual(report["summary"]["unrecognized_test_ids"], [])
        self.assertEqual([item["time_to_recovery_s"] for item in report["runs"]], [270, 120])
        self.assertEqual(report["summary"]["agent_first_test_correct_rate"], 0.5)
        self.assertTrue(report["summary"]["minimum_hardware_runs_recorded"])
        self.assertTrue(report["summary"]["agent_first_tests_recorded_for_hardware"])

    def test_replay_and_missing_agent_result_do_not_claim_hardware_metrics(self):
        report = evaluation.score({"runs": [run("replay", "2026-11-15T12:00:00Z",
                                                   "2026-11-15T12:00:10Z", None, "replay")]})
        self.assertFalse(report["summary"]["minimum_hardware_runs_recorded"])
        self.assertIsNone(report["summary"]["agent_first_test_correct_rate"])
        self.assertIsNone(report["summary"]["hardware_median_time_to_recovery_s"])

    def test_ids_outside_the_agent_catalog_are_reported_not_hidden(self):
        record = run("typo", "2026-11-15T12:00:00Z", "2026-11-15T12:01:00Z", "read-edac")
        record["expected_first_tests"] = ["collect_edac", "read-sel"]
        report = evaluation.score({"runs": [record]})
        self.assertEqual(report["summary"]["unrecognized_test_ids"], ["read-edac", "read-sel"])
        self.assertFalse(report["runs"][0]["first_test_correct"])
        example = json.loads((SCRIPT.parent / "example.json").read_text())
        self.assertEqual(evaluation.score(example)["summary"]["unrecognized_test_ids"], [])

    def test_invalid_timestamps_duplicate_ids_and_missing_evidence(self):
        base = run("fault", "2026-11-15T12:00:00Z", "2026-11-15T12:04:30Z", "collect_edac")
        with self.assertRaises(evaluation.EvaluationError):
            evaluation.score({"runs": [base, base]})
        base["recovered_at"] = "2026-11-15T11:59:59Z"
        with self.assertRaises(evaluation.EvaluationError):
            evaluation.score({"runs": [base]})
        base["recovered_at"] = "2026-11-15T12:04:30Z"
        base["evidence"] = []
        with self.assertRaises(evaluation.EvaluationError):
            evaluation.score({"runs": [base]})

    def test_stage_times_give_intervals_and_incomplete_runs_are_reported(self):
        record = run("hung-os", "2026-11-15T12:00:00Z", "2026-11-15T12:06:00Z", "check_power_state")
        record.update(detected_at="2026-11-15T12:01:00Z", approved_at="2026-11-15T12:02:30Z",
                      action_at="2026-11-15T12:02:31Z", outcome="recovered")
        unrecovered = {"scenario_id": "hung-os-2", "reasons": ["not recovered (outcome not_recovered)"]}
        report = evaluation.score({"runs": [record], "incomplete": [unrecovered]})
        self.assertEqual(report["runs"][0]["intervals_s"], {"detection_s": 60, "approval_s": 90, "action_s": 1,
                                                             "verification_s": 209})
        self.assertEqual(report["runs"][0]["outcome"], "recovered")
        self.assertEqual(report["summary"]["incomplete_run_count"], 1)
        self.assertEqual(report["summary"]["incomplete_runs"], [unrecovered])
        self.assertEqual(report["summary"]["run_count"], 1)
        self.assertNotIn("intervals_s", evaluation.score({"runs": [run(
            "plain", "2026-11-15T12:00:00Z", "2026-11-15T12:01:00Z", None)]})["runs"][0])
        for field, value in (("approved_at", "2026-11-15T12:00:30Z"), ("detected_at", "2026-11-15T12:07:00Z")):
            with self.assertRaises(evaluation.EvaluationError):
                evaluation.score({"runs": [dict(record, **{field: value})]})
        for bad in ({"scenario_id": "x"}, {"scenario_id": "hung-os", "reasons": ["dup"]}, "x"):
            with self.assertRaises(evaluation.EvaluationError):
                evaluation.score({"runs": [record], "incomplete": [bad]})

    def test_partial_stages_still_have_to_be_chronological(self):
        record = run("boot", "2026-11-15T12:00:00Z", "2026-11-15T12:05:00Z", None)
        record.update(detected_at="2026-11-15T12:02:00Z", action_at="2026-11-15T12:01:00Z")
        with self.assertRaisesRegex(evaluation.EvaluationError, "action_at.*detected_at"):
            evaluation.score_run(record)
        record["action_at"] = record["detected_at"]
        self.assertEqual(evaluation.score_run(record)["intervals_s"],
                         {"detection_s": 120, "verification_s": 180})

    def test_mixed_accuracy_excludes_missing_answers_and_keeps_modes_separate(self):
        record = run("live", "2026-11-15T12:00:00Z", "2026-11-15T12:01:00Z", "check_power_state")
        replay = dict(record, mode="replay", scenario_id="mock", agent_first_test="collect_edac")
        missing = dict(replay, scenario_id="skip", agent_first_test=None)
        summary = evaluation.score({"runs": [record, replay, missing]})["summary"]
        self.assertEqual(summary["agent_first_test_correct_rate"], 0)
        self.assertEqual(summary["replay_agent_first_test_correct_rate"], 1)
        self.assertEqual(summary["replay_run_count"], 2)
        self.assertEqual(summary["hardware_first_test_count"], 1)
        self.assertEqual(summary["replay_first_test_count"], 1)
        self.assertFalse(summary["minimum_hardware_runs_recorded"])

    def test_wont_boot_replay_is_scorable_and_cannot_count_as_hardware(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "replay.json"
            command = [sys.executable, str(SCRIPT.with_name("replay_boot.py")), "--output", str(path)]
            result = subprocess.run(command, capture_output=True, text=True, timeout=5, check=True)
            report = json.loads(result.stdout)
            self.assertEqual(report, evaluation.score(json.loads(path.read_text())))
            self.assertEqual(report["summary"]["hardware_run_count"], 0)
            self.assertIsNone(report["summary"]["agent_first_test_correct_rate"])
            self.assertEqual(report["summary"]["replay_agent_first_test_correct_rate"], 1)
            self.assertEqual(report["runs"][0]["time_to_recovery_s"], 90)
            self.assertNotEqual(subprocess.run(command, capture_output=True, timeout=5).returncode, 0)

    def test_realistic_boot_traces_use_triage_and_only_fresh_os_evidence(self):
        from unittest.mock import patch
        with patch.object(sys, "path", [str(SCRIPT.parent), *sys.path]):
            import replay_boot
        for name, trace in replay_boot.TRACES.items():
            with self.subTest(name=name), patch.object(replay_boot.triage, "recommend",
                                                       wraps=replay_boot.triage.recommend) as recommend:
                document = replay_boot.replay(trace, name)
                self.assertEqual(recommend.call_count, len(trace))
                report = evaluation.score(document)
                self.assertEqual(report["summary"]["hardware_run_count"], 0)
                if name in ("baseline", "healthy"):
                    row, = report["runs"]
                    self.assertEqual(row["mode"], "replay")
                    self.assertEqual(row["time_to_recovery_s"], 90)
                    self.assertEqual(row["agent_first_test"], "read_bmc_events")
                    self.assertEqual(row["intervals_s"]["detection_s"], 5)
                else:
                    self.assertEqual(report["runs"], [])
                    item, = document["incomplete"]
                    self.assertEqual(item["record"]["mode"], "replay")
                    self.assertNotIn("recovered_at", item["record"])
                    if name in ("blank", "unrelated", "stale-error"):
                        self.assertNotIn("detected_at", item["record"])
                        self.assertEqual(document["replay_trace"][0]["cause"], "unknown")
                    else:
                        self.assertEqual(item["record"]["agent_first_test"], "read_bmc_events")
        with self.assertRaisesRegex(ValueError, "increasing"):
            replay_boot.replay([replay_boot.TRACE[1], replay_boot.TRACE[0]])
        with self.assertRaisesRegex(ValueError, "boolean"):
            replay_boot.replay([(*replay_boot.TRACE[0], "false")])

    def test_replay_requires_detection_then_an_os_banner(self):
        import unittest.mock
        with unittest.mock.patch.object(sys, "path", [str(SCRIPT.parent), *sys.path]):
            import replay_boot
            record = replay_boot.replay()["runs"][0]
            self.assertEqual(record["triage"]["hypotheses"][0]["cause"], "boot_device")
            self.assertEqual(record["agent_first_test"], "read_bmc_events")
            without_screen = dict(record["observation"])
            del without_screen["screen"]
            fallback = replay_boot.triage.recommend(without_screen)
            self.assertNotIn(fallback["next_test"]["id"], record["expected_first_tests"])
            for invalid in ("false", "true", 0, 1, None):
                with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "boolean"):
                    replay_boot.replay([replay_boot.TRACE[0], ("2026-12-01T12:00:12Z", "login:", invalid)])
            for trace in (replay_boot.TRACE[:-1], replay_boot.TRACE[1:]):
                report = evaluation.score(replay_boot.replay(trace))
                self.assertEqual(report["summary"]["incomplete_run_count"], 1)
                self.assertEqual(report["runs"], [])
            with unittest.mock.patch.object(replay_boot.triage, "recommend",
                                            return_value=fallback):
                report = evaluation.score(replay_boot.replay())
                self.assertFalse(report["runs"][0]["first_test_correct"])

    def test_cli_never_overwrites_existing_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = root / "runs.json"
            output_path = root / "report.json"
            input_path.write_text(json.dumps({"runs": []}))
            output_path.write_text("keep")
            result = subprocess.run([sys.executable, str(SCRIPT), str(input_path), "--output", str(output_path)],
                                    capture_output=True, text=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(output_path.read_text(), "keep")


if __name__ == "__main__":
    unittest.main()
