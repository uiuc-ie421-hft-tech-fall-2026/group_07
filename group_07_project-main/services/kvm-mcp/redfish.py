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
same code works on any vendor, at the cost of OEM-only details. The one exception
is Supermicro's OEM virtual media for Redfish 1.0 firmware (X10: VM1/CfgCD), which
only the Supermicro driver uses.
"""

import base64
import json
import re
import time
from urllib.parse import urljoin, urlsplit

from ipmi import IpmiError
import vmedia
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
# Redfish cannot distinguish `safe` from `disk` on readback: both are Hdd. Unknown future
# values stay in device_label with device null rather than being guessed.
BOOT_TARGET_DEVICES = {"None": "none", "Pxe": "pxe", "Hdd": "disk", "Diags": "diag", "Cd": "cdrom",
                       "BiosSetup": "bios", "Floppy": "floppy"}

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
        self.read_redirects = {}

    def _send(self, path, body=None, method=None, extra_headers=None, reply_headers=None):
        requested_path = path
        headers = dict(self.headers)
        headers.update(extra_headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        # Older Supermicro firmware redirects each collection and resource to
        # its trailing-slash URL. web.Session deliberately never follows redirects,
        # so follow only same-origin GET redirects here, without sending credentials
        # to another host or replaying a write against a new URL.
        for redirects in range(5):
            try:
                status, response_headers, payload = self.session.request(path, data, headers=headers, method=method)
            except web.WebError as error:
                raise IpmiError(f"Redfish: {error}", "unreachable") from error
            if status not in (301, 302, 303, 307, 308):
                break
            if data is not None or method not in (None, "GET"):
                raise IpmiError(f"Redfish {method or 'POST'} {path} redirected a write", "write_redirect")
            location = next((value for key, value in response_headers.items()
                             if str(key).lower() == "location"), None)
            source = urlsplit(self.base + path)
            destination = urlsplit(urljoin(self.base + path, location or ""))
            if (not location or destination.scheme != source.scheme or
                    destination.netloc.lower() != source.netloc.lower() or not destination.path.startswith("/")):
                raise IpmiError(f"Redfish GET {path} redirected outside its BMC", "failed")
            path = destination.path + ("?" + destination.query if destination.query else "")
        else:
            raise IpmiError("Redfish GET redirected too many times", "failed")
        if path != requested_path:
            self.read_redirects[requested_path] = path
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

    def get_with_headers(self, path):
        """(resource, response headers) from a fresh GET, for callers that need validator metadata."""
        headers = {}
        value = self._send(path, reply_headers=headers)
        if not isinstance(value, dict):
            raise IpmiError(f"Redfish returned something other than an object for {path}", "failed")
        self.cache[path] = (time.monotonic(), value)
        return value, headers

    def get(self, path, max_age=0):
        """GET one resource. With max_age, reuse a copy fetched at most that many seconds ago."""
        cached = self.cache.get(path)
        if max_age and cached and time.monotonic() - cached[0] <= max_age:
            return cached[1]
        value, _ = self.get_with_headers(path)
        return value

    def post(self, path, body):
        return self._send(path, body)

    def etag(self, path):
        """The resource's current ETag: the ETag header of a fresh GET, else its @odata.etag."""
        headers = {}
        value = self._send(path, reply_headers=headers)
        tag = headers.get("etag") or (value.get("@odata.etag") if isinstance(value, dict) else None)
        return tag if isinstance(tag, str) and tag else None

    def patch(self, path, body, if_match=None):
        """PATCH a resource. With `if_match`, send exactly that validator and never replace it with a
        fresher one: a caller that reviewed a snapshot must win or lose against that snapshot, never
        overwrite a concurrent change by accident. Without one, keep the legacy Redfish fallback of
        adding If-Match only when the BMC asks for it (HTTP 428), using a fresh ETag or *; callers with
        no reviewed snapshot have no stronger version to bind to.

        Try the collection's spelling first. Only when the BMC redirects that write may a prior safe
        GET's same-origin canonical spelling be used as the fallback."""
        canonical = self.read_redirects.get(path)
        attempts = [path]
        if canonical and canonical != path:
            attempts.append(canonical)
        anchored = {"If-Match": if_match} if if_match else None
        for index, attempt in enumerate(attempts):
            try:
                return self._send(attempt, body, method="PATCH", extra_headers=anchored)
            except IpmiError as error:
                if error.kind == "write_redirect" and index + 1 < len(attempts):
                    continue
                if error.kind != "precondition" or anchored:
                    raise
            self.cache.pop(attempt, None)
            return self._send(attempt, body, method="PATCH",
                              extra_headers={"If-Match": self.etag(attempt) or "*"})
        raise AssertionError("unreachable")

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
                    "percent_used": None, "source": "redfish",
                    "overflow": None,
                    "last_add_time": events[-1]["date"] if events else None, "events": events, "log": link}
    raise IpmiError("Redfish lists no log service with entries", "unsupported")


