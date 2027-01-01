# ADM11: Troubleshooting Bundle & Configuration Backup Scope

Status: Offline model and tests implemented (`services/kvm-hub/backup_bundle_plan.py`, `tests/test_backup_bundle_plan.py`). All exports, manifest checks, and action plans are offline and non-applying (`applied=False`, `executable=False`).

## Separation of Concerns

Troubleshooting data and private BMC configuration backups have opposite sharing rules:
- A **redacted diagnostic export** is safe to inspect or attach to an issue because it contains only allowlisted health metadata and zero credentials or private configuration. It confers **no restore authority**.
- A **private configuration backup** is encrypted, board-bound, integrity-checked, and never mixed into diagnostic exports.
- **Event logging enablement**, **diagnostic export**, **private configuration backup**, **configuration restore**, and **factory defaults** are modeled as five separate actions that cannot be bundled together.

## Export Inventory

### Diagnostic Export Allowlist (`DIAGNOSTIC_FIELD_ALLOWLIST`)

| Field | Purpose | Private / Credential Data |
|---|---|---|
| `board_identity` | Identifies motherboard model/revision | No |
| `firmware_version` | Identifies BMC firmware version | No |
| `schema_version` | Pins export schema (`1.0`) | No |
| `power_state` | Current chassis power state | No |
| `sensor_summary` | Bounded sensor reading summary | No |
| `sel_summary` | Event log count/severity summary | No |
| `fan_mode_summary` | Observed fan control mode | No |
| `service_health` | Hub/sidecar unit health | No |
| `network_summary` | Non-secret network flags (DHCP/VLAN) | No (nested credential keys rejected) |
| `collected_at` | Collection timestamp | No |

### Redacted & Private-Backup-Only Fields (`DEFAULT_SENSITIVE_FIELD_POLICY`)

- **Always redacted from diagnostic exports**: `bmc_passwords`, `ipmi_user_hashes`, `tls_private_keys`, `snmp_communities`, `ldap_bind_secret`, `smtp_password`, `session_tokens`, `private_config_blob`.
- **Restricted to private encrypted configuration backups**: `bmc_accounts_config`, `network_static_config`, `alert_destinations_config`, `bios_cmos_profile`, `fan_policy_config`, `private_config_blob`.
- **Fail-closed rule**: Any snapshot field not present in `DIAGNOSTIC_FIELD_ALLOWLIST` or the declared sensitive-field policy causes `export_redacted_diagnostic()` to reject the entire export (`unclassified_private_fields`).

## Recovery Prerequisites

Before a private backup archive can even enter human restore review:
1. `schema_version` must be in `SUPPORTED_SCHEMA_VERSIONS` (`1.0`).
2. `board_identity` must match the target board exactly (`board_mismatch` rejects cross-board restores).
3. `firmware_version` must be recorded and non-empty.
4. A valid sensitive-field policy must be supplied (`missing_sensitive_field_policy` rejects).
5. The archive must be marked encrypted (`encrypted=True`) and free of plaintext credentials or unclassified fields.
6. Every expected manifest member must be present in the archive listing with an exact byte `size` and `sha256` digest match; partial archives and unexpected extra members are rejected.
7. `plan_bundle_action("config_restore", ...)` additionally requires `restore_approved=True` and rejects any `diagnostic_export` artifact.

## Restore Exclusions

Even a verified private backup manifest explicitly excludes:
- `live_session_tokens` (ephemeral active logins)
- `ephemeral_sel_entries` (historical event logs)
- `tls_private_keys_without_rotation` (certificate rotation stays in ADM04)
- `factory_defaults_reset` (disruptive reset stays in ADM12)
