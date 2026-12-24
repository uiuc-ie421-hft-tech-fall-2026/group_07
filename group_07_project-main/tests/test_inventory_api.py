"""Reviewed DMI snapshot import, persistence, and validation."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import resource
import signal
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

    def test_verified_handoff_retains_transport_through_api_and_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            transfer = Path(__file__).resolve().parents[1] / "scripts/rescue_handoff.py"
            machine = "fixture"
            sources = {"inventory": "linux_dmi", "edac": "linux_edac", "clock": "linux_ptp_sysfs"}
            fields = {"inventory": {"system": dict.fromkeys(("vendor", "product", "serial", "uuid")),
                                    "board": dict.fromkeys(("vendor", "name", "serial")), "bios": {"version": None}},
                      "edac": {"controllers": []}, "clock": {"clocks": []}}
            stores = {k: root / f"{k}.jsonl" for k in sources}
            env = {f"KVM_{k.upper()}_PATH": str(path) for k, path in stores.items()}
            manifest = {"machine_id": machine, "format": "rescue-iscsi-v1", "files": []}
            payload = b""
            for kind, source in sources.items():
                row = dict(fields[kind], source=source, machine_id=machine, status="unavailable",
                           observed_at="2026-12-01T00:00:00Z")
                line = (json.dumps(row) + "\n").encode()
                manifest["files"].append(dict(name=kind + ".json", observed_at=row["observed_at"],
                                               size=len(line), sha256=hashlib.sha256(line).hexdigest()))
                payload += line
                stores[kind].write_text(json.dumps(dict(row, recorded_by="rescue_nfs")) + "\n")
            archive = root / "input"
            archive.write_bytes((json.dumps(manifest) + "\n").encode() + payload)
            cmd = ["python3", transfer, "--target", machine]
            run = subprocess.check_output([*cmd, "--staging", root, archive], text=True).strip()
            for count in (1, 0):
                result = subprocess.check_output([*cmd, "--import-run", run], env={**os.environ, **env})
                self.assertEqual(json.loads(result), dict.fromkeys(sources, count))
            for path in stores.values():
                last = json.loads(path.read_text().splitlines()[-1])
                with path.open("a") as stream:
                    for via in ("other", "rescue_nfs"):
                        stream.write(json.dumps(dict(last, transport=via)) + "\n")
            with ServerFixture(extra_env=env) as server:
                def get(route):
                    status, _, body = server.request(route)
                    self.assertEqual(status, 200)
                    return json.loads(body)

                self.assertEqual(get("/api/inventory/fixture")["transport"], "rescue_iscsi")
                self.assertEqual(get("/api/inventory")["machines"][0]["transport"], "rescue_iscsi")
                report = get("/api/diagnostics/report")
                self.assertEqual(report["inventory"][0]["transport"], "rescue_iscsi")
                for kind in ("edac", "clock"):
                    history = get(f"/api/diagnostics/{kind}/history")["observations"]
                    self.assertEqual([r["recorded_by"] for r in history], ["rescue_nfs", "rescue_iscsi"])
                    self.assertEqual(history[-1]["source"], sources[kind])
                    self.assertEqual(get(f"/api/diagnostics/{kind}/latest"), history[-1])
                    self.assertEqual(report[kind + "_observation"], history[-1])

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

    def test_a_failed_write_is_removed_without_touching_another_writers_records(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Path(directory) / "inventory.jsonl"
            store.write_text('{"machine_id": "cut sh')  # a crash left half a line
            server = ServerFixture(extra_env={"KVM_INVENTORY_PATH": str(store)})
            server.preexec_fn = lambda: signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            server.start()
            self.addCleanup(server.stop)

            def post(machine):
                return server.request("/api/inventory/manual", "POST", {
                    "machine_id": machine, "source": "linux_dmi",
                    "observed_at": "2026-11-15T12:00:00Z", "status": "observed",
                    "system": {}, "board": {}, "bios": {}})[0]

            def limit_file_size(size):
                resource.prlimit(server.proc.pid, resource.RLIMIT_FSIZE, (size, resource.RLIM_INFINITY))

            def machines():
                body = server.request("/api/inventory")[2]
                return [machine["machine_id"] for machine in json.loads(body)["machines"]]

            self.assertEqual(post("target-01"), 201)
            before = store.read_bytes()
            limit_file_size(len(before) + 100)  # the volume fills part way through the next record
            self.assertEqual(post("target-02"), 503)
            self.assertEqual(store.read_bytes(), before)
            limit_file_size(resource.RLIM_INFINITY)
            self.assertEqual(post("target-03"), 201)
            self.assertEqual(machines(), ["target-01", "target-03"])

            # A rescue importer holds this lock while it appends. The server does not wait for it, and
            # does not truncate a failed record while the importer may be writing.
            with store.open("rb") as handle:
                fcntl.flock(handle, fcntl.LOCK_EX)
                before = store.read_bytes()
                limit_file_size(len(before) + 100)
                self.assertEqual(post("target-04"), 503)
                self.assertEqual(len(store.read_bytes()), len(before) + 100)
                limit_file_size(resource.RLIM_INFINITY)
                self.assertEqual(post("target-05"), 201)
            self.assertEqual(machines(), ["target-01", "target-03", "target-05"])


if __name__ == "__main__":
    unittest.main()
