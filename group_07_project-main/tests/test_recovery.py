"""The hung-host recovery playbook: conservative detection, approval, reset, recheck and run records.

The BMC is a fake hub (no ipmitool), the OS health check a scripted function and
time a fake clock, so the minutes a real recheck takes pass instantly.
"""

import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/kvm-mcp"))
sys.path.insert(0, str(ROOT / "services/kvm-hub"))

import agent as hosted  # noqa: E402
import recovery  # noqa: E402
import targets  # noqa: E402

spec = importlib.util.spec_from_file_location("evaluation_score_recovery", ROOT / "evaluation/score.py")
score = importlib.util.module_from_spec(spec)
spec.loader.exec_module(score)

START = 1_800_000_000.0


class Clock:
    def __init__(self):
        self.now = START

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class FakeHub:
    """Answers the few BMC tools the playbook uses; records every call."""

    def __init__(self, clock, power="on"):
        self.clock = clock
        self.config = {"hub": {}}
        self.targets = {"x9": self.target("x9")}
        self.power = power
        self.bmc_down = False
        self.calls = []
        self.audits = []
        self.actions = []
        self.events = [{"id": "1", "date": "12/15/2026", "time": "10:00:00", "sensor": "Watchdog", "event": "x"}]
        self.reset_at = None

    @staticmethod
    def target(name, check="ssh:10.0.0.20"):
        return targets.make_target(name, {"host": "10.0.0.9", "user": "ADMIN", "password": "ADMIN",
                                          "access": "control", "driver": "supermicro-x9", "os_check": check,
                                          "recovery_timeout": "300"})

    def call(self, name, args, caller):
        self.calls.append((name, dict(args), dict(caller)))
        if name == "server_overview":
            if self.bmc_down:
                raise OSError("BMC did not answer")
            return {"chassis": {"power": self.power}, "sensors": {"problems": []}, "attention": []}, []
        if name == "get_event_log":
            return {"events": list(self.events)}, []
        if name == "power":
            assert caller["access"] in ("control", "full")
            self.reset_at = self.clock()
            self.events.append({"id": "2", "date": "12/15/2026", "time": "10:05:00",
                                "sensor": "OS Boot", "event": "boot completed"})
            return {"action": "reset", "power_before": self.power, "bmc_reply": "Chassis Power Control: Reset"}, []
        raise AssertionError(name)

    def audit(self, entry):
        self.audits.append(entry)

    def tool_recent_actions(self, last):
        return {"actions": self.actions[-last:]}

    def tools(self):
        return [name for name, _, _ in self.calls]


class RecoveryCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        old = os.environ.get("KVM_CONSOLE_FRAMES")
        os.environ["KVM_CONSOLE_FRAMES"] = str(self.dir / "frames")
        self.addCleanup(lambda: os.environ.pop("KVM_CONSOLE_FRAMES") if old is None
                        else os.environ.__setitem__("KVM_CONSOLE_FRAMES", old))
        self.clock = Clock()
        self.hub = FakeHub(self.clock)
        self.config = hosted.AgentConfig(self.dir / "agent.conf", keys_path=self.dir / "keys.json")
        self.config.update({"ACCESS": "control"})
        self.agents = hosted.AgentHost(self.hub, self.config, state_dir=self.dir / "agent")
        self.healthy = True
        self.recover_after = None  # seconds after the reset at which the OS answers again
        self.recovery = self.make()

    def make(self):
        return recovery.HungHostRecovery(self.hub, self.agents, self.dir / "agent", checker=self.check,
                                         clock=self.clock, sleep=self.clock.sleep, interval=15)

    def check(self, check):
        self.assertEqual(check, {"kind": "ssh", "host": "10.0.0.20", "port": 22})
        if self.hub.reset_at is not None and self.recover_after is not None:
            return {"ok": self.clock() - self.hub.reset_at >= self.recover_after, "detail": "banner"}
        return {"ok": self.healthy, "detail": "SSH-2.0-OpenSSH_9.2" if self.healthy else "timed out"}

    def poll(self, rounds=4):
        decisions = []
        for _ in range(rounds):
            decisions.append(self.recovery.poll_once())
            self.clock.sleep(15)
        return decisions

    def hang(self):
        """The OS stops answering; poll until the rule holds and a proposal is made."""
        self.healthy = False
        decisions = self.poll()
        self.assertEqual([d["x9"] for d in decisions], ["waiting", "waiting", "waiting", "awaiting_approval"])
        session = self.recovery.status()["sessions"][0]
        return session, self.agents.get(session["conversation"])


