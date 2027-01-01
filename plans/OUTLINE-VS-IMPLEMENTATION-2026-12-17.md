# Original 13-feature outline vs. implementation — criterion by criterion

Compiled 2026-12-17; vocabulary corrected and extended 2026-12-18 after a review of what
"live" may honestly claim (strict legend below; one row downgraded for existence-not-evidence).
Companion to [SCOPE-VS-IMPLEMENTATION-2026-12-17.md](SCOPE-VS-IMPLEMENTATION-2026-12-17.md),
which is organized by the MVP cut-line IDs (M/P/D/S/R). This document instead walks the
**original 13-feature outline exactly as proposed** (`plans/README.md` at 31f64e6, 2026-10-16),
scores every original success criterion, and then covers the goals added *after* that outline.

Degree legend, strict (same as the companion): **Live** — verified end-to-end on real
hardware *through the product's own path*, with a dated record; running on the hub is not
evidence, and manual/hand-driven proofs count as "manual proof only", never Live ·
**Deployed** — running on the production hub, which says nothing about hardware correctness ·
**Built** — merged in `main`, tests pass — but tests are fakes/mocks unless noted, and
fake-passing is not hardware evidence · **Partial** — components exist, workflow
incomplete · **Not built** — nothing exists.

## The inherited prototype baseline

Everything the project started from (fall-2025 group-05 PiKVM prototype) is still working
and tested: HDMI→WHEP video (prototype — but note: no capture hardware on the current
platform, so this path is presently dark, see P2 in the companion doc), HID over `/control`,
USB media files, NBD client drives, GPIO power pulse. The two baseline rows the original
outline listed as **Missing** — auth/TLS/audit and the netboot catalog — are both **Live**
today. The original baseline is fully delivered; what the prototype never had is what the
rest of this document measures.

---

## Core features

### 1. Network Boot — *"Serve RAM-resident distro and utility images over the target's NIC, with iSCSI for persistent storage."*

