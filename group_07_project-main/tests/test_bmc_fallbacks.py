"""BMC MCP server: Redfish and vendor fallbacks, and PCIe device metrics, against fake BMCs.

The fake Redfish service is a dict of resources served from memory (and, for one
test, over a real HTTP server, to exercise PATCH through web.Session). The fake
ipmitool is a function that answers per command or fails like an unreachable BMC.
"""

import contextlib
import http.server
import io
import json
from pathlib import Path
import ssl
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ROOT / "services/kvm-mcp"
sys.path.insert(0, str(SERVICE))

import certificate_metadata  # noqa: E402
import clock_inventory  # noqa: E402
import detect  # noqa: E402
import dell  # noqa: E402
import ipmi  # noqa: E402
from ipmi import IpmiError  # noqa: E402
import pcie  # noqa: E402
import supermicro  # noqa: E402
import redfish  # noqa: E402
import server  # noqa: E402
import service_inventory  # noqa: E402

import power_inventory  # noqa: E402
import storage_inventory  # noqa: E402
import threshold_inventory  # noqa: E402
import targets  # noqa: E402
import web  # noqa: E402

TARGET = {"host": "10.0.0.9", "user": "admin", "password": "secret", "verify_tls": False, "redfish": "auto",
          "min_fan_duty": 25}


def resources():
    """A small but complete Redfish tree: one system with a GPU and a NIC, one chassis, one manager."""
    return {
        "/redfish/v1/Systems": {"Members": [{"@odata.id": "/redfish/v1/Systems/1"}]},
        "/redfish/v1/Systems/1": {
            "@odata.id": "/redfish/v1/Systems/1", "PowerState": "On", "Manufacturer": "Contoso",
            "Model": "R9000", "SerialNumber": "SN1", "BiosVersion": "2.1", "Status": {"Health": "OK"},
            "IndicatorLED": "Off",
            "Boot": {"BootSourceOverrideTarget": "None", "BootSourceOverrideEnabled": "Disabled"},
            "Actions": {"#ComputerSystem.Reset": {
                "target": "/redfish/v1/Systems/1/Actions/ComputerSystem.Reset",
                "ResetType@Redfish.AllowableValues": ["On", "ForceOff", "GracefulShutdown", "ForceRestart"]}},
            "BootProgress": {"LastState": "OSBootStarted"},
            "PostCodes": {"Entries": [
                {"Sequence": 3, "Code": "0xB4", "Description": "USB device detection",
                 "Timestamp": "2026-12-19T08:00:03Z"},
                {"Sequence": 1, "Code": "0x32", "Description": "Memory initialization",
                 "Timestamp": "2026-12-19T08:00:01Z"},
                {"Sequence": 2, "Code": "0xB4", "Description": "USB device detection, first pass",
                 "Timestamp": "2026-12-19T08:00:02Z"}]},
            "PCIeDevices": [{"@odata.id": "/redfish/v1/Systems/1/PCIeDevices/gpu0"},
                            {"@odata.id": "/redfish/v1/Systems/1/PCIeDevices/nic0"}]},
        "/redfish/v1/Systems/1/PCIeDevices/gpu0": {
            "Id": "gpu0", "Name": "GPU 0", "DeviceType": "SingleFunction", "Manufacturer": "NVIDIA",
            "Model": "A100", "Status": {"State": "Enabled", "Health": "Warning"},
            "PCIeInterface": {"PCIeType": "Gen4", "MaxPCIeType": "Gen4", "LanesInUse": 16, "MaxLanes": 16},
            "Slot": {"SlotType": "FullLength", "Lanes": 16, "Location": {"PartLocation": {"ServiceLabel": "Slot 1"}}},
            "PCIeFunctions": {"@odata.id": "/redfish/v1/Systems/1/PCIeDevices/gpu0/PCIeFunctions"},
            "EnvironmentMetrics": {"@odata.id": "/redfish/v1/Systems/1/PCIeDevices/gpu0/EnvironmentMetrics"}},
        "/redfish/v1/Systems/1/PCIeDevices/gpu0/PCIeFunctions": {
            "Members": [{"@odata.id": "/redfish/v1/Systems/1/PCIeDevices/gpu0/PCIeFunctions/0"}]},
        "/redfish/v1/Systems/1/PCIeDevices/gpu0/PCIeFunctions/0": {
            "Id": "0", "DeviceClass": "DisplayController", "FunctionType": "Physical", "VendorId": "0x10DE",
            "DeviceId": "0x20B0", "Status": {"Health": "OK"}},
        "/redfish/v1/Systems/1/PCIeDevices/gpu0/EnvironmentMetrics": {
            "TemperatureCelsius": {"Reading": 71}, "PowerWatts": {"Reading": 250}},
        "/redfish/v1/Systems/1/PCIeDevices/nic0": {
            "Id": "nic0", "Name": "NIC 0", "Model": "X710", "Status": {"Health": "OK"},
            "PCIeInterface": {"PCIeType": "Gen3", "MaxPCIeType": "Gen4", "LanesInUse": 4, "MaxLanes": 8}},
        "/redfish/v1/Chassis": {"Members": [{"@odata.id": "/redfish/v1/Chassis/1"}]},
        "/redfish/v1/Chassis/1": {
            "@odata.id": "/redfish/v1/Chassis/1", "PhysicalSecurity": {"IntrusionSensor": "Normal"},
            "Thermal": {"@odata.id": "/redfish/v1/Chassis/1/Thermal"},
            "Power": {"@odata.id": "/redfish/v1/Chassis/1/Power"}},
        "/redfish/v1/Chassis/1/Thermal": {
            "Temperatures": [
                {"Name": "CPU1 Temp", "ReadingCelsius": 48, "PhysicalContext": "CPU", "Status": {"Health": "OK"},
                 "UpperThresholdCritical": 95},
                {"Name": "GPU0 Temp", "ReadingCelsius": 71, "PhysicalContext": "GPU", "Status": {"Health": "OK"}},
                {"Name": "Slot 3 Temp", "ReadingCelsius": 88, "Status": {"Health": "Critical"},
                 "RelatedItem": [{"@odata.id": "/redfish/v1/Chassis/1/PCIeSlots"}]}],
            "Fans": [{"Name": "FAN1", "Reading": 5400, "ReadingUnits": "RPM", "Status": {"Health": "OK"}}]},
        "/redfish/v1/Chassis/1/Power": {
            "@odata.id": "/redfish/v1/Chassis/1/Power",
            "Voltages": [{"Name": "12V", "ReadingVolts": 12.1, "Status": {"Health": "OK"}}],
            "PowerControl": [{"Name": "System Power", "PowerConsumedWatts": 610, "PowerCapacityWatts": 1200,
                              "PowerMetrics": {"IntervalInMin": 15, "MinConsumedWatts": 0,
                                               "MaxConsumedWatts": 810, "AverageConsumedWatts": 540}}],
            "PowerSupplies": [
                {"MemberId": "ps0", "Name": "PSU 1", "PowerSupplyType": "AC", "LineInputVoltageType": "ACMidLine",
                 "LineInputVoltage": 208, "PowerInputWatts": 640, "PowerOutputWatts": 600,
                 "FirmwareVersion": "1.2", "Model": "PWS-1K", "Status": {"Health": "OK", "State": "Enabled"}},
                {"MemberId": "ps1", "Name": "PSU 2", "PowerSupplyType": "AC",
                 "PowerOutputWatts": 0,
                 "Status": {"Health": "Critical", "State": "StandbyOffline"}}]},
        "/redfish/v1/Managers": {"Members": [{"@odata.id": "/redfish/v1/Managers/1"}]},
        "/redfish/v1/Managers/1": {
            "@odata.id": "/redfish/v1/Managers/1",
            "FirmwareVersion": "5.10", "Manufacturer": "Contoso", "Model": "BMC9",
            "DateTime": "2026-11-21T09:30:00", "DateTimeOffset": "+00:00",
            "Syslog": {"Enabled": True, "Servers": [
                {"Index": 1, "Enabled": True, "Address": "192.0.2.20", "Port": 514,
                 "Protocol": "UDP", "Password": "fixture-secret"}]},
            "NetworkProtocol": {"@odata.id": "/redfish/v1/Managers/1/NetworkProtocol"},
            "LogServices": {"@odata.id": "/redfish/v1/Managers/1/LogServices"}},
        "/redfish/v1/Managers/1/NetworkProtocol": {
            "@odata.id": "/redfish/v1/Managers/1/NetworkProtocol",
            "NTP": {"ProtocolEnabled": True, "NTPServers": ["192.0.2.5"]},
            "HTTP": {"ProtocolEnabled": False, "Port": 80},
            "HTTPS": {"ProtocolEnabled": True, "Port": 443},
            "SSH": {"ProtocolEnabled": True, "Port": 22},
            "KVMIP": {"ProtocolEnabled": True, "Port": 5900},
            "VirtualMedia": {"ProtocolEnabled": False, "Port": 623},
            "WSMAN": {"ProtocolEnabled": True, "Port": 5985},
            "SNMP": {"ProtocolEnabled": False, "Port": 161},
            "DynamicDNS": {},
            "SessionTimeout": 1800},
        "/redfish/v1/AccountService": {
            "@odata.id": "/redfish/v1/AccountService",
            "LDAP": {"ServiceEnabled": True,
                     "ServiceAddresses": ["ldaps://directory.example", "ldaps://backup.example"],
                     "Authentication": {"Username": "cn=bind,dc=example", "Password": "fixture-secret"}},
            "ExampleVendorSSO": {"ServiceEnabled": True, "SharedSecret": "fixture-secret"},
            "IPAccessRules": [
                {"Order": 2, "Action": "Deny", "AddressFamily": "IPv4"},
                {"Order": 1, "Action": "Allow", "AddressFamily": "IPv4"}]},
        "/redfish/v1/Managers/1/LogServices": {"Members": [{"@odata.id": "/redfish/v1/Managers/1/LogServices/SEL"}]},
        "/redfish/v1/Managers/1/LogServices/SEL": {
            "Entries": {"@odata.id": "/redfish/v1/Managers/1/LogServices/SEL/Entries"}},
        "/redfish/v1/Managers/1/LogServices/SEL/Entries": {
            "Members@odata.count": 2,
            "Members": [
                {"Id": "1", "Created": "2026-11-20T08:00:01+00:00", "SensorType": "Power Supply",
                 "Message": "PSU 1 restored", "Severity": "OK"},
                {"Id": "2", "Created": "2026-11-21T09:30:00+00:00", "SensorType": "Critical Interrupt",
                 "Message": "PCI SERR on bus 3B", "Severity": "Critical"}]},
    }


class FakeSession:
    """Stands in for web.Session: serves resources and records every write."""

    def __init__(self, tree=None, status=None):
        self.tree = tree if tree is not None else resources()
        self.status = status
        self.writes = []
        self.gets = []

    def request(self, path, data=None, headers=None, timeout=None, method=None):
        if self.status:
            return self.status, {}, b""
        if data is not None:
            self.writes.append((method or "POST", path, json.loads(data)))
            return 204, {}, b""
        self.gets.append(path)
        if path not in self.tree:
            return 404, {}, b'{"error": {"message": "not found"}}'
        return 200, {}, json.dumps(self.tree[path]).encode()


def client(tree=None, **kwargs):
    return redfish.RedfishClient(TARGET, session=FakeSession(tree, **kwargs), base="https://10.0.0.9")


