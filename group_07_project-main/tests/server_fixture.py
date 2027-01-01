"""Reusable isolated HTTP server fixture for host-side API tests."""

import functools
import http.server
import json
import os
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path


PROJECT = Path(__file__).resolve().parents[1]
# What the netboot menu names as its HTTP server. Only text to the server, so not its own port,
# which is known only once it listens.
NETBOOT_HOST = "netboot.test:8000"


class QuietFileHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_args):
        pass


class ServerFixture:
    """Own a temporary kvm-web instance and a source HTTP server.

    The executable defaults to ``KVM_TEST_BINARY`` or ``build/kvm-web-test``.
    Tests can use the fixture as a context manager or call ``start``/``stop``
    directly. The test binary uses link wrappers for hardware calls and
    records shell commands to ``command_log``. kvm-web picks a free port
    itself (PORT=0) and writes it to ``port_file``; a restart asks for the
    same one again, so ``port`` and ``base`` stay valid.
    """

    def __init__(self, executable=None, enabled=True, extra_env=None):
        self.executable = executable or os.environ.get("KVM_TEST_BINARY") or str(PROJECT / "build" / "kvm-web-test")
        self.enabled = enabled
        self.extra_env = dict(extra_env or {})
        self.temp = None
        self.proc = None
        self.source_server = None
        self.source_thread = None
        self._log_file = None
        self.root = None
        self.work = None
        self.images = None
        self.remote = None
        self.command_log = None
        self.port = None
        self.port_file = None
        self.source_port = None
        self.base = None
        self.env = None
        self.preexec_fn = None  # run in the child before exec, e.g. to set resource limits

    def start(self):
        if self.temp is not None:
            raise RuntimeError("ServerFixture has already been started")
        try:
            self.temp = tempfile.TemporaryDirectory(prefix="pikvm-api-test-")
            self.root = Path(self.temp.name)
            self.images = self.root / "images"
            self.work = self.root / "work"
            self.remote = self.root / "remote"
            for directory in (self.images, self.work, self.remote):
                directory.mkdir()

            self.command_log = self.root / "commands.log"

            handler = functools.partial(QuietFileHandler, directory=str(self.remote))
            self.source_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
            self.source_port = self.source_server.server_address[1]
            self.source_thread = threading.Thread(target=self.source_server.serve_forever, daemon=True)
            self.source_thread.start()

            self.port_file = self.root / "kvm-web.port"
            env = os.environ.copy()
            # The server is a Linux service: probe PATH lookup (pinctrl auto-detection) must
            # not walk a Windows-inherited PATH. Each /mnt/c entry is a 9P round-trip into the
            # host that can stall for seconds in D-state, hanging startup past the readiness
            # deadline (ShadoHax/ie421fa26#399).
            env["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
            env.update({
                "PORT": "0",
                "KVM_PORT_FILE": str(self.port_file),
                "ENABLE": "1" if self.enabled else "0",
                "NETBOOT_ENABLED": "1" if self.enabled else "0",
                "NETBOOT_IMAGE_ROOT": str(self.images),
                "NETBOOT_RESCUE_ROOT": str(self.root / "rescue"),
                "NETBOOT_NFS_EXPORTS_FILE": str(self.root / "kvm-rescue.exports"),
                "NETBOOT_MENU_PATH": str(self.root / "http" / "boot" / "menu.ipxe"),
                "NETBOOT_HTTP_HOST": NETBOOT_HOST,
                "NETBOOT_MAX_IMAGE_BYTES": str(1024 * 1024),
                "KVM_TEST_COMMAND_LOG": str(self.command_log),
                "KVM_AUTH_DISABLED": "1",
                "KVM_SESSION_DIR": str(self.root / "sessions"),
                "KVM_AUDIT_PATH": str(self.root / "audit.jsonl"),
                "KVM_MONITOR_TOKEN_PATH": str(self.root / "run" / "monitor.token"),
                "KVM_ALERTS_PATH": str(self.root / "run" / "alerts.json"),
                # Keep the fixed production override path out of host-side tests:
                # this path is absent unless a test deliberately writes it.
                "KVM_GPIO_PINOUT_OVERRIDE": str(self.root / "etc-kvm" / "gpio_pinout.conf"),
            })
            env.update(self.extra_env)
            self.env = env
            self._start_process()
            return self
        except BaseException:
            self.stop()
            raise

    def _start_process(self):
        self._log_file = open(self.root / "kvm-web.log", "ab")
        try:
            self.proc = subprocess.Popen(
                [self.executable],
                cwd=self.work,
                env=self.env,
                stdout=self._log_file,
                stderr=subprocess.STDOUT,
                preexec_fn=self.preexec_fn,
            )
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if self.proc.poll() is not None:
                    raise RuntimeError(self._startup_error(f"kvm-web exited with {self.proc.returncode}"))
                if self.port is None:
                    try:
                        self.port = int(self.port_file.read_text())
                    except (OSError, ValueError):
                        time.sleep(0.05)
                        continue
                    self.base = f"http://127.0.0.1:{self.port}"
                    self.env["PORT"] = str(self.port)  # a restart takes the same port again
                try:
                    with urllib.request.urlopen(self.base + "/api/netboot", timeout=0.5) as response:
                        if response.status == 200:
                            return
                except urllib.error.HTTPError:
                    return  # it answered: with authentication on, without a session
                except (urllib.error.URLError, TimeoutError):
                    time.sleep(0.05)
            raise RuntimeError(self._startup_error("kvm-web did not become ready"))
        except BaseException:
            self._stop_process()
            raise

    def _startup_error(self, message):
        try:
            log = (self.root / "kvm-web.log").read_text(encoding="utf-8", errors="replace")
        except OSError:
            log = ""
        return f"{message}\n{kvm_log_excerpt(log)}"

    def _stop_process(self):
        if self.proc is not None:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=5)
            self.proc = None
        if self._log_file is not None:
            self._log_file.close()
            self._log_file = None

    def restart(self):
        if self.temp is None:
            raise RuntimeError("ServerFixture has not been started")
        self._stop_process()
        self._start_process()

    def stop(self):
        self._stop_process()
        if self.source_server is not None:
            self.source_server.shutdown()
            self.source_server.server_close()
            self.source_server = None
        if self.source_thread is not None:
            self.source_thread.join(timeout=5)
            self.source_thread = None
        if self.temp is not None:
            self.temp.cleanup()
            self.temp = None

    def request(self, path, method="GET", data=None, headers=None):
        if isinstance(data, dict):
            data = json.dumps(data).encode()
            headers = {**(headers or {}), "Content-Type": "application/json"}
        elif isinstance(data, str):
            data = data.encode()
        req = urllib.request.Request(self.base + path, data=data, headers=headers or {}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as response:
                return response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as response:
            return response.code, dict(response.headers), response.read()

    def __enter__(self):
        return self.start()

    def __exit__(self, exc_type, exc, tb):
        self.stop()


def kvm_log_excerpt(log):
    lines = log.splitlines()
    return "\n".join(lines[-30:])
