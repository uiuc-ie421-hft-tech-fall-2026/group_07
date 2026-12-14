"""PCIe devices and their health, from whatever the BMC reports.

Sources, richest first, each used when the one before it is missing or fails:

1. Redfish PCIeDevices / PCIeFunctions (and EnvironmentMetrics, Sensors with a
   PCIe PhysicalContext): device identity, vendor and device IDs, link
   generation and width against their maximum, health, temperature and power.
2. IPMI sensors that belong to add-in cards: entity ID 11 (0x0B, Add-in Card) in
   the SDR, or a name that vendors give card sensors (AOC, NIC, GPU, M.2, NVMe,
   riser, HBA, RAID, OCP, PCIe, slot).
3. IPMI System Event Log entries for PCI bus errors (PERR, SERR, bus correctable,
   uncorrectable and fatal errors), which every IPMI 2.0 BMC uses for AER reports.

A BMC only reports what the board vendor wired up: many boards have no card
sensors at all, and IPMI never lists the devices themselves.
"""

import re
import time

from ipmi import IpmiError

ADD_IN_CARD_ENTITY = 11
CARD_NAME = re.compile(r"\b(AOC|NIC|GPU|M\.?2|NVMe|Riser|HBA|RAID|OCP|PCIe?|Slot|LAN\d*|10G|25G|40G|100G)"
                       r"(?=[\W_\d]|$)|^(AOC|GPU|NIC|M2|NVMe|PCIe|OCP|HBA)[_\d]", re.IGNORECASE)
BUS_ERROR = re.compile(r"PCI ?(PERR|SERR)|Bus (Correctable|Uncorrectable|Fatal) Error|PCIe? .*error|"
                       r"Bus Degraded|Critical Interrupt.*PCI", re.IGNORECASE)


def card_sensor(sensor):
    """Is this IPMI sensor about an add-in card?"""
    if sensor.get("entity_id") == ADD_IN_CARD_ENTITY:
        return True
    return bool(CARD_NAME.search(sensor.get("name") or ""))


def bus_errors(events):
    return [event for event in events or []
            if BUS_ERROR.search(f"{event.get('sensor', '')} {event.get('event', '')}")
            and str(event.get("direction", "Asserted")).lower() != "deasserted"]


def collect(driver, max_age=0, events=50, sensors=None, event_log=None):
    """Everything known about PCIe devices on this server. `sensors`/`event_log` reuse readings
    the caller already has (server_overview), so the IPMI path costs no extra BMC round trips."""
    started = time.monotonic()
    result = {"sources": [], "devices": [], "sensors": [], "bus_errors": [], "attention": [], "notes": []}
    client = getattr(driver, "redfish", None)
    redfish_sensors = False
    if client is not None:
        try:
            import redfish
            devices, card_sensors = redfish.pcie_inventory(client, max_age)
            result["devices"] = devices
            result["sensors"] += card_sensors
            redfish_sensors = True
            result["sources"].append("redfish")
        except IpmiError as error:
            result["notes"].append(f"Redfish PCIe inventory unavailable: {error}")
    if getattr(driver, "ipmi", None) is not None:
        try:
            readings = sensors if sensors is not None else driver.sensors(thresholds=False, max_age=max_age or 30)
            cards = [sensor for sensor in readings if card_sensor(sensor) and sensor.get("source") != "redfish"]
            if cards or not redfish_sensors:
                result["sensors"] += cards
                result["sources"].append("ipmi-sdr")
        except IpmiError as error:
            result["notes"].append(f"IPMI sensors unavailable: {error}")
    if events:
        try:
            log = event_log if event_log is not None else driver.event_log(events)
            result["bus_errors"] = bus_errors(log.get("events"))
            result["sources"].append("event-log")
        except IpmiError as error:
            result["notes"].append(f"event log unavailable: {error}")

    for device in result["devices"]:
        label = device.get("name") or device.get("model") or device.get("id")
        if device.get("status") in ("warning", "critical"):
            result["attention"].append(f"PCIe {label} is {device['status']}")
        for function in device.get("functions", []):
            if function.get("status") in ("warning", "critical"):
                result["attention"].append(f"PCIe {label} function {function.get('id')} is {function['status']}")
        below = (device.get("link") or {}).get("below_max")
        if below:
            # Not an alert: a x16 card in a x8 slot, or a Gen4 card in a Gen3 slot, is normal.
            result["notes"].append(f"{label} links at {' and '.join(below)}")
    for sensor in result["sensors"]:
        if sensor.get("status") in ("warning", "critical", "non-recoverable"):
            result["attention"].append(f"{sensor['name']} is {sensor['status']}")
    if result["bus_errors"]:
        newest = result["bus_errors"][-1]
        result["attention"].append(f"{len(result['bus_errors'])} PCIe bus error(s) in the event log, newest "
                                   f"{newest.get('date', '')} {newest.get('time', '')}: {newest.get('event')}".strip())
    if not result["devices"] and client is None:
        result["notes"].append("this BMC has no Redfish, so devices themselves cannot be listed; "
                               "only card sensors and logged bus errors are shown")
    result["elapsed_s"] = round(time.monotonic() - started, 2)
    return result
