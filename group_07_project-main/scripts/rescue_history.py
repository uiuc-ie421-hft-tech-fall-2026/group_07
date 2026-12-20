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


def append(store, records, transport):
    """One receipt per transport at equal time only for identical observations."""
    if transport not in (NFS, ISCSI):
        raise ValueError("unsupported rescue transport")
    limit = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    fd = os.open(store, os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("snapshot store is not a regular file")
        fcntl.flock(fd, fcntl.LOCK_EX)
        previous = latest(fd, limit)
        imported = 0
        for record in records:
            name, at = record["machine_id"], record["observed_at"]
            if at > limit:
                print(f"Skipping {name}: observed_at is more than a day ahead of this hub's clock", file=sys.stderr)
                continue
            last, receipts = previous.get(name, ("", {}))
            if at < last or (at == last and (transport in receipts or None in receipts or
                                             any(old != record for old in receipts.values()))):
                print(f"Skipping {name}: not newer than stored or conflicting observation", file=sys.stderr)
                continue
            recorded = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            row = dict(record, recorded_at=recorded, recorded_by=transport, transport=transport)
            line = (json.dumps(row, separators=(",", ":")) + "\n").encode()
            if len(line) > 16384:
                raise ValueError("normalized observation exceeds reader limit")
            # A write may accept a prefix before failing (for example when the
            # store fills). Roll that prefix back while the exclusive lock is
            # held so a retry cannot concatenate its complete JSON row onto it.
            start = os.fstat(fd).st_size
            try:
                written = 0
                while written < len(line):
                    count = os.write(fd, line[written:])
                    if count <= 0:
                        raise OSError("short snapshot store write")
                    written += count
            except OSError:
                os.ftruncate(fd, start)
                raise
            os.fsync(fd)
            previous[name] = (at, {transport: record})
            imported += 1
        return imported
    finally:
        os.close(fd)


def import_nfs(export, store, read):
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
        return append(store, records, NFS)
    finally:
        os.close(root)
