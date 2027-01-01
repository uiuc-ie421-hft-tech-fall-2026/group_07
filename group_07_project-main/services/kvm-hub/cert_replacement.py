"""Offline BMC TLS certificate replacement model (ADM04).

Separates local certificate/key validation from reviewed activation intent and
independent post-restart identity verification. Reuses the PAR07 public
certificate metadata view (`services/kvm-mcp/certificate_metadata.py`) and
keeps all private key bytes, passphrases, and raw encoded material transient
and outside every serialized preview, log, and state record.

No live upload, BMC restart, or transport dispatch exists in this module.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
from pathlib import Path
import sys
from typing import Any

_MCP_DIR = str(Path(__file__).resolve().parents[1] / "kvm-mcp")
if _MCP_DIR not in sys.path:
    sys.path.insert(0, _MCP_DIR)

import certificate_metadata  # noqa: E402

try:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, ed25519, ed448, rsa
except ImportError:  # reported explicitly rather than failing import
    x509 = None
    hashes = None
    serialization = None
    ec = None
    ed25519 = None
    ed448 = None
    rsa = None


OPERATION = "bmc_certificate_replacement"

# Ordered rotation lifecycle states (no live transport).
STATES = (
    "validated",
    "planned",
    "approved",
    "activating",
    "interrupted",
    "awaiting_verification",
    "verified",
    "verification_mismatch",
    "recovery_required",
    "aborted",
)

DEFAULT_MAX_DEVICE_AGE_SECONDS = 300.0
DEFAULT_PLAN_TTL_SECONDS = 900.0
DEFAULT_MIN_REMAINING_SECONDS = 86400.0  # 24h minimum remaining validity

_SECRET_KEY_NAMES = frozenset({
    "private_key",
    "private_key_pem",
    "private_key_der",
    "key_pem",
    "key_der",
    "key_bytes",
    "passphrase",
    "password",
    "secret",
    "raw_cert",
    "cert_pem",
    "cert_der",
})

_SECRET_MARKERS = (
    "PRIVATE KEY-----",
    "BEGIN CERTIFICATE-----",
    "ENCRYPTED PRIVATE KEY",
    "RSA PRIVATE KEY",
    "EC PRIVATE KEY",
    "OPENSSH PRIVATE KEY",
)


def _canonical_json(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def _sha256_digest(payload: Any) -> str:
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _number(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _parse_iso_utc(text: str | None) -> datetime | None:
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        dt = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(timezone.utc)


def contains_secret_material(value: Any) -> bool:
    """Return True if any nested key or string looks like secret or raw PEM material."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        return True
    if isinstance(value, str):
        return any(marker in value for marker in _SECRET_MARKERS)
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str) and key.lower() in _SECRET_KEY_NAMES:
                return True
            if contains_secret_material(item):
                return True
        return False
    if isinstance(value, (list, tuple, set)):
        return any(contains_secret_material(item) for item in value)
    return False


def assert_secret_free(payload: Any, *, context: str = "serialized output") -> None:
    """Raise ValueError if any secret key, raw bytes, or PEM block leaked into payload."""
    if contains_secret_material(payload):
        raise ValueError(f"secret or raw cryptographic material detected in {context}")


def _load_x509_cert(cert_data: bytes | str):
    if x509 is None:
        raise RuntimeError("cryptography_unavailable")
    if isinstance(cert_data, str):
        raw = cert_data.encode("utf-8")
    elif isinstance(cert_data, (bytes, bytearray, memoryview)):
        raw = bytes(cert_data)
    else:
        raise ValueError("unsupported_certificate_type")
    if b"PRIVATE KEY-----" in raw:
        raise ValueError("certificate_contains_private_key")
    stripped = raw.strip()
    if stripped.startswith(b"-----BEGIN"):
        if not stripped.startswith(b"-----BEGIN CERTIFICATE-----"):
            raise ValueError("unsupported_certificate_format")
        if raw.count(b"-----BEGIN CERTIFICATE-----") != 1 or raw.count(b"-----END CERTIFICATE-----") != 1:
            raise ValueError("multiple_or_incomplete_pem_certificates")
        return x509.load_pem_x509_certificate(raw)
    return x509.load_der_x509_certificate(raw)


