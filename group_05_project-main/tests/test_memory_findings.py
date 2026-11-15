"""Authenticated memory finding persistence and validation."""

import json
from pathlib import Path
import tempfile
import unittest

from server_fixture import ServerFixture


class MemoryFindingsTest(unittest.TestCase):
    def test_create_latest_history_and_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Path(directory) / "memory.jsonl"
            server = ServerFixture(extra_env={"KVM_MEMORY_FINDINGS_PATH": str(store)}).start()
            self.addCleanup(server.stop)
            finding = {"machine_id": "target-01", "slot_label": "A2", "locator": "CPU0_DIMM_A2",
                       "evidence": ["operator: memtest screen showed errors"],
                       "actionable": ["reseat", "replace"], "confidence": 0.8}
            status, _, body = server.request("/api/diagnostics/memory", "POST", finding)
            self.assertEqual(status, 201)
            created = json.loads(body)
            self.assertEqual(created["slot_label"], "A2")
            self.assertIn("recorded_at", created)
            self.assertEqual(store.stat().st_mode & 0o777, 0o600)
            server.restart()
            status, _, body = server.request("/api/diagnostics/memory/latest")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["slot_label"], "A2")
            status, _, body = server.request("/api/diagnostics/memory/history")
            self.assertEqual(status, 200)
            self.assertEqual(len(json.loads(body)["findings"]), 1)
            status, headers, body = server.request("/api/diagnostics/report")
            self.assertEqual(status, 200)
            self.assertIn("attachment", headers.get("Content-Disposition", ""))
            report = json.loads(body)
            self.assertEqual(report["verification"], "recorded-evidence-only")
            self.assertEqual(report["memory_findings"][0]["slot_label"], "A2")
            self.assertTrue(any(event["action"] == "memory_finding_create"
                                for event in report["audit_events"]))
            finding["confidence"] = 2
            status, _, _ = server.request("/api/diagnostics/memory", "POST", finding)
            self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
