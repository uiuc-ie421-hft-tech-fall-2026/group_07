"""Host-side tests for rescue-bench and rescue-bench-report: real shell, tiny phases, no target.

The functional tests run compressed workloads against real monotonic time. The CPU fixture
also controls the calendar timestamps to verify that calendar sampling does not set throughput.
The abort tests send real signals.
"""

import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "runtime/rescue-bench"
POSTER = SCRIPT.with_name("rescue-bench-report")


class BenchTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rescue-bench-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "runs").mkdir()
        self.config = self.root / "rescue.conf"
        self.config.write_text("NFS_SERVER=192.168.66.1\nTARGET_ID=target-01\n")
        self.spec = self.root / "bench.conf"
        self.env = os.environ.copy()
        self.env.update({"RESCUE_BENCH_TEST_MODE": "1",
                         "RESCUE_BENCH_TEST_CONFIG": str(self.config),
                         "RESCUE_BENCH_TEST_SPEC": str(self.spec),
                         "RESCUE_BENCH_TEST_RUNS": str(self.root / "runs"),
                         "RESCUE_BENCH_TEST_UPTIME": "/proc/uptime",
                         "RESCUE_BENCH_TEST_MEMINFO": "/proc/meminfo"})

    def write_spec(self, text):
        self.spec.write_text(text)

    def cpu_spec(self, settle=1, load=2, recovery=1, workers=2):
        return (f"WORKLOAD=cpu-burn/1\nPHASE=settle:{settle}\nPHASE=load:{load}\n"
                f"PHASE=recovery:{recovery}\nLOAD_KIND=cpu\nLOAD_WORKERS={workers}\n")

    def run_bench(self, timeout=30):
        return subprocess.run(["sh", str(SCRIPT)], env=self.env, text=True,
                              capture_output=True, timeout=timeout)

    def start_bench(self):
        return subprocess.Popen(["sh", str(SCRIPT)], env=self.env, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    # ---- spec validation: instant rejections, no phases run -----------------------------------

    def reject(self, spec_text, fragment):
        self.write_spec(spec_text)
        result = self.run_bench(timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(fragment, result.stderr)
        self.assertEqual(result.stdout, "")

    def test_rejects_unknown_phase_kind(self):
        self.reject("WORKLOAD=cpu-burn/1\nPHASE=spin:10\n", "unknown phase kind")

    def test_rejects_repeated_phase_kind(self):
        self.reject("WORKLOAD=cpu-burn/1\nPHASE=settle:10\nPHASE=settle:10\n", "repeated")

    def test_rejects_unversioned_workload_name(self):
        self.reject("WORKLOAD=cpu-burn\nPHASE=settle:10\n", "invalid workload name")

    def test_rejects_nonnumeric_duration(self):
        self.reject("WORKLOAD=cpu-burn/1\nPHASE=settle:soon\n", "not a positive integer")

    def test_rejects_load_without_load_kind(self):
        self.reject("WORKLOAD=cpu-burn/1\nPHASE=load:10\n", "LOAD_KIND")

    def test_rejects_bad_workers(self):
        self.reject("WORKLOAD=cpu-burn/1\nPHASE=load:10\nLOAD_KIND=cpu\nLOAD_WORKERS=0\n", "LOAD_WORKERS")

    def test_rejects_bad_memory_size(self):
        self.reject("WORKLOAD=mem-burn/1\nPHASE=load:10\nLOAD_KIND=memory\nLOAD_SIZE_MIB=8\n", "LOAD_SIZE_MIB")

    def test_rejects_memory_slices_under_one_mib(self):
        self.reject("WORKLOAD=mem-burn/1\nPHASE=load:10\nLOAD_KIND=memory\nLOAD_SIZE_MIB=64\nLOAD_WORKERS=128\n",
                    "1 MiB per worker")

    def test_rejects_config_identity_injection(self):
        self.config.write_text('TARGET_ID=bad"id\n')
        self.write_spec("WORKLOAD=cpu-burn/1\nPHASE=settle:10\n")
        result = self.run_bench(timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")

    # ---- functional runs ------------------------------------------------------------------------

    def test_cpu_run_completes_with_consistent_report(self):
        # Let the calendar advance a minute per sample while workers use real uptime.
        clock = self.root / "date"
        (self.root / "tick").write_text("1800000000\n")
        clock.write_text("""#!/bin/sh
if [ "$1" = '+%s' ]; then
    counter="${0%/*}/tick"
    read -r tick < "$counter"
    echo "$((tick + 60))" > "$counter"
    echo "$tick"
else
    command -p date "$@"
fi
""")
        clock.chmod(0o700)
        self.env["PATH"] = os.pathsep.join((str(self.root), self.env["PATH"]))
        self.write_spec(self.cpu_spec())
        result = self.run_bench()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["machine_id"], "target-01")
        self.assertEqual(report["runner"], "rescue-bench/1")
        self.assertEqual(report["workload"], "cpu-burn/1")
        self.assertEqual(report["outcome"], "completed")
        self.assertEqual(sorted(report["phases"]), ["load", "recovery", "settle"])
        for kind in ("settle", "recovery"):
            phase = report["phases"][kind]
            self.assertGreater(phase["end"], phase["start"])
            self.assertGreaterEqual(phase["monotonic"][1], phase["monotonic"][0])
            self.assertNotIn("work", phase)
        load = report["phases"]["load"]
        self.assertGreater(load["work"], 0)
        self.assertEqual(load["workers"], 2)
        self.assertEqual(load["load_kind"], "cpu")
        self.assertEqual(load["end"] - load["start"], 60)
        # Workers start and finish within the monotonic phase window. Their
        # elapsed integer seconds are clamped to one before the rate is rounded.
        elapsed_max = max(load["monotonic"][1] - load["monotonic"][0], 1)
        self.assertGreater(load["units_per_s"], 0)
        self.assertGreaterEqual(load["units_per_s"], load["work"] / elapsed_max - 0.00005)
        self.assertLessEqual(load["units_per_s"], load["work"])
        # Phase windows are sequential: the report is the timeline of what actually happened.
        self.assertLessEqual(report["phases"]["settle"]["end"], load["start"])
        self.assertLessEqual(load["end"], report["phases"]["recovery"]["start"])
        self.assertEqual(json.loads(result.stdout)["phases"]["load"]["start"],
                         int(load["start"]))  # integer epochs

    def test_memory_run_completes(self):
        self.write_spec("WORKLOAD=mem-burn/1\nPHASE=load:2\nLOAD_KIND=memory\n"
                        "LOAD_SIZE_MIB=64\nLOAD_WORKERS=2\n")
        result = self.run_bench(timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        load = json.loads(result.stdout)["phases"]["load"]
        self.assertEqual(load["load_kind"], "memory")
        self.assertEqual(load["size_mib"], 64)
        self.assertGreater(load["work"], 0)

    def test_memory_guard_refuses_when_ram_is_short(self):
        meminfo = self.root / "meminfo"
        meminfo.write_text("MemTotal:         1024000 kB\nMemAvailable:       64000 kB\n")
        self.env["RESCUE_BENCH_TEST_MEMINFO"] = str(meminfo)
        self.write_spec("WORKLOAD=mem-burn/1\nPHASE=load:2\nLOAD_KIND=memory\nLOAD_SIZE_MIB=64\n")
        result = self.run_bench(timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("memory load needs", result.stderr)

    def test_idle_run_has_no_load_keys(self):
        self.write_spec("WORKLOAD=idle/1\nPHASE=settle:1\n")
        result = self.run_bench(timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(sorted(report["phases"]), ["settle"])

    def test_workers_all_resolves_to_a_count(self):
        self.write_spec(self.cpu_spec(load=1, workers="all").replace("LOAD_WORKERS=all", "LOAD_WORKERS=all"))
        self.spec.write_text(self.cpu_spec(load=1).replace("LOAD_WORKERS=2", "LOAD_WORKERS=all"))
        result = self.run_bench(timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        workers = json.loads(result.stdout)["phases"]["load"]["workers"]
        self.assertGreaterEqual(workers, 1)
        self.assertLessEqual(workers, 128)

    # ---- aborts are honest ----------------------------------------------------------------------

    def test_sigterm_during_settle_aborts_with_partial_report(self):
        self.write_spec(self.cpu_spec(settle=30, load=1, recovery=1))
        log = self.root / "stderr.log"
        with open(log, "w") as stream:
            proc = subprocess.Popen(["sh", str(SCRIPT)], env=self.env, text=True,
                                    stdout=subprocess.PIPE, stderr=stream)
            # Never signal on a timer: wait until the runner is actually inside the settle
            # phase, or a loaded machine makes the signal land before it and the test
            # measures process startup rather than abort behavior.
            deadline = time.time() + 15
            while time.time() < deadline:
                if "settle phase" in log.read_text():
                    break
                time.sleep(0.1)
            else:
                proc.kill()
                self.fail("settle never started")
            proc.send_signal(signal.SIGTERM)
            out = proc.stdout.read()
            proc.wait(timeout=10)
        self.assertNotEqual(proc.returncode, 0)
        report = json.loads(out)
        self.assertEqual(report["outcome"], "aborted")
        # The settle phase was interrupted inside its window; load never started.
        self.assertIn("settle", report["phases"])
        self.assertTrue(report["phases"]["settle"].get("interrupted"))
        self.assertNotIn("load", report["phases"])

    def test_sigterm_during_load_stops_the_load_and_keeps_the_count(self):
        self.write_spec(self.cpu_spec(settle=1, load=30, recovery=1))
        proc = self.start_bench()
        # Wait until the load phase has actually started before signaling.
        deadline = time.time() + 10
        while time.time() < deadline:
            if any((self.root / "runs").glob("bench.*/load.flag")):
                break
            time.sleep(0.1)
        else:
            proc.kill()
            self.fail("load never started")
        # Let the workers accumulate measurable work before the signal: the flag appears
        # just before they spawn, and a loaded machine still owes them a first iteration.
        time.sleep(2)
        proc.send_signal(signal.SIGTERM)
        out, _ = proc.communicate(timeout=10)
        self.assertNotEqual(proc.returncode, 0)
        report = json.loads(out)
        self.assertEqual(report["outcome"], "aborted")
        load = report["phases"]["load"]
        self.assertTrue(load.get("interrupted"))
        # The load ran for a few seconds, not the nominal 30: the window is honest.
        self.assertLess(load["end"] - load["start"], 20)
        self.assertGreater(load["work"], 0)
        # Load cleanup: no worker debris survives the run directory cleanup.
        self.assertEqual(list((self.root / "runs").iterdir()), [])

    def test_abort_during_recovery_preserves_the_completed_load(self):
        # The measurement that matters is done by recovery time; aborting the tail of the
        # run must not lose it. Partial evidence is evidence.
        self.write_spec(self.cpu_spec(settle=1, load=2, recovery=30))
        log = self.root / "stderr.log"
        with open(log, "w") as stream:
            proc = subprocess.Popen(["sh", str(SCRIPT)], env=self.env, text=True,
                                    stdout=subprocess.PIPE, stderr=stream)
            deadline = time.time() + 15
            while time.time() < deadline:
                if "recovery phase" in log.read_text():
                    break
                time.sleep(0.1)
            else:
                proc.kill()
                self.fail("recovery never started")
            proc.send_signal(signal.SIGTERM)
            out = proc.stdout.read()
            proc.wait(timeout=10)
        self.assertNotEqual(proc.returncode, 0)
        report = json.loads(out)
        self.assertEqual(report["outcome"], "aborted")
        load = report["phases"]["load"]
        self.assertNotIn("interrupted", load)
        self.assertGreater(load["work"], 0)
        self.assertTrue(report["phases"]["recovery"].get("interrupted"))


class BenchReportTest(unittest.TestCase):
    """The poster: stdin/file input, shape rejection, and the exact request, with a fake openssl."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="bench-report-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = self.root / "rescue.conf"
        self.config.write_text("NFS_SERVER=192.168.66.1\n")
        self.token = self.root / "token"
        self.token.write_text("a" * 64 + "\n")
        self.ca = self.root / "ca.crt"
        self.ca.write_text("test CA")
        self.bin = self.root / "bin"
        self.bin.mkdir()
        openssl = self.bin / "openssl"
        openssl.write_text("#!/bin/sh\nprintf '%s\\n' \"$*\" > \"$REPORT_ARGS\"\n"
                           "cat > \"$REPORT_REQUEST\"\n"
                           "printf 'HTTP/1.1 %s test\\r\\nContent-Length: 0\\r\\n\\r\\n' \"$REPORT_STATUS\"\n")
        openssl.chmod(0o755)
        self.env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}",
                    "RESCUE_REPORT_TEST_MODE": "1", "RESCUE_REPORT_TEST_CONFIG": str(self.config),
                    "RESCUE_REPORT_TEST_TOKEN": str(self.token), "RESCUE_REPORT_TEST_CA": str(self.ca),
                    "REPORT_ARGS": str(self.root / "args"), "REPORT_REQUEST": str(self.root / "request"),
                    "REPORT_STATUS": "201 Created"}
        self.report = self.root / "report.json"
        self.report.write_text('{"machine_id":"target-01","runner":"rescue-bench/1","phases":{}}\n')

    def post(self, stdin=None, args=()):
        return subprocess.run(["sh", str(POSTER), *args], env=self.env, text=True,
                              input=stdin, capture_output=True, timeout=5)

    def test_posts_the_report_over_verified_https(self):
        result = self.post(args=[str(self.report)])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("accepted", result.stdout)
        args = (self.root / "args").read_text()
        self.assertIn("-verify_return_error", args)
        self.assertIn("-verify_ip 192.168.66.1", args)
        wire = (self.root / "request").read_bytes()
        self.assertTrue(wire.startswith(b"POST /api/experiment/report HTTP/1.1\r\n"), wire[:80])
        self.assertIn(b"Authorization: Bearer " + b"a" * 64 + b"\r\n", wire)
        self.assertIn(b'"machine_id":"target-01"', wire)

    def test_reads_stdin_when_no_file_is_given(self):
        result = self.post(stdin='{"machine_id":"target-01"}\n')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_rejects_non_json_input(self):
        self.report.write_text("not json\n")
        result = self.post(args=[str(self.report)])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not a JSON object", result.stderr)

    def test_rejects_oversized_input(self):
        self.report.write_text('{"pad":"' + "x" * 20000 + '"}\n')
        result = self.post(args=[str(self.report)])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("16384", result.stderr)

    def test_fails_closed_when_the_hub_refuses(self):
        self.env["REPORT_STATUS"] = "401 Unauthorized"
        result = self.post(args=[str(self.report)])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("refused", result.stderr)

    def test_the_boot_menus_hub_address_wins_over_the_stale_built_one(self):
        # The same menu-carried kvm_rescue_server that rescue-work uses for NFS also decides
        # where a measured bench report goes; otherwise a new lease would still post to the old one.
        cmdline = self.root / "cmdline"
        self.env["RESCUE_REPORT_TEST_CMDLINE"] = str(cmdline)
        cmdline.write_text("ip=dhcp kvm_rescue_server=192.168.66.9 quiet\n")
        result = self.post(args=[str(self.report)])
        self.assertEqual(result.returncode, 0, result.stderr)
        args = (self.root / "args").read_text()
        self.assertIn("-verify_ip 192.168.66.9", args)
        self.assertIn("-connect 192.168.66.9:443", args)
        self.assertIn(b"Host: 192.168.66.9\r\n", (self.root / "request").read_bytes())

        cmdline.write_text("ip=dhcp kvm_rescue_server=192.168.66.9;reboot kvm_rescue_server=01.2.3.4\n")
        result = self.post(args=[str(self.report)])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("-verify_ip 192.168.66.1", (self.root / "args").read_text())

    def test_rejects_a_bad_token_file(self):
        self.token.write_text("too-short\n")
        result = self.post(args=[str(self.report)])
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
