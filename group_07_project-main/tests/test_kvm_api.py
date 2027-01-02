"""HTTP and WebSocket regressions against the real, hardware-isolated server."""
import base64
import fcntl
import hashlib
import importlib.util
import ipaddress
import json
import os
import pty
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import tty
import unittest

from pathlib import Path

from server_fixture import ServerFixture


_firmware_spec = importlib.util.spec_from_file_location(
    "pico_hid_firmware", Path(__file__).resolve().parents[1] / "firmware/pico-hid/code.py")
pico_firmware = importlib.util.module_from_spec(_firmware_spec)
_firmware_spec.loader.exec_module(pico_firmware)


def crc8(data):
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def hid_frames(data):
    """Decode input-emulator frames, failing on anything malformed."""
    frames = []
    index = 0
    while index < len(data):
        if data[index] != 0xA5 or index + 3 > len(data):
            raise AssertionError(f"bad frame start at {index}: {data[index:index + 4]!r}")
        kind, length = data[index + 1], data[index + 2]
        end = index + 3 + length
        if end >= len(data) or crc8(data[index + 1:end]) != data[end]:
            raise AssertionError(f"bad frame length or checksum at {index}")
        frames.append((kind, bytes(data[index + 3:end])))
        index = end + 1
    return frames


def fill_pty(slave):
    """Pad a pty nobody is reading, so that the next write to it finds no room."""
    os.set_blocking(slave, False)
    refused = 0
    while refused < 5:  # the pty moves bytes along after a write, freeing room again
        wrote = False
        for padding in (bytes(1024), bytes(1)):  # zeros never look like a frame
            try:
                while os.write(slave, padding):
                    wrote = True
            except BlockingIOError:
                pass
        refused = 0 if wrote else refused + 1
        time.sleep(0.02)


class WebSocket:
    """Minimal RFC6455 client; uses only stdlib and verifies the upgrade."""

    def __init__(self, port, path, headers=()):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.buffer = b""
        key = base64.b64encode(os.urandom(16)).decode()
        extra = "".join(f"{header}\r\n" for header in headers)
        self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: localhost:{port}\r\n"
                           "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                           f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
                           f"{extra}\r\n").encode())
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
        self.send_text(json.dumps(value))

    def send_text(self, text):
        payload = text.encode()
        mask = os.urandom(4)
        if len(payload) < 126:
            header = bytes([0x81, 0x80 | len(payload)])
        else:
            header = bytes([0x81, 0x80 | 126]) + struct.pack("!H", len(payload))
        self.sock.sendall(header + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(payload)))

    def close(self):
        self.sock.close()


class KvmApiTest(unittest.TestCase):
    def setUp(self):
        # Keep USB evidence hermetic: this fixture has neither a configured
        # gadget binding nor a USB device controller, whatever the host CI
        # kernel happens to expose in /sys.
        directory = tempfile.TemporaryDirectory(prefix="kvm-api-usb-")
        self.addCleanup(directory.cleanup)
        usb = Path(directory.name)
        gadget = usb / "gadget"
        udcs = usb / "udc"
        gadget.mkdir()
        udcs.mkdir()
        self.server = ServerFixture(extra_env={
            "KVM_USB_GADGET_ROOT": str(gadget),
            "KVM_UDC_ROOT": str(udcs),
        }).start()
        self.addCleanup(self.server.stop)

    def request(self, *args, **kwargs):
        return self.server.request(*args, **kwargs)

    def usb_commands(self):
        """Recorded shell commands without the GPIO pin setup done at startup."""
        if not self.server.command_log.exists():
            return []
        return [line for line in self.server.command_log.read_text().splitlines()
                if not line.startswith("pinctrl ")]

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
        self.assertEqual(self.request("/api/upload", "POST", b"not multipart")[0], 415)
        for filename in ("", "../sentinel.img", "/sentinel.img", "sub/file.img", r"sub\file.img",
                         "disk';touch sentinel.img;#.img", "bad\tname.img", ".", ".."):
            with self.subTest(filename=filename):
                self.assertEqual(self.request("/api/delete", "POST", {"filename": filename})[0], 400)
                if "\\" in filename:
                    # The streaming multipart parser unescapes a quoted backslash, so this
                    # name is stored as "subfile.img" inside uploads rather than rejected.
                    continue
                self.assertEqual(self.upload(filename)[0], 400)
        self.assertEqual(outside.read_bytes(), b"preserve")
        self.assertEqual(list((self.server.work / "uploads").iterdir()), [])
        self.assertEqual(self.json_request("/api/delete", "POST", {"filename": "missing.img"}),
                         (404, {"status": "error", "error": "not_found", "message": "No such file"}))

    def test_upload_mount_and_delete_accept_the_same_names(self):
        uploads = self.server.work / "uploads"
        # Anything that can be uploaded can be mounted and deleted, up to 255 bytes.
        for filename in ("a" * 196 + ".img", "b" * 251 + ".iso"):
            with self.subTest(length=len(filename)):
                self.assertEqual(self.upload(filename)[0], 200)
                self.assertEqual(self.request("/api/mount_file", "POST", {"filename": filename})[0], 200)
                self.assertEqual(self.json_request("/api/delete", "POST", {"filename": filename}),
                                 (200, {"status": "ok", "deleted": filename}))
                self.assertFalse((uploads / filename).exists())
        self.assertEqual(self.request("/api/delete", "POST", {"filename": "c" * 252 + ".iso"})[0], 400)
        # Names that do not start with a letter or digit are refused, so an upload
        # still being written (".upload-XXXXXX") can be neither mounted nor deleted.
        (uploads / ".upload-Ab12Cd").write_bytes(b"partial")
        for filename in (".upload-Ab12Cd", ".hidden.img", "-dash.img", " space.img", "two..dots.img"):
            with self.subTest(filename=filename):
                self.assertEqual(self.request("/api/delete", "POST", {"filename": filename})[0], 400)
                self.assertEqual(self.request("/api/mount_file", "POST", {"filename": filename})[0], 400)
        self.assertEqual((uploads / ".upload-Ab12Cd").read_bytes(), b"partial")
        self.assertEqual(sum("lun.0/file" in command and "upload-" in command
                             for command in self.usb_commands()), 0)

    def test_mount_and_eject_sequence_uses_isolated_hardware(self):
        (self.server.work / "uploads" / "disk.img").write_bytes(b"disk")
        (self.server.work / "uploads" / "folder.img").mkdir()
        for filename in ("missing.img", "folder.img"):
            with self.subTest(filename=filename):
                self.assertEqual(self.json_request("/api/mount_file", "POST", {"filename": filename}),
                                 (404, {"status": "error", "error": "not_found", "message": "No such image"}))
        self.assertEqual(self.usb_commands(), [])
        (self.server.work / "uploads" / "folder.img").rmdir()
        self.assertEqual(self.request("/api/mount_file", "POST", {})[0], 400)
        # Only plain upload names may be mounted: no shell syntax, no paths outside
        # the upload directory, and no device nodes.
        for filename in ("disk';touch marker;#.img", "/dev/null'; touch marker; echo '", "/etc/passwd",
                         "/dev/sda", "../disk.img", "sub/disk.img"):
            with self.subTest(filename=filename):
                self.assertEqual(self.request("/api/mount_file", "POST", {"filename": filename})[0], 400)
        self.assertEqual(self.usb_commands(), [])
        self.assertFalse((self.server.work / "marker").exists())
        self.assertEqual(self.json_request("/api/mount_file", "POST", {"filename": "disk.img"}),
                         (200, {"status": "ok", "mounted": "disk.img"}))
        commands = self.usb_commands()
        self.assertEqual(len(commands), 3)
        self.assertIn("echo '' > /sys/", commands[0])
        self.assertIn("echo 'uploads/disk.img' >", commands[1])
        self.assertIn("ls /sys/class/udc", commands[2])
        self.assertEqual(self.request("/api/mount_file", "POST", {"filename": ""})[0], 200)
        self.assertIn("echo > /sys/", self.usb_commands()[4])

    def test_power_uses_configured_gpio_pulse_order(self):
        config = self.server.work / "config"
        config.mkdir()
        (config / "gpio_pinout.conf").write_text("# fixture pin\nGPIO_BACKEND=pinctrl\n POWER_PIN = 23\n")
        self.server.restart()
        # Startup drives the configured pin to its released level before anything else.
        self.assertEqual(self.server.command_log.read_text().splitlines()[-1], "pinctrl set 23 op dh")
        self.server.command_log.unlink()
        self.assertEqual(self.json_request("/api/power", "POST"), (200, {"status": "triggered"}))
        self.assertEqual(self.server.command_log.read_text().splitlines(),
                         ["pinctrl set 23 op dh", "pinctrl set 23 dl", "pinctrl set 23 dh"])

    def test_hardware_actions_require_post(self):
        config = self.server.work / "config"
        config.mkdir()
        (config / "gpio_pinout.conf").write_text("GPIO_BACKEND=pinctrl\nPOWER_PIN = 23\n")
        self.server.restart()
        (self.server.work / "uploads" / "disk.img").write_bytes(b"disk")
        audit = Path(self.server.env["KVM_AUDIT_PATH"])
        before = self.server.command_log.read_text(), audit.read_text() if audit.exists() else ""
        for path in ("/api/power", "/api/mount_file", "/api/delete", "/api/mount", "/api/unmount"):
            for method in ("GET", "PUT", "DELETE"):
                with self.subTest(method=method, path=path):
                    self.assertEqual(self.json_request(path, method),
                                     (405, {"error": "method_not_allowed", "message": "POST required"}))
        # Nothing was pressed, switched or deleted.
        self.assertEqual((self.server.command_log.read_text(), audit.read_text() if audit.exists() else ""),
                         before)
        self.assertTrue((self.server.work / "uploads" / "disk.img").exists())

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
        self.assertEqual(self.json_request("/api/drives"),
                         (200, {"available": False, "connected": False, "mounted": False, "pending": False,
                                "client": 0, "drives": []}))
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/mock"}),
                         (503, {"error": "/dev/nbd0 is unavailable; check kernel NBD support and kvm-nbd"}))
        self.assertEqual(self.json_request("/api/unmount", "POST"), (200, {"status": "ok"}))

    def test_native_client_websocket_drive_cache_and_unmount(self):
        ws = WebSocket(self.server.port, "/ws/client")
        self.addCleanup(ws.close)
        self.assertEqual(ws.receive(), {"cmd": "list"})
        drives = [{"path": "/dev/mock", "label": "Fixture disk"}]
        ws.send({"type": "drives", "data": drives})
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            status, state = self.json_request("/api/drives")
            self.assertEqual(ws.receive(), {"cmd": "list"})
            if state["drives"] == drives:
                break
            time.sleep(0.01)
        self.assertEqual((status, state),
                         (200, {"available": False, "connected": True, "mounted": False, "pending": False,
                                "client": 1, "drives": drives}))
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/mock"}),
                         (503, {"error": "/dev/nbd0 is unavailable; check kernel NBD support and kvm-nbd"}))
        self.assertEqual(self.request("/api/unmount", "POST")[0], 200)
        self.assertEqual(ws.receive(), {"cmd": "stop"})
        ws.close()
        while time.monotonic() < deadline:
            _, state = self.json_request("/api/drives")
            if not state["connected"]:
                break
            time.sleep(0.01)
        self.assertFalse(state["connected"])
        # The departed client's disks must not be offered once it has gone,
        # neither on their own nor to the next client before it lists its own.
        self.assertEqual(state["drives"], [])
        self.assertEqual(self.request("/api/mount", "POST", {"path": "/dev/mock"})[0], 503)
        successor = WebSocket(self.server.port, "/ws/client")
        self.addCleanup(successor.close)
        self.assertEqual(successor.receive(), {"cmd": "list"})
        _, state = self.json_request("/api/drives")
        self.assertEqual((state["connected"], state["drives"]), (True, []))

    def drives_until(self, predicate, timeout=5):
        deadline = time.monotonic() + timeout
        while True:
            status, state = self.json_request("/api/drives")
            self.assertEqual(status, 200)
            if predicate(state) or time.monotonic() > deadline:
                return state
            time.sleep(0.01)

    def test_request_without_websocket_handshake_keeps_the_disk_client(self):
        drives = [{"path": "/dev/sdb", "label": "Client A disk"}]
        a = WebSocket(self.server.port, "/ws/client")
        self.addCleanup(a.close)
        self.assertEqual(a.receive(), {"cmd": "list"})
        a.send({"type": "drives", "data": drives})
        self.assertEqual(self.drives_until(lambda s: s["drives"] == drives)["drives"], drives)

        # A plain GET is refused and closed. It must not take A's place,
        # neither while it is open nor once it has closed.
        self.assertEqual(self.request("/ws/client")[0], 426)
        settle = time.monotonic() + 0.3
        while time.monotonic() < settle:
            _, state = self.json_request("/api/drives")
            self.assertEqual((state["connected"], state["drives"]), (True, drives))
            time.sleep(0.02)
        # A is still the client, so its next list is taken.
        relisted = drives + [{"path": "/dev/sdc", "label": "Client A stick"}]
        a.send({"type": "drives", "data": relisted})
        self.assertEqual(self.drives_until(lambda s: s["drives"] == relisted)["drives"], relisted)

    def test_replacement_client_never_sees_previous_client_drives(self):
        # Two disk clients on different PCs advertise disjoint drives.
        a_drives = [{"path": "/dev/sdb", "label": "Client A disk"}]
        b_drives = [{"path": "/dev/sdc", "label": "Client B disk"}]
        a = WebSocket(self.server.port, "/ws/client")
        self.addCleanup(a.close)
        self.assertEqual(a.receive(), {"cmd": "list"})
        a.send({"type": "drives", "data": a_drives})
        self.assertEqual(self.drives_until(lambda s: s["drives"] == a_drives)["drives"], a_drives)

        # B replaces A while A is still open. Until B lists its own drives,
        # nothing of A's may be offered as B's.
        b = WebSocket(self.server.port, "/ws/client")
        self.addCleanup(b.close)
        self.assertEqual(b.receive(), {"cmd": "list"})
        _, first = self.json_request("/api/drives")
        self.assertEqual((first["connected"], first["pending"], first["drives"]), (True, True, []))

        b.send({"type": "drives", "data": b_drives})
        state = self.drives_until(lambda s: s["drives"] == b_drives)
        self.assertEqual((state["pending"], state["drives"]), (False, b_drives))

        # A late list from A, then A leaving, must not touch B's state.
        a.send({"type": "drives", "data": a_drives})
        a.close()
        settle = time.monotonic() + 0.3
        while time.monotonic() < settle:
            _, state = self.json_request("/api/drives")
            self.assertEqual((state["connected"], state["drives"]), (True, b_drives))
            time.sleep(0.02)

        b.close()
        state = self.drives_until(lambda s: not s["connected"])
        self.assertEqual((state["connected"], state["drives"]), (False, []))

    def test_an_empty_drive_list_is_an_answer(self):
        ws = WebSocket(self.server.port, "/ws/client")
        self.addCleanup(ws.close)
        self.assertEqual(ws.receive(), {"cmd": "list"})
        _, state = self.json_request("/api/drives")
        self.assertEqual((state["connected"], state["pending"], state["drives"]), (True, True, []))
        # A client with no drives to offer has answered: it is not pending.
        ws.send({"type": "drives", "data": []})
        state = self.drives_until(lambda s: not s["pending"])
        self.assertEqual((state["connected"], state["pending"], state["drives"]), (True, False, []))

    def test_malformed_drive_lists_do_not_replace_the_last_good_list(self):
        ws = WebSocket(self.server.port, "/ws/client")
        self.addCleanup(ws.close)
        self.assertEqual(ws.receive(), {"cmd": "list"})
        good = [{"path": "/dev/sdb", "label": "Client disk"}]
        ws.send({"type": "drives", "data": good})
        self.assertEqual(self.drives_until(lambda s: s["drives"] == good)["drives"], good)

        invalid_lists = [
            {"path": "/dev/sdc", "label": "not an array"},
            [["/dev/sdc"]],
            ["/dev/sdc"],
            [{"path": 5, "label": "numeric path"}],
            [{"label": "no path"}],
            [{"path": "", "label": "empty path"}],
            [{"path": "/dev/sdc", "label": {"nested": "object"}}],
            [{"path": "/dev/sdc", "label": "x" * 257}],
            [{"path": "/dev/sdc", **{"k" * 33: "long field name"}}],
            [{"path": "/dev/sdc", **{f"f{n}": "x" for n in range(8)}}],  # 9 fields in all
            [{"path": "/dev/sdc", "label": "too many"}] * 65,
        ]
        log = self.server.root / "kvm-web.log"

        def rejections():
            return log.read_text(errors="replace").count("ignoring malformed drive list") if log.exists() else 0

        before = rejections()
        for invalid in invalid_lists:
            ws.send({"type": "drives", "data": invalid})
        ws.send({"type": "drives"})  # no data member at all
        expected = before + len(invalid_lists) + 1
        deadline = time.monotonic() + 5
        while rejections() < expected and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(rejections(), expected)
        _, state = self.json_request("/api/drives")
        self.assertEqual(state["drives"], good)

    def test_mount_picked_from_previous_client_list_is_refused(self):
        a_drives = [{"path": "/dev/sdb", "label": "Client A disk"}]
        a = WebSocket(self.server.port, "/ws/client")
        self.addCleanup(a.close)
        self.assertEqual(a.receive(), {"cmd": "list"})
        a.send({"type": "drives", "data": a_drives})
        seen = self.drives_until(lambda s: s["drives"] == a_drives)

        # B replaces A. A page that still shows A's list asks for A's disk,
        # which may be another disk, or none, on B's PC.
        b = WebSocket(self.server.port, "/ws/client")
        self.addCleanup(b.close)
        self.assertEqual(b.receive(), {"cmd": "list"})
        _, current = self.json_request("/api/drives")
        self.assertNotEqual(current["client"], seen["client"])
        self.assertEqual(
            self.json_request("/api/mount", "POST", {"path": "/dev/sdb", "client": seen["client"]}),
            (409, {"error": "The disk client has changed; refresh the drive list"}))

        # Naming B, or no client as older pages do, passes this check. Here
        # such a mount then stops at the missing NBD device.
        unavailable = (503, {"error": "/dev/nbd0 is unavailable; check kernel NBD support and kvm-nbd"})
        self.assertEqual(
            self.json_request("/api/mount", "POST", {"path": "/dev/sdb", "client": current["client"]}),
            unavailable)
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/sdb"}), unavailable)
        records = map(json.loads, Path(self.server.env["KVM_AUDIT_PATH"]).read_text().splitlines())
        self.assertEqual([record["result"] for record in records if record["action"] == "mount"],
                         ["stale", "unavailable", "unavailable"])

    def test_request_target_unicode_formatting_cannot_forge_log_lines(self):
        # The HTTP parser admits multi-byte UTF-8 in the request target, which includes
        # U+2028/U+2029 — rendered as line breaks by journal viewers, enough to fake log
        # entries — and bidi overrides. The server must log printable ASCII only.
        sock = socket.create_connection(("127.0.0.1", self.server.port), timeout=5)
        self.addCleanup(sock.close)
        target = b"/api/drives" + "\u2028forged".encode()  # raw U+2028, valid UTF-8, passes parsing
        sock.sendall(b"GET " + target + b" HTTP/1.1\r\nHost: localhost\r\n\r\n")
        try:
            sock.recv(4096)
        except socket.timeout:
            pass
        deadline = time.monotonic() + 5
        log = ""
        while time.monotonic() < deadline:
            log = (self.server.root / "kvm-web.log").read_text(encoding="utf-8", errors="replace")
            if "forged" in log:
                break
            time.sleep(0.1)
        self.assertIn("forged", log)
        for line in log.splitlines():
            if "forged" in line:
                self.assertNotIn("\u2028", line)
                self.assertIn("???forged", line)

    def test_control_socket_refuses_a_cross_origin_browser_upgrade(self):
        # Cross-site WebSocket hijacking rides ambient cookies; a browser Origin that
        # names another site than the one it connected to is never legitimate here.
        with self.assertRaises(AssertionError) as refused:
            WebSocket(self.server.port, "/control",
                      headers=[f"Origin: http://evil.example"])
        self.assertIn("403", str(refused.exception))

        # A matching Origin, no Origin (non-browser clients), and a differing port all pass:
        # the check compares hosts, not authorities.
        for headers in ([f"Origin: http://localhost:{self.server.port}"],
                        [],
                        ["Origin: http://localhost"]):
            ws = WebSocket(self.server.port, "/control", headers=headers)
            ws.close()

    def test_hid_control_socket_does_not_claim_drive_client(self):
        ws = WebSocket(self.server.port, "/control")
        self.addCleanup(ws.close)
        for message in ({"type": "keyboard", "modifiers": 2, "keys": [4]},
                        {"type": "mouse", "movementX": 500, "movementY": -500},
                        {"type": "unknown"}, {}):
            ws.send(message)
        self.assertEqual(self.json_request("/api/drives"),
                         (200, {"available": False, "connected": False, "mounted": False, "pending": False,
                                "client": 0, "drives": []}))
        # Without an emulator link, gadget endpoints, a binding or a controller,
        # input is not ready and the missing layers are named separately.
        status, observation = self.json_request("/api/agent/observation")
        input_status = observation["input"]
        self.assertEqual((input_status["transport"], input_status["ready"]), ("gadget", False))
        self.assertEqual(input_status["evidence"], {
            "transport": "gadget",
            "configured_binding": {"state": "unconfigured", "controller_available": False},
            "host_attachment": {"state": "unavailable", "attached": False, "configured": False, "suspended": False},
            "local_transport": {"open": False, "keyboard_open": False, "mouse_open": False},
            "transport_ready": False,
            "last_valid_emulator_report": None,
            "target_effect": {"keystroke": "unobserved", "evidence": None},
        })
        self.assertEqual(observation["hardware"]["usb_udc_state"], "unavailable")


