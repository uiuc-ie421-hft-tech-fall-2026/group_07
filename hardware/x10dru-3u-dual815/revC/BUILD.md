# Rev C.1 — fabrication, assembly and wiring

Read `README.md` first. Every dimension comes from `params.py`. When a measurement changes a value, edit `params.py` and run `python build_all.py`. Do not hand-edit DXFs.

**Rev C.1 (2026-11-14, user decisions):** no brake, so every panel bend is a **perforated fold line** cut by the waterjet. The floor is **flat** (no hats). Dividers, fan wall and PSU divider **locate in waterjet slots with no screws**. 150 screws in total (Rev C needed about 490).

## 0. Measure first (the HOLD items)

Use `measurements.csv`. The order matters because later parts depend on earlier ones:

1. **Test cut (M13).** On the OMAX, cut **RUN 1 only**: `cut/waterjet/SHEET_3_24x36_RUN1_fit_test.dxf`, a 560 × 164 mm block in the corner of sheet 3 (or `FIT_BLOCK_560x164.dxf` on any offcut ≥ 586 × 190). Then follow `fit-test/FIT_TEST.md`. Measure:
   - the kerf, and enter it in OMAX Layout and as `WJ_KERF`;
   - the actual sheet thickness, as `T`;
   - the T07 coupon: an M3 screw in the 3.4 hole, the divider tab in its slot, an M3 low nut in the 6.8 recess.

   Fold T05 on its perforation line (step 2) and check the flange. If it is off by more than 0.3 mm, update `K_FACTOR`. Fold T08 (the 4 mm lip) with the hand seamer and the spare S15 clip in the vise, to learn the two hardest folds on scrap.

   Rerun `build_all.py` after any change, then cut sheets 1–2 and sheet 3 RUN 2.
2. **Backplane (M05, M06, M07).** Measure one 815TQ:
   - PCB height, outline notches, corner hole, rear-side component zones and LED positions;
   - seat a drive in a temporary carrier and measure the drive-rear-to-PCB mating gap (`MATE_GAP`) and the connector height (`DRIVE_CONN_Z`).

   Update `BP_*`, `BP_POST_FV` and `ROW_P` if the PCB is taller than about 30 mm.
3. **Motherboard (M01–M04).** Trace the outline and PSU recess, and transfer all 15 holes to a paper template. Measure underside clearance (it must be < 8 mm standoff), PCB thickness, IHS height and socket centres. Once the holes are known, add them to the floor in `chassis.py` (or transfer-drill 3.4 mm through the template). Move `COOLER_XY` / `BRIDGE_Y` if the sockets differ.
4. **Rear (M08–M12).** Cut `S06_rear_panel.svg` (printed at 100%) from cardboard first. Check the ports, risers and both PSUs (latch, stroke, connector seating, height on the skids) against it before cutting metal.

## 1. Printing (PETG)

| Part | Qty | Orientation | Settings |
|---|---|---|---|
| P01 sled body | 12 | Upright, ribs on the bed | 0.2 mm layers, 5 walls, 40% gyroid, brim. No supports needed |
| P02 handle | 12 | Face down | 4 walls; the pivot bore prints horizontal, so ream it to 3.3 |
| P03 latch | 12 | Flat, red PETG | 100% infill (it is a flexure) |
| P04 fibre spine | 12 | Flat, grooves up | PETG or PLA+ |

