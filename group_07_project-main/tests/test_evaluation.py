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

    def test_operator_baseline_does_not_distort_m8_agent_trial_coverage(self):
        baseline = run("operator-baseline", "2026-11-15T11:00:00Z", "2026-11-15T11:05:00Z", None)
        baseline["cohort"] = "operator"
        first = run("agent-a", "2026-11-15T12:00:00Z", "2026-11-15T12:04:30Z", "collect_edac")
        second = run("agent-b", "2026-11-15T13:00:00Z", "2026-11-15T13:02:00Z", "check_power_state")
        report = evaluation.score({"runs": [baseline, first, second]})
        self.assertEqual(report["summary"]["hardware_run_count"], 2)
        self.assertEqual(report["summary"]["operator_baseline_count"], 1)
        self.assertTrue(report["summary"]["minimum_hardware_runs_recorded"])
        self.assertTrue(report["summary"]["agent_first_tests_recorded_for_hardware"])
        self.assertEqual(report["review"]["hardware_cases_awaiting_review"], ["agent-a", "agent-b"])
        self.assertEqual(report["review"]["hardware"]["run_count"], 2)
        self.assertEqual(report["wider_evaluation"]["cohorts"]["hardware"]["operator"]["run_count"], 1)

    def test_replay_and_missing_agent_result_do_not_claim_hardware_metrics(self):
        report = evaluation.score({"runs": [run("replay", "2026-11-15T12:00:00Z",
                                                   "2026-11-15T12:00:10Z", None, "replay")]})
        self.assertFalse(report["summary"]["minimum_hardware_runs_recorded"])
        self.assertIsNone(report["summary"]["agent_first_test_correct_rate"])
        self.assertIsNone(report["summary"]["hardware_median_time_to_recovery_s"])

    def test_ids_outside_the_agent_catalog_are_reported_not_hidden(self):
        record = run("typo", "2026-11-15T12:00:00Z", "2026-11-15T12:01:00Z", "read-edac")
        record["expected_first_tests"] = ["collect_edac", "read-sel"]
        record["operator_first_test"] = "operator-typo"
        report = evaluation.score({"runs": [record]})
        self.assertEqual(report["summary"]["unrecognized_test_ids"], ["operator-typo", "read-edac", "read-sel"])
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

    def wider_run(self, scenario, cohort, key, start_minute, end_minute, **extra):
        start = f"2026-11-15T12:{start_minute:02d}:00Z"
        end = f"2026-11-15T12:{end_minute:02d}:00Z"
        first = extra.pop("agent_first_test", "read_bmc_events")
        row = run(scenario, start, end, first)
        row.update({"cohort": cohort, "scenario_key": key, "environment": "x9-lab",
                    "outcome_criterion": "service-restored", "verified_resolution": True,
                    "boot_mode": "ram", "link": "ethernet"})
        row.update(extra)
        return row

    def test_wider_evaluation_matches_one_pair_and_keeps_unpaired_visible(self):
        operator = self.wider_run("operator-case", "operator", "hung-os-case", 0, 4,
                                  agent_first_test=None, operator_first_test="read_bmc_events",
                                  detected_at="2026-11-15T12:00:10Z",
                                  approved_at="2026-11-15T12:01:10Z",
                                  action_at="2026-11-15T12:02:10Z",
                                  evidence=["notes/operator.md"])
        agent = self.wider_run("agent-case", "agent_assisted", "hung-os-case", 10, 11,
                               detected_at="2026-11-15T12:10:05Z",
                               action_at="2026-11-15T12:10:20Z",
                               evidence=["audit/agent.jsonl:1"])
        missing_baseline = self.wider_run("agent-only", "agent_unassisted", "boot-case", 20, 21)
        replay = self.wider_run("replay-case", "agent_unassisted", "hung-os-case", 30, 31, mode="replay")
        incomplete = {"scenario_id": "stopped-case", "reasons": ["aborted"]}
        report = evaluation.score({"runs": [operator, agent, missing_baseline, replay],
                                   "incomplete": [incomplete]})
        wider = report["wider_evaluation"]
        comparison = wider["matched_operator_agent_comparison"]
        self.assertEqual(comparison["status"], "available")
        self.assertEqual(comparison["matched_pair_count"], 1)
        pair = comparison["pairs"][0]
        self.assertEqual(pair["agent_minus_operator_time_to_recovery_s"], -180)
        self.assertEqual(pair["phases"]["detection_s"]["agent_minus_operator_s"], -5)
        self.assertNotIn("approval_s", pair["phases"])
        self.assertEqual(comparison["speedup_claim"], "not_computed")
        self.assertEqual(comparison["replay_excluded_count"], 1)
        reasons = {item["scenario_id"]: item["reason"] for item in comparison["excluded_records"]}
        self.assertEqual(reasons["agent-only"], "missing_operator_baseline")
        self.assertEqual(report["summary"]["incomplete_run_count"], 1)
        operator_cohort = wider["cohorts"]["hardware"]["operator"]
        self.assertEqual(operator_cohort["operator_first_choice"]["correct_rate"], 1)
        self.assertEqual(operator_cohort["verified_resolution"]["rate_when_recorded"], 1)
        self.assertEqual(operator_cohort["phases"]["approval_s"]["median_s"], 60)
        agent_cohort = wider["cohorts"]["hardware"]["agent_assisted"]
        self.assertEqual(agent_cohort["agent_first_choice"]["correct_rate"], 1)
        self.assertEqual(agent_cohort["phases"]["approval_s"]["missing_count"], 1)
        self.assertEqual(wider["cohorts"]["replay"]["agent_unassisted"]["run_count"], 1)
        self.assertEqual(wider["boot_mode_figures"]["values"]["ram"]["run_count"], 3)
        self.assertEqual(wider["link_figures"]["values"]["ethernet"]["run_count"], 3)
        self.assertEqual(pair["operator_evidence"], ["notes/operator.md"])
        self.assertEqual(pair["agent_evidence"], ["audit/agent.jsonl:1"])

    def test_wider_evaluation_with_zero_pairs_is_unavailable_not_zero_speedup(self):
        agent = self.wider_run("agent-only", "agent_unassisted", "boot-case", 20, 21)
        wider = evaluation.score({"runs": [agent]})["wider_evaluation"]
        comparison = wider["matched_operator_agent_comparison"]
        self.assertEqual(comparison["status"], "unavailable_no_matched_pairs")
        self.assertEqual(comparison["matched_pair_count"], 0)
        self.assertIsNone(comparison["median_agent_minus_operator_time_to_recovery_s"])
        self.assertEqual(comparison["speedup_claim"], "not_computed")
        self.assertEqual(comparison["excluded_records"][0]["reason"], "missing_operator_baseline")
        empty = evaluation.score({"runs": []})["wider_evaluation"]
        self.assertEqual(empty["matched_operator_agent_comparison"]["status"], "unavailable_no_matched_pairs")

    def test_wider_first_choice_does_not_credit_unrecognized_tests(self):
        row = self.wider_run("unknown-test", "agent_unassisted", "unknown-test", 0, 3)
        row["expected_first_tests"] = ["not-a-real-test"]
        row["agent_first_test"] = "not-a-real-test"
        report = evaluation.score({"runs": [row]})
        stats = report["wider_evaluation"]["cohorts"]["hardware"]["agent_unassisted"]["agent_first_choice"]
        self.assertEqual(stats["count"], 1)
        self.assertEqual(stats["comparable_count"], 0)
        self.assertEqual(stats["uncomparable_count"], 1)
        self.assertEqual(stats["correct_count"], 0)
        self.assertIsNone(stats["correct_rate"])

    def test_wider_comparison_rejects_mismatched_or_ambiguous_joins(self):
        operator = self.wider_run("operator-case", "operator", "case", 0, 4, agent_first_test=None)
        wrong_environment = self.wider_run("wrong-env", "agent_assisted", "case", 10, 11,
                                           environment="x10-lab")
        duplicate_agent = self.wider_run("agent-a", "agent_assisted", "case", 20, 21)
        second_agent = self.wider_run("agent-b", "agent_assisted", "case", 30, 31)
        report = evaluation.score({"runs": [operator, wrong_environment, duplicate_agent, second_agent]})
        comparison = report["wider_evaluation"]["matched_operator_agent_comparison"]
        self.assertEqual(comparison["matched_pair_count"], 0)
        reasons = {item["scenario_id"]: item["reason"] for item in comparison["excluded_records"]}
        self.assertEqual(reasons["wrong-env"], "missing_operator_baseline")
        self.assertEqual(reasons["operator-case"], "ambiguous_multiple_matching_runs")
        self.assertEqual(reasons["agent-a"], "ambiguous_multiple_matching_runs")

    def test_wider_metadata_is_validated(self):
        base = self.wider_run("case", "operator", "key", 0, 1, agent_first_test=None)
        for field, value in (("cohort", "mixed"), ("verified_resolution", "yes"),
                             ("intervention", "yes"), ("scenario_key", "Bad Key")):
            row = dict(base, **{field: value})
            with self.subTest(field=field), self.assertRaises(evaluation.EvaluationError):
                evaluation.score({"runs": [row]})

    def test_wider_evaluation_includes_incomplete_and_intervention_in_cohort_denominators(self):
        completed = self.wider_run("agent-ok", "agent_unassisted", "boot-case", 0, 2,
                                   outcome="recovered", evidence=["notes/ok.md"])
        aborted = {
            "scenario_id": "agent-aborted",
            "reasons": ["operator intervened after timeout"],
            "mode": "hardware",
            "cohort": "agent_unassisted",
            "outcome": "operator_intervention",
            "intervention": True,
            "scenario_key": "boot-case",
            "environment": "x9-lab",
            "outcome_criterion": "service-restored",
            "evidence": ["notes/aborted.md"],
        }
        nested_declined = {
            "scenario_id": "agent-declined",
            "reasons": ["operator declined reset"],
            "record": {
                "mode": "hardware",
                "cohort": "agent_assisted",
                "outcome": "declined",
                "evidence": ["notes/declined.md"],
            },
        }
        untyped_incomplete = {"scenario_id": "legacy-stopped", "reasons": ["aborted"]}
        report = evaluation.score({
            "runs": [completed],
            "incomplete": [aborted, nested_declined, untyped_incomplete],
        })
        wider = report["wider_evaluation"]
        unassisted = wider["cohorts"]["hardware"]["agent_unassisted"]
        self.assertEqual(unassisted["run_count"], 1)
        self.assertEqual(unassisted["completed_count"], 1)
        self.assertEqual(unassisted["incomplete_count"], 1)
        self.assertEqual(unassisted["attempt_count"], 2)
        self.assertEqual(unassisted["completion_rate"], 0.5)
        self.assertEqual(unassisted["intervention_count"], 1)
        self.assertEqual(unassisted["outcome_counts"], {"operator_intervention": 1, "recovered": 1})
        self.assertEqual(unassisted["verified_resolution"]["rate_when_recorded"], 1.0)
        self.assertEqual(unassisted["verified_resolution"]["rate_over_attempts"], 0.5)
        # Incomplete attempts never acquire a zero recovery time.
        self.assertEqual(unassisted["time_to_recovery"]["count"], 1)
        self.assertEqual(unassisted["time_to_recovery"]["median_s"], 120)
        self.assertEqual(unassisted["evidence"]["agent-aborted"], ["notes/aborted.md"])

        assisted = wider["cohorts"]["hardware"]["agent_assisted"]
        self.assertEqual(assisted["completed_count"], 0)
        self.assertEqual(assisted["incomplete_count"], 1)
        self.assertEqual(assisted["attempt_count"], 1)
        self.assertEqual(assisted["completion_rate"], 0.0)
        self.assertEqual(assisted["verified_resolution"]["rate_over_attempts"], 0.0)
        self.assertIsNone(assisted["time_to_recovery"]["median_s"])
        self.assertEqual(assisted["outcome_counts"], {"declined": 1})

        self.assertEqual(wider["unclassified_incomplete"], [untyped_incomplete])
        excluded = {item["scenario_id"]: item["reason"]
                    for item in wider["matched_operator_agent_comparison"]["excluded_records"]}
        self.assertEqual(excluded["agent-aborted"], "incomplete_run")
        self.assertEqual(excluded["agent-declined"], "incomplete_run")

    def test_incomplete_metadata_validation_and_disagreement_rejected(self):
        for bad in (
            {"scenario_id": "a", "reasons": ["x"], "mode": "sim"},
            {"scenario_id": "a", "reasons": ["x"], "cohort": "mixed"},
            {"scenario_id": "a", "reasons": ["x"], "intervention": "yes"},
            {"scenario_id": "a", "reasons": ["x"], "record": "not-a-dict"},
            {"scenario_id": "a", "reasons": ["x"], "cohort": "operator",
             "record": {"cohort": "agent_assisted"}},
        ):
            with self.subTest(bad=bad), self.assertRaises(evaluation.EvaluationError):
                evaluation.score({"runs": [], "incomplete": [bad]})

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
