"""Fan control end to end on fake boards: the sidecar's poller, the controller and kvm-mcp's drivers.

- A Supermicro X10DRU-i+: Redfish Chassis/Thermal temperatures with critical thresholds, fans whose
  speed follows the duty, the X10 OEM IPMI fan commands (0x30 0x45 mode, 0x30 0x70 0x66 duty), and a
  crude thermal model in which the CPU heats with load and cools with the zone 0 duty. The controller
  runs auto mode through a heat-up and a cool-down, a critical sensor, a sensor at its limit, stale
  telemetry, a refused write and the sidecar stopping.
- A Supermicro X9 with IPMI only: temperatures from the SDR (`sdr elist`) and thresholds from the slow
  `sensor` listing, through the sidecar's IPMI client. The controller advises from them; auto mode is
  refused once the BMC has refused a duty write.

Everything below the ipmitool runner and the Redfish transport is the production code.
"""

from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

SERVICE = Path(__file__).resolve().parents[1] / "services/kvm-bmc"
sys.path.insert(0, str(SERVICE))
import fans  # noqa: E402
import probe  # noqa: E402
import ipmi_client  # noqa: E402
import detect  # noqa: E402  (services/kvm-mcp, put on the path by ipmi_client)
import targets  # noqa: E402

import importlib.util  # noqa: E402

spec = importlib.util.spec_from_file_location("bmc_sidecar_for_fan_e2e", SERVICE / "main.py")
sidecar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sidecar)

FULL, STANDARD, OPTIMAL = 0x01, 0x00, 0x02
BMC = {"host": "192.168.67.20", "user": "ADMIN", "password": "secret", "verify_tls": False}


class Clock:
    def __init__(self, start=1000.0):
        self.now = start

    def __call__(self):
        return self.now


class FakeX10Dru:
    """The board. step() advances the thermal model by one poll."""

    # name, zone whose duty cools it, idle °C, full-load rise °C, UpperThresholdCritical
    SENSORS = (("CPU1 Temp", 0, 34, 70, 95), ("CPU2 Temp", 0, 33, 66, 95), ("PCH Temp", 0, 40, 30, 90),
               ("P1-DIMMA1 Temp", 0, 30, 30, 85), ("System Temp", 1, 28, 6, 80), ("Peripheral Temp", 1, 32, 20, 90))
    FANS = (("FAN1", 0), ("FAN2", 0), ("FAN3", 0), ("FANA", 1))

    def __init__(self, mode=OPTIMAL):
        self.mode = mode
        self.duty = {0: 50, 1: 50}
        self.load = 0.1
        self.temps = {name: float(idle) for name, _, idle, _, _ in self.SENSORS}
        self.forced = {}             # name -> reading, ignoring the model
        self.critical = set()        # names whose Redfish health is Critical
        self.redfish_down = False
        self.refuse_duty = False
        self.raw = []                # every raw command, as ipmitool argument lists

    def effective_duty(self, zone):
        # In the BMC's own modes its firmware picks the speed; only in full mode does a set duty stick.
        return self.duty[zone] if self.mode == FULL else 50

    def step(self):
        for name, zone, idle, rise, _ in self.SENSORS:
            # At full load the CPU would pass its 85 °C limit at the 30 % floor and holds 70 °C near 70 % duty.
            equilibrium = idle + rise * self.load * (1 - 0.7 * self.effective_duty(zone) / 100)
            self.temps[name] += 0.35 * (equilibrium - self.temps[name])

    def reading(self, name):
        return self.forced.get(name, round(self.temps[name], 1))

    # Redfish (probe.RedfishClient's transport)
    def redfish(self, path):
        if self.redfish_down:
            raise probe.ProbeError("BMC returned HTTP 503")
        tree = {
            "/redfish/v1/": {"Systems": {"@odata.id": "/redfish/v1/Systems"},
                             "Chassis": {"@odata.id": "/redfish/v1/Chassis"},
                             "Managers": {"@odata.id": "/redfish/v1/Managers"}},
            "/redfish/v1/Systems": {"Members": [{"@odata.id": "/redfish/v1/Systems/1"}]},
            "/redfish/v1/Systems/1": {"PowerState": "On"},
            "/redfish/v1/Managers": {"Members": [{"@odata.id": "/redfish/v1/Managers/1"}]},
            "/redfish/v1/Managers/1": {"FirmwareVersion": "3.80"},
            "/redfish/v1/Chassis": {"Members": [{"@odata.id": "/redfish/v1/Chassis/1"}]},
            "/redfish/v1/Chassis/1": {"Thermal": {"@odata.id": "/redfish/v1/Chassis/1/Thermal"}},
            "/redfish/v1/Chassis/1/Thermal": {
                "Temperatures": [
                    {"MemberId": str(index), "Name": name, "ReadingCelsius": self.reading(name),
                     "UpperThresholdCritical": critical,
                     "Status": {"Health": "Critical" if name in self.critical else "OK", "State": "Enabled"}}
                    for index, (name, _, _, _, critical) in enumerate(self.SENSORS)],
                "Fans": [{"MemberId": str(index), "Name": name, "ReadingUnits": "RPM",
                          "Reading": 300 + 16 * self.effective_duty(zone), "Status": {"Health": "OK"}}
                         for index, (name, zone) in enumerate(self.FANS)],
            },
        }
        return tree[path]

    # ipmitool (kvm-mcp's runner signature)
    def ipmitool(self, argv, env, timeout, stdin):
        command = argv[argv.index("raw") + 1:] if "raw" in argv else []
        self.raw.append(command)
        if command[:3] == ["0x30", "0x45", "0x00"]:
            return SimpleNamespace(returncode=0, stdout=f" {self.mode:02x}\n", stderr="")
        if command[:3] == ["0x30", "0x45", "0x01"]:
            self.mode = int(command[3], 16)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if command[:4] == ["0x30", "0x70", "0x66", "0x01"]:
            if self.refuse_duty:
                return SimpleNamespace(returncode=1, stdout="", stderr="Unable to send RAW command (rsp=0xd5)")
            self.duty[int(command[4], 16)] = int(command[5], 16)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="Invalid command")

    def mode_sets(self):
        return [int(command[3], 16) for command in self.raw if command[:3] == ["0x30", "0x45", "0x01"]]

    def duty_writes(self, zone):
        return [int(command[5], 16) for command in self.raw
                if command[:4] == ["0x30", "0x70", "0x66", "0x01"] and int(command[4], 16) == zone]


