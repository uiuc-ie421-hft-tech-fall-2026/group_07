"""Power supplies: decoding the IPMI sensor state, the expected-against-detected summary, the
power_supply_status tool on the fake X9 and a fake Redfish service, and the fleet's attention.

No hardware: the fake ipmitool (tests/fixtures/fake_ipmitool.py) answers like the lab's X9,
whose one supply reads "PS1 Status | C8h | ok | 10.1 | Presence detected".
"""

import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/kvm-mcp"))
sys.path.insert(0, str(ROOT / "services/kvm-hub"))

import psu  # noqa: E402
import server as mcp  # noqa: E402
import targets  # noqa: E402
import test_hub_gateway as gateway  # noqa: E402
from test_bmc_mcp import Workspace  # noqa: E402

X9_LINE = "PS1 Status       | C8h | ok  | 10.1 | Presence detected\n"


class DecodeTest(unittest.TestCase):
    def test_the_forms_the_sensor_parsers_produce(self):
        self.assertEqual(psu.decode_bits("0x1"), [0])                       # `sensor` reading column
        self.assertEqual(psu.decode_bits("0x1", "0x0100"), [0])             # state bytes win
        self.assertEqual(psu.decode_bits(None, "0x0300"), [0, 1])           # presence + failure
        self.assertEqual(psu.decode_bits(None, "0x0900"), [0, 3])           # presence + input lost
        self.assertEqual(psu.decode_bits(None, "0x0000"), [])               # nothing asserted: absent
        self.assertEqual(psu.decode_bits("Presence detected"), [0])
        self.assertEqual(psu.decode_bits("Presence detected, Failure detected"), [0, 1])
        self.assertEqual(psu.decode_bits("Presence detected, Power Supply AC lost"), [0, 3])
        self.assertEqual(psu.decode_bits("AC lost or out-of-range"), [4])
        self.assertEqual(psu.decode_bits("Presence detected, AC out-of-range, but present"), [0, 5])
        self.assertEqual(psu.decode_bits("Presence detected, Config Error"), [0, 6])
        self.assertEqual(psu.decode_bits("Predictive failure"), [2])
        self.assertIsNone(psu.decode_bits("No Reading"))
        self.assertIsNone(psu.decode_bits("something else"))

    def test_status_from_the_bits(self):
        self.assertEqual(psu.classify_bits([0]), ("ok", "presence detected"))
        self.assertEqual(psu.classify_bits([0, 1])[0], "fault")
        self.assertEqual(psu.classify_bits([0, 3]), ("fault", "presence detected, input lost"))
        self.assertEqual(psu.classify_bits([4])[0], "fault")
        self.assertEqual(psu.classify_bits([0, 2])[0], "warning")
        self.assertEqual(psu.classify_bits([0, 6])[0], "warning")
        self.assertEqual(psu.classify_bits([])[0], "not_detected")
        self.assertEqual(psu.classify_bits(None)[0], "unknown")
        self.assertEqual(psu.bits_facts([5]), (True, "warning"))       # out of range, but present
        self.assertEqual(psu.bits_facts([]), (False, None))
        self.assertEqual(psu.bits_facts(None), (None, "unknown"))

    def test_redfish_status(self):
        self.assertEqual(psu.redfish_status("Enabled", "OK")[0], "ok")
        self.assertEqual(psu.redfish_status("Enabled", "Critical")[0], "fault")
        self.assertEqual(psu.redfish_status("Enabled", "Warning")[0], "warning")
        self.assertEqual(psu.redfish_status("Absent", None)[0], "not_detected")
        self.assertEqual(psu.redfish_status(None, None)[0], "unknown")

    def test_sdr_type_rows_keep_the_sensor_number_and_skip_analog_ones(self):
        rows = psu.parse_sdr_type(X9_LINE + "PS1 Input Power  | C9h | ok  | 10.1 | 180 Watts\n"
                                  "PS2 Status       | 0xca | ns  | 10.2 | No Reading\n")
        self.assertEqual([(row["name"], row["sensor_number"], row["bits"]) for row in rows],
                         [("PS1 Status", 0xC8, [0]), ("PS2 Status", 0xCA, None)])

    def test_status_sensors_from_a_sensor_list(self):
        sensors = [{"name": "PS1 Status", "kind": "discrete", "state": "0x1", "state_bits": "0x0100", "status": "ok"},
                   {"name": "Chassis Intru", "kind": "discrete", "state": "0x1", "state_bits": "0x0100"},
                   {"name": "12V", "kind": "voltage", "value": 12.0}]
        self.assertEqual([(row["name"], row["bits"]) for row in psu.from_sensors(sensors)], [("PS1 Status", [0])])


