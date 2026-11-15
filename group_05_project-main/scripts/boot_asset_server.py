#!/usr/bin/env python3
"""Serve only iPXE boot assets on the isolated target network."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import os
from pathlib import Path
import re
import stat
import sys


def load_config(path):
    values = {}
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ValueError("invalid netboot configuration")
        key, value = line.split("=", 1)
        if key in values:
            raise ValueError(f"duplicate {key}")
        values[key] = value.strip().strip('"\'')
    if values.get("ENABLE") != "1":
        return None
    host, port = values["NETBOOT_HTTP_HOST"].rsplit(":", 1)
    address = ipaddress.IPv4Interface(values["ADDR"])
    if ipaddress.IPv4Address(host) != address.ip or not port.isascii() or not port.isdecimal() or not 1 <= int(port) <= 65535:
        raise ValueError("NETBOOT_HTTP_HOST must use ADDR and a valid port")
    root = Path(values["NETBOOT_IMAGE_ROOT"])
    menu = Path(values["NETBOOT_MENU_PATH"])
    rescue = Path(values.get("NETBOOT_RESCUE_ROOT", "/var/lib/kvm/rescue/alpine"))
    if (not root.is_absolute() or not menu.is_absolute() or not rescue.is_absolute() or
            root.is_symlink() or menu.is_symlink() or rescue.is_symlink()):
        raise ValueError("boot asset paths must be absolute and must not be symlinks")
    return host, int(port), root, menu, rescue


def open_rescue_file(root, segments):
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        for segment in segments[:-1]:
            child = os.open(segment, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                            dir_fd=directory)
            os.close(directory)
            directory = child
        return os.open(segments[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=directory)
    finally:
        os.close(directory)


def make_handler(image_root, menu_path, rescue_root=None):
    class BootAssets(BaseHTTPRequestHandler):
        def do_GET(self):
            self.serve_asset(False)

        def do_HEAD(self):
            self.serve_asset(True)

        def serve_asset(self, head_only):
            if self.path == "/boot/menu.ipxe":
                path = menu_path
                content_type = "text/plain; charset=utf-8"
            elif self.path.startswith("/boot-images/"):
                name = self.path[len("/boot-images/"):]
                if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,179}", name)
                        or ".." in name):
                    self.send_error(404)
                    return
                path = image_root / name
                content_type = "application/octet-stream"
            elif rescue_root is not None and self.path.startswith("/rescue/alpine/"):
                relative = self.path[len("/rescue/alpine/"):]
                segments = relative.split("/")
                if (len(relative) > 512 or not segments or
                        any(not re.fullmatch(r"[A-Za-z0-9._+~-]+", segment) or segment in (".", "..")
                            for segment in segments)):
                    self.send_error(404)
                    return
                path = rescue_root / relative
                content_type = "text/plain; charset=utf-8" if relative.endswith(".ipxe") else "application/octet-stream"
            else:
                self.send_error(404)
                return
            try:
                fd = (open_rescue_file(rescue_root, segments) if rescue_root is not None and
                      self.path.startswith("/rescue/alpine/") else
                      os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC))
                metadata = os.fstat(fd)
                if not stat.S_ISREG(metadata.st_mode):
                    os.close(fd)
                    self.send_error(404)
                    return
            except OSError:
                self.send_error(404)
                return

            with os.fdopen(fd, "rb") as stream:
                size = metadata.st_size
                first, last = 0, size - 1
                range_header = self.headers.get("Range")
                if range_header:
                    match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header)
                    if not match or not (match[1] or match[2]) or size == 0:
                        self.range_error(size)
                        return
                    if match[1]:
                        first = int(match[1])
                        last = min(int(match[2]), size - 1) if match[2] else size - 1
                    else:
                        first = max(0, size - int(match[2]))
                    if first >= size or first > last:
                        self.range_error(size)
                        return
                length = last - first + 1 if size else 0
                self.send_response(206 if range_header else 200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(length))
                self.send_header("Accept-Ranges", "bytes")
                if range_header:
                    self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
                self.send_header("Cache-Control", "no-store" if path == menu_path else "public, max-age=3600")
                self.end_headers()
                if head_only:
                    return
                stream.seek(first)
                remaining = length
                while remaining:
                    chunk = stream.read(min(256 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)

        def range_error(self, size):
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.end_headers()

    return BootAssets


def main():
    config = load_config(os.environ.get("NETBOOT_CONFIG_FILE", "/etc/pikvm/netboot.conf"))
    if config is None:
        print("Boot asset server disabled")
        return 0
    host, port, root, menu, rescue = config
    with ThreadingHTTPServer((host, port), make_handler(root, menu, rescue)) as server:
        print(f"Serving boot assets on {host}:{port}", flush=True)
        server.serve_forever()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyError, ValueError, OSError) as error:
        print(f"Boot asset server: {error}", file=sys.stderr)
        sys.exit(1)
