"""Configuration and readiness checks for the ATEN browser bridge, and the
bridge itself between a fake browser and a fake X9 iKVM port on loopback."""

import asyncio
import contextlib
import hashlib
import http.client
import http.server
import importlib.util
import io
import json
import os
import random
from pathlib import Path
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch
import warnings
# Before the loader below: modules first imported inside its patch.dict(sys.modules) are
# dropped again, and a later import would replace the urllib.request SessionTest patches.
import urllib.request  # noqa: F401

from required import needs, skip

ROOT = Path(__file__).resolve().parents[1]
try:
    from websockets.asyncio.server import serve  # noqa: F401
except ImportError:
    # These tests exercise helpers without starting the WebSocket server.
    server = types.ModuleType("websockets.asyncio.server")
    server.serve = None
    with patch.dict(sys.modules, {"websockets": types.ModuleType("websockets"),
                                  "websockets.asyncio": types.ModuleType("websockets.asyncio"),
                                  "websockets.asyncio.server": server}):
        spec = importlib.util.spec_from_file_location("bmc_video", ROOT / "services/kvm-bmc-video/main.py")
        video = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(video)
else:
    spec = importlib.util.spec_from_file_location("bmc_video", ROOT / "services/kvm-bmc-video/main.py")
    video = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(video)


