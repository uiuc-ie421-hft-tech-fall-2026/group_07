"""Imported EDAC observations are readable without creating findings."""

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

from server_fixture import ServerFixture


IMPORTER = Path(__file__).resolve().parents[1] / "scripts/import_rescue_edac.py"
spec = importlib.util.spec_from_file_location("rescue_edac_import", IMPORTER)
importer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(importer)


class EdacApiTest(unittest.TestCase):
    def test_imported_observation_is_read_only_and_survives_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            export = root / "export"
            target = export / "target-01"
            target.mkdir(parents=True)
            store = root / "edac.jsonl"
            finding_store = root / "findings.jsonl"
            snapshot = {"machine_id": "target-01", "source": "linux_edac",
                        "observed_at": "2026-12-11T12:00:00Z", "status": "observed",
                        "controllers": [{"id": "mc0", "corrected": 2, "uncorrected": 0,
                                         "dimms": [{"id": "dimm0", "label": "A2", "corrected": 2,
                                                    "uncorrected": 0}]}]}
            (target / "edac.json").write_text(json.dumps(snapshot))
            self.assertEqual(importer.import_snapshots(export, store), 1)
            server = ServerFixture(extra_env={"KVM_EDAC_PATH": str(store),
                                              "KVM_MEMORY_FINDINGS_PATH": str(finding_store)}).start()
            self.addCleanup(server.stop)
            status, _, body = server.request("/api/diagnostics/edac/latest")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["controllers"][0]["dimms"][0]["label"], "A2")
            report = json.loads(server.request("/api/diagnostics/report")[2])
            self.assertEqual(report["edac_observation"]["machine_id"], "target-01")
            self.assertIsNone(report["clock_observation"])
            self.assertEqual(server.request("/api/diagnostics/edac/latest", "POST", {})[0], 405)
            self.assertEqual(json.loads(server.request("/api/diagnostics/memory/latest")[2]), None)
            self.assertFalse(finding_store.exists())
            server.restart()
            status, _, body = server.request("/api/diagnostics/edac/history")
            self.assertEqual(status, 200)
            self.assertEqual(len(json.loads(body)["observations"]), 1)

    def test_missing_and_malformed_store_records(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Path(directory) / "edac.jsonl"
            server = ServerFixture(extra_env={"KVM_EDAC_PATH": str(store)}).start()
            self.addCleanup(server.stop)
            self.assertIsNone(json.loads(server.request("/api/diagnostics/edac/latest")[2]))
            store.write_text("bad json\n" + json.dumps({"source": "wrong"}) + "\n")
            self.assertEqual(json.loads(server.request("/api/diagnostics/edac/history")[2]),
                             {"observations": []})

    def test_reordered_edac_imports_keep_history_and_exact_repeats_dedup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "export" / "target-01"
            target.mkdir(parents=True)
            store = root / "edac.jsonl"
            base = {"machine_id": "target-01", "source": "linux_edac", "status": "observed",
                    "controllers": [{"id": "mc0", "corrected": 2, "uncorrected": 0,
                                     "dimms": [{"id": "dimm0", "label": "A2", "corrected": 2, "uncorrected": 0}]}]}
            newer = dict(base, observed_at="2026-12-12T12:00:00Z")
            older = dict(base, observed_at="2026-12-11T12:00:00Z",
                         controllers=[{"id": "mc0", "corrected": 1, "uncorrected": 0,
                                       "dimms": [{"id": "dimm0", "label": "A2", "corrected": 1, "uncorrected": 0}]}])
            (target / "edac.json").write_text(json.dumps(newer))
            self.assertEqual(importer.import_snapshots(root / "export", store), 1)
            (target / "edac.json").write_text(json.dumps(older))
            self.assertEqual(importer.import_snapshots(root / "export", store), 1)
            self.assertEqual(importer.import_snapshots(root / "export", store), 0)
            server = ServerFixture(extra_env={"KVM_EDAC_PATH": str(store)}).start()
            self.addCleanup(server.stop)
            observations = json.loads(server.request("/api/diagnostics/edac/history")[2])["observations"]
            self.assertEqual(len(observations), 2)
            # Capture-time ordered even though the newer one was imported first.
            self.assertEqual(observations[0]["observed_at"], "2026-12-11T12:00:00Z")
            self.assertEqual(json.loads(server.request("/api/diagnostics/edac/latest")[2])["observed_at"],
                             "2026-12-12T12:00:00Z")


if __name__ == "__main__":
    unittest.main()
