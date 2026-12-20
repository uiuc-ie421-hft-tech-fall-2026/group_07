"""Read-only PMBus / power-consumption inventory.

Power supplies and consumption metrics are independent families. A valid zero
reading stays numeric zero; a missing rail or wattage stays null with an
explicit `_known` flag. An inactive supply keeps its record with
`active: false`. Aggregate history (min/max/average over the firmware's own
interval) is preserved with its interval — never re-sampled, never merged
into the flat sensor list, which keeps its own independent meaning.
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


def _state(status):
    return _text(_obj(status).get("State"))


def _health(status):
    state = _text(_obj(status).get("Health"))
    return state.lower() if state else None


def _watts(entry, keys):
    """First numeric wattage among keys; `(value, known)` — zero stays zero.
    32768 is the firmware's "not reported" placeholder (see psu.py): unpublished, never a reading."""
    for key in keys:
        value = entry.get(key)
        if key in entry and value != 32768 and _number(value) is not None:
            return _number(value), True
    return None, False


def normalize_supply(member, source):
    member = _obj(member)
    supply_id = _text(member.get("MemberId")) or _text(member.get("Id"))
    state = _state(member.get("Status"))
    if state == "Absent":
        return None
    input_watts, input_known = _watts(member, ("PowerInputWatts", "InputWatts"))
    output_watts, output_known = _watts(member, ("PowerOutputWatts", "LastPowerOutputWatts", "OutputWatts"))
    line_voltage, line_known = _watts(member, ("LineInputVoltage",))
    return {
        "supply_id": supply_id,
        "name": _text(member.get("Name")) or supply_id,
        "present": True,
        "active": state == "Enabled" if state else None,
        "state": state,
        "health": _health(member.get("Status")),
        "input_watts": input_watts,
        "input_known": input_known and input_watts is not None,
        "output_watts": output_watts,
        "output_known": output_known and output_watts is not None,
        "line_input_volts": line_voltage,
        "line_input_known": line_known and line_voltage is not None,
        "line_input_type": _text(member.get("LineInputVoltageType")),
        "supply_type": _text(member.get("PowerSupplyType")),
        "firmware_version": _text(member.get("FirmwareVersion")),
        "model": _text(member.get("Model")),
        "source": source,
    }


def normalize_consumption(member, source):
    member = _obj(member)
    metrics = _obj(member.get("PowerMetrics"))
    interval = _number(metrics.get("IntervalInMin"))
    return {
        "name": _text(member.get("Name")) or "Power consumed",
        "present": True,
        "consumed_watts": _number(member.get("PowerConsumedWatts")),
        "capacity_watts": _number(member.get("PowerCapacityWatts")),
        "min_watts": _number(metrics.get("MinConsumedWatts")),
        "max_watts": _number(metrics.get("MaxConsumedWatts")),
        "average_watts": _number(metrics.get("AverageConsumedWatts")),
        "interval_minutes": interval,
        "history_known": bool(metrics),
        "source": source,
    }


def normalize(power_members):
    """Normalize a list of Redfish Power resources."""
    supplies = []
    consumption = []
    for member in power_members:
        member = _obj(member)
        source = _text(member.get("@odata.id")) or "Chassis/Power"
        for supply in _items(member.get("PowerSupplies")):
            record = normalize_supply(supply, source)
            if record is not None:
                supplies.append(record)
        for control in _items(member.get("PowerControl")):
            consumption.append(normalize_consumption(control, source))
    return {
        "supply_count": len(supplies),
        "inactive_supply_count": sum(1 for supply in supplies if supply["active"] is False),
        "consumption_count": len(consumption),
        "supplies": supplies,
        "consumption": consumption,
    }


def collect_redfish(client, *, max_age=0):
    """Collect power detail from Chassis Power resources. No surface at all is unsupported."""
    members = []
    saw_link = False
    for chassis in client.chassis(max_age):
        power = client.linked(chassis, "Power", max_age)
        if power is not None:
            saw_link = True
            members.append(power)
    if not saw_link:
        raise IpmiError("Redfish publishes no power surface", "unsupported")
    result = normalize(members)
    if not result["supplies"] and not result["consumption"]:
        raise IpmiError("Redfish serves no readable power data", "unsupported")
    return result


POWER_ALLOWLIST = {
    "supply_count": True,
    "inactive_supply_count": True,
    "consumption_count": True,
    "supplies": [{
        "supply_id": True, "name": True, "present": True, "active": True, "state": True, "health": True,
        "input_watts": True, "input_known": True, "output_watts": True, "output_known": True,
        "line_input_volts": True, "line_input_known": True, "line_input_type": True, "supply_type": True,
        "firmware_version": True, "model": True, "source": True,
    }],
    "consumption": [{
        "name": True, "present": True, "consumed_watts": True, "capacity_watts": True,
        "min_watts": True, "max_watts": True, "average_watts": True, "interval_minutes": True,
        "history_known": True, "source": True,
    }],
}


def read_power_inventory(driver, *, server, driver_family, permitted=True,
                         supported=None, clock=time.time):
    """Run the power inventory through the shared PAR02 read boundary."""
    if supported is None:
        supported = callable(getattr(driver, "power_inventory", None))
        capabilities = getattr(driver, "capabilities", None)
        if supported and callable(capabilities):
            supported = bool(capabilities().get("power_inventory"))
    return read_adapter.adapt_read(
        "power_inventory",
        lambda: driver.power_inventory(),
        server=server,
        driver=driver_family,
        source="driver.power_inventory",
        allowlist=POWER_ALLOWLIST,
        required=("supply_count",),
        permitted=permitted,
        supported=supported,
        clock=clock,
    )
