#!/usr/bin/env python3
"""Real Argon2 login/session/audit integration with production streaming uploads.

Runs only on loopback and stores credentials, sessions, audits, and images in a
temporary directory. No GPIO, HID, USB gadget, or NBD operations are performed.
"""

import argparse
import http.client
import http.server
import shutil
import signal
import socket
import threading
from urllib.parse import parse_qs, urlsplit
import json
import os
import resource
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_upload import BLOCK, UploadServer, part_prefix, part_suffix, wait_for


SERVER_BINARY = None
PASSWORD = "integration-password"


class AuthServer(UploadServer):
    def __init__(self, root, *, video_ttl=None):
        self.root = root
        env = os.environ.copy()
        for name in ("KVM_AUTH_DISABLED", "KVM_COOKIE_SECURE", "KVM_SESSION_TTL_S", "KVM_VIDEO_TOKEN_TTL_S"):
            env.pop(name, None)
        env.update(KVM_AUTH_CONF=str(root / "auth.conf"),
                   KVM_SESSION_DIR=str(root / "sessions"),
                   KVM_AUDIT_PATH=str(root / "audit.jsonl"),
                   KVM_MONITOR_TOKEN_PATH=str(root / "monitor.token"))
        # The real Caddy fixture verifies the default lifetime using its test clock.
        if video_ttl is not None:
            env["KVM_VIDEO_TOKEN_TTL_S"] = str(video_ttl)
        self.log = tempfile.TemporaryFile(mode="w+b")
        self.process = subprocess.Popen(
            [str(SERVER_BINARY), str(root / "uploads")],
            stdout=subprocess.PIPE, stderr=self.log, env=env, bufsize=0,
            # Python ignores SIGXFSZ. Keep that, so a write past limit_file_size() fails like a full disk.
            restore_signals=False)
        deadline = time.monotonic() + 5
        startup = []
        while time.monotonic() < deadline:
            if not select.select([self.process.stdout], [], [], 0.1)[0]:
                continue
            line = self.process.stdout.readline().decode("utf-8", errors="replace").strip()
            startup.append(line)
            if line.startswith("PORT="):
                self.port = int(line.removeprefix("PORT="))
                return
            if not line:
                break
        self.log.seek(0)
        errors = self.log.read().decode("utf-8", errors="replace")
        self.close()
        raise RuntimeError(f"Auth upload server failed: {startup!r} {errors}")

    def limit_file_size(self, size):
        """Fail the server's writes past `size` bytes of any file, or lift the limit with None."""
        _, hard = resource.prlimit(self.process.pid, resource.RLIMIT_FSIZE)
        resource.prlimit(self.process.pid, resource.RLIMIT_FSIZE, (hard if size is None else size, hard))

    def api(self, path, method="GET", body=None, cookie=None):
        headers = {}
        if cookie:
            headers["Cookie"] = cookie
        if body is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(body)
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request(method, path, body, headers)
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()


class AuthUploadIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.password_hash = subprocess.check_output(
            [str(SERVER_BINARY), "--fixture-hash"], text=True).strip()
        if not cls.password_hash.startswith("$argon2id$"):
            raise RuntimeError("Test fixture did not produce an Argon2id hash")

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="kvm-auth-upload-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.directory = self.root / "uploads"
        self.directory.mkdir()
        (self.root / "auth.conf").write_text(
            f"operator:{self.password_hash}:admin\nviewer:{self.password_hash}:viewer\n")
        self.server = AuthServer(self.root)
        self.addCleanup(self.server.close)

    def login(self, user="operator"):
        status, headers, body = self.server.api(
            "/api/auth/login", "POST", {"username": user, "password": PASSWORD})
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)["user"], user)
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", headers["Set-Cookie"])
        return headers["Set-Cookie"].split(";", 1)[0]

    @unittest.skipUnless(shutil.which("caddy"), "install Caddy to run the WHEP proxy fixture")
    def test_whep_through_the_browser_proxy(self):
        offers = []
        ticket = {"token": None}

        class Media(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass  # never log the request line or query

            def do_POST(self):
                uri = urlsplit(self.path)
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                forwarded = parse_qs(uri.query).get("token") == [ticket["token"]]
                offers.append((uri.path, forwarded, body == b"v=0\r\n"))
                self.send_response(201)
                self.send_header("Location", "/hdmi/whep/session")
                self.end_headers()

        media = http.server.HTTPServer(("127.0.0.1", 0), Media)
        self.addCleanup(media.server_close)
        threading.Thread(target=media.serve_forever, daemon=True).start()
        self.addCleanup(media.shutdown)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        template = Path(__file__).resolve().parents[2] / "config/Caddyfile"
        config = template.read_text().replace("kvm.lab {", f"http://127.0.0.1:{port} {{", 1)
        config = config.replace("tls internal", "bind 127.0.0.1", 1)
        config = config.replace("127.0.0.1:8000", f"127.0.0.1:{self.server.port}")
        config = config.replace("127.0.0.1:8889", f"127.0.0.1:{media.server_port}")
        proxy_config = self.root / "Caddyfile"
        proxy_config.write_text("{\n admin off\n}\n" + config)
        log = self.root / "proxy.log"
        with log.open("wb") as output:
            proxy = subprocess.Popen(["caddy", "run", "--config", str(proxy_config)],
                                     env=dict(os.environ, XDG_CONFIG_HOME=str(self.root),
                                              XDG_DATA_HOME=str(self.root)),
                                     stdout=output, stderr=subprocess.STDOUT)
        self.addCleanup(proxy.wait, 5)
        self.addCleanup(proxy.terminate)

        def request(method, path, cookie=None):
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
            try:
                headers = {"Cookie": cookie} if cookie else {}
                if method == "POST":
                    headers["Content-Type"] = "application/sdp"
                connection.request(method, path, b"v=0\r\n" if method == "POST" else None, headers)
                result = connection.getresponse()
                return result.status, result.getheader("Location"), result.read()
            finally:
                connection.close()

        for _ in range(100):
            try:
                if request("GET", "/api/video/token")[0] == 401:
                    break
            except OSError:
                pass
            if proxy.poll() is not None:
                self.fail("Caddy failed before issuance: " + log.read_text()[-500:])
            time.sleep(0.05)
        else:
            self.fail("Caddy did not reach the session gate")

        cookie = self.login("viewer")
        status, _, body = request("GET", "/api/video/token", cookie)
        self.assertEqual(status, 200)
        ticket = json.loads(body)
        self.assertEqual(ticket["expires_in"], 60)
        offer = ticket["url"]
        status, location, _ = request("POST", offer)
        self.assertEqual(status, 201)
        self.assertTrue(location == "/whep/hdmi/whep/session", "unexpected session Location")
        self.assertEqual(offers, [("/hdmi/whep", True, True)])
        self.assertEqual(request("POST", "/whep/hdmi/whep")[0], 401)
        self.assertEqual(request("POST", offer.replace("/hdmi/", "/webcam/"))[0], 401)
        self.assertEqual(len(offers), 1)
        # Either credential can authenticate. A bad cookie does not mask a
        # valid video token, and an expired token does not veto a live session.
        invalid_cookie = cookie.split("=", 1)[0] + "=" + "0" * 64
        self.assertEqual(request("POST", offer, invalid_cookie)[0], 201)
        process = self.server.process
        process.send_signal(signal.SIGUSR1)
        self.assertTrue(select.select([process.stdout], [], [], 4)[0])
        self.assertEqual(process.stdout.readline().strip(), b"CLOCK_ADVANCED")
        self.assertEqual(request("POST", offer)[0], 401)
        self.assertEqual(len(offers), 2)
        self.assertEqual(request("POST", offer, cookie)[0], 201)
        self.assertEqual(len(offers), 3)
        proxy.terminate()
        proxy.wait(timeout=5)
        token = ticket["token"].encode()
        for path in (log, self.root / "audit.jsonl"):
            self.assertFalse(token in path.read_bytes(), "video token in fixture logs")
        self.assertFalse(token in os.pread(self.server.log.fileno(), os.fstat(self.server.log.fileno()).st_size, 0),
                         "video token in server log")

    def events(self):
        path = self.root / "audit.jsonl"
        records = [json.loads(line) for line in path.read_text().splitlines()]
        # Sign-ins are audited too; these tests are about upload events.
        return [record for record in records if record["action"] != "login"]

    def assert_events(self, cookie, expected):
        # A real API read gives the event loop a further turn and verifies that
        # audit records remain unique after connection cleanup.
        status, _, body = self.server.api("/api/audit?action=upload", cookie=cookie)
        self.assertEqual(status, 200, body)
        records = self.events()
        self.assertEqual(len(records), len(expected), records)
        self.assertEqual(len(json.loads(body)), len(expected))
        self.assertEqual(len({record["request_id"] for record in records}), len(expected))
        actual = [(event["user"], event["target"], event["result"]) for event in records]
        self.assertEqual(actual, expected)
        for event in records:
            self.assertEqual(event["action"], "upload")
            self.assertEqual(event["via"], "usb")
            self.assertEqual(event["meta"], {})
        raw = (self.root / "audit.jsonl").read_text()
        self.assertNotIn(PASSWORD, raw)
        self.assertNotIn(cookie, raw)

    def assert_denied_before_continue(self, cookie=None):
        headers = ["Expect: 100-continue"]
        if cookie:
            headers.append("Cookie: " + cookie)
        with self.server.connect() as connection:
            connection.sendall(self.server.headers(1024, extra=headers))
            # HTTPResponse hides intermediate 100 responses; inspect the wire.
            with connection.makefile("rb", buffering=0) as stream:
                status_line = stream.readline()
            self.assertTrue(status_line.startswith(b"HTTP/1.1 401 "), status_line)
        self.assertTrue(wait_for(lambda: not list(self.directory.iterdir())))

    def failed_login(self):
        """An audited request that writes no other file."""
        status, _, body = self.server.api(
            "/api/auth/login", "POST", {"username": "operator", "password": "wrong"})
        self.assertEqual(status, 401, body)

    def activity(self, cookie, query=""):
        status, _, body = self.server.api("/api/audit" + query, cookie=cookie)
        self.assertEqual(status, 200, body)
        return [event["result"] for event in json.loads(body)]

    def test_failed_audit_write_leaves_the_log_as_it_was(self):
        cookie = self.login()
        log = self.root / "audit.jsonl"
        before = log.read_bytes()
        self.server.limit_file_size(len(before) + 60)
        self.failed_login()
        self.assertEqual(log.read_bytes(), before)
        self.server.limit_file_size(None)
        self.failed_login()
        self.assertEqual(self.activity(cookie), ["denied", "ok"])
        self.assertEqual([json.loads(line)["result"] for line in log.read_text().splitlines()],
                         ["ok", "denied"])

    def test_record_after_a_partial_line_starts_its_own_line(self):
        cookie = self.login()
        log = self.root / "audit.jsonl"
        whole = log.read_bytes()
        for name, left in (("cut short", b'{"ts":"2026-12-23T00:00:00Z","request_id":"91d8'),
                           ("only the newline missing", whole.rstrip(b"\n")),
                           ("zeros after a power cut", b"\0" * 64)):
            with self.subTest(name):
                log.write_bytes(whole + left)
                self.failed_login()
                kept, added = log.read_bytes().removeprefix(whole).split(b"\n", 1)
                self.assertEqual(kept, left)
                self.assertEqual(json.loads(added)["result"], "denied")
                self.assertEqual(self.activity(cookie, "?limit=1"), ["denied"])

    def test_activity_skips_damaged_lines(self):
        cookie = self.login()
        log = self.root / "audit.jsonl"
        good = log.read_text().strip()
        damaged = [good[:70], good[:70] + good, good + good, good + "x", "[1]", "null", "text",
                   "\0" * 8 + good]
        log.write_text("\n".join([good, *damaged, good, *damaged]) + "\n")
        self.assertEqual(self.activity(cookie), ["ok", "ok"])
        # Damaged lines do not use up the limit, and a filter that matches their text still skips them.
        self.assertEqual(self.activity(cookie, "?limit=2"), ["ok", "ok"])
        self.assertEqual(self.activity(cookie, "?action=login"), ["ok", "ok"])

    def test_argon2_login_rejects_wrong_password_without_session(self):
        status, _, body = self.server.api(
            "/api/auth/login", "POST", {"username": "operator", "password": "wrong"})
        self.assertEqual(status, 401, body)
        self.assertEqual(list((self.root / "sessions").iterdir()), [])
        cookie = self.login()
        status, _, body = self.server.api("/api/auth/me", cookie=cookie)
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body), {"user": "operator", "role": "admin"})

    def test_missing_invalid_and_expired_sessions_fail_before_continue_and_io(self):
        self.assert_denied_before_continue()
        self.assert_denied_before_continue("kvm_session=not-a-session")
        cookie = self.login()
        token = cookie.split("=", 1)[1]
        (self.root / "sessions" / token).write_text(
            "user=operator\nrole=admin\nexpires=1\n")
        self.assert_denied_before_continue(cookie)
        self.assertFalse((self.root / "sessions" / token).exists())
        self.assertFalse(any(event["result"] == "ok" for event in self.events()))

    def test_real_session_upload_audits_once_after_publication(self):
        cookie = self.login()
        filename = "authenticated.iso"
        prefix = part_prefix(filename)
        total = len(prefix) + len(BLOCK) * 2 + len(part_suffix())
        with self.server.connect() as connection:
            connection.sendall(self.server.headers(
                total, extra=["Expect: 100-continue", "Cookie: " + cookie]))
            interim = bytearray()
            while not interim.endswith(b"\r\n\r\n"):
                piece = connection.recv(1)
                self.assertTrue(piece, interim)
                interim.extend(piece)
            self.assertTrue(interim.startswith(b"HTTP/1.1 100 "), interim)
            connection.sendall(prefix + BLOCK)
            self.assertTrue(wait_for(lambda: bool(list(self.directory.iterdir()))))
            self.assertFalse((self.directory / filename).exists())
            self.assertEqual(self.events(), [])
            connection.sendall(BLOCK + part_suffix())
            status, _, body = self.server.response(connection)
            self.assertEqual(status, 200, body)
            self.assertEqual(json.loads(body)["size"], len(BLOCK) * 2)
        self.assertEqual((self.directory / filename).read_bytes(), BLOCK * 2)
        self.assert_events(cookie, [("operator", filename, "ok")])

    def test_disconnect_audits_original_actor_once_after_cleanup(self):
        cookie = self.login()
        with self.server.connect() as connection:
            connection.sendall(self.server.start(
                "interrupted.iso", len(BLOCK) * 2, extra=["Cookie: " + cookie]) + BLOCK)
            self.assertTrue(wait_for(lambda: bool(list(self.directory.iterdir()))))
            self.assertEqual(self.events(), [])
        self.assertTrue(wait_for(lambda: not list(self.directory.iterdir())))
        self.assertTrue(wait_for(lambda: len(self.events()) == 1))
        self.assert_events(cookie, [("operator", "interrupted.iso", "error")])

    def test_publication_conflict_audits_failure_and_preserves_existing_file(self):
        cookie = self.login()
        filename = "existing.iso"
        (self.directory / filename).write_bytes(b"keep existing image")
        status, _, body = self.server.upload(filename, BLOCK, extra=["Cookie: " + cookie])
        self.assertEqual(status, 409, body)
        self.assertEqual((self.directory / filename).read_bytes(), b"keep existing image")
        self.assertEqual(sorted(path.name for path in self.directory.iterdir()), [filename])
        self.assert_events(cookie, [("operator", filename, "error")])

    def test_logout_invalidates_upload_session(self):
        cookie = self.login()
        status, headers, body = self.server.api("/api/auth/logout", "POST", cookie=cookie)
        self.assertEqual(status, 200, body)
        self.assertIn("Max-Age=0", headers["Set-Cookie"])
        self.assertEqual(list((self.root / "sessions").iterdir()), [])
        self.assert_denied_before_continue(cookie)

    def test_websocket_upgrade_requires_real_session(self):
        cookie = self.login()
        for session, expected in ((None, 401), (cookie, 101)):
            with self.subTest(authenticated=session is not None):
                extra = "Cookie: " + session + "\r\n" if session else ""
                with self.server.connect() as connection:
                    connection.sendall((
                        "GET /control HTTP/1.1\r\nHost: localhost\r\n"
                        "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                        "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
                        "Sec-WebSocket-Version: 13\r\n" + extra + "\r\n").encode("ascii"))
                    with connection.makefile("rb", buffering=0) as stream:
                        status_line = stream.readline()
                    self.assertTrue(status_line.startswith(f"HTTP/1.1 {expected} ".encode()),
                                    status_line)

    def test_cmos_confirm_issuance_requires_admin_without_actuating_hardware(self):
        admin = self.login()
        viewer = self.login("viewer")
        for cookie, expected in ((None, 401), (viewer, 403), (admin, 200)):
            with self.subTest(expected=expected):
                status, _, body = self.server.api(
                    "/api/auth/confirm", "POST", {"action": "cmos_clear"}, cookie)
                self.assertEqual(status, expected, body)
                if expected == 200:
                    payload = json.loads(body)
                    self.assertEqual(len(payload["confirm_token"]), 48)
                    self.assertEqual(payload["expires_in"], 60)
        self.assertEqual(self.events(), [])


