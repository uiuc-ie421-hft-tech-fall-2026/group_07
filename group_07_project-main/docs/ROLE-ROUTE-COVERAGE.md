# Role and route coverage

`tests/role_route_matrix.json` is the machine-readable table of every route the edge and the
services answer, with the credential, role, per-target access, confirmation and audit behaviour
each one expects. `tests/route_inventory.py` statically extracts the routes the code actually
dispatches and `tests/test_route_coverage.py` diffs both ways, runs the negative controls, and
re-checks the central expectations against a running hub and kvm-web. This document is the
narrative half: how requests flow, what is deliberately not in the matrix, and one example of
each authentication boundary.

## How the matrix reads

One row per (service, transport, method, path pattern). Dynamic server ids are always the one
canonical placeholder `<server>`; other dynamics are typed `<id>`, `<file>`, `<name>`,
`<machine>` for readability and collapse to the same wildcard when the diff matches them.
`expect` is the service-side outcome for a request bearing only that role's credential, and
`edge` says whether the Caddy edge forwards the request at all. Read-like POSTs — endpoints
that use POST for a body but only read, such as `POST /hub/api/memtest`, the BIOS settings
preview, the serial-buffer read with no input, `POST /api/bmc/dump` and the hardware observe —
carry `"read_like": true`; the role column still reflects what the server enforces, which for
several of them is the control role because the global method gate cannot tell them apart.

## Three request traces

### A read: `GET /hub/api/bmc/x9-lab/sensors`

1. Caddy receives it under `/hub/api/*`. The catch-all block first runs `forward_auth` to
   kvm-web's `/api/auth/verify`; without a valid session cookie the request ends there with 401
   and never reaches the hub.
2. Caddy proxies to kvm-hub (`127.0.0.1:8003`), whose dispatcher strips `/hub/api/` and enters
   `console_api` (hub.py). The hub does not trust the edge: it re-resolves the cookie itself by
   calling kvm-web's `/api/auth/me`, so a revoked session dies here even though the edge just
   approved it. Anonymous gets 401.
3. The route regex `bmc/<server>/(sensors|events)` matches with method GET. Any signed-in role
   may read — there is no `need()` call on this path.
4. The handler calls `hub.call("get_sensors", ..., caller={"access": "read"})` in kvm-mcp's
   server.py, which validates the caller cap and the target's configured access level, picks the
   driver for `x9-lab`, and reads the BMC. Read-level calls are not audited.

### Named BMC reads: `GET /hub/api/bmc/x9-lab/(boot-device|users|network)`

1. Same edge path as the sensor read: `forward_auth`, hub re-resolution, then the route.
2. Each named read maps to exactly one read-only kvm-mcp tool with a fixed argument set —
   there is no way to pass a tool name, channel or extra arguments from the browser.
   `boot-device` follows the sensor rule (any signed-in role); `network` requires operator
   and `users` requires admin, both enforced with `need()` before any target resolution or
   driver invocation, so a viewer probing a missing server learns nothing about which
   servers exist (403, not 404).
3. The reply is filtered to a fixed field list per route; driver keys outside the reviewed
   schema never cross the browser boundary. If the result's `server` field does not echo
   the requested target — a driver or endpoint mixup — the reply is 503, so a read issued
   against one machine can never deliver another machine's data.

### The same rule in the hub agent's chats

A conversation reaches the browser through `GET /hub/api/agent`, `GET /hub/api/agent/conversations/<id>`
and the answers to `chat` and `decide`, which every role may read or (for the last two) operators may
call. So the roles of the named reads apply there too, from one table (`TOOL_ROLES` in agent.py):

- the agent runs `get_bmc_users` or `ipmi_raw` only for an admin, `get_bmc_network` only for an
  operator or admin, and none of them in a health check, summary or image run, whose text every role reads;
- once a conversation has run one, roles below see only that it exists: no title, messages, replies,
  tool results or approval card, and `chat` and `decide` answer 403;
- in such a conversation the agent saves no memory note and no health check prompt.

Start a new chat to keep working with a lower role. Conversations that did not run these tools are
unchanged.

### A timed physical mutation: `POST /hub/api/bmc/x9-lab/identify` with `{"seconds": 15, "confirm": {...}}`

