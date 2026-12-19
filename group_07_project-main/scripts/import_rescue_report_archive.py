#!/usr/bin/env python3
"""Validate and import one manually transferred rescue report archive.

The input is an uncompressed tar archive copied off the running rescue by an
operator. This program never mounts or reads the rescue's block device: the
archive itself is the transfer boundary. Every member, digest and snapshot is
validated before a new staging tree is published; only then do the existing
inventory, EDAC and clock importers read that controlled tree.
"""

import argparse
import datetime as dt
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tarfile
import tempfile

FORMAT = "kvm-rescue-report/v1"
MANIFEST_NAME = "manifest.json"
ARCHIVE_LIMIT = 65536
MEMBER_LIMIT = 8192
MAX_MEMBER_COUNT = 4
MAX_PATH_DEPTH = 4
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\Z")
SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
PATH_COMPONENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
KINDS = ("inventory", "edac", "clock")
CANONICAL_NAMES = {"inventory": "inventory.json", "edac": "edac.json", "clock": "clock.json"}
DEFAULT_STAGING = "/var/lib/kvm/rescue-report-staging"
DEFAULT_STORES = {"inventory": "/var/lib/kvm/inventory/snapshots.jsonl",
                  "edac": "/var/lib/kvm/diagnostics/edac.jsonl",
                  "clock": "/var/lib/kvm/diagnostics/clock.jsonl"}


class ArchiveError(ValueError):
    pass


def load_importer(kind):
    path = Path(__file__).resolve().parent / f"import_rescue_{kind}.py"
    spec = importlib.util.spec_from_file_location(f"rescue_report_import_{kind}", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


IMPORTERS = {kind: load_importer(kind) for kind in KINDS}


def without_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON object key: {key}")
        result[key] = value
    return result


def parse_json(payload, label):
    try:
        return json.loads(payload.decode("utf-8"), object_pairs_hook=without_duplicate_keys)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise ArchiveError(f"{label} is not valid unambiguous JSON") from exc


def validate_time(value, label):
    if not isinstance(value, str) or not TIME.fullmatch(value):
        raise ArchiveError(f"{label} is not a UTC seconds timestamp")
    try:
        dt.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as exc:
        raise ArchiveError(f"{label} is not a valid UTC timestamp") from exc
    return value


def validate_member_path(name, label):
    if not isinstance(name, str) or not name or len(name) > 255:
        raise ArchiveError(f"{label} has an invalid length")
    if name.startswith("/") or "\\" in name or "\x00" in name:
        raise ArchiveError(f"{label} is not a relative archive path")
    parts = name.split("/")
    if len(parts) > MAX_PATH_DEPTH:
        raise ArchiveError(f"{label} is nested too deeply")
    for part in parts:
        if not PATH_COMPONENT.fullmatch(part):
            raise ArchiveError(f"{label} contains an unsafe path component")
    return name


def validate_manifest(payload):
    if not payload or len(payload) > MEMBER_LIMIT:
        raise ArchiveError("manifest is empty or oversized")
    raw = parse_json(payload, "manifest")
    if not isinstance(raw, dict):
        raise ArchiveError("manifest is not a JSON object")
    if set(raw) != {"format", "target_alias", "observed_at", "files"}:
        raise ArchiveError("manifest must contain exactly format, target_alias, observed_at and files")
    if raw["format"] != FORMAT:
        raise ArchiveError("manifest format is not supported")
    target = raw["target_alias"]
    if not isinstance(target, str) or not SLUG.fullmatch(target):
        raise ArchiveError("manifest target_alias is not a safe target slug")
    observed = validate_time(raw["observed_at"], "manifest observed_at")
    entries = raw["files"]
    if not isinstance(entries, list) or len(entries) != len(KINDS):
        raise ArchiveError("manifest must name exactly one inventory, EDAC and clock file")
    normalized = []
    seen_kinds = set()
    seen_paths = set()
    for item in entries:
        if not isinstance(item, dict) or set(item) != {"kind", "path", "size", "sha256"}:
            raise ArchiveError("manifest file entries must contain exactly kind, path, size and sha256")
        kind = item["kind"]
        if kind not in KINDS or kind in seen_kinds:
            raise ArchiveError("manifest file kinds are missing, duplicated or unknown")
        seen_kinds.add(kind)
        path = validate_member_path(item["path"], "manifest file path")
        if path == MANIFEST_NAME:
            raise ArchiveError("manifest file path may not name the manifest itself")
        if path in seen_paths:
            raise ArchiveError("manifest contains a duplicate file path")
        seen_paths.add(path)
        size = item["size"]
        if type(size) is not int or size <= 0 or size > MEMBER_LIMIT:
            raise ArchiveError("manifest file size is outside the snapshot bound")
        digest = item["sha256"]
        if not isinstance(digest, str) or not SHA256.fullmatch(digest):
            raise ArchiveError("manifest sha256 is not lowercase hex")
        normalized.append({"kind": kind, "path": path, "size": size, "sha256": digest})
    return {"format": FORMAT, "target_alias": target, "observed_at": observed, "files": normalized}


def read_regular_bounded(path, limit, label):
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise ArchiveError(f"cannot open {label}: {exc.strerror or exc}") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ArchiveError(f"{label} is not a regular file")
        if info.st_size <= 0 or info.st_size > limit:
            raise ArchiveError(f"{label} is empty or exceeds {limit} bytes")
        chunks = []
        remaining = info.st_size
        while remaining:
            block = os.read(fd, min(65536, remaining))
            if not block:
                raise ArchiveError(f"{label} changed while it was being read")
            chunks.append(block)
            remaining -= len(block)
        if os.fstat(fd).st_size != info.st_size:
            raise ArchiveError(f"{label} changed while it was being read")
        return b"".join(chunks)
    finally:
        os.close(fd)


def tar_entries(payload):
    entries = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(payload), mode="r:", errorlevel=2) as archive:
            for member in archive:
                name = validate_member_path(member.name, "archive member")
                if name in entries:
                    raise ArchiveError(f"archive contains duplicate member {name}")
                if len(entries) >= MAX_MEMBER_COUNT:
                    raise ArchiveError("archive contains too many members")
                if not member.isreg():
                    raise ArchiveError(f"archive member {name} is not a regular file")
                if getattr(member, "issparse", lambda: False)():
                    raise ArchiveError(f"archive member {name} is sparse")
                if member.size <= 0 or member.size > MEMBER_LIMIT:
                    raise ArchiveError(f"archive member {name} is empty or exceeds {MEMBER_LIMIT} bytes")
                stream = archive.extractfile(member)
                if stream is None:
                    raise ArchiveError(f"archive member {name} cannot be read")
                chunks = []
                remaining = member.size
                while remaining:
                    block = stream.read(remaining)
                    if not block:
                        break
                    chunks.append(block)
                    remaining -= len(block)
                data = b"".join(chunks)
                if len(data) != member.size:
                    raise ArchiveError(f"archive member {name} is truncated or oversized")
                entries[name] = data
    except ArchiveError:
        raise
    except (tarfile.TarError, EOFError, OSError) as exc:
        raise ArchiveError("archive is not a valid uncompressed tar file") from exc
    return entries


