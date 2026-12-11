#!/usr/bin/env python3
"""Read-only USB NCM preparation probe; never changes a gadget or network."""

import gzip
import json
from pathlib import Path


def kernel_ncm(config):
    try:
        with gzip.open(config, "rt", encoding="ascii", errors="replace") as stream:
            options = {}
            for line in stream:
                if line.startswith(("CONFIG_USB_F_NCM=", "CONFIG_USB_CONFIGFS_NCM=")):
                    key, value = line.strip().split("=", 1)
                    options[key] = value
        values = (options.get("CONFIG_USB_F_NCM"), options.get("CONFIG_USB_CONFIGFS_NCM"))
        return "built_in" if values == ("y", "y") else "module" if all(value in ("y", "m") for value in values) else "unavailable"
    except (OSError, EOFError):
        return "unknown"


def probe(udc_dir=Path("/sys/class/udc"), config=Path("/proc/config.gz"),
          functions_dir=Path("/sys/kernel/config/usb_gadget/pikvm/functions"),
          net_dir=Path("/sys/class/net")):
    try:
        controllers = sorted(path.name for path in udc_dir.iterdir())[:16]
    except OSError:
        controllers = []
    try:
        functions = sorted(path.name for path in functions_dir.iterdir())[:32]
    except OSError:
        functions = []
    return {"udc_controllers": controllers,
            "kernel_ncm": kernel_ncm(config),
            "ncm_function_present": any(name.startswith("ncm.") for name in functions),
            "usb0_present": (net_dir / "usb0").exists(),
            "target_enumeration": "unverified"}


if __name__ == "__main__":
    print(json.dumps(probe(), separators=(",", ":")))