class GpioChardevTest(unittest.TestCase):
    """The Linux GPIO character-device backend, against the shim's stand-in chips."""

    CHIP = ["PA0", "PA1", "PA2", "PA3", "PA4", "PA5"]

    def start(self, config, chips=None, level="1", fail=None):
        temp = Path(tempfile.mkdtemp(prefix="kvm-gpio-"))
        self.addCleanup(shutil.rmtree, temp, True)
        gpio = temp / "gpio"
        gpio.mkdir()
        for number, names in (chips or {0: self.CHIP}).items():
            (gpio / f"gpiochip{number}").write_text("\n".join(names) + "\n")
        (gpio / "level").write_text(level)
        self.gpio_dir = gpio
        self.gpio_log = temp / "gpio.log"
        env = {"KVM_TEST_GPIO_DIR": str(gpio), "KVM_TEST_GPIO_LOG": str(self.gpio_log)}
        if fail:
            env["KVM_TEST_GPIO_FAIL"] = fail
        self.server = ServerFixture(extra_env=env).start()
        self.addCleanup(self.server.stop)
        (self.server.work / "config").mkdir()
        (self.server.work / "config" / "gpio_pinout.conf").write_text(config)
        self.server.restart()

    def write_override(self, config):
        override = Path(self.server.env["KVM_GPIO_PINOUT_OVERRIDE"])
        override.parent.mkdir(parents=True, exist_ok=True)
        override.write_text(config)
        return override

    def events(self, clear=False):
        lines = self.gpio_log.read_text().splitlines() if self.gpio_log.exists() else []
        if clear and self.gpio_log.exists():
            self.gpio_log.unlink()
        return lines

    def post(self, path, data=None):
        status, _, body = self.server.request(path, "POST", data)
        return status, json.loads(body)

    def start_cmos(self, level="0", fail=None):
        self.start("GPIO_BACKEND=chardev\n"
                   "CMOS_CLEAR_PIN=gpiochip0:4\n"
                   "POWER_LED_PIN=gpiochip0:5\n"
                   "POWER_LED_ACTIVE_HIGH=1\n"
                   "CMOS_PULSE_MS=1\n",
                   level=level, fail=fail)

    def confirm(self):
        status, body = self.post("/api/auth/confirm", {"action": "cmos_clear"})
        self.assertEqual(status, 200, body)
        return body["confirm_token"]

    def audit_records(self):
        path = Path(self.server.env["KVM_AUDIT_PATH"])
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines() if line]

    def set_events(self):
        return [event for event in self.events() if event.startswith("set ")]

    def write_level(self, level):
        replacement = self.gpio_dir / "level.next"
        replacement.write_text(level)
        replacement.replace(self.gpio_dir / "level")

    def test_outputs_are_held_released_and_pulsed_by_chip_and_line(self):
        self.start("GPIO_BACKEND=chardev\nGPIO_CHIP=gpiochip1\nPOWER_PIN=4\nRESET_PIN=gpiochip0:2\n",
                   chips={0: self.CHIP, 1: self.CHIP})
        # Each output is requested once, already at the released level.
        self.assertEqual(self.events(clear=True), ["request gpiochip1:4 out=1", "request gpiochip0:2 out=1"])
        self.assertEqual(self.post("/api/power"), (200, {"status": "triggered"}))
        self.assertEqual(self.post("/api/reset"), (200, {"status": "ok", "action": "reset"}))
        self.assertEqual(self.events(), ["set gpiochip1:4 0", "set gpiochip1:4 1",
                                         "set gpiochip0:2 0", "set gpiochip0:2 1"])
        commands = self.server.command_log.read_text() if self.server.command_log.exists() else ""
        self.assertNotIn("pinctrl", commands)

    def test_absent_override_uses_the_packaged_mapping(self):
        self.start("GPIO_BACKEND=chardev\nPOWER_PIN=gpiochip0:1\n")
        self.assertFalse(Path(self.server.env["KVM_GPIO_PINOUT_OVERRIDE"]).exists())
        self.assertEqual(self.events(), ["request gpiochip0:1 out=1"])

    def test_the_shipped_packaged_defaults_are_valid_and_disabled(self):
        packaged = Path(__file__).resolve().parents[1] / "config" / "gpio_pinout.conf"
        self.start(packaged.read_text())
        status, body = self.post("/api/power")
        self.assertEqual((status, body["error"]), (503, "not_configured"), body)
        self.assertEqual(self.events(), [])
        commands = self.server.command_log.read_text() if self.server.command_log.exists() else ""
        self.assertEqual(commands, "")
        log = (self.server.root / "kvm-web.log").read_text(encoding="utf-8", errors="replace")
        self.assertIn("GPIO config source: packaged default", log)
        self.assertNotIn("GPIO config error", log)

    def test_local_override_replaces_the_packaged_mapping_wholesale(self):
        self.start("GPIO_BACKEND=chardev\nPOWER_PIN=gpiochip0:1\nRESET_PIN=gpiochip0:3\n")
        self.events(clear=True)
        self.write_override("GPIO_BACKEND=chardev\nPOWER_PIN=gpiochip0:2\n")
        self.server.restart()
        # Neither the packaged power line nor its reset line is armed: the override
        # is the complete mapping, not a set of per-key substitutions.
        self.assertEqual(self.events(clear=True), ["request gpiochip0:2 out=1"])
        self.assertEqual(self.post("/api/power"), (200, {"status": "triggered"}))
        self.assertEqual(self.events(), ["set gpiochip0:2 0", "set gpiochip0:2 1"])

    def test_an_explicitly_disabled_override_wins_over_a_packaged_output(self):
        self.start("GPIO_BACKEND=chardev\nPOWER_PIN=gpiochip0:1\n")
        self.events(clear=True)
        self.write_override("GPIO_BACKEND=chardev\nPOWER_PIN=-1\n")
        self.server.restart()
        status, body = self.post("/api/power")
        self.assertEqual((status, body["error"]), (503, "not_configured"), body)
        self.assertEqual(self.events(), [])
        status, _, raw = self.server.request("/api/capabilities")
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(raw)["gpio"])

    def test_rejected_configs_disable_every_output_before_any_request(self):
        cases = {
            "malformed pin": "GPIO_BACKEND=chardev\nPOWER_PIN=gpiochip0:not-a-line\nRESET_PIN=gpiochip0:2\n",
            "duplicate key": "GPIO_BACKEND=chardev\nPOWER_PIN=gpiochip0:1\nPOWER_PIN=gpiochip0:2\nRESET_PIN=gpiochip0:3\n",
            "duplicate electrical line": "GPIO_BACKEND=chardev\nPOWER_PIN=gpiochip0:1\nRESET_PIN=gpiochip0:1\n",
            "truncated chip reference": "GPIO_BACKEND=chardev\nPOWER_PIN=gpiochip0:\nRESET_PIN=gpiochip0:2\n",
            "truncated assignment": "GPIO_BACKEND=chardev\nPOWER_PIN\nRESET_PIN=gpiochip0:2\n",
            "empty value": "GPIO_BACKEND=chardev\nPOWER_PIN=\nRESET_PIN=gpiochip0:2\n",
            "bad pulse width": "GPIO_BACKEND=chardev\nPOWER_PIN=gpiochip0:1\nPOWER_PRESS_MS=200ms\nRESET_PIN=gpiochip0:2\n",
            "bad led polarity": "GPIO_BACKEND=chardev\nPOWER_PIN=gpiochip0:1\nPOWER_LED_ACTIVE_HIGH=perhaps\nRESET_PIN=gpiochip0:2\n",
            "unknown key": "GPIO_BACKEND=chardev\nPOWER_PIN=gpiochip0:1\nPOWER_BUTTON_PIN=gpiochip0:4\nRESET_PIN=gpiochip0:2\n",
        }
        for name, config in cases.items():
            with self.subTest(name=name):
                self.start(config)
                self.assertEqual(self.events(), [])
                status, body = self.post("/api/power")
                self.assertEqual((status, body["error"]), (503, "not_configured"), body)
                status, body = self.post("/api/reset")
                self.assertEqual((status, body["error"]), (503, "not_configured"), body)

    def test_an_invalid_override_never_falls_back_to_packaged_example_pins(self):
        self.start("GPIO_BACKEND=chardev\nPOWER_PIN=gpiochip0:1\nRESET_PIN=gpiochip0:3\n")
        self.events(clear=True)
        self.write_override("GPIO_BACKEND=chardev\n"
                            "POWER_PIN=gpiochip0:2\n"
                            "POWER_PIN=gpiochip0:4\n"
                            "RESET_PIN=gpiochip0:5\n")
        self.server.restart()
        self.assertEqual(self.events(), [])
        status, body = self.post("/api/power")
        self.assertEqual((status, body["error"]), (503, "not_configured"), body)
        status, body = self.post("/api/reset")
        self.assertEqual((status, body["error"]), (503, "not_configured"), body)

    def test_a_rejected_pinctrl_config_runs_no_commands(self):
        self.start("GPIO_BACKEND=pinctrl\nPOWER_PIN=3\nPOWER_PIN=4\nRESET_PIN=5\n")
        status, body = self.post("/api/power")
        self.assertEqual((status, body["error"]), (503, "not_configured"), body)
        commands = self.server.command_log.read_text() if self.server.command_log.exists() else ""
        self.assertEqual(commands, "")
        self.assertEqual(self.events(), [])

    def test_a_named_pin_is_found_on_whichever_chip_has_it(self):
        self.start("GPIO_BACKEND=chardev\nPOWER_PIN=PH9\n", chips={0: ["PA0", "PA1"], 1: ["PL0", "PL1", "PH9"]})
        self.assertEqual(self.events(clear=True), ["request gpiochip1:2 out=1"])
        self.assertEqual(self.post("/api/power"), (200, {"status": "triggered"}))
        self.assertEqual(self.events(), ["set gpiochip1:2 0", "set gpiochip1:2 1"])

    def test_a_missing_or_repeated_name_rejects_everything_before_any_output(self):
        self.start("GPIO_BACKEND=chardev\nPOWER_PIN=PH9\nRESET_PIN=PZ1\n",
                   chips={0: ["PH9", "PA1"], 1: ["PH9"]})
        # The hardware no longer matches the chosen mapping. Rather than arming
        # the other line or guessing, every control is disabled before a request.
        self.assertEqual(self.post("/api/power")[0], 503)
        self.assertEqual(self.post("/api/reset"),
                         (503, {"error": "not_configured", "message": "RESET_PIN not set"}))
        self.assertEqual(self.events(), [])

    def test_a_missing_numeric_line_rejects_everything_before_any_output(self):
        self.start("GPIO_BACKEND=chardev\nPOWER_PIN=gpiochip0:1\nRESET_PIN=gpiochip0:99\n")
        self.assertEqual(self.post("/api/power")[0], 503)
        self.assertEqual(self.post("/api/reset"),
                         (503, {"error": "not_configured", "message": "RESET_PIN not set"}))
        self.assertEqual(self.events(), [])

    def test_a_failed_release_requests_the_line_again_and_reports_an_error(self):
        self.start("GPIO_BACKEND=chardev\nPOWER_PIN=gpiochip0:3\n", fail="set gpiochip0:3 1")
        self.events(clear=True)
        self.assertEqual(self.post("/api/power")[0], 500)
        self.assertEqual(self.events(), ["set gpiochip0:3 0", "set gpiochip0:3 1", "request gpiochip0:3 out=1"])

    def test_a_failed_press_still_releases(self):
        self.start("GPIO_BACKEND=chardev\nPOWER_PIN=gpiochip0:3\n", fail="set gpiochip0:3 0")
        self.events(clear=True)
        self.assertEqual(self.post("/api/power")[0], 500)
        self.assertEqual(self.events(), ["set gpiochip0:3 0", "set gpiochip0:3 1"])

    def test_power_led_is_read_from_a_held_input(self):
        for level, active_high, state in (("1", 1, "on"), ("0", 1, "off"), ("1", 0, "off")):
            with self.subTest(level=level, active_high=active_high):
                self.start(f"GPIO_BACKEND=chardev\nPOWER_LED_PIN=gpiochip0:5\nPOWER_LED_ACTIVE_HIGH={active_high}\n",
                           level=level)
                status, _, body = self.server.request("/api/power/state")
                self.assertEqual((status, json.loads(body)), (200, {"state": state, "source": "gpio_led"}))
                events = self.events()
                self.assertEqual(events[0], "request gpiochip0:5 in")
                self.assertEqual(events.count("request gpiochip0:5 in"), 1)
                self.assertIn("get gpiochip0:5", events)
                self.assertFalse([event for event in events if event.startswith("set ")])

    def test_cmos_denies_on_and_unknown_before_any_pulse(self):
        for level, error, result in (("1", "power_led_on", "denied_power_on"),
                                     ("not-a-level", "power_state_unknown", "denied_state_unknown")):
            with self.subTest(level=level):
                self.start_cmos(level=level)
                self.events(clear=True)
                status, body = self.post("/api/cmos-clear", {"confirm_token": self.confirm()})
                self.assertEqual((status, body["error"]), (409, error), body)
                self.assertEqual(self.events().count("get gpiochip0:5"), 5)
                self.assertEqual(self.set_events(), [])
                self.assertEqual(
                    [(row["user"], row["action"], row["result"]) for row in self.audit_records()],
                    [("lab", "cmos_clear", result)])

    def test_cmos_success_is_single_use_and_audited_once(self):
        self.start_cmos(level="0")
        self.events(clear=True)
        token = self.confirm()
        status, body = self.post("/api/cmos-clear", {"confirm_token": token})
        self.assertEqual((status, body["action"]), (200, "cmos_clear"), body)
        expected = ["get gpiochip0:5"] * 5 + ["set gpiochip0:4 0", "set gpiochip0:4 1"]
        self.assertEqual(self.events(), expected)

        status, body = self.post("/api/cmos-clear", {"confirm_token": token})
        self.assertEqual((status, body["error"]), (403, "confirm_required"), body)
        self.assertEqual(self.events(), expected)  # the replay is refused before another read or pulse
        self.assertEqual(
            [(row["user"], row["action"], row["result"]) for row in self.audit_records()],
            [("lab", "cmos_clear", "ok"), ("lab", "cmos_clear", "denied_token")])

    def test_cmos_error_releases_the_line_and_is_not_retried(self):
        self.start_cmos(level="0", fail="set gpiochip0:4 1")
        self.events(clear=True)
        status, body = self.post("/api/cmos-clear", {"confirm_token": self.confirm()})
        self.assertEqual((status, body["error"]), (500, "gpio_error"), body)
        gets = ["get gpiochip0:5"] * 5
        self.assertEqual(self.events(), gets + ["set gpiochip0:4 0", "set gpiochip0:4 1",
                                                "request gpiochip0:4 out=1"])
        self.assertEqual(
            [(row["action"], row["result"]) for row in self.audit_records()],
            [("cmos_clear", "error")])

    def test_cmos_uses_a_fresh_state_not_a_stale_cached_off(self):
        self.start_cmos(level="0")
        self.events(clear=True)
        status, _, body = self.server.request("/api/power/state")
        self.assertEqual((status, json.loads(body)["state"]), (200, "off"))
        # The status cache can still hold that off sample. Replace the input level
        # atomically and make the interlock sample again instead of trusting it.
        self.write_level("1")
        status, body = self.post("/api/cmos-clear", {"confirm_token": self.confirm()})
        self.assertEqual((status, body["error"]), (409, "power_led_on"), body)
        self.assertEqual(self.set_events(), [])
        self.assertEqual([row["result"] for row in self.audit_records()], ["denied_power_on"])

    def test_pinctrl_backend_rejects_chip_pins_before_any_command(self):
        self.start("GPIO_BACKEND=pinctrl\nPOWER_PIN=gpiochip0:3\n")
        self.assertEqual(self.post("/api/power")[0], 503)
        commands = self.server.command_log.read_text() if self.server.command_log.exists() else ""
        self.assertNotIn("pinctrl", commands)
        self.assertEqual(self.events(), [])

    @unittest.skipIf(shutil.which("pinctrl"), "pinctrl is installed, so auto picks it")
    def test_auto_uses_the_character_device_without_pinctrl(self):
        self.start("POWER_PIN=gpiochip0:1\n")
        self.assertEqual(self.events(), ["request gpiochip0:1 out=1"])


