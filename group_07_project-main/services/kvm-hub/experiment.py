"""The measurement experiment loop's domain model and comparison engine (EXP01, umbrella issue #49;
design: plans/EXPERIMENT-LOOP-2026-12-19.md).

An experiment asks one question about one server: does change-set X improve metric M under
workload W? This module is the brain that answer is built from, and nothing else: no actuation,
no I/O, no orchestration. It validates workload definitions and run records, extracts per-phase
metrics from runs, and compares a baseline arm against a batch arm with explicit noise handling.

The honesty rules this module exists to enforce:

- Runs are never silently partial: incomplete telemetry coverage, a machine mismatch or a missing
  in-band report makes a run invalid with a stated reason, and invalid runs never enter a
  comparison.
- A difference inside the noise is reported as inconclusive, with the noise floor shown. Run-to-run
  spread within either arm raises the floor: when the baseline does not agree with itself, no
  between-arm difference smaller than that disagreement means anything.
- Verdicts are per metric, with the numbers attached — never one opaque score. A change that
  improves thermals by slowing the machine shows a throughput regression next to the fan
  improvement; the person deciding keep-or-revert sees the trade-off, not a green checkmark.

A run record (what the orchestration slice produces) looks like:

    {
      "workload": "cpu-burn/1",
      "machine": {"board": "X9DRi-LN4+", "serial": "...", "guid": "..."},
      "phases": {"settle": [start, end], "load": [start, end], "recovery": [start, end]},
      "report": {"runner": "rescue-bench/1", "phases": {"load": {"work": 12345.0, "units_per_s": 20.6}}},
      "telemetry": [{"t": ..., "power_w": 141.0,
                     "zones": [{"zone": 0, "duty": 32, "rpm": 2100}],
                     "classes": {"cpu": {"value": 65.0, "target": 70, "limit": 85}}}],
      "outcome": "completed",          # or "aborted"/"invalid", with "reason"
    }

The telemetry sample shape deliberately mirrors the fan controller's tuning history (fans.py), so
either the sidecar's history or direct get_sensors polls can feed it.
"""

import re

from thermal_tuning import same_machine

# ---- workloads -------------------------------------------------------------------------------

PHASE_KINDS = ("settle", "load", "recovery")
WORKLOAD_RE = re.compile(r"^([a-z][a-z0-9-]{0,30})/([1-9][0-9]*)$")
MAX_PHASE_S = 4 * 3600
MAX_PHASES = 6

# The first catalog (design doc): conservative, RAM-only, no disk, no network beyond the report.
# Durations are starting guesses to be validated against the thermal time constants of real runs.
WORKLOADS = {
    "cpu-burn/1": {"phases": [{"kind": "settle", "seconds": 300}, {"kind": "load", "seconds": 600},
                              {"kind": "recovery", "seconds": 300}],
                   "load": {"kind": "cpu", "workers": "all"}},
    "mem-burn/1": {"phases": [{"kind": "settle", "seconds": 300}, {"kind": "load", "seconds": 600},
                              {"kind": "recovery", "seconds": 300}],
                   "load": {"kind": "memory", "size_mib": 1024}},
    "idle/1": {"phases": [{"kind": "settle", "seconds": 600}], "load": None},
}


def parse_workload(text):
    """"cpu-burn/1" -> ("cpu-burn", 1), or None when the text is not a versioned workload name."""
    match = isinstance(text, str) and WORKLOAD_RE.match(text)
    return (match[1], int(match[2])) if match else None


def validate_workload(definition):
    """Problems with a workload definition: phases in order, known kinds, sane durations. A valid
    workload has at least one phase and at most one load phase."""
    problems = []
    phases = isinstance(definition, dict) and definition.get("phases")
    if not isinstance(phases, list) or not phases:
        return ["a workload needs a non-empty phases list"]
    if len(phases) > MAX_PHASES:
        problems.append(f"at most {MAX_PHASES} phases")
    loads = 0
    for index, phase in enumerate(phases):
        if not isinstance(phase, dict):
            problems.append(f"phase {index + 1} is not an object")
            continue
        if phase.get("kind") not in PHASE_KINDS:
            problems.append(f"phase {index + 1} kind is not one of {', '.join(PHASE_KINDS)}")
        if phase.get("kind") == "load":
            loads += 1
        seconds = phase.get("seconds")
        if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or not 10 <= seconds <= MAX_PHASE_S:
            problems.append(f"phase {index + 1} needs a duration of 10 s to {MAX_PHASE_S} s")
    if loads > 1:
        problems.append("at most one load phase")
    if loads and not definition.get("load"):
        problems.append("a load phase needs the load parameters")
    return problems


