# ADM10: Reset Scope Separation & Simulated Maintenance Plan

Status: Offline model and tests implemented (`services/kvm-hub/reset_scope_plan.py`, `tests/test_reset_scope_plan.py`). No live reset handler is wired to this planner; all plans are simulated (`simulated=True`, `executable=False`).

## Why Reset Scopes Are Separated

A stuck console viewer, a wedged hub WebSocket bridge, an unresponsive BMC controller, and a hung host operating system have completely different blast radii. Substituting a broader reset when a narrower subsystem reset is unavailable or unacknowledged can drop virtual media, interrupt fan telemetry, or crash a running server.

`reset_scope_plan.py` enforces four distinct scopes with zero automatic fallback or escalation.

## Scope & Affected Services Matrix

| Scope | Allowed Modes | Affected Services | Explicitly Unaffected Services | Required Observer | Recovery Condition |
|---|---|---|---|---|---|
| `ikvm_viewer` | `soft` | `bmc_video_sessions`, `ikvm_hid_sessions`, `aten_virtual_media_sessions` | `bmc_network`, `bmc_fan_control`, `serial_sol`, `host_os`, `host_power` | `bmc_health_probe` | `ikvm_service_responsive_and_video_handshake_ok` |
| `console_bridge` | `restart` | `hub_ws_console_viewers`, `bridge_hid_state` | `bmc_controller`, `bmc_virtual_media`, `bmc_fan_control`, `serial_sol`, `host_os`, `host_power` | `hub_service_monitor` | `bridge_unit_active_and_ws_ready` |
| `bmc_controller` | `warm`, `cold` | `bmc_video_sessions`, `ikvm_hid_sessions`, `bmc_virtual_media`, `ipmi_redfish_polls`, `bmc_fan_telemetry`, `serial_sol`, `bmc_web_sessions` | `host_os`, `host_power` | `independent_hub_monitor` | `bmc_reachable_identity_verified_and_fans_healthy` |
| `host` | `graceful`, `hard` | `host_os`, `host_workloads`, `host_storage_mounts`, `active_console_sessions`, `virtual_media_boot_state` | `bmc_controller`, `bmc_network`, `hub_service_monitor` | `bmc_power_and_post_probe` | `host_power_on_and_post_or_os_heartbeat_confirmed` |

## Safety Invariants

1. **Zero automatic fallback**: If a target does not support `ikvm_viewer` reset (for example on a board generation without an independent iKVM reset endpoint), `plan_reset_maintenance()` returns `status="unavailable"` with `substituted_scope=None` and `fallback_allowed=False`. It never substitutes `bmc_controller` or `host`.
2. **Explicit observer and recovery gates**: Every scope names an independent observer and a recovery path. If either is unavailable, the plan returns `status="blocked"`.
3. **Active session and remote media enumeration**: Active console viewers and mounted remote media are filtered strictly by scope so operators see the exact sessions/media at risk. Unacknowledged interruptions block the plan; explicitly acknowledged interruptions downgrade the plan to `requires_attention` while remaining non-executable.
4. **Lost acknowledgement stays `unknown`**: In `evaluate_reset_outcome()`, an `ack_timeout`, `ack_lost`, or `connection_dropped` transport event produces `outcome="unknown"` with `requires_readback=True`, `escalate_to=None`, and `fallback_triggered=False`.
5. **Identity-checked recovery readback**: `outcome="recovered"` is only returned when the expected observer is available, reports a non-stale readback for the exact `target_id`, and confirms the scope's `recovery_condition` is met and healthy.
