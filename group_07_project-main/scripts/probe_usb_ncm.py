#!/usr/bin/env python3
"""Read-only USB NCM probe and redacted evidence-intake helper.

The probe never changes a gadget, network, boot setting or device.  The
intake template is deliberately made of small status fields and private
evidence references so a compatibility row can be transcribed without copying
network identifiers, credentials, serial numbers or raw console captures.
"""

import argparse
import gzip
import ipaddress
import json
import re
from pathlib import Path


SCHEMA_VERSION = "usb-ncm-evidence/v1"
ASSESSMENT_SCHEMA_VERSION = "usb-ncm-assessment/v1"
VALIDATION_SCHEMA_VERSION = "usb-ncm-validation/v1"
REDACTION_NOTICE = (
    "Use labels, statuses and private evidence references only. Do not copy hostnames, "
    "IP or MAC addresses, serial numbers, credentials, cookies, tokens or unredacted "
    "console/photo contents into this record."
)

TRISTATE = {"unknown", "yes", "no"}
LEASE_STATES = {"unknown", "not_observed", "usb", "wired", "static", "ambiguous"}
CHOICE_FIELDS = (
    ("capture.status", {"missing", "partial", "complete"}),
    ("board.boot_mode", {"unknown", "uefi", "bios", "other"}),
    ("physical.target_port_verified", TRISTATE),
    ("physical.gadget_profile", {"unknown", "kvm", "netboot", "full", "other"}),
    ("physical.gadget_composition.keyboard", {"unknown", "present", "absent"}),
    ("physical.gadget_composition.mouse", {"unknown", "present", "absent"}),
    ("physical.gadget_composition.mass_storage", {"unknown", "present", "absent"}),
    ("physical.gadget_composition.ncm", {"unknown", "present", "absent"}),
    ("linux.usb_tree_match.status", {"unknown", "not_observed", "matched", "wrong_physical_device"}),
    ("linux.driver.status", {"unknown", "unbound", "cdc_ncm", "other"}),
    ("linux.dhcp.status", LEASE_STATES),
    ("firmware.entry.status", {"unknown", "not_observed", "observed"}),
    ("firmware.dhcp.status", LEASE_STATES),
    ("firmware.loader.status", {"unknown", "not_observed", "fetched", "failed"}),
    ("firmware.alpine.status", {
        "unknown", "not_observed", "booted_no_usb_network", "usb_network_continuity", "failed",
    }),
    ("wired_fallback.excluded", TRISTATE),
    ("restoration.wired_boot", TRISTATE),
    ("restoration.usb_profile", TRISTATE),
    ("restoration.input", TRISTATE),
    ("restoration.media", TRISTATE),
)
CHOICE_MAP = dict(CHOICE_FIELDS)
MISSING = object()

IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
IPV6_CANDIDATE_RE = re.compile(
    r"(?<![0-9a-fA-F:])[0-9a-fA-F]*(?::[0-9a-fA-F]*)+(?![0-9a-fA-F:])"
)
MAC_RE = re.compile(r"\b[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}\b")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[T ][0-9:.+Z-]+)?$")


def contains_ipv6(value):
    """True when a colon-delimited hex token in value parses as IPv6.

    The candidate expression is linear-time: group boundaries are fixed at
    each colon, so no input drives exponential backtracking. Parsing with
    ipaddress keeps compressed forms like "::1", "2001:db8::" and "fe80::"
    from slipping past redaction, which the word-boundary anchors missed,
    and rejects colon-delimited hex that is not a valid IPv6 address.
    """
    for match in IPV6_CANDIDATE_RE.finditer(value):
        try:
            ipaddress.IPv6Address(match.group(0))
        except ValueError:
            continue
        return True
    return False
FORBIDDEN_KEY_PARTS = (
    "password", "credential", "token", "secret", "hostname", "serial",
    "mac_address", "ip_address",
)


def observation(status, **fields):
    """One redacted observation with the common evidence-reference field last."""
    row = {"status": status}
    row.update(fields)
    row["evidence_ref"] = fields.get("evidence_ref", "")
    return row


