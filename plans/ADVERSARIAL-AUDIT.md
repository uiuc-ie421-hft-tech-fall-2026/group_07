# Adversarial Audit of `plans/` (cold review)

Reviewer stance: no authorship bias. Cross-checked plans against each other and against `group_05_project-main/` prototype behavior.

## Remediation status (2026-10-15)

| ID | Status | Where fixed |
|---|---|---|
| C1 HID `/control` | **Fixed** | API-CATALOG, ARCHITECTURE, GUI map, Caddy sketch |
| C2 `/api/power` compat | **Fixed** | API-CATALOG legacy + JSON matrix; Feature 3 |
| C3 media vs catalog | **Fixed** | `/api/files*` vs `/api/boot-images`; aliases retired |
| C4 snapshot vs V4L2 | **Fixed** | ffmpeg tee → `/run/kvm/last_frame.jpg` mandatory |
| H1 netboot API | **Fixed** | `GET\|PATCH /api/netboot` |
| H2 confirm_token | **Fixed** | `POST /api/auth/confirm` |
| H3 auth/verify + roles | **Fixed** | catalog + auth.conf role |
| H4 proxy ownership | **Fixed** | ARCHITECTURE.md locked |
| H5 port math | **Fixed** | BOM-AND-PORTS.md |
| H6 semester scope | **Fixed** | SEMESTER-MVP.md |
| H7 AUTO_REMEDIATE | **Fixed** | `AUTO_REMEDIATE_AFTER_TRIAGE=0` |
| H8 `/api/images` collision | **Fixed** | renamed to `/api/boot-images` |
| M1–M10 | **Addressed** | see catalog/architecture/GUI; M6 dark theme noted as explicit |

Original findings retained below for history.

---

**Original verdict:** Directionally sound but **was** not a trustworthy implementation contract. Contract layer has been remediated; re-audit before coding if plans drift again.

---

## Critical

### C1 — HID WebSocket path is wrong in the catalog

| Claim | Reality |
|---|---|
| `API-CATALOG.md`: HID is `/ws` or “existing HID WS” | Prototype uses **`/control`** (`main.cpp` upgrades `/control`; `app.js`: `ws://…/control`) |
| `02-telemetry-logs-console.md`: “HID `/ws` path in kvm_server.cpp” | False — HID is not in `kvm_server.cpp`; NBD uses `/ws/client` |

**Impact:** Feature 13 + Caddy `/ws*` proxy sketches + agent HID tools will miss the live control channel. Auth middleware that only gates `/ws*` leaves `/control` open.

**Fix:** Catalog and Caddy must list `/control` explicitly; decide whether to rename to `/ws/hid` (breaking) or keep `/control` and document it.

---

### C2 — `/api/power` contract reinvented without migration

| Claim | Reality |
|---|---|
| Catalog/GUI: `POST /api/power` with `{action, via?}` | Prototype: **any method** hits handler; **no JSON body**; always GPIO short-press pulse; returns `{"status":"triggered"}` |
| UI today | `fetch("/api/power")` with no method/body |

**Impact:** “Parity port” (13 M0) vs “new Control tab” fight each other. Agent `power` tool definitions assume the new shape.

**Fix:** Version the API (`/api/v2/power`) or define a compatibility matrix: empty POST = legacy pulse; JSON body = new actions. Update catalog + GUI map + agent tools together.

---

### C3 — Virtual media paths handwaved; catalog incomplete

Prototype paths used by `app.js` today:

- `/api/files`, `/api/upload`, `/api/mount_file`, `/api/delete`
- `/api/drives`, `/api/mount`, `/api/unmount`

Catalog says “preserve paths or alias” but Feature 13 Media tab says “existing list endpoint” without naming them. Agent tool `mount_media` has no mapped path.

**Impact:** First GUI rewrite will invent `/api/images` for ISOs and collide with netboot catalog `/api/images`.

**Fix:** Split namespaces: `/api/media/*` (USB gadget ISOs) vs `/api/images` (netboot catalog) — or document that `/api/images` is netboot-only and media keeps `/api/files`.

---

### C4 — Agent frame grab vs live FFmpeg device lock (unsolved)

Plans suggest `v4l2-ctl --stream` or “ffmpeg tee” for `/api/agent/snapshot` while `kvm-stream` already holds `/dev/video0`.

**Impact:** Snapshot endpoint fails in production or kills the WHEP pipeline (prototype already has fragile watchdog around exclusive capture).

**Fix:** Mandate one approach before Feature 5: ffmpeg tee to a still file, MediaMTX snapshot API, or second CSI path — pick one and write it into IMPLEMENTATION as non-optional.

