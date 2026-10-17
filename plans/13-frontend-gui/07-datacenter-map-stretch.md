# GUI — Datacenter / Rack Map (Stretch)

## Vision

Zoomable map: **site → room → row → rack → U-position → machine**. Click a chassis → open that machine’s session (`/` for the local Pi target in lab; `/machines/:id` only if a future aggregator exists). Health coloring aggregates power/BMC/agent state.

**Stretch only** ([SEMESTER-MVP.md](../SEMESTER-MVP.md) S8) — not required for semester MVP.

## Data model (minimal)

```json
{
  "site_id": "lab-eceb",
  "rooms": [{
    "id": "rack-room-1",
    "racks": [{
      "id": "R12",
      "units": 42,
      "slots": [
        {"u": 10, "height_u": 2, "machine_id": "srv-01", "label": "GPU-01"}
      ]
    }]
  }]
}
```

Store on Pi as `/var/lib/kvm/site.json` or sync from NetBox later (`GET /api/site`).

## UI levels

| Level | Viz | Interaction |
|---|---|---|
| Site | Floor plan SVG / schematic | Click room |
| Rack row | Orthographic racks | Click rack |
| Rack elevation | 42U column, chassis blocks | Click machine |
| Machine | Existing dashboard + CAD | — |

## Health derivation

```
red    = power fault || critical SEL || agent needs approval
amber  = degraded sensor || video stall || wwan uplink
green  = on + no critical
gray   = unknown / unreachable
```

## Implementation phases (stretch)

1. **Stub:** one rack SVG, 3 fake machines, click-through to local dashboard
2. **Wire:** `site.json` + real machine ids / power pills
3. **Live:** WS health updates recolor U-slots
4. **Import:** optional NetBox/CSV importer

## Nice-to-haves (later)

- Cable overlay: KVM Pi ↔ host USB/HDMI/BMC drawn as edges
- “Truck roll” mode: highlight only machines needing physical FRU replace (from diagnostics)
- VR/3D: explicitly out of scope

## Acceptance (stretch)

- Demo path: map → rack → machine → KVM session in &lt;3 clicks
- Documented that multi-host needs multiple KVM devices or a future aggregator
