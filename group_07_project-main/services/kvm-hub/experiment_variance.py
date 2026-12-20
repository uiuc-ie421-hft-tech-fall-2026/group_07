"""Offline no-op measurement-variance analysis for the experiment loop (EXP06 preparation).

This module answers a deliberately narrow question: when several runs of the *same* workload were
taken on the *same* machine with change kind ``none``, what noise did the measurement path itself
show, and does the thermal evidence say anything about the catalog phase durations? It never
answers an optimization question. There is no changed arm here, so no improvement, regression,
effectiveness or speedup verdict exists to compute.

The honesty model is composed from experiment.py rather than replaced:

- experiment.validate_run remains the first completeness gate: machine/workload shape, phase
  windows, telemetry coverage, the in-band report and load-parameter echo.
- experiment.run_metrics remains the metric extractor: per-phase medians of fan, temperature,
  pressure, throughput and power data.
- experiment.NOISE_FLOOR remains the static floor model. The margin reported here is the same
  composition compare_phase uses — max(static floor, observed run-to-run spread) — evaluated on
  repeated no-op runs. A zero measured spread therefore leaves the static floor in force; it is
  never treated as proof of zero noise.

This module is stricter than the comparison gate in a few places because a variance study is
acceptance evidence, not a casual look at partial data: timestamps must be finite epoch seconds in
monotonic order, phase durations must match the catalog closely, obvious unit/range violations are
rejected, and product-path runs whose target clocks could not be cross-checked leave the analysis
uncertain. The extra checks tighten admission; they do not change the comparison statistics.
"""

import json
import math
import statistics

import experiment as domain
from thermal_tuning import same_machine

SCHEMA = "experiment-noop-variance/1"

# Four runs is the practical minimum for even a crude peak-to-peak noise estimate. It is also the
# smallest total the product path naturally produces with two no-op runs in each arm. More runs are
# better; this constant is a floor, not a claim of statistical completeness.
MIN_RUNS = 4

# Time and value envelopes implied by the experiment.py telemetry schema. These are sanity bounds,
# not physical limits: inside-envelope unit mistakes cannot be detected from numbers alone.
MIN_EPOCH_S = 946684800.0          # 2000-01-01T00:00:00Z
MAX_EPOCH_S = 4102444800.0         # 2100-01-01T00:00:00Z
MAX_FAN_RPM = 30000.0
MAX_POWER_W = 10000.0
MIN_TEMP_C = -40.0
MAX_TEMP_C = 150.0

# Assembled monotonic windows should match the catalog closely. One percent (at least one second)
# absorbs runner scheduling/rounding noise without admitting a different workload shape.
PHASE_DURATION_TOLERANCE_REL = 0.01
PHASE_DURATION_TOLERANCE_MIN_S = 1.0

# Throughput noise belongs in the noise floor. Very large throughput variation means something
# stronger: the repeated load itself was not repeatable, so thermal and power noise measured under
# it are not evidence about one fixed load. Ten percent peak-to-peak relative to the median is a
# coarse validity tripwire, deliberately separate from the 3% static noise floor.
THROUGHPUT_NOT_REPEATABLE_REL = 0.10

# Endpoint-settling evidence. BMC temperature readings are often integer Celsius, so half a degree
# is the smallest drift worth acting on after median aggregation. This is not a time-constant fit.
SETTLING_DRIFT_C = 0.5
SETTLING_MIN_SAMPLES = 6
SETTLING_MIN_SAMPLES_PER_THIRD = 2

FAMILY_ORDER = ("throughput", "fan_duty", "fan_rpm", "temperature", "temp_max", "temp_pressure",
                "power_w")
OUTCOMES = ("measured", "uncertain", "insufficient_data", "rejected")


# ---- small deterministic helpers ---------------------------------------------------------------

def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _round(value, digits=4):
    if value is None:
        return None
    found = round(float(value), digits)
    return 0.0 if found == 0 else found


def _median(values):
    return float(statistics.median(values)) if values else None


def _problem(code, detail):
    return {"code": code, "detail": detail}


def _machine_echo(machine):
    """Non-secret identity facts for an acceptance record; exact serials/GUIDs never leave the hub.

    Admission uses the full identity internally. The emitted record only needs to show which strong
    identity keys were available and which human-facing model/target context was studied: copying
    the unique values would add no cryptographic proof to an operator-attested acceptance record.
    """
    if not isinstance(machine, dict):
        return None
    echo = {key: machine[key].strip() for key in ("manufacturer", "board", "target")
            if isinstance(machine.get(key), str) and machine[key].strip()}
    strong = [key for key in ("guid", "serial")
              if isinstance(machine.get(key), str) and machine[key].strip()]
    if strong:
        echo["strong_identity"] = strong
    return echo or None


def _phase_definitions(definition):
    phases = []
    seen = set()
    for phase in (definition or {}).get("phases") or []:
        if not isinstance(phase, dict) or phase.get("kind") in seen:
            continue
        seen.add(phase.get("kind"))
        phases.append(phase)
    return phases


