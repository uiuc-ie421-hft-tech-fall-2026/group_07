#!/usr/bin/env python3
"""Import bounded PTP capability observations from reviewed rescue work storage."""

import datetime as dt
import json
import os
from pathlib import Path
import re
import stat
import sys

SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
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
    directory = os.open(machine_id, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
    try:
        fd = os.open("clock.json", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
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
                raise ValueError("clock store is not a regular file")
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
                record.update(recorded_at=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                              recorded_by=provenance)
                line = (json.dumps(record, separators=(",", ":")) + "\n").encode()
                if os.write(store_fd, line) != len(line):
                    raise OSError("short clock store write")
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
    store = os.environ.get("KVM_CLOCK_PATH", "/var/lib/kvm/diagnostics/clock.jsonl")
    provenance = os.environ.get("RESCUE_PROVENANCE", "rescue_nfs")
    print(f"Imported {import_snapshots(export, store, provenance)} rescue clock snapshot(s)")
