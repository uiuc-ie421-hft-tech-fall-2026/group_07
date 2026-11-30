# X10DRU-XLL 3U chassis — Revision C.1

**Rev C.1 (2026-11-14):** cut on the user's **OMAX 2652 waterjet**; **no brake**, so every panel bend is a waterjet-perforated fold line. The floor is **flat** (no hats), the bay and fan wall go together by **tab-and-slot with no screws**, and every mating hole is cut instead of drilled: **150 screws in total** (Rev C needed about 490). Build plan and review: `BUILD_PLAN.md`.

Rev C is one integrated design. It replaces the Rev B full-chassis scene, drive bay C2 and rear panel R1, which had been separate component iterations. Everything comes from one parameter file (`params.py`) and one generator (`build_all.py`). It produces real B-rep solids, STEP/STL files, DXF/SVG flat patterns with bend lines, angle cut lists, a BOM, renders and a checks report.

![Assembly](drawings/revC_assembly.png)

**Status: prototype CAD, `fabrication_release = false`.** The geometry is complete and self-consistent. Proprietary interfaces are still marked HOLD until measured. Those are the motherboard hole map, the backplane mating depth, the riser and PSU latch details and the exact rear port positions (see `measurements.csv`). Cut the fit-test block first (sheet 3, RUN 1: `cut/waterjet/SHEET_3_24x36_RUN1_fit_test.dxf`), work through `fit-test/FIT_TEST.md` and print one sled before cutting the rest.

## What changed from the earlier work

| Area | Rev B / C2 / R1 (Astra) | Rev C |
|---|---|---|
| Integration | Three separate modules, two coordinate systems, rear module not in the chassis | One model and one generator; front-view coordinates; R1 rear converted in |
| Drive bay | 4 × 2, 53 mm row pitch, 42 mm sled fronts, eight printed cage cassettes, flat-bar crossbars, 3 mm tubes, M2 tie rods | **4 × 3 (12 bays)** at the 815TQ lane pitch (107.95), **32 mm row pitch, 31 mm bezel**. OEM-style formed sheet dividers with lanced ledge tabs and no shelves. **Only the sleds are printed** |
| Stock | Used 19 × 3.2 flat bar, tubes, rods and 1.5 mm clamp strip, none of which are available | Only 3/4 × 3/4 × 1/8 angle and **one gauge of sheet: 1/32 steel** (OEM shells are about 1 mm). Corner joints can use cut angle clips or bought 3/4 in corner braces |
| Sheet use | Flat waterjet panels, mostly doubled; floor needed a rack shelf | **Formed** sheet like OEM pressings, no doubled panels: 68 folds on **perforated fold lines** (no brake) plus 48 lanced tabs. **Flat 1/32 floor**, OEM-style; the board stands on M3 × 8 standoffs, the PSUs on stacked-strip skids |
| Fastening | Rivets only, some joints unreachable | **Screws (chosen)**, 150 in total. Dividers, roof, fan wall and PSU divider are **tab-and-slot with no fasteners**. Mating holes are all waterjet-cut: the flange side is a 3.4 × 4.2 slot that absorbs fold tolerance, the other side is round and sets the position. See `fastening_schedule.csv` |
| Front panel | Missing | OEM-position cluster at upper right: PWR, RST, UID buttons, 6 status LEDs, 2 × USB (JF1 + USB3/4 header) |
| Width | 445 (ears made it 451, wider than the 450 rack opening) | **443**, so it measures 449.35 across the ear legs. OEM SC836 is 437 |
| Lid | Roof bridges placed by guess | Three angle stiffeners screwed **to the lid**, clear of the coolers; they lift out with the lid |
| PSU bay | Guide angles only | Sheet cage (top plus left wall) and a divider tab-locked through the cage top (no fasteners inside the PSU slots) |
| Validation | Arithmetic only, no solid render | **Assembly verified on the solids** (see below): 0 part interferences, 148 fastener clearances, **the whole build sequence simulated from the bare floor** (33 steps), 35/35 arithmetic checks, **0 waterjet design-rule findings** |

Kept from Astra's work: the CSE-119UTS / LL1 rear aperture set (R1 reconstruction and uncertainties), NH-D9DX i4 3U coolers, 3 × NF-A12x25, the cam handle with separate release catch, the horizontal-slot grille, separate activity/fault light paths, adjustable backplane mounting, and the 815TQ scaled dimensions.

## Layout