@contextlib.contextmanager
def config_tree(selected=""):
    """A temporary /etc/kvm for video.configuration(), with the secrets folder it constrains."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        (root / "secrets").mkdir()
        with patch.object(video, "CONFIG_DIR", root), \
             patch.object(video, "SECRETS_DIR", root / "secrets"), \
             patch.dict(os.environ, {"KVM_BMC_VIDEO_TARGET": selected}):
            yield root


def write_targets(root, text):
    config = root / "bmc-targets.ini"
    config.write_text(text)
    config.chmod(0o640)
    return config


class ConfigurationTest(unittest.TestCase):
    def test_password_file_auto_driver_and_https(self):
        with config_tree() as root:
            (root / "secrets" / "x9-lab").write_text("test-password\n")
            write_targets(root,
                          "[hub]\naudit_log = ignored\n"
                          "[x9-lab]\nhost = 127.0.0.1\nuser = ADMIN\n"
                          "password_file = secrets/x9-lab\ndriver = auto\n"
                          "web = https://127.0.0.1\nverify_tls = 1\n"
                          "web_cert_sha256 = " + "AB:" * 31 + "AB\n")
            consoles, default = video.configuration()
        self.assertEqual((list(consoles), default), (["x9-lab"], "x9-lab"))
        target = consoles[default]
        self.assertEqual(target["password"], "test-password")
        self.assertEqual(target["driver"], "auto")
        self.assertEqual(target["web"], "https://127.0.0.1")
        self.assertTrue(target["verify_tls"])
        self.assertEqual(target["web_cert_sha256"], "ab" * 32)

    def test_named_target_among_multiple(self):
        text = ("[one]\nhost = 127.0.0.1\nuser = ADMIN\npassword = test\ndriver = auto\n"
                "[two]\nhost = 127.0.0.2\nuser = ADMIN\npassword = test\ndriver = auto\n")
        # Both are served; a connection that names neither must choose (see choose()).
        with config_tree() as root:
            write_targets(root, text)
            consoles, default = video.configuration()
        self.assertEqual((sorted(consoles), default), (["one", "two"], None))
        with config_tree("two") as root:
            write_targets(root, text)
            consoles, default = video.configuration()
        self.assertEqual((sorted(consoles), default), (["one", "two"], "two"))
        self.assertEqual(consoles[default]["host"], "127.0.0.2")

    def configure(self, text, selected=""):
        with config_tree(selected) as root:
            write_targets(root, text)
            return video.configuration()

    def test_every_aten_target_is_served_and_the_only_x9_is_the_default(self):
        login = "user = ADMIN\npassword = test\n"
        consoles, default = self.configure(
            f"[x9-lab]\nhost = 127.0.0.1\n{login}driver = supermicro-x9\naccess = read\n"
            f"[x10]\nhost = 127.0.0.2\n{login}driver = auto\naccess = control\n"
            f"[x11]\nhost = 127.0.0.3\n{login}driver = supermicro\n"
            f"[plain]\nhost = 127.0.0.7\n{login}"  # driver and web both default to auto
            f"[dell]\nhost = 127.0.0.4\n{login}driver = dell\n"
            f"[quiet]\nhost = 127.0.0.5\n{login}driver = auto\nweb = off\n"
            f"[ipmi-only]\nhost = 127.0.0.6\n{login}driver = ipmi\n")
        self.assertEqual(sorted(consoles), ["plain", "x10", "x11", "x9-lab"])
        self.assertEqual(default, "x9-lab")
        self.assertEqual(consoles["x10"]["access"], "control")

    def test_a_named_default_must_be_an_aten_target(self):
        text = ("[x9-lab]\nhost = 127.0.0.1\nuser = ADMIN\npassword = test\ndriver = supermicro-x9\n"
                "[dell]\nhost = 127.0.0.4\nuser = ADMIN\npassword = test\ndriver = dell\n")
        with self.assertRaisesRegex(RuntimeError, "must support the ATEN web console"):
            self.configure(text, "dell")
        with self.assertRaisesRegex(RuntimeError, "not found"):
            self.configure(text, "nope")

    def test_no_aten_target_at_all_is_an_empty_bridge_not_an_error(self):
        consoles, default = self.configure(
            "[dell]\nhost = 127.0.0.4\nuser = ADMIN\npassword = test\ndriver = dell\n")
        self.assertEqual((consoles, default), ({}, None))

    def test_a_missing_or_empty_ini_is_an_empty_bridge_not_an_error(self):
        with config_tree() as root:
            self.assertEqual(video.configuration(), ({}, None))
            write_targets(root, "")
            self.assertEqual(video.configuration(), ({}, None))

    def test_a_permission_error_checking_the_ini_is_not_an_empty_bridge(self):
        with config_tree() as root:
            write_targets(root, "[x9-lab]\nhost = 127.0.0.1\nuser = ADMIN\npassword = test\n")
            with patch.object(video.os, "stat", side_effect=PermissionError(13, "Permission denied")):
                with self.assertRaises(PermissionError):
                    video.configuration()

    def test_an_ini_changed_mid_read_fails_closed(self):
        # The replacement is deliberately a different size, so even a coarse timestamp
        # cannot hide it from the stat pair around the read.
        initial = "[x9]\nhost = 127.0.0.1\nuser = ADMIN\npassword = test\n"
        replacement = initial.replace("[x9]", "[x10]") + "; a longer non-atomic replacement\n"
        with config_tree() as root:
            config = write_targets(root, initial)
            real_read_text = Path.read_text

            def rewrite_during_read(path, *args, **kwargs):
                if path == config:
                    path.write_text(replacement)
                return real_read_text(path, *args, **kwargs)

            with patch.object(Path, "read_text", rewrite_during_read):
                with self.assertRaisesRegex(video.targets.ConfigError, "changed while"):
                    video.configuration()


class PasswordFileTest(unittest.TestCase):
    """The bridge reads password files directly, but only canonical paths inside its secrets folder."""

    def configuration(self, password_file, secrets):
        with config_tree() as root:
            folder = root / "secrets"
            for name, text in secrets.items():
                path = folder / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            write_targets(root, "[x9-lab]\nhost = 127.0.0.1\nuser = ADMIN\n"
                                f"password_file = {password_file.format(secrets=folder)}\n"
                                "driver = supermicro-x9\n")
            consoles, default = video.configuration()
            return consoles[default]

    def test_documented_relative_path(self):
        # Relative to /etc/kvm, where kvm-hub reads the same file.
        target = self.configuration("secrets/x9-lab", {"x9-lab": "from-secrets\n"})
        self.assertEqual(target["password"], "from-secrets")

    def test_absolute_path_in_secrets(self):
        target = self.configuration("{secrets}/x9-lab", {"x9-lab": "from-secrets\n"})
        self.assertEqual(target["password"], "from-secrets")

    def test_nested_path_in_secrets(self):
        target = self.configuration("secrets/lab/x9", {"lab/x9": "nested\n"})
        self.assertEqual(target["password"], "nested")

    def test_missing_file_in_secrets(self):
        with self.assertRaisesRegex(video.targets.ConfigError,
                                    r"^\[x9-lab\] cannot read password_file$"):
            self.configuration("secrets/x9-lab", {})

    def test_path_outside_secrets(self):
        with tempfile.TemporaryDirectory() as elsewhere:
            outside = Path(elsewhere, "x9-password")
            outside.write_text("outside-password\n")
            for password_file in (str(outside), "x9-password", "../x9-password", "secrets/../auth.conf",
                                  "{secrets}", "{secrets}-old/x9-lab"):
                with self.subTest(password_file=password_file):
                    with self.assertRaises(video.targets.ConfigError) as caught:
                        self.configuration(password_file, {"x9-password": "outside-password\n"})
                    message = str(caught.exception)
                    self.assertIn("secrets", message)
                    self.assertNotIn("outside-password", message)

    @unittest.skipIf(os.name != "posix", "POSIX symlinks")
    def test_a_symlink_in_secrets_cannot_escape(self):
        with tempfile.TemporaryDirectory() as elsewhere:
            outside = Path(elsewhere, "x9-password")
            outside.write_text("outside-password\n")
            with config_tree() as root:
                os.symlink(outside, root / "secrets" / "linked")
                write_targets(root, "[x9-lab]\nhost = 127.0.0.1\nuser = ADMIN\n"
                                    "password_file = secrets/linked\n"
                                    "driver = supermicro-x9\n")
                with self.assertRaises(video.targets.ConfigError) as caught:
                    video.configuration()
            self.assertIn("secrets", str(caught.exception))
            self.assertNotIn("outside-password", str(caught.exception))

    def test_a_file_changed_mid_read_fails_closed(self):
        # The replacement is deliberately a different size, so even a coarse timestamp
        # cannot hide it from the stat pair around the read.
        with config_tree() as root:
            secret = root / "secrets" / "x9-lab"
            secret.write_text("short\n")
            resolved = secret.resolve()
            real_read_text = Path.read_text

            def rotate_during_read(path, *args, **kwargs):
                if path == resolved:
                    path.write_text("a much longer replacement password\n")
                return real_read_text(path, *args, **kwargs)

            with patch.object(Path, "read_text", rotate_during_read):
                with self.assertRaisesRegex(video.targets.ConfigError, "changed while"):
                    video.read_secret(secret, [])


class SessionTest(unittest.TestCase):
    def test_auto_never_downgrades_login_to_http(self):
        target = {"host": "127.0.0.1", "user": "ADMIN", "password": "test",
                  "web": "auto", "verify_tls": True}
        with patch.object(video, "_new_session_at", side_effect=OSError("TLS unavailable")) as create:
            with self.assertRaisesRegex(RuntimeError, "BMC web session unavailable"):
                video.new_session(target)
        create.assert_called_once_with("https://127.0.0.1", "127.0.0.1", "ADMIN", "test", True)

    def test_uses_configured_https_base(self):
        target = {"host": "127.0.0.1", "user": "ADMIN", "password": "test",
                  "web": "https://127.0.0.1", "verify_tls": True}
        with patch.object(video, "_new_session_at", return_value=("user", "pass")) as create:
            self.assertEqual(video.new_session(target), ("user", "pass"))
        create.assert_called_once_with("https://127.0.0.1", "127.0.0.1", "ADMIN", "test", True)

    def test_auto_brackets_only_an_ipv6_literal_in_the_url(self):
        # https://2001:db8::1 is not a URL; the host itself keeps no brackets either
        # way, as the descriptor check and the iKVM connection compare and dial it.
        for host, base in (("2001:db8::1", "https://[2001:db8::1]"),
                           ("[2001:db8::1]", "https://[2001:db8::1]"),
                           ("192.0.2.9", "https://192.0.2.9"),
                           ("bmc9.example.com", "https://bmc9.example.com")):
            with self.subTest(host=host):
                target = {"host": host, "user": "ADMIN", "password": "test",
                          "web": "auto", "verify_tls": True}
                with patch.object(video, "_new_session_at", return_value=("user", "pass")) as create:
                    self.assertEqual(video.new_session(target), ("user", "pass"))
                create.assert_called_once_with(base, host, "ADMIN", "test", True)

    def test_https_login_uses_kvm_mcp_tls_context(self):
        # web.ssl_context, as the X9 driver uses: without verify_tls it also takes TLS 1.0.
        class Stop(Exception):
            pass

        contexts = []

        def https_handler(context=None):
            contexts.append(context)
            raise Stop

        for verify_tls in (False, True):
            with self.subTest(verify_tls=verify_tls):
                contexts.clear()
                context = object()
                with patch.object(video.web, "ssl_context", return_value=context) as made, \
                        patch.object(video.urllib.request, "HTTPSHandler", https_handler):
                    with self.assertRaises(Stop):
                        video._new_session_at("https://127.0.0.1", "127.0.0.1", "ADMIN", "test",
                                              verify_tls)
                made.assert_called_once_with(verify_tls)
                self.assertEqual(contexts, [context])

    def test_readiness_fails_when_authentication_fails(self):
        with patch.object(video, "new_session", side_effect=RuntimeError("login failed")):
            self.assertFalse(asyncio.run(video.check_ready({"host": "127.0.0.1"})))


# The web login against an X9's web CGIs on loopback, over TLS with a
# self-signed certificate, as an X9 serves it.

DESCRIPTOR = (b"<jnlp><application-desc><argument>127.0.0.1</argument>"
              b"<argument>ikvm-user</argument><argument>ikvm-pass</argument>"
              b"<argument>x</argument><argument>5900</argument></application-desc></jnlp>")


class FakeBmcWeb:
    """The X9 web CGIs the login uses (login.cgi, then url_redirect.cgi for
    the iKVM descriptor) on 127.0.0.1 over TLS with context. Each request it
    answers is kept in requests as (path, body)."""

    def __init__(self, requests, context):
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, body):
                self.send_response(200)
                self.send_header("Set-Cookie", "SID=fake; path=/")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"])).decode()
                requests.append((self.path, body))
                self.reply(b"ok")

            def do_GET(self):
                requests.append((self.path, ""))
                self.reply(DESCRIPTOR if "url_name=ikvm&" in self.path else b"ok")

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self.port = self.server.server_address[1]
        self.url = f"https://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@needs(shutil.which("openssl"), "needs the openssl command for a self-signed certificate")
class HttpsLoginTest(unittest.TestCase):
    """new_session() against FakeBmcWeb with a self-signed certificate."""

    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.certificate = (os.path.join(directory.name, "cert.pem"),
                           os.path.join(directory.name, "key.pem"))
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                        "-out", cls.certificate[0], "-keyout", cls.certificate[1],
                        "-subj", "/CN=bmc.invalid", "-days", "1"], check=True, capture_output=True)

    def setUp(self):
        self.requests = []

    def server_context(self):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(*self.certificate)
        return context

    def serve(self, context):
        """Start FakeBmcWeb; it stops when the test ends."""
        bmc = FakeBmcWeb(self.requests, context)
        self.addCleanup(bmc.close)
        return bmc

    def login(self, url, verify_tls, cert_sha256=""):
        return video.new_session({"host": "127.0.0.1", "user": "ADMIN", "password": "s3cret",
                                  "web": url, "verify_tls": verify_tls,
                                  "web_cert_sha256": cert_sha256})

    def test_certificate_pin_is_checked_before_the_password_is_sent(self):
        bmc = self.serve(self.server_context())
        with self.assertRaisesRegex(RuntimeError, "BMC web session unavailable"):
            self.login(bmc.url, False, "0" * 64)
        self.assertEqual(self.requests, [])
        der = ssl.PEM_cert_to_DER_cert(Path(self.certificate[0]).read_text())
        pin = hashlib.sha256(der).hexdigest()
        self.assertEqual(self.login(bmc.url, False, pin), ("ikvm-user", "ikvm-pass"))
        self.assertEqual(self.requests[0], ("/cgi/login.cgi", "name=ADMIN&pwd=s3cret"))

    def test_verify_tls_refuses_a_self_signed_certificate_before_the_password_goes(self):
        bmc = self.serve(self.server_context())
        with self.assertRaisesRegex(RuntimeError, "BMC web session unavailable") as caught:
            self.login(bmc.url, True)
        self.assertIsInstance(caught.exception.__cause__.reason, ssl.SSLCertVerificationError)
        self.assertEqual(self.requests, [])

    def test_without_verify_tls_the_login_still_goes_over_tls(self):
        bmc = self.serve(self.server_context())
        self.assertEqual(self.login(bmc.url, False), ("ikvm-user", "ikvm-pass"))
        self.assertEqual(self.requests[0], ("/cgi/login.cgi", "name=ADMIN&pwd=s3cret"))

    def test_without_verify_tls_a_tls_1_0_bmc_is_reached(self):
        # X9 firmware speaks only TLS 1.0, which OpenSSL 3 refuses by default.
        context = self.server_context()
        client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        client.check_hostname = False
        client.verify_mode = ssl.CERT_NONE
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                context.minimum_version = context.maximum_version = ssl.TLSVersion.TLSv1
                client.minimum_version = ssl.TLSVersion.TLSv1
            context.set_ciphers("ALL:@SECLEVEL=0")
            client.set_ciphers("ALL:@SECLEVEL=0")
        except (ssl.SSLError, ValueError):
            skip(self, "this OpenSSL cannot be set to TLS 1.0")
        bmc = self.serve(context)
        # Whether this OpenSSL completes a TLS 1.0 handshake at all, with a
        # client that allows it: if not, there is nothing to test here.
        try:
            with socket.create_connection(("127.0.0.1", bmc.port), timeout=5) as raw:
                client.wrap_socket(raw).close()
        except OSError:
            skip(self, "this OpenSSL does not complete a TLS 1.0 handshake")
        self.assertEqual(self.login(bmc.url, False), ("ikvm-user", "ikvm-pass"))
        self.assertEqual(self.requests[0], ("/cgi/login.cgi", "name=ADMIN&pwd=s3cret"))


# The bridge itself, between a FakeBrowser and a FakeBmc on loopback.

VERSION = b"RFB 003.008\n"  # the X9's protocol version
# noVNC answers with the X9's version; this browser answers with another so
# the tests can tell its answer from an echo of the X9's.
REPLY = b"RFB 003.007\n"
CHALLENGE = bytes(range(1, 25))  # what the X9 sends once ATEN is chosen
ACCEPTED = b"\0\0\0\0"
SERVER_INIT = b"ServerInit from the X9"
HEARTBEAT = b"\x15\x00\x00\x00\x01\x00\x00\x00\x00"
# The console page's noVNC logs in as "placeholder" with the password
# "placeholder", so these are the 48 bytes it sends for the credentials.
PLACEHOLDER = b"placeholder".ljust(24, b"\0") * 2
CLIENT_INIT = b"\x01"  # a shared session
# What the browser sends: its version, ATEN security (16) and the
# placeholder, then, once the X9 accepts, ClientInit in a frame of its own.
BROWSER_FRAMES = [REPLY, b"\x10", PLACEHOLDER, CLIENT_INIT]
TARGET = {"name": "x9-lab", "host": "127.0.0.1", "user": "ADMIN", "password": "test",
          "driver": "supermicro-x9", "web": "auto", "verify_tls": False, "access": "control"}
# configuration()'s answer when TARGET is the only server.
SERVED = ({"x9-lab": TARGET}, "x9-lab")
GUARD = 20  # seconds; far longer than any wait the tests expect to end, even under load
FLOOD = 32 << 20  # bytes of input, far more than loopback buffers hold


def token(number):
    """The iKVM token the fake web login hands out at its number-th login."""
    return f"ikvm-user-{number}", f"ikvm-pass-{number}"


def credentials(number):
    """What the X9 must get for that token: user and password, each padded
    to 24 bytes, then ClientInit."""
    user, password = token(number)
    return user.encode().ljust(24, b"\0") + password.encode().ljust(24, b"\0") + CLIENT_INIT


class BridgeAsyncio:
    """Stands in for main.py's asyncio, whose time limits are literals: an
    asyncio.wait_for limit there that short names lasts scale times as long,
    and any other at least GUARD, so that under load only the limit a test is
    about runs out. short names the web login's limit "login" (it is 30 s, as
    is the wait for the screen) and every other limit by its seconds. An
    asyncio.sleep lasts beat times as long. The limits that ran out are kept
    in expired, and the sleeps in slept, in main.py's seconds. open_connection
    dials the fake X9 instead and keeps the address the bridge asked for in
    dialed; ports maps a host to its own fake X9's port. All else is asyncio's own."""

    def __init__(self, scale, beat=0.01, short=()):
        self.scale = scale
        self.beat = beat
        self.short = set(short)
        self.waits = []  # each limit, named as in short
        self.expired = []
        self.slept = []
        self.dialed = []
        self.port = None  # the fake X9's
        self.ports = {}  # host: port, for tests with a fake X9 per server

    def __getattr__(self, name):
        return getattr(asyncio, name)

    async def wait_for(self, awaitable, timeout):
        name = "login" if getattr(awaitable, "__name__", "") == "web_login" else timeout
        self.waits.append(name)
        scaled = timeout * self.scale
        try:
            return await asyncio.wait_for(awaitable, scaled if name in self.short else max(scaled, GUARD))
        except asyncio.TimeoutError:
            self.expired.append(timeout)
            raise

    def sleep(self, delay, result=None):
        self.slept.append(delay)
        return asyncio.sleep(delay * self.beat, result)

    async def open_connection(self, host, port):
        self.dialed.append((host, port))
        return await asyncio.open_connection("127.0.0.1", self.ports.get(host, self.port))


async def until(condition, within=GUARD):
    """Poll until condition() holds; False if it never did."""
    deadline = time.monotonic() + within
    while not condition():
        if time.monotonic() > deadline:
            return False
        await asyncio.sleep(0.01)
    return True


async def finished(task, within=GUARD):
    """True if task ends within that many seconds."""
    done, _ = await asyncio.wait([task], timeout=within)
    return task in done


async def stop(task):
    """Cancel task and wait for it, so asyncio does not log its error."""
    task.cancel()
    await asyncio.wait([task], timeout=GUARD)
    if task.done() and not task.cancelled():
        task.exception()


class FakeBrowser:
    """The browser end of /bmc-vnc as bridge() uses it. Frames put in
    outbox go to the bridge in order, and None leaves; frames from the
    bridge land in inbox. With flood, once outbox is empty the browser
    sends that many bytes of input in frames of chunk bytes, as fast as the
    bridge takes them."""

    def __init__(self, frames=BROWSER_FRAMES, flood=0, chunk=65536, path="/bmc-vnc", headers=None):
        self.inbox = []
        self.request = types.SimpleNamespace(path=path, headers=headers or {})
        self.closed_code = None
        self.outbox = asyncio.Queue()
        for frame in frames:
            self.outbox.put_nowait(frame)
        self.flood = flood
        self.chunk = chunk

    async def send(self, frame):
        self.inbox.append(bytes(frame))

    async def close(self, code, reason):
        self.closed_code = code
        self.outbox.put_nowait(None)

    async def recv(self):
        return await self.outbox.get()

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.flood and self.outbox.empty():
            frame = bytes(min(self.flood, self.chunk))
            self.flood -= len(frame)
            return frame
        frame = await self.outbox.get()
        if frame is None:
            raise StopAsyncIteration
        return frame

    def screen(self):
        """What the X9 sent after ServerInit, however the bridge framed it."""
        return b"".join(self.inbox[3:])[len(ACCEPTED + SERVER_INIT):]


class Session:
    """One connection to the fake X9 and what the bridge sent over it."""

    def __init__(self, writer):
        self.writer = writer
        self.task = asyncio.current_task()
        self.version = self.choice = self.credentials = self.mouse = None
        self.received = bytearray()  # everything after the handshake
        self.ready = asyncio.Event()  # handshake finished
        self.resume = asyncio.Event()  # lets a held or stop-reading session go on
        self.ended = asyncio.Event()  # the bridge hung up

    def input(self):
        """What the browser typed, without heartbeats."""
        return bytes(self.received).replace(HEARTBEAT, b"")


class FakeBmc:
    """An X9 iKVM port on loopback that offers the security types in offer
    and answers the credentials with result. Connection n follows
    scripts[n], and the last script repeats:

    normal          full handshake, then records input until the bridge hangs up
    held            waits for session.resume before it sends its version
    silent          accepts, then never sends its version
    no-security     swaps versions, then never sends its security types
    half-challenge  sends 12 of the 24 challenge bytes
    no-result       takes the credentials but never answers them
    no-server-init  accepts the credentials but sends no ServerInit
    stop-reading    full handshake, then reads and sends nothing until session.resume

    A script that stops sending still reads, so it sees the bridge hang up.
    """

    def __init__(self, *scripts, offer=b"\x10", result=ACCEPTED):
        self.scripts = scripts or ("normal",)
        self.offer = offer
        self.result = result
        self.sessions = []

    async def start(self, case, host=None):
        """Listen on loopback; the bridge reaches this X9 when it dials host (any host
        without other fakes)."""
        listener = socket.socket()
        # A small receive window makes a BMC that stops reading back up fast.
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        self.server = await asyncio.start_server(self.serve, sock=listener)
        case.addAsyncCleanup(self.close)
        if host is None:
            case.aio.port = listener.getsockname()[1]
        else:
            case.aio.ports[host] = listener.getsockname()[1]
        return self

    def ready(self, index):
        return len(self.sessions) > index and self.sessions[index].ready.is_set()

    async def close(self):
        self.server.close()
        for session in self.sessions:
            session.task.cancel()
            session.writer.transport.abort()
        if self.sessions:
            await asyncio.wait([session.task for session in self.sessions], timeout=GUARD)

    async def serve(self, reader, writer):
        script = self.scripts[min(len(self.sessions), len(self.scripts) - 1)]
        session = Session(writer)
        self.sessions.append(session)
        try:
            if script == "held":
                await session.resume.wait()
            if script != "silent":
                writer.write(VERSION)
            session.version = await reader.readexactly(12)
            if script != "no-security":
                writer.write(bytes([len(self.offer)]) + self.offer)
            session.choice = await reader.readexactly(1)
            writer.write(CHALLENGE[:12] if script == "half-challenge" else CHALLENGE)
            session.credentials = await reader.readexactly(49)
            if script != "no-result":
                accepted = self.result == ACCEPTED and script != "no-server-init"
                writer.write(self.result + (SERVER_INIT if accepted else b""))
            session.mouse = await reader.readexactly(3)
            session.ready.set()
            if script == "stop-reading":
                writer.transport.pause_reading()
                await session.resume.wait()
                writer.transport.resume_reading()
            while data := await reader.read(65536):
                session.received += data
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            session.ended.set()


class BridgeCase(unittest.IsolatedAsyncioTestCase):
    """bridge() with a web login that hands out a new token each time and
    records the target, and main.py's time limits in short scale times as
    long (the others at least GUARD)."""

    scale = 1  # main.py's own limits: none of them should run out
    short = ()

    def setUp(self):
        self.logins = []

        def new_session(target):
            self.logins.append(target)
            return token(len(self.logins))

        self.patch("new_session", new_session)
        self.aio = BridgeAsyncio(self.scale, short=self.short)
        self.patch("asyncio", self.aio)

    def patch(self, name, value):
        patcher = patch.object(video, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def launch(self, coroutine):
        """Run coroutine as a task; it is stopped when the test ends."""
        task = asyncio.create_task(coroutine)
        self.addAsyncCleanup(stop, task)
        return task

    def spawn(self, browser):
        """Start bridge() for browser; it is stopped when the test ends."""
        return self.launch(video.bridge(browser, TARGET))


class HandshakeTest(BridgeCase):
    async def test_injects_the_pi_token_in_place_of_the_browser_placeholder(self):
        bmc = await FakeBmc().start(self)
        browser = FakeBrowser()
        task = self.spawn(browser)
        self.assertTrue(await until(lambda: bmc.ready(0)), "the handshake did not finish")
        session = bmc.sessions[0]
        self.assertEqual(self.logins, [TARGET])
        self.assertEqual(self.aio.dialed, [("127.0.0.1", 5900)])
        # The browser sees the X9's side of the handshake: its version, its
        # security types, its challenge, then the result and ServerInit.
        self.assertEqual(browser.inbox[:3], [VERSION, b"\x01\x10", CHALLENGE])
        self.assertEqual(b"".join(browser.inbox[3:]), ACCEPTED + SERVER_INIT)
        self.assertEqual(session.version, REPLY)
        self.assertEqual(session.choice, b"\x10")
        # The X9 gets the token from the Pi's own web login, never the
        # browser's placeholder, with ClientInit at once: ATEN gives
        # ClientInit too little time to wait for the browser's.
        self.assertEqual(session.credentials, b"ikvm-user-1".ljust(24, b"\0")
                         + b"ikvm-pass-1".ljust(24, b"\0") + b"\x01")
        # Absolute mouse mode, as noVNC sends absolute coordinates.
        self.assertEqual(session.mouse, b"\x36\x00\x01")
        self.assertFalse(task.done())
        self.assertEqual(self.aio.expired, [])

    async def test_passes_on_every_security_type_the_bmc_offers(self):
        bmc = await FakeBmc(offer=b"\x02\x10").start(self)  # VNC authentication and ATEN
        browser = FakeBrowser()
        self.spawn(browser)
        self.assertTrue(await until(lambda: bmc.ready(0)), "the handshake did not finish")
        self.assertEqual(browser.inbox[1], b"\x02\x02\x10")
        self.assertEqual(bmc.sessions[0].choice, b"\x10")

    async def test_accepts_the_version_replies_novnc_may_send(self):
        # noVNC answers 3.3, 3.7 or 3.8, each as "RFB 003.00x\n" (see
        # web/vendor/aten-novnc/core/rfb.js _negotiateProtocolVersion).
        for reply in (b"RFB 003.003\n", b"RFB 003.007\n", b"RFB 003.008\n"):
            with self.subTest(reply=reply):
                bmc = await FakeBmc().start(self)
                browser = FakeBrowser([reply] + BROWSER_FRAMES[1:])
                self.spawn(browser)
                self.assertTrue(await until(lambda: bmc.ready(0)), "the handshake did not finish")
                self.assertEqual(bmc.sessions[0].version, reply)


class RelayTest(BridgeCase):
    async def test_relays_both_ways_until_the_browser_leaves(self):
        bmc = await FakeBmc().start(self)
        # The browser's first frame after the handshake starts with its
        # ClientInit, which the X9 already has: that byte goes, the rest of
        # the frame and every later frame go through whole.
        browser = FakeBrowser(BROWSER_FRAMES[:3] + [CLIENT_INIT + b"pixel format", b"keys"])
        task = self.spawn(browser)
        self.assertTrue(await until(lambda: bmc.ready(0)), "the handshake did not finish")
        session = bmc.sessions[0]
        session.writer.write(b"screen")
        self.assertTrue(await until(lambda: session.input() == b"pixel formatkeys"),
                        "the browser's input did not reach the X9")
        self.assertTrue(await until(lambda: browser.screen() == b"screen"),
                        "the X9's screen did not reach the browser")
        # The browser leaving ends the bridge without an error, and the
        # bridge hangs up on the X9.
        browser.outbox.put_nowait(None)
        self.assertTrue(await finished(task), "the bridge outlived the browser")
        self.assertIsNone(task.exception())
        self.assertTrue(await until(session.ended.is_set), "the X9 connection was left open")
        self.assertEqual(self.aio.expired, [])

    async def test_bmc_hanging_up_ends_the_bridge_without_an_error(self):
        bmc = await FakeBmc().start(self)
        task = self.spawn(FakeBrowser())
        self.assertTrue(await until(lambda: bmc.ready(0)), "the handshake did not finish")
        bmc.sessions[0].writer.write_eof()
        self.assertTrue(await finished(task), "the bridge outlived the X9's session")
        self.assertIsNone(task.exception())
        self.assertTrue(await until(bmc.sessions[0].ended.is_set), "the X9 connection was left open")
        self.assertEqual(self.aio.expired, [])  # the close did not wait out its limit

    async def test_sends_the_heartbeat_every_three_seconds(self):
        # ATEN stops servicing input without the native viewer's heartbeat.
        bmc = await FakeBmc().start(self)
        self.spawn(FakeBrowser())
        self.assertTrue(await until(lambda: bmc.ready(0)), "the handshake did not finish")
        session = bmc.sessions[0]
        self.assertTrue(await until(lambda: session.received.count(HEARTBEAT) >= 3),
                        "no heartbeats reached the X9")
        self.assertEqual(session.input(), b"")  # whole heartbeats and nothing else
        self.assertEqual(set(self.aio.slept), {3})

    async def test_a_failed_heartbeat_ends_the_bridge_while_frames_continue(self):
        # The X9 connection is fine for everything but the heartbeat write, which
        # fails once armed. Without the heartbeat ATEN services no input, so the
        # session must end even though the screen keeps moving.
        bmc = await FakeBmc().start(self)
        dial = self.aio.open_connection

        class HeartbeatFailingWriter:
            def __init__(self, writer):
                self.writer = writer
                self.armed = False

            def write(self, data):
                if self.armed and data == HEARTBEAT:
                    raise ConnectionError("heartbeat write failed")
                self.writer.write(data)

            def __getattr__(self, name):  # drain, close, wait_closed pass through
                return getattr(self.writer, name)

        async def open_connection(host, port):
            reader, writer = await dial(host, port)
            self.wrapped = HeartbeatFailingWriter(writer)
            return reader, self.wrapped

        self.aio.open_connection = open_connection
        browser = FakeBrowser()
        task = self.spawn(browser)
        self.assertTrue(await until(lambda: bmc.ready(0)), "the handshake did not finish")
        session = bmc.sessions[0]
        # Input and screen both cross while the heartbeat still passes.
        browser.outbox.put_nowait(b"<keys")
        session.writer.write(b">screen")
        self.assertTrue(await until(lambda: session.input() == b"<keys"),
                        "input did not reach the X9")
        self.assertTrue(await until(lambda: browser.screen() == b">screen"),
                        "the screen did not reach the browser")
        self.wrapped.armed = True
        self.assertTrue(await finished(task), "the bridge outlived its heartbeat")
        self.assertIsInstance(task.exception(), ConnectionError)
        self.assertTrue(await until(session.ended.is_set), "the X9 connection was left open")
        self.assertEqual(self.aio.expired, [])


class ViewersTest(BridgeCase):
    async def relay(self, browser, session, text):
        """text typed in browser reaches the X9 of session, and text drawn
        by that X9 reaches browser."""
        browser.outbox.put_nowait(b"<" + text)
        session.writer.write(b">" + text)
        self.assertTrue(await until(lambda: session.input().endswith(b"<" + text)),
                        f"input {text} did not reach the X9")
        self.assertTrue(await until(lambda: browser.screen().endswith(b">" + text)),
                        f"screen {text} did not reach the browser")

    async def test_two_viewers_each_have_their_own_bmc_session(self):
        # The second X9 connection waits before its version until resumed.
        bmc = await FakeBmc("normal", "held").start(self)
        first, second = FakeBrowser(), FakeBrowser()
        one = self.spawn(first)
        self.assertTrue(await until(lambda: bmc.ready(0)), "the first handshake did not finish")
        two = self.spawn(second)
        self.assertTrue(await until(lambda: len(bmc.sessions) == 2), "the second viewer never dialed")
        await self.relay(first, bmc.sessions[0], b"1 while 2 connects")
        bmc.sessions[1].resume.set()
        self.assertTrue(await until(lambda: bmc.ready(1)), "the second handshake did not finish")
        # Each viewer logged in on its own and has its own token.
        self.assertEqual(self.logins, [TARGET, TARGET])
        self.assertEqual(bmc.sessions[0].credentials, credentials(1))
        self.assertEqual(bmc.sessions[1].credentials, credentials(2))
        await self.relay(first, bmc.sessions[0], b"1 beside 2")
        await self.relay(second, bmc.sessions[1], b"2 beside 1")
        second.outbox.put_nowait(None)
        self.assertTrue(await finished(two), "the second bridge outlived its browser")
        self.assertIsNone(two.exception())
        self.assertTrue(await until(bmc.sessions[1].ended.is_set), "the second X9 connection was left open")
        await self.relay(first, bmc.sessions[0], b"1 after 2 left")
        self.assertFalse(one.done())
        self.assertFalse(bmc.sessions[0].ended.is_set())
        # Nothing crossed between the two sessions.
        self.assertEqual(bmc.sessions[0].input(), b"<1 while 2 connects<1 beside 2<1 after 2 left")
        self.assertEqual(bmc.sessions[1].input(), b"<2 beside 1")
        self.assertEqual(first.screen(), b">1 while 2 connects>1 beside 2>1 after 2 left")
        self.assertEqual(second.screen(), b">2 beside 1")
        self.assertEqual(self.aio.expired, [])

    async def handler(self):
        """main()'s handler for each /bmc-vnc connection, with main() serving
        TARGET until the test ends."""
        served = []

        @contextlib.asynccontextmanager
        async def serve(handler, *args, **kwargs):
            served.append(handler)  # what each /bmc-vnc connection runs
            yield

        self.patch("serve", serve)
        self.patch("configuration", lambda observed_secrets=None: SERVED)
        self.launch(video.main())
        self.assertTrue(await until(lambda: served), "main() did not start serving")
        return served[0]

    async def test_retry_cannot_take_an_active_viewer_but_reload_can(self):
        # Through main()'s handler: an automatic retry must not steal the X9
        # stream, while a deliberate page reload asks to take over. Caddy always
        # tags a console session cookie along; here every one is an operator's.
        self.patch("session_status", lambda cookie: 200)
        handler = await self.handler()
        bmc = await FakeBmc().start(self)
        first = FakeBrowser(headers={"Cookie": "kvm_session=op"})
        retry = FakeBrowser(headers={"Cookie": "kvm_session=op"})
        takeover = FakeBrowser(path="/bmc-vnc?takeover=1", headers={"Cookie": "kvm_session=op"})
        one = self.launch(handler(first))
        self.assertTrue(await until(lambda: bmc.ready(0)), "the first handshake did not finish")
        retry_task = self.launch(handler(retry))
        self.assertTrue(await finished(retry_task))
        self.assertEqual(retry.closed_code, 4010)
        self.assertEqual(len(bmc.sessions), 1)
        self.assertEqual(self.logins, [TARGET])
        await self.relay(first, bmc.sessions[0], b"still active")

        two = self.launch(handler(takeover))
        self.assertTrue(await until(lambda: bmc.ready(1)), "reload did not take over")
        self.assertTrue(await finished(one))
        self.assertEqual(first.closed_code, 4009)
        self.assertTrue(await until(bmc.sessions[0].ended.is_set))
        await self.relay(takeover, bmc.sessions[1], b"new active")
        self.assertFalse(two.done())
        self.assertEqual(self.logins, [TARGET, TARGET])
        self.assertEqual(self.aio.expired, [])

    async def test_the_x9_is_free_again_once_its_viewer_leaves(self):
        # Without ?takeover=1, as a page's retry after a lost connection
        # asks: the viewer that left must not keep it turned away.
        handler = await self.handler()
        bmc = await FakeBmc().start(self)
        first, later = FakeBrowser(), FakeBrowser()
        one = self.launch(handler(first))
        self.assertTrue(await until(lambda: bmc.ready(0)), "the first handshake did not finish")
        first.outbox.put_nowait(None)  # the first viewer leaves
        self.assertTrue(await finished(one), "the bridge outlived its browser")
        two = self.launch(handler(later))
        self.assertTrue(await until(lambda: bmc.ready(1) or two.done()), "the later viewer was left waiting")
        self.assertIsNone(later.closed_code, "the later viewer was turned away")
        await self.relay(later, bmc.sessions[1], b"after 1 left")
        self.assertFalse(two.done())
        self.assertEqual(self.logins, [TARGET, TARGET])
        self.assertEqual(self.aio.expired, [])


class SessionEndTest(BridgeCase):
    handler = ViewersTest.handler
    relay = ViewersTest.relay

    async def test_a_viewer_is_closed_once_its_console_session_ends(self):
        # kvm-web accepts the session, cannot be reached once (a restart must not close
        # the viewer), then says it has ended: the user was signed out or removed.
        answers = [200, None, 401]
        asked = []

        def session_status(cookie):
            asked.append(cookie)
            return answers.pop(0) if answers else 401

        self.patch("session_status", session_status)
        handler = await self.handler()
        bmc = await FakeBmc().start(self)
        browser = FakeBrowser(headers={"Cookie": "kvm_session=abc"})
        task = self.launch(handler(browser))
        self.assertTrue(await until(lambda: bmc.ready(0)), "the handshake did not finish")
        self.assertTrue(await finished(task), "the viewer outlived its session")
        self.assertEqual(browser.closed_code, 1008)
        self.assertEqual(asked, ["kvm_session=abc"] * 3)
        self.assertEqual(set(self.aio.slept) - {3}, {video.SESSION_RECHECK_S})
        self.assertTrue(await until(bmc.sessions[0].ended.is_set), "the X9 connection was left open")

    async def test_a_viewer_is_closed_once_demoted_to_watching(self):
        self.patch("session_status", lambda cookie: 403)
        handler = await self.handler()
        bmc = await FakeBmc().start(self)
        browser = FakeBrowser(headers={"Cookie": "kvm_session=abc"})
        task = self.launch(handler(browser))
        self.assertTrue(await finished(task), "the viewer outlived its operator role")
        self.assertEqual(browser.closed_code, 1008)

    async def test_a_viewer_with_a_live_session_stays(self):
        asked = []
        self.patch("session_status", lambda cookie: asked.append(cookie) or 200)
        handler = await self.handler()
        bmc = await FakeBmc().start(self)
        browser = FakeBrowser(headers={"Cookie": "kvm_session=abc"})
        task = self.launch(handler(browser))
        self.assertTrue(await until(lambda: len(asked) >= 3), "the session was not rechecked")
        await self.relay(browser, bmc.sessions[0], b"still here")
        self.assertFalse(task.done())
        self.assertIsNone(browser.closed_code)


class TakeoverTest(BridgeCase):
    """A takeover displaces the active viewer, which cannot be undone, so the handler
    confirms the newcomer's operator or admin role with kvm-web right then: an ended
    session, a viewer role, a kvm-web that cannot be asked or no cookie at all leaves
    the console with the viewer holding it."""

    handler = ViewersTest.handler
    relay = ViewersTest.relay

    STATUSES = {"kvm_session=op": 200, "kvm_session=view": 403,
                "kvm_session=gone": 401, "kvm_session=busy": None}

    async def test_an_unconfirmed_takeover_never_displaces_the_active_viewer(self):
        # kvm-web answers each cookie as tagged: op is an operator, view may only
        # watch, gone has ended, and busy times out, a transient failure.
        self.patch("session_status", lambda cookie: self.STATUSES.get(cookie))
        handler = await self.handler()
        bmc = await FakeBmc().start(self)
        active = FakeBrowser(headers={"Cookie": "kvm_session=op"})
        one = self.launch(handler(active))
        self.assertTrue(await until(lambda: bmc.ready(0)), "the first handshake did not finish")
        for cookie in ("kvm_session=view", "kvm_session=gone", "kvm_session=busy", None):
            with self.subTest(cookie=cookie):
                headers = {"Cookie": cookie} if cookie else {}
                newcomer = FakeBrowser(path="/bmc-vnc?takeover=1", headers=headers)
                task = self.launch(handler(newcomer))
                self.assertTrue(await finished(task), "the unconfirmed takeover was left waiting")
                self.assertEqual(newcomer.closed_code, 4010)
                self.assertEqual((len(bmc.sessions), len(self.logins)), (1, 1),
                                 "the unconfirmed viewer reached the X9")
        # The active viewer never noticed any of them.
        self.assertFalse(one.done())
        self.assertIsNone(active.closed_code)
        await self.relay(active, bmc.sessions[0], b"never displaced")
        # ...until a confirmed operator asks: that one takes over as before.
        confirmed = FakeBrowser(path="/bmc-vnc?takeover=1", headers={"Cookie": "kvm_session=op"})
        two = self.launch(handler(confirmed))
        self.assertTrue(await until(lambda: bmc.ready(1)), "the confirmed takeover did not happen")
        self.assertTrue(await finished(one))
        self.assertEqual(active.closed_code, 4009)
        await self.relay(confirmed, bmc.sessions[1], b"took over")
        self.assertFalse(two.done())
        self.assertEqual(len(self.logins), 2)

    async def test_a_transiently_unconfirmed_viewer_may_open_a_free_console(self):
        # Nothing is displaced when the console is free: Caddy checked the session
        # moments ago, so a kvm-web restart must not lock the console out. The recheck
        # closes the viewer later if the session or role does not hold.
        self.patch("session_status", lambda cookie: None)
        handler = await self.handler()
        bmc = await FakeBmc().start(self)
        browser = FakeBrowser(headers={"Cookie": "kvm_session=op"})
        task = self.launch(handler(browser))
        self.assertTrue(await until(lambda: bmc.ready(0)), "the handshake did not finish")
        await self.relay(browser, bmc.sessions[0], b"open despite the restart")
        self.assertFalse(task.done())


class RefusalTest(BridgeCase):
    async def assert_refused(self, bmc, browser, reason):
        """bridge() ends with RuntimeError(reason) and hangs up on the X9."""
        task = self.spawn(browser)
        self.assertTrue(await finished(task), "the bridge did not end")
        with self.assertRaisesRegex(RuntimeError, reason):
            task.result()
        self.assertTrue(await until(bmc.sessions[0].ended.is_set), "the X9 connection was left open")
        self.assertEqual(self.aio.expired, [])

    async def test_a_bmc_without_aten_security(self):
        bmc = await FakeBmc(offer=b"\x01\x02").start(self)  # None and VNC authentication
        browser = FakeBrowser()
        await self.assert_refused(bmc, browser, "BMC did not offer ATEN security")
        self.assertEqual(browser.inbox, [VERSION])
        self.assertIsNone(bmc.sessions[0].choice)

    async def test_a_browser_choosing_another_security_type(self):
        bmc = await FakeBmc().start(self)
        browser = FakeBrowser([REPLY, b"\x02"])  # VNC authentication
        await self.assert_refused(bmc, browser, "Browser did not choose ATEN security")
        self.assertEqual(browser.inbox, [VERSION, b"\x01\x10"])
        self.assertIsNone(bmc.sessions[0].choice)

    async def test_a_version_reply_that_is_not_one_rfb_version_is_not_forwarded(self):
        # The version is written to the X9 before any filtering: a truncated, padded,
        # miscased or text one must never cross, however closely it is shaped.
        bad_binary = (b"", b"RFB 003.008", b"RFB 003.008\nx", b"rfB 003.008\n",
                      b"RFB 3.8\n", VERSION + b"\n", b"x" * 12)
        for version in bad_binary + ("RFB 003.008\n",):
            with self.subTest(version=version):
                bmc = await FakeBmc().start(self)
                browser = FakeBrowser([version] + BROWSER_FRAMES[1:])
                await self.assert_refused(bmc, browser, "Malformed RFB version")
                self.assertIsNone(bmc.sessions[0].version)
                self.assertEqual(browser.inbox, [VERSION])

    async def test_a_placeholder_that_is_not_48_bytes(self):
        for placeholder in (PLACEHOLDER[:47], PLACEHOLDER + CLIENT_INIT):
            with self.subTest(len(placeholder)):
                bmc = await FakeBmc().start(self)
                browser = FakeBrowser([REPLY, b"\x10", placeholder])
                await self.assert_refused(bmc, browser, "Malformed iKVM handshake")
                self.assertIsNone(bmc.sessions[0].credentials)

    async def test_a_placeholder_arriving_as_a_text_frame(self):
        # 48 characters of text are not the 48 placeholder bytes: the bridge speaks
        # a binary subprotocol, and the placeholder is never re-encoded.
        bmc = await FakeBmc().start(self)
        browser = FakeBrowser([REPLY, b"\x10", "placeholder".ljust(48)])
        await self.assert_refused(bmc, browser, "Malformed iKVM handshake")
        self.assertIsNone(bmc.sessions[0].credentials)

    async def test_a_bmc_rejecting_the_token(self):
        bmc = await FakeBmc(result=b"\0\0\0\1").start(self)
        browser = FakeBrowser()
        await self.assert_refused(bmc, browser, "BMC rejected iKVM session")
        self.assertEqual(browser.inbox, [VERSION, b"\x01\x10", CHALLENGE])
        self.assertIsNone(bmc.sessions[0].mouse)

    async def test_a_text_frame_after_the_handshake(self):
        bmc = await FakeBmc().start(self)
        await self.assert_refused(bmc, FakeBrowser(BROWSER_FRAMES + ["keys"]), "Unexpected text frame")
        self.assertEqual(bmc.sessions[0].input(), b"")


def key(code, down):
    """noVNC's ATEN key event."""
    return bytes((4, 0, down, 0, 0)) + struct.pack(">I", code) + bytes(9)


