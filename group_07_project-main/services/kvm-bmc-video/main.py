"""Authenticated-at-Caddy, loopback-only bridge for Supermicro ATEN iKVM.

The browser gets no BMC credential. The hub session gate protects /bmc-vnc.
ATEN's short ClientInit deadline requires injecting it with credentials.
One bridge serves every ATEN target in bmc-targets.ini: /bmc-vnc?server=<name> picks one.
"""
import asyncio
import functools
from http import HTTPStatus
import json
import os
from pathlib import Path
import re
import struct
import socket
import sys
import threading
import time
import urllib.parse
import urllib.request
import urllib.error
import http.cookiejar
import http.client
import xml.etree.ElementTree as ET

from websockets.asyncio.server import serve

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kvm-mcp"))
import targets  # noqa: E402
import web  # noqa: E402
import vga_input  # noqa: E402

CONFIG_DIR = Path("/etc/kvm")
SECRETS_DIR = CONFIG_DIR / "secrets"


def file_stamp(path):
    """A cheap identity for a file as it is now; the inode catches a same-size atomic replace."""
    stat = os.stat(path)
    return stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size


def read_secret(path, observed=None):
    """targets' read_file: only inside SECRETS_DIR after symlinks resolve. The browser-facing
    service must not let the ini redirect it to arbitrary files the host's root services use.
    When observed is a list, record the configured path and stamp of what was read so a later
    request can tell that the password file changed even when the ini did not. The configured
    path is the one watched: os.stat follows it, so even repointing a symlink inside the folder
    is a stamp change."""
    configured_path = str(path)
    path = Path(path).resolve()
    secrets = SECRETS_DIR.resolve()
    if path == secrets or not path.is_relative_to(secrets):
        raise targets.ConfigError(f"password_file must be in {SECRETS_DIR}")
    if observed is None:
        return path.read_text()
    before = file_stamp(path)
    text = path.read_text()
    if file_stamp(path) != before:
        # Never let a rotation that crosses the read pair a new stamp with the old password:
        # that pairing would keep the old password in use until some unrelated edit.
        raise targets.ConfigError("password_file changed while reading")
    observed.append((configured_path, before))
    return text


def aten_console(target):
    """Whether the bridge may show this target: a Supermicro driver (or auto, which the ATEN
    handshake then checks) with its web interface on."""
    return target["driver"] in ("supermicro-x9", "supermicro", "auto") and target["web"] != "off"


def configuration_path():
    """The ini the bridge reads directly; the kvmconf group is the dynamic user's narrow grant."""
    return str(CONFIG_DIR / "bmc-targets.ini")


def configuration(observed_secrets=None):
    """(consoles, default): every target in bmc-targets.ini the bridge can show, by name, and
    the name a connection that names no server gets, or None when that is not clear.
    KVM_BMC_VIDEO_TARGET names the default; without it, the only supermicro-x9 target, else
    the only target the bridge can show. No file and no eligible target both mean none.
    observed_secrets, when a list, gets each password file's configured path and stamp."""
    path = configuration_path()
    hooks = {"base_dir": CONFIG_DIR,
             "read_file": lambda secret: read_secret(secret, observed_secrets)}
    try:
        before = file_stamp(path)  # exists() would hide a permission error as an empty bridge
    except FileNotFoundError:
        before = None
        configured = {}
    else:
        configured = targets.load_ini(path, **hooks)["targets"]
    if config_stamp(path) != before:
        # A non-atomic edit must not pair the old stamp with a torn parse; the next request retries.
        raise targets.ConfigError(f"{path} changed while reading")
    consoles = {name: target for name, target in configured.items() if aten_console(target)}
    selected = os.environ.get("KVM_BMC_VIDEO_TARGET")
    if selected:
        if selected not in configured:
            raise RuntimeError("Configured BMC video target not found")
        if selected not in consoles:
            raise RuntimeError("BMC video target must support the ATEN web console")
        return consoles, selected
    x9 = [name for name, target in consoles.items() if target["driver"] == "supermicro-x9"]
    if len(x9) == 1:
        return consoles, x9[0]
    return consoles, next(iter(consoles)) if len(consoles) == 1 else None


def config_stamp(path):
    """file_stamp(path); None for absent, but a distinct error identity otherwise. Treating
    permission-denied as absent would make an unreadable new ini look just like no ini at all."""
    try:
        return file_stamp(path)
    except FileNotFoundError:
        return None
    except OSError as error:
        return "unreadable", error.errno


def config_error_detail(error):
    """Safe journal detail for a configuration load failure. Parser messages can quote a secret
    line, but a permission error's path is metadata the operator needs."""
    permission = error if isinstance(error, PermissionError) else error.__cause__
    if not isinstance(permission, PermissionError):
        return ""
    if permission.filename:
        return f" (permission denied reading {permission.filename})"
    return " (permission denied)"


def url_host(host):
    """The host as a URL needs it: an IPv6 literal in brackets, without which its colons
    read as port separators (https://2001:db8::1 is not a URL). A DNS name, an IPv4
    literal and an already bracketed literal go as written."""
    if ":" in host and not host.startswith("["):
        return "[" + host + "]"
    return host


