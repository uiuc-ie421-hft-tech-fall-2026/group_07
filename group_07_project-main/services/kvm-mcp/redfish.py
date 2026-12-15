"""Redfish access to a BMC: a fallback and a second source next to IPMI.

Most BMCs from 2016 on (Supermicro X10+ with current firmware, Dell iDRAC 8/9,
HPE iLO 4/5/6, Lenovo XClarity, ASRock Rack, Gigabyte, OpenBMC) serve the DMTF
Redfish API over HTTPS. This module is used three ways:

- `RedfishDriver` drives a BMC that has Redfish but no usable IPMI-over-LAN.
- An IPMI driver keeps a `RedfishClient` beside it when the BMC also has Redfish,
  and falls back to it when IPMI does not answer.
- `pcie_inventory` reads PCIe devices, functions, slots and their sensors, which
  Redfish reports in much more detail than IPMI.

Only standard DMTF properties are read. Vendor OEM sections are ignored, so the
same code works on any vendor, at the cost of OEM-only details.
"""

import base64
import json
import re
import time

from ipmi import IpmiError
import web

MAX_MEMBERS = 64        # per collection; a BMC with more PCIe functions than this is unusual
HEALTH = {"ok": "ok", "warning": "warning", "critical": "critical"}

# Redfish ResetType for each power action, best first; the BMC's AllowableValues decide.
RESET_TYPES = {
    "on": ("On", "ForceOn"),
    "soft": ("GracefulShutdown",),
    "off": ("ForceOff",),
    "cycle": ("PowerCycle", "ForceRestart"),
    "reset": ("ForceRestart", "GracefulRestart"),
    "diag": ("Nmi",),
}
BOOT_TARGETS = {"none": "None", "pxe": "Pxe", "disk": "Hdd", "safe": "Hdd", "diag": "Diags", "cdrom": "Cd",
                "bios": "BiosSetup", "floppy": "Floppy"}

# PhysicalContext values that mean a sensor belongs to a PCIe device.
PCIE_CONTEXTS = {"PCIeDevice", "GPU", "Accelerator", "NetworkingDevice", "StorageDevice", "ASIC", "FPGA",
                 "ExpansionSubsystem", "StorageBay"}
GEN_NUMBER = {"Gen1": 1, "Gen2": 2, "Gen3": 3, "Gen4": 4, "Gen5": 5, "Gen6": 6}


def health(status):
    """A Redfish Status object -> ok / warning / critical / unavailable / unknown."""
    status = status if isinstance(status, dict) else {}
    if status.get("State") in ("Absent", "Disabled", "UnavailableOffline", "StandbyOffline"):
        return "unavailable"
    value = status.get("Health") or status.get("HealthRollup")
    return HEALTH.get(str(value).lower(), "unknown") if value else "unknown"


def _id(link):
    value = link.get("@odata.id") if isinstance(link, dict) else None
    return value if isinstance(value, str) and value.startswith("/") else None


# BMC firmware is not always faithful to the schema (nulls, a string where an object belongs).
# Every lookup goes through these, so a malformed resource reads as missing rather than crashing.
def _obj(value):
    return value if isinstance(value, dict) else {}


def _items(value):
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _text(value):
    return value if isinstance(value, str) else None


