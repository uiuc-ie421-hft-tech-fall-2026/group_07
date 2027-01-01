"""Unit tests for opt-in Prometheus node_exporter polling (services/kvm-hub/node_metrics.py)."""

import http.server
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "kvm-mcp"))
sys.path.insert(0, str(ROOT / "services" / "kvm-hub"))

import fleet  # noqa: E402
import node_metrics  # noqa: E402
import targets  # noqa: E402

SAMPLE_1 = """\
# HELP node_cpu_seconds_total Seconds the CPUs spent in each mode.
# TYPE node_cpu_seconds_total counter
node_cpu_seconds_total{cpu="0",mode="idle"} 800.0
node_cpu_seconds_total{cpu="0",mode="user"} 150.0
node_cpu_seconds_total{cpu="0",mode="system"} 50.0
node_memory_MemTotal_bytes 6.8719476736e+10
node_memory_MemAvailable_bytes 5.1539607552e+10
node_filesystem_size_bytes{device="rootfs",fstype="rootfs",mountpoint="/"} 1000
node_filesystem_avail_bytes{device="rootfs",fstype="rootfs",mountpoint="/"} 500
node_filesystem_size_bytes{device="tmpfs",fstype="tmpfs",mountpoint="/"} 2000
node_filesystem_avail_bytes{device="tmpfs",fstype="tmpfs",mountpoint="/"} 1000
node_filesystem_size_bytes{device="/dev/sda1",fstype="ext4",mountpoint="/"} 500000000000
node_filesystem_avail_bytes{device="/dev/sda1",fstype="ext4",mountpoint="/"} 400000000000
node_filesystem_size_bytes{device="/dev/sdb1",fstype="ext4",mountpoint="/data"} 900000000000
node_filesystem_avail_bytes{device="/dev/sdb1",fstype="ext4",mountpoint="/data"} 100000000000
node_os_info{id="debian",name="Debian GNU/Linux",pretty_name="Debian GNU/Linux 12 \\"bookworm\\"",version_id="12"} 1
node_uname_info{release="6.1.0-18-amd64",sysname="Linux"} 1
node_time_seconds 1800000000
node_boot_time_seconds 1799909880
node_bogus_nan_metric NaN
node_memory_MemTotal_bytes_ignored 999
"""

SAMPLE_2 = """\
node_cpu_seconds_total{cpu="0",mode="idle"} 875.0
node_cpu_seconds_total{cpu="0",mode="user"} 170.0
node_cpu_seconds_total{cpu="0",mode="system"} 55.0
node_memory_MemTotal_bytes 68719476736
node_memory_MemAvailable_bytes 34359738368
node_filesystem_size_bytes{device="/dev/sda1",fstype="ext4",mountpoint="/"} 500000000000
node_filesystem_avail_bytes{device="/dev/sda1",fstype="ext4",mountpoint="/"} 350000000000
node_os_info{id="ubuntu",name="Ubuntu",version_id="24.04"} 1
node_boot_time_seconds 1799909880
"""


class FakeClock:
    def __init__(self, now=1800000000.0):
        self.now = float(now)

    def __call__(self):
        return self.now


class FakeHub:
    def __init__(self, target_map, hub_cfg=None):
        self.targets = target_map
        self.config = {"hub": hub_cfg or {}}
        self.detections = {}
        self.drivers = {}

    def call(self, tool, args, caller=None):
        raise RuntimeError("unused")


class MetricsUrlValidationTest(unittest.TestCase):
    def test_valid_urls_and_default_path(self):
        self.assertEqual(targets.parse_metrics_url(""), "")
        self.assertEqual(targets.parse_metrics_url("   "), "")
        self.assertEqual(
            targets.parse_metrics_url("http://192.0.2.10:9100"),
            "http://192.0.2.10:9100/metrics",
        )
        self.assertEqual(
            targets.parse_metrics_url("https://[fd00::10]:9100/node/metrics"),
            "https://[fd00::10]:9100/node/metrics",
        )

    def test_rejects_unsafe_or_malformed_urls(self):
        bad = [
            "ftp://192.0.2.10:9100/metrics",
            "http://user:pass@192.0.2.10:9100/metrics",
            "http://192.0.2.10:9100/metrics?target=other",
            "http://192.0.2.10:9100/metrics#frag",
            "http://192.0.2.10:99999/metrics",
            "http://192.0.2.10:9100/metrics\nX-Injected: 1",
            "http://bad..host:9100/metrics",
            "http://192.0.2.10:9100/metrics extra",
        ]
        for url in bad:
            with self.subTest(url=url):
                with self.assertRaises(targets.ConfigError):
                    targets.parse_metrics_url(url)

    def test_make_target_includes_metrics_url(self):
        t = targets.make_target(
            "x9-lab",
            {"host": "192.0.2.1", "user": "ADMIN", "password": "pw", "metrics_url": "http://192.0.2.10:9100/metrics"},
        )
        self.assertEqual(t["metrics_url"], "http://192.0.2.10:9100/metrics")
        t_empty = targets.make_target("x10", {"host": "192.0.2.2", "user": "ADMIN", "password": "pw"})
        self.assertEqual(t_empty["metrics_url"], "")


