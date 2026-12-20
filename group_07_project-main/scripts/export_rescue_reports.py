#!/usr/bin/env python3
"""Stage completed rescue reports from a manually transferred bounded archive.

The block-backed rescue has no NFS export: its completed inventory, EDAC and clock
snapshots leave the target as one tar archive with an explicit manifest, copied by
hand (or any one-way transport) to the hub. This tool is the receiving boundary:

1. Validate the whole manifest before touching any importer — every digest and size
   must match, the three report kinds must all be present, and nothing else may be
   in the archive.
2. Stage the payloads into a fresh per-run directory in the layout the three
   importers already validate. Archive member names never choose a destination:
   paths are derived here from the validated target slug and report kind.
3. Only then run the existing importer validation, which re-checks every byte of
   content before anything reaches the JSONL stores.

Nothing in this path mounts or even names the rescue LUN; the archive is the entire
transfer boundary. See docs/RESCUE-EXPORT.md for the manifest schema and retention.
"""

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tarfile

SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
RUN = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
KINDS = ("inventory", "edac", "clock")
MAX_MEMBER_BYTES = 65536
MAX_TOTAL_BYTES = 262144
MAX_ARCHIVE_BYTES = 1048576
MAX_MEMBERS = 16


class Rejected(Exception):
    pass


def _fail(reason):
    raise Rejected(reason)


def load_manifest(archive):
    """Parse and validate the manifest; return (target, created_at, {kind: entry})."""
    try:
        raw = json.loads(archive.extractfile("manifest.json").read(MAX_MEMBER_BYTES + 1))
    except (KeyError, tarfile.TarError) as exc:
        _fail(f"manifest.json is missing or unreadable: {exc}")
    except ValueError as exc:
        _fail(f"manifest.json is not valid JSON: {exc}")
    if not isinstance(raw, dict) or raw.get("version") != 1:
        _fail("unsupported manifest version")
    target = raw.get("target")
    if not isinstance(target, str) or not SLUG.fullmatch(target):
        _fail("manifest target is not a valid machine slug")
    created = raw.get("created_at")
    if not isinstance(created, str) or not TIME.fullmatch(created):
        _fail("manifest created_at is not a UTC timestamp")
    files = raw.get("files")
    if not isinstance(files, list):
        _fail("manifest files is not a list")
    entries = {}
    for entry in files:
        if not isinstance(entry, dict):
            _fail("manifest file entry is not an object")
        path = entry.get("path")
        # The payload member name inside the archive. It is only a lookup key for
        # the archive itself — it never influences where bytes land on the hub.
        if not isinstance(path, str) or not re.fullmatch(r"payloads/(inventory|edac|clock)\.json", path):
            _fail(f"manifest path {path!r} is not an allowed payload name")
        kind = path.split("/")[-1].split(".")[0]
        if kind in entries:
            _fail(f"duplicate {kind} entry in manifest")
        digest = entry.get("sha256")
        size = entry.get("size")
        if not isinstance(digest, str) or not HEX64.fullmatch(digest):
            _fail(f"{kind}: digest is not a lowercase sha256 hex string")
        if type(size) is not int or not 0 < size <= MAX_MEMBER_BYTES:
            _fail(f"{kind}: size is missing, non-integer or out of bounds")
        entries[kind] = {"path": path, "sha256": digest, "size": size}
    missing = [kind for kind in KINDS if kind not in entries]
    if missing:
        _fail(f"incomplete report set: missing {', '.join(missing)}")
    return target, created, entries


