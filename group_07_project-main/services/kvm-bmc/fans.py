#!/usr/bin/env python3
"""Adaptive fan control for the managed server, through its BMC.

The controller watches the BMC's temperature sensors on every telemetry poll
and works out, per fan zone, the lowest duty that keeps every sensor in that
zone at or below its target. It runs in one of three modes:

  bmc     the BMC's own fan mode decides; the hub only reports
  advise  the hub computes and shows what it would set, but writes nothing
  auto    the hub sets the zone duties (needs FAN_CONTROL=1 in bmc.conf)

In auto mode the hub first saves the BMC's current mode and its takeover
intent, then switches the BMC to its "full" fan mode so it does not fight the
hub. Any of these hands control back to the saved BMC mode when write and
readback confirm it: leaving auto, stale telemetry, a failed write, the
sidecar stopping, and (from the state file) the sidecar starting after a
crash. An unknown original mode or mismatched BMC identity is left visibly
unresolved instead of guessing or touching a replacement.
A sensor at its limit, a critical sensor or a failed fan sends every zone to
100 % before anything else is considered. So does, for its own zones, a
temperature sensor that stops reading while the server is on. Auto mode is
refused up front where the board's duty write is unknown or has been refused,
or where its fan mode cannot be read back (fan_duty_unsupported).

The controller also keeps a bounded history (six hours, one sample per 30 s) of
every zone and sensor class, and a list of incidents, which tuning.py reads to
suggest thermal-policy changes for an admin to approve.

`python3 fans.py --restore` attempts the recorded hand-back from the state
file; systemd runs it after kvm-bmc stops, however it stopped.
"""

import argparse
from collections import deque
import json
import math
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import threading
import time


# Temperature sensor classes: (class, name pattern, target °C, limit °C). The
# target is where the controller tries to hold the hottest sensor; the limit is
# where it gives up modulating and runs the zone at 100 %. When the BMC reports
# its own upper thresholds, the limit is kept at least 5 °C below the critical
# one and the target at least 10 °C below the limit.
SENSOR_CLASSES = (
    ("cpu", r"cpu|processor|package|\bcore", 70, 85),
    ("vrm", r"\bvr|vrm|vcore", 80, 100),
    ("dimm", r"dimm|memory|\bmem\b", 60, 80),
    ("pch", r"pch|chipset", 65, 85),
    ("disk", r"nvme|ssd|hdd|disk|drive|m\.2", 45, 60),
    ("pcie", r"gpu|pcie|aoc|add.?in|\bnic\b", 70, 85),
    ("peripheral", r"periph", 55, 75),
    ("system", r"system|inlet|ambient|board|\bmb\b", 45, 60),
)
CLASS_NAMES = tuple(name for name, *_ in SENSOR_CLASSES)

# Profiles shift every target (°C) and set the lowest duty the hub will use.
PROFILES = {
    "quiet": {"offset": 5, "floor": 20},
    "balanced": {"offset": 0, "floor": 30},
    "cool": {"offset": -8, "floor": 40},
}
MODES = ("bmc", "advise", "auto")

DEFAULT_ZONES = "0=cpu,vrm,dimm,pch,system;1=peripheral,disk,pcie,system"

# Controller tuning, in duty percent. Proportional: per unit of "pressure"
# (0 at target, 1 at the limit). Integral: per second per unit of pressure.
KP = 60.0
KI = 1.5
MAX_STEP = 10       # most a zone's duty moves per tick, except overrides
MIN_CHANGE = 3      # smaller moves are not written, to avoid hunting
STALE_TICKS = 3     # consecutive stale polls before auto hands back to the BMC
STATE_SAVE_FAILED = "the fan recovery state could not be saved"
MAX_TRACKED = 256   # temperature sensors remembered as reading
# The most temperature and fan readings a telemetry client passes on, and the most rows of
# other kinds (voltages, supply states) beside them.
MAX_CONTROL_SENSORS = 256
MAX_OTHER_SENSORS = 64

TEMP_UNITS = {"cel", "c", "°c", "degrees c", "celsius"}
# Redfish health "Critical" is normalised to "crit" by the probe; IPMI sensors (ipmi_client.py) keep
# kvm-mcp's words, "critical" and "non-recoverable".
CRITICAL_STATUSES = ("crit", "critical", "non-recoverable")

# Tuning history: one sample of every zone and sensor class this often, this many kept (6 h).
HISTORY_INTERVAL_S = 30
HISTORY_POINTS = 720

# BMC/FRU fields often ship with placeholders. They are not machine identity.
EMPTY_IDENTITY_VALUES = {"", "0", "none", "n/a", "na", "unknown", "not specified", "not available",
                         "default string", "to be filled by o.e.m.", "to be filled by oem", "0123456789",
                         "1234567890", "system serial number", "system product name",
                         "00000000-0000-0000-0000-000000000000", "ffffffff-ffff-ffff-ffff-ffffffffffff"}


def identity_text(value):
    """A bounded non-placeholder identity string, or None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text[:128] if text and text.lower() not in EMPTY_IDENTITY_VALUES else None


def first_identity(*values):
    for value in values:
        found = identity_text(value)
        if found:
            return found
    return None


class FanError(Exception):
    def __init__(self, message, detail=None):
        super().__init__(message)
        self.detail = detail


# --- configuration ---------------------------------------------------------

def parse_zones(text):
    """`0=cpu,vrm;1=disk` -> [(0, ("cpu", "vrm")), (1, ("disk",))]."""
    zones = []
    for part in (text or DEFAULT_ZONES).split(";"):
        part = part.strip()
        if not part:
            continue
        number, _, classes = part.partition("=")
        if not number.isdecimal() or not 0 <= int(number) <= 7:
            raise FanError("FAN_ZONES zone numbers must be 0 to 7")
        names = tuple(name.strip() for name in classes.split(",") if name.strip())
        if not names or any(name not in CLASS_NAMES for name in names):
            raise FanError("FAN_ZONES classes must be from: " + ", ".join(CLASS_NAMES))
        if any(existing == int(number) for existing, _ in zones):
            raise FanError("FAN_ZONES lists a zone twice")
        zones.append((int(number), names))
    if not zones:
        raise FanError("FAN_ZONES is empty")
    return zones


def fan_config(values):
    """Fan settings from the raw bmc.conf key/value pairs."""
    control = values.get("FAN_CONTROL", "0")
    if control not in ("0", "1"):
        raise FanError("FAN_CONTROL must be 0 or 1")
    backend = values.get("FAN_BACKEND", "auto")
    if backend not in BACKENDS:
        raise FanError("FAN_BACKEND must be one of " + ", ".join(BACKENDS))
    driver = values.get("FAN_DRIVER", "auto")
    if driver not in ("auto", "supermicro-x9", "supermicro", "dell"):
        raise FanError("FAN_DRIVER must be auto, supermicro-x9, supermicro or dell")
    floor = values.get("FAN_MIN_DUTY", "20")
    if not floor.isdecimal() or not 10 <= int(floor) <= 100:
        raise FanError("FAN_MIN_DUTY must be 10 to 100")
    return {"fan_control": control == "1", "fan_backend": backend, "fan_min_duty": int(floor),
            "fan_driver": driver,
            "fan_zones": parse_zones(values.get("FAN_ZONES")),
            "fan_state_path": values.get("FAN_STATE_PATH", "/var/lib/kvm/fans/state.json")}


# --- backends --------------------------------------------------------------

class DryRunBackend:
    """Records what would be written. Used in tests, demos and before trusting a board."""

    name = "dry-run"

    def __init__(self):
        self.mode = "standard"
        self.duties = {}
        self.writes = []

    def read_mode(self):
        return self.mode

    def set_mode(self, mode):
        self.mode = mode
        self.writes.append(("mode", mode))

    def set_duty(self, zone, duty):
        self.duties[zone] = duty
        self.writes.append(("duty", zone, duty))


class SupermicroIpmiBackend:
    """Supermicro X10-X12 OEM IPMI fan commands, sent with ipmitool over LAN.

    X9 boards take a different duty command (0x30 0x91 0x5A 0x03, 0-255); use the
    auto backend for them.

    Mode: raw 0x30 0x45 0x00 reads it, 0x30 0x45 0x01 <mode> sets it.
    Duty: raw 0x30 0x70 0x66 0x01 <zone> <0-100> (valid while the mode is full).
    The password reaches ipmitool through its environment (-E), not argv.
    """

    name = "supermicro-ipmi"
    MODES = {"standard": 0, "full": 1, "optimal": 2, "pue": 3, "heavy_io": 4}

    def __init__(self, config, runner=subprocess.run):
        self.config = config
        self.runner = runner

    def check_control(self):
        """The X10-X12 duty command is assumed to work; the first write that fails says otherwise."""
        return None

    def _raw(self, *arguments):
        command = ["ipmitool", "-I", "lanplus", "-H", self.config["host"], "-U", self.config["user"], "-E",
                   "raw", *arguments]
        environment = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "IPMI_PASSWORD": self.config["password"]}
        try:
            result = self.runner(command, env=environment, capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise FanError("ipmitool could not reach the BMC") from error
        if result.returncode != 0:
            raise FanError("the BMC refused the fan command")
        return result.stdout.strip()

    def read_mode(self):
        output = self._raw("0x30", "0x45", "0x00")
        try:
            value = int(output.split()[-1], 16)
        except (IndexError, ValueError) as error:
            raise FanError("unexpected fan mode reply") from error
        for name, number in self.MODES.items():
            if number == value:
                return name
        raise FanError(f"the BMC reported an unknown fan mode (0x{value:02x})")

    def set_mode(self, mode):
        self._raw("0x30", "0x45", "0x01", f"0x{self.MODES[mode]:02x}")

    def set_duty(self, zone, duty):
        self._raw("0x30", "0x70", "0x66", "0x01", f"0x{zone:02x}", f"0x{int(duty):02x}")


MCP_DIR = Path(__file__).resolve().parent.parent / "kvm-mcp"


def _mcp():
    """The BMC MCP server's detection and drivers (services/kvm-mcp), imported on first use."""
    if str(MCP_DIR) not in sys.path:
        sys.path.insert(0, str(MCP_DIR))
    import detect
    import ipmi
    import targets
    return detect, ipmi, targets


