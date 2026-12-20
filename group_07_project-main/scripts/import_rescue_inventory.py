#!/usr/bin/env python3
"""Import completed rescue NFS inventory snapshots into the hub's JSONL store."""

import datetime as dt
import json
import os
from pathlib import Path
import re
import stat
import sys


SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
FIELDS = {"system": ("vendor", "product", "serial", "uuid"),
          "board": ("vendor", "name", "serial"), "bios": ("version",)}


def snapshot(root_fd, machine_id):
    if not SLUG.fullmatch(machine_id):
        return None
    directory = os.open(machine_id, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
    try:
        fd = os.open("inventory.json", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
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
    raw = json.loads(payload)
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


def latest_observations(fd, limit):
    result = {}
    with os.fdopen(os.dup(fd), "r", encoding="utf-8", errors="replace") as stream:
        for line in stream:
            try:
                record = json.loads(line)
                machine_id = record.get("machine_id")
                observed = record.get("observed_at")
                if isinstance(machine_id, str) and isinstance(observed, str) and observed <= limit:
                    result[machine_id] = max(observed, result.get(machine_id, ""))
            except (ValueError, AttributeError):
                continue
    return result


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
                raise ValueError("inventory store is not a regular file")
            latest = latest_observations(store_fd, limit)
            imported = 0
            for name in candidates:
                try:
                    record = snapshot(root_fd, name)
                except FileNotFoundError:
                    continue
                except Exception as exc:  # one bad file (even deeply nested JSON) skips only its target
                    print(f"Skipping {name}: {exc}", file=sys.stderr)
                    continue
                if record is None:
                    continue
                if record["observed_at"] > limit:
                    print(f"Skipping {name}: observed_at {record['observed_at']} is more than a day ahead "
                          "of this hub's clock", file=sys.stderr)
                    continue
                if record["observed_at"] <= latest.get(name, ""):
                    print(f"Skipping {name}: not newer than stored", file=sys.stderr)
                    continue
                record["recorded_at"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                record["recorded_by"] = provenance
                line = (json.dumps(record, separators=(",", ":")) + "\n").encode()
                if os.write(store_fd, line) != len(line):
                    raise OSError("short inventory store write")
                os.fsync(store_fd)
                latest[name] = record["observed_at"]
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
    store = os.environ.get("KVM_INVENTORY_PATH", "/var/lib/kvm/inventory/snapshots.jsonl")
    count = import_snapshots(export, store, os.environ.get("RESCUE_PROVENANCE", "rescue_nfs"))
    print(f"Imported {count} rescue inventory snapshot(s)")
