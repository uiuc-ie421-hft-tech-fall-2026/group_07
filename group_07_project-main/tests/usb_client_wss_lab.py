"""Exercise shipped disk clients through the Caddy WSS route in a local lab."""

import argparse
import asyncio
import hashlib
import json
import os
from http import HTTPStatus
from pathlib import Path
import re
import secrets
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import time

from websockets.asyncio.server import serve


ROOT = Path(__file__).resolve().parents[1]
REQUEST = struct.Struct("!II8sQI")
REPLY = struct.Struct("!II8s")


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


async def ask(connection, command, **fields):
    await connection.send(json.dumps({"cmd": command, **fields}))
    return json.loads(await connection.recv())


async def read_block(reader, writer, contents):
    writer.write(REQUEST.pack(0x25609513, 0, b"read-one", 512, 512))
    await writer.drain()
    reply = REPLY.unpack(await reader.readexactly(REPLY.size))
    require(reply == (0x67446698, 0, b"read-one"), f"NBD read failed: {reply}")
    require(await reader.readexactly(512) == contents[512:1024], "wrong NBD read data")


async def read_drive(reader, writer, contents):
    handshake = await reader.readexactly(152)
    require(handshake[:8] == b"NBDMAGIC", "incorrect NBD magic")
    require(struct.unpack_from("!Q", handshake, 16)[0] == len(contents),
            "incorrect NBD size")
    await read_block(reader, writer, contents)


def free_port(address):
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    with socket.socket(family) as listener:
        listener.bind((address, 0))
        return listener.getsockname()[1]


async def terminate(process):
    if process.returncode is None:
        process.kill()
    await process.wait()


