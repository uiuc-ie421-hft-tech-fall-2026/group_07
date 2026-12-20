"""Power supplies: what the BMC says about each supply, against the reviewed intended count.

The number of supply bays belongs to the chassis and its power distribution board, not the
motherboard: the same X9 board ships in single-supply and redundant chassis (Supermicro part
numbers with "R", such as CSE-815TQ-R700, are redundant). That physical capacity comes from the
hub's hardware profile or a Redfish slot list. The intended installed count is different: it is
the reviewed `psu_desired` profile answer. SMBIOS inventory can enrich per-bay presence and model
evidence, but neither it nor an AI chassis guess ever establishes the intended count. Without one
the summary says how many are present and that the intent is unknown; it never invents one.

Sources, in order:
- IPMI: `ipmitool sdr type "Power Supply"` (sensor type 0x08), quick and including the compact
  records that `sdr elist full` leaves out. On the X9 that is one line,
  "PS1 Status | C8h | ok | 10.1 | Presence detected".
- Redfish: Chassis/*/Power PowerSupplies, or Chassis/*/PowerSubsystem/PowerSupplies.
- Recent SEL entries for power supplies add detail ("Failure detected" on 11/02); the live
  sensor state alone decides each supply's status.

IPMI power supply sensor offsets (IPMI 2.0 table 42-3, sensor type 08h):
  0 presence detected, 1 failure detected, 2 predictive failure, 3 input lost (AC/DC),
  4 input lost or out of range, 5 input out of range but present, 6 configuration error.
"""

import re

from ipmi import IpmiError

OFFSETS = {0: "presence detected", 1: "failure detected", 2: "predictive failure", 3: "input lost",
           4: "input lost or out of range", 5: "input out of range but present", 6: "configuration error"}
FAULT_BITS = (1, 3, 4)
WARNING_BITS = (2, 5, 6)
STATUSES = ("ok", "fault", "warning", "not_detected", "unknown")
# What ipmitool prints for each offset (lib/ipmi_sel.c), lower case, and a few vendor spellings.
TEXT_BITS = (
    ("presence detected", 0), ("present", 0),
    ("failure detected", 1), ("failure", 1), ("failed", 1),
    ("predictive failure", 2), ("predictive", 2),
    ("ac lost or out-of-range", 4), ("lost or out-of-range", 4), ("input lost or out of range", 4),
    ("ac out-of-range, but present", 5), ("out-of-range, but present", 5), ("out of range but present", 5),
    ("ac lost", 3), ("input lost", 3), ("power supply ac lost", 3),
    ("config error", 6), ("configuration error", 6),
)
NAME_RE = re.compile(r"\b(ps|psu|pws|pwr ?supply|power ?supply)\s*#?\s*\d|\bpsu\b|power supply", re.I)
SEL_RE = re.compile(r"power supply|\bps\s*\d|\bpsu", re.I)
NUMBER_RE = re.compile(r"#\s*0x([0-9a-f]{1,2})\b", re.I)
MAX_EVENTS = 5


# --- decoding one supply's state ------------------------------------------------------------------

def decode_bits(state=None, state_bits=None):
    """The asserted offsets of a power supply sensor -> sorted list of ints, or None if unknown.

    Handles what the sensor parsers produce: `ipmitool sensor` gives the state bytes as
    state_bits "0x0100" (first byte offsets 0-7, second byte 8-14) and a reading like "0x1";
    `sdr` gives text such as "Presence detected" or "Presence detected, Failure detected"."""
    if isinstance(state_bits, str) and re.fullmatch(r"0x[0-9a-fA-F]{4}", state_bits.strip()):
        raw = int(state_bits.strip(), 16)
        mask = (raw >> 8) | ((raw & 0x7F) << 8)
        return [bit for bit in range(15) if mask & (1 << bit)]
    if isinstance(state, int) and not isinstance(state, bool):
        return [bit for bit in range(15) if state & (1 << bit)]
    if not isinstance(state, str) or not state.strip():
        return None
    text = state.strip().lower()
    if re.fullmatch(r"0x[0-9a-f]{1,4}", text):
        mask = int(text, 16)
        return [bit for bit in range(15) if mask & (1 << bit)]
    if text in ("no reading", "na", "disabled", "ns", "unavailable"):
        return None
    if text in ("not present", "absent", "device absent", "no presence detected"):
        return []
    bits = set()
    # Longest phrases first, each removed once matched: "AC out-of-range, but present" holds a comma
    # and the word "present", and "predictive failure" holds "failure".
    for phrase, bit in sorted(TEXT_BITS, key=lambda item: -len(item[0])):
        if phrase in text:
            bits.add(bit)
            text = text.replace(phrase, " ")
    return sorted(bits) if bits else None


