"""Authenticated-at-Caddy, loopback-only bridge for Supermicro ATEN iKVM.

The browser gets no BMC credential. The hub session gate protects /bmc-vnc.
ATEN's short ClientInit deadline requires injecting it with credentials.
One bridge serves every ATEN target in bmc-targets.ini: /bmc-vnc?server=<name> picks one.
"""
import asyncio
from http import HTTPStatus
import json
import os
from pathlib import Path
import re
import struct
import sys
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

CONFIG_DIR = Path("/etc/kvm")
# The unit loads this folder with LoadCredential=bmc-secrets: each file in it arrives as
# credential bmc-secrets_<its path inside, with / as _>.
SECRETS_DIR = CONFIG_DIR / "secrets"


def credential_reader(credentials):
    """targets' read_file under systemd, where this dynamic user cannot open /etc/kvm. A
    password_file in /etc/kvm/secrets is read from its bmc-secrets_ copy, and one that names
    a credential the unit loads (password_file = secret, or its path) from that credential.
    The path is mapped as written and never opened; any other one is refused."""
    credentials = Path(os.path.normpath(credentials))

    def read(path):
        path = Path(os.path.normpath(path))
        if path != SECRETS_DIR and path.is_relative_to(SECRETS_DIR):
            path = credentials / ("bmc-secrets_" + "_".join(path.relative_to(SECRETS_DIR).parts))
        elif path.parent == CONFIG_DIR and (credentials / path.name).is_file():
            path = credentials / path.name
        elif path.parent != credentials:
            raise targets.ConfigError(f"password_file must be in {SECRETS_DIR} "
                                      "(or be one of kvm-bmc-video's credentials)")
        return path.read_text()
    return read


def aten_console(target):
    """Whether the bridge may show this target: a Supermicro driver (or auto, which the ATEN
    handshake then checks) with its web interface on."""
    return target["driver"] in ("supermicro-x9", "supermicro", "auto") and target["web"] != "off"


def configuration():
    """(consoles, default): every target in bmc-targets.ini the bridge can show, by name, and
    the name a connection that names no server gets, or None when that is not clear.
    KVM_BMC_VIDEO_TARGET names the default; without it, the only supermicro-x9 target, else
    the only target the bridge can show."""
    path = os.path.join(os.environ.get("CREDENTIALS_DIRECTORY", "/etc/kvm"),
                        "bmc-config" if "CREDENTIALS_DIRECTORY" in os.environ else "bmc-targets.ini")
    hooks = {}
    if "CREDENTIALS_DIRECTORY" in os.environ:
        # A copy of /etc/kvm/bmc-targets.ini: password_file stays relative to /etc/kvm.
        hooks = {"base_dir": CONFIG_DIR,
                 "read_file": credential_reader(os.environ["CREDENTIALS_DIRECTORY"])}
    configured = targets.load_ini(path, **hooks)["targets"]
    consoles = {name: target for name, target in configured.items() if aten_console(target)}
    selected = os.environ.get("KVM_BMC_VIDEO_TARGET")
    if selected:
        if selected not in configured:
            raise RuntimeError("Configured BMC video target not found")
        if selected not in consoles:
            raise RuntimeError("BMC video target must support the ATEN web console")
        return consoles, selected
    if not consoles:
        raise RuntimeError("No BMC target supports the ATEN web console")
    x9 = [name for name, target in consoles.items() if target["driver"] == "supermicro-x9"]
    if len(x9) == 1:
        return consoles, x9[0]
    return consoles, next(iter(consoles)) if len(consoles) == 1 else None


def url_host(host):
    """The host as a URL needs it: an IPv6 literal in brackets, without which its colons
    read as port separators (https://2001:db8::1 is not a URL). A DNS name, an IPv4
    literal and an already bracketed literal go as written."""
    if ":" in host and not host.startswith("["):
        return "[" + host + "]"
    return host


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
            return args[1], args[2]
        except urllib.error.HTTPError as error:
            if error.code != 500 or attempt == 2:
                raise
            import time
            time.sleep(1)
    raise RuntimeError("iKVM descriptor unavailable")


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


def message_length(data, offset):
    """Length of the client message starting at data[offset], None while its header is not all
    there, or -1 for a type whose length the bridge does not know. ATEN's key (4) and pointer
    (5) events are 18 bytes, not RFB's 8 and 6."""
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
        return header + abs(struct.unpack(">i", data[offset + 4:offset + 8])[0])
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
            length = message_length(data, offset)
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
    host = target["host"]
    progress["stage"] = "login"
    token_user, token_password = await asyncio.wait_for(asyncio.to_thread(new_session, target), 30)
    progress["stage"] = "ikvm"
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, 5900), 8)
    tasks = []
    heartbeat = None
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
        await asyncio.gather(*tasks, *([heartbeat] if heartbeat is not None else []),
                             return_exceptions=True)
        writer.close()
        try:
            await asyncio.wait_for(writer.wait_closed(), 3)
        except asyncio.TimeoutError:
            pass


async def check_ready(target):
    try:
        await asyncio.wait_for(asyncio.to_thread(new_session, target), 30)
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


class Console:
    """One BMC the bridge shows: its readiness check and the viewer holding its iKVM session.
    An ATEN BMC serves one console session, so each server has one viewer at a time; viewers
    of different servers never wait for or displace each other."""

    def __init__(self, name, target):
        self.name = name
        self.target = target
        # access = read: the viewer watches; its keys and mouse never reach the server.
        self.view_only = target.get("access", "read") not in ("control", "full")
        self.readiness = Readiness(target)
        self.admission = asyncio.Lock()
        self.active = None  # (task, websocket) of the viewer holding the session
        self.wake = WakeGate()  # this server's view-only wake rate limit, across its viewers


def choose(consoles, default, query):
    """The Console a request's ?server= names (or the default when it names none), or
    (status, message) to refuse it with. Names in messages come from the configuration,
    never from the request."""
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


async def main():
    configured, default = configuration()
    consoles = {name: Console(name, target) for name, target in configured.items()}
    extra = extra_origins()

    async def process_request(connection, request):
        parts = urllib.parse.urlsplit(request.path)
        path = parts.path
        if path == "/bmc-video-servers":
            wake = any(console.view_only for console in consoles.values()) and \
                await asyncio.to_thread(view_only_wake_allowed)
            return connection.respond(HTTPStatus.OK, json.dumps(server_list(consoles, default, wake)))
        if path not in ("/bmc-video-ready", "/bmc-vnc"):
            return connection.respond(HTTPStatus.NOT_FOUND, "Not found")
        if path == "/bmc-vnc" and not origin_allowed(request.headers.get("Origin", ""),
                                                     request.headers.get("Host", ""), extra):
            return connection.respond(HTTPStatus.FORBIDDEN, "Origin mismatch")
        console = choose(consoles, default, parts.query)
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

    async with serve(handler, "127.0.0.1", 8004, process_request=process_request,
                     subprotocols=["binary"], compression=None, max_size=1048576):
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
