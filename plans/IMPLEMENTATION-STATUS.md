# Implementation status and integration order

Reviewed 2026-11-15 against `SEMESTER-MVP.md`, the alternate dashboard plan, and all remote branch tips. This is a code and documentation inventory, not a claim of hardware acceptance. `main` was then the original prototype; it now contains this work through the Pi integration branch (e6f04be).

| MVP | Code status | Remaining evidence or work |
|---|---|---|
| M1 TLS, login, audit, `/control` auth | Implemented on `integration/semester-mvp` (now on `main`) through auth, Caddy, and upload integration. | Run on a Pi with trusted TLS, verify WHEP and all mutation paths through the proxy. |
| M2 GPIO reset, LED state, CMOS interlock | Implemented on `feature/3-gpio-bios-control` and included in integration, now on `main`. | Confirm actual pinout, electrical isolation, LED polarity, and powered-on CMOS rejection on target hardware. |
| M3 PXE/iPXE and boot catalog | Authenticated catalog, isolated firmware asset listener, root-only service control helper, asynchronous `PATCH /api/netboot`, and operator toggle UI integrated on `codex/semester-platform`, now on `main`. | Verify service toggling, DHCP isolation, and BIOS/UEFI boots on target hardware. |
| M4 Alpine rescue and NFS work storage | Builder, NFS tooling, iPXE chain entry, asset serving, and a preparation-status API integrated. | Deploy bundle and NFS export on Pi, boot real target, verify marker after reboot. NVMe backing depends on hardware. |
| M5 Dashboard | Management console in the planned layout (top status bar, video stage, console beside it; drawer on narrow screens) with Overview, Control (power on/off/cycle, reset, confirmed CMOS clear), Boot with rescue-storage checks, Media, Inventory, Diagnose (EDAC-drafted memory findings, history, report) and Activity. A BMC tab appears when BMC is explicitly verified, or when `/hub/api/fleet` lists exactly one named server, whose health, sensors and events the tab then reads through the hub (c6c2f12). Implemented without a build step; see `group_05_project-main/docs/CONSOLE.md`. | The console renders in a browser on the hub ([VERIFICATION-2026-12-08.md](VERIFICATION-2026-12-08.md), M5); video from the capture node and HID parity are still unverified. Thermal, CAD/FRU and agent-approval views wait on their backends. The planned Vite/TypeScript migration is optional. |
| M6 BMC power, sensors, SEL | A read-only Redfish probe, optional loopback telemetry-cache sidecar, authenticated proxy, and capability-gated Monitoring view exist, with one-hour sensor trends. Power actions (`on`, `off`, `force_off`, `cycle`, `reset`) are implemented through Redfish behind an explicit `POWER_ACTIONS=1`, and the console uses them when available. Fan control (D4) computes per-zone duties from BMC temperatures, advises by default and can take over the fans through the shared BMC drivers (Supermicro X9 and X10 to X12, Dell iDRAC 7/8; 0b62b79) behind `FAN_CONTROL=1`. The hub uses the X9 over IPMI and ATEN; the Redfish probe has been tested only with fakes, the sidecar returns 503 there with its capability flag false, and fan control has software tests only ([VERIFICATION-2026-12-08.md](VERIFICATION-2026-12-08.md), S2, M6, D4). | Run the probe against the actual server, retain sanitized fixtures, then try one power action by hand before enabling them. Until verified, keep `KVM_BMC_VERIFIED=0` and report `bmc:false`. |
| M7 Triage agent and supervised playbook | A deterministic read-only recommendation prototype exists. The capture path publishes an atomic still image and an authenticated endpoint rejects stale images. A live read-only observation endpoint combines GPIO power LED state, video heartbeat and the latest recorded memory finding; the console adds BMC health and shows the suggested first test. | Build image interpretation, one non-destructive test/playbook, session state, takeover, and approval flow. |
| M8 Evaluation | A validated run-record scorer calculates TTR and agent first-test correctness; no hardware run data found. | Inject two faults on target hardware, review expected tests, measure recovery, and retain reproducible evidence. |

The alternate dashboard plan also calls for inventory, monitoring, clock diagnostics, JTAG feasibility, maintenance findings, and reports. Rescue EDAC and DMI collectors can emit read-only snapshots, a PTP sysfs probe lists visible clock devices, and a Pi USB allowlist probe detects unverified JTAG adapter candidates. An operator can review and import DMI inventory, draft a memory finding from a reviewed EDAC snapshot, or record one by hand; an authenticated JSON report exports these records with recent audit events. There is no automatic collector-to-API bridge, boot-net inventory ingestion, BMC/SMBIOS merge, component map, diagnostic runner, offset/drift measurement, or verified JTAG operation. Clock and JTAG still need a target/probe capability matrix and API contracts. The VGA PCB branches are hardware design work and do not satisfy the management dashboard or BMC items.

## Platform change (2026-11-16)

The hardware is now an Orange Pi 4 Pro hub with a Raspberry Pi 3B+ capture node and a Pico input emulator ([ARCHITECTURE.md](ARCHITECTURE.md)). The code above was written for one Raspberry Pi doing everything, so the "implemented" entries hold for that layout only. These parts assume it and need work for the new platform:

