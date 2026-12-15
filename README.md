# IE421FA26 — Secure controls and network boot integration

This branch combines authentication, GPIO controls, bounded streaming uploads, the PXE catalog, a separate boot-network asset listener, and the Alpine rescue/NFS bundle builder. It preserves the browser KVM interface. Hardware boot, NFS persistence, and the remaining semester features still need validation and implementation.

Since then `main` has gained the management console, the Pico input link, BMC power and trends, an IPMI MCP server, the hub gateway with a hosted agent, the Servers page, a browser BMC console, the hub monitor and BMC fan control. See [plans/IMPLEMENTATION-STATUS.md](plans/IMPLEMENTATION-STATUS.md) for what is built and what is still unverified, and [plans/VERIFICATION-2026-12-08.md](plans/VERIFICATION-2026-12-08.md) for the live checks on the hub; the sections below describe the October integration.

The [datacenter science primer](group_07_project-main/docs/datacenter-science.md)
connects the hub's measurements, recovery workflow, and evaluation criteria
to the underlying physical and operational evidence.

Application code lives in [`group_07_project-main/`](group_07_project-main/). The inherited previous-semester README remains deleted; this file describes the combined implementation.

## Combined branches

| Source | Included tip | Contribution |
| --- | --- | --- |
| `plans` | `aabe043` | Architecture, frozen API contracts, semester MVP and alternate dashboard delivery plan. |
| `feature/4-auth-audit-mvp` | `55551cc` | Session login, logout, audit records and authentication gates. Included through the hardening branch's history. |
| `feature/3-gpio-bios-control` | `3296cfb` | GPIO power/reset, LED power-state sensing and confirmed CMOS clear. Included through the hardening branch's history. |
| `codex/security-gpio-install-hardening` | `94fd823` | Credential provisioning, Caddy/MediaMTX protection, loopback defaults and GPIO release handling. |
| `fix/streaming-uploads` | `13b3b55` | Multipart upload workers, bounded buffers, interruption/crash cleanup, responsiveness tests and Linux CI. |
| `codex/boot-asset-server` | `332e3e8` | Netboot catalog, iPXE script entries, subnet checks, and a separate static firmware listener. |
| `feature/alpine-rescue-nfs` | `3a181dd` | Pinned Alpine rescue bundle builder, NFS work storage tooling, and isolated tests. |

The integration branch preserves these histories with merges. The source branches are unchanged.

## What the merge resolves

- Streaming uploads authenticate at `MG_EV_HTTP_HDRS`, before `100 Continue`, worker admission or file creation. They use the same real session and audit modules as the other routes. The old whole-body upload handler is removed, so upload results produce one audit event.
- Startup retains authentication, audit and GPIO initialization alongside upload-directory locking and crash recovery. Shutdown waits for upload workers before releasing that lock.
- The Makefile builds all auth, audit, GPIO and upload modules together, links Argon2, and retains consistent 64 KiB I/O chunks and 256 KiB network receive limits.
- The browser keeps multipart `POST /api/upload`, same-origin authenticated WHEP and `wss://` control sockets under HTTPS. USB media remains separate from the planned netboot catalog.
- CI builds the full Linux server, runs upload and real-session integration tests, and checks production routes with mocked GPIO. It also parses shell scripts and browser JavaScript.
- Catalog changes run through the authenticated loopback server. Firmware retrieves only menu and image bytes from the boot-IP listener on port 8001. The catalog's upload chunks stay below the secure server's 256 KiB receive limit.

## Plan alignment

The [semester MVP cut line](plans/SEMESTER-MVP.md), [API catalog](plans/API-CATALOG.md), [architecture](plans/ARCHITECTURE.md), and [alternate dashboard plan](plans/ALTERNATE-PARALLEL-DASHBOARD-PLAN.md) are included as drafted. This branch combines their existing implementation work without selecting a new roadmap or implementing every planned feature.

| Area | Current state |
| --- | --- |
| M1: authentication, TLS and audit | Implemented baseline; real login/upload/audit integration is tested. Deployment acceptance remains. |
| M2: GPIO power/reset/state and CMOS interlock | Implemented with configuration and mock-route checks; electrical and Pi validation remain. |
| Upload reliability | Background disk workers, bounded queues, atomic publication, crash recovery and regression tests. |
| Existing browser KVM | Video/HID interface retained; hardware behavior remains to be checked. |
| M3: PXE/iPXE catalog | Integrated in the authenticated server with a separate boot asset listener; real DHCP/BIOS/UEFI boot remains to be verified. |
| M4: Alpine/NFS rescue | Builder and file serving are integrated; bundle deployment, target boot, and NFS reboot persistence remain unverified. |
| M5: dashboard | Management console with status bar, overview, power/reset/CMOS controls, boot, media, inventory, diagnostics and activity views ([guide](group_07_project-main/docs/CONSOLE.md)); the [2026-12-08 verification](plans/VERIFICATION-2026-12-08.md) records it rendering in a browser on the hub, while video from the capture node and HID parity are unverified. |
| M6–M8 | BMC, agent and evaluation code is now on `main`; see [plans/IMPLEMENTATION-STATUS.md](plans/IMPLEMENTATION-STATUS.md). The [2026-12-08 verification](plans/VERIFICATION-2026-12-08.md) records read-only X9 monitoring and the iKVM console working on the hub; BMC power actions, an end-to-end supervised agent playbook and the two injected-fault runs remain open. |

