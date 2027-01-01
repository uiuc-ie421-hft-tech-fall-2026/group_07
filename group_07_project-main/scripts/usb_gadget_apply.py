#!/usr/bin/env python3
"""Opt-in ConfigFS USB profiles. No network address or DHCP is configured here."""

import argparse
import json
import os
from pathlib import Path
import stat
import subprocess
import sys


FUNCTIONS = {
    "kvm": ("hid.usb0", "hid.usb1", "mass_storage.usb0"),
    "netboot": ("hid.usb0", "hid.usb1", "ncm.usb0"),
    "full": ("hid.usb0", "hid.usb1", "mass_storage.usb0", "ncm.usb0"),
}
MANAGED = set(FUNCTIONS["full"])
ACM_PROFILE = "acm-console"
ACM_FUNCTION = "acm.usb0"
ACM_COMPOSITION = FUNCTIONS["full"] + (ACM_FUNCTION,)
ENDPOINT_COSTS = {
    "hid.usb0": {"interrupt_in": 1, "interrupt_out": 1},
    "hid.usb1": {"interrupt_in": 1, "interrupt_out": 1},
    "mass_storage.usb0": {"bulk_in": 1, "bulk_out": 1},
    # CDC control has one interrupt-IN endpoint; CDC data is bulk in both directions.
    "ncm.usb0": {"interrupt_in": 1, "bulk_in": 1, "bulk_out": 1},
    ACM_FUNCTION: {"interrupt_in": 1, "bulk_in": 1, "bulk_out": 1},
}
INTERFACE_ROLES = {
    "hid.usb0": "keyboard HID",
    "hid.usb1": "mouse HID",
    "mass_storage.usb0": "virtual storage",
    "ncm.usb0": "CDC NCM network control and data",
    ACM_FUNCTION: "CDC ACM control and data; no login service attached",
}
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


def mass_storage_luns(root):
    """Return mass-storage LUN state keyed by numeric index."""
    base = Path(root) / "functions/mass_storage.usb0"
    if not base.is_dir():
        return {}
    result = {}
    for child in sorted(base.iterdir()):
        if not child.is_dir() or not child.name.startswith("lun.") or not child.name[4:].isdigit():
            continue
        values = {}
        for name in ("file", "ro", "removable", "cdrom"):
            path = child / name
            values[name] = path.read_text().strip() if path.is_file() else None
        index = int(child.name[4:])
        result[index] = {"index": index, "file": values["file"] or "",
                         "ro": None if values["ro"] is None else values["ro"] == "1",
                         "removable": None if values["removable"] is None else values["removable"] == "1",
                         "cdrom": None if values["cdrom"] is None else values["cdrom"] == "1"}
    return result


def active_mass_media(root):
    return {index: state["file"] for index, state in mass_storage_luns(root).items() if state["file"]}


def linked_config_functions(config):
    """All active ConfigFS composition links, including functions this helper does not manage."""
    config = Path(config)
    if not config.is_dir():
        return []
    return sorted(child.name for child in config.iterdir() if child.is_symlink())


def _normalize_lun_requests(luns, requests):
    if isinstance(requests, dict):
        normalized = {}
        for raw_index, raw_path in requests.items():
            text = str(raw_index)
            if not text.isdigit():
                raise ValueError("LUN indexes must be numeric")
            index = int(text)
            if index in normalized:
                raise ValueError("duplicate LUN index")
            if index not in luns:
                raise ValueError(f"LUN {index} is unavailable")
            normalized[index] = raw_path
        return normalized
    if len(luns) == 1:
        return {next(iter(luns)): requests}
    raise ValueError("an explicit LUN index is required when more than one LUN exists")


def _media_identity(raw_path, index):
    path = Path(str(raw_path))
    if not path.is_absolute():
        raise ValueError(f"LUN {index} backing media must be an absolute path")
    try:
        info = path.stat()
    except OSError as error:
        raise ValueError(f"LUN {index} backing medium is absent: {path}") from error
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"LUN {index} backing medium must be a regular file fixture")
    return {"input": str(path), "resolved": str(path.resolve()),
            "device": info.st_dev, "inode": info.st_ino, "size": info.st_size}


