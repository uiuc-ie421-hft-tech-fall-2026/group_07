"""T9's data path on one machine: the overlay's config, rescue-work, the three collectors, the marker,
and the hub's three importers reading the same directory.

On the hub the export directory is what the rescue target mounts at /work, so here one scratch
directory plays both parts. The collectors read synthetic sysfs trees shaped like the X9's; the
mount is a fixture line in the shape the kernel shows for `mount.nfs4 ... -o rw,hard,...`.
"""

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
RUNTIME = PROJECT / "images" / "alpine-rescue" / "runtime"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = load("alpine_rescue_builder", PROJECT / "images" / "alpine-rescue" / "rescue.py")
importers = {kind: load(f"import_rescue_{kind}", PROJECT / "scripts" / f"import_rescue_{kind}.py")
             for kind in ("inventory", "edac", "clock")}
exporter = load("export_rescue_reports", PROJECT / "scripts" / "export_rescue_reports.py")
CONFIG = {"boot_server": "100.69.0.120", "boot_port": "8001", "target_ip": "100.69.0.117",
          "boot_cidr": "100.69.0.0/23", "target_id": "x9-lab", "nfs_export": "/srv/kvm-rescue-test"}
# What /proc/mounts shows after rescue-work's mount.nfs4 on a 6.x kernel.
OPTIONS = ("rw,nosuid,nodev,noexec,relatime,vers=4.2,rsize=1048576,wsize=1048576,namlen=255,hard,"
           "proto=tcp,timeo=600,retrans=2,sec=sys,clientaddr=100.69.0.117,local_lock=none,addr=100.69.0.120")


