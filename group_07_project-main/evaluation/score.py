#!/usr/bin/env python3
"""Score recorded fault runs without manufacturing hardware evidence."""

import argparse
import importlib.util
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys


class EvaluationError(Exception):
    pass


def known_test_ids():
    """Test IDs the triage agent can emit, or None if its catalog cannot be read."""
    source = Path(__file__).resolve().parents[1] / "agent" / "triage.py"
    try:
        spec = importlib.util.spec_from_file_location("kvm_triage_catalog", source)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return sorted(module.TESTS)
    except (OSError, AttributeError, ImportError, SyntaxError):
        return None


def timestamp(value, field):
    if not isinstance(value, str):
        raise EvaluationError(f"{field} must be a UTC timestamp")
    try:
        result = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as error:
        raise EvaluationError(f"{field} must be YYYY-MM-DDTHH:MM:SSZ") from error
    return result


def slug(value, field):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", value):
        raise EvaluationError(f"{field} must be a short lowercase identifier")
    return value


# Optional stage times (hub-recorded runs carry them): interval name -> (from field, to field).
STAGES = (("detection_s", "fault_injected_at", "detected_at"),
          ("approval_s", "detected_at", "approved_at"),
          ("action_s", "approved_at", "action_at"),
          ("verification_s", "action_at", "recovered_at"))


def intervals(run, start, end):
    """Seconds between the stages whose times the run records; the stages must be in order."""
    times = {"fault_injected_at": start, "recovered_at": end}
    previous = "fault_injected_at"
    for field in ("detected_at", "approved_at", "action_at"):
        if run.get(field) is not None:
            times[field] = timestamp(run[field], field)
            if not start <= times[field] <= end:
                raise EvaluationError(f"{field} must fall between injection and recovery")
            if times[field] < times[previous]:
                raise EvaluationError(f"{field} must not be earlier than {previous}")
            previous = field
    result = {}
    for name, first, second in STAGES:
        if first in times and second in times:
            seconds = (times[second] - times[first]).total_seconds()
            result[name] = int(seconds)
    return result


COHORTS = ("operator", "agent_assisted", "agent_unassisted")
CONTEXT_FIELDS = ("scenario_key", "environment", "outcome_criterion", "boot_mode", "link")
INTERVENTION_OUTCOMES = ("intervention", "operator_intervention", "takeover", "operator_takeover")


def _extract_optional(entry, record, field):
    in_entry = field in entry and entry[field] is not None
    in_record = record is not None and field in record and record[field] is not None
    if in_entry and in_record and entry[field] != record[field]:
        raise EvaluationError(f"incomplete {field} disagrees with nested record")
    if in_entry:
        return entry[field]
    if in_record:
        return record[field]
    return None


def incomplete_run(entry):
    if not isinstance(entry, dict):
        raise EvaluationError("each incomplete run must be an object")
    reasons = entry.get("reasons")
    if not isinstance(reasons, list) or not 1 <= len(reasons) <= 16 or any(
            not isinstance(item, str) or not 1 <= len(item) <= 256 for item in reasons):
        raise EvaluationError("an incomplete run needs 1 to 16 reasons")
    record = entry.get("record")
    if record is not None and not isinstance(record, dict):
        raise EvaluationError("incomplete record must be an object")
    result = {"scenario_id": slug(entry.get("scenario_id"), "incomplete scenario_id"), "reasons": reasons}
    mode = _extract_optional(entry, record, "mode")
    if mode is not None:
        if mode not in ("hardware", "replay"):
            raise EvaluationError("incomplete mode must be hardware or replay")
        result["mode"] = mode
    cohort = _extract_optional(entry, record, "cohort")
    if cohort is not None:
        if cohort not in COHORTS:
            raise EvaluationError("incomplete cohort must be operator, agent_assisted or agent_unassisted")
        result["cohort"] = cohort
    outcome = _extract_optional(entry, record, "outcome")
    if outcome is not None:
        if not isinstance(outcome, str) or not 1 <= len(outcome) <= 64:
            raise EvaluationError("incomplete outcome must be a short text")
        result["outcome"] = outcome
    intervention = _extract_optional(entry, record, "intervention")
    if intervention is not None:
        if not isinstance(intervention, bool):
            raise EvaluationError("incomplete intervention must be a boolean")
        result["intervention"] = intervention
    evidence = _extract_optional(entry, record, "evidence")
    if evidence is not None:
        if not isinstance(evidence, list) or not 1 <= len(evidence) <= 32 or any(
                not isinstance(item, str) or not 1 <= len(item) <= 256 for item in evidence):
            raise EvaluationError("incomplete evidence must contain 1 to 32 nonempty references")
        result["evidence"] = evidence
    for field in CONTEXT_FIELDS:
        value = _extract_optional(entry, record, field)
        if value is not None:
            result[field] = slug(value, f"incomplete {field}")
    return result


