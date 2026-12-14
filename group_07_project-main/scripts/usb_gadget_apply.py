#!/usr/bin/env python3
"""Opt-in ConfigFS USB profiles. No network address or DHCP is configured here."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


FUNCTIONS = {
    "kvm": ("hid.usb0", "hid.usb1", "mass_storage.usb0"),
    "netboot": ("hid.usb0", "hid.usb1", "ncm.usb0"),
    "full": ("hid.usb0", "hid.usb1", "mass_storage.usb0", "ncm.usb0"),
}
MANAGED = set(FUNCTIONS["full"])


def plan(root, profile):
    if profile not in FUNCTIONS:
        raise ValueError("unknown USB profile")
    root = Path(root)
    config = root / "configs/c.1"
    if not config.is_dir() or not (root / "UDC").is_file():
        raise ValueError("PiKVM ConfigFS gadget is unavailable")
    current = sorted(name for name in MANAGED if (config / name).is_symlink())
    wanted = FUNCTIONS[profile]
    for name in ("hid.usb0", "hid.usb1"):
        if not (root / "functions" / name).is_dir():
            raise ValueError(f"required HID function {name} is unavailable")
    lun = root / "functions/mass_storage.usb0/lun.0/file"
    if "mass_storage.usb0" in current and "mass_storage.usb0" not in wanted:
        if lun.is_file() and lun.read_text().strip():
            raise ValueError("eject the mounted USB image before switching to netboot")
    return {"profile": profile, "current": current, "wanted": list(wanted),
            "bound_udc": (root / "UDC").read_text().strip(),
            "network_configuration": "unchanged", "target_enumeration": "unverified"}


def apply(root, profile, *, modprobe=None, restart=None):
    root = Path(root)
    state = plan(root, profile)
    config = root / "configs/c.1"
    udc = root / "UDC"
    old_links = {name: os.readlink(config / name) for name in state["current"]}
    made_ncm = False
    if "ncm.usb0" in state["wanted"] and not (root / "functions/ncm.usb0").is_dir():
        if modprobe:
            modprobe()
        (root / "functions/ncm.usb0").mkdir()
        made_ncm = True
    try:
        udc.write_text("")
        for name in state["current"]:
            (config / name).unlink()
        for name in state["wanted"]:
            function = root / "functions" / name
            if not function.is_dir():
                raise ValueError(f"USB function {name} is unavailable")
            (config / name).symlink_to(function)
        udc.write_text(state["bound_udc"])
        if restart:
            restart()
    except Exception:
        udc.write_text("")
        for name in MANAGED:
            link = config / name
            if link.is_symlink():
                link.unlink()
        for name, target in old_links.items():
            (config / name).symlink_to(target)
        udc.write_text(state["bound_udc"])
        if made_ncm:
            try:
                (root / "functions/ncm.usb0").rmdir()
            except OSError:
                pass
        if restart:
            restart()
        raise
    return plan(root, profile)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=FUNCTIONS)
    parser.add_argument("--apply", action="store_true", help="unbind, switch, and rebind the live gadget")
    parser.add_argument("--no-web-restart", action="store_true",
                        help="caller owns HID descriptor reopening (kvm-web API only)")
    parser.add_argument("--root", type=Path, default=Path("/sys/kernel/config/usb_gadget/pikvm"))
    args = parser.parse_args(argv)
    if args.no_web_restart and not args.apply:
        parser.error("--no-web-restart requires --apply")
    try:
        if args.apply:
            if args.root != Path("/sys/kernel/config/usb_gadget/pikvm"):
                parser.error("--apply only supports the live PiKVM gadget")
            result = apply(args.root, args.profile,
                           modprobe=lambda: subprocess.run(["modprobe", "usb_f_ncm"], check=True),
                           restart=None if args.no_web_restart else
                           lambda: subprocess.run(["systemctl", "restart", "kvm-web"], check=True))
        else:
            result = plan(args.root, args.profile)
        print(json.dumps(result, separators=(",", ":")))
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"USB profile unavailable: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