def pointer(mask, x, y):
    """noVNC's ATEN pointer event."""
    return bytes((5, 0, mask)) + struct.pack(">HH", x, y) + bytes(11)


CTRL, A = 0xE0, 0x04


class HeldInputTest(BridgeCase):
    """What a viewer holds is released when it goes."""

    handler = ViewersTest.handler
    relay = ViewersTest.relay

    async def hold(self, *frames, sent=None, headers=None):
        """A viewer, through bridge(), whose frames have reached the X9."""
        bmc = await FakeBmc().start(self)
        browser = FakeBrowser([*BROWSER_FRAMES, *frames], headers=headers)
        task = self.spawn(browser)
        sent = b"".join(frames) if sent is None else sent
        self.assertTrue(await until(lambda: bmc.ready(0) and bmc.sessions[0].input() == sent))
        return bmc.sessions[0], browser, task

    async def assert_released(self, session, task, sent, release):
        self.assertTrue(await finished(task), "the viewer did not end")
        self.assertTrue(await until(session.ended.is_set), "the X9 connection was left open")
        self.assertEqual(session.input(), sent + release)

    async def test_a_dropped_browser_releases_keys_and_buttons_where_the_pointer_is(self):
        frames = (key(CTRL, 1), key(A, 1), pointer(1, 10, 20), pointer(1, 300, 400))
        session, browser, task = await self.hold(*frames)
        browser.outbox.put_nowait(None)
        await self.assert_released(session, task, b"".join(frames),
                                   pointer(0, 300, 400) + key(A, 0) + key(CTRL, 0))

    async def test_only_what_is_still_held_is_released(self):
        frames = (key(CTRL, 1), key(A, 1) + key(A, 0), pointer(1, 10, 20), pointer(0, 10, 20))
        session, browser, task = await self.hold(*frames)
        browser.outbox.put_nowait(None)
        await self.assert_released(session, task, b"".join(frames), key(CTRL, 0))

    async def test_a_viewer_holding_nothing_sends_nothing_extra(self):
        for frames in ((), (key(A, 1), key(A, 0), pointer(1, 1, 2), pointer(0, 1, 2)),
                       (key(A, 1)[:7],)):
            with self.subTest(frames=frames):
                session, browser, task = await self.hold(*frames)
                browser.outbox.put_nowait(None)
                await self.assert_released(session, task, b"".join(frames), b"")

    async def test_a_message_cut_short_is_finished_before_the_releases(self):
        cut = pointer(1, 50, 60)[:4]
        frames = (key(CTRL, 1), pointer(1, 7, 8), cut)
        session, browser, task = await self.hold(*frames)
        browser.outbox.put_nowait(None)
        await self.assert_released(session, task, b"".join(frames),
                                   bytes(14) + pointer(0, 7, 8) + key(CTRL, 0))

    async def test_a_takeover_releases_before_the_next_viewer(self):
        self.patch("session_status", lambda cookie: 200)
        handler = await self.handler()
        bmc = await FakeBmc().start(self)
        first = FakeBrowser([*BROWSER_FRAMES, key(CTRL, 1)], headers={"Cookie": "s"})
        one = self.launch(handler(first))
        self.assertTrue(await until(lambda: bmc.ready(0) and bmc.sessions[0].input() == key(CTRL, 1)))
        second = FakeBrowser(path="/bmc-vnc?takeover=1", headers={"Cookie": "s"})
        self.launch(handler(second))
        await self.assert_released(bmc.sessions[0], one, key(CTRL, 1), key(CTRL, 0))
        self.assertTrue(await until(lambda: bmc.ready(1)))
        self.assertEqual(bmc.sessions[1].input(), b"")

    async def test_a_cancel_releases_even_if_cancelled_again_while_closing(self):
        session, browser, task = await self.hold(key(CTRL, 1))
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        await self.assert_released(session, task, key(CTRL, 1), key(CTRL, 0))

    async def test_an_ended_session_releases(self):
        answers = [200]
        self.patch("session_status", lambda cookie: answers[0])
        handler = await self.handler()
        bmc = await FakeBmc().start(self)
        browser = FakeBrowser([*BROWSER_FRAMES, key(CTRL, 1)], headers={"Cookie": "s"})
        task = self.launch(handler(browser))
        self.assertTrue(await until(lambda: bmc.ready(0) and bmc.sessions[0].input() == key(CTRL, 1)))
        answers[0] = 401
        await self.assert_released(bmc.sessions[0], task, key(CTRL, 1), key(CTRL, 0))
        self.assertEqual(browser.closed_code, 1008)

    async def test_the_release_goes_before_the_close(self):
        events = []
        dial = self.aio.open_connection

        async def open_connection(host, port):
            reader, writer = await dial(host, port)
            write, close = writer.write, writer.close
            writer.write = lambda data: (events.append(bytes(data)), write(data))
            writer.close = lambda: (events.append("close"), close())
            return reader, writer

        self.aio.open_connection = open_connection
        session, browser, task = await self.hold(key(CTRL, 1))
        browser.outbox.put_nowait(None)
        await self.assert_released(session, task, key(CTRL, 1), key(CTRL, 0))
        self.assertEqual(events[-2:], [key(CTRL, 0), "close"])

    async def test_a_view_only_viewer_releases_nothing(self):
        bmc = await FakeBmc().start(self)
        browser = FakeBrowser([*BROWSER_FRAMES, key(CTRL, 1), pointer(1, 1, 2)])
        task = self.launch(video.bridge(browser, TARGET, view_only=True))
        self.assertTrue(await until(lambda: bmc.ready(0)))
        browser.outbox.put_nowait(None)
        await self.assert_released(bmc.sessions[0], task, b"", b"")


