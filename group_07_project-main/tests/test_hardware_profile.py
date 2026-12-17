"""Hardware profiles: sources and states, the questions an admin answers, the model's lookup (a fake
provider: rate limit, cache, never over a manual value), the /hub/api/hardware routes and roles,
the MCP tools, and the sign-in banner's /hub/api/ai-status.

No hardware, network or key: the BMC is a stub or the fake X9 ipmitool, the model a fake.
"""

import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/kvm-mcp"))
sys.path.insert(0, str(ROOT / "services/kvm-hub"))

import supermicro
import server as mcp
import psu
import agent as hosted  # noqa: E402
import hardware_profile as hw  # noqa: E402
import test_hub_gateway as gateway  # noqa: E402

FRU = {"Board Mfg": "Supermicro", "Board Product": "X9DRi-LN4+/X9DR3-LN4+",
       "Chassis Part Number": "CSE-826BE16-R920LPB"}
SECRET = "sk-test-0123456789abcdef"
ANSWER = json.dumps({"fields": {
    "psu_expected": {"value": 2, "confidence": 0.8, "reason": "CSE-826BE16-R920LPB: two redundant 920 W bays"},
    "dimm_slots": {"value": 16, "confidence": 0.9, "reason": "X9DRi-LN4+ manual"},
    "board_model": {"value": "SOMETHING-ELSE", "confidence": 0.9},
    "cpu_sockets": {"value": "two", "confidence": 0.9},
    "pcie_slots": {"value": None}},
    "sources": ["X9DRi-LN4+ user manual"]})


class FakeModel:
    def __init__(self, owner, values):
        self.owner = owner
        self.name = values["PROVIDER"]
        self.model = values["MODEL"] or "fake-model"

    def ask(self, system, prompt, max_tokens):
        self.owner.asked.append({"system": system, "prompt": prompt, "max_tokens": max_tokens})
        reply = self.owner.replies.pop(0) if self.owner.replies else ANSWER
        if isinstance(reply, Exception):
            raise reply
        return reply


class ProfileCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.now = 1_800_000_000.0
        self.asked, self.replies, self.audit = [], [], []
        self.config = hosted.AgentConfig(self.dir / "agent.conf", keys_path=self.dir / "keys.json")
        self.agents = types.SimpleNamespace(config=self.config, provider_factory=lambda values: FakeModel(self, values))
        self.fru = {"x9": dict(FRU), "twin": dict(FRU), "bare": {"Board Mfg": "Supermicro"}}
        self.hub = types.SimpleNamespace(targets={"x9": {}, "twin": {}, "bare": {}, "cap": {"capture": True}},
                                         detections={}, drivers={}, audit=self.audit.append, call=self.call)
        self.profiles = hw.HardwareProfiles(self.hub, self.agents, self.dir / "state", clock=lambda: self.now)

    def call(self, name, arguments, caller=None):
        server = arguments["server"]
        if name == "get_inventory":
            return {"server": server, "fru": self.fru.get(server, {})}, []
        if name == "lookup_hardware_profile":
            return {"server": server, **self.profiles.lookup(server)}, []
        raise KeyError(name)

    def ai_on(self, **extra):
        self.config.update({"PROVIDER": "anthropic", "API_KEY": SECRET, **extra})

    def version(self, server="x9"):
        return self.profiles.view(server)["version"]


def populated_xml():
    modules = "".join(f'<DIMM LOCATION="P{socket}-DIMM{letter}{n}" SIZE="{size} MB" SN="omit-me"/>'
                      for socket, letters, count, size in [(2, "EFGH", 2, 16384), (1, "ABCD", 1, 8192)]
                      for letter in letters for n in range(1, count + 1))
    return (f'<IPMI><SYSTEM PN="Super Server" SN="omit-me"/><BIOS VER="2.0"/>'
            f'<CPU SOCKET="CPU2" VER="Xeon"/><CPU SOCKET="CPU1" VER="Xeon"/>{modules}'
            '<PowerSupply LOCATION="PSU2" PRESENT="YES" UNPLUGGED="NO" STATUS="OK" '
            'PN="PWS-751P-1R" MAXPOWER="750 Watts" SN="omit-me"/>'
            '<PowerSupply LOCATION="PSU1" PRESENT="NO" UNPLUGGED="NO" STATUS="Unknown" '
            'PN="To Be Filled By O.E.M." MAXPOWER="32768 Watts"/></IPMI>').encode()


