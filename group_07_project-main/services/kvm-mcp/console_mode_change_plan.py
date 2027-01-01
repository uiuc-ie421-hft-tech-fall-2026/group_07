"""Offline BMC console mouse/attach mode change planning.

Models one dry-run preview of a mouse-mode or attach-mode change and
nothing else. Deliberately pure: no BMC writes, no dispatch, no execution
transport. An *accepted* preview is a plan — the inventoried console mode,
the requested mode, every active console session the change may disrupt,
the reviewer and the review expiry — never a mutation.

The card's invariants are enforced structurally:

- the diff must be fresh: inventory older than the staleness bound refuses
- only the firmware's known modes are valid targets; `unknown` never
  grants permission and is never an acceptable target either
- switching the mouse mode while remote console sessions are active
  disrupts pointer synchronisation for those operators — the change is
  accepted only with explicit disruption acknowledgement
- moving the attach mode toward `detach` while sessions are active risks
  unintended eject of media or input — refused without explicit eject
  acknowledgement, and never silently licensed
- a review that expired, or a clock that moved backward since the review,
  requires renewed review
- after a simulated commit the readback separates applied, diverged and
  unanswered, and never licenses a silent retry
"""

MOUSE_MODES = frozenset(("absolute", "relative", "single", "double"))
ATTACH_MODES = frozenset(("attach", "auto_attach", "detach"))
MAX_INVENTORY_AGE_SECONDS = 300
MAX_REVIEW_AGE_SECONDS = 900
_VALID_FIELDS = ("mouse_mode", "attach_mode")


def _refused(*reasons):
    return {"decision": "refused", "reasons": sorted(set(reasons))}


def _non_empty(value):
    return isinstance(value, str) and bool(value.strip())


def _seconds(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def preview_console_mode_change(state, change, now):
    """Validate one typed console-mode preview.

    `state` carries the PAR console inventory (`console` block as
    normalized by `service_inventory`), the inventory observation time and
    the active console sessions. `change` names the requested fields
    (`mouse_mode`, `attach_mode`), the owner, the review timestamp and the
    acknowledgements. `now` is explicit — the fixture clock controls it,
    never the wall.
    """
    if not isinstance(state, dict) or not isinstance(change, dict):
        return _refused("input_not_model")
    now = _seconds(now)
    if now is None:
        return _refused("clock_not_numeric")

    reasons = []
    console = state.get("console")
    if not isinstance(console, dict) or console.get("present") is not True:
        reasons.append("console_not_inventoried")
        console = console if isinstance(console, dict) else {}

    inventory_at = _seconds(state.get("observed_at"))
    if inventory_at is None:
        reasons.append("inventory_time_missing")
    elif inventory_at > now:
        reasons.append("inventory_in_future")
    elif now - inventory_at > MAX_INVENTORY_AGE_SECONDS:
        reasons.append("inventory_stale")

    reviewed_at = _seconds(change.get("reviewed_at"))
    if reviewed_at is None:
        reasons.append("review_time_missing")
    elif reviewed_at > now:
        reasons.append("clock_moved_backward")
    elif now - reviewed_at > MAX_REVIEW_AGE_SECONDS:
        reasons.append("review_expired")

    if not _non_empty(change.get("owner")):
        reasons.append("missing_owner")

    fields = change.get("fields")
    if not isinstance(fields, dict) or not fields:
        reasons.append("no_fields_requested")
        fields = {}
    if sorted(k for k in fields if k not in _VALID_FIELDS):
        reasons.append("unknown_fields")

    target_mouse = fields.get("mouse_mode")
    if "mouse_mode" in fields and target_mouse not in MOUSE_MODES:
        reasons.append("mouse_mode_invalid")
    target_attach = fields.get("attach_mode")
    if "attach_mode" in fields and target_attach not in ATTACH_MODES:
        reasons.append("attach_mode_invalid")

    sessions = state.get("sessions")
    if not isinstance(sessions, list):
        reasons.append("sessions_not_inventoried")
        sessions = []
    if reasons:
        return _refused(*reasons)

    current_mouse = console.get("mouse_mode")
    current_attach = console.get("attach_mode")
    changes_something = False
    if "mouse_mode" in fields and target_mouse != current_mouse:
        changes_something = True
    if "attach_mode" in fields and target_attach != current_attach:
        changes_something = True
    if not changes_something:
        return _refused("no_change")

    active = [s for s in sessions if isinstance(s, dict) and s.get("active") is True]
    unknown_state = [s for s in sessions
                     if not isinstance(s, dict) or s.get("active") not in (True, False)]
    warnings = []

    mouse_disruptive = "mouse_mode" in fields and target_mouse != current_mouse and bool(active)
    eject_risk = "attach_mode" in fields and target_attach == "detach" \
        and target_attach != current_attach and bool(active)
    if mouse_disruptive and change.get("acknowledge_disruption") is not True:
        return _refused("console_in_use_not_acknowledged")
    if eject_risk and change.get("acknowledge_eject") is not True:
        return _refused("unintended_eject_not_acknowledged")
    if unknown_state and change.get("acknowledge_disruption") is not True:
        return _refused("session_state_uncertain")

    if mouse_disruptive:
        warnings.append("active_console_pointer_sync_will_break")
    if eject_risk:
        warnings.append("active_sessions_risk_media_or_input_eject")
    if unknown_state:
        warnings.append("some_session_states_are_unknown")
    if current_mouse in (None, "unknown") or current_attach in (None, "unknown"):
        warnings.append("current_mode_unknown_readback_uncertain")

    preview = {"fields": sorted(fields),
               "mouse_mode_current": current_mouse,
               "mouse_mode_requested": fields.get("mouse_mode", current_mouse),
               "attach_mode_current": current_attach,
               "attach_mode_requested": fields.get("attach_mode", current_attach),
               "active_sessions": len(active),
               "uncertain_sessions": len(unknown_state),
               "inventory_age_seconds": now - inventory_at,
               "review_age_seconds": now - reviewed_at,
               "owner": change["owner"],
               "warnings": warnings}
    return {"decision": "accepted", "reasons": [], "preview": preview, "pending": change}


def confirm_commit(pending, observed, now):
    """Compare a committed console-mode change with the readback.

    `observed` is the post-commit inventory: per-field modes as read, or
    None for a field the endpoint did not answer. Three outcomes stay
    distinct: applied, diverged and unanswered. A readback of `unknown`
    counts as diverged, never applied — unknown never grants permission.
    None of the outcomes licenses a silent retry.
    """
    now = _seconds(now)
    if not isinstance(pending, dict) or now is None:
        return {"outcome": "unresolved", "reason": "input_not_model"}
    fields = pending.get("fields")
    if not isinstance(fields, dict) or not isinstance(observed, dict):
        return {"outcome": "unresolved", "reason": "input_not_model"}
    unanswered, diverged = [], []
    for key in sorted(fields):
        readback = observed.get(key)
        if readback is None:
            unanswered.append(key)
        elif readback in ("unknown",) or readback != fields[key]:
            diverged.append(key)
    if unanswered:
        return {"outcome": "unanswered", "fields": unanswered,
                "retry_allowed": False, "rollback_allowed": False}
    if diverged:
        return {"outcome": "diverged", "fields": diverged,
                "retry_allowed": False, "rollback_allowed": False}
    return {"outcome": "applied", "retry_allowed": False, "rollback_allowed": False}
