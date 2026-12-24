# Manual acceptance and owner decisions · 19 December 2026 UTC

[Physical installation and departure checklist W01–W11](MANUAL-CHECKLIST-2026-12-19.md) · [Task briefs](AGENT-TASKS-2026-12-19.md) · [Specific instructions](AGENT-TASKS-SPECIFIC-2026-12-19.md) · [Feature map](FEATURE-MAP-2026-12-19.md)

Use this companion for software checks, owner decisions and later acceptance. **Anything involving a missing cable, unsafe recovery, loss of cooling, battery, GPIO wiring or physical intervention still needs an on-site person.** W numbers refer to the apartment checklist. R numbers here are operator procedures. Each remains subject to the [production rules](../AGENTS.md). Obtain authorization for each action. Do not copy credentials, identifiers or private console evidence to GitHub.

## Priorities after setup

| Priority | Owner work | Time expectation |
|---|---|---|
| P0 | R01 CI account, R02 release decision, R03 role checks, R04 browser recovery | Inspect CI and exercise safe reads this visit if convenient. Plan release and disruptive acceptance separately. |
| P1 | R05 SOL, R06 persistence, R07 boot/media, R08 USB evidence, R09 inventory, R10 diagnostics, R11 routine | Record available parts and missing connections now. Complete remotely where W11 permits. |
| P1 | R12 thermal and BIOS policy, R13 fault runs | Advice, compare and dry runs remotely. Reserve disruptive work for an approved, recoverable lab window. |
| P2 | R14 policy, vendor parity, real carrier and alternate network trials | Decisions can be remote. Actual recabling and loss-of-link drills need independent recovery. |
| P3 | Parked thermal camera, Android alternative, dual LUN, ACM, chip sparing and JTAG | Retained under [OPT](AGENT-TASKS-2026-12-19.md#opt) and [USB](AGENT-TASKS-2026-12-19.md#usb). No time allocated this visit. |

<a id="access"></a>
## Account recovery and backup for W02

- [ ] **P0 · Likely** — Confirm whether the login password exposed in the December 15 notes was changed. If uncertain, rotate it privately while locally present. Verify a fresh key-based SSH login, sudo access and a separate admin web login before closing the original. Keep the deliberate sudo policy intact. Store recovery credentials and second factors in an accessible private vault. Remove obsolete test accounts or temporary tokens only after verifying replacements.
- [ ] **P0 · Likely** — On the laptop you will travel with, disconnect apartment Wi-Fi and Ethernet. Over cellular or a separate network, reconnect to Tailscale, open the trusted HTTPS name from [AGENTS.md](../AGENTS.md), sign in and read both server cards, then open a **new** SSH session. Repeat in a fresh browser. Check VPN access policy, device expiry on **both** ends, MFA recovery, certificate renewal and a reachable backup device. Do not publish management listeners to the internet.
- [ ] **P0 · Conditional** — Establish one independent way back if the Pi itself disappears. Prefer a tested out-of-band path already available or a named local helper with a labeled cable/outlet photo and a narrow call-first procedure. An outlet controlled only through the Pi cannot recover the Pi. Keep router, switch, hub and server power independently identifiable. If nothing independent exists, record **no remote recovery after hub or ISP loss** and prohibit remote changes likely to sever the last path.
- [ ] **P0 · Conditional** — Back up working configuration, private credentials, service overrides, boot catalog and important state to protected storage away from the Pi. Check readability and a sample restore in an isolated location. Record the current and previous release and which data live outside the release. A release rollback does not restore configuration, boot order or user data.

<a id="startup"></a>
## Startup inventory for W03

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
- [ ] **P0 · Likely** — Check the running `kvm-stream` working directory and heartbeat. The earlier review found a pruned working directory on the then-current release. Check again before drawing a conclusion about a later release. An active process alone gives no picture. If using BMC only, record that capture is unavailable and keep the known BMC fallback.
- [ ] **P0 · Conditional** — Confirm router and switch settings survive a normal restart, hub storage is healthy, clocks are plausible, and the expected BMC management link comes up automatically. Check local recovery media and how to regain access if the hub will not boot. With owner approval, a safe maintenance window, local console and independent cooling, rehearse a **planned graceful hub restart** and repeat W02 and the inventory. Never cut power to test this. If skipped, mark cold recovery unverified and keep remote reboots out of scope.

## Remaining software checks from the departure pass

- [ ] Record the original and fallback boot choices, BMC permissions and a validated per-machine `os_check` proposal. The first review found neither machine had one. Preserve X9 read-only unless the owner expressly changes it. Review the daily routine card, alarms, last run and access grants. Keep automatic log clearing and delegation off without an explicit decision.
- [ ] Check the actual boot menu and asset digests, available space, proxy policy, media retention and standalone SOL support before relying on them. Confirm effective IPv4 and IPv6 separation before expanding any link. A forwarding flag alone does not prove packet reachability. Retain the independent management route.
- [ ] Choose a private alert destination and escalation owner. Use [the monitor runbook](../group_07_project-main/docs/MONITOR.md) for an approved test and verify raise, clear, routing and mute behavior. An external heartbeat or scheduled human check-in is needed to detect complete hub loss.
- [ ] Walk the rollback instructions before a release. An authorized operator must verify active console, disk and boot consumers before making a change. Review actual deployment first. At 07:22 UTC on December 19 the release pointer was `807646bb02c2`, newer than the initial progress report.

## Manual software checks and owner decisions

These are follow-ups, **outside** the 12-hour budget unless needed to pass a W step. They are also the acceptance instructions for the [task list](AGENT-TASKS-2026-12-19.md). Run only where the relevant W row passed. For each run preserve UTC, release, target alias, actor role, initial state, exact product surface, expected and observed result, redacted evidence, restoration and remaining gaps. A dated product-path record is required for Live. Track the work in GitHub without operational details. Do not close unrelated issues.

<a id="r01"></a>

- [ ] **R01 · Restore the CI service.** The repository owner should inspect GitHub Actions billing and available budget. Do not change spending without a decision. After resolution rerun both failing workflows on a known commit. Confirm actual build and test steps began and inspect skipped tests. REL01 supplies the CI triage procedure; **2026-12-23:** hosted steps now start on the public repository. At `1123329`, [Linux build and integration tests](https://github.com/uiuc-ie421-hft-tech-fall-2026/group_07/actions/runs/51441990049) passed and REL02's loopback WebSocket test passed on both compilers, but [Commit tests](https://github.com/uiuc-ie421-hft-tech-fall-2026/group_07/actions/runs/51441990024) failed at `test-bmc-mcp` ([ShadoHax/ie421fa26#305](https://github.com/ShadoHax/ie421fa26/issues/305)), so later suites did not run. Skips seen before that point: capture receiver, optional stress upload and the Caddy WHEP proxy fixture. Open: a passing `Commit tests` run, its remaining skips and the owner's billing check.
<a id="r02"></a>

- [ ] **R02 · Release change window.** Confirm current main, conflicts, staged WSL gate, prior release and private backup. Review `scripts/activate_release.sh` watch paths and expected disruptions. Avoid active viewers, boot transfers, disk sessions and thermal ownership. Warn the operator, deploy only the agreed committed ref via [the runbook](../AGENTS.md) and confirm the release pointer, TLS, login, service states, timer results, console, no new faults and unchanged fan ownership. Compare enabled and optional units separately. If readiness or identity regresses, invoke the runbook rollback in the authorized window and retest. A stage-only copy does not activate anything. Rebuild/deploy rescue assets separately. [RUN02 #246](https://github.com/ShadoHax/ie421fa26/issues/246) prepared a candidate-only change sheet for `de1bbb2` to `abd7b40` in [RELEASE-CANDIDATE-2026-12-20.md](RELEASE-CANDIDATE-2026-12-20.md); current unit state, backup, staged-regression confirmation and activation approval remain operator gates.
<a id="r03"></a>

- [ ] **R03 · Browser roles, access and media token.** Use disposable viewer, operator and admin sessions. Confirm viewer reads but cannot upload, send HID, start iKVM or actuate. Verify target-read restrictions for an operator. Check revoked sessions and capability changes in an already-open tab. Obtain a signed WHEP URL privately, exchange a valid offer without a cookie and check expired/wrong path refusals. For [#94](https://github.com/ShadoHax/ie421fa26/issues/94), click View camera on the Hub page while signed in, confirm a changing image from the local webcam and close the viewer tab. In webcam mode, then select Hub capture and Default BMC; the webcam must never appear, including during fallback or reconnection. A copied HDMI capture token must not authorize the webcam reader. For [#206](https://github.com/ShadoHax/ie421fa26/issues/206), with audio configured, unmute the webcam player and confirm a known local sound. Check that the level and spectrogram respond, signed-out history is refused, and disabling/missing the microphone leaves video available. Keep audio and room observations out of server capture. The December 20 audio-only release `de1bbb2` separately verified Opus track metadata, fresh one-second level/spectrum measurements, absence of the server frame file, and 401 for unauthenticated history. A December 19 post-activation read of release `27f15c3` found the Hub page link, fresh webcam frames, an HTTP 200 loopback reader and a 401 unauthenticated hub reader. Record negotiation separately from actual pictures. Inspect one redacted audit event per attempted mutation. Revoke temporary access.
<a id="r04"></a>

- [ ] **R04 · #4 console and image boot.** Coordinate with the current claimant and use the reconciled build. Compare standalone and embedded motion, Wake, input and identity. With permission try simultaneous distinct servers and same-server takeover, confirming the unrelated viewer survives and stale images expire. For an explicitly approved UI image run, preserve old media, boot flags and state, click the actual Servers button once, verify the expected banner via an independent console, consumed one-shot flag and restored media/normal OS. Mark a second boot, persistent override and data persistence **separately**. Do not convert an uncertain reset into a retry or eject. Test forced rollback failures on fakes.
<a id="r05"></a>

- [ ] **R05 · SOL, control and bridge.** After the browser SOL release, try a short read on a named redirected console. With separate permission send a harmless key, confirm its visible effect, busy refusal and no forced takeover. Observe the exact target and actor audit. In a lab or approved window check bridge reload with a viewer, credential rotation and zero-target idle. Verify sidecar versus per-server power availability, including the chosen role policy for quiet fan mode. Keep actual actuation independently gated. For CON07 [#286](https://github.com/ShadoHax/ie421fa26/issues/286), after approved deployment, verify the MCP tool is advertised only at control/full, refuses a viewer-owned console, then delivers an explicitly approved harmless VGA key to the named target. Compare fresh screenshots and redacted audit; no reboot, power or media transition.
<a id="r06"></a>

- [ ] **R06 · M4 single-writer trial.** Use W05–W06, [iSCSI](../group_07_project-main/docs/ISCSI.md) and [the rescue guide](../group_07_project-main/images/alpine-rescue/README.md#optional-iscsi-work-disk). Confirm fixed initiator, isolated portal, approved dedicated pre-provisioned whole-device ext4 LUN 1, matching IQN and an iSCSI-enabled bundle. Before boot, run the [read-only preflight](../group_07_project-main/docs/ISCSI.md#rescue-preflight) with the approved manifest digest and an idle LUN. Stop on any block. Keep the [private capture sheet](../group_07_project-main/docs/ISCSI.md#r06-capture-sheet). Boot to RAM, run `rescue-work mount`, `rescue-work status`, `rescue-work probe-write UNIQUE`, then sync and cleanly unmount. After an approved reboot to the same rescue, mount again and run `rescue-work probe-check UNIQUE`. Verify wrong token refusal and retained diagnostics. Record boot timings, bytes and session teardown. Restore normal boot and initial export policy. A target-side export test or tmpfs write is insufficient. NFS is a separate [conditional procedure](07-diskless-netboot/04-t9-live-test.md) for a compatible lab kernel.
<a id="r07"></a>

- [ ] **R07 · Other boot and media paths.** Test one approved disposable image per run. Distinguish Debian Live from netinst, memtest86+ from a prior manual X10 sample, and Clonezilla's menu from an imaging operation. Stop before any install, restore or disk write. Compare ISO digest with the OS-visible optical device on X9, then restore attachment and access. Record firmware, catalog entry, source, timing and normal boot. For T2/T3 verify a disposable USB file and a spare client drive end-to-end, normal unmount and abrupt client disconnect. IPv6 is optional on an isolated approved path. Do not change public listener scope.
<a id="r08"></a>

- [ ] **R08 · #12 USB evidence.** Follow the [dated matrix](06-usb-gadget-extensions/NCM-COMPATIBILITY-2026-12-18.md). Capture hub `python3 scripts/probe_usb_ncm.py` and profile dry run. On **each attached target** collect `python3 scripts/probe_usb_ncm.py --target` and `lsusb -t`. Correlate physical port and driver. After separate approval record firmware entry, DHCP, loader, HTTP and rescue network continuity without wired data fallback. Keep BMC recovery. A negative firmware result and a successful Linux test are different rows. Restore wired boot, original USB profile and input.
<a id="r09"></a>

- [ ] **R09 · Inventory and memory.** Confirm machine identity before binding `inventory_id`. Review FRU versus SMBIOS, PSU count, installed capacity and conflicts. Import one dated inventory, EDAC and clock report by a supported path. Check latest and unavailable states, exact locator and SVG highlight with a reviewed map. Require an operator to record any finding. Never invent a bad module. Publish real rack positions and test 2D/3D navigation and concurrent edit rejection.
<a id="r10"></a>

- [ ] **R10 · Agent and screen.** Create a least-privilege test token on the Hub page. From a second PC use the trusted CA and list targets/read sensors, then revoke. Obtain explicit data-export and spending consent before any model or AI lookup. Compare a permitted preview, browser frame and, if set up, capture against visible text, selected item, confidence, blank/sleep, cache and audit redaction. Run the supervised read-only test and follow-up on the right target. Inspect evidence, manual takeover and Verify. Keep CMOS approval testing on fakes. [W08](MANUAL-CHECKLIST-2026-12-19.md#gpio) explains why an off indication cannot authorize clearing these boards.
<a id="r11"></a>

- [ ] **R11 · Routine and alerts.** Inspect the daily card against its dated report and Activity. Choose whether routine log-clearing proposals should ever be granted. Keep off by default. Use a disposable fixture for save, digest, approval/decline and postcondition. Do not erase production logs to complete a checklist. Test confirmed AI profile edits separately from suggestions. Verify actual delivery and resolution in W09. For [OPS06](AGENT-TASKS-2026-12-19.md#ops06), follow the [Grafana checks](../group_07_project-main/docs/MONITOR.md#grafana-server-metrics) on an approved private source. Confirm OS uptime against the selected host and record missing collectors.
<a id="r12"></a>

- [ ] **R12 · Fans and BIOS.** Review the [fan policy](../group_07_project-main/docs/FANS.md) with the selected BMC matched to the sidecar, fresh temperature thresholds, RPMs and an independent thermal observer. Separate sensor dump, advice, manual full mode, closed-loop duty, hand-back and tuning evidence. Keep low-duty, service-loss, load and tuning trials attended on suitable equipment. Require checks after the documented settling interval and verified hand-back. After battery retention is resolved, use [BIOS compare](../group_07_project-main/docs/BIOS-OPTIMIZE.md), record the baseline and choose UEFI/legacy intent. Approve only an exact batch, obtain separate reboot permission, read back and compare or restore. Never equate pending values with applied settings.
<a id="r13"></a>

- [ ] **R13 · Two controlled evaluation cases.** Use a designated recoverable lab machine. Freeze acceptable first tests, actor, fault, recovery criterion, time source and emergency stop before each injection. Rehearse [the harness](../group_07_project-main/evaluation/README.md) without `--yes`. For hung OS require a working independent OS check, BMC access, fresh history and human decision. For won't-boot prearrange a reversible single-boot scenario and a proven return path. Approve every disruptive step separately. Preserve failed or partial runs. Score the two distinct hardware cases only after confirming host recovery. Compare replay separately. Defer if someone would have to visit to undo a failure.
<a id="r14"></a>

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
