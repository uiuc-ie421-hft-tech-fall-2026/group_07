"""Shared normalization and append policy for the three rescue collectors."""

import datetime as dt
import fcntl
import json
import os
import re
import stat
import sys

NFS = "rescue_nfs"
ISCSI = "rescue_iscsi"
SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
META = {"transport", "recorded_by", "recorded_at"}


def snapshot(root_fd, machine_id, filename, validate):
    if not SLUG.fullmatch(machine_id):
        raise ValueError("invalid machine ID")
    directory = os.open(machine_id, DIRECTORY, dir_fd=root_fd)
    try:
        fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > 8192:
                raise ValueError("snapshot is not a bounded regular file")
            payload = stream.read(8193)
            if len(payload) != info.st_size:
                raise ValueError("snapshot changed while reading")
    finally:
        os.close(directory)
    raw = json.loads(payload)
    if isinstance(raw, dict) and META.intersection(raw):
        raise ValueError("collector cannot supply import metadata")
    return validate(raw, machine_id)


def latest(fd, limit):
    # Keep both receipts at the high-water mark. Legacy NFS lines have no transport.
    result = {}
    with os.fdopen(os.dup(fd), "r", encoding="utf-8", errors="replace") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(row, dict):
                continue
            name, at = row.get("machine_id"), row.get("observed_at")
            if not isinstance(name, str) or not isinstance(at, str) or at > limit:
                continue
            actor = row.get("recorded_by")
            via = row.get("transport", NFS if actor == NFS else None)
            if "transport" in row and (via not in (NFS, ISCSI) or via != actor):
                continue
            if name not in result or at > result[name][0]:
                result[name] = (at, {})
            if at == result[name][0]:
                result[name][1][via] = {k: v for k, v in row.items() if k not in META}
    return result


def append(store, records, transport, high_water=False):
    """Append observations keyed on exact identity, keeping transport provenance.

    Snapshots arriving out of order are still history: dropping them would leave
    gaps a count-delta reader cannot distinguish from missing samples. Re-import
    is idempotent per (machine, observed_at, transport) — the same observation
    arriving twice over one transport is "already imported", while both transports
    may carry receipts for one identical observation. Same-time conflicting
    content is skipped rather than rewriting history.
    """
    if transport not in (NFS, ISCSI):
        raise ValueError("unsupported rescue transport")
    limit = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    fd = os.open(store, os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("snapshot store is not a regular file")
        fcntl.flock(fd, fcntl.LOCK_EX)
        receipts = {}
        high_marks = {}
        with os.fdopen(os.dup(fd), "r", encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(row, dict):
                    continue
                name, at = row.get("machine_id"), row.get("observed_at")
                if not isinstance(name, str) or not isinstance(at, str) or at > limit:
                    continue
                actor = row.get("recorded_by")
                via = row.get("transport", NFS if actor == NFS else None)
                if "transport" in row and (via not in (NFS, ISCSI) or via != actor):
                    continue
                content = {k: v for k, v in row.items() if k not in META}
                receipts.setdefault((name, at), {})[via] = content
                if at > high_marks.get(name, ""):
                    high_marks[name] = at
        imported = 0
        for record in records:
            name, at = record["machine_id"], record["observed_at"]
            if at > limit:
                print(f"Skipping {name}: observed_at is more than a day ahead of this hub's clock", file=sys.stderr)
                continue
            key = (name, at)
            known = receipts.get(key, {})
            if high_water:
                mark = high_marks.get(name, "")
                if at < mark or (at == mark and transport in known) or (at == mark and not known):
                    print(f"Skipping {name}: not newer than stored", file=sys.stderr)
                    continue
            if transport in known:
                if known[transport] == record:
                    print(f"Skipping {name}: already imported", file=sys.stderr)
                else:
                    print(f"Skipping {name}: conflicting observation already stored", file=sys.stderr)
                continue
            if any(old != record for old in known.values()):
                print(f"Skipping {name}: conflicting observation already stored", file=sys.stderr)
                continue
            recorded = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            row = dict(record, recorded_at=recorded, recorded_by=transport, transport=transport)
            line = (json.dumps(row, separators=(",", ":")) + "\n").encode()
            if len(line) > 16384:
                raise ValueError("normalized observation exceeds reader limit")
            size = os.fstat(fd).st_size
            if size and os.pread(fd, 1, size - 1) != b"\n":
                line = b"\n" + line  # leave a torn line on its own
            try:
                if os.write(fd, line) != len(line):
                    raise OSError("short snapshot store write")
                os.fsync(fd)
            except OSError:
                os.ftruncate(fd, size)  # the lock is held, so only our bytes are past size
                raise
            receipts.setdefault(key, {})[transport] = dict(record)
            imported += 1
        return imported
    finally:
        os.close(fd)


def import_nfs(export, store, read, high_water=False):
    root = os.open(export, DIRECTORY)
    try:
        entries = os.listdir(root)
        names = sorted(name for name in entries if SLUG.fullmatch(name))
        if len(names) > 1000:
            raise ValueError("too many rescue target directories")
        if "manifest.json" in entries:
            raise ValueError("use the verified handoff importer for a staged run")
        records = []
        for name in names:
            try:
                records.append(read(root, name))
            except FileNotFoundError:
                continue
            except (ValueError, OSError, TypeError, RecursionError) as exc:
                print(f"Skipping {name}: {exc}", file=sys.stderr)
        return append(store, records, NFS, high_water=high_water)
    finally:
        os.close(root)
