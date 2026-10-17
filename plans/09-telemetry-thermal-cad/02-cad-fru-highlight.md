# UI — Machine CAD / Diagram with FRU Highlight

## Problem

Telling an on-site tech “replace DIMM A2” is better with a **picture of the board** and A2 glowing red.

## Approach

1. Per machine model: static **SVG** (top-down motherboard) with element IDs = locators (`dimm-a2`, `cpu0`, `psu1`)
2. Inventory provides `model` → choose SVG from `/web/cad/<model>.svg`
3. Diagnostics / sensors apply CSS classes: `.fault { fill: #c62828 }` `.warm { fill: ... }`
4. Fallback: labeled table if no CAD asset

No need for real CAD software — hand-authored SVG from board photos is enough for lab machines.

## Acceptance

- Inject MemoryFinding for A2 → SVG region A2 turns red in dashboard
- Works on mobile viewport (zoomable SVG)
