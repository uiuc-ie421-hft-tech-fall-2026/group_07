# Interface — Per-Machine Dashboard Redesign

> **Superseded for UI work by [Feature 13 — Frontend / GUI](../13-frontend-gui/).**  
> This file remains as the original proposal-facing sketch. Implement visuals, IA, design system, CAD, and datacenter map under Feature 13. Feature 4 owns TLS/auth/uplink backends the GUI consumes.

## Problem

Current UI (`web/index.html`, `app.js`, `styles.css`) is a fullscreen video player with a sliding panel for input settings, ISO upload, and NBD. With Features 1–12, a full GUI overhaul is required: live video, power/BMC, boot catalog, sensors, CAD, thermal, audit, agent triage, uplink status.

## Pointers

| Need | Doc |
|---|---|
| IA / routes / layout | [13/01-information-architecture.md](../13-frontend-gui/01-information-architecture.md) |
| Design system | [13/02-design-system.md](../13-frontend-gui/02-design-system.md) |
| Stack / repo layout | [13/03-tech-stack-and-repo-layout.md](../13-frontend-gui/03-tech-stack-and-repo-layout.md) |
| Component ↔ API map | [13/04-component-and-api-map.md](../13-frontend-gui/04-component-and-api-map.md) |
| CAD / charts / thermal | [13/06-visualizations.md](../13-frontend-gui/06-visualizations.md) |
| Datacenter map stretch | [13/07-datacenter-map-stretch.md](../13-frontend-gui/07-datacenter-map-stretch.md) |
| Migration off `app.js` | [13/08-migration-and-phased-delivery.md](../13-frontend-gui/08-migration-and-phased-delivery.md) |
| Build checklist | [13/IMPLEMENTATION.md](../13-frontend-gui/IMPLEMENTATION.md) |