class InventoryTest(ProfileCase):
    def test_first_link_through_the_driver_and_fleet_hook(self):
        driver = supermicro.SupermicroDriver({"web": "auto", "host": "example.invalid", "user": "operator",
                                               "password": "test-only"}, ipmitool=Mock())
        driver.inventory = lambda: {"fru": {"Board Product": "X10DRU-XLL"}}
        self.hub.drivers["bare"] = driver
        self.hub.call = lambda name, args, **kw: (mcp.Hub.tool_get_inventory(None, driver, **args), [])
        self.now = 1
        with patch.object(supermicro.web, "Session") as factory:
            session = factory.return_value
            session.base_url = "https://example.invalid"
            session.request.side_effect = [(200, {}, b""), (200, {}, populated_xml()), (200, {}, b"")]
            self.profiles.after_check("bare", {"state": "ok"})
            self.profiles.after_check("bare", {"state": "ok"})
            self.assertEqual([c.args[0] for c in session.request.call_args_list],
                             ["/cgi/login.cgi", "/cgi/ipmi.cgi", "/cgi/logout.cgi"])
            self.assertTrue(session.request.call_args_list[1].args[1].startswith(b"SMBIOS_INFO.XML=(0%2C0)&"))
        view = self.profiles.view("bare")
        fields = view["fields"]
        info = view["smbios"]
        self.assertEqual(fields["system_model"]["value"], "Super Server")
        self.assertEqual(len(info["cpus"]), 2)
        self.assertEqual(len(info["dimms_mb"]), 12)
        self.assertEqual(sum(info["dimms_mb"].values()), 160 * 1024)
        self.assertEqual(fields["dimm_slots"]["value"], 16)
        self.assertEqual(fields["dimm_slots"]["source"], "spec")
        self.assertEqual(fields["max_memory_gb"]["value"], 2048)
        self.assertEqual(fields["psu_expected"]["value"], 2)
        self.assertEqual(info["supplies"][0], {"name": "PSU1", "present": False})
        self.assertEqual(info["supplies"][1]["capacity_w"], 750)
        self.assertNotIn("omit-me", self.profiles.path.read_text())
        self.assertNotIn("32768", self.profiles.path.read_text())
        self.assertNotIn("test-only", self.profiles.path.read_text())
        rows = psu.with_inventory([], *self.profiles.supply_inventory("bare"))
        self.assertEqual(psu.summarize(rows, expected=2)["detected"], 1)
        live = [{"name": "PS2 Status", "bits": [0, 1]}]
        merged = psu.with_inventory(live, *self.profiles.supply_inventory("bare"))
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["model"], "PWS-751P-1R")
        self.assertEqual(psu.summarize(merged, expected=2)["fault"], 1)
        hub = types.SimpleNamespace(hardware_profiles=self.profiles)
        with patch.object(psu, "read", side_effect=supermicro.IpmiError("unavailable", "unreachable")):
            summary = mcp.Hub.tool_power_supply_status(hub, driver, "bare", 0)
            self.assertEqual((summary["detected"], summary["expected"], summary["source"]), (1, 2, "smbios"))
        self.now += hw.OBSERVE_EVERY_S
        self.assertEqual(self.profiles.supply_inventory("bare"), ([], None))

    def test_population_never_sets_slot_limits_and_manual_edits_win(self):
        info = supermicro.parse_smbios(populated_xml())
        self.hub.call = lambda *a, **kw: ({"smbios": info}, [])
        self.profiles.observe("bare")
        for field in ("cpu_sockets", "dimm_slots", "max_memory_gb"):
            self.assertEqual(self.profiles.view("bare")["fields"][field]["state"], "unknown")
        self.profiles.edit("bare", {"psu_expected": 3, "board_model": "X10DRU-XLL",
                                    "dimm_slots": 24}, self.version("bare"), "admin")
        self.profiles.observe("bare")
        fields = self.profiles.view("bare")["fields"]
        self.assertEqual(fields["psu_expected"]["value"], 3)
        self.assertEqual(fields["dimm_slots"]["value"], 24)
        self.assertEqual(fields["cpu_sockets"]["value"], 2)
        self.profiles.edit("bare", {"board_model": "X10DRU"}, self.version("bare"), "admin")
        self.assertIsNone(self.profiles.view("bare")["fields"]["cpu_sockets"]["value"])

    def test_failed_web_inventory_retries_and_preserves_fru(self):
        self.hub.call = Mock(side_effect=[({"fru": {"Board Product": "X9SPU-F"}, "smbios_error": "failed"}, []),
                                          ({"smbios": supermicro.parse_smbios(populated_xml())}, [])])
        self.profiles.after_check("bare")
        self.assertEqual(self.profiles.view("bare")["fields"]["dimm_slots"]["value"], 4)
        self.assertTrue(self.profiles.view("bare")["scan_warning"])
        self.now += 301
        self.profiles.after_check("bare")
        self.assertIsNone(self.profiles.view("bare")["scan_warning"])
        self.assertEqual(self.profiles.expected_psus("bare")["value"], 2)

    def test_ambiguous_and_malformed_inventory(self):
        for body in (b"<html/>", b"<!DOCTYPE IPMI><IPMI/>", b"<IPMI>", b"<IPMI/>"):
            with self.assertRaises(ValueError):
                supermicro.parse_smbios(body)
        info = supermicro.parse_smbios(b'<IPMI><DIMM LOCATION="A" SIZE="8 GB"/><DIMM LOCATION="A" SIZE="8192 MB"/>'
                                      b'<PowerSupply LOCATION="PSU1" PRESENT="YES" UNPLUGGED="YES" '
                                      b'MAXPOWER="32768 Watts" PN="To Be Filled By O.E.M."/></IPMI>')
        self.assertNotIn("psu_expected", info)
        self.assertNotIn("capacity_w", info["supplies"][0])
        self.assertNotIn("model", info["supplies"][0])
        self.assertEqual(info["dimms_mb"], {"A": 8192})
        self.assertEqual(psu.with_inventory([], info["supplies"], "now")[0]["status"], "fault")


