# X10DRU-XLL 3U chassis: working instructions and handoff

Status snapshot: 2026-12-16 (Rev C.5 adds the Intel NVMe card in the LP slot; see the first handoff below). 2026-12-09: Rev C.2 uses OEM trays, four printed PSU skids, and separate 1/32 and 1/64 steel nests. Use `revC/cut/waterjet_runs.csv` for the six jobs and `revC/fit-test/FIT_TEST.md` for the fit sequence. Both coupon keep-outs are pinned. Production cutting is on hold pending physical measurements. Update this document when the component revisions,
integration state, or validation results change. This file applies to this chassis
directory; the surrounding IE421 FA26 repository contains unrelated work.

## Handoff 2026-12-16: Rev C.5, Intel NVMe card in the low-profile slot

User: "I can put the 1.2 TB Intel card into a riser"; they asked for a bracket for it. Done on branch
`claude/nvme-bracket` (not committed). What changed and why:

- **Slot: the RSC-R1UW-E8R low-profile x8 slot.** The card is an Intel SSD 750 1.2 TB add-in card (SSDPEDMW012T4),
  HHHL and x4. It enumerates live at 82:00.0, a CPU2 root port, and Supermicro QRG-1702 routes the LP x8 slot from
  CPU2. Which brackets it has is still open (M22). The SYS-1028UX-CR-LL1 page lists the HBA in its
  own "SAS3 integrated" slot, so the LP slot is free. On the 1U riser the card lies flat: the LP window (68.86 wide) is
  its 68.9 height. The FH slots were the alternative. They take a card with only its full-height bracket, but they get
  no hood and less air.
- **Model:** `NVME_CARD` holds Intel's published envelope (SSD 750 spec 332059 fig. 3-2, the same drawing as the P3700's
  330566: 167.65 long, 68.90 high, 14.47 / 2.67 component envelope, 56.15 heatsink; 22 W, 195 g). The 750 spec gives
  no airflow; 300 LFM is the P3700's figure for the same board ([EST]). `NVME_HS_UP` is HOLD: the envelope is the same either
  way. The LP riser is a HOLD envelope (`RISER_LP`, M09). The old generic LP card envelope is gone; `PCIe_card_envelopes`
  now holds the two FH cards.
- **Retention: `P09_LP_clamp_duct`** replaces `P06b`. It has the same clamp bar on the same S06 holes and the same J19
  screws, so the counts stay at 155 screws, 15 hardware items and 62 tapped holes; all three limits are still at their
  maximum. A **hood** is printed onto the bar: a roof 1 mm over the card from its front end to the panel, a right wall beside
  its top edge, and a 45° chimney over the two vent rows above the window. It is PA612-CF in both builds (service 70 °C).
  No far-end support: an HHHL card is held by its connector and clamped bracket, as in the factory 1U. The riser still
  needs the A12 support at fit-up (M09). No adapter is designed: with only the full-height bracket, buy Intel's LP
  bracket or use a FH slot (BUILD.md §5 step 10).
- **Checks (16 new, all pass, metal and printed):** bracket over the LP window and under the clamp bar; card clearance
  to the coolers, FH cards, FH clamps, board and rear ports, DIMMs, PSUs and the lid/rear rail; hood to card, riser and
  neighbours; nothing in the 25 mm ahead of the hood mouth; hood exit-to-inlet area ≥ 0.45 (0.51; T7's open zone is
  ~0.24); `print_heat_margin_P09`. The airflow estimate is in `checks.json` → `nvme_airflow`: about 110 LFM with the
  NF-A12x25 fans and 200 with the NF-F12, against the P3700's 300. **Thermal is the open risk:** BUILD.md §7 step 5 logs
  the card under sustained writes; the next fix is the faster fans, then a 40 mm fan at the hood mouth.
- **Assembly:** step 18 lowers the LP riser and the NVMe card with the FH cards; new step 18c lowers P09.
  `test_build_all.py` has three new faults: the roof onto the card, the chimney below the vents, and P09 in PETG-GF.