def _window(run, kind):
    phase = (run.get("phases") or {}).get(kind) if isinstance(run, dict) else None
    if isinstance(phase, (list, tuple)) and len(phase) == 2 and all(_finite(value) for value in phase):
        start, end = float(phase[0]), float(phase[1])
        return [start, end] if end > start else None
    return None


def _empty_thermal(seconds):
    return {"status": "no-data", "catalog_seconds": seconds, "threshold_c": SETTLING_DRIFT_C,
            "min_samples": SETTLING_MIN_SAMPLES, "entities": [], "time_constant_s": None,
            "time_constant_detail": "not estimated: this analyzer reports endpoint-settling "
                                    "evidence only, never a fitted thermal time constant"}


def _empty_phase(seconds):
    return {"catalog_seconds": seconds, "metrics": [], "thermal_settling": _empty_thermal(seconds)}


def _base_result(source, machine, workload, definition, outcome):
    phases = {}
    for phase in _phase_definitions(definition):
        phases[phase["kind"]] = _empty_phase(phase.get("seconds"))
    return {
        "schema": SCHEMA,
        "outcome": outcome,
        "usable_for_comparison": False,
        "effect_claim": {
            "status": "not_applicable",
            "detail": "a no-op variance study has no changed arm; change effectiveness and speedup "
                      "are not estimated",
        },
        "source": source,
        "machine": _machine_echo(machine),
        "workload": workload if isinstance(workload, str) else None,
        "problems": [],
        "run_counts": {"input": 0, "candidates": 0, "admitted": 0, "excluded_candidates": 0,
                       "excluded_attempts": 0, "minimum_required": MIN_RUNS},
        "admitted_runs": [],
        "excluded_runs": [],
        "excluded_attempts": [],
        "uncertainties": [],
        "validity": {"load_repeatability": {"status": "not_applicable"}},
        "phases": phases,
        "noise_floor_model": {
            "spread": "peak-to-peak range of per-run phase medians",
            "margin": "max(experiment.NOISE_FLOOR at the no-op median, observed spread)",
            "minimum_runs": "MIN_RUNS is a crude admission floor, not statistical completeness",
            "zero_spread": "zero observed spread is not zero noise; the static floor remains",
            "comparison_boundary": "experiment.compare_phase owns per-metric verdicts and already "
                                   "raises its floor by within-arm spread; these margins are "
                                   "acceptance evidence, not a new effectiveness test",
        },
    }


def _rejected(source, machine, workload, definition, problems):
    result = _base_result(source, machine, workload, definition, "rejected")
    result["problems"] = problems
    return result


def canonical_json(result):
    """The deterministic JSON form suitable for a dated acceptance record (or its diff)."""
    return json.dumps(result, sort_keys=True, separators=(",", ":"), allow_nan=False)


# ---- admission and integrity ---------------------------------------------------------------------

def _quantity(problems, code, value, low, high, label):
    if value is None:
        return
    if not _finite(value) or not low <= float(value) <= high:
        problems.append((code, f"{label} value {value!r} is outside the schema's "
                               f"{low:g}..{high:g} envelope"))


