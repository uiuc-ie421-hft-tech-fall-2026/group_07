# IE 421 FA26 — Master Implementation Plans

Implementation guides for the **Out-of-Band Remote Recovery Platform**, extending `group_05_project-main/`.

## Read first (contracts)

| Doc | Role |
|---|---|
| **[API-CATALOG.md](API-CATALOG.md)** | Frozen REST/WS contracts — wins on conflict |
| **[ARCHITECTURE.md](ARCHITECTURE.md)** | Caddy + kvm-web auth/proxy — locked |
| **[SEMESTER-MVP.md](SEMESTER-MVP.md)** | What must ship vs stretch/research |
| **[BOM-AND-PORTS.md](BOM-AND-PORTS.md)** | Pi port math / reduced cabling |
| [ADVERSARIAL-AUDIT.md](ADVERSARIAL-AUDIT.md) | Review findings + remediation status |
| [ALTERNATE-PARALLEL-DASHBOARD-PLAN.md](ALTERNATE-PARALLEL-DASHBOARD-PLAN.md) | Alternate dashboard scope, dependency order, and parallel delivery waves |

Each feature folder: `README.md`, topic docs, **`IMPLEMENTATION.md`**.

---

## Baseline (historical copy on the `hardware` branch)

This is the plan as of the October integration. The software and its current
status live on `main`: see `plans/README.md` and `plans/IMPLEMENTATION-STATUS.md`
there, which link each capability to the commit that added it and its tests.

| Capability | Status on `main` | Canonical path |
|---|---|---|
| HDMI → WHEP | Done | MediaMTX |
| HID | Done | **`WS /control`** |
| USB media | Done | `/api/files`, `/api/upload`, `/api/mount_file`, `/api/delete` |
| NBD | Done | `/api/drives`, `/api/mount`, `/api/unmount`, `WS /ws/client` |
| Power pulse | Done | empty-body `/api/power` → GPIO pulse |
| Auth / TLS / audit | Done | `/api/auth/login`, `/api/auth/logout`, `/api/audit`; TLS at Caddy |
| Netboot catalog | Done | `/api/boot-images`, `PATCH /api/netboot` (not `/api/files`) |

---

## Plan index

### Core

| # | Feature | Guide |
|---|---|---|
| 1 | Network Boot | [01-network-boot/](01-network-boot/) |
| 2 | BMC Management | [02-management-integration/](02-management-integration/) |
| 3 | BIOS-Level GPIO | [03-bios-level-control/](03-bios-level-control/) |
| 4 | Security & Uplink | [04-connectivity-security-interface/](04-connectivity-security-interface/) |
| 5 | Agentic Maintenance | [05-agentic-maintenance/](05-agentic-maintenance/) |

### Extended

| # | Feature | Guide |
|---|---|---|
| 6 | USB gadget extensions | [06-usb-gadget-extensions/](06-usb-gadget-extensions/) |
| 7 | Diskless NFS/iSCSI + NVMe | [07-diskless-netboot/](07-diskless-netboot/) |
| 8 | Memory diagnostics | [08-memory-diagnostics/](08-memory-diagnostics/) |
| 9 | Telemetry / thermal / CAD | [09-telemetry-thermal-cad/](09-telemetry-thermal-cad/) |
| 10 | BMC deep dive / fans | [10-bmc-deep-dive/](10-bmc-deep-dive/) |
| 11 | Triage-first + BIOS optimize | [11-agentic-triage-bios/](11-agentic-triage-bios/) |
| 12 | Datacenter science | [12-datacenter-science/](12-datacenter-science/) |
| 13 | Frontend / GUI | [13-frontend-gui/](13-frontend-gui/) |

---

## Build order (MVP-aware)

```
13 GUI M0 parity (/control, /api/files, legacy power)
4  Auth + Caddy + audit + /control gate     ── 13 M1
3  Reset / LED state / CMOS+confirm_token
1  PXE + /api/boot-images + PATCH /api/netboot ── 13 M2 Boot/Media
7  NFS or iSCSI on NVMe (if BOM allows)
2  BMC if hardware present (else cap=false) ── 13 M3 partial
5+11 Triage agent + one playbook            ── 13 M4
Stretch: 6 NCM, 8–10 CAD/fans/thermal, 5G, site map
```

Full vision order without cuts remains in git history of this file’s earlier revision; **execute SEMESTER-MVP first**.

The sequence above is the original plan. The [alternate parallel dashboard plan](ALTERNATE-PARALLEL-DASHBOARD-PLAN.md) records a separate delivery option, including its explicit scope differences; it does not replace this baseline.

---

## Evaluation hooks

- Platform TTR; boot-mode load; eth vs optional 5G/NCM
- Agent: first-test correctness after triage; gated CMOS
- GUI: recover without legacy settings-only drawer