def intake_template():
    """Return the redacted per-board evidence record, with every state unknown."""
    return {
        "schema": SCHEMA_VERSION,
        "redaction": REDACTION_NOTICE,
        "capture": {
            "status": "missing",
            "observed_at": "",
            "operator_ref": "",
            "evidence_ref": "",
        },
        "board": {
            "alias": "",
            "exact_model": "",
            "revision": "",
            "firmware_version": "",
            "firmware_date": "",
            "boot_mode": "unknown",
        },
        "physical": {
            "target_port": "",
            "target_port_verified": "unknown",
            "hub_port": "",
            "cable_label": "",
            "gadget_profile": "unknown",
            "gadget_composition": {
                "keyboard": "unknown",
                "mouse": "unknown",
                "mass_storage": "unknown",
                "ncm": "unknown",
            },
        },
        "linux": {
            "usb_tree_match": observation("unknown", usb_device="", interface=""),
            "driver": observation("unknown", name="", netdev=""),
            "dhcp": observation("unknown", detail=""),
        },
        "firmware": {
            "entry": observation("unknown", name=""),
            "dhcp": observation("unknown", detail=""),
            "loader": observation("unknown", name=""),
            "alpine": observation("unknown", detail=""),
        },
        "wired_fallback": {
            "excluded": "unknown",
            "detail": "",
            "evidence_ref": "",
        },
        "restoration": {
            "wired_boot": "unknown",
            "usb_profile": "unknown",
            "input": "unknown",
            "media": "unknown",
            "evidence_ref": "",
        },
        "notes": "",
    }


def lookup(record, path, default=MISSING):
    node = record
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def text(value):
    return value.strip() if isinstance(value, str) else ""


def choice(record, path):
    value = text(lookup(record, path, "")).lower()
    return value if value in CHOICE_MAP[path] else "unknown"


def shape_errors(value, template, path=""):
    errors = []
    if isinstance(template, dict):
        if not isinstance(value, dict):
            return [f"{path or 'root'}: expected object"]
        for key in template:
            if key not in value:
                errors.append(f"{path}{key}: missing")
        for key in value:
            if key not in template:
                errors.append(f"{path}{key}: unexpected field")
        for key, child_template in template.items():
            if key in value:
                errors.extend(shape_errors(value[key], child_template, f"{path}{key}."))
        return errors
    if not isinstance(value, str):
        errors.append(f"{path[:-1]}: expected a redacted string")
    return errors


def redaction_errors(value, path=""):
    errors = []
    if isinstance(value, dict):
        for key, child in value.items():
            lowered = key.lower()
            if any(part in lowered for part in FORBIDDEN_KEY_PARTS):
                errors.append(f"{path}{key}: field name is not redacted")
            errors.extend(redaction_errors(child, f"{path}{key}."))
    elif isinstance(value, str):
        if IPV4_RE.search(value) or contains_ipv6(value) or MAC_RE.search(value):
            errors.append(f"{path[:-1]}: value appears to contain a network identifier")
    return errors


def validate_intake(record):
    """Return schema, enumeration, date-format and redaction errors."""
    if not isinstance(record, dict):
        return ["root: expected object"]
    errors = shape_errors(record, intake_template())
    if record.get("schema") != SCHEMA_VERSION:
        errors.append(f"schema: expected {SCHEMA_VERSION}")
    for path, states in CHOICE_FIELDS:
        value = lookup(record, path)
        if value is MISSING:
            continue
        if not isinstance(value, str) or value.strip().lower() not in states:
            errors.append(f"{path}: expected one of {', '.join(sorted(states))}")
    observed_at = text(lookup(record, "capture.observed_at", ""))
    if observed_at and not DATE_RE.match(observed_at):
        errors.append("capture.observed_at: expected YYYY-MM-DD or an ISO-like timestamp")
    errors.extend(redaction_errors(record))
    return errors


def capture_state(record):
    raw = text(lookup(record, "capture.status", "")).lower()
    if raw not in {"missing", "partial", "complete"}:
        return "missing"
    if raw != "complete":
        return raw
    if not text(lookup(record, "capture.observed_at", "")):
        return "partial"
    if not text(lookup(record, "capture.evidence_ref", "")):
        return "partial"
    return "complete"