def validate_archive(archive_path):
    """Validate the archive and manifest as a whole. Returns (target, created, {kind: bytes})."""
    archive_path = Path(archive_path)
    info = archive_path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_ARCHIVE_BYTES or archive_path.is_symlink():
        _fail("archive is not a bounded regular file")
    payloads = {}
    try:
        archive = tarfile.open(archive_path, "r:")
    except tarfile.ReadError as exc:
        _fail(f"archive is not an uncompressed tar: {exc}")
    with archive:
        members = archive.getmembers()
        if len(members) > MAX_MEMBERS:
            _fail("too many archive members")
        names = [member.name for member in members]
        if len(set(names)) != len(names):
            _fail("duplicate archive member names")
        target, created, entries = load_manifest(archive)
        expected = {"manifest.json"} | {entry["path"] for entry in entries.values()}
        if set(names) != expected:
            extra = sorted(set(names) - expected)
            missing = sorted(expected - set(names))
            _fail(f"archive members do not match the manifest (extra: {extra}, missing: {missing})")
        for member in members:
            if member.name == "manifest.json":
                continue
            if not member.isreg():
                _fail(f"{member.name} is not a regular file")
            if member.size > MAX_MEMBER_BYTES:
                _fail(f"{member.name} exceeds the member size bound")
        total = sum(member.size for member in members if member.isreg())
        if total > MAX_TOTAL_BYTES:
            _fail("archive payloads exceed the total size bound")
        observations = {}
        for kind, entry in entries.items():
            data = archive.extractfile(entry["path"]).read(MAX_MEMBER_BYTES + 1)
            if len(data) != entry["size"]:
                _fail(f"{kind}: payload size does not match the manifest")
            if hashlib.sha256(data).hexdigest() != entry["sha256"]:
                _fail(f"{kind}: payload digest does not match the manifest")
            # The bundle is single-target: a payload naming another machine means the
            # archive mixes targets (or its manifest lies), so it fails before publication.
            try:
                identity = json.loads(data)
            except ValueError:
                _fail(f"{kind}: payload is not valid JSON")
            if not isinstance(identity, dict) or identity.get("machine_id") != target:
                _fail(f"{kind}: payload machine_id does not match the manifest target")
            observed = identity.get("observed_at")
            if not isinstance(observed, str) or not TIME.fullmatch(observed):
                _fail(f"{kind}: payload observed_at is not a UTC timestamp")
            payloads[kind] = data
            observations[kind] = observed
    # Filenames repeat across boots, so a bundle can silently mix a retained older
    # report with this boot's. One collection session completes in seconds: refuse
    # any spread wider than fifteen minutes, and anything after the manifest time.
    import datetime as dt
    times = {kind: dt.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
             for kind, value in observations.items()}
    created_dt = dt.datetime.strptime(created, "%Y-%m-%dT%H:%M:%SZ")
    for kind, moment in times.items():
        if moment > created_dt:
            _fail(f"{kind}: payload is newer than the manifest itself")
    if (max(times.values()) - min(times.values())) > dt.timedelta(minutes=15):
        _fail("payloads span more than fifteen minutes: not one collection session")
    return target, created, payloads


def stage(archive_path, staging_root, run_id):
    """Validate, then write a fresh per-run staging tree. Returns the staging directory.

    Nothing is written unless the whole archive validates; the run directory is new
    every time, so a retried or replayed transfer can never overwrite an earlier staging.
    """
    if not RUN.fullmatch(run_id):
        _fail("run id is not a valid slug")
    target, created, payloads = validate_archive(archive_path)
    root = Path(staging_root)
    if not root.is_dir() or root.is_symlink():
        _fail("staging root is not a real directory")
    run_dir = root / run_id
    if run_dir.exists():
        _fail(f"run id {run_id} already has a staging tree")
    # Build the whole tree under a temporary name first, then rename once: a crash
    # mid-write never leaves a half-staged tree under the final run id.
    temporary = root / f".{run_id}.partial"
    if temporary.exists():
        _fail(f"temporary staging path .{run_id}.partial already exists")
    target_dir = temporary / target
    target_dir.mkdir(mode=0o750, parents=True)
    try:
        for kind in KINDS:
            # The destination is derived from the validated target slug and kind only.
            path = target_dir / f"{kind}.json"
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o640)
            with os.fdopen(fd, "wb") as stream:
                stream.write(payloads[kind])
        os.rename(temporary, run_dir)
    except BaseException:
        import shutil
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return run_dir


def default_stores():
    """The stores the hub actually reads, matching the importer service defaults."""
    return {
        "inventory": os.environ.get("KVM_INVENTORY_PATH", "/var/lib/kvm/inventory/snapshots.jsonl"),
        "edac": os.environ.get("KVM_EDAC_PATH", "/var/lib/kvm/diagnostics/edac.jsonl"),
        "clock": os.environ.get("KVM_CLOCK_PATH", "/var/lib/kvm/diagnostics/clock.jsonl"),
    }


def import_staged(run_dir, stores):
    """Run the three existing importers against a staged tree. Returns per-kind counts."""
    import importlib.util
    counts = {}
    scripts = Path(__file__).resolve().parent
    for kind in KINDS:
        spec = importlib.util.spec_from_file_location(
            f"import_rescue_{kind}", scripts / f"import_rescue_{kind}.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        counts[kind] = module.import_snapshots(str(run_dir), str(stores[kind]), provenance="rescue_block")
    return counts


def main(argv):
    if len(argv) != 4:
        print(f"usage: {argv[0]} ARCHIVE STAGING_ROOT RUN_ID", file=sys.stderr)
        print("  validates the archive, stages it, then imports through the three importers",
              file=sys.stderr)
        return 2
    try:
        run_dir = stage(argv[1], argv[2], argv[3])
    except Rejected as exc:
        print(f"Rejected: {exc}", file=sys.stderr)
        return 1
    counts = import_staged(run_dir, default_stores())
    print(f"Staged {run_dir}: " + ", ".join(f"{kind}={count}" for kind, count in counts.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
