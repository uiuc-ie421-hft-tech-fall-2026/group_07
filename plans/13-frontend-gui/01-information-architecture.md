# GUI — Information Architecture

## Operator jobs (design around these)

1. **See the machine** — Is it on? What’s on screen? Are fans screaming?
2. **Take control** — HID into firmware/OS; power/reset
3. **Change boot path** — Catalog image, USB media, netboot mode
4. **Diagnose** — Sensors, SEL, memory finding, thermal camera, inventory
5. **Supervise agent** — Triage card, approve destructive steps, takeover
6. **Prove what happened** — Audit / support bundle
7. **(Stretch) Find the machine** — Which rack/U is this in a DC map?

## Route map

**MVP is single-machine.** Fleet routes are stretch only ([SEMESTER-MVP.md](../SEMESTER-MVP.md) S8).

| Route | Purpose | Phase |
|---|---|---|
| `/login` | Auth | MVP |
| `/` | **Primary session dashboard** (local machine) | MVP |
| `/console` | Focus mode: video+HID only | Stretch |
| `/inventory` | Full SMBIOS / dump viewer | Stretch / when BMC |
| `/diagnostics` | Memory findings | Stretch S3 |
| `/agent` | Agent session detail | MVP (panel on `/` is enough; route optional) |
| `/settings` | Uplink, USB profile | MVP |
| `/audit` | Audit search | MVP dock; full page optional |
| `/machines`, `/machines/:id`, `/site` | Fleet / rack map | **Stretch only** — no backend aggregator in MVP |

## Machine dashboard layout (desktop ≥1200px)

```
┌─ topbar: brand · machine title · power pill · uplink · user ─────────┐
├─ left (flex ~62%) ──────────────────┬─ right rail (~38%) ────────────┤
│  ┌ video stage (WHEP)             │  Tabs: Control | Boot | BMC |   │
│  │  HID overlay                   │         Media | Agent            │
│  │  stream-stall banner           │  Tab body (scrollable)           │
│  └ bottom: capture hint · FPS      │                                  │
│  ┌ secondary: thermal (collapsible)│                                  │
├────────────────────────────────────┴─────────────────────────────────┤
│  bottom dock: triage strip · last audit events · “approve?” toast    │
└──────────────────────────────────────────────────────────────────────┘
```

### Mobile / tablet (&lt;900px)

- Video full-width on top
- Rail becomes swipeable bottom sheet with same tabs
- Power/reset sticky in sheet header
- CAD and charts full-width stacked

## Navigation rules

- **Primary actions never live only inside a hamburger.** Power, boot-next, agent approve stay visible within 1 click from the video.
- Capability flags from `GET /api/capabilities` hide tabs (no BMC → no BMC tab).
- Destructive actions use modal confirm + type-to-confirm for CMOS/wipe.

## Machine list (when &gt;1 target later)

Columns: name, power, health (derived), agent state, last audit, uplink path. Click → dashboard. Stretch site map links here by location.