class GadgetMediaSwitchTest(unittest.TestCase):
    """An image switch cycles the USB gadget; a failure must not strand keyboard and mouse.

    KVM_TEST_HID_DIR makes the test binary open hidg0/hidg1 there instead of /dev.
    """

    KEY_A = bytes([0, 0, 4, 0, 0, 0, 0, 0])

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="kvm-hidg-")
        self.addCleanup(directory.cleanup)
        self.hid = Path(directory.name)
        self.gadget = self.hid / "gadget"
        self.udcs = self.hid / "udc"
        self.gadget.mkdir()
        (self.udcs / "fake0").mkdir(parents=True)
        (self.gadget / "UDC").write_text("fake0")
        (self.udcs / "fake0" / "state").write_text("configured\n")
        self.create_hid_nodes()
        self.server = ServerFixture(extra_env={
            "KVM_TEST_HID_DIR": str(self.hid),
            "KVM_USB_GADGET_ROOT": str(self.gadget),
            "KVM_UDC_ROOT": str(self.udcs),
        }).start()
        self.addCleanup(self.server.stop)
        (self.server.work / "uploads" / "disk.img").write_bytes(b"disk")

    def create_hid_nodes(self):
        for name in ("hidg0", "hidg1"):
            (self.hid / name).write_bytes(b"")

    def remove_hid_nodes(self):
        for name in ("hidg0", "hidg1"):
            (self.hid / name).unlink()

    def fail_command(self, fragment):
        self.server.env["KVM_TEST_FAIL_COMMAND"] = fragment
        self.server.restart()

    def mount(self, filename="disk.img"):
        status, _, body = self.server.request("/api/mount_file", "POST", {"filename": filename})
        return status, json.loads(body)

    def usb_commands(self):
        if not self.server.command_log.exists():
            return []
        return [line for line in self.server.command_log.read_text().splitlines()
                if not line.startswith("pinctrl ")]

    def audit_results(self):
        path = self.server.root / "audit.jsonl"
        records = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [(record["action"], record["result"]) for record in records]

    def input_ready(self):
        _, _, body = self.server.request("/api/agent/observation")
        return json.loads(body)["input"]["ready"]

    def input_evidence(self):
        _, _, body = self.server.request("/api/agent/observation")
        input_status = json.loads(body)["input"]
        self.assertEqual(input_status["transport"], "gadget")
        return input_status["ready"], input_status["evidence"]

    def write_host_state(self, state):
        (self.udcs / "fake0" / "state").write_text(state + "\n")

    def assert_effect_unobserved(self, evidence):
        self.assertEqual(evidence["target_effect"], {"keystroke": "unobserved", "evidence": None})

    def key_reaches_keyboard(self):
        keyboard = self.hid / "hidg0"
        keyboard.write_bytes(b"")
        ws = WebSocket(self.server.port, "/control")
        try:
            ws.send({"type": "keyboard", "modifiers": 0, "keys": [4]})
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                if self.KEY_A in keyboard.read_bytes():
                    return True
                time.sleep(0.02)
            return False
        finally:
            ws.close()

    def test_keyboard_reaches_the_stand_in_device(self):
        self.assertTrue(self.input_ready())
        self.assertTrue(self.key_reaches_keyboard())

    def test_bound_gadget_without_a_host_is_not_transport_ready(self):
        self.write_host_state("not attached")
        ready, evidence = self.input_evidence()
        self.assertFalse(ready)
        self.assertEqual(evidence["configured_binding"],
                         {"state": "bound", "controller_available": True})
        self.assertEqual(evidence["host_attachment"],
                         {"state": "not attached", "attached": False, "configured": False, "suspended": False})
        self.assertEqual(evidence["local_transport"],
                         {"open": True, "keyboard_open": True, "mouse_open": True})
        self.assertIs(evidence["transport_ready"], False)
        self.assert_effect_unobserved(evidence)

    def test_unavailable_controller_is_separate_from_the_configured_binding(self):
        shutil.rmtree(self.udcs / "fake0")
        ready, evidence = self.input_evidence()
        self.assertFalse(ready)
        self.assertEqual(evidence["configured_binding"],
                         {"state": "bound", "controller_available": False})
        self.assertEqual(evidence["host_attachment"],
                         {"state": "unavailable", "attached": False, "configured": False, "suspended": False})
        self.assertIs(evidence["transport_ready"], False)
        self.assert_effect_unobserved(evidence)

    def test_unbound_and_unknown_state_are_not_flattened_to_detached(self):
        (self.gadget / "UDC").write_text("")
        ready, evidence = self.input_evidence()
        self.assertFalse(ready)
        self.assertEqual(evidence["configured_binding"],
                         {"state": "unbound", "controller_available": True})
        self.assertEqual(evidence["host_attachment"]["state"], "not attached")
        self.assertIs(evidence["transport_ready"], False)

        (self.gadget / "UDC").write_text("fake0")
        (self.udcs / "fake0" / "state").unlink()
        ready, evidence = self.input_evidence()
        self.assertFalse(ready)
        self.assertEqual(evidence["host_attachment"], {
            "state": "unknown", "attached": None, "configured": None, "suspended": None,
        })
        self.assertIsNone(evidence["transport_ready"])
        self.assert_effect_unobserved(evidence)

        self.write_host_state("driver-specific-future-state")
        ready, evidence = self.input_evidence()
        self.assertFalse(ready)
        self.assertEqual(evidence["configured_binding"],
                         {"state": "bound", "controller_available": True})
        self.assertEqual(evidence["host_attachment"], {
            "state": "driver specific future state", "attached": None, "configured": None, "suspended": None,
        })
        self.assertIsNone(evidence["transport_ready"])
        self.assert_effect_unobserved(evidence)

    def test_suspended_and_resumed_gadget_still_do_not_attest_a_keystroke(self):
        self.write_host_state("suspended")
        ready, evidence = self.input_evidence()
        self.assertFalse(ready)
        self.assertEqual(evidence["host_attachment"],
                         {"state": "suspended", "attached": True, "configured": False, "suspended": True})
        self.assertIs(evidence["transport_ready"], False)
        self.assert_effect_unobserved(evidence)

        # Linux exposes no separate "resumed" UDC state: the resumed case is
        # the controller returning to its configured state. Even after a real
        # report reached the gadget endpoint, no layer observed what the
        # target did with it.
        self.write_host_state("configured")
        self.assertTrue(self.key_reaches_keyboard())
        ready, evidence = self.input_evidence()
        self.assertTrue(ready)
        self.assertEqual(evidence["host_attachment"],
                         {"state": "configured", "attached": True, "configured": True, "suspended": False})
        self.assertIs(evidence["transport_ready"], True)
        self.assert_effect_unobserved(evidence)

    def test_close_releases_the_gadget_before_a_reconnected_client_acts(self):
        keyboard = self.hid / "hidg0"
        mouse = self.hid / "hidg1"
        press = bytes([2, 0, 4, 5, 0, 0, 0, 0])
        button_down = bytes([3, 5, 0xFB, 1])
        ws = WebSocket(self.server.port, "/control")
        self.addCleanup(ws.close)
        ws.send({"type": "keyboard", "modifiers": 2, "keys": [4, 5]})
        ws.send({"type": "mouse", "buttons": 3, "movementX": 5, "movementY": -5, "deltaY": 1})

        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and (len(keyboard.read_bytes()) < 8 or len(mouse.read_bytes()) < 4):
            time.sleep(0.02)
        self.assertEqual(keyboard.read_bytes()[:8], press)
        self.assertEqual(mouse.read_bytes()[:4], button_down)

        # Close the only client. The gadget transport has no firmware watchdog,
        # so the all-up reports themselves must be written before a later client
        # is allowed to build on the input state.
        ws.close()
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and (len(keyboard.read_bytes()) < 16 or len(mouse.read_bytes()) < 8):
            time.sleep(0.02)
        self.assertEqual(keyboard.read_bytes()[:16], press + bytes(8))
        self.assertEqual(mouse.read_bytes()[:8], button_down + bytes(4))

        idle_sizes = (len(keyboard.read_bytes()), len(mouse.read_bytes()))
        time.sleep(0.15)
        self.assertEqual((len(keyboard.read_bytes()), len(mouse.read_bytes())), idle_sizes)
        reconnected = WebSocket(self.server.port, "/control")
        self.addCleanup(reconnected.close)
        time.sleep(0.15)
        self.assertEqual((len(keyboard.read_bytes()), len(mouse.read_bytes())), idle_sizes)

        new_press = bytes([0, 0, 30, 0, 0, 0, 0, 0])
        new_move = bytes([0, 2, 0, 0])
        reconnected.send({"type": "keyboard", "modifiers": 0, "keys": [30]})
        reconnected.send({"type": "mouse", "buttons": 0, "movementX": 2})
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and (len(keyboard.read_bytes()) < 24 or len(mouse.read_bytes()) < 12):
            time.sleep(0.02)
        self.assertEqual(keyboard.read_bytes(), press + bytes(8) + new_press)
        self.assertEqual(mouse.read_bytes(), button_down + bytes(4) + new_move)

    def test_board_without_a_usb_gadget_refuses_the_switch_and_keeps_input(self):
        self.server.env["KVM_TEST_NO_USB_GADGET"] = "1"
        self.server.restart()
        for filename in ("disk.img", ""):
            with self.subTest(filename=filename):
                status, body = self.mount(filename)
                self.assertEqual((status, body["status"], body.get("error")),
                                 (503, "error", "usb_gadget_unavailable"))
        # Nothing was unbound, and the keyboard and mouse were never closed.
        self.assertEqual(self.usb_commands(), [])
        self.assertTrue(self.input_ready())
        self.assertTrue(self.key_reaches_keyboard())
        self.assertEqual(self.audit_results(),
                         [("mount_file", "unavailable"), ("unmount_file", "unavailable")])

    def test_failed_lun_write_rebinds_the_gadget_and_keeps_input(self):
        self.fail_command("lun.0/file")
        status, body = self.mount()
        self.assertEqual((status, body["status"], body.get("error"), body.get("input")),
                         (500, "error", "media_unchanged", "ready"))
        self.assertEqual(body["message"],
                         "The media could not be changed; the previous media is still attached")
        commands = self.usb_commands()
        self.assertEqual(len(commands), 3, commands)
        self.assertIn("lun.0/file", commands[1])
        self.assertIn("ls /sys/class/udc", commands[2])
        self.assertTrue(self.input_ready())
        self.assertTrue(self.key_reaches_keyboard())

    def test_failed_rebind_is_retried_and_reported(self):
        self.fail_command("ls /sys/class/udc")
        # An unbound gadget takes its keyboard and mouse device nodes with it.
        self.remove_hid_nodes()
        status, body = self.mount()
        self.assertEqual((status, body["status"], body.get("error"), body.get("input")),
                         (500, "error", "usb_offline", "offline"))
        self.assertEqual(body["message"],
                         "The USB gadget did not come back; the media, keyboard and mouse are offline")
        rebinds = [command for command in self.usb_commands() if "ls /sys/class/udc" in command]
        self.assertEqual(len(rebinds), 2)
        self.assertFalse(self.input_ready())

    def test_failed_unbind_still_switches_and_rebinds(self):
        # The unbind also fails when an earlier switch left the gadget unbound;
        # the rebind is what brings it back.
        self.fail_command("echo '' > /sys/kernel/config/usb_gadget/pikvm/UDC")
        self.assertEqual(self.mount(), (200, {"status": "ok", "mounted": "disk.img"}))
        self.assertEqual(len(self.usb_commands()), 3)
        self.assertTrue(self.key_reaches_keyboard())

    def test_gadget_left_bound_is_not_reported_as_losing_input(self):
        # The unbind and both rebinds fail, so the gadget never went away and its
        # device nodes stay: keyboard and mouse still work.
        self.fail_command("pikvm/UDC")
        status, body = self.mount()
        self.assertEqual((status, body.get("error"), body.get("input")), (500, "usb_offline", "ready"))
        self.assertEqual(body["message"], "The USB gadget could not be rebound, so the media may be "
                                          "offline; keyboard and mouse still work")
        self.assertEqual(len(self.usb_commands()), 4)
        self.assertTrue(self.key_reaches_keyboard())

    def test_switch_that_loses_input_says_so_until_input_is_back(self):
        self.remove_hid_nodes()
        # Twice: the second switch starts with both endpoints closed and must not
        # take that for a board without keyboard and mouse.
        for _ in range(2):
            status, body = self.mount()
            self.assertEqual((status, body["status"], body.get("error"), body.get("mounted"),
                              body.get("input")),
                             (500, "error", "input_offline", "disk.img", "offline"))
            self.assertEqual(body["message"],
                             "The image was mounted, but the keyboard and mouse did not come back")
        self.assertFalse(self.input_ready())
        # Once the device nodes are back, the next key press reopens them.
        self.create_hid_nodes()
        self.assertTrue(self.key_reaches_keyboard())
        self.assertTrue(self.input_ready())
        self.assertEqual(self.mount(), (200, {"status": "ok", "mounted": "disk.img"}))
        # The media did change each time, so the audit log does not call these errors.
        self.assertEqual(self.audit_results(), [("mount_file", "input_offline")] * 2 + [("mount_file", "ok")])

    def test_endpoints_that_never_opened_are_tried_again_only_by_a_switch(self):
        # As on a board without a gadget: input events and status checks do not
        # keep trying to open device nodes that have never existed.
        self.remove_hid_nodes()
        self.server.restart()
        self.create_hid_nodes()
        self.assertFalse(self.input_ready())
        self.assertFalse(self.key_reaches_keyboard())
        self.assertEqual(self.mount(), (200, {"status": "ok", "mounted": "disk.img"}))
        self.assertTrue(self.key_reaches_keyboard())


