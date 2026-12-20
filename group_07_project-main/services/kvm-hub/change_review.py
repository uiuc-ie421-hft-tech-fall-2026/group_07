"""Offline change-review contract validation.

This module is deliberately pure: it validates typed change-preview envelopes
and their confirmations, and that is all it does. It has no scheduler,
persistence, network, model provider or device client, and it supplies no
execution transport. A preview that validates is *reviewable* — nothing in
this module can make it run. Dispatch, when some future caller implements it,
must re-validate immediately before acting.

The contract is typed per operation. Every operation names its allowed
request fields, the access it needs, whether it writes, and how its recovery
path must read. A confirmation binds to the exact digest of the reviewed
envelope: changing any field after review, switching the actor, letting the
approval expire or replaying it all fail validation here.
"""

import hashlib
import json
import math

ACCESS_ORDER = {"read": 0, "control": 1, "full": 2}

# An actor's role is the capability it can put behind an envelope: the
# operation's required access must not exceed it.
ROLE_ACCESS = {"viewer": "read", "operator": "control", "admin": "full"}

# Typed per-operation schemas. `fields` maps each allowed requested-state key
# to a validator kind: "machine" (non-empty short string), ("int", lo, hi),
# or ("enum", (values...)). Operations not listed here have no schema and no
# preview may claim them.
OPERATIONS = {
    "identify_led": {
        "access": "control",
        "write": True,
        "fields": {"duration_seconds": ("int", 1, 15)},
        "recovery_required": True,
    },
    "set_boot_device": {
        "access": "control",
        "write": True,
        "fields": {"device": ("enum", ("pxe", "disk", "cdrom", "bios_setup")),
                   "persistent": ("enum", (True, False))},
        "recovery_required": True,
    },
    "set_fan_mode": {
        "access": "control",
        "write": True,
        "fields": {"mode": ("enum", ("auto", "full", "quiet"))},
        "recovery_required": True,
    },
    "read_sensors": {
        "access": "read",
        "write": False,
        "fields": {"sensor": "machine"},
        "recovery_required": False,
    },
}

REQUIRED_ENVELOPE_KEYS = ("operation", "actor", "target", "requested",
                          "expires_at")
MAX_EXPIRY_SECONDS = 3600


