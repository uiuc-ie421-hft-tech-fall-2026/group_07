"""IPMI telemetry adapter keeps the sidecar schema and safe power semantics."""

import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

import bmc_dump_fixture


SERVICE = Path(__file__).resolve().parents[1] / "services/kvm-bmc"
sys.path.insert(0, str(SERVICE))
import ipmi_client  # noqa: E402
import probe  # noqa: E402

spec = importlib.util.spec_from_file_location("bmc_sidecar_main", SERVICE / "main.py")
sidecar_main = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sidecar_main)


class Driver:
    def __init__(self):
        self.actions = []
        self.event_reads = 0
        self.info_reads = 0

    def power_state(self):
        return "on"

    def sensors(self, thresholds=False, max_age=0):
        return [{"name": "CPU Temp", "value": 42, "unit": "degrees C", "status": "ok"},
                {"name": "FAN1", "value": 1700, "unit": "RPM", "status": "ok"}]

    def event_log(self, last=100):
        self.event_reads += 1
        return {"events": [{"id": "1", "date": "11/02/2026", "time": "14:05:31", "sensor": "FAN1",
                            "event": "lower critical"},
                           {"id": "e", "date": "Pre-Init", "time": "0000000057", "sensor": "Voltage VBAT",
                            "event": "Lower Non-critical going low"}]}

    def bmc_info(self):
        self.info_reads += 1
        return {"firmware": "3.48"}

    def power(self, action):
        self.actions.append(action)
        return {"power_before": "on"}