def future_limit(now):
    if now is None:
        now = dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None:
        raise ValueError("validation time must be timezone-aware")
    return (now.astimezone(dt.timezone.utc) + dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate_transfer(archive_path, now=None):
    archive_bytes = read_regular_bounded(archive_path, ARCHIVE_LIMIT, "rescue report archive")
    entries = tar_entries(archive_bytes)
    manifest_bytes = entries.get(MANIFEST_NAME)
    if manifest_bytes is None:
        raise ArchiveError("archive has no manifest.json")
    manifest = validate_manifest(manifest_bytes)
    expected = {MANIFEST_NAME}
    expected.update(item["path"] for item in manifest["files"])
    missing = sorted(expected.difference(entries))
    extra = sorted(set(entries).difference(expected))
    if missing or extra:
        parts = []
        if missing:
            parts.append("missing " + ", ".join(missing))
        if extra:
            parts.append("unexpected " + ", ".join(extra))
        raise ArchiveError("archive members do not exactly match the manifest (" + "; ".join(parts) + ")")

    payloads = {}
    for item in manifest["files"]:
        payload = entries[item["path"]]
        if len(payload) != item["size"]:
            raise ArchiveError(f"{item['kind']} size does not match the manifest")
        digest = hashlib.sha256(payload).hexdigest()
        if digest != item["sha256"]:
            raise ArchiveError(f"{item['kind']} digest does not match the manifest")
        payloads[item["kind"]] = payload

    target = manifest["target_alias"]
    records = {}
    for kind in KINDS:
        raw = parse_json(payloads[kind], f"{kind} snapshot")
        try:
            records[kind] = IMPORTERS[kind].validate(raw, target)
        except Exception as exc:
            raise ArchiveError(f"{kind} snapshot failed validation: {exc}") from exc

    limit = future_limit(now)
    if manifest["observed_at"] > limit:
        raise ArchiveError("manifest observed_at is more than a day ahead of this hub's clock")
    for kind, record in records.items():
        if record["observed_at"] > limit:
            raise ArchiveError(f"{kind} observed_at is more than a day ahead of this hub's clock")
    newest_observation = max(record["observed_at"] for record in records.values())
    if manifest["observed_at"] != newest_observation:
        raise ArchiveError("manifest observed_at does not match the newest payload observation")

    return {"target_alias": target, "manifest": manifest, "manifest_bytes": manifest_bytes,
            "payloads": payloads, "records": records,
            "archive_sha256": hashlib.sha256(archive_bytes).hexdigest()}


def validated_store_paths(stores):
    if stores is None:
        stores = DEFAULT_STORES
    result = {}
    for kind in KINDS:
        try:
            value = Path(stores[kind])
        except KeyError as exc:
            raise ArchiveError(f"missing {kind} store path") from exc
        if not value.is_absolute():
            raise ArchiveError(f"{kind} store path must be absolute")
        parent = value.parent
        if not parent.is_dir() or parent.is_symlink():
            raise ArchiveError(f"{kind} store directory is unavailable or unsafe")
        if value.is_symlink() or (value.exists() and not value.is_file()):
            raise ArchiveError(f"{kind} store is not a regular file")
        result[kind] = value
    return result


def prepare_staging_root(path):
    root = Path(path)
    if not root.is_absolute():
        raise ArchiveError("staging root must be an absolute path")
    if root.exists():
        if root.is_symlink() or not root.is_dir():
            raise ArchiveError("staging root is not a safe directory")
    else:
        root.mkdir(mode=0o700, parents=True)
    return root


def write_private_file(path, payload):
    flags = (os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) |
             getattr(os, "O_NOFOLLOW", 0))
    fd = os.open(path, flags, 0o600)
    try:
        offset = 0
        while offset < len(payload):
            written = os.write(fd, payload[offset:])
            if written <= 0:
                raise OSError("short staged file write")
            offset += written
        os.fsync(fd)
    finally:
        os.close(fd)