| Code | Assumption | Needed |
|---|---|---|
| `src/main.cpp` keyboard and mouse handlers | Writes HID reports to `/dev/hidg0` and `/dev/hidg1` on the same board | **Hub side done:** `KVM_HID_UART` selects a framed UART link (`docs/HID-LINK.md`). CircuitPython firmware is in `firmware/pico-hid/`, tested on the host only. Remaining: run it on a Pico and a target, pick the hub UART. |
| `scripts/usb_gadget.sh`, USB media mount in `src/main.cpp` | ConfigFS gadget with HID and mass storage | Drop HID from the gadget; keep mass storage only if the hub supports device mode |
| `src/gpio.cpp` | Raspberry Pi `pinctrl` on the same board | The hub's GPIO interface, or a client for wherever the pins are wired |
| `scripts/stream_loop.sh`, `scripts/init_csi.sh` | Capture, encode and MediaMTX on one board, publishing to `127.0.0.1` | Run capture on the 3B+ and publish to the hub; produce the heartbeat and snapshot on the hub |
| `install.sh`, service units | One Raspberry Pi | Separate hub and capture-node installs |
| `/api/agent/observation`, `/api/video/health` | Local frame heartbeat file | Unchanged if the hub derives the file from the incoming stream |

Auth, audit, the netboot catalog, the BMC sidecar and proxy, inventory, memory findings, the agent rules and the console do not depend on which board hosts them. On the hub, Caddy, kvm-web, kvm-hub, the stream service and the BMC bridge run, but the capture and netboot paths are absent; capture is blocked by the capture node and its link, and the Pico input and front-panel wiring are unverified ([VERIFICATION-2026-12-08.md](VERIFICATION-2026-12-08.md), P1–P4).

## Work since 2026-11-16 (branch `claude/hub-gateway`, now on `main`)

The table below records the 2026-11-30 branch inventory. Since then, the Orange Pi 4 Pro hub and a Supermicro X9 BMC have been exercised live. The hub serves authenticated HTTPS, the X9 reports power, sensors and SEL data, and the ATEN browser bridge has shown the Debian login screen and accepted keyboard and mouse input. Two authenticated bridge sessions completed concurrent handshakes on 2026-12-08. These observations do not verify the separate capture node, Pico, GPIO wiring, netboot, or long-term video reliability.

| Area | What exists now | Still unverified or missing |
|---|---|---|
| P3 input emulator | `KVM_HID_UART` sends framed, checksummed reports with keepalives and release-all; CircuitPython firmware in `firmware/pico-hid/` | Run on a Pico and a target; pick the hub UART |
| Security fixes | Upload names checked before mount/delete (a shell injection), JSON escaping, sign-in lockout and audit, key release when the last control socket closes | Deployment acceptance (M1) |
| Responsiveness | Power pulses, CMOS settle, media mount and Argon2 run off the event loop; one hardware action at a time (409 busy); audit reads from the end and rotates | None beyond hardware checks |
| M5 console | Management Hub layout with Overview, Needs attention list, BMC/IP-KVM control path, lighter polling | The console renders in a browser on the hub ([VERIFICATION-2026-12-08.md](VERIFICATION-2026-12-08.md), M5); video from the capture node and HID parity unverified |
| M6 / D1 BMC | Redfish power actions behind `POWER_ACTIONS=1`, one-hour sensor trends; `services/kvm-mcp` IPMI MCP server with per-server detection and drivers for Supermicro X9, X10+, Dell iDRAC 7/8, generic IPMI and Redfish-only BMCs; IPMI reads and unreached power commands fall back to Redfish; `get_pcie_devices` reports PCIe devices, link state, card sensors and logged bus errors | X9 power state, sensors, SEL, browser console image and input have been observed on hardware. X9 fan duty, SOL, and power mutation remain unverified; Dell fan commands and Redfish PCIe properties have only fake and documentation checks. |
| M7 / D3 agent | Hosted hub agent (Claude or an OpenAI-compatible endpoint) with an access cap, console approvals for changes, and an optional read-only health check | Image interpretation, a non-destructive playbook, takeover |
| Hub gateway | `/mcp` for agents on other PCs with hub-issued tokens, `/ca.crt`, Hub page with per-OS setup, one- or two-port networking (`docs/HUB-NETWORK.md`) | P1 partial: capture and netboot paths absent. P5: BMC path over `end0.10` live; boot and capture networks incomplete ([VERIFICATION-2026-12-08.md](VERIFICATION-2026-12-08.md)) |
| Fleet view | Servers page: every BMC target polled read-only, worst first, with an agent-written summary | Real targets |
| D2 alerts | The health check writes alerts to `/var/lib/kvm/agent/alerts.jsonl` and the Hub page lists them | No delivery to people yet; see `claude/hub-monitor` below |

Not on this branch yet: `claude/hub-monitor` (a separate `kvm-monitor` service that notifies people, D2) and `claude/bmc-fan-tuning` (fan control on the Redfish sidecar, D4). Both branch from 2026-11-17 and conflict with this branch in `Makefile` and `install.sh`; both also overlap with the hub agent and the IPMI MCP server added since. P1, P2, P4 and P5 have not started, and there is still no hardware run data for M8.

## Integration sequence

0. Bring up the platform (P1–P5 in `SEMESTER-MVP.md`). The steps below were written for the single-Pi layout and say "the Pi"; on the new platform that is the hub.
1. Deploy `codex/semester-platform` on the Pi and verify TLS, control, GPIO, DHCP isolation, BIOS/UEFI boot, and USB media on the target.
2. Build and deploy the pinned Alpine bundle; register its `meta.json` boot URL, boot the target, then verify an NFS marker after reboot. Record hardware evidence before marking M3/M4 complete.
3. Finish the dashboard shell, capability-driven panels, and remaining boot/NFS status APIs against the authenticated backend.
4. Probe BMC and other hardware capabilities, then implement only supported adapters. Agent and evaluation work follows trusted observations and direct operator controls.