def score_run(run):
    if not isinstance(run, dict):
        raise EvaluationError("each run must be an object")
    scenario = slug(run.get("scenario_id"), "scenario_id")
    mode = run.get("mode")
    if mode not in ("hardware", "replay"):
        raise EvaluationError("mode must be hardware or replay")
    start = timestamp(run.get("fault_injected_at"), "fault_injected_at")
    end = timestamp(run.get("recovered_at"), "recovered_at")
    elapsed = (end - start).total_seconds()
    if elapsed < 0 or elapsed > 86400:
        raise EvaluationError("recovery must follow injection within 24 hours")
    expected = run.get("expected_first_tests")
    if not isinstance(expected, list) or not 1 <= len(expected) <= 16:
        raise EvaluationError("expected_first_tests must contain 1 to 16 test IDs")
    expected = [slug(item, "expected_first_tests item") for item in expected]
    first = run.get("agent_first_test")
    if first is not None:
        first = slug(first, "agent_first_test")
    evidence = run.get("evidence")
    if not isinstance(evidence, list) or not 1 <= len(evidence) <= 32 or any(
            not isinstance(item, str) or not 1 <= len(item) <= 256 for item in evidence):
        raise EvaluationError("evidence must contain 1 to 32 nonempty references")
    outcome = run.get("outcome")
    if outcome is not None and (not isinstance(outcome, str) or not 1 <= len(outcome) <= 64):
        raise EvaluationError("outcome must be a short text")
    operator_first = run.get("operator_first_test")
    if operator_first is not None:
        operator_first = slug(operator_first, "operator_first_test")
    cohort = run.get("cohort")
    if cohort is not None and cohort not in ("operator", "agent_assisted", "agent_unassisted"):
        raise EvaluationError("cohort must be operator, agent_assisted or agent_unassisted")
    verified = run.get("verified_resolution")
    if verified is not None and not isinstance(verified, bool):
        raise EvaluationError("verified_resolution must be a boolean")
    intervention = run.get("intervention")
    if intervention is not None and not isinstance(intervention, bool):
        raise EvaluationError("intervention must be a boolean")
    metadata = {}
    for field in CONTEXT_FIELDS:
        value = run.get(field)
        metadata[field] = slug(value, field) if value is not None else None
    result = {"scenario_id": scenario, "mode": mode, "time_to_recovery_s": int(elapsed),
              "expected_first_tests": expected, "agent_first_test": first,
              "first_test_correct": first in expected if first is not None else None,
              "operator_first_test": operator_first,
              "operator_first_test_correct": operator_first in expected if operator_first is not None else None,
              "cohort": cohort, "verified_resolution": verified, **metadata,
              "evidence": evidence}
    if intervention is not None:
        result["intervention"] = intervention
    stages = intervals(run, start, end)
    if stages:
        result["intervals_s"] = stages
    if outcome is not None:
        result["outcome"] = outcome
    return result


def first_test_stats(runs):
    results = [run["first_test_correct"] for run in runs if run["first_test_correct"] is not None]
    return len(results), (sum(results) / len(results) if results else None)


def median(values):
    values = sorted(values)
    if not values:
        return None
    middle = len(values) // 2
    return values[middle] if len(values) % 2 else (values[middle - 1] + values[middle]) / 2


def choice_stats(rows, first_field, correct_field, catalog):
    observed = [row for row in rows if row[first_field] is not None]
    comparable = []
    for row in observed:
        comparable_evidence = (catalog is not None and row[first_field] in catalog
                               and all(test in catalog for test in row["expected_first_tests"]))
        if comparable_evidence:
            comparable.append(row[correct_field])
    return {"count": len(observed), "comparable_count": len(comparable),
            "uncomparable_count": len(observed) - len(comparable),
            "correct_count": sum(comparable),
            "correct_rate": (sum(comparable) / len(comparable) if comparable else None)}


def _is_intervention(row):
    if row.get("intervention") is True:
        return True
    outcome = row.get("outcome")
    return isinstance(outcome, str) and outcome.strip().lower().replace("-", "_") in INTERVENTION_OUTCOMES