def nbd_handshake(size, preamble=b"NBDMAGIC", magic=0x00420281861253):
    """The disk client's 152-byte greeting: NBDMAGIC, the old-style magic, size, flags, padding."""
    return preamble + struct.pack("!Q", magic) + struct.pack("!Q", size) + struct.pack("!I", 1) + bytes(124)


class FakeNbdServer:
    """Stands in for the disk client's NBD server.

    The server dials the fixed NBD port; the test binary sends that connection
    to KVM_TEST_NBD_PORT, this server's own free port, so parallel runs do not
    share it. It sends the disk client's fixed hybrid 152-byte greeting — the
    ASCII NBDMAGIC preamble, then the old-style magic, size, flags and padding —
    and holds each connection open until closed, which is when the server's
    NBD_DO_IT stand-in returns.
    """

    def __init__(self, dual_stack=False):
        if dual_stack:
            # IPv6, and IPv4 as ::ffff:a.b.c.d, on one port.
            self.listener = socket.socket(socket.AF_INET6)
            self.listener.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            self.listener.bind(("::", 0))
        else:
            self.listener = socket.socket()
            self.listener.bind(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.listener.listen(4)
        self.listener.settimeout(0.1)
        self.connections = []
        self.image = None
        # The local address each connection was dialled at, and where it came from.
        self.dialled = []
        self.callers = []
        # Called when the server cuts a connection (NBD_DISCONNECT shuts its socket).
        self.on_disconnect = None
        self.running = True
        self.handshake = nbd_handshake(512)
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        while self.running:
            try:
                connection, _ = self.listener.accept()
            except (socket.timeout, OSError):
                continue
            connection.sendall(self.handshake)
            self.dialled.append(connection.getsockname())
            self.callers.append(connection.getpeername())
            self.connections.append(connection)
            threading.Thread(target=self.watch, args=(connection,), daemon=True).start()

    def watch(self, connection):
        try:
            if self.image is not None:
                request = connection.recv(28, socket.MSG_WAITALL)
                if request != struct.pack("!IIQQI", 0x25609513, 0, 1, 0, 512):
                    connection.close()
                    return
                connection.sendall(struct.pack("!IIQ", 0x67446698, 0, 1) + self.image.read_bytes())
            while connection.recv(4096):
                pass
        except OSError:
            return
        if self.on_disconnect:
            self.on_disconnect()

    def close_connections(self):
        for connection in self.connections:
            # shutdown first: a plain close leaves the socket open while the
            # watching thread is still blocked reading it.
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            connection.close()

    def close(self):
        self.running = False
        self.thread.join(timeout=5)
        self.close_connections()
        self.listener.close()


class NetworkDriveFixture(unittest.TestCase):
    """A server with a stand-in /dev/nbd0 and NBD server, and a connected disk client."""

    extra_env = {}
    # What the stand-in disk client offers; a path it did not list cannot be mounted.
    drives = [{"path": "/dev/sdb", "label": "Fixture disk B"}, {"path": "/dev/sdc", "label": "Fixture disk C"},
              {"path": 'E:\\ "x"', "label": "Fixture volume"}]

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="kvm-nbd-")
        self.addCleanup(directory.cleanup)
        device = Path(directory.name) / "nbd0"
        device.write_bytes(bytes(512))
        self.device = device
        self.tokens = device.with_name("hub-tokens")
        self.nbd = FakeNbdServer()
        self.addCleanup(self.nbd.close)
        self.server = ServerFixture(extra_env={"KVM_TEST_NBD_DEVICE": str(device),
                                               "KVM_HUB_TOKENS": str(self.tokens),
                                               "KVM_TEST_NBD_PORT": str(self.nbd.port), **self.extra_env}).start()
        self.addCleanup(self.server.stop)
        self.client = WebSocket(self.server.port, "/ws/client")
        self.addCleanup(self.client.close)
        self.assertEqual(self.client.receive(), {"cmd": "list"})
        self.list_drives(self.drives)

    def list_drives(self, drives, client=None):
        """Answer the server's list request, and wait until it has the answer."""
        (client or self.client).send({"type": "drives", "data": drives})
        self.wait_for(lambda: self.json_request("/api/drives")[1]["drives"] == drives)

    def json_request(self, *args, **kwargs):
        status, _, body = self.server.request(*args, **kwargs)
        return status, json.loads(body)

    def wait_for(self, predicate, timeout=10):
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() > deadline:
                self.fail("timed out waiting for the network drive")
            time.sleep(0.02)

    def command(self):
        """The client's next command, past the list requests that /api/drives sends."""
        while True:
            message = self.client.receive()
            if message != {"cmd": "list"}:
                return message

    def mounted(self):
        return self.json_request("/api/drives")[1]["mounted"]

    def lun_writes(self):
        if not self.server.command_log.exists():
            return []
        return [line for line in self.server.command_log.read_text().splitlines() if "lun.0/file" in line]


class RevokedDriveTest(NetworkDriveFixture):
    """Token lifetime with a simulated kernel and disposable read-only image."""

    extra_env = {"KVM_TEST_NBD_READ_SECTOR": "1"}

    def issue(self, access="nbd"):
        token = "khub_" + os.urandom(32).hex()
        digest = hashlib.sha256(token.encode()).hexdigest()
        temporary = self.tokens.with_suffix(".tmp")
        temporary.write_text(f"test:{digest}:{access}:0\n")
        temporary.replace(self.tokens)
        return token

    def connect(self, token):
        ws = WebSocket(self.server.port, "/ws/client",
                       ["X-KVM-NBD-Authorized: yes", "Authorization: Bearer " + token])
        self.addCleanup(ws.close)
        self.assertEqual(ws.receive(), {"cmd": "list"})
        self.client = ws
        self.list_drives([{"path": str(self.image)}])
        return self.json_request("/api/drives")[1]["client"]

    def setUp(self):
        super().setUp()
        self.image = self.tokens.with_name("read-only.img")
        self.contents = os.urandom(512)
        self.image.write_bytes(self.contents)
        self.image.chmod(0o400)
        self.nbd.image = self.image
        self.token = self.issue()
        self.number = self.connect(self.token)
        self.disconnects = []
        self.nbd.on_disconnect = lambda: self.disconnects.append(self.lun_writes())

    def request_drive(self):
        self.assertEqual(self.json_request("/api/mount", "POST", {"client": self.number,
                                                                   "path": str(self.image)})[0], 200)
        self.assertEqual(self.command()["cmd"], "serve")

    def mount_drive(self):
        self.request_drive()
        self.client.send({"type": "ready"})
        self.wait_for(self.mounted)
        self.wait_for(lambda: self.device.read_bytes() == self.contents)

    def expect_ejected(self):
        self.wait_for(lambda: self.disconnects, timeout=5)
        self.assertTrue(self.disconnects[0][-1].startswith("echo > "), self.disconnects)
        self.assertFalse(self.mounted())
        self.assertEqual(self.image.read_bytes(), self.contents)

    def test_timer_retires_mounted_drive_and_inventory(self):
        self.mount_drive()
        self.tokens.write_text("")
        self.expect_ejected()  # no polling the API to trigger the timer
        listing = self.json_request("/api/drives")[1]
        self.assertEqual((listing["client"], listing["connected"], listing["drives"]), (0, False, []))
        audit = Path(self.server.env["KVM_AUDIT_PATH"]).read_text()
        self.assertFalse(self.token in audit or hashlib.sha256(self.token.encode()).hexdigest() in audit,
                         "disk credential material in audit")

    def test_control_loss_preserves_data_but_rotation_retires_only_its_owner(self):
        self.mount_drive()
        self.client.close()
        self.wait_for(lambda: not self.json_request("/api/drives")[1]["connected"])
        time.sleep(1.2)  # past a recheck with the original token still allowed
        self.assertTrue(self.mounted())
        self.assertFalse(self.disconnects)
        new_number = self.connect(self.issue("control"))
        self.expect_ejected()
        self.assertNotEqual(new_number, self.number)
        self.assertEqual(self.json_request("/api/drives")[1]["client"], new_number)
        stale = {"path": str(self.image), "client": self.number}
        self.assertEqual(self.json_request("/api/mount", "POST", stale)[0], 409)
        self.wait_for(lambda: self.json_request("/api/mount", "POST", dict(stale, client=new_number))[0] == 200)
        self.assertEqual(self.command()["cmd"], "serve")  # no stop sent to the replacement
        self.assertEqual(self.json_request("/api/unmount", "POST")[0], 200)

    def test_losing_the_store_after_control_loss_still_ejects_the_detached_drive(self):
        self.mount_drive()
        self.client.close()
        self.wait_for(lambda: not self.json_request("/api/drives")[1]["connected"])
        self.tokens.unlink()
        self.expect_ejected()

    def test_revoking_a_replacement_does_not_eject_the_previous_clients_drive(self):
        self.mount_drive()
        original = self.tokens.read_text()
        other = "khub_" + os.urandom(32).hex()
        self.tokens.write_text(original + "other:" + hashlib.sha256(other.encode()).hexdigest() + ":full:0\n")
        self.connect(other)
        self.tokens.write_text(original)
        self.wait_for(lambda: not self.json_request("/api/drives")[1]["connected"])
        self.assertTrue(self.mounted())
        self.assertEqual(self.disconnects, [])
        self.tokens.write_text("")
        self.expect_ejected()

    def test_downgraded_pending_request_cannot_start_on_late_ready(self):
        self.request_drive()
        self.tokens.write_text(self.tokens.read_text().replace(":nbd:", ":read:"))
        self.client.send({"type": "ready"})
        self.wait_for(lambda: not self.json_request("/api/drives")[1]["connected"])
        self.assertEqual(self.nbd.connections, [])
        self.assertEqual(self.lun_writes(), [])
        with self.assertRaisesRegex(AssertionError, "401"):
            self.connect(self.token)


