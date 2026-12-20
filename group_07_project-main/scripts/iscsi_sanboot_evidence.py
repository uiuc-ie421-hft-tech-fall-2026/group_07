#!/usr/bin/env python3
"""Validate a bounded, redacted SAN-root evidence document without touching a system.

The input is a redacted JSON record for one disposable lab VM trial in one firmware
mode. This helper only parses and compares that record. It never performs network,
target, iSCSI, mount, power or other system actions, and a passing document is not
itself evidence that the required lab trial has been run.
"""

import argparse
import binascii
from datetime import datetime, timedelta
import ipaddress
import hashlib
import json
from pathlib import Path
import re
import stat
import sys

SCHEMA_VERSION = "iscsi-sanboot-evidence/v1"
VALIDATION_SCHEMA_VERSION = "iscsi-sanboot-validation/v1"
REDACTION_NOTICE = (
    "Use synthetic labels, .invalid IQNs, small synthetic marker bytes and private evidence "
    "references only. Do not copy hostnames, real IP or MAC addresses, serial numbers, "
    "credentials, cookies, tokens or unredacted console/photo contents into this record."
)
SCOPE_NOTICE = (
    "offline document validation only; the validator neither executes nor witnesses the "
    "disposable lab-VM/hardware trial"
)
MAX_EVIDENCE_BYTES = 128 * 1024
MAX_MARKER_BYTES = 4096
MAX_COLLECTION_LAG_SECONDS = 3600
MAX_JSON_DEPTH = 32

PHASES = (
    "firmware_selection",
    "ibft_discovery",
    "initramfs_login",
    "initramfs_reconnect",
    "root_mount",
    "runtime",
)
EVENT_STATES = {"unknown", "observed", "failed", "not_reached"}
TRISTATE = {"unknown", "yes", "no"}
CAPTURE_STATES = {"missing", "partial", "complete"}
FIRMWARE_MODES = {"unknown", "uefi", "legacy"}
ROOT_SOURCES = {"unknown", "iscsi", "ram", "installer_image", "local_disk", "unrelated_disk"}
INSTALLER_KINDS = {"unknown", "http_iso", "local_iso", "disk_image", "iscsi_lun"}
LUN_KINDS = {"unknown", "iscsi_lun"}
WRITE_MARKER_STATES = {"unknown", "written", "failed", "not_applicable"}
READ_MARKER_STATES = {"unknown", "read", "failed", "not_applicable"}
DELETE_RESULTS = {"unknown", "not_attempted", "refused", "deleted", "error"}
WRITE_RESULTS = {"unknown", "failed", "succeeded"}
POST_WRITE_BYTES = {"unknown", "absent", "byte_identical", "different"}

TRIAL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,62}$")
LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
TOKEN_RE = re.compile(r"^[a-z0-9][a-z0-9-]{7,127}$")
EVIDENCE_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")
IQN_RE = re.compile(
    r"^iqn\.\d{4}-\d{2}\.[a-z0-9](?:[a-z0-9.-]{0,200}[a-z0-9])?:[A-Za-z0-9][A-Za-z0-9._-]{0,79}$"
)
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
HEX_RE = re.compile(r"^(?:[0-9a-f]{2})+$")
IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
# IPv6 is validated with ipaddress rather than one hand-rolled expression: compressed
# forms such as ::1 and trailing-compressed forms are otherwise easy to miss.  The broad
# candidate expression is linear and only extracts runs of hexadecimal digits, colons and
# dots; ipaddress decides whether one is really an address.
IPV6_CANDIDATE_RE = re.compile(r"[0-9a-fA-F:.]{2,}")
MAC_RE = re.compile(r"\b[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}\b")
MAC_HYPHEN_RE = re.compile(r"\b[0-9a-fA-F]{2}(?:-[0-9a-fA-F]{2}){5}\b")


def event_spec():
    return {"status": str, "at": str, "evidence_ref": str}


def lun_spec():
    return {"id": str, "role": str, "kind": str, "portal_ref": str, "target_iqn": str, "lun": int}


def marker_write_spec():
    return {
        "status": str, "token": str, "byte_length": int, "sha256": str,
        "content_hex": str, "synced": str, "evidence_ref": str,
    }


def marker_read_spec():
    return {
        "status": str, "token": str, "byte_length": int, "sha256": str,
        "content_hex": str, "evidence_ref": str,
    }


def boot_spec():
    return {
        "boot": int,
        "firmware_mode": str,
        "timeline": {phase: event_spec() for phase in PHASES},
        "root": {
            "source": str, "portal_ref": str, "target_iqn": str, "lun": int,
            "session_ref": str, "backing_id": str, "evidence_ref": str,
        },
        "marker_written": marker_write_spec(),
        "marker_read": marker_read_spec(),
    }


EVIDENCE_SPEC = {
    "schema": str,
    "redaction": str,
    "capture": {"status": str, "captured_at": str, "operator_ref": str, "evidence_ref": str},
    "trial": {
        "id": str, "started_at": str, "completed_at": str, "firmware_mode": str,
        "lab_only": str, "disposable_vm": str, "disposable_backing": str, "isolated_network": str,
    },
    "artifacts": {
        "installer_image": {"id": str, "role": str, "kind": str},
        "root_lun": lun_spec(),
        "work_lun": (type(None), lun_spec()),
    },
    "boots": [boot_spec()],
    "delete_guard": {
        "at": str, "object_id": str, "session_ref": str, "active_sessions": (type(None), int),
        "attempted": str, "result": str, "refusal_reason": str, "object_present_after": str,
        "identity_after": {"backing_id": str, "target_iqn": str, "lun": int},
        "evidence_ref": str,
    },
    "link_loss": {
        "link_down_at": str,
        "link_up_at": str,
        "write_probe": {
            "attempted": str, "system_result": str, "bytes_after_reconnect": str,
            "token": str, "byte_length": int, "sha256": str, "content_hex": str,
            "evidence_ref": str,
        },
        "reconnect": {
            "observed": str, "portal_ref": str, "target_iqn": str, "lun": int,
            "backing_id": str, "session_ref": str, "evidence_ref": str,
        },
        "post_reconnect_write": {
            "attempted": str, "verified": str, "backing_id": str, "session_ref": str,
            "evidence_ref": str,
        },
    },
}


