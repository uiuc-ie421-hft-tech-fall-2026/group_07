"""Offline redacted diagnostic export and private configuration backup planner (ADM11).

This module is deliberately pure and read-only: it validates synthetic archive
listings, builds redacted diagnostic summaries using an explicit field allowlist
and sensitive-field policy, and enforces strict separation between four distinct
maintenance actions: ``event_logging_enable``, ``config_backup``,
``config_restore``, and ``factory_defaults`` (plus ``diagnostic_export``).

Hard invariants:
- Diagnostic exports include ONLY allowlisted non-sensitive fields, omit all
  private configuration backup contents, and confer zero restore authority
  (``restore_authority=False``, ``contains_private_backup=False``).
- Unclassified private fields and missing sensitive-field policies fail closed.
- Backup archive validation checks schema version, board identity, firmware
  version, expected members, byte sizes, and SHA-256 digests without restoring
  or mutating any target state (``applied=False``, ``executable=False``).
"""

from copy import deepcopy
import hashlib
import json

SUPPORTED_SCHEMA_VERSIONS = ("1.0",)

SEPARATE_ACTIONS = (
    "event_logging_enable",
    "diagnostic_export",
    "config_backup",
    "config_restore",
    "factory_defaults",
)

DIAGNOSTIC_FIELD_ALLOWLIST = frozenset({
    "board_identity",
    "firmware_version",
    "schema_version",
    "power_state",
    "sensor_summary",
    "sel_summary",
    "fan_mode_summary",
    "service_health",
    "network_summary",
    "collected_at",
})

DEFAULT_SENSITIVE_FIELD_POLICY = {
    "policy_version": "1.0",
    "redacted_fields": (
        "bmc_passwords",
        "ipmi_user_hashes",
        "tls_private_keys",
        "snmp_communities",
        "ldap_bind_secret",
        "smtp_password",
        "session_tokens",
        "private_config_blob",
    ),
    "private_backup_only_fields": (
        "bmc_accounts_config",
        "network_static_config",
        "alert_destinations_config",
        "bios_cmos_profile",
        "fan_policy_config",
        "private_config_blob",
    ),
}

FORBIDDEN_CREDENTIAL_MARKERS = (
    "password",
    "secret",
    "private_key",
    "token",
    "credential",
    "hash",
    "community",
)


def _non_empty_str(value):
    return isinstance(value, str) and bool(value.strip())


def _canonical_digest(payload):
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _valid_sensitive_policy(policy):
    if not isinstance(policy, dict):
        return False
    if not _non_empty_str(policy.get("policy_version")):
        return False
    redacted = policy.get("redacted_fields")
    private_only = policy.get("private_backup_only_fields")
    if not isinstance(redacted, (list, tuple, set, frozenset)) or not redacted:
        return False
    if not isinstance(private_only, (list, tuple, set, frozenset)) or not private_only:
        return False
    return all(_non_empty_str(f) for f in redacted) and all(_non_empty_str(f) for f in private_only)


def _valid_sha256_hex(value):
    if not isinstance(value, str) or len(value) != 64:
        return False
    return all(ch in "0123456789abcdef" for ch in value.lower())


def export_redacted_diagnostic(snapshot, sensitive_policy):
    """Produce a redacted diagnostic export from an offline snapshot.

    Fails closed when the schema is unsupported, the sensitive-field policy is
    missing/invalid, or the snapshot contains unclassified fields outside the
    diagnostic allowlist and declared sensitive policy. Never exposes credentials,
    never includes private backup contents, and never confers restore authority.
    """
    result = {
        "kind": "diagnostic_export",
        "status": "rejected",
        "reasons": [],
        "applied": False,
        "executable": False,
        "restore_authority": False,
        "contains_private_backup": False,
        "export": None,
        "redacted_fields": [],
        "excluded_private_fields": [],
        "export_digest": None,
    }

    if not isinstance(snapshot, dict):
        result["reasons"].append("invalid_snapshot")
        return result

    if not _valid_sensitive_policy(sensitive_policy):
        result["reasons"].append("missing_sensitive_field_policy")
        return result

    schema_version = snapshot.get("schema_version")
    if schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        result["reasons"].append("unsupported_schema_version")

    if not _non_empty_str(snapshot.get("board_identity")):
        result["reasons"].append("missing_board_identity")

    if not _non_empty_str(snapshot.get("firmware_version")):
        result["reasons"].append("missing_firmware_version")

    redacted_set = set(sensitive_policy["redacted_fields"])
    private_only_set = set(sensitive_policy["private_backup_only_fields"])

    unclassified = sorted(
        key for key in snapshot.keys()
        if key not in DIAGNOSTIC_FIELD_ALLOWLIST
        and key not in redacted_set
        and key not in private_only_set
    )
    if unclassified:
        result["reasons"].append("unclassified_private_fields:" + ",".join(unclassified))

    if result["reasons"]:
        return result

    exported = {}
    redacted_seen = []
    private_excluded = []
    for key in sorted(snapshot.keys()):
        if key in redacted_set:
            redacted_seen.append(key)
        elif key in private_only_set:
            private_excluded.append(key)
        elif key in DIAGNOSTIC_FIELD_ALLOWLIST:
            value = deepcopy(snapshot[key])
            # Guard against nested credential-like keys leaking inside allowlisted dicts.
            if _contains_forbidden_key(value):
                result["reasons"].append("credential_leak_in_allowlisted_field:" + key)
                return result
            exported[key] = value

    result["status"] = "ok"
    result["export"] = exported
    result["redacted_fields"] = redacted_seen
    result["excluded_private_fields"] = private_excluded
    result["export_digest"] = _canonical_digest(exported)
    return result