class RedfishClient:
    """GETs, POSTs and PATCHes against one BMC's Redfish service, with HTTP Basic auth."""

    def __init__(self, target, session=None, base=None, timeout=15):
        self.target = target
        if base is None:
            configured = target.get("redfish")
            if configured in (None, "", "auto", "off"):
                web_base = target.get("web") or ""
                configured = web_base if web_base.startswith("https://") else f"https://{target['host']}"
            base = configured
        self.base = base.rstrip("/")
        self.session = session or web.Session(self.base, verify_tls=target.get("verify_tls", False), timeout=timeout)
        token = base64.b64encode(f"{target.get('user', '')}:{target.get('password', '')}".encode()).decode()
        self.headers = {"Accept": "application/json", "Authorization": "Basic " + token, "OData-Version": "4.0"}
        self.cache = {}

    def _send(self, path, body=None, method=None, extra_headers=None, reply_headers=None):
        headers = dict(self.headers)
        headers.update(extra_headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        try:
            status, response_headers, payload = self.session.request(path, data, headers=headers, method=method)
        except web.WebError as error:
            raise IpmiError(f"Redfish: {error}", "unreachable") from error
        if reply_headers is not None:
            reply_headers.update({str(key).lower(): value for key, value in (response_headers or {}).items()})
        if status in (401, 403):
            raise IpmiError("Redfish rejected the user name or password", "auth")
        if status == 428:
            raise IpmiError(f"Redfish {method or 'GET'} {path} needs an If-Match header (HTTP 428)", "precondition")
        if status == 412:
            raise IpmiError(f"Redfish {method or 'GET'} {path} was refused: the resource changed since it was "
                            "read (HTTP 412); read it again and retry", "conflict")
        if status == 404:
            raise IpmiError(f"Redfish has no {path}", "unsupported")
        if status >= 400:
            message = _error_message(payload)
            kind = "unsupported" if status in (405, 501) else "invalid" if status == 400 else "failed"
            raise IpmiError(f"Redfish {method or 'GET'} {path} failed with HTTP {status}"
                            + (f": {message}" if message else ""), kind)
        if not payload:
            return {}
        try:
            return json.loads(payload)
        except ValueError as error:
            raise IpmiError(f"Redfish returned invalid JSON for {path}", "failed") from error

    def get(self, path, max_age=0):
        """GET one resource. With max_age, reuse a copy fetched at most that many seconds ago."""
        cached = self.cache.get(path)
        if max_age and cached and time.monotonic() - cached[0] <= max_age:
            return cached[1]
        value = self._send(path)
        if not isinstance(value, dict):
            raise IpmiError(f"Redfish returned something other than an object for {path}", "failed")
        self.cache[path] = (time.monotonic(), value)
        return value

    def post(self, path, body):
        return self._send(path, body)

    def etag(self, path):
        """The resource's current ETag: the ETag header of a fresh GET, else its @odata.etag."""
        headers = {}
        value = self._send(path, reply_headers=headers)
        tag = headers.get("etag") or (value.get("@odata.etag") if isinstance(value, dict) else None)
        return tag if isinstance(tag, str) and tag else None

    def patch(self, path, body):
        """PATCH, adding If-Match only when the BMC asks for it (HTTP 428): Supermicro X11 and later
        refuse a PATCH of Bios settings, and some account and boot resources, without one. The
        ETag comes from a fresh GET; with none, If-Match: * (any version), which those BMCs accept."""
        try:
            return self._send(path, body, method="PATCH")
        except IpmiError as error:
            if error.kind != "precondition":
                raise
        self.cache.pop(path, None)
        return self._send(path, body, method="PATCH", extra_headers={"If-Match": self.etag(path) or "*"})

    def members(self, path, max_age=0):
        """The member resources of a collection (at most MAX_MEMBERS). A missing collection is empty."""
        try:
            collection = self.get(path, max_age)
        except IpmiError as error:
            if error.kind == "unsupported":
                return []
            raise
        result = []
        for link in _items(collection.get("Members"))[:MAX_MEMBERS]:
            member = _id(link)
            if member:
                try:
                    result.append(self.get(member, max_age))
                except IpmiError as error:
                    if error.kind != "unsupported":
                        raise
        return result

    def linked(self, resource, key, max_age=0):
        """Follow resource[key] (a link object) to its resource, or None."""
        link = _id(resource.get(key))
        if not link:
            return None
        try:
            return self.get(link, max_age)
        except IpmiError as error:
            if error.kind == "unsupported":
                return None
            raise

    def systems(self, max_age=0):
        return self.members("/redfish/v1/Systems", max_age)

    def chassis(self, max_age=0):
        return self.members("/redfish/v1/Chassis", max_age)

    def managers(self, max_age=0):
        return self.members("/redfish/v1/Managers", max_age)

    def system(self, max_age=0):
        systems = self.systems(max_age)
        if not systems:
            raise IpmiError("Redfish lists no computer system", "unsupported")
        return systems[0]


def _error_message(payload):
    try:
        error = _obj(_obj(json.loads(payload)).get("error"))
    except (ValueError, TypeError, UnicodeDecodeError):
        return None
    extended = _items(error.get("@Message.ExtendedInfo"))
    if extended and _text(extended[0].get("Message")):
        return extended[0]["Message"][:200]
    return (_text(error.get("message")) or "")[:200] or None


# --- sensors -------------------------------------------------------------------

def _threshold(thresholds, name):
    entry = _obj(thresholds).get(name)
    return entry.get("Reading") if isinstance(entry, dict) else None


def _sensor(name, kind, unit, value, status, context=None, thresholds=None, related=None):
    name = name if isinstance(name, str) else "?"
    unit = unit if isinstance(unit, str) else None
    context = _text(context)
    if not (isinstance(value, (int, float)) and not isinstance(value, bool)):
        value = None
    sensor = {"name": name, "kind": kind, "unit": unit, "value": value, "status": status, "source": "redfish"}
    if value is None and status in ("ok", "unknown"):
        sensor["status"] = "unavailable"
    if status == "unknown":
        sensor["status"] = "ok" if value is not None else "unavailable"
    if context:
        sensor["context"] = context
    limits = {key: value for key, value in _obj(thresholds).items()
              if isinstance(value, (int, float)) and not isinstance(value, bool)}
    if limits:
        sensor["thresholds"] = limits
    if related:
        sensor["related"] = related
    return sensor


SENSOR_KINDS = {"Temperature": ("temperature", "degrees C"), "Rotational": ("fan", "RPM"),
                "Voltage": ("voltage", "Volts"), "Power": ("power", "Watts"), "Current": ("current", "Amps"),
                "Percent": ("percent", "percent")}


def sensors_from_collection(items):
    """The newer Chassis/<id>/Sensors collection (Redfish 2019.4+)."""
    result = []
    for item in _items(items):
        kind, unit = SENSOR_KINDS.get(_text(item.get("ReadingType")), ("other", item.get("ReadingUnits")))
        thresholds = _obj(item.get("Thresholds"))
        result.append(_sensor(item.get("Name") or item.get("Id") or "?", kind, item.get("ReadingUnits") or unit,
                              item.get("Reading"), health(item.get("Status")), item.get("PhysicalContext"),
                              {"upper_non_critical": _threshold(thresholds, "UpperCaution"),
                               "upper_critical": _threshold(thresholds, "UpperCritical"),
                               "lower_critical": _threshold(thresholds, "LowerCritical")},
                              [_id(link) for link in _items(item.get("RelatedItem")) if _id(link)]))
    return result


def sensors_from_thermal_power(thermal, power):
    """The older Chassis/<id>/Thermal and /Power resources (deprecated, but what most BMCs serve)."""
    result = []
    for item in _items(_obj(thermal).get("Temperatures")):
        result.append(_sensor(item.get("Name") or "?", "temperature", "degrees C", item.get("ReadingCelsius"),
                              health(item.get("Status")), item.get("PhysicalContext"),
                              {"upper_non_critical": item.get("UpperThresholdNonCritical"),
                               "upper_critical": item.get("UpperThresholdCritical"),
                               "upper_non_recoverable": item.get("UpperThresholdFatal")},
                              [_id(link) for link in _items(item.get("RelatedItem")) if _id(link)]))
    for item in _items(_obj(thermal).get("Fans")):
        unit = _text(item.get("ReadingUnits")) or "RPM"
        result.append(_sensor(item.get("Name") or item.get("FanName") or "?", "fan" if unit == "RPM" else "percent",
                              "RPM" if unit == "RPM" else "percent", item.get("Reading"), health(item.get("Status")),
                              item.get("PhysicalContext"),
                              {"lower_critical": item.get("LowerThresholdCritical")}))
    for item in _items(_obj(power).get("Voltages")):
        result.append(_sensor(item.get("Name") or "?", "voltage", "Volts", item.get("ReadingVolts"),
                              health(item.get("Status")), item.get("PhysicalContext"),
                              {"lower_critical": item.get("LowerThresholdCritical"),
                               "upper_critical": item.get("UpperThresholdCritical")}))
    for item in _items(_obj(power).get("PowerSupplies")):
        result.append({"name": _text(item.get("Name")) or "Power supply", "kind": "discrete", "unit": "discrete",
                       "value": None, "state": _text(_obj(item.get("Status")).get("State")),
                       "status": "ok" if health(item.get("Status")) in ("ok", "unknown") else health(item.get("Status")),
                       "source": "redfish"})
    for item in _items(_obj(power).get("PowerControl")):
        if item.get("PowerConsumedWatts") is not None:
            result.append(_sensor(item.get("Name") or "Power consumed", "power", "Watts",
                                  item.get("PowerConsumedWatts"), health(item.get("Status"))))
    return result


def read_sensors(client, max_age=0):
    sensors = []
    for chassis in client.chassis(max_age):
        listed = client.linked(chassis, "Sensors", max_age)
        if listed and _items(listed.get("Members")):
            sensors += sensors_from_collection(client.members(_id(chassis.get("Sensors")), max_age))
        else:
            sensors += sensors_from_thermal_power(client.linked(chassis, "Thermal", max_age),
                                                  client.linked(chassis, "Power", max_age))
    return sensors


# --- PCIe ----------------------------------------------------------------------

def _link(interface):
    """A PCIeInterface object -> current and maximum generation and width, and whether it runs below max."""
    if not isinstance(interface, dict):
        return None
    link = {"generation": interface.get("PCIeType"), "max_generation": interface.get("MaxPCIeType"),
            "lanes": interface.get("LanesInUse"), "max_lanes": interface.get("MaxLanes")}
    if not any(value is not None for value in link.values()):
        return None
    below = []
    for key in ("generation", "max_generation"):
        link[key] = _text(link[key])
    for key in ("lanes", "max_lanes"):
        if not isinstance(link[key], int) or isinstance(link[key], bool):
            link[key] = None
    current, maximum = GEN_NUMBER.get(link["generation"]), GEN_NUMBER.get(link["max_generation"])
    if current and maximum and current < maximum:
        below.append(f"{link['generation']} of {link['max_generation']}")
    if isinstance(link["lanes"], int) and isinstance(link["max_lanes"], int) and 0 < link["lanes"] < link["max_lanes"]:
        below.append(f"x{link['lanes']} of x{link['max_lanes']}")
    link["below_max"] = below
    return link


def _hex(value):
    return value.lower() if isinstance(value, str) else value


def pcie_inventory(client, max_age=0):
    """PCIe devices, their functions and link state, slots, and the sensors tied to them."""
    devices, seen = [], set()
    sources = []
    for system in client.systems(max_age):
        sources += [_id(link) for link in _items(system.get("PCIeDevices")) if _id(link)]
    for chassis in client.chassis(max_age):
        if _id(chassis.get("PCIeDevices")):
            sources += [_id(member) for member in
                        _items(_obj(client.linked(chassis, "PCIeDevices", max_age)).get("Members"))]
    for path in sources[:MAX_MEMBERS]:
        if not path or path in seen:
            continue
        seen.add(path)
        try:
            device = client.get(path, max_age)
        except IpmiError as error:
            if error.kind == "unsupported":
                continue
            raise
        entry = {"id": path, "name": device.get("Name") or device.get("Id"), "type": device.get("DeviceType"),
                 "manufacturer": device.get("Manufacturer"), "model": device.get("Model"),
                 "part_number": device.get("PartNumber"), "serial": device.get("SerialNumber"),
                 "firmware": device.get("FirmwareVersion"), "status": health(device.get("Status")),
                 "link": _link(device.get("PCIeInterface")), "functions": []}
        slot = device.get("Slot")
        if isinstance(slot, dict):
            location = _obj(_obj(slot.get("Location")).get("PartLocation"))
            entry["slot"] = {"type": slot.get("SlotType"), "lanes": slot.get("Lanes"),
                             "label": location.get("ServiceLabel")}
        functions = device.get("PCIeFunctions")
        if _id(functions):
            for function in client.members(_id(functions), max_age):
                entry["functions"].append({
                    "id": function.get("Id"), "class": function.get("DeviceClass"),
                    "type": function.get("FunctionType"),
                    "vendor_id": _hex(function.get("VendorId")), "device_id": _hex(function.get("DeviceId")),
                    "subsystem_vendor_id": _hex(function.get("SubsystemVendorId")),
                    "subsystem_id": _hex(function.get("SubsystemId")),
                    "status": health(function.get("Status"))})
        metrics = client.linked(device, "EnvironmentMetrics", max_age)
        if metrics:
            reading = _obj(metrics.get("TemperatureCelsius")).get("Reading")
            power = _obj(metrics.get("PowerWatts")).get("Reading")
            entry["metrics"] = {key: value for key, value in (("temperature_c", reading), ("power_w", power))
                                if isinstance(value, (int, float)) and not isinstance(value, bool)
                                if value is not None}
        devices.append({key: value for key, value in entry.items() if value not in (None, [], {})})
    sensors = [sensor for sensor in read_sensors(client, max_age)
               if sensor.get("context") in PCIE_CONTEXTS or
               any(re.search(r"/PCIe(Devices|Slots)(/|$)", related) for related in sensor.get("related", []))]
    return devices, sensors


# --- event log -----------------------------------------------------------------

SEVERITY = {"ok": "ok", "warning": "warning", "critical": "critical"}


def read_event_log(client, last=50):
    """Entries of the first manager log service that has any (SEL on most BMCs)."""
    for manager in client.managers():
        services = client.linked(manager, "LogServices")
        if not services:
            continue
        links = [_id(member) for member in _items(services.get("Members"))]
        # The IPMI-style SEL first, then anything else.
        links.sort(key=lambda link: 0 if link and re.search(r"/(SEL|Sel|IPMI|Log1)$", link) else 1)
        for link in links:
            if not link:
                continue
            service = client.get(link)
            entries_link = _id(service.get("Entries"))
            if not entries_link:
                continue
            collection = client.get(entries_link)
            members = _items(collection.get("Members"))
            events = []
            for item in members[-int(last):] if members and "Message" in members[0] else []:
                events.append(_event(item))
            if not events and members:
                for link_ in members[-int(last):]:
                    if _id(link_):
                        events.append(_event(client.get(_id(link_))))
            count = collection.get("Members@odata.count")
            return {"entries": count if isinstance(count, int) and not isinstance(count, bool) else len(members),
                    "percent_used": None,
                    "overflow": None,
                    "last_add_time": events[-1]["date"] if events else None, "events": events, "log": link}
    raise IpmiError("Redfish lists no log service with entries", "unsupported")


def _event(item):
    created = _text(item.get("Created")) or ""
    date, _, clock = created.partition("T")
    return {"id": _text(item.get("Id")), "date": date, "time": clock[:8], "sensor": _text(item.get("SensorType")) or "",
            "event": _text(item.get("Message")) or "", "severity": SEVERITY.get(str(item.get("Severity")).lower())}


# --- virtual media -------------------------------------------------------------

def virtual_media_members(client):
    """The VirtualMedia resources: under the first manager that lists any (most BMCs), else under
    the first system (Redfish 2021.1 and later may put them there)."""
    owners = client.managers() + client.systems()
    for owner in owners:
        link = _id(owner.get("VirtualMedia"))
        if link:
            members = [member for member in client.members(link) if _id(member)]
            if members:
                return members
    raise IpmiError("this BMC's Redfish service has no VirtualMedia (some BMCs need a licence for it)",
                    "unsupported")


def _media_types(member):
    return [kind for kind in member.get("MediaTypes") if isinstance(kind, str)] \
        if isinstance(member.get("MediaTypes"), list) else []


def _cd_member(members):
    """The virtual CD/DVD drive: by MediaTypes, else by its Id, else the first device."""
    for member in members:
        if any(kind in ("CD", "DVD") for kind in _media_types(member)):
            return member
    for member in members:
        if re.search(r"cd|dvd", _text(member.get("Id")) or "", re.IGNORECASE):
            return member
    return members[0]


def _media_entry(member):
    image = _text(member.get("Image")) or None
    inserted = member.get("Inserted")
    return {"id": _text(member.get("Id")), "name": _text(member.get("Name")),
            "media_types": _media_types(member),
            "image": image, "image_name": _text(member.get("ImageName")),
            # Some BMCs leave Inserted null: then an image means inserted.
            "inserted": inserted if isinstance(inserted, bool) else bool(image),
            "connected_via": _text(member.get("ConnectedVia")),
            "write_protected": member.get("WriteProtected") if isinstance(member.get("WriteProtected"), bool)
            else None}


def virtual_media_status(client):
    return {"method": "redfish", "devices": [_media_entry(member) for member in virtual_media_members(client)]}


def _action_target(member, name):
    target = _text(_obj(_obj(member.get("Actions")).get(name)).get("target"))
    return target if target and target.startswith("/") else None


def insert_media(client, image):
    """Insert `image` (vmedia.parse_image) into the virtual CD drive: the standard InsertMedia
    action, or a PATCH of Image on services that predate it. Refused while another image is in."""
    member = _cd_member(virtual_media_members(client))
    path, before = _id(member), _media_entry(member)
    if before["inserted"]:
        if before["image"] == image["url"]:
            return {"method": "redfish", "device": before["id"], "image": image["url"], "inserted": True,
                    "note": "this image was already inserted"}
        raise IpmiError(f"virtual drive {before['id']} already holds {before['image']}; unmount it first", "busy")
    target = _action_target(member, "#VirtualMedia.InsertMedia")
    if target:
        body = {"Image": image["url"], "Inserted": True, "WriteProtected": True,
                "TransferProtocolType": image["protocol"]}
        try:
            client.post(target, body)
        except IpmiError as error:
            if error.kind != "invalid":
                raise
            # Older services reject the optional parameters; the image alone is enough for them.
            client.post(target, {"Image": image["url"]})
        reply = "InsertMedia accepted"
    else:
        client.patch(path, {"Image": image["url"], "Inserted": True})
        reply = "Image accepted"
    after = _media_entry(client.get(path))
    return {"method": "redfish", "device": before["id"], "image": image["url"], "inserted": after["inserted"],
            "bmc_reply": reply}


def eject_media(client):
    member = _cd_member(virtual_media_members(client))
    path, before = _id(member), _media_entry(member)
    if not before["inserted"]:
        return {"method": "redfish", "device": before["id"], "inserted": False, "note": "nothing was inserted"}
    target = _action_target(member, "#VirtualMedia.EjectMedia")
    if target:
        client.post(target, {})
        reply = "EjectMedia accepted"
    else:
        client.patch(path, {"Image": None, "Inserted": False})
        reply = "Image cleared"
    after = _media_entry(client.get(path))
    return {"method": "redfish", "device": before["id"], "ejected": before["image"], "inserted": after["inserted"],
            "bmc_reply": reply}


# --- the driver ------------------------------------------------------------------

class RedfishDriver:
    """A BMC driven over Redfish alone: power, boot, sensors, event log, inventory, identify, PCIe."""

    family = "redfish"
    description = "Redfish BMC (any vendor; standard DMTF properties only)"
    default_cipher = None
    fan_zones = ()

    def __init__(self, target, client=None, **_):
        self.target = target
        self.redfish = client or RedfishClient(target)
        self.ipmi = None

    def capabilities(self):
        return {"power": True, "boot_device": True, "sensors": True, "event_log": True, "inventory": True,
                "identify": True, "serial_console": False, "bmc_reset": False, "raw": False, "users": False,
                "lan_config": False, "fan_mode": False, "fan_duty": False, "screenshot": False, "pcie": True,
                "virtual_media": True}

    def sensors(self, kind=None, thresholds=True, max_age=0):
        sensors = read_sensors(self.redfish, max_age)
        return [sensor for sensor in sensors if sensor["kind"] == kind] if kind else sensors

    def power_state(self):
        return str(self.redfish.system().get("PowerState") or "unknown").lower()

    def chassis_status(self):
        system = self.redfish.system()
        state = health(system.get("Status"))
        result = {"power": str(system.get("PowerState") or "unknown").lower(), "health": state}
        chassis = self.redfish.chassis()
        if chassis:
            intrusion = _text(_obj(chassis[0].get("PhysicalSecurity")).get("IntrusionSensor"))
            if intrusion:
                result["chassis_intrusion"] = intrusion not in ("Normal",)
        result["system_fault"] = state in ("warning", "critical") or None
        return result

    def event_log(self, last=50):
        return read_event_log(self.redfish, last)

    def inventory(self):
        system = self.redfish.system()
        managers = self.redfish.managers()
        manager = managers[0] if managers else {}
        return {"bmc": {"firmware": manager.get("FirmwareVersion"), "manufacturer": manager.get("Manufacturer"),
                        "product": manager.get("Model")},
                "fru": {key: value for key, value in (
                    ("Product Manufacturer", system.get("Manufacturer")), ("Product Name", system.get("Model")),
                    ("Product Serial", system.get("SerialNumber")), ("Product Part Number", system.get("PartNumber")),
                    ("Product Version", system.get("BiosVersion"))) if value}}

    def board_name(self, inventory=None):
        return (inventory or self.inventory())["fru"].get("Product Name")

    def boot_device(self):
        boot = _obj(self.redfish.system().get("Boot"))
        return {"device": boot.get("BootSourceOverrideTarget"), "flags": [boot.get("BootSourceOverrideMode")]
                if boot.get("BootSourceOverrideMode") else [],
                "valid": boot.get("BootSourceOverrideEnabled") in ("Once", "Continuous")}

    def _reset_action(self):
        system = self.redfish.system()
        action = _obj(_obj(system.get("Actions")).get("#ComputerSystem.Reset"))
        target = _text(action.get("target"))
        if not target or not target.startswith("/"):
            raise IpmiError("this BMC offers no ComputerSystem.Reset action", "unsupported")
        allowed = action.get("ResetType@Redfish.AllowableValues")
        info_link = _text(action.get("@Redfish.ActionInfo"))
        if allowed is None and info_link and info_link.startswith("/"):
            try:
                info = self.redfish.get(info_link)
                for parameter in _items(info.get("Parameters")):
                    if parameter.get("Name") == "ResetType":
                        allowed = parameter.get("AllowableValues")
            except IpmiError:
                allowed = None
        if allowed is not None:
            # A list of names, or nothing usable: then send the first choice and let the BMC decide.
            allowed = [value for value in allowed if isinstance(value, str)] if isinstance(allowed, list) else None
        return system, target, allowed

    def power(self, action):
        if action not in RESET_TYPES:
            raise IpmiError(f"power action must be one of {', '.join(RESET_TYPES)}", "invalid")
        system, target, allowed = self._reset_action()
        choices = [kind for kind in RESET_TYPES[action] if allowed is None or kind in allowed]
        if not choices:
            raise IpmiError(f"this BMC allows {', '.join(allowed)}; none of them does {action}", "unsupported")
        before = str(system.get("PowerState") or "unknown").lower()
        self.redfish.post(target, {"ResetType": choices[0]})
        return {"action": action, "power_before": before, "bmc_reply": f"ResetType {choices[0]} accepted"}

    def set_boot_device(self, device, persistent=False, efi=False):
        if device not in BOOT_TARGETS:
            raise IpmiError(f"boot device must be one of {', '.join(BOOT_TARGETS)}", "invalid")
        boot = {"BootSourceOverrideTarget": BOOT_TARGETS[device],
                "BootSourceOverrideEnabled": "Disabled" if device == "none" else
                "Continuous" if persistent else "Once"}
        if efi:
            boot["BootSourceOverrideMode"] = "UEFI"
        self.redfish.patch(_id(self.redfish.system()) or "/redfish/v1/Systems/1", {"Boot": boot})
        return {"device": device, "persistent": persistent, "efi": efi, "bmc_reply": "Boot override accepted"}

    def identify(self, seconds=15, force=False):
        system = self.redfish.system()
        path = _id(system)
        if "LocationIndicatorActive" in system:
            self.redfish.patch(path, {"LocationIndicatorActive": bool(force or seconds)})
        else:
            self.redfish.patch(path, {"IndicatorLED": "Lit" if force else "Blinking" if seconds else "Off"})
        note = "Redfish has no timed blink; the LED stays on until turned off (seconds=0)" if seconds and not force \
            else None
        return {"bmc_reply": "Indicator change accepted", **({"note": note} if note else {})}

    def pcie(self, max_age=0, events=50, sensors=None, event_log=None):
        import pcie
        return pcie.collect(self, max_age=max_age, events=events, event_log=event_log)

    def virtual_media_status(self):
        return virtual_media_status(self.redfish)

    def mount_virtual_media(self, image):
        return insert_media(self.redfish, image)

    def unmount_virtual_media(self):
        return eject_media(self.redfish)
