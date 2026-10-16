# Edge Architecture (Auth & Proxy) — Locked

**Rule:** Browsers never talk to sidecars directly. All `/api/*` and control WebSockets terminate on **kvm-web** after Caddy TLS (except static files and WHEP, which still require auth).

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
| Boot catalog HTTP blobs | nginx **or** Caddy `file_server` for `/boot-images/` **static files only**; **control APIs** stay on kvm-web (`/api/boot-images`, `/api/boot/*`). Prefer Caddy file_server to avoid a third daemon. |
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