def second_vendor_resources(media=True, malformed_member=False):
    """A sanitized Dell-like Redfish fixture: one system, one manager, one SEL event and no ATEN endpoint."""
    tree = resources()
    system = tree["/redfish/v1/Systems/1"]
    system.update({"Manufacturer": "Dell Inc.", "Model": "PowerEdge R730xd", "SerialNumber": "SANITIZED-TAG",
                   "PartNumber": "0TEST", "BiosVersion": "2.15.0"})
    manager = tree["/redfish/v1/Managers/1"]
    manager.update({"FirmwareVersion": "2.86.86.86", "Manufacturer": "Dell Inc.", "Model": "iDRAC8"})
    entries = tree["/redfish/v1/Managers/1/LogServices/SEL/Entries"]
    entries["Members"] = entries["Members"][:1]
    entries["Members@odata.count"] = 1
    if media:
        collection = "/redfish/v1/Managers/1/VirtualMedia"
        member = collection + "/CD"
        manager["VirtualMedia"] = {"@odata.id": collection}
        tree[collection] = {"Members": [{"@odata.id": member}]}
        tree[member] = "malformed-member" if malformed_member else {
            "@odata.id": member, "Id": "CD", "Name": "Virtual CD", "MediaTypes": ["CD", "DVD"],
            "Image": None, "Inserted": False, "ConnectedVia": "NotConnected", "WriteProtected": True}
    return tree


def done(stdout="", returncode=0, stderr=""):
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


class FakeIpmitool:
    """A runner for ipmi.Ipmitool: answers by command, or fails every call like a dead BMC."""

    def __init__(self, answers=None, stderr=None):
        self.answers = answers or {}
        self.stderr = stderr
        self.calls = []

    def __call__(self, argv, env, timeout, stdin):
        command = argv[argv.index("2") + 1:] if "-R" in argv else argv
        command = command[2:] if command[:1] == ["-C"] else command
        self.calls.append(command)
        if self.stderr:
            return done(returncode=1, stderr=self.stderr)
        for prefix, answer in self.answers.items():
            if " ".join(command).startswith(prefix):
                return answer if isinstance(answer, SimpleNamespace) else done(answer)
        return done(returncode=1, stderr="Invalid command")


UNREACHABLE = "Error: Unable to establish IPMI v2 / RMCP+ session\nNo response from remote controller"
TIMEOUT_ERROR = IpmiError("the BMC did not answer in time", "timeout")


class ClassifyTests(unittest.TestCase):
    def test_dell_with_ipmi_gets_the_dell_driver(self):
        result = detect.classify({"ipmi": {"ipmi_supported": True}, "redfish": None,
                                  "identity": {"bmc": {"manufacturer_id": 674}, "fru": {}}})
        self.assertEqual(result["family"], "dell")

    def test_redfish_without_ipmi_gets_the_redfish_driver(self):
        result = detect.classify({"ipmi": None, "redfish": {"version": "1.11.0", "vendor": "HPE", "oem": ["Hpe"]}})
        self.assertEqual((result["family"], result["confidence"]), ("redfish", "medium"))

    def test_nothing_answering_gets_no_driver(self):
        self.assertIsNone(detect.classify({"ipmi": None, "redfish": None})["family"])

    def test_redfish_is_probed_when_the_web_ui_is_off(self):
        probed = []
        probes = {"rmcp_ping": lambda host, port: None, "channel_auth": lambda host, port: None,
                  "web": lambda *a: self.fail("web probed with web=off"),
                  "redfish": lambda host, verify, base=None: probed.append(base) or {"version": "1.6.0", "oem": []}}
        result = detect.detect({**TARGET, "web": "off"}, probes=probes)
        self.assertEqual(probed, ["auto"])
        self.assertEqual(result["driver"], "redfish")

    def test_redfish_off_skips_the_probe_and_the_client(self):
        probes = {"rmcp_ping": lambda host, port: {"ipmi_supported": True}, "channel_auth": lambda host, port: None,
                  "web": lambda *a: None, "redfish": lambda *a, **k: self.fail("Redfish probed with redfish=off")}
        detected = detect.detect({**TARGET, "redfish": "off", "user": ""}, probes=probes)
        driver = detect.make_driver({**TARGET, "redfish": "off", "driver": "auto"}, detected)
        self.assertIsNone(driver.redfish)

    def test_make_driver_keeps_a_redfish_client_beside_ipmi(self):
        detected = {"driver": "dell", "redfish": {"version": "1.6.0"}, "identity": {}}
        driver = detect.make_driver({**TARGET, "driver": "auto"}, detected)
        self.assertIsInstance(driver, dell.DellDriver)
        self.assertIsInstance(driver.redfish, redfish.RedfishClient)

    def test_target_options(self):
        config = targets.make_target("lab", {"host": "10.0.0.9", "driver": "redfish", "user": "admin",
                                             "password": "a-redfish-password-longer-than-20",
                                             "redfish": "https://10.0.0.9:8443/"})
        self.assertEqual((config["driver"], config["redfish"]), ("redfish", "https://10.0.0.9:8443"))
        with self.assertRaises(targets.ConfigError):
            targets.make_target("lab", {"host": "10.0.0.9", "redfish": "javascript:alert(1)"})
        with self.assertRaises(targets.ConfigError):
            targets.make_target("lab", {"host": "10.0.0.9", "user": "admin",
                                        "password": "a-redfish-password-longer-than-20"})


