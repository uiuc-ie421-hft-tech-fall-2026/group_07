"""Adaptive fan control: decisions, hand-back failsafes, backends and the sidecar API."""

from http.server import ThreadingHTTPServer
import importlib.util
import contextlib
import io
import json
from pathlib import Path
import queue
import stat
import sys
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.request


SERVICE = Path(__file__).resolve().parents[1] / "services/kvm-bmc"
sys.path.insert(0, str(SERVICE))
import fans  # noqa: E402
import ipmi_client  # noqa: E402  (puts services/kvm-mcp on the path, for ipmi)
import ipmi  # noqa: E402
import probe  # noqa: E402

spec = importlib.util.spec_from_file_location("bmc_sidecar_for_fans", SERVICE / "main.py")
sidecar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sidecar)


def sensor(sensor_id, value, unit="Cel", status="ok", name=None, **extra):
    return {"id": sensor_id, "name": name or sensor_id, "value": value, "unit": unit, "status": status, **extra}


def snapshot(*sensors, stale=False):
    return {"reachable": True, "stale": stale, "observed_at": "2026-11-17T12:00:00+00:00",
            "sensors": list(sensors)}


def cool_server(cpu=50.0, disk=35.0):
    return snapshot(sensor("cpu1", cpu, name="CPU1 Temp"), sensor("cpu2", cpu - 2, name="CPU2 Temp"),
                    sensor("nvme0", disk, name="NVMe0 Temp"), sensor("sys", 30, name="System Temp"),
                    sensor("fan1", 900, unit="RPM", name="FAN1"))


# `ipmitool sdr elist` rows as a Supermicro X9 prints them (tests/fixtures/fake_ipmitool.py).
X9_SDR = """CPU1 Temp        | 01h | ok  |  3.1 | 38 degrees C
CPU2 Temp        | 02h | ok  |  3.2 | 41 degrees C
System Temp      | 11h | ok  |  7.1 | 30 degrees C
Peripheral Temp  | 12h | ok  |  7.2 | 36 degrees C
FAN1             | 41h | ok  | 29.1 | 3375 RPM
FAN2             | 42h | ns  | 29.2 | No Reading
FANA             | 45h | ok  | 29.5 | 700 RPM
"""


def sdr_row(text, name, status=None, reading=None):
    """The sdr elist text with one sensor's status or reading replaced."""
    rows = []
    for line in text.splitlines():
        cells = [cell.strip() for cell in line.split("|")]
        if cells[0] == name:
            cells[2] = status or cells[2]
            cells[4] = reading or cells[4]
        rows.append(" | ".join(cells))
    return "\n".join(rows) + "\n"


class SdrDriver:
    """Stands in for the MCP IPMI driver; its sensors are sdr elist text, parsed as that driver parses it."""

    def __init__(self, sdr, power):
        self.sdr = sdr
        self.power = power

    def power_state(self):
        return self.power

    def sensors(self, thresholds=False, max_age=0):
        return ipmi.parse_sdr_elist(self.sdr)

    def event_log(self, last=100):
        return {"events": []}

    def bmc_info(self):
        return {"firmware": "3.48"}


def ipmi_snapshot(sdr, power="on"):
    """What the sidecar hands the controller for a BMC read over IPMI (PREFER=ipmi, as for the X9)."""
    data = ipmi_client.IpmiClient({"host": "192.0.2.1"}, driver=SdrDriver(sdr, power)).snapshot()
    return {"stale": False, "observed_at": "2026-11-17T12:00:00+00:00", **data}


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Harness:
    def __init__(self, control=True, state_path=None, backend=None, host=None):
        self.clock = Clock()
        self.backend = backend or fans.DryRunBackend()
        config = {"enabled": True, "fan_control": control, "fan_min_duty": 20,
                  "fan_zones": fans.parse_zones(None)}
        if host is not None:
            config["host"] = host
        self.config = config
        self.controller = fans.FanController(config, backend=self.backend, clock=self.clock,
                                             wall=lambda: 1_800_000_000, state_path=state_path or "")

    def tick(self, data, seconds=3):
        self.clock.now += seconds
        self.controller.tick(data)
        return self.controller.state()


class RecordingBackend(fans.DryRunBackend):
    """A dry-run board that records reads, writes and injectable read/write failures."""

    def __init__(self, mode="standard"):
        super().__init__()
        self.mode = mode
        self.events = []
        self.fail_reads = False
        self.fail_writes = False
        self.read_error = "mode read failed"
        self.write_error = "mode write failed"
        self.reported_mode = None

    def read_mode(self):
        mode = self.reported_mode or self.mode
        self.events.append(("read_mode", mode))
        if self.fail_reads:
            raise fans.FanError(self.read_error)
        return mode

    def set_mode(self, mode):
        self.events.append(("set_mode", mode))
        if self.fail_writes:
            raise fans.FanError(self.write_error)
        super().set_mode(mode)

    def set_duty(self, zone, duty):
        self.events.append(("set_duty", zone, duty))
        super().set_duty(zone, duty)


class ConfigTest(unittest.TestCase):
    def test_zone_and_setting_validation(self):
        self.assertEqual(fans.parse_zones("0=cpu,dimm;1=disk"), [(0, ("cpu", "dimm")), (1, ("disk",))])
        for bad in ("x=cpu", "9=cpu", "0=", "0=gpu", "0=cpu;0=disk"):
            with self.assertRaises(fans.FanError, msg=bad):
                fans.parse_zones(bad)
        config = fans.fan_config({})
        self.assertFalse(config["fan_control"])
        self.assertEqual((config["fan_backend"], config["fan_driver"]), ("auto", "auto"))
        self.assertEqual(config["fan_min_duty"], 20)
        for key, value in (("FAN_CONTROL", "yes"), ("FAN_BACKEND", "magic"), ("FAN_MIN_DUTY", "5"),
                           ("FAN_DRIVER", "hpe")):
            with self.assertRaises(fans.FanError):
                fans.fan_config({key: value})

    def test_sensors_are_classified_with_bmc_thresholds(self):
        self.assertEqual(fans.classify({"name": "CPU2 Temp"}), "cpu")
        self.assertEqual(fans.classify({"name": "P1-DIMMA1 Temp"}), "dimm")
        self.assertEqual(fans.classify({"name": "Peripheral Temp"}), "peripheral")
        self.assertEqual(fans.classify({"name": "Temp 7"}), "system")
        self.assertEqual(fans.thresholds({}, "cpu", 0), (70, 85))
        self.assertEqual(fans.thresholds({}, "cpu", 5), (75, 85))
        # The BMC's critical threshold pulls the limit (and the target) down.
        self.assertEqual(fans.thresholds({"upper_critical": 80}, "cpu", 0), (65, 75))
        self.assertTrue(fans.is_temperature(sensor("x", 1)))
        self.assertTrue(fans.is_fan(sensor("FAN1", 900, unit="RPM")))
        self.assertFalse(fans.is_temperature(sensor("12V", 12.1, unit="V")))


