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

MediaMTX's WHEP HTTP listener binds to `127.0.0.1:8889`. Its RTSP publisher binds to loopback and uses TCP; unused RTMP, HLS, and SRT listeners are disabled so they cannot bypass browser auth. In remote capture mode the RTSP port also listens for the capture node; MediaMTX then lets only the hub itself read the stream, and only the address in `KVM_CAPTURE_NODE_IP` publish it (see `docs/CAPTURE-NODE.md`). The browser sends offers to `/whep/hdmi/whep`; Caddy authenticates the request and removes `/whep` before proxying it. WebRTC media still uses its configured ICE transports; this does not move the media stream onto the HTTP proxy.

### Video tokens

A player that cannot send the session cookie (an external WHEP client, a separate video window) can ask for a short-lived token with `GET /api/video/token` while signed in, as any role. The answer is `{url, token, expires_in}`, where `url` is `/whep/hdmi/whep?token=…` and `expires_in` is 60 seconds. Within that time the token may be used for HDMI WHEP requests (the offer, then the `PATCH`/`DELETE` on the session resource MediaMTX returns, with `?token=` appended). The independent `/whep/webcam/` reader and its `/webcam_audio.json` history require a signed-in browser session:

- Caddy's existing `forward_auth` still asks `/api/auth/verify`, which still accepts the session cookie exactly as before. Only when there is no valid session does it look for a token, and then only in the original request that Caddy reports in `X-Forwarded-Uri`: the path must be `/whep/hdmi/whep` or its session resource, with only plain segments (letters, digits, `-`, `_`, `.`; no empty, `.` or `..` segment, no `%` escapes), so it cannot clean to another route.
- kvm-web never accepts a video token as a session: every `/api/*` route, static file and socket still needs the cookie.
- A token belongs to the session that asked for it and ends with it: signing out, or removing the account or changing its role, ends it at once. A session holds at most 8 unexpired tokens; asking for a ninth drops its oldest. Tokens are kept in memory only, so a kvm-web restart ends them all, and they are never written to the audit log.

MediaMTX receives the `token` query parameter with the request; it ignores parameters it does not use.

### Internal audit records

Local services append records to the audit log with `POST /api/audit/internal`. kvm-web writes a fresh random token to `/run/kvm/audit.token` (mode 0600; `KVM_AUDIT_TOKEN_PATH`, or `off` to disable the route) every time it starts, beside the monitor token. A request must carry it in `X-KVM-Internal-Token`, come from a loopback address, and carry no `X-Forwarded-For`, `X-Forwarded-Host` or `Forwarded` header, so nothing Caddy forwards is accepted; Caddy also answers this path with 404. A session cookie never counts, whatever its role. kvm-hub and kvm-mcp use it for every action they audit (`services/kvm-mcp/console_audit.py`): each record in their own JSONL log is also sent here in the background, with `source` `kvm-mcp`, the tool as the action, the server as the target and the caller as the user, so the console's Activity view shows the hub agent's, `/mcp` clients' and the Servers page's BMC actions. The routine check sends its own `kvm-hub` records (docs/ROUTINE-CHECKS.md).

```json
{"source": "kvm-hub", "action": "playbook_takeover", "result": "ok",
 "user": "alice (hub token)", "target": "server-1", "meta": {"step": 3}}
```

`source` (a service name such as `kvm-hub`), `action` (lower-case, up to 64 characters of letters, digits, `_`, `.`, `-`) and `result` (lower-case word, up to 32) are required; `user` (up to 64 characters, defaults to `source`), `target` (up to 256) and `meta` (a JSON object, at most 4096 bytes once written) are optional, and no other field is accepted. Control characters are refused. kvm-web sets `ts`, `request_id` and `via` itself (`via` is always `internal`, and `meta.source` is always the `source` given), appends the record like its own, and answers `{"status":"ok","request_id":…}`. The body may be at most 8 KiB (`413` otherwise); an invalid one gets `400 invalid_record` and writes nothing. The log stays append-only: there is no route to change or remove a record.

### The netboot write grant