def _event(item):
    created = _text(item.get("Created")) or ""
    date, _, clock = created.partition("T")
    return {"id": _text(item.get("Id")), "date": date, "time": clock[:8], "ts": created,
            "sensor": _text(item.get("SensorType")) or "",
            "event": _text(item.get("Message")) or "", "severity": SEVERITY.get(str(item.get("Severity")).lower())}


# --- virtual media -------------------------------------------------------------

MEDIA_READ_ERROR = "_kvm_read_error"


def _unreadable_media_member(path, error):
    """A collection member whose own resource cannot be read: unknown, never an empty drive."""
    name = path.rstrip("/").rsplit("/", 1)[-1] or path
    kinds = ["CD"] if re.search(r"cd", name, re.IGNORECASE) else \
        ["DVD"] if re.search(r"dvd", name, re.IGNORECASE) else []
    return {"@odata.id": path, "Id": name, "MediaTypes": kinds, MEDIA_READ_ERROR: str(error)}


def virtual_media_members(client):
    """The VirtualMedia resources: under the first manager that lists any (most BMCs), else under
    the first system (Redfish 2021.1 and later may put them there).

    The collection link is the member's authoritative path. It is kept even when the member body
    (after one of the trailing-slash redirects old firmware uses) names another spelling, so the
    next read or write asks for the same device the collection linked. A linked member that cannot
    be read stays in the result as an unavailable device rather than disappearing as an empty one."""
    def owners():
        yield from client.managers()
        yield from client.systems()

    for owner in owners():
        link = _id(owner.get("VirtualMedia"))
        if not link:
            continue
        try:
            collection = client.get(link)
        except IpmiError as error:
            if error.kind == "unsupported":
                continue
            raise
        members = []
        for item in _items(collection.get("Members"))[:MAX_MEMBERS]:
            path = _id(item)
            if not path:
                continue
            try:
                member = client.get(path)
            except IpmiError as error:
                if error.kind not in ("unsupported", "invalid", "failed"):
                    raise
                member = _unreadable_media_member(path, error)
            member = dict(member)
            member["@odata.id"] = path
            members.append(member)
        if members:
            return members
    raise IpmiError("this BMC's Redfish service has no VirtualMedia (some BMCs need a licence for it)",
                    "unsupported")


def _media_types(member):
    return [kind for kind in member.get("MediaTypes") if isinstance(kind, str)] \
        if isinstance(member.get("MediaTypes"), list) else []


def _media_identifier(member):
    return _text(member.get("Id")) or (_id(member) or "").rstrip("/").rsplit("/", 1)[-1] or None


def _cd_member(members):
    """The virtual CD/DVD drive: by MediaTypes, else by its Id or resource name, else the first device."""
    for member in members:
        if any(kind in ("CD", "DVD") for kind in _media_types(member)):
            return member
    for member in members:
        if re.search(r"cd|dvd", _media_identifier(member) or "", re.IGNORECASE):
            return member
    return members[0]


