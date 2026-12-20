#!/usr/bin/env python3
"""Reduce timestamped boot observations into comparable offline cost measurements."""

import argparse
import json
import math
import sys


PHASES = {
    "power", "firmware", "menu_decision", "transfer", "transfer_complete",
    "prompt", "operator_wait", "ram_usage",
}
ARTIFACTS = {"loader", "image", "data", "other"}
BOOT_TYPES = {"ram", "data-disk", "san-root"}
ORDER = {"power": 0, "firmware": 1, "menu_decision": 2, "transfer_complete": 3, "prompt": 4}


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _bytes(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _validate_event(row, index):
    if not isinstance(row, dict):
        raise ValueError(f"event {index} is not an object")
    for key in ("run", "phase", "offset", "boot_type"):
        if key not in row:
            raise ValueError(f"event {index} is missing {key}")
    if not isinstance(row["run"], str) or not row["run"]:
        raise ValueError(f"event {index} has an invalid run ID")
    if row["phase"] not in PHASES:
        raise ValueError(f"event {index} has unknown phase {row['phase']!r}")
    if row["boot_type"] not in BOOT_TYPES:
        raise ValueError(f"event {index} has unknown boot type {row['boot_type']!r}")
    if not _number(row["offset"]) or row["offset"] < 0:
        raise ValueError(f"event {index} has an invalid monotonic offset")
    if row["phase"] == "ram_usage" and not _bytes(row.get("bytes")):
        raise ValueError(f"event {index} needs non-negative integer bytes")
    if row["phase"] == "transfer":
        if row.get("artifact") not in ARTIFACTS:
            raise ValueError(f"event {index} needs a transfer artifact")
        if "bytes" in row and row["bytes"] is not None and not _bytes(row["bytes"]):
            raise ValueError(f"event {index} needs non-negative integer bytes")
    if row["phase"] == "operator_wait" and (not _number(row.get("duration")) or row.get("duration") < 0):
        raise ValueError(f"event {index} needs a non-negative operator wait duration")


def _first(rows, phase):
    values = [row["offset"] for row in rows if row["phase"] == phase]
    return min(values) if values else None


def _check_order(boundaries, run):
    ordered = [(ORDER[phase], phase, value) for phase, value in boundaries.items() if value is not None]
    ordered.sort()
    previous = None
    for _, phase, value in ordered:
        if previous is not None and value < previous[1]:
            raise ValueError(f"run {run}: negative duration before {phase}")
        previous = (phase, value)


def reduce_run(rows):
    rows = sorted(rows, key=lambda row: row["offset"])
    boot_types = {row["boot_type"] for row in rows}
    if len(boot_types) != 1:
        raise ValueError(f"run {rows[0]['run']}: inconsistent boot types")
    boot_type = rows[0]["boot_type"]
    power = _first(rows, "power")
    prompt = _first(rows, "prompt")
    transfer_rows = [row for row in rows if row["phase"] == "transfer"]
    first_transfer = transfer_rows[0]["offset"] if transfer_rows else None
    last_transfer = transfer_rows[-1]["offset"] if transfer_rows else None
    boundaries = {
        "power": power,
        "firmware": _first(rows, "firmware"),
        "menu_decision": _first(rows, "menu_decision"),
        "transfer_complete": _first(rows, "transfer_complete"),
        "prompt": prompt,
    }
    _check_order(boundaries, rows[0]["run"])
    boot_transfer_rows = [row for row in transfer_rows if row["artifact"] in ("loader", "image")]
    last_boot_transfer = boot_transfer_rows[-1]["offset"] if boot_transfer_rows else None
    if power is not None and first_transfer is not None and first_transfer < power:
        raise ValueError(f"run {rows[0]['run']}: negative duration before first transfer")
    if (last_boot_transfer is not None and boundaries["transfer_complete"] is not None
            and last_boot_transfer > boundaries["transfer_complete"]):
        raise ValueError(f"run {rows[0]['run']}: negative duration before transfer completion")
    if last_transfer is not None and prompt is not None and last_transfer > prompt:
        raise ValueError(f"run {rows[0]['run']}: negative duration before prompt")

    operator_wait = sum(row["duration"] for row in rows if row["phase"] == "operator_wait")
    total = None if power is None or prompt is None else prompt - power
    adjusted = None if total is None else total - operator_wait
    if adjusted is not None and adjusted < 0:
        raise ValueError(f"run {rows[0]['run']}: operator wait exceeds boot duration")

    by_artifact = {artifact: 0 for artifact in sorted(ARTIFACTS)}
    unknown_artifacts = set()
    for row in transfer_rows:
        if _bytes(row.get("bytes")):
            by_artifact[row["artifact"]] += row["bytes"]
        else:
            unknown_artifacts.add(row["artifact"])
    for artifact in unknown_artifacts:
        by_artifact[artifact] = None
    bytes_known = bool(transfer_rows) and not unknown_artifacts
    if not transfer_rows:
        by_artifact = {artifact: None for artifact in sorted(ARTIFACTS)}
    transferred = sum(by_artifact.values()) if bytes_known else None
    transfer_end = boundaries["transfer_complete"]
    if transfer_end is None or (last_transfer is not None and last_transfer > transfer_end):
        # SAN/data artifacts can legitimately continue after the boot-image completion
        # boundary; since their bytes are counted, the rate window must include them.
        transfer_end = last_transfer
    transfer_window = None
    if first_transfer is not None and transfer_end is not None:
        transfer_window = transfer_end - first_transfer

    reasons = []
    if power is None:
        reasons.append("missing_power")
    if prompt is None:
        reasons.append("missing_prompt")
    if not transfer_rows:
        reasons.append("missing_transfer_bytes")
    elif unknown_artifacts:
        reasons.append("unknown_transfer_bytes")
    if transfer_rows and boot_type == "ram":
        if by_artifact["image"] is None:
            reasons.append("unknown_full_image_transfer")
        elif by_artifact["image"] == 0:
            reasons.append("missing_full_image_transfer")

    max_ram = max((row["bytes"] for row in rows if row["phase"] == "ram_usage"), default=None)

    def rate(bytes_value, seconds):
        if bytes_value is None or seconds is None or seconds <= 0:
            return None
        return bytes_value / seconds

    return {
        "run": rows[0]["run"],
        "boot_type": boot_type,
        "boot_completed": prompt is not None,
        "measurement_complete": not reasons,
        "incomplete_reasons": reasons,
        "timestamps": boundaries | {"first_transfer": first_transfer, "last_transfer": last_transfer},
        "durations": {
            "total_seconds": total,
            "excluding_operator_wait_seconds": adjusted,
            "power_to_firmware_seconds": None if power is None or boundaries["firmware"] is None else boundaries["firmware"] - power,
            "firmware_to_menu_decision_seconds": None if boundaries["firmware"] is None or boundaries["menu_decision"] is None else boundaries["menu_decision"] - boundaries["firmware"],
            "transfer_window_seconds": transfer_window,
        },
        "operator_wait_seconds": operator_wait,
        "bytes": by_artifact | {"total": transferred},
        "bytes_known": bytes_known,
        "rates": {
            "transfer_bytes_per_second": rate(transferred, transfer_window),
            "boot_bytes_per_second": rate(transferred, adjusted),
        },
        "max_ram_bytes": max_ram,
    }


def reduce_boot_events(events):
    if not isinstance(events, list):
        raise ValueError("events must be a list")
    groups = {}
    for index, row in enumerate(events):
        _validate_event(row, index)
        groups.setdefault(row["run"], []).append(row)
    return {"runs": [reduce_run(groups[run]) for run in sorted(groups)]}


def load_events(document):
    if isinstance(document, dict) and isinstance(document.get("events"), list):
        return document["events"]
    if isinstance(document, list):
        return document
    raise ValueError("input must be an event list or an object with an events list")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="JSON event list, or - for stdin")
    parser.add_argument("--output", help="write the report here instead of stdout")
    args = parser.parse_args(argv)
    try:
        text = sys.stdin.read() if args.input == "-" else open(args.input, encoding="utf-8").read()
        report = reduce_boot_events(load_events(json.loads(text)))
        rendered = json.dumps(report, indent=2, sort_keys=True) + "\n"
        if args.output:
            with open(args.output, "x", encoding="utf-8") as output:
                output.write(rendered)
        else:
            print(rendered, end="")
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"boot cost: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