def classify_bits(bits):
    """(status, detail) for one supply from its asserted offsets."""
    if bits is None:
        return "unknown", "the BMC gave no readable state"
    names = [OFFSETS.get(bit, f"offset {bit}") for bit in bits]
    if any(bit in FAULT_BITS for bit in bits):
        return "fault", ", ".join(names)
    if any(bit in WARNING_BITS for bit in bits):
        return "warning", ", ".join(names)
    if 0 in bits:
        return "ok", "presence detected"
    return "not_detected", "no presence reported" + (f" ({', '.join(names)})" if names else "")


def redfish_status(state, health):
    """(status, detail) from a Redfish PowerSupply's Status.State and Status.Health."""
    state = state if isinstance(state, str) else ""
    health = (health if isinstance(health, str) else "").lower()
    if state == "Absent":
        return "not_detected", "Redfish: Absent"
    detail = "Redfish: " + ", ".join(part for part in (state, health and health.capitalize()) if part)
    if health == "critical":
        return "fault", detail
    if health == "warning" or state in ("UnavailableOffline", "Disabled"):
        return "warning", detail
    if health == "ok":
        return "ok", detail
    if state in ("Enabled", "StandbyOffline", "StandbySpare"):
        return "ok", detail
    return "unknown", detail or "Redfish gave no status"


# --- reading ----------------------------------------------------------------------------------------

def parse_sdr_type(text):
    """`ipmitool sdr type "Power Supply"`: name | 0xNN or NNh | status | entity | reading text."""
    supplies = []
    for line in (text or "").splitlines():
        cells = [cell.strip() for cell in line.split("|")]
        if len(cells) < 5 or not cells[0]:
            continue
        number = None
        match = re.fullmatch(r"(?:0x)?([0-9a-fA-F]{1,2})h?", cells[1])
        if match:
            number = int(match.group(1), 16)
        reading = cells[4]
        if re.match(r"-?\d+(\.\d+)?\s", reading):  # an analog power supply sensor (watts, amps): not a supply
            continue
        bits = None if cells[2].lower() == "ns" else decode_bits(reading)
        supplies.append({"name": cells[0], "sensor_number": number, "raw": reading, "bits": bits})
    return supplies


def from_sensors(sensors):
    """Power supply status sensors from a get_sensors list (any source)."""
    supplies = []
    for sensor in sensors or []:
        if sensor.get("kind") != "discrete" or not NAME_RE.search(sensor.get("name") or ""):
            continue
        if sensor.get("source") == "redfish":
            status, detail = redfish_status(sensor.get("state"), {"ok": "OK", "warning": "Warning",
                                                                   "critical": "Critical"}.get(sensor.get("status")))
            supplies.append({"name": sensor["name"], "status": status, "detail": detail, "raw": sensor.get("state"),
                             "source": "redfish"})
            continue
        raw = sensor.get("state_bits") or sensor.get("state")
        bits = None if sensor.get("status") == "unavailable" else decode_bits(sensor.get("state"),
                                                                             sensor.get("state_bits"))
        supplies.append({"name": sensor["name"], "raw": raw, "bits": bits, "source": "ipmi"})
    return supplies


def read_redfish(client):
    """(supplies, slots_reported) from a Redfish service. slots_reported is True when the BMC lists
    empty bays (State Absent), so the length of its list is the number of bays."""
    supplies, absent = [], False
    for chassis in client.chassis(max_age=30):
        items = []
        power = client.linked(chassis, "Power", 30)
        if power and isinstance(power.get("PowerSupplies"), list):
            items = [item for item in power["PowerSupplies"] if isinstance(item, dict)]
        else:
            subsystem = client.linked(chassis, "PowerSubsystem", 30)
            link = (subsystem or {}).get("PowerSupplies")
            if isinstance(link, dict) and isinstance(link.get("@odata.id"), str):
                items = client.members(link["@odata.id"], 30)
        for item in items:
            status_obj = item.get("Status") if isinstance(item.get("Status"), dict) else {}
            status, detail = redfish_status(status_obj.get("State"), status_obj.get("Health"))
            absent |= status_obj.get("State") == "Absent"
            name = item.get("Name") or item.get("MemberId") or item.get("Id") or f"Power supply {len(supplies) + 1}"
            entry = {"name": str(name), "status": status, "detail": detail, "raw": status_obj.get("State"),
                     "source": "redfish"}
            for key, field in (("Model", "model"), ("PowerCapacityWatts", "capacity_w"),
                               ("LastPowerOutputWatts", "output_w"), ("PartNumber", "part_number")):
                if status != "not_detected" and item.get(key) not in (None, "", "To Be Filled By O.E.M.", 32768):
                    entry[field] = item[key]
            supplies.append(entry)
    return supplies, absent


