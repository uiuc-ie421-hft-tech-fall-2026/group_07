"""Read-only inventory of BMC-native alert destinations, policies and PEF filters.

This module models configuration only. It is deliberately separate from the hub
monitor's own notification path: parsing or adapting this inventory never sends
a test alert, dispatches an action, or changes PEF/SMTP state.
"""

from copy import deepcopy
import re
import xml.etree.ElementTree as ET


OPERATION = "alert_inventory"
DESTRUCTIVE_ACTIONS = {"power_off", "reset", "power_cycle", "diagnostic_interrupt"}
KNOWN_ACTIONS = {"alert", "power_off", "reset", "power_cycle", "diagnostic_interrupt", "oem_defined"}


def _int(text, base=10):
    try:
        return int(str(text).strip(), base)
    except (TypeError, ValueError):
        return None


def _text(text):
    value = str(text or "").strip()
    return value or None


def _bool_text(text):
    value = str(text or "").strip().lower()
    if value in ("1", "yes", "true", "on", "enabled"):
        return True
    if value in ("0", "no", "false", "off", "disabled"):
        return False
    return None


def _slot(text):
    value = _int(text)
    return value if value is not None and value >= 0 else None


def _pipe_rows(text):
    for line in (text or "").splitlines():
        parts = [part.strip() for part in line.split("|")]
        if len(parts) >= 2 and parts[0]:
            yield parts


def parse_lan_alert_print(text, channel=None):
    """`ipmitool lan alert print` as destination slots keyed by their native IDs."""
    destinations = []
    current = None

    def finish():
        if current is None:
            return
        ip = current.get("ip_address")
        mac = current.get("mac_address")
        empty_values = {None, "", "0.0.0.0", "::", "00:00:00:00:00:00"}
        current["empty"] = ip in empty_values and mac in empty_values
        current["configured"] = not current["empty"]
        current["partial"] = any(current.get(key) is None for key in (
            "type", "acknowledge", "retry_interval", "retries", "gateway", "ip_address", "mac_address"))
        current["duplicate"] = False
        destinations.append(dict(current))

    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line or ":" not in line:
            continue
        key, _, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if key == "Alert Destination":
            finish()
            current = {"slot": _slot(value), "channel": channel, "type": None, "acknowledge": None,
                       "retry_interval": None, "retries": None, "gateway": None, "ip_address": None,
                       "mac_address": None, "source": "ipmi-lan-alert-print"}
        elif current is None:
            continue
        elif key == "Destination Type":
            current["type"] = re.sub(r"[^0-9a-z]+", "_", value.lower()).strip("_") or None
        elif key == "Alert Acknowledge":
            current["acknowledge"] = value.lower() or None
        elif key in ("Retry Interval", "Acknowledge Timeout"):
            current["retry_interval"] = _int(value)
        elif key == "Number of Retries":
            current["retries"] = _int(value)
        elif key == "Alert Gateway":
            current["gateway"] = value.lower() or None
        elif key == "Alert IP Address":
            current["ip_address"] = _text(value)
        elif key == "Alert MAC Address":
            current["mac_address"] = _text(value.lower())
    finish()
    return destinations


def _actions(text):
    actions = []
    for token in re.split(r"\s*,\s*", text or ""):
        raw = token.strip()
        if not raw:
            continue
        canonical = re.sub(r"[^0-9a-z]+", "_", raw.lower()).strip("_")
        unknown = canonical not in KNOWN_ACTIONS
        actions.append({
            "name": canonical if not unknown else "unknown",
            "raw": raw,
            "destructive": None if unknown or canonical == "oem_defined" else canonical in DESTRUCTIVE_ACTIONS,
            "inert": True,
            "unknown": unknown,
        })
    return actions


