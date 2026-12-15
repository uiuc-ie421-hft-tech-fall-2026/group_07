"""Storage collector preserves unavailable SMART as unknown."""

import importlib.util
from pathlib import Path
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/storage_status.py"
spec = importlib.util.spec_from_file_location("storage_status", SCRIPT)
storage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(storage)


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
