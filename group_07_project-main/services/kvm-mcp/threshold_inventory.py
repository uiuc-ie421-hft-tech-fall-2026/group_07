"""Read-only sensor-threshold inventory.

Each threshold is its own record preserving the sensor identifier, threshold
kind, unit, source path and whatever original timestamp the firmware publishes.
A valid zero stays numeric zero; a missing threshold stays `present: false`
with a null value — never a zero, never a copied measured reading. The measured
sensor value is carried alongside for orientation but never replaces the
threshold. Unsupported sources stay unsupported rather than empty.
"""

import time

from ipmi import IpmiError
import read_adapter


def _obj(value):
    return value if isinstance(value, dict) else {}


def _items(value):
    return value if isinstance(value, list) else []


def _text(value):
    return value if isinstance(value, str) and value.strip() else None


def _number(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    return None


# Redfish Sensors collection threshold member -> stable kind, plus the legacy
# Thermal/Power flat fields mapped onto the same kinds.
_COLLECTION_KINDS = {
    "UpperCaution": "upper_non_critical",
    "UpperCritical": "upper_critical",
    "UpperFatal": "upper_non_recoverable",
    "LowerCaution": "lower_non_critical",
    "LowerCritical": "lower_critical",
    "LowerFatal": "lower_non_recoverable",
}
_THERMAL_KINDS = {
    "UpperThresholdNonCritical": "upper_non_critical",
    "UpperThresholdCritical": "upper_critical",
    "UpperThresholdFatal": "upper_non_recoverable",
    "LowerThresholdNonCritical": "lower_non_critical",
    "LowerThresholdCritical": "lower_critical",
    "LowerThresholdFatal": "lower_non_recoverable",
}
_KIND_ORDER = tuple(_COLLECTION_KINDS.values())


def _record(sensor_id, sensor_name, unit, kind, raw_present, raw_value, source, timestamp, measured):
    value = _number(raw_value)
    return {
        "sensor_id": sensor_id,
        "sensor_name": sensor_name,
        "kind": kind,
        "present": bool(raw_present) and value is not None,
        "value": value,
        "unit": unit,
        "source": source,
        "firmware_time": timestamp,
        "measured_value": measured,
    }


def _timestamps(item):
    for key in ("ReadingTime", "ReadingDateTime", "Created", "Timestamp"):
        text = _text(item.get(key))
        if text:
            return text
    return None


def thresholds_from_collection(items, source_prefix):
    """The newer Chassis/<id>/Sensors collection members."""
    records = []
    for item in _items(items):
        if not isinstance(item, dict):
            continue
        sensor_id = _text(item.get("Id")) or _text(item.get("MemberId"))
        sensor_name = _text(item.get("Name")) or sensor_id
        unit = _text(item.get("ReadingUnits"))
        measured = _number(item.get("Reading"))
        timestamp = _timestamps(item)
        thresholds = _obj(item.get("Thresholds"))
        source = f"{source_prefix}/Thresholds" if sensor_id else source_prefix
        for member, kind in _COLLECTION_KINDS.items():
            entry = thresholds.get(member)
            present = isinstance(entry, dict) and "Reading" in entry
            raw = entry.get("Reading") if isinstance(entry, dict) else None
            records.append(_record(sensor_id, sensor_name, unit, kind, present, raw, source, timestamp, measured))
    return records


def thresholds_from_thermal_power(thermal, power, chassis="Chassis"):
    """The legacy Chassis Thermal/Power flat threshold fields."""
    records = []
    for section, items, reading_key, unit in (
            ("Temperatures", _items(_obj(thermal).get("Temperatures")), "ReadingCelsius", "degrees C"),
            ("Fans", _items(_obj(thermal).get("Fans")), "Reading", "RPM"),
            ("Voltages", _items(_obj(power).get("Voltages")), "ReadingVolts", "Volts")):
        for position, item in enumerate(items, 1):
            if not isinstance(item, dict):
                continue
            sensor_name = _text(item.get("Name")) or _text(item.get("FanName")) or f"{section} {position}"
            sensor_id = _text(item.get("MemberId")) or _text(item.get("Id")) or sensor_name
            measured = _number(item.get(reading_key))
            timestamp = _timestamps(item)
            source = f"{chassis}/{section}"
            item_unit = unit if section != "Fans" else (_text(item.get("ReadingUnits")) or unit)
            for member, kind in _THERMAL_KINDS.items():
                present = member in item
                records.append(_record(sensor_id, sensor_name, item_unit, kind, present,
                                       item.get(member), source, timestamp, measured))
    return records


def normalize(collection_items=None, thermal=None, power=None, *, collection_source="Chassis/Sensors",
              legacy=None, collection_groups=None):
    records = []
    sources = []
    groups = list(collection_groups or [])
    if collection_items:
        groups.append((collection_items, collection_source))
    for items, source in groups:
        records += thresholds_from_collection(items, source)
        if source not in sources:
            sources.append(source)
    pairs = list(legacy or [])
    if thermal is not None or power is not None:
        pairs.append((thermal, power))
    if pairs:
        for pair in pairs:
            legacy_thermal, legacy_power = pair[0], pair[1]
            chassis = pair[2] if len(pair) > 2 else "Chassis"
            records += thresholds_from_thermal_power(legacy_thermal, legacy_power, chassis)
        sources.append("Chassis/Thermal+Power")
    return {
        "record_count": len(records),
        "present_count": sum(1 for record in records if record["present"]),
        "zero_count": sum(1 for record in records if record["present"] and record["value"] == 0),
        "records": records,
        "sources": sources,
    }


def collect_redfish(client, *, max_age=0):
    """Collect thresholds from whichever sensor surface each chassis publishes."""
    collection_groups = []
    legacy = []
    saw_surface = False
    for chassis in client.chassis(max_age):
        members = []
        listed = client.linked(chassis, "Sensors", max_age)
        if listed and _items(listed.get("Members")):
            sensors_link = _obj(chassis.get("Sensors")).get("@odata.id")
            if isinstance(sensors_link, str):
                # members() drops unreadable member resources; empty means fall back below.
                members = list(client.members(sensors_link, max_age))
        if members:
            saw_surface = True
            chassis_id = (_text(chassis.get("@odata.id")) or "Chassis").rstrip("/")
            collection_groups.append((members, chassis_id + "/Sensors"))
            continue
        thermal_candidate = client.linked(chassis, "Thermal", max_age)
        power_candidate = client.linked(chassis, "Power", max_age)
        if thermal_candidate is not None or power_candidate is not None:
            saw_surface = True
            chassis_id = _text(chassis.get("@odata.id")) or "Chassis"
            legacy.append((thermal_candidate, power_candidate, chassis_id))
    if not saw_surface:
        raise IpmiError("Redfish publishes no sensor surface", "unsupported")
    result = normalize(legacy=legacy, collection_groups=collection_groups)
    if not result["records"]:
        raise IpmiError("Redfish serves no readable sensor data", "unsupported")
    return result


THRESHOLD_ALLOWLIST = {
    "record_count": True,
    "present_count": True,
    "zero_count": True,
    "sources": [True],
    "records": [{
        "sensor_id": True,
        "sensor_name": True,
        "kind": True,
        "present": True,
        "value": True,
        "unit": True,
        "source": True,
        "firmware_time": True,
        "measured_value": True,
    }],
}


def read_threshold_inventory(driver, *, server, driver_family, permitted=True,
                             supported=None, clock=time.time):
    """Run the threshold inventory through the shared PAR02 read boundary."""
    if supported is None:
        supported = callable(getattr(driver, "threshold_inventory", None))
        capabilities = getattr(driver, "capabilities", None)
        if supported and callable(capabilities):
            supported = bool(capabilities().get("threshold_inventory"))
    return read_adapter.adapt_read(
        "sensor_thresholds",
        lambda: driver.threshold_inventory(),
        server=server,
        driver=driver_family,
        source="driver.threshold_inventory",
        allowlist=THRESHOLD_ALLOWLIST,
        required=("record_count",),
        permitted=permitted,
        supported=supported,
        clock=clock,
    )