class HeldTeardownTest(BridgeCase):
    scale = 0.02
    short = (30, 1, 3)

    async def test_a_bmc_that_stopped_reading_does_not_hold_up_the_close(self):
        bmc = await FakeBmc("stop-reading").start(self)
        browser = FakeBrowser([*BROWSER_FRAMES, key(CTRL, 1)], flood=FLOOD)
        task = self.spawn(browser)
        self.assertTrue(await finished(task), "the bridge kept waiting to release or close")
        self.assertIsInstance(task.exception(), asyncio.TimeoutError)
        self.assertEqual(self.aio.expired, [30, 1, 3])
        self.assertTrue(bmc.ready(0))

class BmcWebSessions(http.server.BaseHTTPRequestHandler):
    """A BMC web interface over HTTP with four session slots."""

    def log_message(self, *args):
        pass

    def reply(self, body, status=200, cookie=None):
        self.send_response(status)
        if cookie:
            self.send_header("Set-Cookie", f"SID={cookie}; path=/")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        bmc = self.server
        if len(bmc.open) >= 4:
            return self.reply(b"too many sessions", 403)
        bmc.logins += 1
        bmc.open.add(f"secret-sid-{bmc.logins}")
        self.reply(b"ok", cookie=f"secret-sid-{bmc.logins}")

    def do_GET(self):
        bmc = self.server
        if self.path == "/cgi/logout.cgi":
            bmc.released.wait(GUARD)
            if not bmc.has_logout:
                return self.reply(b"no such page", 404)
            bmc.open.discard(self.headers.get("Cookie", "").partition("SID=")[2])
        if "url_name=ikvm&" in self.path:
            return self.reply(bmc.descriptor)
        self.reply(b"ok")


class WebLogoutTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), BmcWebSessions)
        server.open, server.logins, server.has_logout = set(), 0, True
        server.descriptor, server.released = DESCRIPTOR, threading.Event()
        server.released.set()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.released.set)
        self.bmc = server
        self.target = {"name": "x9", "host": "127.0.0.1", "user": "ADMIN", "password": "test",
                       "web": f"http://127.0.0.1:{server.server_address[1]}", "verify_tls": False}

        class Writer:
            def close(self):
                pass

            async def wait_closed(self):
                pass

        async def open_connection(host, port):
            return None, Writer()

        patcher = patch.object(video.asyncio, "open_connection", open_connection)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def freed(self):
        self.assertTrue(await until(lambda: not self.bmc.open), f"sessions left open: {len(self.bmc.open)}")

    async def test_readiness_checks_give_their_sessions_back(self):
        for _ in range(6):  # more than the BMC has slots
            self.assertTrue(await video.check_ready(self.target))
            await self.freed()

    async def test_a_failure_after_the_login_gives_the_session_back(self):
        self.bmc.descriptor = b"<jnlp/>"
        with self.assertRaisesRegex(RuntimeError, "Unexpected iKVM descriptor"):
            await asyncio.to_thread(video.new_session, self.target)
        self.assertEqual(self.bmc.logins, 1)
        await self.freed()

    async def test_a_slow_or_missing_logout_delays_nothing_and_names_no_session(self):
        self.bmc.has_logout = False
        self.bmc.released.clear()  # the logout does not answer yet
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertTrue(await asyncio.wait_for(video.check_ready(self.target), 3))
            self.bmc.released.set()
            self.assertTrue(await until(lambda: "logout failed" in output.getvalue()))
        self.assertNotIn("secret-sid", output.getvalue())


class ViewerLogoutTest(BridgeCase):
    """When a viewer's web login is given back."""

    def setUp(self):
        super().setUp()
        self.logged_out = threading.Event()
        logged_out = self.logged_out

        class Login(tuple):
            def logout(self):
                logged_out.set()

        self.login = Login(token(1))
        self.patch("new_session", lambda target: self.login)

    async def test_a_viewer_is_logged_out_only_after_it_ends(self):
        bmc = await FakeBmc().start(self)
        browser = FakeBrowser()
        task = self.spawn(browser)
        self.assertTrue(await until(lambda: bmc.ready(0)))
        self.assertFalse(self.logged_out.is_set(), "logged out while the token may be in use")
        browser.outbox.put_nowait(None)
        self.assertTrue(await finished(task))
        self.assertTrue(await until(self.logged_out.is_set), "the web session was left open")

    async def test_a_viewer_whose_ikvm_port_fails_is_logged_out(self):
        async def refused(host, port):
            raise ConnectionRefusedError

        self.aio.open_connection = refused
        with self.assertRaises(ConnectionRefusedError):
            await video.bridge(FakeBrowser(), TARGET)
        self.assertTrue(await until(self.logged_out.is_set), "the web session was left open")

    async def test_a_login_nobody_waits_for_is_logged_out(self):
        started, answer = threading.Event(), threading.Event()
        self.addCleanup(answer.set)

        def slow(target):
            started.set()
            answer.wait(GUARD)
            return self.login

        self.patch("new_session", slow)
        task = self.spawn(FakeBrowser())
        self.assertTrue(await until(started.is_set))
        await stop(task)
        answer.set()
        self.assertTrue(await until(self.logged_out.is_set), "the web session was left open")


class StallTest(BridgeCase):
    scale = 0.02  # a 10 s limit runs out after 0.2 s

    async def assert_gives_up(self, browser, limit, name=None):
        """bridge() ends with TimeoutError once main.py's limit of that
        many seconds (called name in BridgeAsyncio.short) runs out, and no
        other."""
        self.aio.short = {name or limit}
        task = self.spawn(browser)
        self.assertTrue(await finished(task), "the bridge kept waiting")
        self.assertIsInstance(task.exception(), asyncio.TimeoutError)
        self.assertEqual(self.aio.expired, [limit])

    async def test_gives_up_on_a_bmc_that_stalls_in_the_handshake(self):
        # What the browser has seen when each X9 stalls, and the limit.
        for script, shown, limit in (
                ("silent", [], 10),
                ("no-security", [VERSION], 10),
                ("half-challenge", [VERSION, b"\x01\x10"], 10),
                ("no-result", [VERSION, b"\x01\x10", CHALLENGE], 10),
                ("no-server-init", [VERSION, b"\x01\x10", CHALLENGE], 5)):
            with self.subTest(script):
                self.aio.expired.clear()
                bmc = await FakeBmc(script).start(self)
                browser = FakeBrowser()
                await self.assert_gives_up(browser, limit)
                self.assertEqual(browser.inbox, shown)
                self.assertTrue(await until(bmc.sessions[0].ended.is_set), "the X9 connection was left open")

    async def test_gives_up_on_a_bmc_that_never_accepts(self):
        async def never(host, port):
            self.aio.dialed.append((host, port))
            await asyncio.Event().wait()

        self.aio.open_connection = never
        await self.assert_gives_up(FakeBrowser(), 8)
        self.assertEqual(self.aio.dialed, [("127.0.0.1", 5900)])

    async def test_gives_up_on_a_web_login_that_never_answers(self):
        answer = threading.Event()
        self.addCleanup(answer.set)  # the login thread must end before the loop

        def new_session(target):
            answer.wait(GUARD)
            return token(1)

        self.patch("new_session", new_session)
        await self.assert_gives_up(FakeBrowser(), 30, "login")
        self.assertEqual(self.aio.dialed, [])

    async def test_a_bmc_that_stops_drawing_ends_the_session(self):
        # The console page asks for a whole frame after 6 s without one and
        # gives up by itself after 30 s.
        bmc = await FakeBmc().start(self)
        browser = FakeBrowser()
        task = self.spawn(browser)
        self.assertTrue(await until(lambda: bmc.ready(0)), "the handshake did not finish")
        session = bmc.sessions[0]
        # Each frame starts a new 30 s wait for the next, so frames keep the
        # session going however long it lasts. (Counted, not timed: sleeps
        # that overrun under load would make a timed check flaky.)
        self.aio.short = set()
        for frame in range(4):
            session.writer.write(b"frame %d" % frame)
            self.assertTrue(await until(lambda: browser.screen().endswith(b"frame %d" % frame)))
            self.assertTrue(await until(lambda: self.aio.waits.count(30) == frame + 2))
        self.assertFalse(task.done(), "the bridge ended while the X9 was still drawing")
        # ...and 30 s without one end it, heartbeats and all: the wait after
        # this last frame lasts scale times as long.
        self.aio.short = {30}
        session.writer.write(b"last frame")
        self.assertTrue(await finished(task), "the bridge kept waiting for the screen")
        self.assertTrue(browser.screen().endswith(b"last frame"))
        self.assertIsInstance(task.exception(), asyncio.TimeoutError)
        self.assertEqual(self.aio.expired, [30])
        self.assertIn(HEARTBEAT, session.received)
        self.assertTrue(await until(session.ended.is_set), "the X9 connection was left open")


class TeardownTest(BridgeCase):
    scale = 0.02  # a 30 s limit runs out after 0.6 s
    short = (30, 3)

    async def test_close_gives_up_on_a_bmc_that_stopped_reading(self):
        # The X9 stops reading and drawing while the browser floods it with
        # input, so input backs up on the Pi and the close cannot finish.
        bmc = await FakeBmc("stop-reading").start(self)
        browser = FakeBrowser(flood=FLOOD)
        task = self.spawn(browser)
        self.assertTrue(await finished(task), "the bridge kept waiting to close")
        self.assertIsInstance(task.exception(), asyncio.TimeoutError)
        # 30 s without the screen ended the session; the close gave up
        # after its 3 s, so the viewer still ends. The input relay and the
        # heartbeat wait for the X9 to take their bytes with no limit of
        # their own, so the screen read's 30 s runs out first; a limit on
        # those waits would run out before it and change this list.
        self.assertEqual(self.aio.expired, [30, 3])
        self.assertGreater(browser.flood, 0, "the browser ran out of input first")
        self.assertTrue(bmc.ready(0))


class FakeConnection:
    def respond(self, status, text):
        return int(status), text


