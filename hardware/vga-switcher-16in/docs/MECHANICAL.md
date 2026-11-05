# Dedicated 1U target and 2U fallback

The user's preference is a dedicated 1U chassis, with 2U acceptable if packaging fails. No enclosure has been selected, and these drawings are not panel machining files. The PCB copper remains the checked 135 × 145 mm module, repeated five times.

## Floor plan

Rotate every board 90 degrees so each occupies 145 mm across the chassis and 135 mm front-to-back. Place B1/B2 in the rear row, B3/B4 in the middle row, and M1 in the front-left position. With 10 mm gaps this makes a 300 × 425 mm board envelope. Reserve a further 15 mm at each side, 50 mm behind the boards for sockets and harnesses, and 25 mm at the front: **330 × 500 mm minimum clear internal floor for this concept**. These allowances must be increased if the actual harness bending radius or restraint needs more space. The spare front-right position is not an approved mount for the USB selector, Pi or converter. The new USB subsystem is additional to this VGA floor allocation.

The panel needs more width than this board allocation. Do not mistake the nominal 19-inch rack flange width for internal chassis width. As a dimensional example, the [Hammond RM1U1918SBK drawing](https://www.hammfg.com/files/parts/pdf/RM1U1918SBK.pdf?v=1697661970) lists 415.30 mm internal width, 40.09 mm internal height and 457.20 mm external depth. That model is **too shallow for this 500 mm internal-floor allocation**; it is not an enclosure recommendation. Its internal width would also exclude the superseded 425 mm-wide board arrangement.

## Rear panel and cable access

The 1U concept reserves a 415 × 43.7 mm panel region. Sixteen socket centers are at x = 14 + 24n mm (n = 0…15), y = 21.85 mm, with each socket rotated 90 degrees. The dashed 22 × 38 mm envelopes are maximum assumed rotated plug/hood/screw outlines, not verified dimensions of an available cable. They leave only 2 mm between neighboring envelopes. Verify finger/tool access to the retention screws; geometrical non-overlap alone does not establish accessibility. Also check upper/lower enclosure lips, panel fasteners and adjacent rack equipment.

Use the selected [Amphenol L77HDE15S manufacturer drawing](https://cdn.amphenol-cs.com/media/wysiwyg/files/drawing/l77hdxxxs.pdf) for actual connector cutouts and mounting-hole locations. The illustrated connector faces are symbols. Measure the intended server-side cable plugs, including molded strain relief and thumbscrews. Keep all 16 VGA input sockets and all 16 captive USB leads on the rear; put the single VGA output on the front. Reserve x = 388…412 mm, y = 5.85…37.85 mm for the USB cable entry. This 24 × 32 mm region is not a specified gland or cutout: actual bundle dimensions, edge protection, hardware strength and individual strain relief must be checked. USB leads end in USB-A male plugs at the servers and carry matching port numbers. See [USB integration](USB-INTEGRATION.md). Output, power, control, cooling and Pi access openings have not been mechanically laid out.

If the plugs or mounting hardware fail this check, the 2U fallback reserves a 415 × 80 mm region with two rows of eight sockets at 40 mm horizontal and 32 mm vertical pitch. Its assumed 38 × 26 mm hood envelopes also require measurement. The drawing reserves a separate 50 × 44 mm region on the right for the USB cable entry. Changing to 2U solves panel-height restrictions; it does not automatically solve chassis-depth or harness-length restrictions.

## Height and mounting

Use four mounting points per PCB. A provisional 6 mm standoff plus assumed 1.6 mm PCB leaves the underside clear of the chassis, subject to checking the actual rivet tails and solder. Reserve a preliminary 20 mm above the PCB for components, coax bends and restraint, for a 27.6 mm total assembly-height allocation. This is a planning allowance, not a measured maximum. Check every support, fastener, exposed copper edge and wire against the actual lid/base geometry. Maintain insulation and clearance around the unmasked boards. Board thickness and rivet length still need shop confirmation.

## Before machining or buying all five assemblies

1. Confirm enclosure clear floor dimensions and height from its actual drawing, including rails, lips and fasteners.
2. Trial-fit at least two adjacent real VGA cables with socket hardware at 24 mm pitch and the proposed vertical orientation. Measure all sixteen USB leads as a bundle and verify the cable entry, chafe protection and individual strain relief.
3. Position full-size PCB outlines and map the distributed solder lands to each rear socket; measure every RGB coax route and minimum bend radius. The farthest banks require longer internal harnesses than the nearest banks.
4. Bench-test two switch modules with cable lengths representing the longest proposed input and interstage runs. Confirm RGB levels, sync and EDID before scaling to five boards.
5. Freeze socket cutouts, mounting holes, strain relief and the front-panel/host-hardware arrangement only after these checks.