class RedfishDriverTests(unittest.TestCase):
    def setUp(self):
        self.client = client()
        self.driver = redfish.RedfishDriver(TARGET, client=self.client)

    def test_service_inventory_keeps_each_service_independent(self):
        result = self.driver.service_inventory()
        services = result["services"]
        self.assertEqual((services["http"]["enabled"], services["http"]["port"]), (False, 80))
        self.assertEqual((services["https"]["enabled"], services["https"]["port"]), (True, 443))
        self.assertEqual((services["snmp"]["enabled"], services["snmp"]["port"]), (False, 161))
        self.assertEqual(services["ikvm"]["port"], 5900)
        self.assertEqual((result["session"]["web_timeout_seconds"], result["session"]["source"]),
                         (1800, "NetworkProtocol.SessionTimeout"))
        self.assertNotIn("community", json.dumps(result).lower())

    def test_absent_network_protocol_is_unsupported_not_empty_inventory(self):
        tree = resources()
        del tree["/redfish/v1/Managers/1/NetworkProtocol"]
        with self.assertRaises(IpmiError) as caught:
            redfish.RedfishDriver(TARGET, client=client(tree)).service_inventory()
        self.assertEqual(caught.exception.kind, "unsupported")

    def test_unknown_console_enums_grant_no_permissions(self):
        result = service_inventory.normalize(
            None, console={"MouseMode": "hyperbolic", "AttachMode": "surprise"})
        console = result["console"]
        self.assertEqual((console["mouse_mode"], console["mouse_mode_qualification"]), (None, "unknown_enum"))
        self.assertEqual((console["attach_mode"], console["attach_mode_qualification"]), (None, "unknown_enum"))
        self.assertFalse(console["permits_input"])
        self.assertFalse(console["permits_media_attach"])
        known = service_inventory.normalize(None, console={"MouseMode": "Absolute", "AttachMode": "attach"})["console"]
        self.assertEqual((known["mouse_mode"], known["attach_mode"]), ("absolute", "attach"))
        absent = service_inventory.normalize(None)["console"]
        self.assertEqual((absent["present"], absent["mouse_mode_qualification"]), (False, "absent"))

    def test_threshold_inventory_preserves_zero_and_missing_separately(self):
        result = self.driver.threshold_inventory()
        records = {(r["sensor_name"], r["kind"]): r for r in result["records"]}
        cpu_critical = records[("CPU1 Temp", "upper_critical")]
        self.assertEqual((cpu_critical["present"], cpu_critical["value"], cpu_critical["unit"]),
                         (True, 95, "degrees C"))
        fan_lower = records[("FAN1", "lower_critical")]
        self.assertEqual((fan_lower["present"], fan_lower["value"]), (False, None))
        self.assertIsNot(fan_lower["value"], 0)
        self.assertEqual(result["sources"], ["Chassis/Thermal+Power"])

    def test_zero_threshold_stays_numeric_and_carries_unit_time_and_measured(self):
        result = threshold_inventory.normalize(
            thermal={"Temperatures": [{
                "Name": "Inlet", "MemberId": "t0", "ReadingCelsius": 24,
                "UpperThresholdCritical": 0, "ReadingTime": "2026-11-21T09:30:00+00:00"}]},
        )
        record = next(r for r in result["records"] if r["kind"] == "upper_critical")
        self.assertEqual((record["present"], record["value"]), (True, 0))
        self.assertEqual((record["unit"], record["firmware_time"], record["measured_value"]),
                         ("degrees C", "2026-11-21T09:30:00+00:00", 24))
        self.assertEqual(result["zero_count"], 1)
        missing = threshold_inventory.normalize(thermal={"Temperatures": [{"Name": "Inlet"}]})
        upper = next(r for r in missing["records"] if r["kind"] == "upper_critical")
        self.assertEqual((upper["present"], upper["value"]), (False, None))
        self.assertEqual(missing["zero_count"], 0)

    def test_newer_sensor_collection_thresholds_use_sensor_ids(self):
        tree = resources()
        tree["/redfish/v1/Chassis/1"]["Sensors"] = {"@odata.id": "/redfish/v1/Chassis/1/Sensors"}
        tree["/redfish/v1/Chassis/1/Sensors"] = {"Members": [{"@odata.id": "/redfish/v1/Chassis/1/Sensors/Inlet"}]}
        tree["/redfish/v1/Chassis/1/Sensors/Inlet"] = {
            "Id": "Inlet", "Name": "Inlet Temp", "ReadingType": "Temperature", "Reading": 24,
            "ReadingUnits": "Cel", "Thresholds": {"UpperCritical": {"Reading": 45}}}
        result = redfish.RedfishDriver(TARGET, client=client(tree)).threshold_inventory()
        record = next(r for r in result["records"] if r["kind"] == "upper_critical")
        self.assertEqual((record["sensor_id"], record["value"], record["unit"]), ("Inlet", 45, "Cel"))
        self.assertEqual(result["sources"], ["/redfish/v1/Chassis/1/Sensors"])

    def test_sensor_collections_keep_chassis_identity_for_matching_sensor_ids(self):
        tree = resources()
        tree["/redfish/v1/Chassis/1"]["Sensors"] = {"@odata.id": "/redfish/v1/Chassis/1/Sensors"}
        tree["/redfish/v1/Chassis/1/Sensors"] = {"Members": [{"@odata.id": "/redfish/v1/Chassis/1/Sensors/Inlet"}]}
        tree["/redfish/v1/Chassis/1/Sensors/Inlet"] = {
            "Id": "Inlet", "Name": "Inlet Temp", "Reading": 24,
            "Thresholds": {"UpperCritical": {"Reading": 45}}}
        tree["/redfish/v1/Chassis"]["Members"].append({"@odata.id": "/redfish/v1/Chassis/2"})
        tree["/redfish/v1/Chassis/2"] = {
            "@odata.id": "/redfish/v1/Chassis/2",
            "Sensors": {"@odata.id": "/redfish/v1/Chassis/2/Sensors"}}
        tree["/redfish/v1/Chassis/2/Sensors"] = {"Members": [{"@odata.id": "/redfish/v1/Chassis/2/Sensors/Inlet"}]}
        tree["/redfish/v1/Chassis/2/Sensors/Inlet"] = {
            "Id": "Inlet", "Name": "Inlet Temp", "Reading": 25,
            "Thresholds": {"UpperCritical": {"Reading": 46}}}
        result = redfish.RedfishDriver(TARGET, client=client(tree)).threshold_inventory()
        records = [r for r in result["records"] if r["sensor_id"] == "Inlet" and r["kind"] == "upper_critical"]
        self.assertEqual(len(records), 2)
        self.assertEqual({r["source"] for r in records}, {
            "/redfish/v1/Chassis/1/Sensors/Thresholds", "/redfish/v1/Chassis/2/Sensors/Thresholds"})
        self.assertEqual({r["value"] for r in records}, {45, 46})
        self.assertEqual(result["sources"], ["/redfish/v1/Chassis/1/Sensors", "/redfish/v1/Chassis/2/Sensors"])

    def test_sensorless_board_reports_thresholds_unsupported(self):
        tree = resources()
        del tree["/redfish/v1/Chassis/1"]["Thermal"]
        del tree["/redfish/v1/Chassis/1"]["Power"]
        with self.assertRaises(IpmiError) as caught:
            redfish.RedfishDriver(TARGET, client=client(tree)).threshold_inventory()
        self.assertEqual(caught.exception.kind, "unsupported")

    def test_thresholds_from_multiple_legacy_chassis_are_all_kept(self):
        tree = resources()
        tree["/redfish/v1/Chassis"]["Members"].append({"@odata.id": "/redfish/v1/Chassis/2"})
        tree["/redfish/v1/Chassis/2"] = {
            "@odata.id": "/redfish/v1/Chassis/2",
            "Thermal": {"@odata.id": "/redfish/v1/Chassis/2/Thermal"}}
        tree["/redfish/v1/Chassis/2/Thermal"] = {
            "Temperatures": [{"Name": "CPU2 Temp", "ReadingCelsius": 51, "UpperThresholdCritical": 90}]}
        result = redfish.RedfishDriver(TARGET, client=client(tree)).threshold_inventory()
        names = {r["sensor_name"] for r in result["records"]}
        self.assertIn("CPU1 Temp", names)
        self.assertIn("CPU2 Temp", names)
        cpu2 = next(r for r in result["records"] if r["sensor_name"] == "CPU2 Temp")
        cpu1 = next(r for r in result["records"] if r["sensor_name"] == "CPU1 Temp")
        self.assertTrue(cpu2["source"].startswith("/redfish/v1/Chassis/2/"))
        self.assertTrue(cpu1["source"].startswith("/redfish/v1/Chassis/1/"))

    def test_unreadable_sensor_collection_falls_back_to_legacy(self):
        tree = resources()
        tree["/redfish/v1/Chassis/1"]["Sensors"] = {"@odata.id": "/redfish/v1/Chassis/1/Sensors"}
        tree["/redfish/v1/Chassis/1/Sensors"] = {"Members": [{"@odata.id": "/redfish/v1/Chassis/1/Sensors/Gone"}]}
        # /redfish/v1/Chassis/1/Sensors/Gone is absent from the tree: the member read 404s.
        result = redfish.RedfishDriver(TARGET, client=client(tree)).threshold_inventory()
        names = {r["sensor_name"] for r in result["records"]}
        self.assertIn("CPU1 Temp", names)

    def test_unreadable_surface_without_any_legacy_is_unsupported(self):
        tree = resources()
        del tree["/redfish/v1/Chassis/1"]["Thermal"]
        del tree["/redfish/v1/Chassis/1"]["Power"]
        tree["/redfish/v1/Chassis/1"]["Sensors"] = {"@odata.id": "/redfish/v1/Chassis/1/Sensors"}
        tree["/redfish/v1/Chassis/1/Sensors"] = {"Members": [{"@odata.id": "/redfish/v1/Chassis/1/Sensors/Gone"}]}
        with self.assertRaises(IpmiError) as caught:
            redfish.RedfishDriver(TARGET, client=client(tree)).threshold_inventory()
        self.assertEqual(caught.exception.kind, "unsupported")

    def test_invalid_legacy_entries_do_not_invent_phantom_sensors(self):
        result = threshold_inventory.normalize(
            thermal={"Temperatures": [None, "junk", {"Name": "Real", "UpperThresholdCritical": 80}]})
        names = {r["sensor_name"] for r in result["records"]}
        self.assertEqual(names, {"Real"})
        self.assertEqual(len(result["records"]), 6)

    @staticmethod
    def _storage_tree():
        tree = resources()
        tree["/redfish/v1/Systems/1"]["Storage"] = {"@odata.id": "/redfish/v1/Systems/1/Storage"}
        tree["/redfish/v1/Systems/1/Storage"] = {
            "Members": [{"@odata.id": "/redfish/v1/Systems/1/Storage/RAID0"}]}
        tree["/redfish/v1/Systems/1/Storage/RAID0"] = {
            "@odata.id": "/redfish/v1/Systems/1/Storage/RAID0",
            "Id": "RAID0", "Name": "RAID Controller",
            "Status": {"Health": "OK", "State": "Enabled"},
            "StorageControllers": [{
                "Id": "sc0", "Name": "Embedded RAID", "SpeedGbps": 12,
                "FirmwareVersion": "1.0", "Status": {"Health": "OK", "State": "Enabled"},
                "Identifiers": [{"DurableName": "ctl-fixture"}]}],
            "Volumes": [
                {"Id": "v0", "Name": "System volume", "RAIDType": "RAID1", "CapacityBytes": 0,
                 "Status": {"Health": "OK", "State": "Enabled"}},
                {"Id": "v1", "Name": "Data volume", "RAIDType": "RAID10",
                 "Status": {"Health": "Warning", "State": "Enabled"}}],
            "Drives": [
                {"Id": "d0", "Name": "Bay 0", "CapacityBytes": 960000000000, "Protocol": "SAS",
                 "MediaType": "SSD", "Status": {"Health": "OK", "State": "Enabled"}},
                {"Id": "d1", "Name": "Bay 1", "CapacityBytes": 960000000000, "Protocol": "SAS",
                 "MediaType": "SSD", "Status": {"Health": "Critical", "State": "StandbyOffline"}}],
        }
        return tree

    def test_storage_inventory_distinguishes_zero_missing_and_inactive(self):
        result = redfish.RedfishDriver(TARGET, client=client(self._storage_tree())).storage_inventory()
        self.assertEqual((result["controller_count"], result["volume_count"], result["drive_count"]), (1, 2, 2))
        zero_volume = next(v for v in result["volumes"] if v["volume_id"] == "v0")
        self.assertEqual((zero_volume["capacity_bytes"], zero_volume["capacity_known"]), (0, True))
        unknown_volume = next(v for v in result["volumes"] if v["volume_id"] == "v1")
        self.assertEqual((unknown_volume["capacity_bytes"], unknown_volume["capacity_known"]), (None, False))
        inactive = next(d for d in result["drives"] if d["drive_id"] == "d1")
        self.assertEqual((inactive["active"], inactive["state"], inactive["present"]), (False, "StandbyOffline", True))
        active = next(d for d in result["drives"] if d["drive_id"] == "d0")
        self.assertEqual((active["active"], active["capacity_bytes"]), (True, 960000000000))
        self.assertEqual(result["inactive_drive_count"], 1)
        controller = result["controllers"][0]
        self.assertEqual((controller["controller_id"], controller["speed_gbps"]), ("sc0", 12))

    def test_empty_storage_collection_is_empty_inventory_not_missing(self):
        tree = resources()
        tree["/redfish/v1/Systems/1"]["Storage"] = {"@odata.id": "/redfish/v1/Systems/1/Storage"}
        tree["/redfish/v1/Systems/1/Storage"] = {"Members": []}
        result = redfish.RedfishDriver(TARGET, client=client(tree)).storage_inventory()
        self.assertEqual((result["controller_count"], result["drive_count"]), (0, 0))

    def test_missing_storage_surface_is_unsupported(self):
        with self.assertRaises(IpmiError) as caught:
            self.driver.storage_inventory()
        self.assertEqual(caught.exception.kind, "unsupported")

    def test_unreadable_storage_collection_is_unavailable_not_empty(self):
        tree = resources()
        tree["/redfish/v1/Systems/1"]["Storage"] = {"@odata.id": "/redfish/v1/Systems/1/Storage"}
        with self.assertRaises(IpmiError) as caught:
            redfish.RedfishDriver(TARGET, client=client(tree)).storage_inventory()
        self.assertEqual(caught.exception.kind, "unavailable")

    def test_linked_controllers_volumes_and_drives_are_resolved(self):
        tree = resources()
        tree["/redfish/v1/Systems/1"]["Storage"] = {"@odata.id": "/redfish/v1/Systems/1/Storage"}
        tree["/redfish/v1/Systems/1/Storage"] = {
            "Members": [{"@odata.id": "/redfish/v1/Systems/1/Storage/RAID0"}]}
        tree["/redfish/v1/Systems/1/Storage/RAID0"] = {
            "@odata.id": "/redfish/v1/Systems/1/Storage/RAID0",
            "Id": "RAID0", "Name": "RAID Controller",
            "Controllers": {"@odata.id": "/redfish/v1/Systems/1/Storage/RAID0/Controllers"},
            "Volumes": {"@odata.id": "/redfish/v1/Systems/1/Storage/RAID0/Volumes"},
            "Drives": [{"@odata.id": "/redfish/v1/Systems/1/Storage/RAID0/Drives/d0"},
                       {"@odata.id": "/redfish/v1/Systems/1/Storage/RAID0/Drives/d1"}],
        }
        tree["/redfish/v1/Systems/1/Storage/RAID0/Controllers"] = {
            "Members": [{"@odata.id": "/redfish/v1/Systems/1/Storage/RAID0/Controllers/c0"}]}
        tree["/redfish/v1/Systems/1/Storage/RAID0/Controllers/c0"] = {
            "Id": "c0", "Name": "Linked RAID", "SpeedGbps": 12,
            "Status": {"Health": "OK", "State": "Enabled"}}
        tree["/redfish/v1/Systems/1/Storage/RAID0/Volumes"] = {
            "Members": [{"@odata.id": "/redfish/v1/Systems/1/Storage/RAID0/Volumes/v0"}]}
        tree["/redfish/v1/Systems/1/Storage/RAID0/Volumes/v0"] = {
            "Id": "v0", "Name": "Linked volume", "RAIDType": "RAID1", "CapacityBytes": 100,
            "Status": {"Health": "OK", "State": "Enabled"}}
        tree["/redfish/v1/Systems/1/Storage/RAID0/Drives/d0"] = {
            "Id": "d0", "Name": "Bay 0", "CapacityBytes": 100, "Status": {"Health": "OK", "State": "Enabled"}}
        tree["/redfish/v1/Systems/1/Storage/RAID0/Drives/d1"] = {
            "Id": "d1", "Name": "Bay 1", "CapacityBytes": 100,
            "Status": {"Health": "Critical", "State": "StandbyOffline"}}
        result = redfish.RedfishDriver(TARGET, client=client(tree)).storage_inventory()
        self.assertEqual((result["controller_count"], result["volume_count"], result["drive_count"]), (1, 1, 2))
        controller = result["controllers"][0]
        self.assertEqual((controller["controller_id"], controller["name"]), ("c0", "Linked RAID"))
        self.assertEqual(result["volumes"][0]["volume_id"], "v0")
        inactive = next(d for d in result["drives"] if d["drive_id"] == "d1")
        self.assertEqual(inactive["active"], False)
        self.assertEqual(result["inactive_drive_count"], 1)

    def test_advertised_but_unreadable_storage_members_are_unavailable_not_empty(self):
        tree = resources()
        tree["/redfish/v1/Systems/1"]["Storage"] = {"@odata.id": "/redfish/v1/Systems/1/Storage"}
        tree["/redfish/v1/Systems/1/Storage"] = {
            "Members": [{"@odata.id": "/redfish/v1/Systems/1/Storage/Gone"}]}
        with self.assertRaises(IpmiError):
            redfish.RedfishDriver(TARGET, client=client(tree)).storage_inventory()

    def test_unreadable_linked_controller_collection_is_unavailable_not_counted(self):
        tree = resources()
        tree["/redfish/v1/Systems/1"]["Storage"] = {"@odata.id": "/redfish/v1/Systems/1/Storage"}
        tree["/redfish/v1/Systems/1/Storage"] = {
            "Members": [{"@odata.id": "/redfish/v1/Systems/1/Storage/RAID0"}]}
        tree["/redfish/v1/Systems/1/Storage/RAID0"] = {
            "@odata.id": "/redfish/v1/Systems/1/Storage/RAID0",
            "Id": "RAID0", "Name": "RAID Controller",
            "Controllers": {"@odata.id": "/redfish/v1/Systems/1/Storage/RAID0/Controllers"}}
        with self.assertRaises(IpmiError) as caught:
            redfish.RedfishDriver(TARGET, client=client(tree)).storage_inventory()
        self.assertEqual(caught.exception.kind, "unavailable")

    def test_paginated_controller_collection_is_fully_read(self):
        tree = resources()
        tree["/redfish/v1/Systems/1"]["Storage"] = {"@odata.id": "/redfish/v1/Systems/1/Storage"}
        tree["/redfish/v1/Systems/1/Storage"] = {
            "Members": [{"@odata.id": "/redfish/v1/Systems/1/Storage/RAID0"}]}
        tree["/redfish/v1/Systems/1/Storage/RAID0"] = {
            "@odata.id": "/redfish/v1/Systems/1/Storage/RAID0",
            "Id": "RAID0", "Name": "RAID Controller",
            "Controllers": {"@odata.id": "/redfish/v1/Systems/1/Storage/RAID0/Controllers"}}
        tree["/redfish/v1/Systems/1/Storage/RAID0/Controllers"] = {
            "Members": [{"@odata.id": "/redfish/v1/Systems/1/Storage/RAID0/Controllers/c0"}],
            "Members@odata.nextLink": "/redfish/v1/Systems/1/Storage/RAID0/Controllers?page=2"}
        tree["/redfish/v1/Systems/1/Storage/RAID0/Controllers?page=2"] = {
            "Members": [{"@odata.id": "/redfish/v1/Systems/1/Storage/RAID0/Controllers/c1"}]}
        tree["/redfish/v1/Systems/1/Storage/RAID0/Controllers/c0"] = {
            "Id": "c0", "Name": "First", "Status": {"Health": "OK", "State": "Enabled"}}
        tree["/redfish/v1/Systems/1/Storage/RAID0/Controllers/c1"] = {
            "Id": "c1", "Name": "Second", "Status": {"Health": "OK", "State": "Enabled"}}
        result = redfish.RedfishDriver(TARGET, client=client(tree)).storage_inventory()
        self.assertEqual(result["controller_count"], 2)
        self.assertEqual({c["controller_id"] for c in result["controllers"]}, {"c0", "c1"})

    def test_unreadable_drive_links_are_counted_not_dropped(self):
        tree = resources()
        tree["/redfish/v1/Systems/1"]["Storage"] = {"@odata.id": "/redfish/v1/Systems/1/Storage"}
        tree["/redfish/v1/Systems/1/Storage"] = {
            "Members": [{"@odata.id": "/redfish/v1/Systems/1/Storage/RAID0"}]}
        tree["/redfish/v1/Systems/1/Storage/RAID0"] = {
            "@odata.id": "/redfish/v1/Systems/1/Storage/RAID0",
            "Id": "RAID0", "Name": "RAID Controller",
            "Drives": [{"@odata.id": "/redfish/v1/Systems/1/Storage/RAID0/Drives/d0"},
                       {"@odata.id": "/redfish/v1/Systems/1/Storage/RAID0/Drives/gone"}]}
        tree["/redfish/v1/Systems/1/Storage/RAID0/Drives/d0"] = {
            "Id": "d0", "Name": "Bay 0", "Status": {"Health": "OK", "State": "Enabled"}}
        result = redfish.RedfishDriver(TARGET, client=client(tree)).storage_inventory()
        self.assertEqual(result["drive_count"], 1)
        self.assertEqual(result["unresolved_drive_count"], 1)

    def test_non_local_storage_links_are_never_fetched(self):
        tree = resources()
        tree["/redfish/v1/Systems/1"]["Storage"] = {"@odata.id": "evil.example/bmc"}
        session_client = client(tree)
        result = None
        with self.assertRaises(IpmiError):
            redfish.RedfishDriver(TARGET, client=session_client).storage_inventory()
        self.assertFalse(any("evil.example" in path for path in session_client.session.gets))

    def test_collection_with_only_rejected_references_is_not_an_empty_inventory(self):
        tree = resources()
        tree["/redfish/v1/Systems/1"]["Storage"] = {"@odata.id": "/redfish/v1/Systems/1/Storage"}
        tree["/redfish/v1/Systems/1/Storage"] = {
            "Members": [{"@odata.id": "evil.example/bmc"}]}
        with self.assertRaises(IpmiError):
            redfish.RedfishDriver(TARGET, client=client(tree)).storage_inventory()

    def test_power_inventory_distinguishes_zero_missing_and_inactive(self):
        result = self.driver.power_inventory()
        self.assertEqual((result["supply_count"], result["inactive_supply_count"]), (2, 1))
        ps0 = next(s for s in result["supplies"] if s["supply_id"] == "ps0")
        self.assertEqual((ps0["input_watts"], ps0["line_input_volts"], ps0["active"]), (640, 208, True))
        ps1 = next(s for s in result["supplies"] if s["supply_id"] == "ps1")
        self.assertEqual((ps1["active"], ps1["state"]), (False, "StandbyOffline"))
        # A published zero output stays numeric zero.
        self.assertEqual((ps1["output_watts"], ps1["output_known"]), (0, True))
        # Input watts and line voltage were never published for ps1: unknown, not zero.
        self.assertEqual((ps1["input_watts"], ps1["input_known"]), (None, False))
        self.assertEqual((ps1["line_input_volts"], ps1["line_input_known"]), (None, False))
        control = result["consumption"][0]
        self.assertEqual((control["consumed_watts"], control["min_watts"], control["interval_minutes"]),
                         (610, 0, 15))
        self.assertTrue(control["history_known"])

    def test_absent_psu_bays_are_not_supplies_and_capacity_is_not_output(self):
        tree = resources()
        power = tree["/redfish/v1/Chassis/1/Power"]
        # A bay reporting only a rated capacity publishes no measured output.
        power["PowerSupplies"][0] = {"MemberId": "ps0", "Name": "PSU 1", "PowerCapacityWatts": 920,
                                     "LastPowerOutputWatts": 32768,
                                     "Status": {"Health": "OK", "State": "Enabled"}}
        power["PowerSupplies"].append({"MemberId": "ps2", "Name": "Empty bay",
                                       "Status": {"State": "Absent"}})
        result = redfish.RedfishDriver(TARGET, client=client(tree)).power_inventory()
        self.assertEqual(result["supply_count"], 2)
        self.assertNotIn("ps2", {s["supply_id"] for s in result["supplies"]})
        ps0 = next(s for s in result["supplies"] if s["supply_id"] == "ps0")
        self.assertEqual((ps0["output_watts"], ps0["output_known"]), (None, False))

    def test_null_preferred_power_field_does_not_hide_numeric_fallback(self):
        tree = resources()
        tree["/redfish/v1/Chassis/1/Power"]["PowerSupplies"][0] = {
            "MemberId": "ps0", "Name": "PSU 1", "PowerOutputWatts": None, "OutputWatts": 0,
            "Status": {"Health": "OK", "State": "Enabled"}}
        result = redfish.RedfishDriver(TARGET, client=client(tree)).power_inventory()
        ps0 = next(s for s in result["supplies"] if s["supply_id"] == "ps0")
        self.assertEqual((ps0["output_watts"], ps0["output_known"]), (0, True))

    def test_powerless_board_reports_inventory_unsupported(self):
        tree = resources()
        del tree["/redfish/v1/Chassis/1"]["Power"]
        with self.assertRaises(IpmiError) as caught:
            redfish.RedfishDriver(TARGET, client=client(tree)).power_inventory()
        self.assertEqual(caught.exception.kind, "unsupported")

    def test_identity_policy_preserves_rule_order_and_never_disables_unknown_providers(self):
        result = self.driver.identity_policy()
        self.assertEqual((result["provider_count"], result["rule_count"]), (2, 2))
        ldap = next(p for p in result["providers"] if p["provider"] == "LDAP")
        self.assertEqual((ldap["enabled"], ldap["server_count"], ldap["understood"]), (True, 2, True))
        unknown = next(p for p in result["providers"] if p["provider"] == "ExampleVendorSSO")
        # An unrecognized provider is never interpreted as disabled or enabled.
        self.assertEqual((unknown["understood"], unknown["enabled"]), (False, None))
        # Rule order survives normalization even when the BMC lists them unordered.
        self.assertEqual([r["order"] for r in sorted(result["rules"], key=lambda r: r["order"])], [1, 2])
        self.assertEqual({r["action"] for r in result["rules"]}, {"allow", "deny"})
        self.assertEqual((result["snmp_enabled"], result["snmp_known"]), (False, True))
        # Secrets anywhere in the source document never reach the normalized model.
        import json as _json
        self.assertNotIn("fixture-secret", _json.dumps(result))
        self.assertNotIn("cn=bind", _json.dumps(result))

    def test_snmp_protocol_enabled_counts_as_a_readable_setting(self):
        tree = resources()
        tree["/redfish/v1/Managers/1/NetworkProtocol"]["SNMP"] = {"ProtocolEnabled": True}
        # Strip the account providers so SNMP is the only readable signal.
        tree["/redfish/v1/AccountService"] = {"@odata.id": "/redfish/v1/AccountService"}
        result = redfish.RedfishDriver(TARGET, client=client(tree)).identity_policy()
        self.assertEqual((result["snmp_enabled"], result["snmp_known"]), (True, True))

    def test_additional_external_account_providers_are_counted(self):
        tree = resources()
        tree["/redfish/v1/AccountService"]["AdditionalExternalAccountProviders"] = {
            "@odata.id": "/redfish/v1/AccountService/ExternalAccountProviders"}
        tree["/redfish/v1/AccountService/ExternalAccountProviders"] = {
            "Members": [{"@odata.id": "/redfish/v1/AccountService/ExternalAccountProviders/0"}]}
        tree["/redfish/v1/AccountService/ExternalAccountProviders/0"] = {
            "@odata.id": "/redfish/v1/AccountService/ExternalAccountProviders/0",
            "Id": "0", "AccountProviderType": "RADIUS", "ServiceEnabled": True,
            "ServiceAddresses": ["radius.example"]}
        result = redfish.RedfishDriver(TARGET, client=client(tree)).identity_policy()
        self.assertEqual(result["provider_count"], 3)
        radius = next(p for p in result["providers"] if p["provider"] == "RADIUS")
        self.assertEqual((radius["enabled"], radius["understood"], radius["server_count"]), (True, True, 1))

    def test_board_without_account_service_reports_identity_unsupported(self):
        tree = resources()
        del tree["/redfish/v1/AccountService"]
        with self.assertRaises(IpmiError) as caught:
            redfish.RedfishDriver(TARGET, client=client(tree)).identity_policy()
        self.assertEqual(caught.exception.kind, "unsupported")

    def test_post_codes_keep_published_order_and_repeats_distinct(self):
        result = self.driver.post_codes()
        self.assertEqual(result["entry_count"], 3)
        # Published order is preserved verbatim — never sorted by sequence number.
        self.assertEqual([e["sequence"] for e in result["entries"]], [3, 1, 2])
        self.assertEqual([e["position"] for e in result["entries"]], [1, 2, 3])
        # The repeated 0xB4 at two sequence positions stays two distinct events.
        repeated = [e for e in result["entries"] if e["code"] == "0xB4"]
        self.assertEqual(len(repeated), 2)
        self.assertNotEqual(repeated[0]["sequence"], repeated[1]["sequence"])
        # Original timestamps pass through untouched.
        self.assertEqual(result["entries"][0]["timestamp"], "2026-12-19T08:00:03Z")
        progress = result["boot_progress"][0]
        self.assertEqual(progress["last_state"], "OSBootStarted")

    def test_sequence_zero_stays_zero_not_null(self):
        tree = resources()
        tree["/redfish/v1/Systems/1"]["PostCodes"]["Entries"][0]["Sequence"] = 0
        result = redfish.RedfishDriver(TARGET, client=client(tree)).post_codes()
        self.assertEqual(result["entries"][0]["sequence"], 0)

    def test_boot_progress_last_state_time_is_preserved(self):
        tree = resources()
        tree["/redfish/v1/Systems/1"]["BootProgress"]["LastStateTime"] = "2026-12-19T08:01:00Z"
        result = redfish.RedfishDriver(TARGET, client=client(tree)).post_codes()
        self.assertEqual(result["boot_progress"][0]["last_boot_time"], "2026-12-19T08:01:00Z")

    def test_post_codes_published_as_a_log_service_are_read(self):
        tree = resources()
        del tree["/redfish/v1/Systems/1"]["PostCodes"]
        tree["/redfish/v1/Systems/1"]["LogServices"] = {"@odata.id": "/redfish/v1/Systems/1/LogServices"}
        tree["/redfish/v1/Systems/1/LogServices"] = {
            "Members": [{"@odata.id": "/redfish/v1/Systems/1/LogServices/POST"}]}
        tree["/redfish/v1/Systems/1/LogServices/POST"] = {
            "@odata.id": "/redfish/v1/Systems/1/LogServices/POST",
            "Id": "POST", "Name": "POST Code Log",
            "Entries": {"@odata.id": "/redfish/v1/Systems/1/LogServices/POST/Entries"}}
        tree["/redfish/v1/Systems/1/LogServices/POST/Entries"] = {
            "Members": [{"@odata.id": "/redfish/v1/Systems/1/LogServices/POST/Entries/1"}],
            "Members@odata.nextLink": "/redfish/v1/Systems/1/LogServices/POST/Entries?page=2"}
        tree["/redfish/v1/Systems/1/LogServices/POST/Entries?page=2"] = {
            "Members": [{"@odata.id": "/redfish/v1/Systems/1/LogServices/POST/Entries/2"}]}
        tree["/redfish/v1/Systems/1/LogServices/POST/Entries/1"] = {
            "Message": "BIOS POST Code", "MessageArgs": ["0x32"], "Created": "2026-12-19T08:00:01Z"}
        tree["/redfish/v1/Systems/1/LogServices/POST/Entries/2"] = {
            "Message": "USB device detection", "EntryCode": "0xB4", "Created": "2026-12-19T08:00:03Z"}
        result = redfish.RedfishDriver(TARGET, client=client(tree)).post_codes()
        self.assertEqual(result["entry_count"], 2)
        self.assertEqual([e["code"] for e in result["entries"]], ["0x32", "0xB4"])
        self.assertEqual(result["entries"][0]["timestamp"], "2026-12-19T08:00:01Z")

    def test_system_without_post_surface_reports_unsupported(self):
        tree = resources()
        del tree["/redfish/v1/Systems/1"]["PostCodes"]
        del tree["/redfish/v1/Systems/1"]["BootProgress"]
        with self.assertRaises(IpmiError) as caught:
            redfish.RedfishDriver(TARGET, client=client(tree)).post_codes()
        self.assertEqual(caught.exception.kind, "unsupported")

    def test_sensors_from_thermal_and_power(self):
        sensors = {sensor["name"]: sensor for sensor in self.driver.sensors()}
        self.assertEqual(sensors["CPU1 Temp"]["value"], 48)
        self.assertEqual(sensors["CPU1 Temp"]["thresholds"]["upper_critical"], 95)
        self.assertEqual(sensors["FAN1"]["kind"], "fan")
        self.assertEqual(sensors["System Power"]["value"], 610)
        self.assertEqual(sensors["Slot 3 Temp"]["status"], "critical")
        self.assertTrue(all(sensor["source"] == "redfish" for sensor in sensors.values()))

    def test_sensors_from_the_newer_collection(self):
        tree = resources()
        tree["/redfish/v1/Chassis/1"]["Sensors"] = {"@odata.id": "/redfish/v1/Chassis/1/Sensors"}
        tree["/redfish/v1/Chassis/1/Sensors"] = {"Members": [{"@odata.id": "/redfish/v1/Chassis/1/Sensors/Inlet"}]}
        tree["/redfish/v1/Chassis/1/Sensors/Inlet"] = {
            "Id": "Inlet", "Name": "Inlet Temp", "ReadingType": "Temperature", "Reading": 24,
            "ReadingUnits": "Cel", "Status": {"Health": "OK"}, "Thresholds": {"UpperCritical": {"Reading": 45}}}
        sensors = redfish.RedfishDriver(TARGET, client=client(tree)).sensors()
        self.assertEqual([(s["name"], s["kind"], s["value"]) for s in sensors], [("Inlet Temp", "temperature", 24)])
        self.assertEqual(sensors[0]["thresholds"], {"upper_critical": 45})

    def test_power_picks_an_allowed_reset_type(self):
        result = self.driver.power("cycle")
        self.assertEqual(self.client.session.writes[-1],
                         ("POST", "/redfish/v1/Systems/1/Actions/ComputerSystem.Reset", {"ResetType": "ForceRestart"}))
        self.assertEqual(result["power_before"], "on")

    def test_power_refuses_what_the_bmc_does_not_allow(self):
        with self.assertRaises(IpmiError) as caught:
            self.driver.power("diag")
        self.assertEqual(caught.exception.kind, "unsupported")
        self.assertEqual(self.client.session.writes, [])

    def test_boot_override_readback_uses_the_setter_names(self):
        initial = self.driver.boot_device()
        self.assertEqual((initial["device"], initial["device_label"]), ("none", "None"))
        self.assertEqual((initial["valid"], initial["persistent"], initial["efi"], initial["boot_mode"]),
                         (False, False, False, None))
        tree = resources()
        tree["/redfish/v1/Systems/1"]["Boot"] = {"BootSourceOverrideTarget": "Cd",
                                                 "BootSourceOverrideEnabled": "Continuous",
                                                 "BootSourceOverrideMode": "UEFI"}
        armed = redfish.RedfishDriver(TARGET, client=client(tree)).boot_device()
        self.assertEqual((armed["device"], armed["valid"], armed["persistent"], armed["efi"], armed["boot_mode"]),
                         ("cdrom", True, True, True, "efi"))
        self.assertEqual(armed["settings"]["BootSourceOverrideEnabled"], "Continuous")

    def test_boot_override_is_a_patch(self):
        self.driver.set_boot_device("pxe", efi=True)
        self.assertEqual(self.client.session.writes[-1], ("PATCH", "/redfish/v1/Systems/1", {"Boot": {
            "BootSourceOverrideTarget": "Pxe", "BootSourceOverrideEnabled": "Once", "BootSourceOverrideMode": "UEFI"}}))
        cleared = self.driver.set_boot_device("none", persistent=True, efi=True)
        self.assertEqual(self.client.session.writes[-1], ("PATCH", "/redfish/v1/Systems/1", {"Boot": {
            "BootSourceOverrideTarget": "None", "BootSourceOverrideEnabled": "Disabled"}}))
        self.assertEqual((cleared["persistent"], cleared["efi"], cleared["bmc_reply"]),
                         (False, False, "Boot override disabled"))

    def test_identify_uses_indicator_led_on_older_services(self):
        self.driver.identify(seconds=15)
        self.assertEqual(self.client.session.writes[-1], ("PATCH", "/redfish/v1/Systems/1", {"IndicatorLED": "Blinking"}))

    def test_event_log_reads_the_sel_entries(self):
        log = self.driver.event_log(10)
        self.assertEqual(log["entries"], 2)
        self.assertEqual(log["events"][-1]["event"], "PCI SERR on bus 3B")
        self.assertEqual((log["events"][-1]["date"], log["events"][-1]["time"]), ("2026-11-21", "09:30:00"))

    def test_inventory_and_chassis_status(self):
        inventory = self.driver.inventory()
        self.assertEqual(inventory["bmc"]["firmware"], "5.10")
        self.assertEqual(self.driver.board_name(inventory), "R9000")
        status = self.driver.chassis_status()
        self.assertEqual((status["power"], status["chassis_intrusion"]), ("on", False))


    def test_clock_inventory_normalizes_time_and_restricts_destination_details(self):
        result = self.driver.clock_inventory()
        self.assertEqual(result["clock"]["local_time"], "2026-11-21T09:30:00")
        self.assertEqual(result["clock"]["utc_instant"], "2026-11-21T09:30:00Z")
        self.assertEqual(result["clock"]["qualification"], "normalized")
        self.assertEqual((result["ntp"]["present"], result["ntp"]["enabled"], result["ntp"]["server_count"]),
                         (True, True, 1))
        self.assertEqual(result["syslog"]["destination_count"], 1)
        self.assertEqual(result["syslog"]["destinations"], [{"index": 1, "enabled": True}])
        self.assertNotIn("192.0.2.20", json.dumps(result))
        self.assertNotIn("fixture-secret", json.dumps(result))

        restricted = self.driver.clock_inventory(include_details=True)
        destination = restricted["restricted"]["syslog"]["destinations"][0]
        self.assertEqual((destination["address"], destination["port"], destination["protocol"]),
                         ("192.0.2.20", 514, "udp"))
        self.assertEqual(restricted["restricted"]["ntp"]["servers"], ["192.0.2.5"])
        self.assertNotIn("fixture-secret", json.dumps(restricted))

    def test_clock_offsets_and_unknown_zone_are_not_confused(self):
        def inventory(offset):
            return clock_inventory.normalize(
                {"DateTime": "2026-11-21T12:00:00", "DateTimeOffset": offset}, observed_at=0)["clock"]
        plus_two = inventory("+02:00")
        utc = inventory("+00:00")
        self.assertEqual(plus_two["utc_instant"], "2026-11-21T10:00:00Z")
        self.assertEqual(utc["utc_instant"], "2026-11-21T12:00:00Z")
        unknown = inventory(None)
        self.assertEqual((unknown["utc_instant"], unknown["qualification"]), (None, "unqualified"))
        conflict = clock_inventory.normalize(
            {"DateTime": "2026-11-21T12:00:00+00:00", "DateTimeOffset": "+02:00"})["clock"]
        self.assertEqual(conflict["qualification"], "conflicting_offset")

    def test_disabled_ntp_does_not_erase_clock_or_empty_destinations(self):
        result = clock_inventory.normalize(
            {"DateTime": "2026-11-21T12:00:00", "DateTimeOffset": "+00:00"},
            {"NTP": {"ProtocolEnabled": False, "NTPServers": []}},
            {"Enabled": False, "Servers": []},
            observed_at=1795255200.0,
        )
        self.assertEqual(result["clock"]["utc_instant"], "2026-11-21T12:00:00Z")
        self.assertEqual(result["clock"]["clock_skew_seconds"], 7200.0)
        self.assertEqual((result["ntp"]["enabled"], result["ntp"]["server_count"]), (False, 0))
        self.assertEqual((result["syslog"]["enabled"], result["syslog"]["destination_count"]), (False, 0))

    def test_fractional_clock_seconds_are_preserved_in_instant_and_skew(self):
        result = clock_inventory.normalize(
            {"DateTime": "2026-11-21T12:00:00.500", "DateTimeOffset": "+00:00"},
            observed_at=1795262400.25,
        )["clock"]
        self.assertEqual(result["utc_instant"], "2026-11-21T12:00:00.500000Z")
        self.assertEqual(result["clock_skew_seconds"], 0.25)
        whole = clock_inventory.normalize(
            {"DateTime": "2026-11-21T12:00:00", "DateTimeOffset": "+00:00"})["clock"]
        self.assertEqual(whole["utc_instant"], "2026-11-21T12:00:00Z")

    def test_inconsistent_syslog_flags_and_multiple_destinations_stay_visible(self):
        result = clock_inventory.normalize(
            {"DateTime": "2026-11-21T12:00:00"},
            syslog={"Enabled": False, "Servers": [
                {"Index": 2, "Enabled": True, "Address": "192.0.2.30", "Port": "1514"},
                {"Enabled": False, "Address": "logs.example", "Port": 514}]},
            include_details=True,
        )
        self.assertTrue(result["syslog"]["inconsistent_flags"])
        self.assertEqual(result["syslog"]["destinations"], [{"index": 2, "enabled": True},
                                                             {"index": 2, "enabled": False}])
        restricted = result["restricted"]["syslog"]["destinations"]
        self.assertEqual(restricted[0]["port"], 1514)
        self.assertEqual(restricted[1]["index"], 2)

    def test_bad_credentials_are_an_auth_error(self):
        with self.assertRaises(IpmiError) as caught:
            redfish.RedfishDriver(TARGET, client=client(status=401)).power_state()
        self.assertEqual(caught.exception.kind, "auth")