def _telemetry_integrity(run):
    """Variance-study integrity problems experiment.validate_run does not need to know about.

    The comparison validator is deliberately tolerant because partial evidence can still be shown
    to a person. Acceptance evidence is different: a malformed timestamp, non-monotonic series or
    impossible unit/value contaminates exactly the time ordering and spread the study exists to
    measure. Returns (code, detail) pairs.
    """
    problems = []
    telemetry = run.get("telemetry")
    if not isinstance(telemetry, list):
        return problems          # validate_run already reports the missing series precisely
    previous = None
    for position, sample in enumerate(telemetry, 1):
        if not isinstance(sample, dict):
            problems.append(("malformed_telemetry", f"telemetry sample {position} is not an object"))
            continue
        stamp = sample.get("t")
        if not _finite(stamp) or not MIN_EPOCH_S <= float(stamp) <= MAX_EPOCH_S:
            problems.append(("malformed_timestamp", f"telemetry sample {position} timestamp {stamp!r} "
                                                    "is not a finite epoch seconds value in the "
                                                    "expected envelope"))
        else:
            stamp = float(stamp)
            if previous is not None and stamp < previous:
                problems.append(("non_monotonic_time", f"telemetry sample {position} at {stamp:g} is "
                                                       f"before an earlier sample at {previous:g}"))
            previous = stamp
        _quantity(problems, "implausible_power", sample.get("power_w"), 0.0, MAX_POWER_W,
                  f"telemetry sample {position} power_w")
        zones = sample.get("zones")
        if zones is not None and not isinstance(zones, list):
            problems.append(("malformed_telemetry", f"telemetry sample {position} zones is not a list"))
            zones = []
        for zone_position, zone in enumerate(zones or [], 1):
            if not isinstance(zone, dict) or zone.get("zone") is None:
                problems.append(("malformed_telemetry", f"telemetry sample {position} zone entry "
                                                        f"{zone_position} is malformed"))
                continue
            label = f"telemetry sample {position} zone {zone.get('zone')}"
            _quantity(problems, "implausible_fan_duty", zone.get("duty"), 0.0, 100.0,
                      label + " duty percent")
            _quantity(problems, "implausible_fan_rpm", zone.get("rpm"), 0.0, MAX_FAN_RPM,
                      label + " rpm")
        classes = sample.get("classes")
        if classes is not None and not isinstance(classes, dict):
            problems.append(("malformed_telemetry", f"telemetry sample {position} classes is not an object"))
            classes = {}
        for name, reading in (classes or {}).items():
            if not isinstance(reading, dict):
                problems.append(("malformed_telemetry", f"telemetry sample {position} class {name!r} "
                                                        "is not an object"))
                continue
            label = f"telemetry sample {position} class {name!r}"
            _quantity(problems, "implausible_temperature", reading.get("value"), MIN_TEMP_C, MAX_TEMP_C,
                      label + " temperature")
            target, limit = reading.get("target"), reading.get("limit")
            _quantity(problems, "implausible_target_limit", target, MIN_TEMP_C, MAX_TEMP_C,
                      label + " target")
            _quantity(problems, "implausible_target_limit", limit, MIN_TEMP_C, MAX_TEMP_C,
                      label + " limit")
            if _finite(target) and _finite(limit) and float(limit) <= float(target):
                problems.append(("implausible_target_limit", f"{label} limit {limit!r} is not above "
                                                             f"target {target!r}"))
    report = run.get("report") if isinstance(run.get("report"), dict) else {}
    report_workload = report.get("workload")
    if report_workload is not None and report_workload != run.get("workload"):
        problems.append(("report_workload_mismatch", f"the report is for workload {report_workload!r}, "
                                                     f"not the run's {run.get('workload')!r}"))
    report_phases = report.get("phases") if isinstance(report.get("phases"), dict) else {}
    for kind, phase in report_phases.items():
        if isinstance(phase, dict) and phase.get("interrupted") is True:
            problems.append(("report_interrupted", f"the report marks the {kind} phase interrupted; "
                                                   "a completed-looking run is still partial evidence"))
    load = (report_phases.get("load") or {})
    if isinstance(load, dict):
        for key in ("work", "units_per_s"):
            value = load.get(key)
            if value is not None and (not _finite(value) or float(value) < 0):
                problems.append(("malformed_throughput", f"the report's load {key} value {value!r} "
                                                         "is not a finite non-negative number"))
    return problems


def _phase_shape_problems(run, definition):
    problems = []
    expected_kinds = {phase.get("kind") for phase in _phase_definitions(definition)}
    run_phases = run.get("phases") if isinstance(run.get("phases"), dict) else {}
    for kind in sorted(set(run_phases) - expected_kinds):
        if kind in domain.PHASE_KINDS:
            problems.append(("extra_phase_window", f"the run has a {kind} window that the workload "
                                                   "does not define; it is not the labelled workload shape"))
    report = run.get("report") if isinstance(run.get("report"), dict) else {}
    report_phases = report.get("phases") if isinstance(report.get("phases"), dict) else {}
    for kind in sorted(set(report_phases) - expected_kinds):
        if kind in domain.PHASE_KINDS:
            problems.append(("extra_report_phase", f"the report has a {kind} phase that the workload "
                                                   "does not define; it is not the labelled workload shape"))
    previous = None
    for phase in _phase_definitions(definition):
        kind, expected = phase.get("kind"), phase.get("seconds")
        window = _window(run, kind)
        if window is None or not _finite(expected):
            continue                 # validate_run/validate_workload reports the shape problem
        expected = float(expected)
        tolerance = max(PHASE_DURATION_TOLERANCE_MIN_S, expected * PHASE_DURATION_TOLERANCE_REL)
        actual = window[1] - window[0]
        if abs(actual - expected) > tolerance:
            problems.append(("phase_duration_mismatch", f"phase {kind} lasts {actual:.3f} s, not "
                                                        f"{expected:g} s within ±{tolerance:.3f} s"))
        if previous is not None:
            previous_kind, previous_end, previous_expected = previous
            gap = window[0] - previous_end
            gap_tolerance = max(PHASE_DURATION_TOLERANCE_MIN_S,
                                max(expected, previous_expected) * PHASE_DURATION_TOLERANCE_REL)
            if gap > gap_tolerance:
                problems.append(("phase_sequence_gap", f"phase {kind} starts {gap:.3f} s after "
                                                       f"{previous_kind} ends; the catalog sequence is not "
                                                       "continuous measurement evidence"))
        previous = (kind, window[1], expected)
    return problems


def _machine_mismatch_detail(expected, actual):
    """Which strong identity facts prevent same_machine, without embedding serials in the reason."""
    if not isinstance(actual, dict):
        return "the run reports no machine identity object"
    def value(identity, key):
        found = identity.get(key) if isinstance(identity, dict) else None
        return found.strip().lower() if isinstance(found, str) and found.strip() else None
    shared_strong = [key for key in ("guid", "serial") if value(expected, key) and value(actual, key)]
    if not shared_strong:
        return "the run shares neither a system GUID nor a serial number with the study machine"
    mismatched = [key for key in ("guid", "serial", "board")
                  if value(expected, key) and value(actual, key)
                  and value(expected, key) != value(actual, key)]
    if mismatched:
        return "the run's machine identity differs in " + ", ".join(mismatched)
    return "the run's machine identity is too incomplete to prove it is the study machine"


