# Four-input VGA switcher — compact, no external ESD protection

This alternate version removes D1–D35 completely, including their solder lands and footprint keepouts. The protected design remains in `../vga-switcher-4in-eshop/`. All four inputs, seven switched signals per input, enable control, power supply and panel-harness pin assignments are retained.

The outline is **135 × 145 mm**, down from 160 × 170 mm: **28.0% less board area**. Component pads and rivet lands retain their original physical sizes; the savings come from tighter placement and revised routing after removing the clamps. There are no wire jumpers. Panel-mounted VGA sockets still attach with short harnesses.

**Engineering prototype, not a fabrication release.** Shop thickness/material and maximum board dimensions are unconfirmed; 1.6 mm is a placeholder. VGA bandwidth, return-path quality and EDID behavior require physical testing. This version has no external connector ESD clamps and does not claim an ESD or hot-plug rating.

The saved board passes native KiCad ERC, DRC and schematic parity with **zero violations and zero unconnected items**. The physical copper audit finds all **60 active nets connected**, with no dangling traces, orphan copper or unattached rivets. There are **422 trace segments and 49 rivets** (25 ground, 24 signal/control). Fault-injection checks detect a cut trace, an orphan trace and removed ground rivets.

## Files

- `vga4.kicad_pro`, `vga4.kicad_sch`, `vga4.kicad_pcb`: editable KiCad project.
- `preview/assembly.svg`: numbered parts, harness lands and rivets; use this because the shop cannot print silkscreen.
- `preview/copper-review.svg`: both trace layers, viewed from above, with ground pours hidden for readability.
- `preview/vga4-F_Cu.svg`, `preview/vga4-B_Cu.svg`: native copper plots including filled ground regions.
- `bom.csv`: variant-specific engineering BOM; D1–D35 are absent, not DNP entries.
- `harness-land-map.csv`, `rivet-schedule.csv`: exact coordinates for this smaller board. Do not use the protected board's coordinates.
- `docs/HARNESS.md`, `docs/ASSEMBLY-AND-TEST.md`: wiring and assembly instructions.
- `reports/`: native electrical/PCB checks, shop-rule checks, physical copper audit and fault-injection results. `validation-run.json` binds the native results to hashes of the saved files.

## Parts carried forward from the sourcing discussion

- Q1: **DMN2056U-7**, Mouser **621-DMN2056U-7**. Same SOT-23 G1/S2/D3 footprint; on-resistance specified at 2.5 V gate drive. [Manufacturer datasheet](https://www.diodes.com/datasheet/download/DMN2056U.pdf).
- C9: **CC0805KRX5R7BB106**, Yageo 10 µF, 16 V, X5R, 0805; DigiKey **311-3502-1-ND**. Same nominal capacitance and footprint as the original. [Product listing](https://www.digikey.com/en/products/detail/yageo/CC0805KRX5R7BB106/7164386).
- Five panel sockets: **L77HDE15S**, Mouser **523-L77HDE15S**; see `docs/HARNESS.md`.

These substitutions are reflected in this variant's source and BOM. All other fitted components retain the protected design's specification. Stock and prices have not been refreshed for this layout revision; use the current supplier listings before ordering.

## Operation

J1–J4 are inputs and J5 is the output to the external VGA converter/capture device. Supply regulated 5 V at J6.1, GND at J6.2. The converter is powered separately. Input pin 9 stays isolated; output pin 9 is fused local 5 V with a 50 mA design budget, without reverse-current protection.

J7 pads 1–6 are GND, selector A, selector B, active-high ENABLE, GND, unused. Use 3.3 V GPIOs. ENABLE low or floating disables the switches; initialize it low before changing selectors.

| ENABLE | B | A | Input |
| --- | --- | --- | --- |
| 0 | X | X | None |
| 1 | 0 | 0 | 1 |
| 1 | 0 | 1 | 2 |
| 1 | 1 | 0 | 3 |
| 1 | 1 | 1 | 4 |

Disable, wait 1 ms, set selectors, wait 1 ms, then enable and allow the capture chain to relock. Select a server before power-on/reset for early EDID requests. This board cannot produce video before the server's display hardware emits VGA.

## Fabrication constraints

Two copper layers; trace width and clearance at least 0.30 mm; ground-pour clearance 0.40 mm; no manufactured solder mask or silkscreen; no plated component holes. Each modeled via is a copper rivet with 0.90 mm drill and 1.40 mm lands, using the shop's 0.60 mm-ID / 0.80 mm-OD size. All installed rivets must be soldered on both faces. Select rivet length after thickness is confirmed. Four mounting holes are 3.20 mm NPTH. Native copper checks do not establish access for the actual rivet-setting tool.

## Rebuild

```text
python tools/make_design.py
python tools/make_schematic.py
python tools/make_board.py
# Using KiCad's Python and kicad-cli:
python3 tools/validate.py
python3 tools/test_copper_audit.py
python3 tools/render_review.py
```

`routing.json` contains the saved route and is required for reproduction. Footprint placement changes require rerouting. Do not run `kicad_route.py export` merely to rebuild: it starts a new routing trial. Generators overwrite generated CAD files; preserve manual edits first. No manufacturing Gerber/drill release is included.