class SecondVendorTest(unittest.TestCase):
    """The Dell path keeps Redfish reads useful without implying an ATEN browser console."""

    def detection(self):
        probes = {"rmcp_ping": lambda host, port: {"ipmi_supported": True},
                  "channel_auth": lambda host, port: None,
                  "web": lambda *args: self.fail("web UI probed for a target with web=off"),
                  "redfish": lambda host, verify, base=None: {"version": "1.8.0", "vendor": "Dell", "oem": []},
                  "identify": lambda target, runner=None: {
                      "bmc": {"manufacturer_id": 674, "manufacturer": "Dell Inc.", "firmware": "2.86.86.86"},
                      "fru": {}}}
        return detect.detect({**TARGET, "web": "off"}, probes=probes)

    def driver_for(self, tree):
        session = FakeSession(tree)
        rf = redfish.RedfishClient(TARGET, session=session, base="https://10.0.0.9")
        tool = FakeIpmitool(stderr=UNREACHABLE)
        return dell.DellDriver(TARGET, runner=tool, redfish=rf), tool, session

    def test_discovery_selects_dell_without_a_console_endpoint(self):
        found = self.detection()
        self.assertEqual((found["vendor"], found["driver"]), ("dell", "dell"))
        self.assertNotIn("web", found)
        self.assertTrue(any("Redfish" in item for item in found["evidence"]))

        tree = second_vendor_resources()
        session = FakeSession(tree)
        rf = redfish.RedfishClient(TARGET, session=session, base="https://10.0.0.9")
        tool = FakeIpmitool(stderr=UNREACHABLE)
        with mock.patch.object(detect, "RedfishClient", return_value=rf):
            driver = detect.make_driver({**TARGET, "driver": "auto", "web": "off"}, found, runner=tool)
        self.assertIsInstance(driver, dell.DellDriver)
        self.assertIs(driver.redfish, rf)
        self.assertTrue(driver.capabilities()["virtual_media"])
        self.assertFalse(driver.capabilities()["screenshot"])
        self.assertEqual(session.gets, [], "driver construction performs no console or Redfish traffic")
        self.assertEqual(session.writes, [])

    def test_identify_preserves_fallback_inventory_source(self):
        for reported, expected in (("redfish", "redfish"), (None, "fru")):
            with self.subTest(reported=reported):
                inventory = {"bmc": {"manufacturer": "Dell Inc."},
                             "fru": {"Product Name": "PowerEdge R730xd"}}
                if reported:
                    inventory["source"] = reported
                with mock.patch.object(detect, "Ipmitool") as tool_class,                         mock.patch.object(detect, "IpmiDriver") as driver_class:
                    tool = tool_class.return_value
                    driver = driver_class.return_value
                    driver.inventory.return_value = inventory
                    driver.board_name.return_value = "PowerEdge R730xd"
                    identity = detect.identify(dict(TARGET))
                self.assertEqual(identity["inventory_source"], expected)
                self.assertEqual(tool.interface, "lanplus")

    def test_unreachable_ipmi_falls_back_to_labeled_redfish_reads_and_standard_media(self):
        driver, tool, session = self.driver_for(second_vendor_resources())
        self.assertEqual(driver.power_state(), "on")
        inventory = driver.inventory()
        self.assertEqual(inventory["source"], "redfish")
        self.assertEqual((inventory["bmc"]["manufacturer"], inventory["bmc"]["firmware"]),
                         ("Dell Inc.", "2.86.86.86"))
        self.assertEqual(driver.board_name(inventory), "PowerEdge R730xd")
        log = driver.event_log(10)
        self.assertEqual((log["source"], log["entries"], len(log["events"])), ("redfish", 1, 1))
        self.assertEqual(log["events"][0]["event"], "PSU 1 restored")
        sensors = driver.sensors()
        self.assertTrue(sensors)
        self.assertTrue(all(sensor["source"] == "redfish" for sensor in sensors))
        status = driver.virtual_media_status()
        self.assertEqual((status["method"], status["devices"][0]["id"], status["devices"][0]["inserted"]),
                         ("redfish", "CD", False))

        self.assertEqual(tool.calls, [["chassis", "power", "status"], ["chassis", "power", "status"]],
                         "lanplus and lan are tried once; later reads skip IPMI instead of repeating it")
        self.assertEqual(session.writes, [])
        self.assertTrue(session.gets)
        self.assertTrue(all(path.startswith("/redfish/v1/") for path in session.gets))
        self.assertFalse(any(path == "/" or "/cgi/" in path or "VirtualMedia" in path and "/Systems/" in path
                             for path in session.gets))
        self.assertEqual(session.gets, [
            "/redfish/v1/Systems", "/redfish/v1/Systems/1",
            "/redfish/v1/Systems", "/redfish/v1/Systems/1",
            "/redfish/v1/Managers", "/redfish/v1/Managers/1",
            "/redfish/v1/Managers", "/redfish/v1/Managers/1",
            "/redfish/v1/Managers/1/LogServices",
            "/redfish/v1/Managers/1/LogServices/SEL",
            "/redfish/v1/Managers/1/LogServices/SEL/Entries",
            "/redfish/v1/Chassis", "/redfish/v1/Chassis/1",
            "/redfish/v1/Chassis/1/Thermal", "/redfish/v1/Chassis/1/Power",
            "/redfish/v1/Managers", "/redfish/v1/Managers/1",
            "/redfish/v1/Managers/1/VirtualMedia", "/redfish/v1/Managers/1/VirtualMedia/CD"])

    def test_missing_or_malformed_media_degrades_only_media(self):
        cases = []
        missing = second_vendor_resources(media=False)
        cases.append(("missing", missing, None))
        malformed = second_vendor_resources(malformed_member=True)
        cases.append(("malformed member", malformed, "unavailable"))
        for name, tree, member_state in cases:
            with self.subTest(name=name):
                driver, _, session = self.driver_for(tree)
                if member_state is None:
                    with self.assertRaises(IpmiError) as caught:
                        driver.virtual_media_status()
                    self.assertEqual(caught.exception.kind, "unsupported")
                    self.assertIn("no VirtualMedia", str(caught.exception))
                else:
                    status = driver.virtual_media_status()
                    self.assertEqual((status["devices"][0]["id"], status["devices"][0]["state"]),
                                     ("CD", member_state))
                    self.assertIsNone(status["devices"][0]["inserted"])
                    self.assertTrue(status["devices"][0]["state_reason"])
                self.assertEqual(driver.power_state(), "on")
                inventory = driver.inventory()
                self.assertEqual((inventory["source"], inventory["fru"]["Product Name"]),
                                 ("redfish", "PowerEdge R730xd"))
                self.assertEqual(driver.event_log(1)["entries"], 1)
                self.assertEqual(session.writes, [])
                self.assertTrue(all(path.startswith("/redfish/v1/") and "/cgi/" not in path
                                    for path in session.gets))


