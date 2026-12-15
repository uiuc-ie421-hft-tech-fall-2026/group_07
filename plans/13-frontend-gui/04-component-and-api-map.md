# GUI — Component ↔ API Map

**Source of truth:** [API-CATALOG.md](../API-CATALOG.md). This file mirrors it for UI implementers.

## Global

| UI | Method | Path |
|---|---|---|
| Login | `POST` | `/api/auth/login` |
| Logout | `POST` | `/api/auth/logout` |
| Session | `GET` | `/api/auth/me` |
| Confirm (destructive) | `POST` | `/api/auth/confirm` → then pass `confirm_token` |
| Caps | `GET` | `/api/capabilities` |
| Uplink pill | `GET` | `/api/uplink` |
| Video token / health | `GET` | `/api/video/token`, `/api/video/health` |

## KVM session

| UI | Path |
|---|---|
| HID WebSocket | **`/control`** (not `/ws`) |
| WHEP playback | `/whep/*` via Caddy (cookie or video token) |
| Stall banner | `last_frame_age_s` from `/api/video/health` |

## Control tab

| UI | API |
|---|---|
| Legacy power button | empty-body `POST /api/power` (pulse) OK for parity |
| Power on/off/cycle | `POST /api/power` `{action, via?}` per catalog matrix |
| Reset | `POST /api/reset` |
| CMOS | `POST /api/auth/confirm` then `POST /api/cmos-clear` `{confirm_token}` |
| Power pill | `GET /api/power/state` |
| USB profile | `GET/POST /api/usb/profile` — on change, reconnect `/control` |

## Boot tab (netboot)

| UI | API |
|---|---|
| Catalog | `GET /api/boot-images` |
| Select next | `POST /api/boot/select` |
| Current | `GET /api/boot/current` |
| Enable netboot | `GET/PATCH /api/netboot`; show `controlStatus`, poll after 202, and display `controlError` on failure. |
| Netdisk | `GET /api/netdisk/status` |

## Media tab (USB gadget — prototype names)

| UI | API |
|---|---|
| List | `GET /api/files` |
| Upload | `POST /api/upload` |
| Mount / eject | `POST /api/mount_file` |
| Delete | `POST /api/delete` |
| NBD | `/api/drives`, `/api/mount`, `/api/unmount` |

Do **not** call `/api/boot-images` from the Media tab.

## BMC tab

| UI | API |
|---|---|
| Sensors | `GET /api/bmc/sensors` + `/ws/telemetry` |
| SEL | `GET /api/bmc/events` |
| Serial | `/ws/serial` |
| Thermal policy | `GET/POST /api/bmc/thermal-policy` (mode, profile, per-class targets; raising a target or `auto` is admin-only) |
| Dump | `POST /api/bmc/dump` → bounded JSON diagnostic dump (operator+; 409 busy, 429 too soon) |
| Health | `GET /api/bmc/health` |
| Sensor/event freshness | Read `stale` and `observed_at` from authenticated `/api/bmc/sensors` and `/api/bmc/events`; an absent BMC remains capability-off. |
| Virtual media (BMC CD-ROM image) | No kvm-web route and no tab control yet. The hub agent and `/mcp` use the MCP tools `virtual_media_status`, `mount_virtual_media`, `unmount_virtual_media` (API-CATALOG, USB virtual media section; `docs/BMC-VIRTUAL-MEDIA.md`). |

## CAD / diagnostics / thermal / agent / audit

Unchanged intent; paths per [API-CATALOG.md](../API-CATALOG.md):

- Memory: `/api/diagnostics/memory/*`
- Maintenance report: `GET /api/diagnostics/report` downloads a JSON snapshot of recorded evidence and audit events; show its verification label.
- Inventory: `GET /api/inventory`, `GET /api/inventory/:id`, and reviewed operator import via `POST /api/inventory/manual`; preserve source and observation time.
- Component map: `GET /api/component-map/:id` supplies reviewed FRU labels and exact source locators; show an unverified-location fallback on 404 and never invent a physical slot.
- Thermal: `/api/thermal/stream`, `/api/thermal/snapshot`
- Agent: `/api/agent/*`, `/ws/agent`
- BIOS page (`web/bios.html`, S7): `GET /hub/api/bios`, `PUT /hub/api/bios/mode` (admin), `GET /hub/api/bios/servers/:server/settings`, `POST .../record`, `POST .../preview`, `POST /hub/api/bios/plans`, and `POST /hub/api/bios/plans/:id/{step,verify,rollback,cancel}`. Approval stays on the Hub page (`/hub.html?conversation=<id>`); never offer an apply button here.
- Audit: `GET /api/audit`

## Error handling UX

- 401 → login
- 403 → insufficient role toast
- 409 → show `error` / `message` (e.g. CMOS while on)
- 503 `video_stale` → stall banner + BMC console CTA
