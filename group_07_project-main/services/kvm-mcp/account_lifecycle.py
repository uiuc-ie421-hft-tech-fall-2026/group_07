"""Offline BMC account lifecycle review.

This module models account create, privilege change, enable, disable and
delete as separate typed transitions over fictional slot records. It is
deliberately pure: nothing here performs an account change, holds
authentication material, or provides an execution transport. The best
possible outcome is *accepted* — a preview the operator may compare with a
later readback — never a dispatch.

A transition that loses access (disable, delete, or demotion below the
administrator level) always requires a verified alternate access path, and
can never remove the last enabled administrator, a protected slot, or the
acting account's own last path. Once a readback disagrees, the model stays
unresolved and refuses any further account-removing transition.
"""

import copy

# Canonical privilege levels; a level >= "administrator" counts as admin.
PRIVILEGE_ORDER = {"no_access": 0, "callback": 1, "user": 2,
                   "operator": 3, "administrator": 4, "oem": 5}

# Generation-specific privilege vocabularies reconciled to canonical names.
# Unknown generations are refused rather than guessed.
GENERATION_PRIVILEGES = {
    "ipmi-2.0": {"no access": "no_access", "callback": "callback",
                 "user": "user", "operator": "operator",
                 "administrator": "administrator", "oem": "oem"},
    "supermicro-x9": {"no access": "no_access", "callback": "callback",
                      "user": "user", "operator": "operator",
                      "administrator": "administrator", "admin": "administrator",
                      "oem": "oem"},
    "generic": {"no access": "no_access", "callback": "callback",
                "user": "user", "operator": "operator",
                "administrator": "administrator", "oem": "oem"},
}

# Slot ids that firmware reserves and lifecycle operations may never touch.
RESERVED_SLOTS = frozenset({1})

# Keys that may never appear in a review object: authentication material stays
# out of previews, readbacks, audit and history by construction.
SECRET_KEYS = frozenset({"password", "passwd", "secret", "token", "credential",
                         "credentials", "key", "kgkey", "privkey"})

ACTIONS = ("create", "change_privilege", "enable", "disable", "delete")


def _refused(*reasons):
    return {"decision": "refused", "reasons": list(reasons)}


def _contains_secret(node):
    if isinstance(node, dict):
        return any(str(key).lower() in SECRET_KEYS or _contains_secret(value)
                   for key, value in node.items())
    if isinstance(node, (list, tuple)):
        return any(_contains_secret(item) for item in node)
    return False


def _canon_privilege(generation, name):
    table = GENERATION_PRIVILEGES.get(generation)
    if table is None or not isinstance(name, str):
        return None
    return table.get(name.strip().lower())


def _is_admin(privilege):
    return PRIVILEGE_ORDER.get(privilege, -1) >= PRIVILEGE_ORDER["administrator"]


def _slot(state, slot_id):
    for slot in state.get("slots", []):
        if slot.get("slot") == slot_id:
            return slot
    return None


def _enabled_admins(state):
    return [slot for slot in state.get("slots", [])
            if slot.get("enabled") is True and _is_admin(slot.get("privilege"))]


def _loses_access(state, transition):
    """True when the transition removes or weakens one account's path."""
    action = transition.get("action")
    if action in ("disable", "delete"):
        return True
    if action == "change_privilege":
        slot = _slot(state, transition.get("slot"))
        requested = _canon_privilege(state.get("generation"),
                                     transition.get("account", {}).get("privilege"))
        if slot is None or requested is None:
            return False
        return PRIVILEGE_ORDER[requested] < PRIVILEGE_ORDER.get(slot.get("privilege"), -1)
    return False


def _verified_alternate(transition, exclude=None):
    alt = transition.get("alternate_access")
    if not (isinstance(alt, dict) and isinstance(alt.get("account"), str) and
            bool(alt["account"].strip()) and alt.get("verified") is True):
        return False
    # The recovery path must survive the change: the account being removed or
    # weakened can never vouch for itself.
    return exclude is None or alt["account"] != exclude


