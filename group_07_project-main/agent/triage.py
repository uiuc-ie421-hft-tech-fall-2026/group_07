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
    "read_bmc_sensors": {"method": "GET", "path": "/api/bmc/sensors", "risk": "low"},
    "collect_edac": {"method": "manual", "command": "rescue-edac", "risk": "low"},
}


def sensor_faults(sensors):
    """Flagged BMC sensors as (level, kind, name, status), most serious kinds first."""
    if sensors is None:
        return []
    if not isinstance(sensors, list):
        raise TriageError("bmc_sensors must be a list or null")
    faults = []
    for sensor in sensors[:256]:
        if not isinstance(sensor, dict) or not isinstance(sensor.get("status"), str):
            continue
        status = sensor["status"].lower()
        if "crit" in status or "fail" in status or "fatal" in status or status == "error":
            level = "fault"
        elif "warn" in status or "degrad" in status:
            level = "warn"
        else:
            continue
        name = sensor.get("name") if isinstance(sensor.get("name"), str) and sensor.get("name") else "sensor"
        unit = sensor.get("unit").lower() if isinstance(sensor.get("unit"), str) else ""
        label = name.lower()
        if unit == "rpm" or "fan" in label:
            kind = "fan"
        elif unit in ("cel", "c", "degc") or "temp" in label:
            kind = "temperature"
        elif unit in ("v", "w", "a") or "psu" in label or "volt" in label or "vbat" in label:
            kind = "power"
        else:
            kind = "other"
        faults.append((level, kind, name, sensor["status"]))
    return faults


SENSOR_RULES = (
    # (level, kind, cause, first test, uncertainty)
    ("fault", "fan", "fan_failure", "read_bmc_events",
     "A stopped tachometer can also be a failed sensor or an unpopulated header."),
    ("fault", "temperature", "overtemp", "read_bmc_sensors",
     "One hot sensor does not identify the cause; compare fans and neighbouring sensors."),
    ("fault", "power", "power_supply", "read_bmc_events",
     "A rail or supply reading can be a sensor fault; confirm against the event log."),
    ("warn", "temperature", "overtemp", "read_bmc_sensors",
     "One hot sensor does not identify the cause; compare fans and neighbouring sensors."),
    ("warn", "fan", "fan_failure", "read_bmc_events",
     "A stopped tachometer can also be a failed sensor or an unpopulated header."),
    ("warn", "power", "power_supply", "read_bmc_sensors",
     "A low voltage warning can be a sensor or battery issue; compare current readings."),
)


def recommend(observation):
    if not isinstance(observation, dict):
        raise TriageError("observation must be an object")
    power = observation.get("power")
    video = observation.get("video_health")
    memory = observation.get("memory_finding")
    bmc = observation.get("bmc_health")
    screen = observation.get("screen")
    if power is not None and not isinstance(power, dict):
        raise TriageError("power must be an object or null")
    if video is not None and not isinstance(video, dict):
        raise TriageError("video_health must be an object or null")
    if memory is not None and not isinstance(memory, dict):
        raise TriageError("memory_finding must be an object or null")
    if screen is not None and not isinstance(screen, dict):
        raise TriageError("screen must be an object or null")
    if bmc is not None and not isinstance(bmc, dict):
        raise TriageError("bmc_health must be an object or null")

    # Sensor readings are only trusted while the BMC is answering with fresh data.
    bmc_live = bool(bmc) and bmc.get("reachable") is True and bmc.get("stale") is False
    faults = sensor_faults(observation.get("bmc_sensors")) if bmc_live else []
    sensor_match = None
    for level, kind, cause, test, uncertainty in SENSOR_RULES:
        found = [fault for fault in faults if fault[0] == level and fault[1] == kind]
        if found:
            sensor_match = (cause, test, uncertainty, found[0])
            break

    hypotheses = []
    if power and power.get("state") == "off":
        hypotheses.append({"cause": "power_path", "evidence": ["power state reported off"],
                           "uncertainty": "The source may be stale or miswired."})
        first = "check_power_state"
    elif sensor_match:
        cause, first, uncertainty, (_, _, name, status) = sensor_match
        hypotheses.append({"cause": cause, "evidence": [f"BMC sensor {name} reports {status}"],
                           "uncertainty": uncertainty})
    elif video and video.get("ok") is False:
        hypotheses.append({"cause": "no_signal_capture", "evidence": ["video frame heartbeat stale"],
                           "uncertainty": "A stale capture does not establish target power state."})
        first = "check_power_state"
    elif memory and isinstance(memory.get("confidence"), (int, float)) and not isinstance(memory.get("confidence"), bool) and memory["confidence"] >= 0.7 and isinstance(memory.get("evidence"), list) and memory["evidence"]:
        hypotheses.append({"cause": "dimm_ecc", "evidence": ["recorded memory finding"],
                           "uncertainty": "The finding is operator or tool supplied; verify raw counters or SEL."})
        first = "read_bmc_events" if bmc and bmc.get("reachable") is True and bmc.get("stale") is False else "collect_edac"
    elif (bmc_live and power and power.get("state") == "on" and video and video.get("ok") is True
          and screen and screen.get("state") == "error_screen" and screen.get("stale", False) is False
          and isinstance(screen.get("text_lines"), list)
          and any(isinstance(line, str) and line.strip().lower() in ("no bootable device", "no bootable device found.")
                  for line in screen["text_lines"][:40])):
        hypotheses.append({"cause": "boot_device", "evidence": ["firmware reports no bootable device"],
                           "uncertainty": "Check the event log before attributing this to boot order or storage."})
        first = "read_bmc_events"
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
