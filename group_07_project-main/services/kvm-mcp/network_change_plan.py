"""Offline BMC network/interface change planning.

Models one dry-run diff at a time for interface settings (address source,
address, netmask, gateway, VLAN, DNS, hostname, IPv6 mode, interface mode).
Deliberately pure: no routing changes, no BMC writes, no execution transport.
An *accepted* preview is a plan — old versus proposed values, affected
sessions, the expected device identity, the recovery route, the owner and a
bounded observation window — nothing more.

After a simulated commit, a readback separates three distinct unresolved
outcomes: the new endpoint answers nothing ("no_endpoint"), something answers
but it is not the intended board ("wrong_board"), or the right board answers
with drifted settings ("settings_diverged"). Neither a retry nor a rollback
may act while the endpoint's identity is unconfirmed.
"""

import copy

# Fields a single typed preview may touch. Exactly one per change: multi-field
# edits are refused so every review stays narrow.
FIELDS = ("address_source", "address", "netmask", "gateway", "vlan", "dns",
          "hostname", "ipv6_mode", "interface_mode")

ADDRESS_SOURCES = ("static", "dhcp")

MIN_OBSERVATION_SECONDS = 60
MAX_OBSERVATION_SECONDS = 3600


def _refused(*reasons):
    return {"decision": "refused", "reasons": sorted(set(reasons))}


def _non_empty(value):
    return isinstance(value, str) and bool(value.strip())


def preview_change(state, change):
    """Validate one typed interface-change preview.

    Returns {"decision": "accepted"|"refused", "reasons": [...]} plus, when
    accepted, "preview" (the rendered plan) and "expected" (the proposed
    interface state a readback must match).
    """
    if not isinstance(state, dict) or not isinstance(state.get("interface"), dict):
        return _refused("state_not_model")
    interface = state["interface"]
    if any(not isinstance(key, str) for key in interface) or \
            ("sessions" in state and not isinstance(state.get("sessions"), list)):
        return _refused("state_not_model")
    if not isinstance(change, dict):
        return _refused("change_not_object")

    reasons = []
    field = change.get("field")
    if field not in FIELDS:
        reasons.append("unknown_field")
    changes = change.get("changes", {})
    if not isinstance(changes, dict):
        reasons.append("changes_not_object")
        changes = {}
    extra = [key for key in changes if key != field]
    if extra or len(changes) > 1:
        reasons.append("multiple_fields")
    if not _non_empty(change.get("owner")):
        reasons.append("missing_owner")
    if not _non_empty(change.get("recovery_contact")):
        reasons.append("missing_recovery_contact")
    if not _non_empty(change.get("alternate_path")):
        reasons.append("missing_alternate_path")
    if not _non_empty(change.get("backup")):
        reasons.append("missing_backup")
    window = change.get("observation_window_s")
    if not isinstance(window, int) or isinstance(window, bool) or \
            not MIN_OBSERVATION_SECONDS <= window <= MAX_OBSERVATION_SECONDS:
        reasons.append("unbounded_window")
    if not state.get("identity") or not isinstance(state["identity"], dict) or \
            not _non_empty(state["identity"].get("board")):
        reasons.append("identity_unrecorded")
    if reasons:
        return _refused(*reasons)

    proposed = copy.deepcopy(interface)
    parameter_keys = {field}
    if field == "address_source":
        if change.get("to") not in ADDRESS_SOURCES:
            return _refused("address_source_invalid")
        proposed["address_source"] = change["to"]
        if change["to"] == "static":
            if not _non_empty(change.get("with_address")):
                return _refused("static_without_address")
            proposed["address"] = change["with_address"]
            parameter_keys.add("address")
    else:
        proposed[field] = change.get("to")
    if proposed[field] == interface.get(field):
        return _refused("no_change")

    preview = {"field": field,
               "old": {key: interface.get(key) for key in sorted(parameter_keys)},
               "proposed": {key: proposed[key] for key in sorted(parameter_keys)},
               "unchanged": sorted(k for k in proposed if k not in parameter_keys
                                   and proposed[k] == interface.get(k)),
               "affected_sessions": list(state.get("sessions", [])),
               "expected_identity": dict(state["identity"]),
               "recovery_route": change["alternate_path"],
               "recovery_contact": change["recovery_contact"],
               "backup": change["backup"],
               "owner": change["owner"],
               "observation_window_s": window}
    return {"decision": "accepted", "reasons": [], "preview": preview,
            "expected": proposed, "pending": change}


def confirm_commit(state, pending, observed):
    """Compare a committed plan with an endpoint observation.

    observed = {"reachable": bool, "identity": dict|None, "settings": dict|None}
    Distinct outcomes: applied, or unresolved:no_endpoint / wrong_board /
    settings_diverged. Never retries, never rolls back on its own.
    """
    accepted = preview_change(state, pending)
    if accepted["decision"] != "accepted":
        return {"decision": "refused", "reasons": accepted["reasons"]}
    if not isinstance(observed, dict) or observed.get("reachable") is not True:
        return {"decision": "unresolved", "outcome": "no_endpoint",
                "reasons": ["endpoint_unreachable"]}
    identity = observed.get("identity")
    expected_identity = accepted["preview"]["expected_identity"]
    if not isinstance(identity, dict) or \
            identity.get("board") != expected_identity.get("board") or \
            (expected_identity.get("guid") is not None and
             identity.get("guid") != expected_identity.get("guid")):
        return {"decision": "unresolved", "outcome": "wrong_board",
                "reasons": ["identity_mismatch"]}
    # A static-to-dhcp transition cannot predict the lease address: the
    # assigned address is evidence, not a mismatch.
    dynamic = {"address"} if pending.get("field") == "address_source" and \
        pending.get("to") == "dhcp" else set()
    expected_settings = {key: value for key, value in accepted["expected"].items()
                         if key not in dynamic}
    observed_settings = observed.get("settings")
    if isinstance(observed_settings, dict):
        observed_settings = {key: value for key, value in observed_settings.items()
                             if key not in dynamic}
    if not isinstance(observed_settings, dict) or observed_settings != expected_settings:
        return {"decision": "unresolved", "outcome": "settings_diverged",
                "reasons": ["settings_not_as_proposed"]}
    return {"decision": "applied", "reasons": [], "outcome": "applied"}


def preview_rollback(state, pending, observed):
    """A rollback may only act on a confirmed machine: refuse outright when
    the endpoint's identity was never verified."""
    if not isinstance(state, dict) or not isinstance(state.get("interface"), dict):
        return _refused("unconfirmed_machine")
    if not isinstance(observed, dict) or observed.get("reachable") is not True or \
            not isinstance(observed.get("identity"), dict):
        return _refused("unconfirmed_machine")
    identity = state.get("identity", {}) if isinstance(state, dict) else {}
    if not isinstance(identity, dict) or not _non_empty(identity.get("board")):
        return _refused("unconfirmed_machine")
    if observed["identity"].get("board") != identity.get("board"):
        return _refused("unconfirmed_machine")
    if identity.get("guid") is not None and \
            observed["identity"].get("guid") != identity.get("guid"):
        return _refused("unconfirmed_machine")
    return {"decision": "accepted", "reasons": [],
            "restores": state.get("interface")}
