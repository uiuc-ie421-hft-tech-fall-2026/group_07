# Original scope vs. implementation — where every intended feature stands

Compiled 2026-12-17; vocabulary corrected and extended 2026-12-18 after review of what
"live" may honestly claim (strict legend below). Compiled from [SEMESTER-MVP.md](SEMESTER-MVP.md) (the binding cut line), the
per-feature proposal goals in `plans/01-…13-*`, the hardware intent docs, and the current
codebase. This is a consolidated snapshot; [IMPLEMENTATION-STATUS.md](IMPLEMENTATION-STATUS.md)
remains the dated running log, and [HARDWARE-TEST-PLAN.md](HARDWARE-TEST-PLAN.md) §5 the
hardware-acceptance gap list. The companion
[OUTLINE-VS-IMPLEMENTATION-2026-12-17.md](OUTLINE-VS-IMPLEMENTATION-2026-12-17.md) scores the
same reality criterion-by-criterion against the original 13-feature outline.

**Degree legend** (strongest first). Read these strictly — they exist because loose use of
"live" inflates documents like this one:

- **Live** — verified working end-to-end on real hardware *through the product's own path*,
  with a dated record. Running on the production hub is not evidence of correctness against
  real hardware, and neither is a manual/hand-driven proof: a hand-driven success (a CGI
  call typed by a person, a one-off script in `/tmp`) proves the machine's capability, never
  the product's path — it is recorded as "manual proof only", not Live.
- **Deployed** — running on the production hub. An operational fact, not verification:
  it says nothing about whether the feature works against real hardware.
- **Built** — merged in `main`, tests passing. Tests are fakes/mocks unless noted;
  fake-passing is not hardware evidence.
- **Partial** — some components exist; the workflow does not complete
- **Design only** — documents/EDA, nothing runnable
- **Not built** — nothing exists

The recurring caveat across nearly every row: software passes the host suite and fake-hardware
integration tests, but acceptance on physical targets is the project's persistent bottleneck
(see USER-TODO.md for what only a person can do).

## The inherited prototype baseline (pre-outline)