def parse_pef_info(text):
    """The compact `pef info` capability row."""
    result = {"version": None, "filter_slots": None, "policy_slots": None, "actions_supported": []}
    guid = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$", re.IGNORECASE)
    for parts in _pipe_rows(text):
        if len(parts) < 3:
            continue
        result["version"] = parts[0]
        result["filter_slots"] = _int(parts[1])
        result["policy_slots"] = _int(parts[2])
        actions_text = ""
        if len(parts) >= 5:
            actions_text = parts[-1]
        elif len(parts) == 4 and not guid.match(parts[3]):
            # A variant that omits the GUID column can still print actions in the
            # fourth position. A GUID-shaped fourth value instead means actions are absent.
            actions_text = parts[3]
        result["actions_supported"] = [action["name"] for action in _actions(actions_text)]
        break
    return result


def parse_pef_status(text):
    """The compact `pef status` row, including enablement independent of policy rows."""
    result = {"pef_enabled": None, "event_messages_enabled": None, "last_sel_record": None,
              "last_software_event": None, "last_bmc_event": None, "timestamp": None,
              "actions_enabled": []}
    for parts in _pipe_rows(text):
        if len(parts) < 4:
            continue
        # Current ipmitool orders the four scalar event fields first. Its compact
        # control/action flag columns collapse completely when a bit group is unset;
        # there is no empty placeholder column. Classify trailing labels by vocabulary
        # instead of position so an action label is not mistaken for a control flag.
        result["timestamp"] = _text(parts[0])
        result["last_sel_record"] = _text(parts[1])
        result["last_software_event"] = _text(parts[2])
        result["last_bmc_event"] = _text(parts[3])
        control_flags = []
        action_labels = []
        for token in re.split(r"\s*,\s*", ",".join(parts[4:])):
            raw = token.strip()
            if not raw:
                continue
            canonical = re.sub(r"[^0-9a-z]+", "_", raw.lower()).strip("_")
            if canonical in ("pef", "pef_event_messages", "pef_startup_delay", "alert_startup_delay"):
                control_flags.append(canonical)
            else:
                action_labels.append(raw)
        if control_flags:
            result["pef_enabled"] = "pef" in control_flags
            result["event_messages_enabled"] = "pef_event_messages" in control_flags
        result["actions_enabled"] = [action["name"] for action in _actions(",".join(action_labels))]
        break
    return result


def parse_pef_policy(text):
    """`pef policy list` rows. Community strings are reduced to presence metadata."""
    policies = []
    for parts in _pipe_rows(text):
        slot = _slot(parts[0])
        if slot is None:
            continue
        policy = {"slot": slot, "enabled": None, "policy_set": None, "rule": None, "event_specific": None,
                  "channel": None, "medium": None, "destination_type": None, "destination_slot": None,
                  "ip_address": None, "mac_address": None, "community_present": False,
                  "ack_timeout": None, "retries": None, "partial": False, "duplicate": False,
                  "source": "ipmi-pef-policy-list"}
        if len(parts) == 2 and parts[1].lower() in ("disabled", "inactive"):
            # Tolerate a truncated vendor/firmware variant. Current ipmitool still prints
            # the complete row for a disabled policy.
            policy["enabled"] = False
            policy["partial"] = True
            policies.append(policy)
            continue
        if len(parts) < 7:
            policy["partial"] = True
            policies.append(policy)
            continue
        policy["policy_set"] = _int(parts[1])
        state = parts[2].strip().lower()
        policy["enabled"] = True if state == "enabled" else False if state == "disabled" else None
        policy["rule"] = _text(parts[3])
        index = 4
        if parts[index].lower() in ("true", "false"):
            policy["event_specific"] = parts[index].lower() == "true"
            index += 1
        if len(parts) < index + 3:
            policy["partial"] = True
            policies.append(policy)
            continue
        policy["channel"] = _int(parts[index])
        policy["medium"] = _text(parts[index + 1])
        policy["destination_type"] = re.sub(r"[^0-9a-z]+", "_", parts[index + 2].lower()).strip("_") or None
        if policy["destination_type"] == "pet":
            policy["destination_type"] = "pet_trap"
        index += 3
        lan_medium = bool(policy["medium"] and "lan" in policy["medium"].lower())
        if not lan_medium:
            # Serial/TAP/PPP rows can carry dial strings or account details. Keep only
            # the common timeout/retry scalars and mark the unmodelled destination partial.
            if len(parts) < index + 2:
                policy["partial"] = True
                policies.append(policy)
                continue
            policy["ack_timeout"] = _int(parts[index])
            policy["retries"] = _int(parts[index + 1])
            policy["partial"] = True
            policies.append(policy)
            continue
        if len(parts) - index > 4:
            # This position is the PET community when one is printed, even when the
            # community itself is numeric. Never copy the value.
            policy["community_present"] = bool(parts[index])
            index += 1
        if len(parts) < index + 4:
            policy["partial"] = True
            policies.append(policy)
            continue
        policy["ack_timeout"] = _int(parts[index])
        policy["retries"] = _int(parts[index + 1])
        policy["ip_address"] = _text(parts[index + 2])
        policy["mac_address"] = _text(parts[index + 3].lower())
        if policy["event_specific"] is None:
            # ipmitool prints this column only when the bit is set; in a complete
            # row its absence is meaningful false rather than unknown.
            policy["event_specific"] = False
        policy["partial"] = policy["enabled"] is None or any(policy.get(key) is None for key in (
            "policy_set", "rule", "channel", "medium", "destination_type", "ack_timeout", "retries"))
        policies.append(policy)
    return policies


