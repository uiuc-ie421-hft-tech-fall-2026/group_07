"""Hub-side EDAC import keeps raw observations separate from findings."""

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/import_rescue_edac.py"
spec = importlib.util.spec_from_file_location("rescue_edac_import", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class RescueEdacImportTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.export = self.root / "export"
        self.target = self.export / "target-01"
        self.target.mkdir(parents=True)
        self.store = self.root / "edac.jsonl"
        self.file = self.target / "edac.json"
        self.data = {"machine_id": "target-01", "source": "linux_edac",
                     "observed_at": "2026-12-11T12:00:00Z", "status": "observed",
                     "controllers": [{"id": "mc0", "corrected": 3, "uncorrected": 0,
                                      "dimms": [{"id": "dimm0", "label": "A2", "corrected": 3,
                                                 "uncorrected": 0}]}]}
        self.write()

    def write(self):
        self.file.write_text(json.dumps(self.data))

    def records(self):
        return [json.loads(line) for line in self.store.read_text().splitlines()]

    def test_imports_once_and_keeps_observations(self):
        self.assertEqual(module.import_snapshots(self.export, self.store), 1)
        self.assertEqual(module.import_snapshots(self.export, self.store), 0)
        self.assertEqual(self.records()[0]["recorded_by"], "rescue_nfs")
        self.assertNotIn("confidence", self.records()[0])
        self.data["observed_at"] = "2026-12-11T12:01:00Z"
        self.write()
        self.assertEqual(module.import_snapshots(self.export, self.store), 1)
        self.assertEqual(len(self.records()), 2)

    def test_failed_append_leaves_store_as_it_was(self):
        module.import_snapshots(self.export, self.store)
        before = self.store.read_bytes()
        self.data["observed_at"] = "2026-12-11T12:01:00Z"
        self.write()
        real = os.write
        for name, fault in (("write", lambda fd, line: real(fd, line[:20])),
                            ("fsync", mock.Mock(side_effect=OSError("full")))):
            with mock.patch.object(os, name, fault), self.assertRaises(OSError):
                module.import_snapshots(self.export, self.store)
            self.assertEqual(self.store.read_bytes(), before)
        self.assertEqual(module.import_snapshots(self.export, self.store), 1)
        self.assertEqual(len(self.records()), 2)

    def test_appends_on_a_new_line_after_a_torn_one(self):
        torn = b'{"machine_id":"target-01","obs'
        self.store.write_bytes(torn)
        self.assertEqual(module.import_snapshots(self.export, self.store), 1)
        old, new = self.store.read_bytes().split(b"\n", 1)
        self.assertEqual(old, torn)
        self.assertEqual(json.loads(new)["machine_id"], "target-01")
        self.assertEqual(module.import_snapshots(self.export, self.store), 0)

    def test_keeps_intel_edac_default_labels_and_rejects_others(self):
        self.data["controllers"][0]["dimms"][0]["label"] = "CPU_SrcID#0_Ha#0_Chan#0_DIMM#0"
        self.write()
        self.assertEqual(module.import_snapshots(self.export, self.store), 1)
        self.assertEqual(self.records()[0]["controllers"][0]["dimms"][0]["label"], "CPU_SrcID#0_Ha#0_Chan#0_DIMM#0")
        self.data.update(observed_at="2026-12-11T12:02:00Z")
        self.data["controllers"][0]["dimms"][0]["label"] = 'bad"label'
        self.write()
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(module.import_snapshots(self.export, self.store), 0)

    def test_rejects_symlink_wrong_identity_and_bad_counter(self):
        self.file.unlink()
        self.file.symlink_to(self.root / "outside")
        self.assertEqual(module.import_snapshots(self.export, self.store), 0)
        self.file.unlink()
        self.data["machine_id"] = "other"
        self.write()
        self.assertEqual(module.import_snapshots(self.export, self.store), 0)
        self.data["machine_id"] = "target-01"
        self.data["controllers"][0]["dimms"][0]["corrected"] = -1
        self.write()
        self.assertEqual(module.import_snapshots(self.export, self.store), 0)
        self.assertEqual(self.records(), [])

    def test_deeply_nested_file_skips_only_its_own_target(self):
        (self.export / "aaa").mkdir()
        (self.export / "aaa" / "edac.json").write_text("[" * 8192)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(module.import_snapshots(self.export, self.store), 1)
        self.assertIn("Skipping aaa", err.getvalue())
        self.assertEqual([record["machine_id"] for record in self.records()], ["target-01"])

    def test_snapshot_from_a_clock_far_ahead_does_not_block_later_ones(self):
        correct = self.data["observed_at"]
        self.data["observed_at"] = "2099-01-01T00:00:00Z"
        self.write()
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(module.import_snapshots(self.export, self.store), 0)
        self.assertIn("ahead of this hub's clock", err.getvalue())
        self.assertEqual(self.store.read_text(), "")
        self.data["observed_at"] = correct
        self.write()
        self.assertEqual(module.import_snapshots(self.export, self.store), 1)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(module.import_snapshots(self.export, self.store), 0)
        self.assertIn("already imported", err.getvalue())
        # A future-dated record already in the store does not hold back a newer, correct snapshot.
        stored = dict(self.data, observed_at="2099-01-01T00:00:00Z", recorded_by="rescue_nfs")
        with self.store.open("a") as handle:
            handle.write(json.dumps(stored) + "\n")
        self.data["observed_at"] = correct.replace("T12:00", "T12:05")
        self.write()
        self.assertEqual(module.import_snapshots(self.export, self.store), 1)


if __name__ == "__main__":
    unittest.main()
