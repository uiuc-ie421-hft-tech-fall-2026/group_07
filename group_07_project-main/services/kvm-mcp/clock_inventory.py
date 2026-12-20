"""Read-only BMC clock, NTP and syslog inventory normalization.

The model keeps the BMC's own clock text separate from any normalized UTC instant.
Endpoint details are assembled only when the caller asks for the restricted view;
the general inventory carries counts and enablement, not destinations.
"""

from datetime import datetime, timezone, timedelta
import re
import time

from ipmi import IpmiError
import read_adapter


def _obj(value):
    return value if isinstance(value, dict) else {}


def _items(value):
    return value if isinstance(value, list) else []


def _text(value):
    return value if isinstance(value, str) and value.strip() else None


def _bool(value):
    return value if isinstance(value, bool) else None


def _port(value):
    if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 65535:
        return value
    if isinstance(value, str) and value.isdigit():
        number = int(value)
        return number if 1 <= number <= 65535 else None
    return None


def _offset_minutes(value):
    text = _text(value)
    if not text:
        return None
    if text == "Z":
        return 0
    match = re.fullmatch(r"([+-])(\d{2}):(\d{2})", text)
    if not match:
        return None
    sign, hours, minutes = match.groups()
    hours = int(hours)
    minutes = int(minutes)
    if hours > 23 or minutes > 59:
        return None
    total = hours * 60 + minutes
    return -total if sign == "-" else total


def _parse_clock(local_time, offset_text):
    """Return `(UTC ISO instant, qualification)` without discarding the local text."""
    text = _text(local_time)
    if not text:
        return None, "unqualified"
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None, "malformed"

    embedded_minutes = None
    if parsed.tzinfo is not None:
        embedded = parsed.utcoffset()
        embedded_minutes = int(embedded.total_seconds() // 60) if embedded is not None else None
    explicit_minutes = _offset_minutes(offset_text)
    if embedded_minutes is not None and explicit_minutes is not None and embedded_minutes != explicit_minutes:
        return None, "conflicting_offset"
    minutes = embedded_minutes if embedded_minutes is not None else explicit_minutes
    if minutes is None:
        return None, "unqualified"
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone(timedelta(minutes=minutes)))
    utc = parsed.astimezone(timezone.utc)
    timespec = "microseconds" if utc.microsecond else "seconds"
    instant = utc.isoformat(timespec=timespec).replace("+00:00", "Z")
    return instant, "normalized"


def normalize_clock(manager, observed_at=None):
    manager = _obj(manager)
    local_time = _text(manager.get("DateTime"))
    offset = _text(manager.get("DateTimeOffset"))
    instant, qualification = _parse_clock(local_time, offset)
    result = {
        "present": local_time is not None,
        "local_time": local_time,
        "offset": offset,
        "utc_instant": instant,
        "qualification": qualification,
        "clock_skew_seconds": None,
        "provenance": {
            "datetime": "Manager.DateTime" if local_time is not None else "absent",
            "offset": "Manager.DateTimeOffset" if offset is not None else "absent",
        },
    }
    if instant and isinstance(observed_at, (int, float)) and not isinstance(observed_at, bool):
        try:
            instant_seconds = datetime.fromisoformat(instant.replace("Z", "+00:00")).timestamp()
            result["clock_skew_seconds"] = round(instant_seconds - observed_at, 3)
        except (ValueError, OverflowError, OSError):
            pass
    return result


def normalize_ntp(network_protocol):
    network_protocol = _obj(network_protocol)
    ntp_present = isinstance(network_protocol.get("NTP"), dict)
    ntp = _obj(network_protocol.get("NTP"))
    servers_raw = ntp.get("NTPServers")
    servers = [value.strip() for value in _items(servers_raw) if isinstance(value, str) and value.strip()] \
        if isinstance(servers_raw, list) else []
    return {
        "present": ntp_present,
        "enabled": _bool(ntp.get("ProtocolEnabled")),
        "server_count": len(servers) if isinstance(servers_raw, list) else None,
    }, servers


def _destination(entry, position):
    if isinstance(entry, str):
        entry = {"Address": entry}
    entry = _obj(entry)
    index = entry.get("Index")
    if not (isinstance(index, int) and not isinstance(index, bool) and index >= 0):
        index = position
    address = next((_text(entry.get(key)) for key in ("Address", "Host", "Destination", "Server", "IP", "Ip")
                    if _text(entry.get(key))), None)
    protocol = _text(entry.get("Protocol") or entry.get("Transport"))
    return {
        "index": index,
        "enabled": _bool(entry.get("Enabled")),
    }, {
        "index": index,
        "enabled": _bool(entry.get("Enabled")),
        "address": address,
        "port": _port(entry.get("Port")),
        "protocol": protocol.lower() if protocol else None,
    }


