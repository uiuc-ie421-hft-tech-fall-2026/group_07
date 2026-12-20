## ➜ Current design: [Revision C](revC/README.md) — 2026-11-13

Rev C integrates the chassis, drive bay and rear panel into one parametric model. It has a 4 × 3 bay of 3.5" printed sleds on three 815TQ backplanes, a formed 1/32 in steel body (rivet or screw versions) on a 3/4 in angle frame, and an OEM-style front control panel. Everything below this section is the superseded Rev B / C2 / R1 history.

![Rev C](revC/drawings/revC_assembly.png)

## Latest separate component iterations — 2026-11-13 (superseded by Rev C)

- [Drive module C2](drive-module/README.md): cam handle, release catch, optical channels and 24 horizontal rectangular vents and a supported eight-drive bay.
- [Rear module R1](rear-module/README.md): calibrated SC119UTS-derived rear DXF/SVG cut patterns, connector apertures, clamp strips and source-based dimension estimates.

These component files supersede the corresponding earlier concepts, but have not yet been integrated into the Rev B full-chassis scene or stock nesting below.

# X10DRU-XLL — 3U chassis, two SAS815TQ backplanes

**Current status: Revision B review.** Read [the support audit](REVISION_B_REVIEW.md). The grille and enclosure visibility are corrected, but PSU/riser restraints and mounting geometry remain incomplete. Shelf-required statements below are superseded Revision A assumptions; a shelf-free load rating has not been established either.

![Enclosed review](drawings/enclosed_review.png)

The assembly image below is an intentional cutaway. OpenSCAD now displays both side skins, the lid and front by default. Regenerate with `python generate.py`, `python render_review.py`, then `python verify_and_package.py`.

**Revision A: dimensioned prototype CAD, not a fabrication release.** Designed for electronics only: no donor chassis, rear panel, riser brackets, or PSU cages assumed. Exact proprietary interfaces must be measured before cutting those features. The enclosed empty rear insert is deliberately **not** an alleged factory port template.

![Assembly](drawings/assembly.png)

## What is included

- `cad/assembly_REVIEW.scad`: assembly in millimetres; purchased electronics are simplified envelopes. Orange sleds have detailed geometry. Red adapter plates indicate transfer-drilled interfaces.
- `print/`: actual sled, empty-bay blank, cable clip and fit coupon in STL, editable OpenSCAD and faceted STEP. STEP files are faceted BREP, not feature-tree solids; independent CAD import has not been tested.
- `cut/`: 16 flat-part types, each in DXF and 1:1 SVG; angle cut list, complete three-sheet stock layout, and panel geometry JSON.
- `parts.csv`, `fasteners.csv`, `measurements.csv`: manufacturing classification, hardware allowance and outstanding measurements.
- `BUILD.md`: mechanical assembly, waterjet operations, wiring, printing and commissioning.
- `SOURCES.md`: manufacturer evidence and the boundary between verified facts and proposed dimensions.
- `reports/checks.json`: mesh and geometric checks, including explicit unresolved items.

Open the OpenSCAD assembly with **View → Preview**. Enable its `show_lid` or `show_side` switches as needed. All dimensions are mm. Generate outputs with `python generate.py` (Python 3; Pillow for the preview). `design.json` records design values and unknown interfaces. Some detailed geometry is explicitly authored in `generate.py`; filling a measurement array alone does **not** automatically produce a finished factory mounting pattern.

## Configuration

| Item | Proposed arrangement |
|---|---|
| Outer body | 445 W × 730 D × 132 H mm, excluding rack shelf and external cable/connector projections |
| Frame stock | 19.05 × 19.05 × 3.175 mm aluminum angle, equivalent to ¾ × ¾ × ⅛ in |
| All new sheet parts | 0.396875 mm steel, equivalent to 1/64 in; paired where indicated |
| Drives | Eight 3.5-inch drives, four per row; each row has its own BPN-SAS-815TQ |
| Cage | Lower shelf z=20, upper shelf z=70; 50 mm row spacing |
| Fans | Three NF-A12x25 PWM, in a removable double-sheet fan wall behind the drives |
| CPU coolers | Two NH-D9DX i4 3U; retain each cooler's own 92 mm fan |
| Rear | CSE-119UTS-R751P-T / SYS-1028UX-CR-LL1 arrangement, with replacement metal mounts |
| PSU | Two PWS-751P-1R envelopes; factory motherboard electrical mating retained |
| PCIe | Two horizontal full-height cards up to 266.7 mm long; one low-profile slot; internal SAS controller support |
| Structural support | **Full-depth, load-rated rack shelf supporting the floor. No front-ear-only suspension or unsupported slide-rail rating.** |