class T9Pipeline(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="rescue-t9-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.export = self.root / "srv-kvm-rescue-test"
        self.export.mkdir(mode=0o750)
        # The overlay's own config file, so the builder and rescue-work agree on its format.
        overlay = self.root / "overlay.tar.gz"
        builder.overlay(overlay, builder.configuration(CONFIG))
        with tarfile.open(overlay) as archive:
            self.config = self.root / "kvm-rescue.conf"
            self.config.write_bytes(archive.extractfile("etc/kvm-rescue.conf").read())
        self.mounts = self.root / "mounts"
        self.mounts.write_text(f"100.69.0.120:/srv/kvm-rescue-test {self.export} nfs4 {OPTIONS} 0 0\n")
        self.dmi = self.root / "dmi"
        self.dmi.mkdir()
        for name, value in {"sys_vendor": "Supermicro", "product_name": "X9DRi-LN4+/X9DR3-LN4+",
                            "product_serial": "0123456789", "board_vendor": "Supermicro",
                            "board_name": "X9DRi-LN4+/X9DR3-LN4+", "board_serial": "NM12AB345678",
                            "product_uuid": "00000000-0000-0000-0000-0cc47a015996",
                            "bios_version": "3.2"}.items():
            (self.dmi / name).write_text(value + "\n")
        self.edac = self.root / "edac"
        dimm = self.edac / "mc0" / "dimm0"
        dimm.mkdir(parents=True)
        (self.edac / "mc0" / "ce_count").write_text("2\n")
        (self.edac / "mc0" / "ue_count").write_text("0\n")
        (dimm / "dimm_label").write_text("CPU_SrcID#0_Ha#0_Chan#0_DIMM#0\n")
        (dimm / "dimm_ce_count").write_text("2\n")
        (dimm / "dimm_ue_count").write_text("0\n")
        self.ptp = self.root / "ptp"
        self.ptp.mkdir()
        tools = self.root / "bin"
        tools.mkdir()
        commands = {}
        for name, body in {"mount": "exit 99", "sync": "exit 0",
                           "ip": 'printf "%s\\n" "2: eth0    inet 100.69.0.117/23 brd 100.69.1.255 scope global eth0"',
                           "inventory": f'exec sh "{RUNTIME / "rescue-inventory"}"',
                           "edac": f'exec sh "{RUNTIME / "rescue-edac"}"',
                           "clock": f'exec sh "{RUNTIME / "rescue-clock"}"'}.items():
            path = tools / name
            path.write_text("#!/bin/sh\n" + body + "\n")
            path.chmod(0o755)
            commands[name] = str(path)
        self.env = dict(os.environ,
                        RESCUE_WORK_TEST_MODE="1", RESCUE_WORK_TEST_CONFIG=str(self.config),
                        RESCUE_WORK_TEST_MOUNTS=str(self.mounts), RESCUE_WORK_TEST_MOUNT=commands["mount"],
                        RESCUE_WORK_TEST_SYNC=commands["sync"], RESCUE_WORK_TEST_ADDRESSES=commands["ip"],
                        RESCUE_WORK_TEST_INVENTORY=commands["inventory"], RESCUE_WORK_TEST_EDAC=commands["edac"],
                        RESCUE_WORK_TEST_CLOCK=commands["clock"], RESCUE_WORK_TEST_WORK_DIR=str(self.export),
                        RESCUE_INVENTORY_TEST_MODE="1", RESCUE_INVENTORY_TEST_CONFIG=str(self.config),
                        RESCUE_INVENTORY_TEST_ROOT=str(self.dmi),
                        RESCUE_EDAC_TEST_MODE="1", RESCUE_EDAC_TEST_CONFIG=str(self.config),
                        RESCUE_EDAC_TEST_ROOT=str(self.edac),
                        RESCUE_CLOCK_TEST_MODE="1", RESCUE_CLOCK_TEST_CONFIG=str(self.config),
                        RESCUE_CLOCK_TEST_ROOT=str(self.ptp))

    def rescue_work(self, *arguments):
        result = subprocess.run(["sh", str(RUNTIME / "rescue-work"), *arguments], env=self.env,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def import_all(self):
        counts = {}
        for kind, module in importers.items():
            store = self.root / f"{kind}.jsonl"
            with contextlib.redirect_stderr(io.StringIO()):
                counts[kind] = module.import_snapshots(str(self.export), str(store))
        return counts

    def records(self, kind):
        return [json.loads(line) for line in (self.root / f"{kind}.jsonl").read_text().splitlines()]

    def test_collected_snapshots_reach_the_hub_stores(self):
        self.assertIn("Already mounted: 100.69.0.120:/srv/kvm-rescue-test", self.rescue_work("mount").stdout)
        self.rescue_work("status")
        self.rescue_work("probe-write", "t9-first-boot")
        for kind in ("inventory", "edac", "clock"):
            self.rescue_work(kind)
        target = self.export / "x9-lab"
        self.assertEqual(sorted(p.name for p in target.iterdir()),
                         [".rescue-probe-t9-first-boot", "clock.json", "edac.json", "inventory.json"])
        self.assertEqual(self.import_all(), {"inventory": 1, "edac": 1, "clock": 1})
        inventory = self.records("inventory")[0]
        self.assertEqual((inventory["machine_id"], inventory["recorded_by"]), ("x9-lab", "rescue_nfs"))
        self.assertEqual(inventory["board"], {"vendor": "Supermicro", "name": "X9DRi-LN4+/X9DR3-LN4+",
                                              "serial": "NM12AB345678"})
        self.assertEqual(inventory["bios"], {"version": "3.2"})
        edac = self.records("edac")[0]
        self.assertEqual(edac["status"], "observed")
        self.assertEqual(edac["controllers"][0]["dimms"][0]["corrected"], 2)
        self.assertEqual(edac["controllers"][0]["dimms"][0]["label"], "CPU_SrcID#0_Ha#0_Chan#0_DIMM#0")
        self.assertEqual(self.records("clock")[0]["status"], "unavailable")
        # The timers run every minute: nothing new, nothing imported twice.
        self.assertEqual(self.import_all(), {"inventory": 0, "edac": 0, "clock": 0})
        # "Reboot": a fresh process with the same mount finds the marker.
        self.assertIn("Probe verified: t9-first-boot", self.rescue_work("probe-check", "t9-first-boot").stdout)

    def _collect(self):
        self.rescue_work("mount")
        for kind in ("inventory", "edac", "clock"):
            self.rescue_work(kind)

    def import_all_with(self, provenance):
        counts = {}
        for kind, module in importers.items():
            store = self.root / f"{kind}-block.jsonl"
            with contextlib.redirect_stderr(io.StringIO()):
                counts[kind] = module.import_snapshots(str(self.export), str(store), provenance=provenance)
        return counts

    def test_provenance_distinguishes_transports_and_never_relabels(self):
        self._collect()
        # The same observations arriving over the handoff archive are labeled rescue_block,
        # over the NFS export rescue_nfs — never one silently wearing the other's label.
        self.assertEqual(self.import_all_with("rescue_block"), {"inventory": 1, "edac": 1, "clock": 1})
        self.assertEqual(self.import_all(), {"inventory": 1, "edac": 1, "clock": 1})
        for kind in ("inventory", "edac", "clock"):
            block = json.loads((self.root / f"{kind}-block.jsonl").read_text().splitlines()[0])
            nfs = json.loads((self.root / f"{kind}.jsonl").read_text().splitlines()[0])
            self.assertEqual(block["recorded_by"], "rescue_block")
            self.assertEqual(nfs["recorded_by"], "rescue_nfs")
            self.assertEqual(block["observed_at"], nfs["observed_at"])
        # Re-importing the same tree over the other transport adds nothing and rewrites nothing:
        # ordering is stable and the original provenance stands.
        before = (self.root / "inventory.jsonl").read_text()
        self.assertEqual(self.import_all(), {"inventory": 0, "edac": 0, "clock": 0})
        self.assertEqual((self.root / "inventory.jsonl").read_text(), before)

    def test_an_unknown_provenance_is_rejected_before_any_write(self):
        self._collect()
        for kind, module in importers.items():
            store = self.root / f"{kind}-unknown.jsonl"
            with self.assertRaises(ValueError):
                module.import_snapshots(str(self.export), str(store), provenance="usb_stick")
            self.assertFalse(store.exists())

    def test_the_disk05_export_path_marks_the_block_transport(self):
        self._collect()
        run_dir = self.root / "staging" / "run-1"
        run_dir.mkdir(parents=True)
        import shutil
        shutil.copytree(self.export / "x9-lab", run_dir / "x9-lab")
        stores = {kind: str(self.root / f"{kind}-xport.jsonl") for kind in ("inventory", "edac", "clock")}
        with contextlib.redirect_stderr(io.StringIO()):
            counts = exporter.import_staged(run_dir, stores)
        self.assertEqual(counts, {"inventory": 1, "edac": 1, "clock": 1})
        for kind in ("inventory", "edac", "clock"):
            record = json.loads((self.root / f"{kind}-xport.jsonl").read_text().splitlines()[0])
            self.assertEqual(record["recorded_by"], "rescue_block")


if __name__ == "__main__":
    unittest.main()
