#!/usr/bin/env python3
"""Deterministic, read-only first-test recommendations from recorded observations."""

import argparse
import json
from pathlib import Path
import sys


class TriageError(Exception):
    pass


TESTS = {
    "check_power_state": {"method": "GET", "path": "/api/power/state", "risk": "low"},
    "read_bmc_events": {"method": "GET", "path": "/api/bmc/events", "risk": "low"},
    "collect_edac": {"method": "manual", "command": "rescue-edac", "risk": "low"},
}


def recommend(observation):
    if not isinstance(observation, dict):
        raise TriageError("observation must be an object")
    power = observation.get("power")
    video = observation.get("video_health")
    memory = observation.get("memory_finding")
    bmc = observation.get("bmc_health")
    if power is not None and not isinstance(power, dict):
        raise TriageError("power must be an object or null")
    if video is not None and not isinstance(video, dict):
        raise TriageError("video_health must be an object or null")
    if memory is not None and not isinstance(memory, dict):
        raise TriageError("memory_finding must be an object or null")
    if bmc is not None and not isinstance(bmc, dict):
        raise TriageError("bmc_health must be an object or null")

    hypotheses = []
    if power and power.get("state") == "off":
        hypotheses.append({"cause": "power_path", "evidence": ["power state reported off"],
                           "uncertainty": "The source may be stale or miswired."})
        first = "check_power_state"
    elif video and video.get("ok") is False:
        hypotheses.append({"cause": "no_signal_capture", "evidence": ["video frame heartbeat stale"],
                           "uncertainty": "A stale capture does not establish target power state."})
        first = "check_power_state"
    elif memory and isinstance(memory.get("confidence"), (int, float)) and not isinstance(memory.get("confidence"), bool) and memory["confidence"] >= 0.7 and isinstance(memory.get("evidence"), list) and memory["evidence"]:
        hypotheses.append({"cause": "dimm_ecc", "evidence": ["recorded memory finding"],
                           "uncertainty": "The finding is operator or tool supplied; verify raw counters or SEL."})
        first = "read_bmc_events" if bmc and bmc.get("reachable") is True and bmc.get("stale") is False else "collect_edac"
    else:
        hypotheses.append({"cause": "unknown", "evidence": [],
                           "uncertainty": "Observations do not yet distinguish a fault."})
        first = "check_power_state"

    return {"state": "triage", "hypotheses": hypotheses,
            "next_test": {"id": first, **TESTS[first], "approval_required": False},
            "automatic_actions": [], "destructive_actions_enabled": False,
            "source": "deterministic-observation-rules"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("observation", help="observation JSON file, or - to read standard input")
    args = parser.parse_args(argv)
    try:
        text = sys.stdin.read() if args.observation == "-" else Path(args.observation).read_text()
        result = recommend(json.loads(text))
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    except (TriageError, ValueError, OSError) as error:
        print(f"triage: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