class WebLogin(tuple):
    """An iKVM (user, password) token, with logout() for the web session that issued it."""

    def __new__(cls, user, password, logout):
        login = super().__new__(cls, (user, password))
        login.logout = logout
        return login


def web_logout(opener, base):
    """End a BMC web session, best effort: a BMC without the page, or one that does not answer,
    changes nothing. Only the error type is printed, never anything that names the session."""
    try:
        opener.open(base + "/cgi/logout.cgi", timeout=5).close()
    except Exception as error:
        if isinstance(error, urllib.error.HTTPError):
            error.close()
        print("BMC web logout failed:", type(error).__name__, flush=True)


def log_out(login):
    """Log out a new_session() answer on its own thread, so a slow logout holds up nothing."""
    logout = getattr(login, "logout", None)
    if logout is not None:
        threading.Thread(target=logout, daemon=True).start()


async def web_login(target):
    """new_session() on a worker thread. A caller that stops waiting leaves the thread running,
    so whatever it logs in to is logged out when it returns."""
    pending = asyncio.ensure_future(asyncio.to_thread(new_session, target))
    try:
        return await asyncio.shield(pending)
    except asyncio.CancelledError:
        pending.add_done_callback(
            lambda done: done.cancelled() or done.exception() or log_out(done.result()))
        raise


def new_session(target):
    """Get a fresh short-lived iKVM token from the BMC, never log it."""
    host, user, password = target["host"], target["user"], target["password"]
    configured_web = target["web"]
    cert_sha256 = target.get("web_cert_sha256", "")
    # Never send a login over clear text merely because the target was left on auto.
    # Legacy HTTP requires an explicit per-target URL on the isolated BMC network.
    bases = [configured_web] if configured_web != "auto" else ["https://" + url_host(host)]
    last_error = None
    for base in bases:
        try:
            if cert_sha256:
                return _new_session_at(base, host, user, password, target["verify_tls"], cert_sha256)
            return _new_session_at(base, host, user, password, target["verify_tls"])
        except (OSError, urllib.error.URLError, ValueError, ET.ParseError) as error:
            last_error = error
    raise RuntimeError("BMC web session unavailable") from last_error


class SameOriginRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        original = urllib.parse.urlsplit(request.full_url)
        destination = urllib.parse.urlsplit(newurl)
        if (original.scheme, original.netloc) != (destination.scheme, destination.netloc):
            raise urllib.error.HTTPError(newurl, code, "BMC web redirect changed origin", headers, fp)
        return super().redirect_request(request, fp, code, msg, headers, newurl)


def _new_session_at(base, host, user, password, verify_tls, cert_sha256=""):
    jar = http.cookiejar.CookieJar()
    handlers = [urllib.request.HTTPCookieProcessor(jar)]
    if cert_sha256:
        if not base.startswith("https://"):
            raise ValueError("BMC certificate pin requires HTTPS")
        handlers.append(SameOriginRedirect())
    if base.startswith("https://"):
        # The X9 driver's context: without verify_tls it also takes old firmware's TLS 1.0.
        context = web.ssl_context(verify_tls)
        handlers.append(web.PinnedHTTPSHandler(context, cert_sha256) if cert_sha256 else
                        urllib.request.HTTPSHandler(context=context))
    opener = urllib.request.build_opener(*handlers)
    logout = functools.partial(web_logout, opener, base)
    try:
        data = urllib.parse.urlencode({"name": user, "pwd": password}).encode()
        opener.open(base + "/cgi/login.cgi", data, timeout=8).read()
        opener.open(base + "/cgi/url_redirect.cgi?url_name=man_ikvm", timeout=8).read()
        request = urllib.request.Request(
            base + "/cgi/url_redirect.cgi?url_name=ikvm&url_type=jwsk",
            headers={"Referer": base + "/cgi/url_redirect.cgi?url_name=man_ikvm"})
        for attempt in range(3):
            try:
                payload = opener.open(request, timeout=8).read()
                args = [element.text or "" for element in ET.fromstring(payload).findall(".//argument")]
                if len(args) < 5 or args[0] != host or int(args[4]) != 5900:
                    raise RuntimeError("Unexpected iKVM descriptor")
                if len(args[1].encode()) > 24 or len(args[2].encode()) > 24:
                    raise RuntimeError("iKVM token too long")
                return WebLogin(args[1], args[2], logout)
            except urllib.error.HTTPError as error:
                if error.code != 500 or attempt == 2:
                    raise
                import time
                time.sleep(1)
        raise RuntimeError("iKVM descriptor unavailable")
    except BaseException:
        if len(jar):  # logged in: give the session back
            threading.Thread(target=logout, daemon=True).start()
        raise


def padded(value):
    return value.encode("ascii").ljust(24, b"\0")


# What a view-only viewer may still send the BMC: SetPixelFormat (0), SetEncodings (2),
# FramebufferUpdateRequest (3) and ATEN's video start (0x37), which viewing needs.
VIEW_MESSAGES = (0, 2, 3, 0x37)
# ATEN's video start, which the console page's noVNC sends once before its first update request:
# updateInfo (0x37), then runImage (0x07 0x07 0x80). Without it a BMC may keep the session open
# and never start its video, so a view-only viewer would wait for a picture that never comes.
VIDEO_START = b"\x37\x07\x07\x80"