def envelope_digest(envelope):
    """Names one preview envelope's exact content: a confirmation is for this
    and nothing else. Same canonicalization as the agent's call digest."""
    text = json.dumps(envelope, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def _denied(reason):
    return {"decision": "denied", "reasons": [reason]}


def _integer_seconds(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _valid_actor(actor):
    return isinstance(actor, dict) and isinstance(actor.get("name"), str) and \
        1 <= len(actor["name"]) <= 128 and isinstance(actor.get("role"), str) and \
        actor["role"] in ("viewer", "operator", "admin")


def _valid_target(target):
    return isinstance(target, dict) and isinstance(target.get("machine"), str) and \
        1 <= len(target["machine"]) <= 128 and isinstance(target.get("revision"), str) and \
        1 <= len(target["revision"]) <= 128


def _field_valid(spec, value):
    if spec == "machine":
        return isinstance(value, str) and 1 <= len(value) <= 128
    kind = spec[0]
    if kind == "int":
        return isinstance(value, int) and not isinstance(value, bool) and spec[1] <= value <= spec[2]
    if kind == "enum":
        return any(value is member or type(value) is type(member) and value == member
                   for member in spec[1])
    return False


def validate_preview(envelope, now):
    """Validate one typed change-preview envelope offline.

    Returns decision "reviewable", "denied" or "needs-reconciliation" with
    machine-readable reasons. "reviewable" means the envelope is internally
    complete and exact enough to show an operator — it is not executable,
    here or anywhere, by virtue of this decision.
    """
    reasons = []
    reconcile = []
    if not isinstance(envelope, dict):
        return _denied("envelope_not_object")
    missing = [key for key in REQUIRED_ENVELOPE_KEYS if key not in envelope]
    if missing:
        return _denied("missing_fields:" + ",".join(sorted(missing)))
    if not isinstance(envelope["operation"], str):
        return _denied("unknown_operation")
    operation = OPERATIONS.get(envelope["operation"])
    if operation is None:
        return _denied("unknown_operation")
    if not _valid_actor(envelope["actor"]):
        return _denied("actor_invalid")
    if ACCESS_ORDER[ROLE_ACCESS[envelope["actor"]["role"]]] < \
            ACCESS_ORDER[operation["access"]]:
        reasons.append("insufficient_access")
    if not _valid_target(envelope["target"]):
        return _denied("target_invalid")
    requested = envelope["requested"]
    if not isinstance(requested, dict):
        return _denied("requested_not_object")
    unknown = sorted(key for key in requested if key not in operation["fields"])
    if unknown:
        reasons.append("unspecified_arguments:" + ",".join(unknown))
    if operation["write"] and not requested:
        reasons.append("no_change_specified")
    for key, spec in operation["fields"].items():
        if key in requested and not _field_valid(spec, requested[key]):
            reasons.append("invalid_field:" + key)
    if operation["write"]:
        recovery = envelope.get("recovery")
        if operation["recovery_required"] and (not isinstance(recovery, str) or not recovery.strip()):
            reasons.append("missing_recovery_path")
    expires = envelope["expires_at"]
    if not _integer_seconds(expires):
        reasons.append("ambiguous_timeout")
    elif expires <= now:
        reasons.append("already_expired")
    elif expires - now > MAX_EXPIRY_SECONDS:
        reasons.append("expiry_beyond_bound")
    evidence = envelope.get("evidence")
    if not isinstance(evidence, list) or not evidence or \
            any(not isinstance(item, str) or not item for item in evidence):
        reconcile.append("evidence_missing")
    current = envelope.get("current")
    if not isinstance(current, dict) or not current:
        reconcile.append("current_state_unrecorded")
    if not isinstance(envelope.get("audit"), str) or not envelope["audit"]:
        reconcile.append("audit_unrecorded")
    if reasons:
        return {"decision": "denied", "reasons": reasons}
    if reconcile:
        return {"decision": "needs-reconciliation", "reasons": reconcile}
    return {"decision": "reviewable", "reasons": [], "digest": envelope_digest(envelope)}


def validate_confirmation(confirmation, envelope, now, acknowledged=()):
    """Validate a confirmation against the exact envelope it claims.

    Even a fully valid confirmation is only *acknowledged*: this module has
    no execution transport, so nothing here is ever executable. Returns a
    decision of "acknowledged" or "non-executable" with reasons. `acknowledged`
    is an iterable of digests already consumed — a replay is non-executable.
    A confirmation that never arrives leaves the envelope's audit record
    unresolved; that is a caller-level concern this module only documents.
    """
    reasons = []
    if not isinstance(confirmation, dict):
        return {"decision": "non-executable", "reasons": ["confirmation_not_object"]}
    digest = envelope_digest(envelope) if isinstance(envelope, dict) else None
    if confirmation.get("digest") != digest:
        reasons.append("digest_mismatch")
    actor = confirmation.get("actor")
    envelope_actor = envelope.get("actor", {}) if isinstance(envelope, dict) else {}
    if not isinstance(actor, dict) or actor.get("name") != envelope_actor.get("name") or \
            actor.get("role") != envelope_actor.get("role"):
        reasons.append("actor_mismatch")
    expires = envelope.get("expires_at") if isinstance(envelope, dict) else None
    if not _integer_seconds(expires) or now >= expires:
        reasons.append("approval_expired")
    at = confirmation.get("at")
    if not _integer_seconds(at):
        reasons.append("confirmation_time_invalid")
    elif _integer_seconds(expires) and at > expires:
        reasons.append("confirmation_after_expiry")
    if digest in acknowledged:
        reasons.append("approval_replayed")
    if confirmation.get("approve") is not True:
        reasons.append("not_approved")
    if reasons:
        return {"decision": "non-executable", "reasons": sorted(set(reasons))}
    return {"decision": "acknowledged", "reasons": []}