Print **one** set first. Fit a drive (4 × #6-32 × 3/16" flat head, flush). Then, in the fit-test rig (T01–T04):
- Slide the sled on row 0, on the base plate, and on row 1, on the lanced tabs. Check that the 0.30 mm side clearance runs freely.
- Cycle the handle 50 times, and repeat after an hour at about 50 °C (warm air or a drive in use).

Only then print the other eleven.

Light pipes: cut 1 mm PMMA end-glow fibre about 185 mm per path, two per sled. Polish the ends on 1000-grit paper. Thread each fibre from the bezel window back along the spine groove and down the pickup channel until it sits flush with the block's rear face. Fix it with a dab of CA at the spine.

**Tools worth printing (PLA+, they never go in the chassis):** a lance-tab bending jig that slips over a divider row and levers each tab to 90°, and a fold block (a 30 mm wide bar) to push long perforated folds over evenly.

## 2. Folding on the perforated lines (no brake)

Every panel bend has a row of 6 × 1.5 mm slots with 4 mm bridges on its bend centre line, so the sheet folds exactly there. `cut/bend_table.csv` lists every fold in order.

1. **Long folds (floor, lid, band, fan wall, roof, rear panel, PSU cage):** clamp the blank between two lengths of angle, with the angle edge on the **base-side edge of the slot row** (the column `clamp_edge_from_flange_edge_mm` gives the same line measured from the flange edge). Clamp every ~100 mm. Fold the flange over with the printed fold block or a hardwood board, working along the length in 2–3 passes. Overbend about 2° for spring-back.
2. **4 mm lips (skins, lid front):** too short to clamp and fold by hand; use the hand seamer along the slot row, working in from one end.
3. **Lanced tabs (dividers, rows 1 and 2 only):** the red LANCE layer is an open U-cut. Bend each tab 90° with the printed jig, toward +n (TAB_+N) or −n (TAB_-N). Check every row with a straightedge, because the sleds ride on them.
4. **Small parts (S15 clips, S16 clamps):** fold in a vise with smooth jaws.
5. **Locating tabs** (dividers, fan wall, PSU divider) stay **straight**; only the divider top tabs and the PSU divider top tongues are folded, and only at assembly.
6. **Divider front edges** are single sheet with no hem: a hem would use up the 0.30 mm sled clearance. Deburr them and round them with a fine file. The cam window sits 2 mm behind the edge, so do not file into that ligament.

Order: lanced tabs → short folds → long folds. Corner reliefs (round) and bend reliefs (1.5 mm notches) are already cut.

## 3. Waterjet (OMAX 2652)

- **Files:** `cut/waterjet/SHEET_1_24x36.dxf`, `SHEET_2_24x36.dxf` and sheet 3 in two runs (3 × 24×36 in, 1/32 steel). The 12.7 mm edge margin is drawn; the parts are about 19 mm apart.
  - **Sheet 3 RUN 1** (`SHEET_3_24x36_RUN1_fit_test.dxf`): only the fit-test block, 560 × 164 mm in the lower-left corner inside the margin. Cut it first (§0).
  - **Sheet 3 RUN 2** (`SHEET_3_24x36_RUN2.dxf`): the rest of sheet 3, cut after the fit test from the **same sheet corner** as RUN 1. The block is drawn on `LABEL_NO_CUT`, and the nearest RUN 2 part is ≥ 19 mm from it, so re-fixturing the sheet only needs to be good to a few mm. The block position is fixed in the build, so regenerating after the fit test keeps it clear. `cut/waterjet/<part>.dxf` are the single parts, for re-cuts. `cut/*.dxf/.svg` are reference drawings with bend lines; **do not cut those**, the jet would cut the bend lines.
- **Layers:**
  - `CUT_OUTSIDE`: outline, kerf compensation to the outside.
  - `CUT_INSIDE`: holes, slots, perforations, kerf compensation to the inside.
  - `CUT_ON_LINE`: lance U-cuts, no compensation; the kerf is allowed for.
  - `SHEET_EDGE` / `LABEL_NO_CUT`: turn these off.
- **Machine:** cut width (kerf) 0.85 mm assumed (0.030 in tube); measure it in step 0 and update. Low-pressure pierce. Weights or a sacrificial backer under 0.8 mm sheet so it doesn't flutter. **Micro-tab** the small parts (S15, S16) or they drop through the slats.
- **Same day:** dry the parts and wipe them with light oil. Waterjet-cut mild steel flash-rusts within hours.
- **Design checks** (`cut/waterjet_dfm.csv`, all clear):
  - holes ≥ 1.5 mm;
  - ≥ 2 mm of metal between any two cuts;
  - holes ≥ 2 mm from a bend tangent;
  - every bend relieved;
  - every tab has a slot with 0.40 mm per side.
- **Mating holes are all cut**, so no drilling of sheet at assembly. Holes on folded flanges are 3.4 × 4.2 slots across the fold (bend tolerance ±0.4); the part they land on has the round hole that sets the position. Exception: the motherboard standoff holes (M02).
- **Angle:** `cut/angle_cut_list.csv` / `angle_stock_layout.csv` (2 × 8 ft bars). Drill and tap the angle **through the waterjet holes** in the skins and lid: clamp, spot through with a 3.4 transfer punch, drill 2.5, tap M3.

## 4. Fastening: screw version (default)

`shopping_list_screw_version.csv` is the complete purchase list. `fastening_schedule.csv` lists every joint: T01–T03 tab-locked, J01–J19 screwed. Every head and nut was checked for clearance on the solids (`reports/checks.json` → `assembly`).

| Joint type | Hardware | Notes |
|---|---|---|
| **Tab-and-slot (T01–T03): dividers, fan wall, PSU divider** | none | Bottom tabs sit flush in floor slots. Divider top tabs pass through the roof and are folded flat with pliers; the PSU divider's top tongues fold over the PSU cage. The waterjet sets the lane width, so no spacer is needed |
| Floor flanges, rear panel, PSU cage to the skins (J01, J09, J10) | **M3 × 6 button + 7 mm washer + plain M3 nut + blue threadlocker** | Head outside, nut and washer inside over the flange slot |
| Band to roof (J07) | M3 × 6 wafer under the roof + washer + nut | Top flange ends: M3 × 6 into the tapped rail |
| Sheet to angle (skins to rails and posts, lid) | **M3 × 6 into a tapped hole** (2.5 mm drill, M3 tap) | |
| Standoffs (J17) | **M3 × 8 F-F**, M3 × 4 wafer (≤ 1.0 mm head) from below | Holes from the M02 template |
| PSU skids (J18) | M3 × 3 wafer from below + DIN 439 M3 low nut recessed in the upper layers | 4 stacked strips per skid, 4 skids; nothing stands proud under the PSU |
| Backplane clips (J16) | **M3 × 4 wafer into the tapped post**, from the front | Each row's screws are driven before the board above drops in (§5 step 3); the bottom row uses lipless S15b seats, because a lip there would hit the SATA housings |
| Clip angles (J13) | Bridge-end clips: M3 × 8 button + nyloc to the skin (kept below the lid's side flange), M4 × 10 + nyloc to the A04 web, M4 × 6 into the tapped A03; post feet: M4 to the post, M3 × 4 wafer from below + nut | |
| Fan wall to posts (J14) | M4 × 10 + nyloc | |
| Lid | M3 × 6 into tapped rails, A04, A03 and its own stiffeners; speed nuts on the fan-wall top flange | Removable |
| Rack ears | M5 × 10 into the tapped front rail | |

Rules for 0.8 mm sheet: washer under every nut that sits on a slot; tighten snug (about 0.5 N·m for M3). The **rivet alternative** (same holes, 1/8 in dome blind rivets + backup washers) only covers J01/J07/J09/J10; set `FASTENING = "rivet"` for that shopping list.

## 5. Assembly sequence

This is the exact sequence `assembly_check.py` simulates, from the bare floor up (every part moved in along its real direction, see `reports/checks.json`):

1. **Floor and skins:**
   - fold the floor's two side flanges and the skins' 4 mm lips;
   - screw the floor to the skins (J01: 8 a side);
   - screw the skin posts A06/A07 on (J04, tapped);
   - square the box so the diagonals agree within 1 mm.
2. **Backplane frame:**
   - bolt the four A05 posts to the A04 bridge (2 × M4 each);
   - fit the A04 end clips (A11) to the skins;
   - fit the post foot clips to the floor (M3 wafer from below, nut on the clip).
3. **Backplanes, row by row, from the front (the bay is still empty):**
   1. fit the insulating pads (notched at each clip);
   2. slide the four S15b seats (no lip) in from the front, base up, and screw them loosely (M3 × 4 wafer into the tapped post);
   3. lower board 0 onto them;
   4. slide the next four S15 Z-clips in over board 0: tongue on its top edge, lip down in front of it, base standing up behind where board 1 will go. Screw them from the front **now**: once board 1 is in, the screws are hidden behind it;
   5. lower board 1 onto their tongues; repeat for board 2, then the top clips;
   6. set each board's height with a drive mated (the clip slots give ±1.3 mm) before tightening; this means mating a drive by hand from the front before the dividers go in;
   7. screw the 815TQ corner hole to the left end post with an insulating shoulder washer.
4. **Dividers:** lower all five so their bottom tabs drop into the floor slots. Rows 1–2 tabs must already be bent.
5. **Roof:** lower it over the dividers' top tabs (they pass through its slots), then fold every top tab flat with pliers (fold length 4 mm). The bay is now a box, with no screws.
6. **Front band** onto the roof (J07 bottom: 3 screws), then the **front top rails A01** (lowered over the band's top flange; J03, tapped), the **rack ears** (M5), and the **control bracket** behind the band (drill the control holes through both together).
7. **Fan wall:**
   - lower it so its bottom tabs drop into the floor slots;
   - bolt it to the fan posts (J14, M4);
   - lower the fans in behind it and screw them on from the front, airflow arrows rearward.
8. **PSU bay:**
   1. lay the four skids (4 strips each) and screw them from below (J18);
   2. lower the PSU divider S13 into its floor slots;
   3. lower the PSU cage top S14 over its tongues and fold them flat;
   4. screw S14's side flange to the skin (J10).
9. **Rear panel** S06 to the skin flanges (J09).
10. **Motherboard:**
    1. screw the M3 × 8 standoffs down from below (J17);
    2. lower the board 6 mm forward of its seat, slide it back into the I/O cut-outs, and screw it down;
    3. fit the risers, cards and DIMMs.
11. **Rear top rail A03** with its clips; screw the rear panel to it.
12. Coolers, then the **PSUs** slid in from the rear over the skids, then wiring (§6).
13. **Lid assembly:** screw the three A02 stiffeners under the lid (J12), lower the lid, and screw it down (rails, A04, A03, fan-wall speed nuts).
14. **Sleds:** handle open, slide in, close. Row 0 runs on the floor; rows 1–2 run on the lanced tabs.

## 6. Wiring

### Front panel — JF1 (manual MNL-1689 p. 2-21)

JF1 is a 2 × 10 header. Its signals are Power button, Reset button, Power LED, HDD LED, NIC1 link/activity LED, NIC2 link/activity LED, OH/Fan-fail/PWR-fail LED, blue UID LED cathode, NMI, 3.3 V, 3.3 V standby and grounds. **Take pin numbers from the JF1 figure on p. 2-21 and confirm the 3.3 V pins with a meter before connecting anything.** The text extraction of the manual used for this design does not reliably preserve pin order.

| Panel item | JF1 signal | Notes |
|---|---|---|
| PWR 12 mm button | Power button ↔ GND | Momentary NO |
| RST 7 mm button (recessed) | Reset ↔ GND | Momentary NO |
| UID 7 mm button | UID switch | Also on the rear UID button |
| LED PWR / HDD / NIC1 / NIC2 | anode → 3.3 V pin, cathode → signal | Active low. Add a 330 Ω series resistor unless the board's own resistor is confirmed |
| LED INFO (red) | OH / Fan fail / PWR fail | |
| LED UID (blue) | UID LED blue cathode | |

### Front USB — header USB3/4

A 2 × 5 header (pin 10 keyed) with a USB 2.0 pinout (1/6 +5 V, 2/7 D−, 3/8 D+, 4/9 GND, 5 NC), despite the "3.0" name in the manual. A standard dual panel-jack cable for the 9-pin USB 2.0 header fits.

### Drives (12 bays, three 815TQ)

| Row | Host | Notes |
|---|---|---|
| 1 (bottom) and 2 | AOC-S3108L-H8IR: 2 × SFF-8643 → **forward** breakout to 4 × SATA each | One host port per backplane |
| 3 (top) | Onboard I-SATA0–3 (Intel PCH) | Or S-SATA0–3 (SCU). Enable hot-plug in BIOS |

The board has 10 onboard SATA ports (I-SATA0–5, S-SATA0–3) if the HBA is removed. Label the rows 0–3, 4–7 and 8–11 and verify them in the OS before trusting data.

### Backplane power

The board has four storage-backplane power connectors (JPW19/21/22/23). Each 815TQ takes a 4-pin peripheral input (JP10: +12 V, GND, GND, +5 V). The original system's CBL-PWEX-0650 (8-pin to two 4-pin) is the reference harness. **Check the JPW pinout against the manual before plugging anything in.** Budget spin-up current per row (for example, 4 × 2 A at 12 V = 8 A) against the connector and wire rating, and enable staggered spin-up on the HBA.

### Fans

FAN1–FAN8 are 4-pin PWM headers. Connect each NF-A12x25 and each cooler fan to its own header. Supermicro BMC default lower thresholds are set for high-RPM server fans. Lower them with `ipmitool sensor thresh FANx lower <lnr> <lc> <lnc>` (for example 100/200/300 RPM) or the BMC will cycle the fans to full speed.

## 7. Commissioning

1. With the system unpowered, check for continuity from the standoffs to the chassis and from the chassis to PSU earth.
2. Measure cooler-top-to-lid clearance with the lid screwed down. The design target is ≥ 1.5 mm (nominal 2.4 mm with the assumed stack).
3. Check each bay: insert, close the handle, check detection, open, then hot-remove while the drive is idle.
4. Log CPU, DIMM, HDD and HBA temperatures under combined load for 1 h, with the lid on and in the rack. HDDs should stay under 45 °C. If the top row runs hot, add a printed blank over unused bays and seal the gaps around the fan wall.
