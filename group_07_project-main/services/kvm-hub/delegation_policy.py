"""Pure delegation-policy evaluator.

The function in this module only returns one bounded proposed step or a
machine-readable review reason. It has no scheduler, persistence, network,
model provider or device client; callers must re-evaluate immediately before
any dispatch.
"""

import math

ACCESS_ORDER = {"read": 0, "control": 1, "full": 2}
ROLE_ACCESS = {"viewer": "read", "operator": "control", "admin": "full"}
TRIGGERS = {"chat", "schedule", "monitor"}

TASKS = {
    "read_sensors": {
        "access": "read", "write": False, "data": "local",
        "cost": {"tool_calls": 1, "model_turns": 1, "changes": 0, "elapsed_seconds": 30},
        "defaults": {},
        "allowed_args": {"sensor"},
    },
    "collect_inventory": {
        "access": "read", "write": False, "data": "local",
        "cost": {"tool_calls": 2, "model_turns": 1, "changes": 0, "elapsed_seconds": 60},
        "defaults": {},
        "allowed_args": set(),
    },
    "identify_led": {
        "access": "control", "write": True, "data": "local",
        "cost": {"tool_calls": 2, "model_turns": 1, "changes": 1, "elapsed_seconds": 30},
        "defaults": {"duration_seconds": 15},
        "allowed_args": {"duration_seconds"},
    },
}


def _review(reason, **details):
    result = {"decision": "review", "reason": reason, "write": False}
    if details:
        result["details"] = details
    return result


def _access_level(value):
    return ACCESS_ORDER.get(value)


def _at_most(access, ceiling):
    return _access_level(access) is not None and _access_level(ceiling) is not None and \
        _access_level(access) <= _access_level(ceiling)


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _integer(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _canonical_args(task_type, arguments):
    spec = TASKS[task_type]
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict) or any(key not in spec["allowed_args"] for key in arguments):
        return None
    result = dict(spec["defaults"])
    result.update(arguments)
    if task_type == "read_sensors" and "sensor" in result:
        if not isinstance(result["sensor"], str) or not 1 <= len(result["sensor"]) <= 128:
            return None
    if task_type == "identify_led":
        duration = result.get("duration_seconds")
        if not isinstance(duration, int) or isinstance(duration, bool) or not 1 <= duration <= 15:
            return None
    return {key: result[key] for key in sorted(result)}


def _ceiling(actor, ceilings):
    if not isinstance(actor, dict) or not isinstance(ceilings, dict):
        return None
    role_ceiling = ROLE_ACCESS.get(actor.get("role"))
    supplied = [role_ceiling, actor.get("effective_access"),
                ceilings.get("agent_access"), ceilings.get("mcp"), ceilings.get("target")]
    if any(_access_level(value) is None for value in supplied):
        return None
    return min(supplied, key=lambda value: _access_level(value))


