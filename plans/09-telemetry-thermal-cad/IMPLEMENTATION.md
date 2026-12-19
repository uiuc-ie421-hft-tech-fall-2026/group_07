# Fine Telemetry, Thermal & CAD — Implementation Guide

## Goal

Per-DIMM (or best-available) sensors, SVG FRU diagram with fault highlights, USB thermal camera preview. Android emulator path as research spike only.

## WP1 — Sensor locator enrichment

In `kvm-bmc` normalize step:

- Parse Redfish `PhysicalContext` / `RelatedItem` → `locator`
- IPMI SDR names: regex `DIMM[_ ]?([A-Z]?[0-9]+)` 
- Pass through to `/ws/telemetry`

GUI SensorsPanel joins locator → CAD.

## WP2 — CAD assets

1. Photograph lab motherboard
2. Inkscape: rectangles over DIMM slots, CPUs, PSUs
3. Set `id` or `data-locator` matching inventory
4. Save `web-src/public/cad/<model>.svg`
5. `inventory.model` field selects asset; fallback `generic-atx.svg`

`FruDiagram.ts` implementation notes in Feature 13.06.

## WP3 — Thermal camera

1. Hardware selection spike (Linux V4L2 list)
2. `scripts/thermal_stream.sh` → ffmpeg MJPEG to `/run/kvm/thermal.mjpg` or MediaMTX path
3. `kvm-thermal.service`
4. Caddy serve `/thermal/` authenticated
5. Dashboard secondary preview
6. Snapshot button → `POST /api/thermal/snapshot` saves under audit dir

Built 2026-12-15 against a simulated camera, with changes: a `kvm-thermal-camera` sidecar on loopback relayed by kvm-web (not Caddy serving `/thermal/`), a polled PNG instead of MJPEG, and the routes renamed `/api/thermal-camera/*` because "thermal" already names the fan-tuning routes. See `group_07_project-main/docs/THERMAL-CAMERA.md`. The camera is not chosen yet.

## WP4 — Android IR stretch

Time-box 1–2 days:

- Attempt vendor APK in emulator + usb passthrough on **x86 laptop**
- Write result into `04-android-ir-emulator-stretch.md` footer
- Default path remains WP3

## Test plan

- Fake telemetry with locator → CAD warm color
- MemoryFinding → fault color overrides warm
- Thermal preview visible; auth required

## Order

CAD SVG for one board → wire findings → sensor locators → thermal service → stretch spike
