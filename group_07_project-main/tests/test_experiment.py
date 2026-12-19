"""The experiment loop's domain model and comparison engine (EXP01, issue #50).

The honesty tests matter most here: identical arms must never verdict an improvement, noise must
produce inconclusive rather than noise-as-signal, and a throughput drop must surface even when
thermals improve. Everything is pure logic: no hub, no BMC, no actuation.
"""

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/kvm-mcp"))
sys.path.insert(0, str(ROOT / "services/kvm-hub"))

import experiment  # noqa: E402

START = 1_800_000_000.0
MACHINE = {"board": "X9DRi-LN4+", "serial": "VM12AS000111", "guid": "a9a9a9a9-0000-4000-8000-000000000009"}
OTHER_MACHINE = {"board": "X10DRU-i+", "serial": "ZM15BS000222", "guid": "a10a10a1-0000-4000-8000-000000000010"}


def series(start, end, interval=30, cpu=50.0, duty=30.0, rpm=2000.0, power=None, target=70.0, limit=85.0):
    """Telemetry samples over [start, end): each field constant, or a callable of time for ramps."""
    out = []
    t = start
    while t < end:
        val = lambda v: v(t) if callable(v) else v  # noqa: E731
        out.append({"t": float(t), "power_w": val(power),
                    "zones": [{"zone": 0, "duty": val(duty), "rpm": val(rpm)}],
                    "classes": {"cpu": {"value": val(cpu), "target": target, "limit": limit}}})
        t += interval
    return out


def make_run(start=START, workload="cpu-burn/1", machine=MACHINE, report=True, outcome="completed",
             phases_telemetry=None, drop=None):
    """A structurally valid run of a catalog workload: adjacent phase windows, telemetry every 30 s
    in each, the in-band report a completed run needs. `drop` removes samples by predicate."""
    definition = experiment.WORKLOADS[workload]
    windows, telemetry, t = {}, [], start
    for phase in definition["phases"]:
        windows[phase["kind"]] = [float(t), float(t + phase["seconds"])]
        t += phase["seconds"]
    for phase in definition["phases"]:
        kind = phase["kind"]
        window = windows[kind]
        params = (phases_telemetry or {}).get(kind, {})
        telemetry.extend(series(window[0], window[1], **params))
    if drop:
        telemetry = [sample for sample in telemetry if not drop(sample)]
    rep = {"runner": "rescue-bench/1", "phases": {"load": {"work": 12300.0, "units_per_s": 20.5}}} if report else None
    return {"workload": workload, "machine": dict(machine), "phases": windows,
            "report": rep, "telemetry": telemetry, "outcome": outcome}


def arm(runs):
    return list(runs)


class WorkloadTest(unittest.TestCase):
    def test_catalog_is_self_consistent(self):
        for name, definition in experiment.WORKLOADS.items():
            self.assertEqual(experiment.validate_workload(definition), [], name)
            self.assertIsNotNone(experiment.parse_workload(name))

    def test_parse_versioned_names(self):
        self.assertEqual(experiment.parse_workload("cpu-burn/1"), ("cpu-burn", 1))
        self.assertEqual(experiment.parse_workload("mem-burn/12"), ("mem-burn", 12))
        for bad in ("cpu-burn", "cpu-burn/", "/1", "CPU-burn/1", "cpu-burn/0", "cpu-burn/1x", None, 42):
            self.assertIsNone(experiment.parse_workload(bad), bad)

    def test_validate_workload_definition(self):
        self.assertEqual(experiment.validate_workload({}), ["a workload needs a non-empty phases list"])
        problems = experiment.validate_workload({"phases": [{"kind": "load", "seconds": 60},
                                                            {"kind": "load", "seconds": 60}],
                                                 "load": {"kind": "cpu"}})
        self.assertIn("at most one load phase", problems)
        problems = experiment.validate_workload({"phases": [{"kind": "load", "seconds": 60}]})
        self.assertIn("a load phase needs the load parameters", problems)
        problems = experiment.validate_workload({"phases": [{"kind": "cook", "seconds": 60}]})
        self.assertTrue(any("kind" in problem for problem in problems))
        problems = experiment.validate_workload({"phases": [{"kind": "settle", "seconds": 3}]})
        self.assertTrue(any("duration" in problem for problem in problems))