# Client messages as the console page's noVNC sends them to an ATEN BMC.
PIXEL_FORMAT = b"\x00" + bytes(3) + b"\x20\x18\x00\x01" + bytes(12)  # SetPixelFormat, 20 bytes
ENCODINGS = b"\x02\x00\x00\x02" + struct.pack(">ii", 0, 87)  # SetEncodings with two
UPDATE = b"\x03\x01" + struct.pack(">HHHH", 0, 0, 1024, 768)  # FramebufferUpdateRequest
KEY = b"\x04\x00\x01\x00\x00\x00\x00\x00\x04" + bytes(9)  # ATEN key event: A down
POINTER = b"\x05\x00\x01\x00\x10\x00\x20" + bytes(11)  # ATEN pointer event: a click
CUT = b"\x06\x00\x00\x00" + struct.pack(">I", 5) + b"hello"  # ClientCutText
VIDEO_START = b"\x37\x07\x07\x80"  # ATEN updateInfo and runImage, sent once before the first update
VIEWING = PIXEL_FORMAT + ENCODINGS + UPDATE
# The console page's Wake: Left Shift (HID 0xE1) pressed and released, as noVNC's atenKeyEvent sends it.
WAKE_PRESS = b"\x04\x00\x01\x00\x00\x00\x00\x00\xe1" + bytes(9)
WAKE_RELEASE = b"\x04\x00\x00\x00\x00\x00\x00\x00\xe1" + bytes(9)
WAKE = WAKE_PRESS + WAKE_RELEASE
# Shift-like keys that are not the page's wake press: Right GUI (0xE7), Left Shift with a
# stray byte, and Left Shift held with A in the same message's padding.
NOT_WAKE = [b"\x04\x00\x01\x00\x00\x00\x00\x00\xe7" + bytes(9),
            b"\x04\x00\x01\x00\x00\x00\x00\x00\xe1" + bytes(8) + b"\x01",
            b"\x04\x00\x01\x00\x00\x00\x00\x00\xe1\x04" + bytes(8)]
# RFB's own 8-byte KeyEvent (Left Shift down, keysym 0xffe1) and 6-byte PointerEvent, which an
# ATEN BMC would read as the start of 18-byte events.
RFB_SHIFT = b"\x04\x01\x00\x00\x00\x00\xff\xe1"
RFB_POINTER = b"\x05\x01\x00\x10\x00\x20"


def aten_client_messages(data):
    """data cut into client messages by ATEN's lengths, written apart from main.py's; fails on a
    message cut short or of a type whose length is unknown."""
    messages = []
    offset = 0
    while offset < len(data):
        kind = data[offset]
        if kind in (0, 3, 4, 5):
            length = {0: 20, 3: 10, 4: 18, 5: 18}[kind]
        elif kind == 2:
            length = 4 + 4 * struct.unpack(">H", data[offset + 2:offset + 4])[0]
        elif kind == 6:
            length = 8 + abs(struct.unpack(">i", data[offset + 4:offset + 8])[0])
        elif data[offset:offset + 4] == b"\x37\x07\x07\x80":
            length = 4
        else:
            raise AssertionError(f"message of unknown length at {offset}: {data[offset:].hex()}")
        if offset + length > len(data):
            raise AssertionError(f"message cut short at {offset}: {data[offset:].hex()}")
        messages.append(data[offset:offset + length])
        offset += length
    return messages


class ViewOnlyInputTest(unittest.TestCase):
    """What a view-only viewer's messages leave for the BMC."""

    def test_keeps_what_viewing_needs_and_drops_keys_mouse_and_clipboard(self):
        view = video.ViewOnlyInput()
        self.assertEqual(view.filter(PIXEL_FORMAT + KEY + ENCODINGS + POINTER + CUT + UPDATE), VIEWING)
        for message in (KEY, POINTER, CUT):
            self.assertEqual(view.filter(message), b"")
        self.assertEqual(view.filter(UPDATE), UPDATE)

    def test_messages_split_across_frames(self):
        view = video.ViewOnlyInput()
        stream = KEY + PIXEL_FORMAT + POINTER + ENCODINGS + CUT + UPDATE
        self.assertEqual(b"".join(view.filter(stream[i:i + 1]) for i in range(len(stream))), VIEWING)
        for size in (2, 3, 7, 11):
            with self.subTest(size=size):
                view = video.ViewOnlyInput()
                kept = b"".join(view.filter(stream[i:i + size]) for i in range(0, len(stream), size))
                self.assertEqual(kept, VIEWING)

    def test_long_clipboard_text_is_skipped_without_keeping_it(self):
        view = video.ViewOnlyInput()
        self.assertEqual(view.filter(b"\x06\x00\x00\x00" + struct.pack(">I", 1 << 20) + b"x" * 1000), b"")
        for _ in range(1023):
            self.assertEqual(view.filter(b"x" * 1024), b"")
        self.assertEqual(view.filter(b"x" * 24 + UPDATE), UPDATE)
        self.assertEqual((view.pending, view.skip), (b"", 0))

    def test_extended_clipboard_negative_length_skips_only_its_payload(self):
        # Extended clipboard sends -n for an n-byte payload; read unsigned it would swallow ~4 GB.
        view = video.ViewOnlyInput()
        extended = b"\x06\x00\x00\x00" + struct.pack(">i", -4) + b"\x00\x00\x00\x01"
        self.assertEqual(view.filter(extended + UPDATE), UPDATE)
        self.assertEqual((view.pending, view.skip), (b"", 0))

    def test_an_oversized_clipboard_length_does_not_wedge_later_frames(self):
        for length in (-1 << 31, (1 << 20) + 1):
            with self.subTest(length=length):
                view = video.ViewOnlyInput()
                crafted = b"\x06\x00\x00\x00" + struct.pack(">i", length)
                self.assertEqual(view.filter(crafted), b"")
                self.assertEqual(view.filter(UPDATE), UPDATE)
                self.assertEqual((view.pending, view.skip), (b"", 0))

    def test_an_unknown_type_drops_the_rest_of_its_frame(self):
        view = video.ViewOnlyInput()
        self.assertEqual(view.filter(UPDATE + b"\x3c" + KEY + UPDATE), UPDATE)
        self.assertEqual(view.filter(UPDATE), UPDATE)

    def test_atens_video_start_reaches_the_bmc(self):
        # Dropped, a BMC may keep the session open and never draw: a view-only console
        # then waits for a picture that never comes.
        view = video.ViewOnlyInput()
        self.assertEqual(view.filter(VIDEO_START), VIDEO_START)
        self.assertEqual(view.filter(ENCODINGS + VIDEO_START + UPDATE), ENCODINGS + VIDEO_START + UPDATE)
        self.assertEqual(b"".join(view.filter(VIDEO_START[i:i + 1]) for i in range(4)), VIDEO_START)
        self.assertEqual((view.pending, view.skip), (b"", 0))
        # Any other 0x37 message is of unknown length, as before.
        self.assertEqual(view.filter(b"\x37\x01" + KEY + UPDATE), b"")
        self.assertEqual(view.filter(UPDATE), UPDATE)

    def test_a_wake_press_is_dropped_but_counted(self):
        self.assertEqual((video.WAKE_PRESS, video.WAKE_RELEASE), (WAKE_PRESS, WAKE_RELEASE))
        view = video.ViewOnlyInput()
        self.assertEqual(view.filter(WAKE_PRESS + UPDATE + WAKE_RELEASE), UPDATE)
        self.assertEqual(view.take_wakes(), 1)
        self.assertEqual(view.take_wakes(), 0)
        for message in [KEY, POINTER, CUT, WAKE_RELEASE] + NOT_WAKE:
            self.assertEqual(view.filter(message), b"")
        self.assertEqual(view.take_wakes(), 0)
        # Split across frames, byte by byte, it is still one wake press.
        self.assertEqual(b"".join(view.filter(WAKE_PRESS[i:i + 1]) for i in range(18)), b"")
        self.assertEqual(view.take_wakes(), 1)
        self.assertEqual((view.pending, view.skip), (b"", 0))

    def test_a_wake_press_inside_another_message_is_not_a_wake(self):
        view = video.ViewOnlyInput()
        # Inside a SetPixelFormat or SetEncodings (passed on whole, as what they are), inside
        # dropped clipboard text, and after RFB's 8-byte key event, which ATEN reads as 18 bytes.
        hidden = [b"\x00" + WAKE_PRESS + b"\x00", b"\x02\x00\x00\x05" + WAKE_PRESS + b"\x00\x00"]
        for message in hidden:
            self.assertEqual(view.filter(message), message)
        self.assertEqual(view.filter(b"\x06\x00\x00\x00" + struct.pack(">I", 18) + WAKE_PRESS), b"")
        # ATEN takes RFB_SHIFT and 10 bytes of the press as one key event; the rest starts a
        # SetPixelFormat, passed on whole as that.
        self.assertEqual(view.filter(RFB_SHIFT + WAKE_PRESS + PIXEL_FORMAT[8:]), bytes(8) + PIXEL_FORMAT[8:])
        self.assertEqual(view.take_wakes(), 0)

    def test_hostile_streams_pass_only_whole_viewing_messages(self):
        # Random mixes of every kind of message, junk and truncations, cut into random frames:
        # what reaches the BMC parses (by ATEN's lengths) into whole viewing messages only, and
        # no more wakes are counted than whole wake presses were sent.
        rng = random.Random(4217)
        pieces = [WAKE_PRESS, WAKE_RELEASE, KEY, POINTER, CUT, RFB_SHIFT, RFB_POINTER, PIXEL_FORMAT,
                  ENCODINGS, UPDATE, VIDEO_START, b"\x37\x01\x02"] + NOT_WAKE
        for _ in range(400):
            parts = []
            for _ in range(rng.randrange(1, 12)):
                piece = rng.choice(pieces)
                kind = rng.randrange(4)
                if kind == 0:
                    piece = bytes(rng.randrange(256) for _ in range(rng.randrange(1, 40)))
                elif kind == 1:
                    piece = piece[:rng.randrange(len(piece) + 1)]
                parts.append(piece)
            stream = b"".join(parts)
            cuts = sorted(rng.sample(range(len(stream) + 1), min(len(stream) + 1, rng.randrange(1, 6))))
            frames = [stream[a:b] for a, b in zip([0] + cuts, cuts + [len(stream)])]
            view = video.ViewOnlyInput()
            sent = b"".join(view.filter(frame) for frame in frames)
            with self.subTest(stream=stream.hex(), frames=len(frames)):
                for message in aten_client_messages(sent):
                    self.assertIn(message[0], (0, 2, 3, 0x37))
                    if message[0] == 0x37:
                        self.assertEqual(message, VIDEO_START)
                self.assertLessEqual(view.take_wakes(), stream.count(WAKE_PRESS))


# Two servers on one bridge: the X9 may only be watched, the X10 operated. Their hosts are
# only names here: each one reaches its own FakeBmc.
X9 = dict(TARGET, name="x9-lab", host="192.0.2.9", access="read")
X10 = dict(TARGET, name="x10", host="192.0.2.10", driver="auto", access="control")


def target_ini(name, host, access="control", driver=None):
    """One target section; no driver line means the configured default, auto."""
    return (f"[{name}]\nhost = {host}\nuser = ADMIN\npassword = test\naccess = {access}\n"
            + (f"driver = {driver}\n" if driver is not None else ""))


def request(path, **headers):
    return types.SimpleNamespace(path=path, headers={"Host": "kvm.lab", "Origin": "https://kvm.lab", **headers})


class MultiServerTest(BridgeCase):
    async def serve(self, default="x9-lab"):
        """main()'s (handler, process_request), serving X9 and X10 until the test ends."""
        served = []

        @contextlib.asynccontextmanager
        async def serve(handler, *args, process_request=None, **kwargs):
            served.append((handler, process_request))
            yield

        self.patch("serve", serve)
        self.patch("configuration", lambda observed_secrets=None: ({"x9-lab": X9, "x10": X10}, default))
        self.launch(video.main())
        self.assertTrue(await until(lambda: served), "main() did not start serving")
        return served[0]

    async def bmcs(self):
        return await FakeBmc().start(self, X9["host"]), await FakeBmc().start(self, X10["host"])

    async def test_each_viewer_reaches_the_server_it_names(self):
        handler, _ = await self.serve()
        x9, x10 = await self.bmcs()
        ten = FakeBrowser(path="/bmc-vnc?server=x10&takeover=1")
        nine = FakeBrowser(path="/bmc-vnc?server=x9-lab&takeover=1")
        self.launch(handler(ten))
        self.assertTrue(await until(lambda: x10.ready(0)), "the X10 handshake did not finish")
        self.launch(handler(nine))
        self.assertTrue(await until(lambda: x9.ready(0)), "the X9 handshake did not finish")
        self.assertEqual(self.logins, [X10, X9])
        self.assertEqual(self.aio.dialed, [(X10["host"], 5900), (X9["host"], 5900)])
        x10.sessions[0].writer.write(b"ten")
        x9.sessions[0].writer.write(b"nine")
        self.assertTrue(await until(lambda: ten.screen() == b"ten"))
        self.assertTrue(await until(lambda: nine.screen() == b"nine"))
        self.assertEqual(self.aio.expired, [])

    async def test_a_read_only_server_gets_atens_video_start(self):
        # noVNC's ATEN start, frame by frame: SetEncodings, the video start, the first update.
        handler, _ = await self.serve()
        x9, _ = await self.bmcs()
        nine = FakeBrowser(BROWSER_FRAMES + [ENCODINGS, VIDEO_START, UPDATE, KEY],
                           path="/bmc-vnc?server=x9-lab&takeover=1")
        self.launch(handler(nine))
        self.assertTrue(await until(lambda: x9.ready(0) and x9.sessions[0].input() == ENCODINGS + VIDEO_START + UPDATE),
                        "the X9 did not get the video start")

    async def test_a_viewer_is_told_which_step_failed(self):
        # The console page shows the reason; a failure after video started closes as before.
        handler, _ = await self.serve()

        def refused(target):
            raise RuntimeError("BMC web session unavailable")

        self.patch("new_session", refused)
        browser = FakeBrowser(path="/bmc-vnc?server=x9-lab&takeover=1")
        self.assertTrue(await finished(self.launch(handler(browser))))
        self.assertEqual(browser.closed_code, 4011)
        self.patch("new_session", lambda target: token(1))
        self.aio.scale = 0.02  # a 10 s limit runs out after 0.2 s
        for script, code in (("silent", 4012), ("no-result", 4013)):
            with self.subTest(script):
                await FakeBmc(script).start(self, X9["host"])
                self.aio.short = {10}
                browser = FakeBrowser(path="/bmc-vnc?server=x9-lab&takeover=1")
                self.assertTrue(await finished(self.launch(handler(browser))))
                self.assertEqual(browser.closed_code, code)
        bmc = await FakeBmc().start(self, X9["host"])
        self.aio.short = set()
        browser = FakeBrowser(path="/bmc-vnc?server=x9-lab&takeover=1")
        task = self.launch(handler(browser))
        self.assertTrue(await until(lambda: bmc.ready(0)), "the handshake did not finish")
        bmc.sessions[0].writer.close()
        self.assertTrue(await finished(task))
        self.assertIsNone(browser.closed_code)

    async def test_a_read_only_server_gets_no_keys_or_mouse_and_control_does(self):
        handler, _ = await self.serve()
        x9, x10 = await self.bmcs()
        frames = BROWSER_FRAMES[:3] + [CLIENT_INIT + PIXEL_FORMAT, ENCODINGS + UPDATE, KEY, POINTER,
                                       CUT, KEY + UPDATE]
        nine = FakeBrowser(frames, path="/bmc-vnc?server=x9-lab")
        ten = FakeBrowser(frames, path="/bmc-vnc?server=x10")
        self.launch(handler(nine))
        self.launch(handler(ten))
        everything = PIXEL_FORMAT + ENCODINGS + UPDATE + KEY + POINTER + CUT + KEY + UPDATE
        self.assertTrue(await until(lambda: x10.ready(0) and x10.sessions[0].input() == everything),
                        "control input did not reach the X10")
        self.assertTrue(await until(lambda: x9.ready(0) and x9.sessions[0].input() == VIEWING + UPDATE),
                        "the X9 did not get just what viewing needs")
        # The screen still reaches the read-only viewer.
        x9.sessions[0].writer.write(b"watch")
        self.assertTrue(await until(lambda: nine.screen() == b"watch"))

    async def test_a_second_viewer_of_one_server_leaves_the_other_server_alone(self):
        self.patch("session_status", lambda cookie: 200)
        handler, _ = await self.serve()
        x9, x10 = await self.bmcs()
        nine = FakeBrowser(path="/bmc-vnc?server=x9-lab")
        first = FakeBrowser(path="/bmc-vnc?server=x10")
        nine_task = self.launch(handler(nine))
        one = self.launch(handler(first))
        self.assertTrue(await until(lambda: x9.ready(0) and x10.ready(0)), "a handshake did not finish")
        # A retry is turned away from the X10 only.
        retry = FakeBrowser(path="/bmc-vnc?server=x10")
        self.assertTrue(await finished(self.launch(handler(retry))))
        self.assertEqual(retry.closed_code, 4010)
        # A reload takes the X10 over, and the X9's viewer never notices.
        takeover = FakeBrowser(path="/bmc-vnc?server=x10&takeover=1", headers={"Cookie": "kvm_session=op"})
        self.launch(handler(takeover))
        self.assertTrue(await until(lambda: x10.ready(1)), "reload did not take the X10 over")
        self.assertTrue(await finished(one))
        self.assertEqual(first.closed_code, 4009)
        self.assertEqual((len(x9.sessions), nine.closed_code), (1, None))
        self.assertFalse(nine_task.done())
        self.assertFalse(x9.sessions[0].ended.is_set())
        x9.sessions[0].writer.write(b"still nine")
        self.assertTrue(await until(lambda: nine.screen() == b"still nine"))
        # The X9's viewer leaving frees only the X9.
        nine.outbox.put_nowait(None)
        self.assertTrue(await finished(nine_task))
        later = FakeBrowser(path="/bmc-vnc?server=x9-lab")
        self.launch(handler(later))
        self.assertTrue(await until(lambda: x9.ready(1)), "the X9 stayed taken")
        self.assertIsNone(takeover.closed_code)
        self.assertEqual(self.logins, [X9, X10, X10, X9])

    async def test_without_a_name_the_default_server(self):
        self.patch("session_status", lambda cookie: 200)
        handler, process_request = await self.serve(default="x10")
        x9, x10 = await self.bmcs()
        self.assertIsNone(await process_request(FakeConnection(),
                                                request("/bmc-vnc?takeover=1", Cookie="kvm_session=op")))
        browser = FakeBrowser(path="/bmc-vnc?takeover=1")
        self.launch(handler(browser))
        self.assertTrue(await until(lambda: x10.ready(0)), "the default server was not reached")
        self.assertEqual((self.logins, x9.sessions), ([X10], []))

    async def test_without_a_name_or_a_default_the_names_are_listed(self):
        _, process_request = await self.serve(default=None)
        for path in ("/bmc-vnc", "/bmc-vnc?takeover=1", "/bmc-video-ready"):
            with self.subTest(path=path):
                self.assertEqual(await process_request(FakeConnection(), request(path)),
                                 (400, "Select one BMC server: x10, x9-lab"))

    async def test_an_unknown_name_is_refused_without_repeating_it(self):
        _, process_request = await self.serve()
        for query in ("server=nope", "server=..%2Fx10", "server=x10%0Aforged", "server=", "server=X10",
                      "server=x10&server=x9-lab", "server=" + "a" * 65):
            for path in ("/bmc-vnc", "/bmc-video-ready"):
                with self.subTest(path=path, query=query):
                    self.assertEqual(await process_request(FakeConnection(), request(f"{path}?{query}")),
                                     (404, "Unknown BMC server"))
        self.assertEqual(self.logins, [])

    async def test_readiness_is_kept_per_server(self):
        results = {"x9-lab": True, "x10": False}
        checked = []

        async def check_ready(target):
            checked.append(target["name"])
            return results[target["name"]]

        self.patch("check_ready", check_ready)
        _, process_request = await self.serve()

        async def ready(query=""):
            return await process_request(FakeConnection(), request("/bmc-video-ready" + query))

        self.assertEqual(await ready("?server=x9-lab"), (200, "BMC iKVM available"))
        self.assertEqual(await ready("?server=x10"), (503, "BMC iKVM unavailable"))
        self.assertEqual(await ready(), (200, "BMC iKVM available"))  # the default, x9-lab
        self.assertEqual(checked, ["x9-lab", "x10"])  # each server checked once, its answer kept

    async def test_the_server_list(self):
        # wake: whether the page may offer Wake; on a view-only server only with the hub's setting.
        setting = [False]
        self.patch("view_only_wake_allowed", lambda: setting[0])
        _, process_request = await self.serve()
        status, text = await process_request(FakeConnection(), request("/bmc-video-servers"))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(text), {
            "servers": [{"name": "x10", "access": "control", "view_only": False, "wake": True},
                        {"name": "x9-lab", "access": "read", "view_only": True, "wake": False}],
            "default": "x9-lab"})
        # Asked for each listing: an admin's change shows at the next one, with no restart.
        setting[0] = True
        status, text = await process_request(FakeConnection(), request("/bmc-video-servers"))
        self.assertEqual([server["wake"] for server in json.loads(text)["servers"]], [True, True])


