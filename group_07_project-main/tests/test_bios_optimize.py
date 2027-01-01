"""BIOS optimize mode: the settings catalog, a fake Redfish BIOS, plans, approval, apply, verify and rollback.

A Redfish BMC is a dict of resources served from memory that keeps PATCHed BIOS values pending
until a simulated reset. The X9 is a target without Redfish whose settings come from records.
Approvals go through the real AgentHost (no model needed), BMC tools through the real kvm-mcp Hub
with fake drivers, and the HTTP routes through a running kvm-hub with the fake X9 of test_bmc_mcp.
"""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/kvm-mcp"))
sys.path.insert(0, str(ROOT / "services/kvm-hub"))

import agent as hosted  # noqa: E402
import bios  # noqa: E402
import bios_optimize  # noqa: E402
from ipmi import IpmiError  # noqa: E402
import redfish  # noqa: E402
import server as mcp  # noqa: E402
import sol  # noqa: E402
import targets  # noqa: E402

START = 1_800_000_000.0
BIOS = "/redfish/v1/Systems/1/Bios"
SETTINGS = BIOS + "/Settings"
REGISTRY_URI = "/redfish/v1/registries/BiosAttributeRegistry.1.0.0.json"


def enum(name, values, display=None, read_only=False):
    return {"AttributeName": name, "DisplayName": display or name, "Type": "Enumeration", "ReadOnly": read_only,
            "Value": [{"ValueName": v, "ValueDisplayName": v} for v in values]}


DELL_ATTRIBUTES = {"ProcVirtualization": "Disabled", "IntelVtd": "Disabled", "LogicalProc": "Enabled",
                   "ProcTurboMode": "Enabled", "SysProfile": "PerfPerWattOptimizedDapc", "ProcCStates": "Enabled",
                   "ProcC1E": "Enabled", "SriovGlobalEnable": "Disabled", "ProcExecuteDisable": "Enabled",
                   "ProcEist": "Enabled", "MemTest": "Disabled"}
DELL_REGISTRY = [enum(name, ["Enabled", "Disabled"]) for name in
                 ("ProcVirtualization", "IntelVtd", "LogicalProc", "ProcTurboMode", "ProcCStates", "ProcC1E",
                  "SriovGlobalEnable", "ProcEist", "MemTest")] + [
    enum("ProcExecuteDisable", ["Enabled", "Disabled"], read_only=True),
    enum("SysProfile", ["PerfPerWattOptimizedDapc", "PerfPerWattOptimizedOs", "PerfOptimized", "Custom"])]


class FakeRedfishBios:
    """A web.Session stand-in: a Redfish tree whose BIOS settings object keeps PATCHed values pending
    until reboot(). Records every write."""

    def __init__(self, attributes, registry=DELL_REGISTRY, apply_times=("OnReset", "Immediate")):
        self.tree = {
            "/redfish/v1/Systems": {"Members": [{"@odata.id": "/redfish/v1/Systems/1"}]},
            "/redfish/v1/Systems/1": {"@odata.id": "/redfish/v1/Systems/1", "PowerState": "On",
                                      "BiosVersion": "2.19.1", "Bios": {"@odata.id": BIOS}},
            BIOS: {"Attributes": dict(attributes), "AttributeRegistry": "BiosAttributeRegistry.1.0.0",
                   "@Redfish.Settings": {"SettingsObject": {"@odata.id": SETTINGS},
                                         "SupportedApplyTimes": list(apply_times)}},
            SETTINGS: {"Attributes": {}},
        }
        if registry is not None:
            self.tree.update({
                "/redfish/v1/Registries": {"Members": [{"@odata.id": "/redfish/v1/Registries/BiosAttributeRegistry"}]},
                "/redfish/v1/Registries/BiosAttributeRegistry": {
                    "Id": "BiosAttributeRegistry", "Location": [{"Language": "en", "Uri": REGISTRY_URI}]},
                REGISTRY_URI: {"RegistryEntries": {"Attributes": registry}},
            })
        self.writes = []

    def request(self, path, data=None, headers=None, timeout=None, method=None):
        if data is not None:
            body = json.loads(data)
            self.writes.append((method or "POST", path, body))
            if method == "PATCH" and path == SETTINGS:
                self.tree[SETTINGS]["Attributes"].update(body["Attributes"])
                return 202, {}, b""
            return 405, {}, b'{"error": {"message": "not allowed"}}'
        if path not in self.tree:
            return 404, {}, b'{"error": {"message": "not found"}}'
        return 200, {}, json.dumps(self.tree[path]).encode()

    def reboot(self):
        self.tree[BIOS]["Attributes"].update(self.tree[SETTINGS]["Attributes"])
        self.tree[SETTINGS]["Attributes"] = {}

    def attributes(self):
        return self.tree[BIOS]["Attributes"]

    def patches(self):
        return [body for method, path, body in self.writes if method == "PATCH"]


class FakeDriver:
    """Just what server_overview and the BIOS tools use."""

    family = "fake"
    fan_zones = ()

    def __init__(self, session=None, sensors=None, fan_mode="standard"):
        target = {"host": "10.0.0.9", "user": "u", "password": "p"}
        self.redfish = redfish.RedfishClient(target, session=session, base="https://10.0.0.9") if session else None
        self.sensor_list = sensors or []
        self.mode = fan_mode

    def capabilities(self):
        return {"pcie": False, "fan_mode": True}

    def chassis_status(self):
        return {"power": "on"}

    def sensors(self, kind=None, thresholds=True, max_age=0):
        return list(self.sensor_list)

    def fan_mode(self, max_age=0):
        return {"mode": self.mode}


class Clock:
    def __init__(self):
        self.now = START

    def __call__(self):
        return self.now


def make_target(name, **values):
    base = {"host": "10.0.0.9", "user": "ADMIN", "password": "ADMIN", "access": "full", "driver": "redfish"}
    base.update(values)
    return targets.make_target(name, base)


VBAT = {"name": "VBAT", "kind": "voltage", "value": 2.6, "status": "critical", "unit": "Volts"}


class OptimizerCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.bmc = FakeRedfishBios(DELL_ATTRIBUTES)
        self.hub = mcp.Hub({"hub": {"audit_log": str(self.dir / "audit.jsonl")},
                            "targets": {"r640": make_target("r640"),
                                        "x9": make_target("x9", driver="supermicro-x9", access="control",
                                                          redfish="off")}})
        self.hub.drivers["r640"] = FakeDriver(self.bmc)
        self.x9 = self.hub.drivers["x9"] = FakeDriver(None, sensors=[VBAT], fan_mode="full")
        self.config = hosted.AgentConfig(self.dir / "agent.conf", keys_path=self.dir / "keys.json")
        self.agents = hosted.AgentHost(self.hub, self.config, state_dir=self.dir / "agent")
        self.clock = Clock()
        self.optimizer = self.make()

    def make(self):
        return bios_optimize.BiosOptimizer(self.hub, self.agents, self.dir / "agent", clock=self.clock)

    def audit(self):
        try:
            return [json.loads(line) for line in (self.dir / "audit.jsonl").read_text().splitlines()]
        except OSError:
            return []

    def conversation(self, plan):
        return self.agents.get(plan["conversation"])

    def approve(self, plan, user="alice", role="admin", approve=True):
        return self.agents.decide(plan["conversation"], approve, user=user, wait=True, role=role)

    def thermal(self, profile="cool"):
        tuner = self.hub.thermal = Mock()
        tuner.machine.return_value = {"guid": "one"}
        tuner.report.return_value = {"policy": {"mode": "auto", "profile": profile, "control_enabled": True,
                                      "classes": [{"class": "cpu", "effective_target": 62, "limit": 85}]},
                                     "engaged": True, "fault": None}
        return tuner

    def plan(self, plan_id):
        return self.optimizer.get(plan_id)


