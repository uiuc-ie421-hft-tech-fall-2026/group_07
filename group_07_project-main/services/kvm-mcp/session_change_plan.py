"""Offline BMC web-session timeout change planning.

Models one dry-run preview of a session-timeout change and nothing else.
Deliberately pure: no BMC writes, no dispatch, no execution transport. An
*accepted* preview is a plan — the current and requested timeout, the units
the inventory supports, every active session the change may interrupt, the
reviewer and the review expiry — never a mutation.

The card's invariants are enforced structurally:

- the diff must be fresh: inventory older than the staleness bound refuses
- a shortened timeout surfaces every active session older than it, and the
  preview is only accepted when the reviewer explicitly acknowledges that
  disruption; sessions whose age is unknown are themselves a warning
- a review that expired, or a clock that moved backward since the review,
  requires renewed review
- after a simulated commit the readback separates applied, diverged and
  unanswered, and an uncertain endpoint identity blocks rollback as well
  as retry — neither may act on an unconfirmed session store
"""

MIN_TIMEOUT_SECONDS = 30
MAX_TIMEOUT_SECONDS = 86400
MAX_INVENTORY_AGE_SECONDS = 300
MAX_REVIEW_AGE_SECONDS = 900


def _refused(*reasons):
    return {"decision": "refused", "reasons": sorted(set(reasons))}


def _non_empty(value):
    return isinstance(value, str) and bool(value.strip())


def _seconds(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def preview_timeout_change(state, change, now):
    """Validate one typed session-timeout preview.

    `state` carries the PAR06 inventory (`session.web_timeout_seconds` plus
    its source), the inventory observation time and the active sessions.
    `change` names the requested timeout, the owner, the review timestamp
    and whether the reviewer acknowledges session disruption. `now` is
    explicit — the fixture clock controls it, never the wall.
    """
    if not isinstance(state, dict) or not isinstance(change, dict):
        return _refused("input_not_model")
    now = _seconds(now)
    if now is None:
        return _refused("clock_not_numeric")

    reasons = []
    session = state.get("session")
    if not isinstance(session, dict) or session.get("present") is not True:
        reasons.append("timeout_not_inventoried")
    current = _seconds(session.get("web_timeout_seconds")) if isinstance(session, dict) else None
    if current is None and "timeout_not_inventoried" not in reasons:
        reasons.append("timeout_not_inventoried")

    requested = change.get("timeout_seconds")
    if isinstance(requested, bool) or not isinstance(requested, int) or \
            not MIN_TIMEOUT_SECONDS <= requested <= MAX_TIMEOUT_SECONDS:
        reasons.append("timeout_out_of_range")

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

    sessions = state.get("sessions")
    if not isinstance(sessions, list):
        reasons.append("sessions_not_inventoried")
        sessions = []
    if reasons:
        return _refused(*reasons)
    if requested == int(current):
        return _refused("no_change")

    interrupted = []
    uncertain = []
    for entry in sessions:
        if not isinstance(entry, dict) or not _non_empty(entry.get("kind")):
            uncertain.append({"session": None, "cause": "unmodeled_entry"})
            continue
        age = _seconds(entry.get("age_seconds"))
        record = {"kind": entry["kind"],
                  "label": entry.get("label") if _non_empty(entry.get("label")) else None,
                  "age_seconds": age}
        if age is None:
            uncertain.append({"session": record, "cause": "age_unknown"})
        elif age >= requested:
            interrupted.append(record)
    shortening = requested < current
    if shortening and interrupted and change.get("acknowledge_disruption") is not True:
        return _refused("disruption_not_acknowledged")
    if shortening and uncertain and change.get("acknowledge_disruption") is not True:
        return _refused("disruption_uncertain")

    preview = {"field": "web_timeout_seconds",
               "current_seconds": int(current),
               "requested_seconds": requested,
               "direction": "shorten" if shortening else "lengthen",
               "interrupted_sessions": interrupted,
               "uncertain_sessions": uncertain,
               "disruption_acknowledged": change.get("acknowledge_disruption") is True,
               "inventory_source": session.get("source"),
               "inventory_age_seconds": now - inventory_at,
               "review_age_seconds": now - reviewed_at,
               "owner": change["owner"],
               "warnings": []}
    if interrupted:
        preview["warnings"].append("sessions_older_than_timeout_will_be_cut")
    if uncertain:
        preview["warnings"].append("some_session_ages_are_unknown")
    if not shortening and interrupted:
        preview["warnings"].append("existing_sessions_stay_bound_by_their_login_timeout")
    return {"decision": "accepted", "reasons": [], "preview": preview, "pending": change}


def confirm_commit(pending, observed, now):
    """Compare a committed timeout change with the readback.

    `observed` is the post-commit inventory: web_timeout_seconds as read,
    or None when the endpoint did not answer. Three outcomes stay distinct:
    applied, diverged (an answer that disagrees) and unanswered. A diverged
    or unanswered readback is unresolved — it never confirms, and it never
    licenses a silent retry.
    """
    now = _seconds(now)
    if not isinstance(pending, dict) or now is None:
        return {"outcome": "unresolved", "reason": "input_not_model"}
    requested = pending.get("timeout_seconds")
    if _seconds(requested) is None:
        return {"outcome": "unresolved", "reason": "input_not_model"}
    readback = observed.get("web_timeout_seconds") if isinstance(observed, dict) else None
    if readback is None:
        return {"outcome": "unanswered", "requested_seconds": requested,
                "retry_allowed": False, "rollback_allowed": False}
    if _seconds(readback) == float(requested):
        return {"outcome": "applied", "requested_seconds": requested,
                "retry_allowed": False, "rollback_allowed": False}
    return {"outcome": "diverged", "requested_seconds": requested,
            "observed_seconds": readback,
            "retry_allowed": False, "rollback_allowed": False}
