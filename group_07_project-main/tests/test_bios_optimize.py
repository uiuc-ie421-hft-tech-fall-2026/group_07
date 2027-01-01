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
        self.version = 1

    def tag(self):
        return f'"settings-{self.version}"'

    def request(self, path, data=None, headers=None, timeout=None, method=None):
        if data is not None:
            body = json.loads(data)
            self.writes.append((method or "POST", path, body))
            if method == "PATCH" and path == SETTINGS:
                sent = (headers or {}).get("If-Match")
                if sent is not None and sent != self.tag():
                    return 412, {}, b'{"error": {"message": "ETag mismatch"}}'
                self.tree[SETTINGS]["Attributes"].update(body["Attributes"])
                self.version += 1
                return 202, {}, b""
            return 405, {}, b'{"error": {"message": "not allowed"}}'
        if path not in self.tree:
            return 404, {}, b'{"error": {"message": "not found"}}'
        reply_headers = {"ETag": self.tag()} if path == SETTINGS else {}
        return 200, reply_headers, json.dumps(self.tree[path]).encode()

    def reboot(self):
        self.tree[BIOS]["Attributes"].update(self.tree[SETTINGS]["Attributes"])
        self.tree[SETTINGS]["Attributes"] = {}
        self.version += 1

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
        self.header = header
        self.if_match = []

    def request(self, path, data=None, headers=None, timeout=None, method=None):
        tag = self.tag()
        if method == "PATCH" and path == SETTINGS:
            sent = (headers or {}).get("If-Match")
            self.if_match.append(sent)
            if sent is None:
                return 428, {}, b'{"error": {"message": "If-Match required"}}'
            if sent not in (tag, "*"):
                return 412, {}, b'{"error": {"message": "ETag mismatch"}}'
        status, reply_headers, body = super().request(path, data, headers, timeout, method)
        if path == SETTINGS and method is None and data is None:
            if self.header:
                reply_headers = {**reply_headers, "ETag": tag}
            else:
                reply_headers = {key: value for key, value in reply_headers.items() if key.lower() != "etag"}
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