class ParseAndExtractTest(unittest.TestCase):
    def test_first_sample_parses_metrics_and_leaves_cpu_pending(self):
        parsed = node_metrics.parse_exposition(SAMPLE_1)
        sample, cpu_state = node_metrics.extract_sample(parsed, prev_cpu=None, now_s=1800000000.0)
        self.assertIsNone(sample["cpu"])
        self.assertEqual(cpu_state, {"total": 1000.0, "idle": 800.0})
        self.assertEqual(
            sample["memory"],
            {"used_bytes": 17179869184, "total_bytes": 68719476736},
        )
        self.assertEqual(
            sample["storage"],
            {"used_bytes": 100000000000, "total_bytes": 500000000000, "mountpoint": "/"},
        )
        self.assertEqual(sample["os_name"], 'Debian GNU/Linux 12 "bookworm"')
        self.assertEqual(sample["uptime_s"], 90120)

    def test_second_sample_computes_cpu_delta_and_fallbacks(self):
        _, prev = node_metrics.extract_sample(node_metrics.parse_exposition(SAMPLE_1), now_s=1800000000.0)
        sample, next_cpu = node_metrics.extract_sample(
            node_metrics.parse_exposition(SAMPLE_2),
            prev_cpu=prev,
            now_s=1800000030.0,
        )
        # Delta total = 100, delta idle = 75 -> 25.0% busy.
        self.assertEqual(sample["cpu"], {"percent": 25.0})
        self.assertEqual(next_cpu, {"total": 1100.0, "idle": 875.0})
        self.assertEqual(sample["os_name"], "Ubuntu 24.04")
        # Falls back to now_s - boot_time when node_time_seconds is omitted.
        self.assertEqual(sample["uptime_s"], 90150)

    def test_cpu_counter_reset_and_uname_fallback_and_non_finite(self):
        reset_text = """\
node_cpu_seconds_total{cpu="0",mode="idle"} 40.0
node_cpu_seconds_total{cpu="0",mode="user"} 10.0
node_memory_MemTotal_bytes +Inf
node_memory_MemAvailable_bytes 10
node_uname_info{release="6.8.0",sysname="Linux"} 1
"""
        sample, next_cpu = node_metrics.extract_sample(
            node_metrics.parse_exposition(reset_text),
            prev_cpu={"total": 1000.0, "idle": 800.0},
            now_s=1800000000.0,
        )
        self.assertIsNone(sample["cpu"])
        self.assertEqual(next_cpu, {"total": 50.0, "idle": 40.0})
        self.assertIsNone(sample["memory"])
        self.assertIsNone(sample["storage"])
        self.assertEqual(sample["os_name"], "Linux 6.8.0")
        self.assertIsNone(sample["uptime_s"])

    def test_hostile_lines_parse_in_linear_time(self):
        # In a subprocess: a backtracking match holds the GIL, so no in-process timeout can stop it.
        code = """
import sys; sys.path.insert(0, sys.argv[1]); import node_metrics
b, n = chr(92), 200000
for line in ('x{a="' + b * n, 'x{' + b * n, 'x{a="' + '}' * n, 'x{' + 'a' * n + '} 1',
             'x{' + 'a="' * n + '} 1', 'x{' + 'a="' + (b + '"') * n + '} 1', 'x{' + '"' * n,
             'x{a="b"' + ' ' * n, 'x' * n, 'x ' + ' ' * n + 'y z w', 'node_time_seconds{' + 'a ' * n + '} 1'):
    node_metrics.parse_exposition(line)
node_metrics.parse_exposition(('x{a="' + b * 40 + chr(10)) * 20000)
"""
        hub = str(Path(node_metrics.__file__).resolve().parent)
        try:
            done = subprocess.run([sys.executable, "-c", code, hub], capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired:
            self.fail("parse_exposition did not finish in 30 s")
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_labels_holding_braces_quotes_and_escapes_parse(self):
        line = r'node_os_info{pretty_name="Linux {LTS} \"x\" a\\b",name="}",version_id="1",} 1'
        self.assertEqual(node_metrics.parse_exposition(line)["node_os_info"],
                         [({"pretty_name": 'Linux {LTS} "x" a\\b', "name": "}", "version_id": "1"}, 1.0)])


class FetchSecurityTest(unittest.TestCase):
    def test_refuses_redirect_and_oversized_response(self):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "http://127.0.0.1/secret")
                    self.end_headers()
                    return
                if self.path == "/huge":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"x" * 2048)
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(SAMPLE_1.encode("utf-8"))

            def log_message(self, fmt, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            body = node_metrics.fetch_metrics(f"http://127.0.0.1:{port}/metrics", timeout_s=3)
            self.assertIn("node_memory_MemTotal_bytes", body)
            with self.assertRaisesRegex(node_metrics.MetricsError, "redirect refused"):
                node_metrics.fetch_metrics(f"http://127.0.0.1:{port}/redirect", timeout_s=3)
            with self.assertRaisesRegex(node_metrics.MetricsError, "size limit"):
                node_metrics.fetch_metrics(f"http://127.0.0.1:{port}/huge", timeout_s=3, max_bytes=1024)
        finally:
            server.shutdown()
            server.server_close()


class PollerAndFleetTest(unittest.TestCase):
    def test_stale_expiry_error_preservation_and_fleet_merge(self):
        clock = FakeClock(1800000000.0)
        payloads = [SAMPLE_1, SAMPLE_2]

        def fetcher(url):
            if not payloads:
                raise TimeoutError("timed out")
            return payloads.pop(0)

        hub = FakeHub(
            {
                "x9-lab": {"name": "x9-lab", "host": "192.0.2.1", "access": "read", "metrics_url": "http://192.0.2.10:9100/metrics"},
                "x10": {"name": "x10", "host": "192.0.2.2", "access": "control", "metrics_url": ""},
            },
            hub_cfg={"metrics_seconds": "30", "metrics_timeout_s": "5"},
        )
        poller = node_metrics.NodeMetrics(hub, fetcher=fetcher, clock=clock)
        self.assertEqual(poller.configured_targets(), {"x9-lab": "http://192.0.2.10:9100/metrics"})
        self.assertIsNone(poller.snapshot("x10"))
        self.assertTrue(poller.snapshot("x9-lab")["usage"]["stale"])

        poller.poll_one("x9-lab")
        snap1 = poller.snapshot("x9-lab")
        self.assertFalse(snap1["usage"]["stale"])
        self.assertNotIn("cpu", snap1["usage"])

        clock.now += 30.0
        poller.poll_one("x9-lab")
        snap2 = poller.snapshot("x9-lab")
        self.assertEqual(snap2["usage"]["cpu"], {"percent": 25.0})
        self.assertEqual(snap2["os_name"], "Ubuntu 24.04")
        self.assertFalse(snap2["usage"]["stale"])

        # Advance past stale_after_s (90 s) -> marked stale even without error.
        clock.now += 120.0
        self.assertTrue(poller.snapshot("x9-lab")["usage"]["stale"])

        # Scrape failure preserves last-good metrics while flagging stale + sanitized error.
        poller.poll_one("x9-lab")
        snap_err = poller.snapshot("x9-lab")
        self.assertTrue(snap_err["usage"]["stale"])
        self.assertEqual(snap_err["usage"]["error"], "timed out")
        self.assertEqual(snap_err["usage"]["cpu"], {"percent": 25.0})

        # Fleet.servers() merges node_metrics only for configured servers.
        with mock.patch.object(node_metrics, "NodeMetrics", return_value=poller):
            fl = fleet.Fleet(hub, agents=None, state_dir=ROOT / "build" / "test-node-metrics-unused", clock=clock)
        servers = {s["name"]: s for s in fl.servers()}
        self.assertEqual(servers["x9-lab"]["os_name"], "Ubuntu 24.04")
        self.assertEqual(servers["x9-lab"]["usage"]["cpu"], {"percent": 25.0})
        self.assertNotIn("usage", servers["x10"])
        self.assertNotIn("os_name", servers["x10"])
        fl.stop()


if __name__ == "__main__":
    unittest.main()
