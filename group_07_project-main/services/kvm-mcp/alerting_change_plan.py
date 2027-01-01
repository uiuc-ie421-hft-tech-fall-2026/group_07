"""Offline BMC alerting destination change planning (SMTP/syslog).

Models one dry-run preview of an alerting-destination change and nothing
else. Deliberately pure: no BMC writes, no dispatch, no execution
transport. An *accepted* preview is a plan — the inventoried destinations,
the requested additions and removals, every consequence the change
carries, the reviewer and the review expiry — never a mutation.

The card's invariants are enforced structurally:

- the diff must be fresh: inventory older than the staleness bound refuses
- when the inventory cannot show the alerting service as available the
  change refuses: an unavailable service cannot confirm anything, and
  pretending otherwise is how silent event loss happens
- removing every destination of a channel leaves the BMC mute on that
  channel — accepted only with explicit silence acknowledgement
- unknown current destinations make removals uncertain: a removal named
  against an unknown table is refused rather than guessed
- a review that expired, or a clock that moved backward since the review,
  requires renewed review
- after a simulated commit the readback separates applied, diverged and
  unanswered per destination, and never licenses a silent retry
"""

MAX_INVENTORY_AGE_SECONDS = 300
MAX_REVIEW_AGE_SECONDS = 900
MAX_DESTINATIONS = 16
_VALID_CHANNELS = ("syslog", "smtp")


def _refused(*reasons):
    return {"decision": "refused", "reasons": sorted(set(reasons))}


def _non_empty(value):
    return isinstance(value, str) and bool(value.strip())


def _seconds(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _valid_destination(value):
    return _non_empty(value) and not any(ch.isspace() for ch in value) and len(value) <= 253


def _destination_list(value):
    if not isinstance(value, list):
        return None
    return sorted(d for d in value if isinstance(d, str))


def preview_alerting_change(state, change, now):
    """Validate one typed alerting-destination preview.

    `state` carries the inventoried destinations per channel (`syslog`
    and `smtp` blocks with `available` plus a `destinations` list), the
    inventory observation time. `change` names per-channel `add` and
    `remove` lists, the owner, the review timestamp and the silence
    acknowledgement. `now` is explicit — the fixture clock controls it,
    never the wall.
    """
    if not isinstance(state, dict) or not isinstance(change, dict):
        return _refused("input_not_model")
    now = _seconds(now)
    if now is None:
        return _refused("clock_not_numeric")

    reasons = []
    channels = {}
    for channel in _VALID_CHANNELS:
        block = state.get(channel)
        if not isinstance(block, dict):
            reasons.append(channel + "_not_inventoried")
            block = {}
        channels[channel] = block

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

    edits = change.get("edits")
    if not isinstance(edits, dict) or not edits:
        reasons.append("no_edits_requested")
        edits = {}
    if sorted(k for k in edits if k not in _VALID_CHANNELS):
        reasons.append("unknown_channels")

    normalized = {}
    for channel, edit in edits.items():
        if channel not in _VALID_CHANNELS or not isinstance(edit, dict):
            continue
        add = edit.get("add") or []
        remove = edit.get("remove") or []
        if not isinstance(add, list) or not isinstance(remove, list) \
                or not all(_valid_destination(d) for d in add + remove) \
                or len(add) + len(remove) > MAX_DESTINATIONS:
            reasons.append(channel + "_edit_invalid")
            continue
        overlap = sorted(set(add) & set(remove))
        if overlap:
            reasons.append(channel + "_add_remove_overlap")
            continue
        normalized[channel] = {"add": sorted(set(add)), "remove": sorted(set(remove))}
    if not normalized and "no_edits_requested" not in reasons and "unknown_channels" not in reasons:
        reasons.append("no_edits_requested")
    if reasons:
        return _refused(*reasons)

    warnings = []
    preview_channels = {}
    for channel, edit in sorted(normalized.items()):
        block = channels[channel]
        if block.get("available") is not True:
            return _refused(channel + "_service_unavailable")
        current = _destination_list(block.get("destinations"))
        if current is None:
            return _refused(channel + "_destinations_unknown")
        current_set = set(current)
        unknown_removals = sorted(d for d in edit["remove"] if d not in current_set)
        if unknown_removals:
            return _refused(channel + "_removal_not_inventoried")
        resulting = sorted((current_set - set(edit["remove"])) | set(edit["add"]))
        if len(resulting) > MAX_DESTINATIONS:
            return _refused(channel + "_too_many_destinations")
        if not resulting and current_set:
            if change.get("acknowledge_silence") is not True:
                return _refused(channel + "_silence_not_acknowledged")
            warnings.append(channel + "_left_without_destinations")
        effective_adds = sorted(d for d in edit["add"] if d not in current_set)
        preview_channels[channel] = {"add": edit["add"], "remove": edit["remove"],
                                     "effective_adds": effective_adds,
                                     "resulting": resulting,
                                     "removed_unknown": unknown_removals}

    if all(not e["add"] and not e["remove"] for e in normalized.values()) \
            or all(not c["effective_adds"] and not c["remove"]
                   for c in preview_channels.values()):
        return _refused("no_change")

    preview = {"channels": preview_channels,
               "inventory_age_seconds": now - inventory_at,
               "review_age_seconds": now - reviewed_at,
               "owner": change["owner"],
               "warnings": warnings}
    pending = dict(change)
    pending["expected"] = {channel: list(data["resulting"])
                           for channel, data in preview_channels.items()}
    return {"decision": "accepted", "reasons": [], "preview": preview, "pending": pending}


def confirm_commit(pending, observed, now):
    """Compare a committed alerting change with the readback.

    `observed` is the post-commit inventory: per-channel destination
    lists as read, or None for a channel the endpoint did not answer.
    Three outcomes stay distinct: applied, diverged and unanswered. A
    partial application — one channel applied, another diverged — is
    diverged, never applied, and never licenses a silent retry.
    """
    now = _seconds(now)
    if not isinstance(pending, dict) or now is None:
        return {"outcome": "unresolved", "reason": "input_not_model"}
    edits = pending.get("edits")
    if not isinstance(edits, dict) or not isinstance(observed, dict):
        return {"outcome": "unresolved", "reason": "input_not_model"}
    expected = pending.get("expected")
    unanswered, diverged = [], []
    for channel in sorted(k for k in edits if k in _VALID_CHANNELS):
        edit = edits[channel]
        if not isinstance(edit, dict):
            continue
        readback = observed.get(channel)
        if not isinstance(readback, dict) or not isinstance(readback.get("destinations"), list):
            unanswered.append(channel)
            continue
        actual = set(d for d in readback["destinations"] if isinstance(d, str))
        wanted = expected.get(channel) if isinstance(expected, dict) else None
        if isinstance(wanted, list) and all(isinstance(d, str) for d in wanted):
            if actual != set(wanted):
                diverged.append(channel)
            continue
        expected_add = set(edit.get("add") or [])
        expected_remove = set(edit.get("remove") or [])
        if not expected_add <= actual or expected_remove & actual:
            diverged.append(channel)
    if unanswered:
        return {"outcome": "unanswered", "channels": unanswered,
                "retry_allowed": False, "rollback_allowed": False}
    if diverged:
        return {"outcome": "diverged", "channels": diverged,
                "retry_allowed": False, "rollback_allowed": False}
    return {"outcome": "applied", "retry_allowed": False, "rollback_allowed": False}
