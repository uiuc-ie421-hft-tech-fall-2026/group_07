"""Authenticated-at-Caddy, loopback-only bridge for Supermicro ATEN iKVM.

The browser gets no BMC credential. The hub session gate protects /bmc-vnc.
ATEN's short ClientInit deadline requires injecting it with credentials.
"""
import asyncio
import configparser
from http import HTTPStatus
import os
import struct
import urllib.parse
import urllib.request
import urllib.error
import http.cookiejar
import xml.etree.ElementTree as ET

from websockets.asyncio.server import serve


def configuration():
    path = os.path.join(os.environ.get("CREDENTIALS_DIRECTORY", "/etc/kvm"),
                        "bmc-config" if "CREDENTIALS_DIRECTORY" in os.environ else "bmc-targets.ini")
    parser = configparser.ConfigParser()
    if not parser.read(path):
        raise RuntimeError("BMC target configuration missing")
    targets = [parser[name] for name in parser.sections()
               if name != "hub" and parser[name].get("driver") == "supermicro-x9"]
    if len(targets) != 1:
        raise RuntimeError("Expected exactly one Supermicro X9 target")
    target = targets[0]
    return target["host"], target["user"], target["password"]


def new_session(host, user, password):
    """Get a fresh short-lived iKVM token from the BMC, never log it."""
    base = "http://" + host
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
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


async def bridge(websocket, host, user, password):
    token_user, token_password = await asyncio.to_thread(new_session, host, user, password)
    reader, writer = await asyncio.open_connection(host, 5900)
    tasks = []
    heartbeat = None
    try:
        await websocket.send(await reader.readexactly(12))
        version = await asyncio.wait_for(websocket.recv(), 10)
        writer.write(version)
        await writer.drain()
        count = (await reader.readexactly(1))[0]
        types = await reader.readexactly(count)
        if 16 not in types:
            raise RuntimeError("BMC did not offer ATEN security")
        await websocket.send(bytes([count]) + types)
        choice = await asyncio.wait_for(websocket.recv(), 10)
        if choice != b"\x10":
            raise RuntimeError("Browser did not choose ATEN security")
        writer.write(choice)
        await writer.drain()
        await websocket.send(await reader.readexactly(24))
        # noVNC sends 48 placeholder bytes. Replace them before crossing to
        # the BMC so session credentials never leave the Pi.
        placeholder = await asyncio.wait_for(websocket.recv(), 10)
        if len(placeholder) != 48:
            raise RuntimeError("Malformed iKVM handshake")
        writer.write(padded(token_user) + padded(token_password) + b"\x01")
        await writer.drain()
        result = await reader.readexactly(4)
        if struct.unpack(">I", result)[0] != 0:
            raise RuntimeError("BMC rejected iKVM session")
        await websocket.send(result + await asyncio.wait_for(reader.read(4096), 5))
        # ATEN stops servicing input when the native viewer heartbeat is absent,
        # even while framebuffer updates keep arriving. Use absolute mouse mode
        # because noVNC sends absolute coordinates.
        writer.write(b"\x36\x00\x01")
        await writer.drain()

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
            while frame := await reader.read(65536):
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
        await writer.wait_closed()


async def main():
    host, user, password = configuration()
    admission = asyncio.Lock()
    active = None

    def process_request(connection, request):
        if request.path == "/bmc-video-ready":
            return connection.respond(HTTPStatus.OK, "BMC iKVM available")
        if request.path != "/bmc-vnc":
            return connection.respond(HTTPStatus.NOT_FOUND, "Not found")
        origin = request.headers.get("Origin", "")
        if urllib.parse.urlparse(origin).netloc != request.headers.get("Host", ""):
            return connection.respond(HTTPStatus.FORBIDDEN, "Origin mismatch")
        return None

    async def handler(websocket):
        nonlocal active
        current = asyncio.current_task()
        async with admission:
            if active is not None:
                active.cancel()
                await asyncio.gather(active, return_exceptions=True)
            active = current
        try:
            await bridge(websocket, host, user, password)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            # Never log token values or raw frames.
            print("iKVM connection ended:", type(error).__name__, flush=True)
        finally:
            if active is current:
                active = None

    async with serve(handler, "127.0.0.1", 8004, process_request=process_request,
                     subprotocols=["binary"], compression=None, max_size=1048576):
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