def _candidate_outcome(run):
    return run.get("outcome") if isinstance(run, dict) else None


def _exclusion(candidate, codes, details):
    entry = {"input_index": candidate["input_index"], "outcome": _candidate_outcome(candidate.get("run")),
             "codes": sorted(set(codes)), "details": details}
    if candidate.get("arm") is not None:
        entry["arm"] = candidate.get("arm")
        entry["arm_index"] = candidate.get("arm_index")
    return entry


def _admit(candidates, machine, workload, definition, catalog):
    admitted, excluded, uncertainties = [], [], []
    for candidate in candidates:
        run = candidate.get("run")
        codes, details = [], []
        if not isinstance(run, dict):
            codes.append("malformed_run")
            details.append("the candidate run is not an object")
        elif run.get("outcome") != "completed":
            codes.append("outcome_not_completed")
            details.append(f"outcome {run.get('outcome')!r} is not completed; partial evidence never "
                           "enters a variance measurement")
        else:
            if run.get("workload") != workload:
                codes.append("workload_mismatch")
                details.append(f"run workload {run.get('workload')!r} is not the study workload "
                               f"{workload!r}")
            if not same_machine(machine, run.get("machine")):
                codes.append("machine_mismatch")
                details.append(_machine_mismatch_detail(machine, run.get("machine")))
            domain_problems = domain.validate_run(run, catalog)
            if domain_problems:
                codes.append("domain_validation")
                details.extend(domain_problems)
            for code, detail in _telemetry_integrity(run) + _phase_shape_problems(run, definition):
                codes.append(code)
                details.append(detail)
        if codes:
            excluded.append(_exclusion(candidate, codes, details))
            continue
        entry = dict(candidate)
        entry["run"] = run
        admitted.append(entry)
        clock = run.get("clock")
        if not isinstance(clock, dict) or clock.get("crosschecked") is not True:
            uncertainties.append({"scope": "run", "run": candidate["input_index"],
                                  "code": "clock_not_crosschecked", "blocking": True,
                                  "detail": "the run lacks product-path evidence that its epoch "
                                            "windows were cross-checked against monotonic time"})
    return admitted, excluded, uncertainties


def _provenance_uncertainties(admitted):
    """Cross-run proof that the admitted population really repeated one workload/bench version.

    A positive contradiction in one report (a workload echo for another workload) is rejected during
    admission. These checks cover what no single run can prove: missing echo provenance and two
    different runner versions inside the supposedly identical population. They are uncertainties,
    not silent normalizations, because the analyzer cannot know which report is the wrong one.
    """
    missing_runner, missing_workload, runners = [], [], set()
    for entry in admitted:
        report = entry["run"].get("report") if isinstance(entry["run"].get("report"), dict) else {}
        runner = report.get("runner")
        if isinstance(runner, str) and runner.strip():
            runners.add(runner.strip())
        else:
            missing_runner.append(entry["input_index"])
        if report.get("workload") is None:
            missing_workload.append(entry["input_index"])
    uncertainties = []
    if missing_runner:
        uncertainties.append({"scope": "analysis", "code": "runner_provenance_missing", "blocking": True,
                              "detail": "runner version provenance is missing from report(s) for run(s) "
                                        + ",".join(str(index) for index in missing_runner)})
    if missing_workload:
        uncertainties.append({"scope": "analysis", "code": "report_workload_provenance_missing",
                              "blocking": True,
                              "detail": "workload echo provenance is missing from report(s) for run(s) "
                                        + ",".join(str(index) for index in missing_workload)})
    if len(runners) > 1:
        uncertainties.append({"scope": "analysis", "code": "runner_version_mismatch", "blocking": True,
                              "detail": "the admitted population mixes runner versions "
                                        + ",".join(sorted(runners))})
    return uncertainties


# ---- per-run metrics and spread ------------------------------------------------------------------

def _flatten(metrics):
    rows = {}
    for family, value in (metrics or {}).items():
        if family == "samples":
            continue
        if isinstance(value, dict):
            for entity, number in value.items():
                if _finite(number):
                    rows[(family, str(entity))] = float(number)
        elif value is not None and _finite(value):
            rows[(family, None)] = float(value)
    return rows


def _family_rank(family):
    try:
        return FAMILY_ORDER.index(family)
    except ValueError:
        return len(FAMILY_ORDER)


def _static_floor(family, median):
    spec = domain.NOISE_FLOOR.get(family, {"abs": 0.0, "rel": 0.05})
    return max(float(spec.get("abs", 0.0)), float(spec.get("rel", 0.0)) * abs(median))


