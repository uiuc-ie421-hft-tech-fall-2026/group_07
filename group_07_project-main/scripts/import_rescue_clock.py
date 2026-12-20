#!/usr/bin/env python3
"""Import bounded PTP capability observations from reviewed rescue work storage."""

import datetime as dt
import os
from pathlib import Path
import re
import sys

# These entry points also load by filename in the offline test harness.
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import rescue_history

TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\Z")
CLOCK = re.compile(r"ptp[0-9]+\Z")
NAME = re.compile(r"[A-Za-z0-9 _./:()+-]{1,128}\Z")


def validate(raw, machine_id):
    if not isinstance(raw, dict) or raw.get("machine_id") != machine_id or raw.get("source") != "linux_ptp_sysfs":
        raise ValueError("snapshot identity or source does not match its directory")
    observed = raw.get("observed_at")
    if not isinstance(observed, str) or not TIME.fullmatch(observed):
        raise ValueError("invalid observation time")
    try:
        dt.datetime.strptime(observed, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as exc:
        raise ValueError("invalid observation time") from exc
    clocks = raw.get("clocks")
    status = raw.get("status")
    if status not in ("discovered", "unavailable") or not isinstance(clocks, list) or len(clocks) > 16:
        raise ValueError("invalid clock status or list")
    if (status == "unavailable") != (len(clocks) == 0):
        raise ValueError("clock status does not match device list")
    result = {"machine_id": machine_id, "source": "linux_ptp_sysfs", "observed_at": observed,
              "status": status, "clocks": []}
    seen = set()
    for clock in clocks:
        if not isinstance(clock, dict) or not isinstance(clock.get("id"), str) or not CLOCK.fullmatch(clock["id"]):
            raise ValueError("invalid PTP device ID")
        if clock["id"] in seen:
            raise ValueError("duplicate PTP device ID")
        seen.add(clock["id"])
        name = clock.get("name")
        if name is not None and (not isinstance(name, str) or not NAME.fullmatch(name)):
            raise ValueError("invalid PTP device name")
        values = {}
        for key in ("max_adjustment", "pins"):
            value = clock.get(key)
            if value is not None and (type(value) is not int or value < 0 or value > 999999999999):
                raise ValueError(f"invalid {key}")
            values[key] = value
        result["clocks"].append({"id": clock["id"], "name": name, **values})
    return result


def snapshot(root_fd, machine_id):
    return rescue_history.snapshot(root_fd, machine_id, "clock.json", validate)


def import_snapshots(export, store):
    return rescue_history.import_nfs(export, store, snapshot)


if __name__ == "__main__":
    export = os.environ.get("RESCUE_INVENTORY_EXPORT")
    if not export or not Path(export).is_absolute():
        sys.exit("Set RESCUE_INVENTORY_EXPORT to the mounted rescue export path")
    store = os.environ.get("KVM_CLOCK_PATH", "/var/lib/kvm/diagnostics/clock.jsonl")
    print(f"Imported {import_snapshots(export, store)} rescue clock snapshot(s)")
