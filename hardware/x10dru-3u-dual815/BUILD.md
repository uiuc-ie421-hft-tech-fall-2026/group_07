# Fabrication and assembly notes

**Revision B review:** Read `REVISION_B_REVIEW.md` first. PSU/riser support geometry is unfinished, and the Revision A shelf-required statements below are superseded assumptions. These instructions are not a fabrication release.

## 1. Establish the datums before manufacturing

Use `measurements.csv`. A digital caliper, straightedge, square, transfer punches and a flat reference surface are sufficient for the intended prototype process. Record the actual hardware revisions and part numbers.

1. Fully seat the intended factory risers and both PSUs on the unpowered motherboard, using temporary nonconductive supports. Never let connectors carry hanging modules.
2. Establish the motherboard PCB underside plane and a rear connector datum. Measure every mounting hole relative to two accessible perpendicular PCB edges; measure the board's actual cutouts separately.
3. Establish the installed IHS plane. Dry-fit both Noctua coolers with the correct ILM hardware and check RAM and riser clearances. Do not estimate socket centres from the illustrative CAD.
4. Assemble each backplane with four sacrificial/empty drives held at the intended insertion depth. Record drive centre positions and the depth at which mating is complete without bottoming against the PCB. Measure both backplanes independently.
5. Template the rear apertures from installed modules. A 1:1 cardboard trial insert must permit cable installation, card retention and PSU removal before the steel lower insert is cut.

The current CAD is useful for layout, stock cutting experiments and a sled trial. It does not replace these measurements. There are no guessed factory mounting holes hidden in the DXFs.

## 2. Waterjet workflow

Use low-pressure piercing appropriate for thin sheet, a suitable sacrificial support bed/sandwich and close clamping. Consult the operator for 0.4 mm steel: flutter, lifting, burrs and kerf taper can dominate the tolerances. Measure actual material thickness; nominal 1/64-inch is 0.396875 mm.

- DXF/SVG geometry is nominal, **no kerf offset**. Apply compensation once in CAM.
- Reuse a straight factory edge where a part boundary lies on a stock edge. Break that contour into the necessary open toolpaths in CAM; do not run the nozzle along an existing edge unnecessarily.
- Process internal holes/slots first, outside profiles last. Keep tabs on small parts or use an approved thin-sheet fixture; remove tabs and deburr later.
- Nominal layout spacing is 3 mm. CAM lead-ins, clamps, stock squareness and pierce access may require moving parts. Stock-layout drawings are not ready-to-run machine code.
- Do not waterjet the motherboard, riser, PSU-latch or proprietary backplane patterns until the measurement hold is cleared. Transfer drilling is acceptable with the electronics removed.
- Cut one 2.0 mm guide-slot coupon and test P04. The printed keel is 1.4 mm wide and only 0.6 mm deep, deliberately less than the paired shelf thickness. It must not touch the angle crossbars beneath the shelf.
- Deburr all edges, particularly drive entrances. Coat steel against corrosion; mask electrical bonding lands. Use washers/barrier coatings at steel/aluminum interfaces while maintaining intentional bonded points.

## 3. Frame and enclosure

All angle cuts are square. Long rails run the full inside depth; crosspieces fit between their horizontal flange regions. Right-side long rails are mirrored so their vertical webs are against the side skin, not under the motherboard edge.

Fit a lower and upper perimeter with long rails at each side. There are three A02 crosspieces: front lower, front upper and rear upper. **There is no rear lower 19 mm-high crosspiece across the PSU/port mouths.** The bonded floor and doubled rear insert close that edge; the supporting shelf carries the floor load.

Four A06 side posts connect upper and lower rails at y=200 and y=480. Their vertical range is z=19.447 to 112.553. The rear pair overlaps the motherboard's side-edge plan envelope, so check for tall edge components and relocate those posts within a measured clear corridor if needed. Do not place posts across the front drive entrances or rear PSU mouths. A07 roof bridges at y=300 and y=440 support the thin lid on either side of the assumed cooler footprints; relocate them after measuring socket centres, never above a cooler.

Use paired S13 gussets on side planes to connect the posts to the rails. Lay out M4 clearance holes from the actual angle pieces, maintaining sensible edge distances and avoiding existing panel holes. Support panels with broad washers. Use locking nuts or captive metal nuts, not threads in 0.4 mm steel. Clamp the frame square before tightening; check both diagonals.

External countersunk screws are allowed only where an angle flange or solid metal backer provides a real countersink seat. Unsupported 0.4 mm sheet cannot accept a normal countersink by itself. Keep all heads/nuts inside the 132 mm height envelope or account for them in the 3U fit check.

