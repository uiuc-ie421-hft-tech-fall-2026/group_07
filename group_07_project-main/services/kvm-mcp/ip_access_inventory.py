"""Read-only BMC IP access control (integrated firewall) inventory.

Two Supermicro/ATEN read surfaces publish the same facts: whether the
firewall is enabled, its default policy, and the ordered rule table of
address/mask plus accept/drop. The ATEN web interface reads the state
through the ipmi.cgi `IP_ACCESS_CTRL.XML` reply — an `IP_ACCESS_CONTROL`
element with a STATE attribute and FW_RULE children carrying PRIORITY, IP
and POLICY attributes — and SMCIPMITool prints the same table for
`ipmi oem x10cfg ipCtrl list`. Both surfaces are documented only by vendor
web artifacts and community output, so every field keeps per-source
provenance and conflicting reports are never arbitrated by precedence.

There is no write path here. Rules are network identifiers by nature: the
model reports what the BMC's own firewall is configured to admit, nothing
about the network beyond it, and empty table rows are absence, never a
wildcard rule.
"""

import xml.etree.ElementTree as ET


OPERATION = "ip_access_inventory"
ATEN_SOURCE = "aten-web-ip-access-ctrl"
SMC_SOURCE = "smcipmitool-x10cfg-ipctrl-list"


def _text(value):
    text = str(value or "").strip()
    if not text or text.lower() == "null":
        return None
    return text


def _policy(value):
    text = _text(value)
    if text is None:
        return None
    folded = text.lower()
    if folded in ("accept", "drop"):
        return folded
    return None  # an unrecognized policy is uncertainty, never a guess


def _enabled(value):
    text = _text(value)
    if text is None:
        return None
    folded = text.lower()
    if folded in ("enable", "enabled", "on", "1", "true", "yes"):
        return True
    if folded in ("disable", "disabled", "off", "0", "false", "no"):
        return False
    return None


def _rule(priority, address, policy):
    return {"priority": priority, "address": address, "policy": _policy(policy)}


def parse_aten_ip_access_ctrl(text):
    """Parse the read-only ATEN `IP_ACCESS_CTRL.XML` reply.

    Only STATE, DEFAULT_POLICY and the FW_RULE PRIORITY/IP/POLICY attributes
    are read — the same fields the firmware's own page consumes. Anything
    else in the XML is ignored, and a rule without an address is absent, not
    a wildcard. The IP attribute is preserved exactly as reported, including
    whatever mask notation the firmware uses; splitting it would guess at
    firmware formatting this adapter has not verified.
    """
    try:
        root = ET.fromstring(text or "")
    except (ET.ParseError, TypeError, ValueError) as error:
        raise ValueError("malformed IP_ACCESS_CTRL XML") from error
    element = root if root.tag == "IP_ACCESS_CONTROL" else root.find(".//IP_ACCESS_CONTROL")
    if element is None:
        raise ValueError("IP_ACCESS_CTRL XML has no IP_ACCESS_CONTROL element")
    rules = []
    for child in element.iter("FW_RULE"):
        address = _text(child.attrib.get("IP"))
        if address is None:
            continue  # an empty slot is not a rule
        priority = _text(child.attrib.get("PRIORITY"))
        rules.append(_rule(priority, address, child.attrib.get("POLICY")))
    return {
        "enabled": _enabled(element.attrib.get("STATE")),
        "default_policy": _policy(element.attrib.get("DEFAULT_POLICY")),
        "rules": rules,
        "source": ATEN_SOURCE,
    }


def parse_smc_ipctrl_list(text):
    """Parse Supermicro's read-only `ipmi oem x10cfg ipCtrl list` output.

    The table is pipe-separated: a header row carrying the On/Off state,
    then numbered rows of address/mask and policy. Rows with no address are
    empty slots. Truncated output leaves later rows absent rather than
    inventing them; unrecognized policies stay null.
    """
    result = {"enabled": None, "default_policy": None, "rules": [], "source": SMC_SOURCE}
    seen = False
    for raw_line in (text or "").splitlines():
        cells = [cell.strip() for cell in raw_line.split("|")]
        if len(cells) < 2:
            continue
        head = " ".join(cells[0].lower().split())
        if head == "ip access control":
            result["enabled"] = _enabled(cells[1])
            seen = True
            continue
        if head.startswith("rule no") or set(head) <= {"-"} or not head.isdigit():
            continue
        if len(cells) < 3:
            continue
        seen = True
        address = _text(cells[1])
        if address is None:
            continue  # empty slot
        rules = result["rules"]
        rules.append(_rule(cells[0], address, cells[2]))
    if not seen:
        raise ValueError("output has no IP access control fields")
    return result


def _source(report):
    source = report.get("source")
    return source if isinstance(source, str) and source else "unknown-source"


def _append_unique(items, value):
    if value not in items:
        items.append(value)


def _rule_key(rule):
    return (rule.get("priority"), rule.get("address"), rule.get("policy"))


def normalize(*reports):
    """Merge independent read reports while retaining per-field provenance.

    Scalar fields follow the shared rule: equal values reinforce, different
    non-null values conflict, and null means unpublished. The rule table is
    compared as one ordered whole — partial-table agreement is not evidence,
    because a firewall differs exactly in the rows that differ.
    """
    reports = [report for report in reports if isinstance(report, dict)]
    all_sources = []
    for report in reports:
        _append_unique(all_sources, _source(report))

    result = {"sources": all_sources, "conflict_count": 0, "conflicts": []}
    conflicts = []

    for key, section, value_key, dotted in (
            ("enabled", "control", "enabled", "control.enabled"),
            ("default_policy", "default_policy", "value", "default_policy.value")):
        observations = []
        sources = []
        for report in reports:
            value = report.get(key)
            if value is None:
                continue
            source = _source(report)
            observations.append({"source": source, "value": value})
            _append_unique(sources, source)
        values = []
        for observation in observations:
            if observation["value"] not in values:
                values.append(observation["value"])
        if len(values) == 1:
            value, state = values[0], "reported"
        elif values:
            value, state = None, "conflict"
            conflicts.append({"field": dotted, "observations": observations})
        else:
            value, state = None, "unknown"
        result[section] = {value_key: value, "state": state, "sources": sources}

    tables = []
    rule_sources = []
    for report in reports:
        rules = report.get("rules")
        if not isinstance(rules, list) or not rules:
            continue  # an empty or unpublished table is not evidence of emptiness
        source = _source(report)
        tables.append({"source": source, "rules": [_rule_key(rule) for rule in rules]})
        _append_unique(rule_sources, source)
    distinct = []
    for table in tables:
        if table["rules"] not in distinct:
            distinct.append(table["rules"])
    if len(distinct) == 1:
        entries = [{"priority": priority, "address": address, "policy": policy}
                   for priority, address, policy in tables[0]["rules"]]
        rules_state = "reported"
    elif distinct:
        entries = []
        rules_state = "conflict"
        conflicts.append({"field": "rules.entries",
                          "observations": [{"source": table["source"], "rule_count": len(table["rules"])}
                                           for table in tables]})
    else:
        entries = []
        rules_state = "unknown"
    result["rules"] = {"entries": entries, "state": rules_state, "sources": rule_sources,
                       "count": len(entries) if rules_state == "reported" else None}
    result["conflicts"] = conflicts
    result["conflict_count"] = len(conflicts)
    return result
