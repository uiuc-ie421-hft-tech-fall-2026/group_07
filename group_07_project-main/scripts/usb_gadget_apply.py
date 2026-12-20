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
NETWORK_WARNING = ("NCM is currently exported; switching to kvm removes the target network device. "
                   "Confirm no netboot, rescue root, or operator session depends on it before applying.")


class ProfileApplyError(OSError):
    """A profile transition failure with explicit rollback state."""

    def __init__(self, profile, stage, original, rollback=None):
        message = f"USB profile switch to {profile} failed during {stage}: {original}"
        self.stage = stage
        self.original = original
        self.rollback = rollback
        self.recovery_needed = rollback is not None
        if rollback is not None:
            rollback_stage, rollback_error = rollback
            message += f"; rollback failed during {rollback_stage}: {rollback_error}"
            message += "; manual USB gadget recovery is needed"
        super().__init__(message)


def profile_for(functions):
    ordered = sorted(functions)
    for profile, wanted in FUNCTIONS.items():
        if sorted(wanted) == ordered:
            return profile
    return "custom"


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
    for name in wanted:
        if name == "ncm.usb0":
            continue  # created on demand before the gadget is unbound
        if not (root / "functions" / name).is_dir():
            raise ValueError(f"USB function {name} is unavailable")
    no_op = sorted(wanted) == current
    lun = root / "functions/mass_storage.usb0/lun.0/file"
    media_active = ("mass_storage.usb0" in current and lun.is_file() and bool(lun.read_text().strip()))
    if media_active and not no_op:
        raise ValueError("eject the mounted USB image before switching USB profiles")
    removes_ncm = "ncm.usb0" in current and "ncm.usb0" not in wanted
    return {"profile": profile, "current_profile": profile_for(current), "current": current,
            "wanted": list(wanted), "no_op": no_op, "active_media": media_active,
            "bound_udc": (root / "UDC").read_text().strip(),
            "network_configuration": "unchanged", "target_enumeration": "unverified",
            "network_dependency": "possible_active_use_unknown" if removes_ncm else "none",
            "network_dependency_warning": NETWORK_WARNING if removes_ncm else None}


def _rollback(root, config, udc, old_links, bound_udc, made_ncm, restart):
    try:
        stage = "rollback_unbind"
        udc.write_text("")
        stage = "rollback_clear_links"
        for name in sorted(MANAGED):
            link = config / name
            if link.is_symlink():
                link.unlink()
        stage = "rollback_restore_links"
        for name, target in old_links.items():
            (config / name).symlink_to(target)
        stage = "rollback_bind"
        udc.write_text(bound_udc)
        stage = "rollback_remove_created_ncm"
        if made_ncm:
            try:
                (root / "functions/ncm.usb0").rmdir()
            except OSError:
                pass
        if restart:
            stage = "rollback_reopen_hid"
            restart()
    except Exception as error:  # report the original failure and the recovery state together
        return stage, error
    return None


def apply(root, profile, *, modprobe=None, restart=None):
    root = Path(root)
    state = plan(root, profile)
    if state["no_op"]:
        return {**state, "changed": False, "previous_profile": state["current_profile"],
                "transition": f"{state['current_profile']}->{profile}", "hid_descriptor_reopen": "not_needed"}
    config = root / "configs/c.1"
    udc = root / "UDC"
    old_links = {name: os.readlink(config / name) for name in state["current"]}
    made_ncm = False
    mutated = False
    stage = "create_ncm"
    try:
        if "ncm.usb0" in state["wanted"] and not (root / "functions/ncm.usb0").is_dir():
            if modprobe:
                modprobe()
            (root / "functions/ncm.usb0").mkdir()
            made_ncm = True
        stage = "unbind"
        mutated = True  # a failed write may still have reached configfs
        udc.write_text("")
        stage = "unlink_old_functions"
        for name in state["current"]:
            (config / name).unlink()
        stage = "link_new_functions"
        for name in state["wanted"]:
            function = root / "functions" / name
            if not function.is_dir():
                raise ValueError(f"USB function {name} is unavailable")
            (config / name).symlink_to(function)
        stage = "bind"
        udc.write_text(state["bound_udc"])
        if restart:
            stage = "reopen_hid"
            restart()
    except Exception as error:
        rollback = _rollback(root, config, udc, old_links, state["bound_udc"], made_ncm, restart) if mutated else None
        raise ProfileApplyError(profile, stage, error, rollback) from error
    after = plan(root, profile)
    return {**after, "no_op": False, "changed": True,
            "previous_profile": state["current_profile"], "transition": f"{state['current_profile']}->{profile}",
            "network_dependency": state["network_dependency"],
            "network_dependency_warning": state["network_dependency_warning"],
            "hid_descriptor_reopen": "web_restart" if restart else "caller_required"}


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