class DriverBackend:
    """Fan commands through the hub's shared BMC drivers (services/kvm-mcp).

    The board is detected once, on first use, and its own commands are used:
    Supermicro X9 (0x30 0x91 0x5A 0x03), Supermicro X10 and later (0x30 0x70 0x66)
    and Dell iDRAC 7/8 (0x30 0x30). A BMC whose driver has no fan commands (generic
    IPMI, Redfish only) is refused, and the controller falls back to advise mode.
    """

    name = "auto"
    RETRY_S = 30    # a failed detection is not repeated sooner; each try can take many seconds

    def __init__(self, config, runner=None, detector=None, clock=time.monotonic):
        self.config = config
        self.runner = runner
        self.detector = detector
        self.clock = clock
        self._driver = None
        self._detection = None
        self._failed = None     # (when, message) of the latest failed detection

    def driver(self):
        if self._driver is not None:
            return self._driver
        if self._failed and self.clock() - self._failed[0] < self.RETRY_S:
            raise FanError(self._failed[1])
        try:
            self._driver = self._detect()
        except FanError as error:
            self._failed = (self.clock(), str(error))
            raise
        self._failed = None
        return self._driver

    def _detect(self):
        detect, ipmi, targets = _mcp()
        try:
            target = targets.make_target("fans", {
                "host": self.config["host"], "user": self.config["user"], "password": self.config["password"],
                "driver": self.config.get("fan_driver", "auto"), "access": "control",
                "verify_tls": "1" if self.config.get("verify_tls") else "0",
                "min_fan_duty": str(self.config.get("fan_min_duty", 20))})
        except targets.ConfigError as error:
            raise FanError(str(error)) from error
        try:
            found = (self.detector or detect.detect)(target, runner=self.runner) \
                if target["driver"] == "auto" else None
            if found is not None and not found.get("driver"):
                raise FanError("no BMC answered IPMI or Redfish at " + target["host"])
            driver = detect.make_driver(target, found, runner=self.runner)
        except ipmi.IpmiError as error:
            raise FanError(f"BMC detection failed: {error}") from error
        caps = driver.capabilities()
        if not (caps.get("fan_mode") and caps.get("fan_duty")):
            raise FanError(f"the {driver.family} driver has no fan commands; use dry-run or advise mode")
        self._detection = found if isinstance(found, dict) else None
        return driver

    def check_control(self):
        """Raise FanError unless this BMC is known to take both fan mode and duty writes and to
        report its current mode. Without that readback the controller cannot preserve the mode
        it took over from, so even a working duty write is not safe ownership evidence."""
        driver = self.driver()
        caps = driver.capabilities()
        if not (caps.get("fan_mode") and caps.get("fan_duty")):
            note = getattr(driver, "capability_notes", lambda: {})().get("fan_duty")
            raise FanError(note or f"the {driver.family} driver cannot set the fan duty")
        try:
            self.read_mode()
        except FanError as error:
            raise FanError(f"the current fan mode cannot be read, so ownership cannot be restored: {error}") \
                from error

    def _call(self, function):
        _, ipmi, _ = _mcp()
        try:
            return function(self.driver())
        except ipmi.IpmiError as error:
            raise FanError(str(error)) from error

    def read_mode(self):
        report = self._call(lambda driver: driver.fan_mode())
        mode = report.get("mode") if isinstance(report, dict) else None
        note = report.get("note", "") if isinstance(report, dict) else ""
        if "cannot report" in note:
            raise FanError("the BMC cannot report its fan mode")
        if mode in ("standard", "full", "optimal", "pue", "heavy_io"):
            return mode
        raise FanError(f"the BMC reported an unknown fan mode ({mode or 'nothing'})")

    def supports_mode(self, mode):
        return mode in self.driver().fan_modes

    def set_mode(self, mode):
        self._call(lambda driver: driver.set_fan_mode(mode if mode in driver.fan_modes else "standard"))

    def set_duty(self, zone, duty):
        # The controller keeps its own FAN_MIN_DUTY floor, so the driver's is not applied twice.
        self._call(lambda driver: driver.set_fan_duty(zone, int(duty), force_low=True))

    def zones(self):
        """The board's fan zones, for example (0,) on a Dell or (0, 1) on a Supermicro."""
        return tuple(self.driver().fan_zones)

    def describe(self):
        driver = self._driver
        return driver.family if driver else None

    def ownership_identity(self):
        """Best-effort hardware identity from detection or a fresh read-only inventory.

        This is evidence for the fan ownership record only; it is never a credential and may be
        empty when the BMC reports no useful FRU/GUID fields or cannot be reached.
        """
        try:
            self.driver()
        except FanError:
            pass      # the host boundary remains; the write itself will report the network failure

        def extract(inventory):
            inventory = inventory if isinstance(inventory, dict) else {}
            bmc = inventory.get("bmc") if isinstance(inventory.get("bmc"), dict) else {}
            fru = inventory.get("fru") if isinstance(inventory.get("fru"), dict) else {}
            return {
                "guid": identity_text(bmc.get("guid")),
                "serial": first_identity(fru.get("Board Serial"), fru.get("Product Serial"),
                                         fru.get("Chassis Serial")),
                "board": first_identity(inventory.get("board"), fru.get("Board Product"),
                                        fru.get("Product Name"), fru.get("Board Part Number")),
                "manufacturer": first_identity(fru.get("Board Mfg"), fru.get("Product Manufacturer"),
                                               bmc.get("manufacturer")),
            }

        detection = self._detection or {}
        result = extract(detection.get("identity"))
        if self._driver is not None and not (result.get("guid") and result.get("serial")):
            try:
                inventory = self._call(lambda driver: driver.inventory())
            except FanError:
                inventory = {}
            for key, value in extract(inventory).items():
                if value and not result.get(key):
                    result[key] = value
        return {key: value for key, value in result.items() if value}