class PcieTests(unittest.TestCase):
    def test_redfish_inventory(self):
        driver = redfish.RedfishDriver(TARGET, client=client())
        found = driver.pcie(events=50)
        devices = {device["id"].rsplit("/", 1)[1]: device for device in found["devices"]}
        gpu = devices["gpu0"]
        self.assertEqual(gpu["functions"][0]["vendor_id"], "0x10de")
        self.assertEqual(gpu["metrics"], {"temperature_c": 71, "power_w": 250})
        self.assertEqual(gpu["slot"]["label"], "Slot 1")
        self.assertEqual(devices["nic0"]["link"]["below_max"], ["Gen3 of Gen4", "x4 of x8"])
        self.assertEqual(found["sources"], ["redfish", "event-log"])
        names = {sensor["name"] for sensor in found["sensors"]}
        self.assertEqual(names, {"GPU0 Temp", "Slot 3 Temp"})
        # A degraded link is a note, not an alert; a warning device, a hot slot and a bus error are alerts.
        self.assertTrue(any("NIC 0 links at Gen3 of Gen4 and x4 of x8" in note for note in found["notes"]))
        self.assertFalse(any("NIC 0" in item for item in found["attention"]))
        self.assertIn("PCIe GPU 0 is warning", found["attention"])
        self.assertIn("Slot 3 Temp is critical", found["attention"])
        self.assertTrue(any("1 PCIe bus error" in item for item in found["attention"]))

    def test_chassis_pcie_collection_and_no_duplicates(self):
        tree = resources()
        tree["/redfish/v1/Chassis/1"]["PCIeDevices"] = {"@odata.id": "/redfish/v1/Chassis/1/PCIeDevices"}
        tree["/redfish/v1/Chassis/1/PCIeDevices"] = {"Members": [{"@odata.id": "/redfish/v1/Systems/1/PCIeDevices/gpu0"}]}
        devices, _ = redfish.pcie_inventory(client(tree))
        self.assertEqual(len(devices), 2)

    def test_ipmi_only_board_uses_card_sensors_and_the_sel(self):
        tool = FakeIpmitool({
            "sdr elist full": "CPU Temp | 01h | ok | 3.1 | 45 degrees C\n"
                              "AOC_NIC_TEMP | 30h | ok | 11.1 | 62 degrees C\n"
                              "Riser1 Temp | 31h | ucr | 7.1 | 91 degrees C\n"
                              "FAN1 | 41h | ok | 29.1 | 3500 RPM\n",
            "sel elist": "   1 | 11/21/2026 | 09:30:00 | Critical Interrupt #0x1c | PCI PERR | Asserted\n"
                         "   2 | 11/21/2026 | 09:31:00 | Critical Interrupt #0x1c | PCI PERR | Deasserted\n"
                         "   3 | 11/22/2026 | 10:00:00 | Power Supply #0x50 | Failure detected | Asserted\n",
            "sel info": "Entries : 3\n"})
        driver = ipmi.IpmiDriver(TARGET, runner=tool)
        found = driver.pcie(events=50)
        self.assertEqual(found["sources"], ["ipmi-sdr", "event-log"])
        self.assertEqual({sensor["name"] for sensor in found["sensors"]}, {"AOC_NIC_TEMP", "Riser1 Temp"})
        self.assertEqual([event["id"] for event in found["bus_errors"]], ["1"])
        self.assertIn("Riser1 Temp is critical", found["attention"])
        self.assertTrue(any("devices themselves cannot be listed" in note for note in found["notes"]))

    def test_card_sensor_names(self):
        for name in ("AOC_SAS_Temp", "GPU1 Temp", "M.2 Temp", "NVMe_SSD1", "PCIe Slot2 Temp", "OCP NIC Temp"):
            self.assertTrue(pcie.card_sensor({"name": name}), name)
        for name in ("CPU1 Temp", "System Temp", "FAN3", "DIMMA1 Temp", "Vcpu"):
            self.assertFalse(pcie.card_sensor({"name": name}), name)


