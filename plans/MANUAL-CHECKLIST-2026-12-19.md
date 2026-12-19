# Before leaving the apartment · Winter break handoff

19 December 2026 UTC · [Progress](PROJECT-PROGRESS-2026-12-19.md) · [Software assignments](AGENT-TASKS-2026-12-19.md) · [Feature map](FEATURE-MAP-2026-12-19.md) · [Separate fabrication work](HARDWARE-CHECKLIST-2026-12-19.md)

**The minimum win is one machine you can reach, see, recover and verify from outside the apartment.** Keep a working hub and a known-good server available while preparing the other. Use the first hour to decide whether that is feasible. The Pi already answers over Tailscale. Assume every new peripheral is missing until you find it. No thermal camera work this break. Normal cooling and temperature alarms still matter.

Use this as a work sheet. Check off only observed results. Write **blocked + missing part or person** beside anything skipped. The times are stop points in a 12-hour work budget, including two hours protected for handoff. Start downloads or backups early, in parallel with other work. If a part is out, spend its block on the fallback. A purchase that arrives after departure cannot close a physical dependency.

**Authority throughout.** You make the live decisions. A plan or last week's permission grants no agent permission today. Name each server, the exact action, allowed window and recovery plan before any power action, reboot, media change or fault. Approve production changes and experiments individually, including service restarts. Warn users before deployment. Never take over an active console without checking. Keep credentials, console contents, backup keys and the private cabling sheet out of Git and GitHub. Keep an independent recovery session open during access changes.

## What I expect you can finish in 12 hours

**Likely** assumes the currently reachable Pi, authorized logins and the existing BMC cables still work. **Conditional** needs parts, a helper, a maintenance window or an owner decision. **Later** keeps the work on the list. P0 takes precedence over P1, even if that uses a P1 time block. The time boxes below are maximum effort, not promises. A conditional item gets only the unused portion of its block.

| Priority | Work block | Likely in this visit | Conditional this visit | Later if blocked |
|---|---|---|---|---|
| P0 | W01 | Inventory, cable labels, photos, choose safe host | Correct existing airflow or mounting problem | Replacement parts, sustained thermal qualification |
| P0 | W02 | Travel laptop, hotspot, fresh SSH/admin, check password and expiry | Off-site backup restore check, second access device, contact helper | New remote power equipment or independent ISP |
| P0 | W03 | Service and startup audit, clock, storage, check rollback | Approve startup correction and rehearse a safe restart with an observer | Recovery after site power loss, unattended cold-start proof |
| P0 | W04 | Match both BMCs to boxes, preserve state, observe previews | Motion and input, SOL, battery service, second observation path | PR #20 deployment and complete #4 acceptance |
| P0 | W05 | Trace X9 networking and normal boot choice, inspect X10 disk/NIC | Verify one OS login, reserve address, prove normal boot and approved OS check | New NIC, alternate firmware setup, extra isolated segment |
| P1 | W06 | Record existing images, space and fallback | Attach spare SSD and reserve a single isolated client | New storage, export, M4 two-boot test and optional NFS |
| P1 | W07 | Identify data port and cable destination | T1 with a suitable cable, or already prepared Pico, one Linux probe | Two-board #12 evidence, T2/T3, new Pico build |
| P1 | W08 | Inventory gaps, leave controls safely disabled | One complete preassembled video or isolated GPIO kit | New wiring, T5 CMOS, T6 mode changes and latency |
| P0 | W09 | Review routine and alarms, gather accessible labels | External test alert and clear, verified board-map inputs | Independent monitoring service and service-only inspections |
| P0 | W10–W11 | Outside rehearsal, label each path, restore state, observe, write handoff | Demonstrate assisted recovery and approved reboot result | Any action requiring an absent helper or untested hardware |

**If you only have the equipment already connected**, spend W06–W08 on W02–W05 failures, restoring a reliable OS login, and W09 delivery. Skip buying or assembling parts during the last two hours. The fallback outcome is a remote software lab and whichever BMC operations you proved. Without an independently recoverable hub, a reachable host OS, a connected input path and dedicated storage, some target tests will still need another visit.

### Keep these jobs queued beyond departure

