"""Offline disruptive maintenance decision briefs and metadata validator (ADM12).

This module models five high-blast-radius maintenance operations as completely
independent design briefs and metadata-only readiness checks:
- ``factory_restore``
- ``sdr_package``
- ``bmc_firmware``
- ``uefi_bios_update``
- ``license_activation``

Hard invariants:
- No live updater, flasher, or reset handler exists here.
- Every validation result is strictly non-executable (``executable=False``,
  ``creates_update_action=False``, ``creates_reset_action=False``).
- Wrong board, unsupported/missing license, unknown provenance, interrupted
  prior operation, or missing recovery medium each block readiness.
- Even a fully populated record requires an independent approval (distinct
  reviewer, bound to the exact operation) before any future implementation work.
"""

from copy import deepcopy
import hashlib
import json

DISRUPTIVE_OPERATIONS = (
    "factory_restore",
    "sdr_package",
    "bmc_firmware",
    "uefi_bios_update",
    "license_activation",
)

DECISION_BRIEFS = {
    "factory_restore": {
        "operation": "factory_restore",
        "title": "BMC Factory Default Restore",
        "decision": "defer",
        "compatible_boards": ("X9DRi-F", "X10DRU-i+"),
        "provenance_requirements": "Verified local administrator change record and matching ADM11 private backup digest",
        "authorized_operator_role": "admin_with_physical_access",
        "preservation_choices": ("preserve_lan_config", "preserve_users", "full_wipe"),
        "expected_downtime": "2-5 minutes BMC outage; console, virtual media, and fan telemetry unavailable; host remains powered",
        "recovery_medium": "verified_adm11_private_backup_and_local_console",
        "vendor_support": "Supermicro IPMI/ATEN factory reset semantics vary by X9/X10 firmware; preservation flags must be live-checked per generation",
        "requires_entitlement": False,
        "allowed_license_kinds": (),
        "future_issue_boundary": "One standalone issue for factory-restore dry-run and post-reset network/account recovery verification",
    },
    "sdr_package": {
        "operation": "sdr_package",
        "title": "Sensor Data Record (SDR) Package Update",
        "decision": "defer",
        "compatible_boards": ("X9DRi-F", "X10DRU-i+"),
        "provenance_requirements": "Signed vendor SDR package with verified SHA-256 digest matching exact board revision",
        "authorized_operator_role": "admin_with_thermal_owner",
        "preservation_choices": ("archive_prior_sdr_snapshot", "preserve_fan_labels"),
        "expected_downtime": "1-3 minutes sensor/fan telemetry reset; fan control must hand back to BMC before update",
        "recovery_medium": "archived_vendor_sdr_package_and_physical_bmc_access",
        "vendor_support": "Board-specific Supermicro SDR packages; mismatched SDR corrupts sensor scaling and fan thresholds",
        "requires_entitlement": False,
        "allowed_license_kinds": (),
        "future_issue_boundary": "One standalone issue for read-only SDR revision diffing and fan-handback preflight",
    },
    "bmc_firmware": {
        "operation": "bmc_firmware",
        "title": "BMC Firmware Update",
        "decision": "defer",
        "compatible_boards": ("X9DRi-F", "X10DRU-i+"),
        "provenance_requirements": "Official vendor firmware image with verified SHA-256 digest and vendor signature",
        "authorized_operator_role": "admin_with_physical_access",
        "preservation_choices": ("preserve_configuration", "preserve_sdr", "preserve_ssl_cert"),
        "expected_downtime": "5-10 minutes complete BMC reboot and flash; all remote management, console, and sidecar fan control offline",
        "recovery_medium": "verified_adm11_backup_plus_on_site_spi_or_dos_recovery_media",
        "vendor_support": "Supermicro X9/X10 BMC firmware; interrupted flash can brick out-of-band management",
        "requires_entitlement": False,
        "allowed_license_kinds": (),
        "future_issue_boundary": "One standalone issue for BMC firmware version inventory and staged checksum verification without flashing",
    },
    "uefi_bios_update": {
        "operation": "uefi_bios_update",
        "title": "Licensed UEFI BIOS Update",
        "decision": "defer",
        "compatible_boards": ("X10DRU-i+",),
        "provenance_requirements": "Official vendor UEFI BIOS image with verified SHA-256 digest, vendor signature, and board-revision match",
        "authorized_operator_role": "admin_with_physical_access",
        "preservation_choices": ("preserve_smbios", "preserve_nvram_settings", "reset_cmos_defaults"),
        "expected_downtime": "10-20 minutes host power-off/reboot window; full host workload outage",
        "recovery_medium": "verified_bios_recovery_usb_and_physical_console",
        "vendor_support": "Supermicro OOB BIOS update requires an active SFT-OOB-LIC or SFT-DCMS-SINGLE license on X10+",
        "requires_entitlement": True,
        "allowed_license_kinds": ("SFT-OOB-LIC", "SFT-DCMS-SINGLE"),
        "future_issue_boundary": "One standalone issue for OOB BIOS license/image compatibility check without flashing",
    },
    "license_activation": {
        "operation": "license_activation",
        "title": "BMC Out-of-Band License Activation",
        "decision": "defer",
        "compatible_boards": ("X10DRU-i+",),
        "provenance_requirements": "Vendor-issued MAC-bound license key receipt with verified entitlement provenance (key material never stored in public repo)",
        "authorized_operator_role": "admin_owner",
        "preservation_choices": ("retain_existing_bmc_config",),
        "expected_downtime": "No host downtime; brief BMC entitlement refresh",
        "recovery_medium": "offline_vendor_license_receipt_and_bmc_mac_inventory",
        "vendor_support": "Supermicro OOB license keys are bound to BMC MAC address and non-transferable across boards",
        "requires_entitlement": True,
        "allowed_license_kinds": ("SFT-OOB-LIC", "SFT-DCMS-SINGLE"),
        "future_issue_boundary": "One standalone issue for read-only license status inspection and MAC-binding metadata check",
    },
}