def parse_pef_filter_list(text):
    """`pef filter list` rows as filter slots, with unsupported actions represented inertly."""
    filters = []
    for parts in _pipe_rows(text):
        slot = _slot(parts[0])
        if slot is None:
            continue
        status_text = parts[1].lower() if len(parts) > 1 else ""
        state = "enabled" if status_text.startswith(("enabled", "active")) else             "disabled" if status_text.startswith(("disabled", "inactive")) else status_text or None
        entry = {"slot": slot, "state": state, "preconfigured": "pre-configured" in status_text,
                 "enabled": True if state == "enabled" else False if state == "disabled" else None,
                 "sensor_type": None, "sensor_number": None, "sensor_number_any": None,
                 "severity": None, "severity_unknown": None, "event_class": None,
                 "event_triggers": None, "actions": [], "policy_set": None,
                 "partial": state not in ("enabled", "disabled"),
                 "duplicate": False, "source": "ipmi-pef-filter-list"}
        if len(parts) == 2 and state == "disabled":
            filters.append(entry)
            continue
        if len(parts) < 8:
            entry["partial"] = True
            filters.append(entry)
            continue
        entry["sensor_type"] = _text(parts[2])
        entry["sensor_number_any"] = parts[3].strip().lower() == "any"
        entry["sensor_number"] = None if entry["sensor_number_any"] else _int(parts[3])
        entry["severity"] = _text(parts[4])
        entry["severity_unknown"] = bool(entry["severity"]) and (
            entry["severity"].lower().startswith("unknown") or entry["severity"].lower().startswith("0x"))
        entry["event_class"] = _text(parts[5])
        entry["event_triggers"] = _text(parts[6])
        entry["actions"] = _actions(parts[7])
        if len(parts) > 8:
            entry["policy_set"] = _int(parts[8])
        alert_action = any(action["name"] == "alert" for action in entry["actions"])
        entry["partial"] = entry["partial"] or any(entry.get(key) is None for key in (
            "sensor_type", "severity", "event_class", "event_triggers"))
        entry["partial"] = entry["partial"] or (not entry["sensor_number_any"] and entry["sensor_number"] is None)
        entry["partial"] = entry["partial"] or (alert_action and entry["policy_set"] is None)
        entry["partial"] = entry["partial"] or entry["severity_unknown"] or not entry["actions"] or any(
            action["unknown"] for action in entry["actions"])
        filters.append(entry)
    return filters