def _metric_rows(admitted, kind):
    values_by_key = {}
    for entry in admitted:
        metrics = domain.run_metrics(entry["run"]).get(kind) or {}
        for key, value in _flatten(metrics).items():
            values_by_key.setdefault(key, []).append({"run": entry["input_index"], "value": value})
    required = [("power_w", None)]
    if kind == "load":
        required.append(("throughput", None))
    keys = set(values_by_key) | set(required)
    ordered = sorted(keys, key=lambda item: (_family_rank(item[0]), item[0], "" if item[1] is None else item[1]))
    rows = []
    total = len(admitted)
    for family, entity in ordered:
        found = values_by_key.get((family, entity), [])
        values = [item["value"] for item in found]
        count = len(values)
        median = _median(values)
        spread = (max(values) - min(values)) if count > 1 else None
        static = _static_floor(family, median) if median is not None else None
        margin = max(static, spread) if count >= MIN_RUNS and static is not None and spread is not None else None
        coverage = "none" if not count else "complete" if count == total else "partial"
        if not count:
            status = "no-data"
        elif count < MIN_RUNS:
            status = "insufficient_data"
        elif count < total:
            status = "uncertain"
        else:
            status = "measured"
        notes = []
        if family == "power_w" and not count:
            notes.append("power absent on every run: normal no-data on hardware without power telemetry")
        zero_spread = spread == 0.0
        if zero_spread:
            notes.append("zero observed spread is not zero noise; the static floor remains in force")
        rows.append({
            "family": family,
            "entity": entity,
            "status": status,
            "coverage": coverage,
            "runs": count,
            "values": [{"run": item["run"], "value": _round(item["value"])} for item in found],
            "median": _round(median),
            "min": _round(min(values)) if count else None,
            "max": _round(max(values)) if count else None,
            "observed_spread": _round(spread),
            "static_floor": _round(static),
            "noise_floor_margin": _round(margin),
            "zero_observed_spread": bool(zero_spread),
            "notes": notes,
        })
    return rows


# ---- throughput repeatability ----------------------------------------------------------------------

def _row(rows, family, entity=None):
    for row in rows:
        if row["family"] == family and row["entity"] == entity:
            return row
    return None


def _load_repeatability(definition, metric_rows, admitted_count):
    has_load = any(phase.get("kind") == "load" for phase in _phase_definitions(definition))
    if not has_load:
        return {"status": "not_applicable", "detail": "the workload has no load phase"}
    row = _row(metric_rows.get("load") or [], "throughput")
    count = row["runs"] if row else 0
    base = {"runs": count, "static_noise_rel": domain.NOISE_FLOOR["throughput"]["rel"],
            "not_repeatable_threshold_rel": THROUGHPUT_NOT_REPEATABLE_REL}
    if not count:
        return dict(base, status="cannot_assess", median=None, spread=None, relative_spread=None,
                    detail="no throughput values: whether the repeated load stayed the same cannot be assessed")
    if count < MIN_RUNS:
        return dict(base, status="insufficient_data", median=row["median"],
                    spread=row["observed_spread"], relative_spread=None,
                    detail="fewer throughput values than the variance-study minimum")
    if count < admitted_count:
        return dict(base, status="cannot_assess", median=row["median"], spread=row["observed_spread"],
                    relative_spread=None,
                    detail="throughput is missing from some admitted runs, so repeatability cannot be assessed")
    median = float(row["median"] or 0.0)
    spread = float(row["observed_spread"] or 0.0)
    relative = spread / abs(median) if median else float("inf") if spread else 0.0
    common = dict(base, median=row["median"], spread=row["observed_spread"],
                  relative_spread=_round(relative) if math.isfinite(relative) else None)
    if median <= 0:
        return dict(common, status="not_repeatable",
                    detail="load throughput is zero, so the load did not measurably run")
    if relative <= base["static_noise_rel"]:
        return dict(common, status="repeatable",
                    detail="throughput spread is inside the static throughput noise floor")
    if relative <= THROUGHPUT_NOT_REPEATABLE_REL:
        return dict(common, status="variable",
                    detail="throughput spread exceeds the static noise floor but not the "
                           "not-repeatable tripwire; it raises the measured noise margin")
    return dict(common, status="not_repeatable",
                detail="throughput spread exceeds the not-repeatable tripwire: the load itself "
                       "was not demonstrably repeatable")


# ---- thermal endpoint-settling evidence -------------------------------------------------------------

def _temperature_points(run, kind):
    window = _window(run, kind)
    if window is None:
        return None, {}
    points = {}
    start, end = window
    for sample in run.get("telemetry") or []:
        if not isinstance(sample, dict) or not _finite(sample.get("t")):
            continue
        stamp = float(sample["t"])
        # Phase windows are adjacent, so the end instant is the next phase's start. Trend evidence
        # uses the half-open interval to avoid leaking the next phase's first sample backwards.
        if not start <= stamp < end:
            continue
        for name, reading in (sample.get("classes") or {}).items():
            if isinstance(reading, dict) and _finite(reading.get("value")):
                points.setdefault(str(name), []).append((stamp, float(reading["value"])))
    return window, points