def unknown_event():
    return {"status": "unknown", "at": "", "evidence_ref": ""}


def empty_marker_write(status="unknown"):
    return {
        "status": status, "token": "", "byte_length": 0, "sha256": "",
        "content_hex": "", "synced": "unknown", "evidence_ref": "",
    }


def empty_marker_read(status="unknown"):
    return {
        "status": status, "token": "", "byte_length": 0, "sha256": "",
        "content_hex": "", "evidence_ref": "",
    }


def boot_template(number):
    return {
        "boot": number,
        "firmware_mode": "unknown",
        "timeline": {phase: unknown_event() for phase in PHASES},
        "root": {
            "source": "unknown", "portal_ref": "", "target_iqn": "", "lun": 0,
            "session_ref": "", "backing_id": "", "evidence_ref": "",
        },
        "marker_written": empty_marker_write("unknown" if number == 1 else "not_applicable"),
        "marker_read": empty_marker_read("unknown" if number == 2 else "not_applicable"),
    }


def evidence_template():
    """The structurally complete redacted intake record, with every outcome unknown."""
    return {
        "schema": SCHEMA_VERSION,
        "redaction": REDACTION_NOTICE,
        "capture": {"status": "missing", "captured_at": "", "operator_ref": "", "evidence_ref": ""},
        "trial": {
            "id": "", "started_at": "", "completed_at": "", "firmware_mode": "unknown",
            "lab_only": "unknown", "disposable_vm": "unknown",
            "disposable_backing": "unknown", "isolated_network": "unknown",
        },
        "artifacts": {
            "installer_image": {"id": "", "role": "installer_image", "kind": "unknown"},
            "root_lun": {
                "id": "", "role": "os_root", "kind": "iscsi_lun",
                "portal_ref": "", "target_iqn": "", "lun": 0,
            },
            "work_lun": None,
        },
        "boots": [boot_template(1), boot_template(2)],
        "delete_guard": {
            "at": "", "object_id": "", "session_ref": "", "active_sessions": None,
            "attempted": "unknown", "result": "unknown", "refusal_reason": "",
            "object_present_after": "unknown",
            "identity_after": {"backing_id": "", "target_iqn": "", "lun": 0},
            "evidence_ref": "",
        },
        "link_loss": {
            "link_down_at": "",
            "link_up_at": "",
            "write_probe": {
                "attempted": "unknown", "system_result": "unknown",
                "bytes_after_reconnect": "unknown", "token": "", "byte_length": 0,
                "sha256": "", "content_hex": "", "evidence_ref": "",
            },
            "reconnect": {
                "observed": "unknown", "portal_ref": "", "target_iqn": "", "lun": 0,
                "backing_id": "", "session_ref": "", "evidence_ref": "",
            },
            "post_reconnect_write": {
                "attempted": "unknown", "verified": "unknown", "backing_id": "",
                "session_ref": "", "evidence_ref": "",
            },
        },
    }


def lookup(record, path, default=None):
    node = record
    for part in path.split("."):
        if isinstance(node, list) and part.isdigit():
            index = int(part)
            if index >= len(node):
                return default
            node = node[index]
            continue
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def text(value):
    return value if isinstance(value, str) else ""


def shape_errors(value, template, path=""):
    """Strict shape comparison; unknown evidence is a value, not a missing key."""
    if isinstance(template, tuple):
        if value is None and type(None) in template:
            return []
        for alternative in template:
            if alternative is type(None):
                continue
            if isinstance(alternative, dict) and isinstance(value, dict):
                return shape_errors(value, alternative, path)
            if alternative is int and type(value) is int:
                return []
        return [f"{path[:-1]}: unexpected type"]
    if isinstance(template, dict):
        if not isinstance(value, dict):
            return [f"{path[:-1] or 'root'}: expected object"]
        errors = []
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
    if isinstance(template, list):
        if not isinstance(value, list):
            return [f"{path[:-1]}: expected array"]
        if len(value) != 2:
            return [f"{path[:-1]}: expected exactly two boot records"]
        errors = []
        for index, boot in enumerate(value):
            errors.extend(shape_errors(boot, template[0], f"{path}{index}."))
        return errors
    if template is int:
        return [] if type(value) is int else [f"{path[:-1]}: expected integer"]
    if template is str:
        return [] if isinstance(value, str) else [f"{path[:-1]}: expected string"]
    return []