class DetectionTest(RecoveryCase):
    def test_a_healthy_server_is_never_proposed_and_its_bmc_is_not_read(self):
        decisions = self.poll(10)
        self.assertTrue(all(d == {"x9": "healthy"} for d in decisions))
        self.assertEqual(self.hub.calls, [])
        self.assertEqual(self.recovery.status()["sessions"], [])

    def test_a_server_that_is_off_is_not_hung(self):
        self.hub.power = "off"
        self.healthy = False
        decisions = self.poll(8)
        self.assertEqual(decisions[3]["x9"], "powered_off")
        self.assertNotIn("power", self.hub.tools())
        self.assertEqual(self.recovery.status()["sessions"], [])
        self.assertEqual(self.agents.conversations, {})

    def test_too_few_or_too_quick_failures_only_wait(self):
        self.recovery.interval = 5
        self.healthy = False
        for _ in range(6):  # six failures, but only 25 s apart from the first
            self.assertEqual(self.recovery.poll_once()["x9"], "waiting")
            self.clock.sleep(5)
        self.healthy = True
        self.assertEqual(self.recovery.poll_once()["x9"], "healthy")
        self.assertEqual(self.hub.calls, [])

    def test_an_unreachable_bmc_or_a_recent_power_action_blocks_a_proposal(self):
        self.hub.bmc_down = True
        self.healthy = False
        self.assertEqual(self.poll()[3]["x9"], "bmc_unreachable")
        self.hub.bmc_down = False
        self.clock.sleep(recovery.REEVALUATE_S)
        local = self.clock() - 120
        self.hub.actions.append({"time": recovery.time.strftime("%Y-%m-%dT%H:%M:%S+0000",
                                                                recovery.time.gmtime(local)),
                                 "tool": "power", "arguments": {"server": "x9", "action": "cycle"}, "ok": True})
        self.assertEqual(self.recovery.poll_once()["x9"], "recent_power_action")
        self.assertEqual(self.recovery.status()["sessions"], [])

    def test_every_check_failing_at_once_points_at_the_hubs_network(self):
        self.hub.targets["x9b"] = FakeHub.target("x9b")
        self.healthy = False
        self.assertTrue(all(d == {"x9": "all_checks_failing", "x9b": "all_checks_failing"}
                            for d in self.poll(6)[3:]))
        self.assertNotIn("server_overview", self.hub.tools())

    def test_read_access_blocks_the_proposal_but_says_why(self):
        self.config.update({"ACCESS": "read"})
        self.healthy = False
        self.assertEqual(self.poll()[3]["x9"], "blocked")
        session = self.recovery.status()["sessions"][0]
        self.assertEqual((session["state"], session["conversation"]), ("blocked", None))
        self.assertIn("ACCESS=read", session["detail"])
        self.assertEqual(self.agents.conversations, {})
        self.assertIn("no reset proposed", self.agents.alerts()[0]["text"])
        self.assertEqual(self.recovery.poll_once()["x9"], "proposed_this_outage")  # once per outage

    def test_os_check_settings(self):
        self.assertEqual(targets.parse_os_check("tcp:[fd00::5]:443"), {"kind": "tcp", "host": "fd00::5", "port": 443})
        self.assertEqual(targets.parse_os_check("ping:x9.lab"), {"kind": "ping", "host": "x9.lab", "port": None})
        self.assertEqual(targets.parse_os_check("ssh:10.0.0.20:2222")["port"], 2222)
        self.assertIsNone(targets.parse_os_check(""))
        for bad in ("http:10.0.0.1", "tcp:10.0.0.1", "ping:10.0.0.1:22", "ssh:-oProxy", "ssh:10.0.0.1:99999"):
            with self.assertRaises(targets.ConfigError, msg=bad):
                targets.parse_os_check(bad)
        with self.assertRaisesRegex(targets.ConfigError, "recovery_timeout"):
            targets.make_target("x", {"host": "10.0.0.9", "recovery_timeout": "5"})