def describe_decision_briefs():
    """Return a deep copy of all five independent disruptive maintenance briefs."""
    return deepcopy(DECISION_BRIEFS)


def _non_empty_str(value):
    return isinstance(value, str) and bool(value.strip())


def _valid_sha256(value):
    if not isinstance(value, str) or len(value) != 64:
        return False
    return all(ch in "0123456789abcdef" for ch in value.lower())


def _record_digest(payload):
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def validate_maintenance_readiness(operation, record):
    """Validate metadata-only readiness for one disruptive maintenance operation.

    Never creates an executable update or reset action.
    """
    base = {
        "operation": operation,
        "status": "blocked",
        "reasons": [],
        "executable": False,
        "creates_update_action": False,
        "creates_reset_action": False,
        "can_request_human_review": False,
        "independent_approval_satisfied": False,
        "future_issue_boundary": None,
        "decision": None,
        "record_digest": None,
    }

    if operation not in DECISION_BRIEFS:
        base["reasons"].append("unknown_maintenance_operation")
        return base

    brief = DECISION_BRIEFS[operation]
    base["future_issue_boundary"] = brief["future_issue_boundary"]
    base["decision"] = brief["decision"]

    if not isinstance(record, dict):
        base["reasons"].append("invalid_record")
        return base

    reasons = []

    # 1. Board compatibility check
    target_board = record.get("target_board")
    package = record.get("package") if isinstance(record.get("package"), dict) else {}
    pkg_boards = package.get("compatible_boards")
    if (
        not _non_empty_str(target_board)
        or target_board not in brief["compatible_boards"]
        or not isinstance(pkg_boards, (list, tuple))
        or target_board not in pkg_boards
    ):
        reasons.append("incompatible_board")

    if not _non_empty_str(package.get("package_id")) or not _non_empty_str(package.get("version")):
        reasons.append("missing_package_identity")

    # 2. Vendor provenance check
    provenance = record.get("provenance") if isinstance(record.get("provenance"), dict) else {}
    if (
        provenance.get("vendor_verified") is not True
        or provenance.get("signature_verified") is not True
        or not _non_empty_str(provenance.get("source"))
        or not _valid_sha256(provenance.get("sha256"))
    ):
        reasons.append("unknown_or_unverified_provenance")

    # 3. License / entitlement check (required for licensed operations)
    entitlement = record.get("entitlement") if isinstance(record.get("entitlement"), dict) else {}
    if brief["requires_entitlement"]:
        lic_kind = entitlement.get("license_kind")
        if (
            entitlement.get("status") != "active"
            or lic_kind not in brief["allowed_license_kinds"]
        ):
            reasons.append("missing_or_unsupported_entitlement")

    # 4. Prior operation state check (block if any interrupted/unreconciled op)
    if record.get("prior_operation_state") != "clean":
        reasons.append("interrupted_prior_operation")

    # 5. Recovery medium and authorized recovery operator check
    recovery = record.get("recovery") if isinstance(record.get("recovery"), dict) else {}
    if (
        recovery.get("medium") != brief["recovery_medium"]
        or recovery.get("verified") is not True
    ):
        reasons.append("missing_recovery_medium")

    if not _non_empty_str(recovery.get("authorized_operator")):
        reasons.append("missing_authorized_operator")

    # 6. Preservation choices check
    preservation = record.get("preservation_choices")
    if (
        not isinstance(preservation, (list, tuple))
        or not preservation
        or any(choice not in brief["preservation_choices"] for choice in preservation)
    ):
        reasons.append("invalid_or_missing_preservation_choices")

    # 7. Requester check
    requested_by = record.get("requested_by")
    if not _non_empty_str(requested_by):
        reasons.append("missing_requester")

    base["record_digest"] = _record_digest({"operation": operation, "record": record})

    if reasons:
        base["status"] = "blocked"
        base["reasons"] = reasons
        return base

    # Technical metadata is complete: record may request human review.
    base["can_request_human_review"] = True

    approval = record.get("independent_approval")
    if approval is None:
        base["status"] = "needs_human_review"
        base["reasons"] = ["independent_approval_required"]
        return base

    approval_reasons = []
    if not isinstance(approval, dict):
        approval_reasons.append("invalid_independent_approval")
    else:
        if approval.get("independent") is not True or approval.get("approved") is not True:
            approval_reasons.append("independent_approval_not_granted")
        if approval.get("operation") != operation:
            approval_reasons.append("approval_operation_mismatch")
        reviewer = approval.get("reviewer")
        if not _non_empty_str(reviewer):
            approval_reasons.append("missing_approval_reviewer")
        elif reviewer == requested_by:
            approval_reasons.append("self_approval_forbidden")

    if approval_reasons:
        base["status"] = "blocked"
        base["reasons"] = approval_reasons
        return base

    base["status"] = "approved_for_independent_issue"
    base["independent_approval_satisfied"] = True
    base["reasons"] = []
    return base
