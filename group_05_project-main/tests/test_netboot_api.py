"""Host-side netboot API smoke test; run after `make` on Linux."""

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
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="pikvm-netboot-test-")
        cls.root = Path(cls.temp.name)
        cls.images = cls.root / "images"
        cls.images.mkdir()
        cls.work = cls.root / "work"
        cls.work.mkdir()
        cls.local_bytes = b"local image contents" * 128
        (cls.images / "local.img").write_bytes(cls.local_bytes)
        cls.remote = cls.root / "remote"
        cls.remote.mkdir()
        (cls.remote / "remote.iso").write_bytes(b"remote image contents" * 128)

        cls.source_port = free_port()
        handler = functools.partial(QuietFileHandler, directory=str(cls.remote))
        cls.source_server = http.server.ThreadingHTTPServer(("127.0.0.1", cls.source_port), handler)
        cls.source_thread = threading.Thread(target=cls.source_server.serve_forever, daemon=True)
        cls.source_thread.start()

        cls.port = free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = os.environ.copy()
        env.update({
            "PORT": str(cls.port),
            "ENABLE": "1",
            "NETBOOT_IMAGE_ROOT": str(cls.images),
            "NETBOOT_MENU_PATH": str(cls.root / "http" / "boot" / "menu.ipxe"),
            "NETBOOT_HTTP_HOST": f"127.0.0.1:{cls.port}",
        })
        cls.env = env
        cls.proc = subprocess.Popen(
            [str(PROJECT / "build" / "kvm-web")],
            cwd=cls.work,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(100):
            if cls.proc.poll() is not None:
                raise RuntimeError(f"kvm-web exited with {cls.proc.returncode}")
            try:
                with urllib.request.urlopen(cls.base + "/api/netboot", timeout=0.5) as response:
                    if response.status == 200:
                        break
            except (urllib.error.URLError, TimeoutError):
                time.sleep(0.1)
        else:
            raise RuntimeError("kvm-web did not become ready")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        try:
            cls.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.proc.kill()
            cls.proc.wait(timeout=5)
        cls.source_server.shutdown()
        cls.source_server.server_close()
        cls.temp.cleanup()

    def request(self, path, method="GET", data=None, headers=None):
        if isinstance(data, dict):
            data = json.dumps(data).encode()
            headers = {**(headers or {}), "Content-Type": "application/json"}
        req = urllib.request.Request(self.base + path, data=data, headers=headers or {}, method=method)
        with urllib.request.urlopen(req, timeout=5) as response:
            body = response.read()
            return response.status, dict(response.headers), body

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
        for _ in range(100):
            _, _, body = self.request(f"/api/boot-images/import/{job_id}")
            job = json.loads(body)["job"]
            if job["status"] in ("completed", "failed"):
                break
            time.sleep(0.1)
        self.assertEqual(job["status"], "completed", job.get("error"))
        self.assertEqual((self.images / job["image"]["filename"]).read_bytes(), (self.remote / "remote.iso").read_bytes())

        _, _, body = self.request("/api/boot-images")
        sources = {image["source"] for image in json.loads(body)["images"]}
        self.assertEqual(sources, {"local", "upload", "iscsi", "url"})

        # The selected target and catalog must survive a web-service restart.
        self.proc.terminate()
        self.proc.wait(timeout=5)
        type(self).proc = subprocess.Popen(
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


if __name__ == "__main__":
    unittest.main()
