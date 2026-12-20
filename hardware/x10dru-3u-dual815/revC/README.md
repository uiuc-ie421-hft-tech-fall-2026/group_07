# X10DRU-XLL 3U chassis — Revision C.5

**Rev C.5 (2026-12-16), Intel NVMe card in the low-profile slot:** the user's Intel SSD 750 1.2 TB add-in card (SSDPEDMW012T4: PCIe 3.0 x4, half height, half length, 22 W active write; found live at 82:00.0, a CPU2 root port, as Supermicro routes the LP slot) goes in the x8 slot of the RSC-R1UW-E8R riser. On this 1U riser the card lies flat, with its low-profile bracket in the LP window above COM/VGA. The HBA has its own slot, so this one is free. The card is modelled from Intel's published envelope, and the riser from a HOLD envelope (M09). The old LP clamp `P06b` becomes **`P09_LP_clamp_duct`**: the same clamp bar on the same two holes and screws (J19), with a **hood** printed onto it, in **PA612-CF** in both builds. The hood is a roof 1 mm over the card from its front end to the panel and a wall beside its top edge. Near the panel the roof rises into a chimney over the two vent rows above the window. The air the hood takes in at the card's front end has to pass the heatsink and leave through the card's own vented bracket and those vents. That is about twice the air speed the open PCIe zone gets (thermal review T7). It is still short of the 300 LFM Intel gives for the same card as the DC P3700 (the SSD 750 spec gives no figure): an estimated 110 LFM with the NF-A12x25 fans and 200 LFM with the NF-F12 (`reports/checks.json` → `nvme_airflow`, ±40 %). BUILD.md §7 logs the card's temperature under sustained writes, and §5 step 10 installs it. No screws, taps or hardware items are added. 16 new checks cover the bracket against the window and clamp, the card's clearance to the coolers, FH cards and clamps, board and ports, DIMMs, PSUs and the lid, the hood's clearances, the air ahead of its mouth, and its exit-to-inlet area. See `drawings/revC_nvme_duct.png` and `revC_nvme_card.png`.

**Rev C.4 (2026-12-09), two build options:** `python build_all.py` builds the **metal** chassis as before, into this folder. `python build_all.py --variant printed` builds a **printed** option into `variants/printed/`, which prints everything that is easier to print than to cut, fold and drill. The whole PSU bay (S13 + S18 + S14 + four skids) becomes **one PA612-CF print** that drops onto the floor pegs and takes two screws. The control bracket becomes a print with its holes made and the LEDs pressed in, so nothing is drilled through the band and the six LED clips are gone. Both options pass every check, the interference check, the connection check and the full assembly simulation; see *Build options* below and `variants/printed/README.md`.

**Rev C.3 (2026-12-09), glass-filled PETG where it helps:** the three PCIe card clamps are **printed** (PETG-GF, with a captive nyloc) instead of folded S16 strips. Their holes now come from the rear-panel holes, which fixes the low-profile clamp: its strip holes were 25 mm apart against the panel's 23.5, so both screws could not go in. Every printed part's material and heat margin is checked; see *Materials* below. **Easier to assemble:** the standoffs go on the bare floor and the fan wall goes in before the dividers, so the chassis is tipped once (while light) instead of three times. Every M3 × 6 button screw is now M3 × 5, leaving one button length on sheet joints and 15 hardware items instead of 16. The build also checks that every made part is one piece and touches the rest of the chassis (`connect_check.py`). It draws every waterjet flat and printed part to scale, in `drawings/revC_cut_parts.png` and `drawings/revC_printed_parts.png`.

**Rev C.2 (2026-12-09), easier to make:** the PSU skids are **printed** (4 PETG strips with locating pegs, no screws) instead of 16 stacked waterjet strips with 8 screws and 8 nuts. The rack-ear screws into the rail are **M4** instead of M5, so only **two taps** (M3, M4) are needed. Screw types dropped from 20 to **16** and screws from 163 to **155**. Aluminium angle is now the recommendation. `build_all.py` now checks fabrication effort too (tap sizes, tapped holes, hardware types, screw count, stacked sheet parts, printed parts on the bed) and writes every operation, by tool, to `reports/fabrication_ops.csv`; see *Fabrication effort* below.