def read(driver):
    """(supplies, source, slots_reported) from a driver: IPMI sdr type first, else Redfish.
    Raises IpmiError when neither answers."""
    ipmi = getattr(driver, "ipmi", None)
    error = None
    if ipmi is not None:
        try:
            supplies = parse_sdr_type(ipmi.run("sdr", "type", "Power Supply", timeout=30))
            for supply in supplies:
                supply["source"] = "ipmi"
            if supplies or getattr(driver, "redfish", None) is None:
                return supplies, "ipmi", False
        except IpmiError as failure:
            error = failure
    client = getattr(driver, "redfish", None)
    if client is not None:
        try:
            supplies, slots = read_redfish(client)
            return supplies, "redfish", slots
        except IpmiError as failure:
            if error is not None:
                raise IpmiError(f"{error} (IPMI); Redfish also failed: {failure}", error.kind) from failure
            raise
    if error is not None:
        raise error
    return from_sensors(driver.sensors(thresholds=False, max_age=30)), "sensors", False


# --- the summary ------------------------------------------------------------------------------------

def _sel_number(event):
    match = NUMBER_RE.search(event.get("sensor") or "")
    return int(match.group(1), 16) if match else None


def power_events(events):
    """The SEL entries about power supplies, newest last (at most MAX_EVENTS)."""
    found = [event for event in events or [] if SEL_RE.search(event.get("sensor") or "")]
    return [{key: event.get(key) for key in ("date", "time", "sensor", "event", "direction") if event.get(key)}
            | ({"sensor_number": _sel_number(event)} if _sel_number(event) is not None else {})
            for event in found[-MAX_EVENTS:]]


def bay_number(name):
    match = re.fullmatch(r"(?:PSU?|PWS|Power\s*Supply)\s*#?\s*([1-8])(?:\s+Status)?", name.strip(), re.I)
    return int(match[1]) if match else None


def with_inventory(supplies, inventory, scanned_at):
    """Match by bay only. Live sensors decide health, even if SMBIOS still says OK."""
    bays = {bay_number(row["name"]): row for row in inventory}
    seen = set()
    result = []
    for supply in supplies:
        number = bay_number(supply["name"])
        seen.add(number)
        row = dict(supply)
        match = bays.get(number)
        state = row.get("status") or classify_bits(row.get("bits"))[0]
        if match and match["present"] and state in ("ok", "fault", "warning"):
            for key in ("model", "capacity_w"):
                if key in match:
                    row.setdefault(key, match[key])
        result.append(row)
    # Do not add a second copy of an ambiguously named sensor.
    if None in seen:
        return result
    for number, slot in bays.items():
        if number in seen or not number:
            continue
        status = "unknown"
        if slot["present"] is False:
            status = "not_detected"
        elif slot["present"]:
            if slot.get("unplugged"):
                status = "fault"
            else:
                status = {"ok": "ok", "critical": "fault", "warning": "warning"}.get(
                    (slot.get("health") or "").lower(), "unknown")
        detail = "Unplugged" if slot.get("unplugged") else (slot.get("health") or
                  {True: "Present", False: "Absent", None: "Unknown"}[slot["present"]])
        result.append(dict(slot, status=status, source="smbios", detail=f"{detail} (SMBIOS {scanned_at})"))
    return result


