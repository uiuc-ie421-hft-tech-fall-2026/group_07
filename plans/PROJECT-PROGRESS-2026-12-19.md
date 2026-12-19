# What works, what is deployed and what to finish next

**19 December 2026 UTC · Winter break review**

**Later observation, 07:22–07:25 UTC.** The Pi now points to `807646bb02c2`. The earlier 41-commit gap below belongs to the initial check. This later read checked the release pointer, startup state and candidate line mappings, without repeating the release file comparison. The power output was still disabled and the three proposed lines were unnamed and unclaimed. No physical acceptance followed. Start with [W08 wiring](MANUAL-CHECKLIST-2026-12-19.md#gpio) and keep [R01–R14](REMOTE-ACCEPTANCE-2026-12-19.md) for operator follow-up.

[Start with the 12-hour apartment checklist](MANUAL-CHECKLIST-2026-12-19.md) · [Assign software work](AGENT-TASKS-2026-12-19.md) · [Trace the feature targets](FEATURE-MAP-2026-12-19.md) · [Review CAD and fabrication separately](HARDWARE-CHECKLIST-2026-12-19.md)

**Before leaving, prove that you can recover one server from outside the apartment.** The hub responds, both BMCs are configured, and the product has already booted a RAM image on X10. I could not verify that either host in its current configuration would return to a remotely accessible OS after a restart. Neither target has a configured OS health check. You can continue a great deal of software work over break even if those gaps stay open. You cannot safely assume that a reset, a lost uplink or a failed boot is recoverable remotely.

## What fits in 12 working hours

| Priority | Aim | Realistic result with the gear already present |
|---|---|---|
| P0 · first six hours | Inventory, cooling, outside login, recovery path, startup behavior and one usable server | Likely to finish the checks and identify what works. Confirm X9's existing wired path first. X10's OS network, battery and normal disk boot need inspection. |
| P1 · three flexible hours | Rescue storage, USB, capture and isolated pins | Try one available cable or complete kit at a time. With no additional equipment, use this block to fix access or monitoring gaps. |
| P0 · final three hours | Alerts, external rehearsal and safe handoff | Aim for a real notification, a second login from a non-apartment network, confirmed normal boot state and a record of what needs someone local. Keep the last two hours free of new installations. |

An independently reachable helper or recovery path matters more than a second feature demo. If there is no way back after hub loss, defer changes to its only route and startup configuration. Keep a questionable open-bench server off under owner direction. Thermal **imaging** is parked at the owner's request. Cooling, temperature telemetry and fan protection remain priorities. The [full checklist](MANUAL-CHECKLIST-2026-12-19.md) retains conditional and later work as well as the likely wins.

## Semester progress

The [semester agreement](SEMESTER-MVP.md) sets the minimum. The [feature map](FEATURE-MAP-2026-12-19.md) also covers the wider 13-feature proposal and subsequent fleet goals. A dated successful product path earns **Live** only for what was observed. **Deployed** identifies installed/running functionality. **Built** refers to integrated tested code. **Partial** flags an incomplete workflow. A manual command, a status flag or a passing fake does not prove product acceptance.

| Target | Strongest evidence | Remaining acceptance |
|---|---|---|
| M1 · security | **Live, bounded.** December 15 anonymous and viewer API checks. December 18 selected-server authorization and audit. | Check actual browser restrictions, session changes and signed WHEP negotiation. |
| M2 · pins | **Partial.** Interlocks and line backends have tests. The shipped power pin is disabled. | Prove isolated wiring, LED truth and release on failure. CMOS remains a local service procedure on these boards. Keep its interlock tests simulated. |
| M3 · netboot | **Live, proxy mode.** X9 reached an empty menu, Debian installer, Ubuntu installer and Alpine RAM rescue on December 15. | Isolated mode and additional utility images expand coverage. Debian Live remains distinct from the installer. |
| M4 · durable rescue | **Partial.** Alpine runs in RAM. The hub exported a test LUN. The new rescue initiator is on main. | Use a dedicated single-writer disk and prove a marker across an actual reboot. NFS is kernel-blocked. The semester allows iSCSI instead. |
| M5 · UI and KVM | **Deployed, incomplete parity.** Fleet, machine views, BMC fallback, boot, media and activity exist. | Observe input and Wake, direct HID and physical capture. Validate capability-driven panels and fallback routing. |
| M6 · BMC | **Live for specific operations.** X9 product telemetry, SEL and media, X10 reset within a verified product boot. | Test the exact selected-server controls, browser SOL, unsupported boards and OS-visible media. Direct X9 IPMI timings alone do not verify the web control path. |
| M7 · supervised agent | **Built, partly demonstrated.** Dated read-only evidence collection, supervised checks and approval controls exist. | Run a named, non-destructive playbook through Verify. Check live screen interpretation and attended CMOS gating separately. The original outline asks for two supervised workflows. |
| M8 · evaluation | **Partial. No qualifying hardware pair found.** Replay and scoring software exist. | Predeclare two distinct faults, first-test criteria and recovery signals. Record actual TTR and first suggestion on each with independent review. |

## What the Pi was actually running

Read-only checks at **04:24–04:30 UTC** (late December 18 in the apartment). The Orange Pi 4 Pro reported release **`a19176d14592`**, sequence 10, with `cd20610101f7` recorded as previous. Main at `1e451cf` was **41 commits ahead** with **113 changed paths inside the application**. Those are history and file counts, not feature counts.

| Observed | Consequence |
|---|---|
| Trusted HTTPS returned 302. Caddy, web, hub, BMC bridge, BMC sidecar, management network, LAN guard, proxy boot, asset HTTP, media share and stream units were active. No failed units. USB and NBD setup exited successfully. | The management entry point responds. No authenticated browser operation was performed in this review. |
| SSH and the VPN daemon were enabled. VPN online, hub key expiry June 3, 2027. Presented certificate valid through March 14, 2027. | Recheck the travel device, renewal and actual off-site access. Expiry dates cannot establish recovery after an outage. |
| X9 read-only, X10 control, both with configured media sources. Sidecar points at X9 via IPMI with sidecar power off. No per-target `os_check`, `inventory_id` or active capture mapping. | BMC target permissions, web roles and sidecar controls are separate. Configure a verified OS signal before recovery testing. No reviewed component-map directory was present. |
| `kvm-bmc` active but **disabled** at startup. No separate fancontrol unit. A temporary bench guard was active and transient. | Reconcile intended startup while someone is local. It is unsafe to rely on a transient process for unattended cooling. Avoid an unplanned restart. |
| `kvm-stream` active, working directory reported `8d08ab297401 (deleted)`. No local video device or frame heartbeat observed. Remote snapshot disabled and no capture environment file. | Investigate retention of releases still referenced by processes. No causal link to a picture failure is established. Preserve the BMC fallback. |
| Two HID functions and mass storage configured. Controller state `not attached`. No active NCM function. | Binding says nothing about a target's input, Linux NCM support or firmware boot. |
| Proxy mode enabled. IPv4/IPv6 forwarding enabled and both examined FORWARD chain policies ACCEPT. | The architecture calls for no inter-zone forwarding. Effective packet isolation remains unproven. Review applicable rules in a lab before expanding links. No forwarding path was actively tested. |
| Vendor kernel `6.6.98-vendor-sun60iw2` lacks NFSD and FHANDLE. Root filesystem about 16 GiB free, no separate SSD seen. iSCSI/tgt inactive and disabled. | Use a dedicated data device before enabling persistent work. Export, actual login, mount, reboot persistence and diagnostic return are five separate checks. |
| Routine, storage and rescue-inventory timers waiting, last jobs successful. EDAC/clock timers off. Monitor, uplink and remote snapshot inactive/disabled. Camera unit absent. | The daily sweep can run without delivering an external notification. A successful import job can have zero records. Inventory history checked was empty. |

**How the release was checked.** Compared SHA-256 of 307 tracked release files under web, services, src, system, config, scripts, agent, Alpine rescue and evaluation, plus the installer and Makefile, against Git. 252 matched byte for byte. The other 55 matched after rendering Git LF as CRLF. The running web executable resolved inside the named release. These checks cover distributed files, not reproducibility of the compiled binary, every process's loaded code, mutable settings or uploaded assets.

### Included in the installed release

- Config-derived capability code, dynamic bridge eligibility, the server detail/power work, media orchestration and the first #18 backend slice. The latter includes normalized boot-device names, expanded LAN data and user reads. Availability in the tree does not certify each call on a BMC.
- The [#6 record](https://github.com/ShadoHax/ie421fa26/issues/6) verifies authorization, validation and audit with an already-on target. The [X10 record](X10-LIVE-VERIFICATION-2026-12-18.md) separately verifies a real product-driven RAM image boot and restoration of the original ISO. It does not say the original OS resumed.

### Merged on main after that release

- Browser SOL, reviewed memtest drafts, BIOS fan warnings, opt-in iSCSI rescue work disk and the simulated thermal camera stack. A release activation alone will not rebuild an Alpine bundle or configure a new service.
- Replay scoring, screen fixtures, capture publisher restrictions, a fan safeguard for temperature sensors that stop reporting, and native disk-client source changes. At review time the Windows and Linux download files were last changed in `97f5a00`, before the offered-drive restriction in `719a3df`. REL04 update, 2026-12-19: both downloads were rebuilt and fixture-verified offline; physical drive acceptance remains open.
- **Still outside main** at review time, [PR #20](https://github.com/ShadoHax/ie421fa26/pull/20) records advancing counters in a standalone browser while the main UI reported no picture. Main now handles partial updates differently and GitHub reports a conflict. Preserve the distinction between locally painted pixels and a fresh complete frame suitable for sharing.

## How to dispatch the work

The [138 cards in 20 groups](AGENT-TASKS-2026-12-19.md) are proposed assignments. They include the implementation approach, tests, evidence to return and dependencies. They are neither filed individually nor claimed. The first batch below limits conflicts. Use unique test files for new fixtures and one writer for each shared code path.

| Start | Why now | Follow-up |
|---|---|---|
| [REL06](AGENT-TASKS-2026-12-19.md#rel06), [NET01](AGENT-TASKS-2026-12-19.md#net01), [FAN01](AGENT-TASKS-2026-12-19.md#fan01), [OPS01](AGENT-TASKS-2026-12-19.md#ops01) | Surface startup risk, isolation uncertainty, control ownership and missing alerts. | W03, W09 and [RUN01](AGENT-TASKS-2026-12-19.md#run01) before remote experimentation. |
| [REL04](AGENT-TASKS-2026-12-19.md#rel04), [REL02](AGENT-TASKS-2026-12-19.md#rel02), [MED01](AGENT-TASKS-2026-12-19.md#med01), [PIN02](AGENT-TASKS-2026-12-19.md#pin02) | Repair distribution evidence and check real WebSockets, boot rollback and CMOS interlocks offline. | [REL05](AGENT-TASKS-2026-12-19.md#rel05), [REL07](AGENT-TASKS-2026-12-19.md#rel07) and a reviewed R02 release. |
| [DISK01](AGENT-TASKS-2026-12-19.md#disk01), [DISK02](AGENT-TASKS-2026-12-19.md#disk02), [DISK03](AGENT-TASKS-2026-12-19.md#disk03) | Build both variants, prove exact LUN selection and guard external backing. | [DISK04](AGENT-TASKS-2026-12-19.md#disk04)–[DISK07](AGENT-TASKS-2026-12-19.md#disk07), then [RUN04](AGENT-TASKS-2026-12-19.md#run04) with one real target. |
| [AG01](AGENT-TASKS-2026-12-19.md#ag01), [EV01](AGENT-TASKS-2026-12-19.md#ev01), [VID05](AGENT-TASKS-2026-12-19.md#vid05) | Bind triage to the intended machine and define repeatable evidence before faults. | [AG02](AGENT-TASKS-2026-12-19.md#ag02)–[AG05](AGENT-TASKS-2026-12-19.md#ag05), [EV02](AGENT-TASKS-2026-12-19.md#ev02)–[EV05](AGENT-TASKS-2026-12-19.md#ev05) and [RUN05](AGENT-TASKS-2026-12-19.md#run05)–[RUN06](AGENT-TASKS-2026-12-19.md#run06). |
| [PAR01](AGENT-TASKS-2026-12-19.md#par01), [USB04](AGENT-TASKS-2026-12-19.md#usb04) | Inventory the remaining #18 work and prepare records for #12 without reimplementing merged code. | Claim each independently. Coordinate #4 console work with its current owner. |

### Ledger disposition and test evidence · 05:11 UTC

At the initial review there were three open product issues. [#4](https://github.com/ShadoHax/ie421fa26/issues/4) was assigned and claimed by AaravAgarwal. [#12](https://github.com/ShadoHax/ie421fa26/issues/12) and [#18](https://github.com/ShadoHax/ie421fa26/issues/18) were unclaimed. [#22](https://github.com/ShadoHax/ie421fa26/issues/22) covers this documentation. [#23](https://github.com/ShadoHax/ie421fa26/issues/23) opened at 05:08 UTC during validation and is assigned to ShadoHax. Its switch work is in the [separate hardware plan](HARDWARE-CHECKLIST-2026-12-19.md#h07). [The feature map](FEATURE-MAP-2026-12-19.md) reconciles the other closed issues and historical registers. Re-read the ledger before dispatch.

- The [Linux integration run](https://github.com/ShadoHax/ie421fa26/actions/runs/50442045789) and [GCC/Clang run](https://github.com/ShadoHax/ie421fa26/actions/runs/50442045834) on the reviewed main failed with zero job steps. GitHub's annotation on the integration job cites an account payment or spending-limit problem. Resolve that owner-side. These jobs supply no compiler or regression result.
- The staged WSL regression passed for `2253d78`, including 285 frontend tests. Two optional checks skipped by the default run passed separately. The 2 GiB upload matched its digest with server memory rising from 2.9 to 3.9 MiB. The loopback readiness test passed with websockets 15.0.1. These are local results. The hosted CI and real console checks remain open.
- WSL replay in this review returned one **synthetic** won't-boot case, `read_bmc_events` first and 90 fixture seconds. Local-only screen replay classified 2 of 12 synthetic images correctly and abstained on 10. There were no saved vendor predictions in this run. Neither replay measured hardware recovery or a real model's accuracy.
- Historical anchors include the [December 15 results](HARDWARE-TEST-PLAN.md#6-results-2026-12-15), [implementation log](IMPLEMENTATION-STATUS.md), [X10 acceptance](X10-LIVE-VERIFICATION-2026-12-18.md), [parity inventory](IPMI-CONSOLE-PARITY-2026-12-18.md) and [combined integration](https://github.com/ShadoHax/ie421fa26/issues/13). This was a repository-wide planning review with targeted source and deployment checks. It did not requalify every device, third-party dependency or code path. No deployment, service change, fan action, power action, media change or fault injection was performed.

**2026-12-19 UTC · [NET01 #26](https://github.com/ShadoHax/ie421fa26/issues/26)** Offline fixtures passed read-only forwarding-policy reporting for IPv4 and IPv6 in both uplink/management directions, including explicit DROP/REJECT denies, empty ACCEPT chains, unreadable or invalid evidence, disabled forwarding and named VPN/overlay ambiguity (including multipath routes). Packet reachability remains untested and is the NET02 disposable-network boundary; no physical installation or [operator acceptance](REMOTE-ACCEPTANCE-2026-12-19.md) is claimed.

**2026-12-19 UTC · [BOOT01 #58](https://github.com/ShadoHax/ie421fa26/issues/58)** Offline fixtures at `928b6d7` separated authenticated boot-catalog mutation receipts from anonymous firmware fetches: two distinct catalog images, an operator default change from A to B, two no-session menu fetches referencing B, no new audit events from those fetches, and a same-named USB file that did not enter or alter the boot catalog. Five `/api/netboot` requests across validation failure, concurrency refusal and three accepted transitions shared the same `netboot_request`/`submitted` receipt shape while `controlStatus` carried control outcome. `submitted` is not outcome proof; neither a firmware GET nor an unknown peer proves selection, menu execution or target boot. [R07](REMOTE-ACCEPTANCE-2026-12-19.md#r07) live acceptance remains open; no deployment or live action is claimed.

**2026-12-19 UTC · [INV01 #60](https://github.com/ShadoHax/ie421fa26/issues/60)** Offline fixtures passed for inventory merge/profile provenance: explicit unique inventory bindings keep machine ID, source, observed/recorded time and age; duplicated bindings suspend rather than erase evidence; conflicting FRU/SMBIOS values become explicitly unresolved; scan and inventory timeouts preserve manual values; candidate review never writes a link. This is not a deployment or live inventory capture. W09 and R09 remain the physical/operator acceptance boundary.

**2026-12-19 UTC · [USB02](AGENT-TASKS-2026-12-19.md#usb02) `0c556ec`** The staged WSL regression passed on host-only fixtures. The card's named suites passed with `test-pico-hid` 21/21, `test-kvm-api` 65/65 and `test-system` 37/37; the hook's frontend run passed 288/288. Traces showed all-up before a reconnected client could act on both gadget and UART stand-ins, corrupt frames did not refresh the firmware watchdog, pre-loss firmware 1.1/absolute-pointer evidence was invalidated, close-to-release during a blocked power action took 20.5 ms, and the simulated firmware release latency was 1.001 s from the last valid frame. No Pico, UART wiring, USB gadget controller or target was attached. W07 remains open for device-mode/cable verification, target enumeration, one real key release and pointer movement, Pico wiring/power and the authenticated `ready` observation.
