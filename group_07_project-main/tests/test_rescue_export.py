"""DISK05: the archive handoff boundary from a block-backed rescue to the hub.

A manually transferred tar archive is the entire transport. Validation of the whole
manifest happens before any staging write, staging happens before any importer runs,
and no archive member ever chooses where its bytes land.
"""

import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


export = load("export_rescue_reports", PROJECT / "scripts" / "export_rescue_reports.py")

TARGET = "target-01"
PAYLOADS = {
    "inventory": {"machine_id": TARGET, "source": "linux_dmi",
                  "observed_at": "2026-12-09T12:00:00Z", "status": "observed",
                  "system": {"vendor": "Example", "product": "Server", "serial": None, "uuid": None},
                  "board": {"vendor": "Example", "name": "Board", "serial": None},
                  "bios": {"version": "1.0"}},
    "edac": {"machine_id": TARGET, "source": "linux_edac",
             "observed_at": "2026-12-09T12:00:01Z", "status": "observed",
             "controllers": [{"id": "mc0", "corrected": 3, "uncorrected": 0,
                              "dimms": [{"id": "dimm0", "label": "A2", "corrected": 3, "uncorrected": 0}]}]},
    "clock": {"machine_id": TARGET, "source": "linux_ptp_sysfs",
              "observed_at": "2026-12-09T12:00:02Z", "status": "discovered",
              "clocks": [{"id": "ptp0", "name": "eth0 PHC", "max_adjustment": 500000000, "pins": 2}]},
}


def manifest_for(payloads, target=TARGET):
    files = []
    members = {}
    for kind in sorted(payloads):
        data = json.dumps(payloads[kind]).encode()
        members[f"payloads/{kind}.json"] = data
        files.append({"path": f"payloads/{kind}.json",
                      "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)})
    manifest = json.dumps({"version": 1, "target": target,
                           "created_at": "2026-12-09T12:05:00Z", "files": files}).encode()
    members["manifest.json"] = manifest
    return members


def write_archive(path, members):
    with tarfile.open(path, "w") as archive:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))


class ExportTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="rescue-export-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.staging = self.root / "staging"
        self.staging.mkdir()
        self.store = self.staging / "store"
        self.store.mkdir()
        self.stores = {kind: self.store / f"{kind}.jsonl" for kind in export.KINDS}
        self.archive = self.root / "handoff.tar"

    def build(self, members=None):
        write_archive(self.archive, members if members is not None else manifest_for(PAYLOADS))

    def stage(self, run_id="run-0001"):
        return export.stage(self.archive, self.staging, run_id)

    def test_valid_archive_stages_in_importer_layout_and_imports(self):
        self.build()
        run_dir = self.stage()
        self.assertEqual(run_dir, self.staging / "run-0001")
        for kind in export.KINDS:
            staged = (run_dir / TARGET / f"{kind}.json")
            self.assertEqual(json.loads(staged.read_text())["machine_id"], TARGET)
        counts = export.import_staged(run_dir, self.stores)
        self.assertEqual(counts, {"inventory": 1, "edac": 1, "clock": 1})

    def test_importing_the_same_run_twice_adds_no_history(self):
        self.build()
        run_dir = self.stage()
        first = export.import_staged(run_dir, self.stores)
        second = export.import_staged(run_dir, self.stores)
        self.assertEqual(first, {"inventory": 1, "edac": 1, "clock": 1})
        self.assertEqual(second, {"inventory": 0, "edac": 0, "clock": 0})
        lines = (self.store / "inventory.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), 1)

    def reject(self, members):
        self.build(members)
        with self.assertRaises(export.Rejected):
            self.stage()
        # Nothing staged: validation failure happens before any write.
        self.assertEqual(os.listdir(self.staging), ["store"])

    def test_partial_report_is_rejected(self):
        members = manifest_for({kind: data for kind, data in PAYLOADS.items() if kind != "clock"})
        self.reject(members)

    def test_wrong_digest_is_rejected(self):
        members = manifest_for(PAYLOADS)
        manifest = json.loads(members["manifest.json"])
        manifest["files"][0]["sha256"] = "0" * 64
        members["manifest.json"] = json.dumps(manifest).encode()
        self.reject(members)

    def test_out_of_directory_member_is_rejected(self):
        members = manifest_for(PAYLOADS)
        members["../evil.json"] = b"{}"
        self.reject(members)

    def test_undeclared_payload_member_is_rejected(self):
        members = manifest_for(PAYLOADS)
        members["payloads/extra.json"] = b"{}"
        self.reject(members)

    def test_duplicate_member_name_is_rejected(self):
        members = manifest_for(PAYLOADS)
        write_archive(self.archive, members)
        # Rewrite with a duplicated name; tarfile allows appending duplicates in mode "a".
        data = members["payloads/inventory.json"]
        with tarfile.open(self.archive, "a") as archive:
            info = tarfile.TarInfo("payloads/inventory.json")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        with self.assertRaises(export.Rejected):
            self.stage()
        self.assertEqual(os.listdir(self.staging), ["store"])

    def test_symlink_member_is_rejected(self):
        members = manifest_for(PAYLOADS)
        write_archive(self.archive, members)
        with tarfile.open(self.archive, "a") as archive:
            info = tarfile.TarInfo("payloads/link.json")
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            archive.addfile(info)
        with self.assertRaises(export.Rejected):
            self.stage()
        self.assertEqual(os.listdir(self.staging), ["store"])

    def test_oversized_member_is_rejected(self):
        payloads = dict(PAYLOADS)
        big = json.dumps(payloads["inventory"]).encode() + b" " * (export.MAX_MEMBER_BYTES + 1)
        # Truncation is irrelevant: the point is the declared/actual size exceeds the bound.
        members = {}
        files = []
        for kind in sorted(payloads):
            data = big if kind == "inventory" else json.dumps(payloads[kind]).encode()
            members[f"payloads/{kind}.json"] = data
            files.append({"path": f"payloads/{kind}.json",
                          "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)})
        members["manifest.json"] = json.dumps(
            {"version": 1, "target": TARGET, "created_at": "2026-12-09T12:05:00Z", "files": files}).encode()
        self.reject(members)

    def test_mixed_target_bundle_is_rejected(self):
        # Payloads naming another machine fail the boundary before any staging or import.
        payloads = dict(PAYLOADS)
        payloads["inventory"] = dict(payloads["inventory"], machine_id="other-target")
        members = manifest_for(payloads)
        self.reject(members)

    def test_compressed_archive_is_rejected(self):
        import gzip
        self.build()
        compressed = self.root / "handoff.tar.gz"
        with open(self.archive, "rb") as source, gzip.open(compressed, "wb") as sink:
            sink.write(source.read())
        with self.assertRaises(export.Rejected):
            export.stage(compressed, self.staging, "run-0001")
        self.assertEqual(os.listdir(self.staging), ["store"])

    def test_reports_spanning_boots_are_rejected(self):
        payloads = {kind: dict(data) for kind, data in PAYLOADS.items()}
        # A retained report from an earlier boot rides along: same machine, stale time.
        payloads["edac"]["observed_at"] = "2026-12-09T10:00:01Z"
        self.reject(manifest_for(payloads))

    def test_payload_newer_than_manifest_is_rejected(self):
        payloads = {kind: dict(data) for kind, data in PAYLOADS.items()}
        payloads["clock"]["observed_at"] = "2026-12-09T12:04:59Z"
        payloads["inventory"]["observed_at"] = "2026-12-09T12:04:55Z"
        payloads["edac"]["observed_at"] = "2026-12-09T12:04:56Z"
        members = manifest_for(payloads)
        # created_at (12:05) is fine here; now make one payload exceed it
        payloads["clock"]["observed_at"] = "2026-12-09T12:06:00Z"
        self.reject(manifest_for(payloads))

    def test_run_id_collision_is_rejected(self):
        self.build()
        self.stage()
        with self.assertRaises(export.Rejected):
            self.stage()

    def test_member_names_do_not_choose_destinations(self):
        self.build()
        run_dir = self.stage()
        # Destinations are derived from the validated slug and kind, never the archive.
        self.assertEqual(sorted(os.listdir(run_dir / TARGET)),
                         ["clock.json", "edac.json", "inventory.json"])
        self.assertFalse((run_dir / "manifest.json").exists())


if __name__ == "__main__":
    unittest.main()