class ApprovalTest(RecoveryCase):
    def test_the_proposal_waits_for_a_person_and_a_refusal_changes_nothing(self):
        session, conversation = self.hang()
        self.assertEqual(conversation.kind, "recovery")
        self.assertEqual(conversation.awaiting["name"], "power")
        self.assertEqual(conversation.awaiting["arguments"], {"server": "x9", "action": "reset"})
        self.assertEqual(conversation.awaiting["level"], "control")
        self.assertEqual(session["agent_first_test"], "check_power_state")
        self.assertEqual(session["evidence"]["power"], "on")
        self.assertIn("waiting for approval", self.agents.alerts()[0]["text"])
        self.clock.sleep(300)
        self.assertNotIn("power", self.hub.tools())  # time alone never acts
        with self.assertRaisesRegex(hosted.AgentError, "access=control"):
            self.agents.decide(conversation.id, True, user="carol", wait=True, role="viewer")
        self.agents.decide(conversation.id, False, user="bob", wait=True, role="operator")
        session = self.recovery.status()["sessions"][0]
        self.assertEqual((session["state"], session["outcome"]), ("declined", "declined"))
        self.assertEqual(session["approval"]["by"], "bob")
        self.assertNotIn("power", self.hub.tools())
        self.assertFalse(conversation.busy)
        self.assertEqual(self.recovery.poll_once()["x9"], "proposed_this_outage")
        report = self.recovery.evaluation()
        self.assertEqual(report["runs"], [])
        self.assertIn("not recovered (outcome declined)", report["incomplete"][0]["reasons"])
        # An operator may ask again while it is still down.
        self.assertEqual(self.recovery.check_now("x9"), "awaiting_approval")

    def test_approved_reset_recovers_and_scores(self):
        self.recovery.plan("x9", expected_first_tests=["check_power_state", "read_bmc_events"], actor="bob")
        self.recovery.plan("x9", fault_injected_at="now", actor="bob")
        injected = self.clock()
        self.clock.sleep(10)
        session, conversation = self.hang()
        self.clock.sleep(40)
        self.recover_after = 95
        self.agents.decide(conversation.id, True, user="bob", wait=True, role="operator")
        power = [call for call in self.hub.calls if call[0] == "power"]
        self.assertEqual(len(power), 1)
        self.assertEqual(power[0][1], {"server": "x9", "action": "reset"})
        self.assertEqual(power[0][2], {"name": "recovery:hosted-agent (approved by bob)", "access": "control"})
        session = self.recovery.status()["sessions"][0]
        self.assertEqual((session["state"], session["outcome"]), ("recovered", "recovered"))
        self.assertEqual([e["event"] for e in session["events_after"]], ["boot completed"])
        self.assertTrue(session["rechecks"][-1]["ok"])
        self.assertEqual(session["recovered_at"] - session["action"]["at"], 105)  # first check at or after 95 s
        report = self.recovery.evaluation()
        self.assertEqual(report["incomplete"], [])
        record = report["runs"][0]
        self.assertEqual(record["fault_injected_at"], recovery.iso(injected))
        self.assertEqual((record["approval"], record["action"], record["outcome"]),
                         ("approved", "power reset", "recovered"))
        scored = score.score({"runs": report["runs"], "incomplete": report["incomplete"]})
        run = scored["runs"][0]
        self.assertTrue(run["first_test_correct"])
        self.assertEqual(run["time_to_recovery_s"], int(session["recovered_at"] - injected))
        self.assertEqual(set(run["intervals_s"]), {"detection_s", "approval_s", "action_s", "verification_s"})
        self.assertEqual(run["intervals_s"]["verification_s"], 105)
        self.assertEqual(scored["summary"]["incomplete_run_count"], 0)
        self.assertFalse(conversation.busy)
        self.assertIn("Recovered", conversation.log[-2] + conversation.log[-1])

    def test_a_reset_that_does_not_bring_it_back_is_reported_as_not_recovered(self):
        self.recovery.plan("x9", expected_first_tests=["check_power_state"], fault_injected_at="now")
        _, conversation = self.hang()
        self.agents.decide(conversation.id, True, user="alice", wait=True, role="admin")
        session = self.recovery.status()["sessions"][0]
        self.assertEqual((session["state"], session["outcome"]), ("not_recovered", "not_recovered"))
        self.assertIsNone(session["recovered_at"])
        self.assertGreaterEqual(self.clock() - session["action"]["at"], 300)
        self.assertIn("has not recovered", session["detail"])
        self.assertIn("did not recover", self.agents.alerts()[0]["text"])
        self.assertEqual(len([c for c in self.hub.calls if c[0] == "power"]), 1)  # never retried on its own
        self.assertEqual(self.recovery.poll_once()["x9"], "proposed_this_outage")
        report = self.recovery.evaluation()
        self.assertEqual(report["runs"], [])
        self.assertEqual(report["incomplete"][0]["reasons"], ["not recovered (outcome not_recovered)"])
        self.assertEqual(report["incomplete"][0]["record"]["action"], "power reset")
        scored = score.score({"runs": report["runs"], "incomplete": report["incomplete"]})
        self.assertEqual(scored["summary"]["incomplete_run_count"], 1)
        self.assertIsNone(scored["summary"]["hardware_median_time_to_recovery_s"])

    def test_it_looks_again_before_acting_on_an_approval(self):
        _, conversation = self.hang()
        self.healthy = True
        self.agents.decide(conversation.id, True, user="bob", wait=True, role="operator")
        session = self.recovery.status()["sessions"][0]
        self.assertEqual(session["outcome"], "recovered_without_action")
        self.assertNotIn("power", self.hub.tools())

        self.recovery.check_now("x9")  # healthy again: a new outage starts afresh
        self.hub.power = "on"
        _, conversation = self.hang()
        self.hub.power = "off"
        self.agents.decide(conversation.id, True, user="bob", wait=True, role="operator")
        self.assertEqual(self.recovery.status()["sessions"][0]["outcome"], "not_run")
        self.assertNotIn("power", self.hub.tools())

    def test_an_undecided_proposal_expires_and_a_restart_does_not_resume_it(self):
        _, conversation = self.hang()
        self.clock.sleep(recovery.APPROVAL_TTL_S + 1)
        self.recovery.poll_once()
        session = self.recovery.status()["sessions"][0]
        self.assertEqual(session["state"], "expired")
        self.assertIsNone(conversation.awaiting)
        with self.assertRaisesRegex(hosted.AgentError, "nothing is waiting"):
            self.agents.decide(conversation.id, True, user="bob", wait=True, role="operator")

        self.recovery.check_now("x9")
        self.assertEqual(self.recovery.status()["sessions"][0]["state"], "awaiting_approval")
        restarted = self.make()
        self.assertEqual(restarted.status()["sessions"][0]["state"], "expired")
        saved = json.loads((self.dir / "agent" / "recovery.json").read_text())
        self.assertEqual(saved["sessions"][-1]["outcome"], "not_run")
        self.assertEqual(oct((self.dir / "agent" / "recovery.json").stat().st_mode & 0o777), "0o600")
        self.assertNotIn("power", self.hub.tools())

    def test_a_late_injection_time_goes_to_the_run_it_belongs_to(self):
        self.recovery.plan("x9", expected_first_tests=["check_power_state"])
        session, _ = self.hang()
        earlier = recovery.iso(session["first_failed_check_at"] - 30)
        result = self.recovery.plan("x9", fault_injected_at=earlier, actor="bob")
        self.assertEqual(result["session"], session["id"])
        record = recovery.run_record(self.recovery.status()["sessions"][0], "recovery.json")
        self.assertEqual(record["fault_injected_at"], earlier)
        self.assertIn("recorded after the detection", record["evidence"][-1])
        with self.assertRaises(ValueError):
            self.recovery.plan("x9", expected_first_tests=["reboot_it"])
        with self.assertRaises(ValueError):
            self.recovery.plan("x9", fault_injected_at="yesterday")