class IpmiSidecarTest(unittest.TestCase):
    def test_normalizes_telemetry_and_maps_graceful_off(self):
        driver = Driver()
        client = ipmi_client.IpmiClient({"host": "192.0.2.1"}, driver=driver)
        data = client.snapshot()
        self.assertEqual((data["protocol"], data["power"], data["firmwareVersion"]),
                         ("ipmi", {"state": "on", "source": "bmc"}, "3.48"))
        self.assertEqual([sensor["name"] for sensor in data["sensors"]], ["CPU Temp", "FAN1"])
        self.assertEqual(data["events"][0]["message"], "FAN1 lower critical")
        # A dated SEL row keeps its time; a Pre-Init row (before the BMC clock was set) says why it has none.
        self.assertEqual(data["events"][0]["ts"], "2026-11-02T14:05:31")
        self.assertNotIn("time_note", data["events"][0])
        self.assertEqual((data["events"][1]["ts"], data["events"][1]["time_note"]),
                         (None, "logged before the BMC clock was set"))
        client.snapshot()
        self.assertEqual((driver.event_reads, driver.info_reads), (1, 1))
        self.assertEqual(client.power_action("off")["ipmi_action"], "soft")
        self.assertEqual(client.power_action("force_off")["ipmi_action"], "off")
        self.assertEqual(driver.actions, ["soft", "off"])
        with self.assertRaises(probe.ProbeError):
            client.power_action("invalid")

    def test_dump_sections_read_fresh_detail_without_users_or_lan_settings(self):
        driver = Driver()
        reads = []
        driver.chassis_status = lambda: reads.append("chassis") or {"power": "on", "cooling_fault": False}
        driver.inventory = lambda: reads.append("inventory") or {
            "bmc": {"firmware": "3.19"}, "fru": {"Board Product": "X9DRL-3F/iF"}}
        driver.sensors = lambda thresholds=False, max_age=0: reads.append(("sensors", thresholds)) or [
            {"name": f"S{i}", "value": i} for i in range(200)]
        driver.event_log = lambda last=100: reads.append(("sel", last)) or {
            "entries": 300, "percent_used": "60%", "overflow": None, "last_add_time": "x", "events": [{}] * 300}
        driver.users = driver.lan_config = lambda *_: self.fail("not part of a dump")
        sections = ipmi_client.IpmiClient({"host": "192.0.2.1"}, driver=driver).dump_sections()
        self.assertEqual([name for name, _ in sections], ["power", "chassis", "inventory", "sensors", "sel"])
        results = {name: read() for name, read in sections}
        self.assertEqual(results["power"], "on")
        self.assertEqual(results["inventory"], {"bmc": {"firmware": "3.19"}, "fru": {"Board Product": "X9DRL-3F/iF"}})
        self.assertEqual(len(results["sensors"]), 128)
        self.assertEqual((results["sel"]["entries"], len(results["sel"]["events"])), (300, 256))
        self.assertIn(("sensors", True), reads)  # with thresholds, unlike the quick poll
        self.assertIn(("sel", 256), reads)

    @unittest.skipIf(sys.platform == "win32", "config mode check is POSIX")
    def test_ipmi_config_is_explicit_and_restricts_driver(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bmc.conf"
            path.write_text("ENABLED=1\nHOST=192.0.2.1\nUSER=admin\nPASSWORD=secret\n"
                            "PREFER=ipmi\nIPMI_DRIVER=supermicro-x9\n")
            path.chmod(0o600)
            config = probe.read_config(path)
            self.assertEqual((config["prefer"], config["ipmi_driver"]), ("ipmi", "supermicro-x9"))


class IpmiFallbackDumpTest(unittest.TestCase):
    """The IPMI fallback generation through the same product dump: normalized sections,
    per-section origin operations, the allowed model sentinel kept, nothing sensitive read."""

    def make_cache(self):
        calls = []
        driver = bmc_dump_fixture.FixtureIpmiDriver(calls)

        def factory(_config):
            return ipmi_client.IpmiClient({"host": bmc_dump_fixture.FIXTURE_HOST,
                                           "user": bmc_dump_fixture.FIXTURE_USER,
                                           "password": bmc_dump_fixture.FIXTURE_PASSWORD},
                                          driver=driver)

        cache = sidecar_main.SnapshotCache({"enabled": True, "poll_interval_s": 30,
                                            "prefer": "ipmi"}, client_factory=factory)
        return cache, calls

    def test_ipmi_product_dump_matches_sections_with_operation_origins_and_no_sentinels(self):
        cache, calls = self.make_cache()
        dump = sidecar_main.Dumper(cache, interval_s=0).run()
        self.assertEqual((dump["format"], dump["protocol"]), ("kvm-bmc-dump/1", "ipmi"))
        self.assertEqual(sorted(dump["sections"]), ["chassis", "inventory", "power", "sel", "sensors"])
        self.assertEqual((dump["errors"], dump["skipped"]), ({}, []))
        # Each section names the driver operation it came from.
        self.assertEqual(dump["origins"]["power"], {"reads": ["power_state"]})
        self.assertEqual(dump["origins"]["chassis"], {"reads": ["chassis_status"]})
        self.assertEqual(dump["origins"]["inventory"], {"reads": ["inventory"]})
        self.assertEqual(dump["origins"]["sensors"], {"reads": ["sensors(thresholds)"]})
        self.assertEqual(dump["origins"]["sel"], {"reads": ["event_log(last=256)"]})
        # The origin operations are exactly what the driver was asked to do, in order.
        self.assertEqual(calls, ["power_state", "chassis_status", "inventory",
                                 "sensors(thresholds)", "event_log(last=256)"])
        # Vendor identity and the allowed model sentinel survive the fallback path.
        inventory = dump["sections"]["inventory"]
        self.assertEqual(inventory["fru"]["Board Product"], bmc_dump_fixture.MODEL_SENTINEL)
        self.assertEqual(inventory["bmc"]["manufacturer"], "FixtureOEM")
        self.assertEqual(inventory["bmc"]["firmware"], "3.91-fixture")
        # Sensor units pass through normalized.
        units = {sensor["name"]: sensor["unit"] for sensor in dump["sections"]["sensors"]}
        self.assertEqual(units, {"CPU Temp": "degrees C", "FAN1": "RPM"})
        body = json.dumps(dump)
        self.assertIn(bmc_dump_fixture.MODEL_SENTINEL, body)
        self.assertNotIn(bmc_dump_fixture.PRIVATE_SENTINEL, body)
        self.assertNotIn(bmc_dump_fixture.FIXTURE_USER, body)
        self.assertNotIn(bmc_dump_fixture.FIXTURE_PASSWORD, body)
        # User lists and LAN settings stay unread: the fixture driver fails the test
        # if either is invoked, and no section errored.
        self.assertEqual(dump["errors"], {})


if __name__ == "__main__":
    unittest.main()
