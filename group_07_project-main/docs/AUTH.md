# Auth & Audit MVP (Feature 4 slice)

Session auth and append-only audit for `kvm-web`. Contracts: `plans/API-CATALOG.md`, `plans/ARCHITECTURE.md`.

## Install with HTTPS

From the project directory on the Pi:

```bash
KVM_HOST=kvm.lab ./install.sh
```

The installer installs Caddy and Argon2, asks for a new admin password when needed, validates the proxy configuration, and enables the services. No usable account is included in either repository password file. Any non-empty password is accepted; it is entered twice without echo. Existing custom accounts are retained. The old shared admin hash is removed during migration and existing sessions are invalidated. A noninteractive install must provision `/etc/kvm/auth.conf` first using `scripts/gen_password.sh --stdin` with a password supplied through standard input by the provisioning system.

`KVM_HOST` is a hostname or IPv4 address, without a scheme or port. Resolve that name to the Pi (DNS or a client hosts entry), then open `https://kvm.lab/login.html` using your chosen host. Sign in as `admin` using the password configured during installation.

Caddy uses `tls internal`, so install its root certificate in the trust store of each client before using the login page. With the packaged Caddy service, the public root certificate is normally `/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt`. Copy only this certificate to clients, never the private key. A DNS deployment with public certificate issuance can replace `tls internal` with the appropriate Caddy TLS configuration.

The installed backend binds to `127.0.0.1:8000`, explicitly enables auth, and forces Secure cookies. Caddy is the browser entry point on HTTPS. `/login.html`, its required `/styles.css`, and `/api/auth/login` are public. The dashboard document checks auth in `kvm-web` and redirects signed-out users to login. All other static files, APIs, control sockets, and `/whep/*` require a session. The backend applies the same static allowlist for direct local requests.

MediaMTX's WHEP HTTP listener binds to `127.0.0.1:8889`. Its RTSP publisher binds to loopback and uses TCP; unused RTMP, HLS, and SRT listeners are disabled so they cannot bypass browser auth. The browser sends offers to `/whep/hdmi/whep`; Caddy authenticates the request and removes `/whep` before proxying it. WebRTC media still uses its configured ICE transports; this does not move the media stream onto the HTTP proxy.

## Password management

To replace the single admin record manually:

```bash
bash scripts/gen_password.sh | sudo tee /etc/kvm/auth.conf >/dev/null
sudo chmod 600 /etc/kvm/auth.conf
```

This replaces the password file; preserve other accounts when editing a multiuser installation. To generate another account, use `bash scripts/gen_password.sh alice operator` and append its output to the file securely. Passwords are read from the terminal by default, or as one line of standard input with `--stdin`; no password belongs in command arguments. Hashing always uses Argon2id. Password changes apply to subsequent logins. Removing an account or changing its role ends its sessions at once, and closes its open keyboard/mouse and BMC console sockets within `KVM_SESSION_RECHECK_S` seconds (default 30); other sessions remain valid until expiry or sign-out.

Roles: `admin` may do everything; `operator` everything except admin-only actions (CMOS clear, USB profile, automatic fan control); `viewer` reads only, with no keyboard/mouse, BMC console, uploads or other changes. Accounts with any other role cannot sign in.

## Local development

For an uninstalled instance, generate local credentials and run on loopback:

```bash
bash scripts/gen_password.sh > config/auth.conf
chmod 600 config/auth.conf
make
KVM_AUTH_CONF=config/auth.conf KVM_SESSION_DIR=data/sessions \
  KVM_AUDIT_PATH=data/audit/actions.jsonl ./build/kvm-web
```

Open `http://127.0.0.1:8000/login.html` locally, or use an SSH tunnel. Browser video requires Caddy's `/whep` proxy. An explicit `LISTEN_ADDR=0.0.0.0` permits a trusted lab network to reach the HTTP backend; credentials and sessions then travel over HTTP. `KVM_AUTH_DISABLED=1` remains an explicit bring-up option and is not enabled by the installed service.

Five failed sign-ins from one client address within a minute lock that address out for `KVM_LOGIN_LOCKOUT_S` seconds (default 60); further attempts get `429` with `Retry-After` and are refused before the password is checked. Behind Caddy the client address is taken from `X-Forwarded-For`; requests that do not arrive over loopback are identified by their peer address. Every sign-in is written to the audit log as `login` with result `ok`, `denied` or `throttled` and the client address; the attempted username and password are never logged for failures.

The existing native `usb_client` needs TLS and session-cookie support before it can connect through the authenticated HTTPS entry point. Its generated `ws://...:8000` command is not usable with the default installed service. Browser HID uses same-origin WebSockets and selects `wss://` under HTTPS.

## Endpoints

| Method | Path | Auth |
|--------|------|------|
| POST | `/api/auth/login` `{username,password}` | public; creates session cookie |
| POST | `/api/auth/logout` | clears session and cookie |
| GET | `/api/auth/me` | session; `{user, role}` |
| GET | `/api/auth/verify` | `204` / `401` for Caddy `forward_auth` |
| POST | `/api/auth/confirm` `{action,ttl_s?}` | session; one-time confirmation token |
| GET | `/api/audit?limit=` | session |
| GET | `/api/capabilities` | session |

Cookie: `kvm_session`; HttpOnly, SameSite=Strict, and Secure for the installed service or an HTTPS forwarded request. Legacy empty-body `/api/power` requires auth and writes an audit entry.

## Environment variables

| Variable | Default | Meaning |
|----------|---------|---------|
| `KVM_AUTH_CONF` | `/etc/kvm/auth.conf` or `config/auth.conf` | password file |
| `KVM_SESSION_DIR` | `/var/lib/kvm/sessions` or `data/sessions` | session files |
| `KVM_AUDIT_PATH` | `/var/lib/kvm/audit/actions.jsonl` or `data/audit/actions.jsonl` | JSONL log |
| `KVM_AUDIT_MAX_BYTES` | `16777216` (16 MiB) | rotate the log to `<path>.1` before it passes this size, replacing the previous `.1`; `0` never rotates. `/api/audit` reads from the end of the current file only |
| `KVM_SESSION_TTL_S` | `86400` | session lifetime |
| `KVM_AUTH_DISABLED` | unset; installed service sets `0` | `1` disables auth for lab bring-up |
| `KVM_COOKIE_SECURE` | unset; installed service sets `1` | force Secure cookie |
| `LISTEN_ADDR` | `127.0.0.1` | bind address |
| `PORT` | `8000` | bind port |

## Manual verification

The existing smoke script uses your configured password and reads authenticated APIs without actuating GPIO:

```bash
bash scripts/verify_auth.sh https://kvm.lab
```

Trust the Caddy root certificate first. Hardware pulse checks are documented separately in `docs/GPIO.md`.

## Deferred

- GUI overhaul, audit dock, and richer roles
- Native USB client TLS/session support
- Login rate limiting, WireGuard/5G, and full deployment hardening
