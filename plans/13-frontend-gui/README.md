# Feature 13 — Frontend / GUI Overhaul

**Science hook:** Clear source and uncertainty labels help avoid wrong-target and wrong-part decisions; see the [datacenter science primer](../../group_05_project-main/docs/datacenter-science.md).

**Why this exists as its own plan:** Features 1–12 add boot catalogs, BMC sensors, CAD FRU views, thermal streams, audit history, agent triage, fan policy, uplink status, and more. The Fall 2025 UI (`web/index.html` + monolithic `app.js`) is a **video player with a settings drawer**. That cannot absorb the new surface area without a deliberate GUI architecture.

This folder is the **implementation guide for all operator-facing visuals**. Backend features must expose stable APIs; this feature owns layout, state, design system, and visualizations.

**Contracts:** [API-CATALOG.md](../API-CATALOG.md) · [ARCHITECTURE.md](../ARCHITECTURE.md) · [SEMESTER-MVP.md](../SEMESTER-MVP.md) — API map in this folder must not diverge.

## Relationship to Feature 4

| Doc | Role |
|---|---|
| [04 …/03-web-dashboard.md](../04-connectivity-security-interface/03-web-dashboard.md) | Early sketch of per-machine dashboard |
| **This folder** | Full IA, design system, components, routing, viz, migration |

Treat Feature 4’s dashboard doc as superseded by this guide for UI work; keep 04 focused on TLS/auth/uplink.

## Sub-plans

| Doc | Scope |
|---|---|
| [01-information-architecture.md](01-information-architecture.md) | Routes, layouts, operator jobs, navigation |
| [02-design-system.md](02-design-system.md) | Tokens, typography, density, motion, a11y |
| [03-tech-stack-and-repo-layout.md](03-tech-stack-and-repo-layout.md) | Vite/vanilla vs light framework; file tree; build |
| [04-component-and-api-map.md](04-component-and-api-map.md) | Every panel ↔ API/WS contract |
| [05-kvm-session-ux.md](05-kvm-session-ux.md) | Video, HID capture, focus, shortcuts |
| [06-visualizations.md](06-visualizations.md) | Sensor charts, CAD FRU, thermal overlay |
| [07-datacenter-map-stretch.md](07-datacenter-map-stretch.md) | Multi-rack / DC map stretch goals |
| [08-migration-and-phased-delivery.md](08-migration-and-phased-delivery.md) | How to ship without breaking the lab prototype |

## Non-goals (v1)

- Full DCIM replacement (ServiceNow/NetBox parity)
- Multi-tenant SaaS theming
- Native mobile apps (responsive web only)

## Success criteria

- [ ] Operator can complete recovery without opening the old settings-only drawer for primary actions
- [ ] Feature panels appear/hide based on backend capability flags
- [ ] Auth session required for all mutating UI
- [ ] CAD highlight + audit + agent triage visible in one machine view
- [ ] Stretch: at least a stub “site map” route with one rack of placeholder machines