class ControllerTest(unittest.TestCase):
    def test_advise_mode_recommends_without_writing(self):
        h = Harness(control=False)
        state = h.tick(cool_server())
        self.assertEqual(state["mode"], "advise")
        cpu = state["zones"][0]
        self.assertEqual(cpu["label"], "CPU zone")
        self.assertEqual(cpu["duty"], 30)  # balanced floor while everything is under target
        self.assertEqual(cpu["hottest"]["name"], "CPU1 Temp")
        self.assertRegex(cpu["reason"], r"CPU1 Temp 50 °C is 20 °C under its 70 °C target")
        for _ in range(12):
            state = h.tick(cool_server(cpu=80))
        self.assertGreater(state["zones"][0]["duty"], 60)
        self.assertEqual(h.backend.writes, [])
        self.assertTrue(any(item["text"].startswith("Would set cpu zone") for item in state["decisions"]))
        with self.assertRaises(fans.FanError) as denied:
            h.controller.configure(mode="auto")
        self.assertEqual(str(denied.exception), "fan_control_disabled")

    def test_duty_moves_gradually_and_settles_back_to_the_floor(self):
        h = Harness()
        first = h.tick(cool_server(cpu=78))["zones"][0]["duty"]
        second = h.tick(cool_server(cpu=78))["zones"][0]["duty"]
        self.assertLessEqual(second - first, fans.MAX_STEP)
        for _ in range(60):
            state = h.tick(cool_server(cpu=40))
        self.assertEqual(state["zones"][0]["duty"], 30)
        state = h.controller.configure(profile="quiet")
        state = h.tick(cool_server(cpu=40))
        self.assertEqual(state["min_duty"], 20)
        self.assertLess(state["zones"][0]["duty"], 30)

    def test_limits_critical_sensors_and_failed_fans_force_full_speed(self):
        h = Harness()
        h.tick(cool_server())
        state = h.tick(cool_server(cpu=86))
        self.assertEqual(state["zones"][0]["duty"], 100)
        self.assertRegex(state["zones"][0]["reason"], "at or over its 85 °C limit")
        self.assertLess(state["zones"][1]["duty"], 100)  # the peripheral zone does not watch CPUs
        failed = cool_server()
        failed["sensors"].append(sensor("fan4", 0, unit="RPM", status="crit", name="FAN4"))
        state = h.tick(failed)
        self.assertEqual([zone["duty"] for zone in state["zones"]], [100, 100])
        self.assertRegex(state["override"], "FAN4 reports a critical state")
        state = h.tick(cool_server())
        self.assertEqual(state["zones"][0]["duty"], 90)  # comes down one step at a time

    def test_a_failed_fan_or_critical_temperature_read_over_ipmi_forces_full_speed(self):
        # Over IPMI the statuses are "critical" and "non-recoverable", where Redfish telemetry says "crit".
        h = Harness()
        h.controller.configure(mode="auto")
        state = h.tick(ipmi_snapshot(X9_SDR))
        self.assertIsNone(state["override"])
        self.assertEqual([zone["duty"] for zone in state["zones"]], [30, 30])
        for status in ("cr", "lcr", "nr", "lnr"):
            with self.subTest(status=status):
                h.backend.writes.clear()
                state = h.tick(ipmi_snapshot(sdr_row(X9_SDR, "FANA", status, "0 RPM")))
                self.assertRegex(state["override"] or "", "FANA reports a critical state")
                self.assertEqual([zone["duty"] for zone in state["zones"]], [100, 100])
                self.assertEqual(h.backend.writes, [("duty", 0, 100), ("duty", 1, 100)])
                self.assertIsNone(h.tick(ipmi_snapshot(X9_SDR))["override"])
        for status in ("ucr", "unr"):
            with self.subTest(status=status):
                state = h.tick(ipmi_snapshot(sdr_row(X9_SDR, "Peripheral Temp", status)))
                self.assertRegex(state["override"] or "", "Peripheral Temp reports a critical temperature")
                self.assertEqual([zone["duty"] for zone in state["zones"]], [100, 100])
        # A warning, or a fan header with nothing on it, is not a failure.
        for name, status in (("FANA", "nc"), ("FANA", "lnc"), ("CPU1 Temp", "unc"), ("FAN2", "ns")):
            with self.subTest(name=name, status=status):
                self.assertIsNone(h.tick(ipmi_snapshot(sdr_row(X9_SDR, name, status)))["override"])

    def test_a_fan_the_bmc_keeps_failing_over_ipmi_is_reported(self):
        # 375 and 700 RPM are too close for the speed rule: only the status says the BMC failed the fan.
        h = Harness(control=False)
        for index in range(10):
            low = index % 2 == 0
            state = h.tick(ipmi_snapshot(sdr_row(X9_SDR, "FANA", "cr" if low else "ok",
                                                 "375 RPM" if low else "700 RPM")), 10)
        self.assertEqual([warning["name"] for warning in state["warnings"]], ["FANA"])
        self.assertGreaterEqual(state["warnings"][0]["swings"], 4)

    def test_a_temperature_sensor_that_stops_reading_runs_its_zones_full(self):
        # The CPU sensor goes blind while the CPU is the hottest part. The zone must not ease down
        # to what the cooler sensors left in it (System Temp) ask for.
        blind = sdr_row(X9_SDR, "CPU1 Temp", "ns", "No Reading")
        h = Harness()
        h.controller.configure(mode="auto")
        state = h.tick(ipmi_snapshot(sdr_row(X9_SDR, "CPU1 Temp", reading="84 degrees C")))
        self.assertGreater(state["zones"][0]["duty"], 80)
        h.backend.writes.clear()
        state = h.tick(ipmi_snapshot(blind))
        self.assertEqual(state["zones"][0]["duty"], 100)
        self.assertEqual(state["zones"][0]["reason"], "CPU1 Temp has stopped reading")
        self.assertIn(("duty", 0, 100), h.backend.writes)
        # The peripheral zone does not watch CPUs, and nothing is "critical": only zone 0 is forced.
        self.assertLess(state["zones"][1]["duty"], 100)
        self.assertIsNone(state["override"])
        for _ in range(5):
            state = h.tick(ipmi_snapshot(blind))
        self.assertEqual(state["zones"][0]["duty"], 100)  # for as long as it stays blind
        # It reads again: back to modulating, one step at a time.
        state = h.tick(ipmi_snapshot(X9_SDR))
        self.assertEqual(state["zones"][0]["duty"], 90)
        self.assertRegex(state["zones"][0]["reason"], "CPU1 Temp 38 °C is 32 °C under its 70 °C target")

        # A sensor two zones share (System Temp, by default) forces both; so does one that
        # disappears from the list rather than reading nothing.
        both = Harness()
        both.tick(ipmi_snapshot(X9_SDR))
        state = both.tick(ipmi_snapshot(sdr_row(X9_SDR, "System Temp", "ns", "No Reading")))
        self.assertEqual([zone["duty"] for zone in state["zones"]], [100, 100])
        gone = Harness()
        gone.tick(cool_server())
        state = gone.tick(snapshot(sensor("cpu1", 50, name="CPU1 Temp"), sensor("nvme0", 35, name="NVMe0 Temp"),
                                   sensor("sys", 30, name="System Temp")))
        self.assertEqual(state["zones"][0]["reason"], "CPU2 Temp has stopped reading")
        self.assertLess(state["zones"][1]["duty"], 100)
        two = Harness()
        two.tick(cool_server())
        state = two.tick(snapshot(sensor("cpu1", None, name="CPU1 Temp"), sensor("cpu2", None, name="CPU2 Temp"),
                                  sensor("nvme0", 35, name="NVMe0 Temp"), sensor("sys", 30, name="System Temp")))
        self.assertEqual(state["zones"][0]["reason"], "CPU1 Temp has stopped reading (and 1 more)")

    def test_a_numeric_placeholder_with_no_reading_status_is_not_a_cold_reading(self):
        # Some BMCs report a number even while the status says there is no valid reading. Treating
        # that placeholder as 0 °C would ramp the zone toward the floor exactly when it went blind.
        h = Harness()
        h.controller.configure(mode="auto")
        h.tick(ipmi_snapshot(X9_SDR))
        blind = sdr_row(X9_SDR, "CPU1 Temp", "ns", "0 degrees C")
        state = h.tick(ipmi_snapshot(blind))
        self.assertEqual(state["zones"][0]["duty"], 100)
        self.assertEqual(state["zones"][0]["reason"], "CPU1 Temp has stopped reading")

    def test_a_sensor_that_never_read_or_a_server_that_is_off_is_not_a_failure(self):
        # A probe that is not fitted reads nothing from the start: that is no reason for full speed.
        absent = X9_SDR + "P1-DIMMA2 Temp   | B1h | ns  | 32.2 | No Reading\n"
        h = Harness()
        for _ in range(3):
            state = h.tick(ipmi_snapshot(absent))
        self.assertEqual([zone["duty"] for zone in state["zones"]], [30, 30])

        # Powered off, the CPU sensors rightly read nothing; System Temp (on standby power) goes on.
        off = sdr_row(sdr_row(X9_SDR, "CPU1 Temp", "ns", "No Reading"), "CPU2 Temp", "ns", "No Reading")
        state = h.tick(ipmi_snapshot(off, power="off"))
        self.assertEqual([zone["duty"] for zone in state["zones"]], [30, 30])
        self.assertRegex(state["zones"][0]["reason"], "System Temp 30 °C")
        # Powered on again, they read nothing until the firmware has started them. They were not
        # reading before this power-on, so this is not a failure either.
        state = h.tick(ipmi_snapshot(off, power="on"))
        self.assertEqual([zone["duty"] for zone in state["zones"]], [30, 30])
        state = h.tick(ipmi_snapshot(X9_SDR, power="on"))
        self.assertEqual([zone["duty"] for zone in state["zones"]], [30, 30])
        # From here on one that stops has failed.
        state = h.tick(ipmi_snapshot(sdr_row(X9_SDR, "CPU2 Temp", "ns", "No Reading"), power="on"))
        self.assertEqual(state["zones"][0]["reason"], "CPU2 Temp has stopped reading")

    def test_an_unknown_power_state_does_not_excuse_a_sensor_that_stops(self):
        # The BMC did not say whether the server is on. Taking that for "off" would be guessing low.
        for power in ("unknown", None):
            with self.subTest(power=power):
                h = Harness()
                data = cool_server()
                if power:
                    data["power"] = {"state": power, "source": "bmc"}
                h.tick(data)
                data["sensors"][0] = sensor("cpu1", None, name="CPU1 Temp")
                state = h.tick(data)
                self.assertEqual(state["zones"][0]["duty"], 100)
                self.assertEqual(state["zones"][0]["reason"], "CPU1 Temp has stopped reading")

    def test_changing_the_mode_accepts_the_sensors_that_read_now(self):
        # A drive that was pulled, say: its sensor is gone for good. Changing the fan mode starts
        # over with the sensors that read from then on.
        h = Harness()
        h.controller.configure(mode="auto")
        h.tick(cool_server())
        pulled = snapshot(sensor("cpu1", 50, name="CPU1 Temp"), sensor("cpu2", 48, name="CPU2 Temp"),
                          sensor("nvme0", None, name="NVMe0 Temp"), sensor("sys", 30, name="System Temp"))
        state = h.tick(pulled)
        self.assertEqual(state["zones"][1]["reason"], "NVMe0 Temp has stopped reading")
        self.assertEqual(state["zones"][1]["duty"], 100)
        h.controller.configure(profile="quiet")  # not a mode change: still held
        self.assertEqual(h.tick(pulled)["zones"][1]["duty"], 100)
        h.controller.configure(mode="bmc")
        h.controller.configure(mode="auto")
        state = h.tick(pulled)
        self.assertTrue(state["engaged"])
        self.assertRegex(state["zones"][1]["reason"], "System Temp 30 °C")
        self.assertEqual(state["zones"][1]["duty"], 90)  # and eases down from there

    def test_zone_without_readable_sensors_runs_full(self):
        h = Harness()
        state = h.tick(snapshot(sensor("cpu1", 50, name="CPU1 Temp")))
        self.assertEqual(state["zones"][1]["duty"], 100)
        self.assertRegex(state["zones"][1]["reason"], "no readable temperature")

    def test_auto_engages_saves_and_restores_the_bmc_mode(self):
        h = Harness()
        h.backend.mode = "optimal"
        h.controller.configure(mode="auto")
        state = h.tick(cool_server())
        self.assertTrue(state["engaged"])
        self.assertEqual(state["bmc_mode"], "optimal")
        self.assertEqual(h.backend.writes[:3], [("mode", "full"), ("duty", 0, 30), ("duty", 1, 30)])
        h.backend.writes.clear()
        h.tick(cool_server(cpu=51))
        self.assertEqual(h.backend.writes, [])  # under MIN_CHANGE: nothing written
        h.controller.configure(mode="advise")
        self.assertEqual(h.backend.mode, "optimal")
        self.assertFalse(h.controller.state()["engaged"])

    def test_a_pre_existing_full_mode_is_kept_and_restored(self):
        h = Harness()
        h.backend.mode = "full"
        h.controller.configure(mode="auto")
        state = h.tick(cool_server())
        self.assertEqual(state["bmc_mode"], "full")
        self.assertTrue(any(item["kind"] == "engage" and "BMC mode was full" in item["text"]
                            for item in state["decisions"]))
        state = h.controller.configure(mode="advise")
        self.assertEqual(h.backend.mode, "full")
        self.assertTrue(any(item["kind"] == "release" and "(full mode)" in item["text"]
                            for item in state["decisions"]))

    def test_recorded_ownership_restores_the_mode_observed_before_takeover(self):
        for before in ("full", "optimal"):
            with self.subTest(before=before):
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "state.json"
                    h = Harness(state_path=str(path))
                    h.backend.mode = before
                    h.controller.configure(mode="auto")
                    h.tick(cool_server())
                    # The board is still in full mode when the replacement process starts.
                    replacement = fans.DryRunBackend()
                    replacement.mode = "full"
                    restarted = fans.FanController({"enabled": True}, backend=replacement,
                                                   state_path=str(path))
                    self.assertFalse(restarted.engaged)
                    self.assertEqual(replacement.writes, [("mode", before)])
                    self.assertEqual(replacement.mode, before)

    def test_stale_telemetry_hands_fans_back(self):
        h = Harness()
        h.controller.configure(mode="auto")
        h.tick(cool_server())
        for _ in range(fans.STALE_TICKS - 1):
            h.tick({"reachable": False})
        self.assertTrue(h.controller.engaged)  # one bad poll does not hand back
        state = h.tick({"reachable": False})
        self.assertFalse(state["engaged"])
        self.assertEqual(h.backend.mode, "standard")
        self.assertRegex(state["fault"], "stale")
        # Fresh telemetry: still in auto, so the hub takes over again.
        self.assertTrue(h.tick(cool_server())["engaged"])

    def stale_then(self, h):
        h.controller.configure(mode="auto")
        h.tick(cool_server())
        for _ in range(fans.STALE_TICKS):
            state = h.tick({"reachable": False})
        return state

    def test_the_stale_fault_clears_once_the_hub_has_the_fans_again(self):
        h = Harness()
        self.assertRegex(self.stale_then(h)["fault"], "stale")
        state = h.tick(cool_server())
        self.assertEqual((state["engaged"], state["fault"]), (True, None))
        self.assertIn("stale", [item["kind"] for item in h.controller.tuning_data()["incidents"]])

    def test_the_stale_fault_stays_when_control_does_not_resume(self):
        backend = RecordingBackend()
        h = Harness(backend=backend)
        self.stale_then(h)
        backend.set_mode = lambda mode: None      # the takeover write is ignored
        state = h.tick(cool_server())
        self.assertIsNotNone(state["fault"])
        self.assertNotEqual(state["controller_owner"], "hub")

    def test_a_fault_the_stale_one_covered_or_replaced_is_not_cleared(self):
        h = Harness()
        h.controller.configure(mode="auto")
        h.tick(cool_server())
        h.controller.fault = "Could not save the fan recovery state"
        for _ in range(fans.STALE_TICKS):
            h.tick({"reachable": False})
        self.assertIsNotNone(h.tick(cool_server())["fault"])
        h = Harness()
        self.stale_then(h)
        h.controller.fault = "another fault"
        self.assertEqual(h.tick(cool_server())["fault"], "another fault")

    def test_failed_write_falls_back_to_advise(self):
        class Flaky(fans.DryRunBackend):
            def set_duty(self, zone, duty):
                raise fans.FanError("timeout")
        h = Harness(backend=Flaky())
        h.controller.configure(mode="auto")
        state = h.tick(cool_server())
        self.assertEqual(state["mode"], "advise")
        self.assertFalse(state["engaged"])
        self.assertEqual(h.backend.mode, "standard")
        self.assertRegex(state["fault"], "switched to advise mode")
        # The refused raw duty write is a fault trigger, never ownership evidence. The only
        # success signal here is the mode write/readback pair that confirmed hand-back.
        self.assertEqual((state["restore_pending"], state["restore_target"]), (False, "standard"))
        self.assertEqual(state["restore_confirmed_at"], state["observed_mode_at"])
        self.assertEqual((state["observed_mode"], state["last_confirmed_mode"]), ("standard", "standard"))
        self.assertTrue(state["last_confirmed_current"])
        self.assertEqual((state["controller_owner"], state["closed_loop_active"]), ("bmc", False))
        self.assertTrue(all(zone["written"] is None for zone in state["zones"]))

    def test_a_failed_hand_back_write_stays_engaged_and_recorded(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            backend = RecordingBackend("optimal")
            h = Harness(state_path=str(path), backend=backend, host="bmc-one")
            h.controller.configure(mode="auto")
            h.tick(cool_server())
            confirmed = h.controller.state()
            self.assertEqual((confirmed["controller_owner"], confirmed["closed_loop_active"]), ("hub", True))
            self.assertEqual((confirmed["observed_mode"], confirmed["last_confirmed_mode"]), ("full", "full"))
            self.assertTrue(confirmed["last_confirmed_current"])
            backend.fail_writes = True
            self.assertFalse(h.controller.release("test hand-back"))
            state = h.controller.state()
            self.assertTrue(h.controller.engaged)
            self.assertIn("Could not hand the fans back", h.controller.fault)
            # A refused write is only an attempt. The target is visible, but the last
            # confirmed mode is still the takeover's full mode and control stays suppressed.
            self.assertEqual((state["restore_pending"], state["restore_target"]), (True, "optimal"))
            self.assertIsNotNone(state["restore_requested_at"])
            self.assertIsNone(state["restore_confirmed_at"])
            self.assertEqual((state["observed_mode"], state["last_confirmed_mode"]), ("full", "full"))
            self.assertEqual(state["controller_owner"], "unknown")
            self.assertTrue(state["control_suppressed"])
            self.assertIn("hand-back", state["control_suppressed_reason"])
            with self.assertRaises(fans.FanError) as refused:
                h.controller.configure(mode="auto")
            self.assertEqual(str(refused.exception), "fan_restore_unconfirmed")
            saved = json.loads(path.read_text())
            self.assertEqual((saved["engaged"], saved["saved_mode"]), (True, "optimal"))

    def test_bmc_network_loss_during_handback_stays_unresolved_until_it_returns(self):
        backend = RecordingBackend("optimal")
        h = Harness(backend=backend, host="bmc-one")
        h.controller.configure(mode="auto")
        h.tick(cool_server())
        backend.write_error = "ipmitool could not reach the BMC"
        backend.fail_writes = True
        self.assertFalse(h.controller.release("BMC network loss"))
        self.assertTrue(h.controller.engaged)
        self.assertIn("Could not hand the fans back", h.controller.fault)
        self.assertFalse(any(write[0] == "mode" and write[1] == "optimal"
                             for write in backend.writes))

        backend.fail_writes = False
        state = h.tick(cool_server())
        self.assertFalse(state["engaged"])
        self.assertEqual(backend.writes[-1], ("mode", "optimal"))
        self.assertEqual(backend.events[-2:], [("set_mode", "optimal"), ("read_mode", "optimal")])

    def test_a_hand_back_read_failure_is_explicitly_unconfirmed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            backend = RecordingBackend("optimal")
            h = Harness(state_path=str(path), backend=backend, host="bmc-one")
            h.controller.configure(mode="auto")
            h.tick(cool_server())
            before = h.controller.state()
            backend.fail_reads = True
            self.assertFalse(h.controller.release("test hand-back"))
            state = h.controller.state()
            self.assertTrue(h.controller.engaged)
            self.assertIn("hand-back could not be confirmed", h.controller.fault)
            # No newer observation exists when readback fails: the stale full-mode
            # observation remains visible instead of being treated as restoration evidence.
            self.assertEqual((state["observed_mode"], state["observed_mode_at"]),
                             (before["observed_mode"], before["observed_mode_at"]))
            self.assertEqual((state["restore_pending"], state["restore_target"]), (True, "optimal"))
            self.assertEqual(state["controller_owner"], "unknown")
            self.assertIn("hand_back_unconfirmed",
                          [item["kind"] for item in h.controller.tuning_data()["incidents"]])
            self.assertTrue(json.loads(path.read_text())["engaged"])

    def test_a_hand_back_mode_mismatch_is_explicitly_unconfirmed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            backend = RecordingBackend("optimal")
            h = Harness(state_path=str(path), backend=backend, host="bmc-one")
            wall = [1_800_000_000]
            h.controller.wall = lambda: wall[0]
            h.controller.configure(mode="auto")
            h.tick(cool_server())
            wall[0] += 10
            backend.reported_mode = "full"  # the write answers, but the board never leaves full mode
            self.assertFalse(h.controller.release("test hand-back"))
            state = h.controller.state()
            self.assertTrue(h.controller.engaged)
            self.assertIn("hand-back could not be confirmed", h.controller.fault)
            # The requested mode, the contradictory observation and the last confirmed
            # mode are three separate facts. The fresh mismatch is evidence against the
            # restoration, never a successful optimal hand-back.
            self.assertEqual((state["restore_pending"], state["restore_target"]), (True, "optimal"))
            self.assertEqual(state["restore_requested_at"], int(wall[0]))
            self.assertIsNone(state["restore_confirmed_at"])
            self.assertEqual((state["observed_mode"], state["observed_mode_at"]),
                             ("full", int(wall[0])))
            self.assertEqual((state["last_confirmed_mode"], state["last_confirmed_at"]),
                             ("full", int(wall[0] - 10)))
            self.assertEqual(state["controller_owner"], "unknown")
            self.assertTrue(state["control_suppressed"])
            self.assertTrue(json.loads(path.read_text())["engaged"])

            # Only a later matching readback resolves it; then the confirmation time moves.
            backend.reported_mode = None
            wall[0] += 10
            state = h.tick(cool_server())
            self.assertFalse(state["restore_pending"])
            self.assertEqual((state["observed_mode"], state["last_confirmed_mode"]), ("optimal", "optimal"))
            self.assertEqual(state["restore_confirmed_at"], int(wall[0]))
            self.assertEqual(state["last_confirmed_at"], int(wall[0]))
            self.assertTrue(state["last_confirmed_current"])
            self.assertEqual(state["controller_owner"], "bmc")
            self.assertFalse(state["closed_loop_active"])

    def test_an_unconfirmed_hand_back_blocks_duty_until_readback_confirms_it(self):
        backend = RecordingBackend("optimal")
        h = Harness(backend=backend, host="bmc-one")
        h.controller.configure(mode="auto")
        h.tick(cool_server())
        backend.fail_reads = True
        self.assertFalse(h.controller.release("test hand-back"))
        backend.fail_reads = False

        before = list(backend.events)
        state = h.tick(cool_server())
        new_events = backend.events[len(before):]
        self.assertEqual(new_events, [("set_mode", "optimal"), ("read_mode", "optimal")])
        self.assertFalse(state["engaged"])
        self.assertIsNone(state["fault"])  # confirmed now; the failure remains only in the history
        self.assertFalse(any(event[0] == "set_duty" for event in new_events))

        # Only the next control step may take ownership again, with a fresh mode read,
        # durable intent and full-mode readback. The failed restoration is not reused as
        # the new original mode.
        state = h.tick(cool_server())
        self.assertTrue(state["engaged"])
        self.assertEqual(state["bmc_mode"], "optimal")
        self.assertIn(("set_mode", "full"), backend.events[len(before):])
        self.assertTrue(any(event[0] == "set_duty" for event in backend.events[len(before):]))

    def test_an_unconfirmed_takeover_writes_no_duty_and_remains_unresolved(self):
        class ConfirmFails(RecordingBackend):
            def set_mode(self, mode):
                super().set_mode(mode)
                if mode == "full":
                    self.fail_reads = True

        backend = ConfirmFails("optimal")
        h = Harness(backend=backend, host="bmc-one")
        h.controller.configure(mode="auto")
        state = h.tick(cool_server())
        self.assertEqual(state["mode"], "advise")
        self.assertTrue(state["engaged"])
        self.assertFalse(any(event[0] == "set_duty" for event in backend.events))
        self.assertIn("could not be handed back", state["fault"])

        backend.fail_reads = False
        state = h.tick(cool_server())
        self.assertFalse(state["engaged"])
        self.assertIsNone(state["fault"])
        self.assertEqual(backend.events[-2:], [("set_mode", "optimal"), ("read_mode", "optimal")])

    def test_state_survives_restart_and_a_crash_is_handed_back(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fans/state.json"
            h = Harness(state_path=str(path))
            h.backend.mode = "heavy_io"
            h.controller.configure(mode="auto", profile="cool")
            h.tick(cool_server())
            saved = json.loads(path.read_text())
            self.assertEqual((saved["mode"], saved["profile"], saved["engaged"], saved["saved_mode"]),
                             ("auto", "cool", True, "heavy_io"))
            # A new process finds the hub still engaged and hands back first.
            backend = fans.DryRunBackend()
            backend.mode = "full"
            restarted = fans.FanController({"enabled": True, "fan_control": True}, backend=backend,
                                           state_path=str(path))
            self.assertEqual(backend.mode, "heavy_io")
            self.assertFalse(restarted.engaged)
            self.assertEqual((restarted.mode, restarted.profile), ("auto", "cool"))
            self.assertFalse(json.loads(path.read_text())["engaged"])

    def test_a_confirmed_restore_is_bound_to_the_sidecar_target(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            backend = RecordingBackend("optimal")
            h = Harness(state_path=str(path), backend=backend, host="bmc-one")
            h.controller.configure(mode="auto")
            h.tick(cool_server())
            h.controller.configure(mode="advise")
            saved = json.loads(path.read_text())
            self.assertEqual((saved["last_confirmed_mode"], saved["last_confirmed_owner"]["host"]),
                             ("optimal", "bmc-one"))

            config = {"enabled": True, "fan_control": True, "host": "bmc-one"}
            same = fans.FanController(config, backend=RecordingBackend("optimal"), state_path=str(path))
            same_state = same.state()
            self.assertEqual(same_state["last_confirmed_mode"], "optimal")
            self.assertTrue(same_state["last_confirmed_current"])
            self.assertEqual(same_state["target_identity"]["host"], "bmc-one")

            # Reusing the state file after the sidecar is pointed elsewhere must not carry
            # the former host's confirmation forward as evidence about the replacement.
            swapped = fans.FanController({**config, "host": "bmc-two"},
                                         backend=RecordingBackend("optimal"), state_path=str(path))
            swapped_state = swapped.state()
            self.assertEqual(swapped_state["last_confirmed_mode"], "optimal")
            self.assertFalse(swapped_state["last_confirmed_current"])
            self.assertEqual(swapped_state["target_identity"]["host"], "bmc-two")
            self.assertFalse(swapped_state["ownership_blocked"])
            self.assertFalse(swapped_state["control_suppressed"])

    def test_backend_only_confirmation_is_not_portable_across_a_restart(self):
        """A backend driver name is evidence in-process, not a BMC identity after one."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            h = Harness(state_path=str(path))  # no configured host: only the dry-run backend is known
            h.controller.configure(mode="auto")
            h.tick(cool_server())
            self.assertTrue(h.controller.state()["last_confirmed_current"])
            h.controller.configure(mode="advise")
            self.assertTrue(h.controller.state()["last_confirmed_current"])

            restarted = fans.FanController({"enabled": True, "fan_control": True},
                                           backend=fans.DryRunBackend(), state_path=str(path))
            state = restarted.state()
            self.assertEqual(state["last_confirmed_mode"], "standard")
            self.assertFalse(state["last_confirmed_current"])

    def test_an_interrupted_restore_waits_for_fresh_matching_readback(self):
        class InterruptRestore(RecordingBackend):
            interrupt = False

            def set_mode(self, mode):
                super().set_mode(mode)
                if self.interrupt and mode == "optimal":
                    raise RuntimeError("interrupted after the restore write")

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            backend = InterruptRestore("optimal")
            h = Harness(state_path=str(path), backend=backend, host="bmc-one")
            h.controller.configure(mode="auto")
            h.tick(cool_server())
            backend.interrupt = True
            with self.assertRaises(RuntimeError):
                h.controller.release("interrupted restore")
            self.assertEqual(backend.mode, "optimal")
            self.assertTrue(json.loads(path.read_text())["engaged"])

            # The replacement process repeats the harmless write, but its first readback
            # contradicts it. That is pending/unknown, not a restored success carried over
            # from the interrupted process.
            replacement = RecordingBackend("optimal")
            replacement.reported_mode = "full"
            restarted = fans.FanController(
                {"enabled": True, "fan_control": True, "host": "bmc-one"},
                backend=replacement, state_path=str(path), wall=lambda: 1_800_000_100)
            state = restarted.state()
            self.assertTrue(state["engaged"])
            self.assertEqual((state["restore_pending"], state["restore_target"]), (True, "optimal"))
            self.assertEqual(state["observed_mode"], "full")
            self.assertEqual(state["last_confirmed_mode"], "full")
            self.assertEqual(state["controller_owner"], "unknown")
            self.assertTrue(state["control_suppressed"])

            replacement.reported_mode = None
            state = restarted.tick(cool_server()) or restarted.state()
            self.assertFalse(state["restore_pending"])
            self.assertEqual((state["observed_mode"], state["last_confirmed_mode"]), ("optimal", "optimal"))
            self.assertEqual(state["restore_confirmed_at"], state["observed_mode_at"])
            self.assertTrue(state["last_confirmed_current"])
            self.assertEqual(state["controller_owner"], "bmc")

    def test_partial_recovery_state_without_a_known_mode_is_not_a_permission_to_guess(self):
        for saved in ({"engaged": True}, {"engaged": True, "saved_mode": "unexpected"}):
            with self.subTest(saved=saved), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "state.json"
                path.write_text(json.dumps(saved))
                backend = RecordingBackend("full")
                controller = fans.FanController({"enabled": True}, backend=backend, state_path=str(path))
                self.assertTrue(controller.engaged)
                self.assertEqual(backend.writes, [])
                self.assertNotIn(("set_mode", "standard"), backend.events)
                self.assertIn("not guessing", controller.fault)
                self.assertIn("restore_unresolved",
                              [item["kind"] for item in controller.tuning_data()["incidents"]])

    def test_a_saved_mode_the_backend_cannot_write_is_not_rewritten_as_standard(self):
        class NoOptimal(RecordingBackend):
            def supports_mode(self, mode):
                return mode != "optimal"

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            path.write_text(json.dumps({"engaged": True, "saved_mode": "optimal"}))
            backend = NoOptimal("full")
            controller = fans.FanController({"enabled": True}, backend=backend, state_path=str(path))
            self.assertTrue(controller.engaged)
            self.assertEqual(backend.writes, [])
            self.assertNotIn(("set_mode", "standard"), backend.events)
            self.assertIn("does not support optimal", controller.fault)

    def test_damaged_owner_evidence_is_unresolved_instead_of_legacy_trust(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            path.write_text(json.dumps({"mode": "auto", "engaged": True, "saved_mode": "optimal",
                                        "owner": "not-an-object"}))
            backend = RecordingBackend("full")
            controller = fans.FanController({"enabled": True, "fan_control": True, "host": "bmc-one"},
                                            backend=backend, state_path=str(path))
            self.assertTrue(controller.engaged)
            self.assertEqual(backend.writes, [])
            self.assertEqual(backend.events, [])
            self.assertIn("ownership evidence is damaged", controller.fault)
            controller.tick(cool_server())
            self.assertEqual(backend.writes, [])

    def test_damaged_owner_evidence_survives_a_profile_save_and_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            path.write_text(json.dumps({"mode": "auto", "engaged": True, "saved_mode": "optimal",
                                        "owner": "not-an-object"}))
            first_backend = RecordingBackend("full")
            first = fans.FanController({"enabled": True, "fan_control": True, "host": "bmc-one"},
                                       backend=first_backend, state_path=str(path))
            first.configure(profile="cool")
            saved = json.loads(path.read_text())
            self.assertIn("owner", saved)
            self.assertIsNone(saved["owner"])

            second_backend = RecordingBackend("full")
            restarted = fans.FanController({"enabled": True, "fan_control": True, "host": "bmc-one"},
                                           backend=second_backend, state_path=str(path))
            self.assertTrue(restarted.engaged)
            self.assertTrue(restarted.ownership_blocked)
            self.assertEqual(second_backend.writes, [])
            self.assertEqual(second_backend.events, [])
            self.assertIn("ownership evidence is damaged", restarted.fault)

    def test_restart_identity_uses_hardware_evidence_when_present(self):
        def take_over(path, backend, host):
            harness = Harness(state_path=str(path), backend=backend, host=host)
            harness.controller.configure(mode="auto")
            harness.tick(cool_server())

        identity_one = {"guid": "guid-one", "serial": "serial-one", "board": "BOARD-X"}
        identity_two = {"guid": "guid-two", "serial": "serial-two", "board": "BOARD-X"}
        with tempfile.TemporaryDirectory() as directory:
            # Same address, different hardware: contradiction is a mismatch even though the host matches.
            path = Path(directory) / "different.json"
            original = RecordingBackend("optimal")
            original.ownership_identity = identity_one
            take_over(path, original, "bmc-one")
            replacement = RecordingBackend("full")
            replacement.ownership_identity = identity_two
            restarted = fans.FanController({"enabled": True, "fan_control": True, "host": "bmc-one"},
                                           backend=replacement, state_path=str(path))
            self.assertTrue(restarted.engaged)
            self.assertEqual(replacement.writes, [])
            self.assertIn("different BMC", restarted.fault)

        with tempfile.TemporaryDirectory() as directory:
            # Same hardware at a new management address: shared GUID and serial prove ownership.
            path = Path(directory) / "same.json"
            original = RecordingBackend("optimal")
            original.ownership_identity = identity_one
            take_over(path, original, "bmc-old")
            replacement = RecordingBackend("full")
            replacement.ownership_identity = dict(identity_one)
            restarted = fans.FanController({"enabled": True, "fan_control": True, "host": "bmc-new"},
                                           backend=replacement, state_path=str(path))
            self.assertFalse(restarted.engaged)
            self.assertEqual(replacement.writes, [("mode", "optimal")])

    def test_restart_with_changed_identity_does_not_touch_the_replacement(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            original = RecordingBackend("optimal")
            h = Harness(state_path=str(path), backend=original, host="bmc-one")
            h.controller.configure(mode="auto")
            h.tick(cool_server())
            saved = json.loads(path.read_text())
            self.assertEqual(saved["owner"]["host"], "bmc-one")

            # The process restarts with bmc.conf pointed at a different BMC. The old board may
            # still be hub-owned; writing its saved mode to this replacement would be cross-control.
            replacement = RecordingBackend("full")
            restarted = fans.FanController({"enabled": True, "fan_control": True, "host": "bmc-two"},
                                           backend=replacement, state_path=str(path))
            self.assertTrue(restarted.engaged)
            self.assertEqual(replacement.writes, [])
            self.assertEqual(replacement.events, [])
            self.assertIn("different BMC", restarted.fault)
            saved = json.loads(path.read_text())
            self.assertTrue(saved["engaged"])
            self.assertEqual(saved["owner"]["host"], "bmc-one")

            # The recovered mode was auto, but the unresolved ownership suppresses a fresh takeover
            # of the replacement as well as the cross-board hand-back.
            restarted.tick(cool_server())
            self.assertEqual(replacement.writes, [])
            self.assertEqual(replacement.events, [])
            self.assertIn("different BMC", restarted.fault)
            blocked = restarted.state()
            self.assertEqual((blocked["controller_owner"], blocked["control_suppressed"]), ("unknown", True))
            self.assertFalse(blocked["owner_matches_target"])
            self.assertEqual(blocked["target_identity"]["host"], "bmc-two")
            with self.assertRaises(fans.FanError) as refused:
                restarted.configure(mode="auto")
            self.assertEqual(str(refused.exception), "fan_ownership_uncertain")

            # Operator setting changes do not erase the unresolved ownership fault; only matching
            # hand-back readback on the original BMC can resolve it.
            self.assertIn("different BMC", restarted.configure(mode="advise")["fault"])
            self.assertIn("different BMC", restarted.configure(mode="bmc")["fault"])
            with mock.patch("builtins.open", side_effect=OSError("disk full")):
                state = restarted.configure(profile="cool")
            self.assertIn("different BMC", state["fault"])
            self.assertIn("state_save_failed",
                          [item["kind"] for item in restarted.tuning_data()["incidents"]])
            self.assertEqual(replacement.writes, [])
            self.assertEqual(replacement.events, [])

            # The same identity is the control case: it may restore the recorded mode.
            same = RecordingBackend("full")
            recovered = fans.FanController({"enabled": True, "fan_control": True, "host": "bmc-one"},
                                           backend=same, state_path=str(path))
            self.assertFalse(recovered.engaged)
            self.assertEqual(same.mode, "optimal")
            self.assertEqual(same.writes, [("mode", "optimal")])

    def test_a_damaged_state_file_is_unresolved_instead_of_guessing_standard(self):
        # After a power cut the file can be empty or half written while the BMC is still
        # in full mode at the hub's last duty. With the pre-takeover mode lost, rewriting
        # full to standard would be a guess: an operator may have chosen full deliberately.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            for text in ("", "{", "[]", "null", "{not json", '"auto"'):
                path.write_text(text)
                backend = RecordingBackend("full")
                controller = fans.FanController({"enabled": True}, backend=backend,
                                                state_path=str(path))
                self.assertEqual(controller.mode, "advise")
                self.assertTrue(controller.engaged)
                self.assertEqual(backend.mode, "full")
                self.assertEqual(backend.writes, [], text)
                self.assertNotIn(("set_mode", "standard"), backend.events)
                self.assertRegex(controller.fault, "original .*mode.*(unknown|not recorded)")
                self.assertRegex(controller.fault, "not guessing")
                self.assertEqual(path.read_text(), text, "an unresolved record is not overwritten")

                errors = io.StringIO()
                restore_backend = RecordingBackend("full")
                with mock.patch.object(fans, "DryRunBackend", side_effect=lambda: restore_backend):
                    with contextlib.redirect_stderr(errors):
                        restored = fans.restore_from_state({"fan_state_path": str(path),
                                                            "fan_backend": "dry-run"})
                self.assertEqual(restored, 1)
                self.assertIn("not guessing", errors.getvalue())
                self.assertEqual(restore_backend.writes, [])
                self.assertEqual(path.read_text(), text)

    def test_a_state_write_failure_is_reported_in_the_result_and_log(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            h = Harness(state_path=str(path))
            with mock.patch("builtins.open", side_effect=OSError("disk full")):
                state = h.controller.configure(profile="cool")
            self.assertIn("fan recovery state", state["fault"])
            self.assertTrue(any(item["kind"] == "fault" and "fan recovery state" in item["text"]
                                for item in state["decisions"]))
            self.assertIn("state_save_failed",
                          [item["kind"] for item in h.controller.tuning_data()["incidents"]])

    def test_recovery_intent_is_on_disk_before_takeover(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            seen = []

            class Checking(fans.DryRunBackend):
                def set_mode(self, mode):
                    if mode == "full":
                        seen.append(json.loads(path.read_text()))
                    super().set_mode(mode)

            backend = Checking()
            backend.mode = "optimal"
            h = Harness(state_path=str(path), backend=backend)
            h.controller.configure(mode="auto")
            h.tick(cool_server())
            self.assertEqual(len(seen), 1)
            self.assertEqual((seen[0]["engaged"], seen[0]["saved_mode"]), (True, "optimal"))

    def test_an_interrupted_takeover_is_handed_back_from_the_recorded_intent(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"

            class Interrupted(fans.DryRunBackend):
                def set_mode(self, mode):
                    super().set_mode(mode)
                    raise RuntimeError("interrupted after the BMC write")

            backend = Interrupted()
            backend.mode = "optimal"
            h = Harness(state_path=str(path), backend=backend)
            h.controller.configure(mode="auto")
            with self.assertRaises(RuntimeError):
                h.tick(cool_server())
            self.assertEqual(backend.mode, "full")
            saved = json.loads(path.read_text())
            self.assertEqual((saved["engaged"], saved["saved_mode"]), (True, "optimal"))

            # The replacement process is attached to the same board, still in full mode.
            replacement = fans.DryRunBackend()
            replacement.mode = "full"
            restarted = fans.FanController({"enabled": True}, backend=replacement, state_path=str(path))
            self.assertFalse(restarted.engaged)
            self.assertEqual(replacement.mode, "optimal")
            self.assertEqual(replacement.writes, [("mode", "optimal")])

    def test_ownership_evidence_orders_intent_takeover_readback_and_release(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"

            class StateSeeing(RecordingBackend):
                def set_mode(self, mode):
                    if mode == "full" and not any(event[0] == "state" for event in self.events):
                        self.events.append(("state", json.loads(path.read_text())))
                    super().set_mode(mode)

            backend = StateSeeing("optimal")
            h = Harness(state_path=str(path), backend=backend, host="bmc-one")
            h.controller.configure(mode="auto")
            h.tick(cool_server())

            self.assertEqual(backend.events[0], ("read_mode", "optimal"))
            self.assertEqual(backend.events[1][0], "state")
            intended = backend.events[1][1]
            self.assertEqual((intended["engaged"], intended["saved_mode"]), (True, "optimal"))
            self.assertEqual(backend.events[2:5], [("set_mode", "full"), ("read_mode", "full"),
                                                    ("set_duty", 0, 30)])

            h.controller.configure(mode="advise")
            self.assertEqual(backend.events[-2:], [("set_mode", "optimal"), ("read_mode", "optimal")])
            self.assertFalse(h.controller.engaged)

    def test_a_crash_before_the_takeover_write_leaves_only_the_recorded_intent(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"

            class InterruptedBeforeWrite(RecordingBackend):
                def set_mode(self, mode):
                    if mode == "full":
                        self.events.append(("crash_before_write", mode))
                        raise RuntimeError("interrupted before the BMC write")
                    super().set_mode(mode)

            backend = InterruptedBeforeWrite("optimal")
            h = Harness(state_path=str(path), backend=backend, host="bmc-one")
            h.controller.configure(mode="auto")
            with self.assertRaises(RuntimeError):
                h.tick(cool_server())
            self.assertEqual(backend.mode, "optimal")
            self.assertFalse(any(event[0] == "set_duty" for event in backend.events))
            saved = json.loads(path.read_text())
            self.assertEqual((saved["engaged"], saved["saved_mode"]), (True, "optimal"))

            # Nothing reached full mode. The replacement still performs the recorded, harmless
            # hand-back to the mode that was read before the interrupted takeover.
            replacement = RecordingBackend("optimal")
            restarted = fans.FanController({"enabled": True, "fan_control": True, "host": "bmc-one"},
                                           backend=replacement, state_path=str(path))
            self.assertFalse(restarted.engaged)
            self.assertEqual(replacement.mode, "optimal")
            self.assertEqual(replacement.writes, [("mode", "optimal")])
            self.assertNotIn(("set_mode", "full"), replacement.events)

    def test_a_failed_state_write_prevents_takeover(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            h = Harness(state_path=str(path))
            h.controller.configure(mode="auto")
            h.backend.writes.clear()
            with mock.patch("builtins.open", side_effect=OSError("disk full")):
                state = h.tick(cool_server())
            self.assertEqual(h.backend.mode, "standard")
            self.assertEqual(h.backend.writes, [])
            self.assertEqual(state["mode"], "advise")
            self.assertIn("fan recovery state", state["fault"])
            self.assertFalse(json.loads(path.read_text())["engaged"])

    def test_a_failed_state_file_sync_prevents_takeover(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            backend = RecordingBackend()
            h = Harness(state_path=str(path), backend=backend)
            h.controller.configure(mode="auto")
            backend.events.clear()
            backend.writes.clear()
            real_fsync = fans.os.fsync

            def fsync(descriptor):
                if stat.S_ISREG(fans.os.fstat(descriptor).st_mode):
                    raise OSError("file sync failed")
                return real_fsync(descriptor)

            with mock.patch.object(fans.os, "fsync", fsync):
                state = h.tick(cool_server())
            self.assertEqual(backend.mode, "standard")
            self.assertEqual(backend.events, [("read_mode", "standard")])
            self.assertEqual(backend.writes, [])
            self.assertEqual(state["mode"], "advise")
            self.assertIn("fan recovery state", state["fault"])
            self.assertFalse(json.loads(path.read_text())["engaged"])

    def test_a_failed_state_rename_prevents_takeover(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            h = Harness(state_path=str(path))
            h.controller.configure(mode="auto")
            h.backend.writes.clear()
            with mock.patch.object(fans.os, "replace", side_effect=OSError("rename failed")):
                state = h.tick(cool_server())
            self.assertEqual(h.backend.mode, "standard")
            self.assertEqual(h.backend.writes, [])
            self.assertEqual(state["mode"], "advise")
            self.assertIn("fan recovery state", state["fault"])
            self.assertFalse(json.loads(path.read_text())["engaged"])

    def test_restore_reports_a_failed_recovery_state_write(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            path.write_text(json.dumps({"engaged": True, "saved_mode": "optimal"}))
            errors = io.StringIO()
            with mock.patch.object(fans.os, "replace", side_effect=OSError("rename failed")):
                with contextlib.redirect_stderr(errors):
                    status = fans.restore_from_state({"fan_state_path": str(path), "fan_backend": "dry-run"})
            self.assertEqual(status, 1)
            self.assertIn("fan recovery state", errors.getvalue())

    def test_restore_reports_network_loss_before_handback_readback(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            path.write_text(json.dumps({"engaged": True, "saved_mode": "optimal"}))
            backend = RecordingBackend("full")
            backend.read_error = "ipmitool could not reach the BMC"
            backend.fail_reads = True
            errors = io.StringIO()
            with mock.patch.object(fans, "DryRunBackend", side_effect=lambda: backend):
                with contextlib.redirect_stderr(errors):
                    status = fans.restore_from_state({"fan_state_path": str(path), "fan_backend": "dry-run"})
            self.assertEqual(status, 1)
            self.assertIn("hand-back could not be confirmed", errors.getvalue())
            self.assertEqual(backend.writes, [("mode", "optimal")])
            self.assertTrue(json.loads(path.read_text())["engaged"])

    @unittest.skipIf(fans.os.name == "nt", "Windows cannot fsync a directory")
    def test_a_failed_state_directory_sync_prevents_takeover(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            h = Harness(state_path=str(path))
            h.controller.configure(mode="auto")
            h.backend.writes.clear()
            real_fsync = fans.os.fsync

            def fsync(descriptor):
                if stat.S_ISDIR(fans.os.fstat(descriptor).st_mode):
                    raise OSError("directory sync failed")
                return real_fsync(descriptor)

            with mock.patch.object(fans.os, "fsync", fsync):
                state = h.tick(cool_server())
            self.assertEqual(h.backend.mode, "standard")
            self.assertEqual(h.backend.writes, [])
            self.assertEqual(state["mode"], "advise")
            self.assertIn("fan recovery state", state["fault"])

    def test_state_is_flushed_to_disk_before_and_after_the_rename(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            h = Harness(state_path=str(path))
            synced = []
            real_fsync = fans.os.fsync
            def fsync(descriptor):
                synced.append(fans.os.path.exists(path))
                real_fsync(descriptor)
            with mock.patch.object(fans.os, "fsync", fsync):
                h.controller.configure(mode="auto")
            # Windows cannot fsync a directory; on Linux the sequence is the temp file, then it.
            self.assertEqual(synced, [False] if fans.os.name == "nt" else [False, True])
            self.assertEqual(json.loads(path.read_text())["mode"], "auto")

    def test_oscillating_fans_are_reported_with_the_threshold_fix(self):
        h = Harness(control=False)
        for index in range(10):
            low = index % 2 == 0
            data = cool_server()
            data["sensors"][-1] = sensor("fan1", 300 if low else 1500, unit="RPM",
                                         status="crit" if low else "ok", name="FAN1")
            state = h.tick(data, 10)
        warning = state["warnings"][0]
        self.assertEqual((warning["fan"], warning["low"], warning["high"]), ("fan1", 300, 1500))
        self.assertGreaterEqual(warning["swings"], 4)
        self.assertIn("sensor thresh FAN1 lower", warning["command"])
        steady = Harness(control=False)
        for _ in range(10):
            state = steady.tick(cool_server(), 10)
        self.assertEqual(state["warnings"], [])

    def test_fan_power_estimate_follows_the_cube_law(self):
        h = Harness()
        state = h.tick(cool_server())
        self.assertEqual(state["fan_power_pct"], 3)  # 30 % speed is about 3 % of full power

    def test_the_threshold_fix_command_quotes_a_fan_name_with_shell_metacharacters(self):
        h = Harness(control=False)
        hostile = "FAN1; rm -rf /"
        for index in range(10):
            low = index % 2 == 0
            data = cool_server()
            data["sensors"][-1] = sensor("fan1", 300 if low else 1500, unit="RPM",
                                         status="crit" if low else "ok", name=hostile)
            state = h.tick(data, 10)
        command = state["warnings"][0]["command"]
        self.assertIn(f"sensor thresh '{hostile}' lower", command)
        self.assertNotIn(f"thresh {hostile} lower", command)


class ThermalPolicyTest(unittest.TestCase):
    def test_policy_lists_each_class_with_its_bounds(self):
        policy = Harness().controller.policy()
        self.assertEqual((policy["mode"], policy["profile"]), ("advise", "balanced"))
        cpu = next(item for item in policy["classes"] if item["class"] == "cpu")
        self.assertEqual(cpu, {"class": "cpu", "default_target": 70, "target": 70, "overridden": False,
                               "effective_target": 70, "limit": 85, "min_target": 30, "max_target": 75})
        self.assertEqual(len(policy["classes"]), len(fans.CLASS_NAMES))
        self.assertEqual(policy["zones"][0], {"zone": 0, "classes": ["cpu", "vrm", "dimm", "pch", "system"]})
        self.assertEqual(policy["safety"]["stale_polls_before_hand_back"], fans.STALE_TICKS)

    def test_lower_targets_drive_the_fans_harder_and_raising_needs_an_admin(self):
        h = Harness()
        for _ in range(3):
            before = h.tick(cool_server(cpu=66))["zones"][0]["duty"]
        policy = h.controller.set_policy(targets={"cpu": 60})
        cpu = next(item for item in policy["classes"] if item["class"] == "cpu")
        self.assertEqual((cpu["target"], cpu["overridden"], cpu["effective_target"]), (60, True, 60))
        after = h.tick(cool_server(cpu=66))
        self.assertGreater(after["zones"][0]["duty"], before)
        self.assertRegex(after["zones"][0]["reason"], r"6 °C over its 60 °C target")
        self.assertIn("CPU target set to 60 °C", [item["text"] for item in after["decisions"]])

        for targets, code in (({"cpu": 75}, "admin_required"), ({"cpu": 76}, "target_out_of_range"),
                              ({"cpu": 29}, "target_out_of_range"), ({"gpu": 50}, "invalid_targets"),
                              ({"cpu": 65.0}, "target_out_of_range"), ({"cpu": True}, "target_out_of_range")):
            with self.subTest(targets=targets), self.assertRaises(fans.FanError) as refused:
                h.controller.set_policy(targets=targets, admin=code != "admin_required")
            self.assertEqual(str(refused.exception), code)
        # A refused change leaves everything as it was, including a mode in the same request.
        with self.assertRaises(fans.FanError):
            h.controller.set_policy(mode="bmc", targets={"disk": 50})
        self.assertEqual((h.controller.mode, h.controller.targets), ("advise", {"cpu": 60}))
        with self.assertRaises(fans.FanError) as refused:
            h.controller.set_policy(mode="auto")
        self.assertEqual(str(refused.exception), "admin_required")
        policy = h.controller.set_policy(mode="auto", profile="quiet", targets={"cpu": 75, "disk": None},
                                         admin=True)
        self.assertEqual((policy["mode"], policy["profile"]), ("auto", "quiet"))
        cpu = next(item for item in policy["classes"] if item["class"] == "cpu")
        # Quiet shifts the target by 5 °C; the 85 °C limit itself never moves.
        self.assertEqual((cpu["target"], cpu["effective_target"], cpu["limit"]), (75, 80, 85))
        self.assertEqual(fans.thresholds({}, "cpu", 5, {"cpu": 75}), (80, 85))
        self.assertEqual(fans.thresholds({"upper_critical": 80}, "cpu", 0, {"cpu": 75}), (65, 75))
        state = h.tick(cool_server(cpu=86))
        self.assertEqual(state["zones"][0]["duty"], 100)  # the limit still forces full speed
        self.assertEqual(h.controller.set_policy(targets=None, clear_targets=True)["classes"][0]["target"], 70)
        self.assertEqual(h.controller.targets, {})

    def test_a_profile_that_loosens_cooling_needs_an_admin_but_tightening_does_not(self):
        h = Harness()
        self.assertEqual(h.controller.profile, "balanced")
        # quiet raises every target by 5 °C and lowers the duty floor: loosening is an admin's decision.
        with self.assertRaises(fans.FanError) as refused:
            h.controller.set_policy(profile="quiet")
        self.assertEqual(str(refused.exception), "admin_required")
        self.assertEqual(h.controller.profile, "balanced")
        # cool lowers every target and raises the floor: tightening stays the operator's.
        self.assertEqual(h.controller.set_policy(profile="cool")["profile"], "cool")
        # From cool even balanced loosens (higher offset, lower floor); quiet loosens further.
        for loosening in ("balanced", "quiet"):
            with self.subTest(loosening=loosening), self.assertRaises(fans.FanError) as refused:
                h.controller.set_policy(profile=loosening)
            self.assertEqual(str(refused.exception), "admin_required")
            self.assertEqual(h.controller.profile, "cool")
        # ...unless an admin asks for it.
        self.assertEqual(h.controller.set_policy(profile="balanced", admin=True)["profile"], "balanced")
        # Restating the current profile is no change at all, so it needs no admin either way.
        self.assertEqual(h.controller.set_policy(profile="balanced")["profile"], "balanced")
        # Back toward cool is tightening again, from anywhere.
        self.assertEqual(h.controller.set_policy(profile="cool")["profile"], "cool")

    def test_targets_survive_a_restart_and_bad_saved_ones_are_dropped(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            Harness(state_path=str(path)).controller.set_policy(targets={"cpu": 62, "disk": 40})
            self.assertEqual(json.loads(path.read_text())["targets"], {"cpu": 62, "disk": 40})
            self.assertEqual(Harness(state_path=str(path)).controller.targets, {"cpu": 62, "disk": 40})
            path.write_text(json.dumps({"mode": "advise", "targets": {"cpu": 99, "gpu": 50, "disk": 41}}))
            self.assertEqual(Harness(state_path=str(path)).controller.targets, {"disk": 41})


class SupermicroBackendTest(unittest.TestCase):
    def test_commands_and_secret_handling(self):
        calls = []

        class Result:
            def __init__(self, stdout="", returncode=0):
                self.stdout, self.returncode = stdout, returncode

        def runner(command, **options):
            calls.append((command, options["env"]))
            return Result(" 02\n" if command[-1] == "0x00" else "")

        backend = fans.SupermicroIpmiBackend({"host": "192.168.67.10", "user": "ADMIN",
                                              "password": "s3cret"}, runner=runner)
        self.assertEqual(backend.read_mode(), "optimal")
        backend.set_mode("full")
        backend.set_duty(1, 45)
        commands = [command for command, _ in calls]
        self.assertEqual(commands[1][-4:], ["0x30", "0x45", "0x01", "0x01"])
        self.assertEqual(commands[2][-6:], ["0x30", "0x70", "0x66", "0x01", "0x01", "0x2d"])
        self.assertTrue(all("s3cret" not in " ".join(command) for command in commands))
        self.assertTrue(all(env["IPMI_PASSWORD"] == "s3cret" for _, env in calls))
        failing = fans.SupermicroIpmiBackend({"host": "h", "user": "u", "password": "p"},
                                             runner=lambda *_a, **_k: Result("", 1))
        with self.assertRaises(fans.FanError):
            failing.set_mode("standard")

    def test_an_unknown_mode_reply_is_not_saved_as_standard(self):
        class Result:
            stdout, returncode = " 7f\n", 0

        backend = fans.SupermicroIpmiBackend({"host": "h", "user": "u", "password": "p"},
                                             runner=lambda *_a, **_k: Result())
        with self.assertRaises(fans.FanError) as caught:
            backend.read_mode()
        self.assertIn("unknown fan mode", str(caught.exception))


class FakeBmcTool:
    """The kvm-mcp ipmitool runner, answering fan commands like an X9 or a Dell iDRAC 8."""

    def __init__(self, mode_reply=" 00", refuse=()):
        self.mode_reply = mode_reply
        self.refuse = refuse
        self.raw = []
        self.argv = []

    def __call__(self, argv, env, timeout, stdin):
        from types import SimpleNamespace
        self.argv.append(argv)
        command = argv[argv.index("raw") + 1:] if "raw" in argv else []
        self.raw.append(command)
        if any(" ".join(command).startswith(prefix) for prefix in self.refuse):
            return SimpleNamespace(returncode=1, stdout="", stderr="Unable to send RAW command (rsp=0xc1)")
        if command[:3] == ["0x30", "0x45", "0x01"]:
            self.mode_reply = " " + command[3][2:]
        reply = self.mode_reply if command[:3] == ["0x30", "0x45", "0x00"] else ""
        return SimpleNamespace(returncode=0, stdout=reply, stderr="")


class DriverBackendTest(unittest.TestCase):
    CONFIG = {"host": "192.168.67.10", "user": "ADMIN", "password": "pw", "verify_tls": False,
              "fan_min_duty": 20, "fan_driver": "auto"}

    def backend(self, family, tool):
        return fans.DriverBackend(self.CONFIG, runner=tool,
                                  detector=lambda target, runner=None: {"driver": family, "identity": {}})

    def test_x9_uses_its_own_duty_command(self):
        tool = FakeBmcTool(mode_reply=" 00")
        backend = self.backend("supermicro-x9", tool)
        self.assertEqual(backend.read_mode(), "standard")
        backend.set_mode("full")
        backend.set_duty(1, 15)                       # below kvm-mcp's floor; the controller keeps its own
        self.assertIn(["0x30", "0x45", "0x01", "0x01"], tool.raw)
        self.assertEqual(tool.raw[-1], ["0x30", "0x91", "0x5a", "0x03", "0x11", "0x26"])   # 15 % of 255
        self.assertEqual(backend.describe(), "supermicro-x9")
        self.assertNotIn("pw", " ".join(tool.argv[-1]))

    def test_x10_and_later_use_0x30_0x70(self):
        tool = FakeBmcTool()
        backend = self.backend("supermicro", tool)
        backend.set_mode("full")
        backend.set_duty(0, 40)
        self.assertEqual(tool.raw[-1], ["0x30", "0x70", "0x66", "0x01", "0x00", "0x28"])

    def test_ownership_identity_uses_detection_hardware_and_drops_placeholders(self):
        detection = {"driver": "supermicro", "identity": {
            "bmc": {"guid": "00000000-0000-0000-0000-000000000000", "manufacturer": "Supermicro"},
            "fru": {"Board Serial": "0123456789", "Product Serial": "product-serial",
                    "Board Product": "To be filled by O.E.M.", "Product Name": "X10DRU-i+",
                    "Board Mfg": "Supermicro"}}}
        backend = fans.DriverBackend(self.CONFIG, runner=FakeBmcTool(),
                                     detector=lambda target, runner=None: detection)
        self.assertEqual(backend.ownership_identity(), {
            "serial": "product-serial", "board": "X10DRU-i+", "manufacturer": "Supermicro"})

    def test_ownership_identity_falls_back_to_inventory_when_detection_has_none(self):
        backend = self.backend("supermicro", FakeBmcTool())
        driver = backend.driver()  # an explicit/pinned driver has no detection identity to reuse
        driver.inventory = lambda: {"bmc": {"guid": "guid-one"},
                                    "fru": {"Product Serial": "serial-one", "Product Name": "X10DRU-i+"}}
        self.assertEqual(backend.ownership_identity(), {
            "guid": "guid-one", "serial": "serial-one", "board": "X10DRU-i+"})

    def test_driver_hardware_identity_decides_recovery_across_an_address_change(self):
        def detection(guid, serial):
            return {"driver": "supermicro", "identity": {
                "bmc": {"guid": guid}, "fru": {"Product Serial": serial, "Product Name": "X10DRU-i+"}}}

        def recover(current_identity, owner_identity, owner_host, current_host):
            directory = tempfile.TemporaryDirectory()
            self.addCleanup(directory.cleanup)
            path = Path(directory.name) / "state.json"
            owner = {"host": owner_host, **owner_identity}
            path.write_text(json.dumps({"mode": "auto", "engaged": True, "saved_mode": "optimal",
                                        "owner": owner}))
            tool = FakeBmcTool()
            backend = fans.DriverBackend({**self.CONFIG, "host": current_host}, runner=tool,
                                         detector=lambda target, runner=None: detection(**current_identity))
            controller = fans.FanController({**self.CONFIG, "host": current_host, "fan_control": True},
                                            backend=backend, state_path=str(path))
            return controller, tool

        same = {"guid": "guid-one", "serial": "serial-one"}
        controller, tool = recover(same, same, "bmc-old", "bmc-new")
        self.assertFalse(controller.engaged)
        self.assertIn(["0x30", "0x45", "0x01", "0x02"], tool.raw)  # optimal restored
        self.assertNotIn(["0x30", "0x45", "0x01", "0x01"], tool.raw)  # never forced to full

        other = {"guid": "guid-two", "serial": "serial-two"}
        controller, tool = recover(same, other, "bmc-one", "bmc-one")
        self.assertTrue(controller.engaged)
        self.assertEqual(tool.raw, [])
        self.assertIn("different BMC", controller.fault)

    def test_dell_and_an_idrac9_refusal(self):
        tool = FakeBmcTool()
        backend = self.backend("dell", tool)
        with self.assertRaises(fans.FanError) as unknown:
            backend.read_mode()
        self.assertIn("cannot report its fan mode", str(unknown.exception))
        backend.set_mode("full")
        backend.set_duty(0, 50)
        backend.set_mode("optimal")                          # not a Dell mode: hands back to automatic
        self.assertEqual(tool.raw[-3:], [["0x30", "0x30", "0x01", "0x00"], ["0x30", "0x30", "0x02", "0xff", "0x32"],
                                         ["0x30", "0x30", "0x01", "0x01"]])
        refused = self.backend("dell", FakeBmcTool(refuse=("0x30 0x30",)))
        with self.assertRaises(fans.FanError) as caught:
            refused.set_mode("full")
        self.assertIn("iDRAC 9", str(caught.exception))

    def test_boards_without_fan_commands_are_refused(self):
        for family in ("ipmi", "redfish"):
            with self.assertRaises(fans.FanError):
                self.backend(family, FakeBmcTool()).read_mode()
        with self.assertRaises(fans.FanError):
            fans.DriverBackend(self.CONFIG, runner=FakeBmcTool(),
                               detector=lambda target, runner=None: {"driver": None}).read_mode()

    def test_a_failed_write_drops_the_controller_to_advise(self):
        tool = FakeBmcTool(refuse=("0x30 0x70",))
        clock = Clock()
        controller = fans.FanController({**self.CONFIG, "fan_control": True, "fan_backend": "auto",
                                         "fan_zones": fans.parse_zones(None), "fan_state_path": None},
                                        backend=self.backend("supermicro", tool), clock=clock)
        controller.configure(mode="auto")
        controller.tick(cool_server(cpu=80))
        self.assertEqual(controller.state()["mode"], "advise")
        self.assertEqual(tool.raw[-2:], [["0x30", "0x45", "0x01", "0x00"], ["0x30", "0x45", "0x00"]])
        # handed back to standard, then confirmed by readback

    def controller(self, family, tool, clock):
        return fans.FanController({**self.CONFIG, "fan_control": True, "fan_backend": "auto",
                                   "fan_zones": fans.parse_zones(None), "fan_state_path": None},
                                  backend=self.backend(family, tool), clock=clock, wall=lambda: 1_800_000_000)

    def test_a_dell_without_mode_readback_is_refused_before_anything_is_written(self):
        tool = FakeBmcTool()
        controller = self.controller("dell", tool, Clock())
        with self.assertRaises(fans.FanError) as refused:
            controller.configure(mode="auto")
        self.assertEqual(str(refused.exception), "fan_duty_unsupported")
        self.assertIn("current fan mode cannot be read", refused.exception.detail)
        self.assertEqual(tool.raw, [])  # no takeover, mode write or duty write

    def test_a_one_zone_board_takes_the_hotter_of_both_configured_zones(self):
        class OneZone(RecordingBackend):
            def zones(self):
                return (0,)

        backend = OneZone()
        controller = fans.FanController({"enabled": True, "fan_control": True, "fan_min_duty": 20,
                                         "fan_zones": fans.parse_zones(None), "fan_state_path": None},
                                        backend=backend, clock=Clock(), wall=lambda: 1_800_000_000)
        controller.configure(mode="auto")
        controller.tick(cool_server(cpu=50, disk=80))        # zone 1 (disks) is the hot one
        state = controller.state()
        self.assertEqual(state["mode"], "auto")
        self.assertIsNone(state["fault"])
        duties = [write for write in backend.writes if write[0] == "duty"]
        self.assertEqual(len(duties), 1)                    # one write, to zone 0 only
        self.assertEqual(duties[0][1:], (0, max(zone["duty"] for zone in state["zones"])))
        self.assertTrue(any("no fan zone 1" in item["text"] for item in state["decisions"]))
        self.assertEqual({zone["written"] for zone in state["zones"]}, {duties[0][2]})

    def test_a_failed_detection_is_not_retried_at_once(self):
        calls = []

        def detector(target, runner=None):
            calls.append(target["host"])
            return {"driver": None}

        clock = Clock()
        backend = fans.DriverBackend(self.CONFIG, runner=FakeBmcTool(), detector=detector, clock=clock)
        for _ in range(3):
            with self.assertRaises(fans.FanError):
                backend.read_mode()
        self.assertEqual(len(calls), 1)
        clock.now += backend.RETRY_S
        with self.assertRaises(fans.FanError):
            backend.read_mode()
        self.assertEqual(len(calls), 2)

    def test_a_failed_hand_back_keeps_its_fault(self):
        tool = FakeBmcTool()
        clock = Clock()
        controller = self.controller("supermicro", tool, clock)
        controller.configure(mode="auto")
        controller.tick(cool_server(cpu=60))
        self.assertTrue(controller.engaged)
        tool.refuse = ("0x30 0x45 0x01",)                   # the BMC stops taking mode changes
        for _ in range(fans.STALE_TICKS):
            clock.now += 3
            controller.tick({"reachable": False})
        self.assertTrue(controller.engaged)
        self.assertIn("Could not hand the fans back", controller.state()["fault"])

    def test_a_failed_write_that_cannot_hand_back_says_so(self):
        tool = FakeBmcTool(refuse=("0x30 0x70",))
        controller = self.controller("supermicro", tool, Clock())
        controller.configure(mode="auto")
        tool.refuse = ("0x30 0x70", "0x30 0x45 0x01 0x00")  # engaging works; handing back does not
        controller.tick(cool_server(cpu=80))
        self.assertEqual(controller.mode, "advise")
        self.assertIn("could not be handed back", controller.state()["fault"])


class ThermalProbeTest(unittest.TestCase):
    def test_thermal_resource_supplies_temperatures_fans_and_thresholds(self):
        resources = {
            "/redfish/v1/": {"Systems": {"@odata.id": "/redfish/v1/Systems"},
                             "Chassis": {"@odata.id": "/redfish/v1/Chassis"}},
            "/redfish/v1/Systems": {"Members": [{"@odata.id": "/redfish/v1/Systems/1"}]},
            "/redfish/v1/Systems/1": {"PowerState": "On"},
            "/redfish/v1/Chassis": {"Members": [{"@odata.id": "/redfish/v1/Chassis/1"}]},
            "/redfish/v1/Chassis/1": {"Thermal": {"@odata.id": "/redfish/v1/Chassis/1/Thermal"}},
            "/redfish/v1/Chassis/1/Thermal": {
                "Temperatures": [{"MemberId": "0", "Name": "CPU1 Temp", "ReadingCelsius": 61,
                                  "UpperThresholdCritical": 90, "Status": {"Health": "OK"}}],
                "Fans": [{"MemberId": "0", "FanName": "FAN1", "Reading": 1200, "ReadingUnits": "RPM",
                          "Status": {"Health": "OK"}}],
            },
        }
        client = probe.RedfishClient({"host": "192.0.2.1", "user": "u", "password": "p", "verify_tls": True},
                                     transport=lambda path: resources[path])
        sensors = client.snapshot()["sensors"]
        self.assertEqual(sensors[0], {"id": "0", "name": "CPU1 Temp", "value": 61, "unit": "Cel",
                                      "status": "ok", "locator": None, "upper_critical": 90})
        self.assertEqual((sensors[1]["name"], sensors[1]["value"], sensors[1]["unit"]), ("FAN1", 1200, "RPM"))


class SidecarFanApiTest(unittest.TestCase):
    def serve(self, control, cache=None, controller=None):
        cache = cache or sidecar.SnapshotCache({"enabled": True, "poll_interval_s": 3, "host": "bmc-one"})
        controller = controller or fans.FanController({"enabled": True, "fan_control": control, "host": "bmc-one"},
                                                      backend=fans.DryRunBackend(), state_path="")
        server = ThreadingHTTPServer(("127.0.0.1", 0), sidecar.handler_for(cache, controller))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 1)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"

        def call(method, body=None, path="/fans"):
            data = json.dumps(body).encode() if body is not None else None
            request = urllib.request.Request(base + path, data=data, method=method,
                                             headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(request, timeout=2) as response:
                    return response.status, json.load(response)
            except urllib.error.HTTPError as error:
                return error.code, json.load(error)
        call.cache = cache
        call.controller = controller
        return call

    def test_settings_api(self):
        call = self.serve(control=False)
        status, state = call("GET")
        self.assertEqual((status, state["mode"], state["control_enabled"]), (200, "advise", False))
        self.assertEqual(call("POST", {"mode": "auto"}), (403, {"error": "fan_control_disabled"}))
        self.assertEqual(call("POST", {"mode": "turbo"}), (400, {"error": "invalid_mode"}))
        self.assertEqual(call("POST", {"speed": 100}), (400, {"error": "invalid_fan_settings"}))
        status, state = call("POST", {"mode": "bmc", "profile": "quiet"})
        self.assertEqual((status, state["mode"], state["profile"]), (200, "bmc", "quiet"))
        call = self.serve(control=True)
        self.assertEqual(call("POST", {"mode": "auto"})[1]["mode"], "auto")

    def test_fan_state_api_binds_target_sample_and_restore_evidence(self):
        ticks = [100.0]

        class Telemetry:
            fail = False

            def __init__(self, _config):
                pass

            def snapshot(self):
                if self.fail:
                    raise sidecar.ProbeError("telemetry offline")
                return {"power": {"state": "on"}, "sensors": cool_server()["sensors"], "events": []}

        config = {"enabled": True, "poll_interval_s": 3, "host": "bmc-one"}
        cache = sidecar.SnapshotCache(config, client_factory=Telemetry, clock=lambda: ticks[0])
        controller = fans.FanController({"enabled": True, "fan_control": True, "host": "bmc-one"},
                                        backend=fans.DryRunBackend(), state_path="")
        call = self.serve(True, cache, controller)

        status, state = call("GET")
        self.assertEqual(status, 200)
        self.assertEqual((state["sidecar"]["host"], state["sidecar"]["protocol"]), ("bmc-one", "redfish"))
        self.assertTrue(state["sidecar"]["stale"])
        self.assertIsNone(state["sidecar"]["sample_age_s"])
        self.assertEqual(state["controller_owner"], "bmc")
        self.assertFalse(state["closed_loop_active"])

        cache.poll_once()
        controller.tick(cache.snapshot())
        controller.configure(mode="auto")
        controller.tick(cache.snapshot())
        status, state = call("GET")
        self.assertEqual((state["controller_owner"], state["closed_loop_active"]), ("hub", True))
        self.assertEqual((state["observed_mode"], state["last_confirmed_mode"]), ("full", "full"))
        self.assertTrue(state["last_confirmed_current"])
        self.assertFalse(state["restore_pending"])
        self.assertEqual(state["target_identity"]["host"], "bmc-one")
        self.assertEqual(state["sidecar"]["sample_age_s"], 0.0)

        # Exactly three stale control inputs hand the fans back. The response keeps the
        # last good sample and shows the hand-back only after its matching readback.
        Telemetry.fail = True
        for count in range(1, fans.STALE_TICKS + 1):
            ticks[0] += 3
            cache.poll_once()
            controller.tick(cache.snapshot())
            if count < fans.STALE_TICKS:
                self.assertTrue(controller.engaged)
        status, state = call("GET")
        self.assertEqual(status, 200)
        self.assertTrue(state["sidecar"]["stale"])
        self.assertEqual(state["sidecar"]["sample_age_s"], 9.0)
        self.assertEqual(state["sidecar"]["last_good_sample_at"], state["sidecar"]["observed_at"])
        self.assertEqual((state["restore_pending"], state["restore_target"]), (False, "standard"))
        self.assertEqual(state["restore_confirmed_at"], state["observed_mode_at"])
        self.assertEqual((state["observed_mode"], state["last_confirmed_mode"]), ("standard", "standard"))
        self.assertTrue(state["last_confirmed_current"])
        self.assertEqual(state["controller_owner"], "bmc")
        self.assertFalse(state["closed_loop_active"])
        self.assertFalse(state["sample_fresh"])

    def test_auto_post_is_refused_while_identity_or_restore_is_uncertain(self):
        call = self.serve(control=True)
        call.controller.restore_pending = True
        status, payload = call("POST", {"mode": "auto"})
        self.assertEqual((status, payload["error"]), (409, "fan_restore_unconfirmed"))
        self.assertIn("not been confirmed", payload["detail"])
        call.controller.restore_pending = False
        call.controller.ownership_blocked = True
        status, payload = call("POST", {"mode": "auto"})
        self.assertEqual((status, payload["error"]), (409, "fan_ownership_uncertain"))
        self.assertIn("does not match", payload["detail"])

    def test_thermal_policy_api(self):
        call = self.serve(control=False)

        def policy(body=None):
            return call("POST" if body is not None else "GET", body, "/thermal-policy")

        status, state = policy()
        self.assertEqual((status, state["mode"], len(state["classes"])), (200, "advise", len(fans.CLASS_NAMES)))
        status, state = policy({"profile": "cool", "targets": {"cpu": 60}})
        cpu = next(item for item in state["classes"] if item["class"] == "cpu")
        self.assertEqual((status, state["profile"], cpu["effective_target"]), (200, "cool", 52))
        # Without the admin flag kvm-web adds, nothing may loosen cooling.
        self.assertEqual(policy({"targets": {"cpu": 72}}), (403, {"error": "admin_required"}))
        self.assertEqual(policy({"targets": {"cpu": 72}, "admin": True})[0], 200)
        self.assertEqual(policy({"mode": "auto", "admin": True}), (403, {"error": "fan_control_disabled"}))
        self.assertEqual(policy({"targets": {"cpu": 90}, "admin": True}), (400, {"error": "target_out_of_range"}))
        for bad in ({}, {"admin": True}, {"admin": "yes", "mode": "bmc"}, {"speed": 100}, [],
                    {"targets": [60]}):
            with self.subTest(bad=bad):
                self.assertEqual(policy(bad)[0], 400)
        status, state = policy({"targets": None})
        self.assertEqual((status, [item["overridden"] for item in state["classes"]]),
                         (200, [False] * len(fans.CLASS_NAMES)))


def redfish_chassis(sensors):
    """(client, requested paths) for a Redfish BMC whose Chassis/Sensors holds these resources."""
    root = "/redfish/v1/Chassis/1/Sensors"
    tree = {"/redfish/v1/": {"Chassis": {"@odata.id": "/redfish/v1/Chassis"}},
            "/redfish/v1/Chassis": {"Members": [{"@odata.id": "/redfish/v1/Chassis/1"}]},
            "/redfish/v1/Chassis/1": {"Sensors": {"@odata.id": root}},
            root: {"Members": [{"@odata.id": f"{root}/{n}"} for n in range(len(sensors))]}}
    tree.update({f"{root}/{n}": {"Id": str(n), **item} for n, item in enumerate(sensors)})
    asked = []

    def transport(path):
        asked.append(path)
        return tree[path]

    return probe.RedfishClient({}, transport=transport), asked


def reading(name, value, unit="Cel", health="OK"):
    return {"Name": name, "Reading": value, "ReadingUnits": unit, "Status": {"Health": health}}


def volts(count):
    return "".join(f"VCC{n:<12}| {n % 256:02x}h | ok  |  7.{n} | 1.20 Volts\n" for n in range(count))


class SensorBoundTest(unittest.TestCase):
    def test_a_hot_ipmi_sensor_far_down_the_listing_reaches_the_controller(self):
        sdr = X9_SDR + volts(100) + "GPU1 Temp        | a0h | cr  | 11.1 | 96 degrees C\n"
        data = ipmi_snapshot(sdr)
        rig = Harness()
        rig.controller.configure(mode="auto")
        self.assertEqual([zone["duty"] for zone in rig.tick(data)["zones"]], [100, 100])
        self.assertNotIn("sensors_dropped", data)
        self.assertEqual(sum(item["unit"] == "Volts" for item in data["sensors"]), 64)

    def test_a_hot_redfish_sensor_past_member_64_reaches_the_controller(self):
        items = [reading(f"DIMM{n} Temp", 40) for n in range(69)] + [reading("CPU2 Temp", 99, health="Critical")]
        client, _ = redfish_chassis(items)
        self.assertIsNotNone(Harness().tick({"stale": False, **client.snapshot()})["override"])

    def test_an_ordinary_board_asks_for_each_member_once_a_poll_and_a_large_one_skips_the_rest(self):
        items = [reading("CPU1 Temp", 40)] + [reading(f"V{n}", 1.2, "V") for n in range(39)]
        client, asked = redfish_chassis(items)
        for _ in range(2):
            del asked[:]
            client.snapshot()
            self.assertEqual(sum("/Sensors/" in path for path in asked), 40)
        items = [reading(f"V{n}", 1.2, "V") for n in range(100)] + [reading("CPU1 Temp", 40),
                                                                    reading("FAN1", 900, "RPM")]
        client, asked = redfish_chassis(items)
        client.snapshot()
        del asked[:]
        data = client.snapshot()
        self.assertEqual(sum("/Sensors/" in path for path in asked), fans.MAX_OTHER_SENSORS + 2)
        self.assertEqual([item["name"] for item in data["sensors"]][-2:], ["CPU1 Temp", "FAN1"])

    def test_thermal_temperatures_and_fans_past_the_old_slices_are_read(self):
        tree = {"/t": {"Temperatures": [{"Name": f"DIMM{n} Temp", "ReadingCelsius": 40} for n in range(60)],
                       "Fans": [{"Name": f"FAN{n}", "Reading": 900} for n in range(40)]}}
        client = probe.RedfishClient({}, transport=lambda path: tree["/t"])
        self.assertEqual(len(client.thermal_sensors({"Thermal": {"@odata.id": "/redfish/v1/t"}})), 100)

    def test_reaching_the_bound_is_shown_and_logged(self):
        rows = "".join(f"DIMM{n:<11}| {n % 256:02x}h | ok  | 32.{n} | 40 degrees C\n"
                       for n in range(fans.MAX_CONTROL_SENSORS + 3))
        data = ipmi_snapshot(rows)
        self.assertEqual((len(data["sensors"]), data["sensors_dropped"]), (fans.MAX_CONTROL_SENSORS, 3))
        rig = Harness()
        with contextlib.redirect_stderr(io.StringIO()) as log:
            rig.tick(data)
            state = rig.tick(data)
        self.assertIn("3 BMC sensor(s) were not read", state["warnings"][-1]["text"])
        self.assertEqual(log.getvalue().count("were not read"), 1)
        self.assertEqual(sum("were not read" in item["text"] for item in state["decisions"]), 1)
        client, _ = redfish_chassis([reading(f"DIMM{n} Temp", 40) for n in range(330)])
        self.assertEqual(client.snapshot()["sensors_dropped"], 330 - fans.MAX_CONTROL_SENSORS)

    def test_the_sidecar_passes_the_count_to_the_controller(self):
        class Client:
            def __init__(self, config):
                pass

            def snapshot(self):
                return {"sensors": [], "sensors_dropped": 2}

        cache = sidecar.SnapshotCache({"enabled": True}, client_factory=Client)
        cache.poll_once()
        self.assertEqual(cache.snapshot()["sensors_dropped"], 2)


class IpmiSensorIdTest(unittest.TestCase):
    """`ipmitool sensor` lists records that `sdr elist full` leaves out, so rows move between them."""

    SDR = ("CPU1 Temp        | 01h | ok  |  3.1 | 38 degrees C\n"
           "Temp             | 11h | ok  |  7.1 | 30 degrees C\n"
           "Temp             | 12h | ok  |  7.2 | 36 degrees C\n")
    SENSOR = ("PS1 Status       | 0x1    | discrete   | 0x0100| na | na | na | na | na | na\n"
              "CPU1 Temp        | 38.000 | degrees C  | ok | 0 | 0 | 0 | 80 | 85 | 90\n"
              "Temp             | 30.000 | degrees C  | ok | 0 | 0 | 0 | 80 | 85 | 90\n"
              "Temp             | 36.000 | degrees C  | ok | 0 | 0 | 0 | 80 | 85 | 90\n")

    def client(self):
        outputs = {"sdr": self.SDR, "sensor": self.SENSOR, "chassis": "Chassis Power is on"}

        class Tool:
            def run(self, *arguments, **kwargs):
                return outputs.get(arguments[0], "")

        target = ipmi_client.targets.make_target("ids", {
            "host": "192.0.2.1", "user": "u", "password": "p", "driver": "ipmi", "access": "read", "redfish": "off"})
        return ipmi_client.IpmiClient(target, driver=ipmi.IpmiDriver(target, ipmitool=Tool()))

    def test_ids_name_the_sensor_whichever_listing_served_the_poll(self):
        client, rig, seen, duties = self.client(), Harness(), [], []
        for _ in range(6):      # the second poll reads thresholds with `sensor`, which the third then reuses
            data = client.snapshot()
            seen.append([item["id"] for item in data["sensors"] if item["unit"] == "degrees C"])
            duties.append(rig.tick({"stale": False, **data})["zones"][0]["duty"])
        self.assertEqual(seen, [["ipmi-CPU1 Temp", "ipmi-Temp", "ipmi-Temp#2"]] * 6)
        self.assertLess(max(duties), 100, duties)


class StalledPollTest(unittest.TestCase):
    """The fan step must not wait for the BMC: a poll that hangs still hands the fans back.

    The BMC answers only when the test says so, and time is the fake clock."""

    def setUp(self):
        self.clock = Clock()
        self.asked, self.answers, self.steps = queue.Queue(), queue.Queue(), queue.Queue()
        self.looks = threading.Semaphore(0)
        test = self

        class Client:
            def __init__(self, config):
                pass

            def snapshot(self):
                test.asked.put(None)
                answer = test.answers.get(timeout=30)
                if isinstance(answer, Exception):
                    raise answer
                return answer

        config = {"enabled": True, "fan_control": True, "fan_min_duty": 20, "poll_interval_s": 0.01,
                  "fan_zones": fans.parse_zones(None)}
        self.cache = sidecar.SnapshotCache(config, client_factory=Client, clock=self.clock)
        self.backend = fans.DryRunBackend()
        self.controller = fans.FanController(config, backend=self.backend, clock=self.clock, state_path="")
        self.controller.configure(mode="auto")
        tick, look = self.controller.tick, self.cache.snapshot

        def recorded_tick(data):
            tick(data)
            self.steps.put((data["stale"], self.backend.mode, [zone.integral for zone in self.controller.zones]))

        def recorded_look():
            data = look()
            self.looks.release()
            return data

        self.controller.tick, self.cache.snapshot = recorded_tick, recorded_look
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.cache.run, args=(self.stop, self.controller), daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join, 5)
        self.addCleanup(self.answers.put, sidecar.ProbeError("test over"))
        self.addCleanup(self.stop.set)

    def data(self, cpu=75.0):
        return {**cool_server(cpu=cpu), "power": {"state": "on"}}

    def poll(self, answer):
        """Let the waiting poll finish and return the step it causes."""
        self.answers.put(answer)
        return self.steps.get(timeout=5)

    def stuck(self):
        """Wait until a poll is waiting on the BMC."""
        self.asked.get(timeout=5)

    def assert_no_step_while_waiting(self):
        while self.looks.acquire(blocking=False):
            pass
        for _ in range(3):      # the loop looked at the sample three times and chose not to step
            self.assertTrue(self.looks.acquire(timeout=5))
        self.assertTrue(self.steps.empty())

    def engage(self):
        self.stuck()
        self.assertEqual(self.poll(self.data())[:2], (False, "full"))
        self.stuck()

    def test_a_stuck_poll_hands_back_on_the_third_stale_step_and_resumes(self):
        self.engage()
        integral = [zone.integral for zone in self.controller.zones]
        self.clock.now += 600
        self.assertTrue(self.cache.client_lock.locked())    # the stuck poll holds it; hand-back does not need it
        steps = [self.steps.get(timeout=5) for _ in range(fans.STALE_TICKS)]
        self.assertEqual([step[:2] for step in steps], [(True, "full"), (True, "full"), (True, "standard")])
        self.assertEqual(steps[-1][2], integral)
        self.assertFalse(self.controller.engaged)
        # The late reply is one ordinary step: nothing raced the hand-back, and control resumes.
        stale = True
        self.answers.put(self.data())
        while stale:
            stale, mode, _ = self.steps.get(timeout=5)
        self.assertEqual(mode, "full")
        self.assertIsNone(self.controller.fault)

    def test_a_slow_poll_takes_no_step_while_the_sample_is_fresh(self):
        self.engage()
        self.clock.now += 5     # max(two poll intervals, 5 s): not yet stale by age
        self.assert_no_step_while_waiting()
        self.assertEqual(self.poll(self.data())[:2], (False, "full"))
        self.assertEqual(self.backend.writes.count(("mode", "standard")), 0)

    def test_one_failed_poll_or_a_power_action_does_not_hurry_the_hand_back(self):
        self.engage()
        self.assertTrue(self.poll(OSError("lost"))[0])
        self.stuck()
        self.assert_no_step_while_waiting()     # stale by the error flag, but the sample is recent
        with self.cache.lock:
            self.cache.updated_at = self.cache.error = None     # what power() does to a fresh sample
        self.assert_no_step_while_waiting()
        self.assertEqual(self.backend.mode, "full")

    def test_stopping_during_a_stuck_poll_ends_the_loop_and_late_steps_cannot_take_the_fans(self):
        self.engage()
        self.stop.set()
        self.thread.join(5)
        self.assertFalse(self.thread.is_alive())
        self.assertTrue(self.controller.shutdown("the BMC sidecar stopped"))
        self.assertEqual(self.backend.mode, "standard")
        writes = list(self.backend.writes)
        self.clock.now += 1
        self.controller.tick({"reachable": True, "stale": False, **self.data()})
        self.assertEqual((self.controller.engaged, self.backend.writes), (False, writes))


class SidecarExitTest(unittest.TestCase):
    def test_exit_shuts_fan_control_down(self):
        controller = mock.Mock()
        cache = mock.Mock()
        # The real run returns only once stop is set; an instant return would be the dead-loop
        # bug the control loop's watchdog exits the service for.
        cache.run.side_effect = lambda stop, fans: stop.wait(5)
        with mock.patch.object(sidecar, "read_config", return_value={"enabled": True}), \
                mock.patch.object(sidecar, "SnapshotCache", return_value=cache), \
                mock.patch.object(sidecar, "FanController", return_value=controller), \
                mock.patch.object(sidecar, "ThreadingHTTPServer", side_effect=SystemExit(0)), \
                mock.patch.object(sidecar.signal, "signal"):
            with self.assertRaises(SystemExit):
                sidecar.main(["--port", "0"])
        controller.shutdown.assert_called_once_with("the BMC sidecar stopped")


if __name__ == "__main__":
    unittest.main()
