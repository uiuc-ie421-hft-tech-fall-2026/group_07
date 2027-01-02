"""Fan tuning (D4): the rule-based suggestion, the sidecar's /thermal-tuning, and the hub's plans.

The controller is the real one (services/kvm-bmc/fans.py) with the dry-run backend, fed sensor
snapshots on a fake clock; the sidecar is its real HTTP handler on a loopback port. The hub side
goes through the real AgentHost approval and the real kvm-mcp Hub, and the /hub/api/thermal routes
through a running kvm-hub (test_hub_gateway's GatewayCase).
"""

from http.server import ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/kvm-bmc"))
sys.path.insert(0, str(ROOT / "services/kvm-mcp"))
sys.path.insert(0, str(ROOT / "services/kvm-hub"))

import fans  # noqa: E402
import tuning  # noqa: E402
import agent as hosted  # noqa: E402
from ipmi import IpmiError  # noqa: E402
import server as mcp  # noqa: E402
import thermal_tuning  # noqa: E402

spec = importlib.util.spec_from_file_location("bmc_sidecar_for_tuning", ROOT / "services/kvm-bmc/main.py")
sidecar_main = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sidecar_main)

START = 1_800_000_000.0


class Clock:
    def __init__(self, now=START):
        self.now = now

    def __call__(self):
        return self.now


# What two boards' BMCs report (mc guid, fru print 0): the X10 the hub manages and the X9 on the bench.
X10 = {"bmc": {"manufacturer": "Supermicro", "guid": "a10a10a1-0000-4000-8000-000000000010"},
       "fru": {"Board Mfg": "Supermicro", "Board Product": "X10DRU-i+", "Board Serial": "ZM15BS000222"}}
X9 = {"bmc": {"manufacturer": "Supermicro", "guid": "a9a9a9a9-0000-4000-8000-000000000009"},
      "fru": {"Board Mfg": "Supermicro", "Board Product": "X9DRi-LN4+", "Board Serial": "VM12AS000111",
              "Product Serial": "0123456789"}}
HOSTS = {"x10": "10.0.0.10", "x9": "10.0.0.9"}


class InventoryClient:
    """The sidecar's BMC client, reduced to the inventory section its /identity reads."""

    def __init__(self, inventory):
        self.inventory = inventory

    def dump_sections(self):
        return [("inventory", lambda: self.inventory)]


def sidecar_cache(board="x10"):
    """A sidecar cache whose BMC is `board`; point() moves it to the other board, as editing bmc.conf
    and restarting kvm-bmc would."""
    cache = sidecar_main.SnapshotCache({"enabled": True, "poll_interval_s": 3, "prefer": "ipmi", "host": HOSTS[board]},
                                       client_factory=lambda _config: InventoryClient({"x10": X10, "x9": X9}[board]))

    def point(name):
        cache.config["host"] = HOSTS[name]
        cache.client.inventory = {"x10": X10, "x9": X9}[name]

    cache.point = point
    return cache


def sensor(sensor_id, value, unit="Cel", status="ok", name=None, **extra):
    return {"id": sensor_id, "name": name or sensor_id, "value": value, "unit": unit, "status": status, **extra}


class Feed:
    """A controller fed one snapshot per 30 s on a shared fake clock."""

    def __init__(self, clock=None, fan_min_duty=20, mode="auto", control=True):
        self.clock = clock or Clock()
        self.backend = fans.DryRunBackend()
        config = {"enabled": True, "fan_control": control, "fan_min_duty": fan_min_duty,
                  "fan_zones": fans.parse_zones(None)}
        self.controller = fans.FanController(config, backend=self.backend, clock=self.clock, wall=self.clock,
                                             state_path="")
        if mode != "advise":
            self.controller.set_policy(mode=mode, admin=True)

    def run(self, count, cpu=45, disk=35, system=28, dimm=40, status="ok", fan=900):
        for _ in range(count):
            self.clock.now += 30
            self.controller.tick({"reachable": True, "stale": False, "observed_at": "now", "sensors": [
                sensor("cpu1", cpu, name="CPU1 Temp", status=status), sensor("cpu2", cpu - 2, name="CPU2 Temp"),
                sensor("dimm", dimm, name="P1-DIMMA1 Temp"), sensor("nvme0", disk, name="NVMe0 Temp"),
                sensor("sys", system, name="System Temp"), sensor("fan1", fan, unit="RPM", name="FAN1"),
                sensor("fana", fan, unit="RPM", name="FANA")]})

    def propose(self):
        data = self.controller.tuning_data()
        return tuning.propose(data["samples"], data["policy"])