class SupermicroIfMatchBios(FakeRedfishBios):
    """Like Supermicro X11/X12 firmware: a PATCH of the BIOS settings without If-Match gets HTTP 428,
    a stale ETag gets 412, and the settings object's GET carries an ETag header."""

    def __init__(self, *args, header=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.version = 1
        self.header = header
        self.if_match = []

    def request(self, path, data=None, headers=None, timeout=None, method=None):
        tag = f'"settings-{self.version}"'
        if method == "PATCH" and path == SETTINGS:
            sent = (headers or {}).get("If-Match")
            self.if_match.append(sent)
            if sent is None:
                return 428, {}, b'{"error": {"message": "If-Match required"}}'
            if sent not in (tag, "*"):
                return 412, {}, b'{"error": {"message": "ETag mismatch"}}'
            self.version += 1
        status, reply_headers, body = super().request(path, data, headers, timeout, method)
        if path == SETTINGS and method is None and data is None:
            if self.header:
                reply_headers = {**reply_headers, "ETag": tag}
            else:
                body = json.dumps({**json.loads(body), "@odata.etag": tag}).encode()
        return status, reply_headers, body


class SupermicroNoEtagBios(SupermicroIfMatchBios):
    """The same conditional-write firmware, but neither the header nor the body exposes an ETag."""

    def request(self, path, data=None, headers=None, timeout=None, method=None):
        status, reply_headers, body = super().request(path, data, headers, timeout, method)
        if path == SETTINGS and method is None and data is None:
            reply_headers = {key: value for key, value in reply_headers.items() if key.lower() != "etag"}
            payload = json.loads(body)
            payload.pop("@odata.etag", None)
            body = json.dumps(payload).encode()
        return status, reply_headers, body


class CoercingRedfishBios(FakeRedfishBios):
    """A BMC that accepts a PATCH but its pending settings read back with one coerced value."""

    def request(self, path, data=None, headers=None, timeout=None, method=None):
        result = super().request(path, data, headers, timeout, method)
        if method == "PATCH" and path == SETTINGS and result[0] == 202:
            self.tree[SETTINGS]["Attributes"]["SysProfile"] = "Custom"
        return result


class FullFutureRedfishBios(FakeRedfishBios):
    """A BMC whose settings resource reads back as the complete future BIOS resource, not a delta."""

    def request(self, path, data=None, headers=None, timeout=None, method=None):
        result = super().request(path, data, headers, timeout, method)
        if method == "PATCH" and path == SETTINGS and result[0] == 202:
            future = dict(self.tree[BIOS]["Attributes"])
            future.update(self.tree[SETTINGS]["Attributes"])
            self.tree[SETTINGS]["Attributes"] = future
        return result


class RedfishIfMatchTest(unittest.TestCase):
    def client(self, bmc):
        return redfish.RedfishClient({"host": "10.0.0.9", "user": "u", "password": "p"}, session=bmc,
                                     base="https://10.0.0.9")

    def test_a_patch_the_bmc_refuses_without_if_match_is_sent_again_with_its_etag(self):
        for header in (True, False):   # the ETag header, or @odata.etag in the body
            bmc = SupermicroIfMatchBios(DELL_ATTRIBUTES, header=header)
            pending = bios.apply_redfish(self.client(bmc), SETTINGS, {"ProcVirtualization": "Enabled"}, ["OnReset"])
            self.assertEqual(bmc.if_match, [None, '"settings-1"'])
            self.assertEqual(bmc.tree[SETTINGS]["Attributes"], {"ProcVirtualization": "Enabled"})
            self.assertEqual(pending["pending"], {"ProcVirtualization": "Enabled"})

    def test_bmcs_that_need_no_if_match_get_none(self):
        bmc = FakeRedfishBios(DELL_ATTRIBUTES)
        client = self.client(bmc)
        sent = []
        original = bmc.request
        bmc.request = lambda path, data=None, headers=None, timeout=None, method=None: (
            sent.append((method, (headers or {}).get("If-Match"))), original(path, data, headers, timeout, method))[1]
        bios.apply_redfish(client, SETTINGS, {"ProcVirtualization": "Enabled"}, ["OnReset"])
        self.assertEqual([entry for entry in sent if entry[0] == "PATCH"], [("PATCH", None)])

    def test_a_missing_etag_uses_only_the_existence_precondition_after_a_428(self):
        bmc = SupermicroNoEtagBios(DELL_ATTRIBUTES)
        pending = bios.apply_redfish(self.client(bmc), SETTINGS, {"ProcVirtualization": "Enabled"}, ["OnReset"])
        self.assertEqual(bmc.if_match, [None, "*"])
        self.assertEqual(pending["pending"], {"ProcVirtualization": "Enabled"})

    def test_a_stale_etag_is_reported_not_retried(self):
        bmc = SupermicroIfMatchBios(DELL_ATTRIBUTES)
        client = self.client(bmc)
        client.etag = lambda path: '"settings-0"'
        with self.assertRaises(IpmiError) as caught:
            client.patch(SETTINGS, {"Attributes": {"ProcVirtualization": "Enabled"}})
        self.assertEqual(caught.exception.kind, "conflict")
        self.assertEqual(bmc.if_match, [None, '"settings-0"'])


class CatalogTest(unittest.TestCase):
    def test_profiles_name_known_settings_and_valid_targets(self):
        catalog = bios.catalog()
        self.assertEqual(sorted(catalog["profiles"]), ["low_power", "netboot", "virtualization"])
        for profile in catalog["profiles"].values():
            for setting in profile["settings"]:
                self.assertIn(setting["target"], bios.SETTINGS[setting["id"]]["choices"])
                self.assertIn(setting["importance"], bios.IMPORTANCE)

    def test_records_take_only_catalog_settings_and_values(self):
        self.assertEqual(bios.validate_record({"vt_x": "Enabled", "pxe_oprom": "legacy"}),
                         {"vt_x": "enabled", "pxe_oprom": "legacy"})
        for bad in ({"vt_x": "maybe"}, {"bogus": "enabled"}, {}, "vt_x=enabled"):
            with self.assertRaises(ValueError):
                bios.validate_record(bad)

    def test_the_serial_console_has_the_aptio_save_key(self):
        self.assertEqual(sol.KEYS["ami-f4"], b"\x1b4")


class ResolveTest(unittest.TestCase):
    def test_known_names_patterns_ambiguity_and_read_only(self):
        registry = {entry["AttributeName"]: entry for entry in DELL_REGISTRY}
        self.assertEqual(bios.resolve("vt_x", DELL_ATTRIBUTES, registry)["attribute"], "ProcVirtualization")
        self.assertEqual(bios.resolve("vt_x", DELL_ATTRIBUTES, registry)["value"], "disabled")
        self.assertEqual(bios.resolve("power_profile", DELL_ATTRIBUTES, registry)["value"], "balanced")
        self.assertTrue(bios.resolve("execute_disable", DELL_ATTRIBUTES, registry)["read_only"])
        self.assertEqual(bios.resolve("network_stack", DELL_ATTRIBUTES, registry), {"status": "missing"})
        # Found by pattern on the registry's display name, not by a known attribute name.
        found = bios.resolve("vt_d", {"Cfg0042": "Disable"}, {"Cfg0042": enum("Cfg0042", ["Enable", "Disable"],
                                                                             "Intel VT for Directed I/O (VT-d)")})
        self.assertEqual((found["attribute"], found["value"]), ("Cfg0042", "disabled"))
        # VT-x's pattern does not take the VT-d attribute.
        self.assertEqual(bios.resolve("vt_x", {"IntelVTForDirectedIOX": "Enable"}), {"status": "missing"})
        ambiguous = bios.resolve("turbo", {"TurboModeA": "Enabled", "TurboModeB": "Enabled"})
        self.assertEqual(ambiguous["status"], "ambiguous")

    def test_target_values_come_from_the_registry_or_follow_the_current_style(self):
        spec = bios.SETTINGS["vt_x"]
        self.assertEqual(bios.target_raw(spec, "X", "enabled", "Disable"), ("Enable", "inferred"))
        self.assertEqual(bios.target_raw(spec, "X", "enabled", "Disabled"), ("Enabled", "inferred"))
        self.assertEqual(bios.target_raw(spec, "X", "enabled", False), (True, "inferred"))
        entry = enum("X", ["Enable", "Disable"])
        self.assertEqual(bios.target_raw(spec, "X", "enabled", "Disabled", entry), ("Enable", "registry"))
        raw, reason = bios.target_raw(spec, "X", "enabled", "Off", enum("X", ["Auto", "Manual"]))
        self.assertIsNone(raw)
        self.assertIn("registry", reason)


class RedfishPlanTest(OptimizerCase):
    def test_mode_off_refuses_proposals_but_allows_previews(self):
        preview = self.optimizer.preview("r640", "virtualization", "bob")
        self.assertFalse(preview["mode_enabled"])
        self.assertEqual(preview["method"], "redfish")
        with self.assertRaises(bios_optimize.BiosError) as caught:
            self.optimizer.propose("r640", "virtualization", "bob")
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(self.bmc.writes, [])

    def test_an_admin_approves_the_plan_it_is_written_pending_and_verified_after_a_reset(self):
        self.optimizer.set_mode(True, "alice")
        plan = self.optimizer.propose("r640", "virtualization", "bob")
        self.assertEqual(plan["state"], "awaiting_approval")
        self.assertEqual({c["id"]: (c["raw_from"], c["raw_to"]) for c in plan["changes"]},
                         {"vt_x": ("Disabled", "Enabled"), "vt_d": ("Disabled", "Enabled"),
                          "sriov": ("Disabled", "Enabled"), "power_profile": ("PerfPerWattOptimizedDapc",
                                                                              "PerfOptimized")})
        items = {item["id"]: item["status"] for item in plan["items"]}
        self.assertEqual((items["execute_disable"], items["hyperthreading"]), ("read_only", "ok"))
        self.assertTrue(any(w["kind"] == "setting" and "Execute Disable" in w["text"] for w in plan["warnings"]))
        conversation = self.conversation(plan)
        self.assertEqual(conversation.kind, "bios")
        self.assertEqual(conversation.awaiting["name"], "apply_bios_plan")
        self.assertEqual(conversation.awaiting["level"], "full")
        self.assertEqual(self.bmc.writes, [])
        # An operator cannot approve a firmware change; nothing is written.
        with self.assertRaises(hosted.AgentError):
            self.approve(plan, "bob", "operator")
        self.assertEqual(self.bmc.writes, [])
        self.approve(plan)
        plan = self.plan(plan["id"])
        self.assertEqual(plan["state"], "pending_reboot")
        self.assertEqual(plan["approval"]["batch"], plan["batch"])
        self.assertEqual(self.bmc.patches(), [{"Attributes": {"ProcVirtualization": "Enabled", "IntelVtd": "Enabled",
                                                              "SriovGlobalEnable": "Enabled",
                                                              "SysProfile": "PerfOptimized"},
                                               "@Redfish.SettingsApplyTime": {"ApplyTime": "OnReset"}}])
        self.assertEqual({method for method, _, _ in self.bmc.writes}, {"PATCH"})  # applying never reboots
        self.assertEqual(plan["apply"]["snapshot"]["ProcVirtualization"], "Disabled")
        self.assertEqual(plan["apply"]["pending"], {"ProcVirtualization": "Enabled", "IntelVtd": "Enabled",
                                                    "SriovGlobalEnable": "Enabled",
                                                    "SysProfile": "PerfOptimized"})
        applied = [entry for entry in self.audit() if entry["tool"] == "apply_bios_plan"]
        self.assertEqual([(entry["actor"], entry["ok"]) for entry in applied],
                         [("bios-optimize (approved by alice)", True)])
        self.assertTrue(any(entry["tool"] == "bios_proposal" for entry in self.audit()))
        # Before the reset the values are only pending: verification neither reboots nor calls them applied.
        before_reset = self.optimizer.verify(plan["id"], "bob")
        self.assertEqual(before_reset["state"], "pending_reboot")
        self.assertEqual({r["status"] for r in before_reset["verification"]["results"]}, {"pending"})
        self.bmc.reboot()
        plan = self.optimizer.verify(plan["id"], "bob")
        self.assertEqual(plan["state"], "verified")
        self.assertEqual({r["status"] for r in plan["verification"]["results"]}, {"applied"})
        # A rollback is a new plan back to the earlier values, approved the same way.
        rollback = self.optimizer.rollback(plan["id"], "bob")
        self.assertEqual((rollback["kind"], rollback["rollback_of"], rollback["state"]),
                         ("rollback", plan["id"], "awaiting_approval"))
        self.approve(rollback)
        self.assertEqual(self.bmc.patches()[-1]["Attributes"],
                         {"ProcVirtualization": "Disabled", "IntelVtd": "Disabled", "SriovGlobalEnable": "Disabled",
                          "SysProfile": "PerfPerWattOptimizedDapc"})

    def test_declined_unapproved_and_drifted_plans_write_nothing(self):
        self.optimizer.set_mode(True, "alice")
        plan = self.optimizer.propose("r640", "low_power", "bob")
        self.assertEqual([c["id"] for c in plan["changes"]], ["power_profile"])
        # Calling the tool directly, as an agent with full access could, is refused before any write.
        with self.assertRaises(IpmiError):
            self.hub.call("apply_bios_plan", {"server": "r640", "plan": plan["id"]},
                          caller={"name": "hosted-agent", "access": "full"})
        self.approve(plan, approve=False)
        self.assertEqual(self.plan(plan["id"])["state"], "declined")
        plan = self.optimizer.propose("r640", "low_power", "bob")
        self.bmc.attributes()["SysProfile"] = "Custom"  # someone changed it in the meantime
        self.bmc.attributes()["NewFirmwareSetting"] = "Enabled"  # and firmware exposed something new
        self.approve(plan)
        plan = self.plan(plan["id"])
        self.assertEqual(plan["state"], "apply_failed")
        self.assertTrue(plan["stale"])
        self.assertIn("changed since the plan was made", plan["detail"])
        self.assertIn("NewFirmwareSetting", plan["detail"])
        self.assertEqual(self.bmc.patches(), [])
        with self.assertRaises(IpmiError) as retry:
            self.optimizer.apply(plan["id"], "r640")
        self.assertEqual(retry.exception.kind, "denied")
        self.assertEqual(self.bmc.patches(), [])

    def test_a_new_proposal_replaces_the_waiting_one_and_proposals_expire(self):
        self.optimizer.set_mode(True, "alice")
        first = self.optimizer.propose("r640", "low_power", "bob")
        second = self.optimizer.propose("r640", "virtualization", "bob")
        self.assertEqual(self.plan(first["id"])["state"], "superseded")
        self.assertIsNone(self.conversation(first).awaiting)
        self.clock.now += bios_optimize.APPROVAL_TTL_S + 1
        self.assertEqual(self.optimizer.status()["plans"][0]["state"], "expired")
        self.assertIsNone(self.conversation(second).awaiting)

    def test_a_restart_drops_waiting_plans(self):
        self.optimizer.set_mode(True, "alice")
        plan = self.optimizer.propose("r640", "low_power", "bob")
        restarted = self.make()
        self.assertEqual(restarted.get(plan["id"])["state"], "expired")
        self.assertTrue(restarted.state["mode"]["enabled"])

    def test_a_target_without_full_access_blocks_redfish_plans(self):
        self.hub.targets["r640"] = make_target("r640", access="control")
        self.optimizer.set_mode(True, "alice")
        plan = self.optimizer.propose("r640", "low_power", "bob")
        self.assertEqual(plan["state"], "blocked")
        self.assertIsNone(plan["conversation"])

    def test_pending_changes_and_a_missing_registry_are_warned_about(self):
        self.bmc.tree[SETTINGS]["Attributes"] = {"MemTest": "Enabled"}
        for path in [p for p in self.bmc.tree if "egistr" in p]:
            del self.bmc.tree[path]
        plan = self.optimizer.preview("r640", "virtualization", "bob")
        kinds = {w["kind"] for w in plan["warnings"]}
        self.assertTrue({"pending", "registry"} <= kinds)
        # Without a registry the read-only flag is unknown, so execute_disable is simply "ok".
        self.assertEqual({c["raw_source"] for c in plan["items"] if c["status"] == "change"}, {"inferred"})

    def test_review_records_current_and_pending_values_side_by_side(self):
        # SysProfile is the thermal/power-related attribute; ProcVirtualization is unrelated to cooling.
        self.bmc.tree[SETTINGS]["Attributes"] = {"SysProfile": "PerfOptimized", "ProcVirtualization": "Enabled"}
        settings = self.optimizer.settings("r640")
        self.assertEqual((settings["settings"]["power_profile"]["value"], settings["settings"]["power_profile"]["pending"]),
                         ("balanced", "performance"))
        self.assertEqual(settings["settings"]["power_profile"]["pending_raw"], "PerfOptimized")
        self.assertEqual((settings["settings"]["vt_x"]["value"], settings["settings"]["vt_x"]["pending"]),
                         ("disabled", "enabled"))
        plan = self.optimizer.preview("r640", "virtualization", "bob")
        power = next(item for item in plan["items"] if item["id"] == "power_profile")
        vt_x = next(item for item in plan["items"] if item["id"] == "vt_x")
        self.assertEqual((power["current"], power["pending"], power["raw"], power["pending_raw"]),
                         ("balanced", "performance", "PerfPerWattOptimizedDapc", "PerfOptimized"))
        self.assertEqual((vt_x["current"], vt_x["pending"]), ("disabled", "enabled"))
        self.assertEqual(plan["redfish"]["pending"], {"SysProfile": "PerfOptimized", "ProcVirtualization": "Enabled"})
        self.assertEqual(plan["redfish"]["changes"]["SysProfile"], "PerfOptimized")
        self.assertEqual(plan["redfish"]["changes"]["ProcVirtualization"], "Enabled")

    def test_pending_write_drift_requires_a_fresh_review(self):
        self.bmc.tree[SETTINGS]["Attributes"] = {"MemTest": "Enabled"}
        self.optimizer.set_mode(True, "alice")
        plan = self.optimizer.propose("r640", "low_power", "bob")
        self.assertEqual(plan["redfish"]["pending"], {"MemTest": "Enabled"})
        self.bmc.tree[SETTINGS]["Attributes"] = {"MemTest": "Disabled"}  # another writer meanwhile
        self.approve(plan)
        plan = self.plan(plan["id"])
        self.assertEqual((plan["state"], plan["stale"]), ("apply_failed", True))
        self.assertIn("pending BIOS writes changed", plan["detail"])
        self.assertEqual(self.bmc.writes, [])
        with self.assertRaises(IpmiError):
            self.optimizer.apply(plan["id"], "r640")
        self.assertEqual(self.bmc.writes, [])

    def test_redfish_endpoint_metadata_drift_requires_a_fresh_review(self):
        self.optimizer.set_mode(True, "alice")
        plan = self.optimizer.propose("r640", "low_power", "bob")
        self.bmc.tree[BIOS]["@Redfish.Settings"]["SupportedApplyTimes"] = ["Immediate"]
        self.approve(plan)
        plan = self.plan(plan["id"])
        self.assertEqual((plan["state"], plan["stale"]), ("apply_failed", True))
        self.assertIn("settings endpoint or supported apply times changed", plan["detail"])
        self.assertEqual(self.bmc.writes, [])

    def test_cooling_policy_drift_requires_a_fresh_review(self):
        tuner = self.thermal()
        self.optimizer.set_mode(True, "alice")
        plan = self.optimizer.propose("r640", "low_power", "bob")
        self.assertEqual((plan["cooling"]["mode"], plan["cooling"]["profile"]), ("auto", "cool"))
        tuner.report.return_value["policy"]["profile"] = "quiet"
        self.approve(plan)
        plan = self.plan(plan["id"])
        self.assertEqual((plan["state"], plan["stale"]), ("apply_failed", True))
        self.assertIn("fan policy or its target changed", plan["detail"])
        self.assertEqual(self.bmc.writes, [])

    def test_a_conditional_conflict_is_not_retried_blindly(self):
        self.bmc = SupermicroIfMatchBios(DELL_ATTRIBUTES)
        self.hub.drivers["r640"] = FakeDriver(self.bmc)
        self.optimizer.set_mode(True, "alice")
        plan = self.optimizer.propose("r640", "low_power", "bob")
        client = self.hub.drivers["r640"].redfish
        client.etag = lambda path: '"settings-0"'
        self.approve(plan)
        plan = self.plan(plan["id"])
        self.assertEqual((plan["state"], plan["stale"]), ("apply_failed", True))
        self.assertEqual(self.bmc.if_match, [None, '"settings-0"'])
        self.assertEqual(self.bmc.tree[SETTINGS]["Attributes"], {})
        with self.assertRaises(IpmiError):
            self.optimizer.apply(plan["id"], "r640")
        self.assertEqual(self.bmc.if_match, [None, '"settings-0"'])

    def test_the_admin_approval_is_bound_to_the_reviewed_batch(self):
        self.optimizer.set_mode(True, "alice")
        plan = self.optimizer.propose("r640", "low_power", "bob")
        with self.optimizer.lock:
            self.optimizer._plan(plan["id"])["redfish"]["changes"]["SysProfile"] = "PerfOptimized"
        self.approve(plan)
        plan = self.plan(plan["id"])
        self.assertEqual((plan["state"], plan["stale"]), ("apply_failed", True))
        self.assertIn("approved batch no longer matches", plan["detail"])
        self.assertEqual(self.bmc.writes, [])

    def test_pending_readback_must_match_the_approved_batch_before_success_is_claimed(self):
        self.bmc = CoercingRedfishBios(DELL_ATTRIBUTES)
        self.hub.drivers["r640"] = FakeDriver(self.bmc)
        self.optimizer.set_mode(True, "alice")
        plan = self.optimizer.propose("r640", "low_power", "bob")
        self.approve(plan)
        plan = self.plan(plan["id"])
        self.assertEqual((plan["state"], plan["stale"]), ("apply_failed", True))
        self.assertIn("do not match the approved batch", plan["detail"])
        self.assertEqual(plan["apply"]["pending"]["SysProfile"], "Custom")
        with self.assertRaises(IpmiError) as retry:
            self.optimizer.apply(plan["id"], "r640")
        self.assertEqual(retry.exception.kind, "denied")
        self.assertEqual(len(self.bmc.patches()), 1)

    def test_a_complete_future_settings_resource_is_compared_as_effective_pending_writes(self):
        self.bmc = FullFutureRedfishBios(DELL_ATTRIBUTES)
        self.hub.drivers["r640"] = FakeDriver(self.bmc)
        self.optimizer.set_mode(True, "alice")
        plan = self.optimizer.propose("r640", "low_power", "bob")
        self.approve(plan)
        plan = self.plan(plan["id"])
        self.assertEqual(plan["state"], "pending_reboot")
        self.assertEqual(plan["apply"]["pending_state"], {"SysProfile": "PerfPerWattOptimizedOs"})
        self.assertGreater(len(self.bmc.tree[SETTINGS]["Attributes"]), 1)


class ChecklistPlanTest(OptimizerCase):
    def test_an_x9_plan_is_a_checklist_from_a_record_and_is_verified_from_a_new_record(self):
        none = self.optimizer.preview("x9", "virtualization", "bob")
        self.assertEqual((none["source"]["kind"], none["changes"]), ("none", []))
        self.optimizer.set_mode(True, "alice")
        with self.assertRaises(bios_optimize.BiosError):
            self.optimizer.propose("x9", "virtualization", "bob")
        self.optimizer.record("x9", {"vt_x": "disabled", "vt_d": "disabled", "hyperthreading": "enabled",
                                     "execute_disable": "enabled", "turbo": "enabled", "sriov": "enabled",
                                     "power_profile": "balanced"}, "bob", bios_version="2.3a")
        plan = self.optimizer.propose("x9", "virtualization", "bob")
        self.assertEqual(plan["method"], "checklist")
        self.assertEqual([c["id"] for c in plan["changes"]], ["power_profile", "vt_x", "vt_d"])
        self.assertTrue(any(w["kind"] == "cmos_battery" and w["severity"] == "high" for w in plan["warnings"]))
        kinds = [step["kind"] for step in plan["steps"]]
        self.assertEqual(kinds, ["precheck", "precheck", "enter_setup", "change", "change", "change", "save",
                                 "verify"])
        vt_x = next(step for step in plan["steps"] if step["setting"] == "vt_x")
        self.assertIn("Advanced > CPU Configuration > Intel Virtualization Technology", vt_x["text"])
        self.assertIn("[Enabled]", vt_x["check"])
        self.assertIn("Power Technology", plan["steps"][3]["text"])
        self.assertEqual(plan["steps"][-2]["keys"], ["f4", "enter"])
        self.assertTrue(all(key in sol.KEYS for step in plan["steps"] for key in step["keys"] or []))
        self.approve(plan)
        plan = self.plan(plan["id"])
        self.assertEqual(plan["state"], "approved")
        self.assertFalse([entry for entry in self.audit() if entry["tool"] == "apply_bios_plan"])
        plan = self.optimizer.step(plan["id"], 4, True, "done on the console", "bob")
        self.assertEqual((plan["steps"][3]["done"], plan["steps"][3]["done_by"]), (True, "bob"))
        with self.assertRaises(bios_optimize.BiosError):
            self.optimizer.verify(plan["id"], "bob")  # no record since the approval
        self.clock.now += 600
        # The agent read the screen: the values match, but nobody has reviewed them.
        self.hub.call("record_bios_settings", {"server": "x9", "settings": {"vt_x": "enabled", "vt_d": "enabled",
                                                                           "power_profile": "performance"}},
                      caller={"name": "hosted-agent", "access": "control"})
        plan = self.optimizer.verify(plan["id"], "bob")
        self.assertEqual(plan["state"], "mismatch")
        self.assertIn("not reviewed", plan["detail"])
        self.clock.now += 60
        self.optimizer.record("x9", {"vt_x": "enabled", "vt_d": "disabled", "power_profile": "performance"}, "bob")
        plan = self.optimizer.verify(plan["id"], "bob")
        self.assertEqual(plan["state"], "mismatch")
        self.assertIn("vt_d", plan["detail"])
        self.clock.now += 60
        self.optimizer.record("x9", {"vt_x": "enabled", "vt_d": "enabled", "power_profile": "performance"}, "bob")
        self.assertEqual(self.optimizer.verify(plan["id"], "bob")["state"], "verified")
        tools = [entry["tool"] for entry in self.audit()]
        for tool in ("bios_optimize_mode", "bios_record", "bios_proposal", "agent_approval", "bios_step",
                     "bios_verify", "record_bios_settings"):
            self.assertIn(tool, tools)

    def test_boot_failure_rollback_reverses_an_unverifiable_checklist_batch(self):
        """After a first-boot POST failure there is no post-change checklist record. The ordinary
        comparison still refuses a no-op-looking rollback, while the explicit boot-failure mode uses
        the approved batch itself as the applied-state evidence and reverses all of it for review."""
        self.optimizer.set_mode(True, "alice")
        self.optimizer.record("x9", {"vt_x": "disabled", "vt_d": "disabled", "hyperthreading": "enabled",
                                     "execute_disable": "enabled", "turbo": "enabled", "sriov": "enabled",
                                     "power_profile": "balanced"}, "bob", bios_version="2.3a")
        plan = self.optimizer.propose("x9", "virtualization", "bob")
        self.approve(plan)
        self.assertEqual(self.plan(plan["id"])["state"], "approved")
        with self.assertRaisesRegex(bios_optimize.BiosError, "nothing to change"):
            self.optimizer.rollback(plan["id"], "bob")

        rollback = self.optimizer.rollback(plan["id"], "experiments", assume_applied=True)
        self.assertEqual((rollback["kind"], rollback["method"], rollback["state"], rollback["rollback_of"]),
                         ("rollback", "checklist", "awaiting_approval", plan["id"]))
        self.assertEqual({change["id"]: (change["from"], change["to"]) for change in rollback["changes"]},
                         {"power_profile": ("performance", "balanced"),
                          "vt_x": ("enabled", "disabled"), "vt_d": ("enabled", "disabled")})
        self.assertTrue(rollback["source"].get("assumed_applied"))
        self.assertIn("assumed_current", {warning["kind"] for warning in rollback["warnings"]})
        self.assertTrue(any(step["kind"] == "change" and step.get("setting") == "vt_x"
                            for step in rollback["steps"]))

    def test_boot_failure_mode_keeps_a_verified_checklist_rollback_evidence_based(self):
        """The assumption is only a fallback for the unverifiable boot failure. When the post-change
        record exists and already covers the whole batch, the same call keeps the measured current
        values rather than overwriting that evidence with the assumption."""
        self.optimizer.set_mode(True, "alice")
        before = {"vt_x": "disabled", "vt_d": "disabled", "hyperthreading": "enabled",
                  "execute_disable": "enabled", "turbo": "enabled", "sriov": "enabled",
                  "power_profile": "balanced"}
        after = dict(before, vt_x="enabled", vt_d="enabled", power_profile="performance")
        self.optimizer.record("x9", before, "bob", bios_version="2.3a")
        plan = self.optimizer.propose("x9", "virtualization", "bob")
        self.approve(plan)
        self.clock.now += 60
        self.optimizer.record("x9", after, "bob", bios_version="2.3a")
        self.assertEqual(self.optimizer.verify(plan["id"], "bob")["state"], "verified")

        rollback = self.optimizer.rollback(plan["id"], "experiments", assume_applied=True)
        self.assertFalse((rollback.get("source") or {}).get("assumed_applied"))
        self.assertNotIn("assumed_current", {warning["kind"] for warning in rollback["warnings"]})
        self.assertEqual({change["id"]: (change["from"], change["to"]) for change in rollback["changes"]},
                         {"power_profile": ("performance", "balanced"),
                          "vt_x": ("enabled", "disabled"), "vt_d": ("enabled", "disabled")})

    def test_a_checklist_is_closed_when_cooling_drifts_before_approval(self):
        tuner = self.thermal()
        self.optimizer.set_mode(True, "alice")
        self.optimizer.record("x9", {"vt_x": "disabled", "vt_d": "disabled", "hyperthreading": "enabled",
                                     "execute_disable": "enabled", "turbo": "enabled", "sriov": "enabled",
                                     "power_profile": "balanced"}, "bob")
        plan = self.optimizer.propose("x9", "virtualization", "bob")
        tuner.report.return_value["policy"]["classes"][0]["effective_target"] = 68
        self.approve(plan)
        plan = self.plan(plan["id"])
        self.assertEqual((plan["state"], plan["stale"]), ("apply_failed", True))
        self.assertIn("current cooling intent", plan["detail"])
        with self.assertRaises(bios_optimize.BiosError):
            self.optimizer.step(plan["id"], 1, True, "", "bob")
        self.assertFalse([entry for entry in self.audit() if entry["tool"] == "apply_bios_plan"])

    def test_a_checklist_approval_is_bound_to_the_reviewed_steps(self):
        self.optimizer.set_mode(True, "alice")
        self.optimizer.record("x9", {"network_stack": "disabled"}, "bob")
        plan = self.optimizer.propose("x9", "netboot", "bob")
        with self.optimizer.lock:
            step = next(step for step in self.optimizer._plan(plan["id"])["steps"] if step["kind"] == "change")
            step["text"] += " Tampered."
        self.approve(plan)
        plan = self.plan(plan["id"])
        self.assertEqual((plan["state"], plan["stale"]), ("apply_failed", True))
        self.assertIn("reviewed batch no longer matches", plan["detail"])

    def test_unrecorded_settings_become_check_steps_and_paths_from_a_walk_are_used(self):
        self.optimizer.set_mode(True, "alice")
        self.optimizer.record("x9", {"network_stack": "disabled"}, "bob",
                              paths={"network_stack": {"path": ["Advanced", "Network Stack Configuration"],
                                                       "item": "Network Stack"}})
        plan = self.optimizer.preview("x9", "netboot", "bob")
        steps = {step["setting"]: step["text"] for step in plan["steps"] if step["kind"] == "change"}
        self.assertIn("Advanced > Network Stack Configuration > Network Stack", steps["network_stack"])
        self.assertNotIn("expected from the board's manual", steps["network_stack"])
        self.assertIn("was not recorded", steps["ipv4_pxe"])
        self.assertIn("UEFI only", steps["pxe_oprom"])
        self.assertTrue(any(c.get("check_only") for c in plan["changes"]))

    def test_policy_is_read_only_and_bound_to_this_machine(self):
        tuner = self.hub.thermal = Mock()
        tuner.machine.return_value = {"guid": "one"}
        tuner.report.return_value = {"policy": {"mode": "auto", "profile": "cool", "control_enabled": True,
                                      "classes": [{"class": "cpu", "effective_target": 62, "limit": 85}]},
                                     "engaged": True, "fault": None}

        def warning():
            plan = self.optimizer.preview("x9", "low_power", "bob")
            return next(w for w in plan["warnings"] if w["kind"] == "fan_policy")

        self.assertIn("CPU target 62 °C, limit 85 °C", warning()["text"])
        tuner.machine.assert_called_with("x9")
        tuner.report.return_value["engaged"] = False
        self.assertEqual(warning()["severity"], "warning")
        tuner.report.return_value["fault"] = "sensor unavailable"
        self.assertEqual(warning()["severity"], "high")
        tuner.machine.side_effect = [{"guid": "one"}, {"guid": "two"}]
        self.assertIn("No verified", warning()["text"])
        tuner.machine.side_effect = bios_optimize.TuningError("different server")
        tuner.report.reset_mock()
        self.assertIn("No verified", warning()["text"])
        tuner.report.assert_not_called()
        tuner.propose.assert_not_called()

    def test_low_power_with_fans_at_full_is_warned_about(self):
        self.optimizer.record("x9", {"power_profile": "performance"}, "bob")
        plan = self.optimizer.preview("x9", "low_power", "bob")
        self.assertIn("fans", {w["kind"] for w in plan["warnings"]})


class McpToolsTest(OptimizerCase):
    def test_tool_levels_and_the_redfish_read_without_the_hub(self):
        reader = mcp.McpServer(self.hub, output=None, caller={"name": "token:r", "access": "read"})
        names = {tool["name"] for tool in reader.dispatch("tools/list", {})["tools"]}
        self.assertTrue({"bios_profiles", "get_bios_settings", "preview_bios_plan", "propose_bios_plan"} <= names)
        self.assertFalse({"record_bios_settings", "apply_bios_plan"} & names)
        self.assertFalse(mcp.TOOLS_BY_NAME["propose_bios_plan"]["annotations"]["readOnlyHint"])
        self.assertTrue(mcp.is_destructive("apply_bios_plan", {}))
        with self.assertRaises(mcp.ToolError):
            self.hub.call("record_bios_settings", {"server": "x9", "settings": "vt_x=enabled"},
                          caller={"name": "a", "access": "control"})
        result, _ = self.hub.call("get_bios_settings", {"server": "r640"}, caller={"name": "a", "access": "read"})
        self.assertEqual((result["source"], result["settings"]["vt_x"]["value"]), ("redfish", "disabled"))
        # Without kvm-hub (kvm-mcp over stdio) the Redfish read still works; records and plans do not.
        self.hub.bios = None
        result, _ = self.hub.call("get_bios_settings", {"server": "r640", "raw": True},
                                  caller={"name": "a", "access": "read"})
        self.assertEqual(result["attributes"]["ProcVirtualization"], "Disabled")
        with self.assertRaises(IpmiError) as caught:
            self.hub.call("get_bios_settings", {"server": "x9"}, caller={"name": "a", "access": "read"})
        self.assertEqual(caught.exception.kind, "unsupported")
        reply = mcp.McpServer(self.hub, output=None).call_tool("preview_bios_plan",
                                                               {"server": "r640", "profile": "netboot"})
        self.assertTrue(reply["isError"])

    def test_the_hosted_agent_sees_the_tools_and_must_ask_before_recording(self):
        names = {spec["name"] for spec in hosted.tool_specs("control")}
        self.assertTrue({"propose_bios_plan", "record_bios_settings"} <= names)
        self.assertNotIn("apply_bios_plan", names)
        values = dict(self.config.load(), ACCESS="control", CONFIRM="control")
        call = {"name": "record_bios_settings", "arguments": {"server": "x9", "settings": {"vt_x": "enabled"}},
                "truncated": False}
        self.assertEqual(self.agents._gate(call, values), "ask")


try:
    from test_hub_gateway import GatewayCase  # noqa: E402
except ImportError:  # pragma: no cover - only when the gateway's test helpers are missing
    GatewayCase = None


@unittest.skipIf(GatewayCase is None, "needs test_hub_gateway")
class BiosApiTest(GatewayCase if GatewayCase else unittest.TestCase):
    """The /hub/api/bios routes on a running kvm-hub, against the fake X9."""

    def test_roles_records_previews_and_a_proposal_through_the_api(self):
        admin, op, viewer = {"Cookie": "session=admin"}, {"Cookie": "session=op"}, {"Cookie": "session=view"}
        self.assertEqual(self.json_request("GET", "/hub/api/bios")[0], 401)
        status, state = self.json_request("GET", "/hub/api/bios", headers=viewer)
        self.assertEqual((status, state["mode"]["enabled"]), (200, False))
        self.assertEqual([s["name"] for s in state["servers"]], ["x9-lab"])
        self.assertIn("virtualization", state["profiles"])
        self.assertEqual(self.json_request("PUT", "/hub/api/bios/mode", {"enabled": True}, op)[0], 403)
        self.assertEqual(self.json_request("POST", "/hub/api/bios/servers/x9-lab/record",
                                           {"settings": {"vt_x": "disabled"}}, viewer)[0], 403)
        status, body = self.json_request("POST", "/hub/api/bios/servers/x9-lab/record",
                                         {"settings": {"vt_x": "sideways"}}, op)
        self.assertEqual(status, 400)
        status, body = self.json_request("POST", "/hub/api/bios/servers/x9-lab/record",
                                         {"settings": {"vt_x": "disabled", "vt_d": "enabled"},
                                          "bios_version": "2.3a"}, op)
        self.assertEqual((status, body["record"]["reviewed"]), (201, True))
        status, settings = self.json_request("GET", "/hub/api/bios/servers/x9-lab/settings", headers=viewer)
        self.assertEqual((status, settings["source"], settings["settings"]["vt_x"]["value"]),
                         (200, "record", "disabled"))
        status, body = self.json_request("POST", "/hub/api/bios/servers/x9-lab/preview",
                                         {"profile": "virtualization"}, viewer)
        self.assertEqual((status, body["plan"]["method"]), (200, "checklist"))
        self.assertEqual(self.json_request("POST", "/hub/api/bios/plans",
                                           {"server": "x9-lab", "profile": "virtualization"}, op)[0], 409)
        self.assertEqual(self.json_request("PUT", "/hub/api/bios/mode", {"enabled": True}, admin)[0], 200)
        status, body = self.json_request("POST", "/hub/api/bios/plans",
                                         {"server": "x9-lab", "profile": "virtualization"}, op)
        self.assertEqual((status, body["plan"]["state"]), (201, "awaiting_approval"))
        plan = body["plan"]
        self.assertEqual(self.json_request("GET", f"/hub/api/bios/plans/{plan['id']}", headers=viewer)[1]["plan"]["id"],
                         plan["id"])
        awaiting = self.json_request("GET", f"/hub/api/agent/conversations/{plan['conversation']}",
                                     headers=op)[1]["awaiting"]
        decide = {"conversation": plan["conversation"], "approve": True, "proposal": awaiting["id"],
                  "digest": awaiting["digest"]}
        status, body = self.json_request("POST", "/hub/api/agent/decide", decide, op)
        self.assertEqual(status, 400)
        self.assertIn("only an admin", body["error"])
        self.assertEqual(self.json_request("POST", "/hub/api/agent/decide", decide, admin)[0], 200)
        path = f"/hub/api/bios/plans/{plan['id']}"
        plan = self.wait_for(lambda: (lambda p: p if p["state"] != "awaiting_approval" else None)(
            self.json_request("GET", path, headers=viewer)[1]["plan"]))
        self.assertEqual(plan["state"], "approved")
        status, body = self.json_request("POST", f"/hub/api/bios/plans/{plan['id']}/step", {"step": 1}, op)
        self.assertEqual((status, body["plan"]["steps"][0]["done"]), (200, True))
        self.assertEqual(self.json_request("POST", f"/hub/api/bios/plans/{plan['id']}/verify", {}, op)[0], 409)
        self.assertEqual(self.json_request("GET", "/hub/api/bios/plans/bdeadbeef00", headers=viewer)[0], 404)
        self.assertEqual(self.json_request("GET", "/hub/api/bios/servers/nope/settings", headers=viewer)[0], 404)
        audit = [json.loads(line) for line in self.work.audit.read_text().splitlines()]
        self.assertTrue(any(entry["tool"] == "bios_optimize_mode" and entry["actor"] == "alice" for entry in audit))


if __name__ == "__main__":
    unittest.main()
