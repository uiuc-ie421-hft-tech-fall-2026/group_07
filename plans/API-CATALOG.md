# Shared API Catalog (Frozen Contract)

**Status:** Frozen for implementation after adversarial audit remediation.  
Backend, Feature 13 GUI, and agent tools **must** match this file. If a feature doc disagrees, this file wins until explicitly revised.

Auth default: session cookie `kvm_session` (HttpOnly; Secure; SameSite=Strict) unless marked otherwise.

---

## Compatibility with Fall 2025 prototype

| Prototype path | Keep? | Notes |
|---|---|---|
| `WS /control` | **Yes — canonical HID** | Do not rename in MVP. Catalog previously wrongly said `/ws`. |
| `WS /ws/client` | Yes | NBD client |
| `POST /api/power` (no body) | **Yes — legacy** | Always GPIO short-press pulse; response `{"status":"triggered"}`. Prefer JSON body form below for new UI/agent. |
| `/api/files`, `/api/upload`, `/api/mount_file`, `/api/delete` | **Yes — USB media** | Do **not** merge with netboot catalog. |
| `/api/drives`, `/api/mount`, `/api/unmount` | Yes | NBD |
| `/api/ip`, `/api/client_config` | Yes | |

---

## Capabilities & device

| Method | Path | Response |
|---|---|---|
| GET | `/api/capabilities` | `{gpio,bmc,netboot,iscsi,nfs,usb_ncm,thermal_camera,agent,wireguard}` |
| GET | `/api/uplink` | `{active:"eth"|"wwan", rtt_ms, wg:bool}` |
| GET | `/api/device/storage` | NVMe/SD usage, SMART summary |
| GET | `/api/ip` | `{ip}` (**exists**) |

---

## Auth (Feature 4)

| Method | Path | Notes |
|---|---|---|
| POST | `/api/auth/login` | `{username,password}` → Set-Cookie. Roles: `operator` \| `admin` (MVP: single admin user is fine; role field required in `/me`). |
| POST | `/api/auth/logout` | |
| GET | `/api/auth/me` | `{user, role}` |
| GET | `/api/auth/verify` | For Caddy `forward_auth`: `204` if cookie valid, `401` otherwise. No body. |
| POST | `/api/auth/confirm` | Issues one-time confirm token (see below). |

### Confirm tokens (CMOS / destructive)

```
POST /api/auth/confirm
{ "action": "cmos_clear" | "sanitize_drive" | "reinstall_os", "ttl_s": 60 }
→ { "confirm_token": "...", "expires_in": 60 }
```

- Token is random, server-stored, single-use, bound to `user` + `action`.
- Admin only. A user holds at most 8 unused tokens; a ninth request gets `429`.
- Destructive endpoints require header or body `confirm_token`.
- UI typed phrase (`CLEAR`) is **additional** UX, not a substitute for the token.
- CSRF: same-origin SPA + `SameSite=Strict` is MVP; no separate CSRF header required unless API is opened cross-site.

### Roles (MVP)

| Role | Allowed |
|---|---|
| `operator` | Power pulse/cycle (non-CMOS), boot select, media, sensors, agent triage/tests, non-destructive remediate, fan profile selection (including `quiet`) |
| `admin` | CMOS clear, sanitize, reinstall, automatic fan takeover and above-default temperature targets, agent mode=optimize, skip-triage |
| `agent` (service) | Same as operator via localhost + service credential; high-risk still needs human `approvals` |

---

## Power / GPIO / BMC (Features 2–3)

### Legacy (keep)

| Method | Path | Behavior |
|---|---|---|
| POST | `/api/power` with **empty / non-JSON body** | GPIO short-press pulse only. `{"status":"triggered"}`. Other methods, here and on `/api/mount_file`, `/api/delete`, `/api/mount` and `/api/unmount`: **405**. |

### Canonical (new UI + agent)

| Method | Path | Body | Behavior |
|---|---|---|---|
| GET | `/api/power/state` | — | `{state:"on"|"off"|"unknown", source:"bmc"|"gpio_led"|"none"}` |
| POST | `/api/power` | `{action, via?}` | See matrix |

**`via`:** `auto` (default) \| `bmc` \| `gpio`

**Action matrix**

| action | `via=gpio` | `via=bmc` |
|---|---|---|
| `pulse` | ATX power-button short press | — (use on/off/cycle) |
| `on` | **Only if** LED/BMC shows off, then pulse; else 409 | BMC power on |
| `off` | **Only if** LED/BMC shows on, then pulse; else 409 | BMC power off |
| `cycle` | pulse or off→on using state | BMC cycle |
| `reset` | use `/api/reset` | BMC reset if supported |

If `via=auto`: prefer BMC when `capabilities.bmc` and health OK; else GPIO rules above.

| Method | Path | Body | Notes |
|---|---|---|---|
| POST | `/api/reset` | `{}` | GPIO reset pulse |
| POST | `/api/cmos-clear` | `{confirm_token}` | LED interlock; 409 if powered on; admin only |

---

## USB virtual media (prototype — keep names)