def _media_entry(member):
    image = _text(member.get("Image")) or None
    inserted, state, reason = vmedia.insertion_state(member.get("Inserted"), image,
                                                     inserted_present="Inserted" in member)
    entry = {"id": _media_identifier(member), "name": _text(member.get("Name")),
             "media_types": _media_types(member),
             "image": image, "image_name": _text(member.get("ImageName")),
             "inserted": inserted,
             "connected_via": _text(member.get("ConnectedVia")),
             "write_protected": member.get("WriteProtected") if isinstance(member.get("WriteProtected"), bool)
             else None}
    resource = _id(member)
    if resource:
        entry["resource"] = resource
    read_error = _text(member.get(MEDIA_READ_ERROR))
    if read_error:
        entry["inserted"] = None
        state, reason = "unavailable", "the collection links this device, but reading it failed: " + read_error
    if state:
        entry["state"] = state
        entry["state_reason"] = reason
    return entry


def virtual_media_status(client):
    return {"method": "redfish", "devices": [_media_entry(member) for member in virtual_media_members(client)]}


def _action_target(member, name):
    target = _text(_obj(_obj(member.get("Actions")).get(name)).get("target"))
    return target if target and target.startswith("/") else None


def _media_wait(client, path, inserted, wait, poll):
    deadline = time.monotonic() + wait
    while True:
        # GET is fresh by default; discard any status cached before the action.
        client.cache.pop(path, None)
        after = _media_entry(client.get(path))
        if after["inserted"] == inserted or time.monotonic() >= deadline:
            return after
        time.sleep(poll)


def _uncertain_insertion(device, action):
    reason = device.get("state_reason") or "the BMC did not report a boolean Inserted state"
    return IpmiError(f"virtual drive {device.get('id')} insertion state is {device.get('state') or 'uncertain'} "
                     f"({reason}); refusing to {action}", "unavailable")


def insert_media(client, image, wait=30, poll=1.0):
    """Insert `image` (vmedia.parse_image) into the virtual CD drive: the standard InsertMedia
    action, or a PATCH of Image on services that predate it. Refused while another image is in."""
    member = _cd_member(virtual_media_members(client))
    path, before = _id(member), _media_entry(member)
    if before["inserted"] is None:
        raise _uncertain_insertion(before, "insert media")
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
    after = _media_wait(client, path, True, wait, poll)
    if after["inserted"] is None:
        raise _uncertain_insertion(after, "confirm the accepted InsertMedia")
    if not after["inserted"]:
        raise IpmiError("the BMC accepted InsertMedia but still reports no mounted CD", "failed")
    return {"method": "redfish", "device": before["id"], "image": image["url"], "inserted": after["inserted"],
            "bmc_reply": reply}


def eject_media(client, wait=30, poll=1.0):
    member = _cd_member(virtual_media_members(client))
    path, before = _id(member), _media_entry(member)
    if before["inserted"] is None:
        raise _uncertain_insertion(before, "eject media")
    if not before["inserted"]:
        return {"method": "redfish", "device": before["id"], "inserted": False, "note": "nothing was inserted"}
    target = _action_target(member, "#VirtualMedia.EjectMedia")
    if target:
        client.post(target, {})
        reply = "EjectMedia accepted"
    else:
        client.patch(path, {"Image": None, "Inserted": False})
        reply = "Image cleared"
    after = _media_wait(client, path, False, wait, poll)
    if after["inserted"] is None:
        raise _uncertain_insertion(after, "confirm the accepted EjectMedia")
    if after["inserted"]:
        raise IpmiError("the BMC accepted EjectMedia but still reports a mounted CD", "failed")
    return {"method": "redfish", "device": before["id"], "ejected": before["image"], "inserted": after["inserted"],
            "bmc_reply": reply}