Coordinates: x increases left-to-right **when looking at the rear**; y=0 at front, increasing to rear; z=0 at outside bottom. A front elevation is therefore mirrored in x. Frame dimensions describe skin exterior. Countersunk fasteners in solid backing must stay inside that envelope.

## Which parts can be printed?

| Parts | Process | Reason |
|---|---|---|
| P01 drive sled, handle and fascia | **Print** one piece | Drive supported on metal shelves; four metal screws fix the drive; retention uses a metal screw/nut |
| P02 bay blank, P03 cable clips, P04 test coupon | **Print** | Nonstructural accessories |
| Main frame, shelf crossbars, PSU guide rails, adapter feet | **Saw/drill aluminum angle** | Carry load and maintain geometry |
| Floor, lid, sides, front, rear inserts | **Waterjet steel** | Enclosure, bonding and shear stiffness |
| Drive shelves and fan wall | **Waterjet steel, two layers** | Stable connector alignment and fan support |
| Motherboard tray, riser adapters, backplane adapters, PSU stops and local gussets | **Waterjet steel, paired layers** | Hardware load paths and grounding; not printed substitutes |
| Motherboard standoffs, PSU latch keeper, PCIe bracket clamps | **Metal only** | Thread retention, alignment and repeated service |
| Optional airflow baffles | Printed only after thermal evaluation; thin sheet is preferred near CPUs | No structural or electrical function |

Paired 0.397 mm sheets total 0.794 mm, but **two loosely clamped sheets do not have the bending stiffness of a bonded 0.794 mm sheet**. Stitch them with screws/rivets at ≤50 mm spacing, with broad washers; the angle carries concentrated loads. No threads are tapped directly into the thin steel.

![Printable sled](drawings/sled.png)

## Cooling and motherboard footprint

The X10DRU-XLL manual gives **431.8 × 426.72 mm**, matching the published X10DRU-i+ overall envelope. The XLL product page currently shows a conflicting 7 × 17-inch dimension. Use the manual's larger dimensions. Common envelope does not prove interchangeable PCB outlines, fifteen-hole patterns, riser support positions or I/O shields. The model's L-shaped PCB preview is an explicitly unverified keepout sketch, not a manufacturing outline.

The Noctua cooler is **95 × 95 × 110 mm** and supports LGA2011-3 square and narrow ILM. Socket compatibility does not establish clearance to this board's DIMMs, risers, cables, or a second cooler. Cooler centres in the preview are placeholders.

| Height contribution | mm |
|---|---:|
| Outside floor to tray underside: sheet + angle flange | 3.571875 |
| Two tray layers | 0.793750 |
| Metal standoff | 4.000000 |
| PCB thickness, assumed | 1.600000 |
| PCB top to installed CPU IHS, assumed | 8.000000 |
| Cooler from IHS | 110.000000 |
| Proposed cooler top | **127.965625** |
| Lid inside | **131.603125** |
| Nominal clearance | **3.637500** |

Measure the assembled stack. For a 3 mm service/deflection allowance, IHS height above the outside floor must be **≤18.603 mm**. The assumed stack gives 17.966 mm. If 4 mm standoffs do not clear underside components, do not simply increase them and claim 3U fit: rework the deck or choose a shorter cooler. Additional local doublers must go **below** the tray or replace equal-thickness shims; stacking them on the tray invalidates the height calculation.

The low deck leaves insufficient room for 19.05 mm-high transverse angle ribs below the motherboard. This version therefore requires continuous floor support. It is not a qualified free-standing loaded chassis with four small feet.

Three 120 mm fans fit vertically with 5.603 mm nominal clearance to each skin; they occupy x=31–151, 162.5–282.5 and 294–414 mm, z=6–126 mm. Their wall at y=230 leaves about 37.5 mm before the motherboard envelope after allowing 27 mm fan depth with pads. There is **no angle crossbar through the fan disks**. The 120 mm chassis fans do not replace the cooler's 92 mm fan.

## Factory rear and power-supply mounting

Rear-view order is retained: **two PSUs at left; low-profile slot and Ultra NIC region; motherboard I/O; two stacked horizontal full-height slots at right**. Manufacturer “LHS/RHS” riser names follow the factory naming convention and do not rename this coordinate system.

