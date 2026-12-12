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


if __name__ == "__main__":
    unittest.main()