class SummaryTest(unittest.TestCase):
    def supplies(self, *states):
        return [{"name": f"PS{index + 1} Status", "bits": psu.decode_bits(state), "raw": state,
                 "sensor_number": 0xC8 + index} for index, state in enumerate(states)]

    def test_missing_required_second_is_unverified_without_bay_evidence(self):
        summary = psu.summarize(self.supplies("Presence detected"), 2, "manual", bays=2,
                                bays_source="smbios", bays_confirmed=True)
        self.assertEqual({key: summary[key] for key in ("expected", "expected_source", "bay_count", "detected",
                                                         "installed", "installed_exact", "presence_unknown", "ok",
                                                         "fault", "not_detected", "unknown")},
                         {"expected": 2, "expected_source": "manual", "bay_count": 2, "detected": 1,
                          "installed": 1, "installed_exact": None, "presence_unknown": 1, "ok": 1,
                          "fault": 0, "not_detected": 1, "unknown": 0})
        self.assertEqual(summary["text"], "1 of 2 intended detected in 2 bays · 1 OK, 1 not detected")
        missing = summary["supplies"][1]
        self.assertEqual((missing["bay"], missing["presence"], missing["health"], missing["status"]),
                         (2, None, None, "not_detected"))
        self.assertTrue(missing["affects_redundancy"])
        self.assertEqual(summary["redundancy"], "unverified")
        self.assertEqual(summary["attention"],
                         ["power supplies: redundancy unverified (1 of 2 intended supplies detected)"])

    def test_an_explicitly_absent_required_second_is_lost_redundancy(self):
        rows = [{"name": "PSU1", "presence": True, "health": "ok"},
                {"name": "PSU2", "presence": False}]
        summary = psu.summarize(rows, 2, "manual", bays=2, bays_source="smbios", bays_confirmed=True)
        self.assertEqual((summary["redundancy"], summary["installed_exact"], summary["absent"]),
                         ("lost", 1, 1))
        self.assertEqual(summary["attention"], ["power supplies: 1 of 2 intended supplies detected"])

    def test_an_intentional_single_supply_is_not_lost_redundancy(self):
        summary = psu.summarize(self.supplies("Presence detected"), 1, "manual", bays=2,
                                bays_source="smbios", bays_confirmed=True)
        self.assertEqual((summary["redundancy"], summary["intent"], summary["attention"]),
                         ("satisfied", "single", []))
        self.assertEqual(summary["text"], "1 of 1 intended detected in 2 bays · 1 OK")
        self.assertEqual(len(summary["supplies"]), 1)      # the extra bay is not invented as a problem
        self.assertEqual(summary["bay_count"], 2)

    def test_input_lost_is_a_live_fault_and_clears_with_the_live_state(self):
        lost = psu.summarize(self.supplies("Presence detected, Power Supply AC lost"), 1, "manual", bays=1)
        row = lost["supplies"][0]
        self.assertEqual((row["presence"], row["health"], row["status"]), (True, "fault", "fault"))
        self.assertEqual(lost["redundancy"], "fault")
        self.assertEqual(lost["attention"],
                         ["power supply PS1 Status fault: presence detected, input lost"])
        clear = psu.summarize(self.supplies("Presence detected"), 1, "manual", bays=1)
        self.assertEqual((clear["supplies"][0]["status"], clear["redundancy"], clear["attention"]),
                         ("ok", "satisfied", []))

    def test_a_live_fault_does_not_hide_a_missing_required_second(self):
        summary = psu.summarize(self.supplies("Presence detected, Power Supply AC lost"), 2, "manual", bays=2)
        self.assertEqual(summary["redundancy"], "fault")
        self.assertEqual(summary["attention"],
                         ["power supply PS1 Status fault: presence detected, input lost",
                          "power supplies: redundancy unverified (1 of 2 intended supplies detected)"])

    def test_live_fault_takes_precedence_over_smbios_health_and_clears(self):
        inventory = [{"name": "PSU1", "present": True, "health": "OK", "model": "PWS-751P-1R"}]
        faulted = psu.with_inventory([{"name": "PS1 Status", "bits": [0, 3]}], inventory, "scan-time")
        summary = psu.summarize(faulted, 1, "manual", bays=1)
        self.assertEqual((summary["supplies"][0]["health"], summary["supplies"][0]["inventory_health"]),
                         ("fault", "ok"))
        self.assertEqual(summary["attention"][0].split(":", 1)[0], "power supply PS1 Status fault")
        clear = psu.with_inventory([{"name": "PS1 Status", "bits": [0]}], inventory, "scan-time")
        self.assertEqual(psu.summarize(clear, 1, "manual", bays=1)["redundancy"], "satisfied")

    def test_live_absence_is_not_erased_by_stale_inventory_presence(self):
        inventory = [{"name": "PSU1", "present": True, "health": "OK"}]
        merged = psu.with_inventory([{"name": "PSU1", "status": "not_detected"}], inventory, "scan-time")
        row = psu.summarize(merged, 1, "manual", bays=1)["supplies"][0]
        self.assertEqual((row["presence"], row["inventory_presence"], row["status"]),
                         (False, True, "not_detected"))
        unreadable = psu.with_inventory([{"name": "PS1 Status", "bits": None}], inventory, "scan-time")
        supplemented = psu.summarize(unreadable, 1, "manual", bays=1)["supplies"][0]
        self.assertEqual((supplemented["presence"], supplemented["presence_source"],
                          supplemented["health"]), (True, "smbios", "unknown"))

    def test_numbering_disagreement_is_explicit_and_not_counted_as_exact(self):
        rows = [{"name": "PS1 Status", "bits": [0], "sensor_number": 0xC8},
                {"name": "PS3 Status", "bits": [0], "sensor_number": 0xCA}]
        summary = psu.summarize(rows, 2, "manual", bays=2, bays_source="manual", bays_confirmed=True)
        self.assertTrue(summary["numbering_conflict"])
        self.assertIn("outside the reviewed 2 bays", summary["numbering_issues"][0])
        self.assertIsNone(summary["installed_exact"])
        self.assertEqual(summary["redundancy"], "unverified")
        self.assertEqual(summary["attention"],
                         ["power supplies: redundancy unverified (2 of 2 intended supplies detected)"])

    def test_unnumbered_and_duplicate_inventory_rows_are_not_silently_merged(self):
        inventory = [{"name": "PSU1", "present": True, "health": "OK"},
                     {"name": "PSU1", "present": False}]
        merged = psu.with_inventory([{"name": "Power Supply Status", "bits": [0]}], inventory, "scan-time")
        summary = psu.summarize(merged, 1, "manual", bays=1)
        self.assertTrue(summary["numbering_conflict"])
        self.assertTrue(any("does not identify" in issue for issue in summary["numbering_issues"]))
        self.assertTrue(any("conflicting sensor rows" in issue for issue in summary["numbering_issues"]))
        self.assertIsNone(summary["installed_exact"])
        self.assertEqual(summary["redundancy"], "unverified")

    def test_no_expected_count_is_never_invented(self):
        summary = psu.summarize(self.supplies("Presence detected"), bays=2)
        self.assertIsNone(summary["expected"])
        self.assertIsNone(summary["expected_source"])
        self.assertEqual(summary["bay_count"], 2)
        self.assertEqual(summary["redundancy"], "unknown")
        self.assertEqual(summary["text"], "1 detected in 2 bays (intent unknown) · 1 OK")
        self.assertEqual(summary["attention"], [])

    def test_an_absent_sensor_and_an_unreadable_one(self):
        summary = psu.summarize(self.supplies("Presence detected", "0x0", "No Reading"), 3, "manual")
        self.assertEqual((summary["detected"], summary["ok"], summary["not_detected"], summary["unknown"]),
                         (1, 1, 1, 1))
        self.assertEqual(summary["redundancy"], "unverified")
        self.assertEqual(summary["attention"],
                         ["power supplies: redundancy unverified (1 of 3 intended supplies detected)"])

    def test_redfish_listing_empty_bays_gives_capacity_not_intent(self):
        rows = [{"name": "PSU1", "status": "ok", "detail": "Redfish: Enabled, Ok"},
                {"name": "PSU2", "status": "not_detected", "detail": "Redfish: Absent"}]
        summary = psu.summarize(rows, slots_reported=True, source="redfish")
        self.assertEqual((summary["expected"], summary["bay_count"], summary["bay_count_source"]),
                         (None, 2, "redfish"))
        self.assertEqual(summary["text"], "1 detected in 2 bays (intent unknown) · 1 OK, 1 not detected")
        self.assertEqual([(row["bay"], row["presence"], row["health"]) for row in summary["supplies"]],
                         [(1, True, "ok"), (2, False, None)])

    def test_event_log_adds_detail_but_the_live_state_decides(self):
        events = [{"date": "11/02/2026", "time": "14:05:31", "sensor": "Power Supply #0xc8",
                   "event": "Failure detected", "direction": "Asserted"},
                  {"date": "11/18/2026", "time": "09:12:44", "sensor": "Fan #0x45", "event": "Lower Critical"}]
        summary = psu.summarize(self.supplies("Presence detected"), 1, "manual", events)
        self.assertEqual(summary["supplies"][0]["status"], "ok")
        self.assertEqual(summary["supplies"][0]["last_event"], "Failure detected Asserted (11/02/2026 14:05:31)")
        self.assertEqual(len(summary["events"]), 1)


