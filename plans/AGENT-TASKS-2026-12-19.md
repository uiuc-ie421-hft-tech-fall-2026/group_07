# Software and feature assignments · 19 December 2026 UTC

[Open the detailed version](AGENT-TASKS-SPECIFIC-2026-12-19.md) for file links, focused commands and worked test cases. Both versions use the same task IDs. Keep the two cards in sync when a task changes.

[Progress and first dispatch](PROJECT-PROGRESS-2026-12-19.md) · [Feature crosswalk](FEATURE-MAP-2026-12-19.md) · [Manual and apartment gates](MANUAL-CHECKLIST-2026-12-19.md) · [Fabrication only](HARDWARE-CHECKLIST-2026-12-19.md)

**151 proposed assignments.** P0 protects access, recovery, release integrity or evaluation evidence. P1 closes a core workflow. P2 expands coverage. P3 is optional, research or parked. These are engineering priorities, independent of what fits in 12 hours. None of these cards assigns ownership on GitHub.

- Claim one small result at a time through `gh` under [AGENTS.md](../AGENTS.md). Re-fetch first. Respect #4 and PR #20, claim #12 for target records and coordinate #18 via one active owner and separate scoped issues. A prerequisite means the named result must be available. It does not authorize work on a claimed file.
- Paths and commands start in `group_07_project-main/` unless marked `../`. Run Python in Ubuntu 22.04 WSL. Register new test modules in the applicable Make target. Strip **all** `GIT_*` variables from fixture Git subprocesses. The staged full hook remains required. Use temporary fake services and non-sensitive fixtures by default.
- Keep one writer per shared file, especially `hub.py`, `server.py`, `main.cpp`, `web/app.js`, `web/servers.js`, `Makefile` and the ledgers. Implement adapters and test modules independently, then let one integration owner register them. For a grouped capability, claim one field family or generation and repeat the card for the others. A passing existing implementation needs only the missing test or evidence.
- **Each handoff** includes issue, branch, changed paths, behavior before/after, exact test commands, observed results and skips, blocked live step and next owner. The **Write up** line names the additional artifact. Use the issue for short redacted notes and a dated plan for significant evidence. Push each commit, release the claim and update both status tables on a real status change.
- W refers to [physical installation](MANUAL-CHECKLIST-2026-12-19.md). R refers to [operator acceptance](REMOTE-ACCEPTANCE-2026-12-19.md). See [W08](MANUAL-CHECKLIST-2026-12-19.md#gpio) for board-specific limits. Leave CMOS clear on fakes for the X9 and X10. Product experiments, screen exports and changes on real equipment stay with the authorized operator. No code assignment grants production permission. For every PAR/ADM task use redacted offline fixtures, `make test-bmc-mcp test-hub-gateway` and, for UI work, `make test-frontend`. Assert role and target checks, no secret in result/error/audit and no unrequested mutation. ADM tasks deliver designs and simulations first. Issue separate implementation and live acceptance work for approved operations.

**Coordination update · 05:28 UTC.** Devin claimed [#24](https://github.com/ShadoHax/ie421fa26/issues/24) for state-aware server power buttons and the reboot versus power-cycle wording. Before editing server or overview controls and shared browser tests for UI, CON06 or PAR, recheck that issue. If merged, reuse its on, off and unknown-state fixtures. Preserve the separate per-target authorization tests in CON06.

| Group | Tasks | Acceptance route |
|---|---:|---|
| [REL · Releases, build evidence and service continuity](#rel) | 9 | R01–R02, W03 |
| [NET · Management isolation and remote reachability](#net) | 5 | W02–W05, R14 |
| [UI · Authorization, dashboard and capability behavior](#ui) | 7 | R03, W04 |
| [CON · BMC consoles, snapshots and per-server control](#con) | 8 | #4 reserved, R04–R05 |
| [VID · Capture, video health and interpretation](#vid) | 6 | W08, R03, R10 |
| [MED · Image boot and virtual media](#med) | 4 | R04, R07 |
| [BOOT · Catalog, PXE and RAM rescue](#boot) | 5 | W05–W06, R06–R07 |
| [DISK · Persistent rescue storage and retained results](#disk) | 9 | W05–W06, R06 |
| [USB · Direct HID, Pico, drives and NCM](#usb) | 7 | W07, R07–R08 |
| [PIN · Power, reset and CMOS interlocks](#pin) | 3 | W08, R10 |
| [INV · Inventory, memory localization and rack views](#inv) | 8 | W09, R09 |
| [OPS · Notifications, routine maintenance and evidence retention](#ops) | 6 | W09, R11 |
| [FAN · Fan control, Redfish and BIOS changes](#fan) | 6 | W01, W04, R12 |
| [EXP · Experiment loop and measured validation](#exp) | 7 | R12 |
| [AG · Supervised diagnosis and recovery](#ag) | 8 | R10, R13 |
| [EV · M8 evaluation and reproducible evidence](#ev) | 6 | W10, R13 |
| [DEL · Optional delegation beyond supervised workflows](#del) | 4 | Owner opt-in only, R14 |
| [PAR · Supermicro parity · read models and per-server UI](#par) | 19 | #18, R05, R14 |
| [ADM · Supermicro parity · proposed administration and maintenance](#adm) | 12 | #18, owner design decision before writes |
| [OPT · Parked imaging and research](#opt) | 5 | No departure time allocated |
| [RUN · Evidence collection and integration handoffs](#run) | 8 | Each row needs its own owner and the referenced manual gate |

<a id="rel"></a>

## REL · Releases, build evidence and service continuity

*Acceptance route · R01–R02, W03*

<a id="rel01"></a>

- [x] **REL01 · Separate CI capacity from test failures** · P0 · No preceding task
  - **Implement** — Read `../.github/workflows/{linux-upload,tests,rescue}.yml` and the check annotations for the reviewed SHA. Add a short CI troubleshooting section to `tests/README.md` with job-start, step and skip checks. Do not change billing.
  - **Verify** — Use `gh run view` on one zero-step failure and one started job. Show distinct classifications even if both conclude failure.
  - **Write up** — Run IDs, started steps and owner-only blocker.
  - [Specific instructions for REL01](AGENT-TASKS-SPECIFIC-2026-12-19.md#rel01)

<a id="rel02"></a>

- [x] **REL02 · Run the real WebSocket test in CI** · P0 · No preceding task
  - **Implement** — In `../.github/workflows/tests.yml` install a reviewed compatible websockets release into the actual test interpreter. Require the exact `websockets.asyncio.server` import and execute `ServedReadinessTest` alongside the full suite. Keep the lightweight fallback for local tests.
  - **Verify** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_video.ServedReadinessTest` must run a test. Remove the dependency in an isolated environment and confirm CI's preflight fails instead of turning green on a skip.
  - **Update · 2026-12-23** — [CON08](#con08) adds the missing successful `/bmc-vnc` client-upgrade fixture offline and names it in the same CI preflight. Hosted execution remains the REL02 gate.
  - **Write up** — Interpreter, dependency version and non-skipped result.
  - **Offline result / Blocker · 2026-12-19** — [Issue #30](https://github.com/ShadoHax/ie421fa26/issues/30) / PR #31 (`de0ec16`) merged the workflow install/preflight and passed local `websockets` 13.1 `ServedReadinessTest` (1/1, 0 skips). Left unchecked on that date: hosted GitHub Actions execution is blocked by the repository billing/spending limit ([R01](REMOTE-ACCEPTANCE-2026-12-19.md#r01)).
  - **Result · 2026-12-23** — [run 51441990024](https://github.com/uiuc-ie421-hft-tech-fall-2026/group_07/actions/runs/51441990024) at `1123329` on `main` (hosted, Python 3.12.16, `websockets` 13.1): the GCC and Clang jobs each imported `websockets.asyncio.server` and ran `ServedReadinessTest`, 1/1 with no skip (the logged HTTP 503 traceback is expected output). The step runs under `bash -e` before the full suite, so a failed install or import fails the job; an import with site packages disabled exited 1 locally. Both jobs then failed in `make test` at `test-bmc-mcp` (6 failures, 1 error in `CertificateMetadataTest`; [ShadoHax/ie421fa26#305](https://github.com/ShadoHax/ie421fa26/issues/305)), so this checks off REL02 only, not a passing workflow.
  - [Specific instructions for REL02](AGENT-TASKS-SPECIFIC-2026-12-19.md#rel02)

<a id="rel03"></a>

- [x] **REL03 · Detect services stranded on pruned releases** · P0 · No preceding task
  - **Implement** — In `scripts/activate_release.sh` separate release selection from pruning. Protect a release referenced by a managed live process working directory or executable, with exact resolved paths. Warn and preserve on uncertain ownership. Keep selective restarts.
  - **Verify** — `make test-release-deploy` with fake process roots, retention exceeded, stopped service, similarly prefixed paths, rollback and unchanged stream. Assert no unrelated restart and eventual reclamation.
  - **Write up** — Protected IDs and retained disk cost. The deleted stream cwd is a symptom, not proof of failed video.
  - [Specific instructions for REL03](AGENT-TASKS-SPECIFIC-2026-12-19.md#rel03)

<a id="rel04"></a>

- [x] **REL04 · Refresh both disk-client downloads** · P0 · No preceding task
  - **Implement** — Compare `client/clientside_usb.cpp` at `719a3df` against the last `web/usb_client` and `web/usb_client.exe` updates. Rebuild with `scripts/build_usb_clients.sh` on x86-64 Linux plus MinGW. Use an isolated `USB_CLIENT_OUT_DIR` before updating both artifacts together.
  - **Verify** — `make test-usb-client` plus native Linux and Windows disposable-drive smoke tests. Only offered drives may be served. Verify WSS, unmount and interrupted client cleanup. Flag unavailable OS coverage.
  - **Write up** — Source revision, compiler versions, both hashes and both test results.
  - [Specific instructions for REL04](AGENT-TASKS-SPECIFIC-2026-12-19.md#rel04)

<a id="rel05"></a>

- [x] **REL05 · Detect stale downloads before publishing** · P1 · After [REL04](#rel04)
  - **Implement** — In `scripts/build_usb_clients.sh` emit a sidecar manifest of normalized input digests, tool versions and output hashes. Add a test under `tests/` and register it in `Makefile`. Keep release downloads independent of cross-compilers on the Pi.
  - **Verify** — Change a copied input, a vendor header and one artifact byte separately. Each must invalidate the manifest. Verify the clean manifest without a rebuild.
  - **Write up** — Which inputs are protected and how to regenerate.
  - **Offline result · 2026-12-19** — [Issue #113](https://github.com/ShadoHax/ie421fa26/issues/113): compiler dependency files enumerate `clientside_usb.cpp`, `mongoose.c/.h`, `cJSON.c/.h` and the build script; the sidecar records those sorted digests, toolchain versions and both output hashes. `make test-usb-client-manifest` passed 8/8, `make test-install-scripts` 43/43, `make test-usb-client` and `make test-repo` 8/8 passed. Verification is read-only and needs no compiler; physical drive acceptance remains open.
  - [Specific instructions for REL05](AGENT-TASKS-SPECIFIC-2026-12-19.md#rel05)

<a id="rel06"></a>

- [x] **REL06 · Make installed versus startup state visible** · P0 · No preceding task
  - **Implement** — Add a read-only local report in `scripts/` and tests using injected systemctl output. Return release, service active/enabled/substate, timer trigger/result, presence of an expected heartbeat and missing optional dependencies. Never echo environment, command lines or secrets.
  - **Verify** — Feed active-disabled BMC, successful exited USB, inactive timer job, missing standalone fan unit, disabled optional monitor, failed timer and running stream without heartbeat. Report each distinctly.
  - **Write up** — Sanitized fixture report and restart-risk list.
  - [Specific instructions for REL06](AGENT-TASKS-SPECIFIC-2026-12-19.md#rel06)

<a id="rel07"></a>

- [x] **REL07 · Exercise an upgrade across the current gap** · P1 · After [REL03](#rel03)
  - **Implement** — Extend `tests/test_release_deploy.py` with old/new fake trees based on `a19176d14592` and main. Include the new camera unit, stream config, MCP and web changes. Preserve local drop-ins, explicit disable choices and rollback retirement rules.
  - **Verify** — `make test-release-deploy test-install-scripts`. Check failed Caddy refresh, new unit rollback, preserved local override, disabled uplink and pass-through of unchanged boot services.
  - **Write up** — Before/after restart matrix and rollback assertions.
  - **Result · 2026-12-19** — [#121](https://github.com/ShadoHax/ie421fa26/issues/121) adds integrated old/new activation fixtures for the `a19176d14592`-to-main gap. Forward activation and rollback restart exactly `kvm-web`, `kvm-stream`, `kvm-hub`, `kvm-bmc` and `kvm-bmc-video`; unchanged boot jobs and USB stay untouched, a deliberately disabled uplink stays stopped, the new optional camera unit is installed but not enabled, local drop-ins survive, and the storage timer is not re-enabled. Failed Caddy refresh returns the original pointer/config; automatic rollback now restores a pre-existing unit overwritten by the failed activation and retires only an unmodified new unit first installed by that activation, using exact matches to preserve independent administrator edits. `make test-release-deploy` passed 52 tests and `make test-install-scripts`/`test_system_units` passed 43 tests. Fake systemd/release trees only; no deployment or live rollback is claimed.
  - [Specific instructions for REL07](AGENT-TASKS-SPECIFIC-2026-12-19.md#rel07)

<a id="rel08"></a>

- [x] **REL08 · Normalize Linux-only release text** · P1 · No preceding task
  - **Implement** — Reproduce archive line endings from Windows and Linux. Add narrowly scoped LF rules to `../.gitattributes` for unit, timer and Linux config inputs. Avoid bulk rewriting unrelated files or binaries. Extend `tests/test_repo_hygiene.py`.
  - **Verify** — `make test-repo` with isolated archives under autocrlf on and off. Compare release sample hashes and confirm binary downloads unchanged.
  - **Write up** — Exact-match counts, exceptions and proposed deployment impact.
  - [Specific instructions for REL08](AGENT-TASKS-SPECIFIC-2026-12-19.md#rel08)

<a id="rel09"></a>

- [x] **REL09 · Fix the runbook health checklist** · P0 · After [REL06](#rel06)
  - **Implement** — In `../AGENTS.md` propose a minimal replacement of the blanket fan-unit check with core service readiness, expected optional units and fan ownership from the sidecar. Separate disabled-at-start from failed. Retain production restrictions. Coordinate protocol edits with the owner.
  - **Verify** — Walk the revised commands against saved REL06 fixtures and a missing core unit. A missing optional camera must not mask a failed web service.
  - **Write up** — Redacted expected output and owner-reviewed protocol diff.
  - **Offline result · 2026-12-19** — [Issue #71](https://github.com/ShadoHax/ie421fa26/issues/71) proposes core, optional and startup checks in `AGENTS.md`; [fixture comparison](REL09-HEALTH-CHECK-2026-12-19.md) covers missing web, absent optional camera and active-but-disabled sidecar. The owner approved the merged runbook/`AGENTS.md` diff in [PR #95](https://github.com/ShadoHax/ie421fa26/pull/95); the R02 live check remains open.
  - [Specific instructions for REL09](AGENT-TASKS-SPECIFIC-2026-12-19.md#rel09)

<a id="net"></a>

## NET · Management isolation and remote reachability

*Acceptance route · W02–W05, R14*

<a id="net01"></a>

- [x] **NET01 · Explain effective forwarding policy** · P0 · No preceding task
  - **Implement** — Extend the reporting path in `services/kvm-mcp/hub_network.py` to report IPv4 and IPv6 forwarding, interface role and whether isolation is established, unknown or contradicted. Treat missing permissions and firewall data as unknown. Do not modify host routing.
  - **Verify** — `PYTHONPATH=tests python3 -m unittest -v test_hub_lan_guard` with enabled forwarding, explicit isolation, unreadable settings and VPN overlap. Reproduce both flags on without claiming packet reachability.
  - **Write up** — Decision table, including what needs an isolated packet test.
  - [Specific instructions for NET01](AGENT-TASKS-SPECIFIC-2026-12-19.md#net01)

<a id="net02"></a>

- [x] **NET02 · Prove separation on a disposable network** · P0 · After [NET01](#net01)
  - **Implement** — Added `tests/test_network_separation.py` following `test_uplink_failover.py`. It models management, boot, capture and an independent uplink. Intended allow/deny traffic and the existing LAN guard are tested separately. Production code is unchanged; the test module is registered in `make test-uplink` as required for a new fixture.
  - **Verify** — Ubuntu-22.04 WSL, running as root in the staged disposable copy: all eight fixture tests passed without a fixture skip. The run asserted DHCP confinement, no cross-zone forwarding in IPv4 or IPv6 while the authorized management path still worked, and cleanup after a forced early failure.
  - **Write up** — 2026-12-19 offline evidence: packet-path matrix, prerequisites and teardown proof are recorded in the specific card. This does not install adapters, reproduce the production firewall policy or satisfy the physical/operator gates.
  - [Specific instructions for NET02](AGENT-TASKS-SPECIFIC-2026-12-19.md#net02)

<a id="net03"></a>

- [x] **NET03 · Make the isolation policy reproducible** · P1 · After [NET02](#net02)
  - **Implement** — Done: `hub_network.py isolation-policy` renders explicit interface-scoped DROP rules for every ordered pair of distinct lab roles in IPv4 and IPv6. Preview is read-only; apply is idempotent, writes a previous-policy snapshot before the first mutation and is blocked for missing interfaces, shared interfaces, overlapping role networks, unreadable firewall state or unsupported owned rules; rollback restores the recorded owned rules without flushing unrelated rules. Both the CLI flag and roles file must acknowledge a disposable lab.
  - **Verify** — Done offline on Ubuntu 22.04 Linux: `sudo make test-uplink` passed 24/24, including NET02's 10/10 namespace tests with no fixture skip; the two NET03 cases applied twice, compared normalized rules, kept forwarding enabled while cross-zone traffic stayed denied, preserved mediated traffic, sentinel overlay/unrelated rules and baseline routes, then restored positive control after rollback. `PYTHONPATH=tests python3 -m unittest -v test_hub_lan_guard` passed 28/28, including missing-interface, overlap, idempotency and injected partial-install rollback fixtures. `make test-repo` passed 8/8. 2026-12-20 #210 repair validation: the lan-guard suite now passes 41/41; a root Ubuntu-22.04 `make test-uplink` rerun completed 24 tests with 23 passes plus one environmental dnsmasq-dependent DHCP fixture skip, while both NET03 IPv4/IPv6 cases passed.
  - **Write up** — [`docs/HUB-NETWORK.md`](../group_07_project-main/docs/HUB-NETWORK.md) records the policy shape, lab role JSON, preview/apply/rollback commands and recovery boundary. Production policy installation, physical adapters, real DHCP/PXE/nfsd behavior and operator acceptance remain open.
  - [Specific instructions for NET03](AGENT-TASKS-SPECIFIC-2026-12-19.md#net03)

<a id="net04"></a>

- [x] **NET04 · Track a changed boot address across consumers** · P1 · No preceding task
  - **Implement** — Use `scripts/netboot_control.py`, `scripts/iscsi_luns.py` and `tests/test_netboot_control.py`. Model two leases and renewal during startup. Identify any stale menu, portal or rescue server selection, changing only the failing layer.
  - **Verify** — `make test-netboot-control test-iscsi test-rescue`. Check old/new addresses, delayed first lease and lost lease. No stale address advertised as healthy.
  - **Write up** — Per-consumer timeline and remaining NFS-only limitations.
  - [Specific instructions for NET04](AGENT-TASKS-SPECIFIC-2026-12-19.md#net04)

<a id="net05"></a>

- [x] **NET05 · Verify failover with a stale status file** · P2 · No preceding task
  - **Implement** — `scripts/uplink_failover.py` now discards restart-stale hysteresis counts, reconciles saved selections with the real endpoint route and requires a fresh path-qualified WireGuard handshake before reporting configured-tunnel health. `tests/test_uplink_failover.py` replays external route change, dead tunnel peer, stale handshake, recovery hysteresis and restart with independent clock/probe/gateway/route/handshake evidence.
  - **Verify** — `make test-uplink` passed 14/14 in the mandatory Ubuntu-22.04 hook, including the isolated namespace case. Switch and restoration were timed independently against real TCP services; no privileged case skipped and the primary management route was unchanged.
  - **Write up** — [UPLINK-FAILOVER.md](../group_07_project-main/docs/UPLINK-FAILOVER.md) records the semantics and tested boundary. Real modem/peer recovery remains R14.
  - [Specific instructions for NET05](AGENT-TASKS-SPECIFIC-2026-12-19.md#net05)

<a id="ui"></a>

## UI · Authorization, dashboard and capability behavior

*Acceptance route · R03, W04*

<a id="ui01"></a>

- [x] **UI01 · Build a role and route coverage table** · P0 · No preceding task
  - **Implement** — Inventory `src/main.cpp`, `services/kvm-hub/hub.py`, `config/Caddyfile` and `../plans/API-CATALOG.md`. Add a machine-readable test matrix under `tests/` for cookie, token, role, per-target access, confirmation and audit requirements. Include read-like POSTs and WS upgrades.
  - **Verify** — `make test-integration test-audit test-hub-gateway` plus a negative control adding a fake route lacking a matrix entry. Show anonymous, viewer, operator and admin expectations.
  - **Write up** — Uncovered routes and one example for each auth boundary.
  - **Result · 2026-12-19** — [`tests/role_route_matrix.json`](../group_07_project-main/tests/role_route_matrix.json) pins 191 rows across kvm-web, kvm-hub, kvm-bmc-video and mediamtx — cookie, token, role, per-target access, confirmation and audit columns with anonymous/viewer/operator/admin expectations, read-like POSTs and WebSocket upgrades included. `tests/route_inventory.py` re-extracts the routing evidence statically; the diff fails the build when code and matrix drift in either direction, with negative controls pinning both. Runtime probes re-check the central boundaries against a running hub and kvm-web. [`docs/ROLE-ROUTE-COVERAGE.md`](../group_07_project-main/docs/ROLE-ROUTE-COVERAGE.md) writes up the traces, the uncovered routes and the hub's deliberately unaudited access denials. Verified through the pre-commit hook's full WSL suite, which includes `make test-integration test-audit test-hub-gateway`; offline work without an issue, evidence in the branch commits.
  - [Specific instructions for UI01](AGENT-TASKS-SPECIFIC-2026-12-19.md#ui01)

<a id="ui02"></a>

- [x] **UI02 · Enforce a revoked role in an open page** · P0 · After [UI01](#ui01)
  - **Implement** — Extend `web/console_status.js` and `web/power_controls.js` only where stale actions remain enabled. Refresh role on session change, stop pending actions on 401/403 and discard late responses from the prior identity. Server authorization remains authoritative.
  - **Verify** — `make test-frontend test-system`. Simulate logout, demotion while a confirmation is open and delayed success from a previous session. Confirm no follow-up action or misleading enabled control.
  - **Write up** — Role transition table and outstanding browser checks.
  - **Result · 2026-12-19** — [#125](https://github.com/ShadoHax/ie421fa26/issues/125) re-reads `/api/auth/me` on slow and requested refreshes without the short shared cache, serializes overlapping identity answers, and publishes identity generation/refresh evidence. Power controls capture that generation when a confirmation opens, close it on user/role change, fail closed after 401/403, require a fresh identity answer before re-enabling after 403, and discard late mutation success from the prior identity. [`docs/CONSOLE.md`](../group_07_project-main/docs/CONSOLE.md) now carries the role-transition table and real-browser gaps. `make test-frontend` passed 367/367 and `make test-system` 37/37; DOM/fake-server evidence only, with no live browser or hardware acceptance claimed.
  - [Specific instructions for UI02](AGENT-TASKS-SPECIFIC-2026-12-19.md#ui02)

<a id="ui03"></a>

- [x] **UI03 · Trace configured flags to actual panels** · P1 · No preceding task
  - **Implement** — Follow `src/main.cpp` into `web/console_status.js`, `web/bmc_monitoring.js`, `web/thermal_camera.js` and Hub settings. Inventory each flag and consumer in `docs/CAPABILITIES.md`. Distinguish status indicators from settings that must stay reachable when off.
  - **Verify** — Search for actual readers of `usb_ncm`, `agent`, `wireguard`, `iscsi` and `bmc`. Add frontend fixtures for missing, false, true and contradictory live health. `make test-frontend`.
  - **Write up** — Flag-to-panel table and a list of observed omissions.
  - **Result · 2026-12-19** — [Issue #69](https://github.com/ShadoHax/ie421fa26/issues/69) maps all nine flags in [`docs/CAPABILITIES.md`](../group_07_project-main/docs/CAPABILITIES.md). Seven have no direct browser flag reader. Explicit GPIO true is now required for pin controls, and configured GPIO alone no longer marks an active IP-KVM path. UI04 owns refresh and additional consumers; R03 remains open.
  - [Specific instructions for UI03](AGENT-TASKS-SPECIFIC-2026-12-19.md#ui03)

<a id="ui04"></a>

- [x] **UI04 · Refresh capability-driven controls** · P1 · After [UI02](#ui02), [UI03](#ui03)
  - **Implement** — Wire the missing consumers from UI03 in `web/console_status.js`, `web/overview.js` and the relevant panel module. Re-read after profile/settings change and on page return. Do not imply physical enumeration or a valid tunnel from configuration alone.
  - **Verify** — `make test-frontend test-system`. Flip states in the same tab, issue an older delayed reply and fail the refresh. No stale action or permanently hidden setup route.
  - **Write up** — Before/after panel states and real-browser cases for R03.
  - [Specific instructions for UI04](AGENT-TASKS-SPECIFIC-2026-12-19.md#ui04)

<a id="ui05"></a>

- [x] **UI05 · Exercise signed WHEP from the browser path** · P1 · After [UI01](#ui01)
  - **Offline evidence** — [#189](https://github.com/ShadoHax/ie421fa26/issues/189) · `codex/189-whep-proxy`. Loopback Caddy with the production auth module and a test-only clock returned 200 on issuance, 201 on cookie-free HDMI and 401 on missing, wrong-path or expired tokens with no offer delivered. A live cookie still worked after expiry. Install Caddy to run this fixture. Actual streaming remains R03.
  - **Implement** — Use `config/Caddyfile`, `src/auth.cpp` and `tests/test_kvm_api.py` to build an isolated proxy-to-fixture test with a real generated token. Handle query forwarding, short expiry and cookie precedence without recording token text.
  - **Verify** — `make test-kvm-api test-integration` plus a loopback proxy test. Positive cookie-free offer reaches the fake media upstream, while an expired, wrong-path or missing token does not.
  - **Write up** — HTTP status at each hop and the remaining stream test.
  - [Specific instructions for UI05](AGENT-TASKS-SPECIFIC-2026-12-19.md#ui05)

<a id="ui06"></a>

- [x] **UI06 · Run a realistic recovery walkthrough** · P1 · No preceding task
  - **Implement** — Use `lab/README.md` and a browser against the disposable lab. Add a reproducible fixture walkthrough under `lab/` for login, two-server focus, boot selection, diagnosis, Activity and logout. Disable external providers and physical side effects.
  - **Verify** — Repeat narrow and wide, keyboard only, slow response and empty fleet. Verify no legacy drawer dependency, stale selected server or cross-machine history. Run `make test-frontend`.
  - **Write up** — Screen-by-screen failures, viewport and redacted evidence.
  - **Partial result (December 19)**. [#190](https://github.com/ShadoHax/ie421fa26/issues/190) records the [Chromium walkthrough](../group_07_project-main/lab/RECOVERY-WALKTHROUGH.md) at 1366 x 900 and keyboard-only 390 x 844. Media, events, Activity and sign-out passed with synthetic data. A delayed diagnostic for A remained visible after selecting B, and empty fleet only showed configuration instructions. The Compose-backed repeat and R03 remain open.
  - **Recheck (December 20)**. [UI06 recheck #253](https://github.com/ShadoHax/ie421fa26/issues/253): Chromium at desktop and keyboard-only phone widths confirmed automatic drive refresh on server focus, rejection of late diagnostic evidence, and keyboard access to empty-fleet setup. Compose-backed and R03 acceptance remain open.
  - [Specific instructions for UI06](AGENT-TASKS-SPECIFIC-2026-12-19.md#ui06)

<a id="ui07"></a>

- [x] **UI07 · Exercise upload failure and cleanup** · P1 · After [UI01](#ui01)
  - **Implement** — In `tests/test_upload.py` cover loss of client, low disk and a second queued request while status polls continue. Use disposable directories and the existing loopback server. Keep the optional stress test explicit.
  - **Verify** — `make test-upload test-integration` then `make test-upload STRESS_MIB=2048` if space permits. Verify bounded memory, no orphan partial file, continued polling and one audit result per attempt.
  - **Write up** — Peak usage, maximum poll delay and skipped size.
  - **Result · 2026-12-19** — [Issue #86](https://github.com/ShadoHax/ie421fa26/issues/86) extends `tests/test_upload.py` with concurrent disconnect + polling + audit, 4-slot disconnect + `503` queued retry + polling + audit, and simulated storage-full (`RLIMIT_FSIZE`/`EFBIG` -> `507`) + concurrent upload + polling + audit. Verified `make test-upload` (55/55 OK, 1 skipped: `STRESS_MIB=2048`; adapter 3/3 OK; peak RSS `3.8 MiB`, max poll delay `1.5 ms` HTTP / `0.4 ms` WS across 27–54 polls; `/tmp` had `945G` free) plus full WSL hook `test-integration`.
  - [Specific instructions for UI07](AGENT-TASKS-SPECIFIC-2026-12-19.md#ui07)

<a id="con"></a>

## CON · BMC consoles, snapshots and per-server control

*Acceptance route · #4 reserved, R04–R05*

<a id="con01"></a>

- [x] **CON01 · Reconcile PR #20 with the current viewer** · P0 · No preceding task
  - **Implement** — **Existing #4 owner only.** Compare `098fc76` with main in `web/bmc-console.html` and `tests/frontend/bmc_console.test.cjs`. Preserve main's partial-frame report and timeout diagnostic. Allow a visibly painted first session without marking a partial canvas complete. Keep reconnect buffering until a complete frame.
  - **Verify** — `node --test tests/frontend/bmc_console.test.cjs tests/frontend/app.test.cjs tests/console_ui.test.cjs`. Fresh partial-only stream, blank timeout, old buffer, sleep/wake and full replacement must each have distinct results.
  - **Write up** — Conflict resolutions and the separate predicates for visible video and shareable frames.
  - **Result · 2026-12-19** — [PR #20](https://github.com/ShadoHax/ie421fa26/pull/20), integrated under [#67](https://github.com/ShadoHax/ie421fa26/issues/67), preserves the partial diagnostic and reconnect buffer while activating fresh painted video. The three focused frontend suites passed 111 tests. Read the [dated reconciliation](X10-LIVE-VERIFICATION-2026-12-18.md#offline-reconciliation-2026-12-19); R04 remains open with the #4 owner.
  - [Specific instructions for CON01](AGENT-TASKS-SPECIFIC-2026-12-19.md#con01)

<a id="con02"></a>

- [x] **CON02 · Validate viewer identity behind the embedded console** · P0 · After [CON01](#con01)
  - **Implement** — Coordinate with #4 before touching `web/app.js` or `web/bmc-console.html`. Simulate two eligible machines with no default. Exercise server picker, pending readiness, same-target takeover, denied newcomer, expiry and return to the first tab.
  - **Verify** — `make test-bmc-video test-frontend`. A late 503 must not move selection. Invalid admission cannot displace an existing viewer. Distinct targets remain independent. Verify browser path at R04.
  - **Write up** — Event sequence with labels, access state and clear owner of remaining live checks.
  - [Specific instructions for CON02](AGENT-TASKS-SPECIFIC-2026-12-19.md#con02)

<a id="con03"></a>

- [x] **CON03 · Exercise frame invalidation through every reader** · P1 · After [CON01](#con01)
  - **Offline evidence** — [#186](https://github.com/ShadoHax/ie421fa26/issues/186) · `codex/186-frame-invalidation`. A1 and B1 stay separate across reversed writes. After 40 s both agent frames expire and previews retain their age. B2 alone resumes at age zero. Browser fixtures cover sleep during encoding, disconnect and takeover. R04 remains open.
  - **Implement** — Extend `tests/test_hub_gateway.py` and `tests/test_snapshots.py` with interleaved named frames, target switch during encoding, sleep for 40 seconds, disconnect, takeover and wake. Compare frame share, dashboard preview and agent freshness.
  - **Verify** — `make test-hub-gateway test-snapshots test-screen-read`. No old image becomes fresh by resending. Reverse upload order and verify no wrong-target publication or temporary file leak.
  - **Write up** — Frame source, generation and age at every transition.
  - [Specific instructions for CON03](AGENT-TASKS-SPECIFIC-2026-12-19.md#con03)

<a id="con04"></a>

- [x] **CON04 · Finish bridge reload edge cases** · P1 · No preceding task
  - **Implement** — Use `services/kvm-bmc-video/main.py` and `tests/test_bmc_video.py`. Cover a viewer during unrelated reload, access narrowing, password-file rotation and zero-target idle to first eligible target. Preserve last-good behavior on malformed config.
  - **Verify** — `make test-bmc-video` with a real loopback WebSocket dependency. Verify revoked input stops, unaffected session survival, correct reconnect credentials and idle readiness. No secret in output.
  - **Write up** — Session continuity results and hardware observations still owed under #2.
  - [Specific instructions for CON04](AGENT-TASKS-SPECIFIC-2026-12-19.md#con04)

<a id="con05"></a>

- [x] **CON05 · Verify bounded serial sessions across host changes** · P1 · No preceding task
  - **Implement** — Trace `services/kvm-mcp/sol.py`, `services/kvm-hub/hub.py` and `web/serial.js`. Add stale selection, endpoint replacement, revoked role after panel open, truncation, busy and timeout tests. Retain explicit one-shot input confirmation and no takeover.
  - **Verify** — `make test-hub-gateway test-bmc-mcp` and `node --test tests/serial_ui.test.cjs`. No prior host text survives selection. Busy session remains with its owner.
  - **Write up** — SOL read versus input authorization and exact R05 evidence needed.
  - [Specific instructions for CON05](AGENT-TASKS-SPECIFIC-2026-12-19.md#con05)

<a id="con06"></a>

- [x] **CON06 · Check server power independently of the sidecar** · P1 · After [UI01](#ui01)
  - **Implement** — Test `bmc/<server>/power` handling in `services/kvm-hub/hub.py` and selected controls in `web/servers.js`. Confirm target identity, fresh role, exact typed name and access before dispatch. Keep sidecar permission independent.
  - **Verify** — `make test-hub-gateway` and `node --test tests/servers_focus_ui.test.cjs`. Use swapped endpoints, target read-only, revoked actor, stale confirmation and a lost reply. Verify one dispatch at most and accurate audit.
  - **Write up** — Per-target versus sidecar results. No live actuation.
  - **Result · 2026-12-19** — [#103](https://github.com/ShadoHax/ie421fa26/issues/103) requires the Servers-page operator to type the exact target name before power dispatch, keeps `{server, host, action, endpoint}` bound to the current target and proves explicit per-target access independent of the legacy sidecar. Offline fixtures cover a wrong typed name, a stale role, read-only target A, a swapped endpoint, authorized target B and a lost reply: no negative case invokes the driver, while the success and lost reply are audited with actor, target and outcome and without credentials. `make test-hub-gateway` passed 169 tests and `node --test tests/servers_focus_ui.test.cjs` passed 16. No live actuation.
  - [Specific instructions for CON06](AGENT-TASKS-SPECIFIC-2026-12-19.md#con06)

<a id="con07"></a>

- [ ] **CON07 · Expose bounded native VGA keyboard input through MCP** · P1 · After [CON04](#con04)
  - **Implement** - Reuse ATEN bridge credentials and admission; add a private root-only socket, named target and control access checks, bounded printable text/explicit keys, and redacted audit. Refuse active viewers and changed target configuration. No takeover or implicit Enter.
  - **Verify** - `make test-bmc-video test-bmc-mcp test-hub-gateway`; verify key down/release, busy refusal, access downgrade, endpoint drift, audit redaction and uncertain delivery. On a separately approved live console, compare a fresh screenshot before/after benign input under R05.
  - **Write up** - [#286](https://github.com/ShadoHax/ie421fa26/issues/286) tracks the candidate. Focused native Windows fixtures passed 21 tests; authoritative WSL regression, activation and live input remain open.
  - [Specific instructions for CON07](AGENT-TASKS-SPECIFIC-2026-12-19.md#con07)

<a id="con08"></a>

- [x] **CON08 · Exercise /bmc-vnc through a real loopback WebSocket client** · P0 · After [CON04](#con04)
  - **Implement** — In `tests/test_bmc_video.py` start the bridge's `main()` through the real `websockets.asyncio.server` on port zero. Apart from port-zero/capture wiring around the real server constructor, patch only configuration, session status, the web login and the BMC iKVM dial; redirect that dial to a loopback fake BMC without touching the WebSocket client's own TCP stack. Connect `websockets.asyncio.client` to `/bmc-vnc?server=x9-lab` with the binary subprotocol, matching Origin/Host and a test session cookie, then complete the RFB/ATEN exchange through real frames. In `../.github/workflows/tests.yml` require both asyncio client/server imports and name the test class explicitly.
  - **Verify** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_video.ServedConsoleClientTest` with a reviewed websockets release. Assert the version, security-type and challenge exchange, credential substitution, accepted result plus ServerInit, binary browser-visible frames, input relay, clean close and no connection or task leak. Confirm a missing dependency fails the CI preflight rather than green-skipping.
  - **Write up** — [#322](https://github.com/ShadoHax/ie421fa26/issues/322) · Offline only. Under WSL with `websockets` 13.1 the new client test passed 1/1 in five consecutive runs on Python 3.10.12 and Python 3.12.16 and passed with `ServedReadinessTest` plus the CON07 keyboard fixtures (9/9 combined) on both interpreters; the dependency-free `python3 -S` import probe failed with `ModuleNotFoundError` as required. No hardware, deployment or live action.
  - [Specific instructions for CON08](AGENT-TASKS-SPECIFIC-2026-12-19.md#con08)

<a id="vid"></a>

## VID · Capture, video health and interpretation

*Acceptance route · W08, R03, R10*

<a id="vid01"></a>

- [x] **VID01 · Distinguish remote video from local camera discovery** · P1 · No preceding task
  - **Implement** — In `src/main.cpp` preserve `capture_device` as the local hardware observation. Add an explicit configured capture mode and independently report heartbeat freshness. Use a trusted setting available to the web process, with a documented unknown state. Update the API contract.
  - **Verify** — `make test-agent-observation test-video-health test-video-snapshot`. Remote fresh with zero local devices, local device with zero frames, missing config and stale heartbeat must be distinguishable.
  - **Write up** — JSON fixtures, config source and compatibility behavior.
  - **Result · 2026-12-19** — [#100](https://github.com/ShadoHax/ie421fa26/issues/100) adds `capture_mode`/`capture_mode_state` and `frame_freshness` to video health while preserving the boolean `ok`, number-or-null `last_frame_age_s` and boolean `hardware.capture_device`. The trusted mode comes from `KVM_CAPTURE_MODE` or `/etc/kvm/capture-hub.env`; missing or invalid configuration is explicit `unknown`. Offline fixtures distinguish fresh remote frames with no local device, a local device with missing or stale heartbeat, missing/invalid configuration and untrusted frame age. `make test-agent-observation test-video-health test-video-snapshot` passed 2+2+1 tests. No deployment or live capture acceptance is claimed.
  - [Specific instructions for VID01](AGENT-TASKS-SPECIFIC-2026-12-19.md#vid01)

<a id="vid02"></a>

- [x] **VID02 · Keep valid remote capture selectable** · P1 · After [VID01](#vid01), [UI04](#ui04)
  - **Implement** — In `web/app.js`, `web/overview.js` and `web/console_status.js` replace use of local device absence as proof that all capture is absent. Preserve explicit BMC selection and refuse HID for an unrelated mapped host.
  - **Verify** — `make test-frontend` with two BMCs and remote-only capture. Show fresh, stale, recovering, unlinked and unavailable states without a misleading no-camera warning.
  - **Write up** — Picker and fallback behavior across all five states.
  - [Specific instructions for VID02](AGENT-TASKS-SPECIFIC-2026-12-19.md#vid02)

<a id="vid03"></a>

- [x] **VID03 · Remove accidental open publishing in remote mode** · P1 · No preceding task
  - **Implement** — Review `config/mediamtx-remote.yml`, `config/capture-hub.env.example` and `scripts/start_stream.sh`. Propose an explicit allowlist requirement with a migration note. Keep local mode unchanged. Validate input before starting the remote receiver.
  - **Verify** — `make test-capture-receiver`. Empty, whitespace, malformed, approved and unapproved publishers. Check loopback reader still works. Confirm behavior with the shipped MediaMTX version on supported lab architecture.
  - **Write up** — What changed from warning-only behavior and the migration prerequisite.
  - **Offline result / Blocker · 2026-12-19** — [Issue #61](https://github.com/ShadoHax/ie421fa26/issues/61) (`d31a58b` / `d130fca`) merged fail-closed `KVM_CAPTURE_NODE_IP` allowlist validation and migration docs (`make test-capture-receiver` on `1aeed44`: 7 tests, 6 pass, 1 platform skip on x86_64). Kept unchecked: shipped `bin/mediamtx` v1.15.3 is ARM `aarch64`, so real-binary accept/deny verification requires supported ARM lab architecture.
  - [Specific instructions for VID03](AGENT-TASKS-SPECIFIC-2026-12-19.md#vid03)

<a id="vid04"></a>

- [x] **VID04 · Exercise a stalled remote publisher** · P1 · After [VID03](#vid03)
  - **Implement** — Use `scripts/remote_snapshot_loop.sh`, `scripts/capture_node_start.sh` and `tests/test_capture_receiver.py` with a disposable stream. Interrupt mid-frame, restart the publisher, swap timing and reconnect. Keep heartbeat tied to completed frames.
  - **Verify** — `make test-capture-receiver test-video-health test-video-snapshot test-monitor`. Stale frame must stop serving, trigger a single alert, and recover with a new image. Measure the stale interval against T6.
  - **Write up** — Timeline of heartbeat, snapshot response and alert clearance.
  - [Specific instructions for VID04](AGENT-TASKS-SPECIFIC-2026-12-19.md#vid04)

<a id="vid05"></a>

- [x] **VID05 · Separate screen-reading availability from accuracy** · P1 · No preceding task
  - **Implement** — Extend `evaluation/screen_replay.py` and `tests/test_screen_replay.py` with per-state counts for local, saved response, invalid reply and abstention. Keep digest pairing strict. Do not invoke a remote model by default.
  - **Verify** — `make test-screen-read` and `python3 evaluation/screen_replay.py`. Reproduce the 12-frame local baseline. Check missing, duplicate and unrelated saved replies separately.
  - **Write up** — Counts by state, coverage and denominator. No claim about real VLM performance.
  - [Specific instructions for VID05](AGENT-TASKS-SPECIFIC-2026-12-19.md#vid05)

<a id="vid06"></a>

- [x] **VID06 · Validate consent and source selection for screen reads** · P1 · After [CON03](#con03), [VID05](#vid05)
  - **Offline evidence** — [#188](https://github.com/ShadoHax/ie421fa26/issues/188) · `codex/188-screen-consent`. Source and permission checks precede cache lookup. Synthetic identical screens stay isolated by target, mapping, actual source and settings. Local checks make zero provider calls. See docs/SCREEN-READING.md for the pending R10 sampling procedure.
  - **Implement** — In `services/kvm-hub/screen_read.py` and `web/screen_read.js` trace the selected server, browser frame, preview and capture fallback. Add fixtures for unlinked capture, stale generation, provider off, blank screen and cached result.
  - **Verify** — `make test-screen-read test-hub-gateway` and `node --test tests/screen_read_ui.test.cjs`. Assert zero provider calls when disallowed and no raw screen text in audit.
  - **Write up** — Source precedence and safe R10 sampling protocol.
  - [Specific instructions for VID06](AGENT-TASKS-SPECIFIC-2026-12-19.md#vid06)

<a id="med"></a>

## MED · Image boot and virtual media

*Acceptance route · R04, R07*

<a id="med01"></a>

- [x] **MED01 · Preserve boot rollback under uncertain power** · P0 · No preceding task
  - **Implement** — Extend `tests/test_bmc_vmedia.py` and hub boot tests around `services/kvm-hub/hub.py`. Use both already-on and off states, a competing request, mount error, flag error and lost power response. Preserve the boot lock and exact original attachment.
  - **Verify** — `make test-bmc-mcp test-hub-gateway`. Assert 409 for contention, safe reversal before dispatch and no eject or repeat reset after ambiguous dispatch.
  - **Write up** — Ordered call trace and unknown-state reconciliation steps.
  - **Offline result · 2026-12-19** — [Issue #29](https://github.com/ShadoHax/ie421fa26/issues/29) (`97192e0` / `f094976`), re-verified on `1aeed44`: WSL `make test-bmc-mcp` (179/179) and `make test-hub-gateway` (168/168) passed with 0 skips. Offline/fakes only; [R04](REMOTE-ACCEPTANCE-2026-12-19.md#r04)/[R07](REMOTE-ACCEPTANCE-2026-12-19.md#r07) live acceptance remains open.
  - [Specific instructions for MED01](AGENT-TASKS-SPECIFIC-2026-12-19.md#med01)

<a id="med02"></a>

- [x] **MED02 · Explain boot phase and restoration to the operator** · P1 · After [MED01](#med01)
  - **Implement** — In `web/vmedia.js`, `web/bmc_vmedia.js` and the shared `web/vmedia_boot_evidence.js` presenter use actual API phase/error fields. Show selected server, image and one-time-or-persistent intent before confirmation. Separate command evidence, unknown boot result and restoration outcome. Avoid automatic retries.
  - **Verify** — `node --test tests/vmedia_ui.test.cjs tests/bmc_vmedia_ui.test.cjs`. Simulate double-click, focus switch, accepted-but-unknown boot, partial rollback, restoration failure and lost response. Require fresh state before any retry.
  - **Write up** — Text and enabled actions in each phase.
  - [Specific instructions for MED02](AGENT-TASKS-SPECIFIC-2026-12-19.md#med02)

<a id="med03"></a>

- [x] **MED03 · Test generation-specific media reporting** · P1 · No preceding task
  - **Implement** — In `services/kvm-mcp/aten_web.py` and `vmedia.py` within that directory, add redacted fixtures for X9 device numbering, X10 redirected reads, absent OEM resources and a valid Redfish path. Keep source allowlisting and method labels.
  - **Verify** — `make test-bmc-mcp`. Check inserted, empty, contradictory or unavailable state and disallowed share. Never report a CGI acknowledgement alone as OS boot.
  - **Write up** — Per-generation detection and fallback matrix.
  - [Specific instructions for MED03](AGENT-TASKS-SPECIFIC-2026-12-19.md#med03)

<a id="med04"></a>

- [x] **MED04 · Test a second vendor without promising console support** · P2 · After [MED03](#med03)
  - **Implement** — Use `services/kvm-mcp/dell.py`, `redfish.py` and `tests/test_bmc_fallbacks.py` for a sanitized non-Supermicro fixture. Exercise discovery, power state, inventory, SEL and media capability selection. Leave unsupported console dialects unavailable.
  - **Verify** — `make test-bmc-mcp test-bmc-video`. No ATEN traffic to a configured incompatible driver. Missing links degrade one capability only.
  - **Write up** — Supported methods, unsupported rows and physical vendor needed for acceptance.
  - **Result · 2026-12-19** — [#105](https://github.com/ShadoHax/ie421fa26/issues/105) adds a sanitized Dell-like fixture with one system, one manager and one SEL event. Discovery selects the Dell driver without a console endpoint; unreachable IPMI now falls back to Redfish inventory as it already did for power, sensors and SEL, with Redfish inventory/log reads labeled `source: "redfish"` and hardware profiles preserving that label instead of misclassifying the fallback as FRU. Standard media keeps the collection-supplied `CD` identity without reading system-owned media unnecessarily; a missing collection is unsupported and a malformed member is unavailable while power, inventory and SEL remain readable. The incompatible driver produces zero ATEN logins or sessions. `make test-bmc-mcp` passed 185 tests, `make test-bmc-video` passed 107 and `test_hardware_profile` passed 32. No physical non-Supermicro vendor actuation or acceptance is claimed.
  - [Specific instructions for MED04](AGENT-TASKS-SPECIFIC-2026-12-19.md#med04)

<a id="boot"></a>

## BOOT · Catalog, PXE and RAM rescue

*Acceptance route · W05–W06, R06–R07*

<a id="boot01"></a>

- [x] **BOOT01 · Prove boot selection and audit semantics** · P1 · No preceding task
  - **Implement** — In `src/netboot.cpp` and `tests/test_netboot_api.py` trace catalog mutations, default selection and actual firmware fetch separately. Document which identity is observable at each stage. Never attribute an anonymous firmware GET to the last signed-in user.
  - **Verify** — `make test-netboot test-netboot-toggle test-audit`. Change default, fail validation, disable, restore and fetch a fixture menu. Check actor/result and no collision with USB files.
  - **Write up** — Event examples for change, boot request and unknown client.
  - [Specific instructions for BOOT01](AGENT-TASKS-SPECIFIC-2026-12-19.md#boot01)

<a id="boot02"></a>

- [x] **BOOT02 · Close the utility-image recipe gaps** · P1 · No preceding task
  - **Implement** — Write one boot recipe per Debian Live, memtest86+ and Clonezilla in `../plans/01-network-boot/`. Match loader mode, RAM dependency, approved source digest and success screen. If a format cannot be represented, specify the narrow catalog change before coding.
  - **Verify** — Use `make test-netboot` with URL/chain/menu fixtures. Check unsupported firmware, absent assets and escape to normal disk. Keep installer, Live OS and utility evidence separate.
  - **Write up** — Three reproducible menu recipes and per-image R07 criteria.
  - **Result · 2026-12-19** — [Issue #87](https://github.com/ShadoHax/ie421fa26/issues/87) adds reproducible Debian Live, memtest86+, and Clonezilla recipes in [05-utility-image-recipes.md](01-network-boot/05-utility-image-recipes.md) (operator-supplied signed digests, firmware split, stop screens, narrow `src/netboot.cpp`/`boot_asset_server.py` catalog-gap spec, per-image R07 criteria) and `test_utility_recipe_ipxe_chains_and_missing_asset_gap` in `tests/test_netboot_api.py` (`make test-netboot` 47/47 OK, `make test-repo` 8/8 OK). Runtime `src/netboot.cpp` unchanged; R07 live boot remains open.
  - [Specific instructions for BOOT02](AGENT-TASKS-SPECIFIC-2026-12-19.md#boot02)

<a id="boot03"></a>

- [x] **BOOT03 · Exercise isolated mode and proxy coexistence rules** · P1 · After [NET02](#net02)
  - **Implement** — In `scripts/netboot_setup.sh` and `tests/test_netboot_setup.py` use isolated interfaces and restricted proxy clients. Check ignored non-target clients, absent interface, wrong address, upstream DHCP, default route and disable/restore.
  - **Verify** — `make test-netboot-control test-netboot-toggle` plus `make test-netboot` for `test_netboot_setup`. No offer or public control route outside intended scope. Confirm ordinary wired fallback.
  - **Write up** — Offer and HTTP-listener matrix by interface and mode.
  - **Result · 2026-12-19** — [Issue #153](https://github.com/ShadoHax/ie421fa26/issues/153) adds the interface-lost fail-closed fixture and the `docs/NETBOOT-CONTROL.md` offer/listener matrix. Existing fixtures cover proxy target versus unrelated-peer handling, wrong/default-route/upstream-address preservation, disable/rollback, and local-disk fallback. Offline validation: `NetbootSetupTest` 23/23, `make test-netboot-control` 4/4, `make test-netboot-toggle` 1/1, and `make test-netboot` 48/48. No production network, isolated adapter, or live boot is claimed.
  - [Specific instructions for BOOT03](AGENT-TASKS-SPECIFIC-2026-12-19.md#boot03)

<a id="boot04"></a>

- [x] **BOOT04 · Trace rescue shell and boot timing** · P1 · No preceding task
  - **Implement** — Extend `images/alpine-rescue/tests/test_builder.py` and bundle documentation for target-specific serial console and `kvm_rescue_server`. Provide a timing worksheet for power, firmware, menu decision, first/last transfer and prompt.
  - **Verify** — `make test-rescue` with serial enabled, disabled, invalid input and a changed boot host. Capture the existing overlay warning as a reproduction target, not a boot failure.
  - **Write up** — Rendered kernel arguments and timing boundaries.
  - **Result · 2026-12-19** — [Issue #84](https://github.com/ShadoHax/ie421fa26/issues/84) adds 4 `BuilderTests` methods (serial diff, independent `boot-server`/`boot-host` precedence through packaged `rescue-work`, CLI rejection of 7 malformed `serial_console` values, HTTP-overlay warning trigger and `hardware_validated: false`) and documents rendered kernel args, precedence, reproduction-target warning, and T0–T5 boot timing worksheet in `images/alpine-rescue/README.md` (`make test-rescue` 112+13 OK, `make test-repo` 8/8 OK, 0 skips). Live timed boot trace remains open for BOOT05/RUN04.
  - [Specific instructions for BOOT04](AGENT-TASKS-SPECIFIC-2026-12-19.md#boot04)

<a id="boot05"></a>

- [x] **BOOT05 · Measure cold versus repeated boot cost** · P2 · After [BOOT02](#boot02), [BOOT04](#boot04)
  - **Implement** — Add an offline reducer under `evaluation/` for timestamped firmware, HTTP bytes, boot prompt, RAM usage and operator delay. Distinguish tiny initial loader from full image copies and data disk versus SAN-root boot.
  - **Verify** — Run new unit tests on a repeated boot, cache miss, missing clock event and two different link speeds. Refuse negative durations. Report unknown where bytes are absent.
  - **Write up** — Comparable boot-time, link utilization and transferred-byte table.
  - **Result · 2026-12-20** — [Issue #171](https://github.com/ShadoHax/ie421fa26/issues/171) adds `evaluation/boot_cost.py` and 12 `BootCostTest` fixtures. The reference 0/3/5/12-second trace reports 12 s total and 10 s excluding a 2 s operator wait; repeated runs group independently, retries add bytes, cache hit/miss link rates differ, missing prompt/clock or loader-only RAM transfer stays incomplete or invalid, absent bytes are `null`, and negative durations are rejected. `make test-evaluation` passed 37/37 and baseline `BootAssetServerTest` passed 4/4. Fixture arithmetic only; no live boot time or link utilization was measured.
  - [Specific instructions for BOOT05](AGENT-TASKS-SPECIFIC-2026-12-19.md#boot05)

<a id="disk"></a>

## DISK · Persistent rescue storage and retained results

*Acceptance route · W05–W06, R06*

<a id="disk01"></a>

- [ ] **DISK01 · Build both rescue variants in CI** · P0 · No preceding task
  - **Implement** — Extend `../.github/workflows/rescue.yml` with distinct package directories and manifests for default NFS and `RESCUE_ISCSI=1`. Provide an explicit fixture IQN to the second bundle. Preserve pinned package validation and offline installation.
  - **Verify** — `make test-rescue` plus both Alpine staging jobs. Assert iscsistart in the opt-in root, correct `meta.json`, no iSCSI dependency in the default case and failure if the required initiator is absent.
  - **Write up** — Digests, package delta and untested kernel modules.
  - **Offline result / Blocker · 2026-12-19** — [Issue #55](https://github.com/ShadoHax/ie421fa26/issues/55) (`f094976`) merged the split workflow and builder isolation checks (`make test-rescue`: 108/108 + 13/13 on `1aeed44`). Left unchecked on that date: hosted GitHub Actions Alpine staging jobs are blocked by the repository billing/spending limit ([R01](REMOTE-ACCEPTANCE-2026-12-19.md#r01)).
  - **Result · 2026-12-20, recorded 2026-12-23** — [run 50658740521](https://github.com/uiuc-ie421-hft-tech-fall-2026/group_07/actions/runs/50658740521) at `6ff54be` (in `main`): both Alpine staging jobs passed, each with 112 tests and no skips. NFS: 65 manifest entries, `meta.json` sha256 `cd49e8aafb580093b0b25e5332e45ebbdc5720121120e243e8faa40b86a21973`, `packages.json` sha256 `352444d11c9c7d1c203bf46fdfbc307512e6e2cce544c98682788378376a35e5`. iSCSI: 71 entries, `meta.json` sha256 `edfd9c553e9c52ead87c6feb0e7558e8177aa068bf55841cee4d6c86ed63bf65`, `packages.json` sha256 `5d51462552b86b974c53a63d7afe07b72a9bb6704bad3bbe2b56e91ad26b3e6e`. The opt-in offline root includes `iscsistart` and the default excludes it; it adds `kmod-libs`, `open-iscsi`, `open-iscsi-libs`, `open-iscsi-openrc`, `open-isns-lib` and `zstd-libs` (64 to 70 installed packages). A missing initiator is covered by `test_another_package_cache_cannot_supply_the_missing_initiator`, which passed in both jobs. Untested: loading `iscsi_tcp` and its dependencies in the rescue kernel; no image was booted. `rescue-work` and its tests changed after `6ff54be` and hosted CI has not built those changes; `make test-rescue` passed locally on `1123329` (112 + 24). Kept unchecked until the current files pass a hosted run and the default image is confirmed to boot.
  - **Hosted progress · 2027-01-01** — [run 53148386374](https://github.com/uiuc-ie421-hft-tech-fall-2026/group_07/actions/runs/53148386374) (workflow_dispatch) at `6202e7c3` in `main`: both Alpine staging jobs passed on the current files, 112/112 tests each, iscsi offline root at 70 packages. This clears the hosted-run part of the gate; the card stays unchecked only for the default-image boot confirmation.
  - [Specific instructions for DISK01](AGENT-TASKS-SPECIFIC-2026-12-19.md#disk01)

<a id="disk02"></a>

- [x] **DISK02 · Verify the intended LUN before every operation** · P0 · No preceding task
  - **Implement** — Expand `images/alpine-rescue/tests/test_runtime.py` around `runtime/rescue-work`. Model a wrong portal, wrong IQN, LUN 0, multiple sessions, delayed sysfs block creation, stacked mounts, read-only ext4, remap after mount and lost storage.
  - **Verify** — `make test-rescue`. Every ambiguous case must refuse reads and writes before touching local storage. One exact LUN permits write, clean remount and token check. Confirm no auto-formatting.
  - **Write up** — Fake device tree and refusal matrix.
  - **Offline result · 2026-12-19** — [Issue #56](https://github.com/ShadoHax/ie421fa26/issues/56) (`9986096` / `f094976`), re-verified on `1aeed44`: WSL `make test-rescue` passed (108/108 + 13/13, 0 skips). Offline/fakes only; [W05](MANUAL-CHECKLIST-2026-12-19.md#w05)/[W06](MANUAL-CHECKLIST-2026-12-19.md#w06)/[R06](REMOTE-ACCEPTANCE-2026-12-19.md#r06) live storage acceptance remains open.
  - [Specific instructions for DISK02](AGENT-TASKS-SPECIFIC-2026-12-19.md#disk02)

<a id="disk03"></a>

- [x] **DISK03 · Prevent fallback to removable system storage** · P0 · No preceding task
  - **Implement** — In `scripts/iscsi_luns.py` propose an opt-in expected mount identity for external backing. Verify before create/restore, report unavailable through `src/iscsi.cpp` and keep existing small lab setups compatible. Never initialize the volume.
  - **Verify** — `make test-iscsi` with expected mount, missing mount directory on root, changed identity, symlink, active session and insufficient space. Assert no LUN created on fallback storage.
  - **Write up** — Setting semantics and recovery behavior.
  - [Specific instructions for DISK03](AGENT-TASKS-SPECIFIC-2026-12-19.md#disk03)

<a id="disk04"></a>

- [x] **DISK04 · Make readiness explain the failing prerequisite** · P1 · After [DISK01](#disk01), [DISK02](#disk02)
  - **Implement** — Compare `src/netboot.cpp` netdisk status to `web/overview.js`. Surface bundle kind, initiator package evidence if known, service, portal and whether a specific LUN/session is confirmed. Distinguish missing/invalid metadata from legacy fallback and verified persistence.
  - **Verify** — `make test-netboot test-iscsi test-frontend`. Include config on with daemon off, wrong backend, exported LUN with no client, valid session with no reboot proof and legacy NFS.
  - **Write up** — Status examples and prerequisite that each cannot prove.
  - [Specific instructions for DISK04](AGENT-TASKS-SPECIFIC-2026-12-19.md#disk04)

<a id="disk05"></a>

- [x] **DISK05 · Transport completed reports off a block-backed rescue** · P1 · After [DISK02](#disk02)
  - **Implement** — Design a single-target export of completed inventory, EDAC and clock snapshots from the running rescue to separate staging. Reuse `scripts/import_rescue_inventory.py`, `import_rescue_edac.py` and `import_rescue_clock.py` validation. Start with a manually transferred bounded archive and explicit manifest. Avoid a second mount of the writable LUN.
  - **Verify** — Test a directory fixture with partial, duplicate, cross-target, symlink and oversized entries. Ensure only completed files reach a new staging tree and no source can choose a destination path.
  - **Write up** — Manifest schema, exact transfer boundary and retention procedure.
  - **Result · 2026-12-20 UTC** — [DISK05 #147](https://github.com/ShadoHax/ie421fa26/issues/147) stages all three reports from one verified iSCSI client in offline tests. [Procedure](../group_07_project-main/docs/INVENTORY.md#manual-iscsi-report-transfer) · [R06](REMOTE-ACCEPTANCE-2026-12-19.md#r06) remains open.
  - [Specific instructions for DISK05](AGENT-TASKS-SPECIFIC-2026-12-19.md#disk05)

<a id="disk06"></a>

- [x] **DISK06 · Preserve provenance across rescue backends** · P1 · After [DISK05](#disk05)
  - **Implement** — Add a validated source distinction in the three importers and downstream readers. Preserve existing `rescue_nfs` history and recognize the approved DISK05 transport explicitly. Extend `tests/test_rescue_t9_pipeline.py` rather than treating an iSCSI image as an NFS directory.
  - **Verify** — `make test-rescue test-inventory test-memory-findings`. Check idempotent retry, order, mismatched machine IDs, stale timestamps and separate inventory/EDAC/clock results.
  - **Write up** — Trace one accepted report from each backend to the UI.
  - [Specific instructions for DISK06](AGENT-TASKS-SPECIFIC-2026-12-19.md#disk06)

<a id="disk07"></a>

- [x] **DISK07 · Provide a non-destructive iSCSI acceptance preflight** · P1 · After [DISK03](#disk03), [DISK04](#disk04)
  - **Implement** — Add a read-only checker under `scripts/` and follow the [bundle procedure](../group_07_project-main/images/alpine-rescue/README.md). Require a single intended initiator, correct portal, matching bundle and acknowledged pre-provisioned disposable filesystem. Do not log in, mount or format.
  - **Verify** — Inject simulated tgt and bundle metadata. Refuse ambiguous initiators, wrong LUN, unavailable mount and missing recovery route. Show manual steps separately from observed facts.
  - **Write up** — Sanitized preflight sample and R06 capture sheet.
  - [Specific instructions for DISK07](AGENT-TASKS-SPECIFIC-2026-12-19.md#disk07)

<a id="disk08"></a>

- [x] **DISK08 · Document the alternate kernel decision** · P2 · No preceding task
  - **Implement** — Update the T9 procedure in `../plans/07-diskless-netboot/`. Detect NFSD and file-handle support before any changes. Explain the failed Ganesha path and the conditions for an isolated alternate boot-medium trial. Keep production kernel untouched.
  - **Verify** — `make test-rescue` with both features absent, only file handles and a capable kernel fixture. Verify NFS undo restores RPC masking, exports and timers. No successful status based only on package installation.
  - **Write up** — Decision, evidence and rollback conditions.
  - **Result · 2026-12-19** — [Issue #81](https://github.com/ShadoHax/ie421fa26/issues/81) adds the 5-row kernel/export decision table, Ganesha `ENOSYS`/`CONFIG_FHANDLE` failure cause, iSCSI alternative link, package-install caveat, and rollback conditions to [04-t9-live-test.md](07-diskless-netboot/04-t9-live-test.md); `test_rescue_nfs_test.py` adds both-absent and `FHANDLE`-only refusal fixtures plus an `edac` timer undo assertion (`make test-rescue` 108+15 OK, `make test-repo` 8/8 OK, 0 skips). Production kernel untouched; live T9/M4 remains open.
  - [Specific instructions for DISK08](AGENT-TASKS-SPECIFIC-2026-12-19.md#disk08)

<a id="disk09"></a>

- [ ] **DISK09 · Separate SAN boot from RAM plus work data** · P2 · After [DISK07](#disk07), [BOOT05](#boot05)
  - **Implement** — Extend `docs/ISCSI.md` with a disposable iBFT-aware guest recipe for an opt-in OS root. Record UEFI/legacy support, reconnect after initramfs and repeat-boot bytes. Keep installer and work LUNs distinct.
  - **Verify** — Using a lab VM and disposable export, verify one active session prevents delete, two successful boots retain a marker and losing the link cannot silently redirect writes. A loader-only stop is partial.
  - **Write up** — Root/data comparison and tested firmware mode.
  - **Progress · 2027-01-01** — [Issue #255](https://github.com/ShadoHax/ie421fa26/issues/255) / PR #96 tightens the disposable iBFT recipe documentation: iPXE URI field grammar, explicit installer versus repeat-boot drive sequence, installer detachment, and `/` -> parent disk -> sysfs/iBFT/open-iscsi -> hub target/session correlation. Documentation accuracy improved only; the required lab-VM/disposable-export verification remains open, so this card stays unchecked.
  - [Specific instructions for DISK09](AGENT-TASKS-SPECIFIC-2026-12-19.md#disk09)

<a id="usb"></a>

## USB · Direct HID, Pico, drives and NCM

*Acceptance route · W07, R07–R08*

<a id="usb01"></a>

- [x] **USB01 · Distinguish USB binding from target acceptance** · P1 · No preceding task
  - **Implement** — Compare `src/hid_link.cpp`, `src/main.cpp` and `web/console_status.js`. Report bound, attached, transport-ready and target effect separately. Do not claim firmware support from UDC state. Expose an unavailable controller without hiding the BMC path.
  - **Verify** — `make test-kvm-api test-agent-observation test-frontend`. Include no UDC, bound but detached, suspended, resumed and UART selected.
  - **Write up** — State table with exact evidence still owed at T1.
  - [Specific instructions for USB01](AGENT-TASKS-SPECIFIC-2026-12-19.md#usb01)

<a id="usb02"></a>

- [x] **USB02 · Test release on link loss for both transports** · P1 · No preceding task
  - **Implement** — Use `firmware/pico-hid/code.py`, `src/hid_link.cpp` and `tests/test_pico_hid_protocol.py`. Exercise held modifiers and buttons through silence, UART corruption, close, reconnect and concurrent slow HTTP actions. Cover firmware 1.1 status and absolute pointer.
  - **Verify** — `make test-pico-hid test-kvm-api test-system`. Verify all-up before the next client can act, stale status clears and no stale pointer move survives. Measure simulated release latency separately.
  - **Write up** — Host test traces and on-device W07 criteria.
  - [Specific instructions for USB02](AGENT-TASKS-SPECIFIC-2026-12-19.md#usb02)

<a id="usb03"></a>

- [x] **USB03 · Verify the drive workflow with actual downloadable clients** · P1 · After [REL04](#rel04)
  - **Implement** — Extend the disposable lab with the WSS auth path through `config/Caddyfile` and a temporary image via the Linux and Windows clients. Test token revocation and alternate IPv6 callback address. Do not offer real host disks.
  - **Verify** — `make test-usb-client test-kvm-api`. Validate refusal of an unoffered drive and cleanup on unmount, killed client and reconnect. Compare file digests after read-only use.
  - **Write up** — Client build hashes and per-platform results.
  - **Offline result · 2026-12-19** — [Issue #191](https://github.com/ShadoHax/ie421fa26/issues/191) adds the disposable WSS lab. The shipped Linux client read two temporary images on IPv4 and IPv6 and rejected unoffered and stale paths. Unmount and client exit closed NBD. The shipped Windows client passed WSS admission and mock listing on both families. Both downloads were denied on reconnect after revocation. Established Linux data connections remained active after the control socket closed. Track the revocation lifecycle in [#201](https://github.com/ShadoHax/ie421fa26/issues/201), and keep the Windows disposable-volume run and [R07](REMOTE-ACCEPTANCE-2026-12-19.md#r07) open.
  - [Specific instructions for USB03](AGENT-TASKS-SPECIFIC-2026-12-19.md#usb03)

<a id="usb04"></a>

- [x] **USB04 · Finish #12 evidence intake without inventing compatibility** · P1 · No preceding task
  - **Implement** — Review `scripts/probe_usb_ncm.py` and the [matrix](06-usb-gadget-extensions/NCM-COMPATIBILITY-2026-12-18.md). Add a redacted intake template for exact board, firmware, port, Linux driver, DHCP, loader, Alpine and wired fallback. Request observations only from W07/R08.
  - **Verify** — `make test-usb-ncm` with multiple USB interfaces and unrelated NICs. Linux-only, firmware-negative, wrong physical device and missing capture must remain distinct. Update target rows only on evidence.
  - **Write up** — One status per stage for each board, explicitly unknown when absent.
  - [Specific instructions for USB04](AGENT-TASKS-SPECIFIC-2026-12-19.md#usb04)

<a id="usb05"></a>

- [x] **USB05 · Exercise rollback of every gadget transition** · P1 · After [USB01](#usb01)
  - **Implement** — In `scripts/usb_gadget_apply.py`, `usb_gadget_boot_profile.py` and `tests/test_usb_gadget_apply.py` cover kvm/netboot/full pairs. Verify active media refusal, descriptor reopen and rollback on bind or web failure. Define the operator warning for an active network dependency.
  - **Verify** — `make test-usb-ncm test-kvm-api`. Inject failure after each phase. Original functions, UDC and usable HID return, or a specific fault remains visible.
  - **Write up** — Transition matrix and safe-to-switch constraints.
  - [Specific instructions for USB05](AGENT-TASKS-SPECIFIC-2026-12-19.md#usb05)

<a id="usb06"></a>

- [x] **USB06 · Prototype dual gadget LUNs** · P3 · After [USB05](#usb05)
  - **Implement** — In a new opt-in ConfigFS profile extend `scripts/usb_gadget.sh` and the profile helper for two independent read-only fixtures. Make LUN selection explicit, keep the default single LUN and reject aliases or live rebinds.
  - **Verify** — `make test-usb-ncm test-kvm-api` with a fake config tree. Check each eject, simultaneous use, absent medium and restoration. Require real endpoint evidence before enabling.
  - **Write up** — Descriptor differences, remaining UI work and T2 acceptance.
  - **Offline result · 2026-12-20** — [Issue #238](https://github.com/ShadoHax/ie421fa26/issues/238) at `cf6712d` adds the opt-in `USB_GADGET_STORAGE_PROFILE=dual` layout, independent read-only LUN 0/1 descriptors, explicit fixture-only media validation, and active-media checks across every exported LUN for profile transitions. It rejects ambiguous LUN selection, aliases resolving to one backing file, absent media, non-read-only dual descriptors and writes while the gadget is bound. `make test-usb-ncm` passed 45 tests and `make test-kvm-api` passed 83 tests. The default remains a single mutable LUN; the web/API path still uses only LUN 0. No endpoint increase is expected because multi-LUN is SCSI-level, but real endpoint, kernel, firmware and T2 acceptance evidence remains required before enabling.
  - [Specific instructions for USB06](AGENT-TASKS-SPECIFIC-2026-12-19.md#usb06)

<a id="usb07"></a>

- [x] **USB07 · Assess ACM alongside HID and storage** · P3 · After [USB05](#usb05)
  - **Implement** — Design a separate disabled profile in `docs/USB-NCM.md` and prototype the descriptor plan only in `scripts/usb_gadget_apply.py`. Compute endpoint pressure and define authorized console ownership. Do not attach a shell by default.
  - **Verify** — `make test-usb-ncm`. Test insufficient endpoints, unsupported function, disabled default and original-profile rollback. Keep serial gadget evidence separate from SOL.
  - **Write up** — Endpoint budget and explicit feasibility decision.
  - **Offline result · 2026-12-20** — [Issue #234](https://github.com/ShadoHax/ie421fa26/issues/234) at `cb01f7a` adds the read-only `acm-console` assessment, endpoint tables/budget, ownership boundary and fixture coverage. The conservative preview needs 4 interrupt-IN, 2 interrupt-OUT, 3 bulk-IN and 3 bulk-OUT endpoints; insufficient capacity, unsupported ACM and unknown controller data fail closed without touching links, the UDC or login services. `make test-usb-ncm` passed 42 tests. ACM remains disabled and unverified on hardware; the explicit decision is not to enable it now.
  - [Specific instructions for USB07](AGENT-TASKS-SPECIFIC-2026-12-19.md#usb07)

<a id="pin"></a>

## PIN · Power, reset and CMOS interlocks

*Acceptance route · W08, R10*

<a id="pin01"></a>

- [x] **PIN01 · Preserve deployment-specific pin selection** · P1 · No preceding task
  - **Implement** — Trace the default `config/gpio_pinout.conf` lookup from `src/main.cpp`. Add an explicit locally managed override with strict validation and disabled defaults. Keep private site values out of Git. Document migration and rollback in `docs/GPIO.md`.
  - **Verify** — `make test-system test-install-scripts test-release-deploy`. Test absent override, malformed values, duplicate lines and old release rollback. Config errors must not activate example pins.
  - **Write up** — Chosen precedence and upgrade behavior.
  - **Result · 2026-12-19** — [#111](https://github.com/ShadoHax/ie421fa26/issues/111) integrates the persistent override with current `main` and re-verifies the offline deliverable. `/etc/kvm/gpio_pinout.conf` wins wholesale when present; packaged pins ship disabled; malformed, duplicate, truncated or incompatible mappings fail closed with zero fake GPIO or `pinctrl` actuation; installer/activation fixtures preserve the local file outside releases across rollback. Integrated verification passed `test-kvm-api` 78 tests, `test-system` 37 tests, `test-install-scripts`/`test_system_units` 44 tests and `test-release-deploy` 48 tests. No deployment or physical GPIO actuation is claimed; W08/R10 migration and acceptance remain open.
  - [Specific instructions for PIN01](AGENT-TASKS-SPECIFIC-2026-12-19.md#pin01)

<a id="pin02"></a>

- [x] **PIN02 · Prove the off-state interlock survives races** · P0 · No preceding task
  - **Implement** — Extend fake GPIO coverage in `tests/test_kvm_api.py` and the system suite. Drive on, unknown, stale-off then on, busy, expired confirmation, repeated token, second actor and disconnect between validation and action. Recheck the worker boundary in `src/gpio.cpp` and `src/main.cpp`.
  - **Verify** — `make test-kvm-api test-system test-audit`. Invalid path emits no pulse. A permitted fake pulse releases on error, with one audited outcome, no replay and no concurrent action.
  - **Write up** — State/role/token matrix and residual physical failure modes.
  - **Offline result · 2026-12-19** — [Issue #54](https://github.com/ShadoHax/ie421fa26/issues/54) (`f094976`), re-verified on `1aeed44`: WSL `make test-kvm-api` (70/70), `make test-system` (37/37) and `make test-audit` (5/5) passed with 0 skips. Offline shim only; [W08](MANUAL-CHECKLIST-2026-12-19.md#gpio) hardware/AC-removal rules remain open and JBT1 stays disconnected.
  - [Specific instructions for PIN02](AGENT-TASKS-SPECIFIC-2026-12-19.md#pin02)

<a id="pin03"></a>

- [x] **PIN03 · Add a supervised CMOS proposal boundary** · P1 · After [PIN02](#pin02), [AG02](#ag02)
  - **Implement** — Specify a target-bound proposal in `services/kvm-hub/playbook.py` and `web/playbook.js`. Bind physical mapping and fresh off evidence to the reviewed plan. Keep the actual confirmation in the existing admin flow. Never expose automatic CMOS actuation or persist a confirmation token.
  - **Verify** — `make test-playbook test-hub-gateway test-frontend`. Deny unknown mapping, on state, stale approval, actor change and replay. A simulated admin handoff must still require the product interlock.
  - **Write up** — Exact manual boundary and attended-only T5/T11 proof.
  - [Specific instructions for PIN03](AGENT-TASKS-SPECIFIC-2026-12-19.md#pin03)

<a id="inv"></a>

## INV · Inventory, memory localization and rack views

*Acceptance route · W09, R09*

<a id="inv01"></a>

- [x] **INV01 · Bind inventory to one verified server** · P1 · No preceding task
  - **Implement** — Use `services/kvm-hub/inventory_merge.py`, `hardware_profile.py` and `web/inventory_ui.js`. Add missing ID, duplicate identity, disagreement between FRU and SMBIOS and profile timeout cases. Preserve the source and age of each value and require an explicit link.
  - **Verify** — `make test-inventory test-hardware-profile` and `node --test tests/inventory_ui.test.cjs`. An ambiguous match must remain unlinked. A failed scan cannot erase manual values.
  - **Write up** — Field-level precedence and one conflicting sample.
  - [Specific instructions for INV01](AGENT-TASKS-SPECIFIC-2026-12-19.md#inv01)

<a id="inv02"></a>

- [x] **INV02 · Validate a reviewed board map before installation** · P1 · No preceding task
  - **Implement** — Create an offline validator following `docs/COMPONENT-MAP.md` and `src/component_map.cpp`. Check machine/model, review source, bounded regions, unique IDs, duplicate normalized locators and conflicting labels. Provide a synthetic example only.
  - **Verify** — `make test-inventory` plus `PYTHONPATH=tests python3 -m unittest -v test_component_map_api`. Test swapped model, missing provenance, out-of-range geometry and symlink. Verify missing versus invalid map messages.
  - **Write up** — Validation results and W09 information still needed for each real map.
  - [Specific instructions for INV02](AGENT-TASKS-SPECIFIC-2026-12-19.md#inv02)

<a id="inv03"></a>

- [x] **INV03 · Join EDAC, SEL and memtest without guessing** · P1 · After [INV02](#inv02)
  - **Implement** — Add fixtures in `tests/test_memtest.py` and `tests/memtest_ui.test.cjs` for the parser in `services/kvm-mcp/memtest.py` and `web/memtest.js`. Match only fresh evidence for one machine and an exact reviewed locator. Preserve manual review.
  - **Verify** — `make test-memory-findings` and `node --test tests/memtest_ui.test.cjs tests/component_map_ui.test.cjs`. Address-only, multiple locators, zero errors and wrong board must never highlight a definitive bad slot.
  - **Write up** — Evidence-to-draft table and uncertainty messages.
  - **Result · 2026-12-19** — [Issue #88](https://github.com/ShadoHax/ie421fa26/issues/88) extends `tests/test_memtest.py` and `tests/memtest_ui.test.cjs` with `host-a` (transcript, SEL, EDAC) vs `host-b` (same `slot_label: "A1"`) fixtures verifying exact reviewed locators draft only after confirmation and unresolved/ambiguous/out-of-band/stale cases never highlight or auto-save (`test_memtest` 6/6 OK, Node UI 6/6 pass). `memtest.py`/`web/memtest.js` unchanged; timestamp/window correlation remains outside the single-transcript API.
  - [Specific instructions for INV03](AGENT-TASKS-SPECIFIC-2026-12-19.md#inv03)

<a id="inv04"></a>

- [x] **INV04 · Build the supervised memory workflow** · P2 · After [INV03](#inv03), [AG02](#ag02), [BOOT02](#boot02)
  - **Implement** — Add a small state machine beside `services/kvm-hub/playbook.py` for selecting the approved diagnostic entry, pausing for the separately approved boot, accepting a bounded transcript and invoking `analyze_memtest`. Include cancel and return-to-normal instructions. Never accept arbitrary shell steps.
  - **Verify** — Test fake boot refused, transcript from wrong run, clean pass, real locator fixture, missing mapping and cancellation after boot. `make test-playbook test-memory-findings`. Exercise the final draft in Diagnose.
  - **Write up** — One run ID joining boot, evidence, reviewed map and operator decision.
  - **Result · 2026-12-20** — [Issue #212](https://github.com/ShadoHax/ie421fa26/issues/212) adds `MemoryDiagnosticWorkflow` beside `playbook.py`: explicit `proposed` → `waiting_for_operator` → `transcript_received` → `reviewed`/`canceled` transitions, a fixed `memtest86plus` entry, separate boot attestation, run-labelled bounded transcript intake, read-only `analyze_memtest` invocation, exact reviewed-map draft matching and Diagnose parity without auto-save, shell steps, reboot or power action. Offline fixtures cover fake/early boot, wrong target/run, oversized and duplicate transcripts, clean pass, real locator, missing map, target drift, restart persistence and cancellation after boot. `make test-playbook` passed 41/41, `make test-memory-findings` 17/17 and `make test-repo` 8/8. One run ID joins the boot attestation, transcript evidence, reviewed-map match and operator decisions; a real boot, reviewed physical board map and W09/R09 acceptance remain open.
  - [Specific instructions for INV04](AGENT-TASKS-SPECIFIC-2026-12-19.md#inv04)

<a id="inv05"></a>

- [x] **INV05 · Reconcile time and error observation history** · P1 · After [DISK06](#disk06)
  - **Implement** — Use `web/clock_observations_ui.js`, `web/edac_finding.js`, `tests/test_clock_api.py` and `tests/test_edac_api.py`. Keep unavailable PTP distinct from a measured offset and historical errors distinct from a new count increase. Prevent silent source switching.
  - **Verify** — `make test-memory-findings test-frontend`. Replay counter reset, unavailable device, future timestamp, reordered imports and another target with the same locator.
  - **Write up** — What is measured, what is derived and what cannot be concluded.
  - [Specific instructions for INV05](AGENT-TASKS-SPECIFIC-2026-12-19.md#inv05)

<a id="inv06"></a>

- [x] **INV06 · Separate expected PSU redundancy from installed count** · P2 · No preceding task
  - **Implement** — In `services/kvm-hub/hardware_profile.py` and `services/kvm-mcp/psu.py` propose an optional reviewed desired count. Keep actual bays and presence independent. Update `web/hardware_ui.js` only after the shape is agreed.
  - **Verify** — `make test-hardware-profile` and `node --test tests/hardware_ui.test.cjs`. Test intentional single, missing required second, stale profile, numbering disagreement, input lost and clear. Live faults always take precedence.
  - **Write up** — Expectation, presence and severity table.
  - **Result · 2026-12-19** — [#98](https://github.com/ShadoHax/ie421fa26/issues/98) separates `psu_desired` (reviewed intended installed count) from `psu_expected`/`bay_count` (chassis capacity), `installed`/`detected` presence and per-supply health. Offline fixtures cover lost redundancy, intentional single supply, failed supply precedence, unknown intent, stale profile rejection, non-contiguous numbering, input lost and clear, and atomic rejection of intended counts above known bays. `make test-hardware-profile` passed 55 tests; `node --test tests/hardware_ui.test.cjs` passed 12 tests. No deployment or live power-supply acceptance is claimed.
  - [Specific instructions for INV06](AGENT-TASKS-SPECIFIC-2026-12-19.md#inv06)

<a id="inv07"></a>

- [x] **INV07 · Exercise real rack layout round trips** · P2 · No preceding task
  - **Implement** — In `services/kvm-hub/racks.py`, `web/rack.js` and `web/rack_3d.js` test one shared physical layout, two BMCs, peripherals and legacy `@console`. Respect revision conflicts and admin-only edits. Preserve explicit target on navigation.
  - **Verify** — `make test-hub-gateway` and `node --test tests/rack_ui.test.cjs`. Test overlapping U ranges, simultaneous saves, unplaced count and 2D/3D click-through. The shortcut is never a third server.
  - **Write up** — Layout version, visible counts and R09 walkthrough.
  - [Specific instructions for INV07](AGENT-TASKS-SPECIFIC-2026-12-19.md#inv07)

<a id="inv08"></a>

- [x] **INV08 · Prove DIMM temperature attribution** · P2 · No preceding task
  - **Implement** — Use `services/kvm-bmc/probe.py` and `web/bmc_monitoring.js` to map populated and missing per-DIMM sensors alongside generic board sensors. Carry units, age, original label and any verified locator separately.
  - **Verify** — `make test-bmc test-bmc-sidecar` and `node --test tests/bmc_monitoring_ui.test.cjs`. Chassis-only readings cannot create DIMM values. Cover stale, duplicate and unparseable sensors.
  - **Write up** — Fixture sensor matrix and the missing real sensor source.
  - **Result · 2026-12-19** — [Issue #91](https://github.com/ShadoHax/ie421fa26/issues/91) adds offline DIMM-vs-chassis attribution, reordering, dropped-mapping, duplicate, and invalid/unparseable sensor fixtures in `tests/test_bmc_probe.py` and `tests/bmc_monitoring_ui.test.cjs` (`test_bmc_probe` 19/19 OK, `bmc_monitoring_ui.test.cjs` 12/12 pass). `probe.py`/`bmc_monitoring.js` unchanged. Remaining gap: X9 exposes no per-DIMM temperature sensor; real Redfish `RelatedItem` path untested on hardware.
  - [Specific instructions for INV08](AGENT-TASKS-SPECIFIC-2026-12-19.md#inv08)

<a id="ops"></a>

## OPS · Notifications, routine maintenance and evidence retention

*Acceptance route · W09, R11*

<a id="ops01"></a>

- [x] **OPS01 · Distinguish a silent monitor from a healthy one** · P0 · No preceding task
  - **Implement** — Trace `services/kvm-monitor/monitor.py` health publication and `web/console_status.js`. Expose last successful poll, last delivery, disabled, unset destination, stale and failed delivery distinctly. Never render endpoint secrets.
  - **Verify** — `make test-monitor test-frontend` with stopped daemon, old healthy state file, retry exhaustion, success and recovery. Healthy polling must not imply received notifications.
  - **Write up** — Displayed state and what still requires external receipt.
  - [Specific instructions for OPS01](AGENT-TASKS-SPECIFIC-2026-12-19.md#ops01)

<a id="ops02"></a>

- [x] **OPS02 · Test alert delivery across restarts** · P1 · After [OPS01](#ops01)
  - **Implement** — Use `services/kvm-monitor/alert-cases.json` and `tests/test_monitor.py` with local webhook and mail doubles. Include debounce, escalation, repeated battery warning, loss of hub, destination failure and recovery after restart.
  - **Verify** — `make test-monitor`. Assert one raise, bounded retries and one clear per incident. Verify no duplicate burst and no credential in the stored error.
  - **Write up** — Timestamped delivery log by channel and R11 receipt gap.
  - [Specific instructions for OPS02](AGENT-TASKS-SPECIFIC-2026-12-19.md#ops02)

<a id="ops03"></a>

- [x] **OPS03 · Require a fresh archive before SEL clear** · P1 · No preceding task
  - **Implement** — In `services/kvm-hub/routine.py` inspect the save/propose/approve path. Add a digest and source recheck if missing. Bind archive, server and current log generation to the approval. Keep the narrow routine grant separate from chat.
  - **Verify** — `make test-routine test-hub-gateway`. Simulate failed archive, newly arrived event, changed identity, revoked admin, decline and repeated approval. No clear on drift. Use a fake SEL only.
  - **Write up** — Archive evidence and exact clear-call count in each case.
  - [Specific instructions for OPS03](AGENT-TASKS-SPECIFIC-2026-12-19.md#ops03)

<a id="ops04"></a>

- [x] **OPS04 · Surface routine outcomes clearly** · P1 · After [OPS03](#ops03)
  - **Implement** — Use `web/routine.js` and `web/hub.js` for stale timer, archived only, pending admin, declined, blocked and cleared on the correct machine. Keep prior findings and distinguish missing report from no faults.
  - **Verify** — `node --test tests/routine_ui.test.cjs tests/hub_ui.test.cjs` plus repeated `make test-routine` on Linux. Trace a failed API response without promoting a transient Windows fixture error to a product bug.
  - **Write up** — UI states and reproducible failures with timestamps.
  - **Result · 2026-12-19** — [Issue #89](https://github.com/ShadoHax/ie421fa26/issues/89) updates `web/routine.js` (54 h stale-timer warning, missing-report vs zero-finding states, archive-only rows, independent `data-archive`/`data-decision`/`data-postcondition` fields with target/report row keys, role-gated pending links, `loadGen` race guard, preserved action errors, HTTP status tracing, 401/403 control hiding) and `web/hub.js` (`pollGen` guard in `openFromLink()`). Verified Node `routine_ui` + `hub_ui` (27/27 pass) and baseline `RoutineIntegrationTest` (3/3 OK). Offline only; not deployed or live-verified.
  - [Specific instructions for OPS04](AGENT-TASKS-SPECIFIC-2026-12-19.md#ops04)

<a id="ops05"></a>

- [x] **OPS05 · Budget storage and test stale SMART reports** · P1 · No preceding task
  - **Implement** — Follow `scripts/storage_status.py`, the storage timer and `docs/STORAGE.md`. Report unavailable SMART separately from healthy, track release, upload, image and data filesystem capacity without deleting anything, and flag stale collection.
  - **Verify** — `make test-storage-status test-monitor` with shared mount, missing SSD, full filesystem, absent smartctl and delayed timer. Avoid counting the same volume twice.
  - **Write up** — Capacity assumptions, warning thresholds and user-owned retention choices.
  - **Result · 2026-12-19** — [Issue #92](https://github.com/ShadoHax/ie421fa26/issues/92) extends `scripts/storage_status.py` (`smart_state`, `st_dev`-deduplicated `collect_filesystems()`, `evaluate_report_age()`/`evaluate_report()`, zero deletion), expands `tests/test_storage_status.py` (`make test-storage-status` 8/8 OK, 0 skips), and updates `docs/STORAGE.md` with monitored paths, thresholds, capacity assumptions, and user-owned retention. Live hub verification of `/run/kvm/storage.json` and `GET /api/device/storage` remains open.
  - [Specific instructions for OPS05](AGENT-TASKS-SPECIFIC-2026-12-19.md#ops05)

<a id="ops06"></a>

- [x] **OPS06 · Build a Grafana server metrics dashboard** · P1 · No preceding task
  - **Implement** — Build an importable dashboard for a selected Linux Node Exporter job and instance. Show OS uptime, scrape status, CPU, memory, filesystems and available hardware temperatures.
  - **Verify** — `make test-monitor`, synthetic PromQL cases and isolated Grafana import with source binding before publishing the artifact.
  - **Write up** — [Import, evidence limits and rollback](../group_07_project-main/docs/MONITOR.md#grafana-server-metrics).
  - **Result · 2026-12-20 UTC** — [OPS06 #142](https://github.com/ShadoHax/ie421fa26/issues/142) passed 38 synthetic expressions and an eight-panel Grafana import offline. Private target comparison remains open in [R11](REMOTE-ACCEPTANCE-2026-12-19.md#r11).
  - [Specific instructions for OPS06](AGENT-TASKS-SPECIFIC-2026-12-19.md#ops06)

<a id="fan"></a>

## FAN · Fan control, Redfish and BIOS changes

*Acceptance route · W01, W04, R12*

<a id="fan01"></a>

- [x] **FAN01 · Test loss of fan ownership evidence** · P0 · No preceding task
  - **Implement** — Extend `tests/test_bmc_fans.py` around `services/kvm-bmc/fans.py`. Exercise intentional full mode, crash before takeover, failed file and directory sync, damaged state, restart with changed identity and failed hand-back. Preserve existing durable-intent logic.
  - **Verify** — `make test-bmc-fans`. Verify no takeover after failed persistence, correct saved mode when known and an explicit unresolved fault when restore cannot be confirmed.
  - **Write up** — Ownership and recovery matrix, including BMC network loss.
  - **Offline result · 2026-12-19** — [Issue #27](https://github.com/ShadoHax/ie421fa26/issues/27) (`f7c4b8c`), re-verified on `1aeed44`: WSL `make test-bmc-fans` passed (82/82, 0 skips) with the ownership/recovery matrix recorded on #27. Offline/fakes only; [W01](MANUAL-CHECKLIST-2026-12-19.md#w01)/[W04](MANUAL-CHECKLIST-2026-12-19.md#w04)/[R12](REMOTE-ACCEPTANCE-2026-12-19.md#r12) live fan acceptance remains open.
  - [Specific instructions for FAN01](AGENT-TASKS-SPECIFIC-2026-12-19.md#fan01)

<a id="fan02"></a>

- [x] **FAN02 · Distinguish attempted restore from confirmed hand-back** · P0 · After [FAN01](#fan01)
  - **Implement** — In `services/kvm-bmc/main.py` and `web/fan_control.js` make the selected sidecar identity, last good sample, controller owner, restore pending and last confirmed mode visible. Do not conflate raw MCP duty with closed-loop control.
  - **Verify** — `make test-bmc-sidecar test-bmc-fans` and `node --test tests/fan_control_ui.test.cjs`. Inject three stale samples, write refusal, target swap and interrupted restore. Suppress control while identity is uncertain.
  - **Write up** — Operator messages, sidecar limitations and independent cooling fallback.
  - [Specific instructions for FAN02](AGENT-TASKS-SPECIFIC-2026-12-19.md#fan02)

<a id="fan03"></a>

- [x] **FAN03 · Resolve quiet-profile permission consistency** · P1 · After [UI01](#ui01)
  - **Owner decision (2026-12-19)**: [#194](https://github.com/ShadoHax/ie421fa26/issues/194) allows operators and admins to select `quiet` through both APIs. Automatic takeover and above-default temperature targets require an admin.
  - **Implement** — Compare `src/bmc_proxy.cpp`, `services/kvm-bmc/main.py`, `web/fan_control.js` and role documentation. Present the owner the current matrix. After a decision use one authorization rule across fan and thermal-policy changes. Keep automatic takeover admin-only.
  - **Verify** — `make test-bmc-proxy test-bmc-fans test-frontend` with viewer/operator/admin, direct API and indirect policy change. Confirm floors and hardware protection are unaffected.
  - **Write up** — Recorded decision, both routes' results and any remaining mismatch.
  - [Specific instructions for FAN03](AGENT-TASKS-SPECIFIC-2026-12-19.md#fan03)

<a id="fan04"></a>

- [x] **FAN04 · Normalize and redact the real BMC dump** · P1 · No preceding task
  - **Implement** — Follow `services/kvm-bmc/probe.py` and `src/bmc_proxy.cpp`. Build a redacted fixture for a Redfish-capable generation, missing resources, redirected inventory and IPMI fallback. Separate discovery from a full product dump.
  - **Verify** — `make test-bmc test-bmc-proxy`. Check vendor identity, sensor units, omissions, missing media paths and redaction of private fields. Retain no credentials.
  - **Write up** — Normalized dump field list and the unverified product export.
  - [Specific instructions for FAN04](AGENT-TASKS-SPECIFIC-2026-12-19.md#fan04)

<a id="fan05"></a>

- [x] **FAN05 · Validate tuning rollback and stale evidence** · P1 · After [FAN02](#fan02)
  - **Implement** — Extend `services/kvm-hub/thermal_tuning.py` and `tests/test_thermal_tuning.py` with a fake clock, changed sidecar, drifted policy, missing data, approval timeout and breached limit at recheck.
  - **Verify** — `make test-thermal-tuning test-bmc-fans`. Simulate the 30-minute recheck, including restart across the interval. No tuning on unverified identity. A failed revert remains visible.
  - **Write up** — Proposal-through-recheck timeline, with R12 still separate.
  - [Specific instructions for FAN05](AGENT-TASKS-SPECIFIC-2026-12-19.md#fan05)

<a id="fan06"></a>

- [x] **FAN06 · Verify BIOS plans preserve cooling intent** · P1 · After [FAN02](#fan02)
  - **Implement** — In `services/kvm-hub/bios_optimize.py` and `services/kvm-mcp/bios.py` test recorded-checklist versus Redfish pending writes, current thermal policy, snapshot drift, missing ETag and conditional conflict. Preserve admin approval per batch.
  - **Verify** — `make test-bios-optimize` and `node --test tests/bios_ui.test.cjs`. Reject changed or stale batch, do not reboot on apply, verify actual values only on fresh post-boot evidence.
  - **Write up** — Before/pending/verified table and exact manual reboot gate.
  - **Offline result · 2026-12-20** — [Issue #211](https://github.com/ShadoHax/ie421fa26/issues/211), tested ref `devin/211-fan06-bios-cooling-intent`: Redfish fixture evidence is `SysProfile=PerfPerWattOptimizedDapc` / `ProcVirtualization=Disabled` before, `SysProfile=PerfOptimized` / `ProcVirtualization=Enabled` pending after approval, `pending` rather than applied before reset, and verified only after the fake post-boot read. Pending-write, attribute-snapshot, endpoint-metadata, cooling-policy, batch, exact-readback (including complete future-settings projection) and ETag conflicts now close the batch to a fresh review rather than retrying it; apply performs only the BIOS PATCH and no reboot. Checklist approval remains zero-write, but its manual gate is unchanged: follow the approved checklist, save/reset, power fully off for 30 s, power on, re-enter setup, record the values again, then Verify. `make test-bios-optimize` passed 33/33, `node --test tests/bios_ui.test.cjs` passed 7/7, and `make test-repo` passed 8/8; offline fakes only, with W04/R12 live acceptance still open.
  - [Specific instructions for FAN06](AGENT-TASKS-SPECIFIC-2026-12-19.md#fan06)

<a id="exp"></a>

## EXP · Experiment loop and measured validation

*Acceptance route · R12. The design and slice breakdown live in [EXPERIMENT-LOOP-2026-12-19.md](EXPERIMENT-LOOP-2026-12-19.md); live x9-lab use is coordinated in umbrella issue #49 before and after each session. Nothing in this group is automatic: every boot, power action and change application is a separately approved proposal.*

<a id="exp01"></a>

- [x] **EXP01 · Experiment domain model and noise-aware comparison** · P1 · No preceding task
  - **Implement** — `services/kvm-hub/experiment.py`: versioned workload catalog, run validation (identity, windows, coverage, load-parameter echo cross-check), per-phase metric extraction, noise-aware comparison, per-metric verdicts.
  - **Verify** — `make test-experiment` (offline, fakes only).
  - **Write up** — Merged 2026-12-19 in `9e25c79` (implementation `ccdd522`), issue #50. No live component.
  - [Specific instructions for EXP01](AGENT-TASKS-SPECIFIC-2026-12-19.md#exp01)

<a id="exp02"></a>

- [x] **EXP02 · rescue-bench workload runner and hub report ingestion** · P1 · After [EXP01](#exp01)
  - **Implement** — `images/alpine-rescue/runtime/rescue-bench` + `rescue-bench-report` (busybox-only RAM load, honest aborts), builder overlay wiring, `/api/experiment/report` in `src/experiment_report.cpp` with the shared boot-ingress module `src/boot_report.cpp` factored out of `inventory.cpp`.
  - **Verify** — `make test-experiment test-rescue` (offline; includes a real-runner-against-real-endpoint cross test).
  - **Write up** — Merged 2026-12-19, issue #57. No live component; the runner has never executed on a target.
  - [Specific instructions for EXP02](AGENT-TASKS-SPECIFIC-2026-12-19.md#exp02)

<a id="exp03"></a>

- [x] **EXP03 · Run orchestration state machine** · P1 · After [EXP02](#exp02)
  - **Implement** — `services/kvm-hub/experiment_orchestrator.py` + the `experiment_boot`/`experiment_apply_change` MCP tools (`services/kvm-mcp/experiment_ops.py`) + the `/thermal-samples` sidecar endpoint; every machine-touching step is an approval-gated proposal, failures park for the person's retry, run assembly cross-checks target clocks in monotonic space.
  - **Verify** — `make test-experiment` includes `test_experiment_orchestrator` (20 fake end-to-end tests: lifecycle, deadline, staleness, identity mismatch, persistence, route gating).
  - **Write up** — Merged 2026-12-19, issue #62; the as-implemented section of [EXPERIMENT-LOOP-2026-12-19.md](EXPERIMENT-LOOP-2026-12-19.md) has the state machine diagram and the person-required paths. No live component: the netboot write is refused in production (no service-write grant yet), honestly recorded as a boot failure.
  - [Specific instructions for EXP03](AGENT-TASKS-SPECIFIC-2026-12-19.md#exp03)

<a id="exp04"></a>

- [x] **EXP04 · Experiment UI** · P1 · After [EXP03](#exp03)
  - **Implement** — `web/experiments.html` + `web/experiments.js`: propose form prefilled from the watched machine, run watch with phase progress, per-metric verdicts with median/spread/delta numbers, keep/revert through the same proposal-approval machinery as every other machine action. Viewers see the gated inert form; operators and admins can propose.
  - **Verify** — 19 fixture and DOM-level tests in `tests/experiments.test.cjs` (one fixture per state, verdict rendering, viewer/operator role gating); the page passes the repository-wide header/id consistency invariants; hub gateway tests green.
  - **Write up** — [EXPERIMENTS.md](../group_07_project-main/docs/EXPERIMENTS.md): operator flow including how inconclusive is a measurement outcome (noise exceeding the effect), never a failure.
  - [Specific instructions for EXP04](AGENT-TASKS-SPECIFIC-2026-12-19.md#exp04)

<a id="exp05"></a>

- [x] **EXP05 · Thermal tuning integration** · P2 · After [EXP04](#exp04)
  - **Implement** — `services/kvm-hub/thermal_tuning.py` `validate()` plus the poll-loop reconciliation: the suggestion is stored as a preview plan and becomes the experiment's change-set (`thermal-plan`, linked both ways); the plan's application approval surfaces only when the baseline is measured, never before; the decision ends the validation validated/refuted/inconclusive/incomplete with the comparison attached as evidence. `POST /hub/api/thermal/validate` and the `validate_thermal_tuning` MCP tool are the entry points.
  - **Verify** — 10 integration tests in `tests/test_thermal_experiment.py` (one fake world: real sidecar handler, controller, clock and approval machinery feeding both the tuner and the orchestrator): the end-to-end proposal, the refuted end state with the approval-gated rollback restoring the pre-experiment policy, noise-driven inconclusive, and the never-applied honesty cases; `test_thermal_tuning` and the experiment suites green offline.
  - **Write up** — [EXPERIMENT-LOOP-2026-12-19.md](EXPERIMENT-LOOP-2026-12-19.md): which rule-based suggestions measurement replaced (the loosening bets — undo and quieter) and which it did not (the safety corrections), plus the honest reading of "never applied" as never-retained.
  - [Specific instructions for EXP05](AGENT-TASKS-SPECIFIC-2026-12-19.md#exp05)

<a id="exp06"></a>

- [ ] **EXP06 · x9-lab live validation** · P1 · After [EXP03](#exp03)
  - **Implement** — Coordinated live runs on x9-lab per umbrella issue #49: no-op batches first (measurement variance study), then real change batches. Thermal time constants validated against the catalog durations.
  - **Verify** — Dated acceptance record: one no-op experiment end to end through the product path, then one real change with per-metric verdicts.
  - **Write up** — The variance study and the dated acceptance record.
  - **Offline support result · 2026-12-23** — [ShadoHax/ie421fa26#49](https://github.com/ShadoHax/ie421fa26/issues/49): `scripts/analyze_experiment_variance.py` is built as an offline, no-network wrapper that turns an exported product experiment object, API response, or selected state-file record into the canonical no-op variance JSON. It is fixture-tested only and does not satisfy or advance the live x9-lab validation itself.
  - [Specific instructions for EXP06](AGENT-TASKS-SPECIFIC-2026-12-19.md#exp06)

<a id="exp07"></a>

- [ ] **EXP07 · POST-failure auto-revert and SOL checklist automation** · P2 · After [EXP06](#exp06)
  - **Implement** — Boot-failure detection (screen reading exists) gating automatic rollback of a change batch; automation of the X9 recorded-checklist path over SOL.
  - **Verify** — Offline simulation first; live only with explicit per-action owner approval.
  - **Write up** — Failure-injection matrix and the exact moments a person is still required.
  - **Offline support result · 2026-12-23** — [ShadoHax/ie421fa26#321](https://github.com/ShadoHax/ie421fa26/issues/321): EXP07a builds the offline failure-injection gate: during a BIOS-plan batch boot, only a fresh high-confidence model reading of explicit POST/firmware error evidence abandons the dead measurement and opens the ordinary BIOS rollback proposal. Uncertainty, baseline/manual boots and boot-media errors never trigger it. Applying, resetting and verifying the rollback remain person-approved steps; SOL checklist automation and live validation remain open.
  - [Specific instructions for EXP07](AGENT-TASKS-SPECIFIC-2026-12-19.md#exp07)

<a id="ag"></a>

## AG · Supervised diagnosis and recovery

*Acceptance route · R10, R13*

<a id="ag01"></a>

- [x] **AG01 · Specify one-server playbook context** · P0 · No preceding task
  - **Implement** — In `../plans/API-CATALOG.md` specify an additive selected target for preview and start, bound to a validated machine and endpoint revision. Compare `services/kvm-hub/diagnostic_run.py` with `playbook.py`. Explicitly separate hub-local power/LED evidence from selected BMC evidence.
  - **Verify** — Write request/response fixtures for two targets, single compatible legacy target, no default, endpoint drift, absent physical link and missing target. Review against `tests/test_playbook.py`.
  - **Write up** — Contract diff with legacy behavior and error states.
  - [Specific instructions for AG01](AGENT-TASKS-SPECIFIC-2026-12-19.md#ag01)

<a id="ag02"></a>

- [x] **AG02 · Carry target identity across every playbook step** · P0 · After [AG01](#ag01)
  - **Implement** — Implement the selected context in `services/kvm-hub/playbook.py` and `hub.py`. Preserve the existing expected-test check. Store the verified target in the session and refuse a changed target at follow-up, image inspection and verification. Do not infer a new host from the current list.
  - **Verify** — `make test-playbook test-hub-gateway`. Use two BMCs, no explicit server, rename, replacement, local-only observation, takeover during a pending read and a valid second step. Count per-server calls.
  - **Write up** — Session trace showing preflight, first test, verification and stop reasons.
  - **Result · 2026-12-19** — [Issue #77](https://github.com/ShadoHax/ie421fa26/issues/77) implements one-server target binding (`server`, `inventory_id`, non-secret `endpoint_revision`) across preview, start, follow-up, image inspection and outcome verification, refusing target drift/replacement/switch and keeping unlinked hub-local power LEDs separate from `selected-bmc` evidence. Offline `make test-playbook` (22/22) and `make test-hub-gateway` (180/180) passed; AG03 UI wiring and R10 live acceptance remain open.
  - [Specific instructions for AG02](AGENT-TASKS-SPECIFIC-2026-12-19.md#ag02)

<a id="ag03"></a>

- [x] **AG03 · Keep diagnosis tied to the displayed machine** · P1 · After [AG02](#ag02)
  - **Implement** — Wire `web/playbook.js` to the selected target and show scope, proposed test, evidence source and timestamp before running. Prevent stale preview or result application after switch. Display manual-only steps explicitly.
  - **Verify** — `node --test tests/playbook_ui.test.cjs tests/diagnostic_run_ui.test.cjs`. Switch machines during preview, remove one, change proposed test and take over. Verify no cross-server history or follow-up.
  - **Write up** — UI sequence for one complete read-only M7 workflow.
  - **Result · 2026-12-19** — [#130](https://github.com/ShadoHax/ie421fa26/issues/130) binds the supervised playbook panel to the `#console=<server>` machine. `console_status.js` requests target-specific previews and serializes overlapping replies; `playbook.js` displays target, proposed test, evidence scope and observation time, echoes server/endpoint revision on start, invalidates preview and in-flight UI actions on target switch, keeps mismatched or unbound legacy sessions inert, labels manual-only steps, and discards pending follow-up success after takeover. `node --test tests/playbook_ui.test.cjs tests/diagnostic_run_ui.test.cjs` passed 10/10 and `make test-frontend` passed 367/367. DOM/fake-server evidence only; R10 live acceptance remains open.
  - [Specific instructions for AG03](AGENT-TASKS-SPECIFIC-2026-12-19.md#ag03)

<a id="ag04"></a>

- [x] **AG04 · Verify the triage catalog across Python and JavaScript** · P1 · No preceding task
  - **Implement** — Drive `agent/triage.py` and `web/triage_rules.js` from shared `agent/triage-cases.json`. Cover noisy screen evidence, stale BMC, thermal faults, memory counters, blank panel and conflicting power. Do not trigger remediation from a model label.
  - **Verify** — `make test-triage test-frontend`. Compare ordered hypotheses and exact first-test IDs including `read_bmc_sensors`. Flag missing, inconsistent or unknown IDs.
  - **Write up** — Scenario-by-scenario decision table and human rationale.
  - [Specific instructions for AG04](AGENT-TASKS-SPECIFIC-2026-12-19.md#ag04)

<a id="ag05"></a>

- [x] **AG05 · Prove recovery stops on incomplete evidence** · P0 · No preceding task
  - **Implement** — Use `services/kvm-hub/recovery.py` and `tests/test_recovery.py`. Model failed versus unknown OS probes, incomplete audit window, other hosts down, target identity drift and an operator action between suggestion and approval. Preserve the fresh recheck before dispatch.
  - **Verify** — `make test-recovery test-hub-gateway`. Assert no proposal or reset for insufficient evidence, no repeat on ambiguous outcome, one approved fake dispatch and postcondition from the OS check.
  - **Write up** — Timeline for blocked, declined, failed and recovered cases.
  - **Result · 2026-12-19** — [Issue #66](https://github.com/ShadoHax/ie421fa26/issues/66) binds target route and access through approval and requires a fresh healthy peer check when multiple OS checks exist. Offline [timeline](RECOVERY-EVIDENCE-2026-12-19.md); R13 live evidence remains open.
  - [Specific instructions for AG05](AGENT-TASKS-SPECIFIC-2026-12-19.md#ag05)

<a id="ag06"></a>

- [x] **AG06 · Recheck approval invariants as a single workflow** · P1 · No preceding task
  - **Implement** — Use `tests/test_hosted_agent_approvals.py` and `web/hub.js`. Combine duplicate provider IDs, outdated digest, literal boolean checks, policy edits, role revocation, decline, restart and budgeted resumes. Extend existing coverage where combinations are absent.
  - **Verify** — `make test-hub-gateway` and `node --test tests/hub_ui.test.cjs`. Check one-use decision, no widened permissions on resume, bounded job and no unattended memory write.
  - **Write up** — Which A1–A11 findings have tests and any remaining reproducer.
  - **Result · 2026-12-19** — [Issue #90](https://github.com/ShadoHax/ie421fa26/issues/90) adds `CombinedWorkflowTest` in `tests/test_hosted_agent_approvals.py` exercising A1–A4, A7, A10, and restart invalidation as two combined HTTP workflows (`test_hosted_agent_approvals` 23/23 OK, `hub_ui.test.cjs` 16/16 pass; A5/A6/A11 remain covered by existing suites). Remaining open reproducer filed as [#107](https://github.com/ShadoHax/ie421fa26/issues/107): `services/kvm-hub/hub.py:979` omits `agent/decide` from `fresh=True`, allowing a cached demoted cookie HTTP 200 within 15 s (not fixed in that change). Follow-up [#107](https://github.com/ShadoHax/ie421fa26/issues/107) now closes that gap offline by rechecking the actor before accepting a decision.
  - [Specific instructions for AG06](AGENT-TASKS-SPECIFIC-2026-12-19.md#ag06)

<a id="ag07"></a>

- [x] **AG07 · Design the second supervised repair workflow** · P2 · After [AG02](#ag02), [MED01](#med01), [AG06](#ag06)
  - **Implement** — Add a bounded repair-image plan module under `services/kvm-hub/`. Reuse `plan_impact` in `services/kvm-mcp/server.py` and existing virtual-media orchestration. Bind server, allowlisted image, intended boot and separate approval to a fixed plan. Reject unknown steps. Start with a preview only.
  - **Verify** — Use `make test-playbook test-bmc-mcp` with image drift, expired approval, unavailable boot method and an unrelated target. Preview must send zero device commands.
  - **Write up** — State diagram, typed schema, manual checkpoint and failure recovery.
  - **Result · 2026-12-20** — [Issue #177](https://github.com/ShadoHax/ie421fa26/issues/177) adds `services/kvm-hub/repair_plan.py`, a pure preview-only planner with a stable exact-plan ID, typed mount/arm/power/observe phases, separate approval and manual power checkpoints, observable recovery criteria, allowlisted image digest binding and machine-readable block reasons. Ten `RepairPlanTest` fixtures cover valid preview stability, same-name image drift, missing capabilities, unknown/reordered/missing steps, expired approval, unrelated target/revision drift, unavailable or persistent boot methods and a driver spy (`make test-playbook` 32/32 OK, `make test-bmc-mcp` 209/209 OK, baseline `PlanImpactTest` 2/2 OK). No executor, device call, live media, deployment or second-playbook live proof is claimed.
  - [Specific instructions for AG07](AGENT-TASKS-SPECIFIC-2026-12-19.md#ag07)

<a id="ag08"></a>

- [x] **AG08 · Implement verification and stop states for repair** · P2 · After [AG07](#ag07)
  - **2026-12-20** [AG08 #236](https://github.com/ShadoHax/ie421fa26/issues/236) · Offline on `codex/236-repair-stop`. The repair journal blocks replay and requires independent boot evidence after a supervised reset. R04/R07 live proof remains open.
  - **Implement** — In the AG07 module connect approved steps to the existing gateway using an injected executor. Store the plan ID, evidence, phase and terminal status. Require an observed boot result, handle timeout as unknown, expose takeover and no automatic replay.
  - **Verify** — Test fake success, rejected approval, takeover during wait, lost reply, restart after dispatch and wrong screen. `make test-playbook test-hub-gateway`. Assert rollback occurs only at known-safe phases.
  - **Write up** — Trace and live-proof checklist for the second original F5 playbook.
  - [Specific instructions for AG08](AGENT-TASKS-SPECIFIC-2026-12-19.md#ag08)

<a id="ev"></a>

## EV · M8 evaluation and reproducible evidence

*Acceptance route · W10, R13*

<a id="ev01"></a>

- [x] **EV01 · Freeze the experiment before intervention** · P0 · No preceding task
  - **Implement** — Add a reviewed plan schema under `evaluation/` and a validator in `evaluation/fault_run.py`. Include fault type, target alias, approved scope reference, expected tests from `agent/triage.py`, recovery criterion, observer, abort condition and UTC. Keep the preview non-actuating.
  - **Verify** — `make test-evaluation`. Reject unknown tests, empty criteria, wrong target and altered expectations on resume. Dry run must not execute the injection command or approve a reset.
  - **Write up** — Two synthetic sample plans and a normalized plan identifier.
  - [Specific instructions for EV01](AGENT-TASKS-SPECIFIC-2026-12-19.md#ev01)

<a id="ev02"></a>

- [x] **EV02 · Keep exactly the current recovery episode** · P0 · After [EV01](#ev01)
  - **Implement** — The hung-OS path saves the whole `agent/recovery/runs` response. Expose a stable session identifier alongside the generated scenario ID in `services/kvm-hub/recovery.py`. Match the new session, target and injection window before accepting a record. Save only that episode for scoring. Preserve unrelated history on the hub.
  - **Verify** — `make test-evaluation test-recovery` with two preexisting sessions, new session on another host, multiple candidates, no candidate and timeout. Ambiguous evidence is incomplete.
  - **Write up** — Before/after record IDs and why each excluded episode was rejected.
  - [Specific instructions for EV02](AGENT-TASKS-SPECIFIC-2026-12-19.md#ev02)

<a id="ev03"></a>

- [x] **EV03 · Record failed attempts without inventing recovery** · P0 · After [EV01](#ev01)
  - **Implement** — Extend the manual `record` path in `evaluation/fault_run.py` to emit the scorer's incomplete form for aborted, declined or unobserved recovery. Preserve reason and evidence references. Keep full commands, secrets and raw console text out of shareable metadata.
  - **Verify** — `make test-evaluation` with interrupted run, duplicate ID, invalid chronology, omitted first choice and redacted output. Never assign zero TTR to an unfinished run.
  - **Write up** — Examples of completed and incomplete records.
  - [Specific instructions for EV03](AGENT-TASKS-SPECIFIC-2026-12-19.md#ev03)

<a id="ev04"></a>

- [x] **EV04 · Distinguish run count from two-fault acceptance** · P0 · After [EV02](#ev02), [EV03](#ev03)
  - **Implement** — In `evaluation/score.py` keep generic counters. Add a separate review summary for distinct fault classes, per-case first-test coverage, unmatched catalog entries, evidence references and outstanding human review. Do not self-certify Live from JSON.
  - **Verify** — `make test-evaluation` with two hung cases, one hung plus one replay, two distinct hardware fixtures, missing suggestion and unknown catalog. Check rates and coverage denominators separately.
  - **Write up** — JSON table and what remains for the human reviewer.
  - [Specific instructions for EV04](AGENT-TASKS-SPECIFIC-2026-12-19.md#ev04)

<a id="ev05"></a>

- [x] **EV05 · Rehearse the boot-failure path against realistic observations** · P1 · After [AG04](#ag04)
  - **Implement** — Use `evaluation/replay_boot.py` and `tests/test_evaluation.py`. Feed no-device, unrelated banner, blank, stale, healthy recovery and false-positive kernel-only traces to actual triage. Keep all sample records tagged replay.
  - **Verify** — `python3 evaluation/replay_boot.py` and `make test-evaluation test-triage`. Baseline is one replay, 90 synthetic seconds, `read_bmc_events` first and zero hardware runs. Negative traces must not score a recovery prematurely.
  - **Write up** — Per-trace result and difference from an injected run.
  - [Specific instructions for EV05](AGENT-TASKS-SPECIFIC-2026-12-19.md#ev05)

<a id="ev06"></a>

- [x] **EV06 · Report the wider original evaluation** · P2 · After [EV04](#ev04), [BOOT05](#boot05)
  - **Implement** — Add an offline report beside `evaluation/score.py` for operator first choice, agent first choice, verified resolution, assisted/unassisted outcome and TTR by phase. Include boot-mode/link figures when present. Keep wider metrics outside the binding M8 check.
  - **Verify** — Test missing operator baseline, intervention, partial timing, zero completed cases and mixed replay. Show fractions and missing counts. Avoid claiming a speedup without a matched comparison.
  - **Write up** — Report with separate cohorts and raw evidence references.
  - **Offline result · 2026-12-20** — [Issue #243](https://github.com/ShadoHax/ie421fa26/issues/243) at `9ff8aa7` adds `wider_evaluation` to scorer output. Hardware and replay cohorts stay separate; operator/agent first-choice correctness, verified-resolution counts, missing counts, phase medians in seconds, evidence references, boot-mode and link figures are reported. Comparisons join only exactly one operator and one agent row sharing scenario key, environment and outcome criterion; missing baselines, duplicate matches and metadata gaps remain explicit. Zero pairs yield `unavailable_no_matched_pairs` and no speedup field. `make test-evaluation` passed 41 tests. No live evaluation evidence or M8 acceptance is claimed.
  - **Repair result · 2027-01-01** — [Issue #243](https://github.com/ShadoHax/ie421fa26/issues/243) / PR #93 preserves validated metadata on incomplete records, exposes unclassified incomplete attempts separately, counts incomplete and intervention attempts in wider cohort denominators and outcome counts, and keeps incomplete attempts out of recovery-time or matched timing comparisons. `test_evaluation` passed offline; no live evaluation evidence or M8 acceptance is claimed.
  - [Specific instructions for EV06](AGENT-TASKS-SPECIFIC-2026-12-19.md#ev06)

<a id="del"></a>

## DEL · Optional delegation beyond supervised workflows

*Acceptance route · Owner opt-in only, R14*

<a id="del01"></a>

- [x] **DEL01 · Turn the delegation preview into a pure policy evaluator** · P2 · After [AG06](#ag06)
  - **Implement** — Follow [the delegation proposal](05-agentic-maintenance/AGENT-DELEGATION.md). Add an isolated module beside `agent.py` with explicit owner, target identity, revision, trigger, expiry, typed task, data consent, pauses and limits. Existing role, access and MCP caps remain ceilings.
  - **Verify** — Run `node --test ../plans/05-agentic-maintenance/autonomy-preview.test.cjs` plus new Python decision-table tests. Missing grant, untrusted evidence, policy drift and provider disabled must not produce a write.
  - **Write up** — Policy examples and parity differences. Defaults grant nothing.
  - [Specific instructions for DEL01](AGENT-TASKS-SPECIFIC-2026-12-19.md#del01)

<a id="del02"></a>

- [x] **DEL02 · Persist and preview a grant with no device calls** · P2 · After [DEL01](#del01)
  - **2026-12-20** [DEL02 #232](https://github.com/ShadoHax/ie421fa26/issues/232) · Offline on `codex/232-grant-preview`. Owner grants persist with revision checks, diagnostic previews and takeover pause. Scheduling and execution remain out of scope.
  - **Implement** — Add a versioned store and preview handler in `services/kvm-hub/` separate from chat configuration. Require current admin role for widening and revision checks on replacement. Expose denial reasons in `web/hub.js` with owner-visible pause.
  - **Verify** — `make test-hub-gateway test-frontend`. Test stale saves, expiry, manual takeover, target rename and background chat with broad permissions. Use a spy that fails on any device call.
  - **Write up** — Preview payload, actor restrictions and revocation semantics.
  - [Specific instructions for DEL02](AGENT-TASKS-SPECIFIC-2026-12-19.md#del02)

<a id="del03"></a>

- [x] **DEL03 · Schedule diagnostics only** · P3 · After [DEL02](#del02)
  - **2026-12-20** [DEL03 #250](https://github.com/ShadoHax/ie421fa26/issues/250) · Offline on `codex/250-diagnostic-queue`. The offline sensor queue deduplicates alerts and local slots across restart with durable budgets. Live scheduling still requires R14. [Module](../group_07_project-main/services/kvm-hub/delegation_queue.py) · [Tests](../group_07_project-main/tests/test_delegation_queue.py) · [Offline contract](../group_07_project-main/docs/DELEGATION.md)
  - **Implement** — Use a deterministic queue in a new hub module. Deduplicate a trigger per target, store UTC execution windows with an explicit display timezone, and enforce turn, call, time and spending budgets across resume. Start with one read-only diagnostic.
  - **Verify** — Test repeated/missing local hour, restart, duplicate alert, missed window, scope loss and pause. Assert no control calls, no repeated charge and no export without consent.
  - **Write up** — Schedule ledger and skip reasons.
  - [Specific instructions for DEL03](AGENT-TASKS-SPECIFIC-2026-12-19.md#del03)

<a id="del04"></a>

- [x] **DEL04 · Model exclusive reservations and crash recovery** · P3 · After [DEL03](#del03)
  - **2026-12-20** [DEL04 #251](https://github.com/ShadoHax/ie421fa26/issues/251) · Offline on `codex/251-reservation-recovery`. A simulated identify step shares target locks with manual operations and reconciles uncertain outcomes by reading only. R14 and separate action approvals remain open. [Module](../group_07_project-main/services/kvm-hub/delegation_reservations.py) · [Tests](../group_07_project-main/tests/test_delegation_reservations.py) · [Offline contract](../group_07_project-main/docs/DELEGATION.md)
  - **Implement** — Prototype transactional step IDs, target leases, budget reservations and audit intent with a fake executor. Include manual operation contention, cancellation and restart after dispatch. Limit examples to a timed identify LED and separately reviewed planned-start design.
  - **Verify** — Test competing run, audit unavailable, lost reply, stale shutdown record, takeover and actor demotion. Unknown outcome triggers reconciliation reads only. Keep production dispatch disconnected.
  - **Write up** — Concurrency trace and separate owner gates for each future action.
  - [Specific instructions for DEL04](AGENT-TASKS-SPECIFIC-2026-12-19.md#del04)

<a id="par"></a>

## PAR · Supermicro parity · read models and per-server UI

*Acceptance route · #18, R05, R14*

<a id="par01"></a>

- [x] **PAR01 · Reconcile the #18 inventory with integrated code** · P1 · No preceding task
  - **Implement** — Update the [parity matrix](IPMI-CONSOLE-PARITY-2026-12-18.md) in a dated addendum. Check existing tool specs, web routes, SOL, UID, fan mode, boot device and LAN/users against main. Record generation, driver, read/write, UI, test and live evidence separately.
  - **Verify** — Compare `services/kvm-mcp/server.py` with `web/servers.js` and the route table. One matrix row per capability, no duplicate implementation for #6/#7, no inferred writes from a read.
  - **Write up** — Delta table and smallest unclaimed follow-up.
  - **Result · 2026-12-19** — [Issue #82](https://github.com/ShadoHax/ie421fa26/issues/82) appends the [2026-12-19 UTC Reconciliation Addendum](IPMI-CONSOLE-PARITY-2026-12-18.md#reconciliation-2026-12-19) against `e577e17`, reconciling `#6`, `#7`/`CON05`, `CON01`, `f0fdd43`, `bios.py`, `routine.js`, and the 197-row `role_route_matrix.json`. Flags reads with no panel (`get_boot_device`, `get_bmc_users`, `get_bmc_network`) and panels with no target proof (`#serial-panel`; partial/absent proof on `#inventory-bmc`, `powerControls`, `#fan-control`, `#vmedia-boot`). Docs only (`38/38` links ok, `make test-repo` 8/8 OK). Next unclaimed `#18` slice: [PAR02](#par02).
  - [Specific instructions for PAR01](AGENT-TASKS-SPECIFIC-2026-12-19.md#par01)

<a id="par02"></a>

- [x] **PAR02 · Define the shared read adapter** · P1 · After [PAR01](#par01)
  - **Implement** — Under `services/kvm-mcp/` add a typed result for supported, unsupported, partial, denied and unavailable with provenance, sample time and an allowlisted field set. Add scrubbed X9, X10 and unsupported fixtures. Keep generic request forwarding out of the interface.
  - **Verify** — Use a fake driver with valid, missing, empty, malformed, extra-sensitive and timed-out responses. Verify allowlisted fields only and no request on denied access.
  - **Write up** — Fixture contract for PAR03–PAR10 and example refusal.
  - **Result · 2026-12-19** — [Issue #118](https://github.com/ShadoHax/ie421fa26/issues/118) implements the shared typed read boundary in `services/kvm-mcp/read_adapter.py`: stable result keys, provenance/sample time, recursive allowlisting, sentinel-safe bounded errors, pre-driver policy/capability refusals, and distinct timeout/transport/malformed/missing outcomes. Scrubbed X9/X10/unsupported fixtures and `docs/BMC-READ-ADAPTER.md` define the PAR03–PAR10 contract. Offline `ReadAdapterTest` (12/12) and `make test-bmc-mcp` (194/194) passed.
  - [Specific instructions for PAR02](AGENT-TASKS-SPECIFIC-2026-12-19.md#par02)

<a id="par03"></a>

- [x] **PAR03 · Complete network inventory reads** · P1 · After [PAR02](#par02)
  - **Implement** — Extend `services/kvm-mcp/ipmi.py` or a focused adapter for hostname, address source, both IP families, DNS, VLAN, LAN mode, link and management ports where the fixture supports them. Preserve existing fields. Omit SNMP communities.
  - **Verify** — Test dual stack, omitted gateway, unknown LAN mode, invalid port, truncated replies and secret-shaped fields. Missing must remain unknown.
  - **Write up** — Per-generation availability list and migration notes.
  - **Result · 2026-12-20** — [Issue #133](https://github.com/ShadoHax/ie421fa26/issues/133) adds `parse_lan6_config` and the focused `network_inventory` adapter: hostname, address source, IPv4/IPv6, DNS, VLAN including numeric zero, LAN mode, link state and RMCP port are merged from standard IPMI and read-only ATEN fixtures without copying SNMP communities or credential-shaped data. Offline `ParserTest` passed 10/10 and `make test-bmc-mcp` 199/199. No network write, deployment or live status is claimed.
  - [Specific instructions for PAR03](AGENT-TASKS-SPECIFIC-2026-12-19.md#par03)

<a id="par04"></a>

- [x] **PAR04 · Normalize BMC clock and event destinations** · P1 · After [PAR02](#par02)
  - **Implement** — Add focused read models for time, timezone, NTP and syslog in a new MCP module. Preserve raw clock provenance, distinguish local time from UTC and keep destination details restricted.
  - **Verify** — Test unknown zone, clock skew, disabled NTP, empty destinations, multiple destinations and inconsistent firmware flags. Do not change time.
  - **Write up** — Parsed examples and impact on event correlation.
  - **Result · 2026-12-20** — [Issue #137](https://github.com/ShadoHax/ie421fa26/issues/137) adds `clock_inventory.py` and a PAR02 `clock_event_destinations` read. Redfish Manager clock/NTP inventory preserves local time, explicit offsets, UTC qualification and skew; syslog/NTP endpoint details are restricted while counts and enablement stay visible. Fixtures cover unknown/conflicting zones, skew, disabled NTP, empty/multiple destinations, inconsistent flags, redaction, policy denial, capability absence and missing clock data. `make test-bmc-mcp` passed 202/202. See [BMC-CLOCK-INVENTORY.md](../group_07_project-main/docs/BMC-CLOCK-INVENTORY.md); no clock/destination write, deployment or live status is claimed.
  - [Specific instructions for PAR04](AGENT-TASKS-SPECIFIC-2026-12-19.md#par04)

<a id="par05"></a>

- [x] **PAR05 · Model BMC-native alerts and PEF** · P1 · After [PAR02](#par02)
  - **Implement** — Add a separate alert inventory module for destination slots, event filters, policies and action types. Include SMTP state without credentials. Label this source separately from hub notifications.
  - **Verify** — Test empty slots, unknown severity bits, duplicate index, disabled policy, destructive action metadata and redacted SMTP fields. No test message is sent.
  - **Write up** — Alert-to-policy references and ambiguous fields.
  - **Result · 2026-12-19** — [Issue #139](https://github.com/ShadoHax/ie421fa26/issues/139) implements `services/kvm-mcp/alert_inventory.py`: read-only LAN-alert destination, PEF policy/filter, action, ATEN alert-slot and SMTP-state inventory with reference resolution, duplicate/partial marking, inert destructive-action metadata, credential/community redaction and PAR02 adapter bounding. ATEN reads use only `CONFIG_INFO.XML`/`ALERT_INFO.XML`; no test alert or configuration endpoint is called. `docs/BMC-ALERT-INVENTORY.md` records reference semantics and ambiguous fields. Offline validation: focused PAR05 tests 8/8, `test_monitor.FleetAlertTest` 5/5, `make test-bmc-mcp` 202/202, and `make test-repo` 8/8.
  - [Specific instructions for PAR05](AGENT-TASKS-SPECIFIC-2026-12-19.md#par05)

<a id="par06"></a>

- [x] **PAR06 · Inspect service availability and session policy** · P1 · After [PAR02](#par02)
  - **Implement** — Add read models for HTTP/HTTPS, SSH, iKVM, remote storage, WSMAN, SNMP, web timeout, mouse mode and attach mode. Keep each field independent. Do not add input actions.
  - **Verify** — Fixture tests for disabled service with retained port, unknown enum, absent session page and inconsistent attach state. Ensure no connection secrets reach the UI.
  - **Write up** — Firmware availability and unsupported controls.
  - **Result · 2026-12-20** — [Issue #141](https://github.com/ShadoHax/ie421fa26/issues/141) adds `service_inventory.py` and a PAR02 `service_session_policy` read. HTTP/HTTPS/SSH/iKVM/remote-storage/WSMAN/SNMP keep independent present/enabled/port triples; disabled services retain their port and absent pages erase nothing. Web-session timeout carries its source; mouse/attach modes are observational only and unknown enums grant no input, attach or viewer permission. SNMP communities and unreviewed fields never pass the allowlist. Fixtures cover the disabled-with-port, absent-page, unknown-enum and secret-redaction cases plus policy denial and capability absence. See [BMC-SERVICE-INVENTORY.md](../group_07_project-main/docs/BMC-SERVICE-INVENTORY.md); no write, deployment or Live status is claimed.
  - [Specific instructions for PAR06](AGENT-TASKS-SPECIFIC-2026-12-19.md#par06)

<a id="par07"></a>

- [x] **PAR07 · Inspect certificate metadata** · P1 · After [PAR02](#par02)
  - **Implement** — Use an established certificate parser in a dedicated MCP read adapter. Return public identity summary, validity window and status only. Preserve an explicit unknown clock or unsupported format state. No private material in fixtures.
  - **Verify** — Check current, expired, not yet valid, malformed and unavailable samples with a fixed clock. Audit contains only the necessary summary.
  - **Write up** — Displayed expiry semantics and future rotation prerequisite.
  - **Result · 2026-12-19** — [Issue #129](https://github.com/ShadoHax/ie421fa26/issues/129) adds a metadata-only X.509 adapter in `services/kvm-mcp/certificate_metadata.py`: public identity/SAN/serial/fingerprint plus UTC validity bounds and explicit `current`/`not_yet_valid`/`expired`/`unknown_time` state. PEM and DER parse through `cryptography`; missing parser is `unsupported`/`capability_absent`, non-certificate or private-key input is `unsupported_format`, malformed/unavailable input stays bounded, and encoded/private material is not retained. Offline `CertificateMetadataTest` passed 9/9, `test_bmc_fallbacks` 54/54, `make test-bmc-mcp` 203/203, and `make test-install-scripts` 43/43. No BMC retrieval route, deployment or live claim.
  - [Specific instructions for PAR07](AGENT-TASKS-SPECIFIC-2026-12-19.md#par07)

<a id="par08"></a>

- [x] **PAR08 · Read external identity and access policy safely** · P2 · After [PAR02](#par02)
  - **Implement** — Create a redacted model for LDAP, AD, RADIUS, IP access rules, SNMP and dynamic DNS enablement. Represent configured sources and rule ordering, never bind credentials, shared secrets or full private records.
  - **Verify** — Verify admin-only access, unknown provider, disabled settings, ordered allow/deny rules and redaction on exception. Fixture inventory only.
  - **Write up** — Non-secret fields and settings requiring separate owner review.
  - [Specific instructions for PAR08](AGENT-TASKS-SPECIFIC-2026-12-19.md#par08)
  - **Result · 2026-12-19** — [Issue #155](https://github.com/ShadoHax/ie421fa26/issues/155): `services/kvm-mcp/identity_policy.py` models external providers (type/enablement/server count only), ordered IP access rules and SNMP/dynamic-DNS enablement through the PAR02 boundary. Unknown providers surface `understood: false` and are never read as disabled; secrets at any depth never reach the model. Offline `test_bmc_fallbacks` + `ReadAdapterTest` passed; fixture-only evidence.

<a id="par09"></a>

- [x] **PAR09 · Fill system, sensor, storage and power detail** · P2 · After [PAR02](#par02)
  - **Implement** — Add small independent parsers under `services/kvm-mcp/` for thresholds, PMBus/power consumption, storage/RAID and POST codes. Start with one missing domain per claim. Preserve original unit, source, history and unsupported state.
  - **Verify** — Compare fixtures with a missing controller, valid zero, inactive drive, missing threshold and out-of-order POST sequence. Keep BMC storage separate from hub SMART.
  - **Write up** — One result table per implemented domain.
  - **Result · 2026-12-20 (thresholds slice)** — [Issue #144](https://github.com/ShadoHax/ie421fa26/issues/144) adds `threshold_inventory.py` and the PAR02 `sensor_thresholds` read. Each threshold preserves sensor identifier, kind, unit, source and firmware timestamp; zero stays numeric while missing stays absent, and the measured value never replaces the threshold. Fixtures cover zero-vs-missing, the newer Sensors collection, legacy Thermal/Power and a sensorless board reporting unsupported. Storage/RAID, PMBus power and POST sequences split into [PAR16](#par16), [PAR17](#par17) and [PAR18](#par18). See [BMC-THRESHOLD-INVENTORY.md](../group_07_project-main/docs/BMC-THRESHOLD-INVENTORY.md); no write, deployment or Live status is claimed.
  - [Specific instructions for PAR09](AGENT-TASKS-SPECIFIC-2026-12-19.md#par09)

<a id="par10"></a>

- [x] **PAR10 · Expose supported reads through a narrow gateway** · P1 · After [PAR02](#par02)
  - **Implement** — Register the PAR02 adapters incrementally in `services/kvm-mcp/server.py` and `services/kvm-hub/hub.py`. Start with existing `get_boot_device`, `get_bmc_users` and `get_bmc_network`. Require named, endpoint-bound, role-appropriate reads. Give user and network details a deliberate role policy.
  - **Verify** — `make test-bmc-mcp test-hub-gateway`. Test missing target, role downgrade, stale endpoint, unsupported driver and read-only access. Confirm no arbitrary tool name, URL or unfiltered driver payload crosses the browser boundary.
  - **Write up** — Exact API, permissions and extension recipe for each subsequent adapter.
  - [Specific instructions for PAR10](AGENT-TASKS-SPECIFIC-2026-12-19.md#par10)

<a id="par11"></a>

- [x] **PAR11 · Build the server information section** · P1 · After [PAR10](#par10)
  - **Implement** — Add an isolated panel module beside `web/servers.js` and one mount point in `web/servers.html`. Display available system, management, users, boot and fan data without exposing credentials. Include source, age, refresh and partial-error states.
  - **Verify** — `make test-frontend` with rapid selection, revoked admin, unsupported field, slow user list and old server reply after switch. Check narrow screen and keyboard navigation.
  - **Write up** — Panel states and list of further adapters to register.
  - [Specific instructions for PAR11](AGENT-TASKS-SPECIFIC-2026-12-19.md#par11)

<a id="par12"></a>

- [x] **PAR12 · Expose controlled boot-device editing** · P1 · After [PAR11](#par11), [MED01](#med01)
  - **Implement** — Use canonical `get_boot_device` and `set_boot_device` through an explicitly authorized target route and new boot panel. Separate one-time and persistent, legacy and EFI, clear and set. Require current-state review and readback. Never implicitly restart.
  - **Verify** — Test consumed/invalid override, unsupported device, stale/current comparison, boot lock contention and denied change. No power call permitted. Run gateway and frontend suites.
  - **Write up** — Original choice, applied response, independent readback and unknown handling.
  - [Specific instructions for PAR12](AGENT-TASKS-SPECIFIC-2026-12-19.md#par12)

<a id="par13"></a>

- [x] **PAR13 · Expose bounded chassis identification** · P1 · After [PAR11](#par11)
  - **Implement** — Wrap `identify_led` in a separate named server route. Limit the initial UI to a timed identify request with exact target and access confirmation. Disable on unsupported drivers and do not offer forced continuous mode.
  - **Verify** — Test read-only denial, double-click, moved focus, invalid duration and honest command acknowledgement. Verify one audited fake call and a distinct physical confirmation field.
  - **Write up** — Permissions and operator confirmation flow.
  - [Specific instructions for PAR13](AGENT-TASKS-SPECIFIC-2026-12-19.md#par13)

<a id="par14"></a>

- [x] **PAR14 · Offer per-target fan visibility and guarded mode controls** · P1 · After [PAR11](#par11), [FAN02](#fan02)
  - **Implement** — Integrate `get_fan_status` in the selected server view. Label readback versus last requested. Gate proposed mode/duty actions on supported driver, ownership, thermal evidence and operator policy. Avoid a competing writer when the controller owns a zone.
  - **Verify** — Test refused X9 writes, unknown duties, X10 matching/mismatched sidecar, stale sensors and actor loss with fakes. Do not lower real duties.
  - **Write up** — Read/write eligibility matrix and reasons controls are blocked.
  - [Specific instructions for PAR14](AGENT-TASKS-SPECIFIC-2026-12-19.md#par14)

<a id="par15"></a>

- [x] **PAR15 · Complete event review and save** · P2 · After [PAR11](#par11), [OPS03](#ops03)
  - **2026-12-20** [PAR15 #239](https://github.com/ShadoHax/ie421fa26/issues/239) · Offline on `codex/239-event-review`. Recent event review now filters and exports redacted pages separately from archive approval. Firmware acknowledgement writes remain unavailable.
  - **Implement** — Extend event UI with bounded pagination/filtering, redacted export, and acknowledgement state only for supported firmware. Link to existing archived clear approval. Never conflate hide, acknowledge and erase.
  - **Verify** — Test duplicated pages, late entries, malformed times, unsupported acknowledgement and stale clear proposal. Verify filtering never mutates the underlying log.
  - **Write up** — Timeline and exported-field whitelist.
  - [Specific instructions for PAR15](AGENT-TASKS-SPECIFIC-2026-12-19.md#par15)

<a id="par16"></a>

- [x] **PAR16 · Model BMC storage and RAID inventory** · P2 · After [PAR02](#par02)
  - **Implement** — Add a small independent parser under `services/kvm-mcp/` for storage controllers, RAID volumes and drives. Distinguish a missing controller from an empty inventory and an inactive drive from an absent one. Keep BMC storage separate from hub SMART; never join them by label.
  - **Verify** — Fixtures with a missing controller, valid zero capacity, inactive drive and empty volume list. Preserve original unit, source and unsupported state.
  - **Write up** — Result table for the storage domain.
  - **Result · 2026-12-20** — [Issue #146](https://github.com/ShadoHax/ie421fa26/issues/146) adds `storage_inventory.py` and the PAR02 `storage_inventory` read. Controllers, volumes and drives are independent families preserving firmware identity, original units and source paths. Zero capacity stays numeric zero while unknown stays null; an inactive drive keeps its record with `active: false`; a missing storage surface is unsupported rather than an empty inventory, while an empty collection is honestly empty. BMC storage is never joined to hub SMART. See [BMC-STORAGE-INVENTORY.md](../group_07_project-main/docs/BMC-STORAGE-INVENTORY.md); no write, deployment or Live status is claimed.
  - [Specific instructions for PAR16](AGENT-TASKS-SPECIFIC-2026-12-19.md#par16)

<a id="par17"></a>

- [x] **PAR17 · Model PMBus and power-consumption detail** · P2 · After [PAR02](#par02)
  - **Implement** — Add a small independent parser under `services/kvm-mcp/` for power-supply input/output rails, PMBus readings and consumption history. Preserve original unit, source, history and unsupported state.
  - **Verify** — Fixtures with a missing rail, valid zero reading and inactive supply. Do not merge with the existing flat power sensors.
  - **Write up** — Result table for the power domain.
  - **Result · 2026-12-20** — [Issue #150](https://github.com/ShadoHax/ie421fa26/issues/150) adds `power_inventory.py` and the PAR02 `power_inventory` read. Supplies and consumption are independent families: published zero watts/volts stay numeric zero while unpublished values stay null with explicit `_known` flags; inactive supplies keep records with `active: false`; firmware aggregate history keeps its interval; a powerless board is unsupported rather than empty. Serials never pass the allowlist. See [BMC-POWER-INVENTORY.md](../group_07_project-main/docs/BMC-POWER-INVENTORY.md); no write, deployment or Live status is claimed.
  - [Specific instructions for PAR17](AGENT-TASKS-SPECIFIC-2026-12-19.md#par17)

<a id="par18"></a>

- [x] **PAR18 · Model POST code sequences** · P2 · After [PAR02](#par02)
  - **Implement** — Add a small independent parser under `services/kvm-mcp/` for BIOS POST codes preserving sequence order and original timestamps. Repeated codes with different sequence numbers stay distinct.
  - **Verify** — Fixtures with out-of-order sequence numbers, repeated codes and an absent POST source. Never reorder or deduplicate by code value.
  - **Write up** — Result table for the POST domain.
  - [Specific instructions for PAR18](AGENT-TASKS-SPECIFIC-2026-12-19.md#par18)
  - **Result · 2026-12-19** — [Issue #160](https://github.com/ShadoHax/ie421fa26/issues/160): `services/kvm-mcp/post_codes.py` preserves published entry order and original timestamps; repeated codes stay distinct, out-of-order sequences are reported as published, absent POST surface is unsupported. Offline `test_bmc_fallbacks` + `ReadAdapterTest` passed; fixture-only evidence.

<a id="par19"></a>

- [x] **PAR19 · Model Dynamic DNS inventory** · P2 · After [PAR02](#par02)
  - **Implement** — Add a small independent parser under `services/kvm-mcp/` for the read-only ATEN `DDNS_INFO` form and Supermicro OEM `x10cfg ddns list` output. Preserve per-field provenance, valid reported zero values and null-not-guessed missing data; report cross-source conflicts instead of arbitrating them. Never copy TSIG key material.
  - **Verify** — Fixtures with matching and conflicting sources, disabled/empty values, malformed or truncated responses, sentinel redaction, policy denial and capability absence. No write, key upload, gateway registration, UI or live action.
  - **Write up** — Surface availability and integration boundary.
  - [Specific instructions for PAR19](AGENT-TASKS-SPECIFIC-2026-12-19.md#par19)
  - **Result · 2026-12-23** — [Issue #300](https://github.com/ShadoHax/ie421fa26/issues/300) adds `services/kvm-mcp/ddns_inventory.py`, synthetic ATEN/OEM/read-adapter fixtures and [BMC-DDNS-INVENTORY.md](../group_07_project-main/docs/BMC-DDNS-INVENTORY.md). Focused `test_ddns_inventory` passed 12/12 and `make test-bmc-mcp` passed 294/294. Offline fixture evidence only; no integrated driver read, gateway, UI, write, deployment or Live status is claimed.

<a id="adm"></a>

## ADM · Supermicro parity · proposed administration and maintenance

*Acceptance route · #18, owner design decision before writes*

<a id="adm01"></a>

- [x] **ADM01 · Define a common change-review contract** · P2 · After [PAR10](#par10), [AG06](#ag06)
  - **Implement** — Draft typed per-operation schemas in `../plans/API-CATALOG.md` with before/after, target identity, actor, capability, upstream revision, expiry, exact confirmation, audit and explicit recovery path. Add offline validators in a new hub module. No universal passthrough.
  - **Verify** — Reject unspecified arguments, stale state, missing recovery, wrong principal, expired/replayed approval and ambiguous timeout. Do not dispatch on any failed check.
  - **Write up** — Review envelope, decision matrix and candidate driver boundaries.
  - **Offline result · 2027-01-01** — [Issue #233](https://github.com/ShadoHax/ie421fa26/issues/233) / PR uiuc-ie421-hft-tech-fall-2026/group_07#28 adds `services/kvm-hub/change_review.py` and `tests/test_change_review.py`. Typed per-operation envelopes bind before/after state, target identity, actor capability, upstream revision, expiry and an explicit recovery path; confirmations bind the exact envelope digest, so post-review edits, actor switches, expiry, replay and ambiguous timeouts all fail validation, and the module supplies no execution transport. 26 focused tests pass in the merged tree (`test_change_review`); no dispatch path exists. Offline fixtures only; no live BMC write or hardware verification is claimed.
  - [Specific instructions for ADM01](AGENT-TASKS-SPECIFIC-2026-12-19.md#adm01)

<a id="adm02"></a>

- [x] **ADM02 · Plan BMC account lifecycle changes** · P2 · After [ADM01](#adm01), [PAR08](#par08)
  - **Implement** — Model create, privilege change, disable and delete separately under `services/kvm-mcp/`. Reconcile generation-specific privilege names and protected slots. Require verified alternate access, protect the last admin and keep values outside audit and history.
  - **Verify** — Use fictional accounts. Test duplicate, reserved slot, self-lockout, temporary account disable, failed readback and partial rollback. No real account changes.
  - **Write up** — Lifecycle state table and missing firmware support.
  - **Offline result · 2027-01-01** — [Issue #278](https://github.com/ShadoHax/ie421fa26/issues/278) / PR uiuc-ie421-hft-tech-fall-2026/group_07#38 adds `services/kvm-mcp/account_lifecycle.py` and `tests/test_account_lifecycle.py`. Create, privilege change, enable, disable and delete are separate typed transitions over fictional slots; access-losing transitions require a verified alternate path and can never remove the last enabled administrator, a protected slot or the actor’s own last path, and a disagreeing readback leaves the model unresolved and refusing further account removal. 20 focused tests pass in the merged tree (`test_account_lifecycle`). Offline fixtures only; no real account change or hardware verification is claimed.
  - [Specific instructions for ADM02](AGENT-TASKS-SPECIFIC-2026-12-19.md#adm02)

<a id="adm03"></a>

- [x] **ADM03 · Plan address and interface changes** · P2 · After [ADM01](#adm01), [PAR03](#par03)
  - **Implement** — Build a dry-run diff for static/DHCP, VLAN, DNS, hostname, IPv6 and interface mode. One operation type per follow-up. Require recovery contact, alternative path and pre-change backup. No live routing changes.
  - **Verify** — Simulate lost access after commit, unchanged reachability, unavailable rollback and an unexpected peer at the new endpoint. Stop rather than retry on uncertain identity.
  - **Write up** — Recovery worksheet and allowed transitions.
  - **Offline result · 2027-01-01** — [Issue #281](https://github.com/ShadoHax/ie421fa26/issues/281) / PR uiuc-ie421-hft-tech-fall-2026/group_07#101 adds `services/kvm-mcp/network_change_plan.py` and `tests/test_network_change_plan.py`. One dry-run diff at a time models address source, VLAN, DNS, hostname, IPv6 and interface mode with a required recovery route and bounded observation window; after a simulated commit the readback separates no_endpoint, wrong_board and settings_diverged, and neither retry nor rollback may act while endpoint identity is unconfirmed. 12 focused tests pass in the merged tree (`test_network_change_plan`). Offline fixtures only; no live routing change or hardware verification is claimed.
  - [Specific instructions for ADM03](AGENT-TASKS-SPECIFIC-2026-12-19.md#adm03)

<a id="adm04"></a>

- [x] **ADM04 · Model certificate replacement** · P2 · After [ADM01](#adm01), [PAR07](#par07)
  - **Implement** — Separate certificate/key validation from activation. Use maintained libraries and in-memory test fixtures, check intended identity, expiration, operator recovery and post-restart readback. Exclude secret values from logs and model context.
  - **Verify** — Reject mismatched material, invalid validity, stale device and interrupted activation. Require explicit independent verification before recording success.
  - **Write up** — Rotation states and recovery owner.
  - **Offline result · 2027-01-01** — [Issue #370](https://github.com/ShadoHax/ie421fa26/issues/370) / PR #90 adds `services/kvm-hub/cert_replacement.py`, `tests/test_cert_replacement.py` and `docs/ADM04-CERTIFICATE-REPLACEMENT.md`. The offline model validates pair, identity and validity window, separates reviewed activation intent and approval, treats interruption as unverified, and requires independent post-restart identity readback before success; serialized reports reject secret or raw key material. `make test-adm-plans` passed 62/62 across the ADM04/05/07-12 offline models. Offline fixtures only; no live BMC write, dispatch, reset, update or hardware verification is claimed.
  - [Specific instructions for ADM04](AGENT-TASKS-SPECIFIC-2026-12-19.md#adm04)

<a id="adm05"></a>

- [x] **ADM05 · Model alert destination and PEF edits** · P2 · After [ADM01](#adm01), [PAR05](#par05)
  - **Implement** — Build a preview for adding, changing or deleting one destination, followed by a separate filter/policy preview. Use the exact generation-specific enum model and keep actions that change power disabled.
  - **Verify** — Test dangling policy references, unknown flags, duplicate index, disabled destinations and rejected disruptive action. No external messages from fixtures.
  - **Write up** — Action matrix distinguishing hub delivery and BMC alert tests.
  - **Offline result · 2027-01-01** — [Issue #371](https://github.com/ShadoHax/ie421fa26/issues/371) / PR #95 adds `alert_pef_plan.py` and `docs/ADM05-ALERT-PEF-PLAN.md`. Destination, filter and policy previews are separate, referenced or disabled destinations block removal/use, unknown flags and power-changing actions stay denied, approval is digest-bound, and fixture sender spies remain idle. `make test-adm-plans` passed 62/62 across the ADM04/05/07-12 offline models. Offline fixtures only; no live BMC write, dispatch, reset, update or hardware verification is claimed.
  - [Specific instructions for ADM05](AGENT-TASKS-SPECIFIC-2026-12-19.md#adm05)

<a id="adm06"></a>

- [x] **ADM06 · Model time, logging and session changes** · P2 · After [ADM01](#adm01), [PAR04](#par04), [PAR06](#par06)
  - **Implement** — Use one small adapter per claim for time/NTP, SMTP/syslog, mouse mode, attach mode or web timeout. Validate against the PAR read model. Require a fresh diff and explicit warning for session disruption.
  - **Verify** — Fake clock jump, expired session, remote console in use, unavailable service and partial update. Confirm no silent retry, session takeover or unintended eject.
  - **Write up** — One field group per patch and its readback test.
  - **Offline progress · 2027-01-01** — [Issue #372](https://github.com/ShadoHax/ie421fa26/issues/372): first slice adds `services/kvm-mcp/session_change_plan.py` and `tests/test_session_change_plan.py` (14 tests pass in WSL). The web-timeout preview enforces fresh inventory, review expiry and backward-clock renewal, surfaces interrupted and uncertain-age sessions, requires explicit disruption acknowledgement, and its commit readback never licenses silent retry. The time/NTP adapter followed in the same branch: `services/kvm-mcp/time_change_plan.py` and `tests/test_time_change_plan.py` (21 tests pass in WSL) — manual time under NTP refuses without acknowledgement, backward and large clock jumps surface audit-ordering and session-expiry warnings, and disabling NTP warns that the clock is left free-running. The mouse/attach adapter followed in the same branch: `services/kvm-mcp/console_mode_change_plan.py` and `tests/test_console_mode_change_plan.py` (22 tests pass in WSL) — `unknown` is never a valid target, a mouse-mode switch with an active console requires disruption acknowledgement, a move to `detach` with active sessions requires explicit eject acknowledgement, and uncertain session state is itself blocking. The alerting adapter completed the set in the same branch: `services/kvm-mcp/alerting_change_plan.py` and `tests/test_alerting_change_plan.py` (23 tests pass in WSL) — an unavailable or unverified service refuses, removals must name inventoried destinations, stripping a channel of every destination requires explicit silence acknowledgement, and a partial application is diverged, never applied. With all five field groups modeled (web timeout, time/NTP, mouse mode, attach mode, SMTP/syslog) and the verify matrix covered by fixtures, the card's offline deliverable is complete and the card is checked from the merge of uiuc-ie421-hft-tech-fall-2026/group_07#112; live readback against a real BMC remains a separate acceptance gate.
  - [Specific instructions for ADM06](AGENT-TASKS-SPECIFIC-2026-12-19.md#adm06)

<a id="adm07"></a>

- [x] **ADM07 · Keep sensitive service policy changes isolated** · P3 · After [ADM01](#adm01), [PAR08](#par08)
  - **Implement** — Prepare independent disabled plans for directory providers, access lists, ports, dynamic DNS, SNMP, KCS, SSDP and vendor authentication policy. One capability per claim. Preserve local recovery, existing authentication and transport protections. Unknown firmware remains unsupported.
  - **Verify** — Use only fictional policy fixtures. Reject weaker security, loss of final admin path, overlapping rules, unrecognized options and unsupported firmware.
  - **Write up** — Coverage/deferral decision and safe rollback boundary per setting.
  - **Offline result · 2027-01-01** — [Issue #364](https://github.com/ShadoHax/ie421fa26/issues/364) / PR #88 adds `service_policy_plan.py` and `docs/ADM07-SERVICE-POLICY-PLAN.md`. Eight sensitive capabilities produce disabled one-capability plans only; secret fields, weaker transport/security, missing local recovery, overlapping rules, unknown firmware and loss of the final administration path are rejected. `make test-adm-plans` passed 62/62 across the ADM04/05/07-12 offline models. Offline fixtures only; no live BMC write, dispatch, reset, update or hardware verification is claimed.
  - [Specific instructions for ADM07](AGENT-TASKS-SPECIFIC-2026-12-19.md#adm07)

<a id="adm08"></a>

- [x] **ADM08 · Review sensor threshold changes separately** · P2 · After [ADM01](#adm01), [PAR09](#par09)
  - **Implement** — Add an advisory threshold comparison under `services/kvm-hub/`. Keep controller tuning and BMC protection distinct. Require sensor identity, units, reviewed vendor ranges and prior state. Never silently modify a threshold.
  - **Verify** — Simulate wrong units, absent range, thermal alarm, changed fan and out-of-bound values. Ensure recommendations cannot trigger device writes.
  - **Write up** — Advisory table and explicit human-only cases.
  - **Offline result · 2027-01-01** — [Issue #365](https://github.com/ShadoHax/ie421fa26/issues/365) / PR #92 adds `threshold_review.py` and `docs/ADM08-THRESHOLD-REVIEW.md`. The comparison is advisory-only, requires identity/unit/range/prior-state evidence, suppresses advice for alarms, changed fans, incompatible units and missing or out-of-bound data, marks protective cases human-only, and permits no device write. `make test-adm-plans` passed 62/62 across the ADM04/05/07-12 offline models. Offline fixtures only; no live BMC write, dispatch, reset, update or hardware verification is claimed.
  - [Specific instructions for ADM08](AGENT-TASKS-SPECIFIC-2026-12-19.md#adm08)

<a id="adm09"></a>

- [x] **ADM09 · Classify remaining media compatibility gaps** · P3 · After [ADM01](#adm01), [MED03](#med03)
  - **Implement** — Write a generation-specific design covering virtual floppy, USB image upload and client-streamed virtual storage. Compare to the existing network CD and NBD paths. Reject unverified transports. Keep Java runtime and browser credential exposure out of scope.
  - **Verify** — Model capabilities and conflicts with attached disks and concurrent viewers. Validate unsupported UI and no automatic fallback to a different disk.
  - **Write up** — Separate support or defer decisions and interoperability fixtures needed.
  - **Offline result · 2027-01-01** — [Issue #367](https://github.com/ShadoHax/ie421fa26/issues/367) / PR #97 adds `media_compat_plan.py` and `docs/ADM09-MEDIA-COMPATIBILITY.md`. The generation/transport matrix keeps Java and browser-credential mechanisms out of scope, models mounted-media and viewer conflicts, rejects unverified transports, and never remaps a drive or falls back silently. `make test-adm-plans` passed 62/62 across the ADM04/05/07-12 offline models. Offline fixtures only; no live BMC write, dispatch, reset, update or hardware verification is claimed.
  - [Specific instructions for ADM09](AGENT-TASKS-SPECIFIC-2026-12-19.md#adm09)

<a id="adm10"></a>

- [x] **ADM10 · Separate console reset from controller reset** · P2 · After [ADM01](#adm01), [PAR06](#par06)
  - **Implement** — Expose only a simulated maintenance plan in the gateway. Distinguish iKVM reset, existing BMC reset and host reset. Enumerate sessions/media affected and require explicit recovery availability. Never substitute a broader reset.
  - **Verify** — Mock busy console, active remote media, unsupported subsystem reset, unavailable observer, lost acknowledgement and recovery readback. Verify zero automatic fallback.
  - **Write up** — Scope and affected services per reset type.
  - **Offline result · 2027-01-01** — [Issue #366](https://github.com/ShadoHax/ie421fa26/issues/366) / PR #89 adds `reset_scope_plan.py` and `docs/ADM10-RESET-SCOPE-PLAN.md`. Viewer, bridge, controller and host scopes stay distinct with affected sessions/media enumerated; unsupported viewer reset, unavailable observer or recovery blocks the simulated plan, and a lost acknowledgement stays unknown with zero escalation. `make test-adm-plans` passed 62/62 across the ADM04/05/07-12 offline models. Offline fixtures only; no live BMC write, dispatch, reset, update or hardware verification is claimed.
  - [Specific instructions for ADM10](AGENT-TASKS-SPECIFIC-2026-12-19.md#adm10)

<a id="adm11"></a>

- [x] **ADM11 · Scope a troubleshooting bundle and configuration backup** · P2 · After [ADM01](#adm01), [PAR09](#par09)
  - **Implement** — Design separate redacted diagnostic export and private configuration backup. Capture schema/firmware version and check integrity without exposing credentials. Keep event logging enablement, backup, restore and factory defaults as separate actions.
  - **Verify** — Fixture-test partial archives, unsupported schema, mismatched board, missing sensitive-field policy and denied restore. Validate export without applying anything.
  - **Write up** — Export inventory, recovery prerequisites and restore exclusions.
  - **Offline result · 2027-01-01** — [Issue #368](https://github.com/ShadoHax/ie421fa26/issues/368) / PR #91 adds `backup_bundle_plan.py` and `docs/ADM11-BACKUP-BUNDLE-PLAN.md`. Redacted diagnostics and private backup manifests stay separate; partial archives, digest/board/schema mismatches and unclassified private fields are rejected, and neither path applies anything or confers restore authority. `make test-adm-plans` passed 62/62 across the ADM04/05/07-12 offline models. Offline fixtures only; no live BMC write, dispatch, reset, update or hardware verification is claimed.
  - [Specific instructions for ADM11](AGENT-TASKS-SPECIFIC-2026-12-19.md#adm11)

<a id="adm12"></a>

- [x] **ADM12 · Split disruptive maintenance into independent decisions** · P3 · After [ADM11](#adm11)
  - **Implement** — Create one design brief per factory restore, SDR package, BMC firmware, licensed UEFI BIOS update and license activation. In each describe compatible board, provenance, authorized operator, preservation choices, downtime, recovery medium and vendor support. No live updater in this task.
  - **Verify** — Use metadata-only fixtures. Reject wrong board, unsupported license, unknown provenance, interrupted operation or missing recovery. Require an independent approval before any implementation work.
  - **Write up** — Five implement/defer decisions with one future issue boundary each.
  - **Offline result · 2027-01-01** — [Issue #369](https://github.com/ShadoHax/ie421fa26/issues/369) / PR #94 adds `maintenance_decisions.py` and `docs/ADM12-DISRUPTIVE-MAINTENANCE.md`. Five independent deferred briefs validate metadata-only readiness; wrong board, unknown provenance, unsupported license, interrupted prior operation or missing recovery blocks review and never creates an executable update or reset action. `make test-adm-plans` passed 62/62 across the ADM04/05/07-12 offline models. Offline fixtures only; no live BMC write, dispatch, reset, update or hardware verification is claimed.
  - [Specific instructions for ADM12](AGENT-TASKS-SPECIFIC-2026-12-19.md#adm12)

<a id="opt"></a>

## OPT · Parked imaging and research

*Acceptance route · No departure time allocated*

<a id="opt01"></a>

- [ ] **OPT01 · Qualify a thermal camera only if reopened** · P3 · No preceding task
  - **Implement** — Keep S4 shelved. If resumed, follow `docs/THERMAL-CAMERA.md`. Verify Linux radiometric output and actual pixel layout before purchase, mount against a documented view, capture a permitted sample and validate `services/kvm-thermal-camera/camera_sources.py`. A conventional webcam does not establish temperatures.
  - **Verify** — `make test-thermal-camera` and the sidecar's documented check. Compare several surfaces against a reference, record offsets/emissivity, stale frames, CPU load and a dropped camera. Do not trust uncalibrated thresholds.
  - **Write up** — Device, frame layout, mount, reference data and unresolved accuracy.
  - [Specific instructions for OPT01](AGENT-TASKS-SPECIFIC-2026-12-19.md#opt01)

<a id="opt02"></a>

- [ ] **OPT02 · Validate regions and independent alerting** · P3 · After [OPT01](#opt01)
  - **Implement** — If resumed, define named CPU, VRM, DIMM and PSU regions after calibration. Test `web/thermal_camera.js`, snapshot audit, read-only agent tool and monitor integration. Keep camera alarms independent from BMC fan control.
  - **Verify** — `make test-thermal-camera test-monitor test-frontend`. Simulate threshold crossing, staleness, restart and wrong machine. Require calibrated confirmation before an operator threshold is adopted.
  - **Write up** — Region coordinates, thresholds, receipt evidence and limits.
  - [Specific instructions for OPT02](AGENT-TASKS-SPECIFIC-2026-12-19.md#opt02)

<a id="opt03"></a>

- [x] **OPT03 · Bound the Android IR alternative** · P3 · No preceding task
  - **Implement** — Review `../plans/09-telemetry-thermal-cad/04-android-ir-emulator-stretch.md` only for a chosen camera lacking native support. Compare USB passthrough, radiometric access, app permissions and export controls. Keep an unsupported result valid.
  - **Verify** — Using documented capabilities or an isolated fixture, distinguish an image preview from actual temperature samples. No app account or external upload assumed.
  - **Write up** — R3 feasibility or stop decision.
  - **Result · 2026-12-19** — [Issue #126](https://github.com/ShadoHax/ie421fa26/issues/126) rewrites [04-android-ir-emulator-stretch.md](09-telemetry-thermal-cad/04-android-ir-emulator-stretch.md) as an evidence-bound R3 stop decision: Android Studio's emulator lists USB as unsupported, Genymotion USB passthrough is VirtualBox/x86-limited and account/Internet-dependent, the closed vendor app is not a product dependency, and open physical-Android Tiny1-C apps remain conditional side channels pending source and camera validation. `test_thermal_camera.SourceTest` passed 5/5 offline; no camera, Android device, deployment or live status is claimed.
  - [Specific instructions for OPT03](AGENT-TASKS-SPECIFIC-2026-12-19.md#opt03)

<a id="opt04"></a>

- [x] **OPT04 · Preserve chip sparing as research** · P3 · No preceding task
  - **Implement** — Cross-check `../plans/08-memory-diagnostics/02-chip-sparing-mapout.md` against the reviewed diagnostic workflow. Separate page offlining, DIMM replacement, firmware repair and platform-only sparing. Keep unsupported repair actions out of agent tools.
  - **Verify** — Review examples with no MCA data, ambiguous rank and an exact locator. None justifies an inferred chip or repair command.
  - **Write up** — R1 limits and any evidence required to revisit.
  - **Result · 2026-12-19** — [Issue #78](https://github.com/ShadoHax/ie421fa26/issues/78) updated [02-chip-sparing-mapout.md](08-memory-diagnostics/02-chip-sparing-mapout.md) with the remediation separation, four-level evidence ladder, worked boundary examples (no MCA data, ambiguous locator/rank, exact reviewed slot), and R1 revisit criteria. Confirmed against `services/kvm-mcp/memtest.py`, `services/kvm-mcp/server.py`, and `web/memtest.js` that no sparing/PPR/page-offlining/DIMM-disable tool exists; `test_memtest.MemtestTest` passed 3/3 in Ubuntu-22.04 WSL. R1 stays research only.
  - [Specific instructions for OPT04](AGENT-TASKS-SPECIFIC-2026-12-19.md#opt04)

<a id="opt05"></a>

- [x] **OPT05 · Keep debug probing evidence-bound** · P3 · No preceding task
  - **Implement** — Use `docs/JTAG-FEASIBILITY.md`, `scripts/jtag_probe.py` and the alternative dashboard plan. Record supported probe identification versus actual diagnostic capability. Retain a defer decision when no approved debug interface exists.
  - **Verify** — `make test-jtag-probe` with absent probe, supported fixture and unknown device. No hardware writes. Recheck the science-primer links while preparing the report.
  - **Write up** — R2 decision and any clock/JTAG demonstration still missing.
  - **Result · 2026-12-19** — [Issue #83](https://github.com/ShadoHax/ie421fa26/issues/83) updates `docs/JTAG-FEASIBILITY.md` (allowlist vs capability table, empty shipped example, `0403:6010` fixture-only, R2 defer decision, missing clock/PTP and JTAG demos, primer link check 7/7 HTTP 200 and 127 relative links ok) and extends `test_jtag_probe.py` (4/4 OK, 0 writes, no leaked descriptors or implied session). `make test-repo` 8/8 OK; R2 remains deferred.
  - [Specific instructions for OPT05](AGENT-TASKS-SPECIFIC-2026-12-19.md#opt05)

<a id="run"></a>

## RUN · Evidence collection and integration handoffs

*Acceptance route · Each row needs its own owner and the referenced manual gate*

<a id="run01"></a>

- [ ] **RUN01 · Record the departure baseline** · P0 · After [REL06](#rel06)
  - **Implement** — Use W01–W05 and W09–W11 in the manual sheet. Gather redacted per-target results in a dated plan. Separate observed current state, startup policy, cold-start result and independent recovery. Leave unperformed actions open.
  - **Verify** — Compare outside-login result and monitoring receipt with the initial baseline. Mark each machine remote-ready, observe-only or local visit needed.
  - **Write up** — Unmet dependencies, next authorized action and physical intervention owner.
  - [Specific instructions for RUN01](AGENT-TASKS-SPECIFIC-2026-12-19.md#run01)

<a id="run02"></a>

- [x] **RUN02 · Review a release candidate** · P0 · After [REL07](#rel07), [REL04](#rel04)
  - **Implement** — Prepare the R02 change sheet with old and proposed hashes, component deltas, sessions affected, active optional services, rollback criteria and preserved local data. Check #4 and late merges. Only an authorized operator performs activation.
  - **Verify** — Verify the staged regression log, CI state, expected changed services and post-checks. Compare actual release hashes after an approved R02 or report candidate only.
  - **Write up** — Release decision and a list of still-undeployed features.
  - **Result 2026-12-20 UTC ([#246](https://github.com/ShadoHax/ie421fa26/issues/246))** — [RELEASE-CANDIDATE-2026-12-20.md](RELEASE-CANDIDATE-2026-12-20.md) compares documented running backport `de1bbb2` with candidate `abd7b40`, maps the 223-file application delta to expected `kvm-web`/`kvm-hub`/`kvm-bmc`/`kvm-bmc-video` restarts, and records browser/session, rollback, preserved-data, storage and optional-service boundaries. `ActivateReleaseTest` passed 52/52, the exact-candidate staged regression finished `RC:0`, and `make test-repo` passed 8/8. Hosted CI remains the billing/`BlobNotFound` no-start failure. The 07:40 UTC read-only product probe showed enabled netboot, absent monitor output, unavailable BMC/fan endpoints and missing video-frame freshness, so activation is held candidate-only pending operator preflight and separate approval. No activation, service action, power action or live-status advance occurred.
  - [Specific instructions for RUN02](AGENT-TASKS-SPECIFIC-2026-12-19.md#run02)

<a id="run03"></a>

- [ ] **RUN03 · Finish the actual browser acceptance record** · P1 · After [CON01](#con01), [MED02](#med02)
  - **Implement** — **#4 owner only.** Use R04 on the agreed release. Preserve the prior API evidence and separate standalone motion, embedded motion, visible input, Wake, button click, consumed flag, media retention and normal-OS recovery.
  - **Verify** — Record observed screen change, exact UI action and independent postcondition for each authorized check. Distinguish any requested second reboot from an M4 data test.
  - **Write up** — Dated additions to the existing #4 record and owner disposition.
  - [Specific instructions for RUN03](AGENT-TASKS-SPECIFIC-2026-12-19.md#run03)

<a id="run04"></a>

- [ ] **RUN04 · Document a real persistence result** · P1 · After [DISK07](#disk07), [BOOT04](#boot04)
  - **Implement** — Use W06 and R06. Confirm the deployed bundle and single approved target. Compare two distinct boot identities, correct token and an unrelated token. Keep collector return and SAN-root evidence separate.
  - **Verify** — Require server-side session evidence, actual `rescue-work` output and the same unique marker after clean remount on a new boot. Record failure even if the shell worked.
  - **Write up** — Dated M4/T9 proof or last successful stage.
  - [Specific instructions for RUN04](AGENT-TASKS-SPECIFIC-2026-12-19.md#run04)

<a id="run05"></a>

- [ ] **RUN05 · Close the supervised diagnostic loop** · P1 · After [AG03](#ag03), [VID06](#vid06)
  - **Implement** — Use R10 with a consented screen and a selected server. Record observation, hypothesis, chosen first test, one read-only playbook, human intervention if any and independent verification. Leave the CMOS path separate.
  - **Verify** — Compare actual screen and tool result with observation and audit. Report stale, blocked and wrong selections. Never infer success from model confidence.
  - **Write up** — Dated M7 and S6 results by source.
  - [Specific instructions for RUN05](AGENT-TASKS-SPECIFIC-2026-12-19.md#run05)

<a id="run06"></a>

- [ ] **RUN06 · Run and review the two-fault evaluation** · P1 · After [AG05](#ag05), [EV04](#ev04), [EV05](#ev05)
  - **Implement** — Prepare R13 with the owner. Keep fault injection and each recovery action under separate approval. Record a hung-OS case and a distinct won't-boot case or the agreed alternatives. Never substitute a replay or a previous production incident.
  - **Verify** — `python3 evaluation/fault_run.py score <run-a> <run-b> --output <new-report>`. Match timestamps and predeclared first choices to raw evidence. Verify actual recovery separately for both.
  - **Write up** — Per-case TTR, first-test correctness, intervention and incomplete cases.
  - [Specific instructions for RUN06](AGENT-TASKS-SPECIFIC-2026-12-19.md#run06)

<a id="run07"></a>

- [ ] **RUN07 · Record #12 target evidence** · P1 · After [USB04](#usb04)
  - **Implement** — With owner-provided R08 records update the target-specific NCM matrix. Keep separate sections for Linux, firmware, loader, rescue and restoration. Claim #12 first. Hardware operations require fresh authorization beyond the prior offline scope.
  - **Verify** — Check target identity, firmware revision, driver mapping, absence of wired fallback in any claimed USB boot and return of normal input/media. Missing board remains unknown.
  - **Write up** — Precise status for each board and remaining physical steps.
  - [Specific instructions for RUN07](AGENT-TASKS-SPECIFIC-2026-12-19.md#run07)

<a id="run08"></a>

- [x] **RUN08 · Refresh the two ledgers after each accepted slice** · P1 · No preceding task
  - **Implement** — One integration owner at a time. Re-fetch main, check claims and compare dated evidence against the two 2026-12-17 status tables. Edit only affected rows and index new dated evidence. Keep historical review snapshots intact.
  - **Verify** — `make test-repo` and `git diff --check`. Inspect both row wordings, hyperlinks and commit/release attribution. No status advance based on a plan, fake or manual command.
  - **Write up** — Changed row IDs, proof links and remaining acceptance.
  - **Result · 2026-12-20** — [Issue #170](https://github.com/ShadoHax/ie421fa26/issues/170) at `7d1f7df` repairs only evidenced stale ledger state: the feature-map assignment count is 149; F5·1-2/M7 and the outline supervised-playbook row now credit AG03 [#130](https://github.com/ShadoHax/ie421fa26/issues/130) as offline displayed-machine binding while R10 stays open; the IPMI parity/native-reads map catches up to PAR04 [#137](https://github.com/ShadoHax/ie421fa26/issues/137), PAR06 [#141](https://github.com/ShadoHax/ie421fa26/issues/141), PAR08 [#155](https://github.com/ShadoHax/ie421fa26/issues/155), PAR09 [#144](https://github.com/ShadoHax/ie421fa26/issues/144), PAR16 [#146](https://github.com/ShadoHax/ie421fa26/issues/146), PAR17 [#150](https://github.com/ShadoHax/ie421fa26/issues/150) and PAR18 [#160](https://github.com/ShadoHax/ie421fa26/issues/160); D2 rows now index OPS06 [#142](https://github.com/ShadoHax/ie421fa26/issues/142) as offline Grafana-dashboard evidence while external receipt/private target comparison stay open. The corrupted `P5 ·` separator is restored. No status word advanced. `make test-repo` passed 8/8 and `git diff --check` passed.
  - [Specific instructions for RUN08](AGENT-TASKS-SPECIFIC-2026-12-19.md#run08)