Local services arm and restore the netboot menu with `POST /api/boot/select` and `POST /api/boot/clear`. kvm-web writes a fresh random token to `/run/kvm/netboot.token` (mode 0600; `KVM_NETBOOT_TOKEN_PATH`, or `off` to disable the grant) every time it starts, beside the monitor token. A service request must carry it in `X-KVM-Netboot-Token`, come from a loopback address, and carry no `X-Forwarded-For`, `X-Forwarded-Host` or `Forwarded` header — the same discipline as the internal audit token, because a session-bypassing write credential must not work through anything Caddy forwards. The token authorizes exactly those two writes and nothing else: it is not a read credential and it opens no other write. A bad token on the two writes is rejected outright rather than falling through to session auth — an explicit bad credential must surface, not silently degrade. Sessions keep full access to both routes either way, and the audit log names service writes `netboot-service` rather than anonymous. kvm-hub's experiment orchestrator is the consumer: arming the bench image before a measured run and clearing back to the local disk afterwards.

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

Five failed sign-ins from one client address within a minute lock that address out for `KVM_LOGIN_LOCKOUT_S` seconds (default 60); further attempts get `429` with `Retry-After` and are refused before the password is checked. The failure window and lockout use a monotonic clock, so wall-clock adjustments do not change their duration. Behind Caddy the client address is taken from `X-Forwarded-For`; requests that do not arrive over loopback are identified by their peer address. Every sign-in is written to the audit log as `login` with result `ok`, `denied`, `throttled` or `error` (the session could not be saved) and the client address; the attempted username and password are never logged for failures.

The native `usb_client` connects through the hub over `wss://` with a hub token and a trusted CA certificate (`--token-file` and `--ca-file`). Browser HID uses same-origin WebSockets and selects `wss://` under HTTPS. Download integrity and regeneration are documented in [USB client downloads](USB-CLIENTS.md).

## Endpoints

| Method | Path | Auth |
|--------|------|------|
| POST | `/api/auth/login` `{username,password}` | public; creates session cookie |
| POST | `/api/auth/logout` | clears session and cookie |
| GET | `/api/auth/me` | session; `{user, role}` |
| GET | `/api/auth/verify` | `204` / `401` for Caddy `forward_auth`; session cookie, or a video token on an HDMI WHEP request |
| POST | `/api/auth/confirm` `{action,ttl_s?}` | session; one-time confirmation token |
| GET | `/api/video/token` | session, any role; `{url, token, expires_in}` for WHEP only |
| GET | `/api/audit?limit=&action=` | session |
| POST | `/api/audit/internal` | internal audit token from loopback only; never a session |
| GET | `/api/capabilities` | session |

Cookie: `kvm_session`; HttpOnly, SameSite=Strict, and Secure for the installed service or an HTTPS forwarded request. Legacy empty-body `/api/power` requires auth and writes an audit entry.

## Environment variables

| Variable | Default | Meaning |
|----------|---------|---------|
| `KVM_AUTH_CONF` | `/etc/kvm/auth.conf` or `config/auth.conf` | password file |
| `KVM_SESSION_DIR` | `/var/lib/kvm/sessions` or `data/sessions` | session files |
| `KVM_AUDIT_PATH` | `/var/lib/kvm/audit/actions.jsonl` or `data/audit/actions.jsonl` | JSONL log |
| `KVM_AUDIT_MAX_BYTES` | `16777216` (16 MiB) | rotate the log to `<path>.1` before it passes this size, replacing the previous `.1`; `0` never rotates. `/api/audit` reads from the end of the current file only and skips a line that is not a whole record, such as one cut short by a power cut |
| `KVM_SESSION_TTL_S` | `86400` | session lifetime |
| `KVM_LOGIN_LOCKOUT_S` | `60` | how long five failed sign-ins lock a client address out (1 to 3600) |
| `KVM_SESSION_RECHECK_S` | `30` | how often open keyboard/mouse and BMC console sockets recheck their session |
| `KVM_MONITOR_TOKEN_PATH` | `/run/kvm/monitor.token` | read-only token for the hub monitor (`docs/MONITOR.md`); `off` disables it |
| `KVM_AUDIT_TOKEN_PATH` | `audit.token` beside the monitor token | token for `POST /api/audit/internal`; `off` disables the route |
| `KVM_NETBOOT_TOKEN_PATH` | `netboot.token` beside the monitor token | token for the two netboot menu writes; `off` disables the grant |
| `KVM_AUTH_DISABLED` | unset; installed service sets `0` | `1` disables auth for lab bring-up |
| `KVM_COOKIE_SECURE` | unset; installed service sets `1` | force Secure cookie |
| `LISTEN_ADDR` | `127.0.0.1` | bind address; an IPv6 one works too (`::` or `[::]` takes IPv4 as well, as `::ffff:a.b.c.d`, which still counts as loopback for `127.0.0.1`) |
| `PORT` | `8000` | bind port |