# The version reply is the one browser message written to the BMC before any filtering:
# it must be exactly one 12-byte RFB version string, as noVNC answers with ("RFB
# 003.008\n" and the like). Anything longer, shorter or otherwise shaped would write
# the handshake out of step or slip bytes past the checks that follow it.
RFB_VERSION_REPLY = re.compile(rb"RFB \d{3}\.\d{3}\n")

# View-only filtering never forwards clipboard text, but still parses its length so later
# viewing messages stay aligned. One MiB is generous for a clipboard while keeping a hostile
# length from making the filter skip the rest of the session.
MAX_VIEW_CLIPBOARD_PAYLOAD = 1 << 20


def message_length(data, offset, clipboard_limit=None):
    """Length of the client message starting at data[offset], None while its header is not all
    there, or -1 for a type whose length the bridge does not know or trust. ATEN's key (4)
    and pointer (5) events are 18 bytes, not RFB's 8 and 6."""
    kind = data[offset]
    if kind == 0x37:  # only the video start is known; any other 0x37 message is not
        return len(VIDEO_START) if VIDEO_START.startswith(data[offset:offset + len(VIDEO_START)]) else -1
    if kind in (0, 3, 4, 5):
        return {0: 20, 3: 10, 4: 18, 5: 18}[kind]
    if kind in (2, 6):  # SetEncodings: a count of encodings; ClientCutText: a text length
        header = 4 if kind == 2 else 8
        if len(data) - offset < header:
            return None
        if kind == 2:
            return header + 4 * struct.unpack(">H", data[offset + 2:offset + 4])[0]
        # Extended clipboard sends a negative length; its size is the absolute value.
        payload = abs(struct.unpack(">i", data[offset + 4:offset + 8])[0])
        if clipboard_limit is not None and payload > clipboard_limit:
            return -1
        return header + payload
    return -1


# The console page's Wake button on a sleeping display: Left Shift (HID usage 0xE1) pressed, as
# noVNC's atenKeyEvent sends it, and released. A view-only viewer's press asks the bridge to wake
# the display, when the hub's admin setting allows it; the bridge then sends both itself.
WAKE_PRESS = b"\x04\x00\x01\x00\x00\x00\x00\x00\xe1" + bytes(9)
WAKE_RELEASE = b"\x04\x00\x00\x00\x00\x00\x00\x00\xe1" + bytes(9)
# Seconds between a view-only server's wakes, whichever viewer asks: a press sooner is dropped.
WAKE_INTERVAL_S = 5


class ViewOnlyInput:
    """Takes the browser's messages to the BMC apart and keeps only VIEW_MESSAGES: keys, the
    mouse and clipboard text never reach a server the viewer may only watch. A message may
    span frames. A type of unknown length drops the rest of its frame; noVNC sends one
    message per frame, so the next frame starts afresh. A Left Shift press exactly as
    WAKE_PRESS is dropped too, but counted in wakes for the bridge to act on."""

    def __init__(self):
        self.pending = b""  # the start of a message whose rest is still to come
        self.skip = 0  # bytes still to come of a message being dropped
        self.wakes = 0  # wake presses seen since take_wakes

    def filter(self, frame):
        data = self.pending + frame
        self.pending = b""
        skipped = min(self.skip, len(data))
        self.skip -= skipped
        offset = skipped
        kept = bytearray()
        while offset < len(data):
            length = message_length(data, offset, clipboard_limit=MAX_VIEW_CLIPBOARD_PAYLOAD)
            if length == -1:
                break
            # A key event (18 bytes) is held whole too, so a split wake press is still seen.
            if length is None or ((data[offset] in VIEW_MESSAGES or data[offset] == 4)
                                  and offset + length > len(data)):
                self.pending = data[offset:]
                break
            if data[offset] in VIEW_MESSAGES:
                kept += data[offset:offset + length]
            else:
                if data[offset:offset + length] == WAKE_PRESS:
                    self.wakes += 1
                self.skip = max(0, offset + length - len(data))
            offset += length
        return bytes(kept)

    def take_wakes(self):
        """The wake presses seen since the last call."""
        wakes, self.wakes = self.wakes, 0
        return wakes