- **Open:** M22 (brackets in hand, heatsink up or down, bracket foot against the x 210.5 clamp hole, bracket
  open area) and M09 (riser thickness, reach and height under the roof).

## Rev C supersedes everything below (2026-11-13)

**Source of truth is now `revC/`.** It integrates the chassis, the drive bay
and the rear panel into one parametric build123d model:
`revC/params.py` → `python revC/build_all.py` → STEP/STL, DXF/SVG flat patterns,
angle cut list, BOM, renders, `revC/reports/checks.json`. Read `revC/README.md`,
`revC/BUILD.md` and `revC/measurements.csv` before changing anything.

User decisions recorded for Rev C (do not undo without asking):

- **Rev C.1 (2026-11-14):** the user's OMAX 2652 waterjet cuts every sheet part (tolerances in
  `params.py` WJ_*; `revC/waterjet.py` checks every flat). **No brake: every panel bend is a
  perforated fold line** (PERF_* in params). **Simplified to cut screws:** flat floor (no hats),
  dividers / fan wall / PSU divider are tab-and-slot with no screws, row 0 sleds slide on the floor,
  PSUs ride on stacked-strip skids, board on M3 x 8 standoffs. Mating holes are cut (flange side
  slotted 0.8 mm across the bend), so no sheet is drilled at assembly. Backplanes + S15 clips go
  in BEFORE the bay (clip screws are only reachable from the front). `assembly_check.py` now
  simulates the whole sequence from the bare floor. Sheet purchase and spacing come from
  `SHEET_CATALOG`, `SHEET_EDGE`, `NEST_GAP_MIN/MAX`. User chose to cut the fit test FIRST: the
  fit-test parts are a fixed block (`nest.block`) in the lower-left corner of the last sheet
  (`SHEET_3_..._RUN1_fit_test.dxf`); the production nest reserves it (`reserve=`) and the rest of
  that sheet is `..._RUN2.dxf`. Keep the block fixed so RUN 2 stays valid after regeneration.

- Stock: 3/4 x 3/4 x 1/8 angle (steel or aluminium; bought corner braces OK for clip joints) and
  **one gauge: 1/32 in steel sheet everywhere, dividers included** (user decision 2026-11-13;
  `T_DIV = T`, slide clearance 0.30, sled walls 2.23). Printers: PLA+ and PETG.
- Fastening: user prefers screws but accepts rivets if better, so **both versions are kept**
  from identical cut files (3.4 mm holes) via `revC/fastening_schedule.csv`. **Sheet purchase**:
  3 x 24x36 ($110.94) chosen automatically from `SHEET_CATALOG` (supplier stock: 3 x 24x36,
  2 x 24x48). **Assembly is verified** by `revC/assembly_check.py` (fastener clearances +
  insertion paths in BUILD.md order); keep it passing. That check is why the top rails stop at
  y=160, the A02 stiffeners live on the lid, and A03 goes in after the motherboard. **User chose the
  SCREW version** (`FASTENING = "screw"`); BUILD.md is written for it, rivets are the alternative. The deck is OPEN
  (floor pan + 3.8 mm hats, no top sheet) precisely so every joint is reachable.
  Print **only the drive sleds** for now (thermal concern); everything else is metal.
- Keep all earlier functionality, rework the form and stay as close to OEM as possible.
- Bay is **4 wide x 3 high** of 3.5 in drives at the BPN-SAS-815TQ lane pitch
  (107.95). Sleds were shrunk to a 32 mm row pitch and 31 mm bezel. The bay needs a
  **third 815TQ**.
- Sled grille is **5 wide x 3 tall**, in the FIXED bezel; the handle is a bar BELOW the grille, as on the OEM
  tray (not a grille on the handle). `GRILLE_ROWS = 4` gives 5 x 4.
- The front panel control cluster goes on the right, OEM-style: PWR/RST/UID, 6 LEDs,
  2 x USB, wired to JF1 and the USB3/4 header.