class Rig:
    """The sidecar's poller and the controller around one fake board, on one fake clock."""

    def __init__(self, board, state_path=""):
        self.board = board
        self.clock = Clock()
        config = {"enabled": True, "fan_control": True, "fan_min_duty": 20, "fan_zones": fans.parse_zones(None),
                  "fan_backend": "auto", "fan_driver": "auto", "poll_interval_s": 3, "prefer": "redfish",
                  "fan_history_interval_s": 3, **BMC}
        self.config = config
        self.cache = sidecar.SnapshotCache(config, client_factory=lambda values: probe.RedfishClient(
            values, transport=board.redfish), clock=self.clock, wall=self.wall)
        self.backend = fans.DriverBackend(config, runner=board.ipmitool,
                                          detector=lambda target, runner=None: {"driver": "supermicro",
                                                                                "identity": {}})
        self.controller = fans.FanController(config, backend=self.backend, clock=self.clock, wall=self.wall,
                                             state_path=state_path)

    def wall(self):
        return 1_800_000_000 + self.clock.now

    def poll(self, count=1):
        for _ in range(count):
            self.clock.now += 3
            self.board.step()
            self.cache.poll_once()
            self.controller.tick(self.cache.snapshot())
        return self.controller.state()

    def zone(self, number):
        return next(zone for zone in self.controller.state()["zones"] if zone["zone"] == number)


def steps(values):
    return [abs(after - before) for before, after in zip(values, values[1:])]


