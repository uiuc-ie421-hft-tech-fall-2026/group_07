# Regression tests

Run from `group_07_project-main` on Linux:

```sh
make test
```

Requires a C/C++17 toolchain, Make, Bash, Python 3.10+, curl, and Node.js 18+.
There are no pip or npm dependencies. The suite builds both applications from
source, uses temporary files and loopback HTTP servers, and needs no root access
or Raspberry Pi hardware. A clean checkout is sufficient; do not run install.sh.
The commit-tests workflow additionally installs `websockets==13.1` and checks
`websockets.asyncio.server` and `websockets.asyncio.client` before running
`ServedReadinessTest` and `ServedConsoleClientTest` explicitly. Those loopback
handshake tests are optional in a local dependency-free run but must finish
without a skip in CI.

| Target | Coverage |
| --- | --- |
| `make test-upload` | Bounded streaming USB upload behavior and recovery. |
| `make test-integration` | Real sessions and audit records around uploads. |
| `make test-system` | Authenticated production routes with mocked Pi hardware, including netboot access control. |
| `make test-kvm-api` | USB media listing, mount and delete name validation, drive passthrough sockets, GPIO pulse order, and the input emulator link (framing, keepalive, release on disconnect, status frames over a pty, absolute pointer). |
| `make test-monitor` | Hub monitor: alert rules against the shared cases, debounce/escalation/reminders, webhook and email formats, delivery retries, and a run against the real server with its monitor token. |
| `make test-bmc-fans` | Fan control: sensor classes and thresholds, PI decisions, full-speed overrides, hand-back on stale telemetry, failure and restart, unstable-fan warnings, Supermicro IPMI commands and the sidecar API. |
| `make test-pico-hid` | Input emulator firmware logic on the host: frame parsing, resynchronisation, release on silence, status frames and lock LEDs, the absolute pointer and its `boot.py` descriptor. |
| `make test-netboot` | Netboot catalog, iPXE script entries, DHCP setup, and the isolated boot asset listener. |
| `make test-iscsi` | iSCSI LUN helper against a fake tgtadm (create, refusals, delete while in use, restore after a tgt restart, portal binding, injected mount-table backing identity and no fallback to root storage), and the `/api/iscsi/luns` routes: roles, confirmation, boot entries and backing-unavailable reporting. |
| `make test-rescue` | Alpine bundle builder and NFS work-storage helper with synthetic assets and mounts. |
| `make test-bmc` | Read-only Redfish capability discovery with synthetic BMC resources and link validation. |
| `make test-bmc-mcp` | BMC MCP server: RMCP/IPMI detection packets, X9 driver (cipher suite 3, fan duty, ATEN console preview), SOL screen rendering, access levels, plan impact, the audit log and the stdio MCP protocol against a fake X9 BMC. |
| `make test-bmc-video` | Browser bridge target selection; `password_file` confined to `/etc/kvm/secrets`; live INI and password-file reloads; the configured HTTPS transport and kvm-mcp's TLS context, also against a fake X9 web login with a self-signed certificate (refused with `verify_tls`, reached over TLS 1.0 without it); readiness (one shared check, kept answers and the 9 s budget, plus that budget under the real websockets server when websockets 13 or later is installed); and the ATEN bridge itself against a fake browser and a fake X9 iKVM port on loopback, including a successful real-client `/bmc-vnc` upgrade and exchange through the real websockets server. |
| `make test-hub-gateway` | Hub gateway: one/two-port network roles and DHCP config, a LAN inside Tailscale's 100.64.0.0/10 kept reachable (`lan-guard` with a fake `ip` and `iptables`), bearer tokens, MCP over HTTP with per-token access caps, the Hub page API behind the console sign-in, and the hosted agent (Claude via a fake SDK client and a fake OpenAI-compatible endpoint, approvals, health-check alerts), and the fleet view (every server's snapshot, worst first, and the agent-written summary with its auto-rewrite rules). |
| `make test-frontend` | Real app.js with browser doubles: WHEP/HID, media, boot catalog and controls. The BMC console page's script with a stand-in noVNC viewer. Console views with DOM doubles: status pills, overview, triage parity with the agent, power/reset/CMOS confirmation, EDAC drafting, inventory, memory findings, BMC. Hub and Servers page helpers. |

On a live hub, `test-system` deliberately refuses `/dev/hidg0`; run that
target on an isolated host. The `kvm-web-test` binary uses link-time hardware
shims, including an unavailable `/dev/nbd0`, so its API targets can run on a
Pi even when the real NBD device is present.
| `make test-scripts` | Bash syntax validation for installation and device scripts. |
| `make test-install-scripts` | `install.sh` and `uninstall.sh` with a fake `sudo` and `make`: a failed build stops nothing and keeps the running binary, the `kvmconf` permission migration precedes the video bridge's start, and uninstall unlinks `/opt/pikvm` but leaves an ordinary directory there in place. |

The API fixture starts `build/kvm-web-test` with `PORT=0`: kvm-web takes a free
port and writes it to the file `KVM_PORT_FILE` names. The test binary links the production server
objects with test-only hardware wrappers. The wrappers deny device opens and
ioctls, record `system()` commands without executing them, and remove hardware
delays. Tests inspect the recorded commands, including injected failure paths.
`KVM_TEST_HID_DIR` stands in for the gadget's keyboard and mouse: the test
binary opens `hidg0` and `hidg1` in that directory instead of the device nodes.
`KVM_TEST_NO_USB_GADGET=1` makes the board look as if it had no USB gadget.
`KVM_TEST_NBD_PORT` sends the server's NBD connection, which goes to the fixed
port 10809, to that port instead, where the test's own NBD stand-in listens.
The production binaries contain none of these wrappers. `KVM_TEST_BINARY` can
select a separately built **hardware-isolated test binary**; do not point it at
a production server on a machine with attached hardware.