BACKENDS = ("auto", "supermicro-ipmi", "dry-run")


def make_backend(config):
    if config.get("fan_backend") == "dry-run":
        return DryRunBackend()
    if config.get("fan_backend") == "supermicro-ipmi":
        return SupermicroIpmiBackend(config)
    return DriverBackend(config)


# --- sensor handling -------------------------------------------------------

def is_temperature(sensor):
    unit = sensor.get("unit")
    if isinstance(unit, str) and unit.strip().lower() in TEMP_UNITS:
        return True
    name = sensor.get("name") or sensor.get("id") or ""
    return unit in (None, "") and "temp" in name.lower()


def is_fan(sensor):
    unit = sensor.get("unit") if isinstance(sensor.get("unit"), str) else ""
    name = (sensor.get("name") or sensor.get("id") or "").lower()
    return unit.lower() == "rpm" or ("fan" in name and unit.lower() in ("%", "percent"))


def steers_fans(sensor):
    """Whether fan control may need this reading: a temperature, or a fan (with or without a reading)."""
    return is_temperature(sensor) or is_fan(sensor) or \
        (sensor.get("unit") in (None, "") and "fan" in (sensor.get("name") or "").lower())


def bounded_sensors(sensors):
    """(sensors to report, temperatures and fans left out), in the BMC's order. Temperatures and
    fans are counted apart from the rest, so their row in the listing does not matter."""
    kept, control, other = [], 0, 0
    for sensor in sensors:
        if steers_fans(sensor):
            control += 1
            if control > MAX_CONTROL_SENSORS:
                continue
        else:
            other += 1
            if other > MAX_OTHER_SENSORS:
                continue
        kept.append(sensor)
    return kept, max(0, control - MAX_CONTROL_SENSORS)


def is_critical(sensor):
    return sensor.get("status") in CRITICAL_STATUSES


def fan_zone(name):
    """The fan zone a fan most likely belongs to, from its name: Supermicro's FAN1-FANn cool the CPU
    zone (0) and FANA-FAND the peripheral zone (1); a Dell's Fan1-Fan6 are its one zone. None when the
    name says nothing."""
    match = re.search(r"fan\s*[-_]?\s*([0-9]+|[a-z])\b", (name or "").lower())
    if not match:
        return None
    return 1 if match.group(1).isalpha() else 0


def classify(sensor):
    text = f"{sensor.get('name') or ''} {sensor.get('id') or ''}".lower()
    for name, pattern, _, _ in SENSOR_CLASSES:
        if re.search(pattern, text):
            return name
    return "system"


def class_defaults(sensor_class):
    """(target, limit) in °C built into the controller for a sensor class."""
    _, _, target, limit = next(item for item in SENSOR_CLASSES if item[0] == sensor_class)
    return target, limit


# Thermal policy: a class's base target may be set between these bounds. The upper
# one keeps the same 10 °C below the class limit that thresholds() keeps; limits
# themselves (and the BMC's critical thresholds) are never changed.
TARGET_MIN = 30
LIMIT_MARGIN = 10


def target_bounds(sensor_class):
    """(lowest, highest) base target in °C the thermal policy accepts for a class."""
    return TARGET_MIN, class_defaults(sensor_class)[1] - LIMIT_MARGIN


def thresholds(sensor, sensor_class, offset, targets=None):
    """(target, limit) in °C for one sensor under the active profile and policy targets."""
    target, limit = class_defaults(sensor_class)
    if targets and sensor_class in targets:
        target = targets[sensor_class]
    critical = sensor.get("upper_critical")
    if isinstance(critical, (int, float)) and not isinstance(critical, bool) and 20 < critical < 150:
        limit = min(limit, critical - 5)
        target = min(target, limit - 10)
    target += offset
    return target, max(limit, target + 5)


