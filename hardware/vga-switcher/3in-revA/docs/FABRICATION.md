# Revision A fabrication and assembly notes

Status: routed, CAD-checked **prototype**. The Gerber/drill files are candidates for a first article, not a tested production release. Obtain the fabricator's stackup/impedance agreement and confirm the connector sample on a 1:1 footprint print before ordering boards. No order has been placed.

## Board construction

| Item | Specification |
| --- | --- |
| Outline | 150 × 132 mm, rectangular |
| Layers | 4: F.Cu signals, In1.Cu ground, In2.Cu ground, B.Cu signals |
| Nominal laminate/copper thickness | 1.60 mm, excluding solder mask |
| Copper | 35 µm on each layer (1 oz nominal) |
| Outer dielectric target | 0.25 mm from each outer copper layer to its adjacent ground plane |
| Core dielectric target | 0.96 mm between inner copper planes |
| Dielectric model | FR4, nominal εr 4.2; replace with actual fabricator data |
| Finish | ENIG |
| Mask | Both sides; top silkscreen |
| Normal trace width / spacing | 0.20 mm / ≥0.20 mm |
| Short connector neckdowns | 0.16 mm, six segments on I2_R, I2_G and I3_SCL, approximately 1.6 mm per affected net |
| Via | 0.60 mm pad, 0.30 mm finished drill; ordinary through via |
| HD15 signal holes | 1.10 mm finished plated; 1.60 mm copper pads |
| HD15 shell holes | 3.25 mm finished plated; 4.30 mm copper pads |
| Board mounting holes | Four 3.20 mm unplated holes; use M3 hardware |

**75 Ω is a fabrication target, not a measured result.** The nominal 0.20 mm outer trace over 0.25 mm dielectric gives roughly 75 Ω by an IPC microstrip estimate. Solder mask, actual glass/resin, copper thickness/etch and nearby copper alter this. Have the fabricator calculate the stackup and agree 75 Ω single-ended RGB main runs, preferably with a coupon. Short neckdowns, connector pads, IC pads and through vias are unavoidable discontinuities; they are not impedance-controlled transmission-line sections. If the fabricator changes width or dielectric spacing, regenerate/review copper and rerun DRC before accepting a different stackup.

Both internal layers are continuous ground pours with antipads around non-ground through holes and vias. Preserve them. Do not convert either plane to power or route signals across it. Signal layer changes use common ground planes tied by connector grounds and distributed ground vias. No blind/buried vias or via-in-pad filling is required.

## Assembly

All 55 electrical components are on the top side. H1-H4 are mounting features, not fitted parts. Use `bom.csv`; do not substitute a different TS3V340 package. U1-U4 have explicit pin-1 dots; confirm pin 1 against the SOIC notch/dot. The 28 SOD882 ESD parts are small and favor stencil/reflow assembly. They are bidirectional and have no electrical polarity.

The NorComp 180-015-213R001 is the **vertical female HD15** version. It has separate cable-retention hardware; add compatible 4-40 jackscrews and check the actual sample against the footprint. Vertical cable hoods and strain relief require enclosure space above the PCB. JST housings, crimp contacts, VGA cables, standoffs, enclosure, supply, converter and Pi capture are external BOM items described in BOM-SOURCES.md.

The generic placement CSV uses board coordinates in millimetres with y increasing downward. The native `assembly-position.csv` uses KiCad's placement conventions. An assembly house must preview pin-1 orientation and part rotations; do not assume either convention matches its importer automatically. Through-hole connectors may be assembled separately from the SMT pass.

## Export contents and checks

`fabrication/` contains all four copper Gerbers, front/back solder masks, front silkscreen, board outline, job metadata, and separate PTH/NPTH Excellon drills. No bottom silkscreen is needed. Stencil paste is supplied separately in `assembly/` so it cannot be mistaken for a board layer.

KiCad 9.0.8 ERC and DRC, including connectivity and schematic parity, pass without exclusions. The reports are checked in. Before release, recheck Gerber/drill alignment in the fabricator preview and complete BRING-UP.md on an assembled board. Signal amplitude, crosstalk, high-resolution bandwidth, server detection and ESD immunity have not been measured.
