"""iSCSI LUN routes through kvm-web, with the real helper and a fake tgtadm; run after `make`."""

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

from server_fixture import PROJECT, ServerFixture
from test_iscsi_luns import EXPECTED_UUID, EXTERNAL_SOURCE, IQN, ROOT_SOURCE, ROOT_UUID, write_fake_tgtadm

TARGET = f"iscsi:192.168.66.1:::1:{IQN}:disk"


class IscsiApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="iscsi-api-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = self.root / "tgt.json"
        self.config = self.root / "netboot.conf"
        self.settings = {"ADDR": "192.168.66.1/24", "ISCSI_ENABLE": "1", "ISCSI_ROOT": str(self.root / "luns"),
                         "ISCSI_IQN_BASE": IQN, "ISCSI_MAX_LUN_BYTES": str(256 * 1024 * 1024),
                         "ISCSI_ALLOWED_INITIATORS": "192.168.66.20"}
        self.write_config()
        tgtadm = write_fake_tgtadm(self.root)
        helper = self.root / "iscsi_luns"
        helper.write_text(f"#!/bin/sh\nexec '{sys.executable}' '{PROJECT / 'scripts/iscsi_luns.py'}' \"$@\"\n")
        helper.chmod(0o755)
        self.env = {**self.settings, "KVM_ISCSI_HELPER": str(helper), "KVM_ISCSI_TGTADM": str(tgtadm),
                    "ISCSI_LUNS_TEST_MODE": "1", "ISCSI_LUNS_TEST_CONFIG": str(self.config),
                    "ISCSI_LUNS_TEST_TGTADM": str(tgtadm), "FAKE_TGTADM_STATE": str(self.state),
                    "FAKE_TGTADM_LOG": str(self.root / "tgtadm.log")}

    def write_config(self):
        self.config.write_text("".join(f"{key}={value}\n" for key, value in self.settings.items()))
        self.config.chmod(0o600)

    def json_request(self, server, path, method="GET", data=None):
        status, _, body = server.request(path, method, data)
        return status, json.loads(body) if body else None

    def test_rescue_readiness_uses_the_selected_backend_and_requires_the_overlay(self):
        bundle = self.root / "rescue"
        (bundle / "repository/x86_64").mkdir(parents=True)
        for name in ("boot.ipxe", "vmlinuz-lts", "initramfs-lts", "modloop-lts", "repository/x86_64/APKINDEX.tar.gz"):
            (bundle / name).write_bytes(b"fixture")
        meta = bundle / "meta.json"
        meta.write_text(json.dumps({"persistence": "iscsi-work"}))
        env = {**self.env, "NETBOOT_RESCUE_ROOT": str(bundle), "NETBOOT_NFS_EXPORTS_FILE": str(self.root / "missing")}
        with ServerFixture(extra_env=env) as server:
            def status():
                return self.json_request(server, "/api/netdisk/status")[1]

            self.assertEqual(status()["rescue"]["status"], "incomplete")
            (bundle / "rescue.apkovl.tar.gz").write_bytes(b"overlay")
            result = status()
            self.assertFalse(result["nfs"]["bundlePresent"])
            self.assertEqual(result["rescue"], {"backend": "iscsi", "status": "ready_for_validation",
                             "bundlePresent": True, "storageConfigured": True,
                             "targetMountVerified": False, "persistenceVerified": False})
            meta.write_text("invalid")
            self.assertEqual(status()["rescue"]["status"], "unknown")
            meta.write_text(json.dumps({"persistence": "nfs-work"}))
            self.assertEqual(status()["rescue"]["status"], "incomplete")
            (self.root / "missing").write_text("export")
            self.assertEqual(status()["rescue"]["status"], "ready_for_validation")

    def test_not_configured_lists_nothing_and_refuses_changes(self):
        with ServerFixture() as server:
            status, body = self.json_request(server, "/api/iscsi/luns")
            self.assertEqual(status, 200)
            self.assertEqual((body["configured"], body["luns"]), (False, []))
            self.assertIn("ISCSI_ENABLE", body["reason"])
            self.assertFalse(self.json_request(server, "/api/capabilities")[1]["iscsi"])
            self.assertEqual(self.json_request(server, "/api/netdisk/status")[1]["iscsi"]["status"], "not_configured")
            status, body = self.json_request(server, "/api/iscsi/luns", "POST", {"name": "disk", "sizeMiB": 64})
            self.assertEqual((status, body["error"]), (503, "iscsi_not_configured"))
            self.assertEqual(server.request("/api/iscsi/luns", "PUT", {})[0], 405)
            self.assertEqual(server.request("/api/iscsi/luns/disk", "GET")[0], 405)

    def test_create_with_boot_entry_list_and_confirmed_delete(self):
        with ServerFixture(extra_env=self.env) as server:
            self.assertTrue(self.json_request(server, "/api/capabilities")[1]["iscsi"])
            self.assertEqual(self.json_request(server, "/api/netdisk/status")[1]["iscsi"]["status"],
                             "ready_for_validation")
            for invalid in ({"name": "Disk", "sizeMiB": 64}, {"name": "disk", "sizeMiB": 1.5},
                            {"name": "disk", "sizeMiB": "64"}, {"name": "disk"}, {"name": "disk", "sizeMiB": 64,
                                                                                  "bootEntry": "yes"},
                            {"name": "disk", "sizeMiB": 64, "bootEntry": True, "bootName": "bad\nname"}):
                with self.subTest(body=invalid):
                    self.assertEqual(server.request("/api/iscsi/luns", "POST", invalid)[0], 400)
            status, body = self.json_request(server, "/api/iscsi/luns", "POST", {"name": "disk", "sizeMiB": 8})
            self.assertEqual(status, 400)
            self.assertIn("at least 16 MiB", body["message"])
            status, body = self.json_request(server, "/api/iscsi/luns", "POST", {"name": "disk", "sizeMiB": 512})
            self.assertEqual(status, 400)
            self.assertIn("ISCSI_MAX_LUN_BYTES", body["message"])

            status, body = self.json_request(server, "/api/iscsi/luns", "POST",
                                             {"name": "disk", "sizeMiB": 64, "bootEntry": True,
                                              "bootName": "Disk on the hub"})
            self.assertEqual(status, 201, body)
            self.assertEqual(body["lun"]["target"], TARGET)
            self.assertEqual(body["lun"]["size"], 64 * 1024 * 1024)
            image = body["image"]
            self.assertEqual((image["source"], image["iscsiTarget"], image["name"]),
                             ("iscsi", TARGET, "Disk on the hub"))
            self.assertIn(f"sanboot {TARGET} || goto failed".encode(), server.request("/boot/menu.ipxe")[2])
            status, body = self.json_request(server, "/api/iscsi/luns", "POST", {"name": "disk", "sizeMiB": 64})
            self.assertEqual((status, body["error"]), (409, "conflict"))

            status, body = self.json_request(server, "/api/iscsi/luns")
            self.assertEqual(status, 200)
            self.assertTrue(body["configured"] and body["daemonRunning"])
            self.assertEqual([(lun["name"], lun["sessions"]) for lun in body["luns"]], [("disk", 0)])

            status, body = self.json_request(server, "/api/iscsi/luns/disk", "DELETE")
            self.assertEqual((status, body["error"]), (403, "confirm_required"))

            def token():
                return self.json_request(server, "/api/auth/confirm", "POST",
                                         {"action": "iscsi_lun_delete"})[1]["confirm_token"]

            tgt = json.loads(self.state.read_text())
            tgt["targets"]["1"]["sessions"] = 1
            self.state.write_text(json.dumps(tgt))
            status, body = self.json_request(server, "/api/iscsi/luns/disk", "DELETE", {"confirm_token": token()})
            self.assertEqual(status, 409)
            self.assertIn("open session", body["message"])
            self.assertTrue((self.root / "luns/disk.img").exists())

            tgt["targets"]["1"]["sessions"] = 0
            self.state.write_text(json.dumps(tgt))
            status, body = self.json_request(server, "/api/iscsi/luns/disk", "DELETE", {"confirm_token": token()})
            self.assertEqual(status, 200, body)
            self.assertEqual(body["removedImages"], [image["id"]])
            self.assertFalse((self.root / "luns/disk.img").exists())
            self.assertNotIn(TARGET.encode(), server.request("/boot/menu.ipxe")[2])
            self.assertEqual(self.json_request(server, "/api/boot-images")[1]["images"], [])
            status, body = self.json_request(server, "/api/iscsi/luns/disk", "DELETE", {"confirm_token": token()})
            self.assertEqual(status, 404)

            audit = [json.loads(line) for line in (server.root / "audit.jsonl").read_text().splitlines()]
            results = [(row["action"], row["result"]) for row in audit if row["action"].startswith("iscsi_")]
            self.assertIn(("iscsi_lun_create", "ok"), results)
            self.assertIn(("iscsi_lun_delete", "denied_token"), results)
            self.assertIn(("iscsi_lun_delete", "denied_in_use"), results)
            self.assertIn(("iscsi_lun_delete", "ok"), results)

    def test_backing_identity_failure_is_unavailable_and_recovery_permits_create(self):
        external = self.root / "external"
        external.mkdir()
        luns = external / "luns"
        uuid_dir = self.root / "by-uuid"
        uuid_dir.mkdir()
        (uuid_dir / ROOT_UUID).symlink_to(ROOT_SOURCE)
        (uuid_dir / EXPECTED_UUID).symlink_to(EXTERNAL_SOURCE)
        mounts = self.root / "mounts"

        def write_mounts(rows):
            lines = [f"{ROOT_SOURCE} / ext4 rw,relatime 0 0\n"]
            lines.extend(f"{source} {mountpoint} {fstype} rw,relatime 0 0\n"
                         for source, mountpoint, fstype in rows)
            mounts.write_text("".join(lines))

        expected = f"UUID={EXPECTED_UUID} {external} ext4"
        write_mounts([(EXTERNAL_SOURCE, str(external), "ext4")])
        self.settings["ISCSI_ROOT"] = str(luns)
        self.settings["ISCSI_EXPECTED_MOUNT"] = expected
        self.write_config()
        self.env.update({"ISCSI_ROOT": str(luns), "ISCSI_EXPECTED_MOUNT": expected,
                         "ISCSI_LUNS_TEST_MOUNTS": str(mounts), "ISCSI_LUNS_TEST_UUID_DIR": str(uuid_dir)})
        log = self.root / "tgtadm.log"

        with ServerFixture(extra_env=self.env) as server:
            # The same path without the expected mounted filesystem is unavailable, not usable fallback.
            write_mounts([])
            before = len(log.read_text().splitlines()) if log.exists() else 0
            status, body = self.json_request(server, "/api/iscsi/luns", "POST",
                                             {"name": "disk", "sizeMiB": 64, "bootEntry": True})
            self.assertEqual(status, 503)
            self.assertEqual(body["error"], "iscsi_unavailable")
            self.assertIn("not mounted", body["message"])
            self.assertFalse((luns / "disk.img").exists())
            calls = log.read_text().splitlines() if log.exists() else []
            self.assertEqual(len(calls), before)
            self.assertEqual(self.json_request(server, "/api/boot-images")[1]["images"], [])

            status, body = self.json_request(server, "/api/iscsi/luns")
            self.assertEqual(status, 200)
            self.assertFalse(body["configured"])
            self.assertIn("not mounted", body["reason"])
            self.assertEqual(body["luns"], [])

            # Restoring that exact filesystem identity permits the normal product path again.
            write_mounts([(EXTERNAL_SOURCE, str(external), "ext4")])
            status, body = self.json_request(server, "/api/iscsi/luns", "POST",
                                             {"name": "disk", "sizeMiB": 64, "bootEntry": True})
            self.assertEqual(status, 201, body)
            self.assertTrue((luns / "disk.img").exists())
            self.assertIn("image", body)

    def test_tgt_down_is_a_503_and_nothing_is_registered(self):
        self.state.write_text(json.dumps({"down": True}))
        with ServerFixture(extra_env=self.env) as server:
            status, body = self.json_request(server, "/api/iscsi/luns", "POST",
                                             {"name": "disk", "sizeMiB": 64, "bootEntry": True})
            self.assertEqual(status, 503)
            self.assertIn("tgt is not running", body["message"])
            self.assertEqual(self.json_request(server, "/api/boot-images")[1]["images"], [])