**Rev C.1 (2026-11-14):** cut on the user's **OMAX 2652 waterjet**; **no brake**, so every panel bend is a waterjet-perforated fold line. The floor is **flat** (no hats), the bay and fan wall go together by **tab-and-slot with no screws**, and every mating hole is cut instead of drilled: **161 screws in total** (Rev C needed about 490). Build plan and review: `BUILD_PLAN.md`; the 2026-11-17 design review and what was changed for it: `REVIEW_2026-11-17.md`.

Rev C is one integrated design. It replaces the Rev B full-chassis scene, drive bay C2 and rear panel R1, which had been separate component iterations. Everything comes from one parameter file (`params.py`) and one generator (`build_all.py`). It produces real B-rep solids, STEP/STL files, DXF/SVG flat patterns with bend lines, angle cut lists, a BOM, renders and a checks report.

![Assembly](drawings/revC_assembly.png)

**Status: prototype CAD, `fabrication_release = false`.** The geometry is complete and self-consistent. Proprietary interfaces are still marked HOLD until measured. Those are the motherboard hole map, the backplane mating depth, the riser and PSU latch details and the exact rear port positions (see `measurements.csv`). Follow the [fit-test order](fit-test/FIT_TEST.md#order-of-work-cheapest-and-riskiest-first) for the board and tray measurements, then the two gauge-specific coupon cuts and the mating test. The printed test-fit kit (`fit-test/print/PT01..PT06`, FIT_TEST.md §7, every part ≤ 250 mm for a 256 mm bed) checks the drive/backplane mating, the PSU bay, the rear ports, the control-panel parts, a full drive-bay lane with your Supermicro tray, and the motherboard outline and mounting holes against the real hardware, for about 485 g of PLA. **For the board, print PT06 first:** it carries the real board at standoff height with a target pad under each estimated mounting hole and tick scales under the cut-out edges.

## What changed from the earlier work

| Area | Rev B / C2 / R1 (Astra) | Rev C |
|---|---|---|
| Integration | Three separate modules, two coordinate systems, rear module not in the chassis | One model and one generator; front-view coordinates; R1 rear converted in |
| Drive bay | 4 × 2, 53 mm row pitch, 42 mm sled fronts, eight printed cage cassettes, flat-bar crossbars, 3 mm tubes, M2 tie rods | **4 × 3 (12 bays)** at the 815TQ lane pitch (107.95), **32 mm row pitch**, built for the **Supermicro OEM 3.5" trays** (red push-button release; decided 2026-12-08). OEM-style 1/64 sheet dividers with lanced ledge tabs and no shelves. The four PSU skids are printed in PETG |
| Stock | Used 19 × 3.2 flat bar, tubes, rods and 1.5 mm clamp strip, none of which are available | Only 3/4 × 3/4 × 1/8 angle and **1/32 steel plus 1/64 steel for the dividers** (OEM shells are about 1 mm). Corner joints can use cut angle clips or bought 3/4 in corner braces |
| Sheet use | Flat waterjet panels, mostly doubled; floor needed a rack shelf | **Formed** sheet like OEM pressings, no doubled panels: 68 folds on **perforated fold lines** (no brake) plus 48 lanced tabs. **Flat 1/32 floor**, OEM-style; the board stands on M3 × 8 standoffs, the PSUs on printed skids (Rev C.2) |
| Fastening | Rivets only, some joints unreachable | **Screws (chosen)**, 155 in total. Dividers, roof, fan wall and PSU divider are **tab-and-slot with no fasteners**. Mating holes are all waterjet-cut: the flange side is a 3.4 × 4.2 slot that absorbs fold tolerance, the other side is round and sets the position. See `fastening_schedule.csv` |
| Front panel | Missing | OEM-position cluster at upper right: PWR, RST, UID buttons, 6 status LEDs, 2 × USB (JF1 + USB3/4 header) |
| Width | 445 (ears made it 451, wider than the 450 rack opening) | **443**, so it measures 449.35 across the ear legs (ear screws countersunk flush). OEM SC836 is 437 |
| Height | 132 | **131.35**, so the body plus 1 mm screw heads above and below is exactly 3U (133.35) |
| Lid | Roof bridges placed by guess | Three angle stiffeners screwed **to the lid**, clear of the coolers; they lift out with the lid |
| PSU bay | Guide angles only | Sheet cage (top plus left wall), a divider (S13) and a right-hand guide wall (S18), both tab-locked through the cage top (no fasteners inside the PSU slots) |
| Validation | Arithmetic only, no solid render | **Assembly verified on the solids** (see below): 0 part interferences, 181 fastener clearances, **the whole build sequence simulated from the bare floor** (35 steps), 60/60 arithmetic checks (28 marked *provisional* until their HOLD measurement is in; `python test_build_all.py` injects 15 design mistakes and checks each one is caught), **0 waterjet design-rule findings** |

Kept from Astra's work: the CSE-119UTS / LL1 rear aperture set (R1 reconstruction and uncertainties), NH-D9DX i4 3U coolers, 3 × NF-A12x25, adjustable backplane mounting, and the 815TQ scaled dimensions. The printed sled (cam handle, grille, fibre light paths) was replaced on 2026-12-08 by the real Supermicro tray, which has all of that built in.

## Layout

| | |
|---|---|
| Body | 443 W × 701 D × 131.35 H (133.35 = 3U over the screw heads); ears 481.1 overall |
| Bay | 4 lanes × 3 rows of 3.5" drives on **three** BPN-SAS-815TQ boards. The third board must be bought |
| Drive tray | Supermicro OEM 3.5" hot-swap tray (MCP-220-00075-0B family): 107.1 W over the rails, 28 H front, about 180 L (replica values, HOLD until measured: M14, M19, M20) |
| Front band | 24 mm perforated intake strip above the bay; control cluster at the right end |
| Fans | 3 × NF-A12x25 on a flanged bulkhead at y = 224.35, pulling air through the bay |
| Board | X10DRU-XLL (431.8 × 426.72) on M3 × 8 F-F standoffs on the flat floor (cooler-to-lid 1.8 mm) |
| Rear | PSUs rear-right (seen from the front), I/O centre, FH risers rear-left, exhaust slots above |
| Cards | Two FH slots on the RSC-R1UW-2E16; the Intel NVMe card on the RSC-R1UW-E8R low-profile slot under the P09 hood (Rev C.5) |

![Front](drawings/revC_front.png)

## Materials: what is printed and why

Seven chassis parts are printed. The four **PSU skids** (PETG, Rev C.2) sit under the PSU cases, carry about 0.005 MPa and see PSU-case temperature, below PETG's ~68 °C heat-deflection temperature. The two full-height **PCIe card clamps** (Rev C.3) are **PETG-GF** (glass-filled), because a screw clamps them and glass fill cuts the creep that would loosen the cards; plain PETG is the accepted fallback. The **LP clamp-duct** P09 (Rev C.5) is **PA612-CF**: its hood sits in the NVMe card's exhaust, about 70 °C at full load, above what PETG or PETG-GF take. GF-PETG is not used for structure: at about 1/15 the stiffness of aluminium, and creeping at 50–60 °C, it can't replace the rails, posts, stiffeners or clip angles, and it can't carry the chassis bond. Printing it needs a hardened nozzle (BUILD.md). The drive trays are the user's **Supermicro OEM trays**, and everything else is metal: frame, floor, bay dividers, backplane support, PSU bay, fan wall and anything downstream of the CPU coolers (they exhaust at 50–60 °C under load). The printed parts are the **test-fit kit** in `fit-test/print/` (PLA+, it never goes in the chassis) and the bending tools in BUILD.md.

Later candidates for printing, upstream of the fans only and after a thermal log: blanking trays, the front intake band, cable clips and a fan-to-cooler duct. Do not print anything in the CPU-cooler exhaust or near the card risers; the skids are the one exception in the PSU bay because they are under the PSU case, not in its airflow.

## Drive trays (Supermicro OEM)

![Tray in lane 0](drawings/revC_tray.png)

- The bay takes the **user's Supermicro 3.5" hot-swap trays** (black, red push-button release, MCP-220-00075-0B family). The model is an envelope (`sled.py`): front block, two side rails and the latch hook. Its numbers come from a printable replica and are **HOLD until one real tray is measured** (M14, M19, M20; FIT_TEST.md §1). The tray's own light pipes carry the 815TQ activity/fault LEDs to the front, as in a Supermicro chassis.
- **1/64 dividers.** Trays are 107.1 wide over the rails at the 107.95 lane pitch, so only 0.85 mm is left between neighbours. 1/64 dividers (0.40) leave **0.23 mm per side**, which is OEM-like. Divider positions stack to about ±0.23 (slot snug + cut tolerance). The check combines the two cut tolerances RSS; plain worst case is −0.007 mm, which the thin dividers absorb by flexing between their tabs. T01–T04 and PT05 check it on the real tray.
- Row 0 slides on the floor; rows 1–2 ride their **rails** on **lanced ledge tabs** in the dividers (2.5 mm reach, under the 2.5/3.0 mm rails and clear of the drive). Each lance is drawn so the bent tab's top face lands on the row height, for an assumed inside radius `LANCE_R` = t that the fit test measures. The tray front (28 mm) clears the next row's tabs by 3.6 mm.
- **Latch hook window:** one window per row in the divider on the hook side of each lane (`TRAY_HOOK`, left by design), behind the tray front block. Its front edge is the catch the hook pulls against when the handle closes, so its position sets where the drive lands on the backplane connector (PT05's drive-rear scale reads it).
- **Depth follows the tray.** The drive front sits 26.25 behind the tray front (it was 10 with the printed sled), so the backplanes moved back 16.25 mm to y = 181.75. The fan wall followed (y = 224.35), and the body is now **701 mm** deep (`D` is derived from the front-to-rear stack; OEM CSE-119UTS for this board is 704.85). The coolers and lid stiffeners move with the board.

## Frame and sheet metal

![Bay section](drawings/revC_bay_detail.png)

- **Floor (flat, Rev C.1):** one 1/32 sheet with two 12 mm perforated side flanges screwed to the skins (8 a side). The board stands on 15 M3 × 8 F-F standoffs (M3 wafer heads ≤ 1 mm under the floor; the floor holes are cut from `params.MB_HOLES` once M02 is measured, and until then come from a paper template). The PSUs ride on 4 printed PETG skids (one per PSU side), each held by two pegs in the floor holes, no screws. Row-0 trays slide on the floor itself. Estimated sag in the board zone is about 1.3 mm under 40 N (floor and board counted as separate plates; about 45 µε in the PCB). That is softer than the old hat deck (0.2 mm) but harmless; it was accepted to drop 56 bends and 252 screws.
- **Bay box:** 5 flat dividers (S09–S11). Their bottom tabs pass through the floor and fold flat under it (0.8 mm, inside the 1 mm under-floor allowance); their top tabs pass through the roof (S08) and fold flat. The front top tab sits just behind the band's bottom flange, and the band is screwed to the roof beside every divider (J07), so **the bay hangs from the band**, a channel spanning the top rails (about 0.07 mm under all 12 drives). The rear of each divider is carried by the floor near the backplane post feet. These are hand estimates in `checks.json`; a shelf or side rails under the floor are still recommended (M17). Slots are 1.6 mm (the jet's minimum) but alternate which face of the tab they hold to 0.1 mm, so each divider is located to about ±0.23 mm with cut tolerance (see Drive trays for the 0.45 mm of tray play). Dividers are **1/64** (the rest of the sheet is 1/32), with 0.23 mm tray clearance per side. The front edges are single sheet; deburr and round them.
- **Angle frame:** front top rails (over the bay only), backplane bridge, rear top rail, three lid stiffeners, four backplane posts, end and fan posts, rack ears, the control bracket and clip angles (or bought corner braces). In total 4.2 m of angle from **two 8 ft bars**. Behind the front rails the skins have a 4 mm inward lip as the lid seat. Full-length top rails would leave only 404 mm between their legs, and the 431.8 mm motherboard and 422.6 mm backplanes could not be lowered in.
- **Backplanes:** each board is backed by four posts through 2 mm insulating pads, placed behind its connectors to take the insertion force. A formed clip in each gap between boards seats the upper board's bottom edge and holds the lower board's top edge. The left end post takes the 815TQ corner mounting hole. The board's depth is set by `MATE_GAP` (measure M05 and regenerate); its height can be trimmed ±1.3 mm in the clip slots.
- **Steel stock.** Three 24 × 36 in sheets of 1/32 in and one 24 × 36 in sheet of 1/64 in. The [waterjet run list](cut/waterjet_runs.csv) names all six jobs and their gauges. The fit blocks on sheets 3 and 4 have pinned sizes and a 12.7 mm edge margin. Use the marked sheet corner again for RUN 2.
- **Waterjet (OMAX 2652):** `waterjet.py` writes cut-only DXFs (no bend lines) on kerf-compensation layers. It checks every flat for:
  - hole size ≥ 1.5 mm;
  - ≥ 2 mm of metal between cuts;
  - holes ≥ 2 mm from a bend;
  - relief at every bend end;
  - the 660 × 1321 mm envelope.

  All clear. Every tab gets a 1.6 mm slot that holds one face of the tab to 0.1 mm, alternating along the row, and 0.4 mm at each end. A slot that would come within 2 mm of a fold has only its fold-side edge trimmed (still ≥ 1.5 mm wide); this is what lets 1/64 dividers build clean. Kerf (0.85 mm) and part tolerance (±0.13 mm) are estimates until the fit-test cut.
- **Fastening:** screws (`FASTENING = "screw"`), 155 in total. The lid uses wafer heads (≤ 1 mm) to stay inside 3U. Each rack ear has 2 × M4 into the tapped top rail and 3 × M4 through the skin, all countersunk flush (one screw, M4 × 8 flat head, for all ten). `shopping_list_screw_version.csv` is the purchase list; BUILD.md §4–5 covers the build. The four rivet-able joints (J01/J07/J09/J10) can use 1/8 in blind rivets in the same holes.

## Build options (Rev C.4)

`params.VARIANT` (set by `--variant` or `REVC_VARIANT`) picks the build. Each option writes its own complete set of outputs; the fit-test kit is shared and only the metal build regenerates it.

| | Metal (`revC/`) | Printed (`variants/printed/`) |
|---|---|---|
| PSU bay | S13, S18, S14 sheet + 4 PETG skids; 8 tongues folded; J10 screws with washers and nuts | **P07_PSU_cage**, one PA612-CF print (about 175 g, 158 × 46 × 188 mm standing on its rear end); pegs into the floor holes, 2 × M3 × 5 into nuts dropped in from the top |
| Control bracket | A10 angle, holes drilled through the band and bracket together, 6 LED clips | **P08**, holes printed, LEDs pressed in from behind |
| Card clamps | P06 PETG-GF; P09 LP clamp-duct PA612-CF | P06 and P09 PA612-CF (one filament for every print) |
| Waterjet parts / folds / tab joints | 28 / 49 / 48 | 25 / 45 / 40 |
| Angle pieces | 29 | 28 |
| Printed parts | 7 | 5 |
| Screws (15 hardware items in both) | 155 | 146 |
| Checks | 85 (Rev C.5 added 16 for the NVMe card) | 92 (adds `psu_cage_*`, `control_led_reaches_band_face`) |

The printed option has one thing to check that the metal one doesn't: the printed cage does not bond the PSU cases to the chassis. Meter each PSU case to chassis metal (under 0.1 Ω) before first power-up; `variants/printed/README.md` gives the fix if it fails. Both options keep the shell, floor, lid, frame, dividers, fan wall and backplane clips in metal (bed size, stiffness under the drives, earth bond, fire enclosure).

## Fabrication effort (Rev C.3)

Every operation the build needs, by tool, from `reports/fabrication_ops.csv` (regenerated by `build_all.py`):

| Tool | Operation | Count |
|---|---|---|
| Waterjet | sheet parts; every hole, slot, tab and fold perforation is cut by the jet | 28 |
| Hand seamer | perforated folds and folded tabs | 49 |
| Pliers | screwless tab-and-slot joints | 48 |
| Saw | angle pieces cut square / notches (two cuts and a file each) | 29 / 14 |
| Drill + tap | M3 / M4 holes in the angle (aluminium recommended) | 56 / 6 |
| Countersink | rack-ear holes | 10 |
| Printer | PSU skids (PETG) ×4, FH card clamps (PETG-GF) ×2, LP clamp-duct (PA612-CF) ×1 | 7 |
| Assembly | screws, of 15 distinct hardware items; the chassis is tipped once | 155 |

There is no brake, welding, riveting (unless you choose the rivet version), drilling of sheet (except the 15 standoff holes until M02 is measured) or stacked sheet. `build_all.py` fails the build if the design slides back: more than two tap sizes, more than 62 tapped holes, more than 15 hardware items, more than 155 screws, any stacked-sheet part, or a printed part larger than the 250 mm bed (`FAB_*` in `params.py`). The biggest remaining job is the 62 tapped holes; each is about 15 s in aluminium with a spiral-point tap in a cordless drill.

## Files

| Path | Contents |
|---|---|
| `params.py` | Every dimension, tagged [PUB] published, [EST] estimated, [DES] design choice or [HOLD] measure first |
| `sled.py`, `chassis.py`, `sheetpart.py`, `geom.py` | Solid models; each sheet part's 3D solid and flat pattern come from one spec |
| `build_all.py` | Regenerates everything (`--fast` skips the interference check and the STEP assembly) |
| `cad/X10DRU_3U_RevC_assembly.step` | Full assembly, all parts named |
| `cut/waterjet/*.dxf` | **What goes to the OMAX:** whole nested sheets (`SHEET_n`) and single parts; layers CUT_OUTSIDE / CUT_INSIDE / CUT_ON_LINE, no bend lines |
| `cut/*.dxf, *.svg` | 1:1 reference drawings **with** bend lines (do not cut these). Layers: CUT, LANCE, BEND_UP, BEND_DOWN, TAB_±N |
| `cut/bend_table.csv`, `cut/waterjet_dfm.csv` | Every fold with its clamp line; waterjet design-rule results |
| `cut/sheet_parts.csv`, `sheet_nesting.csv` | Flat sizes, bends, fastener holes, steel mass, nesting |
| `fastening_schedule.csv` | Every joint with its rivet and screw solution |
| `cut/angle_cut_list.csv`, `angle_stock_layout.csv` | Angle pieces and their allocation to 8 ft bars |
| `bom.csv` | Printed, sheet, angle, hardware and purchased items |
| `reports/checks.json` | Arithmetic checks, interference, **assembly** (fastener clearances + insertion paths), purchase search, cam table, print masses |
| `assembly_check.py`, `nest.py` | Assembly verification; MaxRects nesting + cheapest-purchase search |
| `measurements.csv` | Measurement holds and the parameters each one feeds |
| `BUILD.md` | Fabrication, bending, screw fastening rules, assembly, wiring (JF1, USB, SATA, power, fans) and commissioning |
| `shopping_list_screw_version.csv` | Everything to buy for the screw build: sheet, angle, hardware, electronics extras |
| `fit_test.py` → `fit-test/` | **Do this first.** One-lane fit-test rig: 1/64 divider coupons, base and tie, bend coupons (both gauges), a 1:1 letter PDF template and `FIT_TEST.md` checklist. `build_all.py` regenerates it |
| `print_fit.py` → `fit-test/print/PT*` | Printed test-fit kit: PT01 lane mating jig, PT02 PSU bay rings, PT03 rear I/O template (one piece, turned 45°), PT04 control plate, PT05 drive-bay lane + roof, PT06 motherboard frame (4 tiles + splices: hole targets and edge scales until `MB_HOLES` is measured, then pegs); `print_fit_report.json`, `fit-test/drawings/print_kit.png`. `build_all.py` regenerates it |
| `parts_atlas.py` → `drawings/revC_cut_parts.png`, `revC_printed_parts.png` | Every waterjet flat (one scale) and every printed part as it sits on the bed, for checking by eye |
| `variants/printed/` | The printed build option (`build_all.py --variant printed`): same layout of outputs as this folder, plus its `README.md` (printing PA612-CF, assembly differences, the PSU earth check) |
| `connect_check.py` | Every made part is one solid, every flat has one outside contour, and every part touches the rest of the chassis (one connected group); the build fails otherwise |

Regenerate:

```bash
pip install -r requirements.txt
```

```bash
python build_all.py
```

**Board test-fit first:** print `fit-test/board_check_letter.pdf` at 100 % (8 letter pages, six tiles to tape together), lay the real board on it and fill in the answer page. The board numbers the chassis depends on (holes, CPU centres, PSU-connector edge, rear cut-outs) are estimates from the manual photo, ±4 mm, until that sheet comes back. See `fit-test/FIT_TEST.md`, "Order of work".

**Rack:** the user has no rack, so `RACK_RAIL_CLR` is 0. The ears are kept, and the rack checks (width over the ear legs 449.35 and over the outside screw heads 446.3, plus the rack-slot position on the ear) only have to fit the bare 450 EIA opening. Set it to 1.0 before the chassis goes into a rack with rail brackets: at W 443 the ear legs then fail by 1.35.

## Assembly verification

`python build_all.py` checks on the B-rep solids that the chassis can actually be put together, and **exits with an error if any check fails**:

1. **No part overlaps another** in the finished assembly (306 candidate pairs, 0 overlaps). Every tab sits in a real slot.
2. **Every fastener has room.** 181 head / nut / thread-tip clearance volumes, checked against every part: **0 conflicts**. That covers the flange screws, floor and standoff screws (heads ≤ 1 mm under the floor), skin screws, clip angles and backplane clips.
3. **The whole BUILD.md sequence**, from the bare floor and skins up (35 steps; 33 in the printed option). Every part moves in along its real direction and must not touch anything already installed:
   - posts, backplane frame and clip angles
   - backplanes **row by row with their clips**
   - dividers dropped into their slots, the roof over their tabs, band, rails, ears, control bracket
   - fan wall and fans
   - PSU skids, PSU divider, right guide and cage
   - rear panel
   - motherboard standoffs, motherboard (6 mm forward, then slid back past its I/O port envelopes), risers and cards (the NVMe card on the LP riser), card clamps and the P09 clamp-duct, DIMMs
   - rear rail with its clips, coolers, PSUs from the rear, the lid
   - all 12 Supermicro trays with the handle open

   A final step confirms that every part was installed by some step. All pass.

Making this pass changed the design in Rev C.1:
- The backplane clips became Z-clips whose screw is driven before the board above goes in, and the bottom row uses lipless seats (a lip would hit the SATA housings).
- The skin lip stops ahead of the rear-rail clips.
- The clip-to-skin screws moved below the lid's side flange.
- The PSU cage was raised to the skid height.

Earlier, Rev C had shortened the top rails, moved the lid stiffeners onto the lid and fitted the rear rail after the board. The HOLD interfaces (risers, PSU latch, standoff positions, real 815TQ outline) are checked at fit-up.

## Known limits

- The motherboard hole map, PSU recess outline, socket centres, riser supports, PSU latch slot and backplane mating depth are placeholders until measured (`measurements.csv`). Their parameters are isolated so a measurement updates every output.
- The 815TQ outline, connector and LED positions are scaled estimates (about ±1.5 mm). The 32 mm row pitch leaves 2.8 mm between boards, so measure a real board's height before bending dividers.
- Bend deductions assume inside radius = t and K = 0.44; the perforated folds may form a tighter radius. Fold the T05 coupon and adjust `K_FACTOR` if a flange comes out wrong by more than 0.3 mm.
- Perforated folds remove 60 % of the metal on each fold line. That is fine for these flanges, but the folds are weaker than plain bends; don't lift the chassis by a flange.
- **Every** backplane is held in front only along its top edge (by the clip lip above it) and by one corner screw; the drive pull-out force acts near its bottom edge. Once M06 gives the board's own mounting holes, add a screw through them per board (review V04). Until then, check that pulling a drive doesn't drag its board forward.
- The bay's rear support is the floor near the backplane post feet; the deflection numbers for the bay are hand estimates. Rack it on a shelf or side rails that carry the floor (M17); the ears locate the chassis, they are not meant to carry it.
- No thermal or structural test has been done. The floor and bay-box deflections are hand estimates.
- The NVMe card gets an estimated 110 LFM (200 with the NF-F12 fans) against the DC P3700's 300 LFM at 55 °C inlet (same board and heatsink). It throttles itself if it overheats; log it under sustained writes (BUILD.md §7). The riser's height and the bracket's foot position are HOLD (M09, M22).