class HeldInput:
    """The keys and mouse buttons left down by what a viewer's browser has had forwarded to
    the BMC, so the bridge can release them when the viewer goes without doing so."""

    def __init__(self):
        self.pending = b""  # a message, or its header, whose rest is still to come
        self.skip = 0  # bytes still to come of a message that is neither key nor pointer
        self.keys = {}  # key code: the press that holds it, in the order pressed
        self.pointer = None  # the last pointer event, while it holds a button

    def see(self, data):
        """Follow data, as written to the BMC."""
        data = self.pending + data
        self.pending = b""
        offset = min(self.skip, len(data))
        self.skip -= offset
        while offset < len(data):
            length = message_length(data, offset)
            if length == -1:
                break
            if length is None or (data[offset] in (4, 5) and offset + length > len(data)):
                self.pending = data[offset:]
                break
            message = data[offset:offset + length]
            if message[0] == 4:
                if message[2]:
                    self.keys[message[5:9]] = message
                else:
                    self.keys.pop(message[5:9], None)
            elif message[0] == 5:
                self.pointer = message if message[2] else None
            self.skip = max(0, offset + length - len(data))
            offset += length

    def release(self):
        """The bytes that let go of everything held, or none when nothing is. A message cut
        short is first filled with zeros, or the BMC would read the releases as its rest."""
        if not self.keys and self.pointer is None:
            return b""
        pointer = self.pointer  # before the filling: the last position the browser really sent
        filling = bytearray()
        while (self.pending or self.skip) and len(filling) < 65536:
            self.see(b"\0")
            filling.append(0)
        pointer = pointer or self.pointer
        messages = [pointer] if pointer else []
        messages += reversed(list(self.keys.values()))
        self.keys, self.pointer = {}, None
        # Byte 2 is a key's down flag and a pointer's button mask.
        return bytes(filling) + b"".join(m[:2] + b"\0" + m[3:] for m in messages)


# kvm-hub, which keeps the admin setting that lets a view-only viewer wake a sleeping display
# (Settings: "Let view-only consoles wake a sleeping display"), off by default.
KVM_HUB_URL = os.environ.get("KVM_HUB_URL", "http://127.0.0.1:8003").rstrip("/")


def view_only_wake_allowed():
    """Whether the hub's setting lets view-only viewers wake a sleeping display. Asked each time
    it matters, so an admin's change needs no restart; off when the hub does not answer."""
    try:
        with urllib.request.urlopen(KVM_HUB_URL + "/hub/bmc-video-settings", timeout=3) as response:
            settings = json.loads(response.read(4096))
    except (OSError, ValueError):
        return False
    return isinstance(settings, dict) and settings.get("view_only_wake") is True