class RunValidationTest(unittest.TestCase):
    def test_a_good_run_is_valid(self):
        self.assertEqual(experiment.validate_run(make_run()), [])

    def test_identity_and_workload_are_required(self):
        run = make_run(machine={"board": "X9DRi-LN4+"})
        self.assertTrue(any("GUID or serial" in problem for problem in experiment.validate_run(run)))
        run = make_run()
        run["workload"] = "cpu-burn/99"
        self.assertTrue(any("not in the catalog" in problem for problem in experiment.validate_run(run)))
        run = make_run()
        run["workload"] = "cpu-burn"
        self.assertTrue(any("versioned" in problem for problem in experiment.validate_run(run)))

    def test_a_completed_run_needs_its_report_and_coverage(self):
        run = make_run(report=False)
        self.assertTrue(any("in-band report" in problem for problem in experiment.validate_run(run)))
        # Gutting the middle of the load phase leaves a long gap: the phase is not measured.
        load = run["phases"]["load"]
        middle = (load[0] + load[1]) / 2
        run = make_run(drop=lambda sample: abs(sample["t"] - middle) < 100)
        problems = experiment.validate_run(run)
        self.assertTrue(any("load phase" in problem and "gap" in problem for problem in problems), problems)
        # No samples in the settle phase at all, however short: not measured either.
        settle = run["phases"]["settle"]
        run = make_run(drop=lambda sample: settle[0] - 25 <= sample["t"] <= settle[1] + 25)
        problems = experiment.validate_run(run)
        self.assertTrue(any("settle phase" in problem and "no samples" in problem for problem in problems), problems)

    def test_an_aborted_run_is_a_valid_record_of_partial_evidence(self):
        run = make_run(outcome="aborted", report=False,
                       drop=lambda sample: sample["t"] > START + 400)
        run["reason"] = "telemetry went stale"
        self.assertEqual(experiment.validate_run(run), [])

    def test_windows_must_not_overlap(self):
        run = make_run()
        run["phases"]["load"][0] = run["phases"]["settle"][1] - 60
        self.assertTrue(any("overlaps" in problem for problem in experiment.validate_run(run)))

    def test_unknown_outcome_and_missing_phases(self):
        run = make_run(outcome="maybe")
        self.assertTrue(any("outcome" in problem for problem in experiment.validate_run(run)))
        run = make_run()
        del run["phases"]["recovery"]
        self.assertTrue(any("missing windows" in problem for problem in experiment.validate_run(run)))

    def test_a_load_kind_echo_contradicting_the_catalog_invalidates(self):
        run = make_run()
        run["report"]["phases"]["load"]["load_kind"] = "memory"
        problems = experiment.validate_run(run)
        self.assertTrue(any("load kind" in problem for problem in problems), problems)

    def test_a_matching_load_kind_echo_passes(self):
        run = make_run()
        run["report"]["phases"]["load"]["load_kind"] = "cpu"
        self.assertEqual(experiment.validate_run(run), [])

    def test_a_memory_size_echo_contradicting_the_catalog_invalidates(self):
        run = make_run(workload="mem-burn/1")
        run["report"]["phases"]["load"]["load_kind"] = "memory"
        run["report"]["phases"]["load"]["size_mib"] = 512
        problems = experiment.validate_run(run)
        self.assertTrue(any("memory size" in problem for problem in problems), problems)

    def test_an_absent_echo_is_tolerated(self):
        # The echo is a cross-check against provisioning bugs, not a new requirement:
        # reports from runners without it stay as valid as they were.
        run = make_run()
        self.assertNotIn("load_kind", run["report"]["phases"]["load"])
        self.assertEqual(experiment.validate_run(run), [])


class CoverageTest(unittest.TestCase):
    def test_edges_count(self):
        window = [1000.0, 1300.0]
        # Samples only at the two edges leave the whole middle unmeasured: the interior gap is
        # the full window, however well the edges themselves are covered.
        self.assertEqual(experiment.coverage_gaps([{"t": 1000.0}, {"t": 1300.0}], window), 300)
        self.assertEqual(experiment.coverage_gaps([{"t": 1000.0}], window), 300)
        # Samples filling the window every 30 s: the worst gap is one interval at either edge.
        fill = [{"t": t} for t in range(1000, 1300, 30)]
        self.assertEqual(experiment.coverage_gaps(fill, window), 30)
        # What the margin is for: adjacent phases. A short window whose samples fall just outside
        # its edges is still measured through them.
        short = [1000.0, 1060.0]
        self.assertEqual(experiment.coverage_gaps([{"t": 990.0}, {"t": 1075.0}], short), 60)
        beyond_margin = experiment.coverage_gaps([{"t": 960.0}, {"t": 1100.0}], short)
        self.assertEqual(beyond_margin, float("inf"))
        self.assertEqual(experiment.coverage_gaps([], window), float("inf"))


