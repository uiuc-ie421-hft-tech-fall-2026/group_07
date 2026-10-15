# Auth & Audit MVP (Feature 4 slice)

Minimal session auth + append-only audit for the Fall 2025 `kvm-web` prototype. Contracts: `plans/API-CATALOG.md`, `plans/ARCHITECTURE.md`.

## Quick start (lab)

1. Install build dep: `sudo apt-get install -y libargon2-dev argon2`
2. Copy password file if needed:
   ```bash
   sudo mkdir -p /etc/kvm /var/lib/kvm/sessions /var/lib/kvm/audit
   sudo cp config/auth.conf.example /etc/kvm/auth.conf
   # or use repo config/auth.conf when running from the project tree
   ```
3. Default user / password: **admin** / **changeme** — change it:
   ```bash
   ./scripts/gen_password.sh 'new-password'
   # replace the line in /etc/kvm/auth.conf or config/auth.conf
   ```
4. Rebuild & restart: `make && sudo systemctl restart kvm-web`
5. Open `http://<pi>:8000/login.html`, sign in, then use the KVM UI as before.

### Lab escape hatch

```bash
# Bring-up only — disables auth checks (still sets a fake "lab" session user for audit)
Environment=KVM_AUTH_DISABLED=1
```

Do **not** leave this on outside a trusted VLAN.

## Endpoints

| Method | Path | Auth |
|--------|------|------|
| POST | `/api/auth/login` `{username,password}` | public → `Set-Cookie: kvm_session=...` |
| POST | `/api/auth/logout` | clears cookie |
| GET | `/api/auth/me` | `{user, role}` |
| GET | `/api/auth/verify` | `204` / `401` (Caddy `forward_auth`) |
| POST | `/api/auth/confirm` `{action,ttl_s?}` | session; one-time `confirm_token` (see Feature 3 / `docs/GPIO.md`) |
| GET | `/api/audit?limit=` | session required |
| GET | `/api/capabilities` | session; stub truth (`gpio:true`, others false) |

Cookie: `kvm_session` — HttpOnly; SameSite=Strict; Secure when `KVM_COOKIE_SECURE=1` or `X-Forwarded-Proto: https`.

Mutating `/api/*` and WebSocket upgrades on **`/control`** and **`/ws/client`** require a valid session (unless `KVM_AUTH_DISABLED=1`).

Legacy empty-body `/api/power` still pulses GPIO and returns `{"status":"triggered"}` once authenticated; an audit line is written.

## What listens where

| Mode | kvm-web | Browser |
|------|---------|---------|
| **Current lab default** | `0.0.0.0:8000` (set `PORT`, optional `LISTEN_ADDR`) | `http://<pi>:8000` |
| **Target (ARCHITECTURE)** | `127.0.0.1:8000` | HTTPS via Caddy `:443` → proxy |

Cutover:

1. Install Caddy with `config/Caddyfile` (adjust hostname / MediaMTX port).
2. Set in `kvm-web.service`:
   ```
   Environment=LISTEN_ADDR=127.0.0.1
   Environment=KVM_COOKIE_SECURE=1
   ```
3. Point browsers at `https://kvm.lab` (or your name). WHEP should go through Caddy `/whep/*` once MediaMTX is localhost-only (follow-up).

Until Caddy is up, leave `LISTEN_ADDR` unset (`0.0.0.0`) so the lab UI keeps working; **in-app auth still applies**.

## Env vars

| Var | Default | Meaning |
|-----|---------|---------|
| `KVM_AUTH_CONF` | `/etc/kvm/auth.conf` or `config/auth.conf` | password file |
| `KVM_SESSION_DIR` | `/var/lib/kvm/sessions` or `data/sessions` | session files |
| `KVM_AUDIT_PATH` | `/var/lib/kvm/audit/actions.jsonl` or `data/audit/actions.jsonl` | JSONL log |
| `KVM_SESSION_TTL_S` | `86400` | session lifetime |
| `KVM_AUTH_DISABLED` | unset | `1` = lab escape hatch |
| `KVM_COOKIE_SECURE` | unset | force Secure cookie |
| `LISTEN_ADDR` | `0.0.0.0` | bind address |
| `PORT` | `8000` | bind port |

## Verify

```bash
# Unauthenticated mutation → 401
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8000/api/power

# Login → cookie → power works + audit line
curl -s -c /tmp/kvm.ck -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"changeme"}' \
  http://127.0.0.1:8000/api/auth/login
curl -s -b /tmp/kvm.ck http://127.0.0.1:8000/api/power
curl -s -b /tmp/kvm.ck 'http://127.0.0.1:8000/api/audit?limit=5'

# /control upgrade without cookie should fail (401)
curl -s -o /dev/null -w "%{http_code}\n" \
  -H 'Connection: Upgrade' -H 'Upgrade: websocket' \
  -H 'Sec-WebSocket-Version: 13' -H 'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==' \
  http://127.0.0.1:8000/control
```

## Deferred

- **Feature 13 M0:** Vite GUI overhaul, audit dock, design system (this slice only adds `login.html` + session check in `app.js`)
- Caddy + MediaMTX localhost lock-down, WHEP `forward_auth`, WireGuard/5G
- Rate limits; richer roles beyond single admin

GPIO reset / CMOS / LED sense / confirm_token: see `docs/GPIO.md`.
