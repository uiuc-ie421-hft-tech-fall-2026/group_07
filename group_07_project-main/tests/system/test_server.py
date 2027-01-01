#!/usr/bin/env python3
"""Smoke-test the actual Linux server with isolated storage and fake GPIO.

Usage: python3 tests/system/test_server.py --server build/kvm-web

These tests never mount media, send HID input, or start an NBD connection.
The process runs in a temporary project directory; pinctrl is replaced on PATH.
Real HID/gadget devices cause an explicit refusal before the server starts.
"""

import argparse
import hashlib
import http.client
import http.server
import json
import os
from pathlib import Path
import resource
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest


SERVER_BINARY = None
PASSWORD = "integration-test-password"
BOUNDARY = "KvmSystemIntegrationBoundary"


class ServerTests(unittest.TestCase):
    # Extra server environment for particular tests.
    SERVER_ENV = {
        # A lockout long enough that a slow request under load still lands inside it.
        "test_a_full_throttle_table_does_not_lift_a_lockout": {"KVM_LOGIN_LOCKOUT_S": "120"},
        "test_tunnel_sign_ins_are_throttled_per_real_client": {"KVM_LOGIN_LOCKOUT_S": "120"},
        "test_ipv6_sign_ins_are_throttled_per_64": {"KVM_LOGIN_LOCKOUT_S": "120"},
        "test_failed_sign_ins_are_throttled_per_client_and_audited": {"KVM_LOGIN_LOCKOUT_S": "3"},
        "test_thermal_policy_and_dump_follow_the_roles": {"KVM_BMC_VERIFIED": "1"},
    }

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="kvm-system-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in ("config", "web", "bin", "sessions", "audit"):
            (self.root / name).mkdir()
        for name, content in {
            "login.html": "<html>sign in</html>",
            "styles.css": "body { color: black; }",
            "index.html": "<html>authenticated dashboard</html>",
            "app.js": "/* authenticated application */",
        }.items():
            (self.root / "web" / name).write_text(content)
        # The application supports this legacy hash format. Argon2 password
        # verification is separately covered by the real-auth integration suite.
        salt = b"system-test-salt"
        digest = hashlib.sha256(salt + PASSWORD.encode()).hexdigest()
        encoded = f"sha256${salt.hex()}${digest}"
        (self.root / "config/auth.conf").write_text(
            f"admin:{encoded}:admin\noperator:{encoded}:operator\n"
            f"viewer:{encoded}:viewer\nauditor:{encoded}:auditor\n"
        )
        (self.root / "config/gpio_pinout.conf").write_text(
            "POWER_PIN=17\nRESET_PIN=18\nCMOS_CLEAR_PIN=19\nPOWER_LED_PIN=20\n"
            "POWER_LED_ACTIVE_HIGH=1\nPOWER_PRESS_MS=1\nRESET_PULSE_MS=1\n"
            "CMOS_PULSE_MS=1\n"
        )
        self.pin_log = self.root / "pin.log"
        self.led_file = self.root / "led.state"
        self.led_file.write_text("lo\n")
        self.pin_count = self.root / "pin.count"
        self.pin_block = self.root / "pin.block"
        self.pin_block_at = self.root / "pin.block-at"
        fake_pin = self.root / "bin/pinctrl"
        fake_pin.write_text(
            "#!/bin/sh\n"
            'printf "%s\\n" "$*" >> "$KVM_TEST_PIN_LOG"\n'
            'if [ "$1" = get ]; then\n'
            '  count=0\n'
            '  if [ -f "$KVM_TEST_PIN_COUNT" ]; then\n'
            '    IFS= read -r count < "$KVM_TEST_PIN_COUNT" || count=0\n'
            "  fi\n"
            '  case "$count" in ""|*[!0-9]*) count=0 ;; esac\n'
            '  count=$((count + 1))\n'
            '  printf "%s\\n" "$count" > "$KVM_TEST_PIN_COUNT"\n'
            '  if [ -f "$KVM_TEST_PIN_BLOCK" ] && [ -f "$KVM_TEST_PIN_BLOCK_AT" ]; then\n'
            '    IFS= read -r block_at < "$KVM_TEST_PIN_BLOCK_AT" || block_at=0\n'
            '    if [ "$count" -eq "$block_at" ] 2>/dev/null; then\n'
            '      while [ -f "$KVM_TEST_PIN_BLOCK" ]; do sleep 0.01; done\n'
            "    fi\n"
            "  fi\n"
            '  IFS= read -r level < "$KVM_TEST_LED_STATE"\n'
            '  case "$level" in\n'
            '    hi|lo) printf "%s: ip | %s\\n" "$2" "$level" ;;\n'
            '    *) printf "%s: unavailable\\n" "$2" ;;\n'
            "  esac\n"
            "fi\n"
        )
        fake_pin.chmod(0o700)
        env = os.environ.copy()
        env.update({
            "PATH": str(self.root / "bin") + os.pathsep + env.get("PATH", ""),
            "LISTEN_ADDR": "127.0.0.1",
            "KVM_AUTH_DISABLED": "0",
            "KVM_HUB_TOKENS": str(self.root / "hub-tokens"),
            "KVM_COOKIE_SECURE": "0",
            "KVM_AUTH_CONF": str(self.root / "config/auth.conf"),
            "KVM_SESSION_DIR": str(self.root / "sessions"),
            "KVM_AUDIT_PATH": str(self.root / "audit/actions.jsonl"),
            "KVM_MONITOR_TOKEN_PATH": str(self.root / "run/monitor.token"),
            "KVM_ALERTS_PATH": str(self.root / "run/alerts.json"),
            "KVM_SESSION_TTL_S": "3600",
            "KVM_LOGIN_LOCKOUT_S": "1",
            "KVM_SESSION_RECHECK_S": "1",
            "KVM_TEST_PIN_LOG": str(self.pin_log),
            "KVM_TEST_LED_STATE": str(self.led_file),
            "KVM_TEST_PIN_COUNT": str(self.pin_count),
            "KVM_TEST_PIN_BLOCK": str(self.pin_block),
            "KVM_TEST_PIN_BLOCK_AT": str(self.pin_block_at),
            "KVM_USB_GADGET_ROOT": str(self.root / "gadget"),
            "KVM_AGENT_CONF": str(self.root / "agent.conf"),
            "KVM_UPLINK_CONF": str(self.root / "uplink.conf"),
            "KVM_GPIO_PINOUT_OVERRIDE": str(self.root / "etc-kvm" / "gpio_pinout.conf"),
            "LOG_LEVEL": "error",
        })
        env.update(self.SERVER_ENV.get(self._testMethodName, {}))
        if self._testMethodName == "test_bmc_virtual_media_proxy_uses_the_hub_gate":
            self.hub_calls = []
            calls = self.hub_calls

            class HubHandler(http.server.BaseHTTPRequestHandler):
                def handle_request(self):
                    length = int(self.headers.get("Content-Length", "0"))
                    calls.append((self.command, self.path, self.headers.get("Cookie"), self.rfile.read(length)))
                    data = json.dumps({"server": "x9-lab", "devices": [{"inserted": False}]}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)

                do_GET = handle_request
                do_POST = handle_request

                def log_message(self, *_args):
                    pass

            hub = http.server.ThreadingHTTPServer(("127.0.0.1", 0), HubHandler)
            self.addCleanup(hub.server_close)
            self.addCleanup(hub.shutdown)
            threading.Thread(target=hub.serve_forever, daemon=True).start()
            env.update(KVM_AUTH_DISABLED="1", KVM_HUB_TEST_PORT=str(hub.server_port))
        # The server takes a free port itself and says which, so none can be taken in between.
        port_file = self.root / "kvm-web.port"
        env.update(PORT="0", KVM_PORT_FILE=str(port_file))
        self.port = None
        self.log = tempfile.TemporaryFile(mode="w+b")
        self.addCleanup(self.log.close)
        self.process = subprocess.Popen(
            [str(SERVER_BINARY)], cwd=self.root, env=env,
            stdout=self.log, stderr=subprocess.STDOUT,
            # Python ignores SIGXFSZ. Keep that, so a write past a file size limit fails like a full disk.
            restore_signals=False,
        )
        self.addCleanup(self.stop_server)
        self.addCleanup(self.release_pin_block)  # runs before stop_server if a race test fails
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                self.fail("Server exited during startup:\n" + self.server_log())
            if self.port is None:
                try:
                    self.port = int(port_file.read_text())
                except (OSError, ValueError):
                    time.sleep(0.01)
                    continue
            try:
                if self.request("GET", "/login.html")[0] == 200:
                    self.pin_log.write_text("")  # Exclude startup pin setup.
                    return
            except (OSError, http.client.HTTPException):
                pass
            time.sleep(0.01)
        self.fail("Server did not become ready:\n" + self.server_log())

    def server_log(self):
        self.log.seek(0)
        return self.log.read().decode("utf-8", errors="replace")

    def stop_server(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
                self.fail("Server did not shut down gracefully:\n" + self.server_log())
        self.assertEqual(self.process.returncode, 0, self.server_log())

    def request(self, method, path, body=None, cookie=None, headers=None, timeout=2):
        request_headers = dict(headers or {})
        if cookie:
            request_headers["Cookie"] = cookie
        if isinstance(body, dict):
            body = json.dumps(body).encode()
            request_headers["Content-Type"] = "application/json"
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            conn.request(method, path, body=body, headers=request_headers)
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def login(self, username="admin"):
        status, headers, body = self.request("POST", "/api/auth/login", {
            "username": username, "password": PASSWORD,
        })
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)["user"], username)
        cookie = headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        return cookie.split(";", 1)[0]

    def audit(self, include_logins=False):
        """Audit records; sign-ins are left out unless a test is about them."""
        path = self.root / "audit/actions.jsonl"
        if not path.exists():
            return []
        records = [json.loads(line) for line in path.read_text().splitlines() if line]
        return [record for record in records if include_logins or record["action"] != "login"]

    def pin_commands(self):
        return self.pin_log.read_text().splitlines()

    def pin_sets(self, pin=None):
        prefix = "set " if pin is None else f"set {pin} "
        return [command for command in self.pin_commands() if command.startswith(prefix)]

    def arm_pin_block(self, at):
        """Block the fake LED read numbered `at` until release_pin_block()."""
        self.pin_log.write_text("")
        self.pin_count.write_text("0\n")
        self.pin_block_at.write_text(f"{at}\n")
        self.pin_block.write_text("blocked\n")

    def release_pin_block(self):
        try:
            self.pin_block.unlink()
        except FileNotFoundError:
            pass

    def wait_for_pin_gets(self, count, timeout=3):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if sum(1 for command in self.pin_commands() if command == "get 20") >= count:
                return
            time.sleep(0.01)
        self.fail(f"timed out waiting for fake GPIO read {count}: {self.pin_commands()}")

    def start_request(self, method, path, body=None, cookie=None, headers=None, timeout=3):
        outcome = {}

        def call():
            try:
                outcome["response"] = self.request(method, path, body, cookie, headers, timeout)
            except Exception as exc:  # stored and re-raised on the test thread
                outcome["error"] = exc

        worker = threading.Thread(target=call)
        worker.start()

        def cleanup():
            self.release_pin_block()
            worker.join(8)
            if worker.is_alive():
                raise RuntimeError(f"{method} {path} test request did not finish")

        self.addCleanup(cleanup)
        return worker, outcome

    def finish_request(self, worker, outcome, timeout=8):
        worker.join(timeout)
        self.assertFalse(worker.is_alive(), "timed out waiting for asynchronous request")
        if "error" in outcome:
            raise outcome["error"]
        self.assertIn("response", outcome)
        return outcome["response"]

    def post_without_reading(self, path, payload, cookie):
        body = json.dumps(payload).encode()
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=2)
        self.addCleanup(sock.close)
        sock.sendall((
            f"POST {path} HTTP/1.1\r\nHost: localhost:{self.port}\r\n"
            f"Cookie: {cookie}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
        ).encode() + body)
        return sock

    def wait_for_audit(self, action, result, timeout=3):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            matches = [row for row in self.audit()
                       if row["action"] == action and row["result"] == result]
            if matches:
                return matches[0]
            time.sleep(0.01)
        self.fail(f"timed out waiting for audit {action}/{result}: {self.audit()}")

    def confirm(self, cookie, action="cmos_clear", ttl_s=None):
        payload = {"action": action}
        if ttl_s is not None:
            payload["ttl_s"] = ttl_s
        status, _, body = self.request("POST", "/api/auth/confirm", payload, cookie)
        self.assertEqual(status, 200, body)
        return json.loads(body)["confirm_token"]

    def test_static_files_share_the_auth_gate(self):
        for path in ("/login.html", "/styles.css"):
            self.assertEqual(self.request("GET", path)[0], 200)
        for path in ("/", "/index.html"):
            status, headers, _ = self.request("GET", path)
            self.assertEqual(status, 302)
            self.assertEqual(headers["Location"], "/login.html")
        self.assertEqual(self.request("GET", "/app.js")[0], 401)
        cookie = self.login()
        self.assertEqual(self.request("GET", "/", cookie=cookie)[0], 200)
        self.assertEqual(self.request("GET", "/app.js", cookie=cookie)[0], 200)

    def test_anonymous_apis_and_upload_are_denied_before_body(self):
        for path in ("/api/files", "/api/capabilities", "/api/power",
                     "/api/audit", "/api/auth/verify", "/api/bmc/health",
                     "/api/bmc/sensors", "/api/bmc/events", "/api/inventory"):
            self.assertEqual(self.request("GET", path)[0], 401, path)
        with socket.create_connection(("127.0.0.1", self.port), timeout=2) as sock:
            sock.sendall((
                "POST /api/upload HTTP/1.1\r\nHost: localhost\r\n"
                f"Content-Type: multipart/form-data; boundary={BOUNDARY}\r\n"
                "Content-Length: 1048576\r\nExpect: 100-continue\r\n\r\n"
            ).encode())
            response = b""
            while b"\r\n\r\n" not in response:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                response += chunk
            self.assertTrue(response.startswith(b"HTTP/1.1 401"), response)
            self.assertNotIn(b"100 Continue", response)
        self.assertEqual(list((self.root / "uploads").iterdir()), [])
        self.assertEqual(self.pin_commands(), [])

    def test_websocket_upgrades_require_the_same_session(self):
        cookie = self.login()
        token = "khub_" + os.urandom(32).hex()
        digest = hashlib.sha256(token.encode()).hexdigest()
        (self.root / "hub-tokens").write_text(f"disk:{digest}:nbd:0\n")
        proxy = "X-KVM-NBD-Authorized: yes\r\n"
        for path in ("/control", "/ws/client"):
            for session, proxy_header, expected in ((None, "", 401), (cookie, "", 101),
                                                    (None, proxy, 401),
                                                    (None, proxy + f"Authorization: Bearer {token}\r\n",
                                                     101 if path == "/ws/client" else 401)):
                with socket.create_connection(("127.0.0.1", self.port), timeout=2) as sock:
                    cookie_header = f"Cookie: {session}\r\n" if session else ""
                    sock.sendall((
                        f"GET {path} HTTP/1.1\r\nHost: localhost\r\n"
                        "Connection: Upgrade\r\nUpgrade: websocket\r\n"
                        "Sec-WebSocket-Version: 13\r\n"
                        "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
                        f"{cookie_header}{proxy_header}\r\n"
                    ).encode())
                    response = b""
                    while b"\r\n\r\n" not in response:
                        chunk = sock.recv(4096)
                        if not chunk:
                            break
                        response += chunk
                    self.assertTrue(response.startswith(f"HTTP/1.1 {expected}".encode()),
                                    (path, response))
                    # Do not send any HID or NBD messages after upgrading.
        self.assertEqual(self.pin_commands(), [])

    def open_control(self, cookie):
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=2)
        self.addCleanup(sock.close)
        sock.sendall((
            "GET /control HTTP/1.1\r\nHost: localhost\r\n"
            "Connection: Upgrade\r\nUpgrade: websocket\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
            f"Cookie: {cookie}\r\n\r\n"
        ).encode())
        response = b""
        while b"\r\n\r\n" not in response:
            chunk = sock.recv(4096)
            if not chunk:
                break
            response += chunk
        self.assertTrue(response.startswith(b"HTTP/1.1 101"), response)
        return sock

    def assert_closed_for_session(self, sock, within=3):
        """The server sends a WebSocket close with 1008, which sends the page to sign in."""
        sock.settimeout(within)
        frame = sock.recv(64)
        self.assertEqual(frame[:1], b"\x88", frame)
        self.assertEqual(frame[2:4], (1008).to_bytes(2, "big"), frame)

    def assert_still_open(self, sock, wait=1.5):
        sock.settimeout(wait)
        with self.assertRaises(socket.timeout):
            sock.recv(64)

    def test_removed_or_demoted_users_lose_their_sessions_and_sockets(self):
        conf = self.root / "config/auth.conf"
        users = conf.read_text().splitlines()
        conf.write_text("\n".join(users + [users[1].replace("operator", "helper", 1)]) + "\n")
        admin, operator, helper = self.login(), self.login("operator"), self.login("helper")
        admin_socket, operator_socket, helper_socket = (
            self.open_control(admin), self.open_control(operator), self.open_control(helper))
        # operator is removed and helper becomes a viewer; admin is untouched.
        conf.write_text(users[0] + "\n" + users[1].replace("operator", "helper", 1)
                        .rsplit(":", 1)[0] + ":viewer\n")
        self.assertEqual(self.request("GET", "/api/auth/me", cookie=operator)[0], 401)
        self.assertEqual(self.request("GET", "/api/auth/me", cookie=helper)[0], 401)
        self.assertEqual(self.request("GET", "/api/auth/me", cookie=admin)[0], 200)
        self.assertEqual(self.request("GET", "/api/auth/verify", cookie=operator)[0], 401)
        self.assert_closed_for_session(operator_socket)
        self.assert_closed_for_session(helper_socket)
        self.assert_still_open(admin_socket)

    def test_sign_out_closes_that_sessions_control_socket(self):
        first, second = self.login("operator"), self.login("operator")
        first_socket, second_socket = self.open_control(first), self.open_control(second)
        self.assertEqual(self.request("POST", "/api/auth/logout", cookie=first)[0], 200)
        self.assert_closed_for_session(first_socket)
        self.assert_still_open(second_socket)

    def test_viewers_read_but_change_nothing(self):
        viewer = self.login("viewer")
        self.assertEqual(self.request("GET", "/api/capabilities", cookie=viewer)[0], 200)
        self.assertEqual(self.request("GET", "/api/files", cookie=viewer)[0], 200)
        for method, path, body in (("POST", "/api/power", {"action": "pulse"}), ("POST", "/api/power", b""),
                                   ("POST", "/api/reset", {}), ("POST", "/api/mount_file", {"filename": ""}),
                                   ("POST", "/api/delete", {"filename": "x.iso"}),
                                   ("POST", "/api/boot/select", {"id": "x"}),
                                   ("PATCH", "/api/netboot", {"enabled": False})):
            with self.subTest(method=method, path=path):
                status, _, reply = self.request(method, path, body, viewer)
                self.assertEqual(status, 403, reply)
        with socket.create_connection(("127.0.0.1", self.port), timeout=2) as sock:
            sock.sendall((
                "GET /control HTTP/1.1\r\nHost: localhost\r\n"
                "Connection: Upgrade\r\nUpgrade: websocket\r\n"
                "Sec-WebSocket-Version: 13\r\n"
                "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
                f"Cookie: {viewer}\r\n\r\n"
            ).encode())
            self.assertTrue(sock.recv(4096).startswith(b"HTTP/1.1 403"))
        self.assertEqual(self.audit(), [])
        upload = (
            f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="file"; '
            'filename="viewer.iso"\r\nContent-Type: application/octet-stream\r\n\r\n'
        ).encode() + b"x" * 64 + f"\r\n--{BOUNDARY}--\r\n".encode()
        self.assertEqual(self.request("POST", "/api/upload", upload, viewer, {
            "Content-Type": f"multipart/form-data; boundary={BOUNDARY}"})[0], 401)
        self.assertFalse((self.root / "uploads/viewer.iso").exists())
        self.assertEqual(self.pin_commands(), [])
        # Signing out is not a change to the server.
        self.assertEqual(self.request("POST", "/api/auth/logout", cookie=viewer)[0], 200)

    def test_roles_other_than_admin_operator_and_viewer_cannot_sign_in(self):
        status, _, body = self.request("POST", "/api/auth/login", {
            "username": "auditor", "password": PASSWORD,
        })
        self.assertEqual((status, json.loads(body)["error"]), (403, "role_not_allowed"))
        self.assertNotIn("Set-Cookie", self.request("POST", "/api/auth/login", {
            "username": "auditor", "password": PASSWORD,
        })[1])

    def test_sign_in_fails_when_the_session_cannot_be_saved(self):
        kept = self.login()
        sessions = self.root / "sessions"
        before = sorted(sessions.iterdir())
        credentials = {"username": "admin", "password": PASSWORD}
        # Nothing can be written, then all but the last byte of a session file.
        size = len((sessions / kept.split("=", 1)[1]).read_bytes())
        soft, hard = resource.prlimit(self.process.pid, resource.RLIMIT_FSIZE)
        for limit in (0, size - 1):
            with self.subTest(limit=limit):
                resource.prlimit(self.process.pid, resource.RLIMIT_FSIZE, (limit, hard))
                status, headers, body = self.request("POST", "/api/auth/login", credentials)
                resource.prlimit(self.process.pid, resource.RLIMIT_FSIZE, (soft, hard))
                self.assertEqual((status, json.loads(body)["error"]), (500, "session_error"))
                self.assertNotIn("Set-Cookie", headers)
                self.assertEqual(sorted(sessions.iterdir()), before)
        self.assertEqual(self.request("GET", "/api/auth/me", cookie=kept)[0], 200)
        self.assertEqual(self.request("GET", "/api/auth/me", cookie=self.login())[0], 200)

    def test_sign_in_is_audited_as_an_error_when_the_session_cannot_be_saved(self):
        self.login()
        sessions = self.root / "sessions"
        sessions.rename(self.root / "sessions-away")
        status, headers, body = self.request("POST", "/api/auth/login", {
            "username": "admin", "password": PASSWORD,
        })
        self.assertEqual((status, json.loads(body)["error"]), (500, "session_error"))
        self.assertNotIn("Set-Cookie", headers)
        self.assertEqual([(r["user"], r["result"]) for r in self.audit(include_logins=True)],
                         [("admin", "ok"), ("admin", "error")])

    def test_capabilities_and_logout_reflect_the_integrated_server(self):
        cookie = self.login()
        status, _, body = self.request("GET", "/api/capabilities", cookie=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {
            "gpio": True, "bmc": False, "netboot": False, "iscsi": False,
            "nfs": False, "usb_ncm": False, "thermal_camera": False,
            "agent": False, "wireguard": False,
        })
        status, _, body = self.request("GET", "/api/auth/me", cookie=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"user": "admin", "role": "admin"})
        self.assertEqual(self.request("GET", "/api/auth/verify", cookie=cookie)[0], 204)
        self.assertEqual(self.request("POST", "/api/auth/logout", cookie=cookie)[0], 200)
        self.assertEqual(self.request("GET", "/api/files", cookie=cookie)[0], 401)
        self.assertEqual(self.request("GET", "/api/auth/verify", cookie=cookie)[0], 401)

    def test_optional_capabilities_follow_machine_configuration(self):
        cookie = self.login()

        def flags():
            status, _, body = self.request("GET", "/api/capabilities", cookie=cookie)
            self.assertEqual(status, 200)
            return json.loads(body)

        gadget = self.root / "gadget"
        (gadget / "configs/c.1").mkdir(parents=True)
        (gadget / "UDC").write_text("")
        (gadget / "configs/c.1/ncm.usb0").symlink_to("../../functions/ncm.usb0")
        (self.root / "agent.conf").write_text("# PROVIDER=off\nPROVIDER=off\n PROVIDER = openai \n")
        (self.root / "uplink.conf").write_text("ENABLE=0\n ENABLE = 1\nTARGET=198.51.100.1\n")
        self.assertEqual([flags()[name] for name in ("usb_ncm", "agent", "wireguard")],
                         [False, True, True])

        (gadget / "UDC").write_text("dummy_udc\n")
        self.assertTrue(flags()["usb_ncm"])
        (self.root / "agent.conf").write_text("PROVIDER=off\n")
        (self.root / "uplink.conf").write_text("ENABLE=0\nTARGET=198.51.100.1\n")
        self.assertEqual([flags()[name] for name in ("usb_ncm", "agent", "wireguard")],
                         [True, False, False])

    def test_monitor_token_reads_status_and_nothing_else(self):
        token_file = self.root / "run/monitor.token"
        self.assertEqual(token_file.stat().st_mode & 0o777, 0o600)
        token = token_file.read_text().strip()
        self.assertEqual(len(token), 64)
        monitor = {"X-KVM-Monitor-Token": token}
        status, _, body = self.request("GET", "/api/agent/observation", headers=monitor)
        self.assertEqual(status, 200, body)
        self.assertIn("power", json.loads(body))
        self.assertEqual(self.request("GET", "/api/capabilities", headers=monitor)[0], 200)

        # /api/power presses the power button; the token must not reach it,
        # nor anything that changes state, nor the audit log or files.
        pins = self.pin_commands()
        for method, path in (("GET", "/api/power"), ("POST", "/api/power"), ("POST", "/api/reset"),
                             ("GET", "/api/audit"), ("GET", "/api/files"),
                             ("POST", "/api/agent/observation"), ("GET", "/app.js")):
            with self.subTest(method=method, path=path):
                self.assertEqual(self.request(method, path, b"", headers=monitor)[0], 401)
        # The dashboard page itself redirects to sign-in, as for any signed-out request.
        self.assertEqual(self.request("GET", "/", headers=monitor)[0], 302)
        self.assertEqual(self.pin_commands(), pins)
        self.assertEqual(self.request("GET", "/api/agent/observation",
                                      headers={"X-KVM-Monitor-Token": "0" * 64})[0], 401)
        self.assertEqual(self.request("GET", "/api/agent/observation",
                                      headers={"X-KVM-Monitor-Token": token[:-1]})[0], 401)
        # A valid session cookie does not rescue a bad monitor token.
        cookie = self.login()
        self.assertEqual(self.request("GET", "/api/capabilities", cookie=cookie,
                                      headers={"X-KVM-Monitor-Token": "bad"})[0], 401)

        # /api/alerts serves the monitor's state file, or says it is not running.
        status, _, body = self.request("GET", "/api/alerts", headers=monitor)
        self.assertEqual((status, json.loads(body)), (200, {"running": False}))
        (self.root / "run/alerts.json").write_text(json.dumps({"running": True, "active": []}))
        status, _, body = self.request("GET", "/api/alerts", cookie=cookie)
        self.assertEqual(json.loads(body), {"running": True, "active": []})
        (self.root / "run/alerts.json").write_text("{not json")
        self.assertEqual(json.loads(self.request("GET", "/api/alerts", cookie=cookie)[2]), {"running": False})
        self.assertEqual(self.request("POST", "/api/alerts", {}, cookie)[0], 405)

    def verify_whep(self, uri, cookie=None):
        """What Caddy's forward_auth would hear for the original request `uri`."""
        return self.request("GET", "/api/auth/verify", cookie=cookie,
                            headers={"X-Forwarded-Method": "POST", "X-Forwarded-Uri": uri})[0]

    def test_video_tokens_open_whep_only_and_end_with_the_session(self):
        self.assertEqual(self.request("GET", "/api/video/token")[0], 401)
        viewer = self.login("viewer")
        status, headers, body = self.request("GET", "/api/video/token", cookie=viewer)
        self.assertEqual(status, 200, body)
        self.assertEqual(headers["Cache-Control"], "no-store")
        reply = json.loads(body)
        token = reply["token"]
        self.assertRegex(token, r"^[0-9a-f]{64}$")
        self.assertEqual((reply["url"], reply["expires_in"]), (f"/whep/hdmi/whep?token={token}", 60))
        self.assertEqual(self.request("POST", "/api/video/token", b"", viewer)[0], 405)

        # Without any cookie the token opens the WHEP offer and its session resource...
        self.assertEqual(self.verify_whep(f"/whep/hdmi/whep?token={token}"), 204)
        self.assertEqual(self.verify_whep(f"/whep/hdmi/whep/4f1c-aa_9?x=1&token={token}"), 204)
        self.assertEqual(self.verify_whep("/whep/webcam/whep", cookie=viewer), 204)
        self.assertEqual(self.verify_whep("/whep/webcam/", cookie=viewer), 204)
        # ...and nothing else: no other path, no path that cleans to another, no other token.
        for uri in (f"/api/files?token={token}", f"/whep/../api/files?token={token}",
                    f"/whep/%2e%2e/api/files?token={token}", f"/whep//hdmi?token={token}",
                    f"/whep/./hdmi?token={token}", f"/WHEP/hdmi/whep?token={token}",
                    f"/bmc-vnc?token={token}", f"/whep/webcam/whep?token={token}",
                    f"/whep/webcam/whep/4f1c-aa_9?token={token}", "/whep/hdmi/whep?token=" + "0" * 64,
                    "/whep/hdmi/whep", f"/whep/hdmi/whep#token={token}"):
            with self.subTest(uri=uri):
                self.assertEqual(self.verify_whep(uri), 401)
        self.assertEqual(self.request("GET", "/api/auth/verify")[0], 401)
        self.assertEqual(self.request("GET", f"/api/files?token={token}")[0], 401)
        self.assertEqual(self.request("GET", "/api/files", headers={"X-Forwarded-Uri": f"/whep/x?token={token}"})[0],
                         401)
        # The monitor token cannot mint one.
        monitor = {"X-KVM-Monitor-Token": (self.root / "run/monitor.token").read_text().strip()}
        self.assertEqual(self.request("GET", "/api/video/token", headers=monitor)[0], 401)

        # Signing out ends the session's video tokens too; another session's stay.
        other = self.login("operator")
        second = json.loads(self.request("GET", "/api/video/token", cookie=other)[2])["token"]
        self.assertEqual(self.request("POST", "/api/auth/logout", cookie=viewer)[0], 200)
        self.assertEqual(self.verify_whep(f"/whep/hdmi/whep?token={token}"), 401)
        self.assertEqual(self.verify_whep(f"/whep/hdmi/whep?token={second}"), 204)
        self.assertNotIn(token, (self.root / "audit/actions.jsonl").read_text())

    def test_a_session_holds_a_bounded_number_of_video_tokens(self):
        cookie = self.login("viewer")
        tokens = [json.loads(self.request("GET", "/api/video/token", cookie=cookie)[2])["token"]
                  for _ in range(9)]
        self.assertEqual(len(set(tokens)), 9)
        self.assertEqual(self.verify_whep(f"/whep/hdmi/whep?token={tokens[0]}"), 401)  # the oldest is dropped
        for token in tokens[1:]:
            self.assertEqual(self.verify_whep(f"/whep/hdmi/whep?token={token}"), 204)

    def internal(self, body, token=None, headers=None, method="POST"):
        if token is None:
            token = (self.root / "run/audit.token").read_text().strip()
        request_headers = {"X-KVM-Internal-Token": token, **(headers or {})}
        status, _, reply = self.request(method, "/api/audit/internal", body, headers=request_headers)
        return status, json.loads(reply) if reply else None

    def test_internal_audit_records_need_the_service_token_and_a_valid_shape(self):
        token_file = self.root / "run/audit.token"
        self.assertEqual(token_file.stat().st_mode & 0o777, 0o600)
        self.assertRegex(token_file.read_text(), r"^[0-9a-f]{64}$")
        record = {"source": "kvm-hub", "action": "playbook_takeover", "result": "ok",
                  "user": "alice (hub token)", "target": "server-1", "meta": {"step": 3, "source": "spoofed"}}

        status, reply = self.internal(record)
        self.assertEqual((status, reply["status"]), (200, "ok"), reply)
        self.assertRegex(reply["request_id"], r"^[0-9a-f]{16}$")
        written = self.audit()[-1]
        self.assertEqual({key: written[key] for key in ("request_id", "user", "action", "target", "via", "result")},
                         {"request_id": reply["request_id"], "user": "alice (hub token)",
                          "action": "playbook_takeover", "target": "server-1", "via": "internal", "result": "ok"})
        self.assertEqual(written["meta"], {"step": 3, "source": "kvm-hub"})
        status, reply = self.internal({"source": "kvm-bmc", "action": "fan_release", "result": "ok"})
        self.assertEqual(status, 200)
        self.assertEqual((self.audit()[-1]["user"], self.audit()[-1]["target"]), ("kvm-bmc", ""))
        admin = self.login()
        rows = json.loads(self.request("GET", "/api/audit?action=fan_release", cookie=admin)[2])
        self.assertEqual([row["via"] for row in rows], ["internal"])

        written_before = len(self.audit())
        # A browser, even an admin's, gets nowhere without the token, and Caddy's
        # forwarded requests are refused even with it.
        self.assertEqual(self.request("POST", "/api/audit/internal", record, cookie=admin)[0], 401)
        self.assertEqual(self.internal(record, token="0" * 64)[0], 401)
        self.assertEqual(self.internal(record, token="")[0], 401)
        self.assertEqual(self.internal(record, headers={"X-Forwarded-For": "127.0.0.1"})[0], 403)
        self.assertEqual(self.internal(record, headers={"Forwarded": "for=192.0.2.1"})[0], 403)
        self.assertEqual(self.internal(None, method="GET")[0], 405)
        for bad in ({**record, "ts": "2020-01-01T00:00:00Z"}, {**record, "via": "gpio"},
                    {**record, "request_id": "x"}, {**record, "action": "Power Cycle"},
                    {**record, "action": ""}, {**record, "result": "OK"}, {**record, "source": "../x"},
                    {key: value for key, value in record.items() if key != "source"},
                    {**record, "user": "a\nb"}, {**record, "target": "x" * 257}, {**record, "meta": [1]},
                    {**record, "meta": {"pad": "x" * 5000}}, {**record, "user": 5}):
            with self.subTest(bad=bad):
                status, reply = self.internal(bad)
                self.assertEqual((status, reply["error"]), (400, "invalid_record"))
        self.assertEqual(self.internal(b"not json")[0], 400)
        self.assertEqual(self.internal(json.dumps({**record, "meta": {"pad": "x" * 9000}}).encode())[0], 413)
        self.assertEqual(len(self.audit()), written_before)

    def test_bmc_virtual_media_proxy_uses_the_hub_gate(self):
        cookie = "session=proxy-test"
        status, _, body = self.request("GET", "/api/bmc/virtual-media?server=x9-lab", headers={"Cookie": cookie})
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)["server"], "x9-lab")
        self.assertEqual(self.hub_calls[-1][:3], ("GET", "/hub/api/vmedia/x9-lab", cookie))

        payload = {"server": "x9-lab", "action": "mount", "image": "smb://hub/vmedia/rescue.iso"}
        status, _, body = self.request("POST", "/api/bmc/virtual-media", payload, headers={"Cookie": cookie})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.hub_calls[-1][:3], ("POST", "/hub/api/vmedia/x9-lab", cookie))
        self.assertEqual(json.loads(self.hub_calls[-1][3]), payload)
        boot = {"server": "x9-lab", "action": "boot", "image": "smb://hub/vmedia/rescue.iso",
                "efi": True, "persistent": False}
        status, _, body = self.request("POST", "/api/bmc/virtual-media", boot, headers={"Cookie": cookie})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.hub_calls[-1][:3], ("POST", "/hub/api/vmedia/x9-lab", cookie))
        self.assertEqual(json.loads(self.hub_calls[-1][3]), boot)

        count = len(self.hub_calls)
        self.assertEqual(self.request("GET", "/api/bmc/virtual-media?server=../other")[0], 400)
        self.assertEqual(self.request("PUT", "/api/bmc/virtual-media")[0], 405)
        self.assertEqual(len(self.hub_calls), count)

    def test_client_config_uses_secure_websocket_behind_local_tls_proxy(self):
        cookie = self.login()
        status, _, body = self.request("GET", "/api/client_config", cookie=cookie,
                                       headers={"Host": "hub.example", "X-Forwarded-Proto": "https"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["ws_url"], "wss://hub.example/ws/client")
        status, _, body = self.request("GET", "/api/client_config", cookie=cookie,
                                       headers={"Host": "hub.example"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["ws_url"], "ws://hub.example/ws/client")

    def test_thermal_policy_and_dump_follow_the_roles(self):
        import http.server

        posts = []

        class Sidecar(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                posts.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                reply = b'{"status":"ok"}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

            def log_message(self, *_args):
                pass

        try:
            sidecar = http.server.ThreadingHTTPServer(("127.0.0.1", 8002), Sidecar)
        except OSError:
            self.skipTest("port 8002 (the BMC sidecar's) is in use on this host")
        thread = threading.Thread(target=sidecar.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 1)
        self.addCleanup(sidecar.server_close)
        self.addCleanup(sidecar.shutdown)

        viewer, operator, admin = self.login("viewer"), self.login("operator"), self.login()
        policy = "/api/bmc/thermal-policy"
        self.assertEqual(self.request("POST", policy, {"profile": "quiet"})[0], 401)
        self.assertEqual(self.request("POST", policy, {"profile": "quiet"}, viewer)[0], 403)
        self.assertEqual(self.request("POST", "/api/bmc/dump", b"", viewer)[0], 403)
        self.assertEqual(self.request("GET", "/api/bmc/dump", cookie=operator)[0], 405)
        status, _, reply = self.request("POST", policy, {"mode": "auto"}, operator)
        self.assertEqual((status, json.loads(reply)["error"]), (403, "forbidden"))
        self.assertEqual(posts, [])

        self.assertEqual(self.request("POST", policy, {"profile": "quiet", "targets": {"cpu": 65}}, operator)[0], 200)
        self.assertEqual(self.request("POST", policy, {"mode": "auto", "targets": {"cpu": 75}}, admin)[0], 200)
        self.assertEqual(self.request("POST", "/api/bmc/dump", b"", operator)[0], 200)
        # The sidecar decides what loosens cooling, from the role kvm-web passes on.
        self.assertEqual(posts, [("/thermal-policy", {"profile": "quiet", "targets": {"cpu": 65}, "admin": False}),
                                 ("/thermal-policy", {"mode": "auto", "targets": {"cpu": 75}, "admin": True}),
                                 ("/dump", {})])
        rows = [(row["user"], row["action"], row["target"], row["result"]) for row in self.audit()]
        self.assertEqual(rows, [("operator", "thermal_policy", "mode=auto", "denied"),
                                ("operator", "thermal_policy", "profile=quiet targets=cpu:65", "ok"),
                                ("admin", "thermal_policy", "mode=auto targets=cpu:75", "ok"),
                                ("operator", "bmc_dump", "bmc", "ok")])

    def test_failed_sign_ins_are_throttled_per_client_and_audited(self):
        wrong = {"username": "admin", "password": "not-the-password"}
        right = {"username": "admin", "password": PASSWORD}
        for _ in range(5):
            self.assertEqual(self.request("POST", "/api/auth/login", wrong)[0], 401)
        # Further attempts are refused before the password is checked, even a correct one.
        status, headers, _ = self.request("POST", "/api/auth/login", right)
        self.assertEqual(status, 429)
        self.assertGreaterEqual(int(headers["Retry-After"]), 1)
        # Another client behind the reverse proxy is not locked out with it.
        other = {"X-Forwarded-For": "203.0.113.9"}
        self.assertEqual(self.request("POST", "/api/auth/login", right, headers=other)[0], 200)

        logins = [record for record in self.audit(include_logins=True) if record["action"] == "login"]
        self.assertEqual([record["result"] for record in logins], ["denied"] * 5 + ["throttled", "ok"])
        self.assertEqual([record["user"] for record in logins], ["anonymous"] * 6 + ["admin"])
        self.assertEqual(logins[-1]["target"], "203.0.113.9")
        raw = (self.root / "audit/actions.jsonl").read_text()
        self.assertNotIn(PASSWORD, raw)
        self.assertNotIn("not-the-password", raw)

        # Once the lockout ends, the right password signs in again.
        deadline = time.monotonic() + 15
        while (status := self.request("POST", "/api/auth/login", right)[0]) == 429 and time.monotonic() < deadline:
            time.sleep(0.2)
        self.assertEqual(status, 200)

    def test_tunnel_sign_ins_are_throttled_per_real_client(self):
        # Through the tunnel Caddy keeps Cloudflare's list and appends the tunnel's
        # loopback address; whatever the client sent sits further left.
        wrong = {"username": "admin", "password": "not-the-password"}
        right = {"username": "admin", "password": PASSWORD}
        for spoofed in range(5):
            tunnel = {"X-Forwarded-For": f"198.51.100.{spoofed}, 203.0.113.50, 127.0.0.1"}
            self.assertEqual(self.request("POST", "/api/auth/login", wrong, headers=tunnel)[0], 401)
        # A new spoofed entry does not escape the lockout ...
        tunnel = {"X-Forwarded-For": "198.51.100.99, 203.0.113.50, 127.0.0.1"}
        self.assertEqual(self.request("POST", "/api/auth/login", right, headers=tunnel)[0], 429)
        # ... and other tunnel users, and local clients, are not locked out with it.
        other = {"X-Forwarded-For": "203.0.113.51, 127.0.0.1"}
        self.assertEqual(self.request("POST", "/api/auth/login", right, headers=other)[0], 200)
        self.assertEqual(self.request("POST", "/api/auth/login", right)[0], 200)

    def test_ipv6_sign_ins_are_throttled_per_64(self):
        wrong = {"username": "admin", "password": "not-the-password"}
        right = {"username": "admin", "password": PASSWORD}
        for _ in range(5):
            self.assertEqual(self.request("POST", "/api/auth/login", wrong,
                                          headers={"X-Forwarded-For": "2001:db8::1"})[0], 401)
        # The next address in the same /64 is the same host as far as the throttle goes.
        self.assertEqual(self.request("POST", "/api/auth/login", right,
                                      headers={"X-Forwarded-For": "2001:db8::2"})[0], 429)
        self.assertEqual(self.request("POST", "/api/auth/login", right,
                                      headers={"X-Forwarded-For": "2001:db8:0:1::1"})[0], 200)

    def test_a_full_throttle_table_does_not_lift_a_lockout(self):
        wrong = {"username": "admin", "password": "not-the-password"}
        right = {"username": "admin", "password": PASSWORD}
        locked = {"X-Forwarded-For": "203.0.113.9"}
        for _ in range(5):
            self.assertEqual(self.request("POST", "/api/auth/login", wrong, headers=locked)[0], 401)
        # One failure each from more addresses than the table holds.
        for number in range(1100):
            other = {"X-Forwarded-For": f"198.18.{number // 256}.{number % 256}"}
            self.assertEqual(self.request("POST", "/api/auth/login", wrong, headers=other)[0], 401)
        self.assertEqual(self.request("POST", "/api/auth/login", right, headers=locked)[0], 429)

    def test_unknown_users_are_refused_like_wrong_passwords(self):
        status, _, body = self.request("POST", "/api/auth/login",
                                       {"username": "nobody", "password": PASSWORD})
        self.assertEqual((status, json.loads(body)["error"]), (401, "invalid_credentials"))

    def test_netboot_catalog_requires_session_and_audits_mutation(self):
        self.assertEqual(self.request("GET", "/api/netboot")[0], 401)
        self.assertEqual(self.request("GET", "/api/netdisk/status")[0], 401)
        self.assertEqual(self.request("GET", "/boot/menu.ipxe")[0], 401)
        self.assertEqual(self.request("POST", "/api/boot-images/import", {
            "source": "iscsi", "name": "Unauthorized", "target": "iscsi:192.168.66.20::::iqn.test:disk",
        })[0], 401)
        cookie = self.login("operator")
        self.assertEqual(self.request("GET", "/api/netboot", cookie=cookie)[0], 200)
        self.assertEqual(self.request("GET", "/api/netdisk/status", cookie=cookie)[0], 200)
        status, _, body = self.request("POST", "/api/boot-images/import", {
            "source": "iscsi", "name": "SAN disk", "target": "iscsi:192.168.66.20::::iqn.test:disk",
        }, cookie)
        self.assertEqual(status, 201, body)
        self.assertTrue(any(row["action"] == "netboot_request" and row["user"] == "operator"
                            for row in self.audit()))

    def test_authenticated_upload_publishes_and_audits_once(self):
        cookie = self.login("operator")
        payload = bytes(range(256)) * 257
        body = (
            f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="file"; '
            'filename="system-test.iso"\r\nContent-Type: application/octet-stream\r\n\r\n'
        ).encode() + payload + f"\r\n--{BOUNDARY}--\r\n".encode()
        headers = {"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"}
        status, _, reply = self.request("POST", "/api/upload", body, cookie, headers)
        self.assertEqual(status, 200, reply)
        self.assertEqual(json.loads(reply)["size"], len(payload))
        self.assertEqual((self.root / "uploads/system-test.iso").read_bytes(), payload)
        self.assertEqual(len(list((self.root / "uploads").iterdir())), 1)
        records = self.audit()
        self.assertEqual(len(records), 1)
        self.assertEqual({key: records[0][key] for key in
                          ("user", "action", "target", "via", "result")}, {
            "user": "operator", "action": "upload", "target": "system-test.iso",
            "via": "usb", "result": "ok",
        })
        self.assertEqual(self.request("POST", "/api/upload", body, cookie, headers)[0], 409)
        self.assertEqual((self.root / "uploads/system-test.iso").read_bytes(), payload)
        self.assertEqual([record["result"] for record in self.audit()], ["ok", "error"])
        status, _, reply = self.request("GET", "/api/audit?action=upload", cookie=cookie)
        self.assertEqual(status, 200)
        self.assertEqual([record["result"] for record in json.loads(reply)], ["error", "ok"])

    def test_reset_uses_mock_gpio_and_records_the_authenticated_actor(self):
        cookie = self.login("operator")
        self.assertEqual(self.request("GET", "/api/reset", cookie=cookie)[0], 405)
        status, _, body = self.request("POST", "/api/reset", {}, cookie)
        self.assertEqual(status, 200, body)
        self.assertEqual(self.pin_commands(), ["set 18 op dh", "set 18 dl", "set 18 dh"])
        records = self.audit()
        self.assertEqual(len(records), 1)
        self.assertEqual((records[0]["user"], records[0]["action"], records[0]["result"]),
                         ("operator", "reset", "ok"))

    def test_slow_actions_leave_the_server_responsive_and_run_one_at_a_time(self):
        cookie = self.login("operator")
        self.led_file.write_text("hi\n")  # On, so a cycle presses twice with a 2 s settle.
        result = {}

        def cycle():
            result["cycle"] = self.request("POST", "/api/power", {"action": "cycle"},
                                           cookie, timeout=8)

        worker = threading.Thread(target=cycle)
        worker.start()
        self.addCleanup(worker.join, 8)
        deadline = time.monotonic() + 3
        observation = {}
        while time.monotonic() < deadline:
            status, _, body = self.request("GET", "/api/agent/observation", cookie=cookie)
            self.assertEqual(status, 200, body)
            observation = json.loads(body)
            if observation["action_in_progress"] == "power cycle":
                break
            time.sleep(0.02)
        self.assertEqual(observation.get("action_in_progress"), "power cycle")

        # Answered while the cycle (two presses 2 s apart) still runs.
        self.assertEqual(self.request("GET", "/api/capabilities", cookie=cookie)[0], 200)
        status, _, body = self.request("GET", "/api/agent/observation", cookie=cookie)
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)["action_in_progress"], "power cycle")

        status, _, body = self.request("POST", "/api/reset", {}, cookie)
        self.assertEqual(status, 409, body)
        self.assertEqual({key: json.loads(body)[key] for key in ("error", "running")},
                         {"error": "busy", "running": "power cycle"})

        worker.join(8)
        self.assertFalse(worker.is_alive())
        self.assertEqual(result["cycle"][0], 200, result["cycle"][2])
        self.assertEqual(json.loads(result["cycle"][2])["action"], "cycle")
        presses = [command for command in self.pin_commands() if command.startswith("set ")]
        self.assertEqual(presses, ["set 17 op dh", "set 17 dl", "set 17 dh"] * 2)
        self.assertEqual([(r["action"], r["result"]) for r in self.audit()],
                         [("power", "ok"), ("power", "ok")])
        status, _, body = self.request("GET", "/api/agent/observation", cookie=cookie)
        self.assertIsNone(json.loads(body)["action_in_progress"])

    def test_confirm_token_lifetime_is_clamped(self):
        admin = self.login()
        for ttl, expected in (("100", 100), ("1", 5), ("1e999", 300), ("-1e999", 5),
                              ("1e10", 300), ("-1e10", 5)):
            body = ('{"action":"cmos_clear","ttl_s":%s}' % ttl).encode()
            status, _, reply = self.request("POST", "/api/auth/confirm", body, admin,
                                            {"Content-Type": "application/json"})
            self.assertEqual(status, 200, reply)
            self.assertEqual(json.loads(reply)["expires_in"], expected, ttl)

    def test_confirm_tokens_are_capped_per_user(self):
        admin = self.login()
        for _ in range(8):
            self.confirm(admin)
        status, headers, body = self.request("POST", "/api/auth/confirm", {"action": "cmos_clear"}, admin)
        self.assertEqual((status, json.loads(body)["error"]), (429, "too_many_tokens"))
        self.assertIn("Retry-After", headers)
        # Another admin's tokens are counted on their own.
        conf = self.root / "config/auth.conf"
        conf.write_text(conf.read_text() + conf.read_text().splitlines()[0].replace("admin:", "second:", 1) + "\n")
        self.confirm(self.login("second"))
        # The unused agent action is gone, and an operator cannot mint any token.
        self.assertEqual(self.request("POST", "/api/auth/confirm", {"action": "agent_destructive"}, admin)[0], 400)
        operator = self.login("operator")
        self.assertEqual(self.request("POST", "/api/auth/confirm", {"action": "agent_destructive"}, operator)[0], 400)

    def test_cmos_requires_admin_and_a_token_for_the_right_action(self):
        operator = self.login("operator")
        self.assertEqual(self.request("POST", "/api/auth/confirm", {
            "action": "cmos_clear",
        }, operator)[0], 403)
        self.assertEqual(self.request("POST", "/api/cmos-clear", {}, operator)[0], 403)
        admin = self.login()
        self.assertEqual(self.request("POST", "/api/cmos-clear", {}, admin)[0], 403)
        wrong_token = self.confirm(admin, "sanitize_drive")
        self.assertEqual(self.request("POST", "/api/cmos-clear", {
            "confirm_token": wrong_token,
        }, admin)[0], 403)
        self.assertEqual(self.pin_commands(), [])

    def test_cmos_interlock_and_single_use_token_with_mock_gpio(self):
        cookie = self.login()
        for level, expected_error in (("hi", "power_led_on"),
                                      ("unknown", "power_state_unknown")):
            self.led_file.write_text(level + "\n")
            token = self.confirm(cookie)
            status, _, body = self.request("POST", "/api/cmos-clear", {
                "confirm_token": token,
            }, cookie)
            self.assertEqual(status, 409, body)
            self.assertEqual(json.loads(body)["error"], expected_error)
        self.assertFalse(any(command.startswith("set ") for command in self.pin_commands()))
        self.pin_log.write_text("")
        self.led_file.write_text("lo\n")
        token = self.confirm(cookie)
        status, _, body = self.request("POST", "/api/cmos-clear", {
            "confirm_token": token,
        }, cookie)
        self.assertEqual(status, 200, body)
        commands = self.pin_commands()
        self.assertEqual(commands, ["get 20"] * 5 +
                         ["set 19 op dh", "set 19 dl", "set 19 dh"])
        self.assertEqual(self.request("POST", "/api/cmos-clear", {
            "confirm_token": token,
        }, cookie)[0], 403)
        self.assertEqual(self.pin_commands(), commands)
        self.assertEqual([record["result"] for record in self.audit()], [
            "denied_power_on", "denied_state_unknown", "ok", "denied_token",
        ])

    def test_power_on_rejects_a_state_that_turns_on_during_worker_validation(self):
        cookie = self.login()
        self.arm_pin_block(3)
        worker, outcome = self.start_request("POST", "/api/power", {"action": "on"}, cookie)
        self.wait_for_pin_gets(3)
        self.led_file.write_text("hi\n")
        self.release_pin_block()

        status, _, body = self.finish_request(worker, outcome)
        self.assertEqual((status, json.loads(body)["error"]), (409, "already_on"), body)
        self.assertEqual(self.pin_sets(17), [])

    def test_cmos_rejects_a_state_that_turns_on_during_worker_validation(self):
        cookie = self.login()
        token = self.confirm(cookie)
        self.arm_pin_block(3)  # two off samples, then hold the worker inside the fresh read
        worker, outcome = self.start_request("POST", "/api/cmos-clear", {
            "confirm_token": token,
        }, cookie)
        self.wait_for_pin_gets(3)
        self.led_file.write_text("hi\n")
        self.release_pin_block()

        status, _, body = self.finish_request(worker, outcome)
        self.assertEqual((status, json.loads(body)["error"]), (409, "power_led_on"), body)
        self.assertEqual(self.pin_sets(), [])
        self.assertEqual([row["result"] for row in self.audit()], ["denied_power_on"])

    def test_cmos_revalidates_the_actor_session_after_state_sampling(self):
        cookie = self.login()
        token = self.confirm(cookie)
        self.arm_pin_block(3)
        worker, outcome = self.start_request("POST", "/api/cmos-clear", {
            "confirm_token": token,
        }, cookie)
        self.wait_for_pin_gets(3)
        # The request was valid when accepted. End that session while the hardware
        # worker is still paused; final dispatch must not rely on the stale check.
        self.assertEqual(self.request("POST", "/api/auth/logout", cookie=cookie)[0], 200)
        self.release_pin_block()

        status, _, body = self.finish_request(worker, outcome)
        self.assertEqual((status, json.loads(body)["error"]), (403, "forbidden"), body)
        self.assertEqual(self.pin_sets(), [])
        self.assertEqual(
            [(row["user"], row["action"], row["result"]) for row in self.audit()],
            [("admin", "cmos_clear", "denied_identity")])

    def test_cmos_revalidates_the_admin_role_after_state_sampling(self):
        cookie = self.login()
        token = self.confirm(cookie)
        self.arm_pin_block(3)
        worker, outcome = self.start_request("POST", "/api/cmos-clear", {
            "confirm_token": token,
        }, cookie)
        self.wait_for_pin_gets(3)
        conf = self.root / "config/auth.conf"
        lines = conf.read_text().splitlines()
        lines[0] = lines[0].rsplit(":", 1)[0] + ":viewer"
        conf.write_text("\n".join(lines) + "\n")
        self.release_pin_block()

        status, _, body = self.finish_request(worker, outcome)
        self.assertEqual((status, json.loads(body)["error"]), (403, "forbidden"), body)
        self.assertEqual(self.pin_sets(), [])
        self.assertEqual(
            [(row["user"], row["action"], row["result"]) for row in self.audit()],
            [("admin", "cmos_clear", "denied_identity")])

    def test_cmos_token_expiry_is_rechecked_before_final_dispatch(self):
        cookie = self.login()
        token = self.confirm(cookie, ttl_s=5)
        minted_before = time.time()
        self.arm_pin_block(3)
        worker, outcome = self.start_request("POST", "/api/cmos-clear", {
            "confirm_token": token,
        }, cookie, timeout=12)
        self.wait_for_pin_gets(3)
        # Well past the expiry: WSL can step the clock back by a second, making the token valid again.
        remaining = minted_before + 6.5 - time.time()
        if remaining > 0:
            time.sleep(remaining)
        self.release_pin_block()

        status, _, body = self.finish_request(worker, outcome)
        self.assertEqual((status, json.loads(body)["error"]), (403, "confirm_required"), body)
        self.assertEqual(self.pin_sets(), [])
        self.assertEqual([row["result"] for row in self.audit()], ["denied_token"])

    def test_busy_worker_neither_pulses_nor_consumes_the_cmos_token(self):
        cookie = self.login()
        conf = self.root / "config/auth.conf"
        first_admin = conf.read_text().splitlines()[0]
        conf.write_text(conf.read_text() + first_admin.replace("admin:", "second:", 1) + "\n")
        second = self.login("second")
        self.led_file.write_text("hi\n")  # a cycle presses twice with a real 2 s settle
        self.pin_log.write_text("")
        worker, outcome = self.start_request("POST", "/api/power", {"action": "cycle"},
                                             cookie, timeout=8)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and "set 17 dh" not in self.pin_commands():
            time.sleep(0.01)
        self.assertIn("set 17 dh", self.pin_commands())

        token = self.confirm(second)
        gets_before = sum(1 for command in self.pin_commands() if command == "get 20")
        status, _, body = self.request("POST", "/api/cmos-clear", {
            "confirm_token": token,
        }, second)
        reply = json.loads(body)
        self.assertEqual((status, reply["error"], reply["running"]), (409, "busy", "power cycle"), body)
        self.assertEqual(sum(1 for command in self.pin_commands() if command == "get 20"), gets_before)
        self.assertEqual(self.pin_sets(19), [])

        status, _, body = self.finish_request(worker, outcome)
        self.assertEqual((status, json.loads(body)["action"]), (200, "cycle"), body)
        self.led_file.write_text("lo\n")
        status, _, body = self.request("POST", "/api/cmos-clear", {
            "confirm_token": token,
        }, second)
        self.assertEqual((status, json.loads(body)["action"]), (200, "cmos_clear"), body)

        commands = self.pin_commands()
        self.assertEqual(self.pin_sets(19), ["set 19 op dh", "set 19 dl", "set 19 dh"])
        self.assertGreater(commands.index("set 19 op dh"), len(commands) - 1 - commands[::-1].index("set 17 dh"))
        power_rows = [row for row in self.audit() if row["action"] == "power"]
        cmos_rows = [row for row in self.audit() if row["action"] == "cmos_clear"]
        self.assertEqual([row["result"] for row in power_rows], ["ok", "ok"])
        self.assertEqual([(row["user"], row["result"]) for row in cmos_rows], [("second", "ok")])

    def test_cmos_token_is_bound_to_the_original_actor_not_just_the_admin_role(self):
        admin = self.login()
        conf = self.root / "config/auth.conf"
        first_admin = conf.read_text().splitlines()[0]
        conf.write_text(conf.read_text() + first_admin.replace("admin:", "second:", 1) + "\n")
        second = self.login("second")
        token = self.confirm(admin)
        self.pin_log.write_text("")

        status, _, body = self.request("POST", "/api/cmos-clear", {
            "confirm_token": token,
        }, second)
        self.assertEqual((status, json.loads(body)["error"]), (403, "confirm_required"), body)
        self.assertEqual(self.pin_commands(), [])
        self.assertEqual(
            [(row["user"], row["action"], row["result"]) for row in self.audit()],
            [("second", "cmos_clear", "denied_token")])

        # A cross-actor probe does not consume the original actor's one-time grant.
        status, _, body = self.request("POST", "/api/cmos-clear", {
            "confirm_token": token,
        }, admin)
        self.assertEqual((status, json.loads(body)["action"]), (200, "cmos_clear"), body)
        self.assertEqual(self.pin_sets(19), ["set 19 op dh", "set 19 dl", "set 19 dh"])
        self.assertEqual([row["result"] for row in self.audit()], ["denied_token", "ok"])

    def test_cmos_disconnect_still_finishes_once_and_audits_once(self):
        cookie = self.login()
        token = self.confirm(cookie)
        self.arm_pin_block(3)
        sock = self.post_without_reading("/api/cmos-clear", {"confirm_token": token}, cookie)
        self.wait_for_pin_gets(3)
        # The connection is gone after validation but before dispatch. The accepted
        # hardware action must finish safely rather than being dropped halfway or repeated.
        sock.close()
        self.release_pin_block()

        row = self.wait_for_audit("cmos_clear", "ok")
        self.assertEqual(row["user"], "admin")
        self.assertEqual(self.pin_commands(), ["get 20"] * 5 +
                         ["set 19 op dh", "set 19 dl", "set 19 dh"])
        self.assertEqual([record["result"] for record in self.audit()], ["ok"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != "linux":
        parser.error("The complete server uses Linux NBD interfaces; run this suite on Linux.")
    for device in ("/dev/hidg0", "/dev/hidg1", "/sys/kernel/config/usb_gadget/pikvm"):
        if Path(device).exists():
            parser.error(f"Refusing hardware access: {device} is present; use an isolated CI host.")
    global SERVER_BINARY
    SERVER_BINARY = args.server.resolve(strict=True)
    unittest.main(argv=[sys.argv[0]], verbosity=2)


if __name__ == "__main__":
    main()
