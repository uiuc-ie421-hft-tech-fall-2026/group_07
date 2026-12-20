"""Read-only Redfish discovery with synthetic BMC resources."""
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import urllib.error

import bmc_dump_fixture


PROBE = Path(__file__).resolve().parents[1] / "services/kvm-bmc/probe.py"
spec = importlib.util.spec_from_file_location("bmc_probe", PROBE)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class BmcProbeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="bmc-probe-test-")
        self.addCleanup(self.temp.cleanup)
        self.config = Path(self.temp.name) / "bmc.conf"
        self.config.write_text("ENABLED=1\nHOST=192.168.67.10\nUSER=Admin\nPASSWORD=secret\nVERIFY_TLS=1\n")
        self.config.chmod(0o600)

    def test_power_action_posts_one_supported_reset_type(self):
        target = "/redfish/v1/Systems/1/Actions/ComputerSystem.Reset"
        resources = {
            "/redfish/v1/": {"Systems": {"@odata.id": "/redfish/v1/Systems"}},
            "/redfish/v1/Systems": {"Members": [{"@odata.id": "/redfish/v1/Systems/1"}]},
            "/redfish/v1/Systems/1": {"Id": "1", "Actions": {"#ComputerSystem.Reset": {
                "target": target,
                "ResetType@Redfish.AllowableValues": ["On", "ForceOff", "GracefulShutdown", "ForceRestart"]}}},
        }
        posts = []
        client = probe.RedfishClient({"enabled": True}, resources.__getitem__,
                                     lambda path, body: posts.append((path, body)))
        self.assertEqual(client.power_action("off"), {"action": "off", "reset_type": "GracefulShutdown"})
        self.assertEqual(client.power_action("force_off")["reset_type"], "ForceOff")
        # This BMC has no PowerCycle, so a cycle falls back to a forced restart.
        self.assertEqual(client.power_action("cycle")["reset_type"], "ForceRestart")
        self.assertEqual(posts, [(target, {"ResetType": "GracefulShutdown"}),
                                 (target, {"ResetType": "ForceOff"}),
                                 (target, {"ResetType": "ForceRestart"})])

        for action in ("wipe", "", None):
            with self.assertRaises(probe.ProbeError):
                client.power_action(action)
        resources["/redfish/v1/Systems/1"]["Actions"]["#ComputerSystem.Reset"][
            "ResetType@Redfish.AllowableValues"] = ["On"]
        with self.assertRaises(probe.ProbeError):
            client.power_action("off")
        resources["/redfish/v1/Systems/1"]["Actions"]["#ComputerSystem.Reset"]["target"] = "https://evil/x"
        with self.assertRaises(probe.ProbeError):
            client.power_action("on")
        resources["/redfish/v1/Systems/1"]["Actions"] = {}
        with self.assertRaises(probe.ProbeError):
            client.power_action("on")
        self.assertEqual(len(posts), 3)

    @unittest.skipIf(sys.platform == "win32", "config file modes are POSIX only")
    def test_power_actions_are_off_unless_the_config_opts_in(self):
        self.assertFalse(probe.read_config(self.config)["power_actions"])
        self.config.write_text(self.config.read_text() + "POWER_ACTIONS=1\n")
        self.assertTrue(probe.read_config(self.config)["power_actions"])
        self.config.write_text(self.config.read_text().replace("POWER_ACTIONS=1", "POWER_ACTIONS=yes"))
        with self.assertRaises(probe.ProbeError):
            probe.read_config(self.config)

    def test_discovers_power_sensors_events_and_firmware_without_mutations(self):
        resources = {
            "/redfish/v1/": {"Systems": {"@odata.id": "/redfish/v1/Systems"},
                            "Chassis": {"@odata.id": "/redfish/v1/Chassis"},
                            "Managers": {"@odata.id": "/redfish/v1/Managers"}},
            "/redfish/v1/Systems": {"Members": [{"@odata.id": "/redfish/v1/Systems/1"}]},
            "/redfish/v1/Systems/1": {"Id": "1", "Name": "Lab server", "PowerState": "On",
                                     "Actions": {"#ComputerSystem.Reset": {"target": "/redfish/v1/Systems/1/Actions/ComputerSystem.Reset"}}},
            "/redfish/v1/Chassis": {"Members": [{"@odata.id": "/redfish/v1/Chassis/1"}]},
            "/redfish/v1/Chassis/1": {"Id": "1", "Sensors": {"@odata.id": "/redfish/v1/Chassis/1/Sensors"}},
            "/redfish/v1/Managers": {"Members": [{"@odata.id": "/redfish/v1/Managers/1"}]},
            "/redfish/v1/Managers/1": {"Id": "1", "FirmwareVersion": "1.2.3",
                                       "LogServices": {"@odata.id": "/redfish/v1/Managers/1/LogServices"}},
        }
        calls = []
        def transport(path):
            calls.append(path)
            return resources[path]
        result = probe.RedfishClient(probe.read_config(self.config), transport).probe()
        self.assertTrue(result["reachable"])
        self.assertEqual(result["system"]["powerState"], "On")
        self.assertEqual(result["manager"]["firmwareVersion"], "1.2.3")
        self.assertEqual(result["capabilities"], {"power": True, "sensors": True, "events": True})
        self.assertEqual(len(calls), 7)
        self.assertTrue(all(path.startswith("/redfish/v1") for path in calls))

    def test_rejects_links_that_leave_the_bmc_redfish_tree(self):
        for link in ("https://example.com/redfish/v1", "//example.com/redfish/v1",
                     "/redfish/v1/../admin", "/redfish/v1/Systems?x=1", "/api/power"):
            with self.subTest(link=link), self.assertRaises(probe.ProbeError):
                probe.RedfishClient(probe.read_config(self.config), lambda _path: {
                    "Systems": {"@odata.id": link}
                }).probe()

    def test_normalizes_read_only_sensor_and_event_snapshot(self):
        resources = {
            "/redfish/v1/": {"Systems": {"@odata.id": "/redfish/v1/Systems"},
                            "Chassis": {"@odata.id": "/redfish/v1/Chassis"},
                            "Managers": {"@odata.id": "/redfish/v1/Managers"}},
            "/redfish/v1/Systems": {"Members": [{"@odata.id": "/redfish/v1/Systems/1"}]},
            "/redfish/v1/Systems/1": {"PowerState": "On",
                "LogServices": {"@odata.id": "/redfish/v1/Systems/1/LogServices"}},
            "/redfish/v1/Systems/1/LogServices": {"Members": [
                {"@odata.id": "/redfish/v1/Systems/1/LogServices/SEL"}]},
            "/redfish/v1/Systems/1/LogServices/SEL": {"Id": "SEL", "Entries": {
                "@odata.id": "/redfish/v1/Systems/1/LogServices/SEL/Entries"}},
            "/redfish/v1/Systems/1/LogServices/SEL/Entries": {"Members": [
                {"@odata.id": "/redfish/v1/Systems/1/LogServices/SEL/Entries/1"}]},
            "/redfish/v1/Systems/1/LogServices/SEL/Entries/1": {"Id": "1",
                "Created": "2026-11-15T12:02:00Z", "Severity": "Critical", "Message": "System power fault"},
            "/redfish/v1/Chassis": {"Members": [{"@odata.id": "/redfish/v1/Chassis/1"}]},
            "/redfish/v1/Chassis/1": {"Sensors": {"@odata.id": "/redfish/v1/Chassis/1/Sensors"},
                "LogServices": {"@odata.id": "/redfish/v1/Chassis/1/LogServices"}},
            "/redfish/v1/Chassis/1/LogServices": {"Members": [
                {"@odata.id": "/redfish/v1/Managers/1/LogServices/SEL"}]},
            "/redfish/v1/Chassis/1/Sensors": {"Members": [
                {"@odata.id": "/redfish/v1/Chassis/1/Sensors/inlet"},
                {"@odata.id": "/redfish/v1/Chassis/1/Sensors/missing"},
                {"@odata.id": "/redfish/v1/Chassis/1/Sensors/dimm"}]},
            "/redfish/v1/Chassis/1/Sensors/inlet": {"Id": "inlet", "Name": "Inlet Temp",
                "Reading": 24.1, "ReadingUnits": "Cel", "Status": {"Health": "OK"}},
            "/redfish/v1/Chassis/1/Sensors/missing": {"Id": "missing", "Reading": "unavailable"},
            "/redfish/v1/Chassis/1/Sensors/dimm": {"Id": "dimm", "Name": "Memory Temperature",
                "Reading": 46, "ReadingUnits": "Cel", "PhysicalContext": "Memory",
                "RelatedItem": [{"@odata.id": "/redfish/v1/Systems/1/Memory/CPU0_DIMM_A1"}]},
            "/redfish/v1/Managers": {"Members": [{"@odata.id": "/redfish/v1/Managers/1"}]},
            "/redfish/v1/Managers/1": {"FirmwareVersion": "1.2.3",
                "LogServices": {"@odata.id": "/redfish/v1/Managers/1/LogServices"}},
            "/redfish/v1/Managers/1/LogServices": {"Members": [
                {"@odata.id": "/redfish/v1/Managers/1/LogServices/SEL"},
                {"@odata.id": "/redfish/v1/Managers/1/LogServices/Audit"}]},
            "/redfish/v1/Managers/1/LogServices/SEL": {"Id": "SEL", "Entries": {
                "@odata.id": "/redfish/v1/Managers/1/LogServices/SEL/Entries"}},
            "/redfish/v1/Managers/1/LogServices/SEL/Entries": {"Members": [
                {"@odata.id": "/redfish/v1/Managers/1/LogServices/SEL/Entries/1"}]},
            "/redfish/v1/Managers/1/LogServices/SEL/Entries/1": {"Id": "1",
                "Created": "2026-11-15T12:00:00Z", "Severity": "Warning", "Message": "Fan low"},
            "/redfish/v1/Managers/1/LogServices/Audit": {"Id": "Audit", "Entries": {
                "@odata.id": "/redfish/v1/Managers/1/LogServices/Audit/Entries"}},
            "/redfish/v1/Managers/1/LogServices/Audit/Entries": {"Members": [
                {"@odata.id": "/redfish/v1/Managers/1/LogServices/Audit/Entries/1"}]},
            "/redfish/v1/Managers/1/LogServices/Audit/Entries/1": {"Id": "1",
                "Created": "2026-11-15T12:01:00Z", "Severity": "Critical", "Message": "Power fault"},
        }
        calls = []
        def transport(path):
            calls.append(path)
            return resources[path]
        snapshot = probe.RedfishClient(probe.read_config(self.config), transport).snapshot()
        self.assertEqual(snapshot["power"], {"state": "on", "source": "bmc"})
        self.assertEqual(snapshot["sensors"][0]["value"], 24.1)
        self.assertEqual(snapshot["sensors"][0]["status"], "ok")
        self.assertIsNone(snapshot["sensors"][1]["value"])
        self.assertEqual(snapshot["sensors"][2]["locator"], "CPU0_DIMM_A1")
        self.assertEqual(snapshot["sensors"][2]["unit"], "Cel")
        self.assertEqual([event["severity"] for event in snapshot["events"]], ["warn", "crit", "crit", "warn"])
        self.assertEqual([event["log"] for event in snapshot["events"]], ["SEL#1", "Audit#2", "SEL#3", "SEL#1"])
        self.assertEqual([event["id"] for event in snapshot["events"]], ["1", "1", "1", "1"])
        self.assertTrue(all(path.startswith("/redfish/v1/") for path in calls))

    def test_sensor_locator_keeps_generic_or_untrusted_context_generic(self):
        locate = probe.RedfishClient.sensor_locator
        self.assertEqual(locate({"PhysicalContext": "Memory"}), "Memory")
        self.assertEqual(locate({"PhysicalContext": "Memory", "RelatedItem": [
            {"@odata.id": "/redfish/v1/Systems/1/Memory/Slot1"}]}), "Memory")
        self.assertEqual(locate({"PhysicalContext": "Memory", "RelatedItem": [
            {"@odata.id": "https://other.example/redfish/v1/Systems/1/Memory/DIMM_A1"}]}), "Memory")
        self.assertEqual(locate({"PhysicalContext": "Chassis", "RelatedItem": [
            {"@odata.id": "/redfish/v1/Chassis/1"}]}), "Chassis")
        self.assertEqual(locate({"PhysicalContext": "Memory", "RelatedItem": {
            "@odata.id": "/redfish/v1/Systems/1/Memory/CPU0_DIMM_A2"}}), "CPU0_DIMM_A2")
        self.assertEqual(locate({"PhysicalContext": "Memory", "RelatedItem": [
            {"@odata.id": "/redfish/v1/Systems/1/Memory/Slot1"},
            {"@odata.id": "/redfish/v1/Systems/1/Memory/CPU0_DIMM_A10"}]}), "CPU0_DIMM_A10")
        for unsafe_uri in (
            "/redfish/v1/Systems/1/../Memory/CPU0_DIMM_A1",
            "/redfish/v1/../Systems/1/Memory/CPU0_DIMM_A1",
            "/redfish/v1//Systems/1/Memory/CPU0_DIMM_A1",
            "/redfish/v1/Systems/1/Memory//CPU0_DIMM_A1",
            "/redfish/v1/Systems/1/Memory/..",
        ):
            with self.subTest(uri=unsafe_uri):
                self.assertEqual(locate({"PhysicalContext": "Memory", "RelatedItem": [
                    {"@odata.id": unsafe_uri}]}), "Memory")

    def test_dimm_temperature_attribution_and_reordering_stay_distinct(self):
        def snapshot_for(sensor_docs, order):
            resources = {
                "/redfish/v1/": {"Chassis": {"@odata.id": "/redfish/v1/Chassis"}},
                "/redfish/v1/Chassis": {"Members": [{"@odata.id": "/redfish/v1/Chassis/1"}]},
                "/redfish/v1/Chassis/1": {"Sensors": {"@odata.id": "/redfish/v1/Chassis/1/Sensors"}},
                "/redfish/v1/Chassis/1/Sensors": {"Members": [
                    {"@odata.id": f"/redfish/v1/Chassis/1/Sensors/{key}"} for key in order]},
            }
            for key, doc in sensor_docs.items():
                resources[f"/redfish/v1/Chassis/1/Sensors/{key}"] = doc
            return probe.RedfishClient({"enabled": True}, resources.__getitem__).snapshot()["sensors"]

        sensor_docs = {
            "dimm-a1": {"Id": "dimm-a1", "Name": "Memory Temperature", "Reading": 47,
                        "ReadingUnits": "Cel", "Status": {"Health": "OK"}, "PhysicalContext": "Memory",
                        "RelatedItem": [{"@odata.id": "/redfish/v1/Systems/1/Memory/CPU0_DIMM_A1"}]},
            "dimm-a10": {"Id": "dimm-a10", "Name": "Memory Temperature", "Reading": 53,
                         "ReadingUnits": "Cel", "Status": {"Health": "Warning"}, "PhysicalContext": "Memory",
                         "RelatedItem": [{"@odata.id": "/redfish/v1/Systems/1/Memory/CPU0_DIMM_A10"}]},
            "dimm-b1": {"Id": "dimm-b1", "Name": "Memory Temperature", "Reading": None,
                        "ReadingUnits": "Cel", "Status": {"State": "Absent"}, "PhysicalContext": "Memory",
                        "RelatedItem": [{"@odata.id": "/redfish/v1/Systems/1/Memory/CPU0_DIMM_B1"}]},
            "chassis-temp": {"Id": "chassis-temp", "Name": "System Board Temp", "Reading": 38,
                             "ReadingUnits": "Cel", "Status": {"Health": "OK"}, "PhysicalContext": "Chassis"},
        }
        forward = snapshot_for(sensor_docs, ("dimm-a1", "dimm-a10", "dimm-b1", "chassis-temp"))
        reversed_order = snapshot_for(sensor_docs, ("chassis-temp", "dimm-b1", "dimm-a10", "dimm-a1"))
        by_id = {entry["id"]: entry for entry in forward}
        self.assertEqual(by_id, {entry["id"]: entry for entry in reversed_order})
        # Raw label, verified locator, unit, value, and status stay separate fields.
        self.assertEqual(by_id["dimm-a1"], {
            "id": "dimm-a1", "name": "Memory Temperature", "value": 47,
            "unit": "Cel", "status": "ok", "locator": "CPU0_DIMM_A1"})
        self.assertEqual(by_id["dimm-a10"], {
            "id": "dimm-a10", "name": "Memory Temperature", "value": 53,
            "unit": "Cel", "status": "warn", "locator": "CPU0_DIMM_A10"})
        self.assertEqual(by_id["dimm-b1"], {
            "id": "dimm-b1", "name": "Memory Temperature", "value": None,
            "unit": "Cel", "status": "unknown", "state": "absent", "locator": "CPU0_DIMM_B1"})
        self.assertNotIn("state", by_id["dimm-a1"])
        self.assertNotIn("state", by_id["dimm-a10"])
        self.assertEqual(by_id["chassis-temp"]["locator"], "Chassis")

        # Dropping RelatedItem keeps generic sensors at Memory context with no guessed DIMM slot.
        dropped = copy.deepcopy(sensor_docs)
        for key in ("dimm-a1", "dimm-a10", "dimm-b1"):
            del dropped[key]["RelatedItem"]
        dropped_by_id = {entry["id"]: entry for entry in snapshot_for(dropped, tuple(dropped))}
        for key in ("dimm-a1", "dimm-a10", "dimm-b1"):
            self.assertEqual(dropped_by_id[key]["locator"], "Memory")
        self.assertEqual(dropped_by_id["chassis-temp"]["locator"], "Chassis")

        # Older Chassis/Thermal fallback preserves the same separation and order independence.
        temps = [
            {"MemberId": "t-a1", "Name": "Memory Temperature", "ReadingCelsius": 47,
             "Status": {"Health": "OK"}, "PhysicalContext": "Memory",
             "RelatedItem": [{"@odata.id": "/redfish/v1/Systems/1/Memory/CPU0_DIMM_A1"}]},
            {"MemberId": "t-a10", "Name": "Memory Temperature", "ReadingCelsius": 53,
             "Status": {"Health": "Warning"}, "PhysicalContext": "Memory",
             "RelatedItem": [{"@odata.id": "/redfish/v1/Systems/1/Memory/CPU0_DIMM_A10"}]},
            {"MemberId": "t-b1", "Name": "Memory Temperature", "ReadingCelsius": None,
             "Status": {"State": "Absent"}, "PhysicalContext": "Memory",
             "RelatedItem": [{"@odata.id": "/redfish/v1/Systems/1/Memory/CPU0_DIMM_B1"}]},
            {"MemberId": "t-board", "Name": "System Board Temp", "ReadingCelsius": 38,
             "Status": {"Health": "OK"}, "PhysicalContext": "SystemBoard"},
            "unparseable-entry",
        ]
        def thermal_snapshot(items):
            resources = {
                "/redfish/v1/": {"Chassis": {"@odata.id": "/redfish/v1/Chassis"}},
                "/redfish/v1/Chassis": {"Members": [{"@odata.id": "/redfish/v1/Chassis/1"}]},
                "/redfish/v1/Chassis/1": {"Thermal": {"@odata.id": "/redfish/v1/Chassis/1/Thermal"}},
                "/redfish/v1/Chassis/1/Thermal": {"Temperatures": items},
            }
            return probe.RedfishClient({"enabled": True}, resources.__getitem__).snapshot()["sensors"]

        thermal_fwd = {entry["id"]: entry for entry in thermal_snapshot(temps)}
        thermal_rev = {entry["id"]: entry for entry in thermal_snapshot(list(reversed(temps)))}
        self.assertEqual(thermal_fwd, thermal_rev)
        self.assertEqual((thermal_fwd["t-a1"]["locator"], thermal_fwd["t-a10"]["locator"]),
                         ("CPU0_DIMM_A1", "CPU0_DIMM_A10"))
        self.assertIsNone(thermal_fwd["t-b1"]["value"])
        self.assertEqual((thermal_fwd["t-b1"]["status"], thermal_fwd["t-b1"]["state"]), ("unknown", "absent"))
        self.assertNotIn("state", thermal_fwd["t-a1"])
        self.assertEqual(thermal_fwd["t-board"]["locator"], "SystemBoard")
        self.assertTrue(all(entry["unit"] == "Cel" for entry in thermal_fwd.values()))

    def test_dimm_duplicate_and_unparseable_sensors_are_preserved_without_fabrication(self):
        sensor_docs = {
            "dup-a": {"Id": "dimm-a1-a", "Name": "Memory Temperature", "Reading": 47,
                      "ReadingUnits": "Cel", "Status": {"Health": "OK"}, "PhysicalContext": "Memory",
                      "RelatedItem": [{"@odata.id": "/redfish/v1/Systems/1/Memory/CPU0_DIMM_A1"}]},
            "dup-b": {"Id": "dimm-a1-b", "Name": "Memory Temperature", "Reading": 52,
                      "ReadingUnits": "Cel", "Status": {"Health": "Warning"}, "PhysicalContext": "Memory",
                      "RelatedItem": [{"@odata.id": "/redfish/v1/Systems/1/Memory/CPU0_DIMM_A1"}]},
            "bad-str": {"Id": "bad-str", "Name": "Memory Temperature", "Reading": "46 C",
                        "ReadingUnits": "Cel", "PhysicalContext": "Memory",
                        "RelatedItem": [{"@odata.id": "/redfish/v1/Systems/1/Memory/CPU0_DIMM_A2"}]},
            "bad-bool": {"Id": "bad-bool", "Name": "Memory Temperature", "Reading": True,
                         "ReadingUnits": "Cel", "PhysicalContext": "Memory"},
            "bad-nan": {"Id": "bad-nan", "Name": "Memory Temperature", "Reading": float("nan"),
                        "ReadingUnits": "Cel", "PhysicalContext": "Memory"},
            "bad-inf": {"Id": "bad-inf", "Name": "Memory Temperature", "Reading": float("inf"),
                        "ReadingUnits": "Cel", "PhysicalContext": "Memory"},
            "bad-huge": {"Id": "bad-huge", "Name": "Memory Temperature", "Reading": 1e13,
                         "ReadingUnits": "Cel", "PhysicalContext": "Memory"},
            "bad-types": {"Id": "bad-types", "Name": 123, "Reading": 45,
                          "ReadingUnits": ["Cel"], "PhysicalContext": {"bad": True}, "Status": "OK"},
        }
        resources = {
            "/redfish/v1/": {"Chassis": {"@odata.id": "/redfish/v1/Chassis"}},
            "/redfish/v1/Chassis": {"Members": [{"@odata.id": "/redfish/v1/Chassis/1"}]},
            "/redfish/v1/Chassis/1": {"Sensors": {"@odata.id": "/redfish/v1/Chassis/1/Sensors"}},
            "/redfish/v1/Chassis/1/Sensors": {"Members": [
                {"@odata.id": f"/redfish/v1/Chassis/1/Sensors/{key}"} for key in sensor_docs]},
        }
        for key, doc in sensor_docs.items():
            resources[f"/redfish/v1/Chassis/1/Sensors/{key}"] = doc
        sensors = probe.RedfishClient({"enabled": True}, resources.__getitem__).snapshot()["sensors"]
        by_id = {entry["id"]: entry for entry in sensors}
        self.assertEqual(len(sensors), len(sensor_docs))
        self.assertEqual((by_id["dimm-a1-a"]["locator"], by_id["dimm-a1-a"]["value"]), ("CPU0_DIMM_A1", 47))
        self.assertEqual((by_id["dimm-a1-b"]["locator"], by_id["dimm-a1-b"]["value"]), ("CPU0_DIMM_A1", 52))
        for bad_id in ("bad-str", "bad-bool", "bad-nan", "bad-inf", "bad-huge"):
            self.assertIsNone(by_id[bad_id]["value"])
        self.assertEqual(by_id["bad-types"], {
            "id": "bad-types", "name": None, "value": 45,
            "unit": None, "status": "unknown", "locator": None})

    def test_sensor_state_preserves_absent_without_changing_status(self):
        resources = {
            "/redfish/v1/": {"Chassis": {"@odata.id": "/redfish/v1/Chassis"}},
            "/redfish/v1/Chassis": {"Members": [{"@odata.id": "/redfish/v1/Chassis/1"}]},
            "/redfish/v1/Chassis/1": {"Thermal": {"@odata.id": "/redfish/v1/Chassis/1/Thermal"}},
            "/redfish/v1/Chassis/1/Thermal": {
                "Temperatures": [
                    {"MemberId": "t-enabled", "Name": "Inlet", "ReadingCelsius": 24,
                     "Status": {"State": "Enabled", "Health": "OK"}},
                    {"MemberId": "t-absent", "Name": "DIMM_B1", "ReadingCelsius": None,
                     "Status": {"State": "Absent"}},
                    {"MemberId": "t-absent-health", "Name": "DIMM_B2", "ReadingCelsius": None,
                     "Status": {"State": " absent ", "Health": "OK"}},
                ],
                "Fans": [
                    {"MemberId": "f-absent", "Name": "FAN5", "Reading": None,
                     "Status": {"State": "Absent"}},
                    {"MemberId": "f-present", "Name": "FAN1", "Reading": 1800,
                     "Status": {"State": "Enabled", "Health": "OK"}},
                ],
            },
        }
        sensors = probe.RedfishClient({"enabled": True}, resources.__getitem__).snapshot()["sensors"]
        by_id = {entry["id"]: entry for entry in sensors}
        self.assertNotIn("state", by_id["t-enabled"])
        self.assertEqual((by_id["t-absent"]["status"], by_id["t-absent"]["state"]), ("unknown", "absent"))
        self.assertEqual((by_id["t-absent-health"]["status"], by_id["t-absent-health"]["state"]), ("ok", "absent"))
        self.assertEqual((by_id["f-absent"]["status"], by_id["f-absent"]["state"]), ("unknown", "absent"))
        self.assertNotIn("state", by_id["f-present"])

    def test_production_http_error_is_probe_error_and_optional_branch_degrades(self):
        client = probe.RedfishClient(probe.read_config(self.config))
        opener = mock.Mock()
        opener.open.side_effect = urllib.error.HTTPError(
            "https://192.168.67.10/redfish/v1/Missing", 404, "Not Found", {}, None)
        with mock.patch.object(probe.urllib.request, "build_opener", return_value=opener):
            with self.assertRaises(probe.ProbeError) as caught:
                client.get("/redfish/v1/Missing")
            self.assertEqual(caught.exception.kind, "http_error")
            parent = {"Missing": {"@odata.id": "/redfish/v1/Missing"}}
            self.assertIsNone(client.try_member(parent, "Missing"))

    def test_disabled_missing_and_bad_permissions(self):
        missing = Path(self.temp.name) / "missing.conf"
        self.assertFalse(probe.read_config(missing)["enabled"])
        result = subprocess.run([sys.executable, str(PROBE), "--config", str(missing)],
                                text=True, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0)
        self.assertFalse(json.loads(result.stdout)["configured"])
        self.config.chmod(0o644)
        with self.assertRaises(probe.ProbeError):
            probe.read_config(self.config)


