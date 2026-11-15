# Edge Architecture (Auth & Proxy) — Locked

**Rule:** Browsers never talk to sidecars directly. All `/api/*` and control WebSockets terminate on **kvm-web** after Caddy TLS (except static files and WHEP, which still require auth).

`GET /api/diagnostics/report` is an authenticated kvm-web JSON export of recent memory findings and audit records. It labels the data as recorded evidence; it does not certify hardware health or include unimplemented BMC/clock/JTAG observations.

Firmware on the isolated boot network has a separate read-only HTTP listener at `BOOT_IP:8001`. It serves `/boot/menu.ipxe`, `/boot-images/<filename>`, and a deployed `/rescue/alpine/*` bundle; it has no `/api/*`, WebSocket, login, or dashboard route. Management browsers use Caddy and the loopback `kvm-web` listener for catalog control. The boot listener is implemented by `kvm-boot-http.service`, not a catalog API sidecar.

`PATCH /api/netboot` queues one asynchronous service-control job in kvm-web. The root-only helper atomically changes `/etc/pikvm/netboot.conf` and starts or stops the isolated netboot and boot HTTP services. `GET /api/netboot` exposes job progress and errors; the HTTP event loop does not wait for systemd.

The optional `kvm-bmc` sidecar binds only `127.0.0.1:8002` and caches read-only Redfish observations. kvm-web asynchronously proxies authenticated `GET /api/bmc/health`, `/sensors`, and `/events` to that loopback listener with a bounded response and timeout. The browser never uses port 8002. BMC capability remains false until the target hardware and power path are verified.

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
   GPIO/HID/USB        proxy /api/bmc/*   proxy catalog     agent calls
   media/power         → kvm-bmc :8002    if in-process     kvm-web REST
   /control WS                              OR embed in
   /ws/*                                    kvm-web
         │
         └── audit JSONL; sidecars POST /api/audit/internal (localhost)
```

## Locked decisions (no “or”)

| Concern | Decision |
|---|---|
| TLS | **Caddy only** — not mongoose TLS |
| Authz | **kvm-web** validates session (and `forward_auth` for WHEP/static gated paths) |
| BMC | **kvm-bmc** sidecar; kvm-web proxies |
| Boot catalog HTTP blobs | Dedicated `kvm-boot-http` static listener on the isolated boot address. Only menu and image bytes are public there; control APIs stay on authenticated `kvm-web`. |
| Catalog “FastAPI on :8001” | **Rejected for MVP.** Implement catalog in kvm-web **or** a localhost sidecar **only if** kvm-web proxies it under `/api/boot-images/*` with auth. No direct Caddy→:8001. |
| HID WS | **`/control`** (unchanged from prototype) |
| Agent snapshots | ffmpeg tee → `/run/kvm/last_frame.jpg` (see API catalog) |

## Network zones on the Pi

| Zone | Ifaces | Exposed to browser? |
|---|---|---|
| Uplink | eth0 and/or wwan0 + wg0 | Yes (via Caddy) |
| Target boot | eth-boot **or** usb0 (NCM) — pick one `BOOT_IFACE` | No |
| BMC | eth-bmc | No |

IP forward between zones: **off**.