| Priority | Owner work | Time expectation |
|---|---|---|
| P0 | R01 CI account, R02 release decision, R03 role checks, R04 browser recovery | Inspect CI and exercise safe reads this visit if convenient. Plan release and disruptive acceptance separately. |
| P1 | R05 SOL, R06 persistence, R07 boot/media, R08 USB evidence, R09 inventory, R10 diagnostics, R11 routine | Record available parts and missing connections now. Complete remotely where W11 permits. |
| P1 | R12 thermal and BIOS policy, R13 fault runs | Advice, compare and dry runs remotely. Reserve disruptive work for an approved, recoverable lab window. |
| P2 | R14 policy, vendor parity, real carrier and alternate network trials | Decisions can be remote. Actual recabling and loss-of-link drills need independent recovery. |
| P3 | Parked thermal camera, Android alternative, dual LUN, ACM, chip sparing and JTAG | Retained under [OPT](AGENT-TASKS-2026-12-19.md#opt) and [USB](AGENT-TASKS-2026-12-19.md#usb). No time allocated this visit. |

## The 12-hour apartment pass

The inline forecast covers the first check or record in each item. Installation, replacement, restart, fault injection or settings changes mentioned within it remain conditional. Stop a block at its time limit and record the last verified step. If time collapses to two hours, use 20 minutes for W01, 40 for W02, 20 for W03 read-only checks and 40 for W10–W11. Leave hardware experiments for a return visit.

| Elapsed time | Work block | Result to keep if time is short |
|---|---|---|
| 00:00–00:45 | W01 · inventory and safety | Identify the machine that can stay available safely. |
| 00:45–02:00 | W02 · independent remote access | Establish a new session over a phone hotspot. |
| 02:00–03:00 | W03 · restart survival | Know what comes back and who can rescue the hub. |
| 03:00–04:30 | W04 · server and console access | Demonstrate video, input and an independent recovery route. |
| 04:30–06:00 | W05 · networking and local boot | One safe host boots normally with no installer or override. |
| 06:00–07:00 | W06 · rescue and data path | Identify one usable boot path and one dedicated data device or defer it. |
| 07:00–08:00 | W07 · USB and input | Prove and leave one known target attached, or rely on BMC. |
| 08:00–09:00 | W08 · capture and pins | Prove any ready fallbacks. Leave unqualified outputs disconnected. |
| 09:00–10:00 | W09 · sensors, alerts and records | Receive the alert away from the LAN. Record unresolved faults. |
| 10:00–11:00 | W10 · remote-only rehearsal | Start again from a fresh device/session, including recovery checks. |
| 11:00–12:00 | W11 · restore, observe and hand over | Safe resting state, contact plan and honest go/no-go per path. |

### W01 · Identify the equipment and the safe baseline

- [ ] **P0 · Likely** — Walk the power and network chains from outlet to router, switch, hub, management ports and host NICs. Photograph labels, trace cables, tag both ends, and record which outlet powers which device. Distinguish BMC management from OS networking. Record what drops together if the switch loses power.
- [ ] **P0 · Likely** — Find a spare bootable recovery medium, known data cables, spare Ethernet adapter, external SSD, keyboard/monitor and any already-built capture, Pico or isolated GPIO kit. Check available USB ports and independent power against [BOM and ports](BOM-AND-PORTS.md). No re-cabling of the only working access path during the trip.
- [ ] **P0 · Likely** — Inspect both machines for actual fans, shrouds, heatsinks, unobstructed airflow, secured cards and storage, stable mounts, supply count and warnings. Record cold/idle readings and current BMC fan owner. The X10 was an open bench with a transient temperature guard. **If safe unattended cooling or power is uncertain, leave that host off by owner decision.** Do not depend on a transient guard, a chat session or a web page.
- [ ] **P0 · Likely** — Identify one recoverable test host and one known-good fallback. X9 has the strongest wired PXE history but currently has read-only BMC access. X10 has the stronger product image-boot evidence but its OS NIC and persistent boot are unconfirmed. Record current power, boot disk, next-boot flag, mounted image, running OS and management permissions before changing anything.

### W02 · Make remote access independent of the apartment

- [ ] **P0 · Likely** — Confirm whether the login password exposed in the December 15 notes was changed. If uncertain, rotate it privately while locally present. Verify a fresh key-based SSH login, sudo access and a separate admin web login before closing the original. Keep the deliberate sudo policy intact. Store recovery credentials and second factors in an accessible private vault. Remove obsolete test accounts or temporary tokens only after verifying replacements.
- [ ] **P0 · Likely** — On the laptop you will travel with, disconnect apartment Wi-Fi and Ethernet. Over cellular or a separate network, reconnect to Tailscale, open the trusted HTTPS name from [AGENTS.md](../AGENTS.md), sign in and read both server cards, then open a **new** SSH session. Repeat in a fresh browser. Check VPN access policy, device expiry on **both** ends, MFA recovery, certificate renewal and a reachable backup device. Do not publish management listeners to the internet.
- [ ] **P0 · Conditional** — Establish one independent way back if the Pi itself disappears. Prefer a tested out-of-band path already available or a named local helper with a labeled cable/outlet photo and a narrow call-first procedure. An outlet controlled only through the Pi cannot recover the Pi. Keep router, switch, hub and server power independently identifiable. If nothing independent exists, record **no remote recovery after hub or ISP loss** and prohibit remote changes likely to sever the last path.
- [ ] **P0 · Conditional** — Back up working configuration, private credentials, service overrides, boot catalog and important state to protected storage away from the Pi. Check readability and a sample restore in an isolated location. Record the current and previous release and which data live outside the release. A release rollback does not restore configuration, boot order or user data.

### W03 · Check startup and recovery while someone can still intervene

Run this **read-only** inventory from a signed-in hub shell. Keep full output private. For each unit compare running state with startup intent. The timers trigger short jobs, so an idle job can be healthy.

```bash
date -u
readlink -f /opt/pikvm
cat /opt/pikvm-releases/previous
systemctl list-units --failed --no-legend
systemctl is-active caddy kvm-web kvm-hub kvm-bmc-video kvm-bmc kvm-stream tailscaled ssh
systemctl is-enabled caddy kvm-web kvm-hub kvm-bmc-video kvm-bmc kvm-stream tailscaled ssh
systemctl list-timers --all 'kvm-*'
systemctl is-active kvm-monitor kvm-uplink kvm-iscsi kvm-remote-snapshot
df -h /opt/pikvm
lsblk -o NAME,SIZE,TYPE,FSTYPE
cat /sys/class/udc/*/state
```

- [ ] **P0 · Likely** — At review time `kvm-bmc` was running but disabled. Confirm that the intended telemetry service will start on boot. Check its target, power policy and fan ownership before approving any change. Fan control belongs to the sidecar. There is no standalone `kvm-fancontrol` unit in this release. Keep BMC cooling autonomous. Verify that no host depends on the temporary bench guard before **any** hub shutdown.
- [ ] **P0 · Likely** — Check the running `kvm-stream` working directory and heartbeat. The observed working directory belonged to a pruned release. An active process alone gives no picture. If using BMC only, record that capture is unavailable and keep the known BMC fallback.
- [ ] **P0 · Conditional** — Confirm router and switch settings survive a normal restart, hub storage is healthy, clocks are plausible, and the expected BMC management link comes up automatically. Check local recovery media and how to regain access if the hub will not boot. With owner approval, a safe maintenance window, local console and independent cooling, rehearse a **planned graceful hub restart** and repeat W02 and the inventory. Never cut power to test this. If skipped, mark cold recovery unverified and keep remote reboots out of scope.

### W04 · Preserve a working screen and a way to intervene

- [ ] **P0 · Likely** — Check X9 and X10 battery alarms locally. If service is needed, use the board procedure and an approved outage, preserve settings and recheck time and boot order afterward. Record any unresolved alarm. Do not plan unattended BIOS changes against an unreliable clock or battery.
- [ ] **P0 · Likely** — Trace each BMC cable to the correct machine. Reserve stable addresses where authorized. Save the private mapping of product name, inventory ID, chassis label, BMC identity, OS interface, power outlet, console route and expected access. Verify the selected server against an independent local screen. Check serial redirection settings if SOL is needed. Keep a local keyboard available until W11.
- [ ] **P0 · Conditional** — Coordinate with the [#4 owner](https://github.com/ShadoHax/ie421fa26/issues/4). Observe a changing clock or counter on the named standalone and embedded BMC consoles. Compare the label, source and screenshot. On an approved control target at a harmless prompt, demonstrate one visible benign input response and a released key. For a sleeping display test Wake only when permitted. X9 read access should suppress ordinary input. Check its separate Wake policy. Do not assume other-target selection gives control.
- [ ] **P0 · Conditional** — Test a second independent means of observing recovery, such as BMC preview, SOL or an OS heartbeat. Document how to regain local control when a browser claims a stale session. If a frame stays black or a command cannot be seen taking effect, leave power, boot and media experiments blocked for that target. Preserve the known view and record the exact failure for the console owner.

### W05 · Make one host usable after a reboot

- [ ] **P0 · Likely** — Confirm a **host** NIC and bootable operating system on each candidate. If an appropriate X10 NIC/riser is already available and an approved safe service window exists, install and verify it using the equipment procedure. Otherwise give the wired X9 priority for network tests. A working X10 BMC can still serve virtual CD. It cannot supply OS Ethernet or prove that the host disk boots.
- [ ] **P0 · Likely** — Check X10's actual drive model, installation state and boot mode. The earlier RAM banner and a detected Intel card prove neither an installed OS nor a successful disk boot. With specific permission, verify an ordinary boot to the intended disk and a fresh OS login. Record the fallback order and any transient media or override. Preserve user data and stop at an installer prompt.
- [ ] **P0 · Conditional** — On one eligible host establish a stable lease, trusted OS login and usable health signal. From the hub verify the **host's** SSH banner or the chosen check and correlate it with actual OS identity. Record a proposed `os_check` for later review. Neither target had one configured. Check who can approve actions before raising any target permissions. Preserve X9 read-only by default.
- [ ] **P0 · Likely** — For X9 retain a verified local-disk fallback. The working PXE path used a one-time UEFI choice, and IPMI PXE overrides were ignored. Confirm the route into firmware from off-site before relying on netboot. Do not leave an installer first in the permanent boot order.
- [ ] **P0 · Conditional** — If a spare adapter exists, label and wire a separate boot segment, preserving hub access and BMC access. Keep forwarding and DHCP confined as intended. The Pi's forwarding settings require a policy review in both IP families before declaring isolation. If separation cannot be shown, leave shared boot experiments off and use the proven bounded paths only.

### W06 · Make rescue and persistence possible

- [ ] **P1 · Likely** — Keep a known bootable RAM image, its digest and the normal exit path. Verify menu entries point at existing assets and the image fits. Keep the dedicated read-only BMC share limited to approved machines and images. Record whether the proxy menu should remain enabled. Disable or remove nothing still needed by another user.
- [ ] **P1 · Conditional** — For M4 find a **separate hub-side** SSD with sufficient space and stable power. Record model, persistent ID, filesystem and mount policy. Verify the service would stop if the disk disappears instead of writing to the SD card. Never repurpose an unknown disk. There was about 16 GiB free on the Pi and no separate data disk in the inventory.
- [ ] **P1 · Conditional** — If ready, reserve a single isolated initiator and label the disposable data LUN. No shared writable ext4, no mounting its live backing file on the hub. Follow R06 remotely only if recovery, isolation and device identity are proven. Without that storage and link, keep the RAM demo and mark reboot persistence blocked. Do not swap the production kernel to chase NFS before leaving.

### W07 · Leave the right USB cable connected

- [ ] **P1 · Conditional** — With independent hub power and a verified data-capable port, try T1 using a **single** designated test host. Correlate the physical port, controller state, keyboard/mouse and storage on the host. Verify key release after closing the tab and pointer movement. Check firmware input during an already approved boot. Label the machine the cable actually reaches in the rack/console settings. Selection of another BMC must never redirect physical HID.
- [ ] **P1 · Later unless ready** — If T1 fails and a Pico is present, use the [firmware first checks](../group_07_project-main/firmware/pico-hid/README.md). Verify the correct UART, hub TX to GP1, GP0 to hub RX and ground, with no hub 5 V feed to the Pico. Confirm status back to the hub, keyboard and mouse only, and key release within one second of link silence on an isolated setup. Pico input cannot provide USB storage or NCM. Otherwise leave BMC input as the fallback.
- [ ] **P1 · Later unless ready** — For [#12](https://github.com/ShadoHax/ie421fa26/issues/12), if both target ports are accessible, record each cable/port, firmware version and Linux USB tree now. A target disconnected before departure cannot be tested later without a helper. If a profile trial is already approved, follow R08 for each target before parking the cable. Never change profiles under active media or a boot/data dependency. Leave normal HID functional. No automatic multi-host switching is assumed.
- [ ] **P1 · Conditional** — If a spare client PC and disposable drive are available, label the drive and ensure the PC itself remains reachable if T3 is planned. Otherwise postpone drive passthrough. Use only a reviewed client build after REL04.

### W08 · Complete only ready fallback paths

- [ ] **P1 · Later unless ready** — **Video capture, independent of thermal imaging.** If the Raspberry Pi 3B+, VGA converter, HDMI-to-CSI bridge, separate power and private link exist, assemble and secure them. Verify EDID/timings and the actual source host. Use [the capture guide](../group_07_project-main/docs/CAPTURE-NODE.md) on a release with the publisher restriction. Before enabling remote mode, restrict the publisher and confirm other hosts cannot publish. Confirm moving video, fresh snapshot and stale/recovery indication on disconnect/reconnect. Record ten paired stopwatch samples if ready. If a link is missing, keep BMC video and record the missing part.
- [ ] **P1 · Later unless ready** — **GPIO only with a reviewed isolated board and enough time.** Start disconnected from the target, with qualified help and the exact board diagram. Confirm line mapping, polarity, idle release, pulse widths and safe behavior on startup, termination and loss of control on the bench. Verify LED sense against actual on/off states. Keep any unverified lines disabled. Follow [GPIO](../group_07_project-main/docs/GPIO.md) and T5 with a person present. Treat every server pulse and any CMOS operation as a separate decision. Skip live CMOS for the trip unless a complete attended recovery and firmware restoration are available.
- [ ] **P1 · Likely** — Missing parts or time means no improvisation. Leave loose controls unplugged and record blocked T4/T5/T6. Spend the recovered hour on first-boot verification, SOL, map photographs or external alert receipt. Do not start a new dependency in the last two hours.

### W09 · Give the person off-site usable evidence

- [ ] **P0 · Likely** — Photograph board model/revision and visible DIMM silk-screen labels, populated slots, fan connectors, PSU bays and rack positions, without disturbing live parts. Capture orientation and one reference dimension. Keep photos private. Write down unavailable views. Record expected redundancy separately from detected supply count. Preserve a clean basis for a later [reviewed component map](../group_07_project-main/docs/COMPONENT-MAP.md).
- [ ] **P0 · Conditional** — Choose one private notification destination and the person who responds. Follow [MONITOR.md](../group_07_project-main/docs/MONITOR.md) after approval. Verify a harmless test raise and clear with receipt times on cellular, check routing, mute/escalation and what happens when the hub is unreachable. An on-hub daemon cannot report its own complete outage. Arrange an independent heartbeat check or explicit scheduled human check-ins. If alert delivery fails, treat unattended operation as unmonitored.
- [ ] **P0 · Likely** — Check the daily routine card, last run and unresolved battery warnings. Keep automated control, fan tuning, routine SEL clearing and delegation at the least privileges required. A configured agent provider implies no permission to send screenshots externally.

### W10 · Rehearse the winter-break workflow

- [ ] **P0 · Likely** — Put away the local monitor and keyboard. Use the travel laptop on an outside network with new sessions. Recover the private address from your own notes, sign in over HTTPS, connect SSH, inspect timers, open the correct server, see a changing image, compare power/sensors and reach an independent check. Verify phone delivery. Close and reopen the approved session. Record every step requiring a physical touch.
- [ ] **P0 · Likely** — Rehearse reading the release and rollback instructions without deploying. A release upgrade is optional and has its own R02 gate. If a reboot or image boot was already approved, prove **normal boot restored** from off-site with a real OS response. Stop on ambiguity. Do not repeat an unacknowledged action.
- [ ] **P0 · Conditional** — Test the local-help plan by walking the helper through identification only. If they cannot identify the right box with no guesswork, mark hands-on recovery unavailable. Reconfirm that the helper must wait for an explicit instruction for any action.

### W11 · Freeze the resting state

- [ ] **P0 · Likely** — Restore the intended disk/menu, media, firmware flags, fan ownership, temporary roles and tokens, and cable routing. Compare to the W01 record. Review activity, failed units, timestamps, storage space and thermal trends for at least the final 30 minutes. Make no new upgrades in this interval.
- [ ] **P0 · Likely** — Keep this handoff privately for **each** target. Record date, release, operator, label, safe resting power/OS, normal boot, BMC and OS paths, input destination, independent fallback, cable or outlet label, alert recipient, tested-from-outside time, last successful action, remaining blocks, rollback owner and next allowed operation. Reference secrets by vault item only.
- [ ] **P0 · Likely** — Give each path one result. **Remote-ready** means observed from outside with a tested way back. **Observe only** means readable with no proven recovery. **Local visit needed** means a wire, part, person or safe intervention is still missing. Power down unsafe equipment by explicit owner decision. A missing peripheral does not prevent offline software work.

| Before leaving, mark each row | Minimum proof | If absent over break |
|---|---|---|
| Hub and site recovery | Fresh outside login plus a separate way back | Read-only work on a reachable hub, no risky network or startup changes |
| X9 and X10, separately | Identified console, appropriate access, visible response, disk fallback, safe cooling | Keep affected server observe-only or off. Do not assume one proves the other. |
| M4 and testing rescue | Wired host, isolated data path, dedicated storage and recoverable boot | Build and simulate, defer target persistence |
| M7/M8 evaluation | Approved expendable host, health check, console, rollback and independent operator | Rehearse and score synthetic runs only |
| T1–T6 and NCM | Tested connections left in place on that exact machine | Schedule a helper or return visit for missing connections |
| Fan policy and BIOS | Reliable sensors, retained settings, intervention plan | Use advice or readback only |

### Private departure record to fill in

Copy this blank table into a private note. Keep a timestamp and evidence reference in each tested cell. Use **unknown** if you did not verify it.

| Field | Hub and site | X9 | X10 |
|---|---|---|---|
| Physical identity, cable label and power source | ___ | ___ | ___ |
| Safe idle state, cooling owner and remaining alarms | ___ | ___ | ___ |
| Outside login and independently tested recovery | ___ | ___ | ___ |
| Startup service / normal OS and boot fallback | ___ | ___ | ___ |
| Observed role, screen, input and alternate console | ___ | ___ | ___ |
| Host path, health check, export and attached media | ___ | ___ | ___ |
| Alerts received, last test, contact and recovery notes | ___ | ___ | ___ |
| Remote-ready / observe only / local visit needed | ___ | ___ | ___ |
| Next allowed step and action requiring a local visit | ___ | ___ | ___ |

## Manual software checks and owner decisions

These are follow-ups, **outside** the 12-hour budget unless needed to pass a W step. They are also the acceptance instructions for the [task list](AGENT-TASKS-2026-12-19.md). Run only where the relevant W row passed. For each run preserve UTC, release, target alias, actor role, initial state, exact product surface, expected and observed result, redacted evidence, restoration and remaining gaps. A dated product-path record is required for Live. Track the work in GitHub without operational details. Do not close unrelated issues.

- [ ] **R01 · Restore the CI service.** The repository owner should inspect GitHub Actions billing and available budget. Do not change spending without a decision. After resolution rerun both failing workflows on a known commit. Confirm actual build and test steps began and inspect skipped tests. See REL01–REL02.
- [ ] **R02 · Release change window.** Confirm current main, conflicts, staged WSL gate, prior release and private backup. Review `scripts/activate_release.sh` watch paths and expected disruptions. Avoid active viewers, boot transfers, disk sessions and thermal ownership. Warn the operator, deploy only the agreed committed ref via [the runbook](../AGENTS.md) and confirm the release pointer, TLS, login, service states, timer results, console, no new faults and unchanged fan ownership. Compare enabled and optional units separately. If readiness or identity regresses, invoke the runbook rollback in the authorized window and retest. A stage-only copy does not activate anything. Rebuild/deploy rescue assets separately.
- [ ] **R03 · Browser roles, access and media token.** Use disposable viewer, operator and admin sessions. Confirm viewer reads but cannot upload, send HID, start iKVM or actuate. Verify target-read restrictions for an operator. Check revoked sessions and capability changes in an already-open tab. Obtain a signed WHEP URL privately, exchange a valid offer without a cookie and check expired/wrong path refusals. Record negotiation separately from actual pictures. Inspect one redacted audit event per attempted mutation. Revoke temporary access.
- [ ] **R04 · #4 console and image boot.** Coordinate with the current claimant and use the reconciled build. Compare standalone and embedded motion, Wake, input and identity. With permission try simultaneous distinct servers and same-server takeover, confirming the unrelated viewer survives and stale images expire. For an explicitly approved UI image run, preserve old media, boot flags and state, click the actual Servers button once, verify the expected banner via an independent console, consumed one-shot flag and restored media/normal OS. Mark a second boot, persistent override and data persistence **separately**. Do not convert an uncertain reset into a retry or eject. Test forced rollback failures on fakes.
- [ ] **R05 · SOL, control and bridge.** After the browser SOL release, try a short read on a named redirected console. With separate permission send a harmless key, confirm its visible effect, busy refusal and no forced takeover. Observe the exact target and actor audit. In a lab or approved window check bridge reload with a viewer, credential rotation and zero-target idle. Verify sidecar versus per-server power availability, including the chosen role policy for quiet fan mode. Keep actual actuation independently gated.
- [ ] **R06 · M4 single-writer trial.** Use W05–W06, [iSCSI](../group_07_project-main/docs/ISCSI.md) and [the rescue guide](../group_07_project-main/images/alpine-rescue/README.md#optional-iscsi-work-disk). Confirm fixed initiator, isolated portal, approved dedicated pre-provisioned whole-device ext4 LUN 1, matching IQN and an iSCSI-enabled bundle. Boot to RAM, run `rescue-work mount`, `rescue-work status`, `rescue-work probe-write UNIQUE`, then sync and cleanly unmount. After an approved reboot to the same rescue, mount again and run `rescue-work probe-check UNIQUE`. Verify wrong token refusal and retained diagnostics. Record boot timings, bytes and session teardown. Restore normal boot and initial export policy. A target-side export test or tmpfs write is insufficient. NFS is a separate [conditional procedure](07-diskless-netboot/04-t9-live-test.md) for a compatible lab kernel.
- [ ] **R07 · Other boot and media paths.** Test one approved disposable image per run. Distinguish Debian Live from netinst, memtest86+ from a prior manual X10 sample, and Clonezilla's menu from an imaging operation. Stop before any install, restore or disk write. Compare ISO digest with the OS-visible optical device on X9, then restore attachment and access. Record firmware, catalog entry, source, timing and normal boot. For T2/T3 verify a disposable USB file and a spare client drive end-to-end, normal unmount and abrupt client disconnect. IPv6 is optional on an isolated approved path. Do not change public listener scope.
- [ ] **R08 · #12 USB evidence.** Follow the [dated matrix](06-usb-gadget-extensions/NCM-COMPATIBILITY-2026-12-18.md). Capture hub `python3 scripts/probe_usb_ncm.py` and profile dry run. On **each attached target** collect `python3 scripts/probe_usb_ncm.py --target` and `lsusb -t`. Correlate physical port and driver. After separate approval record firmware entry, DHCP, loader, HTTP and rescue network continuity without wired data fallback. Keep BMC recovery. A negative firmware result and a successful Linux test are different rows. Restore wired boot, original USB profile and input.
- [ ] **R09 · Inventory and memory.** Confirm machine identity before binding `inventory_id`. Review FRU versus SMBIOS, PSU count, installed capacity and conflicts. Import one dated inventory, EDAC and clock report by a supported path. Check latest and unavailable states, exact locator and SVG highlight with a reviewed map. Require an operator to record any finding. Never invent a bad module. Publish real rack positions and test 2D/3D navigation and concurrent edit rejection.
- [ ] **R10 · Agent and screen.** Create a least-privilege test token on the Hub page. From a second PC use the trusted CA and list targets/read sensors, then revoke. Obtain explicit data-export and spending consent before any model or AI lookup. Compare a permitted preview, browser frame and, if set up, capture against visible text, selected item, confidence, blank/sleep, cache and audit redaction. Run the supervised read-only test and follow-up on the right target. Inspect evidence, manual takeover and Verify. Use fakes for CMOS approval until attended W08.
- [ ] **R11 · Routine and alerts.** Inspect the daily card against its dated report and Activity. Choose whether routine log-clearing proposals should ever be granted. Keep off by default. Use a disposable fixture for save, digest, approval/decline and postcondition. Do not erase production logs to complete a checklist. Test confirmed AI profile edits separately from suggestions. Verify actual delivery and resolution in W09.
- [ ] **R12 · Fans and BIOS.** Review the [fan policy](../group_07_project-main/docs/FANS.md) with the selected BMC matched to the sidecar, fresh temperature thresholds, RPMs and an independent thermal observer. Separate sensor dump, advice, manual full mode, closed-loop duty, hand-back and tuning evidence. Keep low-duty, service-loss, load and tuning trials attended on suitable equipment. Require checks after the documented settling interval and verified hand-back. After battery retention is resolved, use [BIOS compare](../group_07_project-main/docs/BIOS-OPTIMIZE.md), record the baseline and choose UEFI/legacy intent. Approve only an exact batch, obtain separate reboot permission, read back and compare or restore. Never equate pending values with applied settings.
- [ ] **R13 · Two controlled evaluation cases.** Use a designated recoverable lab machine. Freeze acceptable first tests, actor, fault, recovery criterion, time source and emergency stop before each injection. Rehearse [the harness](../group_07_project-main/evaluation/README.md) without `--yes`. For hung OS require a working independent OS check, BMC access, fresh history and human decision. For won't-boot prearrange a reversible single-boot scenario and a proven return path. Approve every disruptive step separately. Preserve failed or partial runs. Score the two distinct hardware cases only after confirming host recovery. Compare replay separately. Defer if someone would have to visit to undo a failure.
- [ ] **R14 · Office-hours decisions.** Decide whether to retain the present VPN and PXE scope, allow an independent uplink trial, grant remote control per target, prioritize vendor parity writes, enable hosted inference, or sponsor optional USB, BIOS and delegation extensions. No tunnel migration, paid service or delegation is assumed. For S5 arrange modem, tunnel peer and a separate way back before testing interruption on a lab link. Time actual dashboard recovery and return to primary, with the under-60-second target. Never disconnect the only site uplink remotely.

### Additional conditional work to keep for later

- [ ] **P1 · Later · Boot firmware and serial.** If unattended X9 PXE is needed, document the original boot order and test the chosen UEFI path returning to disk before committing to it. Legacy OpROM remains optional after battery retention. Verify the correct SOL port and speed against firmware, stage a rescue console argument for that target and check the kernel log and login prompt through the product. Remove the override and verify the normal console.
- [ ] **P1 · Later · Network storage edge cases.** On an isolated, recoverable setup check a controlled lease change against the menu, rescue server, iSCSI portal and any NFS binding. If NFS is pursued on a capable kernel, verify RPC masking and restoration, export permissions, timed rescue, all three collectors and timer undo. Test SAN boot and throughput separately from RAM-root data persistence.
- [ ] **P1 · Later · Retire test residue without breaking boot.** Inventory old SOL/webhook logs, test credentials, downloads, dedicated share contents and menu entries. Check whether anything is still referenced or needed for evidence. Get a retention decision and protected copy before removal. If retiring media, first confirm no server is using it, then verify the menu, share permissions, rollback and normal boot. Preserve the limited share scope if retained.
- [ ] **P2 · Later · PSU and machine details.** On a qualified redundant lab setup only, arrange an attended, authorized redundancy alarm and recovery exercise with independent power supervision. Never interrupt a sole supply. Check presence versus fault, alert clearance and history. Compare exact board model and installed slots with the Servers Info panel, ensure AI guesses remain unconfirmed and hand-entered fields survive. Verify the provider-off prompt and rack shortcuts.
- [ ] **P2 · Later · Recovery alternatives.** If the VPN strategy changes, test a proposed replacement independently before retiring current access. If a UPS, independently reachable outlet or backup WAN is added, label its dependency chain and verify recovery without intentionally taking down the apartment. For WHEP, NBD IPv6, carrier and USB throughput, record separate client and transport results.
- [ ] **P2 · Later · Controller and BIOS trial.** On a recoverable attended rig, compare idle and loaded advice, verify safe ownership transfer and independently observe RPM and temperatures. Exercise hand-back and recheck after an hour of representative history and the 30-minute tuning interval. Emulate hub loss and broken telemetry on fakes first. A disconnected controller may be unable to restore the prior mode. Preserve firmware protection and do not plan low-duty experiments remotely.
- [ ] **P3 · Parked · Thermal imaging.** Retain the Linux radiometric camera selection, powered port, physical mount, distance and field of view, sample frame layout, reference calibration, region thresholds, alert delivery, CPU-load check and optional Android feasibility review. Resume only if you reopen [OPT01–OPT03](AGENT-TASKS-2026-12-19.md#opt).

### Where the older human checklist went

| [USER-TODO](USER-TODO.md) items | Updated destination |
|---|---|
| 1–5 | W02, W04, R03 and R10. Temporary sudo rule removal was already recorded. |
| 6–13 | W04–W08, stable lease, firmware/serial follow-up and alternate access decision. |
| 14–22 | R02–R06, R11–R14, residue review. Item 19's earlier iSCSI address fix landed. |
| 23–29 | R06–R07, R11–R12 and conditional storage tests. Keep the dedicated share and routine permissions narrow. |
| 30–35 | Discovery superseded by X10 evidence. Retain serial, lease, optional IPv6, evaluation and failover trials. |
| 36–41 | R10 and R12. Sample BIOS, bootloader, login and sleep separately. Check caching and redaction. |
| 42–45 | W04–W05, R04–R05, R09 and PSU follow-up. The X10 RAM banner does not settle disk boot. |
| 46–49 | Parked imaging above. |

Items 30, 42 and 44 predate the [newer X10 product-path record](X10-LIVE-VERIFICATION-2026-12-18.md). Do not repeat discovery, recreate the SMB share or assume a Redfish virtual-media endpoint. Direct IPMI commands remain capability evidence only. The [hardware plan](HARDWARE-TEST-PLAN.md) supplies T0–T12 details. Its old permission language is superseded by [AGENTS.md](../AGENTS.md).