The project started from the fall-2025 group-05 PiKVM prototype. Its baseline capabilities
all still work and are tested: HDMI→WHEP video, HID over `/control`, USB media files, NBD
client drives, GPIO power pulse — with the caveat that HDMI capture has no hardware on the
current platform (P2 below), so that path is dark until capture exists. REL05
([#113](https://github.com/ShadoHax/ie421fa26/issues/113)) adds offline compiler-independent
integrity verification for the two NBD client downloads; physical drive acceptance remains open. The two baseline
rows the original outline listed as missing — auth/TLS/audit and the netboot catalog — are
both **Live** today.

## MVP — the binding cut line

| ID | Original deliverable | Degree | What stands between now and done |
|---|---|---|---|
| M1 | TLS + login + audit on mutating APIs | **Live** | Passed the live no-cookie sweep and a temporary-viewer 403 sweep (2026-12-15). Only a manual browser-visibility check remains (USER-TODO 4). [UI07 #86](https://github.com/ShadoHax/ie421fa26/issues/86) adds offline concurrent-disconnect, `503` retry, and simulated `507` full-storage cleanup/audit coverage; [#107](https://github.com/ShadoHax/ie421fa26/issues/107) closes the 15 s cached-session gap offline by rechecking the actor before `POST /hub/api/agent/decide`. |
| M2 | GPIO reset + power LED + CMOS clear with interlock | **Partial** | [W08, December 19](MANUAL-CHECKLIST-2026-12-19.md#gpio) proposes line offsets from read-only inspection. PIN01's ([#111](https://github.com/ShadoHax/ie421fa26/issues/111)) strict release-independent override is offline-tested but not deployed; migration remains part of W08. PIN02 ([#54](https://github.com/ShadoHax/ie421fa26/issues/54)) adds offline shim coverage for worker-boundary races, actor/role/token revalidation and line release. No verified switch, sense or release behavior on hardware; both boards require AC removal for CMOS. Keep JBT1 disconnected. |
| M3 | PXE/iPXE + HTTP boot catalog on one interface | **Live** (proxy mode) | Proxy-DHCP netboot passed live on the X9 four ways 2026-12-15: empty menu, internet Debian installer, Ubuntu 26.04 installer from the Pi, Alpine rescue in RAM. Isolated mode untested — needs the dedicated boot adapter (P5). [BOOT01 #58](https://github.com/ShadoHax/ie421fa26/issues/58) offline fixtures separate authenticated mutation receipts from anonymous firmware-fetch identity; a firmware GET alone is not execution evidence. [BOOT03 #153](https://github.com/ShadoHax/ie421fa26/issues/153) adds the offline offer/listener matrix and interface-loss fixture; it does not test the dedicated adapter. |
| M4 | RAM rescue image + persistent netdisk | **Partial** | The Alpine RAM rescue bundle boots live (T8d) with EDAC/DMI/PTP collectors. NFS persistence is blocked: the vendor kernel has no NFSD and the Ganesha fallback failed for the same reason — needs a compatible kernel. The rescue bundle has an opt-in iSCSI work-storage path (tgt) with DISK02 ([#56](https://github.com/ShadoHax/ie421fa26/issues/56)) offline LUN-identity verification and DISK01 ([#55](https://github.com/ShadoHax/ie421fa26/issues/55)) split workflow/builder checks (hosted Alpine CI blocked on [R01](REMOTE-ACCEPTANCE-2026-12-19.md#r01) billing), but it is off and has never mounted or persisted data on a real target. [DISK04 #93](https://github.com/ShadoHax/ie421fa26/issues/93) separates package, portal, LUN and rescue session evidence offline. [DISK07 #96](https://github.com/ShadoHax/ie421fa26/issues/96) checks the approved bundle, idle single-writer export and owner evidence before R06. [DISK08 #81](https://github.com/ShadoHax/ie421fa26/issues/81) documents the kernel/export decision table, Ganesha `CONFIG_FHANDLE` failure, iSCSI link, and rollback conditions with offline refusal/undo tests only; [BOOT04 #84](https://github.com/ShadoHax/ie421fa26/issues/84) adds offline builder tests and a T0–T5 boot timing worksheet. Target mount and reboot proof remain open. [DISK05 #147](https://github.com/ShadoHax/ie421fa26/issues/147) stages all three reports from one verified iSCSI client in offline tests. [DISK06 #151](https://github.com/ShadoHax/ie421fa26/issues/151) preserves NFS and manual iSCSI transfer provenance in separate report histories. |
| M5 | GUI overhaul with video+HID parity | **Deployed** | The full tabbed UI exists and is in daily use (dashboard, rack 2D/3D, Control/Boot/Media/Inventory/Diagnose/Activity). "Video+HID parity" is unmet: video depends on the missing server capture path (P2) or the BMC console fallback (now hardened, see D1), and HID has never driven a real target (P3/P4). [#94](https://github.com/ShadoHax/ie421fa26/issues/94) adds a Hub page link to the existing authenticated camera reader, deployed December 19 at 18:04 UTC on `27f15c3`. The camera heartbeat advanced and signed-out reader access returned 401 after activation. The owner then saw webcam frames during server-console capture fallback. The #94 follow-up isolates the webcam's path, runtime frames and browser-only access from the HDMI console. Verify the separated viewer and BMC transition in R03/R04; server-specific capture remains open. [INV01 #60](https://github.com/ShadoHax/ie421fa26/issues/60) adds offline-tested inventory provenance and duplicate-link handling only; it is not a deployment or live inventory capture claim. [INV06 #98](https://github.com/ShadoHax/ie421fa26/issues/98) adds offline-only separation of reviewed PSU intent, chassis bays, observed presence and live health; no deployment or live power-supply acceptance is claimed. Offline UI slices added: [#110](https://github.com/ShadoHax/ie421fa26/issues/110) (screen rate limits in Settings popover), [#108](https://github.com/ShadoHax/ie421fa26/issues/108) (per-target fan-number labels), and [#109](https://github.com/ShadoHax/ie421fa26/issues/109) (powered-down-gated memtest button). |
| M6 | BMC power + sensors + SEL where present | **Live** (X9) | Power timing, SOL (GRUB/BIOS setup), sensors, events all live on the X9 since 2026-12-15. Exceeds spec: X9 virtual-media insert/eject passed live; on the X10 the approved acceptance pass 2026-12-18 verified fan-mode and duty writes with restoration, console RFB transport, and a hub-driven mount/arm/reset boot into a RAM-disk image (plans/X10-LIVE-VERIFICATION-2026-12-18.md). The panel power endpoint's authorization chain verified live on production 2026-12-18 (issue #6). CON06 ([#103](https://github.com/ShadoHax/ie421fa26/issues/103)) adds offline typed-name, fresh-role, per-target-versus-sidecar, swapped-endpoint and lost-reply proof; it claims no new live actuation. CON05 ([#64](https://github.com/ShadoHax/ie421fa26/issues/64)) adds offline SOL selection/role/endpoint and output-bound evidence; the browser path still needs R05. [PAR01 #82](https://github.com/ShadoHax/ie421fa26/issues/82) reconciles the #18 parity matrix against `e577e17` without changing any Live status (`get_bmc_users`/`get_bmc_network` remain unpanelled and unverified live; `#serial-panel` remains offline-only pending R05). [PAR02 #118](https://github.com/ShadoHax/ie421fa26/issues/118) adds the offline typed/redacting read adapter and scrubbed fixtures for PAR03–PAR10; [PAR03 #133](https://github.com/ShadoHax/ie421fa26/issues/133) adds the offline network inventory model for hostname, DNS, IPv4/IPv6, VLAN, LAN mode, link state and RMCP port; [PAR04 #137](https://github.com/ShadoHax/ie421fa26/issues/137) adds offline clock/NTP and bounded syslog inventory models; [PAR06 #141](https://github.com/ShadoHax/ie421fa26/issues/141) adds offline service/session-policy inventory models; [PAR05 #139](https://github.com/ShadoHax/ie421fa26/issues/139) adds the offline alert/PEF/SMTP inventory model; [PAR16 #146](https://github.com/ShadoHax/ie421fa26/issues/146) adds offline BMC storage/RAID inventory models; [PAR17 #150](https://github.com/ShadoHax/ie421fa26/issues/150) adds offline power-supply/consumption inventory models; [PAR08 #155](https://github.com/ShadoHax/ie421fa26/issues/155) adds offline external identity/access-policy inventory models; [PAR18 #160](https://github.com/ShadoHax/ie421fa26/issues/160) adds offline POST-sequence inventory models; [PAR09 #144](https://github.com/ShadoHax/ie421fa26/issues/144) adds offline sensor-threshold inventory models; [PAR07 #129](https://github.com/ShadoHax/ie421fa26/issues/129) adds offline metadata-only certificate inspection. No panel, network write, service write, BMC certificate retrieval route or additional operation is exposed. Open: X9 refuses fan-duty writes; no non-Supermicro vendor seen live. |
| M7 | Agent observe → triage → one playbook + CMOS approval gate | **Built**, partially live | Triage, supervised playbooks, one-use approvals and the audit trail exist and ran read-only steps live on the hub. AG01 ([#48](https://github.com/ShadoHax/ie421fa26/issues/48)) specifies one-server binding and AG02 ([#77](https://github.com/ShadoHax/ie421fa26/issues/77)) implements and offline-tests it across preview, start, follow-up, image inspection and verification; AG03 ([#130](https://github.com/ShadoHax/ie421fa26/issues/130)) offline-tests the displayed-machine UI binding; AG05 ([#66](https://github.com/ShadoHax/ie421fa26/issues/66)) tests refusing hung-host recovery after approval-time target drift or loss of peer evidence. [AG04 #41](https://github.com/ShadoHax/ie421fa26/issues/41) Thirty shared cases check ordered causes, evidence and all four first tests in Python and JavaScript. [AG06 #90](https://github.com/ShadoHax/ie421fa26/issues/90) adds combined approval workflow checks, with [#107](https://github.com/ShadoHax/ie421fa26/issues/107) closing the offline `agent/decide` session-cache gap. [AG07 #177](https://github.com/ShadoHax/ie421fa26/issues/177) adds only the pure preview schema for a second repair-image workflow. Not yet closed: screen interpretation of a live frame (T11), the hung-host recovery playbook's first real run (T12), CMOS gate on real pins (blocked with M2). |
| M8 | Evaluation: TTR for 2 injected faults + triage first-test correctness | **Partial** | Offline scoring now separates hardware and replay first-test accuracy and includes a synthetic won't-boot replay through the real triage rules. Neither live fault-injection run has happened; both need the capture/HID/GPIO hardware paths above. This is the semester deliverable most at risk. Offline checks cover frozen plans, episode matching, interrupted attempts, distinct fault counts and synthetic boot traces. [EV01 #35](https://github.com/ShadoHax/ie421fa26/issues/35) [EV02 #37](https://github.com/ShadoHax/ie421fa26/issues/37) [EV03 #38](https://github.com/ShadoHax/ie421fa26/issues/38) [EV04 #39](https://github.com/ShadoHax/ie421fa26/issues/39) [EV05 #42](https://github.com/ShadoHax/ie421fa26/issues/42) |

**MVP verdict: the software side is essentially complete except M8; the binding gaps are physical — capture hardware, HID-to-target, opto GPIO wiring, and a kernel that can export NFS.**

## Platform bring-up (post-pivot prerequisites)

| ID | Deliverable | Degree | Notes |
|---|---|---|---|
| P1 | Hub services on the Orange Pi 4 Pro | **Live** | [December 19 observations](PROJECT-PROGRESS-2026-12-19.md) recorded `a19176d14592` initially, `807646bb02c2` at 07:22 UTC, and the `e577e1780d2a` deploy (from `6fb2862a3a7a`; four core units active, zero failed). The BMC sidecar was still running but disabled at startup. Reboot recovery remains unverified. REL01/REL08 improve CI diagnosis and release-text checks; REL02 adds the required real WebSocket CI test, with hosted execution pending [R01](REMOTE-ACCEPTANCE-2026-12-19.md#r01). [REL03 #33](https://github.com/ShadoHax/ie421fa26/issues/33) Offline cleanup fixtures retained release A (128 KiB) for an unchanged service, reclaimed it after stop and deferred pruning on lookup failure. |
| P2 | Capture node publishing video to hub | **Partial** | Pi 3B+ node software and mediamtx relay exist; VID03 ([#61](https://github.com/ShadoHax/ie421fa26/issues/61)) adds fail-closed `KVM_CAPTURE_NODE_IP` allowlist validation offline (shipped ARM `bin/mediamtx` accept/deny check pending lab architecture; address filtering is not authentication); capture hardware absent — this is the single most blocking hardware gap (gates M5/M7/M8). VID01 ([#100](https://github.com/ShadoHax/ie421fa26/issues/100)) adds offline API fixtures separating configured capture mode, the local device probe and heartbeat freshness; no deployment or live capture evidence is claimed. |
| P3 | Pico UART HID transport | **Partial** | Firmware 1.1 with status frames + absolute pointer written and host-tested. USB01 #73 offline observation fixtures separate configured binding, host attachment, local transport state, transport readiness and target effect for gadget/UART input. USB02 `0c556ec` host-tested close/reconnect release ordering, corrupt-frame recovery, stale capability loss and gadget/UART close behavior; never run on a Pico or target; needs GP0 wired to hub RX. T1 (hub's own USB device mode) may obsolete it. |
| P4 | Motherboard pins with release-on-silence | **Partial** | Backend written, untested on the hub. |
| P5 | Dedicated BMC/boot/capture interfaces | **Partial** | kvm-hub-lan guard built and merged; boot and capture adapters not yet installed. [NET01 #26](https://github.com/ShadoHax/ie421fa26/issues/26) offline fixtures cover read-only IPv4/IPv6 forwarding-policy evidence and named overlay ambiguity. NET02 adds disposable-namespace packet, DHCP-confinement, LAN-guard and teardown evidence. [NET04](AGENT-TASKS-2026-12-19.md#net04) offline fixtures cover boot-lease loss/renewal across the menu, boot HTTP, iSCSI portal and rescue NFS configuration. Production policy, physical wiring, real DHCP/PXE/nfsd behavior and renumbering acceptance remain open. |

## Direction beyond the MVP

| ID | Deliverable | Degree | Notes |
|---|---|---|---|
| D1 | BMC as preferred control path: power, console, virtual media | **Live** (Supermicro) | Power live (M6); CON06 ([#103](https://github.com/ShadoHax/ie421fa26/issues/103)) adds offline typed-name, fresh-role and per-target-versus-sidecar proof without new actuation evidence. The ATEN browser console is deployed, hardened 2026-12-17, and its X10 transport live-verified 2026-12-18; vmedia live on X9 and — mount/arm/reset through the hub API — on X10 (2026-12-18). Orchestrated image boot **Live** (bounded): the X10 booted a RAM-disk image through the product path same-day, visible in the post-reset BMC screenshot. MED01 ([#29](https://github.com/ShadoHax/ie421fa26/issues/29)), MED02 and MED03 cover rollback under uncertain power, browser phase/restoration evidence and per-generation media reporting offline. [The December 18 standalone browser showed moving video](X10-LIVE-VERIFICATION-2026-12-18.md); CON01 reconciles the painted-frame UI offline. The embedded motion, visible input/Wake and physical UI boot button click remain R04 acceptance. CON04 ([#52](https://github.com/ShadoHax/ie421fa26/issues/52)) covers access narrowing on configuration reload with offline fixtures. MED04 ([#105](https://github.com/ShadoHax/ie421fa26/issues/105)) proves the Dell-like fallback/media boundary offline. Console is ATEN-protocol only — Dell/HP have management drivers but no console dialect. |
| D2 | Hub-side monitor and notifications | **Live** (local webhook) | Raise and clear reached a local test listener on 2026-12-15. [2026-12-19 UTC inventory](PROJECT-PROGRESS-2026-12-19.md) found the monitor inactive and disabled. External receipt remains unverified. [OPS05 #92](https://github.com/ShadoHax/ie421fa26/issues/92) adds `st_dev` dedup, SMART-state differentiation, and report-age evaluation offline. [OPS06 #142](https://github.com/ShadoHax/ie421fa26/issues/142) adds a separate Grafana dashboard tested offline. Private OS metrics remain unverified. |
| D3 | Agent does routine reversible tasks unattended | **Built**, partially live | Daily read-only routine sweep runs on the hub and already produced a real finding (X9 VBAT). SEL-save-and-propose-clear approval flow tested on fakes only. [OPS04 #89](https://github.com/ShadoHax/ie421fa26/issues/89) adds stale-timer, missing-report, archive-only, and race-guard UI coverage offline. [DEL01 #162](https://github.com/ShadoHax/ie421fa26/issues/162) adds only the pure offline delegation decision-table evaluator; there is no persisted grant, preview route, scheduler or device dispatch. |
| D4 | Fan policy/tuning over BMC, thermal protection preserved | **Built**, partially live | Adaptive per-zone control, advise-only default, hand-back failsafes, recovery-persistence hardening, target-bound restore-confirmation evidence. Fan-mode and 100%-duty writes verified live on the X10 2026-12-18 with restoration (acceptance pass) — but the policy *controller* has never driven a live server, lower duty untested, X9 refuses duty writes. |

## Stretch

| ID | Deliverable | Degree | Notes |
|---|---|---|---|
| S1 | USB-NCM cable-free PXE | **Partial** | Profile-switch software exists and is off; no target has ever enumerated the NCM function. Read-only hub/target probes, a redacted evidence-intake template, a dated evidence-empty compatibility matrix with the endpoint budget, and offline rollback coverage for every kvm/netboot/full transition now exist, but X9/X10 enumeration and boot evidence are still uncollected. |
| S2 | Redfish dump + fan thermal policy | **Partial** | Thermal policy built (D4); the Redfish probe has never run on a real Redfish BMC (the X9 has none). FAN04 `6d0d5ea` evidences the dump's normalization, per-section origins, degradation and sentinel redaction offline against synthetic redacted fixtures only. |
| S3 | CAD SVG + memory-finding highlight | **Built** | Map API + SVG rendering + exact-match highlighting done; a synthetic-only offline pre-install board-map validator is now built. No reviewed X9 board map is installed, so the product has never displayed a real board. |
| S4 | USB thermal camera preview | **Built** | Merged in `main`: opt-in loopback sidecar, kvm-web relay, Thermal tab, monitor alerts, agent tool and tests. It has run only against the simulated camera; the USB backend and temperature accuracy are unverified on a real camera. |
| S5 | 5G + WireGuard failover | **Partial** | kvm-uplink + API + docs built; stale-evidence replay and service-path namespace tests pass offline; never tested with a real modem, VPS, or WireGuard handshake. |
| S6 | Agent remote VLM | **Built** | `read_screen` (blank detection, cache, rate limits) integrated into recovery/diagnostics/Servers page, with an offline labeled synthetic-frame replay harness. Never run on a real X9 screenshot. |
| S7 | BIOS optimize mode | **Built**, core loop missing | Profiles, comparison, change plans, admin-only approval — but the design's step 4 (supervised experiment loop measuring batch effects) was never built, so "optimization" has no evidence mechanism. Experiment loop (plans/EXPERIMENT-LOOP-2026-12-19.md, issue #49): EXP01 model/comparison, EXP02 bench runner/report ingestion, EXP03 run orchestration and EXP04 experiment UI landed 2026-12-19, all offline-tested only; the loop exists end to end against fakes but is off by default, lacks the production netboot-write grant, and has never driven hardware. |
| S8 | `/site` rack map | **Built** | 2D scale elevation + 3D aisle walk with live state/power, versioned admin editing. INV07 offline fixtures round-trip two BMCs, peripherals and legacy `@console`, reject stale/simultaneous overwrites and preserve explicit 2D/3D navigation targets. Never laid out for the real rack. |
| S9 | Dual LUN / ACM gadget extras | **Not built** | |

## Research-only

| ID | Topic | Degree |
|---|---|---|
| R1 | Chip sparing / PPR map-out | Notes only — correctly so for research; [OPT04 #78](https://github.com/ShadoHax/ie421fa26/issues/78) cross-checked against `memtest.py`/`server.py`/`web/memtest.js` (evidence ladder + R1 revisit criteria, zero repair tools) |
| R2 | JTAG-as-gadget | Feasibility doc + probe script only; **deferred** (no approved adapter/interface; [OPT05 #83](https://github.com/ShadoHax/ie421fa26/issues/83) offline evidence-bound docs and fake-device tests) |
| R3 | Android IR emulator | **Deferred/stop decision documented** — [OPT03 #126](https://github.com/ShadoHax/ie421fa26/issues/126) rejects emulator/USB-passthrough as a product path; physical Android remains only a conditional side channel after exact-camera validation |
| R4 | Datacenter-science primer | **Done** — written and cross-linked from every feature README |

## The 13 original features

Scored criterion-by-criterion in the companion
[OUTLINE-VS-IMPLEMENTATION-2026-12-17.md](OUTLINE-VS-IMPLEMENTATION-2026-12-17.md). The
one-paragraph version: of the original 13, one is fully done (12 datacenter science), six
are built-and-awaiting-hardware or live acceptance (2, 3, 9, 10, 11, 13 in part), four are
partial with specific named blockers (1 persistence/kernel, 5 evaluation, 7 kernel, 8
slot-map), one is nearly unstarted (6 USB-NCM). Gaps visible only at criterion level and
worth not losing: serial-over-LAN now has an offline-tested browser surface but has not
been verified through that UI on a real target (feature 2); the UI's panel-visibility flags
only stopped hardcoding false on 2026-12-18 — panels acting on them is unverified end-to-end
(feature 13); memtest86+ and Clonezilla have never been live-booted though Alpine and
installers have (feature 1); and memtest evidence parsing plus reviewed-map draft filling
exists, but no end-to-end memtest-to-slot agent playbook does (feature 8).

## Hardware branch — nothing fabricated

Every custom hardware design has passed design checks only; none has a build or bring-up
record. Current state per artifact:

- **X10DRU 3U chassis** — Rev C.5 design committed 2026-12-17 (NVMe clamp-duct, thermal
  analysis). Fabrication release still `false`: ~21 measurement HOLDs gate cutting
  (M02 hole map, M09 riser, M22 NVMe bracket).
- **KVM16 16-port appliance** — carrier PCB **not fabricable as routed**: 147 unrouted
  connections, isolated pour, all trials exceed the 50-rivet shop limit; R4/R7 sense
  isolation unresolved. This is a redesign-level blocker, not a finishing task. USB
  selector: 425 unconnected, 32 courtyard overlaps (Nov 5 report, may be stale).
  Additionally the usb_gadget advertises bus-powered 250 mA while the 16-input selector
  wiring spec needs self-powered — a separate KVM16 gadget profile is owed.
- **VGA switchers (3-in/4-in)** — design-checked only; the 4-input variant choice for
  fabrication is unconfirmed; USB switching unimplemented, EDID unverified.

## Scope evolution since the original proposal

The original scope was a single-target OOB recovery KVM on one Raspberry Pi. What exists
now is broader in ways the original documents did not ask for: a **fleet-oriented
management hub** — multi-server dashboard with live screen snapshots, per-server focus
pages, multi-BMC console with per-target access control and takeover semantics, fleet
summary, routine checks, rack elevation + 3D datacenter walk, screen reading by vision
model, and a designed-but-unbuilt 16-port KVM appliance line. The semester MVP rows above
measure the original contract; this paragraph is the reminder that the implementation
effort has already gone well past it in breadth while the original acceptance gap —
physical hardware verification — remains the same shape.

## What this means for prioritization

1. **M8 evaluation still has no live evidence**, and it depends on capture + HID + GPIO
   hardware, not more software.
2. The highest-leverage single hardware item is the **capture path** (P2): it gates M5
   parity, M7 live screen interpretation, S6 verification, and both M8 fault runs.
3. Software-only items that could close without new physical access: S6 screen-read on a real X9
   screenshot (remote, read-only) and browser-path verification of the new serial console surface.
   The thermal camera branch is now merged; choosing and calibrating the camera is physical work.
4. NFS persistence (M4) is blocked on a kernel replacement decision, which is a
   platform risk item worth deciding explicitly rather than rediscovering.