def fsync_directory(path):
    directory_flag = getattr(os, "O_DIRECTORY", 0)
    if not directory_flag:
        return
    try:
        fd = os.open(path, os.O_RDONLY | directory_flag | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def utc_now(now):
    if now is None:
        now = dt.datetime.now(dt.timezone.utc)
    return now.astimezone(dt.timezone.utc)


def stage_transfer(transfer, staging_root, now=None):
    root = prepare_staging_root(staging_root)
    current = utc_now(now)
    stamp = current.strftime("%Y%m%dT%H%M%SZ")
    prefix = f".incoming-{stamp}-{transfer['archive_sha256'][:12]}-"
    incoming = Path(tempfile.mkdtemp(prefix=prefix, dir=root))
    try:
        target = transfer["target_alias"]
        export_root = incoming / "export"
        target_dir = export_root / target
        target_dir.mkdir(mode=0o700, parents=True)
        os.chmod(export_root, 0o700)
        os.chmod(target_dir, 0o700)
        for kind in KINDS:
            write_private_file(target_dir / CANONICAL_NAMES[kind], transfer["payloads"][kind])
        write_private_file(incoming / MANIFEST_NAME, transfer["manifest_bytes"])

        run_id = incoming.name[len(".incoming-"):]
        file_receipts = []
        for item in transfer["manifest"]["files"]:
            kind = item["kind"]
            payload = transfer["payloads"][kind]
            file_receipts.append({"kind": kind, "source_path": item["path"],
                                  "path": f"export/{target}/{CANONICAL_NAMES[kind]}",
                                  "size": len(payload), "sha256": hashlib.sha256(payload).hexdigest()})
        receipt = {"format": "kvm-rescue-report-intake/v1", "run_id": run_id,
                   "target_alias": target, "manifest_observed_at": transfer["manifest"]["observed_at"],
                   "staged_at": current.strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "archive_sha256": transfer["archive_sha256"],
                   "manifest_sha256": hashlib.sha256(transfer["manifest_bytes"]).hexdigest(),
                   "files": file_receipts}
        receipt_bytes = (json.dumps(receipt, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
        write_private_file(incoming / "intake.json", receipt_bytes)
        fsync_directory(target_dir)
        fsync_directory(incoming)

        final = root / run_id
        if final.exists():
            raise ArchiveError(f"staging run ID collision: {run_id}")
        os.rename(incoming, final)
        incoming = None
        fsync_directory(root)
        return {"run_id": run_id, "run_dir": final, "export_root": final / "export", "receipt": receipt}
    finally:
        if incoming is not None:
            shutil.rmtree(incoming, ignore_errors=True)


def import_archive(archive_path, staging_root, stores=None, now=None):
    store_paths = validated_store_paths(stores)
    transfer = validate_transfer(archive_path, now=now)
    staged = stage_transfer(transfer, staging_root, now=now)
    counts = {}
    for kind in KINDS:
        counts[kind] = IMPORTERS[kind].import_snapshots(str(staged["export_root"]), str(store_paths[kind]))
    return {**staged, "target_alias": transfer["target_alias"],
            "manifest_observed_at": transfer["manifest"]["observed_at"], "counts": counts}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", help="manually transferred uncompressed tar archive")
    parser.add_argument("--staging-root", default=DEFAULT_STAGING,
                        help=f"separate staging root (default {DEFAULT_STAGING})")
    parser.add_argument("--inventory-store", default=DEFAULT_STORES["inventory"],
                        help="inventory JSONL store")
    parser.add_argument("--edac-store", default=DEFAULT_STORES["edac"], help="EDAC JSONL store")
    parser.add_argument("--clock-store", default=DEFAULT_STORES["clock"], help="clock JSONL store")
    args = parser.parse_args(argv)
    stores = {"inventory": args.inventory_store, "edac": args.edac_store, "clock": args.clock_store}
    try:
        result = import_archive(args.archive, args.staging_root, stores)
    except (ArchiveError, OSError) as exc:
        print(f"import-rescue-report-archive: {exc}", file=sys.stderr)
        return 1
    counts = result["counts"]
    print(f"Staged {result['target_alias']} report as {result['run_dir']}")
    print(f"Imported inventory={counts['inventory']} edac={counts['edac']} clock={counts['clock']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
