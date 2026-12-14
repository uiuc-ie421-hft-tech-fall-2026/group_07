"""HTTP and WebSocket regressions against the real, hardware-isolated server."""
import base64
import hashlib
import ipaddress
import json
import os
import resource
import signal
import socket
import struct
import time
import unittest

from server_fixture import ServerFixture


class WebSocket:
    """Minimal RFC6455 client; uses only stdlib and verifies the upgrade."""

    def __init__(self, port, path):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.buffer = b""
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: localhost:{port}\r\n"
                           "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                           f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        while b"\r\n\r\n" not in self.buffer:
            self.buffer += self.sock.recv(4096)
        headers, self.buffer = self.buffer.split(b"\r\n\r\n", 1)
        accept = base64.b64encode(hashlib.sha1(
            (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
        if not headers.startswith(b"HTTP/1.1 101") or accept not in headers:
            self.close()
            raise AssertionError(f"WebSocket upgrade failed: {headers!r}")

    def read(self, size):
        while len(self.buffer) < size:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise EOFError("WebSocket closed before a complete frame arrived")
            self.buffer += chunk
        result, self.buffer = self.buffer[:size], self.buffer[size:]
        return result

    def receive(self):
        flags, length = self.read(2)
        if length & 128:
            raise AssertionError("Server frames must not be masked")
        if length == 126:
            length, = struct.unpack("!H", self.read(2))
        elif length == 127:
            length, = struct.unpack("!Q", self.read(8))
        payload = self.read(length)
        if flags & 15 != 1:
            raise AssertionError(f"Expected text frame, got {flags}")
        return json.loads(payload)

    def send(self, value):
        payload = json.dumps(value).encode()
        mask = os.urandom(4)
        if len(payload) < 126:
            header = bytes([0x81, 0x80 | len(payload)])
        else:
            header = bytes([0x81, 0x80 | 126]) + struct.pack("!H", len(payload))
        self.sock.sendall(header + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(payload)))

    def close(self):
        self.sock.close()


def limit_file_size(limit):
    def apply():
        signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
        resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
    return apply


class KvmApiTest(unittest.TestCase):
    def setUp(self):
        self.server = ServerFixture().start()
        self.addCleanup(self.server.stop)

    def request(self, *args, **kwargs):
        return self.server.request(*args, **kwargs)

    def json_request(self, *args, **kwargs):
        status, _, body = self.request(*args, **kwargs)
        return status, json.loads(body)

    def upload(self, filename, data=b"upload data"):
        boundary = "kvm-regression-boundary"
        multipart = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                     f'filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode()
        multipart += data + f"\r\n--{boundary}--\r\n".encode()
        return self.json_request("/api/upload", "POST", multipart,
                                 {"Content-Type": f"multipart/form-data; boundary={boundary}"})

    def test_file_upload_listing_and_delete_roundtrip(self):
        data = b"disk\x00\xff\r\nbinary contents"
        filename = "roundtrip disk.img"
        status, body = self.upload(filename, data)
        self.assertEqual((status, body["filename"], body["size"]), (200, filename, len(data)))
        uploaded = self.server.work / "uploads" / filename
        self.assertEqual(uploaded.read_bytes(), data)
        (uploaded.parent / ".hidden").write_text("hidden")
        self.assertEqual(self.json_request("/api/files"), (200, [filename]))
        self.assertEqual(self.json_request("/api/delete", "POST", {"filename": uploaded.name})[0], 200)
        self.assertFalse(uploaded.exists())
        self.assertEqual(self.json_request("/api/files"), (200, []))

    def test_file_listing_escapes_quoted_filenames_as_json(self):
        filename = 'disk "quoted".img'
        (self.server.work / "uploads" / filename).write_bytes(b"disk")
        status, headers, body = self.request("/api/files")
        self.assertEqual(status, 200)
        self.assertIn("application/json", headers["Content-Type"])
        self.assertEqual(json.loads(body), [filename])
        self.assertEqual(self.json_request("/api/delete", "POST", {"filename": filename}),
                         (200, {"status": "ok", "deleted": filename}))

    def test_malformed_upload_and_delete_paths_do_not_change_files(self):
        outside = self.server.work / "sentinel.img"
        outside.write_bytes(b"preserve")
        self.assertEqual(self.request("/api/upload", "POST", b"not multipart")[0], 400)
        for filename in ("", "../sentinel.img", "/sentinel.img", "sub/file.img", r"sub\file.img",
                         "disk';touch sentinel.img;#.img", "bad\tname.img", ".", ".."):
            with self.subTest(filename=filename):
                self.assertEqual(self.request("/api/delete", "POST", {"filename": filename})[0], 400)
                self.assertEqual(self.upload(filename)[0], 400)
        self.assertEqual(outside.read_bytes(), b"preserve")
        self.assertEqual(list((self.server.work / "uploads").iterdir()), [])
        self.assertEqual(self.request("/api/delete", "POST", {"filename": "missing.img"})[0], 500)

    def test_mount_and_eject_sequence_uses_isolated_hardware(self):
        (self.server.work / "uploads" / "disk.img").write_bytes(b"disk")
        self.assertEqual(self.request("/api/mount_file", "POST", {"filename": "missing.img"})[0], 500)
        self.assertFalse(self.server.command_log.exists())
        self.assertEqual(self.request("/api/mount_file", "POST", {})[0], 400)
        self.assertEqual(self.request("/api/mount_file", "POST", {"filename": "disk';touch marker;#.img"})[0], 400)
        self.assertFalse(self.server.command_log.exists())
        self.assertEqual(self.json_request("/api/mount_file", "POST", {"filename": "disk.img"}),
                         (200, {"status": "ok", "mounted": "disk.img", "keyboardMouse": "unavailable"}))
        commands = self.server.command_log.read_text().splitlines()
        self.assertEqual(len(commands), 3)
        self.assertIn("echo '' > /sys/", commands[0])
        self.assertIn("echo 'uploads/disk.img' >", commands[1])
        self.assertIn("ls /sys/class/udc", commands[2])
        self.assertEqual(self.request("/api/mount_file", "POST", {"filename": ""})[0], 200)
        self.assertIn("echo > /sys/", self.server.command_log.read_text().splitlines()[4])

    def test_mount_reports_lun_write_failure_and_still_rebinds(self):
        (self.server.work / "uploads" / "disk.img").write_bytes(b"disk")
        self.server.env["KVM_TEST_FAIL_COMMAND"] = "lun.0/file"
        self.server.restart()
        self.assertEqual(self.json_request("/api/mount_file", "POST", {"filename": "disk.img"}),
                         (500, {"status": "error", "error": "lun_write_failed",
                                "keyboardMouse": "unavailable"}))
        commands = self.server.command_log.read_text().splitlines()
        self.assertEqual(len(commands), 3)
        self.assertIn("ls /sys/class/udc", commands[2])

    def test_mount_retries_a_failed_rebind_and_reports_it(self):
        (self.server.work / "uploads" / "disk.img").write_bytes(b"disk")
        self.server.env["KVM_TEST_FAIL_COMMAND"] = "ls /sys/class/udc"
        self.server.restart()
        self.assertEqual(self.json_request("/api/mount_file", "POST", {"filename": "disk.img"}),
                         (500, {"status": "error", "error": "udc_rebind_failed",
                                "keyboardMouse": "unavailable"}))
        commands = self.server.command_log.read_text().splitlines()
        self.assertEqual(sum("ls /sys/class/udc" in line for line in commands), 2)

    def test_power_uses_configured_gpio_pulse_order(self):
        config = self.server.work / "config"
        config.mkdir()
        (config / "gpio_pinout.conf").write_text("# fixture pin\n POWER_PIN = 23\n")
        self.server.restart()
        self.assertEqual(self.json_request("/api/power", "POST"), (200, {"status": "triggered"}))
        self.assertEqual(self.server.command_log.read_text().splitlines(),
                         ["pinctrl set 23 op dh", "pinctrl set 23 dl", "pinctrl set 23 dh"])

    def test_power_reports_a_failed_gpio_command_and_still_releases(self):
        self.server.env["KVM_TEST_FAIL_COMMAND"] = " dl"
        self.server.restart()
        self.assertEqual(self.json_request("/api/power", "POST"),
                         (500, {"status": "error", "error": "gpio_failed"}))
        self.assertEqual(self.server.command_log.read_text().splitlines()[-1], "pinctrl set 17 dh")

    def test_power_reports_missing_gpio_tool(self):
        self.server.env["KVM_TEST_FAIL_COMMAND"] = "pinctrl"
        self.server.restart()
        self.assertEqual(self.json_request("/api/power", "POST")[0], 500)

    def test_failed_upload_write_keeps_the_existing_image(self):
        uploads = self.server.work / "uploads"
        (uploads / "disk.img").write_bytes(b"good image")
        # Turn every write past 4 KiB into EFBIG, as a full disk would fail it.
        self.server.preexec_fn = limit_file_size(4096)
        self.server.restart()
        status, body = self.upload("disk.img", b"x" * 65536)
        self.assertEqual((status, body), (500, {"status": "error"}))
        self.assertEqual((uploads / "disk.img").read_bytes(), b"good image")
        self.assertEqual(sorted(p.name for p in uploads.iterdir()), ["disk.img"])

    def test_upload_replaces_an_image_only_when_complete(self):
        uploads = self.server.work / "uploads"
        (uploads / "disk.img").write_bytes(b"old")
        self.assertEqual(self.upload("disk.img", b"new contents")[0], 200)
        self.assertEqual((uploads / "disk.img").read_bytes(), b"new contents")
        self.assertEqual(sorted(p.name for p in uploads.iterdir()), ["disk.img"])

    def test_client_configuration_and_ip_response(self):
        status, config = self.json_request("/api/client_config", headers={"Host": "kvm.example:8123"})
        self.assertEqual((status, config), (200, {"ws_url": "ws://kvm.example:8123/ws/client"}))
        status, config = self.json_request("/api/ip")
        self.assertEqual(status, 200)
        self.assertEqual(ipaddress.ip_address(config["ip"]).version, 4)

    def test_static_files_and_missing_routes(self):
        web = self.server.work / "web"
        web.mkdir()
        (web / "index.html").write_bytes(b"<h1>KVM fixture</h1>")
        status, headers, body = self.request("/")
        self.assertEqual((status, body), (200, b"<h1>KVM fixture</h1>"))
        self.assertIn("text/html", headers["Content-Type"])
        self.assertEqual(self.request("/missing-file")[0], 404)

    def test_network_drive_disconnected_responses(self):
        self.assertEqual(self.json_request("/api/drives"), (200, {"connected": False, "drives": []}))
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/mock"}),
                         (503, {"error": "No Client Connected"}))
        self.assertEqual(self.json_request("/api/unmount", "POST"), (200, {"status": "ok"}))

    def test_native_client_websocket_drive_cache_and_commands(self):
        ws = WebSocket(self.server.port, "/ws/client")
        self.addCleanup(ws.close)
        self.assertEqual(ws.receive(), {"cmd": "list"})
        drives = [{"path": "/dev/mock", "size": 8192, "name": "Fixture disk"}]
        ws.send({"type": "drives", "data": drives})
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            status, state = self.json_request("/api/drives")
            self.assertEqual(ws.receive(), {"cmd": "list"})
            if state["drives"] == drives:
                break
            time.sleep(0.01)
        self.assertEqual((status, state), (200, {"connected": True, "drives": drives}))
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/mock"}),
                         (200, {"status": "init"}))
        self.assertEqual(ws.receive(), {"cmd": "serve", "path": "/dev/mock"})
        self.assertEqual(self.request("/api/unmount", "POST")[0], 200)
        self.assertEqual(ws.receive(), {"cmd": "stop"})
        ws.close()
        while time.monotonic() < deadline:
            _, state = self.json_request("/api/drives")
            if not state["connected"]:
                break
            time.sleep(0.01)
        self.assertFalse(state["connected"])
        self.assertEqual(self.request("/api/mount", "POST", {"path": "/dev/mock"})[0], 503)

    def test_hid_control_socket_does_not_claim_drive_client(self):
        ws = WebSocket(self.server.port, "/control")
        self.addCleanup(ws.close)
        for message in ({"type": "keyboard", "modifiers": 2, "keys": [4]},
                        {"type": "mouse", "movementX": 500, "movementY": -500},
                        {"type": "unknown"}, {}):
            ws.send(message)
        self.assertEqual(self.json_request("/api/drives"), (200, {"connected": False, "drives": []}))


if __name__ == "__main__":
    unittest.main()