def _load_private_key(key_data: bytes | str, passphrase: bytes | str | None = None):
    if serialization is None:
        raise RuntimeError("cryptography_unavailable")
    if isinstance(key_data, str):
        raw = key_data.encode("utf-8")
    elif isinstance(key_data, (bytes, bytearray, memoryview)):
        raw = bytes(key_data)
    else:
        raise ValueError("unsupported_key_type")
    pwd: bytes | None = None
    if passphrase is not None:
        if isinstance(passphrase, str):
            pwd = passphrase.encode("utf-8")
        elif isinstance(passphrase, (bytes, bytearray, memoryview)):
            pwd = bytes(passphrase)
        else:
            raise ValueError("unsupported_passphrase_type")
    stripped = raw.strip()
    if stripped.startswith(b"-----BEGIN"):
        return serialization.load_pem_private_key(raw, password=pwd)
    return serialization.load_der_private_key(raw, password=pwd)


def _public_key_bytes(public_key) -> bytes:
    return public_key.public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )


def _key_algorithm_summary(public_key) -> dict[str, Any]:
    if rsa is not None and isinstance(public_key, rsa.RSAPublicKey):
        return {"algorithm": "rsa", "key_size": public_key.key_size}
    if ec is not None and isinstance(public_key, ec.EllipticCurvePublicKey):
        return {"algorithm": "ec", "curve": public_key.curve.name, "key_size": public_key.key_size}
    if ed25519 is not None and isinstance(public_key, ed25519.Ed25519PublicKey):
        return {"algorithm": "ed25519", "key_size": 256}
    if ed448 is not None and isinstance(public_key, ed448.Ed448PublicKey):
        return {"algorithm": "ed448", "key_size": 448}
    return {"algorithm": "unknown", "key_size": None}


def _dns_matches(pattern: str, hostname: str) -> bool:
    pat = pattern.strip().lower().rstrip(".")
    host = hostname.strip().lower().rstrip(".")
    if not pat or not host:
        return False
    if pat == host:
        return True
    if pat.startswith("*.") and pat.count("*") == 1:
        suffix = pat[1:]  # ".example.invalid"
        if host.endswith(suffix):
            prefix = host[:-len(suffix)]
            return bool(prefix) and "." not in prefix
    return False


def _matches_identity(metadata: dict[str, Any], expected_identities: list[str]) -> tuple[bool, list[str]]:
    """Check every required hostname or IP against SANs (or CN fallback when no SANs)."""
    identity = metadata.get("identity") or {}
    sans = identity.get("subject_alt_names") or []
    dns_sans = [entry["value"] for entry in sans if entry.get("type") == "dns" and entry.get("value")]
    ip_sans = []
    for entry in sans:
        if entry.get("type") == "ip" and entry.get("value"):
            try:
                ip_sans.append(ipaddress.ip_address(entry["value"]))
            except ValueError:
                pass
    cn = (identity.get("subject") or {}).get("common_name")

    missing = []
    for raw_target in expected_identities:
        target = _text(raw_target)
        if not target:
            missing.append(str(raw_target))
            continue
        is_ip = False
        target_ip = None
        try:
            target_ip = ipaddress.ip_address(target)
            is_ip = True
        except ValueError:
            pass

        if is_ip:
            matched = target_ip in ip_sans
        elif dns_sans:
            matched = any(_dns_matches(pat, target) for pat in dns_sans)
        elif cn:
            matched = _dns_matches(cn, target)
        else:
            matched = False

        if not matched:
            missing.append(target)
    return len(missing) == 0, missing