# --- Supermicro OEM virtual media (Redfish 1.0 firmware, X10) ----------------------
#
# Confirmed by Supermicro FAQ 32432 and FAQ 33539 (read 2026-12-15): BMC firmware with Redfish 1.0,
# and every X10 board, has no /redfish/v1/Managers/1/VirtualMedia; it has /redfish/v1/Managers/1/VM1
# instead, where VM1/CfgCD "configure[s] ISO image settings: host, path, username and password",
# VM1/CfgCD/Actions/IsoConfig.Mount mounts the image and VM1/CfgCD/Actions/IsoConfig.UnMount
# unmounts it, and VM1/CD<n>, VM1/Floppy<n> and VM1/USB<n> are the mounted devices.
#
# The FAQs give no methods, JSON bodies or status fields. ASSUMED here, to be checked on the X10DRU
# (plans/USER-TODO.md): the settings are PATCHed as Host, Path, Username and Password (the casing of
# names the CfgCD resource itself shows wins); the actions are POSTed with an empty object; Path is
# \SHARE\FILE.iso (vmedia.x10_share); a mounted CD shows as a VM1/CD<n> member. Because such a member
# exists only while mounted, its presence is inserted evidence unless a boolean Inserted says otherwise;
# missing, malformed or self-contradictory fields are uncertainty, never proof of an empty drive.

SMC_VM1 = "/redfish/v1/Managers/1/VM1"
SMC_CFGCD = SMC_VM1 + "/CfgCD"
SMC_SETTINGS = ("Host", "Path", "Username", "Password")
SMC_VMEDIA_WAIT_S = 30
SMC_VMEDIA_POLL_S = 1.0


def _smc_names(config):
    """The BMC's own spelling of Host, Path, Username and Password (e.g. User, UserName)."""
    names = {name: name for name in SMC_SETTINGS}
    for key in config:
        lower = str(key).lower()
        if lower in ("host", "path", "password"):
            names[lower.capitalize()] = key
        elif lower in ("username", "user"):
            names["Username"] = key
    return names


def _smc_config(client):
    """VM1/CfgCD; 404 (no such resource) is `unsupported`."""
    try:
        return client.get(SMC_CFGCD)
    except IpmiError as error:
        if error.kind == "unsupported":
            raise IpmiError("this BMC's Redfish service has neither the standard VirtualMedia nor Supermicro's "
                            f"{SMC_CFGCD}", "unsupported") from error
        raise


def _smc_url(config):
    names = _smc_names(config)
    host, path = _text(config.get(names["Host"])), _text(config.get(names["Path"]))
    if not host or not path:
        return None
    return "smb://" + host + path.replace("\\", "/")


def _smc_device(member, resource=None):
    """One VM1 device -> the status entry. Values of keys with "password" in them never leave here."""
    image = _text(member.get("Image")) or _text(member.get("ImageName"))
    inserted, state, reason = vmedia.insertion_state(
        member.get("Inserted"), image, inserted_present="Inserted" in member,
        presence_implies_inserted=True, image_field_present="Image" in member or "ImageName" in member)
    path = resource or _id(member)
    identifier = _text(member.get("Id")) or (path or "").rstrip("/").rsplit("/", 1)[-1] or None
    entry = {"id": identifier, "media_types": ["CD"], "inserted": inserted, "image": image,
             "bmc_fields": sorted(str(key) for key in member if not str(key).startswith("@"))}
    if path:
        entry["resource"] = path
    if state:
        entry["state"] = state
        entry["state_reason"] = reason
    return entry


def _smc_unavailable_device(path, error, identifier=None, reason=None):
    name = identifier or path.rstrip("/").rsplit("/", 1)[-1] or "CD"
    return {"id": name, "media_types": ["CD"], "inserted": None, "image": None,
            "resource": path, "state": "unavailable",
            "state_reason": reason or f"the VM1 collection links {path}, but reading it failed: {error}",
            "bmc_fields": []}


def _smc_devices(client):
    try:
        collection = client.get(SMC_VM1)
    except IpmiError as error:
        if error.kind != "unsupported":
            raise
        return [_smc_unavailable_device(SMC_VM1, error, identifier="CD",
                                        reason=f"the VM1 device collection could not be read: {error}")]
    devices = []
    for link in _items(collection.get("Members"))[:MAX_MEMBERS]:
        path = _id(link)
        if not path or not re.search(r"/CD\d*/?$", path, re.IGNORECASE):
            continue
        client.cache.pop(path, None)
        try:
            member = client.get(path)
        except IpmiError as error:
            if error.kind not in ("unsupported", "invalid", "failed"):
                raise
            devices.append(_smc_unavailable_device(path, error))
            continue
        devices.append(_smc_device(member, resource=path))
    return devices


