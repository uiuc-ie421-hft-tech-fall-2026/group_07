# Rev C build plan

**Decided 2026-11-14:** perforated fold lines (no brake) + the simplified design (flat floor, tab-and-slot bay, fewer screws) = **Rev C.1**, now implemented in `params.py` / `chassis.py`. Section 3 below was the recommendation; where the implementation differs, the bullet says so. `BUILD.md` is the build instruction; this file keeps the reasoning and the review. Sections 1–3 are the 2026-11-14 reasoning and their counts predate Rev C.1 (hats, 72 tabs, a brake); they are kept as history. The 2026-11-17 design review is `REVIEW_2026-11-17.md`.

---

## 1. How much bending Rev C needs today

Counted from the flat patterns (`chassis.sheet_parts()` + hats + small parts):

| Group | Parts | Bends | Why it is hard by hand |
|---|---|---|---|
| Long panel flanges | floor (691 mm ×2, 441 ×2), lid (672 ×2, 441), band, fan wall, roof, skins, rear panel, PSU cage | 32 | Long bends must stay straight. The 4–4.6 mm flanges (skin lip, lid front, floor front/rear) are too short to clamp and fold cleanly. |
| Deck hats S02 | 14 strips × 433 mm | **56** | Each strip needs 4 bends only 3.8 mm apart, which needs a forming die. This is the hardest group. |
| Lanced ledge tabs | 5 dividers | 72 tabs | Each tab is 2.2 mm × 14 mm and has to be at exactly 90°, because the sleds ride on them. |
| Small parts | S15 clips ×16, S13 tongues (S16 clamps printed since Rev C.3) | 34 | Bends only a few mm apart on 12–51 mm parts. |

Total: about 130 bends plus 72 tabs. The hats also bring 252 floor screws and nuts (J02).

## 2. Options

| Option | What it is | Accuracy | Effort / cost | Keeps the OEM look |
|---|---|---|---|---|
| **A. Bench box-and-pan brake** | 30 in (762 mm) or 36 in brake. 1/32 in (0.79 mm) is thinner than the 20 ga (0.91 mm) mild-steel rating of most of these brakes. The longest bend is 691 mm. | ±0.2–0.3 mm, repeatable | A tool purchase of a few hundred dollars. Each bend takes about a minute. Cannot do the hats or flanges under about 6 mm. | yes |
| **B. Perforated fold lines** (no brake) | The waterjet cuts a row of slots along each bend line, so the sheet folds by hand along that exact line (angle clamp or hand seamer). Hobby guides suggest holes and spacing no smaller than the sheet thickness. | Line position is exact (waterjet); angle ±2° | Free. Each bend is weaker, and holes along bend lines show. | mostly |
| **C. Flat-pack** (no bends) | Every sheet part stays flat. Corners and edges become 3/4 in angle, with tab-and-slot location. | Set by the waterjet + hand drilling of the angle | About +2 angle bars, many more tapped holes, heavier | less (looks home-built) |
| **D. Outsource the forming** | A cut-and-bend service (SendCutSend lists 0.030 in A1008 mild steel with bending). | Best | Shipping and cost. Their minimum flange still rules out the hats and the 4 mm flanges. | yes |
| **E. Forming die for the hats** | Punch-and-die bar pair pressed in a vise or press | OK after tuning | Making the die, then 56 bends | yes |

## 3. Chosen: B (perforated folds) + a simpler design ("Rev C.1")

No brake. Every panel bend is a perforated fold line, and the parts a die would need were designed out. **Implemented differences from the recommendation:** no bottom angles (the floor keeps its two 12 mm side flanges, now perforated); the board sits on M3 × 8 standoffs; the 4 mm lips stay and use a hand seamer; dividers, fan wall and PSU divider are tab-and-slot with **no screws**; row 0 sleds slide on the floor, so that row needs no lanced tabs.

1. **Drop the hats: flat floor, like the OEM.**
   - The floor becomes a flat 1/32 sheet.
   - Two 3/4 in angles run along the bottom of the side skins. They replace the floor's 691 mm side flanges and stiffen its long edges. (The legs end at x = 3.97 and z = 3.97, which clears lane 0 (x ≥ 6.3), the bottom sleds (z ≥ 7.3) and the board edge (x 5.6 at z ≥ 8.8).)
   - The motherboard sits on M3 × 8 F-F standoffs screwed from below (M3 wafer heads, ≤1 mm under the floor). The board drops 0.56 mm, which raises the cooler-to-lid clearance from 1.85 to 2.41 mm.
   - The PSUs drop by the same 0.56 mm and ride on flat skids: 4 stacked waterjet strips, plus the right bottom angle (Rev C.2: one printed PETG skid per PSU side instead, pegged into the floor, no screws).
   - Dividers, backplane posts and the fan-wall foot screw to the floor instead of to hat crowns. No access holes are needed.
   - **Cost:** estimated motherboard-zone sag is about 1.4 mm under 40 N (floor + board, counted as separate plates, so this is the pessimistic case). With hats it was 0.2 mm. A 1.4 mm sag across 430 mm bends the board by about 60 µε, harmless for a PCB, but the floor will feel softer than the OEM's 1.2 mm embossed pan.
   - **Gain:** minus 56 bends, minus 252 screws and nuts, minus 15 access holes, and no hat orientation to get wrong.
