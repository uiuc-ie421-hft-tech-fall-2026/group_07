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

    def test_a_probe_outage_is_unknown_not_a_failed_host(self):
        def broken(check):
            raise RuntimeError("checker crashed")

        self.recovery.checker = broken
        self.assertTrue(all(d == {"x9": "check_unknown"} for d in self.poll(8)))
        self.recovery.checker = lambda check: {"detail": "no verdict"}  # missing data is unknown too
        self.assertTrue(all(d == {"x9": "check_unknown"} for d in self.poll(8)))
        self.assertEqual(self.hub.calls, [])
        self.assertEqual(self.recovery.status()["sessions"], [])
        monitor = self.recovery.status()["monitor"]["x9"]
        self.assertEqual((monitor["consecutive_failures"], monitor["last_check"]["ok"]), (0, None))
        # An unknown neither ends a run of real failures nor adds to it.
        self.recovery.checker = self.check
        self.healthy = False
        self.assertEqual([d["x9"] for d in self.poll(2)], ["waiting", "waiting"])
        self.recovery.checker = broken
        self.assertEqual([d["x9"] for d in self.poll(3)], ["check_unknown"] * 3)
        self.recovery.checker = self.check
        self.assertEqual(self.poll(1)[0]["x9"], "awaiting_approval")  # the third failure, 75 s after the first

    def test_unavailable_power_history_is_not_no_recent_action(self):
        def unreadable(last):
            raise OSError("audit log unreadable")

        self.hub.tool_recent_actions = unreadable
        self.healthy = False
        self.assertEqual(self.poll()[3]["x9"], "power_history_unknown")
        self.assertEqual(self.recovery.status()["sessions"], [])
        # A full page of history that does not reach back over the grace period says nothing either.
        stamp = recovery.time.strftime("%Y-%m-%dT%H:%M:%S+0000", recovery.time.gmtime(self.clock() - 60))
        self.hub.tool_recent_actions = lambda last: {"actions": [
            {"time": stamp, "tool": "set_fan_mode", "arguments": {"server": "x9"}}] * last}
        self.clock.sleep(recovery.REEVALUATE_S)
        self.assertEqual(self.recovery.poll_once()["x9"], "power_history_unknown")
        del self.hub.tool_recent_actions
        self.clock.sleep(recovery.REEVALUATE_S)
        self.assertEqual(self.recovery.poll_once()["x9"], "awaiting_approval")

    def test_every_check_failing_at_once_points_at_the_hubs_network(self):
        self.hub.targets["x9b"] = FakeHub.target("x9b")
        self.healthy = False
        self.assertTrue(all(d == {"x9": "all_checks_failing", "x9b": "all_checks_failing"}
                            for d in self.poll(6)[3:]))
        self.assertNotIn("server_overview", self.hub.tools())

    def test_a_check_the_hub_cannot_make_does_not_show_its_network_works(self):
        # x9b's check cannot be made (no route from the hub), x9's fails: no server passes, so nothing is proposed.
        self.hub.targets["x9b"] = FakeHub.target("x9b", "ssh:10.0.1.20")
        own = self.check
        self.recovery.checker = lambda check: ({"ok": None, "detail": "Network is unreachable"}
                                               if check["host"] == "10.0.1.20" else own(check))
        self.healthy = False
        self.assertTrue(all(d == {"x9": "all_checks_failing", "x9b": "check_unknown"} for d in self.poll(6)[3:]))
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
    def test_changed_target_or_access_blocks_an_old_approval(self):
        for change in ({"host": "10.0.0.10"}, {"access": "read"},
                       {"os_check": {"kind": "ssh", "host": "10.0.0.21", "port": 22}},
                       None):
            with self.subTest(change=change):
                self.recovery = self.make()
                self.healthy = True
                self.recovery.poll_once()
                self.hub.calls.clear()
                _, conversation = self.hang()
                if change is None:
                    del self.hub.targets["x9"]
                else:
                    self.hub.targets["x9"].update(change)
                self.agents.decide(conversation.id, True, user="bob", wait=True, role="operator")
                session = self.recovery.status()["sessions"][0]
                self.assertEqual(session["outcome"], "not_run")
                self.assertIn("target configuration changed", session["detail"])
                self.assertNotIn("power", self.hub.tools())
                self.hub.targets["x9"] = FakeHub.target("x9")

    def test_other_hosts_down_before_approval_blocks_reset(self):
        self.hub.targets["x9b"] = FakeHub.target("x9b", "ssh:10.0.1.20")
        other_ok = True
        own = self.check
        def checker(check):
            if check["host"] == "10.0.1.20":
                return {"ok": other_ok, "detail": "other host"}
            return own(check)
        self.recovery.checker = checker
        _, conversation = self.hang()
        other_ok = False
        self.agents.decide(conversation.id, True, user="bob", wait=True, role="operator")
        session = self.recovery.status()["sessions"][0]
        self.assertEqual(session["outcome"], "not_run")
        self.assertIn("other configured OS checks", session["detail"])
        self.assertNotIn("power", self.hub.tools())

        self.recovery = self.make()
        self.recovery.checker = checker
        self.hub.calls.clear()
        other_ok = True
        self.healthy = True
        self.recovery.poll_once()
        self.healthy = False
        _, conversation = self.hang()
        other_ok = None
        self.agents.decide(conversation.id, True, user="bob", wait=True, role="operator")
        self.assertEqual(self.recovery.status()["sessions"][0]["outcome"], "not_run")
        self.assertNotIn("power", self.hub.tools())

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

    def operator_power(self, at, action="cycle"):
        self.hub.actions.append({"time": recovery.time.strftime("%Y-%m-%dT%H:%M:%S+0000", recovery.time.gmtime(at)),
                                 "tool": "power", "actor": "console:alice",
                                 "arguments": {"server": "x9", "action": action}, "ok": True})

    def test_an_operator_reboot_after_the_proposal_blocks_the_reset(self):
        session, conversation = self.hang()
        self.operator_power(self.clock() + 30)
        self.clock.sleep(recovery.GRACE_S + 100)  # long past the grace period, still before the proposal expires
        self.agents.decide(conversation.id, True, user="bob", wait=True, role="operator")
        session = self.recovery.status()["sessions"][0]
        self.assertEqual((session["state"], session["outcome"]), ("not_run", "not_run"))
        self.assertIn("console:alice ran cycle on x9", session["detail"])
        self.assertNotIn("power", self.hub.tools())

    def test_a_reset_needs_fresh_evidence_at_approval(self):
        def unavailable(*args):
            raise OSError("not reachable from the hub")

        def approve_and_expect_nothing(reason):
            self.agents.decide(conversation.id, True, user="bob", wait=True, role="operator")
            session = self.recovery.status()["sessions"][0]
            self.assertEqual(session["outcome"], "not_run")
            self.assertIn(reason, session["detail"])
            self.assertNotIn("power", self.hub.tools())
            self.recovery.checker = self.check
            self.hub.__dict__.pop("tool_recent_actions", None)
            self.healthy = True  # the next outage starts afresh
            self.assertEqual(self.recovery.check_now("x9"), "healthy")

        # A probe outage at approval time does not confirm the hang.
        _, conversation = self.hang()
        self.recovery.checker = unavailable
        approve_and_expect_nothing("could not be checked")

        # Nor does an audit log that cannot be read rule out a person's reboot.
        _, conversation = self.hang()
        self.hub.tool_recent_actions = unavailable
        approve_and_expect_nothing("since the proposal is unknown")

        # A failure after the check passed in between is another outage, not the one proposed.
        _, conversation = self.hang()
        self.healthy = True
        self.recovery.poll_once()
        self.healthy = False
        self.agents.decide(conversation.id, True, user="bob", wait=True, role="operator")
        session = self.recovery.status()["sessions"][0]
        self.assertEqual(session["outcome"], "not_run")
        self.assertIn("not the outage", session["detail"])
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

    def restart(self, rounds=8):
        self.recovery = self.make()
        return [decision["x9"] for decision in self.poll(rounds)]

    def saved(self):
        return json.loads((self.dir / "agent" / "recovery.json").read_text())

    def test_a_restart_does_not_propose_a_declined_outage_again(self):
        _, conversation = self.hang()
        self.agents.decide(conversation.id, False, user="bob", wait=True, role="operator")
        self.assertEqual(self.restart()[-1], "proposed_this_outage")
        self.assertEqual([s["state"] for s in self.recovery.status()["sessions"]], ["declined"])
        self.assertEqual(len(self.agents.alerts()), 1)

    def test_a_restart_keeps_the_outage_of_expired_and_unsuccessful_resets(self):
        _, conversation = self.hang()
        self.agents.decide(conversation.id, True, user="bob", wait=True, role="operator")
        self.assertEqual(self.recovery.status()["sessions"][0]["state"], "not_recovered")
        self.clock.sleep(recovery.GRACE_S + 1)
        self.assertEqual(self.restart()[-1], "proposed_this_outage")
        self.assertEqual([s["state"] for s in self.recovery.status()["sessions"]], ["not_recovered"])

    def test_a_restart_proposes_again_when_nobody_had_decided(self):
        self.hang()
        self.assertEqual(self.restart().count("awaiting_approval"), 1)
        self.assertEqual([s["state"] for s in self.recovery.status()["sessions"]], ["awaiting_approval", "expired"])
        self.assertNotIn("power", self.hub.tools())

    def test_the_outage_ends_when_the_check_passes_even_after_a_restart(self):
        _, conversation = self.hang()
        self.agents.decide(conversation.id, False, user="bob", wait=True, role="operator")
        self.recovery = self.make()
        self.healthy = True
        self.recovery.poll_once()
        self.assertEqual(self.saved()["outages"], {})
        self.healthy = False
        self.assertEqual(self.restart(4)[-1], "awaiting_approval")

    def test_asking_again_after_a_restart_still_needs_the_full_rule(self):
        _, conversation = self.hang()
        self.agents.decide(conversation.id, False, user="bob", wait=True, role="operator")
        self.recovery = self.make()
        self.assertEqual(self.recovery.check_now("x9"), "waiting")
        self.assertEqual(self.saved()["outages"], {})

    def test_the_outage_outlives_its_trimmed_session(self):
        _, conversation = self.hang()
        self.agents.decide(conversation.id, False, user="bob", wait=True, role="operator")
        state = self.saved()
        state["sessions"] = []
        (self.dir / "agent" / "recovery.json").write_text(json.dumps(state))
        self.assertNotIn("awaiting_approval", self.restart())
        self.assertEqual(self.recovery.status()["sessions"], [])

    def test_a_removed_server_and_an_older_state_file_load(self):
        _, conversation = self.hang()
        self.agents.decide(conversation.id, False, user="bob", wait=True, role="operator")
        target = self.hub.targets.pop("x9")
        self.recovery = self.make()
        self.assertEqual(self.saved()["outages"], {})
        self.assertEqual(self.recovery.status()["monitor"], {})
        self.hub.targets["x9"] = target
        state = self.saved()
        del state["outages"]
        (self.dir / "agent" / "recovery.json").write_text(json.dumps(state))
        self.assertEqual(self.restart(4)[-1], "awaiting_approval")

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

    def test_a_check_the_hub_could_not_make_is_unknown(self):
        import errno
        import socket
        import subprocess
        from unittest import mock

        tcp = {"kind": "tcp", "host": "x9.lab", "port": 22}
        ping = {"kind": "ping", "host": "x9.lab", "port": None}
        for error in (socket.gaierror(-2, "Name or service not known"), OSError(errno.ENETUNREACH, "unreachable")):
            with mock.patch.object(recovery.socket, "create_connection", side_effect=error):
                self.assertIsNone(recovery.probe(tcp)["ok"], error)
        with mock.patch.object(recovery.socket, "create_connection", side_effect=ConnectionRefusedError()):
            self.assertIs(recovery.probe(tcp)["ok"], False)  # the host's own refusal is a failure
        with mock.patch.object(recovery.subprocess, "run", side_effect=FileNotFoundError("ping")):
            self.assertIsNone(recovery.probe(ping)["ok"])
        for code, ok in ((0, True), (1, False), (2, None)):
            done = subprocess.CompletedProcess([], code, "", "ping: x9.lab: Name or service not known")
            with mock.patch.object(recovery.subprocess, "run", return_value=done):
                self.assertIs(recovery.probe(ping)["ok"], ok, code)


if __name__ == "__main__":
    unittest.main()
