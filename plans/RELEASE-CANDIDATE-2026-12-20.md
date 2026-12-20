# Release candidate review · 2026-12-20 UTC

Issue [#246](https://github.com/ShadoHax/ie421fa26/issues/246) / RUN02. This is a **candidate-only** change sheet: no activation, deployment, service restart, power action, media change or live-status advancement happened in this review.

## References and decision

| Item | Value |
|---|---|
| Running release evidence | `de1bbb2badf809f9c4897b48984aa73968d0aaf6` (`de1bbb2`, “Backport webcam audio and rolling dashboard to running release (#206)”), recorded in R03 as the December 20 audio-only release |
| Proposed candidate | `abd7b404338506f0605b5cae70c78da97a39353f` (`abd7b40`, current `origin/main`, “Merge DISK05 rescue export hardening”) |
| Relationship | The running ref is a release backport and is **not** an ancestor of `main`; the delta below is a direct tree comparison, not a simple fast-forward list |
| Application diff | 223 files, 23,469 insertions and 1,050 deletions under `group_07_project-main` |
| Release decision | **Do not activate yet.** Treat `abd7b40` as a candidate only until the operator confirms the current optional-unit/state table, a private backup, an inactive-use window, and the final staged-regression result; no owner activation approval exists in this issue |
| `#4` interaction | Issue [#4](https://github.com/ShadoHax/ie421fa26/issues/4) remains open and claimed for browser console/image-boot acceptance. Do not use this release window to perform those power, input, media or browser checks without separate explicit approval |

## Verification evidence available offline

| Check | Result | Boundary |
|---|---|---|
| Refs resolve | Both exact commits resolve locally; `abd7b40` is current `origin/main` at review time | Does not authenticate the running hub symlink |
| Activation fixture baseline | `PYTHONPATH=tests python3 -m unittest -v test_release_deploy.ActivateReleaseTest`: 52/52 passed | Fake systemd/release trees only |
| Hosted GitHub Actions on `abd7b40` | 5/5 red before usable logs (`BlobNotFound` on log fetch), matching the existing billing/no-start infrastructure failure | Not evidence of test failure, but also not passing CI; REL02/DISK01 remain blocked |
| Candidate staged regression | Exact `abd7b40` finished green in `/tmp/run02-main-staged.log` (`RC:0`) | Offline fixture regression only; it does not replace hosted CI or live post-checks |
| Read-only product API probe, 2026-12-20 07:40 UTC | Reported capabilities: agent, BMC and netboot on; iSCSI, thermal camera, USB NCM and WireGuard off. Monitor alert state read `running:false`; thermal camera and BMC/fan endpoints were unavailable; video health was up but frame freshness was missing | Read-only product-path evidence, not systemd unit state. It reveals enough release risk to hold activation pending operator review |

## Expected activation effects

`scripts/activate_release.sh` restarts only services that were already active and whose watched paths or units differ. There are **no systemd unit-file differences** between the two trees. `src/` changes mean activation's build produces a different `build/kvm-web`, so `kvm-web` is expected even though the source path itself is not a watch path.

| Service | Expected if active before activation | Evidence in tree diff | Operator effect |
|---|---|---|---|
| `kvm-web` | **Restart** | `web/` (34 files), `config/gpio_pinout.conf`, C++ sources under `src/`; rebuilt binary differs | Browser sessions, console websockets and UI clients can blip; operators should close active boot/media work first |
| `kvm-hub` | **Restart** | 13 `services/kvm-hub` files plus shared `services/kvm-mcp` | Hub APIs, agent workflows, fleet state polling and browser hub panels can blip |
| `kvm-bmc` | **Restart** | `services/kvm-bmc/probe.py` plus shared `services/kvm-mcp` | Fan telemetry/control ownership and BMC polling can blip; activate only when thermal ownership is safe |
| `kvm-bmc-video` | **Restart** | shared `services/kvm-mcp` | BMC console/video sessions can blip; avoid active viewers |
| `kvm-usb` | No watched-file diff | `scripts/usb_gadget.sh` unchanged | If active it should not restart for this delta; `usb_gadget_apply.py` is a helper, not the watched gadget script |
| `kvm-stream` | No watched-file diff | stream scripts/configs unchanged | No stream restart expected from this delta |
| `kvm-remote-snapshot` | No watched-file diff | script unchanged | None expected |
| `kvm-hub-net` / `kvm-hub-lan` | No watched-file diff | `services/kvm-mcp/hub_network.py` unchanged | None expected; they may already exit cleanly by configuration |
| `kvm-thermal-camera` | No watched-file diff | sidecar unchanged | None expected; if active, verify independently because it is optional equipment |
| `kvm-netboot` | No watched-file diff | `scripts/netboot_setup.sh` unchanged | None expected |
| `kvm-boot-http` | No watched-file diff | `scripts/boot_asset_server.py` unchanged | None expected |
| `kvm-monitor` | No watched-file diff | `services/kvm-monitor` unchanged | None expected; last user-facing notes describe it as disabled, but current state is unverified |
| `kvm-uplink` | No watched-file diff | `scripts/uplink_failover.py` unchanged | None expected; current enabled state is unverified |

The fixture suite checks the same activation rules for changed web/hub/monitor/uplink/USB inputs, unchanged stopped services, clean-exit network helpers, failed restarts, rollback and upload migration. Its fake activation log matches the selective-restart model: the combined fixture tree restart was exactly `kvm-web` then `kvm-hub`; isolated hub, web and pinout changes each restarted only their owning service; unchanged USB did not restart; and a USB-script change restarted `kvm-usb` before `kvm-web`. The fixture does not prove this exact production unit set or the state of optional units.

## Component delta table

| Component | Candidate delta | Release consequence |
|---|---|---|
| Web UI and `kvm-web` C++ | Broad console/dashboard/server-focus changes; camera viewer, capture eligibility, rack/inventory/fan/server-vitals/server-info surfaces, experiment controls, hardware profile UI, screen consent/diagnostic workflow, USB client assets, role/capability handling, GPIO/pin inventory, netboot control, memory findings and authentication/session handling | Rebuild and restart `kvm-web`; browser clients may need refresh; no status is live-proved by the UI diff |
| Hub service | Fleet and inventory merging, hardware profiles, node metrics, snapshot freshness/captions, playbook target binding, repair-plan preview, delegation policy, experiment orchestration, thermal tuning and screen-reading changes | Restart `kvm-hub`; pause agent/routine interactions during the window |
| BMC/MCP services | Typed read adapter and offline inventory models for network, clock/event destinations, service/session policy, certificate metadata, identity/access policy, alerts/PEF, thresholds, storage/RAID, power/PMBus and POST codes; generation detection, IPMI/Redfish/Supermicro/ATEN handling and fan/power support updates | Restart `kvm-bmc` and `kvm-bmc-video` because they share `services/kvm-mcp`; do not treat read models as live panel exposure |
| Rescue/history/storage tooling | Rescue handoff/history importers and bounded manual archive export, including same-boot/freshness validation and runtime/test changes | No managed service restart from these paths; rescue images/assets are separate build/deploy artifacts and are not updated merely by activating this release |
| USB helpers/client artifacts | USB gadget profile planner/rollback support, disposable-client manifest/build artifacts and served client binaries | No automatic gadget or target change; `usb_gadget.sh` itself is unchanged, and live USB enablement remains hardware-gated |
| Monitoring/reporting | Node-exporter metrics support and importable Grafana server-metrics dashboard artifact | Artifact import/comparison is manual; no external alerting receipt is proved |
| Installer/activation | Activation rollback now snapshots pre-existing unit state, restores overwritten units after failed activation, retires only units first installed by the failed activation, and protects the operator's release-independent GPIO override | Applies to the activation mechanics themselves; it does not remove the need for backup/operator review |
| Evaluation/lab/docs/tests | Wider offline evaluation/boot-cost/lab walkthrough material, planning/status updates and extensive fixture coverage | No runtime effect by themselves |

## Sessions and operations to keep clear of the window

Before any activation the operator must confirm all of these are inactive or explicitly accepted:

- active browser viewers or console/input sessions, especially BMC video consoles;
- boot-image uploads, transfers, one-shot boot orchestration, netboot writes or media mounts;
- disk/iSCSI sessions and rescue exports;
- fan-control ownership, thermal experiments or a pending hand-back;
- agent approvals, supervised playbooks or routine SEL operations;
- USB gadget profile transitions or disposable-client use.

## Optional-unit and state preflight

The 07:40 UTC read-only product API probe is recorded below without private network details. It does **not** replace `systemctl`/startup-state evidence: endpoint errors cannot distinguish an inactive optional unit from a configured backend problem. Fill the systemd column immediately before the window; do not activate from this sheet alone.

| Unit/state | Last documented expectation | Current state for this window | Required action |
|---|---|---|---|
| `kvm-monitor` | User notes say it was stopped with `ENABLED=0` after local webhook testing | product alert state read `running:false`; systemd state unknown | Record active/enabled state; if active, expect no code restart from this delta but include it in post-checks; reconcile why monitor output is absent |
| `kvm-uplink` | Optional and never verified with real modem/VPS/dashboard path | not exposed by the probe; systemd state unknown | Record active/enabled state; do not interrupt an active failover event |
| `kvm-thermal-camera` | Optional, off by default, no real camera qualified | capability false; reading endpoint unavailable, consistent with disabled or failed equipment | Record state; preserve any camera/fan ownership evidence |
| `kvm-netboot` / `kvm-boot-http` | Optional boot services | netboot capability/status enabled, control idle; boot asset service state itself unknown | Ensure no boot transfer is active and record unit state before any window |
| `kvm-iscsi` / target exports | Separate from the activation service list | iSCSI not configured; rescue/NFS state incomplete with persistence unverified | Ensure no disk sessions or rescue exports are active; do not treat the incomplete storage state as new regression evidence |
| `kvm-remote-snapshot` | Optional capture support | not exposed by the probe; systemd state unknown | Record state; no restart expected from this delta |
| `kvm-bmc` fan ownership | Fan control runs in the BMC service; restart risk matters even when the unit is active | BMC/fan endpoints returned unavailable; ownership and unit state unknown | Treat as a blocker until the operator explains the endpoint state, confirms safe ownership/hand-back, and rechecks it afterward |
| active viewers/sessions | Must be quiet for R02 | not exposed by the probe | Warn operator and close/defer sessions |

## Rollback criteria and limits

Invoke the runbook rollback inside the authorized window if any of these regress after activation:

- release pointer or release identity is wrong;
- TLS/login/core web response fails;
- expected core services fail or a restarted service does not return;
- console, hub API, fan telemetry/ownership or monitoring readiness regresses;
- new failed units appear or optional enabled units are missing relative to the preflight table.

Rollback preserves, rather than erases, operator/local state. It cannot undo BMC/server state changed after activation, fan or boot operations, media writes, uploads/state intentionally retained outside the release, external Grafana imports, or separately built rescue/netboot assets. Administrator-edited units are deliberately preserved by exact-match rules; rollback is not a configuration backup. A private backup remains a separate R02 prerequisite.

## Post-activation check table

Only after separate owner approval and activation:

1. Confirm the release symlink/hash and previous-release marker.
2. Check core units, failed units, timer results and optional units against the preflight table.
3. Check HTTPS/login without copying operational network details into the issue.
4. Confirm no new faults, unchanged fan ownership, expected console reachability and no interrupted upload/media/boot/disk operation.
5. Compare actual restarted units with the expected table above and explain every difference.
6. If anything regresses, use the approved rollback path and retest rather than patching production ad hoc.

## Still undeployed or outside the candidate

The candidate itself contains a large amount of software that has never run in production, including the BMC/MCP read-model family, server/hub UI revisions, node metrics/Grafana artifact support, experiment/delegation/repair preview surfaces, USB helper/client updates and rescue-history/export hardening. These remain Built/offline evidence until deployed and then separately verified.

Open work **not included** in `abd7b40` at review time:

- [PR #240](https://github.com/ShadoHax/ie421fa26/pull/240) USB07 ACM endpoint assessment;
- [PR #242](https://github.com/ShadoHax/ie421fa26/pull/242) USB06 dual-LUN prototype;
- [PR #244](https://github.com/ShadoHax/ie421fa26/pull/244) EV06 wider evaluation report;
- [PR #245](https://github.com/ShadoHax/ie421fa26/pull/245) RUN08 ledger refresh;
- active issue work such as #241/#239/#236/#232, #233, #211, #237 and #4.

None of those may be treated as part of this candidate unless merged into a new reviewed `main` and this sheet is regenerated.
