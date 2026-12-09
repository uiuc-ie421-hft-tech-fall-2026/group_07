# Compact four-input no-ESD prototype: assembly and validation

The saved layout passes the checked two-layer copper rules: 0.30 mm minimum trace/spacing, 49 rivets, no wire jumpers, no plated component holes, and no manufactured silkscreen. See the fresh reports for the saved board. This is not yet a fabrication release: the shop must confirm the 135 × 145 mm outline, actual thickness/material, and access for its rivet-setting tool. The 1.6 mm project thickness is a placeholder, not a shop specification.

## Shop handoff

Use the editable KiCad project, the two native copper previews, outline and numbered assembly drawing for review. Manufacture only F.Cu, B.Cu and Edge.Cuts plus drilled holes when the material/outline review is complete. Do not request solder mask, solder paste stencils or silkscreen from this shop.

KiCad's 49 CAD vias represent **manually installed copper rivets**, not chemically plated holes. Every one requires a 0.90 mm drill and 1.40 mm land on both faces, using the shop's 0.60 mm-ID / 0.80 mm-OD rivet. Select the rivet length for the confirmed board thickness. The four mounting holes are 3.20 mm NPTH. All other electrical terminations are surface solder pads. No hidden component-hole plating is assumed.

The exact RV1–RV49 coordinates and net assignments are in `reports/shop-checks.json`, ordered by Y then X to match `preview/assembly.svg`. Twenty-five rivets join ground copper and 24 carry other nets. Ground rivets are essential connections; omitting them leaves isolated returns.

Rule areas keep each rivet's copper land outside component bodies with a 0.15 mm extra gap. They do not model the full setting-tool envelope. Set and solder the rivets before installing components. Have the shop check this order and bare-copper solder access before accepting the job.

This variant contains no external ESD diodes or spare ESD lands. D1–D35 are absent from the schematic, board and BOM.

## Assembly

1. Inspect the milled/etched copper and drill registration. Remove burrs and check for bridges, especially around the SOIC and SOT-23 pads.
2. Install all 49 rivets; solder and inspect both faces. Verify continuity across each rivet and between all ground lands. Confirm that 5V_IN, 5V_FUSED, 3V3 and each signal remain isolated from ground except through their intended components.
3. Fit the regulator, capacitors, resistors, transistor and fuse, then the six TS3V340 switches. Use the numbered assembly drawing for orientation; the board has no printed references. IC, Q1 and R4–R6 ground pads use solid copper connections and may need additional soldering heat.
4. Build five panel harnesses using the Amphenol socket and wiring map in `HARNESS.md`. The distributed solder lands preserve VGA **electrical pin numbers**, but do not resemble the socket's physical pin pattern. Use `harness-land-map.csv` and meter every wire. Land 16 means shell/drain. Leave all input pin-9 wires and reserved contacts insulated and disconnected.
5. Route each RGB signal with its own 75-ohm coax return to lands 6, 7 or 8 as appropriate. Keep internal harnesses short and secure them to the enclosure so the solder lands carry no cable force. The harness may branch to both sides of an IC pair; this is external socket wiring, not an interlayer PCB jumper.
6. Insulate wire ends against adjacent bare copper. Fit the panel cable-retention hardware and provide board support using the mounting holes.

The BOM distinguishes PCB features, assembled harness interfaces, and their constituent materials. Do not buy the harness rows and socket-material rows as two separate sets of sockets. Rivet-tool access, solderability and harness strain relief remain physical assembly checks.

## Bring-up

- Start without servers, converter or Pi attached. Use a current-limited regulated 5 V supply at J6; check for a short before enabling power. Verify approximately 3.3 V at the switch supplies and that ENABLE defaults low. Do not power the converter from this board.
- Attach the Pi control ground and GPIOs. Initialize ENABLE low before setting A/B; confirm the truth table in the README. Keep ENABLE low while changing either selector. Allow 1 ms before and after changing selection, then enable and allow the capture chain to relock.
- Verify the selected path's RGB, horizontal sync, vertical sync and DDC continuity for all four combinations; verify that disabled and unselected paths stay isolated. Confirm server pin-9 supplies never join each other or the local supply.
- Compare each server directly connected to the external VGA converter/capture against the switched path. Select a server before powering/resetting it so early EDID queries can reach the converter. Capture cannot work before the server emits VGA.
- Test firmware/text video, including 720 × 400 around 70 Hz if used, and the highest intended graphics mode. Check color level, ghosting, edge sharpness, synchronization, EDID detection and repeated switching. Allow for converter relock time. Keep the actual external 1–2 m cables in the comparison.

No measured bandwidth, hot-plug robustness or ESD rating is assigned to this prototype. The 0.30 mm trace width is a fabrication constraint, not a verified 75-ohm transmission line. Confirm the shop stackup and review the return paths before committing fabrication; bench comparisons remain necessary afterward.

## Verification evidence

`reports/validation-run.json` records hashes of the exact PCB, project, schematic and native reports. `reports/copper-audit.json` independently joins actual copper polygons on matching layers, keeping disconnected ground polygons separate and accounting for drilled rivet annuli. It finds 60 connected active nets, zero dangling endpoints and zero unattached rivets on the saved design. The audit assumes every modeled rivet is physically installed and conductive.

`reports/audit-negative-controls.json` records three tests on disposable copies: cutting a control trace, adding an orphan stub, and removing all ground rivets. Each is rejected. These checks establish modeled connectivity, not analog video performance or assembly quality.
