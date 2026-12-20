#!/usr/bin/env python3
"""Import bounded rescue EDAC observations without creating memory findings."""

import datetime as dt
import json
import os
from pathlib import Path
import re
import stat
import sys


SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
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
    directory = os.open(machine_id, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
    try:
        fd = os.open("edac.json", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > 8192:
                raise ValueError("snapshot is not a bounded regular file")
            payload = os.read(fd, 8193)
            if len(payload) > 8192:
                raise ValueError("snapshot exceeds 8192 bytes")
        finally:
            os.close(fd)
    finally:
        os.close(directory)
    return validate(json.loads(payload), machine_id)


"""Transports an import may claim. `rescue_nfs` is the reviewed NFS work storage; `rescue_block`
is the DISK05 handoff-archive path through export_rescue_reports.py. Anything else is rejected
before a single write rather than silently relabeled."""
PROVENANCE = ("rescue_nfs", "rescue_block")


def import_snapshots(export, store, provenance="rescue_nfs"):
    if provenance not in PROVENANCE:
        raise ValueError(f"unknown rescue provenance {provenance!r}; refusing to relabel the import")
    # A target whose clock runs far ahead must not lock out its own later, correct snapshots.
    limit = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    root_fd = os.open(export, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        candidates = sorted(name for name in os.listdir(root_fd) if SLUG.fullmatch(name))
        if len(candidates) > 1000:
            raise ValueError("too many rescue target directories")
        store_fd = os.open(store, os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(store_fd).st_mode):
                raise ValueError("EDAC store is not a regular file")
            # Idempotent re-import is keyed on the exact observation, not on "newer than stored":
            # snapshots arriving out of order are still history, and dropping them would leave
            # gaps a count-delta reader cannot distinguish from missing samples.
            seen = set()
            with os.fdopen(os.dup(store_fd), "r", encoding="utf-8", errors="replace") as stream:
                for line in stream:
                    try:
                        record = json.loads(line)
                        name, observed = record.get("machine_id"), record.get("observed_at")
                        if isinstance(name, str) and isinstance(observed, str) and observed <= limit:
                            seen.add((name, observed))
                    except (ValueError, AttributeError):
                        continue
            imported = 0
            for name in candidates:
                try:
                    record = snapshot(root_fd, name)
                except FileNotFoundError:
                    continue
                except Exception as exc:  # one bad file (even deeply nested JSON) skips only its target
                    print(f"Skipping {name}: {exc}", file=sys.stderr)
                    continue
                if record["observed_at"] > limit:
                    print(f"Skipping {name}: observed_at {record['observed_at']} is more than a day ahead "
                          "of this hub's clock", file=sys.stderr)
                    continue
                if (name, record["observed_at"]) in seen:
                    print(f"Skipping {name}: already imported", file=sys.stderr)
                    continue
                record["recorded_at"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                record["recorded_by"] = provenance
                line = (json.dumps(record, separators=(",", ":")) + "\n").encode()
                if os.write(store_fd, line) != len(line):
                    raise OSError("short EDAC store write")
                os.fsync(store_fd)
                seen.add((name, record["observed_at"]))
                imported += 1
            return imported
        finally:
            os.close(store_fd)
    finally:
        os.close(root_fd)


if __name__ == "__main__":
    export = os.environ.get("RESCUE_INVENTORY_EXPORT")
    if not export or not Path(export).is_absolute():
        sys.exit("Set RESCUE_INVENTORY_EXPORT to the mounted rescue export path")
    store = os.environ.get("KVM_EDAC_PATH", "/var/lib/kvm/diagnostics/edac.jsonl")
    provenance = os.environ.get("RESCUE_PROVENANCE", "rescue_nfs")
    print(f"Imported {import_snapshots(export, store, provenance)} rescue EDAC snapshot(s)")
