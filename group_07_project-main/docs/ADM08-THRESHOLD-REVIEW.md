# ADM08 — Advisory Sensor Threshold Comparison

Offline advisory comparison model in `services/kvm-hub/threshold_review.py`
(tested by `tests/test_threshold_review.py`). Keeps **BMC protective
thresholds** (hardware/firmware warning, critical, and non-recoverable limits
from PAR09 `threshold_inventory.py`) strictly separate from **fan-controller
tuning** (`services/kvm-bmc/fans.py`).

## Separation of Concerns

- **Controller tuning** adjusts hub-side fan target curves within bounded
  margins below BMC critical limits.
- **BMC protection thresholds** are hardware safety limits owned by the BMC
  firmware. `threshold_review.py` is strictly advisory (`advisory_only: true`,
  `device_write_allowed: false`) and never mutates stored BMC values or fan
  policy state.

## Advisory Decision Table

| Condition | Result `status` | Actionable Advice | Suppression / Reason Code |
|---|---|---|---|
| Observed threshold & proposed value match unit, identity, prior state, reviewed vendor range, no alarms, unchanged fan | `advisory_review` | `true` (human review still required; no write) | None |
| Observed threshold within reviewed vendor range, no change proposed | `within_vendor_range` | `false` | None |
| Observed threshold outside reviewed vendor range | `out_of_vendor_range` | `false` | Human hardware verification required |
| Missing or incompatible unit (e.g. `degrees F` vs `Cel`) | `suppressed` | `false` | `missing_or_unknown_unit` / `incompatible_unit` |
| Absent or unreviewed vendor range (`reviewed != true`) | `suppressed` | `false` | `missing_vendor_range` / `invalid_vendor_range` |
| Missing prior state or changed `sensor_id` | `suppressed` | `false` | `missing_prior_state` / `sensor_identity_changed` |
| Active thermal, fan, or threshold alarm | `suppressed` | `false` | `active_alarm` |
| Fan hardware or zone mapping changed (`fan_changed=true`) | `suppressed` | `false` | `fan_configuration_changed` |
| Proposed value outside reviewed vendor range or non-finite | `suppressed` | `false` | `out_of_bounds` |
| Missing observed threshold (`present=false`) | `suppressed` | `false` | `missing_observed_threshold` (never substitutes `measured_value`) |

## Explicit Human-Only Cases

The following cases are always marked `human_only: true` and must never be
automated or silently applied:

1. Any `upper_critical`, `upper_non_recoverable`, `lower_critical`, or
   `lower_non_recoverable` threshold review.
2. Any observed threshold already outside the reviewed vendor range.
3. Any suppressed comparison (unit mismatch, missing vendor range, active
   alarm, sensor identity change, or fan hardware change).
4. Any actual write to BMC SDR/Redfish thresholds — out of scope for ADM08.

## Verification Scope

Offline unit tests only (`tests/test_threshold_review.py`). No live BMC
threshold write, fan-policy mutation, deployment, or hardware verification is
claimed.