class ExtractionTest(unittest.TestCase):
    def test_medians_per_phase_and_power(self):
        run = make_run(phases_telemetry={
            "settle": {"cpu": 42.0, "duty": 28.0, "power": 120.0},
            "load": {"cpu": lambda t: 60.0 + (t % 60) / 60 * 10, "duty": 40.0, "rpm": 2600.0, "power": 200.0},
            "recovery": {"cpu": 45.0, "duty": 30.0}})
        metrics = experiment.run_metrics(run)
        self.assertEqual(metrics["settle"]["temperature"]["cpu"], 42.0)
        self.assertEqual(metrics["load"]["fan_duty"]["0"], 40.0)
        self.assertEqual(metrics["load"]["fan_rpm"]["0"], 2600)
        self.assertEqual(metrics["load"]["power_w"], 200.0)
        self.assertIsNone(metrics["recovery"]["power_w"])
        self.assertGreater(metrics["settle"]["samples"], 0)
        # The load ramp averages out in the median, the max keeps the peak.
        self.assertGreater(metrics["load"]["temp_max"]["cpu"], metrics["load"]["temperature"]["cpu"])
        # Throughput comes from the report; pressure is computed against target/limit.
        self.assertEqual(metrics["load"]["throughput"], 20.5)
        self.assertAlmostEqual(metrics["settle"]["temp_pressure"]["cpu"], (42.0 - 70.0) / (85.0 - 70.0), places=2)

    def test_samples_outside_the_window_stay_out(self):
        run = make_run(phases_telemetry={"settle": {"cpu": 42.0}, "load": {"cpu": 70.0}})
        metrics = experiment.phase_metrics(run, "settle")
        # The load phase's hot samples never leak into the settle median.
        self.assertEqual(metrics["temperature"]["cpu"], 42.0)

    def test_throughput_falls_back_to_work_over_duration(self):
        run = make_run()
        del run["report"]["phases"]["load"]["units_per_s"]
        load = run["phases"]["load"]
        self.assertAlmostEqual(experiment.phase_metrics(run, "load")["throughput"],
                               12300.0 / (load[1] - load[0]), places=3)


def comparison(baseline_telemetry=None, batch_telemetry=None, work=12300.0, batch_work=None,
               baseline_runs=1, batch_runs=1, spread=False):
    """Two arms of runs differing only in the given per-phase telemetry, for compare_runs()."""
    def build(telemetry, count, work_value, shift=0):
        runs = []
        for index in range(count):
            run = make_run(start=START + shift + index * 5000, phases_telemetry=telemetry)
            run["report"]["phases"]["load"]["work"] = work_value
            run["report"]["phases"]["load"]["units_per_s"] = work_value / 600.0
            runs.append(run)
        return runs
    return experiment.compare_runs(build(baseline_telemetry, baseline_runs, work),
                                   build(batch_telemetry, batch_runs, batch_work if batch_work is not None else work,
                                         shift=2500))


def load_row(result, family, entity=None):
    for row in result["phases"]["load"]:
        if row["family"] == family and row["entity"] == entity:
            return row
    return None