## Build and test

On Ubuntu/Debian, from the repository root:

```bash
sudo apt-get update
sudo apt-get install build-essential libargon2-dev python3 procps curl
cd group_07_project-main
make -j2
make test STRESS_MIB=2048
```

The upload suite covers multipart framing, checksums, bounded memory, concurrent uploads, disk errors, cancellation, crash recovery and responsiveness during simulated slow storage. The 2 GiB test needs at least 2 GiB of free temporary storage.

The integration suite uses the real Argon2 login, session-cookie validation and audit implementation. The system suite starts the actual Linux server in a temporary directory and uses a fake `pinctrl`; it does not actuate hardware. All fixtures and test uploads are temporary. [Linux CI](.github/workflows/linux-upload.yml) runs these checks on pushes and pull requests.

The portable upload and authentication suites can run on macOS with a POSIX C++ toolchain and Argon2 development files. The full server and system suite require Linux headers for NBD.

To try the hub's pages and BMC tools with no hardware at all, run the [virtual lab](group_07_project-main/lab/README.md): the real `kvm-web`, `kvm-hub` and Caddy in Docker, beside four fake Redfish BMCs.

## Deploy on the Pi

> **Platform note (2026-11-16):** these steps describe the single Raspberry Pi layout the code was written for. The target platform is now an Orange Pi 4 Pro hub with a Raspberry Pi 3B+ capture node and a Pico input emulator; see [plans/ARCHITECTURE.md](plans/ARCHITECTURE.md) and the platform change table in [plans/IMPLEMENTATION-STATUS.md](plans/IMPLEMENTATION-STATUS.md) for what has to change first.

Follow [authentication and HTTPS setup](group_07_project-main/docs/AUTH.md) and [GPIO configuration](group_07_project-main/docs/GPIO.md). From the application directory on the Pi:

```bash
KVM_HOST=kvm.lab ./install.sh
```

Use your chosen hostname, configure its name resolution, and trust Caddy's root certificate on client devices. The installer provisions a new admin password; no usable default account is shipped. Open `https://kvm.lab/login.html` using the configured hostname. The backend remains on loopback behind Caddy.

For PXE, edit `/etc/pikvm/netboot.conf` on the Pi: select the isolated boot NIC, its address, the matching DHCP range, any fixed addresses as `NETBOOT_RESERVATIONS="mac=ip ..."` (the rescue target needs its `target_ip` reserved), and `NETBOOT_HTTP_HOST=BOOT_IP:8001`; then set `ENABLE=1` and rerun the installer. The installer enables `kvm-netboot` and `kvm-boot-http` only when netboot is enabled. The boot listener exposes no management APIs. Keep the boot NIC off the management/default-route network, or, to netboot a target on the hub's own LAN without a second port, set `NETBOOT_MODE=proxy` and list the target's MAC in `NETBOOT_PROXY_MACS`: the router keeps handing out addresses and the hub answers only that target's boot requests (see [netboot modes](group_07_project-main/docs/NETBOOT-CONTROL.md#network-modes)). Build and deploy the Alpine bundle separately using [its guide](group_07_project-main/images/alpine-rescue/README.md), then register its `boot.ipxe` URL in the dashboard. The installer does not deploy the bundle or configure NFS.

Detailed upload behavior, limits, API usage and measured responsiveness are in [UPLOADS.md](group_07_project-main/docs/UPLOADS.md).

## Remaining limitations

- No Raspberry Pi is currently available. Actual video, USB HID, storage performance, GPIO wiring and installation still need hardware validation.
- The native `usb_client` signs in with a hub token, not a browser session: it connects over WSS with `--token-file` and the hub's CA certificate (`--ca-file`), and Caddy has kvm-hub check the token (`/hub/nbd-auth`, access `nbd`, `control` or `full`) before the connection reaches kvm-web ([Caddyfile](group_07_project-main/config/Caddyfile)). Browser HID uses the authenticated control socket.
- GPIO pulses and state sampling remain synchronous; the upload worker changes apply to upload disk operations.
- A disk operation stuck inside the operating system can delay its worker's cleanup and graceful shutdown. It continues to occupy an upload slot while the event loop serves other requests.
- Login rate limiting, richer permissions and the remaining planned features are outside the combined implementation.