class ForwardAuthFixture:
    """Loopback stand-in for the Caddy contract: forward_auth asks kvm-web's /api/auth/verify
    about the original path+query in X-Forwarded-Uri, and only a 204 proxies the offer upstream."""

    def __init__(self, verify_port):
        self.verify_port = verify_port
        self.offers = []
        import threading
        import http.server
        fixture = self

        class Upstream(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                fixture.offers.append((self.path, self.rfile.read(length)))
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *_args):
                pass

        class Proxy(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                headers = {"X-Forwarded-Uri": self.path}
                if self.headers.get("Cookie"):
                    headers["Cookie"] = self.headers["Cookie"]
                verify = http.client.HTTPConnection("127.0.0.1", fixture.verify_port, timeout=5)
                try:
                    verify.request("GET", "/api/auth/verify", None, headers)
                    verdict = verify.getresponse()
                    verdict.read()
                    status = verdict.status
                finally:
                    verify.close()
                if status != 204:
                    self.send_response(401)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                upstream = http.client.HTTPConnection("127.0.0.1", fixture.upstream_port, timeout=5)
                try:
                    upstream.request("POST", self.path, body, {"Content-Type": "application/sdp"})
                    answer = upstream.getresponse()
                    answer.read()
                    self.send_response(answer.status)
                finally:
                    upstream.close()
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *_args):
                pass

        self.upstream_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        self.upstream_port = self.upstream_server.server_address[1]
        self.proxy_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
        self.proxy_port = self.proxy_server.server_address[1]
        threading.Thread(target=self.upstream_server.serve_forever, daemon=True).start()
        threading.Thread(target=self.proxy_server.serve_forever, daemon=True).start()

    def close(self):
        self.upstream_server.shutdown()
        self.proxy_server.shutdown()
        self.upstream_server.server_close()
        self.proxy_server.server_close()

    def post_offer(self, path, cookie=None):
        headers = {"Content-Type": "application/sdp"}
        if cookie:
            headers["Cookie"] = cookie
        connection = http.client.HTTPConnection("127.0.0.1", self.proxy_port, timeout=5)
        try:
            connection.request("POST", path, b"v=0 offer", headers)
            response = connection.getresponse()
            response.read()
            return response.status
        finally:
            connection.close()


