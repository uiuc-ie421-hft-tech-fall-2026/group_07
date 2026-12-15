#!/usr/bin/env python3
"""Collect local block-device and SMART health for the hub status API."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time


def run_json(args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=8, check=False)
        return json.loads(result.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None


def collect(run=run_json):
    listing = run(["lsblk", "-J", "-b", "-o", "NAME,PATH,TYPE,SIZE,MODEL,TRAN,ROTA,MOUNTPOINT"])
    if not isinstance(listing, dict) or not isinstance(listing.get("blockdevices"), list):
        return {"ok": False, "error": "lsblk_unavailable", "devices": []}
    devices = []
    for disk in listing["blockdevices"][:64]:
        if not isinstance(disk, dict) or disk.get("type") != "disk":
            continue
        path = disk.get("path")
        if not isinstance(path, str) or not path.startswith("/dev/") or "/" in path[5:]:
            continue
        smart = run(["smartctl", "-j", "-H", path])
        status = smart.get("smart_status") if isinstance(smart, dict) else None
        passed = status.get("passed") if isinstance(status, dict) else None
        devices.append({"name": disk.get("name"), "path": path, "size_bytes": disk.get("size"),
                        "model": disk.get("model"), "transport": disk.get("tran"),
                        "rotational": disk.get("rota"),
                        "smart_health": "passed" if passed is True else "failed" if passed is False else "unknown"})
    return {"ok": True, "collected_at_unix": int(time.time()), "devices": devices}


def write_atomic(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".storage-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as output:
            json.dump(payload, output, separators=(",", ":"))
            output.write("\n")
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="/run/kvm/storage.json")
    args = parser.parse_args()
    payload = collect()
    write_atomic(args.output, payload)
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
