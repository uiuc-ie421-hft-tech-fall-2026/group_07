"""Storage collector preserves unavailable SMART, deduplicates mounts, and flags stale reports."""

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/storage_status.py"
spec = importlib.util.spec_from_file_location("storage_status", SCRIPT)
storage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(storage)


def _stat_map(entries):
    def fake_stat(path):
        if path not in entries:
            raise FileNotFoundError(path)
        value = entries[path]
        if isinstance(value, Exception):
            raise value
        return SimpleNamespace(st_dev=value[0])

    def fake_statvfs(path):
        if path not in entries:
            raise FileNotFoundError(path)
        value = entries[path]
        if isinstance(value, Exception):
            raise value
        _dev, frsize, blocks, bfree, bavail = value
        return SimpleNamespace(f_frsize=frsize, f_blocks=blocks, f_bfree=bfree, f_bavail=bavail)

    return fake_stat, fake_statvfs


class StorageStatusTest(unittest.TestCase):
    def test_collects_disks_and_does_not_claim_smart_health_when_unavailable(self):
        calls = []

        def fake_run(args):
            calls.append(args)
            if args[0] == "lsblk":
                return {"blockdevices": [
                    {"name": "sda", "path": "/dev/sda", "type": "disk", "size": 1000},
                    {"name": "sda1", "path": "/dev/sda1", "type": "part", "size": 500},
                    {"name": "nvme0n1", "path": "/dev/nvme0n1", "type": "disk", "size": 2000}]}
            return {"smart_status": {"passed": True}} if args[-1] == "/dev/sda" else None

        result = storage.collect(fake_run)
        self.assertTrue(result["ok"])
        self.assertEqual([(item["path"], item["smart_health"]) for item in result["devices"]],
                         [("/dev/sda", "passed"), ("/dev/nvme0n1", "unknown")])
        self.assertEqual([call[-1] for call in calls[1:]], ["/dev/sda", "/dev/nvme0n1"])

    def test_unavailable_lsblk_is_explicit(self):
        self.assertEqual(storage.collect(lambda _args: None),
                         {"ok": False, "error": "lsblk_unavailable", "devices": []})

    def test_absent_smartctl_timeout_and_errors_are_distinct_from_healthy(self):
        disks = {"blockdevices": [
            {"name": "sda", "path": "/dev/sda", "type": "disk", "size": 1000},
            {"name": "sdb", "path": "/dev/sdb", "type": "disk", "size": 1000},
            {"name": "sdc", "path": "/dev/sdc", "type": "disk", "size": 1000},
            {"name": "sdd", "path": "/dev/sdd", "type": "disk", "size": 1000},
            {"name": "sde", "path": "/dev/sde", "type": "disk", "size": 1000},
            {"name": "sdf", "path": "/dev/sdf", "type": "disk", "size": 1000},
        ]}

        def fake_subprocess_run(args, **_kwargs):
            if args[0] == "lsblk":
                return SimpleNamespace(stdout=json.dumps(disks))
            target = args[-1]
            if target == "/dev/sda":
                return SimpleNamespace(stdout=json.dumps({"smart_status": {"passed": True}}))
            if target == "/dev/sdb":
                return SimpleNamespace(stdout=json.dumps({"smart_status": {"passed": False}}))
            if target == "/dev/sdc":
                raise FileNotFoundError("smartctl")
            if target == "/dev/sdd":
                raise subprocess.TimeoutExpired(args, 8)
            if target == "/dev/sde":
                return SimpleNamespace(stdout="not-json")
            return SimpleNamespace(stdout=json.dumps({}))

        with mock.patch.object(storage.subprocess, "run", side_effect=fake_subprocess_run):
            result = storage.collect(now_fn=lambda: 1000)

        self.assertEqual(
            [(item["path"], item["smart_health"], item["smart_state"]) for item in result["devices"]],
            [
                ("/dev/sda", "passed", "passed"),
                ("/dev/sdb", "failed", "failed"),
                ("/dev/sdc", "unknown", "unavailable"),
                ("/dev/sdd", "unknown", "timeout"),
                ("/dev/sde", "unknown", "error"),
                ("/dev/sdf", "unknown", "unknown"),
            ],
        )
        self.assertEqual(storage.evaluate_report(result, now_unix=1010)["disk_health"], "failed")

    def test_shared_mount_deduplication_and_external_mount(self):
        paths = (
            ("releases", "/opt/pikvm-releases"),
            ("uploads", "/var/lib/kvm/uploads"),
            ("images", "/mnt/ssd/images"),
            ("data", "/var/lib/kvm"),
        )
        # Three paths share filesystem 10 (1000 bytes total, 600 free); images is on mount 20 (5000, 4000 free).
        stat_fn, statvfs_fn = _stat_map({
            "/opt/pikvm-releases": (10, 100, 10, 6, 6),
            "/var/lib/kvm/uploads": (10, 100, 10, 6, 6),
            "/var/lib/kvm": (10, 100, 10, 6, 6),
            "/mnt/ssd/images": (20, 100, 50, 40, 40),
        })
        capacity = storage.collect_filesystems(paths, stat_fn=stat_fn, statvfs_fn=statvfs_fn)
        self.assertEqual(capacity["state"], "ok")
        self.assertEqual(len(capacity["filesystems"]), 2)
        self.assertEqual(capacity["total_bytes"], 6000)
        self.assertEqual(capacity["free_bytes"], 4600)
        self.assertEqual(capacity["used_bytes"], 1400)
        by_dev = {fs["device_id"]: fs for fs in capacity["filesystems"]}
        self.assertEqual(by_dev[10]["roles"], ["releases", "uploads", "data"])
        self.assertEqual(by_dev[20]["roles"], ["images"])
        self.assertEqual(capacity["missing_paths"], [])

    def test_missing_ssd_and_missing_mount_are_explicit(self):
        paths = (
            ("data", "/var/lib/kvm"),
            ("images", "/mnt/missing-ssd/images"),
        )
        stat_fn, statvfs_fn = _stat_map({
            "/var/lib/kvm": (10, 100, 10, 8, 8),
        })
        result = storage.collect(
            run=lambda _args: {"blockdevices": []},
            paths=paths,
            stat_fn=stat_fn,
            statvfs_fn=statvfs_fn,
            now_fn=lambda: 2000,
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["devices"], [])
        self.assertEqual(result["capacity"]["state"], "missing")
        self.assertEqual(
            result["capacity"]["missing_paths"],
            [{"role": "images", "path": "/mnt/missing-ssd/images", "error": "missing"}],
        )
        summary = storage.evaluate_report(result, now_unix=2005)
        self.assertEqual(summary["disk_health"], "unknown")
        self.assertEqual(summary["free_space"], "missing")
        self.assertFalse(summary["stale"])

    def test_full_warning_and_critical_filesystem_thresholds(self):
        cases = (
            ((10, 100, 100, 0, 0), "full"),
            ((10, 100, 100, 5, 0), "full"),
            ((10, 100, 100, 5, 5), "critical"),
            ((10, 100, 100, 15, 15), "warning"),
            ((10, 100, 100, 16, 16), "ok"),
        )
        for spec_entry, expected in cases:
            with self.subTest(expected=expected, entry=spec_entry):
                stat_fn, statvfs_fn = _stat_map({"/var/lib/kvm": spec_entry})
                capacity = storage.collect_filesystems(
                    (("data", "/var/lib/kvm"),),
                    stat_fn=stat_fn,
                    statvfs_fn=statvfs_fn,
                )
                self.assertEqual(capacity["state"], expected)
                self.assertEqual(capacity["filesystems"][0]["state"], expected)

        # Full filesystem takes precedence over a missing path.
        stat_fn, statvfs_fn = _stat_map({"/var/lib/kvm": (10, 100, 100, 0, 0)})
        combined = storage.collect_filesystems(
            (("data", "/var/lib/kvm"), ("images", "/mnt/absent")),
            stat_fn=stat_fn,
            statvfs_fn=statvfs_fn,
        )
        self.assertEqual(combined["state"], "full")

    def test_stale_delayed_healthy_report_is_explicitly_flagged(self):
        report = {
            "ok": True,
            "collected_at_unix": 1000,
            "devices": [{"path": "/dev/sda", "smart_health": "passed", "smart_state": "passed"}],
            "capacity": {"state": "ok"},
        }
        fresh = storage.evaluate_report(report, now_unix=1300)
        self.assertFalse(fresh["stale"])
        self.assertEqual(fresh["disk_health"], "passed")
        self.assertEqual(fresh["free_space"], "ok")
        self.assertEqual(fresh["report_age"], {"report_state": "fresh", "stale": False, "age_seconds": 300, "reason": None})

        stale = storage.evaluate_report(report, now_unix=1301)
        self.assertTrue(stale["stale"])
        self.assertEqual(stale["disk_health"], "passed")
        self.assertEqual(stale["free_space"], "ok")
        self.assertEqual(stale["report_age"], {"report_state": "stale", "stale": True, "age_seconds": 301, "reason": "expired"})

        future = storage.evaluate_report_age(report, now_unix=990)
        self.assertEqual(future, {"report_state": "stale", "stale": True, "age_seconds": -10, "reason": "future_timestamp"})

        for bad_report in ({"devices": []}, {"collected_at_unix": True}, {"collected_at_unix": float("nan")}):
            with self.subTest(bad_report=bad_report):
                self.assertEqual(
                    storage.evaluate_report_age(bad_report, now_unix=1000),
                    {"report_state": "stale", "stale": True, "age_seconds": None, "reason": "missing_timestamp"},
                )

    def test_no_deletion_or_cleanup_is_invoked_and_main_writes_capacity(self):
        def fake_run(args):
            if args[0] == "lsblk":
                return {"blockdevices": [{"name": "sda", "path": "/dev/sda", "type": "disk", "size": 1000}]}
            raise subprocess.TimeoutExpired(args, 8)

        stat_fn, statvfs_fn = _stat_map({"/var/lib/kvm": (10, 100, 100, 0, 0)})
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "storage.json"
            with mock.patch.object(os, "unlink", side_effect=AssertionError("unlink must not run")), \
                 mock.patch.object(os, "remove", side_effect=AssertionError("remove must not run")), \
                 mock.patch.object(os, "rmdir", side_effect=AssertionError("rmdir must not run")), \
                 mock.patch.object(shutil, "rmtree", side_effect=AssertionError("rmtree must not run")), \
                 mock.patch.object(Path, "unlink", side_effect=AssertionError("Path.unlink must not run")):
                result = storage.collect(
                    run=fake_run,
                    paths=(("data", "/var/lib/kvm"), ("images", "/mnt/absent")),
                    stat_fn=stat_fn,
                    statvfs_fn=statvfs_fn,
                    now_fn=lambda: 1000,
                )
                evaluated = storage.evaluate_report(result, now_unix=1500)
                self.assertEqual(result["devices"][0]["smart_state"], "timeout")
                self.assertEqual(result["capacity"]["state"], "full")
                self.assertTrue(evaluated["stale"])

                with mock.patch.object(storage, "collect", return_value=result), \
                     mock.patch("sys.argv", ["storage_status.py", "--output", str(output)]):
                    self.assertEqual(storage.main(), 0)
            written = json.loads(output.read_text())
            self.assertEqual(written["capacity"]["state"], "full")
