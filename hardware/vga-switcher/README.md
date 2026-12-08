# VGA 3-in / 1-out switcher — revision A

**A fully routed prototype PCB and BOM for selecting one of three servers into a separately powered VGA-to-HDMI converter and Raspberry Pi capture interface.** This is a video selector, not a VGA digitizer or a USB keyboard/mouse switch.

The 3-input version is the first build: four video-switch ICs, four vertical HD15 female connectors, and a 150 × 132 mm four-layer PCB. The 5/8-input versions are costed architectures in [BOM-SOURCES.md](docs/BOM-SOURCES.md), not completed PCB variants.

The next revision targets **four inputs and the Illinois E-shop's two-layer/rivet process**. See [the accepted four-input direction](docs/FOUR-INPUT-ESHOP.md). The existing revision A files below retain their original four-layer manufacturing requirements.

## Files to use

| File | Purpose |
| --- | --- |
| `vga3.kicad_pro`, `vga3.kicad_sch`, `vga3.kicad_pcb` | Editable KiCad 9 project, schematic and routed board |
| [bom.csv](bom.csv) | Exact PCB component quantities, reference designators and manufacturer part numbers |
| [preview/schematic.pdf](preview/schematic.pdf) | Schematic review drawing |
| [preview/pcb-top.svg](preview/pcb-top.svg), [preview/pcb-bottom.svg](preview/pcb-bottom.svg) | Native KiCad copper/silkscreen plots; bottom plot is viewed through the board, not mirrored |
| [preview/connectivity-review.svg](preview/connectivity-review.svg) | Both outer copper layers together, with an example signal highlighted across its vias |
| [reports/CONNECTIVITY-REVIEW.md](reports/CONNECTIVITY-REVIEW.md) | Trace-by-trace recheck, via/plane audit, and reproducible verification |
| `fabrication/` | Gerber X2 copper, masks, top silk, outline, and separate plated/unplated drills |
| [FABRICATION.md](docs/FABRICATION.md) | Stackup, manufacturing constraints and prototype release conditions |
| [ELECTRICAL.md](docs/ELECTRICAL.md) | Circuit rationale, signal levels, attenuation and limitations |
| [BRING-UP.md](docs/BRING-UP.md) | Bench acceptance procedure |
| `reports/erc.json`, `reports/drc.json` | Native KiCad electrical, layout, connectivity and schematic-parity results |
| `placement.csv`, `assembly-position.csv` | Human placement coordinates and native KiCad assembly position export; verify assembler rotation convention |

The final native checks report **0 ERC violations, 0 DRC violations, 0 unconnected items and 0 schematic-parity issues**. No hardware has been assembled or bench-tested. Do not interpret these CAD checks as measured bandwidth, EMC compliance or converter compatibility.

## Hookup

```
Server 1 VGA ── J1 ┐
Server 2 VGA ── J2 ├─ VGA selector ─ J4 ─ powered VGA→HDMI ─ capture ─ Pi
Server 3 VGA ── J3 ┘       │
                    J5: regulated 5 V ±2%
                    J6: three 3.3 V GPIOs + ground from Pi
```

J5 pin 1 is +5 V and pin 2 is ground. Its connector is JST XH, not USB. Power the converter separately; J4 pin 9 has a 50 mA identification-power design budget. Never join server +5 V pins: J1/J2/J3 pin 9 are intentionally unconnected.

J6 is a JST XH control header, **not** a direct Pi 40-pin header:

| J6 pin | Function |
| --- | --- |
| 1 | Ground |
| 2 | SEL_A |
| 3 | SEL_B |
| 4 | ENABLE, active high |
| 5 | Ground |
| 6 | Unconnected |

Choose three available Pi GPIOs that default low, checking them against the project's power/reset GPIO allocation. No GPIO numbering is hard-coded here. ENABLE low disconnects all paths; ENABLE high with `(SEL_B, SEL_A)` equal to `(0,0)`, `(0,1)`, or `(1,0)` selects input 1, 2, or 3 respectively. `(1,1)` also selects input 3.

On every selection: set ENABLE low, wait 1 ms, set selectors, wait 1 ms, then set ENABLE high. Allow the converter to relock. The pulldown handles a floating controller or weak boot pull-up; an actively driven high GPIO still enables the board. Initialize ENABLE low first.

## Early-boot use

Power the Pi, board, converter and capture path first. Select the intended server **before** powering/resetting it, and keep it selected through the boot event. This revision forwards EDID/DDC only to the selected server; it does not emulate a permanently attached monitor on every port. Some servers will not enable VGA after boot if they were unselected at startup.

Test the converter directly with the server first, especially 720×400 at about 70 Hz and other firmware modes. The target bring-up range is legacy VGA through 1024×768 at 60 Hz; this is an acceptance target, not a measured board rating. Higher resolutions require additional signal-integrity testing.

The switch can capture physical VGA before a BMC's remote KVM service becomes available, but cannot generate video before the server's display hardware emits it. On some servers the BMC owns that display hardware. USB HID/media selection and per-server power/reset control remain separate work.

## Rebuild and modify

The checked-in KiCad files are ready to edit. `design.json` records components and placements; `routing.json` records the final, corrected copper. The generators are optional and **overwrite generated CAD files**: preserve manual edits before using them.

```
python tools/make_design.py
python tools/make_schematic.py
python tools/make_board.py
# Run with the Python installation that provides KiCad's pcbnew:
python3 tools/kicad_finish.py fill
kicad-cli sch erc --exit-code-violations --format json -o reports/erc.json vga3.kicad_sch
kicad-cli pcb drc --schematic-parity --exit-code-violations --format json -o reports/drc.json vga3.kicad_pcb
```

Changing a component position or pad shape requires updating routing; the old routing coordinates do not follow manifest changes automatically. For a new autoroute, `make_board.py --routing-base` produces a separate copy, and `kicad_finish.py export` exports its DSN. Use a standard Freerouting JVM release, then import its SES with `kicad_finish.py import`. This route requires manual review and fresh DRC; the final checked-in routing includes subsequent width and stub corrections. No external router or runtime binaries are stored in Git.