| | |
|---|---|
| Body | 443 W × 692 D × 132 H; ears 481.1 overall |
| Bay | 4 lanes × 3 rows of 3.5" drives on **three** BPN-SAS-815TQ boards. The third board must be bought |
| Sled | 106.56 W, 31 H bezel, 163 L, open OEM-style tray, about 36 g PETG body |
| Front band | 24 mm perforated intake strip above the bay; control cluster at the right end |
| Fans | 3 × NF-A12x25 on a flanged bulkhead at y = 212, pulling air through the bay |
| Board | X10DRU-XLL (431.8 × 426.72) on M3 × 8 F-F standoffs on the flat floor (cooler-to-lid 2.4 mm) |
| Rear | PSUs rear-right (seen from the front), I/O centre, FH risers rear-left, exhaust slots above |

![Front](drawings/revC_front.png)

## Materials: what is printed and why

| Part | Material | Reason |
|---|---|---|
| P01 sled body, P02 handle, P03 latch | **PETG** | They sit in intake air upstream of the fans, but drive cases reach 45–55 °C. PLA+ (Tg about 55–60 °C) would creep under the screw and latch loads. PETG (Tg about 80 °C) has margin |
| P04 fibre spine | PETG or PLA+ | It carries no load |
| Everything else | Metal | Frame, deck and tray, bay dividers, backplane support, PSU bay, fan wall and anything downstream of the CPU coolers. Coolers exhaust at 50–60 °C under load |

Later candidates for printing, upstream of the fans only and after a thermal log: blanking sleds, the front intake band, cable clips and a fan-to-cooler duct. Do not print anything behind the CPU coolers, the PSU bay or the card risers.

## Sled

![Sled](drawings/revC_sled.png)

- Open tray like the OEM one. The drive hangs between two 2.23 mm walls on four #6-32 × 3/16" 82° flat-head screws, countersunk flush. Thread engagement is 2.54 mm, below Seagate's 3.56 mm limit. Three 1.2 mm ribs run under the drive.
- Row 0 slides on the floor; rows 1–2 ride their wall bottoms on **lanced ledge tabs** in the dividers. The tabs for the next row up also stop the sled from lifting, so there are no shelves and no printed guides.
- **Cam handle** pivots on an M3 pin 9 mm in from the left edge. Its hook lever reaches through a window just behind the divider front edge. The last 25° of closing pulls the sled **4.1 mm** onto the connector, and the first 25° of opening pushes it off. The handle opens to 35°, where the hook still clears the drive face. The hook tip passes the divider by at most 0.2 mm, so it never reaches into the neighbouring lane's sled path. The red flexure **release latch** at the right holds the handle tongue from behind; press it rearward to release. This is the OEM operating sequence, but the cam is newly calculated (`reports/checks.json` → `cam`).
- **Bezel layout follows the OEM tray:** the **fixed 5 × 3 grille** (13 × 3.4 mm slots) is part of the printed bezel, and the **handle is a 10 mm bar across the bottom** that pivots at the left, with the red release at its right end. `GRILLE_ROWS = 4` gives a 5 × 4 grille in the same band.
- **Light paths:** two 1 mm PMMA fibres run from a pickup block behind the drive, which faces the 815TQ activity/fault LED pair 5.5 mm apart vertically. They follow the spine over the drive to two windows at the bezel's top right.

## Frame and sheet metal

![Bay section](drawings/revC_bay_detail.png)

