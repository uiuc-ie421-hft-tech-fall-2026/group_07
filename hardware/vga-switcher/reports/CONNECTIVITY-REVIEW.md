# Copper connectivity review — 2026-10-30

Rechecked the delivered revision A PCB after traces appeared to end without a connection. **No dangling trace endpoints, disconnected active nets, or isolated trace/via islands were found.** The actual PCB and fabrication outputs were not changed by this review.

## Results

| Check | Result |
| --- | --- |
| Fresh KiCad 9.0.8 DRC, all track errors and all severities including exclusions | 0 violations |
| Fresh schematic-to-PCB parity | 0 differences |
| Fresh unconnected-item check | 0 unconnected items |
| Fresh schematic ERC, all severities | 0 violations |
| Copper endpoint inspection | All 1,630 endpoints of 815 trace segments have physical contacts |
| Active-net continuity | 46 active nets, each in exactly one connected component |
| Via transitions | All 52 signal/power vias connect top and bottom traces; all 44 ground vias connect outer traces to both inner ground planes |
| Orphan copper | No component consisting only of tracks/vias without pads |
| Temporary rebuild | Tracks, vias and pad geometry match the delivered PCB; fresh plane fill and DRC pass |
| Audit negative controls | Deliberately broken selector net and isolated stub both detected in temporary copies |

The PCB SHA-256 at review was `19f80d4d133a38727c9e33121d1c1197a55546627b38b8e3a34783f0fa879c0f`.

## Why some traces look disconnected

The original top and bottom previews each show only one outer copper layer. A trace can end at a via and continue on the other layer. Short ground traces instead end at vias joining the two internal ground planes, neither of which is visible in those previews. Some connector and unused switch pins are intentionally unconnected; these do not have traces attached.

[The combined review drawing](../preview/connectivity-review.svg) shows both outer copper layers in the same top-down orientation: top copper is red, bottom copper is blue, signal/power vias have white rings, and ground vias have green rings. It is a review drawing derived from the saved PCB geometry, not a manufacturing plot. The internal planes are hidden for clarity.

The right panel highlights `SEL_B`. Its complete physical network includes `R2.2`, `R5.1`, `U3.1`, and `U4.1`, joined by 14 trace segments and three vias. For example, the short top trace from `U4.1` reaches a via at **(92.4599, 79.1877) mm**; bottom copper continues toward the resistor network through a via at **(97.0000, 100.9482) mm**. The third via at **(92.5872, 42.5550) mm** joins the top trace from `U3.1` to the same bottom-layer network.

## Source correction

The delivered PCB contains valid 0.30 mm via drills. However, `routing.json` contained KiCad's negative default-value sentinel in the drill fields. This was a regeneration defect, not an open connection in the delivered board. The route data now records the resolved 0.30 mm drills, the import helper uses `GetDrillValue()`, and the generator rejects nonpositive drill sizes. A temporary rebuild confirmed identical trace/via/pad geometry and a clean DRC after refilling planes. No fabrication re-export was necessary because the delivered PCB did not change.

## Scope and reproduction

`tools/audit_copper.py` reads the PCB rather than the design manifest. It traverses native physical track/pad adjacency, checks both ends of every trace, and treats each filled-plane polygon separately. Sampled annular-copper overlap connects plated pads/vias to those plane polygons. It never creates a connection simply because two objects have the same net name. This supplements KiCad DRC; it is not a second independent CAD geometry kernel. The negative controls verify that actual breaks and isolated stubs cause failure.

Run these with KiCad's Python environment and CLI:

```text
kicad-cli pcb drc --all-track-errors --schematic-parity --severity-all --exit-code-violations --format json -o reports/reverify-drc.json vga3.kicad_pcb
kicad-cli sch erc --severity-all --exit-code-violations --format json -o reports/reverify-erc.json vga3.kicad_sch
python3 tools/audit_copper.py
python3 tools/verify_rebuild.py
python3 tools/render_connectivity.py
```

Machine-readable evidence is in `reverify-drc.json`, `reverify-erc.json`, `copper-audit.json`, `rebuild-drc.json`, and `audit-negative-controls.json`. The rebuild report names a temporary board that is removed after the check.

These results establish CAD connectivity, not measured VGA signal quality. Bench validation of the prototype, EDID behavior, and the intended capture converter remains outstanding as documented in the bring-up procedure.
