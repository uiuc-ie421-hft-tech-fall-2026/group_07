#!/usr/bin/env python3
"""Collect local block-device and SMART health for the hub status API."""

import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import time

DEFAULT_MONITORED_PATHS = (
    ("releases", "/opt/pikvm-releases"),
    ("uploads", "/var/lib/kvm/uploads"),
    ("images", "/var/lib/kvm/images"),
    ("data", "/var/lib/kvm"),
)
WARN_FREE_RATIO = 0.15
CRIT_FREE_RATIO = 0.05
MAX_REPORT_AGE_S = 300
_CAPACITY_SEVERITY = {"ok": 0, "missing": 1, "warning": 2, "critical": 3, "full": 4}


def probe_json(args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=8, check=False)
    except FileNotFoundError:
        return None, "unavailable"
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except OSError:
        return None, "error"
    try:
        return json.loads(result.stdout), None
    except ValueError:
        return None, "error"


def run_json(args):
    payload, _error = probe_json(args)
    return payload


def _classify_smart(smart, error):
    if error is not None:
        return "unknown", error
    if smart is None:
        return "unknown", "unavailable"
    status = smart.get("smart_status") if isinstance(smart, dict) else None
    passed = status.get("passed") if isinstance(status, dict) else None
    if passed is True:
        return "passed", "passed"
    if passed is False:
        return "failed", "failed"
    return "unknown", "unknown"


def collect_filesystems(paths=DEFAULT_MONITORED_PATHS, stat_fn=os.stat, statvfs_fn=os.statvfs):
    grouped = {}
    missing_paths = []
    for role, raw_path in paths:
        path = str(raw_path)
        try:
            st = stat_fn(path)
            vfs = statvfs_fn(path)
        except FileNotFoundError:
            missing_paths.append({"role": role, "path": path, "error": "missing"})
            continue
        except OSError:
            missing_paths.append({"role": role, "path": path, "error": "unavailable"})
            continue
        device_id = st.st_dev
        entry = grouped.get(device_id)
        if entry is None:
            total_bytes = vfs.f_frsize * vfs.f_blocks
            free_bytes = vfs.f_frsize * vfs.f_bavail
            used_bytes = max(0, total_bytes - vfs.f_frsize * vfs.f_bfree)
            free_ratio = (free_bytes / total_bytes) if total_bytes > 0 else 0.0
            if total_bytes <= 0 or free_bytes <= 0:
                state = "full"
            elif free_ratio <= CRIT_FREE_RATIO:
                state = "critical"
            elif free_ratio <= WARN_FREE_RATIO:
                state = "warning"
            else:
                state = "ok"
            entry = {
                "device_id": device_id,
                "roles": [],
                "paths": [],
                "total_bytes": total_bytes,
                "used_bytes": used_bytes,
                "free_bytes": free_bytes,
                "free_ratio": round(free_ratio, 4),
                "state": state,
            }
            grouped[device_id] = entry
        entry["roles"].append(role)
        entry["paths"].append(path)

    filesystems = list(grouped.values())
    overall_state = "ok"
    if missing_paths:
        overall_state = "missing"
    for fs in filesystems:
        if _CAPACITY_SEVERITY[fs["state"]] > _CAPACITY_SEVERITY[overall_state]:
            overall_state = fs["state"]
    return {
        "state": overall_state,
        "warn_free_ratio": WARN_FREE_RATIO,
        "crit_free_ratio": CRIT_FREE_RATIO,
        "total_bytes": sum(fs["total_bytes"] for fs in filesystems),
        "used_bytes": sum(fs["used_bytes"] for fs in filesystems),
        "free_bytes": sum(fs["free_bytes"] for fs in filesystems),
        "filesystems": filesystems,
        "missing_paths": missing_paths,
    }


def evaluate_report_age(report, now_unix=None, max_age_s=MAX_REPORT_AGE_S):
    now = time.time() if now_unix is None else now_unix
    collected_at = report.get("collected_at_unix") if isinstance(report, dict) else None
    if (
        isinstance(collected_at, bool)
        or not isinstance(collected_at, (int, float))
        or not math.isfinite(collected_at)
        or isinstance(now, bool)
        or not isinstance(now, (int, float))
        or not math.isfinite(now)
    ):
        return {"report_state": "stale", "stale": True, "age_seconds": None, "reason": "missing_timestamp"}
    age = now - collected_at
    if age < 0:
        return {"report_state": "stale", "stale": True, "age_seconds": age, "reason": "future_timestamp"}
    if age > max_age_s:
        return {"report_state": "stale", "stale": True, "age_seconds": age, "reason": "expired"}
    return {"report_state": "fresh", "stale": False, "age_seconds": age, "reason": None}


def evaluate_report(report, now_unix=None, max_age_s=MAX_REPORT_AGE_S):
    age = evaluate_report_age(report, now_unix=now_unix, max_age_s=max_age_s)
    devices = report.get("devices", []) if isinstance(report, dict) and isinstance(report.get("devices"), list) else []
    if any(d.get("smart_health") == "failed" for d in devices if isinstance(d, dict)):
        disk_health = "failed"
    elif not devices or any(d.get("smart_health") != "passed" for d in devices if isinstance(d, dict)):
        disk_health = "unknown"
    else:
        disk_health = "passed"
    capacity = report.get("capacity") if isinstance(report, dict) else None
    free_space = capacity.get("state", "unknown") if isinstance(capacity, dict) else "unknown"
    return {
        "disk_health": disk_health,
        "free_space": free_space,
        "report_age": age,
        "stale": age["stale"],
    }


def collect(run=run_json, paths=None, stat_fn=os.stat, statvfs_fn=os.statvfs, now_fn=time.time):
    def invoke(cmd):
        if run is run_json:
            return probe_json(cmd)
        try:
            return run(cmd), None
        except FileNotFoundError:
            return None, "unavailable"
        except subprocess.TimeoutExpired:
            return None, "timeout"
        except (OSError, ValueError):
            return None, "error"

    capacity = collect_filesystems(paths, stat_fn=stat_fn, statvfs_fn=statvfs_fn) if paths is not None else None
    listing, _lsblk_error = invoke(["lsblk", "-J", "-b", "-o", "NAME,PATH,TYPE,SIZE,MODEL,TRAN,ROTA,MOUNTPOINT"])
    if not isinstance(listing, dict) or not isinstance(listing.get("blockdevices"), list):
        payload = {"ok": False, "error": "lsblk_unavailable", "devices": []}
        if capacity is not None:
            payload["capacity"] = capacity
        return payload
    devices = []
    for disk in listing["blockdevices"][:64]:
        if not isinstance(disk, dict) or disk.get("type") != "disk":
            continue
        path = disk.get("path")
        if not isinstance(path, str) or not path.startswith("/dev/") or "/" in path[5:]:
            continue
        smart, smart_error = invoke(["smartctl", "-j", "-H", path])
        smart_health, smart_state = _classify_smart(smart, smart_error)
        devices.append({"name": disk.get("name"), "path": path, "size_bytes": disk.get("size"),
                        "model": disk.get("model"), "transport": disk.get("tran"),
                        "rotational": disk.get("rota"),
                        "smart_health": smart_health,
                        "smart_state": smart_state})
    payload = {
        "ok": True,
        "collected_at_unix": int(now_fn()),
        "max_age_seconds": MAX_REPORT_AGE_S,
        "devices": devices,
    }
    if capacity is not None:
        payload["capacity"] = capacity
    return payload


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
    payload = collect(paths=DEFAULT_MONITORED_PATHS)
    write_atomic(args.output, payload)
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