def cohort_report(rows, catalog, incomplete_rows=()):
    verified_true = sum(row["verified_resolution"] is True for row in rows)
    verified_false = sum(row["verified_resolution"] is False for row in rows)
    verified_known = verified_true + verified_false
    attempt_count = len(rows) + len(incomplete_rows)
    outcome_counts = {}
    for row in rows:
        label = row.get("outcome") or "completed"
        outcome_counts[label] = outcome_counts.get(label, 0) + 1
    for row in incomplete_rows:
        label = row.get("outcome") or "incomplete"
        outcome_counts[label] = outcome_counts.get(label, 0) + 1
    intervention_count = sum(_is_intervention(row) for row in rows) + sum(
        _is_intervention(row) for row in incomplete_rows)
    phases = {}
    for name, _, _ in STAGES:
        values = [row.get("intervals_s", {}).get(name) for row in rows]
        present = [value for value in values if value is not None]
        phases[name] = {"count": len(present), "missing_count": len(rows) - len(present),
                        "median_s": median(present), "unit": "seconds"}
    evidence = {row["scenario_id"]: row["evidence"] for row in rows}
    incomplete_summary = []
    for row in incomplete_rows:
        if "evidence" in row:
            evidence[row["scenario_id"]] = row["evidence"]
        item = {"scenario_id": row["scenario_id"], "reasons": row["reasons"]}
        if "outcome" in row:
            item["outcome"] = row["outcome"]
        if "intervention" in row:
            item["intervention"] = row["intervention"]
        incomplete_summary.append(item)
    return {"run_count": len(rows),
            "completed_count": len(rows),
            "incomplete_count": len(incomplete_rows),
            "attempt_count": attempt_count,
            "completion_rate": (len(rows) / attempt_count if attempt_count else None),
            "intervention_count": intervention_count,
            "outcome_counts": dict(sorted(outcome_counts.items())),
            "incomplete_runs": incomplete_summary,
            "operator_first_choice": choice_stats(rows, "operator_first_test", "operator_first_test_correct", catalog),
            "agent_first_choice": choice_stats(rows, "agent_first_test", "first_test_correct", catalog),
            "verified_resolution": {"verified_count": verified_true, "not_verified_count": verified_false,
                                    "missing_count": len(rows) - verified_known,
                                    "rate_when_recorded": verified_true / verified_known if verified_known else None,
                                    "rate_over_attempts": verified_true / attempt_count if attempt_count else None},
            "time_to_recovery": {"count": len(rows), "median_s": median(row["time_to_recovery_s"] for row in rows),
                                 "unit": "seconds"},
            "phases": phases,
            "evidence": evidence}


def context_figures(rows, field):
    grouped = {}
    missing = 0
    for row in rows:
        value = row[field]
        if value is None:
            missing += 1
            continue
        grouped.setdefault(value, []).append(row)
    return {"missing_count": missing,
            "values": {value: {"run_count": len(items),
                               "median_time_to_recovery_s": median(row["time_to_recovery_s"] for row in items),
                               "verified_count": sum(row["verified_resolution"] is True for row in items),
                               "evidence": {row["scenario_id"]: row["evidence"] for row in items}}
                       for value, items in sorted(grouped.items())}}


def comparison_key(row):
    values = (row["scenario_key"], row["environment"], row["outcome_criterion"])
    return values if all(values) else None


def pair_comparison(operator, agent):
    phases = {}
    operator_phases = operator.get("intervals_s", {})
    agent_phases = agent.get("intervals_s", {})
    for name, _, _ in STAGES:
        if name in operator_phases and name in agent_phases:
            phases[name] = {"operator_s": operator_phases[name], "agent_s": agent_phases[name],
                            "agent_minus_operator_s": agent_phases[name] - operator_phases[name],
                            "unit": "seconds"}
    return {"scenario_key": operator["scenario_key"], "environment": operator["environment"],
            "outcome_criterion": operator["outcome_criterion"],
            "operator_scenario_id": operator["scenario_id"], "agent_scenario_id": agent["scenario_id"],
            "agent_cohort": agent["cohort"],
            "operator_time_to_recovery_s": operator["time_to_recovery_s"],
            "agent_time_to_recovery_s": agent["time_to_recovery_s"],
            "agent_minus_operator_time_to_recovery_s": agent["time_to_recovery_s"] - operator["time_to_recovery_s"],
            "phases": phases, "operator_evidence": operator["evidence"], "agent_evidence": agent["evidence"]}


