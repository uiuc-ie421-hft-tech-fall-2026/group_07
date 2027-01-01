"""Offline simulated reset-scope maintenance planner (ADM10).

This module is deliberately pure and disconnected from all live reset handlers
(BMC, iKVM, bridge, and host). It separates four reset scopes — ``ikvm_viewer``,
``console_bridge``, ``bmc_controller``, and ``host`` — enumerates the sessions,
remote media, and services each scope can interrupt, verifies observer and
recovery availability, and evaluates acknowledgement-loss and recovery-readback
states.

Hard invariants:
- Every plan is simulated (``simulated=True``, ``executable=False``).
- An unsupported or blocked scope NEVER substitutes or falls back to a broader
  reset scope (``substituted_scope=None``, ``fallback_allowed=False``).
- A lost or timed-out controller acknowledgement stays ``unknown`` until an
  independent observer produces a fresh, identity-matched recovery readback.
"""

from copy import deepcopy
import hashlib
import json

RESET_SCOPES = (
    "ikvm_viewer",
    "console_bridge",
    "bmc_controller",
    "host",
)

SCOPE_CATALOG = {
    "ikvm_viewer": {
        "rank": 0,
        "label": "iKVM / BMC Viewer Reset",
        "allowed_modes": ("soft",),
        "default_mode": "soft",
        "affected_services": (
            "bmc_video_sessions",
            "ikvm_hid_sessions",
            "aten_virtual_media_sessions",
        ),
        "unaffected_services": (
            "bmc_network",
            "bmc_fan_control",
            "serial_sol",
            "host_os",
            "host_power",
        ),
        "affected_session_kinds": ("ikvm_video", "bmc_vnc", "ikvm_hid"),
        "affected_media_kinds": ("aten_vmedia", "ikvm_vmedia"),
        "required_observer": "bmc_health_probe",
        "recovery_condition": "ikvm_service_responsive_and_video_handshake_ok",
    },
    "console_bridge": {
        "rank": 1,
        "label": "Hub Console Bridge Restart",
        "allowed_modes": ("restart",),
        "default_mode": "restart",
        "affected_services": (
            "hub_ws_console_viewers",
            "bridge_hid_state",
        ),
        "unaffected_services": (
            "bmc_controller",
            "bmc_virtual_media",
            "bmc_fan_control",
            "serial_sol",
            "host_os",
            "host_power",
        ),
        "affected_session_kinds": ("hub_ws_viewer", "bmc_vnc"),
        "affected_media_kinds": (),
        "required_observer": "hub_service_monitor",
        "recovery_condition": "bridge_unit_active_and_ws_ready",
    },
    "bmc_controller": {
        "rank": 2,
        "label": "BMC Controller Reset",
        "allowed_modes": ("warm", "cold"),
        "default_mode": "warm",
        "affected_services": (
            "bmc_video_sessions",
            "ikvm_hid_sessions",
            "bmc_virtual_media",
            "ipmi_redfish_polls",
            "bmc_fan_telemetry",
            "serial_sol",
            "bmc_web_sessions",
        ),
        "unaffected_services": (
            "host_os",
            "host_power",
        ),
        "affected_session_kinds": (
            "ikvm_video",
            "bmc_vnc",
            "ikvm_hid",
            "serial_sol",
            "bmc_web",
            "ipmi_session",
        ),
        "affected_media_kinds": ("aten_vmedia", "ikvm_vmedia", "redfish_vmedia", "smb_cdrom", "nbd_media"),
        "required_observer": "independent_hub_monitor",
        "recovery_condition": "bmc_reachable_identity_verified_and_fans_healthy",
    },
    "host": {
        "rank": 3,
        "label": "Host Server Reset",
        "allowed_modes": ("graceful", "hard"),
        "default_mode": "graceful",
        "affected_services": (
            "host_os",
            "host_workloads",
            "host_storage_mounts",
            "active_console_sessions",
            "virtual_media_boot_state",
        ),
        "unaffected_services": (
            "bmc_controller",
            "bmc_network",
            "hub_service_monitor",
        ),
        "affected_session_kinds": (
            "ikvm_video",
            "bmc_vnc",
            "hub_ws_viewer",
            "serial_sol",
            "host_ssh",
        ),
        "affected_media_kinds": (
            "aten_vmedia",
            "ikvm_vmedia",
            "redfish_vmedia",
            "smb_cdrom",
            "nbd_media",
            "iscsi_lun",
        ),
        "required_observer": "bmc_power_and_post_probe",
        "recovery_condition": "host_power_on_and_post_or_os_heartbeat_confirmed",
    },
}

ACK_LOST_STATES = ("ack_timeout", "ack_lost", "connection_dropped")


def describe_reset_scopes():
    """Return a deep copy of the reset scope catalog."""
    return deepcopy(SCOPE_CATALOG)


def _plan_digest(payload):
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


def _non_empty_str(value):
    return isinstance(value, str) and bool(value.strip())


