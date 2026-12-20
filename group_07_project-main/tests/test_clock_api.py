"""Imported PTP capability observations have authenticated read-only routes."""

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

from server_fixture import ServerFixture

IMPORTER = Path(__file__).resolve().parents[1] / "scripts/import_rescue_clock.py"
spec = importlib.util.spec_from_file_location("rescue_clock_import", IMPORTER)
importer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(importer)


class ClockApiTest(unittest.TestCase):
    def test_imported_discovery_is_read_only_and_survives_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            export = root / "export"
            target = export / "target-01"
            target.mkdir(parents=True)
            store = root / "clock.jsonl"
            snapshot = {"machine_id": "target-01", "source": "linux_ptp_sysfs",
                        "observed_at": "2026-12-12T12:00:00Z", "status": "discovered",
                        "clocks": [{"id": "ptp0", "name": "eth0 PHC", "max_adjustment": 500000000, "pins": 2}]}
            (target / "clock.json").write_text(json.dumps(snapshot))
            self.assertEqual(importer.import_snapshots(export, store), 1)
            server = ServerFixture(extra_env={"KVM_CLOCK_PATH": str(store)}).start()
            self.addCleanup(server.stop)
            status, _, body = server.request("/api/diagnostics/clock/latest")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["clocks"][0]["name"], "eth0 PHC")
            report = json.loads(server.request("/api/diagnostics/report")[2])
            self.assertEqual(report["clock_observation"]["machine_id"], "target-01")
            self.assertIsNone(report["edac_observation"])
            self.assertEqual(server.request("/api/diagnostics/clock/latest", "POST", {})[0], 405)
            server.restart()
            status, _, body = server.request("/api/diagnostics/clock/history")
            self.assertEqual(status, 200)
            self.assertEqual(len(json.loads(body)["observations"]), 1)

    def test_missing_and_other_source_records(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Path(directory) / "clock.jsonl"
            server = ServerFixture(extra_env={"KVM_CLOCK_PATH": str(store)}).start()
            self.addCleanup(server.stop)
            self.assertIsNone(json.loads(server.request("/api/diagnostics/clock/latest")[2]))
            store.write_text("bad json\n" + json.dumps({"source": "linux_edac"}) + "\n")
            self.assertEqual(json.loads(server.request("/api/diagnostics/clock/history")[2]),
                             {"observations": []})

    def test_reordered_imports_keep_history_but_an_exact_repeat_is_deduplicated(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            export = root / "export"
            target = export / "target-01"
            target.mkdir(parents=True)
            store = root / "clock.jsonl"
            newer = {"machine_id": "target-01", "source": "linux_ptp_sysfs",
                     "observed_at": "2026-12-12T12:00:00Z", "status": "discovered",
                     "clocks": [{"id": "ptp0", "name": "eth0 PHC"}]}
            older = {"machine_id": "target-01", "source": "linux_ptp_sysfs",
                     "observed_at": "2026-12-11T12:00:00Z", "status": "discovered",
                     "clocks": [{"id": "ptp0", "name": "eth0 PHC"}]}
            # The newer snapshot is imported first, as a resync after a failed transfer would do.
            (target / "clock.json").write_text(json.dumps(newer))
            self.assertEqual(importer.import_snapshots(export, store), 1)
            # The older one arriving late is still history, not a duplicate.
            (target / "clock.json").write_text(json.dumps(older))
            self.assertEqual(importer.import_snapshots(export, store), 1)
            # Repeating either exact observation imports nothing.
            self.assertEqual(importer.import_snapshots(export, store), 0)
            (target / "clock.json").write_text(json.dumps(newer))
            self.assertEqual(importer.import_snapshots(export, store), 0)
            server = ServerFixture(extra_env={"KVM_CLOCK_PATH": str(store)}).start()
            self.addCleanup(server.stop)
            observations = json.loads(server.request("/api/diagnostics/clock/history")[2])["observations"]
            self.assertEqual(len(observations), 2)
            # The API serves the latest by capture time even though it was imported first.
            self.assertEqual(json.loads(server.request("/api/diagnostics/clock/latest")[2])["observed_at"],
                             "2026-12-12T12:00:00Z")

    def test_a_far_future_observation_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "export" / "target-01"
            target.mkdir(parents=True)
            store = root / "clock.jsonl"
            snapshot = {"machine_id": "target-01", "source": "linux_ptp_sysfs",
                        "observed_at": "2999-01-01T00:00:00Z", "status": "discovered", "clocks": []}
            (target / "clock.json").write_text(json.dumps(snapshot))
            self.assertEqual(importer.import_snapshots(root / "export", store), 0)
            server = ServerFixture(extra_env={"KVM_CLOCK_PATH": str(store)}).start()
            self.addCleanup(server.stop)
            self.assertIsNone(json.loads(server.request("/api/diagnostics/clock/latest")[2]))


if __name__ == "__main__":
    unittest.main()
