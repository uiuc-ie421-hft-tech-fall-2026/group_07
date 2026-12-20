# Rev C.1 — fabrication, assembly and wiring

Read `README.md` first. Every dimension comes from `params.py`. When a measurement changes a value, edit `params.py` and run `python build_all.py`. Do not hand-edit DXFs.

**Rev C.1 (2026-11-14, user decisions):** no brake, so every panel bend is a **perforated fold line** cut by the waterjet. The floor is **flat** (no hats). Dividers, fan wall and PSU divider **locate in waterjet slots with no screws**. 161 screws in total (Rev C needed about 490). Changes from the 2026-11-17 review are listed in `REVIEW_2026-11-17.md`.

## 0. Measure first (the HOLD items)

Use `measurements.csv`. The order matters because later parts depend on earlier ones:

1. **Test cut (M13).** First complete the board, tray and backplane checks in the [fit-test order](fit-test/FIT_TEST.md#order-of-work-cheapest-and-riskiest-first). Cut both fit-test jobs in the [waterjet run list](cut/waterjet_runs.csv). Sheet 3 is 1/32 in and sheet 4 is 1/64 in. For offcuts, use the gauge-specific block files in [fit-test/cut](fit-test/cut/). Measure:
   - the kerf, and enter it in OMAX Layout and as `WJ_KERF`;
   - both sheet thicknesses, as `T` and `T_DIV`;
   - the T07 coupon: an M3 screw in the 3.4 hole, the divider tab in its slot, an M3 low nut in the 6.8 recess.

   Fold T05 and the thin-sheet T06 on their perforation lines (step 2) and check each flange. If either is off by more than 0.3 mm, update `K_FACTOR`. Bend the T01/T02 ledge tabs and measure their top height (32.00 design): if it is off, enter the tab's real inside radius as `LANCE_R`. Fold T08 (the 4 mm lip) with the hand seamer and the spare S15 clip in the vise, to learn the two hardest folds on scrap.

   Record the coupon results and complete the assembled mating test. Rebuild after changing any measurement. Keep production jobs on hold until the relevant fit and interface holds in `measurements.csv` are cleared.
2. **Backplane (M05, M06, M07).** Measure one 815TQ:
   - PCB height, outline notches, corner hole, rear-side component zones and LED positions;
   - seat a drive in a temporary carrier and measure the drive-rear-to-PCB mating gap (`MATE_GAP`) and the connector height (`DRIVE_CONN_Z`).

   Update `BP_*`, `BP_POST_FV` and `ROW_P` if the PCB is taller than about 30 mm.
3. **Motherboard (M01–M04).** Trace the outline and PSU recess, and transfer all 15 holes to a paper template. Measure underside clearance (it must be < 8 mm standoff), PCB thickness, IHS height and socket centres. Once the holes are known, enter their measured coordinates in `params.MB_HOLES` (or transfer-drill 3.4 mm through the template). Update each socket in `params.CPU_UV` and check both cooler envelopes against the lid stiffeners.
4. **Rear (M08–M12, M22).** Cut `S06_rear_panel.svg` (printed at 100%) from cardboard first. Check the ports, risers and both PSUs (latch, stroke, connector seating, height on the skids) against it before cutting metal. With the Intel NVMe card on its riser, note which brackets it came with, whether its heatsink faces up or down, and where its low-profile bracket's foot ends against the clamp hole at x 210.5 (M22, §5 step 10).

## 1. Drive trays (Supermicro OEM)

The bay takes the **user's Supermicro 3.5" hot-swap trays** (black, red push-button release, MCP-220-00075-0B family). Nothing is printed for the drives, and the trays' own light pipes carry the 815TQ activity/fault LEDs to the front. The bay is modelled on tray dimensions taken from a replica, so **measure one real tray first** (M14, M19, M20 in `measurements.csv`). Enter the values in `params.TRAY_*` / `HOOK_WIN` and regenerate. The tray length and drive position also set where the backplanes sit and the chassis depth `D`.

Then check a real tray with a drive in it:
- **Printed lane PT05** (FIT_TEST.md §7): slides in all three rows, latch hook enters its window, drive-rear scale reads near 0.
- **Waterjet rig T01–T04** (1/64 dividers): slide it on row 0 (on the base plate) and on row 1 (on the lanced tabs). The design clearance is only **0.23 mm per side** (OEM-like), so it must run freely without the dividers bowing. Cycle the handle 20 times.

**Printed chassis parts (Rev C.5):** seven, in `print/`. Print them as exported, flat face down, with no supports.

- **PSU skids** `P05_PSU_skid.stl` (×4), **PETG**: top face down, pegs up, 0.2 mm layers, 4 walls, 40 % infill. Check the height with calipers (`checks.json` → `psu_on_skid_gap` note; 3.09 mm today): the PSU must slide over with the stated gap. If B6/M11 move the PSU, change `PSU_SKID_GAP`, regenerate and reprint. The load is tiny (about 0.005 MPa under a 1 kg PSU), so plain PETG is enough; PETG-GF also works.
- **PCIe card clamps** `P06_card_clamp_FH.stl` (×2), **PETG-GF** (glass-filled) preferred, plain PETG accepted: panel face down, nut pockets up, 0.2 mm layers, 100 % infill (they are 6 mm thick). Press an M3 nyloc into each hex pocket. The bar goes on the inside of the rear panel over the card brackets, and the M3 × 8 button screws go in from outside (J19). They replace the folded S16 strips. The holes come from the panel holes.
- **LP clamp-duct** `P09_LP_clamp_duct.stl` (×1, Rev C.5), **PA612-CF** in both builds: the low-profile card clamp bar and a hood over the Intel NVMe card in one part (it replaced `P06b`). Print it standing on the clamp bar's panel face, 168 mm tall, with no supports: the walls stand up and the chimney ramp is a 45° overhang. Use a hardened nozzle, dry filament and the enclosed printer, 0.2 mm layers, 3 walls, 100 % infill in the bar (the hood walls are only 1.6–2 mm thick, so they print solid anyway). Press an M3 nyloc into each of the bar's two hex pockets. PETG and PETG-GF are not allowed for this part: it sits in the card's exhaust, about 70 °C at full load (`print_heat_margin_P09`).

**Glass-filled PETG, where and why:** PETG-GF creeps less and holds its size better than PETG, so use it where a screw clamps the plastic (the card clamps: plain PETG slowly relaxes under the screw and the cards loosen). It needs a **hardened-steel nozzle** (0.4 mm minimum, 0.6 mm is easier) because the glass wears a brass nozzle quickly; dry it first and use the filament maker's temperatures. It is also more brittle than PETG. It is **not** a substitute for the metal: GF-PETG is roughly 1/15 as stiff as aluminium, creeps under constant load at 50–60 °C, and cannot carry the chassis bond. The rails, posts, stiffeners, clip angles, dividers and backplane clips stay metal. The backplane clips also have to fit a 2.8 mm gap between the boards, too tight for a printed tongue. `build_all.py` checks every printed part's heat margin against plain PETG (`print_heat_margin_*`, `PRINT_*` in `params.py`), so a part specified in GF still works if you print it in PETG.

**Tools worth printing (PLA+, they never go in the chassis):** a lance-tab bending jig that slips over a divider row and levers each tab to 90°, and a fold block (a 30 mm wide bar) to push long perforated folds over evenly.

## 2. Folding on the perforated lines (no brake)

Every panel bend has a row of 6 × 1.5 mm slots with 4 mm bridges on its bend centre line, so the sheet folds exactly there. `cut/bend_table.csv` lists every fold in order.

1. **Long folds (floor, lid, band, fan wall, roof, rear panel, PSU cage):** clamp the blank between two lengths of angle, with the angle edge on the **base-side edge of the slot row** (the column `clamp_edge_from_flange_edge_mm` gives the same line measured from the flange edge). Clamp every ~100 mm. Fold the flange over with the printed fold block or a hardwood board, working along the length in 2–3 passes. Overbend about 2° for spring-back.
2. **4 mm lips (skins, lid front):** too short to clamp and fold by hand; use the hand seamer along the slot row, working in from one end.
3. **Lanced tabs (dividers, rows 1 and 2 only):** the red LANCE layer is an open U-cut. Bend each tab 90° with the printed jig, toward +n (TAB_+N) or −n (TAB_-N), hinging where the cut legs end. The cut is drawn so the tab's **top face** lands on the row height for an inside radius of about t; keep the bend tight and consistent. Check every row with a straightedge, because the tray rails ride on them.
4. **Small parts (S15 clips):** fold in a vise with smooth jaws. (The card clamps are printed since Rev C.3.)
5. **Locating tabs** (fan wall, PSU divider bottom) stay **straight**. The divider top and bottom tabs and the PSU divider top tongues are folded, and only at assembly.
6. **Divider front edges** are single 1/64 sheet with no hem: a hem would use up the 0.23 mm tray clearance. Deburr them and round them with a fine file. Handle the 1/64 dividers flat until they are slotted in; they kink easily.

Order: lanced tabs → short folds → long folds. Corner reliefs (round) and bend reliefs (1.5 mm notches) are already cut.

## 3. Waterjet (OMAX 2652)

- The [generated waterjet run list](cut/waterjet_runs.csv) gives the stock gauge and DXF for each job. It lists both fit runs first. Use the files from [cut/waterjet](cut/waterjet/).
  - Mark the lower-left datum and squaring edges on sheets 3 and 4. Their RUN 1 files cut only the fit coupons. The reserved blocks are 570 × 164 mm on sheet 3 and 450 × 51 mm on sheet 4.
  - After fit approval, run the production files for sheets 1 and 2 and the RUN 2 files for sheets 3 and 4. Re-register each partially cut sheet on its own original datum. Both RUN 2 files mark their reserved block on `LABEL_NO_CUT`. Use individual part DXFs under `cut/waterjet/` for recuts. The annotated drawings directly under `cut/` include bend lines and are reference drawings only.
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
  - every tab has a 1.6 mm slot that holds one face of the tab to 0.1 mm (alternating along each row) and 0.4 mm at each end.
- **Mating holes are all cut**, so no drilling of sheet at assembly. Holes on folded flanges are 3.4 × 4.2 slots across the fold (bend tolerance ±0.4); the part they land on has the round hole that sets the position. Exception: the motherboard standoff holes (M02), until their positions are entered in `params.MB_HOLES`. After that the floor holes are cut too.
- **Angle:** `cut/angle_cut_list.csv` / `angle_stock_layout.csv` (2 × 8 ft bars). Buy **aluminium** angle (6061/6063): it saws, drills and taps far more easily than steel, and only two taps are needed (M3 and M4; `reports/fabrication_ops.csv` lists every operation). Buy **aluminium** angle (6061/6063): it saws, drills and taps far more easily than steel, and only two taps are needed (M3 and M4; `reports/fabrication_ops.csv` lists every operation). Drill and tap the angle **through the waterjet holes** in the skins and lid: clamp, spot through with a 3.4 transfer punch, drill 2.5, tap M3.

## 4. Fastening: screw version (default)

`shopping_list_screw_version.csv` is the complete purchase list. `fastening_schedule.csv` lists every joint: T01–T03 tab-locked, J01–J19 screwed. Every head and nut was checked for clearance on the solids (`reports/checks.json` → `assembly`).

| Joint type | Hardware | Notes |
|---|---|---|
| **Tab-and-slot (T01–T03): dividers, fan wall, PSU divider** | none | Divider bottom tabs pass through the floor and fold flat under it; divider top tabs pass through the roof and fold flat (pliers). Fan-wall and PSU-divider bottom tabs sit flush in floor slots; the PSU divider's top tongues fold over the PSU cage. The waterjet sets the lane width, so no spacer is needed |
| Floor flanges, rear panel, PSU cage to the skins (J01, J09, J10) | **M3 × 5 button + 7 mm washer + plain M3 nut + blue threadlocker** (Rev C.3: the only button length on sheet joints; a 6 mm tip would reach the outer dividers) | Head outside, nut and washer inside over the flange slot |
| Band to roof (J07) | M3 × 6 wafer under the roof + washer + nut, one beside each divider | The bay hangs from these. Top flange ends: M3 × 4 button into the tapped rail |
| Sheet to angle (skins to rails and posts) | **M3 × 5 button into a tapped hole** (2.5 mm drill, M3 tap); it still engages the full 3.2 mm leg | The lid uses wafer heads, below |
| Standoffs (J17) | **M3 × 8 F-F**, M3 × 4 wafer (≤ 1.0 mm head) from below | Holes cut from `params.MB_HOLES` (M02); until then a paper template |
| PSU skids (P05, Rev C.2) | **None.** Four printed PETG skids, each with two pegs that drop into the floor holes; the PSU on top holds them down | Replaces the 16 stacked sheet strips, 8 screws and 8 low nuts of J18 |
| PCIe card clamps (J19, Rev C.3) and the P09 LP clamp-duct (Rev C.5) | **M3 × 8 button from outside**, M3 nyloc pressed into the printed bar's hex pocket | No wrench is needed behind the cards; replaces the folded S16 strips. P09 uses the two screws P06b had, so the screw count is unchanged |
| Backplane clips (J16) | **M3 × 4 wafer into the tapped post**, from the front | Each row's screws are driven before the board above drops in (§5 step 3); the bottom board stands on the floor (on Kapton) because with the OEM trays there is no room under it for a seat; lipless S15b seats come back only if M19 shows the drive sits higher (`params.BP0_ON_FLOOR`) |
| Clip angles (J13) | Bridge-end clips: M3 × 8 button + nyloc to the skin (kept below the lid's side flange), M4 × 10 + nyloc to the A04 web, M4 × 6 into the tapped A03; post feet: M4 to the post, M3 × 4 wafer from below + nut | |
| Fan wall to posts (J14) | M4 × 10 + nyloc | |
| Lid (J11, J12) | **M3 × 6 wafer (head ≤ 1.0 mm)** into tapped rails, A04, A03 and its own stiffeners; speed nuts on the fan-wall top flange | Removable. Wafer heads keep the chassis inside 3U |
| Rack ears (J15, J15b) | 2 × M4 × 8 flat head into the tapped front rail (Rev C.2: was M5, one tap size less); 3 × M4 × **8** flat head through the skin + washer + DIN 439 low nut inside (a 10 mm screw reaches the tray path) | Countersink the ear leg (90°) so every head is flush: anything proud of the leg goes past the 450 mm rack opening. The M4 nuts are only reachable before the bay goes in |
| Rear panel top (J20) | 3 × M3 × 5 button into the tapped A03 web | After A03 |

Rules for 0.8 mm sheet: washer under every nut that sits on a slot; tighten snug (about 0.5 N·m for M3). The **rivet alternative** (same holes, 1/8 in dome blind rivets + backup washers) only covers J01/J07/J09/J10; set `FASTENING = "rivet"` for that shopping list.

## 5. Assembly sequence

This is the exact sequence `assembly_check.py` simulates, from the bare floor up (every part moved in along its real direction, see `reports/checks.json`). **Rev C.3 order:** all work under the floor happens while the chassis is light. The standoffs go on the bare floor first, and the fan wall goes in before the dividers, so every under-floor tab is folded in **one** tip of the chassis (step 4). The loaded chassis is never turned over.

0. **Standoffs on the bare floor:** lay the floor flat, upside down. Drill the standoff holes from the paper template if M02 is still open (much easier in a flat sheet than in the box), then screw the 15 M3 × 8 standoffs on from below (J17, M3 × 4 wafer).

1. **Floor and skins:**
   - fold the floor's two side flanges and the skins' 4 mm lips;
   - screw the floor to the skins (J01: 8 a side);
   - screw the skin posts A06/A07 on (J04, tapped);
   - countersink both rack ears and fit them with the three lower M4 bolts each (J15b), nuts and washers inside the skin; the upper M4 screws go in later, with the rails;
   - square the box so the diagonals agree within 1 mm.
2. **Backplane frame:**
   - bolt the four A05 posts to the A04 bridge (2 × M4 each);
   - fit the A04 end clips (A11) to the skins;
   - fit the post foot clips to the floor (M3 wafer from below, nut on the clip; lift the front onto blocks, the box is still light).
3. **Backplanes, row by row, from the front (the bay is still empty):**
   1. fit the insulating pads (notched at each clip);
   2. stand board 0 on the floor on Kapton tape, shimmed with G10 to its design height (PT01 shim reading); the build prints S15b seats instead only if `BP0_ON_FLOOR` turns false after M19. Put Kapton on every S15 clip face that touches a board;
   3. square board 0 against its posts;
   4. slide the next four S15 Z-clips in over board 0: tongue on its top edge, lip down in front of it, base standing up behind where board 1 will go. Screw them from the front **now**: once board 1 is in, the screws are hidden behind it;
   5. lower board 1 onto their tongues; repeat for board 2, then the top clips;
   6. set each board's height with a drive mated (the clip slots give ±1.3 mm) before tightening; this means mating a drive by hand from the front before the dividers go in;
   7. screw the 815TQ corner hole to the left end post with an insulating shoulder washer.
4. **Fan wall, then dividers (one tip for both):**
   - **lay the backplane power and SATA cables first** (§6): the wall's cable passes are slots open at the floor, so the wall drops over the cables. Fit edge grommet on every pass;
   - lower the fan wall so its bottom tabs drop into the floor slots, bolt it to the fan posts (J14, M4), and lower the fans in behind it, screwed on from the front, airflow arrows rearward;
   - lower all five dividers so their bottom tabs pass through the floor slots. Rows 1–2 ledge tabs must already be bent;
   - stand the chassis on its rear end (or lift the front onto blocks) **once**, and fold every bottom tab flat under the floor with pliers: the dividers' (alternating the fold direction along each divider) and the fan wall's (they carry the floor at the fan wall). Fold length 4 mm.
5. **Roof:** lower it over the dividers' top tabs (they pass through its slots), then fold every top tab flat with pliers (fold length 4 mm). Screw its two 12 mm side flanges to the skins (J21: 3 a side, M3 × 5 button outside, nut inside). The bay now hangs from the skins as well as from the band.
6. **Front band** onto the roof (J07 bottom: 5 screws, one beside each divider), then the **front top rails A01** (lowered over the band's top flange; J03, tapped; the two band-top screws are **M3 × 4**, a 6 mm one reaches the lid), the upper **rack ear** screws (J15, M4 flat head), and the **control bracket** behind the band (drill the control holes through both together). *Printed option:* the P08 bracket has its holes printed, so nothing is drilled; press the LEDs into it first (`variants/printed/README.md`).
7. *(Fan wall: moved into step 4 in Rev C.3.)*
8. **PSU bay:**
   1. drop the four printed skids (P05) in, pegs into their floor holes (no screws);
   2. lower the PSU divider S13 and the right-bay guide S18 into their floor slots;
   3. lower the PSU cage top S14 over both parts' tongues and fold them flat;
   4. screw S14's side flange to the skin (J10).

   *Printed option:* steps 1–4 are one part. Drop an M3 nut into each slot on top of the printed P07 cage, lower it in until its pegs drop into the floor holes, and drive two M3 × 5 through the right skin (J10). Then meter each PSU case to the chassis, under 0.1 Ω (`variants/printed/README.md`).
9. **Rear panel** S06 to the skin flanges (J09). Put an internal-tooth washer under one screw head: that is the chassis bond.
10. **Motherboard:**
    1. (the standoffs are already on the floor, step 0);
    2. lower the board 6 mm forward of its seat, slide it back into the I/O cut-outs, and screw it down. It passes the skin lips with only 1.2–1.6 mm a side: spring the skins apart with a temporary spreader (a 445 mm stick) while lowering it;
    3. fit the risers, cards and DIMMs. The Intel NVMe card goes in the low-profile riser: see *NVMe card* below;
    4. drop the printed card clamps (P06) in behind the board edge, over the card brackets, and screw them from outside (J19);
    5. lower the P09 clamp-duct over the NVMe card and screw its bar from outside (J19, the same two holes).

    **NVMe card in the low-profile slot (Rev C.5).** The Intel SSD 750 1.2 TB add-in card (SSDPEDMW012T4, HHHL, PCIe x4, 22 W) goes in the x8 slot of the RSC-R1UW-E8R. On this 1U riser it lies flat, with its bracket in the low-profile window above COM/VGA and its length running forward from the rear panel. The HBA has its own slot, so this one is free.
    1. **Bracket.** The card needs its **low-profile** bracket (79.2 mm). Intel ships both heights. If yours only has the full-height one, buy the Intel low-profile bracket for the P3x00 add-in card (two screws into the card; keep the screws), or put the card in a free full-height slot on the left riser instead. The full-height bracket fits that window and its P06 clamps, but the card then has no hood and gets less air.
    2. **Seat the card** in the riser slot with the bracket against the inside of the LP window. The bracket's foot end is on the right, seen from the front, where the P09 bar goes. Note whether the heatsink faces up or down, and where the foot ends (M22).
    3. **Lower P09** from above: the hood over the card, its right wall beside the card's top edge, the bar onto the bracket's foot end and the two LP holes. The hood is 1 mm clear of the card's envelope. Look along the card from the front: nothing may touch the heatsink, and the riser must stay under the roof (M09). Drive the two M3 × 8 buttons from outside into the nylocs (J19).
    4. **Check** that the card doesn't rock in its slot. An HHHL card needs no support at its far end: it is held by its connector and its clamped bracket, as in the factory 1U. The riser itself gets the A12 support at fit-up (M09).
11. **Rear top rail A03** with its clips; screw the rear panel's top edge to it (J20, 3 × M3, tapped).
12. Coolers, then the **PSUs** slid in from the rear over the skids until their card edges seat in the board's PSU connectors (the connector is the stop: push gently, the board is on standoffs). A seated PSU stands about 15 mm out of the rear panel (`PSU_REAR_PROUD`, M11). Then wiring (§6).
13. **Lid assembly:** screw the three A02 stiffeners under the lid (J12), lower the lid, and screw it down (rails, A04, A03, fan-wall speed nuts). Use the wafer-head screws for both: button heads would put the chassis over 3U.
14. **Drive trays (Supermicro):** handle open, slide in, close until the red release clicks. Row 0 runs on the floor; rows 1–2 run on the lanced tabs. **Never leave a lane empty:** put an empty tray in it. It keeps the thin divider from bowing away from the next tray's hook and stops air bypassing the drives.

## 6. Wiring

### Front panel — JF1 (manual MNL-1689 p. 2-21)

JF1 sits at the board's **front-left** corner and the panel is at the right, so the harness is about 0.9–1.0 m: from JF1 through the left fan-wall pass, behind the backplanes, up the right end and over the roof to the control bracket (13.9 mm under the A04 bridge). Mock the route with string before buying the cable.

JF1 is a 2 × 10 header. Its signals are Power button, Reset button, Power LED, HDD LED, NIC1 link/activity LED, NIC2 link/activity LED, OH/Fan-fail/PWR-fail LED, blue UID LED cathode, NMI, 3.3 V, 3.3 V standby and grounds. **Take pin numbers from the JF1 figure on p. 2-21 and confirm the 3.3 V pins with a meter before connecting anything.** The text extraction of the manual used for this design does not reliably preserve pin order.

| Panel item | JF1 signal | Notes |
|---|---|---|
| PWR 12 mm button | Power button ↔ GND | Momentary NO |
| RST 7 mm button (recessed) | Reset ↔ GND | Momentary NO |
| UID 7 mm button | **not on JF1**: wire it to the JUIDB2 header (or leave it out and use the BMC's identify) | JF1 has no UID switch pin |
| LED PWR / HDD / NIC1 / NIC2 | anode → 3.3 V pin, cathode → signal | Active low, **one signal per LED** (NIC1 and NIC2 are separate pins). Measure each pin's supply first; 330 Ω for green on 5 V, less on 3.3 V |
| LED INFO (red) | OH / Fan fail / PWR fail | |
| LED UID (blue) | UID LED blue cathode | 47–68 Ω: at 330 Ω a blue LED on 3.3 V is barely lit |

### Front USB — header USB3/4

**Check the header on your board before buying the cable.** The manual's pin table lists a 2 × 5 USB 2.0 pinout (1/6 +5 V, 2/7 D−, 3/8 D+, 4/9 GND, 5 NC), but the board photo shows a blue 20-pin USB 3.0 header (about 23 mm long) at u ≈ 102, v ≈ 210, under the lower full-height card. A straight plug there hits the card: use a low-profile right-angle cable, or go without front USB when both full-height cards are fitted.

### Drives (12 bays, three 815TQ)

| Row | Host | Notes |
|---|---|---|
| 1 (bottom) and 2 | AOC-S3108L-H8IR: 2 × SFF-8643 → **forward** breakout to 4 × SATA each | One host port per backplane |
| 3 (top) | Onboard I-SATA0–3 (Intel PCH) | Or S-SATA0–3 (SCU). Enable hot-plug in BIOS |

The board has 10 onboard SATA ports (I-SATA0–5, S-SATA0–3) if the HBA is removed. Label the rows 0–3, 4–7 and 8–11 and verify them in the OS before trusting data.

### Backplane power

The board has four storage-backplane power connectors (JPW19/21/22/23). They are **8-pin**, and Supermicro doesn't publish their pinout. Each 815TQ takes a 4-pin peripheral input (JP10: +12 V, GND, GND, +5 V). Use only the genuine **CBL-PWEX-0650** (8-pin to 4-pin); a generic 8-pin cable can put 12 V on the 5 V pin. **Meter every JPW before plugging anything in.** Drives on the onboard SATA ports spin up together (8–10 A per backplane at 12 V): check the cable rating, and on the HBA enable staggered spin-up.

The onboard I-SATA0~3 and S-SATA0~3 are 4-lane connectors, not single ports: use forward breakouts **with the SGPIO sideband lead** to the backplane (I-SGPIO2 → JP51), or the 815TQ fault LEDs won't work.

Bond check: with everything screwed down, standoffs to chassis and chassis to PSU earth must read under 0.1 Ω. Waterjet-cut, oiled steel doesn't bond through tabs or skids; the internal-tooth washer on J09 and the PSU-cage screw are the intended bond.

### Fans

FAN1–FAN8 are 4-pin PWM headers. Connect each wall fan and each cooler fan to its own header. Supermicro BMC default lower thresholds are set for high-RPM server fans: set them with `ipmitool sensor thresh FANx lower 200 300 350` (thresholds at 100/200/300 never alarm before a stalled fan matters).

The BMC controls fans from CPU temperature only; it doesn't see drive temperatures. Run the fans in Full mode, or let a script (smfc, or the management hub's agent) set the duty from the hottest drive. The NF-A12x25 run near stall against this chassis (about 32 CFM total at 100 %, thermal review T1); the NF-F12 industrialPPC-3000 PWM in the same frame moves about 59 CFM here.

## 7. Commissioning

1. With the system unpowered, check for continuity from the standoffs to the chassis and from the chassis to PSU earth.
2. Measure cooler-top-to-lid clearance with the lid screwed down. The design target is ≥ 1.5 mm (nominal 1.8 mm with the assumed stack).
3. Check each bay: insert, close the handle, check detection, open, then hot-remove while the drive is idle.
4. Log CPU, DIMM, HDD and HBA temperatures under combined load for 1 h, with the lid on and in the rack. Log **every row**: the middle and bottom rows run hottest (the three stacked backplanes block about 87 % of the bay; the airflow estimate gives row 1 ≈ 44 °C at 100 % fan and ≈ 58 °C at 50 %). HDDs should stay under 45 °C. If they don't: empty trays in every unused lane, a printed strip blanking the band grille above the bay (it bypasses about a third of the air), foam on the fan-wall top flange, then the faster fans.
5. **NVMe card:** read its temperature (`nvme smart-log /dev/nvme0`) at idle, then after a 10-minute sequential write (for example `fio` with 128 KiB blocks at queue depth 32), lid on. The SSD 750 spec rates the card for 0–55 °C ambient "with certain airflow" and gives no figure; Intel asks 300 LFM at 55 °C for the same board sold as the DC P3700. The P09 hood is estimated to give about 110 LFM with the NF-A12x25 fans and about 200 LFM with the NF-F12 iPPC-3000 (`reports/checks.json` → `nvme_airflow`; ±40 %). Under sustained writes the card may reach its warning temperature and throttle itself (smart-log counts the time). If it does, fit the faster fans first; the next step is a 40 mm fan at the hood mouth (a later P09 revision).