def identity_state(record):
    tree = choice(record, "linux.usb_tree_match.status")
    verified = choice(record, "physical.target_port_verified")
    if tree == "wrong_physical_device" or verified == "no":
        return "wrong_physical_device"
    required = (
        "board.alias", "board.exact_model", "board.revision", "board.firmware_version",
        "physical.target_port",
    )
    present = [bool(text(lookup(record, path, ""))) for path in required]
    if all(present) and verified == "yes" and choice(record, "board.boot_mode") != "unknown":
        return "exact"
    if any(present) or verified == "yes":
        return "incomplete"
    return "unknown"


def composition_state(record):
    values = {
        name: choice(record, f"physical.gadget_composition.{name}")
        for name in ("keyboard", "mouse", "mass_storage", "ncm")
    }
    if "unknown" in values.values():
        return "incomplete"
    if values["ncm"] != "present":
        return "ncm_absent"
    return "complete"


def stage_statuses(record):
    tree = choice(record, "linux.usb_tree_match.status")
    driver_state = choice(record, "linux.driver.status")
    driver_name = text(lookup(record, "linux.driver.name", ""))
    netdev = text(lookup(record, "linux.driver.netdev", ""))
    if tree == "wrong_physical_device":
        linux_driver = "wrong_physical_device"
    elif tree == "not_observed":
        linux_driver = "not_observed"
    elif tree == "matched":
        if driver_state == "cdc_ncm" and driver_name == "cdc_ncm" and netdev:
            linux_driver = "linux_netdev"
        elif driver_state == "other":
            linux_driver = "other_driver"
        else:
            linux_driver = "descriptor_seen"
    else:
        linux_driver = "unknown"
    return {
        "linux_driver": linux_driver,
        "linux_lease": choice(record, "linux.dhcp.status"),
        "firmware_entry": choice(record, "firmware.entry.status"),
        "firmware_dhcp": choice(record, "firmware.dhcp.status"),
        "loader": choice(record, "firmware.loader.status"),
        "alpine": choice(record, "firmware.alpine.status"),
        "wired_fallback_excluded": choice(record, "wired_fallback.excluded"),
    }


def outcome_for(stages):
    if stages["alpine"] == "usb_network_continuity":
        if stages["wired_fallback_excluded"] == "yes":
            return "alpine_usb_network_observed"
        return "inconclusive_wired_fallback"
    if stages["alpine"] == "booted_no_usb_network":
        return "alpine_without_usb_network"
    if stages["alpine"] == "failed":
        return "alpine_failed"
    if stages["loader"] == "failed":
        return "loader_failed"
    if stages["loader"] == "fetched":
        return "loader_without_alpine"
    if stages["firmware_dhcp"] == "usb":
        return "dhcp_without_loader"
    if stages["firmware_dhcp"] in {"wired", "static", "ambiguous"}:
        return "dhcp_not_usb_specific"
    if stages["firmware_entry"] == "observed":
        return "firmware_entry_without_lease"
    if stages["firmware_entry"] == "not_observed":
        return "firmware_negative"
    if stages["linux_driver"] == "linux_netdev":
        return "linux_only"
    if stages["linux_driver"] == "other_driver":
        return "linux_wrong_driver"
    if stages["linux_driver"] == "descriptor_seen":
        return "linux_descriptor_only"
    if stages["linux_driver"] == "not_observed":
        return "linux_not_observed"
    return "no_target_evidence"


def assess_intake(record):
    """Normalize a redacted record without upgrading incomplete evidence.

    ``stages`` preserves the claimed observations. ``matrix_statuses`` is the
    only matrix-safe view: it stays unknown unless the capture is complete,
    exact board/firmware/port identity is present, the port is verified and
    the gadget composition is known to include NCM.
    """
    source = record if isinstance(record, dict) else {}
    errors = validate_intake(record)
    capture = capture_state(source)
    identity = identity_state(source)
    composition = composition_state(source)
    stages = stage_statuses(source)
    matrix_ready = (
        not errors and capture == "complete" and identity == "exact" and composition == "complete"
    )
    matrix_statuses = dict(stages) if matrix_ready else {
        key: "unknown" for key in stages
    }
    limits = []
    if errors:
        limits.append("validation_errors")
    if capture != "complete":
        limits.append(f"capture_{capture}")
    if identity != "exact":
        limits.append(f"identity_{identity}")
    if composition != "complete":
        limits.append(f"gadget_composition_{composition}")

    if capture == "missing":
        outcome = "missing_capture"
    elif capture == "partial":
        outcome = "incomplete_capture"
    elif errors:
        outcome = "invalid_intake"
    elif identity == "wrong_physical_device":
        outcome = "wrong_physical_device"
    elif identity != "exact":
        outcome = "incomplete_identity"
    elif composition != "complete":
        outcome = f"gadget_composition_{composition}"
    else:
        outcome = outcome_for(stages)

    return {
        "schema": ASSESSMENT_SCHEMA_VERSION,
        "board_alias": text(lookup(source, "board.alias", "")) or "unknown",
        "capture": capture,
        "identity": identity,
        "gadget_composition": composition,
        "stages": stages,
        "matrix_ready": matrix_ready,
        "matrix_statuses": matrix_statuses,
        "outcome": outcome,
        "limits": limits,
        "errors": errors,
    }