---

## High

### H1 — Netboot enable API disagrees with itself

- `API-CATALOG` + `01-proxy-dhcp`: `POST /api/netboot/enable`
- Feature 13 component map: `GET/POST /api/netboot/status`

**Fix:** One resource: `GET/PATCH /api/netboot` or status + enable as documented in one place only.

---

### H2 — `confirm_token` undefined

CMOS clear requires `confirm_token` (Feature 3, catalog) but Feature 4 never specifies issuance (CSRF double-submit? one-time server nonce? typed `CLEAR` only?).

**Impact:** GUI and agent cannot implement approval safely; likely becomes a no-op string check.

**Fix:** Specify `POST /api/auth/confirm` → `{token, expires_in}` scoped to action, or CSRF header + typed confirm without a token.

---

### H3 — `/api/auth/verify` in Caddy sketch, missing from catalog

`01-tls-auth-audit.md` Caddy `forward_auth` calls `/api/auth/verify`; not in `API-CATALOG.md`. Roles (`operator`/`admin`) described then deferred (“role optional later”) while agent approvals and CMOS need admin.

**Impact:** Auth design is half-specified; MediaMTX gating unclear.

---

### H4 — Sidecar / reverse-proxy ownership fog

Simultaneously recommended:

- Caddy in front
- kvm-web proxies `/api/bmc/*` → `:8002`
- Catalog FastAPI on `:8001` “proxied by Caddy”
- Optional nginx for static images
- Agent, thermal, uplink monitor

No single diagram shows **who terminates auth** for each sidecar. Localhost `audit/internal` helps, but browser-facing paths could bypass kvm-web if Caddy routes `/api/images` straight to `:8001`.

**Fix:** One rule: *all* `/api/*` hit kvm-web (authz) then proxy; or Caddy forward_auth on every upstream. Draw one diagram; delete the other options.

---

### H5 — Hardware port math understated (Pi 4)

Full vision needs roughly:

| Link | Interface |
|---|---|
| Uplink | onboard eth0 or USB NIC |
| Target PXE | USB NIC `eth-boot` |
| BMC | USB NIC `eth-bmc` |
| Target KVM | USB-C OTG gadget |
| HDMI capture | CSI |
| Thermal camera | USB-A host |
| 5G modem | USB-A host |
| NVMe | USB-A host |

USB host bandwidth/power and “how many NICs” are not treated as a first-class BOM risk. Plans assume it works.

**Fix:** Add a **lab BOM + port map** with a reduced MVP cable set (e.g. BMC over shared mgmt only when available; PXE via NCM *or* eth-boot, not both required).

---

### H6 — Semester scope vs “implementation guide covers everything”

13 feature trees + agent + GUI overhaul + 5G + NFS diskless + CAD + DC map is a multi-team product roadmap, not one course term. Acceptance criteria are mostly checkbox lists without **MVP cut lines**.

**Fix:** Tag every success criterion `MVP` / `Stretch` / `Research-only`. Enforce a one-page “semester MVP” that can ship if half the backlog dies.

---

### H7 — `AUTO_REMEDIATE=1` vs triage-first narrative

Feature 5 defaults `AUTO_REMEDIATE=1` while Feature 11 says default is observe→triage→test and not jump to action. Unclear whether auto-remediate skips triage or runs after it.

**Impact:** Implementers will ship an agent that acts before discriminating tests.

**Fix:** Default `AUTO_REMEDIATE=0` until triage gate passes; or rename to `AUTO_REMEDIATE_AFTER_TRIAGE=1`.

---

### H8 — `/api/images` name collision risk

Netboot catalog uses `/api/images`. Humans will confuse with uploaded ISO media (`/api/files`). GUI Boot vs Media tabs need ruthless naming.

---

## Medium

### M1 — Power semantics: “on/off/cycle” via GPIO is fake

GPIO pulse toggles ATX; it is not idempotent `on`/`off` without LED/BMC state. Catalog lists `action: on|off|cycle|pulse` for a path that may be GPIO.

**Fix:** Only advertise on/off when `via=bmc` or when LED sense confirms; GPIO limited to `pulse`/`reset`/`cmos-clear`.

---

### M2 — USB gadget profile switch vs open HID FDs

`main.cpp` holds `/dev/hidg0/1` open. UDC unbind for profile switch will break FDs; plans mention rebind but not reopening HID in kvm-web / signaling UI to reconnect WS.

---

### M3 — CSRF called out, not designed