# ---- runs ------------------------------------------------------------------------------------

RUN_OUTCOMES = ("completed", "aborted", "invalid")
# Telemetry sampling is nominally 30 s (the fan controller's history interval); a coverage gap
# longer than this inside a phase means the phase is not really measured.
MAX_COVERAGE_GAP_S = 75
# How far outside a phase window a sample may sit and still count towards that window. Extraction
# uses it too: the orchestrator cannot sample at exact phase boundaries, so the nearest sample
# just outside the edge stands for the edge.
EDGE_MARGIN_S = 20


def _numeric(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _window(phase):
    """A phase window [start, end], or None when malformed."""
    if isinstance(phase, (list, tuple)) and len(phase) == 2 and all(_numeric(t) for t in phase):
        return [float(phase[0]), float(phase[1])] if phase[1] > phase[0] else None
    return None


def coverage_gaps(telemetry, window):
    """The longest stretch of `window` with no telemetry sample, counting the edges. Samples up to
    EDGE_MARGIN_S outside the window count for the edge they are nearest to. A window no sample
    covers at all is an infinite gap, however short the window: it was not measured."""
    times = sorted(sample["t"] for sample in telemetry if isinstance(sample, dict) and _numeric(sample.get("t")))
    start, end = window
    covered = [t for t in times if start - EDGE_MARGIN_S <= t <= end + EDGE_MARGIN_S]
    if not covered:
        return float("inf")
    points = [start] + [min(max(t, start), end) for t in covered] + [end]
    return max(later - earlier for earlier, later in zip(points, points[1:]))


def validate_run(run, workload_catalog=WORKLOADS):
    """Problems with one run record. An empty list means the run may enter a comparison; anything
    else means it is invalid, with the reasons for the record."""
    problems = []
    if not isinstance(run, dict):
        return ["a run is not an object"]
    name = run.get("workload")
    parsed = parse_workload(name)
    if not parsed:
        problems.append(f"workload {name!r} is not a versioned name like cpu-burn/1")
        definition = None
    else:
        definition = (workload_catalog or {}).get(name)
        if definition is None:
            problems.append(f"workload {name!r} is not in the catalog")
    machine = run.get("machine")
    if not isinstance(machine, dict) or not any(machine.get(key) for key in ("guid", "serial")):
        problems.append("a run needs a machine identity with a GUID or serial")
    windows = {}
    phases = run.get("phases")
    if not isinstance(phases, dict) or not phases:
        problems.append("a run needs its phase windows")
    else:
        order = []
        for kind, phase in phases.items():
            if kind not in PHASE_KINDS:
                problems.append(f"unknown phase kind {kind!r}")
                continue
            found = _window(phase)
            if found is None:
                problems.append(f"phase {kind} window is not [start, end] with end after start")
            else:
                windows[kind] = found
                order.append((found[0], kind))
        earlier = None
        for started, kind in sorted(order):
            if earlier is not None and started < earlier[1]:
                problems.append(f"phase {kind} overlaps the phase before it")
            earlier = windows[kind]
        if definition:
            expected = [phase["kind"] for phase in definition["phases"] if isinstance(phase, dict)]
            missing = [kind for kind in expected if kind not in windows]
            if missing:
                problems.append(f"the workload's phases are missing windows: {', '.join(sorted(set(missing)))}")
    outcome = run.get("outcome")
    if outcome not in RUN_OUTCOMES:
        problems.append(f"outcome is not one of {', '.join(RUN_OUTCOMES)}")
    telemetry = run.get("telemetry")
    if not isinstance(telemetry, list):
        problems.append("a run needs a telemetry series")
        telemetry = []
    # Coverage is a completeness claim, so it is required of a completed run only. An aborted run
    # is a legitimate record of partial evidence — often aborted because telemetry went missing —
    # and never enters a comparison either way.
    if outcome == "completed":
        report = run.get("report")
        if not isinstance(report, dict):
            problems.append("a completed run needs its in-band report")
        elif definition and definition.get("load"):
            # The runner echoes the load parameters it actually used. When the echo
            # contradicts the catalog definition the run measured something other than
            # what its workload label claims — the classic benchmark-pool poisoning.
            echo = ((report.get("phases") or {}).get("load") or {})
            if not isinstance(echo, dict):
                echo = {}
            expected = definition["load"]
            kind_echo = echo.get("load_kind")
            if kind_echo is not None and expected.get("kind") and kind_echo != expected["kind"]:
                problems.append(f"the report's load kind {kind_echo!r} does not match "
                                f"{name}'s {expected['kind']!r}")
            size_echo = echo.get("size_mib")
            if size_echo is not None and expected.get("size_mib") is not None and size_echo != expected["size_mib"]:
                problems.append(f"the report's memory size {size_echo!r} does not match "
                                f"{name}'s {expected['size_mib']!r}")
        for kind, window in windows.items():
            gap = coverage_gaps(telemetry, window)
            if gap > MAX_COVERAGE_GAP_S:
                shown = "no samples cover it at all" if gap == float("inf") else f"a {round(gap)} s gap"
                problems.append(f"telemetry in the {kind} phase has {shown} "
                                f"(over {MAX_COVERAGE_GAP_S} s): the phase is not really measured")
    return problems


# ---- metric extraction -----------------------------------------------------------------------


def _median(values):
    ordered = sorted(values)
    count = len(ordered)
    if not count:
        return None
    middle = count // 2
    return ordered[middle] if count % 2 else (ordered[middle - 1] + ordered[middle]) / 2


def _samples_in(telemetry, window):
    start, end = window
    return [sample for sample in telemetry
            if isinstance(sample, dict) and _numeric(sample.get("t")) and start - EDGE_MARGIN_S <= sample["t"] <= end + EDGE_MARGIN_S]


def phase_metrics(run, kind):
    """What one phase of one run measured, or None when the run has no such phase window. Samples
    are aggregated by median: a median shrugs off single bad reads, which BMC sensors produce."""
    window = _window((run.get("phases") or {}).get(kind))
    if window is None:
        return None
    samples = _samples_in(run.get("telemetry") or [], window)
    duties, rpms, temperatures, pressures, power = {}, {}, {}, {}, []
    for sample in samples:
        if _numeric(sample.get("power_w")):
            power.append(float(sample["power_w"]))
        for zone in sample.get("zones") or []:
            if not isinstance(zone, dict) or zone.get("zone") is None:
                continue
            key = str(zone["zone"])
            if _numeric(zone.get("duty")):
                duties.setdefault(key, []).append(float(zone["duty"]))
            if _numeric(zone.get("rpm")):
                rpms.setdefault(key, []).append(float(zone["rpm"]))
        for name, reading in (sample.get("classes") or {}).items():
            if not isinstance(reading, dict) or not _numeric(reading.get("value")):
                continue
            temperatures.setdefault(str(name), []).append(float(reading["value"]))
            target, limit = reading.get("target"), reading.get("limit")
            if _numeric(target) and _numeric(limit) and limit > target:
                pressures.setdefault(str(name), []).append((float(reading["value"]) - target) / (limit - target))
    metrics = {
        "samples": len(samples),
        "fan_duty": {key: round(_median(values), 2) for key, values in sorted(duties.items())},
        "fan_rpm": {key: round(_median(values)) for key, values in sorted(rpms.items())},
        "temperature": {key: round(_median(values), 2) for key, values in sorted(temperatures.items())},
        "temp_max": {key: round(max(values), 2) for key, values in sorted(temperatures.items())},
        "temp_pressure": {key: round(_median(values), 3) for key, values in sorted(pressures.items())},
        "power_w": round(_median(power), 1) if power else None,
    }
    if kind == "load":
        report = (run.get("report") or {}).get("phases", {}).get("load") or {}
        if _numeric(report.get("units_per_s")):
            metrics["throughput"] = float(report["units_per_s"])
        elif _numeric(report.get("work")):
            metrics["throughput"] = float(report["work"]) / (window[1] - window[0])
    return metrics


def run_metrics(run):
    """Per-phase-kind metrics of one run."""
    metrics = {}
    for kind in PHASE_KINDS:
        found = phase_metrics(run, kind)
        if found is not None:
            metrics[kind] = found
    return metrics


# ---- comparison ------------------------------------------------------------------------------

# What "better" means per metric family, and the static noise floor below which a difference is
# never called significant: a minimum absolute step and a minimum fraction of the baseline.
# Run-to-run spread inside either arm raises the floor further (compare()).
DIRECTION = {"throughput": +1, "fan_duty": -1, "fan_rpm": -1, "power_w": -1, "temperature": -1,
             "temp_pressure": -1, "temp_max": -1}
NOISE_FLOOR = {
    "throughput": {"abs": 0.0, "rel": 0.03},
    "fan_duty": {"abs": 3.0, "rel": 0.10},      # percentage points; BMC duty steps are coarse
    "fan_rpm": {"abs": 150.0, "rel": 0.10},
    "power_w": {"abs": 5.0, "rel": 0.05},
    "temperature": {"abs": 2.0, "rel": 0.0},    # 2 °C; sensor resolution alone is often 1 °C
    "temp_max": {"abs": 2.0, "rel": 0.0},
    "temp_pressure": {"abs": 0.05, "rel": 0.0},
}
VERDICTS = ("improvement", "regression", "inconclusive", "no-data")


def _flatten(metrics):
    """run_metrics()' nested shape -> flat {family, entity, value} rows for comparison."""
    rows = []
    for family, value in metrics.items():
        if family in ("samples",):
            continue
        if isinstance(value, dict):
            for entity, number in value.items():
                rows.append({"family": family, "entity": str(entity), "value": number})
        elif value is not None:
            rows.append({"family": family, "entity": None, "value": value})
    return rows


def _arm_values(runs, kind):
    """Per run: the flat metric rows of one phase kind, for the completed valid runs of an arm."""
    return [_flatten((run_metrics(run).get(kind)) or {}) for run in runs]


def compare_phase(baseline_runs, batch_runs, kind):
    """Compare one phase kind across the two arms. Every row carries both arms' medians, spreads
    and run counts, the noise floor applied and the verdict, so a reader never has to trust a
    bare word."""
    rows = []
    base_rows, batch_rows = _arm_values(baseline_runs, kind), _arm_values(batch_runs, kind)
    keys = sorted({(row["family"], row["entity"]) for rows_ in base_rows + batch_rows for row in rows_},
                  key=lambda item: (item[0], item[1] or ""))
    for family, entity in keys:
        def arm(rows_per_run):
            values = []
            for rows_ in rows_per_run:
                found = [row["value"] for row in rows_ if row["family"] == family and row["entity"] == entity]
                if found:
                    values.append(found[0])
            return values

        baseline, batch = arm(base_rows), arm(batch_rows)
        entry = {"family": family, "entity": entity, "phase": kind,
                 "baseline": {"runs": len(baseline), "median": _median(baseline),
                              "spread": (max(baseline) - min(baseline)) if len(baseline) > 1 else None},
                 "batch": {"runs": len(batch), "median": _median(batch),
                           "spread": (max(batch) - min(batch)) if len(batch) > 1 else None}}
        base_median, batch_median = entry["baseline"]["median"], entry["batch"]["median"]
        if base_median is None or batch_median is None:
            entry["verdict"] = "no-data"
            rows.append(entry)
            continue
        floor_spec = NOISE_FLOOR.get(family, {"abs": 0.0, "rel": 0.05})
        floor = max(floor_spec["abs"], floor_spec["rel"] * abs(base_median))
        for spread in (entry["baseline"]["spread"], entry["batch"]["spread"]):
            if spread is not None:
                floor = max(floor, spread)
        delta = batch_median - base_median
        entry.update(delta=round(delta, 4), floor=round(floor, 4))
        direction = DIRECTION.get(family, -1)
        if abs(delta) <= floor:
            entry["verdict"] = "inconclusive"
        elif delta * direction > 0:
            entry["verdict"] = "improvement"
        else:
            entry["verdict"] = "regression"
        rows.append(entry)
    return rows


def compare_runs(baseline_runs, batch_runs):
    """The per-metric verdicts of a batch arm against its baseline, phase by phase. Both arms must
    be lists of valid completed runs for the same workload on the same machine — check with
    validate_run() and the experiment rules first; invalid input here is a programming error, so
    what does not belong is dropped and noted in `dropped`."""
    valid_baseline = [run for run in baseline_runs if not validate_run(run) and run.get("outcome") == "completed"]
    valid_batch = [run for run in batch_runs if not validate_run(run) and run.get("outcome") == "completed"]
    phases = sorted({kind for run in valid_baseline + valid_batch for kind in run_metrics(run)},
                    key=PHASE_KINDS.index)
    return {
        "phases": {kind: compare_phase(valid_baseline, valid_batch, kind) for kind in phases},
        "dropped": {"baseline": len(baseline_runs) - len(valid_baseline),
                    "batch": len(batch_runs) - len(valid_batch)},
    }


def summarize(comparison):
    """A rollup that never hides a trade-off: clean-improvement only when nothing regresses,
    clean-regression only when nothing improves, trade-off when both happen, inconclusive when
    nothing is significant anywhere."""
    improvements, regressions, inconclusive, no_data = 0, 0, 0, 0
    for rows in (comparison.get("phases") or {}).values():
        for row in rows:
            if row.get("verdict") == "improvement":
                improvements += 1
            elif row.get("verdict") == "regression":
                regressions += 1
            elif row.get("verdict") == "inconclusive":
                inconclusive += 1
            else:
                no_data += 1
    if improvements and regressions:
        result = "trade-off"
    elif regressions:
        result = "clean-regression"
    elif improvements:
        result = "clean-improvement"
    elif inconclusive:
        result = "inconclusive"
    else:
        result = "no-data"
    return {"result": result, "improvements": improvements, "regressions": regressions,
            "inconclusive": inconclusive, "no_data": no_data}


# ---- experiments -----------------------------------------------------------------------------

EXPERIMENT_STATES = ("proposed", "collecting-baseline", "awaiting-change", "collecting-batch",
                     "comparing", "awaiting-decision", "kept", "reverted", "inconclusive",
                     "abandoned")
FINAL_STATES = ("kept", "reverted", "inconclusive", "abandoned")
ARMS = ("baseline", "batch")


def validate_experiment(experiment):
    """Problems with an experiment record: one workload, one machine, arms of runs that belong to
    it. The change-set is a bios or thermal plan reference; the experiment itself never mutates."""
    problems = []
    if not isinstance(experiment, dict):
        return ["an experiment is not an object"]
    if experiment.get("state") not in EXPERIMENT_STATES:
        problems.append(f"state is not one of {', '.join(EXPERIMENT_STATES)}")
    if not parse_workload(experiment.get("workload")):
        problems.append("an experiment needs a versioned workload")
    machine = experiment.get("machine")
    if not isinstance(machine, dict) or not any(machine.get(key) for key in ("guid", "serial")):
        problems.append("an experiment needs the machine it is bound to (GUID or serial)")
    arms = experiment.get("arms")
    if not isinstance(arms, dict) or any(key not in ARMS for key in arms):
        problems.append("arms is exactly baseline and batch")
        arms = {}
    for arm in ARMS:
        runs = arms.get(arm)
        if runs is None:
            continue
        if not isinstance(runs, list):
            problems.append(f"the {arm} arm is not a list of runs")
            continue
        for index, run in enumerate(runs):
            for problem in validate_run(run):
                problems.append(f"{arm} run {index + 1}: {problem}")
            if run.get("workload") != experiment.get("workload"):
                problems.append(f"{arm} run {index + 1} uses a different workload than the experiment")
            if isinstance(machine, dict) and isinstance(run.get("machine"), dict) and \
                    not same_machine(machine, run["machine"]):
                problems.append(f"{arm} run {index + 1} is not the experiment's machine")
    return problems


def compare_experiment(experiment):
    """The comparison of an experiment's batch arm against its baseline, with the validation
    problems that stand in the way. `problems` non-empty means the verdicts must not be acted on:
    they are still computed from whatever valid runs exist, so a person can look at partial
    evidence without the machinery ever treating it as a result."""
    problems = validate_experiment(experiment)
    arms = experiment.get("arms") if isinstance(experiment, dict) else None
    baseline = (arms or {}).get("baseline") or []
    batch = (arms or {}).get("batch") or []
    comparison = compare_runs(baseline, batch)
    return {"problems": problems, "comparison": comparison, "summary": summarize(comparison)}