def _smc_state(client):
    client.cache.pop(SMC_CFGCD, None)
    client.cache.pop(SMC_VM1, None)
    config = _smc_config(client)
    devices = _smc_devices(client)
    names = _smc_names(config)
    share = {"image": _smc_url(config), "user_set": bool(_text(config.get(names["Username"])))}
    return config, devices, share


def _smc_inserted(devices):
    """True when any CD is positively inserted, False when every CD is positively empty, else None."""
    if any(device.get("inserted") is True for device in devices):
        return True
    if any(device.get("inserted") is not False for device in devices):
        return None
    return False


def _smc_uncertain(devices):
    return next((device for device in devices if device.get("inserted") is not False), devices[0])


def _smc_action(config, name):
    target = _text(_obj(_obj(config.get("Actions")).get("#IsoConfig." + name)).get("target"))
    return target if target and target.startswith("/") else f"{SMC_CFGCD}/Actions/IsoConfig.{name}"


def _smc_wait(client, inserted, wait, poll):
    deadline = time.monotonic() + (SMC_VMEDIA_WAIT_S if wait is None else wait)
    while True:
        config, devices, share = _smc_state(client)
        if _smc_inserted(devices) == inserted or time.monotonic() >= deadline:
            return config, devices, share
        time.sleep(poll)


def _scrub(error, secret):
    """The same IpmiError without `secret` in its message or detail (a BMC may echo a request back)."""
    if not secret or (secret not in str(error) and secret not in str(error.detail or "")):
        return error
    return IpmiError(str(error).replace(secret, "(removed)"), error.kind,
                     str(error.detail).replace(secret, "(removed)") if error.detail else error.detail)


def smc_virtual_media_status(client):
    _, devices, share = _smc_state(client)
    return {"method": "redfish-smc-oem", "devices": devices or [{"id": "CD", "media_types": ["CD"],
                                                                "inserted": False, "image": None}],
            "share": share}


def smc_insert_media(client, image, wait=None, poll=SMC_VMEDIA_POLL_S):
    """Store the share in VM1/CfgCD and run IsoConfig.Mount. The share's user name and password come
    from the target's vmedia_user / vmedia_password (bmc-targets.ini), never from the image URL; with
    none set the BMC logs in as a guest. Neither is returned, logged or put in an error."""
    import vmedia
    try:
        host, path = vmedia.x10_share(image)
    except vmedia.ImageError as error:
        raise IpmiError(str(error), "invalid") from error
    wanted = "smb://" + host + path.replace("\\", "/")
    config, devices, share = _smc_state(client)
    inserted = _smc_inserted(devices)
    if inserted is None:
        raise _uncertain_insertion(_smc_uncertain(devices), "insert media")
    if inserted:
        if share["image"] == wanted:
            return {"method": "redfish-smc-oem", "image": wanted, "inserted": True,
                    "note": "this image was already inserted"}
        raise IpmiError(f"the BMC's virtual CD already holds {share['image'] or 'an image'}; unmount it first", "busy")
    user = client.target.get("vmedia_user") or ""
    password = client.target.get("vmedia_password") or ""
    names = _smc_names(config)
    settings = {names["Host"]: host, names["Path"]: path, names["Username"]: user, names["Password"]: password}
    try:
        client.patch(SMC_CFGCD, settings)
        client.post(_smc_action(config, "Mount"), {})
    except IpmiError as error:
        raise _scrub(error, password) from None
    _, devices, share = _smc_wait(client, True, wait, poll)
    inserted = _smc_inserted(devices)
    if inserted is None:
        raise _uncertain_insertion(_smc_uncertain(devices), "confirm the accepted IsoConfig.Mount")
    if not inserted:
        raise IpmiError("the BMC accepted the image settings and IsoConfig.Mount, but reports no mounted CD. It "
                        "mounts the share itself: check that the share lets the BMC in (as a guest, or as the "
                        "target's vmedia_user), that the file exists, and the BMC's own Virtual Media page",
                        "failed")
    return {"method": "redfish-smc-oem", "image": wanted, "inserted": True, "user_set": bool(user),
            "bmc_reply": "IsoConfig.Mount accepted"}


