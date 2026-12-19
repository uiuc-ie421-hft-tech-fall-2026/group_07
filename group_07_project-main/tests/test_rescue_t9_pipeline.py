"""T9's data path on one machine: the overlay's config, rescue-work, the three collectors, the marker,
and the hub's three importers reading the same directory.

On the hub the export directory is what the rescue target mounts at /work, so here one scratch
directory plays both parts. The collectors read synthetic sysfs trees shaped like the X9's; the
mount is a fixture line in the shape the kernel shows for `mount.nfs4 ... -o rw,hard,...`.
"""

import contextlib
import hashlib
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
archive_importer = load("import_rescue_report_archive", PROJECT / "scripts" / "import_rescue_report_archive.py")
EXPORTER = PROJECT / "scripts" / "export_rescue_report.sh"
SNAPSHOT_KINDS = ("inventory", "edac", "clock")
SYMLINK = object()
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
        self.handoff = self.root / "handoff"
        self.handoff.mkdir()
        self.staging = self.root / "staging"
        self.staging.mkdir()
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

    def collect_snapshots(self):
        self.assertIn("Already mounted: 100.69.0.120:/srv/kvm-rescue-test", self.rescue_work("mount").stdout)
        self.rescue_work("status")
        self.rescue_work("probe-write", "t9-first-boot")
        for kind in SNAPSHOT_KINDS:
            self.rescue_work(kind)
        return self.export / "x9-lab"

    def payload_set(self):
        target = self.export / "x9-lab"
        payloads = {kind: (target / f"{kind}.json").read_bytes() for kind in SNAPSHOT_KINDS}
        observed_at = max(json.loads(payloads[kind])["observed_at"] for kind in SNAPSHOT_KINDS)
        return payloads, observed_at

    def export_archive(self, name="report.tar"):
        archive = self.handoff / name
        result = subprocess.run(["sh", str(EXPORTER), str(self.export), "x9-lab", str(archive)],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(archive.is_file())
        return archive

    def manifest_bytes(self, payloads, observed_at, paths=None, kinds=SNAPSHOT_KINDS,
                       digests=None, sizes=None):
        paths = paths or {}
        digests = digests or {}
        sizes = sizes or {}
        files = []
        for kind in kinds:
            payload = payloads[kind]
            files.append({"kind": kind, "path": paths.get(kind, f"{kind}.json"),
                          "size": sizes.get(kind, len(payload)),
                          "sha256": digests.get(kind, hashlib.sha256(payload).hexdigest())})
        manifest = {"format": "kvm-rescue-report/v1", "target_alias": "x9-lab",
                    "observed_at": observed_at, "files": files}
        return (json.dumps(manifest, separators=(",", ":")) + "\n").encode()

    def archive_entries(self, payloads, observed_at, paths=None, manifest=None):
        paths = paths or {}
        if manifest is None:
            manifest = self.manifest_bytes(payloads, observed_at, paths=paths)
        return [("manifest.json", manifest)] + [
            (paths.get(kind, f"{kind}.json"), payloads[kind]) for kind in SNAPSHOT_KINDS
        ]

    def write_tar(self, path, entries):
        with tarfile.open(path, "w") as archive:
            for name, payload in entries:
                info = tarfile.TarInfo(name)
                info.mtime = 0
                info.mode = 0o600
                if payload is SYMLINK:
                    info.type = tarfile.SYMTYPE
                    info.linkname = "inventory.json"
                    info.size = 0
                    archive.addfile(info)
                else:
                    info.size = len(payload)
                    archive.addfile(info, io.BytesIO(payload))

    def archive_stores(self):
        return {kind: str(self.root / f"archive-{kind}.jsonl") for kind in SNAPSHOT_KINDS}

    def store_texts(self, stores):
        return {kind: (Path(path).read_text() if Path(path).exists() else "")
                for kind, path in stores.items()}

    def assert_no_publication(self, stores):
        self.assertEqual(list(self.staging.iterdir()), [])
        for kind, path in stores.items():
            self.assertFalse(Path(path).exists(), f"{kind} store was written before validation completed")

    def reject_archive(self, name, entries, message):
        archive = self.handoff / f"{name}.tar"
        self.write_tar(archive, entries)
        stores = self.archive_stores()
        with self.assertRaises(archive_importer.ArchiveError) as caught:
            archive_importer.import_archive(str(archive), str(self.staging), stores)
        self.assertIn(message, str(caught.exception))
        self.assert_no_publication(stores)

    def test_collected_snapshots_reach_the_hub_stores(self):
        target = self.collect_snapshots()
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

    def test_manual_report_archive_stages_complete_files_then_imports_idempotently(self):
        self.collect_snapshots()
        before = {str(path.relative_to(self.export)): path.read_bytes()
                  for path in sorted(self.export.rglob("*")) if path.is_file()}
        archive = self.export_archive()
        after = {str(path.relative_to(self.export)): path.read_bytes()
                 for path in sorted(self.export.rglob("*")) if path.is_file()}
        self.assertEqual(after, before, "packaging changed the work-storage tree")

        stores = self.archive_stores()
        first = archive_importer.import_archive(str(archive), str(self.staging), stores)
        self.assertEqual(first["counts"], {"inventory": 1, "edac": 1, "clock": 1})
        self.assertEqual(first["run_dir"].parent, self.staging)
        target_dir = first["export_root"] / "x9-lab"
        self.assertEqual(sorted(path.name for path in target_dir.iterdir()),
                         ["clock.json", "edac.json", "inventory.json"])
        payloads, observed_at = self.payload_set()
        with tarfile.open(archive, "r:") as packed:
            packed_manifest = json.load(packed.extractfile("manifest.json"))
        self.assertEqual(packed_manifest["observed_at"], observed_at)
        for kind in SNAPSHOT_KINDS:
            self.assertEqual((target_dir / f"{kind}.json").read_bytes(), payloads[kind])
        intake = json.loads((first["run_dir"] / "intake.json").read_text())
        self.assertEqual(intake["target_alias"], "x9-lab")
        self.assertEqual({item["path"] for item in intake["files"]},
                         {f"export/x9-lab/{kind}.json" for kind in SNAPSHOT_KINDS})
        histories = self.store_texts(stores)
        self.assertTrue(all(histories.values()))

        second = archive_importer.import_archive(str(archive), str(self.staging), stores)
        self.assertEqual(second["counts"], {"inventory": 0, "edac": 0, "clock": 0})
        self.assertNotEqual(second["run_id"], first["run_id"])
        self.assertEqual(self.store_texts(stores), histories)

        # Archive member names are only lookup keys. Even a valid nested source layout
        # is published under the intake-controlled target directory and canonical names.
        nested_paths = {kind: f"copied/{kind}.json" for kind in SNAPSHOT_KINDS}
        nested_archive = self.handoff / "nested-report.tar"
        self.write_tar(nested_archive, self.archive_entries(payloads, observed_at, paths=nested_paths))
        third = archive_importer.import_archive(str(nested_archive), str(self.staging), stores)
        self.assertEqual(third["counts"], {"inventory": 0, "edac": 0, "clock": 0})
        nested_target = third["export_root"] / "x9-lab"
        self.assertEqual(sorted(path.name for path in nested_target.iterdir()),
                         ["clock.json", "edac.json", "inventory.json"])
        self.assertFalse((third["run_dir"] / "copied").exists())
        self.assertEqual(self.store_texts(stores), histories)

    def test_report_archive_rejects_incomplete_or_hostile_members_before_publication(self):
        self.collect_snapshots()
        payloads, observed_at = self.payload_set()
        base = self.archive_entries(payloads, observed_at)

        missing_clock = [pair for pair in base if pair[0] != "clock.json"]
        self.reject_archive("missing-clock", missing_clock, "do not exactly match")

        partial_manifest = self.manifest_bytes(payloads, observed_at, kinds=("inventory", "edac"))
        partial_entries = [("manifest.json", partial_manifest),
                           ("inventory.json", payloads["inventory"]),
                           ("edac.json", payloads["edac"])]
        self.reject_archive("partial-manifest", partial_entries, "exactly one inventory")

        self.reject_archive("duplicate-member", base + [("inventory.json", payloads["inventory"])],
                            "duplicate member")
        self.reject_archive("out-of-directory", base + [("../evil", b"evil")],
                            "unsafe path component")

        wrong_digest = self.manifest_bytes(payloads, observed_at,
                                           digests={"inventory": "0" * 64})
        self.reject_archive("wrong-digest", self.archive_entries(payloads, observed_at, manifest=wrong_digest),
                            "digest does not match")

        wrong_time = self.manifest_bytes(payloads, "2000-01-01T00:00:00Z")
        self.reject_archive("wrong-time", self.archive_entries(payloads, observed_at, manifest=wrong_time),
                            "newest payload observation")

        mixed = dict(payloads)
        edac = json.loads(mixed["edac"])
        edac["machine_id"] = "other-target"
        mixed["edac"] = (json.dumps(edac, separators=(",", ":")) + "\n").encode()
        self.reject_archive("mixed-target", self.archive_entries(mixed, observed_at), "identity")

        symlink_entries = [(name, SYMLINK if name == "inventory.json" else payload)
                           for name, payload in base]
        self.reject_archive("symlink-member", symlink_entries, "not a regular file")

        oversized = dict(payloads)
        oversized["inventory"] = b"x" * 8193
        self.reject_archive("oversized-member", self.archive_entries(oversized, observed_at),
                            "exceeds 8192")

    def test_report_exporter_refuses_partial_reports_and_output_inside_work_storage(self):
        target = self.collect_snapshots()
        inside = self.export / "inside-work.tar"
        result = subprocess.run(["sh", str(EXPORTER), str(self.export), "x9-lab", str(inside)],
                                capture_output=True, text=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("outside the work storage tree", result.stderr)
        self.assertFalse(inside.exists())

        clock_path = target / "clock.json"
        original_clock = clock_path.read_bytes()
        clock_payload = json.loads(original_clock)
        clock_payload["observed_at"] = "not-a-utc-time"
        clock_path.write_text(json.dumps(clock_payload, separators=(",", ":")) + "\n")
        bad_time = self.handoff / "bad-time-export.tar"
        result = subprocess.run(["sh", str(EXPORTER), str(self.export), "x9-lab", str(bad_time)],
                                capture_output=True, text=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("lacks a bounded UTC observed_at", result.stderr)
        self.assertFalse(bad_time.exists())
        clock_path.write_bytes(original_clock)

        clock_path.unlink()
        outside = self.handoff / "partial-export.tar"
        result = subprocess.run(["sh", str(EXPORTER), str(self.export), "x9-lab", str(outside)],
                                capture_output=True, text=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing or unsafe completed clock.json", result.stderr)
        self.assertFalse(outside.exists())


if __name__ == "__main__":
    unittest.main()
