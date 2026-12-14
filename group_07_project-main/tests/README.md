# Regression tests

Run from `group_07_project-main` on Linux:

```sh
make test
```

Requires a C/C++17 toolchain, Make, Bash, Python 3.10+, curl, and Node.js 18+.
There are no pip or npm dependencies. The suite builds both applications from
source, uses temporary files and loopback HTTP servers, and needs no root access
or Raspberry Pi hardware. A clean checkout is sufficient; do not run install.sh.

| Target | Coverage |
| --- | --- |
| `make test-compile` | Compile/link the production web server and Linux USB client with their respective vendored libraries. |
| `make test-native` | GPIO config parsing; exact HID reports and input clamping; client connection/cache state; file-backed USB-client I/O; NBD handshake, fragmented/coalesced messages, read/write/error replies, disconnect lifetime. |
| `make test-api` | Real HTTP/WebSocket integration for file upload/list/delete/mount/eject, GPIO command order, static serving, native-client control, all four netboot sources, upload limits, error handling, image ranges, catalog persistence and restart cleanup. Also runs the isolated DHCP setup tests. |
| `make test-frontend` | Real app.js with browser doubles: keyboard/mouse capture, WHEP SDP negotiation, tracks, failure/retry state, power and USB controls, network drive control, netboot catalog/forms/upload progress and errors. |
| `make test-scripts` | Bash syntax validation for installation, device setup, streaming, netboot and test scripts. |

The API fixture starts `build/kvm-web-test`, which links the production server
objects with test-only hardware wrappers. The wrappers deny device opens and
ioctls, record `system()` commands without executing them, and remove hardware
delays. Tests inspect the recorded commands, including injected failure paths.
The production binaries contain none of these wrappers. `KVM_TEST_BINARY` can
select a separately built **hardware-isolated test binary**; do not point it at
a production server on a machine with attached hardware.

Netboot setup tests execute the real script with temporary `NETBOOT_CONFIG_FILE`
and `NETBOOT_RUN_DIR` paths and fake `ip`/`dnsmasq` executables. The normal defaults
remain `/etc/pikvm/netboot.conf` and `/run/kvm-netboot`.

To run a single Python test after building `build/kvm-web-test`:

```sh
PYTHONPATH=tests python3 -m unittest test_kvm_api.KvmApiTest.test_file_upload_listing_and_delete_roundtrip -v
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

## Hardware and platform checks

Host tests do not demonstrate physical PXE boot, real DHCP lease negotiation,
USB gadget enumeration, actual GPIO voltage/timing, HDMI capture, kernel NBD
mount/readiness, or Windows raw-disk access. Before a release, validate these on
an isolated Pi/target network and exercise the Windows USB client on Windows.
Frontend tests use browser doubles rather than a real browser/media server;
visual layout and browser interoperability need separate end-to-end checks.

The remaining feature directories under `plans/` are designs, not implemented
features, and are not counted as tested functionality.