class QuestionTest(ProfileCase):
    def test_states_and_questions_before_anything_is_read(self):
        view = self.profiles.view("x9")
        self.assertEqual(view["fields"]["chassis_model"]["state"], "unknown")
        self.assertEqual((view["fields"]["fans"]["state"], view["fields"]["fans"]["source"]), ("guessed", "default"))
        self.assertEqual([q["id"] for q in view["questions"]],
                         ["chassis_model", "psu_expected", "board_model", "fans", "vga_capture"])
        fans = view["questions"][3]
        self.assertIn("stock (OEM) assumed", fans["prompt"])
        self.assertEqual((fans["guess"], fans["guess_source"], fans["state"]), ("stock", "default", "guessed"))
        # capture = 1 in bmc-targets.ini: known from the config, no question.
        cap = self.profiles.view("cap")
        self.assertEqual((cap["fields"]["vga_capture"]["value"], cap["fields"]["vga_capture"]["source"]),
                         ("yes", "config"))
        self.assertNotIn("vga_capture", [q["id"] for q in cap["questions"]])

    def test_facts_read_from_the_fru_close_their_questions(self):
        result = self.profiles.observe("x9")
        self.assertEqual(sorted(result["changed"]), ["board_model", "chassis_model"])
        view = self.profiles.view("x9")
        self.assertEqual((view["fields"]["board_model"]["source"], view["fields"]["board_model"]["state"]),
                         ("fru", "known"))
        ids = [q["id"] for q in view["questions"]]
        self.assertNotIn("board_model", ids)
        self.assertNotIn("chassis_model", ids)
        psu = view["questions"][0]
        self.assertEqual((psu["id"], psu["suggested"]), ("psu_expected", 2))
        self.assertIn("redundant", psu["hint"])
        # A placeholder FRU reads as nothing.
        self.profiles.observe("bare")
        self.assertEqual(self.profiles.view("bare")["fields"]["board_model"]["state"], "unknown")

    def test_set_confirm_skip_and_reopen(self):
        view, names = self.profiles.answer("x9", "psu_expected", "set", {"psu_expected": "2"}, 0, "alice")
        self.assertEqual(names, ["psu_expected"])
        self.assertEqual((view["fields"]["psu_expected"]["value"], view["fields"]["psu_expected"]["source"],
                          view["fields"]["psu_expected"]["state"], view["version"]), (2, "manual", "known", 1))
        view, _ = self.profiles.answer("x9", "fans", "confirm", None, 1, "alice")
        self.assertEqual((view["fields"]["fans"]["value"], view["fields"]["fans"]["state"]), ("stock", "known"))
        self.assertTrue(view["fields"]["fans"]["confirmed"])
        view, _ = self.profiles.answer("x9", "vga_capture", "skip", None, 2, "alice")
        self.assertNotIn("vga_capture", [q["id"] for q in view["questions"]])
        self.assertEqual([q["id"] for q in view["skipped"]], ["vga_capture"])
        view, _ = self.profiles.answer("x9", "vga_capture", "reopen", None, 3, "alice")
        self.assertIn("vga_capture", [q["id"] for q in view["questions"]])
        self.assertEqual(view["info_needed"], 3)
        self.assertEqual(self.profiles.info_needed("x9"), {"open": 3, "questions": ["chassis_model", "board_model",
                                                                                     "vga_capture"]})
        with self.assertRaises(hw.HardwareError) as caught:
            self.profiles.answer("x9", "chassis_model", "confirm", None, 4, "alice")
        self.assertEqual(caught.exception.status, 409)          # nothing guessed to confirm
        with self.assertRaises(hw.HardwareError):
            self.profiles.answer("x9", "psu_expected", "set", {"psu_expected": 0}, 4, "alice")
        with self.assertRaises(hw.HardwareError):
            self.profiles.answer("x9", "psu_expected", "set", {"board_model": "X"}, 4, "alice")

    def test_replaced_fans_need_their_range(self):
        with self.assertRaises(hw.HardwareError):
            self.profiles.answer("x9", "fans", "set", {"fans": "replaced"}, 0, "alice")
        with self.assertRaises(hw.HardwareError):
            self.profiles.answer("x9", "fans", "set", {"fan_rpm_min": 3000, "fan_rpm_max": 900}, 0, "alice")
        view, names = self.profiles.answer("x9", "fans", "set", {"fan_rpm_min": 600, "fan_rpm_max": 3000}, 0, "alice")
        self.assertEqual(sorted(names), ["fan_rpm_max", "fan_rpm_min", "fans"])
        self.assertEqual(view["fields"]["fans"]["value"], "replaced")
        self.assertTrue(any("600-3000 RPM" in note for note in view["notes"]))

    def test_version_check(self):
        with self.assertRaises(hw.HardwareError) as caught:
            self.profiles.edit("x9", {"chassis_model": "CSE-815TQ-R700"}, None, "alice")
        self.assertEqual(caught.exception.status, 428)
        self.profiles.edit("x9", {"chassis_model": "CSE-815TQ-R700"}, 0, "alice")
        with self.assertRaises(hw.Conflict):
            self.profiles.edit("x9", {"chassis_model": "CSE-815TQ-600B"}, 0, "bob")
        view, _ = self.profiles.edit("x9", {"chassis_model": None}, 1, "bob")
        self.assertEqual(view["fields"]["chassis_model"]["state"], "unknown")

    def test_a_manual_value_beats_one_read_from_the_bmc(self):
        self.profiles.observe("x9")
        view, _ = self.profiles.edit("x9", {"board_model": "X9DRi-F"}, self.version(), "alice")
        board = view["fields"]["board_model"]
        self.assertEqual((board["value"], board["source"]), ("X9DRi-F", "manual"))
        self.assertEqual(board["read_value"], {"value": "X9DRi-LN4+/X9DR3-LN4+", "source": "fru"})

    def test_chassis_hints(self):
        self.assertTrue(hw.chassis_hint("CSE-815TQ-R700")["redundant"])
        self.assertTrue(hw.chassis_hint("CSE-826BE16-R920LPB")["redundant"])
        self.assertFalse(hw.chassis_hint("CSE-815TQ-600B")["redundant"])
        self.assertIsNone(hw.chassis_hint("Custom box"))


