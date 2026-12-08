# Revision A validation record

Validated on 2026-10-29 with KiCad 9.0.8. No violations were excluded or suppressed in the saved ERC/DRC reports.

Rechecked on 2026-10-30 after a visual concern about disconnected traces: fresh ERC/DRC/parity passed, and all 815 trace segments and 96 vias were audited. See [CONNECTIVITY-REVIEW.md](CONNECTIVITY-REVIEW.md) for the evidence and combined-layer drawing. The delivered copper was unchanged; the routing source's via drill placeholders were corrected for reproducible regeneration.

| Check | Result |
| --- | --- |
| Native schematic parse and ERC | Pass; zero errors/warnings |
| Native PCB parse, zone filling and DRC | Pass; zero errors/warnings |
| PCB connectivity | Pass; zero unconnected items |
| Schematic/PCB parity, including intentional NCs | Pass; zero differences |
| Ideal-switch truth table | Pass; eight enable/selector states, all seven signal channels |
| Server +5 V isolation | Pass in manifest; all three input pin-9 connections are NC |
| BOM coverage | Pass; 55 unique electrical components; mounting holes excluded |
| Native top/bottom copper and schematic render inspection | Completed |
| Gerber X2, PTH/NPTH drill, assembly position and stencil export | Completed |
| Physical prototype, image quality, EDID interoperability, ESD | **Not tested** |

`erc.json`, `drc.json` and `design-checks.json` contain the machine-readable results. `tools/check_design.py` checks ideal static connectivity; it does not model parasitics, voltage margins, make/break transients or monitor detection.

The final routing uses only the outer signal layers. Main signal traces are 0.20 mm; six short HD15 escape segments are 0.16 mm. Ground stubs use 0.25 mm. There are 96 through vias, including ground returns. Reference planes are filled on both internal layers.

For review, sums of all routed RGB copper by selected path are shown below. These include any same-net branches and exclude internal IC length, cable length and via barrel delay; they are conservative copper totals, not extracted propagation delays.

| Input | R / G / B copper total | R / G / B signal vias |
| --- | --- | --- |
| 1 | 169.3 / 162.0 / 155.3 mm | 3 / 2 / 1 |
| 2 | 169.0 / 147.3 / 141.5 mm | 5 / 2 / 1 |
| 3 | 188.6 / 164.7 / 172.3 mm | 3 / 3 / 2 |

These routes are not precision length matched. The nominal PCB delay spread is small relative to a 65 MHz pixel period, but no timing or analog-quality guarantee follows from that estimate. Validate each path at the actual firmware modes and highest required resolution; revise placement/routing if measurement shows ringing, crosstalk or color fringing. The fabricator must confirm the 75-ohm target using its actual stackup.

Independent electrical review checked the switch tree, VGA connector numbering/drills, regulator pinout, low-voltage MOSFET enable drive and default-off assumptions. It led to a stronger enable pulldown, AO3400A gate-drive selection, and explicit SOIC pin-1 markers before the final checks above.
