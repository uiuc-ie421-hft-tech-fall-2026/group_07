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
