"""evaluation/fault_run.py: the T12 run end to end against the real hub API, the fake X9 and a
stand-in for the person who approves; plus hand-timed records and merged scoring."""

import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evaluation"))
sys.path.insert(0, str(ROOT / "services/kvm-mcp"))
sys.path.insert(0, str(ROOT / "services/kvm-hub"))

import fault_run  # noqa: E402
import recovery  # noqa: E402
import targets  # noqa: E402
from test_hub_gateway import GatewayCase  # noqa: E402


class HungOsRunTest(GatewayCase):
    def setUp(self):
        super().setUp()
        config = self.temp / "targets.ini"
        config.write_text(config.read_text() + "os_check = ssh:127.0.0.1\nrecovery_timeout = 120\n")
        self.service.hub.targets = targets.load(str(config))["targets"]
        self.service.agents.config.update({"ACCESS": "control"})
        self.now = [time.time()]
        self.healthy = True
        self.service.recovery = recovery.HungHostRecovery(
            self.service.hub, self.service.agents, self.temp / "agent", checker=self.check,
            clock=lambda: self.now[0], sleep=lambda s: self.now.__setitem__(0, self.now[0] + s), interval=15)
        self.service.recovery.poll_once()   # the check passes before the run
        self.lines = []
        self.approvals = []

    def reset_sent(self):
        try:
            return any(json.loads(line).get("tool") == "power" for line in self.work.audit.read_text().splitlines())
        except OSError:
            return False

    def check(self, check):
        ok = self.healthy or self.reset_sent()
        return {"ok": ok, "detail": "banner" if ok else "timed out"}

    def inject(self, argv, **kwargs):
        self.assertEqual(argv, ["ssh", "x9", "echo c | sudo tee /proc/sysrq-trigger"])
        self.healthy = False   # the kernel panics
        return type("Done", (), {"returncode": 255})()

    def person(self, _seconds):
        """Each wait of the script: the hub checks again, and a person approves what it proposes once the
        script has told them to (so the run does not depend on when the hub's proposal lands)."""
        self.service.recovery.poll_once()
        sessions = self.service.recovery.status()["sessions"]
        # While the hub resets and rechecks, its own sleep moves the clock: time added here as well would
        # run out its recovery timeout before the reset (a slow fake ipmitool under load) has returned.
        if not any(session["state"] == "recovering" for session in sessions):
            self.now[0] += 15
        prompted = any("approve or decline it on the Hub page" in line for line in self.lines)
        for session in sessions:
            if prompted and session["state"] == "awaiting_approval" and session["id"] not in self.approvals:
                self.approvals.append(session["id"])
                awaiting = self.json_request("GET", f"/hub/api/agent/conversations/{session['conversation']}",
                                             headers={"Cookie": "session=op"})[1]["awaiting"]
                status, _ = self.json_request("POST", "/hub/api/agent/decide",
                                              {"conversation": session["conversation"], "approve": True,
                                               "proposal": awaiting["id"], "digest": awaiting["digest"]},
                                              {"Cookie": "session=op"})
                self.assertEqual(status, 200)
        time.sleep(0.05)

    def run_script(self, *extra, out=None):
        out = out or self.temp / "t12-hung-os"
        argv = ["hung-os", "--hub", self.base, "--server", "x9-lab", "--expect", "check_power_state,read_bmc_events",
                "--inject", "ssh x9 'echo c | sudo tee /proc/sysrq-trigger'", "--out", str(out), "--poll", "0",
                "--timeout", "60", *extra]
        with unittest.mock.patch.dict("os.environ", {"KVM_SESSION_COOKIE": "session=op"}):
            return fault_run.main(argv, say=self.lines.append, sleep=self.person, run=self.inject), out

    def test_dry_run_changes_nothing(self):
        code, out = self.run_script()
        self.assertEqual(code, 0)
        self.assertTrue(self.healthy)
        self.assertEqual(self.service.recovery.status()["plans"], {})
        self.assertFalse(out.exists())
        self.assertTrue(any(line.startswith("Dry run") for line in self.lines))

    def test_one_command_runs_fault_one_and_saves_scorable_records(self):
        code, out = self.run_script("--yes")
        self.assertEqual(code, 0, "\n".join(self.lines))
        self.assertEqual(len(self.approvals), 1, "the person approved once; the script approved nothing")
        self.assertTrue(any("awaiting_approval -- approve or decline it on the Hub page" in line for line in self.lines))
        runs = json.loads((out / "runs.json").read_text())
        self.assertEqual([run["outcome"] for run in runs["runs"]], ["recovered"])
        self.assertEqual(runs["runs"][0]["expected_first_tests"], ["check_power_state", "read_bmc_events"])
        self.assertEqual(json.loads((out / "meta.json").read_text())["final_state"], "recovered")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(fault_run.main(["score", str(out / "runs.json"), "--output", str(out / "report.json")]), 0)
        report = json.loads((out / "report.json").read_text())
        self.assertEqual(report["summary"]["hardware_run_count"], 1)
        self.assertEqual(report["runs"][0]["first_test_correct"], True)
        # The evidence folder is never written over.
        code, _ = self.run_script("--yes", out=out)
        self.assertEqual(code, 1)

    def test_a_host_already_failing_its_check_is_refused(self):
        self.healthy = False
        self.service.recovery.poll_once()
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            code, _ = self.run_script("--yes")
        self.assertEqual(code, 1)
        self.assertIn("OS check is not passing", errors.getvalue())