def plan_lun_media(root, requests):
    """Validate explicit read-only LUN media changes before any fixture write.

    A scalar path is the backward-compatible single-LUN form. With multiple
    LUNs the caller must provide a mapping such as {0: image_a, 1: image_b};
    empty values eject that medium. This function performs no mutation.
    """
    root = Path(root)
    luns = mass_storage_luns(root)
    if not luns:
        raise ValueError("mass-storage LUN descriptors are unavailable")
    if len(luns) > 1 and any(state["ro"] is not True for state in luns.values()):
        raise ValueError("dual-LUN media requires read-only LUN descriptors")
    normalized = _normalize_lun_requests(luns, requests)
    prospective = {index: state["file"] for index, state in luns.items()}
    request_identities = {}
    writes = []
    for index, raw_path in sorted(normalized.items()):
        raw_text = "" if raw_path is None else str(raw_path)
        attaching = bool(raw_text.strip())
        identity = _media_identity(raw_text, index) if attaching else None
        if identity:
            request_identities[index] = identity
            prospective[index] = identity["resolved"]
        else:
            prospective[index] = ""
        current = luns[index]["file"]
        writes.append({"lun": index, "action": "attach" if attaching else "eject",
                       "current": current, "target": None if identity is None else identity["resolved"],
                       "identity": identity, "changed": (identity["resolved"] if identity else "") != current,
                       "flags": {"ro": luns[index]["ro"], "removable": luns[index]["removable"],
                                 "cdrom": luns[index]["cdrom"]}})
    attachments = {}
    resolved_paths = {}
    for index, media in sorted(prospective.items()):
        if not media:
            continue
        identity = request_identities.get(index)
        if identity is None:
            identity = _media_identity(media, index)
        key = (identity["device"], identity["inode"])
        if key in attachments:
            raise ValueError("two LUN names resolve to the same backing file")
        attachments[key] = index
        resolved = identity["resolved"]
        if resolved in resolved_paths:
            raise ValueError("two LUN names resolve to the same backing file")
        resolved_paths[resolved] = index
    return {"luns": luns, "multi_lun": len(luns) > 1, "writes": writes,
            "udc_cycle_required": any(write["changed"] for write in writes),
            "live_rebind": "rejected_unbind_required", "applied": False,
            "live_usb_controller": "unchanged"}


def apply_lun_media_fixture(root, requests):
    """Apply validated media writes to a fake ConfigFS tree only.

    This prototype deliberately refuses a bound gadget: production callers must
    unbind/rebind around any media change, and this helper does not emulate or
    perform that controller transition.
    """
    root = Path(root)
    planned = plan_lun_media(root, requests)
    udc = root / "UDC"
    if udc.is_file() and udc.read_text().strip():
        raise ValueError("unbind the gadget before changing LUN media")
    for write in planned["writes"]:
        target = write["target"] or ""
        (root / f"functions/mass_storage.usb0/lun.{write['lun']}/file").write_text(target)
    return {**planned, "applied": True, "after": mass_storage_luns(root),
            "fixture_only": True, "live_usb_controller": "unchanged"}



def endpoint_requirements(functions=ACM_COMPOSITION):
    totals = {"interrupt_in": 0, "interrupt_out": 0, "bulk_in": 0, "bulk_out": 0}
    for name in functions:
        for kind, count in ENDPOINT_COSTS.get(name, {}).items():
            totals[kind] += count
    return totals


def function_table(functions=ACM_COMPOSITION):
    return [{"function": name, "interfaces": INTERFACE_ROLES[name],
             "endpoints": dict(ENDPOINT_COSTS.get(name, {}))} for name in functions]


def _controller_capabilities(controller):
    endpoints = controller.get("endpoints") if isinstance(controller, dict) else None
    endpoints = endpoints if isinstance(endpoints, dict) else {}
    capacity = {}
    for kind in ("interrupt_in", "interrupt_out", "bulk_in", "bulk_out"):
        value = endpoints.get(kind)
        capacity[kind] = value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None
    functions = controller.get("functions") if isinstance(controller, dict) else None
    declared = functions.get(ACM_FUNCTION) if isinstance(functions, dict) else None
    return capacity, declared if isinstance(declared, bool) else None


def acm_assessment(root, controller=None):
    """Read-only endpoint/function assessment for a disabled ACM preview profile."""
    root = Path(root)
    config = root / "configs/c.1"
    udc = root / "UDC"
    gadget_available = config.is_dir() and udc.is_file()
    current = sorted(child.name for child in config.iterdir() if child.is_symlink()) if gadget_available else []
    unmanaged = sorted(name for name in current if name not in MANAGED)
    required = endpoint_requirements()
    capacity, declared = _controller_capabilities(controller or {})
    acm_exists = (root / "functions" / ACM_FUNCTION).is_dir()
    if declared is False:
        function_state = "unsupported"
    elif declared is True or acm_exists:
        function_state = "available"
    else:
        function_state = "unknown"
    shortfalls = sorted(kind for kind, needed in required.items()
                        if capacity[kind] is not None and capacity[kind] < needed)
    if shortfalls:
        endpoint_state = "insufficient"
    elif any(capacity[kind] is None for kind in required):
        endpoint_state = "unknown"
    else:
        endpoint_state = "sufficient"
    if function_state == "unsupported":
        decision = "unsupported_function"
    elif endpoint_state == "insufficient":
        decision = "infeasible_insufficient_endpoints"
    elif function_state == "unknown" or endpoint_state == "unknown":
        decision = "unknown_hardware_capability"
    else:
        decision = "preview_feasible_hardware_unverified"
    pressure = {kind: f"{required[kind]}/{capacity[kind]}" if capacity[kind] is not None else f"{required[kind]}/unknown"
                for kind in required}
    tables = {profile: function_table(names) for profile, names in FUNCTIONS.items()}
    tables[ACM_PROFILE] = function_table()
    current_profile = profile_for(current) if gadget_available else "unknown"
    rollback_plan = None
    if gadget_available:
        rollback_plan = {"restore_profile": current_profile, "restore_functions": current,
                         "restore_udc": udc.read_text().strip(), "executed": False,
                         "unmanaged_functions": unmanaged, "inventory_complete": not unmanaged,
                         "required_after_any_future_apply": True}
    return {"profile": ACM_PROFILE, "enabled": False, "apply_supported": False,
            "decision": decision, "function_state": function_state,
            "gadget_available": gadget_available,
            "current_profile": current_profile, "current": current,
            "unmanaged_functions": unmanaged,
            "original_profile_preserved": True, "rollback_required": False,
            "rollback_state": "not_applicable_preview_is_read_only",
            "rollback_plan": rollback_plan,
            "serial_login_services": "unchanged_not_inspected",
            "function_table": tables, "descriptor_plan": tables[ACM_PROFILE],
            "endpoint_budget": {"required": required, "capacity": capacity, "pressure": pressure,
                                "result": endpoint_state, "shortfalls": shortfalls,
                                "model": "conservative independent endpoint allocation by type and direction"},
            "console_ownership": {
                "owner": "none_until_authenticated_target_console_bridge_exists",
                "future_owner_required": "audited hub operator with target control authorization",
                "shell_attached": False, "hub_shell_attached": False, "target_shell_attached": False,
                "usb_host_access_is_not_authorization": True,
                "evidence_boundary": "USB ACM enumeration or data is serial-gadget evidence only, never BMC SOL evidence"},
            "target_enumeration": "unverified", "live_usb_controller": "unchanged"}