class ProposerTest(unittest.TestCase):
    def test_too_little_history_suggests_nothing(self):
        feed = Feed()
        feed.run(5)
        result = feed.propose()
        self.assertEqual((result["status"], result["changes"]), ("not_enough_data", {}))
        self.assertIn("Only 5 samples", result["reasons"][0])

    def test_a_class_at_its_limit_gets_a_lower_target(self):
        feed = Feed()
        feed.run(10, cpu=60)
        feed.run(15, cpu=86)        # CPU limit 85
        result = feed.propose()
        self.assertEqual(result["status"], "change")
        self.assertEqual(result["changes"], {"targets": {"cpu": 65}})
        self.assertFalse(result["loosens"])
        self.assertIn("reached its 85 °C limit", result["reasons"][0])
        cpu = result["summary"]["classes"]["cpu"]
        self.assertEqual((cpu["max"], cpu["at_limit"], cpu["target"]), (86, 15, 70))

    def test_a_class_that_keeps_running_hot_near_its_limit_gets_a_lower_target(self):
        feed = Feed()
        feed.run(10, cpu=72)
        feed.run(15, cpu=81)        # over the 70 °C target, 4 °C under the limit
        self.assertEqual(feed.propose()["changes"], {"targets": {"cpu": 65}})
        feed = Feed()
        feed.run(25, cpu=74)        # over target but far from the limit: the controller copes
        self.assertEqual(feed.propose()["status"], "no_change")

    def test_targets_never_go_under_the_lowest_allowed(self):
        feed = Feed()
        feed.controller.set_policy(targets={"disk": 30})      # the lowest a target may be
        feed.run(25, disk=61)       # disk limit 60
        result = feed.propose()
        self.assertEqual(result["changes"], {})
        self.assertIn("already at the lowest allowed (30 °C)", result["warnings"][0])

    def test_a_raised_target_that_runs_hot_goes_back_to_the_default(self):
        feed = Feed()
        feed.controller.set_policy(targets={"cpu": 75}, admin=True)
        feed.run(25, cpu=86)
        self.assertEqual(feed.propose()["changes"], {"targets": {"cpu": 70}})

    def test_everything_far_below_target_at_the_floor_suggests_the_quieter_profile(self):
        feed = Feed()
        feed.run(25, cpu=48)
        result = feed.propose()
        self.assertEqual((result["status"], result["changes"]), ("change", {"profile": "quiet"}))
        self.assertTrue(result["loosens"])
        self.assertIn("lowers the floor to 20 %", result["reasons"][0])
        self.assertEqual(result["summary"]["zones"]["0"]["at_floor_pct"], 100)
        # From cool, one step: balanced.
        feed = Feed()
        feed.controller.set_policy(profile="cool")
        feed.run(25, cpu=40, disk=28, system=25, dimm=33)
        self.assertEqual(feed.propose()["changes"], {"profile": "balanced"})

    def test_a_quieter_profile_is_not_suggested_when_fan_min_duty_holds_the_floor_or_it_runs_warm(self):
        feed = Feed(fan_min_duty=30)
        feed.run(25, cpu=48)
        result = feed.propose()
        self.assertEqual(result["status"], "no_change")
        self.assertIn("FAN_MIN_DUTY=30", result["warnings"][0])
        feed = Feed()
        feed.run(25, cpu=63)        # quiet's 75 °C target would leave 12 °C, more than the 10 needed
        self.assertEqual(feed.propose()["changes"], {"profile": "quiet"})
        feed = Feed()
        feed.run(25, cpu=67)        # quiet would put it 8 °C under its target: not enough margin
        self.assertEqual(feed.propose()["status"], "no_change")

    def test_a_lowered_target_that_keeps_the_fans_up_for_nothing_is_raised_towards_the_default(self):
        feed = Feed()
        feed.controller.set_policy(targets={"cpu": 50})
        feed.run(25, cpu=53)        # over its lowered target, so zone 0 works above the floor
        result = feed.propose()
        self.assertEqual(result["changes"], {"targets": {"cpu": 55}})
        self.assertTrue(result["loosens"])
        self.assertIn("under its built-in 70 °C target", result["reasons"][0])
        self.assertGreater(result["summary"]["zones"]["0"]["working_pct"], 50)
        feed = Feed()
        feed.controller.set_policy(targets={"cpu": 50})
        feed.run(25, cpu=62)        # within 10 °C of the built-in target: keep the lower one
        self.assertEqual(feed.propose()["changes"], {})

    def test_only_history_since_the_last_policy_change_counts(self):
        feed = Feed()
        feed.run(25, cpu=86)
        feed.controller.set_policy(targets={"cpu": 65})
        feed.run(5, cpu=60)
        result = feed.propose()
        self.assertEqual(result["status"], "not_enough_data")
        self.assertEqual(result["summary"]["samples"], 5)

    def test_a_critical_sensor_is_a_hardware_warning_not_a_tuning_reason(self):
        feed = Feed()
        feed.run(25, cpu=48, status="crit")
        result = feed.propose()
        self.assertEqual(result["changes"], {})
        self.assertIn("hardware matter", result["warnings"][0])

    def test_advise_mode_says_the_temperatures_are_the_bmcs(self):
        feed = Feed(mode="advise")
        feed.run(25, cpu=86)
        result = feed.propose()
        self.assertEqual(result["changes"], {"targets": {"cpu": 65}})
        self.assertIn("advise mode", result["warnings"][0])

    def test_check_reports_limits_and_incidents_since_a_time(self):
        feed = Feed()
        feed.run(10, cpu=60)
        since = int(feed.clock.now)
        feed.run(10, cpu=60)
        data = feed.controller.tuning_data()
        self.assertEqual(tuning.check(data["samples"], data["incidents"], since)["status"], "in_bounds")
        self.assertEqual(tuning.check(data["samples"], data["incidents"], int(feed.clock.now))["status"],
                         "not_enough_data")
        feed.run(1, cpu=86)
        feed.run(4, cpu=60)
        data = feed.controller.tuning_data()
        check = tuning.check(data["samples"], data["incidents"], since)
        self.assertEqual(check["status"], "out_of_bounds")
        self.assertTrue(any("CPU zone at 100 %" in problem for problem in check["problems"]))


class SidecarRouteTest(unittest.TestCase):
    def serve(self, feed, cache=None):
        cache = cache or sidecar_cache()
        server = ThreadingHTTPServer(("127.0.0.1", 0), sidecar_main.handler_for(cache, feed.controller))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 1)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def get(self, url):
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            return error.code, None

    def test_thermal_tuning_answers_the_suggestion_and_a_check(self):
        feed = Feed()
        feed.run(25, cpu=86)
        base = self.serve(feed)
        status, body = self.get(base + "/thermal-tuning")
        self.assertEqual(status, 200)
        self.assertEqual(body["proposal"]["changes"], {"targets": {"cpu": 65}})
        self.assertEqual(body["history"]["points"], 25)
        self.assertNotIn("check", body)
        status, body = self.get(base + f"/thermal-tuning?since={int(START)}")
        self.assertEqual((status, body["check"]["status"]), (200, "out_of_bounds"))
        for bad in ("?since=abc", "?since=-1", "?other=1", "?since=1&x=2"):
            with self.subTest(bad=bad):
                self.assertEqual(self.get(base + "/thermal-tuning" + bad)[0], 400)

    def test_identity_reports_the_bmc_address_and_the_boards_own_identity(self):
        cache = sidecar_cache("x9")
        base = self.serve(Feed(), cache)
        status, body = self.get(base + "/identity")
        self.assertEqual(status, 200)
        self.assertEqual({key: body[key] for key in ("host", "board", "manufacturer", "serial", "guid")},
                         {"host": "10.0.0.9", "board": "X9DRi-LN4+", "manufacturer": "Supermicro",
                          "serial": "VM12AS000111", "guid": X9["bmc"]["guid"]})
        cache.point("x10")      # read fresh every time
        self.assertEqual(self.get(base + "/identity")[1]["board"], "X10DRU-i+")
        self.assertEqual(self.get(base + "/identity?x=1")[0], 400)
        # Redfish's inventory names the same things; placeholder serials name nothing.
        self.assertEqual(sidecar_main.identity_from_inventory({
            "service": {"UUID": "r-1"}, "system": {"Manufacturer": "Supermicro", "Model": "X10DRU-i+",
                                                   "SerialNumber": "To be filled by O.E.M."},
            "chassis": {"SerialNumber": "C123"}}),
            {"board": "X10DRU-i+", "manufacturer": "Supermicro", "serial": "C123", "guid": "r-1"})

        class Broken:
            def dump_sections(self):
                def fail():
                    raise sidecar_main.ProbeError("no answer")
                return [("inventory", fail)]
        cache.client = Broken()
        status, _ = self.get(base + "/identity")
        self.assertEqual(status, 503)

    def test_auto_refused_for_an_unknown_duty_write_answers_409_with_the_reason(self):
        class Refusing(fans.DryRunBackend):
            def check_control(self):
                raise fans.FanError("the ipmi driver has no fan commands")
        controller = fans.FanController({"enabled": True, "fan_control": True}, backend=Refusing(), state_path="")
        cache = sidecar_main.SnapshotCache({"enabled": True, "poll_interval_s": 3})
        server = ThreadingHTTPServer(("127.0.0.1", 0), sidecar_main.handler_for(cache, controller))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        request = urllib.request.Request(f"http://127.0.0.1:{server.server_port}/thermal-policy",
                                         data=json.dumps({"mode": "auto", "admin": True}).encode(), method="POST")
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=2)
        self.assertEqual(caught.exception.code, 409)
        self.assertEqual(json.load(caught.exception),
                         {"error": "fan_duty_unsupported", "detail": "the ipmi driver has no fan commands"})


