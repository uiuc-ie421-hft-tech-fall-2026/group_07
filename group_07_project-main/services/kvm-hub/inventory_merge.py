"""Read-only comparison of explicitly linked rescue DMI and BMC FRU identity.

The comparison never writes an association.  It preserves the value, source and
time metadata offered by each side, and it makes duplicate or ambiguous identity
evidence explicit so a person can review it before editing protected configuration.
"""

import json


FIELDS = {
    "manufacturer": ("system", "vendor", "Product Manufacturer"),
    "model": ("system", "product", "Product Name"),
    "serial": ("system", "serial", "Product Serial"),
    "uuid": ("system", "uuid", ("Product UUID", "System UUID", "UUID")),
    "board": ("board", "name", "Board Product"),
    "board_serial": ("board", "serial", "Board Serial"),
    "bios_version": ("bios", "version", None),
}
UNIQUE_FIELDS = ("serial", "board_serial", "uuid")


def _text(value):
    return value if isinstance(value, str) and value else None


def _fru_value(fru, keys):
    if isinstance(keys, str):
        keys = (keys,)
    for key in keys or ():
        value = _text(fru.get(key))
        if value:
            return value
    return None


def _timestamp(record, *names):
    if not isinstance(record, dict):
        return None
    for name in names:
        value = record.get(name)
        if isinstance(value, str) and value:
            return value
    return None


def _record_source(record, source, machine=False):
    """Provenance common to a whole inventory record."""
    result = {"source": source,
              "observed_at": _timestamp(record, "observed_at"),
              "recorded_at": _timestamp(record, "recorded_at"),
              "read_at": _timestamp(record, "read_at", "at")}
    if machine:
        machine_id = record.get("machine_id") if isinstance(record, dict) else None
        result["machine_id"] = machine_id if isinstance(machine_id, str) else None
        if isinstance(record, dict):
            via = record.get("transport", record.get("recorded_by"))
            if via in ("rescue_nfs", "rescue_iscsi") and via == record.get("recorded_by"):
                result["transport"] = via
    return result


def _value_source(value, record, source, machine=False):
    """One value with the record provenance that must survive a merge."""
    result = dict(_record_source(record, source, machine))
    result["value"] = value
    if value is None:
        result["source"] = None
    return result


def merge(server, machine_id, dmi, bmc):
    """Keep both sources and flag disagreements; never overwrite an observation.

    The legacy ``value``/``source`` pair prefers the reviewed host DMI value when
    both sides offer one.  On a conflict that is only a display preference: both
    original values and their timestamps remain in ``field_provenance`` and its
    ``resolution`` says exactly what happened.  A vendor placeholder is kept as
    observed but counts as missing for the value, source and conflict.
    """
    fru = bmc.get("fru") or {}
    fields = {}
    provenance = {}
    for name, (group, key, fru_key) in FIELDS.items():
        left = (dmi.get(group) or {}).get(key) if dmi else None
        right = _fru_value(fru, fru_key)
        left = left if isinstance(left, str) and left else None
        host = left if _meaningful(left) else None
        board = right if _meaningful(right) else None
        conflict = bool(host and board and _normal(host) != _normal(board))
        if conflict:
            resolution = "conflict_linux_dmi_preferred"
        elif host and board:
            resolution = "agree"
        elif host:
            resolution = "linux_dmi_only"
        elif board:
            resolution = "bmc_fru_only"
        else:
            resolution = "missing"
        fields[name] = {"value": host or board,
                        "source": "linux_dmi" if host else "bmc_fru" if board else None,
                        "dmi": left, "bmc": right,
                        "conflict": conflict}
        provenance[name] = {
            "resolution": resolution,
            "dmi": _value_source(left, dmi, "linux_dmi", machine=True),
            "bmc": _value_source(right, bmc, "bmc_fru"),
        }
    return {"server": server, "machine_id": machine_id, "linked_by": "explicit_config",
            "dmi": dmi, "bmc": bmc, "fields": fields, "field_provenance": provenance,
            "sources": {"dmi": _record_source(dmi, "linux_dmi", machine=True),
                        "bmc": _record_source(bmc, "bmc_fru")},
            "dmi_observed_at": _timestamp(dmi, "observed_at"),
            "dmi_recorded_at": _timestamp(dmi, "recorded_at"),
            "bmc_observed_at": _timestamp(bmc, "observed_at", "read_at", "at")}


PLACEHOLDERS = {"", "unknown", "unspecified", "none", "n/a", "not specified",
                "to be filled by o.e.m.", "to be filled by oem"}


