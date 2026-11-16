# Drive bay C2 — horizontal vents and supported eight-drive cage

C2 builds out the drive module as a complete **two-row, four-across bay assembly**. It retains the cam handle and release catch, changes the front grille to horizontal rectangular openings, and adds the frame, inter-row supports and adjustable backplane carriers. The full chassis and rear-panel R1 remain separate component iterations.

## Geometry and construction

| Item | C2 specification |
|---|---|
| Grille per handle | 6 columns x 4 rows; **24 openings, 10 x 4 mm** |
| Grille pitch | 11.7 mm horizontal, 5.5 mm vertical; ribs 1.7 / 1.5 mm |
| Open hole area | 960 mm2 per handle; C1 was 1100 mm2. No airflow result is implied. |
| Lane pitch | 107.95 mm; consistent with the approximately 108 mm scaled backplane estimate |
| Row pitch | **53 mm**, increased to accommodate crossbars and mounting feet |
| Guide cassette | 107.95 x 168 x 45.5 mm; eight individually replaceable prints |
| Carrier/guide fit | Carrier rests on the rails; 0.30 mm lateral clearance per side |
| Overall bay envelope | Approximately **437.8 W x 224 D x 122.7 H mm**, including lower angles and rear brackets at the default setting |
| Crossbars | Six pieces of 19.05 x 3.175 mm metal flat stock, 431.8 mm long |
| Lower support | Two 19.05 x 19.05 x 3.175 mm metal angles, 431.8 mm long |
| Inter-row spacers | Six metal tubes, nominal 3 mm OD / 2.2 mm ID, **49.825 mm long**, with M2 tie rods |
| Backplane support | Three slotted feet and removable upper edge caps per board |
| Backplane depth adjustment | PCB plane y=169..178 mm; default 174 mm; seating depth remains to be established |

The lower guide crossbars lie directly on the angle flanges. Six spacer columns at the three internal lane boundaries carry the upper guide crossbars into the lower frame. This avoids relying on a 432 mm-long thin flat bar supported only at its ends. Two printed side cheeks connect and guard the assembly and carry the rear backplane crossbars. There is no full-width drive shelf.

Each cassette has side screw-head clearance, open floor areas, front/rear bridges and its own metal-pin cam keeper. Cassette mounting screws are countersunk into the guide surface. The upper tie-rod nuts sit in recesses below that surface, and the side-cheek mounting feet have nut pockets. Hardware must be flush where the carrier passes.

The cassette rear walls stop ahead of the PCB plane. Front roof bridges were moved behind the keeper. These changes remove the previously modeled rail-to-carrier gap and the cage-wall/backplane overlap. The source still needs a full CAD-engine collision check.

## Backplane support and service

The six new `bp_support` parts bolt to two rear metal crossbars using longitudinal slots. Each support has a narrow lower edge seat and front/rear locating lips. A separate, vertically adjustable `bp_clip` holds the upper edge. Use thin insulating contact pads and clamp only component-free PCB edge lands; the illustrated x positions (18, 210, 418 mm) are proposed contact locations, not recovered factory mounting holes. Check both faces of the real board for components and traces before clamping. The feet can be relocated by changing the crossbar hole positions.

The cap can be removed to lift out the PCB without dismantling the drive guides. Longitudinal slots let the board be positioned against an actual seated drive datum, then locked down. Do not use the handle to force a board or connector into alignment. Supports must react the connector force without allowing PCB bending; that requires a physical trial, not just the arithmetic clearance checks.

The modeled connector blocks and rectangular PCB envelope are reference geometry, not detailed mating parts. The board datum, actual connector insertion stroke and component clearances remain unresolved. The whole bay envelope fits nominally inside the 445 x 132 mm chassis cross-section, but this does **not** validate its mounting position, faceplate openings, fan-wall clearance or cable bend space in the full chassis.

## Handle and optical paths

Press the separate catch sideways, swing the perforated handle out, and withdraw the carrier. Closing the handle uses a calculated cam slot against a metal cage pin to seat the carrier, then the catch holds it closed. Nominal cam travel is 4 mm at 60 degrees. This follows the OEM operating sequence; it is not a measured copy of the factory cam. There is no automatic handle pop-out spring.

Two opaque divided channels above each drive remain in the sled, with a removable cover and front windows. The reference board drawing shows each rear activity/fault pair **vertically stacked**, about 5.5 mm apart. The channels therefore still require offset rear optical pickups. Straight colored rods in the CAD are routing references and are not a completed backplane-to-front optical system.