class NetworkDriveSessionTest(NetworkDriveFixture):
    """One network drive at a time on /dev/nbd0, with a stand-in device and NBD server."""

    def test_nbd_handshake_magic_and_size_are_verified(self):
        cases = [
            ("bad preamble", nbd_handshake(512, preamble=b"NOTMAGIC")),
            ("bad old-style magic", nbd_handshake(512, magic=0x00420281861254)),
            ("zero size", nbd_handshake(0)),
            ("absurd size", nbd_handshake((1 << 54) + 512)),
        ]
        disconnects = []
        self.nbd.on_disconnect = lambda: disconnects.append(True)

        def serve_command():
            while True:
                message = self.command()
                if message.get("cmd") == "serve":
                    return message

        for name, handshake in cases:
            with self.subTest(name):
                disconnects.clear()
                self.nbd.handshake = handshake
                self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/sdb"}),
                                 (200, {"status": "init"}))
                self.assertEqual(serve_command(), {"cmd": "serve", "path": "/dev/sdb"})
                self.client.send({"type": "ready"})
                self.wait_for(lambda: disconnects, timeout=3)
                self.assertFalse(self.mounted())

    def test_mount_needs_a_path_string(self):
        for body in ({}, {"path": 5}, {"path": None}, {"path": ""}, {"path": ["/dev/sdb"]}):
            with self.subTest(body=body):
                self.assertEqual(self.json_request("/api/mount", "POST", body),
                                 (400, {"error": "path must be a non-empty string"}))
        # None of those reached the client: the next thing it hears is a valid request.
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": 'E:\\ "x"'}),
                         (200, {"status": "init"}))
        self.assertEqual(self.command(), {"cmd": "serve", "path": 'E:\\ "x"'})

    def test_only_a_drive_the_client_listed_is_mounted(self):
        # The client opens the path it is sent read-write, as root or Administrator: a path it did
        # not offer could be any file on that PC.
        unlisted = (409, {"error": "unlisted",
                          "message": "That drive is not in the disk client's list; refresh the drive list"})
        for path in ("/etc/shadow", "/dev/sd", "/dev/sdbb", "/dev/sdb/", "/DEV/SDB", " /dev/sdb", "path", "label",
                     "Fixture disk B", "[", "/dev/sdb\"}, {\"path\": \"/etc/shadow"):
            with self.subTest(path=path):
                self.assertEqual(self.json_request("/api/mount", "POST", {"path": path}), unlisted)
        # A refusal does not take the device: none of those reached the client, and a listed drive
        # is still mounted, under exactly the name the client gave it.
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/sdb"}), (200, {"status": "init"}))
        self.assertEqual(self.command(), {"cmd": "serve", "path": "/dev/sdb"})
        self.assertEqual(self.json_request("/api/unmount", "POST"), (200, {"status": "ok"}))
        self.assertEqual(self.command(), {"cmd": "stop"})
        records = [json.loads(line) for line in Path(self.server.env["KVM_AUDIT_PATH"]).read_text().splitlines()]
        refused = [record for record in records if record["action"] == "mount" and record["result"] == "unlisted"]
        self.assertEqual(len(refused), 11)
        self.assertEqual(refused[0]["target"], "/etc/shadow")

        # The list is the client's latest: a drive it no longer offers is refused, a new one is not.
        self.list_drives([{"path": "/dev/sdd", "label": "Another disk"}])
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/sdb"}), unlisted)
        self.wait_for(lambda: self.json_request("/api/mount", "POST", {"path": "/dev/sdd"})[0] == 200)
        self.assertEqual(self.command(), {"cmd": "serve", "path": "/dev/sdd"})
        self.assertEqual(self.json_request("/api/unmount", "POST"), (200, {"status": "ok"}))
        self.assertEqual(self.command(), {"cmd": "stop"})

        # Malformed replacement lists are ignored rather than cached; the
        # last-good-list regression lives in KvmApiTest.

    def test_a_client_that_has_not_listed_its_drives_serves_nothing(self):
        successor = WebSocket(self.server.port, "/ws/client")
        self.addCleanup(successor.close)
        self.assertEqual(successor.receive(), {"cmd": "list"})
        # The previous client's list went with it.
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/sdb"})[0], 409)
        self.list_drives([{"path": "/dev/sdb"}], successor)
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/sdb"}), (200, {"status": "init"}))
        while (message := successor.receive()) == {"cmd": "list"}:
            pass
        self.assertEqual(message, {"cmd": "serve", "path": "/dev/sdb"})

    def test_second_mount_is_refused_while_a_drive_is_active(self):
        busy = (409, {"error": "busy",
                      "message": "A network drive is already mounted or being mounted; unmount it first"})
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/sdb"}),
                         (200, {"status": "init"}))
        self.assertEqual(self.command(), {"cmd": "serve", "path": "/dev/sdb"})
        # Requested but not yet served: still one at a time.
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/sdc"}), busy)

        # A repeated ready must not start a second NBD session on the same device
        # (counted below, once the session has ended).
        self.client.send({"type": "ready"})
        self.client.send({"type": "ready"})
        self.wait_for(self.mounted)
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/sdc"}), busy)

        # Unmounting ends the session; the drive is ejected and a new mount may start.
        self.assertEqual(self.json_request("/api/unmount", "POST"), (200, {"status": "ok"}))
        self.assertEqual(self.command(), {"cmd": "stop"})
        eject = "echo > /sys/kernel/config/usb_gadget/pikvm/functions/mass_storage.usb0/lun.0/file"
        self.wait_for(lambda: self.lun_writes()[-1] == eject)
        self.assertFalse(self.mounted())
        self.wait_for(lambda: self.json_request("/api/mount", "POST", {"path": "/dev/sdc"})[0] == 200)
        self.assertEqual(self.command(), {"cmd": "serve", "path": "/dev/sdc"})
        # Both readies were handled before the unmount, and a session from either has
        # connected and ended by now: there was only the one.
        self.assertEqual(len(self.nbd.connections), 1)

    def test_unmount_ejects_the_drive_before_disconnecting_it(self):
        # Ejecting flushes the target's last writes through NBD, so the drive
        # must leave the gadget while its NBD connection is still up.
        lun_writes_at_disconnect = []
        self.nbd.on_disconnect = lambda: lun_writes_at_disconnect.append(self.lun_writes())
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/sdb"})[0], 200)
        self.assertEqual(self.command(), {"cmd": "serve", "path": "/dev/sdb"})
        self.client.send({"type": "ready"})
        self.wait_for(self.mounted)
        self.assertEqual(self.json_request("/api/unmount", "POST"), (200, {"status": "ok"}))
        self.assertEqual(self.command(), {"cmd": "stop"})
        self.wait_for(lambda: lun_writes_at_disconnect)
        eject = "echo > /sys/kernel/config/usb_gadget/pikvm/functions/mass_storage.usb0/lun.0/file"
        self.assertEqual(lun_writes_at_disconnect[0][-1], eject)
        self.assertFalse(self.mounted())

    def test_drive_ending_after_another_image_was_mounted_leaves_that_image(self):
        (self.server.work / "uploads" / "disk.img").write_bytes(b"disk")
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/sdb"})[0], 200)
        self.assertEqual(self.command(), {"cmd": "serve", "path": "/dev/sdb"})
        self.client.send({"type": "ready"})
        self.wait_for(self.mounted)
        # An uploaded image replaces the network drive as the gadget's media.
        self.assertEqual(self.json_request("/api/mount_file", "POST", {"filename": "disk.img"}),
                         (200, {"status": "ok", "mounted": "disk.img"}))
        self.assertFalse(self.mounted())
        # The disk client stops serving; the drive's cleanup must not eject the image.
        self.nbd.close_connections()
        self.wait_for(lambda: self.json_request("/api/mount", "POST", {"path": "/dev/sdb"})[0] == 200)
        self.assertEqual(self.lun_writes()[-1], "echo 'uploads/disk.img' > /sys/kernel/config/usb_gadget/"
                                                "pikvm/functions/mass_storage.usb0/lun.0/file")
        self.assertFalse(self.mounted())

    def test_unmount_before_the_client_answers_frees_the_device(self):
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/sdb"})[0], 200)
        self.assertEqual(self.command(), {"cmd": "serve", "path": "/dev/sdb"})
        self.assertEqual(self.json_request("/api/unmount", "POST")[0], 200)
        self.assertEqual(self.command(), {"cmd": "stop"})
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/sdb"})[0], 200)
        # So does the client going away before it answers.
        self.client.close()
        self.wait_for(lambda: not self.json_request("/api/drives")[1]["connected"])
        replacement = WebSocket(self.server.port, "/ws/client")
        self.addCleanup(replacement.close)
        self.assertEqual(replacement.receive(), {"cmd": "list"})
        self.wait_for(lambda: self.json_request("/api/drives")[1]["connected"])
        self.list_drives(self.drives, replacement)
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/sdb"})[0], 200)


    def test_the_drive_is_served_from_this_tests_nbd_server_while_the_nbd_port_is_taken(self):
        # Another run's stand-in, or a real disk client, may hold the NBD port.
        taken = socket.socket()
        self.addCleanup(taken.close)
        try:
            taken.bind(("127.0.0.1", 10809))
            taken.listen(1)
        except OSError:
            pass  # held already: just as good
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/sdb"})[0], 200)
        self.assertEqual(self.command(), {"cmd": "serve", "path": "/dev/sdb"})
        self.client.send({"type": "ready"})
        self.wait_for(self.mounted)
        self.assertEqual(len(self.nbd.connections), 1)

    def test_ready_without_a_mount_request_is_ignored(self):
        self.client.send({"type": "ready"})
        time.sleep(0.3)
        self.assertEqual(self.nbd.connections, [])
        self.assertFalse(self.mounted())
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/sdb"}),
                         (200, {"status": "init"}))
        self.assertEqual(self.command(), {"cmd": "serve", "path": "/dev/sdb"})

    def test_client_that_cannot_serve_frees_the_device(self):
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/sdb"})[0], 200)
        self.assertEqual(self.command(), {"cmd": "serve", "path": "/dev/sdb"})
        # The drive is in use on the client's PC: it says so instead of "ready".
        self.client.send({"type": "error", "message": "Cannot open the drive"})
        self.wait_for(lambda: self.json_request("/api/mount", "POST", {"path": "/dev/sdc"})[0] == 200)
        self.assertEqual(self.command(), {"cmd": "serve", "path": "/dev/sdc"})


class NetworkDriveFlushTest(NetworkDriveFixture):
    """The drive's cached writes reach the disk client before it is disconnected, or it says not."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="kvm-nbd-flush-")
        self.addCleanup(directory.cleanup)
        self.fail_flush, self.hang_flush, self.hang_delay = (
            Path(directory.name) / name for name in ("fail", "hang", "delay"))
        self.extra_env = {"KVM_NBD_FLUSH_TIMEOUT_MS": "1500", "KVM_TEST_NBD_FLUSH_FAIL": str(self.fail_flush),
                          "KVM_TEST_NBD_FLUSH_HANG": str(self.hang_flush),
                          "KVM_TEST_USLEEP_BLOCK": str(self.hang_delay)}
        super().setUp()
        self.disconnects = []  # the commands run by the time of each disconnect
        self.nbd.on_disconnect = lambda: self.disconnects.append(self.commands())
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/sdb"})[0], 200)
        self.assertEqual(self.command(), {"cmd": "serve", "path": "/dev/sdb"})
        self.client.send({"type": "ready"})
        self.wait_for(self.mounted)

    def commands(self):
        return self.server.command_log.read_text().splitlines()

    def unmount(self):
        self.assertEqual(self.json_request("/api/unmount", "POST"), (200, {"status": "ok"}))
        self.assertEqual(self.command(), {"cmd": "stop"})

    def unflushed(self):
        return self.json_request("/api/drives")[1].get("unflushed", False)

    def flush_results(self):
        records = [json.loads(line) for line in Path(self.server.env["KVM_AUDIT_PATH"]).read_text().splitlines()]
        return [record["result"] for record in records if record["action"] == "disk_flush"]

    def assert_flushed_between_eject_and_disconnect(self, commands):
        ejected = max(i for i, line in enumerate(commands) if line.startswith("echo > ") and "lun.0/file" in line)
        self.assertIn("nbd flush", commands[ejected:], commands)

    def mount_again(self):
        self.wait_for(lambda: self.json_request("/api/mount", "POST", {"path": "/dev/sdc"})[0] == 200)
        self.assertEqual(self.command(), {"cmd": "serve", "path": "/dev/sdc"})
        self.assertFalse(self.unflushed())

    def test_unmount_flushes_after_the_eject_and_before_the_disconnect(self):
        self.unmount()
        self.wait_for(lambda: self.disconnects)
        self.assert_flushed_between_eject_and_disconnect(self.disconnects[0])
        self.assertFalse(self.unflushed())
        self.assertEqual(self.flush_results(), [])

    def test_a_failed_flush_is_reported_and_still_disconnects(self):
        self.fail_flush.touch()
        self.unmount()
        self.wait_for(lambda: self.disconnects)
        self.assertTrue(self.unflushed())
        self.assertEqual(self.flush_results(), ["failed"])
        self.mount_again()

    def test_a_client_that_hangs_the_flush_is_cut_off(self):
        self.hang_flush.touch()
        started = time.monotonic()
        self.unmount()
        self.assertLess(time.monotonic() - started, 1)
        self.wait_for(lambda: self.disconnects)
        self.assertGreater(time.monotonic() - started, 1.2)
        self.wait_for(self.unflushed)
        self.assertEqual(self.flush_results(), ["timeout"])
        self.mount_again()

    def test_a_client_that_hangs_the_eject_is_cut_off(self):
        self.hang_delay.touch()  # the gadget switch stops part way, as it would on stuck I/O
        self.addCleanup(self.hang_delay.unlink, missing_ok=True)
        self.unmount()
        self.wait_for(lambda: self.disconnects, timeout=4)
        self.assertNotIn("nbd flush", self.disconnects[0])
        self.hang_delay.unlink()
        self.wait_for(self.unflushed)
        self.assertEqual(self.flush_results(), ["timeout"])
        self.mount_again()

    def test_a_lost_connection_is_reported(self):
        self.nbd.close_connections()
        self.wait_for(self.unflushed)
        self.assertEqual(self.flush_results(), ["connection_lost"])
        self.mount_again()

    def test_stopping_the_server_flushes_the_drive(self):
        started = time.monotonic()
        self.server._stop_process()
        self.assertLess(time.monotonic() - started, 5)
        self.wait_for(lambda: self.disconnects)
        self.assert_flushed_between_eject_and_disconnect(self.disconnects[0])
        self.assertEqual(self.flush_results(), [])

    def test_stopping_the_server_does_not_wait_for_a_hung_client(self):
        self.hang_flush.touch()
        started = time.monotonic()
        self.server._stop_process()
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(self.flush_results(), ["timeout"])


class UnreachableDiskClientTest(NetworkDriveFixture):
    """A disk client whose NBD port drops packets, as behind a firewall.

    A listener with a full accept queue stands in for it: Linux drops further
    SYNs, so connect() neither succeeds nor is refused.
    """

    def setUp(self):
        self.listener = socket.socket()
        self.addCleanup(self.listener.close)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(0)
        self.fillers = []
        for _ in range(3):
            filler = socket.socket()
            self.addCleanup(filler.close)
            filler.setblocking(False)
            filler.connect_ex(self.listener.getsockname())
            self.fillers.append(filler)
        time.sleep(0.3)
        self.extra_env = {"KVM_TEST_NBD_PORT": str(self.listener.getsockname()[1])}
        super().setUp()

    def mount(self):
        return self.json_request("/api/mount", "POST", {"path": "/dev/sdb"})[0]

    def start_dialling(self):
        self.assertEqual(self.mount(), 200)
        self.assertEqual(self.command(), {"cmd": "serve", "path": "/dev/sdb"})
        self.client.send({"type": "ready"})
        self.wait_for(lambda: "NBD Thread: Connecting to" in self.log())

    def log(self):
        return (self.server.root / "kvm-web.log").read_text(encoding="utf-8", errors="replace")

    def test_the_server_gives_up_and_tells_the_client_to_stop(self):
        started = time.monotonic()
        self.start_dialling()
        self.assertEqual(self.mount(), 409)
        self.client.sock.settimeout(20)
        self.assertEqual(self.command(), {"cmd": "stop"})
        self.assertGreater(time.monotonic() - started, 8)
        self.assertLess(time.monotonic() - started, 18)
        self.assertGreaterEqual(self.log().count("failed: Connection timed out"), 3)
        self.assertEqual(self.mount(), 200)
        self.assertEqual(self.command(), {"cmd": "serve", "path": "/dev/sdb"})

    def test_unmount_stops_the_dialling(self):
        self.start_dialling()
        self.assertEqual(self.json_request("/api/unmount", "POST")[0], 200)
        self.assertEqual(self.command(), {"cmd": "stop"})
        started = time.monotonic()
        self.wait_for(lambda: self.mount() == 200, timeout=5)
        self.assertLess(time.monotonic() - started, 1.5)

    def test_a_replacement_client_is_not_told_to_stop(self):
        self.start_dialling()
        replacement = WebSocket(self.server.port, "/ws/client")
        self.addCleanup(replacement.close)
        self.assertEqual(replacement.receive(), {"cmd": "list"})
        self.wait_for(lambda: "Failed to connect after retries" in self.log(), timeout=20)
        time.sleep(1.5)  # past the one-second check that sends the stop
        self.client = replacement
        self.list_drives(self.drives)
        self.assertEqual(self.mount(), 200)
        self.assertEqual(self.command(), {"cmd": "serve", "path": "/dev/sdb"})

    def test_a_port_that_opens_late_is_still_reached(self):
        self.start_dialling()
        time.sleep(2.5)  # past the first try's limit
        self.listener.settimeout(8)
        for _ in range(8):  # empty the queue until the server's own connection turns up
            connection, address = self.listener.accept()
            self.addCleanup(connection.close)
            if address not in [filler.getsockname() for filler in self.fillers]:
                break
        else:
            self.fail("the server never connected")
        connection.sendall(nbd_handshake(512))
        self.wait_for(self.mounted)


class UnansweredMountTest(NetworkDriveFixture):
    """A client that never answers a mount request does not block mounts for good."""

    extra_env = {"KVM_NBD_REQUEST_TIMEOUT_MS": "800"}

    def test_unanswered_request_expires(self):
        busy = 409
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/sdb"})[0], 200)
        self.assertEqual(self.command(), {"cmd": "serve", "path": "/dev/sdb"})
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/sdc"})[0], busy)
        time.sleep(1)
        self.assertEqual(self.json_request("/api/mount", "POST", {"path": "/dev/sdc"}),
                         (200, {"status": "init"}))
        self.assertEqual(self.command(), {"cmd": "serve", "path": "/dev/sdc"})


def link_local_address():
    """An interface's link-local IPv6 address and the interface, or None."""
    try:
        lines = Path("/proc/net/if_inet6").read_text().splitlines()
    except OSError:
        return None
    for line in lines:
        address, _index, _prefix, scope, flags, name = line.split()
        # Link scope, and not tentative or failed duplicate detection.
        if name != "lo" and int(scope, 16) == 0x20 and not int(flags, 16) & 0x48:
            return str(ipaddress.IPv6Address(bytes.fromhex(address))), name
    return None