class ComparisonHonestyTest(unittest.TestCase):
    def test_identical_arms_never_improve(self):
        telemetry = {"settle": {"cpu": 42.0, "duty": 28.0}, "load": {"cpu": 65.0, "duty": 40.0}}
        result = comparison(telemetry, telemetry)
        for rows in result["phases"].values():
            for row in rows:
                self.assertEqual(row["verdict"], "inconclusive", row)
        self.assertEqual(experiment.summarize(result)["result"], "inconclusive")

    def test_clear_fan_improvement_at_equal_work(self):
        baseline = {"settle": {"cpu": 42.0, "duty": 28.0}, "load": {"cpu": 65.0, "duty": 44.0, "rpm": 2800.0}}
        batch = {"settle": {"cpu": 42.0, "duty": 24.0}, "load": {"cpu": 65.0, "duty": 30.0, "rpm": 2100.0}}
        result = comparison(baseline, batch)
        duty = load_row(result, "fan_duty", "0")
        self.assertEqual(duty["verdict"], "improvement")
        self.assertEqual(duty["baseline"]["median"], 44.0)
        self.assertEqual(duty["batch"]["median"], 30.0)
        throughput = load_row(result, "throughput")
        self.assertEqual(throughput["verdict"], "inconclusive")
        temperature = load_row(result, "temperature", "cpu")
        self.assertEqual(temperature["verdict"], "inconclusive")
        self.assertEqual(experiment.summarize(result)["result"], "clean-improvement")

    def test_noise_means_inconclusive_not_signal(self):
        # The baseline disagrees with itself by ±7 points of duty run to run; a 5-point batch
        # difference is inside that disagreement and must not be called an improvement.
        baseline_runs = [make_run(start=START, phases_telemetry={"load": {"duty": 40.0, "cpu": 65.0}}),
                         make_run(start=START + 5000, phases_telemetry={"load": {"duty": 47.0, "cpu": 65.0}}),
                         make_run(start=START + 10000, phases_telemetry={"load": {"duty": 33.0, "cpu": 65.0}})]
        batch_runs = [make_run(start=START + 15000, phases_telemetry={"load": {"duty": 38.0, "cpu": 65.0}}),
                      make_run(start=START + 20000, phases_telemetry={"load": {"duty": 36.0, "cpu": 65.0}})]
        result = experiment.compare_runs(baseline_runs, batch_runs)
        duty = load_row(result, "fan_duty", "0")
        self.assertEqual(duty["verdict"], "inconclusive")
        self.assertGreaterEqual(duty["floor"], 7.0)  # the baseline's own spread sets the floor
        self.assertIn("spread", str(duty["baseline"]) + str(duty["batch"]))

    def test_a_real_difference_beats_the_spread(self):
        baseline_runs = [make_run(start=START, phases_telemetry={"load": {"duty": 40.0, "cpu": 65.0}}),
                         make_run(start=START + 5000, phases_telemetry={"load": {"duty": 43.0, "cpu": 65.0}})]
        batch_runs = [make_run(start=START + 10000, phases_telemetry={"load": {"duty": 20.0, "cpu": 65.0}}),
                      make_run(start=START + 15000, phases_telemetry={"load": {"duty": 22.0, "cpu": 65.0}})]
        result = experiment.compare_runs(baseline_runs, batch_runs)
        self.assertEqual(load_row(result, "fan_duty", "0")["verdict"], "improvement")

    def test_a_throughput_drop_surfaces_next_to_thermal_gains(self):
        baseline = {"load": {"cpu": 65.0, "duty": 44.0}}
        batch = {"load": {"cpu": 60.0, "duty": 30.0}}
        result = comparison(baseline, batch, batch_work=9000.0)  # the machine slowed down
        self.assertEqual(load_row(result, "throughput")["verdict"], "regression")
        self.assertEqual(load_row(result, "fan_duty", "0")["verdict"], "improvement")
        summary = experiment.summarize(result)
        self.assertEqual(summary["result"], "trade-off")
        self.assertGreaterEqual(summary["improvements"], 1)   # the fan gain
        self.assertGreaterEqual(summary["regressions"], 1)    # the throughput cost, at least

    def test_temperature_regression_is_visible(self):
        baseline = {"load": {"cpu": 65.0, "duty": 40.0}}
        batch = {"load": {"cpu": 75.0, "duty": 40.0}}
        result = comparison(baseline, batch)
        row = load_row(result, "temperature", "cpu")
        self.assertEqual(row["verdict"], "regression")
        self.assertEqual(row["delta"], 10.0)

    def test_small_temperature_drift_is_noise(self):
        baseline = {"load": {"cpu": 65.0, "duty": 40.0}}
        batch = {"load": {"cpu": 66.2, "duty": 40.0}}
        result = comparison(baseline, batch)
        self.assertEqual(load_row(result, "temperature", "cpu")["verdict"], "inconclusive")

    def test_power_absent_is_no_data_not_an_error(self):
        result = comparison({"load": {"duty": 40.0, "power": 200.0}}, {"load": {"duty": 30.0, "power": 150.0}})
        self.assertEqual(load_row(result, "power_w")["verdict"], "improvement")
        result = comparison({"load": {"duty": 40.0}}, {"load": {"duty": 30.0}})
        self.assertIsNone(load_row(result, "power_w"))  # absent in both arms: no row at all
        result = comparison({"load": {"duty": 40.0, "power": 200.0}}, {"load": {"duty": 30.0}})
        row = load_row(result, "power_w")
        self.assertEqual(row["verdict"], "no-data")

    def test_single_run_static_floor(self):
        # One run per arm: no spread evidence, so the static floor is all there is — small
        # differences are noise even though the runs "agree" with themselves.
        result = comparison({"load": {"duty": 40.0, "cpu": 65.0}}, {"load": {"duty": 38.0, "cpu": 65.0}})
        row = load_row(result, "fan_duty", "0")
        self.assertEqual(row["verdict"], "inconclusive")
        self.assertIsNone(row["baseline"]["spread"])
        result = comparison({"load": {"duty": 40.0, "cpu": 65.0}}, {"load": {"duty": 20.0, "cpu": 65.0}})
        self.assertEqual(load_row(result, "fan_duty", "0")["verdict"], "improvement")

    def test_invalid_runs_are_dropped_and_counted(self):
        good = make_run()
        broken = make_run(report=False)
        result = experiment.compare_runs([good, broken], [make_run(start=START + 5000)])
        self.assertEqual(result["dropped"], {"baseline": 1, "batch": 0})

    def test_multi_run_medians(self):
        result = comparison({"load": {"duty": 40.0, "cpu": 65.0}}, {"load": {"duty": 20.0, "cpu": 65.0}},
                            baseline_runs=3, batch_runs=2)
        duty = load_row(result, "fan_duty", "0")
        self.assertEqual(duty["baseline"]["runs"], 3)
        self.assertEqual(duty["batch"]["runs"], 2)
        self.assertEqual(duty["verdict"], "improvement")


