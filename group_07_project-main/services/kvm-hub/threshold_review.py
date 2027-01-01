"""Advisory-only BMC sensor threshold comparison model (ADM08).

Compares observed BMC protective sensor thresholds (from PAR09
``threshold_inventory``) against reviewed vendor ranges while keeping
BMC hardware protection strictly distinct from fan-controller tuning
(``services/kvm-bmc/fans.py``).

Invariants:
- Strictly advisory: ``advisory_only`` is always ``True`` and
  ``device_write_allowed`` is always ``False``.  No BMC or fan-policy write
  hooks exist in this module.
- Input BMC threshold records and fan-policy dicts are never mutated.
- Actionable advice is suppressed whenever sensor identity changes, units are
  missing or incompatible, a reviewed vendor range is absent, prior state is
  missing or mismatched, a thermal/fan alarm is active, fan hardware changed,
  or values fall outside reviewed vendor bounds.
- Protective critical / non-recoverable thresholds and all suppressed cases are
  explicitly marked human-only.
"""

from __future__ import annotations

import copy
import math

THRESHOLD_KINDS = (
    "lower_non_recoverable",
    "lower_critical",
    "lower_non_critical",
    "upper_non_critical",
    "upper_critical",
    "upper_non_recoverable",
)

HUMAN_ONLY_KINDS = frozenset((
    "lower_critical",
    "lower_non_recoverable",
    "upper_critical",
    "upper_non_recoverable",
))

_UNIT_ALIASES = {
    "c": "celsius",
    "cel": "celsius",
    "celsius": "celsius",
    "deg c": "celsius",
    "degrees c": "celsius",
    "°c": "celsius",
    "f": "fahrenheit",
    "deg f": "fahrenheit",
    "degrees f": "fahrenheit",
    "°f": "fahrenheit",
    "k": "kelvin",
    "kelvin": "kelvin",
    "rpm": "rpm",
    "v": "volts",
    "volt": "volts",
    "volts": "volts",
    "w": "watts",
    "watt": "watts",
    "watts": "watts",
    "a": "amps",
    "amp": "amps",
    "amps": "amps",
}


def canonical_unit(unit: str | None) -> str | None:
    """Normalize a sensor unit string to a canonical key, or None if missing/unknown."""
    if not isinstance(unit, str) or not unit.strip():
        return None
    key = " ".join(unit.strip().lower().split())
    return _UNIT_ALIASES.get(key)


def _finite_number(value) -> float | int | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return value
    return None


def _text(value) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _suppression(code: str, detail: str) -> dict:
    return {"code": code, "detail": detail}