class FakeRedfish:
    """Chassis/1/Power with PowerSupplies, or Chassis/1/PowerSubsystem/PowerSupplies."""

    def __init__(self, supplies, subsystem=False):
        self.supplies = supplies
        self.subsystem = subsystem

    def chassis(self, max_age=0):
        if self.subsystem:
            return [{"PowerSubsystem": {"@odata.id": "/redfish/v1/Chassis/1/PowerSubsystem"}}]
        return [{"Power": {"@odata.id": "/redfish/v1/Chassis/1/Power"}}]

    def linked(self, resource, key, max_age=0):
        if key == "Power" and not self.subsystem:
            return {"PowerSupplies": self.supplies}
        if key == "PowerSubsystem" and self.subsystem:
            return {"PowerSupplies": {"@odata.id": "/redfish/v1/Chassis/1/PowerSubsystem/PowerSupplies"}}
        return None

    def members(self, path, max_age=0):
        return self.supplies


class FakeRedfishDriver:
    family = "redfish"
    ipmi = None

    def __init__(self, client):
        self.redfish = client


class ReadTest(unittest.TestCase):
    def test_redfish_power_and_power_subsystem(self):
        items = [{"Name": "PSU1", "Status": {"State": "Enabled", "Health": "OK"}, "PowerCapacityWatts": 920},
                 {"Name": "PSU2", "Status": {"State": "Absent"}}]
        for subsystem in (False, True):
            supplies, source, slots = psu.read(FakeRedfishDriver(FakeRedfish(items, subsystem)))
            self.assertEqual((source, slots), ("redfish", True))
            self.assertEqual([row["status"] for row in supplies], ["ok", "not_detected"])
            self.assertEqual(supplies[0]["capacity_w"], 920)


