# ADM12: Disruptive Maintenance Independent Decisions

Status: Offline decision briefs and metadata-only readiness validator implemented (`services/kvm-hub/maintenance_decisions.py`, `tests/test_maintenance_decisions.py`). No live updater, flasher, or reset handler is included.

## Decision Summary

All five disruptive maintenance operations remain **deferred** until each earns an independent human approval and its own dedicated implementation issue. None may be combined into a single updater or bundled with routine backup/restore flows.

| Operation | Decision | Compatible Boards | Entitlement Required | Authorized Operator | Expected Downtime | Recovery Medium | Future Issue Boundary |
|---|---|---|---|---|---|---|---|
| `factory_restore` | **Defer** | `X9DRi-F`, `X10DRU-i+` | No | `admin_with_physical_access` | 2-5 min BMC outage; host stays powered | `verified_adm11_private_backup_and_local_console` | One standalone issue for factory-restore dry-run and post-reset network/account recovery verification |
| `sdr_package` | **Defer** | `X9DRi-F`, `X10DRU-i+` | No | `admin_with_thermal_owner` | 1-3 min sensor/fan telemetry reset; fan handback required first | `archived_vendor_sdr_package_and_physical_bmc_access` | One standalone issue for read-only SDR revision diffing and fan-handback preflight |
| `bmc_firmware` | **Defer** | `X9DRi-F`, `X10DRU-i+` | No | `admin_with_physical_access` | 5-10 min full BMC flash/reboot; all OOB management offline | `verified_adm11_backup_plus_on_site_spi_or_dos_recovery_media` | One standalone issue for BMC firmware version inventory and staged checksum verification without flashing |
| `uefi_bios_update` | **Defer** | `X10DRU-i+` | Yes (`SFT-OOB-LIC`, `SFT-DCMS-SINGLE`) | `admin_with_physical_access` | 10-20 min host reboot/outage | `verified_bios_recovery_usb_and_physical_console` | One standalone issue for OOB BIOS license/image compatibility check without flashing |
| `license_activation` | **Defer** | `X10DRU-i+` | Yes (`SFT-OOB-LIC`, `SFT-DCMS-SINGLE`) | `admin_owner` | No host downtime; brief BMC entitlement refresh | `offline_vendor_license_receipt_and_bmc_mac_inventory` | One standalone issue for read-only license status inspection and MAC-binding metadata check |

## Per-Operation Design Briefs

### 1. Factory Restore (`factory_restore`)
- **Provenance**: Verified local administrator change record and matching ADM11 private backup digest.
- **Preservation choices**: `preserve_lan_config`, `preserve_users`, `full_wipe`.
- **Vendor support**: Supermicro IPMI/ATEN factory reset semantics vary between X9 and X10 firmware; preservation flags must be verified per generation before any write path is considered.

### 2. SDR Package Update (`sdr_package`)
- **Provenance**: Signed vendor SDR package with verified SHA-256 digest matching exact board revision.
- **Preservation choices**: `archive_prior_sdr_snapshot`, `preserve_fan_labels`.
- **Vendor support**: Mismatched SDR packages corrupt sensor scaling and fan protection thresholds.

### 3. BMC Firmware Update (`bmc_firmware`)
- **Provenance**: Official vendor firmware image with verified SHA-256 digest and vendor signature.
- **Preservation choices**: `preserve_configuration`, `preserve_sdr`, `preserve_ssl_cert`.
- **Vendor support**: Interrupted BMC flashing can brick out-of-band management and requires physical recovery.

### 4. Licensed UEFI BIOS Update (`uefi_bios_update`)
- **Provenance**: Official vendor UEFI BIOS image with verified SHA-256 digest, vendor signature, and board-revision match.
- **Preservation choices**: `preserve_smbios`, `preserve_nvram_settings`, `reset_cmos_defaults`.
- **Vendor support**: Supermicro OOB BIOS updates require an active `SFT-OOB-LIC` or `SFT-DCMS-SINGLE` license on X10+.

### 5. License Activation (`license_activation`)
- **Provenance**: Vendor-issued MAC-bound license key receipt with verified entitlement provenance (license keys are never committed to the public repository).
- **Preservation choices**: `retain_existing_bmc_config`.
- **Vendor support**: Supermicro OOB license keys are bound to the BMC MAC address and are non-transferable across boards.

## Metadata Readiness Gates

`validate_maintenance_readiness(operation, record)` blocks readiness whenever any of the following fail:
1. Wrong or incompatible board (`incompatible_board`)
2. Unknown or unverified provenance (`unknown_or_unverified_provenance`)
3. Missing or unsupported license/entitlement (`missing_or_unsupported_entitlement`)
4. Interrupted or unreconciled prior operation (`interrupted_prior_operation`)
5. Missing/unverified recovery medium or authorized recovery operator (`missing_recovery_medium`, `missing_authorized_operator`)
6. Missing or invalid preservation choices (`invalid_or_missing_preservation_choices`)
7. Missing, self-issued, or cross-operation independent approval (`independent_approval_required`, `self_approval_forbidden`, `approval_operation_mismatch`)

Even when all checks and independent approval succeed, the output remains strictly non-executable (`executable=False`, `creates_update_action=False`, `creates_reset_action=False`).