def smc_eject_media(client, wait=None, poll=SMC_VMEDIA_POLL_S):
    config, devices, share = _smc_state(client)
    inserted = _smc_inserted(devices)
    if inserted is None:
        raise _uncertain_insertion(_smc_uncertain(devices), "eject media")
    if not inserted:
        return {"method": "redfish-smc-oem", "inserted": False, "note": "nothing was inserted"}
    client.post(_smc_action(config, "UnMount"), {})
    _, devices, _ = _smc_wait(client, False, wait, poll)
    inserted = _smc_inserted(devices)
    if inserted is None:
        raise _uncertain_insertion(_smc_uncertain(devices), "confirm the accepted IsoConfig.UnMount")
    if inserted:
        raise IpmiError("the BMC still reports a mounted CD after IsoConfig.UnMount", "failed")
    return {"method": "redfish-smc-oem", "ejected": share["image"], "inserted": False,
            "bmc_reply": "IsoConfig.UnMount accepted"}


def smc_prefers_oem(client, board=None, redfish_version=None):
    """Whether to try the OEM VM1 interface before the standard one: an X10 board (FAQ 33539: X10 has no
    VirtualMedia URIs), or Redfish 1.0 firmware (FAQ 32432). The board comes from detection; without it,
    the Redfish system and chassis Model and the service root's RedfishVersion are read."""
    from supermicro import board_generation
    if board is None:
        for resource in (client.systems(max_age=300) + client.chassis(max_age=300)):
            if board_generation(_text(resource.get("Model")))[1] is not None:
                board = resource["Model"]
                break
    if board is not None and board_generation(board)[1] is not None:
        return board_generation(board) == ("X", 10)
    if redfish_version is None:
        try:
            redfish_version = _text(client.get("/redfish/v1", max_age=300).get("RedfishVersion"))
        except IpmiError:
            redfish_version = None
    return bool(redfish_version) and re.match(r"1\.0(\.|$)", redfish_version) is not None


def smc_interface(client, prefer_oem=False):
    """"standard" or "oem": which virtual media interface this Supermicro BMC has. The standard
    VirtualMedia collection wins when it has members, unless `prefer_oem`; the OEM VM1/CfgCD is used
    when the standard one is missing or empty (or first, when `prefer_oem`). The choice is made before
    anything is changed, so a mount never goes to both."""
    def has_standard():
        try:
            virtual_media_members(client)
            return True
        except IpmiError as error:
            if error.kind != "unsupported":
                raise
            return False

    def has_oem():
        try:
            client.get(SMC_CFGCD)
            return True
        except IpmiError as error:
            if error.kind != "unsupported":
                raise
            return False

    probes = ((has_oem, "oem"), (has_standard, "standard")) if prefer_oem else \
        ((has_standard, "standard"), (has_oem, "oem"))
    for probe, name in probes:
        if probe():
            return name
    raise IpmiError("this BMC's Redfish service has neither the standard VirtualMedia (some BMCs need a licence "
                    f"for it) nor Supermicro's {SMC_CFGCD}", "unsupported")