def validate_certificate_pair(
    cert_data: bytes | str,
    key_data: bytes | str,
    *,
    expected_identities: list[str] | tuple[str, ...],
    observed_at: float | None,
    passphrase: bytes | str | None = None,
    min_remaining_seconds: float = DEFAULT_MIN_REMAINING_SECONDS,
    max_validity_days: int | None = 825,
) -> dict[str, Any]:
    """Locally validate a certificate and matching private key without retaining secrets.

    Private key bytes, passphrases, and raw certificate bytes are consumed only
    inside this call. The returned report contains only public PAR07 metadata,
    key-algorithm summary, and structured rejection reasons.
    """
    reasons: list[str] = []
    if x509 is None or serialization is None:
        return {
            "valid": False,
            "status": "unsupported",
            "reasons": ["cryptography_unavailable"],
            "certificate": None,
            "key_summary": None,
            "expected_identities": list(expected_identities or ()),
            "observed_at": observed_at,
        }

    expected = [item.strip() for item in (expected_identities or ()) if isinstance(item, str) and item.strip()]
    if not expected:
        reasons.append("missing_expected_identity")

    cert_obj = None
    metadata = None
    try:
        cert_obj = _load_x509_cert(cert_data)
        metadata = certificate_metadata.inspect_certificate(cert_data, observed_at)
    except Exception as exc:
        code = str(exc) if str(exc) in {
            "unsupported_certificate_type",
            "certificate_contains_private_key",
            "unsupported_certificate_format",
            "multiple_or_incomplete_pem_certificates",
        } else "malformed_certificate"
        reasons.append(code)

    key_obj = None
    key_summary = None
    try:
        key_obj = _load_private_key(key_data, passphrase=passphrase)
        key_summary = _key_algorithm_summary(key_obj.public_key())
    except Exception:
        reasons.append("malformed_or_locked_private_key")

    if cert_obj is not None and key_obj is not None:
        try:
            if _public_key_bytes(cert_obj.public_key()) != _public_key_bytes(key_obj.public_key()):
                reasons.append("certificate_key_mismatch")
        except Exception:
            reasons.append("certificate_key_mismatch")

    if metadata is not None:
        validity = metadata.get("validity") or {}
        val_status = validity.get("status")
        if val_status == "unknown_time":
            reasons.append("unknown_observation_time")
        elif val_status == "not_yet_valid":
            reasons.append("certificate_not_yet_valid")
        elif val_status == "expired":
            reasons.append("certificate_expired")
        elif val_status != "current":
            reasons.append("invalid_validity_status")

        not_before = _parse_iso_utc(validity.get("not_before"))
        not_after = _parse_iso_utc(validity.get("not_after"))
        if not_before is not None and not_after is not None:
            if not_after <= not_before:
                reasons.append("inverted_validity_window")
            elif max_validity_days is not None:
                lifetime_days = (not_after - not_before).total_seconds() / 86400.0
                if lifetime_days > max_validity_days:
                    reasons.append("validity_window_too_long")
            if observed_at is not None and val_status == "current":
                remaining = not_after.timestamp() - float(observed_at)
                if remaining < float(min_remaining_seconds):
                    reasons.append("insufficient_remaining_validity")

        if expected:
            matched, missing = _matches_identity(metadata, expected)
            if not matched:
                reasons.append(f"identity_mismatch:{','.join(missing)}")

    # Drop references to live key/cert objects before returning.
    del cert_obj, key_obj

    valid = len(reasons) == 0 and metadata is not None
    report = {
        "valid": valid,
        "status": "validated" if valid else "rejected",
        "reasons": reasons,
        "certificate": deepcopy(metadata) if metadata is not None else None,
        "key_summary": key_summary,
        "expected_identities": expected,
        "observed_at": observed_at,
    }
    assert_secret_free(report, context="validation_report")
    return report