def _endpoint_settling(points, window):
    """Medians of the first/middle/final time thirds, or None when the series cannot say."""
    if len(points) < SETTLING_MIN_SAMPLES:
        return None
    start, end = window
    span = end - start
    if span <= 0:
        return None
    thirds = [[], [], []]
    for stamp, value in sorted(points):
        fraction = (stamp - start) / span
        index = 0 if fraction < 1 / 3 else 1 if fraction < 2 / 3 else 2
        thirds[index].append(value)
    if any(len(bucket) < SETTLING_MIN_SAMPLES_PER_THIRD for bucket in thirds):
        return None
    first, middle, last = (_median(bucket) for bucket in thirds)
    late_change = last - middle
    overall_change = last - first
    return {"first_median": first, "middle_median": middle, "last_median": last,
            "late_change": late_change, "overall_change": overall_change,
            "settled": abs(late_change) <= SETTLING_DRIFT_C}


def _thermal_settling(admitted, kind, seconds):
    result = _empty_thermal(seconds)
    entities = sorted({name for entry in admitted
                       for name in (_temperature_points(entry["run"], kind)[1] or {})})
    if not entities:
        result["status"] = "no-data"
        return result
    entity_rows = []
    for entity in entities:
        run_rows = []
        for entry in admitted:
            window, points = _temperature_points(entry["run"], kind)
            series = points.get(entity, [])
            row = {"run": entry["input_index"], "samples": len(series)}
            settling = _endpoint_settling(series, window) if window is not None else None
            if settling is None:
                row.update(settled=None, reason="not enough temperature samples in each time third "
                                                "to assess endpoint drift")
            else:
                row.update({key: _round(value) if isinstance(value, float) else value
                            for key, value in settling.items()})
            run_rows.append(row)
        usable = [row for row in run_rows if row.get("settled") is not None]
        if not usable:
            status = "cannot_assess"
        elif len(usable) < len(run_rows):
            status = "mixed_evidence"
        elif all(row["settled"] for row in usable):
            status = "appears_settled"
        elif all(not row["settled"] for row in usable):
            status = "appears_unsettled"
        else:
            status = "mixed_evidence"
        entity_rows.append({"entity": entity, "status": status, "runs": run_rows})
    statuses = [row["status"] for row in entity_rows]
    if any(status == "appears_unsettled" for status in statuses):
        phase_status = "appears_inadequate"
    elif statuses and all(status == "appears_settled" for status in statuses):
        phase_status = "appears_adequate"
    elif any(status == "mixed_evidence" for status in statuses):
        phase_status = "mixed_evidence"
    else:
        phase_status = "cannot_assess"
    result.update(status=phase_status, entities=entity_rows)
    return result


# ---- run summaries and outcome ----------------------------------------------------------------------

def _run_summary(entry):
    run = entry["run"]
    windows = [_window(run, kind) for kind in domain.PHASE_KINDS]
    windows = [window for window in windows if window is not None]
    start = min((window[0] for window in windows), default=None)
    end = max((window[1] for window in windows), default=None)
    clock = run.get("clock") if isinstance(run.get("clock"), dict) else {}
    report = run.get("report") if isinstance(run.get("report"), dict) else {}
    runner = report.get("runner")
    report_workload = report.get("workload")
    summary = {"input_index": entry["input_index"], "start": _round(start), "end": _round(end),
               "duration_s": _round(end - start) if start is not None and end is not None else None,
               "samples": len(run.get("telemetry") or []),
               "runner": runner.strip() if isinstance(runner, str) and runner.strip() else None,
               "report_workload": report_workload if isinstance(report_workload, str) else None,
               "clock_crosschecked": clock.get("crosschecked") is True,
               "clock_corrected": clock.get("corrected") is True,
               "clock_offset_s": _round(clock.get("offset_s")) if _finite(clock.get("offset_s")) else None}
    if entry.get("arm") is not None:
        summary["arm"] = entry.get("arm")
        summary["arm_index"] = entry.get("arm_index")
    return summary


def _start_key(entry):
    run = entry["run"]
    starts = [window[0] for window in (_window(run, kind) for kind in domain.PHASE_KINDS) if window is not None]
    return (min(starts) if starts else float("inf"), entry["input_index"])


def _core_metric_uncertainties(admitted, definition):
    """Blocking gaps in the fan/thermal measurements a variance study exists to calibrate.

    Power is optional hardware telemetry and throughput has its own repeatability check. Fan and
    temperature evidence are different: without them there is no thermal-control noise floor to
    measure. A run can still be admitted so the gap remains visible, but the study is uncertain.
    """
    parts = []
    for phase in _phase_definitions(definition):
        kind = phase["kind"]
        incomplete = []
        for entry in admitted:
            metrics = domain.run_metrics(entry["run"]).get(kind) or {}
            missing = []
            if not metrics.get("temperature"):
                missing.append("temperature")
            if not (metrics.get("fan_duty") or metrics.get("fan_rpm")):
                missing.append("fan duty/rpm")
            if missing:
                incomplete.append(f"run {entry['input_index']} missing {' and '.join(missing)}")
        if incomplete:
            parts.append(f"{kind}: " + ", ".join(incomplete))
    if not parts:
        return []
    return [{"scope": "analysis", "code": "core_metric_incomplete", "blocking": True,
             "detail": "core fan/thermal telemetry is incomplete (" + "; ".join(parts) +
                       "); thermal-control noise cannot be acceptance-measured from this population"}]


