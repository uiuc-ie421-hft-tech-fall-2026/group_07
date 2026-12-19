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
hub. Any of these hands control back to the saved BMC mode: leaving auto,
stale telemetry, a failed write, the sidecar stopping, and (from the state
file) the sidecar starting after a crash.
A sensor at its limit, a critical sensor or a failed fan sends every zone to
100 % before anything else is considered. So does, for its own zones, a
temperature sensor that stops reading while the server is on. Auto mode is
refused up front where the board's duty write is unknown or has been refused
(fan_duty_unsupported).

The controller also keeps a bounded history (six hours, one sample per 30 s) of
every zone and sensor class, and a list of incidents, which tuning.py reads to
suggest thermal-policy changes for an admin to approve.

`python3 fans.py --restore` hands control back from the state file; systemd
runs it after kvm-bmc stops, however it stopped.
"""

import argparse
from collections import deque
import json
import math
import os
from pathlib import Path
import re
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
MAX_TRACKED = 256   # temperature sensors remembered as reading (the sidecar reports at most 64)

TEMP_UNITS = {"cel", "c", "°c", "degrees c", "celsius"}
# Redfish health "Critical" is normalised to "crit" by the probe; IPMI sensors (ipmi_client.py) keep
# kvm-mcp's words, "critical" and "non-recoverable".
CRITICAL_STATUSES = ("crit", "critical", "non-recoverable")

# Tuning history: one sample of every zone and sensor class this often, this many kept (6 h).
HISTORY_INTERVAL_S = 30
HISTORY_POINTS = 720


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
        return "standard"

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
        return driver

    def check_control(self):
        """Raise FanError unless this BMC is known to take both fan mode and duty writes: detection must
        have found a driver with fan commands, and the BMC must not have refused a duty write already
        (the X9 test board's firmware answers 0x82)."""
        driver = self.driver()
        caps = driver.capabilities()
        if not (caps.get("fan_mode") and caps.get("fan_duty")):
            note = getattr(driver, "capability_notes", lambda: {})().get("fan_duty")
            raise FanError(note or f"the {driver.family} driver cannot set the fan duty")

    def _call(self, function):
        _, ipmi, _ = _mcp()
        try:
            return function(self.driver())
        except ipmi.IpmiError as error:
            raise FanError(str(error)) from error

    def read_mode(self):
        mode = self._call(lambda driver: driver.fan_mode().get("mode"))
        # Dell's iDRAC cannot report its mode; an unknown mode hands back to automatic control.
        return mode if mode in ("standard", "full", "optimal", "pue", "heavy_io") else "standard"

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
        self.fault = None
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
    def _load(self):
        if not self.state_path or not self.state_path.exists():
            return
        try:
            saved = json.loads(self.state_path.read_text())
        except (OSError, ValueError):
            saved = None
        if not isinstance(saved, dict):
            # A power cut can leave the file empty or half written. The hub may still
            # have held the fans, so hand them back rather than trust nothing changed.
            self.engaged = True
            self.release("the fan state file was damaged, so the hub may still have held the fans")
            return
        if saved.get("mode") in MODES:
            self.mode = saved["mode"]
        if saved.get("profile") in PROFILES:
            self.profile = saved["profile"]
        if saved.get("saved_mode") in SupermicroIpmiBackend.MODES:
            self.saved_mode = saved["saved_mode"]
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
            self.release("the sidecar restarted with the fans recorded under hub control")

    def _save(self):
        """Persist the controller state atomically; return False after reporting a failure."""
        if not self.state_path:
            return True
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.state_path.with_suffix(".tmp")
            with open(temporary, "w") as stream:
                stream.write(json.dumps({"mode": self.mode, "profile": self.profile,
                                         "engaged": self.engaged, "saved_mode": self.saved_mode,
                                         "targets": self.targets}))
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
            self.fault = (f"Could not save the fan recovery state to {self.state_path} ({error}); "
                          "a restart may not know how to hand the fans back")
            self._record("fault", self.fault)
            self._incident("state_save_failed", self.fault)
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
                self.fault = None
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
        """Refuse auto mode where the duty write is unknown or refused: a BMC whose driver has no fan
        commands, one detection could not identify, or one that already refused a duty write."""
        check = getattr(self.backend, "check_control", None)
        if not callable(check):
            return
        try:
            check()
        except FanError as error:
            self._record("fault", f"Auto mode refused: {error}")
            raise FanError("fan_duty_unsupported", str(error)) from error

    def engage(self):
        if self.engaged:
            return
        self.saved_mode = self.backend.read_mode()
        self.engaged = True
        self._forget_writes()
        # The state file is the ownership record. Write the intent before touching the BMC:
        # a crash after this point can always be handed back, while a crash before the mode
        # write only causes a harmless extra hand-back. A full reading is evidence, not
        # something to rewrite: hub-owned full mode has an ownership record that hands it
        # back first; otherwise full was the operator's own setting and is restored as such.
        if not self._save():
            self.engaged = False
            raise FanError(STATE_SAVE_FAILED)
        self.backend.set_mode("full")
        self._record("engage", f"Took over the fans (BMC mode was {self.saved_mode})")

    def release(self, reason):
        """Hand the fans back to the BMC's saved mode. Safe to call at any time."""
        with self.lock:
            if not self.engaged:
                return True
            target = self.saved_mode or "standard"
            try:
                self.backend.set_mode(target)
            except FanError:
                self.fault = "Could not hand the fans back to the BMC; check it directly"
                self._record("fault", self.fault)
                self._incident("hand_back_failed", self.fault)
                return False
            self.engaged = False
            self._forget_writes()
            self._save()
            self._record("release", f"Handed the fans back to the BMC ({target} mode): {reason}")
            return True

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
                self.stale_ticks += 1
                if self.engaged and self.stale_ticks >= STALE_TICKS and \
                        self.release("BMC telemetry is stale"):
                    self.fault = "Telemetry went stale, so the BMC has the fans again"
                    self._incident("stale", self.fault)
                return
            self.stale_ticks = 0
            self.observed_at = snapshot.get("observed_at")
            sensors = [item for item in snapshot.get("sensors") or [] if isinstance(item, dict)]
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
            if self.mode == "auto" and self.config.get("fan_control"):
                self._apply()
            elif self.engaged:
                self.release("fan control is not in auto mode")
            self._sample(sensors, floor, offset)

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
        try:
            self.engage()
            board = self._board_zones()
            wanted = {}
            for zone in self.zones:
                if zone.duty is None:
                    continue
                # A zone the board does not have rides on its first zone, at the higher duty,
                # so a one-zone board (Dell) still cools whatever FAN_ZONES assigned to zone 1.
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
                    "command": f"ipmitool -I lanplus -H <bmc> -U <user> -E sensor thresh {name} lower 100 200 300",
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
            return {
                "mode": self.mode, "profile": self.profile, "profiles": list(PROFILES),
                "control_enabled": bool(self.config.get("fan_control")),
                "backend": getattr(self.backend, "name", None),
                "engaged": self.engaged, "bmc_mode": self.saved_mode if self.engaged else None,
                "fault": self.fault, "override": self.override, "observed_at": self.observed_at,
                "min_duty": max(self.config.get("fan_min_duty", 20), PROFILES[self.profile]["floor"]),
                "zones": zones, "fan_power_pct": power,
                "warnings": self.fan_warnings(),
                "decisions": list(self.decisions)[:20],
            }


def restore_from_state(config):
    """Hand the fans back if the state file says the hub still has them."""
    path = Path(config.get("fan_state_path") or "")
    if not path.is_file():
        return 0
    try:
        saved = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        print(f"fans: cannot read {path} ({error}); handing the fans back to the BMC", file=sys.stderr)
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
