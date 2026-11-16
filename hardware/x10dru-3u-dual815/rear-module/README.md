# Rear module R1 — SC119UTS-derived sheet-metal pattern

This module replaces the earlier blank rear *design* with actual cut geometry: two PSU apertures, four LAN apertures, two USB apertures, IPMI, COM and VGA with jackscrew holes, UID, one horizontal low-profile slot and two horizontal full-height slots. A separate upper exhaust panel fills the additional 3U height. It is a scaled fit-pattern revision, not a factory-certified clone.

The reference is **CSE-119UTS-R751P-T / SYS-1028UX-CR-LL1 with X10DRU-XLL**, not an arbitrary member of the SC119 family. The official QRG rear drawing has a two-port NIC illustration despite its four-port legend; the LL1 product photograph visibly has four ports. The four NIC openings therefore use the photograph. Other rear positions use the more useful orthographic QRG drawing.

## What is now dimensioned

| Feature | Value / method | Status |
|---|---|---|
| OEM chassis body width | 437 mm | Manufacturer specification |
| PSU body | 73.5 W x 40 H x 203 L mm | Manufacturer specification |
| New chassis rear | 445 x 132 mm | Existing design choice |
| OEM arrangement offset | +4 mm horizontally, +4 mm vertically | New integration datum; adjust as a group if the PCB support height changes |
| PSU openings | 74.5 x 41 mm each | Published body plus 0.5 mm clearance per side |
| COM / VGA screw pitch | 24.99 mm | DE-shell reference dimension; centres from OEM drawing |
| Other openings | Coordinates in `rear_dimensions.json` and `reports/apertures.csv` | Scaled drawing/photo plus explicit clearance |
| FH / LP retainers | Straight bolt-on clamp strips | New fabrication-friendly alternative to factory stamped retainers |
| Backplane PCB outline | Approximately 423 x 29 mm | Estimate from the SAS815TQ placement drawing, about ±5 mm envelope uncertainty |
| Backplane lane pitch | Approximately 108.0 mm | Estimate, about ±1.5 mm; retain current 107.95 mm design pitch |
| LED positions | Eight x/z points in `reports/backplane_estimates.json` | Estimated; each activity/fault pair is vertical |

The uncertainty values are engineering allowances for this reconstruction, not statistical confidence intervals or factory tolerances. Displaying additional decimal places in CSV/JSON preserves the conversion calculation; it does not increase accuracy.

## Calibration and cross-checks

Rear QRG: render the one-page PDF at 12000 pixels wide. Crop origin is (6880, 4820); in that crop the chassis body spans x=134 to 2154. Exclude the rack ears. The uniform scale is **437/2020 = 0.216337 mm/pixel**. The chosen bottom datum is y=246. Apply the new chassis offset after converting; do not stretch the 1U rear arrangement to 3U.

Independent checks in the same drawing give a PSU body approximately 73.55 x 40.02 mm and COM jackscrew spacing approximately 25.10 mm, close to the published 73.5 x 40 mm and standard 24.99 mm. The horizontal card-slot centre spacing is approximately 20.34 mm. These checks support using the illustration for an initial fit pattern. They cannot reveal hidden folds, axial connector depth or the latch profile inside a PSU bay.

The LL1 photograph is 960 x 720 pixels. The rear body edges are x=162 and 796, with rear bottom y=430. Use 437/634 mm per pixel uniformly for the four NIC centres. Do not calibrate from the perspective top surface. The photo-only positions carry a larger approximate ±1.5 mm allowance, compared with about ±1 mm for QRG positions.

Backplane: render pages 7 and 12 at a 6000-pixel long edge. Page 7 shows seven evenly spaced SATA mating-contact lines. Fit their x positions [336,343,350,356,363,370,377] in the documented crop to the 1.27 mm contact pitch. Scale the PCB width, then transfer that width to the drive-side illustration on page 12. The result is about 422.6 mm wide, 29.2 mm high and 108.0 mm connector spacing. This uses the mating-contact pitch, not an assumed solder-pad pitch or an unverified connector body width. The component-placement drawing may itself be simplified, which is why the estimate has a wider uncertainty than the rear-panel reference.

The activity/fault LED separation estimates to **5.47 mm vertically**, with a common x coordinate about **31.7 mm to the right of the connector housing centre** in the drive-side view. This corrects the earlier assumption of two side-by-side pickups. The above-drive channels in C1 remain usable routing space, but their straight reference rods are not aligned pickups. The rear optical transition still needs modeling around the drive and connector envelope. Connector housing centres are not drive-edge or pin-1 coordinates.