class NetworkDriveAddressTest(unittest.TestCase):
    """The server dials the disk client at the address Caddy names, in any IPv4 or IPv6 form."""

    def dial(self, client_ip, hub_ip=None, nbd_out=None):
        """Mount a drive for a client Caddy names as client_ip (None: no header).

        Returns the local address the stand-in NBD server was dialled at, and
        the server's log."""
        directory = tempfile.TemporaryDirectory(prefix="kvm-nbd-")
        self.addCleanup(directory.cleanup)
        device = Path(directory.name) / "nbd0"
        device.write_bytes(bytes(512))
        nbd = FakeNbdServer(dual_stack=True)
        self.addCleanup(nbd.close)
        server = ServerFixture(extra_env={"KVM_TEST_NBD_DEVICE": str(device),
                                          "KVM_TEST_NBD_PORT": str(nbd.port)}).start()
        self.addCleanup(server.stop)
        headers = [] if client_ip is None else [f"X-KVM-Client-IP: {client_ip}"]
        if hub_ip is not None:
            headers.append(f"X-KVM-Hub-IP: {hub_ip}")
        if nbd_out is not None:
            nbd_out.append(nbd)
        client = WebSocket(server.port, "/ws/client", headers=headers)
        self.addCleanup(client.close)
        self.assertEqual(client.receive(), {"cmd": "list"})
        drives = [{"path": "/dev/sdb", "label": "Fixture disk"}]
        client.send({"type": "drives", "data": drives})
        deadline = time.monotonic() + 10
        while json.loads(server.request("/api/drives")[2])["drives"] != drives:
            if time.monotonic() > deadline:
                self.fail("the server never took the client's drive list")
            time.sleep(0.02)
        status, _, _ = server.request("/api/mount", "POST", {"path": "/dev/sdb"})
        self.assertEqual(status, 200)
        while (message := client.receive()) == {"cmd": "list"}:
            pass
        self.assertEqual(message, {"cmd": "serve", "path": "/dev/sdb"})
        client.send({"type": "ready"})
        deadline = time.monotonic() + 10
        while not nbd.dialled:
            if time.monotonic() > deadline:
                self.fail("the server never dialled the stand-in NBD server")
            time.sleep(0.02)
        log = (server.root / "kvm-web.log").read_text(encoding="utf-8", errors="replace")
        return nbd.dialled[0], log

    def test_ipv4_and_ipv6_literals(self):
        for client_ip, dialled in (("127.0.0.1", "::ffff:127.0.0.1"), ("::1", "::1"),
                                   ("[::1]", "::1"), ("0:0:0:0:0:0:0:1", "::1")):
            with self.subTest(client_ip=client_ip):
                self.assertEqual(self.dial(client_ip)[0][0], dialled)

    def test_ipv4_mapped_address_is_dialled_over_ipv4(self):
        for client_ip in ("::ffff:127.0.0.1", "[::FFFF:127.0.0.1]", "::ffff:7f00:1"):
            with self.subTest(client_ip=client_ip):
                dialled, log = self.dial(client_ip)
                self.assertEqual(dialled[0], "::ffff:127.0.0.1")
                self.assertIn("NBD Thread: Connecting to 127.0.0.1 port 10809", log)

    def test_link_local_address_with_its_zone(self):
        found = link_local_address()
        if found is None:
            self.skipTest("no interface with a usable link-local IPv6 address")
        address, interface = found
        index = socket.if_nametoindex(interface)
        for client_ip in (f"{address}%{interface}", f"[{address}%{index}]"):
            with self.subTest(client_ip=client_ip):
                dialled, log = self.dial(client_ip)
                self.assertEqual(ipaddress.IPv6Address(dialled[0].split("%")[0]),
                                 ipaddress.IPv6Address(address))
                self.assertEqual(dialled[3], index)
                self.assertIn(f"NBD Thread: Connecting to {address}%{index} port 10809", log)

    def test_the_connection_back_leaves_from_the_address_the_client_reached(self):
        # The disk client accepts NBD only from the hub's address it reached; an IPv6 hub has several
        # (privacy addresses), so kvm-web dials from the one Caddy names in X-KVM-Hub-IP.
        cases = [("127.0.0.1", "127.0.0.2", "::ffff:127.0.0.2"), ("::1", "::1", "::1"),
                 ("127.0.0.1", "{http.request.local.host}", None), ("127.0.0.1", "::1", None)]
        for client_ip, hub_ip, caller in cases:
            with self.subTest(hub_ip=hub_ip):
                servers = []
                _, log = self.dial(client_ip, hub_ip, servers)
                if caller is None:   # unusable, or the other family: the kernel chooses, as before
                    self.assertNotIn("Dialling from", log)
                else:
                    self.assertEqual(servers[0].callers[0][0], caller)
                    self.assertIn(f"NBD Thread: Dialling from {hub_ip.removeprefix('::ffff:')}", log)
        # A client that reached kvm-web directly: the connection's own end.
        servers = []
        _, log = self.dial(None, None, servers)
        self.assertIn("NBD Thread: Dialling from 127.0.0.1", log)

    def test_unusable_header_falls_back_to_the_peer(self):
        for client_ip in ("not-an-address", "127.0.0.1%eth0", "::1%no-such-interface",
                          "::ffff:127.0.0.1%1", "[127.0.0.1]:5", "1.2.3"):
            with self.subTest(client_ip=client_ip):
                dialled, log = self.dial(client_ip)
                self.assertEqual(dialled[0], "::ffff:127.0.0.1")
                self.assertIn("Ignoring X-KVM-Client-IP", log)
        dialled, log = self.dial(None)
        self.assertEqual(dialled[0], "::ffff:127.0.0.1")
        self.assertNotIn("Ignoring X-KVM-Client-IP", log)


class StalledTargetTest(unittest.TestCase):
    """A target that stops taking keyboard and mouse reports must not freeze the server.

    The stand-in endpoints are FIFOs whose reader never reads, with a one-page
    buffer: once it fills, a blocking write would never return.
    """

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="kvm-hidg-stall-")
        self.addCleanup(directory.cleanup)
        self.hid = Path(directory.name)
        self.readers = {}
        for name in ("hidg0", "hidg1"):
            os.mkfifo(self.hid / name)
            reader = os.open(self.hid / name, os.O_RDONLY | os.O_NONBLOCK)
            fcntl.fcntl(reader, fcntl.F_SETPIPE_SZ, 4096)
            self.readers[name] = reader
        self.addCleanup(self.close_readers)
        self.server = ServerFixture(extra_env={"KVM_TEST_HID_DIR": str(self.hid)}).start()
        self.addCleanup(self.server.stop)

    def close_readers(self):
        # Tests may close a reader (the host going away) and open another; the
        # current value in the dict is what needs closing, and only once.
        for name, fd in self.readers.items():
            if fd < 0:
                continue
            try:
                os.close(fd)
            except OSError:
                pass
            self.readers[name] = -1

    def drain(self, name):
        data = b""
        while True:
            try:
                chunk = os.read(self.readers[name], 65536)
            except BlockingIOError:
                return data
            if not chunk:
                return data
            data += chunk

    def test_absolute_pointer_messages_are_ignored_by_the_gadget(self):
        # The gadget's mouse is relative; an absolute position has nowhere to go.
        ws = WebSocket(self.server.port, "/control")
        self.addCleanup(ws.close)
        self.drain("hidg1")
        ws.send({"type": "mouse_abs", "x": 100, "y": 100, "buttons": 1})
        ws.send({"type": "mouse", "movementX": 3})
        deadline = time.monotonic() + 2
        received = b""
        while time.monotonic() < deadline and len(received) < 4:
            received += self.drain("hidg1")
            time.sleep(0.02)
        self.assertEqual(received, bytes([0, 3, 0, 0]))

    def test_server_keeps_answering_when_the_target_stops_reading(self):
        ws = WebSocket(self.server.port, "/control")
        self.addCleanup(ws.close)
        # 8-byte keyboard and 4-byte mouse reports: far more than the buffers hold.
        for index in range(1200):
            ws.send({"type": "keyboard", "modifiers": 0, "keys": [4 + index % 20]})
            ws.send({"type": "mouse", "movementX": 1})
        started = time.monotonic()
        status, _, _ = self.server.request("/api/files")
        self.assertEqual(status, 200)
        self.assertLess(time.monotonic() - started, 3)
        # Reports were dropped, not queued without limit, and the endpoints stay open:
        # once the target reads again, new input reaches it.
        self.assertLessEqual(len(self.drain("hidg0")), 4096)
        self.drain("hidg1")
        ws.send({"type": "keyboard", "modifiers": 0, "keys": [30]})
        deadline = time.monotonic() + 2
        received = b""
        while time.monotonic() < deadline and bytes([0, 0, 30, 0, 0, 0, 0, 0]) not in received:
            received += self.drain("hidg0")
            time.sleep(0.02)
        self.assertIn(bytes([0, 0, 30, 0, 0, 0, 0, 0]), received)

    def test_closing_a_socket_whose_release_was_dropped_releases_again(self):
        idle = WebSocket(self.server.port, "/control")  # a second tab, sending nothing
        self.addCleanup(idle.close)
        typing = WebSocket(self.server.port, "/control")
        self.addCleanup(typing.close)

        def received(name, report):
            data = b""
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and report not in data:
                data += self.drain(name)
                time.sleep(0.02)
            self.assertIn(report, data)

        typing.send({"type": "keyboard", "modifiers": 0, "keys": [4]})
        received("hidg0", bytes([0, 0, 4, 0, 0, 0, 0, 0]))
        filler = os.open(self.hid / "hidg0", os.O_WRONLY | os.O_NONBLOCK)
        self.addCleanup(os.close, filler)
        with self.assertRaises(BlockingIOError):
            while True:
                os.write(filler, b"\xff")
        typing.send({"type": "keyboard", "modifiers": 0, "keys": []})  # the target does not take it
        typing.send({"type": "mouse", "movementX": 3})  # handled after it, on the same socket
        received("hidg1", bytes([0, 3, 0, 0]))
        self.drain("hidg0")
        typing.close()
        received("hidg0", bytes(8))

    def keyboard_reaches(self, report):
        data = b""
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and report not in data:
            data += self.drain("hidg0")
            time.sleep(0.02)
        return data

    def fill_keyboard_pipe(self):
        filler = os.open(self.hid / "hidg0", os.O_WRONLY | os.O_NONBLOCK)
        self.addCleanup(os.close, filler)
        with self.assertRaises(BlockingIOError):
            while True:
                os.write(filler, b"\xff")

    def test_report_dropped_in_a_stall_is_flushed_before_the_next_input(self):
        # The release lost while the target is not polling is the newest complete
        # state. Once the target reads again, the next input must not overtake it:
        # it is written ahead of that input, or a key would stay held.
        ws = WebSocket(self.server.port, "/control")
        self.addCleanup(ws.close)
        press_a = bytes([0, 0, 4, 0, 0, 0, 0, 0])
        ws.send({"type": "keyboard", "modifiers": 0, "keys": [4]})
        self.assertIn(press_a, self.keyboard_reaches(press_a))
        self.fill_keyboard_pipe()
        ws.send({"type": "keyboard", "modifiers": 0, "keys": []})  # the target does not take it
        self.server.request("/api/files")  # the event loop has processed the release
        time.sleep(0.1)
        self.drain("hidg0")  # the target reads everything again
        press_b = bytes([0, 0, 5, 0, 0, 0, 0, 0])
        ws.send({"type": "keyboard", "modifiers": 0, "keys": [5]})
        received = self.keyboard_reaches(press_b)
        self.assertIn(bytes(8), received)  # the dropped release was not silently lost
        self.assertLess(received.index(bytes(8)), received.index(press_b))

    def test_hard_write_error_closes_the_endpoint_so_input_recovers(self):
        # A gadget torn down under the endpoint (kvm-usb restarting) errors its
        # writes; a FIFO whose reader is gone errors them the same way. The
        # endpoint must be closed, or the reopen path never rebinds input.
        ws = WebSocket(self.server.port, "/control")
        self.addCleanup(ws.close)
        press_a = bytes([0, 0, 4, 0, 0, 0, 0, 0])
        ws.send({"type": "keyboard", "modifiers": 0, "keys": [4]})
        self.assertIn(press_a, self.keyboard_reaches(press_a))

        os.close(self.readers["hidg0"])  # the host goes away: writes now error hard
        self.readers["hidg0"] = -1
        ws.send({"type": "keyboard", "modifiers": 0, "keys": [5]})
        self.server.request("/api/files")
        time.sleep(0.1)

        # The dead endpoint is closed, so the transport reports it lost rather
        # than held open. Once the device node can serve again, input rebinds.
        _, _, body = self.server.request("/api/agent/observation")
        transport = json.loads(body)["input"]["evidence"]["local_transport"]
        self.assertFalse(transport["keyboard_open"])

        self.readers["hidg0"] = os.open(self.hid / "hidg0", os.O_RDONLY | os.O_NONBLOCK)
        press_c = bytes([0, 0, 6, 0, 0, 0, 0, 0])
        ws.send({"type": "keyboard", "modifiers": 0, "keys": [6]})
        self.assertIn(press_c, self.keyboard_reaches(press_c))