def _contains_forbidden_key(value):
    if isinstance(value, dict):
        for k, v in value.items():
            lowered = str(k).lower()
            if any(marker in lowered for marker in FORBIDDEN_CREDENTIAL_MARKERS):
                return True
            if _contains_forbidden_key(v):
                return True
    elif isinstance(value, (list, tuple)):
        return any(_contains_forbidden_key(item) for item in value)
    return False


def build_backup_manifest(
    board_identity,
    firmware_version,
    schema_version,
    members,
    sensitive_policy,
    encrypted=True,
):
    """Build a restricted private configuration backup manifest (metadata only)."""
    reasons = []
    if not _non_empty_str(board_identity):
        reasons.append("missing_board_identity")
    if not _non_empty_str(firmware_version):
        reasons.append("missing_firmware_version")
    if schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        reasons.append("unsupported_schema_version")
    if not _valid_sensitive_policy(sensitive_policy):
        reasons.append("missing_sensitive_field_policy")
    if not isinstance(members, (list, tuple)) or not members:
        reasons.append("missing_manifest_members")
    if encrypted is not True:
        reasons.append("unencrypted_private_backup_rejected")

    normalized_members = []
    seen_names = set()
    if isinstance(members, (list, tuple)):
        for member in members:
            if not isinstance(member, dict):
                reasons.append("invalid_member_entry")
                continue
            name = member.get("name")
            size = member.get("size")
            digest = member.get("sha256")
            if not _non_empty_str(name) or "/" in name or ".." in name:
                reasons.append("invalid_member_name")
                continue
            if name in seen_names:
                reasons.append("duplicate_member_name:" + name)
                continue
            seen_names.add(name)
            if not isinstance(size, int) or isinstance(size, bool) or size < 0:
                reasons.append("invalid_member_size:" + name)
                continue
            if not _valid_sha256_hex(digest):
                reasons.append("invalid_member_digest:" + name)
                continue
            normalized_members.append({
                "name": name,
                "size": size,
                "sha256": digest.lower(),
                "classification": str(member.get("classification") or "private_config"),
            })

    if reasons:
        return {
            "kind": "config_backup_manifest",
            "status": "rejected",
            "reasons": reasons,
            "manifest": None,
            "applied": False,
        }

    manifest = {
        "kind": "config_backup_manifest",
        "board_identity": board_identity,
        "firmware_version": firmware_version,
        "schema_version": schema_version,
        "encrypted": True,
        "sensitive_policy_version": sensitive_policy["policy_version"],
        "members": sorted(normalized_members, key=lambda item: item["name"]),
        "restore_exclusions": [
            "live_session_tokens",
            "ephemeral_sel_entries",
            "tls_private_keys_without_rotation",
            "factory_defaults_reset",
        ],
    }
    manifest["manifest_digest"] = _canonical_digest(manifest)
    return {
        "kind": "config_backup_manifest",
        "status": "ok",
        "reasons": [],
        "manifest": manifest,
        "applied": False,
    }