class X10DruAutoModeTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state_path = Path(temp.name) / "fans" / "state.json"
        self.board = FakeX10Dru(mode=OPTIMAL)
        self.rig = Rig(self.board, state_path=str(self.state_path))
        self.controller = self.rig.controller

    def engage(self):
        self.controller.configure(mode="auto")
        state = self.rig.poll(5)
        self.assertTrue(state["engaged"])
        return state

    def test_heat_up_and_cool_down_move_the_duty_gradually_and_settle_near_the_target(self):
        state = self.engage()
        # Took over: the BMC was in optimal, is now in full, and both zones sit at the balanced floor.
        self.assertEqual((state["bmc_mode"], self.board.mode), ("optimal", FULL))
        self.assertEqual(self.board.mode_sets(), [FULL])
        self.assertEqual((self.board.duty[0], self.board.duty[1]), (30, 30))
        self.assertLess(self.board.reading("CPU1 Temp"), 45)

        # Heat-up: full load. The duty climbs no faster than 10 % a poll and the CPU settles near 70 °C.
        self.board.load = 1.0
        hottest, duties = 0, []
        for _ in range(120):
            duties.append(self.rig.poll()["zones"][0]["duty"])
            hottest = max(hottest, self.board.reading("CPU1 Temp"))
        writes = self.board.duty_writes(0)
        self.assertLessEqual(max(steps(duties)), fans.MAX_STEP)
        # Moves under 3 % are held back, so one write can carry a held-back move as well.
        self.assertLessEqual(max(steps(writes)), fans.MAX_STEP + fans.MIN_CHANGE - 1)
        self.assertLess(hottest, 85, "the CPU must not reach its limit while the hub ramps the fans")
        self.assertAlmostEqual(self.board.reading("CPU1 Temp"), 70, delta=3)
        self.assertTrue(60 <= self.board.duty[0] <= 95, self.board.duty)
        self.assertTrue(all(step >= fans.MIN_CHANGE for step in steps(writes)), "small moves are not written")
        self.assertIsNone(self.controller.state()["override"])
        # Zone 1's sensors stay cool, so its fans stay at the floor.
        self.assertEqual(self.board.duty[1], 30)
        # The sidecar's view agrees: fan speeds follow the duty.
        rpm = {s["name"]: s["value"] for s in self.rig.cache.snapshot()["sensors"] if s["unit"] == "RPM"}
        self.assertEqual(rpm["FAN1"], 300 + 16 * self.board.duty[0])

        # Cool-down: back to idle. The duty eases down 10 % a poll at most and returns to the floor.
        self.board.load = 0.1
        start = len(self.board.duty_writes(0))
        duties = [duties[-1]] + [self.rig.poll()["zones"][0]["duty"] for _ in range(120)]
        down = self.board.duty_writes(0)[start - 1:]
        self.assertLessEqual(max(steps(duties)), fans.MAX_STEP)
        self.assertLessEqual(max(steps(down)), fans.MAX_STEP + fans.MIN_CHANGE - 1)
        self.assertEqual(down, sorted(down, reverse=True))
        self.assertEqual(self.board.duty[0], 30)
        self.assertEqual(self.board.mode, FULL)
        self.assertEqual(self.board.mode_sets(), [FULL])

    def test_a_critical_sensor_sends_every_zone_to_full_and_then_eases_off(self):
        self.engage()
        self.board.critical.add("P1-DIMMA1 Temp")
        state = self.rig.poll()
        self.assertEqual((self.board.duty[0], self.board.duty[1]), (100, 100))
        self.assertIn("P1-DIMMA1 Temp reports a critical temperature", state["override"])
        self.board.critical.clear()
        self.rig.poll()
        self.assertLess(self.board.duty[0], 100)
        self.assertGreaterEqual(self.board.duty[0], 100 - fans.MAX_STEP)
        self.rig.poll(60)
        self.assertEqual(self.board.duty[0], 30)
        kinds = [item["kind"] for item in self.controller.tuning_data()["incidents"]]
        self.assertEqual(kinds, ["critical"])

    def test_a_sensor_at_its_limit_sends_its_zone_to_full(self):
        self.engage()
        # Peripheral: class limit 75, BMC critical 90 (keeps 75). Only zone 1 holds the peripheral class.
        self.board.forced["Peripheral Temp"] = 76
        state = self.rig.poll()
        self.assertEqual((self.board.duty[0], self.board.duty[1]), (30, 100))
        self.assertIn("at or over its 75 °C limit", self.rig.zone(1)["reason"])
        self.assertIsNone(state["override"])
        del self.board.forced["Peripheral Temp"]
        self.rig.poll(40)
        self.assertEqual(self.board.duty[1], 30)
        self.assertEqual([item["kind"] for item in self.controller.tuning_data()["incidents"]], ["at_limit"])

    def test_the_bmc_critical_threshold_tightens_the_limit(self):
        self.engage()
        # System: class limit 60; the X10's UpperThresholdCritical of 80 leaves it at 60. A sensor whose
        # BMC threshold is 62 would get a limit of 57; check the snapshot carries the threshold through.
        system = next(s for s in self.rig.cache.snapshot()["sensors"] if s["name"] == "System Temp")
        self.assertEqual(system["upper_critical"], 80)
        self.assertEqual(fans.thresholds({"upper_critical": 62}, "system", 0), (45, 57))
        self.assertEqual(fans.thresholds({"upper_critical": 52}, "system", 0), (37, 47))

    def test_stale_telemetry_hands_back_to_the_saved_mode_and_auto_resumes_when_it_returns(self):
        self.engage()
        self.board.redfish_down = True
        self.rig.poll(2)  # the snapshot goes stale after two missed polls
        self.assertTrue(self.controller.state()["engaged"])
        self.rig.poll(3)
        state = self.controller.state()
        self.assertFalse(state["engaged"])
        self.assertEqual(self.board.mode, OPTIMAL)
        self.assertEqual(self.board.mode_sets(), [FULL, OPTIMAL])
        self.assertIn("stale", state["fault"])
        self.assertEqual(state["mode"], "auto")
        self.assertIn("stale", [item["kind"] for item in self.controller.tuning_data()["incidents"]])
        # Telemetry back: auto mode takes the fans again, saving the BMC's mode afresh.
        self.board.redfish_down = False
        state = self.rig.poll(2)
        self.assertTrue(state["engaged"])
        self.assertEqual((state["bmc_mode"], self.board.mode), ("optimal", FULL))

    def test_a_refused_duty_write_hands_back_and_drops_to_advise(self):
        self.engage()
        self.board.refuse_duty = True
        self.board.load = 1.0
        for _ in range(40):
            state = self.rig.poll()
            if state["mode"] == "advise":
                break
        self.assertEqual(state["mode"], "advise")
        self.assertFalse(state["engaged"])
        self.assertEqual(self.board.mode, OPTIMAL)
        self.assertIn("A fan command failed", state["fault"])
        # The refused raw duty command is not control evidence. The restore is complete only
        # because the saved mode was written and then read back as optimal.
        self.assertEqual((state["restore_pending"], state["restore_target"]), (False, "optimal"))
        self.assertEqual(state["restore_confirmed_at"], state["observed_mode_at"])
        self.assertEqual((state["observed_mode"], state["last_confirmed_mode"]), ("optimal", "optimal"))
        self.assertTrue(state["last_confirmed_current"])
        self.assertEqual((state["controller_owner"], state["closed_loop_active"]), ("bmc", False))
        self.assertTrue(all(zone["written"] is None for zone in state["zones"]))
        writes = len(self.board.raw)
        self.rig.poll(5)  # advise mode writes nothing
        self.assertEqual(len(self.board.raw), writes)

    def test_the_sidecar_stopping_or_crashing_hands_back(self):
        self.engage()
        # A clean stop: main() releases in its finally.
        self.assertTrue(self.controller.release("the BMC sidecar stopped"))
        self.assertEqual(self.board.mode, OPTIMAL)
        # A crash: the state file still says engaged; the next start (or fans.py --restore) hands back.
        self.controller.configure(mode="auto")
        self.rig.poll(2)
        self.assertEqual(self.board.mode, FULL)
        restarted = fans.FanController(self.rig.config, backend=fans.DriverBackend(
            self.rig.config, runner=self.board.ipmitool,
            detector=lambda target, runner=None: {"driver": "supermicro", "identity": {}}),
            clock=self.rig.clock, wall=self.rig.wall, state_path=str(self.state_path))
        self.assertFalse(restarted.engaged)
        self.assertEqual(self.board.mode, OPTIMAL)
        self.assertEqual(restarted.mode, "auto")

    def test_history_records_zones_classes_and_fan_speeds(self):
        self.engage()
        self.board.load = 1.0
        self.rig.poll(20)
        sample = self.controller.tuning_data()["samples"][-1]
        self.assertEqual(sample["profile"], "balanced")
        self.assertTrue(sample["engaged"])
        cpu = sample["classes"]["cpu"]
        self.assertEqual((cpu["target"], cpu["limit"]), (70, 85))
        self.assertIn(cpu["sensor"], ("CPU1 Temp", "CPU2 Temp"))
        zone0, zone1 = sample["zones"]
        self.assertEqual(zone0["rpm"], 300 + 16 * self.board.duty[0])
        self.assertEqual(zone1["rpm"], 300 + 16 * self.board.duty[1])
        self.assertEqual(zone0["driver"], "cpu")
        self.assertEqual(zone0["written"], self.board.duty[0])