def plan(root, profile):
    if profile not in FUNCTIONS:
        raise ValueError("unknown USB profile")
    root = Path(root)
    config = root / "configs/c.1"
    if not config.is_dir() or not (root / "UDC").is_file():
        raise ValueError("PiKVM ConfigFS gadget is unavailable")
    active = linked_config_functions(config)
    managed_current = sorted(name for name in active if name in MANAGED)
    unmanaged = sorted(name for name in active if name not in MANAGED)
    current = list(active)
    wanted = FUNCTIONS[profile]
    for name in ("hid.usb0", "hid.usb1"):
        if not (root / "functions" / name).is_dir():
            raise ValueError(f"required HID function {name} is unavailable")
    for name in wanted:
        if name == "ncm.usb0":
            continue  # created on demand before the gadget is unbound
        if not (root / "functions" / name).is_dir():
            raise ValueError(f"USB function {name} is unavailable")
    no_op = sorted(wanted) == active and not unmanaged
    active_media = active_mass_media(root) if "mass_storage.usb0" in current else {}
    if active_media and not no_op:
        raise ValueError("eject the mounted USB image before switching USB profiles")
    removes_ncm = "ncm.usb0" in current and "ncm.usb0" not in wanted
    current_profile = "custom" if unmanaged else profile_for(managed_current)
    block_reason = None
    if unmanaged:
        block_reason = "unmanaged USB function links are active: " + ", ".join(unmanaged)
    return {"profile": profile, "current_profile": current_profile, "current": current,
            "active_functions": active, "managed_functions": managed_current,
            "unmanaged_functions": unmanaged,
            "apply_blocked": bool(unmanaged), "apply_block_reason": block_reason,
            "wanted": list(wanted), "no_op": no_op, "active_media": bool(active_media),
            "active_media_luns": active_media,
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
            # ConfigFS reads a link back relative to its folder but resolves a new
            # target against the working directory, so rebuild the function path.
            (config / name).symlink_to(root / "functions" / Path(target).name)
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
    if state["unmanaged_functions"]:
        raise ValueError(state["apply_block_reason"] + "; refusing to mutate a custom composition")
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
    parser.add_argument("profile", choices=list(FUNCTIONS) + [ACM_PROFILE])
    parser.add_argument("--apply", action="store_true", help="unbind, switch, and rebind the live gadget")
    parser.add_argument("--no-web-restart", action="store_true",
                        help="caller owns HID descriptor reopening (kvm-web API only)")
    parser.add_argument("--controller-json", type=Path,
                        help="offline controller capability fixture for the acm-console assessment")
    parser.add_argument("--root", type=Path, default=Path("/sys/kernel/config/usb_gadget/pikvm"))
    args = parser.parse_args(argv)
    if args.no_web_restart and not args.apply:
        parser.error("--no-web-restart requires --apply")
    if args.profile == ACM_PROFILE and args.apply:
        parser.error("acm-console is a disabled read-only assessment, not an applicable profile")
    if args.controller_json and args.profile != ACM_PROFILE:
        parser.error("--controller-json is only meaningful for acm-console")
    try:
        if args.profile == ACM_PROFILE:
            controller = {}
            if args.controller_json:
                controller = json.loads(args.controller_json.read_text())
                if not isinstance(controller, dict):
                    raise ValueError("controller JSON must be an object")
            result = acm_assessment(args.root, controller)
        elif args.apply:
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
    except (OSError, ValueError, subprocess.CalledProcessError, json.JSONDecodeError) as error:
        print(f"USB profile unavailable: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