class ReloadTest(BridgeCase):
    """main() with its real configuration loader against a temporary /etc/kvm."""

    def write_ini(self, text):
        self.config.write_text(text)
        self.config.chmod(0o640)
        self.config_ns += 1000000
        os.utime(self.config, ns=(self.config_ns, self.config_ns))

    def write_secret(self, name, text):
        path = self.config.parent / "secrets" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        self.secret_ns += 1000000
        os.utime(path, ns=(self.secret_ns, self.secret_ns))

    async def serve_ini(self, text, selected="", secrets=None):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        (root / "secrets").mkdir()
        self.config = root / "bmc-targets.ini"
        self.config_ns = self.secret_ns = time.time_ns()
        for name, secret in (secrets or {}).items():
            self.write_secret(name, secret)
        if text is not None:
            self.write_ini(text)
        self.patch("CONFIG_DIR", root)
        self.patch("SECRETS_DIR", root / "secrets")
        environ = patch.dict(os.environ, {"KVM_BMC_VIDEO_TARGET": selected})
        environ.start()
        self.addCleanup(environ.stop)
        served = []

        @contextlib.asynccontextmanager
        async def serve(handler, *args, process_request=None, **kwargs):
            served.append((handler, process_request))
            yield

        self.patch("serve", serve)
        self.launch(video.main())
        self.assertTrue(await until(lambda: served), "main() did not start serving")
        return served[0]

    async def servers(self, process_request):
        status, text = await process_request(FakeConnection(), request("/bmc-video-servers"))
        self.assertEqual(status, 200)
        return json.loads(text)

    async def test_zero_eligible_targets_idle_with_an_empty_list_and_http_refusals(self):
        incompatible = await FakeBmc().start(self, "192.0.2.4")
        _, process_request = await self.serve_ini(target_ini("dell", "192.0.2.4", driver="dell"))
        self.assertEqual(await self.servers(process_request), {"servers": [], "default": None})
        for path in ("/bmc-video-ready", "/bmc-vnc", "/bmc-vnc?server=dell"):
            with self.subTest(path=path):
                self.assertEqual(await process_request(FakeConnection(), request(path)),
                                 (404, "No BMC server supports the ATEN web console"))
        self.assertEqual(self.logins, [], "an incompatible driver must not start an ATEN login")
        self.assertEqual(incompatible.sessions, [], "an incompatible driver must not receive ATEN traffic")

    async def test_a_target_added_after_startup_is_served_without_a_restart(self):
        handler, process_request = await self.serve_ini(None)  # the INI is absent at first
        self.assertEqual(await self.servers(process_request), {"servers": [], "default": None})
        x10 = await FakeBmc().start(self, X10["host"])
        self.write_ini(target_ini("x10", X10["host"]))  # no driver line: auto is eligible
        listing = await self.servers(process_request)
        self.assertEqual([server["name"] for server in listing["servers"]], ["x10"])
        self.assertEqual(listing["default"], "x10")
        browser = FakeBrowser(path="/bmc-vnc?server=x10")
        self.launch(handler(browser))
        self.assertTrue(await until(lambda: x10.ready(0)), "the added target was not reached")
        self.assertEqual(self.logins[0]["host"], X10["host"])

    async def test_a_same_size_atomic_ini_replacement_is_used_without_a_restart(self):
        handler, process_request = await self.serve_ini(target_ini("x10", "192.0.2.10"))
        old = await FakeBmc().start(self, "192.0.2.10")
        new = await FakeBmc().start(self, "192.0.2.11")
        await self.servers(process_request)
        before = self.config.stat()
        replacement = self.config.with_name(".bmc-targets.next")
        replacement.write_text(target_ini("x10", "192.0.2.11"))  # the same length
        os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
        os.replace(replacement, self.config)  # same size and timestamp: only the inode changes
        await self.servers(process_request)
        browser = FakeBrowser(path="/bmc-vnc?server=x10")
        self.launch(handler(browser))
        self.assertTrue(await until(lambda: new.ready(0)), "the replacement target was not reached")
        self.assertEqual(old.sessions, [])
        self.assertEqual(self.logins[0]["host"], "192.0.2.11")

    async def test_a_password_file_rotation_is_used_without_a_restart(self):
        ini = target_ini("x10", X10["host"]) + "password_file = secrets/x10\n"
        handler, process_request = await self.serve_ini(ini, secrets={"x10": "old-password\n"})
        x10 = await FakeBmc().start(self, X10["host"])
        self.assertEqual([server["name"] for server in (await self.servers(process_request))["servers"]],
                         ["x10"])
        self.write_secret("x10", "new-password\n")
        await self.servers(process_request)  # the ini itself is unchanged; the secret's stamp is not
        browser = FakeBrowser(path="/bmc-vnc?server=x10")
        self.launch(handler(browser))
        self.assertTrue(await until(lambda: x10.ready(0)), "the rotated password was not used")
        self.assertEqual(self.logins[0]["password"], "new-password")

    async def test_a_same_size_atomic_password_replacement_is_used_without_a_restart(self):
        ini = target_ini("x10", X10["host"]) + "password_file = secrets/x10\n"
        handler, process_request = await self.serve_ini(ini, secrets={"x10": "old-password\n"})
        x10 = await FakeBmc().start(self, X10["host"])
        await self.servers(process_request)
        secret = self.config.parent / "secrets" / "x10"
        before = secret.stat()
        replacement = secret.with_name(".x10.next")
        replacement.write_text("new-password\n")  # the same length as old-password
        os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
        os.replace(replacement, secret)  # same size and timestamp: only the inode changes
        await self.servers(process_request)
        browser = FakeBrowser(path="/bmc-vnc?server=x10")
        self.launch(handler(browser))
        self.assertTrue(await until(lambda: x10.ready(0)), "the replacement password was not used")
        self.assertEqual(self.logins[0]["password"], "new-password")

    @unittest.skipIf(os.name != "posix", "POSIX symlinks")
    async def test_a_repointed_password_symlink_is_used_without_a_restart(self):
        ini = target_ini("x10", X10["host"]) + "password_file = secrets/x10\n"
        handler, process_request = await self.serve_ini(
            ini, secrets={"x10": "old-password\n", "x10-new": "new-password\n"})
        x10 = await FakeBmc().start(self, X10["host"])
        await self.servers(process_request)  # the direct file's stamp is the last good one
        link = self.config.parent / "secrets" / "x10"
        link.unlink()
        os.symlink(link.parent / "x10-new", link)
        await self.servers(process_request)  # the configured path now resolves to the new file
        browser = FakeBrowser(path="/bmc-vnc?server=x10")
        self.launch(handler(browser))
        self.assertTrue(await until(lambda: x10.ready(0)), "the repointed password was not used")
        self.assertEqual(self.logins[0]["password"], "new-password")

    async def test_an_edited_target_keeps_inflight_video_and_its_one_session_slot(self):
        handler, process_request = await self.serve_ini(target_ini("x10", X10["host"]))
        old = await FakeBmc().start(self, X10["host"])
        new = await FakeBmc().start(self, "192.0.2.11")
        browser = FakeBrowser(path="/bmc-vnc?server=x10")
        active = self.launch(handler(browser))
        self.assertTrue(await until(lambda: old.ready(0)), "the first handshake did not finish")

        self.write_ini("")  # removed entirely: new requests are refused, the viewer continues
        self.assertEqual(await self.servers(process_request), {"servers": [], "default": None})
        await self.relay(browser, old.sessions[0], b"after removal")

        self.write_ini(target_ini("x10", "192.0.2.11"))
        self.assertEqual([server["name"] for server in (await self.servers(process_request))["servers"]],
                         ["x10"])
        retry = FakeBrowser(path="/bmc-vnc?server=x10")
        self.assertTrue(await finished(self.launch(handler(retry))))
        self.assertEqual(retry.closed_code, 4010)
        self.assertEqual(new.sessions, [], "the rebuilt console missed the in-flight viewer")
        await self.relay(browser, old.sessions[0], b"still old target")

        # Only a deliberate, confirmed takeover moves the server's slot to the edited target.
        self.patch("session_status", lambda cookie: 200)
        takeover = FakeBrowser(path="/bmc-vnc?server=x10&takeover=1",
                               headers={"Cookie": "kvm_session=op"})
        self.launch(handler(takeover))
        self.assertTrue(await until(lambda: new.ready(0)), "the edited target was not reached")
        self.assertTrue(await finished(active))
        self.assertEqual(browser.closed_code, 4009)
        self.assertEqual([target["host"] for target in self.logins], [X10["host"], "192.0.2.11"])

    async def test_unrelated_reload_preserves_viewer_but_access_narrowing_closes_it(self):
        initial = target_ini("x10", X10["host"]) + target_ini("x9", X9["host"], "read")
        handler, process_request = await self.serve_ini(initial)
        x10 = await FakeBmc().start(self, X10["host"])
        browser = FakeBrowser(path="/bmc-vnc?server=x10")
        active = self.launch(handler(browser))
        self.assertTrue(await until(lambda: x10.ready(0)))

        # Another server's edit must leave this viewer and its input alone.
        self.write_ini(target_ini("x10", X10["host"]) + target_ini("x9", "192.0.2.19", "read"))
        await self.servers(process_request)
        await self.relay(browser, x10.sessions[0], b"unrelated")
        self.assertFalse(active.done())
        self.assertEqual(len(x10.sessions), 1)

        # The same target loses control access while its old bridge still has
        # a write-capable input relay. It must end before more keys are accepted.
        self.write_ini(target_ini("x10", X10["host"], "read") +
                       target_ini("x9", "192.0.2.19", "read"))
        await self.servers(process_request)
        self.assertTrue(await finished(active), "the downgraded viewer kept input")
        self.assertEqual(browser.closed_code, 4003)
        self.assertTrue(await until(x10.sessions[0].ended.is_set))
        self.assertEqual(x10.sessions[0].input(), b"<unrelated")

        read_only = FakeBrowser(BROWSER_FRAMES[:3] + [CLIENT_INIT + PIXEL_FORMAT,
                                                     ENCODINGS + UPDATE, KEY],
                                path="/bmc-vnc?server=x10")
        self.launch(handler(read_only))
        self.assertTrue(await until(lambda: x10.ready(1)))
        self.assertTrue(await until(lambda: x10.sessions[1].input() == VIEWING),
                        repr(x10.sessions[1].input()))

    async def test_password_rotation_keeps_active_video_but_updates_the_next_login(self):
        ini = target_ini("x10", X10["host"]) + "password_file = secrets/x10\n"
        handler, process_request = await self.serve_ini(ini, secrets={"x10": "old-password\n"})
        x10 = await FakeBmc().start(self, X10["host"])
        browser = FakeBrowser(path="/bmc-vnc?server=x10")
        active = self.launch(handler(browser))
        self.assertTrue(await until(lambda: x10.ready(0)))
        self.assertEqual(self.logins[0]["password"], "old-password")

        self.write_secret("x10", "new-password\n")
        await self.servers(process_request)
        await self.relay(browser, x10.sessions[0], b"still active")
        self.assertFalse(active.done())
        browser.outbox.put_nowait(None)
        self.assertTrue(await finished(active))
        next_browser = FakeBrowser(path="/bmc-vnc?server=x10")
        self.launch(handler(next_browser))
        self.assertTrue(await until(lambda: x10.ready(1)))
        self.assertEqual(self.logins[1]["password"], "new-password")

    async def test_a_bad_edit_keeps_the_last_good_config_and_logs_no_secret_line(self):
        _, process_request = await self.serve_ini(target_ini("x10", X10["host"]))
        with contextlib.redirect_stdout(io.StringIO()) as log:
            self.write_ini("password = accidentally-first\n")  # no section header: malformed ini
            listing = await self.servers(process_request)
        self.assertEqual([server["name"] for server in listing["servers"]], ["x10"])
        self.assertIn("ConfigError", log.getvalue())
        self.assertNotIn("accidentally-first", log.getvalue())
        self.write_ini("")
        self.assertEqual(await self.servers(process_request), {"servers": [], "default": None})

    async def test_a_permission_error_names_the_unreadable_file(self):
        _, process_request = await self.serve_ini(target_ini("x10", X10["host"]))

        def denied(observed_secrets=None):
            try:
                raise PermissionError(13, "Permission denied", str(self.config))
            except PermissionError as cause:
                raise video.targets.ConfigError("cannot parse the ini") from cause

        self.patch("configuration", denied)
        with contextlib.redirect_stdout(io.StringIO()) as log:
            self.write_ini("")
            listing = await self.servers(process_request)
        self.assertEqual([server["name"] for server in listing["servers"]], ["x10"])
        self.assertIn("ConfigError", log.getvalue())
        self.assertIn("permission denied reading " + str(self.config), log.getvalue())

    relay = ViewersTest.relay