def matched_comparisons(rows, incomplete=()):
    candidates = []
    excluded = []
    replay_excluded = 0
    for row in rows:
        if row["mode"] == "replay":
            replay_excluded += 1
            continue
        key = comparison_key(row)
        if row["cohort"] not in COHORTS or key is None:
            excluded.append({"scenario_id": row["scenario_id"], "reason": "missing_cohort_or_comparison_metadata"})
            continue
        candidates.append((key, row))
    for row in incomplete:
        if row.get("mode") == "replay":
            replay_excluded += 1
            continue
        if row.get("mode") == "hardware":
            entry = {"scenario_id": row["scenario_id"], "reason": "incomplete_run"}
            for field in ("scenario_key", "environment", "outcome_criterion"):
                if field in row:
                    entry[field] = row[field]
            excluded.append(entry)
    groups = {}
    for key, row in candidates:
        groups.setdefault(key, []).append(row)
    pairs = []
    for (scenario_key, environment, criterion), items in sorted(groups.items()):
        operators = [row for row in items if row["cohort"] == "operator"]
        agents = [row for row in items if row["cohort"] != "operator"]
        if len(operators) == 1 and len(agents) == 1:
            pairs.append(pair_comparison(operators[0], agents[0]))
            continue
        if len(operators) > 1 or len(agents) > 1:
            reason = "ambiguous_multiple_matching_runs"
        elif not operators:
            reason = "missing_operator_baseline"
        else:
            reason = "missing_agent_run"
        for row in items:
            excluded.append({"scenario_id": row["scenario_id"], "scenario_key": scenario_key,
                             "environment": environment, "outcome_criterion": criterion, "reason": reason})
    deltas = [pair["agent_minus_operator_time_to_recovery_s"] for pair in pairs]
    phase_deltas = {}
    for name, _, _ in STAGES:
        values = [pair["phases"][name]["agent_minus_operator_s"] for pair in pairs if name in pair["phases"]]
        phase_deltas[name] = {"pair_count": len(values), "median_agent_minus_operator_s": median(values),
                              "unit": "seconds"}
    return {"status": "available" if pairs else "unavailable_no_matched_pairs",
            "matched_pair_count": len(pairs), "pairs": pairs,
            "median_agent_minus_operator_time_to_recovery_s": median(deltas),
            "phase_comparisons": phase_deltas, "excluded_records": excluded,
            "excluded_record_count": len(excluded), "replay_excluded_count": replay_excluded,
            "speedup_claim": "not_computed"}


def wider_evaluation(rows, catalog, incomplete=()):
    hardware = [row for row in rows if row["mode"] == "hardware"]
    completed_cohorts = {"hardware": {}, "replay": {}}
    incomplete_cohorts = {"hardware": {}, "replay": {}}
    unclassified_incomplete = []
    for row in rows:
        completed_cohorts[row["mode"]].setdefault(row["cohort"] or "unspecified", []).append(row)
    for row in incomplete:
        mode = row.get("mode")
        if mode in ("hardware", "replay"):
            incomplete_cohorts[mode].setdefault(row.get("cohort") or "unspecified", []).append(row)
        else:
            unclassified_incomplete.append(row)
    cohorts = {}
    for mode in ("hardware", "replay"):
        names = sorted(set(completed_cohorts[mode]) | set(incomplete_cohorts[mode]))
        cohorts[mode] = {
            name: cohort_report(completed_cohorts[mode].get(name, ()), catalog,
                                incomplete_cohorts[mode].get(name, ()))
            for name in names
        }
    return {"boundary": "wider evaluation only; binding M8 acceptance remains the separate hardware review",
            "cohorts": cohorts,
            "unclassified_incomplete": unclassified_incomplete,
            "matched_operator_agent_comparison": matched_comparisons(rows, incomplete),
            "boot_mode_figures": context_figures(hardware, "boot_mode"),
            "link_figures": context_figures(hardware, "link")}


def review_cases(pairs, catalog):
    """Count observed choices separately from choices comparable to the current catalog."""
    cases = []
    faults = set()
    for raw, run in pairs:
        fault = raw.get("fault")
        if isinstance(fault, str):
            fault = fault.strip().lower().replace("-", "_")
        if not isinstance(fault, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_]{0,63}", fault):
            fault = None
        if fault:
            faults.add(fault)
        first = run["agent_first_test"]
        used = set(run["expected_first_tests"])
        if first is not None:
            used.add(first)
        unknown = sorted(used.difference(catalog)) if catalog is not None else None
        comparable = first is not None and unknown == []
        cases.append({"scenario_id": run["scenario_id"], "fault": fault, "evidence": run["evidence"],
                      "agent_first_test": first, "unrecognized_test_ids": unknown,
                      "comparable": comparable, "accepted": run["first_test_correct"] if comparable else None})
    total = len(cases)
    observed = sum(case["agent_first_test"] is not None for case in cases)
    compared = sum(case["comparable"] for case in cases)
    accepted = sum(case["accepted"] is True for case in cases)
    return {"cases": cases, "run_count": total, "fault_classes": sorted(faults),
            "distinct_fault_count": len(faults), "observed_count": observed, "comparable_count": compared,
            "accepted_count": accepted, "first_test_coverage": observed / total if total else None,
            "comparable_coverage": compared / total if total else None,
            "accuracy_among_comparable": accepted / compared if compared else None}