def plan_activation(
    *,
    target_id: str,
    target_revision: str,
    actor: str,
    validation_report: dict[str, Any],
    current_certificate: dict[str, Any] | None,
    device_observed_at: float | None,
    recovery_owner: str | None,
    recovery_path: str | None,
    now: float,
    max_device_age_seconds: float = DEFAULT_MAX_DEVICE_AGE_SECONDS,
    ttl_seconds: float = DEFAULT_PLAN_TTL_SECONDS,
    allow_same_fingerprint: bool = False,
) -> dict[str, Any]:
    """Build a reviewed activation intent envelope separate from validation and transport.

    Returns a secret-free plan with status `reviewable` or `denied`.
    """
    reasons: list[str] = []

    if contains_secret_material(validation_report) or contains_secret_material(current_certificate):
        raise ValueError("secret material must never enter plan_activation")

    clean_target = _text(target_id)
    clean_revision = _text(target_revision)
    clean_actor = _text(actor)
    clean_owner = _text(recovery_owner)
    clean_path = _text(recovery_path)
    now_ts = _number(now)
    dev_ts = _number(device_observed_at)

    if not clean_target:
        reasons.append("missing_target_id")
    if not clean_revision:
        reasons.append("missing_target_revision")
    if not clean_actor:
        reasons.append("missing_actor")
    if not clean_owner:
        reasons.append("missing_recovery_owner")
    if not clean_path:
        reasons.append("missing_recovery_path")
    if now_ts is None:
        reasons.append("missing_current_time")

    if not isinstance(validation_report, dict) or not validation_report.get("valid"):
        reasons.append("validation_not_passed")

    if dev_ts is None or now_ts is None:
        reasons.append("stale_or_unobserved_device")
    else:
        age = now_ts - dev_ts
        if age < 0:
            reasons.append("device_observation_in_future")
        elif age > float(max_device_age_seconds):
            reasons.append("stale_device_observation")

    proposed_cert = (validation_report or {}).get("certificate") if isinstance(validation_report, dict) else None
    proposed_fp = (proposed_cert or {}).get("fingerprint_sha256") if isinstance(proposed_cert, dict) else None
    current_fp = (current_certificate or {}).get("fingerprint_sha256") if isinstance(current_certificate, dict) else None

    if not current_fp:
        reasons.append("missing_current_certificate_fingerprint")
    if not proposed_fp:
        reasons.append("missing_proposed_certificate_fingerprint")
    if current_fp and proposed_fp and current_fp == proposed_fp and not allow_same_fingerprint:
        reasons.append("certificate_already_active")

    expires_at = (now_ts + float(ttl_seconds)) if now_ts is not None else None
    status = "reviewable" if not reasons else "denied"

    core_envelope = {
        "operation": OPERATION,
        "target_id": clean_target,
        "target_revision": clean_revision,
        "actor": clean_actor,
        "before": deepcopy(current_certificate) if isinstance(current_certificate, dict) else None,
        "after": deepcopy(proposed_cert) if isinstance(proposed_cert, dict) else None,
        "expected_identities": list((validation_report or {}).get("expected_identities") or []),
        "recovery": {
            "owner": clean_owner,
            "path": clean_path,
        },
        "device_observed_at": dev_ts,
        "created_at": now_ts,
        "expires_at": expires_at,
    }
    confirmation_digest = _sha256_digest(core_envelope)

    plan = {
        "status": status,
        "state": "planned" if status == "reviewable" else "aborted",
        "reasons": reasons,
        "envelope": core_envelope,
        "confirmation_digest": confirmation_digest,
        "execution_transport": None,
        "warnings": [
            "BMC HTTPS service restart will interrupt active web/Redfish sessions.",
            "Do not record success until independent post-restart metadata readback confirms the new fingerprint.",
        ],
    }
    assert_secret_free(plan, context="activation_plan")
    return plan


