# BMC Alert Destination and PEF Edit Preview Model (ADM05)

`services/kvm-hub/alert_pef_plan.py` implements the offline preview model for
plan card **ADM05** (`plans/AGENT-TASKS-2026-12-19.md#adm05`). It resolves
proposed single-slot destination, policy, and PEF filter edits against a PAR05
reviewed snapshot (`services/kvm-mcp/alert_inventory.py`) without mutating the
snapshot, sending external messages, or dispatching any live BMC write.

## Separation of Previews

1. **Destination preview (`preview_destination_edit`)** — Models `add`,
   `change`, or `delete` for one destination slot. Classifies slots as
   `absent`, `empty`, `occupied_disabled`, or `occupied_enabled`, computes
   `reference_count` and `referencing_policies` before removal or disablement,
   and blocks deletions or disablements that would leave active policies
   dangling.
2. **PEF policy preview (`preview_policy_edit`)** — Models `add`, `change`, or
   `delete` for one policy slot. Verifies the target destination slot is
   configured and enabled (when enabling the policy) and blocks deleting the
   last enabled policy of a policy set still referenced by a filter.
3. **PEF filter preview (`preview_filter_edit`)** — Models `add`, `change`, or
   `delete` for one event filter slot. Verifies the referenced `policy_set` has
   at least one enabled policy and rejects every disruptive or unknown action.

## Action Matrix: Hub Delivery vs. BMC Alert Configuration & Tests

| Action / Surface | Owner | ADM05 Preview Status | Sends External Messages? | Power / Host Impact |
|---|---|---|---|---|
| Hub monitor notification (`services/kvm-monitor/monitor.py` `Notifier`) | Hub monitor | Separate (`hub_monitor_notifications: separate`) | Yes (when configured on live hub; never invoked by ADM05) | None |
| BMC alert destination edit (`add` / `change` / `delete`) | BMC LAN/ATEN config | Reviewable preview only (`delivery: preview-only`) | No (`external_dispatch: false`) | None |
| BMC PEF policy edit (`add` / `change` / `delete`) | BMC PEF policy table | Reviewable preview only (`delivery: preview-only`) | No (`external_dispatch: false`) | None |
| BMC PEF filter with `alert` action | BMC PEF filter table | Reviewable preview only (`delivery: preview-only`) | No (`external_dispatch: false`) | None |
| BMC PEF filter with `power_off`, `reset`, `power_cycle`, `diagnostic_interrupt` | BMC PEF filter table | **Always denied** (`disruptive_action_disabled`) | No | Blocked by policy |
| BMC PEF filter with `oem_defined` or unknown action bits | BMC PEF filter table | **Always denied** (`unsupported_oem_action` / `unknown_action_flag`) | No | Unknown — blocked |
| BMC test alert (`send_test_alert.cgi` / IPMI `pef alert`) | BMC native alert path | **Out of scope / not modeled** | Never triggered from fixtures | None |

## Generation-Specific Enum Enforcement

- Supported generations: `supermicro_x9`, `supermicro_x10`, `generic_ipmi`.
- Any unknown generation, out-of-range slot, duplicate slot index, unknown
  field name, unknown destination type, unknown severity, or secret-shaped
  input (`snmp_community`, `password`, `mail_pwd`, etc.) is rejected.
- `validate_preview_approval` verifies principal, expiry, tamper-free
  `confirmation_digest`, and replay protection while keeping
  `external_dispatch: false`.

## Evidence Status

- **Offline fixture evidence only** (`tests/test_alert_pef_plan.py`). No
  external messages sent; not deployed or Live-verified on real hardware.
