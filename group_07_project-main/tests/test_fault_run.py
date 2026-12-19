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


def freeze(source, folder):
    with contextlib.redirect_stdout(io.StringIO()):
        return fault_run.main(["plan", "--plan", str(source), "--out", str(folder)])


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
        self.source = self.temp / "review.json"
        plan = json.loads((ROOT / "evaluation/plan-hung-os.json").read_text())
        self.source.write_text(json.dumps(dict(plan, server="x9-lab", reviewed_at=fault_run.utc(self.now[0] - 60))))
        self.out = self.temp / "t12-hung-os"
        self.assertEqual(freeze(self.source, self.out), 0)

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
        out = out or self.out
        argv = ["hung-os", "--hub", self.base, "--server", "x9-lab", "--plan", str(self.source),
                "--inject", "ssh x9 'echo c | sudo tee /proc/sysrq-trigger'", "--out", str(out), "--poll", "0",
                "--timeout", "1200", *extra]
        with unittest.mock.patch.dict("os.environ", {"KVM_SESSION_COOKIE": "session=op"}):
            return fault_run.main(argv, say=self.lines.append, sleep=self.person, run=self.inject,
                                  clock=lambda: self.now[0]), out

    def test_dry_run_changes_nothing(self):
        code, out = self.run_script()
        self.assertEqual(code, 0)
        self.assertTrue(self.healthy)
        self.assertEqual(self.service.recovery.status()["plans"], {})
        self.assertEqual([p.name for p in out.iterdir()], ["reviewed-plan.json"])
        self.assertEqual(self.approvals, [])
        self.assertFalse(self.reset_sent())
        self.assertTrue(any(line.startswith("Dry run") for line in self.lines))

    def test_changed_expectations_or_wrong_target_prevent_injection(self):
        original = json.loads(self.source.read_text())
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            self.source.write_text(json.dumps(dict(original, expected_first_tests=["collect_edac"])))
            self.assertEqual(self.run_script("--yes")[0], 1)
            self.assertIn("mismatch", errors.getvalue())
            self.source.write_text(json.dumps(original))
            self.assertEqual(self.run_script("--yes", "--server", "other")[0], 1)
            self.assertIn("wrong target", errors.getvalue())
        self.assertTrue(self.healthy)
        self.assertEqual(self.service.recovery.status()["plans"], {})
        self.assertEqual(self.approvals, [])

    def test_one_command_runs_fault_one_and_saves_scorable_records(self):
        code, out = self.run_script("--yes")
        self.assertEqual(code, 0, "\n".join(self.lines))
        self.assertEqual(len(self.approvals), 1, "the person approved once; the script approved nothing")
        self.assertTrue(any("awaiting_approval -- approve or decline it on the Hub page" in line for line in self.lines))
        runs = json.loads((out / "runs.json").read_text())
        self.assertEqual([run["outcome"] for run in runs["runs"]], ["recovered"])
        self.assertEqual(runs["runs"][0]["expected_first_tests"], ["check_power_state", "read_bmc_events"])
        metadata = json.loads((out / "meta.json").read_text())
        self.assertEqual(metadata["final_state"], "recovered")
        self.assertEqual(metadata["plan_id"], json.loads((out / "reviewed-plan.json").read_text())["plan_id"])
        self.assertNotIn("inject", metadata)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(fault_run.main(["score", str(out / "runs.json"), "--output", str(out / "report.json")]), 0)
        report = json.loads((out / "report.json").read_text())
        self.assertEqual(report["summary"]["hardware_run_count"], 1)
        self.assertEqual(report["runs"][0]["first_test_correct"], True)
        # The evidence folder is never written over.
        code, _ = self.run_script("--yes", out=out)
        self.assertEqual(code, 1)

    def test_two_new_sessions_never_prompt_for_an_arbitrary_one(self):
        started = int(self.now[0])
        plan = json.loads(self.source.read_text())

        def session(name):
            return {"id": name, "server": "x9-lab", "fault": "hung_os", "scenario_id": "case-" + name,
                    "state": "awaiting_approval", "detected_at": started, "plan": {
                        "fault_injected_at": started, "expected_first_tests": plan["expected_first_tests"]}}

        original = fault_run.Hub.call

        def call(hub, method, path, body=None):
            status = original(hub, method, path, body)
            if path == "agent/recovery" and not self.healthy:
                status["sessions"] = [session("one"), session("two")]
            return status

        with unittest.mock.patch.object(fault_run.Hub, "call", call):
            code, out = self.run_script("--yes")
        self.assertEqual(code, 3)
        runs = json.loads((out / "runs.json").read_text())
        self.assertIn("ambiguous", runs["incomplete"][0]["reasons"][0])
        self.assertEqual(json.loads((out / "session.json").read_text()), {})
        self.assertFalse(any("approve or decline" in line for line in self.lines))

    def test_timeout_records_no_completed_recovery(self):
        code, out = self.run_script("--yes", "--timeout", "0")
        self.assertEqual(code, 3)
        runs = json.loads((out / "runs.json").read_text())
        self.assertEqual(runs["runs"], [])
        self.assertIn("timed out", runs["incomplete"][0]["reasons"][0])

    def test_history_keeps_only_the_reviewed_episode(self):
        now = int(self.now[0])
        plan = json.loads(self.source.read_text())
        injected = fault_run.utc(now)

        def episode(name, offset, server="x9-lab"):
            return {"id": name, "server": server, "detected_at": now + offset, "recovered_at": now + offset + 1,
                    "state": "recovered", "outcome": "recovered", "fault": "hung_os",
                    "plan": {"fault_injected_at": now, "expected_first_tests": plan["expected_first_tests"]}}

        old1, old2 = episode("old1", 1), episode("old2", 2)
        chosen, other = episode("new-a", 3), episode("new-b", 3, "fixture-b")
        session = dict(chosen, scenario_id=recovery.scenario_id(chosen))
        history = recovery.evaluation_report([old1, old2, other, chosen], "synthetic")
        original = json.dumps(history)

        def select(data):
            return fault_run.select_episode(data, session, {"old1", "old2"}, set(), plan, injected,
                                            fault_run.utc(now + 10))

        result = select(history)
        self.assertEqual([r["session_id"] for r in result["runs"]], ["new-a"])
        self.assertEqual(fault_run.score.score(result)["summary"]["hardware_run_count"], 1)
        self.assertEqual(json.dumps(history), original)
        ambiguous = recovery.evaluation_report([chosen, episode("second", 5)], "synthetic")
        self.assertIn("ambiguous", select(ambiguous)["incomplete"][0]["reasons"][0])
        for change in ({"session_id": "unknown"}, {"scenario_id": "wrong"}, {"fault_injected_at": None},
                       {"expected_first_tests": ["collect_edac"]}, {"detected_at": fault_run.utc(now - 1)},
                       {"recovered_at": fault_run.utc(now + 11)}):
            with self.subTest(change=change):
                result = select({"runs": [dict(history["runs"][-1], **change)]})
                self.assertEqual(result["runs"], [])
                self.assertTrue(result["incomplete"][0]["reasons"])
        self.assertEqual(select({"runs": []})["runs"], [])
        declined = dict(chosen, outcome="declined", state="declined", recovered_at=None)
        result = select(recovery.evaluation_report([declined], "synthetic"))
        self.assertEqual(result["incomplete"][0]["session_id"], "new-a")
        self.assertIn("declined", result["incomplete"][0]["reasons"][0])

    def test_a_host_already_failing_its_check_is_refused(self):
        self.healthy = False
        self.service.recovery.poll_once()
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            code, _ = self.run_script("--yes")
        self.assertEqual(code, 1)
        self.assertIn("OS check is not passing", errors.getvalue())


