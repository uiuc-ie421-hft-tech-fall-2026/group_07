# ADM07 — Isolated Sensitive Service Policy Plans

Offline planning model in `services/kvm-hub/service_policy_plan.py` (tested by
`tests/test_service_policy_plan.py`). All plans are **disabled by default**
(`execution_enabled: false`, `mode: "plan_only"`) and carry no live BMC write
hooks.

## Design Invariants

1. **One capability per claim** — every plan targets exactly one of the eight
   sensitive service surfaces; multi-capability proposals are rejected.
2. **Verified prerequisites** — planning requires `targets.allows(target, "full")`,
   a supported management channel, a verified local administrator recovery path,
   and a fresh PAR08/inventory snapshot (`evidence.present == true`). Without
   sufficient evidence, the capability stays `unavailable`.
3. **Unknown firmware stays unsupported** — firmware strings outside
   `SUPPORTED_FIRMWARE` are rejected with `unsupported_firmware`. Capabilities not
   proven on a known firmware family remain `unavailable`.
4. **No weaker security or lockout** — disabling TLS/SSL redirect, enabling
   cleartext HTTP or SNMPv1/v2c, expanding KCS privileges, disabling lockout or
   RMCP+, removing the last recoverable administration path, or submitting
   overlapping/contradictory ordered access rules are blocked.
5. **No secrets, no mutation** — secret keys (`password`, `bind_password`,
   `snmp_community`, `token`, etc.) are rejected and stripped from diffs, and
   caller configuration snapshots are never mutated.

## Coverage / Deferral Decisions and Rollback Boundaries

| Capability | Decision | Supported Firmware (Plan Only) | Safe Rollback Boundary |
|---|---|---|---|
| `directory_providers` | **Defer write** | `supermicro_x9_aten`, `supermicro_x10_aten`, `redfish_standard`, `dell_idrac` | Preserve a verified local administrator account and out-of-band console; rollback disables only the targeted external provider without altering local accounts. |
| `access_lists` | **Defer write** | `supermicro_x9_aten`, `supermicro_x10_aten`, `redfish_standard` | Require a second verified out-of-band or physical console recovery path before any edit; rollback restores the prior ordered rule table atomically. |
| `ports` | **Defer write** | `supermicro_x9_aten`, `supermicro_x10_aten`, `redfish_standard`, `dell_idrac` | Require an independent IPMI LAN or local console recovery path; rollback restores prior port bindings and TLS redirect state. |
| `dynamic_dns` | **Defer write** | `supermicro_x10_aten`, `redfish_standard` | Disable Dynamic DNS registration and verify static management endpoint reachability remains unchanged. |
| `snmp` | **Defer write** | `supermicro_x9_aten`, `supermicro_x10_aten`, `redfish_standard`, `dell_idrac` | Disable SNMP listener or revert to SNMPv3 `authPriv`-only state without touching core IPMI/Redfish management. |
| `kcs` | **Defer write** | `supermicro_x10_aten` | Keep volatile and non-volatile KCS channel access independent; rollback requires an out-of-band IPMI/Redfish session and never relies solely on host KCS. |
| `ssdp` | **Defer write** | `supermicro_x10_aten`, `redfish_standard`, `dell_idrac` | Toggle SSDP discovery off via `ManagerNetworkProtocol` without affecting authenticated HTTPS/Redfish sessions. |
| `vendor_auth_policy` | **Defer write** | `supermicro_x9_aten`, `supermicro_x10_aten` | Require verified local console recovery before tightening lockout or cipher policies; rollback restores prior IPMI cipher and lockout values. |

## Verification Scope

Offline unit tests only (`tests/test_service_policy_plan.py`) using fictional
policy fixtures. No live BMC write path, deployment, or hardware verification
is claimed.