class ToolTest(unittest.TestCase):
    def setUp(self):
        self.work = Workspace(self)
        config = self.work.dir / "targets.ini"
        config.write_text(f"[hub]\naudit_log = {self.work.audit}\n\n[x9-lab]\nhost = 127.0.0.1\nuser = ADMIN\n"
                          "password = ADMIN\naccess = read\ndriver = supermicro-x9\nweb = off\n")
        config.chmod(0o600)
        import os
        old = os.environ.get("KVM_IPMITOOL")
        os.environ["KVM_IPMITOOL"] = str(self.work.ipmitool)
        self.addCleanup(lambda: os.environ.__setitem__("KVM_IPMITOOL", old) if old is not None
                        else os.environ.pop("KVM_IPMITOOL", None))
        self.hub = mcp.Hub(targets.load_ini(str(config)))
        self.hub.console_audit = None

    def call(self, **arguments):
        result = mcp.McpServer(self.hub, output=None, caller={"name": "token:t", "access": "read"}).call_tool(
            "power_supply_status", {"server": "x9-lab", **arguments})
        self.assertFalse(result["isError"], result)
        return result["structuredContent"]

    def set_state(self, **values):
        state = self.work.read_state()
        state.update(values)
        self.work.state.write_text(json.dumps(state))

    def test_the_x9_one_supply_and_unknown_count(self):
        result = self.call()
        self.assertEqual((result["detected"], result["ok"], result["expected"], result["source"]),
                         (1, 1, None, "ipmi"))
        self.assertEqual(result["text"], "1 detected (intent unknown) · 1 OK")
        self.assertEqual(result["supplies"][0]["state"], "Presence detected")
        # The fake X9's SEL holds "Power Supply #0xc8 Failure detected": detail, not the status.
        self.assertEqual(result["supplies"][0]["status"], "ok")
        self.assertIn("Failure detected", result["supplies"][0]["last_event"])
        calls = [" ".join(call["argv"][-3:]) for call in self.work.read_state()["calls"]]
        self.assertIn("sdr type Power Supply", calls)

    def profiles(self, desired=None, bays=None, desired_source="manual", bay_source="manual",
                 desired_confirmed=True, bay_confirmed=True):
        fact = lambda value, source, confirmed: {"value": value, "source": source if value is not None else None,
                                                 "confirmed": confirmed if value is not None else None,
                                                 "state": "known" if confirmed and value is not None else
                                                          ("guessed" if value is not None else "unknown")}
        expectation = {"desired": fact(desired, desired_source, desired_confirmed),
                       "bays": fact(bays, bay_source, bay_confirmed)}
        return type("Profiles", (), {
            "psu_expectation": lambda self, server: expectation,
            "expected_psus": lambda self, server: None if desired is None else {
                "value": desired, "source": desired_source, "confirmed": desired_confirmed,
                "expectation": expectation}})()

    def test_a_failed_supply_and_the_reviewed_counts(self):
        self.set_state(psu_sdr=X9_LINE.replace("ok  | 10.1 | Presence detected",
                                               "cr  | 10.1 | Presence detected, Failure detected")
                       + "PS2 Status       | C9h | ok  | 10.2 | Presence detected\n")
        self.hub.hardware_profiles = self.profiles(desired=2, bays=2)
        result = self.call(events=0)
        self.assertEqual(result["text"], "2 of 2 intended detected in 2 bays · 1 fault, 1 OK")
        self.assertEqual((result["expected_source"], result["expected_confirmed"], result["redundancy"]),
                         ("manual", True, "fault"))
        self.assertEqual(result["events"], [])

    def test_an_intentional_single_supply_is_quiet(self):
        self.hub.hardware_profiles = self.profiles(desired=1, bays=2)
        result = self.call(events=0)
        self.assertEqual((result["redundancy"], result["intent"], result["attention"]),
                         ("satisfied", "single", []))
        self.assertEqual(result["text"], "1 of 1 intended detected in 2 bays · 1 OK")

    def test_a_missing_required_second_needs_attention(self):
        self.hub.hardware_profiles = self.profiles(desired=2, bays=2)
        result = self.call(events=0)
        self.assertEqual(result["redundancy"], "unverified")
        self.assertEqual(result["attention"],
                         ["power supplies: redundancy unverified (1 of 2 intended supplies detected)"])

    def test_an_ai_bay_guess_is_capacity_not_intent(self):
        self.hub.hardware_profiles = self.profiles(bays=2, bay_source="ai", bay_confirmed=False)
        result = self.call(events=0)
        self.assertEqual((result["expected"], result["bay_count"], result["bay_count_source"],
                          result["bay_count_confirmed"]), (None, 2, "ai", False))
        self.assertEqual(result["text"], "1 detected in 2 bays (intent unknown) · 1 OK")
        self.assertEqual(result["attention"], [])

    def test_a_legacy_ai_expected_value_is_not_promoted_to_intent(self):
        profiles = type("Profiles", (), {"expected_psus": lambda self, server: {
            "value": 2, "source": "ai", "confirmed": False}})()
        self.hub.hardware_profiles = profiles
        result = self.call(events=0)
        self.assertEqual((result["expected"], result["bay_count"], result["bay_count_confirmed"]), (None, 2, False))
        self.assertEqual(result["attention"], [])

    def test_a_legacy_manual_expected_value_stays_backward_compatible_as_intent(self):
        profiles = type("Profiles", (), {"expected_psus": lambda self, server: {
            "value": 2, "source": "manual", "confirmed": True}})()
        self.hub.hardware_profiles = profiles
        result = self.call(events=0)
        self.assertEqual((result["expected"], result["expected_source"], result["bay_count"]),
                         (2, "manual", None))
        self.assertEqual(result["redundancy"], "unverified")

    def test_stdio_has_no_profiles(self):
        result = mcp.McpServer(self.hub, output=None).call_tool("hardware_questions", {})
        self.assertEqual(result["structuredContent"]["kind"], "unsupported")