def parse_time(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def add_reason(problems, status, reason):
    problems.setdefault(status, []).append(reason)


def finish_check(check_id, problems):
    if problems.get("fail"):
        status, reasons = "fail", problems["fail"]
    elif problems.get("partial"):
        status, reasons = "partial", problems["partial"]
    else:
        status, reasons = "pass", []
    return {"id": check_id, "status": status, "reasons": reasons}

def timestamp_errors(record):
    paths = [
        "capture.captured_at", "trial.started_at", "trial.completed_at",
        "delete_guard.at", "link_loss.link_down_at", "link_loss.link_up_at",
    ]
    for index in range(2):
        paths.extend(f"boots.{index}.timeline.{phase}.at" for phase in PHASES)
    errors = []
    for path in paths:
        value = text(lookup(record, path, ""))
        if value and parse_time(value) is None:
            errors.append(f"{path}: expected an ISO-8601 timestamp with a timezone")
    return errors


def bounded_format_errors(record):
    errors = []

    def check(path, value, regex, description):
        value = text(value)
        if value and not regex.fullmatch(value):
            errors.append(f"{path}: expected a bounded {description}")

    check("trial.id", lookup(record, "trial.id", ""), TRIAL_ID_RE, "lowercase trial id")
    for path in ("capture.operator_ref", "capture.evidence_ref", "delete_guard.evidence_ref",
                 "link_loss.write_probe.evidence_ref", "link_loss.reconnect.evidence_ref",
                 "link_loss.post_reconnect_write.evidence_ref"):
        check(path, lookup(record, path, ""), EVIDENCE_REF_RE, "private evidence reference")

    id_paths = [
        "artifacts.installer_image.id", "artifacts.root_lun.id", "artifacts.work_lun.id",
        "artifacts.root_lun.portal_ref", "artifacts.work_lun.portal_ref",
        "delete_guard.object_id", "delete_guard.session_ref", "delete_guard.identity_after.backing_id",
        "link_loss.reconnect.portal_ref", "link_loss.reconnect.backing_id",
        "link_loss.reconnect.session_ref", "link_loss.post_reconnect_write.backing_id",
        "link_loss.post_reconnect_write.session_ref",
    ]
    for index in range(2):
        id_paths.extend([
            f"boots.{index}.root.portal_ref", f"boots.{index}.root.session_ref",
            f"boots.{index}.root.backing_id",
        ])
    for path in id_paths:
        check(path, lookup(record, path, ""), LABEL_RE, "synthetic label")

    iqn_paths = [
        "artifacts.root_lun.target_iqn", "artifacts.work_lun.target_iqn",
        "delete_guard.identity_after.target_iqn", "link_loss.reconnect.target_iqn",
        "boots.0.root.target_iqn", "boots.1.root.target_iqn",
    ]
    for path in iqn_paths:
        iqn = text(lookup(record, path, ""))
        if iqn and not IQN_RE.fullmatch(iqn):
            errors.append(f"{path}: expected an IQN-shaped synthetic identifier")
        elif iqn:
            authority = iqn.split(":", 1)[0].split(".", 2)[2]
            if authority != "invalid" and not authority.endswith(".invalid"):
                errors.append(f"{path}: expected a reserved .invalid IQN pseudonym")

    lun_paths = [
        "artifacts.root_lun.lun", "artifacts.work_lun.lun", "delete_guard.identity_after.lun",
        "link_loss.reconnect.lun", "boots.0.root.lun", "boots.1.root.lun",
    ]
    for path in lun_paths:
        lun = lookup(record, path, 0)
        if type(lun) is int and lun and not 1 <= lun <= 255:
            errors.append(f"{path}: expected 1 through 255, or 0 while unknown")

    for index in range(2):
        for phase in PHASES:
            check(f"boots.{index}.timeline.{phase}.evidence_ref",
                  lookup(record, f"boots.{index}.timeline.{phase}.evidence_ref", ""),
                  EVIDENCE_REF_RE, "private evidence reference")
        for key in ("marker_written", "marker_read"):
            marker_path = f"boots.{index}.{key}"
            check(f"{marker_path}.evidence_ref", lookup(record, f"{marker_path}.evidence_ref", ""),
                  EVIDENCE_REF_RE, "private evidence reference")
            check(f"{marker_path}.token", lookup(record, f"{marker_path}.token", ""),
                  TOKEN_RE, "synthetic marker token")
            errors.extend(marker_format_errors(lookup(record, marker_path, {}), marker_path))
    check("link_loss.write_probe.token", lookup(record, "link_loss.write_probe.token", ""),
          TOKEN_RE, "synthetic marker token")
    errors.extend(marker_format_errors(lookup(record, "link_loss.write_probe", {}),
                                       "link_loss.write_probe"))
    sessions = lookup(record, "delete_guard.active_sessions")
    if sessions is not None and type(sessions) is int and sessions < 0:
        errors.append("delete_guard.active_sessions: expected zero or a positive count, or null")
    return errors


def marker_format_errors(marker, path):
    if not isinstance(marker, dict):
        return []
    errors = []
    byte_length = marker.get("byte_length", 0)
    if type(byte_length) is int and byte_length and not 1 <= byte_length <= MAX_MARKER_BYTES:
        errors.append(f"{path}.byte_length: expected 1 through {MAX_MARKER_BYTES}, or 0 while unknown")
    digest = text(marker.get("sha256", ""))
    if digest and not SHA256_RE.fullmatch(digest):
        errors.append(f"{path}.sha256: expected lowercase SHA-256 hex")
    content = text(marker.get("content_hex", ""))
    if content and (len(content) > MAX_MARKER_BYTES * 2 or len(content) % 2 or not HEX_RE.fullmatch(content)):
        errors.append(f"{path}.content_hex: expected bounded lowercase hex byte pairs")
    return errors


def enumeration_errors(record):
    errors = []

    def enum(path, allowed):
        value = lookup(record, path)
        if not isinstance(value, str) or value not in allowed:
            errors.append(f"{path}: expected one of {', '.join(sorted(allowed))}")

    enum("capture.status", CAPTURE_STATES)
    enum("trial.firmware_mode", FIRMWARE_MODES)
    for key in ("lab_only", "disposable_vm", "disposable_backing", "isolated_network"):
        enum(f"trial.{key}", TRISTATE)
    enum("artifacts.installer_image.kind", INSTALLER_KINDS)
    enum("artifacts.root_lun.kind", LUN_KINDS)
    if lookup(record, "artifacts.work_lun") is not None:
        enum("artifacts.work_lun.kind", LUN_KINDS)
    for index in range(2):
        enum(f"boots.{index}.firmware_mode", FIRMWARE_MODES)
        enum(f"boots.{index}.root.source", ROOT_SOURCES)
        enum(f"boots.{index}.marker_written.status", WRITE_MARKER_STATES)
        enum(f"boots.{index}.marker_read.status", READ_MARKER_STATES)
        enum(f"boots.{index}.marker_written.synced", TRISTATE)
        for phase in PHASES:
            enum(f"boots.{index}.timeline.{phase}.status", EVENT_STATES)
    enum("delete_guard.attempted", TRISTATE)
    enum("delete_guard.result", DELETE_RESULTS)
    enum("delete_guard.object_present_after", TRISTATE)
    enum("link_loss.write_probe.attempted", TRISTATE)
    enum("link_loss.write_probe.system_result", WRITE_RESULTS)
    enum("link_loss.write_probe.bytes_after_reconnect", POST_WRITE_BYTES)
    enum("link_loss.reconnect.observed", TRISTATE)
    enum("link_loss.post_reconnect_write.attempted", TRISTATE)
    enum("link_loss.post_reconnect_write.verified", TRISTATE)
    return errors


def contains_network_identifier(value):
    """Whether free text appears to carry an IPv4/IPv6 or MAC identifier."""
    if IPV4_RE.search(value) or MAC_RE.search(value) or MAC_HYPHEN_RE.search(value):
        return True
    for match in IPV6_CANDIDATE_RE.finditer(value):
        candidate = match.group(0).strip(".")
        if ":" not in candidate:
            continue
        try:
            ipaddress.IPv6Address(candidate)
        except ValueError:
            continue
        return True
    return False


def redaction_errors(value, path=""):
    errors = []
    if isinstance(value, dict):
        for key, child in value.items():
            errors.extend(redaction_errors(child, f"{path}{key}."))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            errors.extend(redaction_errors(child, f"{path}{index}."))
    elif isinstance(value, str):
        if contains_network_identifier(value):
            errors.append(f"{path[:-1]}: value appears to contain a network identifier")
    return errors


def document_errors(record):
    if not isinstance(record, dict):
        return ["root: expected object"]
    errors = shape_errors(record, EVIDENCE_SPEC)
    if record.get("schema") != SCHEMA_VERSION:
        errors.append(f"schema: expected {SCHEMA_VERSION}")
    if record.get("redaction") != REDACTION_NOTICE:
        errors.append("redaction: the redaction notice must be preserved unchanged")
    boots = record.get("boots")
    if isinstance(boots, list) and len(boots) == 2:
        numbers = [boot.get("boot") if isinstance(boot, dict) else None for boot in boots]
        if numbers != [1, 2]:
            errors.append("boots: boot numbers must be exactly 1 then 2")
    errors.extend(enumeration_errors(record))
    errors.extend(timestamp_errors(record))
    errors.extend(bounded_format_errors(record))
    errors.extend(redaction_errors(record))
    return errors


def artifact_entries(record):
    installer = lookup(record, "artifacts.installer_image", {})
    root = lookup(record, "artifacts.root_lun", {})
    work = lookup(record, "artifacts.work_lun")
    return (installer if isinstance(installer, dict) else {},
            root if isinstance(root, dict) else {},
            work if isinstance(work, dict) else None)


def lun_tuple(lun):
    if not isinstance(lun, dict):
        return ("", "", 0)
    return (text(lun.get("portal_ref")), text(lun.get("target_iqn")), lun.get("lun", 0))


def check_disposable_scope(record):
    problems = {}
    labels = {
        "lab_only": "the trial is not explicitly lab-only",
        "disposable_vm": "the VM is not explicitly disposable",
        "disposable_backing": "the backing/export is not explicitly disposable",
        "isolated_network": "the network is not explicitly isolated",
    }
    for key, message in labels.items():
        value = lookup(record, f"trial.{key}")
        if value == "no":
            add_reason(problems, "fail", f"{key}: {message}")
        elif value != "yes":
            add_reason(problems, "partial", f"{key}: unknown")
    return finish_check("disposable_scope", problems)


def check_artifact_separation(record):
    problems = {}
    installer, root, work = artifact_entries(record)
    ids = {"installer_image": text(installer.get("id")), "os_root": text(root.get("id"))}
    if work is not None:
        ids["work_data"] = text(work.get("id"))
    for role, identifier in ids.items():
        if not identifier:
            add_reason(problems, "partial", f"{role}: missing synthetic identifier")
    seen = {}
    for role, identifier in ids.items():
        if identifier and identifier in seen:
            add_reason(problems, "fail",
                       f"{role} and {seen[identifier]} share synthetic identifier {identifier!r}")
        if identifier:
            seen[identifier] = role
    if installer.get("role") != "installer_image":
        add_reason(problems, "fail", "installer_image artifact has the wrong role")
    if root.get("role") != "os_root":
        add_reason(problems, "fail", "root_lun artifact has the wrong role")
    if work is not None and work.get("role") != "work_data":
        add_reason(problems, "fail", "work_lun artifact has the wrong role")

    installer_kind = installer.get("kind")
    if installer_kind == "unknown":
        add_reason(problems, "partial", "installer image kind is unknown")
    elif installer_kind == "iscsi_lun":
        add_reason(problems, "fail", "installer image must not be the OS root iSCSI LUN")
    if root.get("kind") == "unknown":
        add_reason(problems, "partial", "root LUN kind is unknown")
    elif root.get("kind") != "iscsi_lun":
        add_reason(problems, "fail", "OS root artifact is not an iSCSI LUN")
    if work is not None:
        if work.get("kind") == "unknown":
            add_reason(problems, "partial", "work-data LUN kind is unknown")
        elif work.get("kind") != "iscsi_lun":
            add_reason(problems, "fail", "work-data artifact is not an iSCSI LUN")

    root_tuple = lun_tuple(root)
    if not all((root_tuple[0], root_tuple[1], type(root_tuple[2]) is int and root_tuple[2])):
        add_reason(problems, "partial", "root LUN portal, IQN or LUN is missing")
    if work is not None:
        work_tuple = lun_tuple(work)
        if not all((work_tuple[0], work_tuple[1], type(work_tuple[2]) is int and work_tuple[2])):
            add_reason(problems, "partial", "work-data LUN portal, IQN or LUN is missing")
        elif work_tuple == root_tuple:
            add_reason(problems, "fail", "work-data and OS root resolve to the same target/LUN tuple")
    return finish_check("artifact_separation", problems)

def check_firmware(record):
    problems = {}
    mode = lookup(record, "trial.firmware_mode")
    if mode == "unknown":
        add_reason(problems, "partial", "trial firmware mode is unknown")
    elif mode not in ("uefi", "legacy"):
        add_reason(problems, "fail", "trial firmware mode is invalid")
    else:
        for boot in lookup(record, "boots", []) if isinstance(lookup(record, "boots", []), list) else []:
            if not isinstance(boot, dict):
                continue
            number = boot.get("boot", "?")
            boot_mode = boot.get("firmware_mode")
            if boot_mode == "unknown":
                add_reason(problems, "partial", f"boot {number}: firmware mode is unknown")
            elif boot_mode != mode:
                add_reason(problems, "fail",
                           f"boot {number}: firmware mode {boot_mode!r} contradicts trial mode {mode!r}")
    return finish_check("firmware_mode", problems)


def boot_event(boot, phase):
    timeline = boot.get("timeline", {}) if isinstance(boot, dict) else {}
    event = timeline.get(phase, {}) if isinstance(timeline, dict) else {}
    return event if isinstance(event, dict) else {}


def check_boot_timeline(record):
    problems = {}
    boots = lookup(record, "boots", [])
    boots = boots if isinstance(boots, list) else []
    completion = []
    for boot in boots:
        if not isinstance(boot, dict):
            continue
        number = boot.get("boot", "?")
        states = [boot_event(boot, phase).get("status") for phase in PHASES]
        stop_index = next((index for index, state in enumerate(states)
                           if state in ("failed", "not_reached")), None)
        if stop_index is not None:
            for later in range(stop_index + 1, len(states)):
                if states[later] == "observed":
                    add_reason(problems, "fail",
                               f"boot {number}: {PHASES[later]} is observed after {PHASES[stop_index]} "
                               f"was {states[stop_index]}")
        observed_count = states.count("observed")
        completion.append((number, observed_count == len(PHASES), states))
        if observed_count == len(PHASES):
            pass
        elif observed_count == 0:
            add_reason(problems, "partial", f"boot {number}: no boot timeline evidence")
        elif observed_count <= 2:
            furthest = max(index for index, state in enumerate(states) if state == "observed")
            add_reason(problems, "partial",
                       f"boot {number}: loader-only/pre-OS progress stops after {PHASES[furthest]}; "
                       "this is not SAN-root success")
        else:
            missing = [PHASES[index] for index, state in enumerate(states) if state != "observed"]
            add_reason(problems, "partial",
                       f"boot {number}: incomplete boot timeline; missing observed {', '.join(missing)}")

        previous_time = None
        for phase in PHASES:
            event = boot_event(boot, phase)
            if event.get("status") != "observed":
                continue
            stamp = parse_time(event.get("at", ""))
            if stamp is None:
                add_reason(problems, "partial", f"boot {number}: {phase} lacks a usable timestamp")
                continue
            if previous_time is not None and stamp < previous_time:
                add_reason(problems, "fail", f"boot {number}: timeline timestamps move backwards at {phase}")
            previous_time = stamp

    if len(boots) == 2 and all(isinstance(boot, dict) for boot in boots):
        first_runtime = parse_time(boot_event(boots[0], "runtime").get("at", ""))
        second_start = parse_time(boot_event(boots[1], "firmware_selection").get("at", ""))
        if first_runtime is not None and second_start is not None and second_start < first_runtime:
            add_reason(problems, "fail", "boot 2 starts before boot 1 runtime evidence ends")
    return finish_check("boot_timeline", problems)


def check_root_identity(record):
    problems = {}
    installer, root_artifact, work = artifact_entries(record)
    intended_tuple = lun_tuple(root_artifact)
    intended_complete = all((intended_tuple[0], intended_tuple[1], intended_tuple[2]))
    intended_id = text(root_artifact.get("id"))
    installer_id = text(installer.get("id"))
    work_id = text(work.get("id")) if isinstance(work, dict) else ""
    work_tuple = lun_tuple(work) if isinstance(work, dict) else None
    session_refs = []
    boots = lookup(record, "boots", [])
    boots = boots if isinstance(boots, list) else []
    for boot in boots:
        if not isinstance(boot, dict):
            continue
        number = boot.get("boot", "?")
        root = boot.get("root", {}) if isinstance(boot.get("root"), dict) else {}
        source = root.get("source")
        if source in (None, "unknown"):
            add_reason(problems, "partial", f"boot {number}: root source is unknown")
            continue
        if source != "iscsi":
            add_reason(problems, "fail",
                       f"boot {number}: root resolves to {source}, not the intended iSCSI LUN")
            continue
        for key, label in (("portal_ref", "portal"), ("target_iqn", "IQN"),
                           ("session_ref", "session"), ("backing_id", "backing identity"),
                           ("evidence_ref", "evidence reference")):
            if not text(root.get(key)):
                add_reason(problems, "partial", f"boot {number}: root {label} is missing")
        if not root.get("lun"):
            add_reason(problems, "partial", f"boot {number}: root LUN number is missing")
        actual_tuple = (text(root.get("portal_ref")), text(root.get("target_iqn")), root.get("lun"))
        actual_complete = all((actual_tuple[0], actual_tuple[1], actual_tuple[2]))
        if actual_complete and intended_complete and actual_tuple != intended_tuple:
            add_reason(problems, "fail",
                       f"boot {number}: root target tuple does not match the intended OS-root LUN")
        backing = text(root.get("backing_id"))
        if backing:
            if backing == installer_id:
                add_reason(problems, "fail",
                           f"boot {number}: OS root backing is conflated with the installer image")
            elif backing == work_id:
                add_reason(problems, "fail",
                           f"boot {number}: OS root backing is conflated with the work-data LUN")
            elif intended_id and backing != intended_id:
                add_reason(problems, "fail",
                           f"boot {number}: root backing identity is not the intended OS-root artifact")
        if work_tuple and actual_complete and actual_tuple == work_tuple:
            add_reason(problems, "fail", f"boot {number}: OS root resolves to the work-data target/LUN")
        session_refs.append((number, text(root.get("session_ref"))))
    if len(session_refs) == 2 and all(ref for _, ref in session_refs):
        if session_refs[0][1] == session_refs[1][1]:
            add_reason(problems, "fail", "both boots reuse one session reference; stale or copied evidence")
    return finish_check("root_identity", problems)


def decode_hex_bytes(value):
    try:
        return binascii.unhexlify(text(value))
    except (binascii.Error, ValueError):
        return None


def byte_details_status(obj, label, trial_id):
    """Validate the self-contained synthetic byte evidence; return (status, reasons, tuple)."""
    if not isinstance(obj, dict):
        return "partial", [f"{label}: missing byte-evidence object"], None
    missing = []
    for key, label_text in (("token", "token"), ("sha256", "SHA-256"),
                            ("content_hex", "content bytes"), ("evidence_ref", "evidence reference")):
        if not text(obj.get(key)):
            missing.append(label_text)
    if not obj.get("byte_length"):
        missing.append("byte length")
    if missing:
        return "partial", [f"{label}: missing {', '.join(missing)}"], None

    token = text(obj.get("token"))
    byte_length = obj.get("byte_length")
    digest = text(obj.get("sha256"))
    content_hex = text(obj.get("content_hex"))
    content = decode_hex_bytes(content_hex)
    contradictions = []
    prefix = trial_id + "-" if trial_id else ""
    if trial_id and not token.startswith(prefix):
        contradictions.append(f"{label}: byte token is not tied to trial id {trial_id!r}")
    elif trial_id and len(token) - len(prefix) < 8:
        contradictions.append(f"{label}: byte token has too little per-trial uniqueness evidence")
    if content is None:
        contradictions.append(f"{label}: content_hex is not valid hex")
    else:
        if type(byte_length) is int and len(content) != byte_length:
            contradictions.append(f"{label}: byte length does not match the recorded bytes")
        if hashlib.sha256(content).hexdigest() != digest:
            contradictions.append(f"{label}: SHA-256 does not match the recorded bytes")
        if not content.startswith(token.encode("utf-8")):
            contradictions.append(f"{label}: recorded bytes do not start with the unique token")
    if contradictions:
        return "fail", contradictions, None
    return "pass", [], (token, byte_length, digest, content_hex)


def marker_evidence_status(marker, expected_status, trial_id, label, require_sync=False):
    if not isinstance(marker, dict):
        return "partial", [f"{label}: missing marker object"], None
    status = marker.get("status")
    if status != expected_status:
        return "partial", [f"{label}: marker evidence is {status or 'missing'}, not {expected_status}"], None
    result, reasons, normalized = byte_details_status(marker, label, trial_id)
    if result != "pass":
        return result, reasons, None
    if require_sync and marker.get("synced") != "yes":
        return "partial", [f"{label}: write sync/persistence completion is {marker.get('synced') or 'missing'}"], None
    return "pass", [], normalized


def check_repeat_marker(record):
    problems = {}
    boots = lookup(record, "boots", [])
    if not isinstance(boots, list) or len(boots) != 2:
        add_reason(problems, "fail", "exactly two boot records are required")
        return finish_check("repeat_boot_marker", problems)
    trial_id = text(lookup(record, "trial.id", ""))
    write_status, write_reasons, written = marker_evidence_status(
        boots[0].get("marker_written"), "written", trial_id, "boot 1 marker write", require_sync=True)
    read_status, read_reasons, read_back = marker_evidence_status(
        boots[1].get("marker_read"), "read", trial_id, "boot 2 marker read")
    for status, reasons in ((write_status, write_reasons), (read_status, read_reasons)):
        for reason in reasons:
            add_reason(problems, "fail" if status == "fail" else "partial", reason)

    unused = ((boots[0].get("marker_read"), "boot 1 marker read"),
              (boots[1].get("marker_written"), "boot 2 marker write"))
    for marker, label in unused:
        if isinstance(marker, dict) and marker.get("status") != "not_applicable":
            add_reason(problems, "partial", f"{label} is not explicitly marked not applicable")
    if written and read_back and written != read_back:
        add_reason(problems, "fail", "boot 2 marker bytes differ from the unique boot 1 marker")
    return finish_check("repeat_boot_marker", problems)

def check_delete_guard(record):
    problems = {}
    _, root_artifact, _ = artifact_entries(record)
    root_id = text(root_artifact.get("id"))
    intended_tuple = lun_tuple(root_artifact)
    guard = lookup(record, "delete_guard", {})
    guard = guard if isinstance(guard, dict) else {}

    object_id = text(guard.get("object_id"))
    if not object_id:
        add_reason(problems, "partial", "delete guard: object identity is missing")
    elif root_id and object_id != root_id:
        add_reason(problems, "fail", "delete guard: the delete attempt targeted the wrong object")
    sessions = guard.get("active_sessions")
    if sessions is None:
        add_reason(problems, "partial", "delete guard: active session count is unknown")
    elif sessions != 1:
        add_reason(problems, "partial",
                   f"delete guard: {sessions} active sessions does not exercise exactly-one-session refusal")
    if guard.get("attempted") != "yes":
        add_reason(problems, "partial", "delete guard: no delete attempt is recorded")
    result = guard.get("result")
    if result == "deleted":
        add_reason(problems, "fail", "delete guard: the OS-root LUN was deleted despite an active session")
    elif result != "refused":
        add_reason(problems, "partial", f"delete guard: result is {result or 'missing'}, not refused")
    elif guard.get("refusal_reason") != "active_session":
        add_reason(problems, "partial", "delete guard: refusal is not attributed to the active session")

    present = guard.get("object_present_after")
    if present == "no":
        add_reason(problems, "fail", "delete guard: the OS-root object is absent after the delete attempt")
    elif present != "yes":
        add_reason(problems, "partial", "delete guard: post-attempt object presence is unknown")

    identity = guard.get("identity_after", {})
    identity = identity if isinstance(identity, dict) else {}
    after_tuple = ("", text(identity.get("target_iqn")), identity.get("lun", 0))
    if not text(identity.get("backing_id")) or not after_tuple[1] or not after_tuple[2]:
        add_reason(problems, "partial", "delete guard: post-attempt LUN identity is incomplete")
    else:
        if text(identity.get("backing_id")) != root_id:
            add_reason(problems, "fail", "delete guard: post-attempt backing identity differs")
        if intended_tuple[1] and after_tuple[1] != intended_tuple[1]:
            add_reason(problems, "fail", "delete guard: post-attempt IQN differs")
        if intended_tuple[2] and after_tuple[2] != intended_tuple[2]:
            add_reason(problems, "fail", "delete guard: post-attempt LUN number differs")

    session_ref = text(guard.get("session_ref"))
    boot2_session = text(lookup(record, "boots.1.root.session_ref", ""))
    if not session_ref:
        add_reason(problems, "partial", "delete guard: active session reference is missing")
    elif boot2_session and session_ref != boot2_session:
        add_reason(problems, "fail",
                   "delete guard: active session is not the recorded second-boot root session")
    elif not boot2_session:
        add_reason(problems, "partial",
                   "delete guard: the active session cannot be tied to the second-boot root session")
    if not text(guard.get("evidence_ref")):
        add_reason(problems, "partial", "delete guard: evidence reference is missing")
    if not text(guard.get("at")):
        add_reason(problems, "partial", "delete guard: observation timestamp is missing")
    return finish_check("delete_guard", problems)


def identity_problems(obj, intended_tuple, intended_id, label, problems, require_session=True):
    missing = []
    for key, name in (("portal_ref", "portal"), ("target_iqn", "IQN"), ("backing_id", "backing identity"),
                      ("evidence_ref", "evidence reference")):
        if not text(obj.get(key)):
            missing.append(name)
    if require_session and not text(obj.get("session_ref")):
        missing.append("session reference")
    if not obj.get("lun"):
        missing.append("LUN number")
    if missing:
        add_reason(problems, "partial", f"{label}: missing {', '.join(missing)}")
    actual_tuple = (text(obj.get("portal_ref")), text(obj.get("target_iqn")), obj.get("lun"))
    if all((actual_tuple[0], actual_tuple[1], actual_tuple[2])) and actual_tuple != intended_tuple:
        add_reason(problems, "fail", f"{label}: target/session identity does not match the intended OS-root LUN")
    backing = text(obj.get("backing_id"))
    if backing and intended_id and backing != intended_id:
        add_reason(problems, "fail", f"{label}: backing identity differs from the intended OS-root LUN")


def check_link_loss(record):
    problems = {}
    _, root_artifact, _ = artifact_entries(record)
    intended_tuple = lun_tuple(root_artifact)
    intended_id = text(root_artifact.get("id"))
    link = lookup(record, "link_loss", {})
    link = link if isinstance(link, dict) else {}
    down = parse_time(link.get("link_down_at", ""))
    up = parse_time(link.get("link_up_at", ""))
    if not text(link.get("link_down_at")) or not text(link.get("link_up_at")):
        add_reason(problems, "partial", "link loss: link down/up timestamps are missing")
    elif down is not None and up is not None and up < down:
        add_reason(problems, "fail", "link loss: link-up timestamp precedes link-down timestamp")

    reconnect = link.get("reconnect", {})
    reconnect = reconnect if isinstance(reconnect, dict) else {}
    if reconnect.get("observed") != "yes":
        add_reason(problems, "partial", "link loss: same-identity reconnection is not proven")
    else:
        identity_problems(reconnect, intended_tuple, intended_id, "link-loss reconnect", problems)
        reconnect_session = text(reconnect.get("session_ref"))
        boot2_session = text(lookup(record, "boots.1.root.session_ref", ""))
        if reconnect_session and boot2_session and reconnect_session != boot2_session:
            add_reason(problems, "fail",
                       "link loss: reconnection uses a different session from the pre-loss root session")

    probe = link.get("write_probe", {})
    probe = probe if isinstance(probe, dict) else {}
    if probe.get("attempted") != "yes":
        add_reason(problems, "partial", "link loss: no write probe during loss is recorded")
    trial_id = text(lookup(record, "trial.id", ""))
    byte_status, byte_reasons, probe_bytes = byte_details_status(probe, "link-loss write probe", trial_id)
    for reason in byte_reasons:
        add_reason(problems, "fail" if byte_status == "fail" else "partial", reason)
    boots = lookup(record, "boots", [])
    marker_token = ""
    if isinstance(boots, list) and boots and isinstance(boots[0], dict):
        written = boots[0].get("marker_written", {})
        if isinstance(written, dict):
            marker_token = text(written.get("token"))
    if probe_bytes and marker_token and probe_bytes[0] == marker_token:
        add_reason(problems, "fail", "link-loss probe reuses the repeat-boot marker token")

    system_result = probe.get("system_result")
    bytes_after = probe.get("bytes_after_reconnect")
    if bytes_after == "different":
        add_reason(problems, "fail", "link loss: probe bytes changed, indicating corruption or redirection")
    elif system_result == "unknown":
        add_reason(problems, "partial", "link loss: write probe system result is unknown")
    elif system_result == "succeeded" and bytes_after == "unknown":
        add_reason(problems, "partial",
                   "link loss: a succeeded write lacks post-reconnect byte evidence")
    elif system_result == "succeeded" and bytes_after not in ("absent", "byte_identical"):
        add_reason(problems, "partial", "link loss: write persistence after loss is unknown")

    post = link.get("post_reconnect_write", {})
    post = post if isinstance(post, dict) else {}
    if post.get("attempted") != "yes":
        add_reason(problems, "partial", "link loss: post-reconnect write attempt is missing")
    if post.get("verified") != "yes":
        add_reason(problems, "partial", "link loss: post-reconnect write is not verified")
    backing = text(post.get("backing_id"))
    session = text(post.get("session_ref"))
    reconnect_session = text(reconnect.get("session_ref"))
    if backing and intended_id and backing != intended_id:
        add_reason(problems, "fail", "link loss: post-reconnect write uses different backing")
    if session and reconnect_session and session != reconnect_session:
        add_reason(problems, "fail", "link loss: post-reconnect write uses a different session")
    if not backing or not session or not text(post.get("evidence_ref")):
        add_reason(problems, "partial", "link loss: post-reconnect write identity or evidence is incomplete")
    return finish_check("link_loss_integrity", problems)


def check_capture_freshness(record):
    problems = {}
    capture = lookup(record, "capture", {})
    capture = capture if isinstance(capture, dict) else {}
    if capture.get("status") != "complete":
        add_reason(problems, "partial", f"capture is {capture.get('status') or 'missing'}, not complete")
    for key in ("operator_ref", "evidence_ref"):
        if not text(capture.get(key)):
            add_reason(problems, "partial", f"capture {key} is missing")

    started = parse_time(lookup(record, "trial.started_at", ""))
    completed = parse_time(lookup(record, "trial.completed_at", ""))
    captured = parse_time(capture.get("captured_at", ""))
    if not text(lookup(record, "trial.started_at", "")) or not text(lookup(record, "trial.completed_at", "")):
        add_reason(problems, "partial", "trial start/completion timestamps are missing")
    elif started is not None and completed is not None and completed < started:
        add_reason(problems, "fail", "trial completion precedes trial start")
    if not text(capture.get("captured_at", "")):
        add_reason(problems, "partial", "capture timestamp is missing")

    events = []
    boots = lookup(record, "boots", [])
    if isinstance(boots, list):
        for boot in boots:
            if not isinstance(boot, dict):
                continue
            number = boot.get("boot", "?")
            for phase in PHASES:
                event = boot_event(boot, phase)
                if event.get("status") == "observed":
                    if not text(event.get("at")):
                        add_reason(problems, "partial", f"boot {number} {phase} lacks a timestamp")
                    events.append((f"boot {number} {phase}", parse_time(event.get("at", ""))))
    for label, path in (("delete guard", "delete_guard.at"),
                        ("link down", "link_loss.link_down_at"),
                        ("link up", "link_loss.link_up_at")):
        if not text(lookup(record, path, "")):
            add_reason(problems, "partial", f"{label} timestamp is missing")
        events.append((label, parse_time(lookup(record, path, ""))))

    if started is not None and completed is not None:
        for label, stamp in events:
            if stamp is not None and (stamp < started or stamp > completed):
                add_reason(problems, "fail", f"{label} evidence lies outside the trial start/completion bounds")
    if captured is not None and completed is not None:
        if captured < completed:
            add_reason(problems, "fail", "evidence capture precedes trial completion")
        elif captured - completed > timedelta(seconds=MAX_COLLECTION_LAG_SECONDS):
            add_reason(problems, "fail",
                       "evidence capture is stale: completed more than "
                       f"{MAX_COLLECTION_LAG_SECONDS} seconds after the trial")
    return finish_check("capture_freshness", problems)


def capped_errors(errors):
    if len(errors) <= 100:
        return errors
    return errors[:100] + [f"document: {len(errors) - 100} further validation errors omitted"]


def validate_evidence(record):
    errors = document_errors(record)
    checks = [{
        "id": "document",
        "status": "pass" if not errors else "fail",
        "reasons": capped_errors(errors),
    }]
    checks.extend([
        check_disposable_scope(record),
        check_artifact_separation(record),
        check_firmware(record),
        check_boot_timeline(record),
        check_root_identity(record),
        check_repeat_marker(record),
        check_delete_guard(record),
        check_link_loss(record),
        check_capture_freshness(record),
    ])
    counts = {"pass": 0, "partial": 0, "fail": 0}
    for check in checks:
        counts[check["status"]] += 1
    if counts["fail"]:
        verdict = "fail"
    elif counts["partial"]:
        verdict = "partial"
    else:
        verdict = "pass"
    return {
        "schema": VALIDATION_SCHEMA_VERSION,
        "verdict": verdict,
        "sanboot_root_evidence_sufficient": verdict == "pass",
        "scope": SCOPE_NOTICE,
        "summary": counts,
        "checks": checks,
    }


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate field")
    return obj


def reject_constant(value):
    raise ValueError(f"non-standard JSON value {value}")


def json_depth(value, depth=0):
    if depth > MAX_JSON_DEPTH:
        raise ValueError("JSON nesting is too deep")
    if isinstance(value, dict):
        for child in value.values():
            json_depth(child, depth + 1)
    elif isinstance(value, list):
        for child in value:
            json_depth(child, depth + 1)
    return True


def read_record(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_EVIDENCE_BYTES:
        raise ValueError("expected a bounded regular JSON file")
    data = path.read_bytes()
    record = json.loads(data.decode("utf-8"), object_pairs_hook=unique_object,
                        parse_constant=reject_constant)
    if not isinstance(record, dict):
        raise ValueError("expected a JSON object")
    json_depth(record)
    return record


def validate_file(path):
    try:
        record = read_record(Path(path))
    except (OSError, UnicodeError, ValueError, RecursionError) as exc:
        return {
            "schema": VALIDATION_SCHEMA_VERSION,
            "verdict": "fail",
            "sanboot_root_evidence_sufficient": False,
            "scope": SCOPE_NOTICE,
            "summary": {"pass": 0, "partial": 0, "fail": 1},
            "checks": [{
                "id": "document",
                "status": "fail",
                "reasons": [f"evidence unreadable, malformed or over bounded limits: {exc}"],
            }],
        }, 1
    result = validate_evidence(record)
    return result, {"pass": 0, "partial": 2, "fail": 1}[result["verdict"]]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", nargs="?", type=Path,
                        help="bounded redacted JSON evidence document to validate")
    parser.add_argument("--template", action="store_true", help="print the unknown-evidence intake template")
    args = parser.parse_args(argv)
    if args.template:
        print(json.dumps(evidence_template(), indent=2))
        return 0
    if args.evidence is None:
        parser.error("an evidence JSON path is required unless --template is used")
    payload, status = validate_file(args.evidence)
    print(json.dumps(payload, separators=(",", ":")))
    return status


if __name__ == "__main__":
    sys.exit(main())