def evaluate_delegation(grant, task, context):
    """Evaluate one requested typed task without side effects.

    `grant` and `context` are plain dictionaries. Time and revisions are supplied
    by the caller so tests and replays are deterministic. A broad grant can only
    narrow to the actor's current effective permissions, never widen them.
    """
    if not isinstance(grant, dict) or not grant:
        return _review("missing_grant")
    if not isinstance(task, dict) or not isinstance(context, dict):
        return _review("invalid_request")

    required = ("id", "owner", "target", "grant_revision", "trigger", "expires_at",
                "access", "tasks", "data_consent", "limits")
    if any(key not in grant for key in required):
        return _review("invalid_grant")
    target = grant.get("target")
    if not isinstance(target, dict) or not isinstance(target.get("uuid"), str) or not target.get("uuid") \
            or not _integer(target.get("revision")):
        return _review("invalid_grant")
    if (grant.get("trigger") not in TRIGGERS or not _number(grant.get("expires_at"))
            or not _integer(grant.get("grant_revision"))
            or not isinstance(grant.get("id"), str) or not grant.get("id")
            or not isinstance(grant.get("owner"), str) or not grant.get("owner")):
        return _review("invalid_grant")
    if _access_level(grant.get("access")) is None:
        return _review("invalid_grant")

    now = context.get("now")
    if not _number(now):
        return _review("uncertain_time")
    if grant["expires_at"] <= now:
        return _review("grant_expired", expires_at=grant["expires_at"])
    if context.get("trigger") != grant["trigger"]:
        return _review("trigger_mismatch", expected=grant["trigger"], actual=context.get("trigger"))
    if not _integer(context.get("grant_revision")) or context.get("grant_revision") != grant["grant_revision"]:
        return _review("policy_drift", expected=grant["grant_revision"], actual=context.get("grant_revision"))

    current_target = context.get("target")
    if not isinstance(current_target, dict) or current_target.get("uuid") != target["uuid"]:
        return _review("target_changed")
    if not _integer(current_target.get("revision")) or current_target.get("revision") != target["revision"]:
        return _review("target_revision_changed", expected=target["revision"], actual=current_target.get("revision"))

    pauses = {} if context.get("pauses") is None else context.get("pauses")
    if not isinstance(pauses, dict):
        return _review("invalid_request")
    for key in ("global", "target", "manual_takeover", "grant"):
        if pauses.get(key):
            return _review("paused", pause=key)

    actor = context.get("actor")
    if not isinstance(actor, dict) or actor.get("name") != grant["owner"]:
        return _review("owner_mismatch")
    ceiling = _ceiling(actor, context.get("ceilings"))
    if ceiling is None:
        return _review("untrusted_permissions")
    effective = min((grant["access"], ceiling), key=lambda value: _access_level(value))

    task_type = task.get("type")
    if task_type not in TASKS:
        return _review("unknown_task", task=task_type)
    granted_tasks = grant.get("tasks")
    if not isinstance(granted_tasks, (list, tuple)) or any(not isinstance(item, str) for item in granted_tasks):
        return _review("invalid_grant")
    if task_type not in granted_tasks:
        return _review("task_not_granted", task=task_type)
    spec = TASKS[task_type]
    if not _at_most(spec["access"], effective):
        return _review("access_ceiling", required=spec["access"], effective=effective)

    consent = grant.get("data_consent")
    provider_consent = context.get("provider_consent")
    if (not isinstance(consent, dict) or consent.get(spec["data"]) is not True
            or not isinstance(provider_consent, dict) or provider_consent.get(spec["data"]) is not True):
        return _review("data_consent_withdrawn", data=spec["data"])

    if spec["write"]:
        evidence = context.get("evidence")
        if context.get("provider_enabled") is not True:
            return _review("provider_disabled")
        if not isinstance(evidence, dict) or evidence.get("trusted") is not True:
            return _review("untrusted_evidence")
        if (evidence.get("target_uuid") != target["uuid"]
                or not _integer(evidence.get("target_revision"))
                or evidence.get("target_revision") != target["revision"]):
            return _review("untrusted_evidence")

    arguments = _canonical_args(task_type, task.get("arguments"))
    if arguments is None:
        return _review("invalid_task_arguments", task=task_type)

    limits = grant.get("limits")
    usage = {} if context.get("usage") is None else context.get("usage")
    if not isinstance(limits, dict) or not isinstance(usage, dict):
        return _review("invalid_grant")
    for key, cost in spec["cost"].items():
        limit = limits.get(key)
        used = usage.get(key, 0)
        if not _number(limit) or limit < 0 or not _number(used) or used < 0:
            return _review("invalid_grant")
        if used + cost > limit:
            return _review("limit_exceeded", limit=key, remaining=max(0, limit - used))

    step = {
        "grant": grant["id"],
        "grant_revision": grant["grant_revision"],
        "target": {"uuid": target["uuid"], "revision": target["revision"]},
        "task": task_type,
        "arguments": arguments,
        "access": spec["access"],
        "write": spec["write"],
        "trigger": grant["trigger"],
        "expires_at": grant["expires_at"],
        "cost": dict(spec["cost"]),
    }
    return {"decision": "propose", "step": step}
