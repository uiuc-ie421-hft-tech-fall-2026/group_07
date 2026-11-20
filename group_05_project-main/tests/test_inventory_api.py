"""Reviewed DMI snapshot import, persistence, and validation."""

import json
from pathlib import Path
import tempfile
import unittest

from server_fixture import ServerFixture


class InventoryApiTest(unittest.TestCase):
    def test_manual_import_and_lookup_survive_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Path(directory) / "inventory.jsonl"
            server = ServerFixture(extra_env={"KVM_INVENTORY_PATH": str(store)}).start()
            self.addCleanup(server.stop)
            snapshot = {"machine_id": "target-01", "source": "linux_dmi",
                        "observed_at": "2026-11-15T12:00:00Z", "status": "observed",
                        "system": {"vendor": "Example Corp", "product": "Lab Server",
                                   "serial": "123", "uuid": "12345678-abcd"},
                        "board": {"vendor": "Example Corp", "name": "Board A", "serial": "B1"},
                        "bios": {"version": "2.1"}}
            status, _, body = server.request("/api/inventory/manual", "POST", snapshot)
            self.assertEqual(status, 201)
            self.assertEqual(json.loads(body)["machine_id"], "target-01")
            self.assertEqual(store.stat().st_mode & 0o777, 0o600)
            server.restart()
            status, _, body = server.request("/api/inventory")
            self.assertEqual(status, 200)
            self.assertEqual(len(json.loads(body)["machines"]), 1)
            status, _, body = server.request("/api/inventory/target-01")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["board"]["name"], "Board A")
            snapshot["board"]["name"] = "Board B"
            self.assertEqual(server.request("/api/inventory/manual", "POST", snapshot)[0], 201)
            status, _, body = server.request("/api/inventory")
            self.assertEqual(status, 200)
            self.assertEqual(len(json.loads(body)["machines"]), 1)
            self.assertEqual(json.loads(body)["machines"][0]["board"]["name"], "Board B")
            status, _, body = server.request("/api/diagnostics/report")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["inventory"][0]["machine_id"], "target-01")
            self.assertEqual(server.request("/api/inventory/missing")[0], 404)
            snapshot["system"]["serial"] = "bad\nserial"
            self.assertEqual(server.request("/api/inventory/manual", "POST", snapshot)[0], 400)



    def test_lookup_notices_a_store_changed_by_another_writer(self):
        # The parsed store is cached between polls; an append from outside must still show up.
        with tempfile.TemporaryDirectory() as directory:
            store = Path(directory) / "inventory.jsonl"
            server = ServerFixture(extra_env={"KVM_INVENTORY_PATH": str(store)}).start()
            self.addCleanup(server.stop)
            snapshot = {"machine_id": "target-01", "source": "linux_dmi",
                        "observed_at": "2026-11-15T12:00:00Z", "status": "observed",
                        "system": {"vendor": "Example Corp", "product": "Lab Server",
                                   "serial": "123", "uuid": "12345678-abcd"},
                        "board": {"vendor": "Example Corp", "name": "Board A", "serial": "B1"},
                        "bios": {"version": "2.1"}}
            self.assertEqual(server.request("/api/inventory/manual", "POST", snapshot)[0], 201)
            self.assertEqual(len(json.loads(server.request("/api/inventory")[2])["machines"]), 1)
            self.assertEqual(len(json.loads(server.request("/api/inventory")[2])["machines"]), 1)
            with store.open("a") as handle:
                handle.write(json.dumps({**snapshot, "machine_id": "target-02"}) + "\n")
            machines = json.loads(server.request("/api/inventory")[2])["machines"]
            self.assertEqual(sorted(machine["machine_id"] for machine in machines), ["target-01", "target-02"])


if __name__ == "__main__":
    unittest.main()
