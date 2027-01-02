"""Host-side netboot API integration tests; run after `make` on Linux."""

import hashlib
import importlib.util
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import re
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

from server_fixture import NETBOOT_HOST, ServerFixture


BOOT_ASSET_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "boot_asset_server.py"
spec = importlib.util.spec_from_file_location("boot_asset_server", BOOT_ASSET_SCRIPT)
boot_assets = importlib.util.module_from_spec(spec)
spec.loader.exec_module(boot_assets)


class NetbootApiTest(unittest.TestCase):
    def setUp(self):
        self.server = ServerFixture()
        self.addCleanup(self.server.stop)
        self.server.start()
        self.root = self.server.root
        self.images = self.server.images
        self.work = self.server.work
        self.local_bytes = b"local image contents" * 128
        (self.images / "local.img").write_bytes(self.local_bytes)
        self.remote = self.server.remote
        (self.remote / "remote.iso").write_bytes(b"remote image contents" * 128)
        (self.remote / "large.iso").write_bytes(b"x" * (1024 * 1024 + 1))
        self.source_port = self.server.source_port
        self.port = self.server.port
        self.base = self.server.base

    def request(self, path, method="GET", data=None, headers=None):
        return self.server.request(path, method, data, headers)

    def wait_for_job(self, job_id):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            status, _, body = self.request(f"/api/boot-images/import/{job_id}")
            self.assertEqual(status, 200)
            job = json.loads(body)["job"]
            if job["status"] in ("completed", "failed"):
                return job
            time.sleep(0.05)
        self.fail("Download job did not finish within 10 seconds")

    def test_sources_selection_and_range(self):
        status, _, body = self.request("/api/boot-images/import", "POST", {
            "source": "local", "filename": "local.img", "name": "Local disk"
        })
        self.assertEqual(status, 201)
        local = json.loads(body)["image"]

        status, _, body = self.request("/api/boot/select", "POST", {"id": local["id"]})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["current"]["id"], local["id"])
        _, _, menu = self.request("/boot/menu.ipxe")
        self.assertIn(b"sanboot", menu)
        self.assertIn(b"local.img", menu)
        self.assertIn(f"choose --default {local['id']} ".encode(), menu)
        self.assertIn(b"item boot_local Boot from the local disk", menu)

        status, _, body = self.request("/boot-images/local.img", headers={"Range": "bytes=0-15"})
        self.assertEqual(status, 206)
        self.assertEqual(body, self.local_bytes[:16])

        _, _, body = self.request("/api/boot-images/upload/start", "POST", {
            "filename": "uploaded.img", "name": "Uploaded disk", "size": 6
        })
        upload_id = json.loads(body)["uploadId"]
        for offset, chunk in ((0, b"abc"), (3, b"def")):
            status, _, body = self.request(
                f"/api/boot-images/upload/chunk?uploadId={upload_id}&offset={offset}",
                "POST", chunk, {"Content-Type": "application/octet-stream"}
            )
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["received"], offset + len(chunk))
        status, _, body = self.request("/api/boot-images/upload/complete", "POST", {"uploadId": upload_id})
        self.assertEqual(status, 201)
        uploaded = json.loads(body)["image"]
        self.assertEqual(uploaded["filename"], "uploaded.img")
        self.assertEqual((self.images / uploaded["filename"]).read_bytes(), b"abcdef")

        status, _, body = self.request("/api/boot-images/import", "POST", {
            "source": "iscsi", "name": "LAN drive",
            "target": "iscsi:192.168.66.20:::1:iqn.2026-10.example:bootdisk"
        })
        self.assertEqual(status, 201)
        iscsi = json.loads(body)["image"]
        self.request("/api/boot/select", "POST", {"id": iscsi["id"]})
        _, _, menu = self.request("/boot/menu.ipxe")
        self.assertIn(iscsi["iscsiTarget"].encode(), menu)

        status, _, body = self.request("/api/boot-images/import", "POST", {
            "source": "url", "name": "Online disk", "url": f"http://127.0.0.1:{self.source_port}/remote.iso"
        })
        self.assertEqual(status, 202)
        job_id = json.loads(body)["job"]["id"]
        job = self.wait_for_job(job_id)
        self.assertEqual(job["status"], "completed", job.get("error"))
        self.assertEqual((self.images / job["image"]["filename"]).read_bytes(), (self.remote / "remote.iso").read_bytes())

        _, _, body = self.request("/api/boot-images")
        sources = {image["source"] for image in json.loads(body)["images"]}
        self.assertEqual(sources, {"local", "upload", "iscsi", "url"})

        # The selected target and catalog must survive a web-service restart.
        self.server.restart()
        _, _, body = self.request("/api/boot/current")
        self.assertEqual(json.loads(body)["image"]["id"], iscsi["id"])
        _, _, body = self.request("/api/boot-images")
        self.assertEqual(len(json.loads(body)["images"]), 4)

    def test_url_import_refuses_link_local_and_unspecified_hosts(self):
        """Cloud metadata endpoints (169.254.169.254 et al.) must not be reachable through image import."""
        blocked = [
            "http://169.254.169.254/latest/meta-data",
            "https://169.254.1.1/image.iso",
            "http://0.0.0.0/image.iso",
            "http://2851995648/latest/meta-data",   # decimal integer encoding of 169.254.169.254
            "http://[fe80::1]/image.iso",
            "http://[::]/image.iso",
            "http://[::ffff:169.254.169.254]/latest/meta-data",
        ]
        for url in blocked:
            with self.subTest(url=url):
                status, _, body = self.request("/api/boot-images/import", "POST", {
                    "source": "url", "name": "Probe", "url": url
                })
                self.assertEqual(status, 400, body)

        # Loopback and private LAN sources remain legitimate in this homelab product.
        status, _, body = self.request("/api/boot-images/import", "POST", {
            "source": "url", "name": "Online disk", "url": f"http://127.0.0.1:{self.source_port}/remote.iso"
        })
        self.assertEqual(status, 202, body)
        job = self.wait_for_job(json.loads(body)["job"]["id"])
        self.assertEqual(job["status"], "completed", job.get("error"))

    def test_selection_audit_stops_before_anonymous_firmware_fetch(self):
        """Authenticated default selection, an anonymous firmware fetch, and actual boot are separate."""
        password = "boot01-selection-password"
        salt = b"boot01-selection-salt"
        digest = hashlib.sha256(salt + password.encode()).hexdigest()
        encoded = f"sha256${salt.hex()}${digest}"
        with tempfile.TemporaryDirectory(prefix="boot01-auth-") as directory:
            conf = Path(directory) / "auth.conf"
            conf.write_text(f"operator:{encoded}:operator\n")
            conf.chmod(0o600)
            env = {"KVM_AUTH_DISABLED": "0", "KVM_AUTH_CONF": str(conf), "KVM_COOKIE_SECURE": "0"}
            with ServerFixture(extra_env=env) as server:
                status, headers, body = server.request("/api/auth/login", "POST", {
                    "username": "operator", "password": password
                })
                self.assertEqual(status, 200, body)
                cookie = headers["Set-Cookie"].split(";", 1)[0]
                session = {"Cookie": cookie}

                alpha_bytes = b"alpha boot image" * 32
                beta_bytes = b"beta boot image" * 32
                (server.images / "same-name.img").write_bytes(alpha_bytes)
                (server.images / "beta.img").write_bytes(beta_bytes)

                def import_local(filename, name):
                    status, _, body = server.request("/api/boot-images/import", "POST", {
                        "source": "local", "filename": filename, "name": name
                    }, session)
                    self.assertEqual(status, 201, body)
                    return json.loads(body)["image"]

                alpha = import_local("same-name.img", "Alpha boot")
                beta = import_local("beta.img", "Beta boot")
                self.assertNotEqual(alpha["id"], beta["id"])

                def select(image):
                    status, _, body = server.request("/api/boot/select", "POST", {"id": image["id"]}, session)
                    self.assertEqual(status, 200, body)

                def audit_records():
                    path = server.root / "audit.jsonl"
                    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]

                select(alpha)
                select(beta)
                mutation_events = [event for event in audit_records() if event["action"] == "netboot_request"]
                self.assertEqual([event["target"] for event in mutation_events],
                                 ["/api/boot-images/import", "/api/boot-images/import",
                                  "/api/boot/select", "/api/boot/select"])
                for event in mutation_events:
                    self.assertEqual((event["user"], event["via"], event["result"]),
                                     ("operator", "api", "submitted"))

                # `submitted` is request receipt, not route outcome: this 404 produces the same
                # result word as the successful selection above. The catalog and generated menu,
                # not that audit result, are the evidence of which default actually changed.
                before_invalid = len(audit_records())
                status, _, body = server.request("/api/boot/select", "POST", {"id": "missing"}, session)
                self.assertEqual(status, 404, body)
                invalid_events = audit_records()[before_invalid:]
                self.assertEqual(len(invalid_events), 1)
                self.assertEqual((invalid_events[0]["user"], invalid_events[0]["action"],
                                  invalid_events[0]["target"], invalid_events[0]["result"]),
                                 ("operator", "netboot_request", "/api/boot/select", "submitted"))

                menu_path = server.root / "http" / "boot" / "menu.ipxe"
                menu = menu_path.read_bytes()
                self.assertIn(f"choose --default {beta['id']} ".encode(), menu)
                self.assertIn(b"sanboot http://${boot-server}/boot-images/beta.img", menu)

                # A USB media file may reuse the filename without entering the netboot catalog or
                # changing the bytes the boot asset surface serves. The namespaces stay separate.
                usb_dir = server.work / "uploads"
                usb_dir.mkdir(exist_ok=True)
                (usb_dir / "same-name.img").write_bytes(b"usb media, not the boot image")
                status, _, body = server.request("/api/files", headers=session)
                self.assertEqual(status, 200)
                self.assertIn("same-name.img", json.loads(body))
                images = json.loads(server.request("/api/boot-images", headers=session)[2])["images"]
                alpha_entry = next(image for image in images if image["id"] == alpha["id"])
                self.assertEqual(alpha_entry["size"], len(alpha_bytes))

                # The real firmware surface is the dedicated asset server, not the authenticated
                # control API. Give it the generated menu and fetch it twice with no cookie.
                asset_server = ThreadingHTTPServer(
                    ("127.0.0.1", 0), boot_assets.make_handler(server.images, menu_path))
                asset_thread = threading.Thread(target=asset_server.serve_forever, daemon=True)
                asset_thread.start()
                before_firmware_fetch = audit_records()
                try:
                    asset_base = f"http://127.0.0.1:{asset_server.server_port}"
                    for _ in range(2):
                        with urllib.request.urlopen(asset_base + "/boot/menu.ipxe", timeout=3) as response:
                            self.assertEqual(response.status, 200)
                            anonymous_menu = response.read()
                        self.assertIn(f"choose --default {beta['id']} ".encode(), anonymous_menu)
                        self.assertIn(b"/boot-images/beta.img", anonymous_menu)
                    with urllib.request.urlopen(asset_base + "/boot-images/same-name.img", timeout=3) as response:
                        self.assertEqual(response.status, 200)
                        self.assertEqual(response.read(), alpha_bytes)
                finally:
                    asset_server.shutdown()
                    asset_server.server_close()
                    asset_thread.join(timeout=3)

                # The anonymous fetches add no audit record at all. In particular they cannot
                # create an authenticated selection event or inherit the operator's identity.
                self.assertEqual(audit_records(), before_firmware_fetch)
                # Nothing in this trace observes the firmware executing the menu or the image
                # booting. That requires independent target-side evidence.

    def test_rejects_unsafe_sources_and_keeps_catalog_unchanged(self):
        (self.images / "empty.img").touch()
        (self.images / "link.img").symlink_to(self.remote / "remote.iso")
        invalid_imports = [
            ({"source": "local", "filename": "../local.img", "name": "Traversal"}, 400),
            ({"source": "local", "filename": "link.img", "name": "Symlink"}, 404),
            ({"source": "local", "filename": "empty.img", "name": "Empty"}, 404),
            ({"source": "url", "url": "file:///etc/passwd", "name": "File URL"}, 400),
            ({"source": "url", "url": "http://user:secret@example.com/disk.img", "name": "Credentials"}, 400),
            ({"source": "iscsi", "target": "iscsi:host:::1:iqn.name\ngoto shell", "name": "Injected script"}, 400),
            ({"source": "iscsi", "target": "iscsi:host:::1:iqn.name", "name": "Bad\nname"}, 400),
        ]
        for payload, expected in invalid_imports:
            with self.subTest(payload=payload):
                status, _, _ = self.request("/api/boot-images/import", "POST", payload)
                self.assertEqual(status, expected)

        status, _, _ = self.request("/api/boot/select", "POST", {"id": "does-not-exist"})
        self.assertEqual(status, 404)
        status, _, _ = self.request("/api/boot-images/import", "GET")
        self.assertEqual(status, 405)
        _, _, body = self.request("/api/boot-images")
        self.assertEqual(json.loads(body)["images"], [])
        _, _, body = self.request("/api/boot/current")
        self.assertIsNone(json.loads(body)["image"])
        _, _, menu = self.request("/boot/menu.ipxe")
        self.assertNotIn(b"sanboot http", menu)

    def test_netboot_status_and_api_method_contract(self):
        status, _, body = self.request("/api/netboot")
        self.assertEqual(status, 200)
        netboot = json.loads(body)
        self.assertTrue(netboot["enabled"])
        self.assertEqual(netboot["status"], "enabled")
        self.assertEqual(netboot["host"], NETBOOT_HOST)
        self.assertEqual(netboot["menuUrl"], f"http://{NETBOOT_HOST}/boot/menu.ipxe")
        self.assertEqual(netboot["imageCount"], 0)
        self.assertIsNone(netboot["current"])

        status, _, body = self.request("/api/netdisk/status")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["nfs"]["status"], "not_configured")
        self.assertEqual(self.request("/api/netdisk/status", "POST")[0], 405)

        method_cases = [
            ("/api/netboot", "POST"),
            ("/api/boot-images", "POST"),
            ("/api/boot-images/import", "GET"),
            ("/api/boot-images/import", "DELETE"),
            ("/api/boot-images/import/00000000000000000000000000000000", "POST"),
            ("/api/boot-images/upload/start", "GET"),
            ("/api/boot-images/upload/chunk?uploadId=00000000000000000000000000000000&offset=0", "GET"),
            ("/api/boot-images/upload/complete", "GET"),
            ("/api/boot/select", "GET"),
            ("/api/boot/current", "POST"),
        ]
        for path, method in method_cases:
            with self.subTest(path=path, method=method):
                status, _, body = self.request(path, method)
                self.assertEqual(status, 405, body)

    def test_netdisk_status_reports_files_without_claiming_target_persistence(self):
        bundle = self.root / "rescue"
        (bundle / "repository/x86_64").mkdir(parents=True)
        for name in ("boot.ipxe", "vmlinuz-lts", "initramfs-lts", "modloop-lts",
                     "repository/x86_64/APKINDEX.tar.gz"):
            (bundle / name).write_bytes(b"verified fixture")
        exports = self.root / "kvm-rescue.exports"
        self.server.env.update({"NETBOOT_RESCUE_ROOT": str(bundle),
                                "NETBOOT_NFS_EXPORTS_FILE": str(exports)})
        self.server.restart()
        _, _, body = self.request("/api/netdisk/status")
        self.assertEqual(json.loads(body)["nfs"]["status"], "incomplete")
        exports.write_text("/srv/kvm-rescue 192.168.66.50/32(rw,all_squash)\n")
        _, _, body = self.request("/api/netdisk/status")
        nfs = json.loads(body)["nfs"]
        self.assertEqual(nfs["status"], "ready_for_validation")
        self.assertTrue(nfs["bundlePresent"])
        self.assertTrue(nfs["exportConfigured"])
        self.assertFalse(nfs["targetMountVerified"])
        self.assertFalse(nfs["persistenceVerified"])

    def test_malformed_json_and_invalid_fields_do_not_mutate_state(self):
        malformed_bodies = (b"", b"{", b"[]", b"null", b"\"text\"")
        for body in malformed_bodies:
            with self.subTest(endpoint="import", body=body):
                status, _, _ = self.request("/api/boot-images/import", "POST", body)
                self.assertEqual(status, 400)
            with self.subTest(endpoint="upload-start", body=body):
                status, _, _ = self.request("/api/boot-images/upload/start", "POST", body)
                self.assertEqual(status, 400)
            with self.subTest(endpoint="select", body=body):
                expected = 400 if not body else 404
                status, _, _ = self.request("/api/boot/select", "POST", body)
                self.assertEqual(status, expected)

        invalid_uploads = [
            {},
            {"filename": 7, "name": "Bad filename", "size": 1},
            {"filename": "disk.img", "name": "Bad size", "size": "1"},
            {"filename": "disk.img", "name": "Zero size", "size": 0},
            {"filename": "disk.img", "name": "Fractional size", "size": 1.5},
            {"filename": "disk.img", "name": "Too large", "size": 1024 * 1024 + 1},
            {"filename": "disk.img", "name": "x" * 121, "size": 1},
            {"filename": "disk.img", "name": "bad\nname", "size": 1},
        ]
        for payload in invalid_uploads:
            with self.subTest(payload=payload):
                status, _, _ = self.request("/api/boot-images/upload/start", "POST", payload)
                self.assertEqual(status, 400)

        for payload in (
            {},
            {"uploadId": "not-an-id"},
            {"uploadId": 3},
        ):
            with self.subTest(endpoint="upload-complete", payload=payload):
                status, _, _ = self.request("/api/boot-images/upload/complete", "POST", payload)
                self.assertEqual(status, 400)

        status, _, _ = self.request("/api/boot-images/upload/chunk", "POST", b"abc")
        self.assertEqual(status, 400)  # Required query parameters are absent.
        status, _, _ = self.request(
            "/api/boot-images/upload/chunk?uploadId=00000000000000000000000000000000&offset=zero",
            "POST", b"abc",
        )
        self.assertEqual(status, 400)
        status, _, _ = self.request(
            "/api/boot-images/upload/chunk?uploadId=00000000000000000000000000000000&offset=0",
            "POST", b"abc",
        )
        self.assertEqual(status, 404)

        # Small JSON APIs reject bodies above the declared 64 KiB envelope.
        oversized = b" " * (64 * 1024 + 1)
        for path in ("/api/boot-images/import", "/api/boot-images/upload/start", "/api/boot/select"):
            with self.subTest(path=path):
                status, _, _ = self.request(path, "POST", oversized)
                self.assertEqual(status, 413)

        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall((
                "POST /api/boot-images/import HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{self.port}\r\n"
                "Content-Type: application/json\r\n"
                "Transfer-Encoding: chunked\r\n\r\n"
            ).encode())
            response = sock.recv(4096)
        self.assertIn(b" 413 ", response)

        _, _, body = self.request("/api/boot-images")
        self.assertEqual(json.loads(body)["images"], [])
        local_files = json.loads(body)["localFiles"]
        self.assertEqual(local_files, [{"filename": "local.img", "size": len(self.local_bytes)}])
        self.assertEqual((self.images / "local.img").read_bytes(), self.local_bytes)
        _, _, body = self.request("/api/boot/current")
        self.assertIsNone(json.loads(body)["image"])

    def test_image_http_get_head_ranges_and_path_safety(self):
        status, _, body = self.request("/api/boot-images/import", "POST", {
            "source": "local", "filename": "local.img", "name": "Local disk"
        })
        self.assertEqual(status, 201)
        image = json.loads(body)["image"]
        image_path = image["url"]

        status, headers, body = self.request(image_path)
        self.assertEqual(status, 200)
        self.assertEqual(body, self.local_bytes)
        self.assertEqual(headers.get("Accept-Ranges"), "bytes")
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertEqual(headers.get("Content-Type", "").split(";")[0], "application/octet-stream")

        status, headers, body = self.request(image_path, headers={"Range": "bytes=0-15"})
        self.assertEqual(status, 206)
        self.assertEqual(body, self.local_bytes[:16])
        self.assertEqual(headers.get("Content-Range"), f"bytes 0-15/{len(self.local_bytes)}")

        status, headers, body = self.request(image_path, method="HEAD")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"")
        self.assertEqual(headers.get("Content-Length"), str(len(self.local_bytes)))

        # A validly registered symlink and traversal path must never be served.
        (self.images / "link.img").symlink_to(self.remote / "remote.iso")
        for path in ("/boot-images/link.img", "/boot-images/%2e%2e%2fremote.iso"):
            with self.subTest(path=path):
                status, _, _ = self.request(path)
                self.assertEqual(status, 404)
        status, _, _ = self.request(image_path, method="POST", data=b"ignored")
        self.assertEqual(status, 405)

    def test_disabled_netboot_reports_configuration_without_enabling_it(self):
        # NETBOOT_ENABLED explicitly overrides the legacy ENABLE value.
        server = ServerFixture(enabled=True, extra_env={"NETBOOT_ENABLED": "0"})
        self.addCleanup(server.stop)
        server.start()
        status, _, body = server.request("/api/netboot")
        self.assertEqual(status, 200)
        netboot = json.loads(body)
        self.assertFalse(netboot["enabled"])
        self.assertEqual(netboot["status"], "disabled")

        # API routes remain queryable while the separate service is disabled.
        status, _, body = server.request("/api/boot-images")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["images"], [])
        status, _, body = server.request("/boot/menu.ipxe")
        self.assertEqual(status, 200)
        self.assertIn(b"No netboot images", body)
        # With nothing to offer, a target that tries the network first goes on to its own disk.
        self.assertIn(b"goto boot_local", body)
        self.assertIn(b":boot_local\n", body)
        self.assertNotIn(b"choose", body)

    def test_restart_clears_stale_uploads_and_unavailable_selection(self):
        status, _, body = self.request("/api/boot-images/import", "POST", {
            "source": "local", "filename": "local.img", "name": "Local disk"
        })
        self.assertEqual(status, 201)
        image = json.loads(body)["image"]
        self.assertEqual(self.request("/api/boot/select", "POST", {"id": image["id"]})[0], 200)

        status, _, body = self.request("/api/boot-images/upload/start", "POST", {
            "filename": "unfinished.img", "size": 6
        })
        self.assertEqual(status, 201)
        upload_id = json.loads(body)["uploadId"]
        self.assertEqual(len(list(self.images.glob(".boot-upload-*.part"))), 1)

        (self.images / "local.img").unlink()
        self.server.restart()

        self.assertEqual(list(self.images.glob(".boot-upload-*.part")), [])
        self.assertEqual(self.request(
            "/api/boot-images/upload/complete", "POST", {"uploadId": upload_id}
        )[0], 404)
        _, _, body = self.request("/api/boot/current")
        self.assertIsNone(json.loads(body)["image"])
        _, _, body = self.request("/api/boot-images")
        images = json.loads(body)["images"]
        self.assertEqual(len(images), 1)
        self.assertEqual(images[0]["id"], image["id"])
        self.assertFalse(images[0]["available"])
        _, _, menu = self.request("/boot/menu.ipxe")
        self.assertNotIn(image["id"].encode(), menu)

        # The dropped selection is saved, so it stays dropped when the image comes back.
        (self.images / "local.img").write_bytes(self.local_bytes)
        self.server.restart()
        _, _, body = self.request("/api/boot-images")
        self.assertTrue(json.loads(body)["images"][0]["available"])
        _, _, body = self.request("/api/boot/current")
        self.assertIsNone(json.loads(body)["image"])

    def test_damaged_catalog_survives_restart_unchanged(self):
        catalog = self.images / ".boot-catalog.json"
        menu = self.root / "http" / "boot" / "menu.ipxe"
        # A first start (no file) creates an empty catalog.
        self.assertEqual(json.loads(catalog.read_bytes()), {"images": [], "currentId": ""})

        status, _, body = self.request("/api/boot-images/import", "POST", {
            "source": "local", "filename": "local.img", "name": "Local disk"})
        self.assertEqual(status, 201, body)
        local = json.loads(body)["image"]
        status, _, body = self.request("/api/boot-images/import", "POST", {
            "source": "iscsi", "name": "LAN drive",
            "target": "iscsi:192.168.66.20:::1:iqn.2026-10.example:bootdisk"})
        self.assertEqual(status, 201, body)
        self.assertEqual(self.request("/api/boot/select", "POST", {"id": local["id"]})[0], 200)
        good, good_menu = catalog.read_bytes(), menu.read_bytes()
        self.assertIn(b"local.img", good_menu)

        def assert_kept_and_refused(error):
            # Startup says why it did not load the catalog, keeps the menu, and refuses every
            # catalog change without touching the menu or the image files.
            self.assertEqual(menu.read_bytes(), good_menu)
            status, _, body = self.request("/api/netboot")
            self.assertEqual(status, 200)
            netboot = json.loads(body)
            self.assertEqual(netboot["catalogStatus"], "degraded")
            self.assertIn(error, netboot["catalogError"])
            self.assertEqual(json.loads(self.request("/api/boot-images")[2])["catalogStatus"], "degraded")
            for path, method, data in (
                ("/api/boot/select", "POST", {"id": local["id"]}),
                ("/api/boot/clear", "POST", {}),
                ("/api/boot-images/import", "POST", {"source": "local", "filename": "local.img", "name": "Again"}),
                ("/api/boot-images/upload/start", "POST", {"filename": "new.img", "size": 6}),
                (f"/api/boot-images/{local['id']}", "DELETE", None),
            ):
                self.assertEqual(self.request(path, method, data)[0], 503, f"{method} {path}")
            self.assertEqual(menu.read_bytes(), good_menu)
            self.assertEqual((self.images / "local.img").read_bytes(), self.local_bytes)

        bad_record = json.loads(good)
        bad_record["images"].append({**bad_record["images"][1], "id": "Not a valid id"})
        damaged_files = {
            "empty": (b"", "the file is empty"),
            "truncated": (good[: len(good) // 2], "not valid JSON"),
            "not a catalog": (b"[]\n", "not a boot catalog"),
            "one bad record": ((json.dumps(bad_record, separators=(",", ":")) + "\n").encode(),
                               "image record 3 is not a valid boot image"),
        }
        for label, (damaged, error) in damaged_files.items():
            with self.subTest(label):
                # kvm-web writes the catalog only on changes, so the file can be replaced while it runs.
                catalog.write_bytes(damaged)
                self.server.restart()
                self.assertEqual(catalog.read_bytes(), damaged)
                assert_kept_and_refused(error)
                self.assertEqual(catalog.read_bytes(), damaged)

        # A catalog that cannot be read is kept too. A directory fails to read even as root.
        catalog.unlink()
        catalog.mkdir()
        self.server.restart()
        self.assertTrue(catalog.is_dir())
        assert_kept_and_refused("could not be read")
        # With no menu to keep, startup writes one that lists no images.
        menu.unlink()
        self.server.restart()
        self.assertIn(b"No netboot images are registered", menu.read_bytes())
        catalog.rmdir()

        # Restoring the catalog (here hand-formatted) brings back the images and the selection.
        # Startup leaves a catalog it loaded, with a usable selection, exactly as it found it.
        restored = (json.dumps(json.loads(good), indent=2) + "\n").encode()
        catalog.write_bytes(restored)
        self.server.restart()
        self.assertEqual(catalog.read_bytes(), restored)
        self.assertEqual(menu.read_bytes(), good_menu)
        netboot = json.loads(self.request("/api/netboot")[2])
        self.assertEqual(netboot.get("catalogStatus"), "ok")
        self.assertNotIn("catalogError", netboot)
        self.assertEqual(json.loads(self.request("/api/boot/current")[2])["image"]["id"], local["id"])
        self.assertEqual(len(json.loads(self.request("/api/boot-images")[2])["images"]), 2)

    def test_every_record_the_api_stores_loads_after_a_restart(self):
        # Startup refuses a whole catalog over one record it cannot use, so every record the API
        # stores must pass the loader's checks. Each route gets inputs at the edges of those checks.
        (self.images / "second.img").write_bytes(b"second image" * 64)
        (self.images / "third.img").write_bytes(b"third image" * 64)
        long_extension = "a." + "b" * 200
        (self.remote / long_extension).write_bytes(b"long extension" * 64)

        def upload(filename, name=None):
            payload = {"filename": filename, "size": 6, **({} if name is None else {"name": name})}
            status, _, body = self.request("/api/boot-images/upload/start", "POST", payload)
            if status != 201:
                return status
            upload_id = json.loads(body)["uploadId"]
            status, _, _ = self.request(f"/api/boot-images/upload/chunk?uploadId={upload_id}&offset=0", "POST",
                                        b"abcdef", {"Content-Type": "application/octet-stream"})
            if status != 200:
                return status
            return self.request("/api/boot-images/upload/complete", "POST", {"uploadId": upload_id})[0]

        def download(url):
            status, _, body = self.request("/api/boot-images/import", "POST", {"source": "url", "url": url})
            return self.wait_for_job(json.loads(body)["job"]["id"])["status"] if status == 202 else status

        quoted = 'Disk "quoted" \\ back/slash <tag> & co'.ljust(120, "x")
        for payload in (
            {"source": "local", "filename": "local.img", "name": quoted},
            {"source": "local", "filename": "second.img", "name": "Ubuntu 24.04 — résumé ✓"},
            {"source": "local", "filename": "third.img", "name": ""},
            {"source": "iscsi", "name": "shell", "target": "iscsi:192.168.66.20:::1:iqn.2026-10.example:a"},
            {"source": "iscsi", "name": "", "target": "iscsi:192.168.66.20:::1:iqn.2026-10.example:b"},
            {"source": "ipxe", "name": "failed", "url": "http://192.168.66.1/rescue/alpine/boot.ipxe"},
            {"source": "ipxe", "name": "é" * 60, "url": "https://boot.example/x-y_z/menu.ipxe"},
        ):
            with self.subTest(payload=payload):
                status, _, body = self.request("/api/boot-images/import", "POST", payload)
                self.assertEqual(status, 201, body)
        self.assertEqual(upload("My Disk (v2) ü.img"), 201)
        self.assertEqual(upload("n.img", "é" * 60), 201)
        self.assertEqual(download(f"http://127.0.0.1:{self.source_port}/remote.iso?token=abc#frag"), "completed")
        # These filenames reach the length limit. The API may refuse them, but a record it keeps
        # has to load like any other.
        upload("z" * 296 + ".iso")
        upload(long_extension)
        download(f"http://127.0.0.1:{self.source_port}/{long_extension}")

        catalog = self.images / ".boot-catalog.json"
        stored = catalog.read_bytes()
        ids = [image["id"] for image in json.loads(self.request("/api/boot-images")[2])["images"]]
        self.assertGreaterEqual(len(ids), 10)
        self.server.restart()
        netboot = json.loads(self.request("/api/netboot")[2])
        self.assertEqual(netboot["catalogStatus"], "ok", netboot.get("catalogError"))
        self.assertEqual([image["id"] for image in json.loads(self.request("/api/boot-images")[2])["images"]], ids)
        self.assertEqual(catalog.read_bytes(), stored)

    def test_imports_default_names_and_redact_query_tokens(self):
        status, _, body = self.request("/api/boot-images/upload/start", "POST", {
            "filename": "unnamed.img", "size": 1
        })
        self.assertEqual(status, 201)
        upload_id = json.loads(body)["uploadId"]
        status, _, _ = self.request(
            f"/api/boot-images/upload/chunk?uploadId={upload_id}&offset=0", "POST", b"x"
        )
        self.assertEqual(status, 200)
        status, _, body = self.request("/api/boot-images/upload/complete", "POST", {"uploadId": upload_id})
        self.assertEqual(status, 201)
        self.assertEqual(json.loads(body)["image"]["name"], "unnamed.img")

        (self.remote / "token.iso").write_bytes(b"private URL token" * 16)
        url = f"http://127.0.0.1:{self.source_port}/token.iso?token=secret-value"
        status, _, body = self.request("/api/boot-images/import", "POST", {
            "source": "url", "name": "Token protected", "url": url
        })
        self.assertEqual(status, 202)
        job = self.wait_for_job(json.loads(body)["job"]["id"])
        self.assertEqual(job["status"], "completed", job.get("error"))
        _, _, body = self.request("/api/boot-images")
        downloaded = next(image for image in json.loads(body)["images"] if image["name"] == "Token protected")
        self.assertEqual(downloaded["sourceUrl"], url.split("?", 1)[0])
        self.assertNotIn("secret-value", json.dumps(downloaded))

    def test_upload_requires_order_and_bounded_chunks(self):
        status, _, body = self.request("/api/boot-images/upload/start", "POST", {
            "filename": "bad.img", "name": "Too large", "size": 1024 * 1024 + 1
        })
        self.assertEqual(status, 400, body)

        status, _, body = self.request("/api/boot-images/upload/start", "POST", {
            "filename": "ordered.img", "name": "Ordered", "size": 6
        })
        self.assertEqual(status, 201)
        upload_id = json.loads(body)["uploadId"]
        chunk_url = f"/api/boot-images/upload/chunk?uploadId={upload_id}&offset="
        self.assertEqual(self.request(chunk_url + "1", "POST", b"abc")[0], 409)
        self.assertEqual(self.request("/api/boot-images/upload/complete", "POST", {"uploadId": upload_id})[0], 409)
        self.assertEqual(self.request(chunk_url + "0", "POST", b"abc")[0], 200)
        self.assertEqual(self.request(chunk_url + "0", "POST", b"abc")[0], 409)
        self.assertEqual(self.request(chunk_url + "3", "POST", b"defg")[0], 413)
        self.assertEqual(self.request(chunk_url + "3", "POST", b"def")[0], 200)
        status, _, body = self.request("/api/boot-images/upload/complete", "POST", {"uploadId": upload_id})
        self.assertEqual(status, 201)
        image = json.loads(body)["image"]
        self.assertEqual((self.images / image["filename"]).read_bytes(), b"abcdef")

        status, _, body = self.request("/api/boot-images/upload/start", "POST", {
            "filename": "bounded.img", "name": "Bounded", "size": 1024 * 1024
        })
        self.assertEqual(status, 201)
        second_id = json.loads(body)["uploadId"]
        # Send only headers: the server must reject the declared oversized
        # body before allocating space for it or waiting for the bytes.
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall((
                f"POST /api/boot-images/upload/chunk?uploadId={second_id}&offset=0 HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{self.port}\r\n"
                "Content-Type: application/octet-stream\r\n"
                "Content-Length: 1048577\r\n\r\n"
            ).encode())
            response = sock.recv(4096)
        self.assertIn(b" 413 ", response)
        _, _, body = self.request("/api/boot-images")
        self.assertEqual(len(json.loads(body)["images"]), 1)

    def test_idle_upload_sessions_give_way_when_every_slot_is_taken(self):
        def start(server):
            status, _, body = server.request("/api/boot-images/upload/start", "POST",
                                             {"filename": "slot.img", "size": 6})
            return status, json.loads(body).get("uploadId")

        def chunk(server, upload, offset):
            return server.request(f"/api/boot-images/upload/chunk?uploadId={upload}&offset={offset}",
                                  "POST", b"abc")[0]

        def partial(server, upload):
            return (server.images / f".boot-upload-{upload}.part").exists()

        # By default a session has to be idle for ten minutes.
        ids = [start(self.server)[1] for _ in range(4)]
        self.assertEqual(start(self.server)[0], 429)
        self.assertTrue(all(partial(self.server, upload) for upload in ids))

        with ServerFixture(extra_env={"KVM_NETBOOT_UPLOAD_EVICT_S": "3"}) as server:
            first, second, third, fourth = (start(server)[1] for _ in range(4))
            self.assertEqual(start(server)[0], 429)
            time.sleep(3.2)
            # The oldest session is still sending, so the next oldest makes room.
            self.assertEqual(chunk(server, first, 0), 200)
            self.assertEqual(start(server)[0], 201)
            self.assertEqual(chunk(server, second, 0), 404)
            self.assertEqual([partial(server, upload) for upload in (first, second, third, fourth)],
                             [True, False, True, True])
            self.assertEqual(chunk(server, first, 3), 200)

    def test_url_imports_register_without_anyone_polling_the_job(self):
        def start(name):
            return self.request("/api/boot-images/import", "POST", {
                "source": "url", "name": name, "url": f"http://127.0.0.1:{self.source_port}/remote.iso"})

        def wait_for_catalog(names):
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                images = json.loads(self.request("/api/boot-images")[2])["images"]
                if names <= {image["name"] for image in images}:
                    return images
                time.sleep(0.1)
            self.fail(f"{names} did not reach the catalog without polling the import job")

        for name in ("Unwatched 1", "Unwatched 2"):
            self.assertEqual(start(name)[0], 202)
        images = wait_for_catalog({"Unwatched 1", "Unwatched 2"})
        for image in images:
            self.assertEqual((self.images / image["filename"]).read_bytes(), (self.remote / "remote.iso").read_bytes())
        # Registered jobs no longer count against the two-download limit.
        status, _, body = start("Third")
        self.assertEqual(status, 202, body)

    def test_failed_online_imports_leave_no_catalog_entry(self):
        for filename in ("missing.iso", "large.iso"):
            with self.subTest(filename=filename):
                status, _, body = self.request("/api/boot-images/import", "POST", {
                    "source": "url", "name": filename,
                    "url": f"http://127.0.0.1:{self.source_port}/{filename}",
                })
                self.assertEqual(status, 202)
                job = self.wait_for_job(json.loads(body)["job"]["id"])
                self.assertEqual(job["status"], "failed", job)
                self.assertTrue(job.get("error"))
        _, _, body = self.request("/api/boot-images")
        self.assertEqual(json.loads(body)["images"], [])
        self.assertEqual(list(self.images.glob(".boot-download-*.part")), [])

    def test_a_file_belongs_to_one_catalog_entry(self):
        _, _, body = self.request("/api/boot-images/upload/start", "POST", {
            "filename": "shared.img", "name": "Uploaded", "size": 3})
        upload_id = json.loads(body)["uploadId"]
        self.assertEqual(self.request(
            f"/api/boot-images/upload/chunk?uploadId={upload_id}&offset=0", "POST", b"abc")[0], 200)
        _, _, body = self.request("/api/boot-images/upload/complete", "POST", {"uploadId": upload_id})
        uploaded = json.loads(body)["image"]
        status, _, body = self.request("/api/boot-images/import", "POST", {
            "source": "local", "filename": "local.img", "name": "Local disk"})
        self.assertEqual(status, 201, body)

        # Neither the uploaded file nor an already registered local file can be registered again.
        for filename in (uploaded["filename"], "local.img"):
            with self.subTest(filename=filename):
                status, _, body = self.request("/api/boot-images/import", "POST", {
                    "source": "local", "filename": filename, "name": "Second entry"})
                self.assertEqual((status, json.loads(body)["error"]),
                                 (409, "Another boot image already uses this file"))
        _, _, body = self.request("/api/boot-images")
        self.assertEqual(len(json.loads(body)["images"]), 2)

        # So deleting the upload removes its file without stranding another entry.
        self.assertEqual(self.request(f"/api/boot-images/{uploaded['id']}", "DELETE")[0], 200)
        self.assertFalse((self.images / uploaded["filename"]).exists())
        _, _, body = self.request("/api/boot-images")
        self.assertEqual([image["filename"] for image in json.loads(body)["images"]], ["local.img"])

    def test_delete_clears_selection_and_preserves_pi_owned_image(self):
        _, _, body = self.request("/api/boot-images/import", "POST", {
            "source": "local", "filename": "local.img", "name": "Pi-owned image"
        })
        local = json.loads(body)["image"]
        self.assertEqual(self.request("/api/boot/select", "POST", {"id": local["id"]})[0], 200)
        self.assertEqual(self.request(f"/api/boot-images/{local['id']}", "DELETE")[0], 200)
        self.assertTrue((self.images / "local.img").exists())
        _, _, body = self.request("/api/boot/current")
        self.assertIsNone(json.loads(body)["image"])

        _, _, body = self.request("/api/boot-images/upload/start", "POST", {
            "filename": "disposable.img", "name": "Disposable", "size": 3
        })
        upload_id = json.loads(body)["uploadId"]
        self.assertEqual(self.request(
            f"/api/boot-images/upload/chunk?uploadId={upload_id}&offset=0", "POST", b"abc"
        )[0], 200)
        _, _, body = self.request("/api/boot-images/upload/complete", "POST", {"uploadId": upload_id})
        uploaded = json.loads(body)["image"]
        self.assertTrue((self.images / uploaded["filename"]).exists())
        self.assertEqual(self.request(f"/api/boot-images/{uploaded['id']}", "DELETE")[0], 200)
        self.assertFalse((self.images / uploaded["filename"]).exists())
        self.assertEqual(self.request(f"/boot-images/{uploaded['filename']}")[0], 404)

    def test_ipxe_rescue_script_is_chained_and_survives_catalog_reload(self):
        script = "http://192.168.66.1/rescue/alpine/boot.ipxe"
        status, _, body = self.request("/api/boot-images/import", "POST", {
            "source": "ipxe", "name": "Alpine rescue", "url": script,
        })
        self.assertEqual(status, 201, body)
        image = json.loads(body)["image"]
        self.assertEqual(image["url"], script)
        self.assertTrue(image["available"])
        self.assertEqual(self.request("/api/boot/select", "POST", {"id": image["id"]})[0], 200)
        _, _, menu = self.request("/boot/menu.ipxe")
        self.assertIn(f"chain {script} || goto failed".encode(), menu)
        self.assertNotIn(f"sanboot {script}".encode(), menu)
        _, _, body = self.request("/api/boot-images")
        self.assertEqual([item["filename"] for item in json.loads(body)["localFiles"]], ["local.img"])
        self.server.restart()
        _, _, body = self.request("/api/boot/current")
        self.assertEqual(json.loads(body)["image"]["url"], script)

        for bad in ("http://host/boot.ipxe;reboot", "http://host/boot.ipxe\nreboot",
                    "http://user:pass@host/boot.ipxe", "http://host/boot.ipxe?token=x",
                    "file:///boot.ipxe", "http://host/disk.img"):
            with self.subTest(url=bad):
                self.assertEqual(self.request("/api/boot-images/import", "POST", {
                    "source": "ipxe", "name": "Unsafe", "url": bad,
                })[0], 400)

    def test_auto_http_host_follows_the_address_kvm_netboot_published(self):
        run = tempfile.TemporaryDirectory(prefix="kvm-netboot-run-")
        self.addCleanup(run.cleanup)
        published = Path(run.name) / "http-host"
        server = ServerFixture(extra_env={"NETBOOT_HTTP_HOST": "auto:8001", "NETBOOT_RUN_DIR": run.name})
        self.addCleanup(server.stop)
        server.start()
        menu = server.root / "http" / "boot" / "menu.ipxe"

        def netboot():
            status, _, body = server.request("/api/netboot")
            self.assertEqual(status, 200)
            return json.loads(body)

        def wait_for_menu(line):
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if menu.exists() and line in menu.read_text().splitlines():
                    return
                time.sleep(0.05)
            self.fail(f"The menu never had {line!r}")

        # kvm-web starts before kvm-netboot: no menu that names a wrong server, and the status says why.
        state = netboot()
        self.assertEqual(state["hostStatus"], "unresolved")
        self.assertIn("has not published", state["hostError"])
        self.assertNotIn("host", state)
        self.assertNotIn("menuUrl", state)
        (server.images / "local.img").write_bytes(b"disk")
        status, _, body = server.request("/api/boot-images/import", "POST", {
            "source": "local", "filename": "local.img", "name": "Local disk"})
        self.assertEqual(status, 201, body)
        # An iSCSI entry made with ADDR=auto names the hub, not an address (scripts/iscsi_luns.py).
        status, _, body = server.request("/api/boot-images/import", "POST", {
            "source": "iscsi", "name": "Hub LUN", "target": "iscsi:hub:::1:iqn.2026-12.hub:disk"})
        self.assertEqual(status, 201, body)
        self.assertFalse(menu.exists())

        # Each start of kvm-netboot publishes the current address; the menu follows within a poll.
        for address in ("100.69.0.120:8001", "100.69.0.122:8001"):
            with self.subTest(address=address):
                published.write_text(address + "\n")
                wait_for_menu(f"set boot-server {address}")
                self.assertIn("local.img", menu.read_text())
                lines = menu.read_text().splitlines()
                self.assertIn("set boot-host " + address.split(":")[0], lines)
                self.assertIn("sanboot iscsi:${boot-host}:::1:iqn.2026-12.hub:disk || goto failed", lines)
                state = netboot()
                self.assertEqual((state["hostStatus"], state["host"], state["menuUrl"]),
                                 ("ok", address, f"http://{address}/boot/menu.ipxe"))

        # Something that is not a host:port is reported and never reaches the menu.
        for text in ("100.69.0.122:8001;reboot\n", "100.69.0.122\n", "x" * 200):
            with self.subTest(text=text):
                published.write_text(text)
                state = netboot()
                self.assertEqual(state["hostStatus"], "unresolved")
                self.assertIn("does not hold a valid host:port", state["hostError"])
                self.assertIn("set boot-server 100.69.0.122:8001", menu.read_text().splitlines())
        published.unlink()
        self.assertEqual(netboot()["hostStatus"], "unresolved")

    def test_fixed_http_host_reports_ok(self):
        state = json.loads(self.request("/api/netboot")[2])
        self.assertEqual((state["hostStatus"], state["host"]), ("ok", NETBOOT_HOST))
        self.assertNotIn("hostError", state)

    def test_utility_recipe_ipxe_chains_and_missing_asset_gap(self):
        """Disposable flat-staged utility recipes verify menu chains, assets, guards, and current catalog gaps."""
        recipes = {
            "debian-live.ipxe": (
                "Debian Live (amd64 standard)",
                (
                    "#!ipxe\n"
                    "iseq ${platform} efi goto boot_live\n"
                    "iseq ${platform} pcbios goto boot_live\n"
                    "goto unsupported\n"
                    ":boot_live\n"
                    "initrd --name debian-live-initrd.img http://${boot-server}/boot-images/debian-live-initrd.img || goto failed\n"
                    "kernel http://${boot-server}/boot-images/debian-live-vmlinuz initrd=debian-live-initrd.img "
                    "boot=live components ip=dhcp BOOTIF=01-${netX/mac:hexhyp} "
                    "fetch=http://${boot-server}/boot-images/debian-live-filesystem.squashfs || goto failed\n"
                    "boot || goto failed\n"
                    ":unsupported\n"
                    "echo Unsupported firmware platform: ${platform}\n"
                    "goto shell\n"
                    ":failed\n"
                    "echo Debian Live boot failed\n"
                    "goto shell\n"
                    ":shell\n"
                    "shell\n"
                ),
                ("debian-live-vmlinuz", "debian-live-initrd.img", "debian-live-filesystem.squashfs"),
            ),
            "memtest86plus.ipxe": (
                "memtest86+ (x86_64)",
                (
                    "#!ipxe\n"
                    "iseq ${platform} efi goto boot_efi\n"
                    "iseq ${platform} pcbios goto boot_bios\n"
                    "goto unsupported\n"
                    ":boot_efi\n"
                    "chain http://${boot-server}/boot-images/mt86plus-x64.efi || goto failed\n"
                    "goto shell\n"
                    ":boot_bios\n"
                    "kernel http://${boot-server}/boot-images/mt86plus-x64.bin || goto failed\n"
                    "boot || goto failed\n"
                    ":unsupported\n"
                    "echo Unsupported firmware platform: ${platform}\n"
                    "goto shell\n"
                    ":failed\n"
                    "echo memtest86+ boot failed\n"
                    "goto shell\n"
                    ":shell\n"
                    "shell\n"
                ),
                ("mt86plus-x64.efi", "mt86plus-x64.bin"),
            ),
            "clonezilla-live.ipxe": (
                "Clonezilla Live (menu only)",
                (
                    "#!ipxe\n"
                    "iseq ${platform} efi goto boot_clonezilla\n"
                    "iseq ${platform} pcbios goto boot_clonezilla\n"
                    "goto unsupported\n"
                    ":boot_clonezilla\n"
                    "initrd --name clonezilla-initrd.img http://${boot-server}/boot-images/clonezilla-initrd.img || goto failed\n"
                    "kernel http://${boot-server}/boot-images/clonezilla-vmlinuz initrd=clonezilla-initrd.img "
                    "boot=live union=overlay username=user config components quiet noswap edd=on nomodeset nodmraid "
                    "ocs_live_run=ocs-live-general ocs_live_batch=no net.ifnames=0 nosplash noprompt ip=dhcp "
                    "BOOTIF=01-${netX/mac:hexhyp} "
                    "fetch=http://${boot-server}/boot-images/clonezilla-filesystem.squashfs || goto failed\n"
                    "boot || goto failed\n"
                    ":unsupported\n"
                    "echo Unsupported firmware platform: ${platform}\n"
                    "goto shell\n"
                    ":failed\n"
                    "echo Clonezilla Live boot failed\n"
                    "goto shell\n"
                    ":shell\n"
                    "shell\n"
                ),
                ("clonezilla-vmlinuz", "clonezilla-initrd.img", "clonezilla-filesystem.squashfs"),
            ),
        }

        for wrapper, (_, script, assets) in recipes.items():
            (self.images / wrapper).write_text(script, encoding="utf-8")
            for asset in assets:
                (self.images / asset).write_bytes(f"fixture:{asset}".encode())

        # Bare .efi / .bin cannot be registered as source=ipxe; source=local mis-emits sanboot instead of chain/kernel.
        for bare in ("mt86plus-x64.efi", "mt86plus-x64.bin"):
            with self.subTest(bare_ipxe_rejected=bare):
                status, _, _ = self.request("/api/boot-images/import", "POST", {
                    "source": "ipxe", "name": "Bare binary",
                    "url": f"http://{NETBOOT_HOST}/boot-images/{bare}",
                })
                self.assertEqual(status, 400)

        status, _, body = self.request("/api/boot-images/import", "POST", {
            "source": "local", "filename": "mt86plus-x64.efi", "name": "Wrong loader EFI",
        })
        self.assertEqual(status, 201, body)
        wrong_efi = json.loads(body)["image"]
        _, _, menu = self.request("/boot/menu.ipxe")
        self.assertIn(b"sanboot http://${boot-server}/boot-images/mt86plus-x64.efi || goto failed", menu)
        self.assertNotIn(b"chain http://${boot-server}/boot-images/mt86plus-x64.efi", menu)
        self.assertEqual(self.request(f"/api/boot-images/{wrong_efi['id']}", "DELETE")[0], 200)

        registered = {}
        for wrapper, (display_name, script, _) in recipes.items():
            wrapper_url = f"http://{NETBOOT_HOST}/boot-images/{wrapper}"
            status, _, body = self.request("/api/boot-images/import", "POST", {
                "source": "ipxe", "name": display_name, "url": wrapper_url,
            })
            self.assertEqual(status, 201, body)
            entry = json.loads(body)["image"]
            registered[wrapper] = entry
            self.assertTrue(entry["available"])
            self.assertEqual(entry["availability"], "unverified")
            self.assertEqual(self.request("/api/boot/select", "POST", {"id": entry["id"]})[0], 200)
            _, _, menu = self.request("/boot/menu.ipxe")
            self.assertIn(f"chain {wrapper_url} || goto failed".encode(), menu)
            self.assertNotIn(f"sanboot {wrapper_url}".encode(), menu)
            self.assertIn(f"choose --default {entry['id']} --timeout 5000 selected || goto shell".encode(), menu)
            self.assertIn(b"item boot_local Boot from the local disk\n", menu)
            self.assertIn(b":boot_local\niseq ${platform} pcbios && sanboot --no-describe --drive 0x80 ||\nexit\n", menu)
            self.assertIn(b":failed\necho Failed to boot the selected image.\ngoto shell\n", menu)
            self.assertIn("iseq ${platform} efi", script)
            self.assertIn("iseq ${platform} pcbios", script)
            self.assertIn("goto unsupported", script)
            self.assertIn(":unsupported\n", script)

        # Keep installer, Live OS, and utility intent distinct inside the wrapper recipes.
        self.assertIn("boot=live", recipes["debian-live.ipxe"][1])
        self.assertNotIn("debian-installer", recipes["debian-live.ipxe"][1])
        self.assertIn("ocs_live_run=ocs-live-general", recipes["clonezilla-live.ipxe"][1])
        self.assertIn("ocs_live_batch=no", recipes["clonezilla-live.ipxe"][1])
        self.assertNotIn("ocs-sr", recipes["clonezilla-live.ipxe"][1])

        # Flat-staged components leak into localFiles today (documented workaround caveat).
        local_files = {item["filename"] for item in json.loads(self.request("/api/boot-images")[2])["localFiles"]}
        for _, _, assets in recipes.values():
            for asset in assets:
                self.assertIn(asset, local_files)

        menu_path = self.root / "http" / "boot" / "menu.ipxe"
        asset_server = ThreadingHTTPServer(
            ("127.0.0.1", 0), boot_assets.make_handler(self.images, menu_path))
        asset_thread = threading.Thread(target=asset_server.serve_forever, daemon=True)
        asset_thread.start()
        try:
            asset_base = f"http://127.0.0.1:{asset_server.server_port}"
            for wrapper, (_, script, _) in recipes.items():
                with urllib.request.urlopen(f"{asset_base}/boot-images/{wrapper}", timeout=3) as response:
                    self.assertEqual(response.status, 200)
                    # Current boot_asset_server serves /boot-images/*.ipxe as octet-stream, not text/plain.
                    self.assertEqual(response.headers.get("Content-Type"), "application/octet-stream")
                refs = re.findall(r"http://\$\{boot-server\}/boot-images/([A-Za-z0-9._-]+)", script)
                self.assertTrue(refs, wrapper)
                for ref in refs:
                    with self.subTest(wrapper=wrapper, asset=ref):
                        with urllib.request.urlopen(f"{asset_base}/boot-images/{ref}", timeout=3) as response:
                            self.assertEqual(response.status, 200)
                            self.assertEqual(response.read(), f"fixture:{ref}".encode())

            # Deleting a referenced initrd produces 404 on the asset server, yet source=ipxe stays
            # available/unverified in the catalog until multi-asset manifest checks are implemented.
            (self.images / "debian-live-initrd.img").unlink()
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"{asset_base}/boot-images/debian-live-initrd.img", timeout=3)
            self.assertEqual(ctx.exception.code, 404)
            ctx.exception.close()

            images = json.loads(self.request("/api/boot-images")[2])["images"]
            debian_entry = next(item for item in images if item["id"] == registered["debian-live.ipxe"]["id"])
            self.assertTrue(debian_entry["available"])
            self.assertEqual(debian_entry["availability"], "unverified")
            _, _, menu = self.request("/boot/menu.ipxe")
            self.assertIn(debian_entry["id"].encode(), menu)
        finally:
            asset_server.shutdown()
            asset_server.server_close()
            asset_thread.join(timeout=3)

        # Removing all entries leaves an empty menu that escapes straight to the local disk.
        for entry in registered.values():
            self.assertEqual(self.request(f"/api/boot-images/{entry['id']}", "DELETE")[0], 200)
        _, _, menu = self.request("/boot/menu.ipxe")
        self.assertIn(b"goto boot_local\n", menu)
        self.assertNotIn(b"choose --default", menu)


if __name__ == "__main__":
    unittest.main()


class NetbootServiceGrantTest(unittest.TestCase):
    """The netboot-write service grant (#76): X-KVM-Netboot-Token authorizes exactly
    POST /api/boot/select and POST /api/boot/clear, nothing else, and a bad token on those
    paths never falls through to session auth."""

    def setUp(self):
        password = "grant-test-password"
        salt = b"grant-test-salt"
        digest = hashlib.sha256(salt + password.encode()).hexdigest()
        encoded = f"sha256${salt.hex()}${digest}"
        self.temp = tempfile.TemporaryDirectory(prefix="netboot-grant-")
        self.addCleanup(self.temp.cleanup)
        conf = Path(self.temp.name) / "auth.conf"
        conf.write_text(f"operator:{encoded}:operator\n")
        conf.chmod(0o600)
        env = {"KVM_AUTH_DISABLED": "0", "KVM_AUTH_CONF": str(conf), "KVM_COOKIE_SECURE": "0"}
        self.server = ServerFixture(extra_env=env)
        self.addCleanup(self.server.stop)
        self.server.start()
        status, headers, body = self.server.request("/api/auth/login", "POST", {
            "username": "operator", "password": password
        })
        self.assertEqual(status, 200, body)
        self.session = {"Cookie": headers["Set-Cookie"].split(";", 1)[0]}
        (self.server.images / "bench.img").write_bytes(b"bench image" * 32)
        status, _, body = self.server.request("/api/boot-images/import", "POST", {
            "source": "local", "filename": "bench.img", "name": "Bench"
        }, self.session)
        self.assertEqual(status, 201, body)
        self.image = json.loads(body)["image"]

    def token(self):
        path = self.server.root / "run" / "netboot.token"
        self.assertTrue(path.exists(), "kvm-web did not write the netboot service token")
        return path.read_text().strip()

    def select(self, image_id, headers):
        return self.server.request("/api/boot/select", "POST", {"id": image_id}, headers)

    def clear(self, headers):
        return self.server.request("/api/boot/clear", "POST", {}, headers)

    def current_id(self):
        status, _, body = self.server.request("/api/netboot", headers=self.session)
        self.assertEqual(status, 200)
        current = json.loads(body).get("current")
        return current.get("id") if isinstance(current, dict) else None

    def test_the_token_is_written_mode_0600_and_selects_without_a_session(self):
        token = self.token()
        path = self.server.root / "run" / "netboot.token"
        self.assertEqual(oct(path.stat().st_mode & 0o777), "0o600")
        grant = {"X-KVM-Netboot-Token": token}
        status, _, body = self.select(self.image["id"], grant)
        self.assertEqual(status, 200, body)
        self.assertEqual(self.current_id(), self.image["id"])
        # The audit names the credential, not "anonymous".
        audit = (self.server.root / "audit.jsonl").read_text()
        service_events = [json.loads(line) for line in audit.splitlines()
                          if "netboot_request" in line and "/api/boot/select" in line]
        self.assertTrue(any(event.get("user") == "netboot-service" for event in service_events),
                        service_events)

    def test_clear_restores_the_local_disk_default_without_a_session(self):
        grant = {"X-KVM-Netboot-Token": self.token()}
        status, _, _ = self.select(self.image["id"], grant)
        self.assertEqual(status, 200)
        _, _, menu = self.server.request("/boot/menu.ipxe", headers=self.session)
        self.assertIn(f"choose --default {self.image['id']} ".encode(), menu)
        status, _, body = self.clear(grant)
        self.assertEqual(status, 200, body)
        self.assertIsNone(self.current_id())
        _, _, menu = self.server.request("/boot/menu.ipxe", headers=self.session)
        self.assertIn(b"choose --default boot_local ", menu)
        # Clearing again is idempotent, not an error.
        status, _, _ = self.clear(grant)
        self.assertEqual(status, 200)

    def test_a_bad_token_is_rejected_and_never_falls_through_to_a_session(self):
        bad = {"X-KVM-Netboot-Token": "0" * 64}
        status, _, _ = self.select(self.image["id"], bad)
        self.assertEqual(status, 401)
        self.assertIsNone(self.current_id())
        # Even with a valid session cookie present, the explicit bad credential wins:
        # silently degrading to the session would hide a misconfigured service.
        both = {"X-KVM-Netboot-Token": "0" * 64, "Cookie": self.session["Cookie"]}
        status, _, _ = self.select(self.image["id"], both)
        self.assertEqual(status, 401)
        self.assertIsNone(self.current_id())
        # And on the clear path likewise.
        status, _, _ = self.clear(bad)
        self.assertEqual(status, 401)

    def test_forwarded_requests_are_refused_even_with_a_valid_token(self):
        """A session-bypassing write credential must not work through anything Caddy forwards:
        the forwarding headers themselves disqualify the request, token or not."""
        grant = {"X-KVM-Netboot-Token": self.token(), "X-Forwarded-For": "203.0.113.9"}
        status, _, _ = self.select(self.image["id"], grant)
        self.assertEqual(status, 401)
        self.assertIsNone(self.current_id())
        grant = {"X-KVM-Netboot-Token": self.token(), "Forwarded": "for=203.0.113.9"}
        status, _, _ = self.clear(grant)
        self.assertEqual(status, 401)

    def test_the_token_grants_nothing_else(self):
        grant = {"X-KVM-Netboot-Token": self.token()}
        # Not a read: GETs need a real credential.
        status, _, _ = self.server.request("/api/netboot", headers=grant)
        self.assertEqual(status, 401)
        # Not another write: imports still need a session.
        status, _, _ = self.server.request("/api/boot-images/import", "POST", {
            "source": "local", "filename": "bench.img", "name": "Other"
        }, grant)
        self.assertEqual(status, 401)
        # Not even a GET on the scoped paths themselves (they are POST-only anyway).
        status, _, _ = self.server.request("/api/boot/select", "GET", None, grant)
        self.assertEqual(status, 401)

    def test_sessions_keep_full_access_without_the_token(self):
        status, _, _ = self.select(self.image["id"], self.session)
        self.assertEqual(status, 200)
        self.assertEqual(self.current_id(), self.image["id"])
        status, _, _ = self.clear(self.session)
        self.assertEqual(status, 200)
        self.assertIsNone(self.current_id())

    def test_a_wrong_token_file_disables_the_grant_but_not_sessions(self):
        # KVM_NETBOOT_TOKEN_PATH=off means no grant exists at all: only sessions write.
        env = {"KVM_AUTH_DISABLED": "0", "KVM_AUTH_CONF": str(Path(self.temp.name) / "auth.conf"),
               "KVM_COOKIE_SECURE": "0", "KVM_NETBOOT_TOKEN_PATH": "off"}
        with ServerFixture(extra_env=env) as server:
            status, headers, body = server.request("/api/auth/login", "POST", {
                "username": "operator", "password": "grant-test-password"
            })
            self.assertEqual(status, 200, body)
            session = {"Cookie": headers["Set-Cookie"].split(";", 1)[0]}
            (server.images / "bench.img").write_bytes(b"bench image" * 32)
            status, _, body = server.request("/api/boot-images/import", "POST", {
                "source": "local", "filename": "bench.img", "name": "Bench"
            }, session)
            self.assertEqual(status, 201, body)
            image = json.loads(body)["image"]
            self.assertFalse((server.root / "run" / "netboot.token").exists())
            status, _, _ = server.request("/api/boot/select", "POST", {"id": image["id"]},
                                          {"X-KVM-Netboot-Token": "0" * 64})
            self.assertEqual(status, 401)
            status, _, _ = server.request("/api/boot/select", "POST", {"id": image["id"]}, session)
            self.assertEqual(status, 200)