class WakeGate:
    """A view-only server's wake requests: at most one every WAKE_INTERVAL_S, each allowed only
    while the hub's setting is on. A request in the interval is dropped without asking the hub.
    Each Console keeps one, so a viewer that reconnects (or takes over) gets no extra taps."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.last = None

    async def allow(self):
        now = self.clock()
        if self.last is not None and now - self.last < WAKE_INTERVAL_S:
            return False
        self.last = now
        return await asyncio.to_thread(view_only_wake_allowed)


# The step a failed viewer stopped at, as the close code and reason the console page gets, so it
# can say why there is no picture (web/bmc-console.html names them). A failure once video has
# started closes as before.
STAGE_CLOSE = {"login": (4011, "BMC web login failed"),
               "ikvm": (4012, "BMC iKVM port did not answer"),
               "handshake": (4013, "BMC iKVM handshake failed")}


async def bridge(websocket, target, view_only=False, progress=None, wake=None):
    """Relay one viewer. progress, a dict, gets the step reached as "stage" (see STAGE_CLOSE)."""
    progress = {} if progress is None else progress
    progress["stage"] = "login"
    login = await asyncio.wait_for(web_login(target), 30)
    try:
        await relay(websocket, target, login, view_only, progress, wake)
    finally:
        # Only once the iKVM connection is closed: the BMC may tie it to the web session.
        log_out(login)


async def relay(websocket, target, login, view_only, progress, wake):
    """bridge() once logged in: the iKVM connection, from handshake to close."""
    host = target["host"]
    token_user, token_password = login
    progress["stage"] = "ikvm"
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, 5900), 8)
    tasks = []
    heartbeat = None
    held = HeldInput()
    try:
        await websocket.send(await asyncio.wait_for(reader.readexactly(12), 10))
        progress["stage"] = "handshake"
        version = await asyncio.wait_for(websocket.recv(), 10)
        if not isinstance(version, bytes) or not RFB_VERSION_REPLY.fullmatch(version):
            raise RuntimeError("Malformed RFB version")
        writer.write(version)
        await asyncio.wait_for(writer.drain(), 10)
        count = (await asyncio.wait_for(reader.readexactly(1), 10))[0]
        types = await asyncio.wait_for(reader.readexactly(count), 10)
        if 16 not in types:
            raise RuntimeError("BMC did not offer ATEN security")
        await websocket.send(bytes([count]) + types)
        choice = await asyncio.wait_for(websocket.recv(), 10)
        if choice != b"\x10":
            raise RuntimeError("Browser did not choose ATEN security")
        writer.write(choice)
        await asyncio.wait_for(writer.drain(), 10)
        await websocket.send(await asyncio.wait_for(reader.readexactly(24), 10))
        # noVNC sends 48 placeholder bytes. Replace them before crossing to
        # the BMC so session credentials never leave the Pi. A text frame of the
        # same length is not the placeholder: the bridge speaks binary only.
        placeholder = await asyncio.wait_for(websocket.recv(), 10)
        if not isinstance(placeholder, bytes) or len(placeholder) != 48:
            raise RuntimeError("Malformed iKVM handshake")
        writer.write(padded(token_user) + padded(token_password) + b"\x01")
        await asyncio.wait_for(writer.drain(), 10)
        result = await asyncio.wait_for(reader.readexactly(4), 10)
        if struct.unpack(">I", result)[0] != 0:
            raise RuntimeError("BMC rejected iKVM session")
        await websocket.send(result + await asyncio.wait_for(reader.read(4096), 5))
        progress["stage"] = "video"
        # ATEN stops servicing input when the native viewer heartbeat is absent,
        # even while framebuffer updates keep arriving. Use absolute mouse mode
        # because noVNC sends absolute coordinates.
        writer.write(b"\x36\x00\x01")
        await asyncio.wait_for(writer.drain(), 10)

        view = ViewOnlyInput() if view_only else None
        wake = (wake or WakeGate()) if view_only else None
        # A view-only viewer has no key or button forwarded, so nothing to release.

        async def client_to_bmc():
            first = True
            async for frame in websocket:
                if not isinstance(frame, bytes):
                    raise RuntimeError("Unexpected text frame")
                if first:
                    first = False
                    frame = frame[1:]  # ClientInit already sent with credentials.
                if view is not None:
                    frame = view.filter(frame)
                if frame:
                    writer.write(frame)
                    if view is None:
                        held.see(frame)
                    await writer.drain()
                if view is not None and view.take_wakes() and await wake.allow():
                    # The bridge's own press and release, in one write: the browser shapes no
                    # bytes, and Shift is never left held.
                    writer.write(WAKE_PRESS + WAKE_RELEASE)
                    await writer.drain()
                    print("View-only wake sent:", target.get("name", "?"), flush=True)

        async def bmc_to_client():
            while frame := await asyncio.wait_for(reader.read(65536), 30):
                await websocket.send(frame)

        async def keep_alive():
            while True:
                await asyncio.sleep(3)
                writer.write(b"\x15\x00\x00\x00\x01\x00\x00\x00\x00")
                await writer.drain()

        tasks = [asyncio.create_task(client_to_bmc()), asyncio.create_task(bmc_to_client())]
        heartbeat = asyncio.create_task(keep_alive())
        # The heartbeat waits with the relays and its failure ends the session like
        # theirs: without it ATEN stops servicing input, so video running on would
        # only look like a working console.
        done, pending = await asyncio.wait([*tasks, heartbeat], return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*tasks, heartbeat, return_exceptions=True)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        if heartbeat is not None:
            heartbeat.cancel()
        # If the viewer or internal action ends while a key or button is down, make
        # a best-effort release before closing its native console. Written before any
        # await: a takeover's cancel can arrive during this cleanup.
        release = (websocket.release_pending() if isinstance(websocket, vga_input.KeyboardPeer)
                   else held.release())
        if release:
            writer.write(release)
        try:
            await asyncio.gather(*tasks, *([heartbeat] if heartbeat is not None else []),
                                 return_exceptions=True)
            if release:
                try:
                    await asyncio.wait_for(writer.drain(), 1)
                except (OSError, asyncio.TimeoutError):
                    pass
        finally:
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), 3)
            except asyncio.TimeoutError:
                pass


async def check_ready(target):
    try:
        # The token is not used, so the session goes straight back.
        log_out(await asyncio.wait_for(web_login(target), 30))
        _, writer = await asyncio.wait_for(asyncio.open_connection(target["host"], 5900), 8)
        writer.close()
        await asyncio.wait_for(writer.wait_closed(), 3)
        return True
    except (OSError, ValueError, RuntimeError, asyncio.TimeoutError):
        return False


# websockets drops a request that process_request holds past its 10 s open_timeout, with no
# response at all, so /bmc-video-ready answers within this many seconds.
READY_BUDGET = 9
STILL_CHECKING = "Still checking the BMC iKVM"
# Seconds a finished check's answer is kept, so page loads do not each log in to the BMC web
# interface (an X9 allows few web sessions) and connect to its iKVM port.
READY_OK_TTL = 30
READY_FAILED_TTL = 10
# web/app.js keeps its first answer for the life of the page. Once a kept failure has expired, a
# request waits this many seconds for the re-check before giving that failure again, so a BMC
# that came back shows at the first page load after it, and one that stays down holds up
# capture video by no more than this.
STALE_FAILURE_WAIT = 3


# kvm-web, which says whether a viewer's console session still holds, and how often an open
# viewer is checked: a signed-out, removed or demoted user loses the console within this.
KVM_WEB_URL = os.environ.get("KVM_WEB_URL", "http://127.0.0.1:8000").rstrip("/")
SESSION_RECHECK_S = float(os.environ.get("KVM_SESSION_RECHECK_S") or 30)


CONTROL_ROLES = ("admin", "operator")


def session_status(cookie):
    """kvm-web's answer for this console session: 200 with an operator or admin, 403 for a
    role that may only watch (a viewer), 401 once it has ended, or None when kvm-web could
    not be asked; a kvm-web restart must not close the viewer."""
    request = urllib.request.Request(KVM_WEB_URL + "/api/auth/me", headers={"Cookie": cookie})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            user = json.loads(response.read())
            return 200 if isinstance(user, dict) and user.get("role") in CONTROL_ROLES else 403
    except urllib.error.HTTPError as error:
        return error.code
    except (OSError, ValueError):
        return None


async def close_when_session_ends(websocket, cookie):
    """Close the viewer once kvm-web no longer accepts its session; the bridge then ends."""
    while True:
        await asyncio.sleep(SESSION_RECHECK_S)
        if await asyncio.to_thread(session_status, cookie) in (401, 403):
            await websocket.close(code=1008, reason="Session ended")
            return


def extra_origins():
    """Hosts a browser may open /bmc-vnc from besides the Host Caddy passes on: EXTRA_HOSTS
    from /etc/kvm/hub-network.conf and KVM_BMC_VIDEO_ORIGINS, space separated, as names or
    origins. A Cloudflare Tunnel sends Host kvm.lab for a page served as its public name."""
    names = (os.environ.get("EXTRA_HOSTS", "") + " " + os.environ.get("KVM_BMC_VIDEO_ORIGINS", "")).split()
    return {urllib.parse.urlsplit(name if "//" in name else "//" + name).netloc.lower()
            for name in names} - {""}


def origin_allowed(origin, host, extra):
    netloc = urllib.parse.urlsplit(origin).netloc.lower()
    return bool(netloc) and (netloc == host.lower() or netloc in extra)


class Readiness:
    """check_ready for /bmc-video-ready, answered within READY_BUDGET. One check runs at a time;
    requests share it, and a request that stops waiting leaves it running for later ones. Its
    answer is kept READY_OK_TTL s after a success and READY_FAILED_TTL s after a failure."""

    def __init__(self, target, clock=time.monotonic):
        self.target = target
        self.clock = clock
        self.kept = None  # (ready, until) from the last finished check
        self.running = None

    async def answer(self):
        """True or False from check_ready, or None while it is still running and there is no
        expired failure to give again."""
        if self.kept is not None and self.clock() < self.kept[1]:
            return self.kept[0]
        stale_failure = self.kept is not None and not self.kept[0]
        if self.running is None:
            self.running = asyncio.create_task(self.run_check())
        check = self.running
        # Not wait_for: that would cancel the check when this request stops waiting.
        await asyncio.wait([check], timeout=min(STALE_FAILURE_WAIT, READY_BUDGET)
                           if stale_failure else READY_BUDGET)
        if check.done():
            return check.result()
        return False if stale_failure else None

    async def run_check(self):
        try:
            ready = await check_ready(self.target)
        except Exception as error:
            # check_ready lets some errors through, such as http.client.BadStatusLine.
            print("BMC iKVM readiness check failed:", self.target.get("name", "?"),
                  type(error).__name__, flush=True)
            ready = False
        finally:
            self.running = None
        self.kept = (ready, self.clock() + (READY_OK_TTL if ready else READY_FAILED_TTL))
        return ready


class ConsoleState:
    """Per-server session state that survives a configuration reload: Console objects are rebuilt
    when targets change, but an in-flight viewer still owns its server's one ATEN session."""

    def __init__(self):
        self.admission = {}
        self.active = {}
        self.wakes = {}


