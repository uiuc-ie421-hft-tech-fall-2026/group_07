# Architecture

Revised 2026-11-16. The product is a **server management hub**: day-to-day monitoring, control and maintenance of a server, with out-of-band recovery as one of its jobs. An agent on the hub is meant to handle routine work itself and involve a person only when something needs attention. Two parts follow: the system topology (new in this revision) and the edge auth/proxy design (unchanged and still locked).

## System topology

```
                      PoE+ switch / site LAN
                               │ uplink + power
                    ┌──────────┴──────────┐
                    │  Hub: Orange Pi 4 Pro│  Caddy, kvm-web, MediaMTX,
                    │                      │  kvm-bmc, netboot, agent, NVMe
                    └─┬───────┬───────┬───┬┘
              BMC link│  boot │capture│   │UART
                      │   net │  link │   │
                      ▼       ▼       ▼   ▼
                    BMC    target   Capture node     Pico (RP2040)
                    port    NIC     Raspberry Pi 3B+   │ USB keyboard + mouse
                                      ▲                ▼
                             VGA→HDMI→CSI          target USB
                                      │
                                 target VGA
```

| Component | Responsibility | Does not do |
|---|---|---|
| **Hub** (Orange Pi 4 Pro) | Everything an operator or the agent talks to: TLS, login, audit, APIs, console, video relay, BMC client, netboot, storage, agent. Owns and supervises both peripherals. | Capture video or emulate USB input itself. |
| **Capture node** (Raspberry Pi 3B+) | Capture the target's video and publish it to the hub. Optionally drive the motherboard pins. | Serve users, hold credentials, make decisions. |
| **Input emulator** (Pico) | Present a USB keyboard and mouse to the target and replay the reports the hub sends. | Anything else, unless pins are placed here. |

### Control paths

The hub prefers the BMC and falls back to its own hardware. Both paths stay connected so a BMC failure does not strand the target.