def _normalize_sessions(raw_sessions, affected_kinds):
    if not isinstance(raw_sessions, (list, tuple)):
        return []
    affected = []
    for item in raw_sessions:
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        if kind in affected_kinds:
            affected.append({
                "session_id": str(item.get("session_id") or "unknown"),
                "kind": kind,
                "user": str(item.get("user") or "unknown"),
                "active": bool(item.get("active", True)),
            })
    return affected


def _normalize_media(raw_media, affected_kinds):
    if not isinstance(raw_media, (list, tuple)):
        return []
    affected = []
    for item in raw_media:
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        if kind in affected_kinds and item.get("mounted", True):
            affected.append({
                "media_id": str(item.get("media_id") or "unknown"),
                "kind": kind,
                "source": str(item.get("source") or "unknown"),
                "read_only": bool(item.get("read_only", True)),
            })
    return affected


def _base_plan(target_id, scope, mode):
    return {
        "simulated": True,
        "executable": False,
        "target_id": target_id,
        "requested_scope": scope,
        "reset_mode": mode,
        "substituted_scope": None,
        "fallback_allowed": False,
        "status": "blocked",
        "reasons": [],
        "affected_services": [],
        "unaffected_services": [],
        "affected_sessions": [],
        "affected_media": [],
        "interrupts_busy_console": False,
        "interrupts_active_media": False,
        "required_observer": {
            "name": None,
            "available": False,
            "reason": None,
        },
        "recovery": {
            "available": False,
            "condition": None,
            "path": None,
        },
    }


def plan_reset_maintenance(request, target_state):
    """Build a pure simulated reset maintenance plan for one target and scope.

    Inputs are never mutated. No reset handler is invoked or returned.
    """
    if not isinstance(request, dict) or not isinstance(target_state, dict):
        plan = _base_plan(None, None, None)
        plan["status"] = "blocked"
        plan["reasons"] = ["invalid_input"]
        plan["plan_digest"] = _plan_digest(plan)
        return plan

    target_id = request.get("target_id")
    scope = request.get("scope")
    if not _non_empty_str(target_id):
        plan = _base_plan(None, scope, request.get("mode"))
        plan["status"] = "blocked"
        plan["reasons"] = ["missing_target_id"]
        plan["plan_digest"] = _plan_digest(plan)
        return plan

    if scope not in SCOPE_CATALOG:
        plan = _base_plan(target_id, scope, request.get("mode"))
        plan["status"] = "unavailable"
        plan["reasons"] = ["unknown_reset_scope"]
        plan["plan_digest"] = _plan_digest(plan)
        return plan

    spec = SCOPE_CATALOG[scope]
    mode = request.get("mode") or spec["default_mode"]
    plan = _base_plan(target_id, scope, mode)
    plan["affected_services"] = list(spec["affected_services"])
    plan["unaffected_services"] = list(spec["unaffected_services"])
    plan["recovery"]["condition"] = spec["recovery_condition"]
    observer_name = spec["required_observer"]
    plan["required_observer"]["name"] = observer_name

    if mode not in spec["allowed_modes"]:
        plan["status"] = "unavailable"
        plan["reasons"].append("unsupported_reset_mode")
        plan["plan_digest"] = _plan_digest(plan)
        return plan

    # Check board/firmware support for this exact scope (never escalate).
    supported_scopes = target_state.get("supported_scopes")
    if not isinstance(supported_scopes, dict):
        plan["status"] = "unavailable"
        plan["reasons"].append("unknown_target_capabilities")
        plan["plan_digest"] = _plan_digest(plan)
        return plan

    scope_cap = supported_scopes.get(scope)
    scope_supported = False
    if isinstance(scope_cap, bool):
        scope_supported = scope_cap
    elif isinstance(scope_cap, dict):
        modes = scope_cap.get("modes")
        if scope_cap.get("supported") is True:
            scope_supported = modes is None or mode in modes

    if not scope_supported:
        plan["status"] = "unavailable"
        plan["reasons"].append("unsupported_subsystem_reset")
        plan["plan_digest"] = _plan_digest(plan)
        return plan

    # Enumerate affected sessions and active remote media for this scope.
    affected_sessions = _normalize_sessions(
        target_state.get("active_sessions"), spec["affected_session_kinds"]
    )
    affected_media = _normalize_media(
        target_state.get("active_media"), spec["affected_media_kinds"]
    )
    plan["affected_sessions"] = affected_sessions
    plan["affected_media"] = affected_media
    plan["interrupts_busy_console"] = any(s["active"] for s in affected_sessions)
    plan["interrupts_active_media"] = len(affected_media) > 0

    # Verify required observer availability.
    observers = target_state.get("observers") if isinstance(target_state.get("observers"), dict) else {}
    obs_state = observers.get(observer_name)
    obs_available = isinstance(obs_state, dict) and obs_state.get("available") is True and obs_state.get("healthy") is True
    plan["required_observer"]["available"] = obs_available
    if not obs_available:
        plan["required_observer"]["reason"] = (
            obs_state.get("reason") if isinstance(obs_state, dict) and _non_empty_str(obs_state.get("reason"))
            else "observer_not_healthy"
        )

    # Verify explicit recovery path availability.
    recovery_map = target_state.get("recovery_paths") if isinstance(target_state.get("recovery_paths"), dict) else {}
    rec_info = recovery_map.get(scope)
    rec_available = (
        isinstance(rec_info, dict)
        and rec_info.get("available") is True
        and _non_empty_str(rec_info.get("path"))
    )
    plan["recovery"]["available"] = rec_available
    plan["recovery"]["path"] = rec_info.get("path") if rec_available else None

    blocked_reasons = []
    attention_reasons = []

    if not obs_available:
        blocked_reasons.append("observer_unavailable")
    if not rec_available:
        blocked_reasons.append("recovery_unavailable")

    allow_sessions = bool(request.get("acknowledge_session_interruption", False))
    allow_media = bool(request.get("acknowledge_media_interruption", False))

    if plan["interrupts_busy_console"]:
        if not allow_sessions:
            blocked_reasons.append("busy_console_sessions")
        else:
            attention_reasons.append("busy_console_sessions_acknowledged")

    if plan["interrupts_active_media"]:
        if not allow_media:
            blocked_reasons.append("active_remote_media")
        else:
            attention_reasons.append("active_remote_media_acknowledged")

    if blocked_reasons:
        plan["status"] = "blocked"
        plan["reasons"] = blocked_reasons + attention_reasons
    elif attention_reasons:
        plan["status"] = "requires_attention"
        plan["reasons"] = attention_reasons
    else:
        plan["status"] = "planned"
        plan["reasons"] = []

    plan["plan_digest"] = _plan_digest(plan)
    return plan


