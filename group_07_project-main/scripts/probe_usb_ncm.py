#!/usr/bin/env python3
"""Read-only USB NCM preparation probe; never changes a gadget or network."""

import argparse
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


def attribute(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def target_probe(usb_dir=Path("/sys/bus/usb/devices")):
    """Observe the hub's NCM control interfaces from the Linux host side."""
    result = {"firmware_boot": "unverified", "target_enumeration": "not_observed",
              "interfaces": []}
    try:
        entries = sorted(usb_dir.iterdir())
    except OSError:
        result["target_enumeration"] = "unknown"
        return result
    # 1d6b:0104 is reused by other Linux gadgets. Check the strings from
    # usb_gadget.sh too. These descriptors identify candidates, not trusted peers.
    for interface in entries:
        device, sep, _ = interface.name.partition(":")
        if not sep or attribute(interface / "bInterfaceClass") != "02":
            continue
        if (attribute(interface / "bInterfaceSubClass") or "").lower() != "0d":
            continue
        parent = usb_dir / device
        if (attribute(parent / "idVendor"), attribute(parent / "idProduct"),
                attribute(parent / "manufacturer"), attribute(parent / "product")) != (
                "1d6b", "0104", "PiKVM", "Composite KVM Device"):
            continue
        try:
            driver = (interface / "driver").resolve(strict=True).name
        except (OSError, RuntimeError):
            driver = None
        try:
            names = sorted(net.name for net in (interface / "net").iterdir())
        except OSError:
            names = []
        result["interfaces"].append({"interface": interface.name, "driver": driver, "net": names})
    if result["interfaces"]:
        result["target_enumeration"] = "descriptor_seen"
        if any(row["driver"] == "cdc_ncm" and row["net"] for row in result["interfaces"]):
            result["target_enumeration"] = "linux_netdev"
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", action="store_true",
                        help="inspect USB enumeration on the Linux target instead of the gadget hub")
    args = parser.parse_args()
    print(json.dumps(target_probe() if args.target else probe(), separators=(",", ":")))