| Function | BMC path (preferred when verified and answering) | IP-KVM path (fallback, and the only path without a BMC) |
|---|---|---|
| Power, reset | Redfish/IPMI | Motherboard pins through the opto board |
| Sensors, event log, inventory | Redfish/IPMI | Rescue-image collectors (EDAC, DMI); none while the OS is down |
| Fans | Vendor Redfish/IPMI controls | None |
| Screen and input | BMC remote console, where the vendor exposes one the hub can relay | Capture node video + Pico input |
| Boot media | BMC virtual media (MCP tools; an X9 needs the hub's SMB1 share, Redfish BMCs take a URL; untested on hardware) | Netboot; USB mass storage only if the hub supports device mode |
| CMOS clear | Usually unavailable | Motherboard pin, with the power-off interlock |

`GET /api/capabilities` reports which path is usable. The console shows the active path and raises an alert when a verified BMC stops answering.

### Peripheral contracts

These keep the peripherals replaceable and the hub the only authority.

| Link | Direction | Contract | Status |
|---|---|---|---|
| Capture node → hub | Video | The capture node encodes H.264 and publishes over RTSP to MediaMTX on the hub; browsers still receive WHEP from the hub only. The frame heartbeat and snapshot the server reads are produced on the hub from that stream. | To build. Today ffmpeg publishes to MediaMTX on the same board. |
| Hub → capture node | Supervision | The hub can tell whether the capture node is up and restart its stream. | To design |
| Hub → Pico | Input | Framed HID reports over UART. The Pico releases all keys and buttons if the link goes quiet. See `group_07_project-main/docs/HID-LINK.md`. | Hub side built and tested; firmware written, not yet run on hardware. |
| Hub → pins | Power, reset, CMOS, LED sense | Depends on where the pins are wired ([BOM](BOM-AND-PORTS.md)). Whichever board holds them returns every output to released if the hub stops talking to it. | To decide. The server drives pins on its own board: the Linux GPIO character device on the hub, or the Raspberry Pi `pinctrl` tool where that exists (`group_07_project-main/docs/GPIO.md`). A pin service on another board is not built. |
| Hub → BMC | Management | The `kvm-bmc` sidecar on a dedicated interface. Read-only today. | Partly built |

Peripherals never accept requests from the uplink, the boot network or the BMC segment. A pin service on the capture node, if chosen, accepts only the hub.

### Agent and alerting

The agent runs on the hub and uses the same authenticated APIs as an operator. Routine, reversible work is in scope for it to do unattended; destructive actions (CMOS clear, wiping, firmware changes) keep an approval gate. "Alert only when something is wrong" is handled by `kvm-monitor` on the hub: it polls kvm-web with a read-only token limited to status paths, applies the console's alert rules, and notifies by webhook or email when an alert is raised, escalates, persists or clears. kvm-web serves its state as `/api/alerts` for the console. Fan tuning belongs to the BMC path and must never disable thermal protection (see [10-bmc-deep-dive](10-bmc-deep-dive/)). BIOS optimize mode (S7, `/hub/api/bios`, `group_07_project-main/docs/BIOS-OPTIMIZE.md`) is BMC-first as well: it reads Redfish `Bios` attributes where the BMC has them and otherwise works from recorded BIOS walks; every plan waits for an admin's approval, a Redfish plan is only written to the BMC's pending settings (the reset stays a separate approved action), and a board without Redfish BIOS gets a checklist for a person, never an unattended keystroke run.

## Edge architecture (auth & proxy) — locked

**Rule:** Browsers never talk to sidecars directly. All `/api/*` and control WebSockets terminate on **kvm-web** after Caddy TLS (except static files and WHEP, which still require auth). The read-only component-map route loads only reviewed per-machine files from protected hub configuration and has no browser write path.

`GET /api/diagnostics/report` is an authenticated kvm-web JSON export of recent memory findings and audit records. It labels the data as recorded evidence; it does not certify hardware health or include unimplemented BMC/clock/JTAG observations.

Firmware on the isolated boot network has a separate read-only HTTP listener at `BOOT_IP:8001`. It serves `/boot/menu.ipxe`, `/boot-images/<filename>`, and a deployed `/rescue/alpine/*` bundle; it has no `/api/*`, WebSocket, login, or dashboard route. Management browsers use Caddy and the loopback `kvm-web` listener for catalog control. The boot listener is implemented by `kvm-boot-http.service`, not a catalog API sidecar.

`PATCH /api/netboot` queues one asynchronous service-control job in kvm-web. The root-only helper atomically changes `/etc/pikvm/netboot.conf` and starts or stops the isolated netboot and boot HTTP services. `GET /api/netboot` exposes job progress and errors; the HTTP event loop does not wait for systemd.

The optional `kvm-bmc` sidecar binds only `127.0.0.1:8002` and caches read-only Redfish observations. kvm-web asynchronously proxies authenticated `GET /api/bmc/health`, `/sensors`, and `/events` to that loopback listener with a bounded response and timeout. The browser never uses port 8002. BMC capability remains false until the target hardware and power path are verified. The same sidecar runs the fan controller (`docs/FANS.md`): it advises from the cached temperatures, and with `FAN_CONTROL=1` and an admin's go-ahead sets Supermicro fan zones over IPMI, handing control back to the BMC on stale telemetry, failure or shutdown.

The optional `kvm-thermal-camera` sidecar (S4, `docs/THERMAL-CAMERA.md`) follows the same rule: it binds only `127.0.0.1:8005`, reads the USB thermal camera, and kvm-web relays authenticated `/api/thermal-camera/*` to it (viewers read; a snapshot needs an operator and is audited by kvm-web). It was made a sidecar rather than kvm-web code to keep camera capture and image encoding out of the process that drives the pins; it has no network access beyond loopback and never reaches a BMC.

The rescue image prints a read-only DMI snapshot. An operator can review and submit it through session-authenticated `POST /api/inventory/manual`; kvm-web stores private snapshots and exposes the latest per machine through `GET /api/inventory`. This manual path does not change the planned boot-net bearer `POST /api/inventory/report`, which remains unimplemented. The maintenance report includes only recorded inventory, findings, and audit evidence.

```
Engineer browser ──TLS──► Caddy :443
                            │
            ┌───────────────┼───────────────────────────────┐
            │               │                               │
            ▼               ▼                               ▼
     static web/      forward_auth                    reverse_proxy
     (Feature 13)     /api/auth/verify                 /whep/* → MediaMTX :8889
                            │                          (localhost only)
                            ▼
                     kvm-web :8000 (127.0.0.1 only)
                            │
         ┌──────────────────┼──────────────────┬─────────────────┐
         │                  │                  │                 │
         ▼                  ▼                  ▼                 ▼
   pins / Pico HID     proxy /api/bmc/*   proxy catalog     agent calls
   media/power         → kvm-bmc :8002    if in-process     kvm-web REST
   /control WS                              OR embed in
   /ws/*                                    kvm-web
         │
         └── audit JSONL; sidecars POST /api/audit/internal (loopback + /run/kvm/audit.token)
```

## Locked decisions (no “or”)

| Concern | Decision |
|---|---|
| TLS | **Caddy only** — not mongoose TLS |
| Authz | **kvm-web** validates session (and `forward_auth` for WHEP/static gated paths; WHEP alone also takes a 60 s `GET /api/video/token` token, checked against the forwarded `/whep/` URI) |
| BMC | **kvm-bmc** sidecar; kvm-web proxies |
| Boot catalog HTTP blobs | Dedicated `kvm-boot-http` static listener on the isolated boot address. Only menu and image bytes are public there; control APIs stay on authenticated `kvm-web`. |
| Catalog “FastAPI on :8001” | **Rejected for MVP.** Implement catalog in kvm-web **or** a localhost sidecar **only if** kvm-web proxies it under `/api/boot-images/*` with auth. No direct Caddy→:8001. |
| HID WS | **`/control`** (unchanged from prototype) |
| Agent snapshots | ffmpeg tee → `/run/kvm/last_frame.jpg` (see API catalog), produced on the hub from the capture node's stream |
| Peripherals | The hub is the only client of the capture node and the Pico. Neither is reachable from the uplink. |

## Network zones on the hub

| Zone | Interface | Exposed to browser? |
|---|---|---|
| Uplink | Onboard Ethernet (PoE+), optionally wwan0 + wg0 | Yes (via Caddy) |
| Target boot | eth-boot (USB adapter), `BOOT_IFACE`; or the LAN port with `NETBOOT_MODE=proxy` (proxy DHCP for listed MACs only) | No |
| BMC | eth-bmc (USB adapter) | No |
| Capture | eth-cap (USB adapter) to the capture node | No |
| Input | UART to the Pico | No |

IP forward between zones: **off**. MediaMTX accepts published streams only on the capture interface.