def _flatten_xml(root):
    values = {}
    for element in root.iter():
        tag = re.sub(r"[^0-9a-z]+", "_", element.tag.lower()).strip("_")
        for key, value in element.attrib.items():
            attr = re.sub(r"[^0-9a-z]+", "_", key.lower()).strip("_")
            values.setdefault(attr, value)
            values.setdefault(tag + "_" + attr, value)
        text = (element.text or "").strip()
        if text and not len(element):
            values.setdefault(tag, text)
    return values


def _xml_root(text, what):
    try:
        return ET.fromstring(text or "")
    except ET.ParseError as error:
        raise ValueError(f"malformed {what} XML") from error


def _attributes(element):
    return {key.lower(): value for key, value in element.attrib.items()} if element is not None else {}


def _first_element(root, name):
    wanted = name.lower()
    for element in root.iter():
        if element.tag.lower() == wanted:
            return element
    return None


def _indexed(attributes, prefix, slot):
    suffix = format(slot, "x")
    # ATEN uses JavaScript's toString(16), so slots 10-15 are a-f.
    for key in (prefix + suffix, prefix + suffix.upper(), prefix + str(slot)):
        if key.lower() in attributes:
            return attributes[key.lower()]
    return None


def parse_aten_smtp_config(config_text, alert_text=None):
    """ATEN `CONFIG_INFO.XML` plus optional `ALERT_INFO.XML` as SMTP state.

    `SERVICE` carries SMTP_SERVER/SMTP_PORT/SMTP_SSL and the MAIL_USR/MAIL_PWD
    credentials. Credentials are reduced to presence booleans. `ALERT_INFO`'s
    SMTP element carries the per-slot sender; only its presence is retained.
    """
    config_root = _xml_root(config_text, "SMTP configuration")
    service = _attributes(_first_element(config_root, "SERVICE"))
    server = _text(service.get("smtp_server"))
    port = _int(service.get("smtp_port"))
    if port == 0 or port is not None and not 1 <= port <= 65535:
        port = None
    username = _text(service.get("mail_usr"))
    if username == "0":
        username = None
    password = _text(service.get("mail_pwd"))
    ssl_enabled = _bool_text(service.get("smtp_ssl"))

    sender = None
    recipient_slots = None
    if alert_text is not None:
        alert_root = _xml_root(alert_text, "alert information")
        smtp_element = _attributes(_first_element(alert_root, "SMTP"))
        sender = _text(_indexed(smtp_element, "FROM", 0))
        recipient_slots = sum(1 for slot in range(16) if _text(_indexed(smtp_element, "ADDR", slot)))

    configured = bool(server)
    return {
        "state": "configured" if configured else "empty" if service else "unknown",
        "server": server,
        "port": port,
        "ssl_enabled": ssl_enabled,
        "username_present": bool(username),
        "password_present": bool(password),
        # These fields come only from the optional alert table. When that table
        # cannot be read they are unknown, not evidence of zero recipients.
        "sender_configured": bool(sender) if alert_text is not None else None,
        "recipient_slots": recipient_slots,
        "partial": bool(configured and (port is None or alert_text is None)),
    }


SEVERITIES = {
    "00": "disabled",
    "02": "information",
    "08": "warning",
    "10": "critical",
    "20": "non-recoverable",
    "ff": "unknown",
}


