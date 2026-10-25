# IE421FA26 — Alpine rescue and NFS tooling

This feature branch adds standalone [Alpine rescue and NFS work-storage tooling](group_05_project-main/images/alpine-rescue/README.md) on top of the integration baseline below. The **alternate dashboard plan is the selected delivery scope**. Features are being built and tested independently before their combined integration.

The new tooling prepares verified Alpine boot files, an offline package repository, an iPXE script, a rescue configuration overlay, and restricted NFS server configuration. Its `rescue-work` command checks the mounted storage and provides a persistence probe for the later reboot test. See the linked guide for build commands, deployment steps, and validation limits.

The teammate's `feature/netboot-image-sources` branch remains separate. Its image catalog, UI and DHCP setup are not duplicated or merged here; the generated kernel/initramfs recipe needs a future catalog adapter. Physical boot and NFS persistence across a target reboot remain unverified without hardware.

## Inherited integration baseline

This branch combines the drafted project plans, authentication and audit logging, GPIO controls, secure installation, and bounded streaming uploads. It establishes the secure-control baseline while preserving the existing KVM interface and API contracts. The remaining semester features are still described in the plans; this is not a claim that the full MVP is complete.

Application code lives in [`group_05_project-main/`](group_05_project-main/). The inherited previous-semester README remains deleted; this file describes the combined implementation.

## Combined branches

| Source | Included tip | Contribution |
| --- | --- | --- |
| `plans` | `aabe043` | Architecture, frozen API contracts, semester MVP and alternate dashboard delivery plan. |
| `feature/4-auth-audit-mvp` | `55551cc` | Session login, logout, audit records and authentication gates. Included through the hardening branch's history. |
| `feature/3-gpio-bios-control` | `3296cfb` | GPIO power/reset, LED power-state sensing and confirmed CMOS clear. Included through the hardening branch's history. |
| `codex/security-gpio-install-hardening` | `94fd823` | Credential provisioning, Caddy/MediaMTX protection, loopback defaults and GPIO release handling. |
| `fix/streaming-uploads` | `13b3b55` | Multipart upload workers, bounded buffers, interruption/crash cleanup, responsiveness tests and Linux CI. |

The integration branch preserves these histories with merges. The source branches are unchanged.

## What the merge resolves

- Streaming uploads authenticate at `MG_EV_HTTP_HDRS`, before `100 Continue`, worker admission or file creation. They use the same real session and audit modules as the other routes. The old whole-body upload handler is removed, so upload results produce one audit event.
- Startup retains authentication, audit and GPIO initialization alongside upload-directory locking and crash recovery. Shutdown waits for upload workers before releasing that lock.
- The Makefile builds all auth, audit, GPIO and upload modules together, links Argon2, and retains consistent 64 KiB I/O chunks and 256 KiB network receive limits.
- The browser keeps multipart `POST /api/upload`, same-origin authenticated WHEP and `wss://` control sockets under HTTPS. USB media remains separate from the planned netboot catalog.
- CI builds the full Linux server, runs upload and real-session integration tests, and checks production routes with mocked GPIO. It also parses shell scripts and browser JavaScript.

## Plan alignment

The [alternate dashboard plan](plans/ALTERNATE-PARALLEL-DASHBOARD-PLAN.md) governs new work: Alpine rescue and NFS first, with independent dashboard and diagnostics tracks. The [API catalog](plans/API-CATALOG.md) and [architecture](plans/ARCHITECTURE.md) remain the shared contracts. The [original semester MVP](plans/SEMESTER-MVP.md) is retained for reference; the milestone labels below describe the inherited implementation, not the selected delivery order.

| Area | Current state |
| --- | --- |
| M1: authentication, TLS and audit | Implemented baseline; real login/upload/audit integration is tested. Deployment acceptance remains. |
| M2: GPIO power/reset/state and CMOS interlock | Implemented with configuration and mock-route checks; electrical and Pi validation remain. |
| Upload reliability | Background disk workers, bounded queues, atomic publication, crash recovery and regression tests. |
| Existing browser KVM | Video/HID interface retained; hardware behavior remains to be checked. |
| M3–M8 and dashboard expansion | Netboot/persistent storage, redesigned GUI, BMC, agent workflows and fault evaluation remain planned work. |

## Build and test

On Ubuntu/Debian, from the repository root:

```bash
sudo apt-get update
sudo apt-get install build-essential libargon2-dev python3 procps
cd group_05_project-main
make -j2
make test-upload test-integration test-system STRESS_MIB=2048
```

The upload suite covers multipart framing, checksums, bounded memory, concurrent uploads, disk errors, cancellation, crash recovery and responsiveness during simulated slow storage. The 2 GiB test needs at least 2 GiB of free temporary storage.

The integration suite uses the real Argon2 login, session-cookie validation and audit implementation. The system suite starts the actual Linux server in a temporary directory and uses a fake `pinctrl`; it does not actuate hardware. All fixtures and test uploads are temporary. [Linux CI](.github/workflows/linux-upload.yml) runs these checks on pushes and pull requests.

The portable upload and authentication suites can run on macOS with a POSIX C++ toolchain and Argon2 development files. The full server and system suite require Linux headers for NBD.

## Deploy on the Pi

Follow [authentication and HTTPS setup](group_05_project-main/docs/AUTH.md) and [GPIO configuration](group_05_project-main/docs/GPIO.md). From the application directory on the Pi:

```bash
KVM_HOST=kvm.lab ./install.sh
```

Use your chosen hostname, configure its name resolution, and trust Caddy's root certificate on client devices. The installer provisions a new admin password; no usable default account is shipped. Open `https://kvm.lab/login.html` using the configured hostname. The backend remains on loopback behind Caddy.

Detailed upload behavior, limits, API usage and measured responsiveness are in [UPLOADS.md](group_05_project-main/docs/UPLOADS.md).

## Remaining limitations

- No Raspberry Pi is currently available. Actual video, USB HID, storage performance, GPIO wiring and installation still need hardware validation.
- The native `usb_client` lacks TLS/session-cookie support and cannot use the default authenticated HTTPS deployment. Browser HID uses the authenticated control socket.
- GPIO pulses and state sampling remain synchronous; the upload worker changes apply to upload disk operations.
- A disk operation stuck inside the operating system can delay its worker's cleanup and graceful shutdown. It continues to occupy an upload slot while the event loop serves other requests.
- Login rate limiting, richer permissions and the remaining planned features are outside the combined implementation.