async def exercise(directory, address, windows_admission):
    pending = asyncio.Queue()
    denied = asyncio.Event()
    tokens = [secrets.token_hex(24) for _ in range(2)]
    allowed = set(tokens)
    images = [directory / name for name in ("before.img", "after.img")]
    patterns = [bytes(range(256)) * 4, bytes(reversed(range(256))) * 4]
    for image, data in zip(images, patterns):
        image.write_bytes(data)
    digests = [sha256(image) for image in images]

    async def peer(connection):
        await pending.put(connection)
        await connection.wait_closed()

    def authorize(connection, request):
        require(request.path == "/hub/nbd-auth", "unexpected auth route")
        prefix, _, token = request.headers.get("Authorization", "").partition(" ")
        if prefix == "Bearer" and token in allowed:
            return connection.respond(HTTPStatus.OK, "")
        denied.set()
        return connection.respond(HTTPStatus.FORBIDDEN, "")

    def check_proxy(connection, request):
        require(request.path == "/ws/client", "unexpected WebSocket route")
        require(request.headers.get("X-KVM-NBD-Authorized") == "yes",
                "Caddy did not authorize the WebSocket")
        for name in ("X-KVM-Client-IP", "X-KVM-Hub-IP"):
            require(request.headers.get(name) == address, f"incorrect {name}")

    async with (
        serve(peer, "127.0.0.1", 0, process_request=authorize) as auth,
        serve(peer, "127.0.0.1", 0, process_request=check_proxy) as web,
    ):
        auth_port = auth.sockets[0].getsockname()[1]
        web_port = web.sockets[0].getsockname()[1]
        port = free_port(address)
        host = f"[{address}]" if ":" in address else address
        deployed = (ROOT / "config/Caddyfile").read_text(encoding="utf-8")
        route = re.search(r"(?ms)^\thandle /ws/client \{\n.*?^\t\}", deployed)
        require(route is not None, "Caddyfile has no /ws/client handler")
        route = route[0].replace("127.0.0.1:8003", f"127.0.0.1:{auth_port}")
        route = route.replace("127.0.0.1:8000", f"127.0.0.1:{web_port}")
        config = directory / "Caddyfile"
        storage = directory / "storage"
        config.write_text(
            "{\n admin off\n auto_https disable_redirects\n skip_install_trust\n"
            f' persist_config off\n default_sni {address}\n storage file_system "{storage.as_posix()}"\n'
            "}\n"
            f"https://{host}:{port} {{\n bind {host}\n tls internal\n{route}\n}}\n",
            encoding="utf-8",
        )
        env = {**os.environ, "XDG_DATA_HOME": str(directory / "data"),
               "XDG_CONFIG_HOME": str(directory / "config")}
        ca = storage / "pki/authorities/local/root.crt"
        caddy_log = directory / "caddy.log"
        client_log = directory / "client.log"
        with caddy_log.open("wb") as caddy_out, client_log.open("wb") as client_out:
            caddy = await asyncio.create_subprocess_exec(
                "caddy", "run", "--config", str(config), "--adapter", "caddyfile",
                stdout=caddy_out, stderr=asyncio.subprocess.STDOUT, env=env,
            )
            clients = []
            try:
                while not ca.is_file():
                    require(caddy.returncode is None, caddy_log.read_text())
                    await asyncio.sleep(0.05)
                # Caddy creates the root before issuing the site's certificate.
                # The downloaded client's initial TLS failure is terminal.
                trust = ssl.create_default_context(cafile=str(ca))
                while True:
                    try:
                        _, probe = await asyncio.open_connection(address, port, ssl=trust)
                    except OSError:
                        require(caddy.returncode is None, caddy_log.read_text())
                        await asyncio.sleep(0.05)
                    else:
                        probe.close()
                        await probe.wait_closed()
                        break

                async def start_client(index):
                    token_file = directory / f"token-{index}"
                    token_file.write_text(tokens[index], encoding="ascii")
                    if windows_admission:
                        executable = ROOT / "web/usb_client.exe"
                        drive_args = ["--mock-drives"]
                    else:
                        executable = ROOT / "web/usb_client"
                        drive_args = ["--drive", str(images[index])]
                    process = await asyncio.create_subprocess_exec(
                        str(executable),
                        "--server", f"wss://{host}:{port}/ws/client",
                        "--token-file", str(token_file),
                        "--ca-file", str(ca),
                        *drive_args,
                        stdout=client_out, stderr=asyncio.subprocess.STDOUT,
                    )
                    clients.append(process)
                    connection = await asyncio.wait_for(pending.get(), timeout=10)
                    offered = await ask(connection, "list")
                    require(offered["type"] == "drives", f"wrong offer reply: {offered}")
                    expected = [r"MOCK:\\USB0"] if windows_admission else [str(images[index])]
                    require([drive["path"] for drive in offered["data"]] == expected,
                            "unexpected offered paths")
                    return connection

                async def mount(connection, index):
                    reply = await ask(connection, "serve", path=str(images[index]))
                    require(reply == {"type": "ready"}, f"drive not ready: {reply}")
                    return await asyncio.open_connection(address, 10809)

                first = await start_client(0)
                if windows_admission:
                    # Listing alone never opens the client's NBD listeners.
                    allowed.remove(tokens[0])
                    await first.close()
                    await denied.wait()
                    print(f"{address}: Windows WSS admission, mock listing, "
                          "and revoked reconnect verified")
                    return

                stale = await ask(first, "serve", path=str(images[1]))
                require(stale["type"] == "error", "client accepted an unoffered image")
                reader, writer = await mount(first, 0)
                await read_drive(reader, writer, patterns[0])

                # A reconnect and an already-open data connection are
                # independent. Record both outcomes.
                allowed.remove(tokens[0])
                await first.close()
                await denied.wait()
                if reader.at_eof():
                    print(f"{address}: NBD closed after control disconnect")
                else:
                    await read_block(reader, writer, patterns[0])
                    print(f"{address}: existing NBD still readable after revoked reconnect")
                await terminate(clients[0])
                require(await reader.read() == b"", "NBD survived client exit")
                writer.close()
                await writer.wait_closed()

                second = await start_client(1)
                stale = await ask(second, "serve", path=str(images[0]))
                require(stale["type"] == "error", "stale path selected the replacement")
                reader, writer = await mount(second, 1)
                await read_drive(reader, writer, patterns[1])
                await second.send(json.dumps({"cmd": "stop"}))
                await (await second.ping())
                writer.write(REQUEST.pack(0x25609513, 2, b"unmount!", 0, 0))
                await writer.drain()
                require(await reader.read() == b"", "NBD did not disconnect on unmount")
                writer.close()
                await writer.wait_closed()
                reader, writer = await asyncio.open_connection(address, 10809)
                require(await reader.read() == b"", "unmounted drive still accepted a connection")
                writer.close()
                await writer.wait_closed()

                reader, writer = await mount(second, 1)
                await read_drive(reader, writer, patterns[1])
                started = time.monotonic()
                await terminate(clients[1])
                await second.wait_closed()
                require(await reader.read() == b"", "NBD survived client exit")
                kill_seconds = time.monotonic() - started
                writer.close()
                await writer.wait_closed()
                require([sha256(image) for image in images] == digests, "image modified")
                print(f"{address}: image SHA256 {', '.join(digests)}")
                print(f"{address}: NBD closed {kill_seconds:.3f}s after sending client kill")
            except (Exception, asyncio.CancelledError):
                print(caddy_log.read_text(errors="replace"))
                print(client_log.read_text(errors="replace"))
                raise
            finally:
                for client in clients:
                    await terminate(client)
                await terminate(caddy)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--windows-admission", action="store_true",
                        help="check WSS and mock listing only, without serving an image")
    args = parser.parse_args()
    if args.windows_admission:
        if sys.platform != "win32":
            raise SystemExit("--windows-admission requires Windows.")
    else:
        if sys.platform != "linux" or shutil.which("ip") is None:
            raise SystemExit("Run in a Linux network namespace with iproute2.")
        interfaces = json.loads(subprocess.check_output(["ip", "-j", "link", "show"],
                                                        text=True))
        up = [interface["ifname"] for interface in interfaces if "UP" in interface["flags"]]
        if up != ["lo"]:
            raise SystemExit("Run in a Linux network namespace with only loopback up.")
    if shutil.which("caddy") is None:
        raise SystemExit("Caddy is required.")
    print(f"Linux client SHA256: {sha256(ROOT / 'web/usb_client')}")
    print(f"Windows client SHA256: {sha256(ROOT / 'web/usb_client.exe')}")
    for address in ("127.0.0.1", "::1"):
        with tempfile.TemporaryDirectory(prefix="usb-client-wss-") as directory:
            await asyncio.wait_for(exercise(Path(directory), address, args.windows_admission),
                                   timeout=45)


if __name__ == "__main__":
    asyncio.run(main())