1. Same edge and fresh session path as power — the route ends in `/identify`, so a revoked
   operator dies at re-check before anything else.
2. `need("operator")` first; unknown server 404, non-JSON 415. `seconds` must be an integer
   0–255 — 0 is the honest LED-off request; there is no way to reach the driver's forced
   continuous mode because the handler always passes `force: false`.
3. The confirmation echoes `{server, host, seconds, endpoint}` exactly as presented, where
   endpoint derives from the current target config. Anything else is 409, so a stale page
   cannot blink a re-aimed machine.
4. Only then `hub.call("identify_led", ..., caller={"access": "control"})` runs; the control
   level means a read-only target refuses even an admin, and the call is audited with the
   operator's console identity. The physical LED itself is outside what software can confirm —
   the page keeps "LED seen blinking" as a separate human observation field.

### Reviewed-state editing: `POST /hub/api/bmc/x9-lab/boot-device`

1. Fresh session, `need("operator")`, 404/415 ordering as with power. The device must be one
   of the canonical names (`none` is the clear), `persistent` and `efi` real booleans —
   separating one-time from persistent and legacy from EFI at the schema, not in prose.
2. Two independent confirmations. `confirm` echoes server, host, endpoint and the exact
   requested tuple, derived from the current target config. `reviewed` echoes the override
   the operator was shown; the hub then re-reads the live override under the shared boot
   lock (the same lock virtual-media boots serialize on, so an edit cannot interleave with
   a media boot) and answers 409 with the current state when it no longer matches.
3. Only then one `set_boot_device` call, an immediate re-read through the same driver, and
   a reply carrying before/readback. Once the BMC accepted the write, a failed re-read still
   answers 200, with `unconfirmed: true` and `readback.error`. The route never calls power — the response states that
   the override only arms the next boot. Control-level: read-only targets refuse even an
   admin before any setter runs; the mutation is audited.

### Per-target fan visibility: `GET /hub/api/bmc/x9-lab/fan-status` and guarded writes `POST .../fan-mode` / `POST .../fan-duty` (PAR14)

1. The read follows the named-read rule: any signed-in role, fixed tool (`get_fan_status`),
   fixed field list, server echo enforced. On top of the driver read the gateway probes the
   fan-control sidecar and adds two computed blocks: `ownership` — three-valued `controlled`
   (true/false/unknown, where an unreachable sidecar is *unknown*, never permission) — and
   `writes`, the gateway's own eligibility verdict with every blocking reason stated. The
   panel's dead controls render exactly these reasons, so what is offered and what the hub
   would accept can never drift apart.
2. Ownership matching is by target host: a sidecar engaged on a *different* machine is no
   claim on this one, and a damaged ownership record (`ownership_blocked`) blocks everything.
   "Avoid a competing writer" means an engaged controller on this target refuses manual
   mode/duty writes with 409 before any driver write.
