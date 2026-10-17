# Connectivity, Security & Interface — Implementation Guide

## Goal

TLS + auth + audit on all control planes; 5G+WireGuard failover; hand GUI work to Feature 13 (this guide owns security/connectivity backends).

## Edge architecture

**Locked** in [ARCHITECTURE.md](../ARCHITECTURE.md) and [API-CATALOG.md](../API-CATALOG.md). Caddy TLS; kvm-web authz; proxy `/control` **and** `/ws*`; WHEP via forward_auth / video token.

## Auth implementation

### Storage

`/etc/kvm/auth.conf`
```
admin:$argon2id$...:admin
```

Roles required on `/api/auth/me`: `operator` | `admin`.

### Flow

1. `POST /api/auth/login` → cookie `kvm_session`
2. Session files under `/var/lib/kvm/sessions/` (MVP)
3. `GET /api/auth/verify` for Caddy forward_auth
4. `POST /api/auth/confirm` for destructive confirm_token
5. Gate `/api/*` (exceptions: login, inventory report bearer), `/control`, `/ws*`
6. Boot-net: `POST /api/inventory/report` bearer + subnet (API catalog)

## Audit

**Library:** append-only JSONL writer used by kvm-web and sidecars (HTTP to kvm-web `POST /api/audit/internal` on localhost).

Fields: `ts, request_id, user, action, target, via, result, meta`

GUI: Feature 13 audit dock.

## WireGuard + 5G

### Files

- `/etc/wireguard/wg0.conf`
- `system/kvm-uplink-monitor.service` + `scripts/uplink_monitor.sh`
- ModemManager unit deps

### Monitor logic

```
every 5s:
  if ping -c1 -W1 <wg_endpoint_internal> ok: status=ok
  record iface used (ip route get)
  expose /var/run/kvm/uplink.json
```

`GET /api/uplink` reads that file.

### Failover

- Both eth and wwan up: lower metric on eth default route
- eth down: wwan already has route; WG keepalive restores
- Document APN and USB modem IDs for lab hardware

## Cutover steps

1. Add Caddy with HTTP only reverse proxy (no auth yet)
2. Add auth to kvm-web; break lab until password set — announce
3. Force HTTPS
4. Lock MediaMTX to localhost + proxy
5. WG bring-up independent of UI
6. 5G last

## Test plan

- Unauthenticated `/api/power` → 401
- Audit line after power
- Unplug eth → WG via wwan &lt; 60s; UI uplink pill updates
- WHEP works through Caddy with cookie or signed token

## GUI note

Dashboard redesign lives in **`13-frontend-gui`**. Feature 4 only ensures APIs/security the UI needs.
