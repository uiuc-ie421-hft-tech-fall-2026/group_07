# Four-input VGA switcher — Illinois E-shop draft

**Four VGA inputs, one VGA output, six video-switch ICs, and a fully connected two-layer layout with 48 rivets and no wire jumpers. This is an engineering prototype, not a fabrication release.** The separately powered VGA-to-HDMI converter/capture interface remains external. The previous three-input four-layer prototype is preserved in `../vga-switcher/`.

The saved board passes native KiCad ERC, DRC and schematic parity: zero errors and zero unrouted connections. A separate geometric copper audit finds all 60 active nets connected, with no dangling trace endpoints or unattached rivets. Fault-injection tests detect a cut control trace, an orphan trace, and removal of ground rivets. There are 482 trace segments and 48 rivets (22 ground, 26 signal/control), leaving two below the shop's limit. Board thickness and maximum board dimensions are still unknown. The layout uses a provisional 160 × 170 mm outline and a 1.6 mm thickness placeholder; video performance remains unmeasured.

## Review files

| File | Purpose |
| --- | --- |
| `vga4.kicad_pro`, `vga4.kicad_sch`, `vga4.kicad_pcb` | Editable project, schematic and draft layout |
| [preview/vga4-schematic.pdf](preview/vga4-schematic.pdf) | Readable circuit drawing |
| [bom.csv](bom.csv) | Circuit/assembly BOM; harness entries are assemblies, wire-pad entries are PCB features |
| [purchasing/README.md](purchasing/README.md) | Purchasing workbook and CSV, supplier links, price snapshots, spares and unresolved sourcing items |
| [preview/assembly.svg](preview/assembly.svg), [harness-land-map.csv](harness-land-map.csv) | Numbered parts, RV1–RV48, and exact harness-land coordinates |
| [rivet-schedule.csv](rivet-schedule.csv) | Drill, land, net and coordinates for each of the 48 rivets |
| [preview/copper-review.svg](preview/copper-review.svg) | Both trace layers; ground pours hidden to make routing visible |
| `preview/vga4-F_Cu.svg`, `preview/vga4-B_Cu.svg` | Native copper plots including the actual filled ground regions; viewed from top |
| [docs/HARNESS.md](docs/HARNESS.md) | Exact panel socket candidate, wiring, shielding and mounting details |
| `reports/erc.json`, `reports/circuit-checks.json` | Electrical and ideal-switch verification |
| `reports/drc.json`, `reports/shop-checks.json` | Native copper/parity results and explicit shop-constraint check |
| `reports/copper-audit.json`, `reports/audit-negative-controls.json` | Physical copper intersections and deliberately broken-board tests |
| [docs/ASSEMBLY-AND-TEST.md](docs/ASSEMBLY-AND-TEST.md) | Shop handoff, assembly order and prototype bring-up |
| `design.json`, `routing.json`, `tools/` | Reproducible circuit and layout source; generators overwrite generated CAD files |

## Operation

J1–J4 connect to the four server VGA sockets. J5 connects to the output socket. These are numbered solder lands for short panel harnesses, not board-mounted D-sub connectors. NorComp **180-015-203L001** is the checked female HD15 solder-cup candidate; use five and select separate mounting/jackpost hardware for the actual panel. See the manufacturer links in [HARNESS.md](docs/HARNESS.md).

Supply regulated 5 V ±2% at J6.1 and ground at J6.2. The converter is powered separately. Output VGA pin 9 has a 50 mA identification-power design budget; the 0.5 A PTC is not a precise current limiter. Input VGA pin 9 remains isolated on every server. This revision retains the earlier circuit's lack of output pin-9 reverse-current protection; use an actual sink that does not backfeed this supply.

J7 provides GND, selector A, selector B, active-high ENABLE, GND, and unused, on pads 1–6 respectively. Use suitable 3.3 V Pi GPIOs; J7 is not a Pi 40-pin connector. ENABLE low or floating disconnects every source. An actively driven high boot GPIO can enable the board despite its pulldown, so initialize ENABLE low first.

| ENABLE | B | A | Selected input |
| --- | --- | --- | --- |
| 0 | X | X | None |
| 1 | 0 | 0 | 1 |
| 1 | 0 | 1 | 2 |
| 1 | 1 | 0 | 3 |
| 1 | 1 | 1 | 4 |

Disable, wait 1 ms, set both selectors, wait 1 ms, then enable and allow the converter to relock. These delays are control sequencing allowances, not a promise of video lock time. DDC/EDID is forwarded only to the selected server. Select the source before power-on/reset when testing early boot; the board cannot produce VGA before the server's display hardware emits it.

## Fabrication and validation limits

The [shop rules](https://ece.illinois.edu/about/eshop/prototyping-guidelines) require two copper layers at most, no mask/silkscreen, traces and spacing ≥0.30 mm, no chemically plated holes, and at most 50 copper rivets. The draft models each physical rivet as a CAD via; it must actually be installed and soldered on both faces. No component pad relies on hole plating. References and outlines are on the assembly/fabrication drawing layer, not a manufactured silkscreen. Ground pours keep 0.40 mm from other nets for margin above the shop minimum; traces, trace-to-trace gaps and the SOD882 pads remain at 0.30 mm in places.

All 48 rivets use the smallest size: 0.60 mm internal diameter, 0.80 mm external diameter, 0.90 mm drill and 1.40 mm copper lands. Their coordinates and net names are in `reports/shop-checks.json` and the numbered assembly drawing. No component hole requires a rivet. Keepouts prevent rivet lands from overlapping component bodies, with a further 0.15 mm body margin; the actual setting tool still requires a shop assembly check. A clean CAD report alone does not verify material availability or analog video performance.

The 0.30 mm routing minimum is not a 75-ohm impedance specification. Actual shop thickness, dielectric and copper information are needed before final RGB geometry and ground-return review. The tiny SOD882 protection devices have only 0.30 mm pad separation and require particular attention during bare-copper assembly. No manufacturing Gerber/drill release is included at this stage.

External server VGA cables are expected to be approximately 1–2 m. The user requested an ordinary test setup, so extra RF hardware is not assumed. Short internal shielded RGB leads, nearby ground returns and local decoupling remain part of the design. Bench-test direct versus switched capture on all four sources, especially firmware modes such as 720×400 around 70 Hz and the intended upper resolution; no measured bandwidth rating is assigned.

## Reproduction

```text
python tools/make_design.py
python tools/make_schematic.py
python tools/make_board.py
python tools/check_circuit.py --report reports/circuit-checks.json
# With KiCad's Python and CLI:
python3 tools/validate.py
python3 tools/test_copper_audit.py
python3 tools/render_review.py
```

Preserve manual edits before running generators. A changed component placement requires rerouting; the saved route coordinates do not follow footprints automatically. `kicad_route.py export` starts a clean routing base; `--resume` retains saved copper, and `--defer-ground` omits plane assumptions during signal routing. `import` consumes the completed SES; `extract` records manual PCB changes in `routing.json`. The saved route includes manually finished ground/protection connections. Fresh routing is not a deterministic reproduction of that saved route. `validate.py` binds checks to hashes of the PCB, project, schematic and native reports, so stale checks cannot qualify a changed board.