def parse_aten_alert_info(text):
    """ATEN `ALERT_INFO.XML` as board-native alert destination slots.

    The web table exposes PET IP and e-mail destination state for 16 slots.
    Subject/message/sender contents are represented as presence booleans rather
    than copied, while the destination addresses themselves remain inventory.
    """
    root = _xml_root(text, "alert information")
    pet = _attributes(_first_element(root, "PET"))
    smtp = _attributes(_first_element(root, "SMTP"))
    severity = _attributes(_first_element(root, "SEVERITY"))
    slots = set()
    for attributes, prefixes in ((pet, ("IP",)), (smtp, ("ADDR",)), (severity, ("S",))):
        for key in attributes:
            match = re.fullmatch(r"(%s)([0-9a-f]{1,2})" % "|".join(prefixes), key, re.IGNORECASE)
            if match:
                slot = int(match.group(2), 16)
                if slot < 16:
                    slots.add(slot)
    destinations = []
    for slot in sorted(slots):
        code = (_text(_indexed(severity, "S", slot)) or "").lower() or None
        pet_ip = _text(_indexed(pet, "IP", slot))
        email = _text(_indexed(smtp, "ADDR", slot))
        empty = not pet_ip and not email
        destinations.append({
            "slot": slot,
            "web_type": "aten_alert",
            "severity": SEVERITIES.get(code, f"unknown ({code})" if code else None),
            "severity_code": code,
            "severity_unknown": bool(code and (code == "ff" or code not in SEVERITIES)),
            "enabled": False if code == "00" else True if code in ("02", "08", "10", "20") else None,
            "pet_ip": pet_ip,
            "email_address": email,
            "subject_configured": bool(_text(_indexed(smtp, "SUB", slot))),
            "message_configured": bool(_text(_indexed(smtp, "MSG", slot))),
            "sender_configured": bool(_text(_indexed(smtp, "FROM", slot))),
            "empty": empty,
            "configured": not empty,
            "partial": code is None or bool(code and (code == "ff" or code not in SEVERITIES)),
            "duplicate": False,
            "source": "aten-web-alert-info",
        })
    return destinations


def merge_aten_alert_destinations(destinations, aten_destinations):
    """Merge same-slot ATEN alert table detail into IPMI LAN alert destinations."""
    merged = deepcopy(destinations or [])
    by_slot = {item.get("slot"): item for item in merged}
    additions = deepcopy(aten_destinations or [])
    for addition in additions:
        existing = by_slot.get(addition.get("slot"))
        if existing is None:
            merged.append(addition)
            by_slot[addition.get("slot")] = addition
            continue
        for key in ("web_type", "severity", "severity_code", "severity_unknown", "enabled", "pet_ip",
                    "email_address", "subject_configured", "message_configured", "sender_configured"):
            existing[key] = addition.get(key)
        existing["configured"] = bool(existing.get("configured") or addition.get("configured"))
        existing["empty"] = not existing["configured"]
        existing["partial"] = bool(existing.get("partial") or addition.get("partial"))
    return sorted(merged, key=lambda item: (item.get("slot") is None, item.get("slot")))


def _mark_duplicates(items, label, issues):
    counts = {}
    for item in items:
        counts[item.get("slot")] = counts.get(item.get("slot"), 0) + 1
    duplicates = sorted(slot for slot, count in counts.items() if slot is not None and count > 1)
    for item in items:
        if item.get("slot") in duplicates:
            item["duplicate"] = True
            item["partial"] = True
    for slot in duplicates:
        issues.append(f"duplicate {label} slot {slot}")
    return duplicates


def _destination_reference(policy, destinations):
    if not policy.get("enabled"):
        return None
    explicit = policy.get("destination_slot")
    if explicit is not None:
        matches = [destination["slot"] for destination in destinations if destination.get("slot") == explicit]
    else:
        matches = []
        policy_ip = policy.get("ip_address")
        policy_mac = policy.get("mac_address")
        if policy_ip and policy_mac:
            for destination in destinations:
                if not destination.get("configured"):
                    continue
                if destination.get("ip_address") != policy_ip or destination.get("mac_address") != policy_mac:
                    continue
                if policy.get("channel") is not None and destination.get("channel") != policy.get("channel"):
                    continue
                if (policy.get("destination_type") and destination.get("type")
                        and destination.get("type") != policy.get("destination_type")):
                    continue
                matches.append(destination["slot"])
    unique = sorted(set(matches))
    if len(unique) == 1:
        state = "resolved"
    elif len(unique) > 1:
        state = "ambiguous"
    else:
        state = "unresolved"
    return {"policy": policy.get("slot"), "destination": unique[0] if len(unique) == 1 else None,
            "candidates": unique, "state": state}


