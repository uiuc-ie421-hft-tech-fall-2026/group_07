# Semester MVP Cut Line

If half the backlog dies, **this** still ships for evaluation. Everything else is Stretch or Research-only.

**Scope note (2026-11-16).** The product is a general server management hub, not only recovery, and the platform is now an Orange Pi 4 Pro hub with a Raspberry Pi 3B+ capture node and a Pico input emulator ([ARCHITECTURE.md](ARCHITECTURE.md), [BOM-AND-PORTS.md](BOM-AND-PORTS.md)). The MVP rows below are unchanged; the platform rows that follow are what they now depend on. Whether those are inside the evaluation cut line is a team decision that this file does not yet record.

## Platform bring-up (prerequisite for demonstrating the MVP on the new hardware)

| ID | Deliverable | Blocks |
|---|---|---|
| P1 | Hub runs kvm-web, Caddy, MediaMTX and netboot on the Orange Pi 4 Pro; installer and service units no longer assume a Raspberry Pi | All |
| P2 | Capture node publishes VGA→HDMI→CSI video to the hub; heartbeat and snapshot derived on the hub | M5, M7 |
| P3 | Pico firmware and the hub's UART HID transport replace `/dev/hidg0` | M5 |
| P4 | Motherboard pins on the chosen board, with release-on-silence | M2 |
| P5 | Dedicated hub interfaces for BMC, boot network and capture node, with forwarding off | M3, M6 |

## Direction beyond the MVP

| ID | Deliverable | Notes |
|---|---|---|
| D1 | BMC as the preferred control path: power, then remote console and virtual media where the vendor allows | Extends M6, which is read-only telemetry today |
| D2 | Hub-side monitor and notification channel so alerts reach someone without the console open | Built: `kvm-monitor` with webhook (JSON, Slack, Discord, ntfy) and email; see `group_07_project-main/docs/MONITOR.md` |
| D3 | Agent performs routine, reversible tasks unattended; destructive ones stay gated | Extends M7 |
| D4 | Fan policy and tuning over the BMC with thermal protection preserved | Built, and merged into `main` in 69861ae: adaptive per-zone control in the BMC sidecar with advise-only default, fan commands through the shared BMC drivers (Supermicro X9 and X10 to X12, Dell iDRAC 7/8; 0b62b79) and hand-back failsafes; see `group_07_project-main/docs/FANS.md`. The controller reads temperatures only from the sidecar's Redfish snapshot, so it cannot run on an X9, which has no Redfish; the hub's X9 test board (firmware 3.19) also refuses the X9 duty write (50be2e0). Not yet run on the X10DRU BMC. |

## MVP (must ship)

| ID | Deliverable | Plans |
|---|---|---|
| M1 | TLS + login + audit on mutating APIs; `/control` auth | 4 |
| M2 | GPIO reset + power state (LED) + CMOS clear with interlock + confirm_token | 3, 4 |
| M3 | PXE/iPXE + HTTP catalog (`/api/boot-images`) on one `BOOT_IFACE` | 1, BOM |
| M4 | At least one RAM rescue image + one path to persistent netdisk (NFS **or** iSCSI) on NVMe if available | 1, 7 |
| M5 | GUI overhaul: video+HID parity, Control/Boot/Media tabs, audit dock | 13 |
| M6 | BMC power + sensors + SEL **if** server BMC present; else capability off | 2 |
| M7 | Agent: observe → triage → one non-destructive playbook + approval gate for CMOS | 5, 11 |
| M8 | Eval: TTR for 2 injected faults; agent triage first-test correctness on those | README eval |

## Stretch (demo if time)

| ID | Deliverable |
|---|---|
| S1 | USB-NCM profile / cable-free PXE |
| S2 | Redfish dump + fan thermal policy |
| S3 | CAD SVG + memory finding highlight |
| S4 | USB thermal preview |
| S5 | 5G + WireGuard failover |
| S6 | Agent remote VLM |
| S7 | BIOS optimize mode |
| S8 | `/site` rack map |
| S9 | Dual LUN / ACM gadget extras |

## Research-only (write findings, no ship gate)

| ID | Topic |
|---|---|
| R1 | Chip sparing / PPR map-out |
| R2 | JTAG-as-gadget (expect defer) |
| R3 | Android IR emulator |
| R4 | Datacenter science primer (docs; do when writing report) |

## Tagging rule

Every success-criterion checkbox in feature READMEs should be read as:

- Listed under MVP table above → binding
- Otherwise → Stretch or Research unless explicitly promoted in this file