The full-depth shelf must support the floor under the motherboard and heavy parts. Check the combined assembled mass against the shelf/rack rating. Optional rack ears locate the front only; do not hang this loaded chassis from front ears. Slide rails, handles used for lifting, shock loads and transport with drives installed are outside the current design rating.

## 4. Drive cage

For each row, clamp two S08 shelf layers together on three A03 crossbars. Crossbar front edges are at y=20, 94 and 150 mm, with horizontal flanges on top. Shelf bottoms are at z=20 and z=70 mm. The rear crossbar is **forward of the backplane**, not underneath its components.

The rows are 50 mm apart. This clears the lower drive top from the upper row's 19.05 mm-deep crossbars by approximately 2.05 mm under the assumed drive envelope. Do not reduce this spacing simply because two 26 mm-high drives appear to fit.

Attach paired S11 adapters to A05 angle feet behind each backplane. Use the PCB's intended holes, metal standoffs with appropriate insulating washers where required, and no contact with solder joints. The adapters must carry insertion/extraction force without bowing the PCB. Provide independent row adjustment in x, y and z. Once aligned, replace slot-only friction retention with positive locating screws or a stop.

Slot the metal shelves and set the guides from the **measured** drive positions. Do not pull a misaligned drive into place using its retention screw. Test all eight locations because an error in pitch accumulates across a row.

Paired S10 retainer bars sit at y=19 mm, just behind the printed fascia, with hole centres at z=52.29375 and 102.29375 mm in this nominal model. Front fascia hole centre is 31.5 mm above sled bottom. Metal M3 square nuts are mechanically captured behind the bar by paired S16 plates; fit these to the chosen nut size. Their stack must clear the drive's front face. Transfer-drill the retainer end mounts after alignment; S10 holes are drive-retention holes, not its frame attachment pattern.

## 5. Printed sled

Print P04 first, then **one** P01. P01 nominal width is 106.9 mm, depth 161 mm plus its 12 mm forward handle, height 34 mm plus the 0.6 mm underside guide. At the installed front datum the handle reaches y=0.

- Suggested prototype material: ASA or a dimensionally stable PC blend suitable for the measured drive-bay temperature. Do not use PLA as the default for a continuously warm loaded sled.
- Start with a 0.4 mm nozzle, 0.2 mm layers, 5–6 walls and 40–60% infill. Thin side rails largely become solid perimeters. Print floor-down with removable supports under raised floor regions/handle as needed; guide surfaces must remain smooth and dimensionally controlled.
- Front of the drive is y=12 in the sled, disk bottom z=2. Four side-mount screws use front/rear positions nominally 28.5 and 130.1 mm behind the disk front, 6.35 mm above disk bottom. Some drives differ; inspect the selected drive drawing.
- Side screw clearance windows are square 4.2 mm features for robust, dependency-free CAD. **Post-countersink for flush 82° #6-32 flat-head screws**; no pan-head projection is allowed into the adjacent bay. Test wall strength after countersinking and use a metal alternative if it splits.
- A #6-32 × 3/16-inch flat-head screw is the starting size, not an unconditional approval. Measure actual penetration, including the drive-side gap and head seat. Keep penetration within the selected drive manufacturer's limit (3.56 mm in the referenced Seagate example). Do not substitute a 1/4-inch screw blindly.
- Add a small lead-in chamfer by sanding each guide keel. The open rear leaves the drive connector unobstructed. These are guide features, not load-bearing rails; steel shelves carry weight.
- Use one M3 × 12 thumbscrew through the fascia into the metal captive nut. It retains an already seated sled. It is not a cam ejector, connector-insertion tool or over-travel stop. Pull the integral grip to remove a properly unlatched drive.
- Run a sacrificial drive through insertion/removal cycles cold and warm before printing the other seven. Inspect wear, bowing, loose screws, debris and connector alignment. Add an independent mechanical stop at the measured insertion datum; do not use PCB flex as a stop.

No optical light-pipes are provided. The rear backplane status LEDs will not automatically be visible at the front of the printed sled. A light-pipe route needs the actual board LED positions.

## 6. Motherboard, risers and PSUs

S07 is a two-layer blank envelope. Trace/cut the true PCB keepout including the PSU region, then transfer all fifteen mounting points. Use local S14 pads **below** the tray only where they replace equivalent shim thickness; do not raise the board without rechecking the cooler stack. Each standoff must carry into a solid spacer/backer to the supported floor. No extra metal standoff may touch an unplated PCB location.