| Factory item | New support provision | Still required for release |
|---|---|---|
| RSC-R1UW-2E16 | Two-layer S12 adapter on A05 metal feet, plus metal bracket-tail clamp | PCB hole locations, actual bracket faces, connector seating height and two card planes |
| RSC-R1UW-E8R | Separate S12 adapter and metal bracket clamp | Actual riser and low-profile bracket coordinates |
| AOC-UR-I4G family Ultra NIC | Separate S12 support | Installed variant's holes and rear port pattern |
| AOC-S3108L-H8IR internal controller | Separate S12 support, not just connector friction | Card hole pattern, slot seating and cable bend envelope |
| Two PWS-751P-1R modules | Four angle guides and two paired S15 adjustable stops | Case guide engagement, connector stroke, latch catch and hard-stop locations |
| X10DRU-XLL | Paired S07 tray; all 15 metal standoffs | Actual outline, hole map and underside keepouts |

S12 is a generic slotted **adapter blank**, not a dimensionally reproduced riser bracket. S15 is a stop blank, not a finished latch keeper. Do not use a PSU's electrical connector as its mechanical stop, or force a riser down with its mounting screws. Front and rear withdrawal paths must remain clear. The supplied lower rear blank becomes a matched insert only after these hardware measurements.

“Full-height” describes the card's width when it lies horizontally on the factory riser. It does not add upright ATX slots or guarantee double-width GPUs, arbitrary card lengths, auxiliary-power clearance, or different Ultra risers.

## Backplane compatibility

Two **BPN-SAS-815TQ** boards are explicitly used; neither is replaced by an eight-bay board. Each has four independent drive channels and a 4-pin power input. They are not expanders and cannot be daisy-chained to turn four host lanes into eight.

Electrical interface compatibility follows from the documented SATA/SAS connections. This is **not a Supermicro-qualified X10DRU-XLL + dual-815TQ chassis configuration**. The original 815TQ is not a documented 12 Gb/s backplane; do not assume SAS3 link rates because the controller is SAS3. Qualify the actual revision and drives.

The proposed **107.95 mm lane pitch and 428 × 38 mm PCB envelope are unverified packaging values**, not dimensions copied from a supplier drawing. Measure the four mating connector datums on each board. Individual drive connector positions, not PCB edge spacing, control cage alignment. If actual pitch differs, revise sled gaps, shelf slots and front openings together. The two rows may have independent x/y/z adjustments but do not stretch the pitch within a PCB.

## Stock and cost control

- **3 sheets, each 24 × 48 inches**, nominal 1/64-inch steel. All specified flat parts are nested, with nominal 3 mm separation, including small doublers in offcuts. Verify actual stock size and machine clamping margin before purchase/cutting.
- **4 lengths of 8-foot angle plus one 3-foot piece** provide 10.668 m against 10.060 m nominal cut length. The angle stock layout includes a 3 mm saw kerf per piece. Remnants become setup coupons. Three 12-foot lengths are another purchasing option, but use a revised cut allocation. The three steel layouts are in `drawings/stock_1.svg` through `stock_3.svg`.
- Reuse factory sheet edges on large rectangles and paired trays; cut one complete paired bracket pattern and duplicate it. Do not re-cut a sound factory edge just to close a CAM contour.
- Reuse electronics, but purchase the correct cables and metal standoffs. The three Noctua chassis fans and two coolers are outside the low-cost metalwork budget.

No live vendor quote or falsely precise cost total is included. Material prices, waterjet minimum charges, metal condition and the supporting rack shelf dominate the actual cost. This design minimizes unique fabrication processes rather than promising it is cheaper than a used complete chassis.

## Validation and release boundary

The four print meshes pass closed-edge and positive-volume checks. All sheet quantities fit the three nominal stock sheets without overlaps. Fan, cooler-stack, row-support and guide-keel envelopes were checked arithmetically. DXFs contain nominal closed contours in millimetres; they are not compensated machine programs.

**Unfinished until hardware is measured:** proprietary mounting holes; true PCB shape; backplane mating pitch and depth; PSU latch and end stops; rear connector and slot apertures; socket/cooler centres; RAM clearance; final wiring rating. No thermal test, structural load rating, FEA, EMC certification or exact-component collision test has been performed. Print one sled and make cardboard templates before committing the metal interfaces.