Rev C design rules: sheet is *formed* on perforated fold lines (Rev C.1), the floor is
flat (Rev C.1; the hat deck below is history), the bay uses lanced-tab dividers (no
shelves, no printed cage), width is 443 so ears fit the 450 rack opening, and
coordinates are front-view (x from the left seen from the front). R1 rear
coordinates are converted with `params.rear_to_front()`. HOLD items live in
`revC/measurements.csv`; fabrication_release stays false until they are cleared.

## Handoff 2026-11-16: where Rev C.1 stands, and the open OEM-tray question

**State of the build (2026-11-17, after the review fixes):** see the review section below for the
current numbers. Purchase 3 x 24x36 ($110.94), ~19 mm between parts. A full run takes ~4-5 min
and now exits 1 with a FAIL line if anything fails.

**Fit test (cut first):** 8 parts in a 570 x 164 block pinned in `FIT_BLOCK_PIN` (`FIT_GAP = 12`): T01/T02 divider
coupons, T03 base, T04 top tie, T05 fold coupon, T07 hole/slot coupon, T08 4 mm lip coupon
(new), and a spare S15 Z-clip (`FLATS["FIT:S15_BP_clip_sample"]`). Outputs:
`cut/waterjet/SHEET_3_24x36_RUN1_fit_test.dxf`, `SHEET_3_24x36_RUN2.dxf` (block drawn on
LABEL_NO_CUT), `FIT_BLOCK_570x164.dxf` (also in `revC/fit-test/cut/`). Code: `nest.block()`,
`reserve=` in `nest.pack/purchase/spread`, `keepout=` in `waterjet.write_sheet`. Procedure:
`revC/fit-test/FIT_TEST.md` §0–§4. Nothing has been cut yet; kerf (0.85) and K-factor are
still estimates (BUILD_PLAN R12).

**Considered and declined:** 4 x 4 bay. It fits by height only if the front control band
goes to the rack ear, and stacked 815TQs choke airflow. User chose to keep 4 x 3.