class ExperimentTest(unittest.TestCase):
    def make_experiment(self, baseline=(), batch=(), state="comparing"):
        return {"id": "x01234567", "server": "x9-lab", "machine": dict(MACHINE), "workload": "cpu-burn/1",
                "state": state, "arms": {"baseline": list(baseline), "batch": list(batch)},
                "change": {"kind": "bios-plan", "plan": "b12345678"}}

    def test_a_good_experiment_validates(self):
        experiment_ = self.make_experiment(baseline=[make_run()], batch=[make_run(start=START + 5000)])
        self.assertEqual(experiment.validate_experiment(experiment_), [])

    def test_machine_and_workflow_binding(self):
        experiment_ = self.make_experiment(baseline=[make_run(machine=OTHER_MACHINE)])
        problems = experiment.validate_experiment(experiment_)
        self.assertTrue(any("not the experiment's machine" in problem for problem in problems), problems)
        experiment_ = self.make_experiment(baseline=[make_run(workload="mem-burn/1")])
        problems = experiment.validate_experiment(experiment_)
        self.assertTrue(any("different workload" in problem for problem in problems), problems)
        experiment_ = self.make_experiment(state="flying")
        self.assertTrue(any("state" in problem for problem in experiment.validate_experiment(experiment_)))

    def test_compare_experiment_reports_problems_and_partial_evidence(self):
        good_baseline = make_run(phases_telemetry={"load": {"duty": 44.0, "cpu": 65.0}})
        good_batch = make_run(start=START + 5000, phases_telemetry={"load": {"duty": 24.0, "cpu": 65.0}})
        experiment_ = self.make_experiment(baseline=[good_baseline], batch=[good_batch])
        result = experiment.compare_experiment(experiment_)
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["summary"]["result"], "clean-improvement")
        # A broken run in the record means problems — but the valid evidence is still visible.
        broken = make_run(start=START + 10000, report=False)
        experiment_["arms"]["batch"].append(broken)
        result = experiment.compare_experiment(experiment_)
        self.assertTrue(result["problems"])
        self.assertEqual(load_row(result["comparison"], "fan_duty", "0")["verdict"], "improvement")

    def test_serial_binding_counts_as_same_machine(self):
        # The GUID alone would do as well; thermal tuning's same_machine semantics are reused.
        machine = {"board": "X9DRi-LN4+", "serial": "VM12AS000111"}
        run = make_run(machine={"serial": "vm12as000111", "board": "x9dri-ln4+"})
        experiment_ = self.make_experiment(baseline=[run])
        experiment_["machine"] = dict(machine)
        self.assertEqual(experiment.validate_experiment(experiment_), [])


class SummarizeTest(unittest.TestCase):
    def test_rollup_categories(self):
        self.assertEqual(experiment.summarize({"phases": {}})["result"], "no-data")
        rows = {"load": [{"verdict": "improvement"}, {"verdict": "regression"}]}
        self.assertEqual(experiment.summarize({"phases": rows})["result"], "trade-off")
        rows = {"load": [{"verdict": "regression"}, {"verdict": "inconclusive"}]}
        self.assertEqual(experiment.summarize({"phases": rows})["result"], "clean-regression")
        rows = {"load": [{"verdict": "improvement"}, {"verdict": "no-data"}]}
        self.assertEqual(experiment.summarize({"phases": rows})["result"], "clean-improvement")


if __name__ == "__main__":
    unittest.main()
