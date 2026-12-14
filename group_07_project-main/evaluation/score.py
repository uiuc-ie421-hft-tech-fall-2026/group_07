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
    return {"scenario_id": scenario, "mode": mode, "time_to_recovery_s": int(elapsed),
            "expected_first_tests": expected, "agent_first_test": first,
            "first_test_correct": first in expected if first is not None else None,
            "evidence": evidence}


def score(document):
    if not isinstance(document, dict) or not isinstance(document.get("runs"), list):
        raise EvaluationError("input must contain a runs array")
    runs = [score_run(run) for run in document["runs"]]
    ids = [run["scenario_id"] for run in runs]
    if len(ids) != len(set(ids)):
        raise EvaluationError("scenario IDs must be unique")
    attempted = [run for run in runs if run["first_test_correct"] is not None]
    hardware = [run for run in runs if run["mode"] == "hardware"]
    recovery = sorted(run["time_to_recovery_s"] for run in hardware)
    middle = len(recovery) // 2
    median = None if not recovery else (
        recovery[middle] if len(recovery) % 2 else (recovery[middle - 1] + recovery[middle]) / 2)
    # An expected or recorded ID the agent cannot emit usually means a typo or an
    # older vocabulary; it would silently count as a wrong first test.
    catalog = known_test_ids()
    used = {test for run in runs for test in run["expected_first_tests"]}
    used.update(run["agent_first_test"] for run in runs if run["agent_first_test"] is not None)
    return {"runs": runs, "summary": {
        "hardware_median_time_to_recovery_s": median,
        "unrecognized_test_ids": None if catalog is None else sorted(used - set(catalog)),
        "run_count": len(runs), "hardware_run_count": len(hardware),
        "minimum_hardware_runs_recorded": len(hardware) >= 2,
        "agent_first_tests_recorded_for_hardware": len(hardware) >= 2 and all(
            run["agent_first_test"] is not None for run in hardware),
        "agent_first_test_correct_rate": (
            sum(run["first_test_correct"] for run in attempted) / len(attempted)) if attempted else None,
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
