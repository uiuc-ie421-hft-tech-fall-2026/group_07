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
        # Most ipmitool fields align as "Key   : value", but lan print also emits
        # "Invalid password disable: yes" and "Attempt Count Reset Int.: 300".
        if re.match(r"^[^:]*:(?:\s|$)", raw_line):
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


# ipmitool's ns/na output means Get Sensor Reading produced no valid value; disabled and the
# verbose unavailable spellings are vendor/tool variants of the same absence. Alarm states
# (nc/cr/nr and their directional forms) describe valid readings and deliberately are not here:
# an overheating sensor must never be dropped because it is in alarm.
SENSOR_STATUS = {"ok": "ok",
                 "nc": "warning", "lnc": "warning", "unc": "warning",
                 "cr": "critical", "lcr": "critical", "ucr": "critical",
                 "nr": "non-recoverable", "lnr": "non-recoverable", "unr": "non-recoverable",
                 "ns": "unavailable", "na": "unavailable", "unavailable": "unavailable",
                 "disabled": "unavailable", "no reading": "unavailable",
                 "not available": "unavailable", "not readable": "unavailable"}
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
            if sensor["status"] == "unavailable" or sensor["value"] is None:
                sensor["value"] = None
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
        status = SENSOR_STATUS.get(cells[2].lower(), cells[2].lower())
        if match:
            unit = match.group(2)
            value = None if status == "unavailable" else _number(match.group(1))
            sensors.append({"name": cells[0], "kind": UNIT_KIND.get(unit.lower(), "other"), "unit": unit,
                            "value": value, "status": status, **entity})
        elif reading.lower() in ("no reading", "disabled", ""):
            # An absent fan or probe: guess its kind from the name so fan lists stay complete. A blank
            # reading the BMC calls "ok" is a sensor with a state but no number (the X9's CPU Temp), not an
            # absent one, so it keeps the BMC's status.
            name = cells[0].lower()
            kind = "fan" if "fan" in name else "temperature" if "temp" in name else "other"
            stateless_ok = reading == "" and status == "ok"
            sensors.append({"name": cells[0], "kind": kind, "unit": None, "value": None,
                            "status": "ok" if stateless_ok else "unavailable", **entity})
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


# ipmitool's Boot Device Selector text -> the device names `chassis bootdev` takes.
# IPMI has more selectors than ipmitool can set (redirected media, for one); an unmapped
# label stays visible in device_label with device null rather than being guessed.
BOOT_DEVICE_BY_LABEL = {
    "no override": "none",
    "force pxe": "pxe",
    "force boot from default hard-drive": "disk",
    "force boot from default hard-drive, request safe mode": "safe",
    "force boot from diagnostic partition": "diag",
    "force boot from default diagnostic partition": "diag",
    "force boot from cd/dvd": "cdrom",
    "force boot from default cd/dvd": "cdrom",
    "force boot into bios setup": "bios",
    "force boot from floppy/primary removable media": "floppy",
    "force boot from remotely connected (redirected) hard drive": "disk",
    "force boot from remotely connected (redirected) cd/dvd": "cdrom",
    "force boot from remotely connected (redirected) floppy/primary removable media": "floppy",
}


def parse_boot_flags(text):
    """`chassis bootparam get 5` -> the override in canonical device names plus ipmitool's detail.

    `valid` is the BMC's boot-flags-valid bit, not whether the text parsed. `persistent` and
    `efi` are explicit booleans so a caller does not have to match English flag strings. Boolean
    flags stay in `flags`; key/value detail such as console redirection, BIOS verbosity and mux
    control stays in `settings` without further interpretation."""
    selector = re.search(r"Boot Device Selector\s*:\s*(.+)", text or "")
    label = selector.group(1).strip() if selector else None
    flags = []
    settings = {}
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped.startswith("- "):
            continue
        body = stripped[2:].strip()
        if " : " not in body:
            flags.append(body)
            continue
        name, value = (part.strip() for part in body.split(" : ", 1))
        if name != "Boot Device Selector":
            settings[name] = value
    lowered = [flag.lower() for flag in flags]
    key = re.sub(r"\s+", " ", label or "").strip().lower()
    efi = any(re.search(r"\b(?:efi|uefi) boot\b", flag) for flag in lowered)
    legacy = any("pc compatible" in flag or "legacy boot" in flag for flag in lowered)
    return {"device": BOOT_DEVICE_BY_LABEL.get(key), "device_label": label,
            "valid": "boot flag valid" in lowered,
            "persistent": any("all future boots" in flag for flag in lowered),
            "efi": efi, "boot_mode": "efi" if efi else "legacy" if legacy else None,
            "flags": flags, "settings": settings}