class MalformedRedfishTest(unittest.TestCase):
    """BMC firmware sends nulls and wrong types; every read degrades to missing data, never a crash."""

    def broken(self):
        tree = resources()
        tree["/redfish/v1/Systems/1"].update({"Status": "OK", "Boot": None, "PCIeDevices": {"@odata.id": 5},
                                              "Actions": {"#ComputerSystem.Reset": {
                                                  "target": "/redfish/v1/Systems/1/Actions/ComputerSystem.Reset",
                                                  "ResetType@Redfish.AllowableValues": [{"x": 1}, "ForceOff"]}}})
        tree["/redfish/v1/Chassis/1/Thermal"]["Temperatures"] = [None, "x", {"Name": ["?"], "ReadingCelsius": "hot",
                                                                            "RelatedItem": {"@odata.id": 3}}]
        tree["/redfish/v1/Chassis/1/Thermal"]["Fans"] = 7.5
        tree["/redfish/v1/Chassis/1/Power"] = {"PowerSupplies": [{"Status": "bad"}], "Voltages": None}
        tree["/redfish/v1/Chassis/1"]["PhysicalSecurity"] = []
        tree["/redfish/v1/Managers/1/LogServices/SEL/Entries"] = {"Members": {"0": {}}, "Members@odata.count": "2"}
        tree["/redfish/v1/Systems/1/PCIeDevices/gpu0"] = {"PCIeInterface": {"PCIeType": {"x": 1}, "LanesInUse": True}}
        return tree

    def test_every_read_survives(self):
        driver = redfish.RedfishDriver(TARGET, client=client(self.broken()))
        for operation in (driver.sensors, driver.power_state, driver.chassis_status, lambda: driver.event_log(5),
                          driver.inventory, driver.boot_device, driver.pcie):
            try:
                operation()
            except IpmiError:
                pass
        sensors = driver.sensors()
        self.assertEqual([(s["name"], s["value"]) for s in sensors if s["kind"] == "temperature"], [("?", None)])
        self.assertEqual(driver.chassis_status()["health"], "unknown")

    def test_boot_override_ignores_wrong_field_types(self):
        tree = self.broken()
        tree["/redfish/v1/Systems/1"]["Boot"] = {"BootSourceOverrideTarget": ["Pxe"],
                                                 "BootSourceOverrideEnabled": {"x": 1},
                                                 "BootSourceOverrideMode": True}
        boot = redfish.RedfishDriver(TARGET, client=client(tree)).boot_device()
        self.assertEqual((boot["device"], boot["device_label"]), (None, None))
        self.assertEqual((boot["valid"], boot["persistent"], boot["efi"], boot["flags"]),
                         (False, False, False, []))

    def test_power_ignores_junk_allowable_values(self):
        rf = client(self.broken())
        redfish.RedfishDriver(TARGET, client=rf).power("off")
        self.assertEqual(rf.session.writes[-1][2], {"ResetType": "ForceOff"})

    def test_links_must_be_paths_on_the_bmc(self):
        self.assertIsNone(redfish._id({"@odata.id": "https://elsewhere.example/redfish"}))
        self.assertIsNone(redfish._id({"@odata.id": 12}))
        self.assertEqual(redfish._id({"@odata.id": "/redfish/v1"}), "/redfish/v1")


