"""No-op measurement-variance analyzer (EXP06 preparation): synthetic honesty cases only.

These tests never touch hardware or orchestration. They feed hand-built run records through the
same experiment.py validation/extraction machinery the product path uses, then check what the
variance analyzer is allowed to say — and, more importantly, what it must refuse to say.
"""

import copy
import json
from pathlib import Path
import sys
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/kvm-mcp"))
sys.path.insert(0, str(ROOT / "services/kvm-hub"))

import experiment  # noqa: E402
import experiment_orchestrator as orchestration  # noqa: E402
import experiment_variance as variance  # noqa: E402

START = 1_800_000_000.0
MACHINE = {"board": "X9DRi-LN4+", "serial": "VM12AS000111", "guid": "a9a9a9a9-0000-4000-8000-000000000009"}
OTHER_MACHINE = {"board": "X10DRU-i+", "serial": "ZM15BS000222", "guid": "a10a10a1-0000-4000-8000-000000000010"}


def series(start, end, interval=30, cpu=50.0, duty=30.0, rpm=2000.0, power=None, target=70.0, limit=85.0):
    """Constant or callable telemetry over [start, end), in the experiment.py sample shape."""
    out = []
    t = start
    while t < end:
        val = lambda value: value(t) if callable(value) else value  # noqa: E731
        out.append({"t": float(t), "power_w": val(power),
                    "zones": [{"zone": 0, "duty": val(duty), "rpm": val(rpm)}],
                    "classes": {"cpu": {"value": val(cpu), "target": target, "limit": limit}}})
        t += interval
    return out


def make_run(start=START, workload="cpu-burn/1", machine=MACHINE, report=True, outcome="completed",
             phases_telemetry=None, drop=None, work=12300.0, clock=True):
    """A structurally valid catalog run with monotonic-crosschecked clock provenance by default."""
    definition = experiment.WORKLOADS[workload]
    windows, telemetry, t = {}, [], start
    for phase in definition["phases"]:
        windows[phase["kind"]] = [float(t), float(t + phase["seconds"])]
        t += phase["seconds"]
    for phase in definition["phases"]:
        kind = phase["kind"]
        window = windows[kind]
        telemetry.extend(series(window[0], window[1], **(phases_telemetry or {}).get(kind, {})))
    if drop:
        telemetry = [sample for sample in telemetry if not drop(sample)]
    rep = None
    if report:
        report_phases = {}
        load_definition = definition.get("load") or {}
        if load_definition:
            load = {"work": float(work), "units_per_s": float(work) / 600.0}
            if load_definition.get("kind"):
                load["load_kind"] = load_definition["kind"]
            if load_definition.get("size_mib") is not None:
                load["size_mib"] = load_definition["size_mib"]
            report_phases["load"] = load
        rep = {"runner": "rescue-bench/1", "workload": workload, "outcome": outcome,
               "phases": report_phases}
    return {"workload": workload, "machine": dict(machine), "phases": windows,
            "report": rep, "telemetry": telemetry, "outcome": outcome,
            "clock": {"crosschecked": clock, "corrected": False, "offset_s": 0.0}}


def pick(value, index):
    return value[index] if isinstance(value, (list, tuple)) else value


def make_runs(count=4, duty=40.0, cpu=65.0, power=180.0, work=12300.0, clock=True):
    """`count` repeated no-op runs; scalar or per-run-list duty/cpu/power/work variation."""
    runs = []
    for index in range(count):
        run_power = pick(power, index)
        phases = {
            "settle": {"cpu": 42.0, "duty": 28.0, "power": run_power},
            "load": {"cpu": pick(cpu, index), "duty": pick(duty, index), "rpm": 2400.0,
                     "power": run_power},
            "recovery": {"cpu": 45.0, "duty": 30.0, "power": run_power},
        }
        runs.append(make_run(start=START + index * 5000, phases_telemetry=phases,
                             work=pick(work, index), clock=clock))
    return runs