def summarize(supplies, expected=None, expected_source=None, events=None, source=None, slots_reported=False,
              expected_confirmed=None, bay_count=None, bay_count_source=None, bay_count_confirmed=None):
    """The per-server power supply summary the Servers page and the agent show.

    `expected` is the reviewed intended installed count. `bay_count` is the chassis capacity;
    they are deliberately independent. `detected`/`installed` is observed presence, while each
    row in `supplies` keeps that bay or sensor's own presence and health."""
    rows = []
    for supply in supplies:
        if "status" in supply:
            status, detail = supply["status"], supply.get("detail") or ""
        else:
            status, detail = classify_bits(supply.get("bits"))
        row = {"name": supply["name"], "state": supply.get("raw"), "status": status, "detail": detail,
               "source": supply.get("source") or source}
        for key in ("sensor_number", "model", "capacity_w", "output_w", "part_number", "present"):
            if supply.get(key) is not None:
                row[key] = supply[key]
        rows.append(row)
    if slots_reported and bay_count is None:
        bay_count, bay_count_source, bay_count_confirmed = len(rows), "redfish", True
    events = power_events(events)
    for row in rows:
        mine = [event for event in events if event.get("sensor_number") is not None
                and event["sensor_number"] == row.get("sensor_number")]
        if not mine and len(rows) == 1:
            mine = [event for event in events if event.get("sensor_number") is None
                    or not any(other.get("sensor_number") == event["sensor_number"] for other in rows)]
        if mine:
            last = mine[-1]
            row["last_event"] = " ".join(str(last.get(key)) for key in ("event", "direction") if last.get(key)) + \
                (f" ({last.get('date')} {last.get('time')})" if last.get("date") else "")
    counts = {status: sum(1 for row in rows if row["status"] == status) for status in STATUSES}
    detected = sum(1 for row in rows if row.get("present") or row["status"] in ("ok", "fault", "warning"))
    numbered = sorted(number for number in (bay_number(row["name"]) for row in rows) if number)
    numbering_disagreement = bool(numbered and numbered != list(range(1, max(numbered) + 1)))
    if isinstance(bay_count, int) and bay_count > len(rows):
        missing = bay_count - len(rows)
        used = {bay_number(row["name"]) for row in rows}
        unused = [index for index in range(1, bay_count + 1) if index not in used]
        for index in unused[:missing]:
            detail = "bay exists but the BMC reports no sensor for it"
            if numbering_disagreement:
                detail += "; supply numbering is not contiguous, so the empty bay position is uncertain"
            rows.append({"name": f"bay {index} (no sensor)", "state": None, "status": "not_detected",
                         "detail": detail, "source": None})
        counts["not_detected"] += missing
    result = {"expected": expected if isinstance(expected, int) else None,
              "expected_source": expected_source if isinstance(expected, int) else None,
              "desired": expected if isinstance(expected, int) else None,
              "desired_source": expected_source if isinstance(expected, int) else None,
              "bay_count": bay_count if isinstance(bay_count, int) else None,
              "bay_count_source": bay_count_source if isinstance(bay_count, int) else None,
              "detected": detected, "installed": detected,
              "ok": counts["ok"], "fault": counts["fault"], "warning": counts["warning"],
              "not_detected": counts["not_detected"], "unknown": counts["unknown"], "source": source,
              "numbering_disagreement": numbering_disagreement, "supplies": rows, "events": events}
    if expected_confirmed is not None and result["expected"] is not None:
        result["expected_confirmed"] = bool(expected_confirmed)
        result["desired_confirmed"] = bool(expected_confirmed)
    if bay_count_confirmed is not None and result["bay_count"] is not None:
        result["bay_count_confirmed"] = bool(bay_count_confirmed)
    result["assessment"] = assess(result)
    result["text"] = describe(result)
    result["attention"] = attention(result)
    return result


def unaccounted_unknown(summary):
    """Unreadable supplies not already counted as detected through inventory presence."""
    return sum(1 for row in summary["supplies"] if row["status"] == "unknown" and not row.get("present"))


def assess(summary):
    """The operator-visible distinction: live supply health first, then reviewed redundancy intent."""
    if summary["fault"]:
        return "failed_supply"
    if summary["warning"]:
        return "degraded_supply"
    if summary["expected"] is None:
        return "unknown_intent"
    if summary["detected"] < summary["expected"]:
        # Unreadable sensors may account for the missing installations. Only a
        # shortfall larger than that uncertainty is evidence of lost redundancy.
        if summary["detected"] + unaccounted_unknown(summary) >= summary["expected"]:
            return "unverified_redundancy"
        return "lost_redundancy"
    if summary["expected"] == 1 and summary["detected"] == 1:
        return "intentional_single"
    return "redundant"


def describe(summary):
    """A short count sentence which never turns chassis capacity into reviewed intent."""
    parts = [f"{summary[key]} {label}" for key, label in (("fault", "fault"), ("warning", "warning"),
                                                          ("ok", "OK"), ("not_detected", "not detected"),
                                                          ("unknown", "unknown"))
             if summary[key]]
    if summary["expected"] is None:
        head = f"{summary['detected']} present"
        if summary.get("bay_count") is not None:
            head += f" in {summary['bay_count']} bays"
        head += " (intended count unknown)"
    else:
        noun = "intended supply" if summary["expected"] == 1 else "intended supplies"
        head = f"{summary['detected']} of {summary['expected']} {noun} present"
    return head + (" · " + ", ".join(parts) if parts else "")


def attention(summary):
    """What needs a person: a live supply fault or warning, or shortfall against reviewed intent."""
    items = []
    for row in summary["supplies"]:
        if row["status"] in ("fault", "warning"):
            items.append(f"power supply {row['name']} {row['status']}: {row['detail']}")
    if summary["expected"] is not None and summary["detected"] < summary["expected"]:
        noun = "supply" if summary["expected"] == 1 else "supplies"
        if summary["detected"] + unaccounted_unknown(summary) < summary["expected"]:
            items.append(f"power supplies: {summary['detected']} of {summary['expected']} intended {noun} present")
        else:
            unreadable = [row["name"] for row in summary["supplies"] if row["status"] == "unknown"]
            items.append("power supply redundancy unverified: no readable state for " +
                         ", ".join(unreadable))
    return items
