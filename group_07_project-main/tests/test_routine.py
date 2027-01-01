"""The hub agent's routine check: the read-only daily sweep, and the event-log clear that waits for approval.

The BMC is a fake hub (no ipmitool) and time a fake clock. RoutineIntegrationTest at the end runs the
whole path the way the hub does: `hub.py routine-sweep` as kvm-routine.service runs it, against the
fake X9 (a fake ipmitool), then kvm-hub's HTTP API proposes the clear, an admin approves it, the clear
runs through ipmitool, and the run is recorded, audited and scored by evaluation/score.py.
"""

import contextlib
import http.server
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/kvm-mcp"))
sys.path.insert(0, str(ROOT / "services/kvm-hub"))
sys.path.insert(0, str(ROOT / "services/kvm-monitor"))

import agent as hosted  # noqa: E402
import hub  # noqa: E402
import ipmi  # noqa: E402
import monitor  # noqa: E402
import routine  # noqa: E402
import server  # noqa: E402
import targets  # noqa: E402
from test_hub_gateway import GatewayCase  # noqa: E402

spec = importlib.util.spec_from_file_location("evaluation_score_routine", ROOT / "evaluation/score.py")
score = importlib.util.module_from_spec(spec)
spec.loader.exec_module(score)

START = 1_800_000_000.0
DAY = 86400


class Clock:
    def __init__(self):
        self.now = START

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def event(number, sensor="Fan #0x45", text="Lower Non-critical going low", direction="Asserted"):
    return {"id": f"{number:x}", "date": "12/15/2026", "time": f"10:{number // 60 % 60:02d}:{number % 60:02d}",
            "sensor": sensor, "event": text, "direction": direction}


