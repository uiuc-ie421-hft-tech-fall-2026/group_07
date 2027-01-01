"""Offline BMC clock and NTP change planning.

Models one dry-run preview of a clock or NTP change and nothing else.
Deliberately pure: no BMC writes, no dispatch, no execution transport. An
*accepted* preview is a plan — the inventoried clock state, the requested
fields, every consequence the change carries, the reviewer and the review
expiry — never a mutation.

The card's invariants are enforced structurally:

- the diff must be fresh: inventory older than the staleness bound refuses
- a manual datetime set while NTP is enabled refuses unless the reviewer
  explicitly acknowledges that NTP will override it, because pretending
  otherwise is how silent non-changes happen
- a backward clock jump, or a jump beyond the large-jump bound in either
  direction, surfaces explicit warnings: audit ordering breaks and session
  expiry skews; a backward jump additionally requires acknowledgement
- disabling NTP while the clock's source is NTP warns that the clock is
  left free-running
- a review that expired, or a clock that moved backward since the review,
  requires renewed review
- after a simulated commit the readback separates applied, diverged and
  unanswered, and never licenses a silent retry
"""

MAX_INVENTORY_AGE_SECONDS = 300
MAX_REVIEW_AGE_SECONDS = 900
LARGE_JUMP_SECONDS = 3600
MAX_NTP_SERVERS = 8
_VALID_FIELDS = ("datetime", "ntp_enabled", "ntp_servers")


def _refused(*reasons):
    return {"decision": "refused", "reasons": sorted(set(reasons))}


def _non_empty(value):
    return isinstance(value, str) and bool(value.strip())


def _seconds(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _epoch(text):
    if not isinstance(text, str) or not text.strip():
        return None
    from datetime import datetime
    try:
        parsed = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return "naive"
    return parsed.timestamp()


def _valid_server(value):
    return _non_empty(value) and not any(ch.isspace() for ch in value) and len(value) <= 253


def preview_time_change(state, change, now):
    """Validate one typed clock/NTP preview.

    `state` carries the PAR04 inventory (`clock` and `ntp` blocks as
    normalized by `clock_inventory`) plus its observation time. `change`
    names the requested fields (`datetime`, `ntp_enabled`, `ntp_servers`),
    the owner, the review timestamp and acknowledgements. `now` is
    explicit — the fixture clock controls it, never the wall.
    """
    if not isinstance(state, dict) or not isinstance(change, dict):
        return _refused("input_not_model")
    now = _seconds(now)
    if now is None:
        return _refused("clock_not_numeric")

    reasons = []
    clock = state.get("clock")
    ntp = state.get("ntp")
    if not isinstance(clock, dict) or clock.get("present") is not True:
        reasons.append("clock_not_inventoried")
    if not isinstance(ntp, dict):
        reasons.append("ntp_not_inventoried")
        ntp = {}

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
    unknown = sorted(k for k in fields if k not in _VALID_FIELDS)
    if unknown:
        reasons.append("unknown_fields")

    requested_dt = None
    if "datetime" in fields:
        requested_dt = _epoch(fields.get("datetime"))
        if requested_dt == "naive":
            reasons.append("datetime_lacks_offset")
            requested_dt = None
        elif requested_dt is None:
            reasons.append("datetime_unparseable")
    if "ntp_enabled" in fields and not isinstance(fields.get("ntp_enabled"), bool):
        reasons.append("ntp_enabled_not_boolean")
    servers = None
    if "ntp_servers" in fields:
        servers = fields.get("ntp_servers")
        if not isinstance(servers, list) or not servers or len(servers) > MAX_NTP_SERVERS \
                or not all(_valid_server(s) for s in servers):
            reasons.append("ntp_servers_invalid")
            servers = None
    if reasons:
        return _refused(*reasons)

    ntp_enabled_now = ntp.get("enabled") is True
    current_dt = _epoch(clock.get("utc_instant")) if clock.get("utc_instant") else None
    if not isinstance(current_dt, float):
        current_dt = None
    warnings = []

    if "datetime" in fields and ntp_enabled_now and fields.get("ntp_enabled") is not False:
        if change.get("acknowledge_ntp_override") is not True:
            return _refused("manual_time_under_ntp_not_acknowledged")
        warnings.append("ntp_will_override_manual_time")

    jump = None
    if requested_dt is not None and current_dt is not None:
        jump = requested_dt - current_dt
    if jump is not None:
        if jump < 0 and change.get("acknowledge_backward_jump") is not True:
            return _refused("backward_jump_not_acknowledged")
        if jump < 0:
            warnings.append("backward_jump_breaks_audit_ordering")
        if abs(jump) >= LARGE_JUMP_SECONDS:
            warnings.append("large_jump_skews_session_expiry")
    elif "datetime" in fields and current_dt is None:
        warnings.append("current_clock_unknown_jump_unmeasured")

    disabling_ntp = fields.get("ntp_enabled") is False
    if disabling_ntp and ntp_enabled_now:
        warnings.append("clock_left_free_running")

    restricted = state.get("restricted")
    ntp_detail = restricted.get("ntp") if isinstance(restricted, dict) else None
    current_servers_raw = ntp_detail.get("servers") if isinstance(ntp_detail, dict) else None
    current_servers = sorted(s for s in current_servers_raw if isinstance(s, str)) \
        if isinstance(current_servers_raw, list) else None

    changes_something = "datetime" in fields
    if "ntp_enabled" in fields and fields["ntp_enabled"] != ntp_enabled_now:
        changes_something = True
    if servers is not None:
        if current_servers is None:
            changes_something = True
            warnings.append("current_ntp_servers_unknown")
        elif sorted(servers) != current_servers:
            changes_something = True
    if not changes_something:
        return _refused("no_change")

    preview = {"fields": sorted(fields),
               "clock_jump_seconds": jump,
               "ntp_enabled_current": ntp_enabled_now,
               "ntp_enabled_requested": fields.get("ntp_enabled", ntp_enabled_now),
               "ntp_servers_requested": servers,
               "inventory_age_seconds": now - inventory_at,
               "review_age_seconds": now - reviewed_at,
               "owner": change["owner"],
               "warnings": warnings}
    return {"decision": "accepted", "reasons": [], "preview": preview, "pending": change}


def confirm_commit(pending, observed, now):
    """Compare a committed clock/NTP change with the readback.

    `observed` is the post-commit inventory: per-field values as read, or
    None for a field the endpoint did not answer. Three outcomes stay
    distinct: applied, diverged and unanswered. A diverged or unanswered
    readback never licenses a silent retry.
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
        elif key == "ntp_servers":
            expected = fields[key]
            comparable = isinstance(readback, list) and isinstance(expected, list) \
                and all(isinstance(d, str) for d in readback) \
                and all(isinstance(d, str) for d in expected)
            if not comparable or sorted(readback) != sorted(expected):
                diverged.append(key)
        elif readback != fields[key]:
            diverged.append(key)
    if unanswered:
        return {"outcome": "unanswered", "fields": unanswered,
                "retry_allowed": False, "rollback_allowed": False}
    if diverged:
        return {"outcome": "diverged", "fields": diverged,
                "retry_allowed": False, "rollback_allowed": False}
    return {"outcome": "applied", "retry_allowed": False, "rollback_allowed": False}