class InputEmulatorLinkTest(unittest.TestCase):
    """KVM_HID_UART sends framed reports to the RP2040 input emulator."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="kvm-hid-link-")
        self.addCleanup(directory.cleanup)
        self.link = Path(directory.name) / "uart"
        self.link.write_bytes(b"")
        self.tokens = self.link.with_name("hub-tokens")
        self.server = ServerFixture(extra_env={"KVM_HID_UART": str(self.link),
                                               "KVM_HUB_TOKENS": str(self.tokens)}).start()
        self.addCleanup(self.server.stop)

    def frames(self, wanted, timeout=5):
        deadline = time.monotonic() + timeout
        while True:
            try:
                frames = hid_frames(self.link.read_bytes())
            except AssertionError:
                frames = None  # caught the server mid-write; read again
            if (frames is not None and wanted(frames)) or time.monotonic() > deadline:
                return frames if frames is not None else hid_frames(self.link.read_bytes())
            time.sleep(0.02)

    def test_reports_keepalive_and_release_on_disconnect(self):
        # A port the hub can write to is not enough: without a status from the
        # emulator (old firmware, unpowered, RX not wired) input is not ready.
        status, _, body = self.server.request("/api/agent/observation")
        self.assertEqual(json.loads(body)["input"], {
            "transport": "uart", "ready": False, "state": "no_status", "emulator": None,
            "evidence": {
                "transport": "uart",
                "configured_binding": {"state": "selected", "controller_available": None},
                "host_attachment": {"state": "unknown", "attached": None, "configured": None, "suspended": None},
                "local_transport": {"open": True},
                "transport_ready": None,
                "last_valid_emulator_report": None,
                "target_effect": {"keystroke": "unobserved", "evidence": None},
            },
        })
        # The link starts from a known state: everything released.
        self.assertEqual(self.frames(bool)[0], (0x03, b""))

        ws = WebSocket(self.server.port, "/control")
        self.addCleanup(ws.close)
        ws.send({"type": "keyboard", "modifiers": 2, "keys": [4, 5]})
        ws.send({"type": "mouse", "buttons": 1, "movementX": 500, "movementY": -500, "deltaY": 3})
        frames = self.frames(lambda items: any(kind == 0x02 for kind, _ in items))
        reports = [frame for frame in frames if frame[0] in (0x01, 0x02)]
        self.assertEqual(reports, [(0x01, bytes([2, 0, 4, 5, 0, 0, 0, 0])),
                                   (0x02, bytes([1, 127, 0x81, 3]))])

        # Held keys survive only while the hub keeps talking.
        before = sum(1 for kind, _ in frames if kind == 0x04)
        frames = self.frames(lambda items: sum(1 for kind, _ in items if kind == 0x04) >= before + 2)
        self.assertGreaterEqual(sum(1 for kind, _ in frames if kind == 0x04), before + 2)

        # A dropped browser session must not leave the key or button held.
        ws.close()

        def released(items):
            last = max(index for index, (kind, _) in enumerate(items) if kind in (0x01, 0x02))
            return (0x03, b"") in items[last + 1:]

        frames = self.frames(released)
        self.assertTrue(released(frames))
        input_types = {0x01, 0x02, 0x05}
        last_input = max(index for index, (kind, _) in enumerate(frames) if kind in input_types)
        release_index = min(index for index, (kind, _) in enumerate(frames[last_input + 1:], last_input + 1)
                            if kind == 0x03)

        # A quiet reconnect does not replay the old press or pointer motion.
        time.sleep(0.2)
        frames = hid_frames(self.link.read_bytes())
        self.assertFalse(any(kind in input_types for kind, _ in frames[release_index + 1:]))
        reconnected = WebSocket(self.server.port, "/control")
        self.addCleanup(reconnected.close)
        time.sleep(0.2)
        frames = hid_frames(self.link.read_bytes())
        self.assertFalse(any(kind in input_types for kind, _ in frames[release_index + 1:]))

        # Once all-up has happened, the next client's first report is new input,
        # strictly after the release rather than a resurrected stale report.
        new_press = bytes([0, 0, 30, 0, 0, 0, 0, 0])
        reconnected.send({"type": "keyboard", "modifiers": 0, "keys": [30]})
        reconnected.send({"type": "mouse", "buttons": 0, "movementX": 2})
        frames = self.frames(lambda items: (0x01, new_press) in items[release_index + 1:] and
                             (0x02, bytes([0, 2, 0, 0])) in items[release_index + 1:])
        after_release = frames[release_index + 1:]
        inputs = [frame for frame in after_release if frame[0] in input_types]
        self.assertEqual(inputs, [(0x01, new_press), (0x02, bytes([0, 2, 0, 0]))])
        self.assertNotIn((0x01, bytes([2, 0, 4, 5, 0, 0, 0, 0])), inputs)
        self.assertNotIn((0x02, bytes([1, 127, 0x81, 3])), inputs)

    def test_out_of_range_numbers_are_clamped(self):
        # 1e999 parses as infinity; converting that to an integer is undefined, and on
        # x86 turned +infinity into the most negative value.
        ws = WebSocket(self.server.port, "/control")
        self.addCleanup(ws.close)
        ws.send_text('{"type": "keyboard", "modifiers": 1e999, "keys": [1e300, -5, 4.7, -1e999]}')
        ws.send_text('{"type": "mouse", "buttons": 1e300, "movementX": 1e999, "movementY": -1e999, '
                     '"deltaY": 3e9}')
        ws.send_text('{"type": "mouse", "buttons": -1e999, "movementX": -2.5e9, "movementY": 12.9, '
                     '"deltaY": -1e300}')
        frames = self.frames(lambda items: sum(kind == 0x02 for kind, _ in items) >= 2)
        reports = [frame for frame in frames if frame[0] in (0x01, 0x02)]
        self.assertEqual(reports, [(0x01, bytes([255, 0, 255, 0, 4, 0, 0, 0])),
                                   (0x02, bytes([255, 127, 0x81, 127])),
                                   (0x02, bytes([0, 0x81, 12, 0x81]))])

    def test_disk_sockets_cannot_send_input(self):
        # An nbd token grants a disk, not the target's keyboard and mouse.
        token = "khub_" + "a" * 43
        self.tokens.write_text(f"disk:{hashlib.sha256(token.encode()).hexdigest()}:nbd:0\n")
        # What Caddy forwards once the hub's /hub/nbd-auth has accepted the token.
        proxied = ["X-KVM-NBD-Authorized: yes", f"Authorization: Bearer {token}"]

        def connect(path, headers=()):
            ws = WebSocket(self.server.port, path, headers)
            self.addCleanup(ws.close)
            if path == "/ws/client":
                self.assertEqual(ws.receive(), {"cmd": "list"})
            return ws

        def try_input(ws):
            ws.send({"type": "keyboard", "modifiers": 5, "keys": [76]})  # Ctrl+Alt+Delete
            ws.send({"type": "mouse", "buttons": 1, "movementX": 10})
            ws.send({"type": "mouse_abs", "x": 100, "y": 100, "buttons": 1})
            # The pong shows that the server has read everything sent before the ping.
            ws.sock.sendall(b"\x89\x80\0\0\0\0")
            self.assertEqual(ws.read(2), b"\x8a\x00")

        first = connect("/ws/client", proxied)
        try_input(first)
        try_input(connect("/ws/client"))  # reached directly, without Caddy
        try_input(first)  # no longer the current disk client, but still connected

        control = connect("/control")
        control.send({"type": "keyboard", "modifiers": 0, "keys": [30]})
        control.send({"type": "mouse", "buttons": 0, "movementX": 2})
        frames = self.frames(lambda items: (0x02, bytes([0, 2, 0, 0])) in items)
        self.assertEqual([frame for frame in frames if frame[0] in (0x01, 0x02, 0x05)],
                         [(0x01, bytes([0, 0, 30, 0, 0, 0, 0, 0])), (0x02, bytes([0, 2, 0, 0]))])
    KEY_DOWN = (0x01, bytes([0, 0, 4, 0, 0, 0, 0, 0]))
    BUTTON_DOWN = (0x02, bytes([1, 0, 0, 0]))
    RELEASE = (0x03, b"")

    def tab(self):
        ws = WebSocket(self.server.port, "/control")
        self.addCleanup(ws.close)
        return ws

    def after(self, marker, wanted):
        """The input and release frames that follow marker, once wanted is among them."""
        frames = self.frames(lambda items: marker in items and wanted in items[items.index(marker) + 1:])
        return [frame for frame in frames[frames.index(marker) + 1:] if frame[0] != 0x04]

    def test_closing_the_socket_that_holds_input_releases_it_while_another_stays_open(self):
        self.tab()  # a second tab, sending nothing
        for down, message in ((self.KEY_DOWN, {"type": "keyboard", "modifiers": 0, "keys": [4]}),
                              (self.BUTTON_DOWN, {"type": "mouse", "buttons": 1})):
            with self.subTest(message=message["type"]):
                holder = self.tab()
                holder.send(message)
                self.assertIn(down, self.frames(lambda items: down in items))
                holder.close()
                self.assertIn(self.RELEASE, self.after(down, self.RELEASE))

    def test_closing_an_idle_socket_does_not_disturb_another_tabs_input(self):
        idle, typing = self.tab(), self.tab()
        # A tab that typed and let go again holds nothing either.
        idle.send({"type": "keyboard", "modifiers": 0, "keys": [5]})
        idle.send({"type": "keyboard", "modifiers": 0, "keys": []})
        idle_up = (0x01, bytes(8))
        self.assertIn(idle_up, self.frames(lambda items: idle_up in items))
        typing.send({"type": "keyboard", "modifiers": 0, "keys": [4]})
        self.assertIn(self.KEY_DOWN, self.frames(lambda items: self.KEY_DOWN in items))
        idle.close()
        time.sleep(0.5)
        typing.send({"type": "keyboard", "modifiers": 2, "keys": [4]})
        shifted = (0x01, bytes([2, 0, 4, 0, 0, 0, 0, 0]))
        self.assertEqual(self.after(self.KEY_DOWN, shifted), [shifted])

    def test_closing_one_holder_leaves_the_other_tabs_key_down(self):
        typing, pointing = self.tab(), self.tab()
        typing.send({"type": "keyboard", "modifiers": 0, "keys": [4]})
        self.assertIn(self.KEY_DOWN, self.frames(lambda items: self.KEY_DOWN in items))
        pointing.send({"type": "mouse", "buttons": 1})
        self.assertIn(self.BUTTON_DOWN, self.frames(lambda items: self.BUTTON_DOWN in items))
        pointing.close()
        button_up = (0x02, bytes(4))
        self.assertEqual(self.after(self.BUTTON_DOWN, button_up), [button_up])
        # The key's own tab is now the only one left, and closing it releases everything.
        typing.close()
        self.assertEqual(self.after(button_up, self.RELEASE), [self.RELEASE])


class InputEmulatorSlowActionTest(unittest.TestCase):
    """A slow hardware HTTP action must not postpone input release on socket close."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="kvm-hid-slow-action-")
        self.addCleanup(directory.cleanup)
        self.link = Path(directory.name) / "uart"
        self.link.write_bytes(b"")
        self.block = Path(directory.name) / "usleep.block"
        self.block.write_text("blocked\n")
        self.server = ServerFixture(extra_env={
            "KVM_HID_UART": str(self.link),
            "KVM_TEST_USLEEP_BLOCK": str(self.block),
        }).start()
        self.addCleanup(self.server.stop)
        self.addCleanup(self.unblock)
        config = self.server.work / "config"
        config.mkdir(exist_ok=True)
        (config / "gpio_pinout.conf").write_text(
            "GPIO_BACKEND=pinctrl\nPOWER_PIN=23\nPOWER_PRESS_MS=500\n")
        self.server.restart()

    def unblock(self):
        try:
            self.block.unlink()
        except FileNotFoundError:
            pass

    def frames(self, wanted, timeout=5):
        deadline = time.monotonic() + timeout
        while True:
            try:
                frames = hid_frames(self.link.read_bytes())
            except AssertionError:
                frames = None  # caught the server mid-write; read again
            if (frames is not None and wanted(frames)) or time.monotonic() > deadline:
                return frames if frames is not None else hid_frames(self.link.read_bytes())
            time.sleep(0.02)

    def test_control_close_releases_while_a_slow_http_hardware_action_runs(self):
        self.server.command_log.write_text("")
        outcome = {}

        def post_power():
            try:
                outcome["response"] = self.server.request("/api/power", "POST")
            except BaseException as exc:  # re-raised on the test thread below
                outcome["error"] = exc

        worker = threading.Thread(target=post_power)
        worker.start()
        try:
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                commands = self.server.command_log.read_text().splitlines()
                if "pinctrl set 23 dl" in commands:
                    break
                time.sleep(0.02)
            self.assertIn("pinctrl set 23 dl", self.server.command_log.read_text().splitlines())

            ws = WebSocket(self.server.port, "/control")
            self.addCleanup(ws.close)
            ws.send({"type": "keyboard", "modifiers": 2, "keys": [4]})
            ws.send({"type": "mouse", "buttons": 1})
            input_types = {0x01, 0x02, 0x05}
            frames = self.frames(lambda items: any(kind == 0x01 for kind, _ in items) and
                                 any(kind == 0x02 for kind, _ in items), timeout=2)
            self.assertTrue(any(kind == 0x01 for kind, _ in frames))
            self.assertTrue(any(kind == 0x02 for kind, _ in frames))

            closed_at = time.monotonic()
            ws.close()

            def release_after_input(items):
                inputs = [index for index, (kind, _) in enumerate(items) if kind in input_types]
                if not inputs:
                    return False
                return any(kind == 0x03 for kind, _ in items[inputs[-1] + 1:])

            frames = self.frames(release_after_input, timeout=1)
            latency = time.monotonic() - closed_at
            self.assertTrue(release_after_input(frames))
            print(f"\n  close-to-release latency during a blocked power action: {latency * 1000:.1f} ms")
            self.assertLess(latency, 1.0)
            self.assertTrue(worker.is_alive(), "the power action finished before the release was measured")
        finally:
            self.unblock()
            worker.join(6)

        self.assertFalse(worker.is_alive(), "the power request did not finish after the test delay was released")
        self.assertNotIn("error", outcome)
        self.assertIn("response", outcome)
        status, _, body = outcome["response"]
        self.assertEqual((status, json.loads(body)), (200, {"status": "triggered"}))