2. **Every brake flange ≥ 6 mm, or done with a hand seamer.**
   - The skin lip has to stay 4 mm, because a 6 mm lip would stop the 431.8 mm board from dropping in. Do it with a hand seamer.
   - The lid front flange goes from 4 to 6 mm; it only covers the band.
3. **Lanced ledge tabs: keep them, and print a bending jig in PLA.** The jig slips over a divider row and levers each tab to exactly 90°. It is a tool, so the in-chassis thermal concern doesn't apply.
4. **Small parts:**
   - The S15 clips are formed with the seamer or in a vise; their bends are 3–10 mm apart. The card clamps are printed (Rev C.3).
   - Printing the S15 backplane clips was considered and dropped (Rev C.3): their tongue sits in the 2.8 mm gap between stacked boards, too tight for a printed tongue of useful strength.

**Result:** about 70 bends, all on the brake or seamer, plus the 72 tabs with the jig. One more 8 ft angle bar for the bottom rails.

**If you'd rather not buy a brake:** take the same Rev C.1 design and make its fold lines perforated (option B). The parts stay identical; only the bend lines become slot rows.

## 4. Build plan

Steps marked **gate** must pass before anything after them starts.

| # | Phase | What | Who / where | Output |
|---|---|---|---|---|
| 0 | Design baseline | Rev C.2 uses the perforated folds chosen for Rev C.1, OEM drive trays and four printed PSU skids. | project | [Current design](README.md) |
| 1 | CAD update (**done 2026-11-14**) | Implement Rev C.1 (flat floor, bottom angles, 6 mm flanges, jig). Clear the open waterjet findings. Rerun `build_all.py`: re-nest with the 12.7 mm edge margin and spacing, write waterjet DXFs per part and per sheet, bend table, full assembly check with backplanes before the bay. | me | cut-ready files, checks.json |
| 2 | **Measure** (gate for the parts they affect) | M02 board holes (floor standoff holes), M05/M06 backplane and mating depth (posts, slot range), M11 PSU latch (S14), M12 rear I/O (S06), M13 actual sheet thickness | you, with the hardware | measurements.csv filled |
| 3 | **Test cut** (gate) | Complete the PT06 board check and the tray and backplane measurements, then cut both gauge-specific RUN 1 files. Check bends, tabs, kerf and actual tray-to-backplane mating. | you | [Fit-test results](fit-test/FIT_TEST.md) |
| 4 | Buy | Sheet per the re-nest, angle bars, hardware from `shopping_list_screw_version.csv`, hand seamer, M3/M4 taps (Rev C.2), 90° countersink, third 815TQ | you | parts on the bench |
| 5 | Waterjet | Kerf compensation on; small parts micro-tabbed; weights or a sacrificial backer so 0.8 mm sheet doesn't flutter; check the first part of every sheet. **Dry and oil the parts the same day:** waterjet-cut mild steel flash-rusts. | you | ~25 flat parts |
| 6 | Finish | Deburr every edge (the divider fronts most of all). Optional paint or primer: mask the screw lands and standoff seats so the chassis stays grounded. | you | |
| 7 | Form | Follow `cut/bend_table.csv` in order: tabs, then short flanges, then long flanges. Check each flange after bending. | you | formed parts |
| 8 | Angle | Saw to the cut list. Drill and tap by transferring through the waterjet holes in the skins and lid (spot through, drill 2.5, tap M3). | you | frame parts |
| 9 | Print | Print four PETG PSU skids and three PETG-GF card clamps (hardened nozzle; PETG accepted). Use the OEM Supermicro trays in the drive bays. | you | Seven parts |
| 10 | **Dry fit** (gate) | Floor, skins, bottom and top rails, posts, a few dividers. Check the diagonals (≤1 mm) and that one sled slides in each test lane. | you | |
| 11 | Assemble | Verified order: frame → backplanes + clips (row by row, from the front) → bay (dividers, roof, band slide in from the front) → fan wall/fans → PSU bay → rear panel → board → cards/DIMMs → rear rail → coolers → PSUs → lid → sleds | you | chassis |
| 12 | Wire | JF1, USB, backplane power, SATA, fans (BUILD.md §6) | you | |
| 13 | Commission | Continuity standoffs↔chassis↔PSU earth; power-on; all 12 bays hot-swap; 1 h full-load thermal soak (CPU, drives); lid on/off, rack slide | you | sign-off |