class LookupTest(ProfileCase):
    def test_off_and_unidentified(self):
        self.assertEqual(self.profiles.lookup("x9")["status"], "unavailable")
        self.ai_on()
        self.assertEqual(self.profiles.lookup("bare")["status"], "no_identification")
        self.assertEqual(self.asked, [])

    def test_fills_guesses_but_never_over_a_manual_or_read_value(self):
        self.ai_on()
        self.profiles.observe("x9")
        self.profiles.edit("x9", {"dimm_slots": 24}, self.version(), "alice")
        result = self.profiles.lookup("x9")
        self.assertEqual(result["status"], "filled")
        self.assertEqual(result["filled"], ["psu_expected"])          # dimm_slots manual, board_model read
        self.assertEqual(len(self.asked), 1)
        self.assertIn("X9DRi-LN4+", self.asked[0]["prompt"])
        self.assertIn("never on the board alone", self.asked[0]["system"])
        view = self.profiles.view("x9")
        psu = view["fields"]["psu_expected"]
        self.assertEqual((psu["value"], psu["source"], psu["state"], psu["confirmed"], psu["confidence"]),
                         (2, "ai", "guessed", False, 0.8))
        self.assertEqual(psu["model"], "fake-model")
        self.assertEqual(view["fields"]["dimm_slots"]["value"], 24)
        self.assertEqual(view["fields"]["board_model"]["source"], "fru")
        self.assertEqual(view["fields"]["cpu_sockets"]["state"], "unknown")   # "two" is not a number
        question = next(q for q in view["questions"] if q["id"] == "psu_expected")
        self.assertEqual((question["guess"], question["guess_source"]), (2, "ai"))
        self.assertEqual(self.profiles.expected_psus("x9"), {"value": 2, "source": "ai", "confirmed": False})
        # Confirming the guess makes it known, and a later lookup leaves it alone.
        self.profiles.answer("x9", "psu_expected", "confirm", None, self.version(), "alice")
        self.assertEqual(self.profiles.expected_psus("x9"), {"value": 2, "source": "ai", "confirmed": True})
        self.replies.append(ANSWER.replace('"value": 2', '"value": 4'))
        self.now += 120
        self.profiles.lookup("x9")
        self.assertEqual(self.profiles.view("x9")["fields"]["psu_expected"]["value"], 2)
        self.assertNotIn(SECRET, (self.dir / "state" / hw.FILE_NAME).read_text())

    def test_cache_per_model_string_and_rate_limits(self):
        self.ai_on(HW_MAX_PER_HOUR="1")
        self.profiles.observe("x9")
        self.profiles.observe("twin")
        self.assertEqual(self.profiles.lookup("x9")["status"], "filled")
        result = self.profiles.lookup("twin")                         # the same board and chassis strings
        self.assertEqual((result["status"], result["cached"], len(self.asked)), ("cached", True, 1))
        self.assertEqual(self.profiles.view("twin")["fields"]["psu_expected"]["value"], 2)
        self.profiles.edit("x9", {"chassis_model": "CSE-815TQ-R700"}, self.version(), "alice")
        self.assertEqual(self.profiles.lookup("x9")["status"], "rate_limited")       # within 60 s
        self.now += 120
        self.assertEqual(self.profiles.lookup("x9")["status"], "rate_limited")       # HW_MAX_PER_HOUR=1
        self.now += 3600
        self.assertEqual(self.profiles.lookup("x9")["status"], "filled")
        self.assertEqual(len(self.asked), 2)

    def test_a_bad_reply_fills_nothing(self):
        self.ai_on()
        self.profiles.observe("x9")
        self.replies.append("I think it has two supplies.")
        result = self.profiles.lookup("x9")
        self.assertEqual(result["status"], "error")
        self.assertIn("no JSON object", result["error"])
        self.assertEqual(self.profiles.view("x9")["fields"]["psu_expected"]["state"], "unknown")
        self.assertEqual(self.profiles.view("x9")["lookup"]["status"], "error")

    def test_automatic_lookup_once_per_identification(self):
        self.ai_on()
        self.hub.call("get_inventory", {"server": "x9"})
        self.profiles.after_check("x9", {})
        self.profiles.after_check("x9", {})
        self.assertEqual(len(self.asked), 1)
        self.config.update({"HW_LOOKUP_AUTO": "0"})
        self.profiles.edit("x9", {"chassis_model": "CSE-815TQ-R700"}, self.version(), "alice")
        self.now += 3600
        self.assertIsNone(self.profiles.maybe_auto_lookup("x9"))
        self.assertEqual(len(self.asked), 1)

    def test_redfish_bay_count_is_recorded(self):
        self.profiles.after_check("x9", {"power_supplies": {"expected": 2, "expected_source": "redfish"}})
        field = self.profiles.view("x9")["fields"]["psu_expected"]
        self.assertEqual((field["value"], field["source"], field["state"]), (2, "redfish", "known"))

    def test_ai_status(self):
        self.assertEqual(hw.ai_status(self.agents)["usable"], False)
        self.config.update({"PROVIDER": "local", "BASE_URL": "192.168.1.50:11434"})
        self.assertTrue(hw.ai_status(self.agents)["features"]["hardware_lookup"])
        self.config.update({"PROVIDER": "anthropic", "BASE_URL": ""})
        self.assertFalse(hw.ai_status(self.agents)["usable"])            # no key saved
        self.ai_on()
        status = hw.ai_status(self.agents)
        self.assertTrue(status["usable"])
        self.assertNotIn(SECRET[-4:], json.dumps(status))