class RecordAndScoreTest(unittest.TestCase):
    def test_plan_normalization_is_stable_and_rejects_invalid_input(self):
        plan = json.loads((ROOT / "evaluation/plan-hung-os.json").read_text())
        catalog = fault_run.score.known_test_ids()
        variant = dict(plan, fault=" Hung-OS ", expected_first_tests=["Read-BMC-Events", "check_power_state"])
        self.assertEqual(fault_run.validate_plan(variant, catalog), plan)
        self.assertEqual(variant["fault"], " Hung-OS ")
        for field, value in (("expected_first_tests", ["imaginary_test"]), ("observer", None),
                             ("recovery_criterion", " "), ("reviewed_at", "yesterday"),
                             ("abort_condition", ""), ("scope_ref", ""), ("inject", "secret")):
            with self.subTest(field=field), self.assertRaises((fault_run.RunError, fault_run.score.EvaluationError)):
                fault_run.validate_plan(dict(plan, **{field: value}), catalog)
        del plan["observer"]
        with self.assertRaises(fault_run.RunError):
            fault_run.validate_plan(plan, catalog)

    def test_frozen_plan_is_create_only_and_checked_before_recording(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "run"
            source = Path(directory) / "review.json"
            original = json.loads((ROOT / "evaluation/plan-boot.json").read_text())
            source.write_text(json.dumps(original))
            self.assertEqual(freeze(source, folder), 0)
            saved = folder / "reviewed-plan.json"
            before = saved.read_bytes()
            self.assertEqual(saved.stat().st_mode & 0o222, 0)
            self.assertRegex(json.loads(before)["plan_id"], r"^sha256:[a-f0-9]{64}$")
            source.write_text(json.dumps(dict(original, expected_first_tests=["read_bmc_events"])))
            with contextlib.redirect_stderr(io.StringIO()) as errors:
                self.assertEqual(freeze(source, folder), 1)
                self.assertEqual(fault_run.main(["record", "--runs", str(folder / "runs.json"),
                    "--plan", str(source), "--scenario", "wont-boot-1", "--server", "fixture-b",
                    "--injected", "now", "--recovered", "now", "--evidence", "notes.md"]), 1)
            self.assertIn("mismatch", errors.getvalue())
            self.assertEqual(before, saved.read_bytes())
            self.assertFalse((folder / "runs.json").exists())

    def test_stopped_attempts_never_count_as_recoveries(self):
        with tempfile.TemporaryDirectory() as directory:
            paths = []
            for outcome in ("declined", "aborted", "unobserved"):
                source = Path(directory) / (outcome + ".json")
                plan = json.loads((ROOT / "evaluation/plan-boot.json").read_text())
                source.write_text(json.dumps(dict(plan, scenario_id=outcome)))
                path = Path(directory) / outcome / "runs.json"
                self.assertEqual(freeze(source, path.parent), 0)
                argv = ["record", "--plan", str(source), "--server", "fixture-b", "--scenario", outcome,
                        "--runs", str(path), "--outcome", outcome, "--evidence", "notes/trial-1.md",
                        "--stopped", "2026-12-16T10:01:00Z"]
                if outcome != "declined":
                    argv += ["--injected", "2026-12-16T10:00:00Z", "--first-test", "check_power_state"]
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(fault_run.main(argv), 0)
                    original = path.read_bytes()
                    self.assertEqual(fault_run.main(argv), 1)
                    self.assertEqual(original, path.read_bytes())
                result = json.loads(original)
                self.assertEqual(result["runs"], [])
                item, = result["incomplete"]
                self.assertEqual(item["reasons"], [fault_run.STOP_REASONS[outcome]])
                record = item["record"]
                self.assertEqual(record["evidence"], ["notes/trial-1.md"])
                self.assertNotIn("recovered_at", record)
                self.assertEqual("fault_injected_at" in record, outcome != "declined")
                self.assertEqual(record["agent_first_test"], None if outcome == "declined" else "check_power_state")
                paths.append(path)
            summary = fault_run.merge_and_score(paths, None, say=lambda _: None)["summary"]
            self.assertEqual(summary["incomplete_run_count"], 3)
            self.assertEqual(summary["hardware_run_count"], 0)
            self.assertIsNone(summary["hardware_median_time_to_recovery_s"])

    def test_unsafe_evidence_and_reverse_time_fail_before_writing(self):
        with tempfile.TemporaryDirectory() as directory:
            source = ROOT / "evaluation/plan-boot.json"
            path = Path(directory) / "trial" / "runs.json"
            self.assertEqual(freeze(source, path.parent), 0)
            argv = ["record", "--plan", str(source), "--server", "fixture-b", "--scenario", "wont-boot-1",
                    "--runs", str(path), "--outcome", "aborted", "--evidence", "notes.md",
                    "--injected", "2026-12-16T10:00:00Z"]
            for extra in (["--stopped", "2026-12-16T09:59:59Z"], ["--recovered", "now"],
                          ["--evidence", "https://example.invalid/?token=private"],
                          ["--evidence", "run command --password private"], ["--evidence", "../private"],
                          ["--first-test", "private"]):
                with self.subTest(extra=extra), contextlib.redirect_stderr(io.StringIO()) as errors:
                    self.assertEqual(fault_run.main(argv + extra), 1)
                    self.assertNotIn("private", errors.getvalue())
                    self.assertFalse(path.exists())

    def test_hand_timed_runs_merge_with_hub_runs_and_score(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            manual = folder / "boot" / "manual.json"
            source = ROOT / "evaluation/plan-boot.json"
            self.assertEqual(freeze(source, manual.parent), 0)
            argv = ["record", "--runs", str(manual), "--scenario", "wont-boot-1",
                    "--injected", "2026-12-16T10:00:00Z", "--recovered", "2026-12-16T10:07:30Z",
                    "--plan", str(source), "--server", "fixture-b", "--first-test", "check_power_state",
                    "--evidence", "notes/wont-boot-1.md"]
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