class TunerCase(unittest.TestCase):
    """The hub's tuner against a real sidecar on loopback, sharing the controller's clock."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.clock = Clock()
        self.feed = Feed(self.clock)
        self.cache = sidecar_cache("x10")
        server = ThreadingHTTPServer(("127.0.0.1", 0), sidecar_main.handler_for(self.cache, self.feed.controller))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.sidecar = thermal_tuning.Sidecar(f"http://127.0.0.1:{server.server_port}")
        targets = {name: {"host": host, "access": "control", "driver": "auto", "description": ""}
                   for name, host in HOSTS.items()}
        self.hub = mcp.Hub({"hub": {"audit_log": str(self.dir / "audit.jsonl")}, "targets": targets})
        self.hub.console_audit = None
        self.config = hosted.AgentConfig(self.dir / "agent.conf", keys_path=self.dir / "keys.json")
        self.agents = hosted.AgentHost(self.hub, self.config, state_dir=self.dir / "agent")
        self.tuner = self.make()

    def make(self):
        return thermal_tuning.ThermalTuner(self.hub, self.agents, self.dir / "agent", sidecar=self.sidecar,
                                           clock=self.clock, settle_s=600)

    def audit(self):
        try:
            return [json.loads(line) for line in (self.dir / "audit.jsonl").read_text().splitlines()]
        except OSError:
            return []

    def approve(self, plan, user="alice", role="admin", approve=True):
        return self.agents.decide(plan["conversation"], approve, user=user, wait=True, role=role)

    def policy(self):
        return self.feed.controller.policy()


class TunerTest(TunerCase):
    def test_host_alone_cannot_choose_between_different_management_routes(self):
        target = self.hub.targets["x10"]
        for change in ({"ipmi_port": 6623}, {"redfish": "https://other.invalid"}):
            self.hub.targets["other"] = dict(target, **change)
            for name in ("x10", "other"):
                with self.assertRaises(thermal_tuning.TuningError):
                    self.tuner.machine(name)

    def test_mode_off_refuses_proposals_but_suggestions_read(self):
        self.feed.run(25, cpu=86)
        suggestion = self.tuner.suggest("bob")
        self.assertFalse(suggestion["mode_enabled"])
        self.assertEqual(suggestion["suggestion"]["changes"], {"targets": {"cpu": 65}})
        with self.assertRaises(thermal_tuning.TuningError) as caught:
            self.tuner.propose("bob")
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(self.policy()["targets"], {})

    def test_nothing_to_propose_is_refused(self):
        self.tuner.set_mode(True, "alice")
        self.feed.run(5)
        with self.assertRaises(thermal_tuning.TuningError) as caught:
            self.tuner.propose("bob")
        self.assertIn("Only 5 samples", str(caught.exception))

    def test_an_admin_approves_a_cooler_target_it_is_applied_and_verified(self):
        self.tuner.set_mode(True, "alice")
        self.feed.run(25, cpu=86)
        plan = self.tuner.propose("agent", note="CPU1 hit its limit under the nightly build.")
        self.assertEqual((plan["state"], plan["changes"], plan["loosens"]),
                         ("awaiting_approval", {"targets": {"cpu": 65}}, False))
        self.assertEqual(plan["before"], {"profile": "balanced", "targets": {}})
        conversation = self.agents.get(plan["conversation"])
        self.assertEqual(conversation.kind, "thermal")
        self.assertEqual((conversation.awaiting["name"], conversation.awaiting["level"]), ("apply_thermal_plan", "full"))
        text = conversation.events[1]["text"]
        self.assertIn("Server: x10 (Supermicro X10DRU-i+, GUID a10a10a1-", text)
        self.assertIn("(x10)", conversation.awaiting["title"])
        self.assertEqual((plan["machine"]["target"], plan["machine"]["board"]), ("x10", "X10DRU-i+"))
        self.assertIn("CPU target: built-in -> 65 °C", text)
        self.assertIn("nightly build", text)
        self.assertIn("tightens cooling", text)
        # An operator cannot approve; nothing changes.
        with self.assertRaises(hosted.AgentError):
            self.approve(plan, "bob", "operator")
        self.assertEqual(self.policy()["targets"], {})
        # Nor can the tool apply an unapproved plan.
        with self.assertRaises(IpmiError):
            self.hub.call("apply_thermal_plan", {"plan": plan["id"]}, caller={"name": "x", "access": "full"})
        self.approve(plan)
        plan = self.tuner.get(plan["id"])
        self.assertEqual(plan["state"], "settling")
        self.assertEqual(self.policy()["targets"], {"cpu": 65})
        applied = [entry for entry in self.audit() if entry["tool"] == "apply_thermal_plan"]
        self.assertEqual([(entry["actor"], entry["ok"]) for entry in applied],
                         [("x", False), ("thermal-tuning (approved by alice)", True)])
        # Not checked before the window ends; afterwards, in bounds.
        self.feed.run(10, cpu=66)
        self.assertEqual(self.tuner.poll_once(), [])
        self.feed.run(15, cpu=66)
        self.assertEqual(self.tuner.poll_once(), [plan["id"]])
        plan = self.tuner.get(plan["id"])
        self.assertEqual((plan["state"], plan["verification"]["status"]), ("verified", "in_bounds"))
        tools = [entry["tool"] for entry in self.audit()]
        self.assertEqual([t for t in tools if t.startswith("thermal")],
                         ["thermal_tuning_mode", "thermal_proposal", "thermal_verify"])
        # A rollback is a new plan back to the built-in target, approved the same way.
        rollback = self.tuner.rollback(plan["id"], "bob")
        self.assertEqual((rollback["kind"], rollback["changes"], rollback["loosens"]),
                         ("rollback", {"targets": {"cpu": None}}, True))
        self.approve(rollback)
        self.assertEqual(self.policy()["targets"], {})

    def test_a_quieter_profile_that_lets_a_sensor_reach_its_limit_is_reverted(self):
        self.tuner.set_mode(True, "alice")
        self.feed.run(25, cpu=48)
        plan = self.tuner.propose("bob")
        self.assertEqual((plan["changes"], plan["loosens"]), ({"profile": "quiet"}, True))
        self.assertIn("puts the previous policy back by itself", self.agents.get(plan["conversation"]).events[1]["text"])
        self.approve(plan)
        self.assertEqual(self.policy()["profile"], "quiet")
        self.feed.run(10, cpu=70)
        self.feed.run(1, cpu=86)       # past the CPU limit: zone 0 at 100 %
        self.feed.run(10, cpu=70)
        self.assertEqual(self.tuner.poll_once(), [plan["id"]])
        plan = self.tuner.get(plan["id"])
        self.assertEqual(plan["state"], "reverted")
        self.assertEqual(self.policy()["profile"], "balanced")
        self.assertIn("previous policy is back", plan["detail"])
        self.assertTrue(any(entry["tool"] == "thermal_revert" and entry["ok"] for entry in self.audit()))
        self.assertTrue(any("let a sensor reach its limit" in alert["text"] for alert in self.agents.alerts()))
        with self.assertRaises(thermal_tuning.TuningError):
            self.tuner.verify(plan["id"], "bob")       # reverted is final

    def test_a_revert_preserves_a_preexisting_target_override(self):
        # The sidecar merges posted targets: restoring exactly means writing the full before-state,
        # including an owner override that predates the plan — never dropping it, never keeping
        # an override the plan itself added.
        self.tuner.set_mode(True, "alice")
        self.feed.controller.set_policy(targets={"cpu": 60}, admin=True)
        self.feed.run(25, cpu=48)
        plan = self.tuner.propose("bob")
        self.assertEqual(plan["changes"], {"profile": "quiet"})
        self.assertEqual(plan["before"]["targets"], {"cpu": 60})
        self.approve(plan)
        self.feed.run(10, cpu=70)
        self.feed.run(1, cpu=86)       # past the CPU limit: zone 0 at 100 %
        self.feed.run(10, cpu=70)
        self.assertEqual(self.tuner.poll_once(), [plan["id"]])
        plan = self.tuner.get(plan["id"])
        self.assertEqual(plan["state"], "reverted")
        self.assertEqual(self.policy()["profile"], "balanced")
        self.assertEqual(self.policy()["targets"], {"cpu": 60})
        self.assertTrue(any(entry["tool"] == "thermal_revert" and entry["ok"] for entry in self.audit()))

    def test_an_intervening_owner_edit_blocks_the_rollback(self):
        # The rollback's inversion is only honest when the live policy still is the applied one:
        # after an owner edit, absolute before-values could loosen a class the plan never touched.
        self.tuner.set_mode(True, "alice")
        self.feed.run(25, cpu=86)
        plan = self.tuner.propose("bob")
        self.approve(plan)
        self.feed.controller.set_policy(targets={"dimm": 50}, admin=True)
        with self.assertRaises(thermal_tuning.TuningError) as raised:
            self.tuner.rollback(plan["id"], "carol")
        self.assertIn("changed since this plan was applied", str(raised.exception))
        self.assertEqual((self.policy()["targets"] or {}).get("dimm"), 50)

    def test_a_revert_clears_a_target_override_the_plan_itself_added(self):
        # A rollback plan re-applies earlier values: an override the original plan introduced
        # is named in the revert body with a null value, clearing it back to default.
        self.tuner.set_mode(True, "alice")
        self.feed.run(25, cpu=86)
        plan = self.tuner.propose("bob")
        self.assertEqual(plan["changes"].get("targets"), {"cpu": 65})
        self.approve(plan)
        self.assertEqual(self.policy()["targets"], {"cpu": 65})
        rollback = self.tuner.rollback(plan["id"], "carol") if hasattr(self.tuner, "rollback") else None
        if rollback is None:
            self.skipTest("no hub-level rollback helper")
        self.approve(rollback)
        rollback = self.tuner.get(rollback["id"])
        if rollback["state"] == "settling":
            self.feed.run(21, cpu=70)
            self.tuner.poll_once()
            rollback = self.tuner.get(rollback["id"])
        self.assertEqual(self.policy()["targets"], {})

    def test_an_intervening_owner_edit_blocks_the_revert_and_stays_visible(self):
        self.tuner.set_mode(True, "alice")
        self.feed.run(25, cpu=48)
        plan = self.tuner.propose("bob")
        self.assertEqual((plan["changes"], plan["loosens"]), ({"profile": "quiet"}, True))
        self.approve(plan)
        self.assertEqual(self.policy()["profile"], "quiet")
        # The owner edits the policy directly after the plan applied: the controller no longer
        # carries what the plan put there.
        self.feed.controller.set_policy(targets={"cpu": 55}, admin=True)
        self.feed.run(10, cpu=70)
        self.feed.run(1, cpu=86)       # past the CPU limit: zone 0 at 100 %
        self.feed.run(10, cpu=70)
        self.assertEqual(self.tuner.poll_once(), [plan["id"]])
        plan = self.tuner.get(plan["id"])
        # The revert must not overwrite the owner's edit: no reverted state, policy untouched.
        self.assertEqual(plan["state"], "out_of_bounds")
        self.assertEqual((self.policy()["targets"] or {}).get("cpu"), 55)
        self.assertIn("intervening edit", plan["detail"])
        reverts = [entry for entry in self.audit() if entry["tool"] == "thermal_revert"]
        self.assertEqual([(entry["ok"]) for entry in reverts], [False])
        self.assertTrue(any("could not be" in alert["text"] for alert in self.agents.alerts()),
                        "the failed revert stays visible as an alert")

    def test_a_settling_plan_survives_a_restart_across_the_recheck_interval(self):
        self.tuner.set_mode(True, "alice")
        self.feed.run(25, cpu=86)
        plan = self.tuner.propose("bob")
        self.approve(plan)
        self.assertEqual(self.tuner.get(plan["id"])["state"], "settling")
        # Half the settling window passes, then the hub restarts: only waiting/applying plans are
        # dropped on load; a settling plan keeps its evidence window.
        self.feed.run(10, cpu=66)
        self.tuner = self.make()
        plan = self.tuner.get(plan["id"])
        self.assertEqual(plan["state"], "settling")
        self.assertEqual(self.tuner.poll_once(), [])
        self.feed.run(15, cpu=66)
        self.assertEqual(self.tuner.poll_once(), [plan["id"]])
        plan = self.tuner.get(plan["id"])
        self.assertEqual((plan["state"], plan["verification"]["status"]), ("verified", "in_bounds"))

    def test_an_undecided_plan_expires_after_the_approval_timeout(self):
        self.tuner.set_mode(True, "alice")
        self.feed.run(25, cpu=86)
        plan = self.tuner.propose("bob")
        self.assertEqual(plan["state"], "awaiting_approval")
        # Just before the timeout the plan is still decidable; just after, it is expired.
        self.clock.now += self.tuner.approval_ttl - 60
        self.tuner.poll_once()
        self.assertEqual(self.tuner.get(plan["id"])["state"], "awaiting_approval")
        self.clock.now += 120
        self.tuner.poll_once()
        expired = self.tuner.get(plan["id"])
        self.assertEqual(expired["state"], "expired")
        with self.assertRaises(IpmiError):
            self.hub.call("apply_thermal_plan", {"plan": plan["id"]}, caller={"name": "x", "access": "full"})
        self.assertEqual(self.policy()["targets"], {})

    def stranded_approval(self):
        """Approve a plan while the apply never starts, as the crash window in decided() leaves it:
        state "approved" with nothing sent to the sidecar."""
        self.tuner.set_mode(True, "alice")
        self.feed.run(25, cpu=86)
        plan = self.tuner.propose("bob")
        real = self.hub.call

        def dropped(name, arguments, caller=None):
            if name == "apply_thermal_plan":
                return {}, []
            return real(name, arguments, caller=caller)

        with mock.patch.object(self.hub, "call", dropped):
            self.approve(plan)
        self.assertEqual(self.tuner.get(plan["id"])["state"], "approved")
        self.assertEqual(self.policy()["targets"], {})
        return plan

    def test_an_approved_plan_that_was_never_applied_expires(self):
        plan = self.stranded_approval()
        # Inside the timeout it can still be applied; past it the approval is no standing permission.
        self.clock.now += self.tuner.approval_ttl + 60
        self.tuner.poll_once()
        self.assertEqual(self.tuner.get(plan["id"])["state"], "expired")
        with self.assertRaises(IpmiError):
            self.hub.call("apply_thermal_plan", {"plan": plan["id"]}, caller={"name": "x", "access": "full"})
        self.assertEqual(self.policy()["targets"], {})

    def test_apply_itself_refuses_an_expired_approval(self):
        plan = self.stranded_approval()
        self.clock.now += self.tuner.approval_ttl + 60
        with self.assertRaises(IpmiError):
            self.tuner.apply(plan["id"])
        self.assertEqual(self.tuner.get(plan["id"])["state"], "expired")
        self.assertEqual(self.policy()["targets"], {})

    def test_a_restart_expires_an_approved_but_unapplied_plan(self):
        plan = self.stranded_approval()
        restarted = self.make()
        self.assertEqual(restarted.get(plan["id"])["state"], "expired")
        with self.assertRaises(IpmiError):
            restarted.apply(plan["id"])
        self.assertEqual(self.policy()["targets"], {})

    def test_a_decision_in_flight_never_resurrects_a_superseded_plan(self):
        self.tuner.set_mode(True, "alice")
        self.feed.run(25, cpu=86)
        plan = self.tuner.propose("bob")
        # A decision that passed the awaiting_approval check and then paused — the other side of
        # the race with a newer proposal superseding it.
        entered, release = threading.Event(), threading.Event()
        original = self.tuner.clock
        calls = []

        def clock():
            if not calls:
                calls.append(1)
                entered.set()
                release.wait(10)
            return original()

        self.tuner.clock = clock
        decider = threading.Thread(target=self.tuner.decided, args=(plan["id"], True, "alice"), daemon=True)
        decider.start()
        self.assertTrue(entered.wait(10))
        self.tuner.propose("bob")
        self.assertEqual(self.tuner.get(plan["id"])["state"], "superseded")
        release.set()
        decider.join(10)
        self.assertFalse(decider.is_alive())
        # The late approval writes nothing: the plan stays superseded and nothing reaches the sidecar.
        self.assertEqual(self.tuner.get(plan["id"])["state"], "superseded")
        self.assertEqual(self.policy()["targets"], {})
        self.assertEqual([entry for entry in self.audit() if entry["tool"] == "apply_thermal_plan"], [])

    def test_missing_telemetry_never_counts_as_a_successful_tune(self):
        self.tuner.set_mode(True, "alice")
        self.feed.run(25, cpu=86)
        plan = self.tuner.propose("bob")
        self.approve(plan)
        # The window passes with no new samples at all (telemetry gone): the check cannot pass.
        self.clock.now += plan["settle_s"] + 60
        self.assertEqual(self.tuner.poll_once(), [plan["id"]])
        plan = self.tuner.get(plan["id"])
        self.assertEqual((plan["state"], plan["verification"]["status"]), ("unverified", "not_enough_data"))
        self.assertNotEqual(plan["state"], "verified")
        # When telemetry returns and stays in bounds, the later check can verify.
        self.feed.run(15, cpu=66)
        self.tuner.verify(plan["id"], "bob")
        plan = self.tuner.get(plan["id"])
        self.assertEqual((plan["state"], plan["verification"]["status"]), ("verified", "in_bounds"))

    def test_a_tightening_plan_out_of_bounds_alerts_but_keeps_the_change(self):
        self.tuner.set_mode(True, "alice")
        self.feed.run(25, cpu=86)
        plan = self.tuner.propose("bob")
        self.approve(plan)
        self.feed.run(25, cpu=86)
        self.tuner.poll_once()
        plan = self.tuner.get(plan["id"])
        self.assertEqual(plan["state"], "out_of_bounds")
        self.assertEqual(self.policy()["targets"], {"cpu": 65})
        self.assertTrue(any(f"plan {plan['id']}" in alert["text"] for alert in self.agents.alerts()))

    def test_declined_expired_superseded_and_drifted_plans_change_nothing(self):
        self.tuner.set_mode(True, "alice")
        self.feed.run(25, cpu=86)
        first = self.tuner.propose("bob")
        second = self.tuner.propose("bob")
        self.assertEqual(self.tuner.get(first["id"])["state"], "superseded")
        self.approve(second, approve=False)
        self.assertEqual(self.tuner.get(second["id"])["state"], "declined")
        self.assertEqual(self.policy()["targets"], {})
        third = self.tuner.propose("bob")
        self.clock.now += 5 * 3600
        self.tuner.status()
        self.assertEqual(self.tuner.get(third["id"])["state"], "expired")
        self.clock.now -= 5 * 3600
        fourth = self.tuner.propose("bob")
        self.feed.controller.set_policy(targets={"cpu": 60})  # someone changed it on the BMC tab meanwhile
        self.approve(fourth)
        fourth = self.tuner.get(fourth["id"])
        self.assertEqual(fourth["state"], "apply_failed")
        self.assertIn("changed since the plan was made", fourth["detail"])
        self.assertEqual(self.policy()["targets"], {"cpu": 60})

    def test_a_plan_applies_only_through_a_sidecar_on_the_server_it_was_made_for(self):
        self.tuner.set_mode(True, "alice")
        self.feed.run(25, cpu=86)
        for made_for, now in (("x10", "x9"), ("x9", "x10")):
            with self.subTest(made_for=made_for, now=now):
                self.cache.point(made_for)
                plan = self.tuner.propose("agent")
                self.assertEqual(plan["machine"]["target"], made_for)
                self.cache.point(now)       # bmc.conf now names the other server
                self.approve(plan)
                plan = self.tuner.get(plan["id"])
                self.assertEqual(plan["state"], "apply_failed")
                self.assertIn(f"made for {made_for} (", plan["detail"])
                self.assertIn(f"now on {now} (", plan["detail"])
                self.assertEqual(self.policy()["targets"], {})
                self.assertIn(f"was made for {made_for}", self.agents.get(plan["conversation"]).events[-1]["text"])
                with self.assertRaises(IpmiError):      # nor through the tool directly
                    self.tuner.apply(plan["id"])
        # The same hardware still applies, even at a new BMC address.
        self.cache.point("x9")
        plan = self.tuner.propose("agent")
        self.cache.config["host"] = "10.0.0.99"
        self.approve(plan)
        self.assertEqual(self.tuner.get(plan["id"])["state"], "settling")
        self.assertEqual(self.policy()["targets"], {"cpu": 65})

    def test_same_machine_needs_a_shared_guid_or_serial_and_no_disagreement(self):
        same = thermal_tuning.same_machine
        x10 = {"board": "X10DRU-i+", "serial": "ZM1", "guid": "G10"}
        self.assertTrue(same(x10, dict(x10, host="other")))
        self.assertTrue(same(x10, {"board": "x10dru-i+", "guid": "g10"}))
        self.assertFalse(same(x10, dict(x10, guid="G9")))
        self.assertFalse(same(x10, dict(x10, board="X9DRi-LN4+")))
        self.assertFalse(same({"board": "X10DRU-i+"}, {"board": "X10DRU-i+"}))     # a board model is not a machine
        self.assertFalse(same(None, x10))

    def test_a_named_server_must_be_the_sidecars(self):
        self.tuner.set_mode(True, "alice")
        self.feed.run(25, cpu=86)
        self.cache.point("x9")
        with self.assertRaises(thermal_tuning.TuningError) as caught:
            self.tuner.propose("agent", server="x10")
        self.assertEqual(caught.exception.status, 409)
        self.assertIn("x9 (Supermicro X9DRi-LN4+", str(caught.exception))
        with self.assertRaises(IpmiError) as caught:     # the agent's tools, with the console's selection
            self.hub.call("suggest_thermal_tuning", {"server": "x10"}, caller={"name": "agent", "access": "read"})
        self.assertIn("not x10", str(caught.exception))
        with self.assertRaises(IpmiError):
            self.hub.call("propose_thermal_tuning", {"server": "nope"}, caller={"name": "agent", "access": "read"})
        self.assertEqual(self.tuner.status()["plans"], [])
        result, _ = self.hub.call("suggest_thermal_tuning", {"server": "x9"}, caller={"name": "agent", "access": "read"})
        self.assertEqual(result["machine"]["target"], "x9")
        plan, _ = self.hub.call("propose_thermal_tuning", {"server": "x9"}, caller={"name": "agent", "access": "read"})
        self.assertEqual((plan["state"], plan["machine"]["board"]), ("awaiting_approval", "X9DRi-LN4+"))
        # Without a GUID or a serial number the server cannot be told: suggestions still read, plans are refused.
        self.cache.client.inventory = {"fru": {"Board Product": "X9DRi-LN4+"}}
        suggestion = self.tuner.suggest()
        self.assertIsNone(suggestion["machine"])
        self.assertIn("neither a system GUID nor a serial", suggestion["machine_error"])
        with self.assertRaises(thermal_tuning.TuningError):
            self.tuner.propose("agent")

    def test_a_check_after_the_sidecar_moved_reverts_nothing_on_the_other_server(self):
        self.tuner.set_mode(True, "alice")
        self.feed.run(25, cpu=48)
        plan = self.tuner.propose("bob")        # quiet profile: loosens, so a bad check would revert
        self.approve(plan)
        self.assertEqual(self.policy()["profile"], "quiet")
        self.feed.run(1, cpu=86)
        self.feed.run(20, cpu=70)
        self.cache.point("x9")
        self.assertEqual(self.tuner.poll_once(), [plan["id"]])
        plan = self.tuner.get(plan["id"])
        self.assertEqual(plan["state"], "unverified")
        self.assertIn("nothing reverted", plan["detail"])
        self.assertEqual(self.policy()["profile"], "quiet")
        with self.assertRaises(thermal_tuning.TuningError):
            self.tuner.rollback(plan["id"], "bob")
        # Back on the X10, the check runs and the loosening plan is reverted.
        self.cache.point("x10")
        self.assertEqual(self.tuner.verify(plan["id"], "bob")["state"], "reverted")
        self.assertEqual(self.policy()["profile"], "balanced")

    def test_a_check_waits_while_the_server_cannot_be_told(self):
        self.tuner.set_mode(True, "alice")
        self.feed.run(25, cpu=48)
        plan = self.tuner.propose("bob")        # loosens: a bad check must still revert it
        self.approve(plan)
        self.feed.run(1, cpu=86)
        self.feed.run(20, cpu=70)
        # mc guid and fru print 0 both failed this once (ipmi.py reads them as optional).
        self.cache.client.inventory = {"bmc": {"manufacturer": "Supermicro"}, "fru": {}}
        self.assertEqual(self.tuner.poll_once(), [plan["id"]])
        self.assertEqual(self.tuner.get(plan["id"])["state"], "settling")
        self.assertEqual(self.policy()["profile"], "quiet")
        self.cache.point("x10")
        self.tuner.poll_once()
        self.assertEqual(self.tuner.get(plan["id"])["state"], "reverted")
        self.assertEqual(self.policy()["profile"], "balanced")

    def test_a_plan_saved_before_plans_recorded_their_server_is_checked_as_before(self):
        self.tuner.set_mode(True, "alice")
        self.feed.run(25, cpu=48)
        plan = self.tuner.propose("bob")
        self.approve(plan)
        with self.tuner.lock:
            del self.tuner._plan(plan["id"])["machine"]
        self.feed.run(1, cpu=86)
        self.feed.run(20, cpu=70)
        self.cache.client.inventory = {}        # its check needs no identity
        self.assertEqual(self.tuner.poll_once(), [plan["id"]])
        self.assertEqual(self.tuner.get(plan["id"])["state"], "reverted")
        self.assertEqual(self.policy()["profile"], "balanced")

    def test_a_restart_drops_waiting_plans(self):
        self.tuner.set_mode(True, "alice")
        self.feed.run(25, cpu=86)
        plan = self.tuner.propose("bob")
        restarted = self.make()
        self.assertEqual(restarted.get(plan["id"])["state"], "expired")
        self.assertTrue(restarted.status()["mode"]["enabled"])

    def test_tool_levels_and_the_hosted_agent(self):
        reader = mcp.McpServer(self.hub, output=None, caller={"name": "token:r", "access": "read"})
        names = {tool["name"] for tool in reader.dispatch("tools/list", {})["tools"]}
        self.assertTrue({"suggest_thermal_tuning", "propose_thermal_tuning", "validate_thermal_tuning"} <= names)
        self.assertNotIn("apply_thermal_plan", names)
        self.assertFalse(mcp.TOOLS_BY_NAME["propose_thermal_tuning"]["annotations"]["readOnlyHint"])
        self.assertTrue(mcp.is_destructive("apply_thermal_plan", {}))
        self.assertNotIn("apply_thermal_plan", {spec["name"] for spec in hosted.tool_specs("control")})
        self.feed.run(25, cpu=86)
        result, _ = self.hub.call("suggest_thermal_tuning", {}, caller={"name": "agent", "access": "read"})
        self.assertEqual(result["suggestion"]["changes"], {"targets": {"cpu": 65}})
        with self.assertRaises(IpmiError) as caught:   # tuning mode is off
            self.hub.call("propose_thermal_tuning", {"note": "x"}, caller={"name": "agent", "access": "read"})
        self.assertEqual(caught.exception.kind, "invalid")
        self.tuner.set_mode(True, "alice")
        plan, _ = self.hub.call("propose_thermal_tuning", {"note": "CPU at its limit"},
                                caller={"name": "agent", "access": "read"})
        self.assertEqual(plan["state"], "awaiting_approval")
        # The hosted agent may suggest and propose without asking: neither changes anything.
        values = dict(self.config.load(), ACCESS="read", CONFIRM="control")
        call = {"name": "propose_thermal_tuning", "arguments": {}, "truncated": False}
        self.assertEqual(self.agents._gate(call, values), "run")
        # Over stdio, without kvm-hub, the tools say where the plans are.
        self.hub.thermal = None
        with self.assertRaises(IpmiError) as caught:
            self.hub.call("suggest_thermal_tuning", {}, caller={"name": "a", "access": "read"})
        self.assertEqual(caught.exception.kind, "unavailable")

    def test_a_sidecar_that_is_down_is_reported(self):
        self.tuner.sidecar = thermal_tuning.Sidecar("http://127.0.0.1:9")
        with self.assertRaises(thermal_tuning.TuningError) as caught:
            self.tuner.suggest()
        self.assertEqual(caught.exception.status, 503)


try:
    from test_hub_gateway import GatewayCase  # noqa: E402
except ImportError:  # pragma: no cover - only when the gateway's test helpers are missing
    GatewayCase = None


@unittest.skipIf(GatewayCase is None, "needs test_hub_gateway")
class LostReplyTest(TunerCase):
    """The POST that changes the policy gets no reply, over a real socket timeout."""

    def lost_apply(self, delay_before=0.0, delay_after=0.0, unreadable=False, loosening=False):
        self.feed.run(10, cpu=60)
        self.feed.run(15, cpu=86)
        self.tuner.set_mode(True, "root")
        if loosening:       # from a CPU target of 60 back up to 70
            self.feed.controller.set_policy(targets={"cpu": 60}, admin=True)
            plan = self.tuner._propose(self.tuner._new_plan(
                "tune", {"targets": {"cpu": 70}}, self.policy(), "alice", None, self.tuner.machine(),
                reasons=[], warnings=[], loosens=True), "alice")
        else:
            plan = self.tuner.propose("alice")
        controller = self.feed.controller
        real = controller.set_policy
        self.landed = threading.Event()
        self.release = threading.Event()
        self.addCleanup(self.release.set)

        def slow(**kwargs):
            if delay_before:
                self.release.wait(10)
            result = real(**kwargs)
            self.landed.set()
            if delay_after:
                self.release.wait(10)
            return result

        controller.set_policy = slow
        self.sidecar.timeout = 0.5
        if unreadable:
            request = self.sidecar.request

            def broken(method, path, body=None):
                if method == "GET" and path == "/thermal-policy" and self.landed.is_set():
                    raise thermal_tuning.TuningError("the BMC sidecar (kvm-bmc) is not answering", 503)
                return request(method, path, body)

            self.sidecar.request = broken
            self.restore_reads = lambda: setattr(self.sidecar, "request", request)
        self.approve(plan)
        self.sidecar.timeout = 15
        return self.tuner.get(plan["id"])

    def settle(self, cpu=60):
        self.feed.run(25, cpu=cpu)
        self.tuner.poll_once()

    def alerts(self):
        return (self.dir / "agent" / "alerts.jsonl").read_text()

    def test_a_readback_that_matches_settles_as_usual(self):
        plan = self.lost_apply(delay_after=1)
        self.assertEqual(plan["state"], "settling")
        self.assertNotIn("confirmed", plan["apply"])
        self.assertEqual(plan["apply"]["targets"], {"cpu": 65})

    def test_a_change_that_lands_late_is_still_checked(self):
        plan = self.lost_apply(delay_before=1)
        self.assertEqual((plan["state"], plan["apply"]["confirmed"]), ("settling", False))
        self.assertIn("Outcome unknown", self.alerts())
        with self.assertRaises(thermal_tuning.TuningError):     # an early Verify must not close it
            self.tuner.verify(plan["id"], "alice")
        self.release.set()
        self.assertTrue(self.landed.wait(5))
        self.settle()
        got = self.tuner.get(plan["id"])
        self.assertEqual((got["state"], got["apply"]["confirmed"]), ("verified", True))

    def test_a_change_that_never_landed_ends_not_applied(self):
        plan = self.lost_apply(delay_before=1)
        self.settle()          # the sidecar still has not applied it
        got = self.tuner.get(plan["id"])
        self.assertEqual(got["state"], "apply_failed")
        self.assertIn("never changed", got["detail"])

    def test_a_loosening_change_with_an_unreadable_policy_keeps_its_revert(self):
        got = self.lost_apply(delay_after=1, unreadable=True, loosening=True)
        self.assertEqual((got["state"], got["apply"]["confirmed"]), ("settling", False))
        self.restore_reads()
        self.release.set()
        self.settle(cpu=86)
        self.assertEqual(self.tuner.get(got["id"])["state"], "reverted")
        self.assertEqual(self.feed.controller.targets, {"cpu": 60})

    def test_a_refusal_and_a_refused_connection_are_definite(self):
        with self.assertRaises(thermal_tuning.TuningError) as caught:
            thermal_tuning.Sidecar("http://127.0.0.1:1", timeout=2).request("POST", "/thermal-policy", {})
        self.assertFalse(caught.exception.ambiguous)
        with self.assertRaises(thermal_tuning.TuningError) as caught:
            self.sidecar.request("POST", "/thermal-policy", {"targets": {"cpu": 999}, "admin": True})
        self.assertFalse(caught.exception.ambiguous)


class RestartWhileApplyingTest(TunerCase):
    """The hub stops between sending the change and recording the reply."""

    def interrupted(self, landed=True):
        """A loosening plan (CPU target 60 back to 70), with the state file left as it was during the POST."""
        self.feed.run(10, cpu=60)
        self.tuner.set_mode(True, "root")
        self.feed.controller.set_policy(targets={"cpu": 60}, admin=True)
        plan = self.tuner._propose(self.tuner._new_plan(
            "tune", {"targets": {"cpu": 70}}, self.policy(), "alice", None, self.tuner.machine(),
            reasons=[], warnings=[], loosens=True), "alice")
        request, saved = self.sidecar.request, {}

        def dying(method, path, body=None):
            if method != "POST":
                return request(method, path, body)
            saved["state"] = self.tuner.path.read_text()
            if not landed:
                raise thermal_tuning.TuningError("the BMC sidecar (kvm-bmc) is not answering", 503, ambiguous=True)
            return request(method, path, body)

        self.sidecar.request = dying
        self.approve(plan)
        self.tuner.path.write_text(saved["state"])
        calls = []
        self.sidecar.request = lambda *args, **kwargs: calls.append(args)
        self.tuner = self.make()
        self.assertEqual(calls, [], "loading the state reads and sends nothing")
        self.sidecar.request = request
        return plan["id"]

    def settle(self, cpu):
        self.feed.run(25, cpu=cpu)
        self.tuner.poll_once()

    def test_a_loosening_change_that_landed_is_checked_and_reverted(self):
        plan_id = self.interrupted()
        got = self.tuner.get(plan_id)
        self.assertEqual(got["state"], "settling")
        self.assertIs(got["apply"]["confirmed"], False)
        self.assertEqual(self.policy()["targets"], {"cpu": 70})
        self.settle(cpu=86)
        self.assertEqual(self.tuner.get(plan_id)["state"], "reverted")
        self.assertEqual(self.policy()["targets"], {"cpu": 60})

    def test_a_change_that_landed_and_stayed_in_bounds_is_verified(self):
        plan_id = self.interrupted()
        self.settle(cpu=60)
        got = self.tuner.get(plan_id)
        self.assertEqual((got["state"], got["apply"]["confirmed"]), ("verified", True))

    def test_a_change_that_never_landed_ends_not_applied_and_is_not_sent_again(self):
        plan_id = self.interrupted(landed=False)
        self.assertEqual(self.tuner.get(plan_id)["state"], "settling")
        with self.assertRaises(thermal_tuning.TuningError):     # it could still land
            self.tuner.verify(plan_id, "alice")
        self.settle(cpu=86)
        self.assertEqual(self.tuner.get(plan_id)["state"], "apply_failed")
        self.assertEqual(self.policy()["targets"], {"cpu": 60})

    def test_an_older_state_file_without_the_record_loads_as_not_applied(self):
        self.tuner.set_mode(True, "alice")
        self.feed.run(25, cpu=86)
        plan = self.tuner.propose("bob")
        self.tuner._update(plan["id"], state="applying")
        self.tuner = self.make()
        self.assertEqual(self.tuner.get(plan["id"])["state"], "apply_failed")
        self.assertEqual(self.tuner.poll_once(), [])


@unittest.skipIf(GatewayCase is None, "needs test_hub_gateway")
class ThermalApiTest(GatewayCase if GatewayCase else unittest.TestCase):
    """The /hub/api/thermal routes on a running kvm-hub, with a sidecar on loopback."""

    def test_roles_suggestion_and_a_proposal_through_the_api(self):
        clock = Clock()
        feed = Feed(clock)
        cache = sidecar_cache()
        server = ThreadingHTTPServer(("127.0.0.1", 0), sidecar_main.handler_for(cache, feed.controller))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.service.thermal.sidecar = thermal_tuning.Sidecar(f"http://127.0.0.1:{server.server_port}")
        self.service.thermal.clock = clock
        admin, op, viewer = {"Cookie": "session=admin"}, {"Cookie": "session=op"}, {"Cookie": "session=view"}
        self.assertEqual(self.json_request("GET", "/hub/api/thermal")[0], 401)
        status, state = self.json_request("GET", "/hub/api/thermal", headers=viewer)
        self.assertEqual((status, state["mode"]["enabled"], state["plans"]), (200, False, []))
        feed.run(25, cpu=86)
        status, body = self.json_request("GET", "/hub/api/thermal/suggest", headers=viewer)
        self.assertEqual((status, body["suggestion"]["changes"]), (200, {"targets": {"cpu": 65}}))
        self.assertEqual(body["machine"]["board"], "X10DRU-i+")
        self.assertEqual(self.json_request("POST", "/hub/api/thermal/plans", {}, viewer)[0], 403)
        self.assertEqual(self.json_request("POST", "/hub/api/thermal/plans", {}, op)[0], 409)
        self.assertEqual(self.json_request("PUT", "/hub/api/thermal/mode", {"enabled": True}, op)[0], 403)
        self.assertEqual(self.json_request("PUT", "/hub/api/thermal/mode", {"enabled": True}, admin)[0], 200)
        status, body = self.json_request("POST", "/hub/api/thermal/plans", {"note": "hot CPU"}, op)
        self.assertEqual((status, body["plan"]["state"]), (201, "awaiting_approval"))
        plan = body["plan"]
        awaiting = self.json_request("GET", f"/hub/api/agent/conversations/{plan['conversation']}",
                                     headers=op)[1]["awaiting"]
        decide = {"conversation": plan["conversation"], "approve": True, "proposal": awaiting["id"],
                  "digest": awaiting["digest"]}
        status, body = self.json_request("POST", "/hub/api/agent/decide", decide, op)
        self.assertEqual(status, 400)
        self.assertIn("only an admin", body["error"])
        self.assertEqual(self.json_request("POST", "/hub/api/agent/decide", decide, admin)[0], 200)
        path = f"/hub/api/thermal/plans/{plan['id']}"
        plan = self.wait_for(lambda: (lambda p: p if p["state"] not in ("awaiting_approval", "approved", "applying")
                                      else None)(self.json_request("GET", path, headers=viewer)[1]["plan"]))
        self.assertEqual(plan["state"], "settling")
        self.assertEqual(feed.controller.policy()["targets"], {"cpu": 65})
        self.assertEqual(self.json_request("POST", f"/hub/api/thermal/plans/{plan['id']}/cancel", {}, op)[0], 409)
        self.assertEqual(self.json_request("GET", "/hub/api/thermal/plans/tdeadbeef00", headers=viewer)[0], 404)
        # The hub writes a tool's audit record after the tool returns, which is after the plan's state moved.
        audit = self.wait_for(lambda: (lambda a: a if any(entry["tool"] == "apply_thermal_plan" for entry in a)
                                       else None)([json.loads(line) for line in self.work.audit.read_text().splitlines()]))
        self.assertTrue(any(entry["tool"] == "thermal_tuning_mode" and entry["actor"] == "alice" for entry in audit))
        self.assertTrue(any(entry["tool"] == "apply_thermal_plan" and entry["ok"] for entry in audit))


if __name__ == "__main__":
    unittest.main()
