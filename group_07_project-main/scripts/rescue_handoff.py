#!/usr/bin/env python3
"""Stage a single reviewed rescue-work export without opening the backing disk."""

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import uuid

import import_rescue_clock
import import_rescue_edac
import import_rescue_inventory
import rescue_history

REPORTS = {"inventory": import_rescue_inventory, "edac": import_rescue_edac, "clock": import_rescue_clock}
MAX_REPORT = 8192
MAX_MANIFEST = 1024
MAX_ARCHIVE = MAX_MANIFEST + len(REPORTS) * MAX_REPORT
MAX_OBSERVATION_SPREAD = dt.timedelta(minutes=15)


def unique_fields(pairs):
    obj = dict(pairs)
    if len(pairs) != len(obj):
        raise ValueError("duplicate JSON key")
    return obj


def read_archive(path, *, directory=None):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= MAX_ARCHIVE:
            raise ValueError("expected one bounded regular archive")
        data = stream.read(MAX_ARCHIVE + 1)
        if len(data) != info.st_size:
            raise ValueError("archive changed during read")
    return data


def unpack(data, target):
    if not rescue_history.SLUG.fullmatch(target):
        raise ValueError("invalid expected target")
    lines = data.split(b"\n")
    if len(lines) != len(REPORTS) + 2 or lines[-1] or len(lines[0]) >= MAX_MANIFEST:
        raise ValueError("expected a manifest and three complete reports")
    manifest, *reports = [json.loads(line.decode("utf-8"), object_pairs_hook=unique_fields) for line in lines[:-1]]
    entries = []
    files = {}
    observed_times = []
    limit = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for kind, report, line in zip(REPORTS, reports, lines[1:]):
        payload = line + b"\n"
        if not isinstance(report, dict) or len(payload) > MAX_REPORT or report.get("machine_id") != target:
            raise ValueError(f"invalid {kind} size or target")
        observed = report.get("observed_at")
        if not isinstance(observed, str) or observed > limit:
            raise ValueError(f"invalid {kind} observation time")
        if REPORTS[kind].validate(report, target) != report:
            raise ValueError(f"incomplete or unexpected {kind} fields")
        observed_times.append(dt.datetime.strptime(observed, "%Y-%m-%dT%H:%M:%SZ"))
        name = kind + ".json"
        entries.append({"name": name, "observed_at": observed, "size": len(payload),
                        "sha256": hashlib.sha256(payload).hexdigest()})
        files[name] = payload
    if max(observed_times) - min(observed_times) > MAX_OBSERVATION_SPREAD:
        raise ValueError("rescue report observations are not one close rescue set")
    # Compare against a locally built manifest. Never interpret supplied paths.
    if manifest != {"format": "rescue-iscsi-v1", "machine_id": target, "files": entries} or any(
            type(row["size"]) is not int for row in manifest["files"]):
        raise ValueError("manifest does not match the expected target and completed reports")
    return lines[0] + b"\n", files, reports


def stage(archive, target, staging):
    manifest, files, _ = unpack(read_archive(archive), target)
    staging = Path(staging)
    if staging.is_symlink() or not staging.is_dir() or staging.stat().st_mode & 0o022:
        raise ValueError("use a trusted staging directory without group or public write access")
    with tempfile.TemporaryDirectory(dir=staging, prefix=".incoming-") as tmp:
        work = Path(tmp)
        (work / "manifest.json").write_bytes(manifest)
        directory = work / target
        directory.mkdir(mode=0o700)
        for name, payload in files.items():
            (directory / name).write_bytes(payload)
        run = staging / ("run-" + uuid.uuid4().hex)
        work.rename(run)
        return run


def import_run(run, target, stores):
    """Recheck the entire staged set, then append from these same verified bytes."""
    if not rescue_history.SLUG.fullmatch(target):
        raise ValueError("invalid expected target")
    if set(stores) != set(REPORTS) or len({Path(path).resolve() for path in stores.values()}) != len(REPORTS):
        raise ValueError("provide three distinct stores")
    root = os.open(run, rescue_history.DIRECTORY)
    try:
        if os.fstat(root).st_mode & 0o077 or set(os.listdir(root)) != {"manifest.json", target}:
            raise ValueError("expected one private run and its manifest")
        data = read_archive("manifest.json", directory=root)
        directory = os.open(target, rescue_history.DIRECTORY, dir_fd=root)
        try:
            if set(os.listdir(directory)) != {kind + ".json" for kind in REPORTS}:
                raise ValueError("unexpected staged file set")
            for kind in REPORTS:
                payload = read_archive(kind + ".json", directory=directory)
                if not payload.endswith(b"\n") or payload.count(b"\n") != 1:
                    raise ValueError("invalid staged report boundary")
                data += payload
        finally:
            os.close(directory)
    finally:
        os.close(root)
    _, _, reports = unpack(data, target)
    return {kind: rescue_history.append(stores[kind], [report], rescue_history.ISCSI)
            for kind, report in zip(REPORTS, reports)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", required=True, help="independently verified machine alias")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--staging", type=Path, help="private hub staging directory")
    mode.add_argument("--import-run", type=Path, help="import a reviewed staged run")
    parser.add_argument("archive", type=Path, nargs="?")
    args = parser.parse_args()
    try:
        if args.import_run:
            if args.archive:
                parser.error("--import-run takes a staged directory only")
            stores = {"inventory": os.environ.get("KVM_INVENTORY_PATH", "/var/lib/kvm/inventory/snapshots.jsonl"),
                      "edac": os.environ.get("KVM_EDAC_PATH", "/var/lib/kvm/diagnostics/edac.jsonl"),
                      "clock": os.environ.get("KVM_CLOCK_PATH", "/var/lib/kvm/diagnostics/clock.jsonl")}
            print(json.dumps(import_run(args.import_run, args.target, stores)))
        elif args.archive:
            print(stage(args.archive, args.target, args.staging))
        else:
            parser.error("--staging needs an archive")
    except (ValueError, OSError, RecursionError) as exc:
        parser.exit(1, f"Transfer refused: {exc}\n")


if __name__ == "__main__":
    main()