class RecordAndScoreTest(unittest.TestCase):
    def test_hand_timed_runs_merge_with_hub_runs_and_score(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            manual = folder / "manual.json"
            argv = ["record", "--runs", str(manual), "--scenario", "wont-boot-1",
                    "--injected", "2026-12-16T10:00:00Z", "--recovered", "2026-12-16T10:07:30Z",
                    "--expect", "check_power_state", "--first-test", "check_power_state",
                    "--criterion", "login prompt answers over SSH", "--evidence", "notes/wont-boot-1.md"]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(fault_run.main(argv), 0)
            errors = io.StringIO()
            with contextlib.redirect_stderr(errors):
                self.assertEqual(fault_run.main(argv), 1)   # the same scenario twice
                bad = [("wont-boot-2" if item == "wont-boot-1" else "yesterday" if item == "2026-12-16T10:07:30Z" else item)
                       for item in argv]
                self.assertEqual(fault_run.main(bad), 1)
            self.assertIn("already has a run named wont-boot-1", errors.getvalue())
            hub_runs = folder / "hub.json"
            hub_runs.write_text(json.dumps({"runs": [{
                "scenario_id": "hung-os-1", "mode": "hardware", "fault_injected_at": "2026-12-16T09:00:00Z",
                "recovered_at": "2026-12-16T09:03:00Z", "expected_first_tests": ["check_power_state"],
                "agent_first_test": "check_power_state", "evidence": ["hub recovery.json"]}],
                "incomplete": []}))
            lines = []
            report = fault_run.merge_and_score([hub_runs, manual], folder / "report.json", say=lines.append)
            self.assertEqual(report["summary"]["hardware_run_count"], 2)
            self.assertEqual(report["summary"]["hardware_median_time_to_recovery_s"], 315)
            self.assertTrue(report["summary"]["minimum_hardware_runs_recorded"])
            self.assertIn("hardware first tests recorded 2/2", lines[0])
            self.assertIn("requires review", lines[-1])

            missing = json.loads(manual.read_text())
            missing["runs"][0]["agent_first_test"] = None
            manual.write_text(json.dumps(missing))
            lines.clear()
            summary = fault_run.merge_and_score([hub_runs, manual], None, say=lines.append)["summary"]
            self.assertTrue(summary["minimum_hardware_runs_recorded"])
            self.assertFalse(summary["agent_first_tests_recorded_for_hardware"])
            self.assertIn("hardware first tests recorded 1/2", lines[0])
            self.assertIn("accuracy among recorded tests 100.0%", lines[0])
            self.assertIn("replay first tests recorded 0/0", lines[1])
            self.assertIn("Missing hardware first tests", lines[-1])


if __name__ == "__main__":
    unittest.main()
