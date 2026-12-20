"""T9's data path on one machine: the overlay's config, rescue-work, the three collectors, the marker,
and the hub's three importers reading the same directory.

On the hub the export directory is what the rescue target mounts at /work, so here one scratch
directory plays both parts. The collectors read synthetic sysfs trees shaped like the X9's; the
mount is a fixture line in the shape the kernel shows for `mount.nfs4 ... -o rw,hard,...`.
"""

import contextlib
import datetime as dt
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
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


sys.path.insert(0, str(PROJECT / "scripts"))
import rescue_handoff as handoff
sys.path.pop(0)

builder = load("alpine_rescue_builder", PROJECT / "images" / "alpine-rescue" / "rescue.py")
importers = {kind: load(f"import_rescue_{kind}", PROJECT / "scripts" / f"import_rescue_{kind}.py")
             for kind in ("inventory", "edac", "clock")}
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

    def collect_iscsi(self, observations=None):
        sysfs = self.root / "sys"
        session = sysfs / "class/iscsi_session/session3"
        block = session / "device/target0:0:0/0:0:0:1/block/sda"
        block.mkdir(parents=True)
        (block / "dev").write_text("8:0")
        iqn = "iqn.2026-12.lan.example:fixture"
        (session / "targetname").write_text(iqn)
        connection = sysfs / "class/iscsi_connection/connection3:0"
        connection.mkdir(parents=True)
        (connection / "address").write_text(CONFIG["boot_server"])
        (connection / "port").write_text("3260")
        self.config.write_text(self.config.read_text() + f"ISCSI_IQN={iqn}\n")
        self.mounts.write_text(f"12 1 8:0 / {self.export} rw,nodev,nosuid,noexec - ext4 /dev/sda rw\n")
        self.env.update(RESCUE_WORK_TEST_MOUNTINFO=str(self.mounts), RESCUE_WORK_TEST_SYS=str(sysfs),
                        RESCUE_WORK_TEST_LOGIN="/bin/false")
        for kind in importers:
            self.rescue_work(kind)
        source = self.export / CONFIG["target_id"]
        for kind, stamp in (observations or {}).items():
            path = source / f"{kind}.json"
            original = path.read_bytes()
            observed = json.loads(original)["observed_at"].encode()
            path.write_bytes(original.replace(observed, stamp.encode(), 1))
        self.staging = self.root / "private"
        self.staging.mkdir(mode=0o700)
        self.archive = self.root / "reports.jsonl"
        self.archive.write_text(self.rescue_work("export").stdout)
        return source

    def stage(self):
        return handoff.stage(self.archive, CONFIG["target_id"], self.staging)

    def archive_with_report(self, manifest, lines, index, change):
        altered = lines.copy()
        report = {**json.loads(lines[index]), **change}
        altered[index] = (json.dumps(report) + "\n").encode()
        info = json.loads(manifest)
        info["files"][index].update(size=len(altered[index]), observed_at=report["observed_at"],
                                    sha256=hashlib.sha256(altered[index]).hexdigest())
        self.archive.write_bytes((json.dumps(info) + "\n").encode() + b"".join(altered))

    def test_handoff_is_private_complete_and_repeatable(self):
        source = self.collect_iscsi()
        (source / ".clock.partial").write_text("unpublished")
        self.assertEqual(self.rescue_work("export").stdout, self.archive.read_text())
        runs = [self.stage(), self.stage()]
        self.assertNotEqual(*runs)
        for run in runs:
            self.assertEqual(run.parent, self.staging)
            self.assertEqual(run.stat().st_mode & 0o777, 0o700)
            self.assertEqual(sorted(p.name for p in run.iterdir()), ["manifest.json", CONFIG["target_id"]])
            reports = run / CONFIG["target_id"]
            self.assertEqual(sorted(p.name for p in reports.iterdir()), ["clock.json", "edac.json", "inventory.json"])
            for kind in importers:
                self.assertEqual((reports / f"{kind}.json").read_bytes(), (source / f"{kind}.json").read_bytes())
        self.assertEqual(list(self.root.glob("*.jsonl")), [self.archive])

    def test_export_accepts_zero_utc_components(self):
        observations = {
            "inventory": "2024-02-29T00:00:00Z",
            "edac": "2024-02-29T00:08:09Z",
            "clock": "2024-02-29T00:09:00Z",
        }
        self.collect_iscsi(observations)
        manifest = json.loads(self.archive.read_text().splitlines()[0])
        self.assertEqual({Path(entry["name"]).stem: entry["observed_at"] for entry in manifest["files"]},
                         observations)

    def test_export_refuses_unsafe_or_unverified_input(self):
        source = self.collect_iscsi()
        saved_reports = {kind: (source / f"{kind}.json").read_bytes() for kind in importers}
        clock = source / "clock.json"
        saved = saved_reports["clock"]
        clock.unlink()
        def refused():
            result = subprocess.run(["sh", RUNTIME / "rescue-work", "export"], env=self.env,
                                    capture_output=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, b"")
        refused()
        clock.symlink_to(source / "edac.json")
        refused()
        clock.unlink()
        for payload in (saved[:-1], b"x" * 8193, saved.replace(b"x9-lab", b"other")):
            clock.write_bytes(payload)
            refused()
        base_text = json.loads(saved)["observed_at"]
        base = dt.datetime.strptime(base_text, "%Y-%m-%dT%H:%M:%SZ")
        distant = (base - dt.timedelta(minutes=16)).strftime("%Y-%m-%dT%H:%M:%SZ")
        clock.write_bytes(saved.replace(base_text.encode(), distant.encode(), 1))
        refused()
        # An impossible calendar day is not a UTC observation, even when all three
        # reports carry the same value and therefore pass the coherence-spread check.
        def write_observations(stamp):
            for kind, original in saved_reports.items():
                path = source / f"{kind}.json"
                observed = json.loads(original)["observed_at"].encode()
                path.write_bytes(original.replace(observed, stamp, 1))
        for impossible in (b"2026-02-29T00:00:00Z", b"2026-02-31T00:00:00Z", b"2026-04-31T00:00:00Z"):
            write_observations(impossible)
            refused()
        write_observations(b"2024-02-29T23:59:59Z")
        self.assertEqual(self.rescue_work("export").returncode, 0)
        for kind, original in saved_reports.items():
            (source / f"{kind}.json").write_bytes(original)
        self.assertEqual(self.rescue_work("export").returncode, 0)
        self.mounts.write_text("")
        refused()

    def test_handoff_rejects_invalid_set_before_publication(self):
        self.collect_iscsi()
        data = self.archive.read_bytes()
        manifest, *lines = data.splitlines(keepends=True)
        def rejected():
            with self.assertRaises((ValueError, OSError)):
                self.stage()
            self.assertEqual(list(self.staging.iterdir()), [])
        for invalid in (data[:-1], data + lines[0], data + b"x" * handoff.MAX_ARCHIVE,
                        data.replace(b"clock.json", b"../outside"), data.replace(b"clock.json", b"edac.json"),
                        data.replace(b'"format":', b'"format":"invalid","format":'),
                        data.replace(b'"sha256":"', b'"sha256":"0'), data.replace(b"x9-lab", b"other")):
            self.archive.write_bytes(invalid)
            rejected()
        for idx, change in ((2, {"machine_id": "other"}), (2, {"clocks": "partial"}),
                            (1, {"controllers": [None]}), (0, {"board": None}),
                            (1, {"observed_at": "2999-01-01T00:00:00Z"}), (0, {"padding": "a" * 8192})):
            self.archive_with_report(manifest, lines, idx, change)
            rejected()
        other = self.archive.rename(self.root / "elsewhere")
        self.archive.symlink_to(other)
        rejected()

    def test_handoff_requires_one_close_observation_set(self):
        self.collect_iscsi()
        manifest, *lines = self.archive.read_bytes().splitlines(keepends=True)
        base_text = json.loads(lines[0])["observed_at"]
        base = dt.datetime.strptime(base_text, "%Y-%m-%dT%H:%M:%SZ")
        distant = (base - dt.timedelta(minutes=16)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.archive_with_report(manifest, lines, 2, {"observed_at": distant})
        with self.assertRaisesRegex(ValueError, "not one close rescue set"):
            self.stage()
        self.assertEqual(list(self.staging.iterdir()), [])

        close = (base - dt.timedelta(minutes=14)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.archive_with_report(manifest, lines, 2, {"observed_at": close})
        run = self.stage()
        self.assertEqual(run.parent, self.staging)

    def import_run(self, run):
        stores = {kind: self.root / f"{kind}.jsonl" for kind in importers}
        with contextlib.redirect_stderr(io.StringIO()):
            return handoff.import_run(run, CONFIG["target_id"], stores)

    def test_two_transports_retries_and_late_delivery(self):
        source = self.collect_iscsi()
        run = self.stage()
        ones = dict.fromkeys(importers, 1)
        zeros = dict.fromkeys(importers, 0)
        # Stand in for a separate NFS export holding the same three observations.
        self.assertEqual(self.import_all(), ones)
        for kind in importers:
            store = self.root / f"{kind}.jsonl"
            legacy = self.records(kind)[0]
            self.assertEqual(legacy.pop("transport"), "rescue_nfs")
            store.write_text(json.dumps(legacy) + "\n")
        self.assertEqual(self.import_run(run), ones)
        self.assertEqual(self.import_run(self.stage()), zeros)
        self.assertEqual(self.import_all(), zeros)
        for kind in importers:
            old, new = self.records(kind)
            self.assertNotIn("transport", old)
            self.assertEqual(old["recorded_by"], "rescue_nfs")
            self.assertEqual(new["transport"], "rescue_iscsi")
            self.assertEqual(new["recorded_by"], new["transport"])
            self.assertEqual(old["source"], new["source"])
            self.assertEqual(old["observed_at"], new["observed_at"])
            path = source / f"{kind}.json"
            raw = json.loads(path.read_bytes())
            raw["observed_at"] = "2000-01-01T00:00:00Z"
            path.write_text(json.dumps(raw))
        # EDAC and clock observations arriving out of order are still history (INV05);
        # inventory deliberately keeps only newer-than-stored snapshots.
        self.assertEqual(self.import_all(), {"inventory": 0, "edac": 1, "clock": 1})
        self.assertEqual([len(self.records(k)) for k in importers], [2, 3, 3])

    def test_retry_finishes_only_missing_histories_and_rejects_unknown_labels(self):
        source = self.collect_iscsi()
        run = self.stage()
        self.assertEqual(self.import_run(run), dict.fromkeys(importers, 1))
        (self.root / "clock.jsonl").unlink()
        self.assertEqual(self.import_run(run), {"inventory": 0, "edac": 0, "clock": 1})
        self.assertEqual(self.import_all(), dict.fromkeys(importers, 1))
        for kind, module in importers.items():
            self.assertEqual([r["transport"] for r in self.records(kind)], ["rescue_iscsi", "rescue_nfs"])
            path = source / f"{kind}.json"
            raw = json.loads(path.read_bytes())
            store = self.root / f"{kind}.jsonl"
            with self.assertRaises(ValueError):
                handoff.rescue_history.append(store, [raw], "unexpected")
            path.write_text(json.dumps(dict(raw, transport="unexpected")))
            with self.assertRaises(ValueError):
                module.import_snapshots(run, store)
        self.assertEqual(self.import_all(), dict.fromkeys(importers, 0))

    def test_different_payload_at_same_time_does_not_replace_reviewed_data(self):
        source = self.collect_iscsi()
        run = self.stage()
        self.import_run(run)
        for kind, change in (("inventory", {"bios": {"version": "other"}}),
                             ("edac", {"controllers": []}),
                             ("clock", {"status": "discovered", "clocks": [{"id": "ptp1"}]})):
            path = source / f"{kind}.json"
            path.write_text(json.dumps({**json.loads(path.read_bytes()), **change}))
        self.assertEqual(self.import_all(), dict.fromkeys(importers, 0))
        self.assertEqual([len(self.records(k)) for k in importers], [1, 1, 1])

    def test_revalidate_before_writing_any_store(self):
        self.collect_iscsi()
        run = self.stage()
        clock = run / CONFIG["target_id"] / "clock.json"
        original = clock.read_bytes()
        clock.write_bytes(original.replace(b"unavailable", b"other"))
        with self.assertRaises(ValueError):
            self.import_run(run)
        clock.unlink()
        clock.symlink_to(self.export / CONFIG["target_id"] / "clock.json")
        with self.assertRaises(OSError):
            self.import_run(run)
        self.assertEqual(list(self.root.glob("*.jsonl")), [self.archive])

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


if __name__ == "__main__":
    unittest.main()