def score(document):
    if not isinstance(document, dict) or not isinstance(document.get("runs"), list):
        raise EvaluationError("input must contain a runs array")
    runs = [score_run(run) for run in document["runs"]]
    unfinished = document.get("incomplete", [])
    if not isinstance(unfinished, list):
        raise EvaluationError("incomplete must be an array")
    unfinished = [incomplete_run(entry) for entry in unfinished]
    ids = [run["scenario_id"] for run in runs + unfinished]
    if len(ids) != len(set(ids)):
        raise EvaluationError("scenario IDs must be unique")
    replay = [run for run in runs if run["mode"] == "replay"]
    hardware_all = [run for run in runs if run["mode"] == "hardware"]
    # Explicit operator baselines belong to the wider comparison, not the M8 agent-trial counts.
    hardware = [run for run in hardware_all if run["cohort"] != "operator"]
    hardware_count, hardware_rate = first_test_stats(hardware)
    replay_count, replay_rate = first_test_stats(replay)
    recovery = sorted(run["time_to_recovery_s"] for run in hardware)
    middle = len(recovery) // 2
    median = None if not recovery else (
        recovery[middle] if len(recovery) % 2 else (recovery[middle - 1] + recovery[middle]) / 2)
    # An expected or recorded ID the agent cannot emit usually means a typo or an
    # older vocabulary; it would silently count as a wrong first choice. Operator
    # first-choice IDs are checked against the same catalog.
    catalog = known_test_ids()
    used = {test for run in runs for test in run["expected_first_tests"]}
    used.update(run["agent_first_test"] for run in runs if run["agent_first_test"] is not None)
    used.update(run["operator_first_test"] for run in runs if run["operator_first_test"] is not None)
    review = {
        "hardware": review_cases(((raw, row) for raw, row in zip(document["runs"], runs)
                                  if row["mode"] == "hardware" and row["cohort"] != "operator"), catalog),
        "replay": review_cases(((raw, row) for raw, row in zip(document["runs"], runs)
                                if row["mode"] == "replay"), catalog),
    }
    # A run file cannot certify its own provenance or substitute for the operator's review.
    review["catalog_available"] = catalog is not None
    review["hardware_cases_awaiting_review"] = [row["scenario_id"] for row in hardware]
    review["human_review_count_pending"] = len(hardware)
    review["incomplete"] = unfinished
    return {"runs": runs, "review": review, "wider_evaluation": wider_evaluation(runs, catalog, unfinished), "summary": {
        "hardware_median_time_to_recovery_s": median,
        "unrecognized_test_ids": None if catalog is None else sorted(used - set(catalog)),
        "run_count": len(runs), "hardware_run_count": len(hardware),
        "operator_baseline_count": len(hardware_all) - len(hardware),
        # Runs recorded but not scorable (no recovery, missing times): reported, never dropped silently.
        "incomplete_run_count": len(unfinished), "incomplete_runs": unfinished,
        "minimum_hardware_runs_recorded": len(hardware) >= 2,
        "agent_first_tests_recorded_for_hardware": len(hardware) >= 2 and hardware_count == len(hardware),
        "hardware_first_test_count": hardware_count,
        "agent_first_test_correct_rate": hardware_rate,
        "replay_run_count": len(replay),
        "replay_first_test_count": replay_count,
        "replay_agent_first_test_correct_rate": replay_rate,
    }}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path, help="write a new report file; never overwrite")
    args = parser.parse_args(argv)
    try:
        report = score(json.loads(args.input.read_text()))
        encoded = json.dumps(report, indent=2, sort_keys=True) + "\n"
        if args.output:
            with args.output.open("x") as stream:
                stream.write(encoded)
        else:
            print(encoded, end="")
        return 0
    except (EvaluationError, ValueError, OSError) as error:
        print(f"evaluation: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
