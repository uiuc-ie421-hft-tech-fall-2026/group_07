"""Isolated firmware HTTP surface; no Pi hardware or privileges required."""
import contextlib
import importlib.util
from http.server import ThreadingHTTPServer
import io
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
import urllib.request


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/boot_asset_server.py"
spec = importlib.util.spec_from_file_location("boot_asset_server", SCRIPT)
assets = importlib.util.module_from_spec(spec)
spec.loader.exec_module(assets)


class BootAssetServerTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="boot-http-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.images = self.root / "images"
        self.images.mkdir()
        (self.images / "disk.img").write_bytes(b"0123456789")
        self.menu = self.root / "menu.ipxe"
        self.menu.write_text("#!ipxe\nshell\n")
        self.rescue = self.root / "rescue"
        (self.rescue / "repository/x86_64").mkdir(parents=True)
        (self.rescue / "boot.ipxe").write_text("#!ipxe\nboot\n")
        (self.rescue / "repository/x86_64/APKINDEX.tar.gz").write_bytes(b"index")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), assets.make_handler(self.images, self.menu, self.rescue))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join, 3)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def request(self, path, method="GET", headers=None):
        request = urllib.request.Request(self.base + path, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as response:
            return response.code, response.headers, response.read()

    def test_serves_only_menu_and_regular_images_with_ranges(self):
        status, headers, body = self.request("/boot/menu.ipxe")
        self.assertEqual((status, body), (200, b"#!ipxe\nshell\n"))
        self.assertEqual(headers["Cache-Control"], "no-store")
        status, headers, body = self.request("/boot-images/disk.img", headers={"Range": "bytes=2-5"})
        self.assertEqual((status, body), (206, b"2345"))
        self.assertEqual(headers["Content-Range"], "bytes 2-5/10")
        self.assertEqual(self.request("/boot-images/disk.img", "HEAD")[2], b"")
        self.assertEqual(self.request("/boot-images/disk.img", headers={"Range": "bytes=-3"})[2], b"789")
        status, headers, _ = self.request("/boot-images/disk.img", headers={"Range": "bytes=99-"})
        self.assertEqual((status, headers["Content-Range"]), (416, "bytes */10"))
        self.assertEqual(self.request("/rescue/alpine/boot.ipxe")[2], b"#!ipxe\nboot\n")
        self.assertEqual(self.request("/rescue/alpine/repository/x86_64/APKINDEX.tar.gz")[2], b"index")

        for path in ("/api/boot-images", "/api/power", "/", "/boot-images/../menu.ipxe",
                     "/boot-images/%2e%2e%2fdisk.img", "/boot/menu.ipxe?token=x",
                     "/rescue/alpine/../boot.ipxe", "/rescue/alpine/%2e%2e/boot.ipxe"):
            with self.subTest(path=path):
                self.assertEqual(self.request(path)[0], 404)
        (self.images / "link.img").symlink_to(self.menu)
        self.assertEqual(self.request("/boot-images/link.img")[0], 404)
        (self.rescue / "linked").symlink_to(self.rescue / "repository", target_is_directory=True)
        self.assertEqual(self.request("/rescue/alpine/linked/x86_64/APKINDEX.tar.gz")[0], 404)

    def test_access_log_records_a_network_peer_not_a_user_identity(self):
        output = io.StringIO()
        with contextlib.redirect_stderr(output):
            self.assertEqual(self.request("/boot/menu.ipxe")[0], 200)
            self.assertEqual(self.request("/boot/menu.ipxe")[0], 200)

        lines = [line for line in output.getvalue().splitlines() if "GET /boot/menu.ipxe" in line]
        self.assertEqual(len(lines), 2)
        for line in lines:
            self.assertRegex(line, r"^127\.0\.0\.1 - - \[")
            self.assertIn('"GET /boot/menu.ipxe HTTP/1.1" 200 -', line)
            self.assertNotIn("operator", line)
            self.assertNotIn("admin", line)

    def test_config_requires_boot_address_and_disabled_mode(self):
        config = self.root / "netboot.conf"
        config.write_text("ENABLE=0\n")
        self.assertIsNone(assets.load_config(config))
        config.write_text(f"ENABLE=1\nADDR=127.0.0.1/8\nNETBOOT_HTTP_HOST=127.0.0.1:8001\n"
                          f"NETBOOT_IMAGE_ROOT={self.images}\nNETBOOT_MENU_PATH={self.menu}\n"
                          f"NETBOOT_RESCUE_ROOT={self.rescue}\n")
        self.assertEqual(assets.load_config(config)[:2], ("127.0.0.1", 8001))
        config.write_text(config.read_text().replace("127.0.0.1:8001", "127.0.0.2:8001"))
        with self.assertRaises(ValueError):
            assets.load_config(config)

    def test_auto_http_host_binds_the_address_kvm_netboot_published(self):
        config = self.root / "netboot.conf"
        run = self.root / "run"
        run.mkdir()
        published = run / "http-host"
        paths = (f"NETBOOT_IMAGE_ROOT={self.images}\nNETBOOT_MENU_PATH={self.menu}\n"
                 f"NETBOOT_RESCUE_ROOT={self.rescue}\n")
        config.write_text("ENABLE=1\nNETBOOT_MODE=proxy\nADDR=auto\nNETBOOT_HTTP_HOST=auto:8001\n" + paths)
        published.write_text("100.69.0.120:8001\n")
        self.assertEqual(assets.load_config(config, run, 0)[:2], ("100.69.0.120", 8001))
        # A fixed ADDR must still match what was published.
        config.write_text("ENABLE=1\nNETBOOT_MODE=proxy\nADDR=100.69.0.120/23\nNETBOOT_HTTP_HOST=auto\n" + paths)
        self.assertEqual(assets.load_config(config, run, 0)[:2], ("100.69.0.120", 8001))
        published.write_text("100.69.0.121:8001\n")
        with self.assertRaisesRegex(ValueError, "must use ADDR"):
            assets.load_config(config, run, 0)
        for text in ("", "100.69.0.120", "100.69.0.120:0", "100.69.0.120:http", "host.lan:8001",
                     "100.69.0.120:8001\nlog-queries"):
            with self.subTest(text=text):
                published.write_text(text)
                with self.assertRaisesRegex(ValueError, "does not hold"):
                    assets.load_config(config, run, 0)

        # It waits for kvm-netboot to publish the address, then gives up.
        published.unlink()
        with self.assertRaisesRegex(ValueError, "has not published"):
            assets.load_config(config, run, 0)
        timer = threading.Timer(0.3, published.write_text, ("100.69.0.120:8001\n",))
        timer.start()
        self.addCleanup(timer.cancel)
        self.assertEqual(assets.load_config(config, run, 5)[:2], ("100.69.0.120", 8001))

        config.write_text("ENABLE=1\nADDR=100.69.0.120/23\nNETBOOT_HTTP_HOST=auto\n" + paths)
        with self.assertRaisesRegex(ValueError, "only with NETBOOT_MODE=proxy"):
            assets.load_config(config, run, 0)


if __name__ == "__main__":
    unittest.main()
