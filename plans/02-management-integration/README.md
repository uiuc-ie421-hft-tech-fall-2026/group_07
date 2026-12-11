# Feature 2 — Management Integration (BMC)

**Science hook:** A separate management controller can report observations when the host OS is down; see the [datacenter science primer](../../group_05_project-main/docs/datacenter-science.md).

> **Platform note (2026-11-16):** written for a single Raspberry Pi 4. The platform is now an Orange Pi 4 Pro hub with a Raspberry Pi 3B+ capture node and a Pico input emulator; see [ARCHITECTURE.md](../ARCHITECTURE.md) and [BOM-AND-PORTS.md](../BOM-AND-PORTS.md). The BMC is now the preferred control path when present, not an optional extra.

**Proposal goal:** Connect a second isolated link to the BMC for power state, sensor telemetry, event logs, serial/virtual console, and SMBIOS inventory. Use BMC virtual console as backup display/input if HDMI capture fails.

**Baseline gap:** Prototype power control is GPIO-only (`POWER_PIN` + `pinctrl`). No IPMI/Redfish client, no sensor ingestion, no serial console path.

## Sub-plans

| Doc | Scope |
|---|---|
| [01-bmc-connectivity-power.md](01-bmc-connectivity-power.md) | Link isolation, IPMI/Redfish client, power/reset via BMC |
| [02-telemetry-logs-console.md](02-telemetry-logs-console.md) | Sensors, SEL/event logs, SOL / virtual console fallback |
| [03-smbios-inventory.md](03-smbios-inventory.md) | Per-machine inventory from utility images + BMC |

## Success criteria

- [ ] Read power state and issue power on/off/cycle/reset over BMC without GPIO
- [ ] Stream or poll sensors (temp, fans, voltage) into the dashboard
- [ ] Fetch BMC event log / SEL entries
- [ ] Serial-over-LAN (or Redfish serial) available in UI
- [ ] If HDMI path fails, engineer can fall back to BMC virtual console
- [ ] Inventory record per machine (serials, FW version, CPU/DIMM topology)

## Dependencies

- Target with BMC (server-class board for eval)
- Second Ethernet (USB NIC acceptable) on Pi
- Feature 4 for authenticated APIs and audit of power actions
- Complements Feature 3 GPIO (GPIO remains for boards without BMC / CMOS / LED sense)

## Design principle

Prefer **Redfish** where available; keep **IPMI 2.0** (freeipmi / ipmitool) as fallback. Abstract behind a `BmcClient` interface so the UI and agent do not care which transport is used.

**Related (extended):** [10-bmc-deep-dive](../10-bmc-deep-dive/) (ipmitool remote hosts, Redfish schema dumps, fan max-on-boot policy), [09-telemetry-thermal-cad](../09-telemetry-thermal-cad/) (per-DIMM sensors + CAD).
