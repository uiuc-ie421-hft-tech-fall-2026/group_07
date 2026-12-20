# IE 421 FA26 — Master Implementation Plans

Implementation guides for the **server management hub**, extending `group_07_project-main/`. It began as the Out-of-Band Remote Recovery Platform; recovery is now one job of a hub meant for everyday management, with an agent that handles routine work and alerts on exceptions. The platform is an Orange Pi 4 Pro hub with a Raspberry Pi 3B+ capture node and a Pico input emulator. Feature folders written before 2026-11-16 still say "the Pi" and assume one Raspberry Pi 4 with a USB gadget; read them with [ARCHITECTURE.md](ARCHITECTURE.md) and [BOM-AND-PORTS.md](BOM-AND-PORTS.md), which win on hardware questions.

## Winter break review · 2026-12-19 UTC

| Start here | Use it for |
|---|---|
| [12-hour apartment checklist](MANUAL-CHECKLIST-2026-12-19.md) | What to physically fit, cable, label and verify. [Motherboard button wiring and isolation](MANUAL-CHECKLIST-2026-12-19.md#gpio) includes the Orange Pi header and disconnected bench checks. |
| [Manual software and owner acceptance](REMOTE-ACCEPTANCE-2026-12-19.md) | R01–R14 after the apartment prerequisites. Access, startup, optional equipment, recovery, trials that need an observer and owner decisions. |
| [Project progress](PROJECT-PROGRESS-2026-12-19.md) | Human summary of the semester goals, actual Pi release, open issues and first assignments |
| [Software and feature assignments](AGENT-TASKS-2026-12-19.md) | 149 scoped task briefs grouped by functionality, with dependencies, verification and handoffs |
| [Specific agent instructions](AGENT-TASKS-SPECIFIC-2026-12-19.md) | The same 149 IDs with code entry points, a small first change, concrete fixtures and expected results. Open the matching card before implementation. |
| [AG01 playbook target contract](AG01-PLAYBOOK-TARGET-CONTRACT-2026-12-19.md) | Proposed additive server binding, endpoint drift behavior and synthetic request/response cases; handler implementation remains AG02. |
| [Feature map](FEATURE-MAP-2026-12-19.md) | Trace the original 13 features, later targets and issue registers to assignments and acceptance checks |
| [Hardware branch backlog](HARDWARE-CHECKLIST-2026-12-19.md) | Secondary CAD, PCB, selector and fabrication work, including all 22 chassis measurement holds |

Read and maintain the affected entries alongside both consolidated status ledgers under [AGENTS.md](../AGENTS.md#reading-and-maintaining-the-plans). GitHub Issues records ownership. The short and detailed task lists describe one backlog.

## Read first (contracts)

| Doc | Role |
|---|---|
| **[API-CATALOG.md](API-CATALOG.md)** | Frozen REST/WS contracts — wins on conflict |
| **[ARCHITECTURE.md](ARCHITECTURE.md)** | Hub and peripheral topology, control paths; Caddy + kvm-web auth/proxy (locked) |
| **[SEMESTER-MVP.md](SEMESTER-MVP.md)** | What must ship vs stretch/research |
| [IMPLEMENTATION-STATUS.md](IMPLEMENTATION-STATUS.md) | Current branch inventory, missing MVP features, and integration order |
| [VERIFICATION-2026-12-08.md](VERIFICATION-2026-12-08.md) | Live Orange Pi checks and Feature 1–13 acceptance gaps |
| [X10-LIVE-VERIFICATION-2026-12-18.md](X10-LIVE-VERIFICATION-2026-12-18.md) | Dated X10 fan, media, screenshot, console transport, and image-boot evidence, including the approved live acceptance pass and remaining checks for issue #4 |
| [IPMI-CONSOLE-PARITY-2026-12-18.md](IPMI-CONSOLE-PARITY-2026-12-18.md) | Supermicro ATEN console capability/endpoint inventory, product coverage matrix, first backend parity slice, and remaining slices for issue #18 |
| [EXPERIMENT-LOOP-2026-12-19.md](EXPERIMENT-LOOP-2026-12-19.md) | The measurement experiment loop design: benchmark runs, noise-aware before/after comparison, and the slices that close BIOS optimization's core gap |
| [RECOVERY-EVIDENCE-2026-12-19.md](RECOVERY-EVIDENCE-2026-12-19.md) | AG05 fake-clock evidence for incomplete recovery prerequisites and approval-time target drift. |
| [REL09-HEALTH-CHECK-2026-12-19.md](REL09-HEALTH-CHECK-2026-12-19.md) | Offline core, optional and startup-state fixtures for the proposed post-deploy checklist. |
| [RELEASE-CANDIDATE-2026-12-20.md](RELEASE-CANDIDATE-2026-12-20.md) | RUN02 candidate-only R02 change sheet for `de1bbb2` to `abd7b40`; activation remains unapproved and live unit state must be prefilled by the operator. |
| [HARDWARE-TEST-PLAN.md](HARDWARE-TEST-PLAN.md) | Targets vs. what has been tested, a table of every software component and its gaps, a step-by-step hardware test for each untested path, and everything still missing |
| [SCOPE-VS-IMPLEMENTATION-2026-12-17.md](SCOPE-VS-IMPLEMENTATION-2026-12-17.md) | Every originally intended feature (MVP, platform, direction, stretch, research) mapped to its current degree of implementation |
| [OUTLINE-VS-IMPLEMENTATION-2026-12-17.md](OUTLINE-VS-IMPLEMENTATION-2026-12-17.md) | The original 13-feature outline scored criterion by criterion, plus goals added after the outline and their status |
| [KVM-ISSUES-2026-12-16.md](KVM-ISSUES-2026-12-16.md) | Dated multi-target console and software issue register with its verification record; read it as a snapshot, not current status |
| [WORKSPACE_REVIEW-2026-12-08.md](WORKSPACE_REVIEW-2026-12-08.md) | Dated workspace review of the legacy and Pi-integration software snapshots plus the then-current hardware checkout |
| [USB NCM compatibility](06-usb-gadget-extensions/NCM-COMPATIBILITY-2026-12-18.md) | Firmware and Linux evidence for X9 and X10, endpoint budget and boot acceptance |
| [USER-TODO.md](USER-TODO.md) | What only a person can do next: passwords, X9 settings, network, parts and decisions, after the 2026-12-15 test pass |
| **[BOM-AND-PORTS.md](BOM-AND-PORTS.md)** | Hub, capture node and Pico ports; port math; open hardware decisions |
| [ADVERSARIAL-AUDIT.md](ADVERSARIAL-AUDIT.md) | Review findings + remediation status |
| [ALTERNATE-PARALLEL-DASHBOARD-PLAN.md](ALTERNATE-PARALLEL-DASHBOARD-PLAN.md) | Alternate dashboard scope, dependency order, and parallel delivery waves |

Each feature folder: `README.md`, topic docs, **`IMPLEMENTATION.md`**.

---

## Baseline (built on `main`)

| Capability | Status | Canonical path | Since | Tests |
|---|---|---|---|---|
| HDMI → WHEP | Done | MediaMTX | prototype | `make test-frontend` |
| HID | Done | **`WS /control`** | prototype | `make test-kvm-api`, `make test-frontend` |
| USB media | Done | `/api/files`, `/api/upload`, `/api/mount_file`, `/api/delete` | prototype | `make test-upload`, `make test-kvm-api` |
| NBD | Done | `/api/drives`, `/api/mount`, `/api/unmount`, `WS /ws/client` | prototype | `make test-kvm-api` |
| Power pulse | Done | empty-body `/api/power` → GPIO pulse | prototype | `make test-kvm-api`, `make test-system` |
| Auth / TLS / audit | Done | `/api/auth/login`, `/api/auth/logout`, `/api/audit`; TLS at Caddy | 18ac4cb; Caddy TLS 55551cc | `make test-integration`, `make test-system`, `make test-audit`; no test covers Caddy's TLS |
| Netboot catalog | Done | `/api/boot-images`, `PATCH /api/netboot` (not `/api/files`) | 7d7c1b5; PATCH 5c24d43 | `make test-netboot`, `make test-netboot-toggle` |

Done means the code is on `main` and the named targets test it; hardware acceptance is tracked in [IMPLEMENTATION-STATUS.md](IMPLEMENTATION-STATUS.md) and [VERIFICATION-2026-12-08.md](VERIFICATION-2026-12-08.md). Since gives the commit that added the capability; prototype means the previous semester's code, imported in 5e9b47d on 2026-10-13.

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