class Console:
    """One BMC the bridge shows: its readiness check and the viewer holding its iKVM session.
    An ATEN BMC serves one console session, so each server has one viewer at a time; viewers
    of different servers never wait for or displace each other."""

    def __init__(self, name, target, state=None):
        self.name = name
        self.target = target
        # access = read: the viewer watches; its keys and mouse never reach the server.
        self.view_only = target.get("access", "read") not in ("control", "full")
        self.readiness = Readiness(target)
        self.state = ConsoleState() if state is None else state
        self.admission = self.state.admission.setdefault(name, asyncio.Lock())
        self.wake = self.state.wakes.setdefault(name, WakeGate())  # rate limit across viewers

    @property
    def active(self):
        """(task, websocket) of the viewer holding the session, or None."""
        return self.state.active.get(self.name)

    @active.setter
    def active(self, value):
        if value is None:
            self.state.active.pop(self.name, None)
        else:
            self.state.active[self.name] = value


def choose(consoles, default, query):
    """The Console a request's ?server= names (or the default when it names none), or
    (status, message) to refuse it with. Names in messages come from the configuration,
    never from the request."""
    if not consoles:
        return HTTPStatus.NOT_FOUND, "No BMC server supports the ATEN web console"
    names = urllib.parse.parse_qs(query, keep_blank_values=True).get("server")
    if names is None:
        if default is None:
            return HTTPStatus.BAD_REQUEST, "Select one BMC server: " + ", ".join(sorted(consoles))
        return consoles[default]
    if len(names) != 1 or not targets.NAME_RE.fullmatch(names[0]) or names[0] not in consoles:
        return HTTPStatus.NOT_FOUND, "Unknown BMC server"
    return consoles[names[0]]