def normalize_syslog(syslog):
    present = isinstance(syslog, dict)
    syslog = _obj(syslog)
    entries_raw = syslog.get("Servers") if isinstance(syslog.get("Servers"), list) else syslog.get("Destinations")
    entries = _items(entries_raw)
    summaries = []
    restricted = []
    for position, entry in enumerate(entries, 1):
        summary, detail = _destination(entry, position)
        summaries.append(summary)
        restricted.append(detail)
    enabled = _bool(syslog.get("Enabled"))
    return {
        "present": present,
        "enabled": enabled,
        "destination_count": len(entries) if isinstance(entries_raw, list) else None,
        "destinations": summaries,
        "inconsistent_flags": bool(enabled is False and any(item["enabled"] is True for item in summaries)),
    }, restricted


def normalize(manager, network_protocol=None, syslog=None, *, observed_at=None, include_details=False):
    clock = normalize_clock(manager, observed_at=observed_at)
    ntp, ntp_servers = normalize_ntp(network_protocol)
    syslog_summary, syslog_destinations = normalize_syslog(syslog)
    result = {"clock": clock, "ntp": ntp, "syslog": syslog_summary}
    if include_details:
        result["restricted"] = {
            "ntp": {"servers": ntp_servers},
            "syslog": {"destinations": syslog_destinations},
        }
    return result


def _optional_get(client, path, max_age=0):
    try:
        return client.get(path, max_age)
    except IpmiError as error:
        if error.kind == "unsupported":
            return None
        raise


def collect_redfish(client, *, include_details=False, max_age=0, observed_at=None):
    """Collect the standard Redfish clock/NTP fields and an explicitly modeled syslog object."""
    managers = client.managers(max_age)
    observed = time.time() if observed_at is None else observed_at
    if not managers:
        raise IpmiError("Redfish lists no manager", "unsupported")
    manager = managers[0]
    manager_path = manager.get("@odata.id")
    if not isinstance(manager_path, str) or not manager_path.startswith("/"):
        manager_path = None
    network_protocol = None
    if manager_path:
        network_protocol = _optional_get(client, manager_path.rstrip("/") + "/NetworkProtocol", max_age)

    syslog = manager.get("Syslog") if isinstance(manager.get("Syslog"), dict) else None
    if syslog is None:
        event_service = _optional_get(client, "/redfish/v1/EventService", max_age)
        if isinstance(_obj(event_service).get("Syslog"), dict):
            syslog = event_service["Syslog"]
    return normalize(manager, network_protocol, syslog,
                     observed_at=observed,
                     include_details=include_details)


CLOCK_ALLOWLIST = {
    "clock": {
        "present": True,
        "local_time": True,
        "offset": True,
        "utc_instant": True,
        "qualification": True,
        "clock_skew_seconds": True,
        "provenance": {"datetime": True, "offset": True},
    },
    "ntp": {"present": True, "enabled": True, "server_count": True},
    "syslog": {
        "present": True,
        "enabled": True,
        "destination_count": True,
        "destinations": [{"index": True, "enabled": True}],
        "inconsistent_flags": True,
    },
    "restricted": {
        "ntp": {"servers": [True]},
        "syslog": {"destinations": [{"index": True, "enabled": True, "address": True, "port": True, "protocol": True}]},
    },
}


def read_clock_inventory(driver, *, server, driver_family, include_details=False, permitted=True,
                         supported=None, clock=time.time):
    """Run the clock/destination inventory through the shared PAR02 read boundary."""
    if supported is None:
        supported = callable(getattr(driver, "clock_inventory", None))
        capabilities = getattr(driver, "capabilities", None)
        if supported and callable(capabilities):
            supported = bool(capabilities().get("clock_inventory"))
    return read_adapter.adapt_read(
        "clock_event_destinations",
        lambda: driver.clock_inventory(include_details=include_details),
        server=server,
        driver=driver_family,
        source="driver.clock_inventory",
        allowlist=CLOCK_ALLOWLIST,
        required=("clock.local_time",),
        permitted=permitted,
        supported=supported,
        clock=clock,
    )
