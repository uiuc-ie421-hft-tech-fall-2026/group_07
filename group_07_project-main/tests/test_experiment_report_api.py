"""Experiment bench report ingestion: auth chain, transport validation, normalization, storage.

Mirrors test_inventory_api.py: the endpoint is the untrusted-input boundary for reports posted
by bench-booted machines, so the tests are about what never gets through.
"""

import json
from pathlib import Path
import re
import resource
import signal
import tempfile
import unittest

from server_fixture import ServerFixture


ROOT = Path(__file__).resolve().parents[1]


def report(**overrides):
    payload = {"machine_id": "target-01", "runner": "rescue-bench/1", "workload": "cpu-burn/1",
               "outcome": "completed", "finished_at": "2026-12-19T12:20:00Z",
               "phases": {
                   "settle": {"start": 1000, "end": 1300, "monotonic": [10, 310]},
                   "load": {"start": 1300, "end": 1900, "monotonic": [310, 910],
                            "work": 12345, "units_per_s": 20.6, "workers": 32, "load_kind": "cpu"},
                   "recovery": {"start": 1900, "end": 2200, "monotonic": [910, 1210]}}}
    payload.update(overrides)
    return payload


class ExperimentReportApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.token = root / "boot_token"
        self.token.write_text("a" * 64 + "\n")
        self.token.chmod(0o600)
        netboot = root / "netboot.conf"
        netboot.write_text("ADDR=192.168.66.1/24\n")
        self.store = root / "reports.jsonl"
        self.server = ServerFixture(extra_env={"KVM_BOOT_TOKEN_PATH": str(self.token),
                                               "KVM_BOOT_NETBOOT_CONFIG": str(netboot),
                                               "KVM_EXPERIMENT_REPORTS_PATH": str(self.store)}).start()
        self.addCleanup(self.server.stop)
        self.headers = {"X-KVM-Boot-IP": "192.168.66.50", "Authorization": "Bearer " + "a" * 64}

    def post(self, payload, headers=None):
        return self.server.request("/api/experiment/report", "POST", payload,
                                   headers if headers is not None else self.headers)

    def records(self):
        if not self.store.exists():
            return []
        return [json.loads(line) for line in self.store.read_text().splitlines() if line.strip()]

    def test_auth_chain_matches_the_inventory_report_contract(self):
        payload = report()
        self.assertEqual(self.server.request("/api/experiment/report", "GET", headers=self.headers)[0], 405)
        self.assertEqual(self.server.request("/api/experiment/report", "POST", payload,
                                             {"X-KVM-Boot-IP": "192.168.66.50"})[0], 401)
        self.assertEqual(self.post(payload, {**self.headers, "X-KVM-Boot-IP": "203.0.113.5"})[0], 401)
        self.assertEqual(self.post(payload, {**self.headers, "Authorization": "Bearer " + "b" * 64})[0], 401)
        self.assertEqual(self.post(payload, {"Authorization": "Bearer " + "a" * 64})[0], 401)
        self.assertEqual(self.post(payload)[0], 201)
        self.token.chmod(0o644)
        self.assertEqual(self.post(payload)[0], 401)

    def test_caddy_mirrors_the_inventory_boot_report_route(self):
        """The HTTPS entrypoint must reach kvm-web without a browser session and with a trusted client address."""
        caddy = (ROOT / "config" / "Caddyfile").read_text()
        for route in ("/api/inventory/report", "/api/experiment/report"):
            with self.subTest(route=route):
                match = re.search(rf"(?ms)^\thandle {re.escape(route)} \{{\n(.*?)^\t\}}", caddy)
                self.assertIsNotNone(match, f"{route} has no unauthenticated Caddy handle")
                block = match.group(1)
                self.assertIn("reverse_proxy 127.0.0.1:8000", block)
                self.assertIn("header_up X-KVM-Boot-IP {remote_host}", block)
                self.assertNotIn("forward_auth", block)

    def test_activation_creates_the_default_report_store_directory(self):
        """The default JSONL path must exist on an upgraded hub, not only in tests with an override."""
        source = (ROOT / "src" / "experiment_report.cpp").read_text()
        match = re.search(r'"(/var/lib/kvm/[^"]+/reports\.jsonl)"', source)
        self.assertIsNotNone(match, "experiment_report.cpp has no bounded default store path")
        directory = str(Path(match.group(1)).parent).replace("\\", "/")
        declared = set()
        for line in (ROOT / "system" / "tmpfiles.d" / "kvm.conf").read_text().splitlines():
            fields = line.split()
            if len(fields) >= 2 and fields[0] in ("d", "D"):
                declared.add(fields[1].rstrip("/"))
        self.assertIn(directory, declared)

    def test_rescue_bench_helpers_keep_linux_line_endings(self):
        """Extensionless POSIX shell helpers must stay LF-only when WSL runs them from this checkout."""
        for name in ("rescue-bench", "rescue-bench-report"):
            with self.subTest(helper=name):
                data = (ROOT / "images/alpine-rescue/runtime" / name).read_bytes()
                self.assertNotIn(b"\r\n", data)

    def test_rate_limit_applies_per_endpoint(self):
        for _ in range(10):
            self.assertEqual(self.post(report())[0], 201)
        self.assertEqual(self.post(report())[0], 429)

    def test_valid_report_is_normalized_and_stored(self):
        payload = report()
        payload["unexpected_top_level"] = "dropped"
        payload["phases"]["load"]["future_field"] = "also dropped"
        status, _, body = self.post(payload)
        self.assertEqual(status, 201)
        stored = self.records()
        self.assertEqual(len(stored), 1)
        record = stored[0]
        self.assertEqual(record["machine_id"], "target-01")
        self.assertEqual(record["workload"], "cpu-burn/1")
        self.assertEqual(record["recorded_by"], "rescue_boot")
        self.assertIn("recorded_at", record)
        self.assertNotIn("unexpected_top_level", record)
        load = record["phases"]["load"]
        self.assertEqual(load["work"], 12345)
        self.assertEqual(load["units_per_s"], 20.6)
        self.assertEqual(load["workers"], 32)
        self.assertEqual(load["load_kind"], "cpu")
        self.assertNotIn("future_field", load)
        echoed = json.loads(body)
        self.assertEqual(echoed["phases"]["settle"]["start"], 1000)

    def test_a_failed_or_interrupted_write_does_not_lose_the_next_report(self):
        self.server.preexec_fn = lambda: signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
        self.server.restart()
        self.store.write_text('{"machine_id": "cut sh')  # a crash left half a line

        def limit_file_size(size):
            resource.prlimit(self.server.proc.pid, resource.RLIMIT_FSIZE, (size, resource.RLIM_INFINITY))

        def stored():
            return [json.loads(line)["machine_id"] for line in self.store.read_text().splitlines()[1:]]

        self.assertEqual(self.post(report(machine_id="target-01"))[0], 201)
        before = self.store.read_bytes()
        limit_file_size(len(before) + 100)  # the volume fills part way through the next report
        self.assertEqual(self.post(report(machine_id="target-02"))[0], 503)
        self.assertEqual(self.store.read_bytes(), before)
        limit_file_size(resource.RLIM_INFINITY)
        self.assertEqual(self.post(report(machine_id="target-03"))[0], 201)
        self.assertEqual(stored(), ["target-01", "target-03"])

    def reject(self, payload, status=400):
        self.assertEqual(self.post(payload)[0], status)
        self.assertEqual(self.records(), [])

    def test_rejects_unversioned_workload(self):
        self.reject(report(workload="cpu-burn"))

    def test_rejects_outcome_invalid_from_the_wire(self):
        # invalid is the hub's own judgment about a run, never a reporter's claim.
        self.reject(report(outcome="invalid"))

    def test_rejects_inverted_window(self):
        payload = report()
        payload["phases"]["load"] = {"start": 1900, "end": 1300}
        self.reject(payload)

    def test_rejects_overlong_phase(self):
        payload = report()
        payload["phases"]["load"] = {"start": 1000, "end": 1000 + 5 * 3600}
        self.reject(payload)

    def test_rejects_unknown_phase_kind(self):
        payload = report()
        payload["phases"]["spin"] = {"start": 1, "end": 2}
        self.reject(payload)

    def test_rejects_duplicate_phase_kind(self):
        # Raw JSON can carry a key twice; validation must reject the duplicate rather
        # than guess which member is real. Posted raw because Python's json would
        # silently collapse the duplicate before it reached the wire.
        raw = json.dumps(report()).replace('"recovery":', '"settle":')
        status = self.server.request("/api/experiment/report", "POST", raw, self.headers)[0]
        self.assertEqual(status, 400)
        self.assertEqual(self.records(), [])

    def test_rejects_bad_load_kind(self):
        payload = report()
        payload["phases"]["load"]["load_kind"] = "gpu"
        self.reject(payload)

    def test_rejects_interrupted_false_as_noise(self):
        payload = report()
        payload["phases"]["load"]["interrupted"] = False
        self.reject(payload)

    def test_accepts_interrupted_aborted_run(self):
        payload = report(outcome="aborted")
        del payload["phases"]["recovery"]
        payload["phases"]["load"]["interrupted"] = True
        status, _, _ = self.post(payload)
        self.assertEqual(status, 201)
        record = self.records()[0]
        self.assertEqual(record["outcome"], "aborted")
        self.assertNotIn("recovery", record["phases"])
        self.assertTrue(record["phases"]["load"]["interrupted"])

    def test_rejects_bad_machine_id(self):
        self.reject(report(machine_id='bad"machine'))

    def test_rejects_oversized_body(self):
        status = self.server.request("/api/experiment/report", "POST",
                                     report(machine_id="target-01", runner="x" * 20000),
                                     self.headers)[0]
        self.assertIn(status, (400, 413))

    def test_missing_runner_or_finished_at_rejected(self):
        payload = report()
        del payload["runner"]
        self.reject(payload)
        payload = report()
        del payload["finished_at"]
        self.reject(payload)

    def test_a_real_rescue_bench_report_is_accepted(self):
        # Cross-layer guard: the runner's actual output shape against the actual endpoint,
        # so a drift on either side fails loudly instead of corrupting the experiment store.
        # Costs a few real seconds: the runner's phases are seconds-granular.
        import os
        import subprocess
        script = Path(__file__).resolve().parents[1] / "images/alpine-rescue/runtime/rescue-bench"
        root = Path(self.temp.name) / "bench"
        (root / "runs").mkdir(parents=True)
        (root / "rescue.conf").write_text("NFS_SERVER=192.168.66.1\nTARGET_ID=target-01\n")
        (root / "bench.conf").write_text("WORKLOAD=cpu-burn/1\nPHASE=settle:1\nPHASE=load:2\n"
                                        "PHASE=recovery:1\nLOAD_KIND=cpu\nLOAD_WORKERS=2\n")
        env = {**os.environ, "RESCUE_BENCH_TEST_MODE": "1",
               "RESCUE_BENCH_TEST_CONFIG": str(root / "rescue.conf"),
               "RESCUE_BENCH_TEST_SPEC": str(root / "bench.conf"),
               "RESCUE_BENCH_TEST_RUNS": str(root / "runs"),
               "RESCUE_BENCH_TEST_UPTIME": "/proc/uptime",
               "RESCUE_BENCH_TEST_MEMINFO": "/proc/meminfo"}
        run = subprocess.run(["sh", str(script)], env=env, text=True, capture_output=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        status, _, _ = self.server.request("/api/experiment/report", "POST", run.stdout, self.headers)
        self.assertEqual(status, 201)
        stored = self.records()
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["workload"], "cpu-burn/1")
        self.assertEqual(stored[0]["outcome"], "completed")
        self.assertGreater(stored[0]["phases"]["load"]["work"], 0)
        self.assertEqual(stored[0]["phases"]["load"]["load_kind"], "cpu")


if __name__ == "__main__":
    unittest.main()
