"""Hardware profiles: sources and states, the questions an admin answers, the model's lookup (a fake
provider: rate limit, cache, never over a manual value), the /hub/api/hardware routes and roles,
the MCP tools, and the sign-in banner's /hub/api/ai-status.

No hardware, network or key: the BMC is a stub or the fake X9 ipmitool, the model a fake.
"""

import errno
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
import inventory_merge  # noqa: E402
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


def dmi_record(machine_id, serial, observed_at, product="Shared System", board="Shared Board",
               recorded_at=None):
    return {"machine_id": machine_id, "source": "linux_dmi", "observed_at": observed_at,
            "recorded_at": recorded_at or observed_at, "status": "observed",
            "system": {"vendor": "Example", "product": product, "serial": serial,
                       "uuid": "uuid-" + serial.lower()},
            "board": {"vendor": "Example", "name": board, "serial": "board-" + serial.lower()},
            "bios": {"version": "1.0"}}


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
        self.assertEqual(psu.summarize(rows, expected=2, bay_count=2)["detected"], 1)
        live = [{"name": "PS2 Status", "bits": [0, 1]}]
        merged = psu.with_inventory(live, *self.profiles.supply_inventory("bare"))
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["model"], "PWS-751P-1R")
        self.assertEqual(psu.summarize(merged, expected=2, bay_count=2)["fault"], 1)
        hub = types.SimpleNamespace(hardware_profiles=self.profiles)
        with patch.object(psu, "read", side_effect=supermicro.IpmiError("unavailable", "unreachable")):
            summary = mcp.Hub.tool_power_supply_status(hub, driver, "bare", 0)
            self.assertEqual((summary["detected"], summary["expected"], summary["bay_count"],
                              summary["assessment"], summary["source"]),
                             (1, None, 2, "unknown_intent", "smbios"))
        self.now += hw.OBSERVE_EVERY_S
        self.assertEqual(self.profiles.supply_inventory("bare"), ([], None))

    def test_redfish_fallback_inventory_keeps_its_source(self):
        def call(name, arguments, caller=None):
            self.assertEqual(name, "get_inventory")
            return {"server": "x9", "source": "redfish",
                    "fru": {"Product Manufacturer": "Dell Inc.", "Product Name": "PowerEdge R730xd",
                            "Product Part Number": "0TEST"}}, []

        self.hub.call = call
        self.hub.drivers["x9"] = types.SimpleNamespace(family="dell")
        self.profiles.after_check("x9", {"state": "ok"})
        field = self.profiles.view("x9")["fields"]["system_model"]
        self.assertEqual((field["value"], field["source"], field["state"]),
                         ("PowerEdge R730xd", "redfish", "known"))

    def test_blank_product_name_falls_back_to_the_part_number(self):
        def call(name, arguments, caller=None):
            self.assertEqual(name, "get_inventory")
            return {"server": "x9", "source": "redfish",
                    "fru": {"Product Name": "  ", "Product Part Number": "0TEST"}}, []

        self.hub.call = call
        self.profiles.after_check("x9", {"state": "ok"})
        field = self.profiles.view("x9")["fields"]["system_model"]
        self.assertEqual((field["value"], field["source"], field["state"]),
                         ("0TEST", "redfish", "known"))

    def test_redfish_fallback_does_not_relabel_cached_fru_evidence(self):
        def call(name, arguments, caller=None):
            self.assertEqual(name, "get_inventory")
            return {"server": "x9", "source": "redfish",
                    "fru": {"Product Name": "PowerEdge R730xd", "Product Part Number": "0TEST"}}, []

        self.hub.call = call
        self.hub.detections["x9"] = {"identity": {
            "inventory_source": "fru",
            "fru": {"Board Product": "Cached Board", "Chassis Part Number": "Cached Chassis"}}}
        self.profiles.after_check("x9", {"state": "ok"})
        fields = self.profiles.view("x9")["fields"]
        self.assertEqual((fields["system_model"]["value"], fields["system_model"]["source"]),
                         ("PowerEdge R730xd", "redfish"))
        self.assertEqual((fields["board_model"]["value"], fields["board_model"]["source"]),
                         ("Cached Board", "fru"))
        self.assertEqual((fields["chassis_model"]["value"], fields["chassis_model"]["source"]),
                         ("Cached Chassis", "fru"))

    def test_redfish_detection_identity_is_not_a_second_independent_source(self):
        def call(name, arguments, caller=None):
            self.assertEqual(name, "get_inventory")
            return {"server": "x9", "source": "redfish",
                    "fru": {"Product Name": "PowerEdge R730xd"}}, []

        self.hub.call = call
        self.hub.detections["x9"] = {"identity": {
            "inventory_source": "redfish", "fru": {"Product Name": "PowerEdge R730xd"}}}
        self.profiles.after_check("x9", {"state": "ok"})
        field = self.profiles.view("x9")["fields"]["system_model"]
        self.assertEqual((field["value"], field["source"], field["state"]),
                         ("PowerEdge R730xd", "redfish", "known"))
        self.assertNotIn("evidence", field)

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

    def test_candidate_order_duplicate_ids_and_duplicate_identity_are_explicit(self):
        first = dmi_record("target-a", "SN-A", "2026-12-01T10:00:00Z")
        second = dmi_record("target-b", "SN-B", "2026-12-01T10:05:00Z")
        missing_id = dict(first)
        missing_id.pop("machine_id")
        bmc = {"fru": {"Product Manufacturer": "Example", "Product Name": "Shared System",
                       "Product Serial": "SN-A"}}
        machines = [missing_id, second, first]
        forward = inventory_merge.candidates("x9", machines, bmc)
        reverse = inventory_merge.candidates("x9", list(reversed(machines)), bmc)
        self.assertEqual(forward, reverse)
        self.assertEqual([item["machine_id"] for item in forward], ["target-a", "target-b"])
        self.assertEqual(forward[0]["status"], "strong")
        self.assertEqual(forward[0]["observed_at"], "2026-12-01T10:00:00Z")
        self.assertFalse(forward[0]["automatic_link"])
        self.assertTrue(forward[0]["review_required"])
        self.assertEqual(forward[1]["status"], "conflict")

        older = dmi_record("target-a", "SN-A", "2026-12-01T09:00:00Z")
        newer = dmi_record("target-a", "SN-OTHER", "2026-12-01T11:00:00Z")
        duplicated = inventory_merge.candidates("x9", [older, newer], bmc)
        self.assertEqual(len(duplicated), 1)
        self.assertEqual(duplicated[0]["status"], "unresolved")
        self.assertTrue(duplicated[0]["duplicate_id"])
        self.assertIn("serial", duplicated[0]["duplicate_id_conflicts"])
        self.assertEqual(duplicated, inventory_merge.candidates("x9", [newer, older], bmc))

        twin_one = dmi_record("target-c", "SN-SHARED", "2026-12-01T10:00:00Z")
        twin_two = dmi_record("target-d", "SN-SHARED", "2026-12-01T10:01:00Z")
        ambiguous = inventory_merge.candidates(
            "x9", [twin_one, twin_two],
            {"fru": {"Product Name": "Shared System", "Product Serial": "SN-SHARED"}})
        self.assertEqual([item["status"] for item in ambiguous], ["ambiguous", "ambiguous"])
        self.assertEqual([item["machine_id"] for item in ambiguous], ["target-c", "target-d"])
        self.assertTrue(all("serial" in item["duplicate_identity"] for item in ambiguous))

        # A duplicated unique identity stays the headline even when a weaker field also disagrees:
        # the serial match must never be treated as one verified machine by input order or silence.
        conflicting = inventory_merge.candidates(
            "x9", [twin_one, twin_two],
            {"fru": {"Product Name": "Different System", "Product Serial": "SN-SHARED"}})
        self.assertEqual([item["status"] for item in conflicting], ["ambiguous", "ambiguous"])
        self.assertTrue(all("model" in item["conflicts"] for item in conflicting))

    def test_merge_preserves_source_identity_and_time_for_each_value(self):
        dmi = dmi_record("target-a", "DMI-1", "2026-12-01T10:00:00Z",
                         recorded_at="2026-12-01T10:02:00Z")
        merged = inventory_merge.merge("x9", "target-a", dmi,
                                       {"fru": {"Product Serial": "FRU-2"},
                                        "observed_at": "2026-12-01T10:03:00Z"})
        self.assertEqual(merged["fields"]["serial"]["value"], "DMI-1")
        self.assertEqual(merged["fields"]["serial"]["bmc"], "FRU-2")
        provenance = merged["field_provenance"]["serial"]
        self.assertEqual(provenance["resolution"], "conflict_linux_dmi_preferred")
        self.assertEqual(provenance["dmi"]["machine_id"], "target-a")
        self.assertEqual(provenance["dmi"]["source"], "linux_dmi")
        self.assertEqual(provenance["dmi"]["observed_at"], "2026-12-01T10:00:00Z")
        self.assertEqual(provenance["dmi"]["recorded_at"], "2026-12-01T10:02:00Z")
        self.assertEqual(provenance["bmc"]["source"], "bmc_fru")
        self.assertEqual(provenance["bmc"]["observed_at"], "2026-12-01T10:03:00Z")

    def test_merge_counts_a_vendor_placeholder_as_missing(self):
        placeholder = "To be filled by O.E.M."
        for host, board, value, source, resolution in (
                (placeholder, "FRU-2", "FRU-2", "bmc_fru", "bmc_fru_only"),
                ("DMI-1", "Not Specified", "DMI-1", "linux_dmi", "linux_dmi_only"),
                (placeholder, "Unknown", None, None, "missing")):
            merged = inventory_merge.merge("x9", "target-a", {"system": {"serial": host}},
                                           {"fru": {"Product Serial": board}})
            self.assertEqual(merged["fields"]["serial"],
                             {"value": value, "source": source, "dmi": host, "bmc": board, "conflict": False})
            provenance = merged["field_provenance"]["serial"]
            self.assertEqual((provenance["resolution"], provenance["dmi"]["value"], provenance["bmc"]["value"]),
                             (resolution, host, board))

    def test_two_linked_timestamped_inventories_keep_their_own_identity_and_age(self):
        self.hub.targets["x9"]["inventory_id"] = "target-a"
        self.hub.targets["twin"]["inventory_id"] = "target-b"
        self.hub.call = lambda name, args, **kw: ({"fru": {"Product Name": "Shared System",
                                                          "Board Product": "Shared Board"}}, [])
        first = dmi_record("target-a", "SN-A", "2026-11-01T10:00:00Z",
                           recorded_at="2026-11-01T10:02:00Z")
        second = dmi_record("target-b", "SN-B", "2026-12-01T10:00:00Z",
                            recorded_at="2026-12-01T10:02:00Z")
        self.profiles.observe("x9", inventory=first)
        self.profiles.observe("twin", inventory=second)
        for server, machine_id, observed in (("x9", "target-a", "2026-11-01T10:00:00Z"),
                                             ("twin", "target-b", "2026-12-01T10:00:00Z")):
            view = self.profiles.view(server)
            system = view["fields"]["system_model"]
            self.assertEqual((system["value"], system["source"], system["state"]),
                             ("Shared System", "inventory", "known"))
            self.assertEqual(system["machine_id"], machine_id)
            self.assertEqual(system["observed_at"], observed)
            self.assertIsInstance(system["age_s"], int)
            evidence = {entry["source"]: entry for entry in system["evidence"]}
            self.assertEqual(evidence["inventory"]["machine_id"], machine_id)
            self.assertEqual(evidence["inventory"]["observed_at"], observed)
            self.assertEqual(evidence["fru"]["value"], "Shared System")
            self.assertIsInstance(evidence["fru"]["age_s"], int)
            self.assertEqual(view["inventory"]["machine_id"], machine_id)
            self.assertEqual(view["inventory"]["link"], "explicit")
            self.assertEqual(view["inventory"]["read"], "observed")
            self.assertEqual(view["inventory"]["observed_at"], observed)

    def test_missing_or_duplicated_inventory_id_never_uses_unverified_inventory(self):
        data, meta = self.profiles.read_inventory_detailed("bare", "", "http://console.invalid")
        self.assertIsNone(data)
        self.assertEqual(meta["read"], "missing")
        self.hub.targets["bare"]["inventory_id"] = 42
        data, meta = self.profiles.read_inventory_detailed("bare", "", "http://console.invalid")
        self.assertIsNone(data)
        self.assertEqual(meta["read"], "missing")
        self.hub.targets["bare"].pop("inventory_id")

        inventory = dmi_record("target-a", "SN-A", "2026-12-01T10:00:00Z")
        self.hub.targets["x9"]["inventory_id"] = "target-a"
        self.hub.targets["twin"]["inventory_id"] = "target-a"
        self.hub.call = lambda name, args, **kw: ({"fru": {}}, [])
        self.profiles.observe("x9", inventory=inventory)
        view = self.profiles.view("x9")
        self.assertEqual(view["inventory"]["link"], "ambiguous")
        self.assertFalse(view["inventory"]["evidence_active"])
        self.assertIn("multiple servers", view["inventory_warning"])
        self.assertEqual(view["fields"]["system_model"]["state"], "unknown")
        data, meta = self.profiles.read_inventory_detailed("x9", "", "http://console.invalid")
        self.assertIsNone(data)
        self.assertEqual(meta["read"], "ambiguous")

    def test_duplicate_binding_suspends_but_does_not_erase_verified_inventory(self):
        self.hub.targets["x9"]["inventory_id"] = "target-a"
        self.hub.call = lambda name, args, **kw: ({"fru": {}}, [])
        inventory = dmi_record("target-a", "SN-A", "2026-12-01T10:00:00Z",
                               recorded_at="2026-12-01T10:02:00Z")
        self.profiles.observe("x9", inventory=inventory)
        self.assertEqual(self.profiles.view("x9")["fields"]["system_model"]["source"], "inventory")

        self.hub.targets["twin"]["inventory_id"] = "target-a"
        view = self.profiles.view("x9")
        self.assertEqual(view["inventory"]["link"], "ambiguous")
        self.assertFalse(view["inventory"]["evidence_active"])
        self.assertEqual(view["fields"]["system_model"]["state"], "unknown")

        self.hub.targets["twin"].pop("inventory_id")
        view = self.profiles.view("x9")
        system = view["fields"]["system_model"]
        self.assertEqual((system["value"], system["source"], system["machine_id"]),
                         ("Shared System", "inventory", "target-a"))
        self.assertEqual(system["observed_at"], "2026-12-01T10:00:00Z")
        self.assertEqual(system["recorded_at"], "2026-12-01T10:02:00Z")

    def test_legacy_unidentified_inventory_observation_never_becomes_verified(self):
        self.profiles.path.parent.mkdir(parents=True, exist_ok=True)
        self.profiles.path.write_text(json.dumps({"servers": {"x9": {
            "version": 1,
            "observed": {"system_model": {"value": "Legacy Inventory System", "source": "inventory",
                                          "at": "2026-12-01T10:00:00Z"}}}}}))
        self.assertEqual(self.profiles.view("x9")["fields"]["system_model"]["state"], "unknown")
        self.hub.targets["x9"]["inventory_id"] = "target-a"
        self.assertEqual(self.profiles.view("x9")["fields"]["system_model"]["state"], "unknown")

    def test_fru_and_smbios_disagreement_is_unresolved_with_both_sources(self):
        self.hub.call = lambda name, args, **kw: ({"fru": {"Product Name": "FRU System"},
                                                  "smbios": {"system_model": "SMBIOS System"}}, [])
        result = self.profiles.observe("bare")
        self.assertIn("system_model", result["conflicts"])
        field = self.profiles.view("bare")["fields"]["system_model"]
        self.assertEqual((field["value"], field["source"], field["state"]), (None, None, "unknown"))
        self.assertTrue(field["conflict"])
        self.assertEqual(field["resolution"], "unresolved_hardware_conflict")
        evidence = {entry["source"]: entry for entry in field["evidence"]}
        self.assertEqual(evidence["fru"]["value"], "FRU System")
        self.assertEqual(evidence["smbios"]["value"], "SMBIOS System")
        self.assertIsInstance(evidence["fru"]["age_s"], int)
        self.assertIsInstance(evidence["smbios"]["age_s"], int)

    def test_repeated_identical_scan_refreshes_last_seen_without_a_new_value_revision(self):
        self.hub.call = lambda name, args, **kw: ({"fru": {"Product Name": "Stable System"}}, [])
        self.profiles.observe("bare")
        version = self.version("bare")
        first = self.profiles.view("bare")["fields"]["system_model"]
        self.assertEqual(first["observed_at"], hw.now_iso(1_800_000_000.0))

        self.now += 60
        self.profiles.observe("bare")
        second = self.profiles.view("bare")["fields"]["system_model"]
        self.assertEqual(self.version("bare"), version)
        self.assertEqual(second["observed_at"], first["observed_at"])
        self.assertEqual(second["last_seen_at"], hw.now_iso(1_800_000_060.0))

    def test_failed_scan_and_stale_fru_do_not_replace_manual_values(self):
        self.hub.call = lambda name, args, **kw: ({"fru": {"Product Name": "Stale FRU System"},
                                                  "smbios": {"system_model": "SMBIOS System"}}, [])
        self.profiles.observe("bare")
        view, _ = self.profiles.edit("bare", {"system_model": "Reviewed System"}, self.version("bare"), "alice")
        self.assertEqual(view["fields"]["system_model"]["source"], "manual")
        self.hub.call = Mock(side_effect=TimeoutError("timed out"))
        self.profiles.observe("bare")
        field = self.profiles.view("bare")["fields"]["system_model"]
        self.assertEqual((field["value"], field["source"], field["by"]), ("Reviewed System", "manual", "alice"))
        self.assertTrue(self.profiles.view("bare")["scan_warning"])

        self.hub.call = lambda name, args, **kw: ({"fru": {"Product Name": "Even Older FRU System"}}, [])
        self.profiles.observe("bare")
        field = self.profiles.view("bare")["fields"]["system_model"]
        self.assertEqual((field["value"], field["source"]), ("Reviewed System", "manual"))
        self.assertTrue(field["read_conflict"])
        self.assertIn({"value": "Even Older FRU System", "source": "fru"},
                      [{"value": entry["value"], "source": entry["source"]} for entry in field["read_values"]])

    def test_inventory_timeout_is_reported_and_preserves_manual_values(self):
        self.hub.targets["x9"]["inventory_id"] = "target-a"
        self.profiles.edit("x9", {"system_model": "Reviewed System"}, self.version("x9"), "alice")
        with patch.object(hw.urllib.request, "urlopen", side_effect=TimeoutError("timed out")):
            data, meta = self.profiles.read_inventory_detailed("x9", "", "http://console.invalid")
        self.assertIsNone(data)
        self.assertEqual(meta["read"], "timeout")
        self.hub.call = lambda name, args, **kw: ({"fru": {}}, [])
        self.profiles.observe("x9", inventory=data, inventory_meta=meta)
        view = self.profiles.view("x9")
        self.assertEqual(view["inventory"]["read"], "timeout")
        self.assertIn("timed out", view["inventory_warning"])
        self.assertEqual((view["fields"]["system_model"]["value"], view["fields"]["system_model"]["source"]),
                         ("Reviewed System", "manual"))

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
        view, names = self.profiles.answer("x9", "psu_expected", "set", {"psu_expected": "2", "psu_desired": 2}, 0, "alice")
        self.assertEqual(sorted(names), ["psu_desired", "psu_expected"])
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

    def test_intended_supplies_are_checked_against_known_bays_atomically(self):
        before = self.version()
        with self.assertRaises(hw.HardwareError) as caught:
            self.profiles.edit("x9", {"psu_expected": 1, "psu_desired": 2}, before, "alice")
        self.assertIn("cannot exceed", str(caught.exception))
        self.assertEqual(self.version(), before)
        self.assertIsNone(self.profiles.view("x9")["fields"]["psu_expected"]["value"])
        self.assertIsNone(self.profiles.desired_psus("x9"))

        view, names = self.profiles.edit("x9", {"psu_expected": 2, "psu_desired": 2}, before, "alice")
        self.assertEqual(sorted(names), ["psu_desired", "psu_expected"])
        self.assertEqual(self.profiles.desired_psus("x9"), {"value": 2, "source": "manual", "confirmed": True})
        with self.assertRaises(hw.HardwareError):
            self.profiles.edit("x9", {"psu_expected": 1}, view["version"], "bob")
        self.assertEqual(self.profiles.view("x9")["fields"]["psu_expected"]["value"], 2)

        view, _ = self.profiles.edit("x9", {"psu_expected": 1, "psu_desired": 1}, view["version"], "bob")
        self.assertEqual((view["fields"]["psu_expected"]["value"], view["fields"]["psu_desired"]["value"]), (1, 1))
        view, _ = self.profiles.edit("x9", {"psu_expected": 2}, view["version"], "bob")
        self.assertEqual((view["fields"]["psu_expected"]["value"], view["fields"]["psu_desired"]["value"]), (2, 1))

    def test_known_bays_leave_the_intent_question_open_until_answered_or_skipped(self):
        view, _ = self.profiles.answer("x9", "psu_expected", "set", {"psu_expected": 2}, 0, "alice")
        question = next(question for question in view["questions"] if question["id"] == "psu_expected")
        self.assertEqual((question["state"], question["guess"]), ("unknown", None))
        self.assertEqual(question["fields"][1]["field"], "psu_desired")
        view, _ = self.profiles.answer("x9", "psu_expected", "set", {"psu_desired": 1}, view["version"], "alice")
        self.assertNotIn("psu_expected", [question["id"] for question in view["questions"]])

        view, _ = self.profiles.answer("twin", "psu_expected", "set", {"psu_expected": 2}, 0, "alice")
        view, _ = self.profiles.answer("twin", "psu_expected", "skip", None, view["version"], "alice")
        self.assertNotIn("psu_expected", [question["id"] for question in view["questions"]])

    def test_a_legacy_bay_count_skip_does_not_skip_the_new_intent_question(self):
        view, _ = self.profiles.answer("x9", "psu_expected", "set", {"psu_expected": 2}, 0, "alice")
        data = json.loads(self.profiles.path.read_text())
        data["servers"]["x9"]["skipped"] = ["psu_expected"]
        self.profiles.path.write_text(json.dumps(data))
        view = self.profiles.view("x9")
        self.assertIn("psu_expected", [question["id"] for question in view["questions"]])
        self.assertNotIn("psu_expected", [question["id"] for question in view["skipped"]])

        view, _ = self.profiles.answer("x9", "psu_expected", "skip", None, view["version"], "alice")
        self.assertNotIn("psu_expected", [question["id"] for question in view["questions"]])
        self.assertIn("psu_expected", [question["id"] for question in view["skipped"]])

    def test_version_check(self):
        with self.assertRaises(hw.HardwareError) as caught:
            self.profiles.edit("x9", {"chassis_model": "CSE-815TQ-R700"}, None, "alice")
        self.assertEqual(caught.exception.status, 428)
        self.profiles.edit("x9", {"chassis_model": "CSE-815TQ-R700"}, 0, "alice")
        with self.assertRaises(hw.Conflict):
            self.profiles.edit("x9", {"chassis_model": "CSE-815TQ-600B"}, 0, "bob")
        view, _ = self.profiles.edit("x9", {"chassis_model": None}, 1, "bob")
        self.assertEqual(view["fields"]["chassis_model"]["state"], "unknown")

    def test_a_scan_created_psu_conflict_does_not_block_unrelated_profile_edits(self):
        view, _ = self.profiles.edit("x9", {"psu_desired": 2}, 0, "alice")
        self.assertTrue(self.profiles.observe_value("x9", "psu_expected", 1, "redfish"))
        view, _ = self.profiles.edit("x9", {"chassis_model": "CSE-815TQ-R700"}, self.version(), "bob")
        self.assertEqual(view["fields"]["chassis_model"]["value"], "CSE-815TQ-R700")
        with self.assertRaises(hw.HardwareError):
            self.profiles.edit("x9", {"psu_desired": 3}, view["version"], "bob")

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
        self.profiles.after_check("x9", {"power_supplies": {"bay_count": 2, "bay_count_source": "redfish"}})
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


