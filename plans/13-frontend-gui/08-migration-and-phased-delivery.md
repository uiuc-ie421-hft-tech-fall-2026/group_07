# GUI — Migration & Phased Delivery

## Constraint

Lab must keep a working KVM UI while the overhaul lands. Do not big-bang rewrite `app.js` in one PR.

## Phases

### P0 — Shell + parity (1–2 weeks)

- Vite scaffold; build to `web/`
- New layout chrome around **ported** video/HID/power/upload/NBD
- Feature flags all false except gpio/media
- Old bookmarks to `:8000` still work

**Exit:** side-by-side checklist signed off vs prototype behaviors.

### P1 — Auth + control rail

- Login gate
- Power/reset/CMOS UI (CMOS disabled until backend ready)
- Audit dock consuming `/api/audit` (empty ok)
- Settings: uplink stub

### P2 — Boot + BMC tabs

- Catalog, boot select
- Sensors, SEL, serial terminal
- CAD SVG for one lab board

### P3 — Agent + thermal

- Triage card, approvals
- Thermal preview
- Diagnostics memory highlight on CAD

### P4 — Stretch viz

- `/site` rack map stub → live health

## Parallelism with backend

| UI phase | Backend must exist |
|---|---|
| P0 | current kvm-web |
| P1 | Feature 4 auth/audit |
| P2 | Features 1–2 (+10 dumps optional) |
| P3 | Features 5, 8, 9, 11 |
| P4 | `/api/site` |

Use MSW or static JSON fixtures in `web-src/mocks/` so frontend can proceed offline.

## Testing

- Manual: HID/video regression script
- Playwright smoke: login → power button → upload list renders (against mock)
- Visual: screenshot machine dashboard at 1280 and 390 widths

## Rollback

Keep `web-legacy/` tarball of last known good static UI; `install.sh --legacy-ui` flag.
