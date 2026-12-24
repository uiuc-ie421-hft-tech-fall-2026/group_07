"""iSCSI LUN routes through kvm-web, with the real helper and a fake tgtadm; run after `make`."""

import hashlib
import json
import os
import subprocess
from pathlib import Path
import sys
import tempfile
import threading
import time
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

    def bundle(self):
        bundle = self.root / "rescue"
        (bundle / "repository/x86_64").mkdir(parents=True)
        for name in ("boot.ipxe", "vmlinuz-lts", "initramfs-lts", "modloop-lts", "repository/x86_64/APKINDEX.tar.gz",
                     "rescue.apkovl.tar.gz"):
            (bundle / name).write_bytes(b"fixture")
        self.env.update(NETBOOT_RESCUE_ROOT=str(bundle), NETBOOT_NFS_EXPORTS_FILE=str(self.root / "exports"))
        return bundle

    def test_rescue_metadata_and_legacy_nfs(self):
        bundle = self.bundle()
        meta = bundle / "meta.json"
        (self.root / "exports").write_text("fixture")
        with ServerFixture(extra_env=self.env) as server:
            def status():
                return self.json_request(server, "/api/netdisk/status")[1]["rescue"]

            legacy = status()
            self.assertEqual((legacy["backend"], legacy["metadata"]), ("nfs", "legacy"))
            self.assertEqual(legacy["initiatorPackage"], "unknown")
            self.assertFalse(legacy["persistenceVerified"])
            for bad in ("invalid", "{}", '{"persistence":"wrong"}', '{"persistence":"nfs-work"} garbage',
                        '{"persistence":"nfs-work","persistence":"iscsi-work"}',
                        '{"persistence":"nfs-work","config":{"iscsi_iqn":"unexpected"}}'):
                meta.write_text(bad)
                self.assertEqual(status()["prerequisite"], "metadata")
                self.assertEqual(status()["status"], "unknown")
            meta.write_text(json.dumps({"persistence": "nfs-work"}))
            self.assertEqual(status()["status"], "ready_for_validation")
            (bundle / "rescue.apkovl.tar.gz").unlink()
            self.assertEqual(status()["prerequisite"], "bundle")
            self.assertEqual(status()["status"], "incomplete")
            (bundle / "rescue.apkovl.tar.gz").write_bytes(b"overlay")
            (self.root / "exports").unlink()
            self.assertEqual(status()["prerequisite"], "nfs_export")

    def iscsi_bundle(self):
        bundle = self.bundle()
        package = "x86_64/open-iscsi-2.1.9-r0.apk"
        config = {"target_id": "fixture", "iscsi_iqn": IQN + ":disk",
                  "target_ip": "192.168.66.20", "boot_server": "192.168.66.1"}
        manifest = {"schema_version": 1, "id": "alpine-rescue", "mode": "ram", "arch": "x86_64",
                    "persistence": "iscsi-work", "config": config,
                    "sources": {"packages": {"files": {package: hashlib.sha256(b"fixture").hexdigest()}}}}
        (bundle / "meta.json").write_text(json.dumps(manifest))
        apk = bundle / "repository" / package
        apk.write_bytes(b"fixture")
        return bundle, manifest, apk

    def test_rescue_requires_current_boot_portal_and_rejects_unavailable_inventory(self):
        self.iscsi_bundle()
        self.state.write_text(json.dumps({"portals": ["192.168.66.1:3260"]}))
        published = self.root / "http-host"
        self.env.update(NETBOOT_HTTP_HOST="auto", NETBOOT_RUN_DIR=str(self.root))
        with ServerFixture(extra_env=self.env) as server:
            def status():
                return self.json_request(server, "/api/netdisk/status")[1]["rescue"]

            self.assertEqual(status()["prerequisite"], "portal")
            published.write_text("192.168.66.2:8000")
            self.assertEqual(status()["prerequisite"], "portal")
            published.write_text("192.168.66.1:8000")
            self.assertEqual(status()["prerequisite"], "lun")
            (self.root / "iscsi_luns").write_text("#!/bin/sh\nexit 1\n")
            self.assertEqual(status()["prerequisite"], "inventory")
        with ServerFixture(extra_env={**self.env, "ISCSI_ENABLE": "0"}) as server:
            self.assertEqual(self.json_request(server, "/api/netdisk/status")[1]["rescue"]["prerequisite"],
                             "configuration")

    def test_iscsi_rescue_requires_matching_export_and_client(self):
        bundle, manifest, apk = self.iscsi_bundle()
        meta = bundle / "meta.json"
        config = manifest["config"]
        (self.root / "exports").write_text("wrong backend")
        self.state.write_text(json.dumps({"down": True}))
        with ServerFixture(extra_env=self.env) as server:
            def check(reason):
                code, result = self.json_request(server, "/api/netdisk/status")
                self.assertEqual(code, 200)
                self.assertFalse(result["nfs"]["bundlePresent"])
                r = result["rescue"]
                self.assertEqual(r["prerequisite"], reason, r)
                self.assertFalse(r["targetMountVerified"] or r["persistenceVerified"])
                self.assertNotIn(str(self.root), json.dumps(result))
                self.assertNotIn(config["iscsi_iqn"], json.dumps(result))
                self.assertEqual(r["status"], "ready_for_validation" if reason == "target_mount" else "incomplete")
                return r

            for key, value in (("mode", "san"), ("arch", "arm64"), ("id", "other"), ("schema_version", 2)):
                meta.write_text(json.dumps({**manifest, key: value}))
                r = self.json_request(server, "/api/netdisk/status")[1]["rescue"]
                self.assertEqual((r["prerequisite"], r["status"]), ("metadata", "unknown"))
            meta.write_text(json.dumps({"persistence": "iscsi-work", "config": config}))
            self.assertEqual(check("initiator_package")["initiatorPackage"], "unknown")
            meta.write_text(json.dumps(manifest))
            apk.unlink()
            self.assertEqual(check("initiator_package")["initiatorPackage"], "missing")
            apk.write_bytes(b"fixture")
            self.assertFalse(check("service")["daemonRunning"])
            state = {"portals": ["0.0.0.0:3260"], "targets": {}}
            self.state.write_text(json.dumps(state))
            self.assertFalse(check("portal")["portalMatched"])
            state["portals"] = ["192.168.66.1:3260"]
            self.state.write_text(json.dumps(state))
            self.assertFalse(check("lun")["lunExported"])
            image = self.root / "luns/disk.img"
            image.parent.mkdir(exist_ok=True)
            image.write_bytes(b"disk")
            target = {"iqn": IQN + ":other", "luns": {"1": str(image)}, "acl": [config["target_ip"]]}
            state["targets"]["1"] = target
            self.state.write_text(json.dumps(state))
            check("lun")
            target["iqn"] = config["iscsi_iqn"]
            for luns in ({"2": str(image)}, {"1": str(image) + "-other"}):
                target["luns"] = luns
                self.state.write_text(json.dumps(state))
                check("lun")
            target["luns"] = {"1": str(image)}
            self.state.write_text(json.dumps(state))
            self.assertTrue(check("session")["lunExported"])
            target["sessions"] = 2
            self.state.write_text(json.dumps(state))
            self.assertFalse(check("session")["sessionConfirmed"])
            target["sessions"] = 1
            target["acl"] = ["192.168.66.21"]
            self.state.write_text(json.dumps(state))
            self.assertFalse(check("initiator")["sessionConfirmed"])
            target["acl"] = [config["target_ip"]]
            self.state.write_text(json.dumps(state))
            check("session")  # a generic iPXE client is not the rescue initiator
            target["client"] = "iqn.2026-12.lan.kvm-rescue:fixture"
            target["peer"] = "192.168.66.21"
            self.state.write_text(json.dumps(state))
            check("session")
            target["peer"] = config["target_ip"]
            self.state.write_text(json.dumps(state))
            self.assertTrue(check("target_mount")["sessionConfirmed"])
            state["portals"].append("192.168.66.9:3260")
            self.state.write_text(json.dumps(state))
            self.assertNotIn("sessionConfirmed", check("portal"))
            self.assertTrue(all("--op show" in line for line in (self.root / "tgtadm.log").read_text().splitlines()))

    def test_read_only_rescue_preflight(self):
        seed, manifest, apk = self.iscsi_bundle()
        config = dict(manifest["config"], boot_cidr="192.168.66.0/24")
        release = json.loads((PROJECT / "images/alpine-rescue/release.json").read_text())["release"]

        def source(files):
            return {"release": release, "arch": "x86_64",
                    "files": {key: hashlib.sha256(b"fixture").hexdigest() for key in files}}

        manifest["sources"] = {"assets": source(["vmlinuz-lts", "initramfs-lts", "modloop-lts"]),
                               "packages": source(["x86_64/APKINDEX.tar.gz", str(apk.relative_to(seed / "repository"))])}
        (seed / "meta.json").write_text(json.dumps(manifest))
        (seed / "config.json").write_text(json.dumps(config))
        bundle = self.root / "built"
        subprocess.run([sys.executable, PROJECT / "images/alpine-rescue/rescue.py", "build", "--from-bundle", seed,
                        "--config", seed / "config.json", "--output", bundle], capture_output=True, check=True)
        portal = config["boot_server"] + ":3260"
        iqn = config["iscsi_iqn"]
        client = config["target_ip"]
        owner = {"iqn": iqn, "lun": 1, "filesystem": "ext4", "whole_device": True, "preprovisioned": True,
                 "disposable": True, "exclusive": True, "isolated": True, "recovery": "bmc", "normal_boot": True}
        plan = {"target_id": "fixture", "target_ip": client, "iqn": iqn, "lun": 1, "portal": portal,
                "bundle_sha256": hashlib.sha256((bundle / "meta.json").read_bytes()).hexdigest(),
                "backing_uuid": EXPECTED_UUID, "owner": owner}
        volume = self.root.resolve() / "volume"
        volume.mkdir()
        image = volume / "disk.img"
        image.write_bytes(b"never change this")
        mounts = self.root / "mounts"
        mounts.write_text(f"{EXTERNAL_SOURCE} {volume} ext4 rw 0 0\n")
        uuids = self.root / "by-uuid"
        uuids.mkdir()
        (uuids / EXPECTED_UUID).symlink_to(EXTERNAL_SOURCE)
        self.settings.update(ISCSI_ROOT=str(volume), ISCSI_EXPECTED_MOUNT=f"UUID={EXPECTED_UUID} {volume} ext4",
                             ADDR="auto")
        self.write_config()
        (self.root / "http-host").write_text(config["boot_server"] + ":8001")
        target = {"iqn": iqn, "acl": [client], "luns": {"1": str(image)}}
        state = {"portals": [portal], "targets": {"1": target}}
        self.state.write_text(json.dumps(state))
        for tool in ("mount", "umount", "iscsiadm", "iscsistart", "mkfs", "mkfs.ext4", "losetup"):
            executable = self.root / tool
            executable.write_text('#!/bin/sh\necho "$0" >> "$FAKE_TGTADM_LOG"\nexit 9\n')
            executable.chmod(0o755)
        env = dict(os.environ, **self.env, ISCSI_LUNS_TEST_MOUNTS=str(mounts), ISCSI_LUNS_TEST_UUID_DIR=str(uuids),
                   ISCSI_LUNS_TEST_RUN_DIR=str(self.root), PATH=str(self.root))

        def run(expected=None, intent=plan, bundle_path=None):
            record = self.root / "plan.json"
            record.write_text(json.dumps(intent))
            result = subprocess.run([sys.executable, "-B", PROJECT / "scripts/rescue_preflight.py",
                                     "--plan", record, "--bundle", bundle_path or bundle], env=env, text=True, capture_output=True)
            self.assertEqual(result.returncode, int(expected is not None), result.stderr + result.stdout)
            self.assertIn("BLOCK " + expected if expected else "PASS preflight", result.stdout)
            self.assertIn("MANUAL", result.stdout)
            for private in (client, iqn, portal, EXPECTED_UUID, str(self.root)):
                self.assertNotIn(private, result.stdout + result.stderr)

        run()
        linked = self.root / "linked-bundle"
        linked.symlink_to(bundle, target_is_directory=True)
        run("bundle", bundle_path=linked)
        for key, value, reason in (("recovery", "", "recovery"), ("normal_boot", False, "recovery"),
                                   ("filesystem", "unknown", "filesystem"), ("preprovisioned", "yes", "filesystem"),
                                   ("disposable", False, "filesystem"), ("exclusive", False, "filesystem"),
                                   ("whole_device", False, "filesystem"), ("iqn", "other", "filesystem"),
                                   ("isolated", False, "isolation")):
            run(reason, dict(plan, owner={**owner, key: value}))
        run("bundle", dict(plan, target_id="other"))
        run("bundle", dict(plan, bundle_sha256=None))
        run("bundle", dict(plan, bundle_sha256="0" * 64))
        run("backing", dict(plan, backing_uuid=ROOT_UUID))
        run("lun", dict(plan, lun=True))
        for key, value, reason in (("acl", [client, "192.168.66.21"], "initiator"), ("sessions", 1, "idle"),
                                   ("luns", {"2": str(image)}, "lun"), ("iqn", iqn + "-other", "lun"),
                                   ("readonly", True, "lun"), ("swp", True, "lun")):
            self.state.write_text(json.dumps({**state, "targets": {"1": {**target, key: value}}}))
            run(reason)
        self.state.write_text(json.dumps({"down": True}))
        run("inventory")
        alias = self.root / "alias"
        alias.symlink_to(image)
        other = {**target, "iqn": iqn + "-other", "luns": {"1": str(alias)}}
        self.state.write_text(json.dumps({**state, "targets": {"1": target, "2": other}}))
        run("lun")
        self.state.write_text(json.dumps({**state, "portals": [portal, "0.0.0.0:3260"]}))
        run("portal")
        self.state.write_text(json.dumps(state))
        (self.root / "http-host").write_text("192.168.66.2:8001")
        run("portal")
        (self.root / "http-host").write_text(config["boot_server"] + ":8001")
        self.settings["ISCSI_ALLOWED_INITIATORS"] += " 192.168.66.21"
        self.write_config()
        run("initiator")
        self.settings["ISCSI_ALLOWED_INITIATORS"] = client
        self.write_config()
        (bundle / "rescue.apkovl.tar.gz").write_bytes(b"changed")
        run("bundle")
        mounts.write_text("")
        run("backing")
        self.assertEqual(image.read_bytes(), b"never change this")
        calls = (self.root / "tgtadm.log").read_text().splitlines()
        self.assertEqual(set(calls), {"--lld iscsi --mode target --op show", "--lld iscsi --mode portal --op show"})

    def test_a_delete_refused_as_busy_keeps_its_confirm_token(self):
        # A helper that waits while a hold file exists, so requests stay in the background slots.
        holds = {verb: self.root / f"hold-{verb}" for verb in ("list", "delete")}
        started = self.root / "started"
        helper = self.root / "iscsi_luns"
        helper.write_text(f"#!/bin/sh\necho \"$1\" >> '{started}'\n"
                          f"while [ -e '{self.root}/hold-'\"$1\" ]; do sleep 0.05; done\n"
                          "echo '{\"error\":\"no such LUN\"}'\nexit 4\n")
        with ServerFixture(extra_env=self.env) as server:
            def confirm():
                return {"confirm_token": self.json_request(server, "/api/auth/confirm", "POST",
                                                           {"action": "iscsi_lun_delete"})[1]["confirm_token"]}

            def delete(token):
                status, body = self.json_request(server, "/api/iscsi/luns/disk", "DELETE", token)
                return status, body["error"]

            def in_background(verb, count, call):
                holds[verb].touch()
                started.write_text("")
                threads = [threading.Thread(target=call) for _ in range(count)]
                for thread in threads:
                    thread.start()
                deadline = time.monotonic() + 10
                while started.read_text().split().count(verb) < count:
                    self.assertLess(time.monotonic(), deadline, "the helper did not start")
                    time.sleep(0.02)
                return threads

            def release(verb, threads):
                holds[verb].unlink()
                for thread in threads:
                    thread.join()

            token = confirm()
            slow = in_background("list", 2, lambda: server.request("/api/iscsi/luns"))
            try:
                self.assertEqual(delete(token), (503, "busy"))
                self.assertEqual(delete(token), (503, "busy"))
                self.assertEqual(delete({"confirm_token": "0" * 32}), (403, "confirm_required"))
            finally:
                release("list", slow)

            # The retry runs, and while it does the same token starts no second delete.
            results = []
            first = in_background("delete", 1, lambda: results.append(delete(token)))
            try:
                self.assertEqual(delete(token), (403, "confirm_required"))
            finally:
                release("delete", first)
            self.assertEqual(results, [(404, "not_found")])
            self.assertEqual(delete(token), (403, "confirm_required"))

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
                             "configured")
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
        self.iscsi_bundle()

        with ServerFixture(extra_env=self.env) as server:
            # The same path without the expected mounted filesystem is unavailable, not usable fallback.
            write_mounts([])
            before = len(log.read_text().splitlines()) if log.exists() else 0
            rescue = self.json_request(server, "/api/netdisk/status")[1]["rescue"]
            self.assertEqual(rescue["prerequisite"], "backing")
            self.assertNotIn("daemonRunning", rescue)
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