def compare_sensor_threshold(
    *,
    observed: dict,
    prior_state: dict | None,
    vendor_range: dict | None,
    active_alarms: list[dict] | None = None,
    fan_policy: dict | None = None,
    fan_changed: bool = False,
    proposed_value: float | int | None = None,
) -> dict:
    """Compare one observed BMC protective threshold against a reviewed vendor range.

    Returns an advisory-only review record that never modifies ``observed``,
    ``prior_state``, or ``fan_policy`` and never triggers device writes.
    """
    obs = copy.deepcopy(observed) if isinstance(observed, dict) else {}
    prior = copy.deepcopy(prior_state) if isinstance(prior_state, dict) else None
    vrange = copy.deepcopy(vendor_range) if isinstance(vendor_range, dict) else None
    alarms = copy.deepcopy(active_alarms) if isinstance(active_alarms, list) else []
    policy = copy.deepcopy(fan_policy) if isinstance(fan_policy, dict) else None

    suppressions: list[dict] = []

    sensor_id = _text(obs.get("sensor_id"))
    sensor_name = _text(obs.get("sensor_name")) or sensor_id
    kind = _text(obs.get("kind"))
    obs_unit_raw = _text(obs.get("unit"))
    obs_unit = canonical_unit(obs_unit_raw)
    obs_present = obs.get("present") is True
    obs_value = _finite_number(obs.get("value")) if obs_present else None
    measured_value = _finite_number(obs.get("measured_value"))

    if not sensor_id:
        suppressions.append(_suppression(
            "missing_sensor_id",
            "a stable sensor_id is required before comparing thresholds",
        ))

    if kind not in THRESHOLD_KINDS:
        suppressions.append(_suppression(
            "invalid_threshold_kind",
            f"threshold kind {kind!r} is not a recognized BMC protective kind",
        ))

    if obs_unit is None:
        suppressions.append(_suppression(
            "missing_or_unknown_unit",
            f"observed sensor unit {obs_unit_raw!r} is missing or unrecognized",
        ))

    if not obs_present or obs_value is None:
        suppressions.append(_suppression(
            "missing_observed_threshold",
            "observed protective threshold is absent or non-numeric (measured reading never substitutes)",
        ))

    # Prior state validation: must exist and match sensor identity, kind, and unit.
    if prior is None:
        suppressions.append(_suppression(
            "missing_prior_state",
            "prior threshold state is required to detect drift or sensor reassignment",
        ))
    else:
        prior_id = _text(prior.get("sensor_id"))
        prior_kind = _text(prior.get("kind"))
        prior_unit = canonical_unit(_text(prior.get("unit")))
        if sensor_id and prior_id and prior_id != sensor_id:
            suppressions.append(_suppression(
                "sensor_identity_changed",
                f"sensor_id changed from {prior_id!r} to {sensor_id!r}",
            ))
        elif not prior_id:
            suppressions.append(_suppression(
                "missing_prior_state",
                "prior_state.sensor_id is required",
            ))
        if kind and prior_kind and prior_kind != kind:
            suppressions.append(_suppression(
                "threshold_kind_mismatch",
                f"prior kind {prior_kind!r} does not match observed kind {kind!r}",
            ))
        if obs_unit and prior_unit and prior_unit != obs_unit:
            suppressions.append(_suppression(
                "incompatible_unit",
                f"prior unit {prior.get('unit')!r} does not match observed unit {obs_unit_raw!r}",
            ))

    # Reviewed vendor range validation.
    range_min = None
    range_max = None
    range_unit_raw = None
    range_unit = None
    if vrange is None or vrange.get("reviewed") is not True:
        suppressions.append(_suppression(
            "missing_vendor_range",
            "a reviewed vendor range (reviewed=true with min, max, unit) is required",
        ))
    else:
        range_min = _finite_number(vrange.get("min"))
        range_max = _finite_number(vrange.get("max"))
        range_unit_raw = _text(vrange.get("unit"))
        range_unit = canonical_unit(range_unit_raw)
        if range_min is None or range_max is None or range_min > range_max:
            suppressions.append(_suppression(
                "invalid_vendor_range",
                "vendor range must specify finite min <= max",
            ))
        if range_unit is None:
            suppressions.append(_suppression(
                "missing_or_unknown_unit",
                f"vendor range unit {range_unit_raw!r} is missing or unrecognized",
            ))
        elif obs_unit is not None and range_unit != obs_unit:
            suppressions.append(_suppression(
                "incompatible_unit",
                f"observed unit {obs_unit_raw!r} ({obs_unit}) is incompatible with "
                f"vendor range unit {range_unit_raw!r} ({range_unit})",
            ))

    # Active alarms suppress actionable advice.
    active_alarm_list = [
        a for a in alarms
        if isinstance(a, dict) and a.get("active", True) is True
    ]
    if active_alarm_list:
        suppressions.append(_suppression(
            "active_alarm",
            f"{len(active_alarm_list)} active alarm(s) present; threshold advice suppressed",
        ))

    # Changed fan hardware/topology suppresses actionable advice.
    if fan_changed is True:
        suppressions.append(_suppression(
            "fan_configuration_changed",
            "fan hardware or zone mapping changed; re-baseline before threshold review",
        ))

    # Optional proposed value bounds check.
    proposed_num = None
    if proposed_value is not None:
        proposed_num = _finite_number(proposed_value)
        if proposed_num is None:
            suppressions.append(_suppression(
                "out_of_bounds",
                f"proposed_value {proposed_value!r} is not a finite number",
            ))
        elif range_min is not None and range_max is not None and not (range_min <= proposed_num <= range_max):
            suppressions.append(_suppression(
                "out_of_bounds",
                f"proposed_value {proposed_num} is outside reviewed vendor range "
                f"[{range_min}, {range_max}] {range_unit_raw}",
            ))

    # Determine advisory comparison outcome when not suppressed.
    out_of_range = False
    if (obs_value is not None and range_min is not None and range_max is not None
            and range_unit == obs_unit):
        out_of_range = not (range_min <= obs_value <= range_max)

    human_only = bool(kind in HUMAN_ONLY_KINDS or suppressions or out_of_range)

    if suppressions:
        status = "suppressed"
        advice = {
            "actionable": False,
            "summary": "Actionable advice suppressed pending human review and valid prerequisites.",
            "proposed_value": None,
            "requires_human_review": True,
        }
    elif out_of_range:
        status = "out_of_vendor_range"
        advice = {
            "actionable": False,
            "summary": (
                f"Observed {kind} threshold ({obs_value} {obs_unit_raw}) lies outside "
                f"reviewed vendor range [{range_min}, {range_max}] {range_unit_raw}; "
                "human hardware verification required."
            ),
            "proposed_value": proposed_num,
            "requires_human_review": True,
        }
    elif proposed_num is not None and proposed_num != obs_value:
        status = "advisory_review"
        advice = {
            "actionable": True,
            "summary": (
                f"Advisory comparison: {obs_value} -> {proposed_num} {obs_unit_raw} "
                f"is within reviewed vendor range [{range_min}, {range_max}] {range_unit_raw}. "
                "No automatic write is permitted."
            ),
            "proposed_value": proposed_num,
            "requires_human_review": True,
        }
    else:
        status = "within_vendor_range"
        advice = {
            "actionable": False,
            "summary": (
                f"Observed {kind} threshold ({obs_value} {obs_unit_raw}) is within "
                f"reviewed vendor range [{range_min}, {range_max}] {range_unit_raw}."
            ),
            "proposed_value": None,
            "requires_human_review": human_only,
        }

    # Summarize fan controller tuning context separately (read-only orientation).
    fan_context = {
        "distinct_from_bmc_protection": True,
        "controller_policy_mutated": False,
        "fan_policy_present": policy is not None,
    }
    if policy is not None:
        fan_context["policy_targets"] = copy.deepcopy(policy.get("targets"))

    return {
        "domain": "bmc_protection_threshold",
        "advisory_only": True,
        "device_write_allowed": False,
        "status": status,
        "human_only": human_only,
        "sensor_id": sensor_id,
        "sensor_name": sensor_name,
        "kind": kind,
        "current_threshold": {
            "present": obs_present,
            "value": obs_value,
            "unit": obs_unit_raw,
            "canonical_unit": obs_unit,
            "measured_value": measured_value,
            "source": obs.get("source"),
            "firmware_time": obs.get("firmware_time"),
        },
        "prior_threshold": {
            "sensor_id": prior.get("sensor_id") if prior else None,
            "kind": prior.get("kind") if prior else None,
            "value": _finite_number(prior.get("value")) if prior else None,
            "unit": prior.get("unit") if prior else None,
        } if prior is not None else None,
        "vendor_range": {
            "reviewed": bool(vrange.get("reviewed")) if vrange else False,
            "min": range_min,
            "max": range_max,
            "unit": range_unit_raw,
            "canonical_unit": range_unit,
            "source": vrange.get("source") if vrange else None,
        } if vrange is not None else None,
        "active_alarms": active_alarm_list,
        "fan_changed": bool(fan_changed),
        "controller_tuning_context": fan_context,
        "suppression_reasons": suppressions,
        "proposed_advice": advice,
    }
