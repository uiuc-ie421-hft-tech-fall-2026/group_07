"""Read-only Redfish discovery with synthetic BMC resources."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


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
            "/redfish/v1/Systems/1": {"PowerState": "On"},
            "/redfish/v1/Chassis": {"Members": [{"@odata.id": "/redfish/v1/Chassis/1"}]},
            "/redfish/v1/Chassis/1": {"Sensors": {"@odata.id": "/redfish/v1/Chassis/1/Sensors"}},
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
                {"@odata.id": "/redfish/v1/Managers/1/LogServices/SEL"}]},
            "/redfish/v1/Managers/1/LogServices/SEL": {"Entries": {
                "@odata.id": "/redfish/v1/Managers/1/LogServices/SEL/Entries"}},
            "/redfish/v1/Managers/1/LogServices/SEL/Entries": {"Members": [
                {"@odata.id": "/redfish/v1/Managers/1/LogServices/SEL/Entries/1"}]},
            "/redfish/v1/Managers/1/LogServices/SEL/Entries/1": {"Id": "1",
                "Created": "2026-11-15T12:00:00Z", "Severity": "Warning", "Message": "Fan low"},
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
        self.assertEqual(snapshot["events"][0]["severity"], "warn")
        self.assertTrue(all(path.startswith("/redfish/v1/") for path in calls))

    def test_sensor_locator_keeps_generic_or_untrusted_context_generic(self):
        locate = probe.RedfishClient.sensor_locator
        self.assertEqual(locate({"PhysicalContext": "Memory"}), "Memory")
        self.assertEqual(locate({"PhysicalContext": "Memory", "RelatedItem": [
            {"@odata.id": "/redfish/v1/Systems/1/Memory/Slot1"}]}), "Memory")
        self.assertEqual(locate({"PhysicalContext": "Memory", "RelatedItem": [
            {"@odata.id": "https://other.example/redfish/v1/Systems/1/Memory/DIMM_A1"}]}), "Memory")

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


if __name__ == "__main__":
    unittest.main()