## Manufacturing files

- `cut/R1_rear_lower_FIT_PATTERN.dxf` and `.svg`: 445 x 52 mm lower panel. Intended as two layers of the existing 0.396875 mm sheet, bolted to backing members. These layers locate interfaces; they do not carry PSU or riser weight independently.
- `cut/R1_rear_upper.dxf` and `.svg`: 445 x 80 mm upper panel, one sheet layer, 105 exhaust openings. Local z=0 is global z=52.
- `cut/R1_rear_full_FIT_PATTERN.dxf` and `.svg`: complete 445 x 132 mm elevation for fit checks. It is an alternative full-panel pattern, not an additional part to stack over the split panels.
- `cut/R1_FH_clamp_strip.*`: two strips, 8 x 51 mm, M3 holes 43 mm apart. Use 1.5 mm steel or 2 mm aluminum as a prototype design choice; evaluate bending and card-bracket contact in the fit trial.
- `cut/R1_LP_clamp_strip.*`: one strip, 8 x 33 mm, M3 holes 25 mm apart. Same stock as above. The strips clamp card-bracket ends, not circuit boards.
- `cad/rear_panel.scad`: dimensionally matching 3D source for the two sheet panels. Clamp strips are supplied as separate 2D parts; they are not represented as installed restraints in the assembly.
- `reports/apertures.csv`: opening coordinates, dimension basis and positional uncertainty.

All cut paths are closed and in millimetres, with no text on the cut layer and no kerf compensation. SVG dimensions are physical millimetres. Print at **100% / actual size**, never “fit to page”; the complete pattern needs paper wider than A3 or tiling. Check a 100 mm span with a ruler before using a printed pattern. The lower pattern is suitable for a cheap cardboard/thin-plastic trial now; its scaled positions do not require starting from a blank panel again.

The oversized PSU openings are pass-through clearances. The PSU's own fan grille, inlet, handle and latch travel through them; there is no reason to recut each PSU's fan or AC-inlet shape into the chassis sheet. Internal guides, the connector reaction stop and a latch keeper are separate parts. Similarly, PCIe bracket access openings and clamp strips do not substitute for riser PCB supports. Mounting and latch features hidden behind the rear face cannot be recovered reliably from a rear image alone.

## Validation and integration

The generator checks that every aperture is inside the panel and that aperture bounding boxes do not overlap. The cam math and revised 44-hole grille checks also pass. No OpenSCAD solid render, hardware fit trial or load test has been performed. Screw-hole clearances are design choices; location uncertainty is larger than their clearance, so check the 1:1 pattern before waterjetting the metal.

R1 and drive-module C1 remain **separate component iterations**. They do not silently update the older Rev B full-chassis scene, approximate component placements, or stock nesting. In particular, the old low-profile card envelope at x=164 is inconsistent with the reconstructed rear slot: R1 puts the low-profile opening above COM/VGA. Reposition that riser envelope and all associated supports when integrating R1. Register the whole lower layout to the motherboard's seated port centres and PSU connector plane; the +4 mm vertical offset is not a recovered factory motherboard datum.

Run `python rear-module/generate.py` from the chassis directory to regenerate cut files and reports; Python, Pillow and NumPy are required. Run `python drive-module/check_and_draw.py` to regenerate the C1 drawings/package. Raw references stay local and are excluded from the distribution; URLs, pixel picks and file hashes document provenance.

## Primary sources

- [SYS-1028UX-CR-LL1 system specification and parts](https://www.supermicro.com/en/products/system/1u/1028/SYS-1028UX-CR-LL1.php?parts=SHOW)
- [Official rear photograph](https://www.supermicro.com/a_images/products/views/1028UX-CR-LL1_rear.jpg)
- [QRG-1702](https://www.supermicro.com/QuickRefs/superserver/1U/QRG-1702.pdf)
- [PWS-751P-1R mechanical specification](https://store.supermicro.com/media/wysiwyg/productspecs/PWS-751P-1R/PWS-751P-1R_quick_spec.pdf)
- [Harting D-sub dimensional reference](https://www.harting.com/sites/default/files/2022-09/Device_Connectivity_D-sub.pdf)
- [BPN-SAS-815TQ manual](https://www.supermicro.com/manuals/other/BPN-SAS-815TQ.pdf)
- [TE SATA mating-contact pitch reference](https://www.te.com/en/product-1735284-1.html) — a pitch reference, not identification of the exact installed connector.
