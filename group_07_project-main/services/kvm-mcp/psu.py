"""Power supplies: live health, bay presence and reviewed redundancy intent kept separate.

Three different numbers are easy to conflate and dangerous when they are not:

* **bay count** — how many power supply bays the chassis physically has;
* **desired count** — how many supplies a reviewer says are meant to be installed; and
* **observed installed count** — how many distinct supplies the current evidence positively
  shows, with unknown presence reported separately rather than silently treated as absent.

The number of supply bays belongs to the chassis and its power distribution board, not the
motherboard: the same X9 board ships in single-supply and redundant chassis (Supermicro part
numbers with "R", such as CSE-815TQ-R700, are redundant).  Bay count can come from the hub's
hardware profile, Redfish slot membership or Supermicro SMBIOS bay records.  Desired count is
different: it is an optional reviewed fact in the hardware profile.  A two-bay chassis with a
reviewed desired count of one is an intentional single-supply server and is not a lost-redundancy
finding.  A null desired count means the intent is unknown, never that every bay ought to be
filled.

Sources, in order:
- IPMI: `ipmitool sdr type "Power Supply"` (sensor type 0x08), quick and including the compact
  records that `sdr elist full` leaves out. On the X9 that is one line,
  "PS1 Status | C8h | ok | 10.1 | Presence detected".
- Redfish: Chassis/*/Power PowerSupplies, or Chassis/*/PowerSubsystem/PowerSupplies.
- Recent SEL entries for power supplies add detail ("Failure detected" on 11/02); the live
  sensor state alone decides each supply's health.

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
HEALTHS = ("ok", "fault", "warning", "unknown")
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
    """(legacy combined status, detail) for one supply from its asserted offsets."""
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
    empty bays (State Absent), so the length of its list is the number of physical bays."""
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


# --- inventory merge and independent presence/health facts -----------------------------------------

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
    """A one-based PSU bay number in a conservative sensor/slot name, or None.

    The match is deliberately exact apart from a trailing Status/Sensor word.  Vendor-specific
    names that do not identify a number stay unnumbered instead of being guessed into a bay.
    """
    if not isinstance(name, str):
        return None
    match = re.fullmatch(r"(?:PSU?|PWS|Power\s*Supply)\s*#?\s*([1-8])(?:\s+(?:Status|Sensor))?",
                         name.strip(), re.I)
    return int(match[1]) if match else None


