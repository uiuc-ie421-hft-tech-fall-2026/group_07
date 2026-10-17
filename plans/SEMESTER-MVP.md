# Semester MVP Cut Line

If half the backlog dies, **this** still ships for evaluation. Everything else is Stretch or Research-only.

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