def server_list(consoles, default, view_only_wake=False):
    """/bmc-video-servers: the servers the console page may pick from, and the default. wake says
    whether the page may offer Wake on a sleeping display: always with control, and on a
    view-only server only while the hub's setting (view_only_wake) is on."""
    return {"servers": [{"name": name, "access": console.target.get("access", "read"),
                         "view_only": console.view_only,
                         "wake": not console.view_only or view_only_wake}
                        for name, console in sorted(consoles.items())],
            "default": default}


async def keyboard_action(payload, resolve):
    """Admit an internal keyboard action without taking over any active viewer."""
    if not isinstance(payload, dict) or set(payload) != {"server", "expected_host", "text", "keys"}:
        raise vga_input.InputError("Invalid keyboard request")
    server, host = payload["server"], payload["expected_host"]
    if not isinstance(server, str) or not targets.NAME_RE.fullmatch(server) or not isinstance(host, str):
        raise vga_input.InputError("Invalid console target")
    sequence = vga_input.events(payload["text"], payload["keys"])
    console = resolve(server)
    if console is None or console.target["host"] != host:
        raise vga_input.InputError("Console target changed or unavailable", "unavailable")
    if console.view_only:
        raise vga_input.InputError("Console input requires target control access", "denied")
    if console.admission.locked() or console.active is not None:
        raise vga_input.InputError("Console already in use; close the viewer first", "busy")

    async with console.admission:
        def guard():
            current = resolve(server)
            if current is not console or current.view_only or current.target["host"] != host:
                raise vga_input.InputError("Console target or access changed; inspect screen before retrying",
                                           "denied")
            if console.active is not None:
                raise vga_input.InputError("Console already in use", "busy")

        guard()
        peer = vga_input.KeyboardPeer(sequence, guard)
        try:
            await asyncio.wait_for(bridge(peer, console.target), vga_input.TIMEOUT - 5)
        except vga_input.InputError:
            raise
        except Exception as error:
            # Do not return credential-bearing BMC errors or claim host-side execution.
            raise vga_input.InputError(
                "Keyboard delivery unconfirmed; inspect screen before retrying", "failed") from error
        if not peer.complete or peer.sent != len(sequence):
            raise vga_input.InputError("Keyboard delivery unconfirmed; inspect screen before retrying", "failed")
        return {"ok": True, "events_sent": peer.sent}


