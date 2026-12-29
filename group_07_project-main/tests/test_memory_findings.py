"""Authenticated memory finding persistence and validation."""

import json
from pathlib import Path
import resource
import signal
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

    def test_resolving_a_finding_closes_it_until_a_new_one_is_recorded(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Path(directory) / "memory.jsonl"
            server = ServerFixture(extra_env={"KVM_MEMORY_FINDINGS_PATH": str(store)}).start()
            self.addCleanup(server.stop)

            def finding(slot, confidence=0.8, **extra):
                return {"machine_id": "target-01", "slot_label": slot, "evidence": ["rescue-edac: uncorrected=1"],
                        "actionable": [], "confidence": confidence, **extra}

            def get(path):
                status, _, body = server.request(path)
                self.assertEqual(status, 200)
                return json.loads(body)

            # A client cannot store a finding that already looks resolved.
            status, _, body = server.request("/api/diagnostics/memory", "POST",
                                             finding("A2", resolved={"note": "fake"}, type="resolution"))
            self.assertEqual(status, 201)
            self.assertNotIn("resolved", json.loads(body))
            self.assertEqual(server.request("/api/diagnostics/memory", "POST", finding("B1", 0.4))[0], 201)
            self.assertEqual(get("/api/agent/observation")["memory_finding"]["slot_label"], "B1")

            resolve = {"machine_id": "target-01", "slot_label": "B1", "note": "Reseated; no errors after retest"}
            for bad in ({}, {**resolve, "note": ""}, {**resolve, "slot_label": 5}):
                self.assertEqual(server.request("/api/diagnostics/memory/resolve", "POST", bad)[0], 400)
            self.assertEqual(server.request("/api/diagnostics/memory/resolve", "POST",
                                            {**resolve, "slot_label": "Z9"})[0], 404)
            self.assertEqual(server.request("/api/diagnostics/memory/resolve")[0], 405)
            status, _, body = server.request("/api/diagnostics/memory/resolve", "POST", resolve)
            self.assertEqual(status, 201)
            self.assertEqual(json.loads(body)["type"], "resolution")
            # Already closed: nothing left to resolve for that slot.
            self.assertEqual(server.request("/api/diagnostics/memory/resolve", "POST", resolve)[0], 404)

            history = get("/api/diagnostics/memory/history")["findings"]
            self.assertEqual([item["slot_label"] for item in history], ["A2", "B1"])
            self.assertNotIn("resolved", history[0])
            self.assertEqual(history[1]["resolved"]["note"], "Reseated; no errors after retest")
            self.assertIn("resolved_at", history[1]["resolved"])
            # The open finding drives triage again; the resolved one no longer does.
            self.assertEqual(get("/api/agent/observation")["memory_finding"]["slot_label"], "A2")
            self.assertEqual(get("/api/diagnostics/memory/latest")["slot_label"], "B1")
            report = get("/api/diagnostics/report")
            self.assertEqual(len(report["memory_findings"]), 2)
            self.assertTrue(any(event["action"] == "memory_finding_resolve" for event in report["audit_events"]))

            server.request("/api/diagnostics/memory/resolve", "POST", {**resolve, "slot_label": "A2"})
            self.assertIsNone(get("/api/agent/observation")["memory_finding"])
            # A new finding for the same slot is open even though an older one was resolved.
            self.assertEqual(server.request("/api/diagnostics/memory", "POST", finding("B1"))[0], 201)
            server.restart()
            self.assertEqual(get("/api/agent/observation")["memory_finding"]["slot_label"], "B1")
            history = get("/api/diagnostics/memory/history")["findings"]
            self.assertEqual([("resolved" in item) for item in history], [True, True, False])

    def test_a_failed_or_interrupted_write_does_not_lose_the_next_finding(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Path(directory) / "memory.jsonl"
            store.write_text('{"machine_id": "cut sh')  # a crash left half a line
            server = ServerFixture(extra_env={"KVM_MEMORY_FINDINGS_PATH": str(store)})
            server.preexec_fn = lambda: signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            server.start()
            self.addCleanup(server.stop)

            def post(slot):
                return server.request("/api/diagnostics/memory", "POST", {
                    "machine_id": "target-01", "slot_label": slot, "evidence": ["e" * 500] * 8,
                    "actionable": [], "confidence": 0.5})[0]

            def limit_file_size(size):
                resource.prlimit(server.proc.pid, resource.RLIMIT_FSIZE, (size, resource.RLIM_INFINITY))

            self.assertEqual(post("A1"), 201)
            before = store.read_bytes()
            limit_file_size(len(before) + 100)  # the volume fills part way through the next record
            self.assertEqual(post("B1"), 503)
            self.assertEqual(store.read_bytes(), before)
            limit_file_size(resource.RLIM_INFINITY)
            self.assertEqual(post("C1"), 201)
            findings = json.loads(server.request("/api/diagnostics/memory/history")[2])["findings"]
            self.assertEqual([item["slot_label"] for item in findings], ["A1", "C1"])

    def test_observation_follows_the_store_when_it_changes_outside_the_api(self):
        # kvm-web keeps the latest open finding until the store file changes (size, time or inode),
        # so a store edited or replaced by another tool is read again.
        with tempfile.TemporaryDirectory() as directory:
            store = Path(directory) / "memory.jsonl"
            server = ServerFixture(extra_env={"KVM_MEMORY_FINDINGS_PATH": str(store)}).start()
            self.addCleanup(server.stop)

            def latest():
                status, _, body = server.request("/api/agent/observation")
                self.assertEqual(status, 200)
                return json.loads(body)["memory_finding"]

            def record(slot):
                return json.dumps({"machine_id": "target-01", "slot_label": slot, "evidence": ["x"],
                                   "actionable": [], "confidence": 0.9, "recorded_at": "2026-12-01T00:00:00Z"})

            self.assertIsNone(latest())
            store.write_text(record("A1") + "\n")
            self.assertEqual(latest()["slot_label"], "A1")
            self.assertEqual(latest()["slot_label"], "A1")  # unchanged store: the kept answer
            with store.open("a") as handle:
                handle.write(record("B2") + "\n")
            self.assertEqual(latest()["slot_label"], "B2")
            replacement = Path(directory) / "memory.new"
            replacement.write_text(record("C3") + "\n")
            replacement.replace(store)  # same size, new inode
            self.assertEqual(latest()["slot_label"], "C3")
            store.unlink()
            self.assertIsNone(latest())


if __name__ == "__main__":
    unittest.main()