The nominal standoff height is 4 mm. Verify underside clearance everywhere before tightening. Establish a bonded path from motherboard ground lands through metal standoffs and chassis to the factory PSU protective earth. Ensure coatings do not interrupt the intended connections. Retain the sealed PSUs' original AC inlets and earth arrangement; this design does not modify mains wiring.

Position each paired S12 adapter with its own A05 feet after fully seating its riser. Support both the riser and the PCIe bracket tail; neither should hang on its connector. The internal SAS card needs its own restraint. Check cooler/cable access with every card installed. Adapter positions shown in the assembly are layout placeholders.

The PWS-751P-1R envelope is 73.5 × 40 × 203 mm. Four angle rails sit outside the two module cases. Shim the bearing faces to the actual PSU mating height and set lateral clearance from the real case. S15 slots permit stop adjustment; fabricate metal latch keepers from the actual latch shape. Verify full engagement and extraction while power is disconnected. The mating connector must never serve as the axial stop. A finished new PSU cage cannot be released from the body envelope alone.

## 7. Wiring the two SAS815TQ boards

Choose one signal path, based on drive type:

| Path | Lower backplane | Upper backplane | Constraint |
|---|---|---|---|
| Motherboard SATA, eight independent channels | I-SATA0–3 → J5–J8 | I-SATA4–5 and S-SATA0–1 → J5–J8 | SATA disks only; verify both controller groups enabled and hot-plug supported/configured |
| Factory AOC-S3108L-H8IR SAS controller | First four-lane host port → four backplane inputs | Second four-lane host port → four backplane inputs | Two **forward** SFF-8643-to-four-7-pin breakout cables appropriate for the controller/backplane; not reverse breakout cables |

The backplane accepts SAS or SATA drives; a SATA host cannot operate SAS drives. Port labels 0–3 correspond to each board's drive channels. Tag the lower row 0–3 and upper row 4–7 and verify those labels in the OS/controller.

Each JP10 input needs +12 V, two grounds and +5 V according to the backplane manual. Reuse the intended motherboard storage-power output and a correctly pinned harness. The original system lists CBL-PWEX-0650 (8-pin to two large 4-pin outputs), making it a candidate to verify, not permission to assume any 8-pin cable is compatible. Check pinout and current rating before powering. Never use a PCIe/EPS cable just because it fits the connector shell. Do not directly feed the backplane from a 12 V-only PSU output; the disks also need 5 V.

Budget spin-up current per row using drive data. Example only: four drives each needing 2 A at 12 V and 0.7 A at 5 V require 8 A and 2.8 A per row during spin-up, before margins. Verify the backplane input, motherboard output, harness contacts and wire gauge for that load; stagger spin-up if supported. Redundant 750 W PSUs do not guarantee that a particular 5 V storage-power harness can supply any chosen disks.

Leave legacy sideband/status wiring disconnected until the **exact** backplane revision's header pinout and controller sideband output are matched. Do not assume a generic SGPIO cable matches the old JP51 header. Data-path compatibility does not guarantee fault/locate LEDs. Do not promise HBA/JBOD mode or flash firmware as part of this mechanical design; validate the actual RAID-controller configuration separately.

## 8. Cooling, fit and service qualification

1. Bond and check the unpowered metal assembly, deburr it and confirm no loose chips remain.
2. Fit both CPUs/coolers, all RAM, risers, PSUs and the longest intended cards. Measure roof clearance at the actual cooler high points with the lid fastened. Require at least 3 mm after deflection allowance, not just a positive nominal gap.
3. Check all PSU handles, card brackets and cables with the rear insert installed. Ensure PSU cooling remains independent and unobstructed.
4. Fit three 120 mm fans for front-to-rear flow. Use their 105 mm square hole pitch and all four mounts. Use individual fan headers or a correctly rated powered splitter; only one tachometer source per shared tach input. Check BMC low-RPM alarms and loss-of-fan behavior using the board's supported configuration tools.
5. Seal large bypass gaps around the drive cage and fan wall with fitted nonconductive gasket strips. Keep intended flow across drives, DIMMs, VRMs and the SAS controller. Add measured baffles if those components need directed flow.
6. Monitor CPU, HDD and board temperatures under simultaneous CPU and drive activity. Quiet 120 mm fans have less pressure capability than the original high-speed fan bank; free-air CFM does not establish installed cooling performance. This design has no claim of tested cooling at maximum CPU TDP.
7. Test one drive at a time for insertion, detection, controlled removal and reinsertion under the controller/OS's supported hot-swap workflow. Confirm which RAID/volume state permits removal before testing with useful data.
8. After warm cycling, inspect the sled screws and connector seating, record dimensional drift and recheck chassis support. Only then release eight sleds and final mounting cuts.
