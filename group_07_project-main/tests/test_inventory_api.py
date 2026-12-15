"""Reviewed DMI snapshot import, persistence, and validation."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from server_fixture import ServerFixture


class InventoryApiTest(unittest.TestCase):
    def test_boot_report_requires_bearer_and_boot_subnet(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            token = root / "boot_token"
            token.write_text("a" * 64 + "\n")
            token.chmod(0o600)
            netboot = root / "netboot.conf"
            netboot.write_text("ADDR=192.168.66.1/24\n")
            store = root / "inventory.jsonl"
            server = ServerFixture(extra_env={"KVM_BOOT_TOKEN_PATH": str(token),
                                              "KVM_BOOT_NETBOOT_CONFIG": str(netboot),
                                              "KVM_INVENTORY_PATH": str(store)}).start()
            self.addCleanup(server.stop)
            payload = {"machine_id": "target-01", "source": "linux_dmi",
                       "observed_at": "2026-12-09T12:00:00Z", "status": "observed",
                       "system": {"vendor": "Example", "product": "Server", "serial": None, "uuid": None},
                       "board": {"vendor": "Example", "name": "Board", "serial": None},
                       "bios": {"version": "1.0"}}
            headers = {"X-KVM-Boot-IP": "192.168.66.50", "Authorization": "Bearer " + "a" * 64}
            self.assertEqual(server.request("/api/inventory/report", "GET", headers=headers)[0], 405)
            self.assertEqual(server.request("/api/inventory/report", "POST", payload,
                                            {"X-KVM-Boot-IP": "192.168.66.50"})[0], 401)
            self.assertEqual(server.request("/api/inventory/report", "POST", payload,
                                            {**headers, "X-KVM-Boot-IP": "203.0.113.5"})[0], 401)
            self.assertEqual(server.request("/api/inventory/report", "POST", payload,
                                            {**headers, "Authorization": "Bearer " + "b" * 64})[0], 401)
            status, _, body = server.request("/api/inventory/report", "POST", payload, headers)
            self.assertEqual(status, 201)
            self.assertEqual(json.loads(body)["recorded_by"], "rescue_boot")
            self.assertEqual(json.loads(server.request("/api/inventory/target-01")[2])["recorded_by"],
                             "rescue_boot")
            for _ in range(9):
                self.assertEqual(server.request("/api/inventory/report", "POST", payload, headers)[0], 201)
            self.assertEqual(server.request("/api/inventory/report", "POST", payload, headers)[0], 429)
            token.chmod(0o644)
            self.assertEqual(server.request("/api/inventory/report", "POST", payload, headers)[0], 401)

    def test_rescue_snapshot_appears_in_inventory_api(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            export = root / "export"
            target = export / "target-01"
            target.mkdir(parents=True)
            store = root / "inventory.jsonl"
            snapshot = {"machine_id": "target-01", "source": "linux_dmi",
                        "observed_at": "2026-12-09T12:00:00Z", "status": "observed",
                        "system": {"vendor": "Example", "product": "Server", "serial": None, "uuid": None},
                        "board": {"vendor": "Example", "name": "Board", "serial": None},
                        "bios": {"version": "1.0"}}
            (target / "inventory.json").write_text(json.dumps(snapshot))
            importer = Path(__file__).resolve().parents[1] / "scripts/import_rescue_inventory.py"
            result = subprocess.run(["python3", str(importer)], env={**os.environ,
                                  "RESCUE_INVENTORY_EXPORT": str(export),
                                  "KVM_INVENTORY_PATH": str(store)}, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            server = ServerFixture(extra_env={"KVM_INVENTORY_PATH": str(store)}).start()
            self.addCleanup(server.stop)
            status, _, body = server.request("/api/inventory/target-01")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["recorded_by"], "rescue_nfs")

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