## 5. Review: findings and where each stands (after the Rev C.1 rebuild, 2026-11-14)

| # | Finding | Severity | Status |
|---|---|---|---|
| R1 | The old `cut/` DXFs had the 1.4 mm bend-line error. | blocker | **Fixed.** Regenerated. The OMAX files are in `cut/waterjet/` (no bend lines); `cut/*.dxf` are reference drawings only. |
| R2 | 20 waterjet design-rule findings (rear panel webs, band holes near a bend, fan wall). | blocker | **Fixed: 0 findings** on all 27 flats. Close windows were merged (PSU pair, LAN pair, D-sub shells with their jackscrew holes), the LP clamp hole was moved 1.5 mm, and the fan-wall foot flange was replaced by tabs. |
| R3 | The backplane clip screws couldn't be reached in the old build order. | high | **Fixed and simulated.** Z-clips are screwed from the front before the board above drops in. The bottom row uses lipless seats, because a lip would hit the SATA housings. |
| R4 | Corrosion of waterjet-cut mild steel. | high | In BUILD.md §3 (dry and oil the same day) and on the shopping list. Paint stays optional. |
| R5 | The sheet purchase predated the clamp margin and spacing. | high | **Resolved: 3 × 24×36 still fits**, with a 12.7 mm margin and about 16 mm between parts ($110.94), because the hats are gone. |
| R6 | The new joints hadn't been through the clearance check. | medium | **Done:** 148 envelopes, 0 conflicts. This check moved the floor screws off the fan wall and the clip skin screws under the lid flange. |
| R7 | The lane width wasn't fixed by the holes. | medium | **Fixed 2026-11-17 (V03):** the dividers sit in 1.6 mm waterjet slots that alternate which tab face they hold to 0.1 mm, so each divider is located to about ±0.23 mm with cut tolerance (centred slots allowed ±0.40). |
| R8 | Backplane-to-drive height stack-up. | medium | Open, set at fit-up: the clip slot gives ±1.3 mm, so set each board with a drive mated before tightening. |
| R9 | The flat floor is softer. | accepted | About 1.3 mm sag and 45 µε in the board (checked in `checks.json`). |
| R10 | The proprietary interfaces are estimates. | gate | Open (M01–M17). Standoff holes still come from the M02 template. |
| R11 | Thin-sheet waterjet handling. | medium | 4 small parts are flagged for micro-tabs; use weights or a backer (BUILD.md §3). |
| R12 | Kerf and K-factor are estimates. | medium | Open. Use the sheet 3 (1/32) and sheet 4 (1/64) RUN 1 coupons to measure each gauge. See the [current cut sequence](BUILD.md#3-waterjet-omax-2652). |
| R13 | Sharp edges along the sled path. | low | BUILD.md §2 (deburr and round the divider fronts). |
| R14 | Every backplane is held in front only at its top edge (all rows, not only row 0; V04). | medium | Open until M06 gives the board's mounting holes: then one screw per board through them. Meanwhile check that pulling a drive doesn't drag its board forward (FIT_TEST §6). |
| R15 | **New:** perforated folds keep only 40 % of the metal on the fold line. | low | Fine for these flanges. Don't lift the chassis by a flange; fold the T05 coupon first to check that it doesn't crack. |
| R16 | Bay floor front unsupported; old bay-box check modelled a beam that did not exist (V01). | high | **Fixed 2026-11-17:** divider bottom tabs fold under the floor, the front top tab sits behind the band flange and J07 has a screw beside each divider, so the bay hangs from the band. New hand checks replace the old one. Shelf or rails still recommended (M17). |
| R17 | Ledge tabs came out 0.3–0.8 mm high (V02). | high | **Fixed 2026-11-17:** lances drawn for the tab top, reach 2.5; `LANCE_R` measured on the fit test. |
| R18 | Over 3U with the lid screw heads (V05). | medium | **Fixed 2026-11-17:** H = 131.35 and wafer lid screws: 133.35 over the heads. |
| R19 | Rack ears held by 2 × M5 at the top only; heads past the rack opening (V06). | medium | **Fixed 2026-11-17:** 3 more M4 per ear through the skin, all heads countersunk flush. Rails / shelf still M17. |
| R20 | Rear panel top edge not fastened (V07). | medium | **Fixed 2026-11-17:** J20, 3 × M3 into the tapped A03 web. |