def smc_virtual_media(client, operation, prefer_oem=False, interface=None):
    """Run `operation` ("status", ("insert", image) or "eject") on `interface` ("standard" or "oem"), or
    else on the one smc_interface picks."""
    table = {"standard": {"status": virtual_media_status, "insert": insert_media, "eject": eject_media},
             "oem": {"status": smc_virtual_media_status, "insert": smc_insert_media, "eject": smc_eject_media}}
    name, *args = operation if isinstance(operation, tuple) else (operation,)
    return table[interface or smc_interface(client, prefer_oem)][name](client, *args)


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
                "virtual_media": True, "service_inventory": True, "clock_inventory": True,
                "threshold_inventory": True, "storage_inventory": True, "power_inventory": True,
                "identity_policy": True, "post_codes": True, "kcs_control": False, "ssdp_state": True}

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
        return {"source": "redfish",
                "bmc": {"firmware": manager.get("FirmwareVersion"), "manufacturer": manager.get("Manufacturer"),
                        "product": manager.get("Model")},
                "fru": {key: value for key, value in (
                    ("Product Manufacturer", system.get("Manufacturer")), ("Product Name", system.get("Model")),
                    ("Product Serial", system.get("SerialNumber")), ("Product Part Number", system.get("PartNumber")),
                    ("Product Version", system.get("BiosVersion"))) if value}}

    def service_inventory(self):
        import service_inventory
        return service_inventory.collect_redfish(self.redfish)

    def ssdp_state(self):
        import kcs_ssdp_inventory
        return kcs_ssdp_inventory.collect_ssdp_redfish(self.redfish)

    def clock_inventory(self, include_details=False):
        import clock_inventory
        return clock_inventory.collect_redfish(self.redfish, include_details=include_details)

    def threshold_inventory(self):
        import threshold_inventory
        return threshold_inventory.collect_redfish(self.redfish)

    def storage_inventory(self):
        import storage_inventory
        return storage_inventory.collect_redfish(self.redfish)

    def power_inventory(self):
        import power_inventory
        return power_inventory.collect_redfish(self.redfish)

    def identity_policy(self):
        import identity_policy
        return identity_policy.collect_redfish(self.redfish)

    def post_codes(self):
        import post_codes
        return post_codes.collect_redfish(self.redfish)

    def board_name(self, inventory=None):
        return (inventory or self.inventory())["fru"].get("Product Name")

    def boot_device(self):
        boot = _obj(self.redfish.system().get("Boot"))
        target = _text(boot.get("BootSourceOverrideTarget"))
        enabled = _text(boot.get("BootSourceOverrideEnabled"))
        mode = _text(boot.get("BootSourceOverrideMode"))
        boot_mode = {"UEFI": "efi", "Legacy": "legacy"}.get(mode)
        return {"device": BOOT_TARGET_DEVICES.get(target), "device_label": target,
                "valid": enabled in ("Once", "Continuous"), "persistent": enabled == "Continuous",
                "efi": mode == "UEFI", "boot_mode": boot_mode,
                "flags": [mode] if mode else [], "settings": {"BootSourceOverrideEnabled": enabled}}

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

    def set_boot_device(self, device, persistent=False, efi=None):
        if device not in BOOT_TARGETS:
            raise IpmiError(f"boot device must be one of {', '.join(BOOT_TARGETS)}", "invalid")
        boot = {"BootSourceOverrideTarget": BOOT_TARGETS[device],
                "BootSourceOverrideEnabled": "Disabled" if device == "none" else
                "Continuous" if persistent else "Once"}
        # A disabled override has no boot mode of its own; do not assert one in this PATCH.
        # Both directions are explicit when the caller chose: without a Legacy PATCH a target
        # already in UEFI would keep booting UEFI even though the operator asked for legacy.
        # An absent preference (efi=None) asserts nothing, so an experimental PXE boot keeps
        # whatever mode the target already has instead of being forced to legacy.
        if device != "none" and efi is not None:
            boot["BootSourceOverrideMode"] = "UEFI" if efi else "Legacy"
        self.redfish.patch(_id(self.redfish.system()) or "/redfish/v1/Systems/1", {"Boot": boot})
        active = device != "none"
        return {"device": device, "persistent": persistent if active else False,
                "efi": bool(efi) if active else False,
                "bmc_reply": "Boot override accepted" if active else "Boot override disabled"}

    def identify(self, seconds=15, force=False):
        system = self.redfish.system()
        path = _id(system)
        if not path:
            # Unlike set_boot_device there is no safe fallback here: lighting the locator LED
            # on a guessed /redfish/v1/Systems/1 could point a technician at the wrong machine.
            raise IpmiError("the system resource has no @odata.id, so the locator LED cannot be PATCHed",
                            "failed")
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