class FleetTest(gateway.GatewayCase):
    def test_fewer_supplies_than_expected_puts_the_server_in_attention(self):
        self.service.hub.console_audit = None
        self.service.agents.config.update({"HW_LOOKUP_AUTO": "0"})
        hardware = self.service.hardware
        view = hardware.view("x9-lab")
        view, _ = hardware.answer("x9-lab", "psu_expected", "set", {"psu_expected": 2}, view["version"], "alice")
        hardware.answer("x9-lab", "psu_desired", "set", {"psu_desired": 2}, view["version"], "alice")
        self.service.fleet.after_check.clear()
        snapshot = self.service.fleet.check("x9-lab")
        self.assertEqual(snapshot["power_supplies"]["text"],
                         "1 of 2 intended detected in 2 bays · 1 OK, 1 not detected")
        self.assertIn("power supplies: redundancy unverified (1 of 2 intended supplies detected)",
                      snapshot["attention"])
        self.assertEqual(snapshot["state"], "attention")
        status, fleet = self.json_request("GET", "/hub/api/fleet", headers={"Cookie": "session=view"})
        self.assertEqual(status, 200)
        self.assertEqual(fleet["power_supplies"]["servers_short"], 1)
        self.assertEqual(fleet["power_supplies"]["servers_unverified"], 1)
        self.assertEqual(fleet["servers"][0]["power_supplies"]["expected"], 2)
        self.assertEqual(fleet["servers"][0]["power_supplies"]["bay_count"], 2)
        self.assertGreater(fleet["servers"][0]["info_needed"]["open"], 0)
        self.assertEqual(fleet["info_needed"], 1)
        published = json.loads((self.temp / "agent" / "fleet-servers.json").read_text())
        self.assertIn("power supplies: redundancy unverified (1 of 2 intended supplies detected)",
                      published["servers"][0]["attention"])


if __name__ == "__main__":
    unittest.main()