| Original criterion | Degree | Evidence / gap |
|---|---|---|
| PXE/UEFI-HTTP boot into Alpine diskless, Debian Live, memtest86+, Clonezilla | **Partial**, partially live | Alpine rescue RAM bundle live-booted on the X9 (T8d); internet Debian installer and Ubuntu 26.04 installer booted live (T8b/T8c). memtest86+ and Clonezilla not yet live-booted. [BOOT02 #87](https://github.com/ShadoHax/ie421fa26/issues/87) adds reproducible offline utility recipes and menu fixture checks; [#109](https://github.com/ShadoHax/ie421fa26/issues/109) adds a powered-down-gated memtest button using configured virtual media (offline only). |
| Images run from RAM, no residual dependency | **Live** | For the rescue bundle (T8d). [BOOT04 #84](https://github.com/ShadoHax/ie421fa26/issues/84) adds offline builder tests (`serial_console`, `kvm_rescue_server` precedence, overlay warning trigger) and a T0–T5 boot timing worksheet; live timed boot capture remains open. |
| Pick image via `/api/boot-images` + Boot tab | **Live** | Catalog used in the live December boots. |
| Optional iSCSI/NFS persist path | **Partial** | iSCSI/tgt and the opt-in rescue work-storage runtime are built, off by default and untested live (DISK02 [#56](https://github.com/ShadoHax/ie421fa26/issues/56) offline LUN verification complete; DISK01 [#55](https://github.com/ShadoHax/ie421fa26/issues/55) both variants built in hosted CI, [run 50658740521](https://github.com/uiuc-ie421-hft-tech-fall-2026/group_07/actions/runs/50658740521) at `6ff54be`, 2026-12-20, before later `rescue-work` changes); NFS blocked — vendor kernel has no NFSD. [DISK04 #93](https://github.com/ShadoHax/ie421fa26/issues/93) separates package, portal, LUN and rescue session evidence offline. [DISK07 #96](https://github.com/ShadoHax/ie421fa26/issues/96) checks the approved bundle, idle single-writer export and owner evidence before R06. [DISK08 #81](https://github.com/ShadoHax/ie421fa26/issues/81) documents the kernel/export decision table, Ganesha `CONFIG_FHANDLE` failure, iSCSI link, and rollback conditions with offline refusal/undo tests only. Target mount and reboot proof remain open. [DISK05 #147](https://github.com/ShadoHax/ie421fa26/issues/147) stages all three reports from one verified iSCSI client in offline tests. [DISK06 #151](https://github.com/ShadoHax/ie421fa26/issues/151) carries transport provenance through the shared rescue-history importers, and the rescue-side export refuses observation sets whose three timestamps span more than 15 minutes; all offline. |
| Boot select audit-logged | **Built** | Mutating-API audit coverage. [BOOT01 #58](https://github.com/ShadoHax/ie421fa26/issues/58) offline fixtures show `netboot_request`/`submitted` is a receipt rather than an outcome; anonymous firmware fetches carry no user identity. |
| `GET\|PATCH /api/netboot` without colliding with `/api/files` | **Live** | In the baseline table, proxy-mode live boots used it. |

**Verdict: the boot-and-catalog core is live; the persistence half is blocked on the kernel decision (M4 in the companion).**

### 2. BMC Management — *"Connect a second isolated link to the BMC for power, telemetry, event logs, serial/virtual console, inventory."*

| Original criterion | Degree | Evidence / gap |
|---|---|---|
| Power on/off/cycle/reset over BMC | **Live** | Timed on the X9 2026-12-15 (T7). The Servers-panel power endpoint's authorization chain — session, role, per-target access, exact-match confirmation, audit — verified live on production 2026-12-18 (issue #6 record); actuation itself was already proven in the X10 acceptance pass. |
| Sensors into the dashboard | **Live** | X9 temperatures/fans/voltages in the Monitoring panel. |
| BMC event log / SEL | **Live** | SEL reads live; routine sweep even saves and proposes clears (approval flow fake-tested). [PAR15 #239](https://github.com/ShadoHax/ie421fa26/issues/239) · Offline on `codex/239-event-review`. Recent event review now filters and exports redacted pages separately from archive approval. Firmware acknowledgement writes remain unavailable. |
| Serial-over-LAN available in UI | **Built**, backend partially live | SOL works through IPMI (GRUB and BIOS setup verified live) and exists as an MCP tool. A bounded per-server browser surface is now merged — short sessions, role-gated input, no takeover. CON05 ([#64](https://github.com/ShadoHax/ie421fa26/issues/64)) tests current selection, authorization, endpoint drift, exact output cap and cleanup offline; the UI path still needs R05 on hardware. Reconciled against `e577e17` in [PAR01 #82](https://github.com/ShadoHax/ie421fa26/issues/82) ([parity addendum](IPMI-CONSOLE-PARITY-2026-12-18.md#reconciliation-2026-12-19)): `get_boot_device`/`get_bmc_users`/`get_bmc_network` remain MCP-only with no panel, and `#serial-panel`/`#inventory-bmc` lack live browser-path target proof. [PAR02 #118](https://github.com/ShadoHax/ie421fa26/issues/118) adds only the offline shared read-result boundary and fixtures for later native reads. [PAR03 #133](https://github.com/ShadoHax/ie421fa26/issues/133) adds only the offline network inventory parser/model and read-only ATEN/IPMI fixture coverage. [PAR05 #139](https://github.com/ShadoHax/ie421fa26/issues/139) adds only the offline BMC-native alert/PEF/SMTP inventory model, with no UI/MCP exposure or live delivery proof. [PAR07 #129](https://github.com/ShadoHax/ie421fa26/issues/129) adds only an offline metadata-only certificate decoder, with no BMC retrieval route or panel. Offline additions: clock/event destinations [PAR04 #137](https://github.com/ShadoHax/ie421fa26/issues/137), service/session policy [PAR06 #141](https://github.com/ShadoHax/ie421fa26/issues/141), sensor thresholds [PAR09 #144](https://github.com/ShadoHax/ie421fa26/issues/144), storage/RAID [PAR16 #146](https://github.com/ShadoHax/ie421fa26/issues/146), power detail [PAR17 #150](https://github.com/ShadoHax/ie421fa26/issues/150), identity/access policy [PAR08 #155](https://github.com/ShadoHax/ie421fa26/issues/155), POST codes [PAR18 #160](https://github.com/ShadoHax/ie421fa26/issues/160), KCS control and SSDP state [PAR20 #299](https://github.com/ShadoHax/ie421fa26/issues/299), narrow gateway reads [PAR10 #163](https://github.com/ShadoHax/ie421fa26/issues/163), server information panel [PAR11 #166](https://github.com/ShadoHax/ie421fa26/issues/166), bounded chassis identify [PAR13 #168](https://github.com/ShadoHax/ie421fa26/issues/168), controlled boot editing [PAR12 #173](https://github.com/ShadoHax/ie421fa26/issues/173), per-target fan visibility [PAR14 #179](https://github.com/ShadoHax/ie421fa26/issues/179), Dynamic DNS inventory [PAR19 #300](https://github.com/ShadoHax/ie421fa26/issues/300). PAR19 is offline parser/adapter evidence only, with no integrated driver read, gateway, UI, write or live verification. |
| BMC virtual console as fallback display/input | **Deployed** | The ATEN browser console showed real live frames (Debian login, 2026-12-11) and is the automatic fallback when capture fails; hardened 2026-12-17 (staleness, takeover admission, handshake validation). Input filtering by access tier enforced. |
| Inventory record per machine | **Deployed** | Inventory API, hardware profiles, component maps exist and serve the live UI — but no dated end-to-end live inventory capture is recorded, so this does not meet the strict Live bar. (Corrected 2026-12-18; was mis-graded Live on existence-not-evidence.) [INV01 #60](https://github.com/ShadoHax/ie421fa26/issues/60) offline fixtures now cover explicit unique binding, missing or duplicated IDs, FRU/SMBIOS conflict evidence and scan-timeout preservation; no deployment or live capture is claimed. |

**Verdict: beyond-specification complete on Supermicro; the SOL UI surface is built but still needs live browser-path verification. Multi-vendor is the open frontier (Dell management exists, no console dialect).**

### 3. BIOS-Level GPIO — *"Opto-isolated GPIO for power, reset, CMOS-clear; power-LED read; software interlock."*

| Original criterion | Degree | Evidence / gap |
|---|---|---|
| Remote reset pulse | **Partial** | Software complete; never wired to a target. |
| CMOS clear interlock (only when off) | **Partial** | Software gate exists; PIN02 ([#54](https://github.com/ShadoHax/ie421fa26/issues/54)) offline shim tests cover worker-boundary races, actor/role/token revalidation and line release. [Board instructions in W08](MANUAL-CHECKLIST-2026-12-19.md#gpio) require physical isolation from AC and additional service steps. Leave the output disabled. |
| Power state from LED as `GET /api/power/state` | **Partial** | Backend written, untested on hardware. |
| Opto-isolated wiring documented in pin map | **Built** | `config/gpio_pinout.conf` + `docs/GPIO.md` exist; pins ship disabled. |
| Actions audit-logged | **Built** | Same audit path as everything else. |

**Verdict.** No hardware acceptance. Test isolated button outputs and LED sense separately. An off reading cannot satisfy the boards’ CMOS service requirements.

### 4. Security & Uplink — *"5G fallback + WireGuard; authenticated TLS everywhere; audit every control action; redesigned dashboard."*

| Original criterion | Degree | Evidence / gap |
|---|---|---|
| HTTPS only, HTTP redirects | **Live** | Caddy TLS fronting everything. |
| Unauthenticated clients cannot actuate | **Live** | No-cookie sweep and viewer-role 403 sweep passed live. |
| Every mutation audit-recorded | **Live** | Including interrupted-upload audits and actor attribution. [UI07 #86](https://github.com/ShadoHax/ie421fa26/issues/86) adds offline concurrent-disconnect, `503` retry, and simulated `507` full-storage audit checks. On `main` since 2026-12-23, not deployed ([PR #7](https://github.com/uiuc-ie421-hft-tech-fall-2026/group_07/pull/7), [ShadoHax/ie421fa26#296](https://github.com/ShadoHax/ie421fa26/issues/296)): accepted netboot upload chunks are no longer recorded one by one (start, completion and other netboot changes still are), and refused or failed chunks are recorded at most 10 a minute per user. |
| Site failure → 5G + WireGuard still reaches dashboard | **Partial** | kvm-uplink software built; stale-evidence replay and service-path namespace tests pass offline; never tested with a real modem, VPS, WireGuard handshake or dashboard path. |
| Dashboard composition (video+power+boot+history) | **Deployed** | Exists and exceeds the sketch (fleet grid, rack views, per-server focus). |

**Verdict: security half fully live; uplink half is untested software waiting on a modem/VPS decision.**

### 5. Agentic Maintenance — *"An agent using the same interfaces as a remote engineer to diagnose and run routine remediation under supervision."*

| Original criterion | Degree | Evidence / gap |
|---|---|---|
| Classify screen states (POST error, BIOS menu, panic, boot loop, login, desktop) | **Built** | `read_screen` VLM pipeline with blank detection and rate limits, plus an offline labeled synthetic-frame replay harness. VID05 ([#40](https://github.com/ShadoHax/ie421fa26/issues/40)) reports coverage and conditional accuracy by state and source; live-frame acceptance remains open. |
| Root-cause hypothesis correlated with BMC telemetry | **Built**, partially live | Triage produces ranked hypotheses + first test; supervised read-only steps ran live on the hub. [AG04 #41](https://github.com/ShadoHax/ie421fa26/issues/41) Thirty shared cases check ordered causes, evidence and all four first tests in Python and JavaScript. |
| Two supervised playbooks end-to-end | **Partial** | Hung-host recovery playbook exists (propose BMC reset, act on approval) but has never run on a target; no second playbook has run end-to-end. AG01 ([#48](https://github.com/ShadoHax/ie421fa26/issues/48)) and AG02 ([#77](https://github.com/ShadoHax/ie421fa26/issues/77)) specify and offline-test one-server binding across playbook steps (AG03 [#130](https://github.com/ShadoHax/ie421fa26/issues/130) adds offline displayed-machine UI binding; R10 live acceptance remains open). AG05 ([#66](https://github.com/ShadoHax/ie421fa26/issues/66)) tests refusal on approval-time target or peer-evidence drift offline. [AG08 #236](https://github.com/ShadoHax/ie421fa26/issues/236) · Offline on `codex/236-repair-stop`. The repair journal blocks replay and requires independent boot evidence after a supervised reset. R04/R07 live proof remains open. |
| Destructive actions block on approval | **Built** | One-use digest-bound approvals, audited; CMOS hardware proof remains blocked by the service requirements in W08. |
| All agent actions audit-logged with rationale | **Built** | [DEL02 #232](https://github.com/ShadoHax/ie421fa26/issues/232) · Offline on `codex/232-grant-preview`. Owner grants persist with revision checks, diagnostic previews and takeover pause. The preview has no live execution path. [DEL03 #250](https://github.com/ShadoHax/ie421fa26/issues/250) · Offline on `codex/250-diagnostic-queue`. The offline sensor queue deduplicates alerts and local slots across restart with durable budgets. Live scheduling still requires R14. [DEL04 #251](https://github.com/ShadoHax/ie421fa26/issues/251) · Offline on `codex/251-reservation-recovery`. A simulated identify step shares target locks with manual operations and reconciles uncertain outcomes by reading only. R14 and separate action approvals remain open. |
| Measurable: accuracy, resolution rate, TTR | **Partial** | Offline scoring separates hardware and replay accuracy and a synthetic won't-boot replay runs through the real triage rules; no live evaluation has run. Offline checks cover frozen plans, episode matching, interrupted attempts, distinct fault counts and synthetic boot traces. [EV01 #35](https://github.com/ShadoHax/ie421fa26/issues/35) [EV02 #37](https://github.com/ShadoHax/ie421fa26/issues/37) [EV03 #38](https://github.com/ShadoHax/ie421fa26/issues/38) [EV04 #39](https://github.com/ShadoHax/ie421fa26/issues/39) [EV05 #42](https://github.com/ShadoHax/ie421fa26/issues/42) [EV06 #243](https://github.com/ShadoHax/ie421fa26/issues/243) adds the offline wider operator/agent comparison report; its repair counts incomplete/intervention attempts in cohort denominators while excluding incomplete attempts from timing credit. No live baseline exists. |

**Verdict: the machinery exists end-to-end in software; the two-playbook live proof and all measurement are unearned.**

---

## Extended features

### 6. USB gadget extensions — *"Emulate a USB NIC for cable-free PXE; research JTAG and other gadget functions."*

| Original criterion | Degree | Evidence / gap |
|---|---|---|
| Research note: which boards enumerate USB-net in firmware | **Not built** | Read-only probe tooling, a redacted intake template and a dated evidence-empty compatibility matrix exist; no board has been probed, so there are no evidence rows. |
| iPXE over CDC-NCM without target RJ45 | **Not built** | Profile-switch software exists but is off; no target has ever enumerated the NCM function. |
| Composite descriptor/bandwidth limits documented | **Done** | A dated endpoint budget is documented from upstream Linux 6.6 driver assumptions; the vendor kernel and descriptors still need verification. [USB06 #238](https://github.com/ShadoHax/ie421fa26/issues/238) also documents the offline dual-LUN result: adding a SCSI LUN does not add USB endpoints, but real controller/kernel/firmware evidence is still absent. |
| Clear fallback to physical NIC | **Done** | Physical NIC is and remains the primary path. |

**Verdict: unproven on targets — the probe tooling and compatibility matrix exist, and enumeration research is the cheap first step.**

### 7. Diskless NFS/iSCSI + NVMe — *"Small kernel, then root or data from the Pi; persistent writes survive reboot."*

| Original criterion | Degree | Evidence / gap |
|---|---|---|
| PXE small kernel then mounts root/data from Pi | **Partial** | The rescue bundle is designed for NFSv4 work-data persistence and now has an opt-in iSCSI work-storage runtime, but the hub kernel cannot serve NFS and the iSCSI path has never been verified on a target. |
| No re-copying multi-GB into RAM per boot | **Not built** | Blocked with the row above. |
| Persistent writes survive reboot | **Not built** | No reboot-persistence proof; the iSCSI runtime is built but unverified, while NFS remains kernel-blocked. |
| NVMe (not microSD) backing | **Partial** | NVMe recommended in BOM and present in chassis planning; unused for netdisk. |
| Measured boot time and link utilization per mode | **Not built** | |

**Verdict: the one feature that is truly blocked on a platform decision (kernel replacement), not on effort.**

### 8. Memory diagnostics — *"Localize the bad DIMM/slot from memtest; research chip sparing; slot→inventory→UI pipeline."*

| Original criterion | Degree | Evidence / gap |
|---|---|---|
| Documented memtest→physical-slot method | **Partial** | EDAC/SEL/locator pipeline into Diagnose exists, and a synthetic-only offline validator now checks reviewed-map candidates before installation. [INV03 #88](https://github.com/ShadoHax/ie421fa26/issues/88) adds offline EDAC/SEL/memtest join and ambiguity fixtures. Physical-slot proof still needs a reviewed real board map — none installed. |
| Research note: page-offline vs DIMM vs chip sparing | **Built** | Research notes exist (R1 stays notes-only, correctly; [OPT04 #78](https://github.com/ShadoHax/ie421fa26/issues/78) added the evidence ladder, boundary examples, and revisit criteria in [02-chip-sparing-mapout.md](08-memory-diagnostics/02-chip-sparing-mapout.md)). |
| Agent playbook: memtest → parse → highlight slot | **Partial** | `analyze_memtest` and the Diagnose review form can parse one transcript and draft a finding only for an exact reviewed-map locator. [INV04 #212](https://github.com/ShadoHax/ie421fa26/issues/212) adds an offline supervised workflow state machine joining entry selection, separate boot attestation, bounded transcript evidence, reviewed-map draft and operator decision, but no playbook has booted memtest on a real target or closed parse→highlight live end-to-end. |
| Honesty about impossibility without MCA logs | **Done** | Documented in the feature docs and UI empty states. |

**Verdict: pipeline built, proof chain incomplete — needs a reviewed X9 slot map and the end-to-end memtest playbook.**

### 9. Telemetry / thermal / CAD — *"Per-DIMM temps; CAD highlight; USB thermal camera preview."*

| Original criterion | Degree | Evidence / gap |
|---|---|---|
| Dashboard per-DIMM temps when exposed | **Built** | Panel exists with correct empty state — the X9 exposes no per-DIMM sensor, so it has never shown real data. [INV08 #91](https://github.com/ShadoHax/ie421fa26/issues/91) adds offline attribution/reordering/dropped-mapping fixtures; [#108](https://github.com/ShadoHax/ie421fa26/issues/108) adds persistent per-target fan-number labels. |
| SVG/CAD highlights failing slot | **Built** | Map API + SVG renderer + exact-match highlighting; never displayed a real board (no reviewed map). |
| Thermal camera preview in UI | **Built** | Merged in `main`: opt-in sidecar, kvm-web relay, Thermal tab, monitor alerts, agent tool and tests. Simulated camera only; no camera verified live. |
| Android-emulator stretch path researched | **Done as a stop decision** | [OPT03 #126](https://github.com/ShadoHax/ie421fa26/issues/126) documents why emulator/USB-passthrough is not a product path and what exact-camera evidence would be required for a physical-Android side channel. |

**Verdict: software ready on all three rows; each awaits one physical artifact (sensor-equipped target, reviewed map, actual camera).**

### 10. BMC deep dive / fans — *"ipmitool/Redfish probes; dump tooling; documented safe fan policy."*

| Original criterion | Degree | Evidence / gap |
|---|---|---|
| Scripted probes producing normalized JSON | **Built** | Sidecar probe pipeline. |
| One-click BMC inventory/schema dump | **Built** | Dump route added 2026-12-15 (67081a9). FAN04 `6d0d5ea` offline fixtures evidence per-section origins, degradation on missing, redirected or non-local resources and sentinel redaction through the real kvm-web binary; never run against a real Redfish BMC. |
| Documented fan policy leaving acoustic-max safely | **Built** | `docs/FANS.md` + adaptive per-zone controller, advise-only default, hand-back failsafes, recovery persistence hardened 2026-12-17, FAN01 ([#27](https://github.com/ShadoHax/ie421fa26/issues/27)) ownership-loss evidence and FAN02 target-bound restore-confirmation evidence added 2026-12-19. Raw mode/duty writes verified live on the X10 2026-12-18 (acceptance pass, with restoration); the controller itself never ran live; X9 refuses duty writes. |
| Agent suggests but never silently disables protection | **Built** | Approval flow with 30-min recheck and revert-on-limit. Until 2026-12-23 a lost reply or a hub restart during a change could record it as not applied and skip the recheck and revert. [PR #16](https://github.com/uiuc-ie421-hft-tech-fall-2026/group_07/pull/16) ([ShadoHax/ie421fa26#295](https://github.com/ShadoHax/ie421fa26/issues/295)) and [PR #22](https://github.com/uiuc-ie421-hft-tech-fall-2026/group_07/pull/22) ([ShadoHax/ie421fa26#303](https://github.com/ShadoHax/ie421fa26/issues/303)) fix this on `main`; not deployed or run on real fans. |

**Verdict: built end-to-end; the X10DRU live fan test is the single most valuable next step here.**

### 11. Triage-first + BIOS optimize — *"Ranked hypotheses before remediation; opt-in BIOS optimization with snapshots and approval."*

| Original criterion | Degree | Evidence / gap |
|---|---|---|
| Ranked hypotheses + next test on incident start | **Built**, partially live | Ran live in supervised read-only mode. |
| Quick-test catalog wired to tools | **Built** | LED/sensors/memtest/PXE/SEL test wiring exists. |
| Opt-in optimization mode with snapshots + per-batch approval | **Built** | The one criterion the feature README itself checks off (2026-12-15, fakes only). [FAN06 #211](https://github.com/ShadoHax/ie421fa26/issues/211) binds the admin approval to the exact reviewed batch and rejects BIOS/pending-write drift offline. |
| Fan/thermal awareness integrated in both modes | **Built** | Optimize mode reads the identity-checked controller policy and faults into plan warnings; fake-tested only, with no live plan run. [FAN06 #211](https://github.com/ShadoHax/ie421fa26/issues/211) snapshots that policy at review and re-checks it before checklist use or Redfish application offline. |
| Supervised experiment loop: snapshot, small batch, benchmark measurement, keep/revert | **Built**, offline only | The design's step 4 — the part that makes it optimization rather than static comparison. Being built as the experiment loop ([EXPERIMENT-LOOP-2026-12-19.md](EXPERIMENT-LOOP-2026-12-19.md), issue #49): EXP01 domain model + comparison engine, EXP02 bench workload runner + report ingestion, EXP03 approval-gated run orchestration, EXP04 propose/watch/decide web UI and EXP05 tuning suggestions validated by measurement landed 2026-12-19, all offline-tested only — the loop exists end to end against fakes, operator surface included. The netboot-write grant and restore-to-local path landed and deployed 2026-12-20 (production-verified read-only); no live runs yet — the acceptance criterion remains unreachable until those land. [PR #14](https://github.com/uiuc-ie421-hft-tech-fall-2026/group_07/pull/14) ([ShadoHax/ie421fa26#293](https://github.com/ShadoHax/ie421fa26/issues/293)), merged 2026-12-23 and not deployed, stops an abandoned run from still powering a server on or leaving the test image in the boot menu; deploy it before a first live run. EXP07a (#321) adds the offline POST-failure detection gate and rollback-proposal failure-injection evidence; it is not live auto-recovery. |

**Verdict: the approval/apply/verify scaffolding is the most complete agent feature, but the optimization core — measured before/after evidence — only started landing 2026-12-19 and has no live runs.**

### 12. Datacenter science — *"Primer + citations grounding the proposal claims."*

**Done** — primer, bibliography, and feature cross-links written (the only feature with zero open items).

### 13. Frontend / GUI — *"Full IA/design system for all operator-facing UI; KVM session UX; sensor charts; CAD FRU; thermal overlay; site map stretch."*

| Original criterion | Degree | Evidence / gap |
|---|---|---|
| Recovery without the old settings-only drawer | **Deployed** | Tabbed console UI in daily use. [#94](https://github.com/ShadoHax/ie421fa26/issues/94) adds a direct link to the existing authenticated camera reader on the Hub page, deployed December 19 at 18:04 UTC on `27f15c3`. Fresh local USB webcam frames and refusal of unauthenticated reader access were observed after activation; the owner reported those frames also appeared briefly in the BMC console fallback. The #94 follow-up uses a dedicated webcam mode and keeps signed HDMI links and server screen files on the console path. Separated browser playback remains open. [UI06 #190](https://github.com/ShadoHax/ie421fa26/issues/190) recorded synthetic browser evidence and found delayed diagnosis and empty-fleet setup gaps. [UI06 recheck #253](https://github.com/ShadoHax/ie421fa26/issues/253) confirmed the focused-drive, delayed-diagnostic and empty-fleet setup checks in a synthetic browser run, then reconciled the fixture with the integrated Review BMC events surface and rechecked per-server event attribution at desktop and keyboard-only phone widths. Compose-backed sign-in and R03 remain open. |
| Panels appear/hide by capability flags | **Built** | The configured flags from `docs/CAPABILITIES.md` are included in [release `a19176d14592`](PROJECT-PROGRESS-2026-12-19.md) as of 2026-12-19 UTC. Browser response to changed flags and target-side operation still require separate evidence. |
| Auth session required for mutating UI | **Live** | |
| CAD highlight + audit + triage in one machine view | **Deployed** | Servers/machine view composition exists. |
| Site-map stretch stub | **Built** | Far beyond a stub: versioned 2D scale elevation + 3D aisle walk. Never laid out for the real rack. |

**Verdict.** The configured flag code is deployed. Verify that each panel responds correctly when configuration or user role changes.

---

## Goals added after the original outline — and their status

The outline above is frozen at 2026-10-16. Everything below entered scope later, mostly
with the 2026-11-16 pivot from single-target recovery KVM to fleet management hub.

| Later goal | Origin | Degree | Notes |
|---|---|---|---|
| Platform pivot: Orange Pi 4 Pro hub | 2026-11-16 scope note | **Live** | [December 19 observations](PROJECT-PROGRESS-2026-12-19.md) recorded `a19176d14592`, `807646bb02c2` at 07:22 UTC, and the `e577e1780d2a` deploy (from `6fb2862a3a7a`; four core units active, zero failed). The active BMC sidecar remained disabled at startup. REL01/REL08 improve CI diagnosis and release-text checks; REL02's real WebSocket test passed hosted on both compilers on 2026-12-23 ([run 51441990024](https://github.com/uiuc-ie421-hft-tech-fall-2026/group_07/actions/runs/51441990024) at `1123329`); the full suite in that workflow still failed ([ShadoHax/ie421fa26#305](https://github.com/ShadoHax/ie421fa26/issues/305)). [REL03 #33](https://github.com/ShadoHax/ie421fa26/issues/33) Offline cleanup fixtures retained release A (128 KiB) for an unchanged service, reclaimed it after stop and deferred pruning on lookup failure. |
| Capture node (Pi 3B+) publishing video | pivot, P2 | **Partial** | Software exists; capture hardware absent — the top physical blocker. |
| Pico UART HID emulator | pivot, P3 | **Partial** | Firmware 1.1 host-tested only, never on hardware. USB01 #73 adds host-only observation evidence separating transport readiness from target input effect. USB02 `0c556ec` adds host-only release and capability-loss evidence; W07 remains the hardware gate. |
| Dedicated BMC/boot/capture interfaces | pivot, P5 | **Partial** | LAN guard built; adapters uninstalled. [NET01 #26](https://github.com/ShadoHax/ie421fa26/issues/26) offline fixtures cover read-only IPv4/IPv6 forwarding-policy evidence and named overlay ambiguity. NET02 adds disposable-namespace packet, DHCP-confinement, LAN-guard and teardown evidence. [NET03 #210](https://github.com/ShadoHax/ie421fa26/issues/210) adds lab-only reproducible preview, idempotent apply, partial-install rollback and route/unrelated-rule preservation evidence. [NET04](AGENT-TASKS-2026-12-19.md#net04) offline fixtures cover boot-lease loss/renewal across the menu, boot HTTP, iSCSI portal and rescue NFS configuration. Physical installation, production policy approval/installation, real DHCP/PXE/nfsd behavior and operator acceptance remain open. |
| D1 BMC-as-preferred-control-path | direction item | **Built**, partially live | See feature 2 — power live, console deployed, vmedia live on X9. |
| D2 hub-side monitor + notifications | direction item | **Live** (local webhook) | Local raise/clear on 2026-12-15. The monitor was inactive and disabled on 2026-12-19 UTC. Delivery to an external recipient still needs verification. [OPS06 #142](https://github.com/ShadoHax/ie421fa26/issues/142) adds an importable Grafana server-metrics dashboard validated offline only; private target comparison remains open in R11. |
| D3 unattended routine reversible tasks | direction item | **Built**, partially live | Daily sweep live on the hub (produced the X9 VBAT finding); approval flows fake-tested. |
| D4 fan policy/tuning over BMC | direction item | **Built**, fakes only | See feature 10. |
| Multi-server fleet orientation: dashboard grid with live screen snapshots, per-server focus pages, fleet summary | post-pivot growth | **Deployed** | In daily use; snapshots freshness work merged 2026-12-17. |
| Multi-BMC console: several targets, per-target access tiers, takeover semantics, viewer admission | post-pivot growth | **Deployed** | Hardened 2026-12-17 (the register's #1–#4 console issues closed). CON07 [#286](https://github.com/ShadoHax/ie421fa26/issues/286) proposes the private MCP keyboard path; focused offline fixtures passed, but activation and live input remain open. |
| Daily routine checks with dated reports | post-pivot growth | **Built**, live on hub | D3 above. |
| Hung-host recovery playbook | post-pivot growth | **Built** | Never run on a target. |
| Rack elevation 2D + 3D datacenter walk | S8 stretch, over-delivered | **Built** | Offline INV07 fixture covers two-BMC/peripheral/legacy-console round trips, edit conflicts and 2D/3D navigation; not yet laid out for the real rack. |
| X10DRU as second managed server | lab growth | **Partial**, live-verified in part | Approved acceptance pass 2026-12-18 (plans/X10-LIVE-VERIFICATION-2026-12-18.md): fan-mode/duty writes with restoration, console RFB transport with input, hub-driven eject/mount/arm/reset booting a RAM-disk image, and later moving video in the standalone browser. CON01 reconciles fresh painted video and complete-frame sharing offline. Remaining acceptance: embedded moving video, visible input/Wake, physical UI button clicks, persistent boot overrides, lower fan duty. Rescue boot before that was manual; 0.9 V VBAT warning open. [PR #27](https://github.com/uiuc-ie421-hft-tech-fall-2026/group_07/pull/27) ([ShadoHax/ie421fa26#274](https://github.com/ShadoHax/ie421fa26/issues/274)), merged 2026-12-23 and not deployed, fixes live-hub findings on `main`: board detection with an empty FRU (slow virtual-media cold start), the BMC-tab virtual-CD target, SEL event dates and blank sensor readings. |
| KVM16 16-port KVM appliance hardware line | hardware ambition | **Design only** | Carrier PCB not fabricable as routed (147 unrouted, rivet limit) — redesign-level blocker; USB selector worse; gadget power-profile mismatch identified. |
| X10DRU 3U chassis line | hardware ambition | **Design only** | Rev C.5 committed 2026-12-17; fabrication release false pending ~21 measurement HOLDs. |
| VGA switcher boards (3-in/4-in) | hardware ambition | **Design only** | Variant undecided; USB switching unimplemented; EDID unverified. |
| kvm-monitor unattended alerting daemon | D2 implementation | **Live** | Duplicate row of D2 for visibility. |
| Capture-node mediamtx relay architecture | pivot | **Partial** | Relay software exists; receiver unauthenticated warning open. |
| Console frame sharing to hub (agents see what the operator sees) | post-pivot growth | **Deployed** | Frame pipeline hardened 2026-12-17 (ordering, staleness). |
| Screen snapshots feeding the dashboard | post-pivot growth | **Deployed** | The close-time copy + generation-ordered publication merged 2026-12-17. |
| Orchestrated virtual-media boot (select ISO → mount → arm CD boot → power, with rollback) | user direction 2026-12-17 | **Live** (bounded) | Merged and live-verified same-day 2026-12-18: the X10 booted a RAM-disk image through the product API path — eject, mount, arm, reset — with the result visible in the post-reset BMC screenshot. Bounds: the physical Servers-page button click, rollback-on-real-failure, and persistent overrides are untested live; rejection/rollback paths are fake-verified. |
| Console-bridge eligibility unification (register #10) | issue register | **Live** (core mechanism) | Merged 2026-12-18 (bbb5278). Live-verified on the production hub same day: config edits reload without restart in both directions, invalid edits fail closed keeping the last-good config, the kvmconf group grant serves the targets — dated record in ledger issue #2. CON04 ([#52](https://github.com/ShadoHax/ie421fa26/issues/52)) tests access narrowing, unrelated reloads and credential rotation offline. Not yet live-proven: console-session survival across reload, password-rotation detection, zero-target idle mode. |

## The one-paragraph version

Of the original 13 features: one is fully done (12), six are built-and-awaiting-hardware
or live-acceptance (2, 3, 9, 10, 11, 13 in part), four are partial with specific named
blockers (1 persistence/kernel, 5 evaluation, 7 kernel, 8 slot-map), one is nearly
unstarted (6 USB-NCM). The original contract is roughly 70% delivered in software and
perhaps 40% in verified end-to-end reality — the gap between those numbers is the
project's single story: **physical acceptance, not code**. The later-added fleet-management
scope is paradoxically further along in daily use than some original items, because it is
pure software.
