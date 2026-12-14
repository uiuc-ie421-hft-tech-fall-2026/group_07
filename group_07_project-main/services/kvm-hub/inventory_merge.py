"""Read-only comparison of explicitly linked rescue DMI and BMC FRU identity."""


FIELDS = {
    "manufacturer": ("system", "vendor", "Product Manufacturer"),
    "model": ("system", "product", "Product Name"),
    "serial": ("system", "serial", "Product Serial"),
    "board": ("board", "name", "Board Product"),
    "board_serial": ("board", "serial", "Board Serial"),
    "bios_version": ("bios", "version", None),
}


def merge(server, machine_id, dmi, bmc):
    """Keep both sources and flag disagreements; never overwrite an observation."""
    fru = bmc.get("fru") or {}
    fields = {}
    for name, (group, key, fru_key) in FIELDS.items():
        left = (dmi.get(group) or {}).get(key) if dmi else None
        right = fru.get(fru_key) if fru_key else None
        left = left if isinstance(left, str) and left else None
        right = right if isinstance(right, str) and right else None
        fields[name] = {"value": left or right or None,
                        "source": "linux_dmi" if left else "bmc_fru" if right else None,
                        "dmi": left, "bmc": right,
                        "conflict": bool(left and right and left.strip().casefold() != right.strip().casefold())}
    return {"server": server, "machine_id": machine_id, "linked_by": "explicit_config",
            "dmi": dmi, "bmc": bmc, "fields": fields}


PLACEHOLDERS = {"", "unknown", "unspecified", "none", "n/a", "not specified",
                "to be filled by o.e.m.", "to be filled by oem"}


def candidates(server, machines, bmc):
    """Rank identity evidence for review, without linking a BMC to any machine."""
    found = []
    for machine in machines:
        if not isinstance(machine, dict) or not isinstance(machine.get("machine_id"), str):
            continue
        fields = merge(server, machine["machine_id"], machine, bmc)["fields"]
        comparable = {name: field for name, field in fields.items()
                      if isinstance(field["dmi"], str) and isinstance(field["bmc"], str)
                      and field["dmi"].strip().casefold() not in PLACEHOLDERS
                      and field["bmc"].strip().casefold() not in PLACEHOLDERS}
        matches = [name for name, field in comparable.items() if not field["conflict"]]
        conflicts = [name for name, field in comparable.items() if field["conflict"]]
        strong = any(name in matches for name in ("serial", "board_serial"))
        status = "conflict" if conflicts else "strong" if strong else "possible" if len(matches) >= 2 else "insufficient"
        found.append({"machine_id": machine["machine_id"], "status": status,
                      "matches": matches, "conflicts": conflicts,
                      "fields": {name: {"dmi": field["dmi"], "bmc": field["bmc"],
                                        "conflict": field["conflict"]}
                                 for name, field in comparable.items()},
                      "product": (machine.get("system") or {}).get("product"),
                      "observed_at": machine.get("observed_at")})
    order = {"strong": 0, "possible": 1, "insufficient": 2, "conflict": 3}
    return sorted(found, key=lambda item: (order[item["status"]], item["machine_id"]))
