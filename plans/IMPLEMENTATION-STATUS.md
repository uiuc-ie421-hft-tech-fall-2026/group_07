# Implementation status and integration order

## Hardware test pass and the deferred items (2026-12-15)

The hardware test plan's open items were worked through on the Orange Pi hub
and the X9. Results are in [HARDWARE-TEST-PLAN.md § 6](HARDWARE-TEST-PLAN.md#6-results-2026-12-15),
and what only a person can do is in [USER-TODO.md](USER-TODO.md).

- **Live:** proxy-mode netboot of the X9 with an empty menu, the Debian
  installer from the internet, the Ubuntu 26.04 installer from the Pi, and the
  Alpine rescue bundle in RAM (T8a–T8d); IPMI power, SOL and timings (T7);
  the no-cookie denial sweep (T0 step 4); alerts to a webhook (T10); the X9
  console screenshot; the IPMI sidecar's sensors and events.
- **Fixed on `main`:** `snponly.efi` for UEFI clients (0b72cbf), tmpfiles for
  every `/var/lib/kvm` folder a unit writes (b8853c6), rescue bundles on a
  100.64.0.0/10 LAN (743f1ee).
- **Built, merged, software only until deployed:** `ADDR=auto` for proxy
  netboot (085d52c); the `kvm-hub-lan` guard that keeps a CGNAT-numbered LAN
  reachable past Tailscale (ca29948); a hung-host recovery playbook that
  proposes a BMC reset and acts on approval (0938a29); Pico status frames and
  an absolute pointer, firmware 1.1 (e7ce580); iSCSI LUNs with tgt, off by
  default (a346221); IPv6 in the drive client and kvm-web's client-address
  path, plus the `test_simultaneous_uploads` stall fix (64cd4b3); the four
  deferred catalog routes: video token, internal audit, thermal policy and BMC
  dump (67081a9). The shipped `web/usb_client` and `usb_client.exe` were
  rebuilt with IPv6.

## Read-only diagnostic snapshot (2026-12-12)

The Diagnose page can now ask an operator to select one configured BMC and
collect a bounded, read-only snapshot: BMC overview, inventory, recent events,
and the hub console's local power/video observation, explicitly unlinked from
the selected BMC. The hub stores the latest result
atomically with source-specific availability and a `recorded-evidence-only`
label. This does not start a rescue boot, infer a fault, or actuate the target.
Commit `a246f54` passed the full host suite with 110 frontend tests. Release
`a246f547debe` is active on the Pi: an authenticated read-only run for
`x9-lab` returned observed overview, inventory, events, and explicitly
unlinked hub-console observation; the API and assets returned HTTP 200;
focused backend and UI tests passed there; and `kvm-usb`, `kvm-web`,
`kvm-hub`, and `kvm-bmc-video` were active. The temporary test copy was
removed. No rescue network, NFS, or target power action was enabled.
The panel also offers an expandable JSON view of the saved evidence, so
operators can review the readings behind each source status.
Commit `b053598` passed all 110 frontend tests. Release `b05359891b80` is
active on the Pi; the updated panel and script returned HTTP 200, a live
read-only run again observed all four sources, focused Pi tests passed, and
the four core services remained active.

## Live M7 summary and supervised work (2026-12-12)

The live authenticated fleet API reports one server and an accepted OpenAI
summary with `status=ok`, `stale=false`, and no error. The earlier upstream
HTTP 400 note below describes a dated failure, not the current state. No new
model request was made during this check.

The playbook now lets an operator record up to 20 bounded manual-work notes
after taking over a session. Each note is labeled `operator_reported` and
persisted with actor and time. Recording a note clears an older outcome check;
the operator can recheck the original read-only observation afterward. This
workflow records human work only and performs no target action.

Commit `9c77bf8` passed the full host suite, including 109 frontend tests.
Release `9c77bf88c625` is active on the Pi: the authenticated playbook API,
page, and script returned HTTP 200; 11 focused backend and 5 UI tests passed
on a temporary Pi copy; and `kvm-usb`, `kvm-web`, `kvm-hub`, and `kvm-bmc-video`
were active. The temporary test copy was removed. The new write route was
covered with a test session; no live operator work was falsely recorded.

## Reviewed component map foundation (2026-12-12)

Commits `e5b1367` and `c980001` add a read-only, authenticated
`/api/component-map/:id` for root-managed per-machine FRU maps and a Diagnose
table fallback. The API validates bounded maps, exact machine IDs and unique
slot/locator identifiers, and refuses symlinks. The UI highlights a FRU only
when an open recorded finding matches the reviewed slot label and source
locator exactly. The full host suite passed, including 108 frontend tests.
Release `c9800016d916` is active on the Pi: the live map request returned the
expected 404 because no reviewed X9 map is installed, the panel assets
returned HTTP 200, all 12 focused inventory/component API tests and both UI
tests passed there, and `kvm-usb`, `kvm-web`, `kvm-hub`, and `kvm-bmc-video`
remained active. Temporary test and staging copies were removed. A physical
board diagram and verified X9 slot map remain open; no physical location is
inferred from a generic BMC sensor or EDAC counter.

Commit `9b8c349` adds optional validated 1000-by-1000 regions to reviewed
maps. Diagnose renders those regions as SVG and colors an exact open-finding
match; maps without regions retain the table. The full host suite passed,
including 108 frontend tests. Release `9b8c349cab93` is active on the Pi:
the map API returned the expected 404, the updated panel and script returned
HTTP 200, all 12 focused inventory/component API tests and both SVG UI tests
passed there, and the four services stayed active. No board-specific X9 map
or physical coordinates were installed; temporary copies were removed.

## Rescue clock collector bridge (2026-12-12)

Commits `29c5a77`, `650fa9c`, and `6442d39` let `rescue-work clock`
atomically publish a bounded PTP sysfs discovery report on verified NFS work
storage, import newer validated reports through an opt-in hub timer, read the
latest and history through authenticated APIs, and review the latest device
list in Diagnose. Discovery is capability evidence only; synchronization,
offset, and drift remain unmeasured. The full host suite passed, including
106 frontend tests. Release `6442d39fb85e` is active on the Pi: the live
clock APIs returned HTTP 200 with `null` and an empty history because there
is no rescue snapshot, focused importer and UI tests passed, and `kvm-usb`,
`kvm-web`, `kvm-hub`, and `kvm-bmc-video` remained active. The new clock timer
is disabled. No rescue NFS or boot network was enabled, and the temporary
staging copy was removed.

Commit `c12df16` adds the latest imported EDAC and PTP observations to the
authenticated maintenance report as raw evidence or `null`. The full host
suite passed again. Release `c12df1698c0e` is active on the Pi: the live
report returned HTTP 200 with both fields and the existing
`recorded-evidence-only` label; the clock APIs still show no snapshot, the
clock timer remains disabled, focused importer and UI tests passed, and the
four services above stayed active. The temporary staging copy was removed.

## M7 outcome target safety (2026-12-12)

The existing playbook already rechecks the first read-only observation and
records `changed`, `unchanged`, or `inconclusive`; it does not claim repair.
Commit `8a4af3b` prevents a saved BMC session from comparing a replacement
target after the hub configuration changes. A missing original target stops
the follow-up and makes an outcome check inconclusive. The full host suite
passed. Release `8a4af3b3d63c` is active on the Pi, where all 10 playbook
tests passed, the authenticated live playbook read returned HTTP 200, and
`kvm-usb`, `kvm-web`, `kvm-hub`, and `kvm-bmc-video` remained active. The
existing live session's read-only follow-up and outcome routes both returned
HTTP 200; the outcome was `unchanged`, which is not a repair claim. The
temporary staging copy was removed. No target power or boot action was run.

## USB NCM profile software path (2026-12-11)

Commits `12558d7` and `295bb7c` add an opt-in ConfigFS profile switch for
`kvm`, `netboot`, and `full`, with a read-only default plan, mounted-media
refusal, UDC/function rollback, and a root-owned persistent profile file.
The default remains HID plus mass storage. The switch does not assign an IP
address, start DHCP/NFS, or claim target enumeration. Commit `b9fc46c` adds
an authenticated web profile API with an admin-only switch guarded by
`KVM_USB_PROFILE_ACTIONS=1`; the deployed service leaves that flag off.
Actual NCM target enumeration, firmware USB boot support, and network
isolation acceptance remain open. The full host suite passed these commits.
Release `295bb7cba2b6` was activated on the Pi; `kvm-usb` and
`kvm-web` restarted successfully, their services and `kvm-hub` and
`kvm-bmc-video` stayed active, and all eight focused NCM tests passed on the
Pi. The live read-only plan reported the original `kvm` function links and
bound UDC; NCM was not activated. The broader suite from a writable copy of
that release passed every safe target, including 104 frontend tests. Only
`test-system` refused the live `/dev/hidg0` as designed. Temporary staging
and test copies were removed after verification.

Release `b9fc46cee393` was then activated on the Pi. All 11 focused USB
profile tests passed there, and `kvm-usb`, `kvm-web`, `kvm-hub`, and
`kvm-bmc-video` remained active. An authenticated live GET returned HTTP 200
with `profile=kvm`, `actions_enabled=false`, and target enumeration unverified.
No live profile switch was attempted. Its temporary test and staging copies
were removed.

Commit `12baaaa` adds read-only USB profile status to the Boot panel. The full
host suite passed, including 104 frontend tests. Release `12baaaaf6c3d` is
active on the Pi; the authenticated profile API and new Boot panel assets
returned HTTP 200, all four services above remain active, and all 104
frontend tests passed on the Pi. The profile remains `kvm` with switching
disabled. The temporary staging copy was removed.

## BMC memory event and Redfish locator review (2026-12-11)

The Diagnose tab now offers an operator-triggered, read-only review of up to
50 BMC memory-related SEL candidates for the console's single named target.
It does not record a finding or infer a physical DIMM. On the live X9, the
button reported no memory event candidates and explicitly did not claim
memory health. Redfish sensor normalization now uses a DIMM identifier from
an explicit `RelatedItem` Memory resource when present; a generic `Memory`
context remains generic. The X9 does not expose that Redfish path, so this
normalization was verified with fixtures and on the Pi's focused tests.
Commits `a0f3299` and `f866137` passed the full host suite. Release
`f866137d00d6` is active on the Pi; the seven Redfish probe tests and three
memory-event UI tests passed there, and `kvm-web`, `kvm-hub`, and
`kvm-bmc-video` remain active.

## Live console and memory telemetry (2026-12-11)

The signed-in Pi console showed a complete Debian login frame with the BMC
source and, after connection setup, with Auto. Capture remains unavailable;
no target login or power action was attempted. The live server refresh, BMC
sensors and events, inventory lookup, rescue match empty state, and EDAC
lookup empty state were exercised in the browser. The X9 still reports a VBAT
warning and no individually named DIMM temperature sensor.

Commit `f6d9204` recognizes a slot explicitly named in a Redfish sensor
locator and the Redfish `Cel` unit in the DIMM temperature view; a broad
`Memory` context alone is not treated as a slot. Commit `6f08fba` carries a
reviewed EDAC collector locator into the memory finding form and record. The
source locator is evidence, not proof of a physical motherboard position.
Both commits passed the full host suite and the focused tests on the Pi.
Release `6f08fba139b8` is active with `kvm-web`, `kvm-hub`, and
`kvm-bmc-video` running. The Pi's broad suite passed every safe target from a
writable copy of the release; `test-system` alone refused the live
`/dev/hidg0` as designed.

## Feature 12 documentation (2026-12-11)

The science primer, source bibliography, and evaluation interpretation notes
are in `group_07_project-main/docs/`. Each Feature 1–13 README now links its
engineering motivation to the primer. This completes the planned writing
deliverable; it does not add runtime behavior or replace M8's two target fault
injection runs.

## Feature 6 USB NCM preparation (2026-12-11)

A read-only probe reports the hub's UDC, kernel ConfigFS NCM support, current
gadget function, and `usb0` presence while keeping target enumeration
unverified. It does not create an NCM profile or change the disabled boot
network. The Orange Pi kernel reports built-in NCM support, but no NCM
function or `usb0` is present. Target firmware and OS enumeration remain open.
Release `c164ac1` was activated on the Pi without restarting the gadget.
The probe and its two fixture tests passed there; `kvm-usb`, `kvm-web`, and
`kvm-hub` remained active, and netboot and the new EDAC timer stayed inactive.
The full host suite and every Pi safe test target passed for `c164ac1`;
`test-system` alone refused to run on the live `/dev/hidg0` as designed.

## Feature 8 software progress and Pi verification (2026-12-11)

`bf32621` lets an operator publish a bounded `rescue-edac` observation to
verified NFS work storage with `rescue-work edac`. `fed168c` adds an opt-in
hub timer that validates and imports newer observations to a private EDAC
JSONL store. Both changes passed the full test suite. An authenticated read
API now serves the latest raw EDAC observation and bounded history. Release
`b282d0c` was deployed to the Pi. The new EDAC timer stayed disabled, and no
rescue NFS or boot network was enabled. Live authenticated API checks returned
`null` and an empty history because no EDAC snapshot exists. An isolated
temporary export on the Pi passed import, deduplication, and symlink rejection.
The signed-in live page served the new browse control and history script.
The Diagnose tab can load the latest imported observation or choose one of 20
recent target/time entries, then requires an operator to review the JSON
and submit a memory finding; there is no automatic finding or
slot-to-physical-DIMM proof. Diagnose now has a labeled fallback view of
recorded slots, grouped by target and showing the newest finding state. A
board-specific CAD asset, memtest collection, and hardware acceptance remain
open.

The full host suite passed at `b282d0c`. On the Pi, `make -k test` passed every safe target
after the test binary's NBD shim was made independent of the Pi's real
`/dev/nbd0` (`3dba34e`). The unshimmed `test-system` target intentionally
refused to run because `/dev/hidg0` is present on the live hub. The live BMC
video readiness endpoint returned 200; that is not proof of a complete frame.

Feature 9's Monitoring tab now isolates BMC temperature readings whose sensor
names explicitly include an individual DIMM label, sorted hottest first and
using the BMC's own status. When no such sensor exists it says so; the hub
does not infer a DIMM temperature from inlet or CPU readings. This is a
software display path, not a verified sensor-to-physical-slot map.
Release `8d68ce3` was deployed and the full host suite and all Pi safe test
targets passed. The live X9 reports system, peripheral, and CPU temperatures
and a VDIMM voltage, but no per-DIMM temperature sensor; the new panel's
empty state is the expected result on this target. The Pi's unshimmed
`test-system` still refuses `/dev/hidg0` as designed.
The live `/api/video/health` check still returned `ok:false` with no frame
age. `kvm-bmc-video` remained active and its readiness endpoint returned 200,
but its journal had no new entry in the preceding 20 minutes; the missing
capture frame remains a hardware-path acceptance gap.

## Software preparation at `8432745` (2026-12-10)

Four focused commits added a bounded, read-only model interpretation of one
fresh capture image, a supervised playbook step that refuses stale or absent
frames, an authenticated operator route, and an explicit console button.
On the Pi there is still no capture frame, dedicated rescue boot interface,
NFS server, or reviewed rescue inventory snapshot. The operator requested
software preparation only for the rescue workflow, so the boot network and
NFS service remain disabled. Live image interpretation and target recovery
testing therefore remain open. The older status sections below are dated
snapshots.

## Recheck at `733065b` (2026-12-10)

Five focused commits through `733065b` added read-only BMC/rescue identity
candidate review and made repeated agent sensor checks compare warning states
instead of changing numeric readings. The full suite passed; the Pi runs
`733065b`. Live, the Inventory tab reported no reviewed rescue snapshots,
and the supervised agent completed the VBAT sensor read, event-log follow-up,
and unchanged warning-state recheck. The Pi's fleet summary currently has a
successful OpenAI result; the older API 400 note below is dated evidence.
No target action or automatic inventory link was made.

Three focused commits through `fe0235a` added an operator-triggered, read-only
outcome recheck of the first diagnostic observation. It persists the new
reading and reports unchanged, changed, or inconclusive without claiming a
repair. The full suite passed and the Pi runs `fe0235a`. The live console
rechecked the VBAT warning and reported unchanged. Commit `8258e86` made the
comparison and message specifically about sensor warning states; its focused
tests passed and the live console confirmed that wording on the Pi. The
operator still has to
decide and perform any supported remediation; no target action was taken.

Two later focused video commits (`1603456`, `ec0d6bb`) disconnect a connected
X9 viewer if it has no full frame after 20 seconds and identify that condition
separately from a transport disconnect. Both passed the full suite and were
deployed. The live console showed "BMC connected but sent no full frame;
capture selected" and unloaded the BMC iframe. The X9 screenshot CGI also
returned no image while `kvm-bmc-video` was stopped and no Pi-to-BMC iKVM
socket existed. Thus the current missing frame cannot be attributed solely to
the hub bridge; host video signal and BMC firmware capture still need direct
hardware diagnosis. A separate iKVM socket reappeared after the bridge was
started, so another viewer may also be using its single slot. The target was
not rebooted and its password was not reset.

Eight focused commits since `bb6489c` added a hub-selected supervised first
test, a guarded console action, read-only BMC inventory without a rescue
snapshot, a second BMC diagnostic step, and explicit fallback when BMC video
stalls. The full suite passed after each feature. In the live console, the
selected VBAT sensor test ran,
repeated its reading, and offered and completed an event-log follow-up. The
Inventory tab read X9 BMC firmware and board data without a DMI snapshot.
The BMC viewer connected but produced no frame during this check; the console
reported stale video and returned to the capture fallback. Capture hardware
itself remains absent.

The BMC/SMBIOS comparison exists for explicitly linked records, but no reviewed
rescue DMI snapshot exists on the Pi, so a live comparison remains untested.
The supervised playbook provides two read-only steps and a post-work outcome
recheck; a recovery action and proof of recovery still need a supported,
authorized target test. No target
reboot or password reset was performed. The remaining hardware and research
gaps below remain open.

The `virtual-lab`, `workspace-review-fixes`, `workspace-review-release`, and
`workspace-review-console` tips are already ancestors of `main`. The attached
merge note's open-branch list is historical. The full suite and three CI
workflows passed at `bb6489c`; these checks establish software behavior, not
target-hardware acceptance.

The latest software addition is an opt-in rescue inventory import timer. It is
enabled on the hub, but its manual run found zero snapshots. The NFS service,
rescue bundle, and dedicated boot interface were absent at the last live
check. The configured `192.168.66.1` boot network is disabled; inventory
collection, rescue boot, persistence, and target identity are still unverified.

The BMC/SMBIOS reconciliation and two-step read-only playbook now exist in
code; a linked rescue snapshot and recovery verification remain open. The optional capture/BMC
source switch is already implemented in `7f19cfd` (Auto, BMC, Capture, with a
retry path for a busy viewer). The optional Vite migration,
USB NCM, CAD/FRU map, thermal preview, 5G/WireGuard, and science primer are
separate stretch or research work. Physical capture/Pico wiring, GPIO polarity,
boot-network isolation, NFS deployment, power-action acceptance, and two
injected-fault evaluation runs require the corresponding hardware and an
operator-approved target test. This section supersedes the older branch and
deployment snapshots below; their observations remain dated evidence.

## Current software and hardware gap check (2026-12-09)

The software branch review after `99d3e35` merged the console video fallback, virtual-lab fixes, release rollback checks, and boot/media/NBD fixes. These are code and test results; the hardware acceptance below still needs direct evidence. The dated [2026-12-08 verification](VERIFICATION-2026-12-08.md) remains a snapshot of its earlier deployment.

| Plan | Now in the code | Still missing or unverified |
|---|---|---|
| M1 security | Authenticated console, TLS proxy, audit, and mutation gates. | Live denial checks for every mutation and video/control proxy path. |
| M2 GPIO | Reset, power LED, and CMOS interlock APIs with hardware-shim tests. | Confirm pin map, electrical isolation, polarity, and target behavior. Do not overwrite the Pi's local pinout configuration. |
| M3 netboot | Catalog, isolated boot assets, toggle API; a damaged catalog now stays intact and visibly degraded. | Dedicated boot interface or isolated VLAN, DHCP isolation, image deployment, and BIOS/UEFI target boot. |
| M4 rescue | Alpine builder and NFS work-storage helper. | Build/deploy one rescue image and NFS export, then verify a target boot and persistent marker. Storage hardware is still undecided. |
| M5 console | Rack and console, BMC bridge, media and NBD controls; capture remains visible until the BMC draws a frame. | Capture-node link, Pico HID parity, and repeated physical video/input checks. |
| M6 BMC | X9 IPMI telemetry, power controls behind capability gates, iKVM bridge and read-only fleet view. | Supervised power-mutation acceptance, SOL, virtual media, other vendors, and long-run iKVM reliability. X9 fan duty is not usable with the present driver and firmware. |

| M7 agent | Live read-only two-step playbook, persisted result, operator takeover and manual-work record, bounded fresh-image interpretation path, outcome recheck, and hosted agent approval machinery. The live fleet summary is healthy as of 2026-12-12. | Automated remediation acceptance and live image interpretation with an available capture frame. |
| M8 evaluation | Scorer and synthetic tests. | Two documented injected-fault runs with TTR and first-test correctness. |
| Extended 6–13 | JTAG probe, EDAC/DMI/PTP collectors and import APIs, inventory import, memory findings, reviewed FRU map API and UI, read-only diagnostic snapshot, monitor and rack view exist in varying degrees. | USB NCM target enumeration, real rescue snapshot collection, reviewed X9 physical slot map, thermal camera, 5G/WireGuard, and the cited science primer are not accepted. The Vite/TypeScript migration remains optional. |

The BMC video bridge now uses HTTPS for `web = auto`. The live X9's explicit URL was changed from HTTP to HTTPS after a TLS 1.0 probe. Because this older BMC cannot pass normal certificate validation, the bridge checks the SHA-256 fingerprint of its leaf certificate before sending login credentials. Other BMC clients using `verify_tls = 0` do not inherit that bridge-specific pin. A long-run video/input check remains open for the target.

The rescue work helper can now publish a DMI snapshot to verified NFS storage, and an opt-in hub timer imports new validated snapshots into the inventory API. The operator still mounts the rescue work directory and starts collection; no automatic rescue boot or target identification is claimed. A BMC/SMBIOS merge is the next software-only inventory step. The MVP hardware path needs the capture/Pico wiring and an isolated boot network before software tests can prove parity or rescue boot acceptance.

Reviewed 2026-11-15 against `SEMESTER-MVP.md`, the alternate dashboard plan, and all remote branch tips. This is a code and documentation inventory, not a claim of hardware acceptance. `main` was then the original prototype; it now contains this work through the Pi integration branch (e6f04be).

| MVP | Code status | Remaining evidence or work |
|---|---|---|
| M1 TLS, login, audit, `/control` auth | Implemented on `integration/semester-mvp` (now on `main`) through auth, Caddy, and upload integration. | Run on a Pi with trusted TLS, verify WHEP and all mutation paths through the proxy. |
| M2 GPIO reset, LED state, CMOS interlock | Implemented on `feature/3-gpio-bios-control` and included in integration, now on `main`. | Confirm actual pinout, electrical isolation, LED polarity, and powered-on CMOS rejection on target hardware. |
| M3 PXE/iPXE and boot catalog | Authenticated catalog, isolated firmware asset listener, root-only service control helper, asynchronous `PATCH /api/netboot`, and operator toggle UI integrated on `codex/semester-platform`, now on `main`. | Verify service toggling, DHCP isolation, and BIOS/UEFI boots on target hardware. |
| M4 Alpine rescue and NFS work storage | Builder, NFS tooling, iPXE chain entry, asset serving, and a preparation-status API integrated. | Deploy bundle and NFS export on Pi, boot real target, verify marker after reboot. NVMe backing depends on hardware. |
| M5 Dashboard | Management console in the planned layout (top status bar, video stage, console beside it; drawer on narrow screens) with Overview, Control (power on/off/cycle, reset, confirmed CMOS clear), Boot with rescue-storage checks, Media, Inventory, Diagnose (EDAC-drafted memory findings, history, report) and Activity. A BMC tab appears when BMC is explicitly verified, or when `/hub/api/fleet` lists exactly one named server, whose health, sensors and events the tab then reads through the hub (c6c2f12). Implemented without a build step; see `group_07_project-main/docs/CONSOLE.md`. | The console renders in a browser on the hub ([VERIFICATION-2026-12-08.md](VERIFICATION-2026-12-08.md), M5); video from the capture node and HID parity are still unverified. Thermal, CAD/FRU and agent-approval views wait on their backends. The planned Vite/TypeScript migration is optional. |
| M6 BMC power, sensors, SEL | A read-only Redfish probe, optional loopback telemetry-cache sidecar, authenticated proxy, and capability-gated Monitoring view exist, with one-hour sensor trends. Power actions (`on`, `off`, `force_off`, `cycle`, `reset`) are implemented through Redfish behind an explicit `POWER_ACTIONS=1`, and the console uses them when available. Fan control (D4) computes per-zone duties from BMC temperatures and advises by default. Behind `FAN_CONTROL=1` it writes through the shared BMC drivers (Supermicro X9 and X10 to X12, Dell iDRAC 7/8; 0b62b79), but it reads temperatures only from the Redfish sidecar, so it cannot run on the X9, which has no Redfish. The hub's X9 test board (firmware 3.19) also refuses the X9 duty write (50be2e0). The hub uses the X9 over IPMI and ATEN; the Redfish probe has been tested only with fakes, the sidecar returns 503 there with its capability flag false, and fan control has software tests only ([VERIFICATION-2026-12-08.md](VERIFICATION-2026-12-08.md), S2, M6, D4). | Run the probe against the actual server, retain sanitized fixtures, then try one power action by hand before enabling them. Until verified, keep `KVM_BMC_VERIFIED=0` and report `bmc:false`. |
| M7 Triage agent and supervised playbook | A deterministic read-only recommendation prototype exists. The capture path publishes an atomic still image and an authenticated endpoint rejects stale images. A live read-only observation endpoint combines GPIO power LED state, video heartbeat and the latest recorded memory finding; the console adds BMC health and shows the suggested first test. | Build image interpretation, one non-destructive test/playbook, session state, takeover, and approval flow. |
| M8 Evaluation | A validated run-record scorer calculates TTR and agent first-test correctness; no hardware run data found. | Inject two faults on target hardware, review expected tests, measure recovery, and retain reproducible evidence. |

The alternate dashboard plan also calls for inventory, monitoring, clock diagnostics, JTAG feasibility, maintenance findings, and reports. Rescue EDAC, DMI, and PTP discovery collectors can emit read-only snapshots; opt-in hub importers and authenticated APIs serve all three when a reviewed NFS export exists. A Pi USB allowlist probe detects unverified JTAG adapter candidates. An operator can review and import DMI inventory, draft a memory finding from a reviewed EDAC snapshot, or record one by hand; an authenticated JSON report exports these records with recent audit events. Boot-net ingestion on actual target hardware, a component map, diagnostic runner, offset/drift measurement, and verified JTAG operation remain open. Clock and JTAG still need a target/probe capability matrix. The VGA PCB branches are hardware design work and do not satisfy the management dashboard or BMC items.

## Platform change (2026-11-16)

The hardware is now an Orange Pi 4 Pro hub with a Raspberry Pi 3B+ capture node and a Pico input emulator ([ARCHITECTURE.md](ARCHITECTURE.md)). The code above was written for one Raspberry Pi doing everything, so the "implemented" entries hold for that layout only. These parts assume it and need work for the new platform:

| Code | Assumption | Needed |
|---|---|---|
| `src/main.cpp` keyboard and mouse handlers | Writes HID reports to `/dev/hidg0` and `/dev/hidg1` on the same board | **Hub side done:** `KVM_HID_UART` selects a framed UART link (`docs/HID-LINK.md`). CircuitPython firmware is in `firmware/pico-hid/`, tested on the host only. Remaining: run it on a Pico and a target, pick the hub UART. |
| `scripts/usb_gadget.sh`, USB media mount in `src/main.cpp` | ConfigFS gadget with HID and mass storage | Drop HID from the gadget; keep mass storage only if the hub supports device mode |
| `src/gpio.cpp` | Raspberry Pi `pinctrl` on the same board | **Hub side done:** a Linux GPIO character-device backend (`GPIO_BACKEND=chardev`, pins by chip and line or kernel name; `docs/GPIO.md`), tested against stand-in chips only. Remaining: wire and bench-test it on the hub. A client is still needed if the pins are wired to another board. |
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
| Hub gateway | `/mcp` for agents on other PCs with hub-issued tokens, `/ca.crt`, Hub page with per-OS setup, one- or two-port networking (`docs/HUB-NETWORK.md`) | P1 partial: capture and netboot paths absent. P5: BMC path over `end0.10` live; boot and capture networks incomplete ([VERIFICATION-2026-12-08.md](VERIFICATION-2026-12-08.md)). A bad-token `/mcp` request through Caddy (98b381c) and `console_screenshot` over `/mcp` (614e301) were seen on the hub; an agent on another PC with a hub token, `/ca.crt` and the per-OS setup have no recorded check |
| Fleet view | Servers page: every BMC target polled read-only, worst first, with an agent-written summary | The X9's power, sensors and SEL and a non-stale agent summary were accepted live on 2026-12-12; other BMC vendors remain unverified. The upstream model API 400 in [VERIFICATION-2026-12-08.md](VERIFICATION-2026-12-08.md) is dated evidence. |
| D2 alerts | The health check writes alerts to `/var/lib/kvm/agent/alerts.jsonl` and the Hub page lists them | These alerts are not delivered to people; `kvm-monitor` (below) notifies people from its own checks of the target and the fleet, and that delivery is not verified live ([VERIFICATION-2026-12-08.md](VERIFICATION-2026-12-08.md), D2) |

Since merged into `main`: a separate `kvm-monitor` service that notifies people (D2), from `claude/hub-monitor-gw` in f32a646, and fan control on the Redfish sidecar (D4), from `claude/bmc-fan-tuning-gw` in 69861ae. The `claude/hub-monitor` and `claude/bmc-fan-tuning` branches still on origin end in same-titled commits (8732f48, 3cf739d) that are not ancestors of `main`, which has 5cc655e and 48fe776 instead. Both features have software tests only ([VERIFICATION-2026-12-08.md](VERIFICATION-2026-12-08.md), D2, D4). Of the platform items, P1 is partial, P2 is blocked by the capture node and its link, P4 is unverified on hardware, and P5's BMC path is live while the boot and capture networks are incomplete ([VERIFICATION-2026-12-08.md](VERIFICATION-2026-12-08.md)); there is still no hardware run data for M8.

## Integration sequence

0. Bring up the platform (P1–P5 in `SEMESTER-MVP.md`). The steps below were first written for the single-Pi layout; on the new platform the hub takes the Pi's place.
1. Deploy `main` to the hub as a release (`scripts/deploy_to_hub.sh`; see "Updating the hub" in `docs/HUB-NETWORK.md`); on 2026-12-08 the hub ran 543dc7c plus local changes ([VERIFICATION-2026-12-08.md](VERIFICATION-2026-12-08.md)). Verify TLS, control, GPIO, and USB media on the target. As that file's netboot decision says, keep netboot disabled until a dedicated boot interface or isolated VLAN and target port are identified; then verify DHCP isolation and BIOS/UEFI boot.
2. Build and deploy the pinned Alpine bundle; register its `meta.json` boot URL, boot the target, then verify an NFS marker after reboot. Record hardware evidence before marking M3/M4 complete.
3. Finish the dashboard shell, capability-driven panels, and remaining boot/NFS status APIs against the authenticated backend.
4. Probe BMC and other hardware capabilities, then implement only supported adapters. Agent and evaluation work follows trusted observations and direct operator controls.