| Method | Path | Notes |
|---|---|---|
| GET | `/api/files` | List uploaded ISO/IMG |
| POST | `/api/upload` | Multipart upload |
| POST | `/api/mount_file` | `{filename}` or empty to eject. Runs off the event loop like GPIO actions; **409** `busy` while another hardware action runs. |
| POST | `/api/delete` | `{filename}` |
| GET | `/api/drives` | NBD |
| POST | `/api/mount` | NBD mount |
| POST | `/api/unmount` | NBD unmount |
| GET | `/api/client_config` | NBD WS URL hint |

Agent tool `mount_media` → `/api/mount_file` / upload flows.

BMC virtual media is separate from the hub's USB routes: the BMC itself presents an ISO to the target as a CD-ROM. The BMC tab uses `GET /api/bmc/virtual-media?server=<name>` and `POST /api/bmc/virtual-media` with `{server, action: "mount", image}` or `{server, action: "unmount"}`. kvm-web forwards the signed-in cookie to the hub's `/hub/api/vmedia/<server>`; the hub enforces operator access and the target's `vmedia_sources`, then audits the action. The same MCP tools remain available through `/mcp` and the hub agent, which asks for approval. See `group_07_project-main/docs/BMC-VIRTUAL-MEDIA.md`.

---

## Netboot catalog (Feature 1, 7) — separate namespace

**Do not** overload `/api/files`.

