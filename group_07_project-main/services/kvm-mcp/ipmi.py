"""IPMI-over-LAN access to a BMC through ipmitool, plus the generic driver.

ipmitool is the transport because it is packaged for every hub OS, speaks both
IPMI 1.5 (`-I lan`) and 2.0/RMCP+ (`-I lanplus`), and has years of quirk
handling for old BMCs. The password reaches it through the environment (`-E`),
never argv, so it does not show up in `ps`.
"""

import os
import re
import subprocess
import threading
import time


class IpmiError(Exception):
    """A BMC operation failed. `kind` is a short machine-readable reason."""

    def __init__(self, message, kind="failed", detail=""):
        super().__init__(message)
        self.kind = kind
        self.detail = detail


def default_runner(argv, env, timeout, stdin=None):
    try:
        return subprocess.run(argv, env=env, input=stdin, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as error:
        raise IpmiError("ipmitool is not installed on the hub (apt install ipmitool)", "no_ipmitool") from error
    except subprocess.TimeoutExpired as error:
        raise IpmiError("the BMC did not answer in time", "timeout") from error


# stderr text -> (kind, explanation). First match wins.
STDERR_KINDS = (
    (r"RAKP 2 message indicates an error : unauthorized name|RAKP 2 HMAC is invalid|"
     r"Activate Session error:.*(?:Invalid user|password)|Authentication type .* not supported|"
     r"Invalid user name|Unable to establish LAN session\s*$",
     "auth", "the BMC rejected the user name or password"),
    (r"Insufficient privilege|privilege level", "privilege", "the BMC user lacks the privilege for this"),
    (r"Unable to establish IPMI v2 / RMCP\+ session|no matching cipher suite|Invalid Cipher|"
     r"RAKP 4 message has invalid integrity check|Unsupported cipher",
     "session", "could not open an RMCP+ session (IPMI 2.0 or cipher suite not accepted)"),
    (r"Get Auth Capabilities error|No response from remote controller|Unable to establish LAN session|"
     r"Error: Unable to establish",
     "unreachable", "no IPMI answer from the BMC"),
    (r"SOL payload already active", "busy", "another serial-over-LAN session is already active"),
    (r"Invalid command|Unknown \(0xc1\)|Command not supported|rsp=0xc1", "unsupported",
     "the BMC does not support this command"),
    (r"Invalid data field|rsp=0xcc", "invalid", "the BMC rejected the command's data"),
    (r"Node busy|rsp=0xc0", "busy", "the BMC is busy; try again"),
)


def classify_stderr(text):
    for pattern, kind, explanation in STDERR_KINDS:
        if re.search(pattern, text or "", re.IGNORECASE | re.MULTILINE):
            return kind, explanation
    return "failed", "the BMC command failed"


class Ipmitool:
    """Runs ipmitool against one target, one command at a time.

    Old BMCs (the X9's WPCM450 especially) misbehave with parallel sessions,
    so commands to one target are serialised by a lock.
    """

    def __init__(self, target, runner=None, binary=None, default_cipher=None):
        self.target = target
        self.runner = runner or default_runner
        self.binary = binary or os.environ.get("KVM_IPMITOOL", "ipmitool")
        self.default_cipher = default_cipher
        self.lock = threading.Lock()
        self.interface = None if target.get("interface", "auto") == "auto" else target["interface"]

    def _argv(self, interface, arguments):
        argv = [self.binary, "-I", interface, "-H", self.target["host"], "-p", str(self.target.get("ipmi_port", 623)),
                "-U", self.target.get("user", ""), "-E", "-N", "3", "-R", "2"]
        if interface == "lanplus":
            cipher = self.target.get("cipher_suite")
            if cipher is None:
                cipher = self.default_cipher
            if cipher is not None:
                argv += ["-C", str(cipher)]
        if self.target.get("privilege"):
            argv += ["-L", self.target["privilege"]]
        return argv + [str(argument) for argument in arguments]

    def _env(self):
        return {"PATH": os.environ.get("PATH", "/usr/sbin:/usr/bin:/sbin:/bin"), "IPMI_PASSWORD": self.target.get("password", ""),
                "LC_ALL": "C"}

    def argv(self, *arguments):
        """The command line for `arguments`, for callers that run ipmitool themselves (SOL)."""
        return self._argv(self.interface or "lanplus", arguments), self._env()

    def run(self, *arguments, timeout=30, stdin=None):
        """Run one ipmitool command and return its stdout. Raises IpmiError."""
        with self.lock:
            interfaces = [self.interface] if self.interface else ["lanplus", "lan"]
            last = None
            for interface in interfaces:
                result = self.runner(self._argv(interface, arguments), self._env(), timeout, stdin)
                if result.returncode == 0:
                    if self.interface is None:
                        self.interface = interface
                    return result.stdout
                kind, explanation = classify_stderr(result.stderr)
                last = IpmiError(explanation, kind, (result.stderr or "").strip()[-400:])
                # Only a failure to open a session is worth retrying over IPMI 1.5.
                if kind not in ("session", "unreachable"):
                    break
            raise last

    def raw(self, netfn, command, *data, timeout=15):
        """Send a raw request; returns the response data bytes."""
        arguments = ["raw", f"0x{netfn:02x}", f"0x{command:02x}", *[f"0x{byte:02x}" for byte in data]]
        return parse_raw(self.run(*arguments, timeout=timeout))


# --- output parsers ----------------------------------------------------------

def parse_raw(text):
    return [int(token, 16) for token in (text or "").split() if re.fullmatch(r"[0-9a-fA-F]{1,2}", token)]


def parse_colon_block(text):
    """`Key   : value` lines (mc info, chassis status, fru print, lan print).

    Indented continuation lines and ` : value` lines with an empty key are
    appended to the previous key, which then holds a list.
    """
    result = {}
    last = None
    for raw_line in (text or "").splitlines():
        if not raw_line.strip():
            continue
        if " : " in raw_line or raw_line.rstrip().endswith(":"):
            key, _, value = raw_line.partition(":")
            key, value = key.strip(), value.strip()
            if key:
                result[key] = value
                last = key
                continue
            line_value = value
        else:
            line_value = raw_line.strip()
        if last is not None:
            existing = result[last]
            if not isinstance(existing, list):
                existing = [existing] if existing else []
            existing.append(line_value)
            result[last] = existing
    return result


def _number(text):
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return int(value) if value.is_integer() and abs(value) < 1e9 else value


SENSOR_STATUS = {"ok": "ok", "nc": "warning", "cr": "critical", "nr": "non-recoverable", "na": "unavailable"}
UNIT_KIND = {"degrees c": "temperature", "rpm": "fan", "volts": "voltage", "watts": "power",
             "amps": "current", "percent": "percent", "discrete": "discrete"}


def parse_sensor_list(text):
    """`ipmitool sensor` rows: name | value | unit | status | lnr | lcr | lnc | unc | ucr | unr."""
    sensors = []
    for line in (text or "").splitlines():
        cells = [cell.strip() for cell in line.split("|")]
        if len(cells) < 4 or not cells[0]:
            continue
        unit = cells[2]
        status_code = cells[3].lower()
        sensor = {
            "name": cells[0],
            "kind": UNIT_KIND.get(unit.lower(), "other"),
            "unit": unit,
            "value": None,
            "status": SENSOR_STATUS.get(status_code, "discrete" if status_code.startswith("0x") else status_code),
        }
        if unit.lower() == "discrete":
            sensor["state"] = cells[1] if cells[1] != "na" else None
            if status_code.startswith("0x"):
                sensor["state_bits"] = status_code
                sensor["status"] = "ok"
        else:
            sensor["value"] = _number(cells[1])
            if sensor["value"] is None:
                sensor["status"] = "unavailable"
        if len(cells) >= 10 and unit.lower() != "discrete":
            names = ("lower_non_recoverable", "lower_critical", "lower_non_critical",
                     "upper_non_critical", "upper_critical", "upper_non_recoverable")
            thresholds = {name: _number(cell) for name, cell in zip(names, cells[4:10]) if _number(cell) is not None}
            if thresholds:
                sensor["thresholds"] = thresholds
        sensors.append(sensor)
    return sensors


def parse_sdr_elist(text):
    """`ipmitool sdr elist` rows: name | id | status | entity | reading. Faster than `sensor`; no thresholds."""
    sensors = []
    for line in (text or "").splitlines():
        cells = [cell.strip() for cell in line.split("|")]
        if len(cells) < 5:
            continue
        reading = cells[4]
        entity = {}
        match_entity = re.fullmatch(r"(\d+)\.(\d+)", cells[3])
        if match_entity:
            # Entity ID.instance, e.g. 3.1 = processor 1, 11.2 = add-in card 2 (IPMI 2.0 table 43-13).
            entity = {"entity": cells[3], "entity_id": int(match_entity.group(1))}
        match = re.match(r"(-?\d+(?:\.\d+)?)\s+(.*)$", reading)
        status = {"ok": "ok", "ns": "unavailable", "nc": "warning", "cr": "critical", "nr": "non-recoverable",
                  "lnc": "warning", "unc": "warning", "lcr": "critical", "ucr": "critical",
                  "lnr": "non-recoverable", "unr": "non-recoverable"}.get(cells[2].lower(), cells[2].lower())
        if match:
            unit = match.group(2)
            sensors.append({"name": cells[0], "kind": UNIT_KIND.get(unit.lower(), "other"), "unit": unit,
                            "value": _number(match.group(1)), "status": status, **entity})
        elif reading.lower() in ("no reading", "disabled", ""):
            # An absent fan or probe: guess its kind from the name so fan lists stay complete.
            name = cells[0].lower()
            kind = "fan" if "fan" in name else "temperature" if "temp" in name else "other"
            sensors.append({"name": cells[0], "kind": kind, "unit": None, "value": None, "status": "unavailable",
                            **entity})
        else:
            sensors.append({"name": cells[0], "kind": "discrete", "unit": "discrete", "value": None,
                            "state": reading, "status": status, **entity})
    return sensors


def parse_sel(text):
    """`ipmitool sel elist` rows: id | date | time | sensor | event | direction."""
    events = []
    for line in (text or "").splitlines():
        cells = [cell.strip() for cell in line.split("|")]
        if len(cells) < 5 or not re.fullmatch(r"[0-9a-fA-F]+", cells[0]):
            continue
        event = {"id": cells[0], "date": cells[1], "time": cells[2], "sensor": cells[3], "event": cells[4]}
        if len(cells) > 5:
            event["direction"] = cells[5]
        if len(cells) > 6:
            event["detail"] = " | ".join(cells[6:])
        events.append(event)
    return events


def parse_user_list(text):
    users = []
    for line in (text or "").splitlines():
        match = re.match(r"^\s*(\d+)\s+(.*?)\s+(true|false)\s+(true|false)\s+(true|false)\s+(.+?)\s*$", line)
        if match:
            users.append({"id": int(match.group(1)), "name": match.group(2).strip(),
                          "callin": match.group(3) == "true", "link_auth": match.group(4) == "true",
                          "ipmi_messaging": match.group(5) == "true", "privilege": match.group(6)})
    return users


POWER_ACTIONS = {
    "on": "on",                # power up
    "soft": "soft",            # ACPI shutdown request to the OS
    "off": "off",              # hard power off
    "cycle": "cycle",          # off, then on after the BMC's delay
    "reset": "reset",          # hard reset
    "diag": "diag",            # NMI/diagnostic interrupt
}
BOOT_DEVICES = ("none", "pxe", "disk", "safe", "diag", "cdrom", "bios", "floppy")


_SKIP = object()


class IpmiDriver:
    """Standard IPMI 2.0 operations every BMC should answer."""

    family = "ipmi"
    description = "Generic IPMI 2.0 BMC"
    default_cipher = None

    def __init__(self, target, runner=None, ipmitool=None, http=None, redfish=None):
        self.target = target
        self.ipmi = ipmitool or Ipmitool(target, runner=runner, default_cipher=self.default_cipher)
        self.http = http
        # A RedfishClient when the same BMC also serves Redfish: the fallback when IPMI does not
        # answer, and the source of PCIe device detail. None on BMCs without Redfish (X9).
        self.redfish = redfish
        self.sensor_cache = None
        # While IPMI is known to be down, reads go straight to Redfish (see _skip_ipmi).
        self.ipmi_down_until = 0.0

    # Every driver lists what it can do so the server only offers working tools.
    def capabilities(self):
        return {"power": True, "boot_device": True, "sensors": True, "event_log": True, "inventory": True,
                "identify": True, "serial_console": True, "bmc_reset": True, "raw": True, "users": True,
                "lan_config": True, "fan_mode": False, "fan_duty": False, "screenshot": False, "pcie": True,
                # IPMI has no standard virtual media; it goes over Redfish when the BMC has it.
                "virtual_media": self.redfish is not None}

    # IPMI failures after which the same read is worth trying over Redfish. A timeout is not in
    # FALLBACK_CONTROL: the command may still have reached the BMC.
    FALLBACK_READ = ("unreachable", "session", "timeout", "unsupported", "no_ipmitool")
    FALLBACK_CONTROL = ("unreachable", "session", "no_ipmitool")

    # How long reads skip IPMI after it was unreachable. ipmitool's retries take 10-20 s per command
    # on a dead BMC, so without this every fallback read would wait them out first.
    IPMI_RETRY_S = 60
    IPMI_DOWN = ("unreachable", "session", "no_ipmitool")

    def _skip_ipmi(self, operation):
        """Run a read over Redfish at once while IPMI is known to be down; _SKIP means try IPMI."""
        if self.redfish is None or time.monotonic() >= self.ipmi_down_until:
            return _SKIP
        import redfish
        try:
            return operation(redfish.RedfishDriver(self.target, client=self.redfish))
        except IpmiError:
            return _SKIP

    def _fallback(self, error, kinds, operation):
        if self.redfish is None or error.kind not in kinds:
            raise error
        if error.kind in self.IPMI_DOWN:
            self.ipmi_down_until = time.monotonic() + self.IPMI_RETRY_S
        import redfish
        driver = redfish.RedfishDriver(self.target, client=self.redfish)
        try:
            return operation(driver)
        except IpmiError as second:
            raise IpmiError(f"{error} (IPMI); Redfish also failed: {second}", error.kind, error.detail) from second

    def pcie(self, max_age=0, events=50, sensors=None, event_log=None):
        import pcie
        return pcie.collect(self, max_age=max_age, events=events, sensors=sensors, event_log=event_log)

    # --- virtual media (Redfish VirtualMedia; the X9 driver overrides these) ----

    def _virtual_media_client(self):
        if self.redfish is None:
            raise IpmiError("virtual media needs the BMC's Redfish service, and none was found "
                            "(IPMI has no standard virtual media command)", "unsupported")
        return self.redfish

    def virtual_media_status(self):
        import redfish
        return redfish.virtual_media_status(self._virtual_media_client())

    def mount_virtual_media(self, image):
        import redfish
        return redfish.insert_media(self._virtual_media_client(), image)

    def unmount_virtual_media(self):
        import redfish
        return redfish.eject_media(self._virtual_media_client())

    # --- reads ---------------------------------------------------------------

    def bmc_info(self):
        info = parse_colon_block(self.ipmi.run("mc", "info", timeout=20))
        result = {"firmware": info.get("Firmware Revision"), "ipmi_version": info.get("IPMI Version"),
                  "manufacturer_id": _number((info.get("Manufacturer ID") or "").split(" ")[0]),
                  "manufacturer": info.get("Manufacturer Name"),
                  "product_id": info.get("Product ID"), "product": info.get("Product Name"),
                  "device_id": info.get("Device ID"), "device_revision": info.get("Device Revision")}
        guid = self._optional("mc", "guid")
        if guid:
            result["guid"] = parse_colon_block(guid).get("System GUID")
        return result

    def _optional(self, *arguments, timeout=20):
        try:
            return self.ipmi.run(*arguments, timeout=timeout)
        except IpmiError:
            return None

    def power_state(self):
        shortcut = self._skip_ipmi(lambda driver: driver.power_state())
        if shortcut is not _SKIP:
            return shortcut
        try:
            text = self.ipmi.run("chassis", "power", "status", timeout=15)
        except IpmiError as error:
            return self._fallback(error, self.FALLBACK_READ, lambda driver: driver.power_state())
        match = re.search(r"Chassis Power is (\w+)", text)
        return match.group(1).lower() if match else "unknown"

    def chassis_status(self):
        shortcut = self._skip_ipmi(lambda driver: driver.chassis_status())
        if shortcut is not _SKIP:
            return shortcut
        try:
            block = parse_colon_block(self.ipmi.run("chassis", "status", timeout=15))
        except IpmiError as error:
            return self._fallback(error, self.FALLBACK_READ, lambda driver: driver.chassis_status())
        def flag(key):
            value = str(block.get(key, "")).lower()
            return None if not value else value in ("true", "active", "on")
        return {
            "power": str(block.get("System Power", "unknown")).lower(),
            "power_overload": flag("Power Overload"),
            "main_power_fault": flag("Main Power Fault"),
            "power_control_fault": flag("Power Control Fault"),
            "power_restore_policy": block.get("Power Restore Policy"),
            "last_power_event": block.get("Last Power Event") or None,
            "chassis_intrusion": flag("Chassis Intrusion"),
            "front_panel_lockout": flag("Front-Panel Lockout"),
            "drive_fault": flag("Drive Fault"),
            "cooling_fault": flag("Cooling/Fan Fault"),
        }

    def sensors(self, kind=None, thresholds=True, max_age=0):
        """All sensors. `sensor` reads thresholds but is slow on old BMCs; `sdr elist` is quick."""
        now = time.monotonic()
        cache = self.sensor_cache
        if cache and max_age and now - cache[0] <= max_age and (cache[1] or not thresholds):
            sensors = cache[2]
        else:
            sensors = self._skip_ipmi(lambda driver: driver.sensors())
            if sensors is _SKIP:
                try:
                    if thresholds:
                        sensors = parse_sensor_list(self.ipmi.run("sensor", timeout=90))
                    else:
                        sensors = parse_sdr_elist(self.ipmi.run("sdr", "elist", "full", timeout=60))
                except IpmiError as error:
                    sensors = self._fallback(error, self.FALLBACK_READ, lambda driver: driver.sensors())
            self.sensor_cache = (now, thresholds, sensors)
        if kind:
            sensors = [sensor for sensor in sensors if sensor["kind"] == kind]
        return sensors

    def event_log(self, last=50):
        shortcut = self._skip_ipmi(lambda driver: driver.event_log(last))
        if shortcut is not _SKIP:
            return shortcut
        info = parse_colon_block(self._optional("sel", "info") or "")
        try:
            text = self.ipmi.run("sel", "elist", "last", str(int(last)), timeout=60)
        except IpmiError as error:
            return self._fallback(error, self.FALLBACK_READ, lambda driver: driver.event_log(last))
        return {"entries": _number(info.get("Entries")), "percent_used": info.get("Percent Used"),
                "overflow": str(info.get("Overflow", "")).lower() == "true" or None,
                "last_add_time": info.get("Last Add Time"), "events": parse_sel(text)}

    def inventory(self):
        fru = parse_colon_block(self._optional("fru", "print", "0", timeout=30) or "")
        keep = ("Chassis Type", "Chassis Part Number", "Chassis Serial", "Board Mfg Date", "Board Mfg",
                "Board Product", "Board Serial", "Board Part Number", "Product Manufacturer", "Product Name",
                "Product Part Number", "Product Version", "Product Serial", "Product Asset Tag")
        return {"bmc": self.bmc_info(), "fru": {key: fru[key] for key in keep if key in fru}}

    def board_name(self, inventory=None):
        fru = (inventory or self.inventory())["fru"]
        return fru.get("Board Product") or fru.get("Board Part Number") or fru.get("Product Name")

    def lan_config(self, channel=1):
        block = parse_colon_block(self.ipmi.run("lan", "print", str(channel), timeout=20))
        keep = ("IP Address Source", "IP Address", "Subnet Mask", "MAC Address", "Default Gateway IP",
                "802.1q VLAN ID", "Cipher Suite Priv Max", "RMCP+ Cipher Suites", "Auth Type Enable")
        return {key: block[key] for key in keep if key in block}

    def users(self, channel=1):
        return parse_user_list(self.ipmi.run("user", "list", str(channel), timeout=20))

    def boot_device(self):
        text = self.ipmi.run("chassis", "bootparam", "get", "5", timeout=15)
        # Flags print as "   - Boot Flag Valid" / "   - Boot Device Selector : Force PXE".
        selector = re.search(r"Boot Device Selector\s*:\s*(.+)", text)
        flags = [line.strip()[2:].strip() for line in text.splitlines()
                 if line.strip().startswith("- ") and " : " not in line]
        return {"device": selector.group(1).strip() if selector else None, "flags": flags,
                "valid": "Boot Flag Valid" in flags}

    # --- control -------------------------------------------------------------

    def power(self, action):
        if action not in POWER_ACTIONS:
            raise IpmiError(f"power action must be one of {', '.join(POWER_ACTIONS)}", "invalid")
        before = self.power_state()
        try:
            output = self.ipmi.run("chassis", "power", POWER_ACTIONS[action], timeout=20)
        except IpmiError as error:
            result = self._fallback(error, self.FALLBACK_CONTROL, lambda driver: driver.power(action))
            return {**result, "via": "redfish"}
        return {"action": action, "power_before": before, "bmc_reply": output.strip()}

    def set_boot_device(self, device, persistent=False, efi=False):
        if device not in BOOT_DEVICES:
            raise IpmiError(f"boot device must be one of {', '.join(BOOT_DEVICES)}", "invalid")
        if device == "none":
            # `chassis bootdev none` leaves the boot-flags-valid bit (and with it perhaps a boot-mode
            # override) set on some BMCs. Write boot flags with bit 7 clear instead: Set System Boot
            # Options, parameter 5, five zero data bytes (IPMI Table 28-14).
            self.ipmi.raw(0x00, 0x08, 0x05, 0x00, 0x00, 0x00, 0x00, 0x00, timeout=15)
            return {"device": device, "persistent": False, "efi": False, "bmc_reply": "boot flags invalidated"}
        options = []
        if persistent:
            options.append("persistent")
        if efi:
            options.append("efiboot")
        arguments = ["chassis", "bootdev", device]
        if options:
            arguments.append("options=" + ",".join(options))
        output = self.ipmi.run(*arguments, timeout=15)
        return {"device": device, "persistent": persistent, "efi": efi, "bmc_reply": output.strip()}

    def identify(self, seconds=15, force=False):
        arguments = ["chassis", "identify", "force" if force else str(int(seconds))]
        return {"bmc_reply": self.ipmi.run(*arguments, timeout=15).strip()}

    def bmc_reset(self, kind="cold"):
        if kind not in ("cold", "warm"):
            raise IpmiError("BMC reset must be cold or warm", "invalid")
        output = self.ipmi.run("mc", "reset", kind, timeout=20)
        return {"kind": kind, "bmc_reply": output.strip(),
                "note": "the BMC is unreachable for 1-3 minutes while it restarts; the host keeps running"}

    def clear_event_log(self):
        return {"bmc_reply": self.ipmi.run("sel", "clear", timeout=20).strip()}

    def raw(self, netfn, command, data):
        return {"response": [f"0x{byte:02x}" for byte in self.ipmi.raw(netfn, command, *data)]}