def evaluate_reset_outcome(plan, transport_event, readback=None):
    """Evaluate a simulated transport acknowledgement and optional observer readback.

    Never triggers automatic fallback or escalation to a broader reset scope.
    """
    if not isinstance(plan, dict) or plan.get("simulated") is not True:
        return {
            "outcome": "not_run",
            "escalate_to": None,
            "fallback_triggered": False,
            "requires_readback": False,
            "reasons": ["invalid_plan"],
        }

    if plan.get("status") in ("unavailable", "blocked"):
        return {
            "outcome": "not_run",
            "escalate_to": None,
            "fallback_triggered": False,
            "requires_readback": False,
            "reasons": ["plan_not_actionable"],
        }

    if not isinstance(transport_event, dict):
        return {
            "outcome": "unknown",
            "escalate_to": None,
            "fallback_triggered": False,
            "requires_readback": True,
            "reasons": ["missing_transport_event"],
        }

    tx_state = transport_event.get("state")
    if tx_state in ACK_LOST_STATES and readback is None:
        return {
            "outcome": "unknown",
            "escalate_to": None,
            "fallback_triggered": False,
            "requires_readback": True,
            "reasons": ["acknowledgement_lost_or_timed_out"],
        }

    if tx_state not in ("acknowledged", *ACK_LOST_STATES):
        return {
            "outcome": "unknown",
            "escalate_to": None,
            "fallback_triggered": False,
            "requires_readback": True,
            "reasons": ["unrecognized_transport_state"],
        }

    if readback is None:
        return {
            "outcome": "pending_readback",
            "escalate_to": None,
            "fallback_triggered": False,
            "requires_readback": True,
            "reasons": ["awaiting_recovery_readback"],
        }

    if not isinstance(readback, dict):
        return {
            "outcome": "unknown",
            "escalate_to": None,
            "fallback_triggered": False,
            "requires_readback": True,
            "reasons": ["invalid_readback"],
        }

    expected_observer = (plan.get("required_observer") or {}).get("name")
    reasons = []
    if readback.get("observer") != expected_observer:
        reasons.append("observer_mismatch")
    if readback.get("observer_available") is not True:
        reasons.append("observer_unavailable_during_readback")
    if readback.get("target_id") != plan.get("target_id"):
        reasons.append("target_identity_mismatch")
    if readback.get("stale") is True:
        reasons.append("stale_readback")

    if reasons:
        return {
            "outcome": "unknown",
            "escalate_to": None,
            "fallback_triggered": False,
            "requires_readback": True,
            "reasons": reasons,
        }

    expected_condition = (plan.get("recovery") or {}).get("condition")
    if readback.get("condition") != expected_condition:
        return {
            "outcome": "unknown",
            "escalate_to": None,
            "fallback_triggered": False,
            "requires_readback": True,
            "reasons": ["recovery_condition_mismatch"],
        }

    if readback.get("condition_met") is True and readback.get("healthy") is True:
        return {
            "outcome": "recovered",
            "escalate_to": None,
            "fallback_triggered": False,
            "requires_readback": False,
            "reasons": ["recovery_readback_confirmed"],
        }

    return {
        "outcome": "degraded",
        "escalate_to": None,
        "fallback_triggered": False,
        "requires_readback": True,
        "reasons": ["recovery_condition_not_met"],
    }