| Method | Path | Body |
|---|---|---|
| GET | `/api/netboot` | — → `{enabled,status,controlStatus,controlError?,host,menuUrl,imageRoot,imageCount,catalogStatus,catalogError?,current}`. `controlStatus` is `idle`, `applying`, `succeeded`, or `failed`. `catalogStatus` is `ok`, or `degraded` when kvm-web found the catalog file damaged at startup and did not load it; `catalogError` says why. |
| PATCH | `/api/netboot` | `{enabled: bool}` | Returns 202 while the isolated systemd service change runs; poll GET until completion. A concurrent change returns 409. Replaces old split `status`/`enable`. |
| GET | `/api/boot-images` | Netboot/PXE catalog (not USB uploads) → `{images[],localFiles[],maxImageBytes,catalogStatus,catalogError?}` |
| POST | `/api/boot-images/import` | `{source:"local"|"url"|"iscsi"|"ipxe", name, filename?|url?|target?}`. `ipxe` registers a plain HTTP(S) `.ipxe` URL and chains it at boot; reachability is unverified. With `NETBOOT_HTTP_HOST=auto`, a URL on the currently published boot listener is stored as `http://hub/...` and expanded to the menu's current boot server. |
| DELETE | `/api/boot-images/:id` | |
| GET | `/api/boot/current` | |
| POST | `/api/boot/select` | `{id}` |
| POST | `/api/boot/clear` | `{}` — empties the selection: the menu falls back to local-disk boot. Same catalog-change discipline as select. |
| GET | `/api/netdisk/status` | Legacy `nfs` checks remain. `iscsi.status` reports `configured` or `not_configured` for settings and tools. Use `rescue.status` for readiness. `rescue` includes `backend`, `metadata` (valid, legacy, missing or invalid), `bundlePresent`, `initiatorPackage` (present, missing or unknown), `storageConfigured` and the first `prerequisite`. Optional `daemonRunning`, `portalMatched`, `lunExported`, `initiatorMatched` and `sessionConfirmed` are absent if unchecked. `targetMountVerified` and `persistenceVerified` remain false. [Readiness examples](../group_07_project-main/images/alpine-rescue/README.md#reading-the-rescue-storage-checks). |
| GET | `/api/iscsi/luns` | `{configured, reason?, daemonRunning, portal, actualPortals, allowedInitiators, maxLunBytes, freeBytes, luns:[{name,iqn,target,size,allocated,exported,sessions,initiators}]}`. Any signed-in user. See `docs/ISCSI.md`. |
| POST | `/api/iscsi/luns` | `{name, sizeMiB, bootEntry?, bootName?}` → 201 `{lun, image?, bootEntryError?}`. Admin. A sparse file served by tgt as `ISCSI_IQN_BASE:name`, LUN 1. `bootEntry` adds a catalog entry that sanboots it. |
| DELETE | `/api/iscsi/luns/:name` | `{confirm_token}` for action `iscsi_lun_delete`. Admin. 409 while a session is open. Removes the LUN's boot entries. |

While `catalogStatus` is `degraded`, `images` is empty and `current` is null. The catalog file is left as it was, and `menu.ipxe` keeps the menu from before the restart (or one with no images, if it was missing or empty). Every catalog change returns **503** with the reason: POST `/api/boot-images/import`, POST `/api/boot-images/upload/*`, POST `/api/boot/select`, POST `/api/boot/clear` and DELETE `/api/boot-images/:id`. This check comes before each route's own checks, so every DELETE under `/api/boot-images/` and every POST under `/api/boot-images/upload/` gets 503. Repairing the file and restarting kvm-web clears it; see `docs/NETBOOT-CONTROL.md`.

Deprecated aliases (do not use in new code): `/api/images`, `/api/netboot/status`, `/api/netboot/enable`.

---

## USB profiles (Feature 6)

| Method | Path | Body |
|---|---|---|
| GET | `/api/usb/profile` | `{profile, functions[]}` |
| POST | `/api/usb/profile` | `{profile:"kvm"|"netboot"|"full"}` |

After profile apply: kvm-web **must** reopen `/dev/hidg*` and existing `/control` clients should reconnect (UI shows banner).

---

## BMC (Features 2, 10)

Browser calls under `/api/bmc` go to kvm-web (auth), which proxies to `kvm-bmc` on localhost — see [ARCHITECTURE.md](ARCHITECTURE.md).

| Method | Path | Notes |
|---|---|---|
| POST | `/hub/api/bmc/:server/power` | The selected server card makes the operator type the exact target name, then calls kvm-hub with JSON `{action, confirm: {server, host, endpoint, action}}`. Operators and admins with target access control or full can request `on`, `soft`, `reset`, `cycle` or `off`. A mismatched confirmation returns 409. The audited power tool returns the prior state and BMC reply. |
| POST | `/hub/api/bmc/:server/serial` | JSON `{host, endpoint}` plus at most one of `key` or `text`. Any signed-in role may read the bounded serial screen where target access permits; sending a key or text needs operator/admin and target access control/full. Input text is printable ASCII without a leading tilde; busy sessions return 409 and the browser has no takeover path. |
| POST | `/hub/api/memtest` | `{machine_id, transcript}` from one memtest run. Any signed-in role. Parses explicit evidence and, only for a unique locator matching the reviewed component map, returns a draft finding form; it records nothing. |
| GET | `/api/bmc/health` | Loopback sidecar cache via authenticated kvm-web proxy; includes `configured`, `reachable`, `stale`, `observed_at`, power and firmware. |
| GET | `/api/bmc/sensors` | `{reachable,stale,observed_at,sensors[]}`; values may be null. |
| GET | `/api/bmc/events` | `{reachable,stale,observed_at,events[]}`; optional `?since=YYYY-MM-DDTHH:MM:SSZ`. |
| GET | `/api/alerts` | Hub monitor state: `{running, updated_at_unix_ms, poll_s, channels[], active[{id,severity,title,detail,since}], recent[events], last_delivery}`, or `{running:false}`. (**exists**) |
| GET | `/api/bmc/fans` | Fan controller state: mode, profile, per-zone duty and reason, warnings, recent decisions, plus sidecar/sample identity and ownership/restore/mode-readback evidence; see `docs/FANS.md`. (**exists**) |
| POST | `/api/bmc/fans` | `{mode?: "bmc"|"advise"|"auto", profile?: "quiet"|"balanced"|"cool"}`; operators and admins may select any listed profile. `auto` needs admin and `FAN_CONTROL=1`, and is refused while ownership or restore evidence is uncertain; audited `fan_control`. (**exists**) |
| GET | `/api/bmc/history` | `{reachable,stale,observed_at,interval_s,times[],series[{id,name,unit,values[]}]}`; numeric sensor readings for the last hour. (**exists**) |
| POST | `/api/bmc/dump` | Operator or admin. Bounded diagnostic dump as **JSON** (`format:"kvm-bmc-dump/1"`): cached health plus fresh `power`, `chassis`, `inventory` (BMC info, FRU), `sensors` (with thresholds) and `sel` sections, `errors`/`skipped` per section, under 180 000 bytes; 409 while one runs, 429 within 30 s of the last. Audited `bmc_dump`. (**exists**; deviation: JSON, not a zip of a Redfish crawl, since the X9 is IPMI-only and the reply is one document for the agent; nothing is stored on disk. See `services/kvm-bmc/README.md`.) |
| GET/POST | `/api/bmc/thermal-policy` | Fan controller policy: GET `{mode,profile,classes[{class,default_target,target,effective_target,limit,min_target,max_target}],zones,safety,...}`; POST `{mode?, profile?, targets?:{class: °C\|null}\|null}`. Admin for `mode:"auto"` and for any target above its built-in value; operator may lower targets, reset them and pick a profile; limits and full-speed protections never change. Needs `KVM_BMC_VERIFIED=1` to POST. Audited `thermal_policy`. (**exists**; deviation: the planned `max`/`balanced`/`quiet` profiles are the existing controller's modes `bmc`/`advise`/`auto` and profiles `quiet`/`balanced`/`cool`, see `docs/FANS.md`.) |
| GET | `/api/inventory` | `{machines:[...]}` latest reviewed DMI snapshot per machine. |
| GET | `/api/inventory/:id` | Latest reviewed snapshot for one machine. |
| GET | `/api/component-map/:id` | Root-managed reviewed FRU labels and optional exact source locators for one machine; 404 when absent, 422 when invalid. Read only. |
| POST | `/api/inventory/manual` | Session-authenticated reviewed import of `rescue-inventory` JSON; audited. Separate from boot-net bearer reporting. |
| POST | `/api/inventory/report` | **Boot-net bearer** (below), not session cookie |
| PATCH | `/api/inventory/:id` | labels |

---

## Diagnostics (Feature 8)

| Method | Path | Notes |
|---|---|---|
| POST | `/api/diagnostics/memory` | MemoryFinding |
| GET | `/api/diagnostics/edac/latest` | Latest imported raw rescue EDAC observation or `null`; read only. |
| GET | `/api/diagnostics/edac/history` | Up to 20 imported raw observations in `observations`; read only. |
| GET | `/api/diagnostics/clock/latest` | Latest imported PTP device discovery or `null`; read only, no offset or drift claim. |
| GET | `/api/diagnostics/clock/history` | Up to 20 imported PTP discovery observations in `observations`; read only. |
| GET | `/api/diagnostics/memory/latest` | |
| GET | `/api/diagnostics/memory/history` | Findings carry `resolved:{note,resolved_at,resolved_by}` once closed. |
| POST | `/api/diagnostics/memory/resolve` | `{machine_id,slot_label,note}` closes the open finding for that slot; 404 if none. (**exists**) |
| GET | `/api/diagnostics/report` | Downloadable JSON snapshot of reviewed inventory, the last 100 memory findings and audit events, plus the latest raw EDAC and PTP discovery observations or `null`; `verification:recorded-evidence-only`, no hardware-health claim. |

---

## Thermal camera (Feature 9)

Renamed from `/api/thermal/*` (2026-12-15): "thermal" already names the fan-tuning routes (`/hub/api/thermal/...`, `/api/bmc/thermal-policy`), so everything about the camera is `thermal-camera`. The planned MJPEG stream became a polled PNG: the hub has no JPEG encoder in the standard library, kvm-web relays one answer per request, and the camera runs at 1 to 5 frames a second anyway. kvm-web relays these to the loopback `kvm-thermal-camera` sidecar (`127.0.0.1:8005`), like `/api/bmc/*`. See `docs/THERMAL-CAMERA.md`.

| Method | Path | Notes |
|---|---|---|
| GET | `/api/thermal-camera/status` | `{configured,source,verified,server,fps,width,height,observed_at,stale,error,regions[]}` (**exists**) |
| GET | `/api/thermal-camera/reading` | `{min_c,max_c,mean_c,hottest,scale,regions[{name,…,max_c,state}],alerts[],stale,observed_at}`; `?grid=1` adds a ≤80×60 grid. Also readable with the monitor token. (**exists**) |
| GET | `/api/thermal-camera/frame.png` | latest false-colour frame, polled (replaces `/api/thermal/stream`) (**exists**) |
| POST | `/api/thermal-camera/snapshot` | operator or admin; saves PNG + reading under `/var/lib/kvm/thermal-camera`; audited `thermal_camera_snapshot` (replaces `/api/thermal/snapshot`) (**exists**) |
| GET | `/api/thermal-camera/snapshots`, `/api/thermal-camera/snapshots/<id>.png\|.json` | saved snapshots (**exists**) |

`/api/capabilities.thermal_camera` is true when `/etc/kvm/thermal-camera.conf` has `ENABLED=1`.

---

## Audit (Feature 4)

| Method | Path | Notes |
|---|---|---|
| GET | `/api/audit` | `?limit=&action=` |
| POST | `/api/audit/internal` | **localhost only**; sidecars. Header `X-KVM-Internal-Token` from `/run/kvm/audit.token` (0600, new at each kvm-web start); loopback peer with no `X-Forwarded-For`/`Forwarded`; a session never counts; Caddy answers 404. Body `{source, action, result, user?, target?, meta?}`, validated, ≤ 8 KiB; kvm-web sets `ts`, `request_id`, `via:"internal"` and `meta.source`. → `{status:"ok", request_id}`. (**exists**; see `docs/AUTH.md`) |

---

## Agent (Features 5, 11)

The live read-only playbook is served by the hub at `/hub/api/agent/playbook` (`GET` current session, `POST` start), with `/preview` (`GET`) and `/continue`, `/verify`, `/inspect-image`, `/takeover`, `/action` (`POST`). The web service separately serves `GET /api/agent/observation` and `GET /api/agent/snapshot`. The routes in the table below are proposed future API routes, not the live playbook API.

**AG01/AG02 one-server target binding on the live playbook routes:** [one-server target
contract](AG01-PLAYBOOK-TARGET-CONTRACT-2026-12-19.md) and its
[request/response cases](AG01-PLAYBOOK-TARGET-CASES-2026-12-19.json). Preview
accepts an optional `server`; start echoes that server, an opaque
`endpoint_revision` and `expected_test`. A one-target legacy request may omit
the new fields, but zero or multiple eligible targets cannot silently select
a BMC. Continue, image inspection and verify stay bound to the session's original target. Hub
power/LED observations remain unlinked until a physical mapping is verified; automated
power evidence comes only from the selected BMC. A memory finding is used only when its
machine ID matches the target's linked inventory ID.
Implemented in `services/kvm-hub/playbook.py` and `services/kvm-hub/hub.py` with offline tests ([#77](https://github.com/ShadoHax/ie421fa26/issues/77)); the console UI sends the displayed target and endpoint revision after AG03 ([#130](https://github.com/ShadoHax/ie421fa26/issues/130)). Live acceptance (R10) remains open.

| Method | Path | Notes |
|---|---|---|
| GET | `/api/agent/session` | triage + state machine |
| POST | `/api/agent/start` | begin observe/triage |
| POST | `/api/agent/mode` | `{mode}`; `optimize` = admin |
| POST | `/api/agent/tests/:id/run` | |
| POST | `/api/agent/approvals/:id` | `{decide:"allow"|"deny"}` |
| POST | `/api/agent/takeover` | |
| GET | `/api/agent/snapshot` | JPEG+JSON — **see snapshot strategy below** |
| POST | `/api/agent/tools/:name` | optional RPC; prefers REST above |

### BIOS optimize mode (Feature 11, S7)

Served by kvm-hub under `/hub/api/bios` with the console's sign-in (**exists**; see `docs/BIOS-OPTIMIZE.md`). Deviation: the proposed `POST /api/agent/mode {mode:"optimize"}` is `PUT /hub/api/bios/mode {enabled}`, admin only, off by default, audited `bios_optimize_mode`. Any role may read and preview; changes need operator. Approval is the Hub page's `POST /hub/api/agent/decide` on the plan's conversation, whose action `apply_bios_plan` needs access=full, so only an admin can approve.

| Method | Path | Notes |
|---|---|---|
| GET | `/hub/api/bios` | `{mode, profiles, settings, servers[], plans[], approval_ttl_s}` |
| PUT | `/hub/api/bios/mode` | `{enabled: bool}`; admin |
| GET | `/hub/api/bios/servers/:server/settings` | `{source:"redfish"\|"record"\|"none", settings{id:{status,value,attribute?,raw?}}, record, pending?, bios_version?}`; Redfish live, else the latest record |
| POST | `/hub/api/bios/servers/:server/record` | `{settings:{id:value}, bios_version?, note?, paths?}` → 201 `{record}`; operator; values a person read in BIOS setup (reviewed); audited `bios_record` |
| POST | `/hub/api/bios/servers/:server/preview` | `{profile:"virtualization"\|"low_power"\|"netboot"}` → `{plan}`; not stored |
| GET | `/hub/api/bios/plans` | `{plans[]}`, newest first |
| POST | `/hub/api/bios/plans` | `{server, profile}` → 201 `{plan}` waiting for approval (or `blocked`); 409 when the mode is off or nothing would change; operator; audited `bios_proposal` |
| GET | `/hub/api/bios/plans/:id` | `{plan}` |
| POST | `/hub/api/bios/plans/:id/step` | `{step, done?, note?}`; approved checklist plans; operator; audited `bios_step` |
| POST | `/hub/api/bios/plans/:id/verify` | Redfish: read back after the reset; checklist: compare a record made after the approval; operator; audited `bios_verify` |
| POST | `/hub/api/bios/plans/:id/rollback` | → 201 a new plan back to the earlier values, waiting for approval; operator |
| POST | `/hub/api/bios/plans/:id/cancel` | withdraws a waiting plan; operator; audited `bios_withdraw` |

Plan states: `awaiting_approval`, `declined`, `expired` (4 h, or a hub restart), `superseded`, `withdrawn`, `blocked`, `approved` (a checklist to follow), `applying`, `apply_failed`, `pending_reboot` (Redfish values pending; the hub never resets for them), `verified`, `mismatch`. Agent tools: `bios_profiles`, `get_bios_settings`, `preview_bios_plan`, `propose_bios_plan` (read), `record_bios_settings` (control, unreviewed), `apply_bios_plan` (full; approved Redfish plans only).

### Fan tuning (D4)

Served by kvm-hub under `/hub/api/thermal` with the console's sign-in (**exists**; see `docs/FANS.md`, "Tuning"). The suggestion comes from the BMC sidecar's loopback `GET /thermal-tuning`; an approved plan is applied through the sidecar's `/thermal-policy` (the route kvm-web proxies as `/api/bmc/thermal-policy`) with `admin:true`. Off by default (`PUT /hub/api/thermal/mode`, admin, audited `thermal_tuning_mode`). Approval is `POST /hub/api/agent/decide` on the plan's `[fans]` conversation, whose action `apply_thermal_plan` needs access=full, so only an admin can approve.

| Method | Path | Notes |
|---|---|---|
| GET | `/hub/api/thermal` | `{mode, plans[], approval_ttl_s, settle_s, role}` |
| GET | `/hub/api/thermal/suggest` | `{mode_enabled, suggestion{status,changes,loosens,reasons,warnings,summary}, policy, history}`; changes nothing |
| PUT | `/hub/api/thermal/mode` | `{enabled: bool}`; admin |
| POST | `/hub/api/thermal/plans` | `{note?}` → 201 `{plan}` waiting for approval; 409 when off or nothing to change; operator; audited `thermal_proposal` |
| GET | `/hub/api/thermal/plans/:id` | `{plan}` |
| POST | `/hub/api/thermal/plans/:id/verify` | check temperatures since the apply; a loosening plan out of bounds is reverted; operator; audited `thermal_verify` (`thermal_revert`) |
| POST | `/hub/api/thermal/plans/:id/rollback` | → 201 a new plan back to the earlier values; operator |
| POST | `/hub/api/thermal/plans/:id/cancel` | withdraws a waiting plan; operator; audited `thermal_withdraw` |

Plan states: `awaiting_approval`, `declined`, `expired` (4 h, or a hub restart), `superseded`, `withdrawn`, `approved`, `applying`, `apply_failed`, `settling` (checked by the hub after 30 min), `verified`, `unverified` (too few samples), `out_of_bounds`, `reverted`. Agent tools: `suggest_thermal_tuning`, `propose_thermal_tuning` (read), `apply_thermal_plan` (full; approved plans only).

### Power supplies and hardware profiles

Served by kvm-hub with the console's sign-in (**exists**; see `docs/HARDWARE-PROFILES.md`). Stored in the hub's state directory as `hardware-profiles.json`. The power supply summary is in each `GET /hub/api/fleet` server as `power_supplies {desired, desired_source, desired_confirmed?, expected, expected_source, expected_confirmed?, bay_count, bay_count_source, bay_count_confirmed?, detected, installed, assessment, numbering_disagreement, ok, fault, warning, not_detected, unknown, text, source, supplies[{name, status, detail, state}]}`, with `info_needed {open, questions[]}`. `desired` is the reviewed intended installed count (`psu_desired`), independent of physical `bay_count`; the `expected` fields are compatibility aliases; `installed`/`detected` is observed presence and `supplies[]` keeps per-bay presence and health. The fleet adds `power_supplies {servers_with_fault, servers_short, faults, warnings, expected_unknown}` and `info_needed` (servers with open questions). A supply in fault, or fewer installed than the reviewed intent, is added to the server's `attention` list.

| Method | Path | Notes |
|---|---|---|
| GET | `/hub/api/ai-status` | `{usable, features{hub_agent, hardware_lookup, screen_reading, health_checks}, role, can_configure}`; any signed-in role; no key material. Drives the sign-in banner. |
| GET | `/hub/api/hardware` | `{servers[{server, version, info_needed, questions[]}], ai, can_edit}`; any signed-in role. |
| GET | `/hub/api/hardware/:server` | `{server, version, fields{name: {label, value, source, state, confirmed?, model?, at?, confidence?, reason?, by?, read_value?}}, questions[], skipped[], info_needed, notes[], lookup, can_edit}`; header `ETag: "hardware-<version>"`. Sources `fru`, `redfish`, `bmc`, `inventory`, `config`, `manual`, `ai`, `default`; states `known`, `guessed`, `unknown`. |
| PUT | `/hub/api/hardware/:server` | `{fields{name: value\|null}, version}` or `If-Match`; admin; sets (null clears) admin values; 428 without a version, 409 `{error, current}` on a stale one. Audited `hardware_profile_edit`. |
| POST | `/hub/api/hardware/:server/confirm` | `{fields[], version}`; admin; confirms AI or default guesses. Audited `hardware_profile_confirm`. |
| POST | `/hub/api/hardware/:server/answer` | `{question, action: confirm\|set\|skip\|reopen, values?, version}`; admin. Audited `hardware_profile_answer`. |
| POST | `/hub/api/hardware/:server/lookup` | admin; one model call through `lookup_hardware_profile`; 200 `{…profile, result{status: filled\|cached\|nothing_missing, filled[]}}`, 409 when no provider is usable or no model is known, 429 when rate limited, 502 when the reply is unusable. |
| POST | `/hub/api/hardware/:server/observe` | any signed-in role; reads the BMC's FRU (and the rescue inventory for a target with `inventory_id`) into the profile. |

Agent and MCP tools: `power_supply_status` (read; also in stdio kvm-mcp, without the profile's count), `hardware_profile`, `hardware_questions` (read), `lookup_hardware_profile` (read, audited with its status, filled fields and model, never a key). Settings in `agent.conf`: `HW_LOOKUP_AUTO` (default 1), `HW_MAX_PER_HOUR` (default 10).

### Agent snapshot strategy (mandatory)

`/dev/video0` is exclusively used by the WHEP ffmpeg pipeline. **Do not** open a second V4L2 capture for snapshots.

**Chosen approach:** ffmpeg in `kvm-stream` tees annotated stills:

1. `start_stream.sh` adds a tee/filter that writes `/run/kvm/last_frame.jpg` every ~1s (atomic replace via `.tmp` + rename).
2. `GET /api/agent/snapshot` reads that JPEG + packs JSON observe bundle.
3. If file stale (&gt;3s), return 503 `video_stale` (UI/agent treat as no_signal).

Alternatives explicitly **rejected** for MVP: second `v4l2-ctl` grab; stopping MediaMTX to snapshot.

### Agent auto-remediate defaults

```
AUTO_REMEDIATE_AFTER_TRIAGE=0   # was AUTO_REMEDIATE=1 — off until triage gate passes
AUTO_DESTRUCTIVE=0
```

Non-destructive auto-remediate may be enabled only after triage confidence ≥ τ or human “Run playbook”.

---

## Video (WHEP)

Not a kvm-web JSON API, but part of the contract:

| Path | Upstream | Auth |
|---|---|---|
| `/whep/*` (via Caddy) | MediaMTX on localhost | Cookie via `forward_auth` → `/api/auth/verify`. The HDMI offer and session resource also accept a short-lived query token from `GET /api/video/token`. |
| `/webcam_audio.json` | Volatile webcam level and spectrum history (previous five minutes) | Session cookie via `forward_auth`; no raw PCM and no video token. |

| Method | Path | Notes |
|---|---|---|
| GET | `/api/video/token` | `{url, token, expires_in}` for players that struggle with cookies. Any signed-in role. 60 s, reusable for the HDMI WHEP offer and its session resource (`?token=` appended); `/api/auth/verify` accepts it only for those paths in Caddy's `X-Forwarded-Uri`. The separate webcam viewer requires a signed-in browser session. Bound to the issuing session (ends at sign-out or role change); ≤ 8 per session. (**exists**; see `docs/AUTH.md`) |
| GET | `/api/video/health` | `{ok, last_frame_age_s, capture_mode, capture_mode_state, frame_freshness}`; `ok`/`last_frame_age_s` keep their old boolean/number-or-null types, while mode and freshness separately report trusted capture configuration and heartbeat age (see `docs/VIDEO-HEALTH.md`) |
| GET | `/api/agent/snapshot` | Authenticated JPEG still from the existing capture process; 503 if missing or older than 3 seconds. |
| GET | `/api/agent/observation` | Authenticated read-only power LED state and the same video health object with observation time, input status, `action_in_progress` and the latest memory finding; `hardware.capture_device` remains only the local `/dev/video*` probe, with no BMC or remote-capture inference. |

Stall signal for UI: if `last_frame_age_s > 2.5`, show stall banner (replaces guessing from MediaMTX alone).

---

## Site map stretch (Feature 13)

| Method | Path | Notes |
|---|---|---|
| GET | `/api/site` | Stretch only; omit from MVP capabilities. Superseded by the rack layout below. |

### Rack layout (S8)

Served by kvm-hub with the console's sign-in (**exists**; see `docs/RACK.md`). Deviation: the proposed `GET /api/site` is `GET /hub/api/racks`. Stored in the hub's state directory as `racks.json`.

| Method | Path | Notes |
|---|---|---|
| GET | `/hub/api/racks` | `{version, racks[{id, name, height, items[]}], updated, updated_by, servers[], unplaced[], missing[], can_edit, limits}`; header `ETag: "racks-<version>"`. Any signed-in role. Items: `{server, bottom, height, console?}` (server = a `bmc-targets.ini` section or `@console`) or `{kind: switch\|pdu\|patch-panel\|blank\|other, label, bottom, height}`. |
| PUT | `/hub/api/racks` | `{version, racks[]}` or `If-Match: "racks-<version>"`; admin. 200 GET shape + `notes[]` (e.g. unknown servers kept); 400 `{error, problems[]}` (bounds, overlap, height 1–60 U, ≤ 16 racks, ≤ 240 items, a server placed twice, two console machines); 409 `{error, current}` on a stale version; 428 without a version. Atomic write; audited `rack_layout_save`. |

---

## WebSockets

| Path | Purpose | Auth |
|---|---|---|
| `/control` | **HID keyboard/mouse (canonical)** | Cookie on upgrade |
| `/ws/client` | NBD | Hub bearer token (`nbd`, `control` or `full`) over WSS; Caddy `forward_auth` asks kvm-hub's `/hub/nbd-auth` |
| `/ws/telemetry` | sensors | Cookie |
| `/ws/serial` | SOL | Cookie |
| `/ws/agent` | triage/playbook events | Cookie |

Caddy must proxy `/control` and `/ws*`, not only `/ws*`.

---

## Boot-net inventory token

`POST /api/inventory/report`:

- `Authorization: Bearer <boot_token>`
- Source IP must be on boot subnet (`192.168.66.0/24` or `usb0` subnet)
- Token from `/etc/kvm/boot_token` (rotate manually MVP); provision it to the rescue machine through a protected channel, never in the public image or kernel command line
- Rate-limited; no session cookie accepted on this path

---

## Error shape

```json
{ "error": "power_led_on", "message": "CMOS clear refused while powered on", "request_id": "..." }
```

HTTP: `401` auth, `403` role, `409` conflict/interlock, `503` dependency/stale video.

---

## Change-review contract (offline validation only)

Typed per-operation preview envelopes, validated offline by `services/kvm-hub/change_review.py`.
The validator never dispatches anything: a valid envelope is **reviewable**, a valid confirmation
is **acknowledged**, and neither word ever means executable — no execution transport exists in
the contract. A future dispatcher must re-validate immediately before acting.

### Preview envelope

| Field | Meaning |
|---|---|
| `operation` | One of the typed operations below. Anything else is denied — there is no universal passthrough. |
| `actor` | `{name, role}` of the principal the review is for. Role is capability: `viewer` → read, `operator` → control, `admin` → full; an envelope asking above the role's access is denied as insufficient access. |
| `target` | `{machine, revision}` — machine identity plus the upstream revision (inventory/observation generation) the preview was read from. |
| `current` | Observed current state the change is relative to. Missing or empty → needs-reconciliation. |
| `requested` | The requested after-state. Keys outside the operation's schema are denied as unspecified arguments. |
| `evidence` | Non-empty list of references backing the current-state read. Missing → needs-reconciliation. |
| `expires_at` | Exact expiry (unix seconds). Missing, non-numeric, past, or more than one hour out → denied. |
| `audit` | Audit record id; a confirmation that never arrives leaves this record unresolved. |
| `recovery` | Explicit recovery path. Required for every write operation; missing → denied. |

### Typed operations

| Operation | Access | Writes | Allowed request fields |
|---|---|---|---|
| `identify_led` | control | yes | `duration_seconds`: int 1–15 |
| `set_boot_device` | control | yes | `device`: `pxe\|disk\|cdrom\|bios_setup`; `persistent`: bool |
| `set_fan_mode` | control | yes | `mode`: `auto\|full\|quiet` |
| `read_sensors` | read | no | `sensor`: machine-name string |

### Confirmation binding

A confirmation is `{actor, digest, approve, at}` where `digest` is the canonical SHA-256 (first
32 hex chars) of the exact envelope, sorted keys, no whitespace — the same canonicalization as
the agent's call digest. Validation order and outcomes:

| Failure | Decision |
|---|---|
| Any envelope field changed after review (digest mismatch) | non-executable |
| Confirming actor's name or role differs from the reviewed actor | non-executable |
| `at` missing or non-numeric | non-executable |
| `at` later than `expires_at`, or approval used at/after `expires_at` | non-executable |
| Same digest acknowledged before (replay) | non-executable |
| `approve` not literally true | non-executable |
| All checks pass | **acknowledged** — a record, never a dispatch |

### Decision matrix for previews

| Envelope state | Decision |
|---|---|
| Unknown operation, unspecified arguments, out-of-range fields, missing recovery, missing/past/unbounded/ambiguous expiry, malformed actor or target, actor role below the operation's access | denied |
| Missing evidence, unrecorded current state, unrecorded audit id | needs-reconciliation |
| Complete and exact | reviewable (preview only) |

Candidate driver boundaries: the schemas above are the contract surface; a driver may implement
only a subset, and an operation with no driver stays reviewable-but-never-dispatched.

## Account lifecycle review (offline validation only)

`services/kvm-mcp/account_lifecycle.py` models create, privilege change, enable, disable and
delete as separate typed transitions over fictional BMC slot records
(`{slot, name, enabled, privilege, protected}`). Same boundary as the change-review contract:
**accepted** previews may be compared with a later readback — nothing here performs an account
change. Authentication material may not appear in any review object, readback, audit record or
history; records containing keys like `password`, `token` or `secret` are refused outright
(`auth_material_in_review`).

### Lifecycle states and transitions

| From → action | Precondition | Outcome |
|---|---|---|
| free slot → `create` | non-reserved slot id, unique name, privilege name valid for the generation | account appears enabled at canonical privilege |
| disabled → `enable` | slot exists, unprotected | re-enabled; no alternate access needed (restores access) |
| enabled → `disable` | not protected/reserved, verified alternate access, never the last enabled administrator | account disabled; temporary by nature — `enable` reverses |
| any privilege → `change_privilege` | privilege name valid for the generation; demotions count as access loss | canonical privilege recorded |
| slot → `delete` | same access-loss rules as disable | slot record removed |

Access-loss transitions (`disable`, `delete`, demotion below `administrator`) always require
`alternate_access: {account, verified: true}`. Removal of the last enabled administrator is
refused (`last_administrator`), the acting account refusing its own last path is refused
(`self_lockout`), and reserved/protected slots are refused (`protected_slot`; slot 1 is
firmware-reserved by convention).

### Readback

`confirm_readback` compares the accepted expected records with an observed readback: agreement
marks the step applied; disagreement leaves the model **unresolved** — no retry, no touching
another account — and any later account-removing transition is refused (`unresolved_prior_step`)
until the state is reconciled.

### Generation privilege reconciliation

`GENERATION_PRIVILEGES` maps generation-specific names (e.g. `admin` on supermicro-x9) to the
canonical IPMI levels `no_access|callback|user|operator|administrator|oem`. An unknown generation
or privilege name is refused rather than guessed. Missing firmware support observed: no
generation fixture exposes slot-protected metadata beyond the convention above, and X9's IPMI
surface offers no privilege levels beyond the standard table — finer BMC roles (e.g. KVM-only
operators) remain unsupported.

## Interface change planning (offline dry-run only)

`services/kvm-mcp/network_change_plan.py` renders a dry-run diff for one interface field at a
time (`address_source`, `address`, `netmask`, `gateway`, `vlan`, `dns`, `hostname`, `ipv6_mode`,
`interface_mode`). Multi-field previews are refused — each review stays a single operation type.
An **accepted** preview carries: old versus proposed values, the unchanged settings, affected
sessions, expected device identity, recovery route + contact, pre-change backup reference, owner
and a bounded observation window (60–3600 s). Every safety field is mandatory; a `static`
address-source change also requires `with_address`.

Post-commit readback separates three distinct unresolved outcomes — `no_endpoint`, `wrong_board`,
`settings_diverged` — from `applied`. `preview_rollback` refuses (`unconfirmed_machine`) unless
the endpoint's identity was actually verified: no retry or rollback may act on an unconfirmed
machine.

Allowed transitions: `dhcp → static` (requires proposed address), `static → dhcp`, and any other
single-field edit. Lost access after commit, unavailable rollback and unexpected peers are
terminal reviews — they stop rather than retry.

---

## Change control

Edits to this file require updating Feature 13 `04-component-and-api-map.md` and `ARCHITECTURE.md` in the same change.