class X9IpmiOnlyTest(unittest.TestCase):
    """The X9 has no Redfish: temperatures come from IPMI's SDR. It refuses the duty write (0x82)."""

    SDR = ("CPU Temp         | 01h | ok  |  3.1 | {cpu} degrees C\n"
           "System Temp      | 11h | ok  |  7.1 | 31 degrees C\n"
           "Peripheral Temp  | 12h | ok  |  7.2 | 38 degrees C\n"
           "PCH Temp         | 0Ah | {pch_status}  |  7.3 | 42 degrees C\n"
           "P1-DIMMA1 Temp   | B0h | ns  | 32.64 | No Reading\n"
           "FAN1             | 41h | ok  | 29.1 | 1500 RPM\n"
           "FANA             | 45h | ok  | 29.5 | 1200 RPM\n"
           "Chassis Intru    | AAh | ok  | 23.1 | 0x00\n")
    SENSOR = ("CPU Temp         | 45.000     | degrees C  | ok    | 0.000     | 0.000     | 0.000     | 80.000    "
              "| 85.000    | 85.000\n"
              "System Temp      | 31.000     | degrees C  | ok    | -9.000    | -7.000    | -5.000    | 75.000    "
              "| 77.000    | 79.000\n")

    def setUp(self):
        self.cpu = 60
        self.pch_status = "ok"
        self.calls = []
        self.mode = STANDARD

    def ipmitool(self, argv, env, timeout, stdin):
        command = argv[argv.index("-R") + 2:]
        while command[:1] in (["-C"], ["-L"]):
            command = command[2:]
        self.calls.append(command)
        ok = lambda text="": SimpleNamespace(returncode=0, stdout=text, stderr="")  # noqa: E731
        if command[:2] == ["sdr", "elist"]:
            return ok(self.SDR.format(cpu=self.cpu, pch_status=self.pch_status))
        if command == ["sensor"]:
            return ok(self.SENSOR)
        if command[:3] == ["chassis", "power", "status"]:
            return ok("Chassis Power is on\n")
        if command[:2] == ["mc", "info"]:
            return ok("Firmware Revision         : 3.19\n")
        if command[:2] == ["sel", "elist"]:
            return ok("")
        if command[:1] == ["raw"] and command[1:4] == ["0x30", "0x45", "0x00"]:
            return ok(f" {self.mode:02x}\n")
        if command[:1] == ["raw"] and command[1:4] == ["0x30", "0x45", "0x01"]:
            self.mode = int(command[4], 16)
            return ok()
        if command[:1] == ["raw"] and command[1:4] == ["0x30", "0x91", "0x5a"]:
            return SimpleNamespace(returncode=1, stdout="", stderr="Unable to send RAW command (netfn=0x30 "
                                   "lun=0x0 cmd=0x91 rsp=0x82): Unknown (0x82)")
        return SimpleNamespace(returncode=1, stdout="", stderr="Invalid command")

    def rig(self):
        target = targets.make_target("sidecar", {**{k: v for k, v in BMC.items() if k != "verify_tls"},
                                                 "driver": "supermicro-x9", "access": "read", "redfish": "off",
                                                 "web": "off"})
        driver = detect.make_driver(target, {"driver": "supermicro-x9", "identity": {}}, runner=self.ipmitool)
        clock = Clock()
        config = {"enabled": True, "fan_control": True, "fan_min_duty": 20, "fan_zones": fans.parse_zones(None),
                  "poll_interval_s": 30, "prefer": "ipmi", "fan_history_interval_s": 30, **BMC}
        cache = sidecar.SnapshotCache(config, client_factory=lambda values: ipmi_client.IpmiClient(
            values, driver=driver), clock=clock)
        backend = fans.DriverBackend(config, runner=self.ipmitool,
                                     detector=lambda target, runner=None: {"driver": "supermicro-x9", "identity": {}})
        controller = fans.FanController(config, backend=backend, clock=clock, state_path="")

        def poll(count=1):
            for _ in range(count):
                driver.sensor_cache = None  # the driver's 30 s cache runs on the real clock
                clock.now += 31
                cache.poll_once()
                controller.tick(cache.snapshot())
            return controller.state()
        return cache, controller, poll

    def test_sdr_temperatures_drive_advice_and_thresholds_arrive_from_the_slow_listing(self):
        cache, controller, poll = self.rig()
        state = poll()
        sensors = {s["name"]: s for s in cache.snapshot()["sensors"]}
        self.assertEqual((sensors["CPU Temp"]["value"], sensors["CPU Temp"]["unit"]), (60, "degrees C"))
        self.assertNotIn("upper_critical", sensors["CPU Temp"])   # the first poll skips the slow listing
        self.assertEqual(state["mode"], "advise")
        zone0 = next(zone for zone in state["zones"] if zone["zone"] == 0)
        self.assertEqual((zone0["hottest"]["name"], zone0["duty"]), ("CPU Temp", 30))
        poll()
        sensors = {s["name"]: s for s in cache.snapshot()["sensors"]}
        self.assertEqual(sensors["CPU Temp"]["upper_critical"], 85)
        self.assertEqual(sum(1 for call in self.calls if call == ["sensor"]), 1)
        # CPU limit: min(85, 85 - 5) = 80; target min(70, 70) = 70. A hot CPU raises the advice.
        self.cpu = 76
        state = poll(2)
        zone0 = next(zone for zone in state["zones"] if zone["zone"] == 0)
        self.assertEqual((zone0["hottest"]["target"], zone0["hottest"]["limit"]), (70, 80))
        self.assertGreater(zone0["duty"], 30)
        self.assertTrue(any(d["text"].startswith("Would set cpu zone") for d in state["decisions"]))
        self.assertFalse(any(call[:1] == ["raw"] for call in self.calls), "advise mode writes nothing")
        self.assertEqual(sum(1 for call in self.calls if call == ["sensor"]), 1, "thresholds are read hourly")

    def test_an_ipmi_critical_status_forces_full_speed(self):
        _, controller, poll = self.rig()
        poll()
        self.pch_status = "cr"
        state = poll()
        self.assertIn("PCH Temp reports a critical temperature", state["override"])
        self.assertEqual({zone["duty"] for zone in state["zones"]}, {100})

    def test_auto_mode_is_refused_once_the_x9_has_refused_a_duty_write(self):
        _, controller, poll = self.rig()
        poll()
        controller.configure(mode="auto")          # not known to fail yet: allowed, and tried
        state = poll()
        self.assertEqual(state["mode"], "advise")
        self.assertIn("does not accept manual fan duty", state["fault"])
        self.assertEqual(self.mode, STANDARD, "handed back to the BMC's own mode")
        with self.assertRaises(fans.FanError) as caught:
            controller.configure(mode="auto")
        self.assertEqual(str(caught.exception), "fan_duty_unsupported")
        self.assertIn("does not accept manual fan duty", caught.exception.detail)
        with self.assertRaises(fans.FanError):
            controller.set_policy(mode="auto", profile="quiet", admin=True)
        self.assertEqual(controller.policy()["profile"], "balanced", "a refused policy changes nothing")

    def test_a_board_without_fan_commands_is_refused_before_anything_is_written(self):
        config = {"enabled": True, "fan_control": True, "fan_min_duty": 20, "fan_zones": fans.parse_zones(None),
                  **BMC}
        backend = fans.DriverBackend(config, runner=self.ipmitool,
                                     detector=lambda target, runner=None: {"driver": "ipmi", "identity": {}})
        controller = fans.FanController(config, backend=backend, state_path="")
        with self.assertRaises(fans.FanError) as caught:
            controller.configure(mode="auto")
        self.assertEqual(str(caught.exception), "fan_duty_unsupported")
        self.assertEqual(controller.mode, "advise")
        self.assertFalse(any(call[:1] == ["raw"] for call in self.calls))


if __name__ == "__main__":
    unittest.main()