## Manual verification

The existing smoke script uses your configured password and reads authenticated APIs without actuating GPIO:

```bash
bash scripts/verify_auth.sh https://kvm.lab
```

Trust the Caddy root certificate first. Hardware pulse checks are documented separately in `docs/GPIO.md`.

## Done since the MVP

- Sign-in lockout per client address, with audited `denied`/`throttled` attempts (above).
- The native disk client reaches the hub over `wss://` with a hub token and a pinned CA (`--token-file`, `--ca-file`). It accepts the NBD connection back only from the hub address it reached. Caddy passes that address to kvm-web as `X-KVM-Hub-IP` (`{http.request.local.host}`), and kvm-web dials from it, so an IPv6 hub with several addresses (temporary privacy addresses) is still recognised. If the header is missing, unusable, or of the other address family, the kernel picks the source as before.
- A network drive mount can name only a drive the disk client listed. The client opens the path it is asked for read-write, as root or Administrator, so any other path could be a file on that PC. kvm-web answers `409` (`unlisted`, audited with the path) for a path that is not in the connected client's list, and the client serves only paths from the list it last sent.
- A third role, `viewer`, and sessions that end when an account is removed or its role changes.
- Short-lived WHEP video tokens and the internal audit route (above).

The signed-WHEP browser path end to end (UI05, exercised in `tests/integration_auth/test_integration.py`
against the real auth module and a loopback forward_auth fixture standing in for Caddy):

- `GET /api/video/token` with a signed-in session: `200` with a 64-hex token, never written to the
  audit log or the server's own output.
- Cookieless offer `POST /whep/hdmi/whep?token=…` through the proxy: verify answers `204`, the offer
  reaches the upstream (`200`). The same token on a non-WHEP path, a missing or malformed token, and a
  path-traversal variant all verify `401` and nothing reaches the upstream.
- Past expiry the same offer verifies `401` (the test fixture shortens the TTL through
  `KVM_VIDEO_TOKEN_TTL_S` instead of waiting out the production 60 seconds).
- Cookie precedence: a valid session cookie alone authorizes, and a garbage token parameter does not
  demote it — the cookie is the stronger evidence. Signing out ends the token with the session.
- Remaining stream test: an end-to-end browser WebRTC playback against real MediaMTX stays in the
  operator acceptance rows; this proves the signed-auth boundary, not media flow.
- The console's Activity history view reads `/api/audit`.

## Network drive lifetime (USB03, #201)

Caddy authenticates the native client through the hub. The web service also checks the
forwarded bearer against the same token store at admission, before mounting and on
client readiness. Both services must use the same local file (default
`/etc/kvm/hub-tokens`, override `KVM_HUB_TOKENS`). The service keeps only the token
digest for each connection and separately for the drive that is actually serving.

- A control socket loss drops its drive list and unanswered request. An already attached
  drive continues serving while its credential remains valid. A reconnect gets a new
  client number and must provide its own inventory.
- During an active session the web service rechecks authorization every second.
  Removal, replacement under the same name, loss of disk permission or a missing or
  unreadable store starts teardown. The timer specifies detection cadence, not a
  completion deadline. A replacement client cannot inherit the old drive.
- The hub first ejects the current network medium so outstanding writes can flush.
  It then disconnects NBD. A failed eject leaves the backing connection open for a
  safe retry. Check the actual drive state before assuming removal is complete.
  Disconnecting the control socket alone does not prove the data connection ended.

`make test-kvm-api test-usb-client` exercises isolated fixtures. The simulated device
reads one sector from a disposable read-only image and records the order of eject and
disconnect. Physical gadget behavior and Windows volume handling still require operator
acceptance. A fake hub that only denies reconnects cannot test the web service timer.

## Deferred

- Roles beyond admin, operator and viewer
- WireGuard/5G and full deployment hardening
