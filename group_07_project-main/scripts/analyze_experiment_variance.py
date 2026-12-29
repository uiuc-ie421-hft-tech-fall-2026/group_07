#!/usr/bin/env python3
"""Analyze one stored no-op experiment record as EXP06 variance evidence.

This is an offline evidence tool. It reads JSON already exported from the hub — a bare experiment
object, the API response shape ``{"experiment": ...}``, or the orchestrator state file shape
``{"experiments": [...]}`` — and writes the deterministic schema produced by
``services/kvm-hub/experiment_variance.py``. It never contacts a hub, BMC, server or service.
"""

import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
for service in ("services/kvm-hub", "services/kvm-mcp"):
    path = str(ROOT / service)
    if path not in sys.path:
        sys.path.insert(0, path)

import experiment_variance as variance  # noqa: E402

INPUT_LIMIT = 64 << 20


def read_input(name):
    """Read a bounded JSON document from a path, or standard input for ``-``."""
    try:
        if name == "-":
            raw = sys.stdin.read(INPUT_LIMIT + 1)
        else:
            with open(name, "r", encoding="utf-8") as handle:
                raw = handle.read(INPUT_LIMIT + 1)
    except OSError as error:
        raise ValueError(f"cannot read {name}: {error}") from error
    if len(raw) > INPUT_LIMIT:
        raise ValueError(f"input exceeds the {INPUT_LIMIT} byte offline-evidence limit")
    try:
        return json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise ValueError(f"input is not valid JSON: {error}") from error


def looks_like_experiment(payload):
    return isinstance(payload, dict) and isinstance(payload.get("arms"), dict) \
        and isinstance(payload.get("change"), dict) and payload.get("workload") is not None


def check_id(record, experiment_id):
    if experiment_id and record.get("id") != experiment_id:
        raise ValueError(f"the input experiment is {record.get('id')!r}, not {experiment_id!r}")
    return record


def extract_record(payload, experiment_id=None):
    """Return exactly one experiment record from the supported exported JSON shapes."""
    if isinstance(payload, dict) and isinstance(payload.get("experiment"), dict) \
            and not looks_like_experiment(payload):
        return check_id(payload["experiment"], experiment_id)
    if looks_like_experiment(payload):
        return check_id(payload, experiment_id)
    if isinstance(payload, dict) and isinstance(payload.get("experiments"), list):
        records = [item for item in payload["experiments"] if isinstance(item, dict)]
        if experiment_id:
            matches = [item for item in records if item.get("id") == experiment_id]
            if len(matches) == 1:
                return matches[0]
            if not matches:
                raise ValueError(f"no experiment {experiment_id!r} exists in the state file")
            raise ValueError(f"experiment {experiment_id!r} appears more than once in the state file")
        if len(records) == 1:
            return records[0]
        raise ValueError("the state file does not contain exactly one experiment; pass "
                         "--experiment with the experiment id")
    raise ValueError("input is neither an experiment object, an API {'experiment': ...} response, "
                     "nor an experiments state file")


def write_output(name, text):
    if name is None:
        sys.stdout.write(text)
        return
    temporary = name + ".tmp"
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temporary, name)
    except OSError as error:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise ValueError(f"cannot write {name}: {error}") from error


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Analyze an exported no-op experiment record without touching hardware.")
    parser.add_argument("input", help="experiment JSON file, or '-' for standard input")
    parser.add_argument("--experiment", help="experiment id to select from an experiments state file")
    parser.add_argument("-o", "--output", help="write canonical JSON here instead of standard output")
    args = parser.parse_args(argv)
    try:
        payload = read_input(args.input)
        record = extract_record(payload, args.experiment)
        result = variance.analyze_noop_experiment(record)
        write_output(args.output, variance.canonical_json(result) + "\n")
    except ValueError as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    sys.exit(main())