def _canonical(machine):
    try:
        return json.dumps(machine, sort_keys=True, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        return repr(machine)


def _machine_time_key(machine):
    """Deterministic newest-first ordering, independent of input order."""
    return (_timestamp(machine, "observed_at") or "",
            _timestamp(machine, "recorded_at") or "",
            _canonical(machine))


def _normal(value):
    return value.strip().casefold() if isinstance(value, str) else ""


def _meaningful(value):
    return isinstance(value, str) and _normal(value) not in PLACEHOLDERS


def _machine_value(machine, name):
    group, key, _ = FIELDS[name]
    return _text((machine.get(group) or {}).get(key)) if isinstance(machine, dict) else None


def _duplicate_id_conflicts(records):
    """Fields for which records sharing one machine ID disagree with each other."""
    conflicts = []
    for name in FIELDS:
        values = {_normal(_machine_value(machine, name)) for machine in records
                  if _meaningful(_machine_value(machine, name))}
        if len(values) > 1:
            conflicts.append(name)
    return conflicts


def _representative(records):
    """The newest record in one ID group, with a deterministic tie-break."""
    return sorted(records, key=_machine_time_key, reverse=True)[0]


def _duplicate_identity_fields(representatives):
    """machine_id -> unique identity fields also claimed by a different machine ID."""
    owners = {}
    for machine_id, machine in representatives.items():
        for name in UNIQUE_FIELDS:
            value = _machine_value(machine, name)
            if _meaningful(value):
                owners.setdefault((name, _normal(value)), set()).add(machine_id)
    duplicated = {machine_id: set() for machine_id in representatives}
    for (name, _), machine_ids in owners.items():
        if len(machine_ids) > 1:
            for machine_id in machine_ids:
                duplicated[machine_id].add(name)
    return {machine_id: sorted(fields) for machine_id, fields in duplicated.items()}


def candidates(server, machines, bmc):
    """Rank identity evidence for review, without linking a BMC to any machine.

    Records with no machine ID cannot be reviewed by ID and are ignored.  Records
    sharing an ID are first reduced deterministically by observation/import time.
    If those records disagree about identity, the candidate is ``unresolved``:
    input order must never decide which physical host the ID means.  If one unique
    serial/UUID is claimed by two machine IDs, a BMC match is ``ambiguous`` and
    still requires a reviewed, explicit configuration change.
    """
    groups = {}
    for machine in machines or []:
        if not isinstance(machine, dict) or not isinstance(machine.get("machine_id"), str):
            continue
        groups.setdefault(machine["machine_id"], []).append(machine)

    representatives = {}
    duplicate_ids = {}
    for machine_id, records in groups.items():
        representatives[machine_id] = _representative(records)
        duplicate_ids[machine_id] = _duplicate_id_conflicts(records) if len(records) > 1 else []
    duplicated_identity = _duplicate_identity_fields(representatives)

    found = []
    for machine_id in sorted(representatives):
        machine = representatives[machine_id]
        merged = merge(server, machine_id, machine, bmc)
        fields = merged["fields"]
        comparable = {name: field for name, field in fields.items()
                      if isinstance(field["dmi"], str) and isinstance(field["bmc"], str)
                      and field["dmi"].strip().casefold() not in PLACEHOLDERS
                      and field["bmc"].strip().casefold() not in PLACEHOLDERS}
        matches = [name for name, field in comparable.items() if not field["conflict"]]
        conflicts = [name for name, field in comparable.items() if field["conflict"]]
        strong = any(name in matches for name in UNIQUE_FIELDS)
        id_conflicts = duplicate_ids[machine_id]
        duplicated = duplicated_identity.get(machine_id, [])
        ambiguous = strong and bool(set(matches) & set(duplicated))
        if id_conflicts:
            status = "unresolved"
        elif ambiguous:
            status = "ambiguous"
        elif conflicts:
            status = "conflict"
        elif strong:
            status = "strong"
        elif len(matches) >= 2:
            status = "possible"
        else:
            status = "insufficient"
        found.append({"machine_id": machine_id, "status": status,
                      "matches": matches, "conflicts": conflicts,
                      "review_required": True,
                      "automatic_link": False,
                      "duplicate_id": len(groups[machine_id]) > 1,
                      "duplicate_id_conflicts": id_conflicts,
                      "duplicate_identity": duplicated,
                      "fields": {name: {"dmi": field["dmi"], "bmc": field["bmc"],
                                        "conflict": field["conflict"]}
                                 for name, field in comparable.items()},
                      "field_provenance": {name: merged["field_provenance"][name]
                                           for name in comparable},
                      "product": (machine.get("system") or {}).get("product"),
                      "source": machine.get("source"),
                      "observed_at": machine.get("observed_at"),
                      "recorded_at": machine.get("recorded_at")})
    order = {"strong": 0, "ambiguous": 1, "possible": 2, "insufficient": 3,
             "conflict": 4, "unresolved": 5}
    return sorted(found, key=lambda item: (order[item["status"]], item["machine_id"]))


def link_state(server, targets):
    """The explicit inventory binding for one configured server.

    ``explicit`` means exactly one BMC target names the inventory ID.  It is not
    proof that the physical review happened; it is the only state in which the
    product may consume that inventory as host evidence.  ``ambiguous`` means the
    same ID was configured on multiple servers, so inventory evidence must stay
    inactive until a person makes the protected configuration unambiguous.
    """
    target = (targets or {}).get(server) or {}
    if not isinstance(target, dict):
        target = {}
    configured = target.get("inventory_id")
    machine_id = configured if isinstance(configured, str) and configured else None
    if not machine_id:
        return {"machine_id": None, "status": "missing", "linked": False, "servers": []}
    servers = sorted(name for name, entry in (targets or {}).items()
                     if isinstance(entry, dict) and entry.get("inventory_id") == machine_id)
    unique = len(servers) == 1 and servers[0] == server
    return {"machine_id": machine_id,
            "status": "explicit" if unique else "ambiguous",
            "linked": bool(unique), "servers": servers}