- **Floor (flat, Rev C.1):** one 1/32 sheet with two 12 mm perforated side flanges screwed to the skins (8 a side). The board stands on 15 M3 × 8 F-F standoffs (M3 wafer heads ≤ 1 mm under the floor; holes from the M02 template). The PSUs ride on 4 skids of 4 stacked strips each. Row-0 sleds slide on the floor itself. Estimated sag in the board zone is about 1.3 mm under 40 N (floor and board counted as separate plates; about 45 µε in the PCB). That is softer than the old hat deck (0.2 mm) but harmless; it was accepted to drop 56 bends and 252 screws.
- **Bay box:** 5 flat dividers (S09–S11) stand in floor slots; their top tabs pass through the roof (S08) and fold flat. No screws, and the waterjet sets the lane width. Together they form a deep multi-cell beam. Twelve drives deflect it under 0.01 mm. Dividers are 1/32 like everything else, with 0.30 mm sled clearance per side. The front edges are single sheet; deburr and round them.
- **Angle frame:** front top rails (over the bay only), backplane bridge, rear top rail, three lid stiffeners, four backplane posts, end and fan posts, rack ears, the control bracket and clip angles (or bought corner braces). In total 4.2 m of angle from **two 8 ft bars**. Behind the front rails the skins have a 4 mm inward lip as the lid seat. Full-length top rails would leave only 404 mm between their legs, and the 431.8 mm motherboard and 422.6 mm backplanes could not be lowered in.
- **Backplanes:** each board is backed by four posts through 2 mm insulating pads, placed behind its connectors to take the insertion force. A formed clip in each gap between boards seats the upper board's bottom edge and holds the lower board's top edge. The left end post takes the 815TQ corner mounting hole. The PCB plane is not slotted in y (only the clip slot gives ±1.3 mm in z), so `MATE_GAP` must be set from the measured mating depth (M05) before cutting.
- **Sheet: buy 3 × 24×36 in of 1/32 steel ($110.94).** All 21 chassis parts and the fit-test parts nest on them with a 12.7 mm clamp margin and **about 19 mm between parts** (`cut/waterjet/SHEET_1_24x36.dxf`, `SHEET_2_24x36.dxf`, `SHEET_3_24x36_RUN1_fit_test.dxf` + `_RUN2.dxf`; `drawings/revC_sheet_nesting.png`). The fit-test parts sit in a fixed 560 × 164 mm block in sheet 3's corner, cut first as RUN 1; the production nest always keeps that block free. The build tries every stocked combination from cheapest up at the required 6 mm spacing, then spreads the parts as far as the chosen sheets allow. Prices and stock are in `SHEET_CATALOG`.
- **Waterjet (OMAX 2652):** `waterjet.py` writes cut-only DXFs (no bend lines) on kerf-compensation layers. It checks every flat for:
  - hole size ≥ 1.5 mm;
  - ≥ 2 mm of metal between cuts;
  - holes ≥ 2 mm from a bend;
  - relief at every bend end;
  - the 660 × 1321 mm envelope.

  All clear. Every tab gets a slot with 0.40 mm per side. Kerf (0.85 mm) and part tolerance (±0.13 mm) are estimates until the fit-test cut.
- **Fastening:** screws (`FASTENING = "screw"`), 150 in total. `shopping_list_screw_version.csv` is the purchase list; BUILD.md §4–5 covers the build. The four rivet-able joints (J01/J07/J09/J10) can use 1/8 in blind rivets in the same holes.

## Files

| Path | Contents |
|---|---|
| `params.py` | Every dimension, tagged [PUB] published, [EST] estimated, [DES] design choice or [HOLD] measure first |
| `sled.py`, `chassis.py`, `sheetpart.py`, `geom.py` | Solid models; each sheet part's 3D solid and flat pattern come from one spec |
| `build_all.py` | Regenerates everything (`--fast` skips the interference check and the STEP assembly) |
| `cad/X10DRU_3U_RevC_assembly.step` | Full assembly, all parts named |
| `print/P01..P04.{stl,step}` | Printable parts with real B-rep STEP (not faceted) |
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
| `fit_test.py` → `fit-test/` | **Do this first.** One-lane fit-test rig: divider coupons, base and tie, bend coupon, bezel print coupon, a 1:1 letter PDF template and `FIT_TEST.md` checklist |

Regenerate:

```bash
pip install -r requirements.txt
```

```bash
python build_all.py
```

## Assembly verification

`python build_all.py` checks on the B-rep solids that the chassis can actually be put together:

1. **No part overlaps another** in the finished assembly (357 candidate pairs, 0 overlaps). Every tab sits in a real slot.
2. **Every fastener has room.** 148 head / nut / thread-tip clearance volumes, checked against every part: **0 conflicts**. That covers the flange screws, floor, skid and standoff screws (heads ≤ 1 mm under the floor), skin screws, clip angles and backplane clips.
3. **The whole BUILD.md sequence**, from the bare floor and skins up (33 steps). Every part moves in along its real direction and must not touch anything already installed:
   - posts, backplane frame and clip angles
   - backplanes **row by row with their clips**
   - dividers dropped into their slots, the roof over their tabs, band, rails, ears, control bracket
   - fan wall and fans
   - PSU skids, PSU divider and cage
   - rear panel
   - motherboard (6 mm forward, then slid back), cards, DIMMs
   - rear rail with its clips, coolers, PSUs from the rear, the lid
   - all 12 sleds with the handle open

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
- Row-0 backplanes have no front lip: they are held by the clip lip above them and the corner screw. Check that pulling a bottom-row drive doesn't drag the board forward.
- No thermal or structural test has been done. The floor and bay-box deflections are hand estimates.
