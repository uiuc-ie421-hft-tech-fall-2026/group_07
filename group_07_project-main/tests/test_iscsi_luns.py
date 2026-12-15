"""iSCSI LUN helper tests with a private config, a temporary LUN root and a fake tgtadm."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest


PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / "scripts/iscsi_luns.py"
FAKE_TGTADM = PROJECT / "tests/fake_tgtadm.py"
IQN = "iqn.2026-12.lan.kvm-test"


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
        self.values = {"ENABLE": "1", "ADDR": "192.168.66.1/24", "ISCSI_ENABLE": "1",
                       "ISCSI_ROOT": str(self.luns), "ISCSI_IQN_BASE": IQN,
                       "ISCSI_MAX_LUN_BYTES": str(1024 * 1024 * 1024),
                       "ISCSI_ALLOWED_INITIATORS": '"192.168.66.20 192.168.66.21"'}
        self.tgtadm = write_fake_tgtadm(self.root)

    def run_helper(self, *args):
        self.config.write_text("".join(f"{key}={value}\n" for key, value in self.values.items()))
        self.config.chmod(0o600)
        env = {**os.environ, "ISCSI_LUNS_TEST_MODE": "1", "ISCSI_LUNS_TEST_CONFIG": str(self.config),
               "ISCSI_LUNS_TEST_TGTADM": str(self.tgtadm), "FAKE_TGTADM_STATE": str(self.state),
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

        (run / "http-host").write_text("192.168.66.7:8001\n")
        code, reply = self.run_helper("create", "auto-disk", "64")
        self.assertEqual(code, 0, reply)
        # The boot entry names the hub; kvm-web's menu fills in the address (${boot-host}).
        self.assertTrue(reply["target"].startswith("iscsi:hub:::1:"), reply["target"])
        self.assertIn("192.168.66.7:3260", self.tgt()["portals"])

        # A new lease: kvm-netboot restarts, and kvm-iscsi (PartOf it) runs restore, which waits
        # for the new address and moves tgt's portal there.
        (run / "http-host").unlink()
        threading.Timer(0.6, lambda: (run / "http-host").write_text("192.168.66.9:8001\n")).start()
        os.environ["ISCSI_LUNS_ADDRESS_WAIT"] = "10"
        self.addCleanup(os.environ.pop, "ISCSI_LUNS_ADDRESS_WAIT", None)
        code, reply = self.run_helper("restore")
        self.assertEqual(code, 0, reply)
        self.assertEqual(reply["portal"], "192.168.66.9:3260")
        self.assertEqual(self.tgt()["portals"], ["192.168.66.9:3260"])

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