Netboot setup tests execute the real script with temporary `NETBOOT_CONFIG_FILE`
and `NETBOOT_RUN_DIR` paths and fake `ip`/`dnsmasq` executables. The normal defaults
remain `/etc/pikvm/netboot.conf` and `/run/kvm-netboot`.

To run a single netboot Python test after building `build/kvm-web-test`:

```sh
KVM_TEST_BINARY="$PWD/build/kvm-web-test" PYTHONPATH=tests python3 -m unittest test_netboot_api.NetbootApiTest.test_ipxe_rescue_script_is_chained_and_survives_catalog_reload -v
```

To select another compiler, use a separate build directory:

```sh
make test BUILD_DIR=build-clang CC=clang CXX=clang++
```

## Automatic checks

The repository's `.github/workflows/tests.yml` runs the full suite on every push
and pull request, using separate GCC and Clang jobs on Ubuntu with Node 22.
There are no path filters or skipped test categories. GitHub runs checks when a
commit is pushed; purely local commits are covered by the optional hook below.
After the workflow is merged to the default branch, it applies to future branches
that include it. Repository administrators can make both compiler jobs required
in branch protection.

Enable the local pre-commit hook from the repository root:

```sh
git config core.hooksPath .githooks
```

The hook exports the **staged index** to a temporary snapshot and runs `make test`
there. It does not stash or change working files, and it deletes its snapshot
when finished. On Git for Windows it uses WSL `Ubuntu-22.04`; set
`KVM_TEST_WSL_DISTRO` to select another installed distribution. It uses Linux
`node` when available, with Windows `node.exe` as a fallback. A custom Node path
can be supplied in `NODE`. Builds intentionally run afresh for each commit.
The hook sets `KVM_TEST_REQUIRE=1`, so a test that would skip for want of the
`openssl` command, a TLS 1.0-capable OpenSSL, the repository root or the
small-limit upload server fails instead (`tests/required.py`).

## Triage a failing GitHub check

Start with the run for the exact commit, then inspect its jobs and check
annotations before treating a red check as a test result:

```sh
gh run list --limit 10 --json databaseId,headSha,status,conclusion
gh run view RUN_ID --json headSha,conclusion,jobs
gh api repos/OWNER/REPO/check-runs/CHECK_RUN_ID/annotations
gh run view RUN_ID --log-failed
```

Confirm the `headSha` first. For each job, record its start time, runner from
the workflow, and the names and conclusions of executed steps. A failure with
`steps: []` means no checkout, compiler or test step ran; read its annotation
and leave the code verdict unknown. A failure inside a named step belongs to
that step, while later skipped steps say nothing about those tests. A queued
job has no result yet. For Python tests, also check the unittest summary for
`skipped=` and the workflow's dependency preflight; a green suite with a
skipped optional test is not evidence that the optional path ran.

For example, December 19 run `50454417319` failed with zero executed steps;
its check annotation says an account payment or spending-limit condition
prevented job start. The unchanged base run `50453097507` had the same shape.
By contrast, December 11 run `48752943758` started and failed in `Install
build and test dependencies`; its later build and test steps were skipped.
December 11 run `48847312977` executed its build and test steps successfully.
Only a repository owner can resolve the account condition; changing test code
does not make an unstarted job run.

## Hardware and platform checks

Host tests do not demonstrate physical PXE boot, real DHCP lease negotiation,
USB gadget enumeration, actual GPIO voltage/timing, HDMI capture, kernel NBD
mount/readiness, or Windows raw-disk access. Before a release, validate these on
an isolated Pi/target network and exercise the Windows USB client on Windows.
Frontend tests use browser doubles rather than a real browser/media server;
visual layout and browser interoperability need separate end-to-end checks.

The remaining feature directories under `plans/` are designs, not implemented
features, and are not counted as tested functionality.
# `make test-video-health` checks the FFmpeg frame-heartbeat health API.
# `make test-memory-findings` checks structured finding validation and persistence.
# `make test-netboot-control` checks isolated service toggling and rollback with fake systemd.
# `make test-netboot-toggle` checks asynchronous API state and failure reporting.
# `make test-bmc-proxy` checks authenticated routing to a loopback BMC sidecar.
# `make test-evaluation` checks fault-run scoring and evidence-label validation.
# `make test-triage` checks read-only, non-destructive first-test recommendations.
# `make test-recovery` checks the hung-host playbook: no proposal while healthy, off, unreachable, unchecked (a probe outage) or with unknown power history; no reset after an operator's reboot or without fresh evidence at approval; approval, refusal, reset, recheck and timeout; evaluation records.
# `make test-jtag-probe` checks allowlisted USB candidate detection without claiming verified JTAG operations.
# `make test-inventory` checks reviewed DMI import, private persistence, lookup, report export, and that the cached snapshot notices outside changes.
# `make test-audit` checks that /api/audit reads the newest entries and filters from the end of a large log, and that the log rotates at KVM_AUDIT_MAX_BYTES.
