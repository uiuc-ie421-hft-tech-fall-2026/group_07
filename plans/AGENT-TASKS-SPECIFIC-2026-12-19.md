# Specific agent instructions · 19 December 2026 UTC

[Choose a task in the short list](AGENT-TASKS-2026-12-19.md). This guide expands the same 151 cards. Each card is one assignment, including when it appears in several rows of the feature map.

[Progress and first dispatch](PROJECT-PROGRESS-2026-12-19.md) · [Feature crosswalk](FEATURE-MAP-2026-12-19.md) · [Manual and apartment gates](MANUAL-CHECKLIST-2026-12-19.md) · [Fabrication only](HARDWARE-CHECKLIST-2026-12-19.md)

**151 proposed assignments.** P0 protects access, recovery, release integrity or evaluation evidence. P1 closes a core workflow. P2 expands coverage. P3 is optional, research or parked. These are engineering priorities, independent of what fits in 12 hours. None of these cards assigns ownership on GitHub.

- Claim one small result at a time through `gh` under [AGENTS.md](../AGENTS.md). Re-fetch first. Respect #4 and PR #20, claim #12 for target records and coordinate #18 via one active owner and separate scoped issues. A prerequisite means the named result must be available. It does not authorize work on a claimed file.
- Paths and commands start in `group_07_project-main/` unless marked `../`. Run Python in Ubuntu 22.04 WSL. Register new test modules in the applicable Make target. Strip **all** `GIT_*` variables from fixture Git subprocesses. The staged full hook remains required. Use temporary fake services and non-sensitive fixtures by default.
- Keep one writer per shared file, especially `hub.py`, `server.py`, `main.cpp`, `web/app.js`, `web/servers.js`, `Makefile` and the ledgers. Implement adapters and test modules independently, then let one integration owner register them. For a grouped capability, claim one field family or generation and repeat the card for the others. A passing existing implementation needs only the missing test or evidence.
- **Each handoff** includes issue, branch, changed paths, behavior before/after, exact test commands, observed results and skips, blocked live step and next owner. The **Write up** line names the additional artifact. Use the issue for short redacted notes and a dated plan for significant evidence. Push each commit, release the claim and update both status tables on a real status change.
- W refers to [physical installation](MANUAL-CHECKLIST-2026-12-19.md). R refers to [operator acceptance](REMOTE-ACCEPTANCE-2026-12-19.md). See [W08](MANUAL-CHECKLIST-2026-12-19.md#gpio) for board-specific limits. Leave CMOS clear on fakes for the X9 and X10. Product experiments, screen exports and changes on real equipment stay with the authorized operator. No code assignment grants production permission. For every PAR/ADM task use redacted offline fixtures, `make test-bmc-mcp test-hub-gateway` and, for UI work, `make test-frontend`. Assert role and target checks, no secret in result/error/audit and no unrequested mutation. ADM tasks deliver designs and simulations first. Issue separate implementation and live acceptance work for approved operations.

**Coordination update · 05:28 UTC.** Devin claimed [#24](https://github.com/ShadoHax/ie421fa26/issues/24) for state-aware server power buttons and the reboot versus power-cycle wording. Before editing server or overview controls and shared browser tests for UI, CON06 or PAR, recheck that issue. If merged, reuse its on, off and unknown-state fixtures. Preserve the separate per-target authorization tests in CON06.

## How to use one card

1. Pick a single ID and read its prerequisites, short card and feature-map row. Check `gh issue list --state open` and inspect the relevant issue before claiming. A blocked predecessor is a reason to work on a fixture or stop at the documented boundary.
2. Follow **Open** to the current implementation and nearby examples. The name after an arrow is a symbol to search for in that file. Paths are relative to `group_07_project-main/`. Use your own worktree. Compare it to the reviewed base `1e451cf` before assuming a gap still exists.
3. Run **Baseline** before editing. It exercises existing behavior or locates the relevant records. For a new feature it may only cover an adjacent component. Capture one specific missing assertion or observation. If the implementation already passes, preserve that evidence and avoid a duplicate change.
4. Follow **First step** for the smallest useful change. Use **Check the result** to create a regression case and a control. Observe the result before and after the change. Run **Verify** for the full scope. Record any test that skipped and why. Keep all device effects simulated unless a manual step has separate, current approval.
5. Hand back the **Write up** artifact with the issue, ID, commit, changed files, exact commands, observed outputs, unresolved conditions and next manual step. Update the matching cards and supporting plans under [the maintenance rules](../AGENTS.md#reading-and-maintaining-the-plans).

**Local test setup.** Run shell examples in a Linux checkout or Ubuntu 22.04 WSL with the repository toolchain. For direct Python classes using the HTTP fixture, first run `make build/kvm-web-test` with the compiler and library paths in [AGENTS.md](../AGENTS.md). Use the default build directory or point `KVM_TEST_BINARY` at your worktree's newly built test binary. Use Node 18+ for browser fixtures. If WSL has only Windows Node, run the Node command from the application folder in Windows. Check the actual temp volume and space before any large fixture. Keep namespace tests on an isolated Linux runner. Never install the production stack for a test.

**Boundaries.** RUN cards collect evidence under the corresponding W or R procedure. Substitute actual approved references for placeholders such as `RUN_ID`, `OLD_REF` and `NEW_REF`. Treat linked files as reading material until you have claimed a precise write scope. The PAR and ADM cards reference nearby code to reuse or compare. New adapters and validators belong in separate testable modules. ADM is design and simulation only. OPT01–OPT03 remain parked, including their baseline commands. None of these cards authorizes changes to a running service, power, media, firmware, credentials or network policy.

## Task groups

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
  - **Open** — [`../.github/workflows/tests.yml`](../.github/workflows/tests.yml) · [`tests/README.md`](../group_07_project-main/tests/README.md) · [Short card](AGENT-TASKS-2026-12-19.md#rel01)
  - **Baseline** — `gh run list --limit 10 --json databaseId,headSha,status,conclusion`
  - **Implement** — Read `../.github/workflows/{linux-upload,tests,rescue}.yml` and the check annotations for the reviewed SHA. Add a short CI troubleshooting section to `tests/README.md` with job-start, step and skip checks. Do not change billing.
  - **First step** — Run `gh run view RUN_ID --json headSha,conclusion,jobs` for the selected ref. For each job tabulate start time, runner and executed step names. Inspect the check annotation before attributing a zero-step failure to capacity.
  - **Check the result** — Compare an annotated zero-step run with a job failing inside a named step. The first has no compiler verdict. The second points at that step. A queued job stays pending.
  - **Verify** — Use `gh run view` on one zero-step failure and one started job. Show distinct classifications even if both conclude failure.
  - **Write up** — Run IDs, started steps and owner-only blocker.

<a id="rel02"></a>

- [x] **REL02 · Run the real WebSocket test in CI** · P0 · No preceding task
  - **Open** — [`../.github/workflows/tests.yml`](../.github/workflows/tests.yml) · [`tests/test_bmc_video.py`](../group_07_project-main/tests/test_bmc_video.py) → `ServedReadinessTest` · [Short card](AGENT-TASKS-2026-12-19.md#rel02)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_video.ServedReadinessTest`
  - **Implement** — In `../.github/workflows/tests.yml` install a reviewed compatible websockets release into the actual test interpreter. Require the exact `websockets.asyncio.server` import and execute `ServedReadinessTest` alongside the full suite. Keep the lightweight fallback for local tests.
  - **First step** — Place the import probe immediately before the matrix test command. Use the same Python executable for installing the dependency, importing `serve` and running the loopback class. Capture only its version and test count.
  - **Check the result** — In a fresh environment the missing import must stop the job before unittest. With the dependency present require one completed handshake test, zero skips and a response within the test's timeout.
  - **Verify** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_video.ServedReadinessTest` must run a test. Remove the dependency in an isolated environment and confirm CI's preflight fails instead of turning green on a skip.
  - **Update · 2026-12-23** — [CON08](#con08) adds the missing successful `/bmc-vnc` client-upgrade fixture offline and names it in the same CI preflight. Hosted execution remains the REL02 gate.
  - **Write up** — Interpreter, dependency version and non-skipped result.
  - **Offline result / Blocker · 2026-12-19** — [Issue #30](https://github.com/ShadoHax/ie421fa26/issues/30) / PR #31 (`de0ec16`) merged the workflow install/preflight and passed local `websockets` 13.1 `ServedReadinessTest` (1/1, 0 skips). Left unchecked on that date: hosted GitHub Actions execution is blocked by the repository billing/spending limit ([R01](REMOTE-ACCEPTANCE-2026-12-19.md#r01)).
  - **Result · 2026-12-23** — [run 51441990024](https://github.com/uiuc-ie421-hft-tech-fall-2026/group_07/actions/runs/51441990024) at `1123329` on `main` (hosted, Python 3.12.16, `websockets` 13.1): the GCC and Clang jobs each imported `websockets.asyncio.server` and ran `ServedReadinessTest`, 1/1 with no skip (the logged HTTP 503 traceback is expected output). The step runs under `bash -e` before the full suite, so a failed install or import fails the job; an import with site packages disabled exited 1 locally. Both jobs then failed in `make test` at `test-bmc-mcp` (6 failures, 1 error in `CertificateMetadataTest`; [ShadoHax/ie421fa26#305](https://github.com/ShadoHax/ie421fa26/issues/305)), so this checks off REL02 only, not a passing workflow.

<a id="rel03"></a>

- [x] **REL03 · Detect services stranded on pruned releases** · P0 · No preceding task
  - **Open** — [`scripts/activate_release.sh`](../group_07_project-main/scripts/activate_release.sh) → `prune` · [`tests/test_release_deploy.py`](../group_07_project-main/tests/test_release_deploy.py) → `ActivateReleaseTest` · [Short card](AGENT-TASKS-2026-12-19.md#rel03)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_release_deploy.ActivateReleaseTest`
  - **Implement** — In `scripts/activate_release.sh` separate release selection from pruning. Protect a release referenced by a managed live process working directory or executable, with exact resolved paths. Warn and preserve on uncertain ownership. Keep selective restarts.
  - **First step** — Extract candidate filtering from deletion. In a fixture with retention two, create current C, previous B, older A and A-long. Point a mocked running unit's cwd at A and executable at C. Compare resolved directory components.
  - **Check the result** — A, B and C survive. A-long has no matching path component and is eligible for cleanup. Remove the mock process and repeat. A now becomes eligible. Make the process lookup fail and require conservative retention.
  - **Verify** — `make test-release-deploy` with fake process roots, retention exceeded, stopped service, similarly prefixed paths, rollback and unchanged stream. Assert no unrelated restart and eventual reclamation.
  - **Write up** — Protected IDs and retained disk cost. The deleted stream cwd is a symptom, not proof of failed video.

<a id="rel04"></a>

- [x] **REL04 · Refresh both disk-client downloads** · P0 · No preceding task
  - **Open** — [`scripts/build_usb_clients.sh`](../group_07_project-main/scripts/build_usb_clients.sh) · [`client/clientside_usb.cpp`](../group_07_project-main/client/clientside_usb.cpp) · [Short card](AGENT-TASKS-2026-12-19.md#rel04)
  - **Baseline** — `make test-usb-client`
  - **Implement** — Compare `client/clientside_usb.cpp` at `719a3df` against the last `web/usb_client` and `web/usb_client.exe` updates. Rebuild with `scripts/build_usb_clients.sh` on x86-64 Linux plus MinGW. Use an isolated `USB_CLIENT_OUT_DIR` before updating both artifacts together.
  - **First step** — Build both outputs into an empty staging directory. Record compiler targets, SHA-256 and source ref before copying. Compare download names with the links in the UI. Use two harmless file-backed examples for the client test.
  - **Check the result** — Advertise A, request B, then request A. The first must open nothing and the second must serve only A. Disconnect between requests and require a fresh offer on reconnect. Report each platform independently.
  - **Verify** — `make test-usb-client` plus native Linux and Windows disposable-drive smoke tests. Only offered drives may be served. Verify WSS, unmount and interrupted client cleanup. Flag unavailable OS coverage.
  - **Write up** — Source revision, compiler versions, both hashes and both test results.

<a id="rel05"></a>

- [x] **REL05 · Detect stale downloads before publishing** · P1 · After [REL04](#rel04)
  - **Open** — [`scripts/build_usb_clients.sh`](../group_07_project-main/scripts/build_usb_clients.sh) · [`scripts/usb_client_manifest.py`](../group_07_project-main/scripts/usb_client_manifest.py) · [`tests/test_usb_client_manifest.py`](../group_07_project-main/tests/test_usb_client_manifest.py) · [`tests/test_repo_hygiene.py`](../group_07_project-main/tests/test_repo_hygiene.py) → `RepositoryIgnoreTest` · [Short card](AGENT-TASKS-2026-12-19.md#rel05)
  - **Baseline** — `make test-usb-client-manifest`
  - **Implement** — In `scripts/build_usb_clients.sh` emit a sidecar manifest of normalized input digests, tool versions and output hashes. Add a test under `tests/` and register it in `Makefile`. Keep release downloads independent of cross-compilers on the Pi.
  - **First step** — Enumerate the actual translation units and local includes used by REL04. Hash sorted relative path and byte digest pairs, the build script and both outputs. Give verification its own read-only entry point so testing needs no compiler.
  - **Check the result** — Copy a clean manifest to two different absolute roots. Both pass. Change just a header, restore it, then truncate only the Windows artifact. Each failure identifies the changed relative path and leaves both downloads untouched.
  - **Verify** — Change a copied input, a vendor header and one artifact byte separately. Each must invalidate the manifest. Verify the clean manifest without a rebuild.
  - **Write up** — Which inputs are protected and how to regenerate.
  - **Offline result · 2026-12-19** — [Issue #113](https://github.com/ShadoHax/ie421fa26/issues/113): compiler dependency files enumerate `clientside_usb.cpp`, `mongoose.c/.h`, `cJSON.c/.h` and the build script; the sidecar records those sorted digests, toolchain versions and both output hashes. `make test-usb-client-manifest` passed 8/8, `make test-install-scripts` 43/43, `make test-usb-client` and `make test-repo` 8/8 passed. Verification is read-only and needs no compiler; physical drive acceptance remains open.

<a id="rel06"></a>

- [x] **REL06 · Make installed versus startup state visible** · P0 · No preceding task
  - **Open** — [`scripts/activate_release.sh`](../group_07_project-main/scripts/activate_release.sh) → `verify_running` · [`tests/test_system_units.py`](../group_07_project-main/tests/test_system_units.py) → `StartCommandTest` · [Short card](AGENT-TASKS-2026-12-19.md#rel06)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_system_units.StartCommandTest`
  - **Implement** — Add a read-only local report in `scripts/` and tests using injected systemctl output. Return release, service active/enabled/substate, timer trigger/result, presence of an expected heartbeat and missing optional dependencies. Never echo environment, command lines or secrets.
  - **First step** — Start with a parser for saved `systemctl show` key-value pairs. Keep LoadState, UnitFileState, ActiveState, SubState and Result independent. Read timer and service records separately. Only emit an allowlist of these fields and health indicators.
  - **Check the result** — Pair `active/running/disabled` with `active/exited/enabled` and a failed last job. Show three different outcomes. Seed an unrecognized field with a sentinel and assert it never appears in JSON or stderr.
  - **Verify** — Feed active-disabled BMC, successful exited USB, inactive timer job, missing standalone fan unit, disabled optional monitor, failed timer and running stream without heartbeat. Report each distinctly.
  - **Write up** — Sanitized fixture report and restart-risk list.

<a id="rel07"></a>

- [x] **REL07 · Exercise an upgrade across the current gap** · P1 · After [REL03](#rel03)
  - **Open** — [`scripts/activate_release.sh`](../group_07_project-main/scripts/activate_release.sh) → `install_units` · [`tests/test_release_deploy.py`](../group_07_project-main/tests/test_release_deploy.py) → `ActivateReleaseTest` · [Short card](AGENT-TASKS-2026-12-19.md#rel07)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_release_deploy.ActivateReleaseTest`
  - **Implement** — Extend `tests/test_release_deploy.py` with old/new fake trees based on `a19176d14592` and main. Include the new camera unit, stream config, MCP and web changes. Preserve local drop-ins, explicit disable choices and rollback retirement rules.
  - **First step** — Build the earlier unit set with `make_tree`. Add one new optional unit, change only stream settings, retain a local override and record the original restart list. Make the fake Caddy reload fail during activation.
  - **Check the result** — Verify the current pointer, installed units and drop-in contents after automatic rollback. Repeat without the failure and compare the exact restart set. No unaffected boot job or deliberately disabled service should start.
  - **Verify** — `make test-release-deploy test-install-scripts`. Check failed Caddy refresh, new unit rollback, preserved local override, disabled uplink and pass-through of unchanged boot services.
  - **Write up** — Before/after restart matrix and rollback assertions.
  - **Result · 2026-12-19** — [#121](https://github.com/ShadoHax/ie421fa26/issues/121) adds integrated old/new activation fixtures for the `a19176d14592`-to-main gap. Forward activation and rollback restart exactly `kvm-web`, `kvm-stream`, `kvm-hub`, `kvm-bmc` and `kvm-bmc-video`; unchanged boot jobs and USB stay untouched, a deliberately disabled uplink stays stopped, the new optional camera unit is installed but not enabled, local drop-ins survive, and the storage timer is not re-enabled. Failed Caddy refresh returns the original pointer/config; automatic rollback now restores a pre-existing unit overwritten by the failed activation and retires only an unmodified new unit first installed by that activation, using exact matches to preserve independent administrator edits. `make test-release-deploy` passed 52 tests and `make test-install-scripts`/`test_system_units` passed 43 tests. Fake systemd/release trees only; no deployment or live rollback is claimed.

<a id="rel08"></a>

- [x] **REL08 · Normalize Linux-only release text** · P1 · No preceding task
  - **Open** — [`../.gitattributes`](../.gitattributes) · [`tests/test_repo_hygiene.py`](../group_07_project-main/tests/test_repo_hygiene.py) → `RepositoryIgnoreTest` · [Short card](AGENT-TASKS-2026-12-19.md#rel08)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_repo_hygiene.RepositoryIgnoreTest`
  - **Implement** — Reproduce archive line endings from Windows and Linux. Add narrowly scoped LF rules to `../.gitattributes` for unit, timer and Linux config inputs. Avoid bulk rewriting unrelated files or binaries. Extend `tests/test_repo_hygiene.py`.
  - **First step** — In two disposable clones export the same ref through the release packaging path under opposite checkout settings. Inspect `git ls-files --eol` on differing text. Add attributes only for paths reproducing a mismatch.
  - **Check the result** — Compare bytes of a service, timer, configuration sample and both download binaries across archives. Preserve binary hashes. If the bytes only diverge after extraction, document that boundary before editing attributes.
  - **Verify** — `make test-repo` with isolated archives under autocrlf on and off. Compare release sample hashes and confirm binary downloads unchanged.
  - **Write up** — Exact-match counts, exceptions and proposed deployment impact.

<a id="rel09"></a>

- [x] **REL09 · Fix the runbook health checklist** · P0 · After [REL06](#rel06)
  - **Open** — [`../AGENTS.md`](../AGENTS.md) · [`scripts/activate_release.sh`](../group_07_project-main/scripts/activate_release.sh) → `web_answers` · [Short card](AGENT-TASKS-2026-12-19.md#rel09)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_release_deploy.ActivateReleaseTest`
  - **Implement** — In `../AGENTS.md` propose a minimal replacement of the blanket fan-unit check with core service readiness, expected optional units and fan ownership from the sidecar. Separate disabled-at-start from failed. Retain production restrictions. Coordinate protocol edits with the owner.
  - **First step** — Build two printed lists from REL06 fixtures. Check installed core units and web response first, then report optional units according to configuration. Identify the sidecar as owner of fan telemetry and include a separate startup-state check.
  - **Check the result** — Replay one missing web unit with an absent optional camera, then a healthy core with no standalone fan unit. Only the first fails core readiness. A running but disabled sidecar still prints a restart warning.
  - **Verify** — Walk the revised commands against saved REL06 fixtures and a missing core unit. A missing optional camera must not mask a failed web service.
  - **Write up** — Redacted expected output and owner-reviewed protocol diff.
  - **Offline result · 2026-12-19** — [Issue #71](https://github.com/ShadoHax/ie421fa26/issues/71) adds a proposed `AGENTS.md` runbook diff and a `StartupStateReportTest` fixture for missing web, absent optional camera and active-but-disabled BMC sidecar. See the [redacted comparison](REL09-HEALTH-CHECK-2026-12-19.md). The owner approved the merged runbook/`AGENTS.md` diff in [PR #95](https://github.com/ShadoHax/ie421fa26/pull/95); R02 remains open.

<a id="net"></a>

## NET · Management isolation and remote reachability

*Acceptance route · W02–W05, R14*

<a id="net01"></a>

- [x] **NET01 · Explain effective forwarding policy** · P0 · No preceding task
  - **Open** — [`services/kvm-mcp/hub_network.py`](../group_07_project-main/services/kvm-mcp/hub_network.py) → `ip_forwarding` · [`tests/test_hub_lan_guard.py`](../group_07_project-main/tests/test_hub_lan_guard.py) → `LanGuardTest` · [Short card](AGENT-TASKS-2026-12-19.md#net01)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_hub_lan_guard.LanGuardTest`
  - **Implement** — Extend the reporting path in `services/kvm-mcp/hub_network.py` to report IPv4 and IPv6 forwarding, interface role and whether isolation is established, unknown or contradicted. Treat missing permissions and firewall data as unknown. Do not modify host routing.
  - **First step** — Read both forwarding switches through injected readers. Combine the observed interface roles and applicable filter verdicts into one record per direction and address family. Keep unreadable, explicitly denied and allowed as distinct values.
  - **Check the result** — Feed IPv4 denied and IPv6 unreadable with both switches enabled. The summary cannot claim isolation. Repeat with a VPN overlap and require the ambiguous interface to be named without changing a route.
  - **Verify** — `PYTHONPATH=tests python3 -m unittest -v test_hub_lan_guard` with enabled forwarding, explicit isolation, unreadable settings and VPN overlap. Reproduce both flags on without claiming packet reachability.
  - **Write up** — Decision table, including what needs an isolated packet test.

<a id="net02"></a>

- [x] **NET02 · Prove separation on a disposable network** · P0 · After [NET01](#net01)
  - **Open** — [`tests/test_network_separation.py`](../group_07_project-main/tests/test_network_separation.py) · [`tests/test_uplink_failover.py`](../group_07_project-main/tests/test_uplink_failover.py) → `NamespaceFailoverTest` · [`services/kvm-mcp/hub_network.py`](../group_07_project-main/services/kvm-mcp/hub_network.py) → `guard_lan` · [Short card](AGENT-TASKS-2026-12-19.md#net02)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_uplink_failover.NamespaceFailoverTest`
  - **Implement** — Done: unique disposable hub/uplink/management/boot/capture namespaces, cleanup registered as each namespace is created, all veth endpoints confined to the fixture, and a reusable source/destination/family/expected matrix in `tests/test_network_separation.py`. The module is registered in `make test-uplink`; production code is unchanged.
  - **First step** — Done: the table covers the six unordered role pairs in IPv4 and IPv6. Positive controls first prove the fixture can forward when that sysctl is deliberately enabled inside the hub namespace; the measured deny case then disables it. Exact fixture netfilter denies are tested separately so the two forms of evidence are not conflated.
  - **Check the result** — Done: the uplink client reaches the hub, the hub reaches the management client and the management client reaches the hub in both families with forwarding off. Management and boot DHCP ACKs stay in their own interface/pool and omit router/DNS offers; uplink and capture receive no offer. Denied inter-zone exchanges receive nothing. A forced failure after the second namespace leaves the before/after namespace lists identical.
  - **Verify** — Ubuntu-22.04 WSL, running as root in the staged disposable copy: all eight fixture tests passed without a fixture skip. `test_uplink_failover.NamespaceFailoverTest` also passed in the same `make test-uplink` run. IPv6, dnsmasq, iptables/ip6tables and the iptables comment match were available, so no NET02 prerequisite was skipped.
  - **Write up** — 2026-12-19 offline packet matrix: hub-mediated management traffic is allowed in IPv4/IPv6; each of uplink/management/boot/capture against every other role is denied in IPv4/IPv6 when forwarding is off and when exact fixture denies are installed, while the same exchanges complete only in the forwarding-enabled positive control. The LAN guard accepts the exact CGNAT LAN/input and the hub's own LAN address ahead of the simulated Tailscale drop, while a tailnet-shaped source outside that LAN stays dropped. Teardown proof is the exact namespace-list comparison plus terminated management/boot dnsmasq processes; `/run/netns` was empty after the focused run. Remaining gates: physical adapters and wiring (W05), reproducible production policy (NET03), renumbering/product recovery and operator acceptance. No Live or production-host packet claim.

<a id="net03"></a>

- [x] **NET03 · Make the isolation policy reproducible** · P1 · After [NET02](#net02)
  - **Open** — [`services/kvm-mcp/hub_network.py`](../group_07_project-main/services/kvm-mcp/hub_network.py) → `preview_isolation_policy` · [`services/kvm-mcp/hub_network.py`](../group_07_project-main/services/kvm-mcp/hub_network.py) → `apply_isolation_policy` · [`services/kvm-mcp/hub_network.py`](../group_07_project-main/services/kvm-mcp/hub_network.py) → `rollback_isolation_policy` · [Short card](AGENT-TASKS-2026-12-19.md#net03)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_hub_lan_guard.LanGuardTest` passed 11/11 before the change; the root NET02 fixture ran its eight then-existing tests with seven passes and the DHCP case initially skipped only because dnsmasq was absent.
  - **Implement** — Done: `hub_network.py isolation-policy` renders every ordered pair of distinct lab role interfaces as identifiable `kvm-hub-isolation` DROP rules in IPv4 and IPv6. The subcommand has read-only preview, idempotent apply and state-driven rollback. Apply writes the pre-existing owned-rule snapshot before its first mutation. The #210 repair records the complete exact unrelated-rule sequence in versioned v2 state, writes a rollback journal before mutation and refuses before mutation when the live unrelated sequence has changed or the journal cannot be written. The lab requires `--lab` plus a roles JSON file containing `"lab": true`; production services do not invoke it.
  - **First step** — Done: the preview uses NET02's uplink/management/boot/capture role table. Missing interfaces, two roles on one interface, overlapping role networks, unreadable firewall state and owned rules with unsupported extra matches are errors before mutation. Unit fixtures use in-memory netfilter state and never touch the host; packet fixtures run only inside the disposable namespaces.
  - **Check the result** — Done: apply twice produces identical normalized chains and reports no second change. An injected failure after the first replacement insertion leaves a partial policy whose rollback restores the exact previous chain, including the unrelated sentinel, overlay-shaped sentinel and obsolete owned rule. Mediated uplink-client→hub and hub→management-client traffic continues while forwarding stays enabled and cross-zone traffic is denied.
  - **Verify** — Done offline on Ubuntu 22.04 Linux as root for namespaces: `sudo make test-uplink` passed 24/24, including NET02's now 10/10 network-separation tests with no fixture skip and both NET03 IPv4/IPv6 apply/idempotency/rollback cases. Baseline hub routes were byte-identical before apply and after rollback, no isolation ACCEPT or wildcard interface rule appeared, and rollback restored cross-zone positive control. `PYTHONPATH=tests python3 -m unittest -v test_hub_lan_guard` passed 28/28; `make test-repo` passed 8/8. 2026-12-20 #210 repair validation: the lan-guard suite now passes 41/41; a root Ubuntu-22.04 `make test-uplink` rerun completed 24 tests with 23 passes plus one environmental dnsmasq-dependent DHCP fixture skip, while both NET03 IPv4/IPv6 cases passed.
  - **Write up** — [`docs/HUB-NETWORK.md`](../group_07_project-main/docs/HUB-NETWORK.md) records the policy diff model, JSON shape, commands and recovery procedure. Tested topology: one hub namespace with distinct uplink, management, boot and capture veth roles, plus injected unit fixtures for missing interface, overlap and partial install. Remaining gates: production policy approval/installation, physical adapters and wiring (W05), real DHCP/PXE/nfsd behavior, renumbering/product recovery and operator acceptance. No production network, host firewall, hub/Tailscale/SSH or hardware action is claimed.

<a id="net04"></a>

- [x] **NET04 · Track a changed boot address across consumers** · P1 · No preceding task
  - **Open** — [`scripts/iscsi_luns.py`](../group_07_project-main/scripts/iscsi_luns.py) → `live_portals`, `cmd_list` · [`src/netboot.cpp`](../group_07_project-main/src/netboot.cpp) → `menu_script_url` · [`tests/test_netboot_control.py`](../group_07_project-main/tests/test_netboot_control.py) → `NetbootLeaseRefreshTest` · [Short card](AGENT-TASKS-2026-12-19.md#net04)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_netboot_control.NetbootControlTest`
  - **Implement** — Use `scripts/netboot_control.py`, `scripts/iscsi_luns.py` and `tests/test_netboot_control.py`. Model two leases and renewal during startup. Identify any stale menu, portal or rescue server selection, changing only the failing layer.
  - **First step** — Run the loopback lease fixture from no publication through lease A, withdrawal and lease B. Compare the publication file, kvm-web status and menu, boot-HTTP configuration, exact tgt portals and the managed rescue nfsd restart generation by generation.
  - **Check the result** — Require bounded waiting at startup, an unavailable state during loss and generation B after refresh. `iscsi:hub` and hub-served `.ipxe` catalog entries expand through the current boot host; a live portal mismatch is a problem, never a healthy endpoint; rescue reports use the menu-carried `kvm_rescue_server` rather than a stale bundle address.
  - **Verify** — `make test-netboot-control test-iscsi test-rescue`. Check old/new addresses, delayed first lease and lost lease. No stale address advertised as healthy.
  - **Write up** — Per-consumer timeline and remaining NFS-only limitations.

<a id="net05"></a>

- [x] **NET05 · Verify failover with a stale status file** · P2 · No preceding task
  - **Open** — [`scripts/uplink_failover.py`](../group_07_project-main/scripts/uplink_failover.py) → `load`/`once` · [`tests/test_uplink_failover.py`](../group_07_project-main/tests/test_uplink_failover.py) → `InjectedEvidenceTest` and `NamespaceFailoverTest` · [Short card](AGENT-TASKS-2026-12-19.md#net05)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_uplink_failover.RuleTest`; those original rule cases remain in force.
  - **Implement** — Clock, probe, gateway, active route and handshake age are independently injectable. Restarted services discard saved consecutive failure/recovery counts, reconcile a saved backup selection against the actual primary route, and count a WireGuard handshake as tunnel evidence only when it is fresh and newer than the last path change.
  - **First step** — Done: the replay seeds a saved backup selection while the real route is primary and steps across configured failure/recovery counts one tick at a time.
  - **Check the result** — A transient failure causes no oscillation; a dead tunnel peer is unhealthy without flapping; a fresh-looking pre-failover or stale backup handshake is not service recovery; each sustained change writes exactly one transition; only the endpoint `/32` route is written.
  - **Verify** — `make test-uplink` passed 14/14 in the mandatory Ubuntu-22.04 hook. The privileged namespace case ran, timed backup and primary TCP-service reachability independently, found exactly one transition per sustained change and left the default routes unchanged.
  - **Write up** — [UPLINK-FAILOVER.md](../group_07_project-main/docs/UPLINK-FAILOVER.md) records the namespace timing method and exact remaining modem/peer experiment boundary.

<a id="ui"></a>

## UI · Authorization, dashboard and capability behavior

*Acceptance route · R03, W04*

<a id="ui01"></a>

- [x] **UI01 · Build a role and route coverage table** · P0 · No preceding task
  - **Open** — [`src/main.cpp`](../group_07_project-main/src/main.cpp) · [`tests/test_hub_gateway.py`](../group_07_project-main/tests/test_hub_gateway.py) → `HubApiTest` · [Short card](AGENT-TASKS-2026-12-19.md#ui01)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_hub_gateway.HubApiTest`
  - **Implement** — Inventory `src/main.cpp`, `services/kvm-hub/hub.py`, `config/Caddyfile` and `../plans/API-CATALOG.md`. Add a machine-readable test matrix under `tests/` for cookie, token, role, per-target access, confirmation and audit requirements. Include read-like POSTs and WS upgrades.
  - **First step** — Start with a row per method, path pattern and transport. Trace one read, one confirmed mutation and one WebSocket through the proxy and their final handlers. Give dynamic server IDs one canonical placeholder. Diff discovered routes against the table.
  - **Check the result** — Remove the row for a known read-like POST and require the test to name that missing method/path. Test an allowed global role on a read-only target. Assert the recorded denial and zero calls to the fake actuator.
  - **Verify** — `make test-integration test-audit test-hub-gateway` plus a negative control adding a fake route lacking a matrix entry. Show anonymous, viewer, operator and admin expectations.
  - **Write up** — Uncovered routes and one example for each auth boundary.
  - **Result · 2026-12-19** — [`tests/role_route_matrix.json`](../group_07_project-main/tests/role_route_matrix.json) pins 191 rows across kvm-web, kvm-hub, kvm-bmc-video and mediamtx — cookie, token, role, per-target access, confirmation and audit columns with anonymous/viewer/operator/admin expectations, read-like POSTs and WebSocket upgrades included. `tests/route_inventory.py` re-extracts the routing evidence statically; the diff fails the build when code and matrix drift in either direction, with negative controls pinning both. Runtime probes re-check the central boundaries against a running hub and kvm-web. [`docs/ROLE-ROUTE-COVERAGE.md`](../group_07_project-main/docs/ROLE-ROUTE-COVERAGE.md) writes up the traces, the uncovered routes and the hub's deliberately unaudited access denials. Verified through the pre-commit hook's full WSL suite, which includes `make test-integration test-audit test-hub-gateway`; offline work without an issue, evidence in the branch commits.

<a id="ui02"></a>

- [x] **UI02 · Enforce a revoked role in an open page** · P0 · After [UI01](#ui01)
  - **Open** — [`web/power_controls.js`](../group_07_project-main/web/power_controls.js) → `confirmAction` · [`tests/frontend/app.test.cjs`](../group_07_project-main/tests/frontend/app.test.cjs) · [Short card](AGENT-TASKS-2026-12-19.md#ui02)
  - **Baseline** — `node --test tests/frontend/app.test.cjs`
  - **Implement** — Extend `web/console_status.js` and `web/power_controls.js` only where stale actions remain enabled. Refresh role on session change, stop pending actions on 401/403 and discard late responses from the prior identity. Server authorization remains authoritative.
  - **First step** — Assign a generation to the active identity. Capture it when a dialog opens and compare after each await before dispatch or repaint. On demotion invalidate the pending dialog and refresh current permissions from the server.
  - **Check the result** — Use a deferred confirmation promise. Demote before resolving it, then release a successful old poll. The request spy must see zero mutation calls and the button must remain disabled until a fresh authorized session.
  - **Verify** — `make test-frontend test-system`. Simulate logout, demotion while a confirmation is open and delayed success from a previous session. Confirm no follow-up action or misleading enabled control.
  - **Write up** — Role transition table and outstanding browser checks.
  - **Result · 2026-12-19** — [#125](https://github.com/ShadoHax/ie421fa26/issues/125) re-reads `/api/auth/me` on slow and requested refreshes without the short shared cache, serializes overlapping identity answers, and publishes identity generation/refresh evidence. Power controls capture that generation when a confirmation opens, close it on user/role change, fail closed after 401/403, require a fresh identity answer before re-enabling after 403, and discard late mutation success from the prior identity. [`docs/CONSOLE.md`](../group_07_project-main/docs/CONSOLE.md) now carries the role-transition table and real-browser gaps. `make test-frontend` passed 367/367 and `make test-system` 37/37; DOM/fake-server evidence only, with no live browser or hardware acceptance claimed.

<a id="ui03"></a>

- [x] **UI03 · Trace configured flags to actual panels** · P1 · No preceding task
  - **Open** — [`src/main.cpp`](../group_07_project-main/src/main.cpp) → `usb_ncm_configured` · [`web/console_status.js`](../group_07_project-main/web/console_status.js) → `refreshFast` · [Short card](AGENT-TASKS-2026-12-19.md#ui03)
  - **Baseline** — `node --test tests/console_ui.test.cjs`
  - **Implement** — Follow `src/main.cpp` into `web/console_status.js`, `web/bmc_monitoring.js`, `web/thermal_camera.js` and Hub settings. Inventory each flag and consumer in `docs/CAPABILITIES.md`. Distinguish status indicators from settings that must stay reachable when off.
  - **First step** — For each returned capability record the backend predicate, payload key, first UI reader, affected control and display when unconfigured. Mark keys with no reader explicitly. Separate visibility of setup links from availability of actions.
  - **Check the result** — Feed a missing key, false, true with a disconnected device and true with fresh telemetry. Compare the visible explanation and enabled controls for each. A true configuration alone must never paint a connected device.
  - **Verify** — Search for actual readers of `usb_ncm`, `agent`, `wireguard`, `iscsi` and `bmc`. Add frontend fixtures for missing, false, true and contradictory live health. `make test-frontend`.
  - **Write up** — Flag-to-panel table and a list of observed omissions.
  - **Result · 2026-12-19** — [Issue #69](https://github.com/ShadoHax/ie421fa26/issues/69) records the nine backend predicates, direct readers and seven omissions in [`docs/CAPABILITIES.md`](../group_07_project-main/docs/CAPABILITIES.md). Browser fixtures cover missing, false, true without observed health and true with fresh health. UI04 and R03 remain open.

<a id="ui04"></a>

- [x] **UI04 · Refresh capability-driven controls** · P1 · After [UI02](#ui02), [UI03](#ui03)
  - **Open** — [`web/console_status.js`](../group_07_project-main/web/console_status.js) → `refreshSlow` · [`tests/console_ui.test.cjs`](../group_07_project-main/tests/console_ui.test.cjs) · [Short card](AGENT-TASKS-2026-12-19.md#ui04)
  - **Baseline** — `node --test tests/console_ui.test.cjs`
  - **Implement** — Wire the missing consumers from UI03 in `web/console_status.js`, `web/overview.js` and the relevant panel module. Re-read after profile/settings change and on page return. Do not imply physical enumeration or a valid tunnel from configuration alone.
  - **First step** — Pick one missing reader from UI03. Capture selection and request generation before fetching. Recompute that panel from the latest accepted capability, role and runtime health. Invalidate on page return and settings save.
  - **Check the result** — Start slow response A, complete newer B with the feature disabled, then resolve A. A must leave B unchanged. Reject the next fetch and require an unknown indicator with a reachable setup route.
  - **Verify** — `make test-frontend test-system`. Flip states in the same tab, issue an older delayed reply and fail the refresh. No stale action or permanently hidden setup route.
  - **Write up** — Before/after panel states and real-browser cases for R03.

<a id="ui05"></a>

- [x] **UI05 · Exercise signed WHEP from the browser path** · P1 · After [UI01](#ui01)
  - **Offline evidence** — [#189](https://github.com/ShadoHax/ie421fa26/issues/189) · `codex/189-whep-proxy`. Loopback Caddy with the production auth module and a test-only clock returned 200 on issuance, 201 on cookie-free HDMI and 401 on missing, wrong-path or expired tokens with no offer delivered. A live cookie still worked after expiry. Install Caddy to run this fixture. Actual streaming remains R03.
  - **Open** — [`src/auth.cpp`](../group_07_project-main/src/auth.cpp) → `video_token_allows` · [`tests/test_kvm_api.py`](../group_07_project-main/tests/test_kvm_api.py) → `KvmApiTest` · [Short card](AGENT-TASKS-2026-12-19.md#ui05)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_kvm_api.KvmApiTest`
  - **Implement** — Use `config/Caddyfile`, `src/auth.cpp` and `tests/test_kvm_api.py` to build an isolated proxy-to-fixture test with a real generated token. Handle query forwarding, short expiry and cookie precedence without recording token text.
  - **First step** — Build the test around a loopback upstream counting offers. Issue a test token through the normal authenticated flow. Record only response codes and whether the intended offer arrived. Use a fixture clock to move past expiry.
  - **Check the result** — Send the same offer without cookies before and after expiry, then change the requested path. Only the valid request may reach the upstream. Check the chosen cookie precedence and scan logs for the synthetic token.
  - **Verify** — `make test-kvm-api test-integration` plus a loopback proxy test. Positive cookie-free offer reaches the fake media upstream, while an expired, wrong-path or missing token does not.
  - **Write up** — HTTP status at each hop and the remaining stream test.

<a id="ui06"></a>

- [x] **UI06 · Run a realistic recovery walkthrough** · P1 · No preceding task
  - **Open** — [`lab/README.md`](../group_07_project-main/lab/README.md) · [`tests/frontend/app.test.cjs`](../group_07_project-main/tests/frontend/app.test.cjs) · [Short card](AGENT-TASKS-2026-12-19.md#ui06)
  - **Baseline** — `node --test tests/frontend/app.test.cjs`
  - **Implement** — Use `lab/README.md` and a browser against the disposable lab. Add a reproducible fixture walkthrough under `lab/` for login, two-server focus, boot selection, diagnosis, Activity and logout. Disable external providers and physical side effects.
  - **First step** — Prepare machines A and B with deliberately different image names and events. Document the exact visible labels for sign-in, server focus, boot preview, diagnosis, history and sign-out. Stop before any real boot action.
  - **Check the result** — Hold A's response, switch focus to B and release A's response. B must retain its own image, event list and target label. Repeat at phone width by keyboard. An empty fleet needs a reachable setup action.
  - **Verify** — Repeat narrow and wide, keyboard only, slow response and empty fleet. Verify no legacy drawer dependency, stale selected server or cross-machine history. Run `make test-frontend`.
  - **Write up** — Screen-by-screen failures, viewport and redacted evidence.
  - **Partial result (December 19)**. [#190](https://github.com/ShadoHax/ie421fa26/issues/190) records the [Chromium walkthrough](../group_07_project-main/lab/RECOVERY-WALKTHROUGH.md) at 1366 x 900 and keyboard-only 390 x 844. Media, events, Activity and sign-out passed with synthetic data. A delayed diagnostic for A remained visible after selecting B, and empty fleet only showed configuration instructions. The Compose-backed repeat and R03 remain open.
  - **Recheck (December 20)**. [UI06 recheck #253](https://github.com/ShadoHax/ie421fa26/issues/253): Chromium at desktop and keyboard-only phone widths confirmed automatic drive refresh on server focus, rejection of late diagnostic evidence, and keyboard access to empty-fleet setup. Compose-backed and R03 acceptance remain open.

<a id="ui07"></a>

- [x] **UI07 · Exercise upload failure and cleanup** · P1 · After [UI01](#ui01)
  - **Open** — [`tests/test_upload.py`](../group_07_project-main/tests/test_upload.py) → `check_control_responsiveness` · [`tests/test_upload.py`](../group_07_project-main/tests/test_upload.py) → `UploadTests` · [Short card](AGENT-TASKS-2026-12-19.md#ui07)
  - **Baseline** — `make test-upload`
  - **Implement** — In `tests/test_upload.py` cover loss of client, low disk and a second queued request while status polls continue. Use disposable directories and the existing loopback server. Keep the optional stress test explicit.
  - **First step** — Reuse the worker-delay harness and a disposable storage error fixture. Start A, queue B, disconnect A and poll the health and control endpoints during cleanup. Simulate full storage with a fixture error, never by filling a real drive.
  - **Check the result** — Check B's digest, failed A's missing final file, zero leftover partials and one audit result each. Before the large variant check `df -h /path/to/scratch` and confirm Python's actual temporary directory on the same volume.
  - **Verify** — `make test-upload test-integration` then `make test-upload STRESS_MIB=2048` if space permits. Verify bounded memory, no orphan partial file, continued polling and one audit result per attempt.
  - **Write up** — Peak usage, maximum poll delay and skipped size.
  - **Result · 2026-12-19** — [Issue #86](https://github.com/ShadoHax/ie421fa26/issues/86) extends `tests/test_upload.py` with concurrent disconnect + polling + audit, 4-slot disconnect + `503` queued retry + polling + audit, and simulated storage-full (`RLIMIT_FSIZE`/`EFBIG` -> `507`) + concurrent upload + polling + audit. Verified `make test-upload` (55/55 OK, 1 skipped: `STRESS_MIB=2048`; adapter 3/3 OK; peak RSS `3.8 MiB`, max poll delay `1.5 ms` HTTP / `0.4 ms` WS across 27–54 polls; `/tmp` had `945G` free) plus full WSL hook `test-integration`.

<a id="con"></a>

## CON · BMC consoles, snapshots and per-server control

*Acceptance route · #4 reserved, R04–R05*

<a id="con01"></a>

- [x] **CON01 · Reconcile PR #20 with the current viewer** · P0 · No preceding task
  - **Open** — [`web/bmc-console.html`](../group_07_project-main/web/bmc-console.html) · [`tests/frontend/bmc_console.test.cjs`](../group_07_project-main/tests/frontend/bmc_console.test.cjs) · [Short card](AGENT-TASKS-2026-12-19.md#con01)
  - **Baseline** — `node --test tests/frontend/bmc_console.test.cjs`
  - **Implement** — **Existing #4 owner only.** Compare `098fc76` with main in `web/bmc-console.html` and `tests/frontend/bmc_console.test.cjs`. Preserve main's partial-frame report and timeout diagnostic. Allow a visibly painted first session without marking a partial canvas complete. Keep reconnect buffering until a complete frame.
  - **First step** — Have the #4 owner extract four ordered viewer events into the existing browser fake. Track first paint, complete image, reconnect generation and timeout separately. Compare the listener changes at `098fc76` against current main before porting a line.
  - **Check the result** — Play partial paint, a second small update, disconnect, then a partial reconnect frame. Initial local motion may show. Neither partial frame may publish a complete screenshot. Only a full frame for the new connection may release its buffer.
  - **Verify** — `node --test tests/frontend/bmc_console.test.cjs tests/frontend/app.test.cjs tests/console_ui.test.cjs`. Fresh partial-only stream, blank timeout, old buffer, sleep/wake and full replacement must each have distinct results.
  - **Write up** — Conflict resolutions and the separate predicates for visible video and shareable frames.
  - **Result · 2026-12-19** — [PR #20](https://github.com/ShadoHax/ie421fa26/pull/20), integrated under [#67](https://github.com/ShadoHax/ie421fa26/issues/67), preserves the partial diagnostic and reconnect buffer while activating fresh painted video. The three focused frontend suites passed 111 tests. Read the [dated reconciliation](X10-LIVE-VERIFICATION-2026-12-18.md#offline-reconciliation-2026-12-19); R04 remains open with the #4 owner.

<a id="con02"></a>

- [x] **CON02 · Validate viewer identity behind the embedded console** · P0 · After [CON01](#con01)
  - **Open** — [`web/app.js`](../group_07_project-main/web/app.js) · [`tests/frontend/bmc_console.test.cjs`](../group_07_project-main/tests/frontend/bmc_console.test.cjs) · [Short card](AGENT-TASKS-2026-12-19.md#con02)
  - **Baseline** — `node --test tests/frontend/bmc_console.test.cjs`
  - **Implement** — Coordinate with #4 before touching `web/app.js` or `web/bmc-console.html`. Simulate two eligible machines with no default. Exercise server picker, pending readiness, same-target takeover, denied newcomer, expiry and return to the first tab.
  - **First step** — Give two tabs different fake server IDs and connection handles. Capture the selected target at request creation and validate both it and the handle before consuming readiness, takeover or close callbacks.
  - **Check the result** — Resolve A's readiness after the picker has switched to B. Reject a newcomer on B, expire A and let the incumbent B publish another frame. Check the visible name, active handle and absence of any message sent to A.
  - **Verify** — `make test-bmc-video test-frontend`. A late 503 must not move selection. Invalid admission cannot displace an existing viewer. Distinct targets remain independent. Verify browser path at R04.
  - **Write up** — Event sequence with labels, access state and clear owner of remaining live checks.

<a id="con03"></a>

- [x] **CON03 · Exercise frame invalidation through every reader** · P1 · After [CON01](#con01)
  - **Offline evidence** — [#186](https://github.com/ShadoHax/ie421fa26/issues/186) · `codex/186-frame-invalidation`. A1 and B1 stay separate across reversed writes. After 40 s both agent frames expire and previews retain their age. B2 alone resumes at age zero. Browser fixtures cover sleep during encoding, disconnect and takeover. R04 remains open.
  - **Open** — [`services/kvm-hub/hub.py`](../group_07_project-main/services/kvm-hub/hub.py) → `store_console_frame` · [`tests/test_snapshots.py`](../group_07_project-main/tests/test_snapshots.py) → `HubSnapshotTest` · [Short card](AGENT-TASKS-2026-12-19.md#con03)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_snapshots.HubSnapshotTest`
  - **Implement** — Extend `tests/test_hub_gateway.py` and `tests/test_snapshots.py` with interleaved named frames, target switch during encoding, sleep for 40 seconds, disconnect, takeover and wake. Compare frame share, dashboard preview and agent freshness.
  - **First step** — Make A and B return distinguishable synthetic image bytes. Pause A's encoder just before upload, invalidate its session and store B. Inspect the frame returned by each dashboard, snapshot and agent reader using an injected clock.
  - **Check the result** — Release A's upload, advance 40 seconds and ask each reader again. A cannot replace B or reset its freshness timestamp. Require stale or unavailable until a valid frame from the current viewer arrives.
  - **Verify** — `make test-hub-gateway test-snapshots test-screen-read`. No old image becomes fresh by resending. Reverse upload order and verify no wrong-target publication or temporary file leak.
  - **Write up** — Frame source, generation and age at every transition.

<a id="con04"></a>

- [x] **CON04 · Finish bridge reload edge cases** · P1 · No preceding task
  - **Open** — [`services/kvm-bmc-video/main.py`](../group_07_project-main/services/kvm-bmc-video/main.py) · [`tests/test_bmc_video.py`](../group_07_project-main/tests/test_bmc_video.py) → `ReloadTest` · [Short card](AGENT-TASKS-2026-12-19.md#con04)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_video.ReloadTest`
  - **Implement** — Use `services/kvm-bmc-video/main.py` and `tests/test_bmc_video.py`. Cover a viewer during unrelated reload, access narrowing, password-file rotation and zero-target idle to first eligible target. Preserve last-good behavior on malformed config.
  - **First step** — Reuse the test bridge with one live A viewer and a mutable fake target store. Apply an unrelated B edit, access reduction for A, credential rotation at an unchanged filename and a malformed replacement as distinct steps.
  - **Check the result** — Count accepted sessions and closes after every step. B's edit must preserve A. Reduced access cannot retain input. A bad reload must not erase the last valid set. Zero eligible targets should later recover without a service restart.
  - **Verify** — `make test-bmc-video` with a real loopback WebSocket dependency. Verify revoked input stops, unaffected session survival, correct reconnect credentials and idle readiness. No secret in output.
  - **Write up** — Session continuity results and hardware observations still owed under #2.

<a id="con05"></a>

- [x] **CON05 · Verify bounded serial sessions across host changes** · P1 · No preceding task
  - **Open** — [`services/kvm-hub/hub.py`](../group_07_project-main/services/kvm-hub/hub.py) → `serial_api` · [`tests/test_serial_api.py`](../group_07_project-main/tests/test_serial_api.py) → `SerialTest` · [Short card](AGENT-TASKS-2026-12-19.md#con05)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_serial_api.SerialTest`
  - **Implement** — Trace `services/kvm-mcp/sol.py`, `services/kvm-hub/hub.py` and `web/serial.js`. Add stale selection, endpoint replacement, revoked role after panel open, truncation, busy and timeout tests. Retain explicit one-shot input confirmation and no takeover.
  - **First step** — Inject a SOL adapter that records endpoint, bounded output and input count. Start a read on A, replace A's endpoint or select B before completion. Recheck current role and confirmation at dispatch and make cleanup idempotent.
  - **Check the result** — Late text from A cannot populate B. A busy adapter must leave the incumbent alone. Check explicit truncation, one close on timeout and no send after revocation. An approved one-shot input is sent exactly once.
  - **Verify** — `make test-hub-gateway test-bmc-mcp` and `node --test tests/serial_ui.test.cjs`. No prior host text survives selection. Busy session remains with its owner.
  - **Write up** — SOL read versus input authorization and exact R05 evidence needed.

<a id="con06"></a>

- [x] **CON06 · Check server power independently of the sidecar** · P1 · After [UI01](#ui01)
  - **Open** — [`services/kvm-hub/hub.py`](../group_07_project-main/services/kvm-hub/hub.py) → `dispatch` · [`tests/test_hub_gateway.py`](../group_07_project-main/tests/test_hub_gateway.py) → `HubApiTest` · [Short card](AGENT-TASKS-2026-12-19.md#con06)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_hub_gateway.HubApiTest`
  - **Implement** — Test `bmc/<server>/power` handling in `services/kvm-hub/hub.py` and selected controls in `web/servers.js`. Confirm target identity, fresh role, exact typed name and access before dispatch. Keep sidecar permission independent.
  - **First step** — Set up A as read-only, B as controllable and the global sidecar with the opposite policy. Record every invocation of the fake driver. Resolve the selected ID and compare the confirmation to the resolved name immediately before dispatch.
  - **Check the result** — Submit the wrong name, a stale role, the correct name on A and finally an authorized B request. Expect a single B invocation. Compare target, outcome and actor in the audit records without including a credential.
  - **Verify** — `make test-hub-gateway` and `node --test tests/servers_focus_ui.test.cjs`. Use swapped endpoints, target read-only, revoked actor, stale confirmation and a lost reply. Verify one dispatch at most and accurate audit.
  - **Write up** — Per-target versus sidecar results. No live actuation.
  - **Result · 2026-12-19** — [#103](https://github.com/ShadoHax/ie421fa26/issues/103) requires the Servers-page operator to type the exact target name before power dispatch, keeps `{server, host, action, endpoint}` bound to the current target and proves explicit per-target access independent of the legacy sidecar. Offline fixtures cover a wrong typed name, a stale role, read-only target A, a swapped endpoint, authorized target B and a lost reply: no negative case invokes the driver, while the success and lost reply are audited with actor, target and outcome and without credentials. `make test-hub-gateway` passed 169 tests and `node --test tests/servers_focus_ui.test.cjs` passed 16. No live actuation.

<a id="con07"></a>

- [ ] **CON07 · Expose bounded native VGA keyboard input through MCP** · P1 · After [CON04](#con04)
  - **Open** - [ATEN bridge](../group_07_project-main/services/kvm-bmc-video/main.py), [MCP server](../group_07_project-main/services/kvm-mcp/server.py), [keyboard transport](../group_07_project-main/services/kvm-mcp/vga_input.py), [short card](AGENT-TASKS-2026-12-19.md#con07).
  - **Baseline** - `PYTHONPATH=tests python3 -m unittest -v test_bmc_video.KeyboardInputTest test_bmc_mcp.VgaKeyboardMcpTest`.
  - **Implement** - One root-only local socket in the existing bridge, shared per-target admission, current endpoint and access checks before every keystroke, no arbitrary wire frames and no takeover. Redact text; expose delivery, not host execution.
  - **Verify** - `make test-bmc-video test-bmc-mcp test-hub-gateway` plus full staged hook. Mock the ATEN handshake, shifted characters, interrupted key release, read-only and busy denial, endpoint changes, and non-root peer. Keep R05 hardware verification open until a fresh screen shows the benign key effect.
  - **Write up** - [#286](https://github.com/ShadoHax/ie421fa26/issues/286) candidate focused native Windows suite passed 21 tests. WSL and activation remain gated; do not claim Live.

<a id="con08"></a>

- [x] **CON08 · Exercise /bmc-vnc through a real loopback WebSocket client** · P0 · After [CON04](#con04)
  - **Open** — [`tests/test_bmc_video.py`](../group_07_project-main/tests/test_bmc_video.py) → `ServedConsoleClientTest` · [`services/kvm-bmc-video/main.py`](../group_07_project-main/services/kvm-bmc-video/main.py) → `main` and `bridge` · [`../.github/workflows/tests.yml`](../.github/workflows/tests.yml) · [Short card](AGENT-TASKS-2026-12-19.md#con08)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_video.ServedConsoleClientTest`
  - **Implement** — Start the bridge's `main()` through the real `websockets.asyncio.server` on port zero. Apart from port-zero/capture wiring around the real server constructor, patch only configuration, session status, the web login and the BMC iKVM dial; redirect that dial to a loopback fake BMC without touching the WebSocket client's own TCP stack. Connect `websockets.asyncio.client` to `/bmc-vnc?server=x9-lab` with the binary subprotocol, matching Origin/Host and a test session cookie, then complete the RFB/ATEN exchange through real frames. In `../.github/workflows/tests.yml` require both asyncio client/server imports and name the test class explicitly.
  - **First step** — Capture the real server object while substituting only port zero. Use a non-loopback configured BMC host and a module-local asyncio proxy whose single behavioral change is to redirect `(that host, 5900)` to the fake BMC's ephemeral loopback listener.
  - **Check the result** — The client must receive `RFB 003.008\n`, security type 0x10, the 24-byte challenge, the accepted result plus ServerInit and screen bytes as binary frames. The fake BMC must receive the client version, 0x10, substituted padded token credentials rather than the 48-byte placeholder, absolute-mouse setup and browser input. Close code 1000, an empty server connection set, an ended fake BMC session and no new unfinished tasks are the cleanliness control.
  - **Verify** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_video.ServedConsoleClientTest` with a reviewed websockets release. Assert the version, security-type and challenge exchange, credential substitution, accepted result plus ServerInit, binary browser-visible frames, input relay, clean close and no connection or task leak. Confirm a missing dependency fails the CI preflight rather than green-skipping.
  - **Write up** — [#322](https://github.com/ShadoHax/ie421fa26/issues/322) · Offline only. Under WSL with `websockets` 13.1 the new client test passed 1/1 in five consecutive runs on Python 3.10.12 and Python 3.12.16 and passed with `ServedReadinessTest` plus the CON07 keyboard fixtures (9/9 combined) on both interpreters; the dependency-free `python3 -S` import probe failed with `ModuleNotFoundError` as required. No hardware, deployment or live action.

<a id="vid"></a>

## VID · Capture, video health and interpretation

*Acceptance route · W08, R03, R10*

<a id="vid01"></a>

- [x] **VID01 · Distinguish remote video from local camera discovery** · P1 · No preceding task
  - **Open** — [`src/main.cpp`](../group_07_project-main/src/main.cpp) · [`tests/test_video_health.py`](../group_07_project-main/tests/test_video_health.py) → `VideoHealthTest` · [Short card](AGENT-TASKS-2026-12-19.md#vid01)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_video_health.VideoHealthTest`
  - **Implement** — In `src/main.cpp` preserve `capture_device` as the local hardware observation. Add an explicit configured capture mode and independently report heartbeat freshness. Use a trusted setting available to the web process, with a documented unknown state. Update the API contract.
  - **First step** — Trace the response containing `capture_device`. Make a table of local probe result, configured source, age of last complete frame and source of that information. Add explicit mode and freshness fields at the response boundary and retain the old field type.
  - **Check the result** — Test no local device plus fresh remote frames, local device plus stale heartbeat, and missing configuration. The first can be healthy, the second stale and the third unknown. Old clients must still parse the payload.
  - **Verify** — `make test-agent-observation test-video-health test-video-snapshot`. Remote fresh with zero local devices, local device with zero frames, missing config and stale heartbeat must be distinguishable.
  - **Write up** — JSON fixtures, config source and compatibility behavior.
  - **Result · 2026-12-19** — [#100](https://github.com/ShadoHax/ie421fa26/issues/100) adds `capture_mode`/`capture_mode_state` and `frame_freshness` to video health while preserving the boolean `ok`, number-or-null `last_frame_age_s` and boolean `hardware.capture_device`. The trusted mode comes from `KVM_CAPTURE_MODE` or `/etc/kvm/capture-hub.env`; missing or invalid configuration is explicit `unknown`. Offline fixtures distinguish fresh remote frames with no local device, a local device with missing or stale heartbeat, missing/invalid configuration and untrusted frame age. `make test-agent-observation test-video-health test-video-snapshot` passed 2+2+1 tests. No deployment or live capture acceptance is claimed.

<a id="vid02"></a>

- [x] **VID02 · Keep valid remote capture selectable** · P1 · After [VID01](#vid01), [UI04](#ui04)
  - **Open** — [`web/video_link.js`](../group_07_project-main/web/video_link.js) · [`tests/frontend/app.test.cjs`](../group_07_project-main/tests/frontend/app.test.cjs) · [Short card](AGENT-TASKS-2026-12-19.md#vid02)
  - **Baseline** — `node --test tests/frontend/app.test.cjs`
  - **Implement** — In `web/app.js`, `web/overview.js` and `web/console_status.js` replace use of local device absence as proof that all capture is absent. Preserve explicit BMC selection and refuse HID for an unrelated mapped host.
  - **First step** — Find each selector that rejects capture solely on the local device flag. Route one selector through a pure eligibility function taking mode, freshness, target mapping and the user's explicit choice. Reuse it for the overview badge.
  - **Check the result** — With fresh remote video mapped to A and no local device, show A's picture. Select B and assert no A input is enabled. Switch back while BMC is explicitly selected and require that choice to survive a poll.
  - **Verify** — `make test-frontend` with two BMCs and remote-only capture. Show fresh, stale, recovering, unlinked and unavailable states without a misleading no-camera warning.
  - **Write up** — Picker and fallback behavior across all five states.

<a id="vid03"></a>

- [x] **VID03 · Remove accidental open publishing in remote mode** · P1 · No preceding task
  - **Open** — [`scripts/start_stream.sh`](../group_07_project-main/scripts/start_stream.sh) · [`tests/test_capture_receiver.py`](../group_07_project-main/tests/test_capture_receiver.py) → `StartScriptTest` · [Short card](AGENT-TASKS-2026-12-19.md#vid03)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_capture_receiver.StartScriptTest`
  - **Implement** — Review `config/mediamtx-remote.yml`, `config/capture-hub.env.example` and `scripts/start_stream.sh`. Propose an explicit allowlist requirement with a migration note. Keep local mode unchanged. Validate input before starting the remote receiver.
  - **First step** — Exercise the script's environment using its stand-in executable. Make missing remote publisher configuration produce a clear refusal before process launch, document how to populate it on upgrade and keep the generated receiver reader scope intact.
  - **Check the result** — Record invocation count for absent, whitespace, malformed and allowed lists. Only the valid remote list starts the receiver. Local mode must still start. Record a platform skip separately from the real receiver's accept and deny evidence.
  - **Verify** — `make test-capture-receiver`. Empty, whitespace, malformed, approved and unapproved publishers. Check loopback reader still works. Confirm behavior with the shipped MediaMTX version on supported lab architecture.
  - **Write up** — What changed from warning-only behavior and the migration prerequisite.
  - **Offline result / Blocker · 2026-12-19** — [Issue #61](https://github.com/ShadoHax/ie421fa26/issues/61) (`d31a58b` / `d130fca`) merged fail-closed `KVM_CAPTURE_NODE_IP` allowlist validation and migration docs (`make test-capture-receiver` on `1aeed44`: 7 tests, 6 pass, 1 platform skip on x86_64). Kept unchecked: shipped `bin/mediamtx` v1.15.3 is ARM `aarch64`, so real-binary accept/deny verification requires supported ARM lab architecture.

<a id="vid04"></a>

- [x] **VID04 · Exercise a stalled remote publisher** · P1 · After [VID03](#vid03)
  - **Open** — [`scripts/remote_snapshot_loop.sh`](../group_07_project-main/scripts/remote_snapshot_loop.sh) · [`tests/test_video_snapshot.py`](../group_07_project-main/tests/test_video_snapshot.py) → `VideoSnapshotTest` · [Short card](AGENT-TASKS-2026-12-19.md#vid04)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_video_snapshot.VideoSnapshotTest`
  - **Implement** — Use `scripts/remote_snapshot_loop.sh`, `scripts/capture_node_start.sh` and `tests/test_capture_receiver.py` with a disposable stream. Interrupt mid-frame, restart the publisher, swap timing and reconnect. Keep heartbeat tied to completed frames.
  - **First step** — Substitute a frame producer that writes a complete A, a truncated B, pauses past the freshness window and exits. Keep image publication atomic. Advance the heartbeat only after validation and successful replacement.
  - **Check the result** — Check the digest and timestamp after every event. Incomplete B cannot refresh A or expose a partial file. A valid C after reconnect must advance both. Stop the fixture and check that no child writer survives.
  - **Verify** — `make test-capture-receiver test-video-health test-video-snapshot test-monitor`. Stale frame must stop serving, trigger a single alert, and recover with a new image. Measure the stale interval against T6.
  - **Write up** — Timeline of heartbeat, snapshot response and alert clearance.

<a id="vid05"></a>

- [x] **VID05 · Separate screen-reading availability from accuracy** · P1 · No preceding task
  - **Open** — [`evaluation/screen_replay.py`](../group_07_project-main/evaluation/screen_replay.py) → `metrics` · [`tests/test_screen_replay.py`](../group_07_project-main/tests/test_screen_replay.py) · [Short card](AGENT-TASKS-2026-12-19.md#vid05)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_screen_replay`
  - **Implement** — Extend `evaluation/screen_replay.py` and `tests/test_screen_replay.py` with per-state counts for local, saved response, invalid reply and abstention. Keep digest pairing strict. Do not invoke a remote model by default.
  - **First step** — Create four records covering a confident local classification, an abstention, a saved reply matching its frame digest and malformed saved data. Track total, attempted, classified and correct separately per source and screen state.
  - **Check the result** — Recompute coverage over eligible frames and accuracy over classified frames by hand. All-abstain must show zero coverage and undefined conditional accuracy. Swapping two digests must never score another frame's answer.
  - **Verify** — `make test-screen-read` and `python3 evaluation/screen_replay.py`. Reproduce the 12-frame local baseline. Check missing, duplicate and unrelated saved replies separately.
  - **Write up** — Counts by state, coverage and denominator. No claim about real VLM performance.

<a id="vid06"></a>

- [x] **VID06 · Validate consent and source selection for screen reads** · P1 · After [CON03](#con03), [VID05](#vid05)
  - **Offline evidence** — [#188](https://github.com/ShadoHax/ie421fa26/issues/188) · `codex/188-screen-consent`. Source and permission checks precede cache lookup. Synthetic identical screens stay isolated by target, mapping, actual source and settings. Local checks make zero provider calls. See docs/SCREEN-READING.md for the pending R10 sampling procedure.
  - **Open** — [`services/kvm-hub/screen_read.py`](../group_07_project-main/services/kvm-hub/screen_read.py) → `grab` · [`web/screen_read.js`](../group_07_project-main/web/screen_read.js) → `readNow` · [Short card](AGENT-TASKS-2026-12-19.md#vid06)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_screen_read`
  - **Implement** — In `services/kvm-hub/screen_read.py` and `web/screen_read.js` trace the selected server, browser frame, preview and capture fallback. Add fixtures for unlinked capture, stale generation, provider off, blank screen and cached result.
  - **First step** — Instrument the fake provider with a call counter and seed a recognizable frame per source. Resolve the chosen host, allowed source and current consent before looking up a cached answer. Bind a hit to that host, frame and settings.
  - **Check the result** — Test an unmapped remote source, sleeping screen, revoked consent, changed target and repeated identical frame. None may reuse another target's reading. Local-only cases make zero provider calls and no image appears in the audit.
  - **Verify** — `make test-screen-read test-hub-gateway` and `node --test tests/screen_read_ui.test.cjs`. Assert zero provider calls when disallowed and no raw screen text in audit.
  - **Write up** — Source precedence and safe R10 sampling protocol.

<a id="med"></a>

## MED · Image boot and virtual media

*Acceptance route · R04, R07*

<a id="med01"></a>

- [x] **MED01 · Preserve boot rollback under uncertain power** · P0 · No preceding task
  - **Open** — [`services/kvm-hub/hub.py`](../group_07_project-main/services/kvm-hub/hub.py) → `boot_virtual_media_locked` · [`tests/test_hub_gateway.py`](../group_07_project-main/tests/test_hub_gateway.py) → `FakeBootMedia` · [Short card](AGENT-TASKS-2026-12-19.md#med01)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_hub_gateway.HubApiTest.test_booting_virtual_media_from_the_servers_page`
  - **Implement** — Extend `tests/test_bmc_vmedia.py` and hub boot tests around `services/kvm-hub/hub.py`. Use both already-on and off states, a competing request, mount error, flag error and lost power response. Preserve the boot lock and exact original attachment.
  - **First step** — Log the fake calls in order around `boot_lock`, snapshot, mount, one-shot flag, power and `rollback_boot`. Start with an already attached different image. Inject one exception at each phase and hold a second request until the first resolves.
  - **Check the result** — Before power dispatch require restoration of exactly what changed. After a lost power response require an explicit uncertain outcome, no second reset and no speculative eject. Verify the lock is released and the final evidence names the failing phase.
  - **Verify** — `make test-bmc-mcp test-hub-gateway`. Assert 409 for contention, safe reversal before dispatch and no eject or repeat reset after ambiguous dispatch.
  - **Write up** — Ordered call trace and unknown-state reconciliation steps.
  - **Offline result · 2026-12-19** — [Issue #29](https://github.com/ShadoHax/ie421fa26/issues/29) (`97192e0` / `f094976`), re-verified on `1aeed44`: WSL `make test-bmc-mcp` (179/179) and `make test-hub-gateway` (168/168) passed with 0 skips. Offline/fakes only; [R04](REMOTE-ACCEPTANCE-2026-12-19.md#r04)/[R07](REMOTE-ACCEPTANCE-2026-12-19.md#r07) live acceptance remains open.

<a id="med02"></a>

- [x] **MED02 · Explain boot phase and restoration to the operator** · P1 · After [MED01](#med01)
  - **Open** — [`web/bmc_vmedia.js`](../group_07_project-main/web/bmc_vmedia.js) · [`web/vmedia.js`](../group_07_project-main/web/vmedia.js) · [`web/vmedia_boot_evidence.js`](../group_07_project-main/web/vmedia_boot_evidence.js) · [`tests/vmedia_boot_fixtures.cjs`](../group_07_project-main/tests/vmedia_boot_fixtures.cjs) · [Short card](AGENT-TASKS-2026-12-19.md#med02)
  - **Baseline** — `node --test tests/vmedia_ui.test.cjs tests/bmc_vmedia_ui.test.cjs`
  - **Implement** — In `web/vmedia.js`, `web/bmc_vmedia.js` and the shared `web/vmedia_boot_evidence.js` presenter use actual API phase/error fields. Show selected server, image and one-time-or-persistent intent before confirmation. Separate command evidence, unknown boot result and restoration outcome. Avoid automatic retries.
  - **First step** — Capture sanitized fake responses from MED01 as browser fixtures. Map phase, command disposition and restoration result separately. Bind confirmation to the machine and image that were displayed, then discard callbacks after selection changes.
  - **Check the result** — Simulate accepted command with unknown boot and a separate restoration failure. Assert both messages stay visible, no boot-success badge appears and repeated renders cause exactly one submission.
  - **Verify** — `node --test tests/vmedia_ui.test.cjs tests/bmc_vmedia_ui.test.cjs`. Simulate double-click, focus switch, accepted-but-unknown boot, partial rollback, restoration failure and lost response. Require fresh state before any retry.
  - **Write up** — Text and enabled actions in each phase.

<a id="med03"></a>

- [x] **MED03 · Test generation-specific media reporting** · P1 · No preceding task
  - **Open** — [`services/kvm-mcp/vmedia.py`](../group_07_project-main/services/kvm-mcp/vmedia.py) · [`tests/test_bmc_vmedia.py`](../group_07_project-main/tests/test_bmc_vmedia.py) → `X10OemVirtualMediaTest` · [Short card](AGENT-TASKS-2026-12-19.md#med03)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_vmedia.X10OemVirtualMediaTest`
  - **Implement** — In `services/kvm-mcp/aten_web.py` and `vmedia.py` within that directory, add redacted fixtures for X9 device numbering, X10 redirected reads, absent OEM resources and a valid Redfish path. Keep source allowlisting and method labels.
  - **First step** — Reuse the three fake session families. Build equivalent attached and empty states using each native slot identifier. Preserve the original identifier and reporting method during normalization so a subsequent read queries the same device.
  - **Check the result** — Make one OEM response omit a field and one return a redirect without final state. Render uncertainty without guessing that the drive is empty. Assert no mutation on a status call and no fetch for an unapproved image source.
  - **Verify** — `make test-bmc-mcp`. Check inserted, empty, contradictory or unavailable state and disallowed share. Never report a CGI acknowledgement alone as OS boot.
  - **Write up** — Per-generation detection and fallback matrix.

<a id="med04"></a>

- [x] **MED04 · Test a second vendor without promising console support** · P2 · After [MED03](#med03)
  - **Open** — [`services/kvm-mcp/dell.py`](../group_07_project-main/services/kvm-mcp/dell.py) · [`tests/test_bmc_fallbacks.py`](../group_07_project-main/tests/test_bmc_fallbacks.py) → `SecondVendorTest` · [Short card](AGENT-TASKS-2026-12-19.md#med04)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_fallbacks.SecondVendorTest`
  - **Implement** — Use `services/kvm-mcp/dell.py`, `redfish.py` and `tests/test_bmc_fallbacks.py` for a sanitized non-Supermicro fixture. Exercise discovery, power state, inventory, SEL and media capability selection. Leave unsupported console dialects unavailable.
  - **First step** — Feed discovery a fixture containing a system member, manager member, one event and no compatible console endpoint. Follow only supplied resource links and retain source labels on fallback reads.
  - **Check the result** — Remove the media collection, then return a malformed member. Each time power and inventory remain readable, media is unavailable with a reason, no ATEN session is attempted and the fake request log contains only intended reads.
  - **Verify** — `make test-bmc-mcp test-bmc-video`. No ATEN traffic to a configured incompatible driver. Missing links degrade one capability only.
  - **Write up** — Supported methods, unsupported rows and physical vendor needed for acceptance.
  - **Result · 2026-12-19** — [#105](https://github.com/ShadoHax/ie421fa26/issues/105) adds a sanitized Dell-like fixture with one system, one manager and one SEL event. Discovery selects the Dell driver without a console endpoint; unreachable IPMI now falls back to Redfish inventory as it already did for power, sensors and SEL, with Redfish inventory/log reads labeled `source: "redfish"` and hardware profiles preserving that label instead of misclassifying the fallback as FRU. Standard media keeps the collection-supplied `CD` identity without reading system-owned media unnecessarily; a missing collection is unsupported and a malformed member is unavailable while power, inventory and SEL remain readable. The incompatible driver produces zero ATEN logins or sessions. `make test-bmc-mcp` passed 185 tests, `make test-bmc-video` passed 107 and `test_hardware_profile` passed 32. No physical non-Supermicro vendor actuation or acceptance is claimed.

<a id="boot"></a>

## BOOT · Catalog, PXE and RAM rescue

*Acceptance route · W05–W06, R06–R07*

<a id="boot01"></a>

- [x] **BOOT01 · Prove boot selection and audit semantics** · P1 · No preceding task
  - **Open** — [`src/netboot.cpp`](../group_07_project-main/src/netboot.cpp) → `build_menu` · [`tests/test_netboot_api.py`](../group_07_project-main/tests/test_netboot_api.py) → `NetbootApiTest` · [`tests/test_netboot_toggle_api.py`](../group_07_project-main/tests/test_netboot_toggle_api.py) → `NetbootToggleApiTest` · [`evaluation/boot_cost.py`](../group_07_project-main/evaluation/boot_cost.py) · [`tests/test_boot_cost.py`](../group_07_project-main/tests/test_boot_cost.py) → `BootCostTest` · [`tests/test_boot_asset_server.py`](../group_07_project-main/tests/test_boot_asset_server.py) → `BootAssetServerTest` · [Short card](AGENT-TASKS-2026-12-19.md#boot01)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_netboot_api.NetbootApiTest`
  - **Implement** — In `src/netboot.cpp` and `tests/test_netboot_api.py` trace catalog mutations, default selection and actual firmware fetch separately. Document which identity is observable at each stage. Never attribute an anonymous firmware GET to the last signed-in user.
  - **First step** — Use a fixture with two distinct catalog IDs. Record the events produced by adding an entry, choosing a default and serving the generated menu. Inspect the asset server separately for visibility of the eventual client fetch.
  - **Check the result** — Change the default from A to B and fetch the menu twice without a user session. The menu must reference B and neither anonymous fetch may create an authenticated selection event. Mark actual boot unobserved until independent evidence exists.
  - **Verify** — `make test-netboot test-netboot-toggle test-audit`. Change default, fail validation, disable, restore and fetch a fixture menu. Check actor/result and no collision with USB files.
  - **Write up** — Event examples for change, boot request and unknown client.

<a id="boot02"></a>

- [x] **BOOT02 · Close the utility-image recipe gaps** · P1 · No preceding task
  - **Open** — [`../plans/01-network-boot/README.md`](01-network-boot/README.md) · [`src/netboot.cpp`](../group_07_project-main/src/netboot.cpp) → `add_image` · [Short card](AGENT-TASKS-2026-12-19.md#boot02)
  - **Baseline** — `make test-netboot`
  - **Implement** — Write one boot recipe per Debian Live, memtest86+ and Clonezilla in `../plans/01-network-boot/`. Match loader mode, RAM dependency, approved source digest and success screen. If a format cannot be represented, specify the narrow catalog change before coding.
  - **First step** — Start with one approved image family. Draft the catalog entry from its actual extracted loader, kernel, initrd and arguments. Document which paths the current representation can express. Require a reviewed digest and a named stop screen before trying it.
  - **Check the result** — Render a menu from a disposable catalog and check every referenced asset exists. A missing initrd or incorrect loader mode blocks that recipe. Record reaching the menu separately from reaching the utility, without starting an install or clone.
  - **Verify** — Use `make test-netboot` with URL/chain/menu fixtures. Check unsupported firmware, absent assets and escape to normal disk. Keep installer, Live OS and utility evidence separate.
  - **Write up** — Three reproducible menu recipes and per-image R07 criteria.
  - **Result · 2026-12-19** — [Issue #87](https://github.com/ShadoHax/ie421fa26/issues/87) adds reproducible Debian Live, memtest86+, and Clonezilla recipes in [05-utility-image-recipes.md](01-network-boot/05-utility-image-recipes.md) (operator-supplied signed digests, firmware split, stop screens, narrow `src/netboot.cpp`/`boot_asset_server.py` catalog-gap spec, per-image R07 criteria) and `test_utility_recipe_ipxe_chains_and_missing_asset_gap` in `tests/test_netboot_api.py` (`make test-netboot` 47/47 OK, `make test-repo` 8/8 OK). Runtime `src/netboot.cpp` unchanged; R07 live boot remains open.

<a id="boot03"></a>

- [x] **BOOT03 · Exercise isolated mode and proxy coexistence rules** · P1 · After [NET02](#net02)
  - **Open** — [`scripts/netboot_setup.sh`](../group_07_project-main/scripts/netboot_setup.sh) · [`tests/test_netboot_setup.py`](../group_07_project-main/tests/test_netboot_setup.py) → `NetbootSetupTest` · [Short card](AGENT-TASKS-2026-12-19.md#boot03)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_netboot_setup.NetbootSetupTest`
  - **Implement** — In `scripts/netboot_setup.sh` and `tests/test_netboot_setup.py` use isolated interfaces and restricted proxy clients. Check ignored non-target clients, absent interface, wrong address, upstream DHCP, default route and disable/restore.
  - **First step** — Use the existing command recorder to compare generated DHCP and service arguments for isolated and proxy configurations. Add one permitted client, an unrelated peer and an interface carrying the default route.
  - **Check the result** — Drop the interface between validation and setup. Check that no broad responder starts and prior configuration is retained. On a valid proxy fixture only the intended client receives boot instructions and upstream addressing remains intact.
  - **Verify** — `make test-netboot-control test-netboot-toggle` plus `make test-netboot` for `test_netboot_setup`. No offer or public control route outside intended scope. Confirm ordinary wired fallback.
  - **Write up** — Offer and HTTP-listener matrix by interface and mode.
  - **Result · 2026-12-19** — [Issue #153](https://github.com/ShadoHax/ie421fa26/issues/153) adds the interface-lost fail-closed fixture and the `docs/NETBOOT-CONTROL.md` offer/listener matrix. Existing fixtures cover proxy target versus unrelated-peer handling, wrong/default-route/upstream-address preservation, disable/rollback, and local-disk fallback. Offline validation: `NetbootSetupTest` 23/23, `make test-netboot-control` 4/4, `make test-netboot-toggle` 1/1, and `make test-netboot` 48/48. No production network, isolated adapter, or live boot is claimed.

<a id="boot04"></a>

- [x] **BOOT04 · Trace rescue shell and boot timing** · P1 · No preceding task
  - **Open** — [`images/alpine-rescue/rescue.py`](../group_07_project-main/images/alpine-rescue/rescue.py) → `serial_parts` · [`images/alpine-rescue/tests/test_builder.py`](../group_07_project-main/images/alpine-rescue/tests/test_builder.py) → `BuilderTests` · [Short card](AGENT-TASKS-2026-12-19.md#boot04)
  - **Baseline** — `PYTHONPATH=images/alpine-rescue/tests python3 -m unittest -v test_builder.BuilderTests`
  - **Implement** — Extend `images/alpine-rescue/tests/test_builder.py` and bundle documentation for target-specific serial console and `kvm_rescue_server`. Provide a timing worksheet for power, firmware, menu decision, first/last transfer and prompt.
  - **First step** — Generate the same minimal bundle twice with and without target-specific serial options. Inspect the rendered kernel arguments and runtime server selection. Record time source and units in the proposed boot worksheet.
  - **Check the result** — Set distinct built-in and menu-provided server values. The menu value wins when present, the default survives omission, and a malformed serial option fails the build. A transfer ending without a prompt must remain incomplete.
  - **Verify** — `make test-rescue` with serial enabled, disabled, invalid input and a changed boot host. Capture the existing overlay warning as a reproduction target, not a boot failure.
  - **Write up** — Rendered kernel arguments and timing boundaries.
  - **Result · 2026-12-19** — [Issue #84](https://github.com/ShadoHax/ie421fa26/issues/84) adds 4 `BuilderTests` methods (serial diff, independent `boot-server`/`boot-host` precedence through packaged `rescue-work`, CLI rejection of 7 malformed `serial_console` values, HTTP-overlay warning trigger and `hardware_validated: false`) and documents rendered kernel args, precedence, reproduction-target warning, and T0–T5 boot timing worksheet in `images/alpine-rescue/README.md` (`make test-rescue` 112+13 OK, `make test-repo` 8/8 OK, 0 skips). Live timed boot trace remains open for BOOT05/RUN04.

<a id="boot05"></a>

- [x] **BOOT05 · Measure cold versus repeated boot cost** · P2 · After [BOOT02](#boot02), [BOOT04](#boot04)
  - **Open** — [`evaluation/README.md`](../group_07_project-main/evaluation/README.md) · [`tests/test_boot_asset_server.py`](../group_07_project-main/tests/test_boot_asset_server.py) → `BootAssetServerTest` · [Short card](AGENT-TASKS-2026-12-19.md#boot05)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_boot_asset_server.BootAssetServerTest`
  - **Implement** — Add an offline reducer under `evaluation/` for timestamped firmware, HTTP bytes, boot prompt, RAM usage and operator delay. Distinguish tiny initial loader from full image copies and data disk versus SAN-root boot.
  - **First step** — Give the reducer one row per event with run ID, phase, monotonic offset, bytes and boot type. Group by run before computing durations. Preserve retries as extra transferred bytes and keep human wait separate.
  - **Check the result** — Use a trace at 0, 3, 5 and 12 seconds with a 2-second menu wait. Report 12 seconds total and 10 excluding that wait. Remove the prompt and require an incomplete run. Never treat a small loader alone as the whole transfer.
  - **Verify** — Run new unit tests on a repeated boot, cache miss, missing clock event and two different link speeds. Refuse negative durations. Report unknown where bytes are absent.
  - **Write up** — Comparable boot-time, link utilization and transferred-byte table.
  - **Result · 2026-12-20** — [Issue #171](https://github.com/ShadoHax/ie421fa26/issues/171) adds `evaluation/boot_cost.py` and 12 `BootCostTest` fixtures. The reference 0/3/5/12-second trace reports 12 s total and 10 s excluding a 2 s operator wait; repeated runs group independently, retries add bytes, cache hit/miss link rates differ, missing prompt/clock or loader-only RAM transfer stays incomplete or invalid, absent bytes are `null`, and negative durations are rejected. `make test-evaluation` passed 37/37 and baseline `BootAssetServerTest` passed 4/4. Fixture arithmetic only; no live boot time or link utilization was measured.

<a id="disk"></a>

## DISK · Persistent rescue storage and retained results

*Acceptance route · W05–W06, R06*

<a id="disk01"></a>

- [ ] **DISK01 · Build both rescue variants in CI** · P0 · No preceding task
  - **Open** — [`../.github/workflows/rescue.yml`](../.github/workflows/rescue.yml) · [`images/alpine-rescue/tests/test_builder.py`](../group_07_project-main/images/alpine-rescue/tests/test_builder.py) → `BuilderTests` · [Short card](AGENT-TASKS-2026-12-19.md#disk01)
  - **Baseline** — `PYTHONPATH=images/alpine-rescue/tests python3 -m unittest -v test_builder.BuilderTests`
  - **Implement** — Extend `../.github/workflows/rescue.yml` with distinct package directories and manifests for default NFS and `RESCUE_ISCSI=1`. Provide an explicit fixture IQN to the second bundle. Preserve pinned package validation and offline installation.
  - **First step** — Give the normal and opt-in jobs different output directories and artifact names. Render the manifests from the staged packages. Inspect the generated runtime and manifest together before uploading either artifact.
  - **Check the result** — Remove the initiator from only the opt-in package cache. That job must fail without allowing the other job's cache to satisfy it. Inspect the default runtime to confirm that it still boots without the added package.
  - **Verify** — `make test-rescue` plus both Alpine staging jobs. Assert iscsistart in the opt-in root, correct `meta.json`, no iSCSI dependency in the default case and failure if the required initiator is absent.
  - **Write up** — Digests, package delta and untested kernel modules.
  - **Offline result / Blocker · 2026-12-19** — [Issue #55](https://github.com/ShadoHax/ie421fa26/issues/55) (`f094976`) merged the split workflow and builder isolation checks (`make test-rescue`: 108/108 + 13/13 on `1aeed44`). Left unchecked on that date: hosted GitHub Actions Alpine staging jobs are blocked by the repository billing/spending limit ([R01](REMOTE-ACCEPTANCE-2026-12-19.md#r01)).
  - **Result · 2026-12-20, recorded 2026-12-23** — [run 50658740521](https://github.com/uiuc-ie421-hft-tech-fall-2026/group_07/actions/runs/50658740521) at `6ff54be` (in `main`): both Alpine staging jobs passed, each with 112 tests and no skips. NFS: 65 manifest entries, `meta.json` sha256 `cd49e8aafb580093b0b25e5332e45ebbdc5720121120e243e8faa40b86a21973`, `packages.json` sha256 `352444d11c9c7d1c203bf46fdfbc307512e6e2cce544c98682788378376a35e5`. iSCSI: 71 entries, `meta.json` sha256 `edfd9c553e9c52ead87c6feb0e7558e8177aa068bf55841cee4d6c86ed63bf65`, `packages.json` sha256 `5d51462552b86b974c53a63d7afe07b72a9bb6704bad3bbe2b56e91ad26b3e6e`. The opt-in offline root includes `iscsistart` and the default excludes it; it adds `kmod-libs`, `open-iscsi`, `open-iscsi-libs`, `open-iscsi-openrc`, `open-isns-lib` and `zstd-libs` (64 to 70 installed packages). A missing initiator is covered by `test_another_package_cache_cannot_supply_the_missing_initiator`, which passed in both jobs. Untested: loading `iscsi_tcp` and its dependencies in the rescue kernel; no image was booted. `rescue-work` and its tests changed after `6ff54be` and hosted CI has not built those changes; `make test-rescue` passed locally on `1123329` (112 + 24). Kept unchecked until the current files pass a hosted run and the default image is confirmed to boot.
  - **Hosted progress · 2027-01-01** — [run 53148386374](https://github.com/uiuc-ie421-hft-tech-fall-2026/group_07/actions/runs/53148386374) (workflow_dispatch) at `6202e7c3` in `main`: both Alpine staging jobs passed on the current files, 112/112 tests each, iscsi offline root at 70 packages. This clears the hosted-run part of the gate; the card stays unchecked only for the default-image boot confirmation.

<a id="disk02"></a>

- [x] **DISK02 · Verify the intended LUN before every operation** · P0 · No preceding task
  - **Open** — [`images/alpine-rescue/runtime/rescue-work`](../group_07_project-main/images/alpine-rescue/runtime/rescue-work) · [`images/alpine-rescue/tests/test_runtime.py`](../group_07_project-main/images/alpine-rescue/tests/test_runtime.py) → `RuntimeTests` · [Short card](AGENT-TASKS-2026-12-19.md#disk02)
  - **Baseline** — `PYTHONPATH=images/alpine-rescue/tests python3 -m unittest -v test_runtime.RuntimeTests`
  - **Implement** — Expand `images/alpine-rescue/tests/test_runtime.py` around `runtime/rescue-work`. Model a wrong portal, wrong IQN, LUN 0, multiple sessions, delayed sysfs block creation, stacked mounts, read-only ext4, remap after mount and lost storage.
  - **First step** — Extend the synthetic session, sysfs and mount fixtures. Associate portal, IQN and LUN with the mounted device's major/minor identity. Check it again immediately before a probe write and after any delayed discovery.
  - **Check the result** — Provide a plausible LUN 0 while LUN 1 is still absent, then swap the mounted identity after discovery. Both operations must refuse to write. Only the unique matching writable ext4 fixture may receive the marker.
  - **Verify** — `make test-rescue`. Every ambiguous case must refuse reads and writes before touching local storage. One exact LUN permits write, clean remount and token check. Confirm no auto-formatting.
  - **Write up** — Fake device tree and refusal matrix.
  - **Offline result · 2026-12-19** — [Issue #56](https://github.com/ShadoHax/ie421fa26/issues/56) (`9986096` / `f094976`), re-verified on `1aeed44`: WSL `make test-rescue` passed (108/108 + 13/13, 0 skips). Offline/fakes only; [W05](MANUAL-CHECKLIST-2026-12-19.md#w05)/[W06](MANUAL-CHECKLIST-2026-12-19.md#w06)/[R06](REMOTE-ACCEPTANCE-2026-12-19.md#r06) live storage acceptance remains open.

<a id="disk03"></a>

- [x] **DISK03 · Prevent fallback to removable system storage** · P0 · No preceding task
  - **Open** — [`scripts/iscsi_luns.py`](../group_07_project-main/scripts/iscsi_luns.py) → `prepare_root` · [`tests/test_iscsi_luns.py`](../group_07_project-main/tests/test_iscsi_luns.py) → `IscsiLunsTest` · [Short card](AGENT-TASKS-2026-12-19.md#disk03)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_iscsi_luns.IscsiLunsTest`
  - **Implement** — In `scripts/iscsi_luns.py` propose an opt-in expected mount identity for external backing. Verify before create/restore, report unavailable through `src/iscsi.cpp` and keep existing small lab setups compatible. Never initialize the volume.
  - **First step** — Use an injected mount table to distinguish the configured external volume from an ordinary directory on the root filesystem. Check expected identity before creating directories, allocating bytes or restoring any export.
  - **Check the result** — Keep the same path while replacing its device, then remove the mount entirely. Assert no backing file or fake target command occurs. Restore the expected identity and verify clean startup. Leave explicitly unconfigured lab behavior covered.
  - **Verify** — `make test-iscsi` with expected mount, missing mount directory on root, changed identity, symlink, active session and insufficient space. Assert no LUN created on fallback storage.
  - **Write up** — Setting semantics and recovery behavior.

<a id="disk04"></a>

- [x] **DISK04 · Make readiness explain the failing prerequisite** · P1 · After [DISK01](#disk01), [DISK02](#disk02)
  - **Open** — [`src/netboot.cpp`](../group_07_project-main/src/netboot.cpp) · [`web/overview.js`](../group_07_project-main/web/overview.js) · [Readiness examples](../group_07_project-main/images/alpine-rescue/README.md#reading-the-rescue-storage-checks) · [API fixtures](../group_07_project-main/tests/test_iscsi_api.py) · [Short card](AGENT-TASKS-2026-12-19.md#disk04)
  - **Baseline** — `make test-netboot`
  - **Implement** — Compare `src/netboot.cpp` netdisk status to `web/overview.js`. Surface bundle kind, initiator package evidence if known, service, portal and whether a specific LUN/session is confirmed. Distinguish missing/invalid metadata from legacy fallback and verified persistence.
  - **First step** — Collect one status fixture per boundary. Start with no manifest, then add a valid bundle, reachable portal, named export and session in sequence. Give each layer its own evidence field and render the first missing requirement.
  - **Check the result** — A reachable export without a confirmed initiator cannot show mounted or persistent. Corrupt metadata must produce an explanation rather than a green default. Check that old bundles remain inspectable without invented package evidence.
  - **Verify** — `make test-netboot test-iscsi test-frontend`. Include config on with daemon off, wrong backend, exported LUN with no client, valid session with no reboot proof and legacy NFS.
  - **Write up** — Status examples and prerequisite that each cannot prove.

<a id="disk05"></a>

- [x] **DISK05 · Transport completed reports off a block-backed rescue** · P1 · After [DISK02](#disk02)
  - **Open** — [Handoff](../group_07_project-main/scripts/rescue_handoff.py) · [`scripts/import_rescue_inventory.py`](../group_07_project-main/scripts/import_rescue_inventory.py) → `import_snapshots` · [`tests/test_rescue_t9_pipeline.py`](../group_07_project-main/tests/test_rescue_t9_pipeline.py) → `T9Pipeline` · [Short card](AGENT-TASKS-2026-12-19.md#disk05)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_rescue_t9_pipeline.T9Pipeline`
  - **Implement** — Design a single-target export of completed inventory, EDAC and clock snapshots from the running rescue to separate staging. Reuse `scripts/import_rescue_inventory.py`, `import_rescue_edac.py` and `import_rescue_clock.py` validation. Start with a manually transferred bounded archive and explicit manifest. Avoid a second mount of the writable LUN.
  - **First step** — Specify an offline handoff directory with target alias, observation time, relative filenames, sizes and digests. Stage completed files under a new run ID. Validate the whole manifest before calling any of the three importers.
  - **Check the result** — Feed a partial report, duplicate name, out-of-directory member, wrong digest and a mixed-target bundle. All fail before publication. Import a good set twice and compare the resulting history. No active LUN is mounted by this path.
  - **Verify** — Test a directory fixture with partial, duplicate, cross-target, symlink and oversized entries. Ensure only completed files reach a new staging tree and no source can choose a destination path.
  - **Write up** — Manifest schema, exact transfer boundary and retention procedure.
  - **Result · 2026-12-20 UTC** — [DISK05 #147](https://github.com/ShadoHax/ie421fa26/issues/147) stages all three reports from one verified iSCSI client in offline tests. [Procedure](../group_07_project-main/docs/INVENTORY.md#manual-iscsi-report-transfer) · [R06](REMOTE-ACCEPTANCE-2026-12-19.md#r06) remains open.

<a id="disk06"></a>

- [x] **DISK06 · Preserve provenance across rescue backends** · P1 · After [DISK05](#disk05)
  - **Open** — [`scripts/import_rescue_edac.py`](../group_07_project-main/scripts/import_rescue_edac.py) · [`scripts/import_rescue_clock.py`](../group_07_project-main/scripts/import_rescue_clock.py) · [`tests/test_rescue_t9_pipeline.py`](../group_07_project-main/tests/test_rescue_t9_pipeline.py) → `T9Pipeline` · [Short card](AGENT-TASKS-2026-12-19.md#disk06)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_rescue_t9_pipeline.T9Pipeline`
  - **Implement** — Add a validated source distinction in the three importers and downstream readers. Preserve existing `rescue_nfs` history and recognize the approved DISK05 transport explicitly. Extend `tests/test_rescue_t9_pipeline.py` rather than treating an iSCSI image as an NFS directory.
  - **First step** — Start with one importer and a shared test record. Add an explicitly validated provenance field for the transferred data. Preserve old records with their original source. Carry the value through the normalized output and latest/history readers.
  - **Check the result** — Import identical observations from two transports, then an unknown source. Require unambiguous provenance, stable ordering, no silent relabeling and rejection of the unknown source. Repeat for inventory, EDAC and clock.
  - **Verify** — `make test-rescue test-inventory test-memory-findings`. Check idempotent retry, order, mismatched machine IDs, stale timestamps and separate inventory/EDAC/clock results.
  - **Write up** — Trace one accepted report from each backend to the UI.

<a id="disk07"></a>

- [x] **DISK07 · Provide a non-destructive iSCSI acceptance preflight** · P1 · After [DISK03](#disk03), [DISK04](#disk04)
  - **Open** — [Read-only preflight](../group_07_project-main/scripts/rescue_preflight.py) · [Fixture](../group_07_project-main/tests/test_iscsi_api.py) → `IscsiApiTest.test_read_only_rescue_preflight` · [Sample and capture sheet](../group_07_project-main/docs/ISCSI.md#rescue-preflight) · [Short card](AGENT-TASKS-2026-12-19.md#disk07)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_iscsi_api.IscsiApiTest`
  - **Implement** — Add a read-only checker under `scripts/` and follow the [bundle procedure](../group_07_project-main/images/alpine-rescue/README.md). Require a single intended initiator, correct portal, matching bundle and acknowledged pre-provisioned disposable filesystem. Do not log in, mount or format.
  - **First step** — Implement a pure comparison of the intended tuple, bundle metadata, export listing and owner-provided filesystem evidence. Print one result per prerequisite. Keep the collection adapter restricted to read-only inputs.
  - **Check the result** — A matching target name with the wrong portal, second initiator or unknown filesystem must block readiness. Check the command recorder for zero login, format, export or mount operations even on the complete fixture.
  - **Verify** — Inject simulated tgt and bundle metadata. Refuse ambiguous initiators, wrong LUN, unavailable mount and missing recovery route. Show manual steps separately from observed facts.
  - **Write up** — Sanitized preflight sample and R06 capture sheet.

<a id="disk08"></a>

- [x] **DISK08 · Document the alternate kernel decision** · P2 · No preceding task
  - **Open** — [`../plans/07-diskless-netboot/04-t9-live-test.md`](07-diskless-netboot/04-t9-live-test.md) · [`tests/test_rescue_nfs_test.py`](../group_07_project-main/tests/test_rescue_nfs_test.py) → `RescueNfsTestScript` · [Short card](AGENT-TASKS-2026-12-19.md#disk08)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_rescue_nfs_test.RescueNfsTestScript`
  - **Implement** — Update the T9 procedure in `../plans/07-diskless-netboot/`. Detect NFSD and file-handle support before any changes. Explain the failed Ganesha path and the conditions for an isolated alternate boot-medium trial. Keep production kernel untouched.
  - **First step** — Add a decision table using saved kernel configuration and the observed export backend. Distinguish an absent symbol, a module that is unavailable, missing file handles and an unreadable build config. Link the approved iSCSI alternative.
  - **Check the result** — Walk the table with both symbols absent, both supported and configuration unknown. Only confirmed support should lead to an isolated trial. Give each other outcome a stop reason and preserve the original boot medium.
  - **Verify** — `make test-rescue` with both features absent, only file handles and a capable kernel fixture. Verify NFS undo restores RPC masking, exports and timers. No successful status based only on package installation.
  - **Write up** — Decision, evidence and rollback conditions.
  - **Result · 2026-12-19** — [Issue #81](https://github.com/ShadoHax/ie421fa26/issues/81) adds the 5-row kernel/export decision table, Ganesha `ENOSYS`/`CONFIG_FHANDLE` failure cause, iSCSI alternative link, package-install caveat, and rollback conditions to [04-t9-live-test.md](07-diskless-netboot/04-t9-live-test.md); `test_rescue_nfs_test.py` adds both-absent and `FHANDLE`-only refusal fixtures plus an `edac` timer undo assertion (`make test-rescue` 108+15 OK, `make test-repo` 8/8 OK, 0 skips). Production kernel untouched; live T9/M4 remains open.

<a id="disk09"></a>

- [ ] **DISK09 · Separate SAN boot from RAM plus work data** · P2 · After [DISK07](#disk07), [BOOT05](#boot05)
  - **Open** — [`docs/ISCSI.md`](../group_07_project-main/docs/ISCSI.md) · [`scripts/iscsi_luns.py`](../group_07_project-main/scripts/iscsi_luns.py) → `uri` · [Short card](AGENT-TASKS-2026-12-19.md#disk09)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_iscsi_luns.IscsiLunsTest`
  - **Implement** — Extend `docs/ISCSI.md` with a disposable iBFT-aware guest recipe for an opt-in OS root. Record UEFI/legacy support, reconnect after initramfs and repeat-boot bytes. Keep installer and work LUNs distinct.
  - **First step** — Draft a guest-only timeline from firmware selection through iBFT discovery, initramfs login and root mount. Use separate synthetic identifiers for installer, root and optional work disk. Record the actual root source at each boot.
  - **Check the result** — A RAM root with an attached data LUN fails the SAN-root criterion. Require the root device to resolve to the intended session on two boots. If handoff fails, preserve the failure phase and leave the physical-server path closed.
  - **Verify** — Using a lab VM and disposable export, verify one active session prevents delete, two successful boots retain a marker and losing the link cannot silently redirect writes. A loader-only stop is partial.
  - **Write up** — Root/data comparison and tested firmware mode.
  - **Progress · 2027-01-01** — [Issue #255](https://github.com/ShadoHax/ie421fa26/issues/255) / PR #96 tightens the disposable iBFT recipe documentation: iPXE URI field grammar, explicit installer versus repeat-boot drive sequence, installer detachment, and `/` -> parent disk -> sysfs/iBFT/open-iscsi -> hub target/session correlation. Documentation accuracy improved only; the required lab-VM/disposable-export verification remains open, so this card stays unchecked.

<a id="usb"></a>

## USB · Direct HID, Pico, drives and NCM

*Acceptance route · W07, R07–R08*

<a id="usb01"></a>

- [x] **USB01 · Distinguish USB binding from target acceptance** · P1 · No preceding task
  - **Open** — [`src/hid_link.cpp`](../group_07_project-main/src/hid_link.cpp) → `hid_uart_observation_json` · [`src/main.cpp`](../group_07_project-main/src/main.cpp) → `usb_gadget_input_observation_json` · [`web/console_status.js`](../group_07_project-main/web/console_status.js) → `consoleInputEvidence` · [`services/kvm-monitor/monitor.py`](../group_07_project-main/services/kvm-monitor/monitor.py) → `input_problem` · [`tests/test_kvm_api.py`](../group_07_project-main/tests/test_kvm_api.py) → `InputEmulatorStatusTest` and `GadgetMediaSwitchTest` · [Short card](AGENT-TASKS-2026-12-19.md#usb01)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_kvm_api.InputEmulatorStatusTest`
  - **Implement** — Compare `src/hid_link.cpp`, `src/main.cpp` and `web/console_status.js`. Report bound, attached, transport-ready and target effect separately. Do not claim firmware support from UDC state. Expose an unavailable controller without hiding the BMC path.
  - **First step** — Create an observation table with transport, configured binding, host attachment, last valid emulator report and separately attested input effect. Derive the UI explanation from those fields without changing the existing transport identifier.
  - **Check the result** — Compare gadget bound with no host, UART open without status, expired status and a fresh report with USB present. None constitutes an observed keystroke. The fallback console must remain selectable throughout.
  - **Verify** — `make test-kvm-api test-agent-observation test-frontend`. Include no UDC, bound but detached, suspended, resumed and UART selected.
  - **Write up** — State table with exact evidence still owed at T1.

<a id="usb02"></a>

- [x] **USB02 · Test release on link loss for both transports** · P1 · No preceding task
  - **Open** — [`firmware/pico-hid/code.py`](../group_07_project-main/firmware/pico-hid/code.py) · [`src/hid_link.cpp`](../group_07_project-main/src/hid_link.cpp) → `hid_uart_release_all` · [`tests/test_pico_hid_protocol.py`](../group_07_project-main/tests/test_pico_hid_protocol.py) → `EmulatorTest` · [Short card](AGENT-TASKS-2026-12-19.md#usb02)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_pico_hid_protocol.EmulatorTest`
  - **Implement** — Use `firmware/pico-hid/code.py`, `src/hid_link.cpp` and `tests/test_pico_hid_protocol.py`. Exercise held modifiers and buttons through silence, UART corruption, close, reconnect and concurrent slow HTTP actions. Cover firmware 1.1 status and absolute pointer.
  - **First step** — Run the firmware parser against a held modifier and mouse button. Advance the fixture clock across its watchdog while withholding valid frames. Inject a truncated status, then reconnect with a fresh report.
  - **Check the result** — Count release events and inspect final keyboard and pointer state. A corrupt packet must not keep a key held. Confirm no stale press returns on reconnect and that an absolute report is used only after capability evidence.
  - **Verify** — `make test-pico-hid test-kvm-api test-system`. Verify all-up before the next client can act, stale status clears and no stale pointer move survives. Measure simulated release latency separately.
  - **Write up** — Host test traces and on-device W07 criteria.

<a id="usb03"></a>

- [x] **USB03 · Verify the drive workflow with actual downloadable clients** · P1 · After [REL04](#rel04)
  - **Open** — [`client/clientside_usb.cpp`](../group_07_project-main/client/clientside_usb.cpp) · [`tests/test_kvm_api.py`](../group_07_project-main/tests/test_kvm_api.py) → `NetworkDriveSessionTest`, `RevokedDriveTest` · [Short card](AGENT-TASKS-2026-12-19.md#usb03)
  - **Baseline** — `make build/kvm-web-test && PYTHONPATH=tests python3 -m unittest -v test_kvm_api.NetworkDriveSessionTest test_kvm_api.RevokedDriveTest`. The [#201](https://github.com/ShadoHax/ie421fa26/issues/201) fixture reads one sector from a disposable image. Confirm control loss alone preserves the mount, revoking its token ejects before disconnect, and a replacement keeps its own inventory. See [drive lifetime](../group_07_project-main/docs/AUTH.md#network-drive-lifetime-usb03-201).
  - **Implement** — Extend the disposable lab with the WSS auth path through `config/Caddyfile` and a temporary image via the Linux and Windows clients. Test token revocation and alternate IPv6 callback address. Do not offer real host disks.
  - **First step** — Start with the downloaded client from REL04 and a new throwaway image containing known blocks. Record the session identifier and offered path. Revoke the fake session mid-read, then let a second client offer a different image.
  - **Check the result** — The old connection must lose access, old drive metadata must disappear and a stale selection must never read B. Repeat the fixture on loopback IPv6 where available. Report checksums and disconnect timing separately per platform.
  - **Verify** — `make test-usb-client test-kvm-api`. Validate refusal of an unoffered drive and cleanup on unmount, killed client and reconnect. Compare file digests after read-only use.
  - **Write up** — Client build hashes and per-platform results.
  - **Offline result · 2026-12-19** — [Issue #191](https://github.com/ShadoHax/ie421fa26/issues/191) adds the [WSS lab](../group_07_project-main/lab/README.md#disposable-disk-client-wss-check). Caddy 2.10.2 passed the connection cases on IPv4 and IPv6 with Linux download SHA-256 `b5acf381541e19a68850f805f81425d1dc7225c6b4ec2561b1af52707c75c8f7` and Windows download SHA-256 `bfccd78c06452412d417657a5ce33f09995ff61b7cce40739f67e470cf0f2f06`. The Linux image hashes stayed unchanged: `785b0751fc2c53dc14a4ce3d800e69ef9ce1009eb327ccf458afe09c242c26c9` and `3af6dbef8362452d2b45ad97deb9e43180fb90aac309860e26e123860cce62a7`. The NBD connection closed 3–4 ms after Linux client kill in this local run. A revoked reconnect was rejected on both platforms. The already-open NBD stream remained readable after the Linux control disconnect. [#201](https://github.com/ShadoHax/ie421fa26/issues/201) tracks that lifecycle. Windows raw-volume and [R07](REMOTE-ACCEPTANCE-2026-12-19.md#r07) evidence remains pending.

<a id="usb04"></a>

- [x] **USB04 · Finish #12 evidence intake without inventing compatibility** · P1 · No preceding task
  - **Open** — [`scripts/probe_usb_ncm.py`](../group_07_project-main/scripts/probe_usb_ncm.py) → `target_probe` · [`tests/test_usb_ncm_probe.py`](../group_07_project-main/tests/test_usb_ncm_probe.py) → `NcmProbeTest` · [Short card](AGENT-TASKS-2026-12-19.md#usb04)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_usb_ncm_probe.NcmProbeTest`
  - **Implement** — Review `scripts/probe_usb_ncm.py` and the [matrix](06-usb-gadget-extensions/NCM-COMPATIBILITY-2026-12-18.md). Add a redacted intake template for exact board, firmware, port, Linux driver, DHCP, loader, Alpine and wired fallback. Request observations only from W07/R08.
  - **First step** — Give each matrix row a board alias, revision, firmware, physical port, gadget composition, USB tree match, driver, lease source, loader outcome and rescue link. Preserve a separate field for whether wired fallback was excluded.
  - **Check the result** — Replay one Linux driver match with no firmware evidence and one firmware entry with no lease. Keep their outcomes distinct. A successful boot with wired fallback possible is inconclusive for USB. No device work follows from filling the template.
  - **Verify** — `make test-usb-ncm` with multiple USB interfaces and unrelated NICs. Linux-only, firmware-negative, wrong physical device and missing capture must remain distinct. Update target rows only on evidence.
  - **Write up** — One status per stage for each board, explicitly unknown when absent.

<a id="usb05"></a>

- [x] **USB05 · Exercise rollback of every gadget transition** · P1 · After [USB01](#usb01)
  - **Open** — [`scripts/usb_gadget_apply.py`](../group_07_project-main/scripts/usb_gadget_apply.py) → `apply` · [`tests/test_usb_gadget_apply.py`](../group_07_project-main/tests/test_usb_gadget_apply.py) → `UsbProfilesTest` · [Short card](AGENT-TASKS-2026-12-19.md#usb05)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_usb_gadget_apply.UsbProfilesTest`
  - **Implement** — In `scripts/usb_gadget_apply.py`, `usb_gadget_boot_profile.py` and `tests/test_usb_gadget_apply.py` cover kvm/netboot/full pairs. Verify active media refusal, descriptor reopen and rollback on bind or web failure. Define the operator warning for an active network dependency.
  - **First step** — Parameterize source and destination profiles, including no-op pairs. Snapshot configuration, binding and open descriptors in the fixture. Fail each transition immediately after one intermediate operation and record the unwind order.
  - **Check the result** — An attached image blocks changes before unbind. A failed bind or web readiness check should restore the old profile and working endpoints or return an explicit recovery-needed result. A no-op must avoid any disconnect.
  - **Verify** — `make test-usb-ncm test-kvm-api`. Inject failure after each phase. Original functions, UDC and usable HID return, or a specific fault remains visible.
  - **Write up** — Transition matrix and safe-to-switch constraints.

<a id="usb06"></a>

- [x] **USB06 · Prototype dual gadget LUNs** · P3 · After [USB05](#usb05)
  - **Open** — [`scripts/usb_gadget.sh`](../group_07_project-main/scripts/usb_gadget.sh) · [`scripts/usb_gadget_apply.py`](../group_07_project-main/scripts/usb_gadget_apply.py) → `plan_lun_media` · [Short card](AGENT-TASKS-2026-12-19.md#usb06)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_usb_profile_api.UsbProfileApiTest`
  - **Implement** — In a new opt-in ConfigFS profile extend `scripts/usb_gadget.sh` and the profile helper for two independent read-only fixtures. Make LUN selection explicit, keep the default single LUN and reject aliases or live rebinds.
  - **First step** — Start with a ConfigFS directory double containing one read-only LUN. Make the optional second LUN independently addressable and resolve both backing identities before binding. Keep single-LUN requests backward compatible.
  - **Check the result** — Attach A and B, eject A and check B's identity and flags. Refuse two names resolving to one file, a missing index on an ambiguous operation and a hot profile change. No live USB controller is needed for this card.
  - **Verify** — `make test-usb-ncm test-kvm-api` with a fake config tree. Check each eject, simultaneous use, absent medium and restoration. Require real endpoint evidence before enabling.
  - **Write up** — Descriptor differences, remaining UI work and T2 acceptance.
  - **Offline result · 2026-12-20** — [Issue #238](https://github.com/ShadoHax/ie421fa26/issues/238) at `cf6712d` implements the dual storage layout behind `USB_GADGET_STORAGE_PROFILE=dual` and the helper-side LUN planner/fixture applier. A scalar request remains valid only for one-LUN gadgets; dual requests use explicit indexes. Fixture coverage attaches A and B, ejects A while preserving B's identity and `ro`/`removable`/`cdrom` flags, rejects aliases before writing, rejects absent media atomically, refuses bound-gadget writes, and blocks a profile transition with exported media in LUN 1. `make test-usb-ncm` passed 45 tests and `make test-kvm-api` passed 83 tests; `UsbGadgetScriptTest` also covers default single, dual initialization and invalid profile selection. No live USB controller was touched. Endpoint pressure is unchanged in the descriptor model, but enabling still requires real endpoint, kernel, firmware and R07/T2 evidence.

<a id="usb07"></a>

- [x] **USB07 · Assess ACM alongside HID and storage** · P3 · After [USB05](#usb05)
  - **Open** — [`docs/USB-NCM.md`](../group_07_project-main/docs/USB-NCM.md) · [`scripts/usb_gadget_apply.py`](../group_07_project-main/scripts/usb_gadget_apply.py) → `acm_assessment` · [Short card](AGENT-TASKS-2026-12-19.md#usb07)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_usb_gadget_apply.UsbProfilesTest`
  - **Implement** — Design a separate disabled profile in `docs/USB-NCM.md` and prototype the descriptor plan only in `scripts/usb_gadget_apply.py`. Compute endpoint pressure and define authorized console ownership. Do not attach a shell by default.
  - **First step** — Draw a function table for each existing profile. Add the proposed ACM control and data interfaces to a separate preview, accounting for interrupt and bulk endpoints by direction. Report missing controller information as unknown.
  - **Check the result** — Compare with a controller fixture one endpoint short, a fitting fixture and missing descriptor data. Block unsupported plans and show no change to the normal profile, serial login services or gadget binding.
  - **Verify** — `make test-usb-ncm`. Test insufficient endpoints, unsupported function, disabled default and original-profile rollback. Keep serial gadget evidence separate from SOL.
  - **Write up** — Endpoint budget and explicit feasibility decision.
  - **Offline result · 2026-12-20** — [Issue #234](https://github.com/ShadoHax/ie421fa26/issues/234) at `cb01f7a` implements `acm_assessment` and the disabled CLI preview. `full` plus ACM is budgeted at 4 interrupt-IN, 2 interrupt-OUT, 3 bulk-IN and 3 bulk-OUT endpoints under the conservative independent-allocation model. A fitting fixture is only `preview_feasible_hardware_unverified`; a one-endpoint-short fixture is `infeasible_insufficient_endpoints`, an explicit negative is `unsupported_function`, and missing controller/function data is `unknown_hardware_capability`. The preview never attaches a shell, claims USB access as authorization, or treats ACM bytes as SOL evidence; it records the original profile/UDC rollback target without executing it. `make test-usb-ncm` passed 42 tests. No live controller action or hardware feasibility is claimed.

<a id="pin"></a>

## PIN · Power, reset and CMOS interlocks

*Acceptance route · W08, R10*

<a id="pin01"></a>

- [x] **PIN01 · Preserve deployment-specific pin selection** · P1 · No preceding task
  - **Open** — [`src/gpio.cpp`](../group_07_project-main/src/gpio.cpp) → `gpio_load_config`/`gpio_init_pins` · [`src/main.cpp`](../group_07_project-main/src/main.cpp) → `gpio_configure_at_startup` · [`docs/GPIO.md`](../group_07_project-main/docs/GPIO.md) · [Short card](AGENT-TASKS-2026-12-19.md#pin01)
  - **Baseline** — `make test-kvm-api`
  - **Implement** — `/etc/kvm/gpio_pinout.conf` is the locally managed override. When present it is the complete pinout; when absent `config/gpio_pinout.conf` supplies disabled packaged defaults. There is no merge or invalid-override fallback. `KVM_GPIO_PINOUT_OVERRIDE` isolates tests and nonstandard offline layouts, while production uses the fixed path.
  - **First step** — Parse the entire chosen file into a temporary mapping before assigning it. Accept each known key at most once, reject unknown keys, empty or malformed `KEY=VALUE` lines, invalid booleans and pulse widths outside 1–5000 ms, and support only the documented pin forms. Preserve power-only and explicitly disabled configurations.
  - **Check the result** — Resolve line names before requesting any output, require every configured input or output to identify a distinct electrical line, and reject forms incompatible with the selected backend. In `GpioChardevTest` use synthetic chips and lines for missing override, override precedence, duplicate mapping/key/line, malformed or truncated assignments, backend mismatch, missing or repeated names and explicitly disabled output. Every rejected configuration must produce zero fake GPIO requests and zero `pinctrl` commands.
  - **Verify** — `make test-system test-install-scripts test-release-deploy` (or the full staged regression). Activation and install fixtures must prove an existing override is preserved and permissions normalized without seeding or copying it into a release, including across rollback. Config errors must not activate example pins.
  - **Write up** — Chosen precedence and upgrade behavior.
  - **Result · 2026-12-19** — [#111](https://github.com/ShadoHax/ie421fa26/issues/111) integrates the persistent override with current `main` and re-verifies the offline deliverable. `/etc/kvm/gpio_pinout.conf` wins wholesale when present; packaged pins ship disabled; malformed, duplicate, truncated or incompatible mappings fail closed with zero fake GPIO or `pinctrl` actuation; installer/activation fixtures preserve the local file outside releases across rollback. Integrated verification passed `test-kvm-api` 78 tests, `test-system` 37 tests, `test-install-scripts`/`test_system_units` 44 tests and `test-release-deploy` 48 tests. No deployment or physical GPIO actuation is claimed; W08/R10 migration and acceptance remain open.

<a id="pin02"></a>

- [x] **PIN02 · Prove the off-state interlock survives races** · P0 · No preceding task
  - **Open** — [`src/main.cpp`](../group_07_project-main/src/main.cpp) → `power_led_current` · [`tests/test_kvm_api.py`](../group_07_project-main/tests/test_kvm_api.py) → `GpioChardevTest` · [Short card](AGENT-TASKS-2026-12-19.md#pin02)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_kvm_api.GpioChardevTest`
  - **Implement** — Extend fake GPIO coverage in `tests/test_kvm_api.py` and the system suite. Drive on, unknown, stale-off then on, busy, expired confirmation, repeated token, second actor and disconnect between validation and action. Recheck the worker boundary in `src/gpio.cpp` and `src/main.cpp`.
  - **First step** — Pause the fake worker after request validation. Change the LED sample from fresh off to unknown or on while it waits, then resume. Check identity, expiry, operation exclusivity and fresh state at the final dispatch boundary.
  - **Check the result** — Count requests and line releases. Every stale, replayed or cross-actor request must produce zero pulses. In a success fixture inject a release failure and require recovery reporting. Keep the entire sequence on the hardware shim.
  - **Verify** — `make test-kvm-api test-system test-audit`. Invalid path emits no pulse. A permitted fake pulse releases on error, with one audited outcome, no replay and no concurrent action.
  - **Write up** — State/role/token matrix and residual physical failure modes.
  - **Offline result · 2026-12-19** — [Issue #54](https://github.com/ShadoHax/ie421fa26/issues/54) (`f094976`), re-verified on `1aeed44`: WSL `make test-kvm-api` (70/70), `make test-system` (37/37) and `make test-audit` (5/5) passed with 0 skips. Offline shim only; [W08](MANUAL-CHECKLIST-2026-12-19.md#gpio) hardware/AC-removal rules remain open and JBT1 stays disconnected.

<a id="pin03"></a>

- [x] **PIN03 · Add a supervised CMOS proposal boundary** · P1 · After [PIN02](#pin02), [AG02](#ag02)
  - **Open** — [`services/kvm-hub/playbook.py`](../group_07_project-main/services/kvm-hub/playbook.py) → `preview` · [`web/playbook.js`](../group_07_project-main/web/playbook.js) · [Short card](AGENT-TASKS-2026-12-19.md#pin03)
  - **Baseline** — `node --test tests/playbook_ui.test.cjs`
  - **Implement** — Specify a target-bound proposal in `services/kvm-hub/playbook.py` and `web/playbook.js`. Bind physical mapping and fresh off evidence to the reviewed plan. Keep the actual confirmation in the existing admin flow. Never expose automatic CMOS actuation or persist a confirmation token.
  - **First step** — Render an inert proposal containing server alias, mapped controller, mapping revision, sample time, reason and expected manual recovery. Link to the existing admin review with the target selected. Exclude confirmation material from saved playbook state.
  - **Check the result** — Reload the proposal after changing the target, mapping or LED evidence. It must become obsolete. With valid evidence the proposal can open review only. Inspect the browser's request spy and saved JSON for zero actuation and zero tokens.
  - **Verify** — `make test-playbook test-hub-gateway test-frontend`. Deny unknown mapping, on state, stale approval, actor change and replay. A simulated admin handoff must still require the product interlock.
  - **Write up** — Exact manual boundary and attended-only T5/T11 proof.

<a id="inv"></a>

## INV · Inventory, memory localization and rack views

*Acceptance route · W09, R09*

<a id="inv01"></a>

- [x] **INV01 · Bind inventory to one verified server** · P1 · No preceding task
  - **Open** — [`services/kvm-hub/inventory_merge.py`](../group_07_project-main/services/kvm-hub/inventory_merge.py) → `candidates` · [`tests/test_hardware_profile.py`](../group_07_project-main/tests/test_hardware_profile.py) → `InventoryTest` · [Short card](AGENT-TASKS-2026-12-19.md#inv01)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_hardware_profile.InventoryTest`
  - **Implement** — Use `services/kvm-hub/inventory_merge.py`, `hardware_profile.py` and `web/inventory_ui.js`. Add missing ID, duplicate identity, disagreement between FRU and SMBIOS and profile timeout cases. Preserve the source and age of each value and require an explicit link.
  - **First step** — Build two server records with one shared model and different unique identities. Load two timestamped inventories and preserve source, identity and age during merge. Require a reviewed association when automatic identity is ambiguous.
  - **Check the result** — Reverse record order and then duplicate an ID. The selected host's fields must remain stable or become explicitly unresolved. A stale FRU value cannot silently replace conflicting user-confirmed data.
  - **Verify** — `make test-inventory test-hardware-profile` and `node --test tests/inventory_ui.test.cjs`. An ambiguous match must remain unlinked. A failed scan cannot erase manual values.
  - **Write up** — Field-level precedence and one conflicting sample.

<a id="inv02"></a>

- [x] **INV02 · Validate a reviewed board map before installation** · P1 · No preceding task
  - **Open** — [`scripts/validate_component_map.py`](../group_07_project-main/scripts/validate_component_map.py) · [`tests/test_component_map_validator.py`](../group_07_project-main/tests/test_component_map_validator.py) → `ComponentMapValidatorTest` · [`tests/fixtures/synthetic_component_map.json`](../group_07_project-main/tests/fixtures/synthetic_component_map.json) · [`src/component_map.cpp`](../group_07_project-main/src/component_map.cpp) · [`tests/test_component_map_api.py`](../group_07_project-main/tests/test_component_map_api.py) → `ComponentMapApiTest` · [Short card](AGENT-TASKS-2026-12-19.md#inv02)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_component_map_api.ComponentMapApiTest`
  - **Implement** — Create an offline validator following `docs/COMPONENT-MAP.md` and `src/component_map.cpp`. Check machine/model, review source, bounded regions, unique IDs, duplicate normalized locators and conflicting labels. Provide a synthetic example only.
  - **First step** — Translate the runtime reader's schema and normalization into offline fixture checks. Begin with one accepted synthetic board and a known rectangle inside its coordinate bounds. Produce field-specific diagnostics before any install step.
  - **Check the result** — Duplicate a normalized locator with alternate spacing, move a corner outside the board and replace the model individually. Each fixture must fail for its intended reason. The accepted fixture must still load through the existing reader.
  - **Verify** — `make test-inventory` plus `PYTHONPATH=tests python3 -m unittest -v test_component_map_api`. Test swapped model, missing provenance, out-of-range geometry and symlink. Verify missing versus invalid map messages.
  - **Write up** — Validation results and W09 information still needed for each real map.

<a id="inv03"></a>

- [x] **INV03 · Join EDAC, SEL and memtest without guessing** · P1 · After [INV02](#inv02)
  - **Open** — [`services/kvm-mcp/memtest.py`](../group_07_project-main/services/kvm-mcp/memtest.py) → `draft` · [`tests/test_memtest.py`](../group_07_project-main/tests/test_memtest.py) → `MemtestTest` · [`tests/memtest_ui.test.cjs`](../group_07_project-main/tests/memtest_ui.test.cjs) · [Short card](AGENT-TASKS-2026-12-19.md#inv03)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_memtest.MemtestTest`
  - **Implement** — Add fixtures in `tests/test_memtest.py` and `tests/memtest_ui.test.cjs` for the parser in `services/kvm-mcp/memtest.py` and `web/memtest.js`. Match only fresh evidence for one machine and an exact reviewed locator. Preserve manual review.
  - **First step** — Create a transcript, one SEL entry and an EDAC delta for the same host and observation window. Add a second host with an identical slot label. Preserve reported address and literal locator separately from the proposed map match.
  - **Check the result** — An exact reviewed locator may populate a draft for that host. Move the event outside the window or remove its locator and expect an unresolved draft. Never save a hardware finding solely from an address match.
  - **Verify** — `make test-memory-findings` and `node --test tests/memtest_ui.test.cjs tests/component_map_ui.test.cjs`. Address-only, multiple locators, zero errors and wrong board must never highlight a definitive bad slot.
  - **Write up** — Evidence-to-draft table and uncertainty messages.
  - **Result · 2026-12-19** — [Issue #88](https://github.com/ShadoHax/ie421fa26/issues/88) extends `tests/test_memtest.py` and `tests/memtest_ui.test.cjs` with `host-a` (transcript, SEL, EDAC) vs `host-b` (same `slot_label: "A1"`) fixtures verifying exact reviewed locators draft only after confirmation and unresolved/ambiguous/out-of-band/stale cases never highlight or auto-save (`test_memtest` 6/6 OK, Node UI 6/6 pass). `memtest.py`/`web/memtest.js` unchanged; timestamp/window correlation remains outside the single-transcript API.

<a id="inv04"></a>

- [x] **INV04 · Build the supervised memory workflow** · P2 · After [INV03](#inv03), [AG02](#ag02), [BOOT02](#boot02)
  - **Open** — [`services/kvm-hub/playbook.py`](../group_07_project-main/services/kvm-hub/playbook.py) → `continue_test` · [`services/kvm-mcp/memtest.py`](../group_07_project-main/services/kvm-mcp/memtest.py) → `analyze` · [Short card](AGENT-TASKS-2026-12-19.md#inv04)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_playbook.PlaybookTest test_memtest.MemtestTest`
  - **Implement** — Add a small state machine beside `services/kvm-hub/playbook.py` for selecting the approved diagnostic entry, pausing for the separately approved boot, accepting a bounded transcript and invoking `analyze_memtest`. Include cancel and return-to-normal instructions. Never accept arbitrary shell steps.
  - **First step** — Represent proposed, waiting for operator, transcript received, reviewed and canceled as explicit transitions. Persist diagnostic entry ID and target on the proposal. Feed only bounded transcript text into the existing analyzer.
  - **Check the result** — Resume with the wrong target, an oversized transcript and a duplicate event. None may advance or run a command. A valid transcript produces a reviewable draft. Cancellation records the remaining normal-boot check without attempting a reboot.
  - **Verify** — Test fake boot refused, transcript from wrong run, clean pass, real locator fixture, missing mapping and cancellation after boot. `make test-playbook test-memory-findings`. Exercise the final draft in Diagnose.
  - **Write up** — One run ID joining boot, evidence, reviewed map and operator decision.
  - **Result · 2026-12-20** — [Issue #212](https://github.com/ShadoHax/ie421fa26/issues/212) adds `MemoryDiagnosticWorkflow` beside `playbook.py`: explicit `proposed` → `waiting_for_operator` → `transcript_received` → `reviewed`/`canceled` transitions, a fixed `memtest86plus` entry, separate boot attestation, run-labelled bounded transcript intake, read-only `analyze_memtest` invocation, exact reviewed-map draft matching and Diagnose parity without auto-save, shell steps, reboot or power action. Offline fixtures cover fake/early boot, wrong target/run, oversized and duplicate transcripts, clean pass, real locator, missing map, target drift, restart persistence and cancellation after boot. `make test-playbook` passed 41/41, `make test-memory-findings` 17/17 and `make test-repo` 8/8. One run ID joins the boot attestation, transcript evidence, reviewed-map match and operator decisions; a real boot, reviewed physical board map and W09/R09 acceptance remain open.

<a id="inv05"></a>

- [x] **INV05 · Reconcile time and error observation history** · P1 · After [DISK06](#disk06)
  - **Open** — [`web/clock_observations_ui.js`](../group_07_project-main/web/clock_observations_ui.js) · [`web/edac_finding.js`](../group_07_project-main/web/edac_finding.js) · [`tests/test_clock_api.py`](../group_07_project-main/tests/test_clock_api.py) · [Short card](AGENT-TASKS-2026-12-19.md#inv05)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_clock_api`
  - **Implement** — Use `web/clock_observations_ui.js`, `web/edac_finding.js`, `tests/test_clock_api.py` and `tests/test_edac_api.py`. Keep unavailable PTP distinct from a measured offset and historical errors distinct from a new count increase. Prevent silent source switching.
  - **First step** — Render a short, ordered history with each sample's source, capture time and machine identity. Compute count changes only within a compatible sequence. Reject negative deltas as resets or discontinuities until confirmed.
  - **Check the result** — Compare offset zero with unavailable PTP. For EDAC counts 5, 5, 7 and 1, show no new event, a rise of two and a reset boundary. Switch machines and ensure no delta crosses that boundary.
  - **Verify** — `make test-memory-findings test-frontend`. Replay counter reset, unavailable device, future timestamp, reordered imports and another target with the same locator.
  - **Write up** — What is measured, what is derived and what cannot be concluded.

<a id="inv06"></a>

- [x] **INV06 · Separate expected PSU redundancy from installed count** · P2 · No preceding task
  - **Open** — [`services/kvm-hub/hardware_profile.py`](../group_07_project-main/services/kvm-hub/hardware_profile.py) → `expected_psus` · [`tests/test_hardware_profile.py`](../group_07_project-main/tests/test_hardware_profile.py) → `InventoryTest` · [Short card](AGENT-TASKS-2026-12-19.md#inv06)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_hardware_profile.InventoryTest`
  - **Implement** — In `services/kvm-hub/hardware_profile.py` and `services/kvm-mcp/psu.py` propose an optional reviewed desired count. Keep actual bays and presence independent. Update `web/hardware_ui.js` only after the shape is agreed.
  - **First step** — First document the shape for reviewed expected count, observed installed count, per-bay presence and per-supply health. Keep unknown values nullable and reject conflicting edits before saving any profile.
  - **Check the result** — Use expected two with one present, expected one with one present, both present with a fault, and no expected value. Distinguish lost redundancy, intentional single supply, failed supply and unknown intent.
  - **Verify** — `make test-hardware-profile` and `node --test tests/hardware_ui.test.cjs`. Test intentional single, missing required second, stale profile, numbering disagreement, input lost and clear. Live faults always take precedence.
  - **Write up** — Expectation, presence and severity table.
  - **Result · 2026-12-19** — [#98](https://github.com/ShadoHax/ie421fa26/issues/98) separates `psu_desired` (reviewed intended installed count) from `psu_expected`/`bay_count` (chassis capacity), `installed`/`detected` presence and per-supply health. Offline fixtures cover lost redundancy, intentional single supply, failed supply precedence, unknown intent, stale profile rejection, non-contiguous numbering, input lost and clear, and atomic rejection of intended counts above known bays. `make test-hardware-profile` passed 55 tests; `node --test tests/hardware_ui.test.cjs` passed 12 tests. No deployment or live power-supply acceptance is claimed.

<a id="inv07"></a>

- [x] **INV07 · Exercise real rack layout round trips** · P2 · No preceding task
  - **Open** — [`services/kvm-hub/racks.py`](../group_07_project-main/services/kvm-hub/racks.py) → `parse_version` · [`web/rack.js`](../group_07_project-main/web/rack.js) · [`tests/test_racks.py`](../group_07_project-main/tests/test_racks.py) · [Short card](AGENT-TASKS-2026-12-19.md#inv07)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_racks`
  - **Implement** — In `services/kvm-hub/racks.py`, `web/rack.js` and `web/rack_3d.js` test one shared physical layout, two BMCs, peripherals and legacy `@console`. Respect revision conflicts and admin-only edits. Preserve explicit target on navigation.
  - **First step** — Save a two-machine rack with one shared peripheral and a legacy console reference. Round-trip the store into both views. Open two editors at one revision, save A and submit stale B against the old version.
  - **Check the result** — Check rejection of B without overwriting A. Compare device identities, dimensions and navigation destinations after reload in both views. A viewer cannot edit. An unmapped shortcut cannot jump to the first available server.
  - **Verify** — `make test-hub-gateway` and `node --test tests/rack_ui.test.cjs`. Test overlapping U ranges, simultaneous saves, unplaced count and 2D/3D click-through. The shortcut is never a third server.
  - **Write up** — Layout version, visible counts and R09 walkthrough.

<a id="inv08"></a>

- [x] **INV08 · Prove DIMM temperature attribution** · P2 · No preceding task
  - **Open** — [`services/kvm-bmc/probe.py`](../group_07_project-main/services/kvm-bmc/probe.py) → `sensor_locator` · [`tests/test_bmc_probe.py`](../group_07_project-main/tests/test_bmc_probe.py) → `BmcProbeTest` · [Short card](AGENT-TASKS-2026-12-19.md#inv08)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_probe.BmcProbeTest`
  - **Implement** — Use `services/kvm-bmc/probe.py` and `web/bmc_monitoring.js` to map populated and missing per-DIMM sensors alongside generic board sensors. Carry units, age, original label and any verified locator separately.
  - **First step** — Create readings for two populated slots with similar labels, one absent slot and one board sensor. Carry raw names, units and acquisition time through normalization. Apply only an exact, reviewed locator mapping in the UI.
  - **Check the result** — A generic temperature stays board-level, an absent reading displays unavailable and the two known slots keep separate values after reordering. Drop the mapping and confirm no DIMM is highlighted by guesswork.
  - **Verify** — `make test-bmc test-bmc-sidecar` and `node --test tests/bmc_monitoring_ui.test.cjs`. Chassis-only readings cannot create DIMM values. Cover stale, duplicate and unparseable sensors.
  - **Write up** — Fixture sensor matrix and the missing real sensor source.
  - **Result · 2026-12-19** — [Issue #91](https://github.com/ShadoHax/ie421fa26/issues/91) adds offline DIMM-vs-chassis attribution, reordering, dropped-mapping, duplicate, and invalid/unparseable sensor fixtures in `tests/test_bmc_probe.py` and `tests/bmc_monitoring_ui.test.cjs` (`test_bmc_probe` 19/19 OK, `bmc_monitoring_ui.test.cjs` 12/12 pass). `probe.py`/`bmc_monitoring.js` unchanged. Remaining gap: X9 exposes no per-DIMM temperature sensor; real Redfish `RelatedItem` path untested on hardware.

<a id="ops"></a>

## OPS · Notifications, routine maintenance and evidence retention

*Acceptance route · W09, R11*

<a id="ops01"></a>

- [x] **OPS01 · Distinguish a silent monitor from a healthy one** · P0 · No preceding task
  - **Open** — [`services/kvm-monitor/monitor.py`](../group_07_project-main/services/kvm-monitor/monitor.py) → `poll_once` · [`web/console_status.js`](../group_07_project-main/web/console_status.js) → `consoleMonitorStatus` · [Short card](AGENT-TASKS-2026-12-19.md#ops01)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_monitor.MonitorServiceTest`
  - **Implement** — Trace `services/kvm-monitor/monitor.py` health publication and `web/console_status.js`. Expose last successful poll, last delivery, disabled, unset destination, stale and failed delivery distinctly. Never render endpoint secrets.
  - **First step** — Use a monotonic fake clock for delivery age and a redacted status payload. Keep collection success, channel configuration, most recent delivery attempt and last successful receipt distinct. Show why delivery cannot be confirmed.
  - **Check the result** — Simulate successful polling followed by a failed notification, then advance beyond the freshness limit. The display must show failed delivery followed by stale monitoring. An unset destination cannot look healthy. Inject a private URL sentinel and verify it never renders.
  - **Verify** — `make test-monitor test-frontend` with stopped daemon, old healthy state file, retry exhaustion, success and recovery. Healthy polling must not imply received notifications.
  - **Write up** — Displayed state and what still requires external receipt.

<a id="ops02"></a>

- [x] **OPS02 · Test alert delivery across restarts** · P1 · After [OPS01](#ops01)
  - **Open** — [`services/kvm-monitor/monitor.py`](../group_07_project-main/services/kvm-monitor/monitor.py) → `Tracker` · [`tests/test_monitor.py`](../group_07_project-main/tests/test_monitor.py) → `MonitorServiceTest` · [Short card](AGENT-TASKS-2026-12-19.md#ops02)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_monitor.MonitorServiceTest`
  - **Implement** — Use `services/kvm-monitor/alert-cases.json` and `tests/test_monitor.py` with local webhook and mail doubles. Include debounce, escalation, repeated battery warning, loss of hub, destination failure and recovery after restart.
  - **First step** — Drive a synthetic warning through debounce, notification, repeated observation, saved state, restart and recovery. Reload from the saved state with local webhook and mail doubles recording identifiers and timestamps.
  - **Check the result** — Assert the expected raise and clear per channel. Restart while raised and check deduplication. Let one channel fail, recover and retry. Success on its peer must not mask that failure or trigger a duplicate on the healthy channel.
  - **Verify** — `make test-monitor`. Assert one raise, bounded retries and one clear per incident. Verify no duplicate burst and no credential in the stored error.
  - **Write up** — Timestamped delivery log by channel and R11 receipt gap.

<a id="ops03"></a>

- [x] **OPS03 · Require a fresh archive before SEL clear** · P1 · No preceding task
  - **Open** — [`services/kvm-hub/routine.py`](../group_07_project-main/services/kvm-hub/routine.py) → `_archive` · [`tests/test_routine.py`](../group_07_project-main/tests/test_routine.py) → `ActionTest` · [Short card](AGENT-TASKS-2026-12-19.md#ops03)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_routine.ActionTest`
  - **Implement** — In `services/kvm-hub/routine.py` inspect the save/propose/approve path. Add a digest and source recheck if missing. Bind archive, server and current log generation to the approval. Keep the narrow routine grant separate from chat.
  - **First step** — Record the approved archive's digest and exact target along with a fingerprint of the log that produced it. Re-read current evidence at the decision boundary. Keep approved routine actions distinct from unrelated model calls.
  - **Check the result** — Append a fake event between proposal and approval, then replace the archived bytes in a fresh run. Both cases must preserve the fake log. A matching single-use approval may call the fake clear once and must preserve the archived evidence.
  - **Verify** — `make test-routine test-hub-gateway`. Simulate failed archive, newly arrived event, changed identity, revoked admin, decline and repeated approval. No clear on drift. Use a fake SEL only.
  - **Write up** — Archive evidence and exact clear-call count in each case.

<a id="ops04"></a>

- [x] **OPS04 · Surface routine outcomes clearly** · P1 · After [OPS03](#ops03)
  - **Open** — [`web/routine.js`](../group_07_project-main/web/routine.js) · [`tests/test_routine.py`](../group_07_project-main/tests/test_routine.py) → `RoutineIntegrationTest` · [Short card](AGENT-TASKS-2026-12-19.md#ops04)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_routine.RoutineIntegrationTest`
  - **Implement** — Use `web/routine.js` and `web/hub.js` for stale timer, archived only, pending admin, declined, blocked and cleared on the correct machine. Keep prior findings and distinguish missing report from no faults.
  - **First step** — Use saved redacted payloads from the sweep and action routes. Key UI rows by target and report ID. Show report time, archive outcome, decision and postcondition independently. Keep pending action controls hidden for unauthorized users.
  - **Check the result** — Resolve a newer declined report before an older pending response. Pending controls must not reappear. Use a missing report and a completed zero-finding report to check distinct empty states. A saved archive cannot imply a completed clear.
  - **Verify** — `node --test tests/routine_ui.test.cjs tests/hub_ui.test.cjs` plus repeated `make test-routine` on Linux. Trace a failed API response without promoting a transient Windows fixture error to a product bug.
  - **Write up** — UI states and reproducible failures with timestamps.
  - **Result · 2026-12-19** — [Issue #89](https://github.com/ShadoHax/ie421fa26/issues/89) updates `web/routine.js` (54 h stale-timer warning, missing-report vs zero-finding states, archive-only rows, independent `data-archive`/`data-decision`/`data-postcondition` fields with target/report row keys, role-gated pending links, `loadGen` race guard, preserved action errors, HTTP status tracing, 401/403 control hiding) and `web/hub.js` (`pollGen` guard in `openFromLink()`). Verified Node `routine_ui` + `hub_ui` (27/27 pass) and baseline `RoutineIntegrationTest` (3/3 OK). Offline only; not deployed or live-verified.

<a id="ops05"></a>

- [x] **OPS05 · Budget storage and test stale SMART reports** · P1 · No preceding task
  - **Open** — [`scripts/storage_status.py`](../group_07_project-main/scripts/storage_status.py) · [`tests/test_storage_status.py`](../group_07_project-main/tests/test_storage_status.py) → `StorageStatusTest` · [Short card](AGENT-TASKS-2026-12-19.md#ops05)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_storage_status.StorageStatusTest`
  - **Implement** — Follow `scripts/storage_status.py`, the storage timer and `docs/STORAGE.md`. Report unavailable SMART separately from healthy, track release, upload, image and data filesystem capacity without deleting anything, and flag stale collection.
  - **First step** — Group monitored paths by actual filesystem identity before summing capacity. Inject saved stat and SMART results with collection times. Separate disk health, free space and report age in the result.
  - **Check the result** — Use two paths on the same disk and one external mount. Count the shared capacity once. Missing SMART, a timed-out probe and an old healthy report must each yield an explicit state. Verify no cleanup callback is invoked.
  - **Verify** — `make test-storage-status test-monitor` with shared mount, missing SSD, full filesystem, absent smartctl and delayed timer. Avoid counting the same volume twice.
  - **Write up** — Capacity assumptions, warning thresholds and user-owned retention choices.
  - **Result · 2026-12-19** — [Issue #92](https://github.com/ShadoHax/ie421fa26/issues/92) extends `scripts/storage_status.py` (`smart_state`, `st_dev`-deduplicated `collect_filesystems()`, `evaluate_report_age()`/`evaluate_report()`, zero deletion), expands `tests/test_storage_status.py` (`make test-storage-status` 8/8 OK, 0 skips), and updates `docs/STORAGE.md` with monitored paths, thresholds, capacity assumptions, and user-owned retention. Live hub verification of `/run/kvm/storage.json` and `GET /api/device/storage` remains open.

<a id="ops06"></a>

- [x] **OPS06 · Build a Grafana server metrics dashboard** · P1 · No preceding task
  - **Open** — [Builder](../group_07_project-main/monitoring/grafana/build.py) · [Workflow](../.github/workflows/grafana.yml) · [Dashboard](../group_07_project-main/monitoring/grafana/server-metrics.json) · [Short card](AGENT-TASKS-2026-12-19.md#ops06)
  - **Baseline** — `make test-monitor`
  - **Implement** — Build an importable dashboard for a selected Linux Node Exporter job and instance. Show OS uptime, scrape status, CPU, memory, filesystems and available hardware temperatures.
  - **First step** — Rebuild the JSON and use the [query fixtures](../group_07_project-main/tests/test_grafana_dashboard.py) to exercise the generated selectors and expressions.
  - **Check the result** — Compare two instances and a second job sharing a name. Verify reboot reset, suppressed readings on stale or failed scrapes, missing sensors and zero-size mounts.
  - **Verify** — `make test-monitor`, synthetic PromQL cases and isolated Grafana import with source binding before publishing the artifact.
  - **Write up** — [Import, evidence limits and rollback](../group_07_project-main/docs/MONITOR.md#grafana-server-metrics).
  - **Result · 2026-12-20 UTC** — [OPS06 #142](https://github.com/ShadoHax/ie421fa26/issues/142) passed 38 synthetic expressions and an eight-panel Grafana import offline. Private target comparison remains open in [R11](REMOTE-ACCEPTANCE-2026-12-19.md#r11).

<a id="fan"></a>

## FAN · Fan control, Redfish and BIOS changes

*Acceptance route · W01, W04, R12*

<a id="fan01"></a>

- [x] **FAN01 · Test loss of fan ownership evidence** · P0 · No preceding task
  - **Open** — [`services/kvm-bmc/fans.py`](../group_07_project-main/services/kvm-bmc/fans.py) → `restore_from_state` · [`tests/test_bmc_fans.py`](../group_07_project-main/tests/test_bmc_fans.py) → `ControllerTest` · [Short card](AGENT-TASKS-2026-12-19.md#fan01)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_fans.ControllerTest`
  - **Implement** — Extend `tests/test_bmc_fans.py` around `services/kvm-bmc/fans.py`. Exercise intentional full mode, crash before takeover, failed file and directory sync, damaged state, restart with changed identity and failed hand-back. Preserve existing durable-intent logic.
  - **First step** — Use the fake clock and backend to capture the order of durable intent, mode readback, takeover and release. Inject one failure before and after each persistence boundary. Reconstruct the controller from the remaining state.
  - **Check the result** — An initially full board must not be forced to a guessed lower mode. A failed sync before takeover permits no new duty request. On identity mismatch or uncertain release, preserve a visible unresolved condition and do not act on the replacement.
  - **Verify** — `make test-bmc-fans`. Verify no takeover after failed persistence, correct saved mode when known and an explicit unresolved fault when restore cannot be confirmed.
  - **Write up** — Ownership and recovery matrix, including BMC network loss.
  - **Offline result · 2026-12-19** — [Issue #27](https://github.com/ShadoHax/ie421fa26/issues/27) (`f7c4b8c`), re-verified on `1aeed44`: WSL `make test-bmc-fans` passed (82/82, 0 skips) with the ownership/recovery matrix recorded on #27. Offline/fakes only; [W01](MANUAL-CHECKLIST-2026-12-19.md#w01)/[W04](MANUAL-CHECKLIST-2026-12-19.md#w04)/[R12](REMOTE-ACCEPTANCE-2026-12-19.md#r12) live fan acceptance remains open.

<a id="fan02"></a>

- [x] **FAN02 · Distinguish attempted restore from confirmed hand-back** · P0 · After [FAN01](#fan01)
  - **Open** — [`services/kvm-bmc/fans.py`](../group_07_project-main/services/kvm-bmc/fans.py) → `release` · [`web/fan_control.js`](../group_07_project-main/web/fan_control.js) · [`tests/test_bmc_fans.py`](../group_07_project-main/tests/test_bmc_fans.py) → `SidecarFanApiTest` · [Short card](AGENT-TASKS-2026-12-19.md#fan02)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_fans.SidecarFanApiTest`
  - **Implement** — In `services/kvm-bmc/main.py` and `web/fan_control.js` make the selected sidecar identity, last good sample, controller owner, restore pending and last confirmed mode visible. Do not conflate raw MCP duty with closed-loop control.
  - **First step** — Start with the controller state returned by the sidecar. Model a requested restoration separately from observed mode and record when the latter was read. Bind the displayed owner to the sidecar target and observation age.
  - **Check the result** — Have the fake write succeed while readback fails or reports a different mode. Keep pending or unknown visible until fresh matching evidence arrives. Swapping to another target must remove the former host's success indicator.
  - **Verify** — `make test-bmc-sidecar test-bmc-fans` and `node --test tests/fan_control_ui.test.cjs`. Inject three stale samples, write refusal, target swap and interrupted restore. Suppress control while identity is uncertain.
  - **Write up** — Operator messages, sidecar limitations and independent cooling fallback.

<a id="fan03"></a>

- [x] **FAN03 · Resolve quiet-profile permission consistency** · P1 · After [UI01](#ui01)
  - **Owner decision (2026-12-19)**: [#194](https://github.com/ShadoHax/ie421fa26/issues/194) allows operators and admins to select `quiet` through both APIs. Automatic takeover and above-default temperature targets require an admin.
  - **Open** — [`src/bmc_proxy.cpp`](../group_07_project-main/src/bmc_proxy.cpp) · [`web/fan_control.js`](../group_07_project-main/web/fan_control.js) · [`tests/test_bmc_proxy.py`](../group_07_project-main/tests/test_bmc_proxy.py) → `BmcProxyTest` · [Short card](AGENT-TASKS-2026-12-19.md#fan03)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_proxy.BmcProxyTest`
  - **Implement** — Compare `src/bmc_proxy.cpp`, `services/kvm-bmc/main.py`, `web/fan_control.js` and role documentation. Present the owner the current matrix. After a decision use one authorization rule across fan and thermal-policy changes. Keep automatic takeover admin-only.
  - **First step** — Tabulate role checks for quiet mode, thermal profile and takeover at the UI, proxy and sidecar. Identify discrepancies and request an owner decision on the minimal permitted roles. Preserve the restrictive behavior where unresolved.
  - **Check the result** — Replay viewer, operator and admin requests for each action with a fake sidecar. Every denial must stop before a backend write. After a decision assert that visibility and server outcome agree, including a stale browser role.
  - **Verify** — `make test-bmc-proxy test-bmc-fans test-frontend` with viewer/operator/admin, direct API and indirect policy change. Confirm floors and hardware protection are unaffected.
  - **Write up** — Recorded decision, both routes' results and any remaining mismatch.

<a id="fan04"></a>

- [x] **FAN04 · Normalize and redact the real BMC dump** · P1 · No preceding task
  - **Open** — [`services/kvm-bmc/probe.py`](../group_07_project-main/services/kvm-bmc/probe.py) → `dump_sections` · [`tests/bmc_dump_fixture.py`](../group_07_project-main/tests/bmc_dump_fixture.py) · [`tests/test_bmc_probe.py`](../group_07_project-main/tests/test_bmc_probe.py) → `BmcDumpFixtureTest` · [Short card](AGENT-TASKS-2026-12-19.md#fan04)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_probe.BmcProbeTest`
  - **Implement** — Follow `services/kvm-bmc/probe.py` and `src/bmc_proxy.cpp`. Build a redacted fixture for a Redfish-capable generation, missing resources, redirected inventory and IPMI fallback. Separate discovery from a full product dump.
  - **First step** — Use a synthetic service root, system, chassis and thermal collection. Put different sentinel strings in an allowed model field and sensitive metadata. Match dump sections to the product response and carry per-section origin and errors.
  - **Check the result** — Remove one collection, supply a non-local resource reference and drop a sensor field in separate cases. The safe fields must remain usable, disallowed resources remain unread and sensitive sentinels stay out of the response, logs and audit.
  - **Verify** — `make test-bmc test-bmc-proxy`. Check vendor identity, sensor units, omissions, missing media paths and redaction of private fields. Retain no credentials.
  - **Write up** — Normalized dump field list and the unverified product export.

<a id="fan05"></a>

- [x] **FAN05 · Validate tuning rollback and stale evidence** · P1 · After [FAN02](#fan02)
  - **Open** — [`services/kvm-hub/thermal_tuning.py`](../group_07_project-main/services/kvm-hub/thermal_tuning.py) → `verify` · [`tests/test_thermal_tuning.py`](../group_07_project-main/tests/test_thermal_tuning.py) → `TunerTest` · [Short card](AGENT-TASKS-2026-12-19.md#fan05)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_thermal_tuning.TunerTest`
  - **Implement** — Extend `services/kvm-hub/thermal_tuning.py` and `tests/test_thermal_tuning.py` with a fake clock, changed sidecar, drifted policy, missing data, approval timeout and breached limit at recheck.
  - **First step** — Create one suggestion with a saved old policy and explicit sensor bounds. Advance the fake clock to just before and just after verification. Vary the sidecar identity, active policy and critical sensor sample independently.
  - **Check the result** — A breached limit on the same unchanged target must exercise the documented rollback and readback. Identity drift or an intervening owner edit must block overwriting the new policy. Missing data must never count as a successful tune.
  - **Verify** — `make test-thermal-tuning test-bmc-fans`. Simulate the 30-minute recheck, including restart across the interval. No tuning on unverified identity. A failed revert remains visible.
  - **Write up** — Proposal-through-recheck timeline, with R12 still separate.

<a id="fan06"></a>

- [x] **FAN06 · Verify BIOS plans preserve cooling intent** · P1 · After [FAN02](#fan02)
  - **Open** — [`services/kvm-hub/bios_optimize.py`](../group_07_project-main/services/kvm-hub/bios_optimize.py) → `_fan_policy` · [`tests/test_bios_optimize.py`](../group_07_project-main/tests/test_bios_optimize.py) → `RedfishIfMatchTest` · [Short card](AGENT-TASKS-2026-12-19.md#fan06)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bios_optimize.RedfishIfMatchTest`
  - **Implement** — In `services/kvm-hub/bios_optimize.py` and `services/kvm-mcp/bios.py` test recorded-checklist versus Redfish pending writes, current thermal policy, snapshot drift, missing ETag and conditional conflict. Preserve admin approval per batch.
  - **First step** — Use one fake registry with a fan-related attribute and one unrelated setting. Compare preview, reviewed change set and actual pending state. Alter the current policy or ETag between review and application.
  - **Check the result** — Expect fresh review on drift, no blind retry on conflict and no applied claim for pending values. A checklist-only board must produce instructions and zero Redfish writes. Record current and pending values side by side.
  - **Verify** — `make test-bios-optimize` and `node --test tests/bios_ui.test.cjs`. Reject changed or stale batch, do not reboot on apply, verify actual values only on fresh post-boot evidence.
  - **Write up** — Before/pending/verified table and exact manual reboot gate.
  - **Offline result · 2026-12-20** — [Issue #211](https://github.com/ShadoHax/ie421fa26/issues/211), tested ref `devin/211-fan06-bios-cooling-intent`: the Dell-style fake registry covers thermal/power-related `SysProfile` and unrelated `ProcVirtualization`; preview, API, reviewed change set and post-write pending state carry current and pending values side by side. Lifecycle evidence: before `SysProfile=PerfPerWattOptimizedDapc` / `ProcVirtualization=Disabled`; approved pending `SysProfile=PerfOptimized` / `ProcVirtualization=Enabled`; pre-reset verification reports `pending`, never applied; only the fake post-boot read verifies them. Attribute snapshot, endpoint metadata, pre-existing pending-write, cooling-policy, approved-payload, exact post-write readback (including a complete future-settings resource projected to effective pending writes) and stale-ETag differences close the batch (`stale`) and refuse retries; a missing ETag after HTTP 428 uses only `If-Match: *` as the pre-existing Redfish fallback. No power/reset call is made by apply. A checklist-only X9 produces manual instructions and zero Redfish writes, with the gate: follow the approved checklist, save/reset, power fully off for 30 s, power on, re-enter setup, record the values again, then Verify. `make test-bios-optimize` passed 33/33, `node --test tests/bios_ui.test.cjs` passed 7/7, and `make test-repo` passed 8/8; offline fakes only, with W04/R12 live acceptance still open.

<a id="exp"></a>

## EXP · Experiment loop and measured validation

*The design and slice breakdown live in [EXPERIMENT-LOOP-2026-12-19.md](EXPERIMENT-LOOP-2026-12-19.md); read it before claiming any card in this group. Live x9-lab use is coordinated in umbrella issue #49. Nothing is automatic: every boot, power action and change application is a separately approved proposal.*

<a id="exp01"></a>

- [x] **EXP01 · Experiment domain model and noise-aware comparison** · P1 · No preceding task
  - **Open** — [`services/kvm-hub/experiment.py`](../group_07_project-main/services/kvm-hub/experiment.py) · [`tests/test_experiment.py`](../group_07_project-main/tests/test_experiment.py) · [Short card](AGENT-TASKS-2026-12-19.md#exp01)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_experiment`
  - **Implement** — Done: catalog, validation, extraction, comparison, verdicts.
  - **Verify** — `make test-experiment` — 33 tests passing at merge, honesty cases first.
  - **Write up** — Merged 2026-12-19 in `9e25c79`, issue #50. No live component.

<a id="exp02"></a>

- [x] **EXP02 · rescue-bench workload runner and hub report ingestion** · P1 · After [EXP01](#exp01)
  - **Open** — [`images/alpine-rescue/runtime/rescue-bench`](../group_07_project-main/images/alpine-rescue/runtime/rescue-bench) · [`images/alpine-rescue/runtime/BENCH.md`](../group_07_project-main/images/alpine-rescue/runtime/BENCH.md) · [`src/experiment_report.cpp`](../group_07_project-main/src/experiment_report.cpp) · [Short card](AGENT-TASKS-2026-12-19.md#exp02)
  - **Baseline** — `python3 -m unittest discover -s images/alpine-rescue/tests -v` and `PYTHONPATH=tests python3 -m unittest -v test_experiment_report_api`
  - **Implement** — Done: runner, poster, overlay wiring, endpoint, shared boot-ingress module.
  - **Verify** — `make test-experiment test-rescue` — includes the real-runner-against-real-endpoint cross test.
  - **Write up** — Merged 2026-12-19, issue #57. No live component; the runner has never executed on a target.

<a id="exp03"></a>

- [x] **EXP03 · Run orchestration state machine** · P1 · After [EXP02](#exp02)
  - **Open** — [EXPERIMENT-LOOP-2026-12-19.md](EXPERIMENT-LOOP-2026-12-19.md) states section · [`services/kvm-hub/experiment.py`](../group_07_project-main/services/kvm-hub/experiment.py) → `validate_run` · [`services/kvm-hub/bios_optimize.py`](../group_07_project-main/services/kvm-hub/bios_optimize.py) for the approval/apply/verify machinery to reuse · [Short card](AGENT-TASKS-2026-12-19.md#exp03)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_experiment test_experiment_report_api`
  - **Implement** — Done: `services/kvm-hub/experiment_orchestrator.py` drives the full state machine; the KEY=VALUE spec is provisioned from the catalog; telemetry comes from the fan controller's tuning history via the new `/thermal-samples` sidecar endpoint; reports correlate by machine-id slug + workload + receive window and are consumed exactly once. Every boot/change step is a proposal in the existing machinery (kind `experiment`).
  - **First step** — Done: `assemble_run` rebuilds monotonic-anchored phase windows, records the target's clock offset as evidence and validates with `experiment.validate_run` before anything enters an arm.
  - **Check the result** — Done in fakes: a missed report deadline aborts with the reason recorded; stale telemetry mid-run aborts; no state transition actuates anything; a failure parks the experiment until the person's explicit retry.
  - **Verify** — `test_experiment_orchestrator` (20 tests) registered in `make test-experiment`.
  - **Write up** — As-implemented section in [EXPERIMENT-LOOP-2026-12-19.md](EXPERIMENT-LOOP-2026-12-19.md): diagram, person-required paths, integration gaps (netboot write grant, local-boot restore, single-server binding).

<a id="exp04"></a>

- [x] **EXP04 · Experiment UI** · P1 · After [EXP03](#exp03)
  - **Open** — [`web/experiments.js`](../group_07_project-main/web/experiments.js) (render logic pure and exported) · [`tests/experiments.test.cjs`](../group_07_project-main/tests/experiments.test.cjs) · [Short card](AGENT-TASKS-2026-12-19.md#exp04)
  - **Implement** — Propose-watch-decide flow with per-metric verdicts and their numbers (median, spread, delta, floor); inconclusive rendered as a measurement outcome with an explanation, never a failure. The decision buttons file ordinary proposals (kind `experiment`), so keep/revert rides the existing approval machinery.
  - **First step** — Fixture-driven rendering of one experiment in each state before any wiring — done: the fixtures drove the render functions before the page logic existed.
  - **Check the result** — Viewer/operator/admin role gating asserted in DOM-level tests: viewers see an inert gated form, operators the active one; decision buttons carry the machine identity.
  - **Verify** — `node --test tests/experiments.test.cjs` (19 tests) plus hub gateway tests; the page satisfies the repository-wide topbar/id invariants.
  - **Write up** — [EXPERIMENTS.md](../group_07_project-main/docs/EXPERIMENTS.md) operator flow notes.

<a id="exp05"></a>

- [x] **EXP05 · Thermal tuning integration** · P2 · After [EXP04](#exp04)
  - **Open** — [`services/kvm-hub/thermal_tuning.py`](../group_07_project-main/services/kvm-hub/thermal_tuning.py) · [`tests/test_thermal_tuning.py`](../group_07_project-main/tests/test_thermal_tuning.py) · [Short card](AGENT-TASKS-2026-12-19.md#exp05)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_thermal_tuning`
  - **Implement** — Done: `validate()` stores the suggestion as a preview plan and creates the experiment with the plan as its change-set; the reconciliation opens the plan's application approval only at the experiment's change gate and ends the validation from the recorded decision, evidence attached.
  - **First step** — Done: `test_a_rule_based_suggestion_becomes_an_experiment_end_to_end` drives one rule-based suggestion end to end as an experiment proposal in fakes.
  - **Check the result** — Done: `test_measurement_refuted_validation_is_withdrawn_with_evidence_and_never_stands` — refuted carries the comparison as evidence, the rollback is proposed (approval-gated), and the pre-experiment policy is what stands. Never-retained is the honest reading of never-applied: the batch arm necessarily measured the change in effect.
  - **Verify** — Done offline: `tests/test_thermal_experiment.py` (10 tests) wired into `make test-thermal-tuning`; `test_thermal_tuning` and the experiment suites green.
  - **Write up** — Done in [EXPERIMENT-LOOP-2026-12-19.md](EXPERIMENT-LOOP-2026-12-19.md): measurement replaced the loosening bets (undo, quieter), not the safety corrections.

<a id="exp06"></a>

- [ ] **EXP06 · x9-lab live validation** · P1 · After [EXP03](#exp03)
  - **Open** — [EXPERIMENT-LOOP-2026-12-19.md](EXPERIMENT-LOOP-2026-12-19.md) safety rules · umbrella issue #49 for the coordination protocol · [Short card](AGENT-TASKS-2026-12-19.md#exp06)
  - **Baseline** — Announce the session in issue #49 before touching the machine; check no other use is in progress.
  - **Implement** — No-op batches first (measurement variance study), then real change batches. Validate the catalog durations against observed thermal time constants.
  - **First step** — One no-op experiment end to end through the product path with the owner watching.
  - **Check the result** — Run-to-run spread of identical arms measured and recorded; the noise floors in `experiment.py` revisited against it.
  - **Verify** — Dated acceptance record: no-op experiment, then one real change with per-metric verdicts.
  - **Write up** — The variance study and the dated acceptance record.
  - **Offline support result · 2026-12-23** — [ShadoHax/ie421fa26#49](https://github.com/ShadoHax/ie421fa26/issues/49): `scripts/analyze_experiment_variance.py` is built as an offline, no-network wrapper that turns an exported product experiment object, API response, or selected state-file record into the canonical no-op variance JSON. It is fixture-tested only and does not satisfy or advance the live x9-lab validation itself.

<a id="exp07"></a>

- [ ] **EXP07 · POST-failure auto-revert and SOL checklist automation** · P2 · After [EXP06](#exp06)
  - **Open** — [`services/kvm-hub/screen_read.py`](../group_07_project-main/services/kvm-hub/screen_read.py) for boot-failure detection input · [`services/kvm-hub/bios_optimize.py`](../group_07_project-main/services/kvm-hub/bios_optimize.py) for the rollback machinery · [Short card](AGENT-TASKS-2026-12-19.md#exp07)
  - **Implement** — Boot-failure detection gates automatic rollback; SOL automation of the X9 recorded-checklist path.
  - **First step** — Offline failure injection: a change batch followed by a simulated POST failure must end in rollback, not in a bricked experiment.
  - **Check the result** — Detection uncertainty never triggers a revert on its own; live only with explicit per-action owner approval.
  - **Verify** — Offline simulation first.
  - **Write up** — Failure-injection matrix and the exact moments a person is still required.
  - **Offline support result · 2026-12-23** — [ShadoHax/ie421fa26#321](https://github.com/ShadoHax/ie421fa26/issues/321): the EXP07a offline slice is built. The orchestrator probes only BIOS-plan batch boots, treats every low-confidence, stale, substituted, non-model, ordinary-POST, kernel/boot or boot-media reading as uncertainty, and on explicit high-confidence POST/firmware error evidence records a `post_failure` incident, abandons the dead measurement and calls the BIOS optimizer's rollback proposal path. The X9 checklist boot-failure mode reverses the reviewed batch when the failed first boot means no post-change record can exist, clearly warning that applied state is assumed. Fixture coverage includes that real checklist composition and proves no power action or rollback execution is automatic. `docs/EXPERIMENTS.md` carries the failure-injection matrix and person-required moments. SOL checklist automation and any hardware validation remain open.

<a id="ag"></a>

## AG · Supervised diagnosis and recovery

*Acceptance route · R10, R13*

<a id="ag01"></a>

- [x] **AG01 · Specify one-server playbook context** · P0 · No preceding task
  - **Open** — [`services/kvm-hub/diagnostic_run.py`](../group_07_project-main/services/kvm-hub/diagnostic_run.py) → `DiagnosticRun` · [`services/kvm-hub/playbook.py`](../group_07_project-main/services/kvm-hub/playbook.py) → `preview` · [`tests/test_playbook.py`](../group_07_project-main/tests/test_playbook.py) → `PlaybookTest` · [Short card](AGENT-TASKS-2026-12-19.md#ag01)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_playbook.PlaybookTest`
  - **Implement** — In `../plans/API-CATALOG.md` specify an additive selected target for preview and start, bound to a validated machine and endpoint revision. Compare `services/kvm-hub/diagnostic_run.py` with `playbook.py`. Explicitly separate hub-local power/LED evidence from selected BMC evidence.
  - **First step** — Draft one example each for preview, start and follow-up. Name the selected machine, stable identity, configuration revision and evidence scope. Define how a missing target behaves with zero, one and two eligible machines before changing either handler.
  - **Check the result** — Trace each fixture through a contract table. A request with two candidates and no choice cannot take the first. A changed endpoint invalidates an old preview. Unmapped hub-local LED state must not be attributed to either server.
  - **Verify** — Write request/response fixtures for two targets, single compatible legacy target, no default, endpoint drift, absent physical link and missing target. Review against `tests/test_playbook.py`.
  - **Write up** — Contract diff with legacy behavior and error states.

<a id="ag02"></a>

- [x] **AG02 · Carry target identity across every playbook step** · P0 · After [AG01](#ag01)
  - **Open** — [`services/kvm-hub/playbook.py`](../group_07_project-main/services/kvm-hub/playbook.py) → `continue_test` · [`tests/test_playbook.py`](../group_07_project-main/tests/test_playbook.py) → `PlaybookTest` · [Short card](AGENT-TASKS-2026-12-19.md#ag02)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_playbook.PlaybookTest`
  - **Implement** — Implement the selected context in `services/kvm-hub/playbook.py` and `hub.py`. Preserve the existing expected-test check. Store the verified target in the session and refuse a changed target at follow-up, image inspection and verification. Do not infer a new host from the current list.
  - **First step** — Resolve the preview choice once at start. Save its validated identity with the existing expected test. Have follow-up, inspection and verification retrieve that tuple from the session and compare it to current inventory immediately before a call.
  - **Check the result** — Pause a read of A, replace its endpoint, select B and finish the old read. No result may be appended to B. Check counters for zero calls to B and zero follow-up calls to the replacement. A valid unchanged session should continue.
  - **Verify** — `make test-playbook test-hub-gateway`. Use two BMCs, no explicit server, rename, replacement, local-only observation, takeover during a pending read and a valid second step. Count per-server calls.
  - **Write up** — Session trace showing preflight, first test, verification and stop reasons.
  - **Result · 2026-12-19** — [Issue #77](https://github.com/ShadoHax/ie421fa26/issues/77) persists validated `target` (`server`, `inventory_id`, non-secret `endpoint_revision`) in `Playbook` sessions and re-verifies it before preview, start, follow-up, image inspection and outcome verification. `PlaybookTest` (22/22) and `PlaybookTargetBindingApiTest` (`test-hub-gateway` 180/180) cover zero/one/two targets, missing alias, drift, in-place replacement, unlinked local LEDs, legacy targetless sessions, paused-read replacement with takeover/switch to B, and per-server call counts. AG03 UI binding and R10 live acceptance remain open.

<a id="ag03"></a>

- [x] **AG03 · Keep diagnosis tied to the displayed machine** · P1 · After [AG02](#ag02)
  - **Open** — [`web/playbook.js`](../group_07_project-main/web/playbook.js) → `expectedTest` · [`tests/playbook_ui.test.cjs`](../group_07_project-main/tests/playbook_ui.test.cjs) · [Short card](AGENT-TASKS-2026-12-19.md#ag03)
  - **Baseline** — `node --test tests/playbook_ui.test.cjs`
  - **Implement** — Wire `web/playbook.js` to the selected target and show scope, proposed test, evidence source and timestamp before running. Prevent stale preview or result application after switch. Display manual-only steps explicitly.
  - **First step** — Associate each preview request and action with the selected machine and a sequence number. On selection change clear actionable preview state and disable follow-up until the new server's result arrives. Show the proposed test ID and observation time.
  - **Check the result** — Return B's preview before A's, then make B's expected test change. A's response must be ignored and B must require fresh review. Confirm takeover cancels any pending automatic UI progression.
  - **Verify** — `node --test tests/playbook_ui.test.cjs tests/diagnostic_run_ui.test.cjs`. Switch machines during preview, remove one, change proposed test and take over. Verify no cross-server history or follow-up.
  - **Write up** — UI sequence for one complete read-only M7 workflow.
  - **Result · 2026-12-19** — [#130](https://github.com/ShadoHax/ie421fa26/issues/130) binds the supervised playbook panel to the `#console=<server>` machine. `console_status.js` requests target-specific previews and serializes overlapping replies; `playbook.js` displays target, proposed test, evidence scope and observation time, echoes server/endpoint revision on start, invalidates preview and in-flight UI actions on target switch, keeps mismatched or unbound legacy sessions inert, labels manual-only steps, and discards pending follow-up success after takeover. `node --test tests/playbook_ui.test.cjs tests/diagnostic_run_ui.test.cjs` passed 10/10 and `make test-frontend` passed 367/367. DOM/fake-server evidence only; R10 live acceptance remains open.

<a id="ag04"></a>

- [x] **AG04 · Verify the triage catalog across Python and JavaScript** · P1 · No preceding task
  - **Open** — [`agent/triage.py`](../group_07_project-main/agent/triage.py) · [`web/triage_rules.js`](../group_07_project-main/web/triage_rules.js) → `triageRecommend` · [`tests/test_triage.py`](../group_07_project-main/tests/test_triage.py) → `TriageTest` · [Short card](AGENT-TASKS-2026-12-19.md#ag04)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_triage.TriageTest`
  - **Implement** — Drive `agent/triage.py` and `web/triage_rules.js` from shared `agent/triage-cases.json`. Cover noisy screen evidence, stale BMC, thermal faults, memory counters, blank panel and conflicting power. Do not trigger remediation from a model label.
  - **First step** — Add one JSON case at a time with distinct competing signals and an explicit ordered expected result. Feed the identical object to Python and JavaScript, extracting the ordered hypothesis IDs, first test and reason category.
  - **Check the result** — Pair an old BMC alarm with a fresh benign report, then a blank screen with valid power evidence. Compare each engine to the fixture. A made-up first-test ID must fail catalog validation.
  - **Verify** — `make test-triage test-frontend`. Compare ordered hypotheses and exact first-test IDs including `read_bmc_sensors`. Flag missing, inconsistent or unknown IDs.
  - **Write up** — Scenario-by-scenario decision table and human rationale.

<a id="ag05"></a>

- [x] **AG05 · Prove recovery stops on incomplete evidence** · P0 · No preceding task
  - **Open** — [`services/kvm-hub/recovery.py`](../group_07_project-main/services/kvm-hub/recovery.py) → `_recheck` · [`tests/test_recovery.py`](../group_07_project-main/tests/test_recovery.py) → `ApprovalTest` · [Short card](AGENT-TASKS-2026-12-19.md#ag05)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_recovery.ApprovalTest`
  - **Implement** — Use `services/kvm-hub/recovery.py` and `tests/test_recovery.py`. Model failed versus unknown OS probes, incomplete audit window, other hosts down, target identity drift and an operator action between suggestion and approval. Preserve the fresh recheck before dispatch.
  - **First step** — Using the fake clock, qualify a single candidate with a known OS probe and fresh history. Alter exactly one prerequisite after suggestion, before approval. Log every probe, audit lookup and simulated power call by target.
  - **Check the result** — An unavailable audit window, recent human action, changed identity or indeterminate probe must stop dispatch. In the control case count one approved fake call and require independent OS evidence before marking recovered.
  - **Verify** — `make test-recovery test-hub-gateway`. Assert no proposal or reset for insufficient evidence, no repeat on ambiguous outcome, one approved fake dispatch and postcondition from the OS check.
  - **Write up** — Timeline for blocked, declined, failed and recovered cases.
  - **Result · 2026-12-19** — [Issue #66](https://github.com/ShadoHax/ie421fa26/issues/66) adds approval-time target binding and peer reachability checks. `ApprovalTest` covers changed host, check, access, removed target, failed or unknown peer, blocked and successful fake dispatch. See the [offline timeline](RECOVERY-EVIDENCE-2026-12-19.md); R13 remains open.

<a id="ag06"></a>

- [x] **AG06 · Recheck approval invariants as a single workflow** · P1 · No preceding task
  - **Open** — [`services/kvm-hub/agent.py`](../group_07_project-main/services/kvm-hub/agent.py) → `_decide_call` · [`tests/test_hosted_agent_approvals.py`](../group_07_project-main/tests/test_hosted_agent_approvals.py) → `ProposalBindingTest` · [Short card](AGENT-TASKS-2026-12-19.md#ag06)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_hosted_agent_approvals.ProposalBindingTest`
  - **Implement** — Use `tests/test_hosted_agent_approvals.py` and `web/hub.js`. Combine duplicate provider IDs, outdated digest, literal boolean checks, policy edits, role revocation, decline, restart and budgeted resumes. Extend existing coverage where combinations are absent.
  - **First step** — Build on the existing two-card fixture. Give provider calls duplicate external IDs but different arguments. Pause one reply, narrow the actor's scope, restart the simulated job and replay the old decision against the other proposal.
  - **Check the result** — Assert the internal proposal identity and original digest control the decision. Reject truthy strings, reuse, drift and expired scope. Record remaining budget across resume. A prior decline stays terminal and memory remains unchanged.
  - **Verify** — `make test-hub-gateway` and `node --test tests/hub_ui.test.cjs`. Check one-use decision, no widened permissions on resume, bounded job and no unattended memory write.
  - **Write up** — Which A1–A11 findings have tests and any remaining reproducer.
  - **Result · 2026-12-19** — [Issue #90](https://github.com/ShadoHax/ie421fa26/issues/90) adds `CombinedWorkflowTest` in `tests/test_hosted_agent_approvals.py` exercising A1–A4, A7, A10, and restart invalidation as two combined HTTP workflows (`test_hosted_agent_approvals` 23/23 OK, `hub_ui.test.cjs` 16/16 pass; A5/A6/A11 remain covered by existing suites). Remaining open reproducer filed as [#107](https://github.com/ShadoHax/ie421fa26/issues/107): `services/kvm-hub/hub.py:979` omits `agent/decide` from `fresh=True`, allowing a cached demoted cookie HTTP 200 within 15 s (not fixed in that change). Follow-up [#107](https://github.com/ShadoHax/ie421fa26/issues/107) now closes that gap offline by rechecking the actor before accepting a decision.

<a id="ag07"></a>

- [x] **AG07 · Design the second supervised repair workflow** · P2 · After [AG02](#ag02), [MED01](#med01), [AG06](#ag06)
  - **Open** — [`services/kvm-mcp/server.py`](../group_07_project-main/services/kvm-mcp/server.py) → `plan_impact` · [`services/kvm-hub/hub.py`](../group_07_project-main/services/kvm-hub/hub.py) → `boot_virtual_media` · [`services/kvm-hub/repair_plan.py`](../group_07_project-main/services/kvm-hub/repair_plan.py) · [`tests/test_repair_plan.py`](../group_07_project-main/tests/test_repair_plan.py) → `RepairPlanTest` · [`tests/test_bmc_mcp.py`](../group_07_project-main/tests/test_bmc_mcp.py) → `PlanImpactTest` · [Short card](AGENT-TASKS-2026-12-19.md#ag07)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_mcp.PlanImpactTest`
  - **Implement** — Add a bounded repair-image plan module under `services/kvm-hub/`. Reuse `plan_impact` in `services/kvm-mcp/server.py` and existing virtual-media orchestration. Bind server, allowlisted image, intended boot and separate approval to a fixed plan. Reject unknown steps. Start with a preview only.
  - **First step** — Design a preview-only record containing a stable plan ID, selected target revision, approved image digest, proposed phases, each approval boundary and observable recovery criteria. Adapt a named impact result into this schema without invoking the executor.
  - **Check the result** — Change the image bytes under the same name, remove the boot capability and add an unknown plan step individually. Each blocks approval. Attach a driver spy that raises on any device call, including a preview with valid inputs.
  - **Verify** — Use `make test-playbook test-bmc-mcp` with image drift, expired approval, unavailable boot method and an unrelated target. Preview must send zero device commands.
  - **Write up** — State diagram, typed schema, manual checkpoint and failure recovery.
  - **Result · 2026-12-20** — [Issue #177](https://github.com/ShadoHax/ie421fa26/issues/177) adds `services/kvm-hub/repair_plan.py`, a pure preview-only planner with a stable exact-plan ID, typed mount/arm/power/observe phases, separate approval and manual power checkpoints, observable recovery criteria, allowlisted image digest binding and machine-readable block reasons. Ten `RepairPlanTest` fixtures cover valid preview stability, same-name image drift, missing capabilities, unknown/reordered/missing steps, expired approval, unrelated target/revision drift, unavailable or persistent boot methods and a driver spy (`make test-playbook` 32/32 OK, `make test-bmc-mcp` 209/209 OK, baseline `PlanImpactTest` 2/2 OK). No executor, device call, live media, deployment or second-playbook live proof is claimed.

<a id="ag08"></a>

- [x] **AG08 · Implement verification and stop states for repair** · P2 · After [AG07](#ag07)
  - **2026-12-20** [AG08 #236](https://github.com/ShadoHax/ie421fa26/issues/236) · Offline on `codex/236-repair-stop`. The repair journal blocks replay and requires independent boot evidence after a supervised reset. R04/R07 live proof remains open.
  - **Open** — [`services/kvm-hub/hub.py`](../group_07_project-main/services/kvm-hub/hub.py) → `rollback_boot` · [`services/kvm-hub/playbook.py`](../group_07_project-main/services/kvm-hub/playbook.py) → `verify_outcome` · [`tests/test_playbook.py`](../group_07_project-main/tests/test_playbook.py) → `PlaybookTest` · [Short card](AGENT-TASKS-2026-12-19.md#ag08)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_playbook.PlaybookTest`
  - **Implement** — In the AG07 module connect approved steps to the existing gateway using an injected executor. Store the plan ID, evidence, phase and terminal status. Require an observed boot result, handle timeout as unknown, expose takeover and no automatic replay.
  - **First step** — Start with an in-memory executor that records phase IDs. Persist pending, dispatched, observing and terminal outcomes before exposing resume. Route user takeover and lost replies to explicit stop states. Reuse the reviewed rollback policy from MED01.
  - **Check the result** — Reload immediately after dispatch with no reply. Only observation is eligible. A matching boot banner from a different host cannot close the plan. An approved success fixture must show one dispatch and independent verification.
  - **Verify** — Test fake success, rejected approval, takeover during wait, lost reply, restart after dispatch and wrong screen. `make test-playbook test-hub-gateway`. Assert rollback occurs only at known-safe phases.
  - **Write up** — Trace and live-proof checklist for the second original F5 playbook.

<a id="ev"></a>

## EV · M8 evaluation and reproducible evidence

*Acceptance route · W10, R13*

<a id="ev01"></a>

- [x] **EV01 · Freeze the experiment before intervention** · P0 · No preceding task
  - **Open** — [`evaluation/fault_run.py`](../group_07_project-main/evaluation/fault_run.py) → `validate_plan` · [`evaluation/score.py`](../group_07_project-main/evaluation/score.py) → `known_test_ids` · [`tests/test_fault_run.py`](../group_07_project-main/tests/test_fault_run.py) → `RecordAndScoreTest` · [Short card](AGENT-TASKS-2026-12-19.md#ev01)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_fault_run.RecordAndScoreTest`
  - **Implement** — Add a reviewed plan schema under `evaluation/` and a validator in `evaluation/fault_run.py`. Include fault type, target alias, approved scope reference, expected tests from `agent/triage.py`, recovery criterion, observer, abort condition and UTC. Keep the preview non-actuating.
  - **First step** — Make the plan validator a pure function. Normalize fault class and first-test IDs before the preview. Save a read-only copy of the reviewed expectations with the run, and compare them on resume before accepting observations.
  - **Check the result** — Change one allowed first test after the preview and resume under the same run ID. Require a mismatch. Also reject unknown IDs, missing observer and empty recovery criteria. The dry-run fake must record no intervention.
  - **Verify** — `make test-evaluation`. Reject unknown tests, empty criteria, wrong target and altered expectations on resume. Dry run must not execute the injection command or approve a reset.
  - **Write up** — Two synthetic sample plans and a normalized plan identifier.

<a id="ev02"></a>

- [x] **EV02 · Keep exactly the current recovery episode** · P0 · After [EV01](#ev01)
  - **Open** — [`evaluation/fault_run.py`](../group_07_project-main/evaluation/fault_run.py) → `hung_os` · [`services/kvm-hub/recovery.py`](../group_07_project-main/services/kvm-hub/recovery.py) → `run_record` · [`tests/test_fault_run.py`](../group_07_project-main/tests/test_fault_run.py) → `HungOsRunTest` · [Short card](AGENT-TASKS-2026-12-19.md#ev02)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_fault_run.HungOsRunTest`
  - **Implement** — The hung-OS path saves the whole `agent/recovery/runs` response. Expose a stable session identifier alongside the generated scenario ID in `services/kvm-hub/recovery.py`. Match the new session, target and injection window before accepting a record. Save only that episode for scoring. Preserve unrelated history on the hub.
  - **First step** — Snapshot known episode IDs before the simulated scenario begins. Join only a newly observed session with the chosen target, scenario and compatible observation interval. Write that matching record to a new artifact without modifying the returned history.
  - **Check the result** — Seed two historical runs plus an overlapping run for B. One unambiguous A record should produce one scored file. Add a second eligible A and require an incomplete result with a reason, never a latest-by-position guess.
  - **Verify** — `make test-evaluation test-recovery` with two preexisting sessions, new session on another host, multiple candidates, no candidate and timeout. Ambiguous evidence is incomplete.
  - **Write up** — Before/after record IDs and why each excluded episode was rejected.

<a id="ev03"></a>

- [x] **EV03 · Record failed attempts without inventing recovery** · P0 · After [EV01](#ev01)
  - **Open** — [`evaluation/fault_run.py`](../group_07_project-main/evaluation/fault_run.py) → `record` · [`evaluation/score.py`](../group_07_project-main/evaluation/score.py) → `incomplete_run` · [`tests/test_fault_run.py`](../group_07_project-main/tests/test_fault_run.py) → `RecordAndScoreTest` · [Short card](AGENT-TASKS-2026-12-19.md#ev03)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_fault_run.RecordAndScoreTest`
  - **Implement** — Extend the manual `record` path in `evaluation/fault_run.py` to emit the scorer's incomplete form for aborted, declined or unobserved recovery. Preserve reason and evidence references. Keep full commands, secrets and raw console text out of shareable metadata.
  - **First step** — Map explicit stop reasons to the existing incomplete representation. Preserve run ID, available times, actor choice if known and redacted evidence references. Use the existing create-only output helper so retries cannot replace earlier evidence.
  - **Check the result** — Record a decline before any action, an abort after suggestion and a missing recovery observation. Score all three. None contributes a completed recovery duration. Reject duplicated IDs and negative time intervals without modifying the original file.
  - **Verify** — `make test-evaluation` with interrupted run, duplicate ID, invalid chronology, omitted first choice and redacted output. Never assign zero TTR to an unfinished run.
  - **Write up** — Examples of completed and incomplete records.

<a id="ev04"></a>

- [x] **EV04 · Distinguish run count from two-fault acceptance** · P0 · After [EV02](#ev02), [EV03](#ev03)
  - **Open** — [`evaluation/score.py`](../group_07_project-main/evaluation/score.py) → `first_test_stats` · [`tests/test_evaluation.py`](../group_07_project-main/tests/test_evaluation.py) → `EvaluationTest` · [Short card](AGENT-TASKS-2026-12-19.md#ev04)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_evaluation.EvaluationTest`
  - **Implement** — In `evaluation/score.py` keep generic counters. Add a separate review summary for distinct fault classes, per-case first-test coverage, unmatched catalog entries, evidence references and outstanding human review. Do not self-certify Live from JSON.
  - **First step** — Partition hardware, replay and incomplete records before computing the additional review table. Track distinct hardware fault types, first tests observed, comparable choices, accepted choices and missing reviews as separate counts.
  - **Check the result** — Two completed hardware repeats of one class give two runs and one distinct class. Add a different replay and the hardware class count stays one. A missing first choice reduces coverage without silently becoming a correct answer.
  - **Verify** — `make test-evaluation` with two hung cases, one hung plus one replay, two distinct hardware fixtures, missing suggestion and unknown catalog. Check rates and coverage denominators separately.
  - **Write up** — JSON table and what remains for the human reviewer.

<a id="ev05"></a>

- [x] **EV05 · Rehearse the boot-failure path against realistic observations** · P1 · After [AG04](#ag04)
  - **Open** — [`evaluation/replay_boot.py`](../group_07_project-main/evaluation/replay_boot.py) → `replay` · [`tests/test_evaluation.py`](../group_07_project-main/tests/test_evaluation.py) → `EvaluationTest` · [Short card](AGENT-TASKS-2026-12-19.md#ev05)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_evaluation.EvaluationTest`
  - **Implement** — Use `evaluation/replay_boot.py` and `tests/test_evaluation.py`. Feed no-device, unrelated banner, blank, stale, healthy recovery and false-positive kernel-only traces to actual triage. Keep all sample records tagged replay.
  - **First step** — Copy the baseline fixture with a deterministic clock. Vary only the observation trace for each case. Record when triage first suggests a test and when the independent recovery condition is satisfied. Leave the replay tag intact.
  - **Check the result** — A generic kernel banner, old successful frame or unrelated boot message cannot end the timer. The positive control preserves the documented 90 synthetic seconds and first choice. Every output must still report zero real hardware cases.
  - **Verify** — `python3 evaluation/replay_boot.py` and `make test-evaluation test-triage`. Baseline is one replay, 90 synthetic seconds, `read_bmc_events` first and zero hardware runs. Negative traces must not score a recovery prematurely.
  - **Write up** — Per-trace result and difference from an injected run.

<a id="ev06"></a>

- [x] **EV06 · Report the wider original evaluation** · P2 · After [EV04](#ev04), [BOOT05](#boot05)
  - **Open** — [`evaluation/score.py`](../group_07_project-main/evaluation/score.py) → `wider_evaluation` · [`evaluation/README.md`](../group_07_project-main/evaluation/README.md) · [`tests/test_evaluation.py`](../group_07_project-main/tests/test_evaluation.py) → `EvaluationTest` · [Short card](AGENT-TASKS-2026-12-19.md#ev06)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_evaluation.EvaluationTest`
  - **Implement** — Add an offline report beside `evaluation/score.py` for operator first choice, agent first choice, verified resolution, assisted/unassisted outcome and TTR by phase. Include boot-mode/link figures when present. Keep wider metrics outside the binding M8 check.
  - **First step** — Join operator and assisted runs only by a reviewed scenario key, comparable environment and matching outcome criterion. Emit phase durations with units, denominators and excluded records. Leave unpaired observations visible separately.
  - **Check the result** — Use one matched pair, one missing baseline, one incomplete case and one replay. Only the matched pair contributes a timing comparison. With zero pairs report unavailable, never a speedup of zero or an inferred improvement.
  - **Verify** — Test missing operator baseline, intervention, partial timing, zero completed cases and mixed replay. Show fractions and missing counts. Avoid claiming a speedup without a matched comparison.
  - **Write up** — Report with separate cohorts and raw evidence references.
  - **Offline result · 2026-12-20** — [Issue #243](https://github.com/ShadoHax/ie421fa26/issues/243) at `9ff8aa7` implements the wider report. Fixture coverage uses one matched operator/agent pair, a missing operator baseline, an incomplete attempt, mixed replay, wrong environment, duplicate agent matches, partial timing, zero completed cases and invalid metadata. Only the exact matched pair contributes total/per-phase `agent_minus_operator` seconds; replay never pools with hardware cohorts. Boot-mode/link figures carry evidence references. `make test-evaluation` passed 41 tests. The report remains offline metadata reduction only; it does not certify live evaluation, human review or M8 acceptance.
  - **Repair result · 2027-01-01** — [Issue #243](https://github.com/ShadoHax/ie421fa26/issues/243) / PR #93 preserves validated metadata on incomplete records, exposes unclassified incomplete attempts separately, counts incomplete and intervention attempts in wider cohort denominators and outcome counts, and keeps incomplete attempts out of recovery-time or matched timing comparisons. `test_evaluation` passed offline; no live evaluation evidence or M8 acceptance is claimed.

<a id="del"></a>

## DEL · Optional delegation beyond supervised workflows

*Acceptance route · Owner opt-in only, R14*

<a id="del01"></a>

- [x] **DEL01 · Turn the delegation preview into a pure policy evaluator** · P2 · After [AG06](#ag06)
  - **Open** — [`../plans/05-agentic-maintenance/AGENT-DELEGATION.md`](05-agentic-maintenance/AGENT-DELEGATION.md) · [`services/kvm-hub/delegation_policy.py`](../group_07_project-main/services/kvm-hub/delegation_policy.py) → `evaluate_delegation` · [`tests/test_delegation_policy.py`](../group_07_project-main/tests/test_delegation_policy.py) → `DelegationPolicyTest` · [Short card](AGENT-TASKS-2026-12-19.md#del01)
  - **Baseline** — `node --test ../plans/05-agentic-maintenance/autonomy-preview.test.cjs`
  - **Implement** — Follow [the delegation proposal](05-agentic-maintenance/AGENT-DELEGATION.md). Add an isolated module beside `agent.py` with explicit owner, target identity, revision, trigger, expiry, typed task, data consent, pauses and limits. Existing role, access and MCP caps remain ceilings.
  - **First step** — Design a pure decision function using supplied time, grant revision, target revision and effective actor permissions. Return a single bounded proposed step or a machine-readable reason for review. Keep scheduling, network and persistence out of this module.
  - **Check the result** — Start with the smallest valid read scope. Independently remove the grant, expire it, change the target and withdraw provider consent. Each case must narrow or stop the proposal. A broad grant never supersedes a read-only actor.
  - **Verify** — Run `node --test ../plans/05-agentic-maintenance/autonomy-preview.test.cjs` plus new Python decision-table tests. Missing grant, untrusted evidence, policy drift and provider disabled must not produce a write.
  - **Write up** — Policy examples and parity differences. Defaults grant nothing.

<a id="del02"></a>

- [x] **DEL02 · Persist and preview a grant with no device calls** · P2 · After [DEL01](#del01)
  - **2026-12-20** [DEL02 #232](https://github.com/ShadoHax/ie421fa26/issues/232) · Offline on `codex/232-grant-preview`. Owner grants persist with revision checks, diagnostic previews and takeover pause. Scheduling and execution remain out of scope.
  - **Open** — [`services/kvm-hub/agent.py`](../group_07_project-main/services/kvm-hub/agent.py) → `AgentConfig` · [`tests/test_hosted_agent_approvals.py`](../group_07_project-main/tests/test_hosted_agent_approvals.py) → `ScopesTest` · [Short card](AGENT-TASKS-2026-12-19.md#del02)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_hosted_agent_approvals.ScopesTest`
  - **Implement** — Add a versioned store and preview handler in `services/kvm-hub/` separate from chat configuration. Require current admin role for widening and revision checks on replacement. Expose denial reasons in `web/hub.js` with owner-visible pause.
  - **First step** — Keep grants in a separate versioned record keyed by owner and target identity. Verify expected revision on save and redact previews. Route pause through the same store so outstanding previews become obsolete on the next read.
  - **Check the result** — Load the same revision twice. Save a narrower scope from A, then reject the stale wider save from B. Reload while paused and compare with an unrelated chat configuration. Preview makes no provider, device or control calls.
  - **Verify** — `make test-hub-gateway test-frontend`. Test stale saves, expiry, manual takeover, target rename and background chat with broad permissions. Use a spy that fails on any device call.
  - **Write up** — Preview payload, actor restrictions and revocation semantics.

<a id="del03"></a>

- [x] **DEL03 · Schedule diagnostics only** · P3 · After [DEL02](#del02)
  - **2026-12-20** [DEL03 #250](https://github.com/ShadoHax/ie421fa26/issues/250) · Offline on `codex/250-diagnostic-queue`. The offline sensor queue deduplicates alerts and local slots across restart with durable budgets. Live scheduling still requires R14. [Module](../group_07_project-main/services/kvm-hub/delegation_queue.py) · [Tests](../group_07_project-main/tests/test_delegation_queue.py) · [Offline contract](../group_07_project-main/docs/DELEGATION.md)
  - **Open** — [`services/kvm-hub/routine.py`](../group_07_project-main/services/kvm-hub/routine.py) → `RoutineActions` · [`tests/test_hosted_agent_approvals.py`](../group_07_project-main/tests/test_hosted_agent_approvals.py) → `JobBudgetTest` · [Short card](AGENT-TASKS-2026-12-19.md#del03)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_hosted_agent_approvals.JobBudgetTest`
  - **Implement** — Use a deterministic queue in a new hub module. Deduplicate a trigger per target, store UTC execution windows with an explicit display timezone, and enforce turn, call, time and spending budgets across resume. Start with one read-only diagnostic.
  - **First step** — Create one read-only diagnostic job type using a fake scheduler and frozen clock. Persist a deduplication key, next eligible UTC instant and remaining budget before yielding. Re-evaluate permissions and pause state before consuming a queued event.
  - **Check the result** — Advance through a repeated local hour, then a missing hour. Restart after enqueue and redeliver the same event. Count at most one eligible execution, one budget debit and zero device mutations. A closed window cannot silently become catch-up work.
  - **Verify** — Test repeated/missing local hour, restart, duplicate alert, missed window, scope loss and pause. Assert no control calls, no repeated charge and no export without consent.
  - **Write up** — Schedule ledger and skip reasons.

<a id="del04"></a>

- [x] **DEL04 · Model exclusive reservations and crash recovery** · P3 · After [DEL03](#del03)
  - **2026-12-20** [DEL04 #251](https://github.com/ShadoHax/ie421fa26/issues/251) · Offline on `codex/251-reservation-recovery`. A simulated identify step shares target locks with manual operations and reconciles uncertain outcomes by reading only. R14 and separate action approvals remain open. [Module](../group_07_project-main/services/kvm-hub/delegation_reservations.py) · [Tests](../group_07_project-main/tests/test_delegation_reservations.py) · [Offline contract](../group_07_project-main/docs/DELEGATION.md)
  - **Open** — [`services/kvm-hub/agent.py`](../group_07_project-main/services/kvm-hub/agent.py) → `call_digest` · [`tests/test_hosted_agent_approvals.py`](../group_07_project-main/tests/test_hosted_agent_approvals.py) → `DelayedReplyTest` · [Short card](AGENT-TASKS-2026-12-19.md#del04)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_hosted_agent_approvals.DelayedReplyTest`
  - **Implement** — Prototype transactional step IDs, target leases, budget reservations and audit intent with a fake executor. Include manual operation contention, cancellation and restart after dispatch. Limit examples to a timed identify LED and separately reviewed planned-start design.
  - **First step** — Represent reserve, journal intent, mock dispatch, observe and release as explicit transitions. Require a persisted unique step ID and target reservation before allowing the fake executor to run. Keep the proposed timed action strictly simulated.
  - **Check the result** — Crash after the mock accepts a step but before success is saved. Restart and submit the same ID concurrently from another actor. Require reconciliation without another dispatch. Missing audit storage must block the first dispatch altogether.
  - **Verify** — Test competing run, audit unavailable, lost reply, stale shutdown record, takeover and actor demotion. Unknown outcome triggers reconciliation reads only. Keep production dispatch disconnected.
  - **Write up** — Concurrency trace and separate owner gates for each future action.

<a id="par"></a>

## PAR · Supermicro parity · read models and per-server UI

*Acceptance route · #18, R05, R14*

<a id="par01"></a>

- [x] **PAR01 · Reconcile the #18 inventory with integrated code** · P1 · No preceding task
  - **Open** — [`../plans/IPMI-CONSOLE-PARITY-2026-12-18.md`](IPMI-CONSOLE-PARITY-2026-12-18.md) · [`services/kvm-mcp/server.py`](../group_07_project-main/services/kvm-mcp/server.py) → `tool_get_boot_device` · [`web/servers.js`](../group_07_project-main/web/servers.js) · [Short card](AGENT-TASKS-2026-12-19.md#par01)
  - **Baseline** — `rg -n "get_boot_device|get_bmc_users|get_bmc_network" services/kvm-mcp/server.py services/kvm-hub/hub.py web/servers.js`
  - **Implement** — Update the [parity matrix](IPMI-CONSOLE-PARITY-2026-12-18.md) in a dated addendum. Check existing tool specs, web routes, SOL, UID, fan mode, boot device and LAN/users against main. Record generation, driver, read/write, UI, test and live evidence separately.
  - **First step** — For each inventory row follow the evidence in order from driver to registered tool, gateway route, UI action, test and dated verification. Begin with boot device, network and user reads from the merged slice. Assign one missing boundary to the next card.
  - **Check the result** — Choose one existing read with no panel and one panel with no target proof. Confirm neither is labeled absent end to end or Live. Check the same operation is not being reassigned under a different generation name.
  - **Verify** — Compare `services/kvm-mcp/server.py` with `web/servers.js` and the route table. One matrix row per capability, no duplicate implementation for #6/#7, no inferred writes from a read.
  - **Write up** — Delta table and smallest unclaimed follow-up.
  - **Result · 2026-12-19** — [Issue #82](https://github.com/ShadoHax/ie421fa26/issues/82) appends the [2026-12-19 UTC Reconciliation Addendum](IPMI-CONSOLE-PARITY-2026-12-18.md#reconciliation-2026-12-19) against `e577e17`, reconciling `#6`, `#7`/`CON05`, `CON01`, `f0fdd43`, `bios.py`, `routine.js`, and the 197-row `role_route_matrix.json`. Flags reads with no panel (`get_boot_device`, `get_bmc_users`, `get_bmc_network`) and panels with no target proof (`#serial-panel`; partial/absent proof on `#inventory-bmc`, `powerControls`, `#fan-control`, `#vmedia-boot`). Docs only (`38/38` links ok, `make test-repo` 8/8 OK). Next unclaimed `#18` slice: [PAR02](#par02).

<a id="par02"></a>

- [x] **PAR02 · Define the shared read adapter** · P1 · After [PAR01](#par01)
  - **Open** — [`services/kvm-mcp/read_adapter.py`](../group_07_project-main/services/kvm-mcp/read_adapter.py) → `adapt_read` · [`tests/test_bmc_mcp.py`](../group_07_project-main/tests/test_bmc_mcp.py) → `ReadAdapterTest` · [Short card](AGENT-TASKS-2026-12-19.md#par02)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_mcp.ParserTest`
  - **Implement** — Under `services/kvm-mcp/` add a typed result for supported, unsupported, partial, denied and unavailable with provenance, sample time and an allowlisted field set. Add scrubbed X9, X10 and unsupported fixtures. Keep generic request forwarding out of the interface.
  - **First step** — Draft a named result object with status, source, observed time, safe fields and bounded reason code. Implement one pure converter for a single read. Classify policy denial before calling the driver and transport failure separately from absence of support.
  - **Check the result** — Use a complete record, empty supported list, missing property, malformed object, denial and timeout. Assert exact output keys. Include a sentinel in an unexpected nested field and check that neither result nor error text contains it.
  - **Verify** — Use a fake driver with valid, missing, empty, malformed, extra-sensitive and timed-out responses. Verify allowlisted fields only and no request on denied access.
  - **Write up** — Fixture contract for PAR03–PAR10 and example refusal.
  - **Result · 2026-12-19** — [Issue #118](https://github.com/ShadoHax/ie421fa26/issues/118) adds [`read_adapter.py`](../group_07_project-main/services/kvm-mcp/read_adapter.py) with typed `supported`/`unsupported`/`partial`/`denied`/`unavailable` results, stable output keys, provenance, sample time, recursive field allowlists and bounded reason codes. `convert_power_state` is the first pure converter; policy denial and capability absence return before a driver call, while timeout, transport failure, malformed data and missing fields are distinct. Scrubbed X9, X10 and unsupported fixtures plus the [fixture contract](../group_07_project-main/docs/BMC-READ-ADAPTER.md) are in place. `ReadAdapterTest` (12/12) and `make test-bmc-mcp` (194/194) passed offline; no live BMC or deployment is claimed.

<a id="par03"></a>

- [x] **PAR03 · Complete network inventory reads** · P1 · After [PAR02](#par02)
  - **Open** — [`services/kvm-mcp/ipmi.py`](../group_07_project-main/services/kvm-mcp/ipmi.py) → `parse_lan_config`/`parse_lan6_config` · [`services/kvm-mcp/network_inventory.py`](../group_07_project-main/services/kvm-mcp/network_inventory.py) → `parse_aten_network_config` · [`tests/test_bmc_mcp.py`](../group_07_project-main/tests/test_bmc_mcp.py) → `ParserTest` · [Short card](AGENT-TASKS-2026-12-19.md#par03)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_mcp.ParserTest`
  - **Implement** — Extend `services/kvm-mcp/ipmi.py` or a focused adapter for hostname, address source, both IP families, DNS, VLAN, LAN mode, link and management ports where the fixture supports them. Preserve existing fields. Omit SNMP communities.
  - **First step** — Start with address source and VLAN only. Extend a copy of the existing LAN text fixture and compare normalized output against the current parser. Add each remaining field family independently, preserving raw unsupported values only when safe.
  - **Check the result** — Include a disabled VLAN, valid numeric zero, second address family and unknown mode. An absent gateway must stay absent. Confirm old keys retain their types and unapproved community or credential fields never reach the result.
  - **Verify** — Test dual stack, omitted gateway, unknown LAN mode, invalid port, truncated replies and secret-shaped fields. Missing must remain unknown.
  - **Write up** — Per-generation availability list and migration notes.
  - **Result · 2026-12-20** — [Issue #133](https://github.com/ShadoHax/ie421fa26/issues/133) extends `parse_lan_config` with explicit unknown network sections, adds `parse_lan6_config`, and introduces [`network_inventory.py`](../group_07_project-main/services/kvm-mcp/network_inventory.py) plus the read-only ATEN `CONFIG_INFO.XML`/`CONFIG_IPV6.XML` path. Fixtures cover dual-stack data, disabled VLAN and valid numeric zero, omitted gateway, unknown mode, invalid port, truncated replies and sentinel/community redaction; existing flat and nested IPv4 fields keep their types. [`BMC-NETWORK-INVENTORY.md`](../group_07_project-main/docs/BMC-NETWORK-INVENTORY.md) records per-generation availability and migration semantics. Offline `ParserTest` passed 10/10 and `make test-bmc-mcp` 199/199. No network write, deployment or live status is claimed.

<a id="par04"></a>

- [x] **PAR04 · Normalize BMC clock and event destinations** · P1 · After [PAR02](#par02)
  - **Open** — [`../plans/IPMI-CONSOLE-PARITY-2026-12-18.md`](IPMI-CONSOLE-PARITY-2026-12-18.md) · [`services/kvm-mcp/server.py`](../group_07_project-main/services/kvm-mcp/server.py) → `tool_get_event_log` · [Short card](AGENT-TASKS-2026-12-19.md#par04)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_fallbacks.RedfishDriverTests`
  - **Implement** — Add focused read models for time, timezone, NTP and syslog in a new MCP module. Preserve raw clock provenance, distinguish local time from UTC and keep destination details restricted.
  - **First step** — Start with the BMC clock sample, explicit offset if supplied and the local observation time. Normalize UTC only for unambiguous samples. Add separate bounded destination summaries for the authorized view and remove endpoint text from general output.
  - **Check the result** — Pair the same wall time with two offsets and no offset. The first two represent different instants. The last stays unqualified. Disabled time sync cannot erase a measured clock. A restricted role sees no destination details.
  - **Verify** — Test unknown zone, clock skew, disabled NTP, empty destinations, multiple destinations and inconsistent firmware flags. Do not change time.
  - **Write up** — Parsed examples and impact on event correlation.
  - **Result · 2026-12-20** — [Issue #137](https://github.com/ShadoHax/ie421fa26/issues/137) adds `clock_inventory.py` and a PAR02 `clock_event_destinations` read. Redfish Manager clock/NTP inventory preserves local time, explicit offsets, UTC qualification and skew; syslog/NTP endpoint details are restricted while counts and enablement stay visible. Fixtures cover unknown/conflicting zones, skew, disabled NTP, empty/multiple destinations, inconsistent flags, redaction, policy denial, capability absence and missing clock data. `make test-bmc-mcp` passed 202/202. See [BMC-CLOCK-INVENTORY.md](../group_07_project-main/docs/BMC-CLOCK-INVENTORY.md); no clock/destination write, deployment or live status is claimed.

<a id="par05"></a>

- [x] **PAR05 · Model BMC-native alerts and PEF** · P1 · After [PAR02](#par02)
  - **Open** — [`../plans/IPMI-CONSOLE-PARITY-2026-12-18.md`](IPMI-CONSOLE-PARITY-2026-12-18.md) · [`services/kvm-monitor/monitor.py`](../group_07_project-main/services/kvm-monitor/monitor.py) → `evaluate_fleet` · [Short card](AGENT-TASKS-2026-12-19.md#par05)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_monitor.FleetAlertTest`
  - **Implement** — Add a separate alert inventory module for destination slots, event filters, policies and action types. Include SMTP state without credentials. Label this source separately from hub notifications.
  - **First step** — Build an offline model with three lists keyed by native slot IDs for destinations, policies and filters. Resolve references without dispatching actions. Keep board-side delivery settings separate from the hub monitor and retain enablement independently.
  - **Check the result** — Include an empty slot, a duplicate ID, an unresolved policy and a filter with an unknown action bit. Mark partial records and render unsupported actions as inert information. Check with a failing sender stub that nothing is delivered.
  - **Verify** — Test empty slots, unknown severity bits, duplicate index, disabled policy, destructive action metadata and redacted SMTP fields. No test message is sent.
  - **Write up** — Alert-to-policy references and ambiguous fields.
  - **Result · 2026-12-19** — [Issue #139](https://github.com/ShadoHax/ie421fa26/issues/139) implements `services/kvm-mcp/alert_inventory.py`: read-only LAN-alert destination, PEF policy/filter, action, ATEN alert-slot and SMTP-state inventory with reference resolution, duplicate/partial marking, inert destructive-action metadata, credential/community redaction and PAR02 adapter bounding. ATEN reads use only `CONFIG_INFO.XML`/`ALERT_INFO.XML`; no test alert or configuration endpoint is called. `docs/BMC-ALERT-INVENTORY.md` records reference semantics and ambiguous fields. Offline validation: focused PAR05 tests 8/8, `test_monitor.FleetAlertTest` 5/5, `make test-bmc-mcp` 202/202, and `make test-repo` 8/8.

<a id="par06"></a>

- [x] **PAR06 · Inspect service availability and session policy** · P1 · After [PAR02](#par02)
  - **Open** — [`../plans/IPMI-CONSOLE-PARITY-2026-12-18.md`](IPMI-CONSOLE-PARITY-2026-12-18.md) · [`services/kvm-mcp/targets.py`](../group_07_project-main/services/kvm-mcp/targets.py) → `public` · [Short card](AGENT-TASKS-2026-12-19.md#par06)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_mcp.TargetsTest`
  - **Implement** — Add read models for HTTP/HTTPS, SSH, iKVM, remote storage, WSMAN, SNMP, web timeout, mouse mode and attach mode. Keep each field independent. Do not add input actions.
  - **First step** — Start with one service and a record of supported, enabled, configured port and observation source. Model each additional service independently. Keep console mouse and media attach options in separate fields without changing active session state.
  - **Check the result** — Disabled HTTPS with a retained port is still disabled. An absent session configuration page cannot erase a known service setting. An unknown attach enumeration gives no permission to send input, attach media or launch a viewer.
  - **Verify** — Fixture tests for disabled service with retained port, unknown enum, absent session page and inconsistent attach state. Ensure no connection secrets reach the UI.
  - **Write up** — Firmware availability and unsupported controls.
  - **Result · 2026-12-20** — [Issue #141](https://github.com/ShadoHax/ie421fa26/issues/141) adds `service_inventory.py` and a PAR02 `service_session_policy` read. HTTP/HTTPS/SSH/iKVM/remote-storage/WSMAN/SNMP keep independent present/enabled/port triples; disabled services retain their port and absent pages erase nothing. Web-session timeout carries its source; mouse/attach modes are observational only and unknown enums grant no input, attach or viewer permission. SNMP communities and unreviewed fields never pass the allowlist. Fixtures cover the disabled-with-port, absent-page, unknown-enum and secret-redaction cases plus policy denial and capability absence. See [BMC-SERVICE-INVENTORY.md](../group_07_project-main/docs/BMC-SERVICE-INVENTORY.md); no write, deployment or Live status is claimed.

<a id="par07"></a>

- [x] **PAR07 · Inspect certificate metadata** · P1 · After [PAR02](#par02)
  - **Open** — [`services/kvm-mcp/certificate_metadata.py`](../group_07_project-main/services/kvm-mcp/certificate_metadata.py) → `adapt_certificate_metadata` · [`tests/test_bmc_fallbacks.py`](../group_07_project-main/tests/test_bmc_fallbacks.py) → `CertificateMetadataTest` · [Short card](AGENT-TASKS-2026-12-19.md#par07)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_fallbacks`
  - **Implement** — Use an established certificate parser in a dedicated MCP read adapter. Return public identity summary, validity window and status only. Preserve an explicit unknown clock or unsupported format state. No private material in fixtures.
  - **First step** — Use a public fixture certificate and the project's existing TLS conventions to design a metadata-only decoder. Pass observation time explicitly. Return the intended identity summary and validity bounds without retaining encoded material or altering connection verification.
  - **Check the result** — Check one instant inside the validity window and one on either side. With no trusted time the temporal conclusion is unknown. A malformed sample yields a bounded reason. Audit output must omit the original certificate and private fields.
  - **Verify** — Check current, expired, not yet valid, malformed and unavailable samples with a fixed clock. Audit contains only the necessary summary.
  - **Write up** — Displayed expiry semantics and future rotation prerequisite.
  - **Result · 2026-12-19** — [Issue #129](https://github.com/ShadoHax/ie421fa26/issues/129) adds [`certificate_metadata.py`](../group_07_project-main/services/kvm-mcp/certificate_metadata.py) behind the PAR02 result boundary. The public fixture proves subject/issuer, DNS/IP SANs, serial, SHA-256 fingerprint and fixed UTC validity bounds without retaining encoded certificate material; fixed clocks on both sides of the window yield `not_yet_valid`/`current`/`expired`, while no trusted clock yields `unknown_time`. Private-key and non-certificate PEM inputs are explicit unsupported formats, malformed and transport failures stay bounded, and policy/capability refusal happens before the read callback. [`BMC-CERTIFICATE-METADATA.md`](../group_07_project-main/docs/BMC-CERTIFICATE-METADATA.md) records display semantics and the future rotation prerequisite; `install.sh` declares `python3-cryptography`. Offline `CertificateMetadataTest` passed 9/9, `test_bmc_fallbacks` 54/54, `make test-bmc-mcp` 203/203, and `make test-install-scripts` 43/43. No BMC retrieval route, deployment or live claim.

<a id="par08"></a>

- [x] **PAR08 · Read external identity and access policy safely** · P2 · After [PAR02](#par02)
  - **Open** — [`services/kvm-mcp/targets.py`](../group_07_project-main/services/kvm-mcp/targets.py) → `allows` · [`services/kvm-mcp/server.py`](../group_07_project-main/services/kvm-mcp/server.py) → `tool_get_bmc_users` · [Short card](AGENT-TASKS-2026-12-19.md#par08)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_mcp.TargetsTest`
  - **Implement** — Create a redacted model for LDAP, AD, RADIUS, IP access rules, SNMP and dynamic DNS enablement. Represent configured sources and rule ordering, never bind credentials, shared secrets or full private records.
  - **First step** — Define a role-restricted summary of provider type, enabled state and rule order. Project only approved fields at the driver boundary and reject an unauthorized caller before loading source configuration. Keep this separate from the existing local account list.
  - **Check the result** — Put fake private strings at the top level, inside nested rules and in a simulated error. Inspect result, display and audit. Rule order must survive normalization. An unknown provider is unsupported and cannot be interpreted as disabled.
  - **Verify** — Verify admin-only access, unknown provider, disabled settings, ordered allow/deny rules and redaction on exception. Fixture inventory only.
  - **Write up** — Non-secret fields and settings requiring separate owner review.
  - **Result · 2026-12-19** — [Issue #155](https://github.com/ShadoHax/ie421fa26/issues/155): `services/kvm-mcp/identity_policy.py` models external providers (type/enablement/server count only), ordered IP access rules and SNMP/dynamic-DNS enablement through the PAR02 boundary. Unknown providers surface `understood: false` and are never read as disabled; secrets at any depth never reach the model. Offline `test_bmc_fallbacks` + `ReadAdapterTest` passed; fixture-only evidence.

<a id="par09"></a>

- [x] **PAR09 · Fill system, sensor, storage and power detail** · P2 · After [PAR02](#par02)
  - **Open** — [`services/kvm-mcp/redfish.py`](../group_07_project-main/services/kvm-mcp/redfish.py) → `_threshold` · [`services/kvm-mcp/server.py`](../group_07_project-main/services/kvm-mcp/server.py) → `tool_get_sensors` · [Short card](AGENT-TASKS-2026-12-19.md#par09)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_fallbacks.RedfishDriverTests`
  - **Implement** — Add small independent parsers under `services/kvm-mcp/` for thresholds, PMBus/power consumption, storage/RAID and POST codes. Start with one missing domain per claim. Preserve original unit, source, history and unsupported state.
  - **First step** — Begin with one missing sensor threshold. Preserve the sensor identifier, threshold kind, unit and original timestamp. Add it to a normalized read without replacing the current measured value. File separate rows for storage, power and POST sequences.
  - **Check the result** — Supply zero and missing thresholds in separate records. Only zero is numeric. For later slices use missing controller versus empty inventory and repeated POST codes with different sequence numbers. Verify the UI never joins board storage to host SMART by label.
  - **Verify** — Compare fixtures with a missing controller, valid zero, inactive drive, missing threshold and out-of-order POST sequence. Keep BMC storage separate from hub SMART.
  - **Write up** — One result table per implemented domain.
  - **Result · 2026-12-20 (thresholds slice)** — [Issue #144](https://github.com/ShadoHax/ie421fa26/issues/144) adds `threshold_inventory.py` and the PAR02 `sensor_thresholds` read. Each threshold preserves sensor identifier, kind, unit, source and firmware timestamp; zero stays numeric while missing stays absent, and the measured value never replaces the threshold. Fixtures cover zero-vs-missing, the newer Sensors collection, legacy Thermal/Power and a sensorless board reporting unsupported. Storage/RAID, PMBus power and POST sequences split into [PAR16](#par16), [PAR17](#par17) and [PAR18](#par18). See [BMC-THRESHOLD-INVENTORY.md](../group_07_project-main/docs/BMC-THRESHOLD-INVENTORY.md); no write, deployment or Live status is claimed.

<a id="par10"></a>

- [x] **PAR10 · Expose supported reads through a narrow gateway** · P1 · After [PAR02](#par02)
  - **Open** — [`services/kvm-mcp/server.py`](../group_07_project-main/services/kvm-mcp/server.py) → `tool_get_boot_device` · [`services/kvm-hub/hub.py`](../group_07_project-main/services/kvm-hub/hub.py) → `dispatch` · [`tests/test_hub_gateway.py`](../group_07_project-main/tests/test_hub_gateway.py) → `HubApiTest` · [Short card](AGENT-TASKS-2026-12-19.md#par10)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_hub_gateway.HubApiTest`
  - **Implement** — Register the PAR02 adapters incrementally in `services/kvm-mcp/server.py` and `services/kvm-hub/hub.py`. Start with existing `get_boot_device`, `get_bmc_users` and `get_bmc_network`. Require named, endpoint-bound, role-appropriate reads. Give user and network details a deliberate role policy.
  - **First step** — Choose one named read and map its fixed route to a known handler and result schema. Resolve the requested machine and current endpoint, then enforce role and target policy before any driver invocation. Keep the sensitive reads independently gated.
  - **Check the result** — Ask for an unknown capability, remove the target, narrow the role and switch the endpoint while a fake response is pending. Require zero cross-target delivery. Successful replies contain only the reviewed fields for that route.
  - **Verify** — `make test-bmc-mcp test-hub-gateway`. Test missing target, role downgrade, stale endpoint, unsupported driver and read-only access. Confirm no arbitrary tool name, URL or unfiltered driver payload crosses the browser boundary.
  - **Write up** — Exact API, permissions and extension recipe for each subsequent adapter.

<a id="par11"></a>

- [x] **PAR11 · Build the server information section** · P1 · After [PAR10](#par10)
  - **Open** — [`web/servers.js`](../group_07_project-main/web/servers.js) → `selectServer` · [`web/servers.html`](../group_07_project-main/web/servers.html) · [Short card](AGENT-TASKS-2026-12-19.md#par11)
  - **Baseline** — `make test-frontend`
  - **Implement** — Add an isolated panel module beside `web/servers.js` and one mount point in `web/servers.html`. Display available system, management, users, boot and fan data without exposing credentials. Include source, age, refresh and partial-error states.
  - **First step** — Create the panel with one mount point and a view model keyed by server and selection generation. Render one domain at a time, with independent timestamp and error state. Clear restricted information immediately when permissions change.
  - **Check the result** — Delay A's users response, switch to B and resolve A last. No A row can appear in B. Return a partial boot result while inventory succeeds. Confirm keyboard focus survives refresh and one failed subsection cannot blank the panel.
  - **Verify** — `make test-frontend` with rapid selection, revoked admin, unsupported field, slow user list and old server reply after switch. Check narrow screen and keyboard navigation.
  - **Write up** — Panel states and list of further adapters to register.

<a id="par12"></a>

- [x] **PAR12 · Expose controlled boot-device editing** · P1 · After [PAR11](#par11), [MED01](#med01)
  - **Open** — [`services/kvm-mcp/server.py`](../group_07_project-main/services/kvm-mcp/server.py) → `tool_set_boot_device` · [`services/kvm-mcp/ipmi.py`](../group_07_project-main/services/kvm-mcp/ipmi.py) → `parse_boot_flags` · [`tests/test_bmc_mcp.py`](../group_07_project-main/tests/test_bmc_mcp.py) → `X9DriverTest` · [Short card](AGENT-TASKS-2026-12-19.md#par12)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_mcp.X9DriverTest`
  - **Implement** — Use canonical `get_boot_device` and `set_boot_device` through an explicitly authorized target route and new boot panel. Separate one-time and persistent, legacy and EFI, clear and set. Require current-state review and readback. Never implicitly restart.
  - **First step** — In tests first read the canonical current override, bind its observed revision and the requested mode to one reviewed change and share the existing target boot lock. After an authorized fake setter call, re-read using the same driver.
  - **Check the result** — Run a consumed one-time override, a changed firmware mode, a competing media boot and a stale confirm. Only an unchanged reviewed fixture reaches the setter. Check requested versus read-back values and zero power calls in every case.
  - **Verify** — Test consumed/invalid override, unsupported device, stale/current comparison, boot lock contention and denied change. No power call permitted. Run gateway and frontend suites.
  - **Write up** — Original choice, applied response, independent readback and unknown handling.

<a id="par13"></a>

- [x] **PAR13 · Expose bounded chassis identification** · P1 · After [PAR11](#par11)
  - **Open** — [`services/kvm-mcp/server.py`](../group_07_project-main/services/kvm-mcp/server.py) → `tool_identify_led` · [`web/servers.js`](../group_07_project-main/web/servers.js) → `powerControls` · [Short card](AGENT-TASKS-2026-12-19.md#par13)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_mcp.X9DriverTest`
  - **Implement** — Wrap `identify_led` in a separate named server route. Limit the initial UI to a timed identify request with exact target and access confirmation. Disable on unsupported drivers and do not offer forced continuous mode.
  - **First step** — Reuse the selected-target control pattern for one finite duration supported by the driver. Enforce its range at the named handler, bind confirmation to the current target and disable duplicate submission while the fake request is pending.
  - **Check the result** — Try zero, an unsupported duration and a second click after changing selection. No additional driver call is permitted. On success show that the request was accepted. Keep visual confirmation of the physical LED as a separate unfilled field.
  - **Verify** — Test read-only denial, double-click, moved focus, invalid duration and honest command acknowledgement. Verify one audited fake call and a distinct physical confirmation field.
  - **Write up** — Permissions and operator confirmation flow.

<a id="par14"></a>

- [x] **PAR14 · Offer per-target fan visibility and guarded mode controls** · P1 · After [PAR11](#par11), [FAN02](#fan02)
  - **Open** — [`services/kvm-mcp/server.py`](../group_07_project-main/services/kvm-mcp/server.py) → `tool_get_fan_status` · [`services/kvm-bmc/fans.py`](../group_07_project-main/services/kvm-bmc/fans.py) → `state` · [`web/servers.js`](../group_07_project-main/web/servers.js) · [Short card](AGENT-TASKS-2026-12-19.md#par14)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_fans.ControllerTest`
  - **Implement** — Integrate `get_fan_status` in the selected server view. Label readback versus last requested. Gate proposed mode/duty actions on supported driver, ownership, thermal evidence and operator policy. Avoid a competing writer when the controller owns a zone.
  - **First step** — Start with a read-only row showing observed mode, duty source, freshness and controller owner. Derive eligibility from target identity, driver support, known thermal state and policy. Leave controls unavailable while ownership is ambiguous.
  - **Check the result** — Set one fake board to controller-owned and another to manual with missing telemetry. Both block proposed duty changes. Drop the admin role before confirmation and verify no write. Compare a requested duty to a different measured value.
  - **Verify** — Test refused X9 writes, unknown duties, X10 matching/mismatched sidecar, stale sensors and actor loss with fakes. Do not lower real duties.
  - **Write up** — Read/write eligibility matrix and reasons controls are blocked.
  - **Result · 2026-12-20** — [Issue #179](https://github.com/ShadoHax/ie421fa26/issues/179): `GET bmc/<server>/fan-status` augments the driver read with the sidecar ownership probe (three-valued `controlled` — unreachable means unknown, never permission) and the gateway's one-source `writes` eligibility verdict with reasons. `POST fan-mode`/`fan-duty` mirror reviewed-state editing: exact target-bound confirm, reviewed mode/zones echo re-read under the per-server fan lock, hard gates on controller ownership, damaged ownership evidence and missing fresh fan telemetry; X9 refused duty writes answer 409 unsupported. The panel labels readback versus last-requested and renders dead controls with the gateway's own reasons. Offline gateway/panel tests passed with fakes (matching/mismatched sidecar, probe loss, stale sensors, refused boards, role drops); no real duties were lowered, no deployment, no Live status.

<a id="par15"></a>

- [x] **PAR15 · Complete event review and save** · P2 · After [PAR11](#par11), [OPS03](#ops03)
  - **2026-12-20** [PAR15 #239](https://github.com/ShadoHax/ie421fa26/issues/239) · Offline on `codex/239-event-review`. Recent event review now filters and exports redacted pages separately from archive approval. Firmware acknowledgement writes remain unavailable.
  - **Open** — [`services/kvm-mcp/server.py`](../group_07_project-main/services/kvm-mcp/server.py) → `tool_get_event_log` · [`web/bmc_monitoring.js`](../group_07_project-main/web/bmc_monitoring.js) → `eventsList` · [`services/kvm-hub/routine.py`](../group_07_project-main/services/kvm-hub/routine.py) → `_archive` · [Short card](AGENT-TASKS-2026-12-19.md#par15)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_routine.ActionTest`
  - **Implement** — Extend event UI with bounded pagination/filtering, redacted export, and acknowledgement state only for supported firmware. Link to existing archived clear approval. Never conflate hide, acknowledge and erase.
  - **First step** — Index the bounded event view by target, log generation and event identity. Merge overlapping pages without moving local filters into the underlying history. Export only visible reviewed fields and link any clear request to the archive workflow.
  - **Check the result** — Load two pages sharing an event, then insert an older event and change the filter. Count unique rows, preserve unfiltered entries and check exported rows. Unsupported acknowledgement stays disabled and a newly changed log invalidates its prior clear review.
  - **Verify** — Test duplicated pages, late entries, malformed times, unsupported acknowledgement and stale clear proposal. Verify filtering never mutates the underlying log.
  - **Write up** — Timeline and exported-field whitelist.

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
  - **Open** — [`services/kvm-mcp/read_adapter.py`](../group_07_project-main/services/kvm-mcp/read_adapter.py) → `adapt_read` · [`services/kvm-mcp/network_inventory.py`](../group_07_project-main/services/kvm-mcp/network_inventory.py) → `parse_aten_network_config` · [`../plans/IPMI-CONSOLE-PARITY-2026-12-18.md`](IPMI-CONSOLE-PARITY-2026-12-18.md) → Dynamic DNS · [Short card](AGENT-TASKS-2026-12-19.md#par19)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_ddns_inventory` initially fails because no dedicated Dynamic DNS module exists.
  - **Implement** — Add `services/kvm-mcp/ddns_inventory.py` and a dedicated fixture module. Parse only the four public values exposed by the ATEN `DDNS_INFO.XML` form (`enable`, `dns_server`, `hostname`, `enable_auth`) and the matching Supermicro OEM `ipmi oem x10cfg ddns list` rows. Keep generic IPMI separate: ordinary `lan print` does not publish this DDNS state. Never copy TSIG files, key material or unknown XML attributes.
  - **First step** — Parse one synthetic ATEN reply and one synthetic OEM text reply into the same four-field report, then merge matching reports with per-field source lists. Treat empty/`null` as unpublished, preserve a reported `0.0.0.0`, and do not expand the firmware's `#host.#domain` template.
  - **Check the result** — Matching sources reinforce one value; conflicting non-null sources produce `state: "conflict"` plus bounded observations rather than source-order arbitration. Disabled or empty server/hostname values stay null. Malformed XML and unrelated command output are rejected; truncated command output leaves only the missing lines unknown.
  - **Verify** — `PYTHONPATH=tests python3 -m unittest -v test_ddns_inventory`; `make test-bmc-mcp test-hub-gateway`. Assert exact PAR02 keys, policy/capability refusal before invocation, missing enablement as partial, sentinel/key-material redaction and absence of write or key-upload entry points.
  - **Write up** — [`BMC-DDNS-INVENTORY.md`](../group_07_project-main/docs/BMC-DDNS-INVENTORY.md) with surfaces, conflict/null semantics, key-material boundary and the remaining driver/gateway integration work.
  - **Result · 2026-12-23** — [Issue #300](https://github.com/ShadoHax/ie421fa26/issues/300) adds the parser/normalizer/PAR02 adapter, synthetic ATEN/OEM/read-adapter fixtures and documentation. Focused `test_ddns_inventory` passed 12/12 and `make test-bmc-mcp` passed 294/294. Offline fixture evidence only; no integrated driver read, gateway, UI, write, deployment or Live status is claimed.

<a id="adm"></a>

## ADM · Supermicro parity · proposed administration and maintenance

*Acceptance route · #18, owner design decision before writes*

<a id="adm01"></a>

- [x] **ADM01 · Define a common change-review contract** · P2 · After [PAR10](#par10), [AG06](#ag06)
  - **Open** — [`../plans/API-CATALOG.md`](API-CATALOG.md) · [`services/kvm-hub/agent.py`](../group_07_project-main/services/kvm-hub/agent.py) → `call_digest` · [`tests/test_hosted_agent_approvals.py`](../group_07_project-main/tests/test_hosted_agent_approvals.py) → `DecisionApiTest` · [Short card](AGENT-TASKS-2026-12-19.md#adm01)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_hosted_agent_approvals.DecisionApiTest`
  - **Implement** — Draft typed per-operation schemas in `../plans/API-CATALOG.md` with before/after, target identity, actor, capability, upstream revision, expiry, exact confirmation, audit and explicit recovery path. Add offline validators in a new hub module. No universal passthrough.
  - **First step** — Draft one typed preview envelope with operation-specific allowed fields, current and requested state, actor, target revision, evidence and expiry. In a proposed offline validator return reviewable, denied or needs-reconciliation. Supply no execution transport.
  - **Check the result** — Change one field after review and try the old confirmation, another actor and an expired approval. All must be non-executable. A lost acknowledgement leaves an unresolved record. A successful fixture produces a preview only.
  - **Verify** — Reject unspecified arguments, stale state, missing recovery, wrong principal, expired/replayed approval and ambiguous timeout. Do not dispatch on any failed check.
  - **Write up** — Review envelope, decision matrix and candidate driver boundaries.
  - **Offline result · 2027-01-01** — [Issue #233](https://github.com/ShadoHax/ie421fa26/issues/233) / PR uiuc-ie421-hft-tech-fall-2026/group_07#28 adds `services/kvm-hub/change_review.py` and `tests/test_change_review.py`. Typed per-operation envelopes bind before/after state, target identity, actor capability, upstream revision, expiry and an explicit recovery path; confirmations bind the exact envelope digest, so post-review edits, actor switches, expiry, replay and ambiguous timeouts all fail validation, and the module supplies no execution transport. 26 focused tests pass in the merged tree (`test_change_review`); no dispatch path exists. Offline fixtures only; no live BMC write or hardware verification is claimed.

<a id="adm02"></a>

- [x] **ADM02 · Plan BMC account lifecycle changes** · P2 · After [ADM01](#adm01), [PAR08](#par08)
  - **Open** — [`services/kvm-mcp/ipmi.py`](../group_07_project-main/services/kvm-mcp/ipmi.py) → `parse_user_list` · [`services/kvm-mcp/server.py`](../group_07_project-main/services/kvm-mcp/server.py) → `tool_get_bmc_users` · [Short card](AGENT-TASKS-2026-12-19.md#adm02)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_mcp.ParserTest`
  - **Implement** — Model create, privilege change, disable and delete separately under `services/kvm-mcp/`. Reconcile generation-specific privilege names and protected slots. Require verified alternate access, protect the last admin and keep values outside audit and history.
  - **First step** — Use fictional slot records with enabled status, privilege, protected flag and evidence of a separate recovery administrator. Model one transition at a time starting with a temporary account disable. Keep all authentication material out of the review object.
  - **Check the result** — Preview disabling the last administrator, a reserved slot and the current operator with no alternate access. Each must be refused. A readback disagreement after a simulated accepted step remains unresolved and must not remove another account.
  - **Verify** — Use fictional accounts. Test duplicate, reserved slot, self-lockout, temporary account disable, failed readback and partial rollback. No real account changes.
  - **Write up** — Lifecycle state table and missing firmware support.
  - **Offline result · 2027-01-01** — [Issue #278](https://github.com/ShadoHax/ie421fa26/issues/278) / PR uiuc-ie421-hft-tech-fall-2026/group_07#38 adds `services/kvm-mcp/account_lifecycle.py` and `tests/test_account_lifecycle.py`. Create, privilege change, enable, disable and delete are separate typed transitions over fictional slots; access-losing transitions require a verified alternate path and can never remove the last enabled administrator, a protected slot or the actor’s own last path, and a disagreeing readback leaves the model unresolved and refusing further account removal. 20 focused tests pass in the merged tree (`test_account_lifecycle`). Offline fixtures only; no real account change or hardware verification is claimed.

<a id="adm03"></a>

- [x] **ADM03 · Plan address and interface changes** · P2 · After [ADM01](#adm01), [PAR03](#par03)
  - **Open** — [`services/kvm-mcp/ipmi.py`](../group_07_project-main/services/kvm-mcp/ipmi.py) → `parse_lan_config` · [`services/kvm-mcp/targets.py`](../group_07_project-main/services/kvm-mcp/targets.py) → `control_endpoint` · [Short card](AGENT-TASKS-2026-12-19.md#adm03)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_mcp.TargetsTest`
  - **Implement** — Build a dry-run diff for static/DHCP, VLAN, DNS, hostname, IPv6 and interface mode. One operation type per follow-up. Require recovery contact, alternative path and pre-change backup. No live routing changes.
  - **First step** — Start with a single simulated address-source change. Render old versus proposed values, affected sessions, expected device identity, known recovery route, owner and a bounded observation window. Keep unrelated settings unchanged.
  - **Check the result** — Simulate a new endpoint returning the wrong board, no endpoint at all and the intended board with unchanged settings. Require distinct unresolved outcomes. No simulated retry or rollback may act on an unconfirmed machine.
  - **Verify** — Simulate lost access after commit, unchanged reachability, unavailable rollback and an unexpected peer at the new endpoint. Stop rather than retry on uncertain identity.
  - **Write up** — Recovery worksheet and allowed transitions.
  - **Offline result · 2027-01-01** — [Issue #281](https://github.com/ShadoHax/ie421fa26/issues/281) / PR uiuc-ie421-hft-tech-fall-2026/group_07#101 adds `services/kvm-mcp/network_change_plan.py` and `tests/test_network_change_plan.py`. One dry-run diff at a time models address source, VLAN, DNS, hostname, IPv6 and interface mode with a required recovery route and bounded observation window; after a simulated commit the readback separates no_endpoint, wrong_board and settings_diverged, and neither retry nor rollback may act while endpoint identity is unconfirmed. 12 focused tests pass in the merged tree (`test_network_change_plan`). Offline fixtures only; no live routing change or hardware verification is claimed.

<a id="adm04"></a>

- [x] **ADM04 · Model certificate replacement** · P2 · After [ADM01](#adm01), [PAR07](#par07)
  - **Open** — [`services/kvm-mcp/web.py`](../group_07_project-main/services/kvm-mcp/web.py) → `ssl_context` · [`services/kvm-mcp/targets.py`](../group_07_project-main/services/kvm-mcp/targets.py) → `control_endpoint` · [Short card](AGENT-TASKS-2026-12-19.md#adm04)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_fallbacks`
  - **Implement** — Separate certificate/key validation from activation. Use maintained libraries and in-memory test fixtures, check intended identity, expiration, operator recovery and post-restart readback. Exclude secret values from logs and model context.
  - **First step** — Reuse the public metadata view from PAR07. Design separate local validation, reviewed activation intent and independent post-change identity verification. Keep any secret input transient and outside the serialized preview and test history.
  - **Check the result** — Use disposable library-generated fixtures. Show rejection of a mismatched pair, wrong identity and validity outside the accepted window. Simulate an interrupted activation and require independent observed identity before completion. Check the serialized form for private bytes.
  - **Verify** — Reject mismatched material, invalid validity, stale device and interrupted activation. Require explicit independent verification before recording success.
  - **Write up** — Rotation states and recovery owner.
  - **Offline result · 2027-01-01** — [Issue #370](https://github.com/ShadoHax/ie421fa26/issues/370) / PR #90 adds `services/kvm-hub/cert_replacement.py`, `tests/test_cert_replacement.py` and `docs/ADM04-CERTIFICATE-REPLACEMENT.md`. The offline model validates pair, identity and validity window, separates reviewed activation intent and approval, treats interruption as unverified, and requires independent post-restart identity readback before success; serialized reports reject secret or raw key material. `make test-adm-plans` passed 62/62 across the ADM04/05/07-12 offline models. Offline fixtures only; no live BMC write, dispatch, reset, update or hardware verification is claimed.

<a id="adm05"></a>

- [x] **ADM05 · Model alert destination and PEF edits** · P2 · After [ADM01](#adm01), [PAR05](#par05)
  - **Open** — [`../plans/IPMI-CONSOLE-PARITY-2026-12-18.md`](IPMI-CONSOLE-PARITY-2026-12-18.md) · [`services/kvm-monitor/monitor.py`](../group_07_project-main/services/kvm-monitor/monitor.py) → `Notifier` · [Short card](AGENT-TASKS-2026-12-19.md#adm05)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_monitor.NotifierTest`
  - **Implement** — Build a preview for adding, changing or deleting one destination, followed by a separate filter/policy preview. Use the exact generation-specific enum model and keep actions that change power disabled.
  - **First step** — Create separate preview documents for one destination slot and one filter reference. Resolve the proposed slot against PAR05's reviewed snapshot. Include a reference count before any removal and keep unsupported event actions unavailable.
  - **Check the result** — Remove a referenced destination in a copy of the model and expect a blocked preview. Compare an empty slot with an occupied disabled slot. Unknown bits and disruptive actions cannot become default values. A sender spy must remain idle.
  - **Verify** — Test dangling policy references, unknown flags, duplicate index, disabled destinations and rejected disruptive action. No external messages from fixtures.
  - **Write up** — Action matrix distinguishing hub delivery and BMC alert tests.
  - **Offline result · 2027-01-01** — [Issue #371](https://github.com/ShadoHax/ie421fa26/issues/371) / PR #95 adds `alert_pef_plan.py` and `docs/ADM05-ALERT-PEF-PLAN.md`. Destination, filter and policy previews are separate, referenced or disabled destinations block removal/use, unknown flags and power-changing actions stay denied, approval is digest-bound, and fixture sender spies remain idle. `make test-adm-plans` passed 62/62 across the ADM04/05/07-12 offline models. Offline fixtures only; no live BMC write, dispatch, reset, update or hardware verification is claimed.

<a id="adm06"></a>

- [x] **ADM06 · Model time, logging and session changes** · P2 · After [ADM01](#adm01), [PAR04](#par04), [PAR06](#par06)
  - **Open** — [`../plans/IPMI-CONSOLE-PARITY-2026-12-18.md`](IPMI-CONSOLE-PARITY-2026-12-18.md) · [`services/kvm-mcp/sol.py`](../group_07_project-main/services/kvm-mcp/sol.py) → `session` · [Short card](AGENT-TASKS-2026-12-19.md#adm06)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_serial_api.SerialTest`
  - **Implement** — Use one small adapter per claim for time/NTP, SMTP/syslog, mouse mode, attach mode or web timeout. Validate against the PAR read model. Require a fresh diff and explicit warning for session disruption.
  - **First step** — Start with one session-timeout preview using PAR06's existing value and supported units. Display any active viewer or serial session that may be interrupted. Keep time, remote logging and attachment settings as separate future previews.
  - **Check the result** — Shorten the simulated timeout below current session age, then expire the reviewer or move the fixture clock backward. Require renewed review. A partial result cannot be silently retried or take an existing console.
  - **Verify** — Fake clock jump, expired session, remote console in use, unavailable service and partial update. Confirm no silent retry, session takeover or unintended eject.
  - **Write up** — One field group per patch and its readback test.
  - **Offline progress · 2027-01-01** — [Issue #372](https://github.com/ShadoHax/ie421fa26/issues/372): first slice adds `services/kvm-mcp/session_change_plan.py` and `tests/test_session_change_plan.py` (14 tests pass in WSL). The web-timeout preview enforces fresh inventory, review expiry and backward-clock renewal, surfaces interrupted and uncertain-age sessions, requires explicit disruption acknowledgement, and its commit readback never licenses silent retry. The time/NTP adapter followed in the same branch: `services/kvm-mcp/time_change_plan.py` and `tests/test_time_change_plan.py` (21 tests pass in WSL) — manual time under NTP refuses without acknowledgement, backward and large clock jumps surface audit-ordering and session-expiry warnings, and disabling NTP warns that the clock is left free-running. The mouse/attach adapter followed in the same branch: `services/kvm-mcp/console_mode_change_plan.py` and `tests/test_console_mode_change_plan.py` (22 tests pass in WSL) — `unknown` is never a valid target, a mouse-mode switch with an active console requires disruption acknowledgement, a move to `detach` with active sessions requires explicit eject acknowledgement, and uncertain session state is itself blocking. The alerting adapter completed the set in the same branch: `services/kvm-mcp/alerting_change_plan.py` and `tests/test_alerting_change_plan.py` (23 tests pass in WSL) — an unavailable or unverified service refuses, removals must name inventoried destinations, stripping a channel of every destination requires explicit silence acknowledgement, and a partial application is diverged, never applied. With all five field groups modeled (web timeout, time/NTP, mouse mode, attach mode, SMTP/syslog) and the verify matrix covered by fixtures, the card's offline deliverable is complete and the card is checked from the merge of uiuc-ie421-hft-tech-fall-2026/group_07#112; live readback against a real BMC remains a separate acceptance gate.

<a id="adm07"></a>

- [x] **ADM07 · Keep sensitive service policy changes isolated** · P3 · After [ADM01](#adm01), [PAR08](#par08)
  - **Open** — [`services/kvm-mcp/targets.py`](../group_07_project-main/services/kvm-mcp/targets.py) → `allows` · [`../plans/IPMI-CONSOLE-PARITY-2026-12-18.md`](IPMI-CONSOLE-PARITY-2026-12-18.md) · [Short card](AGENT-TASKS-2026-12-19.md#adm07)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_mcp.TargetsTest`
  - **Implement** — Prepare independent disabled plans for directory providers, access lists, ports, dynamic DNS, SNMP, KCS, SSDP and vendor authentication policy. One capability per claim. Preserve local recovery, existing authentication and transport protections. Unknown firmware remains unsupported.
  - **First step** — Choose one provider or service from PAR08. Model prerequisites and protections that must survive a change, including working local recovery, a supported management channel and verified authorization. Keep defaults unavailable without sufficient evidence.
  - **Check the result** — Remove the last recoverable administration path, submit contradictory ordered rules and supply an unknown firmware enum. Each must return a clear blocked reason. Verify the original configuration object is byte-for-byte unchanged.
  - **Verify** — Use only fictional policy fixtures. Reject weaker security, loss of final admin path, overlapping rules, unrecognized options and unsupported firmware.
  - **Write up** — Coverage/deferral decision and safe rollback boundary per setting.
  - **Offline result · 2027-01-01** — [Issue #364](https://github.com/ShadoHax/ie421fa26/issues/364) / PR #88 adds `service_policy_plan.py` and `docs/ADM07-SERVICE-POLICY-PLAN.md`. Eight sensitive capabilities produce disabled one-capability plans only; secret fields, weaker transport/security, missing local recovery, overlapping rules, unknown firmware and loss of the final administration path are rejected. `make test-adm-plans` passed 62/62 across the ADM04/05/07-12 offline models. Offline fixtures only; no live BMC write, dispatch, reset, update or hardware verification is claimed.

<a id="adm08"></a>

- [x] **ADM08 · Review sensor threshold changes separately** · P2 · After [ADM01](#adm01), [PAR09](#par09)
  - **Open** — [`services/kvm-mcp/redfish.py`](../group_07_project-main/services/kvm-mcp/redfish.py) → `_threshold` · [`services/kvm-bmc/fans.py`](../group_07_project-main/services/kvm-bmc/fans.py) → `thresholds` · [Short card](AGENT-TASKS-2026-12-19.md#adm08)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_fans.ThermalPolicyTest`
  - **Implement** — Add an advisory threshold comparison under `services/kvm-hub/`. Keep controller tuning and BMC protection distinct. Require sensor identity, units, reviewed vendor ranges and prior state. Never silently modify a threshold.
  - **First step** — Use a stable sensor ID and an explicit unit to compare the observed protective threshold with a reviewed vendor range. Put proposed advice beside the current limit and show any active alarm. Keep this model separate from policy and tuning writers.
  - **Check the result** — Supply the same numeric sample in an incompatible unit, omit the reviewed range, change the sensor and raise an alarm individually. Each should suppress actionable advice. Assert the stored BMC values and fan policy remain unchanged.
  - **Verify** — Simulate wrong units, absent range, thermal alarm, changed fan and out-of-bound values. Ensure recommendations cannot trigger device writes.
  - **Write up** — Advisory table and explicit human-only cases.
  - **Offline result · 2027-01-01** — [Issue #365](https://github.com/ShadoHax/ie421fa26/issues/365) / PR #92 adds `threshold_review.py` and `docs/ADM08-THRESHOLD-REVIEW.md`. The comparison is advisory-only, requires identity/unit/range/prior-state evidence, suppresses advice for alarms, changed fans, incompatible units and missing or out-of-bound data, marks protective cases human-only, and permits no device write. `make test-adm-plans` passed 62/62 across the ADM04/05/07-12 offline models. Offline fixtures only; no live BMC write, dispatch, reset, update or hardware verification is claimed.

<a id="adm09"></a>

- [x] **ADM09 · Classify remaining media compatibility gaps** · P3 · After [ADM01](#adm01), [MED03](#med03)
  - **Open** — [`services/kvm-mcp/vmedia.py`](../group_07_project-main/services/kvm-mcp/vmedia.py) · [`services/kvm-mcp/server.py`](../group_07_project-main/services/kvm-mcp/server.py) → `tool_virtual_media_status` · [Short card](AGENT-TASKS-2026-12-19.md#adm09)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_vmedia.VirtualMediaToolTest`
  - **Implement** — Write a generation-specific design covering virtual floppy, USB image upload and client-streamed virtual storage. Compare to the existing network CD and NBD paths. Reject unverified transports. Keep Java runtime and browser credential exposure out of scope.
  - **First step** — Draw one row per firmware generation and transport. Record device type, source ownership, attach semantics, read-only support and conflict with the existing optical or USB session. Include explicit unavailable states for unverified combinations.
  - **Check the result** — Model a mounted CD, attached remote drive and missing floppy support. A selection of the unavailable transport may neither remap the existing drive nor detach a viewer. Compare the status text to the original device kind.
  - **Verify** — Model capabilities and conflicts with attached disks and concurrent viewers. Validate unsupported UI and no automatic fallback to a different disk.
  - **Write up** — Separate support or defer decisions and interoperability fixtures needed.
  - **Offline result · 2027-01-01** — [Issue #367](https://github.com/ShadoHax/ie421fa26/issues/367) / PR #97 adds `media_compat_plan.py` and `docs/ADM09-MEDIA-COMPATIBILITY.md`. The generation/transport matrix keeps Java and browser-credential mechanisms out of scope, models mounted-media and viewer conflicts, rejects unverified transports, and never remaps a drive or falls back silently. `make test-adm-plans` passed 62/62 across the ADM04/05/07-12 offline models. Offline fixtures only; no live BMC write, dispatch, reset, update or hardware verification is claimed.

<a id="adm10"></a>

- [x] **ADM10 · Separate console reset from controller reset** · P2 · After [ADM01](#adm01), [PAR06](#par06)
  - **Open** — [`services/kvm-mcp/server.py`](../group_07_project-main/services/kvm-mcp/server.py) → `tool_reset_bmc` · [`tests/test_bmc_video.py`](../group_07_project-main/tests/test_bmc_video.py) → `TakeoverTest` · [Short card](AGENT-TASKS-2026-12-19.md#adm10)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_video.TakeoverTest`
  - **Implement** — Expose only a simulated maintenance plan in the gateway. Distinguish iKVM reset, existing BMC reset and host reset. Enumerate sessions/media affected and require explicit recovery availability. Never substitute a broader reset.
  - **First step** — Represent viewer, bridge, management controller and host as different scopes. For each simulated action list the sessions it can interrupt, required observer, recovery condition and unavailable state. Keep the preview disconnected from reset handlers.
  - **Check the result** — A viewer fault with no supported viewer reset must produce an unavailable plan. A controller acknowledgement timeout stays unknown. In both cases assert that the host and controller reset call counts stay zero.
  - **Verify** — Mock busy console, active remote media, unsupported subsystem reset, unavailable observer, lost acknowledgement and recovery readback. Verify zero automatic fallback.
  - **Write up** — Scope and affected services per reset type.
  - **Offline result · 2027-01-01** — [Issue #366](https://github.com/ShadoHax/ie421fa26/issues/366) / PR #89 adds `reset_scope_plan.py` and `docs/ADM10-RESET-SCOPE-PLAN.md`. Viewer, bridge, controller and host scopes stay distinct with affected sessions/media enumerated; unsupported viewer reset, unavailable observer or recovery blocks the simulated plan, and a lost acknowledgement stays unknown with zero escalation. `make test-adm-plans` passed 62/62 across the ADM04/05/07-12 offline models. Offline fixtures only; no live BMC write, dispatch, reset, update or hardware verification is claimed.

<a id="adm11"></a>

- [x] **ADM11 · Scope a troubleshooting bundle and configuration backup** · P2 · After [ADM01](#adm01), [PAR09](#par09)
  - **Open** — [`services/kvm-bmc/probe.py`](../group_07_project-main/services/kvm-bmc/probe.py) → `dump_sections` · [`services/kvm-mcp/console_audit.py`](../group_07_project-main/services/kvm-mcp/console_audit.py) → `record_for` · [Short card](AGENT-TASKS-2026-12-19.md#adm11)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bmc_probe.BmcProbeTest`
  - **Implement** — Design separate redacted diagnostic export and private configuration backup. Capture schema/firmware version and check integrity without exposing credentials. Keep event logging enablement, backup, restore and factory defaults as separate actions.
  - **First step** — Define a field allowlist for an exportable diagnostic summary and a separate restricted backup manifest. Include board identity, firmware, schema version, expected members, sizes and digests. Validate a synthetic archive listing without restoring it.
  - **Check the result** — Delete one archive member, change one digest, substitute a different board and add an unclassified private field. Reject each fixture. A successful diagnostic export must omit all private backup contents and confer no restore authority.
  - **Verify** — Fixture-test partial archives, unsupported schema, mismatched board, missing sensitive-field policy and denied restore. Validate export without applying anything.
  - **Write up** — Export inventory, recovery prerequisites and restore exclusions.
  - **Offline result · 2027-01-01** — [Issue #368](https://github.com/ShadoHax/ie421fa26/issues/368) / PR #91 adds `backup_bundle_plan.py` and `docs/ADM11-BACKUP-BUNDLE-PLAN.md`. Redacted diagnostics and private backup manifests stay separate; partial archives, digest/board/schema mismatches and unclassified private fields are rejected, and neither path applies anything or confers restore authority. `make test-adm-plans` passed 62/62 across the ADM04/05/07-12 offline models. Offline fixtures only; no live BMC write, dispatch, reset, update or hardware verification is claimed.

<a id="adm12"></a>

- [x] **ADM12 · Split disruptive maintenance into independent decisions** · P3 · After [ADM11](#adm11)
  - **Open** — [`../plans/IPMI-CONSOLE-PARITY-2026-12-18.md`](IPMI-CONSOLE-PARITY-2026-12-18.md) · [`services/kvm-hub/bios_optimize.py`](../group_07_project-main/services/kvm-hub/bios_optimize.py) → `_target` · [Short card](AGENT-TASKS-2026-12-19.md#adm12)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_bios_optimize.CatalogTest`
  - **Implement** — Create one design brief per factory restore, SDR package, BMC firmware, licensed UEFI BIOS update and license activation. In each describe compatible board, provenance, authorized operator, preservation choices, downtime, recovery medium and vendor support. No live updater in this task.
  - **First step** — Start with a single operation-specific readiness sheet. Separate package identity, supported board revisions, vendor provenance, entitlement, preserved settings, fallback media and the person authorized for recovery. Duplicate the sheet only for a separately reviewed operation.
  - **Check the result** — Walk through wrong board, uncertain provenance, missing entitlement and an interrupted prior operation. Each blocks readiness. A fully populated record may request human review. It must not create an executable update or reset action.
  - **Verify** — Use metadata-only fixtures. Reject wrong board, unsupported license, unknown provenance, interrupted operation or missing recovery. Require an independent approval before any implementation work.
  - **Write up** — Five implement/defer decisions with one future issue boundary each.
  - **Offline result · 2027-01-01** — [Issue #369](https://github.com/ShadoHax/ie421fa26/issues/369) / PR #94 adds `maintenance_decisions.py` and `docs/ADM12-DISRUPTIVE-MAINTENANCE.md`. Five independent deferred briefs validate metadata-only readiness; wrong board, unknown provenance, unsupported license, interrupted prior operation or missing recovery blocks review and never creates an executable update or reset action. `make test-adm-plans` passed 62/62 across the ADM04/05/07-12 offline models. Offline fixtures only; no live BMC write, dispatch, reset, update or hardware verification is claimed.

<a id="opt"></a>

## OPT · Parked imaging and research

*Acceptance route · No departure time allocated*

<a id="opt01"></a>

- [ ] **OPT01 · Qualify a thermal camera only if reopened** · P3 · No preceding task
  - **Open** — [`services/kvm-thermal-camera/camera_sources.py`](../group_07_project-main/services/kvm-thermal-camera/camera_sources.py) → `parse_uvc_frame` · [`tests/test_thermal_camera.py`](../group_07_project-main/tests/test_thermal_camera.py) → `SourceTest` · [Short card](AGENT-TASKS-2026-12-19.md#opt01)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_thermal_camera.SourceTest`
  - **Implement** — Keep S4 shelved. If resumed, follow `docs/THERMAL-CAMERA.md`. Verify Linux radiometric output and actual pixel layout before purchase, mount against a documented view, capture a permitted sample and validate `services/kvm-thermal-camera/camera_sources.py`. A conventional webcam does not establish temperatures.
  - **First step** — Keep this parked. If reopened, start with a saved frame of known dimensions and row layout. Check a few known pixel positions before converting units. Document the sensor model, capture format, reference method and acceptable error chosen for that device.
  - **Check the result** — Use a synthetic frame with different image and measurement halves, then truncate one row. Only the valid measurement plane may produce temperatures. A color-only preview must never pass the radiometric check. Leave purchase and calibration open.
  - **Verify** — `make test-thermal-camera` and the sidecar's documented check. Compare several surfaces against a reference, record offsets/emissivity, stale frames, CPU load and a dropped camera. Do not trust uncalibrated thresholds.
  - **Write up** — Device, frame layout, mount, reference data and unresolved accuracy.

<a id="opt02"></a>

- [ ] **OPT02 · Validate regions and independent alerting** · P3 · After [OPT01](#opt01)
  - **Open** — [`services/kvm-thermal-camera/camera_sources.py`](../group_07_project-main/services/kvm-thermal-camera/camera_sources.py) → `FakeSource` · [`tests/test_thermal_camera.py`](../group_07_project-main/tests/test_thermal_camera.py) → `MonitorTest` · [Short card](AGENT-TASKS-2026-12-19.md#opt02)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_thermal_camera.MonitorTest`
  - **Implement** — If resumed, define named CPU, VRM, DIMM and PSU regions after calibration. Test `web/thermal_camera.js`, snapshot audit, read-only agent tool and monitor integration. Keep camera alarms independent from BMC fan control.
  - **First step** — After the owner reopens S4, define one named region with a documented coordinate origin on the calibrated frame. Move the fake hot pixel inside, onto and outside its boundary. Keep camera health and alarm status independent of fan commands.
  - **Check the result** — Verify the expected region alone raises and clears, then freeze the capture clock. Stale imagery cannot sustain a new live reading. Changing the mapped server invalidates the old region result. Check zero fan writes.
  - **Verify** — `make test-thermal-camera test-monitor test-frontend`. Simulate threshold crossing, staleness, restart and wrong machine. Require calibrated confirmation before an operator threshold is adopted.
  - **Write up** — Region coordinates, thresholds, receipt evidence and limits.

<a id="opt03"></a>

- [x] **OPT03 · Bound the Android IR alternative** · P3 · No preceding task
  - **Open** — [`../plans/09-telemetry-thermal-cad/04-android-ir-emulator-stretch.md`](09-telemetry-thermal-cad/04-android-ir-emulator-stretch.md) · [`docs/THERMAL-CAMERA.md`](../group_07_project-main/docs/THERMAL-CAMERA.md) · [Short card](AGENT-TASKS-2026-12-19.md#opt03)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_thermal_camera.SourceTest`
  - **Implement** — Review `../plans/09-telemetry-thermal-cad/04-android-ir-emulator-stretch.md` only for a chosen camera lacking native support. Compare USB passthrough, radiometric access, app permissions and export controls. Keep an unsupported result valid.
  - **First step** — If reopened and native support is unavailable, prepare one decision row for the exact sensor and app. Separate access to raw values, local saving, calibration metadata, permissions, reconnect behavior and dependency on external accounts.
  - **Check the result** — An RGB screenshot or vendor color scale alone fails the temperature-data requirement. A permitted offline sample must retain dimensions, units and reference values across export. Record unknown capabilities as blockers and leave the path parked.
  - **Verify** — Using documented capabilities or an isolated fixture, distinguish an image preview from actual temperature samples. No app account or external upload assumed.
  - **Write up** — R3 feasibility or stop decision.
  - **Result · 2026-12-19** — [Issue #126](https://github.com/ShadoHax/ie421fa26/issues/126) updates [04-android-ir-emulator-stretch.md](09-telemetry-thermal-cad/04-android-ir-emulator-stretch.md) with a path matrix, reopen evidence checklist and footer decision: emulator USB is unsupported/fragile, Genymotion is not an arm64-SBC or offline-account-free product path, the closed vendor application is excluded as a dependency, and open Tiny1-C Android applications are only possible side-channel evidence sources after exact-camera validation. The existing isolated parser check distinguishes documented bottom-half 1/64 K samples from malformed streams; `test_thermal_camera.SourceTest` passed 5/5 offline. No hardware capability is claimed.

<a id="opt04"></a>

- [x] **OPT04 · Preserve chip sparing as research** · P3 · No preceding task
  - **Open** — [`../plans/08-memory-diagnostics/02-chip-sparing-mapout.md`](08-memory-diagnostics/02-chip-sparing-mapout.md) · [`services/kvm-mcp/memtest.py`](../group_07_project-main/services/kvm-mcp/memtest.py) → `analyze` · [Short card](AGENT-TASKS-2026-12-19.md#opt04)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_memtest.MemtestTest`
  - **Implement** — Cross-check `../plans/08-memory-diagnostics/02-chip-sparing-mapout.md` against the reviewed diagnostic workflow. Separate page offlining, DIMM replacement, firmware repair and platform-only sparing. Keep unsupported repair actions out of agent tools.
  - **First step** — Create an evidence ladder from address-only report to reviewed slot, then list the separate vendor and platform evidence required for more precise localization. Label which conclusions are merely diagnostic and which require a qualified reviewer.
  - **Check the result** — For a missing locator, ambiguous rank and confirmed slot compare the highest justified conclusion. Even the last permits no automatic chip identification. Confirm that the resulting research note introduces no repair command or tool.
  - **Verify** — Review examples with no MCA data, ambiguous rank and an exact locator. None justifies an inferred chip or repair command.
  - **Write up** — R1 limits and any evidence required to revisit.
  - **Result · 2026-12-19** — [Issue #78](https://github.com/ShadoHax/ie421fa26/issues/78) updated [02-chip-sparing-mapout.md](08-memory-diagnostics/02-chip-sparing-mapout.md) with the remediation separation, four-level evidence ladder, worked boundary examples (no MCA data, ambiguous locator/rank, exact reviewed slot), `03-slot-reporting-pipeline.md` draft-schema note, and R1 revisit criteria. Code search across `services/kvm-mcp/`, `services/kvm-hub/`, `src/`, and `web/` confirmed zero sparing/PPR/page-offlining/DIMM-disable tools (`analyze_memtest` is read-only and `web/memtest.js` only drafts an unsaved form after confirmation). `test_memtest.MemtestTest` passed 3/3 in Ubuntu-22.04 WSL. R1 stays research only; hardware capability matrix remains open.

<a id="opt05"></a>

- [x] **OPT05 · Keep debug probing evidence-bound** · P3 · No preceding task
  - **Open** — [`scripts/jtag_probe.py`](../group_07_project-main/scripts/jtag_probe.py) → `load_allowlist` · [`tests/test_jtag_probe.py`](../group_07_project-main/tests/test_jtag_probe.py) → `JtagProbeTest` · [Short card](AGENT-TASKS-2026-12-19.md#opt05)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_jtag_probe.JtagProbeTest`
  - **Implement** — Use `docs/JTAG-FEASIBILITY.md`, `scripts/jtag_probe.py` and the alternative dashboard plan. Record supported probe identification versus actual diagnostic capability. Retain a defer decision when no approved debug interface exists.
  - **First step** — Build a table of the identifiers explicitly recognized by the local allowlist and the diagnostic capabilities for which separate evidence exists. Record probe presence and target compatibility in different columns. Limit tests to fake device descriptions.
  - **Check the result** — Remove the allowlist, present a known fixture and substitute an unknown ID. None may imply an attached debug session. Confirm the result contains no unreviewed device details and record whether the platform remains deferred.
  - **Verify** — `make test-jtag-probe` with absent probe, supported fixture and unknown device. No hardware writes. Recheck the science-primer links while preparing the report.
  - **Write up** — R2 decision and any clock/JTAG demonstration still missing.
  - **Result · 2026-12-19** — [Issue #83](https://github.com/ShadoHax/ie421fa26/issues/83) updates `docs/JTAG-FEASIBILITY.md` (allowlist vs capability table, empty shipped example, `0403:6010` fixture-only, R2 defer decision, missing clock/PTP and JTAG demos, primer link check 7/7 HTTP 200 and 127 relative links ok) and extends `test_jtag_probe.py` (4/4 OK, 0 writes, no leaked descriptors or implied session). `make test-repo` 8/8 OK; R2 remains deferred.

<a id="run"></a>

## RUN · Evidence collection and integration handoffs

*Acceptance route · Each row needs its own owner and the referenced manual gate*

<a id="run01"></a>

- [ ] **RUN01 · Record the departure baseline** · P0 · After [REL06](#rel06)
  - **Open** — [`../plans/MANUAL-CHECKLIST-2026-12-19.md`](MANUAL-CHECKLIST-2026-12-19.md) · [`../plans/PROJECT-PROGRESS-2026-12-19.md`](PROJECT-PROGRESS-2026-12-19.md) · [Short card](AGENT-TASKS-2026-12-19.md#run01)
  - **Baseline** — `rg -n "^### W|^### Private" ../plans/MANUAL-CHECKLIST-2026-12-19.md`
  - **Implement** — Use W01–W05 and W09–W11 in the manual sheet. Gather redacted per-target results in a dated plan. Separate observed current state, startup policy, cold-start result and independent recovery. Leave unperformed actions open.
  - **First step** — Copy the private W11 template into protected notes. Record the hub and each server separately with time, release, safe resting state, outside login, observed console, OS signal, notification receipt and independent recovery. Redact before summarizing in the repository.
  - **Check the result** — Try to justify each remote-ready result from the recorded observations. A local login alone fails the outside test. A reachable BMC with no OS evidence cannot establish host recovery. Include one concrete next requirement for each blocked path.
  - **Verify** — Compare outside-login result and monitoring receipt with the initial baseline. Mark each machine remote-ready, observe-only or local visit needed.
  - **Write up** — Unmet dependencies, next authorized action and physical intervention owner.

<a id="run02"></a>

- [x] **RUN02 · Review a release candidate** · P0 · After [REL07](#rel07), [REL04](#rel04)
  - **Open** — [`scripts/activate_release.sh`](../group_07_project-main/scripts/activate_release.sh) → `restart_changed` · [`tests/test_release_deploy.py`](../group_07_project-main/tests/test_release_deploy.py) → `ActivateReleaseTest` · [Short card](AGENT-TASKS-2026-12-19.md#run02)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_release_deploy.ActivateReleaseTest`
  - **Implement** — Prepare the R02 change sheet with old and proposed hashes, component deltas, sessions affected, active optional services, rollback criteria and preserved local data. Check #4 and late merges. Only an authorized operator performs activation.
  - **First step** — Prepare a change table from `git diff --name-only OLD_REF NEW_REF -- .` in the application directory. Match each path to a restart rule, unaffected service or separately built asset. List rollback triggers and state that rollback cannot restore.
  - **Check the result** — Compare the expected restart set to the fake activation log, then check both refs resolve to reviewed commits. With no authorized activation, label the result candidate only. If approved separately compare the operator's observed post-checks with the table.
  - **Verify** — Verify the staged regression log, CI state, expected changed services and post-checks. Compare actual release hashes after an approved R02 or report candidate only.
  - **Write up** — Release decision and a list of still-undeployed features.
  - **Result 2026-12-20 UTC ([#246](https://github.com/ShadoHax/ie421fa26/issues/246))** — [RELEASE-CANDIDATE-2026-12-20.md](RELEASE-CANDIDATE-2026-12-20.md) compares documented running backport `de1bbb2` with candidate `abd7b40`, maps the 223-file application delta to expected `kvm-web`/`kvm-hub`/`kvm-bmc`/`kvm-bmc-video` restarts, and records browser/session, rollback, preserved-data, storage and optional-service boundaries. `ActivateReleaseTest` passed 52/52, the exact-candidate staged regression finished `RC:0`, and `make test-repo` passed 8/8. Hosted CI remains the billing/`BlobNotFound` no-start failure. The 07:40 UTC read-only product probe showed enabled netboot, absent monitor output, unavailable BMC/fan endpoints and missing video-frame freshness, so activation is held candidate-only pending operator preflight and separate approval. No activation, service action, power action or live-status advance occurred.

<a id="run03"></a>

- [ ] **RUN03 · Finish the actual browser acceptance record** · P1 · After [CON01](#con01), [MED02](#med02)
  - **Open** — [`../plans/X10-LIVE-VERIFICATION-2026-12-18.md`](X10-LIVE-VERIFICATION-2026-12-18.md) · [`tests/frontend/bmc_console.test.cjs`](../group_07_project-main/tests/frontend/bmc_console.test.cjs) · [Short card](AGENT-TASKS-2026-12-19.md#run03)
  - **Baseline** — `node --test tests/frontend/bmc_console.test.cjs`
  - **Implement** — **#4 owner only.** Use R04 on the agreed release. Preserve the prior API evidence and separate standalone motion, embedded motion, visible input, Wake, button click, consumed flag, media retention and normal-OS recovery.
  - **First step** — The #4 owner should append a new dated table to the existing record. Give each authorized observation a target alias, release, browser surface, initial state, action, independent result, restoration and remaining uncertainty.
  - **Check the result** — Compare a changing visual marker with the frame counter. A counter alone cannot establish visible motion. A boot request receipt cannot prove the expected screen or a restored OS. Give unattempted actions their own open rows.
  - **Verify** — Record observed screen change, exact UI action and independent postcondition for each authorized check. Distinguish any requested second reboot from an M4 data test.
  - **Write up** — Dated additions to the existing #4 record and owner disposition.

<a id="run04"></a>

- [ ] **RUN04 · Document a real persistence result** · P1 · After [DISK07](#disk07), [BOOT04](#boot04)
  - **Open** — [`images/alpine-rescue/README.md`](../group_07_project-main/images/alpine-rescue/README.md) · [`images/alpine-rescue/tests/test_runtime.py`](../group_07_project-main/images/alpine-rescue/tests/test_runtime.py) → `RuntimeTests` · [Short card](AGENT-TASKS-2026-12-19.md#run04)
  - **Baseline** — `PYTHONPATH=images/alpine-rescue/tests python3 -m unittest -v test_runtime.RuntimeTests`
  - **Implement** — Use W06 and R06. Confirm the deployed bundle and single approved target. Compare two distinct boot identities, correct token and an unrelated token. Keep collector return and SAN-root evidence separate.
  - **First step** — Prepare two columns for independent boot IDs, bundle revision, matched device evidence, filesystem, approved single-writer status, marker check, clean teardown and return path. Use the operator's R06 record. Keep raw session details private.
  - **Check the result** — Reject evidence with repeated boot ID, an unverified backing device or an unrelated marker that also passes. A verified remount within the same boot is useful partial evidence. It cannot close the reboot-persistence target.
  - **Verify** — Require server-side session evidence, actual `rescue-work` output and the same unique marker after clean remount on a new boot. Record failure even if the shell worked.
  - **Write up** — Dated M4/T9 proof or last successful stage.

<a id="run05"></a>

- [ ] **RUN05 · Close the supervised diagnostic loop** · P1 · After [AG03](#ag03), [VID06](#vid06)
  - **Open** — [`services/kvm-hub/playbook.py`](../group_07_project-main/services/kvm-hub/playbook.py) → `verify_outcome` · [`../plans/MANUAL-CHECKLIST-2026-12-19.md`](MANUAL-CHECKLIST-2026-12-19.md) · [Short card](AGENT-TASKS-2026-12-19.md#run05)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_playbook.PlaybookTest`
  - **Implement** — Use R10 with a consented screen and a selected server. Record observation, hypothesis, chosen first test, one read-only playbook, human intervention if any and independent verification. Leave the CMOS path separate.
  - **First step** — Trace one authorized read-only case from the machine shown in the UI to the stored session, first suggested test, tool output, operator decision and subsequent independent observation. Record timestamps and evidence type without retaining raw screen content.
  - **Check the result** — Check the same target and revision throughout, including after any manual takeover. A stale screen, wrong target or missing verification remains incomplete even when the proposed diagnosis was correct. No second workflow is implied.
  - **Verify** — Compare actual screen and tool result with observation and audit. Report stale, blocked and wrong selections. Never infer success from model confidence.
  - **Write up** — Dated M7 and S6 results by source.

<a id="run06"></a>

- [ ] **RUN06 · Run and review the two-fault evaluation** · P1 · After [AG05](#ag05), [EV04](#ev04), [EV05](#ev05)
  - **Open** — [`evaluation/fault_run.py`](../group_07_project-main/evaluation/fault_run.py) → `merge_and_score` · [`evaluation/score.py`](../group_07_project-main/evaluation/score.py) → `score_run` · [Short card](AGENT-TASKS-2026-12-19.md#run06)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_fault_run.RecordAndScoreTest`
  - **Implement** — Prepare R13 with the owner. Keep fault injection and each recovery action under separate approval. Record a hung-OS case and a distinct won't-boot case or the agreed alternatives. Never substitute a replay or a previous production incident.
  - **First step** — Join each reviewed EV01 plan to one new run artifact and its independently observed recovery evidence. Compare first-test IDs to the predeclared set before reading the final score. Keep unsuccessful attempts in the report.
  - **Check the result** — Recompute elapsed time from recorded boundaries and count distinct hardware fault classes. Reject a reused session, a replay or a run without an observed recovery as proof of the pair. Keep first-test accuracy separate from time to recovery.
  - **Verify** — `python3 evaluation/fault_run.py score <run-a> <run-b> --output <new-report>`. Match timestamps and predeclared first choices to raw evidence. Verify actual recovery separately for both.
  - **Write up** — Per-case TTR, first-test correctness, intervention and incomplete cases.

<a id="run07"></a>

- [ ] **RUN07 · Record #12 target evidence** · P1 · After [USB04](#usb04)
  - **Open** — [`../plans/06-usb-gadget-extensions/NCM-COMPATIBILITY-2026-12-18.md`](06-usb-gadget-extensions/NCM-COMPATIBILITY-2026-12-18.md) · [`scripts/probe_usb_ncm.py`](../group_07_project-main/scripts/probe_usb_ncm.py) → `target_probe` · [Short card](AGENT-TASKS-2026-12-19.md#run07)
  - **Baseline** — `PYTHONPATH=tests python3 -m unittest -v test_usb_ncm_probe.NcmProbeTest`
  - **Implement** — With owner-provided R08 records update the target-specific NCM matrix. Keep separate sections for Linux, firmware, loader, rescue and restoration. Claim #12 first. Hardware operations require fresh authorization beyond the prior offline scope.
  - **First step** — Transcribe one owner-provided R08 record per board and firmware revision. Associate physical port, USB tree and Linux driver, then add independent firmware, DHCP, loader and rescue observations. Mark any possible alternate data route.
  - **Check the result** — A Linux device appearing without a firmware path closes only the Linux row. A firmware menu item with wired fallback still possible cannot establish USB boot. Record restoration and unknowns before handing back the issue.
  - **Verify** — Check target identity, firmware revision, driver mapping, absence of wired fallback in any claimed USB boot and return of normal input/media. Missing board remains unknown.
  - **Write up** — Precise status for each board and remaining physical steps.

<a id="run08"></a>

- [x] **RUN08 · Refresh the two ledgers after each accepted slice** · P1 · No preceding task
  - **Open** — [`../plans/SCOPE-VS-IMPLEMENTATION-2026-12-17.md`](SCOPE-VS-IMPLEMENTATION-2026-12-17.md) · [`../plans/OUTLINE-VS-IMPLEMENTATION-2026-12-17.md`](OUTLINE-VS-IMPLEMENTATION-2026-12-17.md) · [Short card](AGENT-TASKS-2026-12-19.md#run08)
  - **Baseline** — `make test-repo`
  - **Implement** — One integration owner at a time. Re-fetch main, check claims and compare dated evidence against the two 2026-12-17 status tables. Edit only affected rows and index new dated evidence. Keep historical review snapshots intact.
  - **First step** — Trace one accepted result through the feature map to both ledgers, then compare the short and detailed cards and relevant W or R row. Prepare a minimal patch with evidence date, ref, scope and remaining gap. Keep original observations dated.
  - **Check the result** — Check identical card IDs, priorities, dependencies and completion state in both lists. Follow each changed evidence link. A merged fixture test can close a software deliverable while its equipment acceptance stays open. Record that distinction explicitly.
  - **Verify** — `make test-repo` and `git diff --check`. Inspect both row wordings, hyperlinks and commit/release attribution. No status advance based on a plan, fake or manual command.
  - **Write up** — Changed row IDs, proof links and remaining acceptance.
  - **Result · 2026-12-20** — [Issue #170](https://github.com/ShadoHax/ie421fa26/issues/170) at `7d1f7df` performs the sweep on `origin/main` `abd7b40`. The short/detailed card IDs, priorities, dependencies and completion states already matched; every feature-map task reference resolves and every card now has a feature-map reference. The patch updates only stale evidence rows: AG03 offline UI binding is indexed without advancing R10, PAR04/PAR06/PAR08/PAR09/PAR16/PAR17/PAR18 catch-up links replace an obsolete “remain open” note, OPS06 is indexed as offline Grafana-dashboard evidence without advancing external receipt, and the feature-map count/UTF-8 separator are corrected. R05/R10/R11/R12 and live acceptance boundaries remain unchanged. `make test-repo` passed 8/8 and `git diff --check` passed.
