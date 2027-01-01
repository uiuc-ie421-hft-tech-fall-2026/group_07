"""Offline BMC alert destination and PEF edit preview model (ADM05).

Builds separate, typed preview documents for:
1. Adding, changing, or deleting one BMC alert destination slot.
2. Adding, changing, or deleting one PEF policy entry.
3. Adding, changing, or deleting one PEF event filter entry.

Resolves slots and references against a PAR05 reviewed snapshot
(`services/kvm-mcp/alert_inventory.py`), enforces generation-specific enum
models, keeps all power-changing / disruptive actions disabled, and never
dispatches external messages or mutates the input snapshot.
"""

from __future__ import annotations

from copy import deepcopy
import hashlib
import ipaddress
import json
from pathlib import Path
import sys
from typing import Any

_MCP_DIR = str(Path(__file__).resolve().parents[1] / "kvm-mcp")
if _MCP_DIR not in sys.path:
    sys.path.insert(0, _MCP_DIR)

import alert_inventory  # noqa: E402


DESTRUCTIVE_ACTIONS = frozenset(alert_inventory.DESTRUCTIVE_ACTIONS)
KNOWN_ACTIONS = frozenset(alert_inventory.KNOWN_ACTIONS)
ALLOWED_FILTER_ACTIONS = frozenset({"alert"})

VALID_OPERATIONS = frozenset({"add", "change", "delete"})

# Exact generation-specific enum models; unknown generations are rejected.
GENERATION_MODELS: dict[str, dict[str, Any]] = {
    "supermicro_x9": {
        "destination_slots": (1, 16),
        "policy_slots": (1, 16),
        "filter_slots": (1, 16),
        "destination_types": frozenset({"pet_trap", "smtp_email"}),
        "severities": frozenset({"informational", "warning", "critical", "non_recoverable"}),
        "policy_rules": frozenset({"always_send", "match_first", "proceed_next"}),
        "gateways": frozenset({"default", "backup"}),
        "allowed_filter_actions": ALLOWED_FILTER_ACTIONS,
        "disruptive_actions_disabled": True,
    },
    "supermicro_x10": {
        "destination_slots": (1, 16),
        "policy_slots": (1, 32),
        "filter_slots": (1, 40),
        "destination_types": frozenset({"pet_trap", "smtp_email", "snmp_v1_trap", "snmp_v2c_trap"}),
        "severities": frozenset({"informational", "warning", "critical", "non_recoverable"}),
        "policy_rules": frozenset({"always_send", "match_first", "proceed_next"}),
        "gateways": frozenset({"default", "backup"}),
        "allowed_filter_actions": ALLOWED_FILTER_ACTIONS,
        "disruptive_actions_disabled": True,
    },
    "generic_ipmi": {
        "destination_slots": (1, 15),
        "policy_slots": (1, 16),
        "filter_slots": (1, 16),
        "destination_types": frozenset({"pet_trap"}),
        "severities": frozenset({"informational", "warning", "critical", "non_recoverable"}),
        "policy_rules": frozenset({"always_send", "match_first", "proceed_next"}),
        "gateways": frozenset({"default", "backup"}),
        "allowed_filter_actions": ALLOWED_FILTER_ACTIONS,
        "disruptive_actions_disabled": True,
    },
}

_FORBIDDEN_SECRET_KEYS = frozenset({
    "community",
    "community_string",
    "snmp_community",
    "password",
    "mail_pwd",
    "smtp_password",
    "secret",
    "token",
})

_ALLOWED_DESTINATION_FIELDS = frozenset({
    "channel",
    "type",
    "ip_address",
    "email",
    "enabled",
    "severity",
    "gateway",
    "acknowledge",
    "retry_interval",
    "retries",
})

_ALLOWED_POLICY_FIELDS = frozenset({
    "policy_set",
    "enabled",
    "rule",
    "channel",
    "destination_slot",
    "destination_type",
    "event_specific",
})

_ALLOWED_FILTER_FIELDS = frozenset({
    "enabled",
    "sensor_type",
    "event_severity",
    "actions",
    "policy_set",
})

DEFAULT_PLAN_TTL_SECONDS = 900.0
DEFAULT_MAX_SNAPSHOT_AGE_SECONDS = 300.0