def preview_transition(state, transition):
    """Validate one typed lifecycle transition against fictional slot records.

    Returns {"decision": "accepted"|"refused", "reasons": [...]} and, when
    accepted, the expected post-transition slot records under "expected".
    Nothing in an accepted decision dispatches anything.
    """
    if not isinstance(state, dict) or not isinstance(state.get("slots"), list):
        return _refused("state_not_model")
    if not isinstance(transition, dict):
        return _refused("transition_not_object")
    if _contains_secret(transition) or _contains_secret(state.get("slots")):
        return _refused("auth_material_in_review")
    if GENERATION_PRIVILEGES.get(state.get("generation")) is None:
        return _refused("unknown_generation")
    action = transition.get("action")
    if action not in ACTIONS:
        return _refused("unknown_action")
    if state.get("unresolved") and _loses_access(state, transition):
        return _refused("unresolved_prior_step")

    reasons = []
    slot_id = transition.get("slot")
    slot = _slot(state, slot_id) if isinstance(slot_id, int) and not isinstance(slot_id, bool) else None
    actor_name = transition.get("actor", {}).get("name") if isinstance(transition.get("actor"), dict) else None

    if action == "create":
        if not isinstance(slot_id, int) or isinstance(slot_id, bool):
            reasons.append("slot_missing")
        elif slot is not None:
            reasons.append("slot_occupied")
        if slot_id in RESERVED_SLOTS:
            reasons.append("protected_slot")
        account = transition.get("account", {})
        if not isinstance(account, dict) or not isinstance(account.get("name"), str) or \
                not account["name"].strip():
            reasons.append("account_invalid")
        else:
            if any(other.get("name") == account["name"] for other in state["slots"]):
                reasons.append("duplicate_name")
        if _canon_privilege(state["generation"],
                            account.get("privilege") if isinstance(account, dict) else None) is None:
            reasons.append("privilege_unknown_for_generation")
    else:
        if slot is None:
            reasons.append("slot_missing")
        elif slot.get("protected") is True or slot_id in RESERVED_SLOTS:
            reasons.append("protected_slot")
        else:
            if action == "change_privilege":
                requested = _canon_privilege(state["generation"],
                                             transition.get("account", {}).get("privilege")
                                             if isinstance(transition.get("account"), dict) else None)
                if requested is None:
                    reasons.append("privilege_unknown_for_generation")
            if _loses_access(state, transition):
                admins = _enabled_admins(state)
                if slot in admins and len(admins) <= 1:
                    reasons.append("last_administrator")
                if not _verified_alternate(transition, exclude=slot.get("name")):
                    reasons.append("alternate_access_required")
                if actor_name is not None and actor_name == slot.get("name"):
                    if not _verified_alternate(transition, exclude=slot.get("name")):
                        reasons.append("self_lockout")

    if reasons:
        return _refused(*sorted(set(reasons)))

    expected = copy.deepcopy(state["slots"])
    if action == "create":
        expected.append({"slot": slot_id, "name": transition["account"]["name"],
                         "enabled": True,
                         "privilege": _canon_privilege(state["generation"],
                                                     transition["account"]["privilege"]),
                         "protected": False})
    elif action == "enable":
        _slot({"slots": expected}, slot_id)["enabled"] = True
    elif action == "disable":
        _slot({"slots": expected}, slot_id)["enabled"] = False
    elif action == "delete":
        expected = [item for item in expected if item.get("slot") != slot_id]
    elif action == "change_privilege":
        _slot({"slots": expected}, slot_id)["privilege"] = _canon_privilege(
            state["generation"], transition["account"]["privilege"])
    return {"decision": "accepted", "reasons": [],
            "expected": expected, "pending": transition}


def confirm_readback(state, pending, observed_slots):
    """Compare an accepted transition's expected records with an observed
    readback. Agreement marks the step applied; any disagreement leaves the
    model unresolved, which then refuses further account-removing
    transitions. Never retries and never touches another account."""
    accepted = preview_transition(state, pending)
    if accepted["decision"] != "accepted":
        return {"decision": "refused", "reasons": accepted["reasons"]}
    if not isinstance(observed_slots, list):
        return {"decision": "unresolved", "reasons": ["readback_missing"], "unresolved": True}
    # Readbacks come back in firmware order (usually slot order), never in the
    # model's insertion order — compare content, not position.
    def ordered(slots):
        return sorted(slots, key=lambda item: (item.get("slot") is None, item.get("slot")))
    expected = accepted["expected"]
    same = ordered(expected) == ordered(observed_slots)
    if same:
        # An agreeing readback reconciles this step, but it cannot clear a
        # discrepancy an earlier step left behind.
        return {"decision": "applied", "reasons": [],
                "slots": observed_slots, "unresolved": bool(state.get("unresolved"))}
    return {"decision": "unresolved", "reasons": ["readback_disagreement"],
            "unresolved": True}