Scaled board/LED estimates and source links are in `reports/backplane_source_estimates.json`. The PCB estimate is about 423 x 29 mm; the placement illustration carries more uncertainty than a supplier mechanical drawing. Its approximately 108 mm lane pitch supports retaining 107.95 mm, but does not establish the drive-edge or connector-mating datum.

## Files

- `cad/drive_module.scad`: complete assembly and individual printed parts. Default `part="bank"`; use `part="empty_bay"` to hide carriers or `part="assembly"` for one carrier. `show_drive` and `show_backplanes` control reference envelopes. The handle `angle` parameter applies to the single-carrier view.
- Printable selectors: `cassette`, `sled`, `handle`, `latch`, `keeper`, `optical_cap`, `side_left`, `side_right`, `bp_support`, `bp_clip`.
- `cut/C2_guide_crossbar_QTY4.*`: DXF/SVG flat-bar outline and drill locations.
- `cut/C2_BP_crossbar_QTY2.*`: DXF/SVG backplane crossbars.
- `cut/C2_base_angle_FLANGE_DRILL_QTY2.*` and `...WEB_DRILL...`: two drill views of the **same two purchased angle pieces**; do not interpret them as four flat parts or as developed bend patterns.
- `parts_C2.csv`: printed/metal parts and hardware schedule. Hardware lengths are provisional and must include the selected washers, nuts and chassis attachment stack.
- `drawings/drive_bay_C2.png`: empty-bay axonometric illustration and loaded front elevation. Tiny holes, nuts and pin details are omitted. This is a dimension-driven drawing, not an OpenSCAD render.
- `drawings/drive_module.png`: carrier detail; `drawings/cam_motion.png`: cam kinematics.
- `reports/bay_checks.json` and `reports/checks.json`: arithmetic clearance and motion checks.

The metal work is straight stock cutting and drilling, or waterjetting the flat bars. Printed components fit nominally on a 220 mm bed individually; that does not establish print strength or a support-free print. The cassette roof bridges and side-cheek feet require suitable orientation and/or removable support. Material, layer direction, flexure life and hot-drive creep remain prototype qualification items. OpenSCAD is unavailable here, so engine-validated STL exports are not supplied.

## Assembly sequence

1. Cut and drill the two base angles and six crossbars. Assemble the two lower guide bars onto the angle flanges.
2. Place the six spacer tubes at the shared lane boundaries and insert the M2 tie rods. Add the lower cassettes with the tubes through the divider passages. Keep all guide-surface fasteners flush.
3. Add the upper guide crossbars, side cheeks and upper cassettes. Recess the upper tie-rod nuts. Tighten the frame square without crushing the printed parts.
4. Fit the two rear crossbars, six backplane supports and upper caps. First establish alignment using an unpowered board and one carrier; adjust depth before tightening.
5. Install metal pivot and keeper pins, catches, drives and optical-channel covers. Pin retention and actual drive-screw engagement need final hardware detailing.
6. Attach the base-angle web holes to the chassis supports. The surrounding chassis brackets and revised front-panel opening are outside this standalone bay module.

## Checks and remaining work

The arithmetic checks pass for rail contact, 0.30 mm column-to-carrier side clearance, 1.325 mm inter-row mounting-foot clearance, 1.7 mm roof-to-optical-cover clearance and the shortened cage ends. The frame envelope and generated cut files are also checked. These are not full solid collision, structural, fatigue or thermal tests. Next physical work should be one cassette and carrier with its keeper, followed by backplane alignment; then replicate the bay.

Regenerate using `python build_bay.py`, then `python check_and_draw.py` from this directory. The second command packages the current module into `hardware/X10DRU-drive-module-C2.zip`.

## Primary references

- [Supermicro SC815 manual](https://www.supermicro.com/manuals/chassis/1U/SC815.pdf), release button and handle operation.
- [BPN-SAS-815TQ manual](https://www.supermicro.com/manuals/other/BPN-SAS-815TQ.pdf), drive connector and activity/failure LED placement.
- [TE SATA contact-pitch reference](https://www.te.com/en/product-1735284-1.html), used to scale the backplane illustration; not identification of the exact connector fitted.
- [Seagate 3.5-inch drive mechanical example](https://www.seagate.com/content/dam/seagate/migrated-assets/www-content/product-content/video_3_5_pipeline-fam/pipeline-hd/video-3-5-hdd/en-us/docs/100799402g.pdf), drive envelope and screw positions. Verify against the selected drives.
