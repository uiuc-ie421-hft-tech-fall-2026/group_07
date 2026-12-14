"""Hub-side rescue inventory import from a mounted NFS work directory."""

import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/import_rescue_inventory.py"
spec = importlib.util.spec_from_file_location("rescue_inventory_import", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class RescueImportTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.export = self.root / "export"
        self.export.mkdir()
        self.store = self.root / "inventory.jsonl"
        self.snapshot = {"machine_id": "target-01", "source": "linux_dmi",
                         "observed_at": "2026-12-09T12:00:00Z", "status": "observed",
                         "system": {"vendor": "Example", "product": "Server", "serial": None, "uuid": None},
                         "board": {"vendor": "Example", "name": "Board", "serial": None},
                         "bios": {"version": "1.0"}}
        (self.export / "target-01").mkdir()
        self.file = self.export / "target-01" / "inventory.json"
        self.write()

    def write(self):
        self.file.write_text(json.dumps(self.snapshot))

    def records(self):
        return [json.loads(line) for line in self.store.read_text().splitlines()]

    def test_imports_once_then_accepts_newer_snapshot(self):
        self.assertEqual(module.import_snapshots(self.export, self.store), 1)
        self.assertEqual(module.import_snapshots(self.export, self.store), 0)
        self.assertEqual(self.records()[0]["recorded_by"], "rescue_nfs")
        self.snapshot["observed_at"] = "2026-12-09T12:01:00Z"
        self.write()
        self.assertEqual(module.import_snapshots(self.export, self.store), 1)
        self.assertEqual(len(self.records()), 2)

    def test_rejects_symlinks_bad_identity_and_invalid_fields(self):
        self.file.unlink()
        self.file.symlink_to(self.root / "outside")
        self.assertEqual(module.import_snapshots(self.export, self.store), 0)
        self.file.unlink()
        self.snapshot["machine_id"] = "other"
        self.write()
        self.assertEqual(module.import_snapshots(self.export, self.store), 0)
        self.snapshot["machine_id"] = "target-01"
        self.snapshot["system"]["serial"] = "bad\nserial"
        self.write()
        self.assertEqual(module.import_snapshots(self.export, self.store), 0)
        self.assertEqual(self.records(), [])

    def test_older_rescue_snapshot_does_not_replace_manual_review(self):
        reviewed = dict(self.snapshot, observed_at="2026-12-09T13:00:00Z", recorded_by="operator")
        self.store.write_text(json.dumps(reviewed) + "\n")
        self.assertEqual(module.import_snapshots(self.export, self.store), 0)
        self.assertEqual(len(self.records()), 1)

    def test_deeply_nested_file_skips_only_its_own_target(self):
        (self.export / "aaa").mkdir()
        (self.export / "aaa" / "inventory.json").write_text("[" * 8192)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(module.import_snapshots(self.export, self.store), 1)
        self.assertIn("Skipping aaa", err.getvalue())
        self.assertEqual([record["machine_id"] for record in self.records()], ["target-01"])

    def test_snapshot_from_a_clock_far_ahead_does_not_block_later_ones(self):
        correct = self.snapshot["observed_at"]
        self.snapshot["observed_at"] = "2099-01-01T00:00:00Z"
        self.write()
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(module.import_snapshots(self.export, self.store), 0)
        self.assertIn("ahead of this hub's clock", err.getvalue())
        self.assertEqual(self.store.read_text(), "")
        self.snapshot["observed_at"] = correct
        self.write()
        self.assertEqual(module.import_snapshots(self.export, self.store), 1)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(module.import_snapshots(self.export, self.store), 0)
        self.assertIn("not newer than stored", err.getvalue())
        # A future-dated record already in the store does not hold back a newer, correct snapshot.
        stored = dict(self.snapshot, observed_at="2099-01-01T00:00:00Z", recorded_by="rescue_nfs")
        with self.store.open("a") as handle:
            handle.write(json.dumps(stored) + "\n")
        self.snapshot["observed_at"] = correct.replace("T12:00", "T12:05")
        self.write()
        self.assertEqual(module.import_snapshots(self.export, self.store), 1)


if __name__ == "__main__":
    unittest.main()