def kernel_ncm(config):
    try:
        with gzip.open(config, "rt", encoding="ascii", errors="replace") as stream:
            options = {}
            for line in stream:
                if line.startswith(("CONFIG_USB_F_NCM=", "CONFIG_USB_CONFIGFS_NCM=")):
                    key, value = line.strip().split("=", 1)
                    options[key] = value
        values = (options.get("CONFIG_USB_F_NCM"), options.get("CONFIG_USB_CONFIGFS_NCM"))
        return "built_in" if values == ("y", "y") else "module" if all(
            value in ("y", "m") for value in values) else "unavailable"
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
    result = {
        "board": "unknown",
        "firmware": "unknown",
        "physical_port": "unknown",
        "linux_driver": "unknown",
        "dhcp": "unknown",
        "loader": "unknown",
        "alpine": "unknown",
        "wired_fallback_excluded": "unknown",
        "firmware_boot": "unverified",
        "target_enumeration": "not_observed",
        "multiple_candidates": False,
        "interfaces": [],
    }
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
                attribute(parent / "manufacturer"), attribute(parent / "product"),
                attribute(parent / "serialnumber")) != (
                "1d6b", "0104", "PiKVM", "Composite KVM Device", "fedcba98765432-v3"):
            continue
        try:
            driver = (interface / "driver").resolve(strict=True).name
        except (OSError, RuntimeError):
            driver = None
        try:
            names = sorted(net.name for net in (interface / "net").iterdir())
        except OSError:
            names = []
        result["interfaces"].append({
            "interface": interface.name,
            "usb_device": device,
            "driver": driver,
            "net": names,
        })
    if result["interfaces"]:
        result["target_enumeration"] = "descriptor_seen"
        result["multiple_candidates"] = len(result["interfaces"]) > 1
        drivers = {row["driver"] for row in result["interfaces"] if row["driver"]}
        if len(drivers) == 1:
            result["linux_driver"] = sorted(drivers)[0]
        elif drivers:
            result["linux_driver"] = "multiple"
        if any(row["driver"] == "cdc_ncm" and row["net"] for row in result["interfaces"]):
            result["target_enumeration"] = "linux_netdev"
    return result


def validate_intake_file(path):
    try:
        record = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return {
            "schema": VALIDATION_SCHEMA_VERSION,
            "valid": False,
            "errors": [f"intake unreadable or invalid JSON: {exc}"],
            "assessment": None,
        }, 2
    assessment = assess_intake(record)
    return {
        "schema": VALIDATION_SCHEMA_VERSION,
        "valid": not assessment["errors"],
        "assessment": assessment,
    }, 0 if not assessment["errors"] else 2


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--target", action="store_true",
                      help="inspect USB enumeration on the Linux target instead of the gadget hub")
    mode.add_argument("--intake-template", action="store_true",
                      help="print the redacted per-board evidence intake template")
    mode.add_argument("--validate-intake", metavar="JSON",
                      help="validate and summarize a redacted evidence intake file")
    args = parser.parse_args(argv)
    if args.intake_template:
        print(json.dumps(intake_template(), indent=2))
        return 0
    if args.validate_intake:
        payload, status = validate_intake_file(args.validate_intake)
    else:
        payload = target_probe() if args.target else probe()
        status = 0
    print(json.dumps(payload, separators=(",", ":")))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