def validate_backup_archive(manifest, archive_listing, target_board, sensitive_policy):
    """Validate a synthetic private backup archive listing offline without restoring."""
    result = {
        "kind": "backup_archive_validation",
        "status": "rejected",
        "reasons": [],
        "verified": False,
        "restored": False,
        "applied": False,
        "executable": False,
        "missing_members": [],
        "unexpected_members": [],
        "mismatched_members": [],
    }

    if not isinstance(manifest, dict) or manifest.get("kind") != "config_backup_manifest":
        result["reasons"].append("invalid_manifest")
        return result

    if not _valid_sensitive_policy(sensitive_policy):
        result["reasons"].append("missing_sensitive_field_policy")
        return result

    if manifest.get("schema_version") not in SUPPORTED_SCHEMA_VERSIONS:
        result["reasons"].append("unsupported_schema_version")

    if not _non_empty_str(manifest.get("firmware_version")):
        result["reasons"].append("missing_firmware_version")

    if manifest.get("encrypted") is not True:
        result["reasons"].append("unencrypted_private_backup_rejected")

    if not _non_empty_str(target_board) or manifest.get("board_identity") != target_board:
        result["reasons"].append("board_mismatch")

    expected_members = manifest.get("members")
    if not isinstance(expected_members, list) or not expected_members:
        result["reasons"].append("missing_manifest_members")
        return result

    if not isinstance(archive_listing, (list, tuple)):
        result["reasons"].append("invalid_archive_listing")
        return result

    expected_by_name = {m["name"]: m for m in expected_members if isinstance(m, dict) and _non_empty_str(m.get("name"))}
    actual_by_name = {}
    for entry in archive_listing:
        if not isinstance(entry, dict) or not _non_empty_str(entry.get("name")):
            result["reasons"].append("invalid_archive_entry")
            continue
        name = entry["name"]
        if name in actual_by_name:
            result["reasons"].append("duplicate_archive_member:" + name)
            continue
        actual_by_name[name] = entry

    missing = sorted(name for name in expected_by_name if name not in actual_by_name)
    unexpected = sorted(name for name in actual_by_name if name not in expected_by_name)
    result["missing_members"] = missing
    result["unexpected_members"] = unexpected
    if missing:
        result["reasons"].append("partial_archive_missing_members")
    if unexpected:
        result["reasons"].append("unexpected_archive_members")

    mismatched = []
    for name, expected in sorted(expected_by_name.items()):
        actual = actual_by_name.get(name)
        if actual is None:
            continue
        if actual.get("size") != expected.get("size"):
            mismatched.append({"name": name, "reason": "size_mismatch"})
            result["reasons"].append("member_size_mismatch:" + name)
        actual_digest = actual.get("sha256")
        if not _valid_sha256_hex(actual_digest) or actual_digest.lower() != expected["sha256"].lower():
            mismatched.append({"name": name, "reason": "digest_mismatch"})
            result["reasons"].append("member_digest_mismatch:" + name)
        if actual.get("unclassified_fields"):
            result["reasons"].append("unclassified_private_fields:" + name)
        if actual.get("contains_plaintext_credentials") is True:
            result["reasons"].append("plaintext_credentials_in_archive:" + name)

    result["mismatched_members"] = mismatched

    if not result["reasons"]:
        result["status"] = "verified"
        result["verified"] = True
    return result


def plan_bundle_action(
    action,
    target_board=None,
    artifact=None,
    archive_validation=None,
    restore_approved=False,
):
    """Plan one strictly isolated maintenance action offline without applying it.

    Enforces that event logging enablement, diagnostic export, private backup,
    configuration restore, and factory defaults are never combined or confused.
    """
    if action not in SEPARATE_ACTIONS:
        return {
            "action": action,
            "status": "denied",
            "reasons": ["unknown_action"],
            "executable": False,
            "applied": False,
        }

    if action == "diagnostic_export":
        return {
            "action": action,
            "status": "planned",
            "reasons": [],
            "confers_restore_authority": False,
            "changes_device_state": False,
            "executable": False,
            "applied": False,
        }

    if action == "event_logging_enable":
        return {
            "action": action,
            "status": "planned",
            "reasons": ["requires_separate_logging_approval"],
            "bundles_backup_or_restore": False,
            "executable": False,
            "applied": False,
        }

    if action == "config_backup":
        if not _non_empty_str(target_board):
            return {
                "action": action,
                "status": "denied",
                "reasons": ["missing_target_board"],
                "executable": False,
                "applied": False,
            }
        return {
            "action": action,
            "status": "planned",
            "reasons": [],
            "target_board": target_board,
            "bundles_restore_or_factory_defaults": False,
            "executable": False,
            "applied": False,
        }

    if action == "factory_defaults":
        return {
            "action": action,
            "status": "denied",
            "reasons": ["factory_defaults_requires_independent_disruptive_decision"],
            "executable": False,
            "applied": False,
        }

    # action == "config_restore"
    reasons = []
    if isinstance(artifact, dict) and artifact.get("kind") == "diagnostic_export":
        reasons.append("diagnostic_export_cannot_restore")
    if not isinstance(archive_validation, dict) or archive_validation.get("verified") is not True:
        reasons.append("unverified_backup_archive")
    if not _non_empty_str(target_board):
        reasons.append("missing_target_board")
    if restore_approved is not True:
        reasons.append("restore_denied_unapproved")

    if reasons:
        return {
            "action": action,
            "status": "denied",
            "reasons": reasons,
            "executable": False,
            "applied": False,
        }

    return {
        "action": action,
        "status": "reviewable",
        "reasons": [],
        "target_board": target_board,
        "executable": False,
        "applied": False,
    }