class InputEmulatorStatusTest(unittest.TestCase):
    """Status frames from the emulator, over a pty standing in for the UART.

    The frames are built by the firmware's own encoder and the hub's output is
    decoded by the firmware's own parser, so both ends are held to one format.
    """

    def setUp(self):
        self.master = None
        self.slave = None
        self.addCleanup(self.close_test_uart)
        # The test binary refuses every /dev path (tests/hardware_shim.c), so the
        # hub is pointed at this test's own pty through a link elsewhere.
        directory = tempfile.TemporaryDirectory(prefix="kvm-hid-pty-")
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        self.link = self.work / "uart"
        self.replace_test_uart()
        self.server = ServerFixture(extra_env={"KVM_HID_UART": str(self.link)}).start()
        self.addCleanup(self.server.stop)

    def close_test_uart(self):
        for name in ("master", "slave"):
            fd = getattr(self, name)
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
                setattr(self, name, None)

    def replace_test_uart(self):
        self.close_test_uart()
        self.master, self.slave = pty.openpty()
        tty.setraw(self.slave)
        os.set_blocking(self.master, False)
        replacement = self.work / "uart.next"
        try:
            replacement.unlink()
        except FileNotFoundError:
            pass
        replacement.symlink_to(os.ttyname(self.slave))
        os.replace(replacement, self.link)
        self.parser = pico_firmware.FrameParser()
        self.received = []

    def observe(self):
        status, _, body = self.server.request("/api/agent/observation")
        self.assertEqual(status, 200)
        return json.loads(body)["input"]

    def assert_effect_unobserved(self, observed):
        self.assertEqual(observed["evidence"]["target_effect"],
                         {"keystroke": "unobserved", "evidence": None})

    def wait_for(self, predicate, timeout=5):
        deadline = time.monotonic() + timeout
        while True:
            value = self.observe()
            if predicate(value) or time.monotonic() > deadline:
                return value
            time.sleep(0.05)

    def hub_frames(self, wanted, timeout=5):
        deadline = time.monotonic() + timeout
        while not wanted(self.received) and time.monotonic() < deadline:
            try:
                self.received += self.parser.feed(os.read(self.master, 4096))
            except BlockingIOError:
                time.sleep(0.02)
        return self.received

    def emulator_says(self, sequence, flags, leds=0, errors=0, version=None):
        if version is None:
            status = pico_firmware.encode_status(sequence, flags, leds, errors)
        else:
            errors = min(errors, 0xFFFF)
            payload = bytes((sequence & 0xFF, flags & 0xFF, leds & 0xFF,
                             version[0] & 0xFF, version[1] & 0xFF,
                             errors & 0xFF, errors >> 8, 0))
            status = pico_firmware.encode_frame(pico_firmware.STATUS, payload)
        os.write(self.master, status)

    def read_hub_for(self, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            try:
                self.received += self.parser.feed(os.read(self.master, 4096))
            except BlockingIOError:
                time.sleep(0.02)

    def frame_count(self, kind):
        return sum(1 for frame_kind, _ in self.received if frame_kind == kind)

    def inputs(self):
        return [frame for frame in self.received
                if frame[0] not in (pico_firmware.KEEPALIVE, pico_firmware.RELEASE_ALL)]

    def send_into_full_link(self, ws, *messages):
        fill_pty(self.slave)
        self.received.clear()
        for message in messages:
            ws.send(message)
        time.sleep(0.4)  # long enough for the hub to try, and for a keepalive to retry

    def test_full_link_keeps_latest_keys_and_buttons(self):
        keyboard, mouse = pico_firmware.KEYBOARD, pico_firmware.MOUSE
        ws = WebSocket(self.server.port, "/control")
        self.addCleanup(ws.close)
        ws.send({"type": "keyboard", "keys": [4]})
        ws.send({"type": "mouse", "buttons": 1})
        self.hub_frames(lambda items: any(kind == mouse for kind, _ in items))

        # Only the newest of each arrives, keys before buttons as they changed,
        # with no new event from the client and without the dropped motion.
        self.send_into_full_link(ws, {"type": "keyboard", "keys": [5]}, {"type": "keyboard", "keys": []},
                                 {"type": "mouse", "buttons": 0, "movementX": 9, "deltaY": 2})
        up = [(keyboard, bytes(8)), (mouse, bytes(4))]
        self.hub_frames(lambda items: len(self.inputs()) >= 2)
        self.read_hub_for(0.6)
        self.assertEqual(self.inputs(), up)
        self.assertEqual(self.frame_count(pico_firmware.RELEASE_ALL), 0)

        # A press that found no room is delivered too.
        self.send_into_full_link(ws, {"type": "keyboard", "keys": [6]})
        self.hub_frames(lambda items: bool(self.inputs()))
        self.assertEqual(self.inputs(), [(keyboard, bytes([0, 0, 6, 0, 0, 0, 0, 0]))])

    def test_full_link_keeps_absolute_button_release(self):
        absolute = pico_firmware.MOUSE_ABSOLUTE
        flags = pico_firmware.STATUS_USB | pico_firmware.STATUS_HUB | pico_firmware.STATUS_ABSOLUTE
        self.emulator_says(1, flags)
        self.wait_for(lambda value: value["ready"])
        ws = WebSocket(self.server.port, "/control")
        self.addCleanup(ws.close)
        ws.send({"type": "mouse_abs", "x": 100, "y": 100, "buttons": 1})
        self.hub_frames(lambda items: any(kind == absolute for kind, _ in items))

        self.emulator_says(2, flags)
        self.send_into_full_link(ws, {"type": "mouse_abs", "x": 200, "y": 300, "buttons": 0, "deltaY": 2})
        self.emulator_says(3, flags)
        self.hub_frames(lambda items: bool(self.inputs()))
        self.assertEqual(self.inputs(), [(absolute, bytes([0, 200, 0, 44, 1, 0]))])
        self.assertEqual(self.frame_count(pico_firmware.RELEASE_ALL), 0)

    def test_capability_lost_while_an_absolute_release_waits(self):
        absolute = pico_firmware.MOUSE_ABSOLUTE
        self.emulator_says(1, pico_firmware.STATUS_USB | pico_firmware.STATUS_HUB | pico_firmware.STATUS_ABSOLUTE)
        self.wait_for(lambda value: value["ready"])
        ws = WebSocket(self.server.port, "/control")
        self.addCleanup(ws.close)
        ws.send({"type": "mouse_abs", "x": 100, "y": 100, "buttons": 1})
        self.hub_frames(lambda items: any(kind == absolute for kind, _ in items))

        # The button-up is still waiting when the status goes stale, so the emulator
        # still has the button down: only a release-all can lift it now.
        self.send_into_full_link(ws, {"type": "mouse_abs", "x": 100, "y": 100, "buttons": 0})
        time.sleep(1.6)
        self.hub_frames(lambda items: self.frame_count(pico_firmware.RELEASE_ALL) >= 1)
        self.assertGreaterEqual(self.frame_count(pico_firmware.RELEASE_ALL), 1)
        self.assertEqual(self.inputs(), [])

    def test_release_all_overrides_a_report_waiting_for_the_link(self):
        ws = WebSocket(self.server.port, "/control")
        self.addCleanup(ws.close)
        ws.send({"type": "keyboard", "keys": [4]})
        self.hub_frames(lambda items: any(kind == pico_firmware.KEYBOARD for kind, _ in items))

        self.send_into_full_link(ws, {"type": "keyboard", "keys": [7]})
        ws.close()
        time.sleep(0.4)
        self.hub_frames(lambda items: self.frame_count(pico_firmware.RELEASE_ALL) >= 1)
        self.read_hub_for(0.6)
        self.assertGreaterEqual(self.frame_count(pico_firmware.RELEASE_ALL), 1)
        self.assertEqual(self.inputs(), [])

    def test_lost_link_does_not_replay_a_waiting_report(self):
        ws = WebSocket(self.server.port, "/control")
        self.addCleanup(ws.close)
        self.hub_frames(bool)

        self.send_into_full_link(ws, {"type": "keyboard", "keys": [8]})
        self.replace_test_uart()
        self.hub_frames(lambda items: self.frame_count(pico_firmware.KEEPALIVE) >= 3)
        self.assertEqual(self.received[0], (pico_firmware.RELEASE_ALL, b""))
        self.assertEqual(self.inputs(), [])

    def test_no_status_is_not_ready(self):
        self.assertEqual(self.hub_frames(bool)[0], (pico_firmware.RELEASE_ALL, b""))
        self.assertEqual(self.observe(), {
            "transport": "uart", "ready": False, "state": "no_status", "emulator": None,
            "evidence": {
                "transport": "uart",
                "configured_binding": {"state": "selected", "controller_available": None},
                "host_attachment": {"state": "unknown", "attached": None, "configured": None, "suspended": None},
                "local_transport": {"open": True},
                "transport_ready": None,
                "last_valid_emulator_report": None,
                "target_effect": {"keystroke": "unobserved", "evidence": None},
            },
        })

    def test_status_makes_input_ready_and_reports_leds_and_version(self):
        flags = pico_firmware.STATUS_USB | pico_firmware.STATUS_HUB | pico_firmware.STATUS_ABSOLUTE
        self.emulator_says(5, flags, leds=0x03, errors=2)
        observed = self.wait_for(lambda value: value["ready"])
        self.assertEqual((observed["ready"], observed["state"]), (True, "ready"))
        evidence = observed["evidence"]
        self.assertEqual(evidence["host_attachment"],
                         {"state": "configured", "attached": True, "configured": True, "suspended": None})
        self.assertIs(evidence["transport_ready"], True)
        self.assertEqual(evidence["last_valid_emulator_report"]["sequence"], 5)
        self.assert_effect_unobserved(observed)
        emulator = observed["emulator"]
        self.assertLess(emulator.pop("status_age_s"), 1.5)
        self.assertEqual(emulator, {
            "firmware": "%d.%d" % pico_firmware.FIRMWARE_VERSION, "sequence": 5,
            "usb_configured": True, "hears_hub": True, "send_failed": False, "absolute_pointer": True,
            "rx_errors": 2, "leds": {"num_lock": True, "caps_lock": True, "scroll_lock": False}})

    def test_fresh_usb_report_and_a_sent_key_are_not_a_target_effect(self):
        flags = pico_firmware.STATUS_USB | pico_firmware.STATUS_HUB
        self.emulator_says(6, flags)
        self.assertTrue(self.wait_for(lambda value: value["ready"])["ready"])
        ws = WebSocket(self.server.port, "/control")
        self.addCleanup(ws.close)
        ws.send({"type": "keyboard", "modifiers": 0, "keys": [4]})
        key_report = bytes([0, 0, 4, 0, 0, 0, 0, 0])
        frames = self.hub_frames(lambda items: (pico_firmware.KEYBOARD, key_report) in items, timeout=2)
        self.assertIn((pico_firmware.KEYBOARD, key_report), frames)
        observed = self.wait_for(lambda value: value["ready"])
        self.assertEqual(observed["evidence"]["host_attachment"]["state"], "configured")
        self.assertIs(observed["evidence"]["transport_ready"], True)
        self.assert_effect_unobserved(observed)

    def test_reconnect_invalidates_status_and_release_precedes_input(self):
        ready = pico_firmware.STATUS_USB | pico_firmware.STATUS_HUB
        self.emulator_says(1, ready | pico_firmware.STATUS_ABSOLUTE)
        self.assertTrue(self.wait_for(lambda value: value["ready"])["ready"])

        # Make the UART end disappear before replacing it. The state must close
        # promptly, not keep trusting the pre-loss firmware 1.1 status.
        self.close_test_uart()
        # Do not depend on devpts removal timing: the configured link itself is
        # dangling until the replacement UART is installed below.
        self.link.unlink()
        self.link.symlink_to(str(self.work / "missing-uart"))
        observed = self.wait_for(lambda value: value["state"] == "closed")
        self.assertEqual(observed["state"], "closed")
        self.assertIsNone(observed["emulator"])

        self.replace_test_uart()
        ws = WebSocket(self.server.port, "/control")
        self.addCleanup(ws.close)
        key_report = bytes([0, 0, 4, 0, 0, 0, 0, 0])
        ws.send({"type": "keyboard", "keys": [4]})
        ws.send({"type": "mouse_abs", "x": 100, "y": 100, "buttons": 1})
        frames = self.hub_frames(lambda items: (pico_firmware.KEYBOARD, key_report) in items, timeout=2)
        self.assertEqual(frames[0], (pico_firmware.RELEASE_ALL, b""))
        key_index = frames.index((pico_firmware.KEYBOARD, key_report))
        self.assertGreater(key_index, 0)
        self.assertEqual(self.frame_count(pico_firmware.MOUSE_ABSOLUTE), 0)

        # The same capability must be proven again on the new link before an
        # absolute position is forwarded; all-up remains before that first use.
        self.emulator_says(2, ready | pico_firmware.STATUS_ABSOLUTE)
        self.wait_for(lambda value: value["emulator"] is not None and value["emulator"]["sequence"] == 2)
        ws.send({"type": "mouse_abs", "x": 100, "y": 100, "buttons": 1})
        frames = self.hub_frames(lambda items: self.frame_count(pico_firmware.MOUSE_ABSOLUTE) >= 1)
        absolute_index = next(index for index, (kind, _) in enumerate(frames)
                              if kind == pico_firmware.MOUSE_ABSOLUTE)
        self.assertGreater(absolute_index, key_index)
        self.assertEqual(frames[absolute_index],
                         (pico_firmware.MOUSE_ABSOLUTE, bytes([1, 100, 0, 100, 0, 0])))

    def test_garbage_partial_and_corrupt_frames(self):
        ready = pico_firmware.STATUS_USB | pico_firmware.STATUS_HUB
        good = pico_firmware.encode_status(9, ready, 0x04, 0)
        corrupt = bytearray(pico_firmware.encode_status(10, ready, 0x01, 0))
        corrupt[5] ^= 0x01
        # Noise, a false start, a corrupt frame, then a good one split across writes.
        os.write(self.master, b"\x00\xff\xa5\x81" + bytes(corrupt) + good[:5])
        time.sleep(0.4)
        self.assertEqual(self.observe()["state"], "no_status")
        os.write(self.master, good[5:])
        observed = self.wait_for(lambda value: value["emulator"] is not None)
        self.assertEqual(observed["emulator"]["sequence"], 9)
        self.assertEqual(observed["emulator"]["leds"],
                         {"num_lock": False, "caps_lock": False, "scroll_lock": True})
        self.assertTrue(observed["ready"])

    def test_emulator_problems_are_named(self):
        self.emulator_says(1, pico_firmware.STATUS_HUB)
        observed = self.wait_for(lambda value: value["state"] != "no_status")
        self.assertEqual((observed["ready"], observed["state"]), (False, "not_enumerated"))
        # A fresh unconfigured report is not proof of physical detachment:
        # attachment remains unknown while configuration is a measured negative.
        self.assertEqual(observed["evidence"]["host_attachment"],
                         {"state": "not configured", "attached": None, "configured": False, "suspended": None})
        self.assertIs(observed["evidence"]["transport_ready"], False)
        self.assert_effect_unobserved(observed)

        self.emulator_says(2, pico_firmware.STATUS_USB)
        observed = self.wait_for(lambda value: value["emulator"]["sequence"] == 2)
        self.assertEqual((observed["ready"], observed["state"]), (False, "not_receiving"))
        self.assertEqual(observed["evidence"]["host_attachment"],
                         {"state": "configured", "attached": True, "configured": True, "suspended": None})
        self.assertIs(observed["evidence"]["transport_ready"], False)
        self.assert_effect_unobserved(observed)

    def test_status_goes_stale(self):
        self.emulator_says(1, pico_firmware.STATUS_USB | pico_firmware.STATUS_HUB)
        self.assertTrue(self.wait_for(lambda value: value["ready"])["ready"])
        time.sleep(1.7)
        observed = self.observe()
        self.assertEqual((observed["ready"], observed["state"]), (False, "stale"))
        self.assertGreater(observed["emulator"]["status_age_s"], 1.5)
        evidence = observed["evidence"]
        # The last valid frame remains diagnostic evidence, but its USB state is
        # expired: current attachment, configuration and readiness are unknown.
        self.assertEqual(evidence["last_valid_emulator_report"]["sequence"], 1)
        self.assertEqual(evidence["host_attachment"],
                         {"state": "unknown", "attached": None, "configured": None, "suspended": None})
        self.assertIsNone(evidence["transport_ready"])
        self.assert_effect_unobserved(observed)

    def test_absolute_pointer_frames(self):
        ws = WebSocket(self.server.port, "/control")
        self.addCleanup(ws.close)
        absolute = pico_firmware.MOUSE_ABSOLUTE
        ready = pico_firmware.STATUS_USB | pico_firmware.STATUS_HUB
        # Drain the startup release and the first keepalive, then prove the
        # transport does not use an absolute position merely because a client sent one.
        self.hub_frames(lambda items: any(kind == pico_firmware.KEEPALIVE for kind, _ in items))
        self.received.clear()
        ws.send({"type": "mouse_abs", "x": 16384, "y": 40000, "buttons": 1, "deltaY": -3})
        self.read_hub_for(0.3)
        self.assertEqual(self.frame_count(absolute), 0)

        # Even a well-formed status is not capability evidence when its version
        # predates the absolute device, or when the absolute flag is absent.
        self.emulator_says(1, ready | pico_firmware.STATUS_ABSOLUTE, version=(1, 0))
        self.wait_for(lambda value: value["emulator"] is not None and value["emulator"]["sequence"] == 1)
        ws.send({"type": "mouse_abs", "x": 100, "y": 100, "buttons": 1})
        self.read_hub_for(0.2)
        self.assertEqual(self.frame_count(absolute), 0)
        self.emulator_says(2, ready)
        self.wait_for(lambda value: value["emulator"] is not None and value["emulator"]["sequence"] == 2)
        ws.send({"type": "mouse_abs", "x": 100, "y": 100, "buttons": 1})
        self.read_hub_for(0.2)
        self.assertEqual(self.frame_count(absolute), 0)

        # Firmware 1.1 carrying the absolute-pointer flag is the capability evidence.
        self.emulator_says(3, ready | pico_firmware.STATUS_ABSOLUTE)
        self.wait_for(lambda value: value["emulator"] is not None and value["emulator"]["sequence"] == 3)
        ws.send({"type": "mouse_abs", "x": 16384, "y": 40000, "buttons": 1, "deltaY": -3})
        ws.send_text('{"type": "mouse_abs", "x": -1e999, "y": 1e999, "buttons": 1e300}')
        frames = self.hub_frames(lambda items: sum(kind == absolute for kind, _ in items) >= 2)
        self.assertEqual([payload for kind, payload in frames if kind == absolute],
                         [bytes([1, 0x00, 0x40, 0xFF, 0x7F, 0xFD]), bytes([255, 0, 0, 0xFF, 0x7F, 0])])

        # Once the status is stale the capability is gone with it: a client can
        # still send the message, but no stale pointer position reaches the emulator.
        # The held button is instead released with the positionless release-all.
        time.sleep(1.6)
        self.assertEqual(self.observe()["state"], "stale")
        accepted = self.frame_count(absolute)
        self.hub_frames(lambda items: self.frame_count(pico_firmware.RELEASE_ALL) >= 1, timeout=1)
        self.assertGreaterEqual(self.frame_count(pico_firmware.RELEASE_ALL), 1)
        ws.send({"type": "mouse_abs", "x": 1, "y": 1, "buttons": 1})
        self.read_hub_for(0.3)
        self.assertEqual(self.frame_count(absolute), accepted)

        # Closing the last control socket still emits its own all-up even though
        # the capability-loss release already happened.
        releases_before_close = self.frame_count(pico_firmware.RELEASE_ALL)
        ws.close()
        frames = self.hub_frames(
            lambda items: self.frame_count(pico_firmware.RELEASE_ALL) > releases_before_close)
        release_indexes = [index for index, (kind, _) in enumerate(frames)
                           if kind == pico_firmware.RELEASE_ALL]
        self.assertGreater(len(release_indexes), releases_before_close)
        release_index = release_indexes[releases_before_close]
        input_types = {pico_firmware.KEYBOARD, pico_firmware.MOUSE, absolute}
        last_input = max(index for index, (kind, _) in enumerate(frames) if kind in input_types)
        self.assertGreater(release_index, last_input)
        self.read_hub_for(0.2)
        frames = self.received
        self.assertFalse(any(kind in input_types for kind, _ in frames[release_index + 1:]))
        self.assertEqual(self.frame_count(absolute), accepted)

    def test_closing_the_pointer_tab_lifts_its_button_and_keeps_another_tabs_key(self):
        typing = WebSocket(self.server.port, "/control")
        self.addCleanup(typing.close)
        pointing = WebSocket(self.server.port, "/control")
        self.addCleanup(pointing.close)
        absolute = pico_firmware.MOUSE_ABSOLUTE
        self.emulator_says(1, pico_firmware.STATUS_USB | pico_firmware.STATUS_HUB |
                           pico_firmware.STATUS_ABSOLUTE)
        self.wait_for(lambda value: value["emulator"] is not None and value["emulator"]["sequence"] == 1)
        typing.send({"type": "keyboard", "modifiers": 0, "keys": [4]})
        self.hub_frames(lambda items: any(kind == pico_firmware.KEYBOARD for kind, _ in items))
        pointing.send({"type": "mouse_abs", "x": 100, "y": 200, "buttons": 1})
        self.hub_frames(lambda items: self.frame_count(absolute) >= 1)
        releases = self.frame_count(pico_firmware.RELEASE_ALL)
        pointing.close()
        frames = self.hub_frames(lambda items: self.frame_count(absolute) >= 2, timeout=1)
        self.assertEqual([payload for kind, payload in frames if kind == absolute],
                         [bytes([1, 100, 0, 200, 0, 0]), bytes([0, 100, 0, 200, 0, 0])])
        self.assertEqual(self.frame_count(pico_firmware.RELEASE_ALL), releases)


HID_LINK_DRIVER = r"""
#include "hid_link.hpp"
#include <iostream>
int main() {
    hid_uart_init();
    const uint8_t keys[6] = {4};
    for (char command; std::cin >> command;) {
        if (command == 'p') hid_uart_poll();
        std::cout << (command == 'k' ? hid_uart_keyboard(0, keys)
                      : command == 'm' ? hid_uart_mouse(1, 2, 3, 0)
                      : command == 'a' ? hid_uart_mouse_absolute(1, 2, 3, 0)
                      : command == 'r' ? hid_uart_release_all()
                      : command == 'i' ? hid_uart_keepalive()
                      : true) << std::endl;
    }
}
"""


class HidLinkReturnValueTest(unittest.TestCase):
    """What the report functions of src/hid_link.cpp tell their caller."""

    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory(prefix="kvm-hid-driver-")
        cls.addClassCleanup(directory.cleanup)
        cls.work = Path(directory.name)
        source = cls.work / "driver.cpp"
        source.write_text(HID_LINK_DRIVER)
        src = Path(__file__).resolve().parents[1] / "src"
        cls.driver = cls.work / "driver"
        subprocess.run([os.environ.get("CXX", "g++"), "-std=c++17", "-I", str(src), str(source),
                        str(src / "hid_link.cpp"), "-o", str(cls.driver)], check=True, timeout=60)

    def start(self, link):
        process = subprocess.Popen([str(self.driver)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   text=True, env={**os.environ, "KVM_HID_UART": str(link)})
        self.addCleanup(process.communicate, timeout=5)

        def call(commands):
            answers = []
            for command in commands:
                process.stdin.write(command + "\n")
                process.stdin.flush()
                answers.append(process.stdout.readline().strip() == "1")
            return answers
        return call

    def test_true_means_written_or_held(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        tty.setraw(slave)
        call = self.start(os.ttyname(slave))
        self.assertEqual(call("kmi"), [True, True, True])
        self.assertEqual(call("a"), [False])  # nothing attests to an absolute pointer

        os.write(master, pico_firmware.encode_status(1, pico_firmware.STATUS_ABSOLUTE, 0, 0))
        time.sleep(0.1)
        call("p")
        fill_pty(slave)
        self.assertEqual(call("kma"), [True, True, True])  # held
        self.assertEqual(call("ir"), [False, False])  # not written, and never "held"
        self.assertEqual(call("k"), [True])  # held behind the waiting release-all

    def test_false_without_a_link(self):
        call = self.start(self.work / "missing")
        self.assertEqual(call("kmair"), [False] * 5)


if __name__ == "__main__":
    unittest.main()