class FallbackTests(unittest.TestCase):
    def test_ipmi_driver_uses_redfish_for_service_inventory_when_present(self):
        tool = FakeIpmitool(stderr=UNREACHABLE)
        driver = ipmi.IpmiDriver(TARGET, runner=tool, redfish=client())
        result = driver.service_inventory()
        self.assertEqual(result["services"]["https"]["port"], 443)
        self.assertTrue(driver.capabilities()["service_inventory"])
        bare = ipmi.IpmiDriver(TARGET, runner=tool)
        self.assertFalse(bare.capabilities()["service_inventory"])
        with self.assertRaises(IpmiError):
            bare.service_inventory()

    def test_ipmi_driver_uses_redfish_for_threshold_inventory_when_present(self):
        tool = FakeIpmitool(stderr=UNREACHABLE)
        driver = ipmi.IpmiDriver(TARGET, runner=tool, redfish=client())
        result = driver.threshold_inventory()
        self.assertTrue(any(r["sensor_name"] == "CPU1 Temp" for r in result["records"]))
        self.assertTrue(driver.capabilities()["threshold_inventory"])
        bare = ipmi.IpmiDriver(TARGET, runner=tool)
        self.assertFalse(bare.capabilities()["threshold_inventory"])
        with self.assertRaises(IpmiError):
            bare.threshold_inventory()

    def test_ipmi_driver_uses_redfish_for_storage_inventory_when_present(self):
        tool = FakeIpmitool(stderr=UNREACHABLE)
        tree_driver = ipmi.IpmiDriver(TARGET, runner=tool, redfish=client(RedfishDriverTests._storage_tree()))
        self.assertTrue(tree_driver.capabilities()["storage_inventory"])
        bare = ipmi.IpmiDriver(TARGET, runner=tool)
        self.assertFalse(bare.capabilities()["storage_inventory"])
        with self.assertRaises(IpmiError):
            bare.storage_inventory()

    def test_unreachable_ipmi_reads_over_redfish(self):
        tool = FakeIpmitool(stderr=UNREACHABLE)
        driver = ipmi.IpmiDriver(TARGET, runner=tool, redfish=client())
        self.assertEqual(driver.power_state(), "on")
        self.assertTrue(any(sensor["name"] == "CPU1 Temp" for sensor in driver.sensors()))
        self.assertEqual(driver.event_log(5)["entries"], 2)

    def test_reachable_ipmi_inventory_stays_ipmi_and_unlabeled(self):
        rf = client()
        tool = FakeIpmitool({
            "mc info": "Firmware Revision     : 2.86.86.86\n"
                       "Manufacturer ID      : 674\n"
                       "Manufacturer Name    : Dell Inc.\n"
                       "Product ID           : 1\n",
            "fru print 0": "Product Manufacturer  : Dell Inc.\n"
                           "Product Name          : PowerEdge R730xd\n"})
        inventory = dell.DellDriver(TARGET, runner=tool, redfish=rf).inventory()
        self.assertNotIn("source", inventory)
        self.assertEqual((inventory["bmc"]["manufacturer"], inventory["bmc"]["firmware"]),
                         ("Dell Inc.", "2.86.86.86"))
        self.assertEqual(inventory["fru"]["Product Name"], "PowerEdge R730xd")
        self.assertEqual(rf.session.gets, [])

    def test_unsupported_ipmi_fru_falls_back_to_redfish_identity(self):
        rf = client()
        tool = FakeIpmitool({
            "mc info": "Firmware Revision     : 2.86.86.86\n"
                       "Manufacturer Name    : Dell Inc.\n"})
        inventory = ipmi.IpmiDriver(TARGET, runner=tool, redfish=rf).inventory()
        self.assertEqual(inventory["source"], "redfish")
        self.assertEqual(inventory["fru"]["Product Name"], "R9000")
        self.assertIn("/redfish/v1/Systems/1", rf.session.gets)

        bare = ipmi.IpmiDriver(TARGET, runner=tool).inventory()
        self.assertNotIn("source", bare)
        self.assertEqual(bare["bmc"]["manufacturer"], "Dell Inc.")
        self.assertEqual(bare["fru"], {})

        degraded = ipmi.IpmiDriver(TARGET, runner=tool, redfish=client(status=503)).inventory()
        self.assertNotIn("source", degraded)
        self.assertEqual(degraded["bmc"]["manufacturer"], "Dell Inc.")
        self.assertEqual(degraded["bmc"]["firmware"], "2.86.86.86")
        self.assertEqual(degraded["fru"], {})

    def test_a_down_ipmi_is_skipped_for_reads_until_the_retry_time(self):
        tool = FakeIpmitool(stderr=UNREACHABLE)
        driver = ipmi.IpmiDriver(TARGET, runner=tool, redfish=client())
        self.assertEqual(driver.power_state(), "on")
        tried = len(tool.calls)
        self.assertEqual(driver.chassis_status()["power"], "on")
        self.assertEqual(driver.event_log(5)["entries"], 2)
        self.assertEqual(len(tool.calls), tried)              # no ipmitool runs while IPMI is known down
        driver.ipmi_down_until = 0                           # the retry time passes
        tool.stderr = None
        tool.answers = {"chassis power status": "Chassis Power is off"}
        self.assertEqual(driver.power_state(), "off")         # back on IPMI

    def test_a_redfish_failure_during_the_skip_still_tries_ipmi(self):
        tool = FakeIpmitool({"chassis power status": "Chassis Power is on"})
        driver = ipmi.IpmiDriver(TARGET, runner=tool, redfish=client(status=503))
        driver.ipmi_down_until = float("inf")
        self.assertEqual(driver.power_state(), "on")


    def test_ipmi_driver_uses_redfish_for_clock_inventory_when_present(self):
        tool = FakeIpmitool(stderr=UNREACHABLE)
        driver = ipmi.IpmiDriver(TARGET, runner=tool, redfish=client())
        result = driver.clock_inventory()
        self.assertEqual(result["clock"]["utc_instant"], "2026-11-21T09:30:00Z")
        self.assertEqual(tool.calls, [])
        self.assertTrue(driver.capabilities()["clock_inventory"])
        without = ipmi.IpmiDriver(TARGET, runner=tool)
        self.assertFalse(without.capabilities()["clock_inventory"])
        with self.assertRaises(IpmiError) as caught:
            without.clock_inventory()
        self.assertEqual(caught.exception.kind, "unsupported")

    def test_unreachable_ipmi_power_goes_over_redfish(self):
        rf = client()
        driver = ipmi.IpmiDriver(TARGET, runner=FakeIpmitool(stderr=UNREACHABLE), redfish=rf)
        result = driver.power("off")
        self.assertEqual(result["via"], "redfish")
        self.assertEqual(rf.session.writes[-1][2], {"ResetType": "ForceOff"})

    def test_a_timeout_does_not_repeat_a_power_command(self):
        rf = client()
        driver = ipmi.IpmiDriver(TARGET, runner=FakeIpmitool({"chassis power status": "Chassis Power is on"}),
                                 redfish=rf)
        original = driver.ipmi.run

        def run(*arguments, **kwargs):
            if arguments[:2] == ("chassis", "power") and arguments[2] != "status":
                raise TIMEOUT_ERROR
            return original(*arguments, **kwargs)
        driver.ipmi.run = run
        with self.assertRaises(IpmiError) as caught:
            driver.power("off")
        self.assertEqual(caught.exception.kind, "timeout")
        self.assertEqual(rf.session.writes, [])

    def test_bad_password_does_not_fall_back(self):
        driver = ipmi.IpmiDriver(TARGET, runner=FakeIpmitool(stderr="RAKP 2 HMAC is invalid"), redfish=client())
        with self.assertRaises(IpmiError) as caught:
            driver.power_state()
        self.assertEqual(caught.exception.kind, "auth")

    def test_both_failing_names_both(self):
        driver = ipmi.IpmiDriver(TARGET, runner=FakeIpmitool(stderr=UNREACHABLE), redfish=client(status=503))
        with self.assertRaises(IpmiError) as caught:
            driver.power_state()
        self.assertIn("Redfish also failed", str(caught.exception))

    def test_without_redfish_the_ipmi_error_stands(self):
        driver = ipmi.IpmiDriver(TARGET, runner=FakeIpmitool(stderr=UNREACHABLE))
        with self.assertRaises(IpmiError) as caught:
            driver.power_state()
        self.assertEqual(caught.exception.kind, "session")


class DellTests(unittest.TestCase):
    def test_fan_override_bytes(self):
        tool = FakeIpmitool({"raw 0x30 0x30": ""})
        driver = dell.DellDriver(TARGET, runner=tool)
        with self.assertRaises(IpmiError):
            driver.set_fan_duty(0, 40)          # still in automatic mode
        driver.set_fan_mode("full")
        driver.set_fan_duty(0, 40)
        driver.set_fan_mode("standard")
        raw = [call[call.index("raw"):] for call in tool.calls if "raw" in call]
        self.assertEqual(raw, [["raw", "0x30", "0x30", "0x01", "0x00"],
                               ["raw", "0x30", "0x30", "0x02", "0xff", "0x28"],
                               ["raw", "0x30", "0x30", "0x01", "0x01"]])
        self.assertEqual(driver.fan_mode()["mode"], "standard")

    def test_min_fan_duty_is_kept(self):
        driver = dell.DellDriver(TARGET, runner=FakeIpmitool({"raw 0x30 0x30": ""}))
        driver.set_fan_mode("full")
        with self.assertRaises(IpmiError):
            driver.set_fan_duty(0, 10)

    def test_idrac9_refusal_is_explained(self):
        driver = dell.DellDriver(TARGET, runner=FakeIpmitool({"raw": done(returncode=1, stderr="rsp=0xc1")}))
        with self.assertRaises(IpmiError) as caught:
            driver.set_fan_mode("full")
        self.assertEqual(caught.exception.kind, "unsupported")
        self.assertIn("iDRAC 9", str(caught.exception))