class FakeHub:
    """Answers the BMC tools the routine uses; records every call."""

    def __init__(self, access="full"):
        self.config = {"hub": {}}
        self.targets = {"x9": targets.make_target("x9", {"host": "10.0.0.9", "user": "ADMIN", "password": "ADMIN",
                                                          "access": access, "driver": "supermicro-x9"})}
        self.power = "on"
        self.attention = []
        self.down = False
        self.no_sel = False
        self.sensors_down = False
        self.pcie = None   # the overview's pcie section, when the BMC has one
        self.capacity = 512
        self.events = [event(1), event(2)]
        self.calls = []
        self.audits = []

    def percent(self):
        return min(100, len(self.events) * 100 // self.capacity)

    def call(self, name, args, caller):
        self.calls.append((name, dict(args), dict(caller)))
        if self.down:
            raise OSError("BMC did not answer")
        if name == "server_overview":
            problems = [{"name": item.split(" is ")[0], "status": item.split(" is ")[-1]} for item in self.attention]
            overview = {"chassis": {"power": self.power}, "sensors": {"count": 18, "problems": problems,
                                                                      "hottest": {"name": "CPU1 Temp", "value": 41}},
                        "attention": list(self.attention)}
            if self.sensors_down:   # server.py's shape for a section that failed
                overview.update(sensors={"error": "ipmitool timed out", "kind": "timeout"}, attention=[])
            if self.pcie is not None:
                overview["pcie"] = self.pcie
                overview["attention"] += [item for item in self.pcie.get("attention", [])
                                          if item not in overview["attention"]]
            return overview, []
        if name == "get_event_log":
            if self.no_sel:
                raise OSError("no event log")
            return {"entries": len(self.events), "percent_used": f"{self.percent()}%",
                    "overflow": len(self.events) >= self.capacity, "events": self.events[-args["last"]:]}, []
        if name == "clear_event_log":
            assert caller["access"] == "full", caller
            self.events = [event(1, "Event Logging Disabled #0x07", "Log area reset/cleared")]
            return {"server": args["server"], "bmc_reply": "Clearing SEL."}, []
        raise AssertionError(name)

    def audit(self, entry):
        self.audits.append(entry)

    def tools(self):
        return [name for name, _, _ in self.calls]


class RoutineCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.clock = Clock()
        self.hub = FakeHub()
        self.agent_config = hosted.AgentConfig(self.dir / "agent.conf", keys_path=self.dir / "keys.json")
        self.agent_config.update({"ACCESS": "full"})
        self.agents = hosted.AgentHost(self.hub, self.agent_config, state_dir=self.dir / "agent")
        self.config = routine.RoutineConfig(self.dir / "routine.conf")
        self.console = []
        self.actions = self.make()

    def make(self):
        return routine.RoutineActions(self.hub, self.agents, self.dir / "agent", config=self.config, clock=self.clock,
                                      console_audit=self.console_record)

    def console_record(self, action, result, target, meta, user="routine (hub agent)"):
        self.console.append({"action": action, "result": result, "target": target, "meta": meta})
        return "ok"

    def sweep(self, trigger="timer", days=1):
        self.clock.sleep(days * DAY)
        return routine.Sweep(self.hub, self.dir / "agent", self.config, alerts=self.agents, clock=self.clock,
                             console_audit=self.console_record).run(trigger)

    def state(self):
        return routine.sweep_state(self.dir / "agent")

    def alerts(self):
        return [alert["text"] for alert in self.agents.alerts(100)]

    def fill(self, count):
        self.hub.events = [event(n) for n in range(1, count + 1)]


class SweepTest(RoutineCase):
    def test_a_healthy_fleet_is_recorded_and_raises_nothing(self):
        run = self.sweep()
        self.assertEqual((run["status"], run["summary"]["servers"], run["summary"]["findings"]), ("ok", 1, 0))
        self.assertEqual(self.alerts(), [])
        report = self.actions.report(run["report"])
        self.assertEqual(report["servers"][0]["power"], "on")
        self.assertTrue(report["servers"][0]["sel"]["baseline"])  # the first look counts nothing as new
        self.assertEqual(set(self.hub.tools()), {"server_overview", "get_event_log"})
        self.assertTrue(all(caller["access"] == "read" for _, _, caller in self.hub.calls))  # read-only
        self.assertEqual(self.hub.audits[-1]["tool"], "routine_sweep")
        self.assertEqual(self.console[-1]["action"], "routine_sweep")
        self.assertEqual(oct((self.dir / "agent" / "routine.json").stat().st_mode & 0o777), "0o600")

    def test_findings_alert_once_while_they_last_and_then_clear(self):
        self.sweep()
        self.hub.attention = ["FANA is critical"]
        self.hub.events.append(event(3, "Processor #0x01", "IERR"))
        self.hub.events.append(event(4))
        run = self.sweep()
        self.assertEqual(run["summary"]["new"], 2)
        alerts = self.alerts()
        self.assertEqual(len(alerts), 2)
        self.assertTrue(any("FANA is critical" in text for text in alerts))
        self.assertTrue(any("1 new critical BMC event since the last sweep" in text and "IERR" in text
                            for text in alerts))
        report = self.actions.report(run["report"])
        self.assertEqual([e["event"] for e in report["servers"][0]["sel"]["new_events"]],
                         ["IERR", "Lower Non-critical going low"])

        self.hub.attention = ["FANA is warning"]   # still the same finding: no second alert
        run = self.sweep()
        self.assertEqual((run["summary"]["new"], run["summary"]["ongoing"], run["summary"]["cleared"]), (0, 1, 1))
        self.assertEqual(len(self.alerts()), 2)
        self.hub.attention = []
        run = self.sweep()
        self.assertEqual((run["status"], run["summary"]["cleared"]), ("ok", 1))
        self.assertEqual(len(self.alerts()), 2)
        self.assertEqual(len(self.state()["history"]), 4)

    def test_an_unreachable_bmc_keeps_what_was_found_before(self):
        self.sweep()
        self.hub.power = "off"
        self.sweep()
        self.hub.down = True
        run = self.sweep()
        findings = self.state()["findings"]
        self.assertTrue(findings["x9:power-off"]["unconfirmed"])
        self.assertIn("x9:unreachable", findings)
        self.assertEqual(run["summary"]["cleared"], 0)
        self.hub.down = False
        self.sweep()
        self.assertEqual([text for text in self.alerts() if "powered off" in text], ["Routine check: x9 is powered off"])
        # The event log was not read while it was down, and nothing in it counts as new afterwards.
        self.assertEqual(self.state()["findings"].keys(), {"x9:power-off"})

    def cleared(self):
        return [finding["id"] for finding in self.state()["cleared"]]

    def test_a_failed_sensor_read_keeps_sensor_findings(self):
        self.hub.attention = ["FANA is critical"]
        self.sweep()
        self.hub.sensors_down = True
        self.sweep()
        self.assertTrue(self.state()["findings"]["x9:attention:fana"]["unconfirmed"])
        self.assertEqual(self.cleared(), [])
        self.hub.sensors_down = False
        self.sweep()
        self.assertEqual(self.cleared(), ["x9:attention:sensors-unreadable"])
        self.assertNotIn("unconfirmed", self.state()["findings"]["x9:attention:fana"])
        self.assertEqual(len([text for text in self.alerts() if "FANA" in text]), 1)
        self.hub.attention = []   # a real recovery still clears
        self.sweep()
        self.assertEqual(self.cleared(), ["x9:attention:fana"])

    def test_sensors_and_event_log_failing_together_carry_both_kinds(self):
        self.hub.attention = ["FANA is critical"]
        self.fill(430)
        self.sweep()
        self.hub.sensors_down = self.hub.no_sel = True
        self.sweep()
        findings = self.state()["findings"]
        self.assertTrue(findings["x9:attention:fana"]["unconfirmed"])
        self.assertTrue(findings["x9:sel-full"]["unconfirmed"])

    def test_a_chassis_fault_still_clears_when_only_the_sensors_went_unread(self):
        self.hub.attention = ["cooling fault"]
        chassis_call = self.hub.call

        def call(name, args, caller):
            result, extra = chassis_call(name, args, caller)
            if name == "server_overview":
                result["chassis"]["cooling_fault"] = "cooling fault" in self.hub.attention
                result["sensors"].pop("problems", None)
            return result, extra

        self.hub.call = call
        self.sweep()
        self.hub.attention, self.hub.sensors_down = [], True
        self.sweep()
        self.assertEqual(self.cleared(), ["x9:attention:cooling-fault"])

    def real_sensors(self):
        """server_overview as kvm-mcp builds it, from `sdr elist` rows a test can change."""
        rows = {}

        def runner(argv, env, timeout, stdin=None):
            out = "".join(f"{name} | 41h | {row}\n" for name, row in rows.items()) if "sdr" in argv \
                else "System Power         : on\n"
            return subprocess.CompletedProcess(argv, 0, out, "")

        fake = self.hub.call

        def call(name, args, caller):
            if name != "server_overview":
                return fake(name, args, caller)
            driver = ipmi.IpmiDriver(dict(self.hub.targets["x9"], interface="lanplus"), runner=runner)
            driver.capabilities = lambda: {}
            return server.Hub.tool_server_overview(None, driver, "x9", 0), []

        self.hub.call = call
        return rows

    def test_a_sensor_with_no_reading_keeps_its_finding_until_it_reads_ok(self):
        rows = self.real_sensors()
        rows["FAN1"] = "cr  | 29.1 | 225 RPM"
        self.sweep()
        for row in ("ns  | 29.1 | No Reading", None):   # stopped or powered off, then gone from the list
            rows.pop("FAN1")
            if row:
                rows["FAN1"] = row
            self.sweep()
            self.assertTrue(self.state()["findings"]["x9:attention:fan1"]["unconfirmed"], row)
            self.assertEqual(self.cleared(), [])
            rows["FAN1"] = row
        rows["FAN1"] = "ok  | 29.1 | 1500 RPM"
        self.sweep()
        self.assertEqual(self.cleared(), ["x9:attention:fan1"])
        self.assertEqual(len([text for text in self.alerts() if "FAN1" in text]), 1)

    def test_a_sensor_with_no_reading_and_no_finding_raises_nothing(self):
        self.real_sensors()["FAN2"] = "ns  | 29.2 | No Reading"
        self.sweep()
        self.sweep()
        self.assertEqual(self.state()["findings"], {})

    def test_a_failed_pcie_read_keeps_pcie_findings(self):
        fault = {"attention": ["PCIe NIC is critical"], "notes": []}
        for unread in ({"error": "timed out", "kind": "timeout"},
                       {"attention": [], "notes": ["Redfish PCIe inventory unavailable: timed out"]}):
            self.hub.pcie = fault
            self.sweep()
            self.hub.pcie = unread
            self.sweep()
            self.assertTrue(self.state()["findings"]["x9:attention:pcie-nic"]["unconfirmed"], unread)
            self.assertEqual(self.cleared(), [])
        self.hub.pcie = {"attention": [], "notes": ["NIC links at x8"]}
        self.sweep()
        self.assertEqual(self.cleared(), ["x9:attention:pcie-nic"])

    def test_a_failed_pcie_read_does_not_hold_a_sensor_finding(self):
        self.hub.attention = ["FANA is critical"]
        self.sweep()
        self.hub.attention = []
        self.hub.pcie = {"attention": [], "notes": ["Redfish PCIe inventory unavailable: timed out"]}
        self.sweep()
        self.assertEqual(self.cleared(), ["x9:attention:fana"])

    def test_findings_filed_before_sections_were_recorded_are_kept_too(self):
        self.hub.attention = ["FANA is critical"]
        self.sweep()
        path = self.dir / "agent" / "routine.json"
        state = json.loads(path.read_text())
        del state["findings"]["x9:attention:fana"]["sections"]
        path.write_text(json.dumps(state))
        self.hub.sensors_down = True
        self.sweep()
        self.assertTrue(self.state()["findings"]["x9:attention:fana"]["unconfirmed"])

    def test_a_full_log_is_archived_whole_and_becomes_a_candidate(self):
        self.sweep()
        self.fill(430)   # 83 %
        run = self.sweep()
        candidate = self.state()["candidates"][0]
        self.assertEqual((candidate["server"], candidate["percent_used"], candidate["entries"]), ("x9", 83, 430))
        archive = json.loads(Path(candidate["archive"]["path"]).read_text())
        self.assertEqual((len(archive["events"]), archive["complete"]), (430, True))
        self.assertEqual(candidate["archive"]["sha256"], routine.file_sha256(candidate["archive"]["path"]))
        self.assertEqual(candidate["archive"]["log_fingerprint"],
                         routine.log_fingerprint(archive["events"], archive["entries"]))
        self.assertIn("archived on the hub", self.state()["findings"]["x9:sel-full"]["text"])
        self.assertEqual(run["summary"]["candidates"], 1)
        self.assertNotIn("clear_event_log", self.hub.tools())   # the sweep never changes anything

    def test_a_log_too_long_to_archive_is_reported_but_never_proposed(self):
        self.hub.capacity = 600
        self.fill(560)
        self.sweep()
        self.assertEqual(self.state()["candidates"], [])
        self.assertIn("only 500 of 560 entries", self.state()["findings"]["x9:sel-full"]["text"])
        self.config.update({"SEL_CLEAR": "off"})
        self.hub.capacity, self.hub.events = 512, self.hub.events[:450]
        self.sweep()
        self.assertEqual(self.state()["candidates"], [])
        self.assertIn("SEL_CLEAR=off", self.state()["findings"]["x9:sel-full"]["text"])

    def test_turned_off_the_timer_only_records_a_skip_but_a_person_may_still_run_it(self):
        self.config.update({"ENABLED": False})
        self.assertEqual(self.sweep()["status"], "skipped")
        self.assertEqual(self.hub.calls, [])
        self.assertFalse(self.state()["enabled"])
        self.assertEqual(self.sweep(trigger="manual:alice")["status"], "ok")

    def test_one_sweep_at_a_time(self):
        sweep = routine.Sweep(self.hub, self.dir / "agent", self.config, alerts=self.agents, clock=self.clock)
        with sweep.locked():
            with self.assertRaises(routine.SweepBusy):
                sweep.run()

    def test_settings_are_checked(self):
        self.assertEqual(self.config.load(), routine.DEFAULTS)
        for bad in ({"ENABLED": "2"}, {"SEL_CLEAR": "auto"}, {"ROUTINE_CLEAR_GRANT": "yes"},
                    {"SEL_FULL_PERCENT": "20"}, {"NOPE": "1"}):
            with self.assertRaises(routine.RoutineError, msg=bad):
                self.config.update(bad)
        self.config.update({"SEL_FULL_PERCENT": 90})
        self.assertEqual(self.config.load()["SEL_FULL_PERCENT"], "90")
        self.assertEqual(oct(self.config.path.stat().st_mode & 0o777), "0o600")
        self.config.path.write_text("SEL_CLEAR=sometimes\n")
        self.assertEqual(self.config.load(), routine.DEFAULTS)   # a broken file falls back to the defaults

    def test_the_monitor_notifies_event_log_findings_and_a_stopped_sweep(self):
        self.sweep()
        self.fill(430)
        self.hub.events.append(event(431, "Processor #0x01", "IERR"))
        self.sweep()
        state = json.loads((self.dir / "agent" / "routine.json").read_text())
        alerts = monitor.evaluate_routine(state, self.clock())
        self.assertEqual(sorted(a["id"] for a in alerts), ["routine:x9:sel_critical", "routine:x9:sel_full"])
        self.assertTrue(all(a["severity"] == "warn" for a in alerts))
        later = monitor.evaluate_routine(state, self.clock() + 3 * DAY)
        self.assertIn("routine:stale", [a["id"] for a in later])
        self.assertEqual(monitor.evaluate_routine(dict(state, enabled=False), self.clock() + 3 * DAY)[0]["id"],
                         "routine:x9:sel_critical")
        self.assertEqual(monitor.evaluate_routine("unreadable", 0), [])


class ActionTest(RoutineCase):
    def full_log(self):
        self.sweep()
        self.fill(430)
        self.sweep()
        self.assertEqual(self.actions.poll_once(), {"x9": "awaiting_approval"})
        session = self.actions.status()["sessions"][0]
        return session, self.agents.get(session["conversation"])

    def test_the_clear_waits_for_an_admin_and_a_refusal_changes_nothing(self):
        session, conversation = self.full_log()
        # The approval is bound to the exact target, the archive's digest and the log's generation.
        self.assertEqual(session["evidence"]["target"], routine.target_fingerprint(self.hub.targets["x9"]))
        self.assertTrue(session["evidence"]["archive"]["log_fingerprint"])
        self.assertEqual(conversation.awaiting["name"], "clear_event_log")
        self.assertEqual(conversation.awaiting["arguments"], {"server": "x9"})
        self.assertEqual(conversation.awaiting["level"], "full")
        self.assertIn("waiting for an admin's approval", self.alerts()[0])
        self.assertEqual(self.actions.poll_once(), {"x9": "proposed_already"})   # never twice
        self.clock.sleep(3600)
        self.assertNotIn("clear_event_log", self.hub.tools())   # time alone never acts
        with self.assertRaisesRegex(hosted.AgentError, "access=full"):
            self.agents.decide(conversation.id, True, user="bob", wait=True, role="operator")
        self.agents.decide(conversation.id, False, user="alice", wait=True, role="admin")
        session = self.actions.status()["sessions"][0]
        self.assertEqual((session["state"], session["approval"]["by"]), ("declined", "alice"))
        self.assertNotIn("clear_event_log", self.hub.tools())
        self.sweep()   # still full the next day: not proposed again in this episode
        self.assertEqual(self.actions.poll_once(), {"x9": "proposed_this_episode"})
        self.assertEqual(self.actions.retry("x9"), "awaiting_approval")   # unless an operator asks again

    def test_an_approved_clear_archives_again_clears_checks_and_scores(self):
        self.sweep()
        self.actions.plan("x9", expected_first_tests=["read_bmc_events"], fault_injected_at="now", actor="alice")
        injected = self.clock()
        self.fill(430)
        self.sweep(days=0.25)   # score.py takes runs that recover within a day of the injection
        self.assertEqual(self.actions.poll_once(), {"x9": "awaiting_approval"})
        conversation = self.agents.get(self.actions.status()["sessions"][0]["conversation"])
        self.clock.sleep(600)
        self.agents.decide(conversation.id, True, user="alice", wait=True, role="admin")
        clears = [call for call in self.hub.calls if call[0] == "clear_event_log"]
        self.assertEqual(clears, [("clear_event_log", {"server": "x9"},
                                   {"name": "routine:hosted-agent (approved by alice)", "access": "full"})])
        session = self.actions.status()["sessions"][0]
        self.assertEqual((session["state"], session["outcome"]), ("done", "done"))
        self.assertEqual(len(json.loads(Path(session["pre_clear_archive"]["path"]).read_text())["events"]), 430)
        self.assertEqual(session["verify"]["percent_used"], 0)
        # The evidence the approval was bound to is preserved: both archives on disk, matching their
        # recorded digests, and the pre-clear archive is the same generation of the log as the sweep's.
        archived = session["evidence"]["archive"]
        self.assertEqual(routine.file_sha256(archived["path"]), archived["sha256"])
        pre_clear = session["pre_clear_archive"]
        self.assertEqual(routine.file_sha256(pre_clear["path"]), pre_clear["sha256"])
        self.assertEqual(pre_clear["log_fingerprint"], archived["log_fingerprint"])
        self.assertIn("Done:", conversation.log[-1])
        self.assertEqual([entry["action"] for entry in self.console], ["routine_sweep"] * 2 + ["routine_action"])
        report = self.actions.evaluation()
        self.assertEqual(report["incomplete"], [])
        record = report["runs"][0]
        self.assertEqual((record["approval"], record["action"], record["outcome"]),
                         ("approved", "clear event log", "done"))
        scored = score.score({"runs": report["runs"], "incomplete": report["incomplete"]})
        run = scored["runs"][0]
        self.assertTrue(run["first_test_correct"])
        self.assertEqual(run["time_to_recovery_s"], int(session["recovered_at"] - injected))
        self.assertEqual(set(run["intervals_s"]), {"detection_s", "approval_s", "action_s", "verification_s"})

    def test_it_looks_again_before_clearing(self):
        _, conversation = self.full_log()
        self.fill(10)   # someone cleared it meanwhile
        self.agents.decide(conversation.id, True, user="alice", wait=True, role="admin")
        self.assertEqual(self.actions.status()["sessions"][0]["outcome"], "not_needed")
        self.assertNotIn("clear_event_log", self.hub.tools())

    def clears(self):
        return [call for call in self.hub.calls if call[0] == "clear_event_log"]

    def test_a_new_event_after_the_proposal_voids_the_approval(self):
        _, conversation = self.full_log()
        self.hub.events.append(event(431))   # arrives between the proposal and the approval
        self.agents.decide(conversation.id, True, user="alice", wait=True, role="admin")
        session = self.actions.status()["sessions"][0]
        self.assertEqual((session["state"], session["outcome"]), ("not_run", "not_run"))
        self.assertIn("event log changed since the archive", session["detail"])
        self.assertEqual(self.clears(), [])   # no clear on drift: the fake log is preserved
        self.assertEqual(len(self.hub.events), 431)
        # The changed log was still archived whole before the refusal, so no evidence is lost.
        pre_clear = sorted((self.dir / "agent" / "routine" / "sel" / "x9").glob("*-pre-clear.json"))
        self.assertEqual(len(pre_clear), 1)
        archived = json.loads(pre_clear[0].read_text())
        self.assertEqual((len(archived["events"]), archived["entries"]), (431, 431))
        self.assertIn(str(pre_clear[0]), session["detail"])
        # The sweep's archive is untouched and still matches the digest the approval was bound to.
        original = session["evidence"]["archive"]
        self.assertEqual(routine.file_sha256(original["path"]), original["sha256"])

    def test_a_replaced_archive_voids_the_approval(self):
        session, conversation = self.full_log()
        path = Path(session["evidence"]["archive"]["path"])
        original = path.read_bytes()
        path.write_bytes(original + b" ")   # the archived bytes are replaced before the approval
        self.agents.decide(conversation.id, True, user="alice", wait=True, role="admin")
        session = self.actions.status()["sessions"][0]
        self.assertEqual((session["state"], session["outcome"]), ("not_run", "not_run"))
        self.assertIn("has changed on disk", session["detail"])
        self.assertEqual(self.clears(), [])
        self.assertEqual(len(self.hub.events), 430)   # the fake log is preserved

    def test_a_missing_archive_voids_the_approval(self):
        session, conversation = self.full_log()
        Path(session["evidence"]["archive"]["path"]).unlink()
        self.agents.decide(conversation.id, True, user="alice", wait=True, role="admin")
        session = self.actions.status()["sessions"][0]
        self.assertEqual((session["state"], session["outcome"]), ("not_run", "not_run"))
        self.assertIn("is missing", session["detail"])
        self.assertEqual(self.clears(), [])
        self.assertEqual(len(self.hub.events), 430)

    def test_a_changed_server_identity_voids_the_approval(self):
        _, conversation = self.full_log()
        self.hub.targets["x9"] = dict(self.hub.targets["x9"], host="10.0.0.99")   # the name points elsewhere now
        self.agents.decide(conversation.id, True, user="alice", wait=True, role="admin")
        session = self.actions.status()["sessions"][0]
        self.assertEqual((session["state"], session["outcome"]), ("not_run", "not_run"))
        self.assertIn("bmc-targets.ini changed", session["detail"])
        self.assertEqual(self.clears(), [])
        self.assertEqual(len(self.hub.events), 430)

    def test_an_identity_changed_before_the_proposal_is_still_void(self):
        # The binding names the machine the archive came from, so editing the target even before
        # the proposal does not attach the approval to the replacement machine.
        self.sweep()
        self.fill(430)
        self.sweep()
        self.hub.targets["x9"] = dict(self.hub.targets["x9"], host="10.0.0.99")
        self.assertEqual(self.actions.poll_once(), {"x9": "awaiting_approval"})
        session = self.actions.status()["sessions"][0]
        conversation = self.agents.get(session["conversation"])
        self.agents.decide(conversation.id, True, user="alice", wait=True, role="admin")
        session = self.actions.status()["sessions"][0]
        self.assertEqual((session["state"], session["outcome"]), ("not_run", "not_run"))
        self.assertIn("bmc-targets.ini changed", session["detail"])
        self.assertEqual(self.clears(), [])
        self.assertEqual(len(self.hub.events), 430)

    def test_the_same_identity_rebuilt_or_a_rotated_password_keeps_the_approval(self):
        _, conversation = self.full_log()
        # A hub reload rebuilds the target objects from the same settings: another object, the same
        # server. A rotated password is still the same machine, so neither voids the approval.
        self.hub.targets["x9"] = targets.make_target("x9", {"host": "10.0.0.9", "user": "ADMIN",
                                                            "password": "ROTATED", "access": "full",
                                                            "driver": "supermicro-x9"})
        self.agents.decide(conversation.id, True, user="alice", wait=True, role="admin")
        self.assertEqual(len(self.clears()), 1)
        self.assertEqual(self.actions.status()["sessions"][0]["outcome"], "done")

    def test_a_non_admin_approval_is_refused_and_the_proposal_survives(self):
        _, conversation = self.full_log()
        # Alice was an admin when she read the card; her role was revoked before she decided.
        with self.assertRaisesRegex(hosted.AgentError, "only an admin"):
            self.agents.decide(conversation.id, True, user="alice", wait=True, role="operator")
        self.assertEqual(self.clears(), [])
        self.assertIsNotNone(conversation.awaiting)   # the refused approval decided nothing
        self.assertEqual(self.actions.status()["sessions"][0]["state"], "awaiting_approval")
        # A genuine admin can still decide the same card, and the clear runs exactly once.
        self.agents.decide(conversation.id, True, user="carol", wait=True, role="admin")
        self.assertEqual(len(self.clears()), 1)
        self.assertEqual(self.actions.status()["sessions"][0]["outcome"], "done")

    def test_a_repeated_or_stale_approval_never_clears_twice(self):
        _, conversation = self.full_log()
        card = dict(conversation.awaiting)
        self.agents.decide(conversation.id, True, user="alice", wait=True, role="admin",
                           proposal=card["id"], digest=card["digest"])
        self.assertEqual(len(self.clears()), 1)
        # The same decision again — the card is spent.
        with self.assertRaises(hosted.AgentConflict):
            self.agents.decide(conversation.id, True, user="alice", wait=True, role="admin",
                               proposal=card["id"], digest=card["digest"])
        self.assertEqual(len(self.clears()), 1)
        # The archived evidence of the one clear is preserved.
        session = self.actions.status()["sessions"][0]
        pre_clear = session["pre_clear_archive"]
        self.assertEqual(routine.file_sha256(pre_clear["path"]), pre_clear["sha256"])
        self.assertEqual(len(json.loads(Path(pre_clear["path"]).read_text())["events"]), 430)

    def test_a_stale_digest_is_refused_before_anything_happens(self):
        _, conversation = self.full_log()
        card = dict(conversation.awaiting)
        with self.assertRaises(hosted.AgentConflict):
            self.agents.decide(conversation.id, True, user="alice", wait=True, role="admin",
                               proposal=card["id"], digest="0" * 32)
        self.assertEqual(self.clears(), [])
        self.assertIsNotNone(conversation.awaiting)

    def test_a_failed_pre_clear_archive_never_clears(self):
        _, conversation = self.full_log()
        original = routine.Sweep._archive

        def broken(sweep, name, sel, when, label=""):
            if label == "-pre-clear":
                return {"error": "the archive disk is full", "events": 0, "complete": False}
            return original(sweep, name, sel, when, label=label)

        routine.Sweep._archive = broken
        self.addCleanup(setattr, routine.Sweep, "_archive", original)
        self.agents.decide(conversation.id, True, user="alice", wait=True, role="admin")
        session = self.actions.status()["sessions"][0]
        self.assertEqual((session["state"], session["outcome"]), ("not_run", "not_run"))
        self.assertIn("could not be archived whole", session["detail"])
        self.assertEqual(self.clears(), [])
        self.assertEqual(len(self.hub.events), 430)   # the fake log is preserved

    def test_a_changed_archive_is_blocked_before_a_proposal_reaches_anyone(self):
        self.sweep()
        self.fill(430)
        self.sweep()
        candidate = self.state()["candidates"][0]
        path = Path(candidate["archive"]["path"])
        path.write_bytes(path.read_bytes() + b" ")   # replaced between the sweep and the proposal
        self.assertEqual(self.actions.poll_once(), {"x9": "blocked"})
        session = self.actions.status()["sessions"][0]
        self.assertIn("has changed since it was written", session["detail"])
        self.assertEqual(self.agents.conversations, {})   # nobody is asked
        self.assertEqual(self.clears(), [])

    def test_without_full_access_it_is_blocked_and_says_why(self):
        self.agent_config.update({"ACCESS": "control"})
        self.sweep()
        self.fill(430)
        self.sweep()
        self.assertEqual(self.actions.poll_once(), {"x9": "blocked"})
        session = self.actions.status()["sessions"][0]
        self.assertIn("ACCESS=control", session["detail"])
        self.assertEqual(self.agents.conversations, {})
        self.assertIn("no clear proposed", self.alerts()[0])
        self.hub.targets["x9"]["access"] = "control"
        self.agent_config.update({"ACCESS": "full"})
        self.assertIn("access=control in bmc-targets.ini", self.actions._blocked("x9"))

    def test_routine_clear_grant_does_not_raise_chat_access(self):
        self.agent_config.update({"ACCESS": "control"})
        self.config.update({"ROUTINE_CLEAR_GRANT": "1"})
        session, conversation = self.full_log()
        self.assertEqual(conversation.kind, "routine")
        self.assertEqual(conversation.access, "control")
        self.agents.decide(conversation.id, True, user="alice", wait=True, role="admin")
        clears = [call for call in self.hub.calls if call[0] == "clear_event_log"]
        self.assertEqual(len(clears), 1)
        self.assertEqual(clears[0][2]["access"], "full")
        self.assertEqual(self.agent_config.load()["ACCESS"], "control")

    def test_revoked_routine_clear_grant_blocks_an_approved_proposal(self):
        self.agent_config.update({"ACCESS": "control"})
        self.config.update({"ROUTINE_CLEAR_GRANT": "1"})
        session, conversation = self.full_log()
        self.config.update({"ROUTINE_CLEAR_GRANT": "0"})
        self.agents.decide(conversation.id, True, user="alice", wait=True, role="admin")
        self.assertEqual(self.actions.status()["sessions"][0]["outcome"], "not_run")
        self.assertNotIn("clear_event_log", self.hub.tools())

    def test_an_undecided_proposal_expires_and_a_restart_does_not_resume_it(self):
        _, conversation = self.full_log()
        restarted = self.make()
        self.assertEqual(restarted.status()["sessions"][0]["state"], "expired")
        self.clock.sleep(routine.APPROVAL_TTL_S + 1)
        self.actions.poll_once()
        self.assertEqual(self.actions.status()["sessions"][0]["state"], "expired")
        self.assertIsNone(conversation.awaiting)
        self.assertNotIn("clear_event_log", self.hub.tools())

    def test_a_failed_clear_is_reported(self):
        _, conversation = self.full_log()
        original = self.hub.call

        def refuse(name, args, caller):
            if name == "clear_event_log":
                raise OSError("BMC refused")
            return original(name, args, caller)

        self.hub.call = refuse
        self.agents.decide(conversation.id, True, user="alice", wait=True, role="admin")
        session = self.actions.status()["sessions"][0]
        self.assertEqual(session["outcome"], "action_failed")
        self.assertIn("approved clear", self.alerts()[0])
        self.assertIn("not recovered (outcome action_failed)", self.actions.evaluation()["incomplete"][0]["reasons"])


class SelFullnessTest(RoutineCase):
    """The event log read through the real IPMI driver, when the BMC does not say how full it is."""

    def setUp(self):
        super().setUp()
        self.info_busy = False
        self.percent_text = None   # ipmitool's "Percent Used"; None: the fake log's own
        self.overflow = False
        fake = self.hub.call

        def runner(argv, env, timeout, stdin=None):
            if "info" in argv:
                if self.info_busy:
                    return subprocess.CompletedProcess(argv, 1, "", "Get SEL Info command failed: Node busy")
                used = self.percent_text or f"{self.hub.percent()}%"
                out = (f"Entries          : {len(self.hub.events)}\nPercent Used     : {used}\n"
                       f"Overflow         : {str(self.overflow).lower()}\n")
            else:
                out = "".join(f"{e['id']} | {e['date']} | {e['time']} | {e['sensor']} | {e['event']} | Asserted\n"
                              for e in self.hub.events[-int(argv[-1]):])
            return subprocess.CompletedProcess(argv, 0, out, "")

        driver = ipmi.IpmiDriver(dict(self.hub.targets["x9"], interface="lanplus"), runner=runner)

        def call(name, args, caller):
            if name == "get_event_log":
                return driver.event_log(args["last"]), []
            return fake(name, args, caller)

        self.hub.call = call

    def proposal(self):
        self.sweep()
        self.fill(430)
        self.sweep()
        self.assertEqual(self.actions.poll_once(), {"x9": "awaiting_approval"})
        return self.agents.get(self.actions.status()["sessions"][0]["conversation"])

    def decide(self, conversation, approve):
        self.agents.decide(conversation.id, approve, user="alice", wait=True, role="admin")
        return self.actions.status()["sessions"][0]

    def test_a_busy_sel_info_keeps_the_full_log_finding_and_the_refusal(self):
        self.decide(self.proposal(), False)
        self.info_busy = True
        self.sweep()
        self.assertTrue(self.state()["findings"]["x9:sel-full"]["unconfirmed"])
        self.info_busy = False
        self.sweep()
        self.assertNotIn("unconfirmed", self.state()["findings"]["x9:sel-full"])
        self.assertEqual(self.actions.poll_once(), {"x9": "proposed_this_episode"})
        self.assertEqual(len([text for text in self.alerts() if "x9: its BMC event log" in text]), 1)

    def test_an_approved_clear_is_not_run_when_fullness_is_unreadable(self):
        conversation = self.proposal()
        self.info_busy = True
        session = self.decide(conversation, True)
        self.assertEqual((session["state"], session["outcome"], session["recovered_at"]), ("not_run", "not_run", None))
        self.assertIn("did not say how full", session["detail"])
        self.assertNotIn("clear_event_log", self.hub.tools())

    def test_an_unknown_percentage_is_an_answer_and_does_not_hold_the_finding(self):
        self.overflow, self.percent_text = True, "unknown"
        self.sweep()
        self.assertIn("x9:sel-full", self.state()["findings"])
        self.overflow = False   # cleared by someone
        self.sweep()
        self.assertNotIn("x9:sel-full", self.state()["findings"])

    def test_a_log_no_longer_overflowed_needs_no_clear(self):
        self.overflow, self.percent_text = True, "unknown"
        self.sweep()
        self.assertEqual(self.actions.poll_once(), {"x9": "awaiting_approval"})
        conversation = self.agents.get(self.actions.status()["sessions"][0]["conversation"])
        self.overflow = False
        session = self.decide(conversation, True)
        self.assertEqual(session["outcome"], "not_needed")
        self.assertEqual(session["detail"], "The log is not overflowed now; nothing was done.")


class RoutineIntegrationTest(GatewayCase):
    """End to end on the fake X9: the timer's command, kvm-hub's API, an admin's approval, ipmitool."""

    def setUp(self):
        super().setUp()
        config = self.temp / "targets.ini"
        self.targets_ini = config
        config.write_text(config.read_text().replace("access = control", "access = full"))
        self.service.hub.targets = targets.load(str(config))["targets"]
        self.service.agents.config.update({"ACCESS": "full"})
        state = self.work.read_state()
        state.update(sel=[["12/14/2026", "08:00:00", "Fan #0x45", "Lower Non-critical going low", "Asserted"]],
                     sel_capacity=100)
        self.work.state.write_text(json.dumps(state))
        self.console_records = []
        self.web = self.fake_kvm_web()
        token = self.temp / "audit.token"
        token.write_text("internal-test-token\n")
        os.environ.update(KVM_ROUTINE_CONF=str(self.temp / "routine.conf"), KVM_AUDIT_TOKEN_PATH=str(token),
                          KVM_WEB_URL=self.web, KVM_AGENT_STATE=str(self.temp / "agent"))
        self.service.routine = routine.RoutineActions(self.service.hub, self.service.agents, self.temp / "agent")

    def fake_kvm_web(self):
        """kvm-web's POST /api/audit/internal: keeps what a local service would append to the audit log."""
        records = self.console_records

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                ok = (self.path == "/api/audit/internal"
                      and self.headers.get("X-KVM-Internal-Token") == "internal-test-token")
                if ok:
                    records.append(json.loads(body))
                self.send_response(200 if ok else 401)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}"

    def timer_run(self):
        """What kvm-routine.service runs, as a separate process."""
        result = subprocess.run([sys.executable, str(ROOT / "services/kvm-hub/hub.py"), "--config",
                                 str(self.targets_ini), "routine-sweep", "--trigger", "timer"],
                                env=dict(os.environ), capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def fill_sel(self, count):
        state = self.work.read_state()
        state["sel"] += [["12/15/2026", f"09:{n // 60:02d}:{n % 60:02d}", "Memory #0x02", "Correctable ECC",
                          "Asserted"] for n in range(count)]
        self.work.state.write_text(json.dumps(state))

    def test_the_sweep_finds_a_full_log_and_an_approved_clear_runs_and_is_scored(self):
        admin, op, viewer = {"Cookie": "session=admin"}, {"Cookie": "session=op"}, {"Cookie": "session=view"}
        self.assertEqual(self.json_request("GET", "/hub/api/routine")[0], 401)

        # Day 1: the timer's sweep sees a healthy log.
        first = self.timer_run()
        self.assertEqual(first["status"], "findings")   # the fake X9's FANA reads critical
        status, page = self.json_request("GET", "/hub/api/routine", headers=viewer)
        self.assertEqual((status, page["role"], page["last_run"]["id"]), (200, "viewer", first["id"]))
        self.assertTrue(page["enabled"])

        # The evaluation plan, then the "fault": the log fills up.
        # A time a little before, not "now" (unit-tested above): the sweep that detects the fault runs in
        # another process, and the wall clock may step back between the two (WSL steps it every 30 s).
        plan = {"server": "x9-lab", "expected_first_tests": ["read_bmc_events"],
                "fault_injected_at": routine.iso(time.time() - 10)}
        self.assertEqual(self.json_request("POST", "/hub/api/routine/plan", plan, viewer)[0], 403)
        self.assertEqual(self.json_request("POST", "/hub/api/routine/plan", plan, op)[0], 200)
        self.fill_sel(85)

        # Day 2: the timer's sweep finds it, archives it and files a candidate; it changes nothing.
        second = self.timer_run()
        self.assertEqual(second["summary"]["candidates"], 1)
        calls = [" ".join(call["argv"][-3:]) for call in self.work.read_state()["calls"]]
        self.assertNotIn("sel clear", " | ".join(calls))
        report = self.json_request("GET", f"/hub/api/routine/reports/{second['report']}", headers=viewer)[1]
        self.assertEqual(report["servers"][0]["sel"]["percent_used"], 86)
        self.assertEqual(report["servers"][0]["sel"]["new_event_count"], 85)
        self.assertEqual(len(report["servers"][0]["sel"]["new_events"]), 50)
        self.assertEqual(self.json_request("GET", "/hub/api/routine/reports/..%2Fagent.conf", headers=viewer)[0], 404)

        # kvm-hub turns the candidate into a proposal.
        self.assertEqual(self.service.routine.poll_once(), {"x9-lab": "awaiting_approval"})
        session = self.json_request("GET", "/hub/api/routine", headers=viewer)[1]["sessions"][0]
        conversation = self.json_request("GET", f"/hub/api/agent/conversations/{session['conversation']}",
                                         headers=viewer)[1]
        self.assertEqual(conversation["awaiting"]["name"], "clear_event_log")
        decide = {"conversation": session["conversation"], "approve": True,
                  "proposal": conversation["awaiting"]["id"], "digest": conversation["awaiting"]["digest"]}
        self.assertEqual(self.json_request("POST", "/hub/api/agent/decide", decide, viewer)[0], 403)
        self.assertEqual(self.json_request("POST", "/hub/api/agent/decide", decide, op)[0], 400)   # needs an admin
        self.assertEqual(self.work.read_state().get("sel_clears", 0), 0)
        self.assertEqual(self.json_request("POST", "/hub/api/agent/decide", decide, admin)[0], 200)
        session = self.wait_for(lambda: next((s for s in self.json_request("GET", "/hub/api/routine", headers=viewer)
                                              [1]["sessions"] if s["state"] not in ("awaiting_approval", "acting")),
                                             None))
        self.assertEqual(session["outcome"], "done", session.get("detail"))
        self.assertEqual(self.work.read_state()["sel_clears"], 1)

        # Recorded: the hub's audit log, the console's audit log, and the run for evaluation/score.py.
        audit = [json.loads(line) for line in self.work.audit.read_text().splitlines()]
        clear = [entry for entry in audit if entry["tool"] == "clear_event_log"]
        self.assertEqual(len(clear), 1)
        self.assertEqual(clear[0]["actor"], "routine:hosted-agent (approved by alice)")
        for tool in ("routine_sweep", "routine_plan", "routine_proposal", "agent_approval"):
            self.assertIn(tool, [entry["tool"] for entry in audit])
        routine_records = lambda: [r for r in self.console_records if r["source"] == "kvm-hub"]
        self.wait_for(lambda: len(routine_records()) == 3)   # posted just after the outcome is saved
        self.assertEqual([r["action"] for r in routine_records()], ["routine_sweep", "routine_sweep",
                                                                    "routine_action"])
        self.assertEqual(routine_records()[-1]["meta"]["outcome"], "done")
        # The hub's own audit records reach the console too (console_audit.forward), once each.
        self.wait_for(lambda: any(r["action"] == "clear_event_log" for r in self.console_records))
        tools = [r for r in self.console_records if r["source"] == "kvm-mcp"]
        cleared = [r for r in tools if r["action"] == "clear_event_log"]
        self.assertEqual(len(cleared), 1)
        self.assertEqual((cleared[0]["user"], cleared[0]["target"], cleared[0]["result"]),
                         ("routine:hosted-agent (approved by alice)", "x9-lab", "ok"))
        self.assertNotIn("routine_sweep", [r["action"] for r in tools])   # routine.py sends its own
        runs_file = self.temp / "runs.json"
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(hub.main(["routine-runs", "--state", str(self.temp / "agent" / routine.ACTIONS_FILE)]), 0)
        runs_file.write_text(output.getvalue())
        scored = subprocess.run([sys.executable, str(ROOT / "evaluation/score.py"), str(runs_file)],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(scored.returncode, 0, scored.stderr)
        result = json.loads(scored.stdout)
        self.assertEqual(result["summary"]["run_count"], 1, output.getvalue())
        self.assertTrue(result["runs"][0]["first_test_correct"])
        self.assertEqual(result["runs"][0]["outcome"], "done")

        # Day 3: the log is fine again, so the finding clears and nothing is proposed.
        third = self.timer_run()
        self.assertEqual(third["summary"]["candidates"], 0)
        self.assertNotIn("x9-lab:sel-full", [f["id"] for f in self.json_request("GET", "/hub/api/routine",
                                                                                 headers=viewer)[1]["findings"]])

    def test_an_event_after_the_proposal_voids_the_approval_end_to_end(self):
        admin, viewer = {"Cookie": "session=admin"}, {"Cookie": "session=view"}
        self.timer_run()   # day 1: a healthy log
        self.fill_sel(85)
        self.timer_run()   # day 2: the sweep archives the 86-entry log and files the candidate
        self.assertEqual(self.service.routine.poll_once(), {"x9-lab": "awaiting_approval"})
        session = self.json_request("GET", "/hub/api/routine", headers=viewer)[1]["sessions"][0]
        conversation = self.json_request("GET", f"/hub/api/agent/conversations/{session['conversation']}",
                                         headers=viewer)[1]
        self.fill_sel(1)   # one more entry arrives before anyone decides
        decide = {"conversation": session["conversation"], "approve": True,
                  "proposal": conversation["awaiting"]["id"], "digest": conversation["awaiting"]["digest"]}
        self.assertEqual(self.json_request("POST", "/hub/api/agent/decide", decide, admin)[0], 200)
        session = self.wait_for(lambda: next((s for s in self.json_request("GET", "/hub/api/routine",
                                                                           headers=viewer)[1]["sessions"]
                                              if s["state"] not in ("awaiting_approval", "acting")), None))
        self.assertEqual(session["outcome"], "not_run", session.get("detail"))
        self.assertIn("changed since the archive", session["detail"])
        state = self.work.read_state()
        self.assertEqual(state.get("sel_clears", 0), 0)   # no clear on drift
        self.assertEqual(len(state["sel"]), 87)           # the log is preserved, the new entry with it
        # The changed log was still archived whole at the decision boundary: no evidence is lost.
        pre_clear = sorted((self.temp / "agent" / "routine" / "sel" / "x9-lab").glob("*-pre-clear.json"))
        self.assertEqual(len(pre_clear), 1)
        self.assertEqual(len(json.loads(pre_clear[0].read_text())["events"]), 87)

    def test_settings_and_a_manual_sweep_from_the_servers_page(self):
        admin, op = {"Cookie": "session=admin"}, {"Cookie": "session=op"}
        off = {"ENABLED": False}
        self.assertEqual(self.json_request("PUT", "/hub/api/routine/settings", off, op)[0], 403)
        status, result = self.json_request("PUT", "/hub/api/routine/settings", off, admin)
        self.assertEqual((status, result["settings"]["ENABLED"]), (200, "0"))
        self.assertEqual(self.json_request("PUT", "/hub/api/routine/settings", {"SEL_CLEAR": "now"}, admin)[0], 400)
        self.assertEqual(self.timer_run()["status"], "skipped")
        self.assertEqual(self.json_request("POST", "/hub/api/routine/run", {}, op)[0], 202)
        page = self.wait_for(lambda: (lambda p: p if p["last_run"] and not p["running"] else None)(
            self.json_request("GET", "/hub/api/routine", headers=op)[1]))
        self.assertEqual(page["last_run"]["trigger"], "manual:bob")
        self.assertFalse(page["enabled"])
        self.assertEqual(page["last_manual"]["status"], "findings")


if __name__ == "__main__":
    unittest.main()