class ConcurrentPendingRaceBios(FakeRedfishBios):
    """A probe for the compare-and-set boundary: another pending write lands after the final read
    but before this plan's PATCH is evaluated."""

    def request(self, path, data=None, headers=None, timeout=None, method=None):
        if method == "PATCH" and path == SETTINGS:
            self.tree[SETTINGS]["Attributes"]["MemTest"] = "Enabled"
            self.version += 1
        return super().request(path, data, headers, timeout, method)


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

    def test_read_redfish_carries_the_settings_resource_etag_from_header_or_body(self):
        for header in (True, False):
            info = bios.read_redfish(self.client(SupermicroIfMatchBios(DELL_ATTRIBUTES, header=header)),
                                     registry=False)
            self.assertEqual(info["settings_etag"], '"settings-1"')

    def test_an_unanchored_patch_the_bmc_refuses_without_if_match_keeps_the_legacy_retry(self):
        for header in (True, False):   # the ETag header, or @odata.etag in the body
            bmc = SupermicroIfMatchBios(DELL_ATTRIBUTES, header=header)
            self.client(bmc).patch(SETTINGS, {"Attributes": {"ProcVirtualization": "Enabled"}})
            self.assertEqual(bmc.if_match, [None, '"settings-1"'])
            self.assertEqual(bmc.tree[SETTINGS]["Attributes"], {"ProcVirtualization": "Enabled"})

    def test_a_bios_write_sends_the_reviewed_etag_even_when_the_bmc_does_not_require_one(self):
        bmc = FakeRedfishBios(DELL_ATTRIBUTES)
        client = self.client(bmc)
        sent = []
        original = bmc.request
        bmc.request = lambda path, data=None, headers=None, timeout=None, method=None: (
            sent.append((method, (headers or {}).get("If-Match"))), original(path, data, headers, timeout, method))[1]
        pending = bios.apply_redfish(client, SETTINGS, {"ProcVirtualization": "Enabled"}, ["OnReset"],
                                     if_match='"settings-1"')
        self.assertEqual([entry for entry in sent if entry[0] == "PATCH"], [("PATCH", '"settings-1"')])
        self.assertEqual(pending["pending"], {"ProcVirtualization": "Enabled"})

    def test_a_bios_write_without_a_settings_etag_fails_closed(self):
        bmc = SupermicroNoEtagBios(DELL_ATTRIBUTES)
        with self.assertRaises(IpmiError) as caught:
            bios.apply_redfish(self.client(bmc), SETTINGS, {"ProcVirtualization": "Enabled"}, ["OnReset"])
        self.assertEqual(caught.exception.kind, "conflict")
        self.assertEqual(bmc.if_match, [])
        self.assertEqual(bmc.tree[SETTINGS]["Attributes"], {})

    def test_a_stale_etag_is_reported_not_retried(self):
        bmc = SupermicroIfMatchBios(DELL_ATTRIBUTES)
        client = self.client(bmc)
        with self.assertRaises(IpmiError) as caught:
            client.patch(SETTINGS, {"Attributes": {"ProcVirtualization": "Enabled"}}, if_match='"settings-0"')
        self.assertEqual(caught.exception.kind, "conflict")
        self.assertEqual(bmc.if_match, ['"settings-0"'])
        self.assertEqual(bmc.tree[SETTINGS]["Attributes"], {})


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

    def test_serial_console_redirection_is_not_mistaken_for_a_serial_number(self):
        self.assertFalse(bios.sensitive_attribute("SerialConsoleRedirection", "Enabled"))
        self.assertFalse(bios.sensitive_attribute("SerialPortConsoleRedirection", "Enabled"))
        self.assertTrue(bios.sensitive_attribute("SystemSerialNumber", "ABC123"))
        self.assertTrue(bios.sensitive_attribute("BoardSerial", "ABC123"))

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
        self.assertEqual(plan["redfish"]["settings_etag"], '"settings-1"')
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

    def test_a_decision_losing_the_transition_cannot_resurrect_a_withdrawn_plan(self):
        self.optimizer.set_mode(True, "alice")
        plan = self.optimizer.propose("r640", "low_power", "bob")
        original_transition = self.optimizer._decision_transition
        raced = []

        def racing_transition(plan_id, expected_batch, **fields):
            # The withdrawal wins in the narrow gap between the decision callback's first read and
            # its final transition. The real transition must compare state again instead of writing.
            with self.optimizer.lock:
                current = self.optimizer._plan(plan_id)
                if current["state"] == "awaiting_approval":
                    current.update(state="withdrawn", detail="Withdrawn concurrently; nothing was done.")
                    self.optimizer._save()
                    raced.append(plan_id)
            return original_transition(plan_id, expected_batch, **fields)

        self.optimizer._decision_transition = racing_transition
        self.approve(plan)
        plan = self.plan(plan["id"])
        self.assertEqual(raced, [plan["id"]])
        self.assertEqual(plan["state"], "withdrawn")
        self.assertIsNone(plan["approval"])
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

    def test_a_restart_scrubs_sensitive_snapshots_left_by_an_older_state_file(self):
        secret = "FAN06_LEGACY_SNAPSHOT_SECRET"
        path = self.dir / "agent" / "bios.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"mode": {"enabled": True}, "records": {}, "plans": [
            {"id": "bdeadbeef01", "state": "verified",
             "items": [{"id": "vt_x", "attribute": "BmcAdminPwd", "raw": secret, "pending_raw": secret}],
             "changes": [{"id": "vt_x", "attribute": "BmcAdminPwd", "raw_from": secret, "raw_to": secret}],
             "redfish": {"snapshot": {"BmcAdminPwd": secret, "SysProfile": "Custom"}, "pending": {},
                         "changes": {"BmcAdminPwd": secret}},
             "apply": {"pending_state": {"BmcAdminPwd": secret}}}]}))
        restarted = self.make()
        plan = restarted.get("bdeadbeef01")
        self.assertEqual(plan["redfish"]["snapshot"]["BmcAdminPwd"], bios.REDACTED)
        self.assertEqual(plan["redfish"]["snapshot"]["SysProfile"], "Custom")
        self.assertEqual(plan["redfish"]["changes"]["BmcAdminPwd"], bios.REDACTED)
        self.assertEqual(plan["items"][0]["raw"], bios.REDACTED)
        self.assertEqual(plan["items"][0]["pending_raw"], bios.REDACTED)
        self.assertEqual((plan["changes"][0]["raw_from"], plan["changes"][0]["raw_to"]),
                         (bios.REDACTED, bios.REDACTED))
        self.assertEqual(plan["apply"]["pending_state"]["BmcAdminPwd"], bios.REDACTED)
        self.assertIn("BmcAdminPwd", plan["redfish"]["snapshot_fingerprints"])
        self.assertNotIn(secret, path.read_text())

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

    def test_sensitive_raw_snapshot_values_are_redacted_but_still_drift_checked(self):
        secret = "FAN06_SYNTHETIC_PASSWORD_SECRET"
        replacement = "FAN06_SYNTHETIC_REPLACEMENT_SECRET"
        attributes = dict(DELL_ATTRIBUTES, BmcSetupPassword=secret)
        self.bmc = FakeRedfishBios(attributes)
        self.hub.drivers["r640"] = FakeDriver(self.bmc)
        self.optimizer.set_mode(True, "alice")
        plan = self.optimizer.propose("r640", "low_power", "bob")
        self.assertEqual(plan["redfish"]["snapshot"]["BmcSetupPassword"], bios.REDACTED)
        self.assertIn("BmcSetupPassword", plan["redfish"]["snapshot_fingerprints"])
        self.assertNotIn(secret, json.dumps(plan))
        settings = self.optimizer.settings("r640", raw=True)
        self.assertEqual(settings["attributes"]["BmcSetupPassword"], bios.REDACTED)
        self.assertNotIn(secret, json.dumps(settings))
        self.bmc.attributes()["BmcSetupPassword"] = replacement
        self.approve(plan)
        plan = self.plan(plan["id"])
        self.assertEqual((plan["state"], plan["stale"]), ("apply_failed", True))
        self.assertIn("BmcSetupPassword", plan["detail"])
        self.assertEqual(self.bmc.patches(), [])
        persisted = (self.dir / "agent" / "bios.json").read_text()
        self.assertNotIn(secret, persisted)
        self.assertNotIn(replacement, persisted)

    def test_a_sensitive_preexisting_pending_write_is_redacted_and_preserved_exactly(self):
        secret = "FAN06_SYNTHETIC_PENDING_SECRET"
        self.bmc.tree[SETTINGS]["Attributes"] = {"BmcAdminPwd": secret}
        self.optimizer.set_mode(True, "alice")
        plan = self.optimizer.propose("r640", "low_power", "bob")
        self.assertEqual(plan["redfish"]["pending"], {"BmcAdminPwd": bios.REDACTED})
        self.assertNotIn(secret, json.dumps(plan))
        self.approve(plan)
        plan = self.plan(plan["id"])
        self.assertEqual(plan["state"], "pending_reboot")
        self.assertEqual(self.bmc.tree[SETTINGS]["Attributes"]["BmcAdminPwd"], secret)
        self.assertEqual(plan["apply"]["pending_state"]["BmcAdminPwd"], bios.REDACTED)
        self.assertNotIn(secret, json.dumps(plan))
        self.assertNotIn(secret, (self.dir / "agent" / "bios.json").read_text())

    def test_a_catalog_mapped_sensitive_attribute_is_redacted_and_never_written(self):
        sensitive = "BmcSetupPassword"
        current_secret = "FAN06_CURRENT_RAW_SECRET"
        target_secret = "FAN06_TARGET_RAW_SECRET"
        names = bios.SETTINGS["vt_x"]["redfish"]["names"]
        self.assertNotIn(sensitive, names)
        names[sensitive] = {"enabled": [target_secret], "disabled": [current_secret]}
        self.addCleanup(lambda: names.pop(sensitive, None))
        attributes = dict(DELL_ATTRIBUTES)
        del attributes["ProcVirtualization"]
        attributes[sensitive] = current_secret
        self.bmc = FakeRedfishBios(attributes)
        self.hub.drivers["r640"] = FakeDriver(self.bmc)
        self.optimizer.set_mode(True, "alice")

        preview = self.optimizer.preview("r640", "virtualization", "bob")
        item = next(item for item in preview["items"] if item["id"] == "vt_x")
        self.assertEqual((item["status"], item["sensitive_write_refused"], item["raw"]),
                         ("unknown", True, bios.REDACTED))
        self.assertNotIn("raw_target", item)
        self.assertNotIn(sensitive, preview["redfish"]["changes"])
        self.assertNotIn(current_secret, json.dumps(preview))
        self.assertNotIn(target_secret, json.dumps(preview))

        plan = self.optimizer.propose("r640", "virtualization", "bob")
        warning = next(w for w in plan["warnings"] if w["kind"] == "sensitive_setting")
        self.assertEqual(warning["severity"], "high")
        self.assertNotIn("vt_x", [change["id"] for change in plan["changes"]])
        self.assertNotIn(current_secret, json.dumps(plan))
        self.assertNotIn(target_secret, json.dumps(plan))
        self.assertNotIn(current_secret, self.optimizer.proposal_text(plan))
        self.assertNotIn(target_secret, self.optimizer.proposal_text(plan))
        persisted = (self.dir / "agent" / "bios.json").read_text()
        self.assertNotIn(current_secret, persisted)
        self.assertNotIn(target_secret, persisted)

        self.approve(plan)
        plan = self.plan(plan["id"])
        self.assertEqual(plan["state"], "pending_reboot")
        self.assertTrue(self.bmc.patches())
        self.assertIn("IntelVtd", self.bmc.patches()[0]["Attributes"])  # ordinary writes still happen
        self.assertNotIn(sensitive, self.bmc.patches()[0]["Attributes"])
        self.assertNotIn(current_secret, json.dumps(self.bmc.writes))
        self.assertNotIn(target_secret, json.dumps(self.bmc.writes))

    def test_serial_console_redirection_remains_an_ordinary_redfish_write(self):
        attributes = dict(DELL_ATTRIBUTES, SerialConsoleRedirection="Disabled")
        self.bmc = FakeRedfishBios(attributes)
        self.hub.drivers["r640"] = FakeDriver(self.bmc)
        self.optimizer.set_mode(True, "alice")
        plan = self.optimizer.propose("r640", "netboot", "bob")
        change = next(change for change in plan["changes"] if change["id"] == "console_redirection")
        self.assertEqual((change["attribute"], change["raw_from"], change["raw_to"]),
                         ("SerialConsoleRedirection", "Disabled", "Enabled"))
        self.assertEqual(plan["redfish"]["changes"], {"SerialConsoleRedirection": "Enabled"})
        self.assertFalse(any(w["kind"] == "sensitive_setting" for w in plan["warnings"]))
        self.approve(plan)
        self.assertEqual(self.bmc.patches()[0]["Attributes"], {"SerialConsoleRedirection": "Enabled"})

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

    def test_unverified_cooling_is_prominent_in_review_and_apply_evidence(self):
        self.optimizer.set_mode(True, "alice")
        plan = self.optimizer.propose("r640", "low_power", "bob")
        warning = next(w for w in plan["warnings"] if w["kind"] == "fan_policy")
        self.assertEqual(warning["severity"], "warning")
        self.assertIn("cooling intent is unverified", warning["text"])
        self.assertIn("cooling intent is unverified", self.optimizer.proposal_text(plan))
        self.approve(plan)
        plan = self.plan(plan["id"])
        self.assertEqual(plan["state"], "pending_reboot")  # surfaced as evidence, not silently treated as verified
        self.assertFalse(plan["approval"]["cooling_verified"])
        self.assertEqual(plan["approval"]["cooling"]["reason"], "unconfigured")
        self.assertFalse(plan["apply"]["cooling_verified"])
        before_reset = self.optimizer.verify(plan["id"], "bob")
        self.assertFalse(before_reset["verification"]["cooling_verified"])
        self.assertEqual(before_reset["verification"]["reviewed_cooling"]["reason"], "unconfigured")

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
        original_patch = client.patch
        client.patch = lambda path, body, if_match=None: original_patch(path, body, if_match='"settings-0"')
        self.approve(plan)
        plan = self.plan(plan["id"])
        self.assertEqual((plan["state"], plan["stale"]), ("apply_failed", True))
        self.assertEqual(self.bmc.if_match, ['"settings-0"'])
        self.assertEqual(self.bmc.tree[SETTINGS]["Attributes"], {})
        with self.assertRaises(IpmiError):
            self.optimizer.apply(plan["id"], "r640")
        self.assertEqual(self.bmc.if_match, ['"settings-0"'])

    def test_a_concurrent_pending_write_between_readback_and_patch_loses_the_compare_and_set(self):
        self.bmc = ConcurrentPendingRaceBios(DELL_ATTRIBUTES)
        self.hub.drivers["r640"] = FakeDriver(self.bmc)
        self.optimizer.set_mode(True, "alice")
        plan = self.optimizer.propose("r640", "low_power", "bob")
        self.approve(plan)
        plan = self.plan(plan["id"])
        self.assertEqual((plan["state"], plan["stale"]), ("apply_failed", True))
        # The competing intent remains, but none of this plan's values overwrote it or rode alongside it.
        self.assertEqual(self.bmc.tree[SETTINGS]["Attributes"], {"MemTest": "Enabled"})
        self.assertNotIn("SysProfile", self.bmc.tree[SETTINGS]["Attributes"])
        with self.assertRaises(IpmiError):
            self.optimizer.apply(plan["id"], "r640")
        self.assertEqual(self.bmc.tree[SETTINGS]["Attributes"], {"MemTest": "Enabled"})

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

    def test_a_newer_record_before_approval_stales_the_checklist(self):
        self.optimizer.set_mode(True, "alice")
        self.optimizer.record("x9", {"network_stack": "disabled"}, "bob")
        plan = self.optimizer.propose("x9", "netboot", "bob")
        self.assertEqual(plan["source"]["record_digest"], bios_optimize.record_digest(self.optimizer.latest_record("x9")))
        self.clock.now += 60
        self.optimizer.record("x9", {"network_stack": "enabled"}, "carol")  # contradictory newer evidence
        self.approve(plan)
        plan = self.plan(plan["id"])
        self.assertEqual((plan["state"], plan["stale"]), ("apply_failed", True))
        self.assertIn("newer BIOS record exists", plan["detail"])
        with self.assertRaises(bios_optimize.BiosError):
            self.optimizer.step(plan["id"], 1, True, "", "bob")

    def test_the_frozen_source_record_is_validated_before_checklist_use(self):
        self.optimizer.set_mode(True, "alice")
        self.optimizer.record("x9", {"network_stack": "disabled"}, "bob")
        plan = self.optimizer.propose("x9", "netboot", "bob")
        with self.optimizer.lock:
            record = self.optimizer.state["records"]["x9"][-1]
            record["settings"]["network_stack"] = "enabled"  # damaged stored evidence, not a new record
            self.optimizer._save()
        self.approve(plan)
        plan = self.plan(plan["id"])
        self.assertEqual((plan["state"], plan["stale"]), ("apply_failed", True))
        self.assertIn("reviewed BIOS record no longer matches", plan["detail"])

    def test_damaged_source_evidence_closes_an_approved_checklist_before_step_use(self):
        self.optimizer.set_mode(True, "alice")
        self.optimizer.record("x9", {"network_stack": "disabled"}, "bob")
        plan = self.optimizer.propose("x9", "netboot", "bob")
        self.approve(plan)
        self.assertEqual(self.plan(plan["id"])["state"], "approved")
        with self.optimizer.lock:
            record = self.optimizer.state["records"]["x9"][-1]
            record["settings"]["network_stack"] = "enabled"
            self.optimizer._save()
        with self.assertRaises(bios_optimize.BiosError) as stepped:
            self.optimizer.step(plan["id"], 1, True, "", "bob")
        self.assertIn("reviewed BIOS record no longer matches", str(stepped.exception))
        self.assertEqual((self.plan(plan["id"])["state"], self.plan(plan["id"])["stale"]),
                         ("apply_failed", True))

    def test_a_newer_record_before_checklist_use_requires_fresh_review(self):
        self.optimizer.set_mode(True, "alice")
        self.optimizer.record("x9", {"network_stack": "disabled"}, "bob")
        plan = self.optimizer.propose("x9", "netboot", "bob")
        self.approve(plan)
        self.assertEqual(self.plan(plan["id"])["state"], "approved")
        self.clock.now += 60
        self.optimizer.record("x9", {"network_stack": "enabled"}, "carol")
        with self.assertRaises(bios_optimize.BiosError) as stepped:
            self.optimizer.step(plan["id"], 1, True, "", "bob")
        self.assertIn("newer BIOS record exists since this checklist was approved", str(stepped.exception))
        self.assertEqual((self.plan(plan["id"])["state"], self.plan(plan["id"])["stale"]),
                         ("apply_failed", True))

    def strip_legacy_record_boundary(self, plan_id):
        with self.optimizer.lock:
            approval = self.optimizer._plan(plan_id)["approval"]
            approval.pop("after_record", None)
            approval.pop("after_record_digest", None)
            self.optimizer._save()

    def test_a_legacy_approved_checklist_verifies_from_the_approval_timestamp_boundary(self):
        self.optimizer.set_mode(True, "alice")
        self.optimizer.record("x9", {"network_stack": "disabled"}, "bob")
        plan = self.optimizer.propose("x9", "netboot", "bob")
        self.approve(plan)
        self.strip_legacy_record_boundary(plan["id"])

        plan = self.optimizer.step(plan["id"], 1, True, "already done", "bob")
        self.assertTrue(plan["steps"][0]["done"])
        with self.assertRaises(bios_optimize.BiosError) as premature:
            self.optimizer.verify(plan["id"], "bob")
        self.assertIn("record the settings as they are now", str(premature.exception))
        self.clock.now += 60
        self.optimizer.record("x9", {"network_stack": "enabled", "ipv4_pxe": "enabled", "pxe_oprom": "uefi",
                                     "console_redirection": "enabled"}, "bob")
        self.assertEqual(self.optimizer.verify(plan["id"], "bob")["state"], "verified")

    def test_a_legacy_approved_checklist_closes_on_newer_record_evidence_before_step_use(self):
        self.optimizer.set_mode(True, "alice")
        self.optimizer.record("x9", {"network_stack": "disabled"}, "bob")
        plan = self.optimizer.propose("x9", "netboot", "bob")
        self.approve(plan)
        self.strip_legacy_record_boundary(plan["id"])
        self.clock.now += 60
        self.optimizer.record("x9", {"network_stack": "enabled"}, "carol")
        with self.assertRaises(bios_optimize.BiosError) as stepped:
            self.optimizer.step(plan["id"], 1, True, "", "bob")
        self.assertIn("newer BIOS record exists since this checklist was approved", str(stepped.exception))
        self.assertEqual((self.plan(plan["id"])["state"], self.plan(plan["id"])["stale"]),
                         ("apply_failed", True))

    def test_checklist_step_use_rechecks_cooling(self):
        tuner = self.thermal()
        self.optimizer.set_mode(True, "alice")
        self.optimizer.record("x9", {"network_stack": "disabled"}, "bob")
        plan = self.optimizer.propose("x9", "netboot", "bob")
        self.approve(plan)
        plan = self.plan(plan["id"])
        self.assertEqual(plan["state"], "approved")
        tuner.report.return_value["policy"]["profile"] = "quiet"
        with self.assertRaises(bios_optimize.BiosError) as stepped:
            self.optimizer.step(plan["id"], 1, True, "", "bob")
        self.assertIn("fan policy or its target changed", str(stepped.exception))
        self.assertEqual((self.plan(plan["id"])["state"], self.plan(plan["id"])["stale"]),
                         ("apply_failed", True))

    def test_checklist_verification_rechecks_cooling_before_accepting_readback(self):
        tuner = self.thermal()
        self.optimizer.set_mode(True, "alice")
        self.optimizer.record("x9", {"network_stack": "disabled"}, "bob")
        plan = self.optimizer.propose("x9", "netboot", "bob")
        self.approve(plan)
        self.clock.now += 60
        self.optimizer.record("x9", {"network_stack": "enabled", "ipv4_pxe": "enabled", "pxe_oprom": "uefi",
                                     "console_redirection": "enabled"}, "bob")
        tuner.report.return_value["policy"]["profile"] = "quiet"
        with self.assertRaises(bios_optimize.BiosError) as verified:
            self.optimizer.verify(plan["id"], "bob")
        self.assertIn("verification is not accepted", str(verified.exception))
        self.assertIn("fan policy or its target changed", str(verified.exception))
        self.assertIsNone(self.plan(plan["id"])["verification"])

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