def numeric(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


# --- controller ------------------------------------------------------------

class ZoneState:
    def __init__(self, zone, classes):
        self.zone = zone
        self.classes = classes
        self.label = f"{classes[0].upper() if classes[0] in ('cpu', 'pch', 'vrm') else classes[0].capitalize()} zone"
        self.integral = None   # learned base duty; starts at the floor
        self.duty = None       # latest recommendation
        self.written = None    # latest duty actually sent to the BMC


class FanController:
    DECISIONS = 40
    FAN_WINDOW_S = 600

    def __init__(self, config, backend=None, clock=time.monotonic, wall=time.time, state_path=None):
        self.config = config
        self.backend = backend if backend is not None else make_backend(config)
        self.clock = clock
        self.wall = wall
        self.lock = threading.RLock()
        self.zones = [ZoneState(zone, classes) for zone, classes in config.get("fan_zones") or parse_zones(None)]
        path = state_path if state_path is not None else config.get("fan_state_path")
        self.state_path = Path(path) if path else None
        self.mode = "advise"
        self.profile = "balanced"
        self.engaged = False        # the hub owns, or is about to take, the BMC's full mode
        self.saved_mode = None      # the BMC's mode before the hub engaged
        self.owner = None           # identity of the BMC named by an engaged recovery record
        self.target_owner = None    # current-sidecar identity evidence, when ownership had to be established
        self.target_owner_at = None
        self.ownership_blocked = False  # a recovered record names another BMC: never write here
        self.owner_evidence_invalid = False  # explicit damaged owner evidence must survive saves
        self.restore_pending = False    # a hand-back was attempted but has no confirming readback
        self.restore_fault = None       # the unresolved-restore fault currently shown in fault
        self.restore_target = None      # the mode hand-back most recently requested, while evidence is relevant
        self.restore_requested_at = None
        self.restore_confirmed_at = None
        # Mode evidence is deliberately separate from duty writes. observed_mode is the
        # latest successful readback, even when it disproves the request; the confirmed
        # fields change only when a requested takeover or hand-back reads back exactly.
        self.observed_mode = None
        self.observed_mode_at = None
        self.last_confirmed_mode = None
        self.last_confirmed_at = None
        self.last_confirmed_owner = None
        self.sample_fresh = False       # the last tick ran on fresh telemetry
        self.stopped = False            # shutdown() was called; no step may take the fans again
        self.sensors_dropped = 0        # temperatures and fans the BMC listed past the bound
        self.fault = None
        self.stale_fault = None         # the one fault a confirmed takeover clears again
        self.last_tick = None
        self.stale_ticks = 0
        self.decisions = deque(maxlen=self.DECISIONS)
        self.fan_samples = {}       # fan id -> deque of (time, rpm, status)
        self.override = None
        self.observed_at = None
        self.written = {}           # board zone -> latest duty actually sent
        self.folded = set()         # configured zones the board does not have
        self.targets = {}           # thermal policy: sensor class -> base target °C
        # Temperature sensors that have given a reading since the server was last seen off, or
        # since the mode was last changed: (id, name) -> sensor class. One of these that stops
        # reading while the server is on has failed; one that never read is simply not fitted.
        self.reading = {}
        # Tuning (tuning.py): a bounded history of what each zone and sensor class did, when the policy
        # last changed, and the moments something went wrong (kept apart from the shorter decision log).
        self.history = deque(maxlen=HISTORY_POINTS)
        self.history_at = None
        self.history_interval = config.get("fan_history_interval_s", HISTORY_INTERVAL_S)
        self.policy_at = int(wall())
        self.incidents = deque(maxlen=100)
        self._load()

    # Persistence keeps the chosen mode across restarts and lets a restart
    # (or --restore) hand control back if the sidecar died while engaged.
    def _ownership(self):
        """Serializable identity evidence for the BMC this controller would write.

        A host address is the always-available boundary. Detection may add board, serial
        number or system GUID evidence, which lets the comparison catch a different server
        behind the same address without ever storing credentials.
        """
        owner = {"host": identity_text(self.config.get("host")),
                 "backend": identity_text(getattr(self.backend, "name", None))}
        identify = getattr(self.backend, "ownership_identity", None)
        machine = None
        if callable(identify):
            machine = identify()
        elif isinstance(identify, dict):
            machine = identify
        if isinstance(machine, dict):
            for key in ("guid", "serial", "board", "manufacturer"):
                owner[key] = identity_text(machine.get(key))
        describe = getattr(self.backend, "describe", None)
        if callable(describe):
            owner["driver"] = identity_text(describe())
        return {key: value for key, value in owner.items() if value}

    @staticmethod
    def _identity_record(value):
        """A small JSON-safe ownership record restricted to non-secret identity evidence."""
        if not isinstance(value, dict):
            return None
        clean = {}
        for key in ("host", "backend", "driver", "guid", "serial", "board", "manufacturer"):
            found = identity_text(value.get(key))
            if found:
                clean[key] = found
        return clean or None

    @staticmethod
    def _evidence_time(value):
        """A plausible Unix timestamp from recovery evidence, or None."""
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            return None
        return int(value) if 0 <= value < 4_102_444_800 else None  # before 2100-01-01

    def _current_ownership(self):
        """Read and remember the ownership evidence for the sidecar's current target."""
        owner = self._ownership()
        self.target_owner = owner
        self.target_owner_at = int(self.wall())
        return owner

    def _target_reference(self):
        """Best current-target evidence available without provoking a fresh hardware probe."""
        if isinstance(self.target_owner, dict) and self.target_owner:
            return self.target_owner
        reference = {"host": identity_text(self.config.get("host")),
                     "backend": identity_text(getattr(self.backend, "name", None))}
        describe = getattr(self.backend, "describe", None)
        if callable(describe):
            reference["driver"] = identity_text(describe())
        return {key: value for key, value in reference.items() if value}

    def _target_matches(self, owner):
        """Whether recorded ownership evidence may describe this sidecar's current target.

        Empty evidence is not a match: it is simply silent. Host-only evidence remains
        conservative, while a richer target record (captured when ownership was established)
        can still match the same hardware across a management-address change.
        """
        clean = self._identity_record(owner)
        if not clean:
            return False
        target = self._identity_record(self.target_owner)
        if target and clean == target:
            # Equality with evidence captured when this process established ownership is a
            # valid in-process binding even in hostless test harnesses. Do not persist that
            # shortcut across a restart: a backend name alone is not a BMC identity.
            return True
        if not any(clean.get(key) for key in ("host", "guid", "serial", "board")):
            return False
        return self._same_owner(clean, self._target_reference())

    def _read_mode(self):
        """Read the BMC fan mode and retain when that observation was made."""
        mode = self.backend.read_mode()
        self.observed_mode = mode
        self.observed_mode_at = int(self.wall())
        return mode

    def _confirm_mode(self, mode, owner):
        """Mark a requested mode as confirmed by the readback just made."""
        self.last_confirmed_mode = mode
        self.last_confirmed_at = self.observed_mode_at or int(self.wall())
        self.last_confirmed_owner = self._identity_record(owner)

    def _control_view(self):
        """(controller owner, suppression reason), derived only from mode/ownership evidence."""
        if self.ownership_blocked:
            return "unknown", self.fault or "fan ownership evidence does not match the selected sidecar target"
        if self.restore_pending:
            return "unknown", "a fan hand-back has not been confirmed by matching mode readback"
        if self.engaged:
            if self.last_confirmed_mode == "full" and self._target_matches(self.last_confirmed_owner):
                return "hub", None
            return "unknown", "hub fan ownership has not been confirmed by matching mode readback"
        return "bmc", None

    @staticmethod
    def _same_owner(saved, current):
        """Whether ownership evidence admits that two records are the same BMC.

        Shared GUID/serial evidence wins over an address change, as in thermal tuning. Any
        contradiction in GUID, serial or board is fatal. Without shared hardware evidence the
        BMC host is the only safe boundary; when neither side has even that (test/dry-run rigs),
        there is no contrary evidence and legacy behavior is preserved.
        """
        if not isinstance(saved, dict) or not saved:
            return True       # legacy records predate owner evidence
        current = current if isinstance(current, dict) else {}

        def value(owner, key):
            found = owner.get(key)
            return found.strip().lower() if isinstance(found, str) and found.strip() else None

        shared = [key for key in ("guid", "serial", "board") if value(saved, key) and value(current, key)]
        if any(value(saved, key) != value(current, key) for key in shared):
            return False
        if {"guid", "serial"} & set(shared):
            return True
        saved_host, current_host = value(saved, "host"), value(current, "host")
        if saved_host or current_host:
            return bool(saved_host and saved_host == current_host)
        return True

    def _ownership_mismatch(self):
        self.ownership_blocked = True
        self.restore_pending = True
        self.fault = ("The fan recovery state belongs to a different BMC; not touching this one; "
                      "check the original BMC directly")
        self.restore_fault = self.fault
        self._record("fault", self.fault)
        self._incident("ownership_mismatch", self.fault)

    def _ownership_invalid(self):
        self.ownership_blocked = True
        self.owner_evidence_invalid = True
        self.restore_pending = True
        self.fault = ("The fan recovery ownership evidence is damaged; not touching this BMC; "
                      "check the original BMC directly")
        self.restore_fault = self.fault
        self._record("fault", self.fault)
        self._incident("ownership_invalid", self.fault)

    def _load(self):
        if not self.state_path or not self.state_path.exists():
            return
        try:
            saved = json.loads(self.state_path.read_text())
        except (OSError, ValueError):
            saved = None
        if not isinstance(saved, dict):
            # A power cut can leave the file empty or half written. The hub may still
            # have held the fans, but the pre-takeover mode is unknown: do not guess it.
            self.engaged = True
            self.release("the fan state file was damaged, so the hub may still have held the fans")
            return
        if saved.get("mode") in MODES:
            self.mode = saved["mode"]
        if saved.get("profile") in PROFILES:
            self.profile = saved["profile"]
        if saved.get("saved_mode") in SupermicroIpmiBackend.MODES:
            self.saved_mode = saved["saved_mode"]
        if saved.get("observed_mode") in SupermicroIpmiBackend.MODES:
            self.observed_mode = saved["observed_mode"]
            self.observed_mode_at = self._evidence_time(saved.get("observed_mode_at"))
        if saved.get("last_confirmed_mode") in SupermicroIpmiBackend.MODES:
            self.last_confirmed_mode = saved["last_confirmed_mode"]
            self.last_confirmed_at = self._evidence_time(saved.get("last_confirmed_at"))
            self.last_confirmed_owner = self._identity_record(saved.get("last_confirmed_owner"))
        if saved.get("restore_target") in SupermicroIpmiBackend.MODES:
            self.restore_target = saved["restore_target"]
            self.restore_requested_at = self._evidence_time(saved.get("restore_requested_at"))
            self.restore_confirmed_at = self._evidence_time(saved.get("restore_confirmed_at"))
        raw_owner = saved.get("owner")
        owner_invalid = "owner" in saved and not isinstance(raw_owner, dict)
        if isinstance(raw_owner, dict):
            self.owner = self._identity_record(raw_owner)
            if raw_owner and not self.owner:
                owner_invalid = True
        # A saved target outside today's bounds is dropped, not clamped.
        targets = saved.get("targets")
        if isinstance(targets, dict):
            for name, value in targets.items():
                if name in CLASS_NAMES and isinstance(value, int) and not isinstance(value, bool):
                    low, high = target_bounds(name)
                    if low <= value <= high:
                        self.targets[name] = value
        if saved.get("engaged"):
            self.engaged = True
            if self.restore_target is None and self.saved_mode in SupermicroIpmiBackend.MODES:
                # Legacy recovery records predate explicit restore evidence; the saved mode is
                # still the only mode hand-back may request.
                self.restore_target = self.saved_mode
            if owner_invalid:
                self._ownership_invalid()
            elif self.owner and not self._same_owner(self.owner, self._current_ownership()):
                self._ownership_mismatch()
            else:
                self.release("the sidecar restarted with the fans recorded under hub control")

    def _save(self):
        """Persist the controller state atomically; return False after reporting a failure."""
        if not self.state_path:
            return True
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.state_path.with_suffix(".tmp")
            record = {"mode": self.mode, "profile": self.profile,
                      "engaged": self.engaged, "saved_mode": self.saved_mode,
                      "targets": self.targets}
            owner = self._identity_record(self.owner) if self.engaged else None
            if owner:
                record["owner"] = owner
            elif not self.engaged or self.owner_evidence_invalid:
                # Missing owner evidence means a legacy record, while an explicit null means
                # the recovery evidence itself was damaged. Preserve that distinction.
                record["owner"] = None
            if self.observed_mode in SupermicroIpmiBackend.MODES:
                record["observed_mode"] = self.observed_mode
                record["observed_mode_at"] = self.observed_mode_at
            if self.last_confirmed_mode in SupermicroIpmiBackend.MODES:
                record["last_confirmed_mode"] = self.last_confirmed_mode
                record["last_confirmed_at"] = self.last_confirmed_at
                record["last_confirmed_owner"] = self._identity_record(self.last_confirmed_owner)
            if self.restore_target in SupermicroIpmiBackend.MODES:
                record["restore_target"] = self.restore_target
                record["restore_requested_at"] = self.restore_requested_at
                record["restore_confirmed_at"] = self.restore_confirmed_at
            with open(temporary, "w") as stream:
                stream.write(json.dumps(record))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.state_path)
            # The rename is only durable once the directory entry reaches the disk. Windows
            # cannot open a directory this way; the Linux deployment can and must sync it.
            if os.name != "nt":
                directory = os.open(self.state_path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
        except OSError as error:
            message = (f"Could not save the fan recovery state to {self.state_path} ({error}); "
                       "a restart may not know how to hand the fans back")
            if not (self.restore_pending and self.restore_fault):
                self.fault = message  # unresolved ownership is the more important visible fault
            self._record("fault", message)
            self._incident("state_save_failed", message)
            return False
        return True

    def _record(self, kind, text, zone=None, duty=None):
        self.decisions.appendleft({"at": int(self.wall()), "kind": kind, "zone": zone,
                                   "duty": duty, "text": text})

    def _incident(self, kind, text):
        """Something a tuning check must hear about: full speed at a limit or on a critical sensor,
        stale telemetry, a failed command or a failed recovery-state write."""
        self.incidents.append({"at": int(self.wall()), "kind": kind, "text": text})

    # --- mode changes ------------------------------------------------------

    def configure(self, mode=None, profile=None):
        """Change mode and/or profile. Raises FanError with a code for the API."""
        with self.lock:
            if mode is not None and mode not in MODES:
                raise FanError("invalid_mode")
            if profile is not None and profile not in PROFILES:
                raise FanError("invalid_profile")
            if mode == "auto" and not self.config.get("fan_control"):
                raise FanError("fan_control_disabled")
            if mode == "auto" and self.ownership_blocked:
                raise FanError("fan_ownership_uncertain",
                               "the fan ownership record does not match this sidecar target")
            if mode == "auto" and self.restore_pending:
                raise FanError("fan_restore_unconfirmed",
                               "the previous fan hand-back has not been confirmed by matching readback")
            if mode == "auto" and self.mode != "auto":
                self.check_control()
            if profile is not None and profile != self.profile:
                self.profile = profile
                self.policy_at = int(self.wall())
                self._record("setting", f"Profile set to {profile}")
            if mode is not None and mode != self.mode:
                previous = self.mode
                self.mode = mode
                self.policy_at = int(self.wall())
                if not self.restore_pending:
                    self.fault = None  # an unresolved restore fault survives until readback resolves it
                # A person chose this mode with the sensors as they are: one that has gone for
                # good (a drive that was pulled) no longer holds its zone at full speed.
                self.reading = {}
                if previous == "auto":
                    self.release("fan control was switched away from the hub")
                self._record("setting", {"bmc": "The BMC's own fan mode decides",
                                         "advise": "Advising only; nothing is written to the BMC",
                                         "auto": "The hub controls the fan zones"}[mode])
            self._save()
            return self.state()

    def set_policy(self, mode=None, profile=None, targets=None, clear_targets=False, admin=False):
        """Thermal policy: mode, profile and per-class base targets, checked as a whole first.

        `targets` maps a class to whole °C, or None to go back to the built-in
        target; `clear_targets` drops every override. A target above the built-in
        one loosens cooling and needs `admin`; none may go past its class limit
        less LIMIT_MARGIN. Raises FanError with a code for the API.
        """
        with self.lock:
            if mode is not None and mode not in MODES:
                raise FanError("invalid_mode")
            if profile is not None and profile not in PROFILES:
                raise FanError("invalid_profile")
            if targets is not None and not isinstance(targets, dict):
                raise FanError("invalid_targets")
            for name, value in (targets or {}).items():
                if name not in CLASS_NAMES:
                    raise FanError("invalid_targets")
                if value is None:
                    continue
                low, high = target_bounds(name)
                if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                    raise FanError("target_out_of_range")
                if value > class_defaults(name)[0] and not admin:
                    raise FanError("admin_required")
            if mode == "auto" and not admin:
                raise FanError("admin_required")
            if profile is not None and profile != self.profile and not admin:
                # Direction-dependent, like the target check above: a profile that raises every
                # target (its offset) or lowers the duty floor loosens cooling, so it is an
                # admin's decision; tightening stays available to an operator.
                current, requested = PROFILES[self.profile], PROFILES[profile]
                if requested["offset"] > current["offset"] or requested["floor"] < current["floor"]:
                    raise FanError("admin_required")
            if mode is not None or profile is not None:
                self.configure(mode=mode, profile=profile)
            changed = {}
            if clear_targets:
                changed = {name: None for name in self.targets}
                self.targets = {}
            for name, value in (targets or {}).items():
                if value is None:
                    if self.targets.pop(name, None) is not None:
                        changed[name] = None
                elif self.targets.get(name) != value:
                    self.targets[name] = value
                    changed[name] = value
            if changed:
                self.policy_at = int(self.wall())
            for name, value in sorted(changed.items()):
                label = name.upper() if name in ("cpu", "vrm", "pch") else name.capitalize()
                self._record("setting", f"{label} target set to {value} °C" if value is not None
                             else f"{label} target back to its default {class_defaults(name)[0]} °C")
            self._save()
            return self.policy()

    def policy(self):
        """The thermal policy: mode, profile and each class's targets and limits."""
        with self.lock:
            offset = PROFILES[self.profile]["offset"]
            classes = []
            for name in CLASS_NAMES:
                default_target, limit = class_defaults(name)
                low, high = target_bounds(name)
                base = self.targets.get(name, default_target)
                classes.append({"class": name, "default_target": default_target, "target": base,
                                "overridden": name in self.targets,
                                "effective_target": thresholds({}, name, offset, self.targets)[0],
                                "limit": limit, "min_target": low, "max_target": high})
            return {"mode": self.mode, "profile": self.profile, "modes": list(MODES),
                    "profiles": {name: dict(values) for name, values in PROFILES.items()},
                    "control_enabled": bool(self.config.get("fan_control")),
                    "min_duty": max(self.config.get("fan_min_duty", 20), PROFILES[self.profile]["floor"]),
                    "fan_min_duty": self.config.get("fan_min_duty", 20),
                    "zones": [{"zone": zone.zone, "classes": list(zone.classes)} for zone in self.zones],
                    "classes": classes, "targets": dict(self.targets), "policy_at": self.policy_at,
                    "safety": {"full_speed_at_limit": True, "full_speed_on_critical": True,
                               "no_sensor_full_speed": True, "stale_polls_before_hand_back": STALE_TICKS,
                               "limit_margin": LIMIT_MARGIN}}

    def check_control(self):
        """Refuse auto mode where ownership cannot be evidenced: a BMC whose driver has no fan
        commands or no mode readback, one detection could not identify, or one that already
        refused a duty write."""
        check = getattr(self.backend, "check_control", None)
        if not callable(check):
            return
        try:
            check()
        except FanError as error:
            self._record("fault", f"Auto mode refused: {error}")
            raise FanError("fan_duty_unsupported", str(error)) from error

    def engage(self):
        if self.restore_pending:
            raise FanError("fan_restore_unconfirmed",
                           "the previous fan hand-back has not been confirmed by matching readback")
        if self.engaged:
            return
        self.saved_mode = self._read_mode()
        owner = self._current_ownership()
        self.engaged = True
        self.owner = owner
        self._forget_writes()
        # A new takeover supersedes any older completed hand-back evidence. The initial
        # mode read above is an observation, not confirmation of a requested write.
        self.restore_target = None
        self.restore_requested_at = None
        self.restore_confirmed_at = None
        # The state file is the ownership record. Write the intent before touching the BMC:
        # a crash after this point can always be handed back, while a crash before the mode
        # write only causes a harmless extra hand-back. A full reading is evidence, not
        # something to rewrite: hub-owned full mode has an ownership record that hands it
        # back first; otherwise full was the operator's own setting and is restored as such.
        if not self._save():
            self.engaged = False
            self.owner = None
            raise FanError(STATE_SAVE_FAILED)
        self.backend.set_mode("full")
        try:
            confirmed = self._read_mode()
        except FanError as error:
            raise FanError(f"the fan takeover could not be confirmed ({error})") from error
        if confirmed != "full":
            raise FanError(f"the fan takeover could not be confirmed (the BMC reads {confirmed}, not full)")
        self._confirm_mode("full", owner)
        self.restore_pending = False
        if self.fault == self.stale_fault:
            self.fault = None  # the hub has the fans again; the incident log keeps the outage
        self.stale_fault = None
        # The first save protected recovery intent before the write. This second one records
        # the evidence that the write was confirmed, so an interrupted process does not restart
        # with only the older pre-takeover observation. The hand-back record remains the safe
        # part even if this evidence update cannot be written.
        self._save()
        self._record("engage", f"Took over the fans (BMC mode was {self.saved_mode})")

    def release(self, reason):
        """Hand the fans back to the BMC's saved mode, only when readback confirms it."""
        with self.lock:
            if not self.engaged:
                return True
            if self.ownership_blocked:
                if not self.fault:
                    self._ownership_mismatch()
                return False
            self.restore_pending = True
            target = self.saved_mode
            if target in SupermicroIpmiBackend.MODES:
                self.restore_target = target
                self.restore_requested_at = int(self.wall())
            else:
                self.restore_target = None
                self.restore_requested_at = None
            self.restore_confirmed_at = None
            if target not in SupermicroIpmiBackend.MODES:
                # Damaged or partial recovery evidence is not permission to guess. In particular,
                # never rewrite an operator's deliberate full mode to a lower automatic mode.
                self.fault = ("The original BMC fan mode is unknown or was not recorded; not guessing "
                              "a lower mode; check the BMC directly")
                self.restore_fault = self.fault
                self._record("fault", self.fault)
                self._incident("restore_unresolved", self.fault)
                return False
            try:
                supports = getattr(self.backend, "supports_mode", None)
                if callable(supports) and not supports(target):
                    raise FanError(f"the BMC does not support {target} mode")
                self.backend.set_mode(target)
            except FanError as error:
                self.fault = f"Could not hand the fans back to the BMC ({error}); check it directly"
                self.restore_fault = self.fault
                self._record("fault", self.fault)
                self._incident("hand_back_failed", self.fault)
                return False
            try:
                confirmed = self._read_mode()
            except FanError:
                self.fault = "The fan hand-back could not be confirmed; check the BMC directly"
                self.restore_fault = self.fault
                self._record("fault", self.fault)
                self._incident("hand_back_unconfirmed", self.fault)
                return False
            if confirmed != target:
                self.fault = (f"The fan hand-back could not be confirmed (the BMC reads {confirmed}, "
                              f"not {target}); check the BMC directly")
                self.restore_fault = self.fault
                self._record("fault", self.fault)
                self._incident("hand_back_unconfirmed", self.fault)
                return False
            confirmation_owner = self._identity_record(self.owner) or self._target_reference()
            self._confirm_mode(target, confirmation_owner)
            self.restore_confirmed_at = self.observed_mode_at
            self.engaged = False
            self.owner = None
            self.restore_pending = False
            if self.restore_fault and self.fault == self.restore_fault:
                self.fault = None      # the decision/incident log keeps the earlier failure
            self.restore_fault = None
            self._forget_writes()
            self._save()
            self._record("release", f"Handed the fans back to the BMC ({target} mode): {reason}")
            return True

    def shutdown(self, reason):
        """Hand the fans back for good: a step that arrives later cannot take them again."""
        with self.lock:
            self.stopped = True
            return self.release(reason)

    def _forget_writes(self):
        self.written = {}
        for zone in self.zones:
            zone.written = None

    # --- one control step --------------------------------------------------

    def tick(self, snapshot):
        """Run one step with the sidecar's current snapshot."""
        with self.lock:
            now = self.clock()
            dt = 0 if self.last_tick is None else min(max(now - self.last_tick, 0), 30)
            self.last_tick = now
            if not snapshot.get("reachable") or snapshot.get("stale"):
                self.sample_fresh = False
                self.stale_ticks += 1
                if self.engaged and self.stale_ticks >= STALE_TICKS and \
                        self.release("BMC telemetry is stale"):
                    message = "Telemetry went stale, so the BMC has the fans again"
                    # Over another fault (a failed state save, say), this one must not clear it later.
                    self.stale_fault = message if self.fault is None else None
                    self.fault = message
                    self._incident("stale", self.fault)
                return
            self.stale_ticks = 0
            self.sample_fresh = True
            self.observed_at = snapshot.get("observed_at")
            sensors = [item for item in snapshot.get("sensors") or [] if isinstance(item, dict)]
            self._dropped(snapshot.get("sensors_dropped") or 0)
            self._watch_fans(sensors, now)
            override = self._override(sensors)
            if override and override != self.override:
                self._incident("critical", f"Every zone at 100 %: {override}")
            self.override = override
            stopped = self._stopped_reading(sensors, snapshot.get("power"))
            floor = max(self.config.get("fan_min_duty", 20), PROFILES[self.profile]["floor"])
            offset = PROFILES[self.profile]["offset"]
            for zone in self.zones:
                self._step_zone(zone, sensors, dt, floor, offset, stopped)
            if self.mode == "auto" and self.config.get("fan_control") and not self.stopped:
                self._apply()
            elif self.engaged:
                self.release("the BMC sidecar is stopping" if self.stopped else "fan control is not in auto mode")
            self._sample(sensors, floor, offset)

    def _dropped(self, count):
        if count and count != self.sensors_dropped:
            text = self._dropped_text(count)
            print(f"kvm-bmc: {text}", file=sys.stderr)
            self._record("fault", text)
        self.sensors_dropped = count

    @staticmethod
    def _dropped_text(count):
        return (f"{count} BMC sensor(s) were not read, past the {MAX_CONTROL_SENSORS}-sensor bound: "
                "fan control does not see them")

    def _sample(self, sensors, floor, offset):
        """Add one point to the tuning history, at most every history_interval seconds."""
        wall = self.wall()
        if self.history_at is not None and wall - self.history_at < self.history_interval:
            return
        self.history_at = wall
        classes = {}
        for sensor in sensors:
            if not is_temperature(sensor) or not numeric(sensor.get("value")):
                continue
            sensor_class = classify(sensor)
            target, limit = thresholds(sensor, sensor_class, offset, self.targets)
            value = float(sensor["value"])
            pressure = (value - target) / (limit - target)
            known = classes.get(sensor_class)
            if known is None or pressure > known["pressure"]:
                classes[sensor_class] = {"value": round(value, 1), "target": target, "limit": limit,
                                         "pressure": round(pressure, 3),
                                         "sensor": sensor.get("name") or sensor.get("id")}
        rpm = {}
        for sensor in sensors:
            if is_fan(sensor) and numeric(sensor.get("value")) and \
                    str(sensor.get("unit") or "").lower() == "rpm":
                zone = fan_zone(sensor.get("name") or sensor.get("id"))
                if zone is not None:
                    rpm.setdefault(zone, []).append(float(sensor["value"]))
        numbers = [zone.zone for zone in self.zones]
        zones = []
        for zone in self.zones:
            # Fans named for a zone the configuration lacks (a Dell's) count towards the first one.
            speeds = rpm.get(zone.zone, []) + (
                [value for key, values in rpm.items() if key not in numbers for value in values]
                if zone.zone == numbers[0] else [])
            hottest = getattr(zone, "hottest", None)
            zones.append({"zone": zone.zone, "duty": zone.duty, "written": zone.written,
                          "rpm": round(sum(speeds) / len(speeds)) if speeds else None,
                          "driver": hottest["class"] if hottest else None,
                          "at_limit": bool(getattr(zone, "at_limit", None))})
        self.history.append({"t": int(wall), "mode": self.mode, "profile": self.profile,
                             "engaged": self.engaged, "floor": floor, "override": bool(self.override),
                             "zones": zones, "classes": classes})

    def tuning_data(self):
        """A consistent copy of what tuning.py reads: history, incidents and policy."""
        with self.lock:
            return {"samples": list(self.history), "incidents": list(self.incidents),
                    "policy": self.policy(), "interval_s": self.history_interval,
                    "fault": self.fault, "engaged": self.engaged}

    def _override(self, sensors):
        for sensor in sensors:
            name = sensor.get("name") or sensor.get("id") or "a sensor"
            if is_critical(sensor):
                if is_fan(sensor):
                    return f"{name} reports a critical state (failed or stalled fan)"
                if is_temperature(sensor):
                    return f"{name} reports a critical temperature"
        return None

    def _stopped_reading(self, sensors, power):
        """Temperature sensors that were reading and no longer are: [(name, sensor class)].

        With the server off most of them rightly read nothing, so nothing counts as stopped then,
        and what reads after the next power-on starts the list afresh. An unknown power state is
        treated as on: guessing "off" would be guessing low.
        """
        if isinstance(power, dict) and power.get("state") == "off":
            self.reading = {}
            return []
        now = {}
        for sensor in sensors:
            if is_temperature(sensor) and numeric(sensor.get("value")):
                key = tuple(item if isinstance(item, str) else None for item in (sensor.get("id"), sensor.get("name")))
                if key != (None, None):
                    now[key] = classify(sensor)
        stopped = [(name or sensor_id, sensor_class)
                   for (sensor_id, name), sensor_class in self.reading.items() if (sensor_id, name) not in now]
        for key, sensor_class in now.items():
            if key in self.reading or len(self.reading) < MAX_TRACKED:
                self.reading[key] = sensor_class
        return stopped

    def _step_zone(self, zone, sensors, dt, floor, offset, stopped=()):
        hottest = None
        pressure = -1.0
        at_limit = None
        for sensor in sensors:
            if not is_temperature(sensor) or not numeric(sensor.get("value")):
                continue
            sensor_class = classify(sensor)
            if sensor_class not in zone.classes:
                continue
            target, limit = thresholds(sensor, sensor_class, offset, self.targets)
            value = float(sensor["value"])
            this = max(-1.0, (value - target) / (limit - target))
            if value >= limit and at_limit is None:
                at_limit = (sensor, value, limit)
            if hottest is None or this > pressure:
                pressure = this
                hottest = {"id": sensor.get("id"), "name": sensor.get("name") or sensor.get("id"),
                           "value": value, "target": target, "limit": limit, "class": sensor_class}
        previous = zone.duty
        if zone.integral is None:
            zone.integral = float(floor)
        if hottest is None:
            # Nothing in this zone is readable: do not guess low.
            duty, reason = 100, "no readable temperature sensor for this zone"
        elif self.override or at_limit:
            duty = 100
            reason = self.override or (f"{at_limit[0].get('name') or at_limit[0].get('id')} is at "
                                       f"{at_limit[1]:g} °C, at or over its {at_limit[2]:g} °C limit")
            zone.integral = max(zone.integral, 70.0)  # come down gradually afterwards
        elif any(sensor_class in zone.classes for _, sensor_class in stopped):
            # A sensor this zone was steered by has gone blind with the server on. What it
            # watched may be the hottest part now: do not guess low from the sensors left.
            names = [name for name, sensor_class in stopped if sensor_class in zone.classes]
            duty = 100
            reason = (f"{names[0]} has stopped reading"
                      + (f" (and {len(names) - 1} more)" if len(names) > 1 else ""))
            zone.integral = max(zone.integral, 70.0)
        else:
            zone.integral = min(100.0, max(float(floor), zone.integral + KI * pressure * dt))
            wanted = zone.integral + KP * max(pressure, -0.5)
            wanted = min(100.0, max(float(floor), wanted))
            limited = None
            if previous is not None:
                if wanted < previous - MAX_STEP:
                    limited = "easing down"
                elif wanted > previous + MAX_STEP:
                    limited = "ramping up"
                wanted = min(previous + MAX_STEP, max(previous - MAX_STEP, wanted))
            duty = int(round(wanted))
            gap = round(hottest["value"] - hottest["target"], 1)
            reason = (f"{hottest['name']} {hottest['value']:g} °C is "
                      + (f"{gap:g} °C over" if gap > 0 else f"{-gap:g} °C under" if gap < 0 else "at")
                      + f" its {hottest['target']:g} °C target" + (f"; {limited}" if limited else ""))
        limited_at = None if self.override or hottest is None or not at_limit else \
            (at_limit[0].get("name") or at_limit[0].get("id"))
        if limited_at and limited_at != getattr(zone, "at_limit", None):
            self._incident("at_limit", f"{zone.label} at 100 %: {reason}")
        zone.at_limit = limited_at
        zone.duty = duty
        zone.hottest = hottest
        zone.pressure = round(pressure, 3) if hottest else None
        zone.reason = reason
        if previous is not None and abs(duty - previous) >= MIN_CHANGE and self.mode != "bmc":
            verb = "Set" if self.mode == "auto" and self.config.get("fan_control") else "Would set"
            self._record("duty", f"{verb} {zone.label.lower()} to {duty} %: {reason}", zone.zone, duty)

    def _board_zones(self):
        zones = getattr(self.backend, "zones", None)
        return tuple(zones()) if callable(zones) else ()

    def _apply(self):
        if self.ownership_blocked:
            # A recovered record names another BMC. Neither its hand-back nor a fresh takeover
            # may touch the replacement; the constructor's fault explains the unresolved state.
            return
        if self.restore_pending:
            # Resolve the earlier hand-back first. Duty writes before this readback would act on
            # uncertain ownership, and re-saving the current mode could turn a failed restoration
            # into the new "original" mode.
            self.release("the previous fan hand-back is unconfirmed")
            return
        try:
            self.engage()
            board = self._board_zones()
            wanted = {}
            for zone in self.zones:
                if zone.duty is None:
                    continue
                # A zone the board does not have rides on its first zone, at the higher duty,
                # so a one-zone board still cools whatever FAN_ZONES assigned to zone 1.
                target = zone.zone if not board or zone.zone in board else board[0]
                if target != zone.zone and zone.zone not in self.folded:
                    self.folded.add(zone.zone)
                    self._record("setting", f"This board has no fan zone {zone.zone}; "
                                            f"its sensors now steer zone {target}")
                wanted[target] = max(wanted.get(target, 0), zone.duty)
                zone.target = target
            for target, duty in wanted.items():
                written = self.written.get(target)
                if written is None or abs(duty - written) >= MIN_CHANGE or (duty == 100 and written != 100):
                    self.backend.set_duty(target, duty)
                    self.written[target] = duty
            for zone in self.zones:
                zone.written = self.written.get(getattr(zone, "target", zone.zone))
        except FanError as error:
            self.mode = "advise"
            self.policy_at = int(self.wall())
            handed_back = self.release("a fan command failed")
            state_save_failed = str(error) == STATE_SAVE_FAILED
            if state_save_failed:
                # _save() has already logged the OS error; do not misreport it as a BMC command.
                self.fault = "The fan recovery state could not be saved; switched to advise mode"
            else:
                self.fault = f"A fan command failed ({error}); switched to advise mode" + \
                    ("" if handed_back else ", but the fans could not be handed back; check the BMC directly")
            if not handed_back and self.restore_fault:
                self.restore_fault = self.fault  # the combined message is now the visible restore fault
            self._record("fault", self.fault)
            if not state_save_failed:
                self._incident("command_failed", self.fault)
            self._save()

    # --- fan oscillation -----------------------------------------------------

    def _watch_fans(self, sensors, now):
        for sensor in sensors:
            if not is_fan(sensor) or not isinstance(sensor.get("id"), str):
                continue
            samples = self.fan_samples.setdefault(sensor["id"], deque(maxlen=400))
            value = sensor.get("value") if numeric(sensor.get("value")) else None
            samples.append((now, value, sensor.get("status"), sensor.get("name") or sensor["id"]))
            while samples and now - samples[0][0] > self.FAN_WINDOW_S:
                samples.popleft()

    def fan_warnings(self):
        """Fans whose speed keeps jumping between low and full.

        Low-speed fans (Noctua and similar) can fall under a Supermicro BMC's
        default lower thresholds; the BMC then treats them as failed, runs
        everything at full speed, they recover, and the cycle repeats.
        """
        warnings = []
        for fan_id, samples in self.fan_samples.items():
            values = [(value, status) for _, value, status, _ in samples]
            swings = 0
            for (before, before_status), (after, after_status) in zip(values, values[1:]):
                if before_status != after_status and \
                        (before_status in CRITICAL_STATUSES or after_status in CRITICAL_STATUSES):
                    swings += 1
                elif before is not None and after is not None:
                    low, high = sorted((before, after))
                    if high - low >= 400 and high >= 1.8 * max(low, 1):
                        swings += 1
            if swings >= 4:
                readings = [value for value, _ in values if value is not None]
                name = samples[-1][3]
                low = min(readings) if readings else None
                warnings.append({
                    "fan": fan_id, "name": name, "swings": swings,
                    "low": low, "high": max(readings) if readings else None,
                    "text": (f"{name} jumped between low and full speed {swings} times in the last "
                             f"{self.FAN_WINDOW_S // 60} minutes. The BMC is probably treating its low speed as a "
                             f"failure; lower that fan's thresholds below its slowest normal speed."),
                    "command": f"ipmitool -I lanplus -H <bmc> -U <user> -E sensor thresh {shlex.quote(name)} "
                               "lower 100 200 300",
                })
        return warnings

    # --- reporting -------------------------------------------------------------

    def state(self):
        with self.lock:
            zones = []
            for zone in self.zones:
                zones.append({
                    "zone": zone.zone, "label": zone.label, "classes": list(zone.classes),
                    "duty": zone.duty, "written": zone.written,
                    "pressure": getattr(zone, "pressure", None),
                    "hottest": getattr(zone, "hottest", None),
                    "reason": getattr(zone, "reason", None),
                })
            duties = [zone["duty"] for zone in zones if zone["duty"] is not None]
            # Fan power rises roughly with the cube of speed.
            power = round(100 * sum((duty / 100) ** 3 for duty in duties) / len(duties)) if duties else None
            controller_owner, suppression = self._control_view()
            confirmed_current = bool(self.last_confirmed_mode) and self._target_matches(self.last_confirmed_owner)
            closed_loop = (controller_owner == "hub" and self.mode == "auto" and
                           bool(self.config.get("fan_control")) and self.sample_fresh)
            describe = getattr(self.backend, "describe", None)
            driver = describe() if callable(describe) else None
            owner = self._identity_record(self.owner)
            confirmed_owner = self._identity_record(self.last_confirmed_owner)
            return {
                "mode": self.mode, "profile": self.profile, "profiles": list(PROFILES),
                "control_enabled": bool(self.config.get("fan_control")),
                "backend": getattr(self.backend, "name", None), "driver": driver,
                "engaged": self.engaged, "bmc_mode": self.saved_mode if self.engaged else None,
                "fault": self.fault, "override": self.override, "observed_at": self.observed_at,
                "sample_fresh": self.sample_fresh,
                "min_duty": max(self.config.get("fan_min_duty", 20), PROFILES[self.profile]["floor"]),
                "zones": zones, "fan_power_pct": power,
                "warnings": self.fan_warnings() + ([{"text": self._dropped_text(self.sensors_dropped)}]
                                                   if self.sensors_dropped else []),
                "decisions": list(self.decisions)[:20],
                # Ownership and restoration evidence. A duty number in zones[].written is only
                # the last command sent; these fields say whether mode readback supports the
                # conclusion that the closed loop (or a completed hand-back) is in control.
                "controller_owner": controller_owner,
                "closed_loop_active": closed_loop,
                "control_suppressed": suppression is not None,
                "control_suppressed_reason": suppression,
                "owner": owner,
                "owner_matches_target": self._target_matches(owner) if owner else None,
                "ownership_blocked": self.ownership_blocked,
                "target_identity": self._identity_record(self._target_reference()),
                "target_identity_at": self.target_owner_at,
                "restore_pending": self.restore_pending,
                "restore_target": self.restore_target,
                "restore_requested_at": self.restore_requested_at,
                "restore_confirmed_at": self.restore_confirmed_at,
                "observed_mode": self.observed_mode,
                "observed_mode_at": self.observed_mode_at,
                "last_confirmed_mode": self.last_confirmed_mode,
                "last_confirmed_at": self.last_confirmed_at,
                "last_confirmed_owner": confirmed_owner,
                "last_confirmed_current": confirmed_current if self.last_confirmed_mode else None,
            }


def restore_from_state(config):
    """Attempt the recorded hand-back if the state file says the hub still has the fans."""
    path = Path(config.get("fan_state_path") or "")
    if not path.is_file():
        return 0
    try:
        saved = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        print(f"fans: cannot read {path} ({error}); fan recovery is unresolved", file=sys.stderr)
        saved = None
    if isinstance(saved, dict) and not saved.get("engaged"):
        return 0
    controller = FanController(config)  # loading an engaged or damaged state releases it
    if controller.fault:
        print(f"fans: {controller.fault}", file=sys.stderr)
        return 1
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", default="/etc/kvm/bmc.conf")
    parser.add_argument("--restore", action="store_true",
                        help="hand fan control back to the BMC if the hub still holds it")
    args = parser.parse_args(argv)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from probe import ProbeError, read_config
    try:
        config = read_config(args.config)
    except (ProbeError, FanError) as error:
        print(f"fans: {error}", file=sys.stderr)
        return 2
    if not config.get("enabled"):
        return 0
    if args.restore:
        return restore_from_state(config)
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