Hardening checklist mentions CSRF; no cookie SameSite+header scheme in catalog; SPA on same origin may be OK with SameSite=Strict — say so explicitly.

---

### M4 — WHEP / MediaMTX not in API catalog

Auth story for video is critical; path only in vite env notes. Cookie-auth for WHEP is non-trivial (players often omit cookies on separate ports).

---

### M5 — Design token typo / inconsistency

`02-design-system.md` prose cites cyan `#3dw8de` (invalid hex); CSS block uses `#3db8de`.

---

### M6 — Dark-ops UI vs project frontend guidance

Feature 13 commits to dark graphite ops UI. If course/org UI rules prefer avoiding default dark themes, this needs an explicit exception note — not a functional bug, but a process conflict.

---

### M7 — Multi-machine GUI routes without multi-machine backend

Routes `/machines/:id` and `/site` imply fleet; hardware model is one Pi ↔ one target. Stretch doc admits this late; IA presents it as primary.

**Fix:** MVP IA = single machine; fleet routes clearly stretch.

---

### M8 — Inventory report auth on boot net

Bearer boot token + source IP binding is sketched; no token distribution/rotation, no DHCP option carrying token, no risk analysis if target is compromised and hits inventory API.

---

### M9 — Eval metrics named, not operationalized

“Diagnosis accuracy”, “unassisted resolution rate” lack dataset size, labeling process, or pass thresholds. Fine for vision; weak for “implementation guide.”

---

### M10 — TLS dual-path confusion

Feature 4 still offers mongoose TLS *or* Caddy; IMPLEMENTATION recommends Caddy. Research docs shouldn’t keep equal alternatives once IMPLEMENTATION locked.

---

## Low

### L1 — `02-telemetry` claims stall detection exists tied to UI; stream watchdog is server-side — UI still needs explicit stall signal API.

### L2 — Science primer (12) acceptance (“every feature README has a science hook”) not done — process debt.

### L3 — OpenAPI “if generated” mentioned; no owner.

### L4 — Android IR emulator correctly stretch; good.

### L5 — Chip sparing correctly scoped as research; good.

### L6 — JTAG-as-gadget correctly deprioritized; good.

---

## What’s actually solid

- Triage-first vs jump-to-CMOS policy is clear and valuable (once H7 fixed).
- Separation of BMC into sidecar (avoid C++ Redfish) is pragmatic.
- Diskless NFS/iSCSI preference vs pure RAM live matches mentor intent and is technically coherent.
- USB-NCM treated as research-gated, not assumed — correct.
- GUI migration phases (parity first) are the right instinct.
- Opto CMOS interlock + LED sense is the right safety model for GPIO.
- API catalog as an idea is right; it just isn’t consistent yet (this audit’s main theme).

---

## Recommended fix order (before more feature prose)

1. Correct HID `/control`, media paths, power compatibility in `API-CATALOG.md`
2. Resolve netboot enable/status + `/api/images` vs `/api/files`
3. Single proxy/auth diagram (kill nginx-or-mongoose-or-caddy ambiguity)
4. Define confirm tokens + roles MVP
5. Solve agent snapshot vs V4L2 exclusive open
6. Add BOM/port map + semester MVP cut list
7. Align `AUTO_REMEDIATE` with triage-first
8. Then resume Feature 13 implementation against a frozen catalog

---

## Per-feature quick score (trust as build guide)

| Feature | Score | Note |
|---|---|---|
| 01 Netboot | B | Solid runbook; serving/auth ownership fuzzy |
| 02 BMC | B+ | Good sidecar call; proxy/auth H4 |
| 03 GPIO | B | Interlock good; power on/off semantics M1 |
| 04 Security | B- | Right priorities; verify/CSRF/WHEP incomplete |
| 05 Agent | C+ | Architecture OK; snapshot C4; AUTO_REMEDIATE H7 |
| 06 USB gadget | B | Research-first good; HID FD reopen M2 |
| 07 Diskless | B+ | Clearest mentor-aligned technical plan |
| 08 Memory | B | Honest about chip sparing |
| 09 Thermal/CAD | B- | Fine; Android stretch OK; Pi USB contention |
| 10 BMC deep | B | Fan safety good; OEM-specific TBD |
| 11 Triage/BIOS | A- | Best policy writing; depends on 05 fixes |
| 12 Science | B | Docs-only; fine |
| 13 GUI | C+ | Necessary; built on wrong/incomplete API assumptions (C1–C3, H1) |
| API-CATALOG | C | Must be fixed; currently a liability if treated as source of truth |
| README order | B | Sensible; overcommitted without MVP tags |