def _valid_bay(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 64 else None


def normalize_health(value):
    """Vendor health text -> ok, fault, warning or unknown; None when no health was reported."""
    if value in HEALTHS:
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    text = " ".join(value.strip().lower().split())
    if text in ("ok", "normal", "good"):
        return "ok"
    if any(word in text for word in ("critical", "failure", "failed", "unplugged", "input lost")):
        return "fault"
    if any(word in text for word in ("warning", "predictive", "out of range", "configuration error", "config error")):
        return "warning"
    if text in ("unknown", "unavailable", "no reading", "not readable"):
        return "unknown"
    return None


def bits_facts(bits):
    """(presence, health) from IPMI bits without conflating the two."""
    if bits is None:
        return None, "unknown"
    # Offset 5 is explicitly "out of range, but present"; the other health bits do not by
    # themselves prove presence without offset 0.
    presence = True if 0 in bits or 5 in bits else (False if bits == [] else None)
    if any(bit in FAULT_BITS for bit in bits):
        health = "fault"
    elif any(bit in WARNING_BITS for bit in bits):
        health = "warning"
    elif 0 in bits:
        health = "ok"
    elif bits:
        health = "unknown"
    else:
        health = None
    return presence, health


def inventory_health(slot):
    """Normalized health in one SMBIOS supply row.  Absence itself is not a health reading."""
    if slot.get("present") is not True:
        return None
    if slot.get("unplugged") is True:
        return "fault"
    health = normalize_health(slot.get("health"))
    if health is not None:
        return health
    return "unknown" if slot.get("health") else None


def supply_facts(supply):
    """(presence, health) for one input row.

    Presence is True/False/None.  Health is ok/fault/warning/unknown/None.  Live IPMI bits
    always decide health when present, so a stale SMBIOS OK cannot erase input-lost or failure
    evidence; when the live bits clear, the next row classifies clear again on its own.
    """
    presence = supply.get("presence") if isinstance(supply.get("presence"), (bool, type(None))) else None
    if presence is None and isinstance(supply.get("present"), bool):
        presence = supply.get("present")
    health = normalize_health(supply.get("health"))
    if supply.get("unplugged") is True and presence is not False:
        health = "fault"

    if "bits" in supply:
        bit_presence, bit_health = bits_facts(supply.get("bits"))
        if presence is None:
            presence = bit_presence
        health = bit_health
    elif "status" in supply:
        status = supply.get("status")
        if status == "not_detected":
            if presence is None:
                presence = False
            if health is None:
                health = None
        elif status in ("ok", "fault", "warning"):
            if presence is None:
                presence = True
            if health is None:
                health = status
        elif status == "unknown" and health is None:
            health = "unknown"
    return presence, health


def combined_status(presence, health, placeholder=False):
    """The backwards-compatible display status derived from independent presence and health."""
    if health == "fault":
        return "fault"
    if health == "warning":
        return "warning"
    if presence is False:
        return "not_detected"
    if health == "ok":
        return "ok"
    if health == "unknown" or presence is True:
        return "unknown"
    return "not_detected" if placeholder else "unknown"


def normalize_row(supply, source=None):
    """Copy one supply row into the additive nullable shape used by summarize."""
    row = dict(supply)
    explicit_bay = _valid_bay(row.get("bay"))
    row["bay"] = explicit_bay if explicit_bay is not None else bay_number(row.get("name") or "")
    presence, health = supply_facts(supply)
    row["presence"] = presence
    row["health"] = health
    placeholder = bool(row.get("placeholder"))
    row["status"] = combined_status(presence, health, placeholder)
    if not row.get("detail"):
        if "bits" in supply:
            row["detail"] = classify_bits(supply.get("bits"))[1]
        elif presence is False:
            row["detail"] = "reported absent"
        elif placeholder:
            row["detail"] = "no bay-specific live sensor or inventory evidence"
        elif health == "unknown":
            row["detail"] = "health unknown"
    if row.get("state") is None and row.get("raw") is not None:
        row["state"] = row["raw"]
    row["source"] = row.get("source") or source
    return row


def with_inventory(supplies, inventory, scanned_at):
    """Merge SMBIOS bay rows with live supply rows by number, without guessing ambiguous names.

    Live rows decide health.  SMBIOS can fill presence when the live row has no presence bit,
    supplies model/capacity details, and represents bays for which there is no live row.  An
    unnumbered live row is never assigned to a numbered SMBIOS bay.
    """
    bays = {}
    for row in inventory or []:
        number = _valid_bay(row.get("bay")) or bay_number(row.get("name") or "")
        if number:
            bays.setdefault(number, []).append(row)

    result = []
    represented = set()
    for supply in supplies or []:
        row = dict(supply)
        number = _valid_bay(row.get("bay")) or bay_number(row.get("name") or "")
        row["bay"] = number
        if number is not None:
            represented.add(number)
        copies = bays.get(number) if number is not None else None
        match = copies[0] if copies else None
        if copies and len(copies) > 1:
            row["inventory_numbering_conflict"] = True
        if match:
            if match.get("present"):
                for key in ("model", "capacity_w"):
                    if key in match:
                        row.setdefault(key, match[key])
            row["inventory_presence"] = match.get("present")
            row["inventory_health"] = inventory_health(match)
            row["inventory_at"] = scanned_at

            # Presence is independent evidence, so a live sensor that cannot say present/absent
            # may be supplemented by the dated SMBIOS inventory.  Health is not supplemented when
            # a live sensor exists, even if that live state is unreadable: unreadable is honest.
            live_presence, _ = supply_facts(row)
            if live_presence is None and isinstance(match.get("present"), bool):
                row["presence"] = match.get("present")
                row["presence_source"] = "smbios"
            if "bits" not in row and "status" not in row:
                health = inventory_health(match)
                if health is not None:
                    row.setdefault("health", health)
                    row["health_source"] = "smbios"
        result.append(row)

    for number, copies in bays.items():
        for position, slot in enumerate(copies):
            if number in represented and position == 0:
                continue      # the first copy was merged into the live row for this bay
            health = inventory_health(slot)
            detail = "Unplugged" if slot.get("unplugged") else (slot.get("health") or
                      {True: "Present", False: "Absent", None: "Unknown"}[slot.get("present")])
            row = dict(slot)
            row.update(bay=number, presence=slot.get("present"), presence_source="smbios",
                       health=health, health_source="smbios" if health is not None else None,
                       status=combined_status(slot.get("present"), health), source="smbios",
                       detail=f"{detail} (SMBIOS {scanned_at})")
            if len(copies) > 1:
                row["inventory_numbering_conflict"] = True
            result.append(row)
    return result


# --- the summary ------------------------------------------------------------------------------------

def _unit_key(row, index):
    bay = _valid_bay(row.get("bay"))
    return ("bay", bay) if bay is not None else ("row", index)


def _positive(row):
    return row.get("presence") is True or row.get("health") in ("ok", "warning", "fault")


def _unit_counts(rows):
    """Count distinct evidence units; unnumbered rows are separate only for lower-bound counting."""
    units = {}
    for index, row in enumerate(rows):
        key = _unit_key(row, index)
        unit = units.setdefault(key, {"positive": False, "presence": set()})
        unit["positive"] |= _positive(row)
        if row.get("presence") is not None:
            unit["presence"].add(row.get("presence"))
    positive = sum(1 for unit in units.values() if unit["positive"])
    present = sum(1 for unit in units.values() if unit["presence"] == {True})
    absent = sum(1 for unit in units.values() if unit["presence"] == {False})
    unknown = sum(1 for unit in units.values() if not unit["presence"])
    exact_possible = all(len(unit["presence"]) == 1 for unit in units.values())
    exact = present if exact_possible else None
    return {"positive": positive, "present": present, "absent": absent, "unknown": unknown,
            "exact": exact, "exact_possible": exact_possible}


def _numbering_issues(rows, bay_count):
    issues = []
    numbered = {}
    unnumbered = []
    for row in rows:
        bay = row.get("bay")
        if bay is None:
            unnumbered.append(row)
            continue
        numbered.setdefault(bay, []).append(row)
        if isinstance(bay_count, int) and not 1 <= bay <= bay_count:
            issues.append(f"{row.get('name', 'unnamed supply')} reports bay {bay}, outside the reviewed "
                          f"{bay_count} bays")
    for bay, copies in sorted(numbered.items()):
        if len(copies) > 1:
            issues.append(f"bay {bay} has {len(copies)} conflicting sensor rows")
    if unnumbered and (len(unnumbered) > 1 or numbered or bay_count not in (None, 1)):
        names = ", ".join(row.get("name", "unnamed supply") for row in unnumbered[:3])
        issues.append(f"{names} does not identify its power supply bay")
    return issues


def _count_fact(value, source, confirmed):
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        return {"value": None, "source": None, "confirmed": None}
    return {"value": value, "source": source, "confirmed": confirmed}


def summarize(supplies, expected=None, expected_source=None, events=None, source=None, slots_reported=False,
              expected_confirmed=None, bays=None, bays_source=None, bays_confirmed=None):
    """The per-server power supply summary the Servers page and the agent show.

    Additive nullable shape (legacy keys retained):

    * ``expected``/``expectation.desired_count``: reviewed desired installed count, or null;
    * ``bay_count``/``expectation.bay_count``: physical bay capacity, or null;
    * each supply has independent ``bay``, ``presence`` (true/false/null) and ``health``
      (ok/fault/warning/unknown/null) in addition to legacy combined ``status``;
    * ``installed``/``detected`` is the positive lower bound; ``installed_exact`` is null when
      unknown presence or numbering makes an exact count dishonest;
    * ``redundancy`` is satisfied, lost, unverified, fault, degraded or unknown.

    Live faults take precedence over inventory and expectation logic.  An intentional single
    supply (desired 1) is satisfied even when the chassis has more physical bays.
    """
    desired = expected if isinstance(expected, int) and not isinstance(expected, bool) and expected > 0 else None
    bay_count = bays if isinstance(bays, int) and not isinstance(bays, bool) and bays > 0 else None
    rows = [normalize_row(supply, source) for supply in supplies or []]
    if bay_count is None and slots_reported and rows:
        bay_count = len(rows)
        if bays_source is None:
            bays_source = "redfish"
        if bays_confirmed is None:
            bays_confirmed = True

    initial = _unit_counts(rows)
    # A missing numbered bay is not proof of physical absence.  Add an explicit unknown-presence
    # row only while the reviewed desired count is unmet: it explains why redundancy cannot be
    # verified without making an intentional empty extra bay look like a failure.
    if desired is not None and bay_count is not None and initial["positive"] < desired:
        represented = {row.get("bay") for row in rows if row.get("bay") is not None}
        for index in range(1, bay_count + 1):
            if index in represented:
                continue
            rows.append(normalize_row({"name": f"bay {index} (no bay-specific evidence)", "bay": index,
                                       "presence": None, "health": None, "placeholder": True,
                                       "detail": "no bay-specific live sensor or inventory evidence",
                                       "source": None}, source))

    issues = _numbering_issues(rows, bay_count)
    counts_units = _unit_counts(rows)
    detected = counts_units["positive"]
    numbered_bays = {row.get("bay") for row in rows if row.get("bay") is not None}
    complete_coverage = (bay_count is not None and
                         (len(numbered_bays) == bay_count or
                          (bay_count == 1 and len(rows) == 1 and rows[0].get("bay") is None)))
    installed_exact = (counts_units["exact"] if complete_coverage and counts_units["exact_possible"]
                       and counts_units["unknown"] == 0 and not issues else None)
    counts = {status: sum(1 for row in rows if row["status"] == status) for status in STATUSES}
    affects = desired is not None and detected < desired
    for row in rows:
        row["affects_redundancy"] = bool(affects and row["status"] in ("not_detected", "unknown"))

    events = power_events(events)
    sensor_rows = [row for row in rows if not row.get("placeholder")]
    for row in rows:
        mine = [event for event in events if event.get("sensor_number") is not None
                and event["sensor_number"] == row.get("sensor_number")]
        if not mine and not row.get("placeholder") and len(sensor_rows) == 1:
            mine = [event for event in events if event.get("sensor_number") is None
                    or not any(other.get("sensor_number") == event["sensor_number"] for other in sensor_rows)]
        if mine:
            last = mine[-1]
            row["last_event"] = " ".join(str(last.get(key)) for key in ("event", "direction") if last.get(key)) + \
                (f" ({last.get('date')} {last.get('time')})" if last.get("date") else "")

    if counts["fault"]:
        redundancy = "fault"
    elif counts["warning"]:
        redundancy = "degraded"
    elif desired is None:
        redundancy = "unknown"
    elif detected < desired:
        # Only an exact count can prove loss.  Missing sensor coverage is not evidence that the
        # absent supply is physically missing, so the honest finding is unverified redundancy.
        redundancy = "lost" if installed_exact is not None else "unverified"
    elif issues:
        redundancy = "unverified"
    else:
        redundancy = "satisfied"

    desired_fact = _count_fact(desired, expected_source, expected_confirmed)
    bay_fact = _count_fact(bay_count, bays_source, bays_confirmed)
    expectation_conflict = (desired_fact["value"] is not None and bay_fact["value"] is not None and
                            desired_fact["value"] > bay_fact["value"])
    result = {"expected": desired_fact["value"], "expected_source": desired_fact["source"],
              "bay_count": bay_fact["value"], "bay_count_source": bay_fact["source"],
              "bay_count_confirmed": bay_fact["confirmed"],
              "detected": detected, "installed": detected, "installed_exact": installed_exact,
              "present": counts_units["present"], "absent": counts_units["absent"],
              "presence_unknown": counts_units["unknown"],
              "ok": counts["ok"], "fault": counts["fault"], "warning": counts["warning"],
              "not_detected": counts["not_detected"], "unknown": counts["unknown"], "source": source,
              "redundancy": redundancy,
              "intent": "unknown" if desired is None else ("single" if desired == 1 else "redundant"),
              "expectation_conflict": expectation_conflict,
              "numbering_conflict": bool(issues), "numbering_issues": issues,
              "expectation": {"desired_count": desired_fact["value"], "desired_source": desired_fact["source"],
                              "desired_confirmed": desired_fact["confirmed"],
                              "bay_count": bay_fact["value"], "bay_source": bay_fact["source"],
                              "bay_confirmed": bay_fact["confirmed"]},
              "observed": {"installed": detected, "installed_exact": installed_exact,
                           "present": counts_units["present"], "absent": counts_units["absent"],
                           "presence_unknown": counts_units["unknown"],
                           "numbering_conflict": bool(issues), "numbering_issues": issues},
              "supplies": rows, "events": events}
    if desired_fact["value"] is not None and desired_fact["confirmed"] is not None:
        result["expected_confirmed"] = bool(desired_fact["confirmed"])
    result["text"] = describe(result)
    result["attention"] = attention(result)
    return result


def describe(summary):
    """A compact line that names intent and bay capacity without treating them as identical."""
    parts = [f"{summary[key]} {label}" for key, label in (("fault", "fault"), ("warning", "warning"),
                                                          ("ok", "OK"), ("not_detected", "not detected"),
                                                          ("unknown", "unknown"))
             if summary[key]]
    if summary["expected"] is None:
        head = f"{summary['detected']} detected"
    else:
        head = f"{summary['detected']} of {summary['expected']} intended detected"
    if summary.get("bay_count") is not None:
        head += f" in {summary['bay_count']} " + ("bay" if summary["bay_count"] == 1 else "bays")
    if summary["expected"] is None:
        head += " (intent unknown)"
    return head + (" · " + ", ".join(parts) if parts else "")


def attention(summary):
    """What needs a person, with live health faults before expectation findings."""
    items = []
    for row in summary["supplies"]:
        if row["status"] in ("fault", "warning"):
            items.append(f"power supply {row.get('name', 'unnamed supply')} {row['status']}: {row['detail']}")
    missing = (summary.get("expected") is not None and
               summary.get("detected", 0) < summary["expected"])
    if summary.get("expectation_conflict"):
        items.append(f"power supplies: profile conflict ({summary['expected']} intended in "
                     f"{summary['bay_count']} bays)")
    elif missing and summary.get("installed_exact") is not None:
        # A live fault or warning is still listed above; the exact presence evidence additionally
        # proves that the required redundant supply itself is absent.
        items.append(f"power supplies: {summary['detected']} of {summary['expected']} intended supplies detected")
    elif missing or summary.get("redundancy") == "unverified":
        items.append("power supplies: redundancy unverified "
                     f"({summary['detected']} of {summary['expected']} intended supplies detected)")
    return items