class FanCommandCostTests(unittest.TestCase):
    def test_duty_writes_reuse_a_fresh_fan_mode(self):
        state = {"mode": "00"}

        def raw(argv, env, timeout, stdin):
            command = argv[argv.index("raw") + 1:]
            if command[:3] == ["0x30", "0x45", "0x01"]:
                state["mode"] = command[3][2:]
            reply = " " + state["mode"] if command[:3] == ["0x30", "0x45", "0x00"] else ""
            calls.append(command)
            return done(reply)
        calls = []
        driver = supermicro.SupermicroX9Driver(TARGET, runner=raw)
        driver.set_fan_mode("full")
        driver.set_fan_duty(0, 40)
        driver.set_fan_duty(1, 50)
        reads = [call for call in calls if call[:3] == ["0x30", "0x45", "0x00"]]
        self.assertEqual(len(reads), 1)                        # only set_fan_mode's "before"
        self.assertEqual(len(calls), 4)
        driver._fan_mode_seen = (0, 1)                         # stale: read again
        driver.set_fan_duty(0, 45)
        self.assertEqual(calls[-2][:3], ["0x30", "0x45", "0x00"])
        state["mode"] = "00"                                   # someone set it back on the BMC
        driver._fan_mode_seen = (0, 1)
        with self.assertRaises(IpmiError):
            driver.set_fan_duty(0, 45)


class OverviewTests(unittest.TestCase):
    def test_overview_carries_pcie_attention(self):
        hub = server.Hub({"targets": {}, "hub": {"audit_log": "/dev/null"}})
        driver = redfish.RedfishDriver(TARGET, client=client())
        result = hub.tool_server_overview(driver, "lab", 20)
        self.assertEqual(result["pcie"]["devices"], 2)
        self.assertIn("PCIe GPU 0 is warning", result["attention"])
        self.assertEqual(result["attention"].count("Slot 3 Temp is critical"), 1)

    def test_get_pcie_devices_tool(self):
        hub = server.Hub({"targets": {}, "hub": {"audit_log": "/dev/null"}})
        driver = redfish.RedfishDriver(TARGET, client=client())
        result = hub.tool_get_pcie_devices(driver, "lab", 20, 0)
        self.assertEqual((result["server"], result["bmc"], len(result["devices"])), ("lab", "redfish", 2))


class UnexpectedErrorTests(unittest.TestCase):
    """A bug inside a tool is reported as that tool's failure and still audited."""

    def hub(self, audit):
        hub = server.Hub({"targets": {"lab": {**TARGET, "driver": "redfish", "access": "control"}},
                          "hub": {"audit_log": str(audit)}})
        hub.driver = lambda name: redfish.RedfishDriver(TARGET, client=client())
        return hub

    def test_a_key_error_inside_a_tool_is_not_an_unknown_tool(self):
        with tempfile.TemporaryDirectory() as directory:
            audit = Path(directory) / "audit.log"
            hub = self.hub(audit)

            def broken(driver, server, action):
                raise KeyError("Members")

            hub.tool_power = broken
            mcp = server.McpServer(hub, output=None)
            with contextlib.redirect_stderr(io.StringIO()):
                response = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                       "params": {"name": "power", "arguments": {"server": "lab", "action": "on"}}})
            self.assertNotIn("error", response)
            self.assertTrue(response["result"]["isError"])
            self.assertEqual(response["result"]["structuredContent"]["kind"], "internal")
            self.assertIn("KeyError", response["result"]["structuredContent"]["error"])
            entry = json.loads(audit.read_text().splitlines()[-1])
            self.assertEqual((entry["tool"], entry["ok"]), ("power", False))
            self.assertIn("KeyError", entry["error"])

    def test_params_that_are_not_an_object(self):
        mcp = server.McpServer(server.Hub({"targets": {}, "hub": {"audit_log": "/dev/null"}}), output=None)
        response = mcp.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": ["power"]})
        self.assertEqual(response["error"]["code"], -32602)


class PatchHandler(http.server.BaseHTTPRequestHandler):
    seen = []

    def do_PATCH(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        PatchHandler.seen.append((self.path, self.headers["Content-Type"], json.loads(body)))
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args):
        pass


class WebSessionPatchTest(unittest.TestCase):
    def test_patch_goes_out_as_json(self):
        httpd = http.server.HTTPServer(("127.0.0.1", 0), PatchHandler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            rf = redfish.RedfishClient({**TARGET, "redfish": f"http://127.0.0.1:{httpd.server_port}"})
            rf.patch("/redfish/v1/Systems/1", {"IndicatorLED": "Off"})
        finally:
            httpd.shutdown()
            httpd.server_close()
        self.assertEqual(PatchHandler.seen, [("/redfish/v1/Systems/1", "application/json", {"IndicatorLED": "Off"})])


class RedfishRedirectTest(unittest.TestCase):
    def test_same_bmc_trailing_slash_redirect_is_followed_for_get(self):
        class Session:
            paths = []

            def request(self, path, data=None, headers=None, method=None):
                self.paths.append(path)
                if path == "/redfish/v1/Systems":
                    return 301, {"Location": "https://10.0.0.9/redfish/v1/Systems/"}, b""
                return 200, {}, b'{"Members": []}'

        session = Session()
        client = redfish.RedfishClient(TARGET, session=session, base="https://10.0.0.9")
        self.assertEqual(client.get("/redfish/v1/Systems"), {"Members": []})
        self.assertEqual(session.paths, ["/redfish/v1/Systems", "/redfish/v1/Systems/"])

    def test_redirect_cannot_send_credentials_to_another_host_or_replay_a_write(self):
        class Session:
            calls = 0

            def request(self, path, data=None, headers=None, method=None):
                self.calls += 1
                return 301, {"Location": "https://other.example/redfish/v1/Systems/"}, b""

        session = Session()
        client = redfish.RedfishClient(TARGET, session=session, base="https://10.0.0.9")
        with self.assertRaises(IpmiError):
            client.get("/redfish/v1/Systems")
        with self.assertRaises(IpmiError):
            client.patch("/redfish/v1/Systems/1", {"IndicatorLED": "Off"})
        self.assertEqual(session.calls, 2)


class TruncatedHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        # A chunked reply cut off mid-chunk, as a flaky BMC sends (IncompleteRead).
        self.wfile.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
                         b"64\r\nshort")

    def log_message(self, *args):
        pass


class WebSessionTruncatedReplyTest(unittest.TestCase):
    def test_a_cut_off_reply_is_a_web_error(self):
        httpd = http.server.HTTPServer(("127.0.0.1", 0), TruncatedHandler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            session = web.Session(f"http://127.0.0.1:{httpd.server_port}", timeout=2)
            with self.assertRaises(web.WebError):
                session.request("/redfish/v1/")
        finally:
            httpd.shutdown()
            httpd.server_close()


class CertificateMetadataTest(unittest.TestCase):
    FIXTURE = Path(__file__).resolve().parent / "fixtures" / "read_adapter" / "x509-public.pem"
    INSIDE = 1577836800  # 2020-01-01T00:00:00Z, the fixture's inclusive not_before boundary
    BEFORE = 1546300800  # 2019-01-01T00:00:00Z
    AFTER = 1924992000   # 2031-01-01T00:00:00Z

    def adapt(self, data, observed_at=INSIDE, **overrides):
        calls = []

        def read():
            calls.append(1)
            if isinstance(data, Exception):
                raise data
            return data

        result = certificate_metadata.adapt_certificate_metadata(
            read,
            server="x10-lab",
            driver="supermicro",
            source="fixture",
            observed_at=observed_at,
            **overrides,
        )
        return result, calls

    def fixture_pem(self):
        return self.FIXTURE.read_bytes()

    def test_public_fixture_identity_validity_and_fingerprint_are_supported(self):
        result, calls = self.adapt(self.fixture_pem())
        output = result.as_dict()
        self.assertEqual(calls, [1])
        self.assertEqual(output["status"], "supported")
        self.assertEqual(output["operation"], "certificate_metadata")
        self.assertEqual(set(output), {"status", "operation", "provenance", "observed_at", "fields", "reason", "missing"})
        identity = output["fields"]["identity"]
        self.assertEqual(identity["subject"], {"common_name": "bmc.example.test", "organization": "Example Operations"})
        self.assertEqual(identity["issuer"], identity["subject"])
        self.assertIn({"type": "dns", "value": "bmc.example.test"}, identity["subject_alt_names"])
        self.assertIn({"type": "ip", "value": "192.0.2.10"}, identity["subject_alt_names"])
        self.assertRegex(output["fields"]["fingerprint_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(output["fields"]["validity"], {
            "not_before": "2020-01-01T00:00:00Z",
            "not_after": "2030-01-01T00:00:00Z",
            "status": "current",
        })

    def test_der_certificate_is_accepted(self):
        der = ssl.PEM_cert_to_DER_cert(self.fixture_pem().decode("ascii"))
        result, _calls = self.adapt(der)
        self.assertEqual(result.status, "supported")
        self.assertEqual(result.fields["identity"]["subject"]["common_name"], "bmc.example.test")

    def test_fixed_clock_positions_and_unknown_time_are_explicit(self):
        current, _ = self.adapt(self.fixture_pem(), self.INSIDE)
        early, _ = self.adapt(self.fixture_pem(), self.BEFORE)
        expired, _ = self.adapt(self.fixture_pem(), self.AFTER)
        unknown, _ = self.adapt(self.fixture_pem(), None)
        self.assertEqual(current.fields["validity"]["status"], "current")
        self.assertEqual(early.fields["validity"]["status"], "not_yet_valid")
        self.assertEqual(expired.fields["validity"]["status"], "expired")
        self.assertEqual(unknown.fields["validity"]["status"], "unknown_time")
        self.assertIsNone(unknown.as_dict()["observed_at"])
        self.assertEqual(unknown.status, "supported")

    def test_malformed_certificate_is_bounded_and_does_not_echo_input(self):
        sentinel = "PAR07_SECRET_SENTINEL"
        result, _calls = self.adapt(("not a certificate " + sentinel).encode())
        rendered = json.dumps(result.as_dict())
        self.assertEqual((result.status, result.reason), ("unavailable", "malformed_response"))
        self.assertNotIn(sentinel, rendered)

    def test_private_key_or_non_certificate_pem_is_an_unsupported_format(self):
        sentinel = "PAR07_PRIVATE_KEY_SENTINEL"
        for sample in (
                ("-----BEGIN RSA PRIVATE KEY-----\n" + sentinel + "\n-----END RSA PRIVATE KEY-----\n").encode(),
                self.fixture_pem() + ("\n-----BEGIN PRIVATE KEY-----\n" + sentinel + "\n-----END PRIVATE KEY-----\n").encode()):
            result, _calls = self.adapt(sample)
            self.assertEqual((result.status, result.reason), ("unsupported", "unsupported_format"))
            self.assertNotIn(sentinel, json.dumps(result.as_dict()))

    def test_missing_certificate_parser_is_an_explicit_unsupported_state(self):
        with mock.patch.object(certificate_metadata, "x509", None):
            result, calls = self.adapt(self.fixture_pem())
        self.assertEqual((result.status, result.reason), ("unsupported", "capability_absent"))
        self.assertEqual(calls, [])

    def test_transport_failure_is_unavailable_and_error_text_is_redacted(self):
        sentinel = "PAR07_TRANSPORT_SENTINEL"
        result, _calls = self.adapt(IpmiError("no answer from " + sentinel, "timeout"))
        self.assertEqual((result.status, result.reason), ("unavailable", "transport_timeout"))
        self.assertNotIn(sentinel, json.dumps(result.as_dict()))

    def test_policy_or_capability_refusal_happens_before_read_invocation(self):
        denied, denied_calls = self.adapt(self.fixture_pem(), permitted=False)
        unsupported, unsupported_calls = self.adapt(self.fixture_pem(), supported=False)
        self.assertEqual((denied.status, denied.reason), ("denied", "policy_denied"))
        self.assertEqual((unsupported.status, unsupported.reason), ("unsupported", "capability_absent"))
        self.assertEqual((denied_calls, unsupported_calls), ([], []))

    def test_encoded_certificate_is_not_retained_in_the_result(self):
        pem = self.fixture_pem().decode("ascii")
        result, _calls = self.adapt(pem)
        self.assertEqual(result.status, "supported")
        self.assertNotIn(pem.splitlines()[1], json.dumps(result.as_dict()))
        self.assertNotIn("BEGIN CERTIFICATE", json.dumps(result.as_dict()))


if __name__ == "__main__":
    unittest.main()
