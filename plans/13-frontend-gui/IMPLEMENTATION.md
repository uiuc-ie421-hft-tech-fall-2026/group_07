# Frontend / GUI — Implementation Guide

## Goal

Replace the settings-drawer UI with a capability-driven machine dashboard and visualization system. Own all operator UX; consume APIs from Features 1–12.

## Stack decision (locked for planning)

- **Vite + TypeScript**
- Source: `web-src/` → build to `web/`
- Optional Preact if components get heavy; start vanilla/DOM modules
- xterm.js for serial; uPlot or SVG for sparklines

## Milestone checklist

### M0 — Scaffold (parity with prototype)

- [ ] `package.json`, `vite.config.ts`, proxy `/api`, **`/control`**, `/whep`
- [ ] `tokens.css` + layout shell
- [ ] Port WHEP + HID on **`/control`** + empty-body power + `/api/files`/`upload`/`mount_file`/`delete` + NBD
- [ ] `GET /api/capabilities` mock
- [ ] Single-machine `/` route only (no fleet IA in MVP)

### M1 — Auth chrome

- [ ] Login page; cookie client
- [ ] Topbar user + logout; 401 → login
- [ ] Wire `/api/auth/confirm` helper for later CMOS

### M2 — Control / Boot / Media tabs

- [ ] Power JSON actions + reset + CMOS (confirm_token)
- [ ] Boot: `/api/boot-images`, `PATCH /api/netboot`, `/api/boot/select`
- [ ] Media: keep prototype `/api/files*` paths (not boot-images)

### M3 — BMC / CAD / Audit

- [ ] Sensors + SEL
- [ ] Serial terminal
- [ ] One CAD SVG wired to findings
- [ ] Audit dock

### M4 — Agent / Thermal

- [ ] TriageCard + approval modal
- [ ] Thermal preview
- [ ] Stream-stall → BMC CTA

### M5 — Stretch site map

- [ ] `/site` stub rack
- [ ] Click through to machine

## File ownership

| Area | Owner modules |
|---|---|
| HID/video | `features/video/*`, `ws/hid.ts` |
| API types | `api/types.ts` shared with backend OpenAPI if generated |
| CAD | `features/cad/*`, `public/cad/` |
| Agent | `features/agent/*` |

## Contract testing

Maintain `web-src/mocks/*.json` matching IMPLEMENTATION API tables. CI optional: `npm run typecheck`.

## Coordination rules

1. Backend merges API before UI uses it **or** UI behind mock flag `VITE_USE_MOCKS=1`
2. No feature ships UI-only without audit for mutations
3. Capability flag false → tab unmounted (not just hidden empty)

## Detailed subdocs

Follow `01`–`08` in this folder for IA, design, components, viz, migration.

## Definition of done (MVP GUI)

Operator on WG laptop: login → see video → power cycle → select Alpine boot → view sensors → see audit line → (if agent) approve/deny a gated action. Mobile: usable bottom sheet. Old drawer not required for those paths.