class ViewOnlyWakeTest(BridgeCase):
    """A view-only viewer's Wake through main()'s handler, with the hub's setting stubbed."""

    serve = MultiServerTest.serve
    bmcs = MultiServerTest.bmcs
    # A FramebufferUpdateRequest no other frame sends: once the BMC has it, every frame before
    # it has been dealt with.
    DONE = b"\x03\x00" + struct.pack(">HHHH", 1, 2, 3, 4)

    def setting(self, *answers):
        """The hub's answers, in turn (the last repeats); asked records each time it was asked."""
        self.asked = 0

        def allowed():
            self.asked += 1
            return answers[min(self.asked, len(answers)) - 1]

        self.patch("view_only_wake_allowed", allowed)

    async def viewer(self, frames, server="x9-lab"):
        """What the server's BMC got from a viewer sending frames, and what the bridge logged."""
        handler, _ = await self.serve()
        x9, x10 = await self.bmcs()
        bmc = x9 if server == "x9-lab" else x10
        browser = FakeBrowser(BROWSER_FRAMES + frames + [self.DONE], path=f"/bmc-vnc?server={server}")
        with contextlib.redirect_stdout(io.StringIO()) as log:
            self.launch(handler(browser))
            self.assertTrue(await until(lambda: bmc.ready(0) and bmc.sessions[0].input().endswith(self.DONE)),
                            "the viewer's frames did not all arrive")
        return bmc.sessions[0].input()[:-len(self.DONE)], log.getvalue()

    async def test_with_the_setting_off_a_wake_is_dropped(self):
        self.setting(False)
        sent, log = await self.viewer([WAKE_PRESS, WAKE_RELEASE])
        self.assertEqual(sent, b"")
        self.assertEqual(self.asked, 1)
        self.assertNotIn("wake", log)

    async def test_with_the_setting_on_one_shift_tap_reaches_the_bmc(self):
        self.setting(True)
        sent, log = await self.viewer([WAKE_PRESS, WAKE_RELEASE])
        self.assertEqual(sent, WAKE)
        self.assertEqual(log.strip(), "View-only wake sent: x9-lab")

    async def test_with_the_setting_on_nothing_else_passes(self):
        self.setting(True)
        # Other keys, Shift-like keys, the mouse, the clipboard, a lone release, then Shift and A
        # in one frame and A's release: only the bridge's own Shift tap gets through.
        sent, _ = await self.viewer([KEY, POINTER, CUT, WAKE_RELEASE] + NOT_WAKE +
                                    [WAKE_PRESS + KEY + POINTER, b"\x04\x00\x00" + KEY[3:]])
        self.assertEqual(sent, WAKE)
        self.assertEqual(self.asked, 1)

    async def test_a_press_without_its_release_never_leaves_shift_held(self):
        self.setting(True)
        sent, _ = await self.viewer([WAKE_PRESS[:7], WAKE_PRESS[7:]])
        self.assertEqual(sent, WAKE)

    async def test_one_wake_every_few_seconds(self):
        self.setting(True)
        sent, _ = await self.viewer([WAKE_PRESS, WAKE_RELEASE] * 3)
        self.assertEqual(sent, WAKE)
        self.assertEqual(self.asked, 1, "a press inside the interval does not even ask the hub")

    async def test_a_change_of_setting_needs_no_restart(self):
        self.setting(False, True)
        self.patch("WAKE_INTERVAL_S", 0)
        sent, _ = await self.viewer([WAKE_PRESS, WAKE_RELEASE, WAKE_PRESS, WAKE_RELEASE])
        self.assertEqual(sent, WAKE)
        self.assertEqual(self.asked, 2)

    async def test_rfb_key_events_and_trailing_bytes_are_not_a_wake(self):
        self.setting(True)
        # RFB's 8-byte Shift press (padded to ATEN's 18), and a wake press inside clipboard text.
        sent, log = await self.viewer([RFB_SHIFT + bytes(10), RFB_SHIFT + bytes(10) + RFB_SHIFT + bytes(10),
                                       b"\x06\x00\x00\x00" + struct.pack(">I", 18) + WAKE_PRESS])
        self.assertEqual((sent, self.asked, log), (b"", 0, ""))

    async def test_a_wake_flood_gets_one_tap(self):
        self.setting(True)
        sent, _ = await self.viewer([WAKE_PRESS * 50] + [WAKE_PRESS] * 50)
        self.assertEqual((sent, self.asked), (WAKE, 1))

    async def test_a_reconnecting_viewer_gets_no_extra_tap(self):
        # The interval is the server's: a viewer that takes over (or reconnects) does not reset it.
        # A takeover needs a confirmed operator, so the newcomer brings one.
        self.setting(True)
        self.patch("session_status", lambda cookie: 200)
        handler, _ = await self.serve()
        x9, _ = await self.bmcs()
        with contextlib.redirect_stdout(io.StringIO()):
            for index in range(2):
                browser = FakeBrowser(BROWSER_FRAMES + [WAKE_PRESS, self.DONE],
                                      path="/bmc-vnc?server=x9-lab&takeover=1",
                                      headers={"Cookie": "kvm_session=op"})
                self.launch(handler(browser))
                self.assertTrue(await until(lambda: x9.ready(index) and
                                            x9.sessions[index].input().endswith(self.DONE)))
        self.assertEqual([session.input() for session in x9.sessions], [WAKE + self.DONE, self.DONE])
        self.assertEqual(self.asked, 1)

    async def test_control_servers_are_unchanged(self):
        self.setting(False)
        frames = [WAKE_PRESS, WAKE_RELEASE, KEY, POINTER, CUT]
        sent, log = await self.viewer(frames, server="x10")
        self.assertEqual(sent, b"".join(frames))
        self.assertEqual((self.asked, log), (0, ""))


class HubSettingTest(unittest.TestCase):
    """view_only_wake_allowed against a stand-in for kvm-hub's /hub/bmc-video-settings."""

    def hub(self, status, body):
        paths = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                paths.append(self.path)
                data = body.encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        patcher = patch.object(video, "KVM_HUB_URL", f"http://127.0.0.1:{httpd.server_address[1]}")
        patcher.start()
        self.addCleanup(patcher.stop)
        return paths

    def test_only_a_literal_true_turns_it_on(self):
        for status, body, allowed in ((200, '{"view_only_wake": true}', True),
                                      (200, '{"view_only_wake": false}', False),
                                      (200, '{"view_only_wake": "true"}', False),
                                      (200, '{"view_only_wake": 1}', False),
                                      (200, '[true]', False),
                                      (200, 'not json', False),
                                      (500, '{"view_only_wake": true}', False)):
            with self.subTest(status=status, body=body):
                paths = self.hub(status, body)
                self.assertIs(video.view_only_wake_allowed(), allowed)
                self.assertEqual(paths, ["/hub/bmc-video-settings"])

    def test_off_when_the_hub_does_not_answer(self):
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        with patch.object(video, "KVM_HUB_URL", f"http://127.0.0.1:{port}"):
            self.assertIs(video.view_only_wake_allowed(), False)


class ReadinessTest(unittest.IsolatedAsyncioTestCase):
    """/bmc-video-ready's answer around a stand-in for check_ready that finishes on release."""

    async def asyncSetUp(self):
        self.checks = 0
        self.release = asyncio.Event()
        self.result = True
        patcher = patch.object(video, "check_ready", self.check_ready)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def check_ready(self, target):
        self.checks += 1
        await self.release.wait()
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    async def test_a_slow_check_answers_still_checking_and_carries_on(self):
        readiness = video.Readiness(TARGET)
        loop = asyncio.get_running_loop()
        with patch.object(video, "READY_BUDGET", 0.2):
            started = loop.time()
            self.assertIsNone(await readiness.answer())
            self.assertGreater(loop.time() - started, 0.15)
        # The next request, on the real budget, waits for that same check.
        later = asyncio.create_task(readiness.answer())
        await asyncio.sleep(0.05)
        self.release.set()
        self.assertIs(await later, True)
        self.assertEqual(self.checks, 1)

    async def test_requests_at_once_share_one_check(self):
        readiness = video.Readiness(TARGET)
        answers = asyncio.gather(*(readiness.answer() for _ in range(3)))
        await asyncio.sleep(0.05)
        self.release.set()
        self.assertEqual(await answers, [True, True, True])
        self.assertEqual(self.checks, 1)

    async def test_a_request_that_stops_waiting_leaves_the_check_running(self):
        readiness = video.Readiness(TARGET)
        request = asyncio.create_task(readiness.answer())
        await asyncio.sleep(0.05)
        request.cancel()
        await asyncio.wait([request])
        self.assertFalse(readiness.running.done())
        self.release.set()
        self.assertIs(await readiness.answer(), True)
        self.assertEqual(self.checks, 1)

    async def test_an_error_check_ready_lets_through_is_a_failure(self):
        # check_ready catches OSError, ValueError, RuntimeError and timeouts only.
        self.result = http.client.BadStatusLine("garbage from the BMC")
        self.release.set()
        readiness = video.Readiness(TARGET)
        with contextlib.redirect_stdout(io.StringIO()) as log:
            self.assertIs(await readiness.answer(), False)
        self.assertIn("BadStatusLine", log.getvalue())
        self.assertNotIn("garbage", log.getvalue())
        self.assertIsNone(readiness.running)

    async def test_an_answer_is_kept_30_s_after_success_and_10_s_after_failure(self):
        self.release.set()
        for result, kept in ((True, 30), (False, 10)):
            with self.subTest(result=result):
                self.result, self.checks, now = result, 0, [1000.0]
                readiness = video.Readiness(TARGET, clock=lambda: now[0])
                self.assertIs(await readiness.answer(), result)
                now[0] += kept - 0.5
                self.assertIs(await readiness.answer(), result)
                self.assertEqual(self.checks, 1)
                now[0] += 1
                self.assertIs(await readiness.answer(), result)
                self.assertEqual(self.checks, 2)

    async def test_kept_from_when_the_check_finished(self):
        now = [0.0]
        readiness = video.Readiness(TARGET, clock=lambda: now[0])
        request = asyncio.create_task(readiness.answer())
        await asyncio.sleep(0.05)
        now[0] = 20.0  # the check took 20 s
        self.release.set()
        self.assertIs(await request, True)
        now[0] = 45.0
        self.assertIs(await readiness.answer(), True)
        self.assertEqual(self.checks, 1)

    async def test_an_expired_success_is_not_given(self):
        now = [0.0]
        readiness = video.Readiness(TARGET, clock=lambda: now[0])
        self.release.set()
        self.assertIs(await readiness.answer(), True)
        now[0] = 31.0
        self.release.clear()
        with patch.object(video, "READY_BUDGET", 0.1):
            self.assertIsNone(await readiness.answer())
        self.assertEqual(self.checks, 2)

    async def test_an_expired_failure_gives_way_to_a_quick_recheck(self):
        # web/app.js keeps its first answer for the life of the page.
        now = [0.0]
        readiness = video.Readiness(TARGET, clock=lambda: now[0])
        self.result = False
        self.release.set()
        self.assertIs(await readiness.answer(), False)
        now[0] = 11.0
        self.result = True
        self.release.clear()
        asyncio.get_running_loop().call_later(0.05, self.release.set)  # a re-check of 0.05 s
        self.assertIs(await readiness.answer(), True)
        self.assertEqual(self.checks, 2)

    async def test_an_expired_failure_is_given_after_a_short_wait(self):
        now = [0.0]
        readiness = video.Readiness(TARGET, clock=lambda: now[0])
        self.result = False
        self.release.set()
        self.assertIs(await readiness.answer(), False)
        now[0] = 11.0
        self.release.clear()
        # On the full budget the answer would take 60 s, and be None: the check is still running.
        with patch.object(video, "STALE_FAILURE_WAIT", 0.1), patch.object(video, "READY_BUDGET", 60):
            self.assertIs(await asyncio.wait_for(readiness.answer(), GUARD), False)
            # The re-check carries on, and the next request gets its answer.
            self.result = True
            self.release.set()
            self.assertIs(await readiness.answer(), True)
        self.assertEqual(self.checks, 2)

    async def serve_main(self):
        """main()'s process_request, from a stand-in for websockets' serve."""
        served = asyncio.get_running_loop().create_future()

        @contextlib.asynccontextmanager
        async def serve(handler, host, port, process_request=None, **options):
            served.set_result(process_request)
            yield None

        with patch.object(video, "configuration", return_value=SERVED), \
                patch.object(video, "serve", serve):
            main = asyncio.create_task(video.main())
            self.addCleanup(main.cancel)
            process_request = await asyncio.wait_for(served, 5)
        return lambda: process_request(FakeConnection(), types.SimpleNamespace(
            path="/bmc-video-ready", headers={}))

    async def test_endpoint_answers(self):
        self.release.set()
        for result, answer in ((True, (200, "BMC iKVM available")),
                               (False, (503, "BMC iKVM unavailable"))):
            with self.subTest(result=result):
                self.result = result
                ask = await self.serve_main()
                self.assertEqual(await ask(), answer)
        self.release.clear()
        ask = await self.serve_main()
        with patch.object(video, "READY_BUDGET", 0.1):
            self.assertEqual(await ask(), (503, video.STILL_CHECKING))


class OriginTest(unittest.IsolatedAsyncioTestCase):
    """/bmc-vnc's Origin check, through main()'s process_request."""

    async def process_request(self, environ):
        served = asyncio.get_running_loop().create_future()

        @contextlib.asynccontextmanager
        async def serve(handler, host, port, process_request=None, **options):
            served.set_result(process_request)
            yield None

        with patch.dict(os.environ, environ), patch.object(video, "configuration", return_value=SERVED), \
                patch.object(video, "serve", serve):
            main = asyncio.create_task(video.main())
            self.addCleanup(main.cancel)
            return await asyncio.wait_for(served, 5)

    async def opens(self, process_request, host, origin):
        answer = await process_request(FakeConnection(), types.SimpleNamespace(
            path="/bmc-vnc", headers={"Host": host, "Origin": origin, "Cookie": "kvm_session=op"}))
        return answer is None

    async def test_a_tunnel_name_listed_in_extra_hosts_may_open_the_console(self):
        environ = {"EXTRA_HOSTS": "hub.example.com 192.0.2.7", "KVM_BMC_VIDEO_ORIGINS": "https://other.example:8443"}
        with patch.object(video, "session_status", lambda cookie: 200):
            process_request = await self.process_request(environ)
            # Cloudflare's tunnel rewrites Host to the hub's own site name.
            self.assertTrue(await self.opens(process_request, "kvm.lab", "https://hub.example.com"))
            self.assertTrue(await self.opens(process_request, "kvm.lab", "https://HUB.example.com"))
            self.assertTrue(await self.opens(process_request, "kvm.lab", "https://other.example:8443"))
            self.assertTrue(await self.opens(process_request, "kvm.lab", "https://kvm.lab"))
            for origin in ("https://evil.example", "https://hub.example.com.evil.example", "", "null"):
                with self.subTest(origin=origin):
                    self.assertFalse(await self.opens(process_request, "kvm.lab", origin))

    async def test_a_viewer_may_not_open_the_console(self):
        # kvm-web's answer for the session cookie decides admission: an operator or admin
        # (200) opens the console, a viewer (403) and a session that has ended (401) are
        # refused, and so is a request without a cookie at all. Only a failure to ask
        # (kvm-web restarting or erroring) passes, as Caddy checked the session moments
        # ago; the recheck closes such a viewer later if its role is wrong.
        roles = {"kvm_session=view": 403, "kvm_session=op": 200, "kvm_session=away": None,
                 "kvm_session=gone": 401, "kvm_session=err": 500}
        answers = {"kvm_session=view": (403, "Operator role required"),
                   "kvm_session=op": None,
                   "kvm_session=away": None,
                   "kvm_session=gone": (401, "Session ended"),
                   "kvm_session=err": None,
                   "": (401, "Session required")}
        with patch.object(video, "session_status", roles.get):
            process_request = await self.process_request({"EXTRA_HOSTS": ""})
            for cookie, expected in answers.items():
                with self.subTest(cookie=cookie):
                    answer = await process_request(FakeConnection(), types.SimpleNamespace(
                        path="/bmc-vnc", headers={"Host": "kvm.lab", "Origin": "https://kvm.lab",
                                                  "Cookie": cookie}))
                    self.assertEqual(answer, expected)
            answer = await process_request(FakeConnection(), types.SimpleNamespace(
                path="/bmc-vnc", headers={"Host": "kvm.lab", "Origin": "https://kvm.lab"}))
            self.assertEqual(answer, (401, "Session required"))

    async def test_without_extra_hosts_only_the_host_itself(self):
        with patch.object(video, "session_status", lambda cookie: 200):
            process_request = await self.process_request({"EXTRA_HOSTS": "", "KVM_BMC_VIDEO_ORIGINS": ""})
            self.assertFalse(await self.opens(process_request, "kvm.lab", "https://hub.example.com"))
            self.assertTrue(await self.opens(process_request, "kvm.lab", "https://kvm.lab"))