def build_alert_inventory(*, info=None, status=None, destinations=None, policies=None, filters=None,
                          smtp=None, source_errors=None, extra_sources=None, present_sources=None):
    """Combine independently parsed read-only sources and resolve references."""
    capabilities = deepcopy(info) if info else {"version": None, "filter_slots": None,
                                                 "policy_slots": None, "actions_supported": []}
    pef_status = deepcopy(status) if status else {"pef_enabled": None, "event_messages_enabled": None,
                                                   "last_sel_record": None, "last_software_event": None,
                                                   "last_bmc_event": None, "timestamp": None,
                                                   "actions_enabled": []}
    destinations_present = destinations is not None
    policies_present = policies is not None
    filters_present = filters is not None
    destinations = deepcopy(destinations or [])
    policies = deepcopy(policies or [])
    filters = deepcopy(filters or [])
    issues = []
    duplicate_slots = {
        "destinations": _mark_duplicates(destinations, "destination", issues),
        "policies": _mark_duplicates(policies, "policy", issues),
        "filters": _mark_duplicates(filters, "filter", issues),
    }

    policy_refs = []
    for policy in policies:
        reference = _destination_reference(policy, destinations)
        if reference is not None:
            policy_refs.append(reference)
            if reference["state"] != "resolved":
                policy["partial"] = True
                issues.append(f"policy slot {policy.get('slot')} destination reference is {reference['state']}")
    filter_refs = []
    for entry in filters:
        if not entry.get("enabled") or not any(action.get("name") == "alert" for action in entry.get("actions", [])):
            continue
        matching = sorted(policy.get("slot") for policy in policies
                          if policy.get("enabled") and policy.get("policy_set") == entry.get("policy_set"))
        state = "resolved" if matching else "unresolved"
        filter_refs.append({"filter": entry.get("slot"), "policy_set": entry.get("policy_set"),
                            "policies": matching, "state": state})
        if state != "resolved":
            entry["partial"] = True
            issues.append(f"filter slot {entry.get('slot')} policy reference is unresolved")

    unknown_actions = any(action.get("unknown") for entry in filters for action in entry.get("actions", []))
    if unknown_actions:
        issues.append("one or more filters contain unknown action bits")
    partial_records = any(item.get("partial") for item in destinations + policies + filters)
    if smtp is not None and smtp.get("partial"):
        partial_records = True
        issues.append("SMTP configuration is incomplete")
    if partial_records:
        issues.append("one or more inventory records are partial")

    result = {
        "inventory_source": "bmc-native",
        "hub_monitor_notifications": "separate",
        "delivery": "inventory-only",
        "capabilities": capabilities,
        "status": pef_status,
        "smtp": deepcopy(smtp) if smtp is not None else {
            "state": "unknown", "server": None, "port": None, "ssl_enabled": None,
            "username_present": None, "password_present": None, "sender_configured": None, "recipient_slots": None, "partial": False,
        },
        "destinations": destinations,
        "policies": policies,
        "filters": filters,
        "references": {"policies_to_destinations": policy_refs, "filters_to_policies": filter_refs},
        "duplicate_slots": duplicate_slots,
        "partial": bool(partial_records),
        "issues": sorted(set(issues)),
        "ambiguities": [
            "upstream ipmitool prints only known action labels, so an unknown action bit can be hidden when a known action is also present",
            "pef policy output has no explicit destination selector; destination references are inferred from matching address metadata",
        ],
        "source_errors": dict(source_errors or {}),
    }
    if present_sources is None:
        sources = [source for source, present in (
            ("ipmi-pef-info", info is not None), ("ipmi-pef-status", status is not None),
            ("ipmi-lan-alert-print", destinations_present), ("ipmi-pef-policy-list", policies_present),
            ("ipmi-pef-filter-list", filters_present), ("aten-web-smtp", smtp is not None)) if present]
    else:
        # Rebuilt/merged inventories carry empty-list fallbacks for failed reads. Presence
        # metadata must come from the original successful reads, not from those placeholders.
        sources = list(dict.fromkeys(present_sources))
    for source in extra_sources or []:
        if source not in sources:
            sources.append(source)
    result["sources"] = sources
    return result


