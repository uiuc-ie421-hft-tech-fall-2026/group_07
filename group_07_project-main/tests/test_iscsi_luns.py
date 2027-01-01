"""iSCSI LUN helper tests with a private config, a temporary LUN root and a fake tgtadm."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest


PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / "scripts/iscsi_luns.py"
FAKE_TGTADM = PROJECT / "tests/fake_tgtadm.py"
IQN = "iqn.2026-12.lan.kvm-test"
EXPECTED_UUID = "5f2c9f4d-9814-4f3b-9b5a-9f9a24c7a001"
REPLACEMENT_UUID = "7d21df65-84f4-4c62-9f5e-2f17f2c72002"
ROOT_UUID = "11111111-2222-4333-8444-555555555555"
ROOT_SOURCE = "/dev/mmcblk0p2"
EXTERNAL_SOURCE = "/dev/test-external1"
REPLACEMENT_SOURCE = "/dev/test-external2"


def write_fake_tgtadm(directory):
    """A tgtadm on disk that runs tests/fake_tgtadm.py, so no executable bit is needed in tests/."""
    path = Path(directory) / "tgtadm"
    path.write_text(f"#!/bin/sh\nexec '{sys.executable}' '{FAKE_TGTADM}' \"$@\"\n")
    path.chmod(0o755)
    return path


class IscsiLunsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="iscsi-luns-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.luns = self.root / "iscsi"
        self.state = self.root / "tgt.json"
        self.log = self.root / "tgtadm.log"
        self.config = self.root / "netboot.conf"
        self.mounts = self.root / "mounts"
        self.uuid_dir = self.root / "by-uuid"
        self.uuid_dir.mkdir()
        self.values = {"ENABLE": "1", "ADDR": "192.168.66.1/24", "ISCSI_ENABLE": "1",
                       "ISCSI_ROOT": str(self.luns), "ISCSI_IQN_BASE": IQN,
                       "ISCSI_MAX_LUN_BYTES": str(1024 * 1024 * 1024),
                       "ISCSI_ALLOWED_INITIATORS": '"192.168.66.20 192.168.66.21"'}
        self.tgtadm = write_fake_tgtadm(self.root)

    def run_helper(self, *args):
        self.config.write_text("".join(f"{key}={value}\n" for key, value in self.values.items()))
        self.config.chmod(0o600)
        env = {**os.environ, "ISCSI_LUNS_TEST_MODE": "1", "ISCSI_LUNS_TEST_CONFIG": str(self.config),
               "ISCSI_LUNS_TEST_TGTADM": str(self.tgtadm), "ISCSI_LUNS_TEST_MOUNTS": str(self.mounts),
               "ISCSI_LUNS_TEST_UUID_DIR": str(self.uuid_dir), "FAKE_TGTADM_STATE": str(self.state),
               "FAKE_TGTADM_LOG": str(self.log)}
        result = subprocess.run([sys.executable, str(SCRIPT), *args], env=env, text=True,
                                capture_output=True, timeout=20)
        return result.returncode, json.loads(result.stdout)

    def tgt(self):
        return json.loads(self.state.read_text())

    def set_tgt(self, **changes):
        state = self.tgt() if self.state.exists() else {}
        state.update(changes)
        self.state.write_text(json.dumps(state))

    def tgt_calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def write_mount_table(self, rows=()):
        """Inject a mount table: (source, mountpoint, fstype, filesystem UUID) rows."""
        for child in self.uuid_dir.iterdir():
            child.unlink()
        rows = [(ROOT_SOURCE, "/", "ext4", ROOT_UUID), *rows]
        lines = []
        for source, mountpoint, fstype, uuid in rows:
            if uuid:
                (self.uuid_dir / uuid).symlink_to(source)
            lines.append(f"{source} {mountpoint} {fstype} rw,relatime 0 0\n")
        self.mounts.write_text("".join(lines))

    def configure_expected_mount(self, uuid=EXPECTED_UUID, mounted=True,
                                 source=EXTERNAL_SOURCE, fstype="ext4"):
        """Use an ordinary fixture directory as the injected external mountpoint."""
        external = self.root / "external"
        external.mkdir(exist_ok=True)
        self.luns = external / "iscsi"
        self.values["ISCSI_ROOT"] = str(self.luns)
        self.values["ISCSI_EXPECTED_MOUNT"] = f"UUID={uuid} {external} {fstype}"
        rows = [(source, str(external), fstype, uuid)] if mounted else []
        self.write_mount_table(rows)
        return external

    def test_create_exports_a_sparse_file_to_the_allowed_addresses_on_the_boot_address(self):
        code, lun = self.run_helper("create", "rescue-disk", "64")
        self.assertEqual(code, 0, lun)
        path = self.luns / "rescue-disk.img"
        self.assertEqual(path.stat().st_size, 64 * 1024 * 1024)
        self.assertLess(path.stat().st_blocks * 512, 1024 * 1024)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(lun["iqn"], f"{IQN}:rescue-disk")
        self.assertEqual(lun["target"], f"iscsi:192.168.66.1:::1:{IQN}:rescue-disk")
        self.assertTrue(lun["exported"])
        self.assertTrue(lun["portalBound"])
        self.assertEqual(lun["initiators"], ["192.168.66.20", "192.168.66.21"])
        tgt = self.tgt()
        self.assertEqual(tgt["portals"], ["192.168.66.1:3260"])
        self.assertEqual(tgt["targets"]["1"], {"iqn": f"{IQN}:rescue-disk", "luns": {"1": str(path)},
                                               "acl": ["192.168.66.20", "192.168.66.21"], "sessions": 0})
        self.assertFalse(list(self.luns.glob(".*.part")))

        code, listing = self.run_helper("list")
        self.assertEqual(code, 0)
        self.assertTrue(listing["daemonRunning"])
        self.assertEqual(listing["problem"], "")
        self.assertEqual([item["name"] for item in listing["luns"]], ["rescue-disk"])
        self.assertEqual(listing["luns"][0]["sessions"], 0)

        code, second = self.run_helper("create", "second", "16")
        self.assertEqual(code, 0, second)
        self.assertEqual(self.tgt()["targets"]["2"]["iqn"], f"{IQN}:second")

    def test_create_refuses_bad_names_sizes_duplicates_and_missing_settings(self):
        for name in ("Upper", "-lead", "trail-", "a/b", "x" * 33, ""):
            with self.subTest(name=name):
                self.assertEqual(self.run_helper("create", "--", name, "64")[0], 2)
        self.assertEqual(self.run_helper("create", "disk", "lots")[0], 2)
        self.assertEqual(self.run_helper("create", "small", "8")[0], 2)
        self.assertEqual(self.run_helper("create", "big", "2048")[0], 2)
        self.assertEqual(self.run_helper("create", "disk", "64")[0], 0)
        code, reply = self.run_helper("create", "disk", "64")
        self.assertEqual(code, 3)
        self.assertIn("already exists", reply["error"])
        self.assertFalse(self.luns.joinpath("small.img").exists())

        self.values["ISCSI_ALLOWED_INITIATORS"] = ""
        code, reply = self.run_helper("create", "other", "64")
        self.assertEqual(code, 5)
        self.assertIn("ISCSI_ALLOWED_INITIATORS", reply["error"])
        self.values["ISCSI_ALLOWED_INITIATORS"] = "ALL"
        self.assertEqual(self.run_helper("create", "other", "64")[0], 5)
        self.values["ISCSI_ALLOWED_INITIATORS"] = "192.168.66.20"
        self.values["ISCSI_ENABLE"] = "0"
        code, reply = self.run_helper("create", "other", "64")
        self.assertEqual(code, 5)
        self.assertIn("ISCSI_ENABLE", reply["error"])
        self.assertFalse(self.luns.joinpath("other.img").exists())

    def test_create_needs_room_for_every_lun_to_fill(self):
        self.values["ISCSI_MAX_LUN_BYTES"] = str(1 << 60)
        code, reply = self.run_helper("create", "huge", str((1 << 60) // (1024 * 1024)))
        self.assertEqual(code, 6)
        self.assertIn("not enough free space", reply["error"])
        self.assertFalse(self.luns.joinpath("huge.img").exists())

    def test_expected_mount_allows_create_and_restore_only_while_identity_matches(self):
        external = self.configure_expected_mount()
        # netboot.conf is also a systemd EnvironmentFile, so document and accept the quoted form.
        self.values["ISCSI_EXPECTED_MOUNT"] = f'"{self.values["ISCSI_EXPECTED_MOUNT"]}"'
        code, lun = self.run_helper("create", "rescue-disk", "64")
        self.assertEqual(code, 0, lun)
        self.assertTrue((self.luns / "rescue-disk.img").exists())

        # tgtd restarted. First the same mountpoint is occupied by a different filesystem.
        self.state.write_text(json.dumps({}))
        self.write_mount_table([(REPLACEMENT_SOURCE, str(external), "ext4", REPLACEMENT_UUID)])
        before = len(self.tgt_calls())
        code, reply = self.run_helper("create", "replacement", "16")
        self.assertEqual(code, 5)
        self.assertIn("not expected", reply["error"])
        code, reply = self.run_helper("restore")
        self.assertEqual(code, 5)
        self.assertIn("not expected", reply["error"])
        self.assertEqual(len(self.tgt_calls()), before)
        self.assertFalse((self.luns / "replacement.img").exists())
        self.assertEqual(self.tgt().get("targets", {}), {})

        # Then the mount is missing entirely; the path is only a directory on the root filesystem.
        self.write_mount_table([])
        before = len(self.tgt_calls())
        code, reply = self.run_helper("create", "missing", "16")
        self.assertEqual(code, 5)
        self.assertIn("not mounted", reply["error"])
        code, reply = self.run_helper("restore")
        self.assertEqual(code, 5)
        self.assertIn("not mounted", reply["error"])
        self.assertEqual(len(self.tgt_calls()), before)
        self.assertFalse((self.luns / "missing.img").exists())
        self.assertEqual(self.tgt().get("targets", {}), {})

        # Bringing the originally expected filesystem back permits a clean startup export.
        self.write_mount_table([(EXTERNAL_SOURCE, str(external), "ext4", EXPECTED_UUID)])
        code, reply = self.run_helper("restore")
        self.assertEqual(code, 0, reply)
        self.assertEqual(reply["exported"], ["rescue-disk"])
        self.assertEqual(self.tgt()["targets"]["1"]["luns"]["1"], str(self.luns / "rescue-disk.img"))

    def test_missing_expected_mount_leaves_a_plain_root_filesystem_directory_untouched(self):
        external = self.configure_expected_mount(mounted=False)
        before = len(self.tgt_calls())
        code, reply = self.run_helper("create", "disk", "16")
        self.assertEqual(code, 5)
        self.assertIn("not mounted", reply["error"])
        self.assertFalse(self.luns.exists())
        self.assertEqual(len(self.tgt_calls()), before)

        # Even a stray NAME.img in the unmounted directory is not inventory and is not exported.
        self.luns.mkdir()
        stray = self.luns / "stray.img"
        stray.write_bytes(b"not a verified backing file")
        before = len(self.tgt_calls())
        code, reply = self.run_helper("restore")
        self.assertEqual(code, 5)
        self.assertIn("not mounted", reply["error"])
        self.assertEqual(len(self.tgt_calls()), before)
        self.assertEqual(stray.read_bytes(), b"not a verified backing file")
        self.assertFalse((self.luns / ".iscsi-luns.lock").exists())
        self.assertFalse(self.state.exists() and self.tgt().get("targets", {}))

        before = len(self.tgt_calls())
        code, listing = self.run_helper("list")
        self.assertEqual(code, 0)
        self.assertIn("not mounted", listing["problem"])
        self.assertEqual(listing["luns"], [])
        self.assertEqual(len(self.tgt_calls()), before)
        self.assertTrue(external.exists())

    def test_expected_mount_refuses_symlink_components_in_the_root_path(self):
        external = self.configure_expected_mount()
        real = external / "real"
        real.mkdir()
        linked = external / "linked"
        linked.symlink_to(real, target_is_directory=True)
        self.luns = linked / "iscsi"
        self.values["ISCSI_ROOT"] = str(self.luns)
        before = len(self.tgt_calls())
        code, reply = self.run_helper("create", "disk", "16")
        self.assertEqual(code, 5)
        self.assertIn("symbolic link", reply["error"])
        self.assertFalse((real / "iscsi").exists())
        self.assertEqual(len(self.tgt_calls()), before)

    def test_expected_mount_refuses_a_covering_mount(self):
        external = self.configure_expected_mount()
        covering = "/dev/test-covering"
        self.write_mount_table([
            (EXTERNAL_SOURCE, str(external), "ext4", EXPECTED_UUID),
            (covering, str(self.luns), "ext4", REPLACEMENT_UUID),
        ])
        before = len(self.tgt_calls())
        code, reply = self.run_helper("create", "disk", "16")
        self.assertEqual(code, 5)
        self.assertIn("covered by another mount", reply["error"])
        self.assertFalse((self.luns / "disk.img").exists())
        self.assertEqual(len(self.tgt_calls()), before)

    def test_expected_mount_refuses_an_ancestor_overmount_shadowing_the_backing(self):
        # The backing is mounted first; then a tmpfs is mounted over an ANCESTOR directory.
        # Lookups beneath the backing mountpoint now resolve on the tmpfs — the backing mount
        # is attached inside the hidden filesystem and is never crossed — so the guard must
        # refuse even though the backing's own table entry is still present and verifiable.
        external = self.configure_expected_mount()
        self.write_mount_table([
            (EXTERNAL_SOURCE, str(external), "ext4", EXPECTED_UUID),
            ("tmpfs", str(self.root), "tmpfs", None),
        ])
        before = len(self.tgt_calls())
        code, reply = self.run_helper("create", "disk", "16")
        self.assertEqual(code, 5)
        self.assertIn("refusing to use fallback storage", reply["error"])
        self.assertFalse((self.luns / "disk.img").exists())
        self.assertEqual(len(self.tgt_calls()), before)

        # restore must refuse before binding a portal or touching any in-memory target.
        self.state.write_text(json.dumps({"targets": {"7": {"iqn": f"{IQN}:disk", "luns": {},
                                                            "acl": [], "sessions": 0}}}))
        before = len(self.tgt_calls())
        code, reply = self.run_helper("restore")
        self.assertEqual(code, 5)
        self.assertIn("refusing to use fallback storage", reply["error"])
        self.assertEqual(len(self.tgt_calls()), before)
        self.assertEqual(self.tgt()["targets"]["7"]["iqn"], f"{IQN}:disk")

    def test_expected_mount_allows_the_backing_mounted_after_an_ancestor_overmount(self):
        # Same entries in the opposite order: the backing mount is attached inside the
        # overmounting filesystem, so lookups really do cross into it and the guard passes.
        external = self.configure_expected_mount()
        self.write_mount_table([
            ("tmpfs", str(self.root), "tmpfs", None),
            (EXTERNAL_SOURCE, str(external), "ext4", EXPECTED_UUID),
        ])
        code, lun = self.run_helper("create", "disk", "16")
        self.assertEqual(code, 0, lun)
        self.assertTrue((self.luns / "disk.img").exists())

    def test_restore_refuses_before_mutating_tgt_when_the_backing_is_absent(self):
        # expected_mount configured, backing never mounted, but tgtd holds live in-memory
        # exports of the LUNs on the absent disk. restore must not bind portals or delete
        # those targets while the backing cannot be verified.
        self.configure_expected_mount(mounted=False)
        self.luns.mkdir()
        self.state.write_text(json.dumps({"targets": {"7": {"iqn": f"{IQN}:disk", "luns": {},
                                                            "acl": [], "sessions": 0}}}))
        before = len(self.tgt_calls())
        code, reply = self.run_helper("restore")
        self.assertEqual(code, 5)
        self.assertIn("refusing to use fallback storage", reply["error"])
        mutations = [line for line in self.tgt_calls()[before:]
                     if "--op new" in line or "--op delete" in line or "--op bind" in line]
        self.assertEqual(mutations, [])
        self.assertEqual(self.tgt()["targets"]["7"]["iqn"], f"{IQN}:disk")

    def test_a_malformed_address_wait_is_a_json_error_not_a_traceback(self):
        self.values["ADDR"] = "auto"
        os.environ["ISCSI_LUNS_ADDRESS_WAIT"] = "junk"
        self.addCleanup(os.environ.pop, "ISCSI_LUNS_ADDRESS_WAIT", None)
        code, reply = self.run_helper("restore")
        self.assertEqual(code, 2)
        self.assertIn("ISCSI_LUNS_ADDRESS_WAIT", reply["error"])

    def test_expected_mount_preserves_active_session_and_space_refusals(self):
        self.configure_expected_mount()
        self.values["ISCSI_MAX_LUN_BYTES"] = str(1 << 60)
        code, reply = self.run_helper("create", "huge", str((1 << 60) // (1024 * 1024)))
        self.assertEqual(code, 6)
        self.assertIn("not enough free space", reply["error"])
        self.assertFalse((self.luns / "huge.img").exists())
        self.assertFalse([line for line in self.tgt_calls() if "--op new" in line])

        self.values["ISCSI_MAX_LUN_BYTES"] = str(1024 * 1024 * 1024)
        self.assertEqual(self.run_helper("create", "disk", "64")[0], 0)
        state = self.tgt()
        state["targets"]["1"]["sessions"] = 1
        self.state.write_text(json.dumps(state))
        code, reply = self.run_helper("delete", "disk")
        self.assertEqual(code, 3)
        self.assertIn("open session", reply["error"])
        self.assertTrue((self.luns / "disk.img").exists())

    def test_expected_mount_must_be_valid_and_unconfigured_lab_behavior_still_works(self):
        mountpoint = self.root / "external"
        self.values["ISCSI_EXPECTED_MOUNT"] = "not-a-mount-identity"
        before = len(self.tgt_calls())
        code, reply = self.run_helper("create", "disk", "16")
        self.assertEqual(code, 5)
        self.assertIn("ISCSI_EXPECTED_MOUNT is invalid", reply["error"])
        self.assertFalse((self.luns / "disk.img").exists())
        self.assertEqual(len(self.tgt_calls()), before)

        self.values["ISCSI_EXPECTED_MOUNT"] = f"UUID={EXPECTED_UUID} {mountpoint} ext4"
        code, reply = self.run_helper("create", "disk", "16")
        self.assertEqual(code, 5)
        self.assertIn("directory beneath it", reply["error"])

        # The small lab/SD-card setup remains explicitly opt-out: no identity, no mount-table gate.
        self.values["ISCSI_EXPECTED_MOUNT"] = ""
        self.write_mount_table([])
        code, lun = self.run_helper("create", "disk", "16")
        self.assertEqual(code, 0, lun)
        self.assertTrue((self.luns / "disk.img").exists())

    def test_expected_mount_accepts_a_persistent_by_uuid_source_name(self):
        external = self.configure_expected_mount()
        persistent = self.uuid_dir / EXPECTED_UUID
        self.write_mount_table([(str(persistent), str(external), "ext4", None)])
        persistent.symlink_to(EXTERNAL_SOURCE)
        code, lun = self.run_helper("create", "disk", "16")
        self.assertEqual(code, 0, lun)
        self.assertTrue((self.luns / "disk.img").exists())

    def test_expected_mount_refuses_a_source_whose_uuid_cannot_be_proven(self):
        self.configure_expected_mount()
        external = Path(self.values["ISCSI_EXPECTED_MOUNT"].split()[1])
        self.write_mount_table([(EXTERNAL_SOURCE, str(external), "ext4", None)])
        before = len(self.tgt_calls())
        code, reply = self.run_helper("create", "disk", "16")
        self.assertEqual(code, 5)
        self.assertIn("could not verify", reply["error"])
        self.assertFalse((self.luns / "disk.img").exists())
        self.assertEqual(len(self.tgt_calls()), before)

    def test_failed_export_removes_the_file_and_the_half_made_target(self):
        self.set_tgt(fail="--initiator-address 192.168.66.21")
        code, reply = self.run_helper("create", "disk", "64")
        self.assertEqual(code, 1)
        self.assertIn("failed", reply["error"])
        self.assertFalse(self.luns.joinpath("disk.img").exists())
        self.assertEqual(self.tgt()["targets"], {})

    def test_tgt_not_running_is_reported_and_nothing_is_made(self):
        self.set_tgt(down=True)
        code, reply = self.run_helper("create", "disk", "64")
        self.assertEqual(code, 5)
        self.assertIn("tgt is not running", reply["error"])
        self.assertFalse(self.luns.joinpath("disk.img").exists())
        code, listing = self.run_helper("list")
        self.assertEqual(code, 0)
        self.assertFalse(listing["daemonRunning"])

    def test_delete_refuses_an_open_session_then_removes_target_and_file(self):
        self.assertEqual(self.run_helper("create", "disk", "64")[0], 0)
        state = self.tgt()
        state["targets"]["1"]["sessions"] = 1
        self.state.write_text(json.dumps(state))
        code, reply = self.run_helper("delete", "disk")
        self.assertEqual(code, 3)
        self.assertIn("open session", reply["error"])
        self.assertTrue(self.luns.joinpath("disk.img").exists())
        self.assertEqual(self.run_helper("list")[1]["luns"][0]["sessions"], 1)

        state["targets"]["1"]["sessions"] = 0
        self.state.write_text(json.dumps(state))
        code, reply = self.run_helper("delete", "disk")
        self.assertEqual(code, 0, reply)
        self.assertEqual(reply["target"], f"iscsi:192.168.66.1:::1:{IQN}:disk")
        self.assertFalse(self.luns.joinpath("disk.img").exists())
        self.assertEqual(self.tgt()["targets"], {})
        self.assertEqual(self.run_helper("delete", "disk")[0], 4)
        self.assertEqual(self.run_helper("delete", "../x")[0], 2)

    def export_under_a_second_name(self):
        """disk and other, each served under the old base and, after ISCSI_IQN_BASE changes, the new
        one too: what an earlier restore left behind."""
        self.assertEqual(self.run_helper("create", "disk", "16")[0], 0)
        self.assertEqual(self.run_helper("create", "other", "16")[0], 0)
        self.values["ISCSI_IQN_BASE"] = IQN + "-renamed"
        state = self.tgt()
        for tid, target in list(state["targets"].items()):
            renamed = target["iqn"].replace(IQN + ":", IQN + "-renamed:")
            state["targets"][str(int(tid) + 2)] = {**target, "iqn": renamed}
        self.state.write_text(json.dumps(state))

    def tids(self, name):
        return sorted(tid for tid, target in self.tgt()["targets"].items()
                      if target["iqn"].endswith(":" + name))

    def test_delete_refuses_a_session_on_any_target_serving_the_image(self):
        self.export_under_a_second_name()
        state = self.tgt()
        old = self.tids("disk")[0]
        self.assertEqual(state["targets"][old]["iqn"], f"{IQN}:disk")
        state["targets"][old]["sessions"] = 1
        self.state.write_text(json.dumps(state))
        code, reply = self.run_helper("delete", "disk")
        self.assertEqual(code, 3, reply)
        self.assertIn(f"{IQN}:disk (1)", reply["error"])
        self.assertTrue(self.luns.joinpath("disk.img").exists())
        self.assertEqual(self.tgt()["targets"], state["targets"])

    def test_delete_removes_every_target_serving_the_image_and_no_other(self):
        self.export_under_a_second_name()
        others = self.tids("other")
        # The old targets name their files by other spellings: through a link, and with "./".
        link = self.root / "alias"
        link.symlink_to(self.luns)
        state = self.tgt()
        first, second = self.tids("disk")
        state["targets"][first]["luns"]["1"] = str(link / "disk.img")
        state["targets"][second]["luns"]["1"] = f"{self.luns}/./disk.img"
        self.state.write_text(json.dumps(state))
        code, reply = self.run_helper("delete", "disk")
        self.assertEqual(code, 0, reply)
        self.assertEqual(self.tids("disk"), [])
        self.assertEqual(self.tids("other"), others)
        self.assertFalse(self.luns.joinpath("disk.img").exists())
        self.assertTrue(self.luns.joinpath("other.img").exists())

    def test_delete_keeps_the_image_when_one_of_its_targets_is_not_removed(self):
        self.export_under_a_second_name()
        first, second = self.tids("disk")
        self.set_tgt(fail=f"--op delete --tid {second}")
        code, reply = self.run_helper("delete", "disk")
        self.assertEqual(code, 3, reply)
        self.assertIn("disk.img is kept", reply["error"])
        self.assertIn(f"already removed: {IQN}:disk", reply["error"])
        self.assertTrue(self.luns.joinpath("disk.img").exists())
        self.assertEqual(self.tids("disk"), [second])

    def rename_base(self, busy=()):
        """disk and other exported; then ISCSI_IQN_BASE changes while tgtd keeps its targets."""
        self.assertEqual(self.run_helper("create", "disk", "16")[0], 0)
        self.assertEqual(self.run_helper("create", "other", "16")[0], 0)
        state = self.tgt()
        for target in state["targets"].values():
            target["sessions"] = 1 if target["iqn"].rpartition(":")[2] in busy else 0
        self.state.write_text(json.dumps(state))
        self.values["ISCSI_IQN_BASE"] = IQN + "-renamed"

    def served(self):
        """{iqn: disk file name}"""
        return {target["iqn"]: Path(target["luns"]["1"]).name for target in self.tgt()["targets"].values()}

    def test_restore_moves_an_idle_image_to_its_current_name(self):
        self.rename_base()
        code, reply = self.run_helper("restore")
        self.assertEqual(code, 0, reply)
        self.assertEqual(self.served(), {f"{IQN}-renamed:disk": "disk.img", f"{IQN}-renamed:other": "other.img"})
        self.assertEqual(reply["dropped"], [f"{IQN}:disk", f"{IQN}:other"])
        self.assertNotIn("held", reply)

    def test_restore_leaves_a_busy_image_under_its_old_name_and_restores_the_rest(self):
        self.rename_base(busy=["disk"])
        self.values["ISCSI_ALLOWED_INITIATORS"] = "192.168.66.20"
        code, reply = self.run_helper("restore")
        self.assertEqual(code, 0, reply)  # the unit must not fail at hub start
        self.assertEqual(self.served(), {f"{IQN}:disk": "disk.img", f"{IQN}-renamed:other": "other.img"})
        self.assertEqual(reply["held"], [{"name": "disk", "servedAs": [f"{IQN}:disk"], "sessions": 1}])
        self.assertEqual(reply["exported"], ["other"])
        # The address taken off the list is unbound from the old target too.
        acls = [target["acl"] for target in self.tgt()["targets"].values()]
        self.assertEqual(acls, [["192.168.66.20"], ["192.168.66.20"]])

        rows = {row["name"]: row for row in self.run_helper("list")[1]["luns"]}
        self.assertEqual((rows["disk"]["exported"], rows["disk"]["sessions"], rows["disk"]["servedAs"]),
                         (False, 1, [f"{IQN}:disk"]))
        self.assertNotIn("servedAs", rows["other"])
        self.assertEqual(self.run_helper("delete", "disk")[0], 3)
        self.assertEqual(self.run_helper("create", "disk", "16")[0], 3)

        state = self.tgt()
        for target in state["targets"].values():
            target["sessions"] = 0
        self.state.write_text(json.dumps(state))
        code, reply = self.run_helper("restore")
        self.assertEqual(code, 0, reply)
        self.assertEqual(self.served(), {f"{IQN}-renamed:disk": "disk.img", f"{IQN}-renamed:other": "other.img"})

    def test_restore_takes_back_a_second_name_when_the_old_one_is_busy(self):
        self.export_under_a_second_name()
        state = self.tgt()
        state["targets"][self.tids("disk")[0]]["sessions"] = 1
        self.state.write_text(json.dumps(state))
        code, reply = self.run_helper("restore")
        self.assertEqual(code, 0, reply)
        self.assertEqual(self.served(), {f"{IQN}:disk": "disk.img", f"{IQN}-renamed:other": "other.img"})

    def test_restore_does_not_remove_a_target_it_did_not_make_or_export_its_image_again(self):
        self.assertEqual(self.run_helper("create", "disk", "16")[0], 0)
        state = self.tgt()
        state["targets"]["1"]["iqn"] = "iqn.2000-01.com.example:by-hand"
        self.state.write_text(json.dumps(state))
        code, reply = self.run_helper("restore")
        self.assertEqual(code, 0, reply)
        self.assertEqual(self.served(), {"iqn.2000-01.com.example:by-hand": "disk.img"})
        self.assertEqual(reply["held"][0]["servedAs"], ["iqn.2000-01.com.example:by-hand"])
        self.assertEqual(self.tgt()["targets"]["1"]["acl"], state["targets"]["1"]["acl"])

    def test_create_clears_an_idle_target_left_on_the_path_and_refuses_a_busy_one(self):
        self.assertEqual(self.run_helper("create", "disk", "16")[0], 0)
        self.luns.joinpath("disk.img").unlink()  # removed by hand; tgtd keeps the target
        self.values["ISCSI_IQN_BASE"] = IQN + "-renamed"
        state = self.tgt()
        state["targets"]["1"]["sessions"] = 1
        self.state.write_text(json.dumps(state))
        code, reply = self.run_helper("create", "disk", "16")
        self.assertEqual(code, 3, reply)
        self.assertIn(f"{IQN}:disk", reply["error"])
        self.assertFalse(self.luns.joinpath("disk.img").exists())

        state["targets"]["1"]["sessions"] = 0
        self.state.write_text(json.dumps(state))
        code, reply = self.run_helper("create", "disk", "16")
        self.assertEqual(code, 0, reply)
        self.assertEqual(self.served(), {f"{IQN}-renamed:disk": "disk.img"})

    def test_restore_exports_every_file_again_and_follows_the_config(self):
        self.assertEqual(self.run_helper("create", "one", "16")[0], 0)
        self.assertEqual(self.run_helper("create", "two", "16")[0], 0)
        # tgt restarted: no targets, listening everywhere again. Plus a target whose file was deleted.
        self.state.write_text(json.dumps({"targets": {"7": {"iqn": f"{IQN}:gone", "luns": {}, "acl": [],
                                                            "sessions": 0}}}))
        self.values["ISCSI_ALLOWED_INITIATORS"] = "192.168.66.30"
        code, reply = self.run_helper("restore")
        self.assertEqual(code, 0, reply)
        self.assertEqual(reply["exported"], ["one", "two"])
        self.assertEqual(reply["removed"], ["gone"])
        tgt = self.tgt()
        self.assertEqual(tgt["portals"], ["192.168.66.1:3260"])
        self.assertEqual(sorted(t["iqn"] for t in tgt["targets"].values()), [f"{IQN}:one", f"{IQN}:two"])
        for target in tgt["targets"].values():
            self.assertEqual(target["acl"], ["192.168.66.30"])

        # Running again changes nothing; a changed address list is applied to live targets.
        calls = len(self.log.read_text().splitlines())
        code, reply = self.run_helper("restore")
        self.assertEqual((code, reply["exported"], reply["updated"]), (0, [], []))
        self.assertFalse([line for line in self.log.read_text().splitlines()[calls:] if "--op new" in line])
        self.values["ISCSI_ALLOWED_INITIATORS"] = "192.168.66.31"
        code, reply = self.run_helper("restore")
        self.assertEqual(reply["updated"], ["one", "two"])
        self.assertTrue(all(t["acl"] == ["192.168.66.31"] for t in self.tgt()["targets"].values()))

    def test_restore_does_nothing_while_disabled_and_fails_closed_without_the_boot_address(self):
        self.values["ISCSI_ENABLE"] = "0"
        code, reply = self.run_helper("restore")
        self.assertEqual((code, reply["enabled"]), (0, False))
        self.assertFalse(self.log.exists())

        self.values["ISCSI_ENABLE"] = "1"
        self.set_tgt(fail="portal=192.168.66.1:3260")
        code, reply = self.run_helper("restore")
        self.assertEqual(code, 5)
        self.assertIn("could not listen on 192.168.66.1:3260", reply["error"])
        self.assertEqual(self.tgt()["portals"], [])

    def test_addr_auto_follows_the_address_netboot_published(self):
        run = self.root / "run"
        run.mkdir()
        os.environ["ISCSI_LUNS_TEST_RUN_DIR"] = str(run)
        self.addCleanup(os.environ.pop, "ISCSI_LUNS_TEST_RUN_DIR", None)
        self.values["ADDR"] = "auto"
        code, reply = self.run_helper("create", "auto-disk", "64")
        self.assertEqual(code, 5)
        self.assertIn("ADDR is auto", reply["error"])

        # restore is the startup path: with no lease it waits, but that wait is bounded.
        os.environ["ISCSI_LUNS_ADDRESS_WAIT"] = "0.1"
        self.addCleanup(os.environ.pop, "ISCSI_LUNS_ADDRESS_WAIT", None)
        started = time.monotonic()
        code, reply = self.run_helper("restore")
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(code, 5)
        self.assertIn("ADDR is auto", reply["error"])

        (run / "http-host").write_text("192.168.66.7:8001\n")
        code, reply = self.run_helper("create", "auto-disk", "64")
        self.assertEqual(code, 0, reply)
        # The boot entry names the hub; kvm-web's menu fills in the address (${boot-host}).
        self.assertTrue(reply["target"].startswith("iscsi:hub:::1:"), reply["target"])
        self.assertIn("192.168.66.7:3260", self.tgt()["portals"])

        # Once kvm-netboot publishes the next lease there is a short startup window before
        # kvm-iscsi's restore runs. The desired portal is already 192.168.66.9, but tgt still
        # listens on 192.168.66.7: list must say so instead of advertising the new one as healthy.
        (run / "http-host").write_text("192.168.66.9:8001\n")
        code, listing = self.run_helper("list")
        self.assertEqual(code, 0)
        self.assertEqual(listing["portal"], "192.168.66.9:3260")
        self.assertEqual(listing["actualPortals"], ["192.168.66.7:3260"])
        self.assertIn("192.168.66.7:3260", listing["problem"])
        self.assertIn("192.168.66.9:3260", listing["problem"])

        # kvm-netboot restarts after the loss, and kvm-iscsi (PartOf it) runs restore, which waits
        # for the new address and moves tgt's portal there.
        (run / "http-host").unlink()
        threading.Timer(0.6, lambda: (run / "http-host").write_text("192.168.66.9:8001\n")).start()
        os.environ["ISCSI_LUNS_ADDRESS_WAIT"] = "10"
        self.addCleanup(os.environ.pop, "ISCSI_LUNS_ADDRESS_WAIT", None)
        code, reply = self.run_helper("restore")
        self.assertEqual(code, 0, reply)
        self.assertEqual(reply["portal"], "192.168.66.9:3260")
        self.assertEqual(self.tgt()["portals"], ["192.168.66.9:3260"])
        code, listing = self.run_helper("list")
        self.assertEqual((code, listing["problem"], listing["actualPortals"]),
                         (0, "", ["192.168.66.9:3260"]))

    def test_rejects_a_config_others_can_change_and_ignores_linked_files(self):
        self.config.write_text("ISCSI_ENABLE=1\n")
        self.config.chmod(0o666)
        env = {**os.environ, "ISCSI_LUNS_TEST_MODE": "1", "ISCSI_LUNS_TEST_CONFIG": str(self.config),
               "ISCSI_LUNS_TEST_TGTADM": str(self.tgtadm)}
        result = subprocess.run([sys.executable, str(SCRIPT), "list"], env=env, text=True,
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 5)
        self.luns.mkdir()
        (self.root / "elsewhere.img").write_bytes(b"x")
        (self.luns / "linked.img").symlink_to(self.root / "elsewhere.img")
        code, listing = self.run_helper("list")
        self.assertEqual((code, listing["luns"]), (0, []))


if __name__ == "__main__":
    unittest.main()