def ask_ready(port):
    """GET /bmc-video-ready once the server listens: (status, body, seconds the answer took)."""
    deadline = time.monotonic() + 5
    while True:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        started = time.monotonic()
        try:
            connection.request("GET", "/bmc-video-ready")
            response = connection.getresponse()
            return response.status, response.read().decode(), time.monotonic() - started
        except ConnectionRefusedError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.05)
        finally:
            connection.close()


# An ordinary skip even under KVM_TEST_REQUIRE=1: the commit hook's WSL has no websockets 13 (see required.py).
@unittest.skipIf(video.serve is None, "needs websockets 13 or later (websockets.asyncio.server)")
class ServedReadinessTest(unittest.IsolatedAsyncioTestCase):
    """main() under the real websockets server on loopback."""

    async def test_an_answer_arrives_before_websockets_drops_the_request(self):
        # websockets gives the opening handshake 10 s (open_timeout), then closes the
        # connection with no response. The real budget, with a check that never finishes.
        never = asyncio.Event()

        async def check_ready(target):
            await never.wait()

        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        serve = video.serve
        with patch.object(video, "configuration", return_value=SERVED), \
                patch.object(video, "check_ready", check_ready), \
                patch.object(video, "serve", lambda handler, host, _, **options:
                             serve(handler, host, port, **options)):
            main = asyncio.create_task(video.main())
            self.addCleanup(main.cancel)
            status, text, seconds = await asyncio.to_thread(ask_ready, port)
        self.assertEqual((status, text), (503, video.STILL_CHECKING))
        self.assertGreater(seconds, video.READY_BUDGET - 1)
        self.assertLess(seconds, 10)


class KeyboardInputTest(BridgeCase):
    def request(self, **changes):
        return {"server": TARGET["name"], "expected_host": TARGET["host"],
                "text": "aA!", "keys": ["enter"], **changes}

    async def test_native_keyboard_uses_bridge_and_releases_every_key(self):
        bmc = await FakeBmc().start(self)
        console = video.Console(TARGET["name"], TARGET)
        result = await video.keyboard_action(self.request(), lambda name: console)
        self.assertEqual(result, {"ok": True, "events_sent": 4})
        self.assertTrue(await until(lambda: bmc.sessions[0].ended.is_set()))
        self.assertEqual(bmc.sessions[0].credentials, credentials(1))
        expected = b"\x37\x07\x07\x80" + b"".join(
            video.vga_input.stroke(codes) for codes in ((4,), (225, 4), (225, 30), (40,)))
        self.assertEqual(bmc.sessions[0].input(), expected)
        self.assertFalse(console.admission.locked())

    async def test_busy_viewer_denied_without_takeover_or_connection(self):
        console = video.Console(TARGET["name"], TARGET)
        original = (object(), object())
        console.active = original
        with self.assertRaisesRegex(video.vga_input.InputError, "already in use"):
            await video.keyboard_action(self.request(), lambda name: console)
        self.assertIs(console.active, original)
        self.assertFalse(self.logins)

    async def test_access_and_identity_checked_before_connection(self):
        read_only = video.Console(TARGET["name"], {**TARGET, "access": "read"})
        with self.assertRaisesRegex(video.vga_input.InputError, "control access"):
            await video.keyboard_action(self.request(), lambda name: read_only)
        console = video.Console(TARGET["name"], {**TARGET, "host": "127.0.0.2"})
        with self.assertRaisesRegex(video.vga_input.InputError, "changed"):
            await video.keyboard_action(self.request(), lambda name: console)
        self.assertFalse(self.logins)

    async def test_endpoint_drift_mid_sequence_stops_remaining_input(self):
        bmc = await FakeBmc().start(self)
        console = video.Console(TARGET["name"], TARGET)
        selected = [console]
        action = self.launch(video.keyboard_action(self.request(text="a" * 40, keys=[]),
                                                   lambda name: selected[0]))
        self.assertTrue(await until(lambda: bmc.ready(0)))
        selected[0] = video.Console(TARGET["name"], {**TARGET, "host": "127.0.0.2"})
        with self.assertRaises(video.vga_input.InputError):
            await action
        self.assertFalse(console.admission.locked())
        self.assertLess(len(bmc.sessions[0].input()), 40 * 36)

    async def test_private_socket_rejects_nonroot_peer(self):
        class Writer:
            def __init__(self):
                self.result = b""
            def get_extra_info(self, name):
                return types.SimpleNamespace(getsockopt=lambda *args: struct.pack("3i", 77, 1000, 1000))
            def write(self, data):
                self.result += data
            async def drain(self):
                pass
            def close(self):
                pass
            async def wait_closed(self):
                pass

        writer = Writer()
        with patch.object(video.socket, "SO_PEERCRED", 17, create=True):
            await video.keyboard_connection(None, writer, lambda name: self.fail("resolved unauthorized peer"))
        response = json.loads(writer.result)
        self.assertEqual(response["kind"], "denied")
        self.assertFalse(response["ok"])

    async def test_interrupted_peer_has_explicit_pending_release(self):
        peer = video.vga_input.KeyboardPeer([(225, 4)], lambda: None, pause=0)
        frames = peer.__aiter__()
        await anext(frames)
        self.assertEqual(await anext(frames), video.vga_input.packet(225, True) +
                         video.vga_input.packet(4, True))
        await frames.aclose()
        self.assertEqual(peer.release_pending(), video.vga_input.packet(4, False) +
                         video.vga_input.packet(225, False))
        self.assertEqual(peer.release_pending(), b"")

    async def test_invalid_text_rejected_before_any_connection(self):
        console = video.Console(TARGET["name"], TARGET)
        for text, keys in (("bad\n", []), ("é", []), ("a" * 257, []), ("", []), ("", ["raw"])):
            with self.subTest(text_length=len(text), keys=keys):
                with self.assertRaises(video.vga_input.InputError):
                    await video.keyboard_action(self.request(text=text, keys=keys), lambda name: console)
        self.assertFalse(self.logins)


# The loopback console client's fake BMC uses the same RFB/ATEN bytes as the
# direct bridge fixtures above, but is small and separate so the served-client
# test can change without disturbing those fixtures.
LOOPBACK_SCREEN = b"framebuffer bytes visible in the browser"
LOOPBACK_INPUT = b"keyboard bytes from the browser"


class LoopbackBmcSession:
    """One accepted iKVM connection and the bytes the product bridge sent it."""

    def __init__(self, writer):
        self.writer = writer
        self.version = None
        self.choice = None
        self.credentials = None
        self.mouse = None
        self.received = bytearray()
        self.ready = asyncio.Event()
        self.ended = asyncio.Event()

    def input(self):
        """Browser input after the handshake, without the bridge's heartbeat frames."""
        return bytes(self.received).replace(HEARTBEAT, b"")


class LoopbackBmc:
    """A minimal ATEN iKVM endpoint on ephemeral loopback TCP."""

    def __init__(self):
        self.sessions = []
        self.server = None
        self.port = None

    async def start(self, case):
        self.server = await asyncio.start_server(self.serve, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        case.addAsyncCleanup(self.close)
        return self

    async def close(self):
        server = self.server
        if server is not None:
            server.close()
        # Python 3.12's asyncio.Server.wait_closed() also waits for accepted
        # connections; close those before waiting for the listener.
        for session in self.sessions:
            session.writer.transport.abort()
        tasks = [session.task for session in self.sessions]
        if tasks:
            await asyncio.wait(tasks, timeout=5)
        if server is not None:
            await server.wait_closed()
            self.server = None

    async def serve(self, reader, writer):
        session = LoopbackBmcSession(writer)
        session.task = asyncio.current_task()
        self.sessions.append(session)
        try:
            writer.write(VERSION)
            session.version = await reader.readexactly(12)
            writer.write(b"\x01\x10")  # one security type: ATEN (16)
            session.choice = await reader.readexactly(1)
            writer.write(CHALLENGE)
            session.credentials = await reader.readexactly(49)
            writer.write(ACCEPTED + SERVER_INIT)
            session.mouse = await reader.readexactly(3)
            writer.write(LOOPBACK_SCREEN)
            await writer.drain()
            session.ready.set()
            while data := await reader.read(65536):
                session.received += data
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            session.ended.set()


class BmcDialRedirect:
    """video.py's asyncio module with only its BMC TCP dial redirected.

    The object replaces the module reference inside video.py rather than
    patching asyncio.open_connection itself, so the real WebSocket client's
    own TCP connections still use the unmodified asyncio implementation.
    """

    def __init__(self, expected_host, loopback_port):
        self.expected_host = expected_host
        self.loopback_port = loopback_port
        self.dialed = []

    def __getattr__(self, name):
        return getattr(asyncio, name)

    async def open_connection(self, host, port):
        self.dialed.append((host, port))
        if (host, port) != (self.expected_host, 5900):
            raise RuntimeError("unexpected iKVM dial")
        return await asyncio.open_connection("127.0.0.1", self.loopback_port)


async def unfinished_tasks_since(baseline, within=5):
    """Tasks created after baseline that are still running, after a short grace period."""
    deadline = time.monotonic() + within
    while True:
        current = asyncio.current_task()
        extra = {task for task in asyncio.all_tasks()
                 if task not in baseline and task is not current and not task.done()}
        if not extra or time.monotonic() >= deadline:
            return extra
        await asyncio.sleep(0.01)


@unittest.skipIf(video.serve is None, "needs websockets 13 or later (websockets.asyncio.server)")
class ServedConsoleClientTest(unittest.IsolatedAsyncioTestCase):
    """A real WebSocket client completes /bmc-vnc through the real server."""

    async def start_main(self):
        """Start video.main() on port 0 and return (task, Server, bound port).

        The wrapper still constructs websockets.asyncio.server.serve; it only
        substitutes port zero and exposes the Server object so the test can
        learn the ephemeral port and inspect connection cleanup.
        """
        started = asyncio.get_running_loop().create_future()
        real_serve = video.serve

        class CapturingServe(real_serve):
            async def __aenter__(self):
                server = await super().__aenter__()
                if not started.done():
                    started.set_result(server)
                return server

        def ephemeral_serve(handler, host, port, **options):
            return CapturingServe(handler, host, 0, **options)

        patcher = patch.object(video, "serve", ephemeral_serve)
        patcher.start()
        self.addCleanup(patcher.stop)
        task = asyncio.create_task(video.main())
        try:
            server = await asyncio.wait_for(started, 5)
        except Exception:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            raise
        port = server.sockets[0].getsockname()[1]
        return task, server, port

    async def stop_main(self, task):
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    async def test_real_client_completes_the_aten_exchange_through_bmc_vnc(self):
        from websockets.asyncio.client import connect

        baseline = set(asyncio.all_tasks())
        bmc = await LoopbackBmc().start(self)
        bmc_host = "loopback-bmc.invalid"
        target = dict(TARGET, host=bmc_host)
        consoles = ({"x9-lab": target}, "x9-lab")
        dial = BmcDialRedirect(bmc_host, bmc.port)
        logins = []
        session_cookies = []

        def new_session(target_arg):
            logins.append(target_arg)
            return "token-user", "token-pass"

        def session_status(cookie):
            session_cookies.append(cookie)
            return 200

        with patch.dict(os.environ, {"KVM_BMC_INPUT_SOCKET": ""}), \
                patch.object(video, "configuration", return_value=consoles), \
                patch.object(video, "session_status", session_status), \
                patch.object(video, "new_session", new_session), \
                patch.object(video, "asyncio", dial):
            main = None
            try:
                main, server, port = await self.start_main()
                origin = f"http://127.0.0.1:{port}"
                uri = f"ws://127.0.0.1:{port}/bmc-vnc?server=x9-lab"
                frames = []

                async def receive_binary(browser):
                    frame = await asyncio.wait_for(browser.recv(), 5)
                    self.assertIs(type(frame), bytes, "browser-visible data must be binary frames")
                    frames.append(frame)
                    return frame

                async with connect(uri, origin=origin, subprotocols=["binary"],
                                   additional_headers={"Cookie": "kvm_session=loopback"},
                                   compression=None) as browser:
                    self.assertEqual(browser.subprotocol, "binary")
                    self.assertEqual(await receive_binary(browser), VERSION)
                    await browser.send(REPLY)
                    self.assertEqual(await receive_binary(browser), b"\x01\x10")
                    await browser.send(b"\x10")
                    self.assertEqual(await receive_binary(browser), CHALLENGE)
                    await browser.send(PLACEHOLDER)
                    accepted = await receive_binary(browser)
                    while len(accepted) < len(ACCEPTED + SERVER_INIT):
                        accepted += await receive_binary(browser)
                    self.assertEqual(accepted, ACCEPTED + SERVER_INIT)
                    await browser.send(CLIENT_INIT)
                    await browser.send(LOOPBACK_INPUT)
                    screen = b""
                    while len(screen) < len(LOOPBACK_SCREEN):
                        screen += await receive_binary(browser)
                    self.assertEqual(screen, LOOPBACK_SCREEN)

                    self.assertTrue(await until(lambda: len(bmc.sessions) == 1 and bmc.sessions[0].ready.is_set(), 5),
                                    "the fake BMC handshake did not finish")
                    session = bmc.sessions[0]
                    expected = (b"token-user".ljust(24, b"\0") +
                                b"token-pass".ljust(24, b"\0") + CLIENT_INIT)
                    self.assertEqual(session.version, REPLY)
                    self.assertEqual(session.choice, b"\x10")
                    self.assertEqual(session.credentials, expected)
                    self.assertNotIn(PLACEHOLDER, session.credentials)
                    self.assertEqual(session.mouse, b"\x36\x00\x01")
                    self.assertTrue(await until(lambda: session.input() == LOOPBACK_INPUT, 5),
                                    "browser input did not reach the fake BMC")

                close_code = getattr(browser, "close_code", None)
                if close_code is None:  # websockets 13 exposes it on the Sans-I/O protocol
                    close_code = browser.protocol.close_code
                self.assertEqual(close_code, 1000)
                await asyncio.wait_for(browser.wait_closed(), 5)
                self.assertTrue(await until(lambda: session.ended.is_set(), 5),
                                "the fake BMC connection was left open")
                self.assertTrue(await until(lambda: not server.connections, 5),
                                "the WebSocket server kept a connection after close")
                self.assertEqual(logins, [target])
                self.assertEqual(dial.dialed, [(bmc_host, 5900)])
                self.assertIn("kvm_session=loopback", session_cookies)
                self.assertTrue(all(cookie == "kvm_session=loopback" for cookie in session_cookies))
                self.assertEqual([type(frame) for frame in frames], [bytes] * len(frames))
            finally:
                if main is not None:
                    await self.stop_main(main)

        await bmc.close()
        extra = await unfinished_tasks_since(baseline)
        self.assertEqual(extra, set(), "tasks leaked: " + repr(extra))


if __name__ == "__main__":
    unittest.main()