async def keyboard_connection(reader, writer, resolve):
    """Private Unix endpoint; only the root MCP gateway may submit a request."""
    try:
        peer_socket = writer.get_extra_info("socket")
        _, uid, _ = struct.unpack("3i", peer_socket.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != 0:
            raise vga_input.InputError("Root peer required", "denied")
        line = await asyncio.wait_for(reader.readline(), 5)
        if not line or len(line) > vga_input.MAX_REQUEST:
            raise vga_input.InputError("Invalid keyboard request")
        payload = json.loads(line)
        result = await keyboard_action(payload, resolve)
    except vga_input.InputError as error:
        result = {"ok": False, "kind": error.kind, "error": str(error)}
    except Exception:
        result = {"ok": False, "kind": "failed", "error": "Keyboard request failed or delivery unconfirmed"}
    try:
        writer.write(json.dumps(result).encode() + b"\n")
        await asyncio.wait_for(writer.drain(), 5)
    finally:
        writer.close()
        try:
            await asyncio.wait_for(writer.wait_closed(), 3)
        except (OSError, asyncio.TimeoutError):
            pass


async def main():
    state = ConsoleState()
    config_path = configuration_path()
    configured = None  # the targets in consoles, as configuration() last parsed them
    consoles = {}
    default = None
    stamp = object()
    secret_files = []  # configured password-file paths read for the last good configuration
    invalid = False
    extra = extra_origins()

    def reload_configuration():
        """Pick up an edited ini or password file. A bad edit keeps the last good configuration:
        it is often written while an operator is still editing, and in-flight consoles must
        not notice."""
        nonlocal configured, consoles, default, stamp, secret_files, invalid
        current_ini = config_stamp(config_path)
        current = (current_ini, tuple((path, config_stamp(path)) for path in secret_files))
        if not invalid and configured is not None and current == stamp:
            return
        try:
            observed = []
            loaded, selected = configuration(observed_secrets=observed)
        except (OSError, RuntimeError, UnicodeError, targets.ConfigError) as error:
            if not invalid:
                # configparser can quote the offending line, which may be a password.
                print("BMC video configuration not loaded:",
                      type(error).__name__ + config_error_detail(error), flush=True)
            invalid = True
            return
        invalid = False
        stamp = (current_ini, tuple(observed))
        secret_files = [path for path, _ in observed]
        if loaded == configured and selected == default:
            return
        previous = consoles
        consoles = {}
        for name, target in loaded.items():
            old = previous.get(name)
            current = (old if old is not None and old.target == target
                       else Console(name, target, state))
            if old is not None and not old.view_only and current.view_only and old.active is not None:
                # The in-flight bridge captured its former write permission.
                # End it before another input frame can use that permission.
                task, websocket = old.active
                asyncio.create_task(websocket.close(code=4003, reason="BMC access changed"))
                task.cancel()
            consoles[name] = current
        configured = loaded
        default = selected

    reload_configuration()

    async def process_request(connection, request):
        parts = urllib.parse.urlsplit(request.path)
        path = parts.path
        if path in ("/bmc-video-servers", "/bmc-video-ready", "/bmc-vnc"):
            reload_configuration()
        current_consoles = consoles
        current_default = default
        if path == "/bmc-video-servers":
            wake = any(console.view_only for console in current_consoles.values()) and \
                await asyncio.to_thread(view_only_wake_allowed)
            return connection.respond(HTTPStatus.OK,
                                      json.dumps(server_list(current_consoles, current_default, wake)))
        if path not in ("/bmc-video-ready", "/bmc-vnc"):
            return connection.respond(HTTPStatus.NOT_FOUND, "Not found")
        if path == "/bmc-vnc" and not origin_allowed(request.headers.get("Origin", ""),
                                                     request.headers.get("Host", ""), extra):
            return connection.respond(HTTPStatus.FORBIDDEN, "Origin mismatch")
        console = choose(current_consoles, current_default, parts.query)
        if not isinstance(console, Console):
            return connection.respond(*console)
        if path == "/bmc-video-ready":
            ready = await console.readiness.answer()
            if ready is None:
                return connection.respond(HTTPStatus.SERVICE_UNAVAILABLE, STILL_CHECKING)
            if not ready:
                return connection.respond(HTTPStatus.SERVICE_UNAVAILABLE, "BMC iKVM unavailable")
            return connection.respond(HTTPStatus.OK, "BMC iKVM available")
        # The console types and clicks on the server: a viewer may not open it, and
        # neither may a request kvm-web says has no live session, nor one without a
        # cookie to ask about. Only a failure to ask at all (a kvm-web restart or
        # error) passes, as Caddy checked the session moments ago; the recheck closes
        # such a viewer later if its role is wrong, and no connection displaces the
        # active viewer without a confirmed role (see handler).
        cookie = request.headers.get("Cookie", "")
        if not cookie:
            return connection.respond(HTTPStatus.UNAUTHORIZED, "Session required")
        status = await asyncio.to_thread(session_status, cookie)
        if status == 401:
            return connection.respond(HTTPStatus.UNAUTHORIZED, "Session ended")
        if status == 403:
            return connection.respond(HTTPStatus.FORBIDDEN, "Operator role required")
        return None

    async def handler(websocket):
        reload_configuration()  # the opening handshake may have crossed an edit
        query = urllib.parse.urlsplit(websocket.request.path).query
        console = choose(consoles, default, query)
        if not isinstance(console, Console):  # process_request refused it already
            await websocket.close(code=1008, reason="Unknown BMC server")
            return
        current = asyncio.current_task()
        cookie = getattr(websocket.request, "headers", {}).get("Cookie", "")
        async with console.admission:
            if console.active is not None:
                if urllib.parse.parse_qs(query).get("takeover") != ["1"]:
                    await websocket.close(code=4010, reason="Viewer already open")
                    return
                # Displacing the active viewer cannot be undone, so it needs a confirmed
                # operator or admin right here: the session may have ended since
                # process_request asked, or that answer may have been a transient failure.
                # An established viewer's recheck may tolerate such a failure; a takeover
                # may not, and the console stays with the viewer holding it.
                if not cookie or await asyncio.to_thread(session_status, cookie) != 200:
                    await websocket.close(code=4010, reason="Viewer already open")
                    return
                old_task, old_websocket = console.active
                await old_websocket.close(code=4009, reason="Another viewer connected")
                old_task.cancel()
                await asyncio.gather(old_task, return_exceptions=True)
            console.active = (current, websocket)
        # Caddy let this viewer in with a console session cookie; keep checking it.
        watcher = asyncio.create_task(close_when_session_ends(websocket, cookie)) if cookie else None
        progress = {}
        try:
            await bridge(websocket, console.target, console.view_only, progress, console.wake)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            # Never log token values or raw frames.
            print("iKVM connection ended:", console.name, progress.get("stage"), type(error).__name__,
                  flush=True)
            if progress.get("stage") in STAGE_CLOSE:
                await websocket.close(*STAGE_CLOSE[progress["stage"]])
        finally:
            if watcher is not None:
                watcher.cancel()
            if console.active is not None and console.active[0] is current:
                console.active = None

    def resolve_keyboard_target(name):
        reload_configuration()
        # Browser playback may preserve an old config across an edit, but new
        # keyboard input must fail closed on invalid or changed configuration.
        if invalid:
            raise vga_input.InputError("Console configuration unavailable", "unavailable")
        return consoles.get(name)

    async def handle_keyboard(reader, writer):
        await keyboard_connection(reader, writer, resolve_keyboard_target)

    async with serve(handler, "127.0.0.1", 8004, process_request=process_request,
                     subprotocols=["binary"], compression=None, max_size=1048576):
        input_path = os.environ.get("KVM_BMC_INPUT_SOCKET")
        if not input_path:
            await asyncio.Future()
        else:
            local = await asyncio.start_unix_server(handle_keyboard, input_path, limit=vga_input.MAX_REQUEST)
            os.chmod(input_path, 0o600)
            async with local:
                await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