def _first(value):
    """The first line of a parse_colon_block value, which is a list when continuations follow."""
    return value[0] if isinstance(value, list) else value


def _int_or_text(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return value


# Non-secret fields `ipmitool lan print` can report. SNMP Community String is deliberately not
# copied: it is a shared credential on several BMCs, and the MCP reply and its logs must not carry it.
LAN_FIELDS = (
    "Set in Progress", "Auth Type Support", "Auth Type Enable",
    "IP Address Source", "IP Address", "Subnet Mask", "MAC Address",
    "IP Header", "BMC ARP Control", "Gratituous ARP Intrvl", "Gratuitous ARP Intrvl",
    "Default Gateway IP", "Default Gateway MAC", "Backup Gateway IP", "Backup Gateway MAC",
    "802.1q VLAN ID", "802.1q VLAN Priority", "RMCP+ Cipher Suites", "Cipher Suite Priv Max",
    "Host Name", "Hostname", "DNS Server IP", "DNS Server", "DNS Domain Name", "RMCP Port",
    "Bad Password Threshold", "Invalid password disable", "Attempt Count Reset Int.", "User Lockout Time",
)


def parse_lan_config(text, channel=1):
    """`ipmitool lan print` as structured data, with the non-secret original fields under `fields`.

    The exact ipmitool keys stay in `fields` because firmware versions differ; the normalized
    sections give callers stable snake_case names for the common settings. Missing values are
    null, never invented."""
    block = parse_colon_block(text)
    fields = {key: block[key] for key in LAN_FIELDS if key in block}

    def value(key):
        return _first(block.get(key))

    auth_enable = {}
    raw_enable = block.get("Auth Type Enable")
    for entry in raw_enable if isinstance(raw_enable, list) else [raw_enable]:
        role, separator, methods = str(entry or "").partition(":")
        if separator:
            auth_enable[role.strip().lower()] = methods.split()
    suites = []
    for item in str(value("RMCP+ Cipher Suites") or "").split(","):
        item = item.strip()
        if item:
            suites.append(_int_or_text(item))
    vlan_id = value("802.1q VLAN ID")
    vlan_disabled = str(vlan_id or "").strip().lower() in ("", "disabled")
    arp_interval = value("Gratituous ARP Intrvl") or value("Gratuitous ARP Intrvl")
    result = {
        "channel": channel,
        "set_in_progress": value("Set in Progress"),
        "hostname": value("Host Name") or value("Hostname"),
        "ipv4": {
            "address_source": value("IP Address Source"),
            "address": value("IP Address"),
            "subnet_mask": value("Subnet Mask"),
            "mac_address": value("MAC Address"),
        },
        "gateways": {
            "default_ip": value("Default Gateway IP"),
            "default_mac": value("Default Gateway MAC"),
            "backup_ip": value("Backup Gateway IP"),
            "backup_mac": value("Backup Gateway MAC"),
        },
        "vlan": {
            "enabled": None if vlan_id is None else not vlan_disabled,
            "id": None if vlan_disabled else _int_or_text(vlan_id),
            "priority": _number(value("802.1q VLAN Priority")),
        },
        "authentication": {
            "support": str(value("Auth Type Support") or "").split(),
            "enable": auth_enable,
        },
        "ipmi": {
            "rmcp_plus_cipher_suites": suites,
            "cipher_suite_privilege_max": value("Cipher Suite Priv Max"),
        },
        "arp": {
            "control": value("BMC ARP Control"),
            "gratuitous_interval": arp_interval,
        },
        "ip_header": value("IP Header"),
        "password_lockout": {
            "bad_password_threshold": _number(value("Bad Password Threshold")),
            "invalid_password_disable": value("Invalid password disable"),
            "attempt_count_reset_interval": value("Attempt Count Reset Int."),
            "user_lockout_time": value("User Lockout Time"),
        },
        # ipmitool's IPv4-oriented report normally omits these. Keep explicit nulls so an
        # absent generation is distinguishable from a populated one after source merging.
        "dns": {
            "ipv4_server": value("DNS Server IP") or value("DNS Server"),
            "ipv6_server": None,
            "domain_name": value("DNS Domain Name"),
        },
        "ipv6": {
            "support": {"ipv6_only": None, "ipv4_and_ipv6": None,
                        "ipv6_destination_addresses_for_lan_alerting": None},
            "addressing_enables": None,
            "status": {"static_address_max": None, "dynamic_address_max": None,
                       "dhcpv6_support": None, "slaac_support": None},
            "static_addresses": [],
            "dynamic_addresses": [],
            "static_routers": [],
            "dynamic_routers": [],
            "router_configuration": {"enable_static_router_address": None, "enable_dynamic_router_address": None},
            "autoconf": None,
            "dhcpv6_mode": None,
            "addresses": [],
            "dns_server": None,
            "duid": None,
        },
        "lan_mode": {"mode": None, "code": None},
        "link": {"active_interface": None,
                 "dedicated": {"status": None, "speed": None, "duplex": None},
                 "shared": {"status": None, "speed": None, "duplex": None}},
        "management_ports": {"rmcp": _port(value("RMCP Port"))},
        "sources": ["ipmi-lan-print"],
        "fields": fields,
    }
    # The first version of get_bmc_network returned this small flat subset. Keep it beside the
    # structured form so an MCP client written for it does not break while the fuller names settle.
    for key in ("IP Address Source", "IP Address", "Subnet Mask", "MAC Address", "Default Gateway IP",
                "802.1q VLAN ID", "Cipher Suite Priv Max", "RMCP+ Cipher Suites", "Auth Type Enable"):
        if key in block:
            result[key] = block[key]
    return result


def _port(text):
    """A decimal TCP/UDP port when it is complete and in range, else None."""
    try:
        value = int(str(text).strip(), 10)
    except (TypeError, ValueError):
        return None
    return value if 1 <= value <= 65535 else None


def _lan6_scalar(text):
    value = str(text or "").strip()
    if not value:
        return None
    lowered = value.lower()
    if lowered == "yes":
        return True
    if lowered == "no":
        return False
    if re.fullmatch(r"\d+", value):
        return int(value)
    return value


def _lan6_key(text):
    return re.sub(r"_+", "_", re.sub(r"[^0-9a-z]+", "_", str(text).lower())).strip("_")


def parse_lan6_config(text):
    """`ipmitool lan6 print` as normalized IPv6 inventory.

    The command's nested report varies by ipmitool version and BMC firmware. This parser keeps
    the standard support, address and router sections independent and leaves absent values null;
    a truncated reply therefore cannot erase data another source already knows."""
    support = {"ipv6_only": None, "ipv4_and_ipv6": None,
               "ipv6_destination_addresses_for_lan_alerting": None}
    status = {"static_address_max": None, "dynamic_address_max": None,
              "dhcpv6_support": None, "slaac_support": None}
    router = {"enable_static_router_address": None, "enable_dynamic_router_address": None}
    result = {
        "support": support,
        "addressing_enables": None,
        "status": status,
        "static_addresses": [],
        "dynamic_addresses": [],
        "static_routers": [],
        "dynamic_routers": [],
        "router_configuration": router,
        # ATEN-specific IPv6 details are filled by the web source when available. Keep
        # explicit nulls here so a successful lan6 read retains the stable inventory shape.
        "autoconf": None,
        "dhcpv6_mode": None,
        "addresses": [],
        "dns_server": None,
        "duid": None,
    }
    section = None
    item = None
    for raw_line in (text or "").splitlines():
        if not raw_line.strip() or raw_line.strip() == "Getting parameter(s)...":
            continue
        indented = raw_line[:1].isspace()
        line = raw_line.strip()
        if not indented and line.endswith(":"):
            title = line[:-1].strip()
            match = re.fullmatch(r"IPv6 (Static|Dynamic) (Address|Router) (\d+)", title)
            if match:
                item = {"index": int(match.group(3))}
                kind = "addresses" if match.group(2) == "Address" else "routers"
                result[("static_" if match.group(1) == "Static" else "dynamic_") + kind].append(item)
                section = None
            else:
                section = title
                item = None
            continue
        key, separator, raw_value = line.partition(":")
        if not separator:
            continue
        key = key.strip()
        value = _lan6_scalar(raw_value)
        if item is not None and indented:
            item[_lan6_key(key)] = value
            continue
        if item is not None and not indented:
            # A top-level DHCPv6/channel setting after the last address belongs to the
            # channel, not to that address entry.
            item = None
        if not indented and key == "IPv6/IPv4 Addressing Enables":
            result["addressing_enables"] = value
            section = None
        elif section == "IPv6/IPv4 Support":
            support[_lan6_key(key)] = value
        elif section == "IPv6 Status":
            status[_lan6_key(key)] = value
        elif section == "IPv6 Router Address Configuration Control":
            router[_lan6_key(key)] = value
    return result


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
                # IPMI has no standard virtual media or inventory reads; those go over Redfish when present.
                "virtual_media": self.redfish is not None, "service_inventory": self.redfish is not None,
                "clock_inventory": self.redfish is not None, "threshold_inventory": self.redfish is not None,
                "storage_inventory": self.redfish is not None, "power_inventory": self.redfish is not None,
                "identity_policy": self.redfish is not None, "post_codes": self.redfish is not None,
                # KCS access is a standard IPMI channel read. SSDP is read over the standard
                # Redfish NetworkProtocol surface only; no vendor web page is assumed.
                "kcs_control": True,
                "ssdp_state": self.redfish is not None}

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
        shortcut = self._skip_ipmi(lambda driver: driver.inventory())
        if shortcut is not _SKIP:
            return shortcut
        try:
            bmc = self.bmc_info()
        except IpmiError as error:
            return self._fallback(error, self.FALLBACK_READ, lambda driver: driver.inventory())
        try:
            fru_text = self.ipmi.run("fru", "print", "0", timeout=30)
        except IpmiError as error:
            # FRU is a separate IPMI read: mc info can answer while the BMC does
            # not implement FRU. When Redfish is present its system inventory is
            # better evidence than an empty FRU; without it the old partial
            # IPMI inventory remains useful.
            if self.redfish is not None and error.kind in self.FALLBACK_READ:
                try:
                    return self._fallback(error, self.FALLBACK_READ, lambda driver: driver.inventory())
                except IpmiError:
                    # Redfish is an opportunity to fill the missing FRU, not a
                    # reason to discard the controller inventory IPMI already read.
                    pass
            fru_text = ""
        fru = parse_colon_block(fru_text)
        keep = ("Chassis Type", "Chassis Part Number", "Chassis Serial", "Board Mfg Date", "Board Mfg",
                "Board Product", "Board Serial", "Board Part Number", "Product Manufacturer", "Product Name",
                "Product Part Number", "Product Version", "Product Serial", "Product Asset Tag")
        return {"bmc": bmc, "fru": {key: fru[key] for key in keep if key in fru}}

    def board_name(self, inventory=None):
        fru = (inventory or self.inventory())["fru"]
        return fru.get("Board Product") or fru.get("Board Part Number") or fru.get("Product Name")

    def lan_config(self, channel=1):
        result = parse_lan_config(self.ipmi.run("lan", "print", str(channel), timeout=20), channel=channel)
        ipv6_text = self._optional("lan6", "print", str(channel), timeout=20)
        if ipv6_text:
            result["ipv6"] = parse_lan6_config(ipv6_text)
            result["sources"].append("ipmi-lan6-print")
        return result

    def kcs_control(self):
        """Read-only standard IPMI channel-access inventory for the KCS system interface."""
        import kcs_ssdp_inventory
        return kcs_ssdp_inventory.collect_kcs_ipmi(self.ipmi.raw)

    def ssdp_state(self):
        """Read-only SSDP inventory from the standard Redfish NetworkProtocol surface."""
        import kcs_ssdp_inventory
        if self.redfish is None:
            raise IpmiError("IPMI has no standard SSDP inventory read", "unsupported")
        return kcs_ssdp_inventory.collect_ssdp_redfish(self.redfish)

    def service_inventory(self):
        if self.redfish is None:
            raise IpmiError("IPMI has no standard service inventory read", "unsupported")
        import service_inventory
        return service_inventory.collect_redfish(self.redfish)

    def clock_inventory(self, include_details=False):
        if self.redfish is None:
            raise IpmiError("IPMI has no standard clock inventory read", "unsupported")
        import clock_inventory
        return clock_inventory.collect_redfish(self.redfish, include_details=include_details)

    def threshold_inventory(self):
        if self.redfish is None:
            raise IpmiError("IPMI has no standard threshold inventory read", "unsupported")
        import threshold_inventory
        return threshold_inventory.collect_redfish(self.redfish)

    def storage_inventory(self):
        if self.redfish is None:
            raise IpmiError("IPMI has no standard storage inventory read", "unsupported")
        import storage_inventory
        return storage_inventory.collect_redfish(self.redfish)

    def power_inventory(self):
        if self.redfish is None:
            raise IpmiError("IPMI has no standard power inventory read", "unsupported")
        import power_inventory
        return power_inventory.collect_redfish(self.redfish)

    def identity_policy(self):
        if self.redfish is None:
            raise IpmiError("IPMI has no standard external identity read", "unsupported")
        import identity_policy
        return identity_policy.collect_redfish(self.redfish)

    def post_codes(self):
        if self.redfish is None:
            raise IpmiError("IPMI has no standard POST code read", "unsupported")
        import post_codes
        return post_codes.collect_redfish(self.redfish)

    def alert_inventory(self, channel=1):
        """Read BMC-native alert/PEF inventory without dispatching any alert or action."""
        import alert_inventory
        commands = {
            "pef_info": ("pef", "info"),
            "pef_status": ("pef", "status"),
            "lan_alert_print": ("lan", "alert", "print", str(channel)),
            "pef_policy_list": ("pef", "policy", "list"),
            "pef_filter_list": ("pef", "filter", "list"),
        }
        parsers = {
            "pef_info": alert_inventory.parse_pef_info,
            "pef_status": alert_inventory.parse_pef_status,
            "lan_alert_print": lambda output: alert_inventory.parse_lan_alert_print(output, channel=channel),
            "pef_policy_list": alert_inventory.parse_pef_policy,
            "pef_filter_list": alert_inventory.parse_pef_filter_list,
        }
        outputs = {}
        errors = {}
        first_error = None
        for key, arguments in commands.items():
            try:
                outputs[key] = self.ipmi.run(*arguments, timeout=20)
            except IpmiError as error:
                errors[key] = error.kind
                if first_error is None:
                    first_error = error
                if error.kind in ("auth", "session", "unreachable", "no_ipmitool"):
                    # Repeating the same failed session across four more commands can trip
                    # BMC password lockout and only adds delay. Optional per-command
                    # unsupported/malformed failures still allow the remaining reads.
                    raise
        if not outputs and first_error is not None:
            raise first_error
        parsed = {}
        for key, output in outputs.items():
            try:
                parsed[key] = parsers[key](output)
            except ValueError:
                errors[key] = "malformed_response"
        return alert_inventory.build_alert_inventory(
            info=parsed.get("pef_info"),
            status=parsed.get("pef_status"),
            destinations=parsed.get("lan_alert_print"),
            policies=parsed.get("pef_policy_list"),
            filters=parsed.get("pef_filter_list"),
            source_errors=errors)

    def users(self, channel=1):
        return parse_user_list(self.ipmi.run("user", "list", str(channel), timeout=20))

    def boot_device(self):
        return parse_boot_flags(self.ipmi.run("chassis", "bootparam", "get", "5", timeout=15))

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
        # An absent preference (None) is a legacy-mode command on this wire either way — ipmitool
        # cannot express "no mode preference" — but the reply must report the boolean that was
        # actually requested, never the caller's None.
        return {"device": device, "persistent": persistent, "efi": bool(efi), "bmc_reply": output.strip()}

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
