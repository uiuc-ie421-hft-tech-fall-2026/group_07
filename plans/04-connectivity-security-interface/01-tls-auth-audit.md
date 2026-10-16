# Security — TLS, Authentication & Audit Logging

## Problem

The prototype has **no authentication**. Exposing HID (`/control`), power, virtual media, and later CMOS/BMC without TLS/auth is unacceptable outside a lab VLAN.

## Locked approach

See [ARCHITECTURE.md](../ARCHITECTURE.md) and [API-CATALOG.md](../API-CATALOG.md).

| Concern | Decision |
|---|---|
| TLS | **Caddy only** (not mongoose TLS) |
| Sessions | Cookie `kvm_session`; server-side session files MVP |
| Roles | `operator` \| `admin` on `/api/auth/me` |
| Confirm | `POST /api/auth/confirm` → one-time `confirm_token` |
| WHEP | `forward_auth` → `/api/auth/verify` and/or `/api/video/token` |
| HID | Gate **`/control`** upgrade (not only `/ws*`) |
| CSRF | Same-origin + SameSite=Strict MVP |

## Auth storage

`/etc/kvm/auth.conf` — argon2id hashes; include role:

```
admin:$argon2id$...:admin
```

## Audit

Append-only JSONL: `/var/lib/kvm/audit/actions.jsonl`

```json
{"ts":"...","user":"alan","action":"cmos_clear","via":"gpio","result":"ok","meta":{},"request_id":"..."}
```

- `GET /api/audit`
- Sidecars: `POST /api/audit/internal` localhost only
- Never log passwords, BMC secrets, boot tokens, confirm tokens

## Hardening checklist

- [ ] kvm-web listens `127.0.0.1` behind Caddy
- [ ] `/control`, `/ws*`, `/api/*` require session (except login + inventory report bearer path)
- [ ] MediaMTX localhost only; WHEP via Caddy + auth
- [ ] Rate-limit login and power
- [ ] Boot-net inventory bearer + subnet check

## Caddy sketch (aligned with catalog)

```caddyfile
kvm.lab {
  tls internal

  handle /api/auth/login {
    reverse_proxy 127.0.0.1:8000
  }

  @authed path /api/* /control /ws* /whep/* /boot-images/*
  forward_auth @authed 127.0.0.1:8000 {
    uri /api/auth/verify
    copy_headers Cookie
  }

  handle /whep/* {
    reverse_proxy 127.0.0.1:8889
  }
  handle /boot-images/* {
    root * /var/lib/kvm/http
    file_server
  }
  handle /api/* {
    reverse_proxy 127.0.0.1:8000
  }
  handle /control {
    reverse_proxy 127.0.0.1:8000
  }
  handle /ws* {
    reverse_proxy 127.0.0.1:8000
  }
  handle {
    root * /opt/kvm/web
    file_server
  }
}
```

(Adjust MediaMTX port to lab config.)

## Acceptance

- curl without cookie → 401 on `/api/power` and WS upgrade on `/control`
- CMOS without confirm_token → 401/403
- Audit line after power, mount_file, boot/select, CMOS
- WHEP fails without auth