class IscsiRolesTest(unittest.TestCase):
    def test_only_an_admin_may_create_or_delete(self):
        with tempfile.TemporaryDirectory(prefix="iscsi-roles-") as directory:
            salt = b"iscsi-role-salt"
            digest = hashlib.sha256(salt + b"role-test-password").hexdigest()
            encoded = f"sha256${salt.hex()}${digest}"
            conf = Path(directory) / "auth.conf"
            conf.write_text(f"admin:{encoded}:admin\noperator:{encoded}:operator\nviewer:{encoded}:viewer\n")
            conf.chmod(0o600)
            env = {"KVM_AUTH_DISABLED": "0", "KVM_AUTH_CONF": str(conf), "KVM_COOKIE_SECURE": "0"}
            with ServerFixture(extra_env=env) as server:
                def login(user):
                    status, headers, _ = server.request("/api/auth/login", "POST",
                                                        {"username": user, "password": "role-test-password"})
                    self.assertEqual(status, 200)
                    return {"Cookie": headers["Set-Cookie"].split(";", 1)[0]}

                create = {"name": "disk", "sizeMiB": 64}
                self.assertEqual(server.request("/api/iscsi/luns")[0], 401)
                viewer, operator, admin = login("viewer"), login("operator"), login("admin")
                self.assertEqual(server.request("/api/iscsi/luns", headers=viewer)[0], 200)
                self.assertEqual(server.request("/api/iscsi/luns", "POST", create, viewer)[0], 403)
                status, _, body = server.request("/api/iscsi/luns", "POST", create, operator)
                self.assertEqual((status, json.loads(body)["message"]), (403, "admin role required"))
                self.assertEqual(server.request("/api/iscsi/luns/disk", "DELETE", {}, operator)[0], 403)
                status, _, body = server.request("/api/auth/confirm", "POST", {"action": "iscsi_lun_delete"}, operator)
                self.assertEqual(status, 403)
                # The admin gets past the role check; this server has no iSCSI configured.
                self.assertEqual(server.request("/api/iscsi/luns", "POST", create, admin)[0], 503)


if __name__ == "__main__":
    unittest.main()
