#!/usr/bin/env python3
"""Import completed rescue NFS inventory snapshots into the hub's JSONL store."""

import datetime as dt
import os
from pathlib import Path
import re
import sys

# These entry points also load by filename in the offline test harness.
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import rescue_history


FIELDS = {"system": ("vendor", "product", "serial", "uuid"),
          "board": ("vendor", "name", "serial"), "bios": ("version",)}


def validate(raw, machine_id):
    if not isinstance(raw, dict) or raw.get("machine_id") != machine_id or raw.get("source") != "linux_dmi":
        raise ValueError("snapshot identity or source does not match its directory")
    observed = raw.get("observed_at")
    if not isinstance(observed, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", observed):
        raise ValueError("invalid observation time")
    try:
        dt.datetime.strptime(observed, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as exc:
        raise ValueError("invalid observation time") from exc
    if raw.get("status") not in ("observed", "unavailable"):
        raise ValueError("invalid status")
    record = {"machine_id": machine_id, "source": "linux_dmi",
              "observed_at": observed, "status": raw["status"]}
    for group, names in FIELDS.items():
        values = raw.get(group)
        if not isinstance(values, dict):
            raise ValueError(f"missing {group}")
        record[group] = {}
        for name in names:
            value = values.get(name)
            if value is not None and (not isinstance(value, str) or len(value) > 128 or
                                      any(ord(char) < 32 or ord(char) == 127 for char in value)):
                raise ValueError(f"invalid {group}.{name}")
            record[group][name] = value
    return record


def snapshot(root_fd, machine_id):
    return rescue_history.snapshot(root_fd, machine_id, "inventory.json", validate)


def import_snapshots(export, store):
    return rescue_history.import_nfs(export, store, snapshot, high_water=True)


if __name__ == "__main__":
    export = os.environ.get("RESCUE_INVENTORY_EXPORT")
    if not export or not Path(export).is_absolute():
        sys.exit("Set RESCUE_INVENTORY_EXPORT to the mounted rescue export path")
    store = os.environ.get("KVM_INVENTORY_PATH", "/var/lib/kvm/inventory/snapshots.jsonl")
    count = import_snapshots(export, store)
    print(f"Imported {count} rescue inventory snapshot(s)")
