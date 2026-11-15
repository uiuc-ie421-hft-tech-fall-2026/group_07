#!/usr/bin/env python3
"""Read-only USB candidate inventory for an explicitly selected JTAG adapter."""

import argparse
import json
from pathlib import Path
import re
import sys


class ProbeError(Exception):
    pass


def load_allowlist(path):
    document = json.loads(Path(path).read_text())
    entries = document.get("probes") if isinstance(document, dict) else None
    if not isinstance(entries, list) or len(entries) > 32:
        raise ProbeError("allowlist must contain at most 32 probes")
    result = []
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"name", "vid", "pid"}:
            raise ProbeError("each probe needs name, vid, and pid")
        name, vid, pid = entry["name"], entry["vid"], entry["pid"]
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9 _.-]{1,64}", name):
            raise ProbeError("invalid probe name")
        if not isinstance(vid, str) or not re.fullmatch(r"[0-9a-fA-F]{4}", vid):
            raise ProbeError("invalid USB vendor ID")
        if not isinstance(pid, str) or not re.fullmatch(r"[0-9a-fA-F]{4}", pid):
            raise ProbeError("invalid USB product ID")
        result.append({"name": name, "vid": vid.lower(), "pid": pid.lower()})
    return result


def probe(root, allowlist):
    root = Path(root)
    detected = []
    for device in sorted(root.iterdir()) if root.exists() else []:
        if not device.is_dir() or not re.fullmatch(r"[0-9]+-[0-9.]+", device.name):
            continue
        try:
            vid = (device / "idVendor").read_text().strip().lower()
            pid = (device / "idProduct").read_text().strip().lower()
        except OSError:
            continue
        if not re.fullmatch(r"[0-9a-f]{4}", vid) or not re.fullmatch(r"[0-9a-f]{4}", pid):
            continue
        for candidate in allowlist:
            if (vid, pid) == (candidate["vid"], candidate["pid"]):
                detected.append({"name": candidate["name"], "usb_path": device.name,
                                 "vid": vid, "pid": pid, "verified": False})
    status = "not_configured" if not allowlist else "candidate_unverified" if detected else "not_detected"
    return {"status": status, "candidates": detected, "diagnostic_operations": []}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allowlist", default="/etc/kvm/jtag-probes.json")
    parser.add_argument("--sysfs-root", default="/sys/bus/usb/devices")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(probe(args.sysfs_root, load_allowlist(args.allowlist)), sort_keys=True))
        return 0
    except (ProbeError, ValueError, OSError) as error:
        print(f"jtag probe: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
