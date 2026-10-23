"""Host-side netboot API integration tests; run after `make` on Linux."""

import functools
import http.server
import json
import os
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path


PROJECT = Path(__file__).resolve().parents[1]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class QuietFileHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_args):
        pass


class NetbootApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pikvm-netboot-test-")
        self.root = Path(self.temp.name)
        self.images = self.root / "images"
        self.images.mkdir()
        self.work = self.root / "work"
        self.work.mkdir()
        self.local_bytes = b"local image contents" * 128
        (self.images / "local.img").write_bytes(self.local_bytes)
        self.remote = self.root / "remote"
        self.remote.mkdir()
        (self.remote / "remote.iso").write_bytes(b"remote image contents" * 128)
        (self.remote / "large.iso").write_bytes(b"x" * (1024 * 1024 + 1))

        self.source_port = free_port()
        handler = functools.partial(QuietFileHandler, directory=str(self.remote))
        self.source_server = http.server.ThreadingHTTPServer(("127.0.0.1", self.source_port), handler)
        self.source_thread = threading.Thread(target=self.source_server.serve_forever, daemon=True)
        self.source_thread.start()

        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        env = os.environ.copy()
        env.update({
            "PORT": str(self.port),
            "ENABLE": "1",
            "NETBOOT_IMAGE_ROOT": str(self.images),
            "NETBOOT_MENU_PATH": str(self.root / "http" / "boot" / "menu.ipxe"),
            "NETBOOT_HTTP_HOST": f"127.0.0.1:{self.port}",
            "NETBOOT_MAX_IMAGE_BYTES": str(1024 * 1024),
        })
        self.env = env
        self.proc = subprocess.Popen(
            [str(PROJECT / "build" / "kvm-web")],
            cwd=self.work,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(100):
            if self.proc.poll() is not None:
                raise RuntimeError(f"kvm-web exited with {self.proc.returncode}")
            try:
                with urllib.request.urlopen(self.base + "/api/netboot", timeout=0.5) as response:
                    if response.status == 200:
                        break
            except (urllib.error.URLError, TimeoutError):
                time.sleep(0.1)
        else:
            raise RuntimeError("kvm-web did not become ready")

    def tearDown(self):
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)
        self.source_server.shutdown()
        self.source_server.server_close()
        self.temp.cleanup()

    def request(self, path, method="GET", data=None, headers=None):
        if isinstance(data, dict):
            data = json.dumps(data).encode()
            headers = {**(headers or {}), "Content-Type": "application/json"}
        req = urllib.request.Request(self.base + path, data=data, headers=headers or {}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as response:
                return response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as response:
            return response.code, dict(response.headers), response.read()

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
        self.proc.terminate()
        self.proc.wait(timeout=5)
        self.proc = subprocess.Popen(
            [str(PROJECT / "build" / "kvm-web")], cwd=self.work, env=self.env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        for _ in range(50):
            try:
                _, _, body = self.request("/api/boot/current")
                break
            except (urllib.error.URLError, TimeoutError):
                time.sleep(0.1)
        else:
            self.fail("kvm-web did not restart")
        self.assertEqual(json.loads(body)["image"]["id"], iscsi["id"])
        _, _, body = self.request("/api/boot-images")
        self.assertEqual(len(json.loads(body)["images"]), 4)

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
        self.assertNotIn(b"sanboot", menu)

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


if __name__ == "__main__":
    unittest.main()