class BmcDumpFixtureTest(unittest.TestCase):
    """The redacted fixture: a Redfish-capable generation with a thermal collection.

    The allowed model sentinel must survive normalization end to end; the private
    sentinel, planted in sensitive metadata, must never come back out.
    """

    def make(self, mutate=None, redirecting=()):
        resources = copy.deepcopy(bmc_dump_fixture.redfish_resources())
        if mutate is not None:
            mutate(resources)
        calls = []
        client = bmc_dump_fixture.redfish_client(probe, resources, calls, redirecting)
        return client, calls

    def sections(self, client):
        return {name: read for name, read in client.dump_sections()}

    def test_inventory_carries_vendor_identity_and_model_sentinel_without_private_metadata(self):
        client, _calls = self.make()
        inventory = self.sections(client)["inventory"]()
        self.assertEqual(inventory["service"],
                         {"RedfishVersion": "1.6.0", "UUID": "31373034-3834-4530-3942-314643383945",
                          "Vendor": "FixtureOEM", "Product": "FixtureBMC"})
        self.assertEqual(inventory["system"]["Model"], bmc_dump_fixture.MODEL_SENTINEL)
        self.assertEqual(inventory["system"]["Manufacturer"], "FixtureOEM")
        self.assertEqual(inventory["chassis"]["Model"], "CSE-FIXTURE-825")
        self.assertEqual(inventory["manager"]["FirmwareVersion"], "4.61-fixture")
        # Boot override and the OEM block are not inventory fields.
        self.assertNotIn("Boot", inventory["system"])
        self.assertNotIn("Oem", inventory["system"])
        self.assertNotIn("degraded", inventory)
        body = json.dumps(inventory)
        self.assertIn(bmc_dump_fixture.MODEL_SENTINEL, body)
        self.assertNotIn(bmc_dump_fixture.PRIVATE_SENTINEL, body)
        self.assertNotIn(bmc_dump_fixture.FIXTURE_USER, body)
        self.assertNotIn(bmc_dump_fixture.FIXTURE_PASSWORD, body)

    def test_sections_normalize_sensor_units_and_match_their_origin_reads(self):
        client, calls = self.make()
        sections = self.sections(client)
        results = {name: read() for name, read in sections.items()}
        sensors = results["sensors"]
        by_name = {sensor["name"]: sensor for sensor in sensors}
        self.assertEqual((by_name["Inlet Temp"]["value"], by_name["Inlet Temp"]["unit"]), (24.5, "Cel"))
        self.assertEqual((by_name["CPU1 Temp"]["upper_critical"], by_name["CPU1 Temp"]["status"]), (85, "ok"))
        self.assertEqual(by_name["PCH Temp"]["status"], "warn")
        self.assertEqual((by_name["FAN1"]["value"], by_name["FAN1"]["unit"]), (4200, "RPM"))
        # A fan the BMC reports in percent keeps its unit rather than borrowing RPM.
        self.assertEqual(by_name["FAN3"]["unit"], "Percent")
        self.assertEqual(results["power"], {"state": "on", "source": "bmc"})
        self.assertEqual([event["severity"] for event in results["sel"]["events"]], ["warn", "ok"])
        # Every transport read is accounted for by exactly one section's origin, and the
        # inventory's reads are the shallow service root and first-member chain.
        origin_reads = [path for read in sections.values() for path in read.reads]
        self.assertEqual(origin_reads, calls)
        self.assertEqual(sections["inventory"].reads, [
            "/redfish/v1/", "/redfish/v1/Systems", "/redfish/v1/Systems/1",
            "/redfish/v1/Chassis", "/redfish/v1/Chassis/1", "/redfish/v1/Managers",
            "/redfish/v1/Managers/1"])
        # power, sensors and sel share one normalized telemetry read; its reads appear on
        # the section that ran first and the other two read nothing more.
        self.assertIn("/redfish/v1/Chassis/1/Thermal", sections["power"].reads)
        self.assertEqual((sections["sensors"].reads, sections["sel"].reads), ([], []))

    def test_discovery_is_shallower_than_a_dump_and_neither_reads_disallowed_resources(self):
        discovery_client, discovery_calls = self.make()
        result = discovery_client.probe()
        self.assertTrue(result["reachable"])
        self.assertEqual(sorted(set(discovery_calls)), sorted(discovery_calls))
        self.assertEqual(len(discovery_calls), 7)
        # Discovery stops at the first System, Chassis and Manager: no thermal readings,
        # no log entries, nothing outside the shallow capability chain.
        self.assertFalse(any("Thermal" in path or "LogServices" in path or "Sensors" in path
                             for path in discovery_calls))

        dump_client, dump_calls = self.make()
        for _name, read in dump_client.dump_sections():
            read()
        self.assertGreater(len(dump_calls), len(discovery_calls))
        for calls in (discovery_calls, dump_calls):
            for path in bmc_dump_fixture.NEVER_READ:
                self.assertNotIn(path, calls)
            self.assertFalse(any("VirtualMedia" in path or "AccountService" in path or
                                 "SessionService" in path or "NetworkProtocol" in path or
                                 "EthernetInterfaces" in path or "Bios" in path for path in calls))

    def test_media_paths_are_never_read_and_their_absence_changes_nothing(self):
        # The fixture's manager advertises virtual media; the dump never follows it.
        client, calls = self.make()
        baseline = {name: read() for name, read in self.sections(client).items()}
        self.assertFalse(any("VirtualMedia" in path for path in calls))
        self.assertNotIn("private.iso", json.dumps(baseline))

        # A generation with no media paths at all produces the same sections without errors.
        def strip_media(resources):
            for key in ("/redfish/v1/Managers/1/VirtualMedia", "/redfish/v1/Managers/1/VirtualMedia/CD"):
                del resources[key]
            del resources["/redfish/v1/Managers/1"]["VirtualMedia"]
        bare, bare_calls = self.make(mutate=strip_media)
        results = {name: read() for name, read in self.sections(bare).items()}
        self.assertEqual(results, baseline)
        self.assertFalse(any("VirtualMedia" in path for path in bare_calls))

    def test_missing_collection_degrades_but_safe_fields_remain_usable(self):
        def remove_entries(resources):
            del resources["/redfish/v1/Managers/1/LogServices/SEL/Entries"]
        client, _calls = self.make(mutate=remove_entries)
        results = {name: read() for name, read in self.sections(client).items()}
        # The SEL contributes nothing, but power, sensors and the whole inventory survive.
        self.assertEqual(results["sel"], {"events": []})
        self.assertEqual(results["power"], {"state": "on", "source": "bmc"})
        self.assertEqual(len(results["sensors"]), 6)
        self.assertEqual(results["inventory"]["system"]["Model"], bmc_dump_fixture.MODEL_SENTINEL)
        self.assertNotIn("degraded", results["inventory"])

        def remove_managers(resources):
            del resources["/redfish/v1/Managers"]
        bare, _bare_calls = self.make(mutate=remove_managers)
        sections = self.sections(bare)
        inventory = sections["inventory"]()
        self.assertIsNone(inventory["manager"])
        self.assertEqual(inventory["degraded"], {"manager": "http_error"})
        # The system and chassis inventory — the safe fields — are still there.
        self.assertEqual(inventory["system"]["Model"], bmc_dump_fixture.MODEL_SENTINEL)
        self.assertEqual(inventory["chassis"]["SerialNumber"], "CFIXTURE000001")
        for name, read in sections.items():
            if name != "inventory":
                read()  # no section raises for one missing collection

    def test_non_local_reference_is_never_read_and_safe_fields_remain_usable(self):
        def point_away(resources):
            resources["/redfish/v1/Systems"]["Members"][0]["@odata.id"] = \
                "https://bmc.fixture.invalid/redfish/v1/Systems/1"
        client, calls = self.make(mutate=point_away)
        results = {name: read() for name, read in self.sections(client).items()}
        # The reference outside the local tree is rejected before any transport use.
        self.assertFalse(any("bmc.fixture.invalid" in path for path in calls))
        inventory = results["inventory"]
        self.assertIsNone(inventory["system"])
        self.assertEqual(inventory["degraded"], {"system": "unsafe_link"})
        # Chassis and manager inventory, sensors and events — the safe fields — remain usable.
        self.assertEqual(inventory["chassis"]["Model"], "CSE-FIXTURE-825")
        self.assertEqual(inventory["manager"]["FirmwareVersion"], "4.61-fixture")
        self.assertEqual(len(results["sensors"]), 6)
        self.assertEqual(len(results["sel"]["events"]), 2)
        # Without the system resource the power state is honestly unknown.
        self.assertEqual(results["power"], {"state": "unknown", "source": "bmc"})
        self.assertNotIn(bmc_dump_fixture.PRIVATE_SENTINEL, json.dumps(results))

    def test_redirected_inventory_is_named_and_costs_only_that_branch(self):
        client, _calls = self.make(redirecting=("/redfish/v1/Systems",))
        inventory = self.sections(client)["inventory"]()
        self.assertIsNone(inventory["system"])
        self.assertEqual(inventory["degraded"], {"system": "redirected"})
        self.assertEqual(inventory["chassis"]["Model"], "CSE-FIXTURE-825")
        self.assertEqual(inventory["manager"]["FirmwareVersion"], "4.61-fixture")

    def test_dropped_sensor_field_keeps_the_sensor_and_everything_else_usable(self):
        def drop_field(resources):
            del resources["/redfish/v1/Chassis/1/Thermal"]["Temperatures"][1]["ReadingCelsius"]
        client, _calls = self.make(mutate=drop_field)
        results = {name: read() for name, read in self.sections(client).items()}
        cpu = next(sensor for sensor in results["sensors"] if sensor["name"] == "CPU1 Temp")
        self.assertIsNone(cpu["value"])
        self.assertEqual((cpu["unit"], cpu["status"], cpu["upper_critical"]), ("Cel", "ok", 85))
        others = [sensor for sensor in results["sensors"] if sensor["name"] != "CPU1 Temp"]
        self.assertTrue(all(sensor["value"] is not None for sensor in others))
        self.assertEqual(results["inventory"]["system"]["Model"], bmc_dump_fixture.MODEL_SENTINEL)

    def test_no_credentials_or_sensitive_sentinels_in_any_section_or_error(self):
        client, _calls = self.make()
        sections = self.sections(client)
        results = {}
        for name, read in sections.items():
            try:
                results[name] = read()
            except Exception as error:  # the dumper records only the kind, never the message
                results[name] = getattr(error, "kind", None) or type(error).__name__
        body = json.dumps(results)
        self.assertNotIn(bmc_dump_fixture.PRIVATE_SENTINEL, body)
        self.assertNotIn(bmc_dump_fixture.FIXTURE_USER, body)
        self.assertNotIn(bmc_dump_fixture.FIXTURE_PASSWORD, body)
        self.assertIn(bmc_dump_fixture.MODEL_SENTINEL, body)


if __name__ == "__main__":
    unittest.main()