class UnreadableStoreTest(ProfileCase):
    """A profile file that cannot be read must never be replaced: it holds what a person entered."""

    def setUp(self):
        super().setUp()
        self.profiles.edit("x9", {"psu_expected": 2, "chassis_model": "CSE-815TQ-R700"}, self.version(), "alice")
        self.good = self.profiles.path.read_bytes()

    def writers(self):
        """Every path that saves, each tried against the store as it is now."""
        profiles = self.profiles
        yield "observe_value", lambda: profiles.observe_value("x9", "bmc_generation", "X9", "bmc")
        yield "observe", lambda: profiles.observe("x9")
        yield "after_check", lambda: profiles.after_check("x9", {})
        yield "edit", lambda: profiles.edit("x9", {"psu_desired": 1}, 0, "bob")
        yield "confirm", lambda: profiles.confirm("x9", ["fans"], 0, "bob")
        yield "answer", lambda: profiles.answer("x9", "fans", "skip", None, 0, "bob")
        yield "lookup", lambda: profiles.lookup("x9")
        yield "auto lookup", lambda: profiles.maybe_auto_lookup("x9")
        yield "apply", lambda: profiles._apply("x9", {}, {}, False)
        yield "note", lambda: profiles._note_lookup("x9", {"status": "error"})

    def check_nothing_saves(self, expected):
        self.ai_on()
        for name, write in self.writers():
            with self.subTest(writer=name):
                try:
                    write()
                except hw.HardwareError as error:
                    self.assertEqual(error.status, 503)
                self.assertEqual(self.profiles.path.read_bytes(), expected)

    def test_a_damaged_file_is_kept_as_it_is(self):
        for damaged in (self.good[:-20], b"[]", b'{"servers": []}', b"\xff\xfe", b"[" * 100000):
            with self.subTest(damaged=damaged[:20]):
                self.profiles.path.write_bytes(damaged)
                self.check_nothing_saves(damaged)

    def test_a_read_error_loses_nothing(self):
        real = Path.read_text

        def read_text(path, *args, **kwargs):
            if path == self.profiles.path:
                raise OSError(errno.EMFILE, "Too many open files")
            return real(path, *args, **kwargs)

        with patch.object(Path, "read_text", read_text):
            self.check_nothing_saves(self.good)
        self.assertEqual(self.profiles.view("x9")["fields"]["psu_expected"]["value"], 2)

    def test_reads_show_the_problem_and_restoring_the_file_recovers(self):
        self.profiles.path.write_bytes(self.good[:-20])
        for read in (lambda: self.profiles.view("x9"), self.profiles.overview):
            with self.assertRaisesRegex(hw.HardwareError, "cannot be read.*move it aside"):
                read()
        for path in ("hardware", "hardware/x9"):
            status, payload = self.profiles.route("GET", path, None, None, "bob", "viewer")
            self.assertEqual(status, 503)
            self.assertIn(hw.FILE_NAME, payload["error"])
        self.assertEqual(self.profiles.info_needed("x9")["open"], 0)
        self.assertIsNone(self.profiles.expected_psus("x9"))
        self.assertEqual(self.profiles.supply_inventory("x9"), ([], None))
        self.profiles.path.write_bytes(self.good)
        self.assertEqual(self.profiles.view("x9")["fields"]["psu_expected"]["value"], 2)
        self.profiles.path.unlink()                          # moved aside: start empty
        self.assertTrue(self.profiles.observe_value("x9", "bmc_generation", "X9", "bmc"))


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