def iso(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def assembled_product_run(recorded, machine=MACHINE, workload="cpu-burn/1"):
    """One no-hardware run through the orchestrator's real report/window assembler."""
    definition = experiment.WORKLOADS[workload]
    total = sum(phase["seconds"] for phase in definition["phases"])
    cursor = float(recorded) - total
    windows = {}
    for phase in definition["phases"]:
        windows[phase["kind"]] = [cursor, cursor + phase["seconds"]]
        cursor += phase["seconds"]
    mono = 0.0
    report_phases = {}
    telemetry = []
    for phase in definition["phases"]:
        kind, seconds = phase["kind"], phase["seconds"]
        start, end = windows[kind]
        entry = {"start": start, "end": end, "monotonic": [mono, mono + seconds]}
        if kind == "load":
            entry.update(work=12300.0, units_per_s=20.5, load_kind=definition["load"]["kind"])
        report_phases[kind] = entry
        telemetry.extend(series(start, end))
        mono += seconds
    report = {"machine_id": "x9", "runner": "rescue-bench/1", "workload": workload,
              "outcome": "completed", "finished_at": iso(recorded), "phases": report_phases,
              "recorded_at": iso(recorded)}
    return orchestration.assemble_run(report, telemetry, machine, workload)


def analyze(runs, machine=MACHINE, workload="cpu-burn/1"):
    return variance.analyze_noop_variance(runs, machine, workload)


def row(result, phase, family, entity=None):
    for found in result["phases"][phase]["metrics"]:
        if found["family"] == family and found["entity"] == entity:
            return found
    return None


def exclusions_with(result, code):
    return [entry for entry in result["excluded_runs"] if code in entry["codes"]]


class RunCountTest(unittest.TestCase):
    def test_zero_runs_are_explicitly_insufficient(self):
        result = analyze([])
        self.assertEqual(result["outcome"], "insufficient_data")
        self.assertFalse(result["usable_for_comparison"])
        self.assertEqual(result["run_counts"]["candidates"], 0)
        self.assertEqual(result["run_counts"]["admitted"], 0)
        variance.canonical_json(result)

    def test_one_valid_run_is_still_insufficient(self):
        result = analyze([make_run()])
        self.assertEqual(result["outcome"], "insufficient_data")
        self.assertEqual(result["run_counts"]["admitted"], 1)
        duty = row(result, "load", "fan_duty", "0")
        self.assertEqual(duty["status"], "insufficient_data")
        self.assertIsNone(duty["observed_spread"])
        self.assertIsNone(duty["noise_floor_margin"])

    def test_three_valid_runs_do_not_reach_the_minimum(self):
        result = analyze(make_runs(3))
        self.assertEqual(result["outcome"], "insufficient_data")
        self.assertEqual(result["run_counts"]["admitted"], 3)
        self.assertEqual(result["run_counts"]["minimum_required"], variance.MIN_RUNS)
        self.assertIsNone(row(result, "load", "fan_duty", "0")["noise_floor_margin"])


class NoiseFloorTest(unittest.TestCase):
    def test_repeated_identical_runs_do_not_mean_zero_noise(self):
        result = analyze(make_runs(4, duty=40.0, cpu=65.0, power=180.0))
        self.assertEqual(result["outcome"], "measured")
        self.assertTrue(result["usable_for_comparison"])
        duty = row(result, "load", "fan_duty", "0")
        self.assertEqual(duty["status"], "measured")
        self.assertEqual(duty["observed_spread"], 0.0)
        self.assertTrue(duty["zero_observed_spread"])
        # 10% of 40 duty points is above the 3-point absolute floor: the static floor survives
        # even though these synthetic runs agree exactly.
        self.assertEqual(duty["static_floor"], 4.0)
        self.assertEqual(duty["noise_floor_margin"], 4.0)
        self.assertIn("not zero noise", " ".join(duty["notes"]))
        self.assertEqual(result["validity"]["load_repeatability"]["status"], "repeatable")
        self.assertEqual(result["effect_claim"]["status"], "not_applicable")
        for phase in ("settle", "load", "recovery"):
            self.assertEqual(result["phases"][phase]["thermal_settling"]["status"], "appears_adequate")
            for metric in result["phases"][phase]["metrics"]:
                self.assertNotIn("verdict", metric)

    def test_machine_identity_values_are_redacted_from_acceptance_output(self):
        result = analyze(make_runs(4))
        encoded = variance.canonical_json(result)
        self.assertNotIn(MACHINE["serial"], encoded)
        self.assertNotIn(MACHINE["guid"], encoded)
        self.assertEqual(result["machine"]["strong_identity"], ["guid", "serial"])
        self.assertEqual(result["machine"]["board"], MACHINE["board"])
        self.assertNotIn("host", result["machine"])

    def test_small_spread_leaves_the_static_floor_in_force(self):
        result = analyze(make_runs(4, duty=[40.0, 41.0, 39.0, 40.0]))
        duty = row(result, "load", "fan_duty", "0")
        self.assertEqual(duty["observed_spread"], 2.0)
        self.assertEqual(duty["static_floor"], 4.0)
        self.assertEqual(duty["noise_floor_margin"], 4.0)

    def test_large_spread_raises_the_noise_floor_margin(self):
        result = analyze(make_runs(4, duty=[40.0, 52.0, 36.0, 44.0]))
        duty = row(result, "load", "fan_duty", "0")
        self.assertEqual(duty["median"], 42.0)
        self.assertEqual(duty["observed_spread"], 16.0)
        self.assertEqual(duty["noise_floor_margin"], 16.0)
        self.assertGreater(duty["noise_floor_margin"], duty["static_floor"])

    def test_temperature_pressure_throughput_and_power_rows_are_present(self):
        result = analyze(make_runs(4, power=180.0))
        for family, entity in (("temperature", "cpu"), ("temp_pressure", "cpu"),
                               ("throughput", None), ("power_w", None)):
            with self.subTest(family=family):
                found = row(result, "load", family, entity)
                self.assertIsNotNone(found)
                self.assertEqual(found["status"], "measured")
                self.assertEqual(found["runs"], 4)

    def test_missing_power_is_normal_no_data_not_failure(self):
        result = analyze(make_runs(4, power=None))
        self.assertEqual(result["outcome"], "measured")
        power = row(result, "load", "power_w")
        self.assertEqual(power["status"], "no-data")
        self.assertEqual(power["coverage"], "none")
        self.assertIsNone(power["noise_floor_margin"])
        self.assertIn("normal no-data", " ".join(power["notes"]))


class AdmissionTest(unittest.TestCase):
    def test_invalid_and_aborted_runs_are_visible_exclusions_never_evidence(self):
        valid = make_runs(4)
        invalid = make_run(start=START + 25000, report=False)
        aborted = make_run(start=START + 30000, outcome="aborted", report=False)
        result = analyze(valid + [invalid, aborted])
        self.assertEqual(result["outcome"], "measured")
        self.assertEqual(result["run_counts"]["admitted"], 4)
        self.assertEqual(result["run_counts"]["excluded_candidates"], 2)
        self.assertTrue(exclusions_with(result, "domain_validation"))
        self.assertTrue(exclusions_with(result, "outcome_not_completed"))

    def test_a_coverage_gap_is_rejected_with_the_domain_reason(self):
        valid = make_runs(4)
        broken = make_run(start=START + 25000)
        load = broken["phases"]["load"]
        middle = (load[0] + load[1]) / 2
        broken = make_run(start=START + 25000,
                          drop=lambda sample: abs(sample["t"] - middle) < 100)
        result = analyze(valid + [broken])
        self.assertEqual(result["run_counts"]["admitted"], 4)
        excluded = exclusions_with(result, "domain_validation")
        self.assertEqual(len(excluded), 1)
        self.assertTrue(any("load phase" in detail and "gap" in detail
                            for detail in excluded[0]["details"]), excluded)

    def test_a_missing_phase_is_rejected_with_the_domain_reason(self):
        valid = make_runs(4)
        broken = make_run(start=START + 25000)
        del broken["phases"]["recovery"]
        result = analyze(valid + [broken])
        excluded = exclusions_with(result, "domain_validation")
        self.assertEqual(len(excluded), 1)
        self.assertTrue(any("missing windows" in detail and "recovery" in detail
                            for detail in excluded[0]["details"]), excluded)

    def test_malformed_timestamp_is_rejected_even_when_coverage_is_otherwise_good(self):
        valid = make_runs(4)
        broken = make_run(start=START + 25000)
        broken["telemetry"].append({"t": float("nan"), "zones": [], "classes": {}})
        result = analyze(valid + [broken])
        excluded = exclusions_with(result, "malformed_timestamp")
        self.assertEqual(len(excluded), 1)
        self.assertEqual(result["run_counts"]["admitted"], 4)
        variance.canonical_json(result)

    def test_a_phase_sequence_gap_is_rejected_even_when_coverage_remains_passable(self):
        valid = make_runs(4)
        broken = make_run(start=START + 25000)
        broken["phases"]["recovery"][0] += 20.0
        broken["phases"]["recovery"][1] += 20.0
        result = analyze(valid + [broken])
        self.assertEqual(len(exclusions_with(result, "phase_sequence_gap")), 1)
        self.assertEqual(result["run_counts"]["admitted"], 4)

    def test_a_phase_duration_mismatch_is_rejected_even_with_complete_coverage(self):
        valid = make_runs(4)
        broken = make_run(start=START + 25000)
        load = broken["phases"]["load"]
        old_load_end = load[1]
        load[1] += 20.0
        broken["phases"]["recovery"][0] += 20.0
        broken["phases"]["recovery"][1] += 20.0
        extended, inserted = [], False
        for sample in broken["telemetry"]:
            if not inserted and sample["t"] >= old_load_end:
                extended.extend(series(old_load_end, load[1]))
                inserted = True
            moved = copy.deepcopy(sample)
            if moved["t"] >= old_load_end:
                moved["t"] += 20.0
            extended.append(moved)
        broken["telemetry"] = extended
        result = analyze(valid + [broken])
        self.assertEqual(len(exclusions_with(result, "phase_duration_mismatch")), 1)
        self.assertFalse(exclusions_with(result, "domain_validation"))
        self.assertEqual(result["run_counts"]["admitted"], 4)

    def test_non_monotonic_telemetry_time_is_rejected(self):
        valid = make_runs(4)
        broken = make_run(start=START + 25000)
        broken["telemetry"][10], broken["telemetry"][11] = broken["telemetry"][11], broken["telemetry"][10]
        result = analyze(valid + [broken])
        self.assertEqual(len(exclusions_with(result, "non_monotonic_time")), 1)
        self.assertEqual(result["run_counts"]["admitted"], 4)

    def test_impossible_duty_is_rejected_as_a_unit_or_range_violation(self):
        valid = make_runs(4)
        broken = make_run(start=START + 25000)
        for sample in broken["telemetry"]:
            for zone in sample["zones"]:
                zone["duty"] = 140.0
        result = analyze(valid + [broken])
        self.assertEqual(len(exclusions_with(result, "implausible_fan_duty")), 1)
        self.assertTrue(any(item["code"] == "unit_semantics_assumed" and not item["blocking"]
                            for item in result["uncertainties"]))

    def test_machine_and_workload_mismatches_are_precisely_excluded(self):
        valid = make_runs(4)
        wrong_machine = make_run(start=START + 25000, machine=OTHER_MACHINE)
        wrong_workload = make_run(start=START + 30000, workload="mem-burn/1")
        result = analyze(valid + [wrong_machine, wrong_workload])
        machine_exclusions = exclusions_with(result, "machine_mismatch")
        self.assertEqual(len(machine_exclusions), 1)
        self.assertIn("guid", machine_exclusions[0]["details"][0])
        self.assertIn("serial", machine_exclusions[0]["details"][0])
        self.assertEqual(len(exclusions_with(result, "workload_mismatch")), 1)
        self.assertEqual(result["run_counts"]["admitted"], 4)
        self.assertEqual(result["outcome"], "measured")

    def test_idle_workloads_have_no_throughput_repeatability_question(self):
        runs = [make_run(start=START + index * 5000, workload="idle/1") for index in range(4)]
        result = analyze(runs, workload="idle/1")
        self.assertEqual(result["outcome"], "measured")
        self.assertEqual(result["validity"]["load_repeatability"]["status"], "not_applicable")

    def test_extra_phases_are_workload_shape_violations_not_noise(self):
        valid = [make_run(start=START + index * 5000, workload="idle/1") for index in range(4)]
        extra_window = make_run(start=START + 25000, workload="idle/1")
        settle_end = extra_window["phases"]["settle"][1]
        extra_window["phases"]["load"] = [settle_end, settle_end + 600.0]
        extra_report = make_run(start=START + 30000, workload="idle/1")
        extra_report["report"]["phases"]["load"] = {"work": 1.0, "units_per_s": 1.0,
                                                    "load_kind": "cpu"}
        result = analyze(valid + [extra_window, extra_report], workload="idle/1")
        self.assertEqual(len(exclusions_with(result, "extra_phase_window")), 1)
        self.assertEqual(len(exclusions_with(result, "extra_report_phase")), 1)
        self.assertEqual(result["run_counts"]["admitted"], 4)
        self.assertEqual(result["outcome"], "measured")

    def test_report_workload_mismatch_is_excluded_even_when_the_outer_label_matches(self):
        valid = make_runs(4)
        wrong_report = make_run(start=START + 25000)
        wrong_report["report"]["workload"] = "mem-burn/1"
        result = analyze(valid + [wrong_report])
        self.assertEqual(len(exclusions_with(result, "report_workload_mismatch")), 1)
        self.assertEqual(result["run_counts"]["admitted"], 4)
        self.assertEqual(result["outcome"], "measured")

    def test_an_interrupted_report_phase_is_partial_even_when_the_outcome_says_completed(self):
        valid = make_runs(4)
        partial = make_run(start=START + 25000)
        partial["report"]["phases"]["load"]["interrupted"] = True
        result = analyze(valid + [partial])
        self.assertEqual(len(exclusions_with(result, "report_interrupted")), 1)
        self.assertEqual(result["run_counts"]["admitted"], 4)
        self.assertEqual(result["outcome"], "measured")

    def test_mixed_runner_versions_make_the_supposedly_identical_population_uncertain(self):
        runs = make_runs(4)
        runs[1]["report"]["runner"] = "rescue-bench/2"
        result = analyze(runs)
        self.assertEqual(result["outcome"], "uncertain")
        self.assertFalse(result["usable_for_comparison"])
        self.assertTrue(any(item["code"] == "runner_version_mismatch" and item["blocking"]
                            for item in result["uncertainties"]))

    def test_missing_report_provenance_is_uncertain_not_silently_assumed(self):
        runs = make_runs(4)
        del runs[0]["report"]["runner"]
        del runs[1]["report"]["workload"]
        result = analyze(runs)
        self.assertEqual(result["outcome"], "uncertain")
        self.assertTrue(any(item["code"] == "runner_provenance_missing" and item["blocking"]
                            for item in result["uncertainties"]))
        self.assertTrue(any(item["code"] == "report_workload_provenance_missing" and item["blocking"]
                            for item in result["uncertainties"]))

    def test_uncrosschecked_clock_provenance_makes_the_study_uncertain(self):
        result = analyze(make_runs(4, clock=False))
        self.assertEqual(result["outcome"], "uncertain")
        self.assertFalse(result["usable_for_comparison"])
        self.assertTrue(any(item["code"] == "clock_not_crosschecked" and item["blocking"]
                            for item in result["uncertainties"]))

    def test_bad_context_is_rejected_not_insufficient(self):
        result = analyze([], workload="cpu-burn")
        self.assertEqual(result["outcome"], "rejected")
        self.assertTrue(any(problem["code"] == "workload_context_invalid"
                            for problem in result["problems"]))


class ValidityAndThermalTest(unittest.TestCase):
    def test_large_throughput_variation_marks_the_load_not_repeatable(self):
        result = analyze(make_runs(4, work=[12300.0, 12300.0, 12300.0, 18000.0]))
        self.assertEqual(result["outcome"], "uncertain")
        self.assertFalse(result["usable_for_comparison"])
        repeatability = result["validity"]["load_repeatability"]
        self.assertEqual(repeatability["status"], "not_repeatable")
        self.assertGreater(repeatability["relative_spread"], variance.THROUGHPUT_NOT_REPEATABLE_REL)
        self.assertTrue(any(item["code"] == "load_not_repeatable" and item["blocking"]
                            for item in result["uncertainties"]))

    def test_zero_throughput_is_a_validity_failure_with_deterministic_json(self):
        result = analyze(make_runs(4, work=0.0))
        self.assertEqual(result["validity"]["load_repeatability"]["status"], "not_repeatable")
        self.assertEqual(result["outcome"], "uncertain")
        variance.canonical_json(result)

    def test_missing_throughput_in_some_runs_leaves_repeatability_unknown(self):
        runs = make_runs(4)
        load_report = runs[0]["report"]["phases"]["load"]
        del load_report["work"]
        del load_report["units_per_s"]
        result = analyze(runs)
        self.assertEqual(result["validity"]["load_repeatability"]["status"], "insufficient_data")
        self.assertEqual(result["outcome"], "uncertain")
        self.assertFalse(result["usable_for_comparison"])
        self.assertTrue(any(item["code"] == "load_repeatability_unknown" and item["blocking"]
                            for item in result["uncertainties"]))

    def test_non_stationary_thermal_drift_makes_duration_evidence_inadequate(self):
        runs = []
        for index in range(4):
            run = make_run(start=START + index * 5000)
            load = run["phases"]["load"]
            for sample in run["telemetry"]:
                if load[0] <= sample["t"] < load[1]:
                    sample["classes"]["cpu"]["value"] = 60.0 + (sample["t"] - load[0]) / 600.0 * 12.0
            runs.append(run)
        result = analyze(runs)
        thermal = result["phases"]["load"]["thermal_settling"]
        self.assertEqual(thermal["status"], "appears_inadequate")
        self.assertEqual(thermal["entities"][0]["status"], "appears_unsettled")
        self.assertIsNone(thermal["time_constant_s"])
        self.assertIn("never a fitted thermal time constant", thermal["time_constant_detail"])
        # Duration evidence is separate: the spread analysis itself is still a measurement.
        self.assertEqual(result["outcome"], "measured")

    def test_missing_core_fan_and_temperature_evidence_is_uncertain_not_measured(self):
        runs = []
        for run in make_runs(4):
            for sample in run["telemetry"]:
                sample["zones"] = []
                sample["classes"] = {}
            runs.append(run)
        result = analyze(runs)
        self.assertEqual(result["outcome"], "uncertain")
        self.assertFalse(result["usable_for_comparison"])
        self.assertTrue(any(item["code"] == "core_metric_incomplete" and item["blocking"]
                            for item in result["uncertainties"]))
        self.assertEqual(result["phases"]["load"]["thermal_settling"]["status"], "no-data")

    def test_sparse_temperature_values_cannot_assess_settling(self):
        runs = []
        for index in range(4):
            run = make_run(start=START + index * 5000)
            load = run["phases"]["load"]
            kept = 0
            for sample in run["telemetry"]:
                if load[0] <= sample["t"] < load[1]:
                    kept += 1
                    if kept > 2:
                        sample["classes"]["cpu"]["value"] = None
                elif sample["t"] >= load[1]:
                    sample["classes"]["cpu"]["value"] = None
            runs.append(run)
        result = analyze(runs)
        thermal = result["phases"]["load"]["thermal_settling"]
        self.assertEqual(thermal["status"], "cannot_assess")
        self.assertEqual(thermal["entities"][0]["status"], "cannot_assess")
        self.assertIsNone(thermal["time_constant_s"])


class ExperimentRecordTest(unittest.TestCase):
    def record(self, change_kind="none"):
        runs = make_runs(4)
        return {"id": "x01234567", "machine": dict(MACHINE), "workload": "cpu-burn/1",
                "image": "alpine-rescue", "state": "awaiting-decision",
                "change": {"kind": change_kind}, "runs_per_arm": 2,
                "arms": {"baseline": runs[:2], "batch": runs[2:]},
                "attempts": [{"arm": "batch", "index": 3, "outcome": "report_missing",
                              "reason": "the bench report never arrived"}]}

    def test_product_noop_arms_are_flattened_and_attempts_stay_excluded(self):
        result = variance.analyze_noop_experiment(self.record())
        self.assertEqual(result["outcome"], "measured")
        self.assertEqual(result["source"], {"kind": "experiment", "id": "x01234567",
                                            "image": "alpine-rescue"})
        self.assertEqual(result["run_counts"]["candidates"], 4)
        self.assertEqual(result["run_counts"]["excluded_attempts"], 1)
        self.assertEqual(result["excluded_attempts"][0]["outcome"], "report_missing")
        self.assertEqual([run["arm"] for run in result["admitted_runs"]],
                         ["baseline", "baseline", "batch", "batch"])
        self.assertEqual({run["runner"] for run in result["admitted_runs"]}, {"rescue-bench/1"})
        self.assertEqual({run["report_workload"] for run in result["admitted_runs"]}, {"cpu-burn/1"})

    def test_runs_assembled_by_the_real_product_assembler_measure_cleanly(self):
        runs = []
        for index in range(4):
            run, problems = assembled_product_run(START + (index + 1) * 5000)
            self.assertEqual(problems, [])
            self.assertEqual(run["outcome"], "completed")
            self.assertTrue(run["clock"]["crosschecked"])
            runs.append(run)
        record = self.record()
        record["change"] = {"kind": "none", "plan": None, "description": ""}
        record["arms"] = {"baseline": runs[:2], "batch": runs[2:]}
        result = variance.analyze_noop_experiment(record)
        self.assertEqual(result["outcome"], "measured")
        self.assertTrue(result["usable_for_comparison"])
        self.assertEqual(result["run_counts"]["admitted"], 4)

    def test_an_incomplete_configured_collection_is_uncertain_not_acceptance_evidence(self):
        record = self.record()
        record["runs_per_arm"] = 3       # two valid runs per arm exist, but three were configured
        result = variance.analyze_noop_experiment(record)
        self.assertEqual(result["outcome"], "uncertain")
        self.assertFalse(result["usable_for_comparison"])
        self.assertTrue(any(item["code"] == "collection_incomplete" and item["blocking"]
                            for item in result["uncertainties"]))

    def test_an_extra_arm_is_a_malformed_record_not_a_third_population(self):
        record = self.record()
        record["arms"]["extra"] = []
        result = variance.analyze_noop_experiment(record)
        self.assertEqual(result["outcome"], "rejected")
        self.assertTrue(any(problem["code"] == "experiment_arms_invalid"
                            for problem in result["problems"]))

    def test_a_changed_experiment_is_rejected_as_not_noop(self):
        result = variance.analyze_noop_experiment(self.record(change_kind="manual"))
        self.assertEqual(result["outcome"], "rejected")
        self.assertTrue(any(problem["code"] == "not_noop_experiment" for problem in result["problems"]))
        self.assertEqual(result["run_counts"]["admitted"], 0)

    def test_the_orchestrators_empty_noop_fields_still_mean_noop(self):
        record = self.record()
        record["change"] = {"kind": "none", "plan": None, "description": ""}
        result = variance.analyze_noop_experiment(record)
        self.assertEqual(result["outcome"], "measured")

    def test_noop_with_a_change_payload_is_rejected_not_reinterpreted(self):
        for payload in ({"description": "just a small firmware toggle"},
                        {"plan": "t01234567"}, {"confirmed": {"by": "operator"}}):
            with self.subTest(payload=payload):
                record = self.record()
                record["change"].update(payload)
                result = variance.analyze_noop_experiment(record)
                self.assertEqual(result["outcome"], "rejected")
                self.assertTrue(any(problem["code"] == "not_noop_experiment"
                                    for problem in result["problems"]))

    def test_output_is_deterministic_json_and_contains_no_effect_verdict(self):
        result = variance.analyze_noop_experiment(self.record())
        first = variance.canonical_json(result)
        second = variance.canonical_json(variance.analyze_noop_experiment(self.record()))
        self.assertEqual(first, second)
        decoded = json.loads(first)
        self.assertEqual(decoded["schema"], variance.SCHEMA)
        self.assertEqual(decoded["effect_claim"]["status"], "not_applicable")
        for phase in decoded["phases"].values():
            for metric in phase["metrics"]:
                self.assertNotIn("verdict", metric)
                self.assertNotIn("speedup", metric)


if __name__ == "__main__":
    unittest.main()
