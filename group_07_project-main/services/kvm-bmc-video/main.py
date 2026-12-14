"""Authenticated-at-Caddy, loopback-only bridge for Supermicro ATEN iKVM.

The browser gets no BMC credential. The hub session gate protects /bmc-vnc.
ATEN's short ClientInit deadline requires injecting it with credentials.
"""
import asyncio
from http import HTTPStatus
import json
import os
from pathlib import Path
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


def configuration():
    path = os.path.join(os.environ.get("CREDENTIALS_DIRECTORY", "/etc/kvm"),
                        "bmc-config" if "CREDENTIALS_DIRECTORY" in os.environ else "bmc-targets.ini")
    hooks = {}
    if "CREDENTIALS_DIRECTORY" in os.environ:
        # A copy of /etc/kvm/bmc-targets.ini: password_file stays relative to /etc/kvm.
        hooks = {"base_dir": CONFIG_DIR,
                 "read_file": credential_reader(os.environ["CREDENTIALS_DIRECTORY"])}
    configured = targets.load_ini(path, **hooks)["targets"]
    selected = os.environ.get("KVM_BMC_VIDEO_TARGET")
    if selected:
        if selected not in configured:
            raise RuntimeError("Configured BMC video target not found")
        target = configured[selected]
    else:
        candidates = [target for target in configured.values()
                      if target["driver"] == "supermicro-x9"]
        if not candidates and len(configured) == 1:
            candidates = list(configured.values())
        if len(candidates) != 1:
            raise RuntimeError("Select one BMC video target with KVM_BMC_VIDEO_TARGET")
        target = candidates[0]
    if target["driver"] not in ("supermicro-x9", "auto") or target["web"] == "off":
        raise RuntimeError("BMC video target must support the ATEN web console")
    return target


def new_session(target):
    """Get a fresh short-lived iKVM token from the BMC, never log it."""
    host, user, password = target["host"], target["user"], target["password"]
    configured_web = target["web"]
    cert_sha256 = target.get("web_cert_sha256", "")
    # Never send a login over clear text merely because the target was left on auto.
    # Legacy HTTP requires an explicit per-target URL on the isolated BMC network.
    bases = [configured_web] if configured_web != "auto" else ["https://" + host]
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


async def bridge(websocket, target):
    host = target["host"]
    token_user, token_password = await asyncio.wait_for(asyncio.to_thread(new_session, target), 30)
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, 5900), 8)
    tasks = []
    heartbeat = None
    try:
        await websocket.send(await asyncio.wait_for(reader.readexactly(12), 10))
        version = await asyncio.wait_for(websocket.recv(), 10)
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
        # the BMC so session credentials never leave the Pi.
        placeholder = await asyncio.wait_for(websocket.recv(), 10)
        if len(placeholder) != 48:
            raise RuntimeError("Malformed iKVM handshake")
        writer.write(padded(token_user) + padded(token_password) + b"\x01")
        await asyncio.wait_for(writer.drain(), 10)
        result = await asyncio.wait_for(reader.readexactly(4), 10)
        if struct.unpack(">I", result)[0] != 0:
            raise RuntimeError("BMC rejected iKVM session")
        await websocket.send(result + await asyncio.wait_for(reader.read(4096), 5))
        # ATEN stops servicing input when the native viewer heartbeat is absent,
        # even while framebuffer updates keep arriving. Use absolute mouse mode
        # because noVNC sends absolute coordinates.
        writer.write(b"\x36\x00\x01")
        await asyncio.wait_for(writer.drain(), 10)

        async def client_to_bmc():
            first = True
            async for frame in websocket:
                if not isinstance(frame, bytes):
                    raise RuntimeError("Unexpected text frame")
                if first:
                    first = False
                    frame = frame[1:]  # ClientInit already sent with credentials.
                if frame:
                    writer.write(frame)
                    await writer.drain()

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
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        heartbeat.cancel()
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
            print("BMC iKVM readiness check failed:", type(error).__name__, flush=True)
            ready = False
        finally:
            self.running = None
        self.kept = (ready, self.clock() + (READY_OK_TTL if ready else READY_FAILED_TTL))
        return ready


async def main():
    target = configuration()
    readiness = Readiness(target)
    admission = asyncio.Lock()
    active = None
    extra = extra_origins()

    async def process_request(connection, request):
        path = urllib.parse.urlsplit(request.path).path
        if path == "/bmc-video-ready":
            ready = await readiness.answer()
            if ready is None:
                return connection.respond(HTTPStatus.SERVICE_UNAVAILABLE, STILL_CHECKING)
            if not ready:
                return connection.respond(HTTPStatus.SERVICE_UNAVAILABLE, "BMC iKVM unavailable")
            return connection.respond(HTTPStatus.OK, "BMC iKVM available")
        if path != "/bmc-vnc":
            return connection.respond(HTTPStatus.NOT_FOUND, "Not found")
        if not origin_allowed(request.headers.get("Origin", ""), request.headers.get("Host", ""), extra):
            return connection.respond(HTTPStatus.FORBIDDEN, "Origin mismatch")
        # The console types and clicks on the server: a viewer may not open it.
        cookie = request.headers.get("Cookie", "")
        if cookie and await asyncio.to_thread(session_status, cookie) == 403:
            return connection.respond(HTTPStatus.FORBIDDEN, "Operator role required")
        return None

    async def handler(websocket):
        nonlocal active
        current = asyncio.current_task()
        async with admission:
            if active is not None:
                takeover = urllib.parse.parse_qs(
                    urllib.parse.urlsplit(websocket.request.path).query).get("takeover") == ["1"]
                if not takeover:
                    await websocket.close(code=4010, reason="Viewer already open")
                    return
                old_task, old_websocket = active
                await old_websocket.close(code=4009, reason="Another viewer connected")
                old_task.cancel()
                await asyncio.gather(old_task, return_exceptions=True)
            active = (current, websocket)
        # Caddy let this viewer in with a console session cookie; keep checking it.
        cookie = getattr(websocket.request, "headers", {}).get("Cookie", "")
        watcher = asyncio.create_task(close_when_session_ends(websocket, cookie)) if cookie else None
        try:
            await bridge(websocket, target)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            # Never log token values or raw frames.
            print("iKVM connection ended:", type(error).__name__, flush=True)
        finally:
            if watcher is not None:
                watcher.cancel()
            if active is not None and active[0] is current:
                active = None

    async with serve(handler, "127.0.0.1", 8004, process_request=process_request,
                     subprotocols=["binary"], compression=None, max_size=1048576):
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