def approve_activation(
    plan: dict[str, Any],
    *,
    approver: str,
    confirmation_digest: str,
    now: float,
    used_digests: set[str] | None = None,
) -> dict[str, Any]:
    """Bind an explicit operator approval to a reviewable activation plan."""
    reasons: list[str] = []
    if not isinstance(plan, dict) or plan.get("status") != "reviewable":
        reasons.append("plan_not_reviewable")
    envelope = (plan or {}).get("envelope") if isinstance(plan, dict) else None
    if not isinstance(envelope, dict):
        reasons.append("missing_envelope")
    else:
        expected_digest = _sha256_digest(envelope)
        if plan.get("confirmation_digest") != expected_digest:
            reasons.append("plan_tampered")
        if confirmation_digest != expected_digest:
            reasons.append("confirmation_digest_mismatch")
        if used_digests is not None and confirmation_digest in used_digests:
            reasons.append("replayed_approval")
        clean_approver = _text(approver)
        if not clean_approver:
            reasons.append("missing_approver")
        elif clean_approver != envelope.get("actor"):
            reasons.append("wrong_principal")
        expires_at = _number(envelope.get("expires_at"))
        created_at = _number(envelope.get("created_at"))
        now_ts = _number(now)
        if now_ts is None or expires_at is None or created_at is None:
            reasons.append("invalid_approval_timestamp")
        elif now_ts < created_at:
            reasons.append("approval_before_plan_creation")
        elif now_ts > expires_at:
            reasons.append("approval_expired")

    approved = len(reasons) == 0
    if approved and used_digests is not None:
        used_digests.add(confirmation_digest)

    record = {
        "operation": OPERATION,
        "state": "approved" if approved else "aborted",
        "approved": approved,
        "reasons": reasons,
        "confirmation_digest": confirmation_digest,
        "approver": _text(approver),
        "approved_at": _number(now) if approved else None,
        "target_id": envelope.get("target_id") if isinstance(envelope, dict) else None,
        "target_revision": envelope.get("target_revision") if isinstance(envelope, dict) else None,
        "before_fingerprint": ((envelope or {}).get("before") or {}).get("fingerprint_sha256"),
        "after_fingerprint": ((envelope or {}).get("after") or {}).get("fingerprint_sha256"),
        "expected_identities": list((envelope or {}).get("expected_identities") or []),
        "recovery": deepcopy((envelope or {}).get("recovery") or {}),
        "activation_started_at": None,
        "interruption": None,
        "verification": None,
        "history": [
            {"state": "approved" if approved else "aborted", "at": _number(now), "reasons": list(reasons)}
        ],
    }
    assert_secret_free(record, context="rotation_record")
    return record


def record_activation_started(record: dict[str, Any], *, started_at: float) -> dict[str, Any]:
    """Transition an approved rotation record into `activating`."""
    if not isinstance(record, dict) or record.get("state") != "approved":
        raise ValueError("activation can only start from an approved rotation record")
    ts = _number(started_at)
    if ts is None:
        raise ValueError("started_at must be a numeric timestamp")
    updated = deepcopy(record)
    updated["state"] = "activating"
    updated["activation_started_at"] = ts
    updated["history"].append({"state": "activating", "at": ts, "reasons": []})
    assert_secret_free(updated, context="rotation_record")
    return updated


def record_activation_interrupted(
    record: dict[str, Any],
    *,
    interrupted_at: float,
    reason: str,
) -> dict[str, Any]:
    """Record an interrupted activation without auto-retrying or recording success."""
    if not isinstance(record, dict) or record.get("state") not in {"activating", "awaiting_verification"}:
        raise ValueError("only an active rotation can be marked interrupted")
    ts = _number(interrupted_at)
    clean_reason = _text(reason)
    if ts is None or not clean_reason:
        raise ValueError("interrupted_at and non-empty reason are required")
    updated = deepcopy(record)
    updated["state"] = "interrupted"
    updated["interruption"] = {
        "at": ts,
        "reason": clean_reason,
        "auto_retry_allowed": False,
        "requires_independent_verification": True,
    }
    updated["history"].append({"state": "interrupted", "at": ts, "reasons": [clean_reason]})
    assert_secret_free(updated, context="rotation_record")
    return updated


def record_restart_completed(record: dict[str, Any], *, restarted_at: float) -> dict[str, Any]:
    """Mark BMC HTTPS restart complete; still requires independent readback before success."""
    if not isinstance(record, dict) or record.get("state") != "activating":
        raise ValueError("restart completion requires an activating rotation record")
    ts = _number(restarted_at)
    if ts is None:
        raise ValueError("restarted_at must be a numeric timestamp")
    updated = deepcopy(record)
    updated["state"] = "awaiting_verification"
    updated["restart_completed_at"] = ts
    updated["history"].append({"state": "awaiting_verification", "at": ts, "reasons": []})
    assert_secret_free(updated, context="rotation_record")
    return updated