def _analyze(candidates, machine, workload, definition, catalog, source, excluded_attempts=(),
             initial_uncertainties=()):
    result = _base_result(source, machine, workload, definition, "insufficient_data")
    admitted, excluded, uncertainties = _admit(candidates, machine, workload, definition, catalog)
    uncertainties = (list(initial_uncertainties) + uncertainties + _provenance_uncertainties(admitted)
                     + _core_metric_uncertainties(admitted, definition))
    admitted.sort(key=_start_key)
    result["run_counts"] = {"input": len(candidates) + len(excluded_attempts),
                            "candidates": len(candidates), "admitted": len(admitted),
                            "excluded_candidates": len(excluded),
                            "excluded_attempts": len(excluded_attempts),
                            "minimum_required": MIN_RUNS}
    result["admitted_runs"] = [_run_summary(entry) for entry in admitted]
    result["excluded_runs"] = excluded
    result["excluded_attempts"] = list(excluded_attempts)

    metric_rows = {}
    for phase in _phase_definitions(definition):
        kind, seconds = phase["kind"], phase.get("seconds")
        rows = _metric_rows(admitted, kind)
        metric_rows[kind] = rows
        result["phases"][kind] = {"catalog_seconds": seconds, "metrics": rows,
                                  "thermal_settling": _thermal_settling(admitted, kind, seconds)}

    repeatability = _load_repeatability(definition, metric_rows, len(admitted))
    result["validity"] = {"load_repeatability": repeatability}
    uncertainties.append({"scope": "analysis", "code": "unit_semantics_assumed", "blocking": False,
                          "detail": "values are interpreted in the experiment.py schema units; "
                                    "out-of-envelope values are rejected, but an in-envelope unit "
                                    "mistake cannot be detected from the numbers alone"})
    if repeatability.get("status") == "not_repeatable":
        uncertainties.append({"scope": "analysis", "code": "load_not_repeatable", "blocking": True,
                              "detail": repeatability.get("detail")})
    elif repeatability.get("status") in ("cannot_assess", "insufficient_data") and len(admitted) >= MIN_RUNS:
        uncertainties.append({"scope": "analysis", "code": "load_repeatability_unknown", "blocking": True,
                              "detail": repeatability.get("detail")})
    elif repeatability.get("status") == "variable":
        uncertainties.append({"scope": "analysis", "code": "load_throughput_variable", "blocking": False,
                              "detail": repeatability.get("detail")})
    result["uncertainties"] = uncertainties

    if len(admitted) < MIN_RUNS:
        result["outcome"] = "insufficient_data"
    elif any(item.get("blocking") for item in uncertainties):
        result["outcome"] = "uncertain"
    else:
        result["outcome"] = "measured"
    result["usable_for_comparison"] = result["outcome"] == "measured"
    return result


def _catalog_and_definition(workload, workload_catalog):
    catalog = domain.WORKLOADS if workload_catalog is None else workload_catalog
    definition = catalog.get(workload) if isinstance(catalog, dict) and isinstance(workload, str) else None
    return catalog, definition


def _context_problems(machine, workload, definition):
    problems = []
    has_identity = isinstance(machine, dict) and any(
        isinstance(machine.get(key), str) and machine[key].strip() for key in ("guid", "serial"))
    if not has_identity:
        problems.append(_problem("machine_context_invalid",
                                 "the study needs the expected machine identity with a GUID or serial"))
    if not domain.parse_workload(workload):
        problems.append(_problem("workload_context_invalid",
                                 "the study needs a versioned workload name like cpu-burn/1"))
    elif definition is None:
        problems.append(_problem("workload_not_in_catalog",
                                 f"workload {workload!r} is not in the catalog being used"))
    elif domain.validate_workload(definition):
        problems.extend(_problem("workload_definition_invalid", problem)
                        for problem in domain.validate_workload(definition))
    return problems


def analyze_noop_variance(runs, machine, workload, workload_catalog=None):
    """Analyze a flat sequence of repeated no-op run records.

    `machine` and `workload` are the expected identity and versioned workload, not values inferred
    from the runs. Completed valid runs that mismatch either one are excluded with precise reasons;
    they never become noise evidence. The result is JSON-serializable and deterministic for a fixed
    input. Fewer than MIN_RUNS admitted runs is always ``insufficient_data``.
    """
    source = {"kind": "runs"}
    catalog, definition = _catalog_and_definition(workload, workload_catalog)
    problems = _context_problems(machine, workload, definition)
    if not isinstance(runs, (list, tuple)):
        problems.append(_problem("runs_invalid", "runs must be a list of run records"))
    if problems:
        return _rejected(source, machine, workload, definition, problems)
    candidates = [{"input_index": index, "run": run} for index, run in enumerate(runs)]
    return _analyze(candidates, machine, workload, definition, catalog, source)


