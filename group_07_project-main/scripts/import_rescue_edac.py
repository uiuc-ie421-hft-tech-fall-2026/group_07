#!/usr/bin/env python3
"""Import bounded rescue EDAC observations without creating memory findings."""

import datetime as dt
import os
from pathlib import Path
import re
import sys

# These entry points also load by filename in the offline test harness.
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import rescue_history


MC = re.compile(r"mc[0-9]+\Z")
DIMM = re.compile(r"dimm[0-9]+\Z")
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\Z")


def counter(value):
    return value is None or (type(value) is int and 0 <= value <= 999999999999)


def validate(raw, machine_id):
    if not isinstance(raw, dict) or raw.get("machine_id") != machine_id or raw.get("source") != "linux_edac":
        raise ValueError("snapshot identity or source does not match its directory")
    observed = raw.get("observed_at")
    if not isinstance(observed, str) or not TIME.fullmatch(observed):
        raise ValueError("invalid observation time")
    try:
        dt.datetime.strptime(observed, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as exc:
        raise ValueError("invalid observation time") from exc
    controllers = raw.get("controllers")
    if raw.get("status") not in ("observed", "unavailable") or not isinstance(controllers, list) or len(controllers) > 16:
        raise ValueError("invalid EDAC status or controllers")
    result = {"machine_id": machine_id, "source": "linux_edac", "observed_at": observed,
              "status": raw["status"], "controllers": []}
    for controller in controllers:
        if not isinstance(controller, dict) or not isinstance(controller.get("id"), str) or not MC.fullmatch(controller["id"]):
            raise ValueError("invalid controller ID")
        dimms = controller.get("dimms")
        if not isinstance(dimms, list) or len(dimms) > 64 or not all(counter(controller.get(k)) for k in ("corrected", "uncorrected")):
            raise ValueError("invalid controller counters or DIMMs")
        item = {"id": controller["id"], "corrected": controller.get("corrected"),
                "uncorrected": controller.get("uncorrected"), "dimms": []}
        for dimm in dimms:
            if not isinstance(dimm, dict) or not isinstance(dimm.get("id"), str) or not DIMM.fullmatch(dimm["id"]):
                raise ValueError("invalid DIMM ID")
            label = dimm.get("label")
            if label is not None and (not isinstance(label, str) or not re.fullmatch(r"[A-Za-z0-9_.# -]{1,64}", label)):
                raise ValueError("invalid DIMM label")
            if not all(counter(dimm.get(k)) for k in ("corrected", "uncorrected")):
                raise ValueError("invalid DIMM counters")
            item["dimms"].append({"id": dimm["id"], "label": label,
                                  "corrected": dimm.get("corrected"), "uncorrected": dimm.get("uncorrected")})
        result["controllers"].append(item)
    return result


def snapshot(root_fd, machine_id):
    return rescue_history.snapshot(root_fd, machine_id, "edac.json", validate)


def import_snapshots(export, store):
    return rescue_history.import_nfs(export, store, snapshot)


if __name__ == "__main__":
    export = os.environ.get("RESCUE_INVENTORY_EXPORT")
    if not export or not Path(export).is_absolute():
        sys.exit("Set RESCUE_INVENTORY_EXPORT to the mounted rescue export path")
    store = os.environ.get("KVM_EDAC_PATH", "/var/lib/kvm/diagnostics/edac.jsonl")
    print(f"Imported {import_snapshots(export, store)} rescue EDAC snapshot(s)")