3. The writes mirror reviewed-state editing: fresh session, `need("operator")` before target
   resolution, 404/415 ordering, exact target-bound `confirm` echo, and a `reviewed` echo of
   the displayed mode and zone duties re-checked against a fresh `get_fan_status` read under
   the per-server fan lock. Thermal evidence is a hard gate: the re-read forces fresh samples
   (`max_age` 0, not the panel's 30-second display cache), an empty or all-unreadable sensor
   list is no evidence, and the write never runs without it — a duty change without telemetry
   is flying blind. The mode must be a verified readback: BMCs that cannot report their mode
   at all (iDRAC 7/8) say so with a driver note, and that note blocks writes rather than
   letting a cached or never-read value pose as the current setting. Ownership is matched by
   numeric address, not literal host string, so a DNS-named fleet target and the sidecar's
   literal IPv4 cannot look like different machines — and an unresolvable name is ambiguous,
   never a clean bill. Because the sidecar's automatic loop shares no lock with this gateway,
   ownership is re-probed under the fan lock immediately before the write; a change since the
   admitting probe is a 409.
4. Only then one control-level write (`set_fan_mode` / `set_fan_duty`), audited once, and a
   readback. An accepted write whose readback fails (including the written zone's duty)
   answers 200 with `unconfirmed: true` and `readback.error`, and is still audited. X9 boards that refuse duty writes answer 409 unsupported (permanent, not a
   retryable 503). The reply's note repeats what the driver already says: a duty write is an
   acknowledged command, and on X9 the "duty" readback is only the last value this hub
   requested — the panel labels it "last requested, not readback".

### A confirmed mutation: `POST /hub/api/bmc/x9-lab/power` with `{"action": "soft", "confirm": {...}}`

1. Same edge path as the read: `forward_auth`, then the hub.
2. `console_api` marks this path `fresh` (it ends in `/power`), so the session is re-checked
   against kvm-web right now, not served from any cache — a revoked operator cannot ride an
   open page.
3. `need("operator")` refuses viewers with 403 before anything else. Unknown server is 404,
   non-JSON is 415, an action outside the five known verbs is 400 — all before any actuator.
4. The confirmation boundary: the Servers page makes the operator type the target's exact name,
   and the body must echo exactly `{server, host, action, endpoint}` as the fleet view presented
   them, where endpoint is derived from the *current* target config. Anything else is 409, so a
   stale or malicious page cannot replay a click onto a re-aimed server.
5. Only then `hub.call("power", ..., caller={"access": "control"})` runs. kvm-mcp checks the
   caller cap *and* the target's configured access: a target configured `access = read` refuses
   even an admin with 403, and the fake actuator in the tests shows zero invocations (pinned by
   `test_allowed_global_role_on_read_only_target_is_denied_without_actuator_calls`). When a
   `bmc-targets.ini` exists it is the sole source of these per-target levels; the legacy sidecar's
   `POWER_ACTIONS` setting only shapes the fallback `default` target when no target file exists,
   so it neither widens a read-only server nor narrows a controllable one.
6. Because power is a control-level tool, the call — success or post-dispatch failure — is
   written to the hub audit log with the actor's console identity.

### A WebSocket: `/control` (keyboard/mouse) and `/ws/client` (disk)

`/control` rides the session path: the edge's `forward_auth` gates it, kvm-web's own gate then
requires operator or admin for any WebSocket upgrade (a viewer's read-only methods never include
the control sockets), and only then `mg_ws_upgrade` runs. Input events are control-plane by
construction; there is no separate read-only HID mode.

`/ws/client` is the native disk client and deliberately bypasses the browser cookie gate — the
only WebSocket route that does. Caddy forwards auth to the hub's `/hub/nbd-auth` instead, which
requires a `khub_` bearer token with nbd, control or full access. Caddy then proxies to
loopback-only kvm-web adding `X-KVM-NBD-Authorized: yes` plus the client and hub addresses;
kvm-web requires a loopback peer and verifies the forwarded token against the shared hub
token store. The socket carries disk messages only: keyboard and mouse events sent on it are
ignored, whatever the token's access. The control and mounted drive credentials are tracked separately through
[revocation and teardown](AUTH.md#network-drive-lifetime-usb03-201). No session cookie is needed.

## Auth boundaries, one example each

- **Session cookie role** — `POST /api/bmc/fans` with `mode=auto`: valid session, operator role,
  yet handing the fans to automatic mode needs admin. The operator gets 403 *and* kvm-web writes
  the denial to the audit log (`fan_control / mode=auto / denied`); the runtime probe asserts
  nothing was relayed to the BMC.
- **Monitor token** — `GET /api/bmc/health` and `/api/bmc/sensors` also accept the
  `X-KVM-Monitor-Token` header for read-only monitoring; it buys nothing anywhere else.
- **WHEP video token** — `POST /whep/hdmi/whep` on mediamtx: the edge's forward_auth accepts the
  short-lived token from `GET /api/video/token` only for the HDMI offer and its session resource.
  The `/whep/webcam/whep` route uses a signed-in browser session.
- **Boot-network bearer** — `POST /api/inventory/report`: the edge proxies it without the
  session gate but stamps `X-KVM-Boot-IP`; kvm-web requires the boot bearer *and* a client
  address on the boot subnet. Cookies never grant access here.
- **Internal audit token** — `POST /api/audit/internal`: the edge answers 404 for everyone;
  on loopback kvm-web requires the internal token, no forwarding headers, a bounded body.
- **Hub bearer token** — `POST /mcp`: `khub_` tokens with per-token access caps; an nbd-only
  token is explicitly refused even though nbd is a valid capability elsewhere.
- **NBD bearer** — `/ws/client` as traced above: the hub checks admission and kvm-web rechecks continuing access.
- **BMC video bridge** — `/bmc-vnc`: the edge session gate passes it, and the bridge *again*
  re-checks the cookie against kvm-web's `/api/auth/me`, closing the socket if the session ends
  or the role stops being a control role. BMC credentials never reach the browser.

## Deliberately uncovered routes

These exist but are not in the matrix, by design:

- **`/boot/menu.ipxe` and `/boot-images/<file>`** — the matrix rows document the honest edge
  situation (`edge: absent`): Caddy never proxies `/boot/*`, so through the edge they are the
  static catch-all, while direct loopback kvm-web applies the ordinary session gate. Real target
  booting does not use either path — `scripts/boot_asset_server.py` serves them on the isolated
  boot network. They are in the matrix because kvm-web does dispatch them, but they are uncovered
  in the sense that no end-to-end role path through the edge exists for them.
- **`/hub/nbd-auth`, `/hub/health`, `/hub/bmc-video-settings`** — loopback support endpoints the
  edge never proxies. They are in the matrix (as `edge: absent`) because they answer HTTP, but no
  external role path exists.
- **Static documents** (`/hub.html`, `/servers.html`, `/bios.html`, `/bmc-console.html`,
  `/experiments.html`, the JavaScript and images) — file-server content, not routes. The edge gates them behind
  forward_auth through the catch-all; `/` and `/index.html` are proxied to kvm-web *without*
  forward_auth (the `@entry` block) and kvm-web itself redirects signed-out document requests to
  the login page. Panel-level role hiding inside those pages is browser convenience only — every
  enforcement decision is server-side and therefore in the matrix.
- **GET/HEAD nuances on read endpoints** — several handlers accept any method or answer 405 for
  non-primary methods without enumerating them; the matrix records the methods the code
  explicitly handles, and the extraction's method evidence is deliberately conservative.

## The hub's denial-audit gap (deliberate documentation)

When a per-target access level refuses a control action — the "allowed global role on a
read-only target" case — kvm-mcp's `call()` raises the denial *before* its audit region, so
**the hub currently writes no audit record for access denials**. The denial is visible in the
HTTP response and the actuator never runs, but nothing is recorded. kvm-web does not share this
gap: its fan-control, CMOS, iSCSI and mount paths audit denials explicitly. Whether the hub
should record access denials is a design question (volume of noise vs. forensic value of refused
attempts) — recorded as a finding here rather than silently asserted away. The runtime probe in
`tests/test_route_coverage.py` pins the current behaviour, so a future fix flips one test
expectation and updates this document and the matrix in the same commit.

## The frozen catalog as an inventory input

`../plans/API-CATALOG.md` was inventoried alongside the code. The matrix documents what the
code answers; the catalog is the frozen design contract, and the two diverge in ways the matrix
makes visible. Notable examples: the catalog's `/api/uplink`, `/api/images`,
`/api/netboot/status` and `/api/netboot/enable` have no implementation (uplink status is
`/hub/api/uplink` on the hub; netboot images are `/api/boot-images`; the toggle is
`PATCH /api/netboot`); the catalog's agent endpoints (`/api/agent/session`, `/api/agent/start`,
`/api/agent/mode`) are design surface, while the implemented agent API lives under
`/hub/api/agent*`; `/api/bmc/virtual-media` exists in the implementation, not the catalog's
query-string form. Whether the catalog or the code should move is outside this card — the
matrix now gives that conversation a machine-readable baseline.

## Static analysis limits (honest scope)

The extractor reads dispatch idioms, not semantics: method evidence is collected within a few
lines of each route literal and is suppressed wherever negation or the auth gate would make it
misleading. Multi-action regex routes (BIOS/thermal/hardware plans, experiments) degrade to
path-level evidence because the method coupling is decided per action. That trades detection
strength for zero false positives: the diff stays clean on the real tree, and the negative
controls prove it still names both a removed read-like POST row and an injected undocumented
route by method and path.