class VideoTokenIntegrationTests(unittest.TestCase):
    """UI05: signed WHEP tokens from the browser path, through a loopback forward_auth fixture."""

    @classmethod
    def setUpClass(cls):
        cls.password_hash = subprocess.check_output(
            [str(SERVER_BINARY), "--fixture-hash"], text=True).strip()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="kvm-video-token-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.directory = self.root / "uploads"
        self.directory.mkdir()
        (self.root / "auth.conf").write_text(
            f"operator:{self.password_hash}:admin\nviewer:{self.password_hash}:viewer\n")
        self.server = AuthServer(self.root, video_ttl=2)
        self.addCleanup(self.server.close)
        self.proxy = ForwardAuthFixture(self.server.port)
        self.addCleanup(self.proxy.close)

    def login(self, user="operator"):
        status, headers, body = self.server.api("/api/auth/login", "POST", {"username": user, "password": PASSWORD})
        self.assertEqual(status, 200, body)
        return headers["Set-Cookie"].split(";", 1)[0]

    def issue(self, cookie):
        status, _, body = self.server.api("/api/video/token", cookie=cookie)
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def test_signed_whep_reaches_the_upstream_only_while_the_token_is_valid(self):
        cookie = self.login()
        payload = self.issue(cookie)
        token = payload["token"]
        self.assertEqual(len(token), 64)
        self.assertEqual(payload["expires_in"], 2)

        offers = []
        # A cookieless offer carrying the valid token on the HDMI WHEP path reaches the upstream.
        self.assertEqual(self.proxy.post_offer(f"/whep/hdmi/whep?token={token}"), 200)
        offers = list(self.proxy.offers)
        self.assertEqual(len(offers), 1)
        # Compare without naming the token in the assertion: a failure must not print it.
        self.assertEqual(offers[0][0].split("?token=")[0], "/whep/hdmi/whep")
        self.assertTrue(offers[0][0].endswith(token), "upstream path does not carry the issued token")

        # The same token anywhere else, malformed or missing never reaches it.
        self.assertEqual(self.proxy.post_offer(f"/api/inventory?token={token}"), 401)
        self.assertEqual(self.proxy.post_offer("/whep/hdmi/whep"), 401)
        self.assertEqual(self.proxy.post_offer("/whep/hdmi/whep?token=" + "0" * 64), 401)
        self.assertEqual(self.proxy.post_offer(f"/whep/hdmi/whep/../hdmi/whep?token={token}"), 401)
        self.assertEqual(len(self.proxy.offers), 1)

        # Expiry: the fixture TTL is two seconds, so the same offer is refused afterwards. The wait is
        # longer because WSL can step the clock back by a second, making the token valid again.
        time.sleep(3.5)
        self.assertEqual(self.proxy.post_offer(f"/whep/hdmi/whep?token={token}"), 401)
        self.assertEqual(len(self.proxy.offers), 1)

    def test_cookie_precedence_and_token_secrecy(self):
        cookie = self.login()
        payload = self.issue(cookie)
        token = payload["token"]
        # A valid session cookie alone authorizes, and junk in the token parameter does not
        # demote it: the cookie is the stronger evidence and wins.
        self.assertEqual(self.proxy.post_offer("/whep/hdmi/whep", cookie=cookie), 200)
        self.assertEqual(self.proxy.post_offer("/whep/hdmi/whep?token=" + "0" * 64, cookie=cookie), 200)
        self.assertEqual(len(self.proxy.offers), 2)
        # A signed-out session ends the token with it: logout, then even the token fails.
        self.server.api("/api/auth/logout", "POST", cookie=cookie)
        self.assertEqual(self.proxy.post_offer(f"/whep/hdmi/whep?token={token}"), 401)
        # The token text is never written to the audit log or the server's own output.
        raw = (self.root / "audit.jsonl").read_text()
        self.assertNotIn(token, raw)
        self.server.log.seek(0)
        self.assertNotIn(token.encode(), self.server.log.read())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", type=Path, required=True)
    options, remaining = parser.parse_known_args()
    SERVER_BINARY = options.server.resolve()
    unittest.main(argv=[sys.argv[0], *remaining], verbosity=2)