def _attempt_exclusion(index, attempt):
    if not isinstance(attempt, dict):
        return {"attempt_index": index, "outcome": None, "codes": ["malformed_attempt"],
                "details": ["the orchestrator attempt record is not an object"]}
    entry = {"attempt_index": index, "outcome": attempt.get("outcome"),
             "codes": ["orchestrator_attempt_not_measured"],
             "details": [attempt.get("reason") or "the orchestrator recorded this attempt outside "
                         "the completed-run arms"]}
    if attempt.get("arm") is not None:
        entry["arm"] = attempt.get("arm")
    if attempt.get("index") is not None:
        entry["run_index"] = attempt.get("index")
    return entry


def _collection_uncertainties(record):
    """Whether the product record's configured no-op collection has actually finished.

    The arms are the evidence of completed runs. A record still short of its configured
    runs-per-arm can be inspected descriptively, but it is not acceptance-grade variance evidence
    yet; overfilled arms are likewise a record-integrity uncertainty, never silently normalized.
    """
    expected = record.get("runs_per_arm")
    if not isinstance(expected, int) or isinstance(expected, bool) or expected < 1:
        return [{"scope": "analysis", "code": "collection_size_unknown", "blocking": True,
                 "detail": "the experiment record does not carry a positive integer runs_per_arm, "
                           "so collection completeness cannot be proven"}]
    uncertainties = []
    for arm in domain.ARMS:
        actual = len((record.get("arms") or {}).get(arm) or [])
        if actual < expected:
            uncertainties.append({"scope": "analysis", "code": "collection_incomplete", "blocking": True,
                                  "detail": f"the {arm} arm has {actual} completed-run records of "
                                            f"the configured {expected}; the study is still incomplete"})
        elif actual > expected:
            uncertainties.append({"scope": "analysis", "code": "collection_overfilled", "blocking": True,
                                  "detail": f"the {arm} arm has {actual} completed-run records for "
                                            f"a configured {expected}; the record is internally inconsistent"})
    return uncertainties


def _is_noop_change(change):
    """Whether an experiment change object means no change, allowing the orchestrator's empty fields.

    The product record normalizes every change as ``{"kind": kind, "plan": plan, "description":
    description}``. A control experiment is therefore kind ``none`` with no plan and no descriptive
    payload beyond an empty string; any additional or populated field is not exact no-op evidence.
    """
    if not isinstance(change, dict) or change.get("kind") != "none":
        return False
    for key, value in change.items():
        if key == "kind":
            continue
        if key in ("plan", "description") and value in (None, ""):
            continue
        return False
    return True


def analyze_noop_experiment(record, workload_catalog=None):
    """Analyze the completed arms of one product-path experiment whose change kind is ``none``.

    The baseline and batch arms are flattened because a no-op experiment has no change between
    them. Attempts are never promoted: they are reported in ``excluded_attempts`` with the
    orchestrator's reason, while only completed runs already admitted to the arms can become
    candidates. A record whose change kind is anything other than ``none`` is rejected rather than
    silently reinterpreted as a variance study.
    """
    machine = record.get("machine") if isinstance(record, dict) else None
    workload = record.get("workload") if isinstance(record, dict) else None
    catalog, definition = _catalog_and_definition(workload, workload_catalog)
    source = {"kind": "experiment", "id": record.get("id") if isinstance(record, dict) else None}
    if isinstance(record, dict) and isinstance(record.get("image"), str) and record["image"].strip():
        source["image"] = record["image"].strip()
    problems = [] if isinstance(record, dict) else [_problem("experiment_invalid", "the record is not an object")]
    if isinstance(record, dict):
        change = record.get("change")
        if not _is_noop_change(change):
            problems.append(_problem("not_noop_experiment",
                                     "the experiment's change is not exactly a no-op control; this is "
                                     "not a no-op variance study"))
        arms = record.get("arms")
        if not isinstance(arms, dict) or set(arms) != set(domain.ARMS) \
                or any(not isinstance(arms.get(arm), list) for arm in domain.ARMS):
            problems.append(_problem("experiment_arms_invalid",
                                     "the experiment needs exactly baseline and batch arm lists"))
    problems.extend(_context_problems(machine, workload, definition))
    if problems:
        return _rejected(source, machine, workload, definition, problems)

    candidates = []
    flattened = 0
    for arm in domain.ARMS:
        for arm_index, run in enumerate(record["arms"].get(arm) or [], 1):
            candidates.append({"input_index": flattened, "arm": arm, "arm_index": arm_index, "run": run})
            flattened += 1
    raw_attempts = record.get("attempts", [])
    if raw_attempts is None:
        raw_attempts = []
    if isinstance(raw_attempts, list):
        attempts = [_attempt_exclusion(index, attempt) for index, attempt in enumerate(raw_attempts, 1)]
    else:
        attempts = [_attempt_exclusion(1, raw_attempts)]
    return _analyze(candidates, machine, workload, definition, catalog, source,
                    excluded_attempts=attempts, initial_uncertainties=_collection_uncertainties(record))