def _canonical_json(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def _digest(payload: Any) -> str:
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _int_value(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _number(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _has_forbidden_secrets(value: Any) -> bool:
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str) and key.lower() in _FORBIDDEN_SECRET_KEYS:
                return True
            if _has_forbidden_secrets(item):
                return True
    elif isinstance(value, (list, tuple)):
        return any(_has_forbidden_secrets(item) for item in value)
    return False


def _is_valid_ip(value: Any) -> bool:
    text = _text(value)
    if not text:
        return False
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        return False


def classify_destination_slot(entry: dict[str, Any] | None) -> str:
    """Distinguish absent, empty, occupied_disabled, and occupied_enabled slots."""
    if entry is None:
        return "absent"
    if entry.get("empty") is True or entry.get("configured") is False:
        return "empty"
    if entry.get("enabled") is False:
        return "occupied_disabled"
    return "occupied_enabled"


def _duplicate_slots(entries: list[dict[str, Any]]) -> set[int]:
    seen: set[int] = set()
    dups: set[int] = set()
    for item in entries:
        slot = _int_value(item.get("slot"))
        if slot is None:
            continue
        if slot in seen or item.get("duplicate") is True:
            dups.add(slot)
        seen.add(slot)
    return dups


def _policies_referencing_destination(
    snapshot: dict[str, Any],
    *,
    slot: int,
    channel: int | None,
    dest_entry: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Find every policy that explicitly or via IP/channel metadata references a destination slot."""
    matches: list[dict[str, Any]] = []
    dest_ip = _text((dest_entry or {}).get("ip_address"))
    for pol in snapshot.get("policies") or []:
        if not isinstance(pol, dict):
            continue
        pol_slot = _int_value(pol.get("destination_slot"))
        pol_channel = _int_value(pol.get("channel"))
        pol_ip = _text(pol.get("ip_address"))
        same_channel = channel is None or pol_channel is None or pol_channel == channel
        explicit_match = pol_slot == slot and same_channel
        ip_match = bool(dest_ip and pol_ip and pol_ip == dest_ip and same_channel)
        if explicit_match or ip_match:
            matches.append({
                "policy_slot": _int_value(pol.get("slot")),
                "policy_set": _int_value(pol.get("policy_set")),
                "enabled": pol.get("enabled"),
                "match_kind": "explicit_slot" if explicit_match else "address_metadata",
            })
    return matches


def _filters_referencing_policy_set(snapshot: dict[str, Any], policy_set: int) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    for flt in snapshot.get("filters") or []:
        if not isinstance(flt, dict):
            continue
        if _int_value(flt.get("policy_set")) == policy_set:
            matches.append({
                "filter_slot": _int_value(flt.get("slot")),
                "enabled": flt.get("enabled"),
            })
    return matches


def _check_common_envelope(
    *,
    target_id: str,
    target_revision: str,
    generation: str,
    actor: str,
    snapshot: dict[str, Any],
    snapshot_observed_at: float | None,
    now: float,
    max_snapshot_age_seconds: float,
) -> tuple[list[str], dict[str, Any] | None]:
    reasons: list[str] = []
    if not _text(target_id):
        reasons.append("missing_target_id")
    if not _text(target_revision):
        reasons.append("missing_target_revision")
    if not _text(actor):
        reasons.append("missing_actor")
    if not isinstance(snapshot, dict):
        reasons.append("invalid_snapshot")
    model = GENERATION_MODELS.get(generation)
    if model is None:
        reasons.append(f"unsupported_generation:{generation}")
    now_ts = _number(now)
    obs_ts = _number(snapshot_observed_at)
    if now_ts is None or obs_ts is None:
        reasons.append("missing_observation_timestamp")
    else:
        age = now_ts - obs_ts
        if age < 0:
            reasons.append("snapshot_observation_in_future")
        elif age > float(max_snapshot_age_seconds):
            reasons.append("stale_snapshot")
    return reasons, model


def preview_destination_edit(
    *,
    target_id: str,
    target_revision: str,
    generation: str,
    actor: str,
    snapshot: dict[str, Any],
    snapshot_observed_at: float | None,
    operation: str,
    slot: int,
    proposed: dict[str, Any] | None = None,
    now: float,
    ttl_seconds: float = DEFAULT_PLAN_TTL_SECONDS,
    max_snapshot_age_seconds: float = DEFAULT_MAX_SNAPSHOT_AGE_SECONDS,
) -> dict[str, Any]:
    """Preview adding, changing, or deleting one BMC alert destination slot."""
    if _has_forbidden_secrets(proposed):
        raise ValueError("secret material is forbidden in destination preview")

    reasons, model = _check_common_envelope(
        target_id=target_id,
        target_revision=target_revision,
        generation=generation,
        actor=actor,
        snapshot=snapshot,
        snapshot_observed_at=snapshot_observed_at,
        now=now,
        max_snapshot_age_seconds=max_snapshot_age_seconds,
    )

    if operation not in VALID_OPERATIONS:
        reasons.append(f"unsupported_operation:{operation}")

    slot_num = _int_value(slot)
    if slot_num is None:
        reasons.append("invalid_slot_index")
    elif model is not None:
        lo, hi = model["destination_slots"]
        if not (lo <= slot_num <= hi):
            reasons.append(f"slot_out_of_range:{slot_num}")

    destinations = list((snapshot or {}).get("destinations") or []) if isinstance(snapshot, dict) else []
    dup_slots = _duplicate_slots(destinations)
    if dup_slots:
        reasons.append(f"duplicate_destination_slots:{sorted(dup_slots)}")

    existing = next((d for d in destinations if isinstance(d, dict) and _int_value(d.get("slot")) == slot_num), None)
    slot_state = classify_destination_slot(existing)
    channel = _int_value((proposed or {}).get("channel")) if isinstance(proposed, dict) else None
    if channel is None and isinstance(existing, dict):
        channel = _int_value(existing.get("channel"))

    referencing = (
        _policies_referencing_destination(snapshot, slot=slot_num, channel=channel, dest_entry=existing)
        if slot_num is not None and isinstance(snapshot, dict)
        else []
    )

    if operation == "add":
        if slot_state in {"occupied_enabled", "occupied_disabled"}:
            reasons.append(f"slot_already_occupied:{slot_state}")
    elif operation == "change":
        if slot_state in {"absent", "empty"}:
            reasons.append(f"slot_not_configured:{slot_state}")
    elif operation == "delete":
        if slot_state in {"absent", "empty"}:
            reasons.append(f"slot_already_empty:{slot_state}")
        if referencing:
            reasons.append(f"dangling_policy_references:{len(referencing)}")

    if operation in {"add", "change"}:
        if not isinstance(proposed, dict) or not proposed:
            reasons.append("missing_proposed_fields")
        else:
            unknown_keys = sorted(set(proposed.keys()) - _ALLOWED_DESTINATION_FIELDS)
            if unknown_keys:
                reasons.append(f"unknown_fields:{','.join(unknown_keys)}")

            dest_type = _text(proposed.get("type"))
            if model is not None:
                if operation == "add" and not dest_type:
                    reasons.append("missing_destination_type")
                elif dest_type and dest_type not in model["destination_types"]:
                    reasons.append(f"unknown_destination_type:{dest_type}")

                severity = proposed.get("severity")
                if severity is not None and severity not in model["severities"]:
                    reasons.append(f"unknown_severity:{severity}")

                gateway = proposed.get("gateway")
                if gateway is not None and gateway not in model["gateways"]:
                    reasons.append(f"unknown_gateway:{gateway}")

            effective_type = dest_type or (existing or {}).get("type")
            if effective_type in {"pet_trap", "snmp_v1_trap", "snmp_v2c_trap"}:
                ip_val = proposed.get("ip_address") if "ip_address" in proposed else (existing or {}).get("ip_address")
                if not _is_valid_ip(ip_val):
                    reasons.append("invalid_or_missing_ip_address")
            elif effective_type == "smtp_email":
                email_val = _text(proposed.get("email") if "email" in proposed else (existing or {}).get("email"))
                if not email_val or "@" not in email_val:
                    reasons.append("invalid_or_missing_email")

            if "enabled" in proposed and not isinstance(proposed["enabled"], bool):
                reasons.append("invalid_enabled_flag")

            if "retries" in proposed:
                r = _int_value(proposed["retries"])
                if r is None or not (0 <= r <= 7):
                    reasons.append("invalid_retries")
            if "retry_interval" in proposed:
                ri = _int_value(proposed["retry_interval"])
                if ri is None or not (0 <= ri <= 255):
                    reasons.append("invalid_retry_interval")

            if operation == "change" and proposed.get("enabled") is False and referencing:
                enabled_refs = [ref for ref in referencing if ref.get("enabled") is True]
                if enabled_refs:
                    reasons.append(f"disabling_referenced_destination:{len(enabled_refs)}")

    after_state = None
    if operation == "delete":
        after_state = {"slot": slot_num, "empty": True, "configured": False, "enabled": False}
    elif isinstance(proposed, dict):
        merged = deepcopy(existing) if isinstance(existing, dict) else {"slot": slot_num}
        merged.update(deepcopy(proposed))
        merged["empty"] = False
        merged["configured"] = True
        after_state = merged

    now_ts = _number(now)
    envelope = {
        "kind": "alert_destination_edit",
        "operation": operation,
        "target_id": _text(target_id),
        "target_revision": _text(target_revision),
        "generation": generation,
        "actor": _text(actor),
        "slot": slot_num,
        "slot_state_before": slot_state,
        "reference_count": len(referencing),
        "referencing_policies": referencing,
        "before": deepcopy(existing),
        "after": after_state,
        "snapshot_observed_at": _number(snapshot_observed_at),
        "created_at": now_ts,
        "expires_at": (now_ts + float(ttl_seconds)) if now_ts is not None else None,
    }
    return {
        "status": "reviewable" if not reasons else "denied",
        "reasons": reasons,
        "envelope": envelope,
        "confirmation_digest": _digest(envelope),
        "delivery": "preview-only",
        "hub_monitor_notifications": "separate",
        "external_dispatch": False,
    }


def preview_policy_edit(
    *,
    target_id: str,
    target_revision: str,
    generation: str,
    actor: str,
    snapshot: dict[str, Any],
    snapshot_observed_at: float | None,
    operation: str,
    slot: int,
    proposed: dict[str, Any] | None = None,
    now: float,
    ttl_seconds: float = DEFAULT_PLAN_TTL_SECONDS,
    max_snapshot_age_seconds: float = DEFAULT_MAX_SNAPSHOT_AGE_SECONDS,
) -> dict[str, Any]:
    """Preview adding, changing, or deleting one PEF alert policy entry."""
    if _has_forbidden_secrets(proposed):
        raise ValueError("secret material is forbidden in policy preview")

    reasons, model = _check_common_envelope(
        target_id=target_id,
        target_revision=target_revision,
        generation=generation,
        actor=actor,
        snapshot=snapshot,
        snapshot_observed_at=snapshot_observed_at,
        now=now,
        max_snapshot_age_seconds=max_snapshot_age_seconds,
    )

    if operation not in VALID_OPERATIONS:
        reasons.append(f"unsupported_operation:{operation}")

    slot_num = _int_value(slot)
    if slot_num is None:
        reasons.append("invalid_slot_index")
    elif model is not None:
        lo, hi = model["policy_slots"]
        if not (lo <= slot_num <= hi):
            reasons.append(f"slot_out_of_range:{slot_num}")

    policies = list((snapshot or {}).get("policies") or []) if isinstance(snapshot, dict) else []
    destinations = list((snapshot or {}).get("destinations") or []) if isinstance(snapshot, dict) else []
    dup_policies = _duplicate_slots(policies)
    if dup_policies:
        reasons.append(f"duplicate_policy_slots:{sorted(dup_policies)}")
    dup_dests = _duplicate_slots(destinations)
    if dup_dests:
        reasons.append(f"duplicate_destination_slots:{sorted(dup_dests)}")

    existing = next((p for p in policies if isinstance(p, dict) and _int_value(p.get("slot")) == slot_num), None)

    if operation == "add" and existing is not None:
        reasons.append("policy_slot_already_exists")
    elif operation in {"change", "delete"} and existing is None:
        reasons.append("policy_slot_not_found")

    referencing_filters: list[dict[str, Any]] = []
    if existing is not None and _int_value(existing.get("policy_set")) is not None:
        referencing_filters = _filters_referencing_policy_set(snapshot, int(existing["policy_set"]))

    if operation == "delete" and existing is not None:
        pset = _int_value(existing.get("policy_set"))
        other_enabled = [
            p for p in policies
            if isinstance(p, dict)
            and _int_value(p.get("slot")) != slot_num
            and _int_value(p.get("policy_set")) == pset
            and p.get("enabled") is True
        ]
        if referencing_filters and not other_enabled:
            reasons.append(f"dangling_filter_references:{len(referencing_filters)}")

    if operation in {"add", "change"}:
        if not isinstance(proposed, dict) or not proposed:
            reasons.append("missing_proposed_fields")
        else:
            unknown_keys = sorted(set(proposed.keys()) - _ALLOWED_POLICY_FIELDS)
            if unknown_keys:
                reasons.append(f"unknown_fields:{','.join(unknown_keys)}")

            dest_slot = _int_value(
                proposed.get("destination_slot")
                if "destination_slot" in proposed
                else (existing or {}).get("destination_slot")
            )
            dest_entry = next(
                (d for d in destinations if isinstance(d, dict) and _int_value(d.get("slot")) == dest_slot),
                None,
            )
            dest_state = classify_destination_slot(dest_entry)
            if dest_slot is None or dest_state in {"absent", "empty"}:
                reasons.append(f"dangling_destination_reference:{dest_slot}")
            elif dest_state == "occupied_disabled" and proposed.get("enabled", True) is True:
                reasons.append(f"destination_disabled:{dest_slot}")

            rule = proposed.get("rule") if "rule" in proposed else (existing or {}).get("rule")
            if model is not None and rule is not None and rule not in model["policy_rules"]:
                reasons.append(f"unknown_policy_rule:{rule}")

            dest_type = proposed.get("destination_type")
            if model is not None and dest_type is not None and dest_type not in model["destination_types"]:
                reasons.append(f"unknown_destination_type:{dest_type}")

            if "enabled" in proposed and not isinstance(proposed["enabled"], bool):
                reasons.append("invalid_enabled_flag")

            pset_val = _int_value(
                proposed.get("policy_set") if "policy_set" in proposed else (existing or {}).get("policy_set")
            )
            if pset_val is None or pset_val < 1:
                reasons.append("invalid_policy_set")

    after_state = None
    if operation == "delete":
        after_state = None
    elif isinstance(proposed, dict):
        merged = deepcopy(existing) if isinstance(existing, dict) else {"slot": slot_num}
        merged.update(deepcopy(proposed))
        after_state = merged

    now_ts = _number(now)
    envelope = {
        "kind": "pef_policy_edit",
        "operation": operation,
        "target_id": _text(target_id),
        "target_revision": _text(target_revision),
        "generation": generation,
        "actor": _text(actor),
        "slot": slot_num,
        "referencing_filters": referencing_filters,
        "reference_count": len(referencing_filters),
        "before": deepcopy(existing),
        "after": after_state,
        "snapshot_observed_at": _number(snapshot_observed_at),
        "created_at": now_ts,
        "expires_at": (now_ts + float(ttl_seconds)) if now_ts is not None else None,
    }
    return {
        "status": "reviewable" if not reasons else "denied",
        "reasons": reasons,
        "envelope": envelope,
        "confirmation_digest": _digest(envelope),
        "delivery": "preview-only",
        "hub_monitor_notifications": "separate",
        "external_dispatch": False,
    }


def preview_filter_edit(
    *,
    target_id: str,
    target_revision: str,
    generation: str,
    actor: str,
    snapshot: dict[str, Any],
    snapshot_observed_at: float | None,
    operation: str,
    slot: int,
    proposed: dict[str, Any] | None = None,
    now: float,
    ttl_seconds: float = DEFAULT_PLAN_TTL_SECONDS,
    max_snapshot_age_seconds: float = DEFAULT_MAX_SNAPSHOT_AGE_SECONDS,
) -> dict[str, Any]:
    """Preview adding, changing, or deleting one PEF event filter entry.

    Power-changing / disruptive actions (`power_off`, `reset`, `power_cycle`,
    `diagnostic_interrupt`) and `oem_defined` / unknown flags are always denied.
    """
    if _has_forbidden_secrets(proposed):
        raise ValueError("secret material is forbidden in filter preview")

    reasons, model = _check_common_envelope(
        target_id=target_id,
        target_revision=target_revision,
        generation=generation,
        actor=actor,
        snapshot=snapshot,
        snapshot_observed_at=snapshot_observed_at,
        now=now,
        max_snapshot_age_seconds=max_snapshot_age_seconds,
    )

    if operation not in VALID_OPERATIONS:
        reasons.append(f"unsupported_operation:{operation}")

    slot_num = _int_value(slot)
    if slot_num is None:
        reasons.append("invalid_slot_index")
    elif model is not None:
        lo, hi = model["filter_slots"]
        if not (lo <= slot_num <= hi):
            reasons.append(f"slot_out_of_range:{slot_num}")

    filters = list((snapshot or {}).get("filters") or []) if isinstance(snapshot, dict) else []
    policies = list((snapshot or {}).get("policies") or []) if isinstance(snapshot, dict) else []
    dup_filters = _duplicate_slots(filters)
    if dup_filters:
        reasons.append(f"duplicate_filter_slots:{sorted(dup_filters)}")

    existing = next((f for f in filters if isinstance(f, dict) and _int_value(f.get("slot")) == slot_num), None)
    if operation == "add" and existing is not None:
        reasons.append("filter_slot_already_exists")
    elif operation in {"change", "delete"} and existing is None:
        reasons.append("filter_slot_not_found")

    if operation in {"add", "change"}:
        if not isinstance(proposed, dict) or not proposed:
            reasons.append("missing_proposed_fields")
        else:
            unknown_keys = sorted(set(proposed.keys()) - _ALLOWED_FILTER_FIELDS)
            if unknown_keys:
                reasons.append(f"unknown_fields:{','.join(unknown_keys)}")

            actions = proposed.get("actions")
            if not isinstance(actions, list) or not actions:
                reasons.append("missing_filter_actions")
            else:
                for act in actions:
                    name = _text(act)
                    if not name:
                        reasons.append("unknown_action_flag:empty")
                        continue
                    lowered = name.lower()
                    if lowered in DESTRUCTIVE_ACTIONS:
                        reasons.append(f"disruptive_action_disabled:{lowered}")
                    elif lowered == "oem_defined":
                        reasons.append("unsupported_oem_action")
                    elif lowered not in ALLOWED_FILTER_ACTIONS:
                        reasons.append(f"unknown_action_flag:{lowered}")

            severity = proposed.get("event_severity")
            if model is not None and severity is not None and severity not in model["severities"]:
                reasons.append(f"unknown_severity:{severity}")

            if "enabled" in proposed and not isinstance(proposed["enabled"], bool):
                reasons.append("invalid_enabled_flag")

            pset = _int_value(proposed.get("policy_set"))
            if pset is None or pset < 1:
                reasons.append("missing_or_invalid_policy_set")
            else:
                enabled_policies = [
                    p for p in policies
                    if isinstance(p, dict)
                    and _int_value(p.get("policy_set")) == pset
                    and p.get("enabled") is True
                ]
                if not enabled_policies:
                    reasons.append(f"dangling_policy_set_reference:{pset}")

    after_state = None
    if operation == "delete":
        after_state = None
    elif isinstance(proposed, dict):
        merged = deepcopy(existing) if isinstance(existing, dict) else {"slot": slot_num}
        merged.update(deepcopy(proposed))
        after_state = merged

    now_ts = _number(now)
    envelope = {
        "kind": "pef_filter_edit",
        "operation": operation,
        "target_id": _text(target_id),
        "target_revision": _text(target_revision),
        "generation": generation,
        "actor": _text(actor),
        "slot": slot_num,
        "before": deepcopy(existing),
        "after": after_state,
        "disruptive_actions_disabled": True,
        "snapshot_observed_at": _number(snapshot_observed_at),
        "created_at": now_ts,
        "expires_at": (now_ts + float(ttl_seconds)) if now_ts is not None else None,
    }
    return {
        "status": "reviewable" if not reasons else "denied",
        "reasons": reasons,
        "envelope": envelope,
        "confirmation_digest": _digest(envelope),
        "delivery": "preview-only",
        "hub_monitor_notifications": "separate",
        "external_dispatch": False,
    }


def validate_preview_approval(
    preview: dict[str, Any],
    *,
    approver: str,
    confirmation_digest: str,
    now: float,
    used_digests: set[str] | None = None,
) -> dict[str, Any]:
    """Validate an operator approval against a reviewable preview (still no dispatch)."""
    reasons: list[str] = []
    if not isinstance(preview, dict) or preview.get("status") != "reviewable":
        reasons.append("preview_not_reviewable")
    envelope = (preview or {}).get("envelope") if isinstance(preview, dict) else None
    if not isinstance(envelope, dict):
        reasons.append("missing_envelope")
    else:
        expected = _digest(envelope)
        if preview.get("confirmation_digest") != expected:
            reasons.append("preview_tampered")
        if confirmation_digest != expected:
            reasons.append("confirmation_digest_mismatch")
        if used_digests is not None and confirmation_digest in used_digests:
            reasons.append("replayed_approval")
        if _text(approver) != envelope.get("actor"):
            reasons.append("wrong_principal")
        now_ts = _number(now)
        expires_at = _number(envelope.get("expires_at"))
        created_at = _number(envelope.get("created_at"))
        if now_ts is None or expires_at is None or created_at is None:
            reasons.append("invalid_timestamp")
        elif now_ts < created_at:
            reasons.append("approval_before_preview")
        elif now_ts > expires_at:
            reasons.append("approval_expired")

    approved = not reasons
    if approved and used_digests is not None:
        used_digests.add(confirmation_digest)
    return {
        "approved": approved,
        "status": "approved_preview_only" if approved else "denied",
        "reasons": reasons,
        "external_dispatch": False,
    }