class ScreenEvidenceTest(RecoveryCase):
    """With the hub's screen reader, the proposal records what the screen showed; it never decides."""

    def screen(self, reading):
        self.hub.screen_reader = object()
        answer = self.hub.call

        def call(name, args, caller):
            if name != "read_screen":
                return answer(name, args, caller)
            self.hub.calls.append((name, dict(args), dict(caller)))
            if isinstance(reading, Exception):
                raise reading
            return dict(reading), []
        self.hub.call = call

    def test_the_screen_state_is_recorded_before_the_reset_is_proposed(self):
        self.screen({"state": "kernel_panic", "summary": "Kernel panic - not syncing.", "confidence": 0.9,
                     "method": "model", "source": "bmc preview", "text_lines": ["secret-ish text"],
                     "fields": {"panic_reason": "VFS: Unable to mount root fs"}})
        session, conversation = self.hang()
        screen = session["evidence"]["screen"]
        self.assertEqual((screen["state"], screen["panic_reason"]), ("kernel_panic", "VFS: Unable to mount root fs"))
        self.assertNotIn("text_lines", screen)
        self.assertIn("The screen reads kernel_panic", conversation.events[1]["text"])
        reads = [call for call in self.hub.calls if call[0] == "read_screen"]
        self.assertEqual(reads, [("read_screen", {"server": "x9"}, {"name": "recovery", "access": "read"})])
        self.assertNotIn("power", self.hub.tools())   # the reading is evidence, not an action

    def test_a_sleeping_display_is_noted_but_still_proposed(self):
        self.screen({"state": "blank_or_asleep", "summary": "The screen is uniformly dark.", "method": "local"})
        session, conversation = self.hang()
        self.assertIn("A sleeping display alone is not a sign of a hang", conversation.events[1]["text"])

    def test_an_unreadable_screen_is_recorded_as_unavailable(self):
        self.screen(OSError("no preview"))
        session, conversation = self.hang()
        self.assertEqual(session["evidence"]["screen"], {"state": "unavailable", "detail": "no preview"})
        self.assertIn("could not be read (no preview)", conversation.events[1]["text"])


class ProbeTest(unittest.TestCase):
    def test_ssh_check_needs_a_banner_and_tcp_only_a_connection(self):
        import socket
        import threading

        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(4)
        port = listener.getsockname()[1]
        replies = [b"SSH-2.0-OpenSSH_9.2\r\n", b"HTTP/1.0 200 OK\r\n", b""]

        def serve():
            for reply in replies:
                connection, _ = listener.accept()
                connection.sendall(reply)
                connection.close()

        threading.Thread(target=serve, daemon=True).start()
        self.addCleanup(listener.close)
        self.assertTrue(recovery.probe({"kind": "ssh", "host": "127.0.0.1", "port": port})["ok"])
        self.assertFalse(recovery.probe({"kind": "ssh", "host": "127.0.0.1", "port": port})["ok"])
        self.assertTrue(recovery.probe({"kind": "tcp", "host": "127.0.0.1", "port": port})["ok"])
        closed = socket.socket()
        closed.bind(("127.0.0.1", 0))
        free = closed.getsockname()[1]
        closed.close()
        self.assertFalse(recovery.probe({"kind": "tcp", "host": "127.0.0.1", "port": free}, timeout=1)["ok"])


if __name__ == "__main__":
    unittest.main()