class HubRouteTest(gateway.GatewayCase):
    ADMIN = {"Cookie": "session=admin"}
    OPERATOR = {"Cookie": "session=op"}
    VIEWER = {"Cookie": "session=view"}

    def setUp(self):
        super().setUp()
        self.service.hub.console_audit = None
        self.sent = []
        self.anthropic.messages = types.SimpleNamespace(create=self.create)

    def create(self, **params):
        self.sent.append(params)
        return types.SimpleNamespace(stop_reason="end_turn", content=[gateway.block("text", text=ANSWER)])

    def test_roles_versions_and_audit(self):
        status, headers, raw = self.request("GET", "/hub/api/hardware/x9-lab", headers=self.VIEWER)
        view = json.loads(raw)
        self.assertEqual((status, view["can_edit"], headers["ETag"]), (200, False, '"hardware-0"'))
        self.assertEqual(self.json_request("GET", "/hub/api/hardware/x9-lab")[0], 401)
        self.assertEqual(self.json_request("GET", "/hub/api/hardware/nope", headers=self.VIEWER)[0], 404)
        body = {"fields": {"psu_expected": 2}}
        self.assertEqual(self.json_request("PUT", "/hub/api/hardware/x9-lab", body, self.OPERATOR)[0], 403)
        self.assertEqual(self.json_request("PUT", "/hub/api/hardware/x9-lab", body, self.ADMIN)[0], 428)
        status, view = self.json_request("PUT", "/hub/api/hardware/x9-lab", body,
                                         {**self.ADMIN, "If-Match": '"hardware-0"'})
        self.assertEqual((status, view["fields"]["psu_expected"]["source"], view["version"]), (200, "manual", 1))
        status, stale = self.json_request("PUT", "/hub/api/hardware/x9-lab", dict(body, version=0), self.ADMIN)
        self.assertEqual((status, stale["current"]["version"]), (409, 1))
        status, view = self.json_request("POST", "/hub/api/hardware/x9-lab/answer",
                                         {"question": "fans", "action": "skip", "version": 1}, self.ADMIN)
        self.assertEqual((status, [q["id"] for q in view["skipped"]]), (200, ["fans"]))
        self.assertEqual(self.json_request("POST", "/hub/api/hardware/x9-lab/answer",
                                           {"question": "fans", "action": "reopen", "version": 2}, self.VIEWER)[0], 403)
        audit = [json.loads(line) for line in self.work.audit.read_text().splitlines()]
        self.assertEqual([(entry["tool"], entry["actor"]) for entry in audit[-2:]],
                         [("hardware_profile_edit", "alice"), ("hardware_profile_answer", "alice")])
        status, listing = self.json_request("GET", "/hub/api/hardware", headers=self.VIEWER)
        self.assertEqual((status, listing["servers"][0]["server"]), (200, "x9-lab"))
        self.assertEqual(listing["ai"]["usable"], False)
        # Any role may re-read the FRU (the fake X9's names board and chassis).
        status, view = self.json_request("POST", "/hub/api/hardware/x9-lab/observe", {}, self.VIEWER)
        self.assertEqual((status, view["fields"]["chassis_model"]["value"]), (200, "CSE-826BE16-R920LPB"))
        self.assertEqual(view["fields"]["chassis_model"]["source"], "fru")

    def test_lookup_button_and_tools(self):
        hub = self.service.hub
        self.assertEqual(self.json_request("POST", "/hub/api/hardware/x9-lab/lookup", {}, self.OPERATOR)[0], 403)
        status, body = self.json_request("POST", "/hub/api/hardware/x9-lab/lookup", {}, self.ADMIN)
        self.assertEqual((status, body["result"]["status"]), (409, "unavailable"))
        self.service.agents.config.update({"PROVIDER": "anthropic", "API_KEY": SECRET, "HW_LOOKUP_AUTO": "0"})
        self.json_request("POST", "/hub/api/hardware/x9-lab/observe", {}, self.VIEWER)
        status, body = self.json_request("POST", "/hub/api/hardware/x9-lab/lookup", {}, self.ADMIN)
        self.assertEqual((status, body["result"]["status"], body["fields"]["psu_expected"]["source"]),
                         (200, "filled", "ai"))
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn("tools", self.sent[0])
        audit = self.work.audit.read_text()
        entry = [json.loads(line) for line in audit.splitlines()][-1]
        self.assertEqual((entry["tool"], entry["actor"], entry["result"]["status"]),
                         ("lookup_hardware_profile", "console:alice", "filled"))
        self.assertNotIn(SECRET, audit)
        result, _ = hub.call("hardware_questions", {}, caller={"name": "token:t", "access": "read"})
        questions = result["servers"][0]["questions"]
        self.assertEqual(questions[0]["id"], "psu_expected")
        self.assertEqual((questions[0]["guess"], questions[0]["guess_source"]), (2, "ai"))
        profile, _ = hub.call("hardware_profile", {"server": "x9-lab"}, caller={"name": "token:t", "access": "read"})
        self.assertEqual(profile["fields"]["board_model"]["source"], "fru")
        status, result = self.json_request("POST", "/hub/api/fleet/refresh", {"server": "x9-lab"}, self.VIEWER)
        self.assertEqual(status, 202)

    def test_ai_status_banner(self):
        status, body = self.json_request("GET", "/hub/api/ai-status", headers=self.VIEWER)
        self.assertEqual((status, body["usable"], body["can_configure"]), (200, False, False))
        self.assertEqual(self.json_request("GET", "/hub/api/ai-status", headers=self.ADMIN)[1]["can_configure"], True)
        self.assertEqual(self.json_request("GET", "/hub/api/ai-status")[0], 401)
        self.service.agents.config.update({"PROVIDER": "anthropic", "API_KEY": SECRET})
        status, headers, raw = self.request("GET", "/hub/api/ai-status", headers=self.VIEWER)
        self.assertTrue(json.loads(raw)["usable"])
        self.assertNotIn(SECRET[-4:].encode(), raw)
        self.assertNotIn(b"key", raw.lower().replace(b"hub_agent", b""))


if __name__ == "__main__":
    unittest.main()