_ACTION_SPEC = {"name": True, "raw": True, "destructive": True, "inert": True, "unknown": True}
ALERT_ALLOWLIST = {
    "inventory_source": True,
    "hub_monitor_notifications": True,
    "delivery": True,
    "capabilities": {"version": True, "filter_slots": True, "policy_slots": True, "actions_supported": [True]},
    "status": {"pef_enabled": True, "event_messages_enabled": True, "last_sel_record": True,
               "last_software_event": True, "last_bmc_event": True, "timestamp": True, "actions_enabled": [True]},
    "smtp": {"state": True, "server": True, "port": True, "ssl_enabled": True, "username_present": True,
             "password_present": True, "sender_configured": True, "recipient_slots": True, "partial": True},
    "destinations": [{"slot": True, "channel": True, "type": True, "acknowledge": True, "retry_interval": True,
                      "retries": True, "gateway": True, "ip_address": True, "mac_address": True,
                      "web_type": True, "severity": True, "severity_code": True, "severity_unknown": True,
                      "enabled": True, "pet_ip": True, "email_address": True, "subject_configured": True,
                      "message_configured": True, "sender_configured": True,
                      "empty": True, "configured": True, "partial": True, "duplicate": True, "source": True}],
    "policies": [{"slot": True, "enabled": True, "policy_set": True, "rule": True, "event_specific": True,
                  "channel": True, "medium": True, "destination_type": True, "destination_slot": True,
                  "ip_address": True, "mac_address": True, "community_present": True, "ack_timeout": True,
                  "retries": True, "partial": True, "duplicate": True, "source": True}],
    "filters": [{"slot": True, "state": True, "preconfigured": True, "enabled": True,
                 "sensor_type": True, "sensor_number": True, "sensor_number_any": True,
                 "severity": True, "severity_unknown": True, "event_class": True,
                 "event_triggers": True, "actions": [_ACTION_SPEC], "policy_set": True,
                 "partial": True, "duplicate": True, "source": True}],
    "references": {
        "policies_to_destinations": [{"policy": True, "destination": True, "candidates": [True], "state": True}],
        "filters_to_policies": [{"filter": True, "policy_set": True, "policies": [True], "state": True}],
    },
    "duplicate_slots": {"destinations": [True], "policies": [True], "filters": [True]},
    "partial": True,
    "issues": [True],
    "ambiguities": [True],
    "source_errors": {"pef_info": True, "pef_status": True, "lan_alert_print": True,
                      "pef_policy_list": True, "pef_filter_list": True, "smtp": True, "aten_alert_info": True},
    "sources": [True],
}

REQUIRED = ("inventory_source", "capabilities.filter_slots", "capabilities.policy_slots")


def adapt_alert_inventory(read, *, server, driver, source, permitted=True, supported=True, clock=None):
    """Run one alert inventory read through the PAR02 redacting result boundary."""
    import time
    import read_adapter
    return read_adapter.adapt_read(
        OPERATION,
        read,
        server=server,
        driver=driver,
        source=source,
        allowlist=ALERT_ALLOWLIST,
        required=REQUIRED,
        permitted=permitted,
        supported=supported,
        clock=clock or time.time,
    )