**Open question (user has not decided): build the bay around real Supermicro 3.5" trays**
(user named 05-SC82708-XX00C104; the common tray is MCP-220-00075-0B / 01-SC93301, used in
SC815/826/836 etc.). Measured from a printable replica (Thingiverse thing 5173252, CC BY-NC,
reported to fit a CSE-815; the user's zip is in their Downloads, not in the repo):

| Replica tray | mm |
|---|---|
| Width at front = width over side rails | 107.1 (101.6 drive + 2.5 left rail + 3.0 right rail) |
| Front height / depth | 28.0 / 26.25 |
| Rails, length x height | 161 x 20.7; lower edge ~ level with the drive bottom |
| Overall length | ~180 |
| Drive screw holes | SFF-8301 spacing (42.4 / 60 along the rail as printed) |
| Lever / latch | 57.5 x 17.1 x 5.5 lever, pivot at one end; hook exits a ~4 mm notch at the other end of the front's back face, upper half |

Consequences worked out with the user: 28 mm fits the 32 mm row pitch unchanged. At the
107.95 lane pitch trays are only 0.85 mm apart, so 1/32 dividers (0.79) cannot fit; **1/64
dividers (0.40, user has the stock) leave 0.22 mm per side** (OEM-like). If approved: T_DIV →
1/64, ledge tabs move under the tray rail edges, cam window → OEM hook window, remove printed
sleds P01–P04 and light pipes, regenerate fit-test T01–T04 in 1/64 and add a 1/64 fold coupon
(T05/T07/T08/S15 stay valid), rerun every check, update docs. Add HOLD rows to
`measurements.csv` for: real rail thickness, hook catch height/setback, drive-bottom vs
tray-front datum, and the **815TQ connector pitch (now critical: 107.95 is an estimate,
±1.5)**. Do not cut T01–T04 until this is decided.

**Review 2026-11-17: found and then fixed the same day** (user: "address the issues"). The
status table at the top of `revC/REVIEW_2026-11-17.md` says what changed for each ID. Choices made
without asking, which the user may want to revisit:

- V01: the bay now HANGS FROM THE BAND. Divider bottom tabs fold under the floor (chassis has to
  be tipped at assembly step 4), the front top tab is at y = 31 behind a 24 mm band flange, and
  J07 has a screw beside each divider. Alternatives were "require a shelf" or a floor front lip.
- V05: `H` is now 131.35 (was 132) with wafer lid screws, so 3U holds over the heads; cooler-to-lid
  dropped to 1.8 mm (limit 1.5). Everything z-related regenerated from params.
- V06: 3 x M4 per ear through the skin (nuts inside, fitted before the bay); all ear heads
  countersunk. V07: rear panel top edge -> A03 with 3 x M3 (J20).
- V02: ledge reach 2.2 -> 2.5 and `LANCE_R` (assumed t) sets the lance so the tab top is on the
  row height. V03: staggered 1.6 mm slots (0.1 mm on the bearing face). V08: S15/S16 flats
  generated with the bend deduction (clip screw 6.0 -> 6.5, clamp middle 10 -> 11).
- Screws 150 -> 161. Fit block 560 -> 570 wide, pinned.

Still open from the review: V04 (screw each backplane through its own holes, needs M06) and V09
(side-to-side connector position, M18). With `T_DIV` = 1/64 the build stops on 6 hole-to-bend
findings at the outer dividers' slots; fix that as part of the tray rework.

**Still open from before:** kerf, K-factor and `LANCE_R` from the fit test, HOLD items M01–M18.

**Environment notes:** the build venv lived in a temp scratchpad (build123d + ezdxf + PIL +
numpy; see `revC/requirements.txt`) and may be gone, so recreate it if needed. Treat
downloaded STLs and zips as untrusted (own folder, `python -I`). Thingiverse blocks scripted
downloads; ask the user to save files instead of working around it.

The C2/R1/Rev B material below is history. It is kept for provenance (the R1 scaling
and 815TQ estimates are still used through `rear-module/rear_dimensions.json`).

## Goal and user requirements

- Build an inexpensive enclosed 3U chassis for a Supermicro X10DRU-XLL, with
  eight 3.5-inch drives on two BPN-SAS-815TQ backplanes.
- Accommodate Noctua NH-D9DX i4 3U coolers and three NF-A12x25 PWM fans.
- Derive the rear arrangement from CSE-119UTS-R751P-T / SYS-1028UX-CR-LL1.
  Include actual mounting and bracing for both PSUs and every riser.
- Include side panels and a lid. A cutaway illustration must not imply these
  parts are absent from the intended enclosure.
- Favor straight stock, simple waterjet-cut sheets, and replaceable printed
  parts for complicated geometry. Work on individual modules before integration.
- Sled fronts need horizontal rectangular ventilation openings, an OEM-like
  release catch and pivoting cam handle, and separate activity/fault light paths.
- Avoid an unnecessary full drive shelf. The user proposed a 1/8-inch reinforcing
  bar beneath a plate resting on L-channels, with 1/8-inch underside clearance.
  This is a design proposal, not a verified load rating or clearance stack.
- Research manufacturer dimensions first. Where necessary, scale suitable OEM
  drawings/photos using known dimensions and record the uncertainty and datum.

## Current source of truth

The latest separate components are **drive bay C2** and **rear panel R1**.
The complete chassis remains **Rev B review**. C2 and R1 have not been integrated
into that assembly, its stock nesting, or its manufacturing schedule.

| Location | Purpose |
|---|---|
| `drive-module/cad/drive_module.scad` | Editable C2 assembly, carriers, guides, handle, catch, optical channels and backplane supports |
| `drive-module/build_bay.py` | Bay drawings, cut patterns, parts schedule and arithmetic checks |
| `drive-module/check_and_draw.py` | Single-carrier/cam drawings, motion checks and standalone C2 archive |
| `drive-module/README.md` | Detailed current C2 construction and limitations |
| `rear-module/generate.py` | R1 rear geometry, patterns, reports and source reconstruction |
| `rear-module/rear_dimensions.json` | Generated rear dimensions and coordinate provenance |
| `rear-module/README.md` | R1 methods, manufacturing interpretation and limitations |
| `package_modules.py` | Combined C2/R1 archive and ZIP integrity check |
| `design.json`, `generate.py`, `cad/assembly_REVIEW.scad` | Earlier complete-chassis configuration, generator and scene |
| `BUILD.md`, `SOURCES.md`, `REVISION_B_REVIEW.md` | Earlier assembly instructions, manufacturer references and support audit |

The rear README still contains historical C1 / 44-hole grille references. Those
do not override C2's 24-opening grille or its current README. Likewise, older
shelf requirements, screw-retained sleds and a blank rear insert are superseded
concepts, not instructions to undo the newer modules.

Do not run the earlier full-chassis generator expecting it to integrate C2/R1.
Inspect what it writes before regenerating legacy outputs. The old low-profile
card envelope at x=164 is inconsistent with R1; the reconstructed slot belongs
above COM/VGA and its riser/support geometry must move during integration.

## Important dimensions and mechanical decisions

All CAD dimensions are millimetres unless explicitly stated otherwise.

| Item | Current value / status |
|---|---|
| Full chassis envelope | 445 W x 730 D x 132 H; design choice |
| Legacy skin thickness | 0.396875; some panels doubled; structural adequacy unresolved |
| Main angle stock | 19.05 x 19.05 x 3.175 |
| Motherboard envelope | 431.8 x 426.72; exact outline, recesses and mounting map still need registration |
| Drive arrangement | Four across, two rows; lane pitch 107.95, row pitch 53 |
| C2 bay envelope | Approximately 437.8 W x 224 D x 122.7 H at default backplane position |
| Guide cassette | 107.95 x 168 x 45.5; eight separate printed parts |
| Sliding clearance | 0.30 per side; carrier rests directly on guide rails |
| Vents per handle | 24 horizontal rectangles, 10 x 4; six columns by four rows |
| Cam | Nominal 4 travel at 60 degrees; metal pivot/reaction pins; separate release catch |
| Crossbars | Six flat bars, 431.8 x 19.05 x 3.175 |
| Lower supports | Two angles, 431.8 long; no full-width shelf |
| Inter-row supports | Six tubes, 3 OD / 2.2 ID x 49.825 long, with M2 tie rods |
| Backplane depth | PCB plane y=169..178, default 174; final mating datum unresolved |
| Backplane retention | Three adjustable lower supports and removable upper caps per board |
| R1 rear | 445 x 132; split lower 52 and upper 80 high |
| PSU body / clearance opening | Published 73.5 x 40 x 203 body; proposed opening 74.5 x 41 |

Keep fastener heads flush along the carrier path. The flange and web DXF files
are drill views of the same two angle pieces, not four flat parts or bend patterns.
Backplane support contact positions are proposed PCB edge lands, not recovered
OEM mounting holes; component clearance on both PCB faces remains to be checked.

The handle follows the OEM operating sequence, but its cam is a new calculated
design rather than a measured factory copy. Pin retention needs final detailing;
there is no automatic pop-out spring. Straight optical rods are routing references.
The backplane activity/fault LEDs are vertically stacked, approximately 5.47 apart,
so the offset rear pickups are unfinished.

R1 preserves the OEM rear arrangement's scale, with proposed +4 horizontal and
+4 vertical offsets into the new chassis. Do not stretch a 1U rear pattern to 3U.
Use the actual LL1 photograph for the four NIC ports: the QRG drawing depicts a
two-port variant despite its four-port legend. Rear apertures and bolt-on card
clamp strips do not replace internal PSU guides, connector stops, latch keepers
or riser PCB supports.

## Evidence and uncertainty

Distinguish published dimensions, image-derived estimates, and new design choices
in documentation and reports. Extra decimal places do not establish accuracy.

- QRG rear coordinates carry approximately +/-1 mm reconstruction allowance;
  photograph-derived NIC positions approximately +/-1.5 mm.
- The estimated backplane envelope is about 422.6 x 29.2, with roughly +/-5 mm
  envelope uncertainty. Estimated lane pitch is 108.0, roughly +/-1.5 mm.
- Backplane scaling uses SATA mating-contact pitch of 1.27 and transfers the
  estimated PCB width between manual illustrations. This does not identify the
  exact installed connector or establish its mating datum.
- Connector housing centres are not pin-1, drive-edge or seated-drive datums.
- Keep source URLs, pixel picks, scales and reference hashes in the relevant
  reports. Downloaded rear reference files are excluded from distribution except
  `reference/manifest.json`.

Primary references are linked in the module READMEs and `SOURCES.md`, including
the X10DRU manual, QRG-1702, LL1 rear photograph, PWS-751P-1R specification,
BPN-SAS-815TQ manual and SC815 carrier operating instructions.

## Regeneration and review

Run from the repository root using Python with Pillow and NumPy:

```powershell
python hardware/x10dru-3u-dual815/rear-module/generate.py
python hardware/x10dru-3u-dual815/drive-module/build_bay.py
python hardware/x10dru-3u-dual815/drive-module/check_and_draw.py
python hardware/x10dru-3u-dual815/package_modules.py
```

Run only the relevant generators, but run `build_bay.py` before
`check_and_draw.py` when changing the bay so its standalone archive contains
current outputs. Repackage after changing either module. Current archives under
`hardware/` are `X10DRU-drive-module-C2.zip` and
`X10DRU-drive-C2-rear-R1.zip`. They contain separate modules, not an integrated
fabrication release.

Edit the mechanical source and affected generator parameters together; do not
make only a cosmetic drawing change. Inspect regenerated images, schedules and
reports for agreement. C2 drawings are dimension-driven illustrations, not solid
CAD renders. OpenSCAD was unavailable at the last check; recheck availability
before assuming it is still absent. Do not claim an STL export or solid render
was validated without actually running and inspecting it.

Useful C2 SCAD selectors include `bank` (default), `empty_bay`, `assembly`
(single carrier), `cassette`, `sled`, `handle`, `latch`, `keeper`, `optical_cap`,
`side_left`, `side_right`, `bp_support` and `bp_clip`. The handle `angle` control
applies to the single-carrier view.

## Validation state and next work

Recorded checks cover cam kinematics, selected arithmetic clearances, nominal
envelope fit, rear aperture bounds/overlap, cut-file structure and ZIP integrity.
SCAD delimiter checking is not compilation. A nominal bay fit inside the chassis
cross-section does not establish mounting, airflow, cable or service clearances.

No full solid collision check, hardware fit trial, structural/load qualification,
fatigue test or thermal test has been completed. Keep `fabrication_release=false`.
Older STL/STEP files in the top-level `print/` directory are not validated C2 parts.

Next priorities:

1. Compile/render the current SCAD in a CAD engine and inspect full geometry,
   fasteners and swept handle/carrier motion for interference.
2. Establish real drive/backplane mating depth and connector alignment; complete
   optical pickups, pin retention and safe PCB support contact locations.
3. Integrate C2 and R1 into the chassis, including front openings, motherboard
   datums, fan wall, cable routing, service access and stock schedules.
4. Complete both PSU guide/stop/latch assemblies and all riser supports. Resolve
   plate/reinforcement load paths without assuming a 1/8-inch bar is sufficient.
5. Prototype one carrier and cassette before replicating eight. Validate printed
   material/orientation, flexure life, hot-drive creep, connector forces, loads
   and airflow before calling the design ready for fabrication.

## Workspace discipline

Work locally in this directory and preserve unrelated repository changes. Do not
clean, stage or commit other projects. Commit only when the user asks, and only
this folder (`git add -- hardware/x10dru-3u-dual815` then `git commit -- <that path>`),
because other projects often have staged work. Rev C.1 was first committed 2026-11-16
(2769596, branch codex/vga16-modular). A repo pre-commit hook runs an unrelated
KVM test suite (~1 min). Never claim a commit/push succeeded without a successful result. Documentation edits do not require a Git push.
State what changed and what was actually checked, and keep unresolved interfaces
explicit in every handoff.