def verify_post_restart_readback(
    record: dict[str, Any],
    *,
    observed_certificate: dict[str, Any] | None,
    observed_target_id: str | None,
    observed_at: float | None,
    verification_source: str | None,
) -> dict[str, Any]:
    """Independently verify the post-restart certificate before recording success.

    Success (`verified`) is recorded ONLY when:
    - the record is in `awaiting_verification` or `interrupted`;
    - `verification_source` is an independent non-empty readback source (not the
      upload/activation path itself);
    - `observed_at` is strictly after `activation_started_at` (and `restart_completed_at` if set);
    - `observed_target_id` matches the planned target;
    - `observed_certificate` has no secret material, matches `after_fingerprint`,
      has `validity.status == "current"`, and matches all `expected_identities`.
    """
    if not isinstance(record, dict) or record.get("state") not in {"awaiting_verification", "interrupted"}:
        raise ValueError("post-restart verification requires awaiting_verification or interrupted state")
    if contains_secret_material(observed_certificate):
        raise ValueError("secret material must never enter post-restart verification")

    reasons: list[str] = []
    source = _text(verification_source)
    obs_ts = _number(observed_at)
    started_ts = _number(record.get("activation_started_at"))
    restarted_ts = _number(record.get("restart_completed_at"))

    if not source or source.lower() in {"upload", "activation", "cached", "self"}:
        reasons.append("verification_source_not_independent")
    if obs_ts is None:
        reasons.append("missing_verification_timestamp")
    else:
        floor_ts = restarted_ts if restarted_ts is not None else started_ts
        if floor_ts is not None and obs_ts <= floor_ts:
            reasons.append("stale_readback_before_activation")

    if _text(observed_target_id) != record.get("target_id"):
        reasons.append("target_identity_mismatch")

    observed_fp = (observed_certificate or {}).get("fingerprint_sha256") if isinstance(observed_certificate, dict) else None
    expected_fp = record.get("after_fingerprint")
    previous_fp = record.get("before_fingerprint")

    if not isinstance(observed_certificate, dict) or not observed_fp:
        reasons.append("missing_observed_certificate")
    else:
        if observed_fp == previous_fp and observed_fp != expected_fp:
            reasons.append("previous_certificate_still_active")
        elif observed_fp != expected_fp:
            reasons.append("unexpected_certificate_fingerprint")

        validity_status = (observed_certificate.get("validity") or {}).get("status")
        if validity_status != "current":
            reasons.append(f"observed_validity_{validity_status or 'unknown'}")

        expected_ids = record.get("expected_identities") or []
        if expected_ids:
            matched, missing = _matches_identity(observed_certificate, expected_ids)
            if not matched:
                reasons.append(f"observed_identity_mismatch:{','.join(missing)}")

    updated = deepcopy(record)
    if not reasons:
        new_state = "verified"
    elif "missing_observed_certificate" in reasons or "target_identity_mismatch" in reasons:
        new_state = "recovery_required"
    else:
        new_state = "verification_mismatch"

    updated["state"] = new_state
    updated["verification"] = {
        "verified": new_state == "verified",
        "source": source,
        "observed_at": obs_ts,
        "observed_target_id": _text(observed_target_id),
        "observed_fingerprint": observed_fp,
        "reasons": reasons,
        "recovery_owner": (record.get("recovery") or {}).get("owner"),
        "recovery_path": (record.get("recovery") or {}).get("path"),
    }
    updated["history"].append({"state": new_state, "at": obs_ts, "reasons": list(reasons)})
    assert_secret_free(updated, context="rotation_record")
    return updated


def serialize_rotation(payload: dict[str, Any]) -> str:
    """Serialize any validation report, activation plan, or rotation record safely."""
    assert_secret_free(payload, context="serialized_rotation")
    text = json.dumps(payload, sort_keys=True, indent=2)
    assert_secret_free(text, context="serialized_rotation_text")
    return text
